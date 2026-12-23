import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError, productionApi } from "./api";
import { VnaBench } from "./VnaBench";
import { vnaBenchApi, type VnaBenchPlan, type VnaBenchSession, type VnaBenchSessionInput, type VnaBenchState, type VnaBenchTarget } from "./vnaBenchApi";
import { bareTarget, correctionAhead, otherSets, portsWords, readAhead, unknownRoute, withChosen } from "./vnaPlanBefore";
import type { StandPortChoice } from "./vnaStandModel";

/* План замера до калибровки: изделие выбрано, а сеанса ещё нет (или он не откалиброван) — видно, что поставить на порты и что мешает.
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
const early = (answer: VnaBenchPlan, closed: object | null = null) => ({ ...answer, target_refusal: answer.refusal ?? null, refusal: closed ?? answer.refusal ?? null }) as VnaBenchPlan;
const portAdapter = (number: string) => ({ instrument_id: number, number, name: "Переход", text: "3,5 мм вилка – 3,5 мм розетка", article: "ADP1A-35M-35F", serial_number: "", grn: "", with: { ok: true, reason: "" }, without: { ok: true, reason: "" }, now: null });
const DEVICE = { pc_name: "ПК", agent_online: true, vna_online: true, instrument_number: "ВО.902", instrument_id: "v", model: "Planar", serial: "1", s2vna_ready: true, warmup_min: 90, refusal: null };
const OFF = { ...DEVICE, agent_online: false, vna_online: false, s2vna_ready: null };
const state = (extra: object = {}): VnaBenchState => ({ device: DEVICE, calibration: { valid: false, calibrated_at: null, valid_until: null, reason: null, temperatures: null }, due: [], session: null,
  stand: { source: "card", port_adapter_problem: null, ports: [1, 2].map((port) => ({ port, cables: [{ number: `ВО.91${port + 7}`, text: "SMA вилка – N вилка" }], permanent: [{ number: `ВО.91${port + 1}`, text: "3,5 мм вилка – 3,5 мм розетка" }], port_adapter: portAdapter(`ВО.91${port + 1}`) })) },
  ...extra }) as unknown as VnaBenchState;
const session = (extra: Partial<VnaBenchSession> = {}) => ({ id: "s1", version: 1, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-22T09:00:00+01:00", operator: "Контролёр", steps: [{ key: "calibration", status: "pending", result_text: null, refusal: null,
  finished_at: null }], command: null, items: [], checks: [], cables: [1, 2].map((port) => ({ port, cable: { number: `ВО.91${port + 7}` }, adapter: { number: `ВО.91${port + 1}` } })), ...extra }) as unknown as VnaBenchSession;

let now: VnaBenchState;
type Before = (opens: VnaBenchSessionInput, target: VnaBenchTarget) => Promise<VnaBenchPlan>;
const serve = (before: Before) => ({
  before: vi.spyOn(vnaBenchApi, "planBefore").mockImplementation(before), plan: vi.spyOn(vnaBenchApi, "plan").mockImplementation(async () => plan()),
  open: vi.spyOn(vnaBenchApi, "startSession").mockImplementation(async () => (now = state({ session: session() }))), preview: vi.spyOn(vnaBenchApi, "preview").mockImplementation(async () => now) });
beforeEach(() => {
  now = state();
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => now);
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

it("the PC is off, then on: the words about it leave the console, and the plan is not asked again", async () => {
  now = state({ device: { ...DEVICE, refusal: { code: "x", message: "S2VNA не запущена" } } });
  const api = serve(async () => early(plan(), { code: "agent_offline", message: "Агент на ПК прибора не отвечает" }));
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    render(<VnaBench canEdit />);
    await scan(kb);
    await scheme();
    now = state();
    await vi.advanceTimersByTimeAsync(15000);
    await waitFor(() => expect(document.querySelector(".vb-lamp")).toHaveTextContent("Сеанс не открыт"));
    await waitFor(() => expect(screen.queryByText(/Агент на ПК прибора не отвечает/)).not.toBeInTheDocument());
  } finally { vi.useRealTimers(); }
  expect(api.before).toHaveBeenCalledTimes(1);
});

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
});

const partners = [{ ...choice("p1", "ВО.975"), text: "SMA розетка – TNC розетка" }, { ...choice("p2", "ВО.974"), text: "SMA вилка – TNC розетка" }];
it("a pair is chosen before the calibration: the chooser is the main key, the plan follows, and the session opens with the pair still chosen", async () => {
  const said = "Сторона 2 изделия (TNC вилка) не стыкуется с портом 2 — измерьте изделие в паре";
  const api = serve(async (_opens, target) => early((target as { pair_with?: string }).pair_with ? plan({ adapters: [], pair_series: "TNC", pair_choices: partners })
    : plan({ adapters: [], pair_series: "TNC", pair_choices: partners, refusal: { code: "no_adapter", message: said } })));
  api.plan.mockImplementation(async () => plan({ adapters: [], pair_series: "TNC", pair_choices: partners }));
  render(<VnaBench canEdit />);
  await scan(si);
  expect(await ahead()).toHaveTextContent(said);
  await waitFor(() => expect(primary()).toEqual(["Выбрать парный переход"]));
  expect(document.querySelector(".vb-steps li[aria-current]")).toHaveTextContent("Выбрать парный переход");   // первый шаг и клавиша — об одном
  fireEvent.click(screen.getByRole("button", { name: "Выбрать парный переход" }));
  fireEvent.click(await screen.findByRole("button", { name: "Взять в пару ВО.975" }));
  await waitFor(() => expect(api.before).toHaveBeenLastCalledWith({}, expect.objectContaining({ pair_with: "p1" })));
  await waitFor(async () => expect((await scheme()).querySelector("svg")).toHaveTextContent("ВО.975"));
  await waitFor(() => expect(primary()).toEqual(["Открыть сеанс"]));
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс" }));
  await waitFor(() => expect(api.plan).toHaveBeenCalledWith("s1", expect.objectContaining({ pair_with: "p1" })));
  expect(api.open).toHaveBeenCalledExactlyOnceWith({});
});

/* Форма ответа — как у сервера на стенде владельца: оба порта кончаются вилкой, к паре нужен ещё «розетка – розетка» на порт 1. */
const unfit = (port: number, adapters: object[]) => ({ port, item_face: "SMA вилка", port_face: "3,5 мм вилка", on_port: "ВО.912", fits: false, reason: "не стыкуется", adapters });
const fit = (port: number) => ({ port, item_face: "SMA розетка", port_face: "3,5 мм вилка", on_port: "ВО.913", fits: true, reason: "", adapters: [] });
const pairAnswer = (target: VnaBenchTarget) => { const { pair_with, left } = target as { pair_with?: string; left?: unknown[] | null }, sides = { pair_series: "TNC", pair_choices: partners };
  return !pair_with ? plan({ adapters: null, ...sides, refusal: { code: "no_adapter", message: "нужна пара" } })
    : left?.length ? plan({ adapters: [adapter("a4", "ВО.914", "A")], ...sides, stand: { can_build: true, reason: "", ports: [fit(1), fit(2)] } })
      : plan({ adapters: null, ...sides, stand: { can_build: false, reason: "не стыкуется", ports: [unfit(1, [{ ...choice("a9", "ВО.919"), measured: false }, choice("a4", "ВО.914")]), fit(2)] }, refusal: { code: "no_adapter", message: "поставьте переход (ВО.914)" } }); };
