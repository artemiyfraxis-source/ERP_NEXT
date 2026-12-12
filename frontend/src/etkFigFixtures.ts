// Синтетические операции для рисунков (docs/design/tc-fig-build-1212): изделие выдуманное, как в рендерах TC-MOCK-FIG —
// 999К.1 · КБ1 «Жгут датчиков ЖД-1 (демо)». Те же данные берут тесты и снимки «рендер | сборка».
import { etkFigContext } from "./etkFigContext";

export type FigOp = Record<string, unknown>;

const W = (name: string, length: number, qty = 40, extra: FigOp = {}): FigOp => ({ art: name, name, length: String(length), qty, ...extra });

/** Штук на изделие — 1; на партию рисунок считает сам (1 × тираж). */
export const FIG_CUT_WIRES = [
  W("W1 красный 0,5", 420, 1), W("W2 чёрный 0,5", 380, 1), W("W4 жёлтый 0,2", 260, 1), W("W5 зелёный 0,2", 140, 1),
];

/** 1. Резка и зачистка: четыре провода, зачистка А/Б с длинами и допуск ±3 мм. */
export const figCut = (): FigOp => ({
  type: "cutWireStrip", code: "CUT_WIRE+strip",
  fields: { wires: FIG_CUT_WIRES, cutTolerance: "±3", strip: { a: true, b: true, lenA: "3,2", lenB: "5,0" } },
});

/** Шаги «Контроль» карты: что у станка измеряют (рисунок рисует норму только там, где её меряют). */
const MEASURE_BOTH = { steps: [{ kind: "Контроль", text: "Измерить высоту обжима по жиле микрометром." }, { kind: "Контроль", text: "Испытание на разрыв: усилие отрыва не менее нормы." }] };
const MEASURE_PULL = { steps: [{ kind: "Контроль", text: "Испытание на разрыв: усилие отрыва не менее нормы." }] };

/** 1. Резка: у W4 нет длины, у W5 нет длины зачистки конца Б (в карте зачистка одна на операцию — см. `figCutGap`). */
export const figCutGap = (): FigOp => ({
  type: "cutWireStrip", code: "CUT_WIRE+strip",
  fields: { wires: [W("W1 красный 0,5", 420, 1), W("W2 чёрный 0,5", 380, 1), W("W4 жёлтый 0,2", 0, 1), W("W5 зелёный 0,2", 140, 1)].map((wire) => (wire.length === "0" ? { ...wire, length: "" } : wire)),
    cutTolerance: "±3", strip: { a: true, b: true, lenA: "3,2", lenB: "" } },
});

const OPEN_ENTRY = { ends: ["A"], art: "T-DS1071-SC600", name: "гнездо", wire: "W1 красный 0,5", section: "0,5", applicator: "A14", crimpHeight: "0,68–0,73", pullForce: "29,4", strip: "3,2" };
/** 2. Обжим открытого контакта: норма изготовителя / расчётная / нет нормы. */
export const figCrimp = (): FigOp => ({
  type: "prsTerm", code: "PRS_terminal", components: [{ art: "T-DS1071-SC600", unit: "Шт." }], card: MEASURE_BOTH,
  fields: { wires: [W("W1 красный 0,5", 420)], crimpHeight: "0,68–0,73", pullForce: "29,4", applicator: "A14", crimpEnds: [OPEN_ENTRY], strip: { a: true, lenA: "3,2" } },
});
export const figCrimpCalc = (): FigOp => ({
  type: "prsTerm", code: "PRS_terminal", components: [{ art: "T-DS1071-SC600", unit: "Шт." }], card: MEASURE_BOTH,
  fields: { wires: [W("W1 красный 0,5", 420)], crimpHeight: "0,68–0,73", pullForce: "29,4", applicator: "A14",
    crimpEnds: [{ ...OPEN_ENTRY, crimpHeightNote: "расчётная: ближайшее сечение +10 %" }], strip: { a: true, lenA: "3,2" } },
});
export const figCrimpGap = (): FigOp => ({
  type: "prsTerm", code: "PRS_terminal", components: [{ art: "T-DS1071-SC600", unit: "Шт." }], card: MEASURE_BOTH,
  fields: { wires: [W("W1 красный 0,5", 420)], crimpHeight: "", pullForce: "", applicator: "A14",
    crimpEnds: [{ ...OPEN_ENTRY, crimpHeight: "", pullForce: "", strip: "" }] },
});

