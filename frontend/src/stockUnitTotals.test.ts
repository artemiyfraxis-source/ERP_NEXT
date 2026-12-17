import { expect, it } from "vitest";
import { stockUnitTotalsText } from "./stockUnitTotals";

const plain = (text: string) => text.replace(/[\u00a0\u202f]/g, " ");

it("metres, pieces and packs are summed apart, metres first, numbers in Russian format (walk 09.12)", () => {
  const text = stockUnitTotalsText([
    { unit: "шт", reserved: "80", available: "300" },
    { unit: "М.", reserved: "0", available: "5200" },
    { unit: "м", reserved: "0", available: "0.5" },
    { unit: "Шт.", reserved: "0", available: "180" },
    { unit: "уп", reserved: "0", available: "16" },
  ]);
  expect(plain(text)).toBe("в резерве 80 шт · свободно 5 200,5 м, 480 шт, 16 уп");
});

it("nothing reserved — «свободно» alone, per unit", () => {
  expect(plain(stockUnitTotalsText([{ unit: "м", reserved: "0", available: "10" }]))).toBe("свободно 10 м");
  expect(plain(stockUnitTotalsText([
    { unit: "шт", reserved: "0", available: "400" }, { unit: "уп", reserved: "0", available: "24" },
  ]))).toBe("свободно 400 шт, 24 уп");
});

it("no rows — no line", () => {
  expect(stockUnitTotalsText([])).toBe("");
});
