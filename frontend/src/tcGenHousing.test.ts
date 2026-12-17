// @vitest-environment node
import { describe, expect, it } from "vitest";
import {
  addEndpoint, complexByHand, configDiff_, GEN_RULES_, initState, makeGen, updateEndpoint, type Comp, type GenData, type GenState, type OpSpec, type TerRec, type Tmpl,
} from "./tcGenLogic";
import { assignPinJoined } from "./tcGenSplices";
import { autoHousingPairs_, rmConn_ } from "./tcGenHousing";

/*
 * G2 (17.12): ветви на стороне В, термоусадка слоем на ветвь и на ствол, разъём 2РМ / 2РМТ и детали корпуса по разъёмам.
 * Жгут выдуман: круглая розетка 2РМТ18 на стороне А (6 проводов) и три колодки «РШ-2» на стороне В по два провода.
 */
const C = (id: string, type: string, art: string, qty: number | string, unit = "", extra: Partial<Comp> = {}): Comp =>
  ({ id, type, name: art, art, qty, ...(unit ? { unit } : {}), ...extra });
const KIT: Comp[] = [
  C("k0", "Соед", "2РМТ18КПН7Г1В1", 1, "шт"), C("k1", "Соед", "РШ-2", 3, "шт"), C("k2", "Терминал", "КТ-16", 6, "шт"),
  C("k3", "Провод", "МПО 0,5", 6, "м"), C("k4", "ТУТ", "ТУТ 16/8мм, черная", 0.9, "м"), C("k5", "ТУТ", "ТУТ 40/20мм, черная", 0.5, "м"),
  C("k6", "Др", "Трубка ТВ-40 30мм белая", 0.25, "шт"), C("k7", "ТУТ", "ТУТ 2/1мм, черная", 0.06, "м"),
];
const TEMPLATES: Tmpl[] = ([
  ["cut-wire-auto", "CUT_WIRE_auto | Резка", "Резка"], ["prs-terminal-auto", "PRS_TERMINAL_auto | Опрессовка терминалов", "Опрессовка терминалов"],
  ["ins-terminal", "INS_terminal_2,54-6,3 | Монтаж терминалов", "Монтаж терминалов"], ["cut-tut-short", "CUT_TUT_short | Резка", "Резка"],
  ["ins-tut", "INS_TUT | Монтаж", "Монтаж"], ["heat-tyt-short", "HEAT_TYT_short | Усадка", "Усадка"], ["sdr-gx16", "SDR_GX16 | Пайка", "Пайка"],
  ["sdr-2rm", "SDR_2RM | Пайка разъёма 2РМ / 2РМТ", "Пайка"], ["ins-housing-2rm", "INS_housing_2RM | Монтаж патрубка разъёма 2РМ / 2РМТ", "Монтаж корпуса"],
  ["ins-seal-tube", "INS_SEAL_TUBE | Уплотнение входа кабеля скрученной трубкой", "Монтаж"], ["ins-housing-gx", "INS_housing_GX | Монтаж корпуса", "Монтаж корпуса"],
] as const).map(([id, title, category]) => ({ id, title, category }));
const ter: TerRec = { article: "КТ-16", step: "4,2", strip: "3", lPlus: "5", lMinus: "", applicator: "", awgFrom: "", awgTo: "", mm2From: "0,3", mm2To: "1,0",
  fields: { terArticle: "КТ-16", terSeries: "РШ" } };
const data = (kit: Comp[] = KIT): GenData => ({
  assemblyInfo: { "Индекс": "КБ9", "Наименование": "Кабельная сборка Пример-8", "Кол-во": "3" }, templates: TEMPLATES,
  ops: [{ opNumber: "INS_TUT", opName: "Монтаж", tOp: "3", tPrep: "120", tMachine: "0" }, { opNumber: "HEAT_TYT_short", opName: "Усадка", tOp: "9", tPrep: "120", tMachine: "5" }],
  coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [], components: kit, terRecords: [ter],
});

