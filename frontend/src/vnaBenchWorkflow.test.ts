import { describe, expect, it } from "vitest";
import { benchMainAction, benchTargetKey, checkStep, openCheck, otherLinks, retriesChosen, retrySaid, saidLinks, withLinks, type BenchChosen } from "./vnaBenchWorkflow";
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

  it("the check that holds the stand leads the main key back to it, whatever its steps look like; the window counts nothing itself", () => {
    const value = state(), phase = (status: "passed" | "pending") => ({ key: "x", label: "Мера", status, connection_no: 1, connections_total: 3, result_text: null });
    const check = (id: string, kind: "monthly" | "reference" | "weekly", extra: object = {}) => ({ id, version: 1, kind, status: "pending" as const, phases: [phase("pending"), phase("pending")],
      result_text: null, refusal: null, started_at: "", finished_at: null, ...extra });
    const kind = (...checks: ReturnType<typeof check>[]) => { value.session!.checks = checks; return benchMainAction(value, target, plan).kind; };
    const holds = "Идёт ежемесячная проверка ВАЦ: сначала закончите её", stopped = { status: "refused", refusal: { code: "stopped", message: "" } };
    // Съёмку кривой открыли, но «Измерить» в ней не нажимали: выбранное изделие меряют; ничего не выбрано — больше на стенде делать нечего.
    expect(kind(check("c", "reference"))).toBe("measure");
    expect(benchMainAction(value, null, null)).toEqual({ kind: "check", label: "Продолжить проверку ВАЦ" });
    expect([kind(check("w", "weekly")), kind(check("m", "monthly"))]).toEqual(["check", "check"]);   // сервер до 24.12.2026 о нажатом не говорит
    // Держит — и когда последний шаг прервали, и когда шагов нет: карточку стенда изменили посреди проверки (`kit_choice`).
    for (const extra of [{}, stopped, { ...stopped, phases: [] }]) for (const one of ["weekly", "monthly", "reference"] as const) expect(kind(check("a", one, { holds, ...extra }))).toBe("check");
    // Поверх неё открыли съёмку или еженедельную: держит всё та же.
    expect(kind(check("m", "monthly", { holds, ...stopped }), check("c", "reference"))).toBe("check");
    expect(kind(check("m", "monthly", { holds, ...stopped }), check("w", "weekly", { status: "passed", finished_at: "x" }))).toBe("check");
    // Сервер не сказал — снятое в прерванной проверке окно само не считает: замеру он и не откажет.
    expect(kind(check("m", "monthly", { ...stopped, phases: [phase("passed"), phase("pending")] }))).toBe("measure");
    value.calibration.valid = false;
    expect(kind(check("m", "monthly"))).toBe("step");
  });

  it.each([["weekly", 1], ["monthly", 21], ["reference", 3]] as const)("a %s check nobody has pressed in leaves the main key to the chosen item; with one step done it does not", (kind, steps) => {
    const value = state(), go = { kind: "check", label: "Продолжить проверку ВАЦ" }, waits = Array.from({ length: steps }, () => ({ status: "pending" })), left = { text: "Снимите ВО.004 с кабелей", press: "p1" };
    /** Главная клавиша с выбранным изделием и без него. */
    const keys = (extra: object) => {
      value.session!.checks = [{ id: "c", version: 1, kind, status: "pending", phases: waits, result_text: null, refusal: null, holds: null, on_cables: null, started_at: "", finished_at: null, ...extra } as never];
      return [benchMainAction(value, target, plan), benchMainAction(value, null, null)];
    };
    expect(keys({})).toEqual([{ kind: "measure", label: "Измерить" }, go]);   // открыта по ошибке; ничего не выбрано — на стенде больше делать нечего
    // Один шаг сделан. У еженедельной он единственный: она кончилась, и сначала снимают переход; к остальным возвращаются.
    const one = kind === "weekly" ? { status: "passed", phases: [{ status: "passed" }], finished_at: "x" } : { phases: [{ status: "passed" }, ...waits.slice(1)], holds: "Идёт проверка ВАЦ: сначала закончите её" };
    expect(keys({ ...one, on_cables: left })).toEqual(Array(2).fill(kind === "weekly" ? { kind: "removed", label: "Снято — к изделиям" } : go));
    // «Измерить» нажали, а развёртка не удалась: мера на кабелях та же.
    expect(keys({ status: "refused", refusal: { code: "refused", message: "" }, holds: "Идёт проверка ВАЦ: сначала закончите её", on_cables: left })).toEqual([go, go]);
  });

  it("what a check has left on the cables comes off before any item, whatever became of the check; the word of the server alone decides", () => {
    const value = state(), LEFT = { text: "Снимите ВО.004 с кабелей", press: "p1" };
    const check = (id: string, kind: "monthly" | "reference" | "weekly", extra: object = {}) => ({ id, version: 1, kind, status: "pending" as const, phases: [], result_text: null, refusal: null, started_at: "", finished_at: null, ...extra });
    const at = (...checks: ReturnType<typeof check>[]) => { value.session!.checks = checks; return [benchMainAction(value, target, plan).kind, benchMainAction(value, null, null).kind]; };
    const over = { status: "passed", finished_at: "x", on_cables: LEFT }, given = { status: "refused", refusal: { code: "stopped", message: "" }, on_cables: LEFT };
    at(check("w", "weekly", over));
    expect(benchMainAction(value, target, plan)).toEqual({ kind: "removed", label: "Снято — к изделиям" });
    for (const kind of ["weekly", "monthly", "reference"] as const) expect(at(check("a", kind, over))).toEqual(["removed", "removed"]);
    // Начали заново или другую поверх, «Измерить» в ней ещё не нажимали: открыть её могли случайно, и выбранное изделие важнее — но сначала снять.
    for (const kind of ["weekly", "monthly", "reference"] as const) expect(at(check("a", kind, given), check("b", kind, { holds: null }))).toEqual(["removed", "check"]);
    expect(at(check("a", "monthly", given), check("b", "monthly"))).toEqual(["check", "check"]);   // прежний сервер о нажатом не говорит
    expect(at(check("a", "monthly", { holds: "Идёт ежемесячная проверка ВАЦ: сначала закончите её", on_cables: LEFT }))).toEqual(["check", "check"]);
    // Сказали «снято», откалибровали заново или сервер об этом не говорит — изделия.
    expect(at(check("w", "weekly", { ...over, on_cables: null }))).toEqual(["measure", "measure"]);
    // Не пройдена: изделий не измерит никто, дальше снова проверка. Калибровки нет: сначала она — АКМ встанет на место меры.
    value.due = [{ kind: "weekly", due_at: null, last_at: "x", status: "failed" }];
    expect(at(check("w", "weekly", { ...over, status: "failed" }))).toEqual(["check", "check"]);
    expect(benchMainAction(value, target, plan)).toEqual({ kind: "check", label: "Проверить ВАЦ", failed: true });
    value.due = []; value.calibration.valid = false;
    expect(at(check("w", "weekly", over))).toEqual(["step", "step"]);
  });

  it("says where a check is now", () => {
    const at = (kind: "monthly" | "reference" | "weekly", made: number, all: number) => checkStep({ kind, phases: Array.from({ length: all }, (_, no) => ({ status: no < made ? "passed" : "pending" })) } as never);
    expect([at("monthly", 0, 21), at("monthly", 4, 21), at("reference", 1, 3), at("weekly", 0, 1), at("monthly", 0, 0), at("reference", 3, 3)])
      .toEqual(["шаг 1\u00a0из\u00a021", "шаг 5\u00a0из\u00a021", "подключение 2\u00a0из\u00a03", "подключение 1\u00a0из\u00a01", "", ""]);
  });

  it("leads to a check that waits for a piece — nothing is running; while it sweeps, waits; without a calibration, calibrates", () => {
    const value = state();
    const waiting = { id: "c1", version: 1, kind: "monthly" as const, status: "pending" as const, phases: [], result_text: null, refusal: null, started_at: "", finished_at: null };
    value.session!.checks = [waiting];
    expect(benchMainAction(value, target, plan)).toEqual({ kind: "check", label: "Продолжить проверку ВАЦ" });
    value.session!.checks = [{ ...waiting, status: "running" }];
    expect(benchMainAction(value, target, plan).kind).toBe("wait");
    value.session!.checks = [waiting]; value.session!.command = { label: "развёртка", state: "running", since: "" };
    expect(benchMainAction(value, target, plan).kind).toBe("wait");
    value.session!.command = null; value.calibration.valid = false;
    expect(benchMainAction(value, target, plan)).toMatchObject({ kind: "step", label: "Откалибровать заново" });
    value.calibration.valid = true; value.session!.checks = [{ ...waiting, status: "failed", finished_at: "x" }];
    expect(benchMainAction(value, target, plan).kind).toBe("measure");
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
  const failure = { text: "", detail: null, name: "потерянное" };
  const si = { kind: "instrument" as const, instrument_id: "a", number: "", name: "", serial_number: null, pair_with: "b" };
  const own = { kind: "adhoc" as const, connector_a: "A", connector_b: "B", cable: "C", length_mm: 100, factory_number: "FRX.1" };
  const piece = { standard_id: "open", fixture_id: undefined, fixtures: [{ instrument_id: "fa", reversed: false }] };
  const chosen = (target: Parameters<typeof retriesChosen>[1]["target"] = null, capture: Parameters<typeof retriesChosen>[1]["capture"] = null) => ({ target, capture });
  expect(retriesChosen({ ...failure, target: si }, chosen({ ...si }))).toBe(true);
  expect(retriesChosen({ ...failure, target: si }, chosen({ ...si, left: [{ instrument_id: "f", reversed: false }] }))).toBe(false);
  for (const other of [null, { ...si, pair_with: null }, { ...si, pair_with: "c" }, { ...si, instrument_id: "b", pair_with: "a" }, own]) {
    expect(retriesChosen({ ...failure, target: si }, chosen(other))).toBe(false);
  }
  expect(retriesChosen({ ...failure, target: own }, chosen({ ...own }))).toBe(true);
  expect(retriesChosen({ ...failure, target: own }, chosen({ ...own, factory_number: null }))).toBe(false);
  // Ответ сервера пишет пустые поля как null, экран — не пишет вовсе.
  expect(retriesChosen({ ...failure, capture: { ...piece, fixture_id: null as unknown as undefined } }, chosen(null, piece))).toBe(true);
  expect(retriesChosen({ ...failure, capture: piece }, { target: null, capture: { ...piece, fixtures: [{ instrument_id: "fa" }] } })).toBe(true);   // сторону не называли — её знает стенд
  for (const other of [null, { ...piece, standard_id: "short" }, { ...piece, fixtures: [{ instrument_id: "fa", reversed: true }] }, { fixture_id: "fa" }]) {
    expect(retriesChosen({ ...failure, capture: piece }, chosen(null, other))).toBe(false);
  }
  expect(retrySaid({ ...failure, capture: piece }, chosen(null, piece))).toEqual({ capture: piece });
  // Потеряна проверка, а выбрано изделие — это уже не она; у калибровки и у старого ответа сверять нечего.
  expect([retriesChosen({ ...failure, check_id: "k" }, chosen(si)), retrySaid({ ...failure, check_id: "k" }, chosen(si))]).toEqual([false, { target: si }]);
  expect([retriesChosen({ ...failure, check_id: "k" }, chosen()), retrySaid({ ...failure, check_id: "k" }, chosen())]).toEqual([true, { check_id: "k" }]);
  const curve = { ...failure, check_id: "k", mode: "reference" as const };   // съёмку кривой окно называет: без этого сервер откажет
  expect([retriesChosen(curve, chosen()), retrySaid(curve, chosen()), retrySaid(curve, chosen(si))]).toEqual([true, { check_id: "k", mode: "reference" }, { target: si }]);
  expect(retrySaid({ ...failure, check_id: "k", mode: null }, chosen())).toEqual({ check_id: "k" });
  expect([retriesChosen({ text: "", detail: null }, chosen()), retrySaid({ text: "", detail: null }, chosen(si))]).toEqual([true, {}]);
});

