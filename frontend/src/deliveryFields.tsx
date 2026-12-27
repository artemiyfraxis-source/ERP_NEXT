import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { CARRIERS, PICKUP_CARRIER } from "./carriers";
import { blankDelivery, OwnerLine, RecordChoice, UnlinkButton, usualDelivery, type Directory } from "./CustomerPicker";
import { phoneProblem, normalizePhone } from "./phone";
import type { RecordKind } from "./customersApi";
import { UPD_TYPES } from "./ShipmentData";
import "./deliveryFields.css";

/* Поля доставки: одни и те же вопросы, слова и порядок в окне отправки, «Доставке КБ», окне упаковки, данных отправки
   проекта и «Данных отправки» приёмки (INT-2, 10.12.2026): Организация · Получатель · Телефон · Адрес доставки ·
   Способ доставки · Перевозчик (только при «Доставка ТК») · Тип УПД. Ошибка — под самим полем. Сохранённое значение
   не проверяется, пока человек его не изменил: старые записи показываются как есть. */

export type DeliveryKey = "receiver" | "contact" | "phone" | "shipping_point" | "terms" | "carrier" | "upd_type";
export type DeliveryDraft = Record<DeliveryKey, string>;
export const DELIVERY_ORDER: DeliveryKey[] = ["receiver", "contact", "phone", "shipping_point", "terms", "carrier", "upd_type"];
export const DELIVERY_FIELD_LABELS: Record<DeliveryKey, string> = {
  receiver: "Организация", contact: "Получатель", phone: "Телефон", shipping_point: "Адрес доставки",
  terms: "Способ доставки", carrier: "Перевозчик", upd_type: "Тип УПД",
};
const PLACEHOLDERS: Partial<Record<DeliveryKey, string>> = { receiver: "как в документах", contact: "ФИО, кому передать груз" };
const DASH = "—";
const CARRIER_CHOICES = CARRIERS.filter((name) => name !== PICKUP_CARRIER);

/** Ошибки полей под ними: только у изменённого значения (`stored` — то, что лежит в базе). */
export function deliveryProblems(values: Partial<DeliveryDraft>, stored?: Partial<DeliveryDraft>): Partial<Record<DeliveryKey, string>> {
  const problems: Partial<Record<DeliveryKey, string>> = {};
  const phone = values.phone ?? "";
  if (phone.trim() && phone.trim() !== (stored?.phone ?? "").trim()) { const text = phoneProblem(phone); if (text) problems.phone = text; }
  return problems;
}
export const problemSummary = (problems: Partial<Record<DeliveryKey, string>>) => {
  const count = Object.keys(problems).length;
  return count ? `Не сохранено: исправьте ${count === 1 ? "1 поле" : `${count} полей`}` : "";
};

/** Поле, которое у КБ своё: чьё оно — у подписи, рядом «как в проекте». Вернули — поле показывает значение проекта и уйдёт при
 *  сохранении; пока не сохранили, своё можно оставить. */
export interface OwnField { mark: string; inherit: boolean; value: string; onToggle: () => void }

const Mark = ({ inherited = false }: { inherited?: boolean }) => <span className="delivery-mark">{inherited ? "как у проекта" : "из справочника"}</span>;

/* Самовывоз: адрес доставки скрыт во всех формах. Набранное остаётся в черновике (вернётся при смене способа до сохранения), но
   формы скрытого не шлют, а сервер его не хранит. */
