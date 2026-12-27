import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { failureText } from "./api";
import { CARRIERS } from "./carriers";
import { customersApi, valueText, type Customer, type CustomerAddress, type CustomerContact, type CustomerValue, type Fields, type NamedCustomer } from "./customersApi";
import { changedValues, useUnsavedGuard } from "./EditSection";
import { matchesSearch } from "./searchText";
import { countLabel } from "./format";
import { PageWindow } from "./PageWindow";
import { useConfirm } from "./useConfirm";
import { HandKey } from "./VnaHandKey";
import { useHandTyped } from "./vnaScan";
import "./customersNames.css";

/* Окна правки справочника заказчиков: только поля и «Сохранить». Отказ сервера встаёт под своё поле. Запись поменяли, пока шла
   правка, — окно берёт новое в нетронутые поля, оставляет введённое и говорит, что изменилось. */

type Values = Record<string, string>;
/** Код этикетки — ни название, ни выбор: сканом здесь ничего не заполняют и не нажимают. */
const SCAN_REFUSED = "Скан не принят: здесь заполняют руками";
interface Field {
  key: string; label: string; wide?: boolean; hint?: string; max?: number; area?: boolean; required?: string;
  /** Выбор вместо ввода: значение → слово. */
  options?: Array<[string, string]>;
  disabled?: boolean; keyboard?: "numeric" | "tel";
  /** Что из введённого остаётся (ИНН — одни цифры) и чего не хватает; проверяется только изменённое, прежнее значение не мешает сохранить другое. */
  clean?: (value: string) => string; check?: (value: string) => string | undefined;
  /** По каким словам отказа сервера узнать это поле; проверяется по порядку полей. */
  refusal: RegExp;
}

/** Строка у кнопок: слова сервера всегда на месте, о непринятом скане — следом, а не вместо них. */
const Said = ({ error, alert, scan }: { error: string; alert: boolean; scan: boolean }) =>
  <span className="cust-say tone-danger" role={alert || scan ? "alert" : undefined}>{error}{error && scan && ". "}{scan && SCAN_REFUSED}</span>;

interface FormProps { title: string; action: string; size: "s" | "m"; fields: (values: Values) => Field[]; values: Values; creating?: boolean; error?: string;
  /** Поле тянет за собой другое: при самовывозе ТК снимается. */
  adjust?: (values: Values, changed: string) => Values;
  /** Уже вписанное за человека (ИНН с проекта): это правка, а не сохранённое. */
  typed?: Values; note?: ReactNode;
  save: (changed: Values) => Promise<void>; close: () => void; replace?: boolean }

