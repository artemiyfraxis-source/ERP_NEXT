import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { failureText } from "./api";
import { formatDay, formatMoment, formatNumber } from "./format";
import { formatServerClock } from "./serverTime";
import { vnaBenchApi, type StandRefusal, type VnaBenchIdent, type VnaHistoryRow, type VnaStandLinkInput } from "./vnaBenchApi";
import { REGISTRY_HREF, STAND_TAG, type StandCandidate, type StandChain, type StandLink, type StandPart, type StandPort, type StandPortView, type StandRow } from "./vnaStandModel";
import "./VnaStand.css";

/* Окно ВАЦ как сам стенд (концепция A «Схема стенда», docs/design/vna-bench-2026-12-21): поперёк экрана — «Порт 1 → переходы →
   ИЗДЕЛИЕ ← переходы ← Порт 2» так, как стоит на столе. Кабели портов с постоянными переходами — один тёмный блок «в
   калибровке» (их никто не меняет); пунктир за ним — плоскость калибровки. Каждое звено: номер · артикул · зав. № · ГРН ·
   настоящая серия. Не помещается в одну строку (три перехода на сторону или узкий экран) — переходы каждой стороны идут
   столбиком под своим портом: порт 1 | изделие | порт 2, оба порта всегда на экране (VNA-T1b). */

/** «заменить ▾» у звена: список подходящих по разъёмам с артикулом, зав. № и ГРН (переходы «Не используется» сюда не попадают). */
export function ReplaceMenu({ label, summary, items }: {
  label: string; summary: string;
  items: { key: string; number: string; text: string; note: string; on: boolean; pick: () => void; ident?: VnaBenchIdent }[];
}) {
  return <details className="vna-replace">
    <summary aria-label={label}>{summary} ▾</summary>
    <div className="vna-replace-menu" role="group" aria-label={label}>
      {items.map((entry) => <button key={entry.key || "direct"} type="button" aria-pressed={entry.on} className={entry.on ? "on" : ""}
        onClick={(event) => { (event.currentTarget.closest("details") as HTMLDetailsElement | null)?.removeAttribute("open"); if (!entry.on) entry.pick(); }}>
        <b>{entry.number}</b><span className="vna-replace-cell" title={entry.ident?.article}>{entry.ident?.article ?? ""}</span>
        <span className="vna-replace-cell machine-muted">{entry.ident?.serial_number ? `зав. № ${entry.ident.serial_number}` : ""}</span>
        <span className="vna-replace-cell machine-muted">{entry.ident?.grn ? `ГРН ${entry.ident.grn}` : ""}</span>
        <span className="vna-replace-cell" title={entry.text}>{entry.text}</span>
        <span className="machine-muted">{entry.note}</span>
      </button>)}
    </div>
  </details>;
}

/** Зав. № и ГРН одной компактной строкой (пара «метка значение» не рвётся; пустое — «—»): видны без наведения. */
function Idents({ part }: { part: VnaBenchIdent }) {
  return <span className="vna-stand-idents">
    <span className="vna-stand-ident vna-stand-pair">зав. № {part.serial_number || "—"}</span>
    <span className="vna-stand-ident vna-stand-pair">ГРН {part.grn || "—"}</span>
  </span>;
}

/** Тёмный блок порта не выше карточки перехода: «Порт 1 · в калибровке», кабель и постоянный переход — по строке «номер ·
 *  артикул» и строке «зав. № · ГРН». */
function PortBlock({ port, source }: { port: StandPort; source: StandChain["source"] }) {
  const known = port.cables.length > 0 || port.permanent.length > 0;
  const line = (part: StandPart, kind: string, key: string) => <div key={key} className="vna-stand-part">
    <span className="vna-stand-name"><span className="vna-stand-kind">{kind}</span><b className="vna-stand-number">{part.number || "—"}</b>
      {part.article && <span className="vna-stand-article">{part.article}</span>}</span>
    <Idents part={part} />
  </div>;
  return <div className="vna-stand-port" data-port={port.port}>
    <div className="vna-stand-port-head"><b>Порт {port.port}</b>{known && <span className="vna-stand-calib">в калибровке</span>}</div>
    {known ? <>
      {port.cables.map((cable, index) => line(cable, "кабель", `c${index}`))}
      {port.permanent.map((adapter, index) => line(adapter, "+ переход", `p${index}`))}
    </> : <span className="vna-stand-kind">{source === "none" ? "ВАЦ" : "кабель не найден в карточке ВАЦ"}</span>}
  </div>;
}

