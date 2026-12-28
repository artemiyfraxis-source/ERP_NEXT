// @vitest-environment node
import { describe, expect, it } from "vitest";
import golden from "./fixtures/gen713k4Rev17.json";
import { restoreFromSnapshot, snapshotFromConfig } from "./genBuildState";
import { doublePin } from "./pinoutCheck";
import { acceptedEntries, checkId, collectChecks, openDocumentWarnings, splitFormWarnings, wiringWarnings } from "./tcGenCheck";
import { D663, harness663, harness663Wrap, harness708k5, harnessKb14 } from "./tcGenComplex663.fixture";
import { cableRecFromFields, initState, makeGen, switchGenTab, updateEndpoint, updateWire, type Comp, type GenData, type GenState, type TerRec } from "./tcGenLogic";
import { pickData, pickHarness } from "./tcGenOpsPick.fixture";
import { D as REAL, DSA, fullHarness, harness } from "./tcGenRealHarness.fixture";
import { setTail } from "./tcGenSplices";

/* Обход 26.12, PRJ-03: КБ с двумя проводами, один из которых никуда не идёт, и «двойной обжим» с одним проводом выпускались молча — с нормой одиночного провода. */
const ter = (article: string): TerRec => ({ article, step: "", strip: "2,5", lPlus: "", lMinus: "", applicator: "A7", awgFrom: "", awgTo: "", mm2From: "", mm2To: "" });
const wire = (id: string, name: string, qty = 0.3): Comp => ({ id, type: "Провод", name, art: name, qty });
const parts: Comp[] = [
  { id: "ca", type: "Соед", name: "Колодка PH 4", art: "PHR-4", qty: 1 }, { id: "cb", type: "Соед", name: "Колодка XH 4", art: "XHP-4", qty: 1 },
  { id: "ta", type: "Терминал", name: "Контакт", art: "T-1", qty: 8 },
];
const base = { assemblyInfo: { "Индекс": "КБ1" }, templates: [], ops: [], terRecords: [ter("T-1")], coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [] };
const ONE: GenData = { ...base, components: [wire("w", "НВ4 0,35"), ...parts] };
const FOUR: GenData = { ...base, components: [wire("r", "UL1007 20 AWG красный"), wire("k", "UL1007 20 AWG чёрный"), wire("w", "UL1007 22 AWG белый"), wire("g", "UL1007 20 AWG зелёный"), ...parts] };
const CABLE: GenData = { ...base, components: [{ id: "cab", type: "Кабель", name: "LiYCY 4x0,5", art: "LiYCY 4x0,5", qty: 0.6 }, ...parts],
  cableRecords: [cableRecFromFields({ "Марка": "LiYCY 4x0,5", "Число жил": "4", "Экран": "да" }, "multi")!] };

type Patch = Partial<GenState["endpoints"][number]>;
/** Форма: контакты по проводам с двух сторон, `qty` — штук у каждой строки, `a` — правка разъёма А1. */
function made(data: GenData, a: Record<string, string>, b: Record<string, string>, patch: Patch = {}, qty = 1): GenState {
  let S: GenState = { ...initState(data), drawingLength: 300, sharedLengthText: "300" };
  S.wires.forEach((w) => { S = updateWire(S, w.idx, { qty }); });
  const pins = (own: Record<string, string>) => Object.fromEntries(Object.entries(own).map(([id, text]) => [S.wires.find((w) => w.compId === id)!.idx, text]));
  S = updateEndpoint(data, S, "a1", { termId: "ta", termAuto: false, pins: pins(a), ...patch });
  return updateEndpoint(data, S, "b1", { termId: "ta", termAuto: false, pins: pins(b) });
}
const warned = (data: GenData, S: GenState) => wiringWarnings(makeGen(data, S).wiringGaps_(), "a1").map((row) => row.text);
const SPLIT = { r: "1", k: "2", w: "3", g: "4" };

