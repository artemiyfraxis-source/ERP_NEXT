import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError, productionApi } from "./api";
import { VnaBench } from "./VnaBench";
import { vnaBenchApi, type VnaBenchPlan, type VnaBenchSession, type VnaBenchSessionInput, type VnaBenchState, type VnaBenchTarget, type VnaPlanBefore } from "./vnaBenchApi";
import { bareTarget, correctionAhead, otherSets, portsWords, readAhead, refusedChoice, unknownRoute, withChosen } from "./vnaPlanBefore";
import type { StandPortChoice } from "./vnaStandModel";

/* План замера до сеанса: изделие выбрано — видно, что поставить на порты и что мешает; пару и переходы можно выбрать до калибровки.
   Данные выдуманные: номера, зав. №, ГРН — не настоящие. */

vi.mock("./vnaQueueApi", async (original) => ({ ...await original<typeof import("./vnaQueueApi")>(), loadVnaQueue: () => new Promise(() => {}) }));
const kb = { kind: "assembly", task_id: "t1", task_number: "ПЗ-1", position: 3, serial: "FRX.990К.КБ2.3", name: "Кабель", item: "КБ2", operation_id: "op" } as VnaBenchTarget;
const si = { kind: "instrument", instrument_id: "x1", number: "ВО.950", name: "Переход", serial_number: null } as VnaBenchTarget;
const FF = "3,5 мм розетка – 3,5 мм розетка";
const adapter = (id: string, number: string, end: "A" | "B", extra = {}) => ({ end, instrument_id: id, number, name: "Переход", text: FF, article: "ADP1A-35F-35F", serial_number: `TST-${number.slice(-3)}`, grn: `FRX.26.900${number.slice(-3)}`, characterized: true, corrected: true,
  reversed: false, side_to_port: end === "A" ? 1 : 2, turnable: true, ...extra });
const choice = (id: string, number: string) => ({ instrument_id: id, number, name: "Переход", text: FF, article: "ADP1A-35F-35F", serial_number: "", grn: "", reversed: false, measured: true });
const plan = (extra: object = {}) => ({ screen_name: "КБ", band_mhz: [1, 6000], points: 1601, ifbw_hz: 1000, power_dbm: 0, traces: [], norm_vswr: 1.35, norm_source: "ЭТК", uncertainty: 0.02, connection_hint: "", refusal: null,
  adapters: [adapter("a4", "ВО.914", "A"), adapter("a5", "ВО.915", "B", { grn: "" })], adapter_choices: { port1: [choice("a4", "ВО.914"), choice("a6", "ВО.946")], port2: [] }, ...extra }) as unknown as VnaBenchPlan;
const early = (answer: VnaBenchPlan, closed: object | null = null) => ({ ...answer, target_refusal: answer.refusal ?? null, refusal: closed ?? answer.refusal ?? null }) as VnaPlanBefore;
const portAdapter = (number: string) => ({ instrument_id: number, number, name: "Переход", text: "3,5 мм вилка – 3,5 мм розетка", article: "ADP1A-35M-35F", serial_number: "", grn: "", with: { ok: true, reason: "" }, without: { ok: true, reason: "" }, now: null });
const DEVICE = { pc_name: "ПК", agent_online: true, vna_online: true, instrument_number: "ВО.902", instrument_id: "v", model: "Planar", serial: "1", s2vna_ready: true, warmup_min: 90, refusal: null };
const OFF = { ...DEVICE, agent_online: false, vna_online: false, s2vna_ready: null };
const state = (extra: object = {}): VnaBenchState => ({ device: DEVICE, calibration: { valid: false, calibrated_at: null, valid_until: null, reason: null, temperatures: null }, due: [], session: null,
  stand: { source: "card", port_adapter_problem: null, ports: [1, 2].map((port) => ({ port, cables: [{ number: `ВО.91${port + 7}`, text: "SMA вилка – N вилка" }], permanent: [{ number: `ВО.91${port + 1}`, text: "3,5 мм вилка – 3,5 мм розетка" }], port_adapter: portAdapter(`ВО.91${port + 1}`) })) },
  ...extra }) as unknown as VnaBenchState;
const session = (extra: Partial<VnaBenchSession> = {}) => ({ id: "s1", version: 1, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-22T09:00:00+01:00", operator: "Контролёр", steps: [{ key: "calibration", status: "pending", result_text: null, refusal: null,
  finished_at: null }], command: null, items: [], checks: [], cables: [1, 2].map((port) => ({ port, cable: { number: `ВО.91${port + 7}` }, adapter: { number: `ВО.91${port + 1}` } })), ...extra }) as unknown as VnaBenchSession;

let now: VnaBenchState;
type Before = (opens: VnaBenchSessionInput, target: VnaBenchTarget) => Promise<VnaPlanBefore>;
const serve = (before: Before) => ({
  before: vi.spyOn(vnaBenchApi, "planBefore").mockImplementation(before), plan: vi.spyOn(vnaBenchApi, "plan").mockImplementation(async () => plan()),
  open: vi.spyOn(vnaBenchApi, "startSession").mockImplementation(async () => (now = state({ session: session() }))), preview: vi.spyOn(vnaBenchApi, "preview").mockImplementation(async () => now) });
beforeEach(() => {
  now = state();
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => ({ ...now }));   // каждый ответ сервера — новый объект
  vi.spyOn(vnaBenchApi, "targets").mockResolvedValue({ targets: [] });
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ rows: [], truncated: false });
  vi.spyOn(productionApi, "vswrTask").mockImplementation(() => new Promise(() => {}));
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] } as never);
});
afterEach(() => { vi.restoreAllMocks(); });
async function scan(target: VnaBenchTarget) {
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [target] });
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "номер" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
}
const ahead = () => screen.findByRole("region", { name: "План замера" });
const scheme = () => screen.findByRole("group", { name: "Цепочка замера" });
const cells = async () => Array.from((await scheme()).querySelectorAll(".c")).map((cell) => cell.textContent);
const primary = () => Array.from(document.querySelectorAll(".vna-bench button.primary:not(:disabled)")).map((button) => button.textContent);

it("no session: a scanned КБ shows which adapters go on the ports, by which side, with article, serial and ГРН; it is asked once, and nothing reaches the instrument", async () => {
  const api = serve(async () => early(plan()));
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    render(<VnaBench canEdit />);
    await scan(kb);
    const seen = await cells();
    for (const text of ["ADP1A-35F-35F", "TST-914", "FRX.26.900914", "стороной 1", "TST-915", "не задан", "стороной 2"]) expect(seen).toContain(text);
    expect(seen.filter((text) => text === "с поправкой")).toHaveLength(2);
    expect(document.querySelector(".vb-steps")).toHaveTextContent("Приготовить ВО.914, ВО.915 и открыть сеанс на полосе ЭТК этого КБ");
    expect(primary()).toEqual(["Открыть сеанс для КБ"]);
    await vi.advanceTimersByTimeAsync(60000);   // опрос состояния план не перечитывает
  } finally { vi.useRealTimers(); }
  expect(api.before).toHaveBeenCalledExactlyOnceWith({ assembly: { task_id: "t1", operation_id: "op" } }, expect.objectContaining({ serial: "FRX.990К.КБ2.3" }));
  expect(api.plan).not.toHaveBeenCalled();
  expect(api.preview).not.toHaveBeenCalled();
  expect(api.open).not.toHaveBeenCalled();
});

