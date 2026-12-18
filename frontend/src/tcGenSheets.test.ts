// @vitest-environment node
import { describe, expect, it } from "vitest";
import {
  addEndpoint, complexByHand, GEN_RULES_, GEN_RULES_GROUPS_, GEN_RULES_SHEETS_, initState, makeGen, updateEndpoint, type Comp, type GenData, type GenState, type Tmpl,
} from "./tcGenLogic";
import { assignPinJoined, joinSplice } from "./tcGenSplices";
import { laceEndText_, laceDefault_, trunkOps_, type SleeveWords, type TrunkSleeve } from "./tcGenTrunk";

/*
 * G3 (17.12): заливка компаундом и одинаковые концы «× N». Жгут выдуман: 6 проводов, штекер «Ш-4» на каждом конце
 * (6 на стороне А — X1–X6, 6 на стороне В — X7–X12 или, как в КД с «Xn → Xn», X1–X6 и там), компаунд «КЗ-2» с названием из справочника «Компаунд».
 */
const C = (id: string, type: string, art: string, qty: number | string, unit = "", extra: Partial<Comp> = {}): Comp =>
  ({ id, type, name: art, art, qty, ...(unit ? { unit } : {}), ...extra });
const KIT: Comp[] = [
  C("k0", "Соед", "Штекер Ш-4 banana", 12, "шт"), C("k1", "Провод", "МПО 0,5", 6, "м"),
  C("k2", "Др", "КЗ-2", 1, "шт", { title: "Компаунд" }), C("k3", "Соед", "DB-9M", 1, "шт"),
];
const TEMPLATES: Tmpl[] = ([
  ["cut-wire-strip", "CUT_WIRE+2strip | Резка", "Резка"], ["sdr-banana", "SDR_BANANA | Пайка", "Пайка"], ["sdr-db", "SDR_DB | Пайка", "Пайка"],
  ["pot", "POT_COMPOUND | Заливка компаундом", "Герметизация"], ["seal", "SEAL | Герметизация", "Герметизация"],
] as const).map(([id, title, category]) => ({ id, title, category }));
const data = (kit: Comp[] = KIT, templates: Tmpl[] = TEMPLATES): GenData => ({
  assemblyInfo: { "Индекс": "КБ9", "Наименование": "Кабельная сборка Пример-9", "Кол-во": "2" }, templates,
  ops: [{ opNumber: "SDR_BANANA", opName: "Пайка", tOp: "20", tPrep: "120", tMachine: "0" }, { opNumber: "POT_COMPOUND", opName: "Герметизация", tOp: "40", tPrep: "180", tMachine: "0" }],
  coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [], components: kit, terRecords: [],
});

/** Форма: 6 штекеров на А и 6 на В, провод n — сторона А → сторона В, пайка. `same` — обозначения сторон одинаковые. */
function form(D: GenData, rules: number = GEN_RULES_, same = false): GenState {
  let S = complexByHand(initState(D));
  S = { ...S, markRows: [], mark: false, hs: { ...S.hs, enabled: false }, wrap: { ...S.wrap, enabled: false }, seal: { enabled: false, mat: "", places: "" } };
  while (S.endpoints.filter((e) => e.side === "A").length < 6) S = addEndpoint(S, "A");
  while (S.endpoints.filter((e) => e.side === "B").length < 6) S = addEndpoint(S, "B");
  S = { ...S, endpoints: S.endpoints.filter((e) => e.side === "A").slice(0, 6).concat(S.endpoints.filter((e) => e.side === "B").slice(0, 6)) };
  S = { ...S, wires: [{ idx: 0, compId: "k1", length: 2000, qty: 6 }], nextWireIdx: 1, advancedLength: true };
  (["A", "B"] as const).forEach((side) => S.endpoints.filter((e) => e.side === side).forEach((ep, k) => {
    S = updateEndpoint(D, S, ep.id, { connId: "k0" });
    S = updateEndpoint(D, S, ep.id, { method: "solder", label: `X${k + 1 + (side === "B" && !same ? 6 : 0)}` });
    S = assignPinJoined(D, S, ep.id, 0, k, 1);
  }));
  return { ...S, genRules: rules };
}
type Op = Record<string, unknown>;
type Cfg = { ops: Op[] };
const build = (D: GenData, S: GenState) => makeGen(D, S).buildConfig() as Cfg;
const solders = (cfg: Cfg) => cfg.ops.filter((o) => o.type === "solderConn");
type Row = { label: string; wire: string; pin: string; other?: string };