it("«Повторить» measures the lost object through its own adapters: the plan or the choice on the screen must show them", () => {
  const failure = { text: "", detail: null, name: "потерянное" };
  const si = { kind: "instrument" as const, instrument_id: "a", number: "", name: "", serial_number: null, pair_with: "b", left: [{ instrument_id: "x", reversed: false }], right: null };
  const own = { kind: "adhoc" as const, connector_a: "A", connector_b: "B", cable: "C", length_mm: 100, factory_number: "FRX.1", chain1: ["x"], chain2: [] };
  const piece = { standard_id: "open", fixtures: [{ instrument_id: "fa", reversed: false }] };
  const chosen = (extra: Partial<BenchChosen> = {}): BenchChosen => ({ target: null, chainToken: null, capture: null, checkId: null, ...extra });
  const lost = { ...failure, target: si, chain_token: "abc.short" };
  expect(retriesChosen(lost, chosen({ target: { ...si, right: undefined } }))).toBe(true);   // нет поля и null — «напрямую»
  for (const other of [null, { ...si, pair_with: null }, { ...si, pair_with: "c" }, { ...si, instrument_id: "b", pair_with: "a" }, own]) {
    expect(retriesChosen(lost, chosen({ target: other }))).toBe(false);
  }
  // Переходы: другой, развёрнутый, на другом порту, ни одного (голый скан номера).
  for (const links of [{ left: [{ instrument_id: "y", reversed: false }] }, { left: [{ instrument_id: "x", reversed: true }] },
    { left: null, right: [{ instrument_id: "x", reversed: false }] }, { left: undefined, right: undefined }]) {
    expect([retriesChosen(lost, chosen({ target: { ...si, ...links } })), otherLinks(lost, chosen({ target: { ...si, ...links } }))]).toEqual([false, true]);
  }
  // План на экране называет свои переходы сам: автоподбор взял другой — и без единого нажатия.
  expect(retriesChosen(lost, chosen({ target: si, chainToken: "abc.другие слова" }))).toBe(true);
  expect(retriesChosen(lost, chosen({ target: si, chainToken: "def.short" }))).toBe(false);
  expect(retriesChosen({ ...failure, target: own }, chosen({ target: { ...own } }))).toBe(true);
  expect(retriesChosen({ ...failure, target: own }, chosen({ target: { ...own, factory_number: null } }))).toBe(false);
  for (const links of [{ chain1: ["y"] }, { chain1: null, chain2: null }, { chain2: ["x"] }]) {
    expect(retriesChosen({ ...failure, target: own }, chosen({ target: { ...own, ...links } }))).toBe(false);
  }
  // Ответ сервера пишет пустые поля как null, экран — не пишет вовсе.
  const answered = { ...failure, capture: { ...piece, fixture_id: null as unknown as undefined } };
  expect(retriesChosen(answered, chosen({ capture: piece }))).toBe(true);
  for (const other of [null, { ...piece, standard_id: "short" }, { ...piece, fixtures: [{ instrument_id: "fa", reversed: true }] }, { fixture_id: "fa" }]) {
    expect(retriesChosen(answered, chosen({ capture: other }))).toBe(false);
  }
  // Проверка — та, в которой экран сейчас, а не та, что назвал ответ: выбрано изделие — это уже не она.
  expect(retriesChosen({ ...failure, check_id: "k" }, chosen({ checkId: "k" }))).toBe(true);
  for (const extra of [{ checkId: "другая" }, { target: si }, { capture: piece }]) expect(retriesChosen({ ...failure, check_id: "k" }, chosen(extra))).toBe(false);
  // Серверу уходит выбранное, что бы ни было потеряно; у шага без объекта и у старого ответа сверять нечего.
  expect(retrySaid(lost, chosen({ target: si, chainToken: "abc.short" }))).toEqual({ target: si, chain_token: "abc.short" });
  expect(retrySaid({ ...failure, check_id: "k" }, chosen({ target: si, checkId: "k" }))).toEqual({ target: si });   // одно из трёх
  expect(retrySaid({ ...failure, check_id: "k" }, chosen({ checkId: "k" }))).toEqual({ check_id: "k" });
  expect(retrySaid(answered, chosen({ capture: piece }))).toEqual({ capture: piece });
  for (const none of [{ text: "", detail: null }, { text: "", detail: null, name: null }]) {
    expect([retriesChosen(none, chosen({ target: si })), retrySaid(none, chosen({ target: si }))]).toEqual([true, {}]);
  }
});

