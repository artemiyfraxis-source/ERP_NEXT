// Лист ТК, режим «У станка» (макеты TC-MOCK, раздел А, 10.12.2026): модель операции для экрана и печати — различимое
// название операции, короткие шаги с числами этого изделия, проверки «что · чем · норма», допуск отдельно от ссылки на
// норму и «Сдать: … → ПФ k». Чистая логика без React: всё считается при показе из документа ЭТК, выданные ЭТК
// перевыпускать не нужно. Чего в документе нет — того здесь нет: ни числа «по умолчанию», ни инструмента «обычно».
import { heightText, marksByLine, withMark } from "./crimpContact";
import { etkConfigOp } from "./etkPfArt";
import { crimpText, etkBraidContacts, etkCrimpEnds, etkCutEnds, etkCutLengths, etkIsCoaxBraidCut, etkLengthKdText, etkTolerance, ETK_CHECK_HEIGHT, ETK_CHECK_PULL, ETK_NOT_SET, etkMeasuresText, etkTubePieces, type EtkCrimpEnd } from "./etkDraw";
import { etkPfPinRows, etkTitle, type EtkDocOperation } from "./etkDocOps";
import { etkMarkPhase, etkMarkRows, etkToleranceLines, solderMode } from "./etkOperation";
import { etkPfNeed, etkRouteLevels, etkRouteOf, opNumber } from "./etkRoute";
import { etkBothEnds, etkConnectorShown, etkEndLetter } from "./etkEndLetter";
import { etkStripKind } from "./etkStrip";
import { stripNorm as stripNormText } from "./etkStripTolerance";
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

/** Буква конца в шагах и нормах — `etkEndLetter` документа (`source` — операция); не ключ «A»/«B» — как есть. */
const endName = (source: unknown, end: string) => (end === "A" || end === "B" ? etkEndLetter(source, end) : end);

/** Шаг карты операции, как его хранит ЭТК (`card.steps`). */
export type EtkStep = {
  number: string; kind: string; text: string; tolerance: string;
  /** Только у собранного шага: пометка расчётной нормы («расчётная: …») данными для выделения. В `text` она уже стоит
   *  рядом со значением — второй раз её не печатать. */
  note?: string;
};

/* ── Допуск и ссылка на норму ─────────────────────────────────────────────────────────────────────────────────── */

export type EtkToleranceSplit = { tolerance: string; reference: string };

/** Куски ссылки на норму внутри строки допуска: обозначение стандарта с его номером («ГОСТ 23587-96», «IEC 60352-2»,
 *  «IPC/WHMA-A-620F (Раздел 3)», «СТО ФРАК-001», «MIL-STD-202»), пункт, раздел, таблица, приложение, рисунок («п. 5.3»,
 *  «Раздел 3, 4»), «по КД» / «по ДИ» / datasheet — с «по» / «согласно» перед ними; «ДИ», как его пишет сборщик ЭТК
 *  (etk_wording, 12.12): «по документации изготовителя <чего>», «по руководству изготовителя <чего>», «по документации
 *  Weipu». Цифры в них числом не считаются. */
const REFERENCE_PARTS = [
  // Обозначение берёт только своё слово-номер без пробелов («23587-96», «WHMA-A-620F», «ФРАК-001»): «ГОСТ 23587-96 3 мм» —
  // «3 мм» остаётся величиной.
  /(?:(?<![\p{L}])(?:[Пп]о|[Сс]огласно)\s+)?(?<![\p{L}])(?:ГОСТ(?:\s+Р)?(?:\s+(?:МЭК|ИСО|IEC|ISO|EN))*|ОСТ|СТО|ТУ|РД|IEC|МЭК|ISO|DIN|EN|UL|SAE|MIL|IPC|WHMA)(?![\p{Ll}])(?:\s*[/-]?\s?[\p{Lu}\p{N}][\p{L}\p{N}.:/-]*)?(?:\s*\([^)]*\))?/gu,
  // Пункт, раздел и т. п. — с одним номером («5.3») или их списком через запятую («Раздел 3, 4, 5»).
  /(?:(?<![\p{L}])(?:[Пп]о|[Сс]огласно)\s+)?(?<![\p{L}])(?:пп?\.|прил\.|табл\.|рис\.|разд\.|[Рр]аздел[а-яё]*)\s*\d+(?:[.,]\d+)*(?:\s*,\s*\d+(?:\.\d+)*)*/gu,
  /(?:(?<![\p{L}])(?:[Пп]о|[Сс]огласно)\s+)?(?<![\p{L}])(?:КД|ДИ|datasheet)(?![\p{L}])/gu,
  // «по чертежу», «по чертежу и документации изготовителя разъёма» (etk_wording, 12.12: заменило «по КД») — как «по КД».
  /(?<![\p{L}])(?:[Пп]о|[Сс]огласно)\s+чертежу(?:\s+(?:и|или)\s+документаци[яиюей]+\s+изготовителя(?:\s+\p{Ll}+)?)?(?![\p{L}])/gu,
  /(?:(?<![\p{L}])(?:[Пп]о|[Сс]огласно)\s+)?(?<![\p{L}])(?:(?:документаци[яиюей]+|руководств[уоаме]+)\s+изготовителя(?:\s+\p{Ll}+(?:\s+и\s+\p{Ll}+)?)?|документации\s+\p{Lu}[\p{L}\p{N}-]*)(?![\p{L}])/gu,
];

/** «по документации изготовителя припоя» в графе «Норма» — с предлогом: без него остаётся обрывок «документации …». */
const KEEP_PREPOSITION = /^(?:[Пп]о|[Сс]огласно)\s+(?:(?:документации|руководству)\s|чертежу)/;

/** Величина: после того как куски ссылки вынуты, любая оставшаяся цифра («не более 2», «5 Вт», «0,5 Н·м», «2–3»);
 *  текст без цифр («без наплывов») — не величина. */
const QUANTITY = /\d/;

/** Допуск шага на число («0,85–0,95 мм», «± 10 °C», «Зазор: 0,5–1,5 мм», «не менее 34,3 Н») и ссылку на норму
 *  («ГОСТ 23587-96», «IPC/WHMA-A-620F (Раздел 5)», «по п. 5.3») — для разных колонок «Допуск» и «Норма». Часть строки
 *  (по переносу и «; ») разбирается отдельно: сначала из неё вынимаются куски ссылки, потом в остатке ищется величина;
 *  её нет — вся часть ссылка. Числа нормализованы, как в etkToleranceLines («0,5 - 1,5» → «0,5–1,5»). */
