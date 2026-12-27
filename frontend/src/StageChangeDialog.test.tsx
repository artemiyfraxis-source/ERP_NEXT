import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ProjectCloseDialog, StageChangeDialog } from "./StageChangeDialog";
import { ApiError } from "./api";
import type { StagePreview } from "./api";

const progressState = {
  project: "708К.4", kb: "КБ1", run: 200,
  counts: { started: 80, done: null, qc: null, passed: null }, sequence: 4, warnings: [] as string[], unavailable: "",
};

describe("StageChangeDialog quantities", () => {
  it("previews an auto-raise, saves only the edited counter and shows the recorded notice", async () => {
    const applyProgress = vi.fn(async () => ({ ...progressState, sequence: 5, counts: { ...progressState.counts, started: 120, done: 120 }, notices: ["Начато: 80 → 120 (поднято автоматически)."] }));
    render(<StageChangeDialog project="708К.4" kb="КБ1" progressOnly
      loadProgress={async () => progressState} applyProgress={applyProgress} onClose={vi.fn()} />);
    expect(await screen.findByLabelText("Начато")).toHaveValue("80");
    expect(screen.getByLabelText("Готово")).toHaveValue("");
    expect(screen.getByText("Тираж КБ: 200")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Готово"), { target: { value: "120" } });
    expect(screen.getByText(/Начато: 80 → 120/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Сохранить количества" }));
    await waitFor(() => expect(applyProgress).toHaveBeenCalledWith({ done: 120 }, 4, 200));
    expect(await screen.findByLabelText("Начато")).toHaveValue("120");
    expect(screen.getByText("Начато: 80 → 120 (поднято автоматически).")).toBeInTheDocument();
  });

  it("warns about lowering inconsistencies without changing other fields or blocking the save", async () => {
    const state = { ...progressState, counts: { started: 150, done: 140, qc: 130, passed: null } };
    render(<StageChangeDialog project="708К.4" kb="КБ1" progressOnly
      loadProgress={async () => state} applyProgress={vi.fn()} onClose={vi.fn()} />);
    await screen.findByLabelText("Готово");
    fireEvent.change(screen.getByLabelText("Готово"), { target: { value: "20" } });
    expect(screen.getByLabelText("На ОТК")).toHaveValue("130");
    expect(screen.getByText(/На ОТК: 130 больше «Готово»: 20/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Сохранить количества" })).toBeEnabled();
    for (const bad of ["-1", "201", "1.5", "не число"]) {
      fireEvent.change(screen.getByLabelText("Готово"), { target: { value: bad } });
      expect(screen.getByRole("button", { name: "Сохранить количества" })).toBeDisabled();
    }
  });

  it("shows unknown run honestly and never offers a save", async () => {
    render(<StageChangeDialog project="708К.4" kb="КБ1" progressOnly
      loadProgress={async () => ({ ...progressState, run: null, unavailable: "Тираж КБ не задан." })}
      applyProgress={vi.fn()} onClose={vi.fn()} />);
    expect(await screen.findByText("Тираж КБ не задан.")).toBeInTheDocument();
    expect(screen.getByText("Тираж КБ: —")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Сохранить количества" })).toBeDisabled();
  });

  it("disables another save when the current run disappears during a failed update", async () => {
    const loadProgress = vi.fn().mockResolvedValueOnce(progressState)
      .mockResolvedValue({ ...progressState, run: null, sequence: 5, unavailable: "Тираж КБ не задан." });
    const applyProgress = vi.fn(async () => { throw new Error("Тираж КБ изменился — обновите и повторите."); });
    render(<StageChangeDialog project="708К.4" kb="КБ1" progressOnly
      loadProgress={loadProgress} applyProgress={applyProgress} onClose={vi.fn()} />);
    await screen.findByLabelText("Начато");
    fireEvent.change(screen.getByLabelText("Начато"), { target: { value: "100" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить количества" }));
    expect(await screen.findByText("Тираж КБ: —")).toBeInTheDocument();
    expect(screen.getByText("Тираж КБ не задан.")).toBeInTheDocument();
    expect(screen.getByText("Тираж КБ изменился — обновите и повторите.")).toBeInTheDocument();
    expect(screen.getByLabelText("Начато")).toHaveValue("80");
    expect(screen.getByRole("button", { name: "Сохранить количества" })).toBeDisabled();
    expect(applyProgress).toHaveBeenCalledExactlyOnceWith({ started: 100 }, 4, 200);
  });
});

const preview = (over: Partial<StagePreview> = {}): StagePreview => ({
  project: "708К.4", value: "Отгружено", kb: "", direction: "forward", reason_required: false, error: "", message: "",
  terminal: "", blocker: "", warnings: [],
  kbs: [
    { kb: "КБ1", label: "КБ1", from: "В работе", to: "Отгружено", skipped: ["КБ на складе"], change: true, note: "", warnings: [] },
    { kb: "КБ2", label: "КБ2", from: "Отгружено", to: "Отгружено", skipped: [], change: false, note: "Выше выбранного этапа — не понижаем", warnings: [] },
  ],
  ...over,
});

function open(data: StagePreview, apply = vi.fn(async (_reason: string, _token: string, _confirm: boolean, _notReady: boolean) => {})) {
  const onClose = vi.fn();
  render(<StageChangeDialog project="708К.4" current="В работе" value="Отгружено" loadPreview={async () => data} apply={apply} onClose={onClose} />);
  return { apply, onClose };
}

describe("StageChangeDialog", () => {
  it("forward: shows from → to, skipped stages and notes, reason optional", async () => {
    const { apply } = open(preview());
    expect(await screen.findByText("пропущены: КБ на складе")).toBeTruthy();
    expect(screen.getByText("В работе → Отгружено")).toBeTruthy();
    expect(screen.getByText("Выше выбранного этапа — не понижаем")).toBeTruthy();
    expect(screen.getByText("Причина (необязательно)")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Сменить этап" }));
    await waitFor(() => expect(apply).toHaveBeenCalledWith("", "", false, false));
  });

  it("back: needs a reason before the confirm is enabled", async () => {
    const { apply } = open(preview({ direction: "back", reason_required: true }));
    const confirm = await screen.findByRole("button", { name: "Сменить этап" });
    expect(screen.getByText("Причина (обязательно: этап назад)")).toBeTruthy();
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Причина смены этапа"), { target: { value: "  нажали не туда " } });
    expect(confirm).toBeEnabled();
    fireEvent.click(confirm);
    await waitFor(() => expect(apply).toHaveBeenCalledWith("нажали не туда", "", false, false));
  });

  it("error from the preview is shown and disables the confirm", async () => {
    open(preview({ error: "Проект закрыт — сначала верните в работу.", direction: "none" }));
    expect(await screen.findByText("Проект закрыт — сначала верните в работу.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Сменить этап" })).toBeDisabled();
  });

  it("shows warnings and says there is nothing to close", async () => {
    open(preview({ warnings: ["Активный блокер «СТОП» — смена этапа его не снимает."], kbs: [
      { kb: "КБ1", label: "КБ1", from: "В работе", to: "Отгружено", skipped: [], change: true, note: "", warnings: ["Есть открытые задания цеха: 2"] },
    ] }));
    expect(await screen.findByText("Активный блокер «СТОП» — смена этапа его не снимает.")).toBeTruthy();
    expect(screen.getByText("Есть открытые задания цеха: 2")).toBeTruthy();
    expect(screen.getByText("Меняется только этап, остальное не трогаем.")).toBeTruthy();
  });

  it("server refusal on apply stays in the dialog and reloads the preview", async () => {
    const load = vi.fn(async () => preview());
    const apply = vi.fn(async () => { throw new Error("Этапы проекта только что изменили — обновите и повторите."); });
    render(<StageChangeDialog project="708К.4" current="В работе" value="Отгружено" loadPreview={load} apply={apply} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Сменить этап" }));
    expect(await screen.findByText("Этапы проекта только что изменили — обновите и повторите.")).toBeTruthy();
    await waitFor(() => expect(load).toHaveBeenCalledTimes(2));
  });

  it("Отмена and Escape close without writing", async () => {
    const { apply, onClose } = open(preview());
    await screen.findByRole("button", { name: "Сменить этап" });
    fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(2);
    expect(apply).not.toHaveBeenCalled();
  });

  const cascade = (): Partial<StagePreview> => ({
    close: [
      { kind: "kit_request", id: "r1", label: "Заявка на комплектацию 0412 · снимается резерв с 9 поз.", qty: "1", unit: "" },
      { kind: "kit_request", id: "r2", label: "Заявка на комплектацию 0413 (довыдача) · снимается резерв с 5 поз.", qty: "1", unit: "" },
      { kind: "task", id: "t1", label: "Задание 77 · Резка", qty: "10", unit: "шт" },
    ],
    keep: [{ kind: "task", label: "Задание 78", reason: "По заданию идёт работа (смена открыта) — остаётся, не мешает переносу." }],
    totals: { tasks: 1, kit_requests: 2, reserves: 0, close: 3, keep: 1 },
    preview_token: "tok-1",
  });

  it("forward with closes: groups with counts and returned reserve, keeps with reasons, token sent", async () => {
    const { apply } = open(preview(cascade()));
    expect(await screen.findByText("Будет закрыто")).toBeTruthy();
    expect(screen.getByText("Заявки на комплектацию: 2")).toBeTruthy();
    expect(screen.getByText("(вернётся резерв 14 поз.)")).toBeTruthy();
    expect(screen.getByText("Задания цеха: 1")).toBeTruthy();
    expect(screen.getByText("Заявка на комплектацию 0412")).toBeTruthy();
    expect(screen.getByText("Остаётся как есть (переносу не мешает): 1")).toBeTruthy();
    expect(screen.getByText(/По заданию идёт работа/)).toBeTruthy();
    expect(screen.queryByText("Меняется только этап, остальное не трогаем.")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Сменить этап и закрыть 3" }));
    await waitFor(() => expect(apply).toHaveBeenCalledWith("", "tok-1", false, false));
  });

  it("backward: shows the server note and a plain confirm", async () => {
    open(preview({ direction: "back", reason_required: true, cascade_note: "Назад ничего не открывается", warnings: ["Назад ничего не открывается"] }));
    expect(await screen.findAllByText("Назад ничего не открывается")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Сменить этап" })).toBeTruthy();
    expect(screen.queryByText("Будет закрыто")).toBeNull();
  });

  it("409 on apply with a token: dialog stays, server message shown, preview reloaded with the new token", async () => {
    let n = 0;
    const load = vi.fn(async () => preview({ ...cascade(), preview_token: `tok-${++n}` }));
    const apply = vi.fn(async (_r: string, _t: string, _c: boolean) => { throw new Error("Этапы проекта или связанные задания изменились — обновите и повторите"); });
    render(<StageChangeDialog project="708К.4" current="В работе" value="Отгружено" loadPreview={load} apply={apply} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Сменить этап и закрыть 3" }));
    expect(await screen.findByText(/связанные задания изменились/)).toBeTruthy();
    await waitFor(() => expect(load).toHaveBeenCalledTimes(2));
    expect(apply).toHaveBeenCalledWith("", "tok-1", false, false);
    fireEvent.click(await screen.findByRole("button", { name: "Сменить этап и закрыть 3" }));
    await waitFor(() => expect(apply).toHaveBeenLastCalledWith("", "tok-2", false, false));
  });
});

describe("StageChangeDialog — задания с выполненной работой (владелец 02.12.2026)", () => {
  const worked = (token = "tok-1"): Partial<StagePreview> => ({
    close: [
      { kind: "task", id: "t1", label: "Задание ПЗ-0083 · Жгут", qty: "10", unit: "шт", worked: true, work: "операции: 12 шт сдано, коробки: 2" },
      { kind: "task", id: "t2", label: "Задание ПЗ-0085 · Жгут", qty: "10", unit: "шт", worked: false, work: "" },
    ],
    keep: [], totals: { tasks: 2, kit_requests: 0, reserves: 0, close: 2, keep: 0 }, preview_token: token,
  });
  const refusal = () => new ApiError("Будут отменены задания с выполненной работой: ПЗ-0083 (операции: 12 шт сдано, коробки: 2).", 409, {
    code: "worked_tasks", message: "Будут отменены задания с выполненной работой: ПЗ-0083 (операции: 12 шт сдано, коробки: 2).",
    tasks: [{ id: "t1", number: "ПЗ-0083", name: "Жгут", work: "операции: 12 шт сдано, коробки: 2" }], preview_token: "tok-409",
  });

  it("lists them up front and sends confirm_cancel only after the box is ticked", async () => {
    const { apply } = open(preview(worked()));
    const block = await screen.findByRole("alert", { name: "Задания с выполненной работой" });
    expect(block).toHaveTextContent("Будут отменены задания с выполненной работой:");
    expect(block).toHaveTextContent("ПЗ-0083 · Жгут (операции: 12 шт сдано, коробки: 2)");
    expect(block).not.toHaveTextContent("ПЗ-0085");
    const confirm = screen.getByRole("button", { name: "Сменить этап и закрыть 2" });
    expect(confirm).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: "Отменить задания с выполненной работой" }));
    expect(confirm).toBeEnabled();
    fireEvent.click(confirm);
    await waitFor(() => expect(apply).toHaveBeenCalledExactlyOnceWith("", "tok-1", true, false));
  });

  it("a 409 with the list shows the same confirmation and retries with confirm_cancel", async () => {
    const load = vi.fn().mockResolvedValueOnce(preview({ ...worked(), close: [], totals: undefined, preview_token: "tok-1" }))
      .mockResolvedValue(preview(worked("tok-2")));
    const apply = vi.fn().mockRejectedValueOnce(refusal()).mockResolvedValue(undefined);
    render(<StageChangeDialog project="831К.1" kb="КБ1" current="Готово" value="Принято складом" loadPreview={load} apply={apply} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Сменить этап" }));
    const block = await screen.findByRole("alert", { name: "Задания с выполненной работой" });
    expect(block).toHaveTextContent("ПЗ-0083");
    await waitFor(() => expect(load).toHaveBeenCalledTimes(2));
    expect(screen.queryByText(/Подтвердите отмену/)).toBeNull();
    fireEvent.click(await screen.findByRole("checkbox", { name: "Отменить задания с выполненной работой" }));
    fireEvent.click(screen.getByRole("button", { name: "Сменить этап и закрыть 2" }));
    await waitFor(() => expect(apply).toHaveBeenLastCalledWith("", "tok-2", true, false));
  });

  it("a 409 list the reloaded preview does not flag still needs the tick and uses the token from the refusal", async () => {
    const load = vi.fn(async () => preview({ preview_token: "tok-1" }));
    const apply = vi.fn().mockRejectedValueOnce(refusal()).mockResolvedValue(undefined);
    render(<StageChangeDialog project="831К.1" current="Готово" value="Принято складом" loadPreview={load} apply={apply} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Сменить этап" }));
    expect(await screen.findByRole("alert", { name: "Задания с выполненной работой" })).toHaveTextContent("ПЗ-0083 · Жгут (операции: 12 шт сдано, коробки: 2)");
    await waitFor(() => expect(load).toHaveBeenCalledTimes(2));
    expect(await screen.findByRole("button", { name: "Сменить этап" })).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: "Отменить задания с выполненной работой" }));
    fireEvent.click(screen.getByRole("button", { name: "Сменить этап" }));
    await waitFor(() => expect(apply).toHaveBeenLastCalledWith("", "tok-409", true, false));
  });
});

describe("StageChangeDialog — перевод в «ОТК», когда не всё сделано (владелец 03.12.2026)", () => {
  const row = { item_index: "КБ1", label: "КБ1", name: "Жгут", planned: "10", made: "4", boxed: "0", text: "сделано 4 из 10, в коробках 0" };
  const refusal = () => new ApiError("Не всё сделано: КБ1 — сделано 4 из 10, в коробках 0. Подтвердите перевод в «ОТК».", 409, {
    code: "not_ready", message: "Не всё сделано", tasks: [], not_ready: [row], preview_token: "tok-409",
  });
  const qc = (data: StagePreview, apply = vi.fn(async (_reason: string, _token: string, _cancel: boolean, _notReady: boolean) => {})) => {
    render(<StageChangeDialog project="831К.1" kb="КБ1" current="Готово" value="ОТК" loadPreview={async () => data} apply={apply} onClose={() => {}} />);
    return apply;
  };

  it("lists the КБ one value per column and sends confirm_not_ready only after the box is ticked", async () => {
    const apply = qc(preview({ not_ready: [row], preview_token: "tok-1" }));
    const block = await screen.findByRole("alert", { name: "КБ, не готовые к ОТК" });
    expect(block).toHaveTextContent("Сделано (посл. операция)");
    const cells = Array.from(block.querySelectorAll("tbody td, tbody th")).map((cell) => cell.textContent);
    expect(cells).toEqual(["КБ1", "Жгут", "4", "10", "0"]);
    const submit = screen.getByRole("button", { name: "Сменить этап" });
    expect(submit).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: "Перевести в ОТК, хотя не всё сделано" }));
    expect(submit).toBeEnabled();
    fireEvent.click(submit);
    await waitFor(() => expect(apply).toHaveBeenCalledExactlyOnceWith("", "tok-1", false, true));
  });

  it("a ready КБ shows no list and no box, and the save does not wait", async () => {
    const apply = qc(preview({ not_ready: [], preview_token: "tok-1" }));
    fireEvent.click(await screen.findByRole("button", { name: "Сменить этап" }));
    expect(screen.queryByRole("checkbox", { name: "Перевести в ОТК, хотя не всё сделано" })).toBeNull();
    await waitFor(() => expect(apply).toHaveBeenCalledExactlyOnceWith("", "tok-1", false, false));
  });

  it("a 409 not_ready the preview did not show asks for the same tick and retries with the token of the refusal", async () => {
    const load = vi.fn(async () => preview({ preview_token: "tok-1" }));
    const apply = vi.fn().mockRejectedValueOnce(refusal()).mockResolvedValue(undefined);
    render(<StageChangeDialog project="831К.1" kb="КБ1" current="Готово" value="ОТК" loadPreview={load} apply={apply} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Сменить этап" }));
    expect(await screen.findByRole("alert", { name: "КБ, не готовые к ОТК" })).toHaveTextContent("Жгут");
    await waitFor(() => expect(load).toHaveBeenCalledTimes(2));
    expect(await screen.findByRole("button", { name: "Сменить этап" })).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: "Перевести в ОТК, хотя не всё сделано" }));
    fireEvent.click(screen.getByRole("button", { name: "Сменить этап" }));
    await waitFor(() => expect(apply).toHaveBeenLastCalledWith("", "tok-409", false, true));
  });

  it("both lists in one 409 need both ticks", async () => {
    const both = new ApiError("оба", 409, {
      code: "worked_tasks", message: "оба", preview_token: "tok-409", not_ready: [row],
      tasks: [{ id: "t1", number: "ПЗ-0083", name: "Жгут", work: "коробки: 2" }],
    });
    const load = vi.fn(async () => preview({ preview_token: "tok-1" }));
    const apply = vi.fn().mockRejectedValueOnce(both).mockResolvedValue(undefined);
    render(<StageChangeDialog project="831К.1" kb="КБ1" current="Готово" value="Принято складом" loadPreview={load} apply={apply} onClose={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Сменить этап" }));
    await screen.findByRole("alert", { name: "КБ, не готовые к ОТК" });
    await screen.findByRole("alert", { name: "Задания с выполненной работой" });
    await waitFor(() => expect(load).toHaveBeenCalledTimes(2));
    fireEvent.click(screen.getByRole("checkbox", { name: "Отменить задания с выполненной работой" }));
    expect(screen.getByRole("button", { name: "Сменить этап" })).toBeDisabled();
    fireEvent.click(screen.getByRole("checkbox", { name: "Перевести в ОТК, хотя не всё сделано" }));
    fireEvent.click(screen.getByRole("button", { name: "Сменить этап" }));
    await waitFor(() => expect(apply).toHaveBeenLastCalledWith("", "tok-409", true, true));
  });
});

describe("StageChangeDialog — возврат отменённого проекта (проверка плана 08.12, F1)", () => {
  it("a cancelled project goes back to work although the КБ stages do not change", async () => {
    const apply = vi.fn(async () => {});
    render(<StageChangeDialog project="621К.2" current="Отменён" value="авто" apply={apply} onClose={vi.fn()}
      loadPreview={async () => preview({ direction: "none", terminal: "Отменён", message: "Этап и так по факту", kbs: [], warnings: ["Проект закрыт («Отменён») — смена этапа вернёт его в работу."] })} />);
    const back = await screen.findByRole("button", { name: "Вернуть в работу" });
    expect(screen.getByRole("heading", { name: "Вернуть проект в работу · 621К.2" })).toBeInTheDocument();
    expect(screen.getByText("Этап после возврата: Авто (по фактам)")).toBeInTheDocument();
    expect(screen.queryByText("Отменён → Авто (по фактам)")).toBeNull();
    expect(screen.getByText("Проект закрыт («Отменён») — смена этапа вернёт его в работу.")).toBeInTheDocument();
    expect(screen.queryByText("Этап и так по факту")).toBeNull();
    expect(back).toBeEnabled();
    fireEvent.click(back);
    await waitFor(() => expect(apply).toHaveBeenCalledWith("", "", false, false));
  });

  it("an open project with nothing to change still cannot be applied", async () => {
    open(preview({ direction: "none", terminal: "", message: "Этап и так по факту" }));
    expect(await screen.findByText("Этап и так по факту")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Сменить этап" })).toBeDisabled();
  });
});

describe("StageChangeDialog quantities — saved state and Esc (PRJ-06)", () => {
  it("says what was saved, keeps the focus in the window and Esc still closes it", async () => {
    const onClose = vi.fn();
    const applyProgress = vi.fn(async () => ({ ...progressState, sequence: 5, counts: { ...progressState.counts, started: 10 } }));
    render(<StageChangeDialog project="708К.4" kb="КБ1" progressOnly
      loadProgress={async () => progressState} applyProgress={applyProgress} onClose={onClose} />);
    const started = await screen.findByLabelText("Начато");
    started.focus();
    fireEvent.change(started, { target: { value: "10" } });
    fireEvent.submit(started.closest("form")!);
    expect(await screen.findByRole("status")).toHaveTextContent("Сохранено: Начато 10.");
    expect(started).not.toBeDisabled();
    expect(document.activeElement).not.toBe(document.body);
    // Фокус ушёл на страницу (кнопку погасили) — Esc всё равно закрывает окно.
    (document.activeElement as HTMLElement).blur();
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(onClose).toHaveBeenCalled();
  });
});

describe("ProjectCloseDialog — отмена проекта с причиной (PRJ-11, F3)", () => {
  it("needs a reason, sends it trimmed and keeps a server refusal inside the window", async () => {
    const apply = vi.fn(async (_reason: string) => { throw new Error("Отменить проект или вернуть его в работу может только тот, кому «Проекты» открыты на правку."); });
    const onClose = vi.fn();
    render(<ProjectCloseDialog project="713К.4" value="Отменён" apply={apply} onClose={onClose} />);
    const dialog = screen.getByRole("dialog", { name: "Отменить проект 713К.4" });
    expect(screen.getByRole("heading", { name: "Отменить проект 713К.4?" })).toBeInTheDocument();
    const confirm = screen.getByRole("button", { name: /^Отменить проект / });
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Причина отмены проекта"), { target: { value: "   " } });
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Причина отмены проекта"), { target: { value: "  заказчик отказался " } });
    fireEvent.click(confirm);
    await waitFor(() => expect(apply).toHaveBeenCalledWith("заказчик отказался"));
    expect(await screen.findByRole("alert")).toHaveTextContent("«Проекты» открыты на правку");
    expect(dialog).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
    // Причина набрана — «Отмена» сначала спрашивает, введённое не теряется молча (стандарт окон 09.12.2026).
    fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByText(/Закрыть без сохранения\?/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Закрыть без сохранения" }));
    expect(onClose).toHaveBeenCalled();
  });

  it("is a standard window: × in the header, no «Закрыть» button, Esc asks while a reason is typed", () => {
    const onClose = vi.fn();
    render(<ProjectCloseDialog project="713К.4" value="Отменён" apply={vi.fn()} onClose={onClose} />);
    expect(screen.queryByRole("button", { name: "Закрыть" })).toBeNull();
    const footer = screen.getByRole("button", { name: /^Отменить проект / }).closest("footer")!;
    expect(footer.querySelector("button.primary.danger")).not.toBeNull();
    fireEvent.keyDown(screen.getByLabelText("Причина отмены проекта"), { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("asks before Esc and × drop a typed reason", () => {
    const onClose = vi.fn();
    render(<ProjectCloseDialog project="713К.4" value="Отменён" apply={vi.fn()} onClose={onClose} />);
    fireEvent.change(screen.getByLabelText("Причина отмены проекта"), { target: { value: "дубль заказа" } });
    fireEvent.keyDown(screen.getByLabelText("Причина отмены проекта"), { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByText(/Закрыть без сохранения\?/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Вернуться к правке" }));
    fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
    expect(screen.getByText(/Закрыть без сохранения\?/)).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
  });
});

describe("ProjectCloseDialog — что отмена не закроет (обход 26.12.2026, PRJ-07)", () => {
  const answer = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  const open = [
    { kind: "kit_request", id: "r1", label: "REQ.26.0000004 · КБ1 · Набирается · в резерве 3 поз." },
    { kind: "task", id: "t1", label: "ПЗ-0083 · КБ1 · Жгут · идёт работа" },
    { kind: "shipment", id: "s1", label: "PL803К.1-1 · КБ1 · Упакована" },
  ];
  const show = (project = "803К.1") => render(<ProjectCloseDialog project={project} value="Отменён" apply={vi.fn()} onClose={vi.fn()} />);

  it("lists open kit requests with their reserve and shop tasks, and where to close them", async () => {
    const calls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => { calls.push(decodeURIComponent(String(input))); return answer({ open }); }));
    show();
    const part = await screen.findByRole("status", { name: "Останется открытым" });
    expect(part).toHaveTextContent("Заявки на комплектацию: 1 (отменить — «Комплектация и выдача»)");
    expect(part).toHaveTextContent("REQ.26.0000004 · КБ1 · Набирается · в резерве 3 поз.");
    expect(part).toHaveTextContent("Задания цеха: 1 (отменить — «Ресурсное планирование»)");
    expect(part).toHaveTextContent("Отправки, которые не уехали: 1 (отменить — «Приёмка с производства»)");
    expect(part).toHaveTextContent("PL803К.1-1 · КБ1 · Упакована");
    expect(part).not.toHaveTextContent("Резерв ГРН");
    expect(calls).toEqual(["/api/techcards/kitsets/803К.1/status/preview?value=Отменён&kb="]);
  });

  it("says so when nothing is open", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => answer({ open: [] })));
    show();
    expect(await screen.findByText(/Открытых заявок на комплектацию, резерва, заданий цеха и не уехавших отправок у проекта нет/)).toBeTruthy();
  });

  it.each([["old server", 422, { detail: "Неизвестный этап" }], ["old shape", 200, { kbs: [] }]])("%s: says it could not read the list, never «ничего нет», and still cancels", async (_name, status, body) => {
    vi.stubGlobal("fetch", vi.fn(async () => answer(body, status as number)));
    const apply = vi.fn(async () => undefined);
    render(<ProjectCloseDialog project="803К.1" value="Отменён" apply={apply} onClose={vi.fn()} />);
    expect(await screen.findByText(/прочитать не удалось/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Причина отмены проекта"), { target: { value: "заказчик отказался" } });
    fireEvent.click(screen.getByRole("button", { name: "Отменить проект 803К.1" }));
    await waitFor(() => expect(apply).toHaveBeenCalledWith("заказчик отказался"));
  });

  it("without the right to projects asks the plan; a late answer about another project is not shown", async () => {
    const pending: Array<(value: Response) => void> = [];
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = decodeURIComponent(String(input));
      if (url.includes("803К.1")) return new Promise<Response>((resolve) => pending.push(resolve));
      return Promise.resolve(url.startsWith("/api/techcards") ? answer({ detail: "нет доступа" }, 403) : answer({ open: [open[1]] }));
    }));
    const { rerender } = show();
    rerender(<ProjectCloseDialog project="804К.1" value="Отменён" apply={vi.fn()} onClose={vi.fn()} />);
    expect(await screen.findByText("ПЗ-0083 · КБ1 · Жгут · идёт работа")).toBeTruthy();
    pending.forEach((resolve) => resolve(answer({ open: [open[0]] })));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(screen.queryByText(/REQ\.26\.0000004/)).toBeNull();
  });
});
