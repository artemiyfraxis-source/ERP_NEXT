import { grnError, type GrnInput } from "./grn";
/* «Поставка» = шапка + таблица позиций с местом; все готовые строки принимаются одной кнопкой. No React here. */
import { isWholeNumber, parseDecimal } from "./decimalInput";
import { knownUnit, toNumber, unitKey } from "./format";
import { appendParsedRows, applyGridPaste, dateToIso, hasHeaderRow, parseTsv, type PasteField } from "./gridPaste";
import { hasColorWord } from "./wireColors";
import type {
  WarehouseArticleHints, WarehouseLot, WarehouseRackLayout, WarehouseReceipt, WarehouseReceiptAccept, WarehouseReceiptFields, WarehouseReceiptScan,
  WarehouseReceiptLearningChoice, WarehouseReceiptOriginal, WarehouseReceiptRule,
} from "./api";

/** The server takes at most this many rows in one supply. */
export const RECEIPT_LIMIT = 100;
export const LABELS_MAX = 50;
/** The purpose of a lot when neither the row nor the header names one (shown as a grey placeholder). */
export const DEFAULT_PURPOSE = "Склад";

export type ReceiptHeader = {
  warehouse: string;
  supplier: string;
  supplier_inn: string;
  invoice_number: string;
  invoice_date: string;
  upd_number: string;
  upd_date: string;
  /** «К платёжно-расчётному документу № … от …» — the payment, not the invoice (owner 26.10.2026) */
  prd_number: string;
  prd_date: string;
  purpose: string;
};
export type HeaderKey = keyof ReceiptHeader;
const HEADER_KEYS: HeaderKey[] = ["supplier", "supplier_inn", "invoice_number", "invoice_date", "upd_number", "upd_date", "prd_number", "prd_date"];

export type LineKey =
  | "article" | "quantity" | "unit" | "item_type" | "manufacturer" | "series" | "name" | "purpose"
  | "expiry_date" | "datasheet" | "certificate" | "place";

export type AcceptedInfo = {
  /** set on a lot of ANOTHER delivery of the same УПД that was closed: «30.11» — the day it was closed */
  closedOn?: string;
  lotId: string;
  grn: string;
  place: string;
  /** how many labels went to print (0 = none or failed) */
  labels: number;
  /** the red reason the labels did not go out */
  labelError: string;
  /** when this window last sent them to print (local «14:32»): the row's «Печать» becomes «Ещё раз…» */
  printedAt?: string;
  /** the retry key of the print request whose answer has not come: a retry sends it again — never a second job */
  printKey?: string;
};

/** The cells a УПД scan fills from what the model made of the printed name: a known lot or the reference DB replaces
 *  them until the storekeeper edits them (owner 26.10.2026: catalog > model > nothing). */
export const MODEL_KEYS: LineKey[] = ["name", "item_type", "manufacturer"];

export type ReceiptLine = Record<LineKey, string> & GrnInput & {
  acceptance_id?: string;
  original?: WarehouseReceiptOriginal;
  learning?: WarehouseReceiptLearningChoice;
  rule?: WarehouseReceiptRule | null;
  ruleApplied?: boolean;
  /** what the rule makes of a doubtful quantity the storekeeper typed otherwise: offered beside, his number stays */
  ruleOffer?: { quantity: string; unit: string };
  beforeRule?: Pick<ReceiptLine, "article" | "manufacturer" | "unit" | "quantity" | "read_quantity">;
  /** the «Принять» check that set `error`: its cells are marked instead of the whole row (none — a header field) */
  problem?: LineProblem;
  /** cells filled by the article lookup and not touched since — shown muted */
  auto: LineKey[];
  /** cells filled from the УПД scan (our name, type, maker) that the article lookup may still replace — shown muted */
  model: LineKey[];
  /** the item row as the УПД prints it — kept on the lot («Наим. по УПД»), the title of «Наименование» */
  upd_name: string;
  /** «Артикул производителя» / «Артикул поставщика» of a scanned УПД line (its article, its «Код товара») — kept on the
   *  lot beside our article, which the storekeeper may change in the grid */
  maker_article: string;
  supplier_article: string;
  /** where the lookup took them from (the row's title) */
  source: string;
  /** the quantity the УПД was read with, when it is doubtful ("" — not read): the cell stays empty until it is typed or
   *  confirmed */
  read_quantity?: string;
  /** how a scanned УПД line came: «3 рул. × 100 м · скан УПД» (the row's title too) */
  scan: string;
  /** places the article already lies on */
  places: string[];
  /** «заказ №…», when the article is awaited in «Приёмка» */
  expected: string;
  accepted: AcceptedInfo | null;
  /** the server's refusal of the last «Принять»; editing the row clears it */
  error: string;
  /** how many labels (bags) — a whole number 1..LABELS_MAX, typed */
  labels: string;
  /** the storekeeper answered «Принять здесь» to «ожидается в Приёмке» (409) */
  confirm_expected?: boolean;
  /** the 409 «ожидается в Приёмке» came back: the row offers «Принять здесь» */
  expected_conflict?: boolean;
  /** «Принять» went out and its answer did not arrive (connection lost, 120 s): the lot may be on stock. The row is
   *  locked and the main button resends `sent` — the same id, the same data — never a new line. */
  unknown?: boolean;
  sent?: WarehouseReceiptAccept;
  /** the server holds this operation id with other data and its lot could not be read: locked, never resent */
  stuck?: boolean;
  /** a remark that does not hold the row back («не отправлено: нет связи», «правило не найдено», «уже принята ранее») */
  notice?: string;
  /** the answer of «Проверить правило» when it found no rule or failed — shown with the rule controls, never a refusal */
  ruleNote?: string;
  /** the question about the colour of a wire («в УПД цвет не указан — проверьте»): the row shows the document's name and waits */
  color_doubt?: string;
  /** what the row's document says of it, confirmed in one press: «Цвет по УПД: чёрный»; empty — no single colour in it */
  color_said?: string;
  /** the storekeeper typed the name or confirmed it: nothing by the article replaces it or asks about its colour */
  name_checked?: boolean;
  /** the storekeeper confirmed a second lot identical to an accepted row of this delivery («Принять ещё раз?») */
  confirm_duplicate?: boolean;
  /** the sheet a scanned row stands on, when that one is no УПД («лист 2 «счёт.pdf»») */
  foreign?: string;
  /** a row the УПД reading laid, as it laid it (gone with the first edit of a cell): `rereadRule` */
  asRead?: Record<string, string>;
};

/** The grid, left to right; the same order a headerless pasted block fills. «Паспорт» is the certificate. */
export const GRID_COLUMNS: Array<{ key: LineKey; label: string; required: boolean }> = [
  { key: "article", label: "Артикул", required: true },
  { key: "quantity", label: "Кол-во", required: true },
  { key: "unit", label: "Ед.", required: true },
  { key: "item_type", label: "Тип", required: true },
  { key: "manufacturer", label: "Производитель", required: false },
  { key: "series", label: "Партия поставщика", required: false },
  { key: "name", label: "Наименование", required: true },
  { key: "purpose", label: "Назначение", required: false },
  { key: "expiry_date", label: "Срок годности", required: false },
  { key: "datasheet", label: "Техническое описание", required: false },
  { key: "certificate", label: "Паспорт", required: false },
  { key: "place", label: "Место", required: true },
];
/** What the window shows, left to right (mockup 03): the rest is under «Ещё колонки». A headerless pasted block still
 *  fills PASTE_ORDER (Артикул, Кол-во, Ед., Тип, Производитель, Партия, Наименование, …). */
export const MAIN_KEYS: LineKey[] = ["article", "name", "quantity", "unit", "item_type", "place"];
export const MORE_KEYS: LineKey[] = ["manufacturer", "series", "purpose", "datasheet", "certificate"];
export const PASTE_ORDER: LineKey[] = GRID_COLUMNS.map((column) => column.key);

type PasteKey = LineKey | HeaderKey;
const DATE_KEYS: ReadonlySet<PasteKey> = new Set<PasteKey>(["invoice_date", "upd_date", "prd_date", "expiry_date"]);

