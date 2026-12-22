import { describe, expect, it } from "vitest";
import { benchMainAction, benchTargetKey, retriesChosen, retrySaid } from "./vnaBenchWorkflow";
import type { VnaBenchItem, VnaBenchPlan, VnaBenchState, VnaBenchStep, VnaBenchStepKey, VnaBenchTarget } from "./vnaBenchApi";

const target: VnaBenchTarget = { kind: "instrument", instrument_id: "si35", number: "СИ.035", name: "Переход", serial_number: null };
const plan: VnaBenchPlan = { screen_name: "Переход", band_mhz: [10, 18000], points: 1601, ifbw_hz: 1000, power_dbm: 0,
  traces: [], norm_vswr: 1.06, norm_source: "Паспорт", uncertainty: 0.012, connection_hint: null, refusal: null };
function state(): VnaBenchState {
  return { device: { pc_name: "ОТК", agent_online: true, agent_version: "1", instrument_number: "СИ.002", instrument_id: "si2",
    model: "Planar", serial: "1", s2vna_ready: true, warmup_min: 50, temperatures: null, acm: null, refusal: null, read_at: null },
    calibration: { valid: true, calibrated_at: null, valid_until: null, reason: null, temperatures: null }, due: [],
    session: { id: "s1", version: 1, status: "open", operator: "ОТК", started_at: "", command: null, checks: [], items: [],
      steps: [step("calibration")] } };
}
function step(key: VnaBenchStepKey, status: VnaBenchStep["status"] = "passed", refusal: VnaBenchStep["refusal"] = null): VnaBenchStep {
  return { key, status, result_text: null, refusal, finished_at: null };
}
const OLD_STEPS: VnaBenchStepKey[] = ["calibration", "confidence", "load_port1", "load_port2"];
function item(extra: Partial<VnaBenchItem> = {}): VnaBenchItem {
  return { id: "i1", version: 1, target, plan, connections_total: 3, connections: [], trace: [], verdict: null,
    refusal: null, recorded_at: null, recorded_to: null, ...extra };
}

