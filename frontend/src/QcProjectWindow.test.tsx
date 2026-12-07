import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { QcProjectWindow } from "./QcProjectWindow";
import { qualityApi, type QcBoard, type QcCounts, type QcProject, type QcProjectKb, type QcTaskCard } from "./qualityApi";

const counts = (extra: Partial<QcCounts> = {}): QcCounts => ({ items: 0, idle: 0, waiting: 0, rework: 0, rejected: 0, accepted: 0, scrapped: 0, ...extra });
const kb = (extra: Partial<QcProjectKb> = {}): QcProjectKb => ({
  task_id: "t4", task_number: "ПЗ-0412", kb: "КБ4", item: "831К..КБ4", name: "Кабельная сборка SMA RG316", quantity: 6, handed_at: "2026-12-07T08:30:00+03:00",
  control: "КСВН каждое", escalated: false, vswr_mode: "all", vswr_norm: 1.5, batch: false,
  counts: counts({ items: 6, waiting: 2, accepted: 2, rejected: 1, rework: 1 }), last_accepted_at: null, done: false, ...extra,
});
const project = (kbs: QcProjectKb[]): QcProject => ({ key: "831К.1", project: "831К.", customer: "Заказчик Север", deadline: "2026-12-12", last_handed_at: null, active: true,
  counts: counts({ items: 6, waiting: 2, accepted: 2, rejected: 1, rework: 1 }), kbs });
const board = (extra: Partial<QcBoard> = {}): QcBoard => ({ groups: [], workshop_defects: 0, expired_instruments: 0, accepted_days: 30, projects: [], ...extra });

const row = (position: number, state: string, extra: Record<string, unknown> = {}) => ({
  serial_id: `s${position}`, position, serial_number: `ПЗ-0412-000${position}`, factory_number: `FRX.831К.КБ4.${position}`, short: `.КБ4.${position}`,
  state, state_name: state, attempt: 1, version: 1, review_version: 1, reason: "", defect_number: null, defect_character: "", defect_description: "",
  decided_at: null, inspector: "", disposition: null, act_reference: "", disposed_by: "", disposed_at: null, in_qc: true, in_sample: true, vswr: null, ...extra,
});
const vswr = (value: number, norm = 1.5) => ({ id: "v", attempt: 1, max_vswr: value, max_vswr_mhz: 1000, norm_vswr_max: norm, verdict: "pass", verdict_name: "", measured_at: "", inspector: "", instrument: "" });
const card = (items: unknown[], extra: Record<string, unknown> = {}) => ({ task: { id: "t4" }, handed_at: "2026-12-07T08:30:00+03:00", items, ...extra }) as unknown as QcTaskCard;

const items4 = [
  row(1, "accepted", { vswr: vswr(1.31), inspector: "Соколова Е.", decided_at: "2026-12-07T09:40:00+03:00" }),
  row(2, "rejected", { vswr: vswr(2.1), inspector: "Соколова Е.", decided_at: "2026-12-07T10:02:00+03:00", defect_description: "КСВН вне нормы" }),
  row(3, "waiting"),
  row(4, "waiting", { attempt: 2, reason: "переделано, вернули в ОТК" }),
  row(5, "open"),
  row(6, "rework", { reason: "Переделать разъём" }),
];

function show(props: Partial<Parameters<typeof QcProjectWindow>[0]> = {}) {
  const handlers = { close: vi.fn(), onOpenTask: vi.fn(), onOpenBatch: vi.fn() };
  render(<QcProjectWindow project={project([kb()])} board={board()} canQuality {...handlers} {...props} />);
  return handlers;
}

beforeEach(() => { vi.spyOn(qualityApi, "task").mockResolvedValue(card(items4)); });
afterEach(() => { vi.restoreAllMocks(); });

