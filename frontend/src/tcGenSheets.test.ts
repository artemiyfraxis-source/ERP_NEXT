// @vitest-environment node
import { describe, expect, it } from "vitest";
import {
  addEndpoint, complexByHand, GEN_RULES_, GEN_RULES_GROUPS_, GEN_RULES_SHEETS_, initState, makeGen, updateEndpoint, type Comp, type GenData, type GenState, type Tmpl,
} from "./tcGenLogic";
import { assignPinJoined, joinSplice } from "./tcGenSplices";
import { coreSig_, resolveOtherEnds_, type CoreInfo, type OtherLink } from "./tcGenGroups";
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
function form(D: GenData, rules: number = GEN_RULES_SHEETS_, same = false): GenState {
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
  it("листы — с правил 5 (последние правила — 6, подбор операций); от прежних правил листы не меняются", () => {
    expect(GEN_RULES_SHEETS_).toBe(5);
    expect(GEN_RULES_).toBeGreaterThan(GEN_RULES_SHEETS_);
  });

  it("таблица концов называет другой конец провода; у карты правил 4 — без него", () => {
    const D = data();
    const [a, b] = solders(build(D, form(D, GEN_RULES_SHEETS_, false)));
    // Провод n идёт с разъёма А-n на В-n: X1…X6 ↔ X7…X12, контакт у штекера — 1.
    expect((a.groupEnds as Row[]).map((r) => r.other)).toEqual(["X7:1", "X8:1", "X9:1", "X10:1", "X11:1", "X12:1"]);
    expect((b.groupEnds as Row[]).map((r) => r.other)).toEqual(["X1:1", "X2:1", "X3:1", "X4:1", "X5:1", "X6:1"]);
    const old = solders(build(D, form(D, 4, false)));
    expect((old[0].groupEnds as Row[]).every((r) => !("other" in r))).toBe(true);
  });

  it("обозначение одинаково на обеих сторонах: названия — обозначение и сторона, другой конец — со стороной, предупреждения о повторе нет", () => {
    const D = data(), S = form(D, GEN_RULES_SHEETS_, true);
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
    let S = form(D, GEN_RULES_SHEETS_, true);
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

describe("другой конец провода: по связи провода и контакта", () => {
  const link = (wire: string, from: [string, number], to: [string, number], shield = false): OtherLink =>
    ({ wire, ...(shield ? { shield: true as const } : {}), from: { end: from[0], label: `X${from[0].slice(1)}`, pin: from[1] }, to: { end: to[0], label: `X${to[0].slice(1)}`, pin: to[1] } });
  const show = (far: { label: string; pin: number }) => `${far.label}:${far.pin}`;
  const resolve = (end: string, rows: Array<[string, string] | [string, string, string]>, links: OtherLink[]) => resolveOtherEnds_(end, rows.map(([wire, pin, sig]) => ({ wire, pin, ...(sig ? { sig } : {}) })), links, show);

  it("общая чашка: неразличимые на листе жилы — «любой из …» у каждой строки; различимые — не угадывается", () => {
    const two = resolve("В1", [["МГТФ", "1", "a"], ["МГТФ", "1", "a"]], [link("МГТФ", ["А1", 1], ["В1", 1]), link("МГТФ", ["А2", 1], ["В1", 1])]);
    expect(two.map((r) => r.other)).toEqual(["любой из X1:1, X2:1", "любой из X1:1, X2:1"]);
    const three = resolve("В1", [["МГТФ", "1", "a"], ["МГТФ", "1", "a"], ["МГТФ", "1", "a"]], [1, 2, 3].map((n) => link("МГТФ", [`А${n}`, 4], ["В1", 1])));
    expect(three.map((r) => r.other)).toEqual(Array(3).fill("любой из X1:4, X2:4, X3:4"));
    expect(three.every((r) => !r.unclear)).toBe(true);
    // Одна статья, но разная длина: какая куда — по данным не прочитать.
    const differ = resolve("В1", [["МГТФ", "1", "L2000"], ["МГТФ", "1", "L2100"]], [link("МГТФ", ["А1", 1], ["В1", 1]), link("МГТФ", ["А2", 1], ["В1", 1])]);
    expect(differ).toEqual([{ other: "", unclear: true }, { other: "", unclear: true }]);
  });

  it("разные провода на одном контакте различаются по имени провода", () => {
    const rows = resolve("В1", [["МГТФ 0,2", "1"], ["МГТФ 0,35", "1"]], [link("МГТФ 0,35", ["А2", 7], ["В1", 1]), link("МГТФ 0,2", ["А1", 3], ["В1", 1])]);
    expect(rows.map((r) => r.other)).toEqual(["X1:3", "X2:7"]);
  });

  it("жила на двух концах: одна строка называет оба", () => {
    const rows = resolve("А1", [["МГТФ", "1"]], [link("МГТФ", ["А1", 1], ["В1", 1]), link("МГТФ", ["А1", 1], ["В2", 1])]);
    expect(rows).toEqual([{ other: "X1:1, X2:1", unclear: false }]);
  });

  it("экран, свитая пара, коаксиал: по своему проводу и контакту", () => {
    const shield = resolve("А1", [["Экран LiYCY 4x0,5", "5"]], [link("LiYCY 4x0,5 · экран", ["А1", 5], ["В1", 5], true), link("LiYCY 4x0,5 · белый", ["А1", 5], ["В1", 9])]);
    expect(shield).toEqual([{ other: "X1:5", unclear: false }]);
    // Режим топологии: у связи экрана имя провода без « · экран», признак — флаг shield.
    const topology = resolve("А1", [["Экран LiYCY 4x0,5", "5"], ["LiYCY 4x0,5", "1"]], [link("LiYCY 4x0,5", ["А1", 5], ["В1", 5], true), link("LiYCY 4x0,5", ["А1", 1], ["В1", 2])]);
    expect(topology).toEqual([{ other: "X1:5", unclear: false }, { other: "X1:2", unclear: false }]);
    const pair = resolve("А1", [["LiYCY 4x0,5", "1"], ["LiYCY 4x0,5", "2"]], [link("LiYCY 4x0,5 · белый", ["А1", 1], ["В1", 2]), link("LiYCY 4x0,5 · синий", ["А1", 2], ["В1", 1])]);
    expect(pair.map((r) => r.other)).toEqual(["X1:2", "X1:1"]);
    const coax = resolve("А1", [["РК 50", "1"], ["Экран РК 50", "2"]], [link("РК 50", ["А1", 1], ["В1", 1]), link("РК 50 · экран", ["А1", 2], ["В1", 2], true)]);
    expect(coax.map((r) => r.other)).toEqual(["X1:1", "X1:2"]);
  });

  it("конец без пары — пусто без тревоги; не решить — пусто и тревога, не догадка", () => {
    expect(resolve("А1", [["МГТФ", "1"]], [])).toEqual([{ other: "", unclear: false }]);
    // Строк на контакте две, связей три; связь есть, а имя провода другое; контакт не число.
    expect(resolve("В1", [["МГТФ", "1"], ["МГТФ", "1"]], [1, 2, 3].map((n) => link("МГТФ", [`А${n}`, 1], ["В1", 1])))).toEqual([{ other: "", unclear: true }, { other: "", unclear: true }]);
    expect(resolve("В1", [["МГТФ", "1"]], [link("Другой провод", ["А1", 1], ["В1", 1])])).toEqual([{ other: "", unclear: true }]);
    expect(resolve("В1", [["МГТФ", "А"]], [link("МГТФ", ["А1", 1], ["В1", 1])])).toEqual([{ other: "", unclear: true }]);
  });

  it("строка «1, 1» — две жилы в одной чашке: неразличимые — «любой из …»", () => {
    expect(resolve("В1", [["МГТФ", "1, 1", "a"]], [link("МГТФ", ["А1", 1], ["В1", 1]), link("МГТФ", ["А2", 1], ["В1", 1])])).toEqual([{ other: "любой из X1:1, X2:1; любой из X1:1, X2:1", unclear: false }]);
  });

  it("контакты строки перечнем: каждый со своей связью", () => {
    expect(resolve("А1", [["МГТФ", "1, 2"]], [link("МГТФ", ["А1", 1], ["В1", 3]), link("МГТФ", ["А1", 2], ["В1", 4])])).toEqual([{ other: "X1:3; X1:4", unclear: false }]);
  });
});

describe("пробные образцы и запас материала", () => {
  const warn = (D: GenData, rules: number) => makeGen(D, form(D, rules)).validate().warnings.filter((w) => /^Пробные образцы/.test(w));
  it("запаса меньше двух отрезков — предупреждение на проверке, карта резки не трогается; у прежних правил его нет", () => {
    const tight = data(KIT.map((c) => (c.id === "k1" ? { ...c, qty: 12, unit: "м" } : c)));
    const found = warn(tight, GEN_RULES_SHEETS_);
    expect(found).toHaveLength(1);
    expect(found[0]).toContain("запаса материала не хватает — «МПО 0,5»");
    expect(warn(tight, 4)).toEqual([]);
  });
  it("пробные образцы — один раз на партию: запас на изделие считается на всю партию", () => {
    const kit = KIT.map((c) => (c.id === "k1" ? { ...c, qty: 13, unit: "м" } : c));
    const run = (n: string) => ({ ...data(kit), assemblyInfo: { "Индекс": "КБ9", "Наименование": "Пример", "Кол-во": n } });
    expect(warn(run("2"), GEN_RULES_SHEETS_)).toHaveLength(1); // запас партии 2 м < двух отрезков по 2 м
    expect(warn(run("10"), GEN_RULES_SHEETS_)).toEqual([]); // 10 м ≥ 4 м
  });
  it("запаса хватает — молчит; материал не в метрах — молчит", () => {
    expect(warn(data(KIT.map((c) => (c.id === "k1" ? { ...c, qty: 20, unit: "м" } : c))), GEN_RULES_SHEETS_)).toEqual([]);
    expect(warn(data(KIT.map((c) => (c.id === "k1" ? { ...c, qty: 6, unit: "шт" } : c))), GEN_RULES_SHEETS_)).toEqual([]); // не метры — расчёта нет
  });
});

describe("рукав на ствол: отступы торцов", () => {
  const words: SleeveWords = { on: () => "трубку", art: (_k, art) => art, onCard: () => "INS_TUT_long" };
  const trunk = (extra: Partial<TrunkSleeve>): TrunkSleeve => ({ comp: C("t", "Др", "ТВ-40 12мм", 1.4, "м"), len: "1400", kind: "tube", ...extra });
  it("отступы идут в операцию; не заданы — поля нет", () => {
    const op = trunkOps_([trunk({ gapA: "400", gapB: "200" })], null, [], words)[0];
    expect(op.trunkGap).toEqual({ A: "400", B: "200" });
    expect(trunkOps_([trunk({ gapA: "400" })], null, [], words)[0].trunkGap).toEqual({ A: "400", B: "" });
    expect(trunkOps_([trunk({})], null, [], words)[0].trunkGap).toBeUndefined();
  });
  it("форма правил 5 несёт отступы слоя в конфиг, прежняя — нет", () => {
    const withGap = (rules: number) => {
      const S = form(data(), rules);
      return { ...S, wrap: { enabled: true, slots: [{ mat: "k3", kind: "braid" as const, len: "1400", where: "trunk" as const, gapA: "400", gapB: "200" }, ...S.wrap.slots.slice(1)] }, genRules: rules };
    };
    const D = data(KIT.concat(C("k3", "Др", "ТВ-40 12мм", 1.4, "м")));
    const mk = (rules: number) => build(D, { ...withGap(rules), lace: { ...laceDefault_(), on: false } }).ops.find((o) => o.opKey === "trunk");
    expect(mk(GEN_RULES_SHEETS_)?.trunkGap).toEqual({ A: "400", B: "200" });
    expect(mk(4)?.trunkGap).toBeUndefined();
  });
});

describe("пробные образцы: число изделий не задано — предупреждения нет", () => {
  const tight = KIT.map((c) => (c.id === "k1" ? { ...c, qty: 12, unit: "м" } : c));
  const withRun = (n: string | null): GenData => ({ ...data(tight), assemblyInfo: { "Индекс": "КБ9", "Наименование": "Пример", ...(n === null ? {} : { "Кол-во": n }) } });
  const warn = (D: GenData) => makeGen(D, form(D, GEN_RULES_SHEETS_)).validate().warnings.filter((w) => /^Пробные образцы/.test(w));
  it("нет числа — молчит (не «1»); партия 1 с нехваткой — предупреждает", () => {
    expect(warn(withRun(null))).toEqual([]);
    expect(warn(withRun("1"))).toHaveLength(1);
  });
});

describe("общая чашка: подпись жилы — цвет и цепь именно этой жилы", () => {
  let fresh = 0;
  const next = () => `unknown:${fresh++}`;
  const plain = { name: "LiYCY 4x0,5", art: "LiYCY 4x0,5", length: 2000 };
  const multi = (coreAtPin: number[] | null, extra: Partial<CoreInfo> = {}): CoreInfo => ({ plain, source: "А1", cores: 4, coreColors: ["красный", "синий", "белый", "жёлтый"], nets: ["GND", "CAN_H", "", ""], coreAtPin, ...extra });
  const same = { plain: { name: "МПО 0,5", art: "МПО 0,5", length: 2000, idx: undefined }, source: "А1", cores: 1, coreColors: [], nets: [], coreAtPin: [0] } as CoreInfo;

  it("две жилы одного кабеля разного цвета и цепи — подписи разные, «любой из» не получается", () => {
    const red = coreSig_(multi([0]), next), blue = coreSig_(multi([1]), next);
    expect(red).not.toBe(blue);
    const rows = resolveOtherEnds_("В1", [{ wire: "LiYCY 4x0,5", pin: "1", sig: red }, { wire: "LiYCY 4x0,5", pin: "1", sig: blue }],
      [{ wire: "LiYCY 4x0,5 · красный", from: { end: "А1", label: "X1", pin: 1 }, to: { end: "В1", label: "XB", pin: 1 } }, { wire: "LiYCY 4x0,5 · синий", from: { end: "А2", label: "X2", pin: 1 }, to: { end: "В1", label: "XB", pin: 1 } }],
      (far) => `${far.label}:${far.pin}`);
    expect(rows).toEqual([{ other: "", unclear: true }, { other: "", unclear: true }]);
  });

  it("одинаковый цвет, цепь, длина и ветвь — подпись одна; другая цепь, ветвь или длина — другая", () => {
    expect(coreSig_(multi([0]), next)).toBe(coreSig_(multi([0]), next));
    expect(coreSig_(multi([0]), next)).not.toBe(coreSig_(multi([0], { nets: ["GND_2", "", "", ""] }), next));
    expect(coreSig_(multi([0]), next)).not.toBe(coreSig_(multi([0], { source: "А2" }), next));
    expect(coreSig_(multi([0]), next)).not.toBe(coreSig_(multi([0], { plain: { ...plain, length: 2100 } }), next));
  });

  it("цвет жилы или сама жила не известны — подпись каждый раз новая (неразличимыми не считаются)", () => {
    expect(coreSig_(multi([0], { coreColors: ["", "синий", "белый", "жёлтый"] }), next)).not.toBe(coreSig_(multi([0], { coreColors: ["", "синий", "белый", "жёлтый"] }), next));
    expect(coreSig_(multi(null), next)).not.toBe(coreSig_(multi(null), next));
    expect(coreSig_(multi([0, 1]), next)).not.toBe(coreSig_(multi([0, 1]), next)); // два контакта в одной чашке у жил — какая из них, не определить
    expect(coreSig_(multi([0], { coreColors: [] , cores: 4 }), next)).not.toBe(coreSig_(multi([0], { coreColors: [], cores: 4 }), next));
  });

  it("две одинаковые одножильные жилы — одна подпись, «любой из …»", () => {
    const a = coreSig_(same, next), b = coreSig_({ ...same }, next);
    expect(a).toBe(b);
    const rows = resolveOtherEnds_("В1", [{ wire: "МПО 0,5", pin: "1", sig: a }, { wire: "МПО 0,5", pin: "1", sig: b }],
      [{ wire: "МПО 0,5", from: { end: "А1", label: "X1", pin: 1 }, to: { end: "В1", label: "XB", pin: 1 } }, { wire: "МПО 0,5", from: { end: "А2", label: "X2", pin: 1 }, to: { end: "В1", label: "XB", pin: 1 } }],
      (far) => `${far.label}:${far.pin}`);
    expect(rows.map((r) => r.other)).toEqual(["любой из X1:1, X2:1", "любой из X1:1, X2:1"]);
  });
});
