import { expect, it } from "vitest";
import {
  buildStandChain, calibrationLeft, chainNumbers, deriveStandStatus, facingText, followStand, identText, standPorts, standTodo, withoutPorts, type StatusInput,
} from "./vnaStandModel";
import type { BenchAction } from "./vnaBenchWorkflow";
import type { VnaBenchPlan, VnaBenchSession, VnaBenchState, VnaBenchTarget, VnaStandLink } from "./vnaBenchApi";

/* Данные выдуманные: номера, зав. №, ГРН — не настоящие. */
const part = (number: string, extra: Record<string, unknown> = {}) => ({ number, name: `Переход ${number}`, text: "3,5 мм вилка – 3,5 мм розетка",
  article: "ADP1A-35M-35F", serial_number: `S${number.slice(-3)}`, grn: `FRX.26.000${number.slice(-3)}`, ...extra });

const sessionOf = (extra: Partial<VnaBenchSession> = {}): VnaBenchSession => ({
  id: "s1", version: 1, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-21T10:00:00+03:00", operator: "Оператор",
  steps: [], command: null, items: [], checks: [], ...extra } as VnaBenchSession);

const stateOf = (extra: Partial<VnaBenchState> = {}): VnaBenchState => ({
  device: { pc_name: "ПК-1", agent_online: true, vna_online: true, agent_version: "1", instrument_number: "СИ.900", instrument_id: "v", model: "Planar",
    serial: "1", s2vna_ready: true, warmup_min: 90, temperatures: null, acm: null, refusal: null, read_at: null },
  calibration: { valid: true, calibrated_at: "2026-12-21T10:00:00+03:00", valid_until: "2026-12-21T14:00:00+03:00", reason: null, temperatures: null },
  due: [], session: null, ...extra } as VnaBenchState);

const SKELETON = { source: "card" as const, ports: [
  { port: 1, cables: [part("СИ.100")], permanent: [part("СИ.106")] }, { port: 2, cables: [part("СИ.101")], permanent: [part("СИ.107")] }] };

const kb: VnaBenchTarget = { kind: "assembly", task_id: "t", task_number: "ПЗ-1", position: 1, serial: "FRX.1", name: "Кабель", item: "КБ1", operation_id: "o" };
const input = (extra: Partial<Parameters<typeof buildStandChain>[0]> = {}) => ({
  state: stateOf(), session: null, target: null, itemTitle: "", plan: null, fixtures: null, suggested: null, ...extra });

// ---- модель цепочки ----

it("draws the cables of the card before a session: the skeleton, marked as taken from the card", () => {
  const ports = standPorts(stateOf({ stand: SKELETON }), null);
  expect(ports.source).toBe("card");
  expect(ports.ports.map((port) => [port.port, port.cables.map((c) => c.number), port.permanent.map((c) => c.number)])).toEqual([
    [1, ["СИ.100"], ["СИ.106"]], [2, ["СИ.101"], ["СИ.107"]]]);
});

it("takes the session's cables over the skeleton once a session is open", () => {
  const session = sessionOf({ cables: [{ port: 1, cable: part("СИ.200"), adapter: null }, { port: 2, cable: part("СИ.201"), adapter: part("СИ.207") }] });
  const { source, ports } = standPorts(stateOf({ stand: SKELETON, session }), session);
  expect(source).toBe("session");
  expect(ports[0].cables[0].number).toBe("СИ.200");
  expect(ports[0].permanent).toEqual([]);
  expect(ports[1].permanent[0].number).toBe("СИ.207");
});

it("tolerates an older answer: no `stand`, no `cables`, a port without lists", () => {
  expect(standPorts(stateOf(), null).source).toBe("none");
  expect(standPorts(stateOf({ stand: { source: "card", ports: [{ port: 2 }] } }), null).ports[1]).toEqual({ port: 2, cables: [], permanent: [] });
  const chain = buildStandChain(input({ state: undefined }));
  expect(chainNumbers(chain)).toEqual([]);
  expect(chain.item).toBeNull();
});

