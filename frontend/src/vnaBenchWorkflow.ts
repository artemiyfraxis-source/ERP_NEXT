import { withSide, CALIBRATION_REFUSALS, fixtureChain, refusalText, type VnaBenchCheck, type VnaBenchCheckPhase, type VnaBenchDue, type VnaBenchFixture, type KitBand, type KitCaptureInput, type KitPiece, type KitView, type VnaBenchFailureView, type VnaRetrySaid, type VnaBenchItem, type VnaBenchPlan, type VnaBenchSession, type VnaBenchState, type VnaBenchStepKey, type VnaBenchTarget, type VnaOnCables } from "./vnaBenchApi";

/** Шаги калибровки, которые прислал сервер: с 26.11.2026 — одна «Калибровка АКМ» (доверительный тест и нагрузку
 *  владелец отменил); старый сеанс — свои четыре шага. */
export const benchSteps = (session: VnaBenchSession): VnaBenchStepKey[] =>
  session.steps.length ? session.steps.map((step) => step.key) : ["calibration"];
export const calibrationDone = (session: VnaBenchSession): boolean =>
  benchSteps(session).every((key) => session.steps.find((step) => step.key === key)?.status === "passed");
export type BenchAction = {
  kind: "open" | "step" | "measure" | "connection" | "record" | "wait" | "check" | "removed" | "kit-capture" | "kit-band" | "kit-save" | "kit-activate";
  label: string;
  reason?: string;
  /** Проверка нужна новая: последняя не пройдена. */
  failed?: true;
  step?: "calibration";
  /** «Характеристика мер»: что снять (мера или оснастка), какую меру сохранить, на какой проход перейти. */
  capture?: KitCaptureInput;
  pieceId?: string;
  band?: KitBand;
};

export const benchTargetKey = (target: VnaBenchTarget) => target.kind === "instrument" ? `si:${target.instrument_id}${target.pair_with ? `+${target.pair_with}` : ""}`
  : target.kind === "adhoc" ? `adhoc:${target.connector_a}|${target.connector_b}|${target.cable}|${target.length_mm}`
    : `kb:${target.task_id}:${target.position}`;

/** Что выбрано на экране: объект замера или мера «Характеристики мер» с её оснасткой. Не выбрано ничего, а экран в проверке — её
 *  номер (`checkId`); `chainToken` — переходы, которые показывает план объекта; `planning` — план читается, схема ещё не та. */
export interface BenchChosen { target: VnaBenchTarget | null; capture: KitCaptureInput | null; checkId?: string | null; chainToken?: string | null; planning?: boolean;
  /** Убрать изделие со схемы: фазу проверки повторяют без него. */
  clear?: () => void;
  /** «Повторить» отказано: сторона перехода на странице не та, что на стенде, — исправить её и прочитать план заново. */
  turned?: (text: string, after: VnaBenchState) => void }

/** Проверка, которую продолжают: в ней нажимали «Измерить». Какая — говорит сервер. */
export const begunCheck = (session: VnaBenchSession | null): VnaBenchCheck | null => session?.checks.find((check) => check.holds) ?? null;
/** Что снять с кабелей, прежде чем мерить изделия: «Снимите ВО.004 с кабелей». null — ничего: сервер замеру не откажет. Кабелей не видит никто,
 *  кроме оператора, — поэтому говорит сервер, а кончается это его словом или новой калибровкой. */
export const onCables = (session: VnaBenchSession | null): VnaOnCables | null => session?.checks.find((check) => check.on_cables)?.on_cables ?? null;
/** Потерян замер изделия или меры — не шаг проверки и не показ экрана. */
export const lostSweep = (session: VnaBenchSession | null): boolean => session?.state === "recovery_required"
  && Boolean(session.failure?.target || session.failure?.capture);