export function CustomerForm({ title, action, size, fields: fieldsOf, values: current, creating = false, error = "", adjust, typed: suggested, note: above, save, close, replace }: FormProps) {
  const id = useId();
  const [base, setBase] = useState(current);
  const [values, setValues] = useState(() => ({ ...current, ...suggested }));
  const fields = fieldsOf(values);
  // Чужая правка — отказ всей записи, а не поля.
  const place = (text: string) => /после загрузки|повторите действие|уже отнесено|^Заказчик возвращён/.test(text) ? "" : fields.find((field) => field.refusal.test(text))?.key ?? "";
  const refusalOf = (text: string): Record<string, string> => (text ? { [place(text)]: text } : {});
  const [errors, setErrors] = useState<Record<string, string>>(() => refusalOf(error));
  const [behind, setBehind] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const running = useRef(false);
  const live = useRef(true);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);

  const signature = JSON.stringify(current);
  useEffect(() => {
    if (creating || signature === JSON.stringify(base)) return;
    const next = { ...values };
    const lines: string[] = [];
    for (const field of fields) {
      const [was, now] = [base[field.key], current[field.key]];
      if (was === now) continue;
      const mine = values[field.key] !== was && values[field.key] !== now;
      if (!mine) next[field.key] = now;
      const word = (value: string) => field.options?.find(([key]) => key === value)?.[1] ?? (value || "—");
      lines.push(`${field.label}: ${word(was)} → ${word(now)}${mine ? " (вы тоже правили это поле: сохранится ваше)" : ""}`);
    }
    setValues(next); setBase(current); setBehind(lines);
  }, [signature]); // eslint-disable-line react-hooks/exhaustive-deps -- сверяем только новую запись с сервера

  // Поле с ошибкой получает фокус: отказ видно сразу и на телефоне.
  const first = fields.find((field) => errors[field.key])?.key;
  useEffect(() => { if (first) document.getElementById(`${id}-${first}`)?.focus(); }, [first, errors]); // eslint-disable-line react-hooks/exhaustive-deps

  const changed = changedValues(values, base);
  const dirty = Object.keys(changed).length > 0;
  useUnsavedGuard(dirty && !busy, title);

  // Скан возвращает всю форму к тому, что было до него: в списке его буквы успевают выбрать строку, а та — сбросить ТК.
  const typed = useHandTyped(JSON.stringify(values), (before) => setValues(JSON.parse(before) as Values));

  function set(key: string, raw: string) {
    typed.answered();  // мышью или вставкой — тоже рука; буквы самого скана идут сюда раньше, чем он узнан
    const value = fields.find((field) => field.key === key)?.clean?.(raw) ?? raw;
    setValues((now) => { const next = { ...now, [key]: value }; return adjust ? adjust(next, key) : next; });
    setErrors((now) => { const { [key]: _gone, "": _general, ...rest } = now; return rest; });
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (running.current) return;
    typed.answered();
    const wrong = Object.fromEntries(fields.flatMap((field) => {
      const value = (values[field.key] ?? "").trim();
      const problem = field.required && !value ? field.required : value && field.key in changed ? field.check?.(value) : undefined;
      return problem ? [[field.key, problem]] : [];
    }));
    if (Object.keys(wrong).length) { setErrors(wrong); return; }
    if (!dirty && !creating) { close(); return; }
    running.current = true;
    setBusy(true); setErrors({}); setBehind([]);
    try {
      await save(creating ? values : changed);
    } catch (reason) {
      if (live.current) setErrors(refusalOf(failureText(reason, "Не сохранено")));
    } finally {
      running.current = false;
      if (live.current) setBusy(false);
    }
  }

  const wrong = fields.filter((field) => errors[field.key]).length;
  return <PageWindow label={title} size={size} close={close} replace={replace} dirty={dirty} initialFocus="[data-first]" scanRefusal={SCAN_REFUSED}>
    <form className="panel cust-form" onKeyDown={(event) => { typed.fromScanner(event); }} onSubmit={(event) => void submit(event)} noValidate>
      <header><h2>{title}</h2><button type="button" className="cust-x td-x" aria-label="Закрыть" title="Закрыть (Esc)" onClick={close}>×</button></header>
      {behind.length > 0 && <div className="warning-inline cust-behind" role="status"><b>Пока вы правили, запись изменили:</b>
        <ul>{behind.map((line) => <li key={line}>{line}</li>)}</ul>Проверьте и сохраните ещё раз.</div>}
      {above}
      <div className={size === "m" ? "cust-fields two" : "cust-fields"}>{fields.map((field, index) => {
        const inputId = `${id}-${field.key}`;
        const error = errors[field.key];
        const note = error || field.hint;
        const common = {
          id: inputId, name: `customer_${field.key}`, value: values[field.key] ?? "", disabled: field.disabled, "aria-invalid": error ? true : undefined,
          "aria-describedby": note ? `${inputId}-note` : undefined, "data-first": index === 0 ? "" : undefined, autoComplete: "off",
        };
        const change = (event: { target: { value: string } }) => set(field.key, event.target.value);
        return <div key={field.key} className={`cust-field${field.wide ? " wide" : ""}${error ? " invalid" : ""}`}>
          <label htmlFor={inputId}>{field.label}</label>
          {field.options ? <select {...common} onChange={change}>{field.options.map(([value, word]) => <option key={value} value={value}>{word}</option>)}</select>
              : field.area ? <textarea {...common} rows={2} maxLength={field.max} onChange={change} />
                : <input {...common} maxLength={field.max} inputMode={field.keyboard} spellCheck={field.keyboard ? false : undefined} onChange={change} />}
          {note && <small id={`${inputId}-note`} className={error ? undefined : "hint"} role={error ? "alert" : undefined}>{note}</small>}
        </div>;
      })}</div>
      <div className="form-actions">
        <Said error={errors[""] || (wrong ? `Не сохранено: исправьте ${countLabel(wrong, ["поле", "поля", "полей"])}` : "")} alert={Boolean(errors[""])} scan={typed.refused} />
        <button type="button" className="secondary" data-window-close="" onClick={close}>Отмена</button>
        <button type="submit" className="primary" disabled={busy} aria-busy={busy || undefined}>{busy ? "Сохраняем…" : action}</button>
      </div>
    </form>
  </PageWindow>;
}

