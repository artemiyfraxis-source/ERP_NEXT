import { Fragment, useEffect, useRef, useState, type MouseEvent as ReactMouseEvent, type ReactNode } from "react";
import { ApiError, failureText } from "./api";
import { auditActorName, auditDetails, auditEventName } from "./auditLabels";
import { termsText } from "./carriers";
import { AddressForm, ContactForm, nullable, RequisitesForm, SameWindow } from "./CustomerForms";
import {
  contactText, customersApi, isPickupText, recordText, valueText,
  type Customer, type CustomerAddress, type CustomerAnswer, type CustomerContact, type CustomerEvent, type CustomerHistory, type CustomerValue, type Fields, type RecordKind,
} from "./customersApi";
import { DataTable, type DataColumn } from "./DataTable";
import { formatDay } from "./format";
import { openPlace } from "./navigation";
import { PageWindow } from "./PageWindow";
import { formatServerDateTime, viewerDay } from "./serverTime";
import { useConfirm } from "./useConfirm";
import "./customers.css";

/* Карточка заказчика (владелец 25.12.2026: «этот справочник должен быть головой»): реквизиты, «Не разобрано» с действиями в
   строке, адреса, получатели, проекты и отправки, история. Ответ команды — заказчик целиком; чужая правка — отказ сервера и
   перечитанная карточка, а не запись поверх. */

type Kind = RecordKind;
type OpenForm =
  | { kind: "requisites" }
  | { kind: Kind; record?: CustomerAddress | CustomerContact; value?: CustomerValue; error?: string }
  | { kind: "same"; value: CustomerValue };
interface Say { tone: "ok" | "danger"; text: string; undo?: string }

const VALUE_WORDS = { address: "Адрес", contact: "Получатель", carrier: "ТК" };
const KIND_ORDER = { address: 0, contact: 1, carrier: 2 };
const dash = <span className="muted">—</span>;
export const dayOf = (moment: string | null) => (moment ? formatDay(viewerDay(moment)) : "");
/** Отказ, пришедший после закрытия окна. Сервер отказал — не сохранено; связь оборвалась — записалось ли, неизвестно. */
export const lateRefusal = (name: string, reason: unknown) => reason instanceof ApiError && reason.status < 500
  ? `Не сохранено. ${name}: ${reason.message}` : `${name}: ${failureText(reason, "сбой ERP")}. Откройте карточку и проверьте, записалось ли`;
export const verifiedText = (customer: Customer) => (customer.verified_at ? [customer.verified_by, dayOf(customer.verified_at)].filter(Boolean).join(", ") : "");

/** Ссылка на соседний раздел: обычная для Ctrl+щелчка, без перезагрузки — для простого. */
export function PlaceLink({ section, params, children }: { section: string; params: Record<string, string>; children: ReactNode }) {
  return <a href={`?${new URLSearchParams({ section, ...params })}`} onClick={(event: ReactMouseEvent) => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.button !== 0) return;
    event.preventDefault(); openPlace(section, params);
  }}>{children}</a>;
}

function Block({ title, count, add, onAdd, disabled, id, children }: {
  title: string; count: number; add?: string; onAdd?: () => void; disabled?: boolean; id?: string; children: ReactNode;
}) {
  return <section className="cust-block" id={id} aria-label={title}>
    <div className="cust-block-head"><h3>{title}</h3><span className="page-count">{count}</span>
      {onAdd && <button type="button" className="secondary small" disabled={disabled} onClick={onAdd}>{add}</button>}</div>
    {children}
  </section>;
}

const Rows = <T extends { id: string }>({ label, rows, columns }: { label: string; rows: T[]; columns: Array<DataColumn<T> | false> }) =>
  <DataTable label={label} rows={rows} columns={columns.filter((column): column is DataColumn<T> => Boolean(column))} rowKey={(row) => row.id} compactBelow={Infinity} renderAll />;

