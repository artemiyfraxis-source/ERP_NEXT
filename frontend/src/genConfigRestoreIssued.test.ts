// @vitest-environment node
import { describe, expect, it, vi } from "vitest";
import { restoreCoaxFromConfig } from "./genBuildState";
import { comparableConfig, formConfig, restoreCheck, restoreDistance, restoreLosses, restoreNote, stateFromConfig } from "./genConfigRestore";
import { pinoutRecord } from "./pinoutCheck";
import { autoConfig } from "./tcGenBatch";
import {
  addEndpoint, coaxSerialPatch, complexByHand, CRIMP_BOTH_, initState, makeGen, REF_TUBE_, switchGenTab, updateEndpoint, withCoaxVswrFromConfig,
  type Comp, type Endpoint, type GenData, type GenState, type Side, type WireEntry,
} from "./tcGenLogic";
import { MARK_KIND_TP80E, newMarkRow, type MarkRow } from "./tcGenMarks";

// Работа этих проверок задана числом форм и построений, а не временем: на занятой машине они дольше, но не краснеют.
vi.setConfig({ testTimeout: 300_000 });

/*
 * Выданная ЭТК без снимка формы открывается той же картой — или называет, чего не прочла (22.12). Сборка для каждого случая строится нынешним
 * генератором и приводится к виду, какой хранят старые карты: без ключей операций, вкладки, распиновки, с прежними записями. Данные выдуманы.
 */
type Row = Record<string, unknown>;
const CARDS: Array<[string, string]> = [
  ["CUT_WIRE_auto", "Резка"], ["CUT_WIRE+1strip", "Резка с разделкой"], ["CUT_WIRE+2strip", "Резка с разделкой"], ["CUT_WIRE+1crimp", "Автомат резка + опрессовка"],
  ["CUT_WIRE+2crimp", "Автомат резка + опрессовка"], ["CUT_COAX+1strip", "Резка с разделкой"], ["CUT_COAX+2strip", "Резка с разделкой"], ["STRIP_WIRE", "Разделка"],
  ["STRIP_CABLE", "Разделка"], ["STRIP_CABLE_usb_2.0", "Разделка"], ["TWST_SHILED", "Разделка"], ["INS_END_CAP", "Подготовка"], ["PRS_TERMINAL_auto", "Опрессовка терминалов"],
  ["INS_terminal_2,54-6,3", "Монтаж терминалов"], ["PRS_НКИ/НВИ/РПИ", "Опрессовка наконечников"], ["PRS_НШВИ", "Опрессовка наконечников"], ["SDR_USB_A_2.0", "Пайка"], ["SDR_XT60", "Пайка"], ["SDR_XT90", "Пайка"], ["SDR_DB", "Пайка"],
  ["SDR_BANANA", "Пайка"], ["SDR_W_W", "Пайка"], ["SDR_tin", "Лужение"], ["TWIST", "Свивка"], ["CUT_TUT_short", "Резка"], ["INS_TUT", "Монтаж"], ["HEAT_TYT_short", "Усадка"],
  ["HEAT_TTK_short", "Усадка"], ["CUT_NEYLON", "Резка линейных материалов"], ["INS_BRAID", "Монтаж оплётки"], ["PRINT_MARK", "Маркировка"], ["PRINT_MARK_TUBE", "Маркировка"], ["INS_MARK", "Монтаж маркировки"], ["SEAL", "Герметизация"], ["INS_housing_DB", "Монтаж корпуса"],
];
const TEMPLATES = CARDS.map(([code, category]) => ({ id: `t-${code}`, title: `${code} | ${category}`, category }));
const part = (id: string, type: string, art: string, qty = 1): Comp => ({ id, type, name: art, art, qty });
const RED = part("red", "Провод", "МГТФ 0,2 красный"), BLACK = part("black", "Провод", "МГТФ 0,2 черный"), CABLE = part("cab", "Кабель", "LiYY 4x0,25");
const HUB = part("hub", "Соед", "Колодка К-2", 2), PLUG = part("plug", "Соед", "Вилка В-4"), PIN = part("pin", "Терминал", "КТ-01", 8), SOCKET = part("sock", "Терминал", "КТ-02", 8);
const XT = part("xt", "Соед", "XT60"), XT9 = part("xt9", "Соед", "XT90"), LUG = part("lug", "Терминал", "НКИ 1,5-4", 2);
const TUBE = part("tube", "ТУТ", "ТУТ 3/1,5мм"), WIDE = part("wide", "ТУТ", "ТУТ 6/3мм"), GLUE = part("glue", "ТТК", "ТТК 12/4мм");
const data = (components: Comp[], extra: Partial<GenData> = {}): GenData => ({
  components, assemblyInfo: { "Индекс": "КБ1", "Наименование": "Сборка опытная 150мм", "Кол-во": "100" }, templates: TEMPLATES, calcOps: [], coaxRecords: [], wireDia: null, coaxCableDia: null,
  ops: CARDS.map(([code]) => ({ opNumber: code, opName: code, tOp: "10", tPrep: "60", tMachine: "3" })),
  terRecords: ["КТ-01", "КТ-02"].map((article) => ({ article, step: "2,54", strip: "3.2", lPlus: "5", lMinus: "3", applicator: "A1", awgFrom: "", awgTo: "", mm2From: "", mm2To: "" })), ...extra,
});
type End = Partial<Endpoint> & { side: Side };
/** Форма: кабели и концы, остальное — выключено. */
function form(D: GenData, tab: "inter" | "complex", wires: Array<Partial<WireEntry> & { compId: string; length: number }>, ends: End[], patch: Partial<GenState> = {}): GenState {
  let S: GenState = { ...complexByHand(switchGenTab(initState(D), tab)), endpoints: [], nextEndpointId: 1, advancedLength: true, mark: false, markRows: [], spl: { ...initState(D).spl, enabled: false } };
  ends.forEach(({ side }) => { S = addEndpoint(S, side); });
  S = { ...S, wires: wires.map((w, idx) => ({ qty: 1, ...w, idx })), nextWireIdx: wires.length, hs: { ...S.hs, enabled: false }, cap: { ...S.cap, enabled: false }, wrap: { ...S.wrap, enabled: false } };
  ends.forEach(({ side: _side, ...own }, i) => { S = updateEndpoint(D, S, S.endpoints[i].id, { termAuto: false, ...own }); });
  return { ...S, ...patch };
}
const ops = (config: unknown) => (config as { ops: Row[] }).ops;
/** Что уходит в ЭТК: операции без карты остаются в форме. */
const sent = (config: Row): Row => ({ ...config, ops: ops(config).filter((item) => item.templateId) });
/** Сборка, какой её хранит выданная карта: конфигурация генератора и распиновка, без снимка формы. */
function issued(D: GenData, S: GenState): Row {
  const stuck = makeGen(D, S).stickTemplates(), formed = stuck ? { ...S, selectedTemplates: stuck } : S, gen = makeGen(D, formed), pinout = pinoutRecord(gen, formed);
  return JSON.parse(JSON.stringify({ ...sent(gen.buildConfig()), ...(pinout ? { pinout } : {}) })) as Row;
}
const op = (config: unknown, key: string) => ops(config).find((item) => item.opKey === key) as Row;
const wires = (config: unknown) => (config as { wires: Row[] }).wires;
const without = (row: Row, ...keys: string[]) => Object.fromEntries(Object.entries(row).filter(([key]) => !keys.includes(key)));
/** Без часов: подгонка ограничена числом построений, а не скоростью машины. */
const open = (D: GenData, config: unknown) => { const back = stateFromConfig(D, config, { ms: Infinity })!; return { ...back, again: sent(makeGen(D, back.S).buildConfig()) }; };
/** Чем карта ведёт цех: операции по порядку, их карты и разделка, что и куда ставится. */
const work = (config: unknown) => ops(config).map((item) => [item.type, item.side || "", item.opNum, item.strip || null, (item.ep as Row)?.connArt || "", (item.ep as Row)?.termArt || "",
  ((item.wires as Row[]) || []).map((w) => [w.art, w.length, w.qty, w.cores || 1]), item.tutCount || 0]);
