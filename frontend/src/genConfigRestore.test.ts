// @vitest-environment node
import { describe, expect, it, vi } from "vitest";
import golden from "./fixtures/gen713k4Rev17.json";
import { genSnapshot, restoreCoaxFromConfig, restoreFromSnapshot, snapshotFromConfig } from "./genBuildState";
import releaseFixture from "./__fixtures__/tcN01RestoreRelease.json";
import { FIT_STOPPED, comparableConfig, formConfig, restoreCheck, restoreLosses, restoreNote, stateFromConfig } from "./genConfigRestore";
import ENRICHED from "./genEnrichedKeys.json";
import { addCustomOp, addLibraryOp, emptyManual, manualConfig, manualFromConfig, updateOp, type LibraryCard } from "./manualLogic";
import { harness663, harness708k5, harnessKb14, D663 } from "./tcGenComplex663.fixture";
import { D, DSA, fullHarness, harness } from "./tcGenRealHarness.fixture";
import {
  addEndpoint, complexByHand, emptyRework, emptyState, ensureSeparateLengths, initState, makeGen, switchGenTab, toggleLengthMode, updateEndpoint,
  type Comp, type GenData, type GenState,
} from "./tcGenLogic";
import { KD_PRINT_KEY, MARK_KIND_TP80E, newMarkRow } from "./tcGenMarks";

/*
 * TC-N01: выданная ЭТК без снимка формы. Приёмка — круговая: форма, собранная обратно из `build_config`, строит ту же
 * сборку (после той же нормализации, что у сервера: без снимка формы) — значит «Проверка» без правок скажет «Изменений
 * нет», а одна правка даст ровно её.
 */
type Row = Record<string, unknown>;
const issued = (data: GenData, S: GenState): Row => {
  const gen = makeGen(data, S);
  const stuck = gen.stickTemplates();
  const formed = stuck ? { ...S, selectedTemplates: stuck } : S;
  return formConfig(data, formed)!;
};
/** Подгонка формы в проде ограничена по времени (FIT_MS); тесты проверяют сам подбор, а не скорость машины CI: без часов, только бюджет построений. */
const restoreOf = (data: GenData, config: unknown) => stateFromConfig(data, config, { ms: Infinity });
const roundTrip = (data: GenData, S: GenState) => {
  const cfg = issued(data, S);
  const back = restoreOf(data, cfg)!;
  return { cfg, back, again: formConfig(data, back.S) };
};

describe("round trip by tab", () => {
  const cases: Array<[string, GenData, () => GenState]> = [
    ["663К.1 КБ2: harness with splices in sleeves and free ends", D663, () => harness663()],
    ["663К.1 КБ14: tapes and braid on the trunk", harnessKb14().D, () => harnessKb14().S],
    ["708К.5 КБ1: one tape layer", harness708k5().D, () => harness708k5().S],
    ["«Жгут НВ4»: six connectors, splices, tails", D, () => harness(D)],
    ["«Жгут НВ4» full: tubes, marks, tails", DSA, () => fullHarness(DSA)],
  ];
  for (const [name, data, make] of cases) {
    it(name, () => {
      const { cfg, back, again } = roundTrip(data, make());
      expect(back.lost).toEqual([]);
      expect(again).toEqual(cfg);
    });
  }

  // Форма 713К.4 КБ1 (снимок ревизии 17) собрана нынешним генератором, снимок убран — круговая проверка на большом жгуте;
  // сохранённая сборка с прода здесь не участвует (реальные старые сборки 663К.2 — синтетическая «старая форма» ниже).
  it("713К.4 КБ1 form (rev. 17 snapshot) built by today's generator, restored without its snapshot", () => {
    const data: GenData = { ...DSA, components: golden.components as Comp[] };
    const snap = snapshotFromConfig({ gen_state: golden.gen_state })!;
    const S = ensureSeparateLengths(restoreFromSnapshot(data.components, initState(data), snap).S);
    const { cfg, back, again } = roundTrip(data, S);
    expect(back.lost).toEqual([]);
    expect(again).toEqual(cfg);
  });
});