export function CustomerCard({ id, title, canEdit, canOpenProjects, notice: given = null, close, onChanged, onLateRefusal }: {
  id: string; title: string; canEdit: boolean; canOpenProjects: boolean;
  /** Замечание сервера о только что заведённом заказчике. */
  notice?: string | null; close: () => void; /** `saved` — ответ удавшейся команды, а не перечитанная карточка. */
  onChanged: (customer: Customer, saved?: boolean) => void;
  /** Карточку закрыли раньше ответа, а сервер отказал: показать на реестре — человек считает, что записалось. */
  onLateRefusal: (text: string) => void;
}) {
  const [customer, setCustomer] = useState<Customer | null>(null);
  const [loadError, setLoadError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [tab, setTab] = useState<"card" | "history">("card");
  const [form, setForm] = useState<OpenForm | null>(null);
  const [notice, setNotice] = useState(given);
  const [say, setSay] = useState<Say | null>(null);
  const [busy, setBusy] = useState(false);
  const running = useRef(false);
  const latest = useRef<Customer | null>(null);
  const live = useRef(true);
  const [confirm, confirmWindow] = useConfirm();
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);

  useEffect(() => {
    let current = true;
    setLoadError("");
    customersApi.get(id).then((found) => { if (current) { setCustomer(found); onChanged(found); } })
      .catch((reason) => { if (current) setLoadError(failureText(reason, "Не удалось загрузить заказчика")); });
    return () => { current = false; };
  }, [id, attempt]); // eslint-disable-line react-hooks/exhaustive-deps -- onChanged только обновляет строку реестра

  /** Одна команда за раз. Отказ о чужой правке и обрыв связи (записалось ли — неизвестно) перечитывают карточку. */
  async function run(operation: () => Promise<CustomerAnswer>): Promise<Customer | null> {
    if (running.current) return null;
    running.current = true;
    setBusy(true); setSay(null);
    try {
      const answer = await operation();
      onChanged(answer.customer, true);
      if (!live.current) return null;
      setCustomer(answer.customer);
      if (answer.notice) setNotice(answer.notice);
      return answer.customer;
    } catch (reason) {
      const late = () => { onLateRefusal(lateRefusal(customer?.name ?? title, reason)); return null; };
      if (!live.current) return late();
      if (!(reason instanceof ApiError) || reason.status === 409 || reason.status === 404) {
        const fresh = await customersApi.get(id).catch(() => null);
        if (fresh) {
          onChanged(fresh);
          if (!live.current) return late();
          setCustomer(fresh); latest.current = fresh;
          // Обновлять человеку уже нечего: свежая карточка перед ним.
          if (reason instanceof ApiError) throw new ApiError(reason.message.replace(/: обновите данные$/, ". Показаны свежие данные"), reason.status, reason.detail);
        }
      }
      if (!live.current) return late();
      throw reason;
    } finally {
      running.current = false;
      if (live.current) setBusy(false);
    }
  }

  /** Команда кнопкой в строке: ответ и отказ — в нижней строке окна, список под рукой не сдвигается. */
  async function act(operation: () => Promise<CustomerAnswer>, done: (now: Customer) => string, undo?: string) {
    try {
      const now = await run(operation);
      if (now) setSay({ tone: "ok", text: done(now), undo });
    } catch (reason) {
      if (live.current) setSay({ tone: "danger", text: failureText(reason, "Не сохранено") });
    }
  }
  /** То же из окна правки: отказ остаётся в окне, у своего поля. */
  async function submit(operation: () => Promise<CustomerAnswer>, done: string, undo?: string) {
    latest.current = null;
    try {
      const now = await run(operation);
      if (now) { setForm(null); setSay({ tone: "ok", text: done, undo }); }
    } catch (reason) {
      // Накопленного значения больше нет: разбирать в окне нечего — оно закрывается со словами сервера.
      const value = form && "value" in form ? form.value : undefined;
      if (!value || !latest.current || (latest.current as Customer).unsorted.some((item) => item.id === value.id)) throw reason;
      setForm(null); setSay({ tone: "danger", text: failureText(reason, "Не сохранено") });
    }
  }

  const mayEdit = canEdit && customer !== null && !customer.archived_at;
  const unsorted = customer ? [...customer.unsorted].sort((a, b) => KIND_ORDER[a.kind] - KIND_ORDER[b.kind]) : [];

  function startSorting() {
    setTab("card");
    // После отрисовки вкладки: фокус — на первом действии списка.
    requestAnimationFrame(() => {
      const block = document.getElementById("customer-unsorted");
      block?.scrollIntoView?.({ block: "start" });
      block?.querySelector<HTMLElement>(".cust-acts button")?.focus();
    });
  }

  async function addValue(owner: Customer, value: CustomerValue) {
    const makesMain = value.kind !== "carrier" && !(value.kind === "address" ? owner.address_records : owner.contact_records).some((item) => item.main);
    try {
      const now = await run(() => customersApi.addValue(owner, value));
      if (now) setSay({ tone: "ok", undo: value.id, text: value.kind === "carrier" ? `ТК по умолчанию: ${now.default_carrier}`
        : `${VALUE_WORDS[value.kind]} добавлен в справочник${makesMain ? " и сделан основным" : ""}: ${valueText(value)}` });
    } catch (reason) {
      if (!live.current) return;
      const refusal = failureText(reason, "Не сохранено");
      // Значение с ошибкой («уточнить» вместо телефона) — исправить и добавить тут же.
      if (value.kind !== "carrier" && reason instanceof ApiError && reason.status === 422) setForm({ kind: value.kind, value, error: refusal });
      else setSay({ tone: "danger", text: refusal });
    }
  }

  function putBack(owner: Customer, value: CustomerValue) {
    const archivedNow = (now: Customer) => {
      const before = [...owner.address_records, ...owner.contact_records].find((item) => item.id === value.record_id);
      const after = [...now.address_records, ...now.contact_records].find((item) => item.id === value.record_id);
      return Boolean(before && !before.archived_at && after?.archived_at);
    };
    return act(() => customersApi.returnValue(owner, value), (now) => `Снова в «Не разобрано»: ${valueText(value)}${archivedNow(now) ? ". Запись, сделанная из него, убрана в архив"
      : value.kind === "carrier" && owner.default_carrier && !now.default_carrier ? ". ТК по умолчанию снята" : ""}`);
  }

  async function archiveRecord(owner: Customer, kind: Kind, record: CustomerAddress | CustomerContact) {
    const what = recordText(owner, record.id);
    if (!await confirm({ title: kind === "address" ? "Убрать адрес в архив?" : "Убрать получателя в архив?", action: "Убрать в архив", danger: true,
      text: <p>{what}. В новые отправки он больше не предлагается, прежние отправки остаются как есть. Вернуть можно в «В архиве» под списком.</p> })) return;
    await act(() => customersApi.archiveRecord(owner, kind, record, true), () => `В архиве: ${what}`);
  }

  async function archiveCustomer(owner: Customer) {
    if (!await confirm({ title: `Убрать в архив: ${owner.name}?`, action: "Убрать в архив", danger: true,
      text: <p>Из списка заказчик уйдёт, его проекты и отправки останутся как есть. Вернуть можно из отбора «В архиве».</p> })) return;
    await act(() => customersApi.archive(owner, true), () => "Заказчик в архиве");
  }

  const undoing = say?.undo ? customer?.sorted.find((value) => value.id === say.undo) : undefined;

  return <><PageWindow label={`Заказчик ${customer?.name ?? title}`} size="table" close={close} scanRefusal="Скан не принят: в карточке заказчика ничего не сканируют.">
    <section className="panel cust-card">
      <header className="cust-head">
        <div className="cust-title"><h2>{customer?.name ?? title}</h2><p>Справочники · Заказчики</p></div>
        {mayEdit && <button type="button" className="secondary" disabled={busy} onClick={() => setForm({ kind: "requisites" })}>Изменить…</button>}
        <button type="button" className="cust-x td-x" aria-label="Закрыть" title="Закрыть (Esc)" onClick={close}>×</button>
      </header>
      {/* Строка разобрана — на её место встаёт следующая: второй щелчок двойного её не трогает. */}
      <div className="cust-body" onClickCapture={(event) => { if (event.detail > 1 && (event.target as Element).closest(".cust-acts")) { event.preventDefault(); event.stopPropagation(); } }}>
        {loadError ? <div className="error-banner" role="alert">{loadError} <button type="button" className="link-button cust-inline" onClick={() => setAttempt((count) => count + 1)}>Повторить</button></div>
          : !customer ? <div className="empty">Загрузка…</div> : <>
            {customer.archived_at && <div className="warning-inline cust-banner"><span>В архиве с {dayOf(customer.archived_at)}: в списке не показывается, правка закрыта</span>
              {canEdit && <button type="button" className="primary small" disabled={busy} onClick={() => void act(() => customersApi.archive(customer, false), () => "Заказчик возвращён из архива")}>Вернуть из архива</button>}</div>}
            {notice && <div className="warning-inline cust-banner" role="status"><span>{notice}</span><button type="button" className="secondary small" onClick={() => setNotice(null)}>Понятно</button></div>}
            <Strip customer={customer} unsorted={unsorted.length} mayEdit={mayEdit} busy={busy} onSort={startSorting}
              onVerify={(verified) => void act(() => customersApi.edit(customer, { verified }), () => verified ? "Заказчик проверен" : "Отметка о проверке снята")} />
            <Notes customer={customer} />
            <div className="seg-tabs" role="tablist" aria-label="Карточка заказчика">
              <button type="button" role="tab" aria-selected={tab === "card"} className={tab === "card" ? "on" : ""} onClick={() => setTab("card")}>Карточка</button>
              <button type="button" role="tab" aria-selected={tab === "history"} className={tab === "history" ? "on" : ""} onClick={() => setTab("history")}>История</button>
            </div>
            {tab === "history" ? <History customer={customer} /> : <>
              {unsorted.length > 0 && <Block title="Не разобрано" count={unsorted.length} id="customer-unsorted">
                <Unsorted customer={customer} rows={unsorted} mayEdit={mayEdit} canOpenProjects={canOpenProjects} busy={busy} onAdd={(value) => void addValue(customer, value)}
                  onSame={(value) => setForm({ kind: "same", value })}
                  onHide={(value) => void act(() => customersApi.hideValue(customer, value), () => `Убрано: ${valueText(value)}`, value.id)} />
              </Block>}
              <Sorted customer={customer} mayEdit={mayEdit} busy={busy} onReturn={(value) => void putBack(customer, value)} />
              <Records kind="address" customer={customer} mayEdit={mayEdit} busy={busy} open={(record) => setForm({ kind: "address", record })}
                main={(record) => void act(() => customersApi.mainRecord(customer, "address", record), () => `Основной адрес: ${recordText(customer, record.id)}`)}
                archive={(record) => void archiveRecord(customer, "address", record)}
                restore={(record) => void act(() => customersApi.archiveRecord(customer, "address", record, false), () => `Адрес возвращён из архива: ${recordText(customer, record.id)}`)} />
              <Records kind="contact" customer={customer} mayEdit={mayEdit} busy={busy} open={(record) => setForm({ kind: "contact", record })}
                main={(record) => void act(() => customersApi.mainRecord(customer, "contact", record), () => `Основной получатель: ${recordText(customer, record.id)}`)}
                archive={(record) => void archiveRecord(customer, "contact", record)}
                restore={(record) => void act(() => customersApi.archiveRecord(customer, "contact", record, false), () => `Получатель возвращён из архива: ${recordText(customer, record.id)}`)} />
              <Places customer={customer} canOpenProjects={canOpenProjects} />
            </>}
          </>}
      </div>
      {customer && <footer className="cust-foot">
        {mayEdit && <button type="button" className="link-button cust-inline tone-danger" disabled={busy} onClick={() => void archiveCustomer(customer)}>В архив…</button>}
        <span className="cust-say" role={say?.tone === "danger" ? "alert" : "status"}>
          {say ? <><span className={`tone-${say.tone}`}>{say.text}</span>{undoing && mayEdit && <> <button type="button" className="link-button cust-inline" disabled={busy}
            onClick={() => void putBack(customer, undoing)}>Вернуть в «Не разобрано»</button></>}</>
            : !canEdit ? <span className="muted">Только просмотр: правит тот, у кого есть правка «Отгрузки»</span>
              : customer.archived_at ? <span className="muted">Правка закрыта: сначала верните заказчика из архива</span> : null}
        </span>
      </footer>}
      {customer && form && <Forms customer={customer} form={form} close={() => setForm(null)} submit={submit} />}
    </section>
  </PageWindow>{confirmWindow}</>;
}

