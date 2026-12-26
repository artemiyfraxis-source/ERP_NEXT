import { heightText, sharedContact, unsaidWires, withMark, wiresTogether } from "./crimpContact";
import type { CuttingQueueRow } from "./cuttingQueueApi";
import { parseDecimal } from "./decimalInput";
import { etkDocOperations } from "./etkDocOps";
import { formatNumber } from "./format";
import type { MachineQueueRow } from "./machineQueueApi";
import type { UnitSetup } from "./machinesApi";
import { applicatorCodes, applicatorKey, plainKey } from "./Ob099Queue";
import { sameWires } from "./pressEtalons";
import { inBounds, MARGIN, parseNorm, type Norm } from "./setupTolerance";

/** Карточка станка «счёт вручную» (RD7, 10.12.2026): одна очередь — шаги ЭТК станка и строки резки вместе — и ответ
 *  «подходит ли последняя наладка следующей работе». Чистые правила; экран — `MachineWorkCard.tsx`, окно наладки —
 *  `MachineSetupWindow.tsx` берёт отсюда же, что строке нужно от наладки (`lineNeeds`). */

export type QueueLine =
  | { kind: "step"; key: string; row: MachineQueueRow }
  | { kind: "cut"; key: string; row: CuttingQueueRow };

/** Шаги очереди станка по плановому началу (без даты — в конце, порядок сервера), за ними строки резки в порядке
 *  сервера (он ставит их по наладке: один провод подряд). */
export function queueLines(steps: MachineQueueRow[], cuts: CuttingQueueRow[]): QueueLine[] {
  const ordered = steps.map((row, index) => ({ row, index })).sort((a, b) => {
    const left = a.row.planned_start ?? "", right = b.row.planned_start ?? "";
    if (left && right && left !== right) return left < right ? -1 : 1;
    if (Boolean(left) !== Boolean(right)) return left ? -1 : 1;
    return a.index - b.index;
  });
  return [
    ...ordered.map(({ row }): QueueLine => ({ kind: "step", key: `step:${row.key}`, row })),
    ...cuts.map((row): QueueLine => ({ kind: "cut", key: `cut:${row.key}`, row })),
  ];
}

/** Строку можно взять: шаг без начатой работы, строка резки без запрета сервера («группа начата», …). */
export const takeable = (line: QueueLine) => (line.kind === "cut" ? !line.row.blocked : !line.row.job);
/** Следующая работа станка — первая строка, которую можно взять; заблокированная первая строка — не «следующая». */
export const nextLine = (lines: QueueLine[]) => lines.find(takeable) ?? null;

/** «ПВАМ  0.35» и «пвам 0,35» — один провод (как `setup_model.material_key` на сервере). */
export const materialKey = (text: string | null | undefined) => (text ?? "").split(/\s+/).filter(Boolean).join(" ").toLocaleLowerCase("ru").replace(/\./g, ",");

const distinct = (values: (string | null | undefined)[]) => [...new Set(values.map((value) => (value ?? "").trim()).filter(Boolean))];
const one = (values: string[]) => (values.length === 1 ? values[0] : "");
const mm = (value: string | number) => `${formatNumber(value, { digits: 2 })} мм`;

/** Что требуется от одного параметра: число с допуском (или только номинал) либо имя (провод, клемма, аппликатор). `note` — пометка высоты обжима не из таблицы производителя, она стоит у числа
 *  везде; `together` — несколько проводов в одном контакте («2×НВ4 0,5»): имя сверяется по проводам, а не по частям до запятой. */
export type Need = { kind: "number"; norm: Norm; note?: string } | { kind: "name"; text: string; applicator: boolean; together?: true };
/** Группа для слов карточки: «проверьте длину и разделку». */
export type NeedGroup = "length" | "strip" | "diameters" | "crimp" | "applicator";
const GROUP_WORDS: Record<NeedGroup, string> = { length: "длину", strip: "разделку", diameters: "диаметры слоёв", crimp: "высоту обжима", applicator: "аппликатор" };
const IDENTITY_LABELS: Record<string, string> = { wire: "Провод", contact: "Клемма", applicator: "Аппликатор" };

