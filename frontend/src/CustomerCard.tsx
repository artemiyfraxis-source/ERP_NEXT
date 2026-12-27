import { Fragment, useEffect, useRef, useState, type MouseEvent as ReactMouseEvent, type ReactNode } from "react";
import { ApiError, failureText } from "./api";
import { auditActorName, auditDetails, auditEventName } from "./auditLabels";
import { termsText } from "./carriers";
import { AddressForm, ContactForm, nullable, RequisitesForm, SameWindow } from "./CustomerForms";
import { MergeWindow } from "./CustomerMerge";
import {
  contactText, customersApi, recordText, valueText,
  type Customer, type CustomerAddress, type CustomerAnswer, type CustomerContact, type CustomerEvent, type CustomerHistory, type CustomerValue, type Fields, type MergeQuestion, type RecordKind,
  type UnsortedQueue, type ValueDecision,
} from "./customersApi";
import {
  decisionsOf, NextMain, refusalOf, refusedValue, Segments, sortingRows, targetsOf, withChoice, wordsOf, type Choice, type Choices, type Row,
} from "./CustomerSorting";
import { DataTable, type DataColumn } from "./DataTable";
import { useUnsavedGuard } from "./EditSection";
import { countLabel, formatDay } from "./format";
import { openPlace, setUrlParam } from "./navigation";
import { PageWindow } from "./PageWindow";
import { formatServerDateTime, viewerDay } from "./serverTime";
import { useConfirm } from "./useConfirm";
import "./customers.css";

/* Карточка заказчика (владелец 25.12.2026: «этот справочник должен быть головой»): реквизиты, «Не разобрано» — решения предложены,
   человек поправляет и сохраняет все разом, затем открывается следующий, — адреса, получатели, проекты и отправки, история. Ответ
   команды — заказчик целиком; чужая правка — отказ сервера и перечитанная карточка, а не запись поверх. */

type Kind = RecordKind;
type OpenForm =
  | { kind: "requisites" }
  | { kind: "merge" }
  | { kind: Kind; record?: CustomerAddress | CustomerContact }
  | { kind: "same"; value: CustomerValue }
  | { kind: "fix"; value: CustomerValue };
interface Say { tone: "ok" | "danger"; text: string }

const VALUE_WORDS = { address: "Адрес", contact: "Получатель", carrier: "ТК" };
const PROJECTS = ["проект", "проекта", "проектов"] as const;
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

function Block({ title, count, note, add, onAdd, disabled, children }: {
  title: string; count: number; note?: string; add?: string; onAdd?: () => void; disabled?: boolean; children: ReactNode;
}) {
  return <section className="cust-block" aria-label={title}>
    <div className="cust-block-head"><h3>{title}</h3><span className="page-count">{count}</span>{note && <span className="cust-note muted">{note}</span>}
      {onAdd && <button type="button" className="secondary small" disabled={disabled} onClick={onAdd}>{add}</button>}</div>
    {children}
  </section>;
}

const Rows = <T extends { id: string }>({ label, rows, columns, rowClassName }: { label: string; rows: T[]; columns: Array<DataColumn<T> | false>; rowClassName?: (row: T) => string }) =>
  <div data-list={label}><DataTable label={label} rows={rows} columns={columns.filter((column): column is DataColumn<T> => Boolean(column))} rowKey={(row) => row.id} compactBelow={Infinity} renderAll rowClassName={rowClassName} /></div>;

interface CardProps {
  id: string; title: string; canEdit: boolean; canOpenProjects: boolean;
  /** Замечание сервера о только что заведённом заказчике. */
  notice?: string | null; close: () => void; /** `saved` — ответ удавшейся команды, а не перечитанная карточка. */
  onChanged: (customer: Customer, saved?: boolean) => void;
  /** Карточку закрыли раньше ответа, а сервер отказал: показать на реестре — человек считает, что записалось. `id` — чья это запись:
   *  на месте первой карточки бывает уже следующая. */
  onLateRefusal: (text: string, id: string) => void;
}

/** Карточка и следующая за ней: «Сохранить и следующий» ставит на её место новую — со своим состоянием, поэтому поздний ответ прежней
 *  к ней не относится. */
