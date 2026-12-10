import { describe, expect, it } from "vitest";
import { filledEnough, stockInView, wideOrder, type ColumnKey } from "./WarehouseColumns";

/* Product walk 08.12.2026, lane ST-3 (STK-20): the stock table on a 16" screen. */

describe("the lot's key columns stay in the first screen", () => {
  it("ГРН, «Свободно» and the place never stand right of the name", () => {
    const order: ColumnKey[] = ["type", "article", "name", "grn", "reserved", "available", "place", "warehouse"];
    expect(stockInView(order)).toEqual(["type", "article", "grn", "available", "place", "name", "reserved", "warehouse"]);
  });

  it("a table widened by optional columns puts its own columns first, the optional ones after them", () => {
    // The production layout of 08.12: four optional columns before the name pushed ГРН to 1891 px.
    const shown: ColumnKey[] = ["type", "maker", "article", "maker_article", "supplier_article", "available", "place", "grn", "name", "upd_name", "reserved", "invoice_number"];
    expect(wideOrder(shown)).toEqual(["type", "article", "available", "place", "grn", "name", "reserved", "maker", "maker_article", "supplier_article", "upd_name", "invoice_number"]);
  });

  it("a table without a widening column keeps the person's order", () => {
    const shown: ColumnKey[] = ["maker", "grn", "available", "place", "name", "warehouse"];
    expect(wideOrder(shown)).toBe(shown);
  });
});

describe("a column filled in under 5 % of the lots is not a column (owner 23.10)", () => {
  it.each([
    ["maker_article", 3, 100, false],
    ["maker_article", 5, 100, true],
    ["invoice_number", 7, 100, true],
    ["maker_article", 0, 100, false],
    // A short list (a search, a small stock): any value counts.
    ["maker_article", 1, 19, true],
    // The required ones always show.
    ["place", 0, 100, true],
    ["name", 0, 100, true],
  ] as Array<[ColumnKey, number, number, boolean]>)("%s filled %i of %i → %s", (key, filled, total, shown) => {
    expect(filledEnough(key, filled, total)).toBe(shown);
  });
});