it.each(["no session", "a session not calibrated"])("%s: a chosen pair is planned with the measured adapter each port still needs", async (when) => {
  if (when !== "no session") now = state({ session: session() });
  const api = serve(async (_opens, target) => early(pairAnswer(target)));
  api.plan.mockImplementation(async (_id, target) => pairAnswer(target));
  render(<VnaBench canEdit />);
  await scan(si);
  fireEvent.click(await screen.findByRole("button", { name: "Выбрать парный переход" }));
  fireEvent.click(await screen.findByRole("button", { name: "Взять в пару ВО.975" }));
  await waitFor(async () => expect(await cells()).toContain("TST-914"));
  const asked = (when === "no session" ? api.before : api.plan) as unknown as { mock: { calls: unknown[][] } };
  expect(asked.mock.calls.at(-1)![1]).toMatchObject({ pair_with: "p1", left: [{ instrument_id: "a4", reversed: false }], right: null });
  expect(asked.mock.calls).toHaveLength(3);   // без пары, с парой, с переходом
  await new Promise((resolve) => setTimeout(resolve, 80));
  expect(asked.mock.calls).toHaveLength(3);   // и не по кругу
  expect(screen.getByRole("region", { name: "План замера" })).not.toHaveTextContent("Что мешает");
});

it("another adapter is taken before the calibration: the plan is asked with it, and the session keeps the choice", async () => {
  const api = serve(async (_opens, target) => early((target as { port1?: string }).port1 === "a6" ? plan({ adapters: [adapter("a6", "ВО.946", "A"), adapter("a5", "ВО.915", "B")] }) : plan()));
  render(<VnaBench canEdit />);
  await scan(kb);
  fireEvent.click(within(await scheme()).getByRole("button", { name: "Другой вместо ВО.914" }));
  const window_ = await screen.findByRole("dialog", { name: "ВО.914 на порту 1" });
  expect(within(window_).queryByRole("button", { name: "Поставить ВО.914" })).not.toBeInTheDocument();   // он уже в плане
  fireEvent.click(within(window_).getByRole("button", { name: "Поставить ВО.946" }));
  await waitFor(async () => expect(await cells()).toContain("TST-946"));
  expect(api.before.mock.calls.some((call) => (call[1] as { port1?: string }).port1 === "a6")).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс для КБ" }));
  await waitFor(() => expect(api.plan).toHaveBeenCalledWith("s1", expect.objectContaining({ port1: "a6" })));
});

