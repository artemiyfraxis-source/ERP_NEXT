import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, onTestFinished, vi } from "vitest";
import { ApiError, productionApi, rfInterfacesApi, vnaCaptureApi, type ProductionInstrument } from "./api";
import { VnaBench, connectionPrompt, dueText, vswrSpread, phaseHint, targetTitle } from "./VnaBench";
import {
  refusalText,
  vnaBenchApi,
  vnaScreensApi,
  vnaBenchAvailable,
  type VnaBenchCheck,
  type VnaBenchItem,
  type VnaBenchPlan,
  type VnaBenchSession,
  type VnaBenchState,
  type VnaBenchStep,
  type VnaBenchTarget,
} from "./vnaBenchApi";
import { vnaControlApi, type VnaBenchControl } from "./vnaControlApi";
import { ITEM_STAND, OWNER_PAIR } from "./vnaItemStand.fixture";

/* Формы — как отвечает сервер `backend/app/workflows/vna_bench_api.py` (PR #973): `_state`, `_plan`, `resolve`. */

/* Очередь стенда — свой блок со своим тестом (VnaQueue.test.tsx): здесь она пуста. */
vi.mock("./vnaQueueApi", () => ({ loadVnaQueue: async () => ({ generated_at: "", waiting_total: 0, tasks: [], instruments: [] }) }));
const lamp = (text: string) => waitFor(() => expect(document.querySelector(".vb-lamp")).toHaveTextContent(text));
afterEach(() => { vi.restoreAllMocks(); vi.useRealTimers(); });
beforeEach(() => {
  vi.spyOn(vnaBenchApi, "targets").mockResolvedValue({ targets: [] });
  // Selecting an object puts its screen on the VNA (preview): by default it answers the state as it is.
  vi.spyOn(vnaBenchApi, "preview").mockImplementation(() => vnaBenchApi.state());
});

const step = (key: VnaBenchStep["key"], status: VnaBenchStep["status"], text: string | null = null): VnaBenchStep =>
  ({ key, status, result_text: text, refusal: null, finished_at: status === "pending" ? null : "2026-11-19T14:10:00+01:00" });
// С 26.11.2026 калибровка — один шаг: доверительный тест и нагрузку владелец отменил.
const allPassed: VnaBenchStep[] = [step("calibration", "passed")];
// Сеанс, открытый до 26.11.2026: его четыре шага.
const oldPassed: VnaBenchStep[] = [
  step("calibration", "passed"), step("confidence", "passed", "передача 0,031 дБ ≤ 0,1; отражение 0,12 дБ ≤ 0,4/0,5"),
  step("load_port1", "passed", "КСВН 1,032 ≤ 1,06"), step("load_port2", "passed", "КСВН 1,028 ≤ 1,06"),
];

const session = (extra: Partial<VnaBenchSession> = {}): VnaBenchSession => ({
  id: "s1", version: 3, status: "open", state: "ready", owned: true, error: null, started_at: "2026-11-19T14:00:00+01:00",
  operator: "Контролёр", steps: [], command: null, items: [], checks: [], ...extra,
});

const state = (extra: Partial<VnaBenchState> = {}): VnaBenchState => ({
  device: {
    pc_name: "ОТК-121", agent_online: true, agent_version: "2.10.0", instrument_number: "СИ.002", instrument_id: "si-002",
    model: "Planar S50180", serial: "26030095", s2vna_ready: true, warmup_min: 95,
    temperatures: { vna_c: [31.2, 30.8], acm_c: 30.9 }, acm: { model: "ACM8000T", serial: "26140008" }, refusal: null,
    read_at: "2026-11-19T14:20:00+01:00",
  },
  calibration: { valid: true, calibrated_at: "2026-11-19T14:40:00+01:00", valid_until: "2026-11-19T18:40:00+01:00", reason: null, temperatures: null },
  due: [
    { kind: "weekly", due_at: "2026-11-23T00:00:00+01:00", last_at: "2026-11-16T10:00:00+01:00", status: "ok" },
    { kind: "monthly", due_at: "2026-11-18T00:00:00+01:00", last_at: null, status: "overdue" },
  ],
  session: session(),
  ...extra,
});

const si035: VnaBenchTarget = { kind: "instrument", instrument_id: "si-035", number: "СИ.035", name: "Переход ADP1A", serial_number: "N8B141" };
const kb: VnaBenchTarget = { kind: "assembly", task_id: "t1", task_number: "ПЗ-0001", position: 3, serial: null, name: "Кабель КБ1",
  item: "591К.3.КБ1", operation_id: "op-vswr" };
const plan: VnaBenchPlan = {
  screen_name: "ОТК — переход", band_mhz: [10, 18000], points: 1601, ifbw_hz: 1000, power_dbm: 0,
  traces: [{ label: "КСВН S11", scale: "1…1,1" }, { label: "Модуль S21", scale: "−0,5…0 дБ" }],
  norm_vswr: 1.06, norm_source: "ADP1A, изготовитель", uncertainty: 0.012,
  connection_hint: "Цепочка «напрямую»: сторона 1 — к порту 1 ВАЦ, сторона 2 — к порту 2", refusal: null,
};
const item = (extra: Partial<VnaBenchItem> = {}): VnaBenchItem => ({
  id: "i1", version: 3, target: si035, plan, connections_total: 1, connections: [], trace: [], verdict: null, refusal: null,
  recorded_at: null, recorded_to: null, label_instrument_id: null, ...extra,
});
const instrument = (id: string, number: string, files: string[]): ProductionInstrument => ({
  id, inventory_number: number, name: `Переход ${number}`, files: files.map((file_name, index) => ({
    id: `${id}-${index}`, kind: "Прочее", file_name, size: 1, uploaded_at: "2026-11-16T10:00:00+01:00", uploaded_by_name: "ОТК" })),
} as unknown as ProductionInstrument);

/** Шаг 3: «СИ / переходник из реестра» — список СИ появляется только за этим выбором. */
async function chooseSi() {
  fireEvent.click(await screen.findByRole("button", { name: "СИ (переход)" }));
}

/** «Настройки замера» — одна свёрнутая строка с итогом; редакторы оснастки, пары и частоты внутри. */
async function openSettings() {
  fireEvent.click(await screen.findByText("Настройки замера"));
}
const settingsSummary = () => document.querySelector(".vna-settings-row summary span")?.textContent ?? "";

/** Справка о ПК, приборе, прогреве и проверках — пункт меню «···», окно «Подключение ВАЦ». */
async function openInfo() {
  fireEvent.click(await screen.findByRole("button", { name: "Справка: подключение и прибор" }));
  return screen.findByRole("dialog", { name: "Подключение ВАЦ" });
}

/** Итог одной строкой: «КСВН 1,065 на 17 200 МГц · норма ≤ 1,06 · U 0,012». */
const outcomeNumbers = () => document.querySelector(".vna-outcome-numbers");

async function findObject(text: string) {
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
}

/** Ответить на вопрос окна ERP: «Отмена» или кнопка действия. */
const answer = async (title: string, button = "Отмена") => {
  const dialog = await screen.findByRole("dialog", { name: title });
  fireEvent.click(within(dialog).getByRole("button", { name: button }));
  await waitFor(() => expect(dialog).not.toBeInTheDocument());
};

it("before a session: «Открыть сеанс» and the scan, no list of instruments; then the calibration step", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null }));
  const start = vi.spyOn(vnaBenchApi, "startSession").mockResolvedValue(state({ session: session({ steps: [step("calibration", "pending")] }),
    calibration: { valid: false, calibrated_at: null, valid_until: null, reason: null, temperatures: null } }));
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Открыть сеанс" }));
  expect(screen.queryByRole("region", { name: "СИ для замера" })).not.toBeInTheDocument();
  await waitFor(() => expect(start).toHaveBeenCalledExactlyOnceWith({}));
  // После сеанса сверху «Что меряем» со сканом; калибровать можно и до выбора (полная сетка).
  expect(await screen.findByLabelText("Скан этикетки или номер")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Откалибровать АКМ" })).toBeInTheDocument();
  expect(document.querySelectorAll(".vna-bench-head button.primary")).toHaveLength(0);
});

it.each(["viewer", "warming"])("does not open a session by itself for %s", async (mode) => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null, device: { ...state().device,
    s2vna_ready: mode !== "warming", warmup_min: mode === "warming" ? 28 : 60 } }));
  const start = vi.spyOn(vnaBenchApi, "startSession");
  render(<VnaBench canEdit={mode !== "viewer"} />);
  expect(await screen.findByRole("region", { name: "Действие" })).toBeInTheDocument();
  expect(start).not.toHaveBeenCalled();
  if (mode === "warming") {
    expect(screen.getByRole("button", { name: "Открыть сеанс" })).toBeDisabled();
    expect(screen.getByText("Дождитесь прогрева: ещё 12 мин")).toBeInTheDocument();
    expect(document.querySelector(".vb-facts")).toHaveTextContent("Прогрев28 из 40 мин");
  } else {
    expect(screen.queryByRole("button", { name: "Открыть сеанс" })).not.toBeInTheDocument();
  }
});

it("puts the selected object's screen on the VNA before «Измерить» in a calibrated session", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, items: [item({ target: si035 })] }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  render(<VnaBench canEdit />);
  await waitFor(() => expect(vnaBenchApi.preview).toHaveBeenCalledWith("s1", expect.any(Number), si035));
});

it("loads the fixture chain for the last measured object without another scan", async () => {
  const restored = { ...si035, left: { instrument_id: "si-009", reversed: true } as never };  // старый ответ сервера: один объект
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, items: [item({ target: restored })] }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [instrument("si-009", "СИ.009", ["СИ.009.s2p"])] });
  render(<VnaBench canEdit />);
  // The adapter is on the drawing by its registry number; what stands on the ports is changed only in the stand table.
  const stand = await screen.findByRole("region", { name: "Стенд" });
  await waitFor(() => expect(within(stand).getByText("СИ.009")).toBeInTheDocument());
  await openSettings();
  expect(screen.queryByLabelText(/Оснастка слева/)).not.toBeInTheDocument();
});

it("does not replace a newly opened session with an older in-flight poll", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  let finish!: (value: VnaBenchState) => void;
  vi.spyOn(vnaBenchApi, "state").mockResolvedValueOnce(state({ session: null }))
    .mockImplementationOnce(() => new Promise((resolve) => { finish = resolve; }));
  vi.spyOn(vnaBenchApi, "startSession").mockResolvedValue(state());
  render(<VnaBench canEdit />);
  await screen.findByRole("button", { name: "Открыть сеанс" });
  await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс" }));
  await screen.findByRole("button", { name: "Откалибровать АКМ" });
  await act(async () => { finish(state({ session: null })); });
  expect(screen.getByRole("button", { name: "Откалибровать АКМ" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Открыть сеанс" })).not.toBeInTheDocument();
});

it("opens the existing connection plan when an instrument is picked from the registry list", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed }) }));
  vi.mocked(vnaBenchApi.targets).mockResolvedValue({ targets: [{ ...si035 as Extract<VnaBenchTarget, { kind: "instrument" }>,
    interfaces_text: "3.5mm вилка – 3.5mm розетка", last_measured_at: null }] });
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  const resolve = vi.spyOn(vnaBenchApi, "resolve");
  render(<VnaBench canEdit />);
  expect(screen.queryByRole("region", { name: "СИ для замера" })).not.toBeInTheDocument();
  await chooseSi();
  fireEvent.click(await screen.findByText("СИ.035"));
  await waitFor(() => expect(planned).toHaveBeenCalledWith("s1", si035));
  expect(await screen.findByText(plan.connection_hint!)).toBeInTheDocument();
  expect(resolve).not.toHaveBeenCalled();
  expect(screen.queryByRole("region", { name: "СИ для замера" })).not.toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "Выбрать" }));
  fireEvent.click(await within(await screen.findByRole("region", { name: "СИ для замера" })).findByText("СИ.035"));
  await waitFor(() => expect(planned).toHaveBeenCalledTimes(2));
  expect(vnaBenchApi.targets).toHaveBeenCalledTimes(2);
});

it("refreshes the measured instrument date after an accepted measurement and returning to the list", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed }) }));
  const target = { ...si035 as Extract<VnaBenchTarget, { kind: "instrument" }>,
    interfaces_text: "3.5mm вилка – 3.5mm розетка", last_measured_at: null };
  vi.mocked(vnaBenchApi.targets).mockResolvedValueOnce({ targets: [target] })
    .mockResolvedValue({ targets: [{ ...target, last_measured_at: "2026-11-23T12:00:00+01:00" }] });
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(vnaBenchApi, "measure").mockResolvedValue(state({ session: session({ steps: allPassed, version: 4,
    items: [item({ connections: [{ no: 1, status: "passed", max_vswr: 1.04, max_mhz: 18000,
      measured_at: "2026-11-23T12:00:00+01:00" }], verdict: { code: "pass", worst_vswr: 1.04, worst_mhz: 18000,
      norm_vswr: 1.06, uncertainty: 0.012, reason: "Соответствует норме", final: true } })] }) }));
  render(<VnaBench canEdit />);
  await chooseSi();
  expect(await screen.findByText("не мерили")).toBeInTheDocument();
  fireEvent.click(screen.getByText("СИ.035"));
  fireEvent.click(await screen.findByRole("button", { name: "Измерить" }));
  await lamp("Годен");
  fireEvent.click(await screen.findByRole("button", { name: "Выбрать" }));
  expect(await screen.findByText("23.11.2026")).toBeInTheDocument();
  expect(screen.queryByText("не мерили")).not.toBeInTheDocument();
  expect(vnaBenchApi.targets).toHaveBeenCalledTimes(2);
});

it("keeps list selection unavailable while a typed lookup is pending", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed }) }));
  vi.mocked(vnaBenchApi.targets).mockResolvedValue({ targets: [{ ...si035 as Extract<VnaBenchTarget, { kind: "instrument" }>,
    interfaces_text: "3.5mm вилка – 3.5mm розетка", last_measured_at: null }] });
  let finish!: (value: { candidates: VnaBenchTarget[] }) => void;
  vi.spyOn(vnaBenchApi, "resolve").mockReturnValue(new Promise((done) => { finish = done; }));
  render(<VnaBench canEdit />);
  await chooseSi();
  await screen.findByRole("region", { name: "СИ для замера" });
  await findObject("ПЗ-0001/3");
  expect(screen.queryByRole("region", { name: "СИ для замера" })).not.toBeInTheDocument();
  finish({ candidates: [] });
  expect(await screen.findByRole("region", { name: "СИ для замера" })).toBeInTheDocument();
});

it("has no status block: PC, VNA, S2VNA, temperatures, calibration and check dates sit behind «··· → Справка»", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state());
  render(<VnaBench canEdit />);
  expect(await screen.findByRole("heading", { name: "ВАЦ СИ.002 Planar S50180" })).toBeInTheDocument();
  expect(document.querySelector(".vna-bench-head")).toBeNull();
  expect(screen.queryByText(/ВАЦ готов|прогрев не подтверждён|еженедельная проверка:/)).not.toBeInTheDocument();
  expect(screen.queryByRole("dialog", { name: "Подключение ВАЦ" })).not.toBeInTheDocument();
  await openInfo();
  expect(await screen.findByText("ОТК-121")).toBeInTheDocument();
  expect(screen.getByText("СИ.002 Planar S50180, зав. № 26030095")).toBeInTheDocument();
  expect(screen.getByText("Готов")).toBeInTheDocument();
  expect(screen.getByText("ВАЦ 31,2 °C / 30,8 °C · АКМ 30,9 °C")).toBeInTheDocument();
  expect(screen.getByText("действует до 18:40")).toBeInTheDocument();
  expect(screen.getByText("до 23.11")).toBeInTheDocument();
  expect(screen.getByText("просрочена с 18.11")).toBeInTheDocument();
});

it("keeps the agent online when the VNA is disconnected and shows the last PC", async () => {
  const message = "ВАЦ не подключён. Последний раз виден 20.11 16:09 на DESKTOP-PTA57QF. Включите ВАЦ, подключите USB и запустите S2VNA.";
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null, device: { ...state().device,
    bound_pc: "ОТК-121", vna_online: false, serial: null, s2vna_ready: null,
    last_seen_pc: "DESKTOP-PTA57QF", last_seen_at: "2026-11-20T16:09:00+01:00",
    refusal: { code: "vna_not_connected", message },
  } }));
  render(<VnaBench canEdit />);
  await openInfo();
  expect(await screen.findByText("Агент на связи")).toBeInTheDocument();
  expect(screen.getByText(/· ВАЦ не подключён/)).toBeInTheDocument();
  // The one line that blocks the step stands next to its button — not a banner of its own.
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(document.getElementById("vna-action-reason")).toHaveTextContent(message);
  expect(screen.queryByText(/программа печати/)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Перенести ВАЦ/ })).not.toBeInTheDocument();
});

it("says when the bound PC agent is offline", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null, device: { ...state().device,
    agent_online: false, vna_online: false, serial: null, s2vna_ready: null,
    refusal: { code: "agent_offline", message: "" },
  } }));
  render(<VnaBench canEdit />);
  await openInfo();
  expect(await screen.findByText("Агент не на связи")).toBeInTheDocument();
  expect(document.getElementById("vna-action-reason")).toHaveTextContent(/запущен агент ERP/);
});

it("uses the existing transfer API only on an explicit click and refreshes state", async () => {
  const original = state({ session: null, device: { ...state().device, bound_pc: "ОТК-121", vna_online: false,
    last_seen_pc: "DESKTOP-PTA57QF", last_seen_at: "2026-11-20T16:09:00+01:00",
    transfer: { serial: "26030095", owner_id: "pc-1", agents: [{ id: "pc-2", pc: "DESKTOP-PTA57QF", version: "2.12.0", vna: null }] },
  } });
  const load = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(original);
  const transfer = vi.spyOn(vnaCaptureApi, "transfer").mockResolvedValue({ status: "transferred" });
  render(<VnaBench canEdit />);
  const button = await screen.findByRole("button", { name: "Перенести ВАЦ на DESKTOP-PTA57QF" });
  expect(transfer).not.toHaveBeenCalled();
  load.mockResolvedValue(state({ session: null, device: { ...state().device, pc_name: "DESKTOP-PTA57QF", bound_pc: "DESKTOP-PTA57QF" } }));
  fireEvent.click(button);
  await waitFor(() => expect(transfer).toHaveBeenCalledWith("si-002", "26030095", "pc-1", "pc-2"));
  expect(await screen.findByText("ВАЦ перенесён на DESKTOP-PTA57QF")).toBeInTheDocument();
  expect(load).toHaveBeenCalledTimes(2);
});

