// @vitest-environment node
import { describe, expect, it } from "vitest";
import {
  addEndpoint, complexByHand, GEN_RULES_TUT_LONG_, initState, makeGen, updateEndpoint, type Comp, type GenData, type GenState, type OpSpec, type TerRec, type Tmpl,
} from "./tcGenLogic";
import { assignPinJoined } from "./tcGenSplices";
import { laceDefault_, lacePlaces_, laceTutLen_, type LaceState } from "./tcGenTrunk";

/*
 * Ствол и нитяной бандаж (G1, 17.12). Жгут как у четырёх жгутов в общей трубке (данные выдуманы): четыре розетки «РШ-6» на
 * стороне А и четыре на стороне В, 1:1 по шесть проводов, каждый жгут из шести — в своей трубке ПВХ Ø6 (отрезок на ветвь А),
 * поверх всех четырёх — трубка ПВХ Ø15 одним отрезком 1200 мм; нитяной бандаж на концах трубки Ø15.
 */
const C = (id: string, type: string, art: string, qty: number | string, unit = ""): Comp => ({ id, type, name: art, art, qty, ...(unit ? { unit } : {}) });
const KIT: Comp[] = [
  C("k0", "Соед", "РШ-6", 8), C("k1", "Терминал", "КТ-16", 48), C("k2", "Провод", "МПО 1,0", 37.2, "м"),
  C("k3", "Др", "Трубка ТВ-40 15мм белая", 1.2), C("k4", "Др", "Трубка ТВ-40 6мм белая", 5.6), C("k5", "Др", "Нитки", 1, "шт"),
];
const SHRINK = C("k6", "ТУТ", "ТУТ 18/6мм, черная", 0.1, "м");
const TEMPLATES: Tmpl[] = ([
  ["cut-wire-auto", "CUT_WIRE_auto | Резка", "Резка"], ["prs-terminal-auto", "PRS_TERMINAL_auto | Опрессовка терминалов", "Опрессовка терминалов"],
  ["ins-terminal", "INS_terminal_2,54-6,3 | Монтаж терминалов", "Монтаж терминалов"], ["cut-tut-long", "CUT_TUT_long | Резка линейных материалов", "Резка линейных материалов"],
  ["cut-tut-short", "CUT_TUT_short | Резка", "Резка"], ["ins-tut", "INS_TUT | Монтаж", "Монтаж"], ["heat-tyt-short", "HEAT_TYT_short | Усадка", "Усадка"],
  ["ins-lace", "INS_LACE | Нитяной бандаж", "Монтаж"],
] as const).map(([id, title, category]) => ({ id, title, category }));
const ter: TerRec = { article: "КТ-16", step: "4,2", strip: "3", lPlus: "5", lMinus: "", applicator: "", awgFrom: "", awgTo: "", mm2From: "0,5", mm2To: "1,5",
  fields: { terArticle: "КТ-16", terSeries: "РШ" } };
const data = (extra: Comp[] = [], templates = TEMPLATES): GenData => ({
  assemblyInfo: { "Индекс": "КБ9", "Наименование": "Кабельная сборка Пример-4", "Кол-во": "8" }, templates,
  ops: [{ opNumber: "INS_TUT", opName: "Монтаж", tOp: "3", tPrep: "120", tMachine: "0" }], coaxRecords: [],
  wireDia: null, coaxCableDia: null, calcOps: [], components: [...KIT, ...extra], terRecords: [ter],
});

