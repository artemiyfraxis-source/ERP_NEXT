import { expect, it } from "vitest";
import { positionKey, unitKey } from "./fulfillmentShared";

// The server groups a portion by article + name + `_unit_key(unit)` (fulfillment/domain.py `portion_group_key`); the screen
// must fold the same spellings, or one position splits into two groups with two norms.
it("unitKey folds the unit spellings the server folds", () => {
  expect(["шт", "Шт.", " ШТ ", "штука", "pcs", "шт.."].map(unitKey)).toEqual(["шт", "шт", "шт", "шт", "шт", "шт"]);
  expect(["м", "m", "М.", "метр", "метры"].map(unitKey)).toEqual(["м", "м", "м", "м", "м"]);
  expect(unitKey("кг")).toBe("кг");
  expect(unitKey(null)).toBe("");
});

it("positionKey: one position whatever the unit spelling, still apart by article, name and real unit", () => {
  const base = { article: "SHF-001T", name: "Контакт", unit: "шт" };
  expect(positionKey({ ...base, unit: "Шт." })).toBe(positionKey(base));
  expect(positionKey({ ...base, article: " shf-001t " })).toBe(positionKey(base));
  expect(positionKey({ ...base, unit: "м" })).not.toBe(positionKey(base));
  expect(positionKey({ ...base, name: "Гнездо" })).not.toBe(positionKey(base));
});