it("refreshes a healthy station through disconnection and an offer to transfer", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const disconnected = state({ session: null, device: { ...state().device,
    refusal: { code: "vna_not_connected", message: "Подключите ВАЦ" }, transfer: null,
  } });
  const load = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null }));
  const { unmount } = render(<VnaBench canEdit />);
  await screen.findByRole("button", { name: "Открыть сеанс" });
  load.mockResolvedValue(disconnected);
  await act(async () => { await vi.advanceTimersByTimeAsync(10_100); });
  expect(document.getElementById("vna-action-reason")).toHaveTextContent("Подключите ВАЦ");
  load.mockResolvedValue({ ...disconnected, device: { ...disconnected.device,
    transfer: { serial: "26030095", owner_id: "pc-1", agents: [{ id: "pc-2", pc: "НОВЫЙ-ПК", version: "2.12.0", vna: null }] },
  } });
  await act(async () => { await vi.advanceTimersByTimeAsync(10_100); });
  expect(screen.getByRole("button", { name: "Перенести ВАЦ на НОВЫЙ-ПК" })).toBeInTheDocument();
  unmount();
  await act(async () => { await vi.advanceTimersByTimeAsync(20_000); });
  expect(load).toHaveBeenCalledTimes(3);
});

it("waits for a slow state request before scheduling another poll", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  let resolve!: (value: VnaBenchState) => void;
  const load = vi.spyOn(vnaBenchApi, "state").mockReturnValueOnce(new Promise((done) => { resolve = done; }))
    .mockResolvedValue(state({ session: null }));
  const { unmount } = render(<VnaBench canEdit />);
  await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
  expect(load).toHaveBeenCalledTimes(1);
  await act(async () => { resolve(state({ session: null })); });
  await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
  expect(load).toHaveBeenCalledTimes(2);
  unmount();
});

it("shows the transfer refusal beside the action and refreshes a stale offer", async () => {
  const offered = state({ session: null, device: { ...state().device,
    transfer: { serial: "26030095", owner_id: "pc-1", agents: [{ id: "pc-2", pc: "НОВЫЙ-ПК", version: "2.12.0", vna: null }] },
  } });
  const load = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(offered);
  vi.spyOn(vnaCaptureApi, "transfer").mockRejectedValue(new ApiError("Прибор уже отключён", 409));
  render(<VnaBench canEdit />);
  const button = await screen.findByRole("button", { name: "Перенести ВАЦ на НОВЫЙ-ПК" });
  load.mockResolvedValue(state({ session: null }));
  fireEvent.click(button);
  expect(await screen.findByRole("alert")).toHaveTextContent("Прибор уже отключён");
  await waitFor(() => expect(screen.queryByRole("button", { name: /Перенести ВАЦ/ })).not.toBeInTheDocument());
  expect(screen.queryByText(/ВАЦ перенесён на/)).not.toBeInTheDocument();
});

it("explains why an active session blocks transfer", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ device: { ...state().device, transfer: null,
    transfer_blocked_reason: "Сначала завершите сеанс ВАЦ на закреплённом ПК, затем перенесите прибор",
  } }));
  render(<VnaBench canEdit />);
  expect(await screen.findByText(/Сначала завершите сеанс ВАЦ/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Перенести ВАЦ/ })).not.toBeInTheDocument();
});

it("says why the calibration is invalid and why the device is refused, in Russian", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({
    calibration: { valid: false, calibrated_at: null, valid_until: null, reason: "Сеанс не открыт", temperatures: null },
    device: { ...state().device, s2vna_ready: false, warmup_min: 12, refusal: { code: "serial_changed", message: "Серийный номер не совпал" } },
    session: null,
  }));
  render(<VnaBench canEdit />);
  await openInfo();
  expect(await screen.findByText("Сеанс не открыт")).toBeInTheDocument();
  expect(screen.getByText("Не готов — прогрев 12 из 40 мин")).toBeInTheDocument();
  expect(document.getElementById("vna-action-reason")).toHaveTextContent("Заводской номер ВАЦ не совпал с его карточкой в реестре");
  expect(screen.getByRole("button", { name: "Открыть сеанс" })).toBeDisabled();
});

it("opens a session on the adapter grid: one calibration step, then «Что меряем» — no confidence test, no LOAD", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null }));
  const pending = { calibration: { valid: false, calibrated_at: null, valid_until: null, reason: null, temperatures: null } };
  const start = vi.spyOn(vnaBenchApi, "startSession").mockResolvedValue(state({ session: session({ steps: [step("calibration", "pending")] }), ...pending }));
  const run = vi.spyOn(vnaBenchApi, "runStep").mockResolvedValue(state({ session: session({ steps: allPassed }) }));
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Открыть сеанс" }));
  await waitFor(() => expect(start).toHaveBeenCalledWith({}));
  const calibration = await screen.findByRole("region", { name: "Действие" });
  expect(within(calibration).getByText(/Подключите АКМ к концам обоих кабелей/)).toBeInTheDocument();
  expect(screen.queryByText(/доверительный тест/i)).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Откалибровать АКМ" })).toBeDisabled();   // разъёмы ещё не отмечены
  fireEvent.click(screen.getByLabelText("Разъёмы осмотрены и почищены"));
  fireEvent.click(screen.getByRole("button", { name: "Откалибровать АКМ" }));
  await waitFor(() => expect(run).toHaveBeenCalledWith("s1", 3, "calibration"));
  expect(await screen.findByRole("region", { name: "Что меряем" })).toBeInTheDocument();
  expect(screen.queryByText(/Нагрузка|не проверен/)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /нагрузк|доверительный тест/i })).not.toBeInTheDocument();
});

it("still shows an old session's four calibration steps", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: oldPassed }),
    calibration: { valid: false, calibrated_at: null, valid_until: null, reason: "Калибровка старше 4 часов", temperatures: null } }));
  render(<VnaBench canEdit />);
  const steps = await screen.findByRole("list", { name: "Шаги сеанса" });
  expect(within(steps).getAllByRole("listitem").map((li) => li.querySelector("strong")?.textContent))
    .toEqual(["Калибровка АКМ", "Доверительный тест", "Нагрузка: порт 1", "Нагрузка: порт 2"]);
});

it("offers only a new calibration after a failed confidence test", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: [step("calibration", "passed"),
    { ...step("confidence", "failed", "передача 0,141 дБ ≤ 0,1"), refusal: { code: "calibration_required", message: "…" } }] }) }));
  const run = vi.spyOn(vnaBenchApi, "runStep").mockResolvedValue(state());
  render(<VnaBench canEdit />);
  expect(await screen.findByText(/Калибровка не подтверждена/)).toBeInTheDocument();
  expect(screen.getByText(/Доверительный тест: не пройдено/)).toBeInTheDocument();
  fireEvent.click(screen.getByLabelText("Разъёмы осмотрены и почищены"));
  fireEvent.click(screen.getByRole("button", { name: "Откалибровать заново" }));
  await waitFor(() => expect(run).toHaveBeenCalledWith("s1", 3, "calibration"));
});

it("offers a new calibration when the calibration expired after all steps", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed }),
    calibration: { valid: false, calibrated_at: "2026-11-19T10:00:00+01:00", valid_until: "2026-11-19T14:00:00+01:00",
      reason: "Калибровка старше 4 часов — откалибруйте заново", temperatures: null } }));
  render(<VnaBench canEdit />);
  expect(await screen.findByText("Калибровка недействительна: Калибровка старше 4 часов — откалибруйте заново")).toBeInTheDocument();
  fireEvent.click(screen.getByLabelText("Разъёмы осмотрены и почищены"));
  expect(screen.getByRole("button", { name: "Откалибровать заново" })).toBeEnabled();
});

it("finds an adapter, shows its plan card with the fixture chain and the suggested top frequency", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed }) }));
  const resolve = vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si035] });
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [
    instrument("si-009", "СИ.009", ["Замер ВАЦ S50180, зав. N8B140.s2p"]), instrument("si-008", "СИ.008", ["СИ.008.s2p"]),
    instrument("si-040", "СИ.040", ["паспорт.pdf"]), instrument("si-035", "СИ.035", ["СИ.035.s2p"]),
  ] });
  render(<VnaBench canEdit />);
  await findObject("СИ.035");
  await waitFor(() => expect(resolve).toHaveBeenCalledWith("СИ.035"));
  expect(await screen.findByText("ОТК — переход")).toBeInTheDocument();
  expect(screen.getAllByText("10–18 000 МГц")).toHaveLength(2);   // the item's field and the settings
  expect(screen.getByText("1 601")).toBeInTheDocument();
  expect(screen.getByText("1 кГц")).toBeInTheDocument();
  expect(screen.getByText("0 дБм")).toBeInTheDocument();
  expect(screen.getByText("КСВН S11 (1…1,1) · Передача (S21), дБ (−0,5…0 дБ)")).toBeInTheDocument();
  // Изделие — полями над схемой: норма и её источник по одному разу, без погрешности.
  const fields = document.querySelector(".vb-item");
  expect(fields).toHaveTextContent("СИСИ.035");
  expect(fields).toHaveTextContent("Норма КСВН≤ 1,06Полоса10–18 000 МГц");
  expect(document.querySelector(".vna-settings-row")).toHaveTextContent("Норма поADP1A, изготовитель");
  expect(screen.getByText(/Цепочка «напрямую»/)).toBeInTheDocument();
  expect(screen.getByText("по серии и норме: до 18 ГГц")).toBeInTheDocument();
  expect(screen.getByText("ещё не измерено")).toBeInTheDocument();

  await openSettings();
  const top = screen.getByLabelText(/Верхняя частота, ГГц/);
  expect(top).toHaveAttribute("placeholder", "18");
  fireEvent.change(top, { target: { value: "6" } });
  fireEvent.keyDown(top, { key: "Enter" });
  await waitFor(() => expect(planned).toHaveBeenLastCalledWith("s1", { ...si035, fmax_ghz: 6 }));
});

const optionTexts = (select: HTMLElement) => within(select).getAllByRole("option").map((option) => option.textContent);

it("measures a ready adapter with the chosen chain", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed }) }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si035] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  const measure = vi.spyOn(vnaBenchApi, "measure").mockResolvedValue(state({ session: session({ steps: allPassed, version: 4,
    items: [item({ connections: [{ no: 1, status: "running", max_vswr: null, max_mhz: null, measured_at: null }] })] }) }));
  render(<VnaBench canEdit />);
  await findObject("СИ.035");
  fireEvent.click(await screen.findByRole("button", { name: "Измерить" }));
  await waitFor(() => expect(measure).toHaveBeenCalledWith("s1", 3, si035, plan));
});

it("opens a КБ session on its ETK band for the item from the ОТК link", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [kb] });
  const start = vi.spyOn(vnaBenchApi, "startSession").mockResolvedValue(state({ session: session({ steps: [step("calibration", "pending")] }),
    calibration: { valid: false, calibrated_at: null, valid_until: null, reason: null, temperatures: null } }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, screen_name: "ОТК — кабельная сборка", band_mhz: [1, 6000] });
  render(<VnaBench canEdit otkSerial="ПЗ-0001/3" />);
  fireEvent.click(await screen.findByRole("button", { name: "Открыть сеанс для КБ" }));
  await waitFor(() => expect(start).toHaveBeenCalledWith({ assembly: { task_id: "t1", operation_id: "op-vswr" } }));
  expect(await screen.findByRole("button", { name: "Откалибровать АКМ" })).toBeInTheDocument();
});

it("closes the adapter session and opens one for the КБ when the plan says the calibration is other", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed }) }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [kb] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, screen_name: "", traces: [], norm_vswr: null,
    refusal: { code: "other_calibration", message: "Сеанс откалиброван на сетке перехода — для КБ откройте сеанс с заданием" } });
  const close = vi.spyOn(vnaBenchApi, "close").mockResolvedValue(state({ session: null }));
  const start = vi.spyOn(vnaBenchApi, "startSession").mockResolvedValue(state({ session: session({ id: "s2", steps: [] }) }));
  render(<VnaBench canEdit />);
  await findObject("ПЗ-0001/3");
  expect(await screen.findByText("Сеанс откалиброван на сетке перехода — для КБ откройте сеанс с заданием")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Откалибровать под этот объект" }));
  const ask = await screen.findByRole("dialog", { name: "Откалибровать под этот объект?" });
  expect(ask).toHaveTextContent(/калибровка до \d\d:\d\d пропадёт/);
  expect(close).not.toHaveBeenCalled();
  fireEvent.click(within(ask).getByRole("button", { name: "Закрыть сеанс и открыть новый" }));
  await waitFor(() => expect(close).toHaveBeenCalledWith("s1", 3));
  await waitFor(() => expect(start).toHaveBeenCalledWith({ assembly: { task_id: "t1", operation_id: "op-vswr" } }));
});

it("shows an adapter above the norm but within norm + U as Годен after one connection, without «на границе»", async () => {
  const passed = item({
    connections: [{ no: 1, status: "passed", max_vswr: 1.065, max_mhz: 17200, measured_at: "2026-12-04T15:00:00+01:00" }],
    trace: [{ mhz: 10, vswr: 1.01 }, { mhz: 17200, vswr: 1.065 }, { mhz: 18000, vswr: 1.04 }],
    verdict: { code: "pass", worst_vswr: 1.065, worst_mhz: 17200, norm_vswr: 1.06, uncertainty: 0.012, reason: null, final: true },
  });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, items: [passed] }) }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si035] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  render(<VnaBench canEdit />);
  await lamp("Годен");
  expect(outcomeNumbers()).toHaveTextContent("КСВН1,065на частоте17 200 МГцпогрешность0,012");
  expect(screen.queryByRole("table", { name: "Подключения" })).not.toBeInTheDocument();   // one connection decides
  expect(screen.queryByText(/на границе/i)).not.toBeInTheDocument();
  expect(screen.queryByText(/в пределах нормы/)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /из 3/ })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Сохранить" })).not.toBeInTheDocument();   // the bench records by itself
});

it("asks a legacy adapter series on the border (before 04.12.2026) for connection 2 of 3, turned by 120°", async () => {
  const border = item({
    connections_total: 3,
    connections: [{ no: 1, status: "passed", max_vswr: 1.065, max_mhz: 17200, measured_at: "2026-11-19T15:00:00+01:00" },
      { no: 2, status: "pending", max_vswr: null, max_mhz: null, measured_at: null }, { no: 3, status: "pending", max_vswr: null, max_mhz: null, measured_at: null }],
    trace: [{ mhz: 10, vswr: 1.01 }, { mhz: 17200, vswr: 1.065 }, { mhz: 18000, vswr: 1.04 }],
    verdict: { code: "border", worst_vswr: 1.065, worst_mhz: 17200, norm_vswr: 1.06, uncertainty: 0.012, reason: null, final: false },
  });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, items: [border] }) }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si035] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  const next = vi.spyOn(vnaBenchApi, "nextConnection").mockResolvedValue(state({ session: session({ steps: allPassed, items: [border] }) }));
  render(<VnaBench canEdit />);
  // Незаконченная старая серия СИ: следующее подключение — «НУЖЕН НОВЫЙ ЗАМЕР» (`vswrLegacyBorder`), не «НА ГРАНИЦЕ».
  await lamp("Нужен новый замер");
  expect(outcomeNumbers()).toHaveTextContent("КСВН1,065на частоте17 200 МГцпогрешность0,012");
  expect(screen.getByText("Подключение 2 из 3 — отключите объект, поверните разъём на 120° и подключите снова. Кабели не двигайте.")).toBeInTheDocument();
  expect(screen.getByRole("img", { name: /норма 1,06/ })).toBeInTheDocument();
  expect(screen.getByText("допуск на погрешность")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Сохранить" })).not.toBeInTheDocument();
  expect(within(screen.getByRole("table", { name: "Подключения" })).getByText("Годен")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Перемерить" })).not.toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "Измерить: 2 из 3" }));
  await waitFor(() => expect(next).toHaveBeenCalledWith("s1", "i1", 3, plan));
});

it("asks a legacy КБ on the border (before 04.12.2026) to be re-measured, turned by 120°", () => {
  const kbItem = item({ target: kb, connections_total: 2,
    connections: [{ no: 1, status: "passed", max_vswr: 1.33, max_mhz: 5400, measured_at: null }, { no: 2, status: "pending", max_vswr: null, max_mhz: null, measured_at: null }],
    verdict: { code: "border", worst_vswr: 1.33, worst_mhz: 5400, norm_vswr: 1.32, uncertainty: 0.02, reason: null, final: false } });
  expect(connectionPrompt(kbItem)).toBe("Перемерьте: отключите изделие, поверните разъём на 120° и подключите снова. Кабели не двигайте.");
  expect(connectionPrompt({ ...kbItem, verdict: { ...kbItem.verdict!, final: true } })).toBeNull();
  expect(connectionPrompt(item())).toBeNull();
});

