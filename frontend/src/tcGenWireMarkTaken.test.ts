// @vitest-environment node
import { expect, it } from "vitest";
import { formConfig, restoreLosses, stateFromConfig } from "./genConfigRestore";
import { D as HARNESS, harness } from "./tcGenRealHarness.fixture";
import { compMarkKey, initState, makeGen, type Comp, type GenData } from "./tcGenLogic";

// 14.12.2026: «Взять марку из БД» (GenState.compMarks) — марка БД.ПРОВ идёт в название провода карты, а значит и в то, что
// получит сервер; состав расчёта не меняется, форма читает запись БД уже по принятой марке.
const WIRE: Comp = { id: "w", type: "Провод", name: "ParLan Patch U/UTP Cat5e 4x2x0,60", art: "ParLan-4x2", qty: 1 };
const D: GenData = {
  components: [WIRE], assemblyInfo: { "Индекс": "КБ1", "Наименование": "Патч", "Кол-во": "10" }, templates: [], ops: [], coaxRecords: [], wireDia: null,
  coaxCableDia: null, calcOps: [], terRecords: [],
  cableRecords: [{ mark: "ParLan Patch U/UTP Cat5e PVC 4х2х0,60", cores: 8, colors: [], screen: "", kind: "lan", od: 5.6 }],
};

it("до принятия — похожая строка без значений; после — запись найдена, имя в карте — марка БД", () => {
  const S = { ...initState(D), wires: [{ idx: 0, compId: "w", length: 100, qty: 1 }], nextWireIdx: 1 };
  const before = makeGen(D, S);
  expect(before.cableRecOf_(WIRE)).toBeNull();
  expect(before.cableSimilarOf_(WIRE)).toEqual(["ParLan Patch U/UTP Cat5e PVC 4х2х0,60"]);
  const taken = makeGen(D, { ...S, compMarks: { [compMarkKey("ParLan-4x2")]: "ParLan Patch U/UTP Cat5e PVC 4х2х0,60" } });
  const comp = taken.getCompById("w")!;
  expect(comp).toMatchObject({ art: "ParLan-4x2", name: "ParLan Patch U/UTP Cat5e PVC 4х2х0,60" });
  expect(taken.cableRecOf_(comp)?.od).toBe(5.6);
  expect(taken.cableSimilarOf_(comp)).toEqual([]);
  expect(D.components[0].name).toBe("ParLan Patch U/UTP Cat5e 4x2x0,60"); // состав расчёта не тронут
});

// Полный круг: взять марку → собрать сборку → форма из сборки → та же сборка; метка держится за артикул, не за позицию состава.
const MARK = "НВ4 0,2 красный ПВХ";
const WITH_REF: GenData = { ...HARNESS, cableRecords: [{ mark: MARK, cores: 1, colors: [], screen: "", kind: "wire" }] };
const taken = (data: GenData) => ({ ...harness(data), compMarks: { [compMarkKey("НВ4 0,2 красный")]: MARK } });
const wireNames = (config: unknown) => (config as { wires: Array<{ name: string }> }).wires.map((wire) => wire.name);

it("взятая марка проходит выдачу и открытие: форма восстановлена с ней, потерь нет, вторая сборка та же", () => {
  const S = taken(WITH_REF);
  const config = formConfig(WITH_REF, S)!;
  expect(wireNames(config)).toContain(MARK);
  expect(wireNames(formConfig(WITH_REF, harness(WITH_REF))!)).not.toContain(MARK);
  const back = stateFromConfig(WITH_REF, config, { ms: Infinity })!;
  expect(back.lost).toEqual([]);
  expect(back.S.compMarks).toEqual({ [compMarkKey("НВ4 0,2 красный")]: MARK });
  expect(formConfig(WITH_REF, back.S)).toEqual(config);
  // «Вернуть как в составе» после восстановления: имя из состава, сборка прежняя.
  const { compMarks: _taken, ...plain } = back.S;
  expect(wireNames(formConfig(WITH_REF, plain)!)).not.toContain(MARK);
});

it("название, которого нет в справочнике, меткой не становится (потеря остаётся видимой)", () => {
  const S = taken(WITH_REF);
  const config = formConfig(WITH_REF, S)!;
  const back = stateFromConfig({ ...WITH_REF, cableRecords: [] }, config, { ms: Infinity })!;
  expect(back.S.compMarks).toBeUndefined();
  expect(restoreLosses(formConfig({ ...WITH_REF, cableRecords: [] }, back.S), config as never).length).toBeGreaterThan(0);
});

it("в составе добавлена строка выше: марка остаётся у своего артикула, чужая позиция не переименована", () => {
  const S = taken(WITH_REF);
  const shifted: GenData = { ...WITH_REF, components: [{ id: "new", type: "Провод", name: "ПВВС 2x0,5", art: "ПВВС 2x0,5", qty: 1 }, ...WITH_REF.components] };
  const gen = makeGen(shifted, S);
  expect(gen.getCompById("r2")!.name).toBe(MARK);
  expect(gen.getCompById("new")!.name).toBe("ПВВС 2x0,5");
  expect(gen.getCompById("k2")!.name).toBe("НВ4 0,2 черный");
});