describe("the single workplace action", () => {
  it("opens a session, calibrates the ACM and measures right after it — no confidence test, no LOAD (26.11.2026)", () => {
    const value = state(); value.session = null;
    expect(benchMainAction(value, target, null).kind).toBe("open");
    value.session = state().session!;
    value.session.steps = [step("calibration", "pending")];
    expect(benchMainAction(value, target, null)).toEqual({ kind: "step", step: "calibration", label: "Откалибровать АКМ" });
    value.session.steps = [];
    expect(benchMainAction(value, target, null)).toMatchObject({ kind: "step", step: "calibration" });
    value.session.steps = [step("calibration")];
    expect(benchMainAction(value, target, plan)).toEqual({ kind: "measure", label: "Измерить" });
  });

  it("an old session waiting for its LOAD or confidence test calibrates anew; a finished one measures", () => {
    const value = state();
    value.session!.steps = OLD_STEPS.map((key, index) => step(key, index < 2 ? "passed" : "pending"));
    expect(benchMainAction(value, target, plan)).toEqual({ kind: "step", step: "calibration", label: "Откалибровать заново" });
    value.session!.steps = OLD_STEPS.map((key) => step(key));
    expect(benchMainAction(value, target, plan)).toEqual({ kind: "measure", label: "Измерить" });
  });

  it("waits for a running calibration and running measurements", () => {
    const value = state(); value.session!.steps = [step("calibration", "running")];
    expect(benchMainAction(value, target, plan).kind).toBe("wait");
    value.session = state().session!;
    value.session.items = [item({ connections: [{ no: 1, status: "running", max_vswr: null, max_mhz: null, measured_at: null }] })];
    expect(benchMainAction(value, target, plan).kind).toBe("wait");
  });

  it("recalibrates after a failed or expired calibration and retries other refusals", () => {
    const value = state(); value.session!.steps = [step("calibration", "failed")];
    expect(benchMainAction(value, target, plan)).toMatchObject({ step: "calibration", label: "Откалибровать заново" });
    value.session!.steps = [step("calibration", "refused", { code: "temperature_unknown", message: "Температура не прочитана" })];
    expect(benchMainAction(value, target, plan)).toMatchObject({ step: "calibration", label: "Откалибровать заново" });
    value.session!.steps = [step("calibration", "refused", { code: "busy", message: "Занят" })];
    expect(benchMainAction(value, target, plan)).toMatchObject({ step: "calibration", label: "Повторить" });
    value.session = state().session!; value.calibration.valid = false;
    expect(benchMainAction(value, target, plan)).toMatchObject({ step: "calibration" });
  });

  it("measures only after target selection and a usable plan", () => {
    const value = state();
    expect(benchMainAction(value, null, null).reason).toBeTruthy();
    expect(benchMainAction(value, target, null).reason).toBeTruthy();
    expect(benchMainAction(value, target, plan)).toEqual({ kind: "measure", label: "Измерить" });
    expect(benchMainAction(value, target, { ...plan, refusal: { code: "no_norm", message: "Нет нормы" } }).reason).toBeTruthy();
  });

  it("opens a different band before attempting a measurement", () => {
    expect(benchMainAction(state(), target, { ...plan, refusal: { code: "other_calibration", message: "Другая полоса" } }))
      .toMatchObject({ kind: "open", label: "Откалибровать под этот объект" });
    // Owner 02.12.2026: a КБ that needs a finer step than the calibration — recalibrate on the finer grid.
    expect(benchMainAction(state(), target, { ...plan, grid_step_mhz: 9.8, refusal: { code: "other_calibration", message: "Шаг" } }))
      .toMatchObject({ kind: "open", label: "Откалибровать на частой сетке" });
    // The plan refusal is the reason next to the main button, in the server's words.
    expect(benchMainAction(state(), target, { ...plan, refusal: { code: "invalid", message: "План замера КБ не готов: нет полосы" } }).reason)
      .toBe("План замера КБ не готов: нет полосы");
  });

  it("repeats a border connection; a final instrument result is recorded by the server, no «Сохранить» step", () => {
    const value = state();
    const measured = item({ connections: [{ no: 2, status: "pending", max_vswr: null, max_mhz: null, measured_at: null }] });
    value.session!.items = [measured];
    expect(benchMainAction(value, target, plan)).toMatchObject({ kind: "connection", label: "Измерить: 2 из 3" });
    measured.verdict = { code: "pass", final: true, worst_vswr: 1.04, worst_mhz: 18000, norm_vswr: 1.06, uncertainty: 0.012, reason: null };
    // Owner 04.12.2026: the final verdict arrives recorded (and its label printed) — the next step is a new measurement.
    measured.recorded_at = "2026-11-23T10:00:00Z";
    measured.label_status = "offline";
    expect(benchMainAction(value, target, plan)).toEqual({ kind: "measure", label: "Измерить заново" });
    expect(benchMainAction(value, target, null).kind).not.toBe("record");
    // Only a record that failed on the server (or an old unrecorded one) offers writing it by hand.
    measured.recorded_at = null;
    measured.label_status = "record_failed";
    expect(benchMainAction(value, target, plan)).toEqual({ kind: "record", label: "Записать в карточку" });
  });

  it("keeps assembly results automatically recorded and never offers manual saving", () => {
    const value = state();
    const assembly: VnaBenchTarget = { kind: "assembly", task_id: "t1", task_number: "ПЗ-1", position: 1, name: "Кабель", item: "КБ1", serial: null };
    value.session!.items = [item({ target: assembly, verdict: { code: "pass", final: true, worst_vswr: 1.04, worst_mhz: 6000, norm_vswr: 1.2, uncertainty: null, reason: null } })];
    expect(benchMainAction(value, assembly, plan).label).toBe("Измерить заново");
    value.session = null;
    expect(benchMainAction(value, assembly, null).label).toBe("Открыть сеанс для КБ");
  });
});

it("keys a paired instrument target as si:A+B", () => {
  const base = { kind: "instrument" as const, instrument_id: "a", number: "СИ.050", name: "", serial_number: null };
  expect(benchTargetKey(base)).toBe("si:a");
  expect(benchTargetKey({ ...base, pair_with: "b" })).toBe("si:a+b");
  expect(benchTargetKey({ ...base, pair_with: null })).toBe("si:a");
});

