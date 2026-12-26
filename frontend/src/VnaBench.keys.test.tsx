import { act, cleanup, fireEvent, render, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { productionApi, rfInterfacesApi } from "./api";
import { VnaBench } from "./VnaBench";
import { vnaBenchApi, type VnaBenchPlan, type VnaBenchState, type VnaBenchTarget } from "./vnaBenchApi";
import { OWNER_PAIR } from "./vnaItemStand.fixture";

/* Главная клавиша на экране всегда одна, и её можно нажать — или лампа говорит, что мешает. Перебираются все сочетания: что стоит × что
   ответил план × в каком шаге сеанс × есть ли итог × открыта ли форма «Измерить заново». */
vi.mock("./vnaQueueApi", async (original) => ({ ...await original<object>(), loadVnaQueue: () => new Promise(() => {}) }));
afterEach(() => vi.restoreAllMocks());

const { alone, plug, socket, links } = OWNER_PAIR;
const standing = links.before[0].links[0], a1 = standing.instrument_id;
const link = (over: object = {}) => ({ ...standing, ...over });
const STANDS: Record<string, object[]> = {
  empty: [], planned: [link()], carried: [link({ carried_over: true, confirmed: false, source: "carried-over" })], extra: [link({ instrument_id: "z9", number: "ВО.099" })],
  overdue: [link({ status: { ...standing.status, control_overdue: true, control_text: "контроль просрочен" } })],
};
const kb = { kind: "assembly", task_id: "t1", task_number: "ПЗ-1", position: 3, serial: "FRX.1.КБ1.3", name: "Кабель", item: "КБ1", operation_id: "op" } as unknown as VnaBenchTarget;
const si = { ...alone.target, number: "ВО.311", name: "Переход", serial_number: null } as unknown as VnaBenchTarget;
const pair = { ...plug.target, number: "ВО.311", name: "Переход", serial_number: null, pair_number: "ВО.055" } as unknown as VnaBenchTarget;
const own = { kind: "adhoc", connector_a: "A", connector_b: "B", cable: "RG", length_mm: 100, name: "Сборка", factory_number: "" } as unknown as VnaBenchTarget;
const kit = { kind: "instrument", instrument_id: "kit", number: "ВО.004", name: "Набор мер", serial_number: null, kit: "SMA-MF06" } as unknown as VnaBenchTarget;
const usual = { ...socket.plan, stand: undefined, pair_choices: undefined, pair_series: undefined, refusal: null, adapters: [{ end: "A", instrument_id: a1, number: standing.number, name: "", text: standing.text, characterized: true }] };
const PLANS: Record<string, [VnaBenchTarget, object | null]> = {
  "КБ: ok": [kb, usual], "КБ: refused": [kb, { ...usual, refusal: { code: "invalid", message: "нельзя" } }], "КБ: a place is empty": [kb, { ...usual, adapters: [], refusal: { code: "no_adapter", message: "нет перехода" } }],
  "КБ: another calibration": [kb, { ...usual, refusal: { code: "other_calibration", message: "другая сетка" } }], "КБ: not read": [kb, null],
  "СИ: needs a pair": [si, alone.plan], "СИ: needs an adapter": [si, { ...alone.plan, stand: { ...alone.plan.stand, ports: alone.plan.stand.ports.map((one) => ({ ...one, adapters: one.adapters.map((each) => ({ ...each, measured: true })) })) } }],
  "pair: does not reach the port": [pair, plug.plan], "pair: nothing closes the gap": [pair, { ...plug.plan, stand: { ...plug.plan.stand, ports: plug.plan.stand.ports.map((one) => ({ ...one, adapters: [] })) } }],
  "pair: may not be taken": [pair, { ...plug.plan, stand: { can_build: null, reason: "", ports: [] }, refusal: { code: "pair_invalid", message: "не берут" } }], "pair: ok": [pair, socket.plan], "pair: not read": [pair, null],
  "своя сборка: ok": [own, usual], "своя сборка: without a correction": [own, { ...usual, adapters: [{ ...usual.adapters[0], corrected: false }] }], "своя сборка: refused": [own, { ...usual, refusal: { code: "adapter_uncharacterized", message: "сначала померьте" } }], "своя сборка: not read": [own, null],
  "СИ: another calibration": [si, { ...alone.plan, stand: undefined, refusal: { code: "other_calibration", message: "другая сетка" } }], "a kit": [kit, null],
};
const LEFT = [{ id: "c1", version: 1, kind: "weekly", mode: "compare", status: "passed", on_cables: { text: "Снимите ВО.004 с кабелей", press: "p1" }, phases: [], result_text: null, refusal: null,
  started_at: "2026-12-22T09:00:00+01:00", finished_at: "2026-12-22T09:01:00+01:00" }];
/** Проверку открыли, «Измерить» в ней не нажимали: сервер не говорит ни `holds`, ни `on_cables`. */
const OPENED = { id: "c1", version: 1, kind: "monthly", status: "pending", holds: null, on_cables: null, phases: [{ key: "thru", label: "Перемычка", status: "pending", connection_no: 1, connections_total: 3, result_text: null }],
  result_text: null, refusal: null, started_at: "2026-12-22T09:00:00+01:00", finished_at: null };
const failure = (over: object) => ({ state: "recovery_required", can_retry: true, failure: { text: "Не вышло.", detail: null, go_on: true, name: null, target: null, capture: null, check_id: null, ...over } });
const COLD = [{ key: "calibration", status: "pending", result_text: null, refusal: null, finished_at: null }];
const STEPS: Record<string, (target: VnaBenchTarget) => object> = {
  ready: () => ({}), "not calibrated": () => ({ steps: COLD }),
  "not calibrated, only the stop is left": () => ({ ...failure({}), can_retry: false, steps: COLD }), "not calibrated, must be repeated": () => ({ ...failure({ go_on: false }), steps: COLD }),
  "a view is lost": () => failure({}), "this sweep is lost": (target) => failure({ name: "она", target }), "another sweep is lost": () => failure({ name: "другая", target: { ...kb, position: 9 } }),
  "the VNA is off": () => ({ off: true }), "must be repeated": () => failure({ go_on: false }), "only the stop is left": () => ({ ...failure({}), can_retry: false }),
  // «Измерить» в проверке нажали, а последний шаг прерван: она держит стенд — на кабелях её мера.
  "a begun check was broken off": () => ({ checks: [{ id: "c1", version: 1, kind: "monthly", status: "refused", holds: "Идёт ежемесячная проверка ВАЦ: сначала закончите её", phases: [1, 2].map((no) => ({ key: "thru", label: "Перемычка", status: no === 1 ? "passed" : "pending", connection_no: no,
    connections_total: 3, result_text: null })), result_text: null, refusal: { code: "stopped", message: "" }, started_at: "2026-12-22T09:00:00+01:00", finished_at: null }] }),
  "a piece of a check is on the cables": () => ({ checks: LEFT }),
  // «Измерить» в проверке отклонили, а изделие ждало повтора: ВО.004 на кабелях, потерянный шаг — на месте.
  "this sweep is lost, a piece of a check is on the cables": (target) => ({ ...failure({ name: "она", target }), checks: LEFT }),
  "another sweep is lost, a piece of a check is on the cables": () => ({ ...failure({ name: "другая", target: { ...kb, position: 9 } }), checks: LEFT }),
  "a view is lost, a piece of a check is on the cables": () => ({ ...failure({}), checks: LEFT }),
  "a failed check, its piece is on the cables": () => ({ stopped: true, checks: [{ ...LEFT[0], status: "failed" }] }),
  "a check of the VNA waits": () => ({ checks: [{ ...OPENED, holds: "Идёт ежемесячная проверка ВАЦ: сначала закончите её" }] }), "a check was opened by mistake": () => ({ checks: [OPENED] }),
  "a failed check stops the VNA": () => ({ stopped: true }),
};
const verdict = (over: object) => ({ code: "pass", worst_vswr: 1.1, worst_mhz: 100, norm_vswr: 1.35, uncertainty: 0.02, reason: "", final: true, ...over });
const ITEMS: Record<string, object | null> = { none: null, pass: verdict({}), fail: verdict({ code: "fail" }), "to decide": verdict({ code: "border", final: false, decision_needed: true }), "to confirm": verdict({ final: false, confirmation_needed: true }) };

function bench(target: VnaBenchTarget, plan: object | null, stand: object[], step: object, item: object | null): VnaBenchState {
  const calibrated = !("steps" in step);
  return { device: { pc_name: "ПК", agent_online: true, vna_online: !("off" in step), agent_version: "2.16", instrument_number: "ВО.1", instrument_id: "v", model: "Planar", serial: "1", s2vna_ready: true, warmup_min: 95, temperatures: null, acm: null, refusal: null, read_at: null },
    calibration: { valid: calibrated, calibrated_at: calibrated ? "2026-12-22T08:00:00+01:00" : null, valid_until: calibrated ? "2026-12-22T18:00:00+01:00" : null, reason: null, temperatures: null },
    due: "stopped" in step ? [{ kind: "monthly", due_at: null, last_at: "2026-12-22T09:00:00+01:00", status: "failed" }] : [],
    stand: { source: "session", ports: OWNER_PAIR.ports, stored: true, links: [{ port: 1, links: stand, unused: null }, { port: 2, links: [], unused: null }] },
    session: { id: "s1", version: 1, status: "open", state: "ready", owned: true, can_recover: true, error: null, started_at: "2026-12-22T08:00:00+01:00", operator: "x", command: null, checks: [], steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null, finished_at: null }],
      items: [{ id: "i1", version: 1, target, plan: plan ?? usual, connections_total: 1, connections: [], trace: [], verdict: item, refusal: item ? null : { code: "x", message: "не выполнен" }, recorded_at: item ? "2026-12-22T10:00:00+01:00" : null, recorded_to: null }], ...step } } as unknown as VnaBenchState;
}
const TASK = { task: { id: "t1", number: "ПЗ-1", name: "Кабель", quantity: 2, project: "1К.", item: "КБ1" }, etk: null, norm: { status: "ok", reason: "", vswr_max: 1.35, band_mhz: [1, 6000], ends: [] }, control: { mode: "all", every: null }, required: { total: 2, measured: 0 },
  serials: [3, 4].map((position) => ({ position, serial_id: `x${position}`, serial_number: "x", factory_number: `FRX.1.КБ1.${position}`, status: "", attempts: 0, in_sample: true, latest: null })) };
