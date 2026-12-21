import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { etkEndLetter, etkEndText } from "./etkEndLetter";
import type { ProjectTechcard } from "./api";
import { etkPfGroups, type EtkPfOperation } from "./etkRoute";
import { etkLabelObject } from "./etkSheetModel";
import { ETK_SHEET_MODES, useEtkSheetMode } from "./etkSheetMode";
import { StatusChip } from "./StatusChip";
import "./EtkSheet.css";

/* Каркас «Листа ТК» (макет TC-MOCK, А.1): шапка в одну строку, вкладки, переключатель режима текста, оглавление
   операций. Внутри операции остаётся карточка `EtkOperationCard` — её слой по режиму меняют следующие срезы. */

/** Корень листа: `data-etk-mode` — выбранный режим текста (его читают следующие срезы и тесты). */
export function EtkSheetRoot({ children, shell = false }: { children: ReactNode; shell?: boolean }) {
  const { mode } = useEtkSheetMode();
  return <div className={shell ? "etk-sheet etk-sheet-shell" : "etk-sheet"} data-etk-mode={mode}>{children}</div>;
}

/** Кнопка «Печать ▾» шапки листа: пункты — печать комплекта и листов операций. Enter/Пробел и ↓ открывают, стрелки ходят по пунктам,
 *  Esc закрывает и возвращает фокус на кнопку. Вид — общий `more-menu` (как «Ещё ▾» карточки проекта). */
export function EtkPrintMenu({ items }: { items: Array<{ label: string; run: () => void }> }) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (event: MouseEvent) => { if (root.current && !root.current.contains(event.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);
  useEffect(() => { if (open) root.current?.querySelector<HTMLButtonElement>("[role=menuitem]")?.focus(); }, [open]);
  const close = (focus: boolean) => { setOpen(false); if (focus) trigger.current?.focus(); };
  function move(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape") { event.preventDefault(); close(true); return; }
    if (event.key === "Tab") { close(false); return; }
    const list = Array.from(root.current?.querySelectorAll<HTMLButtonElement>("[role=menuitem]") ?? []);
    const at = list.indexOf(document.activeElement as HTMLButtonElement);
    const step = event.key === "ArrowDown" ? 1 : event.key === "ArrowUp" ? -1 : 0;
    const target = event.key === "Home" ? 0 : event.key === "End" ? list.length - 1 : step ? (at + step + list.length) % list.length : -1;
    if (target < 0) return;
    event.preventDefault();
    list[target]?.focus();
  }
  return <div className="more-menu etk-print-menu" ref={root} onKeyDown={move}>
    <button type="button" ref={trigger} className="secondary small" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}
      onKeyDown={(event) => { if (event.key === "ArrowDown" && !open) { event.preventDefault(); setOpen(true); } }}>Печать ▾</button>
    {open && <div className="more-menu-list" role="menu">{items.map((item) =>
      <button key={item.label} type="button" role="menuitem" onClick={() => { close(true); item.run(); }}>{item.label}</button>)}</div>}
  </div>;
}

/** Окно задания на планшете и телефоне (макеты 04/05): одна шапка, поэтому строка листа с переключателем режима и печатью уходит
 *  в «⋯» шапки окна. Внутри — режим текста (на телефоне; на планшете он рядом, в шапке), строка о ревизии, печать и то, что
 *  передал хозяин окна (на телефоне — «Простой…»). Esc закрывает меню и возвращает фокус на «⋯». */
