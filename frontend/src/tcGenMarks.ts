/*
 * «Маркировка жгута» генератора: какие метки требует КД — одна строка на метку (что маркируем, надпись, материал,
 * где, сколько на изделие). Строки уходят в операцию insMark (`op.marks`), etk_builder кладёт их в ЭТК списком меток,
 * материалы — в комплектующие операции, норма времени — по числу меток (БД.ОП, на штуку). Пустой список — прежнее
 * поведение: бирки из состава. Надпись может нести «№ изделия» — `{№}` или `{№:3}` (3 цифры, 001): номер изделия
 * в партии, его разворачивает задание (markSerial.ts).
 */
import { hasMarkSerial } from "./markSerial";
import { oneSpelling } from "./terminalKey";
import { markerTubeName, markTubeOfSizes, WIRE_MARK_LEN_MM } from "./tcGenWireMarks";

/** Где метка: у разъёма, на обоих концах провода, на расстоянии от конца, от корпуса разъёма (ветвь), по КД, своё место. */
export type MarkPlace = "conn" | "ends" | "dist" | "body" | "kd" | "item" | "free";
export type MarkRow = { target: string; text: string; material: string; place: MarkPlace; mm: string; where: string; qty: string;
  /** Длина отрезка трубки, мм (только для термоусадочной и ПВХ-трубки); пусто — не задана. */
  len?: string;
  /** Позиция состава, которую метка расходует («Маркировка "A6" 4/2мм» — art, иначе name): материал строки тогда — трубка
   *  справочника этого размера, а в комплектующие операции идёт эта позиция. Нет поля — как до 10.12: материал сам позиция. */
  kit?: string;
  /** Цель и надпись до перевода карты на «А/Б» (convertRules_): «Вернуть прежние» возвращает их как были; поправленное руками
   *  отсюда уходит. В операции сборки не идёт, но сохраняется вместе с формой — в черновике и в снимке `build_config.gen_state`:
   *  по прежней надписи после открытия карты сходится отпечаток введённого времени. Сервер `markRows` из
   *  снимка не читает и не сравнивает. */
  old?: { target?: string; text?: string } };
/** Материал маркировки из БД.МАТ: наименование (оно же ключ строки), группа, единица. */
export type MarkMat = { name: string; group: string; unit: string; art?: string;
  /** Запись в архиве (L15b): находится по имени, как раньше, но в выбор для нового не идёт (`offeredMarkMats`). */
  archived?: boolean };
/** Метка в конфиге операции insMark: art/name/qty — как у бирок из состава (комплектующие), остальное — для ЭТК. */
export type MarkSpec = {
  art: string; name: string; qty: number; target: string; text: string; place: string; placeKind: MarkPlace; placeMm: string;
  /** Длина отрезка трубки, мм — только у трубок и только если задана. */
  lengthMm?: number;
  /** Метка TP80E (печать KD_PRINT_KEY): номер строки среди меток формы — форма без снимка открывается в прежнем порядке;
   *  `autoLen` — длина не задана, взята по умолчанию (kdMarkLen) и пересчитывается при открытии. */
  row?: number; autoLen?: boolean;
  /** Метка расходует позицию состава (MarkRow.kit): art/name — эта позиция, `material` — трубка справочника для ЭТК. */
  kit?: boolean; material?: string;
};

export const MARK_PLACES: ReadonlyArray<readonly [MarkPlace, string]> = [
  ["conn", "У разъёма"], ["body", "От корпуса, мм"], ["ends", "На концах"], ["dist", "От конца, мм"], ["kd", "По чертежу"], ["item", "На изделии"], ["free", "Своё место"],
];

/** «Чем печатаем» метки-трубки «Сложной сборки» (одна настройка на таблицу): маркиратор ZCUT-RT660 печатает и режет трубку
 *  (карта PRINT_MARK_TUBE), портативный принтер TP80E только печатает (PRINT_MARK). Метки «Термотрубка TP80E (авто Ø)» — всегда TP80E. */
export type MarkPrinter = "tube" | "portable";
export const MARK_PRINTERS: ReadonlyArray<readonly [MarkPrinter, string, string]> = [
  ["tube", "Маркиратор с резкой ZCUT-RT660", "PRINT_MARK_TUBE"],
  ["portable", "Портативный принтер TP80E", "PRINT_MARK"],
];
export const markPrinterName = (printer: MarkPrinter): string => MARK_PRINTERS.find(([key]) => key === printer)?.[1] ?? MARK_PRINTERS[0][1];
/** Принтер по коду операции расчёта (КБn: PRINT_MARK ×4 — портативный); расчёт не называет — null. */
export function markPrinterOfCalc(codes: string[]): MarkPrinter | null {
  const upper = codes.map((code) => String(code || "").trim().toUpperCase());
  if (upper.some((code) => code === "PRINT_MARK_TUBE" || code === "INS_MARK_TUBE_AUTO")) return "tube";
  if (upper.includes("PRINT_MARK")) return "portable";
  return null;
}
/** Принтер сохранённой сборки по карте её печати меток состава (opKey cutMark); не было — null. */
export function markPrinterFromConfig(config: unknown): MarkPrinter | null {
  const ops = config && typeof config === "object" ? (config as { ops?: unknown }).ops : null;
  if (!Array.isArray(ops)) return null;
  const cut = ops.find((op) => op && typeof op === "object" && (op as Record<string, unknown>).opKey === "cutMark") as Record<string, unknown> | undefined;
  return cut ? markPrinterOfCalc([String(cut.opNum || cut.tmplHint || "")]) : null;
}
/** Вид маркировки: термотрубка (на разъёмы и провода) или хлястик (на изделие). Старые сохранённые значения показываются как есть. */
export const MARK_KINDS = ["Термотрубка", "Хлястик"] as const;
export const MARK_KIND_DEFAULT = MARK_KINDS[0];
export const MARK_KIND_ITEM = MARK_KINDS[1];

