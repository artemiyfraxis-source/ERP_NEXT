import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { resetGeneratorRefs, TcGenerator } from "./TcGenerator";
import type { KitsetBom, ProjectTechcard } from "./api";
import { formConfig, stateFromConfig } from "./genConfigRestore";
import { addEndpoint, cableRecFromFields, CRIMP_BOTH_, cutterStrip_, GEN_RULES_, initState, makeGen, terFromFields, updateEndpoint, withEndNames_, type Comp, type Endpoint, type GenData, type GenState, type TerRec } from "./tcGenLogic";
import { checkList, toCheck } from "./test/pressBuild";
import { stripNorm, stripTolerance, withStripFacts } from "./etkStripTolerance";
import cutFixture from "./__fixtures__/terStripCut.json";

/*
 * БД.ТЕР пишет длину зачистки диапазоном с чертежа изготовителя («3,0 - 3,5», «5–6»), а станок — резка или полуавтомат STRIP_WIRE — ставит одно число:
 * большее (владелец 07.12: «5–6» под наконечник → 6). Диапазон уходил в резку текстом: в очереди резки было «нет в ЭТК: длина зачистки». Человеку, который
 * разделывает кабель руками, — диапазон. Что взяла сборка, то на форме видно и проверено.
 * Строк одного терминала несколько, на разные сечения, — длина из строки своего провода, как на листе опрессовки. Поиск терминала, припуски L+/L−, аппликатор и
 * проверка диапазона — прежние. База выдуманная.
 */
type Row = Record<string, unknown>;
const TEMPLATES = ([["Резка", ["CUT_WIRE_auto", "CUT_WIRE+1strip", "CUT_WIRE+2strip", "CUT_WIRE+1crimp", "CUT_WIRE+2crimp", "CUT_COAX+2strip"]], ["Разделка", ["STRIP_WIRE", "STRIP_CABLE"]], ["Опрессовка терминалов", ["PRS_TERMINAL_auto"]], ["Опрессовка наконечников", ["PRS_HKИ/НВИ/РПИ"]],
  ["Монтаж терминалов", ["INS_terminal_2.50"]], ["Пайка", ["SDR_DB"]]] as const).flatMap(([category, codes]) => codes.map((code) => ({ id: code, title: `${code} | ${code}`, category })));
const row = (article: string, strip: string, applicator = ""): TerRec => terFromFields(article, { terArticle: article, terStrip: strip, terApplicator: applicator, terStep: "2,5" });
const BASE = [row("НВИ 2.5-4", "5–6", "M32"), row("КТ-1.5", "2,0 - 2,5", "S11/A7"), row("КТ-20", "3,0 - 3,5", "S1/A2"), row("КТ-30", "6,35 - 7,62 (справочно)"), row("КТ-40", "2,8")];
const wire = (id: string, art: string): Comp => ({ id, type: "Провод", name: art, art, qty: 0.18 });
const WIRES = [wire("red", "МГТФ 0,2 красный"), wire("black", "МГТФ 0,2 черный")], CABLE: Comp = { id: "cab", type: "Кабель", name: "LiYY 2x0,25", art: "LiYY 2x0,25", qty: 0.18 };
const data = (wires: Comp[], a: string, b: string, terRecords = BASE): GenData => ({ components: [...wires, { id: "hub", type: "Соед", name: "Колодка К-2", art: "Колодка К-2", qty: 1 }, { id: "plug", type: "Соед", name: "Вилка В-2", art: "Вилка В-2", qty: 1 },
  { id: "ta", type: "Терминал", name: a, art: a, qty: 2 }, { id: "tb", type: "Терминал", name: b, art: b, qty: 2 }], assemblyInfo: { "Индекс": "КБ1", "Наименование": "Жгут опытный 180мм", "Кол-во": "10" }, projectNo: "П-1", itemIndex: "КБ1", partQty: 10,
  templates: TEMPLATES, ops: [], terRecords, coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [] });
/** Новая карта: терминал `a` у «А», `b` у «Б»; `ends` — отметки обоих концов. */
function form(D: GenData, ends: Partial<Endpoint> = {}, patch: Partial<GenState> = {}): GenState {
  let S: GenState = { ...withEndNames_({ ...initState(D), genRules: GEN_RULES_ }), ...patch };
  S.endpoints.forEach((ep) => { S = updateEndpoint(D, S, ep.id, { method: "crimp", connId: ep.side === "A" ? "hub" : "plug", termId: ep.side === "A" ? "ta" : "tb", ...ends }); });
  return S;
}
const PATHS: Array<[string, GenData, (D: GenData) => GenState, [string, string]]> = [
  ["crimpAtCut", data(WIRES, "КТ-1.5", "КТ-20"), (D) => form(D, {}, { crimpCut: true, crimpCutManual: true, crimpCutSide: CRIMP_BOTH_ }), ["2,5", "3,5"]],
  ["otp", data(WIRES, "НВИ 2.5-4", "КТ-20"), (D) => form(D, { otp: true }), ["6", "3,5"]],
  ["double", data(WIRES, "КТ-30", "КТ-20"), (D) => form(D, { double: true }), ["7,62", "3,5"]],
  // Кабель без роторного станка: сама резка — без зачистки, длины «Без зачистки (ОТП)» — в общей разделке сборки.
  ["common", data([CABLE], "КТ-30", "КТ-20"), (D) => form(D, { otp: true }, { rotor: false }), ["7,62", "3,5"]],
];
const cutFixtureNow = () => Object.fromEntries(PATHS.map(([name, D, make]) => [name, makeGen(D, make(D)).validate().cfg]));
/** Что получит станок: зачистка своей операции резки, а нет её — общая разделка сборки. */
const cutOf = (cfg: Row) => { const strip = ((cfg.ops as Row[]).find((op) => /^cutWire/.test(String(op.type)))!.strip ?? cfg.strip) as Row; return [strip.lenA, strip.lenB]; };

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); resetGeneratorRefs(); });