it("keeps every identity of a block: number, article, factory number, ГРН and the real series", () => {
  const { ports } = standPorts(stateOf({ stand: SKELETON }), null);
  expect(ports[0].permanent[0]).toMatchObject({ number: "СИ.106", article: "ADP1A-35M-35F", serial_number: "S106", grn: "FRX.26.000106",
    text: "3,5 мм вилка – 3,5 мм розетка" });
  expect(identText(ports[0].permanent[0])).toBe("зав. № S106 · ГРН FRX.26.000106");
  expect(identText({ article: "X" })).toBe("");
  expect(identText(undefined)).toBe("");
});

const plan = { adapters: [
  { end: "A", instrument_id: "a1", number: "СИ.008", name: "n", text: "3,5 мм розетка – розетка", characterized: true, article: "ADP1A-35F-35F", serial_number: "A8", grn: "G8" },
  { end: "B", instrument_id: "b1", number: "СИ.009", name: "n", text: "розетка – 3,5 мм розетка", characterized: true },
], adapter_choices: { port1: [{ instrument_id: "a1", number: "СИ.008", name: "n", text: "t" }, { instrument_id: "a2", number: "СИ.010", name: "n", text: "t" },
  { instrument_id: "a3", number: "СИ.011", name: "n", text: "t" }], port2: [] } } as unknown as VnaBenchPlan;

it("lists the links in reading order: port 1, left links, right links from the item to port 2, port 2", () => {
  const chain = buildStandChain(input({ state: stateOf({ stand: SKELETON }), target: kb, itemTitle: "FRX.1 · Кабель", plan }));
  expect(chainNumbers(chain)).toEqual(["СИ.100", "СИ.106", "СИ.008", "СИ.009", "СИ.101", "СИ.107"]);
  expect(chain.item?.title).toBe("FRX.1 · Кабель");
});

it("without an item the middle is empty and no adapter is drawn as a candidate", () => {
  const chain = buildStandChain(input({ state: stateOf({ stand: SKELETON }), plan }));
  expect(chain.item).toBeNull();
  expect([...chain.left, ...chain.right]).toEqual([]);
});

/* ---- «что стоит на портах» (VNA-T4c): строки из `state.stand`, цепочка замера — из плана ---- */

const good = { faces: ["3,5 мм розетка", "3,5 мм розетка"], frequency_ok: true, frequency_text: "годен до 26,5 ГГц", resource_left: 212, resource_text: "ресурс: осталось 212 из 500",
  control_overdue: false, control_text: "контроль до 14.08.2027", has_file: true, file_problem: "", file_text: "поправка учтётся" };
const link = (id: string, number: string, extra: Partial<VnaStandLink> = {}): VnaStandLink => ({ instrument_id: id, number, name: "Переход ADP1A", text: "3,5 мм розетка – 3,5 мм розетка",
  article: "ADP1A-35F-35F", serial_number: `S${number.slice(-3)}`, grn: `FRX.26.000${number.slice(-3)}`, reversed: false, source: "picked", set_at: null, confirmed: true, carried_over: false,
  status: good, f_max_ghz: 26.5, resource_used: 288, resource_limit: 500, control_due: "2027-08-14", problem: null, ...extra });
const withStand = (one: VnaStandLink[], two: VnaStandLink[] = [], unused: (string | null)[] = [null, null]) => stateOf({ session: sessionOf(),
  stand: { ...SKELETON, stored: true, links: [{ port: 1, links: one, unused: unused[0] }, { port: 2, links: two, unused: unused[1] }] } });
const chainOf = (state: VnaBenchState, extra: Partial<Parameters<typeof buildStandChain>[0]> = {}) => buildStandChain(input({ state, session: state.session, ...extra }));

