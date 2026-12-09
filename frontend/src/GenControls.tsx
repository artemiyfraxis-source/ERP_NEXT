import { createContext, useContext, useEffect, useId, useRef, useState, type ChangeEvent, type InputHTMLAttributes, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { COAX_SHIELD_OPTIONS, numberInputProblem_, type NumberRule } from "./tcGenLogic";
import "./genControls.css";

/* Элементы формы генератора техкарт (владелец 04.10: «дизайн генератора топорный»): сегменты вместо радиокнопок
   браузера, переключатели и чипы вместо флажков, единица измерения внутри поля, выбор карточки операции — по-русски. */

/** Один из вариантов — сегментами; повторный клик по выбранному ничего не меняет (форма не перерисовывается зря). */
export function Seg<T extends string>({ label, value, options, onChange }: {
  label: string; value: T; options: ReadonlyArray<readonly [T, ReactNode, ReactNode?]>; onChange: (value: T) => void;
}) {
  return <div className="gseg" role="radiogroup" aria-label={label}>
    {options.map(([key, text, hint]) => <button key={key} type="button" role="radio" aria-checked={value === key} className={value === key ? "on" : ""}
      onClick={() => { if (value !== key) onChange(key); }}>{text}{hint ? <small>{hint}</small> : null}</button>)}
  </div>;
}

/** Тип экрана коакс-разъёма: семь вариантов не помещаются сегментами — компактный список приложения. */
export function ShieldSelect({ label, value, onChange }: { label: string; value: string; onChange: (value: string) => void }) {
  return <select aria-label={label} value={value} onChange={(event) => onChange(event.target.value)}>
    {COAX_SHIELD_OPTIONS.map(([key, text]) => <option key={key} value={key}>{text}</option>)}
  </select>;
}

/** Обработка «вкл/выкл»: переключатель с подписью и серой подсказкой; включённая раскрывает свои поля под собой. */
export function Toggle({ checked, onChange, title, hint, children }: {
  checked: boolean; onChange: (on: boolean) => void; title: ReactNode; hint?: ReactNode; children?: ReactNode;
}) {
  return <div className={checked ? "gopt on" : "gopt"}>
    <label className="gsw">
      <input type="checkbox" role="switch" checked={checked} onChange={(event) => onChange(event.target.checked)} />
      <span className="gsw-text"><span>{title}</span>{hint ? <small>{hint}</small> : null}</span>
    </label>
    {checked && children ? <div className="gopt-body">{children}</div> : null}
  </div>;
}

/** Флажок-чип: провод, конец, параметр разъёма. */
export function Chip({ checked, onChange, children, title }: { checked: boolean; onChange: (on: boolean) => void; children: ReactNode; title?: string }) {
  return <label className={checked ? "gchip on" : "gchip"} title={title}>
    <input type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} />{children}
  </label>;
}

/** Поле с единицей внутри («мм», «сек»). `type="number"` — числовое поле генератора (NumInput): браузерное поле числа
 *  с английским интерфейсом молча выкидывает запятую («150,5» → 1505, обход 08.12). */
export function UnitInput({ unit, type, ...props }: InputHTMLAttributes<HTMLInputElement> & { unit: string }) {
  if (type === "number") {
    const { value, min, max, ...rest } = props;
    return <NumInput {...rest} unit={unit} value={value as string | number | undefined} min={min === undefined ? undefined : Number(min)} max={max === undefined ? undefined : Number(max)} />;
  }
  return <span className="gunit" data-unit={unit}><input type={type} {...props} /></span>;
}

/** Неверное число в поле формы генератора: подпись поля, текст ошибки и само поле (фокус при «Создать»). */
export type NumFieldError = { label: string; error: string; input: HTMLInputElement | null };
/** Неверные числа формы генератора по полям: пока здесь что-то есть, «Создать» ЭТК не собирает. */
export const NumGuard = createContext<Map<string, NumFieldError> | null>(null);
/** Подпись поля, на которое указала проверка «Создать» (пустая длина): оно с красной рамкой до правки формы. */
export const NumNeed = createContext("");

/** Ошибка числа в поле по его правилу (tcGenLogic.numberInputProblem_): не число, дробь в целом, вне границ, «1,000» в
 *  длине. Пусто — "". */
export function numberInputError(text: string, rule: NumberRule = {}): string {
  return numberInputProblem_(text, rule);
}

/** Число с точкой из базы или из прошлой формы («3.50») — с русской запятой («3,50»). */
const ruDecimal = (text: string) => (/^\d+\.\d+$/.test(text) ? text.replace(".", ",") : text);

type NumInputProps = Omit<InputHTMLAttributes<HTMLInputElement>, "type" | "value" | "min" | "max" | "inputMode"> & {
  value: string | number | undefined; unit?: string; integer?: boolean; min?: number; max?: number;
  /** Длина реза (1 мм … 50 м; «1,000» — переспросить, 1 или 1000 мм). */
  length?: boolean;
};

/** Числовое поле генератора: текст с `inputMode` числа, «150,5» и «150.5» — 150,5, пробелы тысяч убираются при выходе из
 *  поля. Неверное число не подменяется догадкой: поле красное с подсказкой, «Создать» стоит (NumGuard). Пока поле в
 *  фокусе, в нём ровно то, что набрано (у полей с числом в форме — длина, кол-во — набранное «150,» не съедается). */