it("a side still needs one more adapter: the planned ones are drawn, the joint is crossed out, and the added one goes after them, not instead", async () => {
  const chain = (target: VnaBenchTarget) => ((target as { right?: { instrument_id: string }[] | null }).right ?? []).map((one) => one.instrument_id);
  const both = [adapter("a4", "ВО.914", "A"), adapter("a5", "ВО.915", "B")], end = { ...choice("p3", "ВО.973"), text: "SMA вилка – TNC розетка" };
  const api = serve(async (_opens, target) => early(!(target as { left?: unknown }).left ? plan({ adapters: null, fixture_suggestion: { left: [{ instrument_id: "a4", reversed: false }], right: [{ instrument_id: "a5", reversed: false }], choices: { left: [], right: [] } }, refusal: { code: "no_adapter", message: "нужны переходы" } })
    : chain(target).includes("p3") ? plan({ adapters: [...both, adapter("p3", "ВО.973", "B")], stand: { can_build: true, reason: "", ports: [fit(1), fit(2)] } })
      : plan({ adapters: both, stand: { can_build: false, reason: "", ports: [fit(1), unfit(2, [end])] }, refusal: { code: "no_adapter", message: "поставьте переход (ВО.973)" } })));
  render(<VnaBench canEdit />);
  await scan(si);
  await waitFor(async () => expect(await cells()).toEqual(expect.arrayContaining(["TST-914", "TST-915"])));
  expect((await scheme()).querySelectorAll(".clash")).toHaveLength(1);
  await waitFor(() => expect(primary()).toEqual(["Поставить переход на порт 2"]));
  fireEvent.click(within(await scheme()).getByRole("button", { name: "Поставить переход на порт 2" }));   // «+ На порт 2» на самом стыке
  fireEvent.click(await screen.findByRole("button", { name: "Поставить ВО.973" }));
  await waitFor(async () => expect(await cells()).toContain("TST-973"));
  expect(chain(api.before.mock.calls.at(-1)![1])).toEqual(["a5", "p3"]);
  expect((await scheme()).querySelector(".clash")).toBeNull();
});