/** Полоса фактов и одна главная кнопка следующего шага: разобрать накопленное, затем отметить проверенным. */
function Strip({ customer, unsorted, mayEdit, busy, onSort, onVerify }: {
  customer: Customer; unsorted: number; mayEdit: boolean; busy: boolean; onSort: () => void; onVerify: (verified: boolean) => void;
}) {
  const verified = verifiedText(customer);
  const link = (caption: string, value: boolean) => <button type="button" className="link-button cust-inline" disabled={busy} onClick={() => onVerify(value)}>{caption}</button>;
  const facts: Array<[string, ReactNode, boolean]> = [
    ["ИНН", customer.inn ?? "без ИНН", Boolean(customer.inn)],
    ["КПП", customer.kpp ?? "—", Boolean(customer.kpp)],
    ["Проверка", <>{verified || "не\u00a0проверен"}{mayEdit && verified ? <> {link("Снять отметку", false)}</> : mayEdit && unsorted > 0 ? <> {link("Отметить", true)}</> : null}</>, Boolean(verified)],
    ["Способ доставки", termsText(customer.default_terms) || "не задан", Boolean(customer.default_terms)],
    ["ТК по умолчанию", customer.default_carrier || (customer.default_terms === "САМОВЫВОЗ" ? "—" : "не задана"), Boolean(customer.default_carrier)],
    ["Отправок", customer.shipments_count ?? "—", customer.shipments_count !== null],
    ["Последняя отправка", formatDay(customer.last_shipped_at) || "—", Boolean(customer.last_shipped_at)],
  ];
  return <div className="cust-strip">
    <dl className="cust-facts">{facts.map(([title, value, known]) => <div key={title}><dt>{title}</dt><dd className={known ? undefined : "dim"}>{value}</dd></div>)}</dl>
    {mayEdit && (unsorted > 0 || !verified) && <div className="cust-next">{unsorted > 0
      ? <button type="button" className="primary" onClick={onSort}>Разобрать накопленное · {unsorted}</button>
      : <button type="button" className="primary" disabled={busy} onClick={() => onVerify(true)}>Отметить проверенным</button>}</div>}
  </div>;
}

