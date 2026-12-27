import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError, productionApi, type VswrTaskOverview } from "./api";
import { VnaBench } from "./VnaBench";
import { PORT_CHOICE } from "./vnaItemStand.fixture";
import { vnaBenchApi, type VnaBenchItem, type VnaBenchPlan, type VnaBenchSession, type VnaBenchState, type VnaBenchTarget } from "./vnaBenchApi";

/* VNA-T1: окно открывается как стенд. Данные выдуманные: номера, зав. №, ГРН — не настоящие. */

/* Очередь стенда — свой блок со своим тестом (VnaQueue.test.tsx): здесь она пуста. */
vi.mock("./vnaQueueApi", () => ({ loadVnaQueue: async () => ({ generated_at: "", waiting_total: 0, tasks: [], instruments: [] }) }));
const lamp = (text: string) => waitFor(() => expect(document.querySelector(".vb-lamp")).toHaveTextContent(text));
const console_ = () => document.querySelector(".vb-read") as HTMLElement;

afterEach(() => vi.restoreAllMocks());
beforeEach(() => {
  vi.spyOn(vnaBenchApi, "targets").mockResolvedValue({ targets: [] });
  vi.spyOn(vnaBenchApi, "preview").mockImplementation(() => vnaBenchApi.state());
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ rows: [{ id: "r1", measured_at: "2026-12-21T14:12:00+01:00", factory_number: "FRX.1.КБ2.2", serial_number: "x",
    product: "КБ2", item: "i", project: "p", task_number: "ПЗ-1", position: 2, attempt: 1, verdict: "pass", max_vswr: 1.19, max_vswr_mhz: 4820,
    norm_vswr_max: 1.35, operator: "О" }], truncated: false });
});

const part = (number: string) => ({ number, name: `Переход ${number}`, text: "3,5 мм вилка – 3,5 мм розетка", article: "ADP1A-35M-35F",
  serial_number: `S${number.slice(-3)}`, grn: `FRX.26.000${number.slice(-3)}` });
const stand = { source: "card" as const, ports: [
  { port: 1, cables: [part("СИ.100")], permanent: [part("СИ.106")] }, { port: 2, cables: [part("СИ.101")], permanent: [part("СИ.107")] }] };
const session = (extra: Partial<VnaBenchSession> = {}) => ({
  id: "s1", version: 3, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-21T10:00:00+01:00", operator: "Контролёр",
  steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null, finished_at: "2026-12-21T10:10:00+01:00" }], command: null, items: [], checks: [],
  cables: [{ port: 1, cable: part("СИ.100"), adapter: part("СИ.106") }, { port: 2, cable: part("СИ.101"), adapter: part("СИ.107") }], ...extra }) as unknown as VnaBenchSession;
const state = (extra: Partial<VnaBenchState> = {}) => ({
  device: { pc_name: "ОТК-1", agent_online: true, vna_online: true, agent_version: "2.10.0", instrument_number: "СИ.900", instrument_id: "v", model: "Planar S50180",
    serial: "1", s2vna_ready: true, warmup_min: 95, temperatures: null, acm: null, refusal: null, read_at: null },
  calibration: { valid: true, calibrated_at: "2026-12-21T10:10:00+01:00", valid_until: "2026-12-21T23:00:00+01:00", reason: null, temperatures: null },
  due: [], session: session(), stand, ...extra }) as unknown as VnaBenchState;

const kb: VnaBenchTarget = { kind: "assembly", task_id: "t1", task_number: "ПЗ-0001", position: 3, serial: "FRX.990К.КБ2.3", name: "Кабель КБ2", item: "990К.КБ2", operation_id: "op" };
const plan = { screen_name: "КБ", band_mhz: [1, 6000], points: 1601, ifbw_hz: 1000, power_dbm: 0, traces: [], norm_vswr: 1.35, norm_source: "ЭТК", uncertainty: 0.01,
  connection_hint: "Порт 1 — сторона А", refusal: null, adapters: [{ end: "A", instrument_id: "a1", number: "СИ.008", name: "n", text: "3,5 мм розетка – розетка",
    characterized: true, article: "ADP1A-35F-35F", serial_number: "A8", grn: "FRX.26.000008" }] } as unknown as VnaBenchPlan;

