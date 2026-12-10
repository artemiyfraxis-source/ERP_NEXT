// @vitest-environment node
import { expect, it } from "vitest";
import { buildConfigDrawing, planFromConfig } from "./configToHarness";
import { configDrawingProblem } from "./GenDrawing";
import { parseHarnessDesignDocument } from "./harness/editor/model";
import { autoFillPinout } from "./pinoutCheck";
import { cableRecFromFields, initState, makeGen, type GenData } from "./tcGenLogic";

/* «Построить чертёж» на «Коакс» и «Ручной сборке»: план по конфигурации сборки → тот же документ чертежа. */

const coax = (sideB: Record<string, unknown> | null, ops: string[] = ["coaxCut", "coaxCutTut", "coaxInsTut"]) => ({
  coax: { cableLength: 150, tutLength: 20, tutArt: "ТУТ 3/1", cableArt: "RG316", sideA: { article: "SMA-J" }, sideB },
  ops: ops.map((type) => ({ type })),
});

it("draws a coax assembly: connector to connector, centre contact to centre contact, TUT at both ends", async () => {
  const plan = planFromConfig(coax({ article: "SMA-K" }));
  expect(plan.connectors.map((c) => [c.designation, c.article, c.side])).toEqual([["XS1", "SMA-J", "A"], ["XS2", "SMA-K", "B"]]);
  expect(plan.wires).toMatchObject([{ mark: "RG316", lengthMm: 150, from: { connector: "A", pin: 1 }, to: { connector: "B", pin: 1 } }]);
  expect(plan.coverings.map((c) => [c.name, c.lengthMm, c.at])).toEqual([["ТУТ 3/1 на XS1", 20, "A"], ["ТУТ 3/1 на XS2", 20, "B"]]);
  const { document, connectors, wires } = await buildConfigDrawing(coax({ article: "SMA-K" }), {}, null);
  expect([connectors, wires]).toEqual([2, 1]);
  expect(document.connectors.map((c) => c.partNumber)).toEqual(["SMA-J", "SMA-K"]);
  expect(document.wires[0].lengthMm).toBe(150);
  expect(document.physicalTopology!.coverings).toHaveLength(2);
  expect(() => parseHarnessDesignDocument(JSON.parse(JSON.stringify(document)))).not.toThrow();
  // Без ТУТ — без оболочек.
  expect(planFromConfig(coax({ article: "SMA-K" }, ["coaxCut"])).coverings).toEqual([]);
});

it("tells why a coax or a manual assembly cannot be drawn", () => {
  expect(configDrawingProblem(coax({ article: "SMA-K" }))).toBe("");
  expect(configDrawingProblem(coax(null))).toBe("Сторона В без разъёма — чертёж строится от разъёма до разъёма");
  expect(configDrawingProblem({ coax: { sideA: null, sideB: null } })).toBe("Не выбран разъём стороны А");
  expect(configDrawingProblem({ mode: "manual", ops: [] })).toBe("В сборке нет соединений по распиновке");
  expect(() => planFromConfig(coax(null))).toThrow("Сторона В без разъёма — чертёж строится от разъёма до разъёма.");
});

const end = (endKey: string, conn: string, pin: number, label = "") => ({ end: endKey, conn, label, pin });
const manual = {
  mode: "manual", ops: [], partQty: 1,
  wires: [
    { art: "МГТФ 0,12 красный", name: "МГТФ 0,12 красный", qty: 1, length: 310 },
    { art: "МГТФ 0,12 черный", name: "МГТФ 0,12 черный", qty: 1, length: 310 },
    { art: "МГТФ 0,12 белый", name: "МГТФ 0,12 белый", qty: 1, length: 310 },
  ],
  twist: { enabled: true, mode: "pairs", pairs: [[0, 1, 2]], wireIndices: [0, 1, 2], pitch: "20" },
  connections: [
    { wire: "МГТФ 0,12 красный", from: end("А1", "PHR-3", 1), to: end("В1", "XHP-3", 1) },
    { wire: "МГТФ 0,12 черный", from: end("А1", "PHR-3", 2), to: end("В1", "XHP-3", 3) },
    { wire: "МГТФ 0,12 белый", from: end("А1", "PHR-3", 3), to: end("В1", "XHP-3", 2) },
  ],
};

