import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError, failureText } from "./api";
import { CustomerCard, lateRefusal, verifiedText } from "./CustomerCard";
import { LentWindow, nullable, PickCustomerWindow, RequisitesForm, TakeProjectsWindow } from "./CustomerForms";
import { candidatesOf, CustomerNames, type CandidateAct } from "./CustomerNames";
import { contactText, customersApi, innInName, nameWithoutInn, valueText, type Customer, type CustomerAnswer, type DismissedName, type LooseName, type NameUndo, type NamesAnswer } from "./customersApi";
import { DataTable, type DataColumn } from "./DataTable";
import { countLabel, formatDay } from "./format";
import { canSee, canWrite, setUrlParam, urlParam, useUrlChoice } from "./navigation";
import type { Principal } from "./api";
import { HandKey } from "./VnaHandKey";
import "./customers.css";
import "./customersNames.css";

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
  all: "Заказчиков ещё нет: их заводят кнопкой «+ Заказчик» или из названий на проектах.", unverified: "Все заказчики проверены.", noinn: "ИНН есть у всех заказчиков.",
  unsorted: "Всё накопленное разобрано.", archive: "В архиве никого нет.",
};

/** Как отменить решение, показанное в строке итога. */
type Undo = { way: "name"; customer: Customer; undo: NameUndo } | { way: "archive"; customer: Customer; name: string } | { way: "reopen"; id: string; name: string };
type Deciding = { item: LooseName; way: "create" | "same" | "inn" } | { item: LooseName; way: "write" | "split"; customer: string };
interface Said { tone: "ok" | "danger"; text: string; customer?: string; undo?: Undo | null }
const PROJECTS = ["проект", "проекта", "проектов"] as const;

const muted = (text: string) => <span className="muted">{text}</span>;
const mainAddress = (row: Customer) => row.address_records.find((item) => item.main && !item.archived_at)?.text ?? "";
const mainContact = (row: Customer) => row.contact_records.find((item) => item.main && !item.archived_at)?.person ?? "";

