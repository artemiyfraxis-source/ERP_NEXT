import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError, productionApi } from "./api";
import { VnaBench } from "./VnaBench";
import { fixtureChain, vnaBenchApi, type VnaBenchPlan, type VnaBenchState, type VnaBenchTarget, type VnaPlanBefore, type VnaStandLinkInput } from "./vnaBenchApi";

/* Выбор до сеанса против стенда сеанса. Сервер здесь — модель настоящего (`carried_stand`, `selectable_links`, `_fixture_suggestion`,
   `_adapter_chain`): прежний стенд приходит «из прошлого раза» и до подтверждения в подбор не идёт; замер идёт по показанному плану, стенд он не
   сверяет. Поэтому окно не должно дойти до «Измерить» с поправкой перехода, которого человек не выбирал и не подтверждал. Данные выдуманные. */

vi.mock("./vnaQueueApi", async (original) => ({ ...await original<typeof import("./vnaQueueApi")>(), loadVnaQueue: () => new Promise(() => {}) }));
type Port = 1 | 2;
const NUMBER: Record<string, string> = { a4: "ВО.914", a5: "ВО.915", a6: "ВО.946", a7: "ВО.947", a8: "ВО.948" }, FF = "3,5 мм розетка – 3,5 мм розетка";
const card = (id: string) => ({ instrument_id: id, number: NUMBER[id], name: "Переход", text: FF, article: "ADP1A-35F-35F", serial_number: `TST-${NUMBER[id].slice(-3)}`, grn: "", reversed: false, turnable: true });
const TARGETS = {
  "КБ": { kind: "assembly", task_id: "t1", task_number: "ПЗ-1", position: 3, serial: "FRX.990К.КБ2.3", name: "Кабель", item: "КБ2", operation_id: "op" },
  "СИ": { kind: "instrument", instrument_id: "x1", number: "ВО.950", name: "Переход", serial_number: null },
  "своя сборка": { kind: "adhoc", connector_a: "SMA-C316P", connector_b: "SMA-CR316P", cable: "RG-316", length_mm: 300, name: "Сборка" },
  "пара": { kind: "instrument", instrument_id: "x1", number: "ВО.950", name: "Переход", serial_number: null, pair_with: "p1", pair_number: "ВО.975" },
} as unknown as Record<string, VnaBenchTarget>;
type Kind = keyof typeof TARGETS;

/** Стенд сеанса: `carried` — из прошлого раза, ещё не подтверждено. */
let stand: Record<Port, { ids: string[]; carried: boolean }>, open: false | "cold" | "ready" | "expired", version: number;
const DEVICE = { pc_name: "ПК", agent_online: true, vna_online: true, instrument_number: "ВО.902", instrument_id: "v", model: "Planar", serial: "1", s2vna_ready: true, warmup_min: 90, refusal: null };
const portAdapter = (number: string) => ({ instrument_id: number, number, name: "Переход", text: "3,5 мм вилка – 3,5 мм розетка", article: "", serial_number: "", grn: "", with: { ok: true, reason: "" }, without: { ok: true, reason: "" }, now: open ? "with" : null });
const state = (): VnaBenchState => ({ device: DEVICE, due: [], calibration: { valid: open === "ready", calibrated_at: open === "ready" || open === "expired" ? "2026-12-22T09:00:00+01:00" : null, valid_until: open === "ready" ? "2099-12-22T19:00:00+01:00" : null, reason: open === "expired" ? "Истекли 10 часов" : null, temperatures: null },
  stand: { source: open ? "session" : "card", stored: Boolean(open), port_adapter_problem: null, ports: [1, 2].map((port) => ({ port, cables: [{ number: `ВО.91${port + 7}`, text: "SMA вилка – N вилка" }], permanent: [{ number: `ВО.91${port + 1}`, text: "3,5 мм вилка – 3,5 мм розетка" }], port_adapter: portAdapter(`ВО.91${port + 1}`) })),
    ...(open ? { links: ([1, 2] as const).map((port) => ({ port, unused: null, links: stand[port].ids.map((id) => ({ ...card(id), source: stand[port].carried ? "carried-over" : "picked", set_at: "2026-12-22T09:05:00+01:00", confirmed: !stand[port].carried, carried_over: stand[port].carried, status: null,
      f_max_ghz: null, resource_used: null, resource_limit: null, control_due: null, problem: null })) })) } : {}) },
  session: open ? { id: "s1", version, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-22T09:00:00+01:00", operator: "Контролёр", steps: [{ key: "calibration", status: open === "cold" ? "pending" : "passed", result_text: null, refusal: null, finished_at: null }], command: null, items: [], checks: [],
    cables: [1, 2].map((port) => ({ port, cable: { number: `ВО.91${port + 7}` }, adapter: { number: `ВО.91${port + 1}` } })) } : null }) as unknown as VnaBenchState;