describe("one number for the cutting machine", () => {
  it.each([["3,0 - 3,5", "3,5"], ["5–6", "6"], ["2,50—3,50", "3,50"], ["6,35 - 7,62 (справочно)", "7,62"], ["3 - 3", "3"], ["3,5 - 3,0", "3,5"], ["2.9 - 3.4 мм", "3.4"], ["2,8", "2,8"], ["2,8 (справочно)", "2,8"], ["—", "—"], ["", ""],
    ["по месту", "по месту"], ["3 - 4 - 5", "3 - 4 - 5"]])("«%s» → «%s»", (text, number) => expect(cutterStrip_(text)).toBe(number));

  it.each(PATHS)("%s: the larger end of each range", (_name, D, make, numbers) => {
    const S = make(D), check = makeGen(D, S).validate();
    expect([check.error, cutOf(check.cfg)]).toEqual(["", numbers]);
    // Ни одного диапазона базы в том, что берёт станок: ни в разделке, ни в названиях. Общую разделку, когда у резки своя, станок не берёт — в ней запись базы, как на main.
    const own = (check.cfg.ops as Row[]).every((op) => op.type !== "cutWire"), { strip: common, ...rest } = check.cfg;
    expect(BASE.map((rec) => rec.strip).filter((strip) => /[-–]/.test(strip) && JSON.stringify(own ? rest : check.cfg).includes(strip))).toEqual([]);
    if (_name === "otp") expect(common).toEqual({ a: true, b: true, lenA: "5–6", lenB: "3,0 - 3,5" });
  });

  it("a number typed at the connector goes as typed; a plain number of the base goes as the base writes it", () => {
    const D = data(WIRES, "КТ-40", "КТ-20");
    let S = form(D, { otp: true });
    expect(cutOf(makeGen(D, S).validate().cfg)).toEqual(["2,8", "3,5"]);
    S = updateEndpoint(D, S, S.endpoints.find((ep) => ep.side === "B")!.id, { stripLen: "3,2" });
    expect(cutOf(makeGen(D, S).validate().cfg)).toEqual(["2,8", "3,2"]);
  });

  /** Зачистка жил кабеля в оболочке у разъёма: после роторного станка — своя операция на STRIP_WIRE, без него — «Разделка кабеля» руками. */
  const cores = (D: GenData, S: GenState) => makeGen(D, S).getActiveOps().filter((op) => op.type === "stripCable").map((op) => op.label);
  const picked = (S: GenState, key: string, code: string): GenState => ({ ...S, selectedTemplates: { ...S.selectedTemplates, [key]: code }, manualTemplates: [...S.manualTemplates, key] });
  it("the cores of a jacketed cable: the stripper has one setting and gets the larger number, a person keeps the base's text; the card decides", () => {
    const D = data([CABLE], "КТ-30", "КТ-20"), stripper = form(D, {}, { rotor: true }), hand = form(D, {}, { rotor: false });
    expect(cores(D, stripper)).toEqual(["Зачистка жил под обжим А1 (7,62 мм) — 2 шт", "Зачистка жил под обжим Б1 (3,5 мм) — 2 шт"]);
    expect(cores(D, hand)).toEqual(["Разделка кабеля под обжим А1 (оболочка 20 мм, жилы 6,35 - 7,62 (справочно) мм) — 1 конц.", "Разделка кабеля под обжим Б1 (оболочка 20 мм, жилы 3,0 - 3,5 мм) — 1 конц."]);
    expect(cores(D, picked(stripper, "stripCoresA1", "STRIP_CABLE"))[0]).toBe("Зачистка жил под обжим А1 (6,35 - 7,62 (справочно) мм) — 2 шт");
    expect(cores(D, picked(hand, "stripCableA1", "STRIP_WIRE"))[0]).toBe("Разделка кабеля под обжим А1 (оболочка 20 мм, жилы 7,62 мм) — 1 конц.");
  });

  /** Эти же карты сервер проводит через лист ЭТК, очередь резки и номинал ОБ.019: backend/tests/production/test_cutting_ter_strip.py. Обновить — записать
   *  `cutFixtureNow()` в __fixtures__/terStripCut.json. */
  it("the cards the backend cutting test reads are the ones the generator builds (__fixtures__/terStripCut.json)", () => {
    expect(JSON.parse(JSON.stringify(cutFixtureNow()))).toEqual(cutFixture);
  });
});

describe("«Проверить» lets no word into a number the machine takes", () => {
  const bad = (text: string) => `Поле «Зачистка А1»: «${text}» — не число: введите число, например 150,5.`;
  const D = (strip: string, wires = WIRES) => data(wires, "КТ-9", "КТ-20", [...BASE, row("КТ-9", strip, "A9")]);

  it.each(PATHS.map(([name, base, make]) => [name, base, make] as const))("%s: the base has words where the length should be", (_name, base, make) => {
    const wires = base.components.filter((c) => c.type === "Провод" || c.type === "Кабель"), broken = D("по месту", wires), check = makeGen(broken, make(broken)).validate();
    expect([check.field, check.error]).toEqual(["Зачистка А1", bad("по месту")]);
    // Своё число у разъёма решает дело.
    const S = make(broken), typed = updateEndpoint(broken, S, S.endpoints[0].id, { stripLen: "4" });
    expect(makeGen(broken, typed).validate().error).toBe("");
  });

  it("where the press strips the wire itself, nobody takes the length and the words hold nobody back; a person cannot work by them either", () => {
    expect(makeGen(D("по месту"), form(D("по месту"))).validate().error).toBe("");
    for (const rotor of [true, false]) for (const otp of [true, false]) expect(makeGen(D("по месту", [CABLE]), form(D("по месту", [CABLE]), { otp }, { rotor })).validate().error).toBe(bad("по месту"));
  });

  it("a length typed before the terminal was taken off: still there for the hand strip — checked and seen, taken by nobody — not in the card", () => {
    const kit = data([CABLE], "КТ-30", "КТ-20"), left = (stripLen: string, rotor: boolean) => {
      const S = form(kit, { termId: "", stripLen }, { rotor }), gen = makeGen(kit, S), check = gen.validate();
      return [gen.stripTaker_(S.endpoints[0]), check.error, /3,?5?,?/.test(JSON.stringify((check.cfg.ops as Row[] | undefined)?.map((op) => [op.label, op.strip]) ?? []).replace(/"lenA":"20"|20 мм/g, ""))];
    };
    expect([left("3,5,", false), left("3", false), left("3,5,", true)]).toEqual([["hand", bad("3,5,"), false], ["hand", "", true], ["", "", false]]);
  });

  it("who takes the length: the machine, a person, or nobody", () => {
    const who = (kit: GenData, ends: Partial<Endpoint>, patch: Partial<GenState> = {}) => { const S = form(kit, ends, patch); return S.endpoints.map(makeGen(kit, S).stripTaker_); };
    const wires = data(WIRES, "КТ-1.5", "КТ-20"), cable = data([CABLE], "КТ-1.5", "КТ-20");
    expect([who(wires, {}), who(wires, { otp: true }), who(wires, { double: true }), who(wires, { otp: true, termId: "" }), who(wires, {}, { crimpCut: true, crimpCutManual: true, crimpCutSide: "A" })])
      .toEqual([["", ""], ["machine", "machine"], ["machine", "machine"], ["machine", "machine"], ["machine", ""]]);
    // «Без зачистки (ОТП)» у кабеля: после ротора жилы зачищает ОТП, без него лист простой резки показывает общую разделку сборки.
    expect([who(cable, {}), who(cable, {}, { rotor: false }), who(cable, { otp: true }), who(cable, { otp: true }, { rotor: false }), who(cable, { otp: true, termId: "" }), who(cable, { method: "solder", termId: "" })])
      .toEqual([["machine", "machine"], ["hand", "hand"], ["", ""], ["machine", "machine"], ["", ""], ["", ""]]);
  });

  it("a length typed at an end that lost its terminal, and the jacket at a crimped end, are checked too: the cut takes both", () => {
    const wires = data(WIRES, "КТ-1.5", "КТ-20"), lone = form(wires, { otp: true, termId: "", stripLen: "3,5," });
    expect(makeGen(wires, lone).validate().error).toBe(bad("3,5,"));
    const cable = data([CABLE], "КТ-1.5", "КТ-20"), jacket = form(cable, { jacket: "15,," });
    expect(makeGen(cable, jacket).validate().error).toBe("Поле «Разделка оболочки А1»: «15,,» — не число: введите число, например 150,5.");
  });

  it("the layers of a coax have their own fields: the braid is checked and each is called as on the form", () => {
    const coax: Comp = { id: "cab", type: "Кабель", name: "РК 50-2-11", art: "РК 50-2-11", qty: 0.18 }, kit = data([coax], "КТ-1.5", "КТ-20");
    const problem = (patch: Partial<Endpoint>) => {
      let S: GenState = { ...form(kit), tab: "inter" };
      S.endpoints.forEach((ep) => { S = updateEndpoint(kit, S, ep.id, { method: "solder", jacket: "15", shieldStrip: "8", solderStrip: "4", ...patch }); });
      const gen = makeGen(kit, S), check = gen.validate();
      return [S.wires.map(gen.isCoaxWire_), check.field ?? check.error];
    };
    expect([problem({}), problem({ shieldStrip: "8–9" }), problem({ solderStrip: "3-4" })]).toEqual([[[true], ""], [[true], "Оплётка А1"], [[true], "Диэлектрик А1"]]);
  });
});

