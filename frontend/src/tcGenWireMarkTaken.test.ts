// @vitest-environment node
import { expect, it } from "vitest";
import { initState, makeGen, type Comp, type GenData } from "./tcGenLogic";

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
  const taken = makeGen(D, { ...S, compMarks: { w: "ParLan Patch U/UTP Cat5e PVC 4х2х0,60" } });
  const comp = taken.getCompById("w")!;
  expect(comp).toMatchObject({ art: "ParLan-4x2", name: "ParLan Patch U/UTP Cat5e PVC 4х2х0,60" });
  expect(taken.cableRecOf_(comp)?.od).toBe(5.6);
  expect(taken.cableSimilarOf_(comp)).toEqual([]);
  expect(D.components[0].name).toBe("ParLan Patch U/UTP Cat5e 4x2x0,60"); // состав расчёта не тронут
});