it("shows a final adapter verdict recorded and its label printed by itself; a reprint goes through the session", async () => {
  const done = item({
    trace: [{ mhz: 10, vswr: 1.01 }, { mhz: 18000, vswr: 1.04 }],
    connections: [{ no: 1, status: "passed", max_vswr: 1.04, max_mhz: 18000, measured_at: null }],
    verdict: { code: "pass", worst_vswr: 1.04, worst_mhz: 18000, norm_vswr: 1.06, uncertainty: 0.012, reason: null, final: true },
  });
  // The server is one source of truth: a late plan makes the screen call «preview», which must answer the state as it is
  // now (recorded or not) — a fixed unrecorded answer made the test depend on whether the plan beat the «Сохранить» click.
  let server = state({ session: session({ steps: allPassed, items: [done] }) });
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => server);
  vi.spyOn(vnaBenchApi, "preview").mockImplementation(async () => server);
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si035] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  const recorded = { ...done, recorded_at: "2026-11-19T15:10:00+01:00", recorded_to: "карточка СИ.035", label_instrument_id: "si-035" };
  server = state({ session: session({ steps: allPassed, items: [{ ...recorded, label_status: "offline",
    label_message: "Принтер склада не на связи — этикетка не напечатана" }] }) });
  const record = vi.spyOn(vnaBenchApi, "record");
  const reprint = vi.spyOn(vnaBenchApi, "printLabel").mockImplementation(async () => {
    server = state({ session: session({ steps: allPassed, items: [{ ...recorded, label_status: "queued", label_message: "Этикетка напечатана" }] }) });
    return server;
  });
  const print = vi.spyOn(productionApi, "printInstrumentLabel");
  render(<VnaBench canEdit />);
  await lamp("Годен");
  expect(screen.queryByRole("button", { name: "Сохранить" })).not.toBeInTheDocument();
  expect(screen.getByText("✓ Записано: карточка СИ.035, 19.11 15:10")).toBeInTheDocument();
  expect(screen.getByRole("alert")).toHaveTextContent("Принтер склада не на связи — этикетка не напечатана");
  // Одно действие на карточке — в красной строке; рядом с «Записано» его копии нет (владелец 22.12.2026).
  const again = within(screen.getByRole("alert")).getByRole("button", { name: "Напечатать этикетку" });
  expect(again).toHaveClass("secondary");   // главная на карточке одна — «Следующее СИ — сканируйте»
  expect(screen.queryByRole("button", { name: /^Печать этикет|Напечатать ещё раз/ })).not.toBeInTheDocument();
  fireEvent.click(again);
  await waitFor(() => expect(reprint).toHaveBeenCalledWith("s1", "i1", 3));
  expect(await screen.findByText("✓ Записано: карточка СИ.035, 19.11 15:10 · этикетка напечатана")).toBeInTheDocument();
  expect(screen.queryByText(/этикетка не напечатана/)).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Напечатать ещё раз" })).toHaveClass("secondary");
  expect(screen.queryByRole("button", { name: "Напечатать этикетку" })).not.toBeInTheDocument();
  expect(record).not.toHaveBeenCalled();
  expect(print).not.toHaveBeenCalled();
});

it("lets a viewer and a colleague read the bench but not act", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: [step("calibration", "pending")] }) }));
  const { unmount } = render(<VnaBench canEdit={false} />);
  expect(await screen.findByText("Управлять ВАЦ может сотрудник ОТК с правом правки.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Откалибровать АКМ" })).not.toBeInTheDocument();
  unmount();
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ owned: false, operator: "Иванов", steps: [step("calibration", "pending")] }) }));
  render(<VnaBench canEdit />);
  expect(await screen.findByText(/Сеанс открыл Иванов — управлять им может только он/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Откалибровать АКМ" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Закрыть сеанс" })).not.toBeInTheDocument();
});

it("turns a server refusal code into a Russian reason, never the code", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: [step("calibration", "pending")] }) }));
  vi.spyOn(vnaBenchApi, "runStep").mockRejectedValue(new ApiError("screen_changed", 409, { code: "screen_changed", message: "screen hash mismatch" }));
  render(<VnaBench canEdit />);
  await screen.findByRole("button", { name: "Откалибровать АКМ" });
  fireEvent.click(screen.getByLabelText("Разъёмы осмотрены и почищены"));
  fireEvent.click(screen.getByRole("button", { name: "Откалибровать АКМ" }));
  expect(await screen.findByText(/Экран S2VNA изменили вручную/)).toBeInTheDocument();
  expect(screen.queryByText(/screen_changed/)).not.toBeInTheDocument();
  expect(refusalText({ code: "new_code", message: "Новая причина" })).toBe("Новая причина");
  expect(refusalText({ code: "kit_choice", message: "В наборе две перемычки: MA6666A, MA6666B" })).toBe("В наборе две перемычки: MA6666A, MA6666B");
  expect(refusalText({ code: "control_failed", message: "" })).toMatch(/замеры СИ и КБ остановлены/);
});

it("offers to recover a session whose device answer was lost", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ state: "recovery_required", command: null }) }));
  const abort = vi.spyOn(vnaBenchApi, "abort").mockResolvedValue(state({ session: null }));
  render(<VnaBench canEdit />);
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("ВАЦ не выполнил шаг. Нажмите «Прервать сеанс и вернуть прибор в состояние до сеанса»");
  expect(screen.queryByRole("button", { name: "Прервать" })).not.toBeInTheDocument();
  fireEvent.click(within(alert).getByRole("button", { name: "Прервать сеанс и вернуть прибор в состояние до сеанса" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Прервать сеанс?" })).getByRole("button", { name: "Прервать сеанс" }));
  await waitFor(() => expect(abort).toHaveBeenCalledWith("s1", expect.any(Number), false));
});

it("offers «Повторить» when a harmless step lost its answer — the calibration stays", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ state: "recovery_required", command: null,
    can_retry: true, error: "ВАЦ не ответил за 45 с на «apply_screen»" }) }));
  const retry = vi.spyOn(vnaBenchApi, "retry").mockResolvedValue(state({ session: session({}) }));
  const abort = vi.spyOn(vnaBenchApi, "abort");
  render(<VnaBench canEdit />);
  expect(await screen.findByRole("alert")).toHaveTextContent("ВАЦ не выполнил шаг. Нажмите «Повторить»");
  fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
  await waitFor(() => expect(retry).toHaveBeenCalledWith("s1", expect.any(Number), {}, null));
  expect(abort).not.toHaveBeenCalled();
});

it("lets an administrator close a session without restoring when the restore keeps failing", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ state: "recovery_required", command: null, owned: false,
    can_recover: true, can_release_unrestored: true, error: "ВАЦ: проверка чтением не совпала" }) }));
  const release = vi.spyOn(vnaBenchApi, "releaseUnrestored").mockResolvedValue(state({ session: null }));
  render(<VnaBench canEdit />);
  expect(await screen.findByText("ВАЦ: проверка чтением не совпала")).toBeInTheDocument();   // в «Подробностях»
  expect(screen.getByRole("button", { name: "Прервать сеанс и вернуть прибор в состояние до сеанса" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть без восстановления" }));
  await answer("Закрыть сеанс без восстановления?");
  expect(release).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть без восстановления" }));
  await answer("Закрыть сеанс без восстановления?", "Закрыть без восстановления");
  await waitFor(() => expect(release).toHaveBeenCalledWith("s1", expect.any(Number)));
});

it("hides recovery of someone else's session from a non-admin", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ state: "recovery_required", command: null, owned: false,
    can_recover: false, can_release_unrestored: false }) }));
  render(<VnaBench canEdit />);
  expect(await screen.findByText(/ВАЦ не выполнил шаг/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Прервать сеанс и вернуть прибор в состояние до сеанса" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Закрыть без восстановления" })).not.toBeInTheDocument();
});

it("names the recovery button when the server refuses a stuck session", () => {
  expect(refusalText({ code: "recovery_required", message: "x" })).toContain("«Повторить»");
  expect(refusalText({ code: "recovery_required", message: "x" })).not.toContain("«Восстановить»");
});

it("polls the state while the agent runs a command and offers to abort it", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({
    command: { label: "калибровка АКМ", state: "running", since: "2026-11-19T14:30:00+01:00" },
    steps: [step("calibration", "running")],
  }) }));
  const abort = vi.spyOn(vnaBenchApi, "abort").mockResolvedValue(state({ session: session() }));
  render(<VnaBench canEdit />);
  expect(await screen.findByText("Выполняется: калибровка АКМ, с 14:30")).toBeInTheDocument();
  await act(async () => { await vi.advanceTimersByTimeAsync(2100); });
  await waitFor(() => expect(read.mock.calls.length).toBeGreaterThanOrEqual(2));
  fireEvent.click(screen.getByRole("button", { name: "Прервать" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Прервать сеанс?" })).getByRole("button", { name: "Не прерывать" }));
  expect(abort).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Прервать" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Прервать сеанс?" })).getByRole("button", { name: "Прервать сеанс" }));
  await waitFor(() => expect(abort).toHaveBeenCalledWith("s1", 3, false));
  const calls = read.mock.calls.length;
  await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
  expect(read.mock.calls.length).toBe(calls);
});

it("shows a stopped session that waits for the switched-off VNA instead of a calibration timer", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({
    device: { ...state().device, vna_online: false },
    session: session({ state: "aborting", command: { label: "остановка", state: "queued", since: "2026-12-03T15:12:00+01:00" },
      steps: [step("calibration", "running")], vna_wait: "Прерывание ждёт ВАЦ 26030095: прибор не подключён" }),
  }));
  render(<VnaBench canEdit />);
  expect(await screen.findByText("Прерывание ждёт ВАЦ 26030095: прибор не подключён, с 15:12. Включите ВАЦ и S2VNA — "
    + "агент вернёт настройки прибора и закроет сеанс сам.")).toBeInTheDocument();
  expect(screen.queryByText(/Калибровка АКМ:/)).not.toBeInTheDocument();
  expect(screen.queryByText("Идёт калибровка АКМ.")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Прервать" })).not.toBeInTheDocument();
});

it("shows a close that waits for the switched-off VNA (07.12.2026) and keeps «Прервать» for it", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({
    device: { ...state().device, vna_online: false },
    session: session({ state: "releasing", command: { label: "закрытие сеанса", state: "queued", since: "2026-12-07T18:40:00+01:00" },
      vna_wait: "Закрытие сеанса ждёт ВАЦ 26030095: прибор не подключён" }),
  }));
  render(<VnaBench canEdit />);
  expect(await screen.findByText("Закрытие сеанса ждёт ВАЦ 26030095: прибор не подключён, с 18:40. Включите ВАЦ и S2VNA — "
    + "агент закроет сеанс сам.")).toBeInTheDocument();
  expect(screen.queryByText(/ждёт агента/)).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Прервать" })).toBeInTheDocument();
});

// «Закрыть без ВАЦ» (04.12.2026): остановленный сеанс ждёт выключенный ВАЦ — администратор закрывает его без прибора.
const stopped = (extra: Partial<VnaBenchSession> = {}) => state({
  device: { ...state().device, vna_online: false },
  session: session({ state: "aborting", owned: false, can_recover: true,
    command: { label: "остановка", state: "queued", since: "2026-12-03T15:12:00+01:00" },
    vna_wait: "Прерывание ждёт ВАЦ 26030095: прибор не подключён", ...extra }),
});

it("offers an administrator «Закрыть без ВАЦ» on the stopped-session banner, with a confirm", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(stopped({ can_close_without_vna: true, close_without_vna_reason: null }));
  const closeWithoutVna = vi.spyOn(vnaBenchApi, "closeWithoutVna").mockResolvedValue(state({ session: null }));
  render(<VnaBench canEdit />);
  expect(await screen.findByText(/Прерывание ждёт ВАЦ 26030095: прибор не подключён, с 15:12/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть без ВАЦ" }));
  expect(await screen.findByRole("dialog", { name: "Закрыть сеанс без ВАЦ?" })).toHaveTextContent("Сеанс будет закрыт без возврата настроек прибора. Настройки вернутся автоматически, "
    + "когда ВАЦ снова подключат; до этого новый сеанс на этом приборе не откроется.");
  await answer("Закрыть сеанс без ВАЦ?");
  expect(closeWithoutVna).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть без ВАЦ" }));
  await answer("Закрыть сеанс без ВАЦ?", "Закрыть без ВАЦ");
  await waitFor(() => expect(closeWithoutVna).toHaveBeenCalledWith("s1", 3));
});

it("shows an administrator why «Закрыть без ВАЦ» is not available yet, and nothing to others", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(stopped({ can_close_without_vna: false,
    close_without_vna_reason: "ВАЦ пропал меньше 10 минут назад — закрыть без ВАЦ можно после 03.12 15:22" }));
  const { unmount } = render(<VnaBench canEdit />);
  expect(await screen.findByText(/закрыть без ВАЦ можно после 03.12 15:22/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Закрыть без ВАЦ" })).not.toBeInTheDocument();
  unmount();
  // Не администратор: сервер не даёт ни флага, ни причины — на баннере только ожидание ВАЦ.
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(stopped({ can_close_without_vna: false, close_without_vna_reason: null }));
  render(<VnaBench canEdit />);
  expect(await screen.findByText(/Прерывание ждёт ВАЦ 26030095: прибор не подключён, с 15:12/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Закрыть без ВАЦ" })).not.toBeInTheDocument();
  expect(screen.queryByText(/закрыть без ВАЦ можно/)).not.toBeInTheDocument();
});

it("keeps the instrument fenced after «Закрыть без ВАЦ» and lets an administrator waive a lost backup", async () => {
  const fence = { session_id: "s0", version: 7, closed_at: "2026-12-03T15:31:00+01:00", closed_by: "Артемий", pc: "ОТК-121",
    note: "ждёт восстановления настроек прошлого сеанса", can_waive_restore: true };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null, restore_fence: fence }));
  const waive = vi.spyOn(vnaBenchApi, "waiveRestore").mockResolvedValue(state({ session: null, restore_fence: null }));
  const { unmount } = render(<VnaBench canEdit />);
  expect(await screen.findByText(/ВАЦ ждёт восстановления настроек прошлого сеанса: сеанс закрыт без ВАЦ 03.12 15:31 \(Артемий\)/))
    .toBeInTheDocument();
  expect(screen.getByText(/когда ВАЦ подключат к ПК ОТК-121/)).toBeInTheDocument();
  expect(screen.getByText(/ПК ОТК-121 занят управлением ВАЦ — сканы на нём ждут\./)).toBeInTheDocument();
  const label = "Резервная копия настроек утеряна — снять блокировку (проверьте настройки ВАЦ вручную)";
  fireEvent.click(screen.getByRole("button", { name: label }));
  await answer("Снять блокировку без возврата настроек?");
  expect(waive).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: label }));
  await answer("Снять блокировку без возврата настроек?", "Снять блокировку");
  await waitFor(() => expect(waive).toHaveBeenCalledWith("s0", 7));
  unmount();
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null, restore_fence: { ...fence, can_waive_restore: false } }));
  render(<VnaBench canEdit />);
  expect(await screen.findByText(/ВАЦ ждёт восстановления настроек прошлого сеанса/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: label })).not.toBeInTheDocument();
});

it("lists the weekly and monthly checks with due dates and guides a monthly check by the server's phases", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, checks: [{
    id: "c1", version: 2, kind: "monthly", status: "running", result_text: null, refusal: null, started_at: "2026-11-19T15:00:00+01:00", finished_at: null,
    phases: [
      { key: "load_p1", label: "Нагрузка (LOAD), порт 1", status: "passed", connection_no: 1, connections_total: 3, result_text: "0,42 допуска" },
      { key: "load_p1", label: "Нагрузка (LOAD), порт 1", status: "pending", connection_no: 2, connections_total: 3, result_text: null },
    ],
  }] }) }));
  const next = vi.spyOn(vnaBenchApi, "checkNext").mockResolvedValue(state());
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Проверки ВАЦ (неделя, месяц)" }));
  const list = within(await screen.findByRole("dialog", { name: "Проверки ВАЦ" })).getByRole("table", { name: "Проверки ВАЦ" });
  expect(within(list).queryByText("Шевеление кабелей")).toBeNull();
  expect(within(list).getAllByRole("button", { name: "Начать" })).toHaveLength(1);   // у идущей вместо второго «Начать» — где она сейчас
  expect(within(list).getByText("идёт: шаг 2 из 2")).toBeInTheDocument();
  expect(within(list).getByText("Еженедельная — контрольный переход")).toBeInTheDocument();
  expect(within(list).getByText("Ежемесячная — меры 6650F27")).toBeInTheDocument();
  expect(within(list).getByText("до 23.11")).toBeInTheDocument();
  expect(screen.getByText("Наверните меру LOAD из набора 6650F27 на кабель порта 1 и затяните ключом. Подключение 2 из 3 — отключите, поверните меру на 120° и подключите снова."))
    .toBeInTheDocument();
  within(list).getAllByRole("button", { name: "Начать" }).forEach((button) => expect(button).toBeDisabled());
  fireEvent.click(screen.getByRole("button", { name: "Измерить" }));
  await waitFor(() => expect(next).toHaveBeenCalledWith("s1", "c1", 2));
});

it("says which card stopped a monthly check instead of waiting for the kit forever", async () => {
  const message = "Порт 2: у ВО.091 разъём N, меры 6650F27 — 3,5 мм, к нему они не подходят. Исправьте карточку или закройте сеанс";
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, checks: [{
    id: "c1", version: 9, kind: "monthly", status: "refused", result_text: null, refusal: { code: "kit_choice", message }, phases: [],
    started_at: "2026-12-23T10:00:00+01:00", finished_at: null }] }) }));
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Проверки ВАЦ (неделя, месяц)" }));
  const work = within(await screen.findByRole("dialog", { name: "Проверки ВАЦ" })).getByRole("group", { name: "Ежемесячная проверка" });
  expect(within(work).getByRole("alert")).toHaveTextContent(message);
  expect(screen.queryByText(/читает описания мер|Читаем описания мер/)).not.toBeInTheDocument();
});

const monthlyPhase = (no: number, status: "failed" | "pending") => ({ key: "short_p1", label: "КЗ розетка, 6650F27-DF, порт 1", piece: "КЗ розетка", mark: "6650F27-DF", torque: "0,9 Н·м",
  again: false, status, connection_no: no, connections_total: 3, result_text: null, share: status === "failed" ? 1.31 : null, worst: null });
const monthlyCheck = (extra: object) => ({ id: "c1", version: 3, kind: "monthly" as const, status: "pending" as const, result_text: null, refusal: null, started_at: "2026-12-23T10:00:00+01:00",
  finished_at: null, phases: [1, 2, 3].map((no) => monthlyPhase(no, "failed")), ...extra });
const canRepeat = { can_repeat: { measure: "short_p1", places: ["short_p1"], label: "КЗ розетка, 6650F27-DF, порт 1" }, repeated: null };

