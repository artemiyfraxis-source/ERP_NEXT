import { useEffect, useState } from "react";
import type { mainRecords } from "./CustomerPicker";
import { contactText } from "./customersApi";
import { shippingApi, type AddresseeSuggestion as Suggestion } from "./api";
import { formatDay } from "./format";

/* «Как в 533К.12 (ООО «МЕГАТРОН»): адрес, получатель, ТК — Подставить» (владелец 01.12.2026): у проекта с пустой карточкой
   доставки предлагаются прошлые данные того же заказчика. Сам ничего не сохраняет: «Подставить» кладёт значения в поля
   окна, дальше их можно поправить и сохранить обычной кнопкой. */

const sentence = (item: Suggestion) => {
  const card = item.addressee;
  const parts = [
    card.shipping_point && `адрес ${card.shipping_point}`, card.contact && `получатель ${card.contact}${card.phone ? `, ${card.phone}` : ""}`,
    card.carrier && `ТК ${card.carrier}`, card.receiver && !card.shipping_point && !card.contact && `организация ${card.receiver}`,
  ].filter(Boolean);
  return parts.join(" · ");
};

const lead = (item: Suggestion) => item.source === "directory"
  ? `Как у ${item.customer} (чаще всего${item.project ? `, последний проект ${item.project}` : ""})`
  : `Как в ${item.project} (${item.customer}${item.updated_at ? `, ${formatDay(item.updated_at.slice(0, 10))}` : ""})`;

export function AddresseeSuggestion({ project, customer, active, apply, main = null, applyMain }: {
  project: string; customer?: string; /** Карточка пуста и её можно править. */ active: boolean; apply: (card: Suggestion["addressee"]) => void;
  /** Основные записи справочника заказчика: есть они — предлагаются они, а не текст прошлых отправок. */
  main?: ReturnType<typeof mainRecords>; applyMain?: () => void;
}) {
  const [items, setItems] = useState<Suggestion[]>([]);
  const [more, setMore] = useState(false);
  useEffect(() => {
    if (!active || main) { setItems([]); return; }
    let live = true;
    shippingApi.addresseeSuggestions(project, customer).then((found) => { if (live) setItems(found); }).catch(() => { if (live) setItems([]); });
    return () => { live = false; };
  }, [project, customer, active, Boolean(main)]); // eslint-disable-line react-hooks/exhaustive-deps -- важно, есть ли записи, а не какие
  if (active && main && applyMain) return <div className="dispatch-suggest" role="region" aria-label="Данные доставки того же заказчика">
    <span className="dispatch-suggest-text"><strong>Основное в справочнике:</strong> {[main.address && `адрес ${main.address.text}`, main.contact && `получатель ${contactText(main.contact)}`].filter(Boolean).join(" · ")}</span>
    <button type="button" className="secondary small" onClick={applyMain}>Подставить</button>
  </div>;
  if (!active || !items.length) return null;
  const [first, ...rest] = items;
  return <div className="dispatch-suggest" role="region" aria-label="Данные доставки того же заказчика">
    <span className="dispatch-suggest-text"><strong>{lead(first)}:</strong> {sentence(first) || "без адреса"}</span>
    <button type="button" className="secondary small" onClick={() => apply(first.addressee)}>Подставить</button>
    {rest.length > 0 && <button type="button" className="link-button" aria-expanded={more} onClick={() => setMore(!more)}>
      {more ? "Скрыть другие" : `Другие варианты (${rest.length})`}</button>}
    {more && <ul className="dispatch-suggest-more">{rest.map((item) => <li key={`${item.source}:${item.project}`}>
      <span className="dispatch-suggest-text"><strong>{lead(item)}:</strong> {sentence(item)}</span>
      <button type="button" className="secondary small" aria-label={`Подставить из ${item.project}`} onClick={() => apply(item.addressee)}>Подставить</button>
    </li>)}</ul>}
  </div>;
}
