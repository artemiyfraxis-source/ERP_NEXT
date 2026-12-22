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

/** Из многострочного текста (требование безопасности, дефекты) — только строки, которых нет с другой стороны: видно, что именно
 *  пропадёт, а не весь текст дважды. */
export function changedLinesOnly(item: RevisionChange): RevisionChange {
  if (typeof item.old !== "string" || typeof item.new !== "string") return item;
  const [old, now] = [item.old, item.new].map((text) => text.split("\n").map((line) => line.trim()).filter(Boolean));
  if (old.length < 2 && now.length < 2) return item;
  const gone = old.filter((line) => !now.includes(line)), come = now.filter((line) => !old.includes(line));
  return gone.length || come.length ? { ...item, old: gone.join("\n"), new: come.join("\n") } : item;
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
  const [preview, setPreview] = useState<{ changes: RevisionChange[]; seen: string } | null>(null);
  // Отказ на подтверждении («шаблон изменился…») — список перечитан, текст отказа остаётся над ним.
  const [attempt, setAttempt] = useState(0);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!open) return;
    let live = true;
    setPreview(null);
    techcardsApi.operationReturnPreview(card.id, operationKey)
      .then((answer) => { if (live) setPreview({ changes: revisionChanges(answer.changes).map(changedLinesOnly), seen: answer.seen }); })
      .catch((reason) => { if (live) setError(failureText(reason, "Что изменится — не прочитано")); });
    return () => { live = false; };
  }, [open, attempt, card.id, card.version, operationKey]);

  async function confirm() {
    if (busy || !preview) return;
    setBusy(true); setError("");
    try {
      const updated = await techcardsApi.returnOperation(card.id, card.version, operationKey, preview.seen);
      setOpen(false);
      onReturned(updated);
    } catch (reason) { setError(failureText(reason, "Операция не возвращена к шаблону")); setAttempt((count) => count + 1); } finally { setBusy(false); }
  }

  return <>
    <button type="button" className="secondary small danger-text" onClick={() => { onStart?.(); setError(""); setOpen(true); }}>Вернуть операцию к шаблону</button>
    {open && <PageWindow label="Вернуть операцию к шаблону" size="m" close={() => { if (!busy) setOpen(false); }}>
      <div className="panel tc-ask etk-return">
        <h2>Вернуть операцию к шаблону?</h2>
        <p>Ручная правка {title} в этой ЭТК пропадёт: карта заполнится по шаблону, выйдет ревизия {card.revision + 1}. Прежний текст останется в журнале ревизий.</p>
        {error && <div className="error-banner" role="alert">{error}</div>}
        {preview === null ? (!error && <p className="empty" role="status">Загрузка…</p>)
          : !preview.changes.length ? <p role="status">Операция уже такая же, как по шаблону: снимется только отметка о ручной правке.</p>
          : <div className="etk-changes" role="region" aria-label="Что изменится" tabIndex={0}><EtkChangesTable items={preview.changes} next="Станет" /></div>}
        <div className="tc-ask-foot">
          <button type="button" className="secondary danger-text tc-ask-drop" disabled={busy || preview === null} onClick={() => void confirm()}>
            {busy ? "Возвращаю…" : "Вернуть операцию к шаблону"}</button>
          <button type="button" className="secondary" autoFocus disabled={busy} onClick={() => setOpen(false)}>Отмена</button>
        </div>
      </div>
    </PageWindow>}
  </>;
}