it("a failed monthly check is opened from the notice, and a refused repeat is said in the window itself, with the reason kept", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ due: [{ kind: "monthly", due_at: null, last_at: "2026-12-23T10:20:00+01:00", status: "failed" }],
    session: session({ steps: allPassed, checks: [monthlyCheck({ status: "failed", finished_at: "2026-12-23T10:20:00+01:00", ...canRepeat })] }) }));
  const repeat = vi.spyOn(vnaBenchApi, "repeatMeasure").mockRejectedValue(new ApiError("Вне допуска две меры", 409, { code: "repeat_refused", message: "Вне допуска две меры" }));
  render(<VnaBench canEdit />);
  expect(await screen.findByText("Замеры остановлены")).toBeInTheDocument();   // не «Стенд готов»
  fireEvent.click(screen.getByRole("button", { name: "Проверить ВАЦ" }));
  const dialog = screen.getByRole("dialog", { name: "Проверки ВАЦ" });
  within(dialog).getAllByRole("button", { name: "Начать" }).forEach((button) => expect(button).toBeEnabled());   // новая проверка вместо повтора — можно
  fireEvent.click(within(dialog).getByRole("button", { name: "Повторить меру…" }));
  fireEvent.click(within(dialog).getByRole("button", { name: "Загрязнение" }));
  fireEvent.click(within(dialog).getByRole("button", { name: "Повторить меру" }));
  await waitFor(() => expect(repeat).toHaveBeenCalledWith("s1", "c1", 3, "short_p1", "Загрязнение соединителей"));
  expect(await within(dialog).findByText("Вне допуска две меры")).toBeInTheDocument();
  expect(screen.getAllByText("Вне допуска две меры")).toHaveLength(1);   // не второй раз под окном
  expect(within(dialog).getByRole("textbox", { name: "Причина повтора" })).toHaveValue("Загрязнение соединителей");
});

it("a new check is begun instead of the one the question was about: gone on with in another window meanwhile, it is asked about anew", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const middle = (version: number, more = 0) => state({ session: session({ version, steps: allPassed, checks: [monthlyCheck({ version, phases: [...[1, 2, 3].map((no) => monthlyPhase(no, "failed")),
    ...[1, 2, 3].map((no) => ({ ...monthlyPhase(no, "pending"), key: "load_p1", ...(no <= more && { status: "passed" as const, share: 0.4 }) }))], ...(!more && canRepeat) })] }) });
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(middle(3));
  const start = vi.spyOn(vnaBenchApi, "startCheck").mockResolvedValue(middle(9));
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Продолжить проверку ВАЦ" }));
  const list = within(await screen.findByRole("dialog", { name: "Проверки ВАЦ" })).getByRole("table", { name: "Проверки ВАЦ" });
  expect(within(list).getAllByRole("button").map((button) => [button.textContent, button.hasAttribute("disabled")])).toEqual([["Начать", true], ["Начать заново…", false]]);
  fireEvent.click(within(list).getByRole("button", { name: "Начать заново…" }));
  const question = await screen.findByRole("dialog", { name: "Провести проверку заново?" });
  expect(question).toHaveTextContent(/Всё снятое — 3\sподключения из 6 — в новую проверку не войдёт\. Вне допуска: КЗ розетка, 6650F27-DF, порт 1/);
  fireEvent.click(within(question).getByRole("button", { name: "Отмена" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Провести проверку заново?" })).toBeNull());
  expect(start).not.toHaveBeenCalled();
  fireEvent.click(within(list).getByRole("button", { name: "Начать заново…" }));
  read.mockResolvedValue(middle(5, 1));   // пока отвечали, в другом окне сняли ещё одно подключение
  const before = read.mock.calls.length;
  await act(async () => { await vi.advanceTimersByTimeAsync(10_500); });
  expect(read.mock.calls.length).toBeGreaterThan(before);
  start.mockRejectedValueOnce(new ApiError("stale", 409, { code: "stale", message: "Состояние уже изменилось" }));
  const scrolled = vi.fn();
  Object.defineProperty(Element.prototype, "scrollIntoView", { configurable: true, value: scrolled });
  onTestFinished(() => { Reflect.deleteProperty(Element.prototype, "scrollIntoView"); });
  fireEvent.click(await screen.findByRole("button", { name: "Начать заново" }));
  await waitFor(() => expect(start).toHaveBeenCalledWith("s1", 3, { kind: "monthly" }));   // согласие было о трёх подключениях: решает сервер
  const said = await screen.findByText("Состояние уже изменилось (другая вкладка или контролёр) — экран обновлён, повторите действие.");
  await waitFor(() => expect(scrolled.mock.contexts).toEqual([said]));   // кнопка — внизу окна, слова — вверху
  expect(start).toHaveBeenCalledTimes(1);
  await waitFor(() => expect(within(list).getByRole("button", { name: "Начать заново…" })).toBeEnabled());
  fireEvent.click(within(list).getByRole("button", { name: "Начать заново…" }));
  expect(await screen.findByRole("dialog", { name: "Провести проверку заново?" })).toHaveTextContent(/Всё снятое — 4\sподключения из 6 —/);
  fireEvent.click(screen.getByRole("button", { name: "Начать заново" }));
  await waitFor(() => expect(start).toHaveBeenLastCalledWith("s1", 5, { kind: "monthly" }));
});

it("an unfinished monthly check stopped by another run is not left silently either, whatever waits after it; during a sweep nothing is begun", async () => {
  const phases = [...[1, 2, 3].map((no) => monthlyPhase(no, "failed")), ...[1, 2, 3].map((no) => ({ ...monthlyPhase(no, "pending"), key: "load_p1" }))];
  const weekly = (status: "passed" | "pending" | "running") => ({ id: "w1", version: 3, kind: "weekly" as const, status, result_text: null, refusal: null, started_at: "2026-12-23T10:30:00+01:00",
    finished_at: status === "passed" ? "2026-12-23T10:31:00+01:00" : null, phases: [{ key: "si009", label: "Контрольная мера СИ.009", status, connection_no: null, connections_total: null, result_text: null }] });
  const stopped = monthlyCheck({ status: "refused", refusal: { code: "stopped", message: "Прервано" }, phases, ...canRepeat });
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, checks: [stopped, weekly("passed")] }) }));
  const start = vi.spyOn(vnaBenchApi, "startCheck").mockResolvedValue(state());
  const first = render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Проверки ВАЦ (неделя, месяц)" }));
  fireEvent.click(await screen.findByRole("button", { name: "Начать заново…" }));
  expect(await screen.findByRole("dialog", { name: "Провести проверку заново?" })).toBeInTheDocument();
  expect(start).not.toHaveBeenCalled();
  first.unmount();
  // На экране — непройденная еженедельная; ежемесячная, которую она заслонила, без вопроса тоже не пропадает.
  const failed = { ...weekly("passed"), mode: "compare" as const, number: "ВО.004", approved: null, limits_note: "", status: "failed" as const };
  read.mockResolvedValue(state({ due: [{ kind: "weekly", due_at: null, last_at: "2026-12-23T10:31:00+01:00", status: "failed" }], session: session({ steps: allPassed, checks: [stopped, failed] }) }));
  const second = render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Проверки ВАЦ (неделя, месяц)" }));
  expect(await screen.findByRole("group", { name: "Еженедельная проверка" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Начать заново…" }));
  expect(await screen.findByRole("dialog", { name: "Провести проверку заново?" })).toBeInTheDocument();
  expect(start).not.toHaveBeenCalled();
  second.unmount();
  for (const [now, keys] of [["pending", ["Начать заново…", "Начать заново…"]], ["running", ["Начать -"]]] as const) {
    read.mockResolvedValue(state({ session: session({ steps: allPassed, checks: [stopped, weekly(now)] }) }));
    const view = render(<VnaBench canEdit />);
    expect(listKeys((await openChecks()).table)).toEqual(keys);
    view.unmount();
  }
});

it("a label scanned over the checks presses nothing: no connection is taken that nobody has made", async () => {
  const pending = state({ session: session({ steps: allPassed, checks: [monthlyCheck({ phases: [1, 2, 3].map((no) => monthlyPhase(no, "pending")) })] }) });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(pending);
  const next = vi.spyOn(vnaBenchApi, "checkNext").mockResolvedValue(pending);
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Продолжить проверку ВАЦ" }));
  const dialog = await screen.findByRole("dialog", { name: "Проверки ВАЦ" }), key = () => within(dialog).getByRole("button", { name: "Измерить" });
  key().focus();
  fireEvent.click(key());
  await waitFor(() => expect(next).toHaveBeenCalledTimes(1));
  await waitFor(() => expect(key()).toBeEnabled());   // развёртка кончилась: клавиша та же и снова живая
  expect(key()).not.toHaveFocus();
  for (const focused of [key(), within(dialog).getByRole("button", { name: "Закрыть" })]) {
    focused.focus();
    for (const letter of "FRX.831K.KB2.3") fireEvent.keyDown(focused, { key: letter });
    expect(fireEvent.keyDown(focused, { key: "Enter" })).toBe(false);   // Enter сканера не нажал ни «Измерить», ни «×»
    expect(within(dialog).getByText("Скан не принят: закройте окно проверок и отсканируйте ещё раз.")).toBeInTheDocument();
    fireEvent.pointerDown(focused);
  }
  expect(next).toHaveBeenCalledTimes(1);
});

it("two windows: the second repeat answers an old screen — said in the window, the state is read again, the reason stays", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, checks: [monthlyCheck({ ...canRepeat, status: "failed", finished_at: "2026-12-23T10:20:00+01:00" })] }) }));
  const repeat = vi.spyOn(vnaBenchApi, "repeatMeasure").mockRejectedValue(new ApiError("stale", 409, { code: "stale", message: "Состояние уже изменилось" }));
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Проверки ВАЦ (неделя, месяц)" }));
  const dialog = await screen.findByRole("dialog", { name: "Проверки ВАЦ" });
  fireEvent.click(within(dialog).getByRole("button", { name: "Повторить меру…" }));
  fireEvent.click(within(dialog).getByRole("button", { name: "Затяжка" }));
  const before = read.mock.calls.length;
  fireEvent.click(within(dialog).getByRole("button", { name: "Повторить меру" }));
  expect(await within(dialog).findByText("Состояние уже изменилось (другая вкладка или контролёр) — экран обновлён, повторите действие.")).toBeInTheDocument();
  await waitFor(() => expect(read.mock.calls.length).toBeGreaterThan(before));
  expect(repeat).toHaveBeenCalledTimes(1);   // само ничего не повторяет: решает человек, увидев новое
  expect(within(dialog).getByRole("textbox", { name: "Причина повтора" })).toHaveValue("Момент затяжки не соответствует");
});

it("an answer without the pieces (a server before 23.12.2026) still says in the list why its monthly check stopped", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, checks: [monthlyCheck({ status: "refused", refusal: { code: "stopped", message: "Прервано — начат следующий объект" },
    phases: [{ key: "load_p1", label: "Нагрузка (LOAD), порт 1", status: "pending", connection_no: 1, connections_total: 3, result_text: null }] })] }) }));
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Проверки ВАЦ (неделя, месяц)" }));
  const list = within(await screen.findByRole("dialog", { name: "Проверки ВАЦ" })).getByRole("table", { name: "Проверки ВАЦ" });
  expect(within(list).getByText("Прервано — начат следующий объект или проверка.")).toBeInTheDocument();
  expect(screen.queryByRole("group", { name: "Ежемесячная проверка" })).toBeNull();
});

it("a check that waits for a piece leads back to its window: nothing is running", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, checks: [monthlyCheck({ phases: [1, 2, 3].map((no) => monthlyPhase(no, "pending")) })] }) }));
  render(<VnaBench canEdit />);
  expect(await screen.findByText("Проверка ВАЦ ждёт")).toBeInTheDocument();
  expect(screen.queryByText("Выполняется…")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Продолжить проверку ВАЦ" }));
  const dialog = await screen.findByRole("dialog", { name: "Проверки ВАЦ" });
  expect(within(dialog).getByRole("heading", { name: "КЗ розетка на порт 1" })).toBeInTheDocument();
  within(dialog).getAllByRole("button", { name: "Начать" }).forEach((button) => expect(button).toBeDisabled());
});

it("starts a check by kind", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed }) }));
  const start = vi.spyOn(vnaBenchApi, "startCheck").mockResolvedValue(state());
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Проверки ВАЦ (неделя, месяц)" }));
  fireEvent.click(within(screen.getByRole("table", { name: "Проверки ВАЦ" })).getAllByRole("button", { name: "Начать" })[0]);
  await waitFor(() => expect(start).toHaveBeenCalledWith("s1", 3, { kind: "weekly" }));
});

const control = (extra: Partial<VnaBenchControl> = {}): VnaBenchControl => ({ instrument_id: "v1", applicable: true, limits_note: "Пределы предварительные — до сверки на стенде", curve: null, waiting: null,
  adapter: { appointment: "a1", version: 1, id: "i4", number: "ВО.004", name: "Переход", serial_number: "N0A104", appointed_at: "2026-12-16T10:00:00+01:00", appointed_by: "Орлов", reason: "лучший", problems: [] },
  appoint: null, approve: null, history: [], compare_problem: "", reference_problem: "", ...extra });
const openChecks = async () => {
  fireEvent.click(await screen.findByRole("button", { name: "Проверки ВАЦ (неделя, месяц)" }));
  const table = screen.getByRole("table", { name: "Проверки ВАЦ" });
  return { table, row: (name: RegExp) => within(table).getByText(name).closest("tr")! };
};

it("the weekly check goes by the appointed adapter, and its curve is measured from its own row", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed }) }));
  vi.spyOn(vnaControlApi, "bench").mockResolvedValue(control({ compare_problem: "У контрольного перехода ВО.004 нет эталонной кривой — снимите её" }));
  const start = vi.spyOn(vnaBenchApi, "startCheck").mockResolvedValue(state());
  render(<VnaBench canEdit />);
  const { row } = await openChecks();
  await waitFor(() => expect(row(/^Еженедельная — контрольный переход ВО\.004$/)).toHaveTextContent("У контрольного перехода ВО.004 нет эталонной кривой — снимите её."));   // до нажатия
  expect(row(/^Еженедельная/)).toHaveTextContent("не больше погрешности ВАЦ. Пределы предварительные — до сверки на стенде.");
  expect(row(/^Ежемесячная/)).toHaveTextContent("три подключения с поворотом на 120°. Пределы предварительные — до сверки на стенде.");
  expect(within(row(/^Еженедельная/)).getByRole("button", { name: "Начать" })).toBeDisabled();
  expect(within(row(/^Ежемесячная/)).getByRole("button", { name: "Начать" })).toBeEnabled();
  expect(row(/^Эталонная кривая — переход ВО\.004$/)).toHaveTextContent("ещё не снята");
  fireEvent.click(within(row(/^Эталонная кривая/)).getByRole("button", { name: "Снять кривую" }));
  await waitFor(() => expect(start).toHaveBeenCalledWith("s1", 3, { kind: "weekly", mode: "reference" }));
});

it("the row of the curve says what is in force and what waits, and why a new one cannot be begun", async () => {
  const curve = { id: "k1", approved_at: "2026-12-16T14:00:00+01:00", approved_by: "Орлов", reason: "первая", measured_at: "2026-12-15T23:30:00Z", measured_by: "Петрова", ports: [], file: { id: "f1", name: "x.s2p" },
    vswr_dev: 0, vswr_limit: 1, s21_dev_db: 0, s21_limit_db: 1 };
  const waiting = { series: "c1", measured_at: "2026-12-23T12:00:00+01:00", measured_by: "Петрова", second: curve, third: curve, change: null, problem: "" };
  const measured = { id: "c1", version: 9, kind: "reference" as const, mode: "reference" as const, number: "ВО.004", approved: true, status: "passed" as const, result_text: "кривая снята и утверждена", refusal: null,
    started_at: "2026-12-23T12:00:00+01:00", finished_at: "2026-12-23T12:06:00+01:00", phases: [] };
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, checks: [measured] }) }));
  const bench = vi.spyOn(vnaControlApi, "bench").mockResolvedValue(control({ curve, reference_problem: "Эталонную кривую снять нельзя: ежемесячная проверка ВАЦ мерами 6650F27 просрочена" }));
  const first = render(<VnaBench canEdit />);
  const { row } = await openChecks();
  await waitFor(() => expect(row(/^Эталонная кривая/)).toHaveTextContent("от 16.12.2026"));   // день цеха, а не UTC
  expect(row(/^Эталонная кривая/)).toHaveTextContent("Эталонную кривую снять нельзя: ежемесячная проверка ВАЦ мерами 6650F27 просрочена.");
  expect(within(row(/^Эталонная кривая/)).getByRole("button")).toBeDisabled();
  expect(row(/^Эталонная кривая/)).toHaveTextContent("кривая снята и утверждена");
  expect(within(row(/^Эталонная кривая/)).queryByText("Годен")).toBeNull();
  expect(within(row(/^Еженедельная/)).queryByText("кривая снята и утверждена")).toBeNull();   // снятая кривая — не проверка
  expect(within(row(/^Еженедельная/)).getByRole("button", { name: "Начать" })).toBeEnabled();
  first.unmount();
  read.mockResolvedValue(state({ session: session({ steps: allPassed, checks: [{ ...measured, approved: false }] }) }));
  bench.mockResolvedValue(control({ curve, waiting }));
  render(<VnaBench canEdit />);
  const again = await openChecks();
  await waitFor(() => expect(again.row(/^Эталонная кривая/)).toHaveTextContent("ждёт утверждения"));
  expect(screen.getByRole("heading", { name: "Кривая снята — ждёт утверждения" })).toBeInTheDocument();
  expect(screen.getByText(/карточка ВАЦ СИ\.002, «Контрольный переход»/)).toBeInTheDocument();
});

/** Съёмка новой кривой, в которой снято `made` подключений из трёх. */
const taking = (made: number, extra: Partial<VnaBenchCheck> = {}): VnaBenchCheck => ({ id: "c1", version: 4, kind: "reference", mode: "reference", number: "ВО.004", approved: null, status: "pending", result_text: null,
  refusal: null, holds: made ? "Идёт съёмка эталонной кривой: сначала закончите её" : null, started_at: "2026-12-23T12:00:00+01:00", finished_at: null,
  phases: [1, 2, 3].map((no) => ({ key: "si009", label: "Контрольный переход ВО.004", status: no <= made ? "passed" as const : "pending" as const, connection_no: no, connections_total: 3, result_text: null })), ...extra });
const withChecks = (...checks: VnaBenchCheck[]) => state({ session: session({ version: 4, steps: allPassed, checks }) });
const listKeys = (table: HTMLElement) => within(table).getAllByRole("button").map((button) => `${button.textContent}${(button as HTMLButtonElement).disabled ? " -" : ""}`);

