// @vitest-environment node
// @ts-ignore — типы node в проекте не подключены, образец читается напрямую из репозитория
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { generatorData, refsFromRecords, type BatchBom, type BatchRefs } from "./tcGenBatch";
import { initState, makeGen, sleeveKindOf_, type Comp, type GenData, type GenState, type OpSpec } from "./tcGenLogic";
import { DSA, fullHarness } from "./tcGenRealHarness.fixture";
// Read at run time, not imported: the image's tsc -b must not need this backend fixture (Dockerfile copies only listed ones).
const pvcSample: unknown = JSON.parse(readFileSync(new URL("../../backend/tests/techcards/generator_pvc_tube_config.json", import.meta.url), "utf-8"));

/*
 * Протокол 663К.2 от 09.12 (владелец 11.12): защитная трубка ПВХ «ТВ-50 8,0 черная» на жгут шла оплёткой — «Резка
 * оплётки» горячим ножом и «Оплавить торцы синтетической оплётки». Трубку ПВХ (кембрик, группа `cambric`) и гофру
 * (группа `corrugated`) генератор узнаёт по материалу: своя резка без оплавления, «Надеть трубку ПВХ» / «Надеть гофру»
 * на том же месте, где надевалась оплётка (до монтажа второго конца), без термоусадки. Артикулы — выдуманные.
 */
const C = (id: string, type: string, art: string, qty: number, name = art, title = ""): Comp => ({ id, type, name, art, qty, ...(title ? { title } : {}) });
const TUBE = C("pvc8", "Др", "ТВ-50 8,0 черная", 0.5, "Трубка ТВ-50 ПВХ 8мм (кембрик) чёрная");
const CORR = C("corr16", "Др", "Гофра ПП 16 мм", 0.5, "Труба гофрированная ПП 16 мм");
// Карты библиотеки (backend/data/techcard-library.json), которых нет в наборе 713К.4.
const SLEEVE_TEMPLATES = [
  { id: "cut-tut-long-резка-линейных-материалов", title: "CUT_TUT_long | Резка линейных материалов", category: "Резка линейных материалов" },
  { id: "cut-гофра-резка-линейных-материалов", title: "CUT_гофра | Резка линейных материалов", category: "Резка линейных материалов" },
  { id: "ins-гофра-неразрез-монтаж", title: "INS_гофра_неразрез | Монтаж", category: "Монтаж" },
];
const withSleeve = (comp: Comp): { D: GenData; S: GenState } => {
  const D: GenData = { ...DSA, components: [...DSA.components, comp], templates: [...DSA.templates, ...SLEEVE_TEMPLATES] };
  const S = fullHarness(D);
  return { D, S: { ...S, wrap: { ...S.wrap, slots: S.wrap.slots.map((slot, i) => (i === 0 ? { ...slot, mat: comp.id } : slot)) } } };
};
const ops = (D: GenData, S: GenState) => makeGen(D, S).getActiveOps();
const words = (list: OpSpec[]) => list.map((o) => o.label).join("\n");