const TAKEN_OFF = "Снято — к изделиям", stopped = (state: VnaBenchState) => Boolean(state.due?.some((due) => due.status === "failed"));
/** Незаконченная проверка сеанса: на кабелях её мера. */
export const openCheck = (session: VnaBenchSession | null): VnaBenchCheck | null => {
  const last = session?.checks.at(-1);
  return begunCheck(session) ?? (last && !last.finished_at && last.status !== "passed" && last.status !== "failed" ? last : null);
};

const goesOn = (check: VnaBenchCheck) => check.status === "pending" || check.status === "running";
/** Съёмка новой эталонной кривой — не проверка. */
export const isCurveRun = (check: VnaBenchCheck) => check.kind === "reference";
/** Проверка не закончена, и продолжают её: идёт, ждёт подключения или держит стенд, чем бы ни прервался её последний шаг. */
export const isUnderway = (check: VnaBenchCheck): boolean => !check.finished_at && (goesOn(check) || Boolean(check.holds));
/** Где проверка сейчас: «шаг 5 из 21», «подключение 2 из 3» — счёт по строкам не рвётся. "" — шагов нет: меры ещё читают или карточка стенда их
 *  не описывает. */
export function checkStep(check: VnaBenchCheck): string {
  const made = check.phases.filter(isMeasured).length, all = check.phases.length;
  return made < all ? `${check.kind === "monthly" ? "шаг" : "подключение"} ${made + 1}\u00a0из\u00a0${all}` : "";
}
const CHECK_WORDS: Record<string, string> = { weekly: "еженедельная", monthly: "ежемесячная", reference: "эталонная кривая" };
/** Какая проверка и где она сейчас: «эталонная кривая, подключение 2 из 3». */
export const checkWhere = (check: VnaBenchCheck): string => [CHECK_WORDS[check.kind] ?? "плановая", checkStep(check)].filter(Boolean).join(", ");
/** Проверка, с которой работают в окне «Проверки ВАЦ»: та, что держит стенд, — к ней ведёт и главная клавиша; кривая, снятая до конца или
 *  только начатая, подождёт. Иначе та, что идёт или ждёт подключения. Нет и такой — последняя, с которой ещё есть что делать:
 *  ежемесячная, пока не пройдена (неоконченную сервер продолжит с того же шага и после другого ряда или сбоя — состояние у неё тогда
 *  «refused», у непройденной можно повторить меру); еженедельная непройденная, пока журнал не знает пройденной (`weekly` — её срок); новая
 *  кривая, пока ждёт утверждения или не снята до конца, если после неё ничего не проверяли. */
export const workingCheck = (session: VnaBenchSession | null, weekly?: VnaBenchDue): VnaBenchCheck | null => {
  const checks = session?.checks ?? [];
  const left = (check: VnaBenchCheck, last: boolean) => {
    if (check.kind === "monthly") return check.status !== "passed";
    if (check.mode === "compare") return check.status === "failed" && weekly?.status !== "ok";
    if (!isCurveRun(check)) return false;   // изгиб и еженедельная прежнего сервера: сделаны — и всё
    return check.status === "passed" ? check.approved === false : last && check.phases.some(isMeasured);
  };
  return begunCheck(session) ?? checks.find(goesOn) ?? [...checks].reverse().find((check, index, latest) => left(check, index === 0)
    && !latest.slice(0, index).some((one) => one.kind === check.kind)) ?? null;
};