/* Header names of the owner's old receipt sheets («арт ПОСТАВЩИКА», «приход») and of the grid itself. */
export const RECEIPT_FIELDS: Array<PasteField<PasteKey>> = [
  { key: "article", label: "Артикул", aliases: ["арт ПОСТАВЩИКА", "Арт. поставщика"] },
  { key: "quantity", label: "Кол-во", aliases: ["Количество", "приход"] },
  { key: "unit", label: "Ед.", aliases: ["Ед. изм", "Ед.изм", "Ед. изм.", "Единица"] },
  { key: "item_type", label: "Тип", aliases: [] },
  { key: "manufacturer", label: "Производитель", aliases: [] },
  { key: "series", label: "Партия поставщика", aliases: ["Серия"] },
  { key: "name", label: "Наименование", aliases: [] },
  { key: "purpose", label: "Назначение", aliases: [] },
  { key: "expiry_date", label: "Срок годности", aliases: [] },
  { key: "datasheet", label: "Техническое описание", aliases: ["Datasheet"] },
  { key: "certificate", label: "Паспорт", aliases: ["Сертификат"] },
  { key: "place", label: "Место", aliases: ["Место хранения", "Ячейка"] },
  { key: "supplier", label: "Поставщик", aliases: ["Контрагент"] },
  { key: "invoice_number", label: "№ счёта", aliases: ["№ счета", "Номер счета", "Номер счёта"] },
  { key: "invoice_date", label: "Дата счёта", aliases: ["Дата счета"] },
  { key: "upd_number", label: "№ УПД", aliases: ["Номер УПД"] },
  { key: "upd_date", label: "Дата УПД", aliases: [] },
  { key: "prd_number", label: "№ ПРД", aliases: ["Номер ПРД", "№ платёжки", "№ платежки"] },
  { key: "prd_date", label: "Дата ПРД", aliases: ["Дата платёжки", "Дата платежки"] },
];

const MESSAGES = {
  short: "Нужны строка заголовков и хотя бы одна строка данных.",
  noHeaders: "Ни один заголовок не распознан (Артикул, Кол-во, Наименование …).",
};

export function emptyHeader(): ReceiptHeader {
  return { warehouse: "ЦАР", supplier: "", supplier_inn: "", invoice_number: "", invoice_date: "", upd_number: "", upd_date: "", prd_number: "", prd_date: "", purpose: "" };
}

export function emptyLine(): ReceiptLine {
  const line = { auto: [], model: [], upd_name: "", maker_article: "", supplier_article: "", source: "", scan: "", places: [], expected: "", accepted: null, error: "", labels: "1" } as unknown as ReceiptLine;
  for (const key of PASTE_ORDER) line[key] = "";
  return line;
}

/** A row nobody filled: no article, name or quantity. It is neither accepted nor counted. */
export function isBlankLine(line: ReceiptLine): boolean {
  return !line.accepted && !line.article.trim() && !line.name.trim() && !line.quantity.trim();
}

/** Nothing typed in any cell, nothing accepted: the one row that waits at the bottom. */
export function isEmptyLine(line: ReceiptLine): boolean {
  return !line.accepted && PASTE_ORDER.every((key) => !line[key].trim());
}

/** The grid always ends with exactly one empty row (none only at the row limit). */
export function withTrailingBlank(lines: ReceiptLine[]): ReceiptLine[] {
  const kept = [...lines];
  while (kept.length > 1 && isEmptyLine(kept[kept.length - 1]) && isEmptyLine(kept[kept.length - 2])) kept.pop();
  const last = kept[kept.length - 1];
  if ((!last || !isEmptyLine(last)) && kept.length < RECEIPT_LIMIT) kept.push(emptyLine());
  return kept.length === lines.length && kept.every((line, index) => line === lines[index]) ? lines : kept;
}

const typeKey = (value: string) => value.trim().replace(/\s+/g, " ").toLocaleLowerCase("ru");
/** «—» in «№ УПД»: the delivery came without a УПД, no scan is asked for. */
const NO_UPD = new Set(["—", "–", "-"]);

/** The type as the list spells it, or null when it is not in the list (case and extra spaces do not matter). */
export function listedType(value: string, choices: string[]): string | null {
  const key = typeKey(value);
  return key ? choices.find((choice) => typeKey(choice) === key) ?? null : null;
}

export type ProblemCell = LineKey | "labels";
/** `check` — a question about what was read, not an error; `color` — about the colour of a wire */
export type LineProblem = { text: string; cells: ProblemCell[]; check?: boolean; color?: boolean };
export const CHECK_QUANTITY = "Проверьте количество по документу";

const MISSING_WORDS = { item_type: "тип", name: "наименование", unit: "единицу", place: "место" } as const;
const join = (words: string[]) => (words.length > 1 ? `${words.slice(0, -1).join(", ")} и ${words[words.length - 1]}` : words[0]);

/** What the server refuses on «Принять» (receipts_application.check_line) for the ROW itself, said while typing: an
 *  article, a quantity above zero (whole for «шт»), «Тип» from the list (when the list is loaded), «Наименование»,
 *  «Ед.» (no silent «шт», walk 09.12), «Место» and 1..50 labels. Null — the row is complete. */
export function lineProblem(line: ReceiptLine, choices: string[], layout: WarehouseRackLayout | null = null): LineProblem | null {
  if (line.read_quantity !== undefined && !line.quantity.trim()) return { text: CHECK_QUANTITY, cells: ["quantity"], check: true };
  if (!line.article.trim()) return { text: "Укажите артикул", cells: ["article"] };
  if (line.color_doubt) return { text: line.color_doubt, cells: ["name"], check: true, color: true };
  const missing = (["item_type", "name", "unit", "place"] as const).filter((key) => !line[key].trim());
  if (missing.length) return { text: `Укажите ${join(missing.map((key) => MISSING_WORDS[key]))}`, cells: [...missing] };
  if (!knownUnit(line.unit)) return { text: `Незнакомая единица «${line.unit.trim()}»: выберите из списка`, cells: ["unit"] };
  const place = placeProblem(line.place, layout);
  if (place) return { text: place, cells: ["place"] };
  const quantity = parseDecimal(line.quantity);
  if (quantity === null || quantity <= 0) return { text: "Кол-во — число больше нуля", cells: ["quantity"] };
  if (unitKey(line.unit) === "шт" && !isWholeNumber(line.quantity)) {
    return { text: `${line.quantity.trim()} шт — штуки только целые: проверьте кол-во или единицу`, cells: ["quantity", "unit"] };
  }
  // no list loaded (a failed request): the server still checks the type
  if (choices.length && !listedType(line.item_type, choices)) {
    return { text: `Тип «${line.item_type.trim()}» не из списка: выберите тип из списка`, cells: ["item_type"] };
  }
  const labels = Number(line.labels.trim());
  if (!Number.isInteger(labels) || labels < 1 || labels > LABELS_MAX) return { text: `Этикеток — от 1 до ${LABELS_MAX}`, cells: ["labels"] };
  return null;
}

const PLACE = /^([0-9]{1,2})([A-Z])([0-9]{1,4})([A-Z])?$/;
const PLACE_TWINS: Record<string, string> = { А: "A", В: "B", С: "C", Е: "E", Н: "H", К: "K", М: "M", О: "O", Р: "P", Т: "T", Х: "X" };
const SHELF_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ";

/** A place as the server stores it (`warehouse_location._parse`): «02b05» → «2B5», Cyrillic twins as Latin; null — not
 *  a rack code. */
export function placeCode(value: string): string | null {
  const normalized = [...value.replace(/\s+/g, "").toUpperCase()].map((letter) => PLACE_TWINS[letter] ?? letter).join("");
  const match = PLACE.exec(normalized);
  if (!match || Number(match[1]) < 1 || Number(match[3]) < 1) return null;
  return `${Number(match[1])}${match[2]}${Number(match[3])}${match[4] ?? ""}`;
}

/** The server's place check said while typing (`existing_storage_location` / `storage_location_fits`): a rack code, the
 *  rack in the layout, the shelf in that rack, № up to 999. No layout loaded — only the form is checked. */
