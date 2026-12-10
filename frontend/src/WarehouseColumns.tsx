import { useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";

/** The columns of the two stock tables: «Остатки по позициям» (one row per article) and «Таблица склада» (one row per lot). */
export type ColumnKey = "type" | "grn" | "balance" | "lots" | "place" | "received_on" | "series" | "article" | "name" | "warehouse" | "available" | "reserved" | "purpose"
  | "maker" | ArticleColumn | DocumentColumn;
/** Three articles of a lot (owner 28.10.2026): «Артикул номенклатуры» is ours (`article`), these two are the maker's and
 *  the seller's codes — off until switched on in «Колонки», they stand right after ours. */
export type ArticleColumn = "maker_article" | "supplier_article";
const ARTICLE_COLUMNS: ArticleColumn[] = ["maker_article", "supplier_article"];
/** The documents of a lot (owner 26.10.2026: «должно быть, но скрыто»): the names the УПД and the invoice give it, and
 *  the numbers, dates and file of its delivery. In both tables, off until switched on; a position of the grouped table
 *  shows the value its lots agree on, else «N разн.» (owner 26.10: «добавить сами столбцы»).
 *  «Файл счёта» has no source yet (purchasing's paid invoice ↔ delivery comes later) — no empty column for it. */
export type DocumentColumn = "upd_name" | "invoice_name" | "invoice_number" | "invoice_date" | "upd_number" | "upd_date" | "prd_number" | "prd_date" | "upd_file";
export const DOCUMENT_COLUMNS: DocumentColumn[] = ["upd_name", "invoice_name", "invoice_number", "invoice_date", "upd_number", "upd_date", "prd_number", "prd_date", "upd_file"];
/** Widths of the document columns, px. Switched on, they widen the table (it scrolls in its frame, the first column
 *  pinned) instead of squeezing the name and the article to «…». */
export const DOCUMENT_WIDTHS: Record<DocumentColumn, number> = {
  upd_name: 280, invoice_name: 240, invoice_number: 100, invoice_date: 100, upd_number: 100, upd_date: 100, prd_number: 110,
  prd_date: 100, upd_file: 84,
};

// With document columns on, every column but the name gets a fixed width (the % widths of styles.css would grow with
// the wider table and squeeze the name); the name takes the rest, at least NAME_MIN.
const FIXED_WIDTHS: Partial<Record<ColumnKey, number>> = {
  type: 150, grn: 168, balance: 98, lots: 76, available: 96, reserved: 92, place: 110, received_on: 84, series: 140, article: 200,
  maker_article: 170, supplier_article: 140,
  warehouse: 92, purpose: 104, maker: 150, ...DOCUMENT_WIDTHS,
};
const NAME_MIN = 320;
/** The optional columns that widen the table when switched on: the documents and the maker's / supplier's article. */
const WIDENING: ReadonlySet<ColumnKey> = new Set<ColumnKey>([...DOCUMENT_COLUMNS, ...ARTICLE_COLUMNS]);

/** Column widths and the table's min width when a widening column is shown; null — none shown (styles.css widths). */
export function documentsLayout(keys: ColumnKey[]): { minWidth: number; widths: Partial<Record<ColumnKey, number>> } | null {
  if (!keys.some((key) => WIDENING.has(key))) return null;
  const widths = Object.fromEntries(keys.filter((key) => key !== "name").map((key) => [key, FIXED_WIDTHS[key] ?? 100]));
  const minWidth = Object.values(widths).reduce((sum, width) => sum + width, 0) + (keys.includes("name") ? NAME_MIN : 0);
  return { minWidth, widths };
}
export type TableKind = "grouped" | "flat";
export interface ColumnLayout { order: ColumnKey[]; hidden: ColumnKey[] }
export type ColumnLayouts = Record<TableKind, ColumnLayout>;

// The order of the SUPPLYMAP portal stock view (owner, 24.09.2026): the storekeeper looks for ГРН, quantity and shelf
// first; the name is flexible and takes what is left, the warehouse closes the row. «Таблица склада» (ERP only) keeps
// the same order with «Партий» left out. Since 22.10 the quantity read first is «Свободно» (balance minus reserve): the
// raw «Остаток» is optional (it stays in the tooltip of «Свободно» and in the group header).
const DEFAULT_ORDER: Record<TableKind, ColumnKey[]> = {
  grouped: ["type", "grn", "available", "reserved", "balance", "lots", "place", "received_on", "series", "article", ...ARTICLE_COLUMNS, "name", "purpose", "warehouse", "maker", ...DOCUMENT_COLUMNS],
  flat: ["type", "grn", "available", "reserved", "balance", "place", "received_on", "series", "article", ...ARTICLE_COLUMNS, "name", "purpose", "warehouse", "maker", ...DOCUMENT_COLUMNS],
};
// «Назначение» (the project a lot is kept for) is optional in both tables; «Остаток» is off in both
// tables: «Свободно» + «Резерв» already say it, and reading the raw balance misleads (owner, 22.10). «Производитель» and
// the documents are there for whoever switches them on in «Колонки» (owner 26.10).
// «Партий» is off too: a row is one lot (owner 27.10), so it reads 1 in every row (product walk 08.12); the group header
// still counts the lots.
const DEFAULT_HIDDEN: Record<TableKind, ColumnKey[]> = {
  grouped: ["balance", "lots", "purpose", "maker", ...ARTICLE_COLUMNS, ...DOCUMENT_COLUMNS],
  flat: ["balance", "purpose", "maker", ...ARTICLE_COLUMNS, ...DOCUMENT_COLUMNS],
};

/** The person's layout of each table on the server (personalViews.ts): one view per table of «Материалы и комплектующие». */
export const STOCK_VIEWS: Record<TableKind, string> = { grouped: "stock.grouped", flat: "stock.flat" };
export const TABLE_KINDS: TableKind[] = ["grouped", "flat"];

export const COLUMN_TITLES: Record<ColumnKey, string> = {
  name: "Наименование", article: "Артикул номенклатуры", maker_article: "Артикул производителя",
  supplier_article: "Артикул поставщика", grn: "ГРН", balance: "Остаток", lots: "Партий", available: "Свободно", reserved: "Резерв",
  place: "Место", received_on: "Принято", warehouse: "Склад", purpose: "Назначение", series: "Партия поставщика", type: "Тип", maker: "Производитель",
  upd_name: "Наим. по УПД", invoice_name: "Наим. по счёту", invoice_number: "№ счёта", invoice_date: "Дата счёта",
  upd_number: "№ УПД", upd_date: "Дата УПД", prd_number: "№ ПРД", prd_date: "Дата ПРД", upd_file: "Файл УПД",
};

/** Header tooltips of the columns that need one. */
export const COLUMN_HINTS: Partial<Record<ColumnKey, string>> = {
  received_on: "день приёмки партии на склад (как «поступило» на этикетке); пусто — партия принята до переноса в ERP",
  available: "остаток минус резерв", reserved: "под какие заявки — в подсказке ячейки",
  article: "наш общепринятый артикул", maker_article: "артикул, с которым позиция вышла с завода",
  supplier_article: "артикул, под которым позиция в продаже у поставщика",
  upd_name: "строка товара, как напечатана в УПД", invoice_name: "строка товара в оплаченном счёте",
  prd_number: "платёжно-расчётный документ из УПД", upd_file: "скан или файл ЭДО поставки",
};

/** A position (several lots) in one cell: the value every lot that has one agrees on, else «N разн.» with the values in
 *  the tooltip; an empty text — no lot has a value. Lots without a value don't count as a difference (an old lot has
 *  no УПД name; the others still say what it is). */
export function agreeing(values: string[]): { text: string; title?: string; many: boolean } {
  const found = [...new Set(values.map((value) => value.trim()).filter(Boolean))];
  if (!found.length) return { text: "", many: false };
  if (found.length === 1) return { text: found[0], title: found[0], many: false };
  return { text: `${found.length} разн.`, title: `У партий разные значения:\n${found.join("\n")}`, many: true };
}

/** A row of either table is one lot (owner 27.10), so the place is one «Место» in both. */
export function columnTitle(key: ColumnKey) {
  return COLUMN_TITLES[key];
}

export function defaultLayout(kind: TableKind): ColumnLayout {
  return { order: [...DEFAULT_ORDER[kind]], hidden: [...DEFAULT_HIDDEN[kind]] };
}

export const REQUIRED_STOCK_COLUMNS: readonly ColumnKey[] = ["name", "available", "place"];

/** The columns the storekeeper finds a lot by: they never sit right of «Наименование». */
const KEY_COLUMNS: readonly ColumnKey[] = ["grn", "available", "place"];

/** ГРН, «Свободно» and the place never sit right of «Наименование»: the name is the flexible column, so in a wide personal
 *  view everything after it runs off a 16" screen (prod checks 26.11 and 08.12.2026: ГРН ended at 1891 px). Late ones move
 *  just before the name; earlier positions are kept. */
export function stockInView(order: ColumnKey[]): ColumnKey[] {
  const late: ColumnKey[] = order.slice(order.indexOf("name") + 1).filter((key) => KEY_COLUMNS.includes(key));
  if (!order.includes("name") || !late.length) return order;
  const rest = order.filter((key) => !late.includes(key));
  const at = rest.indexOf("name");
  return [...rest.slice(0, at), ...late, ...rest.slice(at)];
}

/** The optional columns of a table wider than the screen: the documents, the maker's and seller's articles and the maker. */
const TAIL_COLUMNS: ReadonlySet<ColumnKey> = new Set<ColumnKey>([...WIDENING, "maker"]);

/** A table wider than the screen (a widening column is on) puts its own columns first and the optional ones after them, each
 *  part in the person's order: the name, ГРН, «Свободно» and the place stay in the first screen at 1536 px and the documents
 *  are read by scrolling (product walk 08.12, STK-20: on prod four optional columns pushed ГРН and the name off a 16" screen). */
export function wideOrder(keys: ColumnKey[]): ColumnKey[] {
  if (!keys.some((key) => WIDENING.has(key))) return keys;
  return [...keys.filter((key) => !TAIL_COLUMNS.has(key)), ...keys.filter((key) => TAIL_COLUMNS.has(key))];
}

/** Required stock columns stay visible even in an older personal view; grouping replaces its own column. */
export function shownColumns(layout: ColumnLayout, groupColumn: ColumnKey | null): ColumnKey[] {
  return stockInView(layout.order).filter((key) => REQUIRED_STOCK_COLUMNS.includes(key) || (key !== groupColumn && !layout.hidden.includes(key)));
}

/** An optional column filled in fewer than this share of the lots is junk for the table (owner 23.10, sparse columns): it is
 *  neither shown nor offered in «Колонки». Below `SPARSE_MIN_LOTS` loaded lots every filled column counts. */
export const SPARSE_SHARE = 0.05;
export const SPARSE_MIN_LOTS = 20;

/** Whether a column with `filled` of `total` lots holding a value is worth a column. */
export function filledEnough(key: ColumnKey, filled: number, total: number): boolean {
  if (REQUIRED_STOCK_COLUMNS.includes(key) || key === "received_on") return true; // asked for by the owner (10.12): never «junk»
  if (filled === 0) return false;
  return total < SPARSE_MIN_LOTS || filled / total >= SPARSE_SHARE;
}

/** The columns of the chooser, in the order of the table. */
export function chooserColumns(layout: ColumnLayout, groupColumn: ColumnKey | null): ColumnKey[] {
  return stockInView(layout.order).filter((key) => key !== groupColumn);
}

/** One step of `key` towards the start (-1) or the end (+1) among the columns the viewer sees in the chooser. */
export function moveColumn(order: ColumnKey[], key: ColumnKey, step: -1 | 1, among: ColumnKey[]): ColumnKey[] {
  const at = among.indexOf(key);
  const neighbour = among[at + step];
  if (at < 0 || !neighbour) return order;
  const next = [...order];
  const from = next.indexOf(key);
  const to = next.indexOf(neighbour);
  [next[from], next[to]] = [next[to], next[from]];
  return next;
}

// A new key: the old saved sets (`erp-table:stock-columns`, hidden columns only, name first) do not fit the new order.
const STORAGE_KEY = "erp-table:stock-columns:v3";

/** A saved layout of any earlier version (this browser's or the server's) fitted to the columns of today. */
export function readLayout(kind: TableKind, saved: unknown): ColumnLayout {
  const fallback = defaultLayout(kind);
  if (!saved || typeof saved !== "object") return fallback;
  const { order, hidden } = saved as Partial<Record<keyof ColumnLayout, unknown>>;
  const known = (key: unknown): key is ColumnKey => typeof key === "string" && DEFAULT_ORDER[kind].includes(key as ColumnKey);
  const savedOrder = Array.isArray(order) ? [...new Set(order.filter(known))] : [];
  // A column the saved order does not know (added later) stands after its neighbour of the default order («Резерв»
  // after «Остаток»), or at the end when that neighbour is not there.
  const merged = [...savedOrder];
  const added: ColumnKey[] = [];
  DEFAULT_ORDER[kind].forEach((key, index) => {
    if (merged.includes(key)) return;
    added.push(key);
    const before = merged.indexOf(DEFAULT_ORDER[kind][index - 1]);
    merged.splice(before < 0 ? merged.length : before + 1, 0, key);
  });
  return {
    order: merged,
    hidden: Array.isArray(hidden)
      ? [...new Set([...hidden.filter(known), ...added.filter((key) => DEFAULT_HIDDEN[kind].includes(key))])].filter((key) => key !== "name")
      : fallback.hidden,
  };
}

/** What this browser kept, table by table, as stored (a table never changed here is absent). */
export function readLocalLayouts(): Partial<Record<TableKind, unknown>> {
  try {
    const parsed = JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? "null");
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {}; // storage unavailable or damaged: the default
  }
}

