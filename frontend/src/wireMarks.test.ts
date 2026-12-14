// @vitest-environment node
import { describe, expect, it } from "vitest";
import cases from "../../backend/tests/techcards/fixtures/wire-mark-cases.json";
import { cableKey, markWords, pickWireRow, splitColour, WireMarks } from "./wireMarks";

// Общие случаи с backend/tests/techcards/test_wire_mark_cases.py: правило марки одно для ЭТК и генератора.
describe("правило марки провода (общие случаи с wire_marks.py)", () => {
  it.each(cases.words)("слова: $text", ({ text, words }) => {
    expect(markWords(text)).toEqual(words);
  });
  it.each(cases.split)("цвет в конце: $label", ({ label, mark, colour }) => {
    expect(splitColour(label)).toEqual([mark, colour]);
  });
  it.each(cases.finds.map((item) => [`${item.name} / ${item.rows.length} строк`, item] as const))("поиск: %s", (_title, item) => {
    const rows = item.rows.map((row) => ({ mark: row.mark, color: row.color }));
    const found = WireMarks.ofRows(rows).find(item.name);
    const marks = new Map(rows.map((row) => [cableKey(row.mark), row.mark]));
    expect(found.key ? marks.get(found.key) : "").toBe(item.match);
    expect([found.colour, found.similar]).toEqual([item.colour, item.similar]);
    if (found.key) {
      const same = rows.filter((row) => cableKey(row.mark) === found.key);
      expect(pickWireRow(same, found.colour)?.color ?? "").toBe(item.rowColor);
    }
  });
});