export function placeProblem(value: string, layout: WarehouseRackLayout | null): string {
  const code = placeCode(value);
  if (!code) return "Место — вида 1F4, 17C120 или 12C7B";
  if (!layout) return "";
  const [, rack, shelf, number] = PLACE.exec(code)!;
  const shelves = layout.perRack?.[rack] ?? layout.shelves;
  const fits = Number(rack) <= layout.racks && SHELF_LETTERS.indexOf(shelf) < shelves && Number(number) <= 999;
  return fits ? "" : `Места ${code} нет в раскладке склада`;
}

/** The cells a server refusal is about, when its words say it (a place, a unit); none — the row as a whole. */
export function refusalCells(text: string): ProblemCell[] {
  if (/(^|\s|«)Мест[аоу]?(\s|$)|место хранения|укажи стеллаж/i.test(text)) return ["place"];
  if (/единиц/i.test(text)) return ["unit"];
  return [];
}

export type DeliveryProblem = { text: string; field: "upd_number" | "scan" };

/** A bought production material (PPM) needs the delivery's № УПД (or «—») and, with a number, its scan or ЭДО file —
 *  said once, under the header field, for every PPM row of the delivery. */
export function deliveryProblem(header: ReceiptHeader, scanFile: string): DeliveryProblem | null {
  const upd = header.upd_number.trim();
  if (!upd) return { text: "Укажите № УПД поставки или «—», если УПД нет", field: "upd_number" };
  if (!NO_UPD.has(upd) && !scanFile.trim()) return { text: "Приложите скан или файл УПД поставки", field: "scan" };
  return null;
}

/** OLD — старый остаток без документов (0266): у поставки с УПД или счётом это покупка (сервер: `check_line`). */
export function oldProblem(header: ReceiptHeader): string {
  const upd = header.upd_number.trim();
  const document = upd && !NO_UPD.has(upd) ? `УПД № ${upd}` : header.invoice_number.trim() ? `счёт № ${header.invoice_number.trim()}` : "";
  return document ? `У поставки есть ${document}: это покупка, а не старый остаток — выберите категорию покупки (PPM, PAM, GOS)` : "";
}

/** The row with the delivery's «Категория ГРН для всех строк» unless it has its own. */
export function withGrn(line: ReceiptLine, grn: GrnInput): ReceiptLine {
  if (line.grn_category) return line;
  return { ...line, grn_category: grn.grn_category, grn_context: grn.grn_context ?? {}, expiry_required: grn.expiry_required ?? false };
}

export type RowState =
  | { kind: "blank" }
  | { kind: "done" }
  /** `resend` — the answer of the last «Принять» did not arrive: the same request goes again */
  | { kind: "ready"; resend?: boolean }
  /** what is wrong; `header` — the row waits for the delivery's № УПД / scan; `server` — the last «Принять» refused it */
  | { kind: "problem"; problem: LineProblem; header?: boolean; server?: boolean };

/** One row as the window shows it: accepted, ready to go with the bulk «Принять», or what keeps it back. */
export function rowState(
  line: ReceiptLine, choices: string[], header: ReceiptHeader, scanFile: string, grn: GrnInput, layout: WarehouseRackLayout | null = null,
): RowState {
  if (line.accepted) return { kind: "done" };
  if (isBlankLine(line)) return { kind: "blank" };
  // the lot may already be on stock: only the same request may go, it is always ready
  if (line.stuck) return { kind: "problem", problem: { text: line.error, cells: [] }, server: true };
  if (line.unknown && line.sent) return { kind: "ready", resend: true };
  if (line.error) return { kind: "problem", problem: line.problem?.text === line.error ? line.problem : { text: line.error, cells: [] }, server: true };
  const own = lineProblem(line, choices, layout);
  if (own) return { kind: "problem", problem: own };
  const effective = withGrn(line, grn);
  const grnText = grnError(effective);
  if (grnText) return { kind: "problem", problem: { text: grnText, cells: [] } };
  if (effective.grn_category === "OLD") {
    const purchase = oldProblem(header);
    if (purchase) return { kind: "problem", problem: { text: purchase, cells: [] }, header: true };
  }
  if (effective.grn_category === "PPM") {
    const delivery = deliveryProblem(header, scanFile);
    if (delivery) return { kind: "problem", problem: { text: delivery.text, cells: [] }, header: true };
  }
  return { kind: "ready" };
}

/** Enter in «Место» of `row`: its place goes into every following row that is filled, not accepted and has no place yet
 *  (rows with their own place keep it). The same array when nothing changes. */
export function copyPlaceDown(lines: ReceiptLine[], row: number): ReceiptLine[] {
  const place = lines[row]?.place.trim() ?? "";
  if (!place) return lines;
  let changed = false;
  const next = lines.map((line, index) => {
    if (index <= row || line.accepted || isBlankLine(line) || line.place.trim()) return line;
    changed = true;
    return editCell(line, "place", place);
  });
  return changed ? next : lines;
}

/** Rows whose «Принять» outcome is unknown (the answer did not arrive) or whose lot could not be read after a 409: the
 *  lot may be on stock. They survive closing the window and F5 in sessionStorage, per delivery, until resolved. */
export function unresolvedRows(lines: ReceiptLine[]): ReceiptLine[] {
  return lines.filter((line) => !line.accepted && (line.unknown || line.stuck) && Boolean(line.acceptance_id));
}

const UNRESOLVED_KEY = "erp.receipt.unresolved.";

export function saveUnresolved(receiptId: string, lines: ReceiptLine[]): void {
  const rows = unresolvedRows(lines);
  try {
    if (rows.length) window.sessionStorage.setItem(UNRESOLVED_KEY + receiptId, JSON.stringify(rows));
    else window.sessionStorage.removeItem(UNRESOLVED_KEY + receiptId);
  } catch { /* private mode / full storage: the window still guards closing */ }
}

export function loadUnresolved(receiptId: string): ReceiptLine[] {
  try {
    const rows = JSON.parse(window.sessionStorage.getItem(UNRESOLVED_KEY + receiptId) ?? "[]") as ReceiptLine[];
    return Array.isArray(rows) ? rows.map((row) => ({ ...emptyLine(), ...row, accepted: null })) : [];
  } catch {
    return [];
  }
}

/** The deliveries that still hold such rows in this browser tab. */
export function unresolvedReceipts(): string[] {
  try {
    return Array.from({ length: window.sessionStorage.length }, (_, index) => window.sessionStorage.key(index) ?? "")
      .filter((key) => key.startsWith(UNRESOLVED_KEY)).map((key) => key.slice(UNRESOLVED_KEY.length));
  } catch {
    return [];
  }
}

const articleKey = (value: string) => value.trim().replace(/\s+/g, " ").toLocaleLowerCase("ru");

/** An accepted row of this delivery with the same article, quantity and unit as a typed one (F5 in the middle, then
 *  the whole УПД typed again): such a row is accepted again only as a conscious act. */
export function duplicateOf(line: ReceiptLine, lines: readonly ReceiptLine[]): ReceiptLine | undefined {
  if (line.accepted || !articleKey(line.article)) return undefined;
  const quantity = toNumber(line.quantity);
  if (quantity === null) return undefined;
  return lines.find((other) => other !== line && other.accepted && articleKey(other.article) === articleKey(line.article)
    && toNumber(other.quantity) === quantity && unitKey(other.unit) === unitKey(line.unit));
}

/** The labels to print for a row: a whole number 1..LABELS_MAX, else null. */
export function labelCount(line: Pick<ReceiptLine, "labels">): number | null {
  const count = Number(line.labels.trim());
  return Number.isInteger(count) && count >= 1 && count <= LABELS_MAX ? count : null;
}

/** The supplier rule of a scanned row in words: «правило: XHP-4, 1 уп = 100 шт». */
export function ruleWords(rule: WarehouseReceiptRule): string {
  const pack = rule.pack_size ? `, 1 ${rule.quantity_basis === "packs" ? "уп" : rule.stock_unit} = ${rule.pack_size} ${rule.stock_unit}` : "";
  return `правило: ${rule.article}${pack}`;
}

