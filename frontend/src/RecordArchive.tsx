import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { failureText, referencesApi, type RecordUsage, type TechOperationRecord, type TechOperationTab } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { PageWindow } from "./PageWindow";
import { countLabel, plural } from "./format";
import { formatServerDateTime } from "./serverTime";
import { WindowHead } from "./WindowHead";
import "./OperationArchive.css";

/* Окна правки записей «Базы данных» (владелец 14.10: карточки и формы — только модальные окна) и «В архив» ошибочной записи
   (L15b, 22.12.2026): запись не удаляется — остаётся в базе со всеми данными и пропадает из списков и выбора; всё, что её уже
   называет (ЭТК, склад, наборы КБ), находит её как раньше. «Где используется» — только сведения, не запрет. */

/** Тот, кто правит запись в окне: пометить правку несохранённой, показать отказ в самом окне, закрыть окно. */
export type EditWindowControl = { setDirty: (dirty: boolean) => void; fail: (message: string) => void; cancel: () => void };

/** Окно формы записи. Закрытие с несохранённой правкой спрашивает, щелчок мимо окна его не закрывает. */
export function EditWindow({ label, title, size = "m", close, children }: {
  label: string;
  title: string;
  size?: "s" | "m";
  close: () => void;
  children: (control: EditWindowControl) => ReactNode;
}) {
  const [dirty, setDirty] = useState(false);
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState("");
  const guardedClose = () => (dirty ? setAsking(true) : close());
  const control: EditWindowControl = { setDirty, fail: setError, cancel: guardedClose };
  return <>
    <PageWindow label={label} size={size} close={guardedClose}>
      <div className="panel db-edit">
        <div className="manual-stock-head"><h2>{title}</h2>
          <button type="button" className="rw-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={guardedClose}>×</button></div>
        {error && <div className="error-banner" role="alert">{error}</div>}
        {children(control)}
      </div>
    </PageWindow>
    {asking && <PageWindow label="Несохранённые изменения" size="confirm" close={() => setAsking(false)}><div className="panel">
      <h2>Закрыть без сохранения?</h2><p>Изменения в записи будут потеряны.</p>
      <div className="form-actions">
        <button type="button" className="primary" onClick={() => { setAsking(false); close(); }}>Закрыть без сохранения</button>
        <button type="button" className="secondary" onClick={() => setAsking(false)}>Продолжить правку</button>
      </div>
    </div></PageWindow>}
  </>;
}

/** Запись для окна «В архив» / «Вернуть из архива»: `archived` — она уже в архиве (тогда окно возвращает её). */
export type ArchiveTarget = { id: string; name: string; archived?: { reason?: string; by?: string; at?: string } };

export const archiveTargetOf = (record: TechOperationRecord, name = record.display_text): ArchiveTarget => ({
  id: record.id, name: name.replace(/^[\s/|]+|[\s/|]+$/g, "") || "запись",
  ...(record.archived ? { archived: { reason: record.archive_reason, by: record.archive_by, at: record.archive_at } } : {}),
});

function UsageBlock({ usage, failed }: { usage: RecordUsage | null; failed: boolean }) {
  if (failed) return <p className="oa-summary is-used" role="status">Не удалось проверить, где используется. В архив перенести можно: запись не удаляется.</p>;
  if (!usage) return <p className="empty" role="status">Проверяю, где используется…</p>;
  if (!usage.total && usage.complete) return <p className="oa-summary" role="status">Нигде не используется.</p>;
  const more = usage.total - usage.places.length;
  return <div className="ra-usage" role="status">
    {usage.total > 0 && <p className="oa-summary is-used">Используется: {countLabel(usage.total, ["место", "места", "мест"])}</p>}
    {usage.total > 0 && <ul className="ra-places">{usage.places.map((place) => <li key={place}>{place}</li>)}
      {more > 0 && <li className="muted">и ещё {more}</li>}</ul>}
    {!usage.complete && <p className="muted">Проверка не успела пройти все места — показано найденное.</p>}
  </div>;
}

const REISSUE_SHOWN = 10;

/** Выданные ЭТК, которые получат новую редакцию: у записи есть действующий двойник с тем же ключом, и сборка ЭТК перейдёт
    на него (в архив) или обратно (из архива). Нет таких ЭТК — null: тогда обещание «находят её как раньше» верно. */
