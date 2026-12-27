import { useState, type ReactNode } from "react";
import { dayOf, PlaceLink } from "./CustomerCard";
import { innInName, isPickupText, type Customer, type LooseName } from "./customersApi";
import { DataTable, type DataColumn } from "./DataTable";
import { urlParam } from "./navigation";
import { HandKey } from "./VnaHandKey";

/* «Названия без заказчика» (владелец 25.12.2026: справочник — голова): так написано на проектах и отправках, а действующего
   заказчика за этим нет. Менеджер решает каждое одним шагом; действий, которым сервер заведомо откажет, в строке нет. */

export interface NameWays { create: boolean; same: boolean; inn: boolean; restore: string | null; card: string | null }

/** Чем решается название. «Подходит нескольким» — ничем: тёзок различает только ИНН в тексте; остальное решает сервер своими словами. */
export function waysOf(item: LooseName, customers: Customer[]): NameWays {
  const none: NameWays = { create: false, same: false, inn: false, restore: null, card: null };
  if (isPickupText(item.name) || item.reason === "ambiguous") return none;
  // ИНН в тексте: «это тот же» сервер не примет, пока этот ИНН не записан у заказчика, — вместо отказа ведём в карточку, где его вписывают.
  const inn = innInName(item.name);
  const way = { ...none, same: !inn, inn: Boolean(inn) };
  if (item.reason !== "archived") return { ...way, create: true };
  // В архиве — вернуть, а не заводить второго; архивных несколько — каждый возвращается из своей карточки («Похожие»).
  if (item.candidates.length !== 1) return way;
  const [{ id }] = item.candidates;
  // Вернуть и сразу отнести можно, только если ИНН из текста у него и записан; иначе — в карточку: вернуть и вписать.
  return !inn || customers.find((row) => row.id === id)?.inn === inn ? { ...way, restore: id } : { ...way, card: id };
}

const REASONS: Record<string, string> = { archived: "заказчик в архиве", other_inn: "у заказчика с таким названием не записан этот ИНН — впишите ИНН в его карточке" };
/** Почему за названием никого нет и что с этим делать. Незнакомая причина — «нет в справочнике». */
export function reasonText(item: LooseName, customers: Customer[]): string {
  if (isPickupText(item.name)) return "это способ доставки: исправьте заказчика на проекте";
  if (item.reason === "ambiguous") return "подходит нескольким: впишите ИНН в название на проекте";
  if (waysOf(item, customers).card) return "в архиве; ИНН не записан — верните и впишите ИНН в карточке";
  return REASONS[item.reason] ?? "нет в справочнике";
}

export function CustomerNames({ names, customers, canEdit, canOpenProjects, busy, chips, primary, onOpen, onCreate, onSame, onInn, onCard, onRestore }: {
  names: LooseName[]; customers: Customer[]; canEdit: boolean; canOpenProjects: boolean; busy: boolean; chips: ReactNode; primary: ReactNode;
  onOpen: (customer: string) => void; onCreate: (item: LooseName) => void; onSame: (item: LooseName) => void; onInn: (item: LooseName) => void; onCard: (item: LooseName, customer: string) => void; onRestore: (item: LooseName, customer: string) => void;
}) {
  const alike = (item: LooseName) => item.candidates.map((candidate) => {
    const inn = customers.find((row) => row.id === candidate.id)?.inn;
    return { ...candidate, text: inn ? `${candidate.name}, ИНН\u00a0${inn}` : candidate.name };
  });
  // Уже 1600 px дата спрятана, уже 1100 — и число отправок (есть в «Колонках»): действия строки остаются на экране.
  const [width] = useState(() => window.innerWidth);
  const narrow = width < 1600;
  const none = <span className="cell-empty">—</span>;
  const columns: Array<DataColumn<LooseName> | false> = [
    { key: "name", title: "Название на проекте", value: (row) => row.name, wrap: true, ...(narrow ? { width: 140, maxWidth: 170 } : { grow: true, minWidth: 170 }) },
    { key: "reason", title: "Почему", value: (row) => reasonText(row, customers), wrap: true, width: 120, maxWidth: narrow ? 150 : 230 },
    { key: "alike", title: "Похожие в справочнике", value: (row) => alike(row).map((item) => item.text).join("; "), wrap: true, width: 120, ...(narrow ? { maxWidth: 145 } : { grow: true, minWidth: 160 }),
      render: (row) => row.candidates.length ? <span className="cust-stack">{alike(row).map((item) => <button type="button" key={item.id} className="link-button cust-inline" onClick={() => onOpen(item.id)}>{item.text}</button>)}</span> : none },
    { key: "projects", title: "Проекты", value: (row) => row.projects.join(", "), wrap: true, width: 70, maxWidth: narrow ? 90 : 220,
      render: (row) => row.projects.length ? <span className="cust-links">{row.projects.map((project) => canOpenProjects ? <PlaceLink key={project} section="projects" params={{ project }}>{project}</PlaceLink> : <span key={project}>{project}</span>)}</span> : none },
    { key: "shipments", title: "Отправок", value: (row) => row.shipments, numeric: true, hidden: width < 1100 },
    { key: "last", title: "Последний раз", value: (row) => row.last_used_at?.slice(0, 10), exportValue: (row) => dayOf(row.last_used_at), render: (row) => dayOf(row.last_used_at) || none, hidden: narrow },
    canEdit && { key: "acts", title: "Действия", export: false, value: () => "", render: (row) => {
      const ways = waysOf(row, customers);
      return !ways.create && !ways.same && !ways.inn ? none : <span className="cust-acts">
        {ways.restore && <HandKey className="secondary small" disabled={busy} onPress={() => onRestore(row, ways.restore!)}>Вернуть из архива</HandKey>}
        {ways.card && <button type="button" className="secondary small" disabled={busy} onClick={() => onCard(row, ways.card!)}>Открыть карточку</button>}
        {ways.create && <button type="button" className="secondary small" disabled={busy} onClick={() => onCreate(row)}>Завести заказчика</button>}
        {ways.same && <button type="button" className="link-button" disabled={busy} onClick={() => onSame(row)}>Это тот же, что…</button>}
        {ways.inn && <button type="button" className="link-button" disabled={busy} onClick={() => onInn(row)}>Вписать ИНН заказчику…</button>}</span>;
    } },
  ];
  return <DataTable frame label="Названия без заказчика" storageKey="shipping-customer-names:v1" rows={names} columns={columns.filter((column): column is DataColumn<LooseName> => Boolean(column))}
    rowKey={(row) => row.name} exportName="Названия без заказчика" renderAll initialQuery={urlParam("q")} searchPlaceholder="Название или № проекта" chips={chips} primary={primary}
    emptyText="За каждым названием на проектах и отправках есть заказчик." sortHint="чаще встречается — выше" />;
}