/** Форма: X1 (2РМТ, пайка) на А; X2–X4 (РШ-2) на В; провода 1:1. */
function form(D: GenData, opts: { rules?: boolean; layers?: boolean } = {}): GenState {
  let S = complexByHand(initState(D));
  S = { ...S, markRows: [], mark: false, hs: { ...S.hs, enabled: false }, wrap: { ...S.wrap, enabled: false } };
  while (S.endpoints.filter((e) => e.side === "A").length < 1) S = addEndpoint(S, "A");
  while (S.endpoints.filter((e) => e.side === "B").length < 3) S = addEndpoint(S, "B");
  S = { ...S, wires: [{ idx: 0, compId: "k3", length: 1000, qty: 6 }], nextWireIdx: 1, advancedLength: true };
  const [a] = S.endpoints.filter((e) => e.side === "A").map((e) => e.id), bs = S.endpoints.filter((e) => e.side === "B").map((e) => e.id);
  S = updateEndpoint(D, S, a, { connId: "k0" });
  S = updateEndpoint(D, S, a, { label: "X1", method: "solder" });
  bs.forEach((ep, i) => { S = updateEndpoint(D, S, ep, { connId: "k1" }); S = updateEndpoint(D, S, ep, { label: `X${i + 2}` }); });
  for (let u = 0; u < 6; u++) S = assignPinJoined(D, S, a, 0, u, u + 1);
  bs.forEach((ep, k) => { for (let p = 1; p <= 2; p++) S = assignPinJoined(D, S, ep, 0, k * 2 + p - 1, p); });
  if (opts.layers !== false) {
    S = { ...S, wrap: { enabled: true, slots: S.wrap.slots.map((slot, i) => (i === 0 ? { mat: "k4", kind: "braid" as const, len: "900" }
      : i === 1 ? { mat: "k5", kind: "braid" as const, len: "500", where: "trunk" as const } : { ...slot, mat: "" })) } };
  }
  if (opts.rules !== false) S = { ...S, genRules: GEN_RULES_ };
  return S;
}
type Cfg = { ops: Array<Record<string, unknown>>; route: { blocks: Array<{ key: string; name: string; ops: number[]; final?: boolean }> } };
const build = (D: GenData, S: GenState) => makeGen(D, S).buildConfig() as Cfg;
const keys = (list: OpSpec[]) => list.map((o) => o.opKey);
// Номера операций схемы ПФ — среди операций с картой (резка провода без карты в этом наборе в схему не идёт).
const blockKeys = (cfg: Cfg, key: string) => { const carded = cfg.ops.filter((o) => o.templateId); return (cfg.route.blocks.find((b) => b.key === key)?.ops || []).map((n) => String(carded[n - 1].opKey)); };

