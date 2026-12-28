import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { batchOffer, boxRejects, QcProjectWindow } from "./QcProjectWindow";

// Правая часть — своя карточка изделия (QcItemPanel, свои тесты): здесь заглушка, видно, какое изделие открыто и что окно
// передаёт ему (рабочее место, запомненный прибор, переход к следующему).
vi.mock("./QcItemWindow", () => ({
  QcItemPanel: (props: { serialId: string; shippedWithoutQc?: boolean; nextWaiting?: { serial_id: string } | null; pane?: boolean; tools?: Record<string, string>; onNavigate?: (id: string) => void;
    onToolPicked?: (kind: string, id: string) => void; onDecided?: (text: string) => void }) =>
    <div data-testid="pane" data-shipped={String(Boolean(props.shippedWithoutQc))} data-next={props.nextWaiting === undefined ? "server" : props.nextWaiting?.serial_id ?? "none"}
      data-pane={String(Boolean(props.pane))} data-tools={JSON.stringify(props.tools ?? {})}>изделие {props.serialId}
      <button type="button" onClick={() => props.onNavigate?.("s4")}>дальше</button>
      <button type="button" onClick={() => props.onToolPicked?.("dimensions", "si-1")}>прибор</button>
      <button type="button" onClick={() => { props.onDecided?.("КБ4.3 — брак записан"); props.onNavigate?.("s4"); }}>брак</button></div>,
}));
import { productionApi } from "./api";
import { qualityApi, type QcBoard, type QcCounts, type QcProject, type QcProjectKb, type QcTaskCard } from "./qualityApi";

const counts = (extra: Partial<QcCounts> = {}): QcCounts => ({ items: 0, idle: 0, waiting: 0, rework: 0, rejected: 0, accepted: 0, scrapped: 0, ...extra });
const kb = (extra: Partial<QcProjectKb> = {}): QcProjectKb => ({
  task_id: "t4", task_number: "ПЗ-0412", kb: "КБ4", item: "831К..КБ4", name: "Кабельная сборка SMA RG316", quantity: 6, handed_at: "2026-12-07T08:30:00+01:00",
  control: "КСВН каждое", escalated: false, vswr_mode: "all", vswr_norm: 1.5, batch: false,
  counts: counts({ items: 6, waiting: 2, accepted: 2, rejected: 1, rework: 1 }), last_accepted_at: null, done: false, ...extra,
});
const project = (kbs: QcProjectKb[]): QcProject => ({ key: "831К.1", project: "831К.", customer: "Заказчик Север", deadline: "2026-12-12", last_handed_at: null, active: true,
  counts: counts({ items: 6, waiting: 2, accepted: 2, rejected: 1, rework: 1 }), kbs });
const board = (extra: Partial<QcBoard> = {}): QcBoard => ({ groups: [], workshop_defects: 0, expired_instruments: 0, accepted_days: 30, projects: [], ...extra });

const row = (position: number, state: string, extra: Record<string, unknown> = {}) => ({
  serial_id: `s${position}`, position, serial_number: `ПЗ-0412-000${position}`, factory_number: `FRX.831К.КБ4.${position}`, short: `.КБ4.${position}`,
  state, state_name: ({ waiting: "Ждёт ОТК", open: "Проверяется", accepted: "Годен", rework: "На доработке", rejected: "Брак — решение", rejected_batch: "Брак — приёмка коробкой",
    scrapped: "Списан", idle: "Не сдано в ОТК" } as Record<string, string>)[state], attempt: 1, version: 1, review_version: 1, reason: "", defect_number: null, defect_character: "", defect_description: "",
  decided_at: null, inspector: "", disposition: null, act_reference: "", disposed_by: "", disposed_at: null, in_qc: true, in_sample: true, vswr: null, ...extra,
});
const vswr = (value: number, norm = 1.5) => ({ id: "v", attempt: 1, max_vswr: value, max_vswr_mhz: 1000, norm_vswr_max: norm, verdict: "pass", verdict_name: "", measured_at: "", inspector: "", instrument: "" });
const card = (items: unknown[], extra: Record<string, unknown> = {}) => ({ task: { id: "t4" }, handed_at: "2026-12-07T08:30:00+01:00", items, ...extra }) as unknown as QcTaskCard;