it("opens as the stand without a session: cables from the card, «Открыть сеанс», previous measures, one lamp; nothing looks calibrated", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null }));
  render(<VnaBench canEdit />);
  const chain = await screen.findByRole("group", { name: "Цепочка подключения" });
  for (const text of ["СИ.100", "S106", "FRX.26.000106", "АКМ"]) expect(chain).toHaveTextContent(text);
  expect(chain).not.toHaveTextContent("внутри калибровки");
  expect(chain.querySelectorAll(".plane:not([data-soft])")).toHaveLength(0);
  expect(screen.getByRole("button", { name: "Открыть сеанс" })).toBeInTheDocument();
  expect(document.querySelectorAll(".vb-lamp")).toHaveLength(1);
  await lamp("Сеанс не открыт");
  expect(await screen.findByText("FRX.1.КБ2.2")).toBeInTheDocument();   // «Предыдущие замеры»
  expect(screen.queryByRole("button", { name: "снят" })).not.toBeInTheDocument();   // the server before T2 offers no choice
});

const option = (ok: boolean, reason: string | null = null) => ({ ok, reason });
const offered = (port: number, extra: object = {}) => ({ ...stand.ports[port - 1], port_adapter: { instrument_id: `p${port}`, number: `СИ.10${port + 5}`, with: option(true), without: option(true), now: null, ...extra } });

it("before the session the adapter of each port is on the cable or taken off; the choice goes with «Открыть сеанс», the default sends nothing", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null, calibration: { valid: false } as never, stand: { ...stand, ports: [offered(1), offered(2)] } as never }));
  const start = vi.spyOn(vnaBenchApi, "startSession").mockResolvedValue(state());
  const { unmount } = render(<VnaBench canEdit />);
  const one = await screen.findByRole("group", { name: "Калибровка порта 1: переход СИ.106" }), two = screen.getByRole("group", { name: "Калибровка порта 2: переход СИ.107" });
  expect(within(one).getByRole("button", { name: "на кабеле" })).toHaveAttribute("aria-pressed", "true");
  fireEvent.click(within(one).getByRole("button", { name: "снят" }));
  expect(within(one).getByRole("button", { name: "снят" })).toHaveAttribute("aria-pressed", "true");
  expect(within(two).getByRole("button", { name: "на кабеле" })).toHaveAttribute("aria-pressed", "true");
  expect(document.querySelectorAll(".drawing .taken-off")).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс" }));
  await waitFor(() => expect(start).toHaveBeenCalledExactlyOnceWith({ without_port_adapter: [1] }));
  unmount(); start.mockClear();
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Открыть сеанс" }));
  await waitFor(() => expect(start).toHaveBeenCalledExactlyOnceWith({}));
});