describe("ветви на стороне В", () => {
  it("у стороны А один разъём, у В три — ветви на В: прессовка, монтаж, ТУТ на ветвь (надеть, усадить)", () => {
    const D = data(), cfg = build(D, form(D));
    expect(cfg.route.blocks.filter((b) => /^pf-B\d$/.test(b.key)).map((b) => b.name)).toEqual(["Ветвь X2, сторона В", "Ветвь X3, сторона В", "Ветвь X4, сторона В"]);
    expect(blockKeys(cfg, "pf-B1")).toEqual(["prsTermB1", "insTermB1", "layerOnB1", "layerHeatB1"]);
    const on = cfg.ops.find((o) => o.opKey === "layerOnB1")!, heat = cfg.ops.find((o) => o.opKey === "layerHeatB1")!;
    expect(on).toMatchObject({ type: "insTut", tutArt: "ТУТ 16/8мм, черная", harness: true, tOp: "" });
    expect(on.label).toBe("Надеть ТУТ на ветвь X2 — ТУТ 16/8мм, черная, 300 мм");
    expect(heat).toMatchObject({ type: "heatTut", tOp: "", templateId: "heat-tyt-short" });
    const cut = cfg.ops.find((o) => o.opKey === "cutTubes")! as { tutParts: unknown[] };
    expect(cut.tutParts).toContainEqual({ art: "ТУТ 16/8мм, черная", name: "ТУТ 16/8мм, черная", count: 3, len: "300" });
    expect(cut.tutParts).toContainEqual({ art: "ТУТ 40/20мм, черная", name: "ТУТ 40/20мм, черная", count: 1, len: "500" });
    // Ствол: термоусадка в изделии до пайки X1 (её второй конец свободен), без нормы на штуку.
    const final = blockKeys(cfg, "pf-final");
    expect(final.indexOf("layerOnTrunk")).toBeLessThan(final.indexOf("solderConnA1"));
    expect(final.indexOf("layerHeatTrunk")).toBe(final.indexOf("layerOnTrunk") + 1);
  });

  it("сторону выбирает технолог: «А» — ветви на А (одна), В — в изделии", () => {
    const D = data(), cfg = build(D, { ...form(D), branchSide: "A" });
    expect(cfg.route.blocks.some((b) => /^pf-B/.test(b.key))).toBe(false);
  });

  it("по прежним правилам — ветви только на стороне А, ТУТ слоем режется как раньше (не термоусадкой)", () => {
    const D = data(), list = keys(makeGen(D, form(D, { rules: false })).getActiveOps());
    expect(list.some((k) => /^layer/.test(k))).toBe(false);
    expect(list.some((k) => /^prsTermB1$/.test(k))).toBe(true);
  });

  it("пустая топология (флаг без концов и трубок) по правилам 17.12 не даёт схему по операциям; по прежним — даёт", () => {
    const D = data(), S = { ...form(D, { layers: false }), topology: { version: 1 as const, tubes: [] } };
    const pfs = (state: GenState) => makeGen(D, state).getActiveOps().map((o) => o.pf || "");
    expect(pfs(S).some((pf) => pf.startsWith("pf-topology-"))).toBe(false);
    const { genRules: _r, ...old } = S;
    expect(pfs(old).every((pf) => pf.startsWith("pf-topology-"))).toBe(true);
  });
});

