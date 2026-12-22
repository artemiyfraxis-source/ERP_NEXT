// @vitest-environment node
import { describe, expect, it } from "vitest";
import {
  addEndpoint, complexByHand, GEN_RULES_, GEN_RULES_GROUPS_, GEN_RULES_TUT_LONG_, initState, makeGen, updateEndpoint,
  type Comp, type GenData, type GenState, type TerRec, type Tmpl,
} from "./tcGenLogic";
import { assignPinJoined } from "./tcGenSplices";

/*
 * Длинная трубка (17.12, правила 4): трубка ПВХ на ствол и слой ТУТ на ветвь монтируются картой INS_TUT_long («Монтаж длинной
 * трубки», время от длины), слой ТУТ усаживается картой HEAT_*_long; короткие рукава на контактах, чашках и метки — INS_TUT.
 * Жгут выдуман: круглая розетка 2РМТ18 на стороне А (6 проводов), три колодки «РШ-2» на стороне В.
 */
const C = (id: string, type: string, art: string, qty: number | string, unit = ""): Comp => ({ id, type, name: art, art, qty, ...(unit ? { unit } : {}) });
const KIT: Comp[] = [
  C("k0", "Соед", "2РМТ18КПН7Г1В1", 1, "шт"), C("k1", "Соед", "РШ-2", 3, "шт"), C("k2", "Терминал", "КТ-16", 6, "шт"),
  C("k3", "Провод", "МПО 0,5", 6, "м"), C("k4", "ТУТ", "ТУТ 16/8мм, черная", 0.9, "м"), C("k5", "Др", "Трубка ТВ-40 30мм белая", 1.4, "м"),
];
const LONG = ([
  ["ins-tut-long", "INS_TUT_long | Монтаж длинной трубки", "Монтаж"], ["heat-tyt-long", "HEAT_TYT_long | Усадка", "Усадка"],
] as const).map(([id, title, category]) => ({ id, title, category }));
const BASE: Tmpl[] = ([
  ["cut-wire-auto", "CUT_WIRE_auto | Резка", "Резка"], ["prs-terminal-auto", "PRS_TERMINAL_auto | Опрессовка терминалов", "Опрессовка терминалов"],
  ["ins-terminal", "INS_terminal_2,54-6,3 | Монтаж терминалов", "Монтаж терминалов"], ["cut-tut-short", "CUT_TUT_short | Резка", "Резка"],
  ["cut-tut-long", "CUT_TUT_long | Резка линейных материалов", "Резка линейных материалов"],
  ["ins-tut", "INS_TUT | Монтаж", "Монтаж"], ["heat-tyt-short", "HEAT_TYT_short | Усадка", "Усадка"], ["sdr-gx16", "SDR_GX16 | Пайка", "Пайка"],
  ["sdr-2rm", "SDR_2RM | Пайка разъёма 2РМ / 2РМТ", "Пайка"], ["ins-housing-2rm", "INS_housing_2RM | Монтаж патрубка разъёма 2РМ / 2РМТ", "Монтаж корпуса"],
  ["ins-housing-gx", "INS_housing_GX | Монтаж корпуса", "Монтаж корпуса"],
] as const).map(([id, title, category]) => ({ id, title, category }));
const OPS = [
  { opNumber: "INS_TUT", opName: "Монтаж", tOp: "3", tPrep: "120", tMachine: "0" }, { opNumber: "HEAT_TYT_short", opName: "Усадка", tOp: "9", tPrep: "120", tMachine: "5" },
];
const LONG_OPS = [
  { opNumber: "INS_TUT_long", opName: "Монтаж", tOp: "25", tPrep: "120", tMachine: "0" }, { opNumber: "HEAT_TYT_long", opName: "Усадка", tOp: "15", tPrep: "600", tMachine: "10" },
];
const ter: TerRec = { article: "КТ-16", step: "4,2", strip: "3", lPlus: "5", lMinus: "", applicator: "", awgFrom: "", awgTo: "", mm2From: "0,3", mm2To: "1,0",
  fields: { terArticle: "КТ-16", terSeries: "РШ" } };
