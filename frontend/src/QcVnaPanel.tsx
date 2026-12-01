import { useEffect, useRef, useState } from "react";
import { ApiError, failureText } from "./api";
import { formatMoment, formatNumber } from "./format";
import { VERDICTS, connectionPrompt } from "./VnaBench";
import { REFUSAL_FALLBACK, refusalText, vnaBenchApi, type VnaBenchPlan, type VnaBenchState, type VnaBenchTarget } from "./vnaBenchApi";
import { benchItem, benchMainAction } from "./vnaBenchWorkflow";
import { VswrChart } from "./VswrChart";

const POLL_MS = 2000;
const SESSION_KEY = "erp-qc-vna-task";

/** Под какое задание ОТК открыт сеанс ВАЦ: {sessionId, taskId} в браузере контролёра. Нет хранилища — неизвестно. */
function sessionTask(): { sessionId: string; taskId: string } | null {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(SESSION_KEY) ?? "null");
    return value && typeof value === "object" && "sessionId" in value && "taskId" in value ? value as { sessionId: string; taskId: string } : null;
  } catch { return null; }
}
function rememberSession(sessionId: string, taskId: string) {
  try { localStorage.setItem(SESSION_KEY, JSON.stringify({ sessionId, taskId })); } catch { /* Без хранилища сеанс просто не узнаётся. */ }
}

const vswr = (value: number | null | undefined) => (value == null ? "—" : formatNumber(value, { digits: 2 }));

/** ВАЦ в карточке задания ОТК (владелец 01.12: «заходишь в карточку — векторник настраивается под это задание, и по
 *  очереди выбираешь, что меряешь»). Сеанс рабочего места открывается на полосе ЭТК задания сам, когда прибор свободен
 *  и готов; калибровка АКМ — кнопкой; замер изделия — его заводской номер через тот же `resolve`/`measure` стенда,
 *  результат пишется в замеры изделия сервером. Протокол — `vnaBenchApi`, здесь только компактный вид. */
