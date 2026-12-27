import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, kitsetsApi, type KitsetAssembly, type KitsetCard, type KitsetComponent } from "./api";
import { projectSpecApi, type SpecLinesSaved } from "./projectSpecApi";
import { SpecTab } from "./ProjectSpecTab";
import { DraftProvider, DraftStore } from "./formDrafts";

let drafts = new DraftStore();
const KEPT = "spec-unsaved:713К.4";
afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); drafts = new DraftStore(); });

const component = (art: string, per: string): KitsetComponent => ({
  art, type: "Разъём", name: `Имя ${art}`, link: "", per, scrap: "0", batch: "", unit: "шт", lot: null,
});
const assembly: KitsetAssembly = {
  index: "КБ1", name: "Жгут", run: "20", item: "713К.4КБ1", stage: null, techcard: null, kd: [],
  components: [component("XHP-4", "1"), component("SXH-001T-P0.6", "1.2")],
};
const card = { project: "713К.4", version: 7, assemblies: [assembly] } as unknown as KitsetCard;
const ok = (patch: Partial<SpecLinesSaved> = {}) => ({ res: { project: "713К.4", updated: 1, version: 8, kits: [], ...patch } });

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

function show(props: Partial<Parameters<typeof SpecTab>[0]> = {}) {
  return render(<DraftProvider store={drafts} userId="u1">
    <SpecTab card={card} canEdit setNote={vi.fn()} setWarning={vi.fn()} reload={vi.fn(async () => undefined)} {...props} />
  </DraftProvider>);
}

/** Человек включил все «Колонки»: «% брака» по умолчанию скрыта — пока ни на что не влияет. */
const allColumns = () => window.localStorage.setItem("erp-table:project-spec", JSON.stringify({ hidden: [] }));

function type(label: string, value: string) {
  const input = screen.getByLabelText(label);
  fireEvent.change(input, { target: { value } });
  fireEvent.blur(input);
}