export function readLayouts(): ColumnLayouts {
  const saved = readLocalLayouts();
  return { grouped: readLayout("grouped", saved.grouped), flat: readLayout("flat", saved.flat) };
}

export function writeLayouts(layouts: ColumnLayouts) {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(layouts));
  } catch { /* the choice lives until reload */ }
}

/** «Колонки ▾»: which columns to show and in what order (↑/↓), «По умолчанию» puts them back. Opens under the button. */
export function ColumnChooser({ keys, hidden, onToggle, onMove, onReset }: {
  keys: ColumnKey[];
  hidden: ColumnKey[];
  onToggle: (key: ColumnKey, shown: boolean) => void;
  onMove: (key: ColumnKey, step: -1 | 1) => void;
  onReset: () => void;
}) {
  return <ColumnChooserMenu keys={keys} hidden={hidden} titleOf={columnTitle} requiredKey="name" requiredKeys={REQUIRED_STOCK_COLUMNS}
    onToggle={onToggle} onMove={onMove} onReset={onReset} />;
}

/** The stock chooser, also used by the project load sheet. Fixed keys cannot be moved past. */
export function ColumnChooserMenu<K extends string>({ keys, hidden, titleOf, requiredKey, requiredKeys, fixedKey, onToggle, onMove, onDrop, onReset, resetLabel = "По умолчанию" }: {
  keys: K[];
  hidden: K[];
  titleOf: (key: K) => string;
  requiredKey: K;
  requiredKeys?: readonly K[];
  fixedKey?: K;
  onToggle: (key: K, shown: boolean) => void;
  onMove: (key: K, step: -1 | 1) => void;
  onDrop?: (key: K, target: K) => void;
  onReset: () => void;
  resetLabel?: string;
}) {
  const [open, setOpen] = useState(false);
  const [dragging, setDragging] = useState<K | null>(null);
  const root = useRef<HTMLDivElement>(null);
  // After a step the focus stays on the same arrow (the list is re-ordered under it), or on the other one at the end.
  const focusAfter = useRef<{ key: K; step: -1 | 1 } | null>(null);
  useEffect(() => {
    if (!open) return;
    // A tap outside, or the focus leaving the list, closes it (the same as the menu «Ещё»).
    const leave = (event: Event) => { if (!root.current?.contains(event.target as Node)) setOpen(false); };
    document.addEventListener("pointerdown", leave);
    document.addEventListener("focusin", leave);
    return () => {
      document.removeEventListener("pointerdown", leave);
      document.removeEventListener("focusin", leave);
    };
  }, [open]);
  useEffect(() => {
    const target = focusAfter.current;
    if (!target) return;
    focusAfter.current = null;
    const row = root.current?.querySelector<HTMLElement>(`[data-column="${target.key}"]`);
    (row?.querySelector<HTMLButtonElement>(`button[data-step="${target.step}"]:not(:disabled)`)
      ?? row?.querySelector<HTMLButtonElement>("button:not(:disabled)"))?.focus();
  }, [keys]);

  function onKeyDown(event: ReactKeyboardEvent<HTMLDivElement>) {
    if (event.key !== "Escape" || !open) return;
    event.stopPropagation();
    setOpen(false);
    root.current?.querySelector<HTMLButtonElement>(".column-trigger")?.focus();
  }

  return <div className="column-menu" ref={root} onKeyDown={onKeyDown}>
    <button type="button" className="secondary column-trigger" aria-expanded={open} onClick={() => setOpen((value) => !value)}>Колонки</button>
    {open && <div className="column-popover" role="group" aria-label="Показывать колонки">
      <div className="column-popover-head">Показывать колонки</div>
      <ul>
        {keys.map((key, index) => <li key={key} data-column={key} className={dragging === key ? "dragging" : undefined}
          onDragOver={(event) => { if (dragging && key !== fixedKey) event.preventDefault(); }}
          onDrop={(event) => { event.preventDefault(); if (dragging && dragging !== key && key !== fixedKey) onDrop?.(dragging, key); setDragging(null); }}>
          <span className="column-choice">
            {onDrop && key !== fixedKey && <span className="column-grip" draggable aria-hidden="true" title="Перетащите, чтобы переставить"
              onDragStart={(event) => { setDragging(key); event.dataTransfer.effectAllowed = "move"; event.dataTransfer.setData("text/plain", key); }}
              onDragEnd={() => setDragging(null)}>⠿</span>}
          <label className="check-inline">
            <input type="checkbox" checked={key === requiredKey || requiredKeys?.includes(key) || !hidden.includes(key)} disabled={key === requiredKey || requiredKeys?.includes(key)} onChange={(event) => onToggle(key, event.target.checked)} />
            {titleOf(key)}
          </label>
          </span>
          <button type="button" className="column-step" data-step="-1" aria-label={`Выше: ${titleOf(key)}`} title="Левее в таблице" disabled={index === 0 || key === fixedKey || keys[index - 1] === fixedKey} onClick={() => { focusAfter.current = { key, step: -1 }; onMove(key, -1); }}>↑</button>
          <button type="button" className="column-step" data-step="1" aria-label={`Ниже: ${titleOf(key)}`} title="Правее в таблице" disabled={index === keys.length - 1 || key === fixedKey || keys[index + 1] === fixedKey} onClick={() => { focusAfter.current = { key, step: 1 }; onMove(key, 1); }}>↓</button>
        </li>)}
      </ul>
      <button type="button" className="link-button column-reset" onClick={onReset}>{resetLabel}</button>
    </div>}
  </div>;
}

