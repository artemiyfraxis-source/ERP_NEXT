import { useEffect, useRef, useState } from "react";
import { ApiError, failureText } from "./api";
import { formatMoment, formatNumber } from "./format";
import { connectionPrompt } from "./VnaBench";
import { CalibrationProgress, VerdictBoard } from "./VnaWizard";
import { qualityApi, type QcVnaSessionInfo } from "./qualityApi";
import { REFUSAL_FALLBACK, chainChanged, refusalText, seenCables, standRefused, vnaBenchApi, type VnaBenchPlan, type VnaBenchSession, type VnaBenchState, type VnaBenchTarget } from "./vnaBenchApi";
import { useConfirm } from "./useConfirm";
import { RemeasureReasonForm, isRemeasureRefusal } from "./RemeasureReason";
import { benchItem, benchMainAction, benchTargetKey, onCables } from "./vnaBenchWorkflow";

const POLL_MS = 2000;
const CHECK_NAMES: Record<string, string> = { weekly: "еженедельная проверка ВАЦ", monthly: "ежемесячная проверка ВАЦ", flex: "проверка шевелением кабелей",
  reference: "съёмка эталонной кривой ВАЦ" };

const vswr = (value: number | null | undefined) => (value == null ? "—" : formatNumber(value, { digits: 2 }));

/** Что пропадёт, если закрыть сеанс: калибровка АКМ, проверка ВАЦ, характеристика мер, незаконченный замер. Пусто —
 *  закрыть можно без вопроса. */
export function sessionLosses(state: VnaBenchState, session: VnaBenchSession, info?: QcVnaSessionInfo | null): string[] {
  const losses: string[] = [];
  const calibrated = session.steps.some((step) => step.key === "calibration" && step.status === "passed");
  if (calibrated || (state.calibration.valid && state.session?.id === session.id)) {
    losses.push(`калибровка АКМ${state.calibration.calibrated_at ? ` от ${formatMoment(state.calibration.calibrated_at)}` : ""}`);
  }
  for (const kind of new Set(session.checks.map((check) => check.kind))) losses.push(CHECK_NAMES[kind] ?? "проверка ВАЦ");
  if (session.characterization || info?.characterization) losses.push("характеристика мер SMA-MF06");
  if (session.items.some((item) => !item.verdict?.final && item.connections.some((connection) => connection.status !== "pending"))) {
    losses.push("незаконченный замер");
  }
  return losses;
}

/** Сеанс можно закрыть без следа: не откалиброван, без замеров и проверок. */
const untouched = (state: VnaBenchState, session: VnaBenchSession) => !session.items.length && !session.checks.length
  && !session.steps.some((step) => step.status === "passed" || step.status === "running") && !session.command && sessionLosses(state, session).length === 0;

/** ВАЦ в карточке задания ОТК (владелец 01.12: «заходишь в карточку — векторник настраивается под это задание, и по
 *  очереди выбираешь, что меряешь»). Прибор один на цех, поэтому сеанс сам не открывается (из офиса его не перехватить):
 *  «Настроить ВАЦ под задание» — сеанс на полосе ЭТК задания; калибровка АКМ; «Замерить: FRX…». Чей сеанс и под какое
 *  задание — говорит сервер. Сеанс, открытый здесь и так и не использованный, закрывается вместе с карточкой; закрыть
 *  откалиброванный, с проверкой или характеристикой мер — только после вопроса, где названо, что пропадёт. Протокол —
 *  `vnaBenchApi`, здесь только компактный вид. */
