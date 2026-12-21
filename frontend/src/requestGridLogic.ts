/* T7: logic of the request-creation grid — one row per position. No React here, so it is tested on its own.
   The generic paste pieces live in gridPaste.ts and are re-exported from here. */
import { applyGridPaste, dateToIso, hasHeaderRow as hasHeader, normalizeHeader, type PasteResult as GenericPasteResult } from "./gridPaste";

export { dateToIso, normalizeHeader };

export type Draft = {
  purpose: string;
  project_reference: string;
  delivery_point: string;
  name: string;
  item_type: string;
  design_article: string;
  quantity: string;
  unit: string;
  link: string;
  category: string;
  quality_document: string;
  procurement_deadline: string;
  planned_date: string;
  price: string;
  price_with_vat: string;
  comment: string;
};

/** The server takes at most this many positions in one request (`CreateRequestsInput`). */
export const GRID_LIMIT = 100;

/* SUPPLYMAP rcOpenForm RC_BULK_: filled once above the grid and applied to every position. */
export const COMMON_KEYS = [
  "purpose",
  "project_reference",
  "delivery_point",
  "category",
  "quality_document",
  "procurement_deadline",
  "planned_date",
] as const;
export type CommonKey = (typeof COMMON_KEYS)[number];
export type Common = Pick<Draft, CommonKey>;