describe("several rows of one article for different sections", () => {
  /** «X»: 30–26 AWG зачищают на 2,0–2,5 мм, 24–22 AWG — на 3,0–3,5. Генератор брал первую строку, а лист опрессовки — строку по сечению провода. */
  const x = (awg: [string, string], strip: string, more: Record<string, string> = {}): TerRec =>
    terFromFields(`${awg}|${strip}`, { terArticle: "X", awgFrom: awg[0], awgTo: awg[1], terStrip: strip, terStep: "2,5", ...more });
  const THIN = x(["30", "26"], "2,0-2,5"), THICK = x(["24", "22"], "3,0-3,5");
  const kit = (rows: TerRec[], ...wires: string[]) => data(wires.map((art, i) => wire(`w${i}`, art)), "X", "КТ-20", [...rows, ...BASE]);
  const LISTED = "в БД.ТЕР несколько строк «X» (30–26 AWG — 2,0–2,5 мм; 24–22 AWG — 3,0–3,5 мм)";
  const FIX = "Введите длину в это поле — или поправьте сечения строк в базе, лишнюю уберите в архив и обновите страницу.";
  /** Проводов у разъёма несколько: число поля — им всем. */
  const EACH = "Длина из этого поля пойдёт всем проводам разъёма: вводите её, только если она подходит каждому. Иначе ", APART = `${EACH}соберите карту на вкладке «Ручная сборка».`;
  const SHARED = `${EACH}поправьте сечения строк в базе, лишнюю уберите в архив и обновите страницу.`;
  const stop = (why: string, fix = FIX) => ["Зачистка А1", `Поле «Зачистка А1»: ${LISTED}, и ${why}. ${fix}`];
  /** Кабель, чьё сечение стоит только в базе кабелей (`mm2`; пусто — и там его нет); `own` — чем ещё он там записан. */
  const cable = (mm2: string, own: Record<string, string> = {}): GenData => ({ ...data([CABLE], "X", "КТ-20", [THIN, THICK, ...BASE]), wireDia: { marks: [], byAwg: {}, byGost: {}, gostAwg: { "0.12": 26, "0.35": 22 } },
    cableRecords: [cableRecFromFields({ "Марка": "LiYY 2x0,25", "Число жил": "2", ...(mm2 ? { "Сечение, мм2": mm2 } : {}), ...own }, "multi")!] });
  /** Партии резки: провода и длины обоих концов. */
  const batches = (D: GenData, S: GenState) => makeGen(D, S).getActiveOps().filter((op) => /^cutWire/.test(op.type)).map((op) => [op.wireIdxs!.map((idx) => S.wires.find((w) => w.idx === idx)!.compId).join("+"), op.strip?.lenA, op.strip?.lenB]);

  it("the machine gets the length of the wire's own row, in whatever order the base keeps them", () => {
    for (const rows of [[THIN, THICK], [THICK, THIN]]) for (const [art, number] of [["UL1007 22 AWG", "3,5"], ["UL1007 24AWG", "3,5"], ["UL1007 28 AWG", "2,5"], ["МГТФ 0,12", "2,5"]]) for (const ends of [{ otp: true }, { double: true }]) {
      const D = kit(rows, art), check = makeGen(D, form(D, ends)).validate();
      expect([art, check.error, cutOf(check.cfg)]).toEqual([art, "", [number, "3,5"]]);
    }
  });

  it("wires of both sections at one connector: a batch of the cut for each, the length of each its own", () => {
    const D = kit([THIN, THICK], "UL1007 22 AWG", "UL1007 28 AWG"), S = form(D, { otp: true });
    expect([makeGen(D, S).validate().error, batches(D, S)]).toEqual(["", [["w0", "3,5", "3,5"], ["w1", "2,5", "3,5"]]]);
    // Общую разделку в такой карте печатает только лист сростков: запись первой строки, как и раньше, — не пустая: вместо неё он взял бы длину другого конца.
    expect((makeGen(D, S).validate().cfg.strip as Row).lenA).toBe("2,0-2,5");
    // Станку «3,0–3,5» и «3,5» — одно число: партия одна, и на форме оно одно.
    const equal = kit([x(["30", "26"], "3,5"), THICK], "UL1007 22 AWG", "UL1007 28 AWG"), E = form(equal, { otp: true }), gen = makeGen(equal, E);
    expect([batches(equal, E), gen.terStrips_(E.endpoints[0]), makeGen(D, S).terStrips_(S.endpoints[0])]).toEqual([[["w0+w1", "3,5", "3,5"]], ["3,0-3,5"], ["3,0-3,5", "2,0-2,5"]]);
    // Одна строка на оба сечения — одна партия, как и была.
    const one = kit([x(["30", "22"], "3,0-3,5")], "UL1007 22 AWG", "UL1007 28 AWG"), T = form(one, { otp: true });
    expect(batches(one, T)).toEqual([["w0+w1", "3,5", "3,5"]]);
  });

  it("a cut without a strip of its own is set by the common one, whatever wires it cuts: no length for it — the card stops, the first row's is not sent", () => {
    // Провода 22 и 28 AWG приходят на А1 зачищенными, рядом — провод между разъёмами без отметки «Без зачистки (ОТП)»: резка его не зачищает.
    const D = kit([THIN, THICK], "UL1007 22 AWG", "UL1007 28 AWG", "МГТФ 0,2 красный");
    let S = addEndpoint({ ...form(D), tab: "complex" }, "A");
    S = updateEndpoint(D, S, "a1", { otp: true, wireIdxs: [0, 1] });
    S = updateEndpoint(D, S, S.endpoints.at(-1)!.id, { method: "crimp", connId: "hub", termId: "tb", wireIdxs: [2] });
    const cut = batches(D, S), check = makeGen(D, S).validate();
    expect([S.endpoints.map((ep) => [ep.side, ep.otp, ep.wireIdxs]), cut]).toEqual([[["A", true, [0, 1]], ["B", false, []], ["A", false, [2]]], [["w0", "3,5", ""], ["w1", "2,5", ""], ["w2", undefined, undefined]]]);
    expect([check.field, check.error]).toEqual(stop("проводам «UL1007 22 AWG», «UL1007 28 AWG» нужны разные, а общая разделка сборки одна — она на листе каждой резки без своей зачистки", APART));
    expect(makeGen(D, S).terStrips_(S.endpoints[0])).toBeNull(); // поле «Зачистка» тоже говорит, что длина не взята
    // Длину ввели — она и в общей разделке; один провод на разъёме — у него своя строка.
    const strip = (state: GenState) => { const { error, cfg } = makeGen(D, state).validate(); return [error, (cfg.strip as Row).lenA]; };
    expect([strip(updateEndpoint(D, S, "a1", { stripLen: "3" })), strip(updateEndpoint(D, S, "a1", { wireIdxs: [0] }))]).toEqual([["", "3"], ["", "3,5"]]);
    // Разъём без проводов длину общей разделке тоже не даёт — и не отдаёт длину первой строки.
    expect(makeGen(D, updateEndpoint(D, S, "a1", { wireIdxs: [9] })).validate().error).toBe(stop("какая из них нужна, не определить: проводов у разъёма нет")[1]);
    // Соседний провод тоже приходит зачищенным — резки без зачистки нет, останавливать нечего: общую разделку прочтёт только лист сростков.
    expect(strip(updateEndpoint(D, S, S.endpoints.at(-1)!.id, { otp: true }))).toEqual(["", "2,0-2,5"]);
  });

  it("the advice says that a typed length goes to every wire of the connector: rows that differ — «Ручная сборка», a wire of an unknown section — the base", () => {
    // У одного провода сечение названо, у другого нет: число поля достанется обоим.
    const D = kit([THIN, THICK], "UL1007 22 AWG", "Провод красный"), S = form(D, { otp: true }), check = makeGen(D, S).validate();
    expect([check.field, check.error]).toEqual(stop("какая из них для провода «Провод красный» (сечение не известно), по сечению не определить", SHARED));
    expect(batches(D, updateEndpoint(D, S, "a1", { stripLen: "3" })).map(([, a]) => a)).toEqual(["3"]);
  });

  it("«Доработка» and КОАКС cut by their own lines: the ends left from another tab do not stop them", () => {
    const D = kit([THIN, THICK], "UL1007 20 AWG"), S = form(D, { otp: true });
    expect(makeGen(D, S).openStrip_(S.endpoints[0])).not.toBe("");
    for (const tab of ["rework", "coax"] as const) {
      const gen = makeGen(D, { ...S, tab });
      expect([tab, S.endpoints.map((ep) => [gen.openStrip_(ep), gen.stripTaker_(ep)]), gen.validate().error]).toEqual([tab, [["", ""], ["", ""]], expect.not.stringContaining("Зачистка")]);
    }
  });

  it("one row taken both by the machine and by hand is one length in the field, as the machine is set to it", () => {
    // Без роторного станка, двойной обжим: отдельный провод зачищает резка — «3,5», кабель разделывают руками — «3,0-3,5»; строка в базе одна.
    const D = data([wire("w0", "UL1007 22 AWG"), CABLE], "X", "КТ-20", [THICK, ...BASE]), S = form(D, { double: true }, { rotor: false }), gen = makeGen(D, S);
    expect(gen.getActiveOps().filter((op) => /^cutWire/.test(op.type) || (op.type === "stripCable" && op.side === "A")).map((op) => [op.type, op.strip?.lenA, op.strip?.coreA])).toEqual([["cutWireStrip", "3,5", undefined], ["cutWire", undefined, undefined], ["stripCable", "20", "3,0-3,5"]]);
    expect([gen.stripTaker_(S.endpoints[0]), gen.terStrips_(S.endpoints[0])]).toEqual(["machine", ["3,0-3,5"]]);
  });

  it("the section names no single row: «Проверить» stops at the field, and no number goes to the machine; one typed there lets the card go", () => {
    const unknown = (name: string) => `какая из них для провода ${name}, по сечению не определить`;
    for (const [rows, art, why] of [[[THIN, THICK], "UL1007 20 AWG", unknown("«UL1007 20 AWG»")], [[THIN, THICK], "Провод красный", unknown("«Провод красный» (сечение не известно)")]] as const) {
      const D = kit([...rows], art), S = form(D, { otp: true }), check = makeGen(D, S).validate();
      expect([batches(D, S), check.field, check.error]).toEqual([[["w0", "", "3,5"]], ...stop(why)]);
      const typed = updateEndpoint(D, S, "a1", { stripLen: "3" });
      expect([makeGen(D, typed).validate().error, batches(D, typed)]).toEqual(["", [["w0", "3", "3,5"]]]);
    }
    // Провод входит в обе строки: чья длина его, сечение тоже не говорит.
    const both = kit([THIN, x(["26", "22"], "3,0-3,5")], "UL1007 26 AWG");
    expect(makeGen(both, form(both, { otp: true })).validate().error).toContain("(30–26 AWG — 2,0–2,5 мм; 26–22 AWG — 3,0–3,5 мм), и какая из них для провода «UL1007 26 AWG»");
    // Строка ровно на его сечение главнее вилки — как у сервера.
    const exact = kit([x(["30", "22"], "2,0-2,5"), x(["26", "26"], "4,0")], "UL1007 26 AWG");
    expect(cutOf(makeGen(exact, form(exact, { otp: true })).validate().cfg)[0]).toBe("4,0");
  });

  it("it stops only what needs the length: rows that agree, a wire the press strips, a terminal with one live row go as before", () => {
    const go = (rows: TerRec[], ends: Partial<Endpoint>, art = "UL1007 20 AWG") => { const D = kit(rows, art), check = makeGen(D, form(D, ends)).validate(); return [check.error, ...(check.error ? [] : cutOf(check.cfg))]; };
    expect([go([THIN, x(["24", "22"], "2,0 - 2,5 (справочно)")], { otp: true }), go([x(["30", "26"], "2,5"), x(["24", "22"], "2,0–2,5")], { otp: true })]).toEqual([["", "2,5", "3,5"], ["", "2,5", "3,5"]]);
    expect(go([THIN, THICK], {})).toEqual(["", "", ""]);
    expect([go([{ ...THIN, archived: true }, THICK], { otp: true }), go([THIN], { otp: true })]).toEqual([["", "3,5", "3,5"], ["", "2,5", "3,5"]]);
  });

  it("the cores of a jacketed cable: its section is in the row of the cable base; by hand — the range of its own row", () => {
    const core = (mm2: string, rotor: boolean) => { const D = cable(mm2), S = form(D, {}, { rotor }), gen = makeGen(D, S); return [gen.getActiveOps().find((op) => op.type === "stripCable" && op.side === "A")!.label, gen.validate().error]; };
    expect([core("0,35", true), core("0,12", true), core("0,35", false)]).toEqual([["Зачистка жил под обжим А1 (3,5 мм) — 2 шт", ""], ["Зачистка жил под обжим А1 (2,5 мм) — 2 шт", ""], ["Разделка кабеля под обжим А1 (оболочка 20 мм, жилы 3,0-3,5 мм) — 1 конц.", ""]]);
    const why = "какая из них для провода «LiYY 2x0,25» (сечение не известно), по сечению не определить";
    expect([core("", true), core("", false)]).toEqual([["Зачистка жил под обжим А1 (? мм) — 2 шт", stop(why)[1]], ["Разделка кабеля под обжим А1 (оболочка 20 мм, жилы ? мм) — 1 конц.", stop(why)[1]]]);
  });

  it("cables of both sections at one connector: their cores are one operation of the stripper, it has no length for both, and the card stops", () => {
    const own = cable("0,35"), other: Comp = { ...CABLE, id: "cab2", name: "LiYCY 2x0,14", art: "LiYCY 2x0,14" };
    const D: GenData = { ...own, components: [...own.components, other], cableRecords: [...own.cableRecords!, cableRecFromFields({ "Марка": "LiYCY 2x0,14", "Число жил": "2", "Сечение, мм2": "0,12" }, "multi")!] };
    const S = form(D, {}, { rotor: true, wires: ["cab", "cab2"].map((compId, idx) => ({ idx, compId, length: 180, qty: 1 })) }), check = makeGen(D, S).validate();
    expect([check.field, check.error]).toEqual(stop("проводам «LiYY 2x0,25», «LiYCY 2x0,14» нужны разные, а операция у них одна", APART));
    expect(makeGen(D, updateEndpoint(D, S, "a1", { stripLen: "3" })).validate().error).toBe("");
  });

  it("the section comes from the cable's mark alone, as for the norms on the sheet: a row found by the supplier's article gives none", () => {
    const D = cable("0,35", { "Марка": "ЛиЙЙ-2", "Артикул поставщика": "LiYY" }), S = form(D, {}, { rotor: true }), gen = makeGen(D, S);
    // Для числа жил и оболочки запись по-прежнему находится и так.
    expect([gen.cableRecOf_(D.components[0])?.mark, gen.validate().error]).toEqual(["ЛиЙЙ-2", stop("какая из них для провода «LiYY 2x0,25» (сечение не известно), по сечению не определить")[1]]);
  });

  it("only the strip is of the wire's own row: the allowance stays that of the first one, and the cut is not shorter by it", () => {
    const rows = [x(["30", "26"], "2,5", { terLPlus: "2" }), x(["24", "22"], "3,5", { terLPlus: "5" })];
    const card = (base: TerRec[], ...wires: string[]) => { const D = kit(base, ...wires), S: GenState = { ...form(D, { otp: true }), measureMode: "inner" }, check = makeGen(D, S).validate();
      return [check.error, (check.cfg.wires as Row[]).map((w) => w.length), batches(D, S).map(([, lenA]) => lenA)]; };
    expect(card(rows, "UL1007 22 AWG", "UL1007 28 AWG")).toEqual(["", [182, 182], ["3,5", "2,5"]]);
    expect([card(rows, "UL1007 22 AWG"), card(rows, "UL1007 28 AWG"), card([rows[1], rows[0]], "UL1007 28 AWG")]).toEqual([["", [182], ["3,5"]], ["", [182], ["2,5"]], ["", [185], ["2,5"]]]);
  });

  it("the rows to choose from are those of the article the kit names, on the reel or loose, with the maker's word before it or not", () => {
    // У строк на сечения артикул на катушке один, россыпью названа только первая; прочерк в «BAG» — не артикул.
    const own = { terArticle: "КТ-77" }, rows = [x(["30", "26"], "2,0-2,5", { ...own, terArticleBag: "КТ-77-B" }), x(["24", "22"], "3,0-3,5", { ...own, terArticleBag: "-" }), terFromFields("y", { terArticle: "КТ-78", terArticleBag: "-", terStrip: "9" })];
    const strip = (named: string) => { const D = data([wire("w", "UL1007 22 AWG")], named, "КТ-20", [...rows, ...BASE]); return cutOf(makeGen(D, form(D, { otp: true })).validate().cfg)[0]; };
    expect(["КТ-77", "кт - 77", "JST КТ-77", "КТ-77-B", "JST КТ-77-B"].map(strip)).toEqual(["3,5", "3,5", "3,5", "2,5", "2,5"]);
    // Записан иначе — другая строка: сервер на листе опрессовки её тоже не возьмёт.
    rows[1] = { ...rows[1], article: "КТ 77" };
    expect(["КТ-77", "КТ 77"].map(strip)).toEqual(["2,5", "3,5"]);
  });

  it("a row in the archive is taken only while the terminal has no live one", () => {
    const strip = (...rows: TerRec[]) => { const D = kit(rows, "UL1007 28 AWG"); return cutOf(makeGen(D, form(D, { otp: true })).validate().cfg)[0]; };
    expect([strip({ ...THIN, archived: true }, THICK), strip(THICK, { ...THIN, archived: true }), strip({ ...THIN, archived: true })]).toEqual(["3,5", "3,5", "2,5"]);
  });

  it("a card built by the wire's row opens and builds as it was; one cut by the other row keeps its number, and the form says so", () => {
    const D = kit([THIN, THICK], "UL1007 22 AWG"), config = formConfig(D, form(D, { otp: true }))!, back = stateFromConfig(D, config, { ms: Infinity })!;
    expect([back.lost, back.S.endpoints.map((ep) => ep.stripLen || ""), formConfig(D, back.S)]).toEqual([[], ["", ""], config]);
    // Провода обоих сечений на разъёме: у каждого длина своя, и карта открывается той же.
    const pair = kit([THIN, THICK], "UL1007 22 AWG", "UL1007 28 AWG"), two = formConfig(pair, form(pair, { otp: true }))!, again = stateFromConfig(pair, two, { ms: Infinity })!;
    expect([again.lost, again.S.endpoints.map((ep) => [ep.otp, ep.stripLen || ""]), formConfig(pair, again.S)]).toEqual([[], [[true, ""], [true, ""]], two]);
    // Так эту карту собирал прежний генератор: 2,5 мм — из первой строки базы.
    const old = JSON.parse(JSON.stringify(config)) as Row;
    for (const strip of [(old.ops as Row[])[0].strip, old.strip] as Row[]) Object.assign(strip, { lenA: "2,5" });
    const kept = stateFromConfig(D, old, { ms: Infinity })!;
    expect([kept.S.endpoints.map((ep) => ep.stripLen || ""), kept.lost.filter((line) => line.startsWith("зачистка у конца А1"))]).toEqual([["2,5", ""], ["зачистка у конца А1 — 2,5 мм по карте, в БД.ТЕР у «X» — 3,0-3,5 мм; в форме оставлено по карте"]]);
    // Проводам обоих сечений он дал одну длину — эту же первую строку: карта её держит, а база одной длины на оба не даёт.
    const both = kit([THIN], "UL1007 22 AWG", "UL1007 28 AWG"), issued = formConfig(both, form(both, { otp: true }))!, now = kit([THIN, THICK], "UL1007 22 AWG", "UL1007 28 AWG"), mixed = stateFromConfig(now, issued, { ms: Infinity })!;
    expect([mixed.S.endpoints.map((ep) => ep.stripLen || ""), batches(now, mixed.S), mixed.lost]).toEqual([["2,5", ""], [["w0+w1", "2,5", "3,5"]], ["зачистка у конца А1 — 2,5 мм по карте; в БД.ТЕР у «X» несколько строк, и длину из них не взять; в форме оставлено по карте",
      "разделка концов: зачистка А 2,0-2,5 → 2,5 мм"]]);
  });

  it("the common strip of a card without a rotary machine: for the cable of that very cut, and it stops the card the same way", () => {
    const common = (mm2: string) => { const D = cable(mm2), check = makeGen(D, form(D, { otp: true }, { rotor: false })).validate(); return check.error ? [check.field] : cutOf(check.cfg); };
    expect([common("0,35"), common("0,12"), common("")]).toEqual([["3,5", "3,5"], ["2,5", "3,5"], ["Зачистка А1"]]);
  });
});