/** A cell is marked red by the row's problem. */
export function cellBad(state: RowState, key: ProblemCell): boolean {
  return state.kind === "problem" && state.problem.cells.includes(key);
}

/** The article cell holds a name, not a code: it repeats «Наименование», or has a lower-case Russian word
 *  («Разъём SMA», «Кабель RG-58»). Upper-case marks like «МГТФ 0,12» or «ПВ-3» stay codes. A warning only. */
export function articleLooksLikeName(line: ReceiptLine): boolean {
  const article = typeKey(line.article);
  if (!article) return false;
  return article === typeKey(line.name) || /[а-яё]{4,}/.test(line.article);
}

/** A row can be accepted: article and a quantity above zero. */
export function canAccept(line: ReceiptLine): boolean {
  const quantity = parseDecimal(line.quantity);
  return !line.accepted && Boolean(line.article.trim()) && quantity !== null && quantity > 0;
}

function cellValue(key: PasteKey, raw: string): string {
  const value = raw.trim();
  if (DATE_KEYS.has(key)) return dateToIso(value);
  if (key === "quantity") return value.replace(/\s/g, "").replace(",", ".");
  if (key === "unit") return knownUnit(value) ?? value;
  return value;
}

export type ReceiptPaste = {
  lines: ReceiptLine[];
  /** header fields found in the block's columns; they fill only EMPTY header fields */
  header: Partial<ReceiptHeader>;
  filled: number;
  dropped: number;
  mode: "headers" | "cells";
  unknown: string[];
};

/** Paste into the grid. A block with a header row is read by column names: lines go after the filled ones and the
 *  first non-empty Поставщик / № счёта / Дата счёта / № УПД / Дата УПД of the block go to `header`.
 *  A plain block lands from the focused cell down and to the right. Accepted rows are never touched. */
export function applyReceiptPaste(
  lines: ReceiptLine[], rowIndex: number, colKey: LineKey, text: string,
): ReceiptPaste | { error: string } {
  const lineSetup = { limit: RECEIPT_LIMIT, seed: emptyLine(), isBlank: isBlankLine };
  if (hasHeaderRow(text, RECEIPT_FIELDS)) {
    const parsed = parseTsv(text, RECEIPT_FIELDS, DATE_KEYS, MESSAGES);
    if ("error" in parsed) return parsed;
    const header: Partial<ReceiptHeader> = {};
    for (const key of HEADER_KEYS) {
      const found = parsed.rows.map((row) => row[key] ?? "").find((value) => value !== "");
      if (found) header[key] = found;
    }
    // line columns only; a row that carries only header columns is not a line
    const rows = parsed.rows
      .map((row) => Object.fromEntries(PASTE_ORDER.map((key) => [key, key === "quantity" || key === "unit" ? cellValue(key, row[key] ?? "") : (row[key] ?? "")])) as Partial<Record<LineKey, string>>)
      .filter((row) => PASTE_ORDER.some((key) => row[key]));
    const result = appendParsedRows<LineKey, ReceiptLine>(lines, rows, lineSetup);
    const split = result.positions.map((line, index) => (line === lines[index] ? line : splitArticleCell(line)));
    return { lines: split, header, filled: result.filled, dropped: result.dropped, mode: "headers", unknown: parsed.unknown };
  }
  const result = applyGridPaste<LineKey, ReceiptLine>(lines, rowIndex, colKey, text, {
    ...lineSetup,
    fields: RECEIPT_FIELDS as Array<PasteField<LineKey>>,
    dateKeys: DATE_KEYS as ReadonlySet<LineKey>,
    columns: PASTE_ORDER,
    cellValue: (key, raw) => cellValue(key, raw),
    messages: MESSAGES,
  });
  if ("error" in result) return result;
  // a pasted cell is typed text, not a lookup result; an accepted row stays as it was
  const positions = result.positions.map((line, index) => {
    const was = lines[index];
    if (!was) return line;
    if (was.accepted) return was;
    const changed = PASTE_ORDER.filter((key) => line[key] !== was[key]);
    if (!changed.length) return was;
    const next = {
      ...was, ...Object.fromEntries(changed.map((key) => [key, line[key]])), auto: was.auto.filter((key) => !changed.includes(key)),
      model: was.model.filter((key) => !changed.includes(key)), error: "", asRead: undefined,
      ...(changed.includes("name") ? { color_doubt: undefined, name_checked: Boolean(line.name.trim()) } : {}),
    };
    return changed.includes("article") ? splitArticleCell(next) : next;
  }).map((line, index) => (lines[index] ? line : splitArticleCell(line)));
  return { lines: positions, header: {}, filled: result.filled, dropped: result.dropped, mode: "cells", unknown: [] };
}

/** Header fields found elsewhere (a paste, a scan) go only into empty ones. */
export function mergeHeader(current: ReceiptHeader, found: Partial<ReceiptHeader>): ReceiptHeader {
  const next = { ...current };
  for (const key of HEADER_KEYS) {
    const value = found[key];
    if (value && !String(current[key]).trim()) next[key] = value;
  }
  return next;
}

/** The УПД scan: its recognised header fills the empty fields, its lines follow the filled rows. */
/** Server text as a cell value: null, a number or a missing key become a string («trim» of null broke the window). */
export function text(value: unknown): string {
  return String(value ?? "").trim();
}