const LUG_ENTRY = { ends: ["A"], art: "НКИ 1,0-5", name: "кольцевой", wire: "W3 жёлтый 1,0", section: "1,0", applicator: "", crimpHeight: "", pullForce: "49", strip: "6,0" };
/** 3. Опрессовка изолированного наконечника (НКИ). */
export const figLug = (): FigOp => ({
  type: "prsTerm", code: "PRS_НКИ", components: [{ art: "НКИ 1,0-5", unit: "Шт." }], card: MEASURE_PULL,
  fields: { wires: [W("W3 жёлтый 1,0", 300)], crimpHeight: "", pullForce: "49", crimpEnds: [LUG_ENTRY], strip: { a: true, lenA: "6,0" } },
});
export const figLugGap = (): FigOp => ({
  type: "prsTerm", code: "PRS_НКИ", components: [{ art: "НКИ 1,0-5", unit: "Шт." }], card: MEASURE_PULL,
  fields: { wires: [W("W3 жёлтый", 300)], crimpHeight: "", pullForce: "", crimpEnds: [{ ...LUG_ENTRY, wire: "W3 жёлтый", section: "", pullForce: "", strip: "" }] },
});

const HOUSING4 = { title: "Connfly DS1071 (Dupont 2,54)", art: "DS1071-04F", pitch: 2.54, rows: 1, cols: 4, n: 4, kind: "grid", color: "#2b2b2b", latch: "none", cavity: "square", labels: null,
  grid: [[1, 2, 3, 4]], round: null, conf: "high", note: "" };
const HOUSING20 = { ...HOUSING4, art: "DS1071-20F", rows: 2, cols: 10, n: 20, grid: [[1, 2, 3, 4, 5, 6, 7, 8, 9, 10], [11, 12, 13, 14, 15, 16, 17, 18, 19, 20]] };
const PIN_WIRES = [W("W1 красный 0,5", 420, 40, { pins: [1] }), W("W2 чёрный 0,5", 380, 40, { pins: [2] }), W("W4 жёлтый 0,2", 260, 40, { pins: [3] }), W("W5 зелёный 0,2", 140, 40, { pins: [4] })];
/** 4. Монтаж контактов в колодку X1 (4 гнезда). */
export const figHousing = (): FigOp => ({ type: "insTerm", code: "INS_terminal", connector: "X1", connector_article: "DS1071-04F", housing: HOUSING4, fields: { wires: PIN_WIRES, pinout: true } });
export const figHousingGap = (): FigOp => ({ ...figHousing(), fields: { wires: PIN_WIRES.map((wire, i) => (i === 2 ? { ...wire, pins: [] } : wire)), pinout: true } });
const WIRES20 = [["W1 красный 0,5", 1], ["W2 чёрный 0,5", 2], ["W3 синий 0,5", 6], ["W4 жёлтый 0,2", 7], ["W5 зелёный 0,2", 11], ["W6 белый 0,2", 12], ["W7 синий 0,2", 16], ["W8 жёлтый 0,5", 17]] as const;
/** 4. Большая колодка X5 на 20 гнёзд, 8 проводов. */
export const figHousing20 = (): FigOp => ({ type: "insTerm", code: "INS_terminal", connector: "X5", connector_article: "DS1071-20F", housing: HOUSING20,
  fields: { wires: WIRES20.map(([name, pin]) => W(name, 300, 40, { pins: [pin] })), pinout: true } });
export const figHousing20Gap = (): FigOp => ({ ...figHousing20(), fields: { wires: WIRES20.map(([name, pin]) => W(name, 300, 40, { pins: name.startsWith("W7") ? [] : [pin] })), pinout: true } });