it("the PC of the bench is off: the plan is there all the same, and why no session opens is said once, on the console", async () => {
  now = state({ device: OFF });
  serve(async () => early(plan(), { code: "agent_offline", message: "Агент на ПК прибора не отвечает: проверьте, что ПК включён" }));
  render(<VnaBench canEdit />);
  await scan(kb);
  expect(await cells()).toContain("TST-914");
  expect(await ahead()).not.toHaveTextContent("Что мешает");
  expect(document.querySelector(".vb-lamp")).toHaveTextContent("Нет связи с ВАЦ");
  expect(screen.getAllByText(/Агент на ПК прибора не отвечает/)).toHaveLength(1);
});

/** Опрос состояния стенда — каждые 10 с. */
const polls = async (count = 1) => { for (let i = 0; i < count; i += 1) await vi.advanceTimersByTimeAsync(10500); };
const timed = async (run: () => Promise<void>) => { vi.useFakeTimers({ shouldAdvanceTime: true }); try { await run(); } finally { vi.useRealTimers(); } };

it("the PC is off, then on, but the ВАЦ is taken: the plan is asked once more, and the reason is the new one", () => timed(async () => {
  now = state({ device: OFF });
  let closed: object | null = { code: "agent_offline", message: "Агент на ПК прибора не отвечает" };
  const api = serve(async () => early(plan(), closed));
  render(<VnaBench canEdit />);
  await scan(kb);
  await scheme();
  closed = { code: "device_busy", message: "Прибор занят активной сессией ВАЦ" };
  now = state({ device: { ...DEVICE, warmup_min: 10 } });   // греется — тоже «не готов», но слова сервера важнее молчания
  await polls();
  await waitFor(() => expect(screen.getByText("Прибор занят активной сессией ВАЦ.")).toBeInTheDocument());
  expect(screen.queryByText(/Агент на ПК прибора не отвечает/)).not.toBeInTheDocument();
  expect(await cells()).toContain("TST-914");
  expect(api.before).toHaveBeenCalledTimes(2);
}));

it("the bench is ready and nothing is said against the session: the plan is asked once, however long the window stands", () => timed(async () => {
  const api = serve(async () => early(plan()));
  render(<VnaBench canEdit />);
  await scan(kb);
  await scheme();
  await polls(5);
  expect(api.before).toHaveBeenCalledTimes(1);
}));

const TRACE = "Сначала завершите обычное снятие трассы с этого ВАЦ";
it("a trace is being recorded from the card — the state of the bench does not show it: the words go when the recording ends, also those of a refused opening", () => timed(async () => {
  let closed: object | null = { code: "device_busy", message: TRACE };
  const api = serve(async () => early(plan(), closed));
  api.open.mockRejectedValue(new ApiError(TRACE, 409, { code: "device_busy", message: TRACE }));
  render(<VnaBench canEdit />);
  await scan(kb);
  await screen.findByText(`${TRACE}.`);
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс для КБ" }));
  await waitFor(() => expect(within(document.querySelector(".vb-read") as HTMLElement).getByRole("alert")).toHaveTextContent(/^ВАЦ занят/));
  await polls();
  expect(document.querySelector(".vb-read")).toHaveTextContent("ВАЦ занят");   // запись ещё идёт
  closed = null;
  await polls();
  await waitFor(() => expect(document.querySelector(".vb-read")).not.toHaveTextContent("ВАЦ занят"));
  expect(document.querySelector(".vb-read")).not.toHaveTextContent(TRACE);
  expect(document.querySelector(".vb-steps")).toHaveTextContent("Приготовить ВО.914, ВО.915");
  const asked = api.before.mock.calls.length;
  await polls(3);
  expect(api.before).toHaveBeenCalledTimes(asked);
  expect(api.preview).not.toHaveBeenCalled();
}));

/** «Открыть сеанс» не прошёл: слова сервера — на пульте. */
const read = () => document.querySelector(".vb-read") as HTMLElement;
const pressOpen = async (words: string | RegExp) => { fireEvent.click(await screen.findByRole("button", { name: "Открыть сеанс для КБ" }));
  await waitFor(() => expect(within(read()).getByRole("alert")).toHaveTextContent(words)); };
const BUSY = { code: "device_busy", message: TRACE };

/* Часы здесь переводит только тест: с `shouldAdvanceTime` они идут и сами, и на загруженной машине опрос (10 с) обгонял проверку. `waitFor` на стоящих
   часах не ждёт — ответы дочитывает `go(0)`. */
const byHand = async (run: () => Promise<void>) => { vi.useFakeTimers(); try { await run(); } finally { vi.useRealTimers(); } };
const go = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
async function scanned(target: VnaBenchTarget) {
  render(<VnaBench canEdit />);
  await go(0);
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [target] });
  fireEvent.change(screen.getByLabelText("Скан этикетки или номер"), { target: { value: "номер" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await go(0);
}
/** Ответы `/plan` по одному, и только когда скажет тест; `at` — когда спросили. */
function held() {
  const asks: { at: number; answer: (value: VnaPlanBefore) => Promise<void>; fail: () => Promise<void> }[] = [];
  const api = serve(() => new Promise((resolve, reject) => { asks.push({ at: Date.now(), answer: async (value) => { resolve(value); await go(0); }, fail: async () => { reject(new ApiError("Сервер не ответил", 503)); await go(0); } }); }));
  return { api, asks };
}

it("one re-ask fails while the ВАЦ is still taken: the words stay, the next reading of the state asks again", () => byHand(async () => {
  const { asks } = held();
  await scanned(kb);
  await asks[0].answer(early(plan(), BUSY));
  expect(read()).toHaveTextContent(TRACE);
  await go(10500);
  expect(asks).toHaveLength(2);
  await asks[1].fail();
  expect(read()).toHaveTextContent(TRACE);
  expect(document.querySelector(".vb-ahead")).toHaveTextContent("TST-914");
  await go(10500);
  expect(asks).toHaveLength(3);
  expect(read()).toHaveTextContent(TRACE);
  await asks[2].answer(early(plan()));
  expect(read()).not.toHaveTextContent(TRACE);
}));

// Отказ сам вызывает чтение состояния: его ответ и ответ `/plan` приходят в любом порядке, и ни в одном слова не должны исчезнуть сразу.
it.each(["/state first", "/plan first", "both at once"])("the recording ends between the refused opening and the first re-ask (%s): the plan is asked once more, at the next reading of the state, then the refusal goes", (order) => byHand(async () => {
  const { api, asks } = held();
  api.open.mockRejectedValue(new ApiError(TRACE, 409, BUSY));
  await scanned(kb);
  await asks[0].answer(early(plan()));
  let stateRead = async () => {};
  vi.mocked(vnaBenchApi.state).mockImplementationOnce(() => new Promise((resolve) => { stateRead = async () => { resolve({ ...now }); if (order !== "both at once") await go(0); }; }));
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс для КБ" }));
  await go(0);
  expect(read()).toHaveTextContent("ВАЦ занят");
  expect(asks).toHaveLength(2);
  if (order !== "/plan first") await stateRead();
  await asks[1].answer(early(plan()));
  if (order === "/plan first") await stateRead();
  // После отказа состояние читается сразу же — но слова не мелькают: человек их прочтёт.
  await go(4000);
  expect(asks).toHaveLength(2);
  expect(read()).toHaveTextContent("ВАЦ занят");
  await go(10500);
  expect(asks).toHaveLength(3);
  expect(read()).toHaveTextContent("ВАЦ занят");   // пока ответа нет, слова стоят
  await asks[2].answer(early(plan()));
  expect(read()).not.toHaveTextContent("ВАЦ занят");
  await go(35000);
  expect(asks).toHaveLength(3);
}));

it("the page is hidden: nothing is re-asked; it is shown again — asked at once", () => byHand(async () => {
  let hidden = false;
  vi.spyOn(document, "hidden", "get").mockImplementation(() => hidden);
  const turn = async (value: boolean) => { hidden = value; fireEvent(document, new Event("visibilitychange")); await go(0); };
  const { asks } = held();
  await scanned(kb);
  await asks[0].answer(early(plan(), BUSY));
  await turn(true);
  await go(65000);
  expect(asks).toHaveLength(1);
  await turn(false);
  expect(asks).toHaveLength(2);
}));

it("«Открыть сеанс» was refused, then the adapter of a port is taken off: the old refusal is gone, the plan of the new set speaks", async () => {
  const other = "Станция не описана для порта без перехода";
  const api = serve(async (opens) => early(opens.without_port_adapter ? plan({ adapters: [], refusal: { code: "station_setup", message: other } }) : plan()));
  api.open.mockRejectedValue(new ApiError("Переход не найден", 409, { code: "station_setup", message: "Переход порта 2 не найден" }));
  render(<VnaBench canEdit />);
  await scan(kb);
  await scheme();
  await pressOpen("Переход порта 2 не найден");
  fireEvent.click(within(await screen.findByRole("group", { name: /^Калибровка порта 2/ })).getByRole("button", { name: "снят" }));
  await waitFor(() => expect(read()).toHaveTextContent(other));
  expect(read()).not.toHaveTextContent("Переход порта 2 не найден");
});

it("a session is opened while the plan is on its way: the late answer is dropped — in the session and after it", async () => {
  const answers: ((value: VnaPlanBefore) => void)[] = [];
  const api = serve(() => new Promise((resolve) => { answers.push(resolve); }));
  vi.spyOn(vnaBenchApi, "close").mockImplementation(async () => (now = state()));
  render(<VnaBench canEdit />);
  await scan(kb);
  await waitFor(() => expect(answers).toHaveLength(1));
  fireEvent.click(await screen.findByRole("button", { name: "Открыть сеанс для КБ" }));
  await waitFor(() => expect(api.plan).toHaveBeenCalledTimes(1));
  answers[0](early(plan()));
  await new Promise((resolve) => setTimeout(resolve, 60));
  expect(screen.queryByRole("region", { name: "План замера" })).not.toBeInTheDocument();
  expect(api.plan).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Закрыть сеанс", hidden: true }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Закрыть сеанс?" })).getByRole("button", { name: "Закрыть сеанс" }));
  await waitFor(() => expect(answers).toHaveLength(2));
  expect(await ahead()).toHaveTextContent("Считаю план замера…");
  expect(await ahead()).not.toHaveTextContent("TST-914");
});

