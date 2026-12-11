// Лист ТК, режим «У станка» (макеты TC-MOCK, раздел А, 10.12.2026): модель операции для экрана и печати — различимое
// название операции, короткие шаги с числами этого изделия, проверки «что · чем · норма», допуск отдельно от ссылки на
// норму и «Сдать: … → ПФ k». Чистая логика без React: всё считается при показе из документа ЭТК, выданные ЭТК
// перевыпускать не нужно. Чего в документе нет — того здесь нет: ни числа «по умолчанию», ни инструмента «обычно».
import { etkConfigOp } from "./etkPfArt";
import { crimpText, etkCrimpEnds, etkCutEnds, etkCutLengths, etkLengthKdText, etkTolerance, ETK_NOT_SET, type EtkCrimpEnd } from "./etkDraw";
import { etkPfPinRows, etkTitle, type EtkDocOperation } from "./etkDocOps";
import { etkMarkPhase, etkMarkRows, etkToleranceIsReference, etkToleranceLines, etkToleranceParts, solderMode } from "./etkOperation";
import { etkPfNeed, etkRouteLevels, etkRouteOf, opNumber } from "./etkRoute";
import { formatQty, plural, unitLabel } from "./format";

type Row = Record<string, unknown>;

function obj(value: unknown): Row {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Row : {};
}

function list(value: unknown): Row[] {
  return Array.isArray(value) ? value.filter((item) => item && typeof item === "object") as Row[] : [];
}

function str(value: unknown): string {
  return value == null ? "" : String(value);
}

function num(value: unknown): number {
  const parsed = typeof value === "number" ? value : Number(str(value).trim().replace(",", "."));
  return Number.isFinite(parsed) ? parsed : 0;
}

const dec = (value: number) => String(Math.round(value * 100) / 100).replace(".", ",");

/** Значение нормы есть: не пусто, не «не задано» и не старое «⚠ нет данных». */
function known(value: unknown): string {
  const text = crimpText(value);
  return text && !text.includes(ETK_NOT_SET) ? text : "";
}

const RU_END: Record<string, string> = { A: "А", B: "В" };

/** Шаг карты операции, как его хранит ЭТК (`card.steps`). */
export type EtkStep = { number: string; kind: string; text: string; tolerance: string };

/* ── Допуск и ссылка на норму ─────────────────────────────────────────────────────────────────────────────────── */

export type EtkToleranceSplit = { tolerance: string; reference: string };