const items4 = [
  row(1, "accepted", { vswr: vswr(1.31), inspector: "Соколова Е.", decided_at: "2026-12-07T09:40:00+01:00" }),
  row(2, "rejected", { vswr: vswr(2.1), inspector: "Соколова Е.", decided_at: "2026-12-07T10:02:00+01:00", defect_description: "КСВН вне нормы" }),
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

const table = () => screen.findByRole("table", { name: "Изделия КБ4" });
const rowOf = (n: number) => screen.getByRole("row", { name: new RegExp(`КБ4\\.${n}`) });

it("shows the head, the facts line, the КБ list and a per-serial table without a column of buttons", async () => {
  show();
  const dialog = screen.getByRole("dialog", { name: "ОТК · проект 831К." });
  expect(within(dialog).getByRole("heading", { name: "831К." })).toBeInTheDocument();
  expect(within(dialog).getByText("Заказчик Север")).toBeInTheDocument();
  expect(within(dialog).getByText(/Срок отгрузки/)).toHaveTextContent("Срок отгрузки 12.12");
  expect(within(dialog).getByText(/Ждут ОТК/)).toHaveTextContent("Ждут ОТК 2");
  const kbs = within(dialog).getByRole("navigation", { name: "КБ проекта" });
  expect(within(kbs).getByRole("button", { pressed: true })).toHaveTextContent("КСВН — у каждого изделия · норма КСВН ≤ 1,50");
  const grid = await table();
  expect(within(grid).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Номер", "Состояние", "КСВН", "Проверил", "Когда"]);
  const accepted = within(grid).getByRole("row", { name: /КБ4\.1/ });
  expect(within(accepted).getAllByRole("cell").map((cell) => cell.textContent)).toEqual(["КБ4.1", "годен", "1,31", "Соколова Е.", "07.12 09:40"]);
  // Полный заводской номер — в подсказке строки; кто, когда и замечание — над карточкой изделия, а не колонками списка.
  expect(within(accepted).getByText("КБ4.1")).toHaveAttribute("title", "FRX.831К.КБ4.1");
  expect(within(grid).queryAllByRole("button")).toHaveLength(0);
});

it("marks a measured value over the norm in red and keeps the rejected row striped", async () => {
  show();
  await table();
  const rejected = rowOf(2);
  expect(rejected).toHaveClass("hot");
  expect(within(rejected).getByText("2,10").closest("td")).toHaveClass("tone-danger");
  expect(within(rejected).getByText("2,10").tagName).toBe("B");
  expect(within(rowOf(1)).getByText("1,31").closest("td")).not.toHaveClass("tone-danger");
  expect(rejected).not.toHaveTextContent("КСВН вне нормы");
  // Кто, когда и чем плохо говорит карточка изделия справа (свои тесты) — вторым разом над ней это не стоит.
  fireEvent.click(rejected);
  expect(screen.getByTestId("pane").parentElement!.children).toHaveLength(1);
});

// Гонка из CI (22.12): нажатие в тот же миг, когда строки появились, перебивал выбор по умолчанию — открывалось первое ждущее.
it("keeps the row clicked at the very moment the rows appear: the default pick does not override it", async () => {
  const flag = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean };
  let give: (value: QcTaskCard) => void = () => undefined;
  vi.spyOn(qualityApi, "task").mockReturnValue(new Promise((resolve) => { give = resolve; }));
  show();
  const clicked = new Promise<void>((done) => {
    const seen = new MutationObserver(() => {
      const target = screen.queryByRole("row", { name: /КБ4\.2/ });
      if (target) { seen.disconnect(); target.click(); done(); }
    });
    seen.observe(document.body, { childList: true, subtree: true });
  });
  const before = flag.IS_REACT_ACT_ENVIRONMENT;
  flag.IS_REACT_ACT_ENVIRONMENT = false;   // как в браузере: эффекты отрисовки идут после неё, а не вместе с ней
  try {
    give(card(items4));
    await clicked;
    await new Promise((done) => setTimeout(done, 50));
  } finally { flag.IS_REACT_ACT_ENVIRONMENT = before; }
  expect(rowOf(2)).toHaveAttribute("aria-selected", "true");
  expect(screen.getByTestId("pane")).toHaveTextContent("изделие s2");
});

it("hides the КСВН column while no item of the КБ has a measurement, and keeps the list to number and state", async () => {
  vi.spyOn(qualityApi, "task").mockResolvedValue(card([row(1, "waiting"), row(2, "waiting")]));
  show();
  const grid = await table();
  expect(within(grid).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Номер", "Состояние"]);
  // У ждущего изделия решения ещё нет — строки решения над карточкой тоже нет.
  expect(screen.queryByLabelText("Решение по изделию")).not.toBeInTheDocument();
});

it("has no VSWR column for a КБ without VSWR control", async () => {
  show({ project: project([kb({ vswr_mode: "none", vswr_norm: null, control: "визуально, размеры" })]) });
  const grid = await table();
  expect(within(grid).queryByRole("columnheader", { name: "КСВН" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { pressed: true })).not.toHaveTextContent("норма КСВН");
});

// Макет 01: изделие открывается справа в той же раме, первое ждущее ОТК — сразу; строка — клик или Enter.
it("opens the first item waiting for ОТК on the right and another one by its row", async () => {
  const { onOpenTask } = show();
  await table();
  await waitFor(() => expect(screen.getByTestId("pane")).toHaveTextContent("изделие s3"));
  expect(screen.getByTestId("pane")).toHaveAttribute("data-pane", "true");
  expect(rowOf(3)).toHaveAttribute("aria-selected", "true");
  fireEvent.click(rowOf(1));
  expect(screen.getByTestId("pane")).toHaveTextContent("изделие s1");
  fireEvent.keyDown(rowOf(5), { key: "Enter" });
  expect(screen.getByTestId("pane")).toHaveTextContent("изделие s5");
  expect(rowOf(5)).toHaveClass("sel");
  // После решения карточка изделия сама называет следующее — выбор в таблице идёт за ней.
  fireEvent.click(screen.getByRole("button", { name: "дальше" }));
  expect(rowOf(4)).toHaveAttribute("aria-selected", "true");
  expect(onOpenTask).not.toHaveBeenCalled();
});

it("remembers the instrument picked for a check until another КБ is chosen", async () => {
  show({ project: project([kb(), kb({ task_id: "t5", kb: "КБ3" })]) });
  await table();
  await screen.findByTestId("pane");
  fireEvent.click(screen.getByRole("button", { name: "прибор" }));
  fireEvent.click(rowOf(1));
  expect(screen.getByTestId("pane")).toHaveAttribute("data-tools", JSON.stringify({ dimensions: "si-1" }));
  fireEvent.click(screen.getByRole("button", { name: /^КБ3/ }));
  await waitFor(() => expect(screen.getByTestId("pane")).toHaveAttribute("data-tools", "{}"));
});

it("marks the sample of a «1 из N» КБ in its row instead of a different button", async () => {
  vi.spyOn(qualityApi, "task").mockResolvedValue(card([row(1, "waiting", { in_sample: false, otk_sample: true }), row(2, "waiting", { in_sample: false, otk_sample: false })],
    { otk_control: { mode: "sample", every: 3, text: "выборочно 1 из 3", escalated: false, escalation_reason: "" } }));
  show();
  await table();
  expect(within(rowOf(1)).getByText("образец")).toBeInTheDocument();
  expect(within(rowOf(2)).queryByText("образец")).not.toBeInTheDocument();
});

it("shows «принят по образцу» for an item accepted by the sample", async () => {
  vi.spyOn(qualityApi, "task").mockResolvedValue(card([row(1, "accepted", { accepted_by_sample: true, sample_of: "FRX.831К.КБ4.1", in_sample: false }), row(2, "accepted")]));
  show();
  const tag = await screen.findAllByText("по образцу");
  expect(tag[0]).toHaveAttribute("title", "принят по образцу FRX.831К.КБ4.1");
});

it("says «ещё не сдано» only when every item is idle, and does not load it", () => {
  show({ project: project([kb({ handed_at: null, counts: counts({ items: 6, idle: 6 }) })]) });
  expect(screen.getAllByText("В ОТК ещё не сдано").length).toBeGreaterThan(0);
  expect(qualityApi.task).not.toHaveBeenCalled();
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
});

it("loads a КБ with a handed moment but some items still idle", async () => {
  show({ project: project([kb({ counts: counts({ items: 6, idle: 3, waiting: 3 }) })]) });
  await table();
});

it("flags an escalated КБ and shows the ПЗ number only when the КБ has several tasks", async () => {
  show({ project: project([kb({ escalated: true }), kb({ task_id: "t5", task_number: "ПЗ-0500" })]) });
  const buttons = within(screen.getByRole("navigation", { name: "КБ проекта" })).getAllByRole("button").filter((button) => button.hasAttribute("aria-pressed"));
  expect(buttons).toHaveLength(2);
  expect(buttons[0]).toHaveTextContent("КБ4 (ПЗ-0412)");
  expect(buttons[0]).toHaveTextContent("сплошной — выборка не прошла, замер каждой штуки");
  expect(buttons[1]).toHaveTextContent("КБ4 (ПЗ-0500)");
  await table();
});

it("has no ПЗ number for a КБ with one task", async () => {
  show();
  await table();
  expect(screen.getByRole("navigation", { name: "КБ проекта" })).not.toHaveTextContent("ПЗ-0412");
});

const waitingBox = { key: "box:b1", column: "waiting", kind: "batch", task: { id: "t4" }, control: "", handed_at: "2026-12-06T15:05:00+01:00", items: [], vswr: null,
  box: { id: "b1", number: "000011-7", code: "К-118", available: "40" } } as unknown as QcBoard["groups"][number];
const boxHistory = [{ task_id: "t4", box: "К-104", quantity: 60, accepted: 60, rejected: 0, inspector: "Ильин А.", inspected_at: "2026-12-05T10:00:00+01:00", handed_at: "2026-12-04T17:20:00+01:00" },
  { task_id: "t4", box: "К-109", quantity: 20, accepted: 19, rejected: 1, inspector: "Соколова Е.", inspected_at: "2026-12-06T10:00:00+01:00" },
  { task_id: "other", box: "К-1", quantity: 1, accepted: 1, rejected: 0, inspector: "X", inspected_at: "2026-12-06T10:00:00+01:00" }];

it("lists boxes of a batch КБ and decides the waiting box on the right, an accepted one shows its result", async () => {
  const boxPane = vi.fn((group: QcBoard["groups"][number]) => <form aria-label={`Коробка ${group.box?.code}`}>решение</form>);
  const { onOpenTask } = show({ project: project([kb({ batch: true, vswr_mode: "none" })]), board: board({ groups: [waitingBox], batch_history: boxHistory }), boxPane });
  const grid = await screen.findByRole("table", { name: "Коробки КБ4" });
  expect(within(grid).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Коробка", "Шт", "Состояние", "Сдано"]);
  const rows = within(grid).getAllByRole("row").slice(1);
  expect(rows.map((entry) => entry.querySelector("td")?.textContent)).toEqual(["К-118", "К-109", "К-104"]);
  expect(rows[1]).toHaveTextContent("принята");
  expect(rows[0]).toHaveTextContent("06.12 15:05");
  expect(rows[2]).toHaveTextContent("04.12 17:20");
  // Ждущая коробка выбрана сразу — решение справа, без окна поверх.
  expect(await screen.findByRole("form", { name: "Коробка К-118" })).toBeInTheDocument();
  expect(boxPane).toHaveBeenLastCalledWith(waitingBox);
  fireEvent.click(rows[1]);
  const pane = screen.getByRole("complementary", { name: "Выбранное" });
  expect(pane).toHaveTextContent("Коробка К-109");
  expect(pane).toHaveTextContent("Принята06.12 10:00");
  expect(pane).toHaveTextContent("ПроверилСоколова Е.");
  expect(pane).toHaveTextContent("Годных19 шт");
  expect(pane).toHaveTextContent("Брак1 шт");
  expect(pane).toHaveTextContent("Замечаниебрак 1 шт");
  // «Карточка задания» одна — в строке КБ над списком и панелью.
  expect(screen.getAllByRole("button", { name: /Карточка задания/ })).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "Карточка задания КБ4" }));
  expect(onOpenTask).toHaveBeenCalledWith("t4");
  expect(qualityApi.task).not.toHaveBeenCalled();
});

it("offers «Открыть коробку» instead of the decision without the inspector's right", async () => {
  const { onOpenBatch } = show({ canQuality: false, project: project([kb({ batch: true })]), board: board({ groups: [waitingBox] }), boxPane: () => <p>решение</p> });
  fireEvent.click(await screen.findByRole("button", { name: "Открыть коробку" }));
  expect(onOpenBatch).toHaveBeenCalledWith(waitingBox);
  expect(screen.queryByText("решение")).not.toBeInTheDocument();
});

it("opens the scanned serial of the board on the right, in its КБ", async () => {
  const scroll = vi.fn();
  Element.prototype.scrollIntoView = scroll;
  vi.spyOn(qualityApi, "task").mockImplementation((id) => Promise.resolve(id === "t5" ? card([row(7, "waiting", { serial_id: "s7", factory_number: "FRX.831К.КБ3.7" })]) : card(items4)));
  show({ project: project([kb(), kb({ task_id: "t5", kb: "КБ3" })]), highlight: "s7", highlightTask: "t5" });
  expect(await screen.findByRole("table", { name: "Изделия КБ3" })).toBeInTheDocument();
  expect(screen.getByTestId("pane")).toHaveTextContent("изделие s7");
  await waitFor(() => expect(scroll).toHaveBeenCalled());
});

it("finds a scanned factory number of any КБ of the project from the line over the table", async () => {
  vi.spyOn(qualityApi, "task").mockImplementation((id) => Promise.resolve(id === "t5" ? card([row(7, "waiting", { serial_id: "s7", factory_number: "FRX.831К.КБ3.7" })]) : card(items4)));
  const scan = vi.spyOn(qualityApi, "scan").mockResolvedValueOnce({ items: [{ serial_id: "s7", serial_number: "", factory_number: "FRX.831К.КБ3.7", task_id: "t5", task_number: "", project: "831К.", item: "", short: ".КБ3.7", status: "" }] })
    .mockResolvedValueOnce({ items: [{ serial_id: "x", serial_number: "", factory_number: "FRX.900К.КБ1.1", task_id: "zz", task_number: "", project: "900К.", item: "", short: "", status: "" }] });
  show({ project: project([kb(), kb({ task_id: "t5", kb: "КБ3" })]) });
  await table();
  const field = screen.getByRole("searchbox", { name: "Скан или номер в проекте" });
  fireEvent.change(field, { target: { value: "FRX.831К.КБ3.7" } });
  fireEvent.submit(field);
  await waitFor(() => expect(screen.getByTestId("pane")).toHaveTextContent("изделие s7"));
  expect(scan).toHaveBeenCalledWith("FRX.831К.КБ3.7");
  expect(screen.getByRole("button", { pressed: true })).toHaveTextContent("КБ3");
  fireEvent.change(field, { target: { value: "FRX.900К.КБ1.1" } });
  fireEvent.submit(field);
  expect(await screen.findByRole("alert")).toHaveTextContent("«FRX.900К.КБ1.1» — в проекте 831К. такого изделия нет");
});

it("refetches a КБ only when its own data changed or its task card reported a change, keeping the selection", async () => {
  const spy = qualityApi.task as ReturnType<typeof vi.fn>;
  const props = { project: project([kb()]), canQuality: true, highlight: "s3", close: vi.fn(), onOpenTask: vi.fn(), onOpenBatch: vi.fn() };
  const { rerender } = render(<QcProjectWindow {...props} board={board()} />);
  await screen.findByRole("table");
  expect(spy).toHaveBeenCalledTimes(1);
  rerender(<QcProjectWindow {...props} project={project([kb()])} board={board()} />);
  expect(spy).toHaveBeenCalledTimes(1);
  spy.mockResolvedValue(card([row(3, "accepted", { inspector: "Соколова Е." })]));
  rerender(<QcProjectWindow {...props} project={project([kb({ counts: counts({ items: 6, waiting: 1, accepted: 3, rejected: 1, rework: 1 }) })])} board={board()} />);
  await waitFor(() => expect(spy).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(rowOf(3)).toHaveTextContent("годен"));
  expect(rowOf(3)).toHaveAttribute("aria-selected", "true");
  const same = project([kb({ counts: counts({ items: 6, waiting: 1, accepted: 3, rejected: 1, rework: 1 }) })]);
  rerender(<QcProjectWindow {...props} project={same} board={board()} refreshed={{ taskId: "other", n: 1 }} />);
  expect(spy).toHaveBeenCalledTimes(2);
  rerender(<QcProjectWindow {...props} project={same} board={board()} refreshed={{ taskId: "t4", n: 1 }} />);
  await waitFor(() => expect(spy).toHaveBeenCalledTimes(3));
});

it("refetches a КБ when a box was closed in the background: only the closed-box count changed", async () => {
  const spy = qualityApi.task as ReturnType<typeof vi.fn>;
  const props = { board: board(), canQuality: true, close: vi.fn(), onOpenTask: vi.fn(), onOpenBatch: vi.fn() };
  const { rerender } = render(<QcProjectWindow {...props} project={project([kb({ boxes_closed: 1 })])} />);
  await screen.findByRole("table");
  rerender(<QcProjectWindow {...props} project={project([kb({ boxes_closed: 1 })])} />);
  expect(spy).toHaveBeenCalledTimes(1);
  rerender(<QcProjectWindow {...props} project={project([kb({ boxes_closed: 2 })])} />);
  await waitFor(() => expect(spy).toHaveBeenCalledTimes(2));
});

it("shows a loading line, then the КБ's own error line", async () => {
  vi.spyOn(qualityApi, "task").mockImplementation((id) => id === "t4" ? new Promise<QcTaskCard>(() => {}) : Promise.reject(new Error("Нет связи с ERP")));
  show({ project: project([kb(), kb({ task_id: "t5", kb: "КБ3" })]) });
  expect(within(screen.getByRole("region", { name: /КБ4/ })).getByText("Загрузка…")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /^КБ3/ }));
  expect(await within(screen.getByRole("region", { name: /КБ3/ })).findByRole("alert")).toHaveTextContent("Нет связи с ERP");
});

