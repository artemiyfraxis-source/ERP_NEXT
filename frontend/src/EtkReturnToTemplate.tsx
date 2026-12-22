import { useEffect, useState } from "react";
import { failureText, techcardsApi, type ProjectTechcard } from "./api";
import { changeValue, revisionChanges, type RevisionChange } from "./etkRevisions";
import { PageWindow } from "./PageWindow";

/** Таблица изменений операции: поле, было → стало (журнал ревизий и вопрос «Вернуть операцию к шаблону?»). */
export function EtkChangesTable({ items, next = "Стало" }: { items: RevisionChange[]; next?: string }) {
  return <table><thead><tr><th>Поле</th><th>Было</th><th>{next}</th></tr></thead>
    <tbody>{items.map((item, index) => <tr key={index}>
      <td>{item.field}</td><td className="etk-change-old">{changeValue(item.old)}</td><td className="etk-change-new">{changeValue(item.new)}</td>
    </tr>)}</tbody></table>;
}

/** «Вернуть операцию к шаблону» — у операции, правленной в этой ЭТК вручную: окно называет текст, который пропадёт, и только
 *  после подтверждения карта операции заполняется по шаблону новой ревизией. */
export function EtkReturnToTemplate({ card, operationKey, title, onStart, onReturned }: {
  card: ProjectTechcard; operationKey: string;
  /** Операция словами: «операции 3 «Резка»». */
  title: string;
  onStart?: () => void; onReturned: (updated: ProjectTechcard) => void;
}) {
  const [open, setOpen] = useState(false);
  const [changes, setChanges] = useState<RevisionChange[] | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!open) return;
    let live = true;
    setChanges(null); setError("");
    techcardsApi.operationReturnPreview(card.id, operationKey)
      .then((answer) => { if (live) setChanges(revisionChanges(answer.changes)); })
      .catch((reason) => { if (live) setError(failureText(reason, "Что изменится — не прочитано")); });
    return () => { live = false; };
  }, [open, card.id, card.version, operationKey]);

  async function confirm() {
    if (busy) return;
    setBusy(true); setError("");
    try {
      const updated = await techcardsApi.returnOperation(card.id, card.version, operationKey);
      setOpen(false);
      onReturned(updated);
    } catch (reason) { setError(failureText(reason, "Операция не возвращена к шаблону")); } finally { setBusy(false); }
  }

  return <>
    <button type="button" className="secondary small danger-text" onClick={() => { onStart?.(); setOpen(true); }}>Вернуть операцию к шаблону</button>
    {open && <PageWindow label="Вернуть операцию к шаблону" size="m" close={() => { if (!busy) setOpen(false); }}>
      <div className="panel tc-ask etk-return">
        <h2>Вернуть операцию к шаблону?</h2>
        <p>Ручная правка {title} в этой ЭТК пропадёт: карта заполнится по шаблону, выйдет ревизия {card.revision + 1}. Прежний текст останется в журнале ревизий.</p>
        {error ? <div className="error-banner" role="alert">{error}</div>
          : changes === null ? <p className="empty" role="status">Загрузка…</p>
          : !changes.length ? <p role="status">Карта читается так же, как по шаблону, — текст не изменится.</p>
          : <div className="etk-changes" role="region" aria-label="Что изменится" tabIndex={0}><EtkChangesTable items={changes} next="Станет" /></div>}
        <div className="tc-ask-foot">
          <button type="button" className="secondary danger-text tc-ask-drop" disabled={busy || changes === null} onClick={() => void confirm()}>
            {busy ? "Возвращаю…" : "Вернуть операцию к шаблону"}</button>
          <button type="button" className="secondary" autoFocus disabled={busy} onClick={() => setOpen(false)}>Отмена</button>
        </div>
      </div>
    </PageWindow>}
  </>;
}
