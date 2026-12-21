/* logic of the reworked «Оформить заявку» form. No React here.
   Idea: nothing is pre-filled except док. качества «Нет». The header («Общее для всех позиций») is the default, a line
   value is the override; an empty line value means «as in the header». The server fills what is omitted
   (apply_draft_defaults). The purpose is a property of the PROJECT, never chosen here; there is no категория. */
import type { InternalProjectBrief } from "./api";
import { formatDay, knownUnit } from "./format";
import { normalizeProjectNumber } from "./projectNumber";
import {
  FORM_PASTE_KEYS, GRID_COLUMNS, GRID_LIMIT, dateAfter, findHeaderRow, isBlankRow, priceProblem, ruDate,
  ruNumber, ruNumberText, ruPrice, splitClipboard, validateRow, yesNo, type Common, type Draft, type GridKey, type RowErrors,
} from "./requestGridLogic";

/** The purpose of every commercial (customer) project; the stored value, shown as «Коммерческий проект (заказ клиента)». */
export const COMMERCIAL_PURPOSE = "Коммерческий проект";
export const PROJECT_ERROR = "Выберите проект: заказчика или внутренний";
export const POINT_ERROR = "Выберите склад";

/** Short names of the two warehouses; the stored value stays the address. */
const POINT_CODES: Record<string, string> = {
  "г. Москва, ул. 6-я Радиальная, д. 17": "ЦАР",
  "г. Раменское, ул. 100-й Свирской Дивизии, д. 52": "ЖУК",
};
export function pointLabel(address: string): string {
  const code = POINT_CODES[address];
  return code ? `${code} — ${address}` : address;
}

/** Header = the common fields plus the chosen project: «c:<номер>» (customer), «i:<назначение>» (internal by purpose,
 *  no open ВП) or «p:<ВП-номер>» (an internal project). */
export type Header = Common & { project: string };

export function emptyHeader(): Header {
  return {
    project: "", purpose: "", project_reference: "", delivery_point: "",
    category: "", quality_document: "Нет", procurement_deadline: "", planned_date: "",
  };
}

export function emptyLine(): Draft {
  return {
    purpose: "", project_reference: "", delivery_point: "", name: "", item_type: "", design_article: "",
    quantity: "", unit: "", link: "", category: "", quality_document: "", procurement_deadline: "",
    planned_date: "", price: "", price_with_vat: "", comment: "",
  };
}

export const customerKey = (number: string) => `c:${number}`;
export const internalKey = (purpose: string) => `i:${purpose}`;
export const internalProjectKey = (number: string) => `p:${number}`;
/** The «Создать внутренний проект…» item of the project list (no internal project exists yet). */
export const CREATE_INTERNAL_KEY = "new:";
export const projectKind = (header: Header): "customer" | "internal" | "" =>
  header.project.startsWith("c:") ? "customer" : header.project.startsWith("i:") || header.project.startsWith("p:") ? "internal" : "";

/** A customer project sets the number and the purpose «Коммерческий проект»; an internal purpose clears the number and
 *  sets the purpose (no open ВП); an internal project «ВП-001» sets its number and its own purpose.
 *  The purpose is shown read-only. */
export function chooseProject(header: Header, key: string, internal: InternalProjectBrief[] = []): Header {
  if (key.startsWith("p:")) {
    const project = internal.find((item) => item.number === key.slice(2));
    return { ...header, project: key, project_reference: key.slice(2), purpose: project?.purpose ?? "" };
  }
  if (key.startsWith("i:")) return { ...header, project: key, project_reference: "", purpose: key.slice(2) };
  if (key.startsWith("c:")) return { ...header, project: key, project_reference: key.slice(2), purpose: COMMERCIAL_PURPOSE };
  return { ...header, project: "", project_reference: "", purpose: "" };
}

/** `?project=` of «Новая заявка» in «Заявки» закупщика: the project option it names — a customer project by its number, an
 *  internal «ВП-…» (an internal purpose → its only internal project), or an internal purpose
 *  (no open ВП). "" — nothing matches, the field stays empty. */
export function projectKeyFor(
  param: string, projects: string[], purposes: string[], internal: InternalProjectBrief[], internalOn: boolean,
): string {
  const text = param.trim();
  if (!text) return "";
  const number = normalizeProjectNumber(text);
  if (internalOn) {
    const found = internal.find((item) => item.number.toUpperCase() === number);
    if (found) return internalProjectKey(found.number);
    const byPurpose = internal.filter((item) => item.purpose.toLowerCase() === text.toLowerCase());
    if (byPurpose.length === 1) return internalProjectKey(byPurpose[0].number);
  }
  const customer = projects.find((item) => normalizeProjectNumber(item) === number && !(internalOn && /^ВП-\d+$/.test(item)));
  if (customer) return customerKey(customer);
  if (!internalOn) {
    const purpose = purposes.find((item) => item.toLowerCase() === text.toLowerCase());
    if (purpose) return internalKey(purpose);
  }
  return "";
}