it("a reference curve begun by mistake locks nothing: a check is begun after one question, and why the weekly one cannot be is said", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(withChecks(taking(0)));
  vi.spyOn(vnaControlApi, "bench").mockResolvedValue(control({ compare_problem: "У контрольного перехода ВО.004 нет эталонной кривой — снимите её" }));
  const start = vi.spyOn(vnaBenchApi, "startCheck").mockResolvedValue(state());
  render(<VnaBench canEdit />);
  const { table, row } = await openChecks();
  expect(screen.getByRole("heading", { name: "Контрольный переход ВО.004 между портами 1 и 2" })).toBeInTheDocument();
  await waitFor(() => expect(row(/^Еженедельная — контрольный переход ВО\.004$/)).toHaveTextContent("нет эталонной кривой — снимите её."));
  expect(listKeys(table)).toEqual(["Начать… -", "Начать…", "Начать заново…"]);   // второй такой же не начинают
  expect(row(/^Эталонная кривая — переход/)).toHaveTextContent("идёт: подключение 1 из 3");
  fireEvent.click(within(row(/^Ежемесячная/)).getByRole("button"));
  const question = await screen.findByRole("dialog", { name: "Начать ежемесячную проверку?" });   // строка говорит «идёт» — молча её не бросают
  expect(question).toHaveTextContent("Съёмка эталонной кривой прервётся: в ней ещё ничего не снято. Калибровка останется.");
  expect(start).not.toHaveBeenCalled();
  fireEvent.click(within(question).getByRole("button", { name: "Начать проверку" }));
  await waitFor(() => expect(start).toHaveBeenCalledExactlyOnceWith("s1", 4, { kind: "monthly" }));
});

const HOLDS = (what: string) => ({ holds: `Идёт ${what}: сначала закончите её`, status: "refused" as const, refusal: { code: "refused", message: "Замер не снят: ВАЦ не выполнил шаг" } });
it.each([["a new curve", () => taking(0, HOLDS("съёмка эталонной кривой")), "Съёмка эталонной кривой",
  [[/^Еженедельная/, "Начать…", "Начать еженедельную проверку?", "Начать проверку", { kind: "weekly" }], [/^Ежемесячная/, "Начать…", "Начать ежемесячную проверку?", "Начать проверку", { kind: "monthly" }]]],
["a weekly check", () => ({ ...taking(0, HOLDS("еженедельная проверка ВАЦ")), id: "w1", kind: "weekly", mode: "compare", phases: [{ ...taking(0).phases[0], connection_no: null, connections_total: null }] }), "Еженедельная проверка",
  [[/^Ежемесячная/, "Начать…", "Начать ежемесячную проверку?", "Начать проверку", { kind: "monthly" }], [/^Эталонная кривая — переход/, "Снять кривую…", "Снять эталонную кривую?", "Снять кривую", { kind: "weekly", mode: "reference" }]]],
] as [string, () => VnaBenchCheck, string, [RegExp, string, string, string, object][]][])("%s that has begun is never dropped silently, though the only sweep of it was lost", async (_, begun, what, presses) => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(withChecks(begun()));
  vi.spyOn(vnaControlApi, "bench").mockResolvedValue(control());
  const start = vi.spyOn(vnaBenchApi, "startCheck").mockResolvedValue(withChecks(begun()));
  render(<VnaBench canEdit />);
  const { row } = await openChecks();
  await waitFor(() => expect(row(/^Эталонная кривая — переход/)).toBeInTheDocument());
  for (const [of, label, title, action, body] of presses) {
    start.mockClear();
    const key = within(row(of)).getByRole("button", { name: label });   // многоточие: сначала спросит
    fireEvent.click(key);
    const question = await screen.findByRole("dialog", { name: title });
    expect(question).toHaveTextContent(`${what} прервётся: в ней ещё ничего не снято. Калибровка останется.`);
    fireEvent.click(within(question).getByRole("button", { name: "Отмена" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: title })).toBeNull());
    expect(start).not.toHaveBeenCalled();
    fireEvent.click(key);
    fireEvent.click(within(await screen.findByRole("dialog", { name: title })).getByRole("button", { name: action }));
    await waitFor(() => expect(start).toHaveBeenCalledExactlyOnceWith("s1", 4, body));
    await waitFor(() => expect(key).toBeEnabled());
  }
});

it("a curve just begun, and the connectors of the stand are others now: what the refusal advises is there to press", async () => {
  const other = "Разъёмы стенда изменились после начала съёмки: порт 2: кривая снята на SMA вилка, штырь, сейчас 3,5 мм вилка, штырь. Верните прежние или снимите кривую заново";
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(withChecks(taking(0)));
  vi.spyOn(vnaControlApi, "bench").mockResolvedValue(control({ compare_problem: "У контрольного перехода ВО.004 нет эталонной кривой — снимите её" }));
  vi.spyOn(vnaBenchApi, "checkNext").mockRejectedValue(new ApiError(other, 409, { code: "other_planes", message: other }));
  const start = vi.spyOn(vnaBenchApi, "startCheck").mockResolvedValue(withChecks(taking(0, { status: "refused" }), taking(0, { id: "c2" })));
  render(<VnaBench canEdit />);
  const { row } = await openChecks(), dialog = within(screen.getByRole("dialog", { name: "Проверки ВАЦ" }));
  await waitFor(() => expect(row(/^Эталонная кривая — переход/)).toBeInTheDocument());
  fireEvent.click(dialog.getByRole("button", { name: "Измерить" }));
  expect(await dialog.findByText(other)).toBeInTheDocument();
  const anew = within(row(/^Эталонная кривая/)).getByRole("button", { name: "Начать заново…" });
  await waitFor(() => expect(anew).toBeEnabled());
  fireEvent.click(anew);
  const question = await screen.findByRole("dialog", { name: "Снять кривую заново?" });
  expect(question).toHaveTextContent("Съёмка начнётся с первого подключения. Калибровка останется.");   // терять нечего — но это та же съёмка, а не вторая
  expect(start).not.toHaveBeenCalled();
  fireEvent.click(within(question).getByRole("button", { name: "Начать заново" }));
  await waitFor(() => expect(start).toHaveBeenCalledExactlyOnceWith("s1", 4, { kind: "weekly", mode: "reference" }));
});

it("a weekly check the stand no longer fits locks nothing either: the new curve its refusal advises is begun after one question", async () => {
  const other = "Эталонная кривая к этому стенду не подходит: порт 2: кривая снята на SMA вилка, штырь, сейчас 3,5 мм вилка, штырь. Верните прежние разъёмы или снимите новую кривую";
  const waits: VnaBenchCheck = { ...taking(0), id: "w1", kind: "weekly", mode: "compare", phases: [{ ...taking(0).phases[0], connection_no: null, connections_total: null }] };
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(withChecks(waits));
  vi.spyOn(vnaControlApi, "bench").mockResolvedValue(control({ compare_problem: other }));
  const start = vi.spyOn(vnaBenchApi, "startCheck").mockResolvedValue(withChecks(waits));
  const first = render(<VnaBench canEdit />);
  const { table, row } = await openChecks();
  await waitFor(() => expect(row(/^Еженедельная — контрольный переход ВО\.004$/)).toHaveTextContent(`${other}.`));   // до «Измерить», которому сервер откажет теми же словами
  expect(listKeys(table)).toEqual(["Начать заново… -", "Начать…", "Снять кривую…"]);
  expect(row(/^Еженедельная/)).toHaveTextContent("идёт: подключение 1 из 1");
  fireEvent.click(within(row(/^Эталонная кривая — переход/)).getByRole("button"));
  const question = await screen.findByRole("dialog", { name: "Снять эталонную кривую?" });
  expect(question).toHaveTextContent("Еженедельная проверка прервётся: в ней ещё ничего не снято. Калибровка останется.");
  fireEvent.click(within(question).getByRole("button", { name: "Снять кривую" }));
  await waitFor(() => expect(start).toHaveBeenCalledExactlyOnceWith("s1", 4, { kind: "weekly", mode: "reference" }));
  first.unmount();
  read.mockResolvedValue(withChecks({ ...waits, status: "running" }));
  render(<VnaBench canEdit />);
  await waitFor(async () => expect(listKeys((await openChecks()).table)).toEqual(["Начать -", "Снять кривую -"]));   // во время развёртки у неё клавиши нет
});

it("a reference curve that has begun is taken again or left for a check, after the answer to what is lost", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(withChecks(taking(2)));
  vi.spyOn(vnaControlApi, "bench").mockResolvedValue(control());
  const start = vi.spyOn(vnaBenchApi, "startCheck").mockResolvedValue(withChecks(taking(2)));
  const first = render(<VnaBench canEdit />);
  const { table, row } = await openChecks();
  await waitFor(() => expect(listKeys(table)).toEqual(["Начать…", "Начать…", "Начать заново…"]));
  for (const [of, title, action, body] of [[/^Эталонная кривая/, "Снять кривую заново?", "Начать заново", { kind: "weekly", mode: "reference" }], [/^Еженедельная/, "Начать еженедельную проверку?", "Начать проверку", { kind: "weekly" }],
    [/^Ежемесячная/, "Начать ежемесячную проверку?", "Начать проверку", { kind: "monthly" }]] as const) {
    start.mockClear();
    fireEvent.click(within(row(of)).getByRole("button"));
    const question = await screen.findByRole("dialog", { name: title });
    expect(question).toHaveTextContent(/Снятое для эталонной кривой — 2\sподключения из 3 — в счёт не пойдёт\. Калибровка останется\./);
    fireEvent.click(within(question).getByRole("button", { name: "Отмена" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: title })).toBeNull());
    expect(start).not.toHaveBeenCalled();
    fireEvent.click(within(row(of)).getByRole("button"));
    fireEvent.click(within(await screen.findByRole("dialog", { name: title })).getByRole("button", { name: action }));
    await waitFor(() => expect(start).toHaveBeenCalledWith("s1", 4, body));
    await waitFor(() => expect(within(row(of)).getByRole("button")).toBeEnabled());
  }
  const block = within(screen.getByRole("group", { name: "Съёмка эталонной кривой" }));   // и там, где её снимают: на телефоне список далеко внизу
  fireEvent.click(block.getByRole("button", { name: "Начать заново…" }));
  expect(await screen.findByRole("dialog", { name: "Снять кривую заново?" })).toBeInTheDocument();
  first.unmount();
  // Прервали другим изделием — снятое ещё можно продолжить, и молча оно тоже не пропадает; идёт развёртка — ждут её конца.
  read.mockResolvedValue(withChecks(taking(1, { status: "refused", refusal: { code: "stopped", message: "Прервано" } })));
  const second = render(<VnaBench canEdit />);
  await waitFor(async () => expect(listKeys((await openChecks()).table)).toEqual(["Начать…", "Начать…", "Начать заново…"]));
  second.unmount();
  read.mockResolvedValue(withChecks(taking(1, { status: "running" })));
  render(<VnaBench canEdit />);
  await waitFor(async () => expect(listKeys((await openChecks()).table)).toEqual(["Начать -", "Начать -"]));
});

it("a monthly check begun over a reference curve names both when both are left, and an attempt left behind is not its result", async () => {
  const stopped = monthlyCheck({ status: "refused", refusal: { code: "stopped", message: "Прервано" }, phases: [...[1, 2, 3].map((no) => monthlyPhase(no, "failed")), ...[1, 2, 3].map((no) => ({ ...monthlyPhase(no, "pending"), key: "load_p1" }))] });
  const left = taking(2, { id: "c0", status: "refused", refusal: { code: "stopped", message: "Прервано" } });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(withChecks(stopped, left, taking(1)));
  vi.spyOn(vnaControlApi, "bench").mockResolvedValue(control());
  render(<VnaBench canEdit />);
  const { table, row } = await openChecks();
  await waitFor(() => expect(listKeys(table)).toEqual(["Начать…", "Начать заново…", "Начать заново…"]));
  expect(row(/^Эталонная кривая/)).not.toHaveTextContent("Прервано");   // брошенная попытка рядом с идущей
  fireEvent.click(within(row(/^Ежемесячная/)).getByRole("button"));
  expect(await screen.findByRole("dialog", { name: "Провести проверку заново?" })).toHaveTextContent(
    /Всё снятое — 3\sподключения из 6 — в новую проверку не войдёт\. Вне допуска: .*; это назовёт журнал новой проверки\. Снятое для эталонной кривой — 1\sподключение из 3 — в счёт не пойдёт\. Калибровка останется\./);
});

/** Ежемесячная держит стенд: первая мера на кабелях, а шаг её прервали. */
const heldMonthly = (extra: object = {}) => monthlyCheck({ id: "m1", status: "refused", refusal: { code: "stopped", message: "Прервано" }, holds: "Идёт ежемесячная проверка ВАЦ: сначала закончите её",
  phases: [1, 2, 3].map((no) => monthlyPhase(no, no === 1 ? "failed" : "pending")), ...extra });

it.each([["waits for the approval", () => taking(3, { status: "passed", finished_at: "2026-12-23T12:06:00+01:00", approved: false, holds: null, result_text: "кривая снята — ждёт утверждения" })],
  ["was only opened", () => taking(0)]] as [string, () => VnaBenchCheck][])("the main key opens the check that holds the stand, and it is gone on with there: the monthly one, though a new curve %s", async (_, curve) => {
  const now = withChecks(heldMonthly(), curve());
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(now);
  vi.spyOn(vnaControlApi, "bench").mockResolvedValue(control());
  const next = vi.spyOn(vnaBenchApi, "checkNext").mockResolvedValue(now);
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Продолжить проверку ВАЦ" }));
  const dialog = within(await screen.findByRole("dialog", { name: "Проверки ВАЦ" }));
  const work = within(dialog.getByRole("group", { name: "Ежемесячная проверка" }));   // открыта она, а не кривая: её меру и просят подключить
  expect(work.getByRole("heading", { name: "КЗ розетка на порт 1" })).toBeInTheDocument();
  expect(dialog.queryByRole("group", { name: "Съёмка эталонной кривой" })).toBeNull();
  await waitFor(() => expect(dialog.getByText(/^Эталонная кривая — переход/)).toBeInTheDocument());
  expect(dialog.getByText("идёт: шаг 2 из 3")).toBeInTheDocument();
  // Пока она держит стенд, других не начинают; её саму — только заново.
  const keys = listKeys(dialog.getByRole("table", { name: "Проверки ВАЦ" }));
  expect(keys.filter((key) => !key.endsWith(" -"))).toEqual(["Начать заново…"]);
  expect(dialog.getAllByText("Сначала закончите ежемесячную проверку.").length).toBeGreaterThan(0);   // выключенная клавиша говорит почему
  fireEvent.click(work.getByRole("button", { name: "Измерить" }));
  await waitFor(() => expect(next).toHaveBeenCalledExactlyOnceWith("s1", "m1", 3));
});

it("a weekly check whose only connection was lost is opened by the main key too, not an empty window", async () => {
  const weekly: VnaBenchCheck = { ...taking(0), id: "w1", kind: "weekly", mode: "compare", status: "refused", refusal: { code: "refused", message: "Замер не снят: ВАЦ не выполнил шаг" },
    holds: "Идёт еженедельная проверка ВАЦ: сначала закончите её", phases: [{ ...taking(0).phases[0], connection_no: null, connections_total: null }] };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(withChecks(weekly));
  vi.spyOn(vnaControlApi, "bench").mockResolvedValue(control());
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Продолжить проверку ВАЦ" }));
  const dialog = within(await screen.findByRole("dialog", { name: "Проверки ВАЦ" }));
  expect(within(dialog.getByRole("group", { name: "Еженедельная проверка" })).getByRole("button", { name: "Измерить" })).toBeEnabled();
});

it.each([["weekly", () => taking(0, { id: "w1", kind: "weekly", mode: "compare", phases: [{ ...taking(0).phases[0], connection_no: null, connections_total: null }] })],
  ["monthly", () => monthlyCheck({ version: 4, holds: null, on_cables: null, phases: [1, 2, 3].map((no) => monthlyPhase(no, "pending")) })], ["reference", () => taking(0)],
] as [string, () => VnaBenchCheck][])("a %s check opened by mistake: with an item chosen the main key measures it; with «Измерить» pressed in the check it leads there", async (_, opened) => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(withChecks(opened()));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si035] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  const measure = vi.spyOn(vnaBenchApi, "measure").mockResolvedValue(withChecks(opened())), keys = () => [...document.querySelectorAll(".vb-keys button")].map((key) => key.textContent);
  const first = render(<VnaBench canEdit />);
  await waitFor(() => expect(keys()).toEqual(["Продолжить проверку ВАЦ"]));   // ничего не выбрано
  await findObject("СИ.035");
  fireEvent.click(await screen.findByRole("button", { name: "Измерить" }));
  await waitFor(() => expect(measure).toHaveBeenCalledExactlyOnceWith("s1", 4, si035, plan));
  first.unmount();
  read.mockResolvedValue(withChecks({ ...opened(), holds: "Идёт проверка ВАЦ: сначала закончите её", on_cables: ON_CABLES }));
  render(<VnaBench canEdit />);
  await findObject("СИ.035");
  await waitFor(() => expect(keys()).toEqual(["Продолжить проверку ВАЦ"]));
  expect(screen.queryByRole("button", { name: "Измерить" })).toBeNull();
  expect(measure).toHaveBeenCalledTimes(1);
});

it("one line and one key lead to the checks, whatever state they are in", async () => {
  const due = [{ kind: "weekly" as const, due_at: null, last_at: null, status: "due" as const }], lost = { text: "ВАЦ не ответил вовремя. Нажмите «Повторить».", detail: null, go_on: true, name: "контрольный переход ВО.004",
    target: null, through: null, chain_token: null, capture: null, check_id: "c1", mode: "reference" as const };
  const read = vi.spyOn(vnaBenchApi, "state");
  for (const [checks, extra, keys, line] of [
    [[], {}, ["Проверить ВАЦ"], /^Еженедельная проверка ВАЦ ещё не выполнялась замеры не остановлены/],
    [[taking(0, { kind: "monthly", mode: undefined })], {}, ["Продолжить проверку ВАЦ"], /^Еженедельная проверка ВАЦ ещё не выполнялась замеры не остановлены$/],
    [[taking(1)], {}, ["Продолжить проверку ВАЦ"], /^Проверка ВАЦ начата: эталонная кривая, подключение 2 из 3 — изделия не измеряются$/],
    [[taking(1, { status: "refused" })], { state: "recovery_required", can_retry: true, failure: lost }, ["Повторить: контрольный переход ВО.004"], null],
  ] as [VnaBenchCheck[], Partial<VnaBenchSession>, string[], RegExp | null][]) {
    read.mockResolvedValue(state({ due, session: session({ steps: allPassed, checks, ...extra }) }));
    const { unmount } = render(<VnaBench canEdit />);
    await waitFor(() => expect(screen.getAllByRole("button").map((key) => key.textContent).filter((text) => /ВАЦ$|^Повторить|проверку/u.test(text ?? "") && !/экраны/u.test(text ?? ""))).toEqual(keys));
    const notice = document.querySelector(".vb-notice");
    if (line) expect(notice).toHaveTextContent(line); else expect(notice).toBeNull();
    unmount();
  }
});

