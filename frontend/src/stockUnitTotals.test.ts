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

it("nothing reserved — no line, as before", () => {
  expect(stockUnitTotalsText([{ unit: "м", reserved: "0", available: "10" }])).toBe("");
});