// ── «Межплатная», кабель с жилами, КБ6-подобная сборка, коакс, ручная сборка, доработка ─────────────────────────────
const TEMPLATES = [
  { id: "cut", title: "CUT_WIRE_auto | Резка", category: "Резка" },
  { id: "prs", title: "PRS_TERMINAL_2.50 | Опрессовка терминалов", category: "Опрессовка терминалов" },
  { id: "ins", title: "INS_terminal_2.50 | Монтаж терминалов", category: "Монтаж терминалов" },
  { id: "tw", title: "TWIST | Свивка", category: "Свивка" },
  { id: "tin", title: "SDR_tin | Лужение", category: "Лужение" },
  { id: "pm", title: "PRINT_MARK | Печать маркировки", category: "Маркировка" },
  { id: "it", title: "INS_TUT | Надеть ТУТ", category: "Монтаж" },
  { id: "ht", title: "HEAT_TYT_short | Усадка ТУТ", category: "Усадка" },
  { id: "nvi", title: "PRS_НКИ/НВИ/РПИ | Опрессовка наконечников", category: "Опрессовка" },
  { id: "coaxCut", title: "CUT_WIRE_auto | Резка коакс", category: "Резка" },
];
const base = (components: Comp[], name = "Жгут XHP 150мм"): GenData => ({
  components, assemblyInfo: { "Индекс": "КБ1", "Наименование": name, "Кол-во": "60" }, templates: TEMPLATES,
  ops: [{ opNumber: "CUT_WIRE_auto", opName: "Резка", tOp: "12", tPrep: "60", tMachine: "3" }],
  terRecords: [{ article: "SXH-001T-P0.6", step: "2.50", strip: "2", lPlus: "5", lMinus: "3", applicator: "S12", awgFrom: "", awgTo: "", mm2From: "", mm2To: "" }],
  coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [],
});
const XH: Comp[] = [
  { id: "w1", type: "Провод", name: "МГТФ 0,12 красный", art: "МГТФ 0,12 красный", qty: 0.3 },
  { id: "w2", type: "Провод", name: "МГТФ 0,12 черный", art: "МГТФ 0,12 черный", qty: 0.3 },
  { id: "t", type: "Терминал", name: "Контакт XH", art: "SXH-001T-P0.6", qty: 4 },
  { id: "c", type: "Соед", name: "Колодка XH 2", art: "XHP-2", qty: 2 },
];

/** Пути различающихся листьев двух конфигураций. */
function changed(a: unknown, b: unknown, path = ""): string[] {
  if (JSON.stringify(a) === JSON.stringify(b)) return [];
  if (a && b && typeof a === "object" && typeof b === "object") {
    const keys = new Set([...Object.keys(a as object), ...Object.keys(b as object)]);
    return [...keys].flatMap((k) => changed((a as Row)[k], (b as Row)[k], `${path}.${k}`));
  }
  return [path];
}

describe("round trip: inter tab, twist, tin and strip", () => {
  it("«Межплатная»: terminals both sides, strip A, twist of all wires, tin on B", () => {
    const data = base(XH);
    let S = initState(data);
    for (const ep of S.endpoints) S = updateEndpoint(data, S, ep.id, { termId: "t", connId: "c" });
    S = updateEndpoint(data, S, S.endpoints[0].id, { otp: true, stripLen: "3" });
    S = { ...S, twist: { ...S.twist, enabled: true, mode: "all", wires: null, pitch: "15" }, tin: { enabled: true, wires: null, stripLen: "4" } };
    const { cfg, back, again } = roundTrip(data, S);
    expect((cfg.twist as Row).enabled).toBe(true);
    // 3 мм набрал технолог, но в сборке без снимка это не записано: число остаётся как в карте и названо — в БД.ТЕР другое.
    expect(back.lost).toEqual(["зачистка у конца А1 — 3 мм по карте, в БД.ТЕР у «SXH-001T-P0.6» — 2 мм; в форме оставлено по карте"]);
    expect(again).toEqual(cfg);
  });

  it("a multicore cable with core colours and pins", () => {
    const comps: Comp[] = [{ id: "k", type: "Кабель", name: "LiYY 4x0,25", art: "LiYY 4x0,25", qty: 0.5 },
      { id: "t", type: "Терминал", name: "Контакт XH", art: "SXH-001T-P0.6", qty: 8 }, { id: "c", type: "Соед", name: "Колодка XH 4", art: "XHP-4", qty: 2 }];
    const data = base(comps, "Кабель LiYY 300мм");
    let S = switchGenTab(initState(data), "complex");
    for (const ep of S.endpoints) S = updateEndpoint(data, S, ep.id, { termId: "t", connId: "c", termAuto: false });
    S = toggleLengthMode({ ...S, wires: [{ idx: 0, compId: "k", length: 300, qty: 1, cores: 4, coreColors: ["красный", "черный", "белый", "синий"] }], nextWireIdx: 1 }, 0);
    const { cfg, back, again } = roundTrip(data, S);
    expect(JSON.stringify(cfg.wires)).toContain("coreColors");
    expect(back.lost).toEqual([]);
    expect(again).toEqual(cfg);
  });
});

