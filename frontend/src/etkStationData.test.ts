import { describe, expect, it } from "vitest";
import type { ProjectTechcard } from "./api";
import { etkPrintPages } from "./etkPrint";
import { ETK_GAP, etkHeadChips, etkKitRows, etkStationNumbers } from "./etkStationData";

const temperature = (lower_c: number | null, upper_c: number | null, extra: Record<string, unknown> = {}) => ({ lower_c, upper_c, kind: "диапазон", ...extra });
const requirement = (article: string, extra: Record<string, unknown> = {}) =>
  ({ material: { article, name: "" }, status: "resolved", temperature: temperature(90, 120), ...extra });
const shrink = (shrinkRequirements?: unknown[], extra: Record<string, unknown> = {}) =>
  ({ type: "heatTut", code: "HEAT_TYT_short", fields: { ...(shrinkRequirements ? { shrinkRequirements } : {}), ...extra } });
const shown = (operation: Record<string, unknown>) => etkStationNumbers(operation).rows.map((row) => [row.what, row.where, row.value, row.kind]);

describe("пайка на разъём без распиновки: пробел в таблице и чипом в шапке", () => {
  const wires = [{ name: "ПВАМ 0,35 красный", qty: 1 }, { name: "ПВАМ 0,35 черный", qty: 1 }];
  const solder = (extra: Record<string, unknown> = {}) => ({ type: "solderConn", code: "SDR_XT30", side: "B", endLetters: "АБ", fields: { wires }, ...extra });

  it("строка «Распиновка» у конца пайки и первый чип этого конца — чип опасности", () => {
    expect(shown(solder())[0]).toEqual(["Распиновка", "Б", ETK_GAP, "gap"]);
    const group = etkHeadChips(solder()).find((item) => item.end === "Б")!;
    expect([group.chips[0].label, group.chips[0].value, group.chips[0].gap]).toEqual(["распиновка", ETK_GAP, true]);
  });

  it("контакты названы или это силовая пара — ни строки, ни чипа", () => {
    const named = solder({ fields: { wires: wires.map((wire, at) => ({ ...wire, pins: [at + 1] })) } });
    const power = solder({ fields: { wires: [{ name: "НВ4 1,5 красный" }, { name: "НВ4 1,5 черный" }] } });
    for (const operation of [named, power]) {
      expect(shown(operation).map((row) => row[0])).not.toContain("Распиновка");
      expect(JSON.stringify(etkHeadChips(operation))).not.toContain("распиновка");
    }
  });
});

describe("контакты, записанные только в настройках карты", () => {
  const wires = [{ name: "НВ4 0,2 красный" }, { name: "НВ4 0,2 черный" }];
  const operation = (recordedPinout: unknown[]) => ({ type: "solderConn", code: "SDR_USB_C_2.0", side: "B", endLetters: "АБ", fields: { wires, recordedPinout } });
  const both = [{ pins: "V", wire: "НВ4 0,2 красный" }, { pins: "GND", wire: "НВ4 0,2 черный" }];

  it("строка и чип называют их вместо «нет в карте»", () => {
    const text = "V — НВ4 0,2 красный; GND — НВ4 0,2 черный";
    expect(shown(operation(both))[0]).toEqual(["Распиновка", "Б", text, "ok"]);
    const chip = etkHeadChips(operation(both)).find((group) => group.end === "Б")!.chips[0];
    expect([chip.label, chip.gap]).toEqual(["распиновка", false]);
    expect(etkKitRows(operation(both))).toEqual([{ what: "Распиновка", value: text, end: "B" }]);
  });

  it("контакт не у всех проводов: записанный — значением, остальные названы пробелом в таблице, чипе и печати комплекта", () => {
    const partial = operation([both[0]]);
    expect(shown(partial).slice(0, 2)).toEqual([["Распиновка", "Б", "V — НВ4 0,2 красный", "ok"], ["Распиновка", "Б, НВ4 0,2 черный", ETK_GAP, "gap"]]);
    const chips = etkHeadChips(partial).find((group) => group.end === "Б")!.chips.slice(0, 2);
    expect(chips.map((chip) => [chip.label, chip.gap])).toEqual([["распиновка", false], ["распиновка НВ4 0,2 черный", true]]);
    expect(etkKitRows(partial).map((row) => row.value)).toEqual([`${ETK_GAP}: НВ4 0,2 черный`, "V — НВ4 0,2 красный"].reverse());
  });
});

describe("печать комплекта говорит то же, что экран", () => {
  const printed = (operation: Record<string, unknown>) => {
    const card = { id: "c1", version: 1, project: "999К.9", item_index: "КБ1", product_name: "Демо", status: "Выдана", revision: 1,
      updated_at: "2026-12-01T10:00:00", document: { operations: [{ position: 1, ...operation }] } };
    return JSON.stringify(etkPrintPages(card as unknown as ProjectTechcard, []));
  };

  it("пайка без распиновки — строка «Распиновка: нет в карте» у своей стороны", () => {
    const page = printed({ type: "solderConn", code: "SDR_XT30", side: "A", fields: { wires: [{ name: "ПВАМ 0,35 красный" }, { name: "ПВАМ 0,35 черный" }] } });
    expect(page).toContain(`Распиновка: ${ETK_GAP}`);
    expect(page).toContain("Распиновки нет в карте");
  });

  it("усадка — строка «Трубка»; температура только в «Оснастке», не второй раз", () => {
    const page = printed(shrink([requirement("ТУТ 4/2")]));
    expect(page).toContain("Трубка: ТУТ 4/2");
    expect(page).not.toContain("Температура усадки: 90");
    expect(page.match(/Температура усадки материала/g)).toHaveLength(1);
  });

  it("несколько трубок названы все", () => {
    expect(printed(shrink([requirement("ТТК 8/3"), requirement("ТУТ 4/2")]))).toContain("Трубка: ТТК 8/3, ТУТ 4/2");
  });
});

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