const data = (opts: { long?: boolean; row?: boolean } = {}): GenData => ({
  assemblyInfo: { "Индекс": "КБ9", "Наименование": "Кабельная сборка Пример-8", "Кол-во": "3" },
  templates: opts.long === false ? BASE : [...BASE, ...LONG], ops: opts.row === false ? OPS : [...OPS, ...LONG_OPS],
  coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [], components: KIT, terRecords: [ter],
});

/** X1 (2РМТ, пайка) на А; X2–X4 на В; слой 1 — ТУТ Ø16 на ветви (900 мм на три ветви), слой 2 — трубка ПВХ на ствол 1400 мм. */
function form(D: GenData, rules: number | null = GEN_RULES_TUT_LONG_): GenState {
  let S = complexByHand(initState(D));
  S = { ...S, markRows: [], mark: false, hs: { ...S.hs, enabled: false } };
  while (S.endpoints.filter((e) => e.side === "A").length < 1) S = addEndpoint(S, "A");
  while (S.endpoints.filter((e) => e.side === "B").length < 3) S = addEndpoint(S, "B");
  S = { ...S, wires: [{ idx: 0, compId: "k3", length: 1000, qty: 6 }], nextWireIdx: 1, advancedLength: true };
  const [a] = S.endpoints.filter((e) => e.side === "A").map((e) => e.id), bs = S.endpoints.filter((e) => e.side === "B").map((e) => e.id);
  S = updateEndpoint(D, S, a, { connId: "k0" });
  S = updateEndpoint(D, S, a, { label: "X1", method: "solder" });
  bs.forEach((ep, i) => { S = updateEndpoint(D, S, ep, { connId: "k1" }); S = updateEndpoint(D, S, ep, { label: `X${i + 2}` }); });
  for (let u = 0; u < 6; u++) S = assignPinJoined(D, S, a, 0, u, u + 1);
  bs.forEach((ep, k) => { for (let p = 1; p <= 2; p++) S = assignPinJoined(D, S, ep, 0, k * 2 + p - 1, p); });
  S = { ...S, wrap: { enabled: true, slots: S.wrap.slots.map((slot, i) => (i === 0 ? { mat: "k4", kind: "braid" as const, len: "900" }
    : i === 1 ? { mat: "k5", kind: "braid" as const, len: "1400", where: "trunk" as const } : { ...slot, mat: "" })) } };
  return rules === null ? S : { ...S, genRules: rules };
}
type Op = Record<string, unknown>;
const build = (D: GenData, S: GenState) => (makeGen(D, S).buildConfig() as { ops: Op[] }).ops;
const byKey = (ops: Op[], key: string) => ops.find((o) => o.opKey === key)!;