/** 9. Резка трубок и оплётки: число кусков на изделие, тираж 40 приходит отдельно (рисунок считает «× шт на партию»). */
export const FIG_BATCH = 40;
const TUBES = [{ art: "ТУТ 3/1,5 белая", count: 2, len: "12" }, { art: "ТУТ 6/2 прозрачная", count: 1, len: "30" }, { art: "Трубка ПВХ Ø 8", count: 1, len: "120" }, { art: "Оплётка 8 мм", count: 1, len: "150" }];
export const figTubeCut = (): FigOp => ({ type: "cutTut", code: "CUT_TUT", fields: { tutParts: TUBES, cutTolerance: "±1" } });
export const figTubeCutGap = (): FigOp => ({ type: "cutTut", code: "CUT_TUT", fields: { tutParts: TUBES.map((part, i) => (i === 2 ? { ...part, len: "" } : part)), cutTolerance: "±1" } });

/** 6. Сросток С1: слева три провода (от разъёмов А), справа четыре; состав — снимок генератора, как у эскиза ПФ «Пайка С…». */
const SPLICE_WIRES = [["W1 красный 0,5", 1], ["W7 красный 0,5", 1], ["W8 красный 0,5", 1], ["W9 красный 0,5", 1], ["W10 красный 0,5", 1], ["W11 красный 0,5", 1], ["W12 белый 0,5", 1]] as const;
const spliceConfig = (extra: FigOp = {}): FigOp => ({
  gen_state: {
    kit: [...SPLICE_WIRES.map(([name], i) => ({ id: `c${i}`, key: `w|${name}` })), { id: "t1", key: "t|ТУТ 6/2 прозрачная" }],
    S: {
      wires: SPLICE_WIRES.map((_, i) => ({ idx: i, compId: `c${i}`, length: 300 })), endpoints: [{ side: "A", label: "X1", wireIdxs: [0, 1, 2] }, { side: "B", label: "X2", wireIdxs: [3, 4, 5, 6] }],
      splices: [{ id: "s1", ends: [0, 1, 2].map((idx) => ({ idx, side: "B" })).concat([3, 4, 5, 6].map((idx) => ({ idx, side: "A" }))) }],
      spl: { enabled: true, tutMat: "t1", tut: "30" },
    },
  },
  ...extra,
});
export const figSpliceCtx = (extra: FigOp = {}) => ({ config: spliceConfig(extra), generator: { type: "splice", branch: "С1", method: "sleeve" } });
export const figSplice = (): FigOp => ({ type: "splice", code: "PRS_SPLICE", components: [{ art: "Гильза ГСИ 2,5–6", unit: "Шт." }] });
export const figSpliceGap = (): FigOp => ({ type: "splice", code: "PRS_SPLICE", components: [] });
export const figSpliceStrip = { a: true, lenA: "6,0" };

// ---------- Ветвь X1 «А6»: рукав, трубка и метка на проводах колодки (рисунки 07 и 08) ----------
const BRANCH = "X1 «А6»";
const BRANCH_WIRES = [W("W1 красный 0,5", 420, 40, { pins: [1] }), W("W2 чёрный 0,5", 380, 40, { pins: [2] }), W("W4 жёлтый 0,2", 260, 40, { pins: [3] }), W("W5 зелёный 0,2", 140, 40, { pins: [4] })];
const insTermOp = (): FigOp => ({ type: "insTerm", code: "INS_terminal", connector: "X1", connector_article: "DS1071-04F", housing: HOUSING4, fields: { wires: BRANCH_WIRES, pinout: true } });
const insTermGen = (): FigOp => ({ type: "insTerm", branch: BRANCH });
const MARK_TUBE = "ТУТ 4,8/2,4 белая";
const markOp = (rows: FigOp[]): FigOp => ({ type: "insTut", code: "INS_TUT", components: [], fields: { markPlaces: rows } });
const markGen = (): FigOp => ({ type: "insTut", markTube: true, branch: BRANCH, label: `Надеть метки ${BRANCH} — «А6»` });
const MARK_ROW = { target: "Ветвь X1", text: "А6", material: MARK_TUBE, place: "30 мм от колодки", qty: "1", length: "12" };