export const WHOLE_HARNESS = "Жгут целиком";

/** «Термотрубка TP80E (авто Ø)» (владелец 07.12): метка по КД печатается на нашей маркировочной трубке принтером Supvan TP80E
 *  (ОБ.057, карта PRINT_MARK), как маркировка проводов. Трубка — расходник цеха, не позиция состава; Ø — сам, по тому, что под
 *  меткой (kdMarkTubeMm). В строке метки хранится этим текстом. */
export const MARK_KIND_TP80E = "Термотрубка TP80E (авто Ø)";
/** Маркировочные трубки TP80E, что есть на складе (владелец 07.12: «есть только 3,2 и 6»), мм по возрастанию. Появится
 *  другой Ø — дописать сюда. */
export const KD_MARK_TUBE_SIZES_MM: readonly number[] = [3.2, 6];

/** Строка метки печатается на трубке TP80E. */
export const markIsTp80e = (material: string): boolean => norm(String(material || "")) === norm(MARK_KIND_TP80E);
/** Ø трубки TP80E под метку: меньший из KD_MARK_TUBE_SIZES_MM не меньше Ø под меткой + 0,5 мм; толще всех — самый большой.
 *  Ø неизвестен — самый большой (07.12: малая на кабель или пучок не налезет; генератор об этом предупреждает), не самый малый,
 *  как у маркировки проводов. */
export const kdMarkTubeMm = (diaUnder: number): number =>
  diaUnder > 0 ? markTubeOfSizes(diaUnder, KD_MARK_TUBE_SIZES_MM) : KD_MARK_TUBE_SIZES_MM[KD_MARK_TUBE_SIZES_MM.length - 1];
/** Наименование расходника без справочника — то же, что у маркировки проводов (markerTubeName). */
export const kdMarkTubeName = (mm: number): string => markerTubeName(mm);
/** Длина метки TP80E, мм: заданная в строке; без неё — заводской номер (`{№}`) длиннее, как у коаксиала
 *  (COAX_SERIAL_TUBE_MM), прочие — стандартная метка провода (WIRE_MARK_LEN_MM). */
export function kdMarkLen(row: Pick<MarkRow, "len" | "text">): number {
  return markLength(row.len) ?? (hasMarkSerial(row.text) ? COAX_SERIAL_TUBE_MM : Number(WIRE_MARK_LEN_MM));
}

const MARK_GROUP_RE = /бирк|маркир|кембрик|этикет|маркер/i;
const TUBE_GROUP_RE = /^(тут|ттк)$/i;

export function newMarkRow(patch: Partial<MarkRow> = {}): MarkRow {
  return { target: "", text: "", material: "", place: "conn", mm: "", where: "", qty: "1", ...patch };
}

/** Место метки словами — как его прочтёт монтажник в ЭТК. */
export function markPlaceText(row: Pick<MarkRow, "place" | "mm" | "where">): string {
  if (row.place === "conn") return "у разъёма";
  if (row.place === "ends") return "на обоих концах";
  if (row.place === "dist") return row.mm.trim() ? `${row.mm.trim()} мм от конца` : "от конца, мм по чертежу";
  if (row.place === "body") return row.mm.trim() ? `${row.mm.trim()} мм от корпуса разъёма` : "от корпуса разъёма, мм по чертежу";
  if (row.place === "kd") return "по чертежу";
  if (row.place === "item") return "на изделии";
  return row.where.trim().replace(/по КД/gi, "по чертежу") || "по чертежу";
}

/** Термоусадочная трубка по размеру «4/2мм» (диаметр до/после усадки): «Маркировка "5" 4/2мм» из состава 713К.4 КБ1. */
const TUBE_SIZE_RE = /\d+(?:[.,]\d+)?\s*\/\s*\d+(?:[.,]\d+)?\s*мм/i;

/** Метка-трубка (термоусадочная или ПВХ): у неё есть длина отрезка. Те же признаки, что `mark_kind` в etk_marking.py. */
export function markIsTube(material: string): boolean {
  const text = String(material || "");
  if (/хляст|флаж|флаш/i.test(text)) return false;
  return markTubeShrinks(text) || /кембрик|пвх|трубк/i.test(text);
}

/** Трубка метки усаживается: термоусадочная (ТУТ, ТТК, «4/2мм»), не ПВХ-кембрик. */
export function markTubeShrinks(material: string): boolean {
  const text = String(material || "");
  if (/пвх|\bpvc\b/i.test(text) && !/термо|усаж|(?<![а-яёa-z])тут|(?<![а-яёa-z])ттк/i.test(text)) return false;
  return !/хляст|флаж|флаш/i.test(text) && (/термо|(?<![а-яёa-z])тут|(?<![а-яёa-z])ттк|усаж|tms-?sce/i.test(text) || TUBE_SIZE_RE.test(text));
}

/** Длина из поля: «25», «25,5» → число > 0; диапазон по КД «10–15» — верхнее значение; пусто или мусор → undefined. */
export function markLength(value: string | undefined): number | undefined {
  const text = String(value ?? "").trim().replace(/,/g, ".");
  const range = /^(\d+(?:\.\d+)?)\s*[-–—]\s*(\d+(?:\.\d+)?)$/.exec(text);
  const number = range ? Math.max(Number(range[1]), Number(range[2])) : Number(text);
  return Number.isFinite(number) && number > 0 ? number : undefined;
}

function qtyOf(value: string): number {
  const number = Number(String(value || "").replace(",", "."));
  return Number.isFinite(number) && number > 0 ? number : 1;
}

