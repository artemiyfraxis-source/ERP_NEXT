import { describe, expect, it } from "vitest";
import { pfLevels, pfNumbers, pfOrdered, pfSourceText, pfTitle } from "./pfNumbering";
import { PF_FIXTURE_17, PF_FIXTURE_6 } from "./pfSchemeFixtures";

const route = (blocks: Array<[string, number[]]>, edges: Array<[string, string]>) => ({
  blocks: blocks.map(([key, ops]) => ({ key, ops })),
  edges: edges.map(([from, to]) => ({ from, to })),
});

describe("единый номер ПФ", () => {
  it("равен индексу блока в схеме с сервера: сервер хранит блоки по первой операции", () => {
    const numbers = pfNumbers(PF_FIXTURE_17.route);
    expect(PF_FIXTURE_17.route.blocks.map((block) => numbers.get(block.key))).toEqual(PF_FIXTURE_17.route.blocks.map((_, index) => index + 1));
    expect(pfTitle(numbers, "end")).toBe("ПФ 17");
    expect(pfTitle(numbers, "nope")).toBe("");
  });

  it("у ручной схемы с переставленными операциями — по первой операции блока, не по порядку операций в блоке", () => {
    // Блок «late» работает операциями 05, 01 — его первая операция 01, он ПФ 1, хотя стоит в схеме последним.
    const manual = route([["mid", [2, 3]], ["end", [4, 6]], ["late", [5, 1]]], [["late", "mid"], ["mid", "end"]]);
    expect([...pfNumbers(manual)]).toEqual([["late", 1], ["mid", 2], ["end", 3]]);
    expect(pfOrdered(manual.blocks).map((block) => block.key)).toEqual(["late", "mid", "end"]);
  });

  it("при равной первой операции (невозможно на сервере) — по ключу, как сервер; блок без операций — последним", () => {
    expect([...pfNumbers(route([["b", [1]], ["a", [1]], ["empty", []]], []))]).toEqual([["a", 1], ["b", 2], ["empty", 3]]);
  });

  it("номер потребителя может быть меньше номера источника — допустимо, номер не уровень", () => {
    const odd = route([["product", [1, 9]], ["part", [2, 3]]], [["part", "product"]]);
    expect(pfNumbers(odd).get("product")).toBe(1);
    expect(pfLevels(odd).get("product")?.level).toBe(2);
  });
});

describe("уровни схемы", () => {
  it("считаются как на сервере: самый длинный путь, «N.k» при нескольких блоках на уровне", () => {
    const levels = pfLevels(PF_FIXTURE_6.route);
    expect([...levels].map(([key, value]) => `${key}:${value.level}:${value.levelLabel}`)).toEqual([
      "wires:1:1.1", "parts:1:1.2", "s1:2:2", "a6:3:3.1", "b3:3:3.2", "end:4:4",
    ]);
  });
});

describe("pfSourceText — старые метки уровней в текстах сервера", () => {
  it("переводит «ПФ 3.1» и «ПФ 2» в номер ПФ по карте «метка уровня → блок»", () => {
    expect(pfSourceText("ПФ 3.1", PF_FIXTURE_6.route)).toBe("ПФ 4");
    expect(pfSourceText("из ПФ 1.2, коробка с операции 05; ПФ 2, коробка с операции 07", PF_FIXTURE_6.route))
      .toBe("из ПФ 2, коробка с операции 05; ПФ 3, коробка с операции 07");
    expect(pfSourceText("ПФ 4", PF_FIXTURE_6.route)).toBe("ПФ 6");
  });

  it("не трогает неизвестные метки, номер задания «ПФ-3», текст без ПФ и текст без схемы", () => {
    expect(pfSourceText("ПФ 9.9", PF_FIXTURE_6.route)).toBe("ПФ 9.9");
    expect(pfSourceText("ПФ-3 · Ветвь", PF_FIXTURE_6.route)).toBe("ПФ-3 · Ветвь");
    expect(pfSourceText("операция 09", PF_FIXTURE_6.route)).toBe("операция 09");
    expect(pfSourceText("ПФ 1.2", null)).toBe("ПФ 1.2");
  });

  it("не путает «1.2» с началом «1.25» и переводит метку в конце фразы", () => {
    expect(pfSourceText("ПФ 1.25 мм", PF_FIXTURE_6.route)).toBe("ПФ 1.25 мм");
    expect(pfSourceText("взять в ПФ 1.2.", PF_FIXTURE_6.route)).toBe("взять в ПФ 2.");
  });
});
