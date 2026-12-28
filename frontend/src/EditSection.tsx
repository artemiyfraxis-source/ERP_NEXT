import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { PageWindow } from "./PageWindow";

/* Блок с правкой «всё сразу» (владелец 26.11, v2): «Редактировать» в шапке блока — все поля блока становятся полями
   ввода, «Сохранить» / «Отмена», пока есть несохранённое — метка «● не сохранено» и вопрос при уходе со страницы.
   Поля блока — `InlineField`: вне правки блока каждое правится само (карандаш). */

export interface SectionMode {
  editing: boolean;
  draft: Record<string, string>;
  set: (name: string, value: string) => void;
  /** Открыть правку блока изнутри: карандаш или «внести» у поля, которое правится только вместе с блоком. */
  start: () => void;
}
export const SectionContext = createContext<SectionMode | null>(null);
export const useSection = () => useContext(SectionContext);

/** Блоки с несохранённой правкой (по области: id отправки) — экран спрашивает перед сворачиванием и сменой вкладки. */
const unsaved = new Map<symbol, { scope: string; loss?: Loss }>();
/** Теряется не правка, а другое (файл ещё читается): вопрос говорит, что именно и чем это кончится. */
export interface Loss { title: string; text: string }
const unsavedIn = (scope?: string) => [...unsaved.values()].filter((item) => scope === undefined || item.scope === scope);
export const hasUnsaved = (scope?: string) => unsavedIn(scope).length > 0;
/** A window of a screen that asks its own «Закрыть без …?» right now: the shell then asks nothing on top of it. */
const ownQuestions = new Set<symbol>();
export const isAskingItself = () => ownQuestions.size > 0;
export function useOwnQuestion(active: boolean) {
  useEffect(() => {
    if (!active) return;
    const key = Symbol("question");
    ownQuestions.add(key);
    return () => { ownQuestions.delete(key); };
  }, [active]);
}

/** Вопрос при уходе от несохранённой правки — окно ERP, не `confirm`: «Вернуться к правкам» / «Уйти без сохранения».
    `leave(proceed, scope)` вызывает `proceed` сразу, если несохранённого нет, иначе спрашивает; окно (второй элемент)
    экран ставит у себя. Спрашивают только действия человека (клик по меню, «Закрыть»); программные переходы
    (выход по окончании сеанса, переход после действия) идут мимо вопроса. */
export function useLeaveAsk(): [leave: (proceed: () => void, scope?: string, onStay?: () => void) => void, window: ReactNode] {
  const [pending, setPendingState] = useState<{ run: () => void; stay?: () => void; edits: boolean; losses: Loss[] } | null>(null);
  const open = useRef(false);
  const setPending = (next: null) => { open.current = next !== null; setPendingState(next); };
  /** `onStay` runs when the person stays («Вернуться к правкам», Esc, ×) — or when a question is already open (never two). */
  const leave = useCallback((proceed: () => void, scope?: string, onStay?: () => void) => {
    if (open.current) { onStay?.(); return; }
    const lost = unsavedIn(scope);
    if (lost.length) { open.current = true; setPendingState({ run: proceed, stay: onStay, edits: lost.some((item) => !item.loss), losses: lost.flatMap((item) => item.loss ?? []) }); }
    else proceed();
  }, []);
  const stay = () => { const current = pending; setPending(null); current?.stay?.(); };
  const only = pending && !pending.edits ? pending.losses[0] : undefined;
  const node = pending && <PageWindow label={only?.title ?? "Несохранённые правки"} size="confirm" close={stay}><div className="panel">
    <h2>{only?.title ?? "Уйти без сохранения?"}</h2>
    {pending.edits && <p>Есть несохранённые правки: если уйти сейчас, они будут потеряны.</p>}
    {pending.losses.map((loss) => <p key={loss.title}>{loss === only ? loss.text : `${loss.title} ${loss.text}`}</p>)}
    <div className="form-actions">
      <button type="button" className="primary" onClick={stay}>{only ? "Остаться" : "Вернуться к правкам"}</button>
      <button type="button" className="secondary danger-text" onClick={() => { const run = pending.run; setPending(null); run(); }}>{only ? "Уйти" : "Уйти без сохранения"}</button>
    </div>
  </div></PageWindow>;
  return [leave, node];
}

