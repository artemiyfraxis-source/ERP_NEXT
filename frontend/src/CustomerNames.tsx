import { useState, type ReactNode } from "react";
import { dayOf, PlaceLink } from "./CustomerCard";
import { factsOf } from "./CustomerForms";
import { innInName, isPickupText, type Customer, type DismissedName, type LooseName } from "./customersApi";
import { DataTable, type DataColumn } from "./DataTable";
import { urlParam } from "./navigation";
import { HandKey } from "./VnaHandKey";
import "./customersNames.css";

/* «Названия без заказчика» (владелец 25.12.2026: справочник — голова): так написано на проектах и отправках, а действующего
   заказчика за этим нет. Каждое решается в своей строке — «Это он», «Завести», «Не заказчик», — и решение можно отменить;
   действий, которым сервер заведомо откажет, в строке нет. */

/** Что можно сделать с похожим: отнести к нему, вернуть его из архива и отнести, вписать ему ИНН; "" — только посмотреть. */
export type CandidateAct = "same" | "restore" | "inn" | "";
export interface Candidate { id: string; name: string; facts: string; mark: string; act: CandidateAct }

/** Похожие в справочнике: о ком говорит причина (тёзки, архивный), затем близкие по написанию. */
export function candidatesOf(item: LooseName, customers: Customer[]): Candidate[] {
  const inn = innInName(item.name);
  const pickup = isPickupText(item.name);
  const named = new Set(item.candidates.map((row) => row.id));
  return [...item.candidates, ...item.similar.filter((row) => !named.has(row.id))].map(({ id, name }) => {
    const row = customers.find((customer) => customer.id === id);
    const archived = row ? Boolean(row.archived_at) : item.reason === "archived" && named.has(id);
    const foreign = Boolean(inn && row?.inn && row.inn !== inn);  // в названии один ИНН, у заказчика записан другой
    const act = (): CandidateAct => {
      if (pickup || foreign || !row) return "";
      if (inn && !row.inn) return "inn";
      if (archived) return "restore";
      // Подходит нескольким — отдать можно только одному из них: просто похожему сервер откажет.
      return item.reason === "ambiguous" && (!named.has(id) || !item.projects.length) ? "" : "same";
    };
    return { id, name, facts: factsOf(row), mark: archived ? "в архиве" : foreign ? "другой ИНН" : "", act: act() };
  });
}

export interface NameWays { create: boolean; same: boolean; inn: boolean }
/** Действия всей строки. ИНН в тексте: «это тот же» сервер не примет, пока этот ИНН не записан у заказчика, — вместо отказа его
 *  вписывают. Тёзок несколько — выбирают среди них. В архиве — вернуть, а не заводить второго. */
export function waysOf(item: LooseName, customers: Customer[]): NameWays {
  if (isPickupText(item.name) || item.reason === "ambiguous") return { create: false, same: false, inn: false };
  const inn = innInName(item.name);
  return { create: item.reason !== "archived", same: !inn,
    inn: Boolean(inn) && !candidatesOf(item, customers).some((row) => row.act === "inn") && customers.some((row) => !row.archived_at && !row.inn) };
}

/** Похожих нет или решать нечем — почему. */
export function emptyNote(item: LooseName, found: Candidate[]): string {
  if (isPickupText(item.name)) return "это способ доставки";
  if (item.reason === "ambiguous" && !item.projects.length) return "только на отправках: заказчика выбирают в самой отправке";
  return found.length ? "" : "похожих нет";
}

const CAPTIONS = { same: "Это он", restore: "Вернуть и отнести", inn: "Вписать ИНН…" };
const none = <span className="cell-empty">—</span>;
const Projects = ({ projects, linked }: { projects: string[]; linked: boolean }) => projects.length === 0 ? none : <span className="cust-links">{projects.map((project) =>
  linked ? <PlaceLink key={project} section="projects" params={{ project }}>{project}</PlaceLink> : <span key={project}>{project}</span>)}</span>;

