import { describe, expect, it } from "vitest";
import {
  buildStandChain, calibrationLeft, correctionWords, deriveStandStatus, followStand, identText, portChoice, settledPlan, standPorts, standTodo, withoutAdapter, withoutPorts, type StatusInput,
} from "./vnaStandModel";
import { parseFaces, placeLink, reversedOf } from "./vnaStandDraw";
import { ITEM_STAND, OWNER_PAIR, PORT_CHOICE } from "./vnaItemStand.fixture";
import type { BenchAction } from "./vnaBenchWorkflow";
import type { VnaBenchPlan, VnaBenchSession, VnaBenchState, VnaBenchTarget, VnaStandLink } from "./vnaBenchApi";

/* Данные выдуманные: номера, зав. №, ГРН — не настоящие. */
const part = (number: string, extra: Record<string, unknown> = {}) => ({ number, name: `Переход ${number}`, text: "3,5 мм вилка – 3,5 мм розетка",
  article: "ADP1A-35M-35F", serial_number: `S${number.slice(-3)}`, grn: `FRX.26.000${number.slice(-3)}`, ...extra });

const sessionOf = (extra: Partial<VnaBenchSession> = {}): VnaBenchSession => ({
  id: "s1", version: 1, status: "open", state: "ready", owned: true, error: null, started_at: "2026-12-21T10:00:00+01:00", operator: "Оператор",
  steps: [], command: null, items: [], checks: [], ...extra } as VnaBenchSession);