describe("листы G5 — правила 5", () => {
  it("версия правил — 5; от прежних правил листы не меняются", () => {
    expect(GEN_RULES_SHEETS_).toBe(5);
    expect(GEN_RULES_).toBe(5);
  });

  it("таблица концов называет другой конец провода; у карты правил 4 — без него", () => {
    const D = data();
    const [a, b] = solders(build(D, form(D, GEN_RULES_, false)));
    // Провод n идёт с разъёма А-n на В-n: X1…X6 ↔ X7…X12, контакт у штекера — 1.
    expect((a.groupEnds as Row[]).map((r) => r.other)).toEqual(["X7:1", "X8:1", "X9:1", "X10:1", "X11:1", "X12:1"]);
    expect((b.groupEnds as Row[]).map((r) => r.other)).toEqual(["X1:1", "X2:1", "X3:1", "X4:1", "X5:1", "X6:1"]);
    const old = solders(build(D, form(D, 4, false)));
    expect((old[0].groupEnds as Row[]).every((r) => !("other" in r))).toBe(true);
  });

  it("обозначение одинаково на обеих сторонах: названия — обозначение и сторона, другой конец — со стороной, предупреждения о повторе нет", () => {
    const D = data(), S = form(D, GEN_RULES_, true);
    const cfg = build(D, S);
    const [a, b] = solders(cfg);
    expect(a.label).toBe("Пайка разъёма X1…X6 × 6 (сторона А) — Штекер Ш-4 banana");
    expect(b.label).toBe("Пайка разъёма X1…X6 × 6 (сторона В) — Штекер Ш-4 banana");
    expect((a.groupEnds as Row[]).map((r) => r.other)).toEqual(["X1 (В):1", "X2 (В):1", "X3 (В):1", "X4 (В):1", "X5 (В):1", "X6 (В):1"]);
    expect((b.groupEnds as Row[])[0]).toMatchObject({ label: "X1", other: "X1 (А):1" });
    expect(cfg.ops.find((o) => o.type === "pot")?.label).toBe("Заливка компаундом КЗ-2 во вход провода собранных корпусов штекеров — 12 мест: X1…X6 (сторона А), X1…X6 (сторона В)");
    expect(makeGen(D, S).validate().warnings.some((w) => /Обозначение X\d+ у 2 разъёмов/.test(w))).toBe(false);
    // Правила 3: прежние ключи сторон и предупреждение.
    const old = build(D, form(D, GEN_RULES_GROUPS_, true));
    expect(solders(old)[0].label).toBe("Пайка разъёма А1…А6 × 6 — Штекер Ш-4 banana");
    expect(makeGen(D, form(D, GEN_RULES_GROUPS_, true)).validate().warnings.some((w) => /Обозначение X1 у 2 разъёмов/.test(w))).toBe(true);
  });

  it("повтор обозначения на одной стороне по-прежнему не даёт обозначение имени", () => {
    const D = data();
    let S = form(D, GEN_RULES_, true);
    const first = S.endpoints.filter((e) => e.side === "A");
    S = updateEndpoint(D, S, first[1].id, { label: "X1" });
    expect(makeGen(D, S).validate().warnings.some((w) => /Обозначение X1 у 2 разъёмов/.test(w))).toBe(true);
  });
});

describe("нитяной бандаж: конец трубки и расстояние", () => {
  const words: SleeveWords = { on: () => "трубку", art: (_k, art) => art, onCard: () => "INS_TUT" };
  const trunk: TrunkSleeve = { comp: C("t", "Др", "ТВ-40 16мм белая", 1.6, "м"), len: "1600", kind: "tube" };
  const thread = C("n", "Др", "Нитки", 1);

  it("конец ствола называется стороной и разъёмами стороны", () => {
    const lace = { ...laceDefault_(), end: "sideB" as const };
    expect(laceEndText_(lace, [trunk], words, { A: "X7", B: "X1…X8" })).toBe("конец трубки ТВ-40 16мм белая на стволе со стороны В (X1…X8)");
    expect(laceEndText_({ ...lace, end: "sideA" }, [trunk], words, { A: "X7", B: "X1…X8" })).toContain("со стороны А (X7)");
    expect(laceEndText_({ ...lace, end: "sideA" }, [trunk], words)).toBe("конец трубки ТВ-40 16мм белая на стволе со стороны А");
  });

  it("правила 5: расстояния нет — «нет в карте», а не «по чертежу»; ТУТ — поверх бандажа, не бандаж поверх ТУТ", () => {
    const tut = C("u", "ТУТ", "ТУТ 18/6мм, черная", 0.1, "м");
    const lace = { ...laceDefault_(), end: "sideB" as const, places: "1", tut: "ТУТ 18/6мм, черная", tutLen: "50" };
    const sheet = { sides: { A: "X7", B: "X1…X8" } };
    const out = trunkOps_([trunk], lace, [thread, tut], words, 0, sheet).find((o) => o.type === "lace")!;
    expect(out.laceNoDistance).toBe(true);
    expect(out.label).toBe("Нитяной бандаж — 1 место: конец трубки ТВ-40 16мм белая на стволе со стороны В (X1…X8), расстояние от торца — нет в карте, поверх бандажа — ТУТ 18/6мм, черная");
    const was = trunkOps_([trunk], { ...lace, end: "both" }, [thread, tut], words).find((o) => o.type === "lace")!;
    expect(was.laceNoDistance).toBeUndefined();
    expect(was.label).toContain("поверх ТУТ 18/6мм, черная");
  });

  it("с расстоянием — число, без «нет в карте»", () => {
    const lace = { ...laceDefault_(), end: "sideB" as const, dist: "20" };
    const out = trunkOps_([trunk], lace, [thread], words, 0, { sides: { A: "", B: "" } }).find((o) => o.type === "lace")!;
    expect(out.distanceMm).toBe("20");
    expect(out.laceNoDistance).toBeUndefined();
    expect(String(out.label)).toContain("20 мм от торца");
  });
});