/** Та же карта: ничего не потеряно, операции, разделка и рез те же. */
function sameCard(D: GenData, config: Row) {
  const back = open(D, config);
  expect(back.lost).toEqual([]);
  expect(work(back.again)).toEqual(work(config));
  expect(wires(back.again)).toEqual(wires(config));
  return back;
}

/** Поля сборки — путями, и сборка, где одно из них изменено. */
type Path = Array<string | number>;
const isObject = (value: unknown): value is Row => !!value && typeof value === "object";
const leaves = (value: unknown, path: Path = []): Path[] => (isObject(value) ? Object.entries(value).flatMap(([key, x]) => leaves(x, [...path, Array.isArray(value) ? Number(key) : key])) : [path]);
const inPlace = (value: unknown, [key, ...rest]: Path, next: (was: unknown) => unknown): unknown => (key === undefined ? next(value)
  : Array.isArray(value) ? value.map((x, i) => (i === key ? inPlace(x, rest, next) : x)) : { ...(value as Row), [key]: inPlace((value as Row)[key], rest, next) });
const other = (was: unknown) => (typeof was === "boolean" ? !was : typeof was === "number" ? was + 1 : was !== "" && Number.isFinite(Number(was)) ? String(Number(was) + 1) : `${was}Ы`);

const TWO = data([RED, BLACK, HUB, PLUG, PIN, SOCKET]);
const twoWires = (patch: Partial<GenState> = {}) => form(TWO, "inter", [{ compId: "red", length: 200 }, { compId: "black", length: 200 }],
  [{ side: "A", connId: "hub", termId: "pin" }, { side: "B", connId: "plug", termId: "sock" }], patch);

describe("operations saved without keys (issued before 13.10)", () => {
  /** Как их писал генератор до ключей: ни ключа, ни вкладки, ни распиновки. */
  const keyless = (config: Row): Row => ({ ...without(config, "tab", "pinout", "connections"), ops: ops(config).map((item) => without(item, "opKey", "epKey")) });

  it("crimping and mounting on both sides come back, each on its own end", () => {
    const config = keyless(issued(TWO, twoWires()));
    expect(ops(config).map((item) => item.type)).toEqual(["cutWire", "prsTerm", "insTerm", "prsTerm", "insTerm"]);
    const { S } = sameCard(TWO, config);
    expect(S.endpoints.map((ep) => [ep.side, ep.connId, ep.termId])).toEqual([["A", "hub", "pin"], ["B", "plug", "sock"]]);
  });

  it("two connectors of one side stay two; both ends crimped by the cutter; own order of operations", () => {
    const S = form(TWO, "inter", [{ compId: "red", length: 200 }, { compId: "black", length: 200 }],
      [{ side: "A", connId: "hub", termId: "pin" }, { side: "A", connId: "plug", termId: "sock" }, { side: "B", connId: "plug", termId: "sock" }]);
    expect(sameCard(TWO, keyless(issued(TWO, S))).S.endpoints.map((ep) => [ep.side, ep.connId])).toEqual([["A", "hub"], ["A", "plug"], ["B", "plug"]]);
    const both = keyless(issued(TWO, twoWires({ crimpCut: true, crimpCutManual: true, crimpCutSide: CRIMP_BOTH_, opOrder: ["cutWire", "insTermB1", "insTermA1"] })));
    expect(ops(both).map((item) => [item.type, item.side])).toEqual([["cutWireCrimp", "A"], ["insTerm", "B"], ["insTerm", "A"]]);
    sameCard(TWO, both);
  });

  it("two operations under one key are two: the second one is named, not swallowed", () => {
    const config = issued(TWO, twoWires());
    const back = open(TWO, { ...config, ops: [...ops(config), { ...op(config, "insTermB1"), label: "Монтаж второго разъёма" }] });
    expect(back.lost).toEqual(["операция «Монтаж второго разъёма» не повторяется"]);
  });
});

describe("strips", () => {
  const usb = data([{ ...part("usb", "Кабель", "Кабель USB 4x0,1"), qty: 0.2 }, part("am", "Соед", "USB-AM"), part("af", "Соед", "USB-AF")]);

  it("a USB cable: the jacket from the cut, the cores from their own operation — never one for the other", () => {
    const S = initState(usb), config = issued(usb, { ...S, wires: S.wires.map((w) => ({ ...w, length: 180 })), advancedLength: true });
    expect(op(config, "cutWire").strip).toEqual({ a: true, lenA: "15", b: true, lenB: "10" });
    const { S: back } = sameCard(usb, config);
    expect(back.endpoints.map((ep) => [ep.jacket, ep.solderStrip])).toEqual([["15", "3–4"], ["10", "3–4"]]);
  });

  it("the core length only in the operation's name (cards before `strip` was written) is read from the name", () => {
    const D = data([CABLE, XT, XT9]);
    const config = issued(D, form(D, "complex", [{ compId: "cab", length: 300 }], [{ side: "A", connId: "xt", solderStrip: "4" }, { side: "B", connId: "xt9", solderStrip: "6" }]));
    expect(op(config, "stripCoresA1").label).toContain("(4 мм)");
    const old = { ...config, ops: ops(config).map((item) => (/^stripCores/.test(String(item.opKey)) ? without(item, "strip") : item)) };
    const back = open(D, old);
    expect(back.S.endpoints.map((ep) => ep.solderStrip)).toEqual(["4", "6"]);
    expect(op(back.again, "cutWire").strip).toEqual(op(config, "cutWire").strip);
  });

  it("a cable stripped at the connector, not by the rotor: jacket and cores of each end; without sizes the «OTP» mark of the card stays", () => {
    const D = data([CABLE, HUB, PLUG, PIN, SOCKET]);
    const S = (tab: "inter" | "complex") => form(D, tab, [{ compId: "cab", length: 300 }], [{ side: "A", connId: "hub", termId: "pin", jacket: "25" }, { side: "B", connId: "plug", termId: "sock", otp: true }], { rotor: false });
    const named = sameCard(D, issued(D, S("complex"))).S; // «Сложная сборка»: размеры — в названии операции
    expect([named.rotor, ...named.endpoints.map((ep) => [ep.jacket || "", ep.otp])]).toEqual([false, ["25", false], ["", true]]);
    const bare = sameCard(D, issued(D, S("inter"))).S;
    expect([bare.rotor, ...bare.endpoints.map((ep) => ep.otp)]).toEqual([false, false, true]);
  });

  it("two cables of one connector stripped to different lengths: each keeps its own", () => {
    const D = data([CABLE, part("cab2", "Кабель", "LiYCY 3x0,5"), XT, XT9]);
    const S = form(D, "inter", [{ compId: "cab", length: 300, jacket: "25" }, { compId: "cab2", length: 300 }], [{ side: "A", connId: "xt" }, { side: "B", connId: "xt9", jacket: "12" }]);
    const config = issued(D, S);
    expect(ops(config).filter((item) => item.type === "cutWireStrip").map((item) => item.strip)).toEqual([{ a: true, lenA: "25", b: true, lenB: "12" }, { a: true, lenA: "20", b: true, lenB: "12" }]);
    const { S: back } = sameCard(D, config);
    expect([back.wires.map((w) => w.jacket || ""), back.endpoints.map((ep) => ep.jacket || "")]).toEqual([["25", ""], ["", "12"]]);
  });

  it("a folded core: stripped by the cut to its own length, or to the terminal's when it came stripped (OTP)", () => {
    const two = [{ compId: "red", length: 200 }, { compId: "black", length: 200 }];
    const S = (otp: boolean) => form(TWO, "complex", two, [{ side: "A", connId: "hub", termId: "pin" }, { side: "B", connId: "plug", termId: "sock", wireIdxs: [0] }, { side: "B", connId: "plug", termId: "sock", wireIdxs: [1], fold: true, otp }]);
    for (const otp of [false, true]) {
      const { S: back } = sameCard(TWO, issued(TWO, S(otp)));
      expect(back.endpoints.map((ep) => [!!ep.fold, ep.otp])).toEqual([[false, false], [false, false], [true, otp]]);
    }
  });

  it("a cable the card ran as one wire: the cores come from the reference, and what follows is named", () => {
    const wire = part("c4", "Провод", "CU-4G"), D = data([wire, XT, XT9]);
    const config = issued(D, form(D, "inter", [{ compId: "c4", length: 180 }], [{ side: "A", connId: "xt" }, { side: "B", connId: "xt9" }]));
    expect(op(config, "cutWire").strip).toEqual({ a: true, lenA: "5", b: true, lenB: "5" });
    const now = { ...D, cableRecords: [{ mark: "CU-4G", cores: 4, colors: [], screen: "", kind: "multi" as const }] };
    const back = open(now, config);
    expect(back.lost).toEqual([
      "кабель 1 «CU-4G» по карте — один провод, по справочнику в нём 4 жилы; проверьте разделку оболочки и жил",
      "операция «CUT_WIRE+2strip»: карта операции «CUT_WIRE+2strip» → «CUT_COAX+2strip», зачистка А 5 → 20 мм, зачистка В 5 → 20 мм",
      "лишняя операция «STRIP_WIRE» (А1)", "лишняя операция «STRIP_WIRE» (В1)",
    ]);
    expect(back.S.endpoints.map((ep) => [ep.jacket || "", ep.solderStrip])).toEqual([["", ""], ["", ""]]);
  });

  it("a crimp strip that is not the one of БД.ТЕР stays as in the card and is named; the same number written with a comma is not", () => {
    const config = issued(TWO, twoWires({ crimpCut: true, crimpCutManual: true, crimpCutSide: "A" }));
    expect(op(config, "cutWire").strip).toMatchObject({ a: true, lenA: "3.2" });
    const strip = (lenA: string) => ({ ...config, ops: ops(config).map((item) => (item.opKey === "cutWire" ? { ...item, strip: { ...(item.strip as Row), lenA } } : item)) });
    const back = open(TWO, strip("3,5"));
    expect(back.lost).toEqual(["зачистка у конца А1 — 3,5 мм по карте, в БД.ТЕР у «КТ-01» — 3,2 мм; в форме оставлено по карте"]);
    expect(op(back.again, "cutWire").strip).toMatchObject({ lenA: "3,5" });
    const same = open(TWO, strip("3,2"));
    expect([same.lost, same.S.endpoints[0].stripLen]).toEqual([[], undefined]);
  });

  it("«Без зачистки (OTP)» marked on an end the cut leaves alone (the mark's meaning before 14.10): the operations win, the mark is named", () => {
    const config = issued(TWO, twoWires());
    const old = { ...config, strip: { a: false, b: true, lenA: "", lenB: "3.2" } };
    const back = open(TWO, old);
    expect(back.lost).toEqual(["у конца В1 в карте отмечено «Без зачистки (OTP)», но резка его не зачищает; в форме отметки нет, операции те же"]);
    expect(work(back.again)).toEqual(work(config));
    // Резка такой конец зачищает — отметка на месте, даже если в сборке она не записана.
    const now = issued(TWO, form(TWO, "inter", [{ compId: "red", length: 200 }], [{ side: "A", connId: "hub", termId: "pin" }, { side: "B", connId: "plug", termId: "sock", otp: true }]));
    expect(sameCard(TWO, now).S.endpoints[1].otp).toBe(true);
    expect(open(TWO, without(now, "strip")).S.endpoints.map((ep) => ep.otp)).toEqual([false, true]);
  });

  it("free ends of side В stripped by the cut", () => {
    const config = issued(TWO, form(TWO, "inter", [{ compId: "red", length: 200 }], [{ side: "A", connId: "hub", termId: "pin" }], { freeStrip: { enabled: true, len: "7" } }));
    expect(sameCard(TWO, config).S.freeStrip).toEqual({ enabled: true, len: "7" });
  });

  it("one side crimped by the cutter", () => {
    const { S } = sameCard(TWO, issued(TWO, twoWires({ crimpCut: true, crimpCutManual: true, crimpCutSide: "B" })));
    expect(makeGen(TWO, S).crimpCutSideSelected_()).toBe("B");
  });
});