export function NumInput({ value, unit, integer, min, max, length, onChange, onFocus, onBlur, className, ...props }: NumInputProps) {
  const rule: NumberRule = { integer, min, max, length };
  const hintId = useId();
  const guard = useContext(NumGuard);
  const need = useContext(NumNeed);
  const key = useId();
  const ref = useRef<HTMLInputElement>(null);
  const outer = value === undefined || value === null ? "" : String(value);
  const [draft, setDraft] = useState<string | null>(null);
  const [focused, setFocused] = useState(false);
  // Текст на входе в поле: пока его не правили, подсказка об ошибке видна и в фокусе («Создать» ставит фокус сюда).
  const [focusText, setFocusText] = useState<string | null>(null);
  // Значение сменилось снаружи (подстановка, сброс формы), а поле не в фокусе: показываем новое значение.
  useEffect(() => { if (!focused) setDraft(null); }, [outer]); // eslint-disable-line react-hooks/exhaustive-deps
  const text = draft ?? ruDecimal(outer);
  const error = numberInputError(text, rule);
  const label = String(props["aria-label"] ?? "");
  useEffect(() => {
    if (!guard) return;
    if (error) guard.set(key, { label, error, input: ref.current }); else guard.delete(key);
  });
  useEffect(() => () => { guard?.delete(key); }, [guard, key]);
  const emit = (next: string) => onChange?.({ target: { value: next }, currentTarget: { value: next } } as unknown as ChangeEvent<HTMLInputElement>);
  const shown = !!error && (!focused || draft === focusText);
  const missing = !!need && need === label && !text.trim();
  const input = <input {...props} ref={ref} type="text" inputMode={integer ? "numeric" : "decimal"} autoComplete="off" value={text}
    className={className} aria-invalid={shown || missing || props["aria-invalid"] || undefined} aria-describedby={shown ? hintId : props["aria-describedby"]}
    onFocus={(event) => { setFocused(true); setDraft(text); setFocusText(text); onFocus?.(event); }}
    onChange={(event) => { setDraft(event.target.value); onChange?.(event); }}
    onBlur={(event) => {
      setFocused(false);
      const typed = draft ?? text;
      if (!numberInputError(typed, rule)) {
        // «1 000,5» → «1000,5»: дальше по форме число читается без пробелов.
        if (/\s/.test(typed.trim())) emit(typed.trim().replace(/[\s  ]/g, ""));
        setDraft(null);
      }
      onBlur?.(event);
    }} />;
  const note = shown ? <small className="gnum-err" id={hintId} role="alert">{error}</small> : null;
  return <span className={unit ? "gunit gnum" : "gnum"} data-unit={unit}>{input}{note}</span>;
}

/** «Создать», когда контакты или провода состава не вошли ни в одну операцию: явное «Создать без них» (обход 08.12, 713К.4 —
 *  ЭТК выдавалась без опрессовки, 8 контактов SXH не попали ни в одну операцию). */
export function ContactsAsk({ rows, onCreate, onCancel }: { rows: string[]; onCreate: () => void; onCancel: () => void }) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") onCancel(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onCancel]);
  return createPortal(<div className="dialog-overlay" onMouseDown={(event) => { if (event.target === event.currentTarget) onCancel(); }}>
    <div className="panel move-dialog" role="dialog" aria-modal="true" aria-label="Состав КБ не вошёл в операции">
      <h2>Состав КБ не вошёл в операции</h2>
      <p className="muted">Этих позиций нет ни в одной операции ЭТК — монтажник их не получит. Контакт выберите в поле «Терминал» разъёма, провод — в блоке «Кабели», или создайте ЭТК без них.</p>
      <ul className="contacts-ask-list">{rows.map((item) => <li key={item}>{item}</li>)}</ul>
      <div className="move-actions">
        <button type="button" className="secondary" onClick={onCreate}>Создать без них</button>
        <button type="button" className="primary" autoFocus onClick={onCancel}>Вернуться к форме</button>
      </div>
    </div>
  </div>, document.body);
}

/** Подпись над полем. */
export function Field({ label, hint, title, className, children }: { label: ReactNode; hint?: ReactNode; title?: string; className?: string; children: ReactNode }) {
  return <label className={className ? `gfield ${className}` : "gfield"} title={title}><span className="gfield-label">{label}{hint ? <small>{hint}</small> : null}</span>{children}</label>;
}

export type CardOption = { id: string; label: string; code: string };

/** Карточка операции: в поле — русское название, в списке — «название · код» по категориям (одинаковых названий
    много — «Пайка» у двух десятков карточек, код их различает). Под полем остаётся обычный select. */
export function CardSelect({ label, value, groups, byId, warn, onChange }: {
  label: string; value: string; groups: Array<[string, CardOption[]]>; byId: Map<string, CardOption>; warn?: boolean; onChange: (id: string) => void;
}) {
  const current = value ? byId.get(value) : undefined;
  return <span className={warn ? "gpick warn" : "gpick"}>
    <span className="gpick-face" aria-hidden="true">{current ? current.label : "— не выбрана —"}</span>
    <select aria-label={label} title={current ? [current.label, current.code].filter(Boolean).join(" · ") : undefined} value={value}
      onChange={(event) => onChange(event.target.value)}>
      <option value="">— не выбрана —</option>
      {groups.map(([group, items]) => <optgroup key={group} label={group}>
        {items.map((item) => <option key={item.id} value={item.id}>{item.code ? `${item.label} · ${item.code}` : item.label}</option>)}
      </optgroup>)}
    </select>
  </span>;
}

/** Галочка «нормы из БД.ОП» — значок с подсказкой вместо служебной строки. */
export function CheckMark({ title }: { title: string }) {
  return <span className="gmark ok" role="img" aria-label={title} title={title}>
    <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.5 8.5l3 3 6-7" /></svg>
  </span>;
}