it("without an item the links that stand on the ports are drawn and listed; a server that says nothing about the stand gives no table", () => {
  const chain = chainOf(withStand([link("a1", "СИ.008")]));
  expect(chain.left.map((one) => [one.number, one.state])).toEqual([["СИ.008", "kept"]]);
  expect(chain.views?.map((view) => view.rows.length)).toEqual([1, 0]);
  expect(chain.views?.[0].rows[0]).toMatchObject({ number: "СИ.008", article: "ADP1A-35F-35F", serial_number: "S008", grn: "FRX.26.000008", fMax: 26.5, used: 288, limit: 500,
    due: "2027-08-14", state: "kept", text: "стоит", facing: "сторона 1, 3,5 мм розетка" });
  expect(chainOf(stateOf({ stand: SKELETON, session: sessionOf() })).views).toBeNull();
  expect(chainOf(stateOf({ stand: SKELETON })).views).toBeNull();   // no session: nothing is declared
});

it("names on the link itself why it is unfit: control, resource, frequency, file, the registry — its own number is not repeated", () => {
  const overdue = link("a1", "СИ.041", { status: { ...good, control_overdue: true, control_text: "контроль просрочен с 02.12.2026" } });
  const worn = link("a2", "СИ.042", { status: { ...good, resource_left: 0, resource_text: "ресурс исчерпан: 500 из 500", has_file: false, file_text: "файла снятия нет" } });
  const gone = link("a3", "СИ.043", { problem: "СИ.043: снят с использования", status: null });
  const [one, two] = chainOf(withStand([overdue, link("a4", "СИ.044")], [worn, gone], ["стенд не используется для замера: …", null])).views!;
  expect(one.rows.map((row) => [row.state, row.text])).toEqual([["unfit", "не годится: контроль просрочен с 02.12.2026"], ["unused", "в замер не берётся: рядом не годится СИ.041"]]);
  expect(one.rows[0].dueBad).toBe(true);
  expect(two.rows.map((row) => row.text)).toEqual(["не годится: ресурс исчерпан: 500 из 500; файла снятия нет", "не годится: снят с использования"]);
  expect(two.rows[0].resourceOut).toBe(true);
  expect(one.line).toBe("стенд не используется для замера: …");
});

it("a link «из прошлого раза» waits for a confirmation and the status line says so", () => {
  const chain = chainOf(withStand([link("a1", "СИ.008", { source: "carried-over", confirmed: false, carried_over: true, set_at: "2026-12-20T09:00:00+03:00" })]));
  expect(chain.views![0].rows[0]).toMatchObject({ state: "carried", carried: true, text: "из прошлого раза, стоит с 20.12" });
  expect(standTodo(chain)).toBe("Переходы стоят с прошлого раза — подтвердите их или снимите");
});

it("a КБ whose plan takes other adapters: the standing ones are «в замер не берётся», the planned one is offered with the whole chain of the port", () => {
  const chain = chainOf(withStand([link("a1", "СИ.008")], [link("x1", "СИ.046"), link("x2", "СИ.043")]), { target: kb, itemTitle: "x", plan });
  expect(chain.views![0].rows.map((row) => row.state)).toEqual(["kept"]);
  expect(chain.views![0].proposal).toBeNull();
  expect(chain.views![1].rows.map((row) => [row.number, row.state])).toEqual([["СИ.046", "unused"], ["СИ.043", "unused"], ["СИ.009", "proposed"]]);
  expect(chain.views![1].proposal).toEqual([{ instrument_id: "b1", reversed: false, source: "proposed-confirmed" }]);
  expect(chain.right.map((one) => [one.number, one.state])).toEqual([["СИ.009", "proposed"]]);   // the drawing shows the chain of the measurement
  expect(standTodo(chain)).toBe("Перед замером снимите СИ.046, СИ.043 с порта 2, поставьте СИ.009 на порт 2");
});

it("nothing to do when the ports hold exactly the plan's chain", () => {
  const chain = chainOf(withStand([link("a1", "СИ.008")], [link("b1", "СИ.009")]), { target: kb, itemTitle: "x", plan });
  expect(chain.views!.every((view) => view.proposal === null && view.rows.every((row) => row.state === "kept"))).toBe(true);
  expect(standTodo(chain)).toBe("");
});