function reissueText(usage: RecordUsage | null, back: boolean, name: string): string | null {
  const cards = usage?.reissue ?? [];
  if (!cards.length) return null;
  const shown = cards.slice(0, REISSUE_SHOWN).map((card) => `${card.project} ${card.item}`.trim()).join(", ");
  const more = cards.length > REISSUE_SHOWN ? ` и ещё ${cards.length - REISSUE_SHOWN}` : "";
  const target = back ? `возвращаемую запись ${name}` : `действующую запись ${usage?.reissue_twin || name}`;
  const n = cards.length;
  return `${countLabel(n, ["выданная ЭТК", "выданные ЭТК", "выданных ЭТК"])} ${plural(n, ["перейдёт", "перейдут", "перейдут"])} на ${target} `
    + `и ${plural(n, ["получит", "получат", "получат"])} новую редакцию: ${shown}${more}.`;
}

/** «В архив…» с местами, где запись используется, и обязательной причиной; для архивной — «Вернуть из архива». */
export function RecordArchiveWindow({ target, onDone, close }: {
  target: ArchiveTarget;
  onDone: (message: string) => Promise<void> | void;
  close: () => void;
}) {
  const back = Boolean(target.archived);
  const [usage, setUsage] = useState<RecordUsage | null>(null);
  const [usageFailed, setUsageFailed] = useState(false);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    referencesApi.recordUsage(target.id).then((found) => {
      if (!live) return;
      setUsage(found);
      setUsageFailed(!found.complete && !found.total);
    }, () => { if (live) setUsageFailed(true); });
    return () => { live = false; };
  }, [target.id]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !reason.trim()) return;
    setBusy(true); setError("");
    try {
      await (back ? referencesApi.unarchiveRecord(target.id, reason.trim()) : referencesApi.archiveRecord(target.id, reason.trim()));
    } catch (failure) {
      setError(failureText(failure, back ? "Запись не возвращена из архива" : "Запись не перенесена в архив"));
      setBusy(false);
      return;
    }
    setBusy(false);
    await onDone(back ? `Запись «${target.name}» возвращена из архива` : `Запись «${target.name}» перенесена в архив`);
  }

  const title = back ? "Вернуть из архива" : "В архив";
  const facts = target.archived;
  const reissue = reissueText(usage, back, target.name);
  return <PageWindow label={`${title}: ${target.name}`} size="m" close={() => { if (!busy) close(); }} initialFocus="textarea">
    <form className="panel oa-window" onSubmit={(event) => void submit(event)} aria-label={`${title}: ${target.name}`}>
      <WindowHead title={`${title}: ${target.name}`} close={() => { if (!busy) close(); }} />
      {back
        ? <dl className="oa-facts">
          <div><dt>В архиве с</dt><dd>{facts?.at ? formatServerDateTime(facts.at) : "—"}</dd></div>
          <div><dt>Кто перенёс</dt><dd>{facts?.by || "—"}</dd></div>
          <div className="ra-wide"><dt>Причина</dt><dd>{facts?.reason || "—"}</dd></div>
        </dl>
        : <UsageBlock usage={usage} failed={usageFailed} />}
      {reissue && <p className="oa-summary is-used" role="status">{reissue}</p>}
      <p className="muted">{back
        ? "Запись вернётся в списки и в выбор: генератор, склад, привязки."
        : reissue
          ? "Запись останется в базе со всеми данными и пропадёт из списков и выбора. Вернуть — «Архив» над таблицей."
          : "Запись останется в базе со всеми данными и пропадёт из списков и выбора. ЭТК, склад и наборы КБ, которые её уже называют, находят её как раньше. Вернуть — «Архив» над таблицей."}</p>
      {usage?.reissue_failed && <p className="muted">Не удалось проверить, получат ли выданные ЭТК новую редакцию.</p>}
      <label className="oa-reason">Причина<textarea aria-label="Причина" required maxLength={500} value={reason}
        placeholder={back ? "Почему запись снова нужна" : "Например: дубль 43030-0001, ошибка в артикуле"}
        onChange={(event) => setReason(event.target.value)} /></label>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <div className="oa-actions">
        <button type="button" className="secondary" disabled={busy} onClick={close}>Отмена</button>
        <button type="submit" className="primary" disabled={busy || !reason.trim()}>{busy ? "Записываю…" : title}</button>
      </div>
    </form>
  </PageWindow>;
}