describe("провод схемы никуда не идёт", () => {
  it("«Кол-во» 2, контакт один: провод № 1.2 назван, а сборка — та же, что была", () => {
    const S = made(ONE, { w: "1" }, { w: "1" }, {}, 2);
    expect(warned(ONE, S)).toEqual(["Провод не подключён: № 1.2 НВ4 0,35 — на схеме нет контакта ни на одном разъёме"]);
    // Только показать: предупреждения формы (их берут пакетная генерация и пересборка) и конфиг строк не получают.
    expect(JSON.stringify(makeGen(ONE, S).validate())).not.toContain("не подключён");
    expect(warned(ONE, made(ONE, { w: "1, 2" }, { w: "1, 2" }, {}, 2))).toEqual([]);
  });

  it("несколько проводов — одной строкой, по строкам «Кабели»", () => {
    expect(warned(FOUR, made(FOUR, { r: "1", k: "2" }, { r: "1", k: "2" })))
      .toEqual(["Провода не подключены: № 3 UL1007 22 AWG белый; № 4 UL1007 20 AWG зелёный — на схеме нет контакта ни на одном разъёме"]);
  });

  it("контакт хотя бы на одном разъёме, хвост и пустая схема — не «никуда»", () => {
    expect(warned(FOUR, made(FOUR, SPLIT, { r: "1" }))).toEqual([]);
    expect(warned(FOUR, made(FOUR, {}, {}))).toEqual([]);
    const S = switchGenTab(made(FOUR, { r: "1", k: "2", w: "3" }, { r: "1", k: "2", w: "3" }), "complex"), g = S.wires.find((w) => w.compId === "g")!.idx;
    expect(warned(FOUR, S)).toEqual(["Провод не подключён: № 4 UL1007 20 AWG зелёный — на схеме нет контакта ни на одном разъёме"]);
    expect(warned(FOUR, setTail(FOUR, S, { idx: g, unit: 0, side: "A" }))).toEqual([]);
  });

  it("жила кабеля без контакта — не провод («подрезать и изолировать» скажет карта); кабель целиком — провод", () => {
    expect(warned(CABLE, made(CABLE, { cab: "1, 2" }, { cab: "1, 2" }))).toEqual([]);
    expect(warned(CABLE, made(CABLE, { cab: "1-4" }, { cab: "1-4" }, {}, 2))).toEqual(["Провод не подключён: № 1.5–1.8 LiYCY 4x0,5 — на схеме нет контакта ни на одном разъёме"]);
  });
});

describe("двойной обжим с одним проводом", () => {
  it("второй провод без контакта: контакт назван, сборка прежняя", () => {
    const S = made(ONE, { w: "1" }, { w: "1" }, { double: true }, 2);
    expect(warned(ONE, S)).toEqual([
      "Провод не подключён: № 1.2 НВ4 0,35 — на схеме нет контакта ни на одном разъёме",
      "Двойной обжим с одним проводом: А1 (PHR-4), контакт 1 — подключите второй провод или снимите двойной обжим",
    ]);
  });

  it("двойной обжим у одного провода намеренно — предупреждение, а не отказ", () => {
    const S = made(ONE, { w: "1" }, { w: "1" }, { double: true });
    expect(warned(ONE, S)).toEqual(["Двойной обжим с одним проводом: А1 (PHR-4), контакт 1 — подключите второй провод или снимите двойной обжим"]);
    const items = collectChecks({ wiring: wiringWarnings(makeGen(ONE, S).wiringGaps_()) });
    expect(items).toMatchObject([{ level: "warn", title: "Двойной обжим с одним проводом", target: { kind: "pinout", id: "a1" }, fixLabel: "К распиновке" }]);
    expect(items[0].noAccept).toBeUndefined();
  });

  it("два провода в контакте — молчит, назван контакт или нет", () => {
    expect(warned(ONE, made(ONE, { w: "1, 1" }, { w: "1, 2" }, { double: true }, 2))).toEqual([]);
    expect(warned(ONE, made(ONE, {}, {}, { double: true }, 2))).toEqual([]);
    expect(warned(FOUR, made(FOUR, { r: "1", k: "1", w: "2", g: "2" }, SPLIT, { double: true }))).toEqual([]);
    const S = made(FOUR, SPLIT, SPLIT);
    expect(warned(FOUR, doublePin(FOUR, S, "a1", S.wires[1].idx, 0, 1))).toEqual([]);
  });

  it("каждый провод в своём контакте, лишний провод, группа по три", () => {
    expect(warned(FOUR, made(FOUR, SPLIT, SPLIT, { double: true }))).toEqual(["Двойной обжим с одним проводом: А1 (PHR-4), контакты 1, 2, 3, 4 — подключите второй провод или снимите двойной обжим"]);
    expect(warned(ONE, made(ONE, {}, {}, { double: true }, 3))).toEqual(["Двойной обжим с одним проводом: А1 (PHR-4) — проводов 3, по 2 в терминал: в одном терминале останется один провод"]);
    const S = switchGenTab(made(FOUR, { r: "1", k: "1", w: "1", g: "2" }, SPLIT, { double: true, perTerm: 3 }), "complex");
    expect(warned(FOUR, S)).toEqual(["Групповой обжим по 3 с одним проводом: А1 (PHR-4), контакт 2 — подключите второй провод или снимите групповой обжим"]);
  });

  it("контакт назван не у всех проводов — о том, кто второй, строка не гадает", () => {
    expect(warned(FOUR, made(FOUR, { r: "1", k: "2" }, SPLIT, { double: true }))).toEqual([]);
  });

  it("провод убрали из «Кабелей», а отметка двойного контакта осталась", () => {
    const S = made(FOUR, SPLIT, SPLIT), two = doublePin(FOUR, S, "a1", S.wires[1].idx, 0, 1);
    const gone = { ...two, wires: two.wires.map((w) => (w.compId === "k" ? { ...w, compId: "" } : w)) };
    expect(warned(FOUR, gone)).toEqual(["Двойной обжим с одним проводом: А1 (PHR-4), контакт 1 — подключите второй провод или снимите двойной обжим"]);
  });

  it("пайка и вкладки без распиновки — не про обжим", () => {
    const S = made(ONE, { w: "1" }, { w: "1" }, { double: true }, 2);
    expect(warned(ONE, updateEndpoint(ONE, S, "a1", { method: "solder" })).filter((text) => /обжим/.test(text))).toEqual([]);
    expect(makeGen(ONE, { ...S, tab: "coax" }).wiringGaps_()).toEqual({ loose: [], singles: [] });
  });
});