/** Строка в работе: есть что или какая надпись. */
export function markRowActive(row: MarkRow): boolean {
  return Boolean(row.text.trim() || row.target.trim());
}

/** Материалы маркировки из записей БД.МАТ: бирки, кембрики, этикетки — сначала, затем термоусадочные трубки. */
export function markMatsFromRecords(records: Array<Record<string, string>>): MarkMat[] {
  const all = records.map((fields) => ({
    name: String(fields["Наименование"] || "").trim(), group: String(fields["Группа"] || "").trim(), unit: String(fields["Ед. изм."] || "").trim(),
    ...(fields["Артикул"] ? { art: fields["Артикул"].trim() } : {}),
  })).filter((item) => item.name);
  const marks = all.filter((item) => MARK_GROUP_RE.test(item.group) || MARK_GROUP_RE.test(item.name));
  const tubes = all.filter((item) => !marks.includes(item) && TUBE_GROUP_RE.test(item.group));
  return [...marks, ...tubes];
}

type CompLike = { art?: string; name?: string };
const norm = (value: string) => value.trim().toLowerCase().replace(/\s+/g, " ");

/** «В архив» (L15b): материалы справочника на выбор — действующие и те архивные, что уже стоят в строках этой ЭТК. */
export function offeredMarkMats(mats: MarkMat[], rows: ReadonlyArray<{ material?: string }>): MarkMat[] {
  if (!mats.some((mat) => mat.archived)) return mats;
  const used = new Set(rows.map((row) => norm(row.material || "")).filter(Boolean));
  return mats.filter((mat) => !mat.archived || used.has(norm(mat.name)) || (!!mat.art && used.has(norm(mat.art))));
}

/** Материал строки в справочнике или в составе; null — «нет в справочнике». Пустой материал — не проверяется. Строка,
 *  привязанная к позиции состава (`kit`), расходует её — материал не проверяется. */
export function markMaterialSource(material: string, mats: MarkMat[], comps: CompLike[], kit?: string): "ref" | "kit" | null {
  if (kit && findComp(kit, comps)) return "kit";
  const key = norm(material);
  if (!key || MARK_KINDS.some((kind) => norm(kind) === key) || key === norm(MARK_KIND_TP80E)) return "ref";
  if (comps.some((comp) => norm(comp.art || "") === key || norm(comp.name || "") === key)) return "kit";
  return mats.some((mat) => norm(mat.name) === key) ? "ref" : null;
}

const findComp = (key: string, comps: CompLike[]) => {
  const k = norm(key);
  return k ? comps.find((item) => norm(item.art || "") === k || norm(item.name || "") === k) : undefined;
};
/** Позиция состава метки: привязанная (`kit`), иначе (строки до 10.12) — материал, если это позиция состава. */
const rowComp = (row: Pick<MarkRow, "material" | "kit">, comps: CompLike[]) =>
  (row.kit ? findComp(row.kit, comps) : undefined) ?? findComp(row.material, comps);

/** Строки → метки операции insMark. Материал из состава отдаёт свой артикул и наименование; привязанная позиция состава —
 *  свой артикул (её спишет операция), а трубка справочника уходит в `material` (её видит ЭТК). */
export function markSpecs(rows: MarkRow[], comps: CompLike[]): MarkSpec[] {
  return rows.filter(markRowActive).map((row) => {
    const material = row.material.trim();
    const comp = rowComp(row, comps);
    const linked = !!(row.kit && comp && findComp(row.kit, comps) === comp);
    const lengthMm = markIsTube(comp ? `${comp.name || ""} ${comp.art || ""} ${linked ? material : ""}` : material) ? markLength(row.len) : undefined;
    return {
      art: comp ? (comp.art || comp.name || material) : material, name: comp ? (comp.name || comp.art || material) : material,
      qty: qtyOf(row.qty), target: row.target.trim(), text: row.text.trim(), place: markPlaceText(row), placeKind: row.place, placeMm: row.mm.trim(),
      ...(lengthMm !== undefined ? { lengthMm } : {}),
      ...(linked ? { kit: true, ...(material ? { material } : {}) } : {}),
    };
  });
}

/** Метка-трубка: строка, её позиция состава (или расходник TP80E), усаживается ли и длина отрезка (мм, "" — не задана);
 *  `printedMm` — Ø трубки TP80E, у позиций состава нет. */
export type MarkTube = { spec: MarkSpec; art: string; name: string; shrink: boolean; len: string; printedMm?: number };

/** Метки «Сложной сборки» (владелец 16.10, 713К.4 КБ1 «Маркировка "5" 4/2мм»): трубки из состава режутся с прочими
 *  трубками, надеваются до монтажа разъёмов и усаживаются с прочими усадками; остальные метки (бирки, хлястики, трубка
 *  из справочника, которую ещё печатают) — операция «Маркировка», как раньше. Метки «Термотрубка TP80E (авто Ø)»
 *  (владелец 07.12) — трубки при любой сборке: Ø — `tubeMm(строка)`, материал — расходник, длина — kdMarkLen.
 *  `kitTubes: false` — трубки состава остаются в «Маркировке» (не «Сложная сборка»). */