const sideOf = (target: VnaBenchTarget, port: Port) => target.kind === "instrument" ? target[port === 1 ? "left" : "right"] : undefined;
/** Что назвала цель; undefined — порт подбирает сервер. */
const named = (target: VnaBenchTarget, port: Port): string[] | undefined => { const one = target as { port1?: string | null; port2?: string | null; chain1?: string[] | null; chain2?: string[] | null };
  return target.kind === "instrument" ? sideOf(target, port) === undefined ? undefined : fixtureChain(sideOf(target, port)).map((entry) => entry.instrument_id)
    : (port === 1 ? one.chain1 : one.chain2) ?? ((port === 1 ? one.port1 : one.port2) ? [(port === 1 ? one.port1 : one.port2)!] : undefined); };
/** Подбор: подтверждённое на стенде, иначе первый свободный. */
const auto = (target: VnaBenchTarget): Record<Port, string[]> => { const out = {} as Record<Port, string[]>, held = (port: Port) => named(target, port) ?? (open && !stand[port].carried ? stand[port].ids : []);
  for (const port of [1, 2] as const) { const other = port === 1 ? held(2) : out[1]; out[port] = held(port).length ? held(port) : [(port === 1 ? ["a4", "a5"] : ["a5", "a4", "a8"]).find((id) => !other.includes(id))!]; }
  return out; };
function answer(target: VnaBenchTarget): VnaBenchPlan {
  const plain = target.kind === "instrument" && !target.pair_with, asked = target.kind === "instrument" && sideOf(target, 1) === undefined && sideOf(target, 2) === undefined;
  const chain = target.kind === "instrument" ? { 1: named(target, 1) ?? [], 2: named(target, 2) ?? [] } : auto(target), free = auto({ ...target, left: undefined, right: undefined } as VnaBenchTarget);
  const twice = chain[1].some((id) => chain[2].includes(id)), gaps = ([1, 2] as const).filter((port) => !chain[port].length);
  const refusal = twice ? { code: "invalid", message: "Оснастка указана дважды" } : gaps.length ? { code: "no_adapter", message: `поставьте переход на порт ${gaps.join(" и ")}` } : null;
  return { screen_name: "ОТК", band_mhz: [1, 6000], points: 1601, ifbw_hz: 1000, power_dbm: 0, traces: [], norm_vswr: 1.35, norm_source: "ЭТК", uncertainty: 0.02, connection_hint: "", refusal,
    adapters: ([1, 2] as const).flatMap((port) => chain[port].map((id) => ({ ...card(id), end: port === 1 ? "A" : "B", characterized: true, corrected: true, side_to_port: port }))),
    ...(plain ? { fixture_suggestion: asked ? { left: free[1].map((id) => ({ instrument_id: id, reversed: false })), right: free[2].map((id) => ({ instrument_id: id, reversed: false })), choices: { left: ["a4", "a5", "a6", "a8"].map((id) => ({ ...card(id), measured: true })), right: ["a5", "a4", "a7", "a8"].map((id) => ({ ...card(id), measured: true })) } } : null } : {}),
    ...(target.kind === "instrument" ? { stand: { can_build: !gaps.length, reason: "", ports: ([1, 2] as const).map((port) => ({ port, item_face: "SMA вилка", port_face: "3,5 мм розетка", on_port: "", fits: chain[port].length > 0, reason: "", adapters: chain[port].length ? [] : [{ ...card(free[port][0]), measured: true }] })) } } : {}),
    ...(target.kind === "instrument" && target.pair_with ? { pair_series: "TNC", pair_choices: [{ ...card("a4"), instrument_id: "p1", number: "ВО.975", text: "SMA розетка – TNC розетка", measured: true }] } : {}),
    ...(target.kind === "adhoc" ? { chain: { manual: target.chain1 != null || target.chain2 != null, warnings: [], ports: ([1, 2] as const).map((port) => ({ port, adapters: chain[port].map((id) => ({ ...card(id), options: [] })), add_options: [] })) } } : {}),
  } as unknown as VnaBenchPlan;
}