it("offers what the server offers for the position: the КБ choices for the only place of a port, nothing guessed beyond it", () => {
  const chain = chainOf(withStand([link("a1", "СИ.008")], [link("a2", "СИ.010")]), { target: kb, itemTitle: "x", plan });
  expect(chain.candidates(1, 0)?.map((one) => [one.number, one.standing])).toEqual([["СИ.008", "стоит"], ["СИ.010", "стоит на порту 2"], ["СИ.011", ""]]);
  expect(chain.candidates(1, 1)).toBeNull();   // a second adapter: the server lists none — only by number or scan
  expect(chain.candidates(2, 0)).toBeNull();   // the plan answers no choices for port 2
  expect(chainOf(withStand([])).candidates(1, 0)).toBeNull();   // no item: there is no read of candidates
});

it("a СИ is offered its suggestion with the orientation, an own assembly the options of each place of the chain", () => {
  const si: VnaBenchTarget = { kind: "instrument", instrument_id: "i1", number: "СИ.035", name: "П", serial_number: null, left: [{ instrument_id: "f1", reversed: true }] };
  const choice = { instrument_id: "f1", number: "СИ.041", name: "n", text: "t", reversed: true, measured: true };
  const chain = chainOf(withStand([]), { target: si, itemTitle: "x", plan: { refusal: null } as VnaBenchPlan,
    suggested: { ids: new Set(), choices: { left: [choice, { ...choice, instrument_id: "f2", number: "СИ.043", measured: false }], right: [] } } });
  expect(chain.candidates(1, 0)?.map((one) => [one.number, one.reversed, one.note])).toEqual([["СИ.041", true, "снят — поправка учтётся"], ["СИ.043", true, "померить сначала"]]);
  expect(chain.views![0].proposal).toEqual([{ instrument_id: "f1", reversed: true, source: "proposed-confirmed" }]);
  const option = (id: string, number: string, usable = true) => ({ instrument_id: id, number, name: "n", text: "t", serial_number: null, characterized: usable, usable, fits: true });
  const own: VnaBenchTarget = { kind: "adhoc", connector_a: "A", connector_b: "B", cable: "RG", length_mm: 100 };
  const walked = { refusal: null, adapters: [{ end: "A", instrument_id: "a1", number: "СИ.008", name: "n", text: "t", characterized: true }], chain: { manual: false, warnings: [], ports: [
    { port: 1, side: "left", end: "A", manual: false, plane: "p", item: "i", adapters: [{ ...option("a1", "СИ.008"), corrected: true, reversed: false, options: [option("a1", "СИ.008"), option("a3", "СИ.043", false)] }],
      add_options: [option("a4", "СИ.044")] }] } } as unknown as VnaBenchPlan;
  const adhoc = chainOf(withStand([link("a1", "СИ.008")]), { target: own, itemTitle: "x", plan: walked });
  expect(adhoc.candidates(1, 0)?.map((one) => [one.number, one.note])).toEqual([["СИ.008", "измерен"], ["СИ.043", "без файла снятия"]]);
  expect(adhoc.candidates(1, 1)?.map((one) => one.number)).toEqual(["СИ.044"]);
});

it("a refusal with the server's own reasons lands on the adapter and the port it names, whatever its wording", () => {
  const refused = { ...plan, refusal: { code: "adapter_band", message: "общий текст", problems: [{ instrument_id: "b1", port: 2, code: "adapter_band", text: "Переход СИ.009 годен только до 4 ГГц" }] } } as VnaBenchPlan;
  const chain = chainOf(withStand([link("a1", "СИ.008")], [link("b1", "СИ.009")]), { target: kb, itemTitle: "x", plan: refused });
  expect(chain.block?.faults?.map((fault) => [fault.number, fault.side, fault.cause])).toEqual([["СИ.009", "right", "годен только до 4 ГГц"]]);
  expect(chain.views![1].rows[0]).toMatchObject({ state: "unfit", text: "не годится: годен только до 4 ГГц" });
  expect(standTodo(chain)).toBe("");   // the refusal itself says what is wrong
});