it("closes with «×» and shows the last result line", async () => {
  const { close } = show({ notice: "Коробка К-118 принята: 40 шт" });
  await table();
  expect(screen.getByRole("status")).toHaveTextContent("Коробка К-118 принята: 40 шт");
  fireEvent.click(screen.getByRole("button", { name: "Закрыть" }));
  expect(close).toHaveBeenCalled();
});

it("offers «Принять партию» only for a serial КБ with items waiting for ОТК, and only with the quality right", async () => {
  const batchAccept = vi.spyOn(qualityApi, "getBatchAccept").mockReturnValue(new Promise(() => {}));
  const { unmount } = render(<QcProjectWindow project={project([kb()])} board={board()} canQuality close={vi.fn()} onOpenTask={vi.fn()} onOpenBatch={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: "Принять партию · ждут 2 шт" }));
  expect(batchAccept).toHaveBeenCalledWith("t4");
  expect(screen.getByRole("dialog", { name: "Принять партию" })).toBeInTheDocument();
  unmount();
  for (const [name, props] of [["no waiting", { project: project([kb({ counts: counts({ items: 6, accepted: 6 }) })]) }], ["boxes", { project: project([kb({ batch: true })]) }], ["no right", { canQuality: false }]] as const) {
    const view = render(<QcProjectWindow project={project([kb()])} board={board()} canQuality close={vi.fn()} onOpenTask={vi.fn()} onOpenBatch={vi.fn()} {...props} />);
    expect(screen.queryByRole("button", { name: /^Принять партию \(/ }), name).not.toBeInTheDocument();
    view.unmount();
  }
});

// Ревью #1324: скан изделия другой КБ (в строке над таблицей и на доске) — с чистого листа, как выбор КБ слева.
it("forgets the remembered instrument when a scan opens an item of another КБ", async () => {
  vi.spyOn(qualityApi, "task").mockImplementation((id) => Promise.resolve(id === "t5" ? card([row(7, "waiting", { serial_id: "s7", factory_number: "FRX.831К.КБ3.7" })]) : card(items4)));
  vi.spyOn(qualityApi, "scan").mockResolvedValue({ items: [{ serial_id: "s7", serial_number: "", factory_number: "FRX.831К.КБ3.7", task_id: "t5", task_number: "", project: "831К.", item: "", short: ".КБ3.7", status: "" }] });
  const props = { project: project([kb(), kb({ task_id: "t5", kb: "КБ3" })]), board: board(), canQuality: true, close: vi.fn(), onOpenTask: vi.fn(), onOpenBatch: vi.fn() };
  const { rerender } = render(<QcProjectWindow {...props} />);
  await table();
  fireEvent.click(await screen.findByRole("button", { name: "прибор" }));
  const field = screen.getByRole("searchbox", { name: "Скан или номер в проекте" });
  fireEvent.change(field, { target: { value: "FRX.831К.КБ3.7" } });
  fireEvent.submit(field);
  await waitFor(() => expect(screen.getByTestId("pane")).toHaveTextContent("изделие s7"));
  expect(screen.getByTestId("pane")).toHaveAttribute("data-tools", "{}");
  // Назад в КБ4, прибор снова выбран — скан на доске уводит в КБ3 и тоже забывает его.
  fireEvent.click(screen.getByRole("button", { name: /^КБ4/ }));
  await table();
  fireEvent.click(await screen.findByRole("button", { name: "прибор" }));
  rerender(<QcProjectWindow {...props} highlight="s7" highlightTask="t5" />);
  await waitFor(() => expect(screen.getByTestId("pane")).toHaveTextContent("изделие s7"));
  expect(screen.getByTestId("pane")).toHaveAttribute("data-tools", "{}");
});

