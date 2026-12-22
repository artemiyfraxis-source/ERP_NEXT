import { describe, expect, it } from "vitest";
import { mates, parseFace, parseFaces, placeFixed, placeLink, schemeColumns, turnable } from "./vnaStandDraw";

const ff = parseFaces("3,5 мм розетка – 3,5 мм розетка")!, mf = parseFaces("SMA вилка – SMA розетка")!;
const plane = parseFace("3,5 мм вилка");

it("reads the ends from the server's text or its two faces; an unreadable one is not guessed", () => {
  expect(parseFaces("SMA вилка – N вилка, 0,6 м")).toEqual([{ series: "SMA", male: true, angled: false }, { series: "N", male: true, angled: false }]);
  expect(parseFaces("что угодно", ["3,5 мм вилка", "SMA розетка угловая 90°"])).toEqual([{ series: "3,5 мм", male: true, angled: false }, { series: "SMA", male: false, angled: true }]);
  expect(parseFaces("Переход СИ.041")).toBeNull();
  expect(parseFaces(undefined)).toBeNull();
});

it("3,5 мм and SMA mate, the same gender or another series does not", () => {
  expect(mates(parseFace("3,5 мм розетка"), parseFace("SMA вилка"))).toBe(true);
  expect(mates(parseFace("SMA вилка"), parseFace("SMA вилка"))).toBe(false);
  expect(mates(parseFace("N розетка"), parseFace("SMA вилка"))).toBe(false);
  expect(mates(null, parseFace("SMA вилка"))).toBe(false);
});

it("an adapter with different ends stands the only way it mates, whatever was declared; equal ends — as declared", () => {
  const first = placeLink(ff, plane, 1, false);
  expect([first.side, first.outer?.male]).toEqual([1, false]);
  expect(placeLink(ff, plane, 1, true).side).toBe(2);
  expect(placeLink(ff, plane, 2, false).side).toBe(2);   // port 2 meets side 2
  expect([placeLink(mf, first.outer, 1, false).side, placeLink(mf, first.outer, 1, true).side]).toEqual([1, 1]);   // вилка into the розетка
  expect(placeLink(mf, plane, 1, false).side).toBe(2);
  expect(placeLink(null, plane, 1, true)).toEqual({ inner: null, outer: null, side: 2 });
  expect([turnable(ff), turnable(mf), turnable(null)]).toEqual([true, false, true]);
});

it("the port cable and the permanent adapter are turned to one another: N to the VNA, the free 3,5 мм end is the plane", () => {
  const { cable, adapter } = placeFixed(parseFaces("SMA вилка – N вилка"), parseFaces("3,5 мм вилка – 3,5 мм розетка"));
  expect([cable.inner?.series, cable.outer?.series, adapter.inner?.male, adapter.outer?.male]).toEqual(["N", "SMA", false, true]);
  expect(placeFixed(parseFaces("SMA вилка – N вилка"), null).cable.outer?.series).toBe("SMA");   // no permanent adapter
  expect(placeFixed(null, null).cable.inner).toBeNull();
});

describe("columns", () => {
  const laptop = 979, wide = 1850;   // the stand's inner width at 1366 and at 2560
  it.each([[laptop, 13, 1, 1, 22], [laptop, 13, 2, 2, 22], [laptop, 13, 3, 3, 22], [laptop, 13, 3, 0, 22], [wide, 16, 3, 3, 39], [1399, 14, 3, 3, 29]])("fits %i px at %i px text with %i and %i links", (width, row, one, two, nut) => {
    const columns = schemeColumns(width, row, one, two, nut);
    expect(columns.needs).toBeLessThanOrEqual(width);
    if (one + two) expect(columns.link).toBeGreaterThanOrEqual(98 * row / 13);
  });
  it("folds the calibrated part first, the more links the more", () => {
    expect([schemeColumns(laptop, 13, 1, 1).fold, schemeColumns(laptop, 13, 2, 2).fold, schemeColumns(laptop, 13, 3, 3).fold]).toEqual([0, 1, 2]);
    expect(schemeColumns(wide, 16, 2, 2, 39).fold).toBe(0);
    expect(schemeColumns(0, 13, 3, 3).fold).toBe(0);   // not laid out yet
    // пара на ноутбуке: обе клавиши «+ На порт N» целиком — уступает кабель внутри калибровки
    expect([schemeColumns(laptop, 13, 1, 1, 22, true).fold, schemeColumns(laptop, 13, 1, 1, 22, true).item]).toEqual([1, 188]);
  });
});

it("the registry writes «3.5mm», the screen «3,5 мм»; 2,92 мм mates with SMA too", () => {
  expect(parseFace("3.5mm вилка")).toEqual({ series: "3,5 мм", male: true, angled: false });
  expect(mates(parseFace("2.92mm розетка"), parseFace("SMA вилка"))).toBe(true);
  expect(parseFace("RP-SMA вилка")?.series).toBe("RP-SMA");
});
