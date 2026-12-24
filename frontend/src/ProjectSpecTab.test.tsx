import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, kitsetsApi, type KitsetAssembly, type KitsetCard, type KitsetComponent } from "./api";
import { projectSpecApi, type SpecLinesSaved } from "./projectSpecApi";
import { SpecTab } from "./ProjectSpecTab";
import { DraftProvider, DraftStore } from "./formDrafts";

let drafts = new DraftStore();
const KEPT = "spec-unsaved:713К.4";
afterEach(() => { cleanup(); vi.restoreAllMocks(); drafts = new DraftStore(); });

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

function type(label: string, value: string) {
  const input = screen.getByLabelText(label);
  fireEvent.change(input, { target: { value } });
  fireEvent.blur(input);
}

describe("SpecTab — сохранение строк по очереди", () => {
  it("быстрые правки двух строк уходят по одной, следующая — после ответа, с последними значениями", async () => {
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
    expect(await screen.findByText(/Заявка на комплектацию REQ\.26\.0000001 \(К выдаче\) по КБ1 осталась со старым количеством/)).toBeInTheDocument();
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
    expect(await screen.findByText(/REQ\.26\.0000001 \(Новая\) по КБ1: 2 поз\. названы не как в спецификации \(«Синий», «Красный»\)\. «Пересчитать» заменит ожидающие; позиции под ГРН сначала освободите в «Комплектации»\./)).toBeInTheDocument();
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