let measured: ReturnType<typeof vi.spyOn>;
beforeEach(() => {
  open = false; version = 1; stand = { 1: { ids: [], carried: false }, 2: { ids: [], carried: false } };
  vi.spyOn(vnaBenchApi, "state").mockImplementation(async () => state());
  vi.spyOn(vnaBenchApi, "targets").mockResolvedValue({ targets: [] });
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ rows: [], truncated: false });
  vi.spyOn(productionApi, "vswrTask").mockImplementation(() => new Promise(() => {}));
  vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] } as never);
  vi.spyOn(vnaBenchApi, "planBefore").mockImplementation(async (_opens, target) => ({ ...answer(target), target_refusal: answer(target).refusal }) as unknown as VnaPlanBefore);
  vi.spyOn(vnaBenchApi, "plan").mockImplementation(async (_id, target) => answer(target));
  vi.spyOn(vnaBenchApi, "preview").mockImplementation(async () => state());
  vi.spyOn(vnaBenchApi, "startSession").mockImplementation(async () => { open = "ready"; return state(); });
  vi.spyOn(vnaBenchApi, "stand").mockImplementation(async (_id, _version, port, links: VnaStandLinkInput[]) => { const ids = links.map((one) => one.instrument_id), other = stand[port === 1 ? 2 : 1];
    if (ids.some((id) => other.ids.includes(id))) throw new ApiError("Переход уже стоит на другом порту", 409, { code: "stand_refused", message: "Переход уже стоит на другом порту", problems: [{ instrument_id: ids[0], port, code: "taken", text: "Переход уже стоит на другом порту" }] });
    stand[port as Port] = { ids, carried: false }; version += 1; return state(); });
  measured = vi.spyOn(vnaBenchApi, "measure").mockImplementation(async () => state());
});
afterEach(() => { vi.restoreAllMocks(); });

const tick = () => new Promise((resolve) => setTimeout(resolve, 15));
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
/** Окно перехода на порту: ввести номер — «Поставить», или подтвердить стоящий. */
async function putOn(port: Port, id: string) {
  const at = await waitFor(() => { const found = all("button", scheme()).filter((one) => /^(Изменить|Другой вместо) ВО/.test(one.getAttribute("aria-label") ?? "") && !/975$/.test(one.getAttribute("aria-label")!));
    const here = found.length > 1 ? found[port - 1] : found[0]; if (!here) throw new Error(`порт ${port}: ${all("button", scheme()).map((one) => one.getAttribute("aria-label") ?? one.textContent).join()} | ${JSON.stringify(stand)} | ${primary().map((one) => one.textContent).join()}`); return here; });
  fireEvent.click(at);
  const dialog = () => all("[role=dialog]").find((one) => one.getAttribute("aria-label")?.endsWith(`на порту ${port}`));
  await waitFor(() => expect(dialog()).toBeDefined());
  const confirm = button(`Подтвердить ${NUMBER[id]}`, dialog()!);
  if (confirm) fireEvent.click(confirm);
  else { find(NUMBER[id]);
    fireEvent.change(dialog()!.querySelector("input[name=vna-stand-number]")!, { target: { value: NUMBER[id] } });
    fireEvent.click(button("Поставить", dialog()!)!); }
  await waitFor(() => expect(dialog()).toBeUndefined());
}
const CHOSEN: Record<Port, string> = { 1: "a6", 2: "a7" };
async function choose(kind: Kind, ports: readonly Port[]) {
  render(<VnaBench canEdit />);
  await scan(TARGETS[kind]);
  await waitFor(() => expect(scheme()).toHaveTextContent("TST-914"));
  for (const port of ports) { await putOn(port, CHOSEN[port]); await waitFor(() => expect(scheme()).toHaveTextContent(`TST-${NUMBER[CHOSEN[port]].slice(-3)}`)); }
}
async function openSession(left: string[], right: string[]) {
  stand = { 1: { ids: left, carried: left.length > 0 }, 2: { ids: right, carried: right.length > 0 } };
  fireEvent.click(await waitFor(() => { const key = primary()[0]; expect(key).toHaveTextContent(/^Открыть сеанс/); return key; }));
  await waitFor(() => expect(vnaBenchApi.plan).toHaveBeenCalled());
  await tick();
}
/** Жмём главную клавишу, пока она не «Измерить»; по дороге проверяем правило. */
async function toMeasure(ports: readonly Port[]) {
  for (let press = 0; press < 8; press += 1) {
    await waitFor(() => expect(primary()).toHaveLength(1));
    await tick();
    const key = primary()[0], text = key.textContent ?? "";
    const wrong = ports.filter((port) => stand[port].ids.join() !== CHOSEN[port]);
    if (text === "Подтвердить стенд") expect(wrong, "«Подтвердить стенд», пока выбор называет другой переход").toEqual([]);
    if (text.startsWith("Измерить")) { fireEvent.click(key); await waitFor(() => expect(measured).toHaveBeenCalled()); return; }
    fireEvent.click(key);
    await tick();
  }
  throw new Error(`до «Измерить» не дошли: ${primary().map((one) => one.textContent).join()}`);
}

