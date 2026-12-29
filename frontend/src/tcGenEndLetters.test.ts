// @vitest-environment node
// @ts-ignore — типы node в проекте не подключены; эталон пишется только намеренно (TC_LETTERS_GOLDEN_OUT)
import { writeFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { autoConfig, generatorData, refsFromRecords, type BatchBom, type BatchRefs } from "./tcGenBatch";
import { harness663, harness663Wrap, harness708k5, harnessKb14, D663, W } from "./tcGenComplex663.fixture";
import { addEndpoint, coaxLayersText_, complexByHand, emptyRework, emptyState, END_LETTERS_AB_, endLetterRu_, endLettersAB_, endNameOf_, convertRules_, GEN_RULES_,
  GEN_RULES_LETTERS_, initState, jacketCoreText_, makeGen, newMarkRows_, sideRu_, updateEndpoint, withEndNames_, type Comp, type GenData, type GenState, type TerRec, type Tmpl } from "./tcGenLogic";
import { pickData, pickHarness, REF_NOW } from "./tcGenOpsPick.fixture";
import { DS, DSA, fullHarness, harness } from "./tcGenRealHarness.fixture";
import { assignPinJoined } from "./tcGenSplices";
import { laceDefault_, laceEnds_ } from "./tcGenTrunk";
import { planFromGenerator } from "./generatorToHarness";
import { comparableConfig, formConfig, restorable, rulesFromConfig, stateFromConfig } from "./genConfigRestore";
import { genParams } from "./manualLogic";
import { pinoutScheme } from "./PinoutLinks";
import { pinoutEnds, pinoutRecord, pinUnits } from "./pinoutCheck";
import { genCards, schemeArt } from "./routeCards";
import { deriveRoute, type RouteOp } from "./routeLogic";
import { collectChecks } from "./tcGenCheck";
import { markRowsByConnectors, mergeMarkRows, newMarkRow } from "./tcGenMarks";
import { lMinusMissing } from "./terDbSave";
import { lugCrimpsTooEarly } from "./test/lugOrder";

/*
 * Правила генератора 7 (22.12): концы провода «А» / «Б». Выданные карты (правила 6 и ниже) — те же байты сборки и операций:
 * эталон ниже снят кодом main, не веткой: 20 форм (120 отпечатков) — a77a806f0 до правок, ещё 7 форм с «topology-lugs» по
 * «wire-marks» (42) — чистая выгрузка main 361ad2497 (`git archive`), где и прежние 120 сошлись
 * (TC_LETTERS_GOLDEN_OUT=<файл> npx vitest run src/tcGenEndLetters.test.ts пишет новый — только намеренно). Формы — фикстуры генератора (межплатная, сложная, ствол, коакс, FAKRA, доработка).
 */

/** `extra` — тексты формы вне сборки (формула длины реза с припусками концов). */
type Case = { D: GenData; S: GenState; extra?: (gen: ReturnType<typeof makeGen>) => unknown };
type Ref = { templates: GenData["templates"]; ops: GenData["ops"] };
const withRef = (D: GenData, ref: Ref): GenData => ({ ...D, templates: ref.templates, ops: [...(D.ops || []), ...ref.ops] });
const at = (S: GenState, rules: number | null): GenState => {
  const next = { ...S };
  if (rules === null) delete next.genRules; else next.genRules = rules;
  return next;
};

// ── Ствол и бандаж (как tcGenTrunk.test.ts); провод и разъём с «В» в марке — буква марки не конец провода. ──
const C = (id: string, type: string, art: string, qty: number | string, unit = ""): Comp => ({ id, type, name: art, art, qty, ...(unit ? { unit } : {}) });
const TRUNK_KIT: Comp[] = [
  C("k0", "Соед", "РШ-6В", 8), C("k1", "Терминал", "КТ-16", 48), C("k2", "Провод", "МПО 1,0 600 В", 37.2, "м"),
  C("k3", "Др", "Трубка ТВ-40 15мм белая", 1.2), C("k4", "Др", "Трубка ТВ-40 6мм белая", 5.6), C("k5", "Др", "Нитки", 1, "шт"),
];
const TRUNK_TEMPLATES: Tmpl[] = ([
  ["cut-wire-auto", "CUT_WIRE_auto | Резка", "Резка"], ["prs-terminal-auto", "PRS_TERMINAL_auto | Опрессовка терминалов", "Опрессовка терминалов"],
  ["ins-terminal", "INS_terminal_2,54-6,3 | Монтаж терминалов", "Монтаж терминалов"], ["cut-tut-long", "CUT_TUT_long | Резка линейных материалов", "Резка линейных материалов"],
  ["cut-tut-short", "CUT_TUT_short | Резка", "Резка"], ["ins-tut", "INS_TUT | Монтаж", "Монтаж"], ["heat-tyt-short", "HEAT_TYT_short | Усадка", "Усадка"],
  ["ins-lace", "INS_LACE | Нитяной бандаж", "Монтаж"], ["ins-tut-long", "INS_TUT_long | Монтаж длинной трубки", "Монтаж"],
] as const).map(([id, title, category]) => ({ id, title, category }));
const TRUNK_TER: TerRec = { article: "КТ-16", step: "4,2", strip: "3", lPlus: "5", lMinus: "", applicator: "", awgFrom: "", awgTo: "", mm2From: "0,5", mm2To: "1,5",
  fields: { terArticle: "КТ-16", terSeries: "РШ" } };
const TRUNK_D: GenData = {
  assemblyInfo: { "Индекс": "КБ9", "Наименование": "Кабельная сборка Пример-4", "Кол-во": "8" }, templates: TRUNK_TEMPLATES,
  ops: [{ opNumber: "INS_TUT", opName: "Монтаж", tOp: "3", tPrep: "120", tMachine: "0" }, { opNumber: "INS_TUT_long", opName: "Монтаж длинной трубки", tOp: "3", tPrep: "120", tMachine: "0" }],
  coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [], components: TRUNK_KIT, terRecords: [TRUNK_TER],
};
function trunkForm(end: "both" | "sideA" | "sideB"): GenState {
  const D = TRUNK_D;
  let S = complexByHand(initState(D));
  S = { ...S, markRows: [], mark: false, hs: { ...S.hs, enabled: false } };
  while (S.endpoints.filter((e) => e.side === "A").length < 4) S = addEndpoint(S, "A");
  while (S.endpoints.filter((e) => e.side === "B").length < 4) S = addEndpoint(S, "B");
  S = { ...S, wires: [{ idx: 0, compId: "k2", length: 1520, qty: 24 }], nextWireIdx: 1, advancedLength: true };
  const side = (s: "A" | "B") => S.endpoints.filter((e) => e.side === s).map((e) => e.id);
  const [as, bs] = [side("A"), side("B")];
  [...as, ...bs].forEach((ep, i) => {
    S = updateEndpoint(D, S, ep, { connId: "k0" });
    // Одно обозначение на двух сторонах (X1 → X1): название операции получает сторону.
    S = updateEndpoint(D, S, ep, { label: `X${(i % 4) + 1}` });
  });
  as.forEach((ep, k) => { for (let p = 1; p <= 6; p++) S = assignPinJoined(D, S, ep, 0, k * 6 + p - 1, p); });
  bs.forEach((ep, k) => { for (let p = 1; p <= 6; p++) S = assignPinJoined(D, S, ep, 0, k * 6 + p - 1, p); });
  as.forEach((ep) => { S = updateEndpoint(D, S, ep, { braidLen: "1400" }); });
  S = { ...S, wrap: { enabled: true, slots: S.wrap.slots.map((slot, i) => (i === 0 ? { mat: "k4", kind: "braid" as const, len: "5600" }
    : i === 1 ? { mat: "k3", kind: "braid" as const, len: "1200", where: "trunk" as const } : { ...slot, mat: "" })) } };
  return { ...S, lace: { ...laceDefault_(), end } };
}

// ── Коаксиал (831К. КБ1, как tcGenSerial.test.ts) ──
const COAX_D: GenData = {
  components: [
    { id: "k", type: "Кабель", name: "RG58C/U", art: "RG58C/U", qty: 0.51 },
    { id: "a", type: "Соед", name: "SMA-C58P", art: "SMA-C58P", qty: 1 },
    { id: "b", type: "Соед", name: "SMA-C58P", art: "SMA-C58P-B", qty: 1 },
    { id: "t", type: "ТУТ", name: "ТУТ 6/3 чёрная", art: "ТУТ 6/3 чёрная", qty: 0.04 },
  ],
  assemblyInfo: { "Индекс": "КБ1", "Наименование": "Кабельная сборка SMA-Male to SMA-Male RG58C/U 500mm" },
  projectNo: "831К.", itemIndex: "КБ1", ops: [],
  templates: ["CUT_COAX+2strip", "CUT_COAX_auto", "STRIP_COAX_auto", "PRINT_MARK_TUBE", "CUT_TUT_short", "SDR_COAX_pin", "SDR_COAX_housing", "INS_TUT",
    "INS_SLEEVE_coax", "INS_housing_COAX", "PRS_SLEEVE_coax", "PRS_PIN_coax", "HEAT_TYT_short", "CTRL_VSWR_coax"].map((code) => ({ id: code, title: `${code} | ${code}`, category: "Прочее" })),
  terRecords: [], coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [],
};
const coaxForm = (patch: Partial<GenState["coax"]>): GenState => { const S = initState(COAX_D); return { ...S, coax: { ...S.coax, ...patch } }; };

// ── FAKRA (708К., как tcGenFakra.test.ts) ──
const T = (code: string, category: string) => ({ id: code, title: `${code} | ${category}`, category });
const FAKRA_CODES = ["CUT_COAX_auto", "CUT_COAX+2strip", "CUT_TUT_short", "PRINT_MARK_TUBE", "INS_TUT", "INS_SLEEVE_coax", "STRIP_COAX_auto", "PRS_SLEEVE_coax",
  "HEAT_TYT_short", "HEAT_TTK_short", "CTRL_VSWR_coax",
  "INS_FAKRA_ST_PREP", "STRIP_FAKRA_ST", "PRS_FAKRA_ST_PIN", "INS_FAKRA_ST_CONTACT", "PRS_FAKRA_ST_SHIELD", "INS_FAKRA_ST_HOUSING", "INS_FAKRA_ST_SEAL",
  "INS_FAKRA_RA_PREP", "STRIP_FAKRA_RA", "PRS_FAKRA_RA_PIN", "INS_FAKRA_RA_CONTACT", "PRS_FAKRA_RA_SHIELD", "PRS_FAKRA_RA_CAP", "INS_FAKRA_RA_HOUSING",
  "INS_HFM_PREP", "STRIP_HFM", "PRS_HFM_PIN", "INS_HFM_CONTACT", "PRS_HFM_SHIELD", "INS_HFM_HOUSING", "PRS_HFM_SUPPORT",
  "INS_FAKRA_BH_PREP", "STRIP_FAKRA_BH", "SDR_FAKRA_BH_PIN", "INS_FAKRA_BH_CONTACT", "PRS_FAKRA_BH_SHIELD", "HEAT_FAKRA_BH_TTK"];
const coaxRow = (art: string, type: string, l1: string, l2: string, l3: string, pin: string) => ({
  "Артикул": art, "Тип/Серия": type, "Провод": "RTK 031", "L1": l1, "L2": l2, "L3": l3, "Тип пина": pin, "Тип экрана": "обжим",
});
const FAKRA_REFS: BatchRefs = {
  templates: FAKRA_CODES.map((code) => T(code, "Операция")),
  op: FAKRA_CODES.map((opNumber) => ({ opNumber, opName: opNumber, tOp: "10", tPrep: "60", tMachine: "1" })), ter: [], wire_dia: [],
  coax: [
    coaxRow("59K13O-1M4A4", "FAKRA-HF прямой", "9,7", "4,6", "3,0", "обжим"),
    coaxRow("59K25H-1M4A4", "FAKRA-HF угловой", "11,6", "6,4", "1,7", "обжим"),
    coaxRow("2FA1-NZSP-C30E2", "FAKRA Gen2 панельный", "2,7", "1,0", "8,5", "пайка"),
    { ...coaxRow("AMK11D-1M4Z5-Z", "HFM Quad", "13", "5,55", "2,1", "обжим"), "Наименование": "Корпус на 4 канала с контактами" },
  ],
  kab_coax: [{ "Кабель": "RTK 031", D1: "0,81", D2: "2,1", D3: "3,2" }],
};
const c = (type: string, art: string, qty: number | string) => ({ id: `${type}-${art}`, type, name: art, art, qty });
const bom = (index: string, name: string, components: BatchBom["components"]): BatchBom => ({ index, name, run: "15", part_qty: "15", components, calc_ops: [] });
const straight = (n: number) => [c("Разъем", "59Z163-003-Z", n), c("Разъем", "59K13o-1M4A4", n), c("Разъем", "59K14B-1M4/50", n), c("Разъем", "59Z163-000/51", n)];
const tutMarks = [c("ТУТ", "ТУТ 4/2мм, прозрачная", "0.18"), c("Маркировка", "Маркировка", 3)];
const FAKRA_BOMS: Record<string, BatchBom> = {
  "fakra-kb1": bom("КБ1", "Кабельная сборка 122664/AA  120907/AA Camera 14 → Splitter B", [
    ...straight(1), c("Разъем", "59Z006-T00-Z", 1), c("Разъем", "59K25H-1M4A4", 1), ...tutMarks, c("Кабель", "RTK 031", "4.8")]),
  "fakra-kb28": bom("КБ28", "Кабельная сборка 122663/AA  120898/AA Camera 3 → Splitter A", [
    c("Разъем", "2FA1-NZSP-C30E2", 1), ...straight(1), c("ТТК", "ТТК 6/2мм, черная", "0.06"), c("ТУТ", "ТУТ 4/2мм, прозрачная", "0.18"), c("Кабель", "RTK 031", "10.05")]),
  "fakra-kb3": bom("КБ3", "Кабельная сборка 122666/AA  120961/AA Splitter A V1-4 → HPC", [c("Разъем", "AMK11D-1M4Z5-Z", 2), ...tutMarks, c("Кабель", "RTK 031", "5")]),
};
const fakraCase = (key: string, cutStrip: boolean): Case => {
  const D = generatorData(refsFromRecords(FAKRA_REFS), FAKRA_BOMS[key]);
  const S = initState(D); // выбор выданных тогда карт: метки на трубке, КСВН у каждой (новая карта с 29.12 — лента, без КСВН)
  return { D, S: { ...S, coax: { ...S.coax, fakraCutStrip: cutStrip, markMaterial: "tube", vswrMode: "all" } } };
};

// ── Доработка давальческого изделия: зачистка и лужение обоих концов ──
const REWORK_D: GenData = {
  components: [{ id: "incoming", art: "ДИ-1", name: "Давальческое изделие", type: "Изделие", qty: 2.5 }],
  assemblyInfo: { "Индекс": "КБ13", "Наименование": "Доработанное изделие" }, partQty: 99,
  templates: ["CUT_WIRE_hand", "STRIP_WIRE", "SDR_tin", "INS_MARK"].map((code) => ({ id: code, title: `${code} | Операция`, category: "Операция" })),
  ops: [{ opNumber: "CUT_WIRE_hand", opName: "Резка", tOp: "6", tPrep: "30", tMachine: "" }],
  terRecords: [], coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [],
};
const reworkForm = (): GenState => ({ ...emptyState(), tab: "rework" as const,
  rework: { ...emptyRework(), compId: "incoming", length: "250", quantity: "10", treatment: "tin" as const, stripLen: "5", ends: "AB" as const } });

// ── Семейства, которых нет в формах выше (ревью #1569): наконечники, кабель в оболочке, трубки на срезе оболочки, пайка с
//    припусками, разные размеры разделки сторон, метка с настоящим обозначением «Б1». ──
/** Подготовка концов по раскладке: наконечники на концах МГТФ; кабель 3 жилы с экраном — разъём, сросток, незадействованная жила. */
function topologyLugs(): Case {
  const base = harness663();
  return { D: D663, S: { ...base, tails: [], measureMode: "cut", topology: { version: 1, ends: [
    { end: { idx: W.mgtf, unit: 0, side: "A" }, at: { kind: "lug", material: { art: "НВИ 1-4", name: "Наконечник НВИ" }, crimp: "lug", strip: "4" } },
    { end: { idx: W.mgtf, unit: 0, side: "B" }, at: { kind: "lug", material: { art: "НШВИ 0,5-8", name: "Наконечник НШВИ" }, crimp: "ferrule", strip: "7" } }] } } };
}
function topologyCable(): Case {
  const base = harness663();
  const D = { ...D663, components: [...D663.components, C("scr", "Кабель", "LiYCY 3x0,25 экран", 0.5, "м")] };
  const ends = (["A", "B"] as const).map((side, i) => ({ end: { idx: 0, unit: 0, side }, at: { kind: "pin" as const, epId: "a1", pin: i + 1 } }));
  return { D, S: { ...base, endpoints: base.endpoints.filter((e) => e.id === "a1"), tails: [], rotor: false, measureMode: "cut",
    wires: [{ idx: 0, compId: "scr", qty: 1, cores: 3, length: 100 }], nextWireIdx: 1,
    splices: [{ id: "s1", ends: [{ idx: 0, unit: 1, side: "A" }, { idx: 0, unit: 1, side: "B" }] }], spl: { ...base.spl, enabled: true, count: "1", wires: "2" },
    topology: { version: 1, ends } } };
}
/** «Межплатная», кабель 4 жилы в оболочке (как tcGenSleeves.test.ts): трубка на срез оболочки с двух сторон; `solder` — В под пайку. */
function sheathed(opts: { rotor: boolean; solder?: boolean }): Case {
  const D: GenData = {
    components: [C("c1", "Соед", "I-DS1071-SCB01X5", 2), C("t1", "Терминал", "T-DS1071-SC600", opts.solder ? 4 : 8), C("w1", "Провод", "UL2575 26AWG", 0.42), C("h1", "ТУТ", "ТУТ 6/3мм", 0.06),
      ...(opts.solder ? [C("d1", "Соед", "DB-9F", 1)] : [])],
    assemblyInfo: { "Индекс": "КБ1", "Наименование": "Кабель TC-BLS-5-BLS-5-400-RLB", "Кол-во": "50" }, templates: [], ops: [], coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [], cableRecords: [],
    terRecords: [{ article: "T-DS1071-SC600", step: "2.54", strip: "3.5", lPlus: "5", lMinus: "3", applicator: "M21/A14", awgFrom: "", awgTo: "", mm2From: "", mm2To: "" }],
  };
  let S: GenState = { ...initState(D), tab: "inter", rotor: opts.rotor, drawingLength: 400, sharedLengthText: "400", measureMode: "inner" };
  const b = S.endpoints.find((e) => e.side === "B")!;
  if (opts.solder) S = updateEndpoint(D, S, b.id, { connId: "d1", method: "solder", methodAuto: false, termId: "", solderStrip: "4", solderAllow: "6", jacket: "35" });
  return { D, S, extra: (gen) => [gen.cutLengthInfo(), gen.sleeveWarning_()] };
}
/** Коаксиал пайкой в D-sub (как tcGenCoaxDsub.test.ts): размеры разделки сторон разные, оплётка В — на контакты. */
function coaxDsub(): Case {
  const D: GenData = {
    components: [C("cab", "Кабель", "РК 50-2-11", 3), C("conn", "Соед", "DHS-26M", 2), C("tut", "ТУТ", "ТУТ 2/1мм, черная", 0.12)],
    assemblyInfo: { "Индекс": "КБ1", "Наименование": "Кабель" }, ops: [], terRecords: [], coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [], cableRecords: [],
    templates: [["tw", "TWST_SHILED | Скрутка экрана", "Разделка"], ["cc", "CUT_COAX+2strip | Резка с разделкой коаксиала", "Резка"], ["cw", "CUT_WIRE+2strip | Резка с зачисткой", "Резка"], ["sd", "SDR_DB | Пайка D-sub", "Пайка"]]
      .map(([id, title, category]) => ({ id, title, category })),
  };
  let S: GenState = { ...initState(D), tab: "inter", rotor: true, wires: [{ idx: 0, compId: "cab", length: 500, qty: 6 }], nextWireIdx: 1, drawingLength: 500 };
  for (const e of S.endpoints.slice()) S = updateEndpoint(D, S, e.id, { connId: "conn" });
  for (const e of S.endpoints.slice()) S = updateEndpoint(D, S, e.id, { method: "solder", methodAuto: false, solderStrip: e.side === "A" ? "3" : "5", jacket: e.side === "A" ? "20" : "15", shieldStrip: "8", solderAllow: "4",
    ...(e.side === "B" ? { shieldContacts: "20, 21" } : {}) });
  return { D, S, extra: (gen) => gen.cutLengthInfo() };
}
/** Сторона В без обозначения, а «Б1» — обозначение другого разъёма по чертежу: метка указывает на него и по прежним правилам
 *  не переименовывается (ревью #1569, байты выданной карты). */
function markNamedB1(): Case {
  const { D, S } = { D: DSA, S: fullHarness() };
  const a1 = S.endpoints.find((e) => e.side === "A")!;
  return { D, S: { ...S, mark: true, endpoints: S.endpoints.map((e) => (e.id === a1.id ? { ...e, label: "Б1" } : e.side === "B" ? { ...e, label: "" } : e)),
    markRows: [newMarkRow({ target: "Разъём Б1 (SMR-02V-B)", text: "Б1", material: "Маркировка \"C\" 4/2мм", place: "conn", qty: "1", len: "15" }), newMarkRow({ target: "Разъём Б2 (из чертежа)", text: "Б2", place: "conn", qty: "1" })] } };
}
/** Метки на проводах «откуда → куда»: надпись конца берёт метка его разъёма (В1 — без обозначения). */
function wireMarksOn(): Case {
  const S = fullHarness();
  return { D: DSA, S: { ...S, endpoints: S.endpoints.map((e) => (e.side === "B" ? { ...e, label: "" } : e)), mark: true,
    markRows: [newMarkRow({ target: "Разъём В1 (I-DS1071-SCB01X3)", text: "В1", place: "conn", qty: "1" }), newMarkRow({ target: "Разъём В2 (I-DS1071-SCB02X3)", text: "Питание", place: "conn", qty: "1" })],
    wireMarks: { enabled: true, kind: "tube", mat: "", len: "", dist: "" } }, extra: (gen) => gen.wireMarkList_() };
}

const FORMS: Array<{ name: string; build: () => Case }> = [
  { name: "pick", build: () => { const D = pickData(REF_NOW); return { D, S: pickHarness(D) }; } },
  { name: "pick-general", build: () => { const D = pickData(REF_NOW); return { D, S: pickHarness(D, { general: true }) }; } },
  { name: "663", build: () => ({ D: withRef(D663, REF_NOW), S: harness663() }) },
  { name: "663-wrap", build: () => ({ D: withRef(D663, REF_NOW), S: harness663Wrap() }) },
  { name: "kb14", build: () => { const { D, S } = harnessKb14(); return { D: withRef(D, REF_NOW), S }; } },
  { name: "708k5", build: () => { const { D, S } = harness708k5(); return { D: withRef(D, REF_NOW), S }; } },
  { name: "713k4", build: () => ({ D: DSA, S: fullHarness() }) },
  { name: "713k4-sleeve", build: () => ({ D: DSA, S: fullHarness(DSA, "sleeve") }) },
  { name: "real-splices", build: () => ({ D: DS, S: harness(DS) }) },
  { name: "trunk-both", build: () => ({ D: TRUNK_D, S: trunkForm("both") }) },
  { name: "trunk-sideB", build: () => ({ D: TRUNK_D, S: trunkForm("sideB") }) },
  { name: "coax", build: () => ({ D: COAX_D, S: coaxForm({}) }) },
  { name: "coax-separate", build: () => ({ D: COAX_D, S: coaxForm({ stripMode: "separate", pinB: "внутри корпуса", coverB: "обжим" }) }) },
  { name: "coax-strip-b", build: () => { const S = coaxForm({ stripMode: "separate", stripB: true }); return { D: COAX_D, S: { ...S, coax: { ...S.coax, sideB: null } } }; } },
  { name: "coax-shields", build: () => ({ D: COAX_D, S: coaxForm({ stripMode: "separate", shieldB: "пайка", pinA: "обжим" }) }) },
  { name: "fakra-kb1", build: () => fakraCase("fakra-kb1", false) },
  { name: "fakra-kb1-machine", build: () => fakraCase("fakra-kb1", true) },
  { name: "fakra-kb28", build: () => fakraCase("fakra-kb28", false) },
  { name: "fakra-kb3", build: () => fakraCase("fakra-kb3", false) },
  { name: "rework", build: () => ({ D: REWORK_D, S: reworkForm() }) },
  { name: "topology-lugs", build: topologyLugs },
  { name: "topology-cable", build: topologyCable },
  { name: "sheathed", build: () => sheathed({ rotor: false }) },
  { name: "sheathed-rotor-solder", build: () => sheathed({ rotor: true, solder: true }) },
  { name: "coax-dsub", build: coaxDsub },
  { name: "mark-named-b1", build: markNamedB1 },
  { name: "wire-marks", build: wireMarksOn },
];
const OLD_RULES: Array<number | null> = [null, 2, 3, 4, 5, 6];

/** Отпечаток строки (FNV-1a, 2 × 32 бита), как tcGenOpsPickIssued. */
function digest(text: string): string {
  let a = 0x811c9dc5, b = 0x01000193 ^ 0x5bd1e995;
  for (let i = 0; i < text.length; i++) {
    const ch = text.charCodeAt(i);
    a = Math.imul(a ^ ch, 0x01000193) >>> 0;
    b = Math.imul(b ^ ch, 0x5bd1e995) >>> 0;
  }
  return a.toString(16).padStart(8, "0") + b.toString(16).padStart(8, "0");
}
/** Всё, что генератор отдаёт карте: сборка (build_config), операции, предупреждения формы. */
function output(form: Case) {
  const gen = makeGen(form.D, form.S);
  let cfg: unknown;
  try { cfg = gen.buildConfig(); } catch (e) { cfg = { error: String((e as Error).message) }; }
  return { cfg, ops: gen.getActiveOps(), warnings: gen.validate().warnings, ...(form.extra ? { extra: form.extra(gen) } : {}) };
}
function snapshot(): Record<string, string> {
  const out: Record<string, string> = {};
  for (const form of FORMS) for (const rules of OLD_RULES) {
    const base = form.build();
    out[`${form.name} · правила ${rules ?? "—"}`] = digest(JSON.stringify(output({ ...base, S: at(base.S, rules) })));
  }
  return out;
}

const GOLDEN: Record<string, string> = {
  "pick · правила —": "898ff47d42335a24",
  "pick · правила 2": "5e492962db39b2b9",
  "pick · правила 3": "4605b865d811206c",
  "pick · правила 4": "37cee5d4164caa07",
  "pick · правила 5": "b79e4f2a70b4d8a9",
  "pick · правила 6": "4887bf7f7cd73126",
  "pick-general · правила —": "c821b8fac2ef03af",
  "pick-general · правила 2": "479286bf2c807e66",
  "pick-general · правила 3": "dea0e5ec8b163c6b",
  "pick-general · правила 4": "d7956b61b3907408",
  "pick-general · правила 5": "a2fc5a3bccc5173e",
  "pick-general · правила 6": "528e2760dc342e57",
  "663 · правила —": "3b7404150ba881fc",
  "663 · правила 2": "f45e0841e959c3d0",
  "663 · правила 3": "1523f36a501ff885",
  "663 · правила 4": "d3626c6f739d89ae",
  "663 · правила 5": "87fbfc986ede1cb3",
  "663 · правила 6": "50c89f0528701b9c",
  "663-wrap · правила —": "e1897f41f796b4ec",
  "663-wrap · правила 2": "dfcb425f86c59d48",
  "663-wrap · правила 3": "f77102bc32526b3d",
  "663-wrap · правила 4": "5c4f060d8050080e",
  "663-wrap · правила 5": "c79865739ef4b958",
  "663-wrap · правила 6": "03cc8230dfbef7fb",
  "kb14 · правила —": "070b250f1fcb5224",
  "kb14 · правила 2": "c84ebd1e63a3bb0d",
  "kb14 · правила 3": "77417445ef40d2b0",
  "kb14 · правила 4": "c978396021aa7d33",
  "kb14 · правила 5": "29b1c2f7a7d89c36",
  "kb14 · правила 6": "bec927084f88b2c5",
  "708k5 · правила —": "44bdccbe9c1b655b",
  "708k5 · правила 2": "6fdfd5f1c371451e",
  "708k5 · правила 3": "9081ea7686e76253",
  "708k5 · правила 4": "8ed443cb5b6d5ab8",
  "708k5 · правила 5": "3913dc0890f1b87d",
  "708k5 · правила 6": "6e6c69012e436b56",
  "713k4 · правила —": "7746e4931f8b14ce",
  "713k4 · правила 2": "1a4ec6483fa82e5b",
  "713k4 · правила 3": "6e622f7fb6964b3e",
  "713k4 · правила 4": "6e622f7fb6964b3e",
  "713k4 · правила 5": "6e622f7fb6964b3e",
  "713k4 · правила 6": "1702c1b118b3139e",
  "713k4-sleeve · правила —": "30b6f8ed4dc30ade",
  "713k4-sleeve · правила 2": "c8ee3dae6ea880fb",
  "713k4-sleeve · правила 3": "f91d2cb51b6a1986",
  "713k4-sleeve · правила 4": "f91d2cb51b6a1986",
  "713k4-sleeve · правила 5": "f91d2cb51b6a1986",
  "713k4-sleeve · правила 6": "60052bf3b9c10b96",
  "real-splices · правила —": "50550948288b1b8d",
  "real-splices · правила 2": "c4792dcb55ba4810",
  "real-splices · правила 3": "1c47cdd22aff3fe1",
  "real-splices · правила 4": "1c47cdd22aff3fe1",
  "real-splices · правила 5": "1c47cdd22aff3fe1",
  "real-splices · правила 6": "96873b4ab222dd9d",
  "trunk-both · правила —": "11d2d65e517370e7",
  "trunk-both · правила 2": "0d0c8372a0b07e21",
  "trunk-both · правила 3": "b2546f97fae2af6a",
  "trunk-both · правила 4": "e9d8a3d5ec3812b2",
  "trunk-both · правила 5": "df62f14f7683fbf4",
  "trunk-both · правила 6": "da53a2b57ab13366",
  "trunk-sideB · правила —": "11d2d65e517370e7",
  "trunk-sideB · правила 2": "7878bb7a57c27501",
  "trunk-sideB · правила 3": "e0cf6adfd7933ea2",
  "trunk-sideB · правила 4": "f5adca5944c25d82",
  "trunk-sideB · правила 5": "24877b97692b20b4",
  "trunk-sideB · правила 6": "0ebe9dc1815c9ba6",
  "coax · правила —": "7311300545b16cf2",
  "coax · правила 2": "83f8a5c6acb7139f",
  "coax · правила 3": "9f52c7a7e89f9b0e",
  "coax · правила 4": "9f52c7a7e89f9b0e",
  "coax · правила 5": "9f52c7a7e89f9b0e",
  "coax · правила 6": "c3a362996a7fa38e",
  "coax-separate · правила —": "063dd2fb8da802b8",
  "coax-separate · правила 2": "075d59d817ef7d85",
  "coax-separate · правила 3": "e06a55535e10b1a0",
  "coax-separate · правила 4": "e06a55535e10b1a0",
  "coax-separate · правила 5": "e06a55535e10b1a0",
  "coax-separate · правила 6": "4b883f0d488397c8",
  "coax-strip-b · правила —": "6d0e712fc3d2d032",
  "coax-strip-b · правила 2": "c12a50848dc3e037",
  "coax-strip-b · правила 3": "35a6fa9513d213ae",
  "coax-strip-b · правила 4": "35a6fa9513d213ae",
  "coax-strip-b · правила 5": "35a6fa9513d213ae",
  "coax-strip-b · правила 6": "d3bc9a13318aa82e",
  "coax-shields · правила —": "53637f78a2ef35a5",
  "coax-shields · правила 2": "565df56de9ae87e4",
  "coax-shields · правила 3": "74805952eded3189",
  "coax-shields · правила 4": "74805952eded3189",
  "coax-shields · правила 5": "74805952eded3189",
  "coax-shields · правила 6": "1c8115caee5f5855",
  "fakra-kb1 · правила —": "03665b41ad8d79c6",
  "fakra-kb1 · правила 2": "79e2103afb1ca283",
  "fakra-kb1 · правила 3": "25a27557691cc76a",
  "fakra-kb1 · правила 4": "25a27557691cc76a",
  "fakra-kb1 · правила 5": "25a27557691cc76a",
  "fakra-kb1 · правила 6": "25a27557691cc76a",
  "fakra-kb1-machine · правила —": "31079d5f57446056",
  "fakra-kb1-machine · правила 2": "22ad0ab476c4e28b",
  "fakra-kb1-machine · правила 3": "e37114c7e84253f6",
  "fakra-kb1-machine · правила 4": "e37114c7e84253f6",
  "fakra-kb1-machine · правила 5": "e37114c7e84253f6",
  "fakra-kb1-machine · правила 6": "e37114c7e84253f6",
  "fakra-kb28 · правила —": "2a72e003c9c561e8",
  "fakra-kb28 · правила 2": "34874f46a90f15b1",
  "fakra-kb28 · правила 3": "4dd7a72d497e8524",
  "fakra-kb28 · правила 4": "4dd7a72d497e8524",
  "fakra-kb28 · правила 5": "4dd7a72d497e8524",
  "fakra-kb28 · правила 6": "4dd7a72d497e8524",
  "fakra-kb3 · правила —": "27304a258bf4e4d2",
  "fakra-kb3 · правила 2": "ddbf39e21a084937",
  "fakra-kb3 · правила 3": "dcbcb5033b40a2e6",
  "fakra-kb3 · правила 4": "dcbcb5033b40a2e6",
  "fakra-kb3 · правила 5": "dcbcb5033b40a2e6",
  "fakra-kb3 · правила 6": "dcbcb5033b40a2e6",
  "rework · правила —": "66eae2816ca8d4ba",
  "rework · правила 2": "5589a7cef81f4c57",
  "rework · правила 3": "7da905194c6ddfaa",
  "rework · правила 4": "7da905194c6ddfaa",
  "rework · правила 5": "7da905194c6ddfaa",
  "rework · правила 6": "7da905194c6ddfaa",
  "topology-lugs · правила —": "7beff396a72b2ed5",
  "topology-lugs · правила 2": "c9cbdb60212cc2b5",
  "topology-lugs · правила 3": "39575c8b8e892ba0",
  "topology-lugs · правила 4": "39575c8b8e892ba0",
  "topology-lugs · правила 5": "39575c8b8e892ba0",
  "topology-lugs · правила 6": "39575c8b8e892ba0",
  "topology-cable · правила —": "2d9760a78dd8e942",
  "topology-cable · правила 2": "3b82d61e49ab7d0d",
  "topology-cable · правила 3": "a29e8f6fea5e269c",
  "topology-cable · правила 4": "a29e8f6fea5e269c",
  "topology-cable · правила 5": "a29e8f6fea5e269c",
  "topology-cable · правила 6": "a29e8f6fea5e269c",
  "sheathed · правила —": "d21bbac6da293bfd",
  "sheathed · правила 2": "10ab3e61657035c8",
  "sheathed · правила 3": "b7acb95be5e471c8",
  "sheathed · правила 4": "b7acb95be5e471c8",
  "sheathed · правила 5": "b7acb95be5e471c8",
  "sheathed · правила 6": "b7acb95be5e471c8",
  "sheathed-rotor-solder · правила —": "f533f9e0bbd5982d",
  "sheathed-rotor-solder · правила 2": "afb40407ca4851c0",
  "sheathed-rotor-solder · правила 3": "d9d27c1d5a711a3a",
  "sheathed-rotor-solder · правила 4": "d9d27c1d5a711a3a",
  "sheathed-rotor-solder · правила 5": "9c656a4772fedf5e",
  "sheathed-rotor-solder · правила 6": "d9d27c1d5a711a3a",
  "coax-dsub · правила —": "8b7861a249eb205f",
  "coax-dsub · правила 2": "c8b6a39d37830852",
  "coax-dsub · правила 3": "987a46ac94cf0203",
  "coax-dsub · правила 4": "987a46ac94cf0203",
  "coax-dsub · правила 5": "987a46ac94cf0203",
  "coax-dsub · правила 6": "ae5d2920825a268f",
  "mark-named-b1 · правила —": "57458b47ccbe5014",
  "mark-named-b1 · правила 2": "0b90fff672c51f15",
  "mark-named-b1 · правила 3": "d6b4d0254f778de8",
  "mark-named-b1 · правила 4": "d6b4d0254f778de8",
  "mark-named-b1 · правила 5": "01e27b370a2d0dfc",
  "mark-named-b1 · правила 6": "b7a0e26382b0ecc0",
  "wire-marks · правила —": "bb1686462d7ba61b",
  "wire-marks · правила 2": "46e1cac31236f5aa",
  "wire-marks · правила 3": "798dc3aee9c8c2d3",
  "wire-marks · правила 4": "798dc3aee9c8c2d3",
  "wire-marks · правила 5": "d732f44cc021c6af",
  "wire-marks · правила 6": "9e372034f9d5933b",
};

describe("выданные карты (правила 6 и ниже): сборка и операции — байт в байт как до правил 7", () => {
  const now = snapshot();
  // @ts-ignore — process без типов node
  const out = process.env.TC_LETTERS_GOLDEN_OUT as string | undefined;
  if (out) writeFileSync(out, JSON.stringify(now, null, 1) + "\n");
  it("эталон покрывает все формы и версии правил", () => {
    expect(Object.keys(now).sort()).toEqual(Object.keys(GOLDEN).sort());
  });
  // Форма эталона и правда даёт свои операции — иначе она молча перестала бы их проверять.
  const FAMILY: Record<string, RegExp[]> = {
    "topology-lugs": [/^Зачистка под наконечник .+ — конец В, 7 мм$/, /^Опрессовка наконечника .+ — конец В$/],
    "topology-cable": [/^Разделка оболочки кабеля 1, конец В/, /^Подготовка экрана кабеля 1, конец В/, /^Обрезка и изоляция незадействованных жил кабеля 1, конец В/, /^Зачистка жил кабеля 1, конец В/, /^Зачистка жил под сросток, кабель 1, конец В/],
    "sheathed": [/^Резка ТУТ на место разделки А, В/, /^Надеть трубки \(стороны А и В\)/, /^Разделка кабеля под обжим В1/, /^Усадка ТУТ на месте разделки В/],
    "sheathed-rotor-solder": [/оболочка А 20 мм, В 35 мм/, /^Зачистка жил под пайку В1/, /^Пайка разъёма В1/, /^Сборка корпуса после пайки В1/],
    "coax-dsub": [/оболочка А 20 мм, В 15 мм/, /^Оплётки на контакты В1/, /^Пайка разъёма В1/],
    "mark-named-b1": [/^Надеть метки X1 «Б1»/, /«Б2»/],
    "wire-marks": [/«В1»/, /проводов/],
  };
  it.each(Object.keys(FAMILY))("форма «%s» содержит свои операции", (name) => {
    const base = FORMS.find((f) => f.name === name)!.build(), at6 = output({ ...base, S: at(base.S, 6) });
    for (const family of FAMILY[name]) expect(at6.ops.map((op) => op.label).filter((label) => family.test(label)), String(family)).not.toEqual([]);
    if (name === "sheathed-rotor-solder") expect(JSON.stringify(at6.extra)).toContain("L+ ст.А: 5, пайка ст.В: +6");
    if (name === "sheathed") expect(JSON.stringify(at6.extra)).toContain("L+ ст.В: 5");
    if (name === "wire-marks") expect((at6.extra as { rows: Array<{ textB: string }> }).rows.map((r) => r.textB)).toEqual(expect.arrayContaining([expect.stringMatching(/В1\.\d/), expect.stringMatching(/Питание\.\d/)]));
  });
  it.each(Object.keys(GOLDEN))("%s", (key) => {
    expect(now[key]).toBe(GOLDEN[key]);
  });
  it("ни у одной формы наконечник не обжимают раньше зачистки на его длину — и когда порядок операций сохранён задом наперёд", () => {
    const seen = new Set<string>();
    for (const form of FORMS) for (const rules of [null, 6, GEN_RULES_]) {
      const { D, S } = form.build(), own = at(S, rules), keys = makeGen(D, own).getActiveOps().map((op) => op.opKey);
      if (keys.some((key) => /^prsLug|^end\..+\.crimp$/.test(key))) seen.add(form.name);
      for (const opOrder of [[], keys, [...keys].reverse()]) expect([form.name, rules, lugCrimpsTooEarly(makeGen(D, { ...own, opOrder }))]).toEqual([form.name, rules, []]);
    }
    expect([...seen]).toContain("topology-lugs");
  });
});

// ── Правила 7: концы «А» / «Б» ──

/** Старый текст (правила 6) → ожидаемый по правилам 7: буква конца меняется только в закреплённых оборотах (сторона, конец,
 *  «(В)», «А и В», «ст.В», «разделки А, В», размеры «…, В 5 мм»). Марки кабелей, вольты и артикулы с «В» не трогаются. */
function toAB(text: string): string {
  return text
    .replace(/\((?:В|B)\)/gu, "(Б)")
    .replace(/А и В(?![\p{L}\d])/gu, "А и Б")
    .replace(/((?:[Сс]торон[аеуы]?|конец|конца|конце|ст\.|обжимом|зачисткой)\s?)(?:В|B)(?![\p{L}\d])/gu, "$1Б")
    .replace(/(разделки (?:А, )*)В(?![\p{L}\d])/gu, "$1Б")
    .replace(/(мм, )В( (?:\d|\?))/gu, "$1Б$2")
    .replace(/(на сторону: А — \d+, )В( —)/gu, "$1Б$2")
    // Имя конца без обозначения по чертежу: «В1» → «Б1» (ключ «В1» в данных — нет, см. KEY_FIELD).
    .replace(/(?<![\p{L}\d])В(\d)/gu, "Б$1");
}
/** Поля сборки, где лежит КЛЮЧ конца («А1»/«В1»): связи, распиновка, ключ операции. Они не меняются ни в какой версии правил. */
const KEY_FIELD = /(?:^|\.)(?:from|to)\.end$|(?:^|\.)epKey$|(?:^|\.)ends\[\d+\]\.end$/;
/** Сборка по правилам 7 против той же формы по правилам 6: ключи — байт в байт, тексты — с «Б» (toAB). Отличия — списком путей. */
function compareCfg(a: unknown, b: unknown, path = "", keys: string[] = [], out: string[] = []): { diffs: string[]; keys: string[] } {
  if (typeof a === "string" && typeof b === "string") {
    if (KEY_FIELD.test(path)) { keys.push(b); if (a !== b) out.push(`${path}: ключ ${a} → ${b}`); }
    else if (toAB(a) !== b) out.push(`${path}: «${a}» → «${b}»`);
  } else if (Array.isArray(a) && Array.isArray(b)) {
    if (a.length !== b.length) out.push(`${path}: длина ${a.length} → ${b.length}`);
    a.forEach((x, i) => compareCfg(x, b[i], `${path}[${i}]`, keys, out));
  } else if (a && b && typeof a === "object" && typeof b === "object") {
    const ka = Object.keys(a), kb = Object.keys(b);
    if (ka.join() !== kb.join()) out.push(`${path}: поля ${ka.join(",")} → ${kb.join(",")}`);
    ka.forEach((k) => compareCfg((a as Record<string, unknown>)[k], (b as Record<string, unknown>)[k], path ? `${path}.${k}` : k, keys, out));
  } else if (a !== b) out.push(`${path}: ${String(a)} → ${String(b)}`);
  return { diffs: out, keys };
}
/** «В» / «B» как буква конца в закреплённом обороте — того, чего по правилам 7 быть не должно. */
const OLD_END_LETTER = /\((?:В|B|A)\)|А и В(?![\p{L}\d])|(?:[Сс]торон[аеуы]?|конец|конца|конце|ст\.|обжимом|зачисткой|разделки(?: А,)?)\s?(?:В|B)(?![\p{L}\d])|мм, В (?:\d|\?)/u;
/** Одиночная «В» / «B», кроме вольт («600 В») и ключа конца «В1» (ключ не меняется: endKey_). */
const strayLetters = (text: string) => [...text.matchAll(/(?<![\p{L}\d.\-/])[ВB](?![\p{L}\d\-])/gu)]
  .filter((m) => !/\d\s$/.test(text.slice(0, m.index)));

type Built = { cfg: Record<string, unknown>; ops: Array<Record<string, unknown>>; warnings: string[] };
const builtAt = (form: Case, rules: number): Built => {
  // Правила 7 — переводом карты, как в форме («Перевести»).
  const out = output({ D: form.D, S: rules === 7 ? convertRules_(at(form.S, 6)) : at(form.S, rules) });
  return { cfg: out.cfg as Record<string, unknown>, ops: out.ops as unknown as Array<Record<string, unknown>>, warnings: out.warnings };
};
const texts = (b: Built) => [
  ...b.ops.flatMap((op) => [String(op.label ?? ""), String(op.cat ?? "")]),
  ...(((b.cfg.route as { blocks?: Array<{ name?: string }> } | undefined)?.blocks) || []).map((x) => String(x.name ?? "")),
].filter(Boolean);

describe("правила 7: концы провода «А» / «Б» во всех подписях", () => {
  it.each(FORMS.map((f) => f.name))("%s: подписи, категории и имена ПФ — те же, что по правилам 6, с «Б» вместо «В»", (name) => {
    const form = FORMS.find((f) => f.name === name)!.build();
    const old = builtAt(form, 6), now = builtAt(form, 7);
    expect(now.ops.map((o) => o.opKey)).toEqual(old.ops.map((o) => o.opKey));
    now.ops.forEach((op, i) => {
      expect(String(op.label ?? ""), String(op.opKey)).toBe(toAB(String(old.ops[i].label ?? "")));
      expect(String(op.cat ?? ""), String(op.opKey)).toBe(toAB(String(old.ops[i].cat ?? "")));
      // Ключи стороны не меняются: `side` — "A" / "B".
      expect(op.side, String(op.opKey)).toBe(old.ops[i].side);
    });
    for (const text of texts(now)) {
      expect(text).not.toMatch(OLD_END_LETTER);
      expect(strayLetters(text).map((m) => m[0]), text).toEqual([]);
    }
    // Сборка целиком: то же, что по правилам 6, кроме букв в текстах, метки правил и поля endLetters.
    const { genRules: _r6, ...cfg6 } = old.cfg;
    const { genRules: _r7, endLetters, ...cfg7 } = now.cfg;
    expect(endLetters).toBe("АБ");
    const cmp = compareCfg(cfg6, cfg7);
    expect(cmp.diffs).toEqual([]);
    // Ключи концов — «А<n>» / «В<n>», не «Б<n>».
    cmp.keys.forEach((key) => expect(key).toMatch(/^[АВ]\d+$/));
  });

  it("по правилам 7 буквы и правда меняются: резка с обжимом, коаксиал, FAKRA, ствол, доработка", () => {
    const labels = (name: string) => builtAt(FORMS.find((f) => f.name === name)!.build(), 7).ops.map((o) => String(o.label));
    expect(labels("713k4")).toEqual(expect.arrayContaining([
      "Резка с обжимом А (SYM-001T-P0.6) и зачисткой Б — 4 кабеля", "Резка с обжимом Б (T-DS1071-SC600) и зачисткой А — 3 кабеля",
      "Резка с обжимом А и Б (SYM-001T-P0.6 / T-DS1071-SC600) — 3 кабеля"]));
    expect(labels("coax")).toEqual(expect.arrayContaining(["Резка с разделкой (А и Б)", "Пайка центрального контакта (Б)", "Монтаж корпуса (Б)"]));
    expect(labels("coax-separate")).toContain("Разделка коаксиала (Б)");
    expect(labels("coax-strip-b")).toContain("Зачистка стороны Б (голый конец)");
    expect(labels("fakra-kb1")).toEqual(expect.arrayContaining(["Обжим центрального контакта (Б)", "Запрессовать крышку (Б)"]));
    expect(labels("fakra-kb1-machine")).toContain("Резка с разделкой (А и Б)");
    expect(labels("fakra-kb3")).toContain("Обжим центрального контакта ×4 (Б)");
    expect(labels("trunk-both")).toEqual(expect.arrayContaining(["Опрессовка терминалов X1…X4 × 4 (сторона Б)"]));
    expect(labels("trunk-sideB").find((l) => l.startsWith("Нитяной бандаж"))).toContain("на стволе со стороны Б (X1…X4)");
    expect(labels("rework")).toEqual(expect.arrayContaining(["Зачистка конца Б", "Лужение конца Б"]));
    const cats = builtAt(FORMS.find((f) => f.name === "pick")!.build(), 7).ops.map((o) => String(o.cat ?? ""));
    expect(cats).toEqual(expect.arrayContaining(["Опрессовка терминалов (Б)", "Монтаж терминалов (Б)"]));
  });

  it("марки кабелей, вольты и артикулы с «В» не меняются", () => {
    const now = builtAt(FORMS.find((f) => f.name === "trunk-both")!.build(), 7);
    const labels = now.ops.map((o) => String(o.label));
    expect(labels).toContain("Резка — МПО 1,0 600 В");
    expect(labels.some((l) => l.endsWith("— РШ-6В"))).toBe(true);
    expect(toAB("Резка — МПО 1,0 600 В, РШ-6В, ПВ-3, НВ4, SMA-C58P-B")).toBe("Резка — МПО 1,0 600 В, РШ-6В, ПВ-3, НВ4, SMA-C58P-B");
  });

  it("ключ конца «В1» (endKey_) не меняется в связях; имя для людей без обозначения — «Б1»", () => {
    const now = builtAt(FORMS.find((f) => f.name === "real-splices")!.build(), 7);
    expect(now.ops.map((o) => String(o.label))).toContain("Опрессовка терминалов Б1");
    expect(now.ops.map((o) => String(o.label))).not.toContain("Опрессовка терминалов В1");
    const ends = JSON.stringify(now.cfg.connections ?? now.cfg.pinout ?? "");
    expect(ends).toMatch(/"end":"В\d"/);
    expect(ends).not.toMatch(/"end":"Б\d"/);
  });

  it("endLetters — и тогда, когда метка правил опущена до 3 (нет INS_TUT_long); по правилам 6 поля нет", () => {
    const form = FORMS.find((f) => f.name === "713k4")!.build();
    expect(builtAt(form, 7).cfg).toMatchObject({ genRules: 3, endLetters: "АБ" });
    expect(builtAt(form, 6).cfg).toMatchObject({ genRules: 3 });
    expect(builtAt(form, 6).cfg).not.toHaveProperty("endLetters");
    const trunk = FORMS.find((f) => f.name === "trunk-both")!.build();
    expect(builtAt(trunk, 7).cfg).toMatchObject({ genRules: 7, endLetters: "АБ" });
  });

  it("карта, собранная с «А/Б» и меткой 3, пересобирается с ними же (S.endLetters)", () => {
    const form = FORMS.find((f) => f.name === "713k4")!.build();
    const reopened = makeGen(form.D, { ...form.S, genRules: 3, endLetters: END_LETTERS_AB_ });
    const cfg = reopened.buildConfig() as Record<string, unknown>;
    expect(cfg).toMatchObject({ genRules: 3, endLetters: "АБ" });
    expect(JSON.stringify(cfg)).toBe(JSON.stringify(builtAt(form, 7).cfg));
  });

  it("«Перевести на новые правила» называет смену букв концов", () => {
    const form = FORMS.find((f) => f.name === "trunk-both")!.build();
    const rows = makeGen(form.D, at(form.S, 6)).rulesDiff_();
    expect(rows).toContainEqual(expect.objectContaining({ what: "Буквы концов провода в подписях", before: "А и В", after: "А и Б", path: "endLetters" }));
  });

  it("буква для человека и ключ — разные функции; размеры разделки и бандаж пишут букву стороны", () => {
    expect([endLetterRu_("A", true), endLetterRu_("B", true), endLetterRu_("B", false), sideRu_("B")]).toEqual(["А", "Б", "В", "В"]);
    expect(endLettersAB_({ genRules: GEN_RULES_LETTERS_ })).toBe(true);
    expect(endLettersAB_({ genRules: 6 })).toBe(false);
    expect(GEN_RULES_).toBe(7);
    expect(coaxLayersText_({ a: "20", b: "15" }, { a: "", b: "" }, { a: "", b: "" }, "Б")).toBe("оболочка А 20 мм, Б 15 мм");
    expect(jacketCoreText_({ a: "20", b: "20" }, { a: "3", b: "5" })).toBe("оболочка 20 мм, жилы А 3 мм, В 5 мм");
    expect(laceEnds_("Б").find(([value]) => value === "sideB")?.[1]).toBe("Конец трубки со стороны Б");
    expect(laceEnds_().find(([value]) => value === "sideB")?.[1]).toBe("Конец трубки со стороны В");
  });
});

describe("правила 7: подпись с «Б», справочник с «(В)» — операция находит ту же карту, строку БД.ОП и категорию", () => {
  // Карта и строка БД.ОП — в сборке (build_config.ops), у операции формы их нет.
  const cfgOps = (b: Built) => (b.cfg.ops as Array<Record<string, unknown>> | undefined) || [];
  const picked = (b: Built) => cfgOps(b).map((op) => [op.opKey, op.type, op.templateId, op.opNum, op.tOp, op.tPrep, op.tMachine].join(" | "));
  it.each(["713k4", "713k4-sleeve", "pick", "coax", "coax-separate", "fakra-kb1", "fakra-kb1-machine", "fakra-kb3", "trunk-both", "trunk-sideB"])(
    "%s: карты и нормы — как по правилам 6", (name) => {
      const form = FORMS.find((f) => f.name === name)!.build();
      expect(picked(builtAt(form, 7))).toEqual(picked(builtAt(form, 6)));
    });

  it("карта по категории справочника «Опрессовка терминалов (В)» / «Монтаж терминалов (В)» находится и по «(Б)» операции", () => {
    // Справочник без кодов PRS_TERMINAL_auto / INS_terminal: опрессовка и монтаж ищутся по категории со стороной.
    const sided: Tmpl[] = ["А", "В"].flatMap((s) => [
      { id: `prs-${s}`, title: `PRS_HAND | Опрессовка терминалов (${s})`, category: `Опрессовка терминалов (${s})` },
      { id: `ins-${s}`, title: `INS_HAND | Монтаж терминалов (${s})`, category: `Монтаж терминалов (${s})` }]);
    const D: GenData = { ...TRUNK_D, templates: [...TRUNK_D.templates.filter((t) => !/^(prs-terminal-auto|ins-terminal)$/.test(t.id)), ...sided] };
    const S = trunkForm("both");
    const old = builtAt({ D, S }, 6), now = builtAt({ D, S }, 7);
    const terms = (b: Built) => cfgOps(b).filter((op) => op.type === "prsTerm" || op.type === "insTerm");
    const cats = (b: Built) => b.ops.filter((op) => op.type === "prsTerm" || op.type === "insTerm").map((op) => String(op.cat));
    expect(terms(now).length).toBeGreaterThan(0);
    expect(cats(now)).toEqual(expect.arrayContaining(["Опрессовка терминалов (Б)", "Монтаж терминалов (Б)"]));
    terms(now).forEach((op) => expect(op.templateId, String(op.opKey)).toMatch(/^(prs|ins)-[АВ]$/));
    expect(picked(now)).toEqual(picked(old));
  });

  it("FAKRA: карты справочника со стороной в названии («STRIP_COAX_auto | Разделка (В)») — те же по правилам 7", () => {
    const refs: BatchRefs = { ...FAKRA_REFS, templates: [...FAKRA_REFS.templates.filter((t) => t.id !== "STRIP_COAX_auto"),
      { id: "STRIP_COAX_autoА", title: "STRIP_COAX_auto | Разделка (А)", category: "Разделка" },
      { id: "STRIP_COAX_autoВ", title: "STRIP_COAX_auto | Разделка (В)", category: "Разделка" }] };
    const D = generatorData(refsFromRecords(refs), FAKRA_BOMS["fakra-kb1"]);
    const S = initState(D);
    expect(picked(builtAt({ D, S }, 7))).toEqual(picked(builtAt({ D, S }, 6)));
  });
});

describe("правила 7: имя конца для людей — «А<n>» / «Б<n>», ключ в данных — «А<n>» / «В<n>»", () => {
  /** Все строки сборки, кроме ключей концов (KEY_FIELD), — с путём. */
  const strings = (value: unknown, path = "", out: Array<[string, string]> = []): Array<[string, string]> => {
    if (typeof value === "string") { if (!KEY_FIELD.test(path)) out.push([path, value]); }
    else if (Array.isArray(value)) value.forEach((x, i) => strings(x, `${path}[${i}]`, out));
    else if (value && typeof value === "object") Object.entries(value).forEach(([k, v]) => strings(v, path ? `${path}.${k}` : k, out));
    return out;
  };
  const OLD_NAME = /(?<![\p{L}\d])В\d+/u;
  it.each(["713k4", "713k4-sleeve", "real-splices", "pick", "663", "coax", "coax-separate", "fakra-kb1", "fakra-kb3", "trunk-both", "trunk-sideB"])(
    "%s: ни в подписях, категориях, именах ПФ, таблицах концов и предупреждениях нет «В<n>»; ключи — «А<n>»/«В<n>»", (name) => {
      const form = FORMS.find((f) => f.name === name)!.build();
      const now = builtAt(form, 7);
      const texts7 = [...strings(now.cfg), ...now.ops.flatMap((op, i) => [[`op${i}.label`, String(op.label ?? "")], [`op${i}.cat`, String(op.cat ?? "")]] as Array<[string, string]>),
        ...now.warnings.map((w, i) => [`warning${i}`, w] as [string, string])];
      expect(texts7.filter(([, text]) => OLD_NAME.test(text))).toEqual([]);
      const keys = compareCfg(builtAt(form, 6).cfg, now.cfg).keys;
      keys.forEach((key) => expect(key).toMatch(/^[АВ]\d+$/));
    });
  it("по правилам 6 имена — прежние «В<n>» (выданные карты не меняются)", () => {
    const old = builtAt(FORMS.find((f) => f.name === "real-splices")!.build(), 6);
    expect(old.ops.map((o) => String(o.label))).toContain("Опрессовка терминалов В1");
  });
  it("ключи связей в сборке по правилам 7 есть и стоят на «В<n>»", () => {
    const form = FORMS.find((f) => f.name === "713k4")!.build();
    const keys = compareCfg(builtAt(form, 6).cfg, builtAt(form, 7).cfg).keys;
    expect(keys.some((key) => /^В\d+$/.test(key))).toBe(true);
    expect(keys.some((key) => /^Б/.test(key))).toBe(false);
  });
  it("имя из ключа: endNameOf_", () => {
    expect([endNameOf_("В12", true), endNameOf_("В12", false), endNameOf_("А3", true)]).toEqual(["Б12", "В12", "А3"]);
  });
});

describe("имя конца «Б1» — везде, где его читают; ключ «В1» — везде, где по нему ищут", () => {
  const form = (name: string) => FORMS.find((f) => f.name === name)!.build();
  const gens = (name: string) => { const { D, S } = form(name); return ([6, 7] as const).map((rules) => { const s = at(S, rules); return { D, S: s, gen: makeGen(D, s) }; }); };
  const schemeOf = (gen: ReturnType<typeof makeGen>, S: GenState) => {
    const ops = gen.getActiveOps();
    const route: RouteOp[] = ops.map((op, i) => ({ position: i + 1, key: op.opKey, type: op.type, code: op.tmplHint || "", ...(op.side ? { side: op.side as "A" | "B" } : {}), label: op.label, minutes: 0 }));
    return { ops, route, ends: pinoutEnds(gen, S), units: pinUnits(gen, S) };
  };

  it.each(["pick", "713k4", "real-splices", "663", "trunk-both"])("%s: распиновка (pinout) в сборке — та же запись, что по правилам 6; имя — отдельным полем", (name) => {
    const [old, now] = gens(name);
    expect(pinoutRecord(now.gen, now.S)).toEqual(pinoutRecord(old.gen, old.S));
    const ends = pinoutEnds(now.gen, now.S);
    expect(ends.map((e) => e.key)).toEqual(pinoutEnds(old.gen, old.S).map((e) => e.key));
    ends.forEach((e) => { expect(e.key).toMatch(/^[АВ]\d+$/); expect(e.name).toBe(e.key.replace("В", "Б")); });
    pinoutEnds(old.gen, old.S).forEach((e) => expect(e.name).toBe(e.key));
  });

  it("схема связей формы получает имя «Б<n>» рядом с ключом «В<n>»; по правилам 6 имени нет — печатается ключ", () => {
    const [old, now] = gens("pick").map(({ gen, S }) => pinoutScheme(pinoutEnds(gen, S), pinUnits(gen, S), {}, {}).connectors as Array<{ key: string; name?: string; side: string }>);
    expect(now.map((c) => c.key)).toEqual(old.map((c) => c.key));
    now.filter((c) => c.side === "B").forEach((c) => { expect(c.key).toMatch(/^В\d+$/); expect(c.name).toBe(c.key.replace("В", "Б")); });
    old.forEach((c) => expect(c).not.toHaveProperty("name"));
  });

  it("подпись разъёма, скопированная в сборку без обозначения по чертежу (партия обжима, «× N», таблица концов), — имена, не ключи", () => {
    const labelsAt = (rules: number) => FORMS.flatMap(({ build }) => {
      const { D, S } = build();
      const cfg = makeGen(D, { ...at(S, rules), endpoints: S.endpoints.map((e) => ({ ...e, label: "" })) }).buildConfig() as { ops?: Array<{ ep?: { label?: string }; groupEnds?: Array<{ label?: string; other?: string }> }> };
      return (cfg.ops || []).flatMap((op) => [op.ep?.label || "", ...(op.groupEnds || []).flatMap((r) => [r.label || "", r.other || ""])]).filter(Boolean);
    });
    const [old, now] = [labelsAt(6), labelsAt(7)];
    expect(old.some((l) => /^В\d+(, В\d+)+$/.test(l))).toBe(true);
    expect(now.some((l) => /^Б\d+(, Б\d+)+$/.test(l))).toBe(true);
    expect(now.filter((l) => /(?<![\p{L}\d])В\d/u.test(l))).toEqual([]);
    expect(now).toEqual(old.map(toAB));
  });

  it("схема ПФ формы: провода «А1:1 → Б1:1», торцы «Б1 · …», стадии «Сторона Б»; по правилам 6 — как было", () => {
    const [old, now] = gens("pick").map(({ gen, S }) => { const s = schemeOf(gen, S); return schemeArt(s.ops, s.ends, s.units, {}, null); });
    expect(JSON.stringify(old)).toMatch(/→ В\d+:/);
    expect(JSON.stringify(now)).toMatch(/→ Б\d+:/);
    expect(JSON.stringify(now)).not.toMatch(/(?<![\p{L}\d])В\d/u);
    const [coaxOld, coaxNow] = gens("fakra-kb1").map(({ gen, S }) => schemeOf(gen, S).route);
    expect(genCards(deriveRoute(coaxOld), coaxOld).cards.map((c) => c.title)).toContain("Сторона В собрана");
    expect(genCards(deriveRoute(coaxNow), coaxNow, "Б").cards.map((c) => c.title)).toContain("Сторона Б собрана");
    const inter: RouteOp[] = [["cutWire", "cutWire", undefined], ["prsTermA1", "prsTerm", "A"], ["insTermA1", "insTerm", "A"], ["prsTermB1", "prsTerm", "B"], ["insTermB1", "insTerm", "B"]]
      .map(([key, type, side], i) => ({ position: i + 1, key: key!, type: type!, code: "", ...(side ? { side: side as "A" | "B" } : {}), label: key!, minutes: 0 }));
    expect(genCards(deriveRoute(inter), inter, "Б").cards.map((c) => c.title)).toContain("Обжатые провода, сторона Б");
    expect(genCards(deriveRoute(inter), inter).cards.map((c) => c.title)).toContain("Обжатые провода, сторона В");
  });

  it("замечания: «Нет L− в БД.ТЕР» и чертёж из генератора называют «Б<n>», по правилам 6 — «В<n>»", () => {
    const [old, now] = gens("real-splices").map(({ D, S }) => {
      const bare = { ...D, terRecords: [] }, s = { ...S, measureMode: "outer" as const, endpoints: S.endpoints.map((e) => ({ ...e, label: "" })) };
      return [...lMinusMissing(makeGen(bare, s), s), ...planFromGenerator(bare, s).warnings].join("\n");
    });
    expect(old).toMatch(/В1 \(/); expect(old).toMatch(/В1: терминала/); expect(old).not.toMatch(/Б\d/);
    expect(now).toMatch(/Б1 \(/); expect(now).toMatch(/Б1: терминала/); expect(now).not.toMatch(/(?<![\p{L}\d])В\d/u);
  });

  it("«Ручная сборка»: строка параметров — по `endLetters` операции", () => {
    const op = { side: "B", strip: { a: true, lenA: "4", b: true, lenB: "6" } };
    expect(genParams({ ...op, endLetters: "АБ" })).toBe("сторона Б · зачистка А 4, Б 6 мм");
    expect(genParams(op)).toBe("сторона В · зачистка А 4, В 6 мм");
  });

  it("поле формы: ищется по подписи с ключом, человеку названо именем; название операции после «:» не трогается", () => {
    const [old, now] = gens("real-splices");
    expect(now.gen.fieldText_("Зачистка В1")).toBe("Зачистка Б1");
    expect(now.gen.fieldText_("Ветвь по КД В2, мм")).toBe("Ветвь по КД Б2, мм");
    expect(now.gen.fieldText_("Операция, сек/шт: Монтаж — провод В1")).toBe("Операция, сек/шт: Монтаж — провод В1");
    expect(old.gen.fieldText_("Зачистка В1")).toBe("Зачистка В1");
    const b1 = now.S.endpoints.find((e) => e.side === "B" && e.method === "crimp")!;
    const bad = { ...now.S, endpoints: now.S.endpoints.map((e) => (e.id === b1.id ? { ...e, stripLen: "4 5" } : e)) };
    expect(makeGen(now.D, bad).validate()).toMatchObject({ field: expect.stringMatching(/^Зачистка В\d$/), error: expect.stringMatching(/^Поле «Зачистка Б\d»/) });
  });

  it("предупреждение «вне диапазона терминала Б» ведёт к полю с ключом «Терминал В1»", () => {
    const row = (side: string) => collectChecks({ warnings: [`• «НВ4» (0,5 мм²) вне диапазона терминала ${side} «SXH» (0,08–0,2 мм²)`] }).find((x) => x.title === "Провод не подходит к контакту")!;
    expect(row("Б")).toMatchObject({ target: { kind: "field", label: "Терминал В1" }, text: expect.stringContaining("терминала Б ") });
    expect(row("B")).toMatchObject({ target: { kind: "field", label: "Терминал В1" }, text: expect.stringContaining("терминала В ") });
  });

  const mark = (target: string, text: string) => newMarkRow({ target, text, qty: "1" });
  it("«Что маркируем» у разъёма без обозначения идёт за правилами карты; надпись — следом, только если это то же имя конца", () => {
    const { D, S } = form("real-splices");
    const marked = { ...at(S, 6), markRows: [mark("Разъём В1 (I-DS1071-SCB01X3)", "В1"), mark("Ветвь В2", "Питание"), mark("Провод НВ4 В1", "В1")] };
    expect(withEndNames_(marked)).toBe(marked);
    const next = convertRules_(marked);
    expect(next.markRows.map((r) => [r.target, r.text])).toEqual([["Разъём Б1 (I-DS1071-SCB01X3)", "Б1"], ["Ветвь Б2", "Питание"], ["Провод НВ4 В1", "В1"]]);
    expect(withEndNames_({ ...next, genRules: 6 })).toEqual(marked);
    // Без явного перевода (новая карта, строка из чертежа или состава) меняется только цель: печатается то, что видно в таблице.
    expect(withEndNames_({ ...marked, genRules: 7 }).markRows.map((r) => [r.target, r.text])).toEqual([["Разъём Б1 (I-DS1071-SCB01X3)", "В1"], ["Ветвь Б2", "Питание"], ["Провод НВ4 В1", "В1"]]);
    expect(makeGen(D, { ...marked, genRules: 7 }).markConnectors_().filter((c) => c.name.startsWith("Б"))).toEqual([expect.objectContaining({ key: "В1", name: "Б1" }), expect.objectContaining({ key: "В2", name: "Б2" })]);
  });

  it("настоящее обозначение «Б1» / «В1» — не запасное имя: метка по прежним правилам не меняется, по правилам 7 указывает на свой разъём", () => {
    const { D, S } = form("real-splices");
    const [a1, b1] = [S.endpoints.find((e) => e.side === "A")!.id, S.endpoints.find((e) => e.side === "B")!.id];
    const named = (label: string, rules: number, target: string): GenState => ({ ...at(S, rules), mark: true, endpoints: S.endpoints.map((e) => (e.id === a1 ? { ...e, label } : e)), markRows: [mark(target, label)] });
    const stored = (s: GenState) => JSON.stringify((makeGen(D, s).buildConfig() as { ops: Array<{ marks?: Array<{ target: string }> }> }).ops.flatMap((op) => (op.marks || []).map((m) => m.target)));
    // Правила 6: «Б1» набрано или из чертежа — в сборке как набрано, даже если такого обозначения на форме нет.
    expect(stored(named("X9", 6, "Разъём Б1 (XHP-2)"))).toContain("Разъём Б1 (XHP-2)");
    expect(stored(named("Б1", 6, "Разъём Б1 (XHP-2)"))).toContain("Разъём Б1 (XHP-2)");
    // Правила 7, зеркально: «В1» — обозначение разъёма стороны А.
    const mirror = named("В1", 7, "Разъём В1 (XHP-2)");
    expect(withEndNames_(mirror)).toBe(mirror);
    expect(stored(mirror)).toContain("Разъём В1 (XHP-2)");
    // «Б1» занято обозначением другого разъёма — метка разъёма В1 остаётся с прежним именем и своим разъёмом.
    const taken = named("Б1", 7, "Разъём В1 (XHP-2)");
    expect(withEndNames_(taken)).toBe(taken);
const full = form("713k4"), sideA = full.S.endpoints.find((e) => e.side === "A")!.id;
    const tube = { ...full.S, genRules: 7, mark: true, endpoints: full.S.endpoints.map((e) => ({ ...e, label: e.id === sideA ? "Б1" : e.side === "B" ? "" : e.label })),
      markRows: [newMarkRow({ target: "Разъём В1 (I-DS1071-SCB01X3)", text: "В1", material: "Маркировка \"C\" 4/2мм", place: "conn", qty: "1", len: "15" })] };
    // Метка надевается там же, где без чужого «Б1», — не на разъём А1 с этим обозначением (было бы onMarkA1).
    const put = (st: GenState) => makeGen(full.D, st).getActiveOps().map((op) => op.opKey).filter((k) => /^onMark/.test(k));
    expect(put(tube)).toEqual(["onMark"]);
    expect(put({ ...tube, endpoints: tube.endpoints.map((e) => (e.id === sideA ? { ...e, label: "5" } : e)) })).toEqual(["onMark"]);
    expect(put({ ...tube, markRows: tube.markRows.map((r) => ({ ...r, target: "Разъём Б1" })) })).toEqual(["onMarkA1"]);
    expect(S.endpoints.find((e) => e.id === b1)!.label || "").toBe("");
  });

  it("«По разъёмам» после перевода: число строк то же — и когда надпись «В1» осталась от прежних правил, и по второму разу", () => {
    const { D, S } = form("real-splices");
    const press = (s: GenState): GenState => {
      const connectors = makeGen(D, s).markConnectors_();
      return { ...s, markRows: mergeMarkRows(s.markRows, newMarkRows_(s.markRows, markRowsByConnectors(connectors, "Маркировка"), connectors)) };
    };
    const old = press({ ...at(S, 6), markRows: [] });
    expect(old.markRows.length).toBe(S.endpoints.length);
    expect(press(old).markRows).toHaveLength(old.markRows.length);
    const moved = press(convertRules_(old));
    expect(moved.markRows).toHaveLength(old.markRows.length);
    // Возврат после «По разъёмам» на переведённой карте: строки — те, что дали бы прежние правила, без «Б1» на трубке.
    const six = { ...at(S, 6), markRows: [mark("Разъём В1", "Питание")] };
    expect(withEndNames_({ ...press(convertRules_(six)), genRules: 6 }).markRows).toEqual(press(six).markRows);
    expect(withEndNames_({ ...press(convertRules_({ ...at(S, 6), markRows: [] })), genRules: 6 }).markRows).toEqual(old.markRows);
    // «+ № изделия» после перевода: «Б1{№}» возвращается в «В1{№}» — как у прежних правил; другая надпись — как набрана.
    const serial = (text: string) => withEndNames_({ ...at(S, 6), markRows: [{ ...mark("Разъём Б1", text), old: { target: "Разъём В1" } }] }, false).markRows;
    expect(serial("Б1{№}")).toEqual([mark("Разъём В1", "В1{№}")]);
    expect(serial("Б1-{№:3}")).toEqual([mark("Разъём В1", "Б1-{№:3}")]);
    expect(serial("{№:3}Б1")).toEqual([mark("Разъём В1", "{№:3}В1")]);
    expect(serial("Насос{№}")).toEqual([mark("Разъём В1", "Насос{№}")]);
    // После перевода поправили только цель (`old` без неё): надпись возвращается, хоть строка уже про ветвь.
    const auto = convertRules_({ ...at(S, 6), markRows: [mark("Разъём В1", "В1")] }), [row] = auto.markRows;
    expect(withEndNames_({ ...auto, genRules: 6, markRows: [{ ...row, target: "Ветвь Б1", old: { text: row.old!.text } }] }).markRows).toEqual([mark("Ветвь В1", "В1")]);
    expect(withEndNames_({ ...auto, genRules: 6, markRows: [{ ...row, target: "Жгут целиком", old: { text: row.old!.text } }] }).markRows).toEqual([mark("Жгут целиком", "В1")]);
    expect(moved.markRows.map((r) => r.text)).toEqual(expect.arrayContaining(["Б1", "Б2"]));
    // Надпись «В1» при цели «Б1» (карта переведена раньше): вторая трубка не появляется.
    const stale = { ...moved, markRows: moved.markRows.map((r) => ({ ...r, text: r.text.replace("Б", "В") })) };
    expect(press(stale).markRows).toHaveLength(old.markRows.length);
    // Своя надпись у разъёма — не та же метка: строка с именем конца добавляется, как и раньше.
    const own = { ...moved, markRows: moved.markRows.map((r) => (r.text === "Б1" ? { ...r, text: "Питание" } : r)) };
    expect(press(own).markRows).toHaveLength(old.markRows.length + 1);
  });

  it("«Перевести» и «Вернуть прежние» возвращают метки как были — и набранное руками «Б1», и строку из чертежа, и позицию состава; сборка — те же байты", () => {
    const { D, S } = form("713k4");
    const base = { ...at(S, 6), mark: true, endpoints: S.endpoints.map((e) => (e.side === "B" ? { ...e, label: "" } : e)),
      markRows: [mark("Разъём В1 (XHP-2)", "Б1"), mark("Разъём Б2 (из чертежа)", "Б2"), mark("Разъём В1", "В1"), { ...mark("Разъём В2", "В2"), kit: "Маркировка \"В2\" 4/2мм" }] };
    const there = convertRules_(base), back = withEndNames_({ ...there, genRules: 6 });
    expect(there.markRows.map((r) => [r.target, r.text])).toEqual([["Разъём Б1 (XHP-2)", "Б1"], ["Разъём Б2 (из чертежа)", "Б2"], ["Разъём Б1", "Б1"], ["Разъём Б2", "В2"]]);
    expect(back).toEqual(base);
    expect(JSON.stringify(makeGen(D, back).buildConfig())).toBe(JSON.stringify(makeGen(D, base).buildConfig()));
    // По этим названиям считается отпечаток введённого времени: перевод и возврат его не снимают и у операций меток.
    const titles = (st: GenState, oldLetters = false) => makeGen(D, st, { oldLetters }).getActiveOps().map((op) => op.label);
    expect(titles(there, true)).toEqual(titles(base));
    // `old` — память формы: в сборку не идёт ни по каким правилам.
    expect(JSON.stringify(makeGen(D, there).buildConfig())).not.toMatch(/"old"/);
    // Повторный перевод карты, уже пишущей «А/Б» (метка правил 3), набранную «В1» не трогает.
    const typed = { ...at(S, 3), endLetters: END_LETTERS_AB_, endpoints: base.endpoints, markRows: [mark("Разъём Б1", "В1")] };
    expect(convertRules_(typed).markRows.map((r) => [r.target, r.text])).toEqual([["Разъём Б1", "В1"]]);
  });

  it("новая карта: трубка состава «Маркировка \"В1\"» печатается, как показана в таблице, — в форме и в пакетной сборке", () => {
    const { D: D0 } = form("trunk-both");
    const kitRow = C("mk", "Маркировка", "Маркировка \"В1\" 4/2мм", 1);
    const D = { ...D0, components: [...D0.components, kitRow] };
    const marksOf = (config: unknown) => ((config as { ops: Array<{ marks?: Array<{ target: string; text: string }> }> }).ops || []).flatMap((op) => (op.marks || []).filter((m) => "text" in m).map((m) => m.text));
    const S = withEndNames_({ ...initState(D), genRules: GEN_RULES_ });
    const row = S.markRows.find((r) => r.kit)!;
    expect(row.text).toBe("В1");
    expect(row).not.toHaveProperty("old");
    const built = makeGen(D, { ...S, mark: true }).getActiveOps().flatMap((op) => (op.marks || []).flatMap((m) => ("text" in m ? [[m.target, m.text]] : [])));
    expect(built.length).toBeGreaterThan(0);
    built.forEach((pair) => expect(pair).toEqual([row.target, "В1"]));
    const batch = form("kb14").D;
    const { config, error } = autoConfig({ ...batch, components: [...batch.components, kitRow], assemblyInfo: { "Индекс": "КБ14", "Наименование": "Кабельная сборка 450мм" } });
    expect(error).toBe("");
    expect(config).toMatchObject({ endLetters: "АБ" });
    expect([...new Set(marksOf(config))]).toEqual(["В1"]);
  });

  it("окно перевода называет и смену меток на проводах", () => {
    const { D, S } = form("wire-marks");
    const rows = makeGen(D, at(S, 6)).rulesDiff_().filter((r) => /печатается/.test(r.what));
    expect(rows.map((r) => r.what)).toEqual(["Надпись на метке — 1 метка (печатается на трубке)", "Маркировка проводов — 12 меток (печатается на проводе)"]);
    // Число — то же, что разошлось в надписях операции печати двух сборок.
    const texts = (s: GenState) => (makeGen(D, s).buildConfig() as { ops: Array<{ wireMarks?: boolean; markTexts?: string[] }> }).ops.find((op) => op.wireMarks && op.markTexts)!.markTexts!;
    const [was, will] = [texts(at(S, 6)), texts(convertRules_(at(S, 6)))];
    expect(will).toHaveLength(was.length);
    expect(was.filter((text, i) => text !== will[i])).toHaveLength(12);
    expect(rows[1].before).toMatch(/В1\.\d/);
    expect(rows[1].after).toMatch(/Б1\.\d/);
    expect(rows[1].after).not.toMatch(/В1\.\d/);
    const own = makeGen(D, { ...at(S, 6), markRows: S.markRows.map((r) => ({ ...r, text: "Свой" })) }).rulesDiff_();
    expect(own.filter((r) => /печатается/.test(r.what))).toEqual([]);
  });

  it("окно перевода, лазер: считается то, что напечатает станок, — по партиям резки с лазером; своя надпись по всей длине не меняется", () => {
    const { D, S } = form("wire-marks");
    const laser = (more: Record<string, unknown>, crimpCut: boolean): GenState => ({ ...at(S, 6), crimpCutManual: true, crimpCut,
      wireMarks: { enabled: true, kind: "laser", mat: "", len: "", dist: "", laser: { mode: "ends", ...more } } });
    const line = (s: GenState) => makeGen(D, s).rulesDiff_().find((r) => /^Маркировка проводов/.test(r.what))?.what ?? "";
    /** Надписи операций резки: по паре на каждую жилу партии. */
    const prints = (s: GenState) => makeGen(D, s).getActiveOps().flatMap((op) => (op.laserMark ? (op.cutUnits || []).flatMap(() => [op.laserMark!.front, op.laserMark!.back]) : []));
    const all = (s: GenState) => makeGen(D, s).wireMarkList_().rows.length * 2;
    // Ручной обжим: лазер метит все 13 жил, надпись «В1.…» — на 12 местах; по всей длине печатается одна надпись, конца А.
    expect([all(laser({}, false)), prints(laser({}, false)).length, prints(laser({}, false)).filter((text) => /В1/.test(text)).length]).toEqual([26, 26, 12]);
    expect(line(laser({}, false))).toBe("Маркировка проводов — 12 меток (печатается на проводе)");
    expect(line(laser({ mode: "full" }, false))).toBe("Маркировка проводов — 6 меток (печатается на проводе)");
    expect(line(laser({ mode: "full", middle: "ЖГУТ-7" }, false))).toBe("");
    // Обжим при резке: эти провода режет станок без лазера — надписи в таблице есть, на провод не печатаются.
    expect([all(laser({}, true)), prints(laser({}, true)).length]).toEqual([26, 0]);
    expect(line(laser({}, true))).toBe("");
  });

  it("«Б1» занято обозначением другого разъёма: разъём В1 зовётся ключом и в метке провода, и «По разъёмам» — два разъёма одинаково не печатаются", () => {
    const { D, S } = form("wire-marks");
    const a1 = S.endpoints.find((e) => e.side === "A")!.id;
    const taken = { ...at(S, 7), endpoints: S.endpoints.map((e) => (e.id === a1 ? { ...e, label: "Б1" } : e)), markRows: [mark("Разъём Б1", "Вход")] };
    const gen = makeGen(D, taken);
    const names = gen.markConnectors_().map((c) => c.name);
    expect(names).toEqual(expect.arrayContaining(["Б1", "В1"]));
    expect(new Set(names).size).toBe(names.length);
    // «Вход» — метка разъёма А1 с обозначением «Б1»; разъёму В1 она не достаётся: метки проводов те же, что при обозначении «5».
    const free = makeGen(D, { ...taken, endpoints: S.endpoints.map((e) => (e.id === a1 ? { ...e, label: "5" } : e)), markRows: [mark("Разъём 5", "Вход")] });
    expect(gen.wireMarkList_().rows.map((r) => [r.textA, r.textB])).toEqual(free.wireMarkList_().rows.map((r) => [r.textA, r.textB]));
    expect(gen.wireMarkList_().rows.some((r) => r.textA.startsWith("Вход"))).toBe(true);
    const press = (s: GenState): GenState => { const connectors = makeGen(D, s).markConnectors_(); return { ...s, markRows: mergeMarkRows(s.markRows, newMarkRows_(s.markRows, markRowsByConnectors(connectors, "Маркировка"), connectors)) }; };
    const once = press({ ...taken, markRows: [] });
    expect(press(once).markRows).toHaveLength(once.markRows.length);
    expect(once.markRows.map((r) => r.text)).toEqual(names);
  });

  it("предупреждение «Обозначение … у 2 разъёмов» называет их именами: правила 7 — «Б1, Б2», прежние — «В1, В2»", () => {
    const { D, S } = form("pick");
    const twice = (rules: number) => makeGen(D, { ...at(S, rules), endpoints: S.endpoints.map((e) => (e.side === "B" && /^X[34]$/.test(e.label) ? { ...e, label: "X3" } : e)) }).validate().warnings.filter((w) => /^Обозначение X3/.test(w)).join();
    expect(twice(6)).toContain("(В1, В2)");
    expect(twice(7)).toContain("(Б1, Б2)");
  });

  it("окно перевода называет смену надписи на трубке своей строкой; без меток её нет", () => {
    const { D, S } = form("trunk-both");
    const bare = { ...at(S, 6), endpoints: S.endpoints.map((e) => ({ ...e, label: "" })), mark: true };
    const rows = (markRows: GenState["markRows"]) => makeGen(D, { ...bare, markRows }).rulesDiff_().filter((r) => /^Надпись на метке/.test(r.what));
    expect(rows([mark("Разъём В1 (РШ-6В)", "В1"), mark("Разъём В2 (РШ-6В)", "В2"), mark("Разъём В3 (РШ-6В)", "Насос")])).toEqual([
      { what: "Надпись на метке — 2 метки (печатается на трубке)", before: "В1, В2", after: "Б1, Б2", path: "" }]);
    expect(rows([mark("Разъём В3 (РШ-6В)", "Насос")])).toEqual([]);
  });

  it("окно перевода не обещает, что «правила недоступны» уйдёт: без INS_TUT_long недоступны и новые", () => {
    const { D, S } = form("713k4");
    expect(makeGen(D, at(S, 6)).validate().warnings.some((w) => /недоступны/.test(w))).toBe(true);
    expect(makeGen(D, at(S, 6)).rulesDiff_().filter((r) => /недоступны/.test(r.before + r.after))).toEqual([]);
  });

  it("доработка открывается из сборки с её правилами и буквами (stateFromConfig → rulesFromConfig)", () => {
    const { D, S } = form("rework");
    const config = makeGen(D, at(S, 7)).buildConfig();
    expect(config).toMatchObject({ genRules: 3, endLetters: "АБ" });
    const back = stateFromConfig(D, config, { ms: Infinity })!;
    expect(back.S).toMatchObject({ genRules: 3, endLetters: "АБ" });
    expect(back.lost).toEqual([]);
    expect(makeGen(D, back.S).getActiveOps().map((o) => o.label)).toContain("Зачистка конца Б");
    const old = stateFromConfig(D, makeGen(D, at(S, null)).buildConfig(), { ms: Infinity })!;
    expect(old.S).not.toHaveProperty("endLetters");
    expect(old.lost).toEqual([]);
  });

  // Карты пакета — без снимка формы: открываются из сборки. Правила 7 меняют в ней только букву — и восстановление по ним то же, что по правилам 6.
  it("каждая форма открывается из своей сборки по своим правилам и буквам; «проверьте» по правилам 7 и 6 отличаются только буквой", () => {
    const old = (line: string) => line.replace(/(?<![\p{L}\d])Б(?=\d|(?![\p{L}]))/gu, "В");
    for (const form of FORMS) {
      const [now, was] = [7, 6].map((rules) => {
        const { D, S } = form.build(), gen = makeGen(D, at(S, rules)), config = JSON.parse(JSON.stringify({ ...gen.buildConfig(), ...(S.tab === "rework" ? {} : { pinout: pinoutRecord(gen, at(S, rules)) }) })) as Record<string, unknown>;
        if (!restorable(config)) return null; // коаксиал — своим путём (restoreCoaxFromConfig), букв в форме нет
        const { S: back, lost } = stateFromConfig(D, config, { ms: Infinity })!;
        expect({ form: form.name, rules, own: [back.genRules, back.endLetters] }).toEqual({ form: form.name, rules, own: [config.genRules, config.endLetters] });
        // Разница без единой строки — молчаливая потеря.
        if (!lost.length) expect({ form: form.name, rules, config: formConfig(D, back) }).toEqual({ form: form.name, rules, config: comparableConfig(config) });
        return lost;
      });
      expect({ form: form.name, lost: now?.map(old) }).toEqual({ form: form.name, lost: was?.map(old) });
    }
  }, 300_000);

  it("карта с меткой правил 3 и «А/Б» открывается из сборки с теми же буквами (rulesFromConfig); карта без поля — без него", () => {
    const { S } = form("713k4");
    expect(rulesFromConfig(S, { genRules: 3, endLetters: "АБ" })).toMatchObject({ genRules: 3, endLetters: "АБ" });
    expect(rulesFromConfig({ ...S, endLetters: END_LETTERS_AB_ }, { genRules: 6 })).not.toHaveProperty("endLetters");
    expect(rulesFromConfig(S, {})).toBe(S);
    // «Вернуть прежние» на карте, родившейся с «А/Б» и сохранённой с меткой 3: буквы и метки не меняются.
    const born = { ...at(S, 7), markRows: [newMarkRow({ target: "Разъём Б1", text: "Б1", qty: "1" })] };
    const back = withEndNames_(rulesFromConfig(born, { genRules: 3, endLetters: "АБ" }));
    expect(back.markRows).toEqual(born.markRows);
    expect(endLettersAB_(back)).toBe(true);
  });
});