describe("SpecTab — сохранение строк по очереди", () => {
  it("быстрые правки двух строк уходят по одной, следующая — после ответа, с последними значениями", async () => {
    allColumns();
    const answers = [deferred<ReturnType<typeof ok>>(), deferred<ReturnType<typeof ok>>(), deferred<ReturnType<typeof ok>>()];
    let call = 0;
    const saveLines = vi.spyOn(projectSpecApi, "saveLines").mockImplementation(() => answers[call++].promise);
    show();

    type("На 1 шт XHP-4", "4");
    type("На 1 шт SXH-001T-P0.6", "11");
    type("На 1 шт XHP-4", "5");
    type("% брака SXH-001T-P0.6", "2");
    expect(saveLines).toHaveBeenCalledTimes(1);  // одна в пути
    expect(saveLines.mock.calls[0][1][0]).toMatchObject({ art: "XHP-4", per: "4" });

    await act(async () => { answers[0].resolve(ok()); });
    await waitFor(() => expect(saveLines).toHaveBeenCalledTimes(2));
    // правки SXH-001T-P0.6 слились в одну: «На 1 шт» 11 и «% брака» 2
    expect(saveLines.mock.calls[1][1][0]).toMatchObject({ art: "SXH-001T-P0.6", per: "11", scrap: "2" });

    await act(async () => { answers[1].resolve(ok()); });
    await waitFor(() => expect(saveLines).toHaveBeenCalledTimes(3));
    expect(saveLines.mock.calls[2][1][0]).toMatchObject({ art: "XHP-4", per: "5" });
    await act(async () => { answers[2].resolve(ok()); });
    await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent(/^сохранено /));
  });

  it("409 без выбора ГРН: текст сервера, строка отмечена, «Повторить» отправляет её снова", async () => {
    const saveLines = vi.spyOn(projectSpecApi, "saveLines")
      .mockRejectedValueOnce(new ApiError("Карточка проекта изменена конкурентно — обновите", 409, "Карточка проекта изменена конкурентно — обновите"))
      .mockResolvedValueOnce(ok())
      .mockResolvedValue(ok());
    show();

    type("На 1 шт XHP-4", "4");
    expect(await screen.findByRole("alert")).toHaveTextContent("Не сохранено «XHP-4»: Карточка проекта изменена конкурентно — обновите");
    expect(screen.queryByText(/Партия изменилась/)).toBeNull();
    expect(screen.getByRole("status")).toHaveTextContent("не сохранено строк: 1");

    type("На 1 шт SXH-001T-P0.6", "3");  // удачное сохранение другой строки не стирает отметку
    await waitFor(() => expect(saveLines).toHaveBeenCalledTimes(2));
    expect(screen.getByRole("status")).toHaveTextContent("не сохранено строк: 1");

    fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
    await waitFor(() => expect(saveLines).toHaveBeenCalledTimes(3));
    expect(saveLines.mock.calls[2][1][0]).toMatchObject({ art: "XHP-4", per: "4" });
    await waitFor(() => expect(screen.queryByRole("button", { name: "Повторить" })).toBeNull());
    expect(screen.getByRole("status")).toHaveTextContent(/^сохранено /);
  });

  it("неверное число: отказ под ячейкой, в ней снова прежнее значение", async () => {
    vi.spyOn(projectSpecApi, "saveLines").mockRejectedValue(new ApiError(
      "Количество на 1 шт — число от 0 до 10000.", 422, { message: "Количество на 1 шт — число от 0 до 10000.", field: "per" },
    ));
    show();

    type("На 1 шт SXH-001T-P0.6", "-2");
    expect(await screen.findByRole("alert")).toHaveTextContent("Количество на 1 шт — число от 0 до 10000.");
    const input = screen.getByLabelText("На 1 шт SXH-001T-P0.6");
    expect(input).toHaveValue("1,2");  // прежнее значение, с запятой
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(input).toHaveAttribute("inputmode", "decimal");
    expect(screen.queryByRole("button", { name: "Повторить" })).toBeNull();
  });

  it("открытая заявка КБ осталась со старым количеством: экран говорит об этом и пересчитывает её тем же тиражом", async () => {
    vi.spyOn(projectSpecApi, "saveLines").mockResolvedValue(ok({ kits: [{ index: "КБ1", no: "REQ.26.0000001", status: "К выдаче", resizable: true }] }));
    const recount = vi.spyOn(projectSpecApi, "recountKit")
      .mockRejectedValueOnce(new ApiError("Тираж уже тот", 409, { message: "Тираж уже тот", already: true, run: "20", version: 9 }))
      .mockResolvedValue({ res: {
        project: "713К.4", index: "КБ1", run: "20", run_from: "20", version: 10, ship_error: "",
        kit: { id: "k", no: "REQ.26.0000001", status: "К выдаче", changed: true }, kit_error: "", reserve_error: "",
      } });
    const setNote = vi.fn();
    show({ setNote });

    type("На 1 шт XHP-4", "4");
    expect(await screen.findByText(/Заявка REQ\.26\.0000001 \(К выдаче\) осталась со старым количеством/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Пересчитать заявку REQ.26.0000001" }));

    await waitFor(() => expect(setNote).toHaveBeenCalledWith("Заявка REQ.26.0000001 пересчитана по спецификации КБ1."));
    expect(recount.mock.calls).toEqual([["713К.4", "КБ1", "20", 8], ["713К.4", "КБ1", "20", 9]]);
    expect(screen.queryByText(/осталась со старым количеством/)).toBeNull();
  });

  it("«Пересчитать» во время сохранения строки не выключается и ждёт её ответа", async () => {
    const answer = deferred<ReturnType<typeof ok>>();
    const saveLines = vi.spyOn(projectSpecApi, "saveLines")
      .mockResolvedValueOnce(ok({ kits: [{ index: "КБ1", no: "REQ.26.0000001", status: "Новая", resizable: true }] }))
      .mockImplementationOnce(() => answer.promise);
    const recount = vi.spyOn(projectSpecApi, "recountKit").mockResolvedValue({ res: {
      project: "713К.4", index: "КБ1", run: "20", run_from: "20", version: 10, ship_error: "",
      kit: { id: "k", no: "REQ.26.0000001", status: "Новая", changed: true }, kit_error: "", reserve_error: "",
    } });
    show();

    type("На 1 шт XHP-4", "4");
    const button = await screen.findByRole("button", { name: "Пересчитать заявку REQ.26.0000001" });
    type("На 1 шт XHP-4", "5");  // фокус ушёл из ячейки — её сохранение в пути
    await waitFor(() => expect(saveLines).toHaveBeenCalledTimes(2));
    expect(button).toBeEnabled();
    fireEvent.click(button);
    await act(async () => { await Promise.resolve(); });
    expect(recount).not.toHaveBeenCalled();
    await act(async () => { answer.resolve(ok({ version: 9 })); });
    await waitFor(() => expect(recount).toHaveBeenCalledWith("713К.4", "КБ1", "20", 9));
  });

  it("уходят только изменённые ячейки с тем, что экран в них видел; уход фокуса без правки ничего не шлёт", async () => {
    allColumns();
    const saveLines = vi.spyOn(projectSpecApi, "saveLines").mockResolvedValue(ok());
    show();

    fireEvent.blur(screen.getByLabelText("На 1 шт XHP-4"));
    type("% брака SXH-001T-P0.6", "3");
    await waitFor(() => expect(saveLines).toHaveBeenCalledTimes(1));
    expect(saveLines.mock.calls[0][1]).toEqual([{ index: "КБ1", art: "SXH-001T-P0.6", pos: 1, scrap: "3", base: { scrap: "0" } }]);

    type("% брака SXH-001T-P0.6", "4");  // следующая правка той же ячейки — от сохранённого 3
    await waitFor(() => expect(saveLines).toHaveBeenCalledTimes(2));
    expect(saveLines.mock.calls[1][1]).toEqual([{ index: "КБ1", art: "SXH-001T-P0.6", pos: 1, scrap: "4", base: { scrap: "3" } }]);
  });

  it("ячейку изменили с другого экрана: строка отмечена, «Записать моё» — поверх их значения, «Оставить» — их", async () => {
    const conflict = (current: string) => new ApiError("«На 1 шт» у XHP-4 уже изменили (Иванов): сейчас «3». Ваше значение не записано.", 409, {
      message: "«На 1 шт» у XHP-4 уже изменили (Иванов): сейчас «3». Ваше значение не записано.", conflict: "per", current,
    });
    const saveLines = vi.spyOn(projectSpecApi, "saveLines")
      .mockRejectedValueOnce(conflict("3")).mockResolvedValueOnce(ok())
      .mockRejectedValueOnce(conflict("7"));
    show();

    type("На 1 шт XHP-4", "4");
    expect(await screen.findByRole("alert")).toHaveTextContent("Не сохранено «XHP-4»: «На 1 шт» у XHP-4 уже изменили (Иванов)");
    expect(screen.getByLabelText("На 1 шт XHP-4")).toHaveValue("4");  // своё значение не пропало
    fireEvent.click(screen.getByRole("button", { name: "Записать моё" }));
    await waitFor(() => expect(saveLines).toHaveBeenCalledTimes(2));
    expect(saveLines.mock.calls[1][1][0]).toEqual({ index: "КБ1", art: "XHP-4", pos: 0, per: "4", base: { per: "3" } });
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());

    type("На 1 шт XHP-4", "5");
    await screen.findByRole("button", { name: "Оставить «7»" });
    fireEvent.click(screen.getByRole("button", { name: "Оставить «7»" }));
    expect(screen.getByLabelText("На 1 шт XHP-4")).toHaveValue("7");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(saveLines).toHaveBeenCalledTimes(3);
  });

  it("отказ выбора ГРН не уносит правку числа той же строки: она уходит своей отправкой", async () => {
    vi.spyOn(kitsetsApi, "lots").mockResolvedValue({ lots: [{
      lot_id: "L1", version: 1, warehouse: "ЦАР", grn: "ГРН-1", package: "", article: "XHP-4", name: "Корпус", unit: "шт",
      storage_location: "A1", available: "100", reserved: "",
    }] });
    const first = deferred<ReturnType<typeof ok>>();
    const saveLines = vi.spyOn(projectSpecApi, "saveLines")
      .mockImplementationOnce(() => first.promise)  // правка соседней строки в пути
      .mockResolvedValueOnce(ok())  // число XHP-4
      .mockRejectedValueOnce(new ApiError("Партия на складе изменилась", 409, "Партия на складе изменилась"));  // ГРН
    show();

    type("На 1 шт SXH-001T-P0.6", "2");
    type("На 1 шт XHP-4", "4");  // ждёт в очереди
    fireEvent.click(screen.getAllByRole("button", { name: "выбрать со склада" })[0]);
    fireEvent.click(await screen.findByRole("button", { name: "Выбрать" }));
    await act(async () => { first.resolve(ok()); });

    await waitFor(() => expect(saveLines).toHaveBeenCalledTimes(3));
    const sent = saveLines.mock.calls.map(([, edits]) => edits[0]);
    expect(sent[1]).toEqual({ index: "КБ1", art: "XHP-4", pos: 0, per: "4", base: { per: "1" } });
    expect(sent[2]).toMatchObject({ index: "КБ1", art: "XHP-4", lot: { grn: "ГРН-1" }, base: { lot: null } });
    expect(sent[2]).not.toHaveProperty("per");
    await waitFor(() => expect(document.body.textContent).toContain("Партия изменилась — обновите список ГРН"));
    expect(screen.getByLabelText("На 1 шт XHP-4")).toHaveValue("4");
    expect(screen.queryByText(/Не сохранено «XHP-4»/)).toBeNull();  // число сохранено, строка не отмечена
  });

  it("заявку, которую уже выдают, не пересчитывают: «Довыдача», без кнопки", async () => {
    vi.spyOn(projectSpecApi, "saveLines").mockResolvedValue(ok({ kits: [{ index: "КБ1", no: "REQ.26.0000001", status: "Выдана", resizable: false }] }));
    show();
    type("На 1 шт XHP-4", "4");
    expect(await screen.findByText(/недостающее оформите «Довыдачей»/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Пересчитать заявку/ })).toBeNull();
  });

  it("закрытая карточка: правка в фокусе уходит, отклонённая строка возвращается при следующем открытии", async () => {
    const saveLines = vi.spyOn(projectSpecApi, "saveLines")
      .mockRejectedValueOnce(new ApiError("Нет связи с ERP", 503, "Нет связи с ERP"))
      .mockResolvedValue(ok());
    const view = show();
    fireEvent.change(screen.getByLabelText("На 1 шт XHP-4"), { target: { value: "4" } });  // фокус ещё в ячейке
    view.unmount();  // «Назад» браузера или другой раздел
    await waitFor(() => expect(saveLines).toHaveBeenCalledTimes(1));
    expect(saveLines.mock.calls[0][1][0]).toEqual({ index: "КБ1", art: "XHP-4", pos: 0, per: "4", base: { per: "1" } });
    await waitFor(() => expect(drafts.get(`u1`, KEPT)).toEqual([
      { index: "КБ1", art: "XHP-4", pos: 0, text: "Нет связи с ERP", cells: { per: "4" }, base: { per: "1" } },
    ]));

    show();
    expect(await screen.findByRole("alert")).toHaveTextContent("Не сохранено «XHP-4»: не сохранено с прошлого раза: Нет связи с ERP");
    expect(screen.getByLabelText("На 1 шт XHP-4")).toHaveValue("4");
    fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
    await waitFor(() => expect(saveLines).toHaveBeenCalledTimes(2));
    expect(saveLines.mock.calls[1][1][0]).toEqual({ index: "КБ1", art: "XHP-4", pos: 0, per: "4", base: { per: "1" } });
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(drafts.get("u1", KEPT)).toBeUndefined();
  });

  it("«Убрать» отменяет отложенную строку: в ячейке снова значение сервера", async () => {
    drafts.set("u1", KEPT, [{ index: "КБ1", art: "XHP-4", pos: 0, text: "Нет связи с ERP", cells: { per: "4" }, base: { per: "1" } }]);
    const saveLines = vi.spyOn(projectSpecApi, "saveLines").mockResolvedValue(ok());
    show();
    expect(screen.getByLabelText("На 1 шт XHP-4")).toHaveValue("4");
    fireEvent.click(await screen.findByRole("button", { name: "Убрать" }));
    expect(screen.getByLabelText("На 1 шт XHP-4")).toHaveValue("1");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(drafts.get("u1", KEPT)).toBeUndefined();
    expect(saveLines).not.toHaveBeenCalled();
  });

  it("отложенная строка помнит, что экран показывал: чужое значение с тех пор — 409, не тихая перезапись", async () => {
    const saveLines = vi.spyOn(projectSpecApi, "saveLines")
      .mockRejectedValueOnce(new ApiError("Нет связи с ERP", 503, "Нет связи с ERP"))
      .mockRejectedValueOnce(new ApiError("«На 1 шт» у XHP-4 уже изменили (карточку последним сохранял(а) Иванов): сейчас «7».", 409, {
        message: "«На 1 шт» у XHP-4 уже изменили (карточку последним сохранял(а) Иванов): сейчас «7».", conflict: "per", current: "7",
      }));
    const view = show();
    type("На 1 шт XHP-4", "5");  // первая правка строки — и сразу отказ
    await screen.findByRole("button", { name: "Повторить" });
    view.unmount();
    expect(drafts.get<Array<{ base: unknown }>>("u1", KEPT)?.[0].base).toEqual({ per: "1" });

    const changed = { ...card, assemblies: [{ ...assembly, components: [component("XHP-4", "7"), assembly.components[1]] }] } as unknown as KitsetCard;
    show({ card: changed });  // на сервере уже 7
    fireEvent.click(await screen.findByRole("button", { name: "Повторить" }));
    await waitFor(() => expect(saveLines).toHaveBeenCalledTimes(2));
    expect(saveLines.mock.calls[1][1][0]).toEqual({ index: "КБ1", art: "XHP-4", pos: 0, per: "5", base: { per: "1" } });
    expect(await screen.findByRole("button", { name: "Оставить «7»" })).toBeInTheDocument();
  });

  it("строка не на прежнем месте — только текстом с «Убрать»; «Выйти» стирает отложенное", async () => {
    drafts.set("u1", KEPT, [{ index: "КБ1", art: "XHP-4", pos: 1, text: "Нет связи с ERP", cells: { per: "4" }, base: { per: "1" } }]);
    const saveLines = vi.spyOn(projectSpecApi, "saveLines").mockResolvedValue(ok());
    show();
    expect(await screen.findByRole("alert")).toHaveTextContent("Не сохранено «XHP-4» (КБ1): не сохранено с прошлого раза: Нет связи с ERP");
    expect(screen.getByRole("status")).toHaveTextContent("не сохранено строк: 1");
    expect(screen.queryByRole("button", { name: "Повторить" })).toBeNull();
    expect(screen.getByLabelText("На 1 шт XHP-4")).toHaveValue("1");  // по артикулу не подставляется
    fireEvent.click(screen.getByRole("button", { name: "Убрать" }));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(drafts.get("u1", KEPT)).toBeUndefined();
    expect(saveLines).not.toHaveBeenCalled();

    drafts.set("u1", KEPT, [{ index: "КБ1", art: "XHP-4", pos: 0, text: "x", cells: { per: "4" }, base: { per: "1" } }]);
    drafts.clearUser("u1");  // «Выйти»
    cleanup();
    show();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("строки КБ изменились (409 «row»): «обновите страницу», без «Повторить»", async () => {
    vi.spyOn(projectSpecApi, "saveLines").mockRejectedValue(new ApiError("Строки КБ1 изменились с момента загрузки — «XHP-4» не на прежнем месте. Обновите страницу.", 409, {
      message: "Строки КБ1 изменились с момента загрузки — «XHP-4» не на прежнем месте. Обновите страницу.", conflict: "row", current: null,
    }));
    show();
    type("На 1 шт XHP-4", "4");
    expect(await screen.findByRole("alert")).toHaveTextContent("Обновите страницу.");
    expect(screen.queryByRole("button", { name: "Повторить" })).toBeNull();
    expect(screen.getByRole("button", { name: "Убрать" })).toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveTextContent("не сохранено строк: 1");
  });

  it("в заявке ждут строки маркировки: экран называет их число и даёт пересчитать", async () => {
    const marked = (extra: object) => ({ ...card, kit_stale: [{ index: "КБ1", no: "REQ.26.0000001", status: "Новая", marks: 2, ...extra }] }) as unknown as KitsetCard;
    const text = /в наборе 2 строки маркировки — расходник маркиратора, пересчёт уберёт их/;
    const view = render(<SpecTab card={marked({ old_quantities: false })} canEdit setNote={vi.fn()} setWarning={vi.fn()} reload={vi.fn(async () => undefined)} />);
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(screen.queryByText(/осталась со старым количеством/)).toBeNull();
    expect(screen.getByRole("button", { name: "Пересчитать заявку REQ.26.0000001" })).toBeEnabled();
    view.rerender(<SpecTab card={marked({ old_quantities: true })} canEdit setNote={vi.fn()} setWarning={vi.fn()} reload={vi.fn(async () => undefined)} />);
    expect(await screen.findByText(/осталась со старым количеством/)).toHaveTextContent(text);
    view.rerender(<SpecTab card={marked({ marks: 1, old_quantities: false })} canEdit setNote={vi.fn()} setWarning={vi.fn()} reload={vi.fn(async () => undefined)} />);
    expect(await screen.findByText(/в наборе 1 строка маркировки — расходник маркиратора, пересчёт уберёт её\./)).toBeInTheDocument();
    // Кроме маркировки ничего нет: пересчёт сервер откажет — экран его и не предлагает.
    view.rerender(<SpecTab card={marked({ old_quantities: true, only_marks: true })} canEdit setNote={vi.fn()} setWarning={vi.fn()} reload={vi.fn(async () => undefined)} />);
    expect(await screen.findByText(/в наборе только маркировка — расходник маркиратора, набирать нечего\. Отмените заявку в «Комплектации»/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Пересчитать заявку/ })).toBeNull();
  });

  const SHELF = "комплект на полке выдачи — верните его в комплектацию и пересчитайте заявку";
  const nameOf = (no: string, positions: string[], reason = "", kind = "main") => ({ index: "КБ1", no, status: "К выдаче", kind, positions, reason });

  it("новое «Наименование» ушло в заявку — сказано у автосохранения; предупреждение живёт на заявку и позицию", async () => {
    const saveLines = vi.spyOn(projectSpecApi, "saveLines")
      .mockResolvedValueOnce(ok({ names: [nameOf("REQ.26.0000001", ["XHP-4: «Колодка» → «Корпус»"]), nameOf("REQ.26.0000002", ["Колодка"], SHELF)] }))
      .mockResolvedValueOnce(ok({ names: [nameOf("REQ.26.0000002", ["Контакт"], SHELF)] }))
      .mockResolvedValueOnce(ok())  // ответ прежней версии: поля нет
      .mockResolvedValueOnce(ok({ names: [] }))  // правка количества: об именах ответ ничего не говорит
      .mockResolvedValueOnce(ok({ names: [nameOf("REQ.26.0000001", ["SXH: «Контакт» → «Контакт 2»"])] }))
      .mockResolvedValueOnce(ok({ names: [] }));  // имя вернули прежнее
    show();
    const left = /Заявка на комплектацию REQ\.26\.0000002 \(К выдаче\) по КБ1 осталась с прежним наименованием/;
    const step = async (label: string, value: string, count: number) => { type(label, value); await waitFor(() => expect(saveLines).toHaveBeenCalledTimes(count)); await act(async () => { await Promise.resolve(); }); };

    type("Наименование XHP-4", "Корпус");
    expect(await screen.findByText(/наименование обновлено и в заявке REQ\.26\.0000001/)).toBeInTheDocument();
    expect(screen.getByText(left)).toHaveTextContent("«Колодка»: комплект на полке выдачи");
    type("Наименование SXH-001T-P0.6", "Контакт новый");
    await waitFor(() => expect(screen.getByText(left)).toHaveTextContent("«Колодка», «Контакт»: комплект на полке выдачи"));
    await step("Наименование XHP-4", "Корпус 2", 3);
    await step("На 1 шт XHP-4", "7", 4);
    expect(screen.getByText(left)).toHaveTextContent("«Колодка», «Контакт»");
    await step("Наименование SXH-001T-P0.6", "Контакт 2", 5);  // эта позиция решена, соседняя — нет
    await waitFor(() => expect(screen.getByText(left)).toHaveTextContent(/«Колодка»: комплект/));
    await step("Наименование XHP-4", "Колодка", 6);
    await waitFor(() => expect(screen.queryByText(left)).toBeNull());
  });

  it("имя ушло в заявку, а позиция под ГРН: рядом с «сохранено» — какую партию проверить; следующая правка строку убирает", async () => {
    vi.spyOn(projectSpecApi, "saveLines")
      .mockResolvedValueOnce(ok({ names: [{ ...nameOf("REQ.26.0000001", ["XHP-4: «Колодка» → «Корпус»"]), lots: ["PPM.26.000003", "PPM.26.000004"] }] }))
      .mockResolvedValueOnce(ok());
    show();
    type("Наименование XHP-4", "Корпус");
    const check = await screen.findByText("под ГРН PPM.26.000003, PPM.26.000004 — проверьте, что партия та");
    expect(check).toHaveClass("tone-warn");
    expect(screen.getByText(/наименование обновлено и в заявке REQ\.26\.0000001/)).toBeInTheDocument();
    type("На 1 шт XHP-4", "7");
    await waitFor(() => expect(screen.queryByText(/проверьте, что партия та/)).toBeNull());
  });

  it("полка выдачи и довыдача: строка из карточки, после перезагрузки она на месте, ответ сохранения её не повторяет", async () => {
    const extra = nameOf("REQ.26.0000007", ["Колодка"], "пересчёт по спецификации довыдачу не меняет", "extra");
    const shelf = nameOf("REQ.26.0000002", ["Колодка"], SHELF);
    vi.spyOn(projectSpecApi, "saveLines").mockResolvedValue(ok({ names: [shelf, extra] }));
    show({ card: { ...card, kit_names: [shelf, extra] } as unknown as KitsetCard });
    const texts = [/Довыдача REQ\.26\.0000007 \(К выдаче\) по КБ1 осталась с прежним наименованием «Колодка»: пересчёт по спецификации довыдачу не меняет\./,
      /Заявка на комплектацию REQ\.26\.0000002 \(К выдаче\) по КБ1 осталась с прежним наименованием «Колодка»: комплект на полке выдачи/];
    texts.forEach((text) => expect(screen.getAllByText(text)).toHaveLength(1));
    type("Наименование XHP-4", "Корпус");
    expect(await screen.findByText(/^сохранено/)).toBeInTheDocument();
    texts.forEach((text) => expect(screen.getAllByText(text)).toHaveLength(1));
    expect(screen.queryByRole("button", { name: /Пересчитать заявку/ })).toBeNull();
  });

  it("какая позиция переименована, не решить: предупреждение до следующей карточки, своя перезагрузка его не стирает", async () => {
    vi.spyOn(projectSpecApi, "saveLines").mockResolvedValue(ok({ names: [{ ...nameOf("REQ.26.0000001", ["Синий", "Красный"], "у артикула XHP-4 несколько строк — пересчитайте заявку"), status: "Набирается", unclear: true }] }));
    const at = (version: number) => <SpecTab card={{ ...card, version } as KitsetCard} canEdit setNote={vi.fn()} setWarning={vi.fn()} reload={vi.fn(async () => undefined)} />;
    const text = "Наименование в заявке REQ.26.0000001 (Набирается) по КБ1 не обновлено: у артикула XHP-4 несколько строк — пересчитайте заявку.";
    const view = render(at(7));
    type("Наименование XHP-4", "Корпус");
    expect(await screen.findByText(text)).toBeInTheDocument();
    view.rerender(at(7));  // ответ, запрошенный до правки
    expect(screen.getByText(text)).toBeInTheDocument();
    view.rerender(at(8));  // карточка после самой правки
    expect(screen.getByText(text)).toBeInTheDocument();
    view.rerender(at(8));  // следующая: заявку могли пересчитать где угодно
    await waitFor(() => expect(screen.queryByText(text)).toBeNull());
  });

  it("позиции названы не как в спецификации: сказано, что сделает пересчёт, и какие это наименования", async () => {
    const renamed = (names: string[], extra: object = {}) => ({ ...card, kit_stale: [{ index: "КБ1", no: "REQ.26.0000001", status: "Новая", old_quantities: false, other_names: names, ...extra }] }) as unknown as KitsetCard;
    const view = show({ card: renamed(["Синий", "Красный"]) });
    expect(await screen.findByText(/REQ\.26\.0000001 \(Новая\): 2 поз\. названы не как в спецификации \(«Синий», «Красный»\)\. «Пересчитать» заменит ожидающие; позиции под ГРН сначала освободите в «Комплектации»\./)).toBeInTheDocument();
    expect(screen.queryByText(/осталась со старым количеством/)).toBeNull();
    expect(screen.getByRole("button", { name: "Пересчитать заявку REQ.26.0000001" })).toBeEnabled();
    view.unmount();
    show({ card: renamed(["1", "2", "3", "4", "5", "6", "7"], { old_quantities: true }) });
    expect(await screen.findByText(/осталась со старым количеством/)).toHaveTextContent("7 поз. названы не как в спецификации («1», «2», «3», «4», «5» и ещё 2).");
  });

  it("предупреждение о заявке уходит, когда карточка её больше не называет (пересчитали в другом месте)", async () => {
    const stale = { ...card, kit_stale: [{ index: "КБ1", no: "REQ.26.0000001", status: "Новая" }] } as unknown as KitsetCard;
    const view = render(<SpecTab card={stale} canEdit setNote={vi.fn()} setWarning={vi.fn()} reload={vi.fn(async () => undefined)} />);
    expect(await screen.findByRole("button", { name: "Пересчитать заявку REQ.26.0000001" })).toBeInTheDocument();
    view.rerender(<SpecTab card={{ ...stale, kit_stale: [] } as unknown as KitsetCard} canEdit setNote={vi.fn()} setWarning={vi.fn()} reload={vi.fn(async () => undefined)} />);
    await waitFor(() => expect(screen.queryByText(/осталась со старым количеством/)).toBeNull());
  });
});

