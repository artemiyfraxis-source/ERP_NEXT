import { useEffect, useState, type FormEvent } from "react";
import { ApiError, failureText, techcardsApi, type OperationArchiveUsage } from "./api";
import { PageWindow } from "./PageWindow";
import { StatusChip } from "./StatusChip";
import "./operationUsage.css";
import "./OperationArchive.css";

/* «В архив» / «Вернуть из архива» операции БД.ОП вместе с её шаблоном. Окно сначала показывает, где операция используется
   (выданные ЭТК, черновики), и только потом спрашивает: ничего не удаляется, операция лишь уходит из выбора. */

const plural = (n: number, one: string, few: string, many: string) => {
  const tail = n % 100;
  const last = n % 10;
  return tail >= 11 && tail <= 14 ? many : last === 1 ? one : last >= 2 && last <= 4 ? few : many;
};

/** Одна фраза о том, где используется операция — до подтверждения. */
export function archiveUsageText(usage: OperationArchiveUsage): string {
  const parts: string[] = [];
  if (usage.issued) parts.push(`${usage.issued} ${plural(usage.issued, "выданной ЭТК", "выданных ЭТК", "выданных ЭТК")}`);
  if (usage.drafts) parts.push(`${usage.drafts} ${plural(usage.drafts, "черновике ЭТК", "черновиках ЭТК", "черновиках ЭТК")}`);
  return parts.length ? `Используется в ${parts.join(" и ")}.` : "Ни одна ЭТК её не использует.";
}

export function OperationArchiveDialog({ code, name, archived, onClose, onDone }: {
  code: string;
  name: string;
  /** Состояние, которое видел человек: действующая — «В архив», архивная — «Вернуть из архива». */
  archived: boolean;
  onClose: () => void;
  onDone: (result: { code: string; archived: boolean }) => void;
}) {
  const [usage, setUsage] = useState<OperationArchiveUsage | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [loadError, setLoadError] = useState("");

  useEffect(() => {
    let live = true;
    techcardsApi.archiveUsage(code).then((data) => { if (live) setUsage(data); },
      (reasonValue) => { if (live) setLoadError(failureText(reasonValue, "Где используется операция — не прочитано")); });
    return () => { live = false; };
  }, [code]);

  function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError("");
    const done = archived ? techcardsApi.restoreOperation(code) : techcardsApi.archiveOperation(code, reason.trim());
    done.then((result) => onDone({ code: result.code, archived: result.archived }), (failure) => {
      // 409 — за время, пока окно было открыто, состояние операции изменили: человек видит это сообщение и обновляет список.
      setError(failure instanceof ApiError || failure instanceof Error ? failure.message : "Не удалось выполнить");
    }).finally(() => setBusy(false));
  }

  const title = archived ? "Вернуть из архива" : "В архив";
  const label = name && name !== code ? `${name} · ${code}` : code;
  return <PageWindow label={`${title}: ${code}`} size="m" close={onClose} initialFocus="textarea">
    <form className="panel oa-window" onSubmit={submit} aria-label={`${title}: ${code}`}>
      <div className="oa-head"><h2>{title}: {label}</h2>
        <button type="button" className="oa-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={onClose}>×</button></div>
      {loadError && <div className="error-banner" role="alert">{loadError}</div>}
      {!usage && !loadError && <p className="empty">Загрузка…</p>}
      {usage && <>
        <dl className="oa-facts">
          <div><dt>Строка БД.ОП</dt><dd>{usage.has_row ? "есть" : "нет"}</dd></div>
          <div><dt>Шаблон карточки</dt><dd>{usage.has_template ? "есть" : "нет"}</dd></div>
          <div><dt>Выданные ЭТК</dt><dd>{usage.issued}</dd></div>
          <div><dt>Черновики</dt><dd>{usage.drafts}</dd></div>
        </dl>
        <p className={`oa-summary${usage.issued || usage.drafts ? " is-used" : ""}`} role="status">{archiveUsageText(usage)}</p>
        {usage.restricted && (usage.issued || usage.drafts) ? <p className="muted">Список ЭТК виден тем, у кого открыт раздел «Техкарты проектов».</p> : null}
        {usage.cards.length > 0 && <div className="op-usage-wrap"><table className="op-usage-table">
          <thead><tr><th>Проект</th><th>КБ</th><th>Изделие</th><th>Статус</th><th className="num">Ревизия</th><th className="num">Операций</th></tr></thead>
          <tbody>{usage.cards.map((card) => <tr key={card.card_id}>
            <td className="key">{card.project}</td><td>{card.item_index}</td>
            <td className="op-usage-name" title={card.product_name}>{card.product_name}</td>
            <td><StatusChip status={card.status} /></td>
            <td className="num">{card.revision || "—"}</td><td className="num">{card.operations}</td>
          </tr>)}</tbody>
        </table></div>}
        <p className="muted">{archived
          ? "Операция вернётся во все выборы операций: генератор, добавление в ЭТК, расчёты."
          : "Операция пропадёт из выбора. Выданные ЭТК, черновики, нормы времени и журнал остаются как есть."}</p>
        {archived
          ? usage.reason && <p className="oa-summary">Причина архива: {usage.reason}</p>
          : <label className="oa-reason">Причина (необязательно)<textarea aria-label="Причина" maxLength={500} value={reason} onChange={(event) => setReason(event.target.value)} /></label>}
      </>}
      {error && <div className="error-banner" role="alert">{error}</div>}
      <div className="oa-actions">
        <button type="button" className="secondary" onClick={onClose}>Отмена</button>
        <button type="submit" className="primary" disabled={busy || !usage}>{busy ? "Записываю…" : title}</button>
      </div>
    </form>
  </PageWindow>;
}
