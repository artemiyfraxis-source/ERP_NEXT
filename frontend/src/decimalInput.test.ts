import { describe, expect, it } from "vitest";
import { isWholeNumber, parseDecimal } from "./decimalInput";

describe("parseDecimal", () => {
  it("принимает запятую, точку и пробелы", () => {
    expect(parseDecimal("12,5")).toBe(12.5);
    expect(parseDecimal("12.5")).toBe(12.5);
    expect(parseDecimal("1 000")).toBe(1000);
    expect(parseDecimal("1\u00a0000,5")).toBe(1000.5);
    expect(parseDecimal("-3")).toBe(-3);
  });
  it("пусто и мусор — null", () => {
    for (const bad of ["", "  ", "abc", "1,2,3", "1.2.3", "12,5кг", null, undefined]) expect(parseDecimal(bad)).toBeNull();
  });
  it("целое", () => {
    expect(isWholeNumber("5")).toBe(true);
    expect(isWholeNumber("5,0")).toBe(true);
    expect(isWholeNumber("5,5")).toBe(false);
    expect(isWholeNumber("")).toBe(false);
  });
});