/** Технолог набирает форму: 4 + 4 розетки, провод 24 шт по 1520 мм, контакты 1:1, трубка Ø6 на ветви по 1400 мм. */
function form(D: GenData, opts: { trunk?: boolean; lace?: Partial<LaceState> | null; rules?: number | null } = {}): GenState {
  let S = complexByHand(initState(D));
  S = { ...S, markRows: [], mark: false, hs: { ...S.hs, enabled: false } };
  while (S.endpoints.filter((e) => e.side === "A").length < 4) S = addEndpoint(S, "A");
  while (S.endpoints.filter((e) => e.side === "B").length < 4) S = addEndpoint(S, "B");
  S = { ...S, wires: [{ idx: 0, compId: "k2", length: 1520, qty: 24 }], nextWireIdx: 1, advancedLength: true };
  const side = (s: "A" | "B") => S.endpoints.filter((e) => e.side === s).map((e) => e.id);
  const [as, bs] = [side("A"), side("B")];
  [...as, ...bs].forEach((ep, i) => {
    S = updateEndpoint(D, S, ep, { connId: "k0" });
    S = updateEndpoint(D, S, ep, { label: `X${i + 1}` });
  });
  as.forEach((ep, k) => { for (let p = 1; p <= 6; p++) S = assignPinJoined(D, S, ep, 0, k * 6 + p - 1, p); });
  bs.forEach((ep, k) => { for (let p = 1; p <= 6; p++) S = assignPinJoined(D, S, ep, 0, k * 6 + p - 1, p); });
  as.forEach((ep) => { S = updateEndpoint(D, S, ep, { braidLen: "1400" }); });
  S = { ...S, wrap: { enabled: true, slots: S.wrap.slots.map((slot, i) => (i === 0 ? { mat: "k4", kind: "braid" as const, len: "5600" }
    : i === 1 && opts.trunk !== false ? { mat: "k3", kind: "braid" as const, len: "1200", where: "trunk" as const } : { ...slot, mat: "" })) } };
  if (opts.lace !== null) S = { ...S, lace: { ...laceDefault_(), ...(opts.lace || {}) } };
  if (opts.rules !== null) S = { ...S, genRules: opts.rules ?? GEN_RULES_TUT_LONG_ };
  return S;
}
type Route = { blocks: Array<{ key: string; name: string; ops: number[]; kit?: boolean; final?: boolean }>; edges: Array<{ from: string; to: string; item: string }> };
const build = (D: GenData, S: GenState) => makeGen(D, S).buildConfig() as { ops: Array<Record<string, unknown>>; route: Route };
const ops = (D: GenData, S: GenState) => makeGen(D, S).getActiveOps();
const keys = (list: OpSpec[]) => list.map((o) => o.opKey);

describe("рукав на ствол", () => {
  it("ветви остаются ветвями (4 ПФ), ствол — один отрезок 1200 мм в той же резке, надевается в изделии", () => {
    const D = data(), S = form(D);
    const cfg = build(D, S);
    const blocks = cfg.route.blocks;
    expect(blocks.filter((b) => /^pf-A\d$/.test(b.key)).map((b) => b.name)).toEqual(["Ветвь X1, сторона А", "Ветвь X2, сторона А", "Ветвь X3, сторона А", "Ветвь X4, сторона А"]);
    const cut = cfg.ops.find((o) => o.opKey === "cutPvcTube")!;
    expect(cut.tutParts).toEqual([
      { art: "Трубка ТВ-40 6мм белая", name: "Трубка ТВ-40 6мм белая", count: 4, len: "1400" },
      { art: "Трубка ТВ-40 15мм белая", name: "Трубка ТВ-40 15мм белая", count: 1, len: "1200" },
    ]);
    expect(cut.label).toBe("Резка трубки ПВХ ТВ-40 6мм белая, ТВ-40 15мм белая — X1 1400 мм, X2 1400 мм, X3 1400 мм, X4 1400 мм, ствол 1200 мм");
    expect(cfg.route.edges.filter((e) => e.from === "pf-braid" && e.to === "pf-final").map((e) => e.item)).toEqual(["Трубка ПВХ ТВ-40 15мм белая 1200 мм — 1 шт"]);
    const trunk = cfg.ops.find((o) => o.opKey === "trunk")!;
    expect(trunk).toMatchObject({ type: "insWrap", wrapKind: "tube", wrapCut: true, wrapArt: "Трубка ТВ-40 15мм белая", wrapLen: "1200", templateId: "ins-tut" });
    expect(trunk.label).toBe("Надеть трубку ПВХ на ствол — ТВ-40 15мм белая, 1200 мм");
    // Норма INS_TUT — на короткий отрезок: время на ствол не берётся («норма не задана — поставьте»), своё — остаётся.
    expect(trunk.tOp).toBe("");
    expect(trunk.tPrep).toBe("120");
    expect(cfg.ops.find((o) => o.opKey === "braidA1")!.tOp).toBe("3");
    const g = makeGen(D, S), spec = g.getActiveOps().find((o) => o.opKey === "trunk")!;
    expect(g.opRow(spec).noNorm).toBe(true);
    const own = { ...S, times: { ...S.times, trunk: { tmpl: "ins-tut", tPrep: "120", tOp: "40", tMachine: "" } } };
    expect(build(D, own).ops.find((o) => o.opKey === "trunk")!.tOp).toBe("40");
    expect(makeGen(D, own).opRow(spec).noNorm).toBe(false);
    // Ни одна ветвь не надевает Ø15.
    expect(cfg.ops.filter((o) => o.type === "insWrap" && o.wrapArt === "Трубка ТВ-40 15мм белая")).toHaveLength(1);
  });

  it("порядок изделия: ветви → надеть трубку на ствол → бандаж → разъёмы стороны В", () => {
    const D = data(), S = form(D);
    const list = keys(ops(D, S));
    const final = build(D, S).route.blocks.find((b) => b.final)!;
    const finalKeys = final.ops.map((n) => list[n - 1]);
    expect(finalKeys.slice(0, 2)).toEqual(["trunk", "lace"]);
    // Правила 3 (G3): одинаковые разъёмы стороны В — одной операцией «× N» (ключ первого конца + «G»).
    expect(finalKeys.slice(2).every((k) => /B\d+G?$/.test(k))).toBe(true);
    expect(list.indexOf("trunk")).toBeGreaterThan(Math.max(...list.map((k, i) => (/^braidA/.test(k) ? i : -1))));
  });

  it("без правил 17.12 слой «на ствол» режется на ветви, как раньше: сборка та же, что у формы без поля", () => {
    const D = data();
    const old = form(D, { rules: null, lace: null });
    const plain = { ...old, wrap: { ...old.wrap, slots: old.wrap.slots.map(({ where: _w, ...slot }) => slot) } };
    expect(JSON.stringify(build(D, old))).toBe(JSON.stringify(build(D, plain)));
    expect(keys(ops(D, old))).not.toContain("trunk");
    // А правила 17.12 без поля — тоже без изменений.
    const now = { ...plain, genRules: GEN_RULES_TUT_LONG_ };
    expect(keys(ops(D, now))).not.toContain("trunk");
  });

  it("ствол без длины — предупреждение", () => {
    const D = data(), S0 = form(D, { lace: null });
    const S = { ...S0, wrap: { ...S0.wrap, slots: S0.wrap.slots.map((slot, i) => (i === 1 ? { ...slot, len: "" } : slot)) } };
    expect(makeGen(D, S).validate().warnings.join("\n")).toMatch(/Рукав на ствол ТВ-40 15мм белая: не задана длина/);
  });
});