describe("cables and ends", () => {
  it("a lug written among the wires comes back as the lug of its end; the places of the other wires follow", () => {
    const D = data([LUG, RED, BLACK, HUB, PIN]);
    const S = form(D, "inter", [{ compId: "red", length: 300 }, { compId: "black", length: 300 }], [{ side: "A", connId: "hub", termId: "pin" }, { side: "B", termId: "lug" }],
      { twist: { ...initState(D).twist, enabled: true, mode: "pairs", pairs: [{ a: "0", b: "1" }], pitch: "20", dia: "1", diaManual: true } });
    const right = issued(D, S), lugRow = { name: LUG.name, art: LUG.art, qty: 1, length: 300 }, twist = right.twist as Row;
    // Наконечник первой строкой «Кабелей»: места проводов в свивке сдвинуты на один.
    const wrong = { ...without(right, "pinout", "connections"), wires: [lugRow, ...wires(right)], twist: { ...twist, pairs: [[1, 2]], wireIndices: [0, 1, 2] },
      ops: ops(right).map((item) => (Array.isArray(item.wires) ? { ...item, wires: [lugRow, ...(item.wires as Row[])], ...(item.wireSources ? { wireSources: ["", ...(item.wireSources as string[])] } : {}),
        ...(item.pins ? { pins: ["", ...(item.pins as string[])] } : {}) } : item)) };
    const back = open(D, wrong);
    expect(back.lost).toEqual(["кабель 1 «НКИ 1,5-4» по карте — наконечник конца В1; в «Кабелях» формы его нет"]);
    expect(back.S.wires.map((w) => w.compId)).toEqual(["red", "black"]);
    expect(back.S.endpoints[1]).toMatchObject({ side: "B", termId: "lug" });
    expect(work(back.again)).toEqual(work(right));
    expect((back.again.twist as Row).pairs).toEqual(twist.pairs);
  });

  it("identical wires of two connectors: each end gets its own wires, by the connector they start from", () => {
    const D = data([RED, HUB, PLUG, XT, XT9, PIN, SOCKET]), four = [0, 1, 2, 3].map(() => ({ compId: "red", length: 100 }));
    const ends = (a2: Partial<Endpoint>): End[] => [{ side: "A", connId: "hub", termId: "pin", wireIdxs: [0, 1] }, { side: "A", ...a2, wireIdxs: [2, 3] },
      { side: "B", connId: "xt", wireIdxs: [0, 2] }, { side: "B", connId: "xt9", wireIdxs: [1, 3] }];
    const { S } = sameCard(D, without(issued(D, form(D, "complex", four, ends({ connId: "plug", termId: "sock" }))), "pinout", "connections"));
    expect(S.endpoints.map((ep) => ep.wireIdxs)).toEqual([[0, 1], [2, 3], [0, 2], [1, 3]]);
    // Два одинаковых разъёма на стороне А: откуда провод, сборка не различает — это названо.
    const back = open(D, without(issued(D, form(D, "complex", four, ends({ connId: "hub", termId: "pin" }))), "pinout", "connections"));
    expect(back.lost).toEqual(["провода «МГТФ 0,2 красный» 105 мм, 4 шт: какой между какими концами, в карте не записано; в форме — по порядку"]);
  });

  it("contacts of the operations, when the pinout itself was not saved yet: «1-4» and lists; names of contacts are not numbers", () => {
    const D = data([CABLE, HUB, PLUG, PIN, SOCKET]);
    const S = form(D, "complex", [{ compId: "cab", length: 300 }], [{ side: "A", connId: "hub", termId: "pin", pins: { 0: "1, 2, 3, 4" } }, { side: "B", connId: "plug", termId: "sock", pins: { 0: "4, 3, 2, 1" } }]);
    const config = without(issued(D, S), "pinout", "connections");
    expect(op(config, "insTermA1").pins).toEqual(["1, 2, 3, 4"]);
    const pinned = (a: string) => ({ ...config, ops: ops(config).map((item) => (item.side === "A" && item.pins ? { ...item, pins: [a] } : without(item, ...(item.type === "prsTerm" ? ["pins"] : [])))) });
    const back = open(D, pinned("1-4"));
    expect(back.lost).toEqual([]);
    expect(back.S.endpoints.map((ep) => ep.pins)).toEqual([{ 0: "1, 2, 3, 4" }, { 0: "4, 3, 2, 1" }]);
    expect(open(D, pinned("V, GND")).lost[0]).toBe("контакты «V, GND» конца А1 — не номера, в распиновке формы их нет");
  });

  it("the technologist's «распиновка проверена» stays with the same pinout", () => {
    const S0 = form(TWO, "inter", [{ compId: "red", length: 200 }], [{ side: "A", connId: "hub", termId: "pin", pins: { 0: "2" } }, { side: "B", connId: "plug", termId: "sock", pins: { 0: "3" } }]);
    const ends = pinoutRecord(makeGen(TWO, S0), S0)!.ends;
    const S = { ...S0, endpoints: S0.endpoints.map((ep, i) => ({ ...ep, pinChecked: ends[i].sig })) }, config = issued(TWO, S);
    expect((config.pinout as { ends: Row[] }).ends.map((end) => end.checked)).toEqual([true, true]);
    const { S: back } = sameCard(TWO, config);
    expect(pinoutRecord(makeGen(TWO, back), back)!.ends.map((end) => end.checked)).toEqual([true, true]);
  });

  it("a length no card is built with is named, not cut down", () => {
    const config = issued(TWO, form(TWO, "inter", [{ compId: "red", length: 200000 }], [{ side: "A", connId: "hub", termId: "pin" }]));
    const back = open(TWO, config);
    expect(back.lost).toEqual(["кабель 1 «МГТФ 0,2 красный» — 200005 мм по карте, а больше 50000 мм генератор не принимает"]);
    expect(wires(back.again)[0].length).toBe(200005);
  });
});