/** Что строка требует от наладки станка. `needs` — по ключам: «wire», «contact», «applicator» и параметры модели
 *  наладки станка; `groups` — к какой группе слов относится числовой параметр и как строка её показывает («4 855 мм»,
 *  «9,7/4,6/3»); `loose` — что строка задаёт, а одним значением модели не записать (разделка коакса без программы по
 *  слоям, разные концы А и Б): такое наладкой не подтверждается — его проверяют. */
export interface LineNeeds {
  needs: Record<string, Need>;
  groups: Record<string, NeedGroup>;
  shown: Partial<Record<NeedGroup, string>>;
  loose: NeedGroup[];
}

/** ЭТК операции строки: документ и позиция операции (у строки резки — фокус ответа). */
export interface LineEtk { document: Record<string, unknown> | null | undefined; position: number | null }

type Fields = Record<string, unknown>;
const fieldsOf = (etk: LineEtk | null | undefined): Fields => {
  if (!etk?.document || etk.position === null) return {};
  const operation = etkDocOperations(etk.document as never).find((item) => item.position === etk.position) as { fields?: Fields } | undefined;
  return (operation?.fields ?? {}) as Fields;
};
const textOf = (value: unknown) => (typeof value === "string" || typeof value === "number" ? String(value).trim() : "");

/** Слои программы зачистки коакса (от торца жилы) → параметры модели наладки автомата роторной разделки. */
const LAYER_KEYS: Record<string, string> = { jacket: "jacket_strip_mm", braid: "shield_strip_mm", dielectric: "dielectric_strip_mm" };
/** Диаметры слоёв строки резки «D1/D2/D3» (жила / диэлектрик / оплётка — как в «Кабелях») → параметры модели. */
const DIAMETER_KEYS = ["conductor_d_mm", "dielectric_od_mm", "shield_od_mm"];
const WIRE_STRIP_KEYS = ["strip_front_mm", "strip_back_mm", "strip_mm"];

/** Программа зачистки одного конца коакса по слоям: слой → значение и допуск ЭТК. Нет программы — null. */
function coaxLayers(fields: Fields, side: "A" | "B"): Record<string, { value: string; tolerance: string }> | null {
  const sizes = fields[side === "A" ? "coax" : "coaxB"];
  const program = sizes && typeof sizes === "object" ? (sizes as Fields).stripProgram : null;
  const boundaries = program && typeof program === "object" ? (program as Fields).boundaries : null;
  if (!Array.isArray(boundaries) || !boundaries.length) return null;
  const result: Record<string, { value: string; tolerance: string }> = {};
  for (const item of boundaries as Fields[]) {
    const layer = textOf(item.layer);
    if (layer) result[layer] = { value: textOf(item.value), tolerance: textOf(item.tolerance) };
  }
  return result;
}

/** Разделка строки словами: один конец или оба одинаковые — «9,7/4,6/3», разные — «А 9,7/4,6/3, Б 6». */
function stripShown(a: string | null, b: string | null): string {
  const left = (a ?? "").trim(), right = (b ?? "").trim();
  if (left && right && left !== right) return `А ${left}, Б ${right}`;
  return left || right;
}

/** Стягивание (снятие пробки) при зачистке — как рецепт сервера (`equipment_setup/recipes.py`, владелец 19.11.2026):
 *  полная зачистка — зачистка + 2,00 (не больше 655,35), частичная — половина зачистки (0,005 вверх). */
const PULL_MAX = 655.35;
export function pullFor(strip: number, partial: boolean): number {
  return partial ? Math.round(strip * 0.5 * 100 + 1e-9) / 100 : Math.min(Math.round((strip + 2) * 100) / 100, PULL_MAX);
}

