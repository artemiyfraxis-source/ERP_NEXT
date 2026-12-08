import { describe, expect, it } from "vitest";
import { parseServerTime } from "./serverTime";

const at = (value: string) => parseServerTime(value)?.getTime();

describe("parseServerTime", () => {
  const moment = Date.parse("2026-12-08T09:00:00Z");
  it("наивная строка — московское время", () => {
    expect(at("2026-12-08T12:00:00")).toBe(moment);
    expect(at("2026-12-08 12:00:00")).toBe(moment);
    expect(at("2026-12-08T12:00")).toBe(moment);
  });
  it("микросекунды Python", () => {
    expect(at("2026-12-08T12:00:00.123456")).toBe(moment + 123);
    expect(at("2026-12-08 12:00:00.5")).toBe(moment + 500);
    expect(at("2026-12-08T09:00:00.123456Z")).toBe(moment + 123);
  });
  it("Z и смещение — как есть, пробел вместо T тоже", () => {
    expect(at("2026-12-08T09:00:00Z")).toBe(moment);
    expect(at("2026-12-08T12:00:00+03:00")).toBe(moment);
    expect(at("2026-12-08 12:00:00+03:00")).toBe(moment);
    expect(at("2026-12-08T10:00:00+01:00")).toBe(moment);
    expect(at("2026-12-08T10:00:00+0100")).toBe(moment);
  });
  it("смещение без минут", () => {
    expect(at("2026-12-08T12:00:00+03")).toBe(moment);
    expect(at("2026-12-08 04:00:00-05")).toBe(moment);
  });
  it("только дата — календарный день по местным часам", () => {
    const date = parseServerTime("2026-12-08")!;
    expect([date.getFullYear(), date.getMonth(), date.getDate()]).toEqual([2026, 11, 8]);
    expect(parseServerTime("2026-02-30")).toBeNull();
  });
  it("мусор — null", () => {
    for (const bad of ["", "   ", "вчера", "2026-13-01T10:00:00", "2026-12-08T25:00:00", "12:00", null, undefined]) {
      expect(parseServerTime(bad)).toBeNull();
    }
  });
});
