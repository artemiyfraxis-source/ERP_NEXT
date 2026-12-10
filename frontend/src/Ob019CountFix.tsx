import { useRef, useState } from "react";
import { ApiError, failureText } from "./api";
import { PageWindow } from "./PageWindow";
import { formatMoment, formatNumber } from "./format";
import { machineControlApi, type TransferChoice } from "./machineControlApi";

/** «Исправить счёт» (ОБ.019, раунд 6): число «сколько нарезано», которое оператор ввёл руками при завершении прогона,
 *  можно поправить задним числом — с обязательной причиной; сервер ведёт историю исправлений и журнал. Превышение тиража
 *  прогона спрашивается так же, как «Сверх задания»: отдельным подтверждением. */

const COUNT_MAX = 100000;
const OVER_RUN = /^Больше тиража прогона на \+(\d+) шт — подтвердите$/;
/** Счёт ниже сданного из прогона (КБ, нарезанный вручную, сдан, пока шёл этот прогон): только с подтверждением. */
const BELOW_HANDED = /^Из прогона сдано (\d+) шт, по счёту (\d+) — (\d+) шт сданы не с этого прогона — подтвердите$/;
const whole = (text: string) => (/^\d+$/.test(text.trim()) ? Number(text.trim()) : null);

export function Ob019CountFix({ inventory, row, close, changed }: {
  inventory: string; row: TransferChoice; close: () => void;
  /** The server accepted a fix or says the card is stale: the queue is read again. */
  changed: () => void;
}) {
  const runs = row.operator_counts ?? [];
  const [runId, setRunId] = useState(runs[0]?.run_id ?? "");
  const [value, setValue] = useState("");
  const [reason, setReason] = useState("");
  const [overDue, setOverDue] = useState<number | null>(null);
  const [belowDue, setBelowDue] = useState<{ taken: number; count: number; below: number } | null>(null);
  // What was already confirmed for this value: the second question re-sends the first answer too.
  const confirmed = useRef<{ over?: number; below?: number }>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const sending = useRef(false);
  const picked = runs.find((item) => item.run_id === runId) ?? runs[0] ?? null;
  const next = whole(value);
  const excess = picked && next !== null && picked.tirage !== null && next <= COUNT_MAX && next > picked.tirage ? next - picked.tirage : 0;
  const problem = !picked ? "Нет прогонов со счётом, введённым вручную"
    : !value.trim() ? "Укажите новый счёт, шт"
      : next === null ? "Только целое число штук, без дробей и букв"
        : next > COUNT_MAX ? `Не больше ${formatNumber(COUNT_MAX)} шт`
          : next === picked.count ? "Новый счёт совпадает с прежним"
            : !reason.trim() ? "Укажите причину исправления" : "";

  async function save(answer: { over?: number; below?: number } = {}) {
    if (!picked || next === null || problem || sending.current) return;
    const sent = answer.over === undefined && answer.below === undefined ? {} : { ...confirmed.current, ...answer };
    confirmed.current = sent;
    if (sent.over === undefined && excess > 0) { setOverDue(excess); return; }
    sending.current = true;
    setBusy(true);
    setError("");
    setOverDue(null);
    setBelowDue(null);
    try {
      await machineControlApi.fixCount(inventory, picked.run_id, { count: next, expected: picked.count, reason: reason.trim(),
        ...(sent.over !== undefined ? { over_confirm: sent.over } : {}), ...(sent.below !== undefined ? { below_confirm: sent.below } : {}) });
      changed();
      close();
    } catch (failure) {
      const text = failure instanceof ApiError && failure.status === 422 ? failure.message : "";
      const over = OVER_RUN.exec(text), below = BELOW_HANDED.exec(text);
      if (over) setOverDue(Number(over[1]));
      else if (below) setBelowDue({ taken: Number(below[1]), count: Number(below[2]), below: Number(below[3]) });
      else {
        setError(failureText(failure, "Счёт не исправлен"));
        if (failure instanceof ApiError && failure.status === 409) changed();
      }
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }

  return <PageWindow label="Исправить счёт" close={() => { if (!busy) close(); }} size="s">
    <section className="panel machine-card ob019-countfix ob019-touch">
      <h2>Исправить счёт · {row.number}</h2>
      <p className="machine-muted">Прогоны, где «Сколько нарезано» вводили вручную. Исправление остаётся в журнале с причиной.</p>
      <div className="countfix-runs" role="radiogroup" aria-label="Прогон">
        {runs.map((item) => <label key={item.run_id} className={`countfix-run${item.run_id === picked?.run_id ? " on" : ""}`}>
          <input type="radio" name="countfix-run" checked={item.run_id === picked?.run_id} onChange={() => setRunId(item.run_id)} />
          <span>{formatMoment(item.closed_at)}</span>
          <span className="machine-muted">{item.closed_by}</span>
          <b className="tnum">{formatNumber(item.count)}{item.tirage === null ? "" : ` из ${formatNumber(item.tirage)}`} шт</b>
        </label>)}
      </div>
      <div className="machine-form">
        <label><span>Новый счёт, шт</span>
          <input inputMode="numeric" autoComplete="off" value={value} onChange={(event) => setValue(event.target.value)} /></label>
        <label className="wide"><span>Причина исправления</span>
          <input value={reason} maxLength={200} onChange={(event) => setReason(event.target.value)} /></label>
      </div>
      {picked && next !== null && next <= COUNT_MAX && next !== picked.count &&
        <p className="countfix-diff" role="status">Было → станет: <b className="tnum">{formatNumber(picked.count)} → {formatNumber(next)} шт</b></p>}
      {problem && <p className="warning-inline">{problem}</p>}
      {error && <div className="error-banner" role="alert">{error}</div>}
      <div className="machine-actions">
        <button type="button" className="secondary" disabled={busy} onClick={close}>Отмена</button>
        <button type="button" className="primary" disabled={busy || Boolean(problem)} onClick={() => void save()}>
          {busy ? "Сохранение…" : "Исправить"}</button>
      </div>
    </section>
    {belowDue !== null && <PageWindow label="Меньше сданного" close={() => { if (!busy) setBelowDue(null); }} size="confirm">
      <section className="panel machine-card ob019-touch">
        <h2>Сдано {formatNumber(belowDue.taken)} шт, по счёту {formatNumber(belowDue.count)} — подтвердить</h2>
        <p>{formatNumber(belowDue.below)} шт сданы не с этого прогона — они могут лечь на другой прогон этой длины (например, КБ нарезан вручную, пока шёл прогон). Прогон
          будет считаться {formatNumber(belowDue.count)} шт, эти {formatNumber(belowDue.below)} шт с него больше не спишутся;
          исправление запишется в журнал.</p>
        <div className="machine-actions">
          <button type="button" className="secondary" disabled={busy} onClick={() => setBelowDue(null)}>Отмена</button>
          <button type="button" className="primary" disabled={busy} onClick={() => void save({ below: belowDue.below })}>Подтвердить</button>
        </div>
      </section>
    </PageWindow>}
    {overDue !== null && <PageWindow label="Больше тиража прогона" close={() => { if (!busy) setOverDue(null); }} size="confirm">
      <section className="panel machine-card ob019-touch">
        <h2>Больше тиража прогона на +{formatNumber(overDue)} шт — подтвердить</h2>
        <p className="ob019-dialog-note">Проверка счёта: сколько станок должен был нарезать в прогоне.</p>
        <p>Новый счёт {formatNumber(next ?? 0)} шт больше тиража прогона ({formatNumber(picked?.tirage ?? 0)} шт). Лишние штуки
          запишутся в журнал как «больше тиража прогона».</p>
        <div className="machine-actions">
          <button type="button" className="secondary" disabled={busy} onClick={() => setOverDue(null)}>Отмена</button>
          <button type="button" className="primary" disabled={busy} onClick={() => void save({ over: overDue })}>Подтвердить</button>
        </div>
      </section>
    </PageWindow>}
  </PageWindow>;
}
