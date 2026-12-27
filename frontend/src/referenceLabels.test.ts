import { expect, it } from "vitest";
import { cleanHeader, fieldTitle, fileTitle, headerLabel, terFieldHint, valueLabel } from "./referenceLabels";

it("L+ / L− of a terminal say what they measure: the wire end in the housing, not the contact length", () => {
  expect(terFieldHint("terLPlus")).toBe("L+ — глубина конца жилы от торца корпуса со стороны провода");
  expect(terFieldHint("L+")).toBe(terFieldHint("terLPlus"));
  expect(terFieldHint("L-")).toBe("L− — от конца жилы до стыковочного торца");
  expect(terFieldHint("terLMinus")).toBe(terFieldHint("L-"));
  expect(terFieldHint("Шаг разьема")).toBeUndefined();
});

it("cleans sheet headers: no line breaks, no space before a comma", () => {
  expect(cleanHeader("Шаг\nразьема")).toBe("Шаг разьема");
  expect(cleanHeader("Высота обжима проводника , мм")).toBe("Высота обжима проводника, мм");
});

it("БД-1: English words of the sheet headers become Russian", () => {
  expect(headerLabel("Product Name")).toBe("Наименование");
  expect(headerLabel("Series")).toBe("Серия");
  expect(headerLabel("Артикул\n контакта (REEL)")).toBe("Артикул контакта (катушка)");
  expect(headerLabel("Артикул\n контакта (BAG)")).toBe("Артикул контакта (пакет)");
  expect(headerLabel("Усилие обрыва контакта, N")).toBe("Усилие обрыва контакта, Н");
  expect(headerLabel("Ссылка на DATASHEET на сайте производителя")).toBe("Даташит на сайте производителя");
  expect(headerLabel("Ссылка на datasheet")).toBe("Ссылка на даташит");
  expect(headerLabel("Максисмальная сила тока, А")).toBe("Макс. ток, А");
  expect(headerLabel("Шаг\nразьема")).toBe("Шаг разъёма, мм");
  expect(headerLabel("Высота обжима проводника , мм")).toBe("Высота обжима проводника, мм");
  expect(headerLabel("Наменование")).toBe("Наименование");
});

it("БД-1/БД-5: contact sex and site names are shown the shop's way", () => {
  expect(valueLabel("Тип\n контакта", "Female")).toBe("гнездо");
  expect(valueLabel("Тип контакта", "Female (Socket)")).toBe("гнездо");
  expect(valueLabel("Тип контакта", "Male (Pin)")).toBe("штырь");
  expect(valueLabel("Тип контакта", "Male")).toBe("штырь");
  expect(valueLabel("Тип контакта", "Male (tab)")).toBe("штырь (плоский)");
  expect(valueLabel("С зачисткой", "TRUE")).toBe("да");
  expect(valueLabel("ОТР", "false")).toBe("нет");
  expect(valueLabel("Производитель", "Female")).toBe("Female"); // только колонка «Тип контакта»
  expect(valueLabel("Расположение", "Цар")).toBe("ЦАР");
  expect(valueLabel("Расположение", "ЖУК")).toBe("ЖУК");
  expect(valueLabel("Расположение", "Стеллаж 3")).toBe("Стеллаж 3");
});

it("REF-W21: a section is «мм²» on the screen; the downloaded file's headers stay as the sheet writes them", () => {
  expect(headerLabel("Сечение, мм2")).toBe("Сечение, мм²");
  expect(headerLabel("От\n мм2")).toBe("От мм²");
  expect(fieldTitle("До мм2")).toBe("До мм²");
  expect(fileTitle("Сечение, мм2")).toBe("Сечение, мм2");
  expect(fileTitle("От\n мм2")).toBe("От мм2");
  expect(fileTitle("Шаг\nразьема")).toBe(fieldTitle("Шаг\nразьема"));
  expect(fileTitle("mm2From")).toBe("Сечение от, мм²");
});