type DocCase = { op: FigOp; ctx: () => { config: FigOp; generator: FigOp; branch: unknown } };
/** Документ из операций и строк генератора; рисуется операция `at` (с 0). */
function docCase(ops: FigOp[], gens: FigOp[], at: number): DocCase {
  const operations = ops.map((op, i) => ({ position: i + 1, ...op })), document = { build_config: { ops: gens }, operations };
  return { op: operations[at], ctx: () => etkFigContext(document, operations[at], FIG_BATCH) as never };
}
const wrapCase = (gen: FigOp, comp: FigOp[]): DocCase => docCase([insTermOp(), markOp([MARK_ROW]), { type: "insWrap", code: "INS_TUT", components: comp }],
  [insTermGen(), markGen(), { type: "insWrap", branch: BRANCH, ...gen }], 2);
export const DOC_CASES: Record<string, () => DocCase> = {
  "08-zashchita-normal": () => wrapCase({ wrapKind: "tube", wrapArt: "Трубка ПВХ Ø 8 прозрачная", wrapLen: "120" }, [{ art: "Трубка ПВХ Ø 8 прозрачная", unit: "М." }]),
  "08-zashchita-opletka": () => wrapCase({ wrapKind: "braid", wrapArt: "Оплётка 8 мм", wrapLen: "150" }, [{ art: "Оплётка 8 мм", unit: "М." }]),
  "08-zashchita-gofra": () => wrapCase({ wrapKind: "corrugated", wrapArt: "Гофра ПП Ø 10", wrapLen: "80" }, [{ art: "Гофра ПП Ø 10", unit: "М." }]),
  "08-zashchita-gap": () => wrapCase({ wrapKind: "tube" }, []),
  "07-trubka-metka-normal": () => docCase([insTermOp(), markOp([MARK_ROW])], [insTermGen(), markGen()], 1),
  "07-trubka-metka-gap": () => docCase([insTermOp(), markOp([{ target: "Ветвь X1", text: "", material: "", place: "", qty: "1" }])], [insTermGen(), markGen()], 1),
  "07-trubka-ttk": () => docCase([insTermOp(), { type: "heatTut", code: "HEAT_TTK_short", components: [], fields: {} }],
    [insTermGen(), { type: "heatTut", branch: BRANCH, harness: true, tutArt: "ТТК 12/4", tutName: "ТТК 12/4 чёрная" }], 1),
};

// ---------- 07 по данным самой карты: ни снимка генератора (`gen_state`), ни `branch`, ни строк генератора ----------
const TUT = "ТУТ 3/1,5 белая";
const cutWireOp = (): FigOp => ({ type: "cutWireStrip", code: "CUT_WIRE", fields: { wires: [W("ПВС 0,5 красный", 300, 1), W("ПВС 0,5 чёрный", 300, 1)] } });
const cutTutOp = (rows: Array<[string, number]>): FigOp => ({ type: "cutTut", code: "CUT_TUT_short", result: rows.map(([name, norm]) => ({ name, norm: String(norm), unit: "Шт." })) });
const semis = (...names: string[]) => names.map((name, i) => ({ name, norm: "40", unit: "Шт.", source: /—\s*\d+ шт$/.test(name) ? `ПФ 1.${i + 1}` : "операция 03" }));
/** Документ без `build_config` (или с одними строками меток операций) и без ветвей: рисуется операция `at` (с 0), блоки маршрута — `blocks` (позиции с 1). */
function plainCase(ops: FigOp[], blocks: Array<{ ops: number[]; label: string }>, at: number, gens?: FigOp[], config: FigOp = {}): DocCase {
  const operations = ops.map((op, i) => ({ position: i + 1, ...op }));
  const document = { operations, route: { blocks: blocks.map((block, i) => ({ key: `pf-${i}`, name: `ПФ ${block.label}`, ...block })) }, ...(gens ? { build_config: { ops: gens, ...config } } : {}) };
  return { op: operations[at], ctx: () => etkFigContext(document, operations[at], FIG_BATCH) as never };
}
const SOLDER_X3 = (): FigOp => ({ type: "solderConn", code: "SDR_XT", connector: "Пайка", connector_article: "XT-02M", fields: { wires: [W("ПВС 0,5 красный", 300, 1), W("ПВС 0,5 чёрный", 300, 1)] } });
const WIRES_SEMI = "ПВС 0,5 красный, чёрный — 2 шт";
const MARK_PRINT = (): FigOp => ({ type: "cutTut", code: "PRINT_MARK", fields: { marks: [
  { text: "А6", material: "ТУТ 4,8/2,4 белая", place: "25 мм от конца", length: "15", qty: "1" },
  { text: "В3", material: "ТУТ 4,8/2,4 белая", place: "у гильзы С1", length: "15", qty: "1" },
  { text: "ЖД-1", material: "ТУТ 4,8/2,4 белая", place: "", length: "30", qty: "1" }] } });