/** КБ6 663К.2-подобная: провод НВ4 1,5 с наконечниками НВИ на обоих концах, разделка 6/6, метки TP80E (демо-данные). */
const KB6: Comp[] = [
  { id: "kit-0", type: "Провод", name: "НВ4 1,5 красный", art: "НВ4 1,5 красный", qty: 0.42 },
  { id: "kit-1", type: "Терминал", name: "НВИ 1,5-4", art: "НВИ 1,5-4", qty: 2 },
  { id: "kit-2", type: "ТУТ", name: "Трубка термоусаживаемая маркировочная Ø 3,2 мм", art: "Трубка термоусаживаемая маркировочная Ø 3,2 мм", qty: 0.05 },
];
function kb6(data: GenData): GenState {
  let S = complexByHand(switchGenTab(initState(data), "complex"));
  S = { ...S, hs: { ...S.hs, enabled: false }, wrap: { ...S.wrap, enabled: false } };
  if (!S.endpoints.some((e) => e.side === "A")) S = addEndpoint(S, "A");
  if (!S.endpoints.some((e) => e.side === "B")) S = addEndpoint(S, "B");
  const [a, b] = [S.endpoints.find((e) => e.side === "A")!, S.endpoints.find((e) => e.side === "B")!];
  S = updateEndpoint(data, S, a.id, { label: "XS26", termId: "kit-1", termAuto: false, otp: true, stripLen: "6" });
  S = updateEndpoint(data, S, b.id, { label: "XS9", termId: "kit-1", termAuto: false, otp: true, stripLen: "6" });
  S = toggleLengthMode({ ...S, wires: [{ idx: 0, compId: "kit-0", length: 420, qty: 1 }], nextWireIdx: 1 }, 0);
  return { ...S, mark: true, markRows: [
    newMarkRow({ target: "Разъём XS26", text: "FRX.663К.2.КБ6.{№} / DC24V", material: MARK_KIND_TP80E, place: "dist", mm: "20", qty: "1" }),
    newMarkRow({ target: "Разъём XS9", text: "DCIN / 02.207", material: MARK_KIND_TP80E, place: "dist", mm: "20", qty: "1" })] };
}

