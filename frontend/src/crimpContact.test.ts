// @vitest-environment node
import { expect, it } from "vitest";
import { contactMm2, contactWires, figureMark, heightText, marksByLine, markWord, normMark, sectionWithUnit, sharedContact, unbroken, unsaidWires, wiresTogether, withMark } from "./crimpContact";

const SUM = "по сумме сечений 1,04 мм² — подтвердить на пробных образцах", CALCULATED = "расчётная: вне диапазона производителя, от 22 AWG +10 % — подтвердить на пробных образцах";

it("провода контакта — по одному, как их назвал сервер; старая запись об одном проводе — он сам", () => {
  expect(contactWires("2×20 AWG")).toEqual(["20 AWG", "20 AWG"]);
  expect(contactWires("3×1,5 мм² (16 AWG)")).toEqual(["1,5 мм² (16 AWG)", "1,5 мм² (16 AWG)", "1,5 мм² (16 AWG)"]);
  expect(contactWires("12×20 AWG")).toHaveLength(12);
  expect(contactWires("22 AWG + 0,5 мм² (20 AWG)")).toEqual(["22 AWG", "0,5 мм² (20 AWG)"]);
  expect(contactWires("22 AWG + 2×20 AWG")).toEqual(["22 AWG", "20 AWG", "20 AWG"]);
  expect(contactWires("0,35 мм² (22 AWG по справочнику), 20 AWG вместе")).toEqual(["0,35 мм² (22 AWG по справочнику)", "20 AWG"]);
  for (const one of ["20 AWG", "0,35 мм² (22 AWG)", "0.75", "1,0", "1×20 AWG", "ПВВС 4x0,35", "ПуГВ 2х0,50", "6XV1830-0EH10", "2 провода"]) expect(contactWires(one)).toEqual([one]);
  // Как набирает человек: знак счёта любой, с пробелами и без; запятая в названии и цвет — часть провода.
  for (const pair of ["2×НВ4 0,5", "2× НВ4 0,5", "2 × НВ4 0,5", "2xНВ4 0,5", "2 x НВ4 0,5", "2х НВ4 0,5", "2 Х НВ4 0,5", "2*НВ4 0,5", "НВ4 0,5 + НВ4 0,5"]) expect(contactWires(pair)).toEqual(["НВ4 0,5", "НВ4 0,5"]);
  expect([contactWires("0,5+0,5 мм²"), contactWires("22+20 AWG"), contactWires("22 + 20 AWG"), contactWires("НВ4 0,5 красный + 2×НВ4 0,75")]).toEqual([
    ["0,5 мм²", "0,5 мм²"], ["22 AWG", "20 AWG"], ["22 AWG", "20 AWG"], ["НВ4 0,5 красный", "НВ4 0,75", "НВ4 0,75"]]);
  expect(contactWires("")).toEqual([]);
  expect(["2×20 AWG", "22 AWG + 20 AWG", "22 AWG, 20 AWG вместе", "20 AWG вместе", "20 AWG", ""].map(sharedContact)).toEqual([true, true, true, true, false, false]);
  expect(["2×20 AWG", "22 AWG, 20 AWG вместе", "20 AWG вместе", "20 AWG"].map(unsaidWires)).toEqual([false, true, true, false]);
});

it("сечение проводов контакта вместе — для манжеты наконечника; калибр и «кто с кем не сказано» — не сечение", () => {
  expect([contactMm2("2×0,75 мм² (18 AWG)"), contactMm2("0,5 мм² (20 AWG) + 1 мм² (18 AWG)"), contactMm2("1 мм² (18 AWG)"), contactMm2("0.75"), contactMm2("1,0"), contactMm2("2,5 мм2")]).toEqual([1.5, 1.5, 1, 0.75, 1, 2.5]);
  for (const none of ["18 AWG", "2×18 AWG", "0,5 мм² (20 AWG) + 18 AWG", "0,5 мм², 1 мм² вместе", "0,5 мм² вместе", "провод без сечения", ""]) expect(contactMm2(none)).toBeNull();
});