it("a resource warning of the plan is on the adapter and the port it names, standing or proposed", () => {
  const warned = { ...plan, resource_warnings: [{ instrument_id: "a1", number: "СИ.008", port: 1, used: 440, limit: 500, text: "СИ.008: ресурс: осталось 60 из 500" },
    { instrument_id: "b1", number: "СИ.009", port: 2, used: 410, limit: 500, text: "СИ.009: ресурс: осталось 90 из 500" }] } as VnaBenchPlan;
  const views = chainOf(withStand([link("a1", "СИ.008")], []), { target: kb, itemTitle: "x", plan: warned }).views!;
  expect(views.map((view) => view.rows.map((row) => [row.state, row.warning]))).toEqual([[["kept", "ресурс: осталось 60 из 500"]], [["proposed", "ресурс: осталось 90 из 500"]]]);
  expect(chainOf(withStand([link("a1", "СИ.008")]), { target: kb, itemTitle: "x", plan }).views![0].rows[0].warning).toBe("");
});

it("facing: port 1 meets side 1, port 2 side 2; a turned adapter — the other way round", () => {
  expect([facingText(1, false), facingText(1, true), facingText(2, false), facingText(2, true, ["SMA вилка", "SMA розетка"])])
    .toEqual(["сторона 1", "сторона 2", "сторона 2", "сторона 1, SMA вилка"]);
});

it("after a stand change the target follows the stand: no old chain or port choice of its own; a pair gets the links as they stand", () => {
  const state = withStand([link("a1", "СИ.008", { reversed: true })]);
  const si: VnaBenchTarget = { kind: "instrument", instrument_id: "i1", number: "СИ.035", name: "П", serial_number: null, left: [{ instrument_id: "f1", reversed: false }], right: null, fmax_ghz: 6 };
  expect(followStand(si, state)).toEqual({ kind: "instrument", instrument_id: "i1", number: "СИ.035", name: "П", serial_number: null, fmax_ghz: 6 });
  expect(followStand({ ...si, pair_with: "p" }, state)).toMatchObject({ left: [{ instrument_id: "a1", reversed: true }], right: null, pair_with: "p" });
  const own: VnaBenchTarget = { kind: "adhoc", connector_a: "A", connector_b: "B", cable: "RG", length_mm: 100, chain1: ["a"], chain2: [], chain_confirmed: true, port1: "a" };
  expect(followStand(own, state)).toEqual({ kind: "adhoc", connector_a: "A", connector_b: "B", cable: "RG", length_mm: 100 });
  expect(withoutPorts({ ...kb, port1: "a", port2: null })).toEqual(kb);
  expect(withoutPorts(kb)).toBe(kb);
});

// ---- строка состояния ----

const act = (action: BenchAction): BenchAction => action;
const status = (extra: Partial<StatusInput> = {}) => {
  const state = extra.state ?? stateOf({ session: sessionOf() });
  return deriveStandStatus({ state, session: state.session, target: null, plan: null, item: null,
    action: act({ kind: "measure", label: "Измерить" }), ...extra });
};

it("says the connection problem first: the loss of ERP, the fence, the refusal, the agent, the VNA", () => {
  expect(status({ loadError: "x" })).toMatchObject({ tone: "danger" });
  const fence = { note: "ждёт восстановления настроек", session_id: "s", version: 1, pc: "ПК", closed_at: null, closed_by: null, can_waive_restore: false } as never;
  expect(status({ state: stateOf({ restore_fence: fence }) })).toEqual({ tone: "danger", text: "Новый сеанс не откроется: настройки прибора ещё не вернулись (подробности ниже)" });   // the banner below says the reason; the line does not repeat its words
  expect(status({ state: stateOf({ device: { ...stateOf().device, refusal: { code: "x", message: "Прибор занят другим сеансом" } } }) }).tone).toBe("danger");
  expect(status({ state: stateOf({ device: { ...stateOf().device, agent_online: false } }) }).text).toMatch(/агент не отвечает/);
  expect(status({ state: stateOf({ device: { ...stateOf().device, vna_online: false } }) }).text).toBe("ВАЦ не подключён к ПК");
});