describe("КБ6-shaped card: lugs, strip 6/6, printed marks", () => {
  const data = base(KB6, "Кабельная сборка БЦТС.002.02.00000.207.00");
  it("round-trips with no change", () => {
    const { cfg, back, again } = roundTrip(data, kb6(data));
    expect(back.lost).toEqual([]);
    expect(again).toEqual(cfg);
    expect(restoreNote(back.lost)).toEqual({ warn: false, items: [],
      text: "Форма восстановлена из выданной ЭТК: параметры формы совпадают. Данные справочников и нормы сверит „Проверка“." });
  });

  it("the server's reference data in the stored config (wire Ø by refOwned, crimp norms) is not a loss", () => {
    const { cfg } = roundTrip(data, kb6(data));
    const stored = JSON.parse(JSON.stringify(cfg)) as Row;
    const wire = (stored.wires as Row[])[0];
    Object.assign(wire, { outerDiameter: 2.5, conductorDiameter: 1.29 });
    stored.refOwned = { "wires/0/outerDiameter": 2.5, "wires/0/conductorDiameter": 1.29 };
    (stored.ops as Row[]).forEach((op) => { op.terminalNorm = { applicator: "⚠ НЕТ ДАННЫХ" }; op.shrinkRequirements = []; });
    expect(restoreOf(data, stored)!.lost).toEqual([]);
  });

  it("an older stored shape without a snapshot: equipment of the card templates, linear timing, machine identity — all from the references", () => {
    // Синтетика по форме выданных до 14.10 карт (663К.2): сервер дописал оборудование карт операций (`equipmentTools`), узлы
    // погонной резки (`linearTiming`), модель станка резки, трубки операций; снимка формы нет. Демо-названия.
    const { cfg } = roundTrip(data, kb6(data));
    const stored = JSON.parse(JSON.stringify(cfg)) as Row;
    (stored.ops as Row[]).forEach((op, i) => {
      op.equipmentTools = [{ position: 0, tool: "EW-DEMO | Автомат демо", inventory_number: "ОБ.900", equipment_model_id: `m${i}`, name: "EW-DEMO | Автомат демо", inventory: "ОБ.900" }];
      op.linearTiming = { rollSpeed: "0,5", toolSeconds: "0,2", toolOps: "2" };
      op.markKit = { equipment: {}, norms: {} };
    });
    expect("gen_state" in stored).toBe(false);
    const back = restoreOf(data, stored)!;
    expect(back.lost).toEqual([]);
    expect(restoreNote(back.lost).text).toMatch(/параметры формы совпадают/);
    // Станок, который сервер переименовал по модели БД.ОБ или убрал (обеспечивающее оборудование), — тоже справочные данные.
    const machine = (extra: Row) => ({ ...cfg, ops: (cfg.ops as Row[]).map((op, i) => (i ? op : { ...op, machine: { model: "EW-DEMO", name: "Автомат", inventory: "ОБ.900", ...extra } })) });
    expect(restoreLosses(comparableConfig(machine({})), comparableConfig(machine({ name: "Автомат новый", equipment_model_id: "m1" })))).toEqual([]);
    const coax = { ...cfg, coax: { sideA: { article: "A", crimpHex: "5,41" }, vswrNorm: { max: 1.3 } } };
    expect(restoreLosses(comparableConfig({ ...cfg, coax: { sideA: { article: "A" } } }), comparableConfig(coax))).toEqual([]);
  });

  it("every key the server's enrichers write is dropped before the comparison (genEnrichedKeys.json)", () => {
    const { cfg } = roundTrip(data, kb6(data));
    const stored = JSON.parse(JSON.stringify(cfg)) as Row;
    (stored.ops as Row[]).forEach((op) => ENRICHED.op.forEach((key) => { op[key] = { from: "references" }; }));
    expect(restoreOf(data, stored)!.lost).toEqual([]);
  });

  it("names every difference in Russian: unknown keys are «прочие параметры», never a code; order is named with other lines", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const op = (key: string, extra: Row = {}) => ({ opKey: key, label: `Операция ${key}`, ...extra });
    const target = { ops: [op("a", { wrapLen: "10", tutParts: [1], sleeves: [1], mystery: 1 }), op("b"), op("c")], topology: { x: 1 }, oddTop: 1 };
    const built = { ops: [op("c"), op("b", { tPrep: "5" }), op("a", { wrapLen: "20", tutParts: [2], sleeves: [2], mystery: 2 })], topology: { x: 2 }, oddTop: 2 };
    const lost = restoreLosses(built, target);
    expect(lost).toEqual([
      "операция «Операция a»: не как в карте — длина ленты/оплётки, отрезки трубок, гильзы сростков, прочие параметры операции",
      "операция «Операция b»: не как в карте — время ПЗ",
      "порядок операций — не как в карте",
      "раскладка жгута — не как в карте",
      "прочие параметры сборки — не как в карте",
    ]);
    expect(lost.join(" ")).not.toMatch(/[a-z]{3,}/);
    expect(warn).toHaveBeenCalledWith(expect.stringContaining("«mystery»"));
    warn.mockRestore();
  });

  it("the notice lists every item: up to six as sentences, more as a full list; an edited form asks for the same check", () => {
    const six = Array.from({ length: 6 }, (_, i) => `пункт ${i + 1}`);
    expect(restoreNote(six)).toEqual({ warn: true, items: [],
      text: "Форма восстановлена из выданной ЭТК. Проверьте перед выпуском: пункт 1. Пункт 2. Пункт 3. Пункт 4. Пункт 5. Пункт 6." });
    const nine = [...six, "пункт 7", "пункт 8", "пункт 9"];
    expect(restoreNote(nine)).toEqual({ warn: true, items: nine.map((line) => line.replace("п", "П")),
      text: "Форма восстановлена из выданной ЭТК. Проверьте перед выпуском 9 пунктов — список ниже." });
    expect(restoreNote(["пункт 1"], true)).toEqual(restoreNote(["пункт 1"]));
    expect(restoreNote([], true).text).toBe("Форма восстановлена из выданной ЭТК. Что изменится в ЭТК — вместе с данными справочников и нормами — покажет „Проверка“.");
    expect(restoreNote(["пункт 1"], true, "собранной").text).toBe("Форма восстановлена из собранной ЭТК. Проверьте перед выпуском: пункт 1.");
  });

  it("the saved form carries the list only when there is one; without it, or with something else in its place, it opens as before", () => {
    const plain = genSnapshot(KB6, kb6(data), {}, {});
    expect(JSON.stringify(genSnapshot(KB6, kb6(data), {}, {}, []))).toBe(JSON.stringify(plain));
    expect(Object.keys(plain)).toEqual(["v", "kit", "S", "terEdits", "coaxAdd"]);
    const saved = (lost: unknown) => ({ gen_state: JSON.parse(JSON.stringify({ ...plain, lost })) });
    expect(snapshotFromConfig(saved(["пункт 1", "", 5, "пункт 2"]))!.lost).toEqual(["пункт 1", "пункт 2"]);
    for (const other of [undefined, null, "пункт", {}, []]) expect(snapshotFromConfig(saved(other))).not.toHaveProperty("lost");
  });

  it("the backend release test sends the config of the RESTORED form (__fixtures__/tcN01RestoreRelease.json)", () => {
    // test_generator_release.py выпускает `issued` (сборка без снимка, как у старых карт) и шлёт `restored` — то, что шлёт
    // «Пересборка» после восстановления формы: конфигурацию формы из stateFromConfig со свежим снимком.
    expect(releaseFixtureNow()).toEqual(releaseFixture);
  });

  it("the fitting is capped: a spent budget says so, the residue stays in the list", () => {
    const { cfg } = roundTrip(data, kb6(data));
    const stored = { ...cfg, ops: [...(cfg.ops as Row[]), { type: "custom", opKey: "demoExtra", label: "Операция демо" }] };
    const back = stateFromConfig(data, stored, { builds: 0, ms: Infinity })!;
    expect(back.lost[0]).toBe(FIT_STOPPED);
    expect(back.lost).toContain("операция «Операция демо» не повторяется");
  });

  it("the full harness is read, not searched for: it comes back whole even with no time left (a slow runner spent FIT_MS here)", () => {
    const cfg = issued(DSA, fullHarness(DSA));
    for (const limits of [{ ms: 0 }, { ms: Infinity }]) {
      const back = stateFromConfig(DSA, cfg, limits)!;
      expect(back.lost).toEqual([]);
      expect(formConfig(DSA, back.S)).toEqual(cfg);
    }
  });

  it("one edit — one wire length — changes only that wire's lengths", () => {
    const { cfg, back } = roundTrip(data, kb6(data));
    const S = { ...back.S, wires: back.S.wires.map((w) => ({ ...w, length: w.length - 210 })) };
    const paths = changed(cfg, formConfig(data, S)!);
    expect(paths.length).toBeGreaterThan(0);
    expect(paths.every((path) => /\.length$/.test(path))).toBe(true);
  });

  it("one edit — the terminal on one end — changes only that end", () => {
    const comps = [...KB6, { id: "kit-3", type: "Терминал", name: "РПИ-М 1,5-(4,8)", art: "РПИ-М 1,5-(4,8)", qty: 1 }];
    const d = base(comps, "Кабельная сборка БЦТС.002.02.00000.207.00");
    const { cfg, back } = roundTrip(d, kb6(d));
    const b = back.S.endpoints.find((e) => e.side === "B")!;
    const paths = changed(cfg, formConfig(d, { ...back.S, endpoints: back.S.endpoints.map((e) => (e.id === b.id ? { ...e, termId: "kit-3" } : e)) })!);
    expect(paths.some((path) => /ep\.termArt$/.test(path))).toBe(true);
    expect(paths.filter((path) => path.startsWith(".wires"))).toEqual([]);
  });

  it("a wire that left the kit is named in the notice, never dropped silently", () => {
    const { cfg } = roundTrip(data, kb6(data));
    const back = restoreOf({ ...data, components: KB6.filter((c) => c.id !== "kit-0") }, cfg)!;
    expect(back.lost[0]).toBe("кабеля «НВ4 1,5 красный» нет в составе");
    expect(restoreNote(back.lost).text).toMatch(/^Форма восстановлена из выданной ЭТК\. Проверьте перед выпуском: кабеля «НВ4 1,5 красный» нет в составе\. [А-Я].*\.$/);
    expect(back.lost.filter((line) => line.includes("НВ4 1,5 красный") && line.includes("составе"))).toHaveLength(1);
  });

  it("the marks on a wire that left the kit: the tube grows to Ø 6 and both the list and the form say so; the wire picked from the kit brings the card's tube back", () => {
    const wire = (id: string, art: string): Comp => ({ id, type: "Провод", name: art, art, qty: 0.42 });
    const before = { ...data, wireDia: DSA.wireDia, components: [wire("kit-0", "НВ4 0,2 белый"), KB6[1]] }, now = { ...before, components: [wire("kit-9", "НВ4 0,2 черный"), KB6[1]] };
    const { cfg } = roundTrip(before, kb6(before)), back = restoreOf(now, cfg)!;
    const seen = (S: GenState) => { const gen = makeGen(now, S); return [gen.getActiveOps().find((op) => op.opKey === KD_PRINT_KEY)!.label.match(/Ø [\d,]+/g), gen.validate().warnings.filter((line) => line.startsWith("Ø под меткой"))]; };
    expect(back.S.wires.map((w) => w.compId)).toEqual([""]);
    expect(back.lost[0]).toBe("кабеля «НВ4 0,2 белый» нет в составе");
    expect(back.lost.filter((line) => /«Печать маркировки .* Ø 3,2 .*: теперь — «Печать маркировки .* Ø 6 /.test(line))).toHaveLength(1);
    expect(seen(back.S)).toEqual([["Ø 6", "Ø 6"], [`Ø под меткой «${kb6(before).markRows[0].text}» неизвестен — взята трубка Ø 6`, "Ø под меткой «DCIN / 02.207» неизвестен — взята трубка Ø 6"]]);
    expect(seen({ ...back.S, wires: back.S.wires.map((w) => ({ ...w, compId: "kit-9" })) })).toEqual([["Ø 3,2", "Ø 3,2"], []]);
  });

  it("old marks shape (an «insMark» op with its marks, no TP80E print) comes back as mark rows", () => {
    const d = base(XH);
    let S = initState(d);
    for (const ep of S.endpoints) S = updateEndpoint(d, S, ep.id, { termId: "t", connId: "c" });
    S = { ...S, mark: true, markRows: [newMarkRow({ target: "Жгут", text: "X1", material: "", place: "free", where: "середина", qty: "1" })] };
    const { cfg, back, again } = roundTrip(d, S);
    expect((cfg.ops as Row[]).some((op) => op.type === "insMark")).toBe(true);
    expect(back.S.markRows.map((r) => r.text)).toEqual(["X1"]);
    expect(back.lost).toEqual([]);
    expect(again).toEqual(cfg);
  });
});