/** Проверка кончилась, а её контрольный переход, может быть, ещё на кабелях. */
const LEFT = "Снимите ВО.004 с кабелей", ON_CABLES = { text: LEFT, press: "p1" };
const over = (extra: Partial<VnaBenchCheck> = {}): VnaBenchCheck => ({ ...taking(0), id: "w1", kind: "weekly", mode: "compare", status: "passed", finished_at: "2026-12-23T12:06:00+01:00", on_cables: ON_CABLES, phases: [], ...extra });
const DUE = [{ kind: "weekly" as const, due_at: null, last_at: null, status: "due" as const }];

it("what a check has left on the cables: one line over one key; the word goes with what the screen shows, and the next scan is of an item", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ due: DUE, session: session({ version: 7, steps: allPassed, checks: [over()] }) }));
  const free = state({ due: DUE, session: session({ version: 8, steps: allPassed, checks: [over({ on_cables: null })] }) });
  const said = vi.spyOn(vnaBenchApi, "pieceRemoved").mockImplementation(async () => { read.mockResolvedValue(free); return free; });
  render(<VnaBench canEdit />);
  const key = await screen.findByRole("button", { name: "Снято — к изделиям" });
  const main = () => [...document.querySelectorAll<HTMLButtonElement>(".vna-bench button.primary")].map((one) => one.textContent);
  expect([document.querySelector(".vb-lamp")!.textContent, document.querySelector(".vb-read")!.textContent, main()]).toEqual(["Кабели заняты", LEFT, ["Снято — к изделиям"]]);
  expect([document.querySelector(".vb-notice"), screen.queryByRole("button", { name: "Проверить ВАЦ" })]).toEqual([null, null]);   // срок проверки подождёт
  expect(document.activeElement).not.toBe(key);
  fireEvent.click(key);
  await waitFor(() => expect(said).toHaveBeenCalledExactlyOnceWith("s1", 7, "p1"));
  await waitFor(() => expect(screen.queryByText(LEFT)).toBeNull());
  expect(screen.getByRole("button", { name: "Проверить ВАЦ" })).toBeInTheDocument();
  expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "Скан этикетки или номер" }));
});

it("the word is only of a hand: a label scanned while the key has the focus gives none, and closing the checks does not leave the focus on it", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(withChecks({ ...over({ holds: "Идёт еженедельная проверка ВАЦ: сначала закончите её", status: "pending", finished_at: null }), phases: [{ ...taking(0).phases[0], connection_no: null, connections_total: null }] }));
  vi.spyOn(vnaControlApi, "bench").mockResolvedValue(control());
  const done = withChecks(over()), next = vi.spyOn(vnaBenchApi, "checkNext").mockImplementation(async () => { read.mockResolvedValue(done); return done; }), said = vi.spyOn(vnaBenchApi, "pieceRemoved").mockResolvedValue(done);
  render(<VnaBench canEdit />);
  const opener = await screen.findByRole("button", { name: "Продолжить проверку ВАЦ" });
  opener.focus();
  fireEvent.click(opener);
  const dialog = within(await screen.findByRole("dialog", { name: "Проверки ВАЦ" }));
  fireEvent.click(dialog.getByRole("button", { name: "Измерить" }));
  await waitFor(() => expect(next).toHaveBeenCalled());
  const cross = await dialog.findByRole("button", { name: "Закрыть" });
  expect(cross).toHaveTextContent(/^×$/);   // закрывают крестик и Esc, слова «Закрыть» в окне нет
  fireEvent.click(cross);
  const key = await screen.findByRole("button", { name: "Снято — к изделиям" });
  expect(document.activeElement).not.toBe(key);   // окно проверок возвращает фокус туда, откуда его открыли, — этой клавиши там не было
  key.focus();
  const typed = [..."N8B140", "Enter"].map((one) => fireEvent.keyDown(key, { key: one }));
  expect(typed.at(-1)).toBe(false);   // нажатие отменено
  expect(said).not.toHaveBeenCalled();
});

it("a failed weekly check, its adapter still on the cables: the one key leads to the checks, with an item chosen too — nothing is offered to measure", async () => {
  const done = item({ verdict: { code: "fail", worst_vswr: 1.2, worst_mhz: 9000, norm_vswr: 1.06, uncertainty: 0.01, reason: null, final: true }, recorded_at: "2026-12-23T12:01:00+01:00" });
  for (const items of [[], [item({ refusal: { code: "refused", message: "Замер не записан" } })], [done]]) {
    vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ due: [{ kind: "weekly", due_at: null, last_at: "2026-12-23T12:06:00+01:00", status: "failed" }],
      session: session({ steps: allPassed, items, checks: [over({ status: "failed" })] }) }));
    const { unmount } = render(<VnaBench canEdit />);
    const key = await screen.findByRole("button", { name: "Проверить ВАЦ" });
    await waitFor(() => expect([...document.querySelectorAll(".vna-bench button.primary")]).toEqual([key]));
    for (const name of [/^Измерить/, "Перемерить", "Снято — к изделиям"]) expect(screen.queryByRole("button", { name })).toBeNull();
    if (items[0] !== done) expect(document.querySelector(".vb-lamp")).toHaveTextContent("Замеры остановлены");
    expect(document.querySelector(".vb-notice")).toHaveTextContent("Еженедельная проверка ВАЦ не пройдена");
    fireEvent.click(key);
    expect(await screen.findByRole("dialog", { name: "Проверки ВАЦ" })).toBeInTheDocument();
    unmount();
  }
});

/** Еженедельная кончилась «не пройдена»: `/state` это уже знает, а о контрольном переходе прочитано ещё до неё — «новую кривую снять можно». */
async function failsBefore(answer: () => Promise<VnaBenchControl>) {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const weekly = (over: boolean) => ({ id: "w1", version: 4, kind: "weekly" as const, mode: "compare" as const, number: "ВО.004", approved: null, limits_note: "", refusal: null, result_text: null,
    status: over ? "failed" as const : "pending" as const, started_at: "2026-12-23T12:00:00+01:00", finished_at: over ? "2026-12-23T12:06:00+01:00" : null,
    phases: [{ key: "si009", label: "Контрольный переход ВО.004", status: over ? "failed" as const : "pending" as const, connection_no: null, connections_total: null, result_text: null,
      vswr_dev: over ? 0.03 : null, vswr_limit: over ? 0.016 : null, s21_dev_db: over ? 0.01 : null, s21_limit_db: over ? 0.1 : null }] });
  const at = (over: boolean) => state({ due: [{ kind: "weekly", due_at: null, last_at: over ? "2026-12-23T12:06:00+01:00" : "2026-12-16T12:00:00+01:00", status: over ? "failed" : "due" }],
    session: session({ steps: allPassed, checks: [weekly(over)] }) });
  const read = vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => at(false));
  const bench = vi.spyOn(vnaControlApi, "bench").mockResolvedValue(control());
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Продолжить проверку ВАЦ" }));
  await waitFor(() => expect(screen.getByText(/^Еженедельная — контрольный переход ВО\.004$/)).toBeInTheDocument());
  read.mockImplementation(async () => at(true));
  bench.mockImplementation(answer);
  const before = bench.mock.calls.length;
  await act(async () => { await vi.advanceTimersByTimeAsync(10_500); });
  await waitFor(() => expect(bench.mock.calls.length).toBeGreaterThan(before));
  return { bench, block: await screen.findByRole("region", { name: "Итог проверки" }) };
}
const pollAgain = () => act(async () => { await vi.advanceTimersByTimeAsync(10_500); });

it("right after a failed weekly check nothing is said of the adapter until the server has answered after it", async () => {
  let answer: (next: VnaBenchControl) => void = () => undefined;
  const { bench, block } = await failsBefore(() => new Promise((resolve) => { answer = resolve; }));
  expect(block).toHaveTextContent("Почистите разъёмы перехода и стенда");   // `/control` ещё не ответил — и может не ответить
  expect(within(block).getAllByRole("button").map((button) => button.textContent)).toEqual(["Провести проверку заново"]);
  await act(async () => { answer(control()); });   // меры 6650F27 после неё в порядке
  expect(block).toHaveTextContent("Меры 6650F27 в норме — значит, изменился сам переход.");
  bench.mockImplementation(() => new Promise(() => undefined));
  await pollAgain();   // опросы идут, а о проверке ничего нового: совет не мигает
  expect(block).toHaveTextContent("изменился сам переход");
  bench.mockResolvedValue(control({ reference_problem: "Эталонную кривую снять нельзя: ежемесячная проверка ВАЦ мерами 6650F27 просрочена" }));
  await pollAgain();
  await waitFor(() => expect(block).toHaveTextContent("Почистите разъёмы перехода и стенда"));
});

it("an answer slower than the next poll still counts, and one that never comes is said when its time is up", async () => {
  const after = (ms: number, settle: () => VnaBenchControl | Error) => () => new Promise<VnaBenchControl>((resolve, reject) => {
    setTimeout(() => { const said = settle(); if (said instanceof Error) reject(said); else resolve(said); }, ms); });
  const { bench, block } = await failsBefore(after(15_000, () => control()));   // опрос — каждые 10 с
  expect(block).toHaveTextContent("Почистите разъёмы перехода и стенда");
  await pollAgain();
  await pollAgain();
  expect(block).toHaveTextContent("изменился сам переход");
  // Ответ на прошлый вопрос пришёл позже нового: он уже ничего не меняет.
  bench.mockImplementationOnce(after(15_000, () => control()));
  bench.mockResolvedValue(control({ reference_problem: "Эталонную кривую снять нельзя: ежемесячная проверка ВАЦ мерами 6650F27 просрочена" }));
  await pollAgain();
  await pollAgain();
  expect(block).toHaveTextContent("Почистите разъёмы перехода и стенда");
  await act(async () => { await vi.advanceTimersByTimeAsync(6_000); });
  expect(block).toHaveTextContent("Почистите разъёмы перехода и стенда");
  bench.mockImplementation(after(20_000, () => new ApiError("ERP не ответила за 20 с", 0)));
  await pollAgain();
  expect(screen.queryByText(/не прочитан/)).toBeNull();
  await pollAgain();
  await pollAgain();
  expect(screen.getByText("Контрольный переход не прочитан: ERP не ответила за 20 с")).toBeInTheDocument();
});

it("a failed answer about the control adapter is said in the window, and no advice rests on the old one", async () => {
  const { bench, block } = await failsBefore(async () => { throw new ApiError("Сервер занят обновлением", 503); });
  const dialog = screen.getByRole("dialog", { name: "Проверки ВАЦ" });
  expect(await within(dialog).findByText("Контрольный переход не прочитан: Сервер занят обновлением")).toHaveAttribute("role", "alert");
  expect(block).toHaveTextContent("Почистите разъёмы перехода и стенда");
  expect(within(dialog).queryByRole("button", { name: "Снять новую кривую" })).toBeNull();
  bench.mockResolvedValue(control());
  await pollAgain();
  await waitFor(() => expect(within(dialog).queryByText(/не прочитан/)).toBeNull());
  expect(block).toHaveTextContent("изменился сам переход");
});

it("the control adapter is read when the window opens, even over a running sweep, then waits for its end", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const busy = state({ session: session({ steps: allPassed, command: { label: "развёртка", state: "running", since: "2026-12-23T12:00:00+01:00" } }) });
  const read = vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => ({ ...busy }));
  const bench = vi.spyOn(vnaControlApi, "bench").mockResolvedValue(control());
  render(<VnaBench canEdit />);
  const { row } = await openChecks();
  await waitFor(() => expect(row(/^Эталонная кривая — переход ВО\.004$/)).toBeInTheDocument());
  const reads = read.mock.calls.length;
  await act(async () => { await vi.advanceTimersByTimeAsync(9_000); });
  expect(read.mock.calls.length).toBeGreaterThan(reads);
  expect(bench).toHaveBeenCalledTimes(1);
  read.mockImplementation(async () => state({ session: session({ steps: allPassed }) }));
  await act(async () => { await vi.advanceTimersByTimeAsync(4_000); });
  await waitFor(() => expect(bench.mock.calls.length).toBeGreaterThan(1));
});

it("nobody is appointed: the reason is in the row and there is no row of a curve; a server that knows nothing of it works as before", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed }) }));
  const nobody = "Контрольный переход этого ВАЦ не назначен — его назначает суперадминистратор в карточке ВАЦ";
  const bench = vi.spyOn(vnaControlApi, "bench").mockResolvedValue(control({ adapter: null, compare_problem: nobody, reference_problem: nobody }));
  const first = render(<VnaBench canEdit />);
  const { table, row } = await openChecks();
  await waitFor(() => expect(row(/^Еженедельная — контрольный переход$/)).toHaveTextContent(`${nobody}.`));
  expect(within(table).getAllByRole("row")).toHaveLength(3);
  first.unmount();
  bench.mockRejectedValue(new ApiError("Not Found", 404));
  render(<VnaBench canEdit />);
  const old = await openChecks();
  await waitFor(() => expect(bench).toHaveBeenCalledTimes(2));
  expect(within(old.table).getAllByRole("row")).toHaveLength(3);
  within(old.table).getAllByRole("button", { name: "Начать" }).forEach((button) => expect(button).toBeEnabled());
  expect(screen.queryByRole("alert")).toBeNull();
});

it("still shows a bend check started before it was dropped (old open session)", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, checks: [{
    id: "c0", version: 2, kind: "flex", status: "running", result_text: null, refusal: null, started_at: "2026-11-19T15:00:00+01:00", finished_at: null,
    phases: [{ key: "load_p1", label: "LOAD на кабеле порта 1, кабель изгибается", status: "pending", connection_no: null, connections_total: null, result_text: null }],
  }] }) }));
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Проверки ВАЦ (неделя, месяц)" }));
  expect(screen.getByRole("heading", { name: "Шевеление кабелей" })).toBeInTheDocument();
  expect(within(screen.getByRole("table", { name: "Проверки ВАЦ" })).queryByText("Шевеление кабелей")).toBeNull();
});

it("words the server's flex, weekly and monthly phases and the due states", () => {
  const phase = (key: string, label = "", no: number | null = null) =>
    ({ key, label, status: "pending" as const, connection_no: no, connections_total: no ? 3 : null, result_text: null });
  expect(phaseHint("flex", phase("load_p2"))).toMatch(/^Перенесите LOAD на кабель порта 2/);
  expect(phaseHint("flex", phase("thru_flex"))).toBe("Изогните кабели в рабочих пределах — S21 должен меняться не больше чем на ±0,05 дБ.");
  // Номер меры — из метки фазы сервера, не из текста экрана (перенумерация СИ → ВО).
  expect(phaseHint("weekly", phase("si009", "Контрольная мера ВО.009"))).toBe(
    "Подключите контрольный переход (Контрольная мера ВО.009): сторона 1 — к кабелю порта 1, сторона 2 — к кабелю порта 2. Кабели не двигайте.");
  expect(phaseHint("weekly", phase("si009"))).toMatch(/^Подключите контрольный переход: сторона 1/);
  expect(phaseHint("monthly", phase("thru", "MA6666B (THRU), перемычка", 1)))
    .toBe("Соедините концы кабелей перемычкой из набора (MA6666B (THRU), перемычка). Подключение 1 из 3.");
  expect(dueText({ kind: "weekly", due_at: null, last_at: null, status: "due" }).text).toBe("ещё не выполнялась");
});

it("says in every state of the due that the last check was annulled", () => {
  const due = { kind: "monthly" as const, last_at: "2026-12-03T10:00:00+01:00", due_at: "2027-01-03T10:00:00+01:00" };
  const words = (annulled?: boolean) => [
    dueText({ ...due, status: "ok", annulled }), dueText({ ...due, status: "overdue", annulled }), dueText({ ...due, status: "failed", annulled }),
    dueText({ ...due, due_at: null, last_at: null, status: "due", annulled })].map(({ text, tone }) => `${text} · ${tone}`);
  expect(words(true)).toEqual(["до 03.01, последняя аннулирована · tone-ok", "просрочена с 03.01, последняя аннулирована · tone-danger",
    "не пройдена — замеры остановлены, последняя аннулирована · tone-danger", "последняя аннулирована · tone-warn"]);
  const plain = ["до 03.01 · tone-ok", "просрочена с 03.01 · tone-danger", "не пройдена — замеры остановлены · tone-danger", "ещё не выполнялась · tone-warn"];
  expect([words(false), words()]).toEqual([plain, plain]);   // прежний сервер поля не присылает
});

it("is switched on only when the server answers the bench state", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockRejectedValueOnce(new ApiError("Not Found", 404));
  expect(await vnaBenchAvailable()).toBe(false);
  read.mockResolvedValueOnce(state());
  expect(await vnaBenchAvailable()).toBe(true);
});

it("measures the same object again after a final verdict, with its chain", async () => {
  const done = item({ connections: [{ no: 1, status: "failed", max_vswr: 1.2, max_mhz: 9000, measured_at: null }],
    verdict: { code: "fail", worst_vswr: 1.2, worst_mhz: 9000, norm_vswr: 1.06, uncertainty: 0.012, reason: null, final: true } });
  // The server is one source of truth: a late plan makes the screen call «preview», which must answer the state as it is
  // now (recorded or not) — a fixed unrecorded answer made the test depend on whether the plan beat the «Сохранить» click.
  let server = state({ session: session({ steps: allPassed, items: [done] }) });
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => server);
  vi.spyOn(vnaBenchApi, "preview").mockImplementation(async () => server);
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si035] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  const measure = vi.spyOn(vnaBenchApi, "measure").mockResolvedValue(state({ session: session({ steps: allPassed, items: [done] }) }));
  render(<VnaBench canEdit />);
  await lamp("Не годен");
  const again = await screen.findByRole("button", { name: "Перемерить" });
  expect(await screen.findByLabelText(/Верхняя частота, ГГц/)).toBeEnabled();   // приходит с планом, а он — позже вердикта
  fireEvent.click(again);
  // 0258, СТО ФРАК-002 п. 12.4.1: «Перемерить» сначала спрашивает причину — без неё кнопка неактивна, сервер не вызывается.
  const form = await screen.findByRole("form", { name: "Повторное измерение" });
  const go = within(form).getByRole("button", { name: "Измерить заново" });
  expect(go).toBeDisabled();
  expect(measure).not.toHaveBeenCalled();
  fireEvent.change(within(form).getByLabelText("Причина повторного измерения"), { target: { value: " загрязнение соединителей " } });
  fireEvent.click(go);
  await waitFor(() => expect(measure).toHaveBeenCalledWith("s1", 3, si035, plan, "загрязнение соединителей"));
  await waitFor(() => expect(screen.queryByRole("form", { name: "Повторное измерение" })).not.toBeInTheDocument());
});