describe("SpecTab: марка маркиратора", () => {
  const NOTE = "расходник маркиратора — в набор не идёт";
  const marked = (patch: Partial<KitsetComponent>) => ({
    ...card, assemblies: [{ ...assembly, components: [{ ...component("Маркировка 2/1мм", "4"), ...patch }, component("XHP-4", "1")] }],
  }) as KitsetCard;

  it("строка марки остаётся с пометкой и «выбрать со склада»; у прочих строк и в ответе без признака пометки нет", () => {
    const view = show({ card: marked({ printer_mark: true }) });
    expect(screen.getAllByText(NOTE)).toHaveLength(1);
    expect(screen.getByText(NOTE).closest("tr")!.textContent).toContain("Маркировка 2/1мм");
    expect(screen.getByText(NOTE).closest("tr")!.textContent).toContain("выбрать со склада");
    view.unmount();
    show({ card: marked({}) });
    expect(screen.queryByText(NOTE)).toBeNull();
  });

  it("новое название: пометка уходит и карточка перечитывается — решает сервер", async () => {
    vi.spyOn(projectSpecApi, "saveLines").mockResolvedValue(ok());
    const reload = vi.fn(async () => undefined);
    show({ card: marked({ printer_mark: true }), reload });
    type("Наименование Маркировка 2/1мм", "Трубка маркировочная");
    expect(screen.queryByText(NOTE)).toBeNull();
    await waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
  });
});

