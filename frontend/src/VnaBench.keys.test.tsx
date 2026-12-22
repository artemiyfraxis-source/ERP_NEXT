import { cleanup, render, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { productionApi, rfInterfacesApi } from "./api";
import { VnaBench } from "./VnaBench";
import { vnaBenchApi, type VnaBenchPlan, type VnaBenchState, type VnaBenchTarget } from "./vnaBenchApi";
import { OWNER_PAIR } from "./vnaItemStand.fixture";

/* Главная клавиша на экране всегда одна. Перебираются все сочетания: что стоит × что ответил план × в каком шаге сеанс × есть ли итог. */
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
const usual = { ...socket.plan, stand: undefined, pair_choices: undefined, pair_series: undefined, refusal: null, adapters: [{ end: "A", instrument_id: a1, number: standing.number, name: "", text: standing.text, characterized: true }] };
const PLANS: Record<string, [VnaBenchTarget, object | null]> = {
  "КБ: ok": [kb, usual], "КБ: refused": [kb, { ...usual, refusal: { code: "invalid", message: "нельзя" } }], "КБ: a place is empty": [kb, { ...usual, adapters: [], refusal: { code: "no_adapter", message: "нет перехода" } }],
  "КБ: another calibration": [kb, { ...usual, refusal: { code: "other_calibration", message: "другая сетка" } }], "КБ: not read": [kb, null],
  "СИ: needs a pair": [si, alone.plan], "СИ: needs an adapter": [si, { ...alone.plan, stand: { ...alone.plan.stand, ports: alone.plan.stand.ports.map((one) => ({ ...one, adapters: one.adapters.map((each) => ({ ...each, measured: true })) })) } }],
  "pair: does not reach the port": [pair, plug.plan], "pair: nothing closes the gap": [pair, { ...plug.plan, stand: { ...plug.plan.stand, ports: plug.plan.stand.ports.map((one) => ({ ...one, adapters: [] })) } }],
  "pair: may not be taken": [pair, { ...plug.plan, stand: { can_build: null, reason: "", ports: [] }, refusal: { code: "pair_invalid", message: "не берут" } }], "pair: ok": [pair, socket.plan], "pair: not read": [pair, null],
};
const failure = (over: object) => ({ state: "recovery_required", can_retry: true, failure: { text: "Не вышло.", detail: null, go_on: true, name: null, target: null, capture: null, check_id: null, ...over } });
const STEPS: Record<string, (target: VnaBenchTarget) => object> = {
  ready: () => ({}), "not calibrated": () => ({ steps: [{ key: "calibration", status: "pending", result_text: null, refusal: null, finished_at: null }] }),
  "a view is lost": () => failure({}), "this sweep is lost": (target) => failure({ name: "она", target }), "another sweep is lost": () => failure({ name: "другая", target: { ...kb, position: 9 } }),
  "must be repeated": () => failure({ go_on: false }), "only the stop is left": () => ({ ...failure({}), can_retry: false }),
};
const verdict = (over: object) => ({ code: "pass", worst_vswr: 1.1, worst_mhz: 100, norm_vswr: 1.35, uncertainty: 0.02, reason: "", final: true, ...over });
const ITEMS: Record<string, object | null> = { none: null, pass: verdict({}), fail: verdict({ code: "fail" }), "to decide": verdict({ code: "border", final: false, decision_needed: true }), "to confirm": verdict({ final: false, confirmation_needed: true }) };

function bench(target: VnaBenchTarget, plan: object | null, stand: object[], step: object, item: object | null): VnaBenchState {
  const calibrated = !("steps" in step);
  return { device: { pc_name: "ПК", agent_online: true, vna_online: true, agent_version: "2.16", instrument_number: "ВО.1", instrument_id: "v", model: "Planar", serial: "1", s2vna_ready: true, warmup_min: 95, temperatures: null, acm: null, refusal: null, read_at: null },
    calibration: { valid: calibrated, calibrated_at: calibrated ? "2026-12-22T10:00:00+03:00" : null, valid_until: calibrated ? "2026-12-22T20:00:00+03:00" : null, reason: null, temperatures: null }, due: [],
    stand: { source: "session", ports: OWNER_PAIR.ports, stored: true, links: [{ port: 1, links: stand, unused: null }, { port: 2, links: [], unused: null }] },
    session: { id: "s1", version: 1, status: "open", state: "ready", owned: true, can_recover: true, error: null, started_at: "2026-12-22T10:00:00+03:00", operator: "x", command: null, checks: [], steps: [{ key: "calibration", status: "passed", result_text: null, refusal: null, finished_at: null }],
      items: [{ id: "i1", version: 1, target, plan: plan ?? usual, connections_total: 1, connections: [], trace: [], verdict: item, refusal: item ? null : { code: "x", message: "не выполнен" }, recorded_at: item ? "2026-12-22T12:00:00+03:00" : null, recorded_to: null }], ...step } } as unknown as VnaBenchState;
}
const TASK = { task: { id: "t1", number: "ПЗ-1", name: "Кабель", quantity: 2, project: "1К.", item: "КБ1" }, etk: null, norm: { status: "ok", reason: "", vswr_max: 1.35, band_mhz: [1, 6000], ends: [] }, control: { mode: "all", every: null }, required: { total: 2, measured: 0 },
  serials: [3, 4].map((position) => ({ position, serial_id: `x${position}`, serial_number: "x", factory_number: `FRX.1.КБ1.${position}`, status: "", attempts: 0, in_sample: true, latest: null })) };
const mainKeys = () => Array.from(document.querySelectorAll<HTMLButtonElement>(".vna-bench button.primary")).map((button) => button.textContent);

it.each(Object.keys(STEPS))("one main key: %s", async (step) => {
  const wrong: string[] = [];
  for (const [planned, [target, plan]] of Object.entries(PLANS)) for (const [stood, stand] of Object.entries(STANDS)) for (const [done, item] of Object.entries(ITEMS)) {
    if (item && plan !== usual && planned !== "pair: ok") continue;   // an earlier verdict does not depend on how the plan refuses
    const now = bench(target, plan, stand, STEPS[step](target), item as object | null);
    vi.spyOn(vnaBenchApi, "state").mockResolvedValue(now); vi.spyOn(vnaBenchApi, "preview").mockResolvedValue(now); vi.spyOn(vnaBenchApi, "targets").mockResolvedValue({ targets: [] }); vi.spyOn(vnaBenchApi, "startSession").mockResolvedValue(now); vi.spyOn(vnaBenchApi, "close").mockResolvedValue(now);
    vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ rows: [], truncated: false } as never); vi.spyOn(productionApi, "instruments").mockResolvedValue({ instruments: [] }); vi.spyOn(productionApi, "vswrTask").mockResolvedValue(TASK as never);
    vi.spyOn(rfInterfacesApi, "get").mockResolvedValue({ rf: { interfaces: [{ series: "SMA", body: "вилка" }, { series: "TNC", body: "вилка" }] } } as never);
    vi.spyOn(vnaBenchApi, "plan").mockImplementation(async () => { if (!plan) throw new Error("нет связи"); return plan as VnaBenchPlan; });
    render(<VnaBench canEdit />);
    await waitFor(() => { const lamp = document.querySelector(".vb-lamp")?.textContent; if (!lamp || lamp.startsWith("Считаю")) throw new Error("not settled"); });
    await new Promise((settled) => setTimeout(settled, 5));
    const keys = mainKeys();
    if (keys.length !== 1) wrong.push(`${planned} · ${stood} · ${done}: ${JSON.stringify(keys)}`);
    cleanup(); vi.restoreAllMocks();
  }
  expect(wrong).toEqual([]);
}, 60000);
