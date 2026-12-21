// @vitest-environment node
import { describe, expect, it } from "vitest";
import { addEndpoint, complexByHand, GEN_RULES_SHEETS_, GEN_RULES_TUT_LONG_, initState, makeGen, updateEndpoint, type Comp, type GenData, type GenState, type Tmpl } from "./tcGenLogic";
import { assignPinJoined } from "./tcGenSplices";
import { laceDefault_ } from "./tcGenTrunk";

/*
 * Правила 5: рукав на ствол, а разъём стороны ветвей — многоконтактный. Если на другой стороне только одноконтактные паяные концы (штекеры), которые
 * монтируются после трубки, разъём сначала собирается своей ветвью, а трубка надевается на него со свободного конца. В остальных случаях
 * порядок прежний: условие утверждается, а не выводится из пустого списка. Данные выдуманы.
 */
const C = (id: string, type: string, art: string, qty: number | string, unit = ""): Comp => ({ id, type, name: art, art, qty, ...(unit ? { unit } : {}) });
const KIT: Comp[] = [
  C("k0", "Соед", "РШ-6", 1), C("k1", "Соед", "Штекер Ш-4 banana", 6), C("k2", "Провод", "МПО 0,5", 40, "м"),
  C("k3", "Др", "Трубка ТВ-40 16мм белая", 2, "м"), C("k4", "Др", "Нитки", 1, "шт"), C("k5", "Контакт", "КТ-16", 12),
  C("k6", "Др", "Корпус РШ-К", 1),
];
const TEMPLATES: Tmpl[] = ([
  ["cut", "CUT_WIRE+2strip | Резка", "Резка"], ["sdr-banana", "SDR_BANANA | Пайка", "Пайка"], ["sdr-db", "SDR_DB | Пайка", "Пайка"], ["ins-tut", "INS_TUT | Монтаж", "Монтаж"],
  ["cut-long", "CUT_TUT_long | Резка", "Резка"], ["lace", "INS_LACE | Нитяной бандаж", "Монтаж"], ["prs", "PRS_TERMINAL_auto | Опрессовка", "Опрессовка терминалов"],
] as const).map(([id, title, category]) => ({ id, title, category }));
const D: GenData = {
  assemblyInfo: { "Индекс": "КБ9", "Наименование": "Жгут Пример", "Кол-во": "2" }, templates: TEMPLATES,
  ops: [{ opNumber: "SDR_BANANA", opName: "Пайка", tOp: "20", tPrep: "120", tMachine: "0" }, { opNumber: "SDR_DB", opName: "Пайка", tOp: "10", tPrep: "120", tMachine: "0" }],
  coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [], components: KIT, terRecords: [],
};

type Variant = { bSide?: "single" | "multi" | "none" | "crimp"; bHousing?: boolean; trunkLen?: string };
/** Сторона А — один разъём на 6 контактов (пайка), сторона В — шесть концов; `bSide` — какие. */
function form(v: Variant = {}): GenState {
  let S = complexByHand(initState(D));
  S = { ...S, markRows: [], mark: false, hs: { ...S.hs, enabled: false }, seal: { enabled: false, mat: "", places: "" }, pot: { on: false, mat: "", conns: null } };
  const bCount = v.bSide === "none" ? 0 : v.bSide === "multi" ? 3 : 6;
  while (S.endpoints.filter((e) => e.side === "B").length < bCount) S = addEndpoint(S, "B");
  S = { ...S, endpoints: S.endpoints.filter((e) => e.side === "A").slice(0, 1).concat(S.endpoints.filter((e) => e.side === "B").slice(0, bCount)) };
  S = { ...S, wires: [{ idx: 0, compId: "k2", length: 2000, qty: 6 }], nextWireIdx: 1, advancedLength: true };
  const [a] = S.endpoints.filter((e) => e.side === "A"), bs = S.endpoints.filter((e) => e.side === "B");
  S = updateEndpoint(D, S, a.id, { connId: "k0" });
  S = updateEndpoint(D, S, a.id, { method: "solder", label: "XA" });
  for (let p = 1; p <= 6; p++) S = assignPinJoined(D, S, a.id, 0, p - 1, p);
  bs.forEach((ep, i) => {
    S = updateEndpoint(D, S, ep.id, { connId: v.bSide === "multi" ? "k0" : "k1" });
    S = updateEndpoint(D, S, ep.id, { method: v.bSide === "crimp" ? "crimp" : "solder", label: `X${i + 1}`, ...(v.bSide === "crimp" ? { termId: "k5" } : {}) });
    if (v.bSide === "multi") { S = assignPinJoined(D, S, ep.id, 0, 2 * i, 1); S = assignPinJoined(D, S, ep.id, 0, 2 * i + 1, 2); }
    else S = assignPinJoined(D, S, ep.id, 0, i, 1);
  });
  if (v.bHousing) S = updateEndpoint(D, S, bs[0].id, { housingParts: [{ art: "Корпус РШ-К", role: "housing", end: "" }] } as never);
  S = { ...S, wrap: { enabled: true, slots: S.wrap.slots.map((slot, i) => (i === 0 ? { mat: "k3", kind: "braid" as const, len: v.trunkLen ?? "1600", where: "trunk" as const } : { ...slot, mat: "" })) } };
  S = { ...S, lace: { ...laceDefault_(), end: "sideB", places: "1" } };
  return { ...S, genRules: GEN_RULES_SHEETS_ };  // правила 5 (листы G5); справочник без INS_TUT_long — правила 6 сюда не нужны
}
const keys = (S: GenState) => makeGen(D, S).getActiveOps().map((o) => o.opKey);
const at = (list: string[], re: RegExp) => list.findIndex((k) => re.test(k));