describe("the operation sheet reads the maker's range as the norm of the stripped end (допуск зачистки по умолчанию, владелец 28.12.2026)", () => {
  /** Карта, какой её печатает сервер из сборки генератора: числа резки, провода и строка терминала с записью базы (`terminalNorm`). */
  const sheet = (D: GenData, S: GenState) => {
    const cfg = makeGen(D, S).validate().cfg, ops = (cfg.ops as Row[]).filter((op) => /^(cutWire|prsTerm)/.test(String(op.type)));
    const norm = (side: unknown): Row => ({ bySection: [{ section: "0,2 мм²", strip: BASE.find((rec) => rec.article === D.components.find((c) => c.id === (side === "A" ? "ta" : "tb"))!.art)!.strip,
      wires: WIRES.map((item) => item.name) }] });
    const operations = ops.map((op, at): Row => ({ position: at + 1, type: op.type, code: op.type === "prsTerm" ? "PRS_TERMINAL_auto" : "CUT_WIRE+2strip", side: op.side, card: { steps: [{ kind: "Контроль", text: "Проверить длину зачистки сторон А и В.", tolerance: "по КД" }] },
      fields: { wires: op.wires, strip: op.strip, ...(op.type === "prsTerm" ? { crimpEnds: [{ ends: [op.side], art: "T", strip: "" }] } : {}) } }));
    const document = { operations, build_config: { tab: "inter", ops: ops.map((op) => ({ type: op.type, side: op.side, ...(op.type === "prsTerm" ? { terminalNorm: norm(op.side) } : {}) })) } };
    const cut = withStripFacts(operations[0], document), value = (end: "A" | "B") => String((ops[0].strip as Row)[`len${end}`]);
    return (["A", "B"] as const).map((end) => [stripNorm(cut, end, `${value(end)} мм`), stripTolerance(cut, end, `${value(end)} мм`)]);
  };
  it("the cut gets one number, «Проверить» holds it to the range of the crimp sheet, and no default tolerance is added", () => {
    const D = data(WIRES, "НВИ 2.5-4", "КТ-20");
    expect(sheet(D, form(D, { otp: true }))).toEqual([["5–6 мм", "6 мм"], ["3,0–3,5 мм", "3,5 мм"]]);
  });
  it("one number in the base says nothing of a tolerance: the default ±0,2 мм stays, as on main", () => {
    const D = data(WIRES, "КТ-40", "КТ-20");
    expect(sheet(D, form(D, { otp: true }))).toEqual([["2,8 ±0,2 мм", "2,8 ±0,2 мм"], ["3,0–3,5 мм", "3,5 мм"]]);
  });
});

