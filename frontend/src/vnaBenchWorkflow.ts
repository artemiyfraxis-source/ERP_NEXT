import { CALIBRATION_REFUSALS, refusalText, type KitBand, type KitCaptureInput, type KitPiece, type KitView, type VnaBenchFailureView, type VnaRetrySaid, type VnaBenchItem, type VnaBenchPlan, type VnaBenchSession, type VnaBenchState, type VnaBenchStepKey, type VnaBenchTarget } from "./vnaBenchApi";

/** Шаги калибровки, которые прислал сервер: с 26.11.2026 — одна «Калибровка АКМ» (доверительный тест и нагрузку
 *  владелец отменил); старый сеанс — свои четыре шага. */
export const benchSteps = (session: VnaBenchSession): VnaBenchStepKey[] =>
  session.steps.length ? session.steps.map((step) => step.key) : ["calibration"];
export const calibrationDone = (session: VnaBenchSession): boolean =>
  benchSteps(session).every((key) => session.steps.find((step) => step.key === key)?.status === "passed");
export type BenchAction = {
  kind: "open" | "step" | "measure" | "connection" | "record" | "wait" | "kit-capture" | "kit-band" | "kit-save" | "kit-activate";
  label: string;
  reason?: string;
  step?: "calibration";
  /** «Характеристика мер»: что снять (мера или оснастка), какую меру сохранить, на какой проход перейти. */
  capture?: KitCaptureInput;
  pieceId?: string;
  band?: KitBand;
};

export const benchTargetKey = (target: VnaBenchTarget) => target.kind === "instrument" ? `si:${target.instrument_id}${target.pair_with ? `+${target.pair_with}` : ""}`
  : target.kind === "adhoc" ? `adhoc:${target.connector_a}|${target.connector_b}|${target.cable}|${target.length_mm}`
    : `kb:${target.task_id}:${target.position}`;

/** Что выбрано на экране: объект замера или мера «Характеристики мер» с её оснасткой. */
export interface BenchChosen { target: VnaBenchTarget | null; capture: KitCaptureInput | null;
  /** Убрать изделие со схемы: проверку повторяют без него. */
  clear?: () => void }

const numberOf = (target: VnaBenchTarget) => target.kind === "adhoc" ? target.factory_number || "" : "";
const captureKey = (capture: KitCaptureInput) => capture.fixture_id ? `fixture:${capture.fixture_id}`
  : `piece:${capture.standard_id}:${(capture.fixtures ?? []).map((one) => `${one.instrument_id}${one.reversed ? ":r" : ""}`).join("+")}`;

/** Переходы, через которые меряют: у СИ — по сторонам, у своей сборки — цепочки портов, если сервер их назвал. «Нет» и «не сказано» — одно. */
const chainKey = (target: VnaBenchTarget, lost: VnaBenchTarget): string => {
  if (target.kind === "instrument") return JSON.stringify([target.left, target.right].map((side) => (Array.isArray(side) ? side : side ? [side] : []).map((one) => [one.instrument_id, Boolean(one.reversed)])));
  if (target.kind === "adhoc" && lost.kind === "adhoc" && (lost.chain1 !== undefined || lost.chain2 !== undefined)) return JSON.stringify([target.chain1 ?? [], target.chain2 ?? []]);
  return "";   // КБ: переходы сервер сверяет по отметке плана
};
/** То же изделие (пара, заводской номер), что потеряно; переходы при этом могут быть другие. */
export const sameObject = (failure: VnaBenchFailureView | null | undefined, target: VnaBenchTarget | null): boolean =>
  Boolean(failure?.target && target) && benchTargetKey(target!) === benchTargetKey(failure!.target!) && numberOf(target!) === numberOf(failure!.target!);

/** «Повторить» снимет потерянное, а на кабелях — выбранное на экране: одно ли это (22.12.2026). Проверку выбирают не здесь: её
 *  называет кнопка. Старый ответ потерянного не называет — сравнить не с чем. */
export function retriesChosen(failure: VnaBenchFailureView, chosen: BenchChosen): boolean {
  if (failure.target) return sameObject(failure, chosen.target) && chainKey(chosen.target!, failure.target) === chainKey(failure.target, failure.target);
  if (failure.capture) return Boolean(chosen.capture) && captureKey(chosen.capture!) === captureKey(failure.capture);
  return !failure.check_id || !chosen.target;
}

/** Что сказать серверу вместе с «Повторить»: решает он. */
export const retrySaid = (failure: VnaBenchFailureView, chosen: BenchChosen): VnaRetrySaid => failure.target ? { target: withChain(chosen.target) }
  : failure.capture ? { capture: chosen.capture } : failure.check_id ? chosen.target ? { target: withChain(chosen.target) } : { check_id: failure.check_id } : {};
