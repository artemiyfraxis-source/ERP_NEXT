import { describe, expect, it } from "vitest";
import { CAP_FLOOR, CAP_READABLE, CELL_PAD, captionFloors, chunksOf, growCaps, headWidth, levelWidths, longestTexts, naturalWidths, typicalTexts, type Measure } from "./blockLayout";

/* «База данных» blocks (26.10.2026): widths from the data, one line per row, the widest texts give way first. */

const measure: Measure = (text) => text.length * 10;

describe("column widths of a list in blocks", () => {
  it("measures only the longest texts of a column", () => {
    expect(longestTexts(["a", "ccc", "", "bb", "dddd", "ccc"], 2)).toEqual(["dddd", "ccc"]);
  });

  it("sizes a column by its typical texts: a rare long name does not widen it for every row", () => {
    const values = [...Array.from({ length: 39 }, () => "SMA-female"), "SMA-female на корпус для RG-178/RG-316/RG-174"];
    expect(typicalTexts(values)).toEqual(["SMA-female"]);
    const natural = naturalWidths([
      { key: "type", title: "Тип", numeric: false, first: false, texts: values },
      { key: "article", title: "Артикул", numeric: false, first: true, texts: values },
    ], measure);
    expect(natural.get("type")).toBe(100 + CELL_PAD);
    expect(natural.get("article")).toBe(100 + CELL_PAD); // the rare long one is cut with «…», the whole on hover
  });

  it("lets a caption take two lines: the best split of its words", () => {
    expect(headWidth("Сечение", measure)).toBe(70);
    // «Наружный диаметр, мм» → «Наружный» / «диаметр, мм»
    expect(headWidth("Наружный диаметр, мм", measure)).toBe(110);
  });

  it("gives a column its widest text, never less than its caption, up to the cap", () => {
    const natural = naturalWidths([
      { key: "mark", title: "Марка", numeric: false, first: true, texts: ["МГТФ 0,12", "МГТФ 0,035"] },
      { key: "note", title: "Примечание", numeric: false, first: false, texts: ["x".repeat(80)] },
      { key: "awg", title: "AWG", numeric: true, first: false, texts: ["26", "32"] },
    ], measure);
    expect(natural.get("mark")).toBe(100 + CELL_PAD);
    expect(natural.get("note")).toBe(360 + CELL_PAD); // LEVEL_MAX: the rest is cut with «…»
    expect(natural.get("awg")).toBe(30 + 14 + CELL_PAD); // the caption (and its sort mark) is wider than «26»
  });

  it("keeps the natural widths when the list fits", () => {
    const natural = new Map([["a", 100], ["b", 200]]);
    const { widths, wide } = levelWidths(natural, new Set(), [{ keys: ["a", "b"], taken: 0 }], 1000);
    expect([...widths.values()]).toEqual([100, 200]);
    expect(wide).toEqual([null]);
  });

  it("cuts the widest text columns first, keeps short ones and numbers whole", () => {
    const natural = new Map([["short", 100], ["long", 400], ["longer", 600], ["num", 80]]);
    const { widths, wide } = levelWidths(natural, new Set(["num"]), [{ keys: ["short", "long", "longer", "num"], taken: 36 }], 1000);
    expect(widths.get("short")).toBe(100);
    expect(widths.get("num")).toBe(80);
    expect(widths.get("long")).toBe(widths.get("longer"));
    const total = 36 + [...widths.values()].reduce((sum, width) => sum + width, 0);
    expect(total).toBeLessThanOrEqual(1000);
    expect(total).toBeGreaterThan(990); // the room is used, not left empty
    expect(wide).toEqual([null]);
  });

  it("scrolls sideways only a list that cannot fit even with every text at the floor", () => {
    const natural = new Map(Array.from({ length: 20 }, (_, index) => [`c${index}`, 300] as [string, number]));
    const { widths, wide } = levelWidths(natural, new Set(), [{ keys: [...natural.keys()], taken: 0 }], 20 * CAP_FLOOR - 1);
    expect(widths.get("c0")).toBe(CAP_READABLE);
    expect(wide[0]).toBe(20 * CAP_READABLE);
  });

  it("never cuts a column below its caption's longest word", () => {
    const natural = new Map([["maker", 300], ["note", 300]]);
    const floors = captionFloors([
      { key: "maker", title: "Производители", numeric: false, first: false, texts: [] },
      { key: "note", title: "Примечание к строке", numeric: false, first: false, texts: [] },
    ], measure);
    expect(floors.get("maker")).toBe(130 + 14 + CELL_PAD);
    const { widths } = levelWidths(natural, new Set(), [{ keys: ["maker", "note"], taken: 0 }], 300, floors);
    expect(widths.get("maker")).toBe(168);
    expect(widths.get("note")).toBeLessThan(168);
  });

  it("levels blocks with their own columns to the narrowest fit", () => {
    const natural = new Map([["a", 300], ["b", 300], ["c", 300]]);
    const { widths, wide } = levelWidths(natural, new Set(), [{ keys: ["a", "b", "c"], taken: 0 }, { keys: ["a"], taken: 0 }], 600);
    expect(widths.get("a")).toBe(200);
    expect(wide).toEqual([null, null]);
  });

  it("splits a block into pieces of rows for the window", () => {
    expect(chunksOf([1, 2, 3, 4, 5], 2)).toEqual([[1, 2], [3, 4], [5]]);
    expect(chunksOf([], 2)).toEqual([]);
  });
});