export function QcVnaPanel({ taskId, target, canEdit, onMeasured }: {
  taskId: string;
  /** Что мерить: выбранное или следующее изделие задания (заводской номер для `resolve`, подпись на кнопке). */
  target: { serialId: string; number: string; label: string } | null;
  canEdit: boolean;
  onMeasured: () => void;
}) {
  const [state, setState] = useState<VnaBenchState | null>(null);
  const [loadError, setLoadError] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [benchTarget, setBenchTarget] = useState<VnaBenchTarget | null>(null);
  const [plan, setPlan] = useState<VnaBenchPlan | null>(null);
  const [tick, setTick] = useState(0);
  const autoOpened = useRef(false);
  const reported = useRef("");

  const session = state?.session?.status === "open" ? state.session : null;
  const commandBusy = Boolean(session && (session.command || session.steps.some((step) => step.status === "running")
    || session.items.some((item) => item.connections.some((connection) => connection.status === "running"))));

  useEffect(() => {
    let live = true;
    vnaBenchApi.state().then((next) => { if (live) { setState(next); setLoadError(""); } })
      .catch((reason) => { if (live) setLoadError(failureText(reason, "Не удалось прочитать состояние ВАЦ")); });
    const timer = window.setTimeout(() => setTick((value) => value + 1), commandBusy ? POLL_MS : 10_000);
    return () => { live = false; window.clearTimeout(timer); };
  }, [tick, commandBusy]);

  const device = state?.device;
  const notReady = !device || !device.agent_online || device.vna_online === false || device.s2vna_ready !== true || Boolean(device.refusal);
  const ours = Boolean(session && sessionTask()?.sessionId === session.id && sessionTask()?.taskId === taskId);
  const foreign = Boolean(session && session.owned === false);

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
      setTick((value) => value + 1);
    } finally {
      setBusy("");
    }
  }

  const prepare = () => act("open", async () => {
    if (session && session.owned !== false) await vnaBenchApi.close(session.id, session.version);
    const next = await vnaBenchApi.startSession({ assembly: { task_id: taskId } });
    if (next.session) rememberSession(next.session.id, taskId);
    return next;
  });

  // Карточка открыта — прибор свободен и готов: сеанс на полосе ЭТК задания открывается сам (без лишнего щелчка).
  useEffect(() => {
    if (!state || autoOpened.current || !canEdit || notReady || state.session?.status === "open") return;
    autoOpened.current = true;
    void prepare();
  }, [state, canEdit, notReady]);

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
    vnaBenchApi.plan(session.id, benchTarget).then((next) => { if (live) setPlan(next); }).catch(() => { if (live) setPlan(null); });
    return () => { live = false; };
  }, [session?.id, benchTarget, ours, state?.calibration.valid]);

  const item = benchItem(session, benchTarget);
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
  const deviceText = [device?.instrument_number, device?.model, device?.pc_name ? `ПК ${device.pc_name}` : ""].filter(Boolean).join(" · ");
  const calibration = state.calibration;
  const run = () => {
    if (!session) return;
    if (action.kind === "open") void prepare();
    else if (action.kind === "step") void act("calibration", () => vnaBenchApi.runStep(session.id, session.version, "calibration"));
    else if (action.kind === "measure" && benchTarget) void act("measure", () => vnaBenchApi.measure(session.id, session.version, benchTarget));
    else if (action.kind === "connection" && item) void act("connection", () => vnaBenchApi.nextConnection(session.id, item.id, item.version));
  };
  const actionLabel = action.kind === "measure" && target ? `${action.label === "Измерить заново" ? "Измерить заново" : "Замерить"}: ${target.label}`
    : action.kind === "step" ? (action.label === "Калибровать АКМ" ? "Калибровать АКМ" : action.label) : action.label;
  const prompt = item ? connectionPrompt(item) : null;

  return <section className="qc-vna" aria-label="ВАЦ">
    <div className="qc-vna-head">
      <h3>ВАЦ</h3>
      <span className="muted">{deviceText || "прибор не найден"}</span>
      <span className={notReady ? "tone-warn" : "tone-ok"}>{notReady ? (device?.refusal ? refusalText(device.refusal) : "прибор не готов") : "готов"}</span>
      <span className={calibration.valid ? "tone-ok" : "tone-warn"}>
        {calibration.valid ? `калибровка АКМ ${formatMoment(calibration.calibrated_at)}${calibration.valid_until ? `, до ${formatMoment(calibration.valid_until)}` : ""}`
          : `калибровка: ${calibration.reason ?? "не выполнена"}`}</span>
    </div>
    {loadError && <p className="warning-inline" role="status">{loadError} Показано последнее известное состояние.</p>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {foreign && <p className="warning-inline" role="status">Сеанс ВАЦ открыл {session?.operator ?? "другой сотрудник"} — управлять им может только он.</p>}
    {session && !ours && !foreign && <p className="warning-inline" role="status">Сеанс ВАЦ открыт не под это задание — настройте прибор на полосу его ЭТК.</p>}
    {session?.command && <p className="qc-vna-command" role="status">Выполняется: {session.command.label}{session.command.state === "queued" ? " — ждёт агента" : ""}</p>}
    {plan && ours && <p className="qc-vna-plan">{plan.screen_name} · {formatNumber(plan.band_mhz[0], { digits: 0 })}–{formatNumber(plan.band_mhz[1], { digits: 0 })} МГц
      · {plan.points} точек{plan.norm_vswr != null ? ` · норма ≤ ${vswr(plan.norm_vswr)}` : ""}{plan.connection_hint ? ` · ${plan.connection_hint}` : ""}</p>}
    {plan?.refusal && <p className="warning-inline" role="alert">{refusalText(plan.refusal)}</p>}
    {canEdit && !foreign && <div className="qc-vna-actions">
      {(!session || !ours) && <button type="button" className="primary small" disabled={Boolean(busy) || notReady} onClick={() => void prepare()}>
        {busy === "open" ? "Настраиваем…" : "Настроить ВАЦ под задание"}</button>}
      {session && ours && action.kind !== "open" && <button type="button" className="primary small"
        disabled={Boolean(busy) || commandBusy || action.kind === "wait" || Boolean(action.reason && action.kind === "measure" && !benchTarget) || notReady}
        title={action.reason} onClick={run}>{busy ? "Выполняется…" : actionLabel}</button>}
      {!target && <span className="muted">Все сданные изделия задания померены.</span>}
    </div>}
    {item && <div className="qc-vna-result">
      {item.refusal && <div className="error-banner" role="alert">{refusalText(item.refusal)}</div>}
      {item.verdict && <p><span className="status-chip" data-tone={VERDICTS[item.verdict.code].tone || undefined}>{VERDICTS[item.verdict.code].label}</span>
        {" "}<span className="num">наибольший КСВН {vswr(item.verdict.worst_vswr)}{item.verdict.worst_mhz != null ? ` на ${formatNumber(item.verdict.worst_mhz, { digits: 0 })} МГц` : ""}
          {item.verdict.norm_vswr != null ? ` · норма ≤ ${vswr(item.verdict.norm_vswr)}` : ""}</span>
        {item.verdict.reason && <span className="muted"> · {item.verdict.reason}</span>}</p>}
      {prompt && <p className="qc-vna-prompt" role="status"><b>{prompt}</b></p>}
      {item.trace.length > 0 && <VswrChart trace={item.trace} normMax={item.plan?.norm_vswr ?? null} fineScale
        maxVswr={item.verdict?.worst_vswr ?? null} maxMhz={item.verdict?.worst_mhz ?? null} uncertainty={item.plan?.uncertainty ?? null} />}
    </div>}
  </section>;
}