export function markTubeSplit(rows: MarkRow[], comps: CompLike[],
  opts: { tubeMm?: (row: MarkRow) => number; tubeName?: (mm: number) => string; kitTubes?: boolean } = {}): { tubes: MarkTube[]; rest: MarkSpec[] } {
  const tubes: MarkTube[] = [], rest: MarkSpec[] = [];
  rows.filter(markRowActive).forEach((row, index) => {
    const [spec] = markSpecs([row], comps);
    if (markIsTp80e(row.material)) {
      const mm = opts.tubeMm ? opts.tubeMm(row) : kdMarkTubeMm(0);
      const name = (opts.tubeName || kdMarkTubeName)(mm), len = kdMarkLen(row);
      tubes.push({ spec: { ...spec, art: name, name, lengthMm: len, row: index, ...(markLength(row.len) === undefined ? { autoLen: true } : {}) },
        art: name, name, shrink: true, len: String(len), printedMm: mm });
      return;
    }
    if (opts.kitTubes === false) { rest.push(spec); return; }
    const material = row.material.trim();
    const comp = rowComp(row, comps);
    const text = comp ? `${comp.name || ""} ${comp.art || ""}${spec.kit ? ` ${material}` : ""}` : "";
    if (!comp || !markIsTube(text)) { rest.push(spec); return; }
    const len = markLength(row.len);
    tubes.push({ spec, art: comp.art || comp.name || material, name: comp.name || comp.art || material, shrink: markTubeShrinks(text),
      len: len === undefined ? "" : String(len) });
  });
  return { tubes, rest };
}

/** Подпись операции: «Маркировка — X1, X2, W1 и ещё 3». */
export function markLabel(specs: MarkSpec[]): string {
  const names = specs.map((spec) => spec.text || spec.target);
  const head = names.slice(0, 4).join(", ");
  return `Маркировка — ${head}${names.length > 4 ? ` и ещё ${names.length - 4}` : ""}`;
}

/** Сохранённая сборка → строки меток (форма генератора открывается с ними). Старая конфигурация — пусто. */
export function markRowsFromConfig(config: unknown): MarkRow[] {
  const ops = config && typeof config === "object" ? (config as { ops?: unknown }).ops : null;
  if (!Array.isArray(ops)) return [];
  const marksOf = (pick: (item: Record<string, unknown>) => boolean) => {
    const op = ops.find((item) => item && typeof item === "object" && pick(item as Record<string, unknown>)) as { marks?: unknown } | undefined;
    return Array.isArray(op?.marks) ? op!.marks as Array<Record<string, unknown>> : [];
  };
  // Метки TP80E (владелец 07.12) — у их печати (KD_PRINT_KEY), материал строки — «Термотрубка TP80E (авто Ø)»; встают на своё
  // место среди меток формы (`row`), длина по умолчанию (`autoLen`) не запоминается.
  const marks: Array<Record<string, unknown>> = [...marksOf((item) => item.type === "insMark")];
  marksOf((item) => item.opKey === KD_PRINT_KEY).map((mark): Record<string, unknown> => ({ ...mark, tp80e: true }))
    .sort((a, b) => (Number.isInteger(a.row) ? Number(a.row) : Infinity) - (Number.isInteger(b.row) ? Number(b.row) : Infinity))
    .forEach((mark) => { marks.splice(Number.isInteger(mark.row) ? Math.min(Number(mark.row), marks.length) : marks.length, 0, mark); });
  if (!marks.some((mark) => mark && (mark.text || mark.target))) return [];
  const str = (value: unknown) => (value === undefined || value === null ? "" : String(value));
  return marks.map((mark) => {
    const kind = MARK_PLACES.some(([key]) => key === mark.placeKind) ? mark.placeKind as MarkPlace : "free";
    // Метка с привязанной позицией состава (10.12): материал — трубка справочника, позиция — `kit`.
    const linked = !mark.tp80e && mark.kit === true;
    return newMarkRow({
      target: str(mark.target), text: str(mark.text),
      material: mark.tp80e ? MARK_KIND_TP80E : linked ? str(mark.material || mark.name || mark.art) : str(mark.art || mark.name), place: kind,
      mm: str(mark.placeMm), where: kind === "free" ? str(mark.place) : "", qty: str(mark.qty) || "1",
      ...(!mark.autoLen && markLength(str(mark.lengthMm)) !== undefined ? { len: str(mark.lengthMm).replace(".", ",") } : {}),
      ...(linked ? { kit: str(mark.art || mark.name) } : {}),
    });
  });
}

/** Метки формы при открытии карты (TcGenerator): у собранной карты метки по КД возвращаются в форму; собранная карта без них
 *  открывается без засева меток из состава (10.12) — пересборка та же, что была; новая карта — с засевом `init`. Принтер
 *  меток — по карте её печати. */
export function seedMarks<T extends { mark: boolean; markRows: MarkRow[]; markPrint?: MarkPrinter }>(init: T, config: unknown): T {
  const markRows = markRowsFromConfig(config);
  const markPrint = markPrinterFromConfig(config);
  const seeded = markRows.length ? { ...init, mark: true, markRows } : config ? { ...init, markRows: [] } : init;
  return markPrint ? { ...seeded, markPrint } : seeded;
}

/** opKey печати меток TP80E по КД (сервер etk_builder KD_PRINT_KEY). */
export const KD_PRINT_KEY = "cutKdMark";

/** Варианты «Что маркируем»: жгут, ветви и разъёмы сторон, провода из формы. Ветвь — провода, что уходят от разъёма: метка
 *  на них на расстоянии от корпуса. */
export function markTargets(connectors: Array<{ name: string; art: string }>, wires: string[]): string[] {
  return [
    WHOLE_HARNESS,
    ...connectors.map((item) => markBranchTarget(item.name, item.art)),
    ...connectors.map((item) => `Разъём ${item.name}${item.art ? ` (${item.art})` : ""}`),
    ...[...new Set(wires)].map((art) => `Провод ${art}`),
  ];
}
export const markBranchTarget = (name: string, art = "") => `Ветвь ${name}${art ? ` (${art})` : ""}`;
/** «Что маркируем» указывает на разъём `name`: «Разъём X1», «Разъём X1 (DB-9F)», «Ветвь X1 (DB-9F)». */
export function markTargetIs(target: string, name: string): boolean {
  const t = target.trim();
  return ["Разъём", "Ветвь"].some((kind) => t === `${kind} ${name}` || t.startsWith(`${kind} ${name} (`));
}
export const markTargetIsBranch = (target: string) => /^Ветвь\s/.test(target.trim());