function Notes({ customer }: { customer: Customer }) {
  const former = customer.names.filter((name) => name !== customer.name);
  if (!customer.comment && !former.length) return null;
  return <div className="cust-notes">
    {customer.comment && <p>Комментарий: {customer.comment}</p>}
    {former.length > 0 && <p className="muted">Ещё называют или называли: {former.join("; ")}</p>}
  </div>;
}

/** Почему у накопленного нет «Добавить»: самовывоз — способ доставки, а ТК по умолчанию уже другая. */
function refusalOf(customer: Customer, value: CustomerValue): string {
  if (isPickupText(value.value)) return `способ доставки, не ${{ address: "адрес", contact: "получатель", carrier: "ТК" }[value.kind]}`;
  const chosen = customer.default_carrier;
  return value.kind === "carrier" && chosen && chosen.toLowerCase() !== value.value.trim().toLowerCase() ? `по умолчанию уже ${chosen}` : "";
}

function Unsorted({ customer, rows, mayEdit, canOpenProjects, busy, onAdd, onSame, onHide }: {
  customer: Customer; rows: CustomerValue[]; mayEdit: boolean; canOpenProjects: boolean; busy: boolean;
  onAdd: (value: CustomerValue) => void; onSame: (value: CustomerValue) => void; onHide: (value: CustomerValue) => void;
}) {
  const hasRecords = { address: customer.address_records.some((item) => !item.archived_at), contact: customer.contact_records.some((item) => !item.archived_at), carrier: false };
  return <Rows label="Не разобрано" rows={rows} columns={[
    { key: "value", title: "Накопленное значение", value: (row) => row.value, wrap: true, grow: true, minWidth: 190,
      render: (row) => { const why = refusalOf(customer, row); return <>{row.value}{why && <span className="cust-why"> — {why}</span>}</>; } },
    { key: "kind", title: "Вид", value: (row) => VALUE_WORDS[row.kind] },
    { key: "phone", title: "Телефон", value: (row) => row.extra },
    { key: "uses", title: "Раз", hint: "Сколько раз значение стояло в карточках и отправках", value: (row) => row.uses, numeric: true },
    { key: "project", title: "Проект", hint: "Последний проект с этим значением", value: (row) => row.last_project,
      render: (row) => !row.last_project ? dash : canOpenProjects ? <PlaceLink section="projects" params={{ project: row.last_project }}>{row.last_project}</PlaceLink> : row.last_project },
    mayEdit && { key: "acts", title: "Действия", export: false, align: "right", value: () => "", render: (row) => <span className="cust-acts">
      {!refusalOf(customer, row) && <button type="button" className="secondary small" disabled={busy} onClick={() => onAdd(row)}>{row.kind === "carrier" ? "Сделать ТК по умолчанию" : "Добавить в справочник"}</button>}
      {hasRecords[row.kind] && !isPickupText(row.value) && <button type="button" className="link-button" disabled={busy} onClick={() => onSame(row)}>Это то же, что…</button>}
      <button type="button" className="link-button quiet" disabled={busy} aria-label={`Убрать: ${valueText(row)}`} onClick={() => onHide(row)}>Убрать</button></span> },
  ]} />;
}

