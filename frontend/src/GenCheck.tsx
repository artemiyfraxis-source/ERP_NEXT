import { useState } from "react";
import { openCount, type Accepted, type CheckItem, type PreviewChange } from "./tcGenCheck";
import "./genCheck.css";

export type GenStep = "input" | "check";

/** Шаги генератора одной строкой: «1 Исходные данные → 2 Проверка → 3 Выпуск». Под названием — что на шаге сейчас. */
export function GenSteps({ step, onStep, input, check, checkTone, issue, issueDone }: {
  step: GenStep; onStep: (step: GenStep) => void;
  input: string; check: string; checkTone: "ok" | "warn" | "block" | "idle"; issue: string; issueDone: boolean;
}) {
  const item = (key: GenStep | "issue", number: number, title: string, sub: string, done: boolean, tone = "") => {
    const current = key === step;
    const body = <>
      <span className={`gen-step-num${done ? " done" : ""}`} aria-hidden="true">{done ? "✓" : number}</span>
      <span className="gen-step-text"><strong>{title}</strong><small className={tone ? `tone-${tone}` : undefined}>{sub}</small></span>
    </>;
    return key === "issue"
      ? <li key={key} className={`gen-step${done ? " is-done" : ""}`}><div className="gen-step-face">{body}</div></li>
      : <li key={key} className={`gen-step${current ? " is-current" : ""}`}>
        <button type="button" className="gen-step-face" aria-current={current ? "step" : undefined} onClick={() => onStep(key)}>{body}</button>
      </li>;
  };
  const tone = checkTone === "block" ? "danger" : checkTone === "warn" ? "warn" : checkTone === "ok" ? "ok" : "";
  return <ol className="gen-steps" aria-label="Шаги генератора">
    {item("input", 1, "Исходные данные", input, step === "check")}
    {item("check", 2, "Проверка", check, checkTone === "ok", tone)}
    {item("issue", 3, "Выпуск", issue, issueDone)}
  </ol>;
}

function AcceptCell({ item, reason, onAccept, onReturn }: {
  item: CheckItem; reason: string | undefined; onAccept: (id: string, reason: string) => void; onReturn: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState("");
  if (reason) {
    return <span className="gen-check-accepted"><span>Принято: {reason}</span>
      <button type="button" className="link-button" onClick={() => onReturn(item.id)}>Вернуть</button></span>;
  }
  if (!open) return <button type="button" className="secondary small" onClick={() => setOpen(true)}>Принять как есть…</button>;
  const accept = () => { if (text.trim()) { onAccept(item.id, text.trim()); setOpen(false); setText(""); } };
  return <form className="gen-check-reason" onSubmit={(event) => { event.preventDefault(); accept(); }}>
    <input autoFocus aria-label={`Причина: ${item.title}`} placeholder="Почему так можно" value={text} maxLength={200}
      onChange={(event) => setText(event.target.value)}
      onKeyDown={(event) => { if (event.key === "Escape") { event.stopPropagation(); setOpen(false); setText(""); } }} />
    <button type="submit" className="secondary small" disabled={!text.trim()}>Принять</button>
  </form>;
}

/** Список «Проверка»: строка — что не так и действие в ней же: «Исправить…» ведёт к полю, «Принять как есть» — с причиной
 *  (только предупреждения: блокирующее принять нельзя). */
export function GenCheckList({ items, accepted, loading, onFix, onAccept, onReturn }: {
  items: CheckItem[]; accepted: Accepted; loading: boolean;
  onFix: (item: CheckItem) => void; onAccept: (id: string, reason: string) => void; onReturn: (id: string) => void;
}) {
  const left = openCount(items, accepted);
  return <section className="gsec full gen-check" aria-label="Проверка перед выпуском">
    <div className="gsec-head"><h3>Проверьте перед выпуском</h3>
      <span className={`gen-check-left ${left ? "" : "tone-ok"}`} role="status">
        {loading ? "собираю ЭТК для проверки…" : items.length ? left ? `осталось ${left} из ${items.length}` : `все ${items.length} проверены` : "замечаний нет"}
      </span></div>
    {!items.length && !loading && <p className="gen-check-empty">Генератор решил всё сам: блокирующих замечаний и предупреждений нет.</p>}
    {items.length > 0 && <ul className="gen-check-list">{items.map((item) => {
      const reason = accepted[item.id];
      const state = item.level === "block" ? "block" : reason ? "done" : "warn";
      return <li key={item.id} className={`gen-check-row is-${state}`}>
        <span className="gen-check-mark" aria-label={state === "block" ? "Блокирует выпуск" : state === "done" ? "Принято" : "Предупреждение"}>{state === "done" ? "✓" : "!"}</span>
        <div className="gen-check-what"><strong>{item.title}.</strong> {item.text}
          {item.where && <small className="muted"> Правится: {item.where}.</small>}</div>
        <div className="gen-check-acts">
          {item.target && !reason && <button type="button" className={item.level === "block" ? "primary small" : "secondary small"} onClick={() => onFix(item)}>{item.fixLabel || "Исправить…"}</button>}
          {item.level === "warn" && <AcceptCell item={item} reason={reason} onAccept={onAccept} onReturn={onReturn} />}
        </div>
      </li>;
    })}</ul>}
  </section>;
}

/** Выданная ЭТК: что изменит выпуск ревизии N+1 (сервер сравнил собранное с выданным). */
export function GenChanges({ revision, changes }: { revision: number; changes: PreviewChange[] | null }) {
  if (changes === null) return null;
  return <section className="gsec full gen-changes" aria-label={`Что изменится в ревизии ${revision}`}>
    <div className="gsec-head"><h3>Что изменится в ревизии {revision}</h3>
      <span className="gsec-meta">{changes.length ? `${changes.length} ${changes.length === 1 ? "изменение" : changes.length < 5 ? "изменения" : "изменений"}` : "изменений нет"}</span></div>
    {!changes.length ? <p className="gen-check-empty">Собранная ЭТК совпадает с выданной — новая ревизия не нужна.</p>
      : <div className="gen-changes-wrap"><table className="gen-changes-table">
        <thead><tr><th>Где</th><th>Поле</th><th>Было</th><th>Стало</th></tr></thead>
        <tbody>{changes.slice(0, 40).map((change, index) => <tr key={index}>
          <td>{change.label}</td><td>{change.field}</td><td className="gen-change-old">{change.old || "—"}</td><td className="gen-change-new">{change.new || "—"}</td>
        </tr>)}</tbody>
      </table>{changes.length > 40 && <p className="muted">и ещё {changes.length - 40}</p>}</div>}
  </section>;
}