declare const process: { env: Record<string, string | undefined> };
/** Все сочетания — 3000 окон, около двух минут: `VNA_KEYS=all`. В обычном прогоне план × шаг × итог перебираются полностью, а то, что стоит, —
 *  полностью без итога и в обычном сеансе, а на остальных шагах с итогом — по очереди: каждый стенд встречается с каждым планом, шагом и итогом. */
const ALL = process.env.VNA_KEYS === "all";
const QUIET = ["Готов к замеру", "Стенд готов", "Годен", "Не годен", "Набор мер"];   // лампа, которая ничего не объясняет
/** Что не так с главной клавишей; "" — всё в порядке. */
function fault(): string {
  const keys = Array.from(document.querySelectorAll<HTMLButtonElement>(".vna-bench button.primary")), lamp = document.querySelector(".vb-lamp strong")?.textContent ?? "";
  if (keys.length !== 1) return `${lamp}: ${JSON.stringify(keys.map((key) => key.textContent))}`;
  // форма ждёт причину — она сама просит её поле
  const told = /не на связи|пока нельзя/u.test(document.querySelector(".vb-read")?.textContent ?? "");   // итог занял лампу — причина стоит под ним
  return keys[0].disabled && QUIET.includes(lamp) && !told && !(keys[0].closest("form") && !keys[0].closest("form")!.querySelector("input")!.value) ? `${lamp}: «${keys[0].textContent}» выключена без объяснения` : "";
}

