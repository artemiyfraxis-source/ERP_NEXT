import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { RowActionMenu } from "./RowActionMenu";
import type { DbTab, TabDef } from "./referenceTabs";
import "./referencesFrame.css";

/* Шапка «Базы данных» в одну строку (стандарт списка, PRINCIPLES §4; RD8 10.12.2026): название раздела, выбор группы
   вкладок («Разъёмы и контакты ▾» — все 21 вкладка с числами, по группам владельца 04.10) и вкладки выбранной группы с
   числом записей. Вкладки, которые не помещаются в строку, уходят в «Ещё N ▾»; открытая вкладка видна всегда. Вторая
   строка — строка инструментов самого списка (DataTable `frame`). Было: 21 кнопка в 5 подписанных группах, ~330 px. */

export type TabGroup = { title: string; tabs: TabDef[] };
type Count = (def: TabDef) => number | string | null;

const MORE_ROOM = 96;
/** Меню вкладок: 1220 px, на узком экране — во всю ширину; от краёв экрана не ближе 16 px. */
const MENU_WIDTH = 1220;
const MENU_GAP = 16;

export function ReferenceTabsHeader({ groups, tab, groupOf, count, onPick, aside }: {
  groups: TabGroup[];
  /** Открытая вкладка; `null` — открыт не список, а журнал. */
  tab: DbTab | null;
  /** Чья группа вкладок видна, когда открыт журнал (`tab` = null): строка вкладок не прыгает в другую группу (REF-14). */
  groupOf?: DbTab;
  count: Count;
  onPick: (tab: DbTab) => void;
  /** Справа в строке: «Загрузка базы…». */
  aside?: ReactNode;
}) {
  const all = groups.flatMap((group) => group.tabs);
  const shownTab = tab ?? groupOf;
  const group = groups.find((item) => item.tabs.some((def) => def.id === shownTab)) ?? groups[0];
  const single = all.length === 1;
  return <header className="page-head rf-head">
    <h1>База данных</h1>
    {!single && groups.length > 1 && <GroupPicker groups={groups} current={group} tab={tab} count={count} onPick={onPick} />}
    {group && <TabStrip key={group.title} tabs={group.tabs} tab={tab} count={count} onPick={onPick} />}
    {aside}
  </header>;
}

function TabButton({ def, active, count, onPick }: { def: TabDef; active: boolean; count: Count; onPick: (tab: DbTab) => void }) {
  const n = count(def);
  return <button type="button" className={active ? "rf-tab active" : "rf-tab"} aria-pressed={active} onClick={() => onPick(def.id)}>
    {def.label}{n !== null && <span className="rf-tab-count tnum" aria-hidden="true">{n}</span>}
  </button>;
}