/** Стороны СИ названы всегда: без них серверу не с чем сверить переходы потерянного замера. */
const withChain = (target: VnaBenchTarget | null): VnaBenchTarget | null => target?.kind === "instrument" ? { ...target, left: target.left ?? null, right: target.right ?? null } : target;

export const benchItem = (session: VnaBenchSession | null, target: VnaBenchTarget | null): VnaBenchItem | null =>
  session && target ? [...session.items].reverse().find((item) => benchTargetKey(item.target) === benchTargetKey(target)) ?? null : null;

export function benchStepAction(session: VnaBenchSession, calibrationValid: boolean): BenchAction | null {
  const current = benchSteps(session).map((key) => session.steps.find((step) => step.key === key) ?? { key, status: "pending", refusal: null })
    .find((step) => step.status !== "passed");
  if (current?.status === "running") return { kind: "wait", label: "Дождитесь калибровки", reason: "Калибровка АКМ выполняется" };
  // Старый сеанс, ждущий нагрузку или доверительный тест: эти шаги отменены — сразу новая калибровка.
  if (current?.status === "failed" || (current?.status === "refused" && CALIBRATION_REFUSALS.has(current.refusal?.code ?? ""))
    || (current && current.key !== "calibration") || (!current && !calibrationValid)) {
    return { kind: "step", label: "Откалибровать заново", step: "calibration" };
  }
  if (!current) return null;
  if (current.status === "refused") return { kind: "step", step: "calibration", label: "Повторить" };
  return { kind: "step", step: "calibration", label: "Откалибровать АКМ" };
}

/** Only UI navigation is derived here; the server remains the authority for commands and verdicts. */
export function benchMainAction(state: VnaBenchState, target: VnaBenchTarget | null, plan: VnaBenchPlan | null): BenchAction {
  const session = state.session?.status === "open" ? state.session : null;
  const running = session && (session.command || session.steps.some((step) => step.status === "running")
    || session.items.some((item) => item.connections.some((connection) => connection.status === "running"))
    || session.checks.some((check) => check.status === "pending" || check.status === "running"));
  if (running) return { kind: "wait", label: "Выполняется…", reason: "Дождитесь завершения текущего действия" };
  if (!session) return { kind: "open", label: target?.kind === "assembly" ? "Открыть сеанс для КБ" : "Открыть сеанс" };
  // Калибровка сеанса не годится объекту (полоса, шаг прил. А.2): новый сеанс на нужной сетке и снова АКМ (владелец 02.12.2026).
  if (plan?.refusal?.code === "other_calibration") return { kind: "open", label: plan.grid_step_mhz ? "Откалибровать на частой сетке" : "Откалибровать под этот объект",
    reason: "" };
  const preparation = benchStepAction(session, state.calibration.valid);
  if (preparation) return preparation;
  if (!target) return { kind: "measure", label: "Измерить", reason: "Выберите выше, что меряем: из ОТК, свою сборку или СИ" };
  const item = benchItem(session, target);
  // Окончательный замер СИ записывается в карточку сам (владелец 04.12.2026); кнопка — только если запись не удалась
  // (или замер старого сеанса остался незаписанным).
  if (item?.verdict?.final && item.target.kind === "instrument" && !item.recorded_at) return { kind: "record", label: "Записать в карточку" };
  if (!plan) return { kind: "measure", label: "Измерить", reason: "Составляю план замера…" };
  if (plan.refusal) return { kind: "measure", label: "Измерить", reason: refusalText(plan.refusal) };
  if (item?.verdict?.final) {
    return { kind: "measure", label: "Измерить заново" };
  }
  const next = item?.connections.find((connection) => connection.status === "pending");
  // Новые замеры решает одно подключение (владелец 04.12.2026); «Перемерить» / «N из 3» — старые серии «на границе».
  if (next && !item?.refusal) return { kind: "connection", label: item?.target.kind !== "instrument"
    ? (next.no === 1 ? "Измерить" : "Перемерить") : `Измерить: ${next.no} из ${item?.connections_total}` };
  if (item && !item.refusal) return { kind: "wait", label: "Ожидается результат…", reason: "Дождитесь результата прибора" };
  return { kind: "measure", label: "Измерить" };
}

/** Оснастка розетка–розетка на порт 1 и порт 2 (её номер СИ), выбранная оператором; null — не выбрана. */
export type KitFixtures = [string | null, string | null];
/** «Оснастка развёрнута» на порту 1 и 2: к кабелю обращена не та сторона, что при её съёмке. */
export type KitReversed = [boolean, boolean];
const NOT_REVERSED: KitReversed = [false, false];

const fixtureNumber = (view: KitView, instrumentId: string) =>
  view.fixture_choices.find((choice) => choice.instrument_id === instrumentId)?.number ?? "оснастку";