/** Начало ссылки на норму в строке допуска: «ГОСТ …», «по КД», «IPC/WHMA-A-620F (Раздел 3)», «СТО …», «ТУ …», «ДИ …». */
const REFERENCE_START = /(?:(?:^|(?<=[\s(]))(?:[Пп]о|[Сс]огласно)\s+|\(\s*)?(?:ГОСТ|(?<![\p{L}])(?:ОСТ|СТО|ТУ|КД|ДИ)(?![\p{L}])|IPC|WHMA|datasheet)/u;

/** Допуск шага на число («0,85–0,95 мм», «± 10 °C», «Зазор: 0,5–1,5 мм») и ссылку на норму («ГОСТ 23587-96», «IPC/WHMA-A-620F
 *  (Раздел 5)») — для разных колонок «Допуск» и «Норма» (сейчас ГОСТ стоит в «Допуске»). Строка без числа — вся ссылка;
 *  части — через «; ». Числа нормализованы, как в etkToleranceLines («0,5 - 1,5» → «0,5–1,5»). */
export function etkSplitTolerance(text: unknown): EtkToleranceSplit {
  const tolerance: string[] = [], reference: string[] = [];
  str(text).replace(/^\s*допуск\s*:\s*/i, "").split(/\n|;\s+/).map((part) => part.trim()).filter((part) => part && part !== "-")
    .forEach((part) => {
      const at = part.search(REFERENCE_START);
      const left = at >= 0 ? part.slice(0, at).replace(/[\s,;(–—-]+$/, "").trim() : part;
      if (!/\d/.test(left)) { reference.push(part); return; }
      if (at >= 0) {
        const ref = part.slice(at).replace(/^(?:[Пп]о|[Сс]огласно)\s+/, "").replace(/^\(\s*(.*?)\s*\)?$/, "$1").trim();
        if (ref) reference.push(ref);
      }
      etkToleranceLines(left).forEach((line) => tolerance.push(line.label ? `${line.label}: ${line.value}` : line.value));
    });
  return { tolerance: tolerance.join("; "), reference: reference.join("; ") };
}

/** Шаг — измерение: «Контроль» с числом в допуске, а не только ссылкой на норму («IPC … (Раздел 3)», «по КД»). */
export function etkIsMeasured(step: Partial<EtkStep> | Row | null | undefined): boolean {
  const own = obj(step);
  if (str(own.kind).trim() !== "Контроль") return false;
  const { tolerance } = etkSplitTolerance(own.tolerance);
  return !!tolerance && !etkToleranceIsReference(tolerance) && etkToleranceParts(tolerance).some((part) => part.strong);
}

/* ── Числа операции ──────────────────────────────────────────────────────────────────────────────────────────── */

/** «160» + «±3 мм» → «160 ±3 мм»; допуск другого вида — после запятой; без допуска — «160 мм». */
function withTolerance(value: string, raw: unknown): string {
  const tolerance = etkTolerance(raw);
  if (!tolerance) return `${value} мм`;
  return /^±\s?\d/.test(tolerance) && /мм$/.test(tolerance) ? `${value} ${tolerance}` : `${value} мм, допуск ${tolerance}`;
}

/** Длина реза одной строкой: «170 ±3 мм»; партия разной длины — «180 мм ×3, 200 мм ×1, допуск …»; длины нет — пусто. */
function cutLengthText(fields: Row): string {
  const lengths = etkCutLengths(fields);
  if (lengths.length > 1) {
    const tolerance = etkTolerance(fields.cutTolerance);
    return `${lengths.map(({ length, count }) => `${dec(length)} мм ×${dec(count)}`).join(", ")}${tolerance ? `, допуск ${tolerance}` : ""}`;
  }
  const kd = etkLengthKdText(fields.lengthKd).replace(/\s*мм$/i, "").trim();
  const value = /^\d+(?:[.,]\d+)?$/.test(kd) ? kd.replace(".", ",") : lengths.length ? dec(lengths[0].length) : "";
  return value ? withTolerance(value, fields.cutTolerance) : "";
}

/** Провода операции коротко: марка один раз, цвета через запятую — «НВ4 0,2 зеленый, желтый»; больше четырёх цветов
 *  одной марки — «НВ4 0,2 ×6»; разные марки — через «; ». */
function wireText(wires: Row[]): string {
  const groups = new Map<string, string[]>();
  wires.forEach((wire) => {
    const name = str(wire.art || wire.name).trim();
    if (!name) return;
    const found = name.match(/^(.*?\d(?:[.,]\d+)?)\s+(\D.*)$/);
    const prefix = found ? found[1] : name, color = found ? found[2].trim() : "";
    const colors = groups.get(prefix) ?? [];
    if (color && !colors.includes(color)) colors.push(color);
    groups.set(prefix, colors);
  });
  return [...groups].map(([prefix, colors]) => (colors.length > 4 ? `${prefix} ×${colors.length}` : [prefix, colors.join(", ")].filter(Boolean).join(" "))).join("; ");
}

/** Записи обжима операции; у ЭТК до `crimpEnds` — одна запись из общих полей (контакт — строка «Шт.» комплектующих). */
function crimpEntries(operation: Row, ends: string[]): EtkCrimpEnd[] {
  const fields = obj(operation.fields), own = etkCrimpEnds(fields);
  if (own.length) return own;
  if (!ends.length || !(known(fields.applicator) || known(fields.crimpHeight))) return [];
  const terminal = list(operation.components).filter((row) => /^шт/i.test(str(row.unit))).map((row) => str(row.art || row.name)).find(Boolean) || "";
  return [{ ends, art: terminal, applicator: str(fields.applicator), crimpHeight: str(fields.crimpHeight), pullForce: str(fields.pullForce) }];
}

function endsWord(ends: string[]): string {
  const names = ends.map((end) => RU_END[end] ?? end);
  return names.length > 1 ? `концы ${names.join(" и ")}` : `конец ${names[0] ?? "А"}`;
}

function pullText(value: string): string {
  return /[–;:/]/.test(value) ? `${value} Н` : `≥ ${value} Н`;
}

/* ── Короткие шаги ───────────────────────────────────────────────────────────────────────────────────────────── */

/** Виды операций, у которых есть короткие шаги с числами; у остальных лист показывает шаги карты («остальные — текст карты»). */
export type EtkStepKind = "cut" | "strip" | "crimp" | "tin" | "twist" | "insert" | "mark";
export const ETK_SHORT_STEP_KINDS: readonly EtkStepKind[] = ["cut", "strip", "crimp", "tin", "twist", "insert", "mark"];
export const ETK_STEP_KIND_NAMES: Readonly<Record<EtkStepKind, string>> = {
  cut: "Резка", strip: "Разделка", crimp: "Обжим", tin: "Лужение", twist: "Свивка", insert: "Монтаж контактов в колодку", mark: "Маркировка",
};

/** Вид операции для коротких шагов по типу генератора (код карты — только у резки провода). Коаксиальные операции
 *  (`coax*`) — свои шаги карты: сборщик ЭТК уже пишет их с числами (`coax_short_steps`). */
export function etkOpKind(operation: Row): EtkStepKind | null {
  const type = str(operation.type), code = str(operation.code).toUpperCase();
  if (type.startsWith("coax")) return null;
  if (/^cutWire/.test(type) || /^CUT_WIRE/.test(code)) return "cut";
  if (type === "stripCable") return "strip";
  if (/^prsTerm/.test(type)) return "crimp";
  if (type === "tin") return "tin";
  if (type === "twist") return "twist";
  if (/^insTerm|^insHousing$/.test(type)) return "insert";
  if (type === "insMark" || etkMarkRows(operation).length) return "mark";
  return null;
}

type Draft = { text: string; numeric: boolean };

function crimpDrafts(operation: Row, ends: string[]): Draft[] {
  return crimpEntries(operation, ends).filter((entry) => entry.ends.some((end) => ends.includes(end))).map((entry) => {
    const height = known(entry.crimpHeight), applicator = known(entry.applicator);
    const section = entry.section && entry.section !== entry.wire ? ` (${entry.section})` : "";
    const parts = [applicator ? `аппликатор ${applicator}` : "", height ? `высота обжима ${height} мм` : ""].filter(Boolean);
    const contact = entry.art ? ` контактом ${entry.art}${section}` : section;
    return { text: `Обжать ${endsWord(entry.ends.filter((end) => ends.includes(end)))}${contact}${parts.length ? `: ${parts.join(", ")}` : ""}`, numeric: !!height };
  });
}

function solderDraft(operation: Row): Draft | null {
  const mode = solderMode(operation);
  if (!mode || mode.temperatureAssumed) return null;
  const where = mode.method === "bath" ? "ванну" : mode.method === "iron" ? "паяльник" : "установку";
  return { text: `Нагреть ${where} до ${mode.temperature}${mode.tolerance ? ` (${mode.tolerance})` : ""}`, numeric: true };
}

function cutDrafts(operation: Row): Draft[] {
  const fields = obj(operation.fields), out: Draft[] = [];
  const wires = list(fields.wires), names = wireText(wires);
  if (names) out.push({ text: `Заправить ${wires.length > 1 ? "провода" : "провод"} ${names}`, numeric: false });
  const length = cutLengthText(fields);
  if (length) out.push({ text: `Задать длину реза ${length}`, numeric: true });
  const ends = etkCutEnds(operation), entries = etkCrimpEnds(fields);
  (["a", "b"] as const).forEach((key) => {
    const end = ends[key], upper = key.toUpperCase();
    if (end.kind === "none") return;
    const own = end.kind === "crimp" ? entries.filter((entry) => entry.ends.includes(upper)).map((entry) => entry.strip?.trim()).find(Boolean) : "";
    const value = known(own || end.len);
    if (!(num(value) > 0)) return;
    const purpose = end.kind === "crimp" ? " под контакт" : end.kind === "tin" ? " под лужение" : "";
    out.push({ text: `Зачистить конец ${RU_END[upper]} на ${value} мм${purpose}`, numeric: true });
    if (end.core !== undefined && known(end.core)) out.push({ text: `Зачистить жилы конца ${RU_END[upper]} на ${known(end.core)} мм`, numeric: true });
  });
  const crimped = (["a", "b"] as const).filter((key) => ends[key].kind === "crimp").map((key) => key.toUpperCase());
  out.push(...crimpDrafts(operation, crimped));
  const tinned = (["a", "b"] as const).filter((key) => ends[key].kind === "tin").map((key) => RU_END[key.toUpperCase()]);
  if (tinned.length) {
    const solder = solderDraft(operation);
    if (solder) out.push(solder);
    out.push({ text: `Облудить ${tinned.length > 1 ? `концы ${tinned.join(" и ")}` : `конец ${tinned[0]}`} на длину зачистки`, numeric: false });
  }
  return out;
}

function stripDrafts(operation: Row): Draft[] {
  const strip = obj(obj(operation.fields).strip), out: Draft[] = [];
  (["a", "b"] as const).forEach((key) => {
    if (!strip[key]) return;
    const end = RU_END[key.toUpperCase()], jacket = known(key === "a" ? strip.lenA : strip.lenB);
    const coreKey = key === "a" ? "coreA" : "coreB", core = known(strip[coreKey]);
    if (coreKey in strip) {
      if (jacket) out.push({ text: `Снять оболочку с конца ${end} на ${jacket} мм`, numeric: true });
      if (core) out.push({ text: `Зачистить жилы конца ${end} на ${core} мм`, numeric: true });
    } else if (jacket) {
      out.push({ text: `Зачистить конец ${end} на ${jacket} мм`, numeric: true });
    }
  });
  const shield = str(obj(obj(operation.fields).shield).note).trim();
  if (shield) out.push({ text: `Экран: ${shield}`, numeric: false });
  return out;
}

function crimpOpDrafts(operation: Row): Draft[] {
  const fields = obj(operation.fields), type = str(operation.type);
  const side = /B$/.test(type) || operation.side === "B" ? "B" : "A";
  const entries = etkCrimpEnds(fields);
  const ends = entries.length ? [...new Set(entries.flatMap((entry) => entry.ends))] : [side];
  const out: Draft[] = [];
  const strip = entries.map((entry) => known(entry.strip)).find(Boolean) || known(obj(fields.strip)[side === "A" ? "lenA" : "lenB"]);
  if (strip) out.push({ text: `Зачистить ${endsWord(ends)} на ${strip} мм под контакт`, numeric: true });
  out.push(...crimpDrafts(operation, ends));
  return out;
}

function tinDrafts(operation: Row): Draft[] {
  const names = wireText(list(obj(operation.fields).wires)), solder = solderDraft(operation);
  return [...(solder ? [solder] : []), ...(names ? [{ text: `Облудить концы: ${names}`, numeric: false }] : [])];
}

function twistDrafts(operation: Row): Draft[] {
  const twist = obj(obj(operation.fields).twist), pitch = known(twist.pitch);
  if (!pitch) return [];
  const pairs = str(twist.pairs).split("\n").map((line) => line.trim()).filter(Boolean);
  if (!pairs.length) {
    const count = Math.max(1, Math.round(num(twist.count)));
    return [{ text: `Свить ${count} ${plural(count, ["пару", "пары", "пар"])} с шагом ${pitch} мм`, numeric: true }];
  }
  return pairs.map((line) => {
    const found = line.match(/^(\d+)\)\s*(.+)$/);
    return { text: found ? `Свить пару ${found[1]} (${found[2]}) с шагом ${pitch} мм` : `Свить ${line} с шагом ${pitch} мм`, numeric: true };
  });
}

/** Гнёзд в строке «Гнёзда: 1 — …» не больше: длиннее — таблица присоединений рядом. */
const PIN_LIST_LIMIT = 12;

function insertDrafts(operation: Row): Draft[] {
  const rows = etkPfPinRows([operation as EtkDocOperation]);
  if (!rows.length) return [];
  const connector = str(operation.connector).trim();
  const housing = str(operation.connector_article).trim() || (/^\d+$/.test(connector) ? "" : connector);
  const out: Draft[] = [{
    text: `Вставить ${rows.length} ${plural(rows.length, ["контакт", "контакта", "контактов"])} в ${housing ? `колодку ${housing}` : "колодку"} по таблице присоединений, до щелчка фиксатора`,
    numeric: true,
  }];
  if (rows.length <= PIN_LIST_LIMIT) {
    out.push({ text: `Гнёзда: ${rows.map((row) => `${row.pin} — ${row.color || row.wire}`).join(", ")}`, numeric: true });
  }
  out.push({ text: "Потянуть каждый провод назад: контакт не выходит", numeric: false });
  return out;
}

function markDrafts(operation: Row): Draft[] {
  const print = etkMarkPhase(operation) === "print";
  return etkMarkRows(operation).flatMap((mark): Draft[] => {
    const text = str(mark.text).trim();
    if (!text) return [];
    const length = known(mark.length), qty = known(mark.qty), material = str(mark.material).trim();
    const target = str(mark.target).trim(), place = str(mark.place).trim();
    if (print) {
      const details = [qty ? `${qty} шт на изделие` : "", length ? `длина ${length} мм` : "", material].filter(Boolean).join(", ");
      return [{ text: `Напечатать «${text}»${details ? ` — ${details}` : ""}`, numeric: true }];
    }
    const where = [target ? `на ${target}` : "", place].filter(Boolean).join(", ");
    return [{ text: `Надеть метку «${text}»${where ? ` ${where}` : ""}`, numeric: true }];
  });
}

const COMPOSERS: Record<EtkStepKind, (operation: Row) => Draft[]> = {
  cut: cutDrafts, strip: stripDrafts, crimp: crimpOpDrafts, tin: tinDrafts, twist: twistDrafts, insert: insertDrafts, mark: markDrafts,
};

export type EtkShortSteps = {
  /** Вид операции с коротким шагом; null — у вида его нет, шаги — карты. */
  kind: EtkStepKind | null;
  /** true — шаги собраны из чисел операции; false — это шаги карты (kind «Операция») как есть. */
  composed: boolean;
  steps: EtkStep[];
};

function cardSteps(operation: Row): EtkStep[] {
  return list(obj(operation.card).steps).filter((step) => str(step.kind).trim() !== "Контроль").map((step) => ({
    number: str(step.number), kind: str(step.kind), text: str(step.text), tolerance: str(step.tolerance),
  }));
}

/** Короткие шаги «У станка» с числами этого изделия («Задать длину реза 160 ±3 мм», «Зачистить конец А на 3,2 мм под
 *  контакт», «Обжать конец А контактом …: аппликатор A14, высота обжима 0,68–0,73 мм»). Числа нет в полях операции —
 *  шага с ним нет; не осталось ни одного шага с числом — шаги карты (kind «Операция») как есть. Проверки — etkCheckRows. */
export function etkShortSteps(operation: Row): EtkShortSteps {
  const kind = etkOpKind(operation);
  const drafts = kind ? COMPOSERS[kind](operation) : [];
  if (!kind || !drafts.some((draft) => draft.numeric)) return { kind, composed: false, steps: cardSteps(operation) };
  return { kind, composed: true, steps: drafts.map((draft, index) => ({ number: String(index + 1), kind: "Операция", text: draft.text, tolerance: "" })) };
}

/* ── Проверки «что · чем · норма» ────────────────────────────────────────────────────────────────────────────── */

export type EtkCheckRow = {
  /** Номер шага «Контроль» в карте. */
  number: string;
  what: string;
  /** Инструмент карты операции (раздел «Инструмент»), которым это проверяют; не найден — пусто. */
  tool: string;
  /** Число: допуск шага, без него — число операции («170 ±3 мм»); числа нет — ссылка на норму. */
  norm: string;
  /** Ссылка на норму (ГОСТ, IPC, СТО…) — для «Полного по СТО». */
  reference: string;
  measured: boolean;
};

type Quantity = { test: RegExp; what: string; tool: RegExp | null; norm: (operation: Row) => string };

function crimpHeightNorm(operation: Row): string {
  const fields = obj(operation.fields);
  const values = [...new Set(etkCrimpEnds(fields).map((entry) => known(entry.crimpHeight)).filter(Boolean))];
  const value = values.length ? values.join("; ") : known(fields.crimpHeight);
  return value ? `${value} мм` : "";
}

function pullNorm(operation: Row): string {
  const fields = obj(operation.fields);
  const values = [...new Set(etkCrimpEnds(fields).map((entry) => known(entry.pullForce)).filter(Boolean))];
  return (values.length ? values : [known(fields.pullForce)].filter(Boolean)).map(pullText).join("; ");
}

function stripNorm(operation: Row): string {
  const fields = obj(operation.fields), strip = obj(fields.strip), entries = etkCrimpEnds(fields);
  return (["a", "b"] as const).flatMap((key) => {
    const upper = key.toUpperCase();
    const value = known(entries.filter((entry) => entry.ends.includes(upper)).map((entry) => entry.strip?.trim()).find(Boolean)
      || (strip[key] ? str(key === "a" ? strip.lenA : strip.lenB) : ""));
    return value ? [`${RU_END[upper]} ${value} мм`] : [];
  }).join(", ");
}

/** Что измеряют в шаге «Контроль» — по словам шага; норма — из полей операции, когда в допуске шага числа нет. */
const QUANTITIES: Quantity[] = [
  { test: /общ\S* длин|длин\S*\s+(?:реза|отрез|провод|кабел)/i, what: "Длина реза", tool: /линейк|рулетк/i, norm: (operation) => cutLengthText(obj(operation.fields)) },
  { test: /длин\S*\s+зачистк|зачистк\S*\s+(?:измер|длин)/i, what: "Зачистка", tool: /штангенц/i, norm: stripNorm },
  { test: /длин\S*\s+лужени/i, what: "Лужение", tool: /штангенц/i, norm: () => "" },
  { test: /высот\S*\s+(?:опрессовк|обжим|обжат)/i, what: "Высота обжима", tool: /микрометр/i, norm: crimpHeightNorm },
  { test: /разрыв|pull[\s-]*test|усили\S*\s+отрыв/i, what: "Отрыв", tool: /разрывн/i, norm: pullNorm },
];

/** Инструмент, названный в тексте шага. */
const TOOL_WORDS: Array<[RegExp, RegExp]> = [
  [/линейк/i, /линейк/i], [/рулетк/i, /рулетк/i], [/штангенциркул/i, /штангенц/i], [/микрометр/i, /микрометр/i],
  [/разрывн/i, /разрывн/i], [/увеличени|луп[аойуе]|микроскоп/i, /микроскоп|луп[аы]/i],
];

/** Что проверяют, если величина не узнана: заголовок шага («ВИЗУАЛЬНЫЙ КОНТРОЛЬ ЛУЖЕНИЯ:» → «Визуальный контроль
 *  лужения»), без него — первое предложение. */
function checkTitle(text: string): string {
  const head = text.match(/^([^:a-zа-яё]{3,80}?)\s*(?:\([^)]*\))?\s*:\s+/);
  if (head && /[А-ЯЁA-Z]{3}/.test(head[1])) {
    const title = head[1].trim().toLocaleLowerCase("ru-RU");
    return title[0].toLocaleUpperCase("ru-RU") + title.slice(1);
  }
  return (text.match(/^.+?[.!?](?=\s|$)/)?.[0] ?? text).replace(/[.!]$/, "").trim();
}

function toolName(tool: Row): string {
  const name = str(tool.name).trim().replace(/\s*\|\s*/g, " — "), inventory = str(tool.inventory_number).trim();
  return inventory ? `${name} · ${inventory}` : name;
}

/** Проверки операции строками «что · чем · норма» — по шагам «Контроль» карты. `card` — карта операции (`operation.card`).
 *  Инструмент — только из строк «Инструмент» этой карты; норма — число шага, без него — число этого изделия из полей
 *  операции, иначе ссылка на норму. */
export function etkCheckRows(operation: Row, card: Row = obj(operation.card)): EtkCheckRow[] {
  const tools = list(card.tooling).filter((tool) => str(tool.section).trim() === "Инструмент" && str(tool.name).trim());
  return list(card.steps).filter((step) => str(step.kind).trim() === "Контроль").map((step) => {
    const text = str(step.text).trim();
    const found = QUANTITIES.filter((quantity) => quantity.test.test(text));
    const split = etkSplitTolerance(step.tolerance);
    const own = split.tolerance && etkToleranceParts(split.tolerance).some((part) => part.strong) ? split.tolerance : "";
    const fromFields = own ? "" : found.map((quantity) => quantity.norm(operation)).filter(Boolean).join("; ");
    const wanted = [...TOOL_WORDS.filter(([word]) => word.test(text)).map(([, tool]) => tool), ...found.map((quantity) => quantity.tool)]
      .filter((pattern): pattern is RegExp => !!pattern);
    const tool = tools.filter((row) => wanted.some((pattern) => pattern.test(str(row.name)))).map(toolName).join("; ");
    return {
      number: str(step.number),
      what: found.length ? found.map((quantity, index) => (index ? quantity.what.toLocaleLowerCase("ru-RU") : quantity.what)).join(", ") : checkTitle(text),
      tool,
      norm: own || fromFields || split.reference,
      reference: split.reference,
      measured: etkIsMeasured(step) || !!fromFields,
    };
  });
}

/* ── Название операции ───────────────────────────────────────────────────────────────────────────────────────── */

/** Чем операция отличается от одноимённых: что режут (провода, длина), что на концах, разъём и сторона, метки, свивка. */
function labelSlots(operation: Row): Record<string, string> {
  const fields = obj(operation.fields), kind = etkOpKind(operation);
  const cut = kind === "cut";
  const what = [wireText(list(fields.wires)), cut ? etkLengthKdText(fields.lengthKd) || (etkCutLengths(fields).length ? `${etkCutLengths(fields).map((item) => dec(item.length)).join("/")} мм` : "") : ""]
    .filter(Boolean).join(", ");
  let ends = "";
  if (cut) {
    const own = etkCutEnds(operation);
    const describe = (end: typeof own.a) => (end.kind === "crimp" ? end.terminal || "обжим" : end.kind === "tin" ? "лужение" : end.kind === "strip" ? "зачистка" : "");
    const pair = [describe(own.a), describe(own.b)];
    ends = pair.some(Boolean) ? pair.map((item) => item || "—").join(" / ") : "";
  } else {
    ends = [...new Set(etkCrimpEnds(fields).map((entry) => entry.art).filter(Boolean))].join(", ");
  }
  const connector = str(operation.connector).trim();
  const place = cut ? "" : [/^\d+$/.test(connector) ? str(operation.connector_article).trim() : connector,
    operation.side === "A" || operation.side === "B" ? `сторона ${RU_END[str(operation.side)]}` : ""].filter(Boolean).join(", ");
  const marks = etkMarkRows(operation).map((mark) => str(mark.text).trim()).filter(Boolean);
  const pairs = str(obj(fields.twist).pairs).split("\n").map((line) => line.replace(/^\d+\)\s*/, "").trim()).filter(Boolean);
  return {
    what, ends, place,
    marks: marks.length > 2 ? `${marks.slice(0, 2).map((text) => `«${text}»`).join(", ")} …` : marks.map((text) => `«${text}»`).join(", "),
    twist: pairs.join("; "),
  };
}