type Rest = Pick<FormProps, "title" | "action" | "save" | "close" | "replace" | "creating" | "error">;

/** Пустое поле стирает значение: необязательные уходят null, а не пустой строкой. */
export const nullable = (changed: Values, ...keys: string[]): Fields =>
  Object.fromEntries(Object.entries(changed).map(([key, value]) => [key, keys.includes(key) ? value || null : value]));

/** Реквизиты заказчика одной строкой — чтобы узнать, он ли это. */
export const factsOf = (row: Customer | undefined) => row ? [row.inn ? `ИНН\u00a0${row.inn}` : "без\u00a0ИНН", countLabel(row.projects.length, ["проект", "проекта", "проектов"])].join(" · ") : "";

/** Похожий уже есть — что с ним сделать прямо из формы: «Это он» у названия с проектов, «Открыть карточку» у нового. */
export interface NearAct { caption: string; can: (id: string) => boolean; run: (id: string) => void }

/** Похожие в справочнике: названы до того, как заведут второго. Для названия с проектов — сразу при открытии, для вписанного
 *  руками — первым нажатием «Завести»: второе — уже решение человека. */
function useNear(creating: boolean, name: string) {
  const [near, setNear] = useState<{ rows: NamedCustomer[]; asked: boolean }>({ rows: [], asked: false });
  const seen = useRef<string | null>(null);
  const turn = useRef(0);
  const live = useRef(true);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  async function look(text: string, asked: boolean): Promise<boolean> {
    const own = ++turn.current;
    const rows = await customersApi.similar(text);
    if (!live.current || own !== turn.current) return false;  // спросили уже о другом названии или окно закрыто
    seen.current = text; setNear({ rows, asked });
    return rows.length === 0;
  }
  useEffect(() => { if (creating && name) void look(name, false); }, []); // eslint-disable-line react-hooks/exhaustive-deps -- только при открытии
  /** true — заводить: похожих нет или человек их уже видел. */
  const passed = async (text: string) => seen.current === text || look(text, true);
  return { near, passed };
}