Object.assign(DOC_CASES, {
  "07-trubka-doc-provoda": () => plainCase([cutWireOp(), cutTutOp([[`${TUT} — 8 мм`, 160], [`${TUT} — 12 мм`, 40]]),
    { type: "insTut", code: "INS_TUT", side: "под пайку", semis: semis(WIRES_SEMI, "ТУТ 3/1,5 — 4 шт"), fields: {} }], [{ ops: [1], label: "1.1" }, { ops: [2], label: "1.2" }, { ops: [3], label: "2" }], 2),
  "07-trubka-doc-usadka-razem": () => plainCase([cutWireOp(), cutTutOp([[`${TUT} — 8 мм`, 160]]),
    { type: "insTut", code: "INS_TUT", side: "под пайку", semis: semis(WIRES_SEMI, "ТУТ 3/1,5 — 4 шт"), fields: {} }, SOLDER_X3(),
    { type: "heatTut", code: "HEAT_TYT_short", side: "на пайке", semis: semis("Провода припаяны к разъёму"), fields: {} }],
  [{ ops: [1], label: "1.1" }, { ops: [2], label: "1.2" }, { ops: [3, 4, 5], label: "2" }], 4),
  "07-trubka-doc-srostok": () => plainCase([{ type: "cutWireStrip", code: "CUT_WIRE", fields: { wires: [W("ПВС 0,5 красный", 300, 1), W("ПВС 0,5 чёрный", 300, 1), W("ПВС 0,35 жёлтый", 300, 1), W("ПВС 0,35 зелёный", 300, 1)] } },
    cutTutOp([["ТУТ 6/2 прозрачная — 30 мм", 40]]),
    { type: "splice", code: "PRS_HKИ/НВИ/РПИ", components: [{ art: "ГС-2.5", unit: "Шт." }], semis: semis("ПВС 0,5 красный, чёрный — 2 шт", "ПВС 0,35 жёлтый, зелёный — 2 шт") },
    { type: "insTut", code: "INS_TUT", side: "под пайку", semis: semis("Провода опрессованы гильзой"), fields: { shrinkMaterials: [{ article: "ТУТ 6/2 прозрачная", name: "ТУТ 6/2 прозрачная" }] } }],
  [{ ops: [1], label: "1.1" }, { ops: [2], label: "1.2" }, { ops: [3, 4], label: "2" }], 3, [{ type: "cutWireStrip" }, { type: "cutTut" }, { type: "splice", label: "Сросток С1 опрессовкой гильзой — 1 шт по 4 провода" }, { type: "insTut", label: "Надеть трубку на сросток С1 — 1 шт" }]),
  "07-trubka-doc-metki": () => plainCase([cutWireOp(), MARK_PRINT(),
    { type: "insTut", code: "INS_TUT", side: "маркировка", semis: semis(WIRES_SEMI, "Маркировка «А6» — 1 шт", "Маркировка «В3» — 1 шт", "Маркировка «ЖД-1» — 1 шт"), fields: {} }],
  [{ ops: [1], label: "1.1" }, { ops: [2], label: "1.2" }, { ops: [3], label: "2" }], 2, [{ type: "cutWireStrip" }, { type: "cutTut" }, { type: "insTut", markTube: true, label: "Надеть трубки: маркировка «А6»; маркировка «В3»; маркировка «ЖД-1»" }]),
  "07-trubka-doc-gap": () => plainCase([{ type: "insTut", code: "INS_TUT", side: "на жгут", semis: [], fields: { shrinkMaterials: [{ article: TUT, name: TUT }] } }], [{ ops: [1], label: "1" }], 0),
});