describe("2РМ / 2РМТ и детали корпуса", () => {
  it("узнаётся по названию из справочника без замечания; по артикулу — с замечанием", () => {
    expect(rmConn_(C("x", "Соед", "XS-1", 1, "", { title: "Розетка 2РМТ18КПН7Г1В1", titleRef: true }))).toEqual({ byBase: true });
    expect(rmConn_(C("x", "Соед", "2РМТ18КПН7Г1В1", 1))).toEqual({ byBase: false });
    expect(rmConn_(C("x", "Соед", "Р2РМ42БПН50Ш2В1", 1))).toEqual({ byBase: false });
    expect(rmConn_(C("x", "Соед", "DB-25", 1))).toBeNull();
    const D = data(), w = makeGen(D, form(D)).validate().warnings.join("\n");
    expect(w).toMatch(/Разъём X1 \(2РМТ18КПН7Г1В1\) распознан по артикулу как 2РМ \/ 2РМТ — проверьте/);
    const ref = data(KIT.map((c) => (c.id === "k0" ? { ...c, title: "Розетка 2РМТ18КПН7Г1В1", titleRef: true } : c)));
    expect(makeGen(ref, form(ref)).validate().warnings.join("\n")).not.toMatch(/распознан по артикулу/);
  });

  it("пайка SDR_2RM, патрубок INS_housing_2RM; детали патрубка надевает карта пайки — своей операции «надеть» нет", () => {
    const D = data(), cfg = build(D, form(D));
    expect(cfg.ops.find((o) => o.opKey === "solderConnA1")).toMatchObject({ templateId: "sdr-2rm" });
    expect(cfg.ops.find((o) => o.opKey === "housingA1")).toMatchObject({ templateId: "ins-housing-2rm", label: "Монтаж патрубка X1 — 2РМТ18КПН7Г1В1" });
    expect(String(cfg.ops.find((o) => o.opKey === "insSleeves")?.label || "")).not.toMatch(/детали корпуса/);
  });

  it("уплотнение входа — трубка у своего разъёма: INS_SEAL_TUBE до патрубка, трубка — деталью на корпус", () => {
    const D = data(), S0 = form(D);
    const S = { ...S0, endpoints: S0.endpoints.map((e) => (e.side === "A" ? { ...e, housingParts: [{ art: "Трубка ТВ-40 30мм белая", role: "seal" as const }] } : e)) };
    const cfg = build(D, S), order = cfg.ops.map((o) => o.opKey);
    expect(order.indexOf("sealTubeA1")).toBe(order.indexOf("housingA1") - 1);
    expect(cfg.ops.find((o) => o.opKey === "sealTubeA1")).toMatchObject({ type: "insHousing", templateId: "ins-seal-tube",
      housingParts: [{ art: "Трубка ТВ-40 30мм белая", name: "Трубка ТВ-40 30мм белая", qty: 0.25, unit: "шт" }] });
    expect(makeGen(D, S).validate().unusedOther).not.toContain("Трубка ТВ-40 30мм белая × 0,25 — др");
  });

  it("корпус из состава сам — только когда называет разъём или его серию; ×1 к ×1 — вопрос, не догадка", () => {
    const pairs = (D: GenData) => [...autoHousingPairs_(D.components, [D.components[0], D.components[1]]).entries()].map(([id, list]) => [id, list.map((p) => p.part.art)]);
    // Кожух без серии: число на изделие то же (1), но это случайность — генератор спрашивает.
    const hood = data([...KIT, C("k8", "Корпус", "Кожух К-9", 1, "шт")]);
    expect(pairs(hood)).toEqual([]);
    expect(makeGen(hood, form(hood)).validate().warnings.join("\n")).toMatch(/Деталь корпуса «Кожух К-9» — к какому разъёму, по составу не ясно/);
    expect(build(hood, form(hood)).ops.find((o) => o.opKey === "housingA1")?.housingParts).toBeUndefined();
    // Патрубок называет серию разъёма (2РМ18 ↔ 2РМТ18) — ставится сам, и «Проверка» это говорит.
    const named = data([...KIT, C("k8", "Корпус", "Патрубок 2РМ18 прямой", 1, "шт")]);
    expect(pairs(named)).toEqual([["k0", ["Патрубок 2РМ18 прямой"]]]);
    expect(build(named, form(named)).ops.find((o) => o.opKey === "housingA1")).toMatchObject({ housingParts: [{ art: "Патрубок 2РМ18 прямой", qty: 1 }] });
    expect(makeGen(named, form(named)).validate().warnings.join("\n")).toMatch(/Деталь корпуса «Патрубок 2РМ18 прямой» поставлена к разъёму X1 сама \(называет разъём 2РМТ18КПН7Г1В1\)/);
  });

  it("кожух D-Sub — к единственному D-Sub по виду (DS1045 к DS1035-78M, не к бананам)", () => {
    const rows = [C("c1", "Соед", "DS1035-78M", 1, "шт"), C("c2", "Соед", "TS-1 Banana", 78, "шт"), C("h1", "Корпус", "DS1045-50PA1", 1, "шт")];
    const got = autoHousingPairs_(rows, [rows[0], rows[1]]);
    expect([...got.entries()].map(([id, list]) => [id, list.map((p) => [p.part.art, p.why])])).toEqual([["c1", [["DS1045-50PA1", "по виду: D-Sub — единственный такой паяльный разъём"]]]]);
  });

  it("строка-разъём («Корпус MHU-2» у X2) деталью корпуса X1 не бывает — ни сама, ни выбором (замечание)", () => {
    const D = data([...KIT, C("k9", "Корпус", "Корпус MHU-2", 1, "шт")]);
    const S0 = form(D);
    const b1 = S0.endpoints.find((e) => e.side === "B")!.id;
    let S = updateEndpoint(D, S0, b1, { connId: "k9" });
    expect(build(D, S).ops.find((o) => o.opKey === "housingA1")?.housingParts).toBeUndefined();
    S = { ...S, endpoints: S.endpoints.map((e) => (e.side === "A" ? { ...e, housingParts: [{ art: "Корпус MHU-2", role: "housing" as const }] } : e)) };
    expect(build(D, S).ops.find((o) => o.opKey === "housingA1")?.housingParts).toBeUndefined();
    expect(makeGen(D, S).validate().warnings.join("\n")).toMatch(/деталью корпуса выбрана «Корпус MHU-2» — это разъём/);
  });

  it("строка «корпус» не включает сборку корпуса у каждого паяльного конца (по прежним правилам — включала)", () => {
    const hood = C("k8", "Корпус", "Кожух К-9", 1, "шт");
    const D = data([...KIT, hood]);
    const S0 = form(D);
    const S = { ...S0, endpoints: S0.endpoints.map((e) => (e.side === "B" ? { ...e, method: "solder" as const, methodAuto: false } : e)) };
    const g = makeGen(D, S);
    expect(S.endpoints.filter((e) => e.side === "B").map((e) => g.housingOn_(e))).toEqual([false, false, false]);
    const { genRules: _r, ...old } = S;
    const go = makeGen(D, old);
    expect(old.endpoints.filter((e) => e.side === "B").map((e) => go.housingOn_(e))).toEqual([true, true, true]);
  });
});