describe("a card without a saved form", () => {
  it("the number the machine took from the base is the base's own length, not a typed one; a typed one stays typed", () => {
    for (const [, D, make] of PATHS) {
      const S = make(D), config = formConfig(D, S)!, back = stateFromConfig(D, config, { ms: Infinity })!;
      expect([back.lost, back.S.endpoints.map((ep) => ep.stripLen || ""), formConfig(D, back.S)]).toEqual([[], ["", ""], config]);
    }
    const [, D, make] = PATHS[1], typed = updateEndpoint(D, make(D), "b1", { stripLen: "3,2" }), back = stateFromConfig(D, formConfig(D, typed), { ms: Infinity })!;
    expect([back.lost, back.S.endpoints.map((ep) => ep.stripLen || "")]).toEqual([[], ["", "3,2"]]);
  });

  it("a card built with the range in its cut opens without a red field and rebuilds with the number", () => {
    const [, D, make] = PATHS[1], config = JSON.parse(JSON.stringify(formConfig(D, make(D)))) as Row;
    const old = { a: true, b: true, lenA: "5–6", lenB: "3,0 - 3,5" };
    Object.assign((config.ops as Row[])[0].strip as Row, old); Object.assign(config.strip as Row, old);
    const back = stateFromConfig(D, config, { ms: Infinity })!, check = makeGen(D, back.S).validate();
    expect([back.S.endpoints.map((ep) => ep.stripLen || ""), check.error, cutOf(check.cfg)]).toEqual([["", ""], "", ["6", "3,5"]]);
    // Диапазон был другой, чем в базе сейчас, — остаётся длина карты, одним числом, и об этом сказано.
    Object.assign((config.ops as Row[])[0].strip as Row, { lenB: "4,0 - 4,5" }); Object.assign(config.strip as Row, { lenB: "4,0 - 4,5" });
    const other = stateFromConfig(D, config, { ms: Infinity })!;
    expect([other.S.endpoints.map((ep) => ep.stripLen || ""), makeGen(D, other.S).validate().error, other.lost.filter((line) => line.startsWith("зачистка у конца Б1"))]).toEqual([["", "4,5"], "",
      ["зачистка у конца Б1 — 4,5 мм по карте, в БД.ТЕР у «КТ-20» — 3,0 - 3,5 мм; в форме оставлено по карте"]]);
  });

  it("the cores: a number on the stripper is the base's own, the number a technologist gave a person instead of the range stays typed", () => {
    const D = data([CABLE], "КТ-30", "КТ-20"), back = (rotor: boolean, stripLen = "") => {
      const S = updateEndpoint(D, form(D, {}, { rotor }), "b1", { stripLen }), config = formConfig(D, S)!, again = stateFromConfig(D, config, { ms: Infinity })!;
      expect([again.lost, formConfig(D, again.S)]).toEqual([[], config]);
      return again.S.endpoints.map((ep) => ep.stripLen || "");
    };
    expect([back(true), back(true, "3,2"), back(false), back(false, "3,5")]).toEqual([["", ""], ["", "3,2"], ["", ""], ["", "3,5"]]);
  });

  it("one range written in two ways is one length: «3,0–3,5» of the card is «3,0 - 3,5» of the base", () => {
    const [, D, make] = PATHS[1], old = JSON.parse(JSON.stringify(formConfig(D, make(D)))) as Row;
    for (const lenB of ["3,0–3,5", "3.0 - 3.5", "3 - 3,5", "3,0—3,5 мм", "3,0 - 3,5 (справочно)"]) {
      for (const strip of [(old.ops as Row[])[0].strip, old.strip] as Row[]) Object.assign(strip, { lenB });
      expect([lenB, ...stateFromConfig(D, old, { ms: Infinity })!.S.endpoints.map((ep) => ep.stripLen || "")]).toEqual([lenB, "", ""]);
    }
    // То же в зачистке жил: длина стоит в названии операции.
    const cable = data([CABLE], "КТ-30", "КТ-20"), config = JSON.parse(JSON.stringify(formConfig(cable, form(cable, {}, { rotor: true })))) as Row, op = (config.ops as Row[]).find((x) => x.opKey === "stripCoresB1")!;
    for (const text of ["3,0 - 3,5", "3,0–3,5"]) {
      op.label = `Зачистка жил под обжим Б1 (${text} мм) — 2 шт`;
      expect([text, stateFromConfig(cable, config, { ms: Infinity })!.S.endpoints.map((ep) => ep.stripLen || "")]).toEqual([text, ["", ""]]);
    }
  });
});