/** Окно с ответами сервера: состояние и план (нет плана — нет связи). */
function show(now: VnaBenchState, plan: object | null) {
  vi.spyOn(vnaBenchApi, "state").mockResolvedValue(now); vi.spyOn(vnaBenchApi, "preview").mockResolvedValue(now); vi.spyOn(vnaBenchApi, "targets").mockResolvedValue({ targets: [] }); vi.spyOn(vnaBenchApi, "startSession").mockResolvedValue(now); vi.spyOn(vnaBenchApi, "close").mockResolvedValue(now);
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ rows: [], truncated: false } as never); vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] }); vi.spyOn(productionApi, "vswrTask").mockResolvedValue(TASK as never);
  vi.spyOn(rfInterfacesApi, "get").mockResolvedValue({ rf: { interfaces: [{ series: "SMA", body: "вилка" }, { series: "TNC", body: "вилка" }] } } as never);
  vi.spyOn(vnaBenchApi, "plan").mockImplementation(async () => { if (!plan) throw new Error("нет связи"); return plan as VnaBenchPlan; });
  render(<VnaBench canEdit />);
}

it.each(["carried", "extra"])("a waiting check goes before the stand of the piece (%s): the main key leads to it, the stand asks for nothing", async (stood) => {
  show(bench(kb, usual, STANDS[stood], {}, null), usual);
  await waitFor(() => expect(document.querySelector(".vb-keys button.primary")?.textContent).toMatch(/^Подтвердить/));   // без проверки — сначала стенд
  cleanup(); vi.restoreAllMocks();
  show(bench(kb, usual, STANDS[stood], STEPS["a check of the VNA waits"](kb), null), usual);
  await waitFor(() => expect(document.querySelector(".vb-lamp strong")?.textContent).toBe("Проверка ВАЦ ждёт"));
  await waitFor(() => expect(vnaBenchApi.plan).toHaveBeenCalled());
  for (let turn = 0; turn < 3; turn += 1) await act(async () => {});
  expect([...document.querySelectorAll(".vb-keys button")].map((key) => key.textContent)).toEqual(["Продолжить проверку ВАЦ"]);
});