it.each([["a new curve with a connection taken", () => taking(1)], ["a monthly check that waits, a server that does not say what was pressed", () => monthlyCheck({ phases: [1, 2, 3].map((no) => monthlyPhase(no, "pending")) })],
  ["a monthly check broken off after a connection", () => heldMonthly()],
] as [string, () => VnaBenchCheck][])("the reason of a re-measure waits for the end of a check led in another window (%s): its piece on the cables is not written down as the item", async (_, begun) => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const done = item({ connections: [{ no: 1, status: "failed", max_vswr: 1.2, max_mhz: 9000, measured_at: null }],
    verdict: { code: "fail", worst_vswr: 1.2, worst_mhz: 9000, norm_vswr: 1.06, uncertainty: 0.012, reason: null, final: true } });
  const now = (...checks: VnaBenchCheck[]) => state({ session: session({ version: 4, steps: allPassed, items: [done], checks }) });
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(now());
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si035] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  const measure = vi.spyOn(vnaBenchApi, "measure"), keys = () => [...document.querySelectorAll(".vb-keys button")].map((key) => key.textContent);
  render(<VnaBench canEdit />);
  await lamp("Не годен");
  await waitFor(() => expect(screen.getByRole("button", { name: "Перемерить" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Перемерить" }));
  fireEvent.change(within(await screen.findByRole("form", { name: "Повторное измерение" })).getByLabelText("Причина повторного измерения"), { target: { value: "загрязнение соединителей" } });
  read.mockResolvedValue(now(begun()));   // в этом окне шаг проверки сам убирает изделие с экрана, вместе с формой; в другом — не мог
  await pollAgain();
  expect(keys()).toEqual(["Продолжить проверку ВАЦ"]);
  expect(document.querySelector(".vb-keys form")).toBeNull();
  read.mockResolvedValue(now({ ...begun(), status: "passed", finished_at: "2026-12-23T12:06:00+01:00", holds: null }));
  await pollAgain();
  expect(within(screen.getByRole("form", { name: "Повторное измерение" })).getByLabelText("Причина повторного измерения")).toHaveValue("загрязнение соединителей");
  expect(measure).not.toHaveBeenCalled();
});

it("repeats a step refused for a reason other than the calibration; a calibration refusal asks for a new calibration", async () => {
  const refused = (code: string) => state({ session: session({ steps: [{ ...step("calibration", "refused"), refusal: { code, message: "" } }] }),
    calibration: { valid: false, calibrated_at: null, valid_until: null, reason: null, temperatures: null } });
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(refused("device_busy"));
  const run = vi.spyOn(vnaBenchApi, "runStep").mockResolvedValue(state());
  const { unmount } = render(<VnaBench canEdit />);
  expect(await screen.findByText(/^Калибровка не выполнена:/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Откалибровать заново" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByLabelText("Разъёмы осмотрены и почищены"));
  fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
  await waitFor(() => expect(run).toHaveBeenCalledWith("s1", 3, "calibration"));
  unmount();
  read.mockResolvedValue(refused("temperature_drift"));
  render(<VnaBench canEdit />);
  expect(await screen.findByRole("button", { name: "Откалибровать заново" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Повторить" })).not.toBeInTheDocument();
});

it("never shows an empty refusal banner", async () => {
  expect(refusalText({ code: "unknown_code", message: "" })).toBe("Команда ВАЦ не выполнена");
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: [step("calibration", "pending")] }) }));
  vi.spyOn(vnaBenchApi, "runStep").mockRejectedValue(new ApiError("", 409, { code: "unknown_code", message: "" }));
  render(<VnaBench canEdit />);
  await screen.findByRole("button", { name: "Откалибровать АКМ" });
  fireEvent.click(screen.getByLabelText("Разъёмы осмотрены и почищены"));
  fireEvent.click(screen.getByRole("button", { name: "Откалибровать АКМ" }));
  expect(await screen.findByText("Команда ВАЦ не выполнена")).toBeInTheDocument();
});

it("keeps only the newest plan when an older answer comes late", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed }) }));
  const other: VnaBenchTarget = { ...si035, instrument_id: "si-036", number: "СИ.036" };
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si035, other] });
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  let first: (value: VnaBenchPlan) => void = () => undefined;
  vi.spyOn(vnaBenchApi, "plan")
    .mockImplementationOnce(() => new Promise((resolve) => { first = resolve; }))
    .mockResolvedValueOnce({ ...plan, screen_name: "План СИ.036" });
  render(<VnaBench canEdit />);
  await findObject("СИ");
  fireEvent.click(await screen.findByRole("button", { name: /^СИ.035/ }));
  await screen.findByRole("heading", { name: /^СИ.035/ });
  await findObject("СИ");
  fireEvent.click(await screen.findByRole("button", { name: /^СИ.036/ }));
  expect(await screen.findByText("План СИ.036")).toBeInTheDocument();
  await act(async () => { first({ ...plan, screen_name: "План СИ.035" }); });
  expect(screen.queryByText("План СИ.035")).not.toBeInTheDocument();
  expect(screen.getByText("План СИ.036")).toBeInTheDocument();
});

it("refuses a non-numeric top frequency inline and keeps the previous one", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed }) }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si035] });
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit />);
  await findObject("СИ.035");
  const top = await screen.findByLabelText(/Верхняя частота, ГГц/);
  fireEvent.change(top, { target: { value: "шесть" } });
  fireEvent.keyDown(top, { key: "Enter" });
  expect(await screen.findByText("Введите число гигагерц больше нуля, например 6 или 12,4")).toBeInTheDocument();
  expect(top).toHaveAttribute("aria-invalid", "true");
  expect(planned).toHaveBeenCalledTimes(1);
});

it("shows «Настроить экраны» and «Проверки ВАЦ» only after a session exists; no top tabs", async () => {
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null }));
  const { unmount } = render(<VnaBench canEdit />);
  expect(await screen.findByRole("button", { name: "Открыть сеанс" })).toBeInTheDocument();
  expect(screen.queryByRole("tab")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Настроить экраны ВАЦ" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Проверки ВАЦ (неделя, месяц)" })).not.toBeInTheDocument();
  unmount();
  read.mockResolvedValue(state({ session: session({ steps: allPassed }) }));
  vi.spyOn(vnaScreensApi, "list").mockResolvedValue({ screens: [] });
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Настроить экраны ВАЦ" }));
  expect(await screen.findByRole("dialog", { name: "Экраны ВАЦ" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Проверки ВАЦ (неделя, месяц)" }));
  expect(within(await screen.findByRole("dialog", { name: "Проверки ВАЦ" }))
    .getByText(/раз в неделю — контрольным переходом, раз в месяц — мерами 6650F27/)).toBeInTheDocument();
});

it("hints «пора проверить ВАЦ» without blocking and words the monthly check at −5 дБм", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed }) }));
  render(<VnaBench canEdit />);
  expect(await screen.findByText(/проверка ВАЦ просрочена с/)).toBeInTheDocument();
  expect(screen.getByText(/замеры не остановлены/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Проверить ВАЦ" }));
  expect(await screen.findByText(/перемычка: −5 дБм, ПЧ 1 кГц/)).toBeInTheDocument();
});

it("measures a КБ in the calibrated session when its plan has no refusal — no new session, no recalibration", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed }) }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [kb] });
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, screen_name: "ОТК — кабельная сборка", band_mhz: [10, 6000] });
  const start = vi.spyOn(vnaBenchApi, "startSession");
  const close = vi.spyOn(vnaBenchApi, "close");
  render(<VnaBench canEdit />);
  await findObject("ПЗ-0001/3");
  await waitFor(() => expect(planned).toHaveBeenCalledWith("s1", kb));
  expect(await screen.findByRole("button", { name: "Измерить" })).toBeEnabled();
  expect(screen.queryByRole("button", { name: "Открыть сеанс для КБ" })).not.toBeInTheDocument();
  expect(start).not.toHaveBeenCalled();
  expect(close).not.toHaveBeenCalled();
});

it("asks before closing the session and closes it only after the confirmation", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed }) }));
  const close = vi.spyOn(vnaBenchApi, "close").mockResolvedValue(state({ session: null }));
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Закрыть сеанс" }));
  expect(await screen.findByRole("dialog", { name: "Закрыть сеанс?" })).toHaveTextContent(/калибровка до \d\d:\d\d пропадёт/);
  await answer("Закрыть сеанс?");
  expect(close).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть сеанс" }));
  await answer("Закрыть сеанс?", "Закрыть сеанс");
  await waitFor(() => expect(close).toHaveBeenCalledWith("s1", 3));
});


it("names an item by its factory number; the task number «ПЗ-…» never labels it (owner, 01.12)", () => {
  expect(targetTitle({ ...kb, serial: "FRX.591К.3.КБ1.3" })).toBe("FRX.591К.3.КБ1.3 · Кабель КБ1");
  expect(targetTitle(kb)).toBe("591К.3.КБ1 № 3 · Кабель КБ1");
});

it("looks up the item named by the ОТК link once and preselects it without opening a session", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null }));
  const resolve = vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [{ ...kb, serial: "FRX.831К.КБ1.3" }] });
  const start = vi.spyOn(vnaBenchApi, "startSession").mockResolvedValue(state({ session: session({ steps: allPassed }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  render(<VnaBench canEdit otkSerial="FRX.831К.КБ1.3" />);
  await waitFor(() => expect(document.querySelector(".vb-item")).toHaveTextContent("ИзделиеFRX.831К.КБ1.3НаименованиеКабель КБ1"));
  expect(resolve).toHaveBeenCalledExactlyOnceWith("FRX.831К.КБ1.3");
  expect(start).not.toHaveBeenCalled();   // F5 or a bookmark must not start a session
  fireEvent.click(screen.getByRole("button", { name: /Открыть сеанс/ }));
  await waitFor(() => expect(start).toHaveBeenCalledTimes(1));
});

it("shows why the item from the ОТК link cannot be started yet", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null, device: { ...state().device, agent_online: false } }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [{ ...kb, serial: "FRX.831К.КБ1.3" }] });
  const start = vi.spyOn(vnaBenchApi, "startSession");
  render(<VnaBench canEdit otkSerial="FRX.831К.КБ1.3" />);
  expect(await screen.findByText(/Агент на ПК прибора не отвечает/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Открыть сеанс/ })).toBeDisabled();
  expect(start).not.toHaveBeenCalled();
});

it("says in Russian that the factory number from the ОТК link is unknown", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: null }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [] });
  const start = vi.spyOn(vnaBenchApi, "startSession");
  render(<VnaBench canEdit otkSerial="FRX.831К.КБ1.9" />);
  expect(await screen.findByText(/Изделие с заводским номером «FRX\.831К\.КБ1\.9» не найдено/)).toBeInTheDocument();
  expect(start).not.toHaveBeenCalled();
});

it("shows the spread of repeated connections with four decimals, only from two measured", async () => {
  const at = "2026-11-19T15:00:00+01:00";
  const conn = (no: number, v: number | null) => ({ no, status: (v === null ? "pending" : "passed") as "passed" | "pending", max_vswr: v, max_mhz: v === null ? null : 1000, measured_at: v === null ? null : at });
  expect(vswrSpread(item({ connections: [conn(1, 1.061472)] }))).toBeNull();
  expect(vswrSpread(item({ connections: [conn(1, 1.061472), conn(2, 1.061318), conn(3, null)] }))).toBeCloseTo(0.000154, 6);
  const three = item({
    connections_total: 3, connections: [conn(1, 1.061472), conn(2, 1.061318), conn(3, 1.061313)],
    verdict: { code: "pass", worst_vswr: 1.061472, worst_mhz: 1000, norm_vswr: 1.08, uncertainty: 0.01, reason: null, final: true },
  });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, items: [three] }) }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si035] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  render(<VnaBench canEdit />);
  expect(await screen.findByText(/разброс 0,0002/)).toBeInTheDocument();
  // alike at 3 decimals → the connections table shows the 4th, so the three rows differ visibly
  const rows = screen.getByRole("table", { name: "Подключения" }).querySelectorAll("tbody td.num:nth-child(2)");
  expect([...rows].map((cell) => cell.textContent)).toEqual(["1,0615", "1,0613", "1,0613"]);
});

it("keeps three decimals in the connections table when the repeats differ visibly (spread ≥ 0,001)", async () => {
  const at = "2026-11-19T15:00:00+01:00";
  const conn = (no: number, v: number) => ({ no, status: "passed" as const, max_vswr: v, max_mhz: 1000, measured_at: at });
  const three = item({
    connections_total: 3, connections: [conn(1, 1.061), conn(2, 1.064), conn(3, 1.062)],
    verdict: { code: "pass", worst_vswr: 1.064, worst_mhz: 1000, norm_vswr: 1.08, uncertainty: 0.01, reason: null, final: true },
  });
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, items: [three] }) }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si035] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  render(<VnaBench canEdit />);
  expect(await screen.findByText(/разброс 0,0030/)).toBeInTheDocument();
  const rows = screen.getByRole("table", { name: "Подключения" }).querySelectorAll("tbody td.num:nth-child(2)");
  expect([...rows].map((cell) => cell.textContent)).toEqual(["1,061", "1,064", "1,062"]);
});

// Парный переход (деление пары): СИ.050 (SMA→BNC) + СИ.051 (BNC→SMA).
const pairPlan: VnaBenchPlan = { ...plan, pair_series: "BNC", pair_choices: [{ instrument_id: "si-051", number: "СИ.051", name: "Переход BNC–SMA", text: "BNC" }] };
const pairVerdict = { code: "pass" as const, worst_vswr: 1.08, worst_mhz: 3100, norm_vswr: 1.15, uncertainty: 0.02, reason: null, final: true };

it("a face of another series: the pair is chosen on the stand from plan.pair_choices and sent as pair_with; «Убрать» removes it", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, items: [] }) }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si035] });
  const planned = vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(pairPlan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  vi.spyOn(rfInterfacesApi, "get").mockResolvedValue({ rf: { interfaces: [{ series: "SMA", body: "вилка" }, { series: "BNC", body: "вилка" }] } } as never);
  render(<VnaBench canEdit />);
  await findObject("СИ.035");
  await lamp("Нужна пара");
  await waitFor(() => expect(document.querySelector(".vb-read")).toHaveTextContent("Сторона 2 у СИ.035 — BNC вилка, к порту она не подключится. Мерить нужно в паре с переходом, у которого BNC розетка и SMA."));
  const scheme = screen.getByRole("group", { name: "Цепочка подключения" });
  expect(scheme).toHaveTextContent("Парный переход — выберитеподойдут СИ.051");
  expect(screen.getByRole("button", { name: "Измерить" })).toHaveClass("secondary");
  fireEvent.click(screen.getByRole("button", { name: "Выбрать парный переход" }));
  fireEvent.click(within(screen.getByRole("dialog", { name: "Парный переход для СИ.035" })).getByRole("button", { name: "Взять в пару СИ.051" }));
  await waitFor(() => expect(planned).toHaveBeenLastCalledWith("s1", { ...si035, pair_with: "si-051" }));
  await lamp("Готов к замеру");
  expect(document.querySelector(".vb-read")).toHaveTextContent("Свинтите СИ.035 и СИ.051 по BNC.");
  expect(document.querySelector(".vb-read table")).toHaveTextContent(/порт 1СИ\.035.+порт 2СИ\.051/);
  expect(document.querySelector(".vb-item")).toHaveTextContent("ПараСИ.051");
  // the server sent no frequency, resource and control of the partner: a dash that says so, not an empty cell
  expect(within(scheme).getAllByTitle("Сервер эти данные о парном переходе не прислал").map((node) => node.textContent)).toEqual(["—", "—", "—"]);
  await openSettings();
  expect(settingsSummary()).toMatch(/ · парный переход: [^·]+$/);
  expect(screen.queryByLabelText("Парный переход (деление пары)")).toBeNull();   // one control, on the stand
  fireEvent.click(within(scheme).getByRole("button", { name: "Изменить пару СИ.051" }));
  fireEvent.click(within(screen.getByRole("dialog", { name: "Парный переход для СИ.035" })).getByRole("button", { name: "Убрать СИ.051" }));
  await waitFor(() => expect(planned).toHaveBeenLastCalledWith("s1", si035));
  expect(planned.mock.calls.at(-1)?.[1]).not.toHaveProperty("pair_with");
  await lamp("Нужна пара");
});

it("the partner's frequency, resource and control are read when the server sends them", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, items: [] }) }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [{ ...si035, pair_with: "si-051" } as VnaBenchTarget] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...pairPlan, pair_choices: [{ ...pairPlan.pair_choices![0], f_max_ghz: 11, resource_used: 40, resource_limit: 500, control_due: null }] });
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  render(<VnaBench canEdit />);
  await findObject("СИ.035");
  await waitFor(() => expect(screen.getByRole("group", { name: "Цепочка подключения" })).toHaveTextContent("до 11 ГГц40 из 500не заданв паре"));
  fireEvent.click(screen.getByRole("button", { name: "Изменить пару СИ.051" }));
  expect(within(screen.getByRole("table", { name: "Подходят в пару" })).getAllByRole("columnheader").map((node) => node.textContent)).toEqual(
    ["Номер", "Название", "Артикул", "Зав. №", "ГРН", "Разъёмы", "Частота", "Ресурс", "Контроль", "Действие"]);
});