describe("одноконтактные концы и единицы (ревью G2)", () => {
  it("один многоконтактный разъём против многих бананов: бананы — не ветви, сторона ветвей остаётся А", () => {
    const kit: Comp[] = [C("k0", "Соед", "РШ-6", 1, "шт"), C("k1", "Соед", "Банан 4 мм", 6, "шт"), C("k2", "Терминал", "КТ-16", 6, "шт"),
      C("k3", "Провод", "МПО 0,5", 6, "м"), C("k4", "Др", "Трубка ТВ-40 12мм", 1.4, "м")];
    const D = data(kit);
    let S = complexByHand(initState(D));
    S = { ...S, markRows: [], mark: false, hs: { ...S.hs, enabled: false } };
    while (S.endpoints.filter((e) => e.side === "A").length < 1) S = addEndpoint(S, "A");
    while (S.endpoints.filter((e) => e.side === "B").length < 6) S = addEndpoint(S, "B");
    S = { ...S, wires: [{ idx: 0, compId: "k3", length: 1000, qty: 6 }], nextWireIdx: 1, advancedLength: true, genRules: GEN_RULES_ };
    const [a] = S.endpoints.filter((e) => e.side === "A").map((e) => e.id), bs = S.endpoints.filter((e) => e.side === "B").map((e) => e.id);
    S = updateEndpoint(D, S, a, { connId: "k0" }); S = updateEndpoint(D, S, a, { label: "X1" });
    bs.forEach((ep, i) => { S = updateEndpoint(D, S, ep, { connId: "k1" }); S = updateEndpoint(D, S, ep, { label: `X${i + 2}`, method: "solder" }); });
    for (let u = 0; u < 6; u++) S = assignPinJoined(D, S, a, 0, u, u + 1);
    bs.forEach((ep, k) => { S = assignPinJoined(D, S, ep, 0, k, 1); });
    S = { ...S, wrap: { enabled: true, slots: S.wrap.slots.map((slot, i) => (i === 0 ? { mat: "k4", kind: "braid" as const, len: "1400" } : { ...slot, mat: "" })) } };
    const g = makeGen(D, S);
    expect(g.branchSide_()).toBe("A");
    const pfs = g.getActiveOps().map((o) => o.pf || "");
    expect(pfs.some((pf) => /^pf-B/.test(pf))).toBe(false);
    expect(S.endpoints.filter((e) => e.side === "B").some((e) => g.braidEp_(e))).toBe(false);
  });

  it("трубка в «шт» при длине в метрах — замечание с названием строки; генератор не пересчитывает", () => {
    const D = data(KIT.map((c) => (c.id === "k6" ? c : c)));
    const w = makeGen(D, form(D)).validate().warnings.join("\n");
    expect(w).toMatch(/Строка состава «Трубка ТВ-40 30мм белая» — в «шт», а режется в длину \(0,25 на изделие — это метры\?\)/);
    expect(w).not.toMatch(/Строка состава «ТУТ 16\/8мм, черная»/); // «м» — всё верно
  });

  it("схема ПФ рисует отрезки ветвей на стороне В", async () => {
    const { harnessModel, harnessOverview } = await import("./etkPfScheme");
    const { genSnapshot } = await import("./genBuildState");
    const D = data(), S0 = form(D);
    const S = { ...S0, endpoints: S0.endpoints.map((e) => (e.side === "B" ? { ...e, braidLen: "300" } : e)) };
    const model = harnessModel({ ...makeGen(D, S).buildConfig(), gen_state: genSnapshot(D.components, S, {}, {}) })!;
    expect(model.conns.filter((c) => c.side === "B").map((c) => c.braidLen)).toEqual(["300", "300", "300"]);
    const body = harnessOverview(model).body;
    // Термоусадка слоем — трубкой «ТУТ», не оплёткой.
    expect(body.split('data-part="heat-shrink"').length - 1).toBe(3);
    expect(body).toContain("ТУТ 16/8мм, черная · 300 мм на ветвях");
    expect(body).not.toMatch(/оплётка тут/i);
    const { planFromGenerator } = await import("./generatorToHarness");
    expect(planFromGenerator(D, S).connectors.filter((c) => c.braid).map((c) => [c.side, c.braid!.lengthMm])).toEqual([["B", 300], ["B", 300], ["B", 300]]);
    // По прежним правилам длины у стороны В не рисуются — как было.
    const { genRules: _r, ...old } = S;
    const oldModel = harnessModel({ ...makeGen(D, old).buildConfig(), gen_state: genSnapshot(D.components, old, {}, {}) })!;
    expect(oldModel.conns.filter((c) => c.side === "B").every((c) => !c.braidLen)).toBe(true);
  });
});