describe("tubes, sleeves, splices, marks", () => {
  it("a tube on the jacket cut and a sleeve over the connector: each its own tube and length, one cut for both", () => {
    const D = data([CABLE, XT, XT9, TUBE, WIDE, GLUE]);
    for (const tab of ["inter", "complex"] as const) {
      const S = form(D, tab, [{ compId: "cab", length: 300, jacketShrink: { A: true, B: false, mat: "wide", len: "30" } }],
        [{ side: "A", connId: "xt", tutOff: true }, { side: "B", connId: "xt9", tutOff: true, shrinkOn: true, shrinkMat: "glue", shrinkLen: "40" }]);
      const config = issued(D, S);
      // Усадка до 11.12 своей трубки не называла: чья она — в названии «Надеть трубки» и в резке.
      const old = { ...config, ops: ops(config).map((item) => without(item, "shrinkMaterials")) };
      for (const saved of [config, old]) {
        const { S: back } = sameCard(D, saved);
        expect(back.wires[0].jacketShrink).toEqual({ A: true, B: false, mat: "wide", len: "30" });
        expect(back.endpoints[1]).toMatchObject({ shrinkOn: true, shrinkMat: "glue", shrinkLen: "40" });
      }
    }
  });

  it("jacket tubes on some of the cables: the only set that makes up their number is no question, several are", () => {
    const D = data([CABLE, HUB, PLUG, PIN, SOCKET, TUBE]);
    const S = (qty: number) => form(D, "complex", [{ compId: "cab", length: 300 }, { compId: "cab", length: 200, qty, jacketShrink: { A: true, B: false, mat: "", len: "" } }], [{ side: "A", connId: "hub", termId: "pin" }, { side: "B", connId: "plug", termId: "sock" }]);
    expect(sameCard(D, issued(D, S(2))).S.wires.map((w) => !!w.jacketShrink?.A)).toEqual([false, true]);
    expect(open(D, issued(D, S(1))).lost).toEqual(["трубка на срезе оболочки А — на 1 из 2 кабелей; на каких, в карте не записано"]);
  });

  it("pieces of one tube for the jackets and for the cups: a connector's cups are one length, so there is only one way", () => {
    const D = data([CABLE, HUB, PIN, XT, TUBE]);
    const S = form(D, "complex", [{ compId: "cab", length: 300, jacketShrink: { A: true, B: true, mat: "", len: "" } }], [{ side: "A", connId: "hub", termId: "pin" }, { side: "B", connId: "xt", tutLen: "8" }]);
    const config = issued(D, S);
    expect((op(config, "cutTubes").tutParts as Row[]).map((x) => [x.art, x.count, x.len])).toEqual([["ТУТ 3/1,5мм", 2, "25"], ["ТУТ 3/1,5мм", 4, "8"]]);
    expect(sameCard(D, config).S.endpoints[1].tutLen).toBe("8");
  });

  it("cup tubes: a length that fits only one connector goes to it; equal counts of different lengths are named", () => {
    const D = data([RED, BLACK, XT, XT9, TUBE]);
    const S = (count: number, a: string, b: string) => form(D, "complex", [{ compId: "red", length: 100 }, { compId: "black", length: 100 }, { compId: "red", length: 150 }].slice(0, count),
      [{ side: "A", connId: "xt", wireIdxs: [0, 1], tutLen: a }, { side: "B", connId: "xt9", wireIdxs: count === 3 ? [0, 1, 2] : [0, 1], tutLen: b }]);
    const { S: known } = sameCard(D, issued(D, S(3, "8", "10")));
    expect(known.endpoints.map((ep) => ep.tutLen)).toEqual(["8", "10"]);
    const back = open(D, issued(D, S(2, "8", "10")));
    expect(back.lost).toEqual(["ТУТ на чашки концов А1, В1 — 2×8 мм, 2×10 мм; у какого конца какая, в карте не записано"]);
    // Без трубок у одного разъёма — тоже известно по числу.
    const one = issued(D, { ...S(3, "8", ""), endpoints: S(3, "8", "").endpoints.map((ep, i) => (i ? { ...ep, tutOff: true } : ep)) });
    expect(sameCard(D, one).S.endpoints.map((ep) => !!ep.tutOff)).toEqual([false, true]);
  });

  it("two tubes on the trunk, one of them not in the kit but in БД.МАТ", () => {
    const D = data([RED, XT, XT9, TUBE, WIDE], { markMats: [{ name: "ТУТ 20/10 черная", group: "ТУТ", unit: "м" }] });
    const rows = [{ compId: "wide", len: "50", cnt: "2", auto: false }, { compId: `${REF_TUBE_}ТУТ 20/10 черная`, len: "80", cnt: "1", auto: false }];
    const config = issued(D, form(D, "complex", [{ compId: "red", length: 300 }], [{ side: "A", connId: "xt", tutLen: "8" }, { side: "B", connId: "xt9", tutLen: "8" }], { hs: { enabled: true, manual: true, rows } }));
    expect(sameCard(D, config).S.hs.rows).toEqual(rows);
  });

  it("a sleeve on one branch only: the other branch stays without it", () => {
    const D = data([RED, BLACK, HUB, PLUG, PIN, SOCKET, part("net", "Др", "Оплётка ОП-3")]);
    const S = form(D, "complex", [{ compId: "red", length: 300 }, { compId: "black", length: 300 }], [{ side: "A", connId: "hub", termId: "pin", wireIdxs: [0], braidLen: "120" },
      { side: "A", connId: "hub", termId: "pin", wireIdxs: [1], braidLen: "0" }, { side: "B", connId: "plug", termId: "sock" }], { wrap: { enabled: true, slots: initState(D).wrap.slots.map((slot, i) => (i ? { ...slot, mat: "" } : { mat: "net", kind: "braid", len: "120" })) } });
    const config = issued(D, S);
    expect(ops(config).filter((item) => item.type === "insWrap").map((item) => [item.opKey, item.wrapLen])).toEqual([["braidA1", "120"]]);
    expect(sameCard(D, config).S.endpoints.map((ep) => ep.braidLen || "")).toEqual(["", "0", ""]);
  });

  it("splices: the only one, of all free ends, has its scheme; of several only number and sizes are known — one line, not one per operation", () => {
    const D = data([RED, BLACK, HUB, PIN, XT, TUBE]);
    // Провод 0 идёт с А1 на В1, остальные сходятся на стороне В в сростки; метка изделия — чтобы у сборки была своя схема, а с ней и названия операций.
    const S = (n: number, splices: GenState["splices"], tag = true) => form(D, "complex", Array.from({ length: n }, (_, i) => ({ compId: i % 2 ? "black" : "red", length: 100 + i })),
      [{ side: "A", connId: "hub", termId: "pin" }, { side: "B", connId: "xt", wireIdxs: [0], tutLen: "8" }], { spl: { ...initState(D).spl, enabled: true, tut: "20", tutMat: "tube" }, splices,
        ...(tag ? { mark: true, markRows: [newMarkRow({ target: "", text: "М1", material: MARK_KIND_TP80E, place: "free", where: "на изделии", qty: "1" })] } : {}) });
    const at = (...idx: number[]) => idx.map((i) => ({ idx: i, unit: 0, side: "B" as const }));
    const single = sameCard(D, without(issued(D, S(4, [{ id: "s1", name: "Т1", ends: at(1, 2, 3) }])), "pinout"));
    expect(single.S.splices?.map((sp) => [sp.name, sp.ends])).toEqual([["Т1", at(1, 2, 3)]]);
    const pair = without(issued(D, S(6, [{ id: "s1", name: "Т1", ends: at(1, 2, 3) }, { id: "s2", name: "Т2", ends: at(4, 5) }])), "pinout");
    expect(op(pair, "splice").label).toContain("Сростки Т1, Т2");
    const two = open(D, pair);
    expect(two.lost).toEqual(["какие провода сходятся в сростках Т1, Т2, в карте не записано; число и размеры есть, схемы нет", "схема ПФ — не как в карте"]);
    expect(two.S.spl).toMatchObject({ enabled: true, count: "2", wires: "3, 2", tut: "20" });
    // Простая сборка названий операций не хранит — и размера сростка тоже.
    const plain = without(issued(D, S(4, [{ id: "s1", ends: at(1, 2, 3) }], false)), "pinout");
    expect(op(plain, "splice").label).toBeUndefined();
    const back = open(D, plain);
    expect(back.lost).toEqual(["сколько проводов в сростке, в карте не записано; в форме сведены все свободные концы — 3"]);
    expect(work(back.again)).toEqual(work(plain));
  });

  it("sealed places", () => {
    const D = data([RED, XT, XT9, TUBE, part("glue2", "Др", "Герметик Г-1")]);
    const config = issued(D, form(D, "complex", [{ compId: "red", length: 300 }], [{ side: "A", connId: "xt", tutLen: "8" }, { side: "B", connId: "xt9", tutLen: "8" }], { seal: { enabled: true, mat: "glue2", places: "2" } }));
    expect(sameCard(D, config).S.seal).toEqual({ enabled: true, mat: "glue2", places: "2" });
  });

  it("housing parts put on before soldering are kept even when the assembly after it has no card", () => {
    const D0 = data([RED, part("db", "Соед", "DB-9F"), XT, TUBE]), D = { ...D0, templates: TEMPLATES.filter((t) => t.id !== "t-INS_housing_DB") };
    const S = form(D, "complex", [{ compId: "red", length: 300 }], [{ side: "A", connId: "db", housingOn: true, tutLen: "8" }, { side: "B", connId: "xt", tutLen: "8" }]);
    const config = issued(D, S), worn = (saved: unknown) => ops(saved).filter((item) => /детали корпуса/.test(String(item.label))).length;
    expect(worn(config)).toBe(1);
    expect(worn(sameCard(D, { ...config, ops: ops(config).filter((item) => item.type !== "insHousing") }).again)).toBe(1);
  });

  it("a split hood and the side of the branches the technologist chose (rules 7)", () => {
    const D = data([RED, BLACK, part("db", "Соед", "DB-9F"), HUB, PLUG, PIN, SOCKET, TUBE, part("net", "Др", "Оплётка ОП-3")]);
    const wrap = { enabled: true, slots: initState(D).wrap.slots.map((slot, i) => (i ? { ...slot, mat: "" } : { mat: "net", kind: "braid" as const, len: "120" })) };
    const S = { ...form(D, "complex", [{ compId: "red", length: 300 }, { compId: "black", length: 300 }], [{ side: "A", connId: "db", tutLen: "8" }, { side: "B", connId: "plug", termId: "sock" }], { wrap }), genRules: 7, endLetters: "АБ" as const, branchSide: "B" as const };
    const config = issued(D, S);
    expect([op(config, "solderConnA1").hoodSplit, op(config, "braidB1")?.wrapLen]).toEqual([true, "120"]);
    expect(sameCard(D, config).S.branchSide).toBe("B");
  });

  const MARKED = data([RED, XT, XT9, TUBE]);
  const marked = (D: GenData, count = 10) => form(D, "complex", [{ compId: "red", length: 300 }], [{ side: "A", connId: "xt", tutLen: "8" }, { side: "B", connId: "xt9", tutLen: "8" }],
    { mark: true, markRows: Array.from({ length: count }, (_, i) => newMarkRow({ target: "", text: `М${i + 1}`, material: MARK_KIND_TP80E, place: "free", where: `место ${i + 1}`, qty: "1" })) });

  const RENAMED = { ...MARKED, markMats: [{ name: "ТТК 6/2 белая", group: "ТТК", unit: "м" }] };

  it("marks are never given up for a closer look: a tube the reference now calls otherwise is one line", () => {
    const config = issued(MARKED, marked(MARKED));
    const back = open(RENAMED, config);
    expect(back.S.markRows.map((row) => row.text)).toEqual(Array.from({ length: 10 }, (_, i) => `М${i + 1}`));
    expect(back.lost).toEqual(["материал «Трубка термоусаживаемая маркировочная Ø 6 мм» теперь — «ТТК 6/2 белая»"]);
    expect(work(back.again)).toEqual(work(config));
  });

  /** Карта до 10.12: метки надевала «Надеть трубки» — одна операция на трубки и метки, своей у меток не было. */
  const together = (config: Row): Row => {
    const on = op(config, "onMark"), worn = op(config, "insSleeves"), at = ops(config).indexOf(on) + 1, route = config.route as Row;
    const texts = (on.marks as Row[]).map((mark) => `маркировка «${mark.text}»`);
    return { ...config, route: { ...route, blocks: (route.blocks as Row[]).map((block) => ({ ...block, ops: (block.ops as number[]).filter((n) => n !== at).map((n) => (n > at ? n - 1 : n)) })) },
      ops: ops(config).filter((item) => item !== on).map((item) => (item === worn ? { ...item, label: String(item.label).replace("Надеть трубки: ", `Надеть трубки: ${texts.join("; ")}; `), tutCount: Number(item.tutCount) + texts.length,
        shrinkMaterials: [...(on.shrinkMaterials as Row[]), ...(item.shrinkMaterials as Row[])] } : item)) };
  };
  const TRUNK = { ...MARKED, components: [...MARKED.components, WIDE] };
  const trunk = (D: GenData, count = 10) => together(issued(D, { ...marked(D, count), hs: { enabled: true, manual: true, rows: [{ compId: "wide", len: "50", cnt: "1", auto: false }] } }));
  const sleeves = (config: Row, patch: (item: Row) => Row) => ({ ...config, ops: ops(config).map((item) => (item.opKey === "insSleeves" ? { ...item, ...patch(item) } : item)) });
  const MOVED = "метки теперь надевает своя операция «Надеть метки», а не «Надеть трубки»";
  const parted = (lost: string[]) => lost.find((line) => line.startsWith(MOVED));

  it("marks once put on together with the trunk tubes: the operation they became is named, nothing else", () => {
    const old = trunk(TRUNK), { lost, again } = open(TRUNK, old);
    expect(lost).toEqual([MOVED]);
    expect(op(again, "onMark").tutCount).toBe(10);
  });

  it("marks once put on together with the trunk tubes: whatever did not come into the two operations is named", () => {
    const old = trunk(TRUNK);
    // Трубки из состава ушли: «Надеть трубки» в форме нет — осталась одна «Надеть метки».
    const bare = open(MARKED, old).lost;
    expect(parted(bare)).toBe(`${MOVED}; трубки «ТУТ 6/3мм на жгут — 1 шт» не повторяются`);
    expect(bare[0]).toBe("материала «ТУТ 6/3мм» нет в составе");
    // Метка, которой в печати карты нет, и метка, о которой операция не говорила.
    expect(parted(open(TRUNK, sleeves(old, (item) => ({ label: String(item.label).replace("Надеть трубки: ", "Надеть трубки: маркировка «М11»; ") }))).lost)).toBe(`${MOVED}; меток «М11» в ней нет`);
    expect(parted(open(TRUNK, sleeves(old, (item) => ({ label: String(item.label).replace("маркировка «М3»; ", "") }))).lost)).toBe(`${MOVED}; метки «М3» в ней лишние`);
    // Число, время, карта, трубки прежней операции.
    expect(parted(open(TRUNK, sleeves(old, () => ({ tutCount: 14 }))).lost)).toBe(`${MOVED}; число меток 13 → 10`);
    expect(parted(open(TRUNK, sleeves(old, () => ({ tOp: "25" }))).lost)).toBe(`${MOVED}; у «Надеть метки» не как в карте — время операции`);
    expect(parted(open(TRUNK, sleeves(old, () => ({ templateId: "t-SEAL", opNum: "SEAL" }))).lost)).toContain("; у «Надеть метки» карта операции «SEAL» → «INS_TUT»");
    expect(parted(open(TRUNK, sleeves(old, () => ({ shrinkMaterials: [{ art: "ТУТ 8/4мм", name: "ТУТ 8/4мм" }] }))).lost)).toBe(`${MOVED}; другие трубки`);
  });

  // То, что сверка прощает (имя трубки, метки, ушедшие в свою операцию), не должно прятать соседнее поле: каждое меняется по очереди.
  it.each([["a tube called otherwise", RENAMED, issued(MARKED, marked(MARKED, 2))], ["marks put on together with the tubes", TRUNK, trunk(TRUNK, 2)]] as Array<[string, GenData, Row]>)(
    "%s: any field of the operations changed by hand is in the form or in the list", (_name, D, config) => {
      const known = JSON.stringify(open(D, config).lost);
      let told = 0;
      leaves(ops(config)).forEach((path) => {
        const changed = { ...config, ops: inPlace(ops(config), path, other) }, back = open(D, changed), [at, ...field] = path;
        if (JSON.stringify(back.lost) !== known) { told += 1; return; }
        const value = (list: Row[]) => field.reduce<unknown>((x, key) => (isObject(x) ? x[key] : undefined), list.find((item) => item.opKey === ops(changed)[Number(at)].opKey));
        expect({ path, value: value(ops(formConfig(D, back.S))) }).toEqual({ path, value: value(ops(changed)) });
      });
      expect(told).toBeGreaterThan(50);
    });

  it("a tube called otherwise forgives only its own name in the operation's name: whatever else changed there is named", () => {
    const worn = (tube: string, rest: string) => ({ ops: [{ opKey: "insSleeves", type: "insTut", label: `Надеть трубки: ${tube} на жгут — 1 шт${rest}`, shrinkMaterials: [{ art: tube, name: tube }], tutCount: 1 }] });
    const OLD = "ТУТ 6/3мм", NEW = "ТТК 6/3 чёрная", HOUSING = "; детали корпуса А1 (DB-9F)", called = `материал «${OLD}» теперь — «${NEW}»`;
    expect(restoreLosses(worn(NEW, HOUSING), worn(OLD, HOUSING))).toEqual([called]);
    // Детали корпуса по прежним правилам записаны только в названии: пропали — это видно.
    expect(restoreLosses(worn(NEW, ""), worn(OLD, HOUSING))).toEqual([called, `операция «Надеть трубки: ${OLD} на жгут — 1 шт${HOUSING}»: теперь — «Надеть трубки: ${NEW} на жгут — 1 шт»`]);
    // Трубка в названии — коротко, с видом впереди; другое число в нём — разница.
    const heat = (tube: string, name: string, count: number) => ({ ops: [{ opKey: "heatShrA1", type: "heatTut", label: `Усадка ТУТ на разъёме X1 — ${name}, ${count} шт`, tutArt: tube, tutName: tube }] });
    expect(restoreLosses(heat("Трубка 8/4 белая", "ТУТ Трубка 8/4", 2), heat("ТУТ 8/4мм чёрная", "ТУТ 8/4", 2))).toEqual(["материал «ТУТ 8/4мм чёрная» теперь — «Трубка 8/4 белая»"]);
    expect(restoreLosses(heat("Трубка 8/4 белая", "ТУТ Трубка 8/4", 2), heat("ТУТ 8/4мм чёрная", "ТУТ 8/4", 3))[1]).toBe("операция «Усадка ТУТ на разъёме X1 — ТУТ 8/4, 3 шт»: теперь — «Усадка ТУТ на разъёме X1 — ТУТ Трубка 8/4, 2 шт»");
  });

  // Новые карты пакета — без снимка формы: метки у них только в операциях (трубки состава с 10.12 — у «Надеть метки», а не у печати).
  it("marks of every kind come back once each and in their order: kit tubes, TP80E tubes, tags — on the item and at connectors", () => {
    const D = data([RED, BLACK, HUB, PLUG, PIN, SOCKET, part("mk1", "Маркировка", 'Маркировка "К1" 4/2мм'), part("mk2", "Маркировка", 'Маркировка "К2" 4/2мм')]);
    const row = (text: string, material: string, own: Partial<MarkRow> = {}) => newMarkRow({ target: "", text, material, place: "kd", qty: "1", len: "15", ...own });
    const kit = (text: string, own: Partial<MarkRow> = {}) => row(text, "ТУТ 4/2 белая", { kit: `Маркировка "${text}" 4/2мм`, ...own }), tp = (text: string, own: Partial<MarkRow> = {}) => row(text, MARK_KIND_TP80E, own);
    const tag = (text: string) => row(text, "Хлястик", { len: undefined }), at = (label: string): Partial<MarkRow> => ({ target: `Разъём ${label}`, place: "conn" });
    const cases: MarkRow[][] = [
      [kit("К1"), kit("К2")], [kit("К2"), tp("М1"), kit("К1")], [tag("Б1"), kit("К1"), tp("М1"), kit("К1"), tp("М2")], [kit("К2", at("X5")), tp("М1", at("X1")), kit("К1", at("X1")), tag("Б1"), kit("К1")],
    ];
    for (const markRows of cases) for (const braid of [false, true]) {
      const S = form(D, "complex", [{ compId: "red", length: 300 }, { compId: "black", length: 300 }], [{ side: "A", connId: "hub", termId: "pin", label: "X1" }, { side: "B", connId: "plug", termId: "sock", label: "X5" }], { mark: true, markRows,
        ...(braid ? { spl: { ...initState(D).spl, enabled: false }, twist: { ...initState(D).twist, enabled: true, mode: "pairs", pairs: [{ a: "0", b: "1" }], pitch: "20", dia: "1", diaManual: true } } : {}) });
      const config = issued(D, S), back = open(D, config);
      expect({ lost: back.lost, texts: back.S.markRows.map((r) => [r.text, r.target, r.kit || r.material]).sort() }).toEqual({ lost: [], texts: markRows.map((r) => [r.text, r.target, r.kit || r.material]).sort() });
      expect(comparableConfig(back.again)).toEqual(comparableConfig(without(config, "pinout")));
    }
  });

  it("a material that left the kit is named once, next to the operations that went with it", () => {
    const D = data([RED, XT, XT9, TUBE, WIDE]);
    const config = issued(D, form(D, "complex", [{ compId: "red", length: 300 }], [{ side: "A", connId: "xt", tutLen: "8" }, { side: "B", connId: "xt9", tutLen: "8" }],
      { hs: { enabled: true, manual: true, rows: [{ compId: "wide", len: "50", cnt: "2", auto: false }] } }));
    const back = open({ ...D, components: D.components.filter((c) => c.id !== "wide") }, config);
    expect(back.lost.filter((line) => line.includes("нет в составе"))).toEqual(["материала «ТУТ 6/3мм» нет в составе"]);
    expect(back.lost.filter((line) => /не повторяется$/.test(line)).length).toBeGreaterThan(0);
  });
});

