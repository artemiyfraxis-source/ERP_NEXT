import { Fragment, useEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from "react";
import { COLUMNS, foldedByDefault, handedCount, matchesFilter, nameParts, NO_FILTER, PAGE_SIZE, productionGroups, todoView, type BoardCard, type BoardFilter, type BoardRights, type CardAction, type ColumnId, type KbRow } from "./intakeBoard";
import { plural } from "./format";
import { useMedia } from "./FulfillmentKitTable";
import { latinKeys } from "./FulfillmentPick";
import { StatusChip } from "./StatusChip";
import { useMenuScanGuard, useScanAnywhere } from "./scanHandoff";
import "./productionIntake.css";
import "./fulfillmentBoard.css";
import "./fulfillmentBoardStages.css";

/* Доска «Приёмка с производства»: пять колонок по стадиям, поиск и чипы над ними. Карточка — проект или отправка;
   клик открывает окно, главная кнопка двигает дальше, «⋯» — остальное. Первые 20 карточек колонки, дальше «ещё N».
   Устройство — как у доски «Комплектация» (27.12): пустая стадия — полоса, на телефоне одна стадия под вкладками, скан
   ловится везде; оттуда же и стили (`.board.fb`, `fulfillmentBoardStages.css`), своё — `.board.ib` в productionIntake.css.
   Карточка (владелец 02.12): строка 1 — проект, заказчик, PL; список КБ с количеством, ГРН (клик — печать этикетки) и
   состоянием; блоки «Менеджер» / «Склад» — чего не хватает и чья это работа; одна кнопка следующего шага роли зрителя.
   Сроков и прогнозов на доске нет (порядок карточек — по сроку). Закрытая отгруженная — одна строка; отгруженные, которым до
   закрытия не хватает только файла УПД, — одной свёрнутой группой. */

export interface MenuItem { label: string; run: () => void; disabled?: boolean }
/** Группы колонки «Производство» — этапы КБ; своё решение зрителя по этапу хранится здесь, остальное — по умолчанию (`foldedByDefault`). */
const FOLD_KEY = "production-intake:groups:v3";
/** Ключ группы «Ждут файл УПД» в той же памяти. */
const FILE_GROUP = "shipped:file";
const loadFolded = (): Record<string, boolean> => {
  try { return { ...JSON.parse(window.localStorage.getItem(FOLD_KEY) ?? "{}") }; }
  catch { return {}; }
};

/** ГРН на экране — кнопка печати этикетки (владелец 02.12): клик сразу шлёт этикетку; без права печати — просто текст. */
export function GrnLink({ grn, canPrint, onPrint }: { grn: string; canPrint: boolean; onPrint: (grn: string) => void }) {
  if (!canPrint) return <span>{grn}</span>;
  return <button type="button" className="grn-link" title={`Печать этикетки ${grn}`} aria-label={`Печать этикетки ${grn}`}
    onClick={(event) => { event.stopPropagation(); onPrint(grn); }}>{grn}</button>;
}

const ACTION_DATA = new Set(["fill", "enter-upd", "enter-upd-number", "enter-upd-file"]);
export interface CardRightsView extends Pick<BoardRights, "canManage" | "canWarehouse"> { canPrint: boolean }

function KbList({ rows, rights, onPrint }: { rows: KbRow[]; rights: CardRightsView; onPrint: (grn: string) => void }) {
  const grns = rows.some((row) => row.grns.length > 0); const names = rows.some((row) => row.name); const pills = rows.some((row) => row.pill);
  // Имена одной карточки часто начинаются одинаково («Кабельная сборка АБВГ.002.…»): имя целиком, выделена своя часть.
  const parts = nameParts(rows.map((row) => row.name));
  return <table className="kb-list"><tbody>{rows.map((row, at) => <tr key={`${row.index}:${at}`}>
    <td className="kb">{row.index}</td>{names && <td className="nm" title={row.name}>{parts[at].same ? <><span className="kb-same">{parts[at].same}</span><wbr /><b>{parts[at].own}</b></> : parts[at].own}</td>}
    <td className="n">{row.qty}{row.short && <span className="tone-warn kb-short" title="Заявка просит больше, чем есть на складе"> · {row.short}</span>}</td>
    {grns && <td className="grn">{row.grns.map((grn, index) => <Fragment key={grn}>{index > 0 && ", "}<GrnLink grn={grn} canPrint={rights.canPrint} onPrint={onPrint} /></Fragment>)}</td>}
    {pills && <td className="st">{row.pill && <span className={`pill ${row.pill.tone}`}>{row.pill.text}</span>}</td>}</tr>)}</tbody></table>;
}

export function CardMenu({ items, label }: { items: MenuItem[]; label: string }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLSpanElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const close = (back: boolean) => { setOpen(false); if (back) trigger.current?.focus(); };
  const entries = () => [...(box.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not(:disabled)') ?? [])];
  // Открылось — фокус на первый пункт; Esc с любого места закрывает и возвращает фокус на «⋯»; клик мимо закрывает.
  useEffect(() => {
    if (!open) return;
    entries()[0]?.focus();
    const away = (event: MouseEvent) => { if (!box.current?.contains(event.target as Node)) setOpen(false); };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") { event.stopPropagation(); close(true); } };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", escape, true);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", escape, true); };
  }, [open]);
  // Клавиши меню видит, только пока фокус в нём: пункт под фокусом пропал после перечитывания — фокус на само меню, иначе скан
  // ушёл бы в никуда (открытое меню страничную ловушку скана выключает). Не на пункт: перечитали посреди скана — его Enter
  // нажал бы действие, а на самом меню он ничего не нажимает.
  useEffect(() => { if (open && document.activeElement === document.body) box.current?.querySelector<HTMLElement>('[role="menu"]')?.focus(); });
  const guard = useMenuScanGuard(() => setOpen(false), trigger);
  if (!items.length) return null;
  const move = (event: ReactKeyboardEvent) => {
    const list = entries(); const at = list.indexOf(document.activeElement as HTMLButtonElement);
    // Фокус на самом меню (at = -1): вверх — на последний пункт.
    const step = event.key === "ArrowDown" ? 1 : event.key === "ArrowUp" ? (at < 0 ? list.length : -1) : event.key === "Home" ? -at : event.key === "End" ? list.length - 1 - at : 0;
    if (!step && event.key !== "Home") { if (event.key === "Tab") close(false); return; }
    event.preventDefault();
    list[(at + step + list.length) % list.length]?.focus();
  };
  return <span className="board-menu" ref={box} onClick={(event) => event.stopPropagation()} {...guard}>
    <button type="button" ref={trigger} className="secondary small board-menu-btn" aria-haspopup="menu" aria-expanded={open} aria-label={`Ещё действия: ${label}`}
      onClick={() => setOpen(!open)} onKeyDown={(event) => { if (event.key === "ArrowDown" && !open) { event.preventDefault(); setOpen(true); } }}>⋯</button>
    {open && <span className="board-menu-list" role="menu" tabIndex={-1} onKeyDown={move}>{items.map((item) => <button key={item.label} type="button" role="menuitem" disabled={item.disabled}
      onClick={() => { close(true); item.run(); }}>{item.label}</button>)}</span>}
  </span>;
}

function Card({ card, busy, rights, onOpen, onAction, onPrint, menu }: {
  card: BoardCard; busy: boolean; rights: CardRightsView; onOpen: (card: BoardCard) => void; onAction: (card: BoardCard, action: CardAction) => void;
  onPrint: (grn: string) => void; menu: MenuItem[];
}) {
  const title = `${card.project}${card.customer ? ` · ${card.customer}` : ""}`;
  // На карточке — только следующий шаг этой роли: выключенная кнопка («отгружает склад») живёт в окне карточки.
  const action = card.action && !card.action.disabled ? card.action : null;
  const pl = card.code ? <span className="board-card-pl" title="Упаковочный лист">{card.code}</span> : null;
  const compact = card.closed;
  // Строка 1 — проект, PL и «⋯»; заказчик — своей строкой под ней (в узкой колонке рядом с PL он сжимался до «О…»).
  // Закрытая карточка — одна строка (владелец 02.12): заказчик остаётся в ней.
  const head = <div className="board-card-head">
    {card.closed && <span className="board-card-closed tone-ok" role="img" title="Закрыта" aria-label="Закрыта">✓</span>}
    <button type="button" className="board-card-title" aria-label={`Открыть ${title}`} title={title} onClick={(event) => { event.stopPropagation(); onOpen(card); }}>
      <strong>{card.project}</strong>{compact && card.customer && <span className="board-card-customer"> · {card.customer}</span>}</button>
    {pl}
    <CardMenu items={menu} label={title} />
  </div>;
  if (compact) return <article className="board-card is-closed" data-column={card.column} data-card={card.id} title={card.kbLine} onClick={() => onOpen(card)}>{head}</article>;
  const view = todoView(card, rights);
  const foot = view.ready ? "" : card.brief;
  return <article className="board-card" data-column={card.column} data-card={card.id} onClick={() => onOpen(card)}>
    {head}
    {card.customer && <div className="board-card-org" title={card.customer}>{card.customer}</div>}
    {card.kbRows.length > 0 ? <KbList rows={card.kbRows} rights={rights} onPrint={onPrint} />
      : <div className="board-card-kb"><span className="kb-line" title={card.kbLine}>{card.kbShort}</span></div>}
    {card.more && <div className="kb-more">{card.more}</div>}
    {view.ready && <div className="todo done"><span className="todo-who">✓ {["Данные есть", card.brief, rights.canWarehouse ? "" : "отгружает склад"].filter(Boolean).join(" · ")}</span></div>}
    {view.blocks.map((block) => <div key={block.role} className="todo" data-role={block.role}><span className="todo-who">{block.title}</span>
      <div className="todo-items">{block.items.map((item) => <span key={item} className="miss">{item}</span>)}</div></div>)}
    {view.waiting.map((text) => <div key={text} className="todo-wait muted">{text}</div>)}
    {(action || foot) && <div className="card-act">{foot && <span className="card-foot muted">{foot}</span>}
      {action && <button type="button" className={`board-card-act ${ACTION_DATA.has(action.id) ? "secondary" : "primary"}`} disabled={busy}
        onClick={(event) => { event.stopPropagation(); onAction(card, action); }}>{action.label}</button>}</div>}
  </article>;
}

function Cards({ cards, busy, rights, onOpen, onAction, onPrint, menuOf, empty }: {
  cards: BoardCard[]; busy: boolean; rights: CardRightsView; onPrint: (grn: string) => void; onOpen: (card: BoardCard) => void; onAction: (card: BoardCard, action: CardAction) => void;
  menuOf: (card: BoardCard) => MenuItem[]; empty: string;
}) {
  const [shown, setShown] = useState(PAGE_SIZE);
  const rest = cards.length - shown;
  if (!cards.length) return <div className="board-empty muted">{empty}</div>;
  return <>
    {cards.slice(0, shown).map((card) => <Card key={card.id} card={card} busy={busy} rights={rights} onOpen={onOpen} onAction={onAction} onPrint={onPrint} menu={menuOf(card)} />)}
    {rest > 0 && <button type="button" className="board-more" onClick={() => setShown(shown + PAGE_SIZE)}>ещё {rest} · показать</button>}
  </>;
}

const EMPTY: Record<ColumnId, string> = {
  production: "В производстве и ожидании ничего нет.", accepted: "Принятого и не упакованного нет.", packed: "Упакованного, которому не хватает данных, нет.",
  // Не «нужны УПД, ТК и трек»: самовывозу и своей доставке ТК и трек не нужны — чего не хватает, пишет карточка в «Упаковано».
  to_ship: "Готового к отгрузке нет.", shipped: "Отгруженного за 30 дней нет.",
};

type Unit = readonly [one: string, few: string, many: string];
const PROJECTS: Unit = ["проект", "проекта", "проектов"]; const SHIPS: Unit = ["отправка", "отправки", "отправок"]; const CARDS: Unit = ["карточка", "карточки", "карточек"];
/** Счётчик колонки называет, что считает: проекты (один на разных этапах — один) или отправки; в «Принято» бывают и те и
 *  другие — «карточки». */
function counted(list: BoardCard[]): [number, Unit] {
  const ships = list.filter((card) => card.shipment).length;
  return !ships ? [new Set(list.map((card) => card.project)).size, PROJECTS]
    : ships === list.length ? [ships, SHIPS] : [list.length, CARDS];
}
const kbCount = (list: BoardCard[]) => list.reduce((sum, card) => sum + card.kbCount, 0);

function Count({ all, list, filtered }: { all: BoardCard[]; list: BoardCard[]; filtered: boolean }) {
  const [total, unit] = counted(all);
  // Отбор считает тем же, чем вся колонка: «1 из 3 карточек», даже если остались одни проекты.
  const shown = unit === CARDS ? list.length : counted(list)[0];
  if (!total) return <span className="board-count">0</span>;
  return <span className="board-count">{filtered ? `${shown} из ${total} ${plural(total, [unit[1], unit[2], unit[2]])}` : `${total} ${plural(total, unit)}`}
    <span className="muted"> · {kbCount(list)} КБ</span></span>;
}

export function IntakeBoard({ cards, busy, rights, initial, picked, onOpen, onAction, onPrint, menuOf, columnTools, onJournal }: {
  cards: BoardCard[]; busy: boolean; rights: CardRightsView; onPrint: (grn: string) => void; initial: Partial<BoardFilter>; picked: ColumnId | null;
  onOpen: (card: BoardCard) => void; onAction: (card: BoardCard, action: CardAction) => void; menuOf: (card: BoardCard) => MenuItem[];
  /** Кнопки в шапке колонки («Отгрузить все готовые»). */
  columnTools: (column: ColumnId, shown: BoardCard[]) => ReactNode;
  onJournal: () => void;
}) {
  const [filter, setFilter] = useState<BoardFilter>({ ...NO_FILTER, ...initial });
  const [folded, setFolded] = useState(loadFolded);
  const set = (patch: Partial<BoardFilter>) => setFilter((current) => ({ ...current, ...patch }));
  const filtered = Boolean(filter.query.trim() || filter.mine || filter.gaps || filter.customer);
  const filterKey = JSON.stringify(filter);
  // Отбор раскрывает группы: найденное не прячется. Свёрнутое при отборе помнится, пока отбор тот же; своя память доски цела.
  const [found, setFound] = useState<{ of: string; folded: Record<string, boolean> }>({ of: "", folded: {} });
  const isFolded = (key: string, byDefault: boolean) => filtered ? (found.of === filterKey && found.folded[key]) || false : folded[key] ?? byDefault;
  const toggleGroup = (key: string, byDefault: boolean) => {
    const next = !isFolded(key, byDefault);
    if (filtered) { setFound({ of: filterKey, folded: { ...(found.of === filterKey ? found.folded : {}), [key]: next } }); return; }
    setFolded((current) => {
      const saved = { ...current, [key]: next };
      try { window.localStorage.setItem(FOLD_KEY, JSON.stringify(saved)); } catch { /* память браузера недоступна */ }
      return saved;
    });
  };
  const customers = useMemo(() => [...new Set(cards.map((card) => card.customer).filter(Boolean))].sort((a, b) => a.localeCompare(b, "ru")), [cards]);
  const visible = useMemo(() => cards.filter((card) => matchesFilter(card, filter)), [cards, filter]);
  const of = (column: ColumnId, list: BoardCard[]) => list.filter((card) => card.column === column);

  // Телефон: одна стадия во всю ширину, стадии — вкладками над ней. Выбранная вкладка держится; отбор оставил её пустой —
  // показывается первая, где есть карточки. Стадия на экране (`looking`) не меняется и тогда, когда ушла её последняя карточка.
  const phone = useMedia("(max-width: 640px)");
  const [stage, setStage] = useState<{ id: ColumnId; of: string } | null>(picked ? { id: picked, of: filterKey } : null);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [looking, setLooking] = useState<{ id: ColumnId; of: string } | null>(null);
  const current = looking?.of === filterKey ? looking.id : stage && (stage.of === filterKey || of(stage.id, visible).length > 0) ? stage.id : COLUMNS.find(([id]) => of(id, visible).length > 0)?.[0] ?? "production";
  useEffect(() => { if (phone && visible.length && looking?.of !== filterKey) setLooking({ id: current, of: filterKey }); });
  // Пуста вся стадия, а не её отбор: поиск колонок не сворачивает. «Отгружено» не сворачивается: там вход в журнал.
  const [unfolded, setUnfolded] = useState<Partial<Record<ColumnId, boolean>>>(picked ? { [picked]: true } : {});
  const anyWork = cards.some((card) => card.column !== "shipped");
  const empty = (id: ColumnId) => anyWork && id !== "shipped" && !cards.some((card) => card.column === id);
  const strip = (id: ColumnId) => !phone && empty(id) && !unfolded[id];
  const columns = phone ? COLUMNS.filter(([id]) => id === current) : COLUMNS;
  const grid = columns.map(([id]) => strip(id) ? "40px" : "minmax(150px, 1fr)").join(" ");

  /* Скан мимо поля — после щелчка по карточке или кнопке — ищет отправку этого ГРН, а Enter сканера ничего не нажимает.
     Код берётся как есть; пришёл русскими буквами — латиницей. Найденное ничто не прячет: прежний отбор, свёрнутое при нём
     вручную и стадия телефона, где этой карточки уже нет, сбрасываются. */
  const finds = (query: string) => cards.some((card) => matchesFilter(card, { ...NO_FILTER, query }));
  const readable = (code: string) => finds(code) || !finds(latinKeys(code)) ? code : latinKeys(code);
  const root = useRef<HTMLDivElement>(null);
  // Под другим видом страницы («Отправки», «Журнал») доска остаётся в ней скрытой: скан там не её.
  const [onScreen, setOnScreen] = useState(true);
  useEffect(() => { setOnScreen(!root.current?.closest("[hidden]")); });
  const scanned = (code: string) => {
    setFilter({ ...NO_FILTER, query: readable(code) }); setFound({ of: "", folded: {} }); setLooking(null);
    setStage((chosen) => chosen && { ...chosen, of: "" });
  };
  useScanAnywhere(scanned, onScreen);
  /** Скан при открытом «⋯» приходит в поле целиком (`passScan`): событие послала программа, а не клавиша или вставка человека.
   *  Скан — событие, а не значение: тот же код ещё раз значения поля не меняет, `onChange` молчит — такой скан берёт `onInput`. */
  const passed = (event: Event, value: string) => Boolean(value) && event.type === "input" && !event.isTrusted;

  const show = (list: BoardCard[], none = "") => <Cards cards={list} busy={busy} rights={rights} onOpen={onOpen} onAction={onAction} onPrint={onPrint} menuOf={menuOf} empty={none} />;
  const group = (key: string, byDefault: boolean, head: ReactNode, list: BoardCard[], hint?: string) => {
    const open = !isFolded(key, byDefault);
    return <div key={key} className="board-group">
      <button type="button" className="board-group-head" aria-expanded={open} title={hint} onClick={() => toggleGroup(key, byDefault)}>
        <span aria-hidden="true">{open ? "▾" : "▸"}</span><span className="board-group-text">{head}</span></button>
      {open && show(list)}
    </div>;
  };
  const body = (column: ColumnId, list: BoardCard[]) => {
    if (!list.length) return <div className="board-empty muted">{filtered ? "Ничего не найдено." : EMPTY[column]}
      {!phone && empty(column) && <button type="button" className="link-button fb-fold" onClick={() => setUnfolded({ ...unfolded, [column]: false })}>Свернуть</button>}</div>;
    if (column === "production") return productionGroups(list).map(({ stage: word, cards: own }) => {
      const byDefault = foldedByDefault(word, own); const waitingKbs = handedCount(own);
      return group(word, byDefault, <><StatusChip status={word}>{word}</StatusChip> · {own.length} {plural(own.length, PROJECTS)} · {kbCount(own)} КБ{isFolded(word, byDefault) && waitingKbs > 0 && ` · ждёт приёмки ${waitingKbs} КБ`}</>, own);
    });
    if (column !== "shipped") return show(list);
    // Сначала те, где есть что вписать; ждут только файла — одной строкой; закрытые — последними.
    const waits = list.filter((card) => card.waitsFile); const work = list.filter((card) => !card.waitsFile && !card.closed); const closed = list.filter((card) => card.closed);
    return <>
      {work.length > 0 && show(work)}
      {waits.length > 0 && group(FILE_GROUP, true, <>Ждут файл УПД · {waits.length} {plural(waits.length, SHIPS)} · {kbCount(waits)} КБ</>, waits,
        "Уехали, но не закрыты: закроются сами, когда приложат файл УПД")}
      {closed.length > 0 && show(closed)}
    </>;
  };

  return <div className="board fb ib" data-mode="all" ref={root}>
    <div className="board-tools">
      <form className="fb-scan is-compact is-shared" onSubmit={(event) => { event.preventDefault(); if (filter.query.trim()) set({ query: readable(filter.query) }); }}>
        <input type="search" data-scan-field="" className="board-search" aria-label="Поиск по доске" placeholder="Проект, КБ, ГРН, PL, УПД, получатель…"
          value={filter.query} onInput={(event) => { if (passed(event.nativeEvent, event.currentTarget.value)) scanned(event.currentTarget.value); }}
          onChange={(event) => { if (!passed(event.nativeEvent, event.target.value)) set({ query: event.target.value }); }} /></form>
      {phone && <button type="button" className="secondary fb-filters-key" aria-expanded={filtersOpen} onClick={() => setFiltersOpen(!filtersOpen)}>Отбор{filter.mine || filter.gaps || filter.customer
        ? <> · <b>{[filter.mine, filter.gaps, filter.customer].filter(Boolean).length}</b></> : null}</button>}
      {(!phone || filtersOpen) && <>
        <button type="button" className={`board-chip${filter.mine ? " on" : ""}`} aria-pressed={filter.mine} onClick={() => set({ mine: !filter.mine })}>Мои действия</button>
        <button type="button" className={`board-chip${filter.gaps ? " on" : ""}`} aria-pressed={filter.gaps} onClick={() => set({ gaps: !filter.gaps })}>Только с пробелами</button>
        <select className="board-customer" aria-label="Заказчик" value={filter.customer} onChange={(event) => set({ customer: event.target.value })}>
          <option value="">Заказчик: все</option>{customers.map((name) => <option key={name} value={name}>{name}</option>)}
        </select></>}
      {filtered && <button type="button" className="link-button" onClick={() => setFilter(NO_FILTER)}>Сбросить</button>}
    </div>
    {phone && <div className="seg-tabs fb-stage-tabs" role="tablist" aria-label="Стадия">{COLUMNS.map(([id, title]) => <button key={id} type="button" role="tab" aria-selected={current === id}
      className={current === id ? "on" : undefined} onClick={() => { setStage({ id, of: filterKey }); setLooking({ id, of: filterKey }); }}>{title} <b>{counted(of(id, visible))[0]}</b></button>)}</div>}
    <div className="board-columns fb-columns fb-stages" style={{ "--fb-grid": grid } as CSSProperties}>
      {columns.map(([column, title]) => {
        if (strip(column)) return <section key={column} className="board-column fb-strip" data-column={column} aria-label={title}>
          <button type="button" aria-expanded="false" title={`Пусто. ${EMPTY[column]}`} onClick={() => setUnfolded({ ...unfolded, [column]: true })}>{title} <b>0</b></button></section>;
        const all = of(column, cards); const list = of(column, visible);
        return <section key={column} className={`board-column${picked === column ? " is-picked" : ""}`} data-column={column} aria-label={title}>
          <header className="board-column-head"><h2>{title}</h2><Count all={all} list={list} filtered={filtered} /></header>
          {columnTools(column, list)}
          <div className="board-column-body">{body(column, list)}
            {column === "shipped" && <button type="button" className="board-journal link-button" onClick={onJournal}>Старше 30 дней — в «Журнале»</button>}</div>
        </section>;
      })}
    </div>
  </div>;
}