describe("вид рукава по материалу", () => {
  it.each([
    ["Трубка ТВ-50 ПВХ 8мм (кембрик) чёрная", "tube"], ["ТВ-50 8,0 черная", "tube"], ["Трубка ТВ-40 ПВХ 4мм (кембрик) чёрная", "tube"],
    ["Трубка ПВХ 6 мм", "tube"], ["Гофра ПП 16 мм", "corrugated"], ["Труба гофрированная разрезная 10 мм", "corrugated"],
    ["XP-3", "braid"], ["Оплетка XS-5", "braid"], ["ТСП-200 2,0", "braid"], ["Рукав нейлоновый 8 мм", "braid"],
  ])("«%s» — %s", (art, kind) => {
    expect(sleeveKindOf_(C("x", "Др", art, 1))).toBe(kind);
  });

  it("группа БД.МАТ решает, когда в названии нет признаков: «кембрик» — трубка ПВХ, «гофра» — гофра", () => {
    const odd = C("x", "Др", "ZX-8 черн.", 1);
    expect(sleeveKindOf_(odd)).toBe("braid");
    expect(sleeveKindOf_(odd, [{ name: "ZX-8 черн.", group: "кембрик", unit: "м" }])).toBe("tube");
    expect(sleeveKindOf_(odd, [{ name: "Другое", art: "ZX-8 черн.", group: "гофра", unit: "м" }])).toBe("corrugated");
    // Известная группа сильнее слов: «Трубка ПВХ 6/3» из группы ТУТ — не защитная трубка.
    expect(sleeveKindOf_(C("x", "Др", "Трубка ПВХ 6/3", 1), [{ name: "Трубка ПВХ 6/3", group: "ТУТ", unit: "м" }])).toBe("braid");
  });

  it.each(["ТУТ 4/2мм", "ТТК 4,8/1,6мм", "ТУТ ПВХ термоусадочная", "Трубка ПВХ термоусадочная 6/3"])(
    "«%s» — термоусадка: не трубка ПВХ, остаётся в ТУТ на пайку", (art) => {
      expect(sleeveKindOf_(C("x", "ТУТ", art, 1))).toBe("braid");
      const D: GenData = { ...DSA, components: [C("s", "ТУТ", art, 0.1)] };
      expect(makeGen(D, initState(D)).shrinkCandidates_().map((c) => c.id)).toEqual(["s"]);
    });

  it("кабель с гофрированной оболочкой — не гофра", () => {
    expect(sleeveKindOf_(C("x", "Провод", "Кабель РК 50-7 с гофрированной медной трубой", 1))).toBe("braid");
    expect(sleeveKindOf_(C("x", "Др", "Х-1", 1, "Кабель с гофрированной медной трубой"))).toBe("braid");
  });
});