describe("what is not a loss", () => {
  const D = data([CABLE, HUB, PLUG, PIN, SOCKET, WIDE]);
  const config = issued(D, form(D, "complex", [{ compId: "cab", length: 300, cores: 4, coreColors: ["красный", "черный", "белый", "синий"] }],
    [{ side: "A", connId: "hub", termId: "pin", pins: { 0: "1, 2, 3, 4" } }, { side: "B", connId: "plug", termId: "sock", pins: { 0: "1, 2, 3, 4" } }], { hs: { enabled: true, manual: true, rows: [{ compId: "wide", len: "50", cnt: "1", auto: false }] } }));

  it("fields the generator began to write later, the server's own fields, the switched-off «свод материалов»", () => {
    const later = ["shrinkMaterials", "cardWant", "shieldNote", "twistPairs", "epKey"];
    const old = { ...config, materialsSheet: false, wires: wires(config).map((w) => ({ ...w, refSimilar: ["LiYY 4x0,25 серый"] })), ops: ops(config).map((item) => ({ ...without(item, ...later, ...(item.type === "prsTerm" ? ["pins"] : [])),
      ...(item.wires ? { wires: (item.wires as Row[]).map((w) => without(w, "coreColors")) } : {}) })) };
    expect(open(D, old).lost).toEqual([]);
  });

  it("every field of the operations and of the build has its Russian name", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const rich = data([RED, CABLE, part("db", "Соед", "DB-9F"), XT, HUB, PIN, TUBE, WIDE]);
    const S = { ...form(rich, "complex", [{ compId: "red", length: 300 }], [{ side: "A", connId: "db", tutLen: "8" }, { side: "B", connId: "hub", termId: "pin" }]), genRules: 7, endLetters: "АБ" as const };
    for (const saved of [config, issued(rich, S)]) {
      const lines = restoreLosses({ ops: ops(saved).map((item) => ({ opKey: item.opKey })) }, comparableConfig(saved));
      expect(lines.length).toBeGreaterThan(ops(saved).length);
      expect(lines.join(" ")).not.toContain("прочие параметры");
    }
    expect(warn).not.toHaveBeenCalled();
    warn.mockRestore();
  });

  it("a connector changed together with another field of the end: both are named", () => {
    const crimp = (ep: Row, epB: Row) => ({ ops: [{ opKey: "cutWire", type: "cutWireCrimp", label: "Резка с обжимом", ep: { connArt: "К-2", connName: "К-2", termArt: "КТ-01", termName: "КТ-01", double: false, ...ep }, epB: { termArt: "КТ-02", termName: "КТ-02", perTerm: 2, ...epB } }] });
    expect(restoreLosses(crimp({ connArt: "В-4", connName: "В-4", double: true }, { termArt: "КТ-01", termName: "КТ-01", perTerm: 3 }), crimp({}, {}))).toEqual([
      "операция «Резка с обжимом»: разъём «К-2» → «В-4», терминал «КТ-02» → «КТ-01» В; не как в карте — двойной обжим, проводов в терминал В"]);
  });

  it("another order of keys: the database keeps its own", () => {
    const shuffled = (value: unknown): unknown => (Array.isArray(value) ? value.map(shuffled)
      : value && typeof value === "object" ? Object.fromEntries(Object.entries(value).reverse().map(([key, item]) => [key, shuffled(item)])) : value);
    expect(open(D, shuffled(config)).lost).toEqual([]);
  });

  it("the same card opens the same way every time, and its own build is at zero distance", () => {
    const first = open(D, config), second = open(D, config);
    expect(second.S).toEqual(first.S);
    expect(restoreDistance(D, first.S, config)).toBe(0);
    expect(comparableConfig(first.again)).toEqual(comparableConfig(without(config, "pinout")));
    expect(restoreNote(first.lost).warn).toBe(false);
  });
});