it("«Другой» that the server does not take stays open with the reason; the scheme and the item are as before", async () => {
  const no = "Выбранный переход не подходит к порту 1";
  const api = serve(async (_opens, target) => early((target as { port1?: string }).port1 ? plan({ adapters: null, refusal: { code: "invalid", message: no } }) : plan()));
  render(<VnaBench canEdit />);
  await scan(kb);
  fireEvent.click(within(await scheme()).getByRole("button", { name: "Другой вместо ВО.914" }));
  const window_ = await screen.findByRole("dialog", { name: "ВО.914 на порту 1" });
  fireEvent.click(within(window_).getByRole("button", { name: "Поставить ВО.946" }));
  expect(await within(window_).findByRole("alert")).toHaveTextContent(no);
  fireEvent.click(within(window_).getByRole("button", { name: "Закрыть" }));
  expect(await cells()).toContain("TST-914");
  expect(screen.getByRole("region", { name: "План замера" })).not.toHaveTextContent("Что мешает");
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс для КБ" }));
  await waitFor(() => expect(api.plan).toHaveBeenCalled());
  expect(api.plan.mock.calls[0][1]).not.toHaveProperty("port1");   // неподошедшее в сеанс не едет
});

it("a pair whose port 1 adapter was changed by hand: the session opens with that very adapter, not with the first measured one", async () => {
  const pairOf = (target: VnaBenchTarget) => { const left = (target as { left?: { instrument_id: string }[] }).left?.[0]?.instrument_id;
    return left ? { ...pairAnswer(target), adapters: [adapter(left, left === "a6" ? "ВО.946" : "ВО.914", "A")], stand: { can_build: true, reason: "", ports: [{ ...fit(1), adapters: [] }, fit(2)] }, fixture_suggestion: null } as unknown as VnaBenchPlan : pairAnswer(target); };
  const api = serve(async (_opens, target) => early(pairOf(target)));
  api.plan.mockImplementation(async (_id, target) => pairOf(target));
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
  expect(api.plan.mock.calls.every((call) => (call[1] as { left?: { instrument_id: string }[] }).left?.[0].instrument_id === "a6")).toBe(true);
  await waitFor(async () => expect(await cells()).toContain("TST-946"));
});

