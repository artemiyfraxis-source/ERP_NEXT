import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useEffect } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError, type ProductionOperation, type ProductionOperator, type ProductionTask } from "./api";
import { StageAssignWindow, weekLoadSeconds } from "./StageAssignWindow";

vi.mock("./ProductionMachinePicker", () => ({
  ProductionMachinePicker: ({ selectionKey, onChange }: { selectionKey: string; onChange: (value: { key: string; ready: boolean; bindings: undefined }) => void }) => {
    useEffect(() => { onChange({ key: selectionKey, ready: true, bindings: undefined }); }, [selectionKey]);
    return null;
  },
}));
const assign = vi.fn();
vi.mock("./taskCardApi", async (original) => ({ ...(await original<typeof import("./taskCardApi")>()), assignChecked: (...args: unknown[]) => assign(...args) }));

const NAMES = ["Волков Дмитрий", "Смирнова Елена", "Иванов Пётр", "Сидорова Анна", "Кузнецов Олег", "Петров Сергей", "Орлова Мария",
  "Белов Игорь", "Громова Ольга", "Захаров Илья", "Новикова Светлана", "Фёдоров Андрей", "Крылова Нина"];
const operators: ProductionOperator[] = NAMES.map((name, index) => ({ id: `op-${index}`, name, site: "ЦАР" }));
const stage = (position: number, stageName: string, ids: string[], start: string | null, finish: string | null): ProductionOperation => ({
  id: `st-${position}`, position, code: "PRS_FAKRA", stage: stageName, description: "", seconds_per_unit: "60", setup_seconds: "0", norm_seconds: 5400,
  operator_ids: ids, planned_start: start, planned_finish: finish, assigned_by: null,
});
const task = (id: string, number: string, operations: ProductionOperation[]): ProductionTask => ({
  id, number, version: 3, created_at: "2026-12-14T09:00:00+01:00", project: "716К.1", item: "716К.1.КБ1", name: "Кабель", quantity: 12,
  fulfillment_request_id: null, deadline: null, status: "Запущено", launched_by: "Мастер", planned_start: null, planned_finish: null, assigned: 0, operations,
});
const target = task("t-4", "ПЗ-0004", Array.from({ length: 12 }, (_, index) => stage(index + 1, index === 6 ? "Монтаж терминалов (А)" : `Этап ${index + 1}`, [], null, null)));
const other = task("t-2", "ПЗ-0002", [stage(3, "Обжим", ["op-0"], "2026-12-15T09:00:00+01:00", "2026-12-15T17:00:00+01:00")]);

const plan = (extra: object = {}) => ({ task: target, warnings: [], dry: true, plan: { start: "2026-12-17T14:20:00+01:00", finish: "2026-12-17T17:30:00+01:00", warnings: [], ...extra } });

function open(mutate = vi.fn(async (_key: string, run: () => Promise<unknown>) => { await run(); }), close = vi.fn()) {
  render(<StageAssignWindow task={target} operation={target.operations[6]} tasks={[target, other]} operators={operators} skills={[]}
    absences={[{ operator_id: "op-8", from_date: "2026-12-14", to_date: "2026-12-21", kind: "Отпуск" }]}
    holidays={[]} week={0} busy={false} mutate={mutate} close={close} />);
  return { mutate, close };
}

// Окно считает «эту неделю» от текущей даты, а данные теста лежат в неделе 14–20.12.2026: часы закреплены,
// подменяется только Date — таймеры остаются настоящими, иначе findBy* не дождётся.
beforeEach(() => { vi.useFakeTimers({ toFake: ["Date"] }); vi.setSystemTime(new Date("2026-12-16T10:00:00+01:00")); });
afterEach(() => { assign.mockReset(); vi.useRealTimers(); });

it("opens as a window named after the stage with every person on one line next to their checkbox", async () => {
  assign.mockResolvedValue(plan());
  open();
  const dialog = await screen.findByRole("dialog", { name: "Назначить этап 7 «Монтаж терминалов (А)»" });
  expect(within(dialog).getAllByRole("checkbox")).toHaveLength(13);
  const box = within(dialog).getByLabelText("Назначить Волков Дмитрий");
  // Имя — в той же подписи, что и флажок: не переносится далеко от него.
  expect(box.closest("label")?.textContent).toBe("Волков Дмитрий");
  expect(within(dialog).getByLabelText(/Старт этапа 7/)).toBeInTheDocument();
});

