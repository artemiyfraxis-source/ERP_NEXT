import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { failureText, identityApi, referencesApi, type TechOperationRecord, type TechOperationTab } from "./api";
import { COAX_CARD_ONLY } from "./CoaxConnectors";
import { changedValues, useLeaveAsk, useUnsavedGuard } from "./EditSection";
import { countLabel } from "./format";
import { PageWindow } from "./PageWindow";
import { archiveTargetOf, RecordArchiveWindow } from "./RecordArchive";
import { groupRecordFields, recordWindowSize, refusedFields, wideField } from "./recordFields";
import { recordLocked, recordOptions } from "./recordChoices";
import { fieldTitle as recordFieldTitle, terFieldHint } from "./referenceLabels";
import { referenceRights } from "./referenceTabs";
import "./recordWindow.css";
import "./referenceChecks.css";

/* Окно записи «Базы данных» по стандарту окна (PRINCIPLES §3, макет frame/02; RD8 10.12.2026): шапка — что за запись и
   где она, ×; поля группами, как колонки списка; ошибка — под полем; внизу закреплено: слева «Удалить запись…» (если
   база разрешает), справа «Отмена» и одна главная «Сохранить N правок». Esc и × спрашивают, если что-то введено.
   Правка уходит как прежде — по полям со старым значением (`old`), сервер сверяет каждое: запись, которую поменяли,
   пока шла правка, отказывается, окно перечитывает её и, как правка партии (WarehouseLotWindow), оставляет введённое,
   перечисляет, что поменялось, а поле, которое правили оба, показывает «у коллеги · у вас» с выбором. Перечитать не вышло
   или новых значений нет — окно так и говорит. */

export type RecordEdit = { field: string; old: string; value: string };
export type RecordFieldGroup = { title: string; fields: string[] };

/** Строка, которую отказ называет «уже есть» (рядом с `detail` сервер кладёт `existing`, REF-W17). */
export type ExistingRow = { id: string; tab: TechOperationTab; article: string; archived: boolean };

/** `existing` из отказа; сервер без него (старый) — null, остаётся только текст. */
export function existingOf(reason: unknown): ExistingRow | null {
  const found = (reason as { body?: { existing?: Partial<ExistingRow> } } | null | undefined)?.body?.existing;
  return found && typeof found.id === "string" && typeof found.tab === "string"
    ? { id: found.id, tab: found.tab, article: String(found.article ?? ""), archived: Boolean(found.archived) } : null;
}

const TAB_LABELS: Partial<Record<TechOperationTab, string>> = {
  ter: "Терминалы", lug: "Наконечники", coax: "Коаксиальные разъёмы", mat: "Расходники", heat_shrink: "Термоусадка", cov: "Оболочки",
  cab_coax: "Коаксиальные кабели", prov: "Монтажные провода", cab_multi: "Многожильные кабели", cab_lan: "Кабели Ethernet",
};
const COAX_CABLE_CELLS = ["D1", "D2", "D3"];
// The words of a record changed meanwhile: being read, and — the read brought the window nothing new — what to do.
const READING = "запись изменили, пока шла правка — читаем её заново…";
const NOT_BROUGHT = "запись изменили, пока шла правка, а новые значения в окно не пришли — закройте и откройте запись";
const NOT_READ = "не удалось перечитать — закройте и откройте запись";
// «Читаем» stays this long after the read: fresh values reach the window with the screen's next render.
const SETTLE_MS = 300;

type FieldWords = { fieldTitle?: (field: string) => string; hint?: (field: string) => string | undefined };

type Opened = { record: TechOperationRecord; keys: string[]; own: string[]; addOnly: boolean };

/** Запись по её id в своей базе, как она сейчас на сервере, и права того, кто открывает. Нет такой в списке — null. */
async function readRecord(tab: TechOperationTab, id: string, archived: boolean): Promise<Opened | null> {
  const [result, principal] = await Promise.all([referencesApi.techOperations(tab, "", 5000, false, archived), identityApi.me()]);
  const record = result.records.find((item) => item.id === id);
  if (!record) return null;
  const coax = record.tab === "coax";
  const columns = result.columns?.length ? [...result.columns, ...(coax ? COAX_CARD_ONLY : [])] : Object.keys(record.fields);
  const keys = columns.filter((key, at) => columns.indexOf(key) === at && key in record.fields && !(coax && COAX_CABLE_CELLS.includes(key)));
  return { record, keys: keys.length ? keys : Object.keys(record.fields), own: result.custom_columns ?? [],
    addOnly: !referenceRights(principal.permissions).full };
}

/** «Открыть <артикул>» под отказом и окно той записи поверх того, что набрано: набранное остаётся под ним. Кнопка стоит
 *  в форме, окно — рядом с ней (`view`): отправка его формы не должна дойти до внешней. Архивную строку открывает окно
 *  «Вернуть из архива». Подписи — те же, что у окна, которое отказало (`words`); списки выбора и замки — по открытой
 *  записи (`recordChoices.ts`). */