/** Мера ежемесячной проверки в своём месте: три подключения; повтор — отдельным рядом сразу после первого. */
export interface CheckPiece { key: string; again: boolean; piece: string; mark: string; place: string; phases: VnaBenchCheckPhase[] }
export const isMeasured = (phase: VnaBenchCheckPhase) => phase.status === "passed" || phase.status === "failed";
const placeOf = (key: string) => { const port = /_p([12])$/.exec(key)?.[1]; return port ? `порт ${port}` : "между портами"; };
export function checkPieces(phases: VnaBenchCheckPhase[]): CheckPiece[] {
  const pieces: CheckPiece[] = [];
  for (const phase of phases) {
    const last = pieces.at(-1);
    if (last && last.key === phase.key && last.again === Boolean(phase.again)) last.phases.push(phase);
    else pieces.push({ key: phase.key, again: Boolean(phase.again), piece: phase.piece ?? phase.label, mark: phase.mark ?? "", place: placeOf(phase.key), phases: [phase] });
  }
  return pieces;
}
/** Меры вне допуска словами; у повторённой решает повтор. Одна и та же мера на двух портах — одна (14.8.2). Хватает и одного подключения. */
export function piecesOut(pieces: CheckPiece[]): string[] {
  const deciding = [...new Map(pieces.map((piece) => [piece.key, piece])).values()].filter((piece) => piece.phases.some((phase) => phase.status === "failed"));
  const places = new Map<string, CheckPiece[]>();
  for (const piece of deciding) places.set(piece.mark || piece.key, [...places.get(piece.mark || piece.key) ?? [], piece]);
  return [...places.values()].map(([first, ...more]) => [first.piece, first.mark, more.length ? "порты 1 и 2" : first.place].filter(Boolean).join(", "));
}

const numberOf = (target: VnaBenchTarget) => target.kind === "adhoc" ? target.factory_number || "" : "";
/** Сторона в ключе: «развёрнут», «не развёрнут» и «никто не говорил» — три разных ответа. */
export const sideMark = (reversed: boolean | null | undefined) => reversed == null ? ":?" : reversed ? ":r" : "";
/** Та же мера через ту же оснастку; сторону, которую одна из записей не называет, знает стенд — спорить не с чем. */
const sameCapture = (one: KitCaptureInput, other: KitCaptureInput) => {
  const [here, there] = [one, other].map((capture) => capture.fixtures ?? []);
  return one.fixture_id || other.fixture_id ? (one.fixture_id ?? "") === (other.fixture_id ?? "")
    : one.standard_id === other.standard_id && here.length === there.length && here.every((fixture, at) => fixture.instrument_id === there[at].instrument_id
      && (fixture.reversed == null || there[at].reversed == null || fixture.reversed === there[at].reversed));
};
/** То же изделие: у пары — оба перехода, у своей сборки — и номер. Переходы стенда не в счёт. */
export const sameObject = (one: VnaBenchTarget, other: VnaBenchTarget) => benchTargetKey(one) === benchTargetKey(other) && numberOf(one) === numberOf(other);

/** Переходы названы: у СИ — по сторонам (null — «напрямую»), у своей сборки — цепочкой от руки. Скан и список замеров их не знают. */
export const linksNamed = (target: VnaBenchTarget) => target.kind === "instrument" ? target.left !== undefined || target.right !== undefined
  : target.kind === "adhoc" && (target.chain1 != null || target.chain2 != null);
/** Переходы стороны для запроса: пусто — null («напрямую»), не названную сторону не отправляем (сервер ответит `reversed: null`). */
export const saidLinks = (value: VnaBenchFixture | VnaBenchFixture[] | null | undefined): VnaBenchFixture[] | null => {
  const chain = fixtureChain(value).map((one) => withSide({ instrument_id: one.instrument_id }, one.reversed));
  return chain.length ? chain : null;
};
/** То же изделие с переходами `from` — потерянного шага или тех, что человек поставил на схеме. */
export function withLinks(target: VnaBenchTarget, from: VnaBenchTarget): VnaBenchTarget {
  if (target.kind === "instrument" && from.kind === "instrument") return { ...target, left: saidLinks(from.left), right: saidLinks(from.right) };
  if (target.kind !== "adhoc" || from.kind !== "adhoc") return target;
  const next = { ...target, chain1: from.chain1 ?? null, chain2: from.chain2 ?? null };
  delete next.chain_confirmed;   // подтверждали другую цепочку
  return next;
}

