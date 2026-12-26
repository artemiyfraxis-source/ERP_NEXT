import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { failureText } from "./api";
import { CustomerCard, lateRefusal, verifiedText } from "./CustomerCard";
import { RequisitesForm, nullable } from "./CustomerForms";
import { contactText, customersApi, type Customer } from "./customersApi";
import { DataTable, type DataColumn } from "./DataTable";
import { formatDay } from "./format";
import { canSee, canWrite, setUrlParam, urlParam, useUrlChoice } from "./navigation";
import type { Principal } from "./api";
import "./customers.css";

/* «Справочники → Заказчики» (владелец 25.12.2026: «этот справочник должен быть головой, а по итогу это наоборот свалка»):
   реестр — реквизиты, счётчики и сколько осталось разобрать; накопленный текст, адреса и получатели — в карточке. */

const FILTERS = [
  { key: "all", label: "Все", test: (row: Customer) => !row.archived_at },
  { key: "unverified", label: "Не проверены", test: (row: Customer) => !row.archived_at && !row.verified_at },
  { key: "noinn", label: "Без ИНН", test: (row: Customer) => !row.archived_at && !row.inn },
  { key: "unsorted", label: "Не разобрано", test: (row: Customer) => !row.archived_at && row.unsorted.length > 0 },
  { key: "archive", label: "В архиве", test: (row: Customer) => Boolean(row.archived_at) },
] as const;
type Filter = (typeof FILTERS)[number]["key"];
const EMPTY_TEXT: Record<Filter, string> = {
  all: "Заказчиков ещё нет: появятся сами с карточками проектов и отправками.", unverified: "Все заказчики проверены.", noinn: "ИНН есть у всех заказчиков.",
  unsorted: "Всё накопленное разобрано.", archive: "В архиве никого нет.",
};

const muted = (text: string) => <span className="muted">{text}</span>;
const mainAddress = (row: Customer) => row.address_records.find((item) => item.main && !item.archived_at)?.text ?? "";
const mainContact = (row: Customer) => row.contact_records.find((item) => item.main && !item.archived_at)?.person ?? "";

/** Уже 1600 px колонки переносят слова раньше и получатель спрятан, уже 1100 — и адрес: счётчики и «Разобрать» остаются на экране. */
function columnsOf(open: (row: Customer) => void, canEdit: boolean, width: number): DataColumn<Customer>[] {
  const narrow = width < 1600;
  return [
    { key: "name", title: "Заказчик", value: (row) => row.name, wrap: true, ...(narrow ? { width: 170, maxWidth: 190 } : { grow: true }) },
    { key: "inn", title: "ИНН", value: (row) => row.inn ?? "без ИНН", exportValue: (row) => row.inn ?? "", render: (row) => row.inn ?? muted("без ИНН") },
    { key: "projects", title: "Проектов", value: (row) => row.projects.length, numeric: true },
    { key: "shipments", title: "Отправок", value: (row) => row.shipments_count, numeric: true, render: (row) => row.shipments_count ?? muted("—") },
    { key: "last_shipped", title: "Последняя отправка", value: (row) => row.last_shipped_at, exportValue: (row) => formatDay(row.last_shipped_at), render: (row) => formatDay(row.last_shipped_at) || muted("—"),
      wrap: narrow, width: narrow ? 74 : undefined },
    { key: "unsorted", title: "Не разобрано", hint: "Накопленные адреса, получатели и ТК, по которым ещё нет решения", value: (row) => row.unsorted.length || "—",
      sortValue: (row) => row.unsorted.length, exportValue: (row) => row.unsorted.length,
      render: (row) => !row.unsorted.length ? muted("—") : !canEdit || row.archived_at ? row.unsorted.length
        : <button type="button" className="secondary small cust-todo" aria-label={`Разобрать накопленное: ${row.name}, ${row.unsorted.length}`} onClick={(event) => { event.stopPropagation(); open(row); }}>Разобрать {row.unsorted.length}</button> },
    { key: "verified", title: "Проверен", value: (row) => verifiedText(row) || "не проверен", render: (row) => verifiedText(row) || muted("не\u00a0проверен"), wrap: true, width: 90, maxWidth: narrow ? 100 : 240 },
    { key: "address", title: "Основной адрес", value: (row) => mainAddress(row) || "не указан", exportValue: mainAddress, render: (row) => mainAddress(row) || muted("—"),
      wrap: true, grow: true, minWidth: 140, hidden: width < 1100 },
    { key: "contact", title: "Основной получатель", value: (row) => mainContact(row) || "не указан", exportValue: mainContact, render: (row) => mainContact(row) || muted("—"),
      wrap: true, grow: true, minWidth: 140, hidden: narrow },
    { key: "carrier", title: "ТК по умолчанию", value: (row) => row.default_carrier || "не задана", exportValue: (row) => row.default_carrier, render: (row) => row.default_carrier || muted("—"), wrap: narrow, width: narrow ? 86 : undefined },
  ];
}