/** Что строке нужно от наладки станка. `keys` — параметры модели наладки станка (null или пусто — модели нет); `etk` —
 *  ЭТК операции строки (допуск длины, программа зачистки коакса по слоям). Правило вердикта: что строка задаёт, а
 *  модель станка не записывает или экран не может сравнить (нет параметра, нет программы по слоям, концы разные,
 *  режим зачистки не задан), — в `loose`: это не подтверждается и называется в «проверьте …». */
export function lineNeeds(line: QueueLine | null, keys: ReadonlySet<string> | null = null, etk: LineEtk | null = null): LineNeeds {
  const result: LineNeeds = { needs: {}, groups: {}, shown: {}, loose: [] };
  if (!line) return result;
  const has = (key: string) => Boolean(keys?.has(key));
  const loose = (group: NeedGroup) => { if (!result.loose.includes(group)) result.loose.push(group); };
  /** Число, которое строка задаёт: есть параметр в модели — сравнивается, нет — не подтвердить («проверьте»). */
  const number = (key: string, group: NeedGroup, norm: Norm | null, note = "") => {
    if (!norm || !has(key)) { loose(group); return; }
    result.needs[key] = { kind: "number", norm, ...(note ? { note } : {}) };
    result.groups[key] = group;
  };
  if (line.kind === "step") {
    const crimp = line.row.crimp ?? [];
    // Кто с кем в контакте, карта не говорит — и провод наладки не назвать.
    const wire = crimp.some((item) => unsaidWires(item.section ?? "")) ? "" : one(distinct(crimp.map((item) => wiresTogether(item.wire ?? "", item.section ?? "") || item.wire)));
    const contact = one(distinct(crimp.map((item) => item.terminal)));
    const applicator = one(distinct(crimp.map((item) => item.applicator)));
    // Один провод шага без нормы (`gap`) — высоты у шага нет: высота другого провода не его.
    const height = crimp.some((item) => item.gap) ? "" : one(distinct(crimp.map((item) => item.crimp_height)));
    if (wire) result.needs.wire = { kind: "name", text: wire, applicator: false, ...(sharedContact(wire) ? { together: true as const } : {}) };
    if (contact) result.needs.contact = { kind: "name", text: contact, applicator: false };
    if (applicator) {
      if (keys === null || has("applicator")) result.needs.applicator = { kind: "name", text: applicator, applicator: true };
      else { loose("applicator"); result.shown.applicator = applicator; }
    }
    if (height && !height.includes(":")) {
      // Норма вне таблицы производителя (владелец 10.12.2026) — с пометкой «расчётная … подтвердить на пробных образцах».
      const note = distinct(crimp.filter((item) => item.crimp_height === height).map((item) => item.crimp_height_note)).join("; ");
      result.shown.crimp = /\d$/.test(height) ? heightText(height, note) : withMark(height, note);
      number("crimp_height_mm", "crimp", parseNorm(height), note);
    }
    return result;
  }
  const row = line.row;
  const fields = fieldsOf(etk);
  const wire = (row.wire_name || row.wire || "").trim();
  if (wire) result.needs.wire = { kind: "name", text: wire, applicator: false };
  if (row.length_mm) {
    result.shown.length = mm(row.length_mm);
    number("length_mm", "length", parseNorm(row.length_mm, textOf(fields.cutTolerance)));
  }
  const sideA = row.strip_a !== null ? (row.strip_a ?? "").trim() : null, sideB = row.strip_b !== null ? (row.strip_b ?? "").trim() : null;
  const diameters = (row.diameters ?? "").split("/").map((item) => item.trim());
  const hasDiameters = diameters.some((item) => parseDecimal(item) !== null);
  const strip = stripShown(sideA, sideB);
  if (strip || sideA !== null || sideB !== null) {
    const ends = ([["A", "А", sideA, row.strip_a_mode], ["B", "Б", sideB, row.strip_b_mode]] as const).filter(([, , value]) => value !== null);
    const partial = ends.filter(([, , , mode]) => mode === "partial").map(([, name]) => name);
    result.shown.strip = `${strip || "размер не задан"}${partial.length ? ` · частичная${partial.length < ends.length ? ` ${partial.join(", ")}` : ""}` : ""}`;
    // Коакс — по ЭТК (размеры коакса у операции) или по диаметрам слоёв строки; «/» в тексте — только подсказка без ЭТК.
    const coax = Boolean(fields.coax || fields.coaxB) || hasDiameters || [sideA, sideB].some((value) => (value ?? "").includes("/"));
    if (ends.some(([, , value]) => !value)) loose("strip");  // конец зачищается, а размер в ЭТК не задан
    if (coax) {
      const sides = ends.map(([side]) => coaxLayers(fields, side));
      const layers = sides.length && sides.every(Boolean) ? sides as Record<string, { value: string; tolerance: string }>[] : null;
      const same = layers && Object.keys(LAYER_KEYS).every((layer) => layers.every((item) => JSON.stringify(item[layer] ?? null) === JSON.stringify(layers[0][layer] ?? null)));
      const named = layers && same ? Object.entries(LAYER_KEYS).filter(([layer]) => layers[0][layer]?.value) : [];
      if (!named.length) loose("strip");
      for (const [layer, key] of named) number(key, "strip", parseNorm(layers![0][layer].value, layers![0][layer].tolerance));
      // Частичная разделка коакса: стягивания в модели автомата роторной разделки нет — её проверяют.
      if (partial.length) loose("strip");
    } else {
      const a = sideA ? parseNorm(sideA) : null, b = sideB ? parseNorm(sideB) : null;
      if (has("strip_front_mm") || has("strip_back_mm")) {
        if (sideA !== null) number("strip_front_mm", "strip", a);
        if (sideB !== null) number("strip_back_mm", "strip", b);
      } else if (has("strip_mm") && (sideA === null || sideB === null || sideA === sideB)) number("strip_mm", "strip", a ?? b);
      else loose("strip");
      // Режим зачистки: у станка со стягиванием — ожидаемое стягивание по режиму; без параметра стягивания частичная
      // (и неизвестный режим) не подтверждается, полная — обычная зачистка.
      const pulls: [string, string | null, CuttingQueueRow["strip_a_mode"], NormSource][] = has("pull_front_mm") || has("pull_back_mm")
        ? [["pull_front_mm", sideA, row.strip_a_mode, a], ["pull_back_mm", sideB, row.strip_b_mode, b]]
        : has("pull_mm") && (sideA === null || sideB === null || (sideA === sideB && row.strip_a_mode === row.strip_b_mode))
          ? [["pull_mm", sideA ?? sideB, sideA !== null ? row.strip_a_mode : row.strip_b_mode, a ?? b]] : [];
      if (pulls.length) {
        for (const [key, value, mode, norm] of pulls) {
          if (value === null) continue;
          if (!mode || norm?.nominal == null) { loose("strip"); continue; }
          number(key, "strip", parseNorm(String(pullFor(norm.nominal, mode === "partial")).replace(".", ",")));
        }
      } else if (partial.length || ends.some(([, , , mode]) => !mode)) loose("strip");
    }
  }
  if (hasDiameters) {
    result.shown.diameters = `Ø ${diameters.join("/")} мм`;
    diameters.forEach((item, index) => { if (parseDecimal(item) !== null) number(DIAMETER_KEYS[index] ?? "", "diameters", parseNorm(item)); });
  }
  return result;
}
type NormSource = Norm | null;

