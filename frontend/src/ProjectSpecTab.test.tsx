import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, type KitsetAssembly, type KitsetCard, type KitsetComponent } from "./api";
import { projectSpecApi, type SpecLinesSaved } from "./projectSpecApi";
import { SpecTab } from "./ProjectSpecTab";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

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
  return render(<SpecTab card={card} canEdit setNote={vi.fn()} setWarning={vi.fn()} reload={vi.fn(async () => undefined)} {...props} />);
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
    vi.spyOn(projectSpecApi, "saveLines").mockResolvedValue(ok({ kits: [{ index: "КБ1", no: "REQ.26.0000001", status: "К выдаче" }] }));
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
      .mockResolvedValueOnce(ok({ kits: [{ index: "КБ1", no: "REQ.26.0000001", status: "Новая" }] }))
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
});