export function dateAfter(days: number) {
  const date = new Date();
  date.setDate(date.getDate() + days);
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

export function emptyCommon(): Common {
  return {
    purpose: "RND",
    project_reference: "",
    delivery_point: "",
    category: "Общепром",
    quality_document: "Нет",
    procurement_deadline: dateAfter(7),
    planned_date: dateAfter(14),
  };
}

export function emptyDraft(common: Common = emptyCommon()): Draft {
  return {
    ...common,
    name: "",
    item_type: "Комплектующие",
    design_article: "",
    quantity: "1",
    unit: "шт",
    link: "",
    price: "",
    price_with_vat: "",
    comment: "",
  };
}

/* rcCategoryRule / Schema.gs passportRule_: ОП → «Да» жёстко; ИП → «Да», Общепром → «Нет» по умолчанию. */
export function applyCategoryRule<T extends Pick<Draft, "category" | "quality_document">>(value: T): T {
  if (value.category === "ОП") return { ...value, quality_document: "Да" };
  if (value.category === "ИП" && !value.quality_document) return { ...value, quality_document: "Да" };
  if (value.category === "Общепром" && !value.quality_document) return { ...value, quality_document: "Нет" };
  return value;
}

/* Field labels of the form, in SUPPLYMAP REQUEST_FORM_FIELDS order. Excel headers are recognized by the
   label or by the SUPPLYMAP sheet header (rcNormH); a trailing «*» (required marker on the template) is
   ignored, so a copied template recognizes. */
export const IMPORT_FIELDS: Array<{ key: keyof Draft; label: string; aliases: string[]; required: boolean }> = [
  { key: "purpose", label: "Назначение", aliases: [], required: true },
  { key: "project_reference", label: "Цель", aliases: ["Проект", "№ проекта"], required: false },
  { key: "delivery_point", label: "Точка отгрузки", aliases: ["Склад (куда доставить)", "Склад"], required: false },
  { key: "name", label: "Наименование", aliases: [], required: true },
  { key: "item_type", label: "Тип", aliases: [], required: false },
  { key: "category", label: "Категория", aliases: [], required: false },
  { key: "design_article", label: "Артикул КД", aliases: [], required: false },
  { key: "quantity", label: "Количество", aliases: ["Кол-во"], required: true },
  { key: "unit", label: "Единица", aliases: ["Ед.изм", "Ед. изм.", "Ед.", "Ед"], required: true },
  { key: "link", label: "Ссылка", aliases: [], required: false },
  { key: "quality_document", label: "Документ качества", aliases: ["Док. качества"], required: false },
  { key: "procurement_deadline", label: "Срок закупки", aliases: ["Дедлайн на закупку", "Дедлайн"], required: false },
  { key: "planned_date", label: "Плановая дата", aliases: ["План. дата"], required: false },
  { key: "price", label: "Цена", aliases: [], required: false },
  { key: "price_with_vat", label: "Цена с НДС", aliases: [], required: false },
  { key: "comment", label: "Комментарий", aliases: ["Примечание"], required: false },
];
export const LABEL_BY_KEY = Object.fromEntries(IMPORT_FIELDS.map((field) => [field.key, field.label])) as Record<keyof Draft, string>;
export const DATE_KEYS = new Set<keyof Draft>(["procurement_deadline", "planned_date"]);
/** Columns a pasted block may bring to «Оформить заявку»: what the grid shows. Project (and its purpose), warehouse and
 *  procurement deadline are chosen once in the header; there is no категория. */
export const FORM_PASTE_KEYS: ReadonlyArray<keyof Draft> = [
  "name", "item_type", "design_article", "quantity", "unit", "quality_document", "planned_date", "link", "price",
  "price_with_vat", "comment",
];
/** The Excel template = the grid's columns in the grid's order, named as the form names them (RQ-19). */
export const TEMPLATE_HEADERS = ["Наименование *", "Тип", "Артикул КД", "Количество *", "Единица *", "Документ качества",
  "План. дата", "Ссылка", "Цена", "Цена с НДС", "Примечание"];

/* ── Grid columns: what a fitter sees per position, in the order a pasted block fills them. ── */
export type GridKey =
  | "name" | "item_type" | "design_article" | "quantity" | "unit" | "category"
  | "quality_document" | "planned_date" | "link" | "price" | "price_with_vat" | "comment";

export const GRID_COLUMNS: Array<{ key: GridKey; label: string; required: boolean }> = [
  { key: "name", label: "Наименование", required: true },
  { key: "item_type", label: "Тип", required: false },
  { key: "design_article", label: "Артикул КД", required: false },
  { key: "quantity", label: "Кол-во", required: true },
  { key: "unit", label: "Ед.", required: true },
  { key: "category", label: "Категория", required: false },
  { key: "quality_document", label: "Док. качества", required: false },
  { key: "planned_date", label: "План. дата", required: false },
  { key: "link", label: "Ссылка", required: false },
  { key: "price", label: "Цена", required: false },
  { key: "price_with_vat", label: "Цена с НДС", required: false },
  { key: "comment", label: "Примечание", required: false },
];

export type TsvParse =
  | { rows: Array<Partial<Draft>>; recognized: string[]; unknown: string[] }
  | { error: string };

const DATE_KEY_SET: ReadonlySet<keyof Draft> = DATE_KEYS;
const MESSAGES = {
  short: "Нужны строка заголовков и хотя бы одна строка данных.",
  noHeaders:
    "Ни один заголовок не распознан. Названия колонок должны совпадать с полями формы " +
    "(Наименование, Количество, Единица …).",
};

/** A pasted block whose first line names at least one known column is read by headers. */
export function hasHeaderRow(text: string): boolean {
  return hasHeader(text, IMPORT_FIELDS);
}

/** «Вставить из Excel» → «Распознать»: the same reading the form's paste does (quoted cells, a title above the headers). */
export function parseExcelTsv(text: string): TsvParse {
  const cells = splitClipboard(text);
  if (cells.length < 2) return { error: MESSAGES.short };
  const found = findHeaderRow(cells);
  if (!found) return { error: MESSAGES.noHeaders };
  const rows = cells.slice(found.index + 1).filter((row) => row.some((cell) => cell.trim()))
    .map((row) => Object.fromEntries(found.fields.flatMap((field, c) => (field ? [[field.key, (row[c] ?? "").trim()]] : []))) as Partial<Draft>);
  const recognized = found.fields.flatMap((field) => (field ? [field.label] : []));
  const unknown = found.heads.filter((head, c) => !found.fields[c] && head.trim()).map((head) => head.trim());
  return { rows, recognized, unknown };
}

/* ── Clipboard of Excel / Google Sheets ── */

/** Rows of cells as Excel puts them on the clipboard: tab between cells, a line per row; a cell holding a tab, a line
 *  break or a quote comes in quotes with doubled inner quotes. A quote that never closes is plain text. Trailing empty
 *  lines are dropped. */
export function splitClipboard(text: string): string[][] {
  const source = text.replace(/\r\n?/g, "\n");
  const rows: string[][] = [];
  let row: string[] = [];
  let i = 0;
  while (i <= source.length) {
    let cell = "";
    if (source[i] === "\"") {
      let j = i + 1;
      let closed = false;
      while (j < source.length) {
        if (source[j] === "\"") {
          if (source[j + 1] === "\"") { cell += "\""; j += 2; continue; }
          closed = true; j += 1; break;
        }
        cell += source[j]; j += 1;
      }
      if (closed && (j >= source.length || source[j] === "\t" || source[j] === "\n")) {
        i = j;
      } else {
        cell = "";
        while (i < source.length && source[i] !== "\t" && source[i] !== "\n") { cell += source[i]; i += 1; }
      }
    } else {
      while (i < source.length && source[i] !== "\t" && source[i] !== "\n") { cell += source[i]; i += 1; }
    }
    row.push(cell);
    if (i >= source.length) { rows.push(row); break; }
    if (source[i] === "\n") { rows.push(row); row = []; }
    i += 1;
    if (i === source.length) { rows.push(row); break; }
  }
  while (rows.length && rows[rows.length - 1].every((cell) => !cell.trim())) rows.pop();
  return rows;
}

export type HeaderRow = { index: number; heads: string[]; fields: Array<(typeof IMPORT_FIELDS)[number] | null> };

/** The header row of a pasted block: the first line if it names a known column, else the first of the next four
 *  lines naming two (a title row above the table is skipped). A column named twice is read once — the first. */
export function findHeaderRow(cells: string[][]): HeaderRow | null {
  const byName = new Map<string, (typeof IMPORT_FIELDS)[number]>();
  for (const field of IMPORT_FIELDS) for (const name of [field.label, ...field.aliases]) byName.set(normalizeHeader(name), field);
  for (let index = 0; index < Math.min(cells.length - 1, 5); index += 1) {
    const heads = cells[index];
    const seen = new Set<keyof Draft>();
    const fields = heads.map((head) => {
      const field = byName.get(normalizeHeader(head)) ?? null;
      if (!field || seen.has(field.key)) return null;
      seen.add(field.key);
      return field;
    });
    if (fields.filter(Boolean).length >= (index === 0 ? 1 : 2)) return { index, heads, fields };
  }
  return null;
}

/* ── Numbers and dates the Russian way: «1 200,50», «2,5», «31.12.2026». ── */

const CURRENCY_RUB = /(₽|руб\.?|р\.|rub)$/i;
const CURRENCY_OTHER = /[$€£¥]|usd|eur|cny|юан|долл|евро/i;

/** The number as the server takes it («1200.50»), from what a person types or pastes: spaces between thousands, a
 *  decimal comma or point; with both a comma and a point the last one is the decimal mark. Digits are kept as written
 *  («120.50» stays «120.50»). Not a non-negative number — null. */
export function ruNumber(raw: string): string | null {
  let text = raw.replace(/[\s\u00a0\u202f\u2009']/g, "");
  if (!text) return null;
  const comma = text.lastIndexOf(",");
  const point = text.lastIndexOf(".");
  if (comma >= 0 && point >= 0) {
    const mark = Math.max(comma, point);
    text = text.slice(0, mark).replace(/[.,]/g, "") + "." + text.slice(mark + 1);
  } else if (comma >= 0) {
    if (text.indexOf(",") !== comma) return null;
    text = text.replace(",", ".");
  } else if (point >= 0 && text.indexOf(".") !== point) {
    return null;
  }
  return /^(\d+(\.\d*)?|\.\d+)$/.test(text) ? text : null;
}

/** A price: a number, optionally with roubles written next to it («1 200,50 ₽», «120 руб.»). Other money — null. */
export function ruPrice(raw: string): string | null {
  const text = raw.trim();
  if (CURRENCY_OTHER.test(text)) return null;
  return ruNumber(text.replace(CURRENCY_RUB, "").replace(/^₽/, ""));
}

/** Why a price cell does not read, said with what is in it. */
export function priceProblem(raw: string): string | null {
  const text = raw.trim();
  if (!text || ruPrice(text) !== null) return null;
  if (CURRENCY_OTHER.test(text)) return `«${text}» — нужна цена в рублях, например 120,50`;
  return `«${text}» — не число, например 120,50`;
}

/** The number shown the Russian way, digits kept as written: «1200.50» → «1 200,50». Not a number — as is. */
export function ruNumberText(raw: string, wire: string | null = ruNumber(raw)): string {
  if (wire === null) return raw;
  const [whole, fraction] = wire.split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, "\u202f");
  return fraction === undefined ? grouped : `${grouped},${fraction}`;
}

/** A date as the server takes it («2026-12-31») from «31.12.2026», «31.12.26», «31/12/2026», «2026-12-31»,
 *  «31.12.2026 0:00:00» (Excel) or an Excel day number; not a date — null. */
export function ruDate(raw: string): string | null {
  const text = raw.trim().replace(/\s+\d{1,2}:\d{2}(:\d{2})?$/, "");
  let year = 0; let month = 0; let day = 0;
  const russian = text.match(/^(\d{1,2})[./-](\d{1,2})[./-](\d{2}|\d{4})$/);
  const iso = text.match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/);
  if (russian) {
    day = Number(russian[1]); month = Number(russian[2]);
    year = Number(russian[3]) + (russian[3].length === 2 ? 2000 : 0);
  } else if (iso) {
    year = Number(iso[1]); month = Number(iso[2]); day = Number(iso[3]);
  } else if (/^\d{5}$/.test(text) && Number(text) > 36000 && Number(text) < 73000) {
    const date = new Date(Date.UTC(1899, 11, 30) + Number(text) * 86400000);
    year = date.getUTCFullYear(); month = date.getUTCMonth() + 1; day = date.getUTCDate();
  } else {
    return null;
  }
  const check = new Date(Date.UTC(year, month - 1, day));
  if (check.getUTCFullYear() !== year || check.getUTCMonth() !== month - 1 || check.getUTCDate() !== day) return null;
  return `${year}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}

/** «Да» / «Нет» from what a sheet holds («да», «ДА», «+», «1», «нет», «-»…); empty stays empty; anything else — null. */
export function yesNo(raw: string): "Да" | "Нет" | "" | null {
  const text = raw.trim().toLowerCase();
  if (!text) return "";
  if (["да", "+", "1", "yes", "есть", "нужен", "требуется"].includes(text)) return "Да";
  if (["нет", "-", "—", "0", "no", "не нужен"].includes(text)) return "Нет";
  return null;
}

/** A pasted value in the shape the cell keeps: «1,5» → «1.5», «05.11.2026» → ISO. */
function cellValue(key: GridKey, raw: string): string {
  const value = raw.trim();
  if (key === "planned_date") return dateToIso(value);
  if (key === "quantity" || key === "price" || key === "price_with_vat") return value.replace(/\s/g, "").replace(",", ".");
  return value;
}

/** A row nobody touched: nothing typed except the defaults. It is not sent and not validated. */
export function isBlankRow(draft: Draft): boolean {
  return !draft.name.trim() && !draft.design_article.trim() && !draft.link.trim() && !draft.price.trim()
    && !draft.price_with_vat.trim() && !draft.comment.trim();
}

export type PasteResult = GenericPasteResult<Draft>;

/** Paste of a block copied from Excel/Sheets into the grid.
 *  With a header row (Наименование, Количество …) columns are matched by name and the rows go after the filled
 *  ones (blank rows are reused). Without headers the block lands from the focused cell down and to the right in
 *  the order of the grid columns. */
export function applyPaste(
  positions: Draft[],
  rowIndex: number,
  colKey: GridKey,
  text: string,
  seed: Draft,
  columns: GridKey[] = GRID_COLUMNS.map((column) => column.key),
): PasteResult | { error: string } {
  return applyGridPaste<keyof Draft, Draft>(positions, rowIndex, colKey as keyof Draft, text, {
    fields: IMPORT_FIELDS,
    dateKeys: DATE_KEY_SET,
    columns,
    limit: GRID_LIMIT,
    seed,
    isBlank: isBlankRow,
    cellValue: (key, raw) => cellValue(key as GridKey, raw),
    finalize: applyCategoryRule,
    overwriteEmpty: ["name"],
    messages: MESSAGES,
  });
}

export type RowErrors = Partial<Record<keyof Draft, string>>;

/** Per-cell validation of one position, as the server will judge it. Only name, quantity, unit and purpose are
 *  mandatory; type, quality document, point and dates are prefilled and, if cleared, filled in by the server. */
export function validateRow(draft: Draft, categories: string[]): RowErrors {
  const errors: RowErrors = {};
  if (!draft.name.trim()) errors.name = "Укажите наименование";
  const quantity = Number(draft.quantity.replace(",", "."));
  if (!draft.quantity.trim() || !Number.isFinite(quantity) || quantity <= 0) errors.quantity = "Количество больше нуля";
  if (!draft.unit.trim()) errors.unit = "Укажите единицу";
  if (draft.category.trim() && categories.length && !categories.includes(draft.category)) {
    errors.category = `Категория «${draft.category}» не из списка`;
  }
  for (const key of ["price", "price_with_vat"] as const) {
    const value = draft[key].trim();
    if (value && !(Number.isFinite(Number(value)) && Number(value) >= 0)) errors[key] = "Число, например 120.50";
  }
  if (!draft.purpose.trim()) errors.purpose = "Укажите назначение";
  return errors;
}

/** «1 позиция», «3 позиции», «5 позиций» (nominative) */
export function positionsWord(count: number): string {
  const mod100 = count % 100;
  const mod10 = count % 10;
  if (mod100 >= 11 && mod100 <= 14) return `${count} позиций`;
  if (mod10 === 1) return `${count} позиция`;
  if (mod10 >= 2 && mod10 <= 4) return `${count} позиции`;
  return `${count} позиций`;
}

/** «Оформить 1 позицию», «Оформить 3 позиции», «Оформить 100 позиций» (accusative) */
export function submitLabel(count: number): string {
  const mod100 = count % 100;
  const mod10 = count % 10;
  if (mod100 < 11 || mod100 > 14) {
    if (mod10 === 1) return `Оформить ${count} позицию`;
  }
  return `Оформить ${positionsWord(count)}`;
}

export function payloadOf(draft: Draft): Record<string, string> {
  const entries = Object.entries(draft)
    .map(([key, value]) => [key, key === "quantity" || key === "price" || key === "price_with_vat" ? value.replace(",", ".") : value] as const)
    .filter(([, value]) => value.trim() !== "");
  return Object.fromEntries(entries);
}