it("an option the server does not allow is off with its reason; in an open session both are off", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null, calibration: { valid: false } as never,
    stand: { ...stand, ports: [offered(1), offered(2, { with: option(false, "СИ.107 не используется") })] } as never }));
  const { unmount } = render(<VnaBench canEdit />);
  const two = await screen.findByRole("group", { name: "Калибровка порта 2: переход СИ.107" });
  expect(within(two).getByRole("button", { name: "на кабеле" })).toBeDisabled();
  expect(within(two).getByRole("button", { name: "снят" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByText("Порт 2: СИ.107 не используется")).toBeInTheDocument();
  unmount();
  read.mockResolvedValue(state({ calibration: { valid: false } as never, stand: { ...stand, ports: [offered(1, { now: "with" }), offered(2, { now: "with" })] } as never }));
  render(<VnaBench canEdit />);
  const one = await screen.findByRole("group", { name: "Калибровка порта 1: переход СИ.106" });
  expect(within(one).getAllByRole("button").every((button) => (button as HTMLButtonElement).disabled)).toBe(true);
  expect(within(one).getByRole("button", { name: "на кабеле" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByText("Выбрано при открытии сеанса. Другой выбор — новый сеанс и новая калибровка")).toBeInTheDocument();
});

it("with a session and nothing chosen there is no «Измерить»: the console asks for a scan, the ways to choose are under the scheme", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  render(<VnaBench canEdit />);
  expect(await screen.findByLabelText("Скан этикетки или номер")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Измерить" })).not.toBeInTheDocument();
  await lamp("Стенд готов");
  expect(console_()).toHaveTextContent("Отсканируйте изделие или СИ либо выберите его под схемой.");
  expect(within(screen.getByRole("region", { name: "Что меряем" })).getByRole("button", { name: "Из ОТК" })).toBeInTheDocument();
  expect(screen.getByRole("region", { name: "Предыдущие замеры" })).toBeInTheDocument();
  expect(document.querySelectorAll(".inside")).toHaveLength(2);
});

it("an item chosen: its title is the middle of the stand, the adapters of the plan are drawn, «Измерить» appears", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [kb] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit />);
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "FRX.990К.КБ2.3" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  const chain = await screen.findByRole("group", { name: "Цепочка подключения" });
  await waitFor(() => expect(chain).toHaveTextContent("СИ.008"));
  expect(within(chain).getByRole("heading", { name: "FRX.990К.КБ2.3 · Кабель КБ2" })).toBeInTheDocument();
  expect(chain).toHaveTextContent("ADP1A-35F-35F");
  expect(await screen.findByRole("button", { name: "Измерить" })).toBeInTheDocument();
  await lamp("Готов к замеру");
  expect(console_()).toHaveTextContent("АСИ.0081БСИ.1072");   // side, what to screw it on, port
});

it("an older answer without `stand` and `cables` still opens the window", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ cables: undefined }), stand: undefined }));
  render(<VnaBench canEdit />);
  await lamp("Стенд готов");
  expect(await screen.findByRole("group", { name: "Цепочка подключения" })).toHaveTextContent("порт1");
});

/* ---- VNA-T1b: бюджет высоты, итог под схемой, следующее действие, отказ на звене, вкладки на месте ---- */

const pick = async (number: string) => {
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: number } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
};

it("the console never moves: lamp, readout and key come first in every state, the scheme beside them", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [kb] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit />);
  await pick("FRX.990К.КБ2.3");
  const action = await screen.findByRole("region", { name: "Действие" });
  expect(await within(action).findByRole("button", { name: "Измерить" })).toBeEnabled();
  expect(Array.from(action.children).map((node) => node.className)).toEqual(["vb-lamp", "vb-read", "vb-keys"]);
  expect(action.compareDocumentPosition(screen.getByRole("region", { name: "Стенд" })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

const overview = (measured: number[]): VswrTaskOverview => ({
  task: { id: "t1", number: "ПЗ-0001", name: "Кабель КБ2", quantity: 3, project: "990К", item: "КБ2" },
  etk: { item_index: "990К.КБ2", revision: 1, current_revision: 1 },
  norm: { status: "ok", reason: "", vswr_max: 1.35, band_mhz: [1, 6000], length_m: 0.3, cable: "RG316", ends: [], loss: null },
  control: { mode: "all", every: null }, required: { total: 3, measured: measured.length },
  serials: [1, 2, 3, 4].map((position) => ({ position, serial_id: `s${position}`, serial_number: `ПЗ-0001-000${position}`, factory_number: `FRX.990К.КБ2.${position}`,
    status: "В работе", attempts: measured.includes(position) ? 1 : 0, in_sample: true,
    latest: measured.includes(position) ? { id: `m${position}`, verdict: "pass", max_vswr: 1.2 } as never : null })),
}) as unknown as VswrTaskOverview;
const finished = (code: "pass" | "fail", extra: Partial<VnaBenchItem> = {}): VnaBenchItem => ({
  id: "i1", version: 4, target: kb, plan, connections_total: 1, connections: [{ no: 1, status: code === "pass" ? "passed" : "failed", max_vswr: 1.2, max_mhz: 4870, measured_at: null }],
  trace: [{ mhz: 1, vswr: 1.05 }, { mhz: 4870, vswr: code === "pass" ? 1.21 : 1.62 }, { mhz: 6000, vswr: 1.1 }],
  verdict: { code, worst_vswr: code === "pass" ? 1.21 : 1.62, worst_mhz: 4870, norm_vswr: 1.35, uncertainty: 0.02, reason: null, final: true },
  refusal: null, recorded_at: "2026-12-21T12:34:00+01:00", recorded_to: "изделие FRX.990К.КБ2.3", ...extra });

it("after a pass: the verdict takes the action slot under the chain; «Измерить следующее» is primary, «Перемерить» secondary, «Записано» says when", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [finished("pass")] }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview([1, 2, 3]));
  render(<VnaBench canEdit />);
  const result = await screen.findByRole("region", { name: "Замер" });
  expect(screen.queryByRole("region", { name: "Действие" })).not.toBeInTheDocument();
  await lamp("Годен");
  expect(result.querySelector(".vna-outcome-numbers")).toHaveTextContent("КСВН1,210на частоте4 870 МГцпогрешность0,02");
  expect(within(result).getByText(/^✓ Записано: изделие FRX\.990К\.КБ2\.3, 21\.12 \d\d:34$/)).toBeInTheDocument();
  const next = await within(result).findByRole("button", { name: "Измерить следующее: FRX.990К.КБ2.4" });
  const again = await within(result).findByRole("button", { name: "Перемерить" });
  expect(next).toHaveClass("primary");
  expect(again).toHaveClass("secondary");
  expect(next.compareDocumentPosition(again) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  // the item selector and the counter refresh from the task
  const batch = await screen.findByRole("region", { name: "Изделия КБ2" });
  expect(document.querySelector(".vb-item")).toHaveTextContent("Измерено3 из 4");
  expect(within(batch).getByRole("button", { name: /КБ2\.4/ })).toHaveTextContent("следующее");
});