export function RequisitesForm({ customer, source, inn, near: act, customers = [], save, ...rest }: { customer?: Customer;
  /** Название с проекта: из него — название и ИНН; ИНН из текста сервер за заказчиком и оставит, другой указать нельзя. */
  source?: { name: string; inn: string };
  /** ИНН с проекта для имеющегося заказчика: вписан в поле, сохраняет его человек. */
  inn?: string; near?: NearAct; customers?: Customer[] } & Rest) {
  const [confirm, confirmWindow] = useConfirm();
  const { near, passed } = useNear(Boolean(rest.creating), source?.name ?? "");
  /** Записанный ИНН молча не меняется: другой ИНН — обычно другая организация. */
  async function ask(changed: Values) {
    if (rest.creating && !await passed((changed.name ?? "").trim())) return;
    if (customer?.inn && "inn" in changed && changed.inn !== customer.inn && !await confirm(changed.inn
      ? { title: "Заменить ИНН?", action: "Заменить ИНН", danger: true, text: <p>У заказчика {customer.name} записан ИНН {customer.inn}, а в форме — {changed.inn}. Другой ИНН — обычно другая организация: её заводят отдельным заказчиком.</p> }
      : { title: "Стереть ИНН?", action: "Стереть ИНН", danger: true, text: <p>У заказчика {customer.name} записан ИНН {customer.inn}. Без него проекты, где написан этот ИНН, могут уйти в «Названия без заказчика».</p> })) return;
    await save(changed);
  }
  // ТК не из списка (накопилась раньше) остаётся в выборе как есть.
  const names = [...new Set([...CARRIERS, ...(customer?.default_carrier ? [customer.default_carrier] : [])])];
  const carriers: Array<[string, string]> = [["", "не задана"], ...names.map((name): [string, string] => [name, name])];
  return <><CustomerForm {...rest} size="m" save={ask} typed={inn ? { inn } : undefined}
    note={near.rows.length > 0 && <div className="warning-inline cust-near" role={near.asked ? "alert" : "status"}>
      <b>{near.asked ? "Ещё не заведён: похожие уже есть в справочнике" : "Похожие уже есть в справочнике"}</b>
      {near.rows.map((row) => <div key={row.id} className="cust-cand"><span><b>{row.name}</b> {factsOf(customers.find((item) => item.id === row.id))}</span>
        {act?.can(row.id) && <HandKey className="secondary small" disabled={false} onPress={() => act.run(row.id)}>{act.caption}</HandKey>}</div>)}
      {near.asked && <span>Это другая организация — нажмите «{rest.action}» ещё раз.</span>}</div>}
    values={{ name: customer?.name ?? source?.name ?? "", inn: customer?.inn ?? source?.inn ?? "", kpp: customer?.kpp ?? "", default_terms: customer?.default_terms ?? "",
      default_carrier: customer?.default_carrier ?? "", comment: customer?.comment ?? "" }}
    adjust={(values, key) => key === "default_terms" && values.default_terms === "САМОВЫВОЗ" ? { ...values, default_carrier: "" } : values}
    fields={(values) => [
      { key: "name", label: "Название", wide: true, max: 512, required: "Укажите название заказчика", refusal: /назван|в своём поле|как заказчика/i },
      { key: "inn", label: "ИНН", keyboard: "numeric", max: 40, clean: (value) => value.replace(/\D/g, ""),
        check: (value) => /^(\d{10}|\d{12})$/.test(value) ? undefined : "ИНН — 10 цифр у организации или 12 у предпринимателя", disabled: Boolean(source?.inn), hint: source?.inn || inn ? "Из названия на проекте" : "10 цифр у организации, 12 у предпринимателя", refusal: /^ИНН|наш собственный/ },
      { key: "kpp", label: "КПП", max: 40, clean: (value) => value.toUpperCase().replace(/[^0-9A-Z]/g, ""),
        check: (value) => /^\d{4}[0-9A-Z]{2}\d{3}$/.test(value) ? undefined : "КПП — 9 знаков, например 770101001", refusal: /^КПП/ },
      { key: "default_terms", label: "Способ доставки по умолчанию", options: [["", "не задан"], ["САМОВЫВОЗ", "Самовывоз"], ["ДОСТАВКА ТК", "Доставка ТК"]], refusal: /^Способ доставки/ },
      { key: "default_carrier", label: "ТК по умолчанию", options: carriers, disabled: values.default_terms === "САМОВЫВОЗ",
        hint: values.default_terms === "САМОВЫВОЗ" ? "При самовывозе ТК не указывают" : undefined, refusal: /ТК/ },
      { key: "comment", label: "Комментарий", wide: true, area: true, max: 5000, refusal: /^Комментарий/ },
    ]} />{confirmWindow}</>;
}