/** Последняя запись журнала наладки (по времени) — та, что стоит на станке. */
export function lastRecord(history: UnitSetup["history"] | null | undefined): UnitSetup["history"][number] | null {
  return [...(history ?? [])].sort((a, b) => (a.at < b.at ? -1 : a.at > b.at ? 1 : 0)).pop() ?? null;
}

/** Метка записи окна наладки, когда ЭТК работы прочитать не удалось: сервер ставит своё `not_checked` только наладке
 *  пресса по заданию, а поле ему не передать — окно пишет метку в причину, она видна и в журнале. */
export const NOT_CHECKED_MARK = "не сверено с ЭТК";
export const recordNotChecked = (record: UnitSetup["history"][number] | null) =>
  Boolean(record?.not_checked) || Boolean(record?.reason?.includes(NOT_CHECKED_MARK));

/** Одно отличие: что нужно и что стоит сейчас («» — на станке не записано). */
export interface SetupDifference { label: string; need: string; now: string }

export type SetupVerdict =
  | { kind: "none" }                                   // строке нечего сравнивать
  | { kind: "fits" }                                   // всё, что задаёт строка, стоит и было сверено — новая не нужна
  | { kind: "needed"; differences: SetupDifference[] } // другой провод / клемма / аппликатор: нужна наладка
  /** Провод и прочее то же, но наладку не подтвердить: числа не записаны / вне допуска / не сравнить, или последняя
   *  наладка принята «как есть» / не сверена с ЭТК — что проверить, словами. */
  | { kind: "check"; why: "values" | "as_is" | "not_checked" | "no_record"; sameWire: boolean; groups: NeedGroup[]; shown: string[] };