it("a session is closed: the norm and the band are those of the plan before the next one, not of the former session", async () => {
  now = state({ session: session() });
  const api = serve(async () => early(plan({ norm_vswr: 1.5, band_mhz: [1, 3000] })));
  vi.spyOn(vnaBenchApi, "close").mockImplementation(async () => (now = state()));
  render(<VnaBench canEdit />);
  await scan(kb);
  await waitFor(() => expect(api.plan).toHaveBeenCalled());
  const fields = () => document.querySelector(".vb-item")!;
  await waitFor(() => expect(fields()).toHaveTextContent("≤ 1,35"));
  fireEvent.click(screen.getByRole("button", { name: "Закрыть сеанс", hidden: true }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Закрыть сеанс?" })).getByRole("button", { name: "Закрыть сеанс" }));
  await waitFor(() => expect(fields()).toHaveTextContent("≤ 1,5"));
  expect(fields()).toHaveTextContent("3 000 МГц");
});

it("«Открыть сеанс» was refused, then a КБ without a norm is scanned: the old refusal is gone, the reason of this item stands", async () => {
  const noNorm = "План замера КБ не готов: в ЭТК нет нормы КСВН";
  const api = serve(async (_opens, target) => early((target as { position?: number }).position === 4 ? plan({ adapters: [], refusal: { code: "no_norm", message: noNorm } }) : plan()));
  api.open.mockRejectedValue(new ApiError("ВАЦ занят", 409, { code: "station_setup", message: "ВАЦ занят" }));
  render(<VnaBench canEdit />);
  await scan(kb);
  await scheme();
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс для КБ" }));
  await waitFor(() => expect(within(read()).getByRole("alert")).toHaveTextContent("ВАЦ занят"));
  await scan({ ...kb, position: 4, serial: "FRX.990К.КБ2.4" } as VnaBenchTarget);
  await waitFor(() => expect(read()).toHaveTextContent(noNorm));
  expect(read()).not.toHaveTextContent("ВАЦ занят");
});

it("«Открыть сеанс» was refused because the PC went silent; the PC is back: the refusal is gone", () => timed(async () => {
  const api = serve(async () => early(plan()));
  api.open.mockImplementation(async () => { now = state({ device: OFF }); throw new ApiError("ПК молчит", 409, { code: "agent_offline", message: "ПК молчит" }); });
  render(<VnaBench canEdit />);
  await scan(kb);
  await scheme();
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс для КБ" }));
  await waitFor(() => expect(document.querySelector(".vb-lamp")).toHaveTextContent("Нет связи с ВАЦ"));
  now = state();
  await polls();
  await waitFor(() => expect(document.querySelector(".vb-lamp")).toHaveTextContent("Сеанс не открыт"));
  expect(document.querySelector(".vb-read")).not.toHaveTextContent("ПК молчит");
}));

it("the ВАЦ is busy: the key stays on — the answer is the server's; its refusal stands where the operator looks", async () => {
  const words = "ВАЦ занят: идёт запись трассы";
  const api = serve(async () => early(plan(), { code: "device_busy", message: words }));
  api.open.mockRejectedValue(new ApiError(words, 409, { code: "station_setup", message: words }));
  render(<VnaBench canEdit />);
  await scan(kb);
  expect(await screen.findByText(`${words}.`)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс для КБ" }));
  await waitFor(() => expect(within(document.querySelector(".vb-read") as HTMLElement).getByRole("alert")).toHaveTextContent(words));
  expect(await cells()).toContain("TST-914");   // план никуда не делся
});

it("the instrument is taken: the server's own words why the session does not open stand on the console", async () => {
  serve(async () => early(plan(), { code: "device_busy", message: "ВАЦ занят: идёт запись трассы" }));
  render(<VnaBench canEdit />);
  await scan(kb);
  expect(await screen.findByText("ВАЦ занят: идёт запись трассы.")).toBeInTheDocument();
  expect(await ahead()).not.toHaveTextContent("ВАЦ занят");
});

it("a СИ is asked twice — what the server fits, then the plan through it; the port adapters turned off go with both questions, and a turn asks anew", async () => {
  const offer = { left: [{ instrument_id: "a4", reversed: false }], right: [], choices: { left: [choice("a4", "ВО.914"), choice("a6", "ВО.946")], right: [] } };
  const api = serve(async (_opens, target) => early((target as { left?: unknown }).left ? plan({ adapters: [adapter("a4", "ВО.914", "A")] }) : plan({ adapters: [], fixture_suggestion: offer })));
  render(<VnaBench canEdit />);
  await scan(si);
  expect(await cells()).toContain("TST-914");
  expect(api.before.mock.calls.map((call) => (call[1] as { left?: unknown }).left)).toEqual([undefined, [{ instrument_id: "a4", reversed: false }]]);
  api.before.mockClear();
  fireEvent.click(within(await screen.findByRole("group", { name: /^Калибровка порта 2/ })).getByRole("button", { name: "снят" }));
  await waitFor(() => expect(api.before).toHaveBeenCalledTimes(2));
  expect(api.before.mock.calls.every((call) => JSON.stringify(call[0].without_port_adapter) === "[2]")).toBe(true);
  expect(api.before.mock.calls[0][1]).not.toHaveProperty("left");   // на другом конце порта переходы подбираются заново
  await scheme();
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс" }));
  await waitFor(() => expect(api.plan).toHaveBeenCalled());
  expect(api.open).toHaveBeenCalledExactlyOnceWith({ without_port_adapter: [2] });
  expect(api.plan.mock.calls[0][1]).not.toHaveProperty("left");   // показанное в сеанс не едет: он подбирает сам, как и раньше
});

const partners = [{ ...choice("p1", "ВО.975"), text: "SMA розетка – TNC розетка" }, { ...choice("p2", "ВО.974"), text: "SMA вилка – TNC розетка" }];
/* Форма ответа — как у сервера на стенде владельца: оба порта кончаются вилкой, к паре нужен ещё «розетка – розетка» на порт 1. */
const unfit = (port: number, adapters: object[]) => ({ port, item_face: "SMA вилка", port_face: "3,5 мм вилка", on_port: "ВО.912", fits: false, reason: "не стыкуется", adapters });
const fit = (port: number) => ({ port, item_face: "SMA розетка", port_face: "3,5 мм вилка", on_port: "ВО.913", fits: true, reason: "", adapters: [] });
const pairAnswer = (target: VnaBenchTarget) => { const { pair_with, left } = target as { pair_with?: string; left?: unknown[] | null }, sides = { pair_series: "TNC", pair_choices: partners };
  return !pair_with ? plan({ adapters: null, ...sides, refusal: { code: "no_adapter", message: "нужна пара" } })
    : left?.length ? plan({ adapters: [adapter("a4", "ВО.914", "A")], ...sides, stand: { can_build: true, reason: "", ports: [fit(1), fit(2)] } })
      : plan({ adapters: null, ...sides, stand: { can_build: false, reason: "не стыкуется", ports: [unfit(1, [{ ...choice("a9", "ВО.919"), measured: false }, choice("a4", "ВО.914")]), fit(2)] }, refusal: { code: "no_adapter", message: "поставьте переход (ВО.914)" } }); };
/** Кто стендом не управляет — видит то же, но нажать нечего. */
const nothingToChoose = async () => { expect(within(await ahead()).queryAllByRole("button")).toEqual([]);
  expect(screen.queryByRole("button", { name: /Выбрать парный|Поставить переход|Другой|Сделать так/ })).not.toBeInTheDocument(); };
const step = () => Array.from(document.querySelectorAll(".vb-steps li")).map((one) => one.textContent);

it("a viewer: a pair is needed: the scheme and the steps say which ones fit and when it is chosen; there is nothing to press", async () => {
  const api = serve(async (_opens, target) => early(pairAnswer(target)));
  render(<VnaBench canEdit={false} />);
  await scan(si);
  await waitFor(async () => expect(await scheme()).toHaveTextContent("Парный переход — выбирается в сеансе, после калибровкиподойдут ВО.975, ВО.974"));
  expect(await ahead()).toHaveTextContent("Что мешаетнужна пара");
  expect(step()).toEqual([expect.stringContaining("Приготовить парный переход (подойдут ВО.975, ВО.974) и открыть сеанс"), expect.anything(), expect.stringContaining("Выбрать парный переход и измерить")]);
  expect(primary()).toEqual([]);
  await nothingToChoose();
  expect(api.before).toHaveBeenCalledTimes(1);
});

it("a pair is needed and the registry has none: nothing invites to open a session for it", async () => {
  serve(async () => early(plan({ adapters: null, pair_series: "TNC", pair_choices: [], refusal: { code: "no_adapter", message: "нужна пара, в реестре её нет" } })));
  render(<VnaBench canEdit />);
  await scan(si);
  await waitFor(async () => expect(await ahead()).toHaveTextContent("нужна пара, в реестре её нет"));
  await waitFor(() => expect(primary()).toEqual([]));
  expect(screen.getByRole("button", { name: "Открыть сеанс" })).toBeEnabled();
});

it("a viewer: a side needs one more adapter: the planned ones are drawn, the joint is crossed out, which adapter is missing is said — and put on in the session", async () => {
  const both = [adapter("a4", "ВО.914", "A")], end = { ...choice("p3", "ВО.973"), text: "SMA вилка – TNC розетка" };
  serve(async (_opens, target) => early(!(target as { left?: unknown }).left ? plan({ adapters: null, fixture_suggestion: { left: [{ instrument_id: "a4", reversed: false }], right: [], choices: { left: [], right: [] } }, refusal: { code: "no_adapter", message: "нужны переходы" } })
    : plan({ adapters: both, stand: { can_build: false, reason: "", ports: [fit(1), unfit(2, [end])] }, refusal: { code: "no_adapter", message: "поставьте переход (ВО.973)" } })));
  render(<VnaBench canEdit={false} />);
  await scan(si);
  await waitFor(async () => expect(await cells()).toEqual(expect.arrayContaining(["TST-914"])));
  expect((await scheme()).querySelectorAll(".clash")).toHaveLength(1);
  expect((await scheme()).querySelector(".need")).toHaveTextContent("нужен переход");
  expect(await ahead()).toHaveTextContent("Что мешаетпоставьте переход (ВО.973)");
  expect(step()).toEqual([expect.stringContaining("Приготовить ВО.914, переход на порт 2 SMA вилка – TNC розетка (ВО.973) и открыть сеанс"), expect.anything(), expect.stringContaining("Поставить ВО.914, переход на порт 2 и измерить")]);
  expect(primary()).toEqual([]);
  await nothingToChoose();
});

it("a session is closed: the plan before the next one is asked about the bare СИ, once per question", async () => {
  now = state({ session: session() });
  const offer = { left: [{ instrument_id: "a4", reversed: false }], right: [], choices: { left: [choice("a4", "ВО.914")], right: [] } };
  const answer = (target: VnaBenchTarget) => (target as { left?: unknown }).left ? plan({ adapters: [adapter("a4", "ВО.914", "A")] }) : plan({ adapters: [], fixture_suggestion: offer });
  const api = serve(async (_opens, target) => early(answer(target)));
  api.plan.mockImplementation(async (_id, target) => answer(target));
  vi.spyOn(vnaBenchApi, "close").mockImplementation(async () => (now = state()));
  render(<VnaBench canEdit />);
  await scan(si);
  await waitFor(() => expect(api.plan).toHaveBeenCalledTimes(2));
  fireEvent.click(screen.getByRole("button", { name: "Закрыть сеанс", hidden: true }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Закрыть сеанс?" })).getByRole("button", { name: "Закрыть сеанс" }));
  await waitFor(async () => expect(await cells()).toContain("TST-914"));
  await new Promise((resolve) => setTimeout(resolve, 60));
  expect(api.before.mock.calls.map((call) => (call[1] as { left?: unknown }).left)).toEqual([undefined, [{ instrument_id: "a4", reversed: false }]]);
});

it("the file of an adapter does not cover the band: the reason is said under the scheme, the key does not invite", async () => {
  const noFile = "Переход ВО.915: файл снят до 5 000 МГц, норма изделия — до 6 000 МГц";
  const api = serve(async () => early(plan({ refusal: { code: "adapter_uncharacterized", message: noFile } })));
  render(<VnaBench canEdit />);
  await scan(kb);
  expect(await screen.findByText(noFile)).toBeInTheDocument();
  expect(await cells()).toContain("не годится");
  expect(document.querySelector(".vb-read")).toHaveTextContent("Изделие сейчас не измерить: причина под схемой.");
  expect(primary()).toEqual([]);
  await nothingToChoose();   // КБ: переход выбирают в сеансе, другие наборы портов не спрашивают
  expect(api.before).toHaveBeenCalledTimes(1);
});

it("no norm in the ЭТК: the reason itself stands by the key, which no longer invites, nothing is drawn", async () => {
  const api = serve(async () => ({ ...early(plan({ adapters: [], norm_vswr: null, refusal: { code: "no_norm", message: "План замера КБ не готов: в ЭТК нет нормы КСВН" } })), band_mhz: null, points: null, ifbw_hz: null, power_dbm: null }));
  render(<VnaBench canEdit />);
  await scan(kb);
  await waitFor(() => expect(document.querySelector(".vb-read")).toHaveTextContent("План замера КБ не готов: в ЭТК нет нормы КСВН."));
  expect(screen.getAllByText(/в ЭТК нет нормы КСВН/)).toHaveLength(1);
  expect(screen.queryByRole("region", { name: "План замера" })).not.toBeInTheDocument();
  expect(primary()).toEqual([]);
  expect(screen.getByRole("button", { name: "Открыть сеанс для КБ" })).toBeEnabled();   // сеанс для другого изделия открыть можно
  expect(document.querySelector(".vb-item")).toHaveTextContent("Норма КСВН—");
  expect(document.querySelector(".vna-bench")).not.toHaveTextContent("дБм");
  expect(api.before).toHaveBeenCalledTimes(1);
});

it("a КБ whose method is not agreed (`other_calibration` with no session): the reason is said before «Открыть сеанс» is pressed", async () => {
  serve(async () => early(plan({ adapters: [], refusal: { code: "other_calibration", message: "План замера КБ требует согласования метода — используйте сессию ОТК" } })));
  render(<VnaBench canEdit />);
  await scan(kb);
  expect(await screen.findByText("План замера КБ требует согласования метода — используйте сессию ОТК.")).toBeInTheDocument();
  expect(primary()).toEqual([]);
});

it("an adapter that is measured without the correction says so, with what it means", async () => {
  serve(async () => early(plan({ adapters: [adapter("a4", "ВО.914", "A"), adapter("a5", "ВО.915", "B", { corrected: false, characterized: false })] })));
  render(<VnaBench canEdit />);
  await scan(kb);
  expect(await screen.findByText("Учтётся на ВО.914. Без поправки ВО.915: отражение перехода войдёт в результат")).toBeInTheDocument();
  expect(await cells()).toContain("без поправки");
});

it("a КБ: an adapter close to the end of its resource is named under the scheme before a session, once; with an unknown resource — in the list", async () => {
  serve(async () => early(plan({ resource_warnings: [{ instrument_id: "a4", number: "ВО.914", port: 1, used: 440, limit: 500, text: "ВО.914: ресурс: осталось 60 из 500", status: "warning" }, { instrument_id: "a5", number: "ВО.915", port: 2, used: 0, limit: null, text: "ВО.915: ресурс не задан", status: "unknown" }] })));
  render(<VnaBench canEdit />);
  await scan(kb);
  await waitFor(async () => expect((await ahead()).querySelector(".vb-lines")).toHaveTextContent("ВО.914 на порту 1: ресурс: осталось 60 из 500"));
  expect(screen.getAllByText(/осталось 60 из 500/)).toHaveLength(1);
  expect(screen.getByText("ВО.915: ресурс не задан")).toBeInTheDocument();
});

it("a session is open: the window asks nothing before a session and draws no plan of it", async () => {
  now = state({ session: session() });
  const api = serve(async () => early(plan()));
  render(<VnaBench canEdit />);
  await scan(kb);
  await waitFor(() => expect(api.plan).toHaveBeenCalledTimes(1));
  await new Promise((resolve) => setTimeout(resolve, 60));
  expect(api.before).not.toHaveBeenCalled();
  expect(screen.queryByRole("region", { name: "План замера" })).not.toBeInTheDocument();
});

it("the answer about the first item comes after the second one is scanned: it is not taken; an answer to a closed window goes nowhere", async () => {
  const answers: ((value: VnaPlanBefore) => void)[] = [];
  serve((_opens, target) => (target as { position?: number }).position === 3 ? new Promise((resolve) => { answers.push(resolve); }) : Promise.resolve(early(plan({ adapters: [adapter("a6", "ВО.946", "A")] }))));
  const { unmount } = render(<VnaBench canEdit />);
  await scan(kb);
  await waitFor(() => expect(answers).toHaveLength(1));
  await scan({ ...kb, position: 4, serial: "FRX.990К.КБ2.4" } as VnaBenchTarget);
  expect(await cells()).toContain("TST-946");
  answers[0](early(plan()));
  await new Promise((resolve) => setTimeout(resolve, 60));
  expect(await cells()).not.toContain("TST-914");
  await scan(kb);
  await waitFor(() => expect(answers).toHaveLength(2));
  unmount();
  answers[1](early(plan({ refusal: { code: "no_adapter", message: "нет перехода" } })));
  await new Promise((resolve) => setTimeout(resolve, 60));
  expect(vnaBenchApi.planBefore).toHaveBeenCalledTimes(3);
});

it("the window was changed or reloaded: no item, no plan — until something is scanned", async () => {
  const api = serve(async () => early(plan()));
  render(<VnaBench canEdit fresh="Окно открыто заново — отсканируйте изделие" />);
  await screen.findByLabelText("Скан этикетки или номер");
  await new Promise((resolve) => setTimeout(resolve, 60));
  expect(api.before).not.toHaveBeenCalled();
  expect(screen.queryByRole("region", { name: "План замера" })).not.toBeInTheDocument();
});

it("a server without the question answers «Not Found»: the window is as it was, no error; a real failure is said and can be asked again", async () => {
  const api = serve(async () => { throw new ApiError("Not Found", 404); });
  const { unmount } = render(<VnaBench canEdit />);
  await scan(kb);
  await waitFor(() => expect(api.before).toHaveBeenCalled());
  await waitFor(() => expect(screen.queryByRole("region", { name: "План замера" })).not.toBeInTheDocument());
  expect(screen.queryByText(/План замера не прочитан/)).not.toBeInTheDocument();
  expect(primary()).toEqual(["Открыть сеанс для КБ"]);
  unmount();
  api.before.mockRejectedValueOnce(new ApiError("Сервер не ответил", 503)).mockImplementation(async () => early(plan()));
  render(<VnaBench canEdit />);
  await scan(kb);
  expect(await screen.findByText(/План замера не прочитан: сервер не ответил/)).toBeInTheDocument();
  expect(primary()).toEqual(["Открыть сеанс для КБ"]);   // открыть сеанс это не мешает
  fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
  expect(await cells()).toContain("TST-914");
});

it("the item's own refusal and the closed session are told apart; an old answer without the field stays as it was", () => {
  const own = { code: "no_adapter", message: "нет перехода" }, off = { code: "agent_offline", message: "ПК молчит" };
  expect(readAhead(early(plan(), off))).toMatchObject({ plan: { refusal: null }, closed: "ПК молчит" });
  expect(readAhead(early(plan({ refusal: own }), off))).toMatchObject({ plan: { refusal: own }, closed: "ПК молчит" });
  expect(readAhead(early(plan({ refusal: own })))).toMatchObject({ plan: { refusal: own }, closed: "" });
  expect(readAhead(plan({ refusal: own }))).toMatchObject({ plan: { refusal: own }, closed: "" });
  expect(unknownRoute(new ApiError("Изделие не найдено", 404))).toBe(false);
  expect(unknownRoute(new ApiError("Not Found", 404))).toBe(true);
});

/* ---- выбор до сеанса ---- */
const link = (id: string, number: string, reversed = false) => ({ instrument_id: id, number, name: "", text: FF, reversed, turnable: true, source: "picked", set_at: "2026-12-22T09:05:00+01:00", confirmed: true, carried_over: false, status: null, f_max_ghz: null, resource_used: null, resource_limit: null, control_due: null, problem: null });
const standing = (links: [object[], object[]] = [[], []]) => ({ source: "session", stored: true, port_adapter_problem: null, ports: state().stand!.ports!.map((port) => ({ ...port, port_adapter: { ...port.port_adapter!, now: "with" } })), links: links.map((list, index) => ({ port: index + 1, unused: null, links: list })) });
const opened = () => state({ session: session(), stand: standing() });
const calibrated = (version = 2) => state({ session: session({ version, steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null, finished_at: null }] as never }), stand: standing(),
  calibration: { valid: true, calibrated_at: "2026-12-22T09:00:00+01:00", valid_until: "2099-12-22T19:00:00+01:00", reason: null, temperatures: null } });
const leftOf = (target: VnaBenchTarget) => (target as { left?: { instrument_id: string }[] | null }).left?.[0]?.instrument_id;
const pressInstead = async (from: string, to: string) => {
  fireEvent.click(within(await scheme()).getByRole("button", { name: `Другой вместо ${from}` }));
  const window_ = await screen.findByRole("dialog", { name: new RegExp(`^${from} на порту`) });
  fireEvent.click(within(window_).getByRole("button", { name: `Поставить ${to}` }));
  return window_;
};
/** СИ с переходом на каждый порт: подбор сервера — ВО.914 и ВО.915; назвали другой — план через него. */
const offered = { left: [{ instrument_id: "a4", reversed: false }], right: [{ instrument_id: "a5", reversed: false }], choices: { left: [choice("a4", "ВО.914"), choice("a6", "ВО.946")], right: [choice("a5", "ВО.915")] } };
const siAnswer = (target: VnaBenchTarget, extra: object = {}) => linksOf(target) === undefined ? plan({ adapters: [], fixture_suggestion: offered })
  : plan({ adapters: [leftOf(target) === "a6" ? adapter("a6", "ВО.946", "A") : adapter("a4", "ВО.914", "A"), adapter("a5", "ВО.915", "B")], ...extra });

it("a pair is chosen before the session: the chooser is the only main key, the plan follows with the measured adapter each port still needs, and the session opens with the pair", async () => {
  const api = serve(async (_opens, target) => early(pairAnswer(target)));
  api.plan.mockImplementation(async (_id, target) => pairAnswer(target));
  api.open.mockImplementation(async () => (now = opened()));
  render(<VnaBench canEdit />);
  await scan(si);
  await waitFor(() => expect(primary()).toEqual(["Выбрать парный переход"]));
  expect(document.querySelector(".vb-steps li[aria-current]")).toHaveTextContent("Выбрать парный переход");   // первый шаг и клавиша — об одном
  fireEvent.click(screen.getByRole("button", { name: "Выбрать парный переход" }));
  fireEvent.click(await screen.findByRole("button", { name: "Взять в пару ВО.975" }));
  await waitFor(async () => expect(await cells()).toContain("TST-914"));
  expect(api.before.mock.calls.at(-1)![1]).toMatchObject({ pair_with: "p1", left: [{ instrument_id: "a4", reversed: false }], right: null });
  await new Promise((resolve) => setTimeout(resolve, 60));
  expect(api.before).toHaveBeenCalledTimes(3);   // без пары, с парой, с переходом — и не по кругу
  expect(primary()).toEqual(["Открыть сеанс"]);
  expect(await ahead()).not.toHaveTextContent("Что мешает");
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс" }));
  await waitFor(() => expect(api.plan).toHaveBeenCalled());
  expect(api.plan.mock.calls.every((call) => (call[1] as { pair_with?: string }).pair_with === "p1")).toBe(true);
  expect(api.open).toHaveBeenCalledExactlyOnceWith({});
});

it("«Другой», then the session, then the calibration: the plan keeps the choice, and the ВАЦ gets the screen of the item exactly once", () => timed(async () => {
  const api = serve(async (_opens, target) => early(siAnswer(target)));
  api.plan.mockImplementation(async (_id, target) => siAnswer(target));
  api.open.mockImplementation(async () => (now = opened()));
  render(<VnaBench canEdit />);
  await scan(si);
  await pressInstead("ВО.914", "ВО.946");
  await waitFor(async () => expect(await cells()).toContain("TST-946"));
  expect(api.before).toHaveBeenCalledTimes(3);   // подбор, план через него, план с выбором; принятый выбор второй раз не спрашивают
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс" }));
  await waitFor(() => expect(leftOf(api.plan.mock.calls.at(-1)![1])).toBe("a6"));
  expect(api.preview).not.toHaveBeenCalled();
  now = calibrated();
  await polls();
  await waitFor(() => expect(api.preview).toHaveBeenCalledTimes(1));
  expect(leftOf(api.preview.mock.calls[0][2])).toBe("a6");
  await polls(2);
  expect(api.preview).toHaveBeenCalledTimes(1);
}));

it("«Другой» that the server does not take stays open with the reason; the scheme is as before, and nothing of it goes to the session", async () => {
  const no = "Переход ВО.946: файл снят до 5 000 МГц";
  const api = serve(async (_opens, target) => early(siAnswer(target, leftOf(target) === "a6" ? { refusal: { code: "adapter_uncharacterized", message: no } } : {})));
  render(<VnaBench canEdit />);
  await scan(si);
  const window_ = await pressInstead("ВО.914", "ВО.946");
  expect(await within(window_).findByRole("alert")).toHaveTextContent(no);
  fireEvent.click(within(window_).getByRole("button", { name: "Закрыть" }));
  expect(await cells()).toContain("TST-914");
  expect(await ahead()).not.toHaveTextContent("Что мешает");
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс" }));
  await waitFor(() => expect(api.plan).toHaveBeenCalled());
  expect(api.plan.mock.calls.every((call) => leftOf(call[1]) !== "a6")).toBe(true);
});

/* Сервер: порт 2 пуст, и чем его закрыть, он называет сам. Переход, который не стыкуется, — `not_mating` раньше всякого «не хватает». */
const both = [adapter("a4", "ВО.914", "A")], end = (id: string, number: string) => ({ ...choice(id, number), text: "SMA вилка – TNC розетка" });
const rightOf = (target: VnaBenchTarget) => ((target as { right?: { instrument_id: string }[] | null }).right ?? []).map((one) => one.instrument_id);
const chainAnswer = (after: (target: VnaBenchTarget) => VnaBenchPlan) => async (_opens: VnaBenchSessionInput, target: VnaBenchTarget) => early(!linksOf(target) ? plan({ adapters: null, fixture_suggestion: { left: [{ instrument_id: "a4", reversed: false }], right: [], choices: { left: [], right: [] } }, refusal: { code: "no_adapter", message: "нужны переходы" } })
  : rightOf(target).length ? after(target) : plan({ adapters: both, stand: { can_build: false, reason: "", ports: [fit(1), unfit(2, [end("p3", "ВО.973"), end("p4", "ВО.976")])] }, refusal: { code: "no_adapter", message: "поставьте переход (ВО.973)" } }));
const linksOf = (target: VnaBenchTarget) => (target as { left?: unknown }).left;
const addOnPort2 = async (number: string) => { await waitFor(() => expect(primary()).toEqual(["Поставить переход на порт 2"]));
  fireEvent.click(within(await scheme()).getByRole("button", { name: "Поставить переход на порт 2" }));   // «+ На порт 2» на самом стыке
  const window_ = await screen.findByRole("dialog", { name: "Переход на порт 2" });
  fireEvent.click(within(window_).getByRole("button", { name: `Поставить ${number}` })); return window_; };

it("a side needs an adapter: the one the server names is put on, the planned one of the other port stays", async () => {
  const api = serve(chainAnswer(() => plan({ adapters: [...both, adapter("p3", "ВО.973", "B")], stand: { can_build: true, reason: "", ports: [fit(1), fit(2)] } })));
  render(<VnaBench canEdit />);
  await scan(si);
  await addOnPort2("ВО.973");
  await waitFor(async () => expect(await cells()).toContain("TST-973"));
  expect(rightOf(api.before.mock.calls.at(-1)![1])).toEqual(["p3"]);
  expect(leftOf(api.before.mock.calls.at(-1)![1])).toBe("a4");
  expect((await scheme()).querySelector(".clash")).toBeNull();
  expect(primary()).toEqual(["Открыть сеанс"]);
});

it("the added adapter does not mate: the server says so, it is not «a next step», the window stays with the reason", async () => {
  const no = "ВО.973 не стыкуется с ВО.950 — проверьте порядок или «Развернуть»";
  serve(chainAnswer(() => plan({ adapters: [...both, adapter("p3", "ВО.973", "B")], refusal: { code: "not_mating", message: no, problems: [{ instrument_id: "p3", port: 2, code: "not_mating", text: no }] } })));
  render(<VnaBench canEdit />);
  await scan(si);
  const window_ = await addOnPort2("ВО.973");
  expect(await within(window_).findByRole("alert")).toHaveTextContent(no);
  expect(await cells()).not.toContain("TST-973");
});

it("which refusal after a choice is the next step of the chain", () => {
  const no = (code: string, message: string, id: string | null = null) => plan({ refusal: { code, message, problems: [{ instrument_id: id, port: 2, code, text: message }] } }) as unknown as VnaPlanBefore, ok = plan() as unknown as VnaPlanBefore;
  expect(refusedChoice(no("no_adapter", "порт 1"), ok, ["p3"])).toBe("");
  expect(refusedChoice(no("no_adapter", "порт 1"), no("no_adapter", "порт 2"), ["p3"])).toBe("");
  expect(refusedChoice(no("no_adapter", "порт 1"), no("no_adapter", "порт 1"), ["p3"])).toBe("порт 1");
  expect(refusedChoice(no("no_adapter", "порт 1"), no("no_adapter", "ВО.973 не подходит", "p3"), ["p3"])).toBe("ВО.973 не подходит");
  expect(refusedChoice(no("no_adapter", "порт 1"), no("adapter_band", "файл короче"), ["p3"])).not.toBe("");
  expect(refusedChoice(ok, no("no_adapter", "порт 2"), ["p3"])).toBe("порт 2");
});

it("the adapter of a pair changed by hand: the session opens with it, and after the calibration the window asks to put on that very one", () => timed(async () => {
  const pairOf = (target: VnaBenchTarget) => { const left = leftOf(target);
    return left ? { ...pairAnswer(target), adapters: [adapter(left, left === "a6" ? "ВО.946" : "ВО.914", "A")], stand: { can_build: true, reason: "", ports: [{ ...fit(1), adapters: [] }, fit(2)] } } as unknown as VnaBenchPlan : pairAnswer(target); };
  const api = serve(async (_opens, target) => early(pairOf(target))), put = vi.spyOn(vnaBenchApi, "stand").mockImplementation(async () => (now = { ...calibrated(3), stand: standing([[link("a6", "ВО.946")], []]) } as unknown as VnaBenchState));
  api.plan.mockImplementation(async (_id, target) => pairOf(target));
  api.open.mockImplementation(async () => (now = opened()));
  render(<VnaBench canEdit />);
  await scan({ ...si, pair_with: "p1", pair_number: "ВО.975" } as VnaBenchTarget);
  await waitFor(async () => expect(await cells()).toContain("TST-914"));
  fireEvent.click(within(await scheme()).getByRole("button", { name: "Другой вместо ВО.914" }));
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [{ ...si, instrument_id: "a6", number: "ВО.946" } as VnaBenchTarget] });
  const window_ = await screen.findByRole("dialog", { name: "ВО.914 на порту 1" });
  fireEvent.change(within(window_).getByLabelText("Скан или номер перехода"), { target: { value: "ВО.946" } });
  fireEvent.click(within(window_).getByRole("button", { name: "Поставить" }));
  await waitFor(async () => expect(await cells()).toContain("TST-946"));
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс" }));
  await waitFor(() => expect(api.plan).toHaveBeenCalled());
  // Калибровка истекла: главная — она, выбор пары и перехода ждёт.
  now = { ...calibrated(), calibration: { valid: false, calibrated_at: "2026-12-22T09:00:00+01:00", valid_until: "2026-12-22T19:00:00+01:00", reason: "Истекли 10 часов", temperatures: null } } as unknown as VnaBenchState;
  await polls();
  fireEvent.click(await screen.findByLabelText(/Разъёмы осмотрены/));
  await waitFor(() => expect(primary()).toEqual(["Откалибровать заново"]));
  expect(screen.queryByRole("button", { name: /^(Выбрать парный переход|Поставить переход на порт \d)$/ })).not.toBeInTheDocument();
  now = calibrated(3);
  await polls();
  await waitFor(() => expect(primary()).toEqual(["Подтвердить установку"]));
  expect(api.plan.mock.calls.every((call) => leftOf(call[1]) === "a6")).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить установку" }));
  await waitFor(() => expect(put).toHaveBeenCalledWith("s1", expect.anything(), 1, [expect.objectContaining({ instrument_id: "a6" })]));
}));

it("a choice made after an earlier session: the server carries that stand into the next one, and the window asks to replace the adapter, not to confirm it", () => timed(async () => {
  const offer = { left: [{ instrument_id: "a4", reversed: false }], right: [], choices: { left: [choice("a4", "ВО.914"), choice("a6", "ВО.946")], right: [] } };
  // Стоящее и подтверждённое сервер подбирает первым.
  const mounted = () => { const one = now.stand?.links?.[0].links[0]; return one && !one.carried_over ? one.instrument_id : "a4"; };
  const answer = (target: VnaBenchTarget) => plan({ adapters: leftOf(target) ? [adapter(leftOf(target)!, leftOf(target) === "a6" ? "ВО.946" : "ВО.914", "A")] : [], fixture_suggestion: { ...offer, left: [{ instrument_id: mounted(), reversed: false }] } });
  const carried = standing([[{ ...link("a4", "ВО.914"), source: "carried-over", confirmed: false, carried_over: true }], []]);
  now = { ...opened(), stand: standing([[link("a4", "ВО.914")], []]) } as unknown as VnaBenchState;
  const api = serve(async (_opens, target) => early(answer(target)));
  api.plan.mockImplementation(async (_id, target) => answer(target));
  const second = (status: string, version: number, on: object) => ({ ...calibrated(version), session: session({ id: "s2", version, steps: [{ key: "calibration", status, result_text: null, refusal: null, finished_at: null }] as never }), stand: on }) as unknown as VnaBenchState;
  api.open.mockImplementation(async () => (now = { ...second("pending", 1, carried), calibration: state().calibration }));
  vi.spyOn(vnaBenchApi, "close").mockImplementation(async () => (now = state()));
  const put = vi.spyOn(vnaBenchApi, "stand").mockImplementation(async () => (now = second("passed", 3, standing([[link("a6", "ВО.946")], []])))), measure = vi.spyOn(vnaBenchApi, "measure").mockImplementation(async () => now);
  render(<VnaBench canEdit />);
  await scan(si);
  await waitFor(() => expect(api.plan).toHaveBeenCalled());
  fireEvent.click(screen.getByRole("button", { name: "Закрыть сеанс", hidden: true }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Закрыть сеанс?" })).getByRole("button", { name: "Закрыть сеанс" }));
  await pressInstead("ВО.914", "ВО.946");
  await waitFor(async () => expect(await cells()).toContain("TST-946"));
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс" }));
  await waitFor(() => expect(api.plan.mock.calls.some((call) => call[0] === "s2")).toBe(true));
  now = second("passed", 2, carried);
  await polls();
  await waitFor(() => expect(primary()).toEqual(["Подтвердить замену"]));
  expect(document.querySelector(".vb-swap")).toHaveTextContent("порт 1ВО.914ВО.946");   // снять — поставить
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить замену" }));
  await waitFor(() => expect(put).toHaveBeenCalledWith("s2", expect.anything(), 1, [expect.objectContaining({ instrument_id: "a6" })]));
  await waitFor(() => expect(primary()).toEqual(["Измерить"]));
  fireEvent.click(screen.getByRole("button", { name: "Измерить" }));
  await waitFor(() => expect(measure).toHaveBeenCalled());
  expect(leftOf(measure.mock.calls[0][2])).toBe("a6");
}));

const short = { code: "adapter_uncharacterized", message: "Переход ВО.915: файл снят до 5 000 МГц" };
it("the item is measured on another set of ports: that is one press away, and the only main key", async () => {
  const api = serve(async (opens, target) => early(siAnswer(target, opens.without_port_adapter?.includes(2) ? {} : { refusal: short })));
  render(<VnaBench canEdit />);
  await scan(si);
  expect(await screen.findByText("Снимите переход ВО.913 с порта 2 до калибровки: так изделие меряется")).toBeInTheDocument();
  expect(primary()).toEqual(["Сделать так"]);
  expect(document.querySelector(".vb-steps li[aria-current]")).toHaveTextContent("Снять переход ВО.913 с порта 2");
  fireEvent.click(screen.getByRole("button", { name: "Сделать так" }));
  await waitFor(() => expect(primary()).toEqual(["Открыть сеанс"]));
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс" }));
  await waitFor(() => expect(api.open).toHaveBeenCalledWith({ without_port_adapter: [2] }));
});

it("the item is not measured and the ВАЦ is taken: the other sets of ports are asked about once, not at every reading of the state", () => timed(async () => {
  const api = serve(async (_opens, target) => early(siAnswer(target, { refusal: short }), BUSY));
  render(<VnaBench canEdit />);
  await scan(si);
  await waitFor(() => expect(api.before).toHaveBeenCalledTimes(8));   // свой набор и три других — по два вопроса
  await polls(3);
  expect(api.before.mock.calls.filter((call) => call[0].without_port_adapter)).toHaveLength(6);
  expect(api.before.mock.calls.length).toBeLessThanOrEqual(11);
}));

it("a missing adapter and another set of ports at once: one main key, «Сделать так» is beside it", async () => {
  const chain = chainAnswer(() => plan());
  serve(async (opens, target) => opens.without_port_adapter ? early(plan({ adapters: [] })) : chain(opens, target));
  render(<VnaBench canEdit />);
  await scan(si);
  expect(await screen.findByRole("button", { name: "Сделать так" })).toHaveClass("secondary");
  expect(primary()).toEqual(["Поставить переход на порт 2"]);
});

it("the ports are changed while the plan of the former set is on its way: its late answer is dropped; so is the advice asked for another item", async () => {
  const late: Record<string, (value: VnaPlanBefore) => void> = {};
  serve((opens, target) => { const set = JSON.stringify(opens.without_port_adapter ?? []);
    return (target as { instrument_id: string }).instrument_id === "x2" ? Promise.resolve(early(plan({ adapters: [adapter("a7", "ВО.977", "A")] }))) : set === "[2]" ? Promise.resolve(early(siAnswer(target, { refusal: short }))) : new Promise((resolve) => { late[set] = resolve; }); });
  render(<VnaBench canEdit />);
  await scan(si);
  await waitFor(() => expect(late["[]"]).toBeDefined());
  const first = late["[]"];
  fireEvent.click(within(await screen.findByRole("group", { name: /^Калибровка порта 2/ })).getByRole("button", { name: "снят" }));
  await waitFor(async () => expect(await cells()).toContain("не годится"));
  first(early(plan({ adapters: [] })));
  await new Promise((resolve) => setTimeout(resolve, 60));
  expect(await cells()).toContain("не годится");
  await waitFor(() => expect(late["[]"]).not.toBe(first));   // совет о портах ещё спрашивают, а оператор уже сканирует следующее
  await scan({ ...si, instrument_id: "x2", number: "ВО.951" } as VnaBenchTarget);
  await waitFor(async () => expect((await scheme()).querySelector("svg")).toHaveTextContent("ВО.951"));
  late["[]"](early(plan({ adapters: [] })));
  await new Promise((resolve) => setTimeout(resolve, 60));
  expect(screen.queryByText(/так изделие меряется/)).not.toBeInTheDocument();
});

const ports = (off: (1 | 2)[], ok = true): StandPortChoice => ({ off: { 1: off.includes(1), 2: off.includes(2) }, options: { 1: portAdapter("ВО.912"), 2: { ...portAdapter("ВО.913"), without: { ok, reason: ok ? "" : "нельзя" } } } as never, locked: false, note: "", problem: "" });
it("which sets of ports are tried, how the advice is worded, and where a choice lives", () => {
  expect(otherSets(ports([]))).toEqual([[1], [2], [1, 2]]);
  expect(otherSets(ports([2]))).toEqual([[], [1, 2], [1]]);
  expect(otherSets(ports([], false))).toEqual([[1]]);
  expect(otherSets(null)).toEqual([]);
  expect(portsWords(ports([]), [1, 2])).toBe("Снимите переход ВО.912 с порта 1 и снимите переход ВО.913 с порта 2");
  expect(portsWords(ports([2]), [], true)).toBe("Поставить переход ВО.913 на порт 2");
  const taken = [{ instrument_id: "a6", source: "picked" as const, reversed: true }];
  expect(withChosen({ ...si, right: [{ instrument_id: "a5" }] } as Parameters<typeof withChosen>[0], 1, taken)).toMatchObject({ left: [{ instrument_id: "a6", reversed: true }], right: [{ instrument_id: "a5" }] });
});

it("a СИ is asked about without the adapters of the previous stand; a pair on the ports itself needs no correction", () => {
  expect(bareTarget({ ...si, left: null, right: null, pair_with: "p1" } as VnaBenchTarget)).toEqual({ ...si, pair_with: "p1" });
  expect(bareTarget(kb)).toBe(kb);
  expect(correctionAhead({ ...si, pair_with: "p1" } as VnaBenchTarget, plan({ adapters: [] }), () => "")?.text).toBe("Не нужна: пара встаёт на порты без переходов");
});