describe("нитяной бандаж", () => {
  it("по умолчанию: оба конца трубки ствола, 2 места, нить — строка состава целиком, без ТУТ", () => {
    const D = data(), S = form(D);
    const lace = build(D, S).ops.find((o) => o.opKey === "lace")!;
    expect(lace).toMatchObject({ type: "lace", templateId: "ins-lace", places: 2, end: "оба конца трубки ТВ-40 15мм белая на стволе",
      material: { art: "Нитки", name: "Нитки", qty: 1, unit: "шт" } });
    expect(lace.distanceMm).toBeUndefined();
    expect(lace.cover).toBeUndefined();
    expect(lace.label).toBe("Нитяной бандаж — 2 места: оба конца трубки ТВ-40 15мм белая на стволе");
    expect(keys(ops(D, S))).not.toContain("heatLace");
    const v = makeGen(D, S).validate(); expect(v.error).toBe(""); expect(v.unusedOther).toEqual([]);
  });

  it("ТУТ поверх бандажа: отрезки в «Резке трубок» (длина — строка в метрах поровну на места), надевает и усаживает лист бандажа", () => {
    const D = data([SHRINK]), S = form(D, { lace: { tut: "ТУТ 18/6мм, черная", dist: "10" } });
    const cfg = build(D, S);
    const list = keys(ops(D, S));
    expect(cfg.ops.find((o) => o.opKey === "cutTubes")).toMatchObject({ tutParts: [{ art: "ТУТ 18/6мм, черная", name: "ТУТ 18/6мм, черная", count: 2, len: "50" }] });
    expect(cfg.route.edges.find((e) => e.from === "pf-tubes")).toMatchObject({ to: "pf-final", item: "ТУТ 18/6 — 2 шт" });
    // Своей операции усадки нет: карта HEAT_* — про паяное соединение; усадку по полю `cover` пишет лист бандажа.
    expect(list.some((key) => /heat/i.test(key))).toBe(false);
    expect(cfg.ops.find((o) => o.opKey === "lace")).toMatchObject({ distanceMm: "10", cover: { art: "ТУТ 18/6мм, черная", name: "ТУТ 18/6мм, черная", lengthMm: "50" } });
  });

  it("места: свои, по «Где» и по чертежу", () => {
    expect(lacePlaces_({ ...laceDefault_(), end: "one" })).toBe(1);
    expect(lacePlaces_({ ...laceDefault_(), end: "kd" })).toBe(0);
    expect(lacePlaces_({ ...laceDefault_(), end: "kd", places: "3" })).toBe(3);
    expect(laceTutLen_({ ...laceDefault_(), tutLen: "40" }, SHRINK, 2)).toBe("40");
    expect(laceTutLen_(laceDefault_(), { ...SHRINK, unit: "шт" }, 2)).toBe("");
  });

  it("предупреждения: нет ниток, нет ствола, нет мест, нет карты INS_LACE, ушедшая ТУТ", () => {
    const noThread: GenData = { ...data(), components: KIT.filter((c) => c.id !== "k5") };
    const w = (D: GenData, S: GenState) => makeGen(D, S).validate().warnings.join("\n");
    expect(w(noThread, form(noThread))).toMatch(/в составе нет ниток/);
    const D = data();
    expect(w(D, form(D, { trunk: false }))).toMatch(/рукава «на ствол» нет/);
    expect(w(D, form(D, { trunk: false, lace: { end: "kd" } }))).toMatch(/укажите число мест/);
    expect(w(D, form(D, { lace: { tut: "ТУТ 99/1" } }))).toMatch(/выбранной ТУТ «ТУТ 99\/1» нет в составе/);
    const noCard = data([], TEMPLATES.filter((t) => t.id !== "ins-lace"));
    expect(w(noCard, form(noCard))).toMatch(/Нет карты INS_LACE/);
    // Расстояние от торца не задано — замечание (не ошибка); заданное — без него.
    expect(w(D, form(D))).toMatch(/расстояние бандажа от торца не задано/);
    expect(w(D, form(D, { lace: { dist: "10" } }))).not.toMatch(/бандаж|ствол/i);
  });

  it("выключенный бандаж и форма по прежним правилам — без операции", () => {
    const D = data();
    expect(keys(ops(D, form(D, { lace: { on: false } })))).not.toContain("lace");
    expect(keys(ops(D, form(D, { rules: null })))).not.toContain("lace");
  });
});