export function EtkHeadMenu({ info, items, withMode, children }: {
  info?: string; items: Array<{ label: string; run: () => void }>; withMode: boolean; children?: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (event: Event) => { if (root.current && !root.current.contains(event.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", away);
    document.addEventListener("touchstart", away);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("touchstart", away); };
  }, [open]);
  const close = (focus: boolean) => { setOpen(false); if (focus) trigger.current?.focus(); };
  return <div className="etk-head-tools" ref={root}
    onKeyDown={(event) => { if (event.key === "Escape" && open) { event.preventDefault(); event.stopPropagation(); close(true); } }}>
    {!withMode && <EtkModeSwitch labelled={false} />}
    <div className="more-menu">
      <button type="button" ref={trigger} className="secondary etk-head-more" aria-haspopup="true" aria-expanded={open} aria-label="Режим, печать и другое"
        onClick={() => setOpen(!open)}>⋯</button>
      {open && <div className="more-menu-list etk-head-menu">
        {info && <p className="etk-head-info">{info}</p>}
        {withMode && <EtkModeSwitch labelled={false} />}
        {items.map((item) => <button key={item.label} type="button" onClick={() => { close(false); item.run(); }}>{item.label}</button>)}
        {children}
      </div>}
    </div>
  </div>;
}

/** Тираж изделия из комплекта документа («40»); нет — пусто. */
export function etkBatchOf(card: Pick<ProjectTechcard, "document">): string {
  const kit = card.document?.kit;
  const value = kit && typeof kit === "object" ? (kit as Record<string, unknown>).part_quantity : "";
  return String(value ?? "").trim();
}

/** Шапка окна листа — одна строка макета: «Лист ТК · изделие и КБ · название · ред. N · статус · тираж · ×». Лишние кнопки хозяина
 *  (карточка проекта) — слева от ×. */
export function EtkWindowHead({ card, close, children }: {
  card: Pick<ProjectTechcard, "project" | "item_index" | "product_name" | "status" | "revision" | "document">;
  close: () => void; children?: ReactNode;
}) {
  const batch = etkBatchOf(card);
  return <header className="manual-stock-head tc-window-head etk-window-head">
    <div className="tc-window-title">
      <h2>Лист ТК</h2>
      <strong className="etk-sheet-head-id">{card.project} · {card.item_index}</strong>
      {card.product_name && <span className="muted etk-sheet-head-product" title={card.product_name}>{card.product_name}</span>}
      {card.status === "Выдана" && <span className="muted">ред. {card.revision}</span>}
      <StatusChip status={card.status} />
      {batch && <span className="etk-sheet-head-batch">тираж <b>{batch} шт</b></span>}
    </div>
    <div className="tc-window-acts">{children}<button type="button" className="tc-win-x" aria-label="Закрыть" title="Закрыть (Esc)" onClick={close}>×</button></div>
  </header>;
}

/** Нижняя полоса листа (макет): слева действия с документом (`left`: «Пересобрать») и ревизия с тем, что в ней изменено,
 *  справа печать — пересборка не стоит рядом с кнопками печати (ETK-MACHINE). `title` — полная строка ревизии. */
export function EtkSheetFooter({ info, title, left, hidden, children }: { info: string; title?: string; left?: ReactNode; hidden?: boolean; children?: ReactNode }) {
  return <footer className="etk-sheet-footer" hidden={hidden}>
    {left && <span className="etk-sheet-footer-left">{left}</span>}
    <span className="etk-sheet-footer-info muted" title={title}>{info}</span>
    <span className="etk-sheet-footer-acts">{children}</span>
  </footer>;
}

export type EtkSheetTab = "ops" | "scheme" | "td" | "journal";

/** Шапка выданной ЭТК одной строкой: изделие, проект и КБ, ревизия с датой, статус, тираж; справа — действия листа. */
export function EtkSheetHead({ card, revisionText, batch, children }: {
  card: Pick<ProjectTechcard, "project" | "item_index" | "product_name" | "status">;
  revisionText: string; batch: string; children?: ReactNode;
}) {
  return <div className="etk-sheet-head">
    <strong className="etk-sheet-head-name">Лист ТК</strong>
    <span className="etk-sheet-head-id">{card.project} · {card.item_index}</span>
    {card.product_name && <span className="muted etk-sheet-head-product" title={card.product_name}>{card.product_name}</span>}
    <span className="muted">{revisionText}</span>
    <StatusChip status={card.status} />
    {batch && <span className="etk-sheet-head-batch">тираж <b>{batch} шт</b></span>}
    <span className="etk-sheet-head-actions">{children}</span>
  </div>;
}

export interface EtkTabSpec { id: EtkSheetTab; label: string; count?: number }

/** Идентификаторы пары вкладка–панель: панель вкладки читает `etkPanelProps(prefix, id)`. */
export function etkPanelProps(prefix: string, id: EtkSheetTab) {
  return { role: "tabpanel" as const, id: `${prefix}-panel-${id}`, "aria-labelledby": `${prefix}-tab-${id}` };
}

/** Вкладки листа: `role=tablist`, стрелки/Home/End переключают и переносят фокус (как у других вкладок ERP). */
export function EtkTabs({ prefix, tabs, value, onChange }: { prefix: string; tabs: EtkTabSpec[]; value: EtkSheetTab; onChange: (tab: EtkSheetTab) => void }) {
  function key(event: KeyboardEvent<HTMLDivElement>) {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const at = Math.max(0, tabs.findIndex((tab) => tab.id === value));
    const next = event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1
      : (at + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
    onChange(tabs[next].id);
    event.currentTarget.querySelector<HTMLButtonElement>(`#${CSS.escape(`${prefix}-tab-${tabs[next].id}`)}`)?.focus();
  }
  return <div className="seg-tabs etk-tabs" role="tablist" aria-label="Разделы листа ТК" onKeyDown={key}>
    {tabs.map((tab) => <button key={tab.id} type="button" role="tab" id={`${prefix}-tab-${tab.id}`} aria-controls={`${prefix}-panel-${tab.id}`}
      aria-label={tab.count !== undefined ? `${tab.label} ${tab.count}` : undefined} aria-selected={tab.id === value} tabIndex={tab.id === value ? 0 : -1} className={tab.id === value ? "on" : ""} onClick={() => onChange(tab.id)}>
      {tab.label}{tab.count !== undefined && <span className="etk-tab-n">{tab.count}</span>}
    </button>)}
  </div>;
}

/** «У станка / Полный по СТО» — один переключатель на весь документ (радиокнопки: стрелки работают сами). */
export function EtkModeSwitch({ labelled = true }: { labelled?: boolean }) {
  const { mode, setMode } = useEtkSheetMode();
  const name = useId();
  return <div className="etk-mode">
    {labelled && <span className="muted" aria-hidden="true">Текст во всём документе</span>}
    <div className="seg-tabs etk-seg" role="radiogroup" aria-label="Текст во всём документе">
      {ETK_SHEET_MODES.map((item) => <label key={item.mode} className={item.mode === mode ? "on" : ""}>
        <input type="radio" name={name} value={item.mode} checked={item.mode === mode} onChange={() => setMode(item.mode)} />
        {item.label}
      </label>)}
    </div>
  </div>;
}

export interface EtkTocItem { index: number; number: number; title: string; sub?: string; full?: string }
export interface EtkTocGroup { key: string; heading: string; items: EtkTocItem[]; /** Полный заголовок, если в оглавлении он сокращён. */ headingFull?: string }

/** Первое предложение куска названия: до двоеточия или « — » («Провода нарезаны — 1 шт по» → «Провода нарезаны»). */
function pfHead(part: string): string {
  const head = (part.split(/:|\s[—–]\s/)[0] ?? part).replace(/\s+/g, " ").trim();
  return head ? head.charAt(0).toLocaleUpperCase("ru-RU") + head.slice(1) : "";
}

/** Заголовок ПФ в оглавлении. Название ПФ накопительное: «Провода нарезаны — 1 шт по ; трубка надета на провода» — звенья
 *  через «;», каждое добавляет шаг; в заголовок идёт последнее звено (что добавлено на этом ПФ), а не одинаковое для всех
 *  начало. Если «;» стоит в перечне после «:» («Провода нарезаны: ПВАМ белый; ПВАМ чёрный») — это один шаг, берётся его начало. */
export function etkPfShortName(name: string): string {
  const parts = name.split(";").map((part) => part.replace(/\s+/g, " ").trim()).filter(Boolean);
  const chain = parts.length > 1 && !parts[0].includes(":");
  return pfHead(chain ? parts[parts.length - 1] : parts[0] ?? name) || name.trim();
}

const PF_OBJECT_MAX = 44;
/** Чем название ПФ отличается от соседей с тем же коротким заголовком: последнее звено цепочки или перечня, иначе предмет
 *  после « — » (без количества «1 шт по»). Пусто — различать нечем. */
function etkPfDistinct(name: string, short: string): string {
  const parts = name.split(";").map((part) => part.replace(/\s+/g, " ").trim()).filter(Boolean);
  const candidates = [parts.length > 1 ? parts[parts.length - 1] : "", parts[0]?.includes(":") ? parts[0].split(":").slice(1).join(":").trim() : "", etkLabelObject(name)];
  const pick = candidates.map((text) => text.trim()).find((text) => text && !/^\d+\s*шт/i.test(text) && pfHead(text) !== short && text !== short) ?? "";
  return pick.length > PF_OBJECT_MAX ? `${pick.slice(0, PF_OBJECT_MAX - 1).trimEnd()}…` : pick;
}

/** Оглавление операций: по ПФ схемы (заголовок как на схеме: «ПФ 2 · Трубки»), без схемы — одним списком. Операции вне
 *  блоков схемы не теряются — в конце, без заголовка. */
export function etkTocGroups<T extends { position?: number; side?: unknown }>(route: Parameters<typeof etkPfGroups>[0], list: T[],
  title: (item: T, index: number) => string, sub?: (item: T) => string, full?: (item: T, index: number) => string): EtkTocGroup[] {
  // Названия операций и ПФ пишет генератор: буква конца на листе — «А» / «Б» (etkEndText), как в шапке операции.
  const titles = list.map((entry, index) => etkEndText(title(entry, index)));
  // Две операции с одним названием («Пайка разъёма X1…X10 — TS-1» ×2) различает сторона, если она есть в данных операции.
  const sideTitle = (index: number) => {
    const side = etkEndLetter(list[index].side);
    return side && !/сторон/i.test(titles[index]) && titles.filter((other) => other === titles[index]).length > 1 ? `${titles[index]} (сторона ${side})` : titles[index];
  };
  const item = (index: number): EtkTocItem => ({
    index, number: list[index].position || index + 1,
    title: sideTitle(index), sub: sub?.(list[index]) || undefined, full: full ? etkEndText(full(list[index], index)) : undefined,
  });
  const groups = etkPfGroups(route, list as unknown as EtkPfOperation[]);
  if (!groups.length) return [{ key: "all", heading: "", items: list.map((_, index) => item(index)) }];
  const placed = new Set<number>();
  // Заголовки ПФ с одинаковой короткой частью («ПФ 1.1 · Резка + зачистка» ×4) сохраняют предмет полного названия («— X1»).
  const shorts = groups.map((group) => etkPfShortName(etkEndText(group.name ?? "")));
  const result = groups.map((group, at): EtkTocGroup => {
    const items = group.ops.filter((position) => position >= 1 && position <= list.length && !placed.has(position))
      .map((position) => { placed.add(position); return item(position - 1); });
    const name = etkEndText(group.name ?? "");
    const full = `ПФ ${group.label}${name ? ` · ${name}` : ""}`.trim();
    const object = name && shorts.filter((short) => short === shorts[at]).length > 1 ? etkPfDistinct(name, shorts[at]) : "";
    const heading = `ПФ ${group.label}${name ? ` · ${shorts[at]}${object ? ` — ${object}` : ""}` : ""}`.trim();
    return { key: group.key, heading, headingFull: heading === full ? undefined : full, items };
  }).filter((group) => group.items.length);
  const rest = list.map((_, index) => index).filter((index) => !placed.has(index + 1));
  if (rest.length) result.push({ key: "rest", heading: "", items: rest.map(item) });
  return result;
}

/** Уже ли окно браузера порога: на узком оглавление — выпадающий список, чтобы документ держал ширину. */
export function useNarrow(px: number): boolean {
  const query = `(max-width: ${px - 1}px)`;
  const read = () => typeof window.matchMedia === "function" && window.matchMedia(query).matches;
  const [narrow, setNarrow] = useState(read);
  useEffect(() => {
    if (typeof window.matchMedia !== "function") return;
    const media = window.matchMedia(query);
    const change = () => setNarrow(media.matches);
    change();
    media.addEventListener?.("change", change);
    return () => media.removeEventListener?.("change", change);
  }, [query]);
  return narrow;
}

export const ETK_TOC_NARROW = 1100;

/** Оглавление: слева колонкой (липкой) от 1100 px, уже — выпадающим списком над операцией. */
export function EtkToc({ groups, selected, onPick }: { groups: EtkTocGroup[]; selected: number; onPick: (index: number) => void }) {
  const narrow = useNarrow(ETK_TOC_NARROW);
  if (narrow) {
    return <div className="etk-toc etk-toc-select">
      <label>Операция
        <select value={selected} onChange={(event) => onPick(Number(event.target.value))}>
          {groups.map((group) => <optgroup key={group.key} label={group.heading || "Операции"} title={group.headingFull}>
            {group.items.map((item) => <option key={item.index} value={item.index} title={item.full}>{`${String(item.number).padStart(2, "0")} · ${item.title}`}</option>)}
          </optgroup>)}
        </select>
      </label>
    </div>;
  }
  return <nav className="etk-toc" aria-label="Операции листа">
    {groups.map((group) => <div key={group.key} className="etk-toc-group">
      {group.heading && <div className="etk-toc-pf" title={group.headingFull}>{group.heading}</div>}
      {group.items.map((item) => <button key={item.index} type="button" className={item.index === selected ? "etk-toc-op on" : "etk-toc-op"}
        aria-current={item.index === selected ? "true" : undefined} onClick={() => onPick(item.index)} title={item.full && item.full !== item.title ? item.full : undefined}>
        <span className="etk-toc-n">{item.number}</span>
        <span className="etk-toc-t">{item.title}{item.sub && <small>{item.sub}</small>}</span>
      </button>)}
    </div>)}
  </nav>;
}
