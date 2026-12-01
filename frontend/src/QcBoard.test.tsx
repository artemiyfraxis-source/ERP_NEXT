import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { QcBoardView, taskCards, vswrProgressText } from "./QcBoard";
import { productionApi, type VswrTaskListItem } from "./api";
import { qualityApi, type QcBoard, type QcBoardGroup, type QcBoardItem } from "./qualityApi";

const task = { id: "t1", number: "ПЗ-0412", project: "831К.", item: "831К..КБ1", name: "Кабельная сборка SMA-Male to SMA-Male RG58C/U 500mm", quantity: 4 };
const item = (position: number, state: QcBoardItem["state"], extra: Partial<QcBoardItem> = {}): QcBoardItem => ({
  serial_id: `s${position}`, position, serial_number: `ПЗ-0412-000${position}`, factory_number: `FRX.831К.КБ1.${position}`, short: `.КБ1.${position}`,
  state, state_name: state, attempt: 1, version: 0, review_version: 0, reason: "", defect_number: null, defect_character: "", defect_description: "",
  decided_at: "2026-11-27T15:02:00+03:00", inspector: "Контролёр", disposition: null, act_reference: "", disposed_by: "", disposed_at: null, ...extra,
});
const group = (column: QcBoardGroup["column"], items: QcBoardItem[], extra: Partial<QcBoardGroup> = {}): QcBoardGroup => ({
  key: `t1:${column}`, column, kind: "items", task, control: "КСВН каждое · паспорт", handed_at: "2026-11-27T14:10:00+03:00", items,
  vswr: { mode: "all", every: null, total: 4, measured: 2, failed: 1, norm_vswr_max: 1.99 }, ...extra,
});
const harness = { id: "t2", number: "ПЗ-0413", project: "812К.", item: "812К..КБ3", name: "Жгут питания ЖП-12", quantity: 20 };
const defect = { id: "d1", number: "Б-000009-1", version: 1, quantity: 2, character: "Царапина", description: "Повреждена изоляция", operator: "Оператор" };
const board: QcBoard = {
  groups: [
    group("waiting", [item(3, "open"), item(4, "waiting")]),
    { key: "box:b1", column: "waiting", kind: "batch", task: harness, control: "", handed_at: "2026-11-27T11:40:00+03:00", items: [],
      vswr: { mode: "sample", every: 50, total: 1, measured: 0, failed: 0, norm_vswr_max: null },
      box: { id: "b1", number: "000011-7", code: null, available: "20" } as unknown as QcBoardGroup["box"] },
    group("rework", [item(2, "rework", { reason: "усадка ТУТ с пузырём" })]),
    group("rejected", [item(5, "rejected", { defect_number: "Б-000004-2" })]),
    group("accepted", [item(1, "accepted")]),
    { key: "defect:d1", column: "rejected", kind: "defect", task: harness, control: "", handed_at: "2026-11-27T10:00:00+03:00", items: [], vswr: null, defect },
  ],
  workshop_defects: 1, expired_instruments: 1, accepted_days: 30,
};

afterEach(() => { vi.restoreAllMocks(); });

function show(props: Partial<Parameters<typeof QcBoardView>[0]> = {}) {
  const handlers = { onOpenTask: vi.fn(), onDecide: vi.fn() };
  render(<QcBoardView board={board} canQuality canDecide {...handlers} {...props} />);
  return handlers;
}

it("shows one card per task titled by project and КБ, without the ПЗ number", () => {
  show();
  const tasks = screen.getByRole("region", { name: "Задания ОТК" });
  expect(within(tasks).getByRole("heading")).toHaveTextContent("Задания · 2");
  const card = within(tasks).getByRole("article", { name: "831К. · КБ1" });
  expect(within(card).getByText("Кабельная сборка SMA-Male to SMA-Male RG58C/U 500mm")).toBeInTheDocument();
  expect(within(card).getByText("КСВН ≤ 1,99 · померено 2 из 4 · брак 1")).toHaveClass("tone-danger");
  expect(within(card).getByText(/брак — решение/)).toHaveTextContent("брак — решение 1");
  expect(within(card).getAllByRole("button", { name: /FRX\.831К\.КБ1\./ }).map((chip) => chip.textContent)).toEqual(
    [".КБ1.1 ✓", ".КБ1.2 ↺", ".КБ1.3 •", ".КБ1.4 •", ".КБ1.5 ✗"]);
  expect(screen.queryByText(/ПЗ-04/)).not.toBeInTheDocument();
  const batch = within(tasks).getByRole("article", { name: "812К. · КБ3" });
  expect(within(batch).getByText("партия 20 шт · коробка 000011-7")).toBeInTheDocument();
  expect(within(batch).getByText("КСВН · 1 из 50 · померено 0 из 1")).toHaveClass("tone-warn");
  expect(screen.getByText(/СИ не действуют/)).toHaveClass("tone-warn");
});