it.each(["carried", "extra"])("a check opened by mistake changes nothing for the chosen item: the same lamp and keys, whatever stands on the ports (%s) and whether its plan was read", async (stood) => {
  for (const plan of [usual, null]) {
    const seen: (string | null | undefined)[][] = [];
    for (const step of ["ready", "a check was opened by mistake"]) {
      show(bench(kb, plan, STANDS[stood], STEPS[step](kb), null), plan);
      await waitFor(() => expect(vnaBenchApi.plan).toHaveBeenCalled());
      for (let turn = 0; turn < 3; turn += 1) await act(async () => {});
      seen.push([document.querySelector(".vb-lamp strong")?.textContent, ...[...document.querySelectorAll(".vb-keys button")].map((key) => key.textContent)]);
      cleanup(); vi.restoreAllMocks();
    }
    expect(seen[1]).toEqual(seen[0]);
    expect(seen[0]).not.toContain("Продолжить проверку ВАЦ");
  }
});

it("a waiting check goes before a plan that was not read: there is nothing to read it for yet", async () => {
  show(bench(kb, usual, [], {}, null), null);
  await waitFor(() => expect([...document.querySelectorAll(".vb-keys button")].map((key) => key.textContent)).toContain("Повторить чтение плана"));
  cleanup(); vi.restoreAllMocks();
  show(bench(kb, usual, [], STEPS["a check of the VNA waits"](kb), null), null);
  await waitFor(() => expect(vnaBenchApi.plan).toHaveBeenCalled());
  for (let turn = 0; turn < 3; turn += 1) await act(async () => {});
  expect([...document.querySelectorAll(".vb-keys button")].map((key) => key.textContent)).toEqual(["Продолжить проверку ВАЦ"]);
  expect(document.querySelector(".vb-read")).not.toHaveTextContent("План замера не прочитан");
});