describe("ствол там, где нет свободного конца (ревью 1488)", () => {
  it("жгут со сростками и разъёмами без ветвей: рукав на ствол снимает ПФ «Разъём X собран» — трубка идёт до монтажа разъёмов", async () => {
    const { DSA, harness } = await import("./tcGenRealHarness.fixture");
    const S0 = { ...harness(DSA), genRules: GEN_RULES_TUT_LONG_ };
    const before = makeGen(DSA, S0).getActiveOps();
    expect(before.some((o) => /^pf-A\d$/.test(o.pf || "") && o.type === "insTerm")).toBe(true); // «Разъём X собран»
    const S = { ...S0, wrap: { enabled: true, slots: S0.wrap.slots.map((slot, i) => (i === 0 ? { mat: "xp3", kind: "braid" as const, len: "300", where: "trunk" as const } : { ...slot, mat: "" })) } };
    const g = makeGen(DSA, S), list = g.getActiveOps();
    expect(list.filter((o) => o.type === "insTerm").every((o) => o.pf === "pf-final")).toBe(true);
    const final = list.filter((o) => o.pf === "pf-final").map((o) => o.opKey);
    expect(final.indexOf("trunk")).toBeLessThan(Math.min(...final.map((k, i) => (/^insTerm/.test(k) ? i : 99))));
    expect(g.validate().error).toBe("");
  });

  it("разъёмы только на одной стороне и одна ветвь — трубка на ствол ставится, сборка не останавливается", () => {
    const D = data();
    const S0 = form(D, { lace: null });
    const oneSide = { ...S0, endpoints: S0.endpoints.filter((e) => e.side === "A") };
    expect(makeGen(D, oneSide).validate().error).toBe("");
    expect(keys(makeGen(D, oneSide).getActiveOps())).toContain("trunk");
    const single = { ...S0, endpoints: S0.endpoints.map((e, i) => (e.side === "A" && i > 0 ? { ...e, braidLen: "0" } : e)) };
    const cfg = build(D, single);
    expect(cfg.route.blocks.filter((b) => /^pf-A\d$/.test(b.key))).toHaveLength(1);
    expect(makeGen(D, single).validate().error).toBe("");
  });

  it("ТУТ поверх бандажа: длина по умолчанию — остаток строки за вычетом той же трубки в других операциях; остатка нет — пусто и замечание", () => {
    const D = data([SHRINK]);
    const S0 = form(D, { lace: { tut: "ТУТ 18/6мм, черная", dist: "10" } });
    const withHs = (len: string) => ({ ...S0, hs: { enabled: true, manual: true, rows: [{ compId: "k6", len, cnt: "1", auto: false }] } });
    expect(build(D, withHs("50")).ops.find((o) => o.opKey === "lace")).toMatchObject({ cover: { lengthMm: "25" } });
    const full = withHs("100");
    expect(build(D, full).ops.find((o) => o.opKey === "lace")).toMatchObject({ cover: { lengthMm: "" } });
    expect(makeGen(D, full).validate().warnings.join("\n")).toMatch(/строка состава уже занята другими операциями \(100 мм на изделие\)/);
  });

  it("«По чертежу» без числа мест с ТУТ поверх — сборка остановлена с вопросом о числе мест", () => {
    const D = data([SHRINK]);
    const S = form(D, { trunk: false, lace: { end: "kd", tut: "ТУТ 18/6мм, черная", dist: "10" } });
    expect(makeGen(D, S).validate().error).toBe("Нитяной бандаж: укажите число мест — без него ТУТ поверх бандажа не отрезать.");
    const counted = form(D, { trunk: false, lace: { end: "kd", places: "3", tut: "ТУТ 18/6мм, черная", dist: "10" } });
    expect(makeGen(D, counted).validate().error).toBe("");
  });

  it("та же трубка на ветвях и на стволе — в названии резки один раз", () => {
    const D = data(), S0 = form(D, { lace: null });
    const S = { ...S0, wrap: { ...S0.wrap, slots: S0.wrap.slots.map((slot, i) => (i === 1 ? { ...slot, mat: "k4" } : slot)) } };
    expect(String(build(D, S).ops.find((o) => o.opKey === "cutPvcTube")!.label)).toBe("Резка трубки ПВХ ТВ-40 6мм белая — X1 1400 мм, X2 1400 мм, X3 1400 мм, X4 1400 мм, ствол 1200 мм");
  });

  it("схема ПФ и чертёж жгута знают «Где»: ствол — полосой по стволу, ветви — своим слоем", async () => {
    const { harnessModel, harnessOverview } = await import("./etkPfScheme");
    const { genSnapshot } = await import("./genBuildState");
    const { planFromGenerator } = await import("./generatorToHarness");
    const D = data(), S = form(D, { lace: null });
    const config = { ...build(D, S), gen_state: genSnapshot(D.components, S, {}, {}) };
    const model = harnessModel(config)!;
    // Имена схемы — по ключам состава снимка (как у оплётки ветвей).
    expect(model.trunk).toEqual({ kind: "tube", name: "трубка тв-40 15мм белая", len: "1200" });
    expect(model.braid).not.toMatch(/15мм/);
    const svg = harnessOverview(model).body;
    expect(svg).toContain('data-part="trunk-sleeve"');
    expect(svg).toContain("трубка ПВХ тв-40 15мм белая · 1200 мм на стволе");
    const plan = planFromGenerator(D, S);
    expect(plan.coverings.filter((c) => c.kind === "wrap").map((c) => [c.name, c.lengthMm])).toEqual([["Трубка ТВ-40 15мм белая", 1200]]);
    expect(plan.connectors.filter((c) => c.braid).every((c) => c.braid!.name === "Трубка ТВ-40 6мм белая")).toBe(true);
  });
});