/** Уже 1600 px колонки переносят слова раньше и получатель спрятан, уже 1100 — и адрес: счётчики и «Разобрать» остаются на экране. */
function columnsOf(open: (row: Customer) => void, canEdit: boolean, width: number, lent: ((row: Customer) => void) | null): DataColumn<Customer>[] {
  const narrow = width < 1600;
  const kept = (row: Customer) => row.lent.reduce((sum, item) => sum + item.projects.length, 0);
  const columns: Array<DataColumn<Customer> | false> = [
    { key: "name", title: "Заказчик", value: (row) => row.name, wrap: true, ...(narrow ? { width: 170, maxWidth: 190 } : { grow: true }) },
    { key: "inn", title: "ИНН", value: (row) => row.inn ?? "без ИНН", exportValue: (row) => row.inn ?? "", render: (row) => row.inn ?? muted("без ИНН") },
    { key: "projects", title: "Проектов", value: (row) => row.projects.length, numeric: true },
    lent !== null && { key: "lent", title: "За архивным", hint: "Проекты видны у заказчика, но записаны за убранным в архив: вернут того — уйдут к нему", value: (row) => kept(row) || "—",
      sortValue: kept, exportValue: kept, render: (row) => !kept(row) ? muted("—") : !canEdit ? countLabel(kept(row), PROJECTS)
        : <button type="button" className="secondary small cust-todo cust-lent" title={`Записаны за архивным: ${row.lent.map((item) => item.name).join(", ")}`} onClick={(event) => { event.stopPropagation(); lent(row); }}>{countLabel(kept(row), PROJECTS)}</button> },
    { key: "shipments", title: "Отправок", value: (row) => row.shipments_count, numeric: true, render: (row) => row.shipments_count ?? muted("—") },
    { key: "last_shipped", title: "Последняя отправка", value: (row) => row.last_shipped_at, exportValue: (row) => formatDay(row.last_shipped_at), render: (row) => formatDay(row.last_shipped_at) || muted("—"),
      wrap: narrow, width: narrow ? 74 : undefined },
    { key: "unsorted", title: "Не разобрано", hint: "Накопленные адреса, получатели и ТК, по которым ещё нет решения", value: (row) => row.unsorted.length || "—",
      sortValue: (row) => row.unsorted.length, exportValue: (row) => row.unsorted.length,
      render: (row) => !row.unsorted.length ? muted("—") : !canEdit || row.archived_at ? row.unsorted.length
        : <button type="button" className="secondary small cust-todo" aria-label={`Разобрать накопленное: ${row.name}, ${row.unsorted.length}`} onClick={(event) => { event.stopPropagation(); open(row); }}>Разобрать {row.unsorted.length}</button> },
    { key: "verified", title: "Проверен", value: (row) => verifiedText(row) || "не проверен", render: (row) => verifiedText(row) || muted("не\u00a0проверен"), wrap: true, width: 90, maxWidth: narrow ? 100 : 240 },
    { key: "address", title: "Основной адрес", value: (row) => mainAddress(row) || "не указан", exportValue: mainAddress, render: (row) => mainAddress(row) || muted("—"),
      wrap: true, grow: true, minWidth: 140, hidden: width < 1100 || narrow && lent !== null },
    { key: "contact", title: "Основной получатель", value: (row) => mainContact(row) || "не указан", exportValue: mainContact, render: (row) => mainContact(row) || muted("—"),
      wrap: true, grow: true, minWidth: 140, hidden: narrow },
    { key: "carrier", title: "ТК по умолчанию", value: (row) => row.default_carrier || "не задана", exportValue: (row) => row.default_carrier, render: (row) => row.default_carrier || muted("—"), wrap: narrow, width: narrow ? 86 : undefined },
  ];
  return columns.filter((column): column is DataColumn<Customer> => Boolean(column));
}
/** По чему ищут заказчика: прежние названия, проекты, получатели и адреса — записанные и ещё не разобранные. */
const searchText = (row: Customer) => [...row.names, ...row.projects, ...row.contact_records.map(contactText),
  ...row.address_records.flatMap((item) => [item.text, item.consignee]), ...row.unsorted.map(valueText)];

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

  const [found, setFound] = useState<NamesAnswer | null>(null);
  const names = found?.names ?? null;
  const dismissed = found?.dismissed ?? null;
  const [namesError, setNamesError] = useState("");
  const [deciding, setDeciding] = useState<Deciding | null>(null);
  const [lentTo, setLentTo] = useState("");  // заказчик, чьи проекты записаны за архивным
  const [lentError, setLentError] = useState("");
  const [said, setSaid] = useState<Said | null>(null);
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
      const answer = await customersApi.names();
      if (shownPage.current && own === reading.current) { setFound(answer); setNamesError(""); }
      return answer.names;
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
  const decide = (next: Deciding | null) => { decision.current += 1; setDeciding(next); setSaid(null); };

  const open = useCallback((id: string, notice: string | null = null) => { setOpened({ id, notice }); setUrlParam("customer", id); }, []);
  const close = () => { setOpened(null); setUrlParam("customer", null); void readNames(); };  // в карточке могли вписать ИНН — и название нашло заказчика
  /** Ответ карточки или команды встаёт в строку реестра; нового заказчика в списке ещё нет. */
  const changed = useCallback((customer: Customer, saved = false) => { if (saved) { settle(customer.id); void readNames(); } fresher.current.set(customer.id, customer); setRows((now) => now && (now.some((row) => row.id === customer.id)
    ? now.map((row) => (row.id === customer.id ? customer : row))
    : [...now, customer].sort((a, b) => a.name.localeCompare(b.name, "ru")))); }, [settle, readNames]);
  /** Перечитать и реестр: решение могло изменить и других заказчиков. */
  const reread = () => setAttempt((count) => count + 1);
  /** Решение по названию: заказчик встаёт в реестр, список перечитывается. Название уже решил другой — окно закрывается со словами сервера. */
  async function settleName(item: LooseName, operation: () => Promise<CustomerAnswer>, done: (customer: Customer) => string, undoOf: (answer: CustomerAnswer) => Undo | null = () => null) {
    const own = decision.current;
    const key = `name:${item.name}`;
    setBusy(true);
    try {
      const answer = await operation();
      settle(key); settle(answer.customer.id);
      setFound((now) => now && { ...now, names: now.names.filter((row) => row.name !== item.name) });
      changed(answer.customer);
      reread();
      setSaid({ tone: "ok", text: done(answer.customer), customer: answer.customer.id, undo: undoOf(answer) });
      setNotice(answer.notice ?? "");
      if (own === decision.current) setDeciding(null);
    } catch (reason) {
      const mayBeSettled = !(reason instanceof ApiError) || reason.status === 409 || reason.status === 404 || reason.status === 0;
      const now = mayBeSettled ? await readNames() : null;
      if (mayBeSettled) reread();  // чей он теперь — видно и в реестре
      if (own !== decision.current) { settle(key, lateRefusal(item.name, reason)); return; }
      if (now && !now.some((row) => row.name === item.name)) { setDeciding(null); setSaid({ tone: "danger", text: failureText(reason, "Не сохранено") }); return; }
      throw reason;
    } finally { setBusy(false); }
  }
  /** То же кнопкой в строке: окна нет, отказ — в строке итога. */
  const press = (item: LooseName, operation: () => Promise<CustomerAnswer>, done: (customer: Customer) => string, undoOf: (answer: CustomerAnswer) => Undo | null) => {
    decide(null);
    void settleName(item, operation, done, undoOf).catch((reason) => setSaid({ tone: "danger", text: failureText(reason, "Не сохранено") }));
  };
  const linked = (item: LooseName, customer: Customer, count = item.projects.length) => `${item.name} → ${customer.name}${count ? `, ${countLabel(count, PROJECTS)}` : ""}`;
  const nameUndo = ({ customer, undo }: CustomerAnswer): Undo | null => undo ? { way: "name", customer, undo } : null;
  const claimed = (item: LooseName, id: string, projects?: string[]) => [
    () => customersApi.claimName(id, item.name, projects), (now: Customer) => `Отнесено: ${linked(item, now, projects?.length)}`, nameUndo] as const;

  /** «Это он», «Вернуть и отнести», «Вписать ИНН…» у похожего. Тёзок несколько, а проектов больше одного — сперва какие из них его. */
  function act(item: LooseName, id: string, way: CandidateAct) {
    if (busy || !way) return;
    if (way === "inn") { decide({ item, way: "write", customer: id }); return; }
    if (way === "restore") { restore(item, id); return; }
    if (item.reason === "ambiguous" && item.candidates.some((row) => row.id === id)) {
      if (item.projects.length > 1) decide({ item, way: "split", customer: id }); else press(item, ...claimed(item, id, item.projects));
    } else press(item, ...claimed(item, id));
  }
  /** Заказчик в архиве: вернуть и тут же отнести к нему проекты с этим названием — иначе они ждали бы следующего сохранения. */
  function restore(item: LooseName, id: string) {
    const customer = rows?.find((row) => row.id === id);
    if (!customer) return;
    press(item, async () => {
      const back = await customersApi.archive(customer, false);
      changed(back.customer, true);
      const answer = await customersApi.claimName(id, item.name).catch((reason) => {
        throw new ApiError(`Заказчик возвращён; название не отнесено: ${failureText(reason, "сбой ERP")}`, reason instanceof ApiError ? reason.status : 0);
      });
      return { ...answer, notice: answer.notice ?? back.notice };
    }, (now) => `Возвращён из архива: ${linked(item, now)}`, ({ customer: now }) => ({ way: "archive", customer: now, name: item.name }));
  }
  /** ИНН с проекта — заказчику: форма открыта с ним, сохраняет человек; название после этого находит заказчика само. */
  const writeInn = (item: LooseName, id: string, fields: Record<string, string>) => settleName(item, async () => {
    let customer = rows?.find((row) => row.id === id);
    const restored = Boolean(customer?.archived_at);
    if (customer?.archived_at) { customer = (await customersApi.archive(customer, false)).customer; changed(customer, true); }
    if (!customer) throw new ApiError("Заказчика нет в списке: обновите страницу", 404);
    return customersApi.edit(customer, nullable(fields, "inn", "kpp", "default_terms")).catch((reason) => {
      throw restored ? new ApiError(`Заказчик возвращён из архива, а ИНН не вписан: ${failureText(reason, "сбой ERP")}`, reason instanceof ApiError ? reason.status : 0) : reason;
    });
  }, (now) => {
    const his = item.projects.filter((project) => now.projects.includes(project)).length;
    return `${now.inn === innInName(item.name) ? `ИНН вписан: ${now.name}` : `Сохранено: ${now.name}, другой ИНН`}${his ? `, ${his === 1 ? "отнесён" : "отнесено"} ${countLabel(his, PROJECTS)}` : item.projects.length ? "; проекты остались в списке" : ""}`;
  });
  /** Действие без заказчика в ответе: итог или отказ — в строке итога, список перечитан. */
  async function simply(operation: () => Promise<Said>) {
    if (busy) return;
    decide(null);
    setBusy(true); setNotice("");
    try { setSaid(await operation()); } catch (reason) { setSaid({ tone: "danger", text: failureText(reason, "Не сохранено") }); }
    finally { setBusy(false); reread(); }
  }
  const dismiss = (item: LooseName) => simply(async () => {
    const { id } = await customersApi.dismissName(item.name);
    return { tone: "ok", text: `Не заказчик: ${item.name}. Название убрано из списка`, undo: { way: "reopen", id, name: item.name } };
  });
  const reopen = (id: string, name: string) => simply(async () => { await customersApi.reopenName(id); return { tone: "ok", text: `Снова в списке: ${name}` }; });
  /** «Отменить» в строке итога — только то решение, о котором она говорит. */
  function undoLast(undo: Undo) {
    if (undo.way === "reopen") return reopen(undo.id, undo.name);
    return simply(async () => {
      const { customer, notice: note } = undo.way === "name" ? await customersApi.releaseName(undo.customer.id, undo.undo) : await customersApi.archive(undo.customer, true);
      changed(customer);
      if (note) setNotice(note);
      return { tone: "ok", text: undo.way === "archive" ? `Отменено: ${customer.name} — в архиве, название «${undo.name}» снова в списке`
        : `Отменено: ${undo.undo.projects ? `${countLabel(undo.undo.projects.length, PROJECTS)} больше не у заказчика` : `название «${undo.undo.source}» снято с заказчика`} ${customer.name}` };
    });
  }
  /** Проекты, записанные за архивным, — насовсем тому, у кого они видны. */
  async function takeLent(customer: Customer, index: number) {
    const item = customer.lent[index];
    if (busy || !item) return;
    setBusy(true); setLentError(""); setSaid(null);
    try {
      const answer = await customersApi.claimName(customer.id, item.source, item.projects);
      changed(answer.customer);
      setSaid({ tone: "ok", text: `Отнесено: ${item.name}, в архиве → ${answer.customer.name}, ${countLabel(item.projects.length, PROJECTS)}`, customer: customer.id, undo: nameUndo(answer) });
      if (!answer.customer.lent.length) setLentTo("");
    } catch (reason) { setLentError(failureText(reason, "Не сохранено")); } finally { setBusy(false); reread(); }
  }

  const [width] = useState(() => window.innerWidth);
  const anyLent = Boolean(rows?.some((row) => row.lent.length > 0));
  const columns = useMemo(() => columnsOf((row) => open(row.id), canEdit, width, anyLent ? (row) => { setLentError(""); setLentTo(row.id); } : null), [open, canEdit, width, anyLent]);
  const shown = useMemo(() => (rows ?? []).filter(FILTERS.find((item) => item.key === filter)?.test ?? (() => false)), [rows, filter]);
  // Пустой архив места в строке не занимает; на ноутбуке у названий короткая подпись — всё помещается одной строкой.
  const chips = rows && <>{FILTERS.filter((item) => item.key !== "archive" || filter === "archive" || rows.some(item.test)).map((item) => <button type="button" key={item.key} className={`calendar-chip${filter === item.key ? " active" : ""}`} aria-pressed={filter === item.key}
    onClick={() => setFilter(item.key)}>{item.label} · {rows.filter(item.test).length}</button>)}
    {(names?.length || dismissed?.length || filter === NAMES) ? <button type="button" className={`calendar-chip${names?.length ? " cust-loose" : ""}${filter === NAMES ? " active" : ""}`} aria-pressed={filter === NAMES}
      title="Названия на проектах и отправках, за которыми нет заказчика" onClick={() => setFilter(NAMES)}>{width < 1600 ? "Без заказчика" : "Названия без заказчика"} · {names?.length ?? "…"}</button> : null}</>;
  const primary = canEdit && <button type="button" className="primary small" onClick={() => startCreating(true)}>+ Заказчик</button>;

  const target = deciding && "customer" in deciding ? rows?.find((row) => row.id === deciding.customer) : undefined;
  const lender = canEdit && lentTo ? rows?.find((row) => row.id === lentTo) : undefined;

  return <section className="page customers-page">
    <header className="page-head"><h1>Заказчики</h1></header>
    {error && <div className="error-banner" role="alert">{error} <button type="button" className="link-button cust-inline" onClick={() => setAttempt((count) => count + 1)}>Повторить</button></div>}
    {refused.map((item) => <div key={item.id} className="error-banner cust-banner" role="alert"><span>{item.text}</span><button type="button" className="secondary small" onClick={() => settle(item.id)}>Понятно</button></div>)}
    {namesError && rows !== null && <div className="error-banner" role="alert">Названия без заказчика не загрузились: {namesError} <button type="button" className="link-button cust-inline" onClick={() => void readNames()}>Повторить</button></div>}
    {notice && <div className="warning-inline cust-banner" role="status"><span>{notice}</span><button type="button" className="secondary small" onClick={() => setNotice("")}>Понятно</button></div>}
    {(filter === NAMES || said) && <p className="cust-status" role={said?.tone === "danger" ? "alert" : "status"}>{said ? <><span className={`tone-${said.tone}`}>{said.text}</span>
      {said.undo && canEdit && <> <HandKey className="link-button cust-inline" disabled={busy} onPress={() => void undoLast(said.undo!)}>Отменить</HandKey></>}
      {said.customer && <> <button type="button" className="link-button cust-inline" onClick={() => open(said.customer!)}>Открыть карточку</button></>}</> : <span className="muted">Так написано на проектах и отправках, а действующего заказчика за этим нет.</span>}</p>}
    {/* Не загрузилось — таблицы нет: пустая сказала бы «заказчиков нет». */}
    {rows === null ? !error && <div className="empty">Загрузка…</div>
      : filter === NAMES ? names === null ? !namesError && <div className="empty">Загрузка…</div>
        : <CustomerNames names={names} dismissed={dismissed} customers={rows} canEdit={canEdit} canOpenProjects={canSee(principal, "projects")} busy={busy} chips={chips} primary={primary}
            onOpen={open} onCreate={(item) => decide({ item, way: "create" })} onPick={(item, way) => decide({ item, way })} onAct={act}
            onDismiss={(item) => void dismiss(item)} onReopen={(item: DismissedName) => void reopen(item.id, item.name)} />
      : <DataTable frame label="Заказчики" storageKey="shipping-customers:v2" rows={shown} columns={columns} rowKey={(row) => row.id} exportName="Заказчики" renderAll
          searchPlaceholder="Название, ИНН, № проекта или получатель" searchText={searchText} emptyText={EMPTY_TEXT[filter]}
          onRowClick={(row) => open(row.id)} rowTitle={(row) => `Открыть: ${row.name}`}
          chips={chips} primary={primary} />}
    {opened && <CustomerCard key={opened.id} id={opened.id} title={rows?.find((row) => row.id === opened.id)?.name ?? "Заказчик"} notice={opened.notice}
      canEdit={canEdit} canOpenProjects={canSee(principal, "projects")} close={close} onChanged={changed} onLateRefusal={(text) => settle(opened.id, text)} />}
    {deciding?.way === "create" && <RequisitesForm key={deciding.item.name} title="Завести заказчика" action="Завести заказчика" creating close={() => decide(null)}
      source={{ name: nameWithoutInn(deciding.item.name), inn: innInName(deciding.item.name) }} customers={rows ?? []}
      near={{ caption: "Это он", can: (id) => candidatesOf(deciding.item, rows ?? []).some((row) => row.id === id && row.act === "same"), run: (id) => act(deciding.item, id, "same") }}
      save={(fields) => settleName(deciding.item, () => customersApi.fromName(deciding.item.name, filled(fields)), (now) => `Заведён: ${linked(deciding.item, now)}`,
        ({ customer }) => ({ way: "archive", customer, name: deciding.item.name }))} />}
    {deciding?.way === "same" && rows && <PickCustomerWindow key={deciding.item.name} source={deciding.item.name} similar={candidatesOf(deciding.item, rows).map((row) => row.id)}
      customers={rows.filter((row) => !row.archived_at)} close={() => decide(null)} save={(customer) => settleName(deciding.item, ...claimed(deciding.item, customer.id))} />}
    {deciding?.way === "inn" && rows && <PickCustomerWindow key={deciding.item.name} source={deciding.item.name} inn={innInName(deciding.item.name)} similar={candidatesOf(deciding.item, rows).map((row) => row.id)}
      customers={rows.filter((row) => !row.archived_at && !row.inn)} close={() => decide(null)} save={(customer) => decide({ item: deciding.item, way: "write", customer: customer.id })} />}
    {deciding?.way === "write" && target && <RequisitesForm key={`${deciding.item.name}:${target.id}`} customer={target} inn={innInName(deciding.item.name)} close={() => decide(null)}
      title={`Вписать ИНН: ${target.name}`} action={target.archived_at ? "Вернуть из архива и сохранить" : "Сохранить"} save={(fields) => writeInn(deciding.item, target.id, fields)} />}
    {deciding?.way === "split" && target && <TakeProjectsWindow key={`${deciding.item.name}:${target.id}`} source={deciding.item.name} projects={deciding.item.projects} customer={target} close={() => decide(null)}
      save={(projects) => settleName(deciding.item, ...claimed(deciding.item, target.id, projects))} />}
    {lender && lender.lent.length > 0 && <LentWindow customer={lender} busy={busy} error={lentError} take={(index) => void takeLent(lender, index)} close={() => setLentTo("")} />}
    {creating && <RequisitesForm title="Новый заказчик" action="Завести заказчика" creating close={() => startCreating(false)} customers={rows ?? []}
      near={{ caption: "Открыть карточку", can: () => true, run: (id) => { startCreating(false); open(id); } }} save={async (fields) => {
      const own = creation.current;
      const answer = await customersApi.create(filled(fields))
        .catch((reason) => { if (own !== creation.current) settle("new", lateRefusal(fields.name, reason)); throw reason; });
      changed(answer.customer); settle("new");
      if (own !== creation.current) return;
      startCreating(false); open(answer.customer.id, answer.notice);
    }} />}
  </section>;
}