function Sorted({ customer, mayEdit, busy, onReturn }: { customer: Customer; mayEdit: boolean; busy: boolean; onReturn: (value: CustomerValue) => void }) {
  if (!customer.sorted.length) return null;
  const decision = (value: CustomerValue) => value.decision === "hidden" ? "убрано"
    : value.kind === "carrier" ? "выбрана ТК по умолчанию"
      : `${value.decision === "same" ? "то же, что" : "добавлено"}: ${recordText(customer, value.record_id) || "запись справочника"}`;
  return <details className="cust-more"><summary>Разобрано · {customer.sorted.length}</summary>
    <Rows label="Разобрано" rows={customer.sorted} columns={[
      { key: "value", title: "Накопленное значение", value: valueText, wrap: true, grow: true, minWidth: 190 },
      { key: "kind", title: "Вид", value: (row) => VALUE_WORDS[row.kind] },
      { key: "decision", title: "Решение", value: decision, wrap: true, grow: true, minWidth: 190 },
      { key: "by", title: "Кто", value: (row) => row.decided_by },
      { key: "when", title: "Когда", value: (row) => dayOf(row.decided_at) },
      mayEdit && { key: "acts", title: "Действия", export: false, align: "right", value: () => "", render: (row) => <span className="cust-acts">
        <button type="button" className="link-button" disabled={busy} aria-label={`Вернуть: ${valueText(row)}`} onClick={() => onReturn(row)}>Вернуть</button></span> },
    ]} /></details>;
}