/** Что нужно, чтобы снять меру сейчас: выбранная оснастка, снятая на текущей калибровке этого прохода. */
export function kitPieceCapture(view: KitView, piece: KitPiece, fixtures: KitFixtures, reversed: KitReversed = NOT_REVERSED): BenchAction {
  if (!piece.in_band) {
    return { kind: "kit-capture", label: `Снять ${piece.label}`, reason: `${piece.name} снимают только в проходе «до 3 ГГц»` };
  }
  const slots = fixtures.slice(0, piece.fixtures_needed);
  const missing = slots.findIndex((value) => !value);
  if (missing >= 0) {
    return { kind: "kit-capture", label: `Снять ${piece.label}`, reason: `Выберите оснастку розетка–розетка для порта ${missing + 1}` };
  }
  if (piece.fixtures_needed === 2 && slots[0] === slots[1]) {
    return { kind: "kit-capture", label: `Снять ${piece.label}`, reason: "На порты 1 и 2 нужны разные оснастки" };
  }
  for (const instrumentId of slots as string[]) {
    const fixture = view.fixtures.find((item) => item.instrument_id === instrumentId);
    if (!fixture?.bands[view.band]?.current) {
      return { kind: "kit-capture", label: `Снять оснастку ${fixtureNumber(view, instrumentId)}`, capture: { fixture_id: instrumentId } };
    }
  }
  return {
    kind: "kit-capture", label: `Снять ${piece.label}`, pieceId: piece.id,
    capture: { standard_id: piece.id, fixtures: (slots as string[]).map((instrumentId, slot) => ({ instrument_id: instrumentId, reversed: reversed[slot] })) },
  };
}

/** Одно главное действие «Характеристики мер»: калибровка → меры прохода по порядку → второй проход → сохранить →
 *  активировать. Выбранная оператором мера (selected) идёт вне очереди. Решает сервер; здесь только навигация. */
export function kitMainAction(state: VnaBenchState, selected: string | null, fixtures: KitFixtures, reversed: KitReversed = NOT_REVERSED): BenchAction {
  const session = state.session?.status === "open" ? state.session : null;
  const view = session?.characterization;
  if (!session || !view) return { kind: "open", label: "Открыть сеанс «Характеристика мер»" };
  if (session.command || session.steps.some((step) => step.status === "running")) {
    return { kind: "wait", label: "Выполняется…", reason: "Дождитесь завершения текущего действия" };
  }
  if (view.missing.length) {
    return { kind: "wait", label: "Внесите меры набора", reason: `Не внесено мер набора: ${view.missing.length} — укажите их маркировку ниже` };
  }
  const preparation = benchStepAction(session, state.calibration.valid);
  const chosen = view.pieces.find((piece) => piece.id === selected);
  if (chosen) return preparation ?? kitPieceCapture(view, chosen, fixtures, reversed);
  const next = view.pieces.find((piece) => piece.in_band && !piece.captures[view.band]);
  if (next) return preparation ?? kitPieceCapture(view, next, fixtures, reversed);
  const other: KitBand = view.band === "low" ? "high" : "low";
  if (view.pieces.some((piece) => piece.bands.includes(other) && !piece.captures[other])) {
    const name = view.bands.find((band) => band.key === other)?.label ?? other;
    return { kind: "kit-band", label: `Перейти к проходу «${name}»`, band: other };
  }
  const unsaved = view.pieces.find((piece) => piece.can_save);
  if (unsaved) return { kind: "kit-save", label: `Сохранить ${unsaved.label}`, pieceId: unsaved.id };
  if (view.can_activate && view.activation) return { kind: "kit-activate", label: "Активировать набор" };
  if (view.pieces.length && view.pieces.every((piece) => piece.active)) {
    return { kind: "wait", label: "Набор действует", reason: `Поколение ${view.kit.generation}: все восемь мер опубликованы` };
  }
  const failed = view.pieces.find((piece) => piece.latest_revision && !piece.latest_revision.valid);
  if (failed) return { kind: "wait", label: "Переснимите меру", reason: `${failed.label}: проверка не пройдена — выберите меру и снимите заново` };
  return preparation ?? { kind: "wait", label: "Выберите меру", reason: "Выберите меру в списке" };
}

/** Выбор оснастки по умолчанию — снятые в этом проходе (на текущей калибровке — первыми); выбор оператора важнее. */
export function kitDefaultFixtures(view: KitView | null | undefined, chosen: KitFixtures): KitFixtures {
  if (!view) return chosen;
  const captured = [...view.fixtures].sort((a, b) => Number(Boolean(b.bands[view.band]?.current)) - Number(Boolean(a.bands[view.band]?.current)))
    .filter((item) => item.bands[view.band]).map((item) => item.instrument_id);
  const first = chosen[0] ?? captured.find((id) => id !== chosen[1]) ?? null;
  const second = chosen[1] ?? captured.find((id) => id !== first) ?? null;
  return [first, second];
}