const SLOT_ORDER = ["what", "ends", "place", "marks", "twist"];

/** Название операции без кода карты: метка генератора (`build_config.ops[].label`, как в схеме ПФ), иначе название карты. */
function baseName(operation: Row, configOp: (operation: Row) => Row): string {
  return str(configOp(operation).label).trim() || etkTitle(operation as EtkDocOperation);
}

/** Различимое название операции для листа ТК. `config` — `build_config` документа ЭТК (метки операций генератора, когда
 *  его список операций совпадает с `allOps`). Одноимённые операции карты («Автомат резка + опрессовка» ×4) получают то,
 *  чем они различаются: провода и длину, концы, разъём и сторону, метки, свивку — только то, что у них разное
 *  («Автомат резка + опрессовка · НВ4 0,5 красный, 320 мм · T-01 / лужение»); не различаются и так — номер операции. */
export function etkOpLabel(operation: Row, allOps: Row[], config?: Row | null): string {
  const configOp = etkConfigOp({ build_config: config ?? {}, operations: allOps });
  const name = baseName(operation, configOp);
  const same = allOps.filter((item) => item === operation || baseName(item, configOp) === name);
  if (!same.includes(operation)) same.push(operation);
  if (same.length < 2) return name;
  const slots = same.map(labelSlots);
  const varying = SLOT_ORDER.filter((key) => new Set(slots.map((slot) => slot[key])).size > 1);
  const labelOf = (index: number) => [name, ...varying.map((key) => slots[index][key]).filter(Boolean)].join(" · ");
  const labels = same.map((_, index) => labelOf(index));
  const at = same.indexOf(operation), own = labels[at];
  if (labels.filter((label) => label === own).length < 2) return own;
  const position = Math.round(num(operation.position));
  return position > 0 ? `${own} · оп. ${opNumber(position)}` : own;
}