describe("the slack of a list that fits (RD8: «таблица на всю ширину, запас — текстовым колонкам»)", () => {
  it("gives the text columns room up to their longest text first, then the rest in proportion; numbers keep their width", () => {
    const natural = new Map([["name", 200], ["note", 100], ["num", 60]]);
    const full = new Map([["name", 300], ["note", 100]]);
    const { widths, wide } = levelWidths(natural, new Set(["name", "num"]), [{ keys: ["name", "note", "num"], taken: 0 }], 1000, new Map(), full);
    expect(widths.get("num")).toBe(60);
    expect(widths.get("name")).toBeGreaterThanOrEqual(300); // the name cut at its typical width gets its whole text
    expect((widths.get("name") ?? 0) + (widths.get("note") ?? 0) + 60).toBeGreaterThan(990);
    expect((widths.get("name") ?? 0) + (widths.get("note") ?? 0) + 60).toBeLessThanOrEqual(1000);
    expect(wide).toEqual([null]);
  });

  it("leaves a list that has to be cut as it was", () => {
    const natural = new Map([["a", 600], ["b", 600]]);
    const plain = levelWidths(natural, new Set(), [{ keys: ["a", "b"], taken: 0 }], 900);
    const filled = levelWidths(natural, new Set(), [{ keys: ["a", "b"], taken: 0 }], 900, new Map(), new Map([["a", 800], ["b", 800]]));
    expect([...filled.widths]).toEqual([...plain.widths]);
  });
});

describe("the cap of a grow column", () => {
  it("longest text plus a margin while the table has room to spare", () => {
    expect(growCaps(900, 2500, [{ key: "name", natural: 409.2 }])).toEqual({ name: 434 });
    expect(growCaps(900, 2500, [{ key: "name", natural: 410 }, { key: "note", natural: 90 }])).toEqual({ name: 434, note: 114 });
  });

  it("no cap when the capped table would not fit: the column takes what is left, as before", () => {
    expect(growCaps(1700, 1056, [{ key: "name", natural: 1200 }])).toBeNull();
    expect(growCaps(1034, 1056, [{ key: "name", natural: 400 }])).toBeNull(); // the margin does not fit
    expect(growCaps(1032, 1056, [{ key: "name", natural: 400 }])).toEqual({ name: 424 });
  });

  it("a window as wide as its table stands still: a capped table that fills its box exactly keeps its caps", () => {
    const columns = [{ key: "name", natural: 97 }];
    const uncapped = 1197 - 97 + 264; // the column at its 240 px minimum: the window was that wide
    const caps = growCaps(1197, uncapped, columns)!;
    const narrowed = Math.round(1197 - 97 + caps.name);
    expect(growCaps(1197, narrowed, columns)).toEqual(caps);
    expect(growCaps(1197.6, narrowed, columns)).not.toBeNull(); // rounding
    // a text longer than the minimum: the window holds the text without the margin — no caps, and it stays so
    expect(growCaps(1500, 1500, [{ key: "name", natural: 400 }])).toBeNull();
  });

  it("a dragged column keeps exactly the user's width", () => {
    expect(growCaps(900, 2500, [{ key: "name", natural: 324, dragged: true }])).toEqual({ name: 324 });
  });

  it("nothing to measure — no cap", () => {
    expect(growCaps(0, 0, [{ key: "name", natural: 0 }])).toBeNull();
    expect(growCaps(900, 2500, [])).toBeNull();
  });
});