/** «Применить ко всем строкам»: the lines forget their own док. качества / план. дату and follow the header. */
export function applyHeaderToAll(lines: Draft[]): Draft[] {
  return lines.map((line) => ({ ...line, quality_document: "", planned_date: "" }));
}

/** The line as it will be sent. Project (and its purpose), warehouse and procurement deadline are the header's only — a
 *  line has no column for them, so nothing hidden in a line may override them (RQ-04). Док. качества and план. дата: the
 *  line's own value, else the header's. No категория: the server default stays. */
export function resolveLine(line: Draft, header: Header): Draft {
  return {
    ...line,
    purpose: header.purpose,
    project_reference: header.project_reference,
    delivery_point: header.delivery_point,
    procurement_deadline: header.procurement_deadline,
    planned_date: line.planned_date || header.planned_date,
    category: "",
    quality_document: line.quality_document || header.quality_document,
  };
}

/** Which line fields hold their own value that differs from the header (shown as «своё»). */
export function ownFields(line: Draft, header: Header): Array<"quality_document" | "planned_date"> {
  const keys = ["quality_document", "planned_date"] as const;
  return keys.filter((key) => line[key] && line[key] !== header[key]);
}

export const DEADLINE_PAST = "Срок закупки — не раньше сегодня";

/** The earliest plan date a line may take: the header's procurement deadline, else today. */
export const plannedMin = (header: Header, today = dateAfter(0)) =>
  header.procurement_deadline && header.procurement_deadline > today ? header.procurement_deadline : today;

function plannedTooEarly(value: string, header: Header, today: string): string | undefined {
  if (value >= plannedMin(header, today)) return undefined;
  return header.procurement_deadline && header.procurement_deadline >= today
    ? `Не раньше срока закупки ${formatDay(header.procurement_deadline)}`
    : "Не раньше сегодня";
}

export type FormErrors = {
  project?: string; delivery_point?: string; procurement_deadline?: string; planned_date?: string; rows: RowErrors[];
};

/** Per-cell errors of one line, said with what is in the cell (a pasted «12 $» stays visible and red). */
function lineErrors(line: Draft, header: Header, units: string[], today: string): RowErrors {
  const resolved = resolveLine(line, header);
  const errors = validateRow(resolved, []);
  delete errors.purpose; // a missing purpose is the form-level «Выберите проект»
  delete errors.price;
  delete errors.price_with_vat;
  delete errors.quantity;
  const quantity = line.quantity.trim();
  const wire = ruNumber(quantity);
  if (!quantity) errors.quantity = "Укажите количество";
  else if (wire === null) {
    const glued = quantity.match(/^(.*?\d)\s*[^\d\s.,][^\d]*$/);
    errors.quantity = glued && ruNumber(glued[1]) !== null
      ? `«${quantity}» — только число, единица — в «Ед.»`
      : `«${quantity}» — не число, например 2,5`;
  }
  else if (!(Number(wire) > 0)) errors.quantity = "Количество больше нуля";
  for (const key of ["price", "price_with_vat"] as const) {
    const problem = priceProblem(line[key]);
    if (problem) errors[key] = problem;
  }
  if (resolved.unit.trim() && units.length && !units.includes(resolved.unit)) errors.unit = `«${resolved.unit}» — выберите единицу из списка`;
  const quality = line.quality_document.trim();
  if (quality && quality !== "Да" && quality !== "Нет") errors.quality_document = `«${quality}» — выберите Да или Нет`;
  const planned = line.planned_date.trim();
  if (planned && !ISO_DAY.test(planned)) errors.planned_date = `«${planned}» — не дата, например 31.12.2026`;
  else if (planned) {
    const early = plannedTooEarly(planned, header, today);
    if (early) errors.planned_date = early;
  }
  return errors;
}

const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;

/** Errors of the whole form as the server will judge it, plus the form-level rules: the project is chosen in the
 *  header (never taken from a line), a warehouse, dates not in the past. */
export function validateForm(lines: Draft[], header: Header, units: string[], today = dateAfter(0)): FormErrors {
  const rows = lines.map((line) => (isBlankRow(line) ? {} as RowErrors : lineErrors(line, header, units, today)));
  const sending = lines.some((line) => !isBlankRow(line));
  const deadline = header.procurement_deadline;
  return {
    project: sending && (!header.project || !header.purpose.trim()) ? PROJECT_ERROR : undefined,
    delivery_point: sending && !header.delivery_point.trim() ? POINT_ERROR : undefined,
    procurement_deadline: deadline && deadline < today ? DEADLINE_PAST : undefined,
    planned_date: header.planned_date ? plannedTooEarly(header.planned_date, { ...header, planned_date: "" }, today) : undefined,
    rows,
  };
}