export function etkSplitTolerance(text: unknown): EtkToleranceSplit {
  const tolerance: string[] = [], reference: string[] = [];
  marksByLine(str(text).replace(/^\s*допуск\s*:\s*/i, "")).split(/\n|;\s+/).map((part) => part.trim()).filter((part) => part && part !== "-")
    .forEach((part) => {
      const found: string[] = [];
      let rest = part;
      REFERENCE_PARTS.forEach((pattern) => {
        rest = rest.replace(pattern, (match) => { found.push(match.trim()); return " "; });
      });
      // Скобки, из которых вынута вся ссылка («(ГОСТ …, п. 5.4)» → «( , )»), — без остатка.
      // Тире перед вынутой ссылкой оставляет запятую («Вылет жилы — по документации изготовителя, не более 1,5 мм» → «— ,»).
      rest = rest.replace(/\(\s*(?:[,;.]\s*)*\)/g, " ").replace(/([—–])\s*,\s*/g, "$1 ").replace(/\s{2,}/g, " ").replace(/^[\s,;:]+|[\s,;(–—-]+$/g, "").replace(/\s+(?:по|согласно)$/i, "").trim();
      if (!QUANTITY.test(rest)) { reference.push(part); return; }
      // «нахлёст — по чертежу, при отсутствии — не менее 5 мм»: слова вокруг ссылки на чертёж — не допуск, остаётся величина.
      if (found.some((item) => /чертежу/.test(item))) rest = rest.split(/\s+[—–]\s+/).filter((piece) => QUANTITY.test(piece)).at(-1) ?? rest;
      found.map((item) => (KEEP_PREPOSITION.test(item) ? item : item.replace(/^(?:[Пп]о|[Сс]огласно)\s+/, "")).replace(/^\((.*)\)$/, "$1").trim()).filter(Boolean)
        .forEach((item) => reference.push(item));
      etkToleranceLines(rest).forEach((line) => tolerance.push(line.label ? `${line.label}: ${line.value}` : line.value));
    });
  return { tolerance: tolerance.join("; "), reference: reference.join("; ") };
}

/** Ссылка, которая у станка ничего не говорит, — «по КД», «Согласно КД», «по КД / ЭТК», «по ДИ», «по шапке карты»: куда
 *  смотреть, она не называет. Для «Полного по СТО» ссылка остаётся в `reference` как есть. */
const VAGUE_REFERENCE = /^(?:(?:по|согласно)\s+)?(?:КД|ДИ|ЭТК|шапке карты|документации изготовителя|чертежу(?:\s+(?:и|или)\s+документации\s+изготовителя(?:\s+\p{Ll}+)?)?)(?:\s*(?:\/|,|или|и)\s*(?:КД|ДИ|ЭТК|документации изготовителя))*\.?$/iu;

/** Единица без числа («Н» в допуске испытания на разрыв): ни нормы, ни ссылки. */
const BARE_UNIT = /^(?:Н|кгс|мм|мкм|°\s?C|°\s?С|с|сек|мин|Ом|МОм|В|кВ|%)$/i;

/** Текст нормы для листа «У станка»: части через «; » без пустых ссылок («по КД») и единиц без числа; ничего не
 *  осталось — пусто. */
export function etkBenchText(text: unknown): string {
  return str(text).split(/;\s+/).map((part) => part.trim()).filter((part) => part && !VAGUE_REFERENCE.test(part) && !BARE_UNIT.test(part)).join("; ");
}

/** Шаг — измерение: «Контроль», в допуске которого есть величина, а не только ссылка на норму («IPC … (Раздел 3)»,
 *  «по п. 5.3», «IEC 60352-2»). */
export function etkIsMeasured(step: Partial<EtkStep> | Row | null | undefined): boolean {
  const own = obj(step);
  return str(own.kind).trim() === "Контроль" && !!etkSplitTolerance(own.tolerance).tolerance;
}

/* ── Числа операции ──────────────────────────────────────────────────────────────────────────────────────────── */

/** «160» + «±3 мм» → «160 ±3 мм»; допуск другого вида — после запятой; без допуска — «160 мм». */
function withTolerance(value: string, raw: unknown): string {
  const tolerance = etkTolerance(raw);
  if (!tolerance) return `${value} мм`;
  return /^±\s?\d/.test(tolerance) && /мм$/.test(tolerance) ? `${value} ${tolerance}` : `${value} мм, допуск ${tolerance}`;
}

/** Допуск каждой длины партии, когда сборка ЭТК пишет их разными («150, 300 мм ±3 мм; 600 мм 0…+5 мм», как
 *  cutToleranceFor в etkDraw); допуск один на все длины или строка не разобрана — null. Длина без своего допуска — пусто. */
function perLengthTolerances(fields: Row, lengths: number[]): string[] | null {
  const parts = str(fields.cutTolerance).split(";").map((part) => part.trim().match(/^(\d+(?:[.,]\d+)?(?:,\s+\d+(?:[.,]\d+)?)*)\s*мм\s+(.+)$/));
  if (parts.length < 2 || parts.some((part) => !part)) return null;
  return lengths.map((length) => {
    const found = parts.find((part) => part![1].split(/,\s+/).some((item) => num(item) === length));
    return found ? etkTolerance(found[2]) : "";
  });
}

/** Одна длина партии с её допуском: «150 ±3 мм ×3»; допуск другого вида — в скобках «440 мм (0…+5 мм) ×7». */
function lengthWithTolerance(length: number, count: number, tolerance: string): string {
  const head = !tolerance ? `${dec(length)} мм` : /^±\s?\d/.test(tolerance) && /мм$/.test(tolerance) ? `${dec(length)} ${tolerance}` : `${dec(length)} мм (${tolerance})`;
  return `${head} ×${dec(count)}`;
}

/** Длина реза одной строкой: «170 ±3 мм»; партия разной длины — «180 мм ×3, 200 мм ×1, допуск …», у каждой длины свой
 *  допуск — при ней («150 ±3 мм ×3, 440 ±4 мм ×7»), а не список длин второй раз; длины нет — пусто. */
export function etkCutLengthText(fields: Row): string {
  return cutLengthText(fields);
}

function cutLengthText(fields: Row): string {
  const lengths = etkCutLengths(fields);
  const own = lengths.length > 1 ? perLengthTolerances(fields, lengths.map((item) => item.length)) : null;
  if (own) return lengths.map(({ length, count }, index) => lengthWithTolerance(length, count, own[index])).join(", ");
  if (lengths.length > 1) {
    const tolerance = etkTolerance(fields.cutTolerance);
    return `${lengths.map(({ length, count }) => `${dec(length)} мм ×${dec(count)}`).join(", ")}${tolerance ? `, допуск ${tolerance}` : ""}`;
  }
  const kd = etkLengthKdText(fields.lengthKd).replace(/\s*мм$/i, "").trim();
  const value = /^\d+(?:[.,]\d+)?$/.test(kd) ? kd.replace(".", ",") : lengths.length ? dec(lengths[0].length) : "";
  if (value) return withTolerance(value, fields.cutTolerance);
  // Длины не числом, а строкой КД с назначением («35 мм (концевые); 55 мм (центральные)» у резки трубок) — как в карте.
  return /\d/.test(kd) ? etkLengthKdText(fields.lengthKd) : "";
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
  return [{ ends, art: terminal, applicator: str(fields.applicator), crimpHeight: str(fields.crimpHeight), crimpHeightNote: str(fields.crimpHeightNote), pullForce: str(fields.pullForce) }];
}

function endsWord(ends: string[], source: unknown): string {
  const names = ends.map((end) => endName(source, end));
  return names.length > 1 ? `концы ${names.join(" и ")}` : `конец ${names[0] ?? etkEndLetter(source, "A")}`;
}

function pullText(value: string): string {
  return /[–;:/]/.test(value) ? `${value} Н` : `≥ ${value} Н`;
}

/** Длина как её держит карта: «3» → «3 мм», «3,2±0,2» → «3,2±0,2 мм»; уже с единицей — как есть. */
const mmText = (value: string) => (/мм$/.test(value) ? value : `${value} мм`);
/** Длина зачистки есть: число, диапазон или с допуском («3,2±0,2») — не только целое > 0. */
const stripValue = (value: unknown) => {
  const text = known(value);
  // Ноль («0», «0,0 мм») — зачистки нет, а не «на 0 мм».
  return /\d/.test(text) && !/^0+(?:[.,]0+)?(?:\s*мм)?$/.test(text) ? text : "";
};

/** Подписи записей обжима: сечение, без него — провод; одинаковые подписи у разных концов — с концом. */
function entryLabels(entries: EtkCrimpEnd[], source: unknown): string[] {
  const base = entries.map((entry) => entry.section?.trim() || entry.wire?.trim() || "");
  return entries.map((entry, index) => {
    const clash = base.filter((item) => item === base[index]).length > 1;
    return clash || !base[index] ? [base[index], endsWord(entry.ends, source)].filter(Boolean).join(", ") : base[index];
  });
}

/** Норма и пометка расчётной нормы («расчётная: …»; нет — пусто). */
export type EtkNorm = { text: string; note: string };

/** Норма по записям обжима, как sideParam в etkDraw: у всех одна — одно значение; разная — «подпись: значение» через «; ». */
function entryNorm(entries: EtkCrimpEnd[], pick: (entry: EtkCrimpEnd) => { value: string; note: string }, source: unknown): EtkNorm {
  const labels = entryLabels(entries, source);
  const rows = entries.map((entry, index) => ({ label: labels[index], ...pick(entry) })).filter((row) => row.value);
  if (!rows.length) return { text: "", note: "" };
  const shown = rows.map((row) => withMark(row.value, row.note));
  if (new Set(shown).size === 1) return { text: shown[0], note: rows[0].note };
  return {
    text: rows.map((row, index) => `${row.label}: ${shown[index]}`).join("; "),
    note: rows.filter((row) => row.note).map((row) => `${row.label}: ${row.note}`).join("; "),
  };
}

type StripItem = { ends: string[]; labels: string[]; value: string };

/** Зачистка концов `ends`: у каждой записи обжима своя (концы и сечения — как crimpDrafts), конец без записи — `fallback`;
 *  одинаковые длины сливаются в одну строку, подпись сечения — только когда у конца несколько разных длин. `show` — длина конца с
 *  допуском, до слияния: у концов с одним числом и разным допуском — разные строки. */
function stripItems(entries: EtkCrimpEnd[], ends: string[], fallback: (end: string) => unknown, show: (value: string, end: string) => string = (value) => value): StripItem[] {
  const items: StripItem[] = [], covered = new Set<string>();
  entries.filter((entry) => entry.ends.some((end) => ends.includes(end))).forEach((entry) => {
    const value = stripValue(entry.strip);
    if (!value) return;
    const label = entry.section?.trim() || entry.wire?.trim() || "";
    entry.ends.filter((end) => ends.includes(end)).forEach((end) => {
      items.push({ ends: [end], labels: label ? [label] : [], value: show(value, end) });
      covered.add(end);
    });
  });
  ends.filter((end) => !covered.has(end)).forEach((end) => {
    const value = stripValue(fallback(end));
    if (value) items.push({ ends: [end], labels: [], value: show(value, end) });
  });
  const merged: StripItem[] = [];
  items.forEach((item) => {
    // Сливаются только одинаковые длины одних и тех же сечений: «концы А и В (s1, s3)» не прочитать — по строке на конец.
    const twin = merged.find((group) => group.value === item.value && group.labels.join("\n") === item.labels.join("\n"));
    if (!twin) { merged.push({ ends: [...item.ends], labels: [...item.labels], value: item.value }); return; }
    item.ends.forEach((end) => { if (!twin.ends.includes(end)) twin.ends.push(end); });
  });
  return merged.map((group) => {
    const shared = merged.some((other) => other !== group && (other.value === group.value || other.ends.some((end) => group.ends.includes(end))));
    return { ends: [...group.ends].sort(), labels: shared ? group.labels : [], value: group.value };
  });
}

function stripLine(item: StripItem, purpose: string, source: unknown): string {
  return `Зачистить ${endsWord(item.ends, source)}${item.labels.length ? ` (${item.labels.join(", ")})` : ""} на ${mmText(item.value)}${purpose}`;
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

type Draft = { text: string; numeric: boolean; note?: string };

function crimpDrafts(operation: Row, ends: string[]): Draft[] {
  return crimpEntries(operation, ends).filter((entry) => entry.ends.some((end) => ends.includes(end))).map((entry) => {
    const height = known(entry.crimpHeight), applicator = known(entry.applicator), note = entry.crimpHeightNote?.trim() ?? "";
    // Сечение, без него — провод: две записи одного конца без подписи на станке не различить.
    const label = entry.section?.trim() || entry.wire?.trim() || "";
    const section = label ? ` (${label})` : "";
    const parts = [applicator ? `аппликатор ${applicator}` : "", height ? `высота обжима ${heightText(height, note)}` : ""].filter(Boolean);
    const contact = entry.art ? ` контактом ${entry.art}${section}` : section;
    return {
      text: `Обжать ${endsWord(entry.ends.filter((end) => ends.includes(end)), operation)}${contact}${parts.length ? `: ${parts.join(", ")}` : ""}`,
      numeric: !!height, ...(height && note ? { note } : {}),
    };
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
  const lengths = etkCutLengths(fields);
  if (lengths.length > 3) {
    // Длин больше трёх — шаг не повторяет таблицу: какие длины и сколько штук, видно на рисунке и в «Числах».
    const range = `${dec(lengths[0].length)}…${dec(lengths[lengths.length - 1].length)} мм`;
    out.push({ text: `Задать длины реза по таблице: ${lengths.length} ${plural(lengths.length, ["длина", "длины", "длин"])}, ${range}`, numeric: true });
  } else {
    const length = cutLengthText(fields);
    if (length) out.push({ text: `Задать длину реза ${length}`, numeric: true });
  }
  const ends = etkCutEnds(operation), entries = etkCrimpEnds(fields);
  const crimped = (["a", "b"] as const).filter((key) => ends[key].kind === "crimp").map((key) => key.toUpperCase());
  stripItems(entries, crimped, (end) => ends[end === "B" ? "b" : "a"].len)
    .forEach((item) => out.push({ text: stripLine(item, " под контакт", operation), numeric: true }));
  // Коаксиал под пайку (G4): ступени разделки по слоям — оболочка L3, оплётка L2, диэлектрик L1 (центральная жила открыта).
  if (etkIsCoaxBraidCut(operation)) out.push(...coaxStepDrafts(obj(fields.strip), operation));
  else (["a", "b"] as const).forEach((key) => {
    const end = ends[key], upper = key.toUpperCase();
    if (end.kind === "none" || end.kind === "crimp") return;
    const value = stripValue(end.len), core = stripValue(end.core);
    if (value) out.push({ text: etkStripKind(operation) === "cable" ? `Снять оболочку с конца ${endName(operation, upper)} на ${mmText(value)}`
      : stripLine({ ends: [upper], labels: [], value }, end.kind === "tin" ? " под лужение" : "", operation), numeric: true });
    if (end.core !== undefined && core) out.push({ text: `Зачистить жилы конца ${endName(operation, upper)} на ${mmText(core)}`, numeric: true });
  });
  out.push(...crimpDrafts(operation, crimped));
  const tinned = (["a", "b"] as const).filter((key) => ends[key].kind === "tin").map((key) => endName(operation, key.toUpperCase()));
  if (tinned.length) {
    const solder = solderDraft(operation);
    if (solder) out.push(solder);
    out.push({ text: `Облудить ${tinned.length > 1 ? `концы ${tinned.join(" и ")}` : `конец ${tinned[0]}`} на длину зачистки`, numeric: false });
  }
  return out;
}

/** Ступени разделки коаксиала обоих концов: одинаковые у А и В — одной строкой «концов А и В»; размера нет — «нет в карте». */
function coaxStepDrafts(strip: Row, source: unknown): Draft[] {
  const layers: Array<[string, string, (up: string) => unknown]> = [
    ["Снять оболочку", "L3", (up) => (up === "A" ? strip.lenA : strip.lenB)],
    ["Снять оплётку", "L2", (up) => strip[`braid${up}`]],
    ["Снять диэлектрик (открыть центральную жилу)", "L1", (up) => strip[`core${up}`]],
  ];
  const ends = (["A", "B"] as const).filter((up) => strip[up.toLowerCase()]);
  return layers.flatMap(([verb, l, value]) => {
    const values = ends.map((up) => known(value(up)));
    const text = (v: string) => (v ? `${v} мм` : ETK_NOT_SET);
    if (ends.length === 2 && values[0] === values[1]) return [{ text: `${verb} концов ${etkBothEnds(source)}: ${l} ${text(values[0])}`, numeric: !!values[0] }];
    return ends.map((up, i) => ({ text: `${verb} конца ${endName(source, up)}: ${l} ${text(values[i])}`, numeric: !!values[i] }));
  });
}

function stripDrafts(operation: Row): Draft[] {
  const strip = obj(obj(operation.fields).strip), out: Draft[] = [];
  (["a", "b"] as const).forEach((key) => {
    if (!strip[key]) return;
    const end = endName(operation, key.toUpperCase()), jacket = known(key === "a" ? strip.lenA : strip.lenB);
    const coreKey = key === "a" ? "coreA" : "coreB", core = known(strip[coreKey]);
    if (coreKey in strip) {
      if (jacket) out.push({ text: `Снять оболочку с конца ${end} на ${jacket} мм`, numeric: true });
      if (core) out.push({ text: `Зачистить жилы конца ${end} на ${core} мм`, numeric: true });
    } else if (jacket) {
      out.push({ text: `Зачистить конец ${end} на ${jacket} мм`, numeric: true });
    }
  });
  const shield = str(obj(obj(operation.fields).shield).note).trim();
  // Оплётки на контакты (G4): скрутить в вывод и куда его, способ словами — «не задано» как есть.
  const braids = etkBraidContacts(operation);
  if (braids) {
    out.push({ text: "Распустить оплётку и скрутить её в вывод", numeric: false });
    out.push({ text: `Выводы — на контакты ${braids.contacts}${braids.share ? ` (${braids.share})` : ""}; способ: ${braids.method}`, numeric: true });
  } else if (shield) out.push({ text: `Экран: ${shield}`, numeric: false });
  return out;
}

function crimpOpDrafts(operation: Row): Draft[] {
  const fields = obj(operation.fields), type = str(operation.type);
  const side = /B$/.test(type) || operation.side === "B" ? "B" : "A";
  const entries = etkCrimpEnds(fields);
  const ends = entries.length ? [...new Set(entries.flatMap((entry) => entry.ends))] : [side];
  const strip = obj(fields.strip);
  const out: Draft[] = stripItems(entries, ends, (end) => strip[end === "B" ? "lenB" : "lenA"])
    .map((item) => ({ text: stripLine(item, " под контакт", operation), numeric: true }));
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

/** Гнёзд в строке «Гнёзда: 1 — …» не больше: больше — раскладку уже несут рисунок колодки и таблица присоединений. */
const PIN_LIST_LIMIT = 4;

function insertDrafts(operation: Row): Draft[] {
  const rows = etkPfPinRows([operation as EtkDocOperation]);
  if (!rows.length) return [];
  const connector = etkConnectorShown(operation, operation.connector).trim();
  const housing = str(operation.connector_article).trim() || (/^\d+$/.test(connector) ? "" : connector);
  const out: Draft[] = [{
    text: `Вставить ${rows.length} ${plural(rows.length, ["контакт", "контакта", "контактов"])} в ${housing ? `колодку ${housing}` : "колодку"} по таблице присоединений, до щелчка фиксатора`,
    numeric: true,
  }];
  if (rows.length <= PIN_LIST_LIMIT) {
    out.push({ text: `Гнёзда: ${rows.map((row) => `${row.pin} — ${[row.color || row.wire, row.net].filter(Boolean).join(" · ")}`).join(", ")}`, numeric: true });
  }
  out.push({ text: "Потянуть каждый провод назад: контакт не выходит", numeric: false });
  return out;
}

/** «X1…X8» для подряд идущих номеров одной приставки; иначе через запятую («X7, X1…X8»). */
function markRange(texts: string[]): string {
  const out: string[] = [];
  let run: Array<{ pre: string; n: number; text: string }> = [];
  const flush = () => { out.push(run.length >= 3 ? `${run[0].text}…${run[run.length - 1].text}` : run.map((x) => x.text).join(", ")); run = []; };
  texts.forEach((text) => {
    const m = /^(.*?)(\d+)$/.exec(text), item = m ? { pre: m[1], n: Number(m[2]), text } : null, last = run[run.length - 1];
    if (item && last && last.pre === item.pre && item.n === last.n + 1) { run.push(item); return; }
    if (run.length) flush();
    if (item) run.push(item); else out.push(text);
  });
  if (run.length) flush();
  return out.filter(Boolean).join(", ");
}

/** Метки одной операции свёрнуты в строки: подряд идущие метки с одним местом, материалом и числом («X1…X8» на корпусах
 *  штекеров) — одним шагом. Только листы правил 5 (`fields.markPhase` записан сборщиком): выданные листы читаются, как были. */
function foldedMarkDrafts(operation: Row, print: boolean): Draft[] {
  const groups: Array<{ key: string; rows: Row[] }> = [];
  // Монтаж: метка сворачивается в ряд, только если её надпись названа в её месте («X5» на «Разъём X5»); метка «X5» на разъёме X3 или
  // номер на изделии — отдельным шагом со своим местом, иначе из листа пропадает, куда её надевать.
  const named = (mark: Row) => print || new RegExp(`(?<![\\p{L}\\d])${str(mark.text).trim().replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![\\p{L}\\d])`, "u").test(str(mark.target));
  let alone = 0;
  etkMarkRows(operation).forEach((mark) => {
    if (!str(mark.text).trim()) return;
    const key = named(mark) ? JSON.stringify([str(mark.place).trim(), str(mark.material).trim(), known(mark.qty), known(mark.length), str(mark.target).replace(/\d+/g, "#")]) : `alone:${alone++}`;
    const last = groups[groups.length - 1];
    if (last && last.key === key) last.rows.push(mark); else groups.push({ key, rows: [mark] });
  });
  return groups.map(({ rows }): Draft => {
    const first = rows[0], qty = known(first.qty), length = known(first.length), material = str(first.material).trim();
    const texts = rows.map((mark) => str(mark.text).trim());
    const shown = rows.length > 1 ? markRange(texts) : texts[0];
    const word = rows.length > 1 ? `метки ${shown} (${rows.length} шт)` : `«${shown}»`;
    if (print) {
      const details = [qty ? `${rows.length > 1 ? "по " : ""}${qty} шт на изделие` : "", length ? `длина ${length} мм` : "", material].filter(Boolean).join(", ");
      return { text: `Напечатать ${rows.length > 1 ? word : `«${shown}»`}${details ? ` — ${details}` : ""}`, numeric: true };
    }
    const target = str(first.target).trim(), place = str(first.place).trim();
    const where = rows.length > 1 ? [place || (target ? `на ${target.replace(/\d+/g, "…")}` : "")] : [target ? `на ${target}` : "", place];
    const tail = where.filter(Boolean).join(", ");
    return { text: `Надеть ${rows.length > 1 ? word : `метку ${word}`}${tail ? ` ${tail}` : ""}`, numeric: true };
  });
}

function markDrafts(operation: Row): Draft[] {
  const print = etkMarkPhase(operation) === "print";
  if (str(obj(operation.fields).markPhase)) return foldedMarkDrafts(operation, print);
  return etkMarkRows(operation).flatMap((mark): Draft[] => {
    const text = str(mark.text).trim();
    if (!text) return [];
    const length = known(mark.length), qty = known(mark.qty), material = str(mark.material).trim();
    const target = str(mark.target).trim(), place = str(mark.place).trim();
    // `qty` метки — на изделие у обычных (_mark_rows: batch = qty × partQty) и у коаксиальных (_coax_mark_rows: 1 на
    // сборку или по кабелю сборки); на партию — `batch`.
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

function sleeveCutDrafts(operation: Row): Draft[] {
  return etkTubePieces(operation).filter((piece) => piece.len.trim()).map((piece) => ({
    text: `Задать длину отрезка ${piece.len.trim().replace(".", ",")} мм, нарезать ${formatQty(piece.count, "шт")}`, numeric: true,
  }));
}

export type EtkShortSteps = {
  /** Вид операции с коротким шагом; null — у вида его нет, шаги — карты. */
  kind: EtkStepKind | null;
  /** true — шаги собраны из чисел операции; false — это шаги карты (kind «Операция») как есть. */
  composed: boolean;
  steps: EtkStep[];
};

/** Ссылка на шаг карты в тексте: «по переходу 3», «переходы 4–6», «см. переход 2», «шаги 2 и 3», «п. 4». Число с точкой дальше
 *  («п. 1.1.1» ГОСТа) — не шаг. «п.» после названия стандарта — пункт стандарта, не шаг. */
// Число в ссылке — целое («2,5» и «1.1» — размеры и пункты стандартов); после него не стоит единица: «с шагом 3 мм»,
// «шаг 20 мм» — размер свивки, а не шаг карты. Перечисление — «2, 3», «2 и 3», диапазон — «2–3».
const REF_NUMBER = String.raw`\d+(?![\d]|[.,]\d)`;
const REF_NOT_SIZE = String.raw`(?!\s*(?:мм|см|мкм|м|шт|мин|сек|кг|витк\p{L}*|оборот\p{L}*|раза?)(?![\p{L}]))(?!\s*[°%×])`;
const STEP_REF = new RegExp(String.raw`(?<![\p{L}])(переход(?:а|у|ом|е|ы|ов|ам|ами|ах)?|шаг(?:а|у|ом|е|и|ов|ам|ами|ах)?|п\.)(\s*(?:№\s*)?)` +
  `(${REF_NUMBER}(?:(?:\\s*[–—-]\\s*|,\\s+|\\s+и\\s+)${REF_NUMBER})*)${REF_NOT_SIZE}`, "giu");
const STANDARD_BEFORE = /(?:ГОСТ|СТО|IPC|ОСТ|IEC|МЭК|ISO|ТУ|разд\.?)[^.;]{0,40}$/i;

function stepRefs(text: string): Array<{ word: string; gap: string; list: string; at: number; end: number }> {
  return [...text.matchAll(STEP_REF)]
    .filter((hit) => !(hit[1] === "п." && STANDARD_BEFORE.test(text.slice(Math.max(0, hit.index - 50), hit.index))))
    .map((hit) => ({ word: hit[1], gap: hit[2], list: hit[3], at: hit.index, end: hit.index + hit[0].length }));
}

/** Номера шагов карты, на которые ссылается текст; диапазон — все номера от и до. */
function referencedNumbers(text: string): number[] {
  return stepRefs(text).flatMap((ref) => {
    const out: number[] = [];
    const parts = ref.list.split(/(\s*(?:[–—-]|,|и)\s*)/u);
    for (let at = 0; at < parts.length; at += 2) {
      const value = Number(parts[at]);
      out.push(value);
      if (at >= 2 && /[–—-]/.test(parts[at - 1])) {
        for (let between = Number(parts[at - 2]) + 1; between < value; between += 1) out.push(between);
      }
    }
    return out;
  });
}

/** Тексты шагов, показанных в этом виде: номера в ссылках — к номерам показанного списка (`shownNumber`: номер в карте →
 *  номер в списке). Номера, которых в списке нет (в карте такого шага нет), не трогаются. */
function renumberRefs(text: string, shownNumber: Map<number, number>): string {
  const refs = stepRefs(text);
  let out = "", from = 0;
  refs.forEach((ref) => {
    out += text.slice(from, ref.at) + ref.word + ref.gap + ref.list.replace(/\d+/g, (value) => String(shownNumber.get(Number(value)) ?? value));
    from = ref.end;
  });
  return out + text.slice(from);
}

/** Шаги карты «У станка»: показанные (без «Контроль», кроме тех, на которые ссылается показанный шаг) и номер каждого из них
 *  в карте → номер в показанном списке. */
function shownCardSteps(operation: Row): { steps: Array<EtkStep & { cardNumber: number }>; shownNumber: Map<number, number> } {
  const all = list(obj(operation.card).steps).map((step, index) => ({
    number: str(step.number), kind: str(step.kind), text: str(step.text), tolerance: str(step.tolerance), cardNumber: Number(str(step.number)) || index + 1,
  }));
  const shown = new Set(all.filter((step) => step.kind.trim() !== "Контроль").map((step) => step.cardNumber));
  const queue = all.filter((step) => shown.has(step.cardNumber));
  while (queue.length) {
    referencedNumbers(queue.pop()!.text).forEach((number) => {
      const target = all.find((step) => step.cardNumber === number);
      if (target && !shown.has(number)) { shown.add(number); queue.push(target); }
    });
  }
  const steps = all.filter((step) => shown.has(step.cardNumber));
  return { steps, shownNumber: new Map(steps.map((step, index) => [step.cardNumber, index + 1])) };
}

/** Шаги карты в виде «У станка»: без шагов «Контроль» (они в таблице «Проверить»), кроме тех, на которые ссылается
 *  показанный шаг («по переходу 3»), — ссылка не должна вести в никуда; ссылки переписаны на номера показанного списка. */
function cardSteps(operation: Row): EtkStep[] {
  const { steps, shownNumber } = shownCardSteps(operation);
  return steps.map(({ cardNumber: _unused, ...step }) => ({ ...step, text: renumberRefs(step.text, shownNumber) }));
}

/** Ссылка на шаг без самого шага: «по переходу 4», «(см. переход 2)», «по переходам 5–10» — вместе с предлогом, без
 *  скобок вокруг неё; текст остаётся связным («…осмотром по переходу 4 (контроль — 100 %)» → «…осмотром (контроль — 100 %)»). */
function dropStepRefs(text: string): string {
  let out = "", from = 0;
  stepRefs(text).forEach((ref) => {
    const before = text.slice(from, ref.at);
    const lead = before.match(/\s*(?:\(\s*)?(?:(?:см\.|согласно|по|в|на|при|из|после|до|с|со)\s+)*$/i)?.[0] ?? "";
    const opened = lead.includes("(");
    let end = ref.end;
    if (opened && /^\s*\)/.test(text.slice(end))) end += text.slice(end).match(/^\s*\)/)![0].length;
    out += before.slice(0, before.length - lead.length) + (opened && end === ref.end ? lead.replace(/\s*$/, "") : "");
    from = end;
  });
  return (out + text.slice(from)).replace(/\s+([,.:;)])/g, "$1").replace(/\(\s*\)/g, "").replace(/\s{2,}/g, " ").trim();
}

/** Текст шага «Контроль» для таблицы «Проверить»: ссылка на шаг карты — к номеру показанного списка карты; у вида с
 *  короткими шагами из чисел (`composed`) списка карты на экране нет — ссылка снимается. */
function checkText(operation: Row, text: string, composed: boolean): string {
  return composed ? dropStepRefs(text) : renumberRefs(text, shownCardSteps(operation).shownNumber);
}

/** Короткие шаги «У станка» с числами этого изделия («Задать длину реза 160 ±3 мм», «Зачистить конец А на 3,2 мм под
 *  контакт», «Обжать конец А контактом …: аппликатор A14, высота обжима 0,68–0,73 мм»). Числа нет в полях операции —
 *  шага с ним нет; не осталось ни одного шага с числом — шаги карты (kind «Операция») как есть. Проверки — etkCheckRows. */
export function etkShortSteps(operation: Row, gen: Row = {}): EtkShortSteps {
  // Резка трубки ПВХ / гофры (строка генератора `wrapKind`): длина отрезка и число — шагом, как у других резок.
  const sleeveCut = str(operation.type) === "cutTut" && (str(gen.wrapKind) === "tube" || str(gen.wrapKind) === "corrugated");
  const kind = sleeveCut ? "cut" : etkOpKind(operation);
  const drafts = sleeveCut ? sleeveCutDrafts(operation) : kind ? COMPOSERS[kind](operation) : [];
  if (!kind || !drafts.some((draft) => draft.numeric)) return { kind, composed: false, steps: cardSteps(operation) };
  return { kind, composed: true, steps: drafts.map((draft, index) => ({
    number: String(index + 1), kind: "Операция", text: draft.text, tolerance: "", ...(draft.note ? { note: draft.note } : {}),
  })) };
}

/* ── Проверки «что · чем · норма» ────────────────────────────────────────────────────────────────────────────── */

export type EtkCheckRow = {
  /** Номер шага «Контроль» в карте. */
  number: string;
  /** Что проверить: измеряемая величина («Длина реза», «Высота обжима») или указание шага без его заголовка, коротко
   *  («Качество реза: торцы должны быть ровными…»). */
  what: string;
  /** Вид проверки из заголовка шага («Визуальный контроль», «Контроль фиксации») — мелкой пометкой, не содержанием;
   *  заголовка нет — пусто. */
  kind: string;
  /** Инструмент карты операции (раздел «Инструмент»), которым это проверяют; не найден — пусто. */
  tool: string;
  /** Число: допуск шага, без него — число операции («170 ±3 мм»); числа нет — ссылка на норму. Расчётная норма уже
   *  несёт пометку в тексте («0,99–1,10 мм (расчётная: …)»). */
  norm: string;
  /** Ссылка на норму (ГОСТ, IPC, СТО…) — для «Полного по СТО». */
  reference: string;
  measured: boolean;
  /** Остальное требование шага, когда он говорит больше, чем измерение («трубка без надрывов, проколов и заломов; изоляция
   *  проводов не повреждена»): строка с названием величины его не теряет. Пусто — шаг только про измерение. */
  rest: string;
  /** Пометки расчётных норм величин шага («расчётная: …») данными — чтобы экран выделил предупреждение; нет — пусто.
   *  Когда показанная `norm` и есть расчётное значение, этот текст в ней уже стоит: второй раз его не печатать. */
  note: string;
  /** Лист операции, шаг-повтор: ссылка карты рядом с числами («по КД, ДИ контакта» — про обжим, которого в числах нет). */
  also?: string;
  /** Лист операции, шаг-повтор: величины, которые шаг называет, а чисел в карте нет («зачистка») — каждая своим «нет в карте». */
  gaps?: string[];
};

type Quantity = { test: (text: string) => boolean; what: string; tool: RegExp | null; norm: (operation: Row, gen: Row) => EtkNorm };

const plain = (text: string): EtkNorm => ({ text, note: "" });

function crimpHeightNorm(operation: Row): EtkNorm {
  const fields = obj(operation.fields), entries = etkCrimpEnds(fields);
  if (entries.length) {
    return entryNorm(entries, (entry) => ({ value: known(entry.crimpHeight) ? `${known(entry.crimpHeight)} мм` : "", note: entry.crimpHeightNote?.trim() ?? "" }), operation);
  }
  return plain(known(fields.crimpHeight) ? heightText(known(fields.crimpHeight), str(fields.crimpHeightNote)) : "");
}

function pullNorm(operation: Row): EtkNorm {
  const fields = obj(operation.fields), entries = etkCrimpEnds(fields);
  if (entries.length) {
    return entryNorm(entries, (entry) => ({ value: known(entry.pullForce) ? pullText(known(entry.pullForce)) : "", note: entry.pullForceNote?.trim() ?? "" }), operation);
  }
  return plain(known(fields.pullForce) ? pullText(known(fields.pullForce)) : "");
}

/** Длины разделки операции по слоям, каждая под своим именем (etkStrip.ts): у провода — «Зачистка»; у кабеля — «Снятие оболочки» и
 *  «Зачистка жил»; у коаксиала под пайку — ступени L3–L1. `missing` — концы, где операция слой снимает, а длины в карте нет. */
type StripLayer = { label: string; items: StripItem[]; missing: string[] };

function stripLayers(operation: Row, facts = true): StripLayer[] {
  const fields = obj(operation.fields), strip = obj(fields.strip), entries = etkCrimpEnds(fields), kind = etkStripKind(operation);
  const on = (end: string) => strip[end === "B" ? "b" : "a"] === true;
  const layer = (label: string, key: "len" | "core" | "braid", own: EtkCrimpEnd[], gap: (end: string) => boolean, tolerance = false): StripLayer => {
    const value = (end: string) => (on(end) ? strip[`${key}${end}`] : "");
    const items = stripItems(own, ["A", "B"], value, (text, end) => (tolerance && facts ? stripNormText(operation, end === "B" ? "B" : "A", text) : text))
      .map((item) => ({ ...item, value: mmText(item.value) }));
    const covered = items.flatMap((item) => item.ends);
    return { label, items, missing: ["A", "B"].filter((end) => on(end) && !covered.includes(end) && gap(end)) };
  };
  if (kind === "wire") return [layer("Зачистка", "len", entries, () => true, true)];
  if (kind === "coax") return [layer("Оболочка (L3)", "len", [], () => true), layer("Оплётка (L2)", "braid", [], () => true), layer("Диэлектрик (L1)", "core", [], () => true)];
  // Оболочки у операции нет, когда названы только жилы (их зачистка — своей операцией); жил — когда поля о них в карте нет.
  return [layer("Снятие оболочки", "len", [], (end) => !stripValue(strip[`core${end}`])), layer("Зачистка жил", "core", entries, (end) => `core${end}` in strip, true)];
}

const itemText = (operation: Row, item: StripItem) => `${item.ends.map((end) => endName(operation, end)).join(" и ")}${item.labels.length ? ` (${item.labels.join(", ")})` : ""} ${item.value}`;
const layerText = (operation: Row, layer: StripLayer) => layer.items.map((item) => itemText(operation, item)).join(", ");

/** Норма «Зачистки» одной строкой: у провода «А 4 мм, В 6 мм», у кабеля и коаксиала — каждый слой со своим именем.
 *  Без `facts` — одни числа карты: такой остаётся строка, которую лист развести не берётся. */
function stripNorm(operation: Row, facts = false): EtkNorm {
  const layers = stripLayers(operation, facts).filter((layer) => layer.items.length);
  return plain(etkStripKind(operation) === "wire" ? layers.map((layer) => layerText(operation, layer)).join("; ")
    : layers.map((layer) => `${layerName(layer.label)} ${layerText(operation, layer)}`).join("; "));
}
const layerName = (label: string) => label[0].toLocaleLowerCase("ru-RU") + label.slice(1);

function pitchNorm(operation: Row): EtkNorm {
  const pitch = known(obj(obj(operation.fields).twist).pitch);
  return plain(pitch ? mmText(pitch) : "");
}

/** Длина отрезков трубки ПВХ / гофры операции резки: «300 мм», разные — через запятую; нет — пусто. */
function pieceLengthNorm(operation: Row): EtkNorm {
  const lengths = [...new Set(etkTubePieces(operation).map((piece) => piece.len.trim()).filter(Boolean))];
  return plain(lengths.map((len) => `${len.replace(".", ",")} мм`).join(", "));
}

/** Длина участка трубки ПВХ / гофры, надетого на жгут: из строки генератора (`wrapLen`). */
function sleeveLengthNorm(_operation: Row, gen: Row): EtkNorm {
  const len = known(gen.wrapLen);
  return plain(len ? `${len.replace(".", ",")} мм` : "");
}

/** Что измеряют в шаге «Контроль» — по словам шага; норма — из полей операции, когда в допуске шага числа нет. Длина реза —
 *  и «общая длина отрезков», и «измерить длину тестовых образцов», и «длина должна соответствовать заданной», но не длина
 *  зачистки или лужения. */
const QUANTITIES: Quantity[] = [
  { test: (text) => /общ\S* длин|длин\S*\s+(?:реза|отрез|провод|кабел|тестов)|(?:из|за)мерить\s+длину\s+(?!зачистк|лужени)|длина\s+должна\s+соответствовать\s+заданн/i.test(text),
    what: "Длина реза", tool: /линейк|рулетк/i, norm: (operation) => plain(cutLengthText(obj(operation.fields))) },
  { test: (text) => /длин\S*\s+зачистк|зачистк\S*\s+(?:измер|длин)/i.test(text), what: "Зачистка", tool: /штангенц/i, norm: (operation) => stripNorm(operation) },
  { test: (text) => /длин\S*\s+лужени/i.test(text), what: "Лужение", tool: /штангенц/i, norm: () => plain("") },
  { test: (text) => etkMeasuresText(text, ETK_CHECK_HEIGHT), what: "Высота обжима", tool: /микрометр/i, norm: crimpHeightNorm },
  { test: (text) => etkMeasuresText(text, ETK_CHECK_PULL), what: "Отрыв", tool: /разрывн/i, norm: pullNorm },
  { test: (text) => /длин\S*\s+L(?![\p{L}])/iu.test(text), what: "Длина отрезка", tool: /линейк|рулетк/i, norm: pieceLengthNorm },
  { test: (text) => /длин\S*\s+и\s+положени\S*\s+(?:трубк|гофр)|длин\S*\s+(?:трубк|гофр)\S*\s+L(?![\p{L}])/iu.test(text), what: "Длина и положение", tool: /лент\S*\s+измерит|рулетк|линейк/i, norm: sleeveLengthNorm },
  { test: (text) => /шаг\S*\s+(?:скрутк|свивк)/i.test(text), what: "Шаг свивки", tool: /линейк/i, norm: pitchNorm },
];

/** Инструмент, названный в тексте шага. */
const TOOL_WORDS: Array<[RegExp, RegExp]> = [
  [/линейк/i, /линейк/i], [/рулетк/i, /рулетк/i], [/штангенциркул/i, /штангенц/i], [/микрометр/i, /микрометр/i],
  [/разрывн/i, /разрывн/i], [/увеличени|луп[аойуе]|микроскоп/i, /микроскоп|луп[аы]/i],
];

const sentenceCase = (text: string) => (text ? text[0].toLocaleUpperCase("ru-RU") + text.slice(1) : text);

/** Заголовок шага прописными («ВИЗУАЛЬНЫЙ КОНТРОЛЬ (IPC/WHMA-A-620F):», «КОНТРОЛЬ ФИКСАЦИИ (защёлкнул — потяни):») — вид
 *  проверки без ссылки на стандарт («Визуальный контроль», «Контроль фиксации (защёлкнул — потяни)») и текст после него. */
function checkHead(text: string): { kind: string; body: string } {
  const head = text.match(/^([^:a-zа-яё]{3,80}?)\s*(\([^)]*\))?\s*:\s+/);
  if (!head || !/[А-ЯЁA-Z]{3}/.test(head[1])) return { kind: "", body: text };
  const aside = head[2] && !/IPC|ГОСТ|МЭК|IEC|разд|СТО/i.test(head[2]) ? ` ${head[2]}` : "";
  return { kind: sentenceCase(head[1].trim().toLocaleLowerCase("ru-RU")) + aside, body: text.slice(head[0].length).trim() };
}

/** Предложения текста: точка в скобках и после сокращения предложение не кончает. */
function sentences(text: string): string[] {
  const out: string[] = [];
  let rest = text.trim();
  while (rest) {
    const one = firstSentence(rest);
    out.push(one.trim());
    rest = rest.slice(one.length).trim();
  }
  return out;
}

/** Предложение, которое говорит лишь «уложиться в норму» («Длина должна соответствовать заданной с учетом допуска»,
 *  «Значение должно строго укладываться в заданный интервал…»): норму показывает колонка «Норма». */
const NORM_ONLY = /^(?:длина|значение|размер)\s+должн\S*\s+(?:строго\s+)?(?:соответствовать\s+заданн|укладываться\s+в\s+заданн)/i;

/** Указание шага коротко и без потери смысла: «Проверить качество реза. Торцы должны быть ровными…» → «Качество реза:
 *  торцы должны быть ровными…»; предложение, что лишь велит уложиться в норму, убирается (норма — в своей колонке).
 *  Сократить нечего — текст как есть. */
function checkWhat(body: string): string {
  const parts = sentences(body).filter((part) => !NORM_ONLY.test(part));
  if (!parts.length) return "";
  // «Проверить / Оценить <что>.» — то, что проверяют, заголовком строки; «Осмотреть скрутку» так не читается (падеж) —
  // тогда текст как есть.
  const intro = parts[0].match(/^(?:Проверить|Оценить)\s+(.{3,60}?)[.:]$/);
  const rest = parts.slice(1).join(" ").replace(/[.!]$/, "");
  if (intro && rest) {
    return `${sentenceCase(intro[1])}: ${rest[0].toLocaleLowerCase("ru-RU")}${rest.slice(1)}`;
  }
  return sentenceCase(parts.join(" ").replace(/[.!]$/, "").trim());
}

/** Сокращения, после точки которых предложение не кончается: «п. 1.1.1», «рис. 3», «табл. 2», «см. ниже». */
const ABBREVIATION = /(?:^|[\s(])(?:пп?|рис|табл|разд|прил|см|ст|т)$/i;

/** Первое предложение: точка внутри скобок («(ГОСТ 23594-79, п. 1.1.1)») и после сокращения его не кончает. */
function firstSentence(text: string): string {
  let depth = 0;
  for (let at = 0; at < text.length; at += 1) {
    const ch = text[at];
    if (ch === "(") depth += 1;
    else if (ch === ")") depth = Math.max(0, depth - 1);
    else if (!depth && /[.!?]/.test(ch) && (at + 1 === text.length || /\s/.test(text[at + 1])) && !ABBREVIATION.test(text.slice(0, at))) {
      return text.slice(0, at + 1);
    }
  }
  return text;
}

function toolName(tool: Row): string {
  const name = str(tool.name).trim().replace(/\s*\|\s*/g, " — "), inventory = str(tool.inventory_number).trim();
  return inventory ? `${name} · ${inventory}` : name;
}

/** Проверки операции строками «что · чем · норма» — по шагам «Контроль» карты. `card` — карта операции (`operation.card`).
 *  Инструмент — только из строк «Инструмент» этой карты; норма — число шага, без него — число этого изделия из полей
 *  операции, иначе ссылка на норму. */
export function etkCheckRows(operation: Row, card: Row = obj(operation.card), gen: Row = {}): EtkCheckRow[] {
  const tools = list(card.tooling).filter((tool) => str(tool.section).trim() === "Инструмент" && str(tool.name).trim());
  const composed = etkShortSteps(operation, gen).composed;
  return list(card.steps).filter((step) => str(step.kind).trim() === "Контроль").map((step) => {
    const text = checkText(operation, str(step.text).trim(), composed);
    const head = checkHead(text);
    const found = QUANTITIES.filter((quantity) => quantity.test(text));
    const split = etkSplitTolerance(step.tolerance);
    // Допуск шага «±1 мм» к величине этого изделия («шаг 20 мм») — одной нормой «20 ±1 мм».
    const fieldValue = found.length === 1 ? found[0].norm(operation, gen).text : "";
    const own = /^±\s?\d/.test(split.tolerance) && /^\d+(?:[.,]\d+)?\s*мм$/.test(fieldValue) && /мм$/.test(split.tolerance)
      ? `${fieldValue.replace(/\s*мм$/, "")} ${split.tolerance.replace(/^±\s+/, "±")}` : split.tolerance;
    const norms = found.map((quantity) => quantity.norm(operation, gen));
    const note = norms.map((norm) => norm.note).filter(Boolean).join("; ");
    const fromFields = own ? "" : norms.map((norm) => norm.text).filter(Boolean).join("; ");
    const wanted = [...TOOL_WORDS.filter(([word]) => word.test(text)).map(([, tool]) => tool), ...found.map((quantity) => quantity.tool)]
      .filter((pattern): pattern is RegExp => !!pattern);
    const tool = tools.filter((row) => wanted.some((pattern) => pattern.test(str(row.name)))).map(toolName).join("; ");
    // Предложения шага, которые не про измерение величины, остаются строкой под её названием.
    const rest = found.length ? sentenceCase(sentences(head.body).filter((part) => part && !NORM_ONLY.test(part) && !QUANTITIES.some((quantity) => quantity.test(part)))
      .join(" ").replace(/[.!]$/, "").trim()) : "";
    return {
      number: str(step.number),
      what: found.length ? found.map((quantity, index) => (index ? quantity.what.toLocaleLowerCase("ru-RU") : quantity.what)).join(", ")
        : checkWhat(head.body) || head.kind,
      kind: head.kind,
      tool,
      // Число шага без пометки расчётной нормы получает её рядом (владелец 10.12.2026: пометка стоит везде у значения).
      // Пометка — к числу шага, только если это и есть расчётное значение своей величины (высота ↔ высота, отрыв ↔ отрыв).
      // Пустая ссылка («Согласно КД») нормой у станка не считается: норма пуста, ссылка — в `reference`.
      norm: own ? norms.find((norm) => norm.note && norm.text === `${own} (${norm.note})`)?.text ?? own : fromFields || etkBenchText(split.reference),
      reference: split.reference,
      measured: etkIsMeasured(step) || !!fromFields,
      rest,
      note,
    };
  });
}

/* ── Строки «Проверить» листа операции (экран и печать) и «Текст карты» (28.12.2026) ─────────────────────────────── */

/** Шаг-повтор в ходе партии («Контролировать исполнителем длину, зачистку через каждые 50 шт., после замены бухты…»). */
const REPEAT = /(?:через\s+кажд|не\s+реже|кажд\S*\s+(?:\d|десят|пят)|после\s+(?:замены|смены|регулировк))/iu;
/** Повтор, у которого «что» и «когда» стоят порознь: «… длину, зачистку» | «через каждые 50 шт., после замены бухты». */
const REPEAT_SPLIT = /^([^:;—–]+?)[\s,]+(через\s+кажд.+)$/iu;
/** Длина изделия, а не длина зачистки, лужения или ступени разделки. */
const OWN_LENGTH = /длин[а-яё]*(?![а-яё])(?!\s+(?:зачистк|лужени|сняти|экран|разделк))/iu;
/** «длину зачистки», «длину, зачистку», «длину и зачистку» — длина зачистки или она рядом с длиной; «качество зачистки» — нет. */
const STRIP_TOO = /длин[а-яё]*(?:\s*,|\s+и)\s+зачистк/iu;
/** «длину, зачистку и лужение» — лужение среди величин; «качество лужения» — осмотр, длины у него нет. */
const TIN_TOO = /лужени[ея](?![а-яё])/iu, TIN_LOOK = /качеств[а-яё]*\s+лужени/iu;
/** «обжим», «геометрию обжатия» — обжим терминала; «обжатая гильза», «размер по граням (HEX)» — другая величина. */
const CRIMP_TOO = /обжим[ау]?(?!\p{L})|обжати[яюеи](?!\p{L})/iu;
const END = String.raw`(?:сторон|кон[её]?ц)[а-яё]*\s+([АAВBБ])(?![\p{L}\d])`;
/** «зачистки стороны В», «зачистки и лужения стороны В» — конец, о котором говорит сама зачистка. */
const STRIP_END = new RegExp(String.raw`[Зз]ачистк[а-яё]*(?:\s+и\s+лужени[а-яё]*)?\s+${END}`, "gu");
const TIN_END = new RegExp(String.raw`[Лл]ужени[а-яё]*\s+${END}`, "gu");
const END_LETTER = /(?<![\p{L}\d])[АAВBБ](?![\p{L}\d])/gu;
const ALL_ENDS = /кажд|обе|обо|друг|втор|противополож/iu;

const isCutting = (operation: Row) => etkOpKind(operation) === "cut" || /^(?:cut|coaxCut)/i.test(str(operation.type));
const endKey = (letter: string): "A" | "B" => (/[АA]/.test(letter) ? "A" : "B");

/** Весь допуск шага — «Н» без числа: усилия отрыва в карте нет, и сборщик написал одну единицу. */
const BARE_FORCE = /^\s*[НH]\s*$/;

/** Единственный конец, о зачистке которого шаг говорит («зачистки стороны В»). Буква берётся только при самой зачистке: «зачистки концов;
 *  со стороны А — без подреза» — про оба. Зачистка названа ещё раз без конца, назван и другой конец, «с каждой стороны» — пусто: шаг про все. */
function onlyEnd(text: string): "A" | "B" | "" {
  const own = [...text.matchAll(STRIP_END)].map((found) => endKey(found[1]));
  const rest = text.replace(STRIP_END, " ").replace(TIN_END, " ");
  if (!own.length || /зачистк/i.test(rest) || ALL_ENDS.test(rest)) return "";
  const ends = new Set([...own, ...(rest.match(END_LETTER) ?? []).map(endKey)]);
  return ends.size === 1 ? own[0] : "";
}

/** Записи обжима, у которых величины нет («2×22 AWG»): число другой записи без подписи читалось бы нормой и для них. */
function crimpGaps(operation: Row, what: string): { missing: string[]; shown: string[] } {
  const entries = etkCrimpEnds(obj(operation.fields)), labels = entryLabels(entries, operation);
  const has = entries.map((entry) => Boolean(known(what === "отрыв" ? entry.pullForce : entry.crimpHeight)));
  return { missing: labels.filter((_, at) => !has[at]), shown: labels.filter((_, at) => has[at]) };
}

type SheetPart = Pick<EtkCheckRow, "what" | "norm" | "measured">;

const endsOf = (operation: Row, ends: string[]) => `${ends.length > 1 ? "концов" : "конца"} ${ends.map((end) => endName(operation, end)).join(" и ")}`;

/** Разделка по слоям и концам — у каждого своя строка со своей нормой («Зачистка конца А» · «4 мм», «Снятие оболочки конца А» · «20 мм»);
 *  одинаковая длина — одна строка «концов А и В». `own` — допуск шага «±0,5 мм»: к зачистке провода и жил, а к оболочке и
 *  ступеням — только когда шаг их называет. Длины нет, а конец
 *  зачищают, — строка-пробел. Развести нечего — пусто: строка остаётся одной. */
function stripRows(operation: Row, text: string, own: string): SheetPart[] {
  const layers = stripLayers(operation);
  if (!layers.some((layer) => layer.items.length)) return [];
  // Допуск шага к каждой длине — только вида «±0,5 мм»: «L зачистки — 5 мм», которым сборщик заполняет «по КД», — слова карты, а не допуск.
  if (own && !(/^±\s?\d/.test(own) && /мм$/.test(own))) return [];
  const number = (value: string) => value.match(/^(\d+(?:[.,]\d+)?) мм$/)?.[1];
  // У длины свой допуск («3,2 ±0,2 мм») — он сильнее допуска шага; диапазон с допуском шага не сложить.
  if (own && layers.some((layer) => layer.items.some((item) => !number(item.value) && !item.value.includes("±")))) return [];
  // «длину зачистки жил ±0,5 мм» — не допуск оболочки: её строка остаётся с числом карты. Слоя, о котором шаг говорит, нет — строка прежняя.
  const mine = (label: string) => /^Зачистка/.test(label) || (/оболочк/i.test(text) && /оболочк/i.test(label)) || (/опл[её]тк|экран/i.test(text) && /^Оплётка/.test(label)) || (/диэлектрик/i.test(text) && /^Диэлектрик/.test(label));
  if (own && !layers.some((layer) => layer.items.length > 0 && mine(layer.label))) return [];
  const only = onlyEnd(text), keep = (ends: string[]) => (only ? ends.filter((end) => end === only) : ends);
  const rows = layers.flatMap((layer) => [
    ...layer.items.map((item) => ({ ...item, ends: keep(item.ends) })).filter((item) => item.ends.length).map((item): SheetPart => ({
      what: `${layer.label} ${endsOf(operation, item.ends)}${item.labels.length ? ` (${item.labels.join(", ")})` : ""}`,
      norm: own && mine(layer.label) && number(item.value) ? `${number(item.value)} ${own.replace(/^±\s+/, "±")}` : item.value, measured: true })),
    ...keep(layer.missing).map((end): SheetPart => ({ what: `${layer.label} ${endsOf(operation, [end])}`, norm: "", measured: false })),
  ]);
  // Шаг ручной разделки называет жилы, а карта — только оболочку: зачистка жил — пробел, а не длина оболочки.
  if (str(operation.type) === "stripCable" && /зачистк[а-яё]*\s+жил/i.test(text) && etkStripKind(operation) === "cable" && !rows.some((row) => row.what.startsWith("Зачистка жил"))) {
    rows.push({ what: "Зачистка жил", norm: "", measured: false });
  }
  if (rows.length) return rows;
  // Шаг про один конец, а число есть только у другого: чужую норму не ставим. «Если зачищается», и карта конец не зачищает — так и сказано.
  const end = endName(operation, only), strip = obj(obj(operation.fields).strip);
  return /если/i.test(text) && strip[only === "B" ? "b" : "a"] === false
    ? [{ what: sentenceCase(text.replace(/[.!]$/, "")), norm: `конец ${end} не зачищается`, measured: false }]
    : [{ what: `Зачистка конца ${end}`, norm: "", measured: false }];
}

/** Строки «Проверить» листа операции — одни и те же на экране «У станка» и на печати листа. Основа — `etkCheckRows` (шаги «Контроль» карты),
 *  а строка здесь — одна проверка со своей нормой: величины одного шага, слои и концы разведены; шаг-повтор («через каждые 50 шт.»)
 *  назван своими словами с условием, а не второй такой же «Зачисткой»; длина отрезка резки берёт длину реза этой операции. Чего в карте
 *  нет, названо пробелом. Где развести уверенно нельзя, строка остаётся как у `etkCheckRows`: лист не показывает меньше карты и не ставит
 *  норму под чужую подпись. Строки сливаются, только когда шаг повторён слово в слово; те же величина и норма у шагов с разными словами
 *  — две строки, под каждой слова её шага. `number` — номер шага карты. Сохранённые карты не меняются: правило только показа. */
export function etkSheetCheckRows(operation: Row, card: Row = obj(operation.card), gen: Row = {}): EtkCheckRow[] {
  const steps = list(card.steps).map((step, index) => ({ step, number: str(step.number).trim() || String(index + 1) })).filter(({ step }) => str(step.kind).trim() === "Контроль");
  const tools = list(card.tooling).filter((tool) => str(tool.section).trim() === "Инструмент" && str(tool.name).trim());
  const toolOf = (pattern: RegExp | null, fallback: string) => (pattern && tools.filter((row) => pattern.test(str(row.name))).map(toolName).join("; ")) || fallback;
  const byName = (what: string) => QUANTITIES.find((quantity) => quantity.what === what)!;
  const strip = byName("Зачистка"), tin = byName("Лужение"), height = byName("Высота обжима"), length = QUANTITIES[0];
  const composed = etkShortSteps(operation, gen).composed;
  const cutNorm = isCutting(operation) ? cutLengthText(obj(operation.fields)) : "";
  // Резка коаксиала (`coaxCut`): ступени L1–L3 — в эскизе и программе, поля зачистки у неё нет; «нет в карте» про зачистку было бы неправдой.
  const coaxial = /^coax/i.test(str(operation.type));
  const normOf = (quantity: Quantity): EtkNorm => {
    const norm = quantity === strip ? stripNorm(operation, true) : quantity.norm(operation, gen);
    return !norm.text && (quantity === length || quantity.what === "Длина отрезка") ? plain(cutNorm) : norm;
  };

  function repeatRow(row: EtkCheckRow, text: string, own: string, found: Quantity[]): EtkCheckRow {
    const whole = text.replace(/[.!]$/, ""), split = whole.match(REPEAT_SPLIT);
    const base = { ...row, what: sentenceCase(split ? split[1] : whole), rest: split ? split[2] : "" };
    // Своя норма шага — как есть; усилие отрыва — минимум, знак «≥» дальше ставят по названию величины, а здесь слова шага.
    if (own) return { ...base, norm: found.some((quantity) => quantity.what === "Отрыв") && /^\d+(?:[.,]\d+)?\s*Н$/.test(row.norm.trim()) ? `≥ ${row.norm.trim()}` : row.norm };
    // Шаг называет: длину изделия (у резки), зачистку, лужение, прочие величины; «обжим» — ещё и высоту, если число в карте есть.
    const named = QUANTITIES.filter((quantity) => found.includes(quantity) || (quantity === length && isCutting(operation) && OWN_LENGTH.test(text)) || (quantity === strip && STRIP_TOO.test(text))
      || (quantity === tin && TIN_TOO.test(text) && !TIN_LOOK.test(text) && isCutting(operation))
      || (quantity === height && CRIMP_TOO.test(text) && !/гильз|HEX/i.test(text) && Boolean(normOf(height).text) && !crimpGaps(operation, "высота обжима").missing.length));
    // Пробелом — то, что назвал сам шаг; «длину» у трубок и меток, чисел реза не несущих, пробелом реза не считаем.
    const wireCut = etkOpKind(operation) === "cut";
    const layered = etkStripKind(operation) !== "wire", layers = named.includes(strip) ? stripLayers(operation) : [];
    const values = named.map((quantity) => ({ label: quantity.what.toLocaleLowerCase("ru-RU"), layered: quantity === strip && layered, tool: quantity.tool, ...normOf(quantity) }))
      .filter((value, at) => value.text || (!(coaxial && named[at] === strip) && (found.includes(named[at]) || wireCut)));
    if (!values.length) return base;
    // Число есть не у всех проводов: подпись — у каждого своя, остальные — пробелом.
    const partial = values.flatMap((value) => {
      const state = value.text && /^(?:высота обжима|отрыв)$/.test(value.label) ? crimpGaps(operation, value.label) : null;
      if (!state?.missing.length) return [];
      if (state.shown.length === 1) value.text = `${state.shown[0]}: ${value.text}`;
      return state.missing.map((name) => `${value.label} ${name}`.trim());
    });
    const present = values.filter((value) => value.text), reference = etkBenchText(row.reference);
    const missingEnds = present.some((value) => value.label === "зачистка") ? layers.flatMap((layer) => layer.missing.map((end) => `${layerName(layer.label)} ${endsOf(operation, [end])}`)) : [];
    return { ...base, norm: present.map((value) => (value.layered ? value.text : `${value.label} ${value.text}`)).join("; "), note: present.map((value) => value.note).filter(Boolean).join("; "),
      gaps: [...values.filter((value) => !value.text).map((value) => value.label), ...partial, ...missingEnds], ...(reference ? { also: reference } : {}), measured: present.length > 0,
      tool: [...new Set(values.flatMap((value) => toolOf(value.tool, "").split("; ")).filter(Boolean))].join("; ") || row.tool };
  }

  function sheetRows(row: EtkCheckRow, text: string, own: string): EtkCheckRow[] {
    const found = QUANTITIES.filter((quantity) => quantity.test(text));
    if (REPEAT.test(text)) return [repeatRow(row, text, own, found)];
    if (!row.norm && cutNorm && found.length === 1 && found[0].what === "Длина отрезка") return [{ ...row, what: length.what, norm: cutNorm, measured: true }];
    if (found.includes(strip) && own && !(/^±\s?\d/.test(own) && /мм$/.test(own)) && etkStripKind(operation) !== "wire") {
      // Допуск другого вида («срез экрана — 10–40 мм») — не длина зачистки: слова шага со своей нормой, длины карты — под своими именами.
      return [{ ...row, what: sentenceCase(text.replace(/[.!]$/, "")), rest: "", norm: [row.norm, stripNorm(operation, true).text].filter(Boolean).join("; ") }];
    }
    const norms = found.map(normOf);
    if (!found.includes(strip) && found.length < 2) return [row];
    // Длины лужения в карте нет, а длина зачистки — не она: шаг, где меряют и лужение, остаётся одной строкой со своими словами.
    if (found.includes(tin)) return [row];
    // Допуск шага — на одну величину; у нескольких развести его нечем. Чисел нет ни у одной — ссылка или пробел, как у `etkCheckRows`.
    if ((found.length > 1 && own) || norms.every((norm) => !norm.text) || (coaxial && found.includes(strip) && !normOf(strip).text)) return [row];
    return found.flatMap((quantity, at): EtkCheckRow[] => {
      const base = { ...row, tool: found.length > 1 ? toolOf(quantity.tool, row.tool) : row.tool, note: found.length > 1 ? norms[at].note : row.note, rest: at ? "" : row.rest };
      const parts = quantity === strip ? stripRows(operation, text, own) : [];
      if (parts.length) return parts.map((part, n) => ({ ...base, ...part, rest: n ? "" : base.rest }));
      return [found.length > 1 ? { ...base, what: quantity.what, norm: norms[at].text, measured: Boolean(norms[at].text) } : base];
    });
  }

  const same = (a: EtkCheckRow, b: EtkCheckRow) => a.what === b.what && a.norm === b.norm && a.rest === b.rest && a.kind === b.kind;
  const groups: Array<{ said: string; number: string; rows: EtkCheckRow[] }> = [];
  etkCheckRows(operation, card, gen).forEach((base, index) => {
    const { step, number } = steps[index], force = BARE_FORCE.test(str(step.tolerance));
    const row = force && BARE_FORCE.test(base.norm) ? { ...base, norm: "" } : base;
    const said = checkHead(checkText(operation, str(step.text).trim(), composed)).body;
    const rows = sheetRows(row, said, etkSplitTolerance(step.tolerance).tolerance)
      .map((item) => (force && !item.norm && !item.gaps?.length && !/^Отрыв/.test(item.what) ? { ...item, gaps: ["усилие"] } : item));
    // Шаг, повторённый слово в слово с тем же допуском, — одна проверка с двумя номерами.
    const twin = groups.find((group) => group.said === said && group.rows.length === rows.length && group.rows.every((other, at) => same(other, rows[at])));
    if (twin) twin.number = `${twin.number}, ${number}`;
    else groups.push({ said, number, rows });
  });
  // Одинаковые на вид строки разных шагов различают слова шага — под первой строкой каждого.
  const alike = (group: typeof groups[number]) => groups.some((other) => other !== group && other.rows.some((row) => group.rows.some((own) => same(row, own))));
  return groups.flatMap((group) => {
    const words = alike(group) ? group.said.replace(/[.!]$/, "") : "";
    return group.rows.map((row, at) => ({ ...row, number: group.number, rest: at || !words || words === row.what ? row.rest : [words, row.rest].filter(Boolean).join("; ") }));
  });
}

/** Строка «Текста карты»: шаг со своим номером карты либо ссылка на шаги, ушедшие в «Проверить» («5–7»). */
export type EtkCardLine = { number: string; text: string; tolerance: string; lifted: boolean };

/** Текст карты целиком и по порядку: номера — карты (на них ссылаются шаги), шаги «Контроль» стоят на своих местах короткой
 *  ссылкой, подряд — одной строкой. `steps` — сколько шагов карты этим перечислено, `lifted` — сколько из них в «Проверить». */
export function etkCardLines(operation: Row): { lines: EtkCardLine[]; steps: number; lifted: number } {
  const lines: Array<EtkCardLine & { first: string }> = [];
  let steps = 0, lifted = 0;
  list(obj(operation.card).steps).forEach((step, index) => {
    const text = str(step.text).trim(), number = str(step.number).trim() || String(index + 1);
    if (!text) return;
    steps += 1;
    if (str(step.kind).trim() !== "Контроль") { lines.push({ number, first: number, text, tolerance: str(step.tolerance).trim(), lifted: false }); return; }
    lifted += 1;
    const last = lines[lines.length - 1];
    if (last?.lifted) last.number = `${last.first}–${number}`;
    else lines.push({ number, first: number, text: "", tolerance: "", lifted: true });
  });
  return { lines: lines.map(({ first: _first, ...line }) => line), steps, lifted };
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
  const connector = etkConnectorShown(operation, operation.connector).trim();
  const place = cut ? "" : [/^\d+$/.test(connector) ? str(operation.connector_article).trim() : connector,
    operation.side === "A" || operation.side === "B" ? `сторона ${endName(operation, str(operation.side))}` : ""].filter(Boolean).join(", ");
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

/** Короткая строка операции для оглавления листа: действие и предмет, без размеров и списков («Резка трубок ТУТ»,
 *  «Печать маркировки на трубке TP80E», «Монтаж терминалов в X1»). Из полной метки генератора убирается всё после « — »
 *  и « · », кавычечные надписи «…» и скобки, размеры («Ø 6 × 15 мм», «320 мм», «× 30») и висящие запятые. Полная метка
 *  остаётся в шапке операции и в подсказке строки; пустой остаток — прежняя метка. */
export function etkOpShortLabel(label: string): string {
  const full = label.replace(/\s+/g, " ").trim();
  const head = full.split(/\s[—–-]\s|\s·\s/)[0] ?? full;
  return (head.includes(";") ? listLabel(head) : cleanLabel(head)) || full;
}

/** Метка-перечень («Надеть трубки: маркировка «A»; маркировка «B»; ТУТ 1,0/0,5мм, черная на жгут»): куски через «;» чистятся
 *  по одному, одинаковые считаются («маркировка ×2»), у куска с размером трубки остаётся «ТУТ 1,0/0,5 мм» без цвета и «на жгут». */
function listLabel(head: string): string {
  const at = head.indexOf(":"), prefix = at >= 0 ? head.slice(0, at + 1) : "", items = (at >= 0 ? head.slice(at + 1) : head).split(";");
  const counts = new Map<string, number>();
  items.forEach((item) => {
    const bare = item.replace(/«[^»]*»/g, " ").replace(/\s+/g, " ").trim();
    const size = /^(.*?\d[\d.,]*\s*\/\s*\d[\d.,]*)\s*(мм)?(?![\p{L}])/iu.exec(bare);
    const clean = size ? `${size[1].replace(/\s*\/\s*/, "/")} мм` : cleanLabel(bare);
    if (clean) counts.set(clean, (counts.get(clean) ?? 0) + 1);
  });
  const body = [...counts].map(([name, n]) => (n > 1 ? `${name} ×${n}` : name)).join(", ");
  return body ? `${prefix} ${body}`.trim() : "";
}

/** Убрать из куска метки кавычечные надписи, скобки, размеры и висящие запятые. */
/** Типоразмер трубки «16/8мм», «2,4/0,8 мм» — имя материала, а не длина: остаётся в короткой строке целиком (без него «ТУТ 16/ , черное»). */
const TUBE_SIZE = /\d[\d.,]*\s*\/\s*\d[\d.,]*(?:\s*мм(?![\p{L}]))?/giu;

function cleanLabel(part: string): string {
  const sizes: string[] = [];
  const kept = part.replace(TUBE_SIZE, (size) => `\u0000${sizes.push(size) - 1}\u0000`);
  return stripLabel(kept).replace(/\u0000(\d+)\u0000/g, (_, at: string) => sizes[Number(at)]);
}

/** Висящий предлог после снятых размеров снимается только строчный: заглавная «В» в конце — буква конца
 *  («Резка с обжимом А и В»), не предлог; без учёта регистра строка оглавления выходила «Резка с обжимом А и» (ETK-MACHINE). */
function stripLabel(part: string): string {
  return part.replace(/«[^»]*»/g, " ").replace(/\([^)]*\)/g, " ")
    .replace(/Ø\s*\d[\d.,]*(?:\s*[×xх]\s*\d[\d.,]*)?(?:\s*мм)?/gi, " ")
    .replace(/\d[\d.,]*\s*(?:[×xх]\s*\d[\d.,]*\s*)?(?:мм²?|м|см)(?![\p{L}])/giu, " ")
    .replace(/[×]\s*\d[\d.,]*/g, " ")
    .replace(/\s+/g, " ").replace(/(?:\s*[,;:])+\s*$/, "").replace(/\s+(?:на|в|к|для|и|из)\s*$/, "").trim();
}

const OBJECT_MAX = 44;
/** Предмет полной метки — то, чем она отличается от соседей: часть после первого « — » до « · » («Резка с разделкой — X3, X4 · 320 мм»
 *  → «X3, X4»), без размеров и длинных списков (не длиннее 44 знаков, дальше «…»). Предмета нет — пусто. */
export function etkLabelObject(label: string): string {
  const parts = label.replace(/\s+/g, " ").trim().split(/\s[—–-]\s/);
  if (parts.length < 2) return "";
  const text = cleanLabel(parts.slice(1).join(" — ").split(/\s·\s/)[0] ?? "");
  return text.length > OBJECT_MAX ? `${text.slice(0, OBJECT_MAX - 1).trimEnd()}…` : text;
}

/** Короткие строки оглавления одной карты: у операций, чьи короткие строки совпали («Резка с разделкой» ×4), остаётся различающий
 *  предмет полной метки — разъём, ветвь, провод («Резка с разделкой — X1»); одна операция с такой строкой — без добавки. */
export function etkOpShortLabels(labels: string[]): string[] {
  const shorts = labels.map(etkOpShortLabel);
  return shorts.map((short, at) => {
    if (shorts.filter((other) => other === short).length < 2) return short;
    const object = etkLabelObject(labels[at]);
    return object ? `${short} — ${object}` : short;
  });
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
  // Последняя операция ПФ — с наибольшим номером в ЭТК, а не последняя в списке блока.
  if (!route || !block || Math.max(...block.ops) !== position) return null;
  const levels = etkRouteLevels(route);
  const counted = list(operation.result).filter((row) => /^\d+(?:[.,]\d+)?$/.test(str(row.norm).trim()));
  const units = new Set(counted.map((row) => unitLabel(str(row.unit) || "шт")));
  let qty: number | null = null, unit = "шт";
  if (counted.length && units.size === 1) {
    qty = Math.round(counted.reduce((sum, row) => sum + num(row.norm), 0) * 1000) / 1000;
    unit = [...units][0];
  } else {
    // Тираж — как у сборщика (`_document_batch`): partQty конфигурации, иначе part_quantity комплекта; нет обоих — не
    // выдумывается. etkPfNeed умножает его на «×N на изделие» стрелок до изделия.
    const batch = num(obj(etk?.build_config).partQty) || num(obj(etk?.kit).part_quantity);
    const need = batch > 0 ? etkPfNeed(route, batch).get(block.key) ?? 0 : 0;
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