/** Звено на схеме: номер, артикул целиком, настоящая серия и состояние одним словом. Зав. №, ГРН и причина — в строке таблицы
 *  под схемой; сервер без стенда таблицы не даёт — тогда они здесь же. */
function LinkCell({ link }: { link: StandLink }) {
  return <div className="vna-stand-cell vna-stand-link" data-fault={link.fault || link.state === "unfit" ? true : undefined} data-state={link.state}>
    <b className="vna-stand-number">{link.number || "—"}</b>
    {link.article && <span className="vna-stand-article">{link.article}</span>}
    {!link.state && <Idents part={link} />}
    {link.text && <span className="vna-stand-text">{link.text}</span>}
    {link.state ? <span className="vna-stand-tag" data-state={link.state}>{STAND_TAG[link.state]}</span>
      : link.fault && <span className="vna-stand-fault" role="status">{link.fault}</span>}
  </div>;
}

/** Нужная ширина схемы в одну строку: порт с пунктиром, звено со стрелкой, изделие. Меньше — переходы столбиком под портом. */
const rowWidth = (links: number) => 2 * 262 + links * 146 + 220;

/** Схема стенда. Изделия нет — в середине «Сканируйте изделие или СИ»; сеанса нет — кабели берутся из карточки ВАЦ. */
export function VnaStandChain({ chain, children }: { chain: StandChain; children?: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const node = ref.current;
    if (!node || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver((entries) => setWidth(Math.round(entries[0]?.contentRect.width ?? 0)));
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  const most = Math.max(chain.left.length, chain.right.length);
  const layout = most >= 3 || (width > 0 && width < rowWidth(chain.left.length + chain.right.length)) ? "stacked" : "row";
  const arrow = (direction: "→" | "←", key: string) => <span key={`a-${key}`} className="vna-stand-arrow" aria-hidden="true">{direction}</span>;
  const slot = (node: ReactNode, direction: "→" | "←", key: string) => [arrow(direction, key), <div className="vna-stand-slot" key={key}>{node}</div>];
  const block = chain.block;
  // Пустая сторона, которой плану не хватает перехода (отказ «no_adapter»): жёлтое место с причиной сервера.
  const empty = (side: "left" | "right") => block?.kind === "incomplete" && block.side === side
    ? <div className="vna-stand-cell vna-stand-direct vna-stand-missing">
      <span className="vna-stand-label"><span>Нет перехода</span></span>
      <span className="vna-stand-missing-text">{block.cause}</span>
      {!chain.views && <a href={REGISTRY_HREF} target="_blank" rel="noreferrer">проверьте реестр СИ</a>}
    </div> : null;
  const item = chain.item;
  const leftEmpty = chain.left.length ? null : empty("left");
  const rightEmpty = chain.right.length ? null : empty("right");
  return <section className="vna-stand" aria-label="Стенд">
    <div className="vna-stand-head"><b>Стенд</b><span className="machine-muted">что стоит на портах и что меряем</span></div>
    <div ref={ref} className="vna-stand-chain" data-layout={layout} role="group" aria-label="Цепочка подключения">
      <div className="vna-stand-side vna-stand-side-1">
        <PortBlock port={chain.ports[0]} source={chain.source} />
        <span className="vna-stand-plane" aria-hidden="true"><i>плоскость калибровки</i></span>
        {chain.left.flatMap((link) => slot(<LinkCell link={link} />, "→", link.key))}
        {leftEmpty && slot(leftEmpty, "→", "dl")}
      </div>
      <div className="vna-stand-mid">
        {arrow("→", "item")}
        <div className="vna-stand-slot vna-stand-slot-item">
          {item ? <div className="vna-stand-cell vna-stand-item">
            <span className="vna-stand-label">{item.kind === "instrument" ? "Проверяемый СИ" : "Изделие"} · {item.ends}</span>
            <h2 className="vna-stand-title">{item.title}</h2>
            {item.article && <span className="vna-stand-article">{item.article}</span>}
            {item.kind === "instrument" && <Idents part={item} />}
          </div> : <div className="vna-stand-cell vna-stand-empty">
            <span className="vna-stand-label">Что меряем</span>
            <h2 className="vna-stand-title">Сканируйте изделие или СИ</h2>
            <span className="vna-stand-ident">сторона А → порт 1, сторона Б → порт 2</span>
          </div>}
        </div>
        {arrow("←", "item-r")}
      </div>
      <div className="vna-stand-side vna-stand-side-2">
        {/* От изделия к порту 2: звено, стрелка к изделию, следующее звено… (стрелка от изделия — в середине). */}
        {[...(rightEmpty ? [{ key: "dr", node: rightEmpty }] : []), ...[...chain.right].reverse().map((link) => ({ key: link.key, node: <LinkCell link={link} /> }))]
          .flatMap((entry) => [<div className="vna-stand-slot" key={entry.key}>{entry.node}</div>, arrow("←", entry.key)])}
        <span className="vna-stand-plane" aria-hidden="true"><i>плоскость калибровки</i></span>
        <PortBlock port={chain.ports[1]} source={chain.source} />
      </div>
    </div>
    {children}
  </section>;
}

/* ---- «что стоит на портах»: таблица стенда. Действие — в ячейке, к которой относится; каждое — одна запись всего порта. ---- */

const COLUMNS = 11;
const NUMBER_WAYS = "Введите или отсканируйте номер";

/** Открытый выбор: порт, место среди звеньев и вместо чего ставим ("" — новое звено). */
interface Pick { port: 1 | 2; index: number; instead: string; replacing: boolean }

export function VnaStandTable({ chain, editable, locked, declare, find }: {
  chain: StandChain;
  /** Управляет ли этот человек стендом: без права кнопок нет. */
  editable: boolean;
  /** Почему стенд сейчас не меняется («идёт команда»); "" — меняется. */
  locked: string;
  /** Одна запись порта; null — принято, иначе отказ сервера. */
  declare: (port: 1 | 2, links: VnaStandLinkInput[]) => Promise<StandRefusal | null>;
  /** Переход по номеру или скану (поиск ведёт сервер); строка — почему не найден. */
  find: (query: string) => Promise<{ id: string } | string>;
}) {
  const [pick, setPick] = useState<Pick | null>(null);
  const [query, setQuery] = useState("");
  const [refusal, setRefusal] = useState<(StandRefusal & { port: 1 | 2 }) | null>(null);
  const [working, setWorking] = useState(false);
  const pending = useRef(false);
  const input = useRef<HTMLInputElement>(null);
  const table = useRef<HTMLTableElement>(null);
  useEffect(() => { if (pick) input.current?.focus(); }, [pick]);
  if (!chain.views) return null;
  const views = chain.views;
  const off = Boolean(locked) || working;
  const open = (next: Pick) => { setPick(next); setQuery(""); setRefusal(null); };
  const shut = () => {
    const port = pick?.port;
    setPick(null); setRefusal(null);
    if (port) table.current?.querySelector<HTMLButtonElement>(`[data-add="${port}"]`)?.focus();
  };
  async function run(task: () => Promise<(StandRefusal & { port: 1 | 2 }) | null>) {
    if (pending.current) return;
    pending.current = true; setWorking(true); setRefusal(null);
    try {
      const refused = await task();
      setRefusal(refused);
      if (!refused || refused.stale) setPick(null);
    } finally { pending.current = false; setWorking(false); }
  }
  const send = (port: 1 | 2, links: VnaStandLinkInput[]) => void run(async () => {
    const refused = await declare(port, links);
    return refused && { ...refused, port };
  });
  /** Список порта с новым звеном на выбранном месте. */
  const placed = (at: Pick, link: VnaStandLinkInput): VnaStandLinkInput[] => {
    const links = views[at.port - 1].links;
    if (at.replacing) return [link];   // вместо единственного предложенного: на порту стоит только выбранное
    return at.instead ? links.map((one, index) => index === at.index ? link : one) : [...links, link];
  };
  const byNumber = (event: FormEvent) => {
    event.preventDefault();
    const at = pick, text = query.trim();
    if (!at || !text || off) return;
    void run(async () => {
      const found = await find(text);
      if (typeof found === "string") return { text: found, problems: [], stale: false, port: at.port };
      const refused = await declare(at.port, placed(at, { instrument_id: found.id, reversed: false, source: "scan" }));
      return refused && { ...refused, port: at.port };
    });
  };
  const shown = new Set(views.flatMap((view) => view.rows.map((row) => row.id)));
  /** Причины отказа на звене этой строки. */
  const refusedOn = (row: StandRow): string => refusal ? [...new Set(refusal.problems.filter((one) => one.instrument_id === row.id
    && (one.port === null || one.port === row.port)).map((one) => one.text))].join("; ") : "";
  /** Причины, которые не легли ни на одну строку: у открытого выбора или в строке порта. */
  const refusedRest = !refusal ? "" : refusal.problems.length
    ? [...new Set(refusal.problems.filter((one) => !one.instrument_id || !shown.has(one.instrument_id) || !views.some((view) => view.rows.some((row) => row.id === one.instrument_id
      && (one.port === null || one.port === view.port)))).map((one) => one.text))].join("; ") : refusal.text;

  const picker = (at: Pick) => {
    const list = chain.candidates(at.port, at.index, at.replacing);
    const place = (one: StandCandidate) => send(at.port, placed(at, { instrument_id: one.id, reversed: one.reversed, source: "picked" }));
    const notes = Boolean(list?.some((one) => one.note));
    return <tr className="vna-mount-picker"><td colSpan={COLUMNS}>
      <form className="vna-mount-pick-head" aria-label={`Выбор перехода на порт ${at.port}`} onSubmit={byNumber}
        onKeyDown={(event) => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); shut(); } }}>
        <b>{at.instead ? `Вместо ${at.instead} на порт ${at.port}` : `Поставить на порт ${at.port}`}</b>
        <input ref={input} name="vna-stand-number" aria-label="Скан или номер перехода" value={query} autoComplete="off" spellCheck={false}
          placeholder="Скан или номер: СИ.008…" onChange={(event) => setQuery(event.target.value)} />
        <button type="submit" className="secondary" disabled={off || !query.trim()}>Поставить</button>
        <button type="button" className="secondary" onClick={shut}>Не менять</button>
      </form>
      {refusedRest && refusal?.port === at.port && <p className="vna-mount-refused" role="alert">{refusedRest}</p>}
      {list ? <div className="vna-mount-scroll"><table className="vna-replace-table" aria-label="Подходят на это место">
        <thead><tr><th scope="col">Номер</th><th scope="col">Название</th><th scope="col">Артикул</th><th scope="col">Зав. №</th><th scope="col">ГРН</th><th scope="col">Разъёмы</th>
          {notes && <th scope="col">Поправка</th>}<th scope="col"><span className="visually-hidden-text">Действие</span></th></tr></thead>
        <tbody>{list.map((one) => <tr key={one.id} className={one.standing === "стоит" ? "on" : undefined}>
          <td><b>{one.number}</b></td><td>{one.name || "—"}</td><td>{one.article || "—"}</td><td>{one.serial_number || "—"}</td><td>{one.grn || "—"}</td><td>{one.text}</td>
          {notes && <td>{one.note}</td>}
          <td>{one.standing ? <span className="machine-muted">{one.standing}</span>
            : <button type="button" className="secondary" disabled={off} aria-label={`Поставить ${one.number}`} onClick={() => place(one)}>Поставить</button>}</td>
        </tr>)}</tbody></table></div>
        : <p className="machine-muted vna-mount-hint">{chain.item ? `${NUMBER_WAYS} — списка подходящих для этого места нет.`
          : `${NUMBER_WAYS} — список подходящих появится, когда выбрано изделие.`}</p>}
    </td></tr>;
  };

  const row = (view: StandPortView, one: StandRow) => {
    const at = one.index;
    const alone = view.rows.filter((entry) => entry.carried).length === 1;
    const offered = view.rows.filter((entry) => entry.index === null);
    const problem = refusedOn(one);
    const turned = () => send(view.port, view.links.map((link, index) => index === at ? { ...link, reversed: !link.reversed } : link));
    return <tr key={one.key} className="vna-mount-row" data-state={one.state}>
      <th scope="row" data-label="Номер" className="vna-mount-number">{one.number || "—"}</th>
      <td data-label="Название" className="vna-mount-wide">{one.name || "—"}</td>
      <td data-label="Артикул">{one.article || "—"}</td>
      <td data-label="Зав. №">{one.serial_number || "—"}</td>
      <td data-label="ГРН" className="nowrap">{one.grn || "—"}</td>
      <td data-label="До, ГГц" className="num">{one.fMax === null ? "—" : formatNumber(one.fMax, { digits: 1 })}</td>
      <td data-label="Ресурс" className={`num${one.resourceOut ? " vna-mount-bad" : ""}`}>{one.limit === null ? "—" : `${formatNumber(one.used ?? 0, { digits: 0 })} из ${formatNumber(one.limit, { digits: 0 })}`}</td>
      <td data-label="Контроль до" className={`nowrap${one.dueBad ? " vna-mount-bad" : ""}`}>{one.due ? formatDay(one.due) : "—"}</td>
      <td data-label="К порту" className="vna-mount-wide"><div className="vna-mount-pair"><span>{one.facing || "—"}</span>
        {editable && at !== null && <button type="button" className="secondary" disabled={off} aria-label={`Развернуть ${one.number}`} onClick={turned}>Развернуть</button>}</div></td>
      <td data-label="Состояние" className="vna-mount-wide"><div className="vna-mount-pair"><span className="vna-mount-state">{one.text}
        {problem && <span className="vna-mount-refused" role="alert">Не принято: {problem}</span>}</span>
        {editable && one.carried && alone && <button type="button" className="secondary vna-mount-main" disabled={off} aria-label={`Подтвердить ${one.number}`}
          onClick={() => send(view.port, view.links)}>Подтвердить</button>}
        {editable && at === null && view.proposal && offered.length === 1 && <button type="button" className="secondary vna-mount-main" disabled={off} aria-label={`Поставил ${one.number}`}
          onClick={() => send(view.port, view.proposal!)}>Поставил</button>}</div></td>
      <td className="vna-mount-last">{editable && <div className="vna-mount-actions">
        {at !== null ? <>
          <button type="button" className="secondary" disabled={off} aria-label={`Заменить ${one.number}`} onClick={() => open({ port: view.port, index: at, instead: one.number, replacing: false })}>Заменить</button>
          <button type="button" className="secondary" disabled={off} aria-label={`Снять ${one.number}`} onClick={() => send(view.port, view.links.filter((_, index) => index !== at))}>Снять</button>
        </> : offered.length === 1 && view.links.length <= 1 && <button type="button" className="secondary" disabled={off} aria-label={`Другой вместо ${one.number}`}
          onClick={() => open({ port: view.port, index: 0, instead: one.number, replacing: true })}>Другой</button>}
      </div>}</td>
    </tr>;
  };

  return <>
    {locked && editable && <p className="vna-mount-locked machine-muted" role="status">{locked}</p>}
    <table ref={table} className="vna-mount" aria-label="Что стоит на портах" aria-busy={working || undefined}>
      <thead><tr><th scope="col">Номер</th><th scope="col">Название</th><th scope="col">Артикул</th><th scope="col">Зав. №</th><th scope="col">ГРН</th>
        <th scope="col" className="num">До, ГГц</th><th scope="col" className="num">Ресурс</th><th scope="col">Контроль до</th><th scope="col">К порту</th><th scope="col">Состояние</th>
        <th scope="col"><span className="visually-hidden-text">Действие</span></th></tr></thead>
      {views.map((view) => {
        const carried = view.rows.filter((one) => one.carried), offered = view.rows.filter((one) => one.index === null);
        return <tbody key={view.port} data-port={view.port}>
          <tr className="vna-mount-port"><td colSpan={COLUMNS}><div className="vna-mount-line">
            <b>Порт {view.port}</b>
            <span className={view.line ? "tone-warn" : "machine-muted"}>{view.line ? `${view.line.charAt(0).toUpperCase()}${view.line.slice(1)}` : view.rows.length ? "" : "переходов нет"}</span>
            {refusedRest && refusal?.port === view.port && !pick && <span className="vna-mount-refused" role="alert">{refusedRest}</span>}
            {editable && <span className="vna-mount-actions">
              {carried.length > 1 && <button type="button" className="secondary vna-mount-main" disabled={off} onClick={() => send(view.port, view.links)}>Подтвердить все {carried.length}</button>}
              {view.proposal && offered.length > 1 && <button type="button" className="secondary vna-mount-main" disabled={off} onClick={() => send(view.port, view.proposal!)}>Поставил все {view.proposal.length} по плану</button>}
              <button type="button" className="secondary" data-add={view.port} disabled={off} aria-label={`Поставить переход на порт ${view.port}`}
                onClick={() => open({ port: view.port, index: view.links.length, instead: "", replacing: false })}>+ Поставить переход</button></span>}
          </div></td></tr>
          {view.rows.map((one) => row(view, one))}
          {pick?.port === view.port && picker(pick)}
        </tbody>;
      })}
    </table>
  </>;
}

