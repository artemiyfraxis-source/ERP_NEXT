import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError, productionApi } from "./api";
import { VnaBench } from "./VnaBench";
import { fixtureChain, vnaBenchApi, type VnaBenchPlan, type VnaBenchState, type VnaBenchTarget, type VnaPlanBefore, type VnaStandLinkInput } from "./vnaBenchApi";

/* Выбор до сеанса против стенда сеанса — СИ и пара. Сервер здесь — модель настоящего; правила взяты из него:
   - прежний стенд приходит «из прошлого раза» (`carried_stand`), до подтверждения порт в подбор не идёт (`selectable_links`);
   - стоящее подбирается первым, только если годно всё: файл действует, концы стыкуются (`reaching`), иначе — первый снятый (`_fixture_suggestion`);
   - названное целью: один переход на одно место, стыкуется (`not_mating`), файл действует (`adapter_uncharacterized`), порт не пуст (`no_adapter`);
     сторона — как стоит, а сказанная иначе — отказ (`_refuse_other_side`);
   - запись стенда и замер сверяют версию сеанса; замер сверяет `chain_token` показанного плана (`_refuse_changed_chain`), а стенд — нет.
   Поэтому окно не должно дойти до «Измерить» с поправкой перехода, который не стоит или не подтверждён. Данные выдуманные. */

vi.mock("./vnaQueueApi", async (original) => ({ ...await original<typeof import("./vnaQueueApi")>(), loadVnaQueue: () => new Promise(() => {}) }));
type Port = 1 | 2;
const NUMBER: Record<string, string> = { a4: "ВО.914", a5: "ВО.915", a6: "ВО.946", a7: "ВО.947", a8: "ВО.948", late: "ВО.931", bnc: "ВО.932" }, FF = "3,5 мм розетка – 3,5 мм розетка";
const card = (id: string) => ({ instrument_id: id, number: NUMBER[id], name: "Переход", text: FF, article: "ADP1A-35F-35F", serial_number: `TST-${NUMBER[id].slice(-3)}`, grn: "", reversed: false, turnable: true });
const TARGETS = {
  "КБ": { kind: "assembly", task_id: "t1", task_number: "ПЗ-1", position: 3, serial: "FRX.990К.КБ2.3", name: "Кабель", item: "КБ2", operation_id: "op" },
  "СИ": { kind: "instrument", instrument_id: "x1", number: "ВО.950", name: "Переход", serial_number: null },
  "своя сборка": { kind: "adhoc", connector_a: "SMA-C316P", connector_b: "SMA-CR316P", cable: "RG-316", length_mm: 300, name: "Сборка" },
  "пара": { kind: "instrument", instrument_id: "x1", number: "ВО.950", name: "Переход", serial_number: null, pair_with: "p1", pair_number: "ВО.975" },
} as unknown as Record<string, VnaBenchTarget>;
type Kind = keyof typeof TARGETS;

/** Стенд сеанса: `carried` — из прошлого раза, ещё не подтверждено. ВО.931 — контроль просрочен, ВО.932 — с изделием не стыкуется. */
type Link = { id: string; reversed: boolean };
let stand: Record<Port, { links: Link[]; carried: boolean }>, open: false | "ready", version: number, swept: Record<Port, Link[]> | null, items: object[], due: object[];
const fileHolds = (id: string) => id !== "late", reaches = (id: string, ghz: number) => id !== "a6" || ghz <= 10, mates = (id: string) => id !== "bnc", idsOn = (port: Port) => stand[port].links.map((one) => one.id);
const refuse = (code: string, message: string) => new ApiError(message, 409, { code, message });
const DEVICE = { pc_name: "ПК", agent_online: true, vna_online: true, instrument_number: "ВО.902", instrument_id: "v", model: "Planar", serial: "1", s2vna_ready: true, warmup_min: 90, refusal: null };
const portAdapter = (number: string) => ({ instrument_id: number, number, name: "Переход", text: "3,5 мм вилка – 3,5 мм розетка", article: "", serial_number: "", grn: "", with: { ok: true, reason: "" }, without: { ok: true, reason: "" }, now: open ? "with" : null });
const state = (): VnaBenchState => ({ device: DEVICE, due, calibration: { valid: Boolean(open), calibrated_at: open ? "2026-12-22T09:00:00+01:00" : null, valid_until: open ? "2099-12-22T19:00:00+01:00" : null, reason: null, temperatures: null },
  stand: { source: open ? "session" : "card", stored: Boolean(open), port_adapter_problem: null, ports: [1, 2].map((port) => ({ port, cables: [{ number: `ВО.91${port + 7}`, text: "SMA вилка – N вилка" }], permanent: [{ number: `ВО.91${port + 1}`, text: "3,5 мм вилка – 3,5 мм розетка" }], port_adapter: portAdapter(`ВО.91${port + 1}`) })),
    ...(open ? { links: ([1, 2] as const).map((port) => ({ port, unused: null, links: stand[port].links.map(({ id, reversed }) => ({ ...card(id), reversed, source: stand[port].carried ? "carried-over" : "picked", set_at: "2026-12-22T09:05:00+01:00", confirmed: !stand[port].carried, carried_over: stand[port].carried, status: null,
      f_max_ghz: null, resource_used: null, resource_limit: null, control_due: null, problem: null })) })) } : {}) },
  session: open ? { id: "s1", version, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-22T09:00:00+01:00", operator: "Контролёр", steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null, finished_at: null }], command: null, items, checks: [],
    cables: [1, 2].map((port) => ({ port, cable: { number: `ВО.91${port + 7}` }, adapter: { number: `ВО.91${port + 1}` } })) } : null }) as unknown as VnaBenchState;