it("after a pass with nothing left in the task: «Готово — выбрать другое»", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [finished("pass")] }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  const rows = overview([1, 2, 3]);
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue({ ...rows, serials: rows.serials.slice(0, 3).map((row, index) => index === 2 ? row : row),
    task: { ...rows.task, quantity: 3 } } as VswrTaskOverview);
  render(<VnaBench canEdit />);
  const result = await screen.findByRole("region", { name: "Замер" });
  expect(await within(result).findByRole("button", { name: /^(Готово — выбрать другое|К карточке ОТК)$/ })).toHaveClass("primary");
});

it("after a fail «Перемерить» is primary and first; a КБ result says «Записано …» from the server, never «Не записано»", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [finished("fail")] }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview([1, 2]));
  render(<VnaBench canEdit />);
  const result = await screen.findByRole("region", { name: "Замер" });
  await lamp("Не годен");
  const again = await within(result).findByRole("button", { name: "Перемерить" });
  expect(again).toHaveClass("primary");
  const next = await within(result).findByRole("button", { name: "Измерить следующее: FRX.990К.КБ2.4" });
  expect(next).toHaveClass("secondary");
  expect(again.compareDocumentPosition(next) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(within(result).getByText(/^✓ Записано: изделие FRX\.990К\.КБ2\.3/)).toBeInTheDocument();
  expect(within(result).queryByText(/Не записано/)).not.toBeInTheDocument();
});

it("after a fail with nobody else waiting: «К карточке ОТК» stands next to «Перемерить», though the failed piece itself still waits", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [finished("fail")] }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  const rows = overview([1, 2, 3, 4]);
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue({ ...rows, serials: rows.serials.map((row) => ({ ...row, to_measure: row.position === 3,
    ...(row.position === 3 ? { latest: { ...row.latest!, verdict: "fail" } } : {}) })) } as VswrTaskOverview);
  render(<VnaBench canEdit />);
  const result = await screen.findByRole("region", { name: "Замер" });
  expect(await within(result).findByRole("button", { name: "К карточке ОТК" })).toHaveClass("secondary");
  expect(within(result).getByRole("button", { name: "Перемерить" })).toHaveClass("primary");
});