/** Размер трубки «4/2мм», «ТУТ(HF) 4/2 белая», «ТТК 4,8/1,6»: до и после усадки, мм; нет — null. Только настоящий размер d/d
 *  (ревью 10.12): не часть артикула через дефис («TMS-SCE-1/4-2.0-4» — бирка, не трубка 1/4) и до усадки больше, чем после. */
export function markTubeSize(text: string): { before: number; after: number } | null {
  const re = /(?:^|[^\d.,\-])(\d+(?:[.,]\d+)?)\s*\/\s*(\d+(?:[.,]\d+)?)(?![\d.,]*\d)(?!\s*-)/g;
  for (let m = re.exec(String(text || "")); m; m = re.exec(String(text || ""))) {
    const before = Number(m[1].replace(",", ".")), after = Number(m[2].replace(",", "."));
    if (before > after) return { before, after };
  }
  return null;
}
const sameSize = (a: { before: number; after: number }, b: { before: number; after: number }) =>
  Math.abs(a.before - b.before) < 0.05 && Math.abs(a.after - b.after) < 0.05;
const sizeRu = (size: { before: number; after: number }) => `${String(size.before).replace(".", ",")}/${String(size.after).replace(".", ",")}`;

/** Позиция состава «Маркировка "A6" 4/2мм» — надпись «A6» и трубка 4/2 (713К.4 КБ1); без надписи в кавычках — null. */
export function kitMarkParse(item: CompLike): { text: string; size: { before: number; after: number } | null } | null {
  const text = markItemText(item);
  return text ? { text, size: markTubeSize(`${item.name || ""} ${item.art || ""}`) } : null;
}
/** Трубка справочника БД.МАТ этого размера: белая (на ней видна печать), иначе светлая, иначе первая; нет — наименование по размеру. */
export function markTubeOfSize(mats: MarkMat[], size: { before: number; after: number }): string {
  const fits = mats.filter((mat) => TUBE_GROUP_RE.test(mat.group) && (() => { const own = markTubeSize(mat.name); return !!own && sameSize(own, size); })());
  const pick = fits.find((mat) => /бел/i.test(mat.name)) || fits.find((mat) => /прозр|ж[её]лт/i.test(mat.name)) || fits[0];
  return pick ? pick.name : `Трубка термоусаживаемая ${sizeRu(size)} мм`;
}
/** Позиции состава с надписью → строки меток (по строке на позицию): надпись, трубка справочника её размера, кол-во из состава,
 *  позиция привязана (`kit`). Разъём, чьё обозначение — эта надпись, становится ветвью метки. */
export function markRowsFromKit(kitMarks: Array<CompLike & { qty?: number | string }>, mats: MarkMat[],
  connectors: Array<{ name: string; art: string }> = []): MarkRow[] {
  return kitMarks.flatMap((item) => {
    const parsed = kitMarkParse(item);
    if (!parsed) return [];
    const conn = connectors.find((c) => norm(c.name) === norm(parsed.text));
    const material = parsed.size ? markTubeOfSize(mats, parsed.size) : MARK_KIND_DEFAULT;
    const qty = Number(String(item.qty ?? "").replace(",", "."));
    return [newMarkRow({
      // Разъёма с этой надписью нет (ревью 10.12) — место «По КД», а не «от корпуса разъёма» без разъёма.
      target: conn ? markBranchTarget(conn.name, conn.art) : "", text: parsed.text, material, place: conn ? "body" : "kd", qty: qty > 0 ? String(qty).replace(".", ",") : "1",
      kit: item.art || item.name || "", len: MARK_TUBE_LEN_MM,
    })];
  });
}
/** «Вид / материал»: виды, трубка TP80E, позиции состава без надписи (бирки), материалы маркировки БД.МАТ и трубки — того же
 *  размера, что у строки (позиция «Маркировка "A6" 4/2мм» → трубки 4/2), иначе все. Позиции состава с надписью — не материал. */
export function markMaterialOptions(row: Pick<MarkRow, "material" | "kit">, kitMarks: CompLike[], mats: MarkMat[], tp80e: boolean): string[] {
  const kitNames = kitMarks.filter((comp) => !markItemText(comp)).map((comp) => comp.art || comp.name || "").filter(Boolean);
  const size = markTubeSize(row.kit || "") ?? markTubeSize(row.material);
  const tags = mats.filter((mat) => !TUBE_GROUP_RE.test(mat.group)).map((mat) => mat.name);
  const tubes = mats.filter((mat) => TUBE_GROUP_RE.test(mat.group) && (!size || (() => { const own = markTubeSize(mat.name); return !!own && sameSize(own, size); })()))
    .map((mat) => mat.name);
  return [...new Set([...MARK_KINDS as readonly string[], ...(tp80e ? [MARK_KIND_TP80E] : []), ...kitNames, ...tags, ...tubes])];
}

/** «По разъёмам»: метка у каждого разъёма, надпись — его обозначение. */
/** «Маркировать изделие»: одна метка на само изделие — хлястик с обозначением позиции. */
export function productMarkRow(designation: string): MarkRow {
  const name = designation.trim();
  return newMarkRow({ target: `Изделие ${name}`.trim(), text: name, material: MARK_KIND_ITEM, place: "item", qty: "1" });
}

/** Короткие подписи мест для узкой графы «Где» (ревью 10.12: таблица меток помещается в колонку формы на 1366); полные — в подсказке. */
export const MARK_PLACES_SHORT: Record<MarkPlace, string> = {
  conn: "у разъёма", body: "от корп.", ends: "концы", dist: "от конца", kd: "по чертежу", item: "изделие", free: "своё",
};