/** Phone card mode of the stock tables: every cell gets the caption of its column («Остаток», «Место»…) as `data-label`,
 *  read from the header — the cells are drawn in WarehousePage, which this keeps untouched. Sort arrows are not a caption. */
export function labelStockCells(root: ParentNode = document) {
  root.querySelectorAll<HTMLTableElement>("table.stock-table").forEach((table) => {
    const heads = Array.from(table.querySelectorAll<HTMLTableCellElement>("thead th")).map((th) => (th.textContent ?? "").replace(/[▲▼]/g, "").trim());
    table.querySelectorAll<HTMLTableRowElement>("tbody > tr").forEach((row) => {
      if (row.classList.contains("stock-group-row") || row.classList.contains("stock-cards-row")) return;
      Array.from(row.cells).forEach((cell, index) => {
        const label = heads[index] ?? "";
        if (cell.getAttribute("data-label") !== label) cell.setAttribute("data-label", label);
      });
    });
  });
}

/** Keeps `labelStockCells` current while the screen redraws (one pass per frame). Returns the stop function. */
export function watchStockLabels(doc: Document = document): () => void {
  const win = doc.defaultView;
  if (!win || typeof win.MutationObserver !== "function") return () => undefined;
  let frame = 0;
  const run = () => { frame = 0; labelStockCells(doc); };
  const observer = new win.MutationObserver(() => { if (!frame) frame = win.requestAnimationFrame(run); });
  observer.observe(doc.body, { childList: true, subtree: true });
  run();
  return () => { observer.disconnect(); if (frame) win.cancelAnimationFrame(frame); };
}