const spliceDoc = (semisNames: string[], gen: FigOp, components: FigOp[], strip = true): DocCase => plainCase([cutWireOp(), { type: "splice", code: "PRS_HKИ/НВИ/РПИ", components, semis: semis(...semisNames) }],
  [{ ops: [1], label: "1.1" }, { ops: [2], label: "2" }], 1, [{ type: "cutWireStrip" }, { type: "splice", ...gen }], strip ? { strip: { a: true, lenA: "6" } } : {});
Object.assign(DOC_CASES, {
  "06-srostok-doc-odin": () => spliceDoc(["ПВС 0,5 красный, чёрный — 2 шт", "ПВС 0,35 жёлтый — 1 шт"], { label: "Сросток С1 опрессовкой гильзой — 1 шт по 3 провода: ГС-2.5 ×1", units: 1, method: "sleeve", sleeves: [{ art: "ГС-2.5", count: 1 }] }, [{ art: "ГС-2.5", unit: "Шт." }]),
  "06-srostok-doc-neskolko": () => spliceDoc(["ПВС 0,5 красный ×1, чёрный ×2 — 3 шт", "ПВС 0,35 жёлтый, зелёный — 2 шт"], { label: "Сростки С1, С2 опрессовкой гильзой — 2 шт по 3, 4 провода: ГС-2.5 ×2", units: 2, method: "sleeve", sleeves: [{ art: "ГС-2.5", count: 2 }] }, [{ art: "ГС-2.5", unit: "Шт." }]),
  "06-srostok-doc-gap": () => spliceDoc(["ПВС 0,5 красный, чёрный — 2 шт"], { label: "Сростки С1, С2 опрессовкой гильзой — 2 шт", units: 2, method: "sleeve" }, [], false),
});

/** Сростки с настоящим составом (`fields.spliceSets` — его дописывает сервер при чтении документа). */
export const SPLICE_SETS = [
  { name: "X10", size: 5, ends: [
    { side: "A", wire: "ПВАМ 0,5 красный", color: "красный", to: "X1:2" }, { side: "A", wire: "ПВАМ 0,5 чёрный", color: "чёрный", to: "X1:3" }, { side: "A", wire: "ПВАМ 0,35 жёлтый", color: "жёлтый", to: "X2:1" },
    { side: "B", wire: "ПВАМ 0,5 зелёный", color: "зелёный", to: "С2" }, { side: "B", wire: "ПВАМ 0,5 синий", color: "синий", to: "хвост" }] },
  { name: "X9", size: 5, ends: [
    { side: "A", wire: "ПВАМ 0,35 красный", color: "красный", to: "X1:4" }, { side: "A", wire: "ПВАМ 0,35 чёрный", color: "чёрный", to: "X1:5" },
    { side: "B", wire: "ПВАМ 0,35 жёлтый", color: "жёлтый", to: "X2:2" }, { side: "B", wire: "ПВАМ 0,35 зелёный", color: "зелёный", to: "X2:3" }, { side: "B", wire: "ПВАМ 0,35 белый", color: "белый", to: "X2:4" }] },
  { name: "X8", size: 3, ends: [
    { side: "A", wire: "ПВАМ 0,5 красный", color: "красный", to: "X3:1" },
    { side: "B", wire: "ПВАМ 0,5 чёрный", color: "чёрный", to: "X3:2" }, { side: "B", wire: "ПВАМ 0,5 синий", color: "синий", to: "" }] },
  { name: "X7", size: 2, ends: [{ side: "A", wire: "ПВАМ 0,5 красный", color: "красный", to: "" }, { side: "B", wire: "ПВАМ 0,5 чёрный", color: "чёрный", to: "" }] },
];
const spliceSetsDoc = (sets: FigOp[], label: string): DocCase => {
  const base = spliceDoc(["ПВАМ 0,5 красный — 1 шт"], { label, units: sets.length, method: "sleeve", sleeves: [{ art: "ГС-2.5", count: sets.length }] }, [{ art: "ГС-2.5", unit: "Шт." }]);
  return { ...base, op: { ...base.op, fields: { spliceSets: sets } } };
};
Object.assign(DOC_CASES, {
  "06-srostok-sets-odin": () => spliceSetsDoc(SPLICE_SETS.slice(0, 1), "Сросток X10 опрессовкой гильзой — 1 шт по 5 проводов: ГС-2.5 ×1"),
  "06-srostok-sets-neskolko": () => spliceSetsDoc(SPLICE_SETS, "Сростки X10, X9, X8, X7 опрессовкой гильзой — 4 шт: ГС-2.5 ×4"),
});