/* ── Сдать ───────────────────────────────────────────────────────────────────────────────────────────────────── */

export type EtkHandoff = {
  /** Название ПФ (блока схемы), который сдают. */
  block: string;
  /** Уровень ПФ на схеме: «1.2». */
  label: string;
  /** Сколько на партию: сумма «Результата» операции одной единицы, без него — потребность схемы; неизвестно — null. */
  qty: number | null;
  unit: string;
  /** Куда: «ПФ 2», несколько — через «, »; изделие (дальше ПФ нет) — пусто. */
  nextPf: string;
  next: Array<{ label: string; name: string }>;
  final: boolean;
  /** «Сдать: Нарезанные провода — 1 500 шт → ПФ 2 «Колодка X1 собрана»». */
  text: string;
};

/** «Сдать: <ПФ> — N шт → ПФ k» у последней операции ПФ по схеме ПФ документа; схемы нет или операция не последняя — null. */
export function etkHandoff(operation: Row, etk: Row | null | undefined): EtkHandoff | null {
  const route = etkRouteOf(etk);
  const position = Math.round(num(operation.position));
  const block = route?.blocks.find((item) => item.ops.includes(position));
  if (!route || !block || block.ops[block.ops.length - 1] !== position) return null;
  const levels = etkRouteLevels(route);
  const counted = list(operation.result).filter((row) => /^\d+(?:[.,]\d+)?$/.test(str(row.norm).trim()));
  const units = new Set(counted.map((row) => unitLabel(str(row.unit) || "шт")));
  let qty: number | null = null, unit = "шт";
  if (counted.length && units.size === 1) {
    qty = Math.round(counted.reduce((sum, row) => sum + num(row.norm), 0) * 1000) / 1000;
    unit = [...units][0];
  } else {
    const need = etkPfNeed(route, num(obj(etk?.kit).part_quantity) || 1).get(block.key) ?? 0;
    qty = need > 0 ? need : null;
  }
  const byKey = new Map(route.blocks.map((item) => [item.key, item]));
  const next = route.edges.filter((edge) => edge.from === block.key && byKey.has(edge.to))
    .map((edge) => ({ label: levels.get(edge.to)?.label ?? "", name: byKey.get(edge.to)!.name.trim() }))
    .sort((a, b) => a.label.localeCompare(b.label, "ru", { numeric: true }));
  const name = block.name.trim();
  const amount = qty != null ? formatQty(qty, unit) : "";
  const target = next.map((item) => `ПФ ${item.label}${item.name ? ` «${item.name}»` : ""}`).join(", ");
  return {
    block: name, label: levels.get(block.key)?.label ?? "", qty, unit,
    nextPf: next.map((item) => `ПФ ${item.label}`).join(", "), next,
    final: !next.length,
    text: `Сдать: ${[name, amount].filter(Boolean).join(" — ")}${target ? ` → ${target}` : ""}`,
  };
}
