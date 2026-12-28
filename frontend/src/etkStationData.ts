import { normMark } from "./crimpContact";
import { ETK_CHECK_HEIGHT, ETK_EMPTY_CAVITY, ETK_NOT_SET, crimpText, etkCardMeasures, etkCrimpEnds, etkEmptyCavities, etkParams, etkSolderEnd, etkSolderPinout, type EtkParam } from "./etkDraw";
import { etkPfPinRows, type EtkDocOperation, type EtkPinRow } from "./etkDocOps";
import { etkMarkRows, etkTimeRows, solderMode } from "./etkOperation";
import { etkBenchText, etkCutLengthText, etkOpKind, etkSplitTolerance, type EtkCheckRow } from "./etkSheetModel";
import { exactSecondsText, minutesText, secondsText } from "./durationText";
import { etkRouteLevels, etkRouteOf } from "./etkRoute";
import { etkStripKind } from "./etkStrip";
import { stripTolerance } from "./etkStripTolerance";
import { countLabel, formatNumber, formatQty, unitLabel } from "./format";
import { etkConnectorText, etkEndName, etkOperationEndpoint, etkTwinArticles } from "./etkEndpoint";
import { etkSolderLayoutKnown, etkSolderListOnly } from "./etkFigSolder";
import { etkBothEnds, etkConnectorShown, etkEndLetter, etkSideShown } from "./etkEndLetter";

/* Данные операции «У станка» без разметки: числа этого изделия, присоединения, время, оборудование, «Взять». Их читают
   экран (EtkOperationStation.tsx) и печать листа операции (etkPrintStation.ts) — правила в одном месте. */

export type Row = Record<string, unknown>;

export function obj(value: unknown): Row {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Row : {};
}

export function list(value: unknown): Row[] {
  return Array.isArray(value) ? value.filter((item) => item && typeof item === "object") as Row[] : [];
}

export const str = (value: unknown) => (value == null ? "" : String(value));

/** Пробел в карте — так и называется; это пробел технолога, а не «не задано — проверить». */
export const ETK_GAP = "нет в карте";


export type ValueKind = "ok" | "gap" | "typical";
export type NumberRow = { what: string; where: string; value: string; kind: ValueKind; calc: boolean };

const PLACEHOLDER = /^(?:—|-|нет в карте|не задано|по КД)$/i;

/** Значение параметра для таблицы чисел: пусто, «—», «нет в карте», «по КД» — пробел карты; «(типовое)» — значение ERP вместо карты. */
export function numberValue(value: string): { value: string; kind: ValueKind } {
  const text = value.trim();
  if (!text || PLACEHOLDER.test(text) || /^(?:не задано|нет в карте)\s+\S+$/i.test(text) || (text.includes(ETK_NOT_SET) && !/\d/.test(text.replace(ETK_NOT_SET, "")))) {
    return { value: ETK_GAP, kind: "gap" };
  }
  if (/\((?:типовое|по умолчанию)\)/.test(text)) return { value: text.replace(/\s*\((?:типовое|по умолчанию)\)/g, "").trim(), kind: "typical" };
  return { value: text, kind: "ok" };
}

/** Конец строки чисел ключом: «A», «B», оба — «AB», общее для операции — "". Буква — только в подписи (`etkEndsLabel`). */
type EndKey = "" | "A" | "B" | "AB";
/** Строка чисел с концом ключом и остатком подписи (сечение, провод); `where` — подпись, как её видит монтажник. */
type EndRow = NumberRow & { end: EndKey; sub: string };

/** Подпись конца в таблице чисел и в чипах: «А», «В» (документ с `endLetters` — «Б»), оба — «А и В» / «А и Б». */
function etkEndsLabel(source: unknown, end: EndKey): string {
  return end === "AB" ? etkBothEnds(source) : end ? etkEndLetter(source, end) : "";
}

const placed = (source: unknown, end: EndKey, sub: string) => [etkEndsLabel(source, end), sub].filter(Boolean).join(", ");
const shared = (item: NumberRow): EndRow => ({ ...item, end: "", sub: item.where });
const bare = ({ what, where, value, kind, calc }: EndRow): NumberRow => ({ what, where, value, kind, calc });