const sideOf = (target: VnaBenchTarget, port: Port) => target.kind === "instrument" ? target[port === 1 ? "left" : "right"] : undefined;
const named = (target: VnaBenchTarget, port: Port) => fixtureChain(sideOf(target, port)).map((one) => one.instrument_id);
const selectable = (port: Port): Link[] => open && !stand[port].carried ? stand[port].links : [];
/** Чем закрыть порт: стыкуются, снятые — первыми. */
const closing = (port: Port) => (port === 1 ? ["a4", "a5", "a6", "a8"] : ["a5", "a4", "a7", "a8"]).filter(mates).map((id) => ({ ...card(id), measured: fileHolds(id) }));
function suggestion(): Record<Port, Link[]> {
  const mounted = (port: Port) => selectable(port).length > 0 && selectable(port).every((one) => fileHolds(one.id) && mates(one.id)) ? selectable(port) : null, out = { 1: [], 2: [] } as Record<Port, Link[]>;
  for (const port of [1, 2] as const) { const taken = [...out[1], ...(mounted(1) ?? []), ...(mounted(2) ?? [])].map((one) => one.id), pick = closing(port).find((one) => one.measured && !taken.includes(one.instrument_id));
    out[port] = mounted(port) ?? (pick ? [{ id: pick.instrument_id, reversed: false }] : []); }
  return out;
}
/** Цепочка плана и отказ — как `_plan` для СИ и пары. */
function judge(target: VnaBenchTarget): { chain: Record<Port, Link[]>; refusal: { code: string; message: string } | null } {
  const said = (port: Port) => fixtureChain(sideOf(target, port)), stands = (port: Port, id: string) => selectable(port).find((one) => one.id === id)?.reversed;
  const chain = { 1: [], 2: [] } as Record<Port, Link[]>;
  for (const port of [1, 2] as const) chain[port] = said(port).map((one) => ({ id: one.instrument_id, reversed: stands(port, one.instrument_id) ?? one.reversed ?? false }));
  const every = [...chain[1], ...chain[2]].map((one) => one.id), other = ([1, 2] as const).flatMap((port) => said(port).filter((one) => one.reversed != null && stands(port, one.instrument_id) !== undefined && stands(port, one.instrument_id) !== one.reversed));
  const wrong = every.find((id) => !mates(id)), stale = every.find((id) => !fileHolds(id)), low = every.find((id) => !reaches(id, (target as { fmax_ghz?: number | null }).fmax_ghz ?? 6)), gap = ([1, 2] as const).filter((port) => !chain[port].length);
  return { chain, refusal: other.length ? { code: "stand_side_differs", message: "на стенде — другой стороной" } : new Set(every).size < every.length ? { code: "invalid", message: "Оснастка указана дважды — один экземпляр стоит в цепочке один раз" }
    : wrong ? { code: "not_mating", message: `${NUMBER[wrong]} не стыкуется с ВО.950` } : stale ? { code: "adapter_uncharacterized", message: `Сначала померьте переход ${NUMBER[stale]} заново: контроль просрочен` } : low ? { code: "adapter_uncharacterized", message: `Переход ${NUMBER[low]} снят только до 10 ГГц` }
      : gap.length ? { code: "no_adapter", message: `поставьте переход на порт ${gap.join(" и ")}` } : null };
}
const tokenOf = (chain: Record<Port, Link[]>) => JSON.stringify([chain[1], chain[2]]);
function answer(target: VnaBenchTarget): VnaBenchPlan {
  const { chain, refusal } = judge(target), pair = target.kind === "instrument" && Boolean(target.pair_with), free = suggestion(), fixtures = (port: Port) => free[port].map((one) => ({ instrument_id: one.id, reversed: one.reversed }));
  const bare = target.kind === "instrument" && !named(target, 1).length && !named(target, 2).length;
  return { screen_name: "ОТК", band_mhz: [1, 6000], points: 1601, ifbw_hz: 1000, power_dbm: 0, traces: [], norm_vswr: 1.35, norm_source: "ЭТК", uncertainty: 0.02, connection_hint: "", refusal, ...(refusal ? {} : { chain_token: tokenOf(chain) }),
    adapters: ([1, 2] as const).flatMap((port) => chain[port].map(({ id, reversed }) => ({ ...card(id), reversed, end: port === 1 ? "A" : "B", characterized: !refusal, side_to_port: (port === 1) === reversed ? 2 : 1 }))),
    ...(target.kind === "instrument" ? { stand: { can_build: chain[1].length > 0 && chain[2].length > 0, reason: "", ports: ([1, 2] as const).map((port) => ({ port, item_face: "SMA вилка", port_face: "3,5 мм розетка", on_port: "", fits: chain[port].length > 0 && chain[port].every((one) => mates(one.id)), reason: "", adapters: chain[port].length ? [] : closing(port).filter((one) => !chain[port === 1 ? 2 : 1].some((entry) => entry.id === one.instrument_id)) })) } } : {}),
    ...(pair ? { pair_series: "TNC", pair_choices: [{ ...card("a4"), instrument_id: "p1", number: "ВО.975", text: "SMA розетка – TNC розетка", measured: true }, { ...card("a5"), instrument_id: "p2", number: "ВО.976", text: "SMA розетка – TNC розетка", measured: true }] } : bare ? { fixture_suggestion: { left: fixtures(1), right: fixtures(2), choices: { left: closing(1), right: closing(2) } } } : {}),
  } as unknown as VnaBenchPlan;
}
/** КБ и своя сборка: переходы подбирает сервер, окно до сеанса только показывает. */
const usual = (target: VnaBenchTarget): VnaBenchPlan => target.kind === "instrument" ? answer(target) : ({ ...answer({ ...TARGETS["СИ"], left: [{ instrument_id: "a4", reversed: false }], right: [{ instrument_id: "a5", reversed: false }] } as VnaBenchTarget), stand: undefined,
  adapter_choices: { port1: closing(1), port2: closing(2) }, ...(target.kind === "adhoc" ? { chain: { manual: false, warnings: [], ports: [] } } : {}) }) as unknown as VnaBenchPlan;