export function AddressForm({ address, ...rest }: { address?: Pick<CustomerAddress, "text"> & Partial<CustomerAddress> } & Rest) {
  return <CustomerForm {...rest} size="s" values={{ text: address?.text ?? "", consignee: address?.consignee ?? "", comment: address?.comment ?? "" }} fields={() => [
    { key: "text", label: "Адрес", area: true, max: 5000, required: "Укажите адрес", refusal: /адрес/i },
    { key: "consignee", label: "Грузополучатель", max: 512, hint: "Организация, если принимает не сам заказчик", refusal: /^Грузополучатель/ },
    { key: "comment", label: "Комментарий", area: true, max: 5000, refusal: /^Комментарий/ },
  ]} />;
}

export function ContactForm({ contact, addresses, ...rest }: { contact?: Pick<CustomerContact, "person" | "phone"> & Partial<CustomerContact>; addresses: CustomerAddress[] } & Rest) {
  const options = addresses.filter((item) => !item.archived_at || item.id === contact?.address_id).map((item): [string, string] => [item.id, item.text]);
  return <CustomerForm {...rest} size="s" values={{ person: contact?.person ?? "", phone: contact?.phone ?? "", address_id: contact?.address_id ?? "" }} fields={() => [
    { key: "person", label: "Получатель", max: 255, required: "Укажите получателя — кого спросить при доставке", refusal: /^Укажите получателя|^Получатель|^Такой получатель|как получателя/ },
    { key: "phone", label: "Телефон", keyboard: "tel", max: 128, refusal: /телефон/i },
    { key: "address_id", label: "Адрес", options: [["", "не указан"], ...options], refusal: /^Адрес/ },
  ]} />;
}

const KIND_WORDS = { address: "Накопленный адрес", contact: "Накопленный получатель", carrier: "Накопленная ТК" };

/** «Это то же, что …»: к какой записи справочника относится накопленное значение. */
export function SameWindow({ value, records, save, close }: {
  value: CustomerValue; records: Array<{ id: string; text: ReactNode }>; save: (record: string) => Promise<void>; close: () => void;
}) {
  const [picked, setPicked] = useState(records.length === 1 ? records[0].id : "");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const running = useRef(false);
  const live = useRef(true);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  const typed = useHandTyped(picked, setPicked);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (running.current) return;
    typed.answered();
    if (!picked) { setError("Выберите запись"); return; }
    running.current = true; setBusy(true); setError("");
    try { await save(picked); } catch (reason) { if (live.current) setError(failureText(reason, "Не сохранено")); } finally { running.current = false; if (live.current) setBusy(false); }
  }
  return <PageWindow label="Это то же, что…" size="s" close={close} replace initialFocus="input" scanRefusal={SCAN_REFUSED}><form className="panel cust-form" onKeyDown={(event) => { typed.fromScanner(event); }} onSubmit={(event) => void submit(event)}>
    <header><h2>Это то же, что…</h2><button type="button" className="cust-x td-x" aria-label="Закрыть" title="Закрыть (Esc)" onClick={close}>×</button></header>
    <p>{KIND_WORDS[value.kind]} «{valueText(value)}» относится к записи:</p>
    <div className="cust-pick" role="radiogroup" aria-label="Запись справочника">{records.map((record) => <label key={record.id}>
      <input type="radio" name="customer_record" checked={picked === record.id} onChange={() => { typed.answered(); setPicked(record.id); setError(""); }} /><span>{record.text}</span></label>)}</div>
    <div className="form-actions"><Said error={error} alert={Boolean(error)} scan={typed.refused} />
      <button type="button" className="secondary" onClick={close}>Отмена</button>
      <button type="submit" className="primary" disabled={busy} aria-busy={busy || undefined}>{busy ? "Сохраняем…" : "Отнести к записи"}</button></div>
  </form></PageWindow>;
}