export function CustomerNames({ names, dismissed, customers, canEdit, canOpenProjects, busy, chips, primary, onOpen, onCreate, onPick, onAct, onDismiss, onReopen }: {
  names: LooseName[]; /** null — прежний сервер: «не заказчик» он не примет. */ dismissed: DismissedName[] | null;
  customers: Customer[]; canEdit: boolean; canOpenProjects: boolean; busy: boolean; chips: ReactNode; primary: ReactNode;
  onOpen: (customer: string) => void; onCreate: (item: LooseName) => void; onPick: (item: LooseName, way: "same" | "inn") => void;
  onAct: (item: LooseName, customer: string, act: CandidateAct) => void; onDismiss: (item: LooseName) => void; onReopen: (item: DismissedName) => void;
}) {
  // Уже 1600 px дата спрятана, уже 1100 — и число отправок (есть в «Колонках»): действия строки остаются на экране.
  const [width] = useState(() => window.innerWidth);
  const narrow = width < 1600;
  const columns: Array<DataColumn<LooseName> | false> = [
    { key: "name", title: "Название на проекте", value: (row) => row.name, wrap: true, ...(narrow ? { width: 150, maxWidth: 180 } : { grow: true, minWidth: 200 }) },
    { key: "projects", title: "Проекты", value: (row) => row.projects.join(", "), wrap: true, width: 70, maxWidth: narrow ? 100 : 220, render: (row) => <Projects projects={row.projects} linked={canOpenProjects} /> },
    { key: "shipments", title: "Отправок", value: (row) => row.shipments, numeric: true, hidden: width < 1100 },
    { key: "alike", title: "Похожий в справочнике", wrap: true, grow: true, minWidth: narrow ? 250 : 420,
      value: (row) => candidatesOf(row, customers).map((item) => [item.name, item.facts, item.mark].filter(Boolean).join(", ")).join("; ") || emptyNote(row, []),
      render: (row) => {
        const found = candidatesOf(row, customers);
        const note = emptyNote(row, found);
        return <span className="cust-cands">{found.map((item) => <span key={item.id} className="cust-cand">
          <span><button type="button" className="link-button cust-inline" onClick={() => onOpen(item.id)}>{item.name}</button>
            {item.facts && <> <span className="cust-facts-line">{item.facts}</span></>}{item.mark && <> <span className="cust-mark">{item.mark}</span></>}</span>
          {canEdit && item.act && <HandKey className="secondary small" disabled={busy} onPress={() => onAct(row, item.id, item.act)}>{CAPTIONS[item.act]}</HandKey>}
        </span>)}{note && <span className="muted">{note}</span>}</span>;
      } },
    { key: "last", title: "Последний раз", value: (row) => row.last_used_at?.slice(0, 10), exportValue: (row) => dayOf(row.last_used_at), render: (row) => dayOf(row.last_used_at) || none, hidden: narrow },
    canEdit && { key: "acts", title: "Действия", export: false, value: () => "", render: (row) => {
      const ways = waysOf(row, customers);
      return <span className="cust-acts">
        {ways.create && <button type="button" className="secondary small" disabled={busy} title="Завести заказчика с этим названием" onClick={() => onCreate(row)}>Завести</button>}
        {ways.same && <button type="button" className="link-button" disabled={busy} onClick={() => onPick(row, "same")}>Это тот же, что…</button>}
        {ways.inn && <button type="button" className="link-button" disabled={busy} onClick={() => onPick(row, "inn")}>Вписать ИНН…</button>}
        {dismissed && <HandKey className="link-button quiet" disabled={busy} onPress={() => onDismiss(row)}>Не заказчик</HandKey>}</span>;
    } },
  ];
  const away: Array<DataColumn<DismissedName> | false> = [
    { key: "name", title: "Название на проекте", value: (row) => row.name, wrap: true, grow: true, minWidth: 160 },
    { key: "projects", title: "Проекты", value: (row) => row.projects.join(", "), wrap: true, maxWidth: 220, render: (row) => <Projects projects={row.projects} linked={canOpenProjects} /> },
    { key: "shipments", title: "Отправок", value: (row) => row.shipments, numeric: true, hidden: width < 1100 },
    { key: "by", title: "Кто", value: (row) => row.decided_by },
    { key: "when", title: "Когда", value: (row) => dayOf(row.decided_at) },
    canEdit && { key: "acts", title: "Действия", export: false, value: () => "", render: (row) => <span className="cust-acts">
      <HandKey className="link-button" disabled={busy} onPress={() => onReopen(row)}>Вернуть в список</HandKey></span> },
  ];
  const shown = <T,>(list: Array<DataColumn<T> | false>) => list.filter((column): column is DataColumn<T> => Boolean(column));
  return <>
    <DataTable frame label="Названия без заказчика" storageKey="shipping-customer-names:v2" rows={names} columns={shown(columns)}
      rowKey={(row) => row.name} exportName="Названия без заказчика" renderAll initialQuery={urlParam("q")} searchPlaceholder="Название или № проекта" chips={chips} primary={primary}
      emptyText={dismissed?.length ? "Все названия разобраны: у каждого есть заказчик или отметка «не заказчик»." : "За каждым названием на проектах и отправках есть заказчик."} sortHint="чаще встречается — выше" />
    {dismissed !== null && dismissed.length > 0 && <details className="cust-more cust-away"><summary>Убрано, не заказчики · {dismissed.length}</summary>
      <DataTable label="Убрано, не заказчики" rows={dismissed} columns={shown(away)} rowKey={(row) => row.id} compactBelow={Infinity} renderAll /></details>}
  </>;
}