let measured: ReturnType<typeof vi.spyOn>;
beforeEach(() => {
  open = false; version = 1; waiting = 0; swept = null; items = []; due = []; stand = { 1: { links: [], carried: false }, 2: { links: [], carried: false } };
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => state());
  vi.spyOn(vnaBenchApi, "targets").mockResolvedValue({ targets: [] });
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ rows: [], truncated: false });
  vi.spyOn(productionApi, "vswrTask").mockImplementation(() => new Promise(() => {}));
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: Object.keys(NUMBER).map((id) => ({ id, inventory_number: NUMBER[id], name: "Переход", article: "ADP1A-35F-35F", serial_number: `TST-${NUMBER[id].slice(-3)}`, warehouse_grn: "", files: [] })) } as never);
  vi.spyOn(vnaBenchApi, "planBefore").mockImplementation(served(async (_opens, target) => ({ ...usual(target), target_refusal: usual(target).refusal }) as unknown as VnaPlanBefore));
  vi.spyOn(vnaBenchApi, "plan").mockImplementation(served(async (_id, target) => usual(target)));
  vi.spyOn(vnaBenchApi, "preview").mockImplementation(served(async () => state()));
  vi.spyOn(vnaBenchApi, "startSession").mockImplementation(served(async () => { open = "ready"; return state(); }));
  vi.spyOn(vnaBenchApi, "stand").mockImplementation(served(async (_id: string, seen: number, port: 1 | 2, links: VnaStandLinkInput[]) => { const at = port as Port;
    if (seen !== version) throw refuse("stale", "Сеанс уже изменился");
    if (links.some((one) => idsOn(at === 1 ? 2 : 1).includes(one.instrument_id))) throw new ApiError("стоит на другом порту", 422, { code: "stand_refused", message: "Переход стоит на другом порту", problems: [{ instrument_id: links[0].instrument_id, port, code: "taken", text: "Переход стоит на другом порту" }] });
    stand[at] = { links: links.map((one) => ({ id: one.instrument_id, reversed: one.reversed ?? stand[at].links.find((was) => was.id === one.instrument_id)?.reversed ?? false })), carried: false }; version += 1; return state(); }));
  measured = vi.spyOn(vnaBenchApi, "measure").mockImplementation(served(async (_id: string, seen: number, target: VnaBenchTarget, plan: VnaBenchPlan | null) => {
    if (seen !== version) throw refuse("stale", "Сеанс уже изменился");
    const { chain, refusal } = judge(target);
    if (refusal) throw refuse(refusal.code, refusal.message);
    if (plan?.chain_token !== tokenOf(chain)) throw refuse("chain_changed", "Состав переходов изменился");
    swept = chain; version += 1;
    items = [{ id: `i${version}`, version: 1, target, plan, connections_total: 1, connections: [{ no: 1, status: "passed", max_vswr: 1.1, max_mhz: 900, measured_at: "2026-12-22T09:30:00+01:00" }], trace: [], verdict: { code: "pass", worst_vswr: 1.1, worst_mhz: 900, norm_vswr: 1.35, uncertainty: 0.02, reason: null, final: true },
      refusal: null, recorded_at: "2026-12-22T09:31:00+01:00", recorded_to: "карточка", label_instrument_id: null }];
    return state(); }));
});
afterEach(() => { vi.restoreAllMocks(); });