export const linksKey = (target: VnaBenchTarget) => {
  const side = (value: VnaBenchFixture | VnaBenchFixture[] | null | undefined) => fixtureChain(value).map((one) => `${one.instrument_id}${sideMark(one.reversed)}`).join("+");
  return target.kind === "instrument" ? `${side(target.left)}|${side(target.right)}`
    : target.kind === "adhoc" ? JSON.stringify([target.chain1 ?? null, target.chain2 ?? null]) : "";
};
/** Развёртку повтора поправят файлами переходов потерянного шага: на экране (и на портах) должны стоять они. План на экране называет
 *  свои переходы сам; пока его нет — по тому, что выбрал человек. */
const sameLinks = (failure: VnaBenchFailureView, chosen: BenchChosen) => {
  const [now, then] = [chosen.chainToken, failure.chain_token].map((token) => token?.split(".")[0]);
  return now && then ? now === then : linksKey(chosen.target!) === linksKey(failure.target!);
};

/** «Повторить» снимет потерянное, а на кабелях — выбранное на экране: одно ли это (22.12.2026) — и изделие, и переходы. Проверка
 *  потеряна — экран должен быть в ней: выбрано изделие, мера или другая проверка — это уже не она. Старый ответ потерянного не
 *  называет — сравнить не с чем. */
export function retriesChosen(failure: VnaBenchFailureView, chosen: BenchChosen): boolean {
  if (failure.target) return Boolean(chosen.target) && sameObject(chosen.target!, failure.target) && sameLinks(failure, chosen);
  if (failure.capture) return Boolean(chosen.capture) && sameCapture(chosen.capture!, failure.capture);
  if (failure.check_id) return !chosen.target && !chosen.capture && (chosen.checkId ?? failure.check_id) === failure.check_id;
  return true;
}
/** Изделие то же, а переходы другие: полоса говорит о них, а не о другом изделии. */
export const otherLinks = (failure: VnaBenchFailureView, chosen: BenchChosen) => Boolean(failure.target && chosen.target)
  && sameObject(chosen.target!, failure.target!) && !sameLinks(failure, chosen);

/** Что сказать серверу вместе с «Повторить» — что выбрано на экране, а не что потеряно: сверяет и решает он. */
export const retrySaid = (failure: VnaBenchFailureView, chosen: BenchChosen): VnaRetrySaid => !failure.name ? {}
  : chosen.target ? { target: chosen.target, ...(chosen.chainToken ? { chain_token: chosen.chainToken } : {}) }
    : chosen.capture ? { capture: chosen.capture } : failure.check_id ? { check_id: chosen.checkId ?? failure.check_id, ...(failure.mode && { mode: failure.mode }) } : {};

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
    || session.checks.some((check) => check.status === "running"));
  if (running) return { kind: "wait", label: "Выполняется…", reason: "Дождитесь завершения текущего действия" };
  // Проверка держит стенд или ждёт подключения, а её окно закрыто: ничего не выполняется — следующий шаг там. Без калибровки её не
  // продолжить. Открыть любую могли и случайно: пока «Измерить» в ней не нажимали, выбранное изделие меряют. Прежний сервер о нажатом не
  // говорит (поля `holds` нет) — тогда еженедельная и ежемесячная идут первыми, как шли.
  const begun = begunCheck(session), waits = begun ?? session?.checks.find((check) => check.status === "pending");
  if (waits && state.calibration.valid && (begun || !target || waits.holds === undefined && !isCurveRun(waits))) return { kind: "check", label: "Продолжить проверку ВАЦ" };
  // Проверке делать больше нечего, а её мера, может быть, ещё на кабелях: сначала снять. Не пройдена — изделий не измерит никто, дальше
  // снова проверка.
  if (onCables(session) && state.calibration.valid) return stopped(state) ? { kind: "check", label: "Проверить ВАЦ", failed: true } : { kind: "removed", label: TAKEN_OFF };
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
/** Галочка «сторона 2 к кабелю» по местам; null — её не показывали, и сторону мы не называем. */
export type KitReversed = [boolean | null, boolean | null];
const NOT_REVERSED: KitReversed = [null, null];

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
    capture: { standard_id: piece.id, fixtures: (slots as string[]).map((instrumentId, slot) => withSide({ instrument_id: instrumentId }, reversed[slot])) },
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