/** Сегодняшний замер — «14:12», прежний — «20.12 14:12». */
const whenText = (moment: string): string => {
  const full = formatMoment(moment);
  return full.slice(0, 5) === formatMoment(new Date().toISOString()).slice(0, 5) ? formatServerClock(moment) : full;
};

const VERDICT_WORD: Record<string, { word: string; tone: string }> = {
  pass: { word: "Годен", tone: "ok" }, fail: { word: "Не годен", tone: "danger" }, border: { word: "На границе", tone: "warn" },
  held: { word: "Ждёт контролёра", tone: "warn" }, not_assessed: { word: "Не оценено", tone: "warn" },
};

/** «Последние замеры» (журнал ВАЦ, новые сверху). Здесь же позже встанет очередь ОТК — этот блок её место. */
export function RecentMeasures({ refresh, limit = 8 }: { refresh: string; limit?: number }) {
  const [rows, setRows] = useState<VnaHistoryRow[] | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    Promise.resolve().then(() => vnaBenchApi.history()).then((result) => { if (active) { setRows(result?.rows ?? []); setError(""); } })
      .catch((reason) => { if (active) setError(failureText(reason, "Не удалось прочитать журнал замеров")); });
    return () => { active = false; };
  }, [refresh]);
  return <section className="vna-recent" aria-label="Последние замеры">
    <h3>Последние замеры</h3>
    {error ? <p className="vna-recent-note tone-warn" role="status">{error}</p>
      : rows === null ? <p className="vna-recent-note machine-muted" role="status">Загрузка…</p>
        : rows.length === 0 ? <p className="vna-recent-note machine-muted">Замеров на этом приборе пока нет — отсканируйте изделие.</p>
          : <table className="vna-recent-table"><thead><tr><th>Время</th><th>Изделие</th><th className="num">КСВН</th><th>Итог</th></tr></thead>
            <tbody>{rows.slice(0, limit).map((row) => {
              const word = VERDICT_WORD[row.verdict] ?? { word: "—", tone: "neutral" };
              return <tr key={row.id}>
                <td className="num">{whenText(row.measured_at)}</td>
                <td className="vna-recent-name" title={[row.product, row.item].filter(Boolean).join(" · ")}>{row.factory_number || row.serial_number || row.product || "—"}</td>
                <td className="num">{row.max_vswr != null ? formatNumber(row.max_vswr, { digits: 2 }) : "—"}</td>
                <td className={`tone-${word.tone}`}>{word.word}</td>
              </tr>;
            })}</tbody></table>}
  </section>;
}