function Records({ kind, customer, mayEdit, busy, open, main, archive, restore }: {
  kind: Kind; customer: Customer; mayEdit: boolean; busy: boolean; open: (record?: CustomerAddress | CustomerContact) => void;
  main: (record: CustomerAddress | CustomerContact) => void; archive: (record: CustomerAddress | CustomerContact) => void; restore: (record: CustomerAddress | CustomerContact) => void;
}) {
  type Row = CustomerAddress & CustomerContact;
  const isAddress = kind === "address";
  const all = (isAddress ? customer.address_records : customer.contact_records) as Row[];
  const rows = all.filter((item) => !item.archived_at).sort((a, b) => Number(b.main) - Number(a.main));
  const archived = all.filter((item) => item.archived_at);
  const [title, one] = isAddress ? ["Адреса", "Адрес"] : ["Получатели", "Получатель"];
  const own: DataColumn<Row>[] = isAddress ? [
    { key: "text", title: "Адрес", value: (row) => row.text, wrap: true, grow: true, minWidth: 190 },
    { key: "consignee", title: "Грузополучатель", value: (row) => row.consignee, wrap: true, width: 150 },
    { key: "comment", title: "Комментарий", value: (row) => row.comment, wrap: true, width: 160 },
  ] : [
    { key: "person", title: "Получатель", value: (row) => row.person, wrap: true, width: 170 },
    { key: "phone", title: "Телефон", value: (row) => row.phone },
    { key: "address", title: "Адрес", value: (row) => recordText(customer, row.address_id), wrap: true, grow: true, minWidth: 190 },
  ];
  const acts = (render: (row: Row) => ReactNode): DataColumn<Row> => ({ key: "acts", title: "Действия", export: false, align: "right", value: () => "", render: (row) => <span className="cust-acts">{render(row)}</span> });
  return <Block title={title} count={rows.length} add={`+ ${one}`} disabled={busy} onAdd={mayEdit ? () => open() : undefined}>
    {rows.length > 0 ? <Rows label={title} rows={rows} columns={[...own,
      { key: "main", title: "Основной", value: (row) => row.main ? "основной" : "", render: (row) => row.main ? <span className="cust-chip">основной</span>
        : mayEdit ? <button type="button" className="link-button cust-inline" disabled={busy} aria-label={`Сделать основным: ${recordText(customer, row.id)}`} onClick={() => main(row)}>Сделать основным</button> : dash },
      mayEdit && acts((row) => <><button type="button" className="link-button" disabled={busy} aria-label={`Изменить: ${recordText(customer, row.id)}`} onClick={() => open(row)}>Изменить…</button>
        <button type="button" className="link-button quiet" disabled={busy} aria-label={`В архив: ${recordText(customer, row.id)}`} onClick={() => archive(row)}>В архив…</button></>)]} />
      : <p className="cust-none">{isAddress ? "Адресов нет" : "Получателей нет"}{mayEdit ? customer.unsorted.some((value) => value.kind === kind) ? `: добавьте из накопленного выше или нажмите «+ ${one}»` : `: нажмите «+ ${one}»` : ""}</p>}
    {archived.length > 0 && <details className="cust-more"><summary>В архиве · {archived.length}</summary>
      <Rows label={`${title} в архиве`} rows={archived} columns={[...own, { key: "since", title: "В архиве с", value: (row) => dayOf(row.archived_at) },
        mayEdit && acts((row) => <button type="button" className="link-button" disabled={busy} aria-label={`Вернуть из архива: ${recordText(customer, row.id)}`} onClick={() => restore(row)}>Вернуть</button>)]} /></details>}
  </Block>;
}