const stateOf = (extra: Partial<VnaBenchState> = {}): VnaBenchState => ({
  device: { pc_name: "ПК-1", agent_online: true, vna_online: true, agent_version: "1", instrument_number: "СИ.900", instrument_id: "v", model: "Planar",
    serial: "1", s2vna_ready: true, warmup_min: 90, temperatures: null, acm: null, refusal: null, read_at: null },
  calibration: { valid: true, calibrated_at: "2026-12-21T10:00:00+01:00", valid_until: "2026-12-21T14:00:00+01:00", reason: null, temperatures: null },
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
  expect(chain.drawn).toEqual({ 1: [], 2: [] });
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

it("without a stand answer the chain of the plan is drawn, port by port from the plane to the item", () => {
  const chain = buildStandChain(input({ state: stateOf({ stand: SKELETON }), target: kb, itemTitle: "FRX.1 · Кабель", plan, ends: ["SMA-1", "SMA-2"] }));
  expect([chain.drawn[1], chain.drawn[2]].map((rows) => rows.map((row) => row.number))).toEqual([["СИ.008"], ["СИ.009"]]);
  expect(chain.item).toMatchObject({ title: "FRX.1 · Кабель", ends: ["SMA-1", "SMA-2"] });
});

it("without an item the middle is empty and no adapter is drawn as a candidate", () => {
  const chain = buildStandChain(input({ state: stateOf({ stand: SKELETON }), plan }));
  expect(chain.item).toBeNull();
  expect(chain.drawn).toEqual({ 1: [], 2: [] });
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
  expect(chain.drawn[1].map((one) => [one.number, one.state])).toEqual([["СИ.008", "kept"]]);
  expect(chain.views?.map((view) => view.rows.length)).toEqual([1, 0]);
  expect(chain.views?.[0].rows[0]).toMatchObject({ number: "СИ.008", article: "ADP1A-35F-35F", serial_number: "S008", grn: "FRX.26.000008", fMax: 26.5, used: 288, limit: 500,
    due: "2027-08-14", state: "kept", reasons: [], since: "", reversed: false });
  expect(chain.views?.[0].rows[0].faces?.map((face) => [face.series, face.male])).toEqual([["3,5 мм", false], ["3,5 мм", false]]);
  expect(chain.stage).toBe("calibrated");
  expect(chainOf(stateOf({ stand: SKELETON, session: sessionOf() })).views).toBeNull();
  expect(chainOf(stateOf({ stand: SKELETON })).views).toBeNull();   // no session: nothing is declared
});

it("names on the link itself why it is unfit: control, resource, frequency, file, the registry — its own number is not repeated", () => {
  const overdue = link("a1", "СИ.041", { status: { ...good, control_overdue: true, control_text: "контроль просрочен с 02.12.2026" } });
  const worn = link("a2", "СИ.042", { status: { ...good, resource_left: 0, resource_text: "ресурс исчерпан: 500 из 500", has_file: false, file_text: "файла снятия нет" } });
  const gone = link("a3", "СИ.043", { problem: "СИ.043: снят с использования", status: null });
  const [one, two] = chainOf(withStand([overdue, link("a4", "СИ.044")], [worn, gone], ["стенд не используется для замера: …", null])).views!;
  expect(one.rows.map((row) => [row.state, row.reasons])).toEqual([["unfit", [{ row: "control", text: "просрочен с 02.12.2026" }]], ["unused", []]]);
  expect(two.rows.map((row) => row.reasons)).toEqual([[{ row: "resource", text: "исчерпан: 500 из 500" }, { row: "other", text: "файла снятия нет", file: true }], [{ row: "other", text: "снят с использования" }]]);
  expect(one.line).toBe("стенд не используется для замера: …");
});

it("a link «из прошлого раза» waits for a confirmation and the status line says so", () => {
  const chain = chainOf(withStand([link("a1", "СИ.008", { source: "carried-over", confirmed: false, carried_over: true, set_at: "2026-12-20T07:00:00+01:00" })]));
  expect(chain.views![0].rows[0]).toMatchObject({ state: "carried", carried: true, since: "с 20.12" });
  expect(standTodo(chain)).toMatchObject({ kind: "confirm", ports: [{ port: 1, rows: [{ number: "СИ.008" }] }] });
});

it("a КБ whose plan takes other adapters: the standing ones are «в замер не берётся», the planned one is offered with the whole chain of the port", () => {
  const chain = chainOf(withStand([link("a1", "СИ.008")], [link("x1", "СИ.046"), link("x2", "СИ.043")]), { target: kb, itemTitle: "x", plan });
  expect(chain.views![0].rows.map((row) => row.state)).toEqual(["kept"]);
  expect(chain.views![0].proposal).toBeNull();
  expect(chain.views![1].rows.map((row) => [row.number, row.state])).toEqual([["СИ.046", "unused"], ["СИ.043", "unused"], ["СИ.009", "proposed"]]);
  expect(chain.views![1].proposal).toEqual([{ instrument_id: "b1", source: "proposed-confirmed" }]);   // nobody said the side: it is not sent
  expect(chain.drawn[2].map((one) => one.number)).toEqual(["СИ.046", "СИ.043"]);   // the drawing shows what stands on the table
  expect(standTodo(chain)).toMatchObject({ kind: "swap", ports: [{ port: 2, remove: [{ number: "СИ.046" }, { number: "СИ.043" }], put: [{ number: "СИ.009" }] }] });
});

it("nothing to do when the ports hold exactly the plan's chain", () => {
  const chain = chainOf(withStand([link("a1", "СИ.008")], [link("b1", "СИ.009")]), { target: kb, itemTitle: "x", plan });
  expect(chain.views!.every((view) => view.proposal === null && view.rows.every((row) => row.state === "kept"))).toBe(true);
  expect(standTodo(chain)).toBeNull();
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
  expect(chain.candidates(1, 0)?.map((one) => [one.number, one.reversed, one.note])).toEqual([["СИ.041", true, "снят — поправка учтётся"], ["СИ.043", true, "нужен замер"]]);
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
  expect(chain.views![1].rows[0]).toMatchObject({ state: "unfit", reasons: [{ row: "other", text: "годен только до 4 ГГц" }] });
  expect(standTodo(chain)).toBeNull();   // the refusal itself says what is wrong
});

it("a resource warning of the plan is on the adapter and the port it names, standing or proposed", () => {
  const warned = { ...plan, resource_warnings: [{ instrument_id: "a1", number: "СИ.008", port: 1, used: 440, limit: 500, text: "СИ.008: ресурс: осталось 60 из 500" },
    { instrument_id: "b1", number: "СИ.009", port: 2, used: 410, limit: 500, text: "СИ.009: ресурс: осталось 90 из 500" }] } as VnaBenchPlan;
  const views = chainOf(withStand([link("a1", "СИ.008")], []), { target: kb, itemTitle: "x", plan: warned }).views!;
  expect(views.map((view) => view.rows.map((row) => [row.state, row.warning]))).toEqual([[["kept", "ресурс: осталось 60 из 500"]], [["proposed", "ресурс: осталось 90 из 500"]]]);
  expect(chainOf(withStand([link("a1", "СИ.008")]), { target: kb, itemTitle: "x", plan }).views![0].rows[0].warning).toBe("");
  // no limit on the card is a fact, not a warning
  const unknown = { ...plan, resource_warnings: [{ instrument_id: "a1", number: "СИ.008", port: 1, used: 12, limit: null, text: "СИ.008: ресурс: предел не задан", status: "unknown" }] } as VnaBenchPlan;
  expect(chainOf(withStand([link("a1", "СИ.008", { resource_limit: null })]), { target: kb, itemTitle: "x", plan: unknown }).views![0].rows[0]).toMatchObject({ warning: "", resourceNote: "ресурс: предел не задан", state: "kept" });
});

it("before the calibration no adapter of the item is part of the path; one port — port 2 is free", () => {
  const cold = withStand([link("a1", "СИ.008")]);
  expect(chainOf({ ...cold, calibration: { ...cold.calibration, valid: false } }).stage).toBe("uncalibrated");
  expect(chainOf(stateOf({ stand: SKELETON })).stage).toBe("closed");
  expect(chainOf(cold).onePort).toBe(false);
  expect(chainOf({ ...cold, stand: { ...cold.stand!, mode: "one_port" } }).onePort).toBe(true);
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
  expect(status({ loadError: "x" })).toMatchObject({ tone: "danger", text: "Нет связи с ERP" });
  const fence = { note: "ждёт восстановления настроек", session_id: "s", version: 1, pc: "ПК", closed_at: null, closed_by: null, can_waive_restore: false } as never;
  expect(status({ state: stateOf({ restore_fence: fence }) })).toMatchObject({ tone: "danger", text: "Прибор заперт" });
  expect(status({ state: stateOf({ device: { ...stateOf().device, refusal: { code: "x", message: "Прибор занят другим сеансом" } } }) })).toEqual({ tone: "danger", text: "ВАЦ не готов", detail: "Прибор занят другим сеансом" });
  expect(status({ state: stateOf({ device: { ...stateOf().device, agent_online: false } }) })).toMatchObject({ tone: "danger", text: "Нет связи с ВАЦ", detail: expect.stringContaining("Агент на ПК прибора не отвечает") });
  expect(status({ state: stateOf({ device: { ...stateOf().device, vna_online: false } }) })).toMatchObject({ text: "Нет связи с ВАЦ", detail: expect.stringContaining("не подключён к ПК") });
});

it("a failed step is amber while it can be repeated, red when only the stop is left", () => {
  const stuck = (can_retry?: boolean) => status({ state: stateOf({ session: sessionOf({ state: "recovery_required", can_retry }) }) });
  expect(stuck(true)).toEqual({ tone: "warn", text: "Последний шаг не выполнен" });
  expect(stuck(false)).toEqual({ tone: "danger", text: "Сеанс остановлен" });
  expect(stuck(undefined).tone).toBe("danger");   // an answer without the field: a server that offers no repeat
});

it("never calls the stand ready while a failed check of the VNA stops the measurements; the verdict already made stays", () => {
  const due = [{ kind: "monthly", due_at: null, last_at: null, status: "failed" }] as never;
  const stopped = stateOf({ session: sessionOf(), due });
  for (const extra of [{}, { target: kb }, { target: kb, plan: {} as VnaBenchPlan }]) expect(status({ state: stopped, ...extra })).toEqual({ tone: "danger", text: "Замеры остановлены", detail: expect.stringContaining("«Проверить ВАЦ»") });
  const verdict = { code: "pass", final: true, worst_vswr: 1.02, worst_mhz: 100, norm_vswr: 1.06, uncertainty: 0.01, reason: null };
  expect(status({ state: stopped, target: kb, plan: {} as VnaBenchPlan, item: { target: kb, verdict } as never }).text).toBe("Годен");
  expect(status({ state: stopped, action: { kind: "check", label: "Продолжить проверку ВАЦ" } }))
    .toEqual({ tone: "warn", text: "Проверка ВАЦ ждёт", detail: "Проверка не закончена: что и куда подключить — в её окне." });
  // Мера непройденной ещё на кабелях: главная клавиша ведёт к новой проверке, а незаконченной нет.
  expect(status({ state: stopped, target: kb, action: { kind: "check", label: "Проверить ВАЦ", failed: true } })).toMatchObject({ tone: "danger", text: "Замеры остановлены" });
});

it("a piece of a check on the cables: the stand is not ready, whatever is chosen", () => {
  const action = { kind: "removed" as const, label: "Снято — к изделиям" };
  for (const extra of [{}, { target: kb }, { target: kb, plan: {} as VnaBenchPlan }]) expect(status({ state: stateOf({ session: sessionOf() }), action, ...extra })).toEqual({ tone: "warn", text: "Кабели заняты" });
  // И когда потерян замер изделия: повторять нечего, пока её не сняли. Показ экрана повторяют и так.
  const stuck = (failure: object) => status({ state: stateOf({ session: sessionOf({ state: "recovery_required", can_retry: true, failure: { text: "", detail: null, ...failure } }) }), action });
  expect([stuck({ target: kb }).text, stuck({ capture: { standard_id: "p" } }).text, stuck({}).text]).toEqual(["Кабели заняты", "Кабели заняты", "Последний шаг не выполнен"]);
});

it("walks from no session to ready: warm-up, calibration, nothing chosen, plan, ready", () => {
  expect(status({ state: stateOf(), session: null, action: { kind: "open", label: "Открыть сеанс" } })).toEqual({ tone: "neutral", text: "Сеанс не открыт" });
  const warm = stateOf({ device: { ...stateOf().device, warmup_min: 10 }, session: sessionOf() });
  expect(status({ state: warm })).toEqual({ tone: "warn", text: "Прибор греется", detail: "До начала работы ещё 30 мин." });
  expect(status({ action: { kind: "step", label: "Откалибровать АКМ", step: "calibration" } })).toEqual({ tone: "neutral", text: "Нужна калибровка" });   // an ordinary step, no colour
  expect(status({ action: { kind: "step", label: "Откалибровать заново", step: "calibration" } })).toEqual({ tone: "warn", text: "Калибровка истекла" });
  expect(status()).toEqual({ tone: "neutral", text: "Стенд готов" });
  expect(status({ target: kb }).text).toBe("Считаю план…");
  expect(status({ target: kb, plan: {} as VnaBenchPlan })).toEqual({ tone: "neutral", text: "Готов к замеру" });
});

it("a stand that differs from the plan is amber; one that only has to be built or confirmed says so", () => {
  const row = { number: "СИ.008" } as never, ready = { target: kb, plan: {} as VnaBenchPlan };
  expect(status({ ...ready, todo: { kind: "swap", ports: [{ port: 1, remove: [row], put: [row] }] } })).toEqual({ tone: "warn", text: "Стенд не по плану" });
  expect(status({ ...ready, todo: { kind: "swap", ports: [{ port: 1, remove: [], put: [row] }] } }).text).toBe("Соберите стенд");
  expect(status({ todo: { kind: "confirm", ports: [{ port: 1, rows: [row] }] } })).toEqual({ tone: "warn", text: "Проверьте стенд" });
});

it("a refused plan is red with its reason; a place not filled yet is amber", () => {
  const refused = { refusal: { code: "x", message: "переход СИ.027 годен только до 4 ГГц" } } as unknown as VnaBenchPlan;
  expect(status({ target: kb, plan: refused })).toEqual({ tone: "danger", text: "Замер невозможен", detail: "переход СИ.027 годен только до 4 ГГц" });
  expect(status({ target: kb, plan: refused, block: { kind: "incomplete", cause: "На порту 2 нет перехода", side: "right" } })).toEqual({ tone: "warn", text: "Нет перехода", detail: "На порту 2 нет перехода" });
  expect(status({ target: kb, plan: {} as VnaBenchPlan, reason: "считаю цепочку…" })).toEqual({ tone: "warn", text: "Подождите", detail: "считаю цепочку…" });
});

it("states a running command and a running measurement without a colour", () => {
  const busy = stateOf({ session: sessionOf({ command: { label: "калибровка АКМ", since: "2026-12-21T08:00:00+01:00", state: "running" } as never }) });
  expect(status({ state: busy })).toEqual({ tone: "neutral", text: "Прибор занят", detail: "Выполняется: калибровка АКМ." });
  expect(status({ target: kb, plan: {} as VnaBenchPlan, running: true })).toMatchObject({ tone: "neutral", text: "Идёт замер" });
});

it("the lamp carries the final verdict in its colour, also while the next command is being prepared", () => {
  const item = (code: string) => ({ target: kb, verdict: { code, final: true, worst_vswr: 1.234, worst_mhz: 4870, norm_vswr: 1.35 } }) as never;
  expect(status({ target: kb, plan: {} as VnaBenchPlan, item: item("pass") })).toEqual({ tone: "ok", text: "Годен" });
  expect(status({ target: kb, plan: {} as VnaBenchPlan, item: item("fail") })).toEqual({ tone: "danger", text: "Не годен" });
  expect(status({ target: kb, plan: {} as VnaBenchPlan, item: item("pass"), gate: "Дождитесь завершения текущего действия" }).text).toBe("Годен");
});

it("computes the share of the calibration that is left, clamped to 0…1", () => {
  const calibration = stateOf().calibration;
  const at = (hour: number) => Date.parse(`2026-12-21T${String(hour).padStart(2, "0")}:00:00+01:00`);
  expect(calibrationLeft(calibration, at(12))).toBeCloseTo(0.5);
  expect(calibrationLeft(calibration, at(20))).toBe(0);
  expect(calibrationLeft(calibration, at(1))).toBe(1);
  expect(calibrationLeft({ ...calibration, valid: false }, at(12))).toBeNull();
  expect(calibrationLeft({ ...calibration, valid_until: null }, at(12))).toBeNull();
});

it("a viewer and a foreign session never read «Готов к замеру»", () => {
  const ready = { target: kb, plan: {} as VnaBenchPlan };
  expect(status({ ...ready, canEdit: false })).toEqual({ tone: "neutral", text: "Только просмотр", detail: "Управлять ВАЦ может сотрудник ОТК с правом правки." });
  const foreign = stateOf({ session: sessionOf({ owned: false, operator: "Сидоров А. А." }) });
  expect(status({ ...ready, state: foreign, canEdit: false })).toMatchObject({ text: "Сеанс чужой", detail: expect.stringContaining("Сеанс ведёт Сидоров А. А.") });
  expect(status(ready).text).toBe("Готов к замеру");
});

it("a device that is not ready is said before «Стенд готов»; the reason is the button's own", () => {
  const waiting = stateOf({ device: { ...stateOf().device, s2vna_ready: false }, session: sessionOf() }), gate = "Проверьте связь с ВАЦ и готовность прибора";
  expect(status({ state: waiting, gate })).toEqual({ tone: "warn", text: "Прибор не готов", detail: gate });
  expect(status({ state: { ...waiting, session: null }, session: null, action: { kind: "open", label: "Открыть сеанс" }, gate })).toEqual({ tone: "warn", text: "Сеанс не открыт", detail: gate });
  expect(status({ state: stateOf({ device: { ...stateOf().device, agent_online: false } }), session: null, action: { kind: "open", label: "Открыть сеанс" }, gate }).text).toBe("Нет связи с ВАЦ");
});

describe("pair of a СИ with a face of another series", () => {
  const sma = { series: "SMA", male: true, angled: false }, tnc = { series: "TNC", male: true, angled: false };
  const target = { kind: "instrument" as const, instrument_id: "si", number: "ВО.935", name: "Переход", serial_number: null };
  const pairPlan = { ...plan, adapters: undefined, pair_series: "TNC", pair_choices: [{ instrument_id: "m", number: "ВО.972", name: "Переход", text: "TNC розетка – SMA вилка" }] } as VnaBenchPlan;
  const build = (extra: Partial<Parameters<typeof buildStandChain>[0]>, two: VnaStandLink[] = []) => { const at = withStand([], two);
    return buildStandChain({ state: at, session: at.session, target, itemTitle: "x", plan: pairPlan, fixtures: null, suggested: null, itemFaces: [sma, tnc], ...extra }).pair; };
  it("stands at the port its foreign face looks to; nothing there mates it — a gap", () => {
    expect(build({})).toMatchObject({ side: 2, gap: true, partner: null, series: "TNC" });
    expect(build({ itemFaces: [tnc, sma] })).toMatchObject({ side: 1, gap: true });
    expect(build({ itemFaces: null })).toMatchObject({ side: 2, gap: true, face: null });   // the card is not read: the series is enough
    expect(build({ plan: { ...pairPlan, pair_choices: [] } })?.text).toContain("В реестре такого перехода нет.");
  });
  it("an adapter of that series on the port closes the gap; a chosen partner always stands at port 2", () => {
    const faces = ["SMA вилка", "TNC розетка"], own = link("t1", "ВО.980", { text: "SMA вилка – TNC розетка" });
    expect(build({}, [{ ...own, status: { ...own.status!, faces } }])).toMatchObject({ gap: false, text: "" });
    expect(build({ target: { ...target, pair_with: "m" }, itemFaces: [tnc, sma] })).toMatchObject({ side: 2, gap: false, partner: { number: "ВО.972" } });
  });
  it("a refused pair says why on the partner; a СИ with SMA on both ends has no pair", () => {
    expect(build({ target: { ...target, pair_with: "m" }, plan: { ...pairPlan, refusal: { code: "pair_invalid", message: "Не свинчиваются" } } })).toMatchObject({ gap: false, fault: "Не свинчиваются" });
    expect(build({ plan: { ...pairPlan, pair_series: undefined, pair_choices: undefined } })).toBeNull();
  });
});

describe("the server says how a СИ meets its ports (`plan.stand`)", () => {
  const known = (raw: unknown) => raw as VnaBenchPlan, item = (raw: unknown) => ({ number: "ВО.311", name: "Переход", serial_number: null, ...(raw as object) }) as unknown as VnaBenchTarget;
  const chainFor = (target: unknown, plan: unknown, two: VnaStandLink[] = []) => { const at = withStand([link("ff", "СИ.008")], two);
    return buildStandChain({ state: at, session: at.session, target: item(target), itemTitle: "x", plan: known(plan), fixtures: null, suggested: null }); };
  const lampFor = (target: unknown, plan: unknown) => { const at = withStand([link("ff", "СИ.008")]), chain = chainFor(target, plan);
    return deriveStandStatus({ state: at, session: at.session!, target: item(target), plan: known(plan), item: null, action: { kind: "measure", label: "Измерить", reason: "" } as BenchAction, running: false, block: chain.block, todo: null, pair: chain.pair } as StatusInput); };

  it("no fitting adapter is measured: a pair is needed, in the server's words; the choice for the port marks what has no file", () => {
    const { target, plan } = ITEM_STAND.owner, chain = chainFor(target, plan);
    expect(chain.pair).toMatchObject({ gap: true, side: 2, face: { series: "TNC", male: true }, text: plan.refusal!.message, refused: plan.stand.ports[1].reason });
    expect(chain.wanted).toEqual([]);   // the place of the pair says it
    expect(chain.candidates(2, 0)?.map((one) => [one.number, one.note, one.reversed])).toEqual([["ВО.041", "нужен замер", true], ["ВО.042", "нужен замер", true]]);
    expect(lampFor(target, plan)).toEqual({ tone: "warn", text: "Нужна пара", detail: plan.refusal!.message });
  });
  it("the pair is chosen: both halves fit, nothing is wanted", () => {
    const { paired, planPaired } = ITEM_STAND.owner, chain = chainFor(paired, planPaired);
    expect(chain.pair).toMatchObject({ gap: false, fault: "", partner: { number: "ВО.041", fMax: 11, used: 0, limit: 500, due: null } });
    expect(chain.wanted).toEqual([]);
    expect(lampFor(paired, planPaired).text).toBe("Готов к замеру");
  });
  it("a measured adapter closes the side: it is put on the port, first in the list; the pair stays possible", () => {
    const { target, plan } = ITEM_STAND.measured, chain = chainFor(target, plan);
    expect(chain.pair).toMatchObject({ gap: false });
    expect(chain.wanted).toEqual([2]);
    expect(chain.candidates(2, 0)?.map((one) => [one.number, one.note])).toEqual([["ВО.042", "снят — поправка учтётся"], ["ВО.041", "нужен замер"]]);
    expect(lampFor(target, plan)).toEqual({ tone: "warn", text: "Нет перехода", detail: plan.refusal!.message });
  });
  it("a wrong adapter stands on the side: its refusal and what fits after it", () => {
    const { target, plan } = ITEM_STAND.wrong, chain = chainFor(target, plan, [link(target.right[0].instrument_id, "ВО.048")]);
    expect(chain.pair).toMatchObject({ gap: false });
    expect(chain.candidates(2, 1)?.map((one) => one.number)).toEqual(["ВО.041", "ВО.042"]);
    expect(lampFor(target, plan)).toEqual({ tone: "danger", text: "Замер невозможен", detail: `${plan.refusal!.message}. ${plan.stand.reason}` });
  });
  it("a connector nobody stated is a warning, never a refusal", () => {
    const { target, plan } = ITEM_STAND.unknown, chain = chainFor(target, plan);
    expect(chain.warnings).toEqual(plan.stand.ports.map((one) => one.reason));
    expect([chain.pair, chain.wanted]).toEqual([null, []]);
    expect(lampFor(target, plan).text).toBe("Готов к замеру");
  });
});

describe("the owner's pair of 22.12.2026: the partner's SMA вилка against the вилка of port 2", () => {
  const { alone, plug, built, socket, links, ports } = OWNER_PAIR;
  const chainFor = (one: { target: unknown; plan: unknown }, standing: unknown = links.before, plan: unknown = one.plan, bench: unknown = ports) => {
    const session = sessionOf(), at = stateOf({ session, stand: { source: "session", ports: bench, links: standing, stored: true } as never });
    return { at, chain: buildStandChain({ state: at, session, target: { number: "ВО.311", name: "Переход", serial_number: null, ...(one.target as object) } as unknown as VnaBenchTarget, itemTitle: "x", plan: plan as VnaBenchPlan,
      fixtures: null, suggested: { ids: new Set(), choices: { left: [], right: [{ instrument_id: plug.target.pair_with, number: "ВО.055", name: "n", text: "SMA вилка – TNC розетка", reversed: true, measured: false }, { instrument_id: "other", number: "ВО.077", name: "n", text: "SMA розетка – TNC розетка", reversed: true, measured: true }] } } }) }; };
  const lampOf = ({ at, chain }: ReturnType<typeof chainFor>, plan: unknown) => deriveStandStatus({ state: at, session: at.session!, target: { kind: "instrument" } as VnaBenchTarget, plan: plan as VnaBenchPlan, item: null,
    action: { kind: "measure", label: "Измерить", reason: "" } as BenchAction, running: false, block: chain.block, todo: standTodo(chain), pair: chain.pair } as StatusInput);

  it("before the choice the partners that reach the port at once come first", () => {
    expect(chainFor(alone).chain.pair!.choices.map((one) => [one.number, one.direct])).toEqual([["ВО.042", true], ["ВО.055", false]]);
  });
  it("вилка to вилка is never «Готов к замеру»: the partner is there, its end does not mate, both ways out are named", () => {
    const got = chainFor(plug);
    expect(got.chain.pair).toMatchObject({ gap: false, partner: { number: "ВО.055" }, open: plug.plan.stand.ports[1].reason, other: "" });   // the refusal itself names ВО.042
    expect(plug.plan.refusal!.message).toContain("или возьмите в пару переход SMA розетка – TNC розетка (ВО.042)");
    const older = { ...plug.plan, refusal: { ...plug.plan.refusal, message: "ВО.055 (SMA вилка) не стыкуется с портом 2" } };
    expect(chainFor(plug, links.before, older).chain.pair!.other).toBe("Или выберите пару с SMA розеткой: ВО.042");
    expect(got.chain.wanted).toEqual([2]);
    expect(lampOf(got, plug.plan)).toEqual({ tone: "warn", text: "Нет перехода", detail: plug.plan.refusal!.message });
  });
  it("port 2 is offered only what closes that gap; no partner of the pair is ever a port adapter", () => {
    const { chain } = chainFor(plug);
    expect(chain.candidates(2, 0)?.map((one) => [one.number, one.text, one.note])).toEqual([["ВО.009", "3,5 мм розетка – 3,5 мм розетка", "снят — поправка учтётся"]]);
    expect(chain.candidates(1, 1)).toBeNull();   // side 1 fits: nothing to advise, a number still works
    const loose = { ...plug.plan, stand: { ...plug.plan.stand, ports: plug.plan.stand.ports.map((one) => ({ ...one, adapters: [] })) } };
    expect(chainFor(plug, links.before, loose).chain.candidates(2, 0)).toBeNull();   // what was suggested before the pair is not shown
  });
  it("the adapter is on port 2: ready, through it", () => {
    const got = chainFor(built, links.after);
    expect(got.chain.pair).toMatchObject({ open: "", other: "", partner: { number: "ВО.055" } });
    expect(got.chain.drawn[2].map((one) => one.number)).toEqual(["ВО.009"]);
    expect(lampOf(got, built.plan).text).toBe("Готов к замеру");
  });
  it("a partner with an SMA розетка needs nothing on port 2", () => {
    const got = chainFor(socket);
    expect([got.chain.pair!.open, got.chain.wanted]).toEqual(["", []]);
    expect(lampOf(got, socket.plan).text).toBe("Готов к замеру");
  });
  it("a server without `stand` and without the refusal: the window sees вилка to вилка itself", () => {
    const silent = { ...plug.plan, stand: undefined, refusal: null }, got = chainFor(plug, links.before, silent, ports.map((one) => ({ ...one, cables: one.cables.map((cable) => ({ ...cable, text: "SMA вилка – N вилка" })) })));
    expect(got.chain.pair!.open).toBe("ВО.055 (SMA вилка) не стыкуется с портом 2 (3,5 мм вилка): на порт 2 нужен переход между ними");
    expect(lampOf(got, silent).text).toBe("Нет перехода");
  });
});

describe("the adapter of each port before a session: on the cable or taken off (the engine's own answers)", () => {
  const choose = (stand: unknown, wanted: (1 | 2)[] = [], session: VnaBenchSession | null = null) => { const at = stateOf({ session, stand: stand as never }); return portChoice(at, session, wanted, standPorts(at, session).ports); };
  const lampOf = (stand: unknown, wanted: (1 | 2)[] = []) => deriveStandStatus({ state: stateOf({ session: null, stand: stand as never }), session: null, target: null, plan: null, item: null,
    action: { kind: "measure", label: "Открыть сеанс", reason: "" } as BenchAction, running: false, adapters: choose(stand, wanted) } as StatusInput);
  it("both ports have an adapter: both on, nothing is sent; one taken off is sent alone", () => {
    expect(choose(PORT_CHOICE.both)).toMatchObject({ off: { 1: false, 2: false }, problem: "", note: "", locked: false });
    expect(withoutAdapter(choose(PORT_CHOICE.both))).toEqual({});
    expect(withoutAdapter(choose(PORT_CHOICE.both, [2]))).toEqual({ without_port_adapter: [2] });
    expect(lampOf(PORT_CHOICE.both).text).toBe("Сеанс не открыт");
  });
  it("one adapter for two ports: the server's problem until one port goes without", () => {
    expect(choose(PORT_CHOICE.single)).toMatchObject({ problem: PORT_CHOICE.single.port_adapter_problem, note: "" });
    expect(lampOf(PORT_CHOICE.single)).toEqual({ tone: "warn", text: "Не хватает перехода", detail: `${PORT_CHOICE.single.port_adapter_problem}. Снимите переход на одном из портов: сеанс откроется.` });
    expect(choose(PORT_CHOICE.single, [1])).toMatchObject({ problem: "", note: "", off: { 1: true, 2: false } });
    expect(lampOf(PORT_CHOICE.single, [1]).text).toBe("Сеанс не открыт");
  });
  it("an adapter out of use: its port works without, the reason is there, the problem is gone", () => {
    expect(choose(PORT_CHOICE.idle)).toMatchObject({ off: { 1: false, 2: true }, problem: "", note: "Порт 2: СИ.007 отмечен «Не используется»" });
    expect(withoutAdapter(choose(PORT_CHOICE.idle))).toEqual({ without_port_adapter: [2] });
  });
  it("no such cards or an old server: no choice at all, the request is as before", () => {
    expect([choose(PORT_CHOICE.none), choose({ ...PORT_CHOICE.both, ports: PORT_CHOICE.both.ports.map((one) => ({ ...one, port_adapter: undefined })) })]).toEqual([null, null]);
    expect(withoutAdapter(null)).toEqual({});
  });
  it("an open session shows how it works and changes nothing", () => {
    const session = { ...sessionOf(), cables: PORT_CHOICE.open.cables } as unknown as VnaBenchSession;
    expect(choose(PORT_CHOICE.open.stand, [], session)).toMatchObject({ off: { 1: true, 2: false }, locked: true, problem: "" });
  });
});

describe("the side of an adapter in a pair: the server does not turn it, so the window sends the one that mates", () => {
  const { socket, links } = OWNER_PAIR;
  const ports = OWNER_PAIR.ports.map((one) => ({ ...one, cables: one.cables.map((cable) => ({ ...cable, text: "SMA вилка – N вилка" })) }));   // the real cables of the shop
  const at = (chain: object[], port = 2) => stateOf({ session: sessionOf(), stand: { source: "session", ports, stored: true, links: links.before.map((one) => one.port === port ? { ...one, links: chain } : { ...one, links: [] }) } as never });
  const one = (text: string, reversed = false) => ({ ...links.after[1].links[0], instrument_id: "mf", text, reversed, status: { ...links.after[1].links[0].status, faces: null } });
  const pair = { ...socket.target, left: undefined, right: undefined } as unknown as VnaBenchTarget;
  const plug = (state: VnaBenchState) => (followStand(pair, state) as { right?: unknown }).right;
  it("port 2 ends with a вилка: «сторона 1 розетка – сторона 2 вилка» stands with its side 1 to the VNA, whatever was scanned", () => {
    expect(plug(at([one("3,5 мм розетка – 3,5 мм вилка")]))).toEqual([{ instrument_id: "mf", reversed: true }]);
    expect(plug(at([one("3,5 мм вилка – 3,5 мм розетка")]))).toEqual([{ instrument_id: "mf", reversed: false }]);
  });
  it("port 1 is the mirror of it", () => {
    const left = (state: VnaBenchState) => (followStand(pair, state) as { left?: unknown }).left;
    expect(left(at([one("3,5 мм розетка – 3,5 мм вилка")], 1))).toEqual([{ instrument_id: "mf", reversed: false }]);
    expect(left(at([one("3,5 мм вилка – 3,5 мм розетка")], 1))).toEqual([{ instrument_id: "mf", reversed: true }]);
  });
  it("equal ends and an unreadable card keep what the operator declared", () => {
    for (const text of ["3,5 мм розетка – 3,5 мм розетка", ""]) for (const reversed of [true, false]) expect(plug(at([one(text, reversed)]))).toEqual([{ instrument_id: "mf", reversed }]);
  });
  it("a СИ without a pair sends no chain: the server turns the adapter itself", () => {
    expect(followStand({ ...pair, pair_with: undefined } as VnaBenchTarget, at([one("3,5 мм розетка – 3,5 мм вилка")]))).not.toHaveProperty("right");
  });
});

describe("the stand cannot be built and the plan carries no refusal", () => {
  const { alone } = OWNER_PAIR;
  it("it is a refusal in the words of the stand; a refusal of its own and `can_build` true or null stay as they are", () => {
    const silent = { ...alone.plan, refusal: null } as unknown as VnaBenchPlan;
    expect(settledPlan(silent).refusal).toEqual({ code: "no_adapter", message: alone.plan.stand.reason });
    expect(settledPlan({ ...silent, stand: { ...silent.stand!, reason: "" } }).refusal!.message).toBe("Изделие не стыкуется с портом — проверьте переходы на стенде");
    for (const plan of [alone.plan as unknown as VnaBenchPlan, { ...silent, stand: { ...silent.stand!, can_build: null } }, { ...silent, stand: undefined }]) expect(settledPlan(plan)).toBe(plan);
  });
  it("a `stand` without `ports` does not break the scheme", () => {
    const session = sessionOf(), state = stateOf({ session });
    expect(() => buildStandChain({ state, session, target: alone.target as unknown as VnaBenchTarget, itemTitle: "x", fixtures: null, suggested: null, plan: { ...alone.plan, stand: { can_build: null, reason: "" } } as unknown as VnaBenchPlan })).not.toThrow();
  });
});

it("whose correction the measurement takes: from the plan of the server, never from what stands", () => {
  const one = (number: string, extra: object = {}) => ({ end: "A", instrument_id: number, number, name: "", text: "", characterized: true, ...extra });
  const words = (target: unknown, adapters: object[], refusal: object | null = null) => correctionWords(target as VnaBenchTarget, { adapters, refusal } as unknown as VnaBenchPlan, (id) => id.toUpperCase());
  expect(words(kb, [one("СИ.1"), one("СИ.2")])).toEqual({ bare: false, text: "✓ Поправка на переходы СИ.1, СИ.2 учтена" });   // an older server names no `corrected`
  const own = { kind: "adhoc" };
  expect(words(own, [one("СИ.1", { corrected: false }), one("СИ.2", { corrected: true })])).toEqual({ bare: true, text: "Поправка: СИ.2 учтена · СИ.1 — без поправки" });
  expect(words(own, [one("СИ.1", { corrected: false })])).toEqual({ bare: true, text: "Поправка: СИ.1 — без поправки" });
  expect(words(kb, [one("СИ.1", { characterized: false })])).toMatchObject({ bare: true });
  expect(words(kb, [one("СИ.1")], { code: "x", message: "y" })).toBeNull();   // refused: nothing will be applied
  expect(words(kb, [])).toBeNull();
  expect(words({ kind: "instrument", pair_with: "p", left: null, right: [{ instrument_id: "си.7" }] }, [])).toEqual({ bare: false, text: "✓ Поправка на оснастку СИ.7 учтена" });
});

describe("the side of an adapter: said, said the other way, or not said", () => {
  it("the drawing does not make up a side nobody said; equal ends stay equal", () => {
    const ff = parseFaces("3,5 мм розетка – 3,5 мм розетка"), mf = parseFaces("3,5 мм розетка – 3,5 мм вилка"), plug = { series: "3,5 мм", male: true, angled: false };
    for (const port of [1, 2] as const) {
      const placed = placeLink(ff, plug, port, null);
      expect([placed.side, reversedOf(placed, port), placed.inner, placed.outer]).toEqual([null, null, ff![0], ff![1]]);
      expect(placeLink(null, plug, port, null).side).toBeNull();
      expect(reversedOf(placeLink(mf, plug, port, null), port)).toBe(port === 2);   // different ends: the mating says it
    }
    expect([placeLink(ff, plug, 1, false).side, placeLink(ff, plug, 2, false).side, placeLink(ff, plug, 1, true).side]).toEqual([1, 2, 2]);
  });
  it("a pair gets the side of the stand; an unsaid one is left out, never `false`", () => {
    const at = (reversed: boolean | null) => ({ ...withStand([link("a1", "СИ.008", { reversed, status: { ...good, faces: ["3,5 мм розетка", "3,5 мм розетка"] } as never })]) });
    const pair = { kind: "instrument", instrument_id: "i1", number: "", name: "", serial_number: null, pair_with: "p" } as unknown as VnaBenchTarget;
    const left = (reversed: boolean | null) => (followStand(pair, at(reversed)) as { left?: unknown }).left;
    expect([left(null), left(false), left(true)]).toEqual([[{ instrument_id: "a1" }], [{ instrument_id: "a1", reversed: false }], [{ instrument_id: "a1", reversed: true }]]);
  });
  it("what the plan says about the side is shown and offered; without it nothing is", () => {
    const planOf = (extra: object) => ({ ...plan, adapters: [{ end: "A", instrument_id: "a1", number: "СИ.008", name: "", text: "", characterized: true, ...extra }] }) as unknown as VnaBenchPlan;
    const shown = (extra: object) => chainOf(withStand([link("a1", "СИ.008", { reversed: null })]), { target: kb, plan: planOf(extra) }).views![0].rows[0].reversed ?? null;
    expect([shown({}), shown({ reversed: true }), shown({ side_to_port: 2 }), shown({ side_to_port: 1 })]).toEqual([null, true, true, false]);
  });
});
