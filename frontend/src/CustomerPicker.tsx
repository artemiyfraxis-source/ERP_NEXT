import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { customersApi, type Customer, type CustomerAddress, type CustomerContact, type ProjectCustomer, type RecordKind } from "./customersApi";
import { ApiError, type ItemAddressee } from "./api";
import type { DeliveryDraft } from "./deliveryFields";
import { SCAN_PAUSE_MS, ScanReader } from "./scanKeys";

/* Адрес и получатель доставки — из справочника заказчика (владелец 25.12.2026: «этот справочник должен быть головой»). Выбрали
   запись — форма показывает её текст и отправляет ссылку на неё; вписать своё можно по-прежнему. Ссылка уходит, только когда
   человек её выбрал или снял в этой форме: присланная обратно прежняя была бы новым выбором. */

export const ID_KEYS = { address: "address_id", contact: "contact_id" } as const;
export type RecordIds = { address_id?: string | null; contact_id?: string | null };
type Option = CustomerAddress | CustomerContact;

export interface Directory {
  /** null — ещё не ответили или сервер справочника не знает: поля как без него. */
  owner: ProjectCustomer | null;
  ids: { address: string | null; contact: string | null };
  options: (kind: RecordKind) => Option[];
  /** Текст записи — в поля формы; организация — грузополучатель адреса, только пока она пуста. */
  pick: (kind: RecordKind, record: Option, values: DeliveryDraft) => Partial<DeliveryDraft>;
  unlink: (kind: RecordKind) => void;
  /** Что отправить: только выбранное или снятое здесь. При самовывозе адреса нет, а получатель — просто текст. */
  changes: (pickup: boolean) => RecordIds;
  /** Для нового документа: показанные записи — и выбранные, и пришедшие из карточки проекта, пока они действуют. */
  shown: (pickup: boolean) => RecordIds;
  /** Справочник ответил (или не ответит): вид полей больше не сменится. */
  ready: boolean;
  /** Форма сохранена или перечитана: выбор уже на сервере. */
  reset: () => void;
  /** Способ доставки и ТК заказчика ставить в пустую форму. */
  prefill: boolean;
  /** Запись стоит не у самой КБ, а у карточки проекта: снять её здесь нельзя, можно выбрать или вписать своё. */
  inherited: (kind: RecordKind) => boolean;
  reload: () => void;
  /** Сервер отказал в сохранении: отказ 422 мог быть про запись — список перечитывается, ушедшая из него запись больше не выбрана. */
  refused: (reason: unknown) => void;
}

const NONE = { address: false, contact: false };
const live = <T extends Option>(rows: T[]) => rows.filter((item) => !item.archived_at).sort((a, b) => Number(b.main) - Number(a.main));

export function useDirectory({ project, name = "", stored, enabled = true, prefill = true, inherited = NONE }: {
  project: string; name?: string; stored?: RecordIds | null; enabled?: boolean; prefill?: boolean; inherited?: { address: boolean; contact: boolean };
}): Directory {
  const [owner, setOwner] = useState<ProjectCustomer | null>(null);
  const [touched, setTouched] = useState<RecordIds>({});
  const [attempt, setAttempt] = useState(0);
  const [ready, setReady] = useState(false);
  useEffect(() => { setOwner(null); setTouched({}); setReady(false); }, [project, name]);
  useEffect(() => {
    if (!enabled || (!project && !name)) return;
    let current = true;
    customersApi.ofProject(project, name).then((found) => {
      if (!current) return;
      setOwner(found);
      if (found) setTouched((before) => Object.fromEntries(Object.entries(before).map(([key, id]) => [key,
        id && !live<Option>((key === ID_KEYS.address ? found.customer?.address_records : found.customer?.contact_records) ?? []).some((item) => item.id === id) ? null : id])));
    }).catch(() => undefined)  // не ответили — поля как без справочника
      .finally(() => { if (current) setReady(true); });
    return () => { current = false; };
  }, [project, name, enabled, attempt]);
  const was = { address: stored?.address_id ?? null, contact: stored?.contact_id ?? null };
  const now = (kind: RecordKind) => { const value = touched[ID_KEYS[kind]]; return value === undefined ? was[kind] : value; };
  const ids = { address: now("address"), contact: now("contact") };
  const customer = owner?.customer ?? null;
  const offered = (kind: RecordKind) => Boolean(customer) && live<Option>(kind === "address" ? customer!.address_records : customer!.contact_records).some((item) => item.id === ids[kind]);
  return {
    owner, ids, prefill, ready,
    options: (kind) => {
      if (!customer) return [];
      if (kind === "address") return live(customer.address_records);
      const here = (item: CustomerContact) => Number(Boolean(ids.address) && item.address_id === ids.address);
      return live(customer.contact_records).sort((a, b) => here(b) - here(a));
    },
    pick: (kind, record, values) => {
      setTouched((before) => ({ ...before, [ID_KEYS[kind]]: record.id }));
      if (kind === "contact") { const { person, phone } = record as CustomerContact; return { contact: person, phone }; }
      const { text, consignee } = record as CustomerAddress;
      return { shipping_point: text, ...(consignee && !values.receiver.trim() ? { receiver: consignee } : {}) };
    },
    unlink: (kind) => setTouched((before) => ({ ...before, [ID_KEYS[kind]]: null })),
    inherited: (kind) => inherited[kind] && ids[kind] === was[kind],
    // Чужую ссылку null не снимет — КБ перекрывает её своим текстом.
    changes: (pickup) => pickup ? {} : Object.fromEntries((["address", "contact"] as const).filter((kind) => ids[kind] !== was[kind] && (ids[kind] || !inherited[kind])).map((kind) => [ID_KEYS[kind], ids[kind]])),
    shown: (pickup) => pickup ? {} : Object.fromEntries((["address", "contact"] as const).filter(offered).map((kind) => [ID_KEYS[kind], ids[kind]])),
    reset: () => setTouched({}),
    reload: () => setAttempt((count) => count + 1),
    refused: (reason) => {
      let cause = reason;
      while (cause instanceof Error && !(cause instanceof ApiError) && cause.cause) cause = cause.cause;
      if (cause instanceof ApiError && cause.status === 422) setAttempt((count) => count + 1);
    },
  };
}

