import { expect, it } from "vitest";
import { boundsText, inBounds, nominalOf, parseNorm, toleranceBounds } from "./setupTolerance";

// Mirrors backend/tests/workflows/test_press_setup_check.py (`press.bounds` / `press.nominal`), plus the dashes and slack.
it.each([
  ["2,50 ± 0,05", [2.45, 2.55]],
  ["1,10–1,20 мм", [1.1, 1.2]],
  ["1,10—1,20", [1.1, 1.2]],
  ["1,10-1,20", [1.1, 1.2]],
  ["1.10 - 1.20 мм", [1.1, 1.2]],
  ["2,50", null],
  ["0,5: 1,10; 0,75: 1,20", null],
  ["", null],
  // The server's `_NUMBER` has no sign and only «мм» is cut: what it cannot read, the screen does not judge either.
  ["-1,10–1,20", null],
  ["+2,50 ± 0,05", null],
  ["1,10–1,20 mm", null],
] as const)("toleranceBounds(%s) = %j, as the server's bounds", (text, expected) => {
  expect(toleranceBounds(text)).toEqual(expected);
});

it("one number is a nominal; with a given tolerance it gets bounds", () => {
  expect(nominalOf("2,50 мм")).toBe(2.5);
  expect(nominalOf("2,45–2,55")).toBeNull();
  expect(nominalOf("-2,50")).toBeNull();
  expect(toleranceBounds("1,15", 0.05)).toEqual([1.1, 1.2]);
});

it("bounds are inclusive with the server's 0,0005 slack", () => {
  expect(inBounds(2.55, 2.45, 2.55)).toBe(true);
  expect(inBounds(2.5505, 2.45, 2.55)).toBe(true);
  expect(inBounds(2.551, 2.45, 2.55)).toBe(false);
  expect(inBounds(2.4495, 2.45, 2.55)).toBe(true);
  expect(inBounds(2.449, 2.45, 2.55)).toBe(false);
});

it("a nominal with a separate ETK tolerance: «0…+5», «±0,2», «−0,5…+0,5»; a range or ± in the nominal itself", () => {
  expect(parseNorm("4855мм", "0…+5 мм")).toMatchObject({ nominal: 4855, min: 4855, max: 4860 });
  expect(parseNorm("9,7", "±0,4")).toMatchObject({ nominal: 9.7, min: 9.3, max: 10.1 });
  expect(parseNorm("100", "−0,5…+0,5")).toMatchObject({ min: 99.5, max: 100.5 });
  expect(parseNorm("2,45—2,55")).toMatchObject({ nominal: null, min: 2.45, max: 2.55 });
  expect(parseNorm("2,50 ± 0,05")).toMatchObject({ nominal: 2.5, min: 2.45, max: 2.55 });
  expect(parseNorm("6")).toMatchObject({ nominal: 6, min: null, max: null });
  expect(parseNorm("по чертежу")).toBeNull();
  expect(boundsText(parseNorm("4855", "0…+5")!)).toBe("4\u202f855–4\u202f860 мм");
});