describe("«Сложная сборка»: трубка ПВХ на ветвях вместо оплётки", () => {
  it("своя резка (CUT_TUT_long) и «Надеть трубку ПВХ» (INS_TUT) — без оплётки, оплавления и термоусадки", () => {
    const { D, S } = withSleeve(TUBE);
    const list = ops(D, S);
    const cut = list.find((o) => o.opKey === "cutPvcTube")!;
    expect(cut).toMatchObject({ type: "cutTut", tmplHint: "CUT_TUT_long", wrapKind: "tube", tutArt: "ТВ-50 8,0 черная", tutCount: 4 });
    expect(cut.label).toBe("Резка трубки ПВХ ТВ-50 8,0 черная — X1 «5» 120 мм, X2 «I3» 110 мм, X3 «C» 110 мм, X4 «A6» 120 мм");
    const on = list.filter((o) => o.type === "insWrap");
    expect(on.map((o) => [o.opKey, o.tmplHint, o.wrapKind, o.wrapCut])).toEqual(["A1", "A2", "A3", "A4"].map((a) => [`braid${a}`, "INS_TUT", "tube", true]));
    expect(on[0].label).toBe("Надеть трубку ПВХ X1 «5» — ТВ-50 8,0 черная, 120 мм");
    expect(list.some((o) => o.opKey === "cutBraid")).toBe(false);
    expect(words(list.filter((o) => o.wrapKind))).not.toMatch(/оплётк|оплетк|оплав|усад/i);
  });

  it("трубка встаёт на место оплётки: после монтажа своего разъёма, до монтажа второго конца — порядок операций тот же", () => {
    const braid = ops(DSA, fullHarness()).map((o) => o.opKey);
    const { D, S } = withSleeve(TUBE);
    expect(ops(D, S).map((o) => o.opKey)).toEqual(braid.map((key) => (key === "cutBraid" ? "cutPvcTube" : key)));
  });

  it("ПФ резки и стрелки к ветвям называют трубку", () => {
    const { D, S } = withSleeve(TUBE);
    const route = (makeGen(D, S).buildConfig() as { route: { blocks: Array<{ key: string; name?: string }>; edges: Array<{ from: string; item?: string }> } }).route;
    expect(route.blocks.find((b) => b.key === "pf-braid")?.name).toBe("Резка трубки ПВХ");
    expect(route.edges.filter((e) => e.from === "pf-braid").map((e) => e.item)).toContain("Трубка ПВХ ТВ-50 8,0 черная 120 мм — 1 шт");
  });

  it("гофра: резка CUT_гофра и «Надеть гофру» (INS_гофра_неразрез)", () => {
    const { D, S } = withSleeve(CORR);
    const list = ops(D, S);
    expect(list.find((o) => o.opKey === "cutCorrugated")).toMatchObject({ tmplHint: "CUT_гофра", wrapKind: "corrugated" });
    expect(list.filter((o) => o.type === "insWrap").map((o) => o.tmplHint)).toEqual(Array(4).fill("INS_гофра_неразрез"));
    expect(list.find((o) => o.opKey === "braidA1")!.label).toBe("Надеть гофру X1 «5» — ПП 16 мм, 120 мм");
  });

  it("материал, названный своим словом («Трубка ТВ-50…»), не повторяет его в подписях", () => {
    const { D, S } = withSleeve(C("pvc8", "Др", "Трубка ТВ-50 ПВХ 8мм (кембрик) чёрная", 0.5));
    const list = ops(D, S);
    expect(list.find((o) => o.opKey === "cutPvcTube")!.label).toMatch(/^Резка трубки ТВ-50 ПВХ 8мм \(кембрик\) чёрная — X1/);
    expect(list.find((o) => o.opKey === "braidA1")!.label).toBe("Надеть трубку X1 «5» — ТВ-50 ПВХ 8мм (кембрик) чёрная, 120 мм");
    // «ПВХ» один раз и в строке входа ПФ; ПФ называется по-прежнему «Резка трубки ПВХ».
    const routed = (makeGen(D, S).buildConfig() as { route: { blocks: Array<{ key: string; name?: string }>; edges: Array<{ from: string; item?: string }> } }).route;
    expect(routed.blocks.find((b) => b.key === "pf-braid")?.name).toBe("Резка трубки ПВХ");
    expect(routed.edges.filter((e) => e.from === "pf-braid").map((e) => e.item)).toContain("Трубка ТВ-50 ПВХ 8мм (кембрик) чёрная 120 мм — 1 шт");
  });

  it("оплётка и трубка ПВХ на одних ветвях: две резки в одном ПФ «Резка оплётки и трубки ПВХ», на ветви — обе", () => {
    const { D, S: S0 } = withSleeve(TUBE);
    const S: GenState = { ...S0, wrap: { ...S0.wrap, slots: S0.wrap.slots.map((slot, i) => (i === 0 ? { ...slot, mat: "xp3" }
      : i === 1 ? { mat: TUBE.id, kind: "braid" as const, len: "" } : slot)) } };
    const list = ops(D, S);
    expect(list.filter((o) => o.type === "cutTut" && o.wrapKind).map((o) => [o.opKey, o.tmplHint])).toEqual([["cutBraid", "CUT_NEYLON"], ["cutPvcTube", "CUT_TUT_long"]]);
    expect(list.filter((o) => /^braidA1/.test(o.opKey)).map((o) => [o.opKey, o.wrapKind, o.tmplHint])).toEqual([["braidA1", "braid", "INS_BRAID"], ["braidA12", "tube", "INS_TUT"]]);
    const route = (makeGen(D, S).buildConfig() as { route: { blocks: Array<{ key: string; name?: string; ops: number[] }> } }).route;
    const block = route.blocks.find((b) => b.key === "pf-braid")!;
    expect(block.name).toBe("Резка оплётки и трубки ПВХ");
    expect(block.ops).toHaveLength(2);
  });

  it("конфиг сборки с трубкой ПВХ — тот самый образец сервера (backend/tests/techcards/generator_pvc_tube_config.json)", () => {
    const D: GenData = { ...DSA, components: [...DSA.components, TUBE], templates: [...DSA.templates, SLEEVE_TEMPLATES[0]] };
    const S0 = fullHarness(D);
    const S = { ...S0, wrap: { ...S0.wrap, slots: S0.wrap.slots.map((slot, i) => (i === 0 ? { ...slot, mat: TUBE.id } : slot)) } };
    expect(makeGen(D, S).buildConfig()).toEqual(pvcSample);
  });

  it("оплётка XP-3 — как была (регрессия): CUT_NEYLON, INS_BRAID, «Надеть оплётку»", () => {
    const list = ops(DSA, fullHarness());
    expect(list.find((o) => o.opKey === "cutBraid")).toMatchObject({ tmplHint: "CUT_NEYLON", wrapKind: "braid" });
    expect(list.find((o) => o.opKey === "braidA1")).toMatchObject({ tmplHint: "INS_BRAID", wrapKind: "braid", label: "Надеть оплётку X1 «5» — XP-3, 120 мм" });
  });
});