describe("on the form", () => {
  /** Генератор новой карты с проводом `cable` и терминалом «КТ-1.5». `rows` — другие строки базы для терминала `art`, `wires` — ещё провода. Что записано в базу, — в `sent`. */
  async function open(strip: string, cable: Comp = WIRES[0], { art = "КТ-1.5", rows = [], wires = [] }: { art?: string; rows?: Array<Record<string, string>>; wires?: Comp[] } = {}) {
    const sent: string[] = [], fields = { terArticle: "КТ-1.5", terStrip: strip, terLPlus: "4", terApplicator: "S19", terStep: "2,5" };
    const records = (rows.length ? rows : [fields]).map((own, i) => ({ id: `t${i + 1}`, tab: "ter", display_text: "", source_sheet: "", fields: own as Record<string, string> }));
    vi.spyOn(window, "confirm").mockImplementation((text) => { sent.push(`вопрос: ${text}`); return true; });
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const path = String(input), method = init?.method ?? "GET";
      let body: unknown = { metadata: null, columns: [], records: [], items: [], series: [], cards: [], by_section: [], applicator: "", crimp_height: "", pull_force: "" };
      if (path.split("?")[0] === "/api/techcards/templates") body = { metadata: null, items: TEMPLATES.map((t) => ({ ...t, code: t.id, side: "", name: t.id, steps: 1, tooling: 1 })) };
      if (path.startsWith("/api/references/tech-operations")) {
        if (method !== "GET") sent.push(`${method} ${path.split("/").at(-1)} ${init!.body}`);
        body = method === "PATCH" ? { ...records[0], fields: { ...records[0].fields, terLMinus: "3" } }
          : { metadata: null, columns: [], records: /tab=ter(&|$)/.test(path) ? records : [] };
      }
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    });
    const kit: KitsetBom = { project: "P-1", index: "КБ1", name: "Жгут опытный 180мм", run: "10", part_qty: "10", calc_source: "", calc_ops: [],
      components: [cable, ...wires, { id: "ta", type: "Терминал", name: art, art, qty: 2 }, { id: "hub", type: "Соед", name: "Колодка К-2", art: "Колодка К-2", qty: 2 }].map((c) => ({ ...c, kd: "" }) as KitsetBom["components"][number]) };
    const card = { id: "40000000-0000-0000-0000-000000000071", version: 1, project: "P-1", item_index: "КБ1", product_name: kit.name, source_calculation: "", deadline: null, status: "Черновик", revision: 0, manual_operation_keys: [], document: null,
      created_at: "2026-12-23T10:00:00+01:00", updated_at: "2026-12-23T10:00:00+01:00", issued_at: null } as unknown as ProjectTechcard;
    render(<TcGenerator card={card} busy={false} onBuild={vi.fn().mockResolvedValue(true)} onDiscard={vi.fn()} kit={kit} />);
    const end = within(await screen.findByLabelText("Нормы терминала А1"));
    return { sent, end, field: () => screen.getByLabelText("Зачистка А1") };
  }
  const preStripped = () => fireEvent.click(screen.getAllByLabelText(/^Без зачистки \(OTP\)/)[0]);

  it("the field shows the number the machine will be set to, with the base's range beside it", async () => {
    const { field, end } = await open("2,0 - 2,5");
    expect(screen.queryByText(/нет в БД\.ТЕР/)).not.toBeInTheDocument();
    // Провод зачищает пресс — длина, какой её пишет база.
    expect([field().getAttribute("placeholder"), end.getByText("из БД").textContent]).toEqual(["2,0 - 2,5", "из БД"]);
    preStripped();
    expect([field().getAttribute("placeholder"), end.getByText("из БД 2,0–2,5").closest("label")!.title]).toEqual(["2,5", "В БД.ТЕР — 2,0–2,5 мм. Станок ставит одно число: большее."]);
    // Число из базы — не своя длина: писать его поверх диапазона не предлагается.
    expect(end.queryByRole("button", { name: "Записать в БД" })).not.toBeInTheDocument();
    fireEvent.change(field(), { target: { value: "3" } });
    expect(end.queryByText(/^из БД/)).not.toBeInTheDocument();
  });

  /** «Межплатная»: два провода (кабеля) по 180 мм на разъёмах. */
  async function two(strip: string, first: Comp, second: Comp, more: { art?: string; rows?: Array<Record<string, string>> } = {}) {
    const { field } = await open(strip, first, { ...more, wires: [second] });
    fireEvent.click(screen.getByRole("tab", { name: "Межплатная" }));
    const end = within(await screen.findByLabelText("Нормы терминала А1"));
    fireEvent.change(screen.getByLabelText("Кабель 1"), { target: { value: first.id } });
    fireEvent.click(screen.getByRole("button", { name: "+ Добавить кабель" }));
    fireEvent.change(screen.getByLabelText("Кабель 2"), { target: { value: second.id } });
    fireEvent.change(screen.getByLabelText("Длина по чертежу"), { target: { value: "180" } });
    return { field, end };
  }

  it("one row of the base, taken by the machine and by hand, is one length in the field", async () => {
    const { field, end } = await two("3,0-3,5", WIRES[0], CABLE);
    // Без роторного станка, двойной обжим: отдельный провод зачищает резка — «3,5», кабель разделывают руками — «3,0-3,5».
    fireEvent.click(screen.getByLabelText(/^Роторный станок/));
    fireEvent.click(screen.getAllByLabelText(/^Двойной обжим/)[0]);
    expect([field().getAttribute("placeholder"), end.getByText("из БД 3,0–3,5").closest("label")!.title]).toEqual(["3,5", "В БД.ТЕР — 3,0–3,5 мм. Станок ставит одно число: большее."]);
  });

  describe("rows of one article for different sections", () => {
    const at = (awgFrom: string, awgTo: string, terStrip: string, terLPlus: string) => ({ terArticle: "X", awgFrom, awgTo, terStrip, terLPlus, terStep: "2,5", terApplicator: "S19" });
    const X = { art: "X", rows: [at("30", "26", "2,0-2,5", "2"), at("24", "22", "3,0-3,5", "5")] };

    it("the field shows the length of the wire's own row; the other norms stay those of the first one, and a typed length is not offered for the base", async () => {
      const { sent, end, field } = await open("", wire("w", "UL1007 22 AWG"), X);
      preStripped();
      expect([field().getAttribute("placeholder"), end.getByText("из БД 3,0–3,5").textContent, (end.getByLabelText("L+ А1") as HTMLInputElement).value]).toEqual(["3,5", "из БД 3,0–3,5", "2"]);
      fireEvent.change(field(), { target: { value: "4" } });
      expect(end.queryByRole("button", { name: "Записать в БД" })).not.toBeInTheDocument();
      // Другие нормы пишутся, как раньше, — в первую строку, и длина с ними не уходит.
      fireEvent.change(end.getByLabelText("L− А1"), { target: { value: "3" } });
      fireEvent.click(end.getByRole("button", { name: "Записать в БД" }));
      await waitFor(() => expect(sent).toEqual([`PATCH t1 ${JSON.stringify({ edits: [{ field: "terLMinus", old: "", value: "3" }] })}`]));
      expect(field()).toHaveValue("4");
    });

    it("wires of both sections at one connector: the field names both lengths, and there is nothing to correct", async () => {
      const { field, end } = await two("", wire("w", "UL1007 22 AWG"), wire("w2", "UL1007 28 AWG"), X);
      preStripped();
      expect([field().getAttribute("placeholder"), field().getAttribute("aria-invalid"), end.getByText("по сечению").closest("label")!.title])
        .toEqual(["3,5 / 2,5", null, "В БД.ТЕР несколько строк этого терминала: у провода каждого сечения — длина своей строки."]);
      toCheck();
      expect(checkList()).not.toHaveTextContent("Зачистка А1");
    });

    it("where the section does not decide: the field says why, «Проверить» stops at it, a number typed there lets the card go", async () => {
      const { field } = await open("", wire("w", "UL1007 20 AWG"), X), why = "в БД.ТЕР несколько строк «X» (30–26 AWG — 2,0–2,5 мм; 24–22 AWG — 3,0–3,5 мм), и какая из них для провода «UL1007 20 AWG», по сечению не определить";
      fireEvent.click(screen.getByRole("tab", { name: "Межплатная" })); // провод и его длина — из состава и названия
      const end = within(await screen.findByLabelText("Нормы терминала А1"));
      preStripped();
      const hint = end.getByText("не взята");
      expect([hint.className, hint.closest("label")!.title, field().getAttribute("placeholder"), field().getAttribute("aria-invalid")]).toEqual(["tone-danger", `Длина зачистки не взята: ${why}.`, "—", "true"]);
      toCheck();
      expect(checkList()).toHaveTextContent(`Поле «Зачистка А1»: ${why}. Введите длину в это поле — или поправьте сечения строк в базе, лишнюю уберите в архив и обновите страницу.`);
      fireEvent.click(within(checkList()).getAllByRole("button", { name: "Исправить…" })[0]);
      await waitFor(() => expect(field()).toHaveFocus());
      fireEvent.change(field(), { target: { value: "3" } });
      toCheck();
      expect(checkList()).not.toHaveTextContent("Введите длину в это поле");
    });
  });

  it("words instead of a length stop «Проверить ЭТК» at the field; a number typed there lets it go", async () => {
    const { field } = await open("по месту");
    preStripped();
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 250)); });
    toCheck();
    expect(checkList()).toHaveTextContent("Поле «Зачистка А1»: «по месту» — не число: введите число, например 150,5.");
    fireEvent.click(within(checkList()).getByRole("button", { name: "Исправить…" }));
    await waitFor(() => expect(field()).toHaveFocus());
    fireEvent.change(field(), { target: { value: "4" } });
    toCheck();
    expect(checkList()).not.toHaveTextContent("не число");
  });

  describe("a wrong number left from before still has its field to be corrected in", () => {
    const fix = async (text: string, get: () => HTMLElement) => {
      toCheck();
      expect(checkList()).toHaveTextContent(text);
      fireEvent.click(within(checkList()).getAllByRole("button", { name: /^(К полю|Исправить…)$/ })[0]);
      await waitFor(() => expect(get()).toHaveFocus());
      fireEvent.change(get(), { target: { value: "" } });
      expect(get()).toBeInTheDocument(); // пока поле пустое, оно не пропадает из-под рук
      fireEvent.change(get(), { target: { value: "15" } });
    };
    const cable = async () => {
      const { field } = await open("2,0 - 2,5", CABLE);
      await act(async () => { await new Promise((resolve) => setTimeout(resolve, 250)); });
      fireEvent.change(screen.getByLabelText("Кабель 1"), { target: { value: "cab" } });
      return field;
    };

    it("the jacket, from soldering", async () => {
      await cable();
      const jacket = () => screen.getByLabelText("Разделка оболочки А1"), method = within(screen.getByRole("radiogroup", { name: "Монтаж А1" }));
      // Своей разделки оболочки у обжимного конца нет — поля тоже.
      expect(screen.queryByLabelText("Разделка оболочки А1")).not.toBeInTheDocument();
      fireEvent.click(method.getByRole("radio", { name: "Пайка" }));
      fireEvent.change(jacket(), { target: { value: "15,," } });
      fireEvent.click(method.getByRole("radio", { name: "Обжим" }));
      await fix("Поле «Разделка оболочки А1»: «15,,» — не число", jacket);
    });

    it("the strip, from before the terminal was taken off", async () => {
      const field = await cable();
      // Без роторного станка длину берёт «Разделка кабеля» — и у конца, с которого сняли терминал: поле остаётся.
      fireEvent.click(screen.getByLabelText(/^Роторный станок/));
      fireEvent.change(field(), { target: { value: "3,5," } });
      fireEvent.change(screen.getByLabelText("Терминал А1"), { target: { value: "" } });
      await fix("Поле «Зачистка А1»: «3,5,» — не число", field);
      toCheck();
      expect(checkList()).not.toHaveTextContent("не число");
      // Верное число видно так же, а не взял его никто — нет и поля.
      expect(field()).toHaveValue("15");
      fireEvent.click(screen.getByLabelText(/^Роторный станок/));
      expect(screen.queryByLabelText("Зачистка А1")).not.toBeInTheDocument();
    });
  });
});