export const hasErrors = (errors: FormErrors) =>
  Boolean(errors.project || errors.delivery_point || errors.procurement_deadline || errors.planned_date
    || errors.rows.some((row) => Object.keys(row).length));

const LABEL_OF = Object.fromEntries(GRID_COLUMNS.map((column) => [column.key, column.label])) as Record<GridKey, string>;

/** The first cell error, for the bar under the grid: «Строка 4 · Цена: «12 $» — нужна цена в рублях…». */
export function firstErrorText(rows: RowErrors[], order: GridKey[]): string {
  for (let index = 0; index < rows.length; index += 1) {
    const key = order.find((item) => rows[index][item]);
    if (key) return `Строка ${index + 1} · ${LABEL_OF[key]}: ${rows[index][key]}`;
  }
  return "";
}

const NUMBER_KEYS = new Set(["quantity", "price", "price_with_vat"]);

/** Empty optional fields are left out of the payload — the server applies its defaults to omitted ones. Numbers go as
 *  the server reads them («1 200,50» → «1200.50»), digits as typed — for what main accepted the bytes are main's. */
export function payloadV2(line: Draft, header: Header): Record<string, string> {
  const resolved = resolveLine(line, header);
  const entries = Object.entries(resolved)
    .map(([key, value]) => [key, NUMBER_KEYS.has(key) ? numberWire(key, value) : value.trim()] as const)
    .filter(([, value]) => value !== "");
  return Object.fromEntries(entries);
}

function numberWire(key: string, value: string): string {
  const wire = key === "quantity" ? ruNumber(value) : ruPrice(value);
  return wire ?? value.replace(",", ".");
}

/** A number cell after the person leaves it: «1200.5» → «1 200,5»; what does not read stays as typed. */
export function tidyNumber(key: GridKey, value: string): string {
  if (!NUMBER_KEYS.has(key)) return value;
  const wire = key === "quantity" ? ruNumber(value) : ruPrice(value);
  return wire === null ? value : ruNumberText(value, wire);
}

/** A plan-date cell typed or pasted as text: «31.12.2026» → ISO; what does not read stays as typed (and is red). */
export function tidyDate(value: string): string {
  return ruDate(value) ?? value.trim();
}

/* ── Paste from Excel / Google Sheets into «Оформить заявку» ── */

export type FormPaste = { positions: Draft[]; filled: number; dropped: number; notes: string[] };

/** Keys of a headerless block, from the focused cell to the right: the grid's columns. */
export const PASTE_COLUMNS: GridKey[] = GRID_COLUMNS.map((column) => column.key).filter((key) => key !== "category");

const HEADER_LEVEL = new Set<keyof Draft>(["purpose", "project_reference", "delivery_point", "procurement_deadline", "category"]);

/** A pasted value in the shape the cell keeps. Numbers and dates are shown the Russian way; what does not read is kept
 *  as pasted so the cell shows it in red. «10 шт» / «2,5м» in Кол-во give the number and, if the row has no unit yet,
 *  the unit. */
function pastedCell(key: keyof Draft, raw: string, units: string[]): Partial<Draft> {
  const value = raw.replace(/\s*\n\s*/g, " ").trim();
  if (key === "quantity") {
    const glued = value.match(/^(.*?\d)\s*([^\d\s.,][^\d]*)$/);
    if (glued && ruNumber(glued[1]) !== null) {
      const unit = pastedUnit(glued[2], units);
      if (unit) return { quantity: ruNumberText(glued[1]), unit };
    }
    return { quantity: ruNumberText(value) };
  }
  if (key === "price" || key === "price_with_vat") {
    const wire = ruPrice(value);
    return { [key]: wire === null ? value : ruNumberText(value, wire) };
  }
  if (key === "planned_date") return { planned_date: value ? ruDate(value) ?? value : "" };
  if (key === "quality_document") return { quality_document: yesNo(value) ?? value };
  if (key === "unit") return { unit: pastedUnit(value, units) || value };
  return { [key]: value };
}

/** The line with one pasted cell. «10 шт» in Кол-во whose unit differs from the row's Ед. stays as pasted (red) —
 *  neither unit is dropped silently. */
function withPasted(line: Draft, key: keyof Draft, raw: string, units: string[]): Draft {
  const patch = pastedCell(key, raw, units);
  if (key === "quantity" && patch.unit) {
    if (line.unit && line.unit !== patch.unit) return { ...line, quantity: raw.replace(/\s*\n\s*/g, " ").trim() };
  }
  return { ...line, ...patch };
}

function pastedUnit(raw: string, units: string[]): string {
  const text = raw.trim();
  if (!text) return "";
  const known = knownUnit(text) ?? text.toLowerCase().replace(/\.$/, "");
  if (units.length && !units.includes(known)) return units.includes(text) ? text : "";
  return known;
}

