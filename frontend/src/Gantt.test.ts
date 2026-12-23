import { describe, expect, it } from "vitest";
import { dayOffset, mergeDayBars, shiftSpan } from "./Gantt";
import { parseServerTime } from "./serverTime";

describe("mergeDayBars", () => {
  it("draws one plaque per day over the whole day, keeps multi-day bars and absences", () => {
    const merged = mergeDayBars([
      { start: "2026-09-30T09:00:00", finish: "2026-09-30T10:30:00", tone: "done", text: "П-1 · КБ1", title: "этап 1" },
      { start: "2026-09-30T10:30:00", finish: "2026-09-30T13:00:00", tone: "late", text: "П-1 · КБ1", title: "этап 2" },
      { start: "2026-09-30T13:30:00", finish: "2026-09-30T15:00:00", text: "П-2 · КБ3", title: "этап 1" },
      { start: "2026-10-01T09:00:00", finish: "2026-10-02T12:00:00", text: "П-3 · КБ1" },
      { start: "2026-10-05", finish: "2026-10-07", tone: "absent", text: "Отпуск" },
      { start: "2026-10-06T09:00:00", finish: "2026-10-06T12:00:00", tone: "done", text: "П-4 · КБ2", title: "этап 3" },
    ]);
    expect(merged).toEqual([
      { start: "2026-10-01T09:00:00", finish: "2026-10-02T12:00:00", text: "П-3 · КБ1" },
      { start: "2026-10-05", finish: "2026-10-07", tone: "absent", text: "Отпуск" },
      { start: "2026-09-30", finish: "2026-10-01", tone: "late", text: "3 оп. · 5,5 ч · П-1 · КБ1, П-2 · КБ3", short: "3 оп. · 5,5 ч", title: "9:00–10:30 этап 1\n10:30–13:00 этап 2\n13:30–15:00 этап 1" },
      { start: "2026-10-06", finish: "2026-10-07", tone: "done", text: "П-4 · КБ2 · 3 ч", short: "3 ч", title: "9:00–12:00 этап 3" },
    ]);
  });
});

describe("шкала дня — смена из «Календаря цеха»", () => {
  // Смена после перевода календаря на часы Берлина: 07:00–15:30, перерыв 11:00–11:30.
  const shift = { weekdays: [0, 1, 2, 3, 4], start: "07:00", finish: "15:30", breaks: [["11:00", "11:30"]] as [string, string][], effective_hours: "7" };
  const x = (time: string, day = "2026-12-14", span: typeof shift | null = shift) => dayOffset(parseServerTime(`2026-12-14T${time}:00`)!, day, span);

  it("07:00 — начало колонки, 15:30 — конец; 07:00–09:00 — видимая полоса в 2 ч из 8,5", () => {
    expect(x("07:00")).toBe(0);
    expect(x("15:30")).toBe(1);
    expect(x("09:00") - x("07:00")).toBeCloseTo(2 / 8.5);
    expect(x("06:00")).toBe(0);
    expect(x("17:00")).toBe(1);
    expect(x("11:15", "2026-12-11")).toBeCloseTo(3 + 4.25 / 8.5);
  });
  it("перерыв — внутри шкалы, как в самой смене: полоса 11:00–11:30 имеет свою ширину", () => {
    expect(x("11:30") - x("11:00")).toBeCloseTo(0.5 / 8.5);
  });
  it("без календаря и с пустой сменой — смена по умолчанию", () => {
    expect(shiftSpan(shift)).toEqual({ from: 420, to: 930 });
    for (const none of [null, undefined, { start: "", finish: "" }, { start: "09:00", finish: "09:00" }]) expect(shiftSpan(none)).toEqual({ from: 540, to: 1050 });
    expect(x("09:00", "2026-12-14", null)).toBe(0);
  });
  it("в сутки перевода часов шкала та же: 07:00 и 15:30 цеха", () => {
    for (const day of ["2027-03-28", "2027-10-31"]) {
      expect(dayOffset(parseServerTime(`${day}T07:00:00`)!, day, shift)).toBe(0);
      expect(dayOffset(parseServerTime(`${day}T11:15:00`)!, day, shift)).toBeCloseTo(0.5);
      expect(dayOffset(parseServerTime(`${day}T15:30:00`)!, day, shift)).toBe(1);
    }
  });
});