it("shows the week load of each person and the absence", async () => {
  assign.mockResolvedValue(plan());
  open();
  await screen.findByRole("dialog");
  const rows = screen.getAllByTestId("gantt-row");
  expect(within(rows[0]).getByTitle("Занято на этой неделе")).toHaveTextContent("8,0 ч");
  expect(within(rows[8]).getByTitle("Занято на этой неделе")).toHaveTextContent("отпуск");
  expect(within(rows[1]).getByTitle("Занято на этой неделе")).toHaveTextContent("—");
});

it("sends the typed start with the shop's offset, in the dry preview and in the real assignment", async () => {
  assign.mockImplementation(async (_t, _o, _v, _ids, _start, options) => plan({ saved: true, dry: options.dry }));
  const { close } = open();
  await screen.findByRole("dialog");
  fireEvent.click(screen.getByLabelText("Назначить Иванов Пётр"));
  fireEvent.change(screen.getByLabelText("Старт этапа 7"), { target: { value: "2026-12-17T10:00" } });
  await waitFor(() => expect(assign.mock.calls.at(-1)?.[4]).toBe("2026-12-17T10:00:00+01:00"), { timeout: 2000 });
  expect(assign.mock.calls.at(-1)?.[5]).toMatchObject({ dry: true });
  fireEvent.click(screen.getByRole("button", { name: "Назначить" }));
  await waitFor(() => expect(close).toHaveBeenCalled());
  expect(assign.mock.calls.at(-1)?.[4]).toBe("2026-12-17T10:00:00+01:00");
  expect(assign.mock.calls.at(-1)?.[5]?.dry).toBeFalsy();
});