/** Все ответы модели получены и отрисованы: ждём сами ответы, а не время. */
let waiting = 0;
const served = <A extends unknown[], T>(run: (...args: A) => Promise<T>) => async (...args: A): Promise<T> => { waiting += 1; try { return await run(...args); } finally { waiting -= 1; } };
const quiet = async () => { do { await act(async () => {}); await waitFor(() => expect(waiting).toBe(0)); await act(async () => {}); } while (waiting); };
const primary = () => Array.from(document.querySelectorAll<HTMLButtonElement>(".vna-bench button.primary:not(:disabled)"));
// Поиск по роли в таком окне занимает десятки миллисекунд, а цепочек здесь полторы сотни.
const all = (selector: string, root: ParentNode = document) => Array.from(root.querySelectorAll<HTMLElement>(selector));
const button = (label: string | RegExp, root: ParentNode = document) => all("button", root).find((one) => { const text = one.getAttribute("aria-label") ?? one.textContent ?? ""; return typeof label === "string" ? text === label : label.test(text); });
/** Схема, на которой сейчас выбирают: до сеанса — замера, в сеансе — стенда. */
const scheme = () => { const found = all(`.vb-scheme[aria-label="${open ? "Цепочка подключения" : "Цепочка замера"}"]`)[0]; expect(found).toBeDefined(); return found; };
const find = (number: string) => vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [{ kind: "instrument", instrument_id: Object.keys(NUMBER).find((id) => NUMBER[id] === number)!, number, name: "Переход", serial_number: null } as VnaBenchTarget] });
async function scan(target: VnaBenchTarget) {
  vi.spyOn(vnaBenchApi, "resolve").mockResolvedValue({ candidates: [target] });
  fireEvent.change(await screen.findByLabelText("Скан этикетки или номер"), { target: { value: "номер" } });
  fireEvent.click(button("Найти")!);
}
/** Окно перехода на порту: ввести номер — «Поставить», или подтвердить стоящий. false — на схеме этого порта менять нечего или сервер отказал. */
async function putOn(port: Port, id: string): Promise<boolean> {
  const dialog = () => all("[role=dialog]")[0], shut = async () => { fireEvent.click(button("Закрыть", dialog())!); await waitFor(() => expect(dialog()).toBeUndefined()); };
  const rows = () => all("button", scheme()).filter((one) => /^(Изменить|Другой вместо) ВО/.test(one.getAttribute("aria-label") ?? ""));
  for (const row of rows()) {
    fireEvent.click(row);
    await waitFor(() => expect(dialog()).toBeDefined());
    if (!dialog().getAttribute("aria-label")?.endsWith(`на порту ${port}`)) { await shut(); continue; }
    const confirm = button(`Подтвердить ${NUMBER[id]}`, dialog());
    if (confirm) fireEvent.click(confirm);
    else { find(NUMBER[id]);
      fireEvent.change(dialog().querySelector("input[name=vna-stand-number]")!, { target: { value: NUMBER[id] } });
      fireEvent.click(button("Поставить", dialog())!); }
    await waitFor(() => expect(!dialog() || dialog().querySelector("[role=alert]")).toBeTruthy());
    if (!dialog()) return true;
    await shut();
    return false;
  }
  return false;
}
const CHOSEN: Record<Port, string> = { 1: "a6", 2: "a7" };
async function choose(kind: Kind, ports: readonly Port[]) {
  render(<VnaBench canEdit />);
  await scan(TARGETS[kind]);
  await waitFor(() => expect(scheme()).toHaveTextContent("TST-914"));
  for (const port of ports) { expect(await putOn(port, CHOSEN[port])).toBe(true); await waitFor(() => expect(scheme()).toHaveTextContent(`TST-${NUMBER[CHOSEN[port]].slice(-3)}`)); }
}
async function openSession(left: string[], right: string[]) {
  stand = { 1: { links: left.map((id) => ({ id, reversed: false })), carried: left.length > 0 }, 2: { links: right.map((id) => ({ id, reversed: false })), carried: right.length > 0 } };
  fireEvent.click(await waitFor(() => { const key = primary()[0]; expect(key).toHaveTextContent(/^Открыть сеанс/); return key; }));
  await waitFor(() => expect(vnaBenchApi.plan).toHaveBeenCalled());
  await quiet();
}
/** Окно сказало, что мерить нельзя: лампа или отказ на пульте. */
const stopped = () => /Замер невозможен/.test(document.querySelector(".vb-lamp")?.textContent ?? "") || document.querySelector(".vb-read .error-banner") ? document.querySelector(".vb-read")?.textContent ?? "" : "";
/** Жмём главную клавишу, пока она не «Измерить»; по дороге проверяем правило. "" — измерено, иначе — чем окно объясняет, что мерить нельзя. */
async function toMeasure(ports: readonly Port[]): Promise<string> {
  for (let press = 0; press < 6; press += 1) {
    await quiet();
    // Или клавиша, которую можно нажать, или слова, почему нельзя: пустое место — ни то ни другое, его ждём.
    const key = await waitFor(() => { const keys = primary(); expect(keys.length).toBeLessThanOrEqual(1); if (!keys.length) expect(stopped()).not.toBe(""); return keys[0] as HTMLButtonElement | undefined; });
    if (!key) return stopped();
    const text = key.textContent ?? "", wrong = ports.filter((port) => idsOn(port).join() !== CHOSEN[port]);
    if (text === "Подтвердить стенд") expect(wrong, "«Подтвердить стенд», пока выбор называет другой переход").toEqual([]);
    if (text.startsWith("Измерить")) expect(wrong, "«Измерить», пока выбранное не стоит").toEqual([]);
    fireEvent.click(key);
    if (text.startsWith("Измерить")) { await waitFor(() => expect(swept).not.toBeNull()); await quiet(); return ""; }
  }
  throw new Error(`клавиши ходят по кругу: ${primary().map((one) => one.textContent).join()} | ${JSON.stringify(stand)}`);
}