/** Тело запроса: у выбранной записи уходит ссылка, а не её текст — текст сервер берёт из справочника сам. */
export function withRecords<T extends Record<string, unknown>>(fields: T, changes: RecordIds): T & RecordIds {
  const result: Record<string, unknown> = { ...fields, ...changes };
  if (changes.address_id) delete result.shipping_point;
  if (changes.contact_id) { delete result.contact; delete result.phone; }
  return result as T & RecordIds;
}

/** Запись, общая у выбранных КБ; у разных — разный и текст, ссылки нет. */
export function commonRecords(items: ItemAddressee[]): RecordIds {
  const one = (key: "address_id" | "contact_id") => {
    const first = items[0]?.effective_records?.[key] ?? null;
    return items.every((item) => (item.effective_records?.[key] ?? null) === first) ? first : null;
  };
  return { address_id: one("address_id"), contact_id: one("contact_id") };
}

/** Чьи это записи: хоть у одной КБ — карточки проекта, значит, снять их здесь нельзя. */
export function inheritedRecords(items: ItemAddressee[]) {
  const from = (field: "shipping_point" | "contact") => items.some((item) => item.provenance?.[field] === "project");
  return { address: from("shipping_point"), contact: from("contact") };
}

/** Основные адрес и получатель заказчика — одной подстановкой в пустую форму. */
export function mainRecords(directory: Directory): { address?: CustomerAddress; contact?: CustomerContact; name: string } | null {
  const main = <T extends Option>(rows: T[]) => rows.find((item) => item.main);
  const address = main(directory.options("address") as CustomerAddress[]), contact = main(directory.options("contact") as CustomerContact[]);
  return address || contact ? { address, contact, name: directory.owner?.customer?.name ?? "" } : null;
}

/** Enter, Tab и пробел в конце скана кнопок здесь не нажимают (`scanKeys`): выбрать запись может только рука. */
function useHandOnly() {
  const [keys] = useState(() => new ScanReader());
  return (event: KeyboardEvent): boolean => {
    const key = keys.read(event.nativeEvent);
    if (!key?.end || !(key.typed || key.sinceEnd <= SCAN_PAUSE_MS)) return false;
    keys.take(event.nativeEvent);
    event.preventDefault();
    return true;
  };
}

const NOUNS = { address: { other: "Ввести другой адрес…", list: "Адреса заказчика" }, contact: { other: "Ввести другого получателя…", list: "Получатели заказчика" } };
const small = (kind: RecordKind, item: Option, address: string | null) => (kind === "address"
  ? [item.main && "основной", (item as CustomerAddress).consignee && `принимает ${(item as CustomerAddress).consignee}`, (item as CustomerAddress).comment]
  : [(item as CustomerContact).phone || "без телефона", address && (item as CustomerContact).address_id === address && "для этого адреса", item.main && "основной"]).filter(Boolean).join(" · ");