it("draws a manual assembly by the connections it was opened with, twist group included", async () => {
  expect(configDrawingProblem(manual)).toBe("");
  const plan = planFromConfig(manual);
  expect(plan.connectors.map((c) => [c.key, c.designation, c.article, c.side])).toEqual([["А1", "XS1", "PHR-3", "A"], ["В1", "XS2", "XHP-3", "B"]]);
  expect(plan.wires.map((w) => [w.mark, w.from.pin, w.to.pin, w.color, w.lengthMm])).toEqual([
    ["МГТФ 0,12 красный", 1, 1, "#D7322D", 310], ["МГТФ 0,12 черный", 2, 3, "#222222", 310], ["МГТФ 0,12 белый", 3, 2, expect.any(String), 310],
  ]);
  expect(plan.twistGroups).toEqual([["c1", "c2", "c3"]]);
  expect(plan.warnings).toEqual(["Длины проводов — длины реза из сборки (с припусками на концы); проверьте их по КД."]);
  const { document, warnings } = await buildConfigDrawing(manual, {}, null);
  expect(document.wires).toHaveLength(3);
  expect(document.drawingDocuments!.graphics![0].text).toBe("Свить вместе 3 провода: XS1:1, XS1:2, XS1:3 · шаг 20 мм");
  expect(warnings.some((w) => w.startsWith("XS1 (PHR-3): нет в библиотеке компонентов"))).toBe(true);
  expect(() => parseHarnessDesignDocument(JSON.parse(JSON.stringify(document)))).not.toThrow();
});

const liycy = (colors: string | null, extra: GenData["components"] = []): GenData => ({
  components: [
    { id: "cab", type: "Кабель", name: "LiYCY 4x0,5", art: "LiYCY 4x0,5", qty: 0.3 },
    ...extra,
    { id: "ca", type: "Соед", name: "DF1B-4DS-2.5RC", art: "DF1B-4DS-2.5RC", qty: 1 },
    { id: "cb", type: "Соед", name: "DF1B-4EP-2.5RC", art: "DF1B-4EP-2.5RC", qty: 1 },
    { id: "ta", type: "Терминал", name: "DF1B-2428SCFA", art: "DF1B-2428SCFA", qty: 8 },
    { id: "tb", type: "Терминал", name: "DF1-PD2428SCFB", art: "DF1-PD2428SCFB", qty: 8 },
  ],
  assemblyInfo: { "Индекс": "КБ1", "Наименование": "Кабель LiYCY" },
  templates: [], ops: [], terRecords: [], coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [],
  cableRecords: [cableRecFromFields({ "Марка": "LiYCY 4x0,5", "Число жил": "4", ...(colors ? { "Цвета жил": colors } : {}) }, "multi")!],
});

it("two identical coloured LiYCY 4x0,5 cables: each core is drawn in its own jacket", () => {
  // Ревью #1369 (2-й круг): подпись «LiYCY 4x0,5 · белый» у жил обоих кабелей одна, марка — тоже; распиновки в ручной
  // сборке нет («Поправить вручную» её не несёт). Жилу однозначно называют только `wirePos`/`unit` связи цветного кабеля.
  const D = liycy("белый, коричневый, зелёный, жёлтый");
  const base = { ...initState(D), rotor: false, drawingLength: 300, sharedLengthText: "300" };
  const two = { ...base, wires: [{ ...base.wires[0], qty: 2 }] };
  for (const S0 of [two, { ...base, wires: [base.wires[0], { ...base.wires[0], idx: 1 }], nextWireIdx: 2 }]) {
    const S = autoFillPinout(D, S0, { a1: 8, b1: 8 }).state;
    const config = { ...makeGen(D, S).buildConfig(), mode: "manual" } as Record<string, unknown>;
    const links = config.connections as Array<{ wire: string; from: { pin: number }; wirePos?: number; unit?: number }>;
    expect(links).toHaveLength(8);
    expect(links.map((l) => l.wire).filter((w) => w === "LiYCY 4x0,5 · белый")).toHaveLength(2);
    const plan = planFromConfig(config);
    expect(plan.cables).toHaveLength(2);
    // Каждая жила — в одном кабеле, у каждого кабеля 4 разные жилы.
    const keys = plan.cables.flatMap((c) => c.wireKeys);
    expect(new Set(keys).size).toBe(8);
    plan.cables.forEach((c) => expect(c.wireKeys).toHaveLength(4));
    const cableOf = (pin: number) => plan.cables.findIndex((c) => c.wireKeys.includes(`c${links.findIndex((l) => l.from.pin === pin) + 1}`));
    expect([1, 2, 3, 4].map(cableOf)).toEqual([0, 0, 0, 0]);
    expect([5, 6, 7, 8].map(cableOf)).toEqual([1, 1, 1, 1]);
    expect(plan.wires.map((w) => w.color)).toEqual([...Array(2)].flatMap(() => ["#FFFFFF", "#7A4A21", "#2E9E4F", expect.any(String)]));
  }
});