it("a session opened with a port off is closed after a reload: one question, about the bare СИ, and the adapters of the plan stay in the target", async () => {
  now = state({ session: session({ cables: [{ port: 1, cable: { number: "ВО.918" }, adapter: { number: "ВО.912" } }, { port: 2, cable: { number: "ВО.919" }, adapter: null }] as never }) });
  now.stand!.ports!.forEach((port, index) => { port.port_adapter = { ...port.port_adapter!, now: index ? "without" : "with" }; });
  const offer = { left: [{ instrument_id: "a4", reversed: false }], right: [], choices: { left: [choice("a4", "ВО.914")], right: [] } };
  const answer = (target: VnaBenchTarget) => (target as { left?: unknown }).left ? plan({ adapters: [adapter("a4", "ВО.914", "A")] }) : plan({ adapters: [], fixture_suggestion: offer });
  const api = serve(async (_opens, target) => early(answer(target)));
  api.plan.mockImplementation(async (_id, target) => answer(target));
  vi.spyOn(vnaBenchApi, "close").mockImplementation(async () => (now = state()));
  render(<VnaBench canEdit />);
  await scan(si);
  await waitFor(async () => expect(await cells()).toContain("TST-914"));
  fireEvent.click(screen.getByRole("button", { name: "Закрыть сеанс", hidden: true }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Закрыть сеанс?" })).getByRole("button", { name: "Закрыть сеанс" }));
  await waitFor(() => expect(api.before).toHaveBeenCalledTimes(2));
  await new Promise((resolve) => setTimeout(resolve, 60));
  expect(api.before.mock.calls.map((call) => (call[1] as { left?: unknown }).left)).toEqual([undefined, [{ instrument_id: "a4", reversed: false }]]);
  expect(await cells()).toContain("TST-914");
  expect(screen.getByRole("region", { name: "План замера" })).not.toHaveTextContent("Не нужна");
});

/* Сеанс открыт, калибровки нет: что главное. Переход порта — внутри калибровки, он раньше неё; пара — после. */
const openSession = async (answer: (target: VnaBenchTarget) => VnaBenchPlan, target: VnaBenchTarget) => {
  now = state({ session: session() });
  const api = serve(async () => early(plan()));
  api.plan.mockImplementation(async (_id, asked) => answer(asked));
  render(<VnaBench canEdit />);
  await scan(target);
  await waitFor(() => expect(api.plan).toHaveBeenCalled());
  fireEvent.click(await screen.findByLabelText(/Разъёмы осмотрены/));
  return api;
};
it("a session not calibrated and a pair to choose: «Откалибровать АКМ» is the main key, the pair is beside it", async () => {
  await openSession(pairAnswer, si);
  expect(await screen.findByRole("button", { name: "Выбрать парный переход" })).toHaveClass("secondary");
  expect(primary()).toEqual(["Откалибровать АКМ"]);
});
it("a session not calibrated and a port that needs an adapter: that adapter comes first", async () => {
  await openSession(() => plan({ adapters: [], stand: { can_build: false, reason: "не стыкуется", ports: [unfit(1, [choice("a4", "ВО.914")]), fit(2)] }, refusal: { code: "no_adapter", message: "поставьте переход (ВО.914)" } }), si);
  await waitFor(() => expect(primary()).toEqual(["Поставить переход на порт 1"]));
  expect(screen.getByRole("button", { name: "Откалибровать АКМ" })).toHaveClass("secondary");
});
it("a session not calibrated: turning an adapter on the stand does not touch the pair that is only planned", async () => {
  const link = (reversed: boolean) => ({ source: "session", stored: true, ports: state().stand!.ports, links: [{ port: 1, unused: null, links: [{ instrument_id: "a7", number: "ВО.977", name: "", text: FF, reversed, turnable: true, source: "carried-over", set_at: null, confirmed: false, carried_over: true, status: null,
    f_max_ghz: null, resource_used: null, resource_limit: null, control_due: null, problem: null }] }, { port: 2, unused: null, links: [] }] });
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const api = await openSession(pairAnswer, si);
    fireEvent.click(await screen.findByRole("button", { name: "Выбрать парный переход" }));
    fireEvent.click(await screen.findByRole("button", { name: "Взять в пару ВО.975" }));
    await waitFor(async () => expect(await cells()).toContain("TST-914"));
    const asked = api.plan.mock.calls.length;
    now = state({ session: session({ version: 2 }), stand: link(true) });
    await vi.advanceTimersByTimeAsync(15000);
    expect(api.plan).toHaveBeenCalledTimes(asked);
    expect(await cells()).toContain("TST-914");
  } finally { vi.useRealTimers(); }
});

it.each([["not calibrated", "pending"], ["calibrated", "passed"]])("a session %s: the second item is scanned while the plan of the first is on its way — the field does not wait, the first answer is dropped", async (_when, status) => {
  now = state({ session: session({ steps: [{ key: "calibration", status, result_text: null, refusal: null, finished_at: null }] as never }), ...(status === "passed" ? { calibration: { valid: true, calibrated_at: "2026-12-22T09:00:00+01:00", valid_until: "2099-12-22T19:00:00+01:00", reason: null, temperatures: null } } : {}) });
  const api = serve(async () => early(plan())), answers: ((value: VnaBenchPlan) => void)[] = [];
  api.plan.mockImplementation((_id, target) => (target as { position?: number }).position === 3 ? new Promise((resolve) => { answers.push(resolve); }) : Promise.resolve(plan({ adapters: [adapter("a6", "ВО.946", "A")] })));
  render(<VnaBench canEdit />);
  await scan(kb);
  await waitFor(() => expect(answers).toHaveLength(1));
  await scan({ ...kb, position: 4, serial: "FRX.990К.КБ2.4" } as VnaBenchTarget);
  const drawn = () => document.querySelector(".vna-bench")!;
  await waitFor(() => expect(drawn()).toHaveTextContent("TST-946"));
  answers[0](plan());
  await new Promise((resolve) => setTimeout(resolve, 60));
  expect(drawn()).toHaveTextContent("TST-946");
  expect(drawn()).not.toHaveTextContent("TST-914");
  expect(api.preview.mock.calls.every((call) => (call[2] as { position: number }).position === 4)).toBe(true);
});

it("the advice about ports is still being asked for the first item when the second is scanned: its answer advises nobody", async () => {
  let late: (value: VnaBenchPlan) => void = () => {};
  const refused = plan({ refusal: { code: "adapter_uncharacterized", message: "файл не покрывает полосу" } });
  const api = serve((opens, target) => (target as { position?: number }).position === 4 ? Promise.resolve(early(plan())) : opens.without_port_adapter ? new Promise((resolve) => { late = resolve; }) : Promise.resolve(early(refused)));
  now = state({ session: session() });
  api.plan.mockImplementation(async (_id, target) => (target as { position?: number }).position === 4 ? plan() : refused);
  render(<VnaBench canEdit />);
  await scan(kb);
  await waitFor(() => expect(api.before).toHaveBeenCalledTimes(1));   // другой набор спрашивают у `/plan` и при открытом сеансе
  await scan({ ...kb, position: 4, serial: "FRX.990К.КБ2.4" } as VnaBenchTarget);
  await waitFor(async () => expect(await cells()).toContain("TST-914"));
  late(early(plan()));
  await new Promise((resolve) => setTimeout(resolve, 60));
  expect(api.before).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("region", { name: "План замера" })).not.toHaveTextContent("Переходы портов");
});

