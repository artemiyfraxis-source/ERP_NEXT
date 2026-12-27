import { useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError, failureText } from "./api";
import { factsOf } from "./CustomerForms";
import { customersApi, type Customer, type MergeQuestion, type MovedTexts } from "./customersApi";
import { matchesSearch } from "./searchText";
import { PageWindow } from "./PageWindow";
import { HandKey } from "./VnaHandKey";
import { useHandTyped } from "./vnaScan";

/* «Объединить с…»: вторая карточка той же организации. Выбрали — сервер говорит, что перейдёт, или почему нельзя; вопрос и нажатие —
   в одном окне. Отпечаток вопроса уходит с нажатием: изменилось что-нибудь — сервер откажет, и вопрос читают заново. */

const SHOWN = 6;
const SCAN_REFUSED = "Скан не принят: здесь выбирают руками";

/** Всё перечисленное; длинный список раскрывается по нажатию. */
function Listed({ items, name }: { items: string[]; name: string }) {
  const [open, setOpen] = useState(false);
  const rest = open ? 0 : items.length - SHOWN;
  return <>{(rest > 0 ? items.slice(0, SHOWN) : items).join("; ")}
    {rest > 0 && <> <button type="button" className="link-button cust-inline" aria-label={`${name}: показать ещё ${rest}`} onClick={() => setOpen(true)}>ещё {rest}</button></>}</>;
}

interface Line { name: string; items: string[]; note?: string }
/** Строки вопроса: пустых нет. Совпавшее — отдельной строкой: оно не добавится, а станет одной записью. */
function linesOf(asked: MergeQuestion): Line[] {
  const pair = (name: string, same: string, texts: MovedTexts): Line[] => [{ name, items: texts.moved }, { name: same, items: texts.same, note: "станет одной записью, пустое в ней заполнится" }];
  return [...pair("Адреса", "Адреса, которые есть у обеих", asked.addresses), ...pair("Получатели", "Получатели, которые есть у обеих", asked.contacts),
    ...pair("Перевозчики", "Перевозчики, которые есть у обеих", asked.carriers), ...pair("Не разобрано", "Не разобрано у обеих", asked.unsorted),
    { name: "Названия", items: asked.names }, { name: "Проекты", items: asked.projects },
    { name: "Отправки", items: asked.shipments, note: asked.paper > 0 ? `на бумаге или закрыты: ${asked.paper} — в них ничего не изменится` : undefined },
    { name: "Реквизиты", items: asked.requisites, note: "впишутся сюда" }].filter((line) => line.items.length > 0);
}
const countOf = (asked: MergeQuestion) => [asked.addresses.moved, asked.contacts.moved, asked.carriers.moved, asked.unsorted.moved, asked.names, asked.projects, asked.shipments]
  .reduce((sum, items) => sum + items.length, 0);

function Asked({ asked }: { asked: MergeQuestion }) {
  const lines = linesOf(asked);
  return <>
    <p>Останется <b>{asked.target}</b>. <b>{asked.source.name}</b> уйдёт в архив насовсем: вернуть её или разъединить карточки будет нельзя.</p>
    {lines.length ? <div className="cust-merge" role="table" aria-label="Что перейдёт">
      {lines.map((line) => <div key={line.name} role="row"><span role="rowheader">{line.name}</span><b role="cell">{line.items.length}</b>
        <span role="cell"><Listed items={line.items} name={line.name} />{line.note && <small>{line.note}</small>}</span></div>)}
    </div> : <p className="cust-none">Во второй карточке ничего нет: она просто уйдёт в архив</p>}
    {asked.stays.length > 0 && <p className="cust-merge-stays">Здесь уже записано своё, поэтому останется только в архиве: {asked.stays.join("; ")}</p>}
    {asked.notice && <div className="warning-inline">{asked.notice}</div>}
  </>;
}