it("shows the head, the facts line and a per-serial table with the VSWR column and the norm in the КБ header", async () => {
  show();
  const dialog = screen.getByRole("dialog", { name: "ОТК · проект 831К." });
  expect(within(dialog).getByRole("heading", { name: "831К." })).toBeInTheDocument();
  expect(within(dialog).getByText("Заказчик Север")).toBeInTheDocument();
  expect(within(dialog).getByText(/Срок отгрузки/)).toHaveTextContent("Срок отгрузки 12.12");
  expect(within(dialog).getByText(/Ждут ОТК/)).toHaveTextContent("Ждут ОТК 2");
  const block = within(dialog).getByRole("region", { name: /КБ4/ });
  expect(block).toHaveTextContent("Контроль: КСВН каждое · норма КСВН ≤ 1,5");
  const table = await within(block).findByRole("table", { name: "Изделия КБ4" });
  expect(within(table).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(
    ["Зав. номер", "Состояние", "КСВН", "Сдано", "Проверил", "Когда", "Замечание", ""]);
  const accepted = within(table).getByRole("row", { name: /FRX\.831К\.КБ4\.1/ });
  expect(within(accepted).getAllByRole("cell").map((cell) => cell.textContent)).toEqual(
    ["FRX.831К.КБ4.1", "годен", "1,31", "07.12 08:30", "Соколова Е.", "07.12 09:40", "", "Открыть"]);
  expect(accepted).toBeVisible();
});

it("marks a measured value over the norm in red and keeps the rejected row striped", async () => {
  show();
  const rejected = await screen.findByRole("row", { name: /FRX\.831К\.КБ4\.2/ });
  expect(rejected).toHaveClass("hot");
  expect(within(rejected).getByText("2,10").closest("td")).toHaveClass("tone-danger");
  expect(within(rejected).getByText("2,10").tagName).toBe("B");
  expect(within(screen.getByRole("row", { name: /FRX\.831К\.КБ4\.1/ })).getByText("1,31").closest("td")).not.toHaveClass("tone-danger");
  expect(rejected).toHaveTextContent("КСВН вне нормы");
});

it("has no VSWR column for a КБ without VSWR control", async () => {
  show({ project: project([kb({ vswr_mode: "none", vswr_norm: null, control: "визуально, размеры" })]) });
  const table = await screen.findByRole("table", { name: "Изделия КБ4" });
  expect(within(table).queryByRole("columnheader", { name: "КСВН" })).not.toBeInTheDocument();
  expect(screen.getByRole("region", { name: /КБ4/ })).not.toHaveTextContent("норма КСВН");
});

it("picks the row action by state: check, resume, check again, open", async () => {
  const { onOpenTask } = show();
  const table = await screen.findByRole("table", { name: "Изделия КБ4" });
  const label = (n: number) => within(within(table).getByRole("row", { name: new RegExp(`КБ4\\.${n}`) })).getByRole("button").textContent;
  expect([1, 2, 3, 4, 5, 6].map(label)).toEqual(["Открыть", "Открыть", "Проверить", "Проверить повторно", "Продолжить", "Открыть"]);
  fireEvent.click(within(within(table).getByRole("row", { name: /КБ4\.3/ })).getByRole("button", { name: "Проверить" }));
  expect(onOpenTask).toHaveBeenCalledWith("t4", "s3");
  expect(onOpenTask).toHaveBeenCalledTimes(1);
  fireEvent.click(within(table).getByRole("row", { name: /КБ4\.1/ }));
  expect(onOpenTask).toHaveBeenLastCalledWith("t4", "s1");
});

it("is read-only without the inspector's right: every action is «Открыть»", async () => {
  show({ canQuality: false });
  const table = await screen.findByRole("table", { name: "Изделия КБ4" });
  expect(within(table).getAllByRole("button").map((button) => button.textContent)).toEqual(Array(6).fill("Открыть"));
});

it("shows «принят по образцу» for an item accepted by the sample", async () => {
  vi.spyOn(qualityApi, "task").mockResolvedValue(card([row(1, "accepted", { accepted_by_sample: true, sample_of: "FRX.831К.КБ4.1", in_sample: false }), row(2, "accepted")]));
  show();
  expect(await screen.findByText("принят по образцу FRX.831К.КБ4.1")).toBeInTheDocument();
});

it("says «ещё не сдано» only when every item is idle, even if some box was handed", () => {
  show({ project: project([kb({ counts: counts({ items: 6, idle: 6 }) })]) });
  expect(screen.getByText("В ОТК ещё не сдано")).toBeInTheDocument();
  expect(qualityApi.task).not.toHaveBeenCalled();
});

it("loads a КБ with a handed moment but some items still idle", async () => {
  show({ project: project([kb({ counts: counts({ items: 6, idle: 3, waiting: 3 }) })]) });
  expect(screen.queryByText("В ОТК ещё не сдано")).not.toBeInTheDocument();
  await screen.findByRole("table", { name: "Изделия КБ4" });
});

it("says a КБ is not handed to ОТК yet and does not load it", () => {
  const spy = qualityApi.task as ReturnType<typeof vi.fn>;
  show({ project: project([kb({ handed_at: null, counts: counts({ items: 6, idle: 6 }) })]) });
  expect(screen.getByText("В ОТК ещё не сдано")).toBeInTheDocument();
  expect(spy).not.toHaveBeenCalled();
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
});

it("flags an escalated КБ and shows the ПЗ number only when the КБ has several tasks", async () => {
  show({ project: project([kb({ escalated: true }), kb({ task_id: "t5", task_number: "ПЗ-0500" })]) });
  const blocks = screen.getAllByRole("region", { name: /КБ4/ });
  expect(blocks).toHaveLength(2);
  expect(blocks[0]).toHaveTextContent("сплошной — выборка не прошла");
  expect(blocks[0].querySelector(".esc")).not.toBeNull();
  expect(blocks[0]).toHaveTextContent("КБ4 (ПЗ-0412)");
  expect(blocks[1]).toHaveTextContent("КБ4 (ПЗ-0500)");
  await waitFor(() => expect(screen.getAllByRole("table")).toHaveLength(2));
});

it("has no ПЗ number for a КБ with one task", async () => {
  show();
  await screen.findByRole("table");
  expect(screen.getByRole("region", { name: /КБ4/ })).not.toHaveTextContent("ПЗ-0412");
});

it("lists boxes of a batch КБ with «Принять партию» and the earlier inspections", async () => {
  const group = { key: "box:b1", column: "waiting", kind: "batch", task: { id: "t4" }, control: "", handed_at: "2026-12-06T15:05:00+03:00", items: [], vswr: null,
    box: { id: "b1", number: "000011-7", code: "К-118", available: "40" } } as unknown as QcBoard["groups"][number];
  const history = [{ task_id: "t4", box: "К-104", quantity: 60, accepted: 60, rejected: 0, inspector: "Ильин А.", inspected_at: "2026-12-05T10:00:00+03:00", handed_at: "2026-12-04T17:20:00+03:00" },
    { task_id: "t4", box: "К-109", quantity: 20, accepted: 19, rejected: 1, inspector: "Соколова Е.", inspected_at: "2026-12-06T10:00:00+03:00" },
    { task_id: "other", box: "К-1", quantity: 1, accepted: 1, rejected: 0, inspector: "X", inspected_at: "2026-12-06T10:00:00+03:00" }];
  const { onOpenBatch } = show({ project: project([kb({ batch: true, vswr_mode: "none" })]), board: board({ groups: [group], batch_history: history }) });
  const table = await screen.findByRole("table", { name: "Коробки КБ4" });
  expect(within(table).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Коробка", "Шт", "Состояние", "Сдано", "Принято", "Проверил", "Замечание", ""]);
  const rows = within(table).getAllByRole("row").slice(1);
  expect(rows.map((entry) => entry.querySelector("td")?.textContent)).toEqual(["К-118", "К-109", "К-104"]);
  expect(rows[1]).toHaveTextContent("принята");
  expect(rows[1]).toHaveTextContent("брак 1 шт");
  expect(within(rows[2]).getByRole("button")).toHaveTextContent("Открыть");
  // «Сдано» — сдача самой коробки (не общий момент КБ), «Принято» — приёмка ОТК.
  expect(rows[0]).toHaveTextContent("06.12 15:05");
  expect(rows[1]).toHaveTextContent("06.12 10:00");
  expect(rows[2]).toHaveTextContent("05.12 10:00");
  expect(rows[2]).toHaveTextContent("04.12 17:20");
  fireEvent.click(within(rows[0]).getByRole("button", { name: "Принять партию" }));
  expect(onOpenBatch).toHaveBeenCalledWith(group);
  expect(qualityApi.task).not.toHaveBeenCalled();
});

it("offers «Открыть» instead of «Принять партию» without the inspector's right", async () => {
  const group = { key: "box:b1", column: "waiting", kind: "batch", task: { id: "t4" }, handed_at: null, items: [], vswr: null, box: { id: "b1", number: "1", code: null, available: "5" } } as unknown as QcBoard["groups"][number];
  show({ canQuality: false, project: project([kb({ batch: true })]), board: board({ groups: [group] }) });
  expect(await screen.findByRole("button", { name: "Открыть" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Принять партию" })).not.toBeInTheDocument();
});

it("highlights the scanned serial and scrolls it into view", async () => {
  const scroll = vi.fn();
  Element.prototype.scrollIntoView = scroll;
  show({ highlight: "s3" });
  const selected = await screen.findByRole("row", { name: /КБ4\.3/ });
  expect(selected).toHaveAttribute("aria-current", "true");
  expect(selected).toHaveClass("sel");
  expect(screen.getByRole("row", { name: /КБ4\.1/ })).not.toHaveAttribute("aria-current");
  await waitFor(() => expect(scroll).toHaveBeenCalled());
});

it("refetches a КБ only when its own data changed or its task card reported a change, keeping the highlight", async () => {
  const spy = qualityApi.task as ReturnType<typeof vi.fn>;
  const props = { project: project([kb()]), canQuality: true, highlight: "s3", close: vi.fn(), onOpenTask: vi.fn(), onOpenBatch: vi.fn() };
  const { rerender } = render(<QcProjectWindow {...props} board={board()} />);
  await screen.findByRole("table");
  expect(spy).toHaveBeenCalledTimes(1);
  // Доска перечитана, но КБ та же — без запроса.
  rerender(<QcProjectWindow {...props} project={project([kb()])} board={board()} />);
  expect(spy).toHaveBeenCalledTimes(1);
  // Изменились счётчики КБ — перечитывается.
  spy.mockResolvedValue(card([row(3, "accepted", { inspector: "Соколова Е." })]));
  rerender(<QcProjectWindow {...props} project={project([kb({ counts: counts({ items: 6, waiting: 1, accepted: 3, rejected: 1, rework: 1 }) })])} board={board()} />);
  await waitFor(() => expect(spy).toHaveBeenCalledTimes(2));
  const updated = await screen.findByRole("row", { name: /КБ4\.3/ });
  await waitFor(() => expect(updated).toHaveTextContent("годен"));
  expect(updated).toHaveAttribute("aria-current", "true");
  // В карточке задания этой КБ что-то сделали — перечитывается и при тех же счётчиках; чужое задание не трогает.
  const same = project([kb({ counts: counts({ items: 6, waiting: 1, accepted: 3, rejected: 1, rework: 1 }) })]);
  rerender(<QcProjectWindow {...props} project={same} board={board()} refreshed={{ taskId: "other", n: 1 }} />);
  expect(spy).toHaveBeenCalledTimes(2);
  rerender(<QcProjectWindow {...props} project={same} board={board()} refreshed={{ taskId: "t4", n: 1 }} />);
  await waitFor(() => expect(spy).toHaveBeenCalledTimes(3));
});

const control = (extra: Record<string, unknown> = {}) => ({ mode: "sample", every: 3, text: "выборочно 1 из 3", escalated: false, escalation_reason: "", ...extra });
const buttons = async (items: unknown[], otk: unknown, props: Partial<Parameters<typeof QcProjectWindow>[0]> = {}) => {
  vi.spyOn(qualityApi, "task").mockResolvedValue(card(items, { otk_control: otk }));
  show(props);
  const table = await screen.findByRole("table", { name: "Изделия КБ4" });
  return within(table).getAllByRole("button").map((button) => button.textContent);
};

it("«1 из N» without VSWR: only the ОТК sample is «Проверить», the rest «Открыть»", async () => {
  const items = [row(1, "waiting", { in_sample: false, otk_sample: true }), row(2, "waiting", { in_sample: false, otk_sample: false }),
    row(3, "waiting", { in_sample: false, otk_sample: false })];
  expect(await buttons(items, control(), { project: project([kb({ vswr_mode: "none", vswr_norm: null })]) })).toEqual(["Проверить", "Открыть", "Открыть"]);
});

it("«1 из N» with VSWR: the VSWR sample is checked too, the rest «Открыть»", async () => {
  const items = [row(1, "waiting", { in_sample: false, otk_sample: true }), row(2, "waiting", { in_sample: true, otk_sample: false }),
    row(3, "waiting", { in_sample: false, otk_sample: false })];
  expect(await buttons(items, control())).toEqual(["Проверить", "Проверить", "Открыть"]);
});

it("escalated control and «каждое изделие» check every item", async () => {
  const items = [row(1, "waiting", { in_sample: false, otk_sample: false }), row(2, "waiting", { in_sample: false, otk_sample: false, attempt: 2 })];
  expect(await buttons(items, control({ escalated: true }))).toEqual(["Проверить", "Проверить повторно"]);
  vi.restoreAllMocks();
  expect(await buttons(items, control({ mode: "all", every: null }))).toEqual(["Проверить", "Проверить повторно"]);
});

it("shows a loading line, then its own error line when a КБ fails, without hiding the other КБ", async () => {
  vi.spyOn(qualityApi, "task").mockImplementation((id) => id === "t4" ? new Promise<QcTaskCard>(() => {}) : Promise.reject(new Error("Нет связи с ERP")));
  show({ project: project([kb(), kb({ task_id: "t5", kb: "КБ3" })]) });
  expect(within(screen.getByRole("region", { name: /КБ4/ })).getByText("Загрузка…")).toBeInTheDocument();
  expect(await within(screen.getByRole("region", { name: /КБ3/ })).findByRole("alert")).toHaveTextContent("Нет связи с ERP");
});

it("never collapses accepted rows and closes with the button", async () => {
  const { close } = show();
  await screen.findByRole("table");
  expect(document.querySelector("details")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть" }));
  expect(close).toHaveBeenCalled();
});

it("offers «Принять партию» only for a serial КБ with items waiting for ОТК, and only with the quality right", async () => {
  const batchAccept = vi.spyOn(qualityApi, "getBatchAccept").mockReturnValue(new Promise(() => {}));
  const { unmount } = render(<QcProjectWindow project={project([kb()])} board={board()} canQuality close={vi.fn()} onOpenTask={vi.fn()} onOpenBatch={vi.fn()} />);
  const button = await screen.findByRole("button", { name: "Принять партию (2 шт.)" });
  fireEvent.click(button);
  expect(batchAccept).toHaveBeenCalledWith("t4");
  expect(screen.getByRole("dialog", { name: "Принять партию" })).toBeInTheDocument();
  unmount();
  for (const [name, props] of [["no waiting", { project: project([kb({ counts: counts({ items: 6, accepted: 6 }) })]) }], ["boxes", { project: project([kb({ batch: true })]) }], ["no right", { canQuality: false }]] as const) {
    const view = render(<QcProjectWindow project={project([kb()])} board={board()} canQuality close={vi.fn()} onOpenTask={vi.fn()} onOpenBatch={vi.fn()} {...props} />);
    expect(screen.queryByRole("button", { name: /^Принять партию \(/ }), name).not.toBeInTheDocument();
    view.unmount();
  }
});