function joinNames(names: string[]): string {
  return [...new Set(names)].join(", ");
}

/** Paste of a block copied from Excel/Sheets into the form's grid. Never a silent drop or shift: everything that did
 *  not go into a cell is named in `notes`, a value that does not read stays in its cell as pasted (and is red).
 *  With a header row (on the first line, or under a title) columns are matched by name and the rows go after the
 *  filled ones; project, purpose, warehouse, deadline and категория columns are not taken (the header holds them).
 *  Without headers the block lands from the focused cell down and to the right in the grid's column order. */
export function pasteIntoForm(lines: Draft[], rowIndex: number, colKey: GridKey, text: string, units: string[]): FormPaste | { error: string } {
  const cells = splitClipboard(text);
  if (!cells.length) return { error: "Нечего вставлять" };
  const header = findHeaderRow(cells);
  const notes: string[] = [];
  if (header && (header.index > 0 || cells.length > 1)) {
    if (header.index > 0) notes.push(`Пропущено строк над заголовками: ${header.index}`);
    const body = cells.slice(header.index + 1);
    const filledColumn = (c: number) => body.some((row) => (row[c] ?? "").trim());
    const headerLevel: string[] = [];
    const unknown: string[] = [];
    const nameless: number[] = [];
    header.heads.forEach((head, c) => {
      const field = header.fields[c];
      if (field && HEADER_LEVEL.has(field.key)) { if (filledColumn(c)) headerLevel.push(head.trim().replace(/\s*\*+$/, "")); return; }
      if (field) return;
      if (head.trim()) unknown.push(head.trim());
      else if (filledColumn(c)) nameless.push(c + 1);
    });
    const widest = Math.max(0, ...body.map((row) => row.length));
    for (let c = header.heads.length; c < widest; c += 1) if (filledColumn(c)) nameless.push(c + 1);
    if (headerLevel.length) notes.push(`Не перенесены — их задаёт шапка «Общее для всех позиций»: ${joinNames(headerLevel)}`);
    if (unknown.length) notes.push(`Не распознаны (пропущены): ${joinNames(unknown)}`);
    if (nameless.length) notes.push(`Столбцы без заголовка не перенесены: ${nameless.map((n) => `№${n}`).join(", ")}`);
    const kept = [...lines];
    while (kept.length && isBlankRow(kept[kept.length - 1])) kept.pop();
    const incoming = body.filter((row) => row.some((cell) => cell.trim())).map((row) => {
      let line = emptyLine();
      // Ед. first: «10 шт» in Кол-во is then checked against the row's own unit
      const order = header.fields.map((field, c) => ({ field, c })).sort((a, b) => Number(b.field?.key === "unit") - Number(a.field?.key === "unit"));
      for (const { field, c } of order) {
        const raw = row[c] ?? "";
        if (!field || !FORM_PASTE_KEYS.includes(field.key) || !raw.trim()) continue;
        line = withPasted(line, field.key, raw, units);
      }
      return line;
    });
    const room = Math.max(GRID_LIMIT - kept.length, 0);
    const taken = incoming.slice(0, room);
    const dropped = incoming.length - taken.length;
    if (dropped) notes.push(`Не вошло строк: ${dropped} — в одной заявке не больше ${GRID_LIMIT} позиций`);
    return { positions: [...kept, ...taken], filled: taken.length, dropped, notes };
  }
  const start = Math.max(PASTE_COLUMNS.indexOf(colKey), 0);
  const next = lines.map((line) => ({ ...line }));
  let filled = 0;
  let dropped = 0;
  let outside = 0;
  cells.forEach((row, offset) => {
    const target = rowIndex + offset;
    if (target >= GRID_LIMIT) { dropped += 1; return; }
    while (next.length <= target) next.push(emptyLine());
    const placed = row.map((raw, c) => ({ raw, key: PASTE_COLUMNS[start + c] }));
    outside += placed.filter((cell) => !cell.key && cell.raw.trim()).length;
    // Ед. first, as with headers; an empty pasted cell keeps what is there (a merged cell copies as one value and
    // empty neighbours)
    placed.filter((cell) => cell.key && (cell.raw.trim() || cell.key === "name"))
      .sort((a, b) => Number(b.key === "unit") - Number(a.key === "unit"))
      .forEach((cell) => { next[target] = withPasted(next[target], cell.key, cell.raw, units); });
    filled += 1;
  });
  if (outside) notes.push(`Не поместилось справа от «Примечание» значений: ${outside}`);
  if (dropped) notes.push(`Не вошло строк: ${dropped} — в одной заявке не больше ${GRID_LIMIT} позиций`);
  return { positions: next, filled, dropped, notes };
}
