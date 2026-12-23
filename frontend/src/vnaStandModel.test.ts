import { expect, it, vi } from "vitest";
import type { ProductionInstrument } from "./api";
import {
  buildStandChain, calibrationLeft, chainNumbers, deriveStandStatus, identText, isUnused, standPorts, type StatusInput,
} from "./vnaStandModel";
import type { BenchAction } from "./vnaBenchWorkflow";
import type { VnaBenchPlan, VnaBenchSession, VnaBenchState, VnaBenchTarget } from "./vnaBenchApi";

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
  state: stateOf(), session: null, target: null, itemTitle: "", plan: null, fixtures: null, suggested: null, locked: false,
  onSide: vi.fn(), onPorts: vi.fn(), ...extra });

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

it("never offers a card marked «Не используется» in «заменить»; the mounted adapter stays drawn", () => {
  const cards = [{ id: "a2", status: "Не используется" }, { id: "a3", status: "Действует" }, { id: "a1", status: "Не используется" }] as unknown as ProductionInstrument[];
  expect(isUnused(cards, "a2")).toBe(true);
  expect(isUnused(null, "a2")).toBe(false);
  const chain = buildStandChain(input({ target: kb, itemTitle: "x", plan, fixtures: cards }));
  expect(chain.left[0].number).toBe("СИ.008");   // the planner mounted it — it is drawn, whatever its status
  expect(chain.left[0].replace?.items.map((entry) => entry.number)).toEqual(["СИ.008", "СИ.011"]);
});

it("offers «заменить» to a plain item only with choices, and not while locked", () => {
  const instrument: VnaBenchTarget = { kind: "instrument", instrument_id: "i1", number: "СИ.035", name: "Переход", serial_number: "N1", left: [{ instrument_id: "f1", reversed: false }] };
  const choice = { instrument_id: "f1", number: "СИ.041", name: "n", text: "t", reversed: false, measured: true, article: "ADP1A", serial_number: "F1", grn: "G" };
  const other = { ...choice, instrument_id: "f2", number: "СИ.043" };
  const suggested = { ids: new Set(["f1"]), choices: { left: [choice, other], right: [] } };
  const open = buildStandChain(input({ target: instrument, itemTitle: "СИ.035", plan: {} as VnaBenchPlan, suggested }));
  expect(open.left[0]).toMatchObject({ number: "СИ.041", auto: true, article: "ADP1A", serial_number: "F1", grn: "G" });
  expect(open.left[0].replace?.items.map((entry) => entry.number)).toEqual(["СИ.041", "СИ.043", "напрямую"]);
  expect(open.direct.right).toBeNull();
  const locked = buildStandChain(input({ target: instrument, itemTitle: "СИ.035", plan: {} as VnaBenchPlan, suggested, locked: true }));
  expect(locked.left[0].replace).toBeNull();
});

it("a pick in «заменить» calls the caller with the side and the fixture", () => {
  const onSide = vi.fn();
  const instrument: VnaBenchTarget = { kind: "instrument", instrument_id: "i1", number: "СИ.035", name: "П", serial_number: null };
  const choice = { instrument_id: "f2", number: "СИ.043", name: "n", text: "t", reversed: true, measured: false };
  const chain = buildStandChain(input({ target: instrument, itemTitle: "x", plan: {} as VnaBenchPlan, onSide,
    suggested: { ids: new Set(), choices: { left: [choice], right: [] } } }));
  expect(chain.direct.left?.summary).toBe("добавить переход");
  chain.direct.left?.items[0].pick();
  expect(onSide).toHaveBeenCalledWith("left", [{ instrument_id: "f2", reversed: true }]);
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

it("a failed step is amber while it can be repeated, red when only the stop is left", () => {
  const stuck = (can_retry?: boolean) => status({ state: stateOf({ session: sessionOf({ state: "recovery_required", can_retry }) }) });
  expect(stuck(true)).toEqual({ tone: "warn", text: "Последний шаг не выполнен" });
  expect(stuck(false)).toEqual({ tone: "danger", text: "Сеанс остановлен — его нужно прервать" });
  expect(stuck(undefined).tone).toBe("danger");   // an answer without the field: a server that offers no repeat
});

it("never calls the stand ready while a failed check of the VNA stops the measurements; the verdict already made stays", () => {
  const due = [{ kind: "monthly", due_at: null, last_at: null, status: "failed" }] as never;
  const stopped = stateOf({ session: sessionOf(), due });
  for (const extra of [{}, { target: kb }, { target: kb, plan: {} as VnaBenchPlan }]) expect(status({ state: stopped, ...extra })).toEqual({ tone: "danger", text: "Замеры остановлены" });
  const verdict = { code: "pass", final: true, worst_vswr: 1.02, worst_mhz: 100, norm_vswr: 1.06, uncertainty: 0.01, reason: null };
  expect(status({ state: stopped, target: kb, plan: {} as VnaBenchPlan, item: { target: kb, verdict } as never, targetTitle: "№ 3" }).text).toMatch(/№ 3$/);
  expect(status({ state: stopped, action: { kind: "check", label: "Продолжить проверку ВАЦ" } }))
    .toEqual({ tone: "warn", text: "Проверка ВАЦ не закончена — ждёт подключения меры" });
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
  const busy = stateOf({ session: sessionOf({ command: { label: "калибровка АКМ", since: "2026-12-21T10:00:00+01:00", state: "running" } as never }) });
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
  const at = (hour: number) => Date.parse(`2026-12-21T${String(hour).padStart(2, "0")}:00:00+01:00`);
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