const twin = (patch: Record<string, unknown> = {}) => ({ ...component("PLT-1M", "3"), unit: "м", ...patch }) as KitsetComponent;
const many = (count: number): KitsetAssembly[] => Array.from({ length: count }, (_, i) => ({
  ...assembly, index: `КБ${i + 1}`, name: `Кабельная сборка АБВГ.002.0${i + 1}.00`, item: `713К.4КБ${i + 1}`,
  components: [component(`ART-${i + 1}`, "1"), component(`BRT-${i + 1}`, "2")],
}));
const staleOf = (index: string, no: string, patch: Record<string, unknown> = {}) => ({
  index, no, status: "Новая", changes: [{ article: "ART-1", name: "Корпус", unit: "м", was: "14.4", need: "21" }], ...patch,
});
const show18 = (patch: Record<string, unknown> = {}, props: Partial<Parameters<typeof SpecTab>[0]> = {}) =>
  show({ card: { ...card, assemblies: many(18), ...patch } as unknown as KitsetCard, ...props });
const rail = () => screen.getByRole("navigation", { name: "КБ проекта" });
const openKb = (index: string) => fireEvent.click(within(rail()).getByRole("button", { name: new RegExp(`^${index},`) }));

describe("SpecTab — несколько строк одного артикула", () => {
  const lot = { lot_id: "l1", warehouse: "ЦАР", grn: "PPM.26.000003", package: "" };
  const twins = (second: Record<string, unknown> = {}) => ({ ...card, assemblies: [{ ...assembly, components: [
    twin({ per: "0.48", lot, reserve: { ...lot, quantity: "9.6", total: "14.4", unit: "м" } }), twin({ per: "0.24", lot, name: "Провод Б", lot_from: 0, ...second }),
  ] }] }) as unknown as KitsetCard;

  it("ГРН первой строки держит обе: числа с запятой и единицей, у второй — «общий с первой строкой»", async () => {
    vi.spyOn(kitsetsApi, "lots").mockResolvedValue({ lots: [] });
    show({ card: twins() });
    const pick = screen.getByRole("button", { name: /^PPM\.26\.000003 · резерв 14,4 из 14,4\sм/ });
    expect(pick).toHaveTextContent("PPM.26.000003 · 14,4 из 14,4 м");  // (0,48 + 0,24) × 20
    expect(pick).not.toHaveClass("is-short");
    expect(screen.getByText("общий с первой строкой")).toBeInTheDocument();
    fireEvent.click(pick);
    expect(await screen.findByText(/Нужно на партию: 14,4 м — на 2 строки этого артикула \(9,6 м \+ 4,8 м\)/)).toBeInTheDocument();
    expect(screen.getByText(/Строки названы по-разному: «Имя PLT-1M», «Провод Б»/)).toBeInTheDocument();
  });

  it("резерв меньше нужды обеих строк — ячейка отмечена", () => {
    const short = twins();
    (short.assemblies[0].components[0].reserve as unknown as { total: string }).total = "9.6";
    show({ card: short });
    expect(screen.getByRole("button", { name: /резерв 9,6 из 14,4/ })).toHaveClass("is-short");
  });

  it("прежний ответ сервера без `lot_from`: вторая строка выбора не предлагает, а говорит, где он", () => {
    show({ card: twins({ lot: null, lot_from: undefined }) });
    expect(screen.getByText("ГРН выбирают в первой строке")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /PPM|выбрать/ })).toHaveLength(1);
  });

  it("вторая строка, которую первая не покрывает: ячейка говорит почему", () => {
    const view = show({ card: twins({ lot: null, lot_from: undefined, unit: "шт" }) });
    expect(screen.getByText("своя единица (шт) — резерв не ставится, партию выберите при наборе")).toBeInTheDocument();
    view.unmount();
    show({ card: twins({ lot: null, lot_from: undefined, tolling: true }) });
    expect(screen.getByText("давальческий материал — со склада не берётся")).toBeInTheDocument();
  });

  it("ГРН без резерва: в ячейке коротко и как есть, полностью — в подсказке", () => {
    const one = (patch: Record<string, unknown>) => ({ ...card, assemblies: [{ ...assembly, components: [twin({ lot, ...patch })] }] }) as unknown as KitsetCard;
    const view = show({ card: one({ lot_note: { short: "свободного нет", text: "в партии PPM.26.000003 нет свободного остатка" } }) });
    const cell = screen.getByRole("button", { name: "PPM.26.000003 · в партии PPM.26.000003 нет свободного остатка" });
    expect(cell).toHaveTextContent("PPM.26.000003 · свободного нет");
    expect(cell).toHaveClass("is-short");
    view.unmount();
    show({ card: one({ lot_note: { short: "в заявке 60 м", text: "держит заявка REQ-7: 60 м" } }) });
    expect(screen.getByRole("button", { name: /держит заявка REQ-7: 60 м/ })).not.toHaveClass("is-short");
    expect(screen.queryByText(/резерв при комплектации/)).toBeNull();
  });

  it("неверные числа обеих строк: у каждой свой текст, введённое названо, ячейка указывает на свой отказ", async () => {
    vi.spyOn(projectSpecApi, "saveLines").mockRejectedValue(new ApiError("Количество на 1 шт — число от 0 до 100 000.", 422, { message: "Количество на 1 шт — число от 0 до 100 000.", field: "per" }));
    show({ card: twins() });
    type("На 1 шт PLT-1M, строка 2 из 2", "abc");
    type("На 1 шт PLT-1M, строка 1 из 2", "-1");
    await waitFor(() => expect(screen.getByRole("alert").children).toHaveLength(2));
    const [first, second] = Array.from(screen.getByRole("alert").children);
    expect(first).toHaveTextContent("Не сохранено «PLT-1M» (строка 1 из 2, «Имя PLT-1M»): Количество на 1 шт — число от 0 до 100 000. Введено: «-1».");
    expect(second).toHaveTextContent("(строка 2 из 2, «Провод Б»)");
    expect(second).toHaveTextContent("Введено: «abc»");
    expect(first.id).not.toBe(second.id);
    expect(screen.getByLabelText("На 1 шт PLT-1M, строка 2 из 2")).toHaveAttribute("aria-describedby", second.id);
    expect(second.id).not.toMatch(/\s/);  // по пробелу aria-describedby делится на два id
  });

  it("правка числа строки под ГРН перечитывает карточку: резерв изменился", async () => {
    vi.spyOn(projectSpecApi, "saveLines").mockResolvedValue(ok());
    const reload = vi.fn(async () => undefined);
    show({ card: twins(), reload });
    type("На 1 шт PLT-1M, строка 2 из 2", "1");
    await waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
  });
});

