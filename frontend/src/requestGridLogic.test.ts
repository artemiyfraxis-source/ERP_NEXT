import { describe, expect, it } from "vitest";
import {
  GRID_LIMIT,
  TEMPLATE_HEADERS,
  applyPaste,
  emptyCommon,
  emptyDraft,
  hasHeaderRow,
  isBlankRow,
  parseExcelTsv,
  priceProblem,
  ruDate,
  ruNumber,
  ruNumberText,
  ruPrice,
  splitClipboard,
  yesNo,
  payloadOf,
  positionsWord,
  submitLabel,
  validateRow,
} from "./requestGridLogic";

const seed = { ...emptyCommon(), delivery_point: "Москва", purpose: "RND" };

describe("requestGridLogic", () => {
  it("declines positions and the send button by number", () => {
    expect([1, 2, 5, 11, 21, 100].map(positionsWord)).toEqual(["1 позиция", "2 позиции", "5 позиций", "11 позиций", "21 позиция", "100 позиций"]);
    expect([1, 3, 12, 21, 100].map(submitLabel)).toEqual([
      "Оформить 1 позицию", "Оформить 3 позиции", "Оформить 12 позиций", "Оформить 21 позицию", "Оформить 100 позиций",
    ]);
  });

  it("tells a block with a header row from a plain block", () => {
    expect(hasHeaderRow("Наименование\tКол-во\nA\t1")).toBe(true);
    expect(hasHeaderRow("Разъём\tКомплектующие\nКабель\tКомплектующие")).toBe(false);
  });

  it("pastes a plain block from the focused cell, keeps what an empty pasted cell leaves, reads dates", () => {
    const start = [{ ...emptyDraft(seed), name: "Старое", unit: "м" }];
    const result = applyPaste(start, 0, "quantity", "5,5\t\tОП\tДа\t05.11.2026\n7", emptyDraft(seed));
    expect("error" in result).toBe(false);
    if ("error" in result) return;
    expect(result.positions).toHaveLength(2);
    expect(result.positions[0]).toMatchObject({ name: "Старое", quantity: "5.5", unit: "м", category: "ОП", quality_document: "Да", planned_date: "2026-11-05" });
    expect(result.positions[1]).toMatchObject({ quantity: "7", delivery_point: "Москва" });
  });

  it("a block with headers goes after the filled rows and reuses blank ones", () => {
    const filled = { ...emptyDraft(seed), name: "Есть" };
    const result = applyPaste([filled, emptyDraft(seed)], 1, "name", "Наименование\tКоличество\tЦвет\nНовая\t3\tкрасный", emptyDraft(seed));
    if ("error" in result) throw new Error(result.error);
    expect(result.positions.map((item) => item.name)).toEqual(["Есть", "Новая"]);
    expect(result.positions[1].quantity).toBe("3");
    expect(result.unknown).toEqual(["Цвет"]);
  });

  it("never grows past the 100-position limit", () => {
    const text = Array.from({ length: 130 }, (_, i) => `П${i}`).join("\n");
    const result = applyPaste([emptyDraft(seed)], 0, "name", text, emptyDraft(seed));
    if ("error" in result) throw new Error(result.error);
    expect(result.positions).toHaveLength(GRID_LIMIT);
    expect(result.dropped).toBe(30);
  });

  it("validates cell by cell and skips blank rows", () => {
    expect(isBlankRow(emptyDraft(seed))).toBe(true);
    const bad = { ...emptyDraft(seed), name: "X", quantity: "0", unit: "", category: "Левая", price: "abc", planned_date: "", quality_document: "", item_type: "", delivery_point: "", procurement_deadline: "" };
    // тип, док. качества, точка и даты не обязательны: пустые добирает сервер
    expect(Object.keys(validateRow(bad, ["Общепром", "ИП", "ОП"])).sort()).toEqual(["category", "price", "quantity", "unit"]);
    const ok = { ...emptyDraft(seed), name: "X", planned_date: "2026-11-05" };
    expect(validateRow(ok, ["Общепром"])).toEqual({});
  });

  it("payload drops empty fields and normalizes decimal commas", () => {
    expect(payloadOf({ ...emptyDraft(seed), name: "X", quantity: "1,5", price: "" })).toMatchObject({ name: "X", quantity: "1.5" });
    expect(payloadOf({ ...emptyDraft(seed), name: "X" })).not.toHaveProperty("price");
  });

  it("reads numbers the Russian way and keeps the digits as written", () => {
    expect(["120,50", "1 200,50", "1\u00a0200,50", "1\u202f000,5", "2.5", "120.50", "1.200,50", "1,200.50", "007", "5.", ".5"].map(ruNumber))
      .toEqual(["120.50", "1200.50", "1200.50", "1000.5", "2.5", "120.50", "1200.50", "1200.50", "007", "5.", ".5"]);
    expect(["", "abc", "-5", "1,2,3", "1.2.3", "1e3", "2,5м"].map(ruNumber)).toEqual([null, null, null, null, null, null, null]);
    expect(["1 200,50 ₽", "120 руб.", "₽99", "120р."].map(ruPrice)).toEqual(["1200.50", "120", "99", "120"]);
    expect(ruPrice("12 $")).toBeNull();
    expect(priceProblem("12 $")).toBe("«12 $» — нужна цена в рублях, например 120,50");
    expect(priceProblem("дорого")).toBe("«дорого» — не число, например 120,50");
    expect(priceProblem("120,50")).toBeNull();
    expect(["1200.5", "1000000", "12,5", "abc"].map((value) => ruNumberText(value))).toEqual(["1\u202f200,5", "1\u202f000\u202f000", "12,5", "abc"]);
  });

  it("reads dates and yes/no from a sheet; what does not read is null", () => {
    expect(["31.12.2026", "1.2.27", "31/12/2026", "2026-12-31", "31.12.2026 0:00:00", "46387"].map(ruDate))
      .toEqual(["2026-12-31", "2027-02-01", "2026-12-31", "2026-12-31", "2026-12-31", "2026-12-31"]);
    expect(["31.02.2026", "завтра", "12.2026"].map(ruDate)).toEqual([null, null, null]);
    expect(["да", "ДА", "+", "нет", "-", "", "может"].map(yesNo)).toEqual(["Да", "Да", "Да", "Нет", "Нет", "", null]);
  });

  it("splits the clipboard like Excel writes it: quoted cells, CRLF, trailing empty lines", () => {
    expect(splitClipboard("a\tb\r\n\"x\ty\"\t\"say \"\"hi\"\"\"\r\n\"line1\nline2\"\tz\r\n\r\n")).toEqual([
      ["a", "b"], ["x\ty", "say \"hi\""], ["line1\nline2", "z"],
    ]);
    expect(splitClipboard("\"open quote\tnext")).toEqual([["\"open quote", "next"]]);
  });

  it("RQ-19: the template is the grid's columns; «Вставить из Excel» reads it and a title row above it", () => {
    expect(TEMPLATE_HEADERS).toEqual(["Наименование *", "Тип", "Артикул КД", "Количество *", "Единица *", "Документ качества",
      "План. дата", "Ссылка", "Цена", "Цена с НДС", "Примечание"]);
    expect(TEMPLATE_HEADERS.join(" ")).not.toMatch(/Назначение|Цель|Точка отгрузки|Категория/);
    const parsed = parseExcelTsv(`Заявка\n${TEMPLATE_HEADERS.join("\t")}\nРазъём\t\t\t3\tшт`);
    if ("error" in parsed) throw new Error(parsed.error);
    expect(parsed.rows).toEqual([expect.objectContaining({ name: "Разъём", quantity: "3", unit: "шт" })]);
    expect(parsed.recognized).toHaveLength(TEMPLATE_HEADERS.length);
  });
});