describe("слой «на ветви» → «на ствол»: длины ветвей в форме остались (ревью 1488, второй проход)", () => {
  it("схема ПФ и чертёж жгута не рисуют отрезков на ветвях, ствол — рисуют", async () => {
    const { harnessModel } = await import("./etkPfScheme");
    const { genSnapshot } = await import("./genBuildState");
    const { planFromGenerator } = await import("./generatorToHarness");
    const D = data(), S0 = form(D, { lace: null });
    // Слой 1 (Ø6 на ветви) переведён «на ствол», слой 2 убран; braidLen 1400 у разъёмов А остался.
    const S = { ...S0, wrap: { ...S0.wrap, slots: S0.wrap.slots.map((slot, i) => (i === 0 ? { ...slot, where: "trunk" as const } : i === 1 ? { ...slot, mat: "" } : slot)) } };
    expect(S.endpoints.filter((e) => e.side === "A").every((e) => e.braidLen === "1400")).toBe(true);
    const model = harnessModel({ ...build(D, S), gen_state: genSnapshot(D.components, S, {}, {}) })!;
    expect(model.conns.every((c) => !c.braidLen)).toBe(true);
    expect(model.trunk?.len).toBe("5600");
    const plan = planFromGenerator(D, S);
    expect(plan.connectors.some((c) => c.braid)).toBe(false);
    expect(plan.coverings.filter((c) => c.kind === "wrap").map((c) => c.name)).toEqual(["Трубка ТВ-40 6мм белая"]);
  });
});