it("says the reject was recorded after the selection moved on, until the next pick", async () => {
  const onPick = vi.fn();
  show({ onPick });
  await table();
  fireEvent.click(await screen.findByRole("button", { name: "брак" }));
  expect(screen.getByRole("status")).toHaveTextContent("КБ4.3 — брак записан");
  expect(rowOf(4)).toHaveAttribute("aria-selected", "true");
  expect(onPick).not.toHaveBeenCalled();
  fireEvent.click(rowOf(1));
  expect(screen.queryByText("КБ4.3 — брак записан")).not.toBeInTheDocument();
  expect(onPick).toHaveBeenCalledTimes(1);
});

it("opens the batch measurement files of a VSWR КБ and the task card of the chosen КБ", async () => {
  const task = vi.spyOn(productionApi, "vswrTask").mockReturnValue(new Promise(() => {}));
  const { onOpenTask } = show();
  await table();
  const opener = screen.getByRole("button", { name: "Загрузить замеры…" });
  opener.focus();
  fireEvent.click(opener);
  const files = screen.getByRole("dialog", { name: "Замеры КСВН партии · 831К. · КБ4" });
  expect(task).toHaveBeenCalledWith("t4");
  // Окно действия встаёт НА МЕСТО рабочего места (стандарт окон §3), а не поверх: рабочее место спрятано, не закрыто.
  expect(screen.queryByRole("dialog", { name: "ОТК · проект 831К." })).not.toBeInTheDocument();
  expect(screen.queryByRole("navigation", { name: "КБ проекта" })).not.toBeInTheDocument();
  fireEvent.click(within(files).getByRole("button", { name: "Закрыть" }));
  // Закрыли — рабочее место снова здесь, выбор КБ тот же, фокус на кнопке, которая открыла замеры.
  expect(screen.getByRole("navigation", { name: "КБ проекта" })).toBeInTheDocument();
  expect(document.activeElement).toBe(screen.getByRole("button", { name: "Загрузить замеры…" }));
  fireEvent.click(screen.getByRole("button", { name: "Карточка задания КБ4" }));
  expect(onOpenTask).toHaveBeenCalledWith("t4");
});

// Ревью #1351: спрятанное рабочее место инертно — Esc закрывает только окно действия, скан и клавиши идут в окно действия.
it("keeps the hidden workplace inert: Esc closes only the action window, typing does not reach the hidden scan field", async () => {
  vi.spyOn(productionApi, "vswrTask").mockReturnValue(new Promise(() => {}));
  const { close } = show();
  await table();
  fireEvent.click(screen.getByRole("button", { name: "Загрузить замеры…" }));
  const files = screen.getByRole("dialog", { name: "Замеры КСВН партии · 831К. · КБ4" });
  const scan = document.querySelector<HTMLInputElement>('input[name="qcwp-scan"]')!;
  expect(scan.closest("[hidden]")).not.toBeNull();
  expect(files.contains(document.activeElement)).toBe(true);
  fireEvent.keyDown(document.activeElement!, { key: "7" });
  expect(scan).toHaveValue("");
  fireEvent.keyDown(document.activeElement!, { key: "Escape" });
  expect(screen.queryByRole("dialog", { name: /Замеры КСВН партии/ })).not.toBeInTheDocument();
  expect(close).not.toHaveBeenCalled();
  expect(screen.getByRole("dialog", { name: "ОТК · проект 831К." })).toBeInTheDocument();
});

// Ревью #1351: после «Брак…» с переходом к следующему изделию кнопка «Брак…» размонтирована — фокус на строку следующего,
// не на <body> (оттуда случайный Esc закрыл бы всё рабочее место).
it("puts the focus on the next item's row after a decision moved on", async () => {
  show();
  await table();
  fireEvent.click(rowOf(3));
  fireEvent.click(screen.getByRole("button", { name: "брак" }));
  await waitFor(() => expect(rowOf(4)).toHaveAttribute("aria-selected", "true"));
  expect(document.activeElement).toBe(rowOf(4));
});

it("offers no batch files for a КБ without VSWR control or without the inspector's right", async () => {
  show({ project: project([kb({ vswr_mode: "none", vswr_norm: null })]) });
  await table();
  expect(screen.queryByRole("button", { name: "Загрузить замеры…" })).not.toBeInTheDocument();
});

// Повторный обход 10.12.2026 (716К.1, FAKRA): ЭТК велит мерить, но нормы нет — окно файлов было тупиком («Укажите полосу»,
// а поля нет). Кнопка неактивна, причина и ссылка на ЭТК под ней; окно не открывается — ни приёмки, ни паспорта оттуда.
it("does not open the batch files of a КБ whose ETK norm is not set or has no band, and links to the ETK", async () => {
  const task = vi.spyOn(productionApi, "vswrTask");
  vi.spyOn(qualityApi, "task").mockResolvedValue(card(items4, { norm: { status: "undefined", reason: "у 59K13o-1M4A4 нет КСВ в БД.КОАКС",
    vswr_max: null, band_mhz: [1, null], basis: null, source: null } }));
  show({ project: project([kb({ vswr_norm: null })]) });
  await table();
  const button = screen.getByRole("button", { name: "Загрузить замеры…" });
  expect(button).toBeDisabled();
  expect(button).toHaveAccessibleDescription("Норма КСВН в ЭТК не задана — замер по одному изделию · Открыть ЭТК КБ4 Замеры файлами партии не загружаются: норма КСВН в ЭТК не установлена (у 59K13o-1M4A4 нет КСВ в БД.КОАКС). Замер одного изделия — «Загрузить файл замера» в его карточке справа, решение за контролёром.");
  expect(screen.getByRole("link", { name: "Открыть ЭТК КБ4" })).toHaveAttribute("href", "?section=techcards&project=831%D0%9A.");
  fireEvent.click(button);
  expect(task).not.toHaveBeenCalled();
  expect(screen.queryByRole("dialog", { name: /Замеры КСВН партии/ })).not.toBeInTheDocument();
});

it("names the missing band of a set norm instead of asking for a field", async () => {
  vi.spyOn(qualityApi, "task").mockResolvedValue(card(items4, { norm: { status: "ok", reason: "", vswr_max: 1.35, band_mhz: null, basis: null, source: null } }));
  show();
  await table();
  expect(screen.getByRole("button", { name: "Загрузить замеры…" })).toBeDisabled();
  expect(screen.getByText(/в норме КСВН ЭТК нет полосы замера/)).toBeInTheDocument();
  expect(screen.queryByText(/Укажите полосу/)).not.toBeInTheDocument();
});

// Коробка после доработки у КБ по изделиям (повторное ревью T2): её видно в окне КБ, а «Принять партию» её штуки не считает.
it("shows the rework box of a КБ accepted by items and leaves its pieces out of «Принять партию»", async () => {
  const task = { id: "t4", number: "ПЗ-0412", project: "831К.", item: "831К..КБ4", name: "", quantity: 6 };
  const group = (key: string, code: string, available: string, rework_of?: string[]) => ({ key, column: "waiting", kind: "batch", task, control: "", handed_at: "2026-12-22T07:00:00+01:00",
    items: [], vswr: null, box: { id: key, code, number: key, available, rework_of } }) as unknown as QcBoard["groups"][number];
  const boxPane = vi.fn((entry: { key: string }) => <p>приёмка {entry.key}</p>);
  const groups = [group("box:r", "831К·КБ4·R", "2", ["Б-0047"]), group("box:plain", "831К·КБ4·Б", "1", [])];
  const props = { board: board({ groups }), boxPane, project: project([kb({ counts: counts({ items: 6, waiting: 5, accepted: 1 }) })]) };
  show(props);
  const boxes = await screen.findByRole("table", { name: "Коробки КБ4" });
  expect(within(boxes).getAllByRole("row")).toHaveLength(2);   // только коробка после доработки, не обычная
  expect(screen.getByRole("heading", { name: /Сдано после доработки — ждёт ОТК/ })).toBeInTheDocument();
  expect(within(boxes).getAllByRole("columnheader").map((node) => node.textContent)).toEqual(["Коробка", "Шт", "Сдано"]);
  expect(await table()).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Принять партию · ждут 3 шт" })).toBeInTheDocument();
  await waitFor(() => expect(screen.getByTestId("pane")).toHaveTextContent("изделие s3"));
  fireEvent.click(within(boxes).getByRole("row", { name: /831К·КБ4·R/ }));
  expect(screen.getByText("приёмка box:r")).toBeInTheDocument();
  expect(screen.queryByTestId("pane")).toBeNull();
});