const BEFORE = { "пусто": [[], []], "тот же": [["a6"], ["a7"]], "другой": [["a4"], ["a5"]], "выбранные наоборот": [["a7"], ["a6"]], "подобранный и выбранный наоборот": [["a5"], ["a6"]], "контроль просрочен": [[], ["late"]], "не стыкуется": [["bnc"], []] } as Record<string, [string[], string[]]>;
const chains = (["СИ", "пара"] as Kind[]).flatMap((kind) => Object.keys(BEFORE).flatMap((before) => ([[1], [2], [1, 2]] as Port[][]).flatMap((ports) => (["клавишей", "порт 1, потом 2", "порт 2, потом 1"] as const).map((how) => [kind, before, ports, how] as const))));
it.each(chains)("%s; на стенде прошлого сеанса — %s; выбрано на порт %j; %s: only an adapter that stands and is confirmed is corrected for", async (kind, before, ports, how) => {
  await choose(kind, ports);
  await openSession(...BEFORE[before]);
  if (how !== "клавишей") for (const port of (how === "порт 1, потом 2" ? [1, 2] : [2, 1]) as Port[]) {
    // Свой переход порта: выбранный, иначе — тот, что показывает план. Стоит на другом порту — сервер откажет, окно скажет.
    const own = ports.includes(port) ? CHOSEN[port] : answer(vi.mocked(vnaBenchApi.plan).mock.calls.at(-1)![1]).adapters!.find((one) => one.end === (port === 1 ? "A" : "B"))?.instrument_id;
    if (own) await putOn(port, own);
    await quiet();
  }
  const why = await toMeasure(ports);
  // Держится одно: у пары на нетронутом порту стоит негодное. Окно называет его.
  const unfit = kind === "пара" ? BEFORE[before].flatMap((ids, index) => ports.includes((index + 1) as Port) ? [] : ids.filter((id) => !fileHolds(id) || !mates(id))) : [];
  if (unfit.length) { expect(why).toContain(NUMBER[unfit[0]]); expect(swept).toBeNull(); expect(measured).not.toHaveBeenCalled(); return; }
  expect(why).toBe("");
  for (const port of [1, 2] as const) {
    expect(stand[port]).toEqual({ links: swept![port], carried: false });
    if (ports.includes(port)) expect(idsOn(port)).toEqual([CHOSEN[port]]);
  }
}, 20000);

