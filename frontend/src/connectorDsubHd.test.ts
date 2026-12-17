import { describe, expect, it } from "vitest";
import { connectorFace, type ConnectorHousing, type FaceHit } from "./connectorArt";
import { pinConns } from "./tcGenPinTable";
import type { GenState } from "./tcGenLogic";

/* D-Sub HD 78 (DS1035-78M / DHS-78M), как его отдаёт backend (connector_housings.dsub_grid): 4 ряда 20/19/20/19 на сетке в пол-шага,
 * со стороны пайки вилки (M) контакт 1 вверху справа. */
const SIZES = [20, 19, 20, 19];
function grid(male: boolean): number[][] {
  let pin = 0;
  const rows = SIZES.map((size, r) => { const row = new Array<number>(39).fill(0); for (let i = 0; i < size; i++) row[i * 2 + (r % 2)] = ++pin; return row; });
  return male ? rows.map((row) => [...row].reverse()) : rows;
}
const hd = (male: boolean): ConnectorHousing => ({ art: male ? "DS1035-78M" : "DS1035-78F", family: "dsub-hd", title: "D-Sub HD (78 конт.)", pitch: 2.41, row_pitch: 2.05,
  rows: 4, cols: 39, n: 78, kind: "dsub", color: "#c9ccd0", latch: "none", cavity: "square", labels: null, male, grid: grid(male), round: null, conf: "medium" });
const dsub9: ConnectorHousing = { art: "DS1033-09F", family: "dsub", title: "D-Sub", pitch: 2.77, rows: 2, cols: 9, n: 9, kind: "dsub", color: "#c9ccd0", latch: "none", cavity: "square",
  labels: null, male: false, grid: [[1, 0, 2, 0, 3, 0, 4, 0, 5], [0, 6, 0, 7, 0, 8, 0, 9, 0]], round: null };

function hits(hs: ConnectorHousing, s = 20) {
  const got: FaceHit[] = [];
  const box = connectorFace(hs, 0, 0, s, null, got);
  return { box, got, byPin: new Map(got.map((h) => [h.pin, h])) };
}

describe("D-Sub HD 78: рисунок контактов", () => {
  it("рисует 78 контактов в четыре ряда по шагу рядов 2,05 мм, ряды через пол-шага", () => {
    const { got, byPin, box } = hits(hd(false));
    expect(got.length).toBe(78);
    const k = 20 / 2.41, rowStep = 2.05 * k;
    const ys = [...new Set(got.map((h) => Math.round(h.y * 100)))].sort((a, b) => a - b).map((y) => y / 100);
    expect(ys.length).toBe(4);
    ys.slice(1).forEach((y, i) => expect(y - ys[i]).toBeCloseTo(rowStep, 1));
    // Первый и последний контакт каждого ряда (розетка, вид со стороны пайки): слева направо 1–20, 21–39, 40–59, 60–78.
    [[1, 20], [21, 39], [40, 59], [60, 78]].forEach(([first, last], row) => {
      expect(byPin.get(first)!.y).toBeCloseTo(ys[row], 1);
      expect(byPin.get(last)!.y).toBeCloseTo(ys[row], 1);
      expect(byPin.get(first)!.x).toBeLessThan(byPin.get(last)!.x);
    });
    // Короткие ряды сдвинуты на пол-шага (1,205 мм), шаг контактов 2,41 мм.
    expect(byPin.get(21)!.x - byPin.get(1)!.x).toBeCloseTo(k * 1.205, 1);
    expect(byPin.get(2)!.x - byPin.get(1)!.x).toBeCloseTo(k * 2.41, 1);
    expect(box.h).toBeGreaterThan(4 * rowStep);
    expect(box.h).toBeLessThan(box.w / 4);
  });

  it("у вилки со стороны пайки всё зеркально: контакт 1 вверху справа, 20 вверху слева", () => {
    const { byPin } = hits(hd(true));
    expect(byPin.get(1)!.x).toBeGreaterThan(byPin.get(20)!.x);
    expect(byPin.get(1)!.y).toBeLessThan(byPin.get(60)!.y);
    expect(byPin.get(60)!.x).toBeGreaterThan(byPin.get(78)!.x);
    // Широкий ряд крайний справа: 1 правее 21 и 60.
    expect(byPin.get(1)!.x).toBeGreaterThan(byPin.get(21)!.x);
  });

  it("двухрядный D-Sub рисуется как раньше: шаг рядов равен шагу контактов", () => {
    const { got } = hits(dsub9);
    const ys = [...new Set(got.map((h) => Math.round(h.y * 100)))].sort((a, b) => a - b);
    expect(got.length).toBe(9);
    expect((ys[1] - ys[0]) / 100).toBeCloseTo(20, 1);
  });
});

describe("D-Sub HD 78: карта без разъёма в базе не меняется сама", () => {
  const end = { id: "a1", key: "А1", side: "A" as const, conn: "DHS-78M", wires: [{ pins: [1] }] } as never;
  const S = (pinCount: string) => ({ endpoints: [{ id: "a1", label: "X1", pinCount }] }) as unknown as GenState;
  it("число контактов, заданное технологом, главнее базы; без него по названию те же 78", () => {
    const [own] = pinConns([end], S("50"), { a1: 78 });
    expect([own.count, own.countFrom]).toEqual([50, "own"]);
    const [byName] = pinConns([end], S(""), {});
    expect([byName.count, byName.countFrom]).toEqual([78, "name"]);
  });
});