it("offers no «Принять партию» when everything that waits lies in the rework box, and opens that box", async () => {
  vi.mocked(qualityApi.task).mockResolvedValue(card([row(1, "accepted"), row(2, "idle")]));
  const group = { key: "box:r", column: "waiting", kind: "batch", task: { id: "t4" }, control: "", handed_at: null, items: [], vswr: null,
    box: { id: "r", code: "R-1", number: "1", available: "1", rework_of: ["Б-0047"] } } as unknown as QcBoard["groups"][number];
  show({ board: board({ groups: [group] }), boxPane: (entry) => <p>приёмка {entry.key}</p>, project: project([kb({ counts: counts({ items: 6, waiting: 1, accepted: 5 }) })]) });
  expect(await screen.findByText("приёмка box:r")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Принять партию/ })).toBeNull();
});

// Изделия брака коробки (T2): где штука — словами сервера; сданную после доработки меряют из её строки, а решают коробкой.
it("says where the pieces of a box reject are in the server's words and opens the piece from its row, the box from its own", async () => {
  vi.mocked(qualityApi.task).mockResolvedValue(card([
    row(1, "accepted", { state_name: "Принято из доработки", inspector: "Соколова Е.", decided_at: "2026-12-22T07:00:00+01:00" }),
    row(2, "rework", { state_name: "На доработке — сдать коробкой", in_qc: false, can_measure: false }),
    row(3, "waiting", { state_name: "Ждёт ОТК в коробке 831К·КБ4·R", in_qc: false, can_measure: true, vswr: vswr(1.2), vswr_gap: "нужен новый замер после доработки" }),
    row(4, "waiting"),
  ]));
  const group = { key: "box:r", column: "waiting", kind: "batch", task: { id: "t4" }, control: "", handed_at: null, items: [], vswr: null,
    box: { id: "r", code: "831К·КБ4·R", number: "1", available: "1", rework_of: ["Б-0047"] } } as unknown as QcBoard["groups"][number];
  show({ board: board({ groups: [group] }), boxPane: (entry) => <p>приёмка {entry.key}</p>,
    project: project([kb({ escalated: true, vswr_mode: "sample", counts: counts({ items: 4, waiting: 2, rework: 1, accepted: 1 }) })]) });
  await table();
  const state = (n: number) => within(rowOf(n)).getAllByRole("cell")[1].querySelector(".qcb-tag")?.textContent;
  expect([state(1), state(2), state(3), state(4)]).toEqual(["принято из доработки", "на доработке — сдать коробкой", "ждёт ОТК в коробке 831К·КБ4·R", "ждёт ОТК"]);
  // Замер был до доработки: число не показано как действующее, причина — рядом.
  expect(within(rowOf(3)).getAllByRole("cell")[2]).toHaveTextContent("—");
  expect(within(rowOf(3)).getByText("нужен новый замер после доработки")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: /Сдано после доработки/ })).toHaveTextContent("контроль сплошной — замер каждой штуки");
  await waitFor(() => expect(screen.getByTestId("pane")).toHaveTextContent("изделие s4"));   // первое — то, что решают по изделию
  // Строка изделия открывает изделие (там «Измерить КСВН на ВАЦ»), коробка — своей строкой выше: как и по скану.
  fireEvent.click(rowOf(3));
  expect(screen.getByTestId("pane")).toHaveTextContent("изделие s3");
  fireEvent.click(screen.getByRole("row", { name: /831К·КБ4·R 1/ }));
  expect(screen.getByText("приёмка box:r")).toBeInTheDocument();
  fireEvent.click(rowOf(2));
  expect(screen.getByTestId("pane")).toHaveTextContent("изделие s2");
});

// Ревью #1556: на планшете нет наведения — строки не должны путаться, когда в окне два задания с одним КБ или нет «КБ» в коротком номере.
it("tells the rows of two tasks with the same КБ apart and names the КБ when the short number has none", async () => {
  vi.spyOn(qualityApi, "task").mockResolvedValue(card([row(1, "waiting", { short: "№ 1", factory_number: null }), row(2, "waiting")]));
  show({ project: project([kb(), kb({ task_id: "t9", task_number: "ПЗ-0999" })]) });
  const grid = await table();
  expect(within(grid).getAllByRole("row")[1]).toHaveTextContent("КБ4 · № 1 (ПЗ-0412)");
  expect(within(grid).getAllByRole("row")[2]).toHaveTextContent("КБ4.2 (ПЗ-0412)");
});

// Старый ответ API: ни `etk_unread`, ни `passport_reason`, ни `out_of_tolerance` — окно проекта не пишет «undefined».
it("renders an old answer without the newer fields and prints no «undefined»", async () => {
  show();
  await table();
  const dialog = screen.getByRole("dialog", { name: "ОТК · проект 831К." });
  expect(dialog.textContent).not.toMatch(/undefined|null|NaN/);
});

// Ревью 22.12: «Принять партию · N из M» — N из ответа сервера; 0 — кнопка неактивна, причина рядом.
it("shows «Принять партию · N из M» from the server's answer and disables it with the reason when nothing can be accepted", async () => {
  const acceptCard = (blocked: Array<string | null>, extra: Record<string, unknown> = {}) => ({ task: { id: "t4" }, control_text: "", not_handed: 0, columns: [], defects: [],
    items: blocked.map((reason, index) => ({ serial_id: `s${index}`, number: `${index}`, position: index, handed_at: null, values: {}, blocked: reason, suggest: null, missing: [] })), ...extra }) as never;
  vi.spyOn(qualityApi, "getBatchAccept").mockResolvedValue(acceptCard([null, "КСВН 2,1 > 1,5"]));
  show();
  expect(await screen.findByRole("button", { name: "Принять партию · 1 из 2" })).toBeEnabled();
});

it("disables «Принять партию» with the reason when the server blocks every waiting item", async () => {
  vi.spyOn(qualityApi, "getBatchAccept").mockResolvedValue({ task: { id: "t4" }, control_text: "", not_handed: 0, columns: [], defects: [],
    items: [{ serial_id: "s3", number: "3", position: 3, handed_at: null, values: {}, blocked: "КСВН вне нормы", suggest: null, missing: [] }] } as never);
  show();
  const button = await screen.findByRole("button", { name: "Принять партию · 0 из 1" });
  expect(button).toBeDisabled();
  expect(button).toHaveAccessibleDescription(/принимать нечего/);
});

it("colours the КСВН value of a passed item green in the list", async () => {
  show();
  const grid = await table();
  expect(within(within(grid).getByRole("row", { name: /КБ4\.1/ })).getByText("1,31").closest("td")).toHaveClass("tone-ok");
});

// Отгруженная КБ по изделиям: карточка задания об отгрузке не знает и называет изделия без решения «ждёт ОТК» и «не сдано» —
// окно проекта показывает их «без ОТК», как счётчики КБ, и проверку по ним не открывает само.
const shippedKb = kb({ done: true, counts: counts({ items: 6, accepted: 2, without_qc: 4 }) });
const shippedProject = (entry: QcProjectKb): QcProject => ({ ...project([entry]), counts: entry.counts });
const shippedRows = [
  row(1, "waiting", { review_version: 0 }),
  row(2, "accepted", { inspector: "Соколова Е.", decided_at: "2026-12-07T09:40:00+01:00" }),
  row(3, "idle", { review_version: 0, in_qc: false }),
  row(4, "accepted"),
];

it("shows the pieces of a shipped КБ that ОТК never decided on as «без ОТК», not as accepted or waiting", async () => {
  vi.spyOn(qualityApi, "task").mockResolvedValue(card(shippedRows));
  show({ project: shippedProject(shippedKb) });
  const grid = await table();
  expect(screen.getByText("Без ОТК", { selector: ".qcp-facts span" })).toHaveTextContent("Без ОТК 4");
  expect(screen.getByRole("button", { pressed: true })).toHaveTextContent("6 шт · годны 2 · без ОТК 4");
  const state = (n: number) => within(within(grid).getByRole("row", { name: new RegExp(`КБ4\\.${n}`) })).getAllByRole("cell")[1].textContent;
  expect([state(1), state(2), state(3), state(4)]).toEqual(["без ОТК", "годен", "без ОТК", "годен"]);
  // Сразу открыто принятое, а не «ждущее»: по отгруженному ОТК ничего не должен.
  await waitFor(() => expect(screen.getByTestId("pane")).toHaveTextContent("изделие s2"));
  // Карточке изделия сказано, что выбранное отгружено без решения; сама она об этом не знает.
  expect(screen.getByTestId("pane")).toHaveAttribute("data-shipped", "false");
  fireEvent.click(rowOf(1));
  expect(screen.getByTestId("pane")).toHaveAttribute("data-shipped", "true");
});

