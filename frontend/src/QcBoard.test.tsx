import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { QcBoardView, columnCount, vswrProgressText } from "./QcBoard";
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
const board: QcBoard = {
  groups: [
    group("waiting", [item(3, "open"), item(4, "waiting")]),
    { key: "box:b1", column: "waiting", kind: "batch", task: harness, control: "", handed_at: "2026-11-27T11:40:00+03:00", items: [],
      vswr: { mode: "sample", every: 50, total: 1, measured: 0, failed: 0, norm_vswr_max: null },
      box: { id: "b1", number: "000011-7", code: null, available: "20" } as unknown as QcBoardGroup["box"] },
    group("rework", [item(2, "rework", { reason: "усадка ТУТ с пузырём" })]),
    group("rejected", [item(5, "rejected", { defect_number: "Б-000004-2", defect_character: "4.8.16 КСВН вне нормы", defect_description: "КСВН 2,31 > 1,99" })]),
    group("accepted", [item(1, "accepted")]),
  ],
  workshop_defects: 0, expired_instruments: 1, accepted_days: 30,
};

afterEach(() => { vi.restoreAllMocks(); });

function show(props: Partial<Parameters<typeof QcBoardView>[0]> = {}) {
  const handlers = { onOpenItem: vi.fn(), onOpenBatch: vi.fn(), onDecide: vi.fn() };
  render(<QcBoardView board={board} canQuality canDecide {...handlers} {...props} />);
  return handlers;
}

it("lays the items out in four columns with counts, marks and the legend", () => {
  show();
  const waiting = screen.getByRole("region", { name: "Ждут ОТК" });
  expect(within(waiting).getByRole("heading")).toHaveTextContent("Ждут ОТК · 22");
  expect(within(waiting).getByText(/КСВН каждое · паспорт/)).toBeInTheDocument();
  expect(within(waiting).getByText(/партия 20 шт/)).toBeInTheDocument();
  expect(within(screen.getByRole("region", { name: "Принято" })).getByRole("heading")).toHaveTextContent("Принято · 30 дней · 1");
  expect(within(screen.getByRole("region", { name: "На доработке" })).getByText("усадка ТУТ с пузырём")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "FRX.831К.КБ1.1 — годен" })).toHaveTextContent(".КБ1.1 ✓");
  expect(screen.getByText(/СИ не действуют/)).toHaveClass("tone-warn");
  expect(screen.getByLabelText("Обозначения")).toHaveTextContent("✓ годен");
});

it("opens an item by its number, a batch box by «Открыть» and a reject decision by «Решение…»", () => {
  const handlers = show();
  fireEvent.click(screen.getByRole("button", { name: "FRX.831К.КБ1.3 — проверяется" }));
  expect(handlers.onOpenItem).toHaveBeenCalledWith("s3");
  fireEvent.click(within(screen.getByRole("article", { name: /партией/ })).getByRole("button", { name: "Открыть" }));
  expect(handlers.onOpenBatch).toHaveBeenCalledWith(board.groups[1]);
  fireEvent.click(screen.getByRole("button", { name: "Решение по браку FRX.831К.КБ1.5" }));
  expect(handlers.onDecide).toHaveBeenCalledWith(board.groups[3], board.groups[3].items[0]);
});

it("hides decisions from the inspector and the scan from the master", () => {
  show({ canDecide: false });
  expect(screen.queryByRole("button", { name: /Решение/ })).not.toBeInTheDocument();
  expect(screen.getByLabelText("Скан или номер изделия")).toBeInTheDocument();
});

it("filters by project and type", () => {
  show();
  fireEvent.change(screen.getByLabelText("Тип"), { target: { value: "batch" } });
  expect(screen.queryByText(/КСВН каждое/)).not.toBeInTheDocument();
  expect(screen.getByText(/партия 20 шт/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Тип"), { target: { value: "all" } });
  fireEvent.change(screen.getByLabelText("Проект"), { target: { value: "831К." } });
  expect(screen.queryByText(/партия 20 шт/)).not.toBeInTheDocument();
  expect(columnCount(board.groups.filter((entry) => entry.column === "waiting"))).toBe(22);
});

it("a scan opens the only item found and says so when there is none", async () => {
  const scan = vi.spyOn(qualityApi, "scan")
    .mockResolvedValueOnce({ items: [{ serial_id: "s3", serial_number: "ПЗ-0412-0003", factory_number: "FRX.831К.КБ1.3", task_number: "ПЗ-0412", status: "В работе" }] })
    .mockResolvedValueOnce({ items: [] });
  const handlers = show();
  const input = screen.getByLabelText("Скан или номер изделия");
  fireEvent.change(input, { target: { value: "FRX.831K.KB1.3" } });
  fireEvent.submit(input.closest("form")!);
  await waitFor(() => expect(handlers.onOpenItem).toHaveBeenCalledWith("s3"));
  expect(scan).toHaveBeenCalledWith("FRX.831K.KB1.3");
  fireEvent.change(input, { target: { value: "FRX.999" } });
  fireEvent.submit(input.closest("form")!);
  expect(await screen.findByRole("alert")).toHaveTextContent("«FRX.999» — изделие не найдено");
});

it("shows the VSWR progress of each coax task, sampled control included", () => {
  show();
  expect(screen.getAllByText("КСВН ≤ 1,99 · померено 2 из 4 · брак 1")[0]).toHaveClass("tone-danger");
  expect(screen.getByText("КСВН · 1 из 50 · померено 0 из 1")).toHaveClass("tone-warn");
  expect(vswrProgressText({ mode: "none", every: null, total: 0, measured: 0, failed: 0, norm_vswr_max: null })).toBe("КСВН не проверять");
});

it("flow mode keeps the scan field focused between items", () => {
  const onFlow = vi.fn();
  const { rerender } = render(<QcBoardView board={board} canQuality canDecide={false} flow={false} onFlow={onFlow}
    onOpenItem={() => {}} onOpenBatch={() => {}} onDecide={() => {}} />);
  const toggle = screen.getByRole("button", { name: "Поток: скан → замер → следующий" });
  expect(toggle).toHaveAttribute("aria-pressed", "false");
  fireEvent.click(toggle);
  expect(onFlow).toHaveBeenCalledWith(true);
  rerender(<QcBoardView board={board} canQuality canDecide={false} flow onFlow={onFlow} itemOpen={false}
    onOpenItem={() => {}} onOpenBatch={() => {}} onDecide={() => {}} />);
  expect(screen.getByLabelText("Скан или номер изделия")).toHaveFocus();
});