it("a measured adapter closes the side: the key of the console opens the list of the port, measured first, and puts it there", async () => {
  const { plan: refused } = ITEM_STAND.measured;
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, items: [] }),
    stand: { source: "session", ports: [], stored: true, links: [{ port: 1, links: [], unused: null }, { port: 2, links: [], unused: null }] } as never }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si035] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(refused as unknown as VnaBenchPlan);
  const declared = vi.spyOn(vnaBenchApi, "stand").mockResolvedValue(state({ session: session({ steps: allPassed, items: [] }) }));
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  render(<VnaBench canEdit />);
  await findObject("СИ.035");
  await lamp("Нет перехода");
  expect(screen.getByRole("button", { name: "Измерить" })).toBeDisabled();
  fireEvent.click(screen.getAllByRole("button", { name: "Поставить переход на порт 2" }).find((button) => button.classList.contains("primary"))!);
  const rows = within(await screen.findByRole("dialog", { name: "Переход на порт 2" })).getAllByRole("row").slice(1);
  expect(rows.map((row) => row.textContent)).toEqual([expect.stringMatching(/^ВО\.042.*снят — поправка учтётся/), expect.stringMatching(/^ВО\.041.*нужен замер/)]);
  fireEvent.click(within(rows[0]).getByRole("button", { name: "Поставить ВО.042" }));
  await waitFor(() => expect(declared).toHaveBeenCalledWith("s1", expect.any(Number), 2, [{ instrument_id: refused.stand.ports[1].adapters[0].instrument_id, reversed: true, source: "picked" }]));
});

it("the owner's pair, press by press: вилка to вилка → the adapter goes on port 2 → «Готов к замеру» with the table of both ports", async () => {
  const { alone, plug, built, links, ports } = OWNER_PAIR;
  const own = { ...si035, instrument_id: alone.target.instrument_id, number: "ВО.311" } as VnaBenchTarget;
  const at = (standing: unknown, version = 1) => state({ session: session({ steps: allPassed, items: [], version }), stand: { source: "session", ports, stored: true, links: standing } as never });
  const read = vi.spyOn(vnaBenchApi, "state").mockResolvedValue(at(links.before));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [own] });
  // Production of 22.12: the plan read before the pair suggested the TNC partners as adapters of port 2.
  const before = { ...alone.plan, fixture_suggestion: { left: [], right: [], choices: { left: [], right: [...alone.plan.pair_choices, { ...alone.plan.pair_choices[0], instrument_id: "other", number: "ВО.077" }] } } };
  const planned = vi.spyOn(vnaBenchApi, "plan").mockImplementation(async (_id, target) => (target.kind !== "instrument" || !target.pair_with ? before : (target.right as unknown[] | null | undefined)?.length ? built.plan : plug.plan) as unknown as VnaBenchPlan);
  const declared = vi.spyOn(vnaBenchApi, "stand").mockImplementation(async () => { read.mockResolvedValue(at(links.after, 2)); return at(links.after, 2); });
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  vi.spyOn(rfInterfacesApi, "get").mockResolvedValue({ rf: { interfaces: [{ series: "SMA", body: "вилка" }, { series: "TNC", body: "вилка" }] } } as never);
  render(<VnaBench canEdit />);
  await findObject("ВО.311");
  await lamp("Нужна пара");
  fireEvent.click(screen.getByRole("button", { name: "Выбрать парный переход" }));
  const choice = await screen.findByRole("table", { name: "Подходят в пару" });
  expect(within(choice).getAllByRole("row").slice(1).map((row) => row.textContent)).toEqual([expect.stringMatching(/^ВО\.042.*встаёт сразу/), expect.stringMatching(/^ВО\.055.*нужен ещё переход/)]);
  fireEvent.click(within(choice).getByRole("button", { name: "Взять в пару ВО.055" }));
  await lamp("Стенд с прошлого изделия");   // the adapter of port 1 was put on before this pair
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить стенд" }));
  await lamp("Нет перехода");
  const scheme = screen.getByRole("group", { name: "Цепочка подключения" });
  expect(scheme.querySelector(".drawing")).toHaveTextContent("ВО.055");   // the partner is on the scheme
  expect(scheme.querySelectorAll(".clash")).toHaveLength(1);
  expect(scheme).toHaveTextContent("не стыкуется");
  expect(document.querySelector(".vb-read")).toHaveTextContent(plug.plan.refusal!.message);   // both ways out, in the server's words
  expect(document.querySelector(".vb-read")).not.toHaveTextContent("Или выберите пару");   // and only once
  expect(screen.getByRole("button", { name: "Измерить" })).toBeDisabled();
  fireEvent.click(screen.getAllByRole("button", { name: "Поставить переход на порт 2" }).find((button) => button.classList.contains("primary"))!);
  const rows = within(await screen.findByRole("dialog", { name: "Переход на порт 2" })).getAllByRole("row").slice(1);
  expect(rows.map((row) => row.textContent)).toEqual([expect.stringMatching(/^ВО\.009.*3,5 мм розетка – 3,5 мм розетка/)]);
  fireEvent.click(within(rows[0]).getByRole("button", { name: "Поставить ВО.009" }));
  await waitFor(() => expect(declared).toHaveBeenCalledTimes(1));
  await waitFor(() => expect(planned.mock.calls.at(-1)?.[1]).toMatchObject({ pair_with: plug.target.pair_with, left: [expect.anything()], right: [expect.anything()] }));
  await lamp("Готов к замеру");
  expect(document.querySelector(".vb-read table")).toHaveTextContent("порт 1ВО.311ВО.008порт 2ВО.055ВО.009");
  expect(screen.getByRole("group", { name: "Цепочка подключения" }).querySelector(".clash")).toBeNull();
});

it("the owner's pair on a stale plan: «Измерить» is refused with 409 in the server's words, the plan is read again and says «Нет перехода» once", async () => {
  const { alone, plug, socket, links, ports } = OWNER_PAIR;
  const own = { ...si035, instrument_id: alone.target.instrument_id, number: "ВО.311" } as VnaBenchTarget;
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, items: [] }), stand: { source: "session", ports, stored: true, links: links.before } as never }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [own] });
  let stale = true;   // the window still holds the accepted plan of before
  vi.spyOn(vnaBenchApi, "plan").mockImplementation(async (_id, target) => (target.kind !== "instrument" || !target.pair_with ? alone.plan : stale ? { ...socket.plan, pair_choices: alone.plan.pair_choices } : plug.plan) as unknown as VnaBenchPlan);
  const measure = vi.spyOn(vnaBenchApi, "measure").mockImplementation(async () => { stale = false; throw new ApiError(plug.plan.refusal!.message, 409, plug.plan.refusal); });
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  render(<VnaBench canEdit />);
  await findObject("ВО.311");
  fireEvent.click(await screen.findByRole("button", { name: "Выбрать парный переход" }));
  fireEvent.click(await screen.findByRole("button", { name: "Взять в пару ВО.055" }));
  await lamp("Стенд с прошлого изделия");
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить стенд" }));
  await lamp("Готов к замеру");
  fireEvent.click(screen.getByRole("button", { name: "Измерить" }));
  await waitFor(() => expect(measure).toHaveBeenCalledTimes(1));
  await lamp("Нет перехода");
  expect(document.querySelector(".vb-read")).toHaveTextContent(plug.plan.refusal!.message);
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();   // said once, on the console
  expect(screen.getByRole("button", { name: "Измерить" })).toBeDisabled();
  expect(document.querySelectorAll(".clash")).toHaveLength(1);
});

it.each([
  ["the chosen partner may not be taken", { refusal: { code: "pair_invalid", message: "ВО.055 — отмечен «Не используется»: в пару его не ставят, выберите другой переход" }, stand: { can_build: null, reason: "", ports: [] } }, "Замер невозможен"],
  ["nothing in the registry closes its gap with port 2", { stand: { ...OWNER_PAIR.plug.plan.stand, ports: OWNER_PAIR.plug.plan.stand.ports.map((one) => ({ ...one, adapters: [] })) } }, "Нет перехода"],
])("%s: the only way out is the main key — another partner", async (_case, answer, text) => {
  const { plug, links, ports } = OWNER_PAIR;
  const own = { ...si035, instrument_id: plug.target.instrument_id, number: "ВО.311", pair_with: plug.target.pair_with, pair_number: "ВО.055" } as unknown as VnaBenchTarget;
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, items: [] }), stand: { source: "session", ports, stored: true, links: links.before } as never }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [own] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plug.plan, ...answer } as unknown as VnaBenchPlan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  render(<VnaBench canEdit />);
  await findObject("ВО.311");
  await lamp("Стенд с прошлого изделия");   // the adapter of port 1 was not put on for this pair
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить стенд" }));
  await lamp(text);
  const key = screen.getByRole("button", { name: "Выбрать другой парный переход" });
  expect(key).toHaveClass("primary");
  expect(screen.getAllByRole("button", { name: /^Поставить переход на порт 2$/ }).filter((button) => button.classList.contains("primary"))).toHaveLength(0);
  fireEvent.click(key);
  expect(within(await screen.findByRole("table", { name: "Подходят в пару" })).getByRole("button", { name: "Взять в пару ВО.042" })).toBeEnabled();
});

it("«тип разъёма не указан» is an amber line under the scheme, said once; the measurement stays open", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, items: [] }) }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si035] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...plan, stand: ITEM_STAND.unknown.plan.stand, adapter_note: ITEM_STAND.unknown.plan.adapter_note } as unknown as VnaBenchPlan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  render(<VnaBench canEdit />);
  await findObject("СИ.035");
  await lamp("Готов к замеру");
  expect(await screen.findAllByText("Сторона 1 изделия: тип разъёма не указан — проверьте сами, что он стыкуется")).toHaveLength(1);
  expect(document.querySelector(".vb-lines")).toHaveTextContent("Сторона 2 изделия: тип разъёма не указан");
  expect(screen.getByRole("button", { name: "Измерить" })).toBeEnabled();
});

it("the server's refusal about the open side takes the state line; «Измерить» is off, the pair is still one press away", async () => {
  const said = "Сторона 2 (BNC вилка) не подключится к порту 2. Подойдёт парный СИ.051";
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, items: [] }) }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [si035] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...pairPlan, refusal: { code: "no_adapter", message: said } });
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  render(<VnaBench canEdit />);
  await findObject("СИ.035");
  await lamp("Нужна пара");
  expect(document.querySelector(".vb-read")).toHaveTextContent(said);
  expect(document.querySelector(".mate-text")).toHaveTextContent(`Парный переход — выберите${said}`);
  expect(screen.getByRole("button", { name: "Измерить" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Выбрать парный переход" })).toBeEnabled();
});

it("has no pair select when the plan offers no choices; the key carries the pair", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, items: [item({ target: si035, verdict: pairVerdict })] }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  render(<VnaBench canEdit />);
  await openSettings();
  expect(screen.queryByLabelText("Парный переход (деление пары)")).toBeNull();
  expect(screen.queryByRole("group", { name: "Половины пары" })).toBeNull();
});

it("shows one verdict line per half, the muted estimate line and the server's recorded_to", async () => {
  const paired: VnaBenchTarget = { ...si035, pair_with: "si-051" };
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, items: [item({
    target: { ...paired, pair_number: "СИ.051" }, plan: pairPlan, recorded_at: "2026-12-04T10:00:00+01:00", recorded_to: "карточки СИ.050 и СИ.051",
    label_instrument_ids: ["si-050", "si-051"],
    verdict: { ...pairVerdict, pair_series: "BNC", halves: [
      { instrument_id: "si-050", number: "СИ.050", verdict: "pass", worst_vswr: 1.081, worst_mhz: 3100, split_u: { gamma_res: 0.01, loss_res_db: 0.02, vswr_extra: 0.02, loss_extra_db: 0.02, vswr: 0.04, loss_db: 0.06 } },
      { instrument_id: "si-051", number: "СИ.051", verdict: "fail", worst_vswr: 1.23, worst_mhz: 2400 }] },
  })] }) }));
  const print = vi.spyOn(productionApi, "printInstrumentLabel").mockResolvedValue(undefined as never);
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(pairPlan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  render(<VnaBench canEdit />);
  const halves = await screen.findByRole("group", { name: "Половины пары" });
  const lines = within(halves).getAllByText(/СИ\.05/);
  expect(lines).toHaveLength(2);
  expect(halves).toHaveTextContent("СИ.050 Годен · КСВН 1,081 · 3 100 МГц");
  expect(halves).toHaveTextContent("СИ.051 Не годен · КСВН 1,230 · 2 400 МГц");
  expect(within(halves).getByText("оценка: U расширена — меры серии BNC ещё не закуплены")).toBeInTheDocument();
  expect(screen.getByText(/Записано: карточки СИ.050 и СИ.051/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Печать этикеток" }));
  await waitFor(() => expect(print.mock.calls.map((call) => call[0])).toEqual(["si-050", "si-051"]));
});

it("shows a label waiting for the printer without a red banner and keeps the button", async () => {
  const text = "Этикетка в очереди — напечатается, когда принтер выйдет на связь";
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, items: [item({
    recorded_at: "2026-12-22T10:09:00+01:00", recorded_to: "карточка СИ.035", label_instrument_id: "si-035",
    label_status: "waiting", label_message: text })] }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  render(<VnaBench canEdit />);
  expect(await screen.findByText(text)).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Печать этикетки" })).toHaveClass("secondary");
});

it.each([
  ["failed", "Этикетка не напечатана: Нет бумаги", true],
  ["record_failed", "Замер не записан в карточку: файл не прочитан", false],
] as const)("shows the %s label state: the reason, and the print only for a recorded measurement", async (label_status, label_message, recorded) => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, items: [item({
    verdict: { code: "pass", worst_vswr: 1.04, worst_mhz: 18000, norm_vswr: 1.06, uncertainty: 0.012, reason: null, final: true },
    recorded_at: recorded ? "2026-12-22T10:09:00+01:00" : null, recorded_to: recorded ? "карточка СИ.035" : null,
    label_instrument_id: recorded ? "si-035" : null, label_status, label_message })] }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  render(<VnaBench canEdit />);
  const banner = (await screen.findByText(label_message)).closest('[role="alert"]') as HTMLElement;
  expect(within(banner).queryAllByRole("button").map((button) => button.textContent)).toEqual(recorded ? ["Напечатать этикетку"] : []);
  expect(screen.queryByRole("button", { name: /^Печать этикет|Напечатать ещё раз/ })).not.toBeInTheDocument();
});

it("puts the action into the banner when a print without the session's label state failed", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, items: [item({
    recorded_at: "2026-12-22T10:09:00+01:00", recorded_to: "карточка СИ.035", label_instrument_id: "si-035" })] }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  const print = vi.spyOn(productionApi, "printInstrumentLabel").mockRejectedValueOnce(new Error("Принтер склада не на связи"))
    .mockResolvedValue(undefined as never);
  render(<VnaBench canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Печать этикетки" }));
  const banner = await screen.findByRole("alert");
  expect(screen.queryByRole("button", { name: "Печать этикетки" })).not.toBeInTheDocument();
  fireEvent.click(within(banner).getByRole("button", { name: "Напечатать этикетку" }));
  expect(await screen.findByText("Этикетка отправлена на принтер.")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Напечатать ещё раз" })).toBeInTheDocument();
  expect(print).toHaveBeenCalledTimes(2);
});

it("shows the server text of pair_invalid and pair_split refusals", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, items: [item({
    target: { ...si035, pair_with: "si-051" }, refusal: { code: "pair_split", message: "Пару нельзя разделить: фаза неоднозначна" } })] }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue({ ...pairPlan, refusal: { code: "pair_invalid", message: "Пара не стыкуется по BNC" } });
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  render(<VnaBench canEdit />);
  expect(await screen.findByText("Пару нельзя разделить: фаза неоднозначна")).toBeInTheDocument();
  expect((await screen.findAllByText("Пара не стыкуется по BNC")).length).toBeGreaterThan(0);
});

it("renders an unpaired run unchanged", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed, items: [item({ target: si035, verdict: pairVerdict })] }) }));
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  render(<VnaBench canEdit />);
  await lamp("Годен");
  expect(outcomeNumbers()).toHaveTextContent("КСВН1,080на частоте3 100 МГцпогрешность0,02");
  expect(screen.queryByRole("group", { name: "Половины пары" })).toBeNull();
});

// Ревью #1273: клиент не всегда знает, что объект уже измерен (прогон в сеансе, замер из другого сеанса) — отказ сервера
// `remeasure_reason` открывает форму причины; введённый текст переживает повторный отказ и уходит при следующей попытке.
it("opens the reason form on the server's «only with a reason» refusal and keeps the text through a second refusal", async () => {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(state({ session: session({ steps: allPassed }) }));
  const target = { ...si035 as Extract<VnaBenchTarget, { kind: "instrument" }>, interfaces_text: "3.5mm вилка – 3.5mm розетка", last_measured_at: null };
  vi.mocked(vnaBenchApi.targets).mockResolvedValue({ targets: [target] });
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] });
  vi.spyOn(vnaBenchApi, "plan").mockResolvedValue(plan);
  const refusal = new ApiError("Повторное измерение — только с причиной", 409,
    { code: "remeasure_reason", message: "Повторное измерение — только с причиной (СТО ФРАК-002 п. 12.4.1)" });
  const measure = vi.spyOn(vnaBenchApi, "measure").mockRejectedValueOnce(refusal).mockRejectedValueOnce(refusal)
    .mockResolvedValue(state({ session: session({ steps: allPassed }) }));
  render(<VnaBench canEdit />);
  await chooseSi();
  fireEvent.click(await screen.findByText("СИ.035"));
  fireEvent.click(await screen.findByRole("button", { name: "Измерить" }));
  const form = await screen.findByRole("form", { name: "Повторное измерение" });
  // Focus goes to the field in the form's mount effect, which may run after the form is already in the DOM.
  await waitFor(() => expect(screen.getByLabelText("Причина повторного измерения")).toHaveFocus());
  fireEvent.change(within(form).getByLabelText("Причина повторного измерения"), { target: { value: "не тот переход" } });
  fireEvent.click(within(form).getByRole("button", { name: "Измерить заново" }));
  await waitFor(() => expect(measure).toHaveBeenCalledTimes(2));
  expect(within(await screen.findByRole("form", { name: "Повторное измерение" })).getByLabelText("Причина повторного измерения"))
    .toHaveValue("не тот переход");
  fireEvent.click(screen.getByRole("button", { name: "Измерить заново" }));
  await waitFor(() => expect(measure).toHaveBeenLastCalledWith("s1", 3, expect.objectContaining({ instrument_id: target.instrument_id }),
    expect.objectContaining({ refusal: null }), "не тот переход"));
});