/** «0,5 мм²: 0,9 мм; 0,2 мм²: нет в карте» → строка на сечение; одно значение — одна строка. */
function expand(param: EtkParam, end: EndKey, source: unknown): EndRow[] {
  const [label, value, rows] = param;
  const parts: Array<[string, string]> = rows?.length ? rows : [["", value]];
  return parts.map(([sub, line]) => {
    const own = numberValue(line);
    return { what: label, where: placed(source, end, sub), ...own, calc: /\((?:расчётная|по сумме сечений)/.test(own.value), end, sub };
  });
}

/** Числа по проводам партии (диаметры по марке, etkParams `rows`): таблица «провод × величина»; провода с одинаковыми
 *  числами — одной строкой («ПВАМ 0,35 оранжевый, белый, красный»). */
export type NumberMatrix = { columns: string[]; rows: Array<{ name: string; values: Array<{ value: string; kind: ValueKind }> }> };

export type StationNumbers = { rows: NumberRow[]; matrix: NumberMatrix | null };

/** Подпись параметра у станка: «Длина по КД» — это длина реза. */
const LABELS: Record<string, string> = { "Длина по КД": "Длина реза" };

/** Имена с общим началом до последнего слова — начало один раз: «ПВАМ 0,35 белый», «ПВАМ 0,35 красный» → «ПВАМ 0,35 белый, красный». */
function joinNames(names: string[]): string {
  if (names.length < 2) return names[0] ?? "";
  const head = (name: string) => name.replace(/\s+\S+$/, "");
  const first = head(names[0]);
  if (first && first !== names[0] && names.every((name) => head(name) === first)) {
    return `${first} ${names.map((name) => name.slice(first.length).trim()).join(", ")}`;
  }
  return names.join(", ");
}

const CUT_LABELS = new Set(["Длина по КД", "Длина реза", "Допуск реза"]);
const WIRE_LABELS = new Set(["Внешний диаметр", "Диаметр жилы", "Сечение жилы"]);
/** Жало и температура пайки — строкой режима пайки (SolderLine), с пометкой «типовое» там, где их нет в карте. */
const SOLDER_LABELS = new Set(["Ванна", "Жало", "Температура"]);

const row = (what: string, value: string, where = ""): NumberRow => {
  const own = numberValue(value);
  return { what, where, ...own, calc: false };
};

/** Монтаж в колодку: колодка и сколько контактов — раскладку несут рисунок и таблица присоединений. */
function insertNumbers(operation: Row): StationNumbers {
  const connector = etkConnectorShown(operation, operation.connector).trim();
  const housing = str(operation.connector_article).trim() || (/^\d+$/.test(connector) ? "" : connector);
  const pins = etkPfPinRows([operation as EtkDocOperation]).length;
  return { rows: [row("Колодка", housing), ...(pins ? [row("Контактов", String(pins))] : [])], matrix: null };
}

/** Маркировка: надпись, где и сколько. */
function markNumbers(operation: Row): StationNumbers {
  return {
    rows: etkMarkRows(operation).filter((mark) => str(mark.text).trim()).map((mark) => {
      const length = str(mark.length).trim(), qty = str(mark.qty).trim();
      const value = [str(mark.place).trim(), length ? `длина ${length} мм` : "", str(mark.material).trim(), qty ? `${qty} шт на изделие` : ""].filter(Boolean).join(", ");
      return row(`«${str(mark.text).trim()}»`, value, str(mark.target).trim());
    }),
    matrix: null,
  };
}

/** Строки концов А и В (ключи «A» и «B»): одинаковое (величина, сечение, значение и его вид — карта, пробел, типовое) — одной
 *  строкой «А и В»; значение карты и типовое с одним текстом — разные строки, пометка «типовое» не теряется и не переходит на
 *  число карты. */
function mergeEnds(a: EndRow[], b: EndRow[], source: unknown): EndRow[] {
  const out: EndRow[] = [];
  const key = (row: EndRow) => `${row.what}\n${row.sub}\n${row.kind}\n${row.value}`;
  const inB = new Map(b.map((row) => [key(row), row]));
  const used = new Set<EndRow>();
  a.forEach((row) => {
    const twin = inB.get(key(row));
    if (twin && !used.has(twin)) {
      used.add(twin);
      out.push({ ...row, end: "AB", where: placed(source, "AB", row.sub) });
    } else out.push(row);
  });
  b.filter((row) => !used.has(row)).forEach((row) => out.push(row));
  return out;
}

/** То же по готовым подписям: строки конца А и конца В документа `source` (подпись начинается буквой конца). */
export function etkMergeEnds(a: NumberRow[], b: NumberRow[], source?: unknown): NumberRow[] {
  const keyed = (rows: NumberRow[], end: "A" | "B") => rows.map((row): EndRow => {
    const letter = etkEndLetter(source, end);
    return { ...row, end, sub: row.where.replace(new RegExp(`^${letter}(, )?`), "") };
  });
  return mergeEnds(keyed(a, "A"), keyed(b, "B"), source).map(bare);
}

const degrees = (value: number) => String(value).replace(".", ",");

/** Температура усадки одной строкой без источника («90…120 °C»; источник — в «Оснастке»): числа нет или паспорт требует проверки —
 *  пусто. */
function shrinkRange(value: unknown): string {
  const temperature = obj(value), low = temperature.lower_c, high = temperature.upper_c, own = temperature.characteristic_c;
  const finite = (item: unknown): item is number => typeof item === "number" && Number.isFinite(item);
  if (temperature.needs_review || (!finite(low) && !finite(high))) return "";
  const range = finite(low) && finite(high) ? (low === high ? degrees(low) : `${degrees(low)}…${degrees(high)}`)
    : finite(low) ? `не ниже ${degrees(low)}` : `не выше ${degrees(high as number)}`;
  return `${range} °C${finite(own) ? ` (по характеристикам ${degrees(own)} °C)` : ""}`;
}

/** Усадка: какую трубку взять и на какой температуре греть — из требования, замороженного в операции (`shrinkRequirements`),
 *  не из сегодняшнего справочника. Несколько трубок — температура на каждую, трубка в «Где». Требования в документе нет (прежние
 *  карты, трубка ПВХ) — строк нет. */
function shrinkRows(operation: Row): EndRow[] {
  const fields = obj(operation.fields), requirements = list(fields.shrinkRequirements);
  return requirements.flatMap((requirement) => {
    const material = obj(requirement.material), tube = str(material.article).trim() || str(material.name).trim();
    const candidates = list(requirement.candidates);
    const found = (candidates.length ? candidates.map((item) => item.temperature) : [requirement.temperature]).map(shrinkRange);
    const known = requirement.status === "missing" ? "" : [...new Set(found.filter(Boolean))].join("; ");
    const check = requirement.status !== "resolved" || found.includes("") || Boolean(fields.shrinkReview);
    const temperature = known && check ? `${known} — проверить` : known;
    return requirements.length > 1 ? [shared(row("Температура усадки", temperature, tube))]
      : [shared(row("Трубка", tube)), shared(row("Температура усадки", temperature))];
  });
}

/** Распиновка пайки на разъём, когда в самой операции контакты названы не все: записанные в документе («V», «GND») —
 *  значением, провода без контакта — пробелом (не все — они в «Где»). Всё названо в операции или контактов не ждут — строк нет. */
function pinoutRows(operation: Row): EndRow[] {
  const state = etkSolderPinout(operation);
  if (!state) return [];
  const end = etkSolderEnd(operation);
  const at = (sub: string, value: string, kind: ValueKind): EndRow => ({ what: "Распиновка", where: placed(operation, end, sub), value, kind, calc: false, end, sub });
  return [...(state.recorded ? [at("", state.recorded, "ok")] : []),
    ...(state.missing.length ? [at(state.all ? "" : state.missing.join(", "), ETK_GAP, "gap")] : [])];
}

/** Строки, которых нет в параметрах операции (etkParams), — для печати комплекта, теми же словами, что на экране: распиновка
 *  пайки у своего конца и трубка усадки. Температура усадки там уже стоит в «Оснастке». */
export function etkKitRows(operation: Row): Array<{ what: string; value: string; end: "" | "A" | "B" }> {
  const shrink = shrinkRows(operation), single = shrink.filter((item) => item.what === "Трубка");
  const tubes = single.length ? single.map((item) => item.value) : shrink.map((item) => item.where || ETK_GAP);
  return [...pinoutRows(operation).map((item) => ({ what: item.what, value: item.kind === "gap" && item.sub ? `${item.value}: ${item.sub}` : item.value, end: etkSolderEnd(operation) })),
    ...(tubes.length ? [{ what: "Трубка", value: tubes.join(", "), end: "" as const }] : [])];
}

/** Числа этой операции — только то, что нужно для неё (координатор 11.12): резка — длины с допуском у каждой и диаметры;
 *  обжим — контакт, аппликатор, высота, отрыв, зачистка, сечение и диаметры; разделка и лужение — по концам; свивка — шаг
 *  и пары; монтаж в колодку — колодка и число контактов; маркировка — надпись, место, количество; прочие — что даёт
 *  etkParams, без длин реза, если операция не режет. «Время» — в заголовок, режим пайки — своей строкой; одинаковое на
 *  концах А и В — одной строкой «А и В», числа по проводам — отдельной таблицей. */
/** Подпись конца в таблице «Числа этого изделия» и в чипах шапки — одна функция, чтобы чип и строка таблицы называли конец
 *  одинаково: `etkEndLetter` документа (`source` — операция; с `endLetters` — «А/Б», прежние — «А/В»). */
export function etkNumbersEnd(end: string, source?: unknown): string {
  return etkEndLetter(source, end === "B" ? "B" : "A");
}

export function etkStationNumbers(operation: Row): StationNumbers {
  const { rows, matrix } = stationRows(operation);
  return { rows: rows.map(bare), matrix };
}

function stationRows(operation: Row): { rows: EndRow[]; matrix: NumberMatrix | null } {
  const kind = etkOpKind(operation), type = str(operation.type);
  const plainRows = ({ rows, matrix }: StationNumbers) => ({ rows: rows.map(shared), matrix });
  // Усадка — и своей операцией, и меткой на термоусадке: трубка и температура строками после остальных чисел.
  const shrink = shrinkRows(operation);
  const withShrink = (own: { rows: EndRow[]; matrix: NumberMatrix | null }) => ({ rows: [...own.rows, ...shrink], matrix: own.matrix });
  if (kind === "insert") return plainRows(insertNumbers(operation));
  if (kind === "mark") return withShrink(plainRows(markNumbers(operation)));
  const cuts = kind === "cut" || /^(?:cut|coaxCut)/i.test(type);
  const wires = kind === "cut" || kind === "crimp" || !kind;
  const params = etkParams(operation);
  const keep = (item: EtkParam) => !SOLDER_LABELS.has(item[0]) && item[0] !== "Время" && (cuts || !CUT_LABELS.has(item[0]))
    && (wires || !WIRE_LABELS.has(item[0])) && (kind !== "twist" || item[0] === "Шаг свивки" || item[0] === "Пар");
  // Длина реза — с допуском у каждой длины (модель листа); отдельная строка «Допуск реза» её тогда не повторяет.
  const lengthText = cuts ? etkCutLengthText(obj(operation.fields)) : "";
  const withTolerance = /±|допуск|\(/.test(lengthText);
  const relabel = (item: EtkParam, end: "A" | "B" = "A"): EtkParam => {
    // Длина разделки — под своим именем (etkStrip.ts): у кабеля резка снимает оболочку, а не изоляцию жилы.
    const jacket = item[0] === "Зачистка" && etkStripKind(operation) !== "wire" && !etkCrimpEnds(obj(operation.fields)).some((entry) => entry.strip?.trim());
    if (jacket) return ["Разделка оболочки", item[1], item[2]];
    if (item[0] === "Зачистка" || item[0] === "Зачистка жил") return [item[0], stripTolerance(operation, end, item[1]), item[2]?.map(([sub, value]) => [sub, stripTolerance(operation, end, value)])];
    const label = LABELS[item[0]] ?? item[0];
    return label === "Длина реза" && lengthText && !item[2]?.length ? [label, lengthText] : [label, item[1], item[2]];
  };
  const sides = params.sides.map((side) => ({ rows: side.items.filter(keep).map((item) => relabel(item, side.end)).flatMap((item) => expand(item, side.end, operation)) }));
  // Пайка без контактов в операции — первой строкой и чипом: рисунок с красной строкой у станка стоит ниже шагов.
  const out: EndRow[] = pinoutRows(operation);
  if (sides.length === 2) out.push(...mergeEnds(sides[0].rows, sides[1].rows, operation));
  else sides.forEach((side) => out.push(...side.rows));
  // Обжим без длины зачистки в карте: она нужна у станка — пробелом карты, а не пропуском строки.
  if (kind === "crimp" && !out.some((item) => item.what === "Зачистка")) {
    const ends = [...new Set(etkCrimpEnds(obj(operation.fields)).flatMap((entry) => entry.ends))].sort().map((end): "A" | "B" => (end === "B" ? "B" : "A"));
    const end: EndKey | null = ends.length === 1 ? ends[0] : ends.join() === "A,B" ? "AB" : null;
    if (end) out.push({ ...row("Зачистка", "", etkEndsLabel(operation, end)), end, sub: "" });
    else if (ends.length) out.push(shared(row("Зачистка", "", ends.map((key) => etkEndLetter(operation, key)).join(" и "))));
  }
  const common = params.common.filter(keep).filter((item) => !(withTolerance && item[0] === "Допуск реза")).map((item) => relabel(item));
  const perWire = common.filter((item) => item[2]?.length);
  common.filter((item) => !item[2]?.length).forEach((item) => out.push(...expand(item, "", operation)));
  let matrix: NumberMatrix | null = null;
  if (perWire.length) {
    const names = [...new Set(perWire.flatMap((item) => (item[2] ?? []).map(([sub]) => sub)))];
    const groups = new Map<string, { names: string[]; values: Array<{ value: string; kind: ValueKind }> }>();
    names.forEach((name) => {
      const values = perWire.map((item) => {
        const found = (item[2] ?? []).find(([sub]) => sub === name);
        const own = numberValue(found ? found[1] : "");
        return { value: own.value, kind: own.kind };
      });
      const id = values.map((value) => `${value.kind}:${value.value}`).join("\n");
      const group = groups.get(id) ?? { names: [], values };
      group.names.push(name);
      groups.set(id, group);
    });
    matrix = { columns: perWire.map((item) => item[0]), rows: [...groups.values()].map((group) => ({ name: joinNames(group.names), values: group.values })) };
  }
  // Высоту обжима, которую карта не измеряет («…измерить невозможно») и числа которой нет, не показывают: это не пробел карты.
  const dropHeight = kind === "crimp" && !etkCardMeasures(operation, ETK_CHECK_HEIGHT);
  return withShrink({ rows: dropHeight ? out.filter((item) => !(item.what === "Высота обжима" && item.kind === "gap")) : out, matrix });
}

/** Время операции для заголовка: на штуку и подготовка из `times`, на партию — сумма расчётного времени.
 *  `exact` (экран листа) — секунды до 10 с с десятой («3,5 с») и подписи резки без `each_label` / `batch_label` — «на отрез» и
 *  «на партию (по скорости станка)», как у новых листов. Без `exact` (печать выданного листа) — как было: числа и слова не меняются. */
export function etkStationTime(operation: Row, { exact = false }: { exact?: boolean } = {}): { text: string; missing: boolean } {
  const times = obj(operation.times);
  const seconds = exact ? exactSecondsText : secondsText;
  const each = seconds(str(times.operation_seconds)), setup = secondsText(str(times.setup_seconds));
  const rows = etkTimeRows(operation);
  const batch = rows.length && rows.every((row) => row.norm.trim())
    ? minutesText(rows.reduce((sum, row) => sum + (Number(row.norm.replace(",", ".")) || 0), 0)) : "";
  // Резка (правила 5): «на отрез» — норма БД.ОП, «на партию» — по скорости станка; подписи сборщик пишет в `times`, у прежних листов их нет.
  const cut = exact && (etkOpKind(operation) === "cut" || /^(?:cut|coaxCut)/i.test(str(operation.type)));
  const eachLabel = str(times.each_label).trim() || (cut ? "на отрез" : "на шт."), batchLabel = str(times.batch_label).trim() || (cut ? "на партию (по скорости станка)" : "на партию");
  const parts = [each ? `${each} ${eachLabel}` : "", setup ? `подготовка ${setup}` : "", batch ? `${batchLabel} ${batch}` : ""].filter(Boolean);
  return { text: parts.join(" · "), missing: !parts.length };
}

/** Оборудование и аппликаторы операции одной строкой — видны без раскрытия «Оснастки»; аппликатор нужен (обжим), а его
 *  в карте нет — так и сказано. */
export function equipmentLine(operation: Row): Array<{ name: string; inventory: string; gap?: boolean }> {
  const tooling = list(obj(operation.card).tooling).filter((tool) => str(tool.section).trim() === "Оборудование" && str(tool.name).trim());
  const items: Array<{ name: string; inventory: string; gap?: boolean }> = tooling.map((tool) => ({ name: str(tool.name).trim().replace(/\s*\|\s*/g, " — "), inventory: str(tool.inventory_number).trim() }));
  return [...items, ...applicatorLines(operation)];
}

/** Аппликаторы операции из её полей обжима: «аппликатор A14»; обжим есть, а аппликатора в карте нет — `gap`. */
export function applicatorLines(operation: Row): Array<{ name: string; inventory: string; gap?: boolean }> {
  const fields = obj(operation.fields), entries = etkCrimpEnds(fields);
  const raw = [...entries.map((entry) => entry.applicator ?? ""), ...("applicator" in fields ? [str(fields.applicator)] : [])];
  const known = [...new Set(raw.map((value) => crimpText(value)).filter((value) => value && !value.includes(ETK_NOT_SET)))];
  if (!known.length && (entries.length || "applicator" in fields)) return [{ name: "аппликатор", inventory: "", gap: true }];
  return known.map((name) => ({ name: `аппликатор ${name}`, inventory: "" }));
}

/** «Взять: …» — что на входе одной строкой; длиннее `limit` знаков — только число позиций (таблица — в «Входе»). Печать листа
 *  берёт весь список: на бумаге места хватает. */
export function takeLine(operation: Row, limit = 110): string {
  const rows = [...list(operation.semis), ...list(operation.components)];
  if (!rows.length) return "";
  const parts = rows.map((row) => {
    const name = str(row.art || row.name).trim() || "—";
    const qty = str(row.norm).trim() ? formatQty(str(row.norm), str(row.unit)) : "";
    return qty ? `${name} — ${qty}` : name;
  });
  const line = parts.join("; ");
  return line.length <= limit ? line : countLabel(rows.length, ["позиция", "позиции", "позиций"]);
}

export type StationPinRow = EtkPinRow & { empty?: boolean; label?: string };

/** Присоединения у станка: гнёзда с проводом и — у корпуса с известным числом гнёзд — гнёзда без провода («пусто»), по номеру.
 *  Три и больше пустых гнезда подряд — одна строка «6–40» (`label`): у большого разъёма с парой проводов таблица не тонет в
 *  пустых строках. Только у монтажа контактов в колодку и пайки на разъём; число гнёзд неизвестно — только занятые. */
export function etkStationPins(operation: Row): StationPinRow[] {
  if (!(etkOpKind(operation) === "insert" || /^solder/i.test(str(operation.type)))) return [];
  const rows: StationPinRow[] = etkPfPinRows([operation as EtkDocOperation]);
  if (!rows.length) return rows;
  const connector = [etkConnectorText(operation) || str(operation.connector_article).trim(), etkSideShown(operation)].filter(Boolean).join(" · ");
  const empty: StationPinRow[] = [];
  const free = etkEmptyCavities(operation.housing, rows.map((row) => row.pin));
  for (let at = 0; at < free.length;) {
    let end = at;
    while (end + 1 < free.length && free[end + 1] === free[end] + 1) end += 1;
    const one = (pin: number, label?: string): StationPinRow => ({ connector, pin, wire: ETK_EMPTY_CAVITY, color: "", section: "", empty: true, ...(label ? { label } : {}) });
    if (end - at >= 2) empty.push(one(free[at], `${free[at]}–${free[end]}`));
    else for (let single = at; single <= end; single += 1) empty.push(one(free[single]));
    at = end + 1;
  }
  return [...rows, ...empty].sort((left, right) => left.pin - right.pin);
}

/** Пайка многих контактов без рисунка (etkSolderListOnly), а раскладки нет и в справочнике: над таблицей присоединений —
 *  «расположение контактов — по чертежу». Раскладка в справочнике есть — пометки нет: она была бы неправдой. */
export function etkSolderLayoutNote(operation: Row): string {
  return etkSolderListOnly(operation) && !etkSolderLayoutKnown(operation) ? "расположение контактов — по чертежу" : "";
}

/** У разъёма названа цепь хотя бы у одного гнезда — в «Присоединениях» есть колонка «Цепь» (без цепей её нет, как раньше). */
export function etkPinsHaveNets(rows: StationPinRow[]): boolean {
  return rows.some((row) => !row.empty && Boolean(row.net));
}

/** Все занятые гнёзда — жилы одного известного цвета и одного провода, цепей нет: таблица гнёзда не различает, и лист так и говорит. */
export function etkPinsSameCore(rows: StationPinRow[]): boolean {
  const used = rows.filter((row) => !row.empty);
  if (used.length < 2 || !used[0].color.trim() || etkPinsHaveNets(rows)) return false;
  const key = (row: StationPinRow) => `${row.wire.trim().toLowerCase()}|${row.color.trim().toLowerCase()}`;
  return used.every((row) => key(row) === key(used[0]));
}

export const ETK_SAME_CORE_NOTE = "жилы одного цвета — соответствие гнёздам по чертежу";

export type EtkPinLinkInfo = {
  /** Дальние концы гнезда строки, по одному в строке («\n»); при `ambiguous` — «X1:1 → X5:1» для каждого разъёма-кандидата. */
  link: (row: EtkPinRow) => string;
  /** Разъём операции не определён: несколько разъёмов с этим артикулом, а операция не говорит, какой её. */
  ambiguous: boolean;
};

/** Откуда → куда по таблице соединений документа для гнезда разъёма этой операции: показывается ДАЛЬНИЙ конец провода («X2:1» —
 *  обозначение и гнездо, «С1» — сросток, «свободный конец»); ближний конец не повторяется — строка и есть это гнездо. Разъём
 *  операции — физический (etkOperationEndpoint: `epId`, ключ генератора «А1», иначе единственный разъём с этим артикулом), а не
 *  любой с тем же артикулом: восемь одинаковых колодок не сливаются. Связи нет в таблице, но операция несёт свои (`fields.links`,
 *  сборщик пишет их по этому же разъёму) — берутся они. Разъём не определить — концы каждого кандидата со своим именем и
 *  `ambiguous`, без догадок. Два провода в одном гнезде (двойной обжим) — у каждой строки свой дальний конец; если по гнезду нельзя
 *  отличить провода, показаны все, каждый на своей строке. Без артикула колодки (ручные операции) и без связи — пусто. */
export function etkPinLinkInfo(document: Row | null | undefined, operation: Row, options: { topology?: boolean } = {}): EtkPinLinkInfo {
  const article = str(operation.connector_article).trim();
  const connections = list(obj(document).connections);
  const endpoint = etkOperationEndpoint(document, operation), twins = etkTwinArticles(document);
  const name = (end: Row) => etkEndName(end, twins, document);
  const own = list(obj(operation.fields).links);
  const norm = (text: unknown) => str(text).trim().toLocaleLowerCase("ru-RU").replace(/\s+/g, " ");
  // Провод связи назван — у гнезда берутся связи провода строки. Ни одна не совпала по названию (в строке — название поставщика
  // «Автомобильный провод ПВАМ…», в связи — «ПВАМ 0,35 красный»): если в гнезде у операции один провод и у разъёма одна связь — это
  // она; иначе (второй провод гнезда без связи) — пусто, чужой конец не подставляется.
  const perPin = new Map<number, number>();
  etkPfPinRows([operation as EtkDocOperation]).forEach((row) => perPin.set(row.pin, (perPin.get(row.pin) ?? 0) + 1));
  const byWire = <T extends Row>(items: T[], row: EtkPinRow) => {
    const name = norm(row.wire), named = items.filter((item) => norm(item.wire));
    if (!named.length) return items;
    const same = named.filter((item) => name && (norm(item.wire) === name || name.includes(norm(item.wire)) || norm(item.wire).includes(name)));
    return same.length || items.length !== 1 || perPin.get(row.pin) !== 1 ? same : items;
  };
  const join = (ends: string[]) => [...new Set(ends.filter(Boolean))].join("\n");
  if (connections.length && endpoint.how !== "none") {
    const at = (end: Row, pin: number) => str(end.pin) === String(pin) && endpoint.own(end);
    return {
      ambiguous: false,
      link: (row) => join(byWire(connections.filter((item) => at(obj(item.from), row.pin) || at(obj(item.to), row.pin)), row)
        .map((item) => name(at(obj(item.from), row.pin) ? obj(item.to) : obj(item.from)))),
    };
  }
  if (own.length) {
    return { ambiguous: false, link: (row) => join(byWire(own.filter((item) => str(item.pin) === String(row.pin)), row).map((item) => name(obj(item.peer)))) };
  }
  if (connections.length && article) {
    const at = (end: Row, pin: number) => str(end.pin) === String(pin) && endpoint.own(end);
    return {
      ambiguous: endpoint.ambiguous,
      link: (row) => join(byWire(connections.filter((item) => at(obj(item.from), row.pin) || at(obj(item.to), row.pin)), row).map((item) => {
        const mine = at(obj(item.from), row.pin) ? obj(item.from) : obj(item.to), far = name(mine === obj(item.from) ? obj(item.to) : obj(item.from));
        return endpoint.ambiguous ? `${endpoint.nameOf(mine)}:${row.pin} → ${far}` : far;
      })),
    };
  }
  // Карты, собранные генератором, таблицы соединений с гнёздами не несут: только рёбра схемы «узел → узел» с названиями проводов.
  const toward = options.topology && article ? etkTopologyTarget(document, operation) : () => "";
  return {
    ambiguous: Boolean(options.topology && article && etkTopologyAmbiguous(document, operation)),
    link: (row) => {
      const target = etkNodeShown(document, toward(row.wire));
      return target ? `${article}:${row.pin} → ${target}` : "";
    },
  };
}

/** Строка «Откуда → куда» гнезда (etkPinLinkInfo без признака неоднозначности) — для прежних вызовов. */
export function etkPinLinks(document: Row | null | undefined, operation: Row, options: { topology?: boolean } = {}): (row: EtkPinRow) => string {
  return etkPinLinkInfo(document, operation, options).link;
}

const ETK_TOPOLOGY_NORM = (text: unknown) => str(text).trim().toLocaleLowerCase("ru-RU").replace(/\s+/g, " ");

/** Узлы схемы документа, которые могут быть разъёмом этой операции: тот же артикул и сторона (узел без стороны годится). */
function topologyCandidates(document: Row | null | undefined, operation: Row): Row[] {
  const article = str(operation.connector_article).trim(), side = str(operation.side).trim();
  if (!article) return [];
  return list(obj(obj(document).topology).nodes).filter((node) => str(node.conn).trim() === article && (!side || !str(node.side).trim() || str(node.side).trim() === side));
}

/** Узел схемы людям: тот же артикул на стороне B сборщик различает в `id` хвостом « (В)» — в документе с `endLetters` буквой
 *  документа. Сам `id` не меняется: по нему идут рёбра. */
function etkNodeShown(document: Row | null | undefined, id: string): string {
  const node = list(obj(obj(document).topology).nodes).find((item) => str(item.id) === id);
  return node && id === `${str(node.conn)} (В)` ? `${str(node.conn)} (${etkEndLetter(document, "B")})` : id;
}

/** У разъёма операции в схеме несколько узлов-кандидатов (одинаковые колодки): какой из них её — неизвестно. */
export function etkTopologyAmbiguous(document: Row | null | undefined, operation: Row): boolean {
  return topologyCandidates(document, operation).length > 1;
}

/** Куда идёт провод от разъёма этой операции по схеме документа (`topology`): другой узел ребра, в котором назван этот провод.
 *  Рёбра несут только названия проводов, без гнёзд: показывается лишь узел («Сростки», «XT30U-F.G.Y»), и только если провод с
 *  таким названием уходит от этого разъёма в одно ребро — иначе неясно, какой из одноимённых проводов куда. Узлов с артикулом
 *  и стороной операции несколько (одинаковые колодки) — пусто: какой из них её, схема не говорит, догадок нет. */
export function etkTopologyTarget(document: Row | null | undefined, operation: Row): (wire: string) => string {
  const candidates = topologyCandidates(document, operation);
  if (candidates.length !== 1) return () => "";
  const edges = list(obj(obj(document).topology).edges);
  const id = str(candidates[0].id), norm = ETK_TOPOLOGY_NORM;
  const touching = edges.filter((edge) => str(edge.from) === id || str(edge.to) === id);
  return (wire) => {
    const name = norm(wire);
    const hits = name ? touching.filter((edge) => (Array.isArray(edge.wires) ? edge.wires : []).some((item) => norm(item) === name)) : [];
    if (hits.length !== 1) return "";
    return str(hits[0].from) === id ? str(hits[0].to) : str(hits[0].from);
  };
}

/** Артикул контакта, которым обжаты все провода этого разъёма, — когда он один: из операции обжима, которая отдаёт полуфабрикат
 *  на вход (`semis[].source` «операция 21»), иначе из названий полуфабрикатов («…, обжатый терминал 173681-1»). */
export function etkContactArticle(document: Row | null | undefined, operation: Row): string {
  const operations = list(obj(document).operations);
  const found = new Set<string>();
  for (const semi of list(operation.semis)) {
    const from = str(semi.source).match(/операци\S*\s+(\d+)/i);
    const source = from ? operations.find((item) => Number(item.position) === Number(from[1])) ?? operations[Number(from[1]) - 1] : undefined;
    const art = source && /^prsTerm/i.test(str(source.type)) ? str(list(source.components)[0]?.art).trim() : "";
    const named = str(semi.name).match(/обжатый терминал\s+(\S+)/i)?.[1]?.replace(/[.,;]$/, "") ?? "";
    if (art || named) found.add(art || named);
    else return "";
  }
  return found.size === 1 ? [...found][0] : "";
}

/** Допуск шага и ссылка на норму для листа: число (жирно), ссылка по-цеховому; пусто — нечего показывать. */
export function etkStepTolerance(text: string): { tolerance: string; bench: string; warn: boolean } | null {
  const split = etkSplitTolerance(text);
  const bench = etkBenchText(split.reference);
  if (!split.tolerance && !bench) return null;
  return { tolerance: split.tolerance, bench, warn: /не задан/i.test(text) };
}

/** Величины, которые проверка измеряет (etkCheckRows QUANTITIES). */
const MEASURED_WHAT = /^(?:Длина реза|Длина отрезка|Длина и положение|Зачистка|Лужение|Высота обжима|Отрыв|Снятие оболочки кон|(?:Оболочка|Оплётка|Диэлектрик) \(L)/;

/** Норма строки проверки как её видят у станка: измеряемая — как есть; ссылка — по-цеховому; величину проверяют, а числа в
 *  карте нет — пробел технолога («нет в карте»); «не задано» — предупреждение. */
export function etkCheckNorm(row: EtkCheckRow): { text: string; gap: boolean; warn: boolean } {
  // Шаг-повтор: пробелы названы поимённо (`gaps`) рядом с числами.
  if (row.gaps?.length) return { text: row.norm, gap: false, warn: false };
  let norm = row.measured ? row.norm : etkBenchText(row.norm);
  // Усилие отрыва — минимум: одно голое число с «Н» читается «≥ N Н», как в «Числах этого изделия» (диапазон и «не менее» — как есть).
  if (/^Отрыв/.test(row.what) && /^\d+(?:[.,]\d+)?\s*Н$/.test(norm.trim())) norm = `≥ ${norm.trim()}`;
  const gap = !norm && MEASURED_WHAT.test(row.what);
  return { text: gap ? ETK_GAP : norm, gap, warn: !gap && norm.includes(ETK_NOT_SET) };
}

/** Допуск температуры в шагах карты («(+/-) 10 °C», «±5 °C»), как его ищет solderMode; нет — solderMode подставляет свой. */
const OWN_SOLDER_TOLERANCE = /(?:\(\+\/-\)|±|\+\/-)\s*\d+\s*°/;

export type SolderPart = { label: string; value: string; typical: boolean };

/** Режим пайки у станка: жало (не у ванны), температура и допуск; значение ERP вместо карты — «типовое», и допуск тоже. */
export function etkSolderParts(operation: Row): { parts: SolderPart[]; bath: boolean } | null {
  const mode = solderMode(operation);
  if (!mode) return null;
  const ownTolerance = list(obj(operation.card).steps).some((step) => OWN_SOLDER_TOLERANCE.test(str(step.tolerance)));
  const bath = mode.method === "bath";
  const parts: SolderPart[] = [];
  if (!bath) parts.push({ label: "Жало", value: mode.tip, typical: mode.tipAssumed });
  parts.push({ label: bath ? "Температура ванны" : mode.method === "induction" ? "Нагрев" : "Температура жала", value: mode.temperature, typical: mode.temperatureAssumed });
  if (mode.tolerance) parts.push({ label: "Допуск", value: mode.tolerance, typical: mode.temperatureAssumed || !ownTolerance });
  return { parts, bath };
}

/** «ПФ 1.2 · Нарезанные провода» — ПФ схемы документа, в который входит операция; схемы нет — пусто. */
export function etkOperationPf(document: Row | null | undefined, operation: Row, number: number): string {
  const route = etkRouteOf(document);
  const position = Math.round(Number(operation.position) || number);
  const block = route?.blocks.find((item) => item.ops.includes(position));
  return block && route ? `ПФ ${etkRouteLevels(route).get(block.key)?.label ?? ""} · ${block.name.trim()}` : "";
}

/* ── Числа операции в шапке «У станка» (ETK-MACHINE, 22.12.2026) ─────────────────────────────────────────────────── */

/** Чип шапки: подпись мелко, значение крупно. `gap` — величины, без которой операцию не сделать, в карте нет (чип опасности);
 *  `typical` — значение ERP вместо карты; `calc` — норма не из таблицы производителя, `mark` — её слово: «расчётная», «по сумме
 *  сечений» (полный текст с пометкой — в `title` и в таблице). */
export type HeadChip = { label: string; value: string; typical: boolean; calc: boolean; mark?: string; gap: boolean; title: string };
/** Чипы одного конца: `end` — подпись конца, как в таблице чисел («А», «В», «А и В»; с `endLetters` — «Б», «А и Б»); общие для
 *  операции — "". */
export type HeadChipGroup = { end: string; chips: HeadChip[] };

// То, ради чего монтажник подошёл к листу. Подписи — как в таблице «Числа этого изделия», строчными; диаметры провода и
// терминал остаются в таблице и в шагах.
const HEAD_LABELS: Record<string, string> = {
  "Распиновка": "распиновка", "Аппликатор": "аппликатор", "Высота обжима": "высота обжима", "Отрыв": "отрыв", "Зачистка": "зачистка",
  "Зачистка жил": "зачистка жил", "Разделка оболочки": "разделка оболочки", "Оболочка (L3)": "оболочка L3",
  "Оплётка (L2)": "оплётка L2", "Диэлектрик (L1)": "диэлектрик L1", "Длина реза": "длина реза", "Разъём": "разъём",
  "Шаг свивки": "шаг свивки", "Трубка": "трубка", "Температура усадки": "температура усадки",
};
/** Без этих величин операцию не сделать: нет в карте — чип опасности «… — нет в карте», а не пустое место. Таблица чисел
 *  выводит их только операциям, которые их требуют (обжим — высоту, отрыв, зачистку; резка — длину; усадка — трубку и
 *  температуру; пайка на разъём без контактов — распиновку). */
const HEAD_REQUIRED = new Set(["Высота обжима", "Отрыв", "Зачистка", "Зачистка жил", "Длина реза", "Трубка", "Температура усадки", "Распиновка"]);
const END_KEYS: Record<EndKey, Array<"A" | "B">> = { "": [], A: ["A"], B: ["B"], AB: ["A", "B"] };

/** Сколько операция сдаёт на партию по «Результату» одной единицы: одна строка — «500», несколько равных — «3 провода × 500»;
 *  нормы разные, их нет или единицы разные — пусто (смотреть «Результат»). */
export function etkResultQty(operation: Row): { unit: string; value: string } | null {
  const counted = list(operation.result).filter((row) => /^\d+(?:[.,]\d+)?$/.test(str(row.norm).trim()));
  const units = new Set(counted.map((row) => unitLabel(str(row.unit) || "шт").toLowerCase().replace(/\.$/, "")));
  const norms = new Set(counted.map((row) => Number(str(row.norm).trim().replace(",", "."))));
  if (!counted.length || units.size !== 1 || norms.size !== 1) return null;
  const norm = [...norms][0];
  if (!(norm > 0)) return null;
  const value = formatNumber(norm);
  // Несколько равных строк — сколько чего: у резки и обжима строки «Результата» — провода партии («3 провода × 500»).
  const wires = /^(?:cut|crimp)$/.test(etkOpKind(operation) ?? "") || /^cutWire/.test(str(operation.type));
  const what = countLabel(counted.length, wires ? ["провод", "провода", "проводов"] : ["позиция", "позиции", "позиций"]);
  return { unit: [...units][0], value: counted.length > 1 ? `${what} × ${value}` : value };
}

/** Числа этой операции для шапки «У станка» — из тех же строк, что таблица «Числа этого изделия» (`etkStationNumbers`, подпись
 *  конца — `etkNumbersEnd`), режим пайки (`etkSolderParts`, конец — `etkSolderEnd`, как в таблице) и «Результат». Нового не
 *  считают. Где числа не развести надёжно (две зачистки на одном конце), чипа нет — число остаётся в таблице. */
export function etkHeadChips(operation: Row): HeadChipGroup[] {
  // Группы — по ключу конца («A», «B», «AB», общие — ""); буква — только в подписи группы на выходе.
  const groups = new Map<EndKey, HeadChip[]>(), both = new Set<HeadChip>();
  const put = (end: EndKey, chip: HeadChip) => { if (!groups.has(end)) groups.set(end, []); groups.get(end)!.push(chip); };
  // Одинаковое на обоих концах («А и В») — в чипы каждого конца на своём месте: монтажник читает конец целиком.
  const add = (end: EndKey, chip: HeadChip) => {
    if (end !== "AB") return put(end, chip);
    both.add(chip);
    put("A", chip);
    put("B", chip);
  };
  const entries = etkCrimpEnds(obj(operation.fields));
  const ofEnd = (end: EndKey) => entries.filter((entry) => END_KEYS[end].some((key) => entry.ends.includes(key)));
  const rows = stationRows(operation).rows.map((row) => ({ row: bare(row), end: row.end, sub: row.sub }));
  const gaps = new Set<string>();
  rows.forEach(({ row, end, sub }, at) => {
    const label = HEAD_LABELS[row.what];
    if (!label) return;
    if (row.kind === "gap" || !row.value.trim()) {
      // Контакта нет не у всех проводов — чип называет, у каких.
      const named = row.what === "Распиновка" && sub ? `${label} ${sub}` : label;
      if (HEAD_REQUIRED.has(row.what) && !gaps.has(`${end}:${named}`)) {
        gaps.add(`${end}:${named}`);
        add(end, { label: named, value: ETK_GAP, typical: false, calc: false, gap: true, title: "" });
      }
      return;
    }
    let own = sub;
    // Две строки одной величины на одном конце с одной подписью (два контакта одного сечения) — подпись контактом записи
    // обжима (строки идут в порядке записей); записей не столько, сколько строк, — чипа нет.
    const twins = rows.filter((other) => other.end === end && other.row.what === row.what);
    if (sub && twins.filter((other) => other.sub === sub).length > 1) {
      const mine = ofEnd(end);
      const index = twins.findIndex((other) => other === rows[at]);
      if (mine.length !== twins.length || !mine[index]?.art) return;
      own = mine[index].art;
    }
    // Зачистка конца берётся из первой записи обжима: у записей конца разные длины — не разделить, чипа нет.
    if (row.what === "Зачистка" && new Set(ofEnd(end).map((entry) => entry.strip?.trim()).filter(Boolean)).size > 1) return;
    const { value, mark } = normMark(row.value);
    add(end, { label: own ? `${label} ${own}` : label, value, typical: row.kind === "typical", calc: row.calc, ...(mark ? { mark } : {}), gap: false, title: row.value });
  });
  const solder = etkSolderParts(operation);
  if (solder) {
    const end = etkSolderEnd(operation);
    if (solder.bath) add(end, { label: "лужение", value: "в ванне", typical: false, calc: false, gap: false, title: "" });
    solder.parts.filter((part) => part.value.trim() && !part.value.includes(ETK_NOT_SET)).forEach((part) =>
      add(end, { label: part.label.toLowerCase(), value: part.value.trim(), typical: part.typical, calc: false, gap: false, title: "" }));
  }
  const batch = etkResultQty(operation);
  if (batch) add("", { label: `${batch.unit} на партию`, value: batch.value, typical: false, calc: false, gap: false, title: "" });
  // Концы во всём одинаковы — одной группой «А и В», а не две одинаковые.
  const pair = [groups.get("A") ?? [], groups.get("B") ?? []];
  if (both.size && pair.every((chips) => chips.every((chip) => both.has(chip)))) {
    groups.set("AB", pair[0]);
    groups.delete("A");
    groups.delete("B");
  }
  // Чипы конца — в одном порядке у А и у В (как подписи HEAD_LABELS), режим пайки после чисел, штуки на партию последними.
  const labels = Object.values(HEAD_LABELS);
  const rank = (chip: HeadChip) => { const at = labels.findIndex((label) => chip.label === label || chip.label.startsWith(`${label} `)); return at < 0 ? labels.length : at; };
  const order: EndKey[] = ["A", "B", "AB", ""];
  return [...groups].sort(([a], [b]) => order.indexOf(a) - order.indexOf(b))
    .map(([end, chips]) => ({ end: etkEndsLabel(operation, end), chips: chips.map((chip, at) => ({ chip, at })).sort((x, y) => rank(x.chip) - rank(y.chip) || x.at - y.at).map(({ chip }) => chip) }));
}
