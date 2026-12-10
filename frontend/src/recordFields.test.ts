import { expect, it } from "vitest";
import { clearedInCopy } from "./recordFields";

it("a copy leaves out what identifies the source or belongs to it, and keeps the type's own data", () => {
  for (const title of ["Артикул контакта (катушка)", "Артикул контакта (пакет)", "Артикул", "Артикул поставщика", "Поставщик", "Цена", "Дата цены", "Ссылка", "Аппликатор"]) {
    expect(clearedInCopy("ter", title, title), title).toBe(true);
  }
  expect(clearedInCopy("ter", "terApplicator", "Аппликатор")).toBe(true);
  expect(clearedInCopy("mat", "Наименование", "Наименование")).toBe(true);
  expect(clearedInCopy("ter", "terComponent", "Наименование")).toBe(false);
  expect(clearedInCopy("ter", "terDatasheet", "Ссылка на datasheet")).toBe(false);
  for (const title of ["Серия", "Группа", "Тип контакта", "Сечение, мм2"]) expect(clearedInCopy("mat", title, title), title).toBe(false);
});