it("«Измерить следующее» only selects the next item: its plan is requested, no measure command is sent", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [finished("pass")] }) }));
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  const measure = vi.spyOn(vnaBenchApi, "measure");
  const connection = vi.spyOn(vnaBenchApi, "nextConnection");
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview([1, 2, 3]));
  render(<VnaBench canEdit />);
  const result = await screen.findByRole("region", { name: "Замер" });
  fireEvent.click(await within(result).findByRole("button", { name: "Измерить следующее: FRX.990К.КБ2.4" }));
  await waitFor(() => expect(planned).toHaveBeenLastCalledWith("s1", expect.objectContaining({ kind: "assembly", task_id: "t1", position: 4 })));
  expect(measure).not.toHaveBeenCalled();
  expect(connection).not.toHaveBeenCalled();
  expect(await screen.findByRole("button", { name: "Измерить" })).toBeEnabled();   // the operator connects the next item, then measures
});

const own: VnaBenchTarget = { kind: "adhoc", connector_a: "SMA-C316P", connector_b: "SMA-C316P", cable: "RG316", length_mm: 500, name: "Сборка RG316, 500 мм", factory_number: "С-17" };

it("an own assembly result never claims «Не записано»: it says it is in the VNA journal; «Следующая сборка» opens clean fields with the cursor", async () => {
  const result = finished("fail", { target: own, recorded_at: null, recorded_to: null,
    connections: [{ no: 1, status: "failed", max_vswr: 1.62, max_mhz: 4870, measured_at: "2026-12-21T12:34:00+01:00" }] });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [result] }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(vnaBenchApi, "adhocChoices").mockResolvedValue({ connectors: [], cables: [], cable_types: [] });
  const measure = vi.spyOn(vnaBenchApi, "measure");
  render(<VnaBench canEdit />);
  const shown = await screen.findByRole("region", { name: "Замер" });
  expect(within(shown).getByText(/^✓ Сохранено в журнале замеров ВАЦ, 21\.12 \d\d:34$/)).toBeInTheDocument();
  expect(within(shown).queryByText(/Не записано/)).not.toBeInTheDocument();
  fireEvent.click(within(shown).getByRole("button", { name: "Следующая сборка — выберите" }));
  // the previous assembly is no longer the target: its result is gone, the fields are open and empty, the cursor in the first one
  await lamp("Стенд готов");
  const type = await screen.findByRole("button", { name: /^Тип кабеля/ });
  await waitFor(() => expect(type).toHaveFocus());
  expect(screen.getByLabelText("Длина, мм")).toHaveValue("");
  expect(screen.getByLabelText("Заводской №")).toHaveValue("");
  expect(screen.queryByRole("button", { name: "Перемерить" })).not.toBeInTheDocument();
  expect(measure).not.toHaveBeenCalled();
});

it("«Прервать» stays in the action row while a measurement runs, even after the operator scanned the next item", async () => {
  const running = { ...finished("pass"), verdict: null, recorded_at: null, recorded_to: null,
    connections: [{ no: 1, status: "running" as const, max_vswr: null, max_mhz: null, measured_at: null }] };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ items: [running],
    command: { label: "замер изделия", state: "running", since: "2026-12-21T12:33:00+01:00" } }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview([1, 2]));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [{ ...kb, position: 4, serial: "FRX.990К.КБ2.4" }] });
  render(<VnaBench canEdit />);
  expect(await screen.findByRole("button", { name: "Прервать" })).toBeEnabled();
  await pick("FRX.990К.КБ2.4");
  await waitFor(() => expect(within(screen.getByRole("group", { name: "Цепочка подключения" })).getByRole("heading", { name: /FRX\.990К\.КБ2\.4/ })).toBeInTheDocument());
  const action = screen.getByRole("region", { name: "Действие" });
  expect(within(action).getByRole("button", { name: "Прервать" })).toBeEnabled();
  await lamp("Идёт замер");
  expect(action).toHaveTextContent("FRX.990К.КБ2.3. Не трогайте изделие и кабели до конца развёртки.");
  expect(within(action).queryByRole("button", { name: "Измерить" })).not.toBeInTheDocument();
  const abort = vi.spyOn(vnaBenchApi, "abort").mockResolvedValue(state());
  fireEvent.click(within(action).getByRole("button", { name: "Прервать" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Прервать сеанс?" })).getByRole("button", { name: "Прервать сеанс" }));
  await waitFor(() => expect(abort).toHaveBeenCalledWith("s1", 3, false));
});

it("a refusal naming a link: red on that link, the cause once on the console, the key is off", async () => {
  const si: VnaBenchTarget = { kind: "instrument", instrument_id: "si-035", number: "СИ.035", name: "Переход", serial_number: "N1", left: [{ instrument_id: "f27", reversed: false }] };
  const choice = (id: string, number: string) => ({ instrument_id: id, number, name: "Переход", text: "SMA вилка – SMA розетка", reversed: false, measured: true });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, norm_vswr: null, refusal: { code: "adapter_band", message: "Переход СИ.027 годен только до 4 ГГц, а норма изделия — до 6 ГГц" },
    fixture_suggestion: { left: [{ instrument_id: "f27", reversed: false }], right: [], choices: { left: [choice("f27", "СИ.027"), choice("f41", "СИ.041")], right: [] } } } as VnaBenchPlan);
  render(<VnaBench canEdit />);
  await pick("СИ.035");
  await lamp("Замер невозможен");
  expect(document.querySelector(".vb-lamp")).toHaveAttribute("data-tone", "danger");
  expect(document.querySelectorAll(".frame[data-fault]")).toHaveLength(1);
  expect(screen.getAllByText(/годен только до 4 ГГц/)).toHaveLength(1);
  expect(console_()).toHaveTextContent("Замените СИ.027 на схеме.");
  expect(screen.getByRole("button", { name: "Измерить" })).toBeDisabled();
});