it.each(["КБ", "своя сборка"])("%s: before a session the window only shows what is needed; the session starts as it always did", async (kind) => {
  await choose(kind, []);
  expect(all("button", scheme()).filter((one) => /Другой|Изменить|Поставить|Выбрать/.test(one.getAttribute("aria-label") ?? one.textContent ?? ""))).toEqual([]);
  expect(primary().map((one) => one.textContent)).toEqual([kind === "КБ" ? "Открыть сеанс для КБ" : "Открыть сеанс"]);
  await openSession([], []);
  expect(vi.mocked(vnaBenchApi.plan).mock.calls.every((call) => JSON.stringify(call[1]) === JSON.stringify(TARGETS[kind]))).toBe(true);
});   // запросы сеанса целиком — в VnaSessionKeys.test.tsx, он проходит и на прежнем окне

const note = () => all(".vb-stand .vb-locked[role=status]").map((one) => one.textContent).join();
const lastPlan = () => vi.mocked(vnaBenchApi.plan).mock.calls.at(-1)![1];
const lastBefore = () => vi.mocked(vnaBenchApi.planBefore).mock.calls.at(-1)![1];

/** «Верхняя частота» в настройках замера. */
const setTop = async (ghz: string) => { const field = await waitFor(() => { const one = all("input").find((entry) => /^Верхняя частота/.test(entry.closest("label")?.textContent ?? "")); expect(one).toBeDefined(); return one!; });
  fireEvent.change(field, { target: { value: ghz } }); fireEvent.blur(field); await quiet(); };

it("the upper frequency of a pair is edited in the session: the choice made before it stays", async () => {
  await choose("пара", [1]);
  await openSession(["a4"], ["a5"]);
  await setTop("5");
  await waitFor(() => expect((lastPlan() as { fmax_ghz?: number }).fmax_ghz).toBe(5));
  await quiet();
  expect(named(lastPlan(), 1)).toEqual(["a6"]);
  expect(await toMeasure([1])).toBe("");
  expect(idsOn(1)).toEqual(["a6"]);
});

it("one adapter is chosen, and it stands on the other port, while the one picked for that port stands here: one press puts both, freeing a port first", async () => {
  await choose("СИ", [1]);
  await openSession(["a5"], ["a6"]);
  await quiet();
  expect(document.querySelector(".vb-swap")).toHaveTextContent(/порт 1ВО\.915ВО\.946.*порт 2ВО\.946ВО\.915/);
  fireEvent.click(button("Подтвердить замену")!);
  await quiet();
  expect(vi.mocked(vnaBenchApi.stand).mock.calls.map((call) => [call[2], call[3].map((one) => one.instrument_id)])).toEqual([[2, []], [1, ["a6"]], [2, ["a5"]]]);
  expect(document.querySelector(".vb-read .error-banner")).toBeNull();
  expect(await toMeasure([1])).toBe("");
});

it("the frequency is raised in the session above what the chosen adapter was measured to: the window says where to replace it — the scheme draws the one that stands", async () => {
  await choose("пара", [1]);
  await openSession(["a4"], []);
  await setTop("12");
  await waitFor(() => expect(document.querySelector(".vb-read")).toHaveTextContent("Выбранный до сеанса ВО.946 не годится: на порт 1 поставьте другой вместо ВО.914."));
  expect(primary()).toEqual([]);
  expect(await putOn(1, "a8")).toBe(true);   // именно там его и меняют
  await quiet();
  expect(note()).toBe("Порт 1: вместо выбранного до сеанса ВО.946 — то, что записано на стенде");
});

it("everything of a pair is placed, then the operator takes an adapter off: the window asks what to put there, as it always did, and does not bring the former one back", async () => {
  await choose("пара", [1]);
  await openSession([], []);
  await quiet();
  fireEvent.click(button("Подтвердить установку")!);
  await quiet();
  expect([idsOn(1), idsOn(2)]).toEqual([["a6"], ["a5"]]);   // подобранный для порта 2 приехал вместе с выбранным
  fireEvent.click(button("Изменить ВО.915", scheme())!);
  fireEvent.click(await waitFor(() => { const one = button("Снять ВО.915"); expect(one).toBeDefined(); return one!; }));
  await quiet();
  await waitFor(() => expect(primary().map((one) => one.textContent)).toEqual(["Поставить переход на порт 2"]));
});

it.each(["СИ", "пара"])("%s: «на кабеле / снят» after «Другой»: the choice is reset, and the scheme says so; the pair stays", async (kind) => {
  await choose(kind, [1]);
  expect(note()).toBe("");
  fireEvent.click(all(".seg-tabs.choice[data-port=\"2\"] button").find((one) => one.textContent === "снят")!);
  await waitFor(() => expect(note()).toBe("Выбор сброшен: ВО.946 на порту 1 — конец порта 2 стал другим, переходы подобраны заново"));
  await waitFor(() => expect(scheme()).toHaveTextContent("TST-914"));
  expect(scheme()).not.toHaveTextContent("TST-946");
  expect((lastBefore() as { pair_with?: string }).pair_with).toBe(kind === "пара" ? "p1" : undefined);
  await openSession([], []);
  expect(vi.mocked(vnaBenchApi.plan).mock.calls.every((call) => !named(call[1], 1).includes("a6"))).toBe(true);
  expect(note()).toBe("");   // сеанс открыт — о выборе до него больше не напоминаем
});