export function CustomersPage({ principal }: { principal: Principal }) {
  const canEdit = canWrite(principal, "shipping") || canWrite(principal, "shipping_goods");
  const [rows, setRows] = useState<Customer[] | null>(null);
  const [error, setError] = useState("");
  /** Отказы, пришедшие после закрытия окна, — по одному на заказчика (у нового — «new»): следующее удавшееся сохранение снимает свой. */
  const [refused, setRefused] = useState<Array<{ id: string; text: string }>>([]);
  const settle = useCallback((id: string, text = "") => setRefused((now) => [...now.filter((item) => item.id !== id), ...(text ? [{ id, text }] : [])]), []);
  const [attempt, setAttempt] = useState(0);
  const [filter, setFilter] = useUrlChoice<Filter>("filter", FILTERS.map((item) => item.key), "all");
  const [opened, setOpened] = useState<{ id: string; notice?: string | null } | null>(() => (urlParam("customer") ? { id: urlParam("customer") } : null));
  const [creating, setCreating] = useState(false);
  const creation = useRef(0);  // окно закрыли раньше ответа — ответ карточку не открывает
  const startCreating = (on: boolean) => { creation.current += 1; setCreating(on); };

  // Карточка по ссылке открывается раньше списка: поздний список не возвращает строке то, что было до команды.
  const fresher = useRef(new Map<string, Customer>());

  useEffect(() => {
    let live = true;
    setError(""); fresher.current.clear();
    customersApi.list().then((found) => { if (live) setRows(found.map((row) => fresher.current.get(row.id) ?? row)); }).catch((reason) => { if (live) setError(failureText(reason, "Не удалось загрузить заказчиков")); });
    return () => { live = false; };
  }, [attempt]);

  const open = useCallback((id: string, notice: string | null = null) => { setOpened({ id, notice }); setUrlParam("customer", id); }, []);
  const close = () => { setOpened(null); setUrlParam("customer", null); };
  /** Ответ карточки или команды встаёт в строку реестра; нового заказчика в списке ещё нет. */
  const changed = useCallback((customer: Customer, saved = false) => { if (saved) settle(customer.id); fresher.current.set(customer.id, customer); setRows((now) => now && (now.some((row) => row.id === customer.id)
    ? now.map((row) => (row.id === customer.id ? customer : row))
    : [...now, customer].sort((a, b) => a.name.localeCompare(b.name, "ru")))); }, [settle]);
  const [width] = useState(() => window.innerWidth);
  const columns = useMemo(() => columnsOf((row) => open(row.id), canEdit, width), [open, canEdit, width]);
  const shown = useMemo(() => (rows ?? []).filter(FILTERS.find((item) => item.key === filter)!.test), [rows, filter]);

  return <section className="page customers-page">
    <header className="page-head"><h1>Заказчики</h1></header>
    {error && <div className="error-banner" role="alert">{error} <button type="button" className="link-button cust-inline" onClick={() => setAttempt((count) => count + 1)}>Повторить</button></div>}
    {refused.map((item) => <div key={item.id} className="error-banner cust-banner" role="alert"><span>{item.text}</span><button type="button" className="secondary small" onClick={() => settle(item.id)}>Понятно</button></div>)}
    {/* Не загрузилось — таблицы нет: пустая сказала бы «заказчиков нет». */}
    {rows === null ? !error && <div className="empty">Загрузка…</div>
      : <DataTable frame label="Заказчики" storageKey="shipping-customers:v2" rows={shown} columns={columns} rowKey={(row) => row.id} exportName="Заказчики" renderAll
          searchPlaceholder="Название или ИНН" searchText={(row) => [...row.names, ...row.projects, ...row.contact_records.map(contactText)]} emptyText={EMPTY_TEXT[filter]}
          onRowClick={(row) => open(row.id)} rowTitle={(row) => `Открыть: ${row.name}`}
          chips={FILTERS.map((item) => <button type="button" key={item.key} className={`calendar-chip${filter === item.key ? " active" : ""}`} aria-pressed={filter === item.key}
            onClick={() => setFilter(item.key)}>{item.label} · {rows.filter(item.test).length}</button>)}
          primary={canEdit && <button type="button" className="primary small" onClick={() => startCreating(true)}>+ Заказчик</button>} />}
    {opened && <CustomerCard key={opened.id} id={opened.id} title={rows?.find((row) => row.id === opened.id)?.name ?? "Заказчик"} notice={opened.notice}
      canEdit={canEdit} canOpenProjects={canSee(principal, "projects")} close={close} onChanged={changed} onLateRefusal={(text) => settle(opened.id, text)} />}
    {creating && <RequisitesForm title="Новый заказчик" action="Завести заказчика" creating close={() => startCreating(false)} save={async (fields) => {
      const own = creation.current;
      const answer = await customersApi.create(Object.fromEntries(Object.entries(nullable(fields, "inn", "kpp", "default_terms")).filter(([, value]) => value)))
        .catch((reason) => { if (own !== creation.current) settle("new", lateRefusal(fields.name, reason)); throw reason; });
      changed(answer.customer); settle("new");
      if (own !== creation.current) return;
      startCreating(false); open(answer.customer.id, answer.notice);
    }} />}
  </section>;
}