it("the calibration has expired: the plan stands above the curves measured before it, not instead of them", async () => {
  const measured = { id: "i1", version: 1, target: { ...kb, position: 2, serial: "FRX.990К.КБ2.2" }, plan: plan(), connections_total: 1, connections: [{ no: 1, status: "passed", max_vswr: 1.2, max_mhz: 900, measured_at: "2026-12-22T09:30:00+01:00" }], trace: [{ mhz: 1, vswr: 1.1 }, { mhz: 6000, vswr: 1.2 }],
    verdict: { code: "pass", worst_vswr: 1.2, worst_mhz: 900, norm_vswr: 1.35, uncertainty: 0.02, reason: null, final: true }, refusal: null, recorded_at: "2026-12-22T09:31:00+01:00", recorded_to: "изделие", label_instrument_id: null };
  now = state({ session: session({ steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null, finished_at: null }] as never, items: [measured] as never }), calibration: { valid: false, calibrated_at: "2026-12-22T09:00:00+01:00", valid_until: "2026-12-22T19:00:00+01:00", reason: "истекла", temperatures: null } });
  serve(async () => early(plan()));
  render(<VnaBench canEdit />);
  await scan(kb);
  const panel = await ahead(), chart = await screen.findByRole("region", { name: "График КСВН" });
  expect(panel.compareDocumentPosition(chart) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});

const noFile = "Переход ВО.915: файл снят до 5 000 МГц, норма изделия — до 6 000 МГц";
it("the file of an adapter does not cover the band: the reason is said, the key of the session steps back, and the set of ports that helps is one press away", async () => {
  const api = serve(async (opens) => early(opens.without_port_adapter?.includes(2) ? plan({ adapters: [adapter("a4", "ВО.914", "A")] }) : plan({ refusal: { code: "adapter_uncharacterized", message: noFile } })));
  render(<VnaBench canEdit />);
  await scan(kb);
  expect(await screen.findByText(noFile)).toBeInTheDocument();
  expect(await cells()).toContain("не годится");
  expect(await screen.findByText(/^Снимите переход ВО\.913 с порта 2 до калибровки/)).toBeInTheDocument();
  expect(primary()).toEqual(["Сделать так"]);
  expect(api.before.mock.calls.map((call) => call[0].without_port_adapter)).toEqual([undefined, [1], [2]]);
  fireEvent.click(screen.getByRole("button", { name: "Сделать так" }));
  await waitFor(() => expect(screen.queryByText(noFile)).not.toBeInTheDocument());
  await waitFor(() => expect(primary()).toEqual(["Открыть сеанс для КБ"]));
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс для КБ" }));
  await waitFor(() => expect(api.open).toHaveBeenCalledWith(expect.objectContaining({ without_port_adapter: [2] })));
});