it("names the next piece to check itself in a shipped КБ, skipping the shipped ones", async () => {
  vi.spyOn(qualityApi, "task").mockResolvedValue(card([row(1, "open"), row(2, "accepted"), row(3, "waiting", { review_version: 0 }), row(4, "open"),
    row(5, "waiting", { review_version: 0 })]));
  show({ project: shippedProject(kb({ counts: counts({ items: 5, accepted: 1, waiting: 2, without_qc: 2 }) })) });
  await table();
  const pane = () => screen.getByTestId("pane");
  await waitFor(() => expect(pane()).toHaveTextContent("изделие s1"));
  expect(pane()).toHaveAttribute("data-next", "s4");   // не s3: оно отгружено без решения
  fireEvent.click(rowOf(4));
  expect(pane()).toHaveAttribute("data-next", "s1");   // дальше только отгруженное — с начала
});

it("has nowhere to go when everything else in the КБ is shipped, and leaves the server's answer for an unshipped КБ", async () => {
  vi.spyOn(qualityApi, "task").mockResolvedValue(card([row(1, "waiting", { review_version: 0 }), row(2, "accepted")]));
  show({ project: shippedProject(kb({ counts: counts({ items: 2, accepted: 1, without_qc: 1 }) })) });
  await table();
  await waitFor(() => expect(screen.getByTestId("pane")).toHaveAttribute("data-next", "none"));
  cleanup();
  show();
  await table();
  await waitFor(() => expect(screen.getByTestId("pane")).toHaveAttribute("data-next", "server"));
  expect(screen.getByTestId("pane")).toHaveAttribute("data-shipped", "false");
});

it("says why a shipped batch КБ with no inspections has no boxes", async () => {
  show({ project: shippedProject(kb({ batch: true, vswr_mode: "none", done: true, counts: counts({ items: 6, without_qc: 6 }) })) });
  expect(await screen.findByText("Отгружено без решения ОТК: 6 шт")).toBeInTheDocument();
  expect(screen.getByText("Коробок нет")).toBeInTheDocument();
  expect(screen.queryByText(/годны/)).not.toBeInTheDocument();
});

it("reads a board answer without without_qc as before", async () => {
  show();
  await table();
  expect(screen.queryByText(/без ОТК/i)).not.toBeInTheDocument();
  expect(within(rowOf(3)).getAllByRole("cell")[1]).toHaveTextContent("ждёт");
});

// Ревью #1653: штука после доработки лежит в коробке R и ждёт ОТК по-настоящему — она не «без ОТК» и «Годно →» её не обходит.
it("keeps a reworked piece in its box waiting in a shipped КБ: not «без ОТК», not skipped", async () => {
  vi.spyOn(qualityApi, "task").mockResolvedValue(card([row(1, "open"), row(2, "waiting", { review_version: 0, in_qc: false, state_name: "Ждёт ОТК в коробке 123-1" }),
    row(3, "waiting", { review_version: 0 })]));
  show({ project: shippedProject(kb({ counts: counts({ items: 3, waiting: 2, without_qc: 1 }) })) });
  const grid = await table();
  const state = (n: number) => within(within(grid).getByRole("row", { name: new RegExp(`КБ4\\.${n}`) })).getAllByRole("cell")[1].textContent;
  expect([state(2), state(3)]).toEqual(["ждёт ОТК в коробке 123-1", "без ОТК"]);
  await waitFor(() => expect(screen.getByTestId("pane")).toHaveTextContent("изделие s1"));
  expect(screen.getByTestId("pane")).toHaveAttribute("data-next", "s2");
  fireEvent.click(rowOf(2));
  expect(screen.getByTestId("pane")).toHaveAttribute("data-shipped", "false");
});

// Сервер партию об отгрузке не спрашивает и набор из запроса менять не даёт: у КБ с «без ОТК» кнопки «Принять партию» нет.
it("offers no «Принять партию» while the КБ has pieces «без ОТК», and says why", async () => {
  vi.spyOn(qualityApi, "task").mockResolvedValue(card([row(1, "open"), row(2, "waiting", { review_version: 0 })]));
  const list = vi.spyOn(qualityApi, "getBatchAccept");
  show({ project: shippedProject(kb({ counts: counts({ items: 2, waiting: 1, without_qc: 1 }) })) });
  await table();
  expect(screen.queryByRole("button", { name: /Принять партию/ })).not.toBeInTheDocument();
  expect(screen.getByText("партией не принять: есть отгруженные без решения")).toBeInTheDocument();
  expect(list).not.toHaveBeenCalled();
});

// Скан с доски открывает окно раньше, чем пришла карточка задания: до неё неизвестно, «без ОТК» ли изделие.
it("shows loading, not the check form, for a shipped КБ until the task card has arrived", async () => {
  let give: (value: QcTaskCard) => void = () => undefined;
  vi.spyOn(qualityApi, "task").mockReturnValue(new Promise((resolve) => { give = resolve; }));
  show({ project: shippedProject(shippedKb), highlight: "s1", highlightTask: "t4" });
  expect(screen.queryByTestId("pane")).not.toBeInTheDocument();
  expect(within(screen.getByRole("complementary", { name: "Выбранное" })).getByText("Загрузка…")).toBeInTheDocument();
  await act(async () => { give(card(shippedRows)); });
  expect(screen.getByTestId("pane")).toHaveAttribute("data-shipped", "true");
});

const sought = (id: string, name: string) => ({ id, name, missed: `Коробка ${name}: что с ней. В этом окне она не выбрана` });

it("selects the box scanned on the board: a waiting one or an inspected one; without the prop — the first waiting box", async () => {
  const second = { ...waitingBox, key: "box:b9", box: { ...waitingBox.box!, id: "b9", code: "К-119" } };
  const props = { project: project([kb({ batch: true, vswr_mode: "none" })]), board: board({ groups: [waitingBox, second], batch_history: boxHistory }),
    highlightTask: boxHistory[0].task_id, boxPane: (group: QcBoard["groups"][number]) => <form aria-label={`Коробка ${group.box?.code}`}>решение</form> };
  const { unmount } = render(<QcProjectWindow {...props} canQuality close={vi.fn()} onOpenTask={vi.fn()} onOpenBatch={vi.fn()} highlightBox={sought("b9", "К-119")} />);
  expect(await screen.findByRole("form", { name: "Коробка К-119" })).toBeInTheDocument();
  unmount();
  const past = render(<QcProjectWindow {...props} canQuality close={vi.fn()} onOpenTask={vi.fn()} onOpenBatch={vi.fn()} highlightBox={sought("gone", "К-109")} />);
  expect(await screen.findByRole("complementary", { name: "Выбранное" })).toHaveTextContent("Коробка К-109");
  past.unmount();
  render(<QcProjectWindow {...props} canQuality close={vi.fn()} onOpenTask={vi.fn()} onOpenBatch={vi.fn()} />);
  expect(await screen.findByRole("form", { name: "Коробка К-118" })).toBeInTheDocument();
});

it.each([
  ["a КБ accepted by items", { batch: false }, [] as QcBoard["groups"]],
  ["an old or used box of a batch КБ while another box waits", { batch: true, vswr_mode: "none" as const }, [waitingBox]],
  ["a shipped КБ", { batch: true, vswr_mode: "none" as const, counts: { ...kb().counts, waiting: 0, without_qc: 40 } }, []],
])("selects nothing instead of the scanned box it does not have: %s", async (_name, extra, groups) => {
  const boxPane = vi.fn(() => <form aria-label="Приёмка">решение</form>);
  const entry = kb(extra);
  const box = sought("gone", "К-900");
  show({ project: project([entry]), board: board({ groups, batch_history: boxHistory }), highlightTask: entry.task_id, highlightBox: box, boxPane });
  expect(await screen.findByRole("alert")).toHaveTextContent("Коробка К-900: что с ней. В этом окне она не выбрана");
  const table = await screen.findByRole("table", { name: extra.batch ? "Коробки КБ4" : "Изделия КБ4" });
  expect(boxPane).not.toHaveBeenCalled();
  expect(screen.queryByRole("form", { name: "Приёмка" })).not.toBeInTheDocument();
  expect(table.querySelector("tr.sel")).toBeNull();
  expect(screen.getByRole("complementary", { name: "Выбранное" }).querySelector("form, button")).toBeNull();
  // Контролёр выбрал сам — сообщение уходит.
  const [first] = within(table).getAllByRole("row").slice(1);
  fireEvent.click(first);
  expect(screen.queryByText(/В этом окне она не выбрана/)).not.toBeInTheDocument();
  expect(first).toHaveClass("sel");
});