const sameName = (need: Extract<Need, { kind: "name" }>, held: string) => {
  if (!held.trim()) return false;
  if (need.applicator) return applicatorCodes(need.text).has(applicatorKey(held));
  if (need.together) return sameWires(need.text, held);
  return materialKey(need.text) === materialKey(held) || plainKey(need.text) === plainKey(held);
};

/** Значение записи в норме: с границами — в них (включительно, с запасом сервера), только номинал — равно ему. */
export function numberFits(norm: Norm, held: string | null | undefined): boolean {
  const value = parseDecimal((held ?? "").trim());
  if (value === null) return false;
  if (norm.min !== null || norm.max !== null) return inBounds(value, norm.min, norm.max);
  return norm.nominal !== null && Math.abs(value - norm.nominal) < MARGIN;
}

const ORDER: NeedGroup[] = ["length", "strip", "diameters", "crimp", "applicator"];

/** Подходит ли записанная наладка станка строке. «Подходит» — только когда всё, что строка задаёт (провод, клемма,
 *  аппликатор, длина, разделка, диаметры, высота обжима), есть в модели станка, записано и в допуске, а последняя запись
 *  журнала есть, не принята «как есть» и сверена с ЭТК. Неизвестное и несравнимое — «проверьте …». Это подсказка: сервер
 *  наладку при начале работы не проверяет. */
export function setupVerdict(line: LineNeeds, configuration: UnitSetup["configuration"], record: UnitSetup["history"][number] | null = null): SetupVerdict {
  const entries = Object.entries(line.needs);
  if (!entries.length && !line.loose.length) return { kind: "none" };
  const held = configuration ?? null;
  const differences: SetupDifference[] = [];
  for (const key of ["wire", "contact", "applicator"]) {
    const need = line.needs[key];
    if (need?.kind !== "name") continue;
    const now = key === "wire" ? held?.wire ?? "" : key === "contact" ? held?.contact ?? "" : held?.values?.applicator ?? "";
    if (!sameName(need, now)) differences.push({ label: IDENTITY_LABELS[key], need: need.text, now });
  }
  if (differences.length) return { kind: "needed", differences };
  const numeric = entries.filter(([, need]) => need.kind === "number") as [string, Extract<Need, { kind: "number" }>][];
  const all = new Set<NeedGroup>([...numeric.map(([key]) => line.groups[key]), ...line.loose]);
  const failing = new Set<NeedGroup>([...line.loose, ...numeric.filter(([key, need]) => !numberFits(need.norm, held?.values?.[key])).map(([key]) => line.groups[key])]);
  const why = !record ? "no_record" : record.as_is ? "as_is" : recordNotChecked(record) ? "not_checked" : failing.size ? "values" : null;
  if (!why) return { kind: "fits" };
  const groups = ORDER.filter((group) => (why === "values" ? failing : all).has(group));
  return { kind: "check", why, sameWire: Boolean(line.needs.wire), groups, shown: groups.map((group) => line.shown[group] ?? "").filter(Boolean) };
}