const BEFORE = { "пусто": [[], []], "тот же": [["a6"], ["a7"]], "другой": [["a4"], ["a5"]], "выбранные наоборот": [["a7"], ["a6"]] } as Record<string, [string[], string[]]>;
const chains = Object.keys(TARGETS).flatMap((kind) => Object.keys(BEFORE).flatMap((before) => ([[1], [2], [1, 2]] as Port[][]).flatMap((ports) => (["клавишей", "порт 1, потом 2", "порт 2, потом 1"] as const).map((how) => [kind, before, ports, how] as const))));
it.each(chains)("%s; на стенде прошлого сеанса — %s; выбрано на порт %j; %s: the correction is that of the adapters chosen or confirmed", async (kind, before, ports, how) => {
  await choose(kind, ports);
  await openSession(...BEFORE[before]);
  if (how !== "клавишей") for (const port of (how === "порт 1, потом 2" ? [1, 2] : [2, 1]) as Port[]) {
    // Свой переход порта: выбранный, иначе — тот, что показывает план. Стоит на другом порту — его сначала снимет клавиша.
    const own = ports.includes(port) ? CHOSEN[port] : answer(vi.mocked(vnaBenchApi.plan).mock.calls.at(-1)![1]).adapters!.find((one) => one.end === (port === 1 ? "A" : "B"))?.instrument_id;
    if (own && !stand[port === 1 ? 2 : 1].ids.includes(own)) await putOn(port, own);
    await tick();
  }
  await toMeasure(ports);
  const target = measured.mock.calls[0][2] as VnaBenchTarget, seen = measured.mock.calls[0][3] as VnaBenchPlan;
  for (const port of [1, 2] as const) {
    const corrected = answer(target).adapters!.filter((one) => one.end === (port === 1 ? "A" : "B")).map((one) => one.instrument_id);
    expect(stand[port]).toEqual({ ids: corrected, carried: false });   // поправка — того, что стоит и подтверждено
    expect(seen.adapters!.filter((one) => one.end === (port === 1 ? "A" : "B")).map((one) => one.instrument_id)).toEqual(corrected);
    if (ports.includes(port)) expect(corrected).toEqual([CHOSEN[port]]);
  }
}, 20000);

const note = () => all(".vb-stand .vb-locked[role=status]").map((one) => one.textContent).join();
const lastPlan = () => vi.mocked(vnaBenchApi.plan).mock.calls.at(-1)![1];
const lastBefore = () => vi.mocked(vnaBenchApi.planBefore).mock.calls.at(-1)![1];

it("the upper frequency of a pair is edited in the session: the choice made before it stays", async () => {
  await choose("пара", [1]);
  await openSession(["a4"], ["a5"]);
  const field = await waitFor(() => { const one = document.querySelector<HTMLInputElement>("input[name=vna-bench-fmax], input[id=vna-bench-fmax]") ?? all("input").find((entry) => /^Верхняя частота/.test(entry.closest("label")?.textContent ?? "")); expect(one).toBeTruthy(); return one!; });
  fireEvent.change(field, { target: { value: "5" } }); fireEvent.blur(field);
  await waitFor(() => expect((lastPlan() as { fmax_ghz?: number }).fmax_ghz).toBe(5));
  await tick();
  expect(named(lastPlan(), 1)).toEqual(["a6"]);
  await toMeasure([1]);
  expect(stand[1].ids).toEqual(["a6"]);
});