function Places({ customer, canOpenProjects }: { customer: Customer; canOpenProjects: boolean }) {
  return <div className="cust-pair">
    <Block title="Проекты" count={customer.projects.length}>{customer.projects.length
      ? <ul className="cust-links">{customer.projects.map((project) => <li key={project}>{canOpenProjects ? <PlaceLink section="projects" params={{ project }}>{project}</PlaceLink> : project}</li>)}</ul>
      : <p className="cust-none">Проектов нет: появятся с карточкой проекта</p>}</Block>
    {customer.shipments && <Block title="Отправки" count={customer.shipments.length}>{customer.shipments.length
      ? <Rows label="Отправки" rows={customer.shipments} columns={[
        { key: "number", title: "№", value: (row) => row.number, render: (row) => <PlaceLink section="intake" params={{ shipment: row.id }}>{row.number}</PlaceLink> },
        { key: "status", title: "Состояние", value: (row) => row.status },
        { key: "shipped", title: "Отгружена", value: (row) => formatDay(row.shipped_at) },
        { key: "created", title: "Заведена", value: (row) => dayOf(row.created_at) },
      ]} /> : <p className="cust-none">Отправок ещё не было</p>}</Block>}
  </div>;
}

const VERIFIED = (details: Record<string, unknown>) => details.after_verified_by !== undefined && (details.after_verified_by ? "mark" : "unmark");
const VERIFIED_TITLES = { mark: "Заказчик отмечен проверенным", unmark: "Отметка «проверен» снята" };

/** Что сделано. Отметка о проверке приходит той же правкой заказчика — своё название у неё, когда больше ничего не менялось. */
export function historyTitle(event: CustomerEvent): string {
  const mark = VERIFIED(event.details);
  const alone = Object.keys(event.details).every((key) => key === "customer" || key.includes("verified"));
  return mark && alone ? VERIFIED_TITLES[mark] : auditEventName(event.event_type);
}

/** Детали события словами: «было → стало» одной строкой, вместо кодов и ключей записей — слова и текст записи. */
export function historyLines(event: CustomerEvent, customer: Customer): string[] {
  const shown = (key: string, value: unknown) => {
    const word = /default_terms$/.test(key) ? termsText(String(value ?? "")) : value;
    const line = auditDetails({ [key]: word }, event.event_type);
    const cut = line.indexOf(": ");
    return cut < 0 ? ["", ""] : [line.slice(0, cut), line.slice(cut + 2)];
  };
  const lines: string[] = [];
  const { kind, value: gathered, record, ...rest } = event.details;
  // Накопленное: «адрес: г. Тула…» вместо трёх строк «вид», «значение», «запись» с одним и тем же.
  if (kind) lines.push(`${shown("kind", kind)[1]}: ${String(gathered ?? "")}`);
  else if (gathered) lines.push(String(gathered));
  if (record && record !== gathered) lines.push(`запись справочника: ${String(record)}`);
  const mark = VERIFIED(event.details);
  if (mark === "unmark" && event.details.before_verified_by) lines.push(`отмечал: ${String(event.details.before_verified_by)}`);
  else if (mark && historyTitle(event) !== VERIFIED_TITLES[mark]) lines.push("отмечен проверенным");
  for (const [key, value] of Object.entries(rest)) {
    const [, when, base] = /^(?:(before|after)_)?(.+)$/.exec(key) ?? [];
    if (base === "customer" || base.startsWith("verified_") || when === "after") continue;
    if (base === "main") { lines.push("сделан основным"); continue; }
    const after = event.details[`after_${base}`];
    if (base === "address_id") { if (when) lines.push(`адрес: ${recordText(customer, String(value ?? "")) || "—"} → ${recordText(customer, String(after ?? "")) || "—"}`); continue; }
    const [label, was] = shown(key, value);
    const [afterLabel, now] = when ? shown(`after_${base}`, after) : ["", ""];
    if (!label && !afterLabel) continue;  // служебное: ключ записи, хеш, «true»
    lines.push(when ? `${(label || afterLabel).replace(/ (?:было|стало)$/, "")}: ${was || "—"} → ${now || "—"}` : `${label}: ${was}`);
  }
  return lines;
}