describe("строки доходят до выпуска", () => {
  const S = made(ONE, { w: "1" }, { w: "1" }, { double: true }, 2);
  const wiring = wiringWarnings(makeGen(ONE, S).wiringGaps_(), "a1");
  const items = collectChecks({ wiring });

  it("номер провода не становится десятичной дробью; в ЭТК — тем же текстом, лист показывает те же строки", () => {
    expect(items.map((item) => [item.title, item.text])).toEqual([
      ["Провод не подключён", "№ 1.2 НВ4 0,35 — на схеме нет контакта ни на одном разъёме."],
      ["Двойной обжим с одним проводом", "А1 (PHR-4), контакт 1 — подключите второй провод или снимите двойной обжим."],
    ]);
    const { config } = splitFormWarnings({ ops: [] }, acceptedEntries({}, items));
    expect(config).toEqual({ ops: [], formWarnings: wiring.map((row) => checkId(row.text)) });
    const sheet = openDocumentWarnings({ warnings: config.formWarnings });
    expect(sheet.map((item) => [item.title, item.text])).toEqual(items.map((item) => [item.title, item.text]));
    // Ответ предпросмотра с теми же текстами строк не удваивает.
    expect(collectChecks({ wiring, preview: { warnings: config.formWarnings as string[], operations: [], hasRoute: true } })).toHaveLength(2);
  });

  it("принятое с причиной уходит под тем же ключом, что в ЭТК", () => {
    const accepted = acceptedEntries(Object.fromEntries(items.map((item) => [item.id, "по согласованию"])), items, wiring.map((row) => row.text)).filter((entry) => !entry.form);
    expect(accepted.map((entry) => entry.key)).toEqual(wiring.map((row) => row.text));
    expect(openDocumentWarnings({ warnings: wiring.map((row) => row.text), accepted_warnings: accepted })).toEqual([]);
  });

  it("длинный перечень помещается в предел сервера (1000 знаков)", () => {
    const loose = Array.from({ length: 30 }, (_, idx) => ({ idx, nums: Array.from({ length: 40 }, (_x, k) => `${idx + 1}.${k + 1}`), name: "Провод с очень длинным наименованием ".repeat(5) }));
    const [row] = wiringWarnings({ loose, singles: [{ epId: "a1", end: "А1", conn: "X", per: 2, wires: 60, contacts: Array.from({ length: 60 }, (_, k) => k + 1) }] });
    expect(row.text.length).toBeLessThan(1000);
    expect(row.text).toContain("1.8 и ещё 32");
    expect(row.text).toContain("и ещё строк «Кабели»: 24");
  });
});

it("собранные карты цеха новых строк не получают", () => {
  const issued: GenData = { ...DSA, components: golden.components as Comp[] };
  const { S } = restoreFromSnapshot(issued.components, initState(issued), snapshotFromConfig({ gen_state: golden.gen_state })!);
  const picks = pickData();
  const forms: Array<[string, GenData, GenState]> = [["713К.4", issued, S], ["жгут НВ4", REAL, harness(REAL)], ["жгут НВ4 полный", DSA, fullHarness()],
    ["663К", D663, harness663()], ["663К с оплёткой", D663, harness663Wrap()], ["КБ14", harnessKb14().D, harnessKb14().S], ["708К.5", harness708k5().D, harness708k5().S], ["карты операций", picks, pickHarness(picks)]];
  for (const [name, data, form] of forms) expect([name, warned(data, form)]).toEqual([name, []]);
});
