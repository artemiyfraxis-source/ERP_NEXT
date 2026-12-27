import { describe, expect, it } from "vitest";
import { numberProblems, withPlainMinus } from "./cableNumbers";

/* Одна таблица случаев с сервером (backend/tests/references/test_cable_number_cases.py): что окно принимает, то принимает
   и сервер, и отказ сказан теми же словами. */
type Cases = {
  fields: Record<string, { expected: string; ok: string[]; stored?: Record<string, string>; refused: string[] }>;
  diameters: { fields: string[]; ok: string[]; refused: string[] };
};
const cases = Object.values(import.meta.glob("../../backend/tests/references/fixtures/cable-number-cases.json", { eager: true, import: "default" }))[0] as Cases;
/** Как окно сохраняет: минус даташита заменён до проверки. */
const saved = (field: string, value: string) => numberProblems(withPlainMinus([{ field, value, old: "" }], {})[0]);

describe("числовые ячейки кабеля — общая таблица с сервером", () => {
  it("таблица прочитана", () => {
    expect(Object.keys(cases.fields).length).toBeGreaterThan(10);
  });

  it.each(Object.entries(cases.fields))("«%s»: годное принимается, остальное отказывается словами сервера", (field, rule) => {
    for (const value of rule.ok) expect(saved(field, value), value).toEqual([]);
    for (const [typed, stored] of Object.entries(rule.stored ?? {})) expect(withPlainMinus([{ field, value: typed }], {})[0][0].value, typed).toBe(stored);
    for (const value of rule.refused) expect(saved(field, value), value).toEqual([`${field}: ${rule.expected}, а не «${value.trim()}»`]);
  });

  it.each(cases.diameters.fields)("%s: число не меньше нуля", (field) => {
    for (const value of cases.diameters.ok) expect(saved(field, value), value).toEqual([]);
    for (const value of cases.diameters.refused) expect(saved(field, value), value).toHaveLength(1);
  });
});