it("провода одного контакта — одним именем: «2×UL1007 20 AWG»; разные — общим именем с сечениями; провод один — своих слов нет", () => {
  expect(wiresTogether("UL1007 20 AWG", "2×20 AWG")).toBe("2×UL1007 20 AWG");
  expect(wiresTogether("НВ4 0.75 красный", "2×0,75 мм² (18 AWG)")).toBe("2×НВ4 0.75 красный");
  expect(wiresTogether("UL1007", "22 AWG + 20 AWG")).toBe("UL1007 22 AWG + 20 AWG");
  expect(wiresTogether("UL1007", "22 AWG, 20 AWG вместе")).toBe("UL1007 22 AWG, 20 AWG вместе");
  expect(wiresTogether("UL1007 20 AWG", "20 AWG вместе")).toBe("UL1007 20 AWG вместе");
  // Имя без сечения (общее у разных марок) — сечения рядом; провода без известного сечения — имя с их числом.
  expect(wiresTogether("2 провода", "2×20 AWG")).toBe("2 провода 2×20 AWG");
  expect(wiresTogether("UL1007 120 В", "2×20 AWG")).toBe("UL1007 120 В 2×20 AWG");
  expect(wiresTogether("ПВВС чёрный", "2×провод без сечения")).toBe("2×ПВВС чёрный");
  expect(wiresTogether("2 провода", "2×провод без сечения")).toBe("2 провода 2×провод без сечения");
  expect(wiresTogether("Провод 22 В", "22 AWG + 20 AWG")).toBe("Провод 22 В 22 AWG + 20 AWG"); // число в имени — не сечение обоих
  expect(wiresTogether("", "2×20 AWG")).toBe("2×20 AWG");
  for (const section of ["20 AWG", "0,35", ""]) expect(wiresTogether("UL1007 20 AWG", section)).toBe("");
});

it("единица — только у числа без неё", () => {
  expect(["0,5", "0,35 мм² (22 AWG)", "20 AWG", "2×20 AWG", "1,5 мм2", ""].map(sectionWithUnit)).toEqual(["0,5 мм²", "0,35 мм² (22 AWG)", "20 AWG", "2×20 AWG", "1,5 мм2", ""]);
});

it("пометка нормы не из таблицы производителя: число без неё и её слово; коротко на рисунке; своя норма — без слова", () => {
  expect(normMark(`1,30 мм (${SUM})`)).toEqual({ value: "1,30 мм", mark: "по сумме сечений" });
  expect(normMark(`0,99–1,10 мм (${CALCULATED})`)).toEqual({ value: "0,99–1,10 мм", mark: "расчётная" });
  for (const own of ["1,30 мм", "НВ4 (0,2 белый)", ""]) expect(normMark(own)).toEqual({ value: own, mark: "" });
  expect([SUM, CALCULATED, "по сечению, как у других контактов", "", "  "].map(figureMark)).toEqual(["по сумме", "расч.", "расч.", "", ""]);
  expect([SUM, CALCULATED, "по сечению, как у других", "", undefined].map(markWord)).toEqual(["по сумме сечений", "расчётная", "по сечению, как у других", "", ""]);
});

it("высота показывается со своей пометкой, без неё — только норма производителя", () => {
  expect([heightText("1,30", SUM), heightText("1,30", ""), heightText("1,30", null), heightText("1,30", " ")]).toEqual([`1,30 мм (${SUM})`, "1,30 мм", "1,30 мм", "1,30 мм"]);
  expect([withMark("≥ 60 Н", SUM), withMark("≥ 60 Н", undefined)]).toEqual([`≥ 60 Н (${SUM})`, "≥ 60 Н"]);
});

it("в узкой ячейке число не отрывается от своей единицы", () => {
  expect(unbroken("2×20 AWG — 1,30 мм (по сумме сечений 1,04 мм² — подтвердить)")).toBe("2×20\u00a0AWG — 1,30\u00a0мм (по сумме сечений 1,04\u00a0мм² — подтвердить)");
});

it("норма проверки с несколькими высотами: лист делит её на строки, и пометка идёт со своей высотой", () => {
  expect(marksByLine(`22 AWG: 0,90; 14 AWG: 1,43 мм (14 AWG — ${CALCULATED})`)).toBe(`22 AWG: 0,90 мм; 14 AWG: 1,43 мм (${CALCULATED})`);
  expect(marksByLine(`2×20 AWG: 1,30; 22 AWG: 0,90; 14 AWG: 1,43 мм (2×20 AWG — ${SUM}; 14 AWG — ${CALCULATED})`)).toBe(`2×20 AWG: 1,30 мм (${SUM}); 22 AWG: 0,90 мм; 14 AWG: 1,43 мм (${CALCULATED})`);
  expect(marksByLine(`2×20 AWG: 1,30 мм (2×20 AWG — ${SUM})`)).toBe(`2×20 AWG: 1,30 мм (${SUM})`); // высота одна из двух записей
  for (const same of [`1,30 мм (${SUM})`, `1,30 мм (2×20 AWG — ${SUM})`, `2×20 AWG: 1,30 мм (${SUM}); 20 AWG: 1,00 мм`, "22 AWG: 0,90; 20 AWG: 1,00 мм", "1,30 (А) / 1,00 (Б) мм (20 AWG — расчётная: от 22 AWG)",
    "Сторона А: 2 мм; Сторона Б: 3 мм (ГОСТ 1 — 2)", "± 1 мм", ""]) expect(marksByLine(same)).toBe(same);
});