export function QcVnaPanel({ taskId, target, canEdit, onMeasured }: {
  taskId: string;
  /** Что мерить: выбранное или следующее изделие задания (заводской номер для `resolve`, подпись на кнопке). */
  target: { serialId: string; number: string; label: string } | null;
  canEdit: boolean;
  onMeasured: () => void;
}) {
  const [state, setState] = useState<VnaBenchState | null>(null);
  const [infos, setInfos] = useState<QcVnaSessionInfo[]>([]);
  const [loadError, setLoadError] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [benchTarget, setBenchTarget] = useState<VnaBenchTarget | null>(null);
  const [plan, setPlan] = useState<VnaBenchPlan | null>(null);
  const [tick, setTick] = useState(0);
  const [planTick, setPlanTick] = useState(0);
  // «Измерить заново» (СТО ФРАК-002 п. 12.4.1, 0258): причина контролёра — та же форма, что на пульте ВАЦ.
  const [remeasureAsked, setRemeasureAsked] = useState(false);
  const [remeasureReason, setRemeasureReason] = useState("");
  const benchKey = benchTarget ? benchTargetKey(benchTarget) : "";
  useEffect(() => { setRemeasureAsked(false); setRemeasureReason(""); }, [benchKey]);
  const reported = useRef("");
  const openedHere = useRef("");
  const latest = useRef<VnaBenchState | null>(null);
  latest.current = state;
  const [ask, askWindow] = useConfirm();

  const session = state?.session?.status === "open" ? state.session : null;
  const info = session ? infos.find((entry) => entry.id === session.id) ?? null : null;
  const ours = Boolean(session && info?.mine && info.for_task);
  const foreign = Boolean(session && (session.owned === false || (info && !info.mine)));
  const commandBusy = Boolean(session && (session.command || session.steps.some((step) => step.status === "running")
    || session.items.some((item) => item.connections.some((connection) => connection.status === "running"))));

  useEffect(() => {
    let live = true;
    vnaBenchApi.state().then((next) => { if (live) { setState(next); setLoadError(""); } })
      .catch((reason) => { if (live) setLoadError(failureText(reason, "Не удалось прочитать состояние ВАЦ")); });
    const timer = window.setTimeout(() => setTick((value) => value + 1), commandBusy ? POLL_MS : 10_000);
    return () => { live = false; window.clearTimeout(timer); };
  }, [tick, commandBusy]);
  useEffect(() => {
    if (!session) { setInfos([]); return; }
    let live = true;
    qualityApi.taskVnaSessions(taskId).then((result) => { if (live) setInfos(result.sessions); }).catch(() => { if (live) setInfos([]); });
    return () => { live = false; };
  }, [session?.id, taskId]);
  // Карточка закрылась: сеанс, открытый здесь и не тронутый (без калибровки, замеров, проверок), закрывается.
  useEffect(() => () => {
    const last = latest.current;
    const open = last?.session?.status === "open" ? last.session : null;
    if (last && open && open.id === openedHere.current && open.owned !== false && untouched(last, open)) {
      void vnaBenchApi.close(open.id, open.version).catch(() => undefined);
    }
  }, []);

  const device = state?.device;
  const notReady = !device || !device.agent_online || device.vna_online === false || device.s2vna_ready !== true || Boolean(device.refusal);

  async function act(key: string, operation: () => Promise<VnaBenchState>) {
    if (busy) return;
    setBusy(key);
    setError("");
    try {
      setState(await operation());
    } catch (reason) {
      const detail = reason instanceof ApiError ? reason.detail as { code?: unknown; message?: unknown } | undefined : undefined;
      setError((detail && typeof detail.code === "string"
        ? refusalText({ code: detail.code, message: typeof detail.message === "string" ? detail.message : "" })
        : failureText(reason, "")) || REFUSAL_FALLBACK);
      // Цепочка плана изменилась или на стенде собрано другое: замер не начат, план читается заново — повторяет оператор.
      if (chainChanged(reason) || standRefused(reason)) setPlanTick((value) => value + 1);
      setTick((value) => value + 1);
    } finally {
      setBusy("");
    }
  }

  /** Закрыть открытый сеанс: что пропадёт — названо в вопросе; отказ — ничего не делать. */
  async function confirmClose(open: VnaBenchSession, why: string): Promise<boolean> {
    if (!state) return false;
    const losses = sessionLosses(state, open, info);
    // Пока отвечали, сеанс могли закрыть или открыть другой — тогда ничего не делаем.
    return !losses.length || await ask({ title: why, action: "Закрыть сеанс", danger: true, text: `Будет потеряно: ${losses.join(", ")}.` }) && latest.current?.session?.id === open.id;
  }
  const versionOf = (open: VnaBenchSession) => latest.current?.session?.id === open.id ? latest.current.session.version : open.version;
  const prepare = async () => {
    if (session && session.owned !== false && !await confirmClose(session, "Закрыть открытый сеанс ВАЦ и настроить прибор под это задание?")) return;
    void act("open", async () => {
      if (session && session.owned !== false) await vnaBenchApi.close(session.id, versionOf(session));
      const next = await vnaBenchApi.startSession({ assembly: { task_id: taskId }, ...(session ? {} : seenCables(state)) });
      if (next.session) openedHere.current = next.session.id;
      return next;
    });
  };
  const close = async () => {
    if (!session || !await confirmClose(session, "Закрыть сеанс ВАЦ?")) return;
    void act("close", () => vnaBenchApi.close(session.id, versionOf(session)));
  };

  // Объект замера — изделие по заводскому номеру, как его находит стенд (скан); план — полоса, точки, норма.
  useEffect(() => {
    setBenchTarget(null); setPlan(null);
    if (!target) return;
    let live = true;
    vnaBenchApi.resolve(target.number).then((result) => {
      if (!live) return;
      const found = result.candidates.find((item) => item.kind === "assembly" && item.task_id === taskId) ?? null;
      setBenchTarget(found);
      if (!found) setError(`${target.label}: стенд ВАЦ не нашёл изделие по номеру`);
    }).catch((reason) => { if (live) setError(failureText(reason, "Изделие для ВАЦ не найдено")); });
    return () => { live = false; };
  }, [target?.serialId, taskId]);
  useEffect(() => {
    if (!session || !benchTarget || !ours) return;
    let live = true;
    vnaBenchApi.plan(session.id, benchTarget).then((next) => { if (live) setPlan(next); }).catch((reason) => { if (live) { setPlan(null); setError(failureText(reason, "Не удалось составить план замера")); } });
    return () => { live = false; };
  }, [session?.id, benchTarget, ours, state?.calibration.valid, planTick]);

  const item = ours ? benchItem(session, benchTarget) : null;
  useEffect(() => {
    if (item?.verdict?.final && reported.current !== `${item.id}:${item.version}`) {
      reported.current = `${item.id}:${item.version}`;
      onMeasured();
    }
  }, [item?.id, item?.version, item?.verdict?.final]);

  if (!state) {
    return <section className="qc-vna" aria-label="ВАЦ">
      <h3>ВАЦ</h3>
      {loadError ? <p className="warning-inline" role="status">{loadError}</p> : <p className="empty" role="status">Загрузка ВАЦ…</p>}
    </section>;
  }
  const action = benchMainAction(state, benchTarget, plan);
  const removed = action.kind === "removed", checkWaits = action.kind === "check" || removed;   // её шаги и слово о кабелях — только в окне стенда
  const deviceText = [device?.instrument_number, device?.model, device?.bound_pc ?? device?.pc_name ? `ПК ${device?.bound_pc ?? device?.pc_name}` : ""]
    .filter(Boolean).join(" · ");
  const calibration = state.calibration;
  const run = () => {
    if (!session) return;
    if (action.kind === "open") prepare();
    else if (action.kind === "step") void act("calibration", () => vnaBenchApi.runStep(session.id, session.version, "calibration"));
    else if (action.kind === "measure" && benchTarget && action.label === "Измерить заново") setRemeasureAsked(true);
    else if (action.kind === "measure" && benchTarget) void act("measure", async () => {
      try { return await vnaBenchApi.measure(session.id, session.version, benchTarget, plan); }
      catch (reason) { if (isRemeasureRefusal(reason)) setRemeasureAsked(true); throw reason; }   // изделие уже измерено
    });
    else if (action.kind === "connection" && item) void act("connection", () => vnaBenchApi.nextConnection(session.id, item.id, item.version, plan));
  };
  const remeasure = () => {
    if (!session || !benchTarget || !plan || !remeasureReason.trim()) return;
    const reason = remeasureReason.trim();
    // Отказ оставляет форму и текст; принятый замер закрывает форму.
    void act("measure", async () => {
      const next = await vnaBenchApi.measure(session.id, session.version, benchTarget, plan, reason);
      setRemeasureAsked(false); setRemeasureReason("");
      return next;
    });
  };
  const actionLabel = action.kind === "measure" && target ? `${action.label === "Измерить заново" ? "Измерить заново" : "Измерить"}: ${target.label}`
    : action.label;
  const verdict = item?.verdict ?? null;
  const running = Boolean(item?.connections.some((connection) => connection.status === "running"));
  const decisionNeeded = Boolean(verdict?.decision_needed) && !running;
  const calibrationStep = session?.steps.find((entry) => entry.key === "calibration") ?? null;
  const calibrated = Boolean(ours && calibration.valid && calibrationStep?.status !== "running");
  // Поле вердикта — тот же компонент, что у рабочего места ВАЦ; шагов нет (владелец 02.12.2026), сеансом управляет эта панель.
  const prompt = item ? connectionPrompt(item) : null;
  // С 04.12.2026 решает один замер (≤ норма + U — годно); решения контролёра ждёт только старая серия «на границе».
  const reason = verdict?.code === "not_assessed" ? "Норма КСВН не определена" : "Старая серия «на границе» (до 04.12.2026): перемер тоже на границе";
  const hint = running ? "Не трогайте изделие и кабели до конца развёртки."
    : decisionNeeded ? `${reason} — решите: годен или брак.`
      : prompt ?? (!item && plan && !plan.refusal ? plan.connection_hint : null);
  const decide = async (decision: "accept" | "reject") => {
    if (!session || !item) return;
    const word = decision === "accept" ? "Принять изделие как годное" : "Отметить изделие браком";
    if (!await ask({ title: `${word}?`, action: decision === "accept" ? "Принять" : "Брак", danger: decision === "reject", text: `${reason} — решение запишется в замеры изделия от вашего имени.` })) return;
    void act(`decide-${decision}`, () => vnaBenchApi.decide(session.id, item.id, session.version, decision));
  };

  return <section className="qc-vna" aria-label="ВАЦ">{askWindow}
    <div className="qc-vna-head">
      <h3>ВАЦ</h3>
      <span className="muted">{deviceText || "прибор не найден"}</span>
      <span className={notReady ? "tone-warn" : "tone-ok"}>{notReady ? (device?.refusal ? refusalText(device.refusal) : "прибор не готов") : "готов"}</span>
      {ours && <span className={calibration.valid ? "tone-ok" : "tone-warn"}>
        {calibration.valid ? `калибровка АКМ ${formatMoment(calibration.calibrated_at)}${calibration.valid_until ? `, до ${formatMoment(calibration.valid_until)}` : ""}`
          : `калибровка: ${calibration.reason ?? "не выполнена"}`}</span>}
    </div>
    {loadError && <p className="warning-inline" role="status">{loadError} Показано последнее известное состояние.</p>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {foreign && <p className="warning-inline" role="status">Сеанс ВАЦ открыл {session?.operator ?? "другой сотрудник"} — управлять им может только он.</p>}
    {session && !ours && !foreign && <p className="warning-inline" role="status">Ваш сеанс ВАЦ открыт не под это задание — настройте прибор на полосу его ЭТК.</p>}
    {ours && calibrationStep?.status === "running" && session?.command ? <CalibrationProgress since={session.command.since} />
      : session?.command && <p className="qc-vna-command" role="status">Выполняется: {session.command.label}{session.command.state === "queued" ? " — ждёт агента" : ""}</p>}
    {plan && ours && <p className="qc-vna-plan">{plan.screen_name} · {formatNumber(plan.band_mhz[0], { digits: 0 })}–{formatNumber(plan.band_mhz[1], { digits: 0 })} МГц
      · {plan.points} точек{plan.norm_vswr != null ? ` · норма ≤ ${vswr(plan.norm_vswr)}` : ""}{plan.connection_hint ? ` · ${plan.connection_hint}` : ""}</p>}
    {plan?.refusal && ours && <p className="warning-inline" role="alert">{refusalText(plan.refusal)}</p>}
    {session && ours && checkWaits && <p className="warning-inline" role="status">{removed ? `${onCables(session)?.text} и подтвердите это в окне стенда: «${action.label}».`
      : action.failed ? `Проверка ВАЦ не пройдена — замеры остановлены. Что делать — в окне стенда: «${action.label}».`
      : "Проверка ВАЦ не закончена. Закончите её в окне стенда: «Продолжить проверку ВАЦ»."}</p>}
    {canEdit && !foreign && <div className="qc-vna-actions">
      {(!session || !ours || action.kind === "open") && <button type="button" className="primary qc-vna-prepare" disabled={Boolean(busy) || notReady || commandBusy} onClick={prepare}>
        {busy === "open" ? "Настраиваем…" : ours && action.kind === "open" ? "Перенастроить ВАЦ под задание и откалибровать заново" : "Настроить ВАЦ под задание"}</button>}
      {session && ours && remeasureAsked && benchTarget && !checkWaits && <RemeasureReasonForm reason={remeasureReason} onReason={setRemeasureReason}
        busy={Boolean(busy)} disabled={notReady || commandBusy || !plan} onSubmit={remeasure}
        onCancel={() => { setRemeasureAsked(false); setRemeasureReason(""); }} />}
      {session && ours && action.kind !== "open" && !checkWaits && !remeasureAsked && <button type="button" className="primary small"
        disabled={Boolean(busy) || commandBusy || action.kind === "wait" || ((action.kind === "measure" || action.kind === "connection") && (!benchTarget || !plan)) || notReady}
        title={action.reason} onClick={run}>{busy && busy !== "close" ? "Выполняется…" : actionLabel}</button>}
      {session && session.owned !== false && <button type="button" className="secondary small" disabled={Boolean(busy) || commandBusy}
        onClick={close}>{busy === "close" ? "Закрываем…" : "Закрыть сеанс"}</button>}
      {ours && !target && <span className="muted">Все сданные изделия задания померены.</span>}
      {ours && decisionNeeded && <>
        <button type="button" className="secondary small" disabled={Boolean(busy)} onClick={() => void decide("accept")}>{verdict?.code === "not_assessed" ? "Годен" : "Принять как годное"}</button>
        <button type="button" className="secondary small danger-text" disabled={Boolean(busy)} onClick={() => void decide("reject")}>Брак</button>
      </>}
    </div>}
    {item?.refusal && <div className="error-banner" role="alert">{refusalText(item.refusal)}</div>}
    {ours && target && (item || plan) && <VerdictBoard item={item} plan={plan} running={running} hint={hint} />}
  </section>;
}