// ── Обход 26.12.2026, полоса F15: кнопка обещает ровно то, что примет сервер. ──
const batchItem = (n: number, extra: Record<string, unknown> = {}) => ({ serial_id: `s${n}`, number: `${n}`, position: n, handed_at: null, values: {}, blocked: null, suggest: null, missing: [], vswr_gap: null, ...extra });
const batchCard = (items: unknown[], extra: Record<string, unknown> = {}) => ({ task: { id: "t4" }, control_text: "", not_handed: 0, columns: [], defects: [], items, ...extra }) as unknown as Parameters<typeof batchOffer>[0];
const GAP = { vswr_gap: "нет годного замера КСВН", missing: ["vswr"] };

it.each([
  ["only good ones", [batchItem(1), batchItem(2)], {}, { n: 2, m: 2, closed: false, why: "" }],
  ["unmeasured", [batchItem(1), batchItem(2, GAP), batchItem(3, GAP)], {}, { n: 1, m: 3, closed: false, why: "2 шт без годного замера КСВН — измерьте или отсейте" }],
  ["incomplete and bad", [batchItem(1), batchItem(2, { blocked: "последний замер КСВН неполный — нужен новый замер" }), batchItem(3, { blocked: "последний замер КСВН негоден" })], {},
    { n: 1, m: 3, closed: false, why: "2 шт принять нельзя — отсеяны, причина в окне" }],
  ["nobody measured", [batchItem(1, GAP), batchItem(2, GAP)], {}, { n: 0, m: 2, closed: false, why: "принимать нечего: 2 шт без годного замера КСВН — измерьте или отсейте" }],
  ["everything blocked", [batchItem(1, { blocked: "«Размеры» — не годно" })], {}, { n: 0, m: 1, closed: true, why: "принимать нечего: «Размеры» — не годно" }],
  ["an unread ETK", [batchItem(1), batchItem(2)], { etk_unread: "ЭТК не прочитана" }, { n: 0, m: 2, closed: false, why: "принять нельзя: ЭТК не прочитана" }],
  // 28.12.2026: сервер оставляет ждущих замера в партии — это не отказ; ждущее «подтверждения» отсеяно заранее не считается.
  ["waiting for a measurement", [batchItem(1), batchItem(2, { ...GAP, waits: "Ждёт замера" }), batchItem(3, { blocked: "замер ждёт подтверждения", waits: "Ждёт подтверждения замера" }), batchItem(4, { blocked: "последний замер КСВН негоден" })],
    { leaves_waiting: true }, { n: 1, m: 4, closed: false, why: "2 шт ждут замера — останутся в партии · 1 шт принять нельзя — отсеяны, причина в окне" }],
  ["everybody waiting", [batchItem(1, { ...GAP, waits: "Ждёт замера" })], { leaves_waiting: true }, { n: 0, m: 1, closed: false, why: "принимать нечего: 1 шт ждёт замера" }],
  ["an empty list", [], {}, { n: 0, m: 0, closed: true, why: "" }],
  ["an old answer without `vswr_gap`", [{ ...batchItem(1), vswr_gap: undefined }], {}, { n: 1, m: 1, closed: false, why: "" }],
])("counts what «Принять партию» will accept: %s", (_name, items, extra, expected) => {
  expect(batchOffer(batchCard(items, extra))).toEqual(expected);
});

it("promises only the measured items and says what is missing; the window stays open for sifting", async () => {
  vi.spyOn(qualityApi, "getBatchAccept").mockResolvedValue(batchCard([batchItem(1), batchItem(3, GAP), batchItem(4, GAP)]));
  show();
  const button = await screen.findByRole("button", { name: "Принять партию · 1 из 3" });
  expect(button).toBeEnabled();
  expect(button).toHaveAccessibleDescription("2 шт без годного замера КСВН — измерьте или отсейте");
});

it("drops the old number once the КБ has changed, until the new answer arrives, and says «решены» only when every item is", async () => {
  const accept = vi.spyOn(qualityApi, "getBatchAccept").mockResolvedValueOnce(batchCard([batchItem(3, { blocked: "последний замер КСВН негоден" }), batchItem(4, { blocked: "последний замер КСВН негоден" })]))
    .mockReturnValue(new Promise(() => {}));
  const props = { board: board(), canQuality: true, close: vi.fn(), onOpenTask: vi.fn(), onOpenBatch: vi.fn() };
  const at = (extra: Partial<QcCounts>) => project([kb({ counts: counts({ items: 6, ...extra }) })]);
  const { rerender } = render(<QcProjectWindow {...props} project={at({ waiting: 2, accepted: 4 })} />);
  expect(await screen.findByRole("button", { name: "Принять партию · 0 из 2" })).toBeDisabled();
  rerender(<QcProjectWindow {...props} project={at({ waiting: 1, accepted: 5 })} />);
  expect(await screen.findByRole("button", { name: "Принять партию · ждут 1 шт" })).toBeEnabled();
  expect(accept).toHaveBeenCalledTimes(2);
  rerender(<QcProjectWindow {...props} project={at({ accepted: 5, rejected: 1 })} />);
  expect(screen.queryByText(/принимать нечего/)).not.toBeInTheDocument();
  expect(screen.getByText("ждущих ОТК изделий нет")).toBeInTheDocument();
  rerender(<QcProjectWindow {...props} project={at({ accepted: 5, scrapped: 1 })} />);
  expect(screen.getByText("все изделия решены")).toBeInTheDocument();
  // Не сданные — не решены, об отгруженных без ОТК не говорим ничего.
  rerender(<QcProjectWindow {...props} project={at({ accepted: 5, idle: 1 })} />);
  expect(screen.queryByText(/решены|ждущих ОТК изделий нет/)).not.toBeInTheDocument();
  rerender(<QcProjectWindow {...props} project={at({ accepted: 5, without_qc: 1 })} />);
  expect(screen.queryByText(/решены|ждущих ОТК изделий нет/)).not.toBeInTheDocument();
});

it("says «В ОТК ещё не сдано» once", () => {
  show({ project: project([kb({ handed_at: null, counts: counts({ items: 12, idle: 12 }) })]) });
  expect(screen.getAllByText("В ОТК ещё не сдано")).toHaveLength(1);
});

it("finds an item scanned in the Russian layout, then the text as typed", async () => {
  const scan = vi.spyOn(qualityApi, "scan").mockImplementation((query) => Promise.resolve({ items: query === "FRX.831K.KB4.5" || query === "ПЗ-0412-0004"
    ? [{ serial_id: query.startsWith("F") ? "s5" : "s4", serial_number: "", factory_number: "", task_id: "t4", task_number: "", project: "831К.", item: "", short: "", status: "" }] : [] }));
  show();
  await table();
  const field = screen.getByRole("searchbox", { name: "Скан или номер в проекте" });
  fireEvent.change(field, { target: { value: "АКЧю831ЛюЛИ4ю5" } });
  fireEvent.submit(field);
  await waitFor(() => expect(screen.getByTestId("pane")).toHaveTextContent("изделие s5"));
  expect(scan).toHaveBeenCalledTimes(1);
  fireEvent.change(field, { target: { value: "ПЗ-0412-0004" } });
  fireEvent.submit(field);
  await waitFor(() => expect(screen.getByTestId("pane")).toHaveTextContent("изделие s4"));
});

it("names the shop defect of the project and of its КБ, and nothing on an old answer without it", async () => {
  const { unmount } = render(<QcProjectWindow project={{ ...project([kb({ shop: 1 })]), shop: 1 }} board={board()} canQuality close={vi.fn()} onOpenTask={vi.fn()} onOpenBatch={vi.fn()} />);
  await table();
  expect(screen.getByTitle(/Брак цеха, ждущий решения/)).toHaveTextContent("Брак цеха 1");
  expect(screen.getByRole("navigation", { name: "КБ проекта" })).toHaveTextContent(/брак.цеха.1/);
  unmount();
  show();
  await table();
  expect(screen.queryByText(/Брак цеха/)).not.toBeInTheDocument();
});

const REJECT_AT = "2026-12-06T10:00:00+01:00";
const pastReject = { task_id: "t4", box: "К-109", quantity: 1, accepted: 0, rejected: 1, inspector: "Соколова Е.", inspected_at: REJECT_AT };
const waitingReject = { key: "inspection:i1", column: "rejected", kind: "box_reject", task: { id: "t4" }, control: "", handed_at: REJECT_AT, items: [], vswr: null,
  rejection: { id: "i1", defect_number: "Б-000001-9", rejected: 1, character: "4.1.1 Длина провода вне допуска", description: "ветвь X2", box: "К-109" } } as unknown as QcBoard["groups"][number];

