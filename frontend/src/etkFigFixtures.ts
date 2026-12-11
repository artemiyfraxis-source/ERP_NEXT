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