describe("other tabs", () => {
  it("coax: restoreCoaxFromConfig rebuilds the same config", () => {
    const data = base([{ id: "k", type: "Кабель", name: "RG316", art: "RG316", qty: 0.2 }, { id: "a", type: "Соед", name: "SMA", art: "SMA-J", qty: 1 },
      { id: "b", type: "Соед", name: "MCX R/A", art: "MCX-JW R/A", qty: 1 }], "Сборка RG316 150mm");
    const S = initState(data);
    expect(S.tab).toBe("coax");
    const cfg = formConfig(data, S)!;
    expect(stateFromConfig(data, cfg)).toBeNull();
    expect(restoreCheck(formConfig(data, restoreCoaxFromConfig(initState(data), cfg)), cfg)).toEqual([]);
  });

  it("manual assembly: manualFromConfig rebuilds the same config", () => {
    const CUT: LibraryCard = { id: "cut", code: "CUT_WIRE_hand", title: "CUT_WIRE_hand | Резка", name: "Резка", category: "Резка" };
    const head = { assemblyIndex: "КБ1", assemblyName: "Провод", partQty: 10 };
    const state = updateOp(addCustomOp(addLibraryOp(emptyManual(), CUT, [])), 2, { label: "Пайка экрана", opSec: "45", steps: "Зачистить\nОблудить" });
    const cfg = manualConfig(state, head);
    expect(restoreCheck(manualConfig(manualFromConfig(cfg)!, head), cfg)).toEqual([]);
  });

  it("rework: every field is in build_config.rework", () => {
    const data: GenData = { ...base([{ id: "incoming", art: "ДИ-1", name: "Давальческое изделие", type: "Изделие", qty: 2.5 }]),
      templates: ["CUT_WIRE_hand", "STRIP_WIRE", "SDR_tin", "INS_MARK"].map((code) => ({ id: code, title: `${code} | Операция`, category: "Операция" })) };
    const S: GenState = { ...emptyState(), tab: "rework", rework: { ...emptyRework(), compId: "incoming", length: "250", quantity: "10", ends: "AB",
      treatment: "tin", stripLen: "5", mark: true, markRows: [newMarkRow({ target: "Изделие", text: "П1", material: "", place: "free", qty: "1" })] } };
    const cfg = formConfig(data, S)!;
    const back = restoreOf(data, cfg)!;
    expect(back.lost).toEqual([]);
    expect(formConfig(data, back.S)).toEqual(cfg);
  });

  it("compares as the server does: no form snapshot, no kit outside operations, no hand-drawn route", () => {
    expect(comparableConfig({ ops: [], gen_state: { v: 1 }, kitNotInOperations: ["x"], route: { source: "manual" } })).toEqual({ ops: [] });
    expect(comparableConfig({ route: { source: "generated" } })).toEqual({ route: { source: "generated" } });
  });

  it("ignores the norms the ETK refresh issued from БД.ОП (the form takes them from БД.ОП itself)", () => {
    const accepted = [{ opKey: "coaxPinA", index: 2, type: "coaxPin", code: "SDR_COAX_pin", field: "tPrep", value: "150" }];
    expect(comparableConfig({ ops: [], operationNormsAccepted: accepted, operationNormsFromReference: [{ field: "tPrep" }] })).toEqual({ ops: [] });
  });
});

