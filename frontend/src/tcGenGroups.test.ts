// @vitest-environment node
import { describe, expect, it } from "vitest";
import {
  addEndpoint, complexByHand, configDiff_, GEN_RULES_, GEN_RULES_GROUPS_, GEN_RULES_1217_, initState, makeGen, updateEndpoint, type Comp, type GenData, type GenState, type Tmpl,
} from "./tcGenLogic";
import { assignPinJoined, joinSplice } from "./tcGenSplices";
import { copyEndpoint_, groupEndOps_, isCompound_, isSealant_, nextDesignations_, rangeText_ } from "./tcGenGroups";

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
function form(D: GenData, rules = GEN_RULES_GROUPS_, same = false): GenState {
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
type Cfg = { ops: Op[]; route: { blocks: Array<{ key: string; ops: number[] }> } };
const build = (D: GenData, S: GenState) => makeGen(D, S).buildConfig() as Cfg;
const solders = (cfg: Cfg) => cfg.ops.filter((o) => o.type === "solderConn");

describe("компаунд и герметик", () => {
  it("компаунд узнаётся и по названию из справочника; герметик — не компаунд", () => {
    expect(isCompound_(C("a", "Др", "КЗ-2", 1, "", { title: "Компаунд" }))).toBe(true);
    expect(isCompound_(C("a", "Др", "ЭЗК-6", 1))).toBe(true);
    expect(isCompound_(C("a", "Др", "Силагерм 2101", 1))).toBe(false);
    expect(isSealant_(C("a", "Др", "Силагерм 2101", 1))).toBe(true);
    expect(isSealant_(C("a", "Др", "Герметик-компаунд", 1))).toBe(false);
    expect(isCompound_(C("a", "Провод", "Провод компаунд", 1))).toBe(false);
  });

  it("правила 3: заливка сама — места = паяные штекеры, после их пайки, компаунд — строкой состава", () => {
    const D = data(), cfg = build(D, form(D));
    const pot = cfg.ops.find((o) => o.type === "pot")!;
    expect(pot).toMatchObject({ templateId: "pot", places: 12, material: { art: "КЗ-2", name: "КЗ-2", qty: 1, unit: "шт" }, tOp: "40" });
    expect(pot.label).toBe("Заливка компаундом КЗ-2 во вход провода собранных корпусов штекеров — 12 мест: X1…X12");
    const at = cfg.ops.indexOf(pot);
    expect(cfg.ops.slice(0, at).filter((o) => o.type === "solderConn").length).toBe(2);
    expect(cfg.ops.some((o) => o.type === "seal")).toBe(false);
  });

  it("правила 3: компаунд, засеянный «Герметизацией», SEAL не даёт; выбранные разъёмы и выключение", () => {
    const D = data();
    const S = { ...form(D), seal: { enabled: true, mat: "k2", places: "12" } };
    expect(build(D, S).ops.some((o) => o.type === "seal")).toBe(false);
    // Выбран разъём, которого нет у концов (DB-9M), — залить нечего: операции нет, сборка остановлена.
    const only = { ...S, pot: { on: true, mat: "", conns: ["DB-9M"] } };
    expect(build(D, only).ops.some((o) => o.type === "pot")).toBe(false);
    expect(makeGen(D, only).validate().error).toMatch(/^Заливка компаундом: не отмечены концы/);
    expect(build(D, { ...S, pot: { on: false, mat: "", conns: null } }).ops.some((o) => o.type === "pot")).toBe(false);
  });

  it("без карты POT_COMPOUND и без компаунда — предупреждения", () => {
    const D = data(KIT, TEMPLATES.filter((t) => t.id !== "pot"));
    expect(makeGen(D, form(D)).validate().warnings).toContain("Нет карты POT_COMPOUND «Заливка компаундом» в библиотеке шаблонов — заливка не попадёт в ЭТК.");
    const D2 = data(KIT.filter((c) => c.id !== "k2"));
    expect(build(D2, form(D2)).ops.some((o) => o.type === "pot")).toBe(false);
    const S = { ...form(D2), pot: { on: true, mat: "КЗ-2", conns: null } };
    expect(makeGen(D2, S).validate().warnings).toContain("Заливка компаундом: выбранного компаунда «КЗ-2» нет в составе — выберите строку компаунда.");
  });

  it("правила 2 и прежние: компаунд — «Герметизация», как было", () => {
    const D = data();
    for (const rules of [GEN_RULES_1217_, 0]) {
      const S = { ...form(D, rules), seal: { enabled: true, mat: "k2", places: "12" } };
      const cfg = build(D, S);
      expect(cfg.ops.some((o) => o.type === "pot")).toBe(false);
      expect(cfg.ops.find((o) => o.type === "seal")).toMatchObject({ sealArt: "КЗ-2", sealPlaces: 12 });
    }
  });
});

describe("одинаковые концы «× N»", () => {
  it("правила 3: шесть штекеров стороны — одна пайка «× 6» на сторону, таблица концов, провода суммой", () => {
    const D = data(), cfg = build(D, form(D));
    const ops = solders(cfg);
    expect(ops).toHaveLength(2);
    const [a, b] = ops;
    expect(a).toMatchObject({ opKey: "solderConnA1G", side: "A", units: 6, epIds: expect.any(Array), templateId: "sdr-banana", tOp: "20" });
    expect(a.label).toBe("Пайка разъёма X1…X6 × 6 (сторона А) — Штекер Ш-4 banana");
    expect(b.label).toBe("Пайка разъёма X7…X12 × 6 (сторона В) — Штекер Ш-4 banana");
    expect(a.groupEnds).toEqual([1, 2, 3, 4, 5, 6].map((n, i) => ({ epId: (a.epIds as string[])[i], label: `X${n}`, wire: "МПО 0,5", pin: "1" })));
    expect(a.wires).toEqual([{ name: "МПО 0,5", art: "МПО 0,5", qty: 6, length: 2000 }]);
    expect(a).not.toHaveProperty("epKey");
    expect((a.ep as { connArt: string }).connArt).toBe("Штекер Ш-4 banana");
  });

  it("одинаковые обозначения на сторонах (КД «Xn → Xn»): в названии — ключи сторон, в таблице концов — обозначения по чертежу", () => {
    const D = data(), cfg = build(D, form(D, GEN_RULES_GROUPS_, true));
    const [a, b] = solders(cfg);
    expect(a.label).toBe("Пайка разъёма А1…А6 × 6 — Штекер Ш-4 banana");
    expect(b.label).toBe("Пайка разъёма В1…В6 × 6 — Штекер Ш-4 banana");
    expect((b.groupEnds as Array<{ label: string }>).map((r) => r.label)).toEqual(["X1", "X2", "X3", "X4", "X5", "X6"]);
    // Заливка обеих сторон: в таблице залитых концов одно обозначение — со стороной.
    const potRows = cfg.ops.find((o) => o.type === "pot")?.groupEnds as Array<{ label: string }>;
    expect(potRows.map((r) => r.label).slice(0, 2)).toEqual(["X1 (А)", "X2 (А)"]);
    expect(potRows.at(-1)?.label).toBe("X6 (В)");
    expect(cfg.ops.find((o) => o.type === "pot")?.label).toBe("Заливка компаундом КЗ-2 во вход провода собранных корпусов штекеров — 12 мест: А1…А6, В1…В6");
  });

  it("конец, что отличается (свой разъём, карта, зачистка или контакт), остаётся отдельно", () => {
    const D = data();
    let S = form(D);
    const [a1, a2, a3] = S.endpoints.filter((e) => e.side === "A");
    S = updateEndpoint(D, S, a2.id, { solderStrip: "7" });
    S = updateEndpoint(D, S, a3.id, { connId: "k3" });
    const ops = solders(build(D, S));
    expect(ops.map((o) => o.units ?? 1)).toEqual([4, 1, 1, 6]);
    expect((ops[0].epIds as string[])).toContain(a1.id);
    expect(ops[1].opKey).toBe("solderConnA2");
  });

  it("карта, выбранная технологом у первого конца, переходит к операции «× N»", () => {
    const D = data();
    const S = form(D);
    const keys = S.endpoints.filter((e) => e.side === "A").map((_e, i) => `solderConnA${i + 1}`);
    const picked = { ...S, selectedTemplates: Object.fromEntries(keys.map((key) => [key, "sdr-db"])), manualTemplates: keys };
    const a = solders(build(D, picked))[0];
    expect(a).toMatchObject({ units: 6, templateId: "sdr-db" });
  });

  it("правила 2 и прежние: по операции на конец, как было", () => {
    const D = data();
    for (const rules of [GEN_RULES_1217_, 0]) expect(solders(build(D, form(D, rules)))).toHaveLength(12);
  });

  it("окно перевода на правила 3 называет «× N» и заливку", () => {
    const D = data();
    const diff = makeGen(D, form(D, GEN_RULES_1217_)).rulesDiff_();
    expect(diff.length).toBeGreaterThan(0);
    expect(diff).toContainEqual({ what: "Новая операция", before: "", after: "Пайка разъёма X1…X6 × 6 (сторона А) — Штекер Ш-4 banana", path: "ops.[solderConnA1G]" });
    expect(diff).toContainEqual({ what: "Операция уйдёт", before: "Пайка разъёма X2 — Штекер Ш-4 banana", after: "", path: "ops.[solderConnA2]" });
    expect(diff.some((row) => /genRules/.test(row.what))).toBe(false);
    expect(diff.some((row) => /Заливка компаундом/.test(row.after))).toBe(true);
    expect(makeGen(D, form(D, GEN_RULES_)).rulesDiff_()).toEqual([]);
  });
});

describe("ревью 1495", () => {
  it("заливка — после усадки ТУТ на чашках залитых концов, не до неё", () => {
    const kit = [...KIT, C("k5", "ТУТ", "ТУТ 2/1мм, черная", 0.24, "м")];
    const D = data(kit);
    const S = { ...form(D), endpoints: form(D).endpoints.map((e) => ({ ...e, tutOff: false, tutLen: "10" })) };
    const ops = build(D, S).ops;
    const heat = ops.findIndex((o) => o.type === "heatTut" && o.opKey === "heatTut"), pot = ops.findIndex((o) => o.type === "pot");
    expect(heat).toBeGreaterThan(-1);
    expect(pot).toBeGreaterThan(heat);
    expect(ops.slice(0, heat).filter((o) => o.type === "solderConn")).toHaveLength(2);
  });

  /** ПФ операции по схеме сборки (номера — среди операций с картой). */
  const pfOf = (cfg: Cfg, op: Op) => {
    const carded = cfg.ops.filter((o) => o.templateId);
    return cfg.route.blocks.find((b) => b.ops.includes(carded.indexOf(op) + 1))?.key;
  };

  it("все залитые концы в одном ПФ (изделие, как КБ4): заливка в нём после обеих паек — порядок прежний", () => {
    const D = data(), cfg = build(D, form(D));
    const pot = cfg.ops.find((o) => o.type === "pot")!;
    const solders = cfg.ops.filter((o) => o.type === "solderConn");
    expect(solders.map((o) => pfOf(cfg, o))).toEqual(["pf-final", "pf-final"]);
    expect(pfOf(cfg, pot)).toBe("pf-final");
    expect(cfg.ops.indexOf(pot)).toBe(cfg.ops.indexOf(solders[1]) + 1);
  });

  it("сросток в стволе вместо двух концов стороны В, заливка «сам»: концы в разных ПФ — одна заливка в изделии после всех паек", () => {
    const D = data();
    let S = form(D);
    const b = S.endpoints.filter((e) => e.side === "B");
    S = { ...S, endpoints: S.endpoints.filter((e) => e.id !== b[4].id && e.id !== b[5].id) };
    S = joinSplice(D, S, { idx: 0, unit: 4, side: "B" }, "new");
    S = joinSplice(D, S, { idx: 0, unit: 5, side: "B" }, S.splices!.at(-1)!.id);
    const cfg = build(D, S);
    const pot = cfg.ops.find((o) => o.type === "pot")!;
    expect(pot.places).toBe(10);
    const covered = cfg.ops.filter((o) => o.type === "solderConn");
    const pfs = new Set(covered.map((o) => pfOf(cfg, o)));
    // Со сростком концы расходятся по своим ПФ (pf-A1…, pf-B1…): заливка — одна, в изделии.
    expect(pfs.size).toBeGreaterThan(1);
    expect(pfOf(cfg, pot)).toBe("pf-final");
    covered.forEach((o) => expect(cfg.ops.indexOf(o)).toBeLessThan(cfg.ops.indexOf(pot)));
    const own = cfg.ops.filter((o) => pfOf(cfg, o) === pfOf(cfg, pot));
    own.filter((o) => o.type === "heatTut" && !o.markTube).forEach((o) => expect(cfg.ops.indexOf(o)).toBeLessThan(cfg.ops.indexOf(pot)));
    own.filter((o) => o.type === "insMark").forEach((o) => expect(cfg.ops.indexOf(o)).toBeGreaterThan(cfg.ops.indexOf(pot)));
  });

  it("паяные ветви РШ-2 со ТУТ слоем на ветвь: заливка не в ветви, а в изделии — после надевания и усадки ТУТ всех ветвей", () => {
    const kit = [C("k0", "Соед", "РШ-2", 3, "шт"), C("k1", "Провод", "МПО 0,5", 6, "м"), C("k2", "Др", "КЗ-2", 1, "шт", { title: "Компаунд" }),
      C("k3", "Соед", "DB-9M", 1, "шт"), C("k4", "ТУТ", "ТУТ 16/8мм, черная", 0.9, "м")];
    const tmpl = [...TEMPLATES, ...([["ins-tut", "INS_TUT | Монтаж", "Монтаж"], ["heat-tyt-short", "HEAT_TYT_short | Усадка", "Усадка"],
      ["cut-tut-short", "CUT_TUT_short | Резка", "Резка"], ["sdr-gx16", "SDR_GX16 | Пайка", "Пайка"]] as const).map(([id, title, category]) => ({ id, title, category }))];
    const D = data(kit, tmpl);
    let S = complexByHand(initState(D));
    S = { ...S, markRows: [], mark: false, hs: { ...S.hs, enabled: false }, seal: { enabled: false, mat: "", places: "" } };
    S = addEndpoint(S, "A");
    while (S.endpoints.filter((e) => e.side === "B").length < 3) S = addEndpoint(S, "B");
    S = { ...S, wires: [{ idx: 0, compId: "k1", length: 1000, qty: 6 }], nextWireIdx: 1, advancedLength: true };
    const a = S.endpoints.find((e) => e.side === "A")!.id, bs = S.endpoints.filter((e) => e.side === "B").map((e) => e.id);
    S = updateEndpoint(D, S, a, { connId: "k3" });
    S = updateEndpoint(D, S, a, { label: "X1", method: "solder" });
    bs.forEach((ep, i) => { S = updateEndpoint(D, S, ep, { connId: "k0" }); S = updateEndpoint(D, S, ep, { label: `X${i + 2}`, method: "solder" }); });
    for (let u = 0; u < 6; u++) S = assignPinJoined(D, S, a, 0, u, u + 1);
    bs.forEach((ep, k) => { for (let p = 1; p <= 2; p++) S = assignPinJoined(D, S, ep, 0, k * 2 + p - 1, p); });
    S = { ...S, wrap: { enabled: true, slots: S.wrap.slots.map((slot, i) => (i === 0 ? { mat: "k4", kind: "braid" as const, len: "900" } : { ...slot, mat: "" })) },
      pot: { on: true, mat: "", conns: ["РШ-2"] }, genRules: GEN_RULES_GROUPS_ };
    const cfg = build(D, S);
    const pot = cfg.ops.find((o) => o.type === "pot")!;
    expect(pot.places).toBe(3);
    const branches = cfg.route.blocks.filter((b) => /^pf-B\d$/.test(b.key)).map((b) => b.key);
    expect(branches).toHaveLength(3);
    expect(pfOf(cfg, pot)).toBe("pf-final");
    cfg.ops.filter((o) => /^layer(On|Heat)B/.test(String(o.opKey)) || o.type === "solderConn")
      .forEach((o) => expect(cfg.ops.indexOf(o)).toBeLessThan(cfg.ops.indexOf(pot)));
    expect((pot.groupEnds as Array<{ label: string }>).map((r) => r.label)).toEqual(["X2", "X2", "X3", "X3", "X4", "X4"]);
  });

  it("компаунд есть, паяных одноконтактных концов нет: заливка сама не включается; включённая без концов — ошибка сборки", () => {
    const D = data();
    const crimp = { ...form(D), endpoints: form(D).endpoints.map((e) => ({ ...e, method: "crimp" as const })) };
    expect(build(D, crimp).ops.some((o) => o.type === "pot")).toBe(false);
    expect(makeGen(D, crimp).validate().warnings.some((w) => /Заливка/.test(w))).toBe(false);
    // Включённая технологом заливка с концами «сам» при одном обжиме — тоже нечего заливать.
    const forced = { ...crimp, pot: { on: true, mat: "", conns: null } };
    expect(build(D, forced).ops.some((o) => o.type === "pot")).toBe(false);
  });

  it("окно перевода у карты версии 2: «вне операций» — только разница; перевод ничего не меняет — окна нет", () => {
    const D = data();
    // DB-9M вне операций и по версии 2, и по 3 — строкой окна не идёт; компаунд по версии 3 входит в заливку — строка «войдёт».
    expect(makeGen(D, form(D, GEN_RULES_1217_)).rulesDiff_().filter((r) => r.path === "kitNotInOperations")).toEqual([
      { what: "Состав вне операций — войдёт в операции", before: "КЗ-2 × 1 — др", after: "", path: "kitNotInOperations" }]);
    // Нет компаунда и все концы разные — версия 3 ничего не меняет.
    const D2 = data(KIT.filter((c) => c.id !== "k2"));
    const S2 = form(D2, GEN_RULES_1217_);
    const distinct = { ...S2, endpoints: S2.endpoints.map((e, i) => ({ ...e, solderStrip: String(4 + i) })) };
    // Предупреждение «Пробные образцы» (правила 5) — новое в окне перевода, к «вне операций» отношения не имеет.
    // Правила 7: перевод меняет ещё буквы концов — одной строкой.
    expect(makeGen(D2, distinct).rulesDiff_().filter((r) => !/^Пробные образцы/.test(r.after))).toEqual([expect.objectContaining({ what: "Буквы концов провода в подписях", before: "А и В", after: "А и Б", path: "endLetters" })]);
  });

  it("концы на разных ПФ (ветви) в одну операцию не сливаются", () => {
    const op = (key: string, epId: string, pf: string) => ({ type: "solderConn", opKey: key, label: `Пайка ${epId}`, epId, side: "A" as const, pf });
    const ctx = { ownerOf: (o: { epId?: string }) => o.epId || null, endSig: () => "same", opSig: () => "same", nameOf: (id: string) => id, sideWord: () => "" };
    const split = groupEndOps_([op("s1", "X1", "pf-A1"), op("s2", "X2", "pf-A2"), op("s3", "X3", "pf-A2")], ctx);
    expect(split.map((o) => o.opKey)).toEqual(["s1", "s2G"]);
    expect(split[1].epIds).toEqual(["X2", "X3"]);
  });

  it("строки окна о ПФ и стрелках — словами", () => {
    const route = (edges: Array<Record<string, unknown>>) => ({ route: { blocks: [{ key: "pf-a", name: "Резка" }, { key: "pf-b", name: "Изделие" }, { key: "pf-c", name: "Ветвь X1" }], edges } });
    const rows = configDiff_(route([{ from: "pf-a", to: "pf-b", items: ["МГТФ — 2 шт"] }]),
      route([{ from: "pf-a", to: "pf-b", items: ["МГТФ — 2 шт"] }, { from: "pf-c", to: "pf-b", items: ["Ветвь X1"] }]));
    expect(rows).toEqual([{ what: "Стрелка ПФ «Ветвь X1» → «Изделие» — новая", before: "", after: "Ветвь X1", path: "route.edges.[pf-c>pf-b]" }]);
    expect(rows.every((r) => !/undefined|[{}]/.test(r.what + r.before + r.after))).toBe(true);
  });
});

describe("окно перевода — словами", () => {
  it("таблица концов, концы, компаунд и места — словами, не JSON", () => {
    const op = (extra: Record<string, unknown>) => ({ opKey: "potG", label: "Заливка", ...extra });
    const rows = configDiff_({ ops: [op({ places: 2, material: { art: "КЗ-2", name: "КЗ-2", qty: 1, unit: "шт" },
      groupEnds: [{ epId: "e1", label: "X1", wire: "МПО 0,5", pin: "1" }], epIds: ["e1", "e2"] })] },
    { ops: [op({ places: 3, material: { art: "КЗ-2", name: "КЗ-2", qty: 0.5, unit: "кг" },
      groupEnds: [{ epId: "e1", label: "X1", wire: "МПО 0,5", pin: "1" }, { epId: "e2", label: "X2", wire: "МПО 0,5", pin: "1" }], epIds: ["e1", "e2", "e3"] })] });
    expect(rows).toEqual(expect.arrayContaining([
      expect.objectContaining({ what: "Операция «Заливка»: мест", before: "2", after: "3" }),
      expect.objectContaining({ what: "Операция «Заливка»: материал · количество", before: "1", after: "0.5" }),
      expect.objectContaining({ what: "Операция «Заливка»: материал · единица", before: "шт", after: "кг" }),
      expect.objectContaining({ what: "Операция «Заливка»: концов в операции", before: "2", after: "3" }),
    ]));
    expect(rows.find((r) => r.path.endsWith("groupEnds"))?.after ?? rows.find((r) => /таблица концов/.test(r.what))?.after).toMatch(/X2 — МПО 0,5, конт\. 1/);
    expect(rows.every((r) => !/[{}"]/.test(r.before + r.after))).toBe(true);
  });
});

describe("подписи и копия разъёма", () => {
  it("диапазоны: подряд — через «…», иначе через запятую", () => {
    expect(rangeText_(["X1", "X2", "X3", "X5", "X6"])).toBe("X1…X3, X5, X6");
    expect(rangeText_(["А1", "А2", "А3", "В1", "В2", "В3"])).toBe("А1…А3, В1…В3");
    expect(rangeText_(["GIMBAL", "X2"])).toBe("GIMBAL, X2");
  });

  it("обозначения копий — следующие свободные", () => {
    expect(nextDesignations_("X1", ["X1", "X3"], 3)).toEqual(["X2", "X4", "X5"]);
    expect(nextDesignations_("GIMBAL", [], 2)).toEqual(["", ""]);
  });

  it("копия разъёма: тот же разъём и настройки, без контактов, в конце стороны; копии независимы", () => {
    const D = data();
    let S = form(D);
    const a1 = S.endpoints.find((e) => e.side === "A")!;
    S = updateEndpoint(D, S, a1.id, { solderStrip: "6" });
    const before = S.endpoints.length;
    const next = copyEndpoint_(S, a1.id, 3);
    const copies = next.endpoints.slice(before);
    expect(copies).toHaveLength(3);
    // Номер — по своей стороне (ревью 1495): на А заняты X1…X6 — копии X7…X9, хотя X7… есть на стороне В (КД «Xn → Xn»).
    expect(copies.map((e) => e.label)).toEqual(["X7", "X8", "X9"]);
    copies.forEach((e) => expect(e).toMatchObject({ side: "A", connId: "k0", method: "solder", solderStrip: "6", wireIdxs: [] }));
    copies.forEach((e) => expect(e.pins).toBeUndefined());
    expect(new Set(next.endpoints.map((e) => e.id)).size).toBe(next.endpoints.length);
    const edited = updateEndpoint(D, next, copies[0].id, { solderStrip: "9" });
    expect(edited.endpoints.find((e) => e.id === copies[1].id)?.solderStrip).toBe("6");
    expect(copyEndpoint_(S, a1.id, 0)).toBe(S);
  });
});