it("the check the screen is in: the one that holds the stand, else the last one that has not finished, a lost sweep of its phase included", () => {
  const check = (id: string, status: "refused" | "pending" | "passed", finished_at: string | null, holds: string | null = null) =>
    ({ id, version: 1, kind: "weekly" as const, status, phases: [], result_text: null, refusal: null, holds, started_at: "", finished_at });
  const at = (...checks: ReturnType<typeof check>[]) => openCheck({ checks } as unknown as Parameters<typeof openCheck>[0])?.id ?? null;
  expect([at(), at(check("a", "passed", "x")), at(check("a", "passed", "x"), check("b", "refused", null)), at(check("b", "pending", null))]).toEqual([null, null, "b", "b"]);
  expect(at(check("m", "refused", null, "Идёт…"), check("c", "pending", null))).toBe("m");   // потерян её шаг: «Повторить» — о ней, а не об открытой позже
  expect(openCheck(null)).toBeNull();
});

it("a side the server answers as `null` is left out of the request, never sent as null", () => {
  expect(saidLinks([{ instrument_id: "a", reversed: null }, { instrument_id: "b", reversed: false }, { instrument_id: "c", reversed: true }])).toEqual([{ instrument_id: "a" }, { instrument_id: "b", reversed: false }, { instrument_id: "c", reversed: true }]);
  expect([saidLinks([]), saidLinks(null), saidLinks(undefined)]).toEqual([null, null, null]);
  const si = { kind: "instrument", instrument_id: "i", number: "", name: "", serial_number: null } as unknown as VnaBenchTarget;
  expect(withLinks(si, { ...si, left: [{ instrument_id: "a", reversed: null }] } as VnaBenchTarget)).toEqual({ ...si, left: [{ instrument_id: "a" }], right: null });
});