it("orders tasks with rejects to decide first and opens a task or an item in it", () => {
  expect(taskCards(board.groups).map((card) => card.task.id)).toEqual(["t1", "t2"]);
  const handlers = show();
  fireEvent.click(screen.getByRole("button", { name: "FRX.831К.КБ1.3 — проверяется" }));
  expect(handlers.onOpenTask).toHaveBeenCalledWith("t1", "s3");
  fireEvent.click(within(screen.getByRole("article", { name: "812К. · КБ3" })).getByRole("button", { name: "Открыть" }));
  expect(handlers.onOpenTask).toHaveBeenCalledWith("t2");
});

it("lists shop defects for the master's decision and hides decisions from the inspector", () => {
  const handlers = show();
  const decisions = screen.getByRole("region", { name: "Брак цеха и коробок — решение" });
  fireEvent.click(within(within(decisions).getByRole("article", { name: "Брак цеха Б-000009-1" })).getByRole("button", { name: "Решение…" }));
  expect(handlers.onDecide).toHaveBeenCalledWith(board.groups[5]);
  vi.restoreAllMocks();
});

it("filters by project and type", () => {
  show();
  fireEvent.change(screen.getByLabelText("Тип"), { target: { value: "batch" } });
  expect(screen.queryByRole("article", { name: "831К. · КБ1" })).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Тип"), { target: { value: "all" } });
  fireEvent.change(screen.getByLabelText("Проект"), { target: { value: "831К." } });
  expect(screen.queryByRole("article", { name: "812К. · КБ3" })).not.toBeInTheDocument();
  expect(vswrProgressText({ mode: "none", every: null, total: 0, measured: 0, failed: 0, norm_vswr_max: null })).toBe("КСВН не проверять");
});

it("a scan opens the task of the only item found and says so when there is none", async () => {
  const scan = vi.spyOn(qualityApi, "scan")
    .mockResolvedValueOnce({ items: [{ serial_id: "s3", serial_number: "ПЗ-0412-0003", factory_number: "FRX.831К.КБ1.3", task_id: "t1",
      task_number: "ПЗ-0412", project: "831К.", item: "831К..КБ1", short: ".КБ1.3", status: "В работе" }] })
    .mockResolvedValueOnce({ items: [] });
  const handlers = show({ canDecide: false });
  expect(screen.queryByRole("button", { name: "Решение…" })).not.toBeInTheDocument();
  const input = screen.getByLabelText("Скан или номер изделия");
  fireEvent.change(input, { target: { value: "FRX.831K.KB1.3" } });
  fireEvent.submit(input.closest("form")!);
  await waitFor(() => expect(handlers.onOpenTask).toHaveBeenCalledWith("t1", "s3"));
  expect(scan).toHaveBeenCalledWith("FRX.831K.KB1.3");
  fireEvent.change(input, { target: { value: "FRX.999" } });
  fireEvent.submit(input.closest("form")!);
  expect(await screen.findByRole("alert")).toHaveTextContent("«FRX.999» — изделие не найдено");
});

it("flow mode keeps the scan field focused between items", () => {
  const onFlow = vi.fn();
  const { rerender } = render(<QcBoardView board={board} canQuality canDecide={false} flow={false} onFlow={onFlow} onOpenTask={() => {}} onDecide={() => {}} />);
  const toggle = screen.getByRole("button", { name: "Поток: скан → замер → следующий" });
  expect(toggle).toHaveAttribute("aria-pressed", "false");
  fireEvent.click(toggle);
  expect(onFlow).toHaveBeenCalledWith(true);
  rerender(<QcBoardView board={board} canQuality canDecide={false} flow onFlow={onFlow} itemOpen={false} onOpenTask={() => {}} onDecide={() => {}} />);
  expect(screen.getByLabelText("Скан или номер изделия")).toHaveFocus();
});

it("«все задания КСВН» adds coax tasks not yet handed to ОТК", async () => {
  vi.spyOn(productionApi, "vswrTasks").mockResolvedValue({ tasks: [
    { id: "t1", number: "ПЗ-0412", name: task.name, item: "КБ1", project: "831К.", quantity: 4, status: "Запущено",
      norm: { status: "ok", vswr_max: 1.99, source: null }, control: { mode: "all", every: null }, required: { total: 4, measured: 2, failed: 1 } },
    { id: "t9", number: "ПЗ-0420", name: "Кабельная сборка N-N 2 м", item: "КБ4", project: "840К.", quantity: 100, status: "Запущено",
      norm: { status: "ok", vswr_max: 1.5, source: null }, control: { mode: "sample", every: 50 }, required: { total: 2, measured: 0, failed: 0 } },
  ] as VswrTaskListItem[] });
  const handlers = show();
  fireEvent.change(screen.getByLabelText("Тип"), { target: { value: "vswr_all" } });
  const extra = await screen.findByRole("article", { name: "840К. · КБ4" });
  expect(within(extra).getByText("в ОТК ещё не сдано")).toBeInTheDocument();
  expect(within(extra).getByText("КСВН ≤ 1,5 · 1 из 50 · померено 0 из 2")).toBeInTheDocument();
  expect(screen.getAllByRole("article", { name: "831К. · КБ1" })).toHaveLength(1);
  fireEvent.click(within(extra).getByRole("button", { name: "Открыть" }));
  expect(handlers.onOpenTask).toHaveBeenCalledWith("t9");
});