export function DeliveryFields({ values, stored, onChange, readOnly = false, disabled = false, mixed, required, showDash = false, noUpd = false, updLocked, suffix = "", hide = [], className, onFieldBlur, hints, placeholders, unset = "не выбран", errors, own, directory }: {
  values: DeliveryDraft;
  stored?: Partial<DeliveryDraft>;
  /** Одно или несколько полей сразу (смена способа доставки меняет и перевозчика). `prefilled` — подставила сама форма. */
  onChange: (patch: Partial<DeliveryDraft>, prefilled?: boolean) => void;
  readOnly?: boolean;
  disabled?: boolean;
  /** Значения разные у выбранных КБ: вместо пустоты — «разные». */
  mixed?: Partial<Record<DeliveryKey, boolean>>;
  /** Поле пусто и нужно: подсветка. */
  required?: Partial<Record<DeliveryKey, boolean>>;
  /** У пустого поля — ссылка «нет данных» (ставит «—»: отправляем без них), у типа УПД — «без УПД». */
  showDash?: boolean;
  noUpd?: boolean;
  /** Тип УПД правится отдельно от шапки (после отгрузки УПД дополняют): по умолчанию — как всё остальное. */
  updLocked?: boolean;
  /** К подписям для чтения с экрана, когда форм несколько. */
  suffix?: string;
  hide?: DeliveryKey[];
  /** Поле потеряло фокус (окна, где поля сохраняются по одному). */
  onFieldBlur?: (key: DeliveryKey) => void;
  /** Подсказка рядом с подписью («из карточки проекта»). */
  hints?: Partial<Record<DeliveryKey, ReactNode>>;
  placeholders?: Partial<Record<DeliveryKey, string>>;
  /** Слово пустого выбора вместо «не выбран» («из карточки проекта»). */
  unset?: string;
  /** Отказ под полем, который знает окно («выберите ТК»). */
  errors?: Partial<Record<DeliveryKey, string>>;
  /** Поля, которые у КБ свои, а не из карточки проекта. */
  own?: Partial<Record<DeliveryKey, OwnField>>;
  /** Справочник заказчика (`useDirectory`): адрес и получатель выбираются из его записей. Без него — обычные поля. */
  directory?: Directory;
  className?: string;
}) {
  // Телефон записи справочника не проверяем: его меняют там.
  const problems = { ...deliveryProblems(directory?.ids.contact ? { ...values, phone: stored?.phone ?? "" } : values, stored), ...errors };
  const pickup = values.terms === "САМОВЫВОЗ";
  const carrierTrip = values.terms === "ДОСТАВКА ТК" || (!pickup && (Boolean(values.carrier.trim()) || Boolean(mixed?.terms || mixed?.carrier)));
  const inactive = disabled || readOnly;
  const set = (key: DeliveryKey, value: string) => onChange({ [key]: value });
  const id = useId();
  const dash = (key: DeliveryKey) => showDash && !inactive && !values[key].trim()
    ? <button type="button" className="link-button" title="Данных нет — отправляем без них" aria-label={`Нет данных: ${DELIVERY_FIELD_LABELS[key].toLowerCase()}`}
      onMouseDown={(event) => event.preventDefault()} onClick={() => set(key, DASH)}>нет данных</button> : null;
  // Ссылка у подписи стоит вне <label>: щелчок по подписи ведёт в поле, а не нажимает её.
  const owned = (key: DeliveryKey) => { const field = own?.[key]; return field && <><span className="delivery-mark own">{field.mark}</span>
    {!inactive && <button type="button" className="link-button" aria-label={`${DELIVERY_FIELD_LABELS[key]}: как в проекте${suffix}`} onClick={field.onToggle}>как в проекте</button>}</>; };
  /** Своё вернули проекту: значение проекта и путь назад. */
  const returned = (key: DeliveryKey, wide = false) => <div key={key} className={`delivery-field${wide ? " wide" : ""}`}>
    <span className="delivery-head"><span className="delivery-label">{DELIVERY_FIELD_LABELS[key]}</span><Mark inherited />
      <button type="button" className="link-button" disabled={inactive} aria-label={`${DELIVERY_FIELD_LABELS[key]}: оставить своё${suffix}`} onClick={own![key]!.onToggle}>оставить своё</button></span>
    <span className="delivery-record" role="group" aria-label={`${DELIVERY_FIELD_LABELS[key]}${suffix}`}><span>{own![key]!.value}</span></span></div>;
  const wrap = (key: DeliveryKey, control: ReactNode, wide = false, mark = false, act?: ReactNode) => own?.[key]?.inherit ? returned(key, wide)
    : <div key={key} className={`delivery-field${wide ? " wide" : ""}${required?.[key] ? " need" : ""}`}>
    <span className="delivery-head"><label className="delivery-label" htmlFor={`${id}-${key}`}>{DELIVERY_FIELD_LABELS[key]}{hints?.[key]}</label>{mark && <Mark />}{owned(key)}{act}</span>{control}
    {problems[key] && <span className="field-error" role="alert">{problems[key]}</span>}
  </div>;
  const plain = (key: "receiver" | "contact" | "phone" | "shipping_point", onFocus?: () => void) => {
    const label = DELIVERY_FIELD_LABELS[key];
    return <span className="delivery-input">
      <input id={`${id}-${key}`} aria-label={`${label}${suffix}`} type={key === "phone" ? "tel" : "text"} autoComplete="off" value={values[key]} readOnly={readOnly} disabled={disabled}
        aria-invalid={problems[key] ? true : undefined} placeholder={mixed?.[key] && !values[key] ? "разные" : readOnly || disabled ? "" : placeholders?.[key] ?? PLACEHOLDERS[key]}
        onFocus={onFocus} onChange={inactive ? undefined : (event) => set(key, event.target.value)}
        onBlur={inactive ? undefined : (event) => { if (key === "phone") { const next = normalizePhone(event.target.value); if (next !== values.phone) set("phone", next); } onFieldBlur?.(key); }} /></span>;
  };
  const text = (key: "receiver" | "contact" | "phone" | "shipping_point", wide = false, mark = false) => wrap(key, plain(key), wide, mark, dash(key));
  const visible = (key: DeliveryKey) => !hide.includes(key);
  const active = Boolean(directory) && !inactive && !pickup;
  // «Ввести другой…», «×» и курсор, поставленный в поле раньше ответа справочника, оставляют обычное поле.
  const [typing, setTyping] = useState({ address: false, contact: false });
  const box = useRef<HTMLDivElement>(null);
  const toText = (kind: RecordKind) => {
    setTyping((now) => ({ ...now, [kind]: true }));
    requestAnimationFrame(() => box.current?.querySelector<HTMLInputElement>(`[data-kind="${kind}"] input`)?.focus());
  };
  const record = (key: "contact" | "shipping_point", kind: RecordKind, wide = false) => {
    const label = DELIVERY_FIELD_LABELS[key];
    const chosen = directory?.ids[kind];
    if (own?.[key]?.inherit) return returned(key, wide);
    if (!directory || !active) return text(key, wide, Boolean(chosen) && !pickup);
    const options = directory.options(kind).length > 0;
    const inherited = directory.inherited(kind);
    const pick = (item: Parameters<Directory["pick"]>[1]) => { setTyping((now) => ({ ...now, [kind]: false })); onChange(directory.pick(kind, item, values)); };
    const choice = (caption: ReactNode, className: string, name: string) => <RecordChoice kind={kind} directory={directory} caption={caption} className={className} label={`${name}${suffix}`} onPick={pick}
      onOther={() => { if (chosen) directory.unlink(kind); toText(kind); }} />;
    const shell = (control: ReactNode, mark: boolean, act?: ReactNode) => <div key={key} data-kind={kind} className={`delivery-field${wide ? " wide" : ""}${required?.[key] ? " need" : ""}`}>
      <span className="delivery-head"><span className="delivery-label">{label}{hints?.[key]}</span>{mark && <Mark inherited={inherited} />}{owned(key)}{act}</span>{control}</div>;
    if (chosen) return shell(<span className="delivery-record" role="group" aria-label={`${label}${suffix}`}><span>{values[key]}</span>
      {options && choice("▾", "delivery-more", `${label}: выбрать другую запись`)}
      {!inherited && <UnlinkButton label={`${label}: отвязать от справочника${suffix}`} onUnlink={() => { directory.unlink(kind); toText(kind); }} />}</span>, true);
    if (options && !values[key].trim() && !typing[kind]) return shell(choice(mixed?.[key] ? "разные — выбрать из справочника" : "Выбрать из справочника", "delivery-pick", label), false, dash(key));
    return shell(plain(key, () => setTyping((now) => ({ ...now, [kind]: true }))), false, <>{dash(key)}{options && choice("Выбрать ▾", "link-button", `${label}: выбрать из справочника`)}</>);
  };
  // Способ доставки и ТК заказчика — только в пустую форму и один раз: стёртое руками само не возвращается.
  const usual = active && directory?.prefill && directory.owner?.customer ? usualDelivery(directory.owner.customer) : null;
  const filled = useRef(false);
  const empty = !mixed && blankDelivery(values, directory?.owner ?? null);
  useEffect(() => {
    if (!usual || filled.current) return;
    filled.current = true;
    if (empty) onChange(usual, true);
  }, [Boolean(usual)]); // eslint-disable-line react-hooks/exhaustive-deps -- решает момент, когда справочник ответил
  const changeTerms = (terms: string) => onChange({
    terms, carrier: terms === "САМОВЫВОЗ" ? PICKUP_CARRIER : values.carrier === PICKUP_CARRIER ? "" : values.carrier,
  });
  const legacyCarrier = values.carrier && values.carrier !== PICKUP_CARRIER && !(CARRIER_CHOICES as readonly string[]).includes(values.carrier) ? values.carrier : "";
  const typeLabel = DELIVERY_FIELD_LABELS.upd_type;

  const phoneOfRecord = Boolean(directory?.ids.contact) && !pickup && !own?.contact?.inherit;
  return <div ref={box} className={`delivery-fields${className ? ` ${className}` : ""}`}>
    {active && directory && <OwnerLine directory={directory} />}
    {visible("receiver") && text("receiver")}
    {visible("contact") && record("contact", "contact")}
    {visible("phone") && (phoneOfRecord && active
      ? <div key="phone" className="delivery-field"><span className="delivery-head"><span className="delivery-label">{DELIVERY_FIELD_LABELS.phone}</span><Mark inherited={directory!.inherited("contact")} />{owned("phone")}</span>
        <span className="delivery-record" role="group" aria-label={`${DELIVERY_FIELD_LABELS.phone}${suffix}`}><span>{values.phone || "—"}</span></span></div>
      : text("phone", false, phoneOfRecord))}
    {visible("shipping_point") && !pickup && record("shipping_point", "address", true)}
    {visible("terms") && wrap("terms", <select id={`${id}-terms`} aria-label={`${DELIVERY_FIELD_LABELS.terms}${suffix}`} value={values.terms} disabled={inactive} onChange={(event) => changeTerms(event.target.value)}>
      <option value="">{mixed?.terms && !values.terms ? "разные" : unset}</option>
      <option value="САМОВЫВОЗ">Самовывоз</option><option value="ДОСТАВКА ТК">Доставка ТК</option></select>)}
    {visible("carrier") && carrierTrip && wrap("carrier", <select id={`${id}-carrier`} aria-label={`${DELIVERY_FIELD_LABELS.carrier}${suffix}`} value={values.carrier} disabled={inactive} onChange={(event) => set("carrier", event.target.value)}>
      <option value="">{mixed?.carrier && !values.carrier ? "разные" : unset}</option>
      {CARRIER_CHOICES.map((name) => <option key={name} value={name}>{name}</option>)}
      {legacyCarrier && <option value={legacyCarrier}>{legacyCarrier} (прежнее)</option>}</select>)}
    {visible("upd_type") && wrap("upd_type",
      <select id={`${id}-upd_type`} aria-label={`${typeLabel}${suffix}`} value={values.upd_type} disabled={updLocked ?? inactive} onChange={(event) => set("upd_type", event.target.value)}>
        <option value="">{mixed?.upd_type && !values.upd_type ? "разные" : unset}</option>
        {UPD_TYPES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        {noUpd && <option value="БЕЗ УПД">Без УПД</option>}</select>, false, false,
      showDash && !(updLocked ?? inactive) && !values.upd_type && <button type="button" className="link-button" title="УПД нет — отправляем без него"
        onMouseDown={(event) => event.preventDefault()} onClick={() => set("upd_type", "БЕЗ УПД")}>без УПД</button>)}
  </div>;
}