/** «Это тот же, что…»: чьё это название с проектов. Похожие — те же, что в списке (`similar`, считает сервер), первыми; остальных
 *  находят поиском. `inn` — в названии стоит ИНН: в `customers` только те, у кого он не записан; окно ничего не пишет, а ведёт
 *  в форму, где ИНН уже вписан. */
export function PickCustomerWindow({ source, inn = "", similar = [], customers, save, close }: {
  source: string; inn?: string; similar?: string[]; customers: Customer[]; save: (customer: Customer) => Promise<void> | void; close: () => void;
}) {
  const title = inn ? "Вписать ИНН заказчику" : "Это тот же, что…";
  const [state, setState] = useState({ query: "", picked: "" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const running = useRef(false);
  const live = useRef(true);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  const typed = useHandTyped(JSON.stringify(state), (before) => setState(JSON.parse(before) as typeof state));
  const change = (patch: Partial<typeof state>) => { typed.answered(); setState((now) => ({ ...now, ...patch })); setError(""); };
  const found = customers.filter((row) => matchesSearch([row.inn, row.name, ...row.names, ...row.projects], state.query));
  const alike = (row: Customer) => similar.includes(row.id);
  const near = found.filter(alike).sort((a, b) => similar.indexOf(a.id) - similar.indexOf(b.id));
  const picked = found.find((row) => row.id === state.picked);  // выбранного поиск спрятал — выбирают заново
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (running.current) return;
    typed.answered();
    if (!picked) { setError("Выберите заказчика"); return; }
    running.current = true; setBusy(true); setError("");
    try { await save(picked); } catch (reason) { if (live.current) setError(failureText(reason, "Не сохранено")); } finally { running.current = false; if (live.current) setBusy(false); }
  }
  const group = (title: string, rows: Customer[]) => rows.length > 0 && <>
    <h3>{title}</h3>
    <div className="cust-pick">{rows.map((row) => <label key={row.id}>
      <input type="radio" name="customer" checked={state.picked === row.id} onChange={() => change({ picked: row.id })} />
      <span>{row.name}<small>{factsOf(row)}</small></span></label>)}</div>
  </>;
  return <PageWindow label={title} size="s" close={close} initialFocus="input" scanRefusal={SCAN_REFUSED}>
    {/* Решает человек, а не сканер: Enter в поиске и на выбранной строке ничего не отправляет — только кнопка. */}
    <form className="panel cust-form" onSubmit={(event) => void submit(event)}
      onKeyDown={(event) => { if (!typed.fromScanner(event) && event.key === "Enter" && !(event.target instanceof HTMLButtonElement)) event.preventDefault(); }}>
      <header><h2>{title}</h2><button type="button" className="cust-x td-x" aria-label="Закрыть" title="Закрыть (Esc)" onClick={close}>×</button></header>
      <p>На проекте написано: <b>{source}</b>. {inn ? "Если это заказчик, у которого ИНН ещё не записан, выберите его:" : "Это заказчик:"}</p>
      <input type="search" name="customer_search" autoComplete="off" spellCheck={false} aria-label="Найти заказчика" placeholder="Название, ИНН или № проекта" value={state.query} onChange={(event) => change({ query: event.target.value })} />
      <div className="cust-pick-list" role="radiogroup" aria-label="Заказчик">
        {group("Похожие", near)}
        {group(near.length ? "Остальные" : "Заказчики", found.filter((row) => !alike(row)))}
        {!found.length && <p className="cust-none">{customers.length ? "Не найдено: измените поиск или заведите заказчика" : inn ? "Заказчиков без ИНН нет: заведите нового" : "Заказчиков ещё нет: заведите нового"}</p>}
      </div>
      <div className="form-actions"><Said error={error} alert={Boolean(error)} scan={typed.refused} />
        <button type="button" className="secondary" onClick={close}>Отмена</button>
        <button type="submit" className="primary" disabled={busy} aria-busy={busy || undefined}>{busy ? "Сохраняем…" : inn ? "Вписать ИНН…" : "Отнести к заказчику"}</button></div>
    </form>
  </PageWindow>;
}

/** Название подходит нескольким, а проектов с ним больше одного: какие из них — этого заказчика. Ничего не отмечено заранее. */
export function TakeProjectsWindow({ source, projects, customer, save, close }: {
  source: string; projects: string[]; customer: Customer; save: (projects: string[]) => Promise<void>; close: () => void;
}) {
  const [picked, setPicked] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const running = useRef(false);
  const live = useRef(true);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  const typed = useHandTyped(JSON.stringify(picked), (before) => setPicked(JSON.parse(before) as string[]));
  const mine = projects.filter((project) => picked.includes(project));
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (running.current) return;
    typed.answered();
    if (!mine.length) { setError("Отметьте проекты"); return; }
    running.current = true; setBusy(true); setError("");
    try { await save(mine); } catch (reason) { if (live.current) setError(failureText(reason, "Не сохранено")); } finally { running.current = false; if (live.current) setBusy(false); }
  }
  return <PageWindow label="Чьи это проекты" size="s" close={close} initialFocus="input" scanRefusal={SCAN_REFUSED}>
    <form className="panel cust-form" onSubmit={(event) => void submit(event)}
      onKeyDown={(event) => { if (!typed.fromScanner(event) && event.key === "Enter" && !(event.target instanceof HTMLButtonElement)) event.preventDefault(); }}>
      <header><h2>Чьи это проекты</h2><button type="button" className="cust-x td-x" aria-label="Закрыть" title="Закрыть (Esc)" onClick={close}>×</button></header>
      <p>На проектах написано: <b>{source}</b>. Так называются несколько заказчиков. Отметьте проекты заказчика <b>{customer.name}</b>, {factsOf(customer)}:</p>
      <div className="cust-pick-list"><div className="cust-pick" role="group" aria-label="Проекты">{projects.map((project) => <label key={project}>
        <input type="checkbox" name="customer_projects" checked={picked.includes(project)} onChange={() => { typed.answered(); setError("");
          setPicked((now) => now.includes(project) ? now.filter((item) => item !== project) : [...now, project]); }} /><span>{project}</span></label>)}</div></div>
      <div className="form-actions"><Said error={error} alert={Boolean(error)} scan={typed.refused} />
        <button type="button" className="secondary" onClick={close}>Отмена</button>
        <button type="submit" className="primary" disabled={busy} aria-busy={busy || undefined}>{busy ? "Сохраняем…" : mine.length ? `Отнести ${countLabel(mine.length, ["проект", "проекта", "проектов"])}` : "Отнести проекты"}</button></div>
    </form>
  </PageWindow>;
}

/** Проекты видны у заказчика, но записаны за архивным: дубль убрали в архив, а проекты за ним остались. */
export function LentWindow({ customer, busy, error, take, close }: {
  customer: Customer; busy: boolean; error: string; take: (index: number) => void; close: () => void;
}) {
  return <PageWindow label="Проекты записаны за архивным" size="s" close={close} scanRefusal={SCAN_REFUSED}><section className="panel cust-form">
    <header><h2>Проекты записаны за архивным</h2><button type="button" className="cust-x td-x" aria-label="Закрыть" title="Закрыть (Esc)" onClick={close}>×</button></header>
    <p>Они видны у заказчика <b>{customer.name}</b>, пока тот, за кем записаны, в архиве. Вернут его — уйдут к нему.</p>
    <div className="cust-pick">{customer.lent.map((item, index) => <div key={`${item.customer_id}:${item.source}`} className="cust-cand cust-lent-row">
      <span><b>{item.name}</b> <span className="cust-mark">в архиве</span><small>{item.projects.join(", ")}</small></span>
      <HandKey className="secondary small" disabled={busy} onPress={() => take(index)}>Это тот же</HandKey></div>)}</div>
    {error && <p className="tone-danger" role="alert">{error}</p>}
  </section></PageWindow>;
}