it("walks from no session to ready: warm-up, calibration, nothing chosen, plan, ready", () => {
  expect(status({ state: stateOf() , session: null, action: { kind: "open", label: "Открыть сеанс" } }).text).toMatch(/Сеанс не открыт/);
  const warm = stateOf({ device: { ...stateOf().device, warmup_min: 10 }, session: sessionOf() });
  expect(status({ state: warm })).toEqual({ tone: "warn", text: "Идёт прогрев: ещё 30 мин" });
  expect(status({ action: { kind: "step", label: "Откалибровать АКМ", step: "calibration" } })).toEqual({ tone: "warn", text: "Нужна калибровка АКМ" });
  expect(status({ action: { kind: "step", label: "Откалибровать заново", step: "calibration" } }).text).toMatch(/недействительна/);
  expect(status().text).toMatch(/сканируйте изделие/);
  expect(status({ target: kb }).text).toBe("Составляю план замера…");
  expect(status({ target: kb, plan: {} as VnaBenchPlan })).toEqual({ tone: "neutral", text: "Готов к замеру" });   // calm by default (VNA-T1b)
});

it("puts the reason of the blocked action in the line; a refusal names the state once, the cause stays on the link", () => {
  expect(status({ target: kb, plan: {} as VnaBenchPlan, reason: "Подтвердите очистку разъёмов" })).toEqual({ tone: "warn", text: "Подтвердите очистку разъёмов" });
  const refused = { refusal: { code: "x", message: "переход СИ.027 годен только до 4 ГГц" } } as unknown as VnaBenchPlan;
  expect(status({ target: kb, plan: refused })).toEqual({ tone: "danger", text: "Замер невозможен" });
  const onLink = { kind: "block" as const, cause: "годен только до 4 ГГц", faults: [{ key: "k", number: "СИ.027", side: "left" as const, cause: "годен только до 4 ГГц" }] };
  expect(status({ target: kb, plan: refused, block: onLink })).toEqual({ tone: "danger", text: "Замер невозможен: переход СИ.027 не годится" });
  expect(status({ target: kb, plan: refused, block: onLink }).text).not.toContain("4 ГГц");   // the cause is said once — on the link
  const two = { ...onLink, faults: [...onLink.faults, { key: "m", number: "СИ.046", side: "right" as const, cause: "нет файла" }] };
  expect(status({ target: kb, plan: refused, block: two }).text).toBe("Замер невозможен: переходы СИ.027, СИ.046 не годятся");
  // a slot not filled yet is amber, not red
  const missing = { kind: "incomplete" as const, cause: "На порту 2 нет перехода", side: "right" as const };
  expect(status({ target: kb, plan: refused, block: missing })).toEqual({ tone: "warn", text: "Не хватает перехода на порту 2" });
});

it("states a running command and a running measurement without a colour", () => {
  const busy = stateOf({ session: sessionOf({ command: { label: "калибровка АКМ", since: "2026-12-21T10:00:00+03:00", state: "running" } as never }) });
  expect(status({ state: busy })).toEqual({ tone: "neutral", text: "Выполняется: калибровка АКМ" });
  expect(status({ target: kb, plan: {} as VnaBenchPlan, running: true, targetTitle: "FRX.1" })).toEqual({ tone: "neutral", text: "Идёт замер FRX.1" });
});

it("reads the final verdict with its worst point; a pass is calm, a fail is red", () => {
  const item = (code: string) => ({ target: kb, verdict: { code, final: true, worst_vswr: 1.234, worst_mhz: 4870, norm_vswr: 1.35 } }) as never;
  const pass = status({ target: kb, plan: {} as VnaBenchPlan, item: item("pass"), targetTitle: "FRX.1" });
  expect(pass.tone).toBe("neutral");   // a pass is the normal state: the big word below is green, the line stays calm
  expect(pass.text).toBe("Годен: FRX.1");   // the numbers are said once — in the verdict under the chain
  expect(status({ target: kb, plan: {} as VnaBenchPlan, item: item("pass") }).text).toBe("Годен");
  expect(status({ target: kb, plan: {} as VnaBenchPlan, item: item("fail") }).tone).toBe("danger");
});