/** Чип «Архив · N» в строке отборов таблицы базы: включён — вместо таблицы список архивных записей. */
export function ArchiveChip({ count, active, onToggle }: { count: number; active: boolean; onToggle: () => void }) {
  if (!count && !active) return null;
  return <button type="button" className={`calendar-chip ra-chip${active ? " active" : ""}`} aria-pressed={active} onClick={onToggle}
    title={active ? "Вернуться к действующим записям" : "Показать записи в архиве"}>
    Архив · {count}{active && <span aria-hidden="true"> ×</span>}
  </button>;
}

const KEY_FIELDS = ["terArticle", "coaxArticle", "Артикул", "Марка"];
const recordKeyText = (record: TechOperationRecord) => KEY_FIELDS.map((name) => (record.fields[name] ?? "").trim()).find(Boolean) ?? "";

/** Записи базы в архиве: когда, кто, почему; «Вернуть из архива» — в строке. `revision` — перечитать после действия. */
export function ArchivedRecords({ tab, label, canEdit, revision, onReturn, chips }: {
  tab: TechOperationTab;
  /** «Архив · N» включённый: щелчок — назад к действующим записям. */
  chips?: ReactNode;
  label: string;
  canEdit: boolean;
  revision: number;
  onReturn: (target: ArchiveTarget) => void;
}) {
  const [rows, setRows] = useState<TechOperationRecord[] | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    setError("");
    referencesApi.techOperations(tab, "", 5000, false, true).then(
      (result) => { if (live) setRows(result.records.filter((record) => record.archived && record.tab === tab)); },
      (reason) => { if (live) { setRows([]); setError(failureText(reason, "")); } });
    return () => { live = false; };
  }, [tab, revision, attempt]);
  const columns: DataColumn<TechOperationRecord>[] = [
    // The record by what the shop calls it (the article / mark, as the «В архив» window titled it), then its full name.
    { key: "key", title: "Артикул / марка", value: (row) => recordKeyText(row), render: (row) => recordKeyText(row) || <span className="muted">—</span> },
    { key: "name", title: "Запись", value: (row) => row.display_text, grow: true },
    { key: "at", title: "В архиве с", value: (row) => row.archive_at ?? "", exportValue: (row) => (row.archive_at ? formatServerDateTime(row.archive_at) : ""),
      render: (row) => (row.archive_at ? <span className="ra-num">{formatServerDateTime(row.archive_at)}</span> : <span className="muted">—</span>) },
    { key: "by", title: "Кто", value: (row) => row.archive_by ?? "", render: (row) => row.archive_by || <span className="muted">—</span> },
    { key: "reason", title: "Причина", value: (row) => row.archive_reason ?? "", wrap: true, maxWidth: 480 },
    ...(canEdit ? [{ key: "actions", title: "", value: () => "", export: false, width: 170,
      render: (row: TechOperationRecord) => <button type="button" className="secondary small" onClick={() => onReturn(archiveTargetOf(row))}>Вернуть из архива</button> }] : []),
  ];
  if (rows === null) return <div className="empty" role="status">Загрузка…</div>;
  if (error) return <LoadFailed what={`${label} — архив`} reason={error} retry={() => { setRows(null); setAttempt((value) => value + 1); }} />;
  return <>
    <DataTable
      label={`${label} — архив`}
      rows={rows}
      columns={columns}
      rowKey={(row) => row.id}
      storageKey={`db:archive:${tab}`}
      exportName={`${label} — архив`}
      emptyText="В архиве записей нет."
      frame
      chips={chips}
    />
  </>;
}

/** Список базы не пришёл: честное состояние с «Повторить», а не пустая таблица (erp-screens §4). */
export function LoadFailed({ what, reason, retry }: { what: string; reason: string; retry: () => void }) {
  return <div className="rf-load-failed" role="alert">
    <p><strong>Не удалось загрузить «{what}»</strong> — записи не показаны, в базе они целы.{reason ? <span className="muted"> Ответ сервера: {reason}</span> : null}</p>
    <button type="button" className="secondary small" onClick={retry}>Повторить</button>
  </div>;
}