it("«Повторить» belongs to the chosen object only when it is the lost one: pair partner, number, fixtures of a piece", () => {
  const failure = { text: "", detail: null };
  const si = { kind: "instrument" as const, instrument_id: "a", number: "", name: "", serial_number: null, pair_with: "b" };
  const own = { kind: "adhoc" as const, connector_a: "A", connector_b: "B", cable: "C", length_mm: 100, factory_number: "FRX.1" };
  const piece = { standard_id: "open", fixture_id: undefined, fixtures: [{ instrument_id: "fa", reversed: false }] };
  const chosen = (target: Parameters<typeof retriesChosen>[1]["target"] = null, capture: Parameters<typeof retriesChosen>[1]["capture"] = null) => ({ target, capture });
  expect(retriesChosen({ ...failure, target: si }, chosen({ ...si, left: [{ instrument_id: "f", reversed: false }] }))).toBe(false);   // то же СИ через другой переход — другой замер
  for (const other of [null, { ...si, pair_with: null }, { ...si, pair_with: "c" }, { ...si, instrument_id: "b", pair_with: "a" }, own]) {
    expect(retriesChosen({ ...failure, target: si }, chosen(other))).toBe(false);
  }
  expect(retriesChosen({ ...failure, target: own }, chosen({ ...own }))).toBe(true);
  expect(retriesChosen({ ...failure, target: own }, chosen({ ...own, factory_number: null }))).toBe(false);
  // Ответ сервера пишет пустые поля как null, экран — не пишет вовсе.
  expect(retriesChosen({ ...failure, capture: { ...piece, fixture_id: null as unknown as undefined } }, chosen(null, piece))).toBe(true);
  for (const other of [null, { ...piece, standard_id: "short" }, { ...piece, fixtures: [{ instrument_id: "fa", reversed: true }] }, { fixture_id: "fa" }]) {
    expect(retriesChosen({ ...failure, capture: piece }, chosen(null, other))).toBe(false);
  }
  expect(retrySaid({ ...failure, capture: piece }, chosen(null, piece))).toEqual({ capture: piece });
  // На кабелях изделие, а не проверка: говорим серверу изделие, он откажет. У калибровки и у старого ответа сверять нечего.
  expect([retriesChosen({ ...failure, check_id: "k" }, chosen(si)), retriesChosen({ ...failure, check_id: "k" }, chosen()), retrySaid({ ...failure, check_id: "k" }, chosen())]).toEqual([false, true, { check_id: "k" }]);
  expect(retrySaid({ ...failure, check_id: "k" }, chosen(si))).toEqual({ target: { ...si, left: null, right: null } });
  expect([retriesChosen(failure, chosen()), retrySaid(failure, chosen(si))]).toEqual([true, {}]);
});

it("«Повторить» compares the adapters too: the same СИ through others is another measurement; no side and an empty side are one", () => {
  const si = (extra: object) => ({ kind: "instrument", instrument_id: "i1", number: "СИ.1", name: "", serial_number: null, ...extra }) as unknown as VnaBenchTarget;
  const lost = { text: "", detail: null, name: "СИ.1", target: si({ left: [{ instrument_id: "a", reversed: true }], right: null }) };
  const on = (extra: object) => retriesChosen(lost, { target: si(extra), capture: null });
  expect(on({ left: [{ instrument_id: "a", reversed: true }] })).toBe(true);
  expect(on({ left: [{ instrument_id: "a", reversed: true }], right: [] })).toBe(true);
  for (const other of [{}, { left: [{ instrument_id: "a", reversed: false }] }, { left: [{ instrument_id: "b", reversed: true }] }, { right: [{ instrument_id: "a", reversed: true }] }]) expect(on(other)).toBe(false);
  expect(retrySaid(lost, { target: si({ left: [{ instrument_id: "a", reversed: true }] }), capture: null }).target).toMatchObject({ right: null });   // both sides are always named
  const own = (extra: object) => ({ kind: "adhoc", connector_a: "A", connector_b: "B", cable: "RG", length_mm: 100, ...extra }) as unknown as VnaBenchTarget;
  const chained = { text: "", detail: null, name: "сборка", target: own({ chain1: ["a"], chain2: [] }) };
  expect([own({ chain1: ["a"] }), own({}), own({ chain1: ["b"] })].map((target) => retriesChosen(chained, { target, capture: null }))).toEqual([true, false, false]);
  expect(retriesChosen({ ...chained, target: own({}) }, { target: own({ chain1: ["b"] }), capture: null })).toBe(true);   // the server did not name the chain
});
