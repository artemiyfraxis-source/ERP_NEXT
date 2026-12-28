import { cleanup, act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { QcBoardView, missedBoxText, type QcScanBox } from "./QcBoard";
import { productionApi, type VswrTaskListItem } from "./api";
import { qualityApi, type QcBoard, type QcBoardGroup, type QcBoardItem, type QcCounts, type QcProject, type QcProjectKb } from "./qualityApi";

const counts = (extra: Partial<QcCounts> = {}): QcCounts => ({ items: 0, idle: 0, waiting: 0, rework: 0, rejected: 0, accepted: 0, scrapped: 0, ...extra });
const kb = (extra: Partial<QcProjectKb> = {}): QcProjectKb => ({
  task_id: "t1", task_number: "ПЗ-0412", kb: "КБ4", item: "831К..КБ4", name: "Кабельная сборка SMA RG316", quantity: 8, handed_at: "2026-12-07T08:30:00+01:00",
  control: "КСВН каждое", escalated: false, vswr_mode: "all", vswr_norm: 1.5, batch: false, counts: counts({ items: 8, waiting: 4, accepted: 2, rejected: 1, rework: 1 }),
  last_accepted_at: null, done: false, ...extra,
});
const hot: QcProject = { key: "831К.1", project: "831К.", customer: "Заказчик Север", deadline: "2026-12-12", last_handed_at: "2026-12-07T08:30:00+01:00", active: true,
  counts: counts({ items: 8, waiting: 4, accepted: 2, rejected: 1, rework: 1 }), kbs: [kb()] };
const calm: QcProject = { key: "713К.4", project: "713К.4", customer: "", deadline: null, last_handed_at: null, active: true,
  counts: counts({ items: 6, waiting: 6 }), kbs: [kb({ task_id: "t2", kb: "КБ3", item: "713К.4..КБ3", name: "Жгут питания", vswr_mode: "none", counts: counts({ items: 6, waiting: 6 }) })] };
const daysAgo = (days: number) => new Date(Date.now() - days * 24 * 3600 * 1000).toISOString();
const doneRecent: QcProject = { key: "708К.1", project: "708К.", customer: "Навигатор", deadline: null, last_handed_at: null, active: false, counts: counts({ items: 40, accepted: 39, scrapped: 1 }),
  kbs: [kb({ task_id: "t3", kb: "КБ1", item: "708К..КБ1", name: "FAKRA D", quantity: 40, done: true, last_accepted_at: daysAgo(2), counts: counts({ items: 40, accepted: 39, scrapped: 1 }) }),
    kb({ task_id: "t4", kb: "КБ2", item: "708К..КБ2", name: "FAKRA C старая", quantity: 10, done: true, last_accepted_at: daysAgo(20), counts: counts({ items: 10, accepted: 10 }) })] };

const task = { id: "t1", number: "ПЗ-0412", project: "831К.", item: "831К..КБ4", name: "Кабельная сборка SMA RG316", quantity: 8 };
const harness = { id: "t2", number: "ПЗ-0413", project: "713К.4", item: "713К.4..КБ3", name: "Жгут питания", quantity: 20 };
const item = (position: number, state: QcBoardItem["state"], extra: Partial<QcBoardItem> = {}): QcBoardItem => ({
  serial_id: `s${position}`, position, serial_number: `ПЗ-0412-000${position}`, factory_number: `FRX.831К.КБ4.${position}`, short: `.КБ4.${position}`,
  state, state_name: state, attempt: 1, version: 0, review_version: 0, reason: "", defect_number: null, defect_character: "", defect_description: "",
  decided_at: "2026-12-07T10:02:00+01:00", inspector: "Соколова Е.", disposition: null, act_reference: "", disposed_by: "", disposed_at: null, ...extra,
});
const itemsGroup = (items: QcBoardItem[]): QcBoardGroup => ({ key: "t1:rejected", column: "rejected", kind: "items", task, control: "КСВН каждое",
  handed_at: "2026-12-07T08:30:00+01:00", items, vswr: null });
const defectGroup: QcBoardGroup = { key: "defect:d1", column: "rejected", kind: "defect", task: harness, control: "", handed_at: "2026-12-07T09:05:00+01:00", items: [], vswr: null,
  defect: { id: "d1", number: "Б-0412", version: 1, quantity: 2, character: "Повреждение", description: "Пережат кабель", operator: "Петров И." } };
const rejectGroup: QcBoardGroup = { key: "inspection:r1", column: "rejected", kind: "box_reject", task: harness, control: "", handed_at: "2026-12-07T11:00:00+01:00", items: [], vswr: null,
  rejection: { id: "r1", defect_number: "Б-0413", rejected: 1, character: "Обрыв цепи", description: "Нет прозвонки", inspector: "Соколова Е.", box: "К-109" } };
const board: QcBoard = {
  groups: [itemsGroup([item(3, "rejected", { defect_number: "Б-0414", defect_character: "Несоответствие КСВН", defect_description: "КСВН 2,10 при норме ≤ 1,50" }), item(5, "waiting")]), defectGroup, rejectGroup],
  workshop_defects: 1, expired_instruments: 3, accepted_days: 30, projects: [hot, calm, doneRecent], today: { checked: 11, rejected: 1 }, batch_history: [],
};

afterEach(() => { vi.restoreAllMocks(); });

function show(props: Partial<Parameters<typeof QcBoardView>[0]> = {}) {
  const handlers = { onOpenTask: vi.fn(), onOpenProject: vi.fn(), onDecide: vi.fn() };
  render(<QcBoardView board={board} canQuality canDecide {...handlers} {...props} />);
  return handlers;
}
const scanFound = (items: Array<Partial<import("./qualityApi").QcScanItem>>) => vi.spyOn(qualityApi, "scan").mockResolvedValueOnce({ items: items.map((entry) => ({
  serial_id: "s5", serial_number: "ПЗ-0412-0005", factory_number: "FRX.831К.КБ4.5", task_id: "t1", task_number: "ПЗ-0412", project: "831К.", item: "831К..КБ4",
  short: ".КБ4.5", status: "В работе", ...entry })) });
const submit = (text: string) => {
  const input = screen.getByLabelText("Скан или номер изделия или коробки");
  fireEvent.change(input, { target: { value: text } });
  fireEvent.submit(input.closest("form")!);
};

it("lists active projects in a table with counts in the tabs, a red stripe on rejects and muted zeros", () => {
  show();
  expect(screen.getByRole("tab", { name: /Проекты в ОТК/ })).toHaveTextContent("Проекты в ОТК 2");
  // Штуки, ждущие решения: брак цеха 2, коробки 1, изделие 1; «на доработке» по счёту КБ — ещё 1.
  expect(screen.getByRole("tab", { name: /Брак и доработка/ })).toHaveTextContent("Брак и доработка 5");
  expect(screen.getByRole("tab", { name: /Брак и доработка/ }).querySelector(".red")).not.toBeNull();
  expect(screen.getByRole("tab", { name: /Принято за 7 дней/ })).toHaveTextContent("Принято за 7 дней 1");
  const table = screen.getByRole("table", { name: "Проекты в ОТК" });
  expect(within(table).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(
    ["Проект", "Заказчик", "Срок отгрузки", "КБ", "Изделий", "Ждут ОТК", "На доработке", "Брак", "Брак цеха", "Годны", "Последняя сдача", ""]);
  const row = within(table).getByRole("row", { name: "831К." });
  expect(row).toHaveClass("hot");
  expect(within(row).getAllByRole("cell").map((cell) => cell.textContent)).toEqual(
    ["831К.", "Заказчик Север", "12.12", "1", "8", "4", "1", "1", "0", "2", "07.12 08:30", "Открыть"]);
  const calmRow = within(table).getByRole("row", { name: "713К.4" });
  expect(calmRow).not.toHaveClass("hot");
  expect(within(calmRow).getAllByRole("cell")[1]).toHaveTextContent("—");
  expect(calmRow.querySelectorAll(".qcb-zero").length).toBe(4);
  expect(within(table).queryByRole("row", { name: "708К." })).not.toBeInTheDocument();
  expect(screen.getByText(/Сегодня проверено/)).toHaveTextContent("Сегодня проверено 11 · брак 1");
});

it("opens a project by clicking anywhere on its row or the button", () => {
  const handlers = show();
  fireEvent.click(within(screen.getByRole("row", { name: "831К." })).getAllByRole("cell")[1]);
  fireEvent.click(within(screen.getByRole("row", { name: "713К.4" })).getByRole("button", { name: "Открыть" }));
  expect(handlers.onOpenProject.mock.calls.map((call) => call[0].project)).toEqual(["831К.", "713К.4"]);
});

it("shows the empty state and treats a payload without projects as empty", () => {
  const { projects: _projects, today: _today, batch_history: _history, ...old } = board;
  show({ board: old });
  expect(screen.getByRole("tab", { name: /Проекты в ОТК/ })).toHaveTextContent("Проекты в ОТК 0");
  expect(screen.getByText("Сейчас проверять нечего")).toBeInTheDocument();
  expect(screen.getByText("Проект появится здесь, когда монтажник сдаст коробку с последней операции.")).toBeInTheDocument();
  expect(screen.getAllByRole("columnheader").length).toBe(12);
  expect(screen.getByText(/Сегодня проверено/)).toHaveTextContent("Сегодня проверено 0 · брак 0");
});

it("searches by project, КБ and factory number", () => {
  show();
  const search = screen.getByLabelText("Поиск по доске");
  fireEvent.change(search, { target: { value: "FRX.831К.КБ4.5" } });
  expect(screen.getByRole("row", { name: "831К." })).toBeInTheDocument();
  expect(screen.queryByRole("row", { name: "713К.4" })).not.toBeInTheDocument();
  fireEvent.change(search, { target: { value: "жгут" } });
  expect(screen.queryByRole("row", { name: "831К." })).not.toBeInTheDocument();
  expect(screen.getByRole("row", { name: "713К.4" })).toBeInTheDocument();
  fireEvent.change(search, { target: { value: "нет такого" } });
  expect(screen.getByText("Ничего не найдено")).toBeInTheDocument();
});

it("lists rejects to decide with the origin and gives the decision button only to the master", () => {
  const handlers = show();
  fireEvent.click(screen.getByRole("tab", { name: /Брак и доработка/ }));
  const table = screen.getByRole("table", { name: "Брак и доработка" });
  expect(within(table).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(
    ["Брак", "Откуда", "Проект", "КБ", "Изделие", "Шт", "Дефект", "Где и что именно", "Где сейчас", "Кто отметил", "Когда", "Следующий шаг"]);
  const shop = within(table).getByRole("row", { name: "Брак Б-0412 · Брак — решение" });
  expect(within(shop).getAllByRole("cell").map((cell) => cell.textContent)).toEqual(
    ["Б-0412", "цех", "713К.4", "КБ3", "—", "2", "Повреждение", "Пережат кабель", "Брак — решение", "Петров И.", "07.12 09:05", "Решение…"]);
  fireEvent.click(within(shop).getByRole("button", { name: "Решение…" }));
  expect(handlers.onDecide).toHaveBeenCalledWith(defectGroup, undefined);
  // Обход 21.12 Q10: «Брак» — номер брака, изделие — в своей колонке (полный зав. номер — в подсказке); кто отметил — контролёр.
  const itemRow = within(table).getByRole("row", { name: "Брак Б-0414 · Брак — решение" });
  expect(within(itemRow).getAllByRole("cell").slice(0, 5).map((cell) => cell.textContent)).toEqual(["Б-0414", "ОТК", "831К.", "КБ4", "КБ4.3"]);
  expect(within(itemRow).getByText("КБ4.3")).toHaveAttribute("title", "FRX.831К.КБ4.3");
  expect(itemRow).toHaveTextContent("Соколова Е.");
  expect(itemRow).toHaveTextContent("КСВН 2,10 при норме ≤ 1,50");
  fireEvent.click(within(itemRow).getByRole("button", { name: "Решение…" }));
  expect(handlers.onDecide).toHaveBeenLastCalledWith(board.groups[0], board.groups[0].items[0]);
  const box = within(table).getByRole("row", { name: "Брак Б-0413 · Брак — решение" });
  expect(within(box).getAllByRole("cell").map((cell) => cell.textContent).slice(4, 11)).toEqual(
    ["коробка К-109", "1", "Обрыв цепи", "Нет прозвонки", "Брак — решение", "Соколова Е.", "07.12 11:00"]);
});

it("hides decision buttons without the master's right", () => {
  const handlers = show({ canDecide: false });
  fireEvent.click(screen.getByRole("tab", { name: /Брак и доработка/ }));
  expect(screen.queryByRole("button", { name: "Решение…" })).not.toBeInTheDocument();
  expect(screen.getByRole("row", { name: "Брак Б-0412 · Брак — решение" })).toBeInTheDocument();
  // Изделие открыть можно и без права решать: его окно скажет, чем оно плохо.
  fireEvent.click(within(screen.getByRole("row", { name: "Брак Б-0414 · Брак — решение" })).getByRole("button", { name: "Открыть" }));
  expect(handlers.onOpenTask).toHaveBeenCalledWith("t1", "s3");
});

it("accepted tab lists only КБ accepted within 7 days and opens their project", () => {
  const handlers = show();
  fireEvent.click(screen.getByRole("tab", { name: /Принято за 7 дней/ }));
  const table = screen.getByRole("table", { name: "Принято за 7 дней" });
  expect(within(table).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Проект", "КБ", "Изделие", "Шт", "Годны", "Списано", "Принято", ""]);
  expect(within(table).getAllByRole("row")).toHaveLength(2);
  const row = within(table).getByRole("row", { name: "708К. КБ1" });
  expect(within(row).getAllByRole("cell").slice(0, 6).map((cell) => cell.textContent)).toEqual(["708К.", "КБ1", "FAKRA D", "40", "39", "1"]);
  fireEvent.click(within(row).getByRole("button", { name: "Открыть" }));
  expect(handlers.onOpenProject).toHaveBeenCalledWith(doneRecent);
});

it("a scan opens the project card of the only item found, with the item highlighted", async () => {
  const scan = scanFound([{}]);
  const handlers = show();
  submit("FRX.831K.KB4.5");
  await waitFor(() => expect(handlers.onOpenProject).toHaveBeenCalledWith(hot, "s5", "t1"));
  expect(scan).toHaveBeenCalledWith("FRX.831K.KB4.5");
  expect(handlers.onOpenTask).not.toHaveBeenCalled();
});

it("a scan with several matches lists them as buttons, none says so", async () => {
  scanFound([{ serial_id: "s5" }, { serial_id: "s6", factory_number: "FRX.713К.4.КБ3.6", project: "713К.4", task_id: "t2" }]);
  const handlers = show();
  submit("КБ");
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("несколько изделий");
  fireEvent.click(within(alert).getByRole("button", { name: /FRX\.713К\.4\.КБ3\.6/ }));
  expect(handlers.onOpenProject).toHaveBeenCalledWith(calm, "s6", "t2");
  vi.spyOn(qualityApi, "scan").mockResolvedValueOnce({ items: [] });
  submit("FRX.999");
  expect(await screen.findByRole("alert")).toHaveTextContent("«FRX.999» — ни изделия, ни коробки с таким номером нет");
});

it("in flow mode a scan opens the item check directly and the scan field regains focus", async () => {
  scanFound([{}]);
  const onFlow = vi.fn();
  const handlers = { onOpenTask: vi.fn(), onOpenProject: vi.fn(), onDecide: vi.fn() };
  const { rerender } = render(<QcBoardView board={board} canQuality canDecide flow onFlow={onFlow} itemOpen {...handlers} />);
  expect(screen.getByRole("switch", { name: "Поток" })).toHaveAttribute("aria-checked", "true");
  submit("FRX.831K.KB4.5");
  await waitFor(() => expect(handlers.onOpenTask).toHaveBeenCalledWith("t1", "s5"));
  expect(handlers.onOpenProject).not.toHaveBeenCalled();
  rerender(<QcBoardView board={board} canQuality canDecide flow onFlow={onFlow} itemOpen={false} {...handlers} />);
  expect(screen.getByLabelText("Скан или номер изделия или коробки")).toHaveFocus();
});

it("the flow switch toggles and the station is hidden without the inspector's right", () => {
  const onFlow = vi.fn();
  const { unmount } = render(<QcBoardView board={board} canQuality canDecide={false} flow={false} onFlow={onFlow} onOpenTask={() => {}} onOpenProject={() => {}} onDecide={() => {}} />);
  const toggle = screen.getByRole("switch", { name: "Поток" });
  expect(toggle).toHaveAttribute("aria-checked", "false");
  fireEvent.click(toggle);
  expect(onFlow).toHaveBeenCalledWith(true);
  expect(screen.getByRole("button", { name: "Найти" })).toBeDisabled();
  unmount();
  show({ canQuality: false });
  expect(screen.queryByLabelText("Скан или номер изделия или коробки")).not.toBeInTheDocument();
});

it("«Показать задания КСВН, ещё не сданные в ОТК» adds coax tasks that are not on the board", async () => {
  vi.spyOn(productionApi, "vswrTasks").mockResolvedValue({ tasks: [
    { id: "t1", number: "ПЗ-0412", name: "x", item: "КБ4", project: "831К.", quantity: 8, status: "Запущено",
      norm: { status: "ok", vswr_max: 1.5, source: null }, control: { mode: "all", every: null }, required: { total: 8, measured: 0, failed: 0 } },
    { id: "t9", number: "ПЗ-0420", name: "Кабельная сборка N-N 2 м", item: "КБ4", project: "840К.", quantity: 100, status: "Запущено",
      norm: { status: "ok", vswr_max: 1.5, source: null }, control: { mode: "sample", every: 50 }, required: { total: 2, measured: 0, failed: 0 } },
  ] as VswrTaskListItem[] });
  const handlers = show();
  expect(screen.queryByRole("row", { name: "840К." })).not.toBeInTheDocument();
  fireEvent.click(screen.getByLabelText("Показать задания КСВН, ещё не сданные в ОТК"));
  const extra = await screen.findByRole("row", { name: "840К." });
  expect(within(extra).getAllByRole("cell")[4]).toHaveTextContent("100");
  expect(screen.getAllByRole("row", { name: "831К." })).toHaveLength(1);
  fireEvent.click(within(extra).getByRole("button", { name: "Открыть" }));
  expect(handlers.onOpenProject.mock.calls[0][0].kbs[0]).toMatchObject({ task_id: "t9", handed_at: null, vswr_mode: "sample" });
});

it("the old VSWR link switches the checkbox on at once", async () => {
  vi.spyOn(productionApi, "vswrTasks").mockResolvedValue({ tasks: [] });
  show({ initialShowVswr: true });
  expect(screen.getByLabelText("Показать задания КСВН, ещё не сданные в ОТК")).toBeChecked();
  await waitFor(() => expect(productionApi.vswrTasks).toHaveBeenCalled());
});

it("shows pending shop rejects in their own column, apart from the КБ pieces", () => {
  show({ board: { ...board, projects: [{ ...calm, counts: counts({ items: 6, waiting: 6 }), shop: 2 }] } });
  const row = screen.getByRole("row", { name: "713К.4" });
  const cells = within(row).getAllByRole("cell");
  expect(cells[7]).toHaveTextContent(/^0$/);   // «Брак» КБ не тронут
  expect(cells[8]).toHaveTextContent(/^2$/);
  expect(cells[8]).toHaveAttribute("title", "брак цеха ждёт решения: 2 шт");
  expect(row).toHaveClass("hot");
});

// Пока КБ должен штуки (на доработке), он не «принят»: счёт долга — в строке проекта, а не в «Принято за 7 дней».
it("keeps a КБ that owes pieces out of «Принято за 7 дней» and shows what it owes", () => {
  const owing: QcProject = { ...doneRecent, active: true, counts: counts({ items: 40, accepted: 38, rework: 2 }),
    kbs: [{ ...doneRecent.kbs[0], done: false, counts: counts({ items: 40, accepted: 38, rework: 2 }) }] };
  show({ board: { ...board, groups: [], projects: [owing] } });
  expect(screen.getByRole("tab", { name: /Принято за 7 дней/ })).toHaveTextContent("Принято за 7 дней 0");
  expect(within(screen.getByRole("row", { name: "708К." })).getAllByRole("cell")[6]).toHaveTextContent("2");
});

// КБ отгружена, а решения ОТК по части изделий не было: они не в «Годны», а отдельным числом «Без ОТК» (не красным).
it("shows shipped pieces without a decision as «Без ОТК», apart from «Годны», only when there are any", () => {
  const gone = counts({ items: 10, accepted: 7, without_qc: 3 });
  const shippedKb = kb({ task_id: "t5", kb: "КБ1", item: "832К..КБ1", quantity: 10, done: true, last_accepted_at: daysAgo(1), counts: gone });
  const mixed: QcProject = { ...calm, key: "832К.", project: "832К.", counts: counts({ items: 18, waiting: 8, accepted: 7, without_qc: 3 }), kbs: [shippedKb] };
  show({ board: { ...board, groups: [], projects: [mixed, hot] } });
  const table = screen.getByRole("table", { name: "Проекты в ОТК" });
  const headers = within(table).getAllByRole("columnheader").map((cell) => cell.textContent);
  expect(headers.slice(9, 12)).toEqual(["Годны", "Без ОТК", "Последняя сдача"]);
  const cells = within(within(table).getByRole("row", { name: "832К." })).getAllByRole("cell");
  expect([cells[9].textContent, cells[10].textContent]).toEqual(["7", "3"]);
  expect(cells[10].querySelector("b")).toHaveClass("muted");
  // Проект без таких изделий (и ответ старого сервера без поля) — ноль, а не пусто и не «undefined».
  expect(within(within(table).getByRole("row", { name: "831К." })).getAllByRole("cell")[10]).toHaveTextContent(/^0$/);

  fireEvent.click(screen.getByRole("tab", { name: /Принято за 7 дней/ }));
  const accepted = screen.getByRole("table", { name: "Принято за 7 дней" });
  expect(within(accepted).getAllByRole("columnheader").map((cell) => cell.textContent).slice(3, 7)).toEqual(["Шт", "Годны", "Без ОТК", "Списано"]);
  const row = within(within(accepted).getByRole("row", { name: "832К. КБ1" })).getAllByRole("cell");
  expect(row.slice(3, 7).map((cell) => cell.textContent)).toEqual(["10", "7", "3", "0"]);
});

it("keeps the accepted table without the «Без ОТК» column when nothing was shipped past ОТК", () => {
  show();
  fireEvent.click(screen.getByRole("tab", { name: /Принято за 7 дней/ }));
  expect(screen.queryByRole("columnheader", { name: "Без ОТК" })).not.toBeInTheDocument();
});

it("opens the decision by a click anywhere on the reject row, once by the button, and never where the row has no decision", async () => {
  vi.spyOn(qualityApi, "rejections").mockResolvedValue({ rejections: [{ id: "r1", by_items: true } as never] });
  const handlers = show();
  fireEvent.click(screen.getByRole("tab", { name: /Брак и доработка/ }));
  const shop = screen.getByRole("row", { name: "Брак Б-0412 · Брак — решение" });
  fireEvent.click(within(shop).getByText("Пережат кабель"));
  expect(handlers.onDecide.mock.calls).toEqual([[defectGroup, undefined]]);
  fireEvent.keyDown(shop, { key: "Enter" });
  expect(handlers.onDecide).toHaveBeenCalledTimes(2);
  fireEvent.click(within(shop).getByRole("button", { name: "Решение…" }));
  expect(handlers.onDecide).toHaveBeenCalledTimes(3);
  // Брак коробки КБ «по изделиям»: решения здесь нет — и строка не нажимается.
  await screen.findByText("решение по изделию — в карточке изделия");
  fireEvent.click(within(screen.getByRole("row", { name: "Брак Б-0413 · Брак — решение" })).getByText("Нет прозвонки"));
  expect(handlers.onDecide).toHaveBeenCalledTimes(3);
  // Изделие — предмет со своим окном: строка открывает его, решение — кнопкой.
  fireEvent.click(within(screen.getByRole("row", { name: "Брак Б-0414 · Брак — решение" })).getByText("Несоответствие КСВН"));
  expect(handlers.onDecide).toHaveBeenCalledTimes(3);
  expect(handlers.onOpenTask.mock.calls).toEqual([["t1", "s3"]]);
});

it("does not open a decision by a row click without the master's right", () => {
  const handlers = show({ canDecide: false });
  fireEvent.click(screen.getByRole("tab", { name: /Брак и доработка/ }));
  fireEvent.click(screen.getByText("Пережат кабель"));
  expect(handlers.onDecide).not.toHaveBeenCalled();
});

it("finds an item scanned under the Russian layout and still finds a number typed in Cyrillic", async () => {
  const scan = scanFound([{}]);
  const handlers = show();
  submit("АКЧю831ЛюЛИ4ю5");
  await waitFor(() => expect(handlers.onOpenProject).toHaveBeenCalledWith(hot, "s5", "t1"));
  expect(scan.mock.calls).toEqual([["FRX.831K.KB4.5"]]);
  // «ПЗ-0412-0005» — без точки и латиницы: исправленный текст пуст, ищем как набрано.
  scan.mockReset();
  scan.mockImplementation(async (text) => ({ items: text === "ПЗ-0412-0005" ? [{ serial_id: "s5", serial_number: text, factory_number: null, task_id: "t1", task_number: "ПЗ-0412",
    project: "831К.", item: "831К..КБ4", short: "№ 5", status: "В работе" }] : [] }));
  submit("ПЗ-0412-0005");
  await waitFor(() => expect(handlers.onOpenProject).toHaveBeenCalledTimes(2));
});

const scanBox = (extra: Partial<QcScanBox> = {}): QcScanBox => ({ box_id: "b9", code: "831К.·КБ4·26.12·С01·3", number: "000009-1", task_id: "t1", task_number: "ПЗ-0412",
  project: "831К.", item: "831К..КБ4", state: "waiting", operation_position: 4, ...extra });
const boxFound = (boxes: QcScanBox[]) => vi.spyOn(qualityApi, "scan").mockResolvedValueOnce({ items: [], boxes } as never);

it("opens the project of a scanned box with this box", async () => {
  boxFound([scanBox()]);
  const handlers = show({ flow: true });
  submit("831К.·КБ4·26.12·С01·3");
  await waitFor(() => expect(handlers.onOpenProject).toHaveBeenCalledWith(hot, undefined, "t1", { id: "b9", name: "831К.·КБ4·26.12·С01·3",
    missed: "Коробка 831К.·КБ4·26.12·С01·3: ждёт ОТК, но этот КБ принимают по изделиям — выберите изделие. В этом окне она не выбрана" }));
});

it("says in words why a scanned box is not in ОТК", async () => {
  const handlers = show();
  boxFound([scanBox({ state: "not_handed" })]);
  submit("000009-1");
  expect(await screen.findByRole("alert")).toHaveTextContent("Коробка 831К.·КБ4·26.12·С01·3 ещё не сдана в ОТК");
  boxFound([scanBox({ state: "other_operation", operation_position: 2 })]);
  submit("000009-2");
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("с операции 2: в ОТК сдают коробку последней операции"));
  boxFound([scanBox({ project: "614К.1", task_id: "t9" })]);   // проекта нет на доске
  submit("000009-3");
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("614К.1: в ОТК дел нет"));
  expect(screen.getByRole("link", { name: "Реестр изделий" })).toHaveAttribute("href", "/?section=registry&project=614%D0%9A.1");
  boxFound([scanBox(), scanBox({ box_id: "b10", code: null })]);
  submit("0000");
  fireEvent.click(await screen.findByRole("button", { name: "Коробка 000009-1 · 831К." }));
  expect(handlers.onOpenProject.mock.calls).toEqual([[hot, undefined, "t1", expect.objectContaining({ id: "b10", name: "000009-1" })]]);
});

it("a late scan answer opens nothing once another number is typed, another row is opened or the board is gone", async () => {
  const answers: Array<(value: never) => void> = [];
  vi.spyOn(qualityApi, "scan").mockImplementation(() => new Promise((resolve) => { answers.push(resolve as (value: never) => void); }));
  const found = { items: [{ serial_id: "s5", serial_number: "", factory_number: "FRX.831К.КБ4.5", task_id: "t1", task_number: "ПЗ-0412", project: "831К.", item: "", short: "", status: "" }] } as never;
  const handlers = { onOpenTask: vi.fn(), onOpenProject: vi.fn(), onDecide: vi.fn() };
  const view = render(<QcBoardView board={board} canQuality canDecide {...handlers} />);
  submit("FRX.831K.KB4.5");
  submit("FRX.831K.KB4.6");   // второй скан не теряется, ответ первого не действует
  expect(answers).toHaveLength(2);
  await act(async () => answers[0](found));
  expect(handlers.onOpenProject).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("row", { name: "713К.4" }));
  await act(async () => answers[1](found));
  expect(handlers.onOpenProject.mock.calls.map((call) => call[0].project)).toEqual(["713К.4"]);
  submit("FRX.831K.KB4.7");
  view.unmount();
  await act(async () => answers[2](found));
  expect(handlers.onOpenProject).toHaveBeenCalledTimes(1);
});

it("says what is with a box the project window cannot select", () => {
  const text = (state: QcScanBox["state"], batch: boolean) => missedBoxText(scanBox({ code: "К-1", state }), { batch });
  expect(text("inspected", true)).toBe("Коробка К-1: ОТК её уже проверил. В этом окне она не выбрана");
  expect(text("closed", true)).toContain("израсходована, ОТК её не ждёт");
  expect(text("shipped", true)).toContain("КБ уже отгружен, приёмки этой коробки не было");
  expect(text("waiting", true)).toContain("в списке её нет — обновите страницу");
});

it("rereads the board before it opens a waiting box the loaded board does not know yet", async () => {
  boxFound([scanBox({ project: "900К.1", task_id: "t90" })]);
  const fresh: QcProject = { ...calm, key: "900К.1", project: "900К.1", kbs: [kb({ task_id: "t90", batch: true })] };
  const handlers = { onOpenTask: vi.fn(), onOpenProject: vi.fn(), onDecide: vi.fn() };
  const onChanged = vi.fn();
  const view = render(<QcBoardView board={board} canQuality canDecide onChanged={onChanged} {...handlers} />);
  onChanged.mockImplementation(async () => { view.rerender(<QcBoardView board={{ ...board, projects: [fresh] }} canQuality canDecide onChanged={onChanged} {...handlers} />); });
  submit("000009-1");
  await waitFor(() => expect(handlers.onOpenProject).toHaveBeenCalledTimes(1));
  expect(onChanged).toHaveBeenCalledTimes(1);
  expect(handlers.onOpenProject.mock.calls[0].slice(0, 3)).toEqual([fresh, undefined, "t90"]);
  expect(screen.queryByText(/в ОТК дел нет/)).not.toBeInTheDocument();
});

it("counts pieces on rework even when the box rejects are not read: the filter equals the sum of the column «На доработке»", async () => {
  vi.spyOn(qualityApi, "rejections").mockRejectedValue(new Error("нет связи"));   // счёт от чтения брака коробок не зависит
  const withRework = (project: QcProject, rework: number): QcProject => ({ ...project, counts: counts({ items: 8, rework }), kbs: [{ ...project.kbs[0], counts: counts({ items: 8, rework }) }] });
  show({ board: { ...board, groups: [], projects: [withRework(hot, 3), withRework(calm, 4)] } });
  expect(screen.getByRole("tab", { name: /Брак и доработка/ })).toHaveTextContent("Брак и доработка 7");
  const cells = ["831К.", "713К.4"].map((name) => Number(within(screen.getByRole("row", { name })).getAllByRole("cell")[6].textContent));
  expect(cells[0] + cells[1]).toBe(7);
  fireEvent.click(screen.getByRole("tab", { name: /Брак и доработка/ }));
  expect(await screen.findByRole("alert")).toHaveTextContent("нет связи");
  expect(screen.getByRole("button", { name: /^На доработке/ })).toHaveTextContent("На доработке 7");
});

it("shows «Ждут замера» next to «Ждут ОТК» only when somebody waits for a measurement", () => {
  const measuring: QcProject = { ...calm, key: "832К.", project: "832К.", counts: counts({ items: 18, waiting: 8 }), to_measure: 3 };
  show({ board: { ...board, groups: [], projects: [measuring, hot] } });
  const table = screen.getByRole("table", { name: "Проекты в ОТК" });
  expect(within(table).getAllByRole("columnheader").map((cell) => cell.textContent).slice(5, 8)).toEqual(["Ждут ОТК", "Ждут замера", "На доработке"]);
  expect(within(within(table).getByRole("row", { name: "832К." })).getAllByRole("cell")[6]).toHaveTextContent(/^3$/);
  expect(within(within(table).getByRole("row", { name: "831К." })).getAllByRole("cell")[6]).toHaveTextContent(/^0$/);   // старый ответ без поля
  cleanup();
  show({ board: { ...board, groups: [], projects: [hot] } });
  expect(screen.queryByRole("columnheader", { name: "Ждут замера" })).not.toBeInTheDocument();
});
