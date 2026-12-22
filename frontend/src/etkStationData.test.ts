import { describe, expect, it } from "vitest";
import { ETK_GAP, etkHeadChips, etkStationNumbers } from "./etkStationData";

const temperature = (lower_c: number | null, upper_c: number | null, extra: Record<string, unknown> = {}) => ({ lower_c, upper_c, kind: "диапазон", ...extra });
const requirement = (article: string, extra: Record<string, unknown> = {}) =>
  ({ material: { article, name: "" }, status: "resolved", temperature: temperature(90, 120), ...extra });
const shrink = (shrinkRequirements?: unknown[], extra: Record<string, unknown> = {}) =>
  ({ type: "heatTut", code: "HEAT_TYT_short", fields: { ...(shrinkRequirements ? { shrinkRequirements } : {}), ...extra } });
const shown = (operation: Record<string, unknown>) => etkStationNumbers(operation).rows.map((row) => [row.what, row.where, row.value, row.kind]);

describe("усадка: трубка и температура в «Числах»", () => {
  it("одна трубка: что взять и на какой температуре греть — из требования операции", () => {
    expect(shown(shrink([requirement("ТУТ 4/2мм, черная")]))).toEqual([
      ["Трубка", "", "ТУТ 4/2мм, черная", "ok"], ["Температура усадки", "", "90…120 °C", "ok"]]);
  });

  it("дробная температура — с запятой; один предел и характеристика названы словами", () => {
    expect(shown(shrink([requirement("Т1", { temperature: temperature(87.5, null) })]))[1][2]).toBe("не ниже 87,5 °C");
    expect(shown(shrink([requirement("Т1", { temperature: temperature(null, 125) })]))[1][2]).toBe("не выше 125 °C");
    expect(shown(shrink([requirement("Т1", { temperature: temperature(85, 125, { characteristic_c: 110 }) })]))[1][2])
      .toBe("85…125 °C (по характеристикам 110 °C)");
    expect(shown(shrink([requirement("Т1", { temperature: temperature(150, 150) })]))[1][2]).toBe("150 °C");
  });

  it("несколько трубок — температура на каждую, трубка в «Где»", () => {
    expect(shown(shrink([requirement("ТТК 8/3"), requirement("ТУТ 4/2", { status: "missing", temperature: null })]))).toEqual([
      ["Температура усадки", "ТТК 8/3", "90…120 °C", "ok"], ["Температура усадки", "ТУТ 4/2", ETK_GAP, "gap"]]);
  });

  it("материала или температуры нет — пробел карты и чип опасности, а не пустое место", () => {
    const operation = shrink([{ material: { article: "", name: "" }, status: "missing", temperature: null }]);
    expect(shown(operation).map((row) => row[3])).toEqual(["gap", "gap"]);
    expect(etkHeadChips(operation)[0].chips.map((chip) => [chip.label, chip.value, chip.gap])).toEqual([
      ["трубка", ETK_GAP, true], ["температура усадки", ETK_GAP, true]]);
  });

  it("трубка и температура — в чипах шапки", () => {
    expect(etkHeadChips(shrink([requirement("ТУТ 4/2")]))[0].chips.map((chip) => `${chip.label} ${chip.value}`))
      .toEqual(["трубка ТУТ 4/2", "температура усадки 90…120 °C"]);
  });

  it("варианты справочника расходятся или режим надо сверить — значение с «проверить»", () => {
    const candidates = [{ temperature: temperature(90, 120) }, { temperature: temperature(85, 125) }, { temperature: temperature(90, 120) }];
    expect(shown(shrink([requirement("Т1", { status: "review", temperature: null, candidates })]))[1][2]).toBe("90…120 °C; 85…125 °C — проверить");
    expect(shown(shrink([requirement("Т1")], { shrinkReview: "Ручной температурный режим" }))[1][2]).toBe("90…120 °C — проверить");
    expect(shown(shrink([requirement("Т1", { temperature: temperature(90, 120, { needs_review: true }) })]))[1][3]).toBe("gap");
  });

  it("метка на термоусадке: температура после строк метки", () => {
    const operation = { type: "insMark", fields: { marks: [{ target: "X1", text: "A6", material: "Трубка белая" }], shrinkRequirements: [requirement("ТУТ 4/2")] } };
    expect(etkStationNumbers(operation).rows.map((row) => row.what)).toEqual(["«A6»", "Трубка", "Температура усадки"]);
  });

  it("прежняя карта без требования и трубка ПВХ (пустой список) — строк усадки нет", () => {
    expect(etkStationNumbers(shrink()).rows).toEqual([]);
    expect(etkStationNumbers(shrink([])).rows).toEqual([]);
    expect(etkHeadChips(shrink())).toEqual([]);
  });
});