it("names the defect and its number for a rejected box: from the board while it waits, from the list of rejects after the decision", async () => {
  const rejections = vi.spyOn(qualityApi, "rejections").mockResolvedValue({ rejections: [
    { id: "i1", box_id: "b", box_number: "1-1", box_code: "К-109", item: "", inspected_at: REJECT_AT, rejected: 1, defect_number: "Б-000001-9", defect_character: "4.1.1 Длина", defect_description: "ветвь X2", status: "", decision: null },
    { id: "i0", box_id: "b0", box_number: "1-1", box_code: "К-109", item: "", inspected_at: "2026-12-01T10:00:00+01:00", rejected: 1, defect_number: "Б-000001-1", defect_character: "другое", defect_description: "", status: "", decision: null }] });
  const batchKb = project([kb({ batch: true, vswr_mode: "none" })]);
  const { unmount } = render(<QcProjectWindow project={batchKb} board={board({ groups: [waitingReject], batch_history: [pastReject] })} canQuality close={vi.fn()} onOpenTask={vi.fn()} onOpenBatch={vi.fn()} />);
  const pane = () => screen.getByRole("complementary", { name: "Выбранное" });
  await waitFor(() => expect(pane()).toHaveTextContent("ЗамечаниеБ-000001-9 · 4.1.1 Длина провода вне допуска — ветвь X2"));
  expect(pane()).toHaveTextContent("Проверена06.12 10:00");   // ничего не принято — и «Принята» не пишем
  expect(rejections).not.toHaveBeenCalled();
  unmount();
  show({ project: batchKb, board: board({ batch_history: [pastReject] }) });
  await waitFor(() => expect(pane()).toHaveTextContent("ЗамечаниеБ-000001-9 · 4.1.1 Длина — ветвь X2"));
  expect(pane()).not.toHaveTextContent("Б-000001-1");
  expect(boxRejects(pastReject, [], [])).toEqual([]);
});

it("ignores a late scan answer once the inspector has picked another item", async () => {
  let give: (value: { items: never[] }) => void = () => undefined;
  vi.spyOn(qualityApi, "scan").mockReturnValue(new Promise((resolve) => { give = resolve; }));
  show();
  await table();
  const field = screen.getByRole("searchbox", { name: "Скан или номер в проекте" });
  fireEvent.change(field, { target: { value: "FRX.831К.КБ4.5" } });
  fireEvent.submit(field);
  fireEvent.click(rowOf(1));
  await act(async () => { give({ items: [{ serial_id: "s5", task_id: "t4" }] as never[] }); });
  expect(screen.getByTestId("pane")).toHaveTextContent("изделие s1");
});

/** Скан в окне, ответ которого придёт, когда его позовут; дальше сервер находит изделие по номеру. */
function slowScan() {
  let give: (value: { items: never[] }) => void = () => undefined;
  const scan = vi.spyOn(qualityApi, "scan").mockReturnValueOnce(new Promise((resolve) => { give = resolve; }))
    .mockImplementation((query) => Promise.resolve({ items: (query === "FRX.831К.КБ4.4" ? [{ serial_id: "s4", task_id: "t4" }] : []) as never[] }));
  return { scan, late: () => act(async () => { give({ items: [{ serial_id: "s5", task_id: "t4" }] as never[] }); }) };
}
const scanInput = () => screen.getByRole("searchbox", { name: "Скан или номер в проекте" });
const type = (value: string) => { fireEvent.change(scanInput(), { target: { value } }); };

it("empties the scan field after a late answer, so the next scan is searched clean", async () => {
  const { scan, late } = slowScan();
  show();
  await table();
  type("FRX.831К.КБ4.5");
  fireEvent.submit(scanInput());
  fireEvent.click(rowOf(1));
  await late();
  expect(scanInput()).toHaveValue("");
  type(`${(scanInput() as HTMLInputElement).value}FRX.831К.КБ4.4`);   // сканер дописывает к тому, что в поле
  fireEvent.submit(scanInput());
  await waitFor(() => expect(screen.getByTestId("pane")).toHaveTextContent("изделие s4"));
  expect(scan).toHaveBeenLastCalledWith("FRX.831К.КБ4.4");
});

it("keeps what was scanned into the field while the late answer was on its way, and clears it after a late failure too", async () => {
  const { late } = slowScan();
  show();
  await table();
  type("FRX.831К.КБ4.5");
  fireEvent.submit(scanInput());
  fireEvent.click(rowOf(1));
  type("FRX.831К.КБ4.5FRX.831К.КБ4.4");
  await late();
  expect(scanInput()).toHaveValue("FRX.831К.КБ4.4");
  let fail: (reason: Error) => void = () => undefined;
  vi.spyOn(qualityApi, "scan").mockReturnValueOnce(new Promise((_, reject) => { fail = reject; }));
  fireEvent.submit(scanInput());
  fireEvent.click(rowOf(2));
  await act(async () => { fail(new Error("Нет связи с ERP")); });
  expect(scanInput()).toHaveValue("");
  expect(screen.queryByText("Нет связи с ERP")).not.toBeInTheDocument();
});

it("does not let a late scan answer of the window override an item or a box scanned on the board after it", async () => {
  const base = { project: project([kb()]), canQuality: true, close: vi.fn(), onOpenTask: vi.fn(), onOpenBatch: vi.fn() };
  const first = slowScan();
  const { rerender, unmount } = render(<QcProjectWindow {...base} board={board()} />);
  await table();
  type("FRX.831К.КБ4.5");
  fireEvent.submit(scanInput());
  rerender(<QcProjectWindow {...base} board={board()} highlight="s1" highlightTask="t4" />);
  await first.late();
  expect(screen.getByTestId("pane")).toHaveTextContent("изделие s1");
  unmount();
  const second = slowScan();
  const box = { id: "gone", name: "К-900", missed: "Коробка К-900: что с ней. В этом окне она не выбрана" };
  const again = render(<QcProjectWindow {...base} board={board()} />);
  await table();
  type("FRX.831К.КБ4.5");
  fireEvent.submit(scanInput());
  again.rerender(<QcProjectWindow {...base} board={board()} highlightTask="t4" highlightBox={box} />);
  await second.late();
  expect(screen.getByRole("alert")).toHaveTextContent("Коробка К-900");
  expect(screen.queryByTestId("pane")).not.toBeInTheDocument();
  // Скан в окне после скана коробки — свежее него: перечитанная доска его не отменяет.
  const third = slowScan();
  type("FRX.831К.КБ4.5");
  fireEvent.submit(scanInput());
  again.rerender(<QcProjectWindow {...base} board={board()} highlightTask="t4" highlightBox={box} />);
  await third.late();
  expect(screen.getByTestId("pane")).toHaveTextContent("изделие s5");
});

// Ревью #1750, п. 1: «Проект» из окна изделия ведёт к ЭТОМУ изделию и тогда, когда прошлый переход был к нему же.
it("selects the named item again on every new visit, though the inspector has picked another one since", async () => {
  const props = { project: project([kb()]), board: board(), canQuality: true, close: vi.fn(), onOpenTask: vi.fn(), onOpenBatch: vi.fn(), highlight: "s1", highlightTask: "t4" };
  const { rerender } = render(<QcProjectWindow {...props} highlightRun={1} />);
  await table();
  fireEvent.click(rowOf(2));
  expect(screen.getByTestId("pane")).toHaveTextContent("изделие s2");
  rerender(<QcProjectWindow {...props} highlightRun={1} />);   // перечитанная доска выбор не трогает
  expect(screen.getByTestId("pane")).toHaveTextContent("изделие s2");
  rerender(<QcProjectWindow {...props} highlightRun={2} />);
  expect(screen.getByTestId("pane")).toHaveTextContent("изделие s1");
});

it("counts who waits for a measurement in the КБ and in the project, and says it at the item", async () => {
  vi.spyOn(qualityApi, "task").mockResolvedValue(card([{ ...items4[0], state: "waiting", state_name: "Ждёт замера", waits: "Ждёт замера" }]));
  show({ project: { ...project([kb({ to_measure: 1 })]), to_measure: 1 } });
  expect(await screen.findByText("ждёт замера")).toHaveClass("qcb-tag");
  expect(within(screen.getByRole("navigation", { name: "КБ проекта" })).getByRole("button")).toHaveTextContent("ждут 2, из них замера 1");
  expect(screen.getByText(/^Ждут ОТК/)).toHaveTextContent("Ждут ОТК 2, из них замера 1");
});

it("says nothing about measurements when the server does not count them", async () => {
  show();
  await screen.findByRole("table", { name: "Изделия КБ4" });
  expect(screen.queryByText(/из них замера/)).not.toBeInTheDocument();
});