it.each(["КБ", "СИ", "пара", "своя сборка"])("%s: «на кабеле / снят» after «Другой»: the choice is reset, and the scheme says so; the pair stays", async (kind) => {
  await choose(kind, [1]);
  expect(note()).toBe("");
  fireEvent.click(all(".seg-tabs.choice[data-port=\"2\"] button").find((one) => one.textContent === "снят")!);
  await waitFor(() => expect(note()).toBe("Выбор сброшен: ВО.946 на порту 1 — конец порта 2 стал другим, переходы подобраны заново"));
  await waitFor(() => expect(scheme()).toHaveTextContent("TST-914"));
  expect(scheme()).not.toHaveTextContent("TST-946");
  const asked = lastBefore() as { pair_with?: string; port1?: string; chain1?: string[] };
  expect(asked.port1).toBeUndefined(); expect(asked.chain1).toBeUndefined();
  expect(asked.pair_with).toBe(kind === "пара" ? "p1" : undefined);
  await openSession([], []);
  expect(vi.mocked(vnaBenchApi.plan).mock.calls.every((call) => !(named(call[1], 1) ?? []).includes("a6"))).toBe(true);
});

it("in the session another adapter is put where one was chosen: the operator changed his mind, and the scheme says it", async () => {
  await choose("КБ", [1, 2]);
  await openSession(["a4"], []);
  await putOn(1, "a8");
  await waitFor(() => expect(note()).toBe("Порт 1: вместо выбранного до сеанса ВО.946 — то, что записано на стенде"));
  expect(named(lastPlan(), 2)).toEqual(["a7"]);   // выбор другого порта остался
  await toMeasure([2]);
  expect([stand[1].ids, stand[2].ids]).toEqual([["a8"], ["a7"]]);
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
async function chooseSlowly() {
  await choose("КБ", []);
  let reply: () => void = () => {};
  const late = new Promise<void>((resolve) => { reply = resolve; });
  vi.mocked(vnaBenchApi.planBefore).mockImplementationOnce(async (_opens, target) => { await late; return { ...answer(target), target_refusal: null } as unknown as VnaPlanBefore; });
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
  await tick(); await tick();
  expect(scheme()).toHaveTextContent("TST-914");
  await openSession([], []);
  expect(lastPlan()).not.toHaveProperty("port1");
});

it("another item is scanned while the choice is on its way: the late answer is not applied to it", async () => {
  const { reply } = await chooseSlowly();
  await scan({ ...TARGETS["КБ"], position: 4, serial: "FRX.990К.КБ2.4" } as VnaBenchTarget);
  await waitFor(() => expect((lastBefore() as { position?: number }).position).toBe(4));
  reply();
  await tick(); await tick();
  expect(scheme()).not.toHaveTextContent("TST-946");
  await openSession([], []);
  expect(lastPlan()).toMatchObject({ position: 4 });
  expect(lastPlan()).not.toHaveProperty("port1");
});

it("the bench changes while the choice is on its way: the window stays and asks to repeat, it does not close as if it were taken", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const { reply, dialog } = await chooseSlowly();
    vi.mocked(vnaBenchApi.state).mockImplementation(async () => ({ ...state(), device: { ...DEVICE, refusal: { code: "agent_old", message: "Агент старый" } } }) as unknown as VnaBenchState);
    await vi.advanceTimersByTimeAsync(10500);
    reply();
    const dbg = () => `${Boolean(dialog())} | ${document.querySelector(".vb-lamp")?.textContent} | ${vi.mocked(vnaBenchApi.planBefore).mock.calls.length} | ${vi.mocked(vnaBenchApi.state).mock.calls.length} | ${all(".vb-scheme").map((one) => one.textContent?.slice(0, 160)).join(" ## ")}`; const one = dbg(); await vi.advanceTimersByTimeAsync(100); console.log(one, "\n=>", dbg());
    await waitFor(() => expect(dialog()?.querySelector("[role=alert]")).toHaveTextContent("Пока сервер отвечал, состояние стенда изменилось — повторите выбор"));
    expect(scheme()).toHaveTextContent("TST-914");
  } finally { vi.useRealTimers(); }
});

it("after a choice the focus is in the scan field: Enter of the next scan does not open the window again", async () => {
  await choose("КБ", []);
  button("Другой вместо ВО.914", scheme())!.focus();
  await putOn(1, "a6");
  await waitFor(() => expect(document.activeElement).toHaveAttribute("name", "vna-object"));
});