/** Кнопка со списком записей: стрелки и Enter выбирают, Esc закрывает, последней стоит «Ввести другой…». */
export function RecordChoice({ kind, directory, label, caption, className, onPick, onOther }: {
  kind: RecordKind; directory: Directory; label: string; caption: ReactNode; className: string; onPick: (record: Option) => void; onOther: () => void;
}) {
  const options = directory.options(kind);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const root = useRef<HTMLSpanElement>(null);
  const id = useId();
  const scanned = useHandOnly();
  useEffect(() => {
    if (!open) return;
    const away = (event: Event) => { if (!root.current?.contains(event.target as Node)) setOpen(false); };
    document.addEventListener("pointerdown", away);
    document.addEventListener("focusin", away);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("focusin", away); };
  }, [open]);
  useEffect(() => { if (open) document.getElementById(id)?.scrollIntoView?.({ block: "nearest" }); }, [open, id]);  // список у нижнего края окна виден целиком
  useEffect(() => { if (open) document.getElementById(`${id}-${active}`)?.scrollIntoView?.({ block: "nearest" }); }, [open, active, id]);
  const show = () => { setActive(Math.max(0, options.findIndex((item) => item.id === directory.ids[kind]))); setOpen(true); };
  const choose = (index: number) => { setOpen(false); if (index < options.length) onPick(options[index]); else onOther(); };
  return <span className="delivery-choice" ref={root}>
    <button type="button" role="combobox" className={className} aria-label={label} aria-haspopup="listbox" aria-expanded={open} aria-controls={open ? id : undefined}
      aria-activedescendant={open ? `${id}-${active}` : undefined} onClick={() => (open ? setOpen(false) : show())}
      onKeyDown={(event) => {
        if (scanned(event)) return;
        const step = event.key === "ArrowDown" ? 1 : event.key === "ArrowUp" ? -1 : 0;
        if (step) { event.preventDefault(); if (!open) show(); else setActive((at) => (at + step + options.length + 1) % (options.length + 1)); return; }
        if (!open) return;
        if (event.key === "Enter" || event.key === " ") { event.preventDefault(); choose(active); }
        else if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); setOpen(false); }
        else if (event.key === "Tab") setOpen(false);
      }}>{caption}</button>
    {/* Нажатие мышью не уводит фокус с кнопки: иначе список закрывается раньше, чем щелчок дойдёт до строки. */}
    {open && <ul className="delivery-options" role="listbox" id={id} aria-label={NOUNS[kind].list} onMouseDown={(event) => event.preventDefault()}>
      {options.map((item, index) => { const note = small(kind, item, directory.ids.address); return <li key={item.id} id={`${id}-${index}`} role="option" aria-selected={index === active}
        onPointerMove={() => setActive(index)} onClick={() => choose(index)}>{kind === "address" ? (item as CustomerAddress).text : (item as CustomerContact).person}{note && <small>{note}</small>}</li>; })}
      <li id={`${id}-${options.length}`} role="option" className="other" aria-selected={active === options.length} onPointerMove={() => setActive(options.length)} onClick={() => choose(options.length)}>{NOUNS[kind].other}</li>
    </ul>}
  </span>;
}

/** «×» у выбранной записи: текст остаётся, ссылка на справочник снимается. */
export function UnlinkButton({ label, onUnlink }: { label: string; onUnlink: () => void }) {
  const scanned = useHandOnly();
  return <button type="button" aria-label={label} title="Отвязать от справочника: текст останется" onKeyDown={scanned} onClick={onUnlink}>×</button>;
}

const REASONS: Record<string, [string, string]> = {
  ambiguous: ["Заказчик подходит нескольким в справочнике", "разобрать"], archived: ["Заказчик в архиве справочника", "вернуть"],
  other_inn: ["У заказчика в справочнике не записан этот ИНН", "разобрать"],
};

/** Чей справочник предлагается — или почему его нет. Ссылка в новой вкладке: набранное в форме остаётся, а вернулись — записи перечитаны. */
export function OwnerLine({ directory }: { directory: Directory }) {
  const { owner, reload } = directory;
  const left = useRef(false);
  useEffect(() => {
    const back = () => { if (left.current && document.visibilityState !== "hidden") { left.current = false; reload(); } };
    window.addEventListener("focus", back);
    return () => window.removeEventListener("focus", back);
  });
  if (!owner || (!owner.customer && !owner.name)) return null;
  const link = (params: Record<string, string>, text: string) => <a href={`?${new URLSearchParams({ section: "customers", ...params })}`} target="_blank" rel="noreferrer" onClick={() => { left.current = true; }}>{text}</a>;
  const { customer } = owner;
  if (customer) {
    const missing = [!directory.options("address").length && "адресов", !directory.options("contact").length && "получателей"].filter(Boolean).join(" и ");
    return <p className="delivery-owner">Заказчик в справочнике: {customer.name}{missing && `, ${missing} у него нет`} — {link({ customer: customer.id }, missing ? "добавить в справочнике" : "изменить в справочнике")}</p>;
  }
  const [text, action] = REASONS[owner.reason ?? ""] ?? ["Заказчика нет в справочнике", "завести"];
  return <p className="delivery-owner">{text}: {owner.name} — {link({ filter: "names", q: owner.name }, action)}</p>;
}

/** Доставку ещё никто не вносил: название заказчика вместо организации сервер подставляет сам. */
export function blankDelivery(values: Partial<Record<keyof DeliveryDraft, string | null>>, owner: ProjectCustomer | null): boolean {
  const receiver = (values.receiver ?? "").trim();
  return (!receiver || receiver === owner?.name || receiver === owner?.customer?.name)
    && (["contact", "phone", "shipping_point", "terms", "carrier"] as const).every((key) => !(values[key] ?? "").trim());
}

/** Способ доставки и ТК, с которыми заказчик обычно работает. ТК без способа — это «Доставка ТК». */
export function usualDelivery(customer: Customer): Partial<DeliveryDraft> | null {
  const terms = customer.default_terms ?? (customer.default_carrier ? "ДОСТАВКА ТК" : "");
  return terms ? { terms, carrier: terms === "САМОВЫВОЗ" ? "Самовывоз" : customer.default_carrier } : null;
}
