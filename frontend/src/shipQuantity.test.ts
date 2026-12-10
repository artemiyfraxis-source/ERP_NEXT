import { expect, it } from "vitest";
import { checkQuantity, plainDecimal } from "./shipQuantity";

it("отдаёт обычную десятичную строку из набранного, без экспоненты", () => {
  expect(plainDecimal("1 000,50")).toBe("1000.5");
  expect(plainDecimal("0,0000001")).toBe("0.0000001");
  expect(plainDecimal("123456789012345678901")).toBe("123456789012345678901");
  expect(plainDecimal(",5")).toBe("0.5");
  expect(plainDecimal("007,")).toBe("7");
  expect(plainDecimal("0")).toBe("0");
  expect(checkQuantity("0,0000001", { unit: "м" })).toEqual({ value: 1e-7, text: "0.0000001" });
  expect(checkQuantity("2,0", { unit: "шт" })).toEqual({ value: 2, text: "2" });
});