export function useExistingRecord(existing: ExistingRow | null, words: FieldWords = {}, onChanged?: () => Promise<unknown> | void) {
  const [opened, setOpened] = useState<Opened | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const wanted = useRef("");
  wanted.current = existing?.id ?? "";
  // A late answer opens nothing: the window is closed or the refusal names another row by now.
  useEffect(() => () => { wanted.current = ""; }, []);
  useEffect(() => { setBusy(false); setError(""); }, [existing?.id]);

  async function open(row: ExistingRow) {
    setBusy(true); setError("");
    try {
      const found = await readRecord(row.tab, row.id, row.archived);
      if (wanted.current !== row.id) return;
      if (!found) setError("Этой записи в списке уже нет — обновите страницу.");
      else setOpened(found);
    } catch (reason) {
      if (wanted.current === row.id) setError(failureText(reason, "Запись не открылась"));
    }
    setBusy(false);
  }

  const button = existing && <span className="rw-existing">
    <button type="button" className="secondary small" disabled={busy} onClick={() => void open(existing)}>
      {busy ? "Открываю…" : `Открыть ${existing.article || "имеющуюся"}${existing.archived ? " в архиве" : ""}`}</button>
    {error && <span className="rw-error">{error}</span>}
  </span>;

  // The record was changed while it was being edited (409): read it again, the window merges what was typed into it.
  // A read that failed, or a record that is no longer in the list, is said by the window that asked (the thrown words).
  async function reread({ tab, id }: TechOperationRecord) {
    const read = (archived: boolean) => readRecord(tab, id, archived).catch(() => { throw new Error(NOT_READ); });
    const fresh = await read(false);
    if (fresh) return setOpened((now) => now?.record.id === id ? fresh : now); // a window closed meanwhile stays closed
    throw new Error((await read(true))?.record.archived ? "запись ушла в архив"
      : "записи в списке больше нет — закройте и откройте запись");
  }

  const close = () => setOpened(null);
  const changed = async () => { setOpened(null); await onChanged?.(); };
  const title = words.fieldTitle ?? recordFieldTitle;
  const terminal = opened?.record.tab === "ter" || opened?.record.tab === "lug";
  const view = opened && (opened.record.archived
    ? <RecordArchiveWindow replace target={archiveTargetOf(opened.record, existing?.article || undefined)} close={close} onDone={changed} />
    : <RecordWindow replace
      label={`Запись: ${existing?.article || opened.record.display_text}`}
      title={existing?.article || opened.record.display_text}
      crumb={["База данных", TAB_LABELS[opened.record.tab] ?? ""].filter(Boolean).join(" · ")}
      values={Object.fromEntries(opened.keys.map((key) => [key, opened.record.fields[key]]))} isNew={false}
      groups={groupRecordFields(opened.keys, title, new Set(opened.own))} fieldTitle={title}
      hint={words.hint ?? (terminal ? terFieldHint : undefined)}
      locked={recordLocked(opened.record, opened.addOnly)} options={recordOptions(opened.record, title)}
      onStale={() => reread(opened.record)}
      onSave={async (edits) => { await referencesApi.editRecord(opened.record.id, edits); await changed(); }}
      close={close} />);
  return { button, view };
}