describe("SpecTab — ноутбук и телефон", () => {
  const at = (width: number) => { Object.defineProperty(window, "innerWidth", { configurable: true, value: width }); };
  const linked = () => ({ ...card, assemblies: [{ ...assembly, components: [{ ...component("XHP-4", "1"), link: "https://shop.example/x" }] }] }) as unknown as KitsetCard;
  afterEach(() => at(1024));

  it("1366: ссылка значком с адресом в подсказке; «✎» открывает поле, уход фокуса сохраняет", async () => {
    at(1366);
    const saveLines = vi.spyOn(projectSpecApi, "saveLines").mockResolvedValue(ok());
    show({ card: linked() });
    expect(screen.getByRole("link", { name: "Открыть ссылку XHP-4" })).toHaveAttribute("title", "https://shop.example/x");
    expect(screen.queryByLabelText("Ссылка XHP-4")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Изменить ссылку XHP-4" }));
    type("Ссылка XHP-4", "https://shop.example/y");
    await waitFor(() => expect(saveLines).toHaveBeenCalledTimes(1));
    expect(saveLines.mock.calls[0][1][0]).toMatchObject({ link: "https://shop.example/y", base: { link: "https://shop.example/x" } });
    expect(screen.queryByLabelText("Ссылка XHP-4")).toBeNull();
    expect(screen.getByRole("link", { name: "Открыть ссылку XHP-4" })).toHaveAttribute("href", "https://shop.example/y");
  });

  it("телефон и 27 дюймов: поле с адресом на месте; полное наименование — в подсказке", () => {
    for (const width of [390, 2560]) {
      at(width);
      const view = show({ card: linked() });
      expect(screen.getByLabelText("Ссылка XHP-4")).toHaveValue("https://shop.example/x");
      expect(screen.getByLabelText("Наименование XHP-4")).toHaveAttribute("title", "Имя XHP-4");
      view.unmount();
    }
  });
});

describe("SpecTab — список КБ", () => {
  it("на экране одна КБ и один поиск; щелчок и «›» открывают другую; общее начало названий убрано", () => {
    show18();
    expect(screen.getAllByRole("table")).toHaveLength(1);
    expect(screen.getByLabelText("На 1 шт ART-1")).toBeInTheDocument();
    expect(within(rail()).getAllByRole("button")).toHaveLength(18);
    expect(within(rail()).getByText("07.00")).toBeInTheDocument();
    openKb("КБ7");
    expect(screen.queryByLabelText("На 1 шт ART-1")).toBeNull();
    expect(screen.getByLabelText("На 1 шт ART-7")).toBeInTheDocument();
    expect(within(rail()).getByRole("button", { name: /^КБ7,/ })).toHaveAttribute("aria-current", "true");
    fireEvent.click(screen.getByRole("button", { name: "Следующая КБ" }));
    expect(screen.getByLabelText("На 1 шт ART-8")).toBeInTheDocument();
  });

  it("две сборки с одним индексом: в списке обе, открываются обе", () => {
    const [first, second] = many(2);
    show({ card: { ...card, assemblies: [{ ...first, components: [] }, { ...second, index: "КБ1" }] } as unknown as KitsetCard });
    expect(screen.getByText("В сборке нет позиций.")).toBeInTheDocument();
    fireEvent.click(within(rail()).getAllByRole("button", { name: /^КБ1,/ })[1]);
    expect(screen.getByLabelText("На 1 шт ART-2")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Предыдущая КБ" }));
    expect(screen.queryByLabelText("На 1 шт ART-2")).toBeNull();
  });

  it("у проекта с одной КБ списка нет", () => {
    show();
    expect(screen.queryByRole("navigation", { name: "КБ проекта" })).toBeNull();
    expect(screen.queryByLabelText("КБ проекта")).toBeNull();
  });

  it("правка в ячейке при переходе к другой КБ сохраняется, поздний отказ остаётся за своей строкой", async () => {
    const answer = deferred<ReturnType<typeof ok>>();
    const saveLines = vi.spyOn(projectSpecApi, "saveLines").mockImplementation(() => answer.promise);
    show18();
    fireEvent.change(screen.getByLabelText("На 1 шт ART-1"), { target: { value: "5" } });  // фокус ещё в ячейке
    openKb("КБ2");
    await waitFor(() => expect(saveLines).toHaveBeenCalledTimes(1));
    expect(saveLines.mock.calls[0][1][0]).toMatchObject({ index: "КБ1", art: "ART-1", per: "5" });
    await act(async () => { answer.reject(new ApiError("Нет связи с ERP", 503)); });
    expect(screen.queryByRole("alert")).toBeNull();  // над таблицей КБ2 чужого отказа нет
    expect(screen.getByRole("status")).toHaveTextContent("не сохранено строк: 1 — КБ1");
    expect(within(rail()).getByRole("button", { name: /^КБ1,.*есть несохранённые строки/ })).toBeInTheDocument();
    openKb("КБ1");
    expect(screen.getByLabelText("На 1 шт ART-1")).toHaveValue("5");
    expect(screen.getByRole("alert")).toHaveTextContent("Не сохранено «ART-1»");
  });

  it("несохранённая строка прошлого открытия: сразу открыта её КБ", async () => {
    vi.spyOn(projectSpecApi, "saveLines").mockRejectedValue(new ApiError("Нет связи с ERP", 503));
    const view = show18();
    openKb("КБ5");
    type("На 1 шт ART-5", "9");
    await screen.findByRole("alert");
    view.unmount();
    show18();
    expect(screen.getByLabelText("На 1 шт ART-5")).toHaveValue("9");
  });
});

describe("SpecTab — заявки, которые отличаются", () => {
  const stale = [staleOf("КБ7", "REQ-7"), staleOf("КБ10", "REQ-10"), staleOf("КБ14", "REQ-14")];

  it("одна полоса на проект; свою заявку с «было → нужно» показывает КБ", () => {
    show18({ kit_stale: stale });
    expect(screen.getByText("Заявки 3 КБ отличаются от спецификации")).toBeInTheDocument();
    expect(screen.queryByText(/осталась со старым количеством/)).toBeNull();
    fireEvent.click(screen.getAllByRole("button", { name: "КБ10" })[0]);
    expect(screen.getByText(/REQ-10 \(Новая\)/)).toHaveTextContent("осталась со старым количеством: Корпус — было 14,4, нужно 21 м.");
  });

  it("«Пересчитать 3 заявки»: по одной, отказ в середине называется и остальных не останавливает", async () => {
    const recountKit = vi.spyOn(projectSpecApi, "recountKit").mockImplementation(async (_project, index) => index === "КБ10"
      ? { res: { version: 7, kit: null, kit_error: "позиция под ГРН", reserve_error: "" } } as never
      : { res: { version: 7, kit: { no: `REQ-${index.slice(2)}` }, kit_error: "", reserve_error: "" } } as never);
    const setNote = vi.fn(), setWarning = vi.fn(), reload = vi.fn(async () => undefined);
    show18({ kit_stale: stale }, { setNote, setWarning, reload });
    fireEvent.click(screen.getByRole("button", { name: "Пересчитать 3 заявки…" }));
    expect(recountKit).not.toHaveBeenCalled();
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Пересчитать 3 заявки" }));
    await waitFor(() => expect(reload).toHaveBeenCalledTimes(1));
    expect(recountKit.mock.calls.map((call) => call[1])).toEqual(["КБ7", "КБ10", "КБ14"]);
    expect(setNote).toHaveBeenCalledWith("Пересчитано 2 заявки по спецификации.");
    expect(setWarning).toHaveBeenCalledWith("Заявка REQ-10 (КБ10) не пересчитана: позиция под ГРН");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("экран закрыли посреди пересчёта — следующая заявка не уходит", async () => {
    const answer = deferred<never>();
    const recountKit = vi.spyOn(projectSpecApi, "recountKit").mockImplementation(() => answer.promise);
    const setNote = vi.fn();
    const view = show18({ kit_stale: stale }, { setNote });
    fireEvent.click(screen.getByRole("button", { name: "Пересчитать 3 заявки…" }));
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Пересчитать 3 заявки" }));
    await waitFor(() => expect(recountKit).toHaveBeenCalledTimes(1));
    view.unmount();
    await act(async () => { answer.resolve({ res: { version: 7, kit: { no: "REQ-7" } } } as never); });
    expect(recountKit).toHaveBeenCalledTimes(1);
    expect(setNote).not.toHaveBeenCalled();
  });

  it("изготовленная КБ названа без пересчёта и в общий пересчёт не входит", () => {
    show18({ kit_stale: [stale[0], staleOf("КБ10", "REQ-10", { only_marks: true, old_quantities: false, marks: 1 })],
      kit_made: [{ index: "КБ16", no: "REQ-16", status: "Новая" }] });
    expect(screen.getByText(/Изготовлена целиком: КБ16 \(REQ-16\) — заявка отличается от спецификации, но пересчитывать её не нужно/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Пересчитать \d/ })).toBeNull();  // к пересчёту одна КБ7 — из неё самой
    openKb("КБ16");
    expect(screen.queryByRole("button", { name: /Пересчитать/ })).toBeNull();
  });

  it("изготовленная КБ, где в заявке одна маркировка: совет отменить заявку остаётся", () => {
    show18({ kit_made: [{ index: "КБ16", no: "REQ-16", status: "Новая", only_marks: true }] });
    expect(screen.getByText(/КБ16 \(REQ-16\) — в наборе только маркировка, набирать нечего\. Отмените заявку в «Комплектации», иначе она останется на доске/)).toBeInTheDocument();
    expect(screen.queryByText(/пересчитывать её не нужно/)).toBeNull();
  });

  it("два ответа карточки подряд: пересчитанная в другом окне заявка уходит из полосы, выбранная КБ остаётся", () => {
    const at = (kits: unknown[]) => <DraftProvider store={drafts} userId="u1"><SpecTab card={{ ...card, assemblies: many(18), kit_stale: kits } as unknown as KitsetCard}
      canEdit setNote={vi.fn()} setWarning={vi.fn()} reload={vi.fn(async () => undefined)} /></DraftProvider>;
    const view = render(at(stale));
    openKb("КБ7");
    view.rerender(at(stale.slice(1)));
    view.rerender(at([]));
    expect(screen.queryByText(/отличаются от спецификации/)).toBeNull();
    expect(screen.getByLabelText("На 1 шт ART-7")).toBeInTheDocument();
  });

  it("прежний ответ сервера — без `changes` и `kit_made`: причина прежними словами", () => {
    show({ card: { ...card, kit_stale: [{ index: "КБ1", no: "REQ-1", status: "Новая" }] } as unknown as KitsetCard });
    expect(screen.getByText(/осталась со старым количеством — правка количества в спецификации её не меняет\./)).toBeInTheDocument();
  });
});