describe("рукав на ствол и порядок изделия по правилам 5", () => {
  it("штекеры другой стороны — одноконтактные паяные: разъём собран раньше, трубка и бандаж — на него, штекеры — после", () => {
    const list = keys(form());
    expect(at(list, /^solderConnA1$/)).toBeGreaterThan(-1);
    expect(at(list, /^solderConnA1$/)).toBeLessThan(at(list, /^trunk$/));
    expect(at(list, /^trunk$/)).toBeLessThan(at(list, /^lace$/));
    expect(at(list, /^lace$/)).toBeLessThan(at(list, /^solderConnB/));
  });

  it("трубка короче или длиннее пучка порядок не меняет", () => {
    expect(keys(form({ trunkLen: "900" }))).toEqual(keys(form({ trunkLen: "1600" })));
  });

  // Порядок по правилам 5 там, где условие не выполнено, — тот же, что по правилам 4 (до этого PR).
  const unchanged = (v: Variant) => expect(keys(form(v))).toEqual(keys({ ...form(v), genRules: GEN_RULES_TUT_LONG_ }));

  it("многоконтактные разъёмы на обеих сторонах — порядок прежний", () => unchanged({ bSide: "multi" }));
  it("на другой стороне нет подключённых концов — порядок прежний (пустой список не считается «все одноконтактные»)", () => unchanged({ bSide: "none" }));
  it("на другой стороне контакты уже обжаты на свободном конце — порядок прежний", () => unchanged({ bSide: "crimp" }));
  it("на другой стороне надеваемые детали корпуса — порядок прежний", () => unchanged({ bHousing: true }));

  it("правила 4 — порядок прежний при любой стороне", () => {
    const list = keys({ ...form(), genRules: GEN_RULES_TUT_LONG_ });
    expect(at(list, /^trunk$/)).toBeLessThan(at(list, /^solderConnA1$/));
  });
});

describe("карта длинной трубки только у трубки ПВХ", () => {
  const LONG_TEMPLATES: Tmpl[] = [...TEMPLATES, { id: "ins-tut-long", title: "INS_TUT_long | Монтаж длинной трубки", category: "Монтаж" }];
  const DL: GenData = { ...D, components: [...KIT, C("k7", "Др", "Гофра ПА 16 неразрезная", 2, "м")], templates: LONG_TEMPLATES,
    ops: [...D.ops, { opNumber: "INS_TUT_long", opName: "Монтаж длинной трубки", tOp: "25", tPrep: "120", tMachine: "5" }] };
  const hint = (mat: string) => {
    const S = form();
    const trunkS = { ...S, wrap: { ...S.wrap, slots: S.wrap.slots.map((slot, i) => (i === 0 ? { ...slot, mat } : slot)) } };
    return makeGen(DL, trunkS).getActiveOps().find((o) => o.opKey === "trunk")?.tmplHint;
  };
  it("трубка ПВХ на ствол — INS_TUT_long; гофра — нет", () => {
    expect(hint("k3")).toBe("INS_TUT_long");
    expect(hint("k7")).not.toBe("INS_TUT_long");
  });
});