/** A stable operation id of one row's acceptance (a repeat after a lost answer is the same operation). */
export function acceptanceId(): string {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  // Warehouse Chrome 70 has getRandomValues, but no randomUUID (also absent on HTTP origins).
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = Array.from(bytes, (value) => value.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

const SCAN_CELLS: LineKey[] = ["unit", "item_type", "manufacturer", "series", "purpose", "datasheet", "certificate"];

export function applyScan(header: ReceiptHeader, lines: ReceiptLine[], scan: WarehouseReceiptScan): { header: ReceiptHeader; lines: ReceiptLine[]; added: number } {
  const found = scan.recognised ?? ({} as Partial<WarehouseReceiptScan["recognised"]>);
  const nextHeader = mergeHeader(header, {
    supplier: text(found.supplier),
    supplier_inn: !header.supplier.trim() || header.supplier.trim() === text(found.supplier) ? text(found.inn) : "",
    invoice_number: text(found.invoice_number),
    invoice_date: dateToIso(text(found.invoice_date)),
    upd_number: text(found.upd_number),
    upd_date: dateToIso(text(found.upd_date)),
    prd_number: text(found.prd_number),
    prd_date: dateToIso(text(found.prd_date)),
  });
  const rows = (scan.lines ?? []).map((line) => ({
    article: text(line.article), name: text(line.name), unit: text(line.unit), quantity: cellValue("quantity", text(line.quantity)),
    item_type: text(line.item_type), manufacturer: text(line.manufacturer),
  }));
  // a recognised row goes only into a row nobody typed an item cell of (a place typed first may take it); a typed row wins
  const untouched = (line: ReceiptLine) => isBlankLine(line) && SCAN_CELLS.every((key) => !line[key].trim());
  const result = appendParsedRows<LineKey, ReceiptLine>(lines, rows, { limit: RECEIPT_LIMIT, seed: emptyLine(), isBlank: untouched });
  const first = result.positions.length - result.filled;
  const split = result.positions.map((line, index) => {
    if (line === lines[index]) return line;
    const scanned = (scan.lines ?? [])[index - first];
    if (!scanned) return splitArticleCell(line);
    const hint = scanHint(scanned);
    // The printed УПД line is kept apart; our name / type / maker from the scan stay replaceable by the catalog.
    const marked = splitArticleCell({
      ...line, scan: hint || line.scan, upd_name: text(scanned.upd_name) || text(scanned.name),
      // a maker printed after «@» is the document's: a known lot or the reference DB never replaces it
      model: MODEL_KEYS.filter((key) => line[key].trim() && !(key === "manufacturer" && scanned.maker_printed)),
    });
    // The article read off the УПД is the maker's (split from an «@maker» like the cell), the «Код товара» the seller's.
    let result: ReceiptLine = { ...marked, maker_article: text(scanned.article) ? marked.article : "", supplier_article: text(scanned.supplier_code),
      ...((scanned as { sheet?: string }).sheet ? { foreign: (scanned as { sheet?: string }).sheet } : {}) };
    if (scanned.file_id && scanned.source_line_key && scanned.original) {
      result = {
        ...result, original: scanned.original, acceptance_id: acceptanceId(),
        learning: { file_id: scanned.file_id, source_line_key: scanned.source_line_key, action: "none",
          confirm_supplier_name: false, pack_size: "", quantity_basis: "base", convert_quantity: false },
      };
      if (scanned.learning?.supplier_key === `inn:${nextHeader.supplier_inn}`) result = applyLearning(result, scanned.learning);
    }
    // a doubtful quantity (also one a supplier rule made of it) waits beside the empty cell
    return text(scanned.check) ? inDoubt(result) : result;
  });
  return { header: nextHeader, lines: split, added: result.filled };
}

/** What a person can change in a row. */
function held(line: ReceiptLine): Record<string, string> {
  const rule = line.learning;
  return {
    ...Object.fromEntries(PASTE_ORDER.map((key) => [key, line[key]])), labels: line.labels, grn: line.grn_category ?? "",
    rule: rule ? [rule.action, rule.pack_size, rule.quantity_basis, rule.convert_quantity, rule.confirm_supplier_name].join("|") : "",
  };
}

/** The rows `applyScan` just laid remember how they were laid; `laid` — how many they are. */
export function markAsRead(before: ReceiptLine[], after: ReceiptLine[]): { lines: ReceiptLine[]; laid: number } {
  let laid = 0;
  const lines = after.map((line, index) => {
    if (line === before[index] || line.accepted || isEmptyLine(line)) return line;
    laid += 1;
    return { ...line, asRead: held(line) };
  });
  return { lines, laid };
}

/** Nobody touched the row since the reading laid it: a cell the catalog filled by itself does not count; a place is
 *  always a person's, so is a press of «Принять». */
function stillAsRead(line: ReceiptLine): boolean {
  const read = line.asRead;
  if (!read || line.accepted || line.unknown || line.stuck || line.error || line.confirm_expected || line.confirm_duplicate || line.place.trim()) return false;
  return Object.entries(held(line)).every(([key, value]) => (line.auto as string[]).includes(key) || read[key] === value);
}

/** What another reading of the document may do to the table: «lay» — it is empty and nothing was ever laid in it: the
 *  rows go in as a first reading's; «ask» — it holds exactly the rows the reading laid, all as they were read: replaced
 *  whole after a yes; «keep» — anything else (typed, placed, accepted, added, removed, `taken` — something of the delivery
 *  is or may be on stock): the reading changes nothing. Rows are never compared with rows. */
export function rereadRule(lines: ReceiptLine[], laid: number, taken: boolean): "lay" | "ask" | "keep" {
  if (taken) return "keep";
  const rows = lines.filter((line) => !isEmptyLine(line));
  if (!rows.length) return laid ? "keep" : "lay";
  return rows.length === laid && rows.every(stillAsRead) ? "ask" : "keep";
}

/** The row with its quantity in doubt: the cell is empty, the number read waits beside. */
function inDoubt(line: ReceiptLine): ReceiptLine {
  return { ...line, read_quantity: line.quantity, quantity: "",
    ...(line.beforeRule ? { beforeRule: { ...line.beforeRule, read_quantity: line.beforeRule.quantity, quantity: "" } } : {}) };
}

/** The number that was read is good after all: it goes into the cell as an ordinary row's. */
function outOfDoubt(line: ReceiptLine): ReceiptLine {
  return { ...line, quantity: line.read_quantity ?? "", read_quantity: undefined,
    ...(line.beforeRule ? { beforeRule: { ...line.beforeRule, quantity: line.beforeRule.read_quantity ?? "", read_quantity: undefined } } : {}) };
}

/** «+ Страница»: the whole document is read again, and a row of an earlier sheet may turn out doubtful (its price is judged
 *  by the rows of all the sheets) or no longer so. A row still holding the number that was read asks for it now; one that
 *  still waits takes its number back when this reading (not the registry, which knows no marks) finds nothing wrong; a
 *  number the storekeeper typed is his. `earlier` — the merged answer's rows of the sheets already in the table. */
export function refreshDoubts(lines: ReceiptLine[], earlier: WarehouseReceiptScan["lines"]): ReceiptLine[] {
  const name = (value: string) => value.trim().replace(/\s+/g, " ").toLocaleLowerCase("ru");
  const waiting = earlier.map((row) => ({ name: name(text(row.upd_name) || text(row.name)), check: Boolean(text(row.check)), read: Boolean(text(row.source)) }));
  const refreshed = lines.map((line) => {
    const at = line.upd_name ? waiting.findIndex((row) => row.name === name(line.upd_name)) : -1;
    if (at < 0) return line;
    const [row] = waiting.splice(at, 1); // two rows of one name are two rows
    if (line.accepted || line.unknown || line.stuck) return line;
    if (!row.check && row.read && line.read_quantity && awaitsWord(line)) return outOfDoubt(line);
    const asRead = line.ruleApplied ? !learningPairEdited(line) : line.quantity === cellValue("quantity", text(line.original?.quantity));
    return row.check && line.read_quantity === undefined && line.quantity.trim() && asRead ? inDoubt(line) : line;
  });
  // the document changed the row, not a person: it is still as it was read
  return refreshed.map((line, index) => (line !== lines[index] && stillAsRead(lines[index]) ? { ...line, asRead: held(line) } : line));
}

/** A server suggestion always uses invoice evidence, never the quantity already shown in the grid. */
export function applyLearning(line: ReceiptLine, rule: WarehouseReceiptRule | null): ReceiptLine {
  if (!line.learning || line.accepted) return line;
  const keepPair = learningPairEdited(line);
  line = restoreLearning(line);
  const next: ReceiptLine = { ...line, rule, ruleApplied: false, ruleOffer: undefined, learning: {
    ...line.learning!, action: "none", rule_id: rule?.rule_id, rule_version: rule?.rule_version,
    pack_size: rule?.pack_size ?? "", quantity_basis: rule?.quantity_basis ?? "base",
    convert_quantity: rule?.convert_quantity ?? Boolean(rule?.pack_size),
  } };
  if (!rule?.active || rule.warning) return next;
  // a doubtful quantity the storekeeper has not typed stays empty; what the rule makes of it waits beside
  const doubt = awaitsWord(line);
  const answered = line.read_quantity !== undefined && !doubt;
  // the rule counts from the number read: one the storekeeper typed otherwise is not replaced by it, only offered
  const own = answered && parseDecimal(line.quantity) !== parseDecimal(line.read_quantity);
  if (own && !keepPair) {
    const offer = rule.quantity && (parseDecimal(rule.quantity) !== parseDecimal(line.quantity) || line.unit !== rule.stock_unit) ? { quantity: rule.quantity, unit: rule.stock_unit } : undefined;
    return { ...ruled(next, line, rule), ruleOffer: offer };
  }
  return { ...ruled(next, line, rule), ...(doubt || (answered && !keepPair) ? { read_quantity: rule.quantity ?? line.read_quantity } : {}),
    unit: keepPair ? line.unit : rule.stock_unit, quantity: keepPair || doubt ? line.quantity : (rule.quantity ?? line.quantity),
  };
}

/** The rule on the row; the quantity and its unit are left as they are. */
function ruled(next: ReceiptLine, line: ReceiptLine, rule: WarehouseReceiptRule): ReceiptLine {
  return { ...next, beforeRule: { article: line.article, manufacturer: line.manufacturer, unit: line.unit, quantity: line.quantity, read_quantity: line.read_quantity },
    article: rule.article, manufacturer: rule.manufacturer, ruleApplied: true,
    model: line.model.filter((key) => key !== "manufacturer"),
    auto: line.auto.filter((key) => !["article", "manufacturer", "unit", "quantity"].includes(key)),
  };
}

/** A doubtful quantity the storekeeper has not typed yet: the empty cell is no edit of his. */
const awaitsWord = (line: ReceiptLine) => line.read_quantity !== undefined && !line.quantity.trim();

/** Once either half is edited, the quantity and its unit belong to the storekeeper together. */
function learningPairEdited(line: ReceiptLine): boolean {
  return Boolean(line.ruleApplied && line.rule && line.beforeRule
    && (line.unit !== line.rule.stock_unit || (!awaitsWord(line) && line.quantity !== (line.rule.quantity ?? line.beforeRule.quantity))));
}

/** «Верно» on what the rule makes of the number read: it replaces the storekeeper's own, with the rule's unit. */
export function takeOffer(line: ReceiptLine): ReceiptLine {
  return line.ruleOffer ? { ...line, ...line.ruleOffer, read_quantity: line.ruleOffer.quantity, ruleOffer: undefined, error: "" } : line;
}

/** Clear only values the prior suggestion supplied; preserve later storekeeper edits. */
function restoreLearning(line: ReceiptLine): ReceiptLine {
  if (!line.ruleApplied || !line.rule || !line.beforeRule) return line;
  const values: Partial<ReceiptLine> = {};
  for (const key of ["article", "manufacturer"] as const) {
    if (line[key] === line.rule[key]) values[key] = line.beforeRule[key];
  }
  if (!learningPairEdited(line)) {
    values.unit = line.beforeRule.unit;
    values.quantity = line.beforeRule.quantity;
    if (line.read_quantity !== undefined) values.read_quantity = line.beforeRule.read_quantity;
  }
  return { ...line, ...values, ruleApplied: false, ruleOffer: undefined, beforeRule: undefined };
}

export function deactivateLearning(line: ReceiptLine): ReceiptLine {
  if (!line.learning || !line.rule || !line.original) return line;
  return { ...restoreLearning(line), ruleApplied: false,
    learning: { ...line.learning, action: "deactivate" } };
}

/** «3 рул. × 100 м · скан УПД, артикул из партии склада · код поставщика 00-42»: how a scanned line came. */
export function scanHint(line: WarehouseReceiptScan["lines"][number]): string {
  const packs = text(line.packs);
  const pack = text(line.pack);
  const kind = text(line.pack_kind) || "уп.";
  const packed = pack ? (packs ? `${packs} ${kind} × ${pack}` : `${kind} ${pack}`) : "";
  const code = text(line.supplier_code);
  return [packed, text(line.source), code ? `код поставщика ${code}` : ""].filter(Boolean).join(" · ");
}

/** The row's title: how the scan gave it, then what the article lookup filled. */
export function lineTitle(line: ReceiptLine): string | undefined {
  const parts = [line.scan ?? "", line.auto.length && line.source ? `Подставлено: ${line.source}` : ""].filter(Boolean);
  return parts.length ? parts.join(" · ") : undefined;
}

/** Header as the server takes it (empty dates are null). */
export function headerFields(header: ReceiptHeader, scanFile: string): WarehouseReceiptFields {
  return {
    warehouse: header.warehouse,
    supplier: header.supplier.trim(),
    supplier_inn: header.supplier_inn.trim(),
    invoice_number: header.invoice_number.trim(),
    invoice_date: header.invoice_date || null,
    upd_number: header.upd_number.trim(),
    upd_date: header.upd_date || null,
    prd_number: header.prd_number.trim(),
    prd_date: header.prd_date || null,
    purpose: header.purpose.trim() || DEFAULT_PURPOSE,
    ...(scanFile ? { scan_file: scanFile } : {}),
  };
}

/** Did the header change since the saved supply (then it goes up with PUT before the next acceptance)? */
export function headerChanged(saved: WarehouseReceipt, header: ReceiptHeader, scanFile: string): boolean {
  const next = headerFields(header, scanFile);
  return (Object.keys(next) as Array<keyof WarehouseReceiptFields>).some((key) => {
    const was = key === "scan_file" ? saved.scan_file : saved[key];
    return (was ?? "") !== (next[key] ?? "");
  });
}

export function buildAccept(line: ReceiptLine, header: ReceiptHeader, place: string, labels: number, confirmExpected: boolean): WarehouseReceiptAccept {
  return {
    acceptance_id: line.acceptance_id,
    grn_category: line.grn_category, grn_context: line.grn_context ?? {}, expiry_required: line.expiry_required ?? false,
    ...(line.learning ? { learning: line.learning } : {}),
    // the cell of a doubtful quantity starts empty: what stands in it now was typed or confirmed
    ...(line.read_quantity !== undefined ? { read_quantity: line.read_quantity } : {}), // for the journal
    article: line.article.trim(),
    quantity: String(parseDecimal(line.quantity) ?? line.quantity.trim().replace(",", ".")),
    // one spelling of a known unit; no «шт» for an empty one (#1297): the server refuses the row by name
    unit: knownUnit(line.unit) ?? line.unit.trim(),
    item_type: line.item_type.trim(),
    manufacturer: line.manufacturer.trim(),
    series: line.series.trim(),
    name: line.name.trim(),
    purpose: line.purpose.trim() || header.purpose.trim() || DEFAULT_PURPOSE,
    expiry_date: line.expiry_date || null,
    datasheet: line.datasheet.trim(),
    certificate: line.certificate.trim(),
    storage_location: place.trim(),
    labels,
    confirm_expected: confirmExpected,
    confirm_color: nameIsHis(line),
    upd_name: line.upd_name.trim(),
    maker_article: line.maker_article.trim(),
    supplier_article: line.supplier_article.trim(),
  };
}

/** Fills EMPTY cells — and the cells the УПД scan filled from the model (`model`), the catalog knows better; what it
 *  fills is `auto` (muted until edited). Returns the same line when nothing changed. */
export function fillEmpty(line: ReceiptLine, values: Partial<Record<LineKey, string | null | undefined>>, source: string): ReceiptLine {
  let next = line;
  for (const key of PASTE_ORDER) {
    const value = key === "unit" && values[key] ? knownUnit(values[key]) ?? values[key] : values[key];
    const replaceable = line.model.includes(key);
    if (!value || (line[key].trim() && !replaceable) || line.accepted) continue;
    if (replaceable && line[key] === value) continue;
    next = {
      ...next, [key]: value, auto: [...next.auto.filter((item) => item !== key), key], source,
      model: next.model.filter((item) => item !== key),
    };
  }
  return next;
}

/** The wire's name by its colour (`hints.wire`): taken from the base or a lot of that colour, else the row shows the
 *  document's own name as typed there. A name the storekeeper typed or confirmed stays his. */
function applyWire(line: ReceiptLine, wire: WarehouseArticleHints["wire"]): ReceiptLine {
  if (line.accepted || nameIsHis(line)) return line;
  if (!wire || wire.source !== "document") return line.color_doubt ? { ...line, color_doubt: undefined } : line;
  const name = wire.name || line.upd_name;
  return {
    ...line, name, color_doubt: wire.doubt || undefined, color_said: wire.said || undefined, auto: line.auto.filter((key) => key !== "name"), model: line.model.filter((key) => key !== "name"),
    // laid by the program, not by a person: the row is still as it was read
    ...(line.asRead ? { asRead: { ...line.asRead, name } } : {}),
  };
}

/** Typed or confirmed by the storekeeper — not the reading's, not the lookup's, not the document's name put by itself. */
export function nameIsHis(line: ReceiptLine): boolean {
  return Boolean(line.name_checked) || (Boolean(line.name.trim()) && !line.color_doubt && !line.auto.includes("name")
    && !line.model.includes("name") && oneSpaced(line.name) !== oneSpaced(line.upd_name));
}
const oneSpaced = (value: string) => value.trim().replace(/\s+/g, " ");

/** The server refused the row because of the colour of a wire: it waits for the same look as one marked by the lookup. */
const COLOR_ASK = /\. (Подтвердите цвет в строке или впишите другой|Обновите страницу \(вышла новая версия\)).*$/;
export const colorRefusal = (text: string): boolean => COLOR_ASK.test(text);

/** Such a refusal on the row: the document's own name comes back, the row asks for a look. */
export const doubtColor = (line: ReceiptLine, why: string): ReceiptLine =>
  applyWire({ ...line, error: "", problem: undefined }, {
    name: "", source: "document", doubt: why.replace(COLOR_ASK, ""), said: why.startsWith("Цвет по ") ? why.split(", в наименовании")[0] : "" });

/** «Верно»: the storekeeper looked at the name, it stays as it is. */
export function confirmColor(line: ReceiptLine): ReceiptLine {
  return { ...line, color_doubt: undefined, name_checked: true, error: "", problem: undefined, asRead: undefined,
    auto: line.auto.filter((key) => key !== "name"), model: line.model.filter((key) => key !== "name") };
}

/** A lot of the article already on the screen fills the row at once — but a name with a colour word: it may be the name of
 *  ONE colour of the article, so the row waits for the server, which knows what the document says and whether it is a wire. */
export function fillFromLot(line: ReceiptLine, lot: Pick<WarehouseLot, "name" | "series" | "item_type" | "unit" | "manufacturer">): ReceiptLine {
  return fillEmpty(line, { name: hasColorWord(lot.name) ? "" : lot.name, series: lot.series, item_type: lot.item_type, unit: lot.unit, manufacturer: lot.manufacturer },
    "по уже внесённой партии");
}

/** The lookup answer for the row: fills empty cells, remembers places and the awaited order. */
export function applyHints(line: ReceiptLine, hints: WarehouseArticleHints): ReceiptLine {
  const info = hints.info;
  let next = applyWire(line, hints.wire);
  // the document's name an earlier answer put there gives way to the one this answer found
  if (info?.name && next.name.trim() && !nameIsHis(next) && !next.auto.includes("name") && !next.model.includes("name")) {
    next = { ...next, model: [...next.model, "name"] };
  }
  // A lot on the screen filled the name at once, without the colour the server then found: the server's name stands. A name
  // typed by a person is never `auto`.
  if (info?.name && info.name !== next.name && next.auto.includes("name")
    && ((hints.wire && hints.wire.source !== "document") || (hasColorWord(info.name) && !hasColorWord(next.name)))) {
    next = { ...next, auto: next.auto.filter((key) => key !== "name"), model: [...next.model, "name"] };
  }
  next = info
    ? fillEmpty(next, {
      name: info.name, series: info.series, item_type: info.item_type, unit: info.unit, manufacturer: info.manufacturer,
      datasheet: info.datasheet, certificate: info.certificate, expiry_date: info.expiry_date,
    }, info.source)
    : next;
  next = { ...next, places: hints.places ?? [], expected: hints.expected ? `заказ № ${hints.expected.order_number}` : "" };
  return next;
}

/* «XHP-4@JST» → article «XHP-4», manufacturer «JST» (owner 23.10.2026). Mirror of backend `app/shared/article_maker.py`
 * (the test runs both on the same real articles): only a trailing «@token» of 2..20 letters, digits, spaces, «&», «-»
 * is a maker; «##6000» / «упаковка 6000 шт» are the pack, text after «@MAKER,» a note. */
const PACK_WORDS = /[\s,;]*упаковк[аеиу]\s*(?:по\s*)?(\d[\d\s]*?)\s*шт\.?\s*$/iu;
const PACK_HASH = /\s*##\s*(\d+)\s*$/u;
const MAKER = /^[0-9A-Za-zА-Яа-яЁё][0-9A-Za-zА-Яа-яЁё &-]{0,18}[0-9A-Za-zА-Яа-яЁё]$/u;
const LETTER = /[A-Za-zА-Яа-яЁё]/u;
const LATIN = /[A-Za-z]/;
const TWINS: Record<string, string> = Object.fromEntries(
  [..."АВЕКМНОРСТХУаеорсху"].map((letter, index) => [letter, "ABEKMHOPCTXYaeopcxy"[index]]),
);
const MAKER_ALIASES: Record<string, string> = { CONFLY: "CONNFLY", CONDAR: "SCONDAR", CHINA: "Китай", "КИТАЙ": "Китай" };

export type ArticleSplit = { article: string; maker: string; packQty: number | null; note: string };

const PY_SPACE = /[\s\u001c-\u001f\u0085]/gu; // Python's str.split() whitespace
const trimChars = (text: string, chars: string) => {
  let start = 0;
  let end = text.length;
  while (start < end && chars.includes(text[start])) start += 1;
  while (end > start && chars.includes(text[end - 1])) end -= 1;
  return text.slice(start, end);
};

export function normalizeMaker(value: string): string {
  let text = trimChars(value.replace(PY_SPACE, " ").split(" ").filter(Boolean).join(" "), " .,;:");
  if (!text) return "";
  if (LATIN.test(text)) text = [...text].map((letter) => TWINS[letter] ?? letter).join("");
  text = text.toUpperCase();
  return MAKER_ALIASES[text] ?? text;
}

function packOf(digits: string): number | null {
  const number = digits.replace(/\s/gu, "");
  return /^\d+$/.test(number) && Number(number) > 0 ? Number(number) : null;
}

export function splitArticleMaker(text: string | null | undefined): ArticleSplit {
  let value = String(text ?? "").trim();
  let packQty: number | null = null;
  let note = "";
  let maker = "";
  const words = PACK_WORDS.exec(value);
  if (words && words.index > 0) {
    packQty = packOf(words[1]);
    value = value.slice(0, words.index).trimEnd();
  }
  const at = value.lastIndexOf("@");
  if (at > 0) {
    const head = value.slice(0, at);
    const tail = value.slice(at + 1);
    const comma = tail.indexOf(",");
    const name = (comma < 0 ? tail : tail.slice(0, comma)).trim().replace(/[.;:]+$/u, "");
    const rest = comma < 0 ? "" : tail.slice(comma + 1);
    if (!head.includes("@") && head.trim() && MAKER.test(name) && LETTER.test(name)) {
      maker = normalizeMaker(name);
      note = rest.split(PY_SPACE).filter(Boolean).join(" ");
      value = head.trimEnd();
    }
  }
  const hashed = PACK_HASH.exec(value);
  if (hashed && hashed.index > 0) {
    packQty = packQty ?? packOf(hashed[1]);
    value = value.slice(0, hashed.index).trimEnd();
  }
  return { article: value, maker, packQty, note };
}

const SIZE_ONLY = /^[\d,./*xх×X²]+$/u;
const UNIT_SUFFIX = /(\d)(?:мм|см|м|шт|кг|г|mm|cm|m)/gu;
const COLOUR = /^(?:бел|ч[её]рн|красн|син|зел[её]н|ж[её]лт|прозрачн|сер|оранжев|коричнев|фиолетов|голуб|розов)(?:ый|ий|ой|ая|яя|ое|ее|ые|ие)?$/iu;
const MAKER_NUMBER = /^(?:\d{5,}(?:-\d{1,4})?|\d-\d{5,}-\d)$/u; // «89709», «174047-2»: a code with no letter

const isSize = (token: string) => SIZE_ONLY.test(token.replace(UNIT_SUFFIX, "$1"));

function isCode(token: string): boolean {
  if (/^\d+$/.test(token)) return token.length >= 6;
  if (token.length < 2 || isSize(token)) return false;
  if (/\d/.test(token) && LETTER.test(token)) return true;
  const dash = token.indexOf("-");
  const capital = /[A-ZА-ЯЁ]/u;
  return dash >= 0 && capital.test(token.slice(0, dash)) && capital.test(token.slice(dash + 1));
}

/** What the server asks of a split besides `splitArticleMaker` (backend `article_maker.split_article_cell`; both run the cases of
 *  `article-maker-cell.json`): the word before «@» is a code, and after «@» stands a maker and nothing else. */
function makerOnly(cell: string, article: string): boolean {
  const code = article.split(PY_SPACE).filter(Boolean).pop() ?? ""; // the word at «@»
  if (!isCode(code) && !MAKER_NUMBER.test(code)) return false;
  const words = cell.slice(cell.lastIndexOf("@") + 1).split(PY_SPACE).map((word) => trimChars(word, ".;:")).filter(Boolean);
  const numbered = words.length > 1 && words.some((word) => /\d/.test(word));
  return !numbered && !words.some((word) => isSize(word) || COLOUR.test(word));
}

/** «XHP-4@JST» in Артикул → «XHP-4», and «JST» into an EMPTY Производитель. A text with a pack size or a note after the
 *  maker is left as typed: the grid has no «Описание», the server splits it on «Принять» and keeps them there. So is one
 *  the server would keep whole (`makerOnly`) — a row it sent is never split further here. */
export function splitArticleCell(line: ReceiptLine): ReceiptLine {
  if (line.accepted) return line;
  const split = splitArticleMaker(line.article);
  if (!split.maker || split.packQty || split.note || !makerOnly(line.article, split.article)) return line;
  const manufacturer = line.manufacturer.trim() ? line.manufacturer : split.maker;
  return {
    ...line, article: split.article, manufacturer,
    auto: line.auto.filter((key) => key !== "article" && (key !== "manufacturer" || manufacturer === line.manufacturer)),
  };
}

/** An editing of a cell: it is the user's own text now. */
export function editCell(line: ReceiptLine, key: LineKey, value: string): ReceiptLine {
  return { ...line, ...(line.ruleOffer && (key === "quantity" || key === "unit") ? { ruleOffer: undefined } : {}), [key]: value, auto: line.auto.filter((item) => item !== key), model: line.model.filter((item) => item !== key), error: "", asRead: undefined,
    ...(key === "name" ? { color_doubt: undefined, name_checked: Boolean(value.trim()) } : {}) };
}

/** A lot already accepted with this supply, shown as a read-only row («Продолжить поставку»). */
export function lineFromLot(lot: WarehouseLot): ReceiptLine {
  return {
    ...emptyLine(),
    article: text(lot.article), quantity: text(lot.inbound), unit: text(lot.unit), item_type: text(lot.item_type),
    manufacturer: text(lot.manufacturer), series: text(lot.series), name: text(lot.name), purpose: text(lot.purpose),
    expiry_date: text(lot.expiry_date), datasheet: text(lot.datasheet), certificate: text(lot.certificate),
    upd_name: text(lot.upd_name), maker_article: text(lot.maker_article), supplier_article: text(lot.supplier_article),
    accepted: { lotId: lot.id, grn: lot.grn, place: lot.storage_location, labels: 0, labelError: "" },
  };
}

/** The lots of the other deliveries of the same УПД (the server's `earlier`), as accepted rows to compare typed rows with. */
export function earlierLines(raw: unknown): ReceiptLine[] {
  if (!Array.isArray(raw)) return [];
  return raw.map((item) => {
    const line = lineFromLot(item as WarehouseLot);
    const closed = (item as { delivery_closed_at?: string | null }).delivery_closed_at;
    return { ...line, accepted: { ...line.accepted!, closedOn: closed ? shortDate(closed).slice(0, 5) : "другой поставке" } };
  });
}

/** Where a twin was accepted: «в этой поставке», «в закрытой поставке от 30.11». */
export const twinWhere = (twin: ReceiptLine) => (twin.accepted?.closedOn
  ? (twin.accepted.closedOn === "другой поставке" ? "в другой поставке этого УПД" : `в закрытой поставке от ${twin.accepted.closedOn}`) : "в этой поставке");

export function headerFromReceipt(receipt: WarehouseReceipt): ReceiptHeader {
  return {
    warehouse: receipt.warehouse, supplier: text(receipt.supplier), supplier_inn: text(receipt.supplier_inn), invoice_number: text(receipt.invoice_number),
    invoice_date: text(receipt.invoice_date), upd_number: text(receipt.upd_number), upd_date: text(receipt.upd_date),
    prd_number: text(receipt.prd_number), prd_date: text(receipt.prd_date), purpose: text(receipt.purpose),
  };
}

const JOIN_FIELDS: Array<[HeaderKey, string, boolean]> = [
  ["supplier", "поставщик", false], ["supplier_inn", "ИНН", false], ["invoice_number", "счёт №", false], ["invoice_date", "дата счёта", true],
  ["prd_number", "ПРД №", false], ["prd_date", "дата ПРД", true], ["purpose", "назначение", false],
];
const sameText = (a: string, b: string) => a.replace(/[«»"'“”„]/g, "").replace(/\s+/g, " ").trim().toLocaleLowerCase("ru")
  === b.replace(/[«»"'“”„]/g, "").replace(/\s+/g, " ").trim().toLocaleLowerCase("ru");

/** The window joins an open delivery of the typed УПД: the delivery's header is kept, a typed value fills only a field
 *  the delivery has empty; `differences` names each field where both have a value and they differ («счёт № 15, вы ввели
 *  № 16 — оставлен 15»), the scan too. */
export function joinHeader(saved: WarehouseReceipt, typed: ReceiptHeader, typedScan: string): { header: ReceiptHeader; scan: string; differences: string[] } {
  const kept = headerFromReceipt(saved);
  const header = { ...kept };
  const differences: string[] = [];
  for (const [key, label, isDate] of JOIN_FIELDS) {
    const theirs = kept[key].trim();
    const mine = typed[key].trim();
    if (!theirs) { header[key] = typed[key]; continue; }
    if (mine && !sameText(theirs, mine)) {
      const show = (value: string) => (isDate ? shortDate(value) : value);
      differences.push(`${label}: в начатой поставке ${show(theirs)}, вы ввели ${show(mine)} — оставлено ${show(theirs)}`);
    }
  }
  const savedScan = text(saved.scan_file);
  if (savedScan && typedScan && savedScan !== typedScan) differences.push("скан УПД: оставлен скан начатой поставки");
  return { header, scan: savedScan || typedScan, differences };
}

/** One row in words: артикул · наименование · кол-во ед. */
export function lineSummary(line: ReceiptLine): string {
  return [line.article.trim(), line.name.trim(), `${line.quantity.trim()} ${line.unit.trim() || "шт"}`].filter(Boolean).join(" · ");
}

/** «2026-10-23» → «23.10.2026» */
export function shortDate(iso: string | null | undefined): string {
  const match = (iso ?? "").match(/^(\d{4})-(\d{2})-(\d{2})/);
  return match ? `${match[3]}.${match[2]}.${match[1]}` : (iso ?? "");
}

/** The muted line of a lot card; empty parts are left out. */
export function receiptLine(receipt: WarehouseLot["receipt"]): string {
  if (!receipt) return "";
  const doc = (word: string, number: string, date: string | null) =>
    number || date ? [word, number, date ? `от ${shortDate(date)}` : ""].filter(Boolean).join(" ") : "";
  const parts = [
    receipt.supplier,
    doc("УПД", receipt.upd_number, receipt.upd_date),
    doc("счёт", receipt.invoice_number, receipt.invoice_date),
    doc("ПРД", text(receipt.prd_number), receipt.prd_date ?? null),
  ].filter(Boolean);
  return parts.length ? `Приход: ${parts.join(" · ")}` : "";
}

/** «№ 17 от 20.10.2026», «№ 17», «от 20.10.2026» or «». */
function docRef(number: string, date: string | null | undefined): string {
  return [number ? `№ ${number}` : "", date ? `от ${shortDate(date)}` : ""].filter(Boolean).join(" ");
}

export type LotDocument = { label: string; value: string; href?: string };

/** «Документы» of a lot card (owner 26.10.2026: «должно быть, но скрыто»): the УПД, the invoice, the payment document
 *  of its delivery, the names the documents give the item. Only what is known; read-only. */
export function lotDocuments(lot: WarehouseLot): LotDocument[] {
  const receipt = lot.receipt;
  const rows: LotDocument[] = [
    { label: "УПД", value: receipt ? docRef(text(receipt.upd_number), receipt.upd_date) : "" },
    { label: "Счёт", value: receipt ? docRef(text(receipt.invoice_number), receipt.invoice_date) : "" },
    { label: "ПРД", value: receipt ? docRef(text(receipt.prd_number), receipt.prd_date) : "" },
    { label: "Наим. по УПД", value: text(lot.upd_name) },
    { label: "Наим. по счёту", value: text(lot.invoice_name) },
  ];
  const file = text(receipt?.scan_file);
  if (file) rows.push({ label: "Файл УПД", value: "открыть", href: file });
  return rows.filter((row) => row.value);
}
