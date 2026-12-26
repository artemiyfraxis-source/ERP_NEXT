import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, failureText } from "./api";
import { CustomerCard, lateRefusal, verifiedText } from "./CustomerCard";
import { nullable, PickCustomerWindow, RequisitesForm } from "./CustomerForms";
import { CustomerNames } from "./CustomerNames";
import { contactText, customersApi, innInName, nameWithoutInn, type Customer, type CustomerAnswer, type LooseName } from "./customersApi";
import { DataTable, type DataColumn } from "./DataTable";
import { countLabel, formatDay } from "./format";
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
const NAMES = "names";  // «Названия без заказчика» — на месте таблицы заказчиков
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

/** У нового заказчика уходит только заполненное. */
const filled = (fields: Record<string, string>) => Object.fromEntries(Object.entries(nullable(fields, "inn", "kpp", "default_terms")).filter(([, value]) => value));

export function CustomersPage({ principal }: { principal: Principal }) {
  const canEdit = canWrite(principal, "shipping") || canWrite(principal, "shipping_goods");
  const [rows, setRows] = useState<Customer[] | null>(null);
  const [error, setError] = useState("");
  /** Отказы, пришедшие после закрытия окна, — по одному на заказчика (у нового — «new»): следующее удавшееся сохранение снимает свой. */
  const [refused, setRefused] = useState<Array<{ id: string; text: string }>>([]);
  const settle = useCallback((id: string, text = "") => setRefused((now) => [...now.filter((item) => item.id !== id), ...(text ? [{ id, text }] : [])]), []);
  const [attempt, setAttempt] = useState(0);
  const [filter, setFilter] = useUrlChoice<Filter | typeof NAMES>("filter", [...FILTERS.map((item) => item.key), NAMES], "all");
  const [opened, setOpened] = useState<{ id: string; notice?: string | null } | null>(() => (urlParam("customer") ? { id: urlParam("customer") } : null));
  const [creating, setCreating] = useState(false);
  const creation = useRef(0);  // окно закрыли раньше ответа — ответ карточку не открывает
  const startCreating = (on: boolean) => { creation.current += 1; setCreating(on); };

  // Карточка по ссылке открывается раньше списка: поздний список не возвращает строке то, что было до команды.
  const fresher = useRef(new Map<string, Customer>());

  const [names, setNames] = useState<LooseName[] | null>(null);
  const [namesError, setNamesError] = useState("");
  const [deciding, setDeciding] = useState<{ item: LooseName; way: "create" | "same" | "inn" } | null>(null);
  const [said, setSaid] = useState<{ tone: "ok" | "danger"; text: string; customer?: string } | null>(null);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const decision = useRef(0);  // окно закрыли раньше ответа — ответ ничего не открывает, а отказ виден на странице
  const reading = useRef(0);
  const shownPage = useRef(true);
  useEffect(() => { shownPage.current = true; return () => { shownPage.current = false; }; }, []);
  /** Список с сервера; поздний ответ более раннего чтения не ставится. */
  const readNames = useCallback(async () => {
    const own = ++reading.current;
    try {
      const found = await customersApi.names();
      if (shownPage.current && own === reading.current) { setNames(found); setNamesError(""); }
      return found;
    } catch (reason) {
      if (shownPage.current && own === reading.current) setNamesError(failureText(reason, "Не удалось загрузить названия без заказчика"));
      return null;
    }
  }, []);
  useEffect(() => {
    let live = true;
    setError(""); fresher.current.clear();
    void readNames();
    customersApi.list().then((found) => { if (live) setRows(found.map((row) => fresher.current.get(row.id) ?? row)); }).catch((reason) => { if (live) setError(failureText(reason, "Не удалось загрузить заказчиков")); });
    return () => { live = false; };
  }, [attempt, readNames]);
  const decide = (next: typeof deciding) => { decision.current += 1; setDeciding(next); setSaid(null); };

  const open = useCallback((id: string, notice: string | null = null) => { setOpened({ id, notice }); setUrlParam("customer", id); }, []);
  const close = () => { setOpened(null); setUrlParam("customer", null); void readNames(); };  // в карточке могли вписать ИНН — и название нашло заказчика
  /** Ответ карточки или команды встаёт в строку реестра; нового заказчика в списке ещё нет. */
  const changed = useCallback((customer: Customer, saved = false) => { if (saved) { settle(customer.id); void readNames(); } fresher.current.set(customer.id, customer); setRows((now) => now && (now.some((row) => row.id === customer.id)
    ? now.map((row) => (row.id === customer.id ? customer : row))
    : [...now, customer].sort((a, b) => a.name.localeCompare(b.name, "ru")))); }, [settle, readNames]);
  /** Решение по названию: заказчик встаёт в реестр, список перечитывается. Название уже решил другой — окно закрывается со словами сервера. */
  async function settleName(item: LooseName, operation: () => Promise<CustomerAnswer>, done: (customer: Customer) => string) {
    const own = decision.current;
    const key = `name:${item.name}`;
    setBusy(true);
    try {
      const { customer, notice: note } = await operation();
      settle(key);
      setNames((now) => now && now.filter((row) => row.name !== item.name));
      changed(customer, true);
      setSaid({ tone: "ok", text: done(customer), customer: customer.id });
      if (note) setNotice(note);
      if (own === decision.current) setDeciding(null);
    } catch (reason) {
      const mayBeSettled = !(reason instanceof ApiError) || reason.status === 409 || reason.status === 404 || reason.status === 0;
      const now = mayBeSettled ? await readNames() : null;
      if (mayBeSettled) setAttempt((count) => count + 1);  // чей он теперь — видно и в реестре
      if (own !== decision.current) { settle(key, lateRefusal(item.name, reason)); return; }
      if (now && !now.some((row) => row.name === item.name)) { setDeciding(null); setSaid({ tone: "danger", text: failureText(reason, "Не сохранено") }); return; }
      throw reason;
    } finally { setBusy(false); }
  }
  const linked = (customer: Customer, item: LooseName) => item.projects.length ? `${customer.name} — ${countLabel(item.projects.length, ["проект", "проекта", "проектов"])}` : customer.name;
  /** ИНН из названия вписывают в карточке: она открывается с напоминанием какой; вписали — название находит заказчика само. */
  function toWriteInn(item: LooseName, id: string) {
    decide(null);
    const archived = rows?.find((row) => row.id === id)?.archived_at;
    open(id, `На проекте написано: ${item.name}. Если это он — ${archived ? "верните из архива, затем " : ""}«Изменить…» и ИНН ${innInName(item.name)}`);
  }
  /** Заказчик в архиве: вернуть и тут же отнести к нему проекты с этим названием — иначе они ждали бы следующего сохранения. */
  function restore(item: LooseName, id: string) {
    const customer = rows?.find((row) => row.id === id);
    if (!customer || busy) return;
    decide(null);
    void settleName(item, async () => {
      const back = await customersApi.archive(customer, false);
      changed(back.customer, true);
      return customersApi.claimName(id, item.name).catch((reason) => {
        throw new ApiError(`Заказчик возвращён; название не отнесено: ${failureText(reason, "сбой ERP")}`, reason instanceof ApiError ? reason.status : 0);
      });
    }, (now) => `Возвращён из архива: ${linked(now, item)}`)
      .catch((reason) => setSaid({ tone: "danger", text: failureText(reason, "Не сохранено") }));
  }

  const [width] = useState(() => window.innerWidth);
  const columns = useMemo(() => columnsOf((row) => open(row.id), canEdit, width), [open, canEdit, width]);
  const shown = useMemo(() => (rows ?? []).filter(FILTERS.find((item) => item.key === filter)?.test ?? (() => false)), [rows, filter]);
  const chips = rows && <>{FILTERS.map((item) => <button type="button" key={item.key} className={`calendar-chip${filter === item.key ? " active" : ""}`} aria-pressed={filter === item.key}
    onClick={() => setFilter(item.key)}>{item.label} · {rows.filter(item.test).length}</button>)}
    {(names?.length || filter === NAMES) ? <button type="button" className={`calendar-chip cust-loose${filter === NAMES ? " active" : ""}`} aria-pressed={filter === NAMES}
      onClick={() => setFilter(NAMES)}>Названия без заказчика · {names?.length ?? "…"}</button> : null}</>;
  const primary = canEdit && <button type="button" className="primary small" onClick={() => startCreating(true)}>+ Заказчик</button>;

  return <section className="page customers-page">
    <header className="page-head"><h1>Заказчики</h1></header>
    {error && <div className="error-banner" role="alert">{error} <button type="button" className="link-button cust-inline" onClick={() => setAttempt((count) => count + 1)}>Повторить</button></div>}
    {refused.map((item) => <div key={item.id} className="error-banner cust-banner" role="alert"><span>{item.text}</span><button type="button" className="secondary small" onClick={() => settle(item.id)}>Понятно</button></div>)}
    {namesError && rows !== null && <div className="error-banner" role="alert">Названия без заказчика не загрузились: {namesError} <button type="button" className="link-button cust-inline" onClick={() => void readNames()}>Повторить</button></div>}
    {notice && <div className="warning-inline cust-banner" role="status"><span>{notice}</span><button type="button" className="secondary small" onClick={() => setNotice("")}>Понятно</button></div>}
    {filter === NAMES && <p className="cust-status" role={said?.tone === "danger" ? "alert" : "status"}>{said ? <><span className={`tone-${said.tone}`}>{said.text}</span>
      {said.customer && <> <button type="button" className="link-button cust-inline" onClick={() => open(said.customer!)}>Открыть карточку</button></>}</> : <span className="muted">Так написано на проектах и отправках, а действующего заказчика за этим нет.</span>}</p>}
    {/* Не загрузилось — таблицы нет: пустая сказала бы «заказчиков нет». */}
    {rows === null ? !error && <div className="empty">Загрузка…</div>
      : filter === NAMES ? names === null ? !namesError && <div className="empty">Загрузка…</div>
        : <CustomerNames names={names} customers={rows} canEdit={canEdit} canOpenProjects={canSee(principal, "projects")} busy={busy} chips={chips} primary={primary}
            onOpen={open} onCreate={(item) => decide({ item, way: "create" })} onSame={(item) => decide({ item, way: "same" })} onInn={(item) => decide({ item, way: "inn" })} onCard={toWriteInn} onRestore={restore} />
      : <DataTable frame label="Заказчики" storageKey="shipping-customers:v2" rows={shown} columns={columns} rowKey={(row) => row.id} exportName="Заказчики" renderAll
          searchPlaceholder="Название или ИНН" searchText={(row) => [...row.names, ...row.projects, ...row.contact_records.map(contactText)]} emptyText={EMPTY_TEXT[filter]}
          onRowClick={(row) => open(row.id)} rowTitle={(row) => `Открыть: ${row.name}`}
          chips={chips} primary={primary} />}
    {opened && <CustomerCard key={opened.id} id={opened.id} title={rows?.find((row) => row.id === opened.id)?.name ?? "Заказчик"} notice={opened.notice}
      canEdit={canEdit} canOpenProjects={canSee(principal, "projects")} close={close} onChanged={changed} onLateRefusal={(text) => settle(opened.id, text)} />}
    {deciding?.way === "create" && <RequisitesForm key={deciding.item.name} title="Завести заказчика" action="Завести заказчика" creating close={() => decide(null)}
      source={{ name: nameWithoutInn(deciding.item.name), inn: innInName(deciding.item.name) }}
      save={(fields) => settleName(deciding.item, () => customersApi.fromName(deciding.item.name, filled(fields)), (now) => `Заведён: ${linked(now, deciding.item)}`)} />}
    {deciding?.way === "same" && rows && <PickCustomerWindow key={deciding.item.name} source={deciding.item.name} customers={rows.filter((row) => !row.archived_at)} close={() => decide(null)}
      save={(customer) => settleName(deciding.item, () => customersApi.claimName(customer.id, deciding.item.name), (now) => `Отнесено: ${linked(now, deciding.item)}`)} />}
    {deciding?.way === "inn" && rows && <PickCustomerWindow key={deciding.item.name} source={deciding.item.name} inn={innInName(deciding.item.name)} customers={rows.filter((row) => !row.archived_at)}
      close={() => decide(null)} save={(customer) => toWriteInn(deciding.item, customer.id)} />}
    {creating && <RequisitesForm title="Новый заказчик" action="Завести заказчика" creating close={() => startCreating(false)} save={async (fields) => {
      const own = creation.current;
      const answer = await customersApi.create(filled(fields))
        .catch((reason) => { if (own !== creation.current) settle("new", lateRefusal(fields.name, reason)); throw reason; });
      changed(answer.customer); settle("new");
      if (own !== creation.current) return;
      startCreating(false); open(answer.customer.id, answer.notice);
    }} />}
  </section>;
}