it("in the session another adapter is put where one was chosen: the operator changed his mind, and the scheme says it", async () => {
  await choose("СИ", [1, 2]);
  await openSession(["a4"], []);
  await putOn(1, "a8");
  await waitFor(() => expect(note()).toBe("Порт 1: вместо выбранного до сеанса ВО.946 — то, что записано на стенде"));
  expect(named(lastPlan(), 2)).toEqual(["a7"]);   // выбор другого порта остался
  await waitFor(() => expect(named(lastPlan(), 1)).toEqual(["a8"]));
  expect(await toMeasure([2])).toBe("");
  expect([idsOn(1), idsOn(2)]).toEqual([["a8"], ["a7"]]);
  await waitFor(() => expect(note()).toBe(""));   // измерено — прежний выбор уже ни при чём
});

it("in the session the same СИ is scanned again: the choice made before it stays", async () => {
  await choose("СИ", [1]);
  await openSession(["a4"], []);
  await scan(TARGETS["СИ"]);
  await quiet();
  expect(await toMeasure([1])).toBe("");
  expect(idsOn(1)).toEqual(["a6"]);
});

it("another tab confirms another adapter where one was chosen: the window still asks for the chosen one", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    await choose("пара", [1]);
    await openSession([], []);
    stand[1] = { links: [{ id: "a8", reversed: false }], carried: false }; version += 1;
    await act(async () => { await vi.advanceTimersByTimeAsync(10500); });   // опрос состояния
    await waitFor(() => expect(document.querySelector(".vb-swap")).toHaveTextContent("порт 1ВО.948ВО.946"));
    expect(named(lastPlan(), 1)).toEqual(["a6"]);
    expect(await toMeasure([1])).toBe("");
  } finally { vi.useRealTimers(); }
}, 20000);

it("another pair is taken in the session: the choice made for the former one is reset, and the scheme says so", async () => {
  await choose("пара", [1]);
  await openSession([], []);
  fireEvent.click(button("Изменить пару ВО.975", scheme())!);
  fireEvent.click(await waitFor(() => { const one = button("Взять в пару ВО.976"); expect(one).toBeDefined(); return one!; }));
  await waitFor(() => expect(note()).toBe("Выбор сброшен: ВО.946 на порту 1 — взята другая пара"));
  await waitFor(() => expect(lastPlan()).toMatchObject({ pair_with: "p2" }));
  expect(named(lastPlan(), 1)).toEqual([]);
});

it("the item is taken off the scheme (a check of the ВАЦ is started): its choice goes with it, the same number scanned later starts afresh", async () => {
  due = [{ kind: "weekly", status: "due", due_at: "2026-12-21T09:00:00+01:00", last_at: "2026-12-14T09:00:00+01:00" }];
  const start = vi.spyOn(vnaBenchApi, "startCheck").mockImplementation(async () => state());
  await choose("СИ", [1]);
  await openSession(["a4"], []);
  fireEvent.click(button("Проверить ВАЦ")!);
  fireEvent.click(await waitFor(() => { const one = all("[role=dialog] button").find((entry) => entry.textContent === "Начать") as HTMLButtonElement; expect(one).toBeEnabled(); return one; }));
  await waitFor(() => expect(start).toHaveBeenCalled());
  fireEvent.click(button("Закрыть", all("[role=dialog]")[0])!);
  await quiet();
  await scan(TARGETS["СИ"]);
  await waitFor(() => expect(primary().map((one) => one.textContent)).toEqual(["Подтвердить стенд"]));   // как и без всякого выбора
  expect(named(lastPlan(), 1)).toEqual(["a4"]);
  expect(note()).toBe("");
});

it("the same item is scanned again: what was chosen for it stays; another item starts afresh", async () => {
  await choose("СИ", [1]);
  await scan(TARGETS["СИ"]);
  await waitFor(() => expect(scheme()).toHaveTextContent("TST-946"));
  await scan({ ...TARGETS["СИ"], instrument_id: "x2", number: "ВО.951" } as VnaBenchTarget);
  await waitFor(() => expect(scheme()).toHaveTextContent("ВО.951"));
  await waitFor(() => expect(scheme()).toHaveTextContent("TST-914"));
});