/** Только провод, клемма, аппликатор — для строк очереди, кроме следующей (их числа сверяются, когда строка станет
 *  следующей и её ЭТК прочитана). */
export function identityVerdict(line: LineNeeds, configuration: UnitSetup["configuration"]): SetupVerdict {
  const names = Object.fromEntries(Object.entries(line.needs).filter(([, need]) => need.kind === "name"));
  const verdict = setupVerdict({ needs: names, groups: {}, shown: {}, loose: [] }, configuration);
  return verdict.kind === "needed" ? verdict : { kind: "none" };
}

const joinWords = (words: string[]) => (words.length < 2 ? words.join("") : `${words.slice(0, -1).join(", ")} и ${words[words.length - 1]}`);

/** Короткие слова для ячейки «Наладка»: «подходит» / «нужна: провод, клемма» / «проверить: длину и разделку» / «». */
export function verdictWord(verdict: SetupVerdict): string {
  if (verdict.kind === "fits") return "подходит";
  if (verdict.kind === "needed") return `нужна: ${verdict.differences.map((item) => item.label.toLocaleLowerCase("ru")).join(", ")}`;
  if (verdict.kind === "check") {
    if (verdict.why === "as_is") return "проверить: принята «как есть»";
    if (verdict.why === "not_checked") return "проверить: не сверена с ЭТК";
    if (verdict.why === "no_record") return "проверить: нет записи в журнале";
    return `проверить: ${joinWords(verdict.groups.map((group) => GROUP_WORDS[group]))}`;
  }
  return "";
}

/** Строка для полосы наладки: «наладка от 10.12 08:00 — подходит, новая не нужна» (дата записи — пусть оператор сам
 *  судит о давности) / «нужна наладка: Провод RTK 031 (стоит ПВАМ 0,5)» / «провод тот же — проверьте длину и разделку:
 *  4 855 мм, 9,7/4,6/3» / «последняя наладка принята „как есть“ — …» / «проверьте: записи о наладке в журнале нет». */
export function verdictText(verdict: SetupVerdict, at = ""): string {
  if (verdict.kind === "fits") return at ? `наладка от ${at} — подходит, новая не нужна` : "наладка подходит — новая не нужна";
  if (verdict.kind === "needed") return `нужна наладка: ${verdict.differences
    .map((item) => `${item.label} ${item.need}${item.now ? ` (стоит ${item.now})` : ""}`).join("; ")}`;
  if (verdict.kind === "check") {
    if (verdict.why === "no_record") return "проверьте: записи о наладке в журнале нет";
    const what = verdict.groups.length ? `${joinWords(verdict.groups.map((group) => GROUP_WORDS[group]))}${verdict.shown.length ? `: ${verdict.shown.join(", ")}` : ""}` : "наладку";
    const head = verdict.why === "as_is" ? "последняя наладка принята «как есть» — "
      : verdict.why === "not_checked" ? "последняя наладка не сверена с ЭТК — "
        : verdict.sameWire ? "провод тот же — " : "";
    return `${head}проверьте ${what}`;
  }
  return "";
}

/** Сделано после «+N»: от записанного итога, не ниже нуля. */
export const plus = (recorded: number | null | undefined, step: number) => Math.max(0, (recorded ?? 0) + step);