it("shows the server's 422 sentence as it is and hands it to the page on save", async () => {
  assign.mockRejectedValue(new ApiError("Обновите страницу", 422, "Обновите страницу"));
  const refused: unknown[] = [];
  const { close } = open(vi.fn(async (_key: string, run: () => Promise<unknown>) => { try { await run(); } catch (reason) { refused.push(reason); } }));
  await screen.findByRole("dialog");
  fireEvent.click(screen.getByLabelText("Назначить Иванов Пётр"));
  expect(await screen.findByText("Обновите страницу", {}, { timeout: 2000 })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Назначить" }));
  await waitFor(() => expect(refused).toHaveLength(1));
  expect((refused[0] as Error).message).toBe("Обновите страницу");
  expect(close).not.toHaveBeenCalled();
});

it("sends the same assignment as before: a dry preview, then the real one with confirm=false", async () => {
  assign.mockImplementation(async (_t, _o, _v, _ids, _start, options) => plan({ saved: true, dry: options.dry }));
  const { close } = open();
  await screen.findByRole("dialog");
  fireEvent.click(screen.getByLabelText("Назначить Иванов Пётр"));
  expect(await screen.findByText(/первое свободное время: 17\.12 14:20/, {}, { timeout: 2000 })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Назначить" }));
  await waitFor(() => expect(close).toHaveBeenCalled());
  const calls = assign.mock.calls.map((call) => [call[0], call[1], call[2], call[3], call[4], Boolean(call[5]?.dry), call[5]?.confirm]);
  expect(calls.at(-1)).toEqual(["t-4", "st-7", 3, ["op-2"], null, false, false]);
  expect(calls.some((call) => call[5] === true)).toBe(true);
});

it("asks about the start warnings in the same window and resends with confirm", async () => {
  assign.mockImplementation(async (_t, _o, _v, _ids, _start, options) => plan({ dry: options.dry, saved: options.dry || options.confirm === true,
    notices: [{ kind: "past", text: "Старт в прошлом" }], warnings: ["Старт в прошлом"] }));
  const { close } = open();
  await screen.findByRole("dialog");
  fireEvent.click(screen.getByLabelText("Назначить Иванов Пётр"));
  await screen.findByText(/первое свободное время/, {}, { timeout: 2000 });
  fireEvent.click(screen.getByRole("button", { name: "Назначить" }));
  const ask = await screen.findByRole("dialog", { name: "Назначить с предупреждениями?" });
  expect(close).not.toHaveBeenCalled();
  fireEvent.click(within(ask).getByRole("button", { name: "Назначить всё равно" }));
  await waitFor(() => expect(close).toHaveBeenCalled());
  expect(assign.mock.calls.filter((call) => !call[5]?.dry).map((call) => call[5].confirm)).toEqual([false, true]);
});

it("counts only the shift hours of the shown week", () => {
  const bars = [
    { start: "2026-12-14T08:00:00", finish: "2026-12-14T10:00:00" },
    { start: "2026-12-20T09:00:00", finish: "2026-12-21T12:00:00" },
  ];
  // Пн 9–10 = 1 ч; вс 9:00–17:30 = 8,5 ч; пн следующей недели в неделю не входит.
  expect(weekLoadSeconds(bars, "2026-12-14")).toBe(9.5 * 3600);
});

const berlinShift = { weekdays: [0, 1, 2, 3, 4], start: "07:00", finish: "15:30", breaks: [["11:00", "11:30"]] as [string, string][], effective_hours: "7" };

it("counts the week by the shift of the calendar: a full 07:00–15:30 day is 8,5 h, not 6,5", () => {
  const full = [{ start: "2026-12-14T07:00:00", finish: "2026-12-14T15:30:00" }];
  expect(weekLoadSeconds(full, "2026-12-14", berlinShift)).toBe(8.5 * 3600);
  // Два часа до 9:00 не теряются, время после 15:30 — уже не смена.
  expect(weekLoadSeconds([{ start: "2026-12-14T07:00:00", finish: "2026-12-14T09:00:00" }], "2026-12-14", berlinShift)).toBe(2 * 3600);
  expect(weekLoadSeconds([{ start: "2026-12-14T15:00:00", finish: "2026-12-15T08:00:00" }], "2026-12-14", berlinShift)).toBe(1.5 * 3600);
  // Перерыв 11:00–11:30 внутри окна не вычитается: как и прежний 13:00–13:30, число — длина полосы в смене.
  expect(weekLoadSeconds([{ start: "2026-12-14T10:00:00", finish: "2026-12-14T12:00:00" }], "2026-12-14", berlinShift)).toBe(2 * 3600);
  // Те же моменты до и после перевода календаря — та же загрузка.
  expect(weekLoadSeconds(full, "2026-12-14", berlinShift)).toBe(weekLoadSeconds([{ start: "2026-12-14T09:00:00", finish: "2026-12-14T17:30:00" }], "2026-12-14"));
});

it("previews an early stage inside the calendar's shift: the new bar and the week load are visible", async () => {
  assign.mockResolvedValue(plan({ start: "2026-12-17T07:00:00+01:00", finish: "2026-12-17T09:00:00+01:00" }));
  const early = task("t-3", "ПЗ-0003", [stage(1, "Обжим", ["op-2"], "2026-12-15T07:00:00+01:00", "2026-12-15T15:30:00+01:00")]);
  render(<StageAssignWindow task={target} operation={target.operations[6]} tasks={[target, early]} operators={operators} skills={[]}
    holidays={[]} shift={berlinShift} week={0} busy={false} mutate={vi.fn()} close={vi.fn()} />);
  await screen.findByRole("dialog");
  fireEvent.click(screen.getByLabelText("Назначить Иванов Пётр"));
  const bar = await screen.findByTitle(/^Этот этап: 17\.12 07:00/, {}, { timeout: 2000 });
  expect(Number(/([\d.]+)%\)?$/.exec(bar.style.width)?.[1])).toBeCloseTo((2 / 8.5 / 7) * 100, 2);
  expect(parseFloat(bar.style.left)).toBeCloseTo((3 / 7) * 100, 2);
  expect(within(screen.getAllByTestId("gantt-row")[2]).getByTitle("Занято на этой неделе")).toHaveTextContent("8,5 ч");
});

it("closes with × at once when nothing is chosen, and asks first when there are unsaved choices", async () => {
  assign.mockResolvedValue(plan());
  const first = open();
  const dialog = await screen.findByRole("dialog", { name: /Назначить этап 7/ });
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть" }));
  expect(first.close).toHaveBeenCalledTimes(1);
  cleanup();
  const second = open();
  await screen.findByRole("dialog", { name: /Назначить этап 7/ });
  fireEvent.click(screen.getByLabelText("Назначить Иванов Пётр"));
  fireEvent.click(screen.getByRole("button", { name: "Закрыть" }));
  const ask = await screen.findByRole("dialog", { name: "Закрыть без назначения?" });
  expect(second.close).not.toHaveBeenCalled();
  fireEvent.click(within(ask).getByRole("button", { name: "Вернуться" }));
  expect(second.close).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Закрыть без назначения?" })).getByRole("button", { name: "Закрыть без назначения" }));
  expect(second.close).toHaveBeenCalledTimes(1);
});

it("labels the load column of the people list", async () => {
  assign.mockResolvedValue(plan());
  open();
  await screen.findByRole("dialog");
  expect(screen.getByText("за неделю")).toBeInTheDocument();
});