export function RecordWindow({ label, title, crumb, values: current, isNew, groups, fieldTitle, hint, locked, required, requiredOneOf, onSave, onStale, close, inGroup, extra, note, danger, onCopy, pending = 0, pendingLabel, disabled = false, options, replace = false }: {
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
  /** Запись поменяли, пока шла правка: экран перечитывает её (новые `values` придут сами). Не вышло — исключение со
   *  словами для окна. */
  onStale?: () => Promise<unknown> | void;
  close: () => void;
  /** Свои редакторы внутри группы, над её полями (ключ — название группы): то, что заполняют первым. Нет группы среди
   *  `groups` — она встаёт последней с одним редактором. */
  inGroup?: Record<string, ReactNode>;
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
  /** Окно открыто из другого окна записи и встаёт на его место (`PageWindow replace`). */
  replace?: boolean;
}) {
  const id = useId();
  const fields = groups.flatMap((group) => group.fields);
  const [base, setBase] = useState(current);
  const [values, setValues] = useState(current);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [refusal, setRefusal] = useState("");
  const [existing, setExisting] = useState<ExistingRow | null>(null);
  const other = useExistingRecord(existing, { fieldTitle, hint }, onStale);
  const [behind, setBehind] = useState<string[] | null>(null);
  const [conflicts, setConflicts] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const typed = useRef(values);
  typed.current = values;
  const sent = useRef(0); // a later «Сохранить» owns the banner: the read of an earlier one says nothing
  const notice = useRef<HTMLDivElement>(null);
  const sig = JSON.stringify(current);
  const latest = useRef(sig);
  latest.current = sig;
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
    setExisting(null);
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
    setExisting(null);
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
    const turn = ++sent.current;
    setSaving(true);
    setBehind(null);
    setErrors({});
    setExisting(null);
    try {
      await onSave(edits, values);
    } catch (reason) {
      const text = reason instanceof Error && reason.message ? reason.message : "Запись не сохранена";
      const found = refusedFields(text, fields, fieldTitle);
      // «уже поменяли» is no error of the field: the record is read again and the clash is shown under the field
      setErrors(Object.fromEntries(Object.entries(found.fields).filter(([, reason]) => !/уже поменяли/i.test(reason))));
      const stale = found.stale || (reason as { status?: number } | null)?.status === 409 && !Object.keys(found.fields).length;
      setRefusal(stale ? (onStale ? READING : NOT_BROUGHT) : found.rest);
      setExisting(existingOf(reason));
      setSaving(false);
      if (stale && onStale) {
        let failure = "";
        try { await onStale(); } catch (failed) { failure = failed instanceof Error && failed.message ? failed.message : NOT_READ; }
        await new Promise((resolve) => setTimeout(resolve, SETTLE_MS));
        // Said even when typing has taken the banner away meanwhile. Fresh values speak for themselves («Что изменилось»).
        if (sent.current === turn && (failure || latest.current === sig)) setRefusal(failure || NOT_BROUGHT);
      }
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
    <PageWindow label={label} size={size} close={attempt} replace={replace}>
      <form className="panel rw" aria-label={label} noValidate onSubmit={(event) => void submit(event)}>
        <header className="rw-head">
          <div className="rw-title"><h2>{title}</h2><p className="rw-crumb">{crumb}</p></div>
          {onCopy && !isNew && <button type="button" className="secondary small" disabled={count > 0 || saving}
            title={count > 0 ? "Сначала сохраните или отмените правки" : "Новая запись с теми же значениями — поменяйте артикул и сохраните"}
            onClick={() => onCopy(values)}>Копировать</button>}
          <button type="button" className="rw-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={attempt}>×</button>
        </header>
        <div className="rw-body">
          {(refusal || fieldErrors > 0) && <div className="error-banner" role="alert">
            {fieldErrors > 0 ? `Не сохранено: исправьте ${countLabel(fieldErrors, ["поле", "поля", "полей"])} — ${Object.keys(errors).map((field) => `«${fieldTitle(field)}»`).join(", ")}.` : ""}
            {fieldErrors > 0 && refusal ? " " : ""}{refusal ? `Не сохранено: ${refusal}` : ""}
            {other.button}</div>}
          {behind && <div ref={notice} tabIndex={-1} className="warning-inline rw-behind" role={open.length ? "alert" : "status"} aria-label="Что изменилось">
            <p>{behind.length ? "Запись изменили, пока шла правка:" : "Запись перечитана — поля, которые вы правили, у коллеги не менялись."}</p>
            {behind.length > 0 && <ul>{behind.map((line) => <li key={line}>{line}</li>)}</ul>}
            <p>{open.length ? `Ваши правки остались в форме. В ${countLabel(open.length, ["поле", "полях", "полях"])} ваше значение стоит поверх значения коллеги — выберите под полем или сохраните поверх.`
              : "Ваши правки остались в форме — проверьте и сохраните."}</p>
          </div>}
          {isNew && (required || requiredOneOf) && <p className="rw-legend">* — обязательно{requiredOneOf ? `; ${requiredOneOf.message.charAt(0).toLowerCase()}${requiredOneOf.message.slice(1)}` : ""}</p>}
          {[...groups, ...Object.keys(inGroup ?? {}).filter((name) => inGroup?.[name] && !groups.some((group) => group.title === name))
            .map((name) => ({ title: name, fields: [] as string[] }))].map((group) => <section key={group.title} className="rw-group" aria-label={group.title}>
            <h3>{group.title}</h3>
            {inGroup?.[group.title]}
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
              const described = [error ? `${fieldId}-error` : "", theirs !== undefined ? `${fieldId}-conflict` : ""].filter(Boolean).join(" ") || undefined;
              return <div key={field} className={["rw-field", wideField(caption) ? "wide" : "", error ? "invalid" : "", theirs !== undefined ? "conflict" : "", edited ? "changed" : ""].filter(Boolean).join(" ")}>
                <span className="rw-label"><label htmlFor={fieldId} title={meaning}>{caption}{star ? <span className="rw-required" aria-hidden="true">{"\u00a0*"}</span> : null}</label>
                  {/^https?:\/\/\S+$/i.test((values[field] ?? "").trim()) && <a href={(values[field] ?? "").trim()} target="_blank" rel="noreferrer"
                    aria-label={`Открыть: ${caption}`}>открыть ↗</a>}</span>
                {choices && !readOnly ? <select id={fieldId} value={values[field] ?? ""} aria-invalid={error ? true : undefined}
                  aria-describedby={described} onChange={(event) => set(field, event.target.value)}>
                  {choices.map((choice) => <option key={choice.value} value={choice.value}>{choice.label}</option>)}
                </select> : <input id={fieldId} value={values[field] ?? ""} readOnly={readOnly} autoComplete="off" spellCheck={false}
                  aria-required={star && required?.(field) ? true : undefined}
                  title={readOnly ? "Переименовывать может только редактор справочника" : undefined}
                  aria-invalid={error ? true : undefined}
                  aria-describedby={described}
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
      {other.view}
    </PageWindow>
    {askWindow}
  </>;
}