const COLOR_SHORT: Array<[RegExp, string]> = [[/^бел\S*/i, "бел."], [/^ч[её]рн\S*/i, "чёрн."], [/^прозр\S*/i, "прозр."], [/^красн\S*/i, "кр."],
  [/^ж[её]лт\S*/i, "жёлт."], [/^син\S*/i, "син."], [/^зел[её]н\S*/i, "зел."], [/^голуб\S*/i, "голуб."], [/^ор[ае]нж\S*/i, "оранж."]];
/** Материал метки коротко для узкой графы (ревью 10.12): «ТУТ(HF) 4/2 белая» → «ТУТ 4/2 бел.»; марка без исполнения, если среди
 *  `all` так не совпадёт с другой; TP80E — «TP80E Ø 3,2» при известном Ø. Полное наименование — в подсказке поля. */
export function markMaterialShort(name: string, all: string[] = [], tp80eMm = 0): string {
  if (markIsTp80e(name)) return tp80eMm > 0 ? `TP80E Ø ${String(tp80eMm).replace(".", ",")}` : "TP80E авто Ø";
  const short = (value: string, plain: boolean) => {
    const m = /^(ТУТ|ТТК)(\S*)\s+(\d+(?:[.,]\d+)?\s*\/\s*\d+(?:[.,]\d+)?)\s*(?:мм)?\s*(.*)$/i.exec(value.trim());
    if (!m) return value;
    const color = m[4].trim().split(/\s+/).filter(Boolean).map((word) => COLOR_SHORT.find(([re]) => re.test(word))?.[1] ?? word).join(" ");
    return [`${m[1]}${plain ? "" : m[2]}`, m[3].replace(/\s+/g, ""), color].filter(Boolean).join(" ");
  };
  const plain = short(name, true);
  return all.some((other) => other !== name && short(other, true) === plain) ? short(name, false) : plain;
}

/** Длина надписи на трубке, мм (ревью 10.12): знаки надписи (номер изделия — тремя цифрами) по 1,4 мм и по 2 мм поля с краёв, вверх
 *  до целого. Калибровка — правило TP80E (kdMarkLen): заводской номер «FRX.713К.4.КБ1.001» (18 знаков) входит в его 30 мм. */
export const MARK_CHAR_MM = 1.4;
export const MARK_TEXT_MARGIN_MM = 2;
export function markTextLenMm(text: string): number {
  const shown = text.replace(/\{№(?::\d)?\}/g, "001").replace(/\s+/g, " ").trim();
  return shown ? Math.ceil(shown.length * MARK_CHAR_MM + 2 * MARK_TEXT_MARGIN_MM) : 0;
}
/** Надпись не помещается на трубку строки: нужная длина, мм; помещается, не трубка или длина не задана — null. */
export function markLenShort(row: Pick<MarkRow, "text" | "material" | "len">): number | null {
  if (!markIsTube(row.material) && !markIsTp80e(row.material)) return null;
  const len = markIsTp80e(row.material) ? kdMarkLen(row) : markLength(row.len);
  if (len === undefined) return null;
  const need = markTextLenMm(row.text);
  return need > len ? need : null;
}

/** Отрезок метки-трубки по умолчанию, мм (713К.4 КБ1: «Маркировка "5" 4/2мм» — 10–15 мм по КД). */
export const MARK_TUBE_LEN_MM = "15";

/** Надпись, под которую заведена метка состава: «Маркировка "I3" 4/2мм» → «I3»; без кавычек — "". */
export function markItemText(item: CompLike): string {
  const match = /["«“„]([^"«»“”„]+)["»”“]/.exec(`${item.name || ""} ${item.art || ""}`);
  return match ? match[1].trim() : "";
}

/** `kitMarks` — метки состава: у каждой строки материал — метка со своей надписью в наименовании (713К.4 КБ1:
 *  «Маркировка "I3" 4/2мм» у разъёма «I3»), а не первая метка состава на всех; своей нет, а метки состава заведены под
 *  надписи — общий вид «Термотрубка»; иначе — `material`. Трубке — отрезок по умолчанию 15 мм. */
export function markRowsByConnectors(connectors: Array<{ name: string; art: string }>, material: string, kitMarks: CompLike[] = [], mats?: MarkMat[]): MarkRow[] {
  const byText = kitMarks.filter((item) => markItemText(item));
  // Метки состава заведены под надписи (10.12, G11): строки — только они, по одной на позицию; разъёмы без метки строк не дают.
  if (mats && byText.length) return markRowsFromKit(byText, mats, connectors);
  return connectors.map((item) => {
    const own = byText.find((mark) => norm(markItemText(mark)) === norm(item.name));
    const rowMaterial = own ? own.art || own.name || material : byText.length ? MARK_KIND_DEFAULT : material;
    return newMarkRow({
      target: `Разъём ${item.name}${item.art ? ` (${item.art})` : ""}`, text: item.name, material: rowMaterial, place: "conn", qty: "1",
      ...(markIsTube(rowMaterial) ? { len: MARK_TUBE_LEN_MM } : {}),
    });
  });
}

/** «Из чертежа жгута»: разъёмы с обозначением (X1…) и провода с маркировкой (колонка «Маркировка» таблицы
 *  соединений = `circuit`). Провод метят на обоих концах — 2 шт. на изделие. */