describe("простая сборка: трубка ПВХ из состава", () => {
  const REFS: BatchRefs = { templates: [], op: [], ter: [], coax: [], wire_dia: [], kab_coax: [] };
  const comp = (id: string, type: string, art: string, qty: number | string, name = art) => ({ id, type, name, art, qty });
  const b: BatchBom = { index: "КБ5", name: "Удлинитель", run: "1", part_qty: "1", calc_ops: [], components: [
    comp("k0", "Соед", "XT90H-M", 1), comp("k1", "Соед", "XT90S-F", 1), comp("k2", "Провод", "ПВАМ 2,5 красный", "0.7"),
    comp("k3", "Провод", "ПВАМ 2,5 черный", "0.7"), comp("k4", "ТУТ", "ТУТ 4/2мм", "0.06"),
    comp("k5", "Др", "ТВ-50 8,0 черная", "0.3", "Трубка ТВ-50 ПВХ 8мм (кембрик) чёрная"),
  ] };
  const D = generatorData(refsFromRecords(REFS), b);
  const S0 = initState(D);

  it("кембрик сам слоем не становится и в ТУТ на пайку не идёт, но выбирается слоем", () => {
    expect(S0.wrap.slots[0].mat).toBe("");
    const g = makeGen(D, S0);
    expect(g.bomTut_()?.id).toBe("k4");
    expect(g.shrinkCandidates_().map((c) => c.id)).not.toContain("k5");
    expect(g.wrapCandidates().list.map((c) => c.id)).toContain("k5");
  });

  it("выбранная слоем «до обжима» — «Монтаж трубки ПВХ» (INS_TUT) до пайки разъёмов, термоусадка на жгут не включается", () => {
    const S: GenState = { ...S0, wrap: { enabled: true, slots: S0.wrap.slots.map((slot, i) => (i === 0 ? { mat: "k5", kind: "braid" as const, len: "300" } : slot)) } };
    const g = makeGen(D, S);
    const list = g.getActiveOps();
    const wrap = list.find((o) => o.type === "insWrap")!;
    expect(wrap).toMatchObject({ tmplHint: "INS_TUT", wrapKind: "tube", wrapLen: "300", label: "Монтаж трубки ПВХ — ТВ-50 8,0 черная, 300 мм" });
    const firstSolder = list.findIndex((o) => o.type === "solderConn");
    expect(firstSolder).toBeGreaterThan(-1);
    expect(list.indexOf(wrap)).toBeLessThan(firstSolder);
    expect(g.hsDefaultOn_(g.harnessSleeveComps_(), g.rjEndsInBom_())).toBe(false);
  });
});