function History({ customer }: { customer: Customer }) {
  const [history, setHistory] = useState<CustomerHistory | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    setError("");
    customersApi.history(customer.id).then((found) => { if (live) setHistory(found); })
      .catch((reason) => { if (live) setError(failureText(reason, "Не удалось загрузить историю")); });
    return () => { live = false; };
  }, [customer, attempt]);  // новый ответ команды — новое событие
  if (error) return <div className="error-banner" role="alert">{error} <button type="button" className="link-button cust-inline" onClick={() => setAttempt((count) => count + 1)}>Повторить</button></div>;
  if (!history) return <div className="empty">Загрузка…</div>;
  if (!history.events.length) return <p className="cust-none">Изменений в справочнике ещё не было</p>;
  return <div className="cust-block">
    <Rows label="История" rows={history.events} columns={[
      { key: "when", title: "Когда", value: (row) => row.occurred_at, render: (row) => formatServerDateTime(row.occurred_at) },
      { key: "who", title: "Кто", value: (row) => auditActorName(row.actor) },
      { key: "what", title: "Что сделано", value: historyTitle, wrap: true, width: 200 },
      { key: "change", title: "Было → стало", value: (row) => historyLines(row, customer).join("; "), wrap: true, grow: true, minWidth: 240,
        render: (row) => { const lines = historyLines(row, customer); return lines.length ? <>{lines.map((line, index) => <Fragment key={index}>{index > 0 && <br />}{line}</Fragment>)}</> : dash; } },
    ]} />
    {history.more && <p className="muted cust-tail">Показаны последние {history.events.length}; более ранние — в «Системном журнале»</p>}
  </div>;
}

/** Значение из перечитанной карточки: у открытого окна — снимок, а его версию сервер мог уже сменить. */
const unsortedNow = (customer: Customer, value: CustomerValue) => customer.unsorted.find((item) => item.id === value.id) ?? value;

function Forms({ customer, form, close, submit }: {
  customer: Customer; form: OpenForm; close: () => void; submit: (operation: () => Promise<CustomerAnswer>, done: string, undo?: string) => Promise<void>;
}) {
  if (form.kind === "requisites") return <RequisitesForm customer={customer} title="Реквизиты заказчика" action="Сохранить" close={close} replace
    save={(changed) => submit(() => customersApi.edit(customer, nullable(changed, "inn", "kpp", "default_terms")), "Реквизиты сохранены")} />;
  if (form.kind === "same") {
    const records = (form.value.kind === "address" ? customer.address_records : customer.contact_records).filter((item) => !item.archived_at)
      .map((item) => ({ id: item.id, text: recordText(customer, item.id) }));
    return <SameWindow value={form.value} records={records} close={close}
      save={(record) => submit(() => customersApi.sameValue(customer, unsortedNow(customer, form.value), record), `Отнесено к записи: ${valueText(form.value)}`, form.value.id)} />;
  }
  const { kind, error } = form;
  const value = form.value && unsortedNow(customer, form.value);
  const [one, added] = kind === "address" ? ["адрес", "Новый адрес"] : ["получатель", "Новый получатель"];
  const all: Array<CustomerAddress | CustomerContact> = kind === "address" ? customer.address_records : customer.contact_records;
  const record = form.record && (all.find((item) => item.id === form.record!.id) ?? form.record);
  const save = (changed: Record<string, string>) => {
    const fields: Fields = nullable(changed, "address_id");
    if (record) return submit(() => customersApi.editRecord(customer, kind, record, fields), "Сохранено");
    if (value) return submit(() => customersApi.addValue(customer, value, fields), `Добавлено в справочник: ${changed.text ?? contactText({ person: changed.person, phone: changed.phone })}`, value.id);
    return submit(() => customersApi.addRecord(customer, kind, { ...fields, main: true }), `Добавлено в справочник: ${changed.text ?? contactText({ person: changed.person, phone: changed.phone })}`);
  };
  const shared = { title: record ? `Изменить ${kind === "address" ? one : "получателя"}` : added, action: record ? "Сохранить" : "Добавить", creating: !record, error, close, save, replace: true };
  return kind === "address" ? <AddressForm {...shared} address={(record as CustomerAddress | undefined) ?? (value && { text: value.value })} />
    : <ContactForm {...shared} addresses={customer.address_records} contact={(record as CustomerContact | undefined) ?? (value && { person: value.value, phone: value.extra })} />;
}
