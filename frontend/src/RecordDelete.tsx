import { useState, type ReactNode } from "react";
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