it("a place not filled yet is amber with its cause, not red «Замер невозможен»; the norm of the task stays", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [kb] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, norm_vswr: null, refusal: { code: "no_adapter", message: "На порту 2 нет перехода к стороне Б" } });
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview([1, 2]));
  render(<VnaBench canEdit />);
  await pick("FRX.990К.КБ2.3");
  await lamp("Нет перехода");
  expect(document.querySelector(".vb-lamp")).toHaveAttribute("data-tone", "warn");
  expect(console_()).toHaveTextContent("На порту 2 нет перехода к стороне Б");
  await waitFor(() => expect(document.querySelector(".vb-item")).toHaveTextContent("Норма КСВН≤ 1,35"));
});

it("«Выбрать» opens the choice over the chart and closes it again; it is off while measuring", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [kb] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "vswrTask").mockResolvedValue(overview([1, 2]));
  vi.spyOn(productionApi, "vswrTasks").mockResolvedValue({ tasks: [] });
  const { unmount } = render(<VnaBench canEdit />);
  await pick("FRX.990К.КБ2.3");
  expect(await screen.findByRole("region", { name: "График КСВН" })).toHaveTextContent("ещё не измерено");
  expect(screen.queryByRole("region", { name: "Что меряем" })).not.toBeInTheDocument();
  await waitFor(() => expect(screen.getByRole("button", { name: "Выбрать" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Выбрать" }));
  expect(within(screen.getByRole("region", { name: "Что меряем" })).getAllByRole("button").map((button) => button.textContent)).toEqual(["Из ОТК", "Своя сборка", "СИ (переход)"]);
  fireEvent.click(screen.getByRole("button", { name: "К графику" }));
  expect(screen.getByRole("region", { name: "График КСВН" })).toBeInTheDocument();
  unmount();
  read.mockResolvedValue(state({ session: session({ command: { label: "замер изделия", state: "running", since: "2026-12-21T12:33:00+01:00" },
    items: [{ ...finished("pass"), verdict: null, recorded_at: null, connections: [{ no: 1, status: "running", max_vswr: null, max_mhz: null, measured_at: null }] }] }) }));
  render(<VnaBench canEdit />);
  expect(await screen.findByRole("button", { name: "Прервать" })).toBeInTheDocument();
  await lamp("Идёт замер");
  expect(screen.getByRole("button", { name: "Выбрать" })).toBeDisabled();
  expect(document.querySelector(".vna-bench-command")).toBeNull();   // one place says it
});

it("a viewer sees the faulty link but no advice to replace it", async () => {
  const si: VnaBenchTarget = { kind: "instrument", instrument_id: "si-035", number: "СИ.035", name: "Переход", serial_number: "N1",
    left: [{ instrument_id: "f27", reversed: false }] };
  const choice = (id: string, number: string) => ({ instrument_id: id, number, name: "Переход", text: "SMA", reversed: false, measured: true });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, refusal: { code: "adapter_band", message: "Переход СИ.027 годен только до 4 ГГц" },
    fixture_suggestion: { left: [{ instrument_id: "f27", reversed: false }], right: [], choices: { left: [choice("f27", "СИ.027"), choice("f41", "СИ.041")], right: [] } } } as VnaBenchPlan);
  render(<VnaBench canEdit={false} />);
  await pick("СИ.035");
  await waitFor(() => expect(document.querySelector("[data-fault]")).not.toBeNull());
  expect(screen.queryByText(/Замените/)).not.toBeInTheDocument();
  await lamp("Только просмотр");
});