/** Экран с несохранённой правкой сообщает об этом оболочке: смена раздела (`go` в App) и закрытие вкладки спрашивают
    «закрыть без сохранения?». `scope` — область, как у `EditSection`; `loss` — свои слова вопроса, когда теряется не правка. */
export function useUnsavedGuard(dirty: boolean, title: string, scope = "", loss?: Loss) {
  const lossTitle = loss?.title, lossText = loss?.text;
  useEffect(() => {
    if (!dirty) return;
    const key = Symbol(title);
    unsaved.set(key, { scope, ...(lossTitle && lossText ? { loss: { title: lossTitle, text: lossText } } : {}) });
    const guard = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", guard);
    return () => { unsaved.delete(key); window.removeEventListener("beforeunload", guard); };
  }, [dirty, scope, title, lossTitle, lossText]);
}

/** Изменённые поля черновика относительно сохранённых значений (пробелы по краям не считаются правкой). */
export function changedValues(draft: Record<string, string>, values: Record<string, string>): Record<string, string> {
  return Object.fromEntries(Object.entries(draft).filter(([name, value]) => value.trim() !== (values[name] ?? "").trim()));
}

export function EditSection({ title, editable, values, onSave, children, extra, className = "intake-panel", scope = "", pending = false, onEditing }: {
  title: string;
  /** Есть хоть одно поле, которое можно править: без него кнопки «Редактировать» нет. */
  editable: boolean;
  /** Сохранённые значения полей блока (по `name` полей). */
  values: Record<string, string>;
  /** Сохраняет только изменённые поля; отказ — текст ошибки под блоком, блок остаётся в правке. */
  onSave: (changed: Record<string, string>) => Promise<void>;
  children: ReactNode;
  /** Действия блока рядом с заголовком (скачать, «Доставка КБ»…). */
  extra?: ReactNode;
  className?: string;
  /** Область для вопроса «закрыть без сохранения?» (id отправки). */
  scope?: string;
  /** Несохранённое, которого нет среди полей (выбранная запись справочника). */
  pending?: boolean;
  /** Правка блока открылась или закрылась (сохранена, отменена). */
  onEditing?: (editing: boolean) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const changed = changedValues(draft, values);
  const unchanged = !Object.keys(changed).length && !pending;
  const dirty = editing && !unchanged;

  useUnsavedGuard(dirty, title, scope);

  const start = () => { setDraft({}); setError(""); setEditing(true); onEditing?.(true); };
  const cancel = () => { setDraft({}); setError(""); setEditing(false); onEditing?.(false); };
  const save = async () => {
    if (saving) return;
    if (unchanged) { cancel(); return; }
    setSaving(true); setError("");
    try { await onSave(changed); cancel(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : String(reason)); }
    finally { setSaving(false); }
  };
  const mode: SectionMode = { editing, draft, start, set: (name, value) => setDraft((current) => ({ ...current, [name]: value })) };

  return <section className={`${className} edit-section${editing ? " editing" : ""}`} aria-label={title}>
    <header className="edit-section-head">
      <h4>{title}</h4>
      {dirty && <span className="edit-section-dirty" role="status">● не сохранено</span>}
      <span className="edit-section-actions">
        {!editing && extra}
        {editable && !editing && <button type="button" className="link-button edit-section-start" aria-label={`Редактировать: ${title}`} onClick={start}>Редактировать</button>}
        {editing && <>
          <button type="button" className="secondary small" disabled={saving} onClick={cancel}>Отмена</button>
          <button type="button" className="primary small" disabled={saving} onClick={() => void save()}>{saving ? "Сохраняем…" : "Сохранить"}</button>
        </>}
      </span>
    </header>
    <form className="edit-section-body" onSubmit={(event) => { event.preventDefault(); void save(); }}
      onKeyDown={(event) => { if (editing && event.key === "Escape") { event.stopPropagation(); cancel(); } }}>
      <SectionContext.Provider value={mode}>{children}</SectionContext.Provider>
      {editing && <button type="submit" hidden aria-hidden="true" tabIndex={-1} />}
    </form>
    {error && <p className="edit-section-error error-banner" role="alert">{error}</p>}
  </section>;
}