describe("правила 4: длинная трубка — своя карта", () => {
  it("версии: правила 4 включают правила 3", () => {
    expect([GEN_RULES_GROUPS_, GEN_RULES_TUT_LONG_]).toEqual([3, 4]);
    expect(GEN_RULES_).toBeGreaterThan(GEN_RULES_TUT_LONG_);
  });

  it("трубка ПВХ на ствол: INS_TUT_long, время не «не задано» — считает ЭТК по длине трубки", () => {
    const D = data(), ops = build(D, form(D));
    const trunk = byKey(ops, "trunk");
    expect(trunk).toMatchObject({ type: "insWrap", wrapKind: "tube", wrapLen: "1400", templateId: "ins-tut-long", opNum: "INS_TUT_long", tPrep: "120", tOp: "25" });
    const g = makeGen(D, form(D)), spec = g.getActiveOps().find((o) => o.opKey === "trunk")!;
    expect(g.opRow(spec).noNorm).toBe(false);
  });

  it("слой ТУТ на ветви: надеть — INS_TUT_long, усадка — HEAT_TYT_long, обе с длиной слоя и временем", () => {
    const D = data(), ops = build(D, form(D));
    const on = byKey(ops, "layerOnB1"), heat = byKey(ops, "layerHeatB1");
    expect(on).toMatchObject({ type: "insTut", templateId: "ins-tut-long", opNum: "INS_TUT_long", tubeLen: "300", tutArt: "ТУТ 16/8мм, черная" });
    expect(heat).toMatchObject({ type: "heatTut", templateId: "heat-tyt-long", opNum: "HEAT_TYT_long", tOp: "15", tPrep: "600" });
    expect(heat.tubeLen).toBe("300"); // «Погонная» строка HEAT_TYT_long считает время от неё; запасное — «Время Операции» строки
    // Время слоя берёт ЭТК по tubeLen из «Погонной» строки; генератор не оставляет его «не задано».
    const g = makeGen(D, form(D));
    expect(g.opRow(g.getActiveOps().find((o) => o.opKey === "layerHeatB1")!).noNorm).toBe(false);
    // Слой без длины — по-прежнему «не задано» (считать не от чего).
    const S0 = form(D), noLen = { ...S0, wrap: { ...S0.wrap, slots: S0.wrap.slots.map((s, i) => (i === 0 ? { ...s, len: "", } : s)) } };
    const h = makeGen(D, noLen).getActiveOps().find((o) => o.opKey === "layerHeatB1");
    if (h) expect(makeGen(D, noLen).opRow(h).noNorm).toBe(true);
  });

  it("короткие рукава остаются на INS_TUT: детали корпуса и всё, что не слой и не рукав ПВХ", () => {
    const D = data(), ops = build(D, form(D));
    const shortOn = ops.filter((o) => o.type === "insTut" && !/^layerOn/.test(String(o.opKey)));
    expect(shortOn.length).toBeGreaterThan(0);
    shortOn.forEach((o) => expect(o, String(o.opKey)).toMatchObject({ templateId: "ins-tut", opNum: "INS_TUT", tOp: "3" }));
    ops.filter((o) => o.type === "heatTut" && !/^layerHeat/.test(String(o.opKey))).forEach((o) => expect(o.templateId).toBe("heat-tyt-short"));
  });

  it("нет карты или строки БД.ОП INS_TUT_long — прежняя сборка, байт в байт", () => {
    const D0 = data({ long: false, row: false });
    expect(JSON.stringify(build(data({ long: false }), form(data({ long: false }))))).toBe(JSON.stringify(build(D0, form(D0))));
    const old = data({ row: false });
    expect(byKey(build(old, form(old)), "trunk")).toMatchObject({ templateId: "ins-tut", tOp: "" });
    expect(byKey(build(old, form(old)), "layerOnB1")).toMatchObject({ templateId: "ins-tut", tOp: "" });
  });

  it("выданные карты (правила 3 и ниже) не меняются: та же сборка, что без новой карты в библиотеке", () => {
    for (const rules of [GEN_RULES_GROUPS_, 2, null]) {
      const withLong = data(), without = data({ long: false, row: false });
      expect(JSON.stringify(build(withLong, form(withLong, rules))), `правила ${rules}`).toBe(JSON.stringify(build(without, form(without, rules))));
    }
    const D = data(), ops = build(D, form(D, GEN_RULES_GROUPS_));
    expect(byKey(ops, "layerOnB1")).toMatchObject({ templateId: "ins-tut", tOp: "" });
    expect(byKey(ops, "layerHeatB1")).toMatchObject({ templateId: "heat-tyt-short" });
    expect(byKey(ops, "layerOnB1").tubeLen).toBeUndefined();
  });

  it("форма на правилах 3 предлагает перевод: разница — карты длинной трубки", () => {
    const D = data(), diff = makeGen(D, form(D, GEN_RULES_GROUPS_)).rulesDiff_();
    expect(diff.length).toBeGreaterThan(0);
    // Правила 7: от правил 4 перевод меняет только буквы концов — одна строка окна.
    expect(makeGen(D, form(D)).rulesDiff_().filter((r) => !/^Пробные образцы/.test(r.after))).toEqual([expect.objectContaining({ what: "Буквы концов провода в подписях", before: "А и В", after: "А и Б", path: "endLetters" })]);
  });

  it("без пригодной длины (пусто, ноль, «1400-1500») время остаётся «не задано», а не плоские 25 с — для монтажа и усадки", () => {
    for (const len of ["", "0", "1400-1500", "около 1400"]) {
      const D = data(), S0 = form(D);
      const S = { ...S0, wrap: { ...S0.wrap, slots: S0.wrap.slots.map((slot, i) => (i === 1 ? { ...slot, len } : slot)) } };
      const g = makeGen(D, S), trunk = g.getActiveOps().find((o) => o.opKey === "trunk");
      if (trunk) { expect(g.opRow(trunk).noNorm, `ствол «${len}»`).toBe(true); expect(byKey(build(D, S), "trunk").tOp).toBe(""); }
    }
    const D = data();
    let S = form(D);
    S.endpoints.filter((e) => e.side === "B").forEach((e) => { S = updateEndpoint(D, S, e.id, { braidLen: "900-1000" }); });
    const g = makeGen(D, S), ops = g.getActiveOps();
    const layers = ops.filter((o) => /^layer(On|Heat)/.test(o.opKey));
    expect(layers.length).toBeGreaterThan(0);
    layers.forEach((op) => { expect(g.opRow(op).noNorm, op.opKey).toBe(true); expect(op.tubeLen, op.opKey).toBeUndefined(); });
    const D0 = data(), S0 = form(D0);
    // Пригодная длина с запятой — число.
    const S2 = { ...S0, wrap: { ...S0.wrap, slots: S0.wrap.slots.map((slot, i) => (i === 1 ? { ...slot, len: "1400,5" } : slot)) } };
    expect(byKey(build(D0, S2), "trunk")).toMatchObject({ wrapLen: "1400.5", tOp: "25" });
  });

  it("метка версии: правила 4 пишутся, только если карта INS_TUT_long была в библиотеке; иначе 3 — позже окно «Перевести» предложит замену", () => {
    const stamp = (D: GenData) => (makeGen(D, form(D)).buildConfig() as { genRules?: number }).genRules;
    expect(stamp(data())).toBe(4);
    expect(stamp(data({ long: false }))).toBe(3);
    expect(stamp(data({ row: false }))).toBe(3);
    const D = data({ long: false }), S = form(D);
    expect(makeGen(D, S).rulesDiff_().filter((r) => !/^Пробные образцы/.test(r.after))).toEqual([expect.objectContaining({ what: "Буквы концов провода в подписях", before: "А и В", after: "А и Б", path: "endLetters" })]); // в библиотеке карты нет — предлагать нечего, кроме букв концов (правила 7)
    expect(makeGen(data(), { ...S, genRules: 3 }).rulesDiff_().length).toBeGreaterThan(0); // карту добавили — карта версии 3 получает предложение
  });

  it("правила 3 (#1499) и 4 сходятся: оба конца паяные — усадка ТУТ на чашках остаётся на HEAT_TYT_short, слои — на длинных картах, порядок операций тот же", () => {
    const D = data();
    const soldered = (rules: number) => {
      let S = form(D, rules);
      S.endpoints.forEach((e) => { S = updateEndpoint(D, S, e.id, { method: "solder" }); });
      return S;
    };
    const keys = (rules: number) => makeGen(D, soldered(rules)).getActiveOps().map((o) => o.opKey);
    expect(keys(4)).toEqual(keys(3));                                   // место рукава на ствол и слоёв — как у #1499
    const ops = build(D, soldered(4));
    // «Сложная сборка»: усадка на чашках — общая `heatTut` (по сторонам она делится только в «Межплатной»), на короткой карте.
    expect(ops.filter((o) => /^heatTut/.test(String(o.opKey))).map((o) => o.opKey)).toEqual(["heatTut"]);
    expect(byKey(ops, "heatTut")).toMatchObject({ templateId: "heat-tyt-short", opNum: "HEAT_TYT_short" });
    expect(byKey(ops, "layerHeatB1")).toMatchObject({ templateId: "heat-tyt-long", tubeLen: "300" });
    expect(byKey(ops, "trunk")).toMatchObject({ templateId: "ins-tut-long" });
    const old = build(D, soldered(3));
    expect(ops.map((o) => [o.opKey, o.type])).toEqual(old.map((o) => [o.opKey, o.type]));
  });
});