/** Общий с бэкендом фикстур (test_generator_release.py): выпущенная КБ6-подобная сборка без снимка и сборка её
 *  восстановленной формы со снимком. Обновить: `releaseFixtureNow()` → __fixtures__/tcN01RestoreRelease.json. */
function releaseFixtureNow() {
  // Коды операций — из БД.ОП (демо-нормы): сервер не выпускает операцию без кода.
  const codes = ["CUT_WIRE+2strip", "PRINT_MARK", "INS_TUT", "PRS_НКИ/НВИ/РПИ", "HEAT_TYT_short"];
  const data: GenData = { ...base(KB6, "Кабельная сборка демо"), templates: [...TEMPLATES, { id: "cut2", title: "CUT_WIRE+2strip | Резка с разделкой", category: "Резка" }],
    ops: codes.map((code) => ({ opNumber: code, opName: code, tOp: "10", tPrep: "60", tMachine: "0" })) };
  const { cfg } = roundTrip(data, kb6(data));
  // Выпущенная сборка без снимка. Сервер хранит её с оборудованием карт и узлами погонной резки — форма из такой сборки та же
  // (тестовый сервер справочников не держит и выдуманные ключи не убрал бы — поэтому в фикстуре сборка как её прислал генератор).
  const issued = cfg;
  const stored = { ...cfg, ops: (cfg.ops as Row[]).map((op) => ({ ...op,
    equipmentTools: [{ position: 0, tool: "EW-DEMO | Автомат демо", inventory_number: "ОБ.900", equipment_model_id: "demo", name: "EW-DEMO | Автомат демо", inventory: "ОБ.900" }],
    linearTiming: { rollSpeed: "0,5", toolSeconds: "0,2", toolOps: "2" } })) };
  const back = restoreOf(data, stored)!;
  expect(back.lost).toEqual([]);
  expect(formConfig(data, back.S)).toEqual(formConfig(data, restoreOf(data, issued)!.S));
  return { issued, restored: { ...formConfig(data, back.S)!, gen_state: genSnapshot(data.components, back.S, {}, {}) } };
}