export function markRowsFromHarness(design: unknown, material: string): MarkRow[] {
  const doc = design && typeof design === "object" ? design as Record<string, unknown> : {};
  const content = doc.content && typeof doc.content === "object" ? doc.content as Record<string, unknown> : doc;
  const list = (value: unknown) => (Array.isArray(value) ? value.filter((item) => item && typeof item === "object") as Array<Record<string, unknown>> : []);
  const text = (value: unknown) => (typeof value === "string" ? value.trim() : "");
  const connectors = list(content.connectors).filter((item) => text(item.designation)).map((item) => newMarkRow({
    target: `Разъём ${text(item.designation)}${text(item.partNumber) ? ` (${text(item.partNumber)})` : ""}`,
    text: text(item.designation), material, place: "conn", qty: "1",
  }));
  const wires = list(content.wires).map((item, index) => ({ item, index })).filter(({ item }) => text(item.circuit)).map(({ item, index }) => newMarkRow({
    target: `Провод W${index + 1}`, text: text(item.circuit), material, place: "ends", qty: "2",
  }));
  return [...connectors, ...wires];
}

/** Быстрое заполнение дописывает строки, которых ещё нет (та же цель и надпись), пустые строки заменяет. */
export function mergeMarkRows(current: MarkRow[], extra: MarkRow[]): MarkRow[] {
  const kept = current.filter(markRowActive);
  const key = (row: MarkRow) => `${norm(row.target)}|${norm(row.text)}`;
  const seen = new Set(kept.map(key));
  // Позиция состава уже стоит в таблице (цель могли поменять) — второй раз не добавляется.
  const kits = new Set(kept.map((row) => norm(row.kit || "")).filter(Boolean));
  return [...kept, ...extra.filter((row) => !seen.has(key(row)) && !(row.kit && kits.has(norm(row.kit))))];
}

/** `serial` — the factory-number label (owner 27.11): the text is the template `FRX.<project>.КБ<n>.{№}`, the number is
 *  allocated at print; `qr` — the label also carries a QR code with that number. */
export type CoaxMark = { text: string; place: "A" | "B" | "middle"; minMm: number; scope?: "cable" | "assembly"; serial?: boolean; qr?: boolean };
/** Protective clear tubing over tape labels, mm (owner 17.11.2026). Not printed marking tubes. Used when the label length
 *  is unknown (cards built before the label profile); a known label gets label + COAX_COVER_EXTRA_MM. */
export const COAX_PROTECTIVE_TUT_LENGTHS = { A: 35, B: 35, middle: 55 } as const;
/** Clear (protective) heat-shrink tube in a kit line: «прозрачная», «бесцветная», «clear», «transparent». */
export const CLEAR_TUBE_RE = /прозр|бесцветн|clear|transparent/i;
/** Clear cover over a printed label or tube = printed length + 10 мм (owner 20.11, marking-cover-rule). */
export const COAX_COVER_EXTRA_MM = 10;
/** Printed marking tube piece of the factory number when the technologist did not set one, мм. */
export const COAX_SERIAL_TUBE_MM = 30;
/** Label profile of the ZCUT-RT660 marker (ОБ.102): the label lies along the cable, its length is the profile width. */
export type CoaxLabelProfile = { id: string; name: string; lengthMm: number };

/** «КБ1» from «КБ1», «КБ-1», «KB 1», «591K.3.КБ1»; any other item index as it is, without spaces — the same rule as
 *  backend production/traceability.box_code_kb, so the label and the stored factory number agree. */
export function coaxSerialKb(project: string, item: string): string {
  const clean = String(item || "").replace(/\s+/g, "");
  const match = /(?:КБ|KB)[.\-]*(\d+)/i.exec(clean);
  if (match) return `КБ${Number(match[1])}`;
  const prefix = String(project || "").replace(/\s+/g, "");
  const rest = prefix && clean.toLowerCase().startsWith(`${prefix}.`.toLowerCase()) ? clean.slice(prefix.length + 1) : clean;
  return rest || "КБ";
}

/** Middle part of the factory number: the technologist's product designation (owner 27.11: «либо КБ, либо по
 *  кастомному, как в РТС 34.226»; customer PN «120907/AA» on 708К.) without spaces and edge dots; empty — «КБ<n>». */
export function coaxSerialProduct(project: string, item: string, custom?: string): string {
  const own = String(custom || "").replace(/\s+/g, "").replace(/^\.+|\.+$/g, "");
  return own || coaxSerialKb(project, item);
}

/** The customer's articles in an assembly name — a number and a two-letter drawing revision: «200001/AA», «200001_AB», «200001AC». AA counts after any number, another revision after
 *  five digits at least: «RG-58/CU» is a cable, «12000мм» a length. A look-alike Cyrillic letter is read as Latin, and `text`, which goes on the label, has it so. */
function revisedArticles(name: string): Array<{ text: string; end: number }> {
  return [...String(name || "").matchAll(/(?<![A-Za-z0-9_])(\d+)([/_]?)([A-Za-zА-Яа-я]{2})(?![\p{L}\p{N}_])/gu)].flatMap((found) => {
    const revision = oneSpelling(`A${found[3]}`).slice(1); // one Latin letter beside them is what makes the look-alikes Latin
    if (!/^[A-Za-z]{2}$/.test(revision) || (!/^AA$/i.test(revision) && (found[1].length < 5 || (!found[2] && /^[MCKO]M$/i.test(revision))))) return [];
    return [{ text: found[1] + found[2] + revision, end: found.index! + found[0].length }];
  });
}
/** Customer PN from the assembly name («… 120907/AA …»), the default custom designation; none — "". */
export function coaxSerialProductFromName(name: string): string {
  return revisedArticles(name).at(-1)?.text ?? "";
}

/** Factory-number template on the item (owner 27.11): `FRX.<project without trailing dots>.<изделие>.{№}`, where
 *  <изделие> is «КБ<n>» or the custom designation, e.g. `FRX.831К.КБ1.{№}` → `FRX.831К.КБ1.3`; the serial is unpadded,
 *  counted per (project, изделие) and filled at print. */
