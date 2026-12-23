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
  await waitFor(async () => expect(await cells()).toContain("SMA розетка".length ? "ADP1A-35F-35F" : ""));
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
  expect(api.before).toHaveBeenLastCalledWith(expect.anything(), expect.objectContaining({ port1: "a6" }));
  fireEvent.click(screen.getByRole("button", { name: "Открыть сеанс для КБ" }));
  await waitFor(() => expect(api.plan).toHaveBeenCalledWith("s1", expect.objectContaining({ port1: "a6" })));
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

it("no norm in the ЭТК: other ports would not help and are not asked; nothing is drawn that will not be measured", async () => {
  const api = serve(async () => early({ ...plan({ adapters: [], refusal: { code: "no_norm", message: "План замера КБ не готов: в ЭТК нет нормы КСВН" } }), band_mhz: null } as unknown as VnaBenchPlan));
  render(<VnaBench canEdit />);
  await scan(kb);
  expect(await screen.findByText("План замера КБ не готов: в ЭТК нет нормы КСВН")).toBeInTheDocument();
  expect(screen.queryByRole("group", { name: "Цепочка замера" })).not.toBeInTheDocument();
  expect(document.querySelector(".vb-read")).toHaveTextContent("Изделие сейчас не измерить: причина под схемой.");
  expect(api.before).toHaveBeenCalledTimes(1);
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
  expect(await screen.findByText(/План замера не прочитан: Сервер не ответил/)).toBeInTheDocument();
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