/** «Другой» нажат, а сервер ещё думает: ответ придёт по `reply`. */
async function chooseSlowly(kind: Kind = "СИ") {
  await choose(kind, []);
  let reply: () => void = () => {};
  const late = new Promise<void>((resolve) => { reply = resolve; });
  vi.mocked(vnaBenchApi.planBefore).mockImplementationOnce(served(async (_opens: unknown, target: VnaBenchTarget) => { await late; return { ...answer(target), target_refusal: answer(target).refusal } as unknown as VnaPlanBefore; }));
  fireEvent.click(button("Другой вместо ВО.914", scheme())!);
  const dialog = () => all("[role=dialog]")[0];
  await waitFor(() => expect(dialog()).toBeDefined());
  find("ВО.946");
  const asked = vi.mocked(vnaBenchApi.planBefore).mock.calls.length;
  fireEvent.change(dialog().querySelector("input[name=vna-stand-number]")!, { target: { value: "ВО.946" } });
  fireEvent.click(button("Поставить", dialog())!);
  await waitFor(() => expect(vi.mocked(vnaBenchApi.planBefore).mock.calls.length).toBe(asked + 1));
  return { reply, dialog };
}
it("the window of the choice is closed before the answer: nothing is chosen", async () => {
  const { reply, dialog } = await chooseSlowly();
  fireEvent.click(button("Закрыть", dialog())!);
  await waitFor(() => expect(dialog()).toBeUndefined());
  reply();
  await quiet();
  expect(scheme()).toHaveTextContent("TST-914");
  await openSession([], []);
  expect(named(lastPlan(), 1)).toEqual(["a4"]);
});

it("the choice of a pair takes two questions: the window is closed between them — the second is not asked", async () => {
  vi.mocked(vnaBenchApi.planBefore).mockClear();
  await choose("пара", [1]);   // порт 2 подобран: назвали только порт 1 — сервер скажет, чем закрыть второй
  let reply: () => void = () => {};
  const late = new Promise<void>((resolve) => { reply = resolve; }), before = vi.mocked(vnaBenchApi.planBefore).mock.calls.length;
  vi.mocked(vnaBenchApi.planBefore).mockImplementationOnce(served(async (_opens: unknown, target: VnaBenchTarget) => { await late; const short = { ...target, right: null } as VnaBenchTarget; return { ...answer(short), target_refusal: answer(short).refusal } as unknown as VnaPlanBefore; }));
  fireEvent.click(button("Другой вместо ВО.946", scheme())!);
  const dialog = () => all("[role=dialog]")[0];
  await waitFor(() => expect(dialog()).toBeDefined());
  find("ВО.948");
  fireEvent.change(dialog().querySelector("input[name=vna-stand-number]")!, { target: { value: "ВО.948" } });
  fireEvent.click(button("Поставить", dialog())!);
  await waitFor(() => expect(vi.mocked(vnaBenchApi.planBefore).mock.calls.length).toBe(before + 1));
  fireEvent.click(button("Закрыть", dialog())!);
  reply();
  await quiet();
  expect(vi.mocked(vnaBenchApi.planBefore).mock.calls.length).toBe(before + 1);
  expect(scheme()).toHaveTextContent("TST-946");
});

it("another item is scanned while the choice is on its way: the late answer is not applied to it", async () => {
  const { reply } = await chooseSlowly();
  await scan({ ...TARGETS["СИ"], instrument_id: "x2", number: "ВО.951" } as VnaBenchTarget);
  await waitFor(() => expect((lastBefore() as { instrument_id?: string }).instrument_id).toBe("x2"));
  reply();
  await quiet();
  expect(scheme()).not.toHaveTextContent("TST-946");
  await openSession([], []);
  expect(lastPlan()).toMatchObject({ instrument_id: "x2" });
  expect(named(lastPlan(), 1)).toEqual(["a4"]);
});

it("the bench changes while the choice is on its way: the window stays and asks to repeat, it does not close as if it were taken", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const { reply, dialog } = await chooseSlowly();
    vi.mocked(vnaBenchApi.state).mockImplementation(async () => ({ ...state(), device: { ...DEVICE, refusal: { code: "agent_old", message: "Агент старый" } } }) as unknown as VnaBenchState);
    await act(async () => { await vi.advanceTimersByTimeAsync(10500); });   // опрос состояния
    reply();
    await waitFor(() => expect(dialog()?.querySelector("[role=alert]")).toHaveTextContent("Пока сервер отвечал, состояние стенда изменилось — повторите выбор"));
    expect(scheme()).toHaveTextContent("TST-914");
  } finally { vi.useRealTimers(); }
});

it("after a choice the focus is in the scan field: Enter of the next scan does not open the window again", async () => {
  await choose("СИ", []);
  button("Другой вместо ВО.914", scheme())!.focus();
  await putOn(1, "a6");
  await waitFor(() => expect(document.activeElement).toHaveAttribute("name", "vna-object"));
});