/** Вкладки группы одной строкой: сколько помещается — кнопками, остальные — в «Ещё N ▾». */
function TabStrip({ tabs, tab, count, onPick }: { tabs: TabDef[]; tab: DbTab | null; count: Count; onPick: (tab: DbTab) => void }) {
  const strip = useRef<HTMLDivElement>(null);
  const ruler = useRef<HTMLDivElement>(null);
  const [fit, setFit] = useState(tabs.length);
  const counts = tabs.map((def) => String(count(def) ?? "")).join("\u0001");
  useLayoutEffect(() => {
    const box = strip.current;
    const marks = ruler.current;
    if (!box || !marks) return;
    const measure = () => {
      const room = box.clientWidth;
      const widths = Array.from(marks.children).map((child) => (child as HTMLElement).offsetWidth + 4);
      // jsdom and a hidden page have no layout: every tab stays a button
      if (!room || widths.every((width) => width <= 4)) { setFit(tabs.length); return; }
      let used = 0;
      let shown = 0;
      for (let at = 0; at < widths.length; at += 1) {
        const last = at === widths.length - 1;
        if (used + widths[at] + (last ? 0 : MORE_ROOM) > room) break;
        used += widths[at];
        shown += 1;
      }
      setFit(Math.max(1, shown));
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(box);
    return () => observer.disconnect();
  }, [tabs, counts]);
  const at = tabs.findIndex((def) => def.id === tab);
  // the open tab is always a button: when it would fall into «Ещё», it takes the last place that fits
  const shown = at >= fit ? [...tabs.slice(0, Math.max(0, fit - 1)), tabs[at]] : tabs.slice(0, fit);
  const rest = tabs.filter((def) => !shown.includes(def));
  return <div className="rf-tabs" ref={strip}>
    <nav className="rf-tab-row" aria-label="Вкладки группы">
      {shown.map((def) => <TabButton key={def.id} def={def} active={def.id === tab} count={count} onPick={onPick} />)}
      {rest.length > 0 && <RowActionMenu label={`Ещё вкладки: ${rest.length}`} caption={`Ещё ${rest.length} ▾`} buttonClass="rf-tab rf-more"
        items={rest.map((def) => { const n = count(def); return { label: n === null ? def.label : `${def.label} · ${n}`, run: () => onPick(def.id) }; })} />}
    </nav>
    {/* the widths of every tab, measured off screen */}
    <div className="rf-ruler" ref={ruler} aria-hidden="true">
      {tabs.map((def) => <span key={def.id} className="rf-tab">{def.label}{count(def) !== null && <span className="rf-tab-count">{count(def)}</span>}</span>)}
    </div>
  </div>;
}

/** Выбор группы: кнопка с названием открытой группы; меню — все группы с их вкладками и числами. */
function GroupPicker({ groups, current, tab, count, onPick }: { groups: TabGroup[]; current?: TabGroup; tab: DbTab | null; count: Count; onPick: (tab: DbTab) => void }) {
  const [place, setPlace] = useState<{ top: number; left: number; width: number; maxHeight: number } | null>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const popup = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!place) return undefined;
    (popup.current?.querySelector<HTMLButtonElement>("button[aria-checked=true]") ?? popup.current?.querySelector<HTMLButtonElement>("button"))?.focus();
    const away = (event: Event) => {
      const target = event.target as Node;
      if (!opener.current?.contains(target) && !popup.current?.contains(target)) setPlace(null);
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === "Escape") { setPlace(null); opener.current?.focus(); return; }
      if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
      const items = Array.from(popup.current?.querySelectorAll<HTMLButtonElement>("button") ?? []);
      const at = items.indexOf(document.activeElement as HTMLButtonElement);
      items[(at + (event.key === "ArrowDown" ? 1 : items.length - 1)) % items.length]?.focus();
      event.preventDefault();
    };
    const close = () => setPlace(null);
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", key);
    window.addEventListener("resize", close);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", key); window.removeEventListener("resize", close); };
  }, [place]);
  return <>
    <button type="button" ref={opener} className="rf-group" aria-haspopup="menu" aria-expanded={Boolean(place)}
      aria-label={`Группа вкладок: ${current?.title ?? "все"}`} title="Все вкладки базы данных по группам"
      onClick={(event) => {
        if (place) { setPlace(null); return; }
        const box = event.currentTarget.getBoundingClientRect();
        const width = Math.min(MENU_WIDTH, window.innerWidth - 2 * MENU_GAP);
        const top = box.bottom + 4;
        // под кнопкой, но целиком на экране: меню у правого края сдвигается влево, длинное прокручивается внутри
        setPlace({ top, left: Math.max(MENU_GAP, Math.min(box.left, window.innerWidth - width - MENU_GAP)), width, maxHeight: Math.max(window.innerHeight - top - MENU_GAP, 200) });
      }}>{current?.title ?? "Вкладки"} <span aria-hidden="true">▾</span></button>
    {place && createPortal(<div className="rf-group-menu" role="menu" aria-label="Вкладки базы данных" ref={popup} data-esc-layer=""
      style={{ position: "fixed", ...place }}>
      {groups.map((group) => <div key={group.title} role="group" aria-label={group.title} className="rf-group-block">
        <div className="rf-group-title" aria-hidden="true">{group.title}</div>
        {group.tabs.map((def) => {
          const n = count(def);
          return <button key={def.id} type="button" role="menuitemradio" aria-checked={def.id === tab}
            onClick={() => { setPlace(null); opener.current?.focus(); onPick(def.id); }}>
            <span>{def.label}</span>{n !== null && <span className="rf-tab-count tnum" aria-hidden="true">{n}</span>}
          </button>;
        })}
      </div>)}
    </div>, document.body)}
  </>;
}
