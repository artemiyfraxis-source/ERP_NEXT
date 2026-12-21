import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { changedValues, useLeaveAsk, useUnsavedGuard } from "./EditSection";
import { countLabel } from "./format";
import { PageWindow } from "./PageWindow";
import { recordWindowSize, refusedFields, wideField } from "./recordFields";
import "./recordWindow.css";
import "./referenceChecks.css";

/* Окно записи «Базы данных» по стандарту окна (PRINCIPLES §3, макет frame/02; RD8 10.12.2026): шапка — что за запись и
   где она, ×; поля группами, как колонки списка; ошибка — под полем; внизу закреплено: слева «Удалить запись…» (если
   база разрешает), справа «Отмена» и одна главная «Сохранить N правок». Esc и × спрашивают, если что-то введено.
   Правка уходит как прежде — по полям со старым значением (`old`), сервер сверяет каждое: запись, которую поменяли,
   пока шла правка, отказывается, окно перечитывает её и, как правка партии (WarehouseLotWindow), оставляет введённое,
   перечисляет, что поменялось, а поле, которое правили оба, показывает «у коллеги · у вас» с выбором. */

export type RecordEdit = { field: string; old: string; value: string };
export type RecordFieldGroup = { title: string; fields: string[] };

export function RecordWindow({ label, title, crumb, values: current, isNew, groups, fieldTitle, hint, locked, required, requiredOneOf, onSave, onStale, close, extra, note, danger, onCopy, pending = 0, pendingLabel, disabled = false, options }: {
  /** Имя окна для чтения с экрана. */
  label: string;
  title: ReactNode;
  /** «База данных · Терминалы · серия JST CZ». */
  crumb: string;
  /** Запись, как она на сервере сейчас (новая — пустые поля). Новее прочитанная (после отказа) вливается в форму. */
  values: Record<string, string>;
  isNew: boolean;
  groups: RecordFieldGroup[];
  fieldTitle: (field: string) => string;
  hint?: (field: string) => string | undefined;
  /** Поле только для чтения здесь (имя записи у «Справочник: добавление»). */
  locked?: (field: string) => boolean;
  /** Поле, без которого новая запись не сохраняется (ключ записи: артикул, наименование). */
  required?: (field: string) => boolean;
  /** Поля, из которых новой записи нужно хотя бы одно (артикул катушки или пакета): помечены «*», пустые все — ошибка под каждым. */
  requiredOneOf?: { test: (field: string) => boolean; message: string };
  /** Записывает правки; отказ — исключение с текстом сервера (по нему окно ставит ошибки под поля). */
  onSave: (edits: RecordEdit[], values: Record<string, string>) => Promise<void>;
  /** Запись поменяли, пока шла правка: экран перечитывает её (новые `values` придут сами). */
  onStale?: () => Promise<unknown> | void;
  close: () => void;
  /** Своё под полями (перенос в другую базу, «Со склада» — свёрнуто). */
  extra?: ReactNode;
  /** Серым внизу слева: что будет после сохранения («ЭТК с этим контактом обновятся сами»). */
  note?: string;
  /** «Удалить запись…» слева внизу, красным; подтверждение — у экрана. */
  danger?: { label: string; run: () => void };
  /** «Копировать» в шапке: новая запись с этими значениями (пока в окне нет несохранённого). */
  onCopy?: (values: Record<string, string>) => void;
  /** Изменения вне полей (перенос в другую базу): считаются правками, «Сохранить» доступна и без правки полей. */
  pending?: number;
  /** Главная кнопка, когда правок полей нет, а есть только это изменение («Перенести в «Терминалы»»). */
  pendingLabel?: string;
  disabled?: boolean;
  /** Поле с выбором из слов («Тип контакта»: гнездо / штырь): значение хранится как прежде, на экране — слова списка. */
  options?: (field: string) => Array<{ value: string; label: string }> | undefined;
}) {
  const id = useId();
  const fields = groups.flatMap((group) => group.fields);
  const [base, setBase] = useState(current);
  const [values, setValues] = useState(current);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [refusal, setRefusal] = useState("");
  const [behind, setBehind] = useState<string[] | null>(null);
  const [conflicts, setConflicts] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const typed = useRef(values);
  typed.current = values;
  const notice = useRef<HTMLDivElement>(null);
  const sig = JSON.stringify(current);
  // A newer record (read again after a refusal): untouched fields take the new values, typed ones stay, the form lists
  // what changed; a field both changed shows the colleague's value with a choice. The next save sends the new values as
  // `old`, so writing over a colleague is its own button, never the usual «Сохранить».
  useEffect(() => {
    if (isNew || sig === JSON.stringify(base)) return;
    const lines: string[] = [];
    const next = { ...typed.current };
    const clash: Record<string, string> = {};
    for (const field of new Set([...Object.keys(base), ...Object.keys(current)])) {
      const was = base[field] ?? "";
      const now = current[field] ?? "";
      if (was === now) continue;
      const mine = typed.current[field] ?? "";
      const kept = mine.trim() !== was.trim();
      const both = kept && mine.trim() !== now.trim();
      if (both) clash[field] = now;
      if (!kept) next[field] = now;
      if (fields.includes(field)) lines.push(`${fieldTitle(field)}: «${was || "—"}» → «${now || "—"}»${both ? " — вы тоже правили это поле, решите под ним" : ""}`);
    }
    setValues(next);
    setBase(current);
    setBehind(lines);
    setConflicts(clash);
    setRefusal("");
  }, [sig]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (behind) { notice.current?.scrollIntoView?.({ block: "nearest" }); notice.current?.focus(); }
  }, [behind]);

  // The first field with an error takes the focus (the window scrolls to it).
  const errorSig = Object.keys(errors).join("\u0001");
  useEffect(() => {
    const first = fields.find((field) => errors[field]);
    if (first) document.getElementById(`${id}-${fields.indexOf(first)}`)?.focus();
  }, [errorSig]); // eslint-disable-line react-hooks/exhaustive-deps

  const changed = isNew ? Object.fromEntries(Object.entries(values).filter(([, value]) => value.trim())) : changedValues(values, base);
  const count = Object.keys(changed).length + pending;
  const open = Object.entries(conflicts).filter(([field, theirs]) => (values[field] ?? "").trim() !== theirs.trim());
  const scope = `record:${label}`;
  useUnsavedGuard(count > 0 && !saving, label, scope);
  const [leave, askWindow] = useLeaveAsk();
  const attempt = () => { if (!saving) leave(close, scope); };

  function set(field: string, value: string) {
    setValues((now) => ({ ...now, [field]: value }));
    setErrors((now) => { const next = { ...now }; delete next[field]; return next; });
    setRefusal("");
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!count || saving || disabled) return;
    const missing = isNew && required ? fields.filter((field) => required(field) && !(values[field] ?? "").trim()) : [];
    const either = isNew && requiredOneOf ? fields.filter((field) => requiredOneOf.test(field)) : [];
    const noneOf = either.length > 0 && either.every((field) => !(values[field] ?? "").trim()) ? either : [];
    if (missing.length || noneOf.length) {
      setErrors(Object.fromEntries([...missing.map((field) => [field, "Обязательное поле: по нему запись ищут и узнают."]),
        ...noneOf.map((field) => [field, requiredOneOf?.message ?? ""])]));
      return;
    }
    const edits = Object.keys(changed).filter((field) => !isNew || field in values).map((field) => ({ field, old: base[field] ?? "", value: values[field] ?? "" }));
    setSaving(true);
    setBehind(null);
    setErrors({});
    try {
      await onSave(edits, values);
    } catch (reason) {
      const text = reason instanceof Error && reason.message ? reason.message : "Запись не сохранена";
      const found = refusedFields(text, fields, fieldTitle);
      // «уже поменяли» is no error of the field: the record is read again and the clash is shown under the field
      setErrors(Object.fromEntries(Object.entries(found.fields).filter(([, reason]) => !/уже поменяли/i.test(reason))));
      const stale = found.stale || (reason as { status?: number } | null)?.status === 409 && !Object.keys(found.fields).length;
      setRefusal(stale ? "запись изменили, пока шла правка — читаем её заново…" : found.rest);
      setSaving(false);
      if (stale && onStale) await onStale();
      return;
    }
    setSaving(false);
  }

  const fieldErrors = Object.keys(errors).length;
  const size = recordWindowSize(fields.length);
  const primary = saving ? "Сохраняем…"
    : open.length ? `Сохранить поверх чужих правок (${open.length})`
    : isNew ? "Сохранить запись"
    : pendingLabel && pending > 0 && count === pending ? pendingLabel
    : count ? `Сохранить ${countLabel(count, ["правку", "правки", "правок"])}` : "Сохранить";
  return <>
    <PageWindow label={label} size={size} close={attempt}>
      <form className="panel rw" aria-label={label} noValidate onSubmit={(event) => void submit(event)}>
        <header className="rw-head">
          <div className="rw-title"><h2>{title}</h2><p className="rw-crumb">{crumb}</p></div>
          {onCopy && !isNew && <button type="button" className="secondary small" disabled={count > 0 || saving}
            title={count > 0 ? "Сначала сохраните или отмените правки" : "Новая запись с теми же значениями — поменяйте артикул и сохраните"}
            onClick={() => onCopy(values)}>Копировать</button>}
          <button type="button" className="rw-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={attempt}>×</button>
        </header>
        <div className="rw-body">
          {(refusal || fieldErrors > 0) && <p className="error-banner" role="alert">
            {fieldErrors > 0 ? `Не сохранено: исправьте ${countLabel(fieldErrors, ["поле", "поля", "полей"])} — ${Object.keys(errors).map((field) => `«${fieldTitle(field)}»`).join(", ")}.` : ""}
            {fieldErrors > 0 && refusal ? " " : ""}{refusal ? `Не сохранено: ${refusal}` : ""}</p>}
          {behind && <div ref={notice} tabIndex={-1} className="warning-inline rw-behind" role={open.length ? "alert" : "status"} aria-label="Что изменилось">
            <p>{behind.length ? "Запись изменили, пока шла правка:" : "Запись перечитана — поля, которые вы правили, у коллеги не менялись."}</p>
            {behind.length > 0 && <ul>{behind.map((line) => <li key={line}>{line}</li>)}</ul>}
            <p>{open.length ? `Ваши правки остались в форме. В ${countLabel(open.length, ["поле", "полях", "полях"])} ваше значение стоит поверх значения коллеги — выберите под полем или сохраните поверх.`
              : "Ваши правки остались в форме — проверьте и сохраните."}</p>
          </div>}
          {isNew && (required || requiredOneOf) && <p className="rw-legend">* — обязательно{requiredOneOf ? `; ${requiredOneOf.message.charAt(0).toLowerCase()}${requiredOneOf.message.slice(1)}` : ""}</p>}
          {groups.map((group) => <section key={group.title} className="rw-group" aria-label={group.title}>
            <h3>{group.title}</h3>
            <div className="rw-grid">{group.fields.map((field) => {
              const fieldId = `${id}-${fields.indexOf(field)}`;
              const error = errors[field];
              const theirs = open.some(([key]) => key === field) ? conflicts[field] : undefined;
              const caption = fieldTitle(field);
              const meaning = hint?.(field);
              const edited = !isNew && (values[field] ?? "").trim() !== (base[field] ?? "").trim();
              const readOnly = locked?.(field) ?? false;
              const own = options?.(field);
              const star = isNew && (required?.(field) || requiredOneOf?.test(field));
              // a stored value outside the words stays selectable as it is, so opening the window never rewrites it
              const choices = own && (own.some((choice) => choice.value === (values[field] ?? "")) ? own : [{ value: values[field] ?? "", label: values[field] ?? "" }, ...own]);
              return <div key={field} className={["rw-field", wideField(caption) ? "wide" : "", error ? "invalid" : "", theirs !== undefined ? "conflict" : "", edited ? "changed" : ""].filter(Boolean).join(" ")}>
                <span className="rw-label"><label htmlFor={fieldId} title={meaning}>{caption}{star ? <span className="rw-required" aria-hidden="true">{"\u00a0*"}</span> : null}</label>
                  {/^https?:\/\/\S+$/i.test((values[field] ?? "").trim()) && <a href={(values[field] ?? "").trim()} target="_blank" rel="noreferrer"
                    aria-label={`Открыть: ${caption}`}>открыть ↗</a>}</span>
                {choices && !readOnly ? <select id={fieldId} value={values[field] ?? ""} aria-invalid={error ? true : undefined}
                  onChange={(event) => set(field, event.target.value)}>
                  {choices.map((choice) => <option key={choice.value} value={choice.value}>{choice.label}</option>)}
                </select> : <input id={fieldId} value={values[field] ?? ""} readOnly={readOnly} autoComplete="off" spellCheck={false}
                  aria-required={star && required?.(field) ? true : undefined}
                  title={readOnly ? "Переименовывать может только редактор справочника" : undefined}
                  aria-invalid={error ? true : undefined}
                  aria-describedby={[error ? `${fieldId}-error` : "", theirs !== undefined ? `${fieldId}-conflict` : ""].filter(Boolean).join(" ") || undefined}
                  onChange={(event) => set(field, event.target.value)} />}
                {error && <small id={`${fieldId}-error`} className="rw-error">{error}</small>}
                {theirs !== undefined && <small id={`${fieldId}-conflict`} className="rw-conflict">
                  у коллеги: «{theirs || "—"}» · у вас: «{values[field] || "—"}»
                  <button type="button" className="link-button" onClick={() => set(field, theirs)}>взять значение коллеги</button>
                </small>}
              </div>;
            })}</div>
          </section>)}
          {extra}
        </div>
        <footer className="rw-foot">
          {danger && <button type="button" className="link-button danger-link rw-danger" disabled={saving} onClick={danger.run}>{danger.label}</button>}
          <span className="rw-note" role="status">{count ? `${isNew ? "Заполнено" : "Изменено"} ${countLabel(count, ["поле", "поля", "полей"])}` : isNew ? "Заполните поля записи" : "Изменений нет"}{note && count ? ` · ${note}` : ""}</span>
          <button type="button" className="secondary" disabled={saving} onClick={attempt}>Отмена</button>
          <button type="submit" className="primary" disabled={disabled || saving || !count}>{primary}</button>
        </footer>
      </form>
    </PageWindow>
    {askWindow}
  </>;
}
