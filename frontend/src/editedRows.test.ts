import { expect, it } from "vitest";
import type { TechOperationRecord } from "./api";
import { articleOf, editNeeds, rowsRead } from "./editedRows";

const row = (id: string, tab: string, fields: Record<string, string>, more: object = {}) => ({ id, tab, display_text: id, source_sheet: "", fields, ...more }) as TechOperationRecord;
const REEL = "Артикул\n контакта (REEL)";
const BAG = "Артикул\n контакта (BAG)";

it("the article a row is read by: the reel one, else the bag one; none — none", () => {
  expect(articleOf(row("1", "ter", { [REEL]: " SEH-1 ", [BAG]: "BEH-1" }))).toBe("SEH-1");
  expect(articleOf(row("1", "ter", { [REEL]: "—", [BAG]: "BEH-1" }))).toBe("BEH-1");
  expect(articleOf(row("1", "coax", { Артикул: "S-1" }))).toBe("S-1");
  expect(articleOf(row("1", "ter", { [REEL]: "" }))).toBe("");
});

it("what a saved cell leaves to read: nothing, the rows of the article, or the whole list", () => {
  const ter = row("1", "ter", { [REEL]: "SEH-1" });
  const lug = row("1", "lug", { [REEL]: "НКИ" });
  const coax = row("1", "coax", { Артикул: "S-1" });
  const mat = row("1", "mat", { Наименование: "Припой" });
  expect(editNeeds("ter", ter, ter, ["Длина зачистки, мм", "Высота обжима проводника , мм"])).toEqual(["SEH-1"]);
  for (const field of ["Производитель", "Series", "Product Name", "terComponent", "Комплектующая", REEL, BAG, "terSeries", "terArticle"]) expect(editNeeds("ter", ter, ter, [field]), field).toEqual([""]);
  expect(editNeeds("lug", lug, lug, ["Производитель"])).toEqual(["НКИ"]);
  expect(editNeeds("coax", coax, coax, ["Ссылка", "Примечание"])).toEqual([]);
  expect(editNeeds("coax", coax, coax, ["Ссылка", "Тип пина"])).toEqual(["S-1"]);
  expect(editNeeds("coax", coax, coax, ["Артикул"])).toEqual([""]);
  expect(editNeeds("coax", coax, coax, ["Провод"])).toEqual(["S-1"]);
  expect(editNeeds("mat", mat, mat, ["Поставщик"])).toEqual([]);
  // moved to another table by the edit; a row with no article; no answer
  expect(editNeeds("mat", mat, { ...mat, tab: "cov" }, ["Группа"])).toEqual([""]);
  expect(editNeeds("ter", row("1", "ter", { [REEL]: "" }), row("1", "ter", { [REEL]: "" }), ["Длина зачистки, мм"])).toEqual([""]);
  expect(editNeeds("ter", ter, undefined, ["Длина зачистки, мм"])).toEqual([""]);
});

it("the rows read apart take their places with the group they stood in; an article that found none of its rows — the list", () => {
  const rows = [row("1", "ter", { [REEL]: "SEH-1" }, { group: "JST EH", group_order: 3, card: { strip: "2" } }), row("2", "ter", { [REEL]: "SEH-2" }, { group: "JST EH", group_order: 3 })];
  const fresh = row("1", "ter", { [REEL]: "SEH-1" }, { card: { strip: "3" } });
  expect(rowsRead(rows, [fresh, row("9", "ter", { [REEL]: "SEH-1-X" })], ["SEH-1"])).toEqual([{ ...fresh, group: "JST EH", group_order: 3 }, rows[1]]);
  expect(rowsRead(rows, [row("9", "ter", { [REEL]: "SEH-1-X" })], ["SEH-1"])).toBeNull();
  expect(rowsRead(rows, [], [""])).toBeNull();
});