it("computes the share of the calibration that is left, clamped to 0…1", () => {
  const calibration = stateOf().calibration;
  const at = (hour: number) => Date.parse(`2026-12-21T${String(hour).padStart(2, "0")}:00:00+03:00`);
  expect(calibrationLeft(calibration, at(12))).toBeCloseTo(0.5);
  expect(calibrationLeft(calibration, at(20))).toBe(0);
  expect(calibrationLeft(calibration, at(1))).toBe(1);
  expect(calibrationLeft({ ...calibration, valid: false }, at(12))).toBeNull();
  expect(calibrationLeft({ ...calibration, valid_until: null }, at(12))).toBeNull();
});

// ---- строка состояния говорит то же, что кнопка (ревью #1547) ----

it("tells a viewer «Только просмотр» and a foreign session whose it is, never «Готов к замеру»", () => {
  const ready = { target: kb, plan: {} as VnaBenchPlan };
  expect(status({ ...ready, canEdit: false })).toEqual({ tone: "neutral", text: "Только просмотр — управлять ВАЦ может сотрудник ОТК с правом правки" });
  const foreign = stateOf({ session: sessionOf({ owned: false, operator: "Сидоров А. А." }) });
  expect(status({ ...ready, state: foreign, canEdit: false }).text).toBe("Сеанс ведёт Сидоров А. А. — управлять им может только он");
  expect(status({ ...ready, state: stateOf({ session: sessionOf({ owned: false, operator: null }) }), canEdit: false }).text).toMatch(/Сеанс ведёт другой сотрудник/);
  expect(status({ ...ready }).text).toBe("Готов к замеру");   // an operator who may drive it still reads «Готов»
});

it("puts the gate of the main button before «Сеанс не открыт» and «Нужна калибровка»", () => {
  const notReady = { ...stateOf().device, s2vna_ready: false };
  const gate = "Проверьте связь с ВАЦ и готовность прибора";
  // device not ready, no session: the button is disabled for the gate — the line says the same
  expect(status({ state: stateOf({ device: notReady }), session: null, action: { kind: "open", label: "Открыть сеанс" }, gate })).toEqual({ tone: "warn", text: gate });
  // device not ready, a session waits for the calibration
  const waiting = stateOf({ device: notReady, session: sessionOf() });
  expect(status({ state: waiting, action: { kind: "step", label: "Откалибровать АКМ", step: "calibration" }, gate }))
    .toEqual({ tone: "warn", text: `Нужна калибровка АКМ — проверьте связь с ВАЦ и готовность прибора` });
  expect(status({ state: waiting, action: { kind: "step", label: "Откалибровать АКМ", step: "calibration" }, gate: "Подтвердите очистку разъёмов" }).text)
    .toBe("Нужна калибровка АКМ — подтвердите очистку разъёмов");
  // nothing chosen yet, but the device is not ready: not «Стенд готов»
  expect(status({ state: waiting, gate }).text).toBe(gate);
  // a final verdict stays on the line while the label is printing (busy)
  const item = { target: kb, verdict: { code: "pass", final: true, worst_vswr: 1.1, worst_mhz: 100, norm_vswr: 1.35 } } as never;
  expect(status({ target: kb, plan: {} as VnaBenchPlan, item, gate: "Дождитесь завершения текущего действия" }).text).toMatch(/^Годен/);
});

it("says the device is away before any gate: offline with and without a session, and the restore fence", () => {
  const offline = { ...stateOf().device, agent_online: false };
  expect(status({ state: stateOf({ device: offline }), session: null, action: { kind: "open", label: "Открыть сеанс" }, gate: "Проверьте связь с ВАЦ и готовность прибора" }).text)
    .toBe("Нет связи с ПК ВАЦ — агент не отвечает");
  expect(status({ state: stateOf({ device: offline, session: sessionOf() }), action: { kind: "step", label: "Откалибровать АКМ", step: "calibration" }, gate: "x" }).tone).toBe("danger");
  const fence = { note: "ждёт восстановления настроек" } as never;
  expect(status({ state: stateOf({ restore_fence: fence, session: null }), gate: "Проверьте связь с ВАЦ и готовность прибора" }).text).toMatch(/^Новый сеанс не откроется/);
});
