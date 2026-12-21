import { useEffect, useState, type ReactNode } from "react";
import { failureText, referencesApi } from "./api";
import { PageWindow } from "./PageWindow";

/* Окна правки записей «Базы данных» (владелец 14.10: карточки и формы — только модальные окна) и удаление ошибочной записи
   (владелец 21.12.2026: можно, только если запись нигде не используют; сервер проверяет всех читателей и отказывает словами). */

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

/** Подтверждение удаления записи. Если запись где-то используется, сервер называет места — окно показывает его отказ. */
export function RecordDeleteWindow({ id, name, onDeleted, close }: {
  id: string;
  name: string;
  onDeleted: (message: string) => Promise<void> | void;
  close: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function remove() {
    if (busy) return;
    setBusy(true); setError("");
    try {
      await referencesApi.deleteRecord(id);
    } catch (reason) {
      setError(failureText(reason, "Запись не удалена"));
      setBusy(false);
      return;
    }
    setBusy(false);
    await onDeleted(`Запись «${name}» удалена`);
  }
  return <PageWindow label="Удалить запись" size="confirm" close={() => { if (!busy) close(); }}><div className="panel">
    <h2>Удалить запись?</h2>
    <p><strong>{name}</strong></p>
    <p className="muted">Запись уходит, только если её нигде не используют. Прежнее содержимое остаётся в журнале.</p>
    {error && <div className="error-banner" role="alert">{error}</div>}
    <div className="form-actions">
      <button type="button" className="primary danger" disabled={busy} onClick={() => void remove()}>{busy ? "Удаляю…" : "Удалить запись"}</button>
      <button type="button" className="secondary" disabled={busy} onClick={close}>Отмена</button>
    </div>
  </div></PageWindow>;
}

type DeletedItem = { event_id: string; occurred_at: string | null; actor: string; tab: string; display_text: string; reason: string; title?: string };
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "—");

/** «Удалённые записи»: что удаляли, кто и когда; «Вернуть запись» ставит строку на место с тем же номером и ячейками. */
export function DeletedRecordsWindow({ tabTitle, onRestored, close }: {
  tabTitle: (tab: string) => string;
  onRestored: (message: string) => Promise<void> | void;
  close: () => void;
}) {
  const [items, setItems] = useState<DeletedItem[] | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [more, setMore] = useState(false);
  // The first page again after a restore (the list shifts); «Показать ещё» appends the next page.
  const load = (offset = 0) => referencesApi.deletedRecords(offset).then((result) => {
    setItems((current) => (offset === 0 ? result.items : [...(current ?? []), ...result.items]));
    setMore(Boolean(result.has_more));
  }, (reason) => { setItems((current) => current ?? []); setError(failureText(reason, "Список удалённых записей не прочитан")); });
  useEffect(() => { void load(); }, []);
  async function restore(item: DeletedItem) {
    if (busy) return;
    setBusy(item.event_id); setError("");
    try {
      await referencesApi.restoreRecord(item.event_id);
      await load();
      await onRestored(`Запись «${item.title || item.display_text}» возвращена`);
    } catch (reason) { setError(failureText(reason, "Запись не возвращена")); }
    finally { setBusy(""); }
  }
  return <PageWindow label="Удалённые записи" size="m" close={close}><div className="panel">
    <div className="manual-stock-head"><h2>Удалённые записи</h2>
      <button type="button" className="rw-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={close}>×</button></div>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {items === null ? <div className="empty" role="status">Загрузка…</div>
      : items.length === 0 ? <div className="empty">Удалённых записей нет.</div>
      : <table className="db-deleted-table" aria-label="Удалённые записи"><thead><tr><th>Запись</th><th>Таблица</th><th>Когда</th><th>Кто</th><th /></tr></thead>
        <tbody>{items.map((item) => <tr key={item.event_id}>
          <td><strong>{item.title || item.display_text || "—"}</strong></td><td>{tabTitle(item.tab)}</td><td>{when(item.occurred_at)}</td><td>{item.actor}</td>
          <td><button type="button" className="secondary small" disabled={Boolean(busy)} onClick={() => void restore(item)}>Вернуть запись</button></td>
        </tr>)}</tbody></table>}
    {more && items && <div className="form-actions"><button type="button" className="secondary small" onClick={() => void load(items.length)}>Показать ещё</button></div>}
  </div></PageWindow>;
}