const wrapDoc = (semisNames: string[], cut: Array<[string, number]>, wrap: FigOp, withWires = true): DocCase => plainCase([cutWireOp(), cutTutOp(cut), ...(withWires ? [SOLDER_X3()] : []),
  { type: "insWrap", code: "INS_TUT", semis: [{ name: "Трубка усажена", norm: "40", unit: "Шт.", source: "операция 03" }, ...semis(...semisNames)], fields: {}, ...wrap }],
  [{ ops: [1], label: "1.1" }, { ops: [2], label: "1.2" }, { ops: withWires ? [3, 4] : [3], label: "2" }], withWires ? 3 : 2);
Object.assign(DOC_CASES, {
  "08-zashchita-doc-trubka": () => wrapDoc(["Трубка ПВХ Ø 8 прозрачная 120 мм — 1 шт"], [["Трубка ПВХ Ø 8 прозрачная — 120 мм", 40]], { connector: "X1 «А6»" }),
  "08-zashchita-doc-opletka": () => wrapDoc(["Оплётка 8 мм — 1 шт"], [["Оплётка 8 мм — 150 мм", 40]], {}, false),
  "08-zashchita-doc-gap": () => wrapDoc([], [], { connector: "X1 «А6»" }),
});

// ---------- 5. Пайка на разъём: двухконтактный X3 со знаками, провода W1/W2, ТУТ ждёт ----------
const HOUSING_X3 = { title: "Разъём DS1070-02M", art: "DS1070-02M", pitch: 2.54, rows: 1, cols: 2, n: 2, kind: "grid", color: "#2b2b2b", latch: "none", cavity: "round", labels: ["+", "−"], grid: [[1, 2]], round: null, conf: "high", note: "" };
const solderOp = (extra: FigOp = {}, wires: FigOp[] = [W("W1 красный 0,5", 420, 1, { pins: [1] }), W("W2 чёрный 0,5", 380, 1, { pins: [2] })]): FigOp => ({
  type: "solderConn", code: "SDR_XT", connector: "X3", connector_article: "DS1070-02M", housing: HOUSING_X3,
  components: [{ art: "ТУТ 3/1,5 белая", unit: "Шт." }], fields: { wires, strip: { a: true, lenA: "4,0" }, pinout: true }, ...extra });
export const figSolder = (): FigOp => solderOp();
export const figSolderGap = (): FigOp => solderOp({ housing: { ...HOUSING_X3, labels: null }, components: [], fields: { wires: [W("W1 красный 0,5", 420, 1, { pins: [1] }), W("W2 чёрный 0,5", 380, 1, {})], pinout: true } });

export const FIG_CTX: Record<string, () => { config: FigOp; generator: FigOp }> = {
  "06-srostok-normal": () => figSpliceCtx({ strip: figSpliceStrip }), "06-srostok-gap": () => figSpliceCtx(),
};
for (const [name, make] of Object.entries(DOC_CASES)) { FIG_CTX[name] = () => make().ctx(); }
export const FIG_CASES: Record<string, () => FigOp> = {
  "05-pajka-normal": figSolder, "05-pajka-gap": figSolderGap,
  ...Object.fromEntries(Object.entries(DOC_CASES).map(([name, make]) => [name, () => make().op])),
  "06-srostok-normal": figSplice, "06-srostok-gap": figSpliceGap,
  "01-rezka-normal": figCut, "01-rezka-gap": figCutGap,
  "02-obzhim-normal": figCrimp, "02-obzhim-calc": figCrimpCalc, "02-obzhim-gap": figCrimpGap,
  "03-izol-nakonechnik-normal": figLug, "03-izol-nakonechnik-gap": figLugGap,
  "04-kolodka-normal": figHousing, "04-kolodka-gap": figHousingGap, "04-kolodka-20-normal": figHousing20, "04-kolodka-20-gap": figHousing20Gap,
  "09-rezka-trubok-normal": figTubeCut, "09-rezka-trubok-gap": figTubeCutGap,
};