export function MergeWindow({ customer, close, save }: {
  customer: Customer; close: () => void;
  /** Объединить; отказ — исключением: окно остаётся и спрашивает заново. */
  save: (asked: MergeQuestion) => Promise<void>;
}) {
  const [others, setOthers] = useState<{ rows: Customer[]; similar: string[] } | null>(null);
  const [query, setQuery] = useState("");
  const [picked, setPicked] = useState<{ id: string; name: string } | null>(null);
  const [asked, setAsked] = useState<MergeQuestion | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const running = useRef(false);
  const live = useRef(true);
  const turn = useRef(0);  // ответ о прежней выбранной к новой не относится
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  const typed = useHandTyped(query, setQuery);

  async function load() {
    setError("");
    try {
      const [rows, similar] = await Promise.all([customersApi.list(), customersApi.similar(customer.name)]);
      if (live.current) setOthers({ rows: rows.filter((row) => !row.archived_at && row.id !== customer.id), similar: similar.map((row) => row.id) });
    } catch (reason) { if (live.current) setError(failureText(reason, "Не удалось загрузить заказчиков")); }
  }
  useEffect(() => { void load(); }, []); // eslint-disable-line react-hooks/exhaustive-deps -- список — один раз, при открытии

  async function ask(other: { id: string; name: string }, said = "") {
    const own = ++turn.current;
    typed.answered();
    setPicked(other); setAsked(null); setError(said);
    try {
      const found = await customersApi.mergeQuestion(customer.id, other.id);
      if (live.current && own === turn.current) setAsked(found);
    } catch (reason) {
      if (live.current && own === turn.current) setError([said, failureText(reason, "Не удалось узнать, что перейдёт")].filter(Boolean).join(". "));
    }
  }
  const another = () => { turn.current += 1; setPicked(null); setAsked(null); setError(""); };

  async function submit() {
    if (running.current || !asked || !picked) return;
    running.current = true; setBusy(true); setError("");
    try { await save(asked); } catch (reason) {
      if (!live.current) return;
      const said = failureText(reason, "Не объединено");
      if (reason instanceof ApiError && reason.status < 500) await ask(picked, said); else { setAsked(null); setError(said); }
    } finally { running.current = false; if (live.current) setBusy(false); }
  }

  const found = (others?.rows ?? []).filter((row) => matchesSearch([row.inn, row.name, ...row.names, ...row.projects], query));
  const near = found.filter((row) => others?.similar.includes(row.id));
  const group = (name: string, rows: Customer[]): ReactNode => rows.length > 0 && <><h3>{name}</h3>
    <div className="cust-pick cust-heirs">{rows.map((row) => <button type="button" key={row.id} onClick={() => void ask(row)}>{row.name}<small>{factsOf(row)}</small></button>)}</div></>;
  const count = asked ? countOf(asked) : 0;
  const title = picked ? `Объединить с ${picked.name}?` : "Объединить с…";
  return <PageWindow label={title} size="m" close={close} replace initialFocus="input" scanRefusal={SCAN_REFUSED}>
    <section className="panel cust-form" onKeyDown={(event) => { if (event.target instanceof HTMLInputElement) typed.fromScanner(event); }}>
      <header><h2>{title}</h2><button type="button" className="cust-x td-x" aria-label="Закрыть" title="Закрыть (Esc)" onClick={close}>×</button></header>
      {!picked ? <>
        <p>Вторая карточка той же организации. Всё из неё перейдёт сюда, в <b>{customer.name}</b>, а она уйдёт в архив.</p>
        <input type="search" name="customer_search" autoComplete="off" spellCheck={false} aria-label="Найти заказчика" placeholder="Название, ИНН или № проекта" value={query}
          onChange={(event) => { typed.answered(); setQuery(event.target.value); }} />
        <div className="cust-pick-list" role="group" aria-label="Вторая карточка">
          {others === null ? !error && <div className="empty">Загрузка…</div> : <>
            {group("Похожие", near)}{group(near.length ? "Остальные" : "Заказчики", found.filter((row) => !near.includes(row)))}
            {!found.length && <p className="cust-none">{others.rows.length ? "Не найдено: измените поиск" : "Других действующих заказчиков нет"}</p>}</>}
        </div></>
        : asked ? <Asked asked={asked} /> : !error && <div className="empty">Смотрим, что перейдёт…</div>}
      {error && <p className="tone-danger" role="alert">{error}</p>}
      <div className="form-actions"><span className="cust-say tone-danger" role={typed.refused ? "alert" : undefined}>{typed.refused && SCAN_REFUSED}</span>
        {error && !picked && <button type="button" className="secondary" onClick={() => void load()}>Повторить</button>}
        {picked && <button type="button" className="secondary" disabled={busy} onClick={another}>Другая карточка</button>}
        <button type="button" className="secondary" data-cancel="" onClick={close}>Отмена</button>
        {picked && <HandKey className="primary danger" disabled={busy || !asked} onPress={() => void submit()}>{busy ? "Объединяем…" : count ? `Перенести ${count} и объединить` : "Объединить"}</HandKey>}</div>
    </section>
  </PageWindow>;
}