it("one adapter for two ports: the lamp says so, it is drawn on both; taken off one port, the session opens with that port", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null, calibration: { valid: false } as never, stand: PORT_CHOICE.single as never }));
  const start = vi.spyOn(vnaBenchApi, "startSession").mockResolvedValue(state());
  render(<VnaBench canEdit />);
  await lamp("Не хватает перехода");
  expect(document.querySelector(".vb-read")).toHaveTextContent("нужны два — по одному на порт. Снимите переход на одном из портов: сеанс откроется.");
  expect(document.querySelectorAll(".drawing .taken-off")).toHaveLength(0);
  fireEvent.click(within(screen.getByRole("group", { name: "Калибровка порта 1: переход СИ.006" })).getByRole("button", { name: "снят" }));
  await lamp("Сеанс не открыт");
  expect(document.querySelectorAll(".drawing .taken-off")).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс" }));
  await waitFor(() => expect(start).toHaveBeenCalledExactlyOnceWith({ without_port_adapter: [1] }));
});

it("one adapter for two ports: only its number is known — dashes with the reason; the card, once the server sends it, is shown", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null, calibration: { valid: false } as never, stand: PORT_CHOICE.single as never }));
  const { unmount } = render(<VnaBench canEdit />);
  await lamp("Не хватает перехода");
  expect(screen.getAllByTitle("Сервер прислал только номер перехода")).toHaveLength(6);
  unmount();
  const card = { name: "Переход ADP1A-35M-35F", article: "ADP1A-35M-35F", serial_number: "A6", grn: "", text: "3,5 мм розетка – 3,5 мм вилка" };
  read.mockResolvedValue(state({ session: null, calibration: { valid: false } as never, stand: { ...PORT_CHOICE.single, ports: PORT_CHOICE.single.ports.map((one) => ({ ...one, port_adapter: { ...one.port_adapter, ...card } })) } as never }));
  render(<VnaBench canEdit />);
  await lamp("Не хватает перехода");
  expect(screen.queryByTitle("Сервер прислал только номер перехода")).not.toBeInTheDocument();
  expect(screen.getAllByText("A6")).toHaveLength(2);
  expect(screen.getAllByText("ADP1A-35M-35F")).toHaveLength(2);
});

it("a stale window asks for an adapter out of use: the server's words stand over «Открыть сеанс», the choice is read again and the next request is right", async () => {
  const closed = (stand: unknown) => state({ session: null, calibration: { valid: false } as never, stand: stand as never });
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(closed(PORT_CHOICE.both));
  const said = "СИ.007 отмечен «Не используется» — откройте сеанс без перехода на порту 2";
  const start = vi.spyOn(vnaBenchApi, "startSession").mockImplementationOnce(async () => { read.mockResolvedValue(closed(PORT_CHOICE.idle)); throw new ApiError(said, 409, { code: "station_setup", message: said }); });
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Открыть сеанс" }));
  expect(await within(document.querySelector<HTMLElement>(".vb-read")!).findByRole("alert")).toHaveTextContent(said);
  expect(screen.getAllByText(new RegExp("откройте сеанс без перехода"))).toHaveLength(1);
  await waitFor(() => expect(within(screen.getByRole("group", { name: "Калибровка порта 2: переход СИ.007" })).getByRole("button", { name: "снят" })).toHaveAttribute("aria-pressed", "true"));
  start.mockResolvedValue(state());
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс" }));
  await waitFor(() => expect(start).toHaveBeenLastCalledWith({ without_port_adapter: [2] }));
});
