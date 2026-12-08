import { describe, expect, it } from "vitest";
import { parseServerTime } from "./serverTime";

describe("parseServerTime", () => {
  const moment = Date.parse("2026-12-08T09:00:00Z");
  it("наивная строка — московское время", () => {
    expect(parseServerTime("2026-12-08T12:00:00").getTime()).toBe(moment);
    expect(parseServerTime("2026-12-08 12:00:00.5").getTime()).toBe(moment + 500);
  });
  it("Z и смещение — как есть", () => {
    expect(parseServerTime("2026-12-08T09:00:00Z").getTime()).toBe(moment);
    expect(parseServerTime("2026-12-08T12:00:00+03:00").getTime()).toBe(moment);
    expect(parseServerTime("2026-12-08T10:00:00+01:00").getTime()).toBe(moment);
  });
  it("только дата — полночь по Москве", () => {
    expect(parseServerTime("2026-12-08").getTime()).toBe(Date.parse("2026-12-07T21:00:00Z"));
  });
});