/*
 * Круговая проверка на случайных формах (повторяемых: генератор чисел свой). Форма → сборка → форма: та же карта, а в «не восстановлено» — только
 * то, чего сборка и правда не хранит. Новое поле генератора, которое восстановление не читает, роняет эту проверку.
 */
describe("any form comes back from its own card", () => {
  const KIT = data([RED, BLACK, CABLE, part("cab2", "Кабель", "LiYCY 3x0,5"), HUB, PLUG, PIN, SOCKET, XT, XT9, part("db", "Соед", "DB-9F"), LUG, TUBE, WIDE, GLUE, part("net", "Др", "Оплётка ОП-3"), part("seal", "Др", "Герметик Г-1"),
    part("mk1", "Маркировка", 'Маркировка "К1" 4/2мм'), part("mk2", "Маркировка", 'Маркировка "К2" 4/2мм')]);
  const UNKNOWN = [/^зачистка у конца .* мм по карте, в БД\.ТЕР у /, /^трубка на срезе оболочки .* в карте не записано$/, /^ТУТ на чашки концов .* в карте не записано$/, /^отрезки трубок .* в карте не записано/,
    /^зачистка у конца .* какие из них его, не записано$/, /^провода .* в карте не записано/];
  const random = (seed: number) => { let n = seed; return () => { n = (n + 0x6d2b79f5) | 0; let t = Math.imul(n ^ (n >>> 15), 1 | n); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; };
  /** Одна–три метки разных видов: на трубке TP80E, бирка, трубка из состава; на изделии или у разъёма с обозначением. */
  function randomMarks(seed: number, ends: End[]): MarkRow[] {
    const rnd = random(seed * 31 + 7), pick = <T,>(list: readonly T[]): T => list[Math.floor(rnd() * list.length)], named = ends.filter((end) => end.label);
    return Array.from({ length: 1 + Math.floor(rnd() * 3) }, (_, i) => {
      const kind = pick(["tp80e", "tag", "kit"] as const), kit = pick(["К1", "К2"]), end = named.length && rnd() < 0.5 ? pick(named) : null;
      return newMarkRow({ target: end ? `Разъём ${end.label}` : "", place: end ? "conn" : pick(["free", "kd"] as const), where: "у торца", qty: pick(["1", "2"]), ...(kind === "kit"
        ? { text: kit, material: "ТУТ 4/2 белая", kit: `Маркировка "${kit}" 4/2мм`, len: "15" } : { text: `М${i + 1}`, material: kind === "tag" ? "Хлястик" : MARK_KIND_TP80E }) });
    });
  }
  function randomForm(seed: number): GenState {
    const rnd = random(seed), pick = <T,>(list: readonly T[]): T => list[Math.floor(rnd() * list.length)], chance = (p: number) => rnd() < p;
    const tab = pick(["inter", "complex", "complex"] as const), cable = chance(0.35), count = 1 + Math.floor(rnd() * (cable ? 2 : 4));
    const list = Array.from({ length: count }, () => ({ compId: pick(cable ? ["cab", "cab2"] : ["red", "black"]), length: pick([100, 150, 300]), qty: chance(0.15) ? 2 : 1,
      ...(cable && chance(0.3) ? { jacket: "25" } : {}), ...(cable && chance(0.4) ? { jacketShrink: { A: chance(0.6), B: chance(0.6), mat: pick(["", "wide"]), len: pick(["", "30"]) } } : {}) }));
    const soldered = (): Partial<Endpoint> => ({ connId: pick(["xt", "xt9", "db"]), tutLen: pick(["", "8", "12"]), tutOff: chance(0.2), solderStrip: pick(["", "6"]) });
    const crimped = (): Partial<Endpoint> => ({ connId: pick(["hub", "plug"]), termId: pick(["pin", "sock"]), otp: chance(0.4), ...(chance(0.25) ? { stripLen: "4" } : {}), ...(chance(0.1) ? { double: true } : {}),
      ...(tab === "complex" && chance(0.1) ? { fold: true } : {}) });
    const sideEnds = (side: Side): End[] => Array.from({ length: tab === "complex" && !cable && count > 1 && chance(0.5) ? 2 : 1 }, (_, k): End => ({
      side, ...(chance(0.45) ? soldered() : chance(0.2) ? { termId: "lug", otp: chance(0.4) } : crimped()),
      ...(chance(0.25) ? { shrinkOn: true, shrinkMat: pick(["wide", "glue"]), shrinkLen: pick(["15", "40"]) } : {}), ...(chance(0.3) ? { label: `X${side === "A" ? k + 1 : k + 5}` } : {}),
    }));
    const ends = [...sideEnds("A"), ...(chance(0.85) ? sideEnds("B") : [])];
    // Двум разъёмам стороны — свои провода.
    (["A", "B"] as const).map((side) => ends.filter((end) => end.side === side)).filter((own) => own.length > 1).forEach((own) => {
      const cut = 1 + Math.floor(rnd() * (count - 1));
      own.forEach((end, k) => { end.wireIdxs = list.map((_, i) => i).filter((i) => (k ? i >= cut : i < cut)); });
    });
    const S = form(KIT, tab, list, ends, { rotor: !chance(0.25), ...(chance(0.3) ? { crimpCut: true, crimpCutManual: true, crimpCutSide: pick(["A", "B", CRIMP_BOTH_]) } : {}),
      ...(chance(0.3) ? { hs: { enabled: true, manual: true, rows: [{ compId: pick(["tube", "glue"]), len: "50", cnt: pick(["1", "2"]), auto: false }] } } : {}),
      ...(chance(0.3) ? { mark: true, markRows: randomMarks(seed, ends) } : {}),
      ...(tab === "complex" && chance(0.3) ? { wrap: { enabled: true, slots: initState(KIT).wrap.slots.map((slot, i) => (i ? { ...slot, mat: "" } : { mat: "net", kind: "braid", len: "120" })) } } : {}),
      ...(tab === "complex" && chance(0.2) ? { seal: { enabled: true, mat: "seal", places: "2" } } : {}) });
    return chance(0.35) ? { ...S, genRules: 7, endLetters: "АБ" } : S;
  }
  /** Порядок стрелок в схеме ПФ ничего не значит. */
  const arrows = (config: Row): Row => (config.route ? { ...config, route: { ...(config.route as Row), edges: [...(config.route as { edges: Row[] }).edges].sort((a, b) => (JSON.stringify(a) < JSON.stringify(b) ? -1 : 1)) } } : config);
  it.each([1, 2, 3, 4, 5, 6])("25 random forms, set %i", (block) => {
    let whole = 0;
    for (let i = 0; i < 25; i += 1) {
      const seed = block * 1000 + i, config = issued(KIT, randomForm(seed)), old = i % 2 ? without(config, "pinout", "connections") : config, back = open(KIT, old);
      const strange = back.lost.filter((line) => !UNKNOWN.some((known) => known.test(line)));
      expect({ seed, strange, work: work(back.again) }).toEqual({ seed, strange: [], work: work(config) });
      // Ничего не названо — значит, сборка та же целиком, до последнего поля: сверяет не то сравнение, что составляет список.
      if (back.lost.length) continue;
      const again = formConfig(KIT, back.S)!;
      expect({ seed, config: arrows(i % 2 ? without(again, "pinout", "connections") : again) }).toEqual({ seed, config: arrows(comparableConfig(old)) });
      whole += 1;
    }
    expect(whole).toBeGreaterThan(10);
  });

  // Карту правят и мимо генератора (22.12: причина «не проверять КСВН», таблицы соединений). Любое её поле форма либо повторяет, либо называет: сверка,
  // которая прощает лишнее, роняет эту проверку. Ничего не задают только остатки выключенных свивки и лужения и отпечаток проверенной распиновки.
  it.each([1, 2, 3])("one field of the card changed by hand is in the form or in the list, set %i", (block) => {
    const rnd = random(block);
    let silent = 0, told = 0;
    for (let i = 0; i < 20; i += 1) {
      const seed = block * 10_000 + i, config = issued(KIT, randomForm(seed));
      if (open(KIT, config).lost.length) continue; // уже есть что назвать — новую строку от прежней не отличить
      const paths = leaves(config).filter((path) => path[path.length - 1] !== "sig" && !((path[0] === "twist" || path[0] === "tin") && (config[path[0]] as Row).enabled === false));
      for (let k = 0; k < 4; k += 1) {
        const path = paths[Math.floor(rnd() * paths.length)], changed = inPlace(config, path, other) as Row, back = open(KIT, changed);
        if (back.lost.length) { told += 1; continue; }
        expect({ seed, path, config: arrows(formConfig(KIT, back.S)!) }).toEqual({ seed, path, config: arrows(comparableConfig(changed)) });
        silent += 1;
      }
    }
    expect(told).toBeGreaterThan(10);
    expect(silent).toBeGreaterThan(0);
  });
});

describe("cards of the batch generation (rules 7, no saved form)", () => {
  const cases: Array<[string, GenData]> = [
    ["wires with terminals on both sides", TWO],
    ["soldered connectors with a tube on every cup", data([RED, BLACK, XT, XT9, TUBE, WIDE])],
    ["a USB cable", data([{ ...part("usb", "Кабель", "Кабель USB 4x0,1"), qty: 0.2 }, part("am", "Соед", "USB-AM"), part("af", "Соед", "USB-AF"), GLUE])],
    ["three connectors: a harness", data([RED, BLACK, CABLE, HUB, PLUG, part("x3", "Соед", "Колодка К-3"), PIN, SOCKET])],
  ];
  it.each(cases)("%s", (_name, D) => {
    const built = autoConfig(D);
    expect(built.error).toBe("");
    expect(built.config).toMatchObject({ genRules: expect.any(Number), endLetters: "АБ" });
    const { lost, S, again } = open(D, built.config);
    expect(lost).toEqual([]);
    expect(comparableConfig(again)).toEqual(comparableConfig(built.config));
    expect([S.genRules, S.endLetters]).toEqual([(built.config as Row).genRules, "АБ"]);
  });

  it("the cup tube the technologist chose at a connector comes back at that connector", () => {
    const D = data([RED, BLACK, XT, XT9, TUBE, WIDE]);
    const S = { ...form(D, "complex", [{ compId: "red", length: 100 }, { compId: "black", length: 100 }], [{ side: "A", connId: "xt", tutMat: "wide", tutLen: "12" }, { side: "B", connId: "xt9", tutOff: true }]), genRules: 7 };
    const config = issued(D, S);
    expect(op(config, "solderConnA1").cupTube).toMatchObject({ art: "ТУТ 6/3мм", len: "12" });
    const { S: back } = sameCard(D, config);
    expect(back.endpoints.map((ep) => [ep.tutMat || "", ep.tutLen, !!ep.tutOff])).toEqual([["wide", "12", false], ["", "", true]]);
  });
});

describe("coax: the serial number and the label come back with the card", () => {
  const D = data([part("rg", "Кабель", "RG316", 0.2), part("sma", "Соед", "SMA-J"), part("mcx", "Соед", "MCX-J"), part("tape", "Лента", "Лента самоламинирующаяся 12мм"), part("clear", "ТУТ", "ТУТ 6/3 прозрачная", 1)],
    { assemblyInfo: { "Индекс": "КБ1", "Наименование": "Сборка RG316 150mm", "Кол-во": "10" }, projectNo: "1К." });
  const reopened = (config: Row) => withCoaxVswrFromConfig(restoreCoaxFromConfig(initState(D), config), config);
  const cases: Array<[string, Partial<GenState["coax"]>]> = [
    ["on a label, the box number", { labelProfile: { id: "p1", name: "Профиль 25", lengthMm: 25 } }],
    ["on a label, its own designation", { serialProduct: "ИЗД-7", labelProfile: { id: "p1", name: "Профиль 25", lengthMm: 25 } }],
    ["on a printed tube of its own length", { markMaterial: "tube", markTubeLen: "42" }],
  ];
  it.each(cases)("%s", (_name, own) => {
    const S0 = initState(D);
    expect(S0.tab).toBe("coax");
    const S = { ...S0, coax: { ...S0.coax, ...coaxSerialPatch(D, { ...S0.coax, serialProduct: "", ...own }, true), ...own } };
    const config = issued(D, S);
    expect((config.coax as Row).serial).toBeTruthy();
    const back = reopened(config);
    expect(restoreCheck(formConfig(D, back), config)).toEqual([]);
    expect(back.coax).toMatchObject({ serialMark: true, serialProduct: own.serialProduct || "" });
  });
  it("a card without them stays without them", () => {
    const config = issued(D, initState(D));
    expect((config.coax as Row).serial).toBeUndefined();
    const back = reopened(config);
    expect([back.coax.serialMark, back.coax.labelProfile]).toEqual([initState(D).coax.serialMark, undefined]);
    expect(restoreCheck(formConfig(D, back), config)).toEqual([]);
  });
});
