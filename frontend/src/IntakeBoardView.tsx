import { Fragment, useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from "react";
import { COLUMNS, distinctKbNames, foldedByDefault, handedCount, matchesFilter, NO_FILTER, PAGE_SIZE, productionGroups, todoView, type BoardCard, type BoardFilter, type BoardRights, type CardAction, type ColumnId, type KbRow } from "./intakeBoard";
import { plural } from "./format";
import { StatusChip } from "./StatusChip";
import { useMenuScanGuard } from "./scanHandoff";

/* Доска «Приёмка с производства»: пять колонок по стадиям, поиск и чипы над ними. Карточка — проект или отправка;
   клик открывает окно, главная кнопка двигает дальше, «⋯» — остальное. Первые 20 карточек колонки, дальше «ещё N».
   Карточка (владелец 02.12): строка 1 — проект, заказчик, PL; список КБ с количеством, ГРН (клик — печать этикетки) и
   состоянием; блоки «Менеджер» / «Склад» — чего не хватает и чья это работа; одна кнопка следующего шага роли зрителя.
   Сроков и прогнозов на доске нет. Закрытая отгруженная — одна строка. */

export interface MenuItem { label: string; run: () => void; disabled?: boolean }
/** Группы колонки «Производство» — этапы КБ; своё решение зрителя по этапу хранится здесь, остальное — по умолчанию (`foldedByDefault`). */
const FOLD_KEY = "production-intake:groups:v3";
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
  const grns = rows.some((row) => row.grns.length > 0); const names = rows.some((row) => row.name); const notes = rows.some((row) => row.note);
  // Имена одной карточки часто начинаются одинаково («Кабельная сборка …»): на карточке — различающаяся часть.
  const shown = distinctKbNames(rows.map((row) => row.name));
  return <table className="kb-list"><tbody>{rows.map((row, at) => <tr key={row.index}>
    <td className="kb">{row.index}</td>{names && <td className="nm" title={row.name}>{shown[at]}</td>}<td className="n">{row.qty}{row.short && <span className="tone-warn kb-short" title="Заявка просит больше, чем есть на складе"> · {row.short}</span>}</td>
    {grns && <td className="grn">{row.grns.map((grn, index) => <Fragment key={grn}>{index > 0 && ", "}<GrnLink grn={grn} canPrint={rights.canPrint} onPrint={onPrint} /></Fragment>)}</td>}
    {notes && <td className="muted note">{row.note}</td>}
    <td className="st">{row.pill && <span className={`pill ${row.pill.tone}`}>{row.pill.text}</span>}</td></tr>)}</tbody></table>;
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
  const guard = useMenuScanGuard(() => setOpen(false), trigger);
  if (!items.length) return null;
  const move = (event: ReactKeyboardEvent) => {
    const list = entries(); const at = list.indexOf(document.activeElement as HTMLButtonElement);
    const step = event.key === "ArrowDown" ? 1 : event.key === "ArrowUp" ? -1 : event.key === "Home" ? -at : event.key === "End" ? list.length - 1 - at : 0;
    if (!step && event.key !== "Home") { if (event.key === "Tab") close(false); return; }
    event.preventDefault();
    list[(at + step + list.length) % list.length]?.focus();
  };
  return <span className="board-menu" ref={box} onClick={(event) => event.stopPropagation()} {...guard}>
    <button type="button" ref={trigger} className="secondary small board-menu-btn" aria-haspopup="menu" aria-expanded={open} aria-label={`Ещё действия: ${label}`}
      onClick={() => setOpen(!open)} onKeyDown={(event) => { if (event.key === "ArrowDown" && !open) { event.preventDefault(); setOpen(true); } }}>⋯</button>
    {open && <span className="board-menu-list" role="menu" onKeyDown={move}>{items.map((item) => <button key={item.label} type="button" role="menuitem" disabled={item.disabled}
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
  return <article className="board-card" data-column={card.column} data-card={card.id} onClick={() => onOpen(card)}>
    {head}
    {card.customer && <div className="board-card-org" title={card.customer}>{card.customer}</div>}
    {card.kbRows.length > 0 ? <KbList rows={card.kbRows} rights={rights} onPrint={onPrint} />
      : <div className="board-card-kb"><span className="kb-line" title={card.kbLine}>{card.kbShort}</span>{card.brief && <span> · {card.brief}</span>}</div>}
    {card.more && <div className="kb-more">{card.more}</div>}
    {view.ready && <div className="todo done"><span className="todo-who">✓ Все данные есть — склад отгружает</span></div>}
    {view.blocks.map((block) => <div key={block.role} className="todo" data-role={block.role}><span className="todo-who">{block.title}</span>
      <div className="todo-items">{block.items.map((item) => <span key={item} className="miss">{item}</span>)}</div></div>)}
    {view.waiting.map((text) => <div key={text} className="todo-wait muted">{text}</div>)}
    {action && <div className="card-act"><button type="button" className={`board-card-act ${ACTION_DATA.has(action.id) ? "secondary" : "primary"}`} disabled={busy}
      onClick={(event) => { event.stopPropagation(); onAction(card, action); }}>{action.label}</button></div>}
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
  const isFolded = (stage: string, own: BoardCard[]) => folded[stage] ?? foldedByDefault(stage, own);
  const toggleGroup = (stage: string, own: BoardCard[]) => setFolded((current) => {
    const next = { ...current, [stage]: !isFolded(stage, own) };
    try { window.localStorage.setItem(FOLD_KEY, JSON.stringify(next)); } catch { /* память браузера недоступна */ }
    return next;
  });
  const customers = useMemo(() => [...new Set(cards.map((card) => card.customer).filter(Boolean))].sort((a, b) => a.localeCompare(b, "ru")), [cards]);
  const visible = useMemo(() => cards.filter((card) => matchesFilter(card, filter)), [cards, filter]);
  const filtered = Boolean(filter.query.trim() || filter.mine || filter.gaps || filter.customer);
  const total = (column: ColumnId, list: BoardCard[]) => list.filter((card) => card.column === column);
  const kbCount = (list: BoardCard[]) => list.reduce((sum, card) => sum + card.kbCount, 0);

  return <div className="board">
    <div className="board-tools">
      <input type="search" className="board-search" aria-label="Поиск по доске" placeholder="Проект, КБ, ГРН, PL, УПД, получатель…"
        value={filter.query} onChange={(event) => set({ query: event.target.value })} />
      <button type="button" className={`board-chip${filter.mine ? " on" : ""}`} aria-pressed={filter.mine} onClick={() => set({ mine: !filter.mine })}>Мои действия</button>
      <button type="button" className={`board-chip${filter.gaps ? " on" : ""}`} aria-pressed={filter.gaps} onClick={() => set({ gaps: !filter.gaps })}>Только с пробелами</button>
      <select className="board-customer" aria-label="Заказчик" value={filter.customer} onChange={(event) => set({ customer: event.target.value })}>
        <option value="">Заказчик: все</option>{customers.map((name) => <option key={name} value={name}>{name}</option>)}
      </select>
      {filtered && <button type="button" className="link-button" onClick={() => setFilter(NO_FILTER)}>Сбросить</button>}
    </div>
    <div className="board-columns">
      {COLUMNS.map(([column, title]) => {
        const all = total(column, cards); const list = total(column, visible);
        return <section key={column} className={`board-column${picked === column ? " is-picked" : ""}`} data-column={column} aria-label={title}>
          <header className="board-column-head">
            <h2>{title}</h2>
            <span className="board-count" title="Карточек; серым — КБ">{filtered ? `${list.length} из ${all.length}` : list.length}
              {column !== "production" && <span className="muted"> · {kbCount(list)} КБ</span>}</span>
          </header>
          {columnTools(column, list)}
          <div className="board-column-body">
            {column === "production" ? (list.length ? productionGroups(list).map(({ stage, cards: own }) => {
              const open = !isFolded(stage, own); const waitingKbs = handedCount(own);
              return <div key={stage} className="board-group">
                <button type="button" className="board-group-head" aria-expanded={open} onClick={() => toggleGroup(stage, own)}>
                  <span aria-hidden="true">{open ? "▾" : "▸"}</span><span className="board-group-text"><StatusChip status={stage}>{stage}</StatusChip> · {own.length} {plural(own.length, ["проект", "проекта", "проектов"])} · {kbCount(own)} КБ{!open && waitingKbs > 0 && ` · ждёт приёмки ${waitingKbs} КБ`}</span></button>
                {open && <Cards cards={own} busy={busy} rights={rights} onOpen={onOpen} onAction={onAction} onPrint={onPrint} menuOf={menuOf} empty="" />}
              </div>;
            }) : <div className="board-empty muted">{filtered ? "Ничего не найдено." : EMPTY.production}</div>) : <>
              <Cards cards={list} busy={busy} rights={rights} onOpen={onOpen} onAction={onAction} onPrint={onPrint} menuOf={menuOf} empty={filtered ? "Ничего не найдено." : EMPTY[column]} />
              {column === "shipped" && <button type="button" className="board-journal link-button" onClick={onJournal}>Старше 30 дней — в «Журнале»</button>}
            </>}
          </div>
        </section>;
      })}
    </div>
  </div>;
}
