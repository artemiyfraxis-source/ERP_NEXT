import { useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from "react";
import {
  contactText, isPickupText, recordText, valueText, type Customer, type CustomerValue, type Fields, type SortDecision, type ValueDecision,
} from "./customersApi";

/* Разбор накопленного (27.12.2026): у каждого значения — решение, предложенное ERP или поправленное человеком; записываются все одним
   сохранением. Здесь — только расчёт «что будет» и переключатель; окна и команды — в карточке (CustomerCard). */

/** Поправка человека. `target` — запись справочника или значение, которое добавят этим же сохранением; `fields` — исправленное перед добавлением. */
export interface Choice { decision: ValueDecision | null; target?: string; fields?: Record<string, string> }
export type Choices = Record<string, Choice>;
/** Строка разбора: решение и слова «Что будет». `ask` — решения нет, решает человек. */
export interface Row { value: CustomerValue; decision: ValueDecision | null; target: string; fields?: Record<string, string>; main: boolean; ask: boolean; will: string }

const KIND_ORDER = { address: 0, contact: 1, carrier: 2 };
const sameText = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase();
const recordsOf = (customer: Customer, value: CustomerValue) => value.kind === "carrier" ? [] : (value.kind === "address" ? customer.address_records : customer.contact_records).filter((item) => !item.archived_at);
/** Текст, с которым значение станет записью. */
export const newText = (value: CustomerValue, fields?: Record<string, string>) => value.kind === "contact"
  ? contactText({ person: fields?.person ?? value.value, phone: fields?.phone ?? value.extra }) : fields?.text ?? value.value;

export function sortingRows(customer: Customer, choices: Choices): Row[] {
  const values = [...customer.unsorted].sort((a, b) => KIND_ORDER[a.kind] - KIND_ORDER[b.kind]);
  const picked = new Map(values.map((value) => {
    const { proposal } = value;
    return [value.id, choices[value.id] ?? { decision: proposal?.decision ?? null, target: proposal?.record_id ?? proposal?.value_id ?? undefined }];
  }));
  const added = values.filter((value) => picked.get(value.id)!.decision === "added");
  const hasMain = { address: customer.address_records.some((item) => item.main), contact: customer.contact_records.some((item) => item.main), carrier: true };
  const carrier = customer.default_carrier || added.find((value) => value.kind === "carrier")?.value || "";
  return values.map((value) => {
    const choice = picked.get(value.id)!;
    const own = !(value.id in choices);
    const why = own ? value.proposal?.why ?? "" : "";
    const target = choice.decision !== "same" ? "" : recordsOf(customer, value).some((item) => item.id === choice.target) ? choice.target!
      : added.some((item) => item.id === choice.target && item.id !== value.id && item.kind === value.kind) ? choice.target! : "";
    const decision = choice.decision === "same" && !target ? null : choice.decision;
    const main = decision === "added" && !hasMain[value.kind] && added.find((item) => item.kind === value.kind) === value;
    const near = own && !decision ? value.proposal : null;
    const like = near?.record_id ? recordText(customer, near.record_id) : near?.value_id ? newText(values.find((item) => item.id === near.value_id) ?? value) : "";
    const targetValue = added.find((item) => item.id === target);
    const will = decision === null ? choice.decision === "same" ? "Решите сами: запись, к которой его отнесли, не добавляется" : why ? `Решите сами: ${why}${like ? ` — ${like}` : ""}` : own && !value.proposal ? "Выберите решение" : "Останется неразобранным"
      : decision === "same" ? [targetValue ? newText(targetValue, picked.get(target)!.fields) : recordText(customer, target), why].filter(Boolean).join(" — ")
        : decision === "hidden" ? why || (value.kind === "carrier" && carrier && !sameText(carrier, value.value) ? `ТК по умолчанию — ${carrier}` : "больше не предлагается")
          : value.kind === "carrier" ? customer.default_carrier ? "уже ТК по умолчанию" : "станет ТК по умолчанию"
            : [choice.fields && `исправлено: ${newText(value, choice.fields)}`, main && "станет основным"].filter(Boolean).join(", ");
    return { value, decision, target, fields: decision === "added" ? choice.fields : undefined, main, ask: decision === null, will };
  });
}

/** Тело сохранения: неразобранное без решения не уходит и остаётся как было. */
export const decisionsOf = (customer: Customer, rows: Row[]): SortDecision[] => rows.flatMap(({ value, decision, target, fields, main }) => {
  if (!decision) return [];
  const base = { value_id: value.id, version: value.version, decision };
  if (decision === "same") return [{ ...base, ...(recordsOf(customer, value).some((item) => item.id === target) ? { record_id: target } : { as_value: target }) }];
  if (decision === "hidden" || value.kind === "carrier" || !(main || fields)) return [base];
  const { address_id: place, ...rest } = fields ?? {};
  const sent: Fields = { ...rest, ...(place === undefined ? {} : { address_id: place || null }), ...(main ? { main: true } : {}) };
  return [{ ...base, [value.kind]: sent }];
});

/** К чему значение можно отнести: записи справочника и то, что этим сохранением добавят. */
export const targetsOf = (customer: Customer, rows: Row[], value: CustomerValue) => [
  ...recordsOf(customer, value).map((item) => ({ id: item.id, text: recordText(customer, item.id) })),
  ...rows.filter((row) => row.decision === "added" && row.value.kind === value.kind && row.value.id !== value.id).map((row) => ({ id: row.value.id, text: newText(row.value, row.fields) })),
];

/** ТК по умолчанию одна: выбрали её — остальные убираются. */
export function withChoice(customer: Customer, choices: Choices, value: CustomerValue, choice: Choice): Choices {
  const next = { ...choices, [value.id]: choice };
  if (value.kind === "carrier" && choice.decision === "added") for (const other of customer.unsorted) {
    if (other.kind === "carrier" && other.id !== value.id && !sameText(other.value, value.value)) next[other.id] = { decision: "hidden" };
  }
  return next;
}

/** Почему решение недоступно; пусто — доступно. */
export function refusalOf(customer: Customer, rows: Row[], value: CustomerValue, decision: ValueDecision): string {
  if (decision === "hidden") return "";
  if (isPickupText(value.value)) return `Самовывоз — способ доставки, не ${{ address: "адрес", contact: "получатель", carrier: "ТК" }[value.kind]}`;
  if (decision === "same") return targetsOf(customer, rows, value).length ? "" : "В справочнике ещё не с чем сравнить";
  if (value.kind !== "carrier") return "";
  if (customer.default_terms === "САМОВЫВОЗ") return "Заказчик забирает сам: ТК не нужна";
  return customer.default_carrier && !sameText(customer.default_carrier, value.value) ? `По умолчанию уже ${customer.default_carrier}: смена — в «Изменить…»` : "";
}

/** Выбор одного из нескольких кнопками: стрелки ведут фокус, нажимают Enter, пробел или щелчок. Кнопки, а не поля: скан окно отсюда не примет. */
export function Segments<T extends string>({ label, value, options, disabled, className = "cust-dec", onPick }: {
  label: string; value: T | null; options: Array<{ key: T; text: ReactNode; refusal?: string }>; disabled?: boolean; className?: string; onPick: (key: T) => void;
}) {
  const open = options.filter((item) => !item.refusal);
  const stop = open.find((item) => item.key === value)?.key ?? open[0]?.key;
  const move = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const buttons = [...event.currentTarget.querySelectorAll<HTMLButtonElement>("button:not(:disabled)")];
    buttons[(buttons.indexOf(document.activeElement as HTMLButtonElement) + step + buttons.length) % buttons.length]?.focus();
  };
  return <div className={className} role="radiogroup" aria-label={label} onKeyDown={move}>
    {options.map((item) => <button key={item.key} type="button" role="radio" aria-checked={item.key === value} tabIndex={item.key === stop ? 0 : -1} className={item.key === value ? "on" : ""}
      disabled={disabled || Boolean(item.refusal)} title={item.refusal || undefined} onClick={() => onPick(item.key)}>{item.text}</button>)}
  </div>;
}

/** Кто станет основным вместо убираемого в архив — часть вопроса; первый выбран сразу. */
export function NextMain({ options, onPick }: { options: Array<{ id: string; text: string }>; onPick: (id: string) => void }) {
  const [picked, setPicked] = useState(options[0].id);
  return <div className="cust-next-main"><b>Основным станет</b>
    <Segments label="Основным станет" className="cust-heirs" value={picked} options={options.map((item) => ({ key: item.id, text: item.text }))} onPick={(id) => { setPicked(id); onPick(id); }} /></div>;
}

export const wordsOf = (value: CustomerValue): Array<{ key: ValueDecision; text: string }> => value.kind === "carrier"
  ? [{ key: "added", text: "По умолчанию" }, { key: "hidden", text: "Убрать" }] : [{ key: "added", text: "Добавить" }, { key: "same", text: "То же, что" }, { key: "hidden", text: "Убрать" }];
/** Отказ называет значение первым: «Берёзкин Олег, уточнить»: … — чья это строка. */
export const refusedValue = (customer: Customer, text: string) => customer.unsorted.find((value) => text.startsWith(`«${valueText(value)}»`));