describe("ревью #1491", () => {
  it("2РМ не из латинского «2PM» в чужом коде и не из детали, что только называет серию", () => {
    expect(rmConn_(C("x", "Соед", "XLR-2PM3", 1))).toBeNull();
    expect(rmConn_(C("x", "Соед", "Патрубок к 2РМ18", 1))).toBeNull();
    expect(rmConn_(C("x", "Др", "PT-18", 1, "", { name: "Патрубок к 2РМ18" }))).toBeNull();
    expect(rmConn_(C("x", "Соед", "2РМ18КПН7Ш1В1", 1))).toEqual({ byBase: false });
  });

  it("трубка ПВХ с типом «ТУТ» — не термоусадка (без фена), замечание с названием строки", () => {
    const pvc = C("k4", "ТУТ", "Трубка ТВ-50 ПВХ 8мм (кембрик)", 0.9, "м");
    const D = data(KIT.map((c) => (c.id === "k4" ? pvc : c)));
    const S = form(D);
    const list = makeGen(D, S).getActiveOps().map((o) => o.opKey);
    expect(list.some((k) => /^layer(On|Heat)B/.test(k))).toBe(false);
    expect(makeGen(D, S).validate().warnings.join("\n")).toMatch(/Строка состава «Трубка ТВ-50 ПВХ 8мм \(кембрик\)» — тип «ТУТ», а по названию это трубка ПВХ/);
  });

  it("ТУТ на чашки разъёма — своя трубка и её отрезок у операции пайки (рисунок берёт её, не отрезок ветви)", async () => {
    const D = data(), S0 = form(D);
    // ТУТ на чашки X1 выбрана у разъёма (Ø проводов в наборе нет — сама трубка не подбирается).
    const S = { ...S0, endpoints: S0.endpoints.map((e) => (e.side === "A" ? { ...e, tutMat: "k7" } : e)) };
    const solder = build(D, S).ops.find((o) => o.opKey === "solderConnA1")!;
    expect(solder.cupTube).toEqual({ art: "ТУТ 2/1мм, черная", name: "ТУТ 2/1мм, черная", len: "10" });
    const { etkCupTube } = await import("./etkFigOps");
    expect(etkCupTube(build(D, S), { opKey: "solderConnA1" })).toEqual({ name: "ТУТ 2/1мм, черная", len: "10" });
    expect(etkCupTube(build(D, S), { opKey: "layerOnB1" })).toBeNull();
    // По прежним правилам поля нет — сборка как была.
    const { genRules: _r, ...old } = S;
    expect(build(D, old).ops.find((o) => o.opKey === "solderConnA1")!.cupTube).toBeUndefined();
  });

  it("окно «Перевести на новые правила»: ТУТ на чашки — словами, без имени поля и JSON", () => {
    const op = { opKey: "solderConnA1", label: "Пайка разъёма A1" };
    const rows = configDiff_({ ops: [op] }, { ops: [{ ...op, cupTube: { art: "ТУТ 2/1", name: "ТУТ 2/1мм, черная", len: "10" } }] });
    expect(rows).toMatchObject([{ what: "Операция «Пайка разъёма A1»: ТУТ на чашки", before: "", after: "ТУТ 2/1мм, черная, 10 мм" }]);
  });

  it("сторона «сам» в форме — та же, что у генератора; разъём без распиновки — многоконтактный (XP4 + XS13 на А против двух на В → В)", () => {
    const kit: Comp[] = [C("k0", "Соед", "XP4-8", 1, "шт"), C("k1", "Соед", "XS13", 1, "шт"), C("k2", "Соед", "РШ-2", 2, "шт"),
      C("k3", "Провод", "МПО 0,5", 6, "м"), C("k4", "ТУТ", "ТУТ 16/8мм, черная", 0.9, "м"), C("t", "Терминал", "КТ-16", 6, "шт")];
    const D = data(kit);
    let S = complexByHand(initState(D));
    S = { ...S, markRows: [], mark: false, hs: { ...S.hs, enabled: false }, genRules: GEN_RULES_ };
    while (S.endpoints.filter((e) => e.side === "A").length < 2) S = addEndpoint(S, "A");
    while (S.endpoints.filter((e) => e.side === "B").length < 2) S = addEndpoint(S, "B");
    S = { ...S, wires: [{ idx: 0, compId: "k3", length: 1000, qty: 5 }], nextWireIdx: 1, advancedLength: true };
    const [a1, a2] = S.endpoints.filter((e) => e.side === "A").map((e) => e.id), bs = S.endpoints.filter((e) => e.side === "B").map((e) => e.id);
    S = updateEndpoint(D, S, a1, { connId: "k0" }); S = updateEndpoint(D, S, a2, { connId: "k1" });
    bs.forEach((ep) => { S = updateEndpoint(D, S, ep, { connId: "k2" }); });
    for (let u = 0; u < 4; u++) S = assignPinJoined(D, S, a1, 0, u, u + 1);
    S = assignPinJoined(D, S, a2, 0, 4, 1);
    const g = makeGen(D, S);
    expect(g.autoBranchSide_()).toBe("B"); // XP4 — разъём, XS13 — одноконтактный; на В разъёмов без распиновки — два
    expect(g.branchSide_()).toBe("B");
  });
});
