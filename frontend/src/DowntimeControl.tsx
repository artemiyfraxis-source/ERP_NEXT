import { useEffect, useState } from "react";
import { failureText } from "./api";
import { DOWNTIME_REASONS, downtimeApi, downtimeDuration, refreshOpenDowntimes, useOpenDowntimes, type Downtime, type DowntimeReason } from "./downtimeApi";
import { formatMoment } from "./format";
import { parseServerTime } from "./serverTime";
import { PageWindow } from "./PageWindow";
import "./downtime.css";

/** Простой по заданию: «Простой…» → причина (+ комментарий, у «Другое» обязателен) → «Начать простой»; открытый
 *  простой задания — полосой с причиной и временем и «Закончить простой». У задания открыт не больше одного простоя.
 *  Монтажник отмечает свой простой по операции; мастер на экране задания — простой задания целиком. */
/** «Закончить простой» отдельной кнопкой — главной в полосе «Сейчас», пока простой открыт (редизайн 10.12, проход «Простой»). */
export function StopDowntimeButton({ downtime, onBehalfOf = "", className = "primary mo-now-go" }: { downtime: Downtime; onBehalfOf?: string; className?: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function stop() {
    setBusy(true);
    setError("");
    try {
      await downtimeApi.stop(downtime.id, onBehalfOf);
    } catch (reason) {
      setError(failureText(reason, "Простой не закончен"));
    } finally {
      await refreshOpenDowntimes();
      setBusy(false);
    }
  }
  return <>
    <button type="button" className={className} disabled={busy} onClick={() => void stop()}>Закончить простой</button>
    {error && <span className="dwn-error" role="alert">{error}</span>}
  </>;
}

export function DowntimeControl({ taskId, operationId = null, primary = true, taskOperationIds, performerId, wholeTask = false, master = false, readOnly = false, onBehalfOf = "", windowed = false, title = "", formOpen, onFormClose, hideStop = false }: {
  taskId: string;
  operationId?: string | null;
  /** Первая карточка задания в очереди: на ней — полоса простоя задания целиком или простоя операции, которой в очереди
   *  нет; на остальных — короткая строка. */
  primary?: boolean;
  /** Операции задания, чьи карточки есть в очереди: полоса простоя операции — на её карточке (walk 08.12: «Закончить
   *  простой» уезжала на первую карточку задания). */
  taskOperationIds?: string[];
  /** Чей простой: монтажник карточки (или тот, за кого работают). */
  performerId: string;
  /** Мастер на экране задания: простой задания целиком. */
  wholeTask?: boolean;
  /** Мастер закрывает любой простой задания, монтажник — только свой. */
  master?: boolean;
  readOnly?: boolean;
  onBehalfOf?: string;
  /** Полоса «Сейчас» (редизайн 10.12): «Простой…» открывает окно ERP, а не раскрытие в карточке. */
  windowed?: boolean;
  /** Подзаголовок окна простоя: какая работа стоит. */
  title?: string;
  /** Окно открывает хозяин (строка действий окна ЭТК): без своей кнопки «Простой…», закрытие — `onFormClose`. */
  formOpen?: boolean;
  onFormClose?: () => void;
  /** Без «Закончить простой» в полосе: кнопка уже стоит главной рядом (полоса «Сейчас»). */
  hideStop?: boolean;
}) {
  const { items } = useOpenDowntimes();
  const [ownForm, setOwnForm] = useState(false);
  const controlled = formOpen !== undefined;
  const form = controlled ? formOpen : ownForm;
  const setForm = (value: boolean) => { if (controlled) { if (!value) onFormClose?.(); } else setOwnForm(value); };
  // Esc / «×» с выбранной причиной или комментарием — вопрос «Закрыть без простоя?».
  const [asking, setAsking] = useState(false);
  const [reason, setReason] = useState<DowntimeReason | "">("");
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [now, setNow] = useState(() => Date.now());
  const open = items?.find((item) => item.task_id === taskId) ?? null;

  useEffect(() => {
    if (!open) return;
    const timer = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(timer);
  }, [open]);

  async function act(operation: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    try {
      await operation();
      setForm(false);
      setReason("");
      setComment("");
    } catch (reason) {
      setError(failureText(reason, "Простой не записан"));
    } finally {
      await refreshOpenDowntimes();
      setNow(Date.now());
      setBusy(false);
    }
  }

  const needComment = reason === "other" && !comment.trim();
  const canStop = !readOnly && open && (master || open.operator_id === performerId);
  // Наивное время сервера — московское: показываем по часам смотрящего от верного момента.
  const since = open ? parseServerTime(open.started_at) : null;
  const sinceText = since ? formatMoment(since.toISOString()) : open?.started_at ?? "";
  const here = open ? (open.operation_id && open.operation_id === operationId) || (primary && !(open.operation_id && taskOperationIds?.includes(open.operation_id))) : false;

  if (open && !here) {
    return <div className="dwn-bar dwn-elsewhere">Задание стоит: {open.reason_name.toLowerCase()} с {sinceText}{open.stage ? ` (${open.stage})` : ""}</div>;
  }
  if (open) {
    const elapsed = Math.max(open.seconds, since ? Math.round((now - since.getTime()) / 1000) : 0);
    const who = open.whole_task ? "задание целиком" : open.operator_name;
    return <div className="dwn-bar dwn-open" role="status">
      <span className="dwn-mark">Простой</span>
      <span className="dwn-text"><b>{open.reason_name}</b> · с {sinceText} · <b className="dwn-time">{downtimeDuration(elapsed)}</b> · {who}{open.stage ? ` · ${open.stage}` : ""}{open.comment ? ` — ${open.comment}` : ""}</span>
      {canStop && !hideStop && <button type="button" className="primary small" disabled={busy} onClick={() => void act(() => downtimeApi.stop(open.id, onBehalfOf))}>Закончить простой</button>}
      {error && <span className="dwn-error" role="alert">{error}</span>}
    </div>;
  }
  if (readOnly) return null;
  const drop = () => { setForm(false); setError(""); setReason(""); setComment(""); setAsking(false); };
  const close = () => { if (busy) return; if (reason || comment.trim()) setAsking(true); else drop(); };
  if (windowed) return <>
    {!controlled && <button type="button" className="secondary" aria-haspopup="dialog" onClick={() => setForm(true)}>{wholeTask ? "Простой задания…" : "Простой…"}</button>}
    {form && <PageWindow label="Простой" width={560} close={close}>
      <div className="panel dwn-window">
        <div className="manual-stock-head"><div><h2>Простой</h2>{title && <small>{title}</small>}</div>
          <button type="button" className="win-x" aria-label="Закрыть" onClick={close}>×</button></div>
        <div className="seg-tabs dwn-reasons" role="radiogroup" aria-label="Причина простоя">
          {DOWNTIME_REASONS.map((item) => <button key={item.key} type="button" role="radio" aria-checked={reason === item.key}
            className={reason === item.key ? "on" : undefined} onClick={() => setReason(item.key)}>{item.name}</button>)}
        </div>
        <label className="dwn-comment-label">Комментарий{reason === "other" ? "" : " (по желанию)"}
          <input className="dwn-comment" aria-label="Комментарий к простою" maxLength={500} value={comment}
            placeholder={reason === "other" ? "Что случилось — обязательно" : "Например: нет терминалов Molex"} onChange={(event) => setComment(event.target.value)} /></label>
        {error && <div className="error-banner" role="alert">{error}</div>}
        {asking ? <div className="mw-confirm" role="group" aria-label="Закрыть без простоя" data-esc-layer=""
          onKeyDown={(event) => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); setAsking(false); } }}>
          <span>Закрыть без простоя? Причина не сохранится.</span>
          <button type="button" className="secondary" onClick={drop}>Закрыть без простоя</button>
          <button type="button" className="primary" autoFocus onClick={() => setAsking(false)}>Вернуться</button>
        </div> : <div className="win-foot">
          {(!reason || needComment) && <small className="win-why">{!reason ? "Выберите причину" : "Напишите, что случилось"}</small>}
          <button type="button" className="secondary" disabled={busy} onClick={drop}>Отмена</button>
          <button type="button" className="primary" disabled={busy || !reason || needComment}
            onClick={() => reason && void act(() => downtimeApi.start({ task_id: taskId, operation_id: operationId, reason, comment: comment.trim(), whole_task: wholeTask }, onBehalfOf))}>
            Начать простой
          </button>
        </div>}
      </div>
    </PageWindow>}
  </>;
  return <div className="dwn-bar">
    {!form && <button type="button" className="secondary small" aria-expanded={false} onClick={() => setForm(true)}>{wholeTask ? "Простой задания…" : "Простой…"}</button>}
    {form && <div className="dwn-form" role="group" aria-label={wholeTask ? "Простой задания" : "Простой"}>
      <div className="seg-tabs dwn-reasons" role="radiogroup" aria-label="Причина простоя">
        {DOWNTIME_REASONS.map((item) => <button key={item.key} type="button" role="radio" aria-checked={reason === item.key}
          className={reason === item.key ? "on" : undefined} onClick={() => setReason(item.key)}>{item.name}</button>)}
      </div>
      <input className="dwn-comment" aria-label="Комментарий к простою" maxLength={500} value={comment}
        placeholder={reason === "other" ? "Что случилось — обязательно" : "Комментарий"} onChange={(event) => setComment(event.target.value)} />
      <button type="button" className="primary small" disabled={busy || !reason || needComment}
        title={!reason ? "Выберите причину" : needComment ? "Напишите, что случилось" : undefined}
        onClick={() => reason && void act(() => downtimeApi.start({ task_id: taskId, operation_id: operationId, reason, comment: comment.trim(), whole_task: wholeTask }, onBehalfOf))}>
        Начать простой
      </button>
      <button type="button" className="secondary small" disabled={busy} onClick={() => { setForm(false); setError(""); }}>Отмена</button>
    </div>}
    {error && <span className="dwn-error" role="alert">{error}</span>}
  </div>;
}