it("no norm in the ЭТК: the reason itself stands by the key, which no longer invites; other ports would not help and are not asked, nothing is drawn", async () => {
  const api = serve(async () => early({ ...plan({ adapters: [], norm_vswr: null, refusal: { code: "no_norm", message: "План замера КБ не готов: в ЭТК нет нормы КСВН" } }), band_mhz: null, points: null, ifbw_hz: null, power_dbm: null } as VnaBenchPlan));
  render(<VnaBench canEdit />);
  await scan(kb);
  await waitFor(() => expect(document.querySelector(".vb-read")).toHaveTextContent("План замера КБ не готов: в ЭТК нет нормы КСВН."));
  expect(screen.getAllByText(/в ЭТК нет нормы КСВН/)).toHaveLength(1);
  expect(screen.queryByRole("region", { name: "План замера" })).not.toBeInTheDocument();
  expect(primary()).toEqual([]);
  expect(screen.getByRole("button", { name: "Открыть сеанс для КБ" })).toBeEnabled();   // сеанс для другого изделия открыть можно
  expect(document.querySelector(".vb-item")).toHaveTextContent("Норма КСВН—");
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

it("a session is open but not calibrated: the plan is the session's own, and the window sends the instrument nothing", async () => {
  now = state({ session: session() });
  const api = serve(async () => early(plan()));
  render(<VnaBench canEdit />);
  await scan(kb);
  expect(await cells()).toContain("TST-914");
  expect(api.plan).toHaveBeenCalledTimes(1);
  expect(api.before).not.toHaveBeenCalled();
  expect(api.preview).not.toHaveBeenCalled();
});

it("the answer about the first item comes after the second one is scanned: it is not taken; an answer to a closed window goes nowhere", async () => {
  const answers: ((value: VnaBenchPlan) => void)[] = [];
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
  expect(vnaBenchApi.planBefore).toHaveBeenCalledTimes(3);   // и другие наборы портов уже не спрашивает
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

const ports = (off: (1 | 2)[], ok = true): StandPortChoice => ({ off: { 1: off.includes(1), 2: off.includes(2) }, options: { 1: portAdapter("ВО.912"), 2: { ...portAdapter("ВО.913"), without: { ok, reason: ok ? "" : "нельзя" } } } as never, locked: false, note: "", problem: "" });
it("which sets of ports are tried and how the advice is worded", () => {
  expect(otherSets(ports([]))).toEqual([[1], [2], [1, 2]]);
  expect(otherSets(ports([2]))).toEqual([[], [1, 2], [1]]);
  expect(otherSets(ports([], false))).toEqual([[1]]);
  expect(otherSets(null)).toEqual([]);
  expect(portsWords(ports([]), [1, 2])).toBe("Снимите переход ВО.912 с порта 1 и снимите переход ВО.913 с порта 2");
  expect(portsWords(ports([2]), [])).toBe("Поставьте переход ВО.913 на порт 2");
});

it("the item's own refusal and the closed session are told apart; an old answer without the field stays as it was", () => {
  const own = { code: "no_adapter", message: "нет перехода" }, off = { code: "agent_offline", message: "ПК молчит" };
  expect(readAhead(early(plan(), off))).toMatchObject({ plan: { refusal: null }, closed: off });
  expect(readAhead(early(plan({ refusal: own }), off))).toMatchObject({ plan: { refusal: own }, closed: off });
  expect(readAhead(early(plan({ refusal: own })))).toMatchObject({ plan: { refusal: own }, closed: null });
  expect(readAhead(plan({ refusal: own }))).toMatchObject({ plan: { refusal: own }, closed: null });
  expect(unknownRoute(new ApiError("Изделие не найдено", 404))).toBe(false);
  expect(unknownRoute(new ApiError("Not Found", 404))).toBe(true);
});

it("a choice made by hand lives in the target of its kind", () => {
  const link = [{ instrument_id: "a6", source: "picked" as const }], own = { kind: "adhoc", connector_a: "A", connector_b: "B", cable: "C", length_mm: 100, name: "" } as VnaBenchTarget;
  expect(withChosen(kb, plan(), 2, link)).toMatchObject({ port2: "a6" });
  expect(withChosen({ ...si, right: [{ instrument_id: "a5" }] } as VnaBenchTarget, plan(), 1, [{ ...link[0], reversed: true }])).toMatchObject({ left: [{ instrument_id: "a6", reversed: true }], right: [{ instrument_id: "a5" }] });
  expect(withChosen(own, plan(), 1, link)).toMatchObject({ chain1: ["a6"], chain2: ["a5"] });
  expect(bareTarget({ ...si, left: null, right: null, pair_with: "p1" } as VnaBenchTarget)).toEqual({ ...si, pair_with: "p1" });
  expect(correctionAhead({ ...si, pair_with: "p1" } as VnaBenchTarget, plan({ adapters: [] }), () => "")?.text).toBe("Не нужна: пара встаёт на порты без переходов");
});