export function CustomerCard(props: CardProps) {
  const [next, setNext] = useState<{ id: string; title: string; said: string } | null>(null);
  return <OneCustomer key={next?.id ?? props.id} {...props} {...(next && { id: next.id, title: next.title, notice: null })} said={next?.said ?? ""}
    onNext={(row, said) => { setUrlParam("customer", row.id); setNext({ id: row.id, title: row.name, said }); }} />;
}

function OneCustomer({ id, title, canEdit, canOpenProjects, notice: given = null, said, close, onChanged, onLateRefusal, onNext }: CardProps & {
  /** Что сделано у предыдущего; пусто — карточку открыли из реестра. */
  said: string; onNext: (row: { id: string; name: string }, said: string) => void;
}) {
  const [customer, setCustomer] = useState<Customer | null>(null);
  const [loadError, setLoadError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [tab, setTab] = useState<"card" | "history">("card");
  const [form, setForm] = useState<OpenForm | null>(null);
  const [notice, setNotice] = useState(given);
  const [say, setSay] = useState<Say | null>(said ? { tone: "ok", text: said } : null);
  /** Поправки к предложенным решениям: до сохранения — только здесь. */
  const [choices, setChoices] = useState<Choices>({});
  /** Отказ о значении — у его строки. */
  const [refused, setRefused] = useState<{ id: string; text: string } | null>(null);
  const [queue, setQueue] = useState<UnsortedQueue | null>(null);
  const [busy, setBusy] = useState(false);
  const running = useRef(false);
  const live = useRef(true);
  const [confirm, confirmWindow] = useConfirm();
  const dirty = Object.keys(choices).length > 0 && !busy;
  useUnsavedGuard(dirty, "Разбор накопленного");
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);

  useEffect(() => {
    let current = true;
    setLoadError("");
    customersApi.get(id).then((found) => { if (current) { setCustomer(found); onChanged(found); } })
      .catch((reason) => { if (current) setLoadError(failureText(reason, "Не удалось загрузить заказчика")); });
    return () => { current = false; };
  }, [id, attempt]); // eslint-disable-line react-hooks/exhaustive-deps -- onChanged только обновляет строку реестра
  useEffect(() => {
    if (!canEdit) return;
    let current = true;
    void customersApi.unsorted().then((found) => { if (current) setQueue(found); });
    return () => { current = false; };
  }, [id, canEdit]);

  /* Фокус с клавиатуры не теряется: кнопка, которую нажали, ушла вместе со строкой — фокус на той же по счёту строке того же списка, а
     списка нет — на главной кнопке. Следующий заказчик открылся — на первом решении. */
  const body = useRef<HTMLDivElement>(null);
  const spot = useRef<{ list: string; row: number } | null>(said ? { list: "Не разобрано", row: 0 } : null);
  function markSpot() {
    const active = document.activeElement;
    const list = active?.closest?.("[data-list]");
    spot.current = body.current?.closest(".cust-card")?.contains(active) ? { list: list?.getAttribute("data-list") ?? "", row: list ? [...list.querySelectorAll("tbody tr")].indexOf(active!.closest("tr")!) : 0 } : spot.current;
  }
  const ready = customer !== null;
  useEffect(() => {
    if (busy || !ready || !spot.current) return;
    const { list, row } = spot.current;
    spot.current = null;
    const card = body.current?.closest<HTMLElement>(".cust-card");
    const active = document.activeElement;
    if (!card || active && active !== document.body && active !== card.parentElement && active.isConnected && !(active as HTMLButtonElement).disabled) return;
    const rows = [...card.querySelectorAll(`[data-list="${list}"] tbody tr`)];
    const press = "button:not(:disabled):not([tabindex='-1'])";
    (rows[Math.min(Math.max(row, 0), rows.length - 1)]?.querySelector<HTMLElement>(`.cust-dec ${press}, .cust-acts ${press}`)
      ?? card.querySelector<HTMLElement>(`.primary:not(:disabled)`) ?? card.querySelector<HTMLElement>(`.cust-foot .secondary:not(:disabled), [role=tab]`))?.focus();
  }, [busy, ready]);

  /** Одна команда за раз. Отказ о чужой правке и обрыв связи (записалось ли — неизвестно) перечитывают карточку. */
  async function run(operation: () => Promise<CustomerAnswer>): Promise<Customer | null> {
    if (running.current) return null;
    running.current = true;
    if (!spot.current) markSpot();
    setBusy(true); setSay(null); setRefused(null);
    try {
      const answer = await operation();
      onChanged(answer.customer, true);
      if (!live.current) return null;
      setCustomer(answer.customer);
      if (answer.notice) setNotice(answer.notice);
      return answer.customer;
    } catch (reason) {
      const late = () => { onLateRefusal(lateRefusal(customer?.name ?? title, reason), id); return null; };
      if (!live.current) return late();
      if (!(reason instanceof ApiError) || reason.status === 409 || reason.status === 404) {
        const fresh = await customersApi.get(id).catch(() => null);
        if (fresh) {
          onChanged(fresh);
          if (!live.current) return late();
          setCustomer(fresh);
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
  async function act(operation: () => Promise<CustomerAnswer>, done: (now: Customer) => string) {
    try {
      const now = await run(operation);
      if (now) setSay({ tone: "ok", text: done(now) });
    } catch (reason) {
      if (live.current) setSay({ tone: "danger", text: failureText(reason, "Не сохранено") });
    }
  }
  /** То же из окна правки: отказ остаётся в окне, у своего поля. */
  async function submit(operation: () => Promise<CustomerAnswer>, done: (now: Customer) => string) {
    const now = await run(operation);
    if (now) { setForm(null); setSay({ tone: "ok", text: done(now) }); }
  }

  const mayEdit = canEdit && customer !== null && !customer.archived_at;
  const rows = customer ? sortingRows(customer, choices) : [];
  const decisions = customer ? decisionsOf(customer, rows) : [];
  const others = queue?.customers.filter((item) => item.id !== id) ?? [];

  /** Следующий по реестру, у кого осталось неразобранное; последний — снова с начала. Список — свежий: пока разбирали, его разбирали и другие. */
  async function openNext(done: string) {
    const fresh = await customersApi.unsorted();
    if (!live.current) return;
    if (fresh) setQueue(fresh);
    // Порядок — здесь, тем же сравнением, что у реестра: база сортирует кавычки и ё иначе, и «следующий» перескакивал бы. Тёзки — по номеру.
    const order = (one: { id: string; name: string }, other: { id: string; name: string }) => one.name.localeCompare(other.name, "ru") || one.id.localeCompare(other.id);
    const left = ((fresh ?? queue)?.customers.filter((item) => item.id !== id) ?? []).sort(order);
    const next = left.find((item) => order(item, { id, name: customer?.name ?? title }) > 0) ?? left[0];
    if (next) onNext(next, done);
    else if (done) setSay({ tone: "ok", text: `${done}. Больше не разобранных нет` });
  }
  async function saveSorting(owner: Customer, goNext: boolean) {
    const left = rows.length - decisions.length;
    spot.current = { list: "Не разобрано", row: 0 };  // что осталось — с первой строки, а не осталось — главная кнопка
    try {
      const now = await run(() => customersApi.sortValues(owner, decisions));
      if (!now) return;
      setChoices({});
      const done = `Разобрано: ${decisions.length}${left ? `, без решения осталось ${left}` : ""}`;
      setSay({ tone: "ok", text: done });
      if (goNext) await openNext(`${owner.name} — ${done.charAt(0).toLowerCase()}${done.slice(1)}`);
    } catch (reason) {
      if (!live.current) return;
      const text = failureText(reason, "Не сохранено");
      const about = refusedValue(owner, text);
      if (about) { setRefused({ id: about.id, text }); spot.current = { list: "Не разобрано", row: rows.findIndex((row) => row.value.id === about.id) }; }
      setSay({ tone: "danger", text: `Ничего не записано. ${text}` });
    }
  }
  function choose(owner: Customer, value: CustomerValue, choice: Choice) {
    setRefused((now) => now?.id === value.id ? null : now); setSay(null);
    setChoices((now) => withChoice(owner, now, value, choice));
  }
  /** Решение в строке. То же ещё раз — снять: значение останется неразобранным. «То же, что» с одной похожей записью — сразу к ней,
   *  без похожей или с двумя — выбор из списка. */
  function decide(owner: Customer, row: Row, decision: ValueDecision) {
    if (row.decision === decision) { choose(owner, row.value, { decision: null }); return; }
    const targets = targetsOf(owner, rows, row.value);
    const like = [row.value.proposal?.record_id, row.value.proposal?.value_id].find((item) => item && targets.some((found) => found.id === item));
    if (decision === "same" && !like) setForm({ kind: "same", value: row.value });
    else choose(owner, row.value, decision === "same" ? { decision, target: like! } : { decision });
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
    const heirs = (kind === "address" ? owner.address_records : owner.contact_records).filter((item) => record.main && !item.archived_at && item.id !== record.id)
      .map((item) => ({ id: item.id, text: recordText(owner, item.id) }));
    let next = heirs[0]?.id;
    markSpot();
    if (!await confirm({ title: `Убрать ${kind === "address" ? record.main ? "основной адрес" : "адрес" : record.main ? "основного получателя" : "получателя"} в архив?`, action: "Убрать в архив", danger: true,
      text: <><p>{what}. В новые отправки он больше не предлагается, прежние отправки остаются как есть. Вернуть можно в «В архиве» под списком.</p>
        {record.main && (heirs.length > 1 ? <NextMain options={heirs} onPick={(picked) => { next = picked; }} />
          : <p>{heirs.length ? `Основным станет: ${heirs[0].text}` : `Других ${kind === "address" ? "адресов" : "получателей"} нет: основного не останется.`}</p>)}</> })) { spot.current = null; return; }
    await act(() => customersApi.archiveRecord(owner, kind, record, true, heirs.length > 1 ? next : undefined), (now) => {
      const main = [...now.address_records, ...now.contact_records].find((item) => item.main && item.id === next);
      return `В архиве: ${what}${main ? `. Основным стал: ${recordText(now, main.id)}` : ""}`;
    });
  }

  /** «Проверен» ставит человек, и без ИНН тоже: он не обязателен. Но карточку без него или с неразобранным ERP переспросит. */
  async function verify(owner: Customer, verified: boolean) {
    const missing = [!owner.inn && "ИНН не записан", owner.unsorted.length > 0 && `не разобрано: ${owner.unsorted.length}`].filter(Boolean).join(", ");
    if (verified && missing && !await confirm({ title: `Отметить проверенным: ${owner.name}?`, action: "Отметить проверенным",
      text: <p>{missing.charAt(0).toUpperCase() + missing.slice(1)}. Отметка говорит, что название и реквизиты сверены; снять её можно в любой момент.</p> })) return;
    await act(() => customersApi.edit(owner, { verified }), () => verified ? "Заказчик проверен" : "Отметка о проверке снята");
  }

  async function removeName(owner: Customer, name: string, projects: string[]) {
    if (!await confirm({ title: `Убрать название «${name}»?`, action: "Убрать название", danger: true,
      text: <p>{projects.length ? <>Вместе с ним уйдут {countLabel(projects.length, PROJECTS)}: {projects.join(", ")} — туда, где были, или в «Названия без заказчика».</>
        : "Проектов с ним у заказчика нет."} Накопленное из этих проектов уйдёт с ними, записанное в справочник останется.</p> })) return;
    await act(() => customersApi.releaseName(owner.id, { source: name, projects: null }), () => `Название убрано: ${name}`);
  }

  async function archiveCustomer(owner: Customer) {
    if (!await confirm({ title: `Убрать в архив: ${owner.name}?`, action: "Убрать в архив", danger: true,
      text: <p>Из списка заказчик уйдёт, его проекты и отправки останутся как есть. Вернуть можно из отбора «В архиве».</p> })) return;
    await act(() => customersApi.archive(owner, true), () => "Заказчик в архиве");
  }

  /** Вторая карточка — в реестр сразу, даже когда эту уже закрыли. */
  const merge = (owner: Customer, asked: MergeQuestion) => submit(async () => {
    const answer = await customersApi.merge(owner.id, asked);
    onChanged(answer.merged);
    return answer;
  }, () => `Объединено: ${asked.source.name} — в архиве, всё из неё здесь`);

  const sorting = mayEdit && tab === "card" && rows.length > 0;
  // Итог сохранения сам говорит, сколько осталось без решения: второй раз рядом это число не нужно.
  const left = [sorting && say?.tone !== "ok" && rows.length > decisions.length && `без решения: ${rows.length - decisions.length}`, others.length > 0 && `ещё заказчиков с неразобранным: ${others.length} из ${queue!.total}`].filter(Boolean).join(" · ");

  return <><PageWindow label={`Заказчик ${customer?.name ?? title}`} size="table" close={close} dirty={dirty} scanRefusal="Скан не принят: в карточке заказчика ничего не сканируют.">
    <section className="panel cust-card">
      <header className="cust-head">
        <div className="cust-title"><h2>{customer?.name ?? title}</h2><p>Справочники · Заказчики</p></div>
        {mayEdit && <button type="button" className="secondary" disabled={busy} onClick={() => setForm({ kind: "requisites" })}>Изменить…</button>}
        <button type="button" className="cust-x td-x" aria-label="Закрыть" title="Закрыть (Esc)" onClick={close}>×</button>
      </header>
      {/* Строка разобрана — на её место встаёт следующая: второй щелчок двойного её не трогает. */}
      <div className="cust-body" ref={body} onClickCapture={(event) => { if (event.detail > 1 && (event.target as Element).closest(".cust-acts, .cust-dec")) { event.preventDefault(); event.stopPropagation(); } }}>
        {loadError ? <div className="error-banner" role="alert">{loadError} <button type="button" className="link-button cust-inline" onClick={() => setAttempt((count) => count + 1)}>Повторить</button></div>
          : !customer ? <div className="empty">Загрузка…</div> : <>
            {customer.merged_into && <div className="warning-inline cust-banner"><span>Объединена с {customer.merged_into.name}, {dayOf(customer.archived_at)}. Всё перешло туда; адреса и накопленное здесь — как были в тот день</span>
              <button type="button" className="primary small" onClick={() => onNext(customer.merged_into!, "")}>Открыть карточку</button></div>}
            {customer.archived_at && !customer.merged_into && <div className="warning-inline cust-banner"><span>В архиве с {dayOf(customer.archived_at)}: в списке не показывается, правка закрыта</span>
              {canEdit && <button type="button" className="primary small" disabled={busy} onClick={() => void act(() => customersApi.archive(customer, false), () => "Заказчик возвращён из архива")}>Вернуть из архива</button>}</div>}
            {notice && <div className="warning-inline cust-banner" role="status"><span>{notice}</span><button type="button" className="secondary small" onClick={() => setNotice(null)}>Понятно</button></div>}
            <Strip customer={customer} mayEdit={mayEdit} busy={busy} onInn={() => setForm({ kind: "requisites" })} onVerify={(verified) => void verify(customer, verified)} />
            <Notes customer={customer} mayEdit={mayEdit} busy={busy} onRemove={(name, projects) => void removeName(customer, name, projects)} />
            <div className="seg-tabs" role="tablist" aria-label="Карточка заказчика">
              <button type="button" role="tab" aria-selected={tab === "card"} className={tab === "card" ? "on" : ""} onClick={() => setTab("card")}>Карточка</button>
              <button type="button" role="tab" aria-selected={tab === "history"} className={tab === "history" ? "on" : ""} onClick={() => setTab("history")}>История</button>
            </div>
            {tab === "history" ? <History customer={customer} /> : <>
              {rows.length > 0 && <Block title="Не разобрано" count={rows.length} note={!mayEdit ? undefined : customer.unsorted.some((value) => value.proposal?.decision) ? "Решения предложены — поправьте, где не так, и сохраните все разом" : "Выберите решения и сохраните все разом"}>
                <Unsorted customer={customer} rows={rows} mayEdit={mayEdit} canOpenProjects={canOpenProjects} busy={busy} refused={refused} onDecide={(row, decision) => decide(customer, row, decision)}
                  onTarget={(value) => setForm({ kind: "same", value })} onFix={(value) => setForm({ kind: "fix", value })} />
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
        {mayEdit && customer.merged_into !== undefined && <button type="button" className="link-button cust-inline" disabled={busy} onClick={() => setForm({ kind: "merge" })}>Объединить с…</button>}
        <span className="cust-say" role={say?.tone === "danger" ? "alert" : "status"}>
          {say ? <span className={`tone-${say.tone}`}>{say.text}</span>
            : !canEdit ? <span className="muted">Только просмотр: правит тот, у кого есть правка «Отгрузки»</span>
              : customer.merged_into ? <span className="muted">Правка закрыта: карточка объединена с другой</span>
              : customer.archived_at ? <span className="muted">Правка закрыта: сначала верните заказчика из архива</span> : null}
        </span>
        {mayEdit && tab === "card" && <>
          <span className="cust-left muted">{left.charAt(0).toUpperCase() + left.slice(1)}</span>
          {others.length > 0 && (sorting && decisions.length > 0
            ? <button type="button" className="secondary" disabled={busy} onClick={() => void saveSorting(customer, true)}>Сохранить и следующий →</button>
            : <button type="button" className="secondary" disabled={busy} onClick={() => void openNext("")}>Следующий неразобранный →</button>)}
          {sorting && <button type="button" className="primary" disabled={busy || !decisions.length} aria-busy={busy || undefined} onClick={() => void saveSorting(customer, false)}>Сохранить разбор · {decisions.length}</button>}
        </>}
      </footer>}
      {customer && form?.kind === "merge" && <MergeWindow customer={customer} close={() => setForm(null)} save={(asked) => merge(customer, asked)} />}
      {customer && form && form.kind !== "merge" && <Forms customer={customer} form={form} rows={rows} close={() => setForm(null)} submit={submit} choose={(value, choice) => { choose(customer, value, choice); setForm(null); }} />}
    </section>
  </PageWindow>{confirmWindow}</>;
}

/** Полоса фактов и главная кнопка следующего шага. Накопленное есть — главная кнопка внизу, «Сохранить разбор»; дальше — вписать ИНН,
 *  с ним — отметить проверенным. */
function Strip({ customer, mayEdit, busy, onInn, onVerify }: { customer: Customer; mayEdit: boolean; busy: boolean; onInn: () => void; onVerify: (verified: boolean) => void }) {
  const verified = verifiedText(customer);
  const unsorted = customer.unsorted.length > 0;
  const step = !mayEdit || unsorted || verified ? null : customer.inn ? "verify" : "inn";
  const link = (caption: string, press: () => void) => <> <button type="button" className="link-button cust-inline" disabled={busy} onClick={press}>{caption}</button></>;
  const facts: Array<[string, ReactNode, boolean]> = [
    ["ИНН", <>{customer.inn ?? "без ИНН"}{mayEdit && !customer.inn && step !== "inn" && link("Вписать…", onInn)}</>, Boolean(customer.inn)],
    ["КПП", customer.kpp ?? "—", Boolean(customer.kpp)],
    ["Проверка", <>{verified || "не\u00a0проверен"}{mayEdit && (verified ? link("Снять отметку", () => onVerify(false)) : step !== "verify" && link("Отметить", () => onVerify(true)))}</>, Boolean(verified)],
    ["Способ доставки", termsText(customer.default_terms) || "не задан", Boolean(customer.default_terms)],
    ["ТК по умолчанию", customer.default_carrier || (customer.default_terms === "САМОВЫВОЗ" ? "—" : "не задана"), Boolean(customer.default_carrier)],
    ["Отправок", customer.shipments_count ?? "—", customer.shipments_count !== null],
    ["Последняя отправка", formatDay(customer.last_shipped_at) || "—", Boolean(customer.last_shipped_at)],
  ];
  return <div className="cust-strip">
    <dl className="cust-facts">{facts.map(([title, value, known]) => <div key={title}><dt>{title}</dt><dd className={known ? undefined : "dim"}>{value}</dd></div>)}</dl>
    {step && <div className="cust-next">{step === "inn" ? <button type="button" className="primary" disabled={busy} onClick={onInn}>Вписать ИНН…</button>
      : <button type="button" className="primary" disabled={busy} onClick={() => onVerify(true)}>Отметить проверенным</button>}</div>}
  </div>;
}

function Notes({ customer, mayEdit, busy, onRemove }: { customer: Customer; mayEdit: boolean; busy: boolean; onRemove: (name: string, projects: string[]) => void }) {
  const former = customer.former_names ?? customer.names.filter((name) => name !== customer.name).map((name) => ({ name, projects: null }));
  if (!customer.comment && !former.length) return null;
  return <div className="cust-notes">
    {customer.comment && <p>Комментарий: {customer.comment}</p>}
    {former.length > 0 && <div className="cust-former muted">Ещё называют или называли:<ul>{former.map(({ name, projects }) => <li key={name}>{name}
      {mayEdit && projects && <> <button type="button" className="link-button cust-inline" disabled={busy} aria-label={`Убрать название: ${name}`} onClick={() => onRemove(name, projects)}>Убрать…</button></>}</li>)}</ul></div>}
  </div>;
}

/** Уже 1700 px нет места проекту, уже 1300 — ещё и числу применений с датой: решение и что будет видны без прокрутки вбок. */
function Unsorted({ customer, rows, mayEdit, canOpenProjects, busy, refused, onDecide, onTarget, onFix }: {
  customer: Customer; rows: Row[]; mayEdit: boolean; canOpenProjects: boolean; busy: boolean; refused: { id: string; text: string } | null;
  onDecide: (row: Row, decision: ValueDecision) => void; onTarget: (value: CustomerValue) => void; onFix: (value: CustomerValue) => void;
}) {
  const [width] = useState(() => window.innerWidth);
  return <Rows label="Не разобрано" rows={rows.map((row) => ({ ...row, id: row.value.id }))} rowClassName={(row) => refused?.id === row.id ? "cust-refused" : mayEdit && row.ask ? "cust-ask" : ""} columns={[
    { key: "value", title: "Накопленное значение", value: (row) => row.value.value, wrap: true, grow: true, minWidth: 190 },
    { key: "kind", title: "Вид", value: (row) => VALUE_WORDS[row.value.kind] },
    { key: "phone", title: "Телефон", value: (row) => row.value.extra },
    { key: "uses", title: "Раз", hint: "Сколько раз значение стояло в карточках и отправках", value: (row) => row.value.uses, numeric: true, hidden: mayEdit && width < 1300 },
    { key: "last", title: "Последний раз", value: (row) => row.value.last_used_at, render: (row) => dayOf(row.value.last_used_at) ? <span title={row.value.last_project ? `Проект ${row.value.last_project}` : undefined}>{dayOf(row.value.last_used_at)}</span> : dash, hidden: mayEdit && width < 1300 },
    { key: "project", title: "Проект", hint: "Последний проект с этим значением", value: (row) => row.value.last_project, hidden: mayEdit && width < 1700,
      render: ({ value: { last_project: project } }) => !project ? dash : canOpenProjects ? <PlaceLink section="projects" params={{ project }}>{project}</PlaceLink> : project },
    mayEdit && { key: "decision", title: "Решение", export: false, value: () => "", render: (row) => <Segments label={`Решение: ${valueText(row.value)}`} value={row.decision} disabled={busy}
      options={wordsOf(row.value).map((item) => ({ ...item, refusal: refusalOf(customer, rows, row.value, item.key) }))} onPick={(decision) => onDecide(row, decision)} /> },
    mayEdit && { key: "will", title: "Что будет", export: false, value: (row) => row.will, wrap: true, grow: true, minWidth: 150, render: (row) => <span className="cust-will">
      {refused?.id === row.id ? <span className="tone-danger">{refused.text.replace(`«${valueText(row.value)}»: `, "")}</span> : row.will && <span>{row.will}</span>}
      {row.decision === "same" && targetsOf(customer, rows, row.value).length > 1 && <button type="button" className="link-button cust-inline" disabled={busy} aria-label={`Другая запись для: ${valueText(row.value)}`} onClick={() => onTarget(row.value)}>Другая…</button>}
      {row.value.kind !== "carrier" && (row.decision === "added" || row.ask && !refusalOf(customer, rows, row.value, "added")) && <button type="button" className="link-button cust-inline" disabled={busy} aria-label={`Исправить и добавить: ${valueText(row.value)}`} onClick={() => onFix(row.value)}>Исправить…</button>}</span> },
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
      : <p className="cust-none">{isAddress ? "Адресов нет" : "Получателей нет"}{mayEdit ? customer.unsorted.some((value) => value.kind === kind) ? `: добавятся из накопленного выше или нажмите «+ ${one}»` : `: нажмите «+ ${one}»` : ""}</p>}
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

function Forms({ customer, form, rows, close, submit, choose }: {
  customer: Customer; form: Exclude<OpenForm, { kind: "merge" }>; rows: Row[]; close: () => void; submit: (operation: () => Promise<CustomerAnswer>, done: (now: Customer) => string) => Promise<void>;
  choose: (value: CustomerValue, choice: Choice) => void;
}) {
  if (form.kind === "requisites") return <RequisitesForm customer={customer} title="Реквизиты заказчика" action="Сохранить" close={close} replace
    save={(changed) => submit(() => customersApi.edit(customer, nullable(changed, "inn", "kpp", "default_terms")), (now) => {
      const came = now.projects.filter((project) => !customer.projects.includes(project)).length;
      return !now.inn || now.inn === customer.inn ? "Реквизиты сохранены" : `ИНН вписан: ${now.inn}${came ? `, ${came === 1 ? "отнесён" : "отнесено"} ${countLabel(came, PROJECTS)}` : ""}`;
    })} />;
  if (form.kind === "same") return <SameWindow value={form.value} records={targetsOf(customer, rows, form.value)} close={close} save={async (target) => choose(form.value, { decision: "same", target })} />;
  if (form.kind === "fix") return <FixWindow customer={customer} value={form.value} fields={rows.find((row) => row.value.id === form.value.id)?.fields} close={close}
    save={async (fields) => choose(form.value, { decision: "added", fields })} />;
  const { kind } = form;
  const [one, added] = kind === "address" ? ["адрес", "Новый адрес"] : ["получатель", "Новый получатель"];
  const all: Array<CustomerAddress | CustomerContact> = kind === "address" ? customer.address_records : customer.contact_records;
  const record = form.record && (all.find((item) => item.id === form.record!.id) ?? form.record);
  const save = (changed: Record<string, string>) => {
    const fields: Fields = nullable(changed, "address_id");
    if (record) return submit(() => customersApi.editRecord(customer, kind, record, fields), () => "Сохранено");
    return submit(() => customersApi.addRecord(customer, kind, { ...fields, main: true }), () => `Добавлено в справочник: ${changed.text ?? contactText({ person: changed.person, phone: changed.phone })}`);
  };
  const shared = { title: record ? `Изменить ${kind === "address" ? one : "получателя"}` : added, action: record ? "Сохранить" : "Добавить", creating: !record, close, save, replace: true };
  return kind === "address" ? <AddressForm {...shared} address={record as CustomerAddress | undefined} />
    : <ContactForm {...shared} addresses={customer.address_records} contact={record as CustomerContact | undefined} />;
}

/** Опечатка в накопленном: исправленное станет записью, когда сохранят разбор; само окно ничего не пишет. */
function FixWindow({ customer, value, fields = {}, close, save }: { customer: Customer; value: CustomerValue; fields?: Record<string, string>; close: () => void; save: (fields: Record<string, string>) => Promise<void> }) {
  const shared = { title: `Исправить и добавить ${value.kind === "address" ? "адрес" : "получателя"}`, action: "Добавить исправленным", creating: true, replace: true, close, save };
  return value.kind === "address" ? <AddressForm {...shared} address={{ text: value.value, ...fields }} />
    : <ContactForm {...shared} addresses={customer.address_records} contact={{ person: value.value, phone: value.extra, ...fields }} />;
}