it("links of hookup wires and of a cable without core colours are stored as before 10.12: wire, from, to", () => {
  // Ревью #1369 (2-й круг): `wirePos`/`unit` в каждой связи меняли build_config каждой выданной КБ — «Пересобрать» без
  // правок выпускал ревизию (#1364). Ключи связи провода — ровно те, что были.
  const wires: GenData = { ...liycy(null), components: [
    { id: "w1", type: "Провод", name: "НВ4 0,2 красный", art: "НВ4 0,2 красный", qty: 1 },
    ...liycy(null).components.filter((c) => c.id !== "cab"),
  ] };
  for (const D of [wires, liycy(null)]) {
    const S0 = { ...initState(D), rotor: false, drawingLength: 300, sharedLengthText: "300" };
    const S = autoFillPinout(D, S0, { a1: 1, b1: 1 }).state;
    const links = makeGen(D, S).buildConfig().connections as Array<Record<string, unknown>>;
    expect(links.length).toBeGreaterThan(0);
    links.forEach((link) => expect(Object.keys(link).sort()).toEqual(["from", "to", "wire"]));
  }
});

it("a rebuilt КБ with a coloured 4-core cable, opened by hand: «Построить чертёж» gathers the cores into one jacketed cable", () => {
  // Ревью #1369, п. 1: подпись связи «LiYCY 4x0,5 · белый» не совпадает с маркой кабеля — провод ищется по wirePos/unit.
  const D: GenData = {
    components: [
      { id: "cab", type: "Кабель", name: "LiYCY 4x0,5", art: "LiYCY 4x0,5", qty: 0.3 },
      { id: "ca", type: "Соед", name: "DF1B-4DS-2.5RC", art: "DF1B-4DS-2.5RC", qty: 1 },
      { id: "cb", type: "Соед", name: "DF1B-4EP-2.5RC", art: "DF1B-4EP-2.5RC", qty: 1 },
      { id: "ta", type: "Терминал", name: "DF1B-2428SCFA", art: "DF1B-2428SCFA", qty: 4 },
      { id: "tb", type: "Терминал", name: "DF1-PD2428SCFB", art: "DF1-PD2428SCFB", qty: 4 },
    ],
    assemblyInfo: { "Индекс": "КБ1", "Наименование": "Кабель LiYCY" },
    templates: [], ops: [], terRecords: [], coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [],
    cableRecords: [cableRecFromFields({ "Марка": "LiYCY 4x0,5", "Число жил": "4", "Цвета жил": "белый, коричневый, зелёный, белый/синий" }, "multi")!],
  };
  const S0 = { ...initState(D), rotor: false, drawingLength: 300, sharedLengthText: "300" };
  const S = autoFillPinout(D, S0, { a1: 4, b1: 4 }).state;
  const config = { ...makeGen(D, S).buildConfig(), mode: "manual" } as Record<string, unknown>;
  expect((config.connections as Array<{ wire: string }>)[0].wire).toBe("LiYCY 4x0,5 · белый");
  const plan = planFromConfig(config);
  expect(plan.cables).toHaveLength(1);
  expect(plan.cables[0]).toMatchObject({ mark: "LiYCY 4x0,5", wireKeys: ["c1", "c2", "c3", "c4"] });
  expect(plan.wires.map((w) => [w.mark, w.group, w.unit])).toEqual([0, 1, 2, 3].map((k) => ["LiYCY 4x0,5", 0, k]));
  expect(plan.wires.every((w) => (w.lengthMm ?? 0) > 0)).toBe(true);
  expect(plan.wires.map((w) => w.color)).toEqual(["#FFFFFF", "#7A4A21", "#2E9E4F", "#FFFFFF"]);
});

it("old manual links without wirePos still find their wire by the mark", () => {
  const plan = planFromConfig({ ...manual, wires: [{ art: "LiYCY 2x0,5", name: "LiYCY 2x0,5", qty: 1, cores: 2, length: 200 }], twist: {},
    connections: [{ wire: "LiYCY 2x0,5", from: end("А1", "PHR-2", 1), to: end("В1", "XHP-2", 1) }, { wire: "LiYCY 2x0,5", from: end("А1", "PHR-2", 2), to: end("В1", "XHP-2", 2) }] });
  expect(plan.cables).toEqual([expect.objectContaining({ wireKeys: ["c1", "c2"], lengthMm: 200 })]);
});
