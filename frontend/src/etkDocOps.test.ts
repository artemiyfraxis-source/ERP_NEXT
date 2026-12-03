import { describe, expect, it } from "vitest";
import { etkOpNote, etkPfPinRows, etkTitle, navSub, reviewNoteText, wireSection } from "./etkDocOps";

describe("пометка «Нужна проверка технолога»", () => {
  it("начало пометки не повторяет заголовок плашки", () => {
    expect(reviewNoteText("нужна проверка технолога: Длина изменилась — проверьте инструкцию: операция 1 «Резка»"))
      .toBe("Длина изменилась — проверьте инструкцию: операция 1 «Резка»");
    expect(reviewNoteText("Проверить шаг 3")).toBe("Проверить шаг 3");
  });
});

describe("название операции ЭТК", () => {
  it("название из одного кода карты не показывается, берётся категория по коду", () => {
    expect(etkTitle({ code: "PRS_TERMINAL_auto", title: "PRS_TERMINAL_auto" } as never)).toBe("Опрессовка");
    expect(etkTitle({ code: "INS_terminal_1.00", title: "INS_terminal_1.00 | Монтаж терминалов" } as never)).toBe("Монтаж терминалов");
  });
  it("код карты во второй строке только по запросу", () => {
    const operation = { code: "INS_terminal_1.00", connector: "X1" } as never;
    expect(navSub(operation)).toBe("INS_terminal_1.00 · X1");
    expect(navSub(operation, false)).toBe("X1");
  });
});

describe("ПФ block helpers", () => {
  it("shows the twist pitch only, never a code", () => {
    expect(etkOpNote({ fields: { twist: { pitch: "20" } } })).toBe("шаг 20 мм");
    expect(etkOpNote({ code: "INS_BRAID", type: "insBraid" })).toBe("");
  });

  it("reads the section as a standalone number and lists one row per pin", () => {
    expect(wireSection("НВ4 0,12 белый, синий")).toBe("0,12");
    expect(wireSection("МГТФ")).toBe("");
    expect(etkPfPinRows([{ connector: "X3", side: "A", fields: { wires: [{ name: "НВ4 0,12 белый, синий", pins: [2, 1] }] } }]).map((row) => [row.pin, row.color, row.section, row.connector]))
      .toEqual([[1, "синий", "0,12", "X3 · A"], [2, "белый", "0,12", "X3 · A"]]);
  });
});