export function coaxSerialText(project: string, item: string, custom?: string): string {
  const code = String(project || "").replace(/\s+/g, "").replace(/\.+$/, "");
  return `FRX.${code}.${coaxSerialProduct(project, item, custom)}.{№}`;
}

/** Clear-cover length per mark place: printed length + 10 мм everywhere when known, else the 17.11 constants. */
export function coaxCoverLengths(printedMm: number | null | undefined): Record<"A" | "B" | "middle", number> {
  if (!(printedMm && printedMm > 0)) return { ...COAX_PROTECTIVE_TUT_LENGTHS };
  const cover = Math.round((printedMm + COAX_COVER_EXTRA_MM) * 1000) / 1000;
  return { A: cover, B: cover, middle: cover };
}
export type ConnColor = { method: "none" | "paint" | "laser" | "tape"; color: string; code: string; art: string };

export const COAX_COLORS = [
  { code: "WH", color: "белый", match: /бел/i },
  { code: "BU", color: "голубой/синий", match: /голуб|син/i },
  { code: "GN", color: "зелёный", match: /зел[её]н/i },
  { code: "VT", color: "фиолетовый", match: /фиолет/i },
  { code: "YE", color: "жёлтый", match: /ж[её]лт/i },
  { code: "RD", color: "красный", match: /красн/i },
  { code: "BK", color: "чёрный", match: /ч[её]рн/i },
  { code: "OG", color: "оранжевый", match: /оранж/i },
  { code: "PK", color: "розовый", match: /розов/i },
] as const;

/** Keep distinct materials and incompatible units separate; missing tube units historically mean metres. */
export function sumCoaxMaterial<T extends { art?: string; name?: string; unit?: string; qty?: number | string }>(rows: T[], first: T | undefined): T | undefined {
  if (!first) return undefined;
  const key = (row: T) => (row.art || row.name || "").trim().toLowerCase().replace(/\s+/g, " ");
  const unit = (row: T) => {
    const value = (row.unit || "м").trim().toLowerCase().replace(/\.$/, "");
    return /^(м|m|метр|метры)$/.test(value) ? "m" : value;
  };
  const matching = rows.filter((row) => key(row) === key(first) && unit(row) === unit(first));
  if (matching.length < 2) return first;
  const qty = matching.reduce((total, row) => total + (Number(String(row.qty ?? 0).replace(",", ".")) || 0), 0);
  return { ...first, qty: Math.round(qty * 1e9) / 1e9 };
}

/** The last assembly article identifies the cable, the first may identify the drawing. The rest names the ends: «Датчик 7 → Узел Б» or, without an arrow, «Датчик 7 - Узел Б» —
 *  the first dash with spaces around it, never a hyphen inside a name («X1-4»); the cable length at the end («1500мм», «1,5 м») is no part of a name. `bothEnds` — a FAKRA cable with
 *  two such ends: one name goes on both, and an end without a name gets an empty label, which the form asks to fill in; else one name stays on end A. */
export function coaxMarksFromName(name: string, project = "", bothEnds = false): CoaxMark[] {
  const article = revisedArticles(name).at(-1);
  if (!article) return [];
  const rest = name.slice(article.end).trim().replace(/^[-–—]\s*/, "").replace(/(?:^|[\s,;(]+)(?:[-–—]\s+)?(?:[LlДд]\s*=\s*)?\d+(?:[.,]\d+)?\s*(?:[мМ]{2}|[mM]{2}|м|m)\.?\)?$/, "");
  const dash = /\s+[-–—]\s+/.exec(rest), split = rest.includes("→") ? rest.split(/\s*→\s*/) : dash ? [rest.slice(0, dash.index), rest.slice(dash.index + dash[0].length)] : [rest];
  const from = split[0], to = split.length > 1 ? split[1] : bothEnds ? from : "";
  return [
    { text: project.trim() ? `FRX.${project.trim().replace(/\.+$/, "")}.${article.text}.{№}` : `${article.text}, дата, № монтажника`, place: "middle", minMm: 100 },
    ...(from || bothEnds ? [{ text: from, place: "A" as const, minMm: 100 }] : []),
    ...(to || bothEnds ? [{ text: to, place: "B" as const, minMm: 100 }] : []),
  ];
}

export function coaxMarkDefaults<T extends { type?: string; art?: string; name?: string; unit?: string; qty?: number | string }>(components: T[]) {
  const text = (c: typeof components[number]) => `${c.type || ""} ${c.name || ""} ${c.art || ""}`;
  const tape = components.find((c) => /лент/i.test(text(c)) && /vell|vl-s641|этикет|маркиров/i.test(text(c)));
  const protect = sumCoaxMaterial(components, components.find((c) => /тут|термоусад/i.test(text(c)) && CLEAR_TUBE_RE.test(text(c))));
  const candidates = components.filter((c) => /маркер/i.test(text(c)) || /\b151437\b|\b151986\b/.test(c.art || "")).flatMap((c) => {
    const known = /\b151437\b/.test(c.art || "") ? "OG" : /\b151986\b/.test(c.art || "") ? "PK" : "";
    const found = COAX_COLORS.filter(({ match, code }) => code === known || match.test(text(c)));
    return (found.length ? found : [{ color: "", code: "" }]).map(({ color, code }) => ({ method: "paint" as const, color, code, art: c.art || c.name || "" }));
  });
  const conflict = new Set(candidates.map((c) => c.code).filter(Boolean)).size > 1;
  const connColor: ConnColor = conflict ? { method: "paint", color: "", code: "", art: "" }
    : candidates.find((c) => c.code) || candidates[0] || { method: "none", color: "", code: "", art: "" };
  return { markMaterial: tape ? "tape" as const : "tube" as const, markProtect: !!protect, tape, protect, connColor, conflict };
}