it.each(["carried", "extra"])("what a check has left on the cables goes before the stand of the piece (%s) and before a plan that was not read", async (stood) => {
  for (const plan of [usual, null]) {
    show(bench(kb, plan, STANDS[stood], STEPS["a piece of a check is on the cables"](kb), verdict({})), plan);
    await waitFor(() => expect(vnaBenchApi.plan).toHaveBeenCalled());
    for (let turn = 0; turn < 3; turn += 1) await act(async () => {});
    expect([...document.querySelectorAll(".vb-keys button")].map((key) => key.textContent)).toEqual(["Снято — к изделиям"]);   // ни «Перемерить», ни причины перемера
    expect(document.querySelector(".vb-read")).toHaveTextContent(/Снимите ВО\.004 с кабелей$/);   // последней строкой, прямо над клавишей — и под итогом прошлого замера
    expect(document.querySelector(".vb-read")).not.toHaveTextContent("План замера не прочитан");
    cleanup(); vi.restoreAllMocks();
  }
});

it.each(Object.keys(STEPS))("one main key: %s", async (step) => {
  const wrong: string[] = [];
  const names = { plans: Object.keys(PLANS), stands: Object.keys(STANDS), items: Object.keys(ITEMS), steps: Object.keys(STEPS) };
  for (const [planned, [target, plan]] of Object.entries(PLANS)) for (const [stood, stand] of Object.entries(STANDS)) for (const [done, item] of Object.entries(ITEMS)) {
    if (!ALL && step !== "ready" && item && names.stands.indexOf(stood) !== (names.plans.indexOf(planned) + names.items.indexOf(done) + names.steps.indexOf(step)) % names.stands.length) continue;
    if (target === kit && item) continue;   // мера набора итогом изделия не бывает
    const now = bench(target, plan, stand, STEPS[step](target), item as object | null);
    show(now, plan);
    await waitFor(() => { const lamp = document.querySelector(".vb-lamp")?.textContent; if (!lamp || lamp.startsWith("Считаю")) throw new Error("not settled"); });
    if (target !== kit) await waitFor(() => expect(vnaBenchApi.plan).toHaveBeenCalled());
    for (let turn = 0; turn < 3; turn += 1) await act(async () => {});   // ответ плана и всё, что он за собой ведёт
    const clean = document.querySelector<HTMLInputElement>(".vb-clean input");
    if (clean && !clean.checked) fireEvent.click(clean);   // «Разъёмы осмотрены» стоит прямо над клавишей: её и ждут
    const at = `${planned} · ${stood} · ${done}`;
    if (fault()) wrong.push(`${at} — ${fault()}`);
    const again = Array.from(document.querySelectorAll<HTMLButtonElement>(".vb-keys button")).find((button) => button.textContent === "Перемерить");   // по роли — в разы дольше
    if (again && !again.disabled) {
      fireEvent.click(again);
      if (fault()) wrong.push(`${at} · the form — ${fault()}`);
      const why = document.querySelector<HTMLInputElement>('input[name="remeasure-reason"]');
      if (why) fireEvent.change(why, { target: { value: "проверка" } });
      if (fault()) wrong.push(`${at} · the form with a reason — ${fault()}`);
    }
    cleanup(); vi.restoreAllMocks();
  }
  expect(wrong).toEqual([]);
}, 120000);
