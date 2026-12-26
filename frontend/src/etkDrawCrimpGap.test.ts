/** Контакт, у которого ячейка нормы не для одного провода («… (2 провода)», незнакомое слово): лист говорит «нет нормы» и не показывает ни числа этой
 *  ячейки, ни высоты соседнего провода как своей. Операции — какими их собирает сервер (backend/tests/workflows/test_techcard_build_crimp_gaps.py). */
import { describe, expect, it } from "vitest";
import built from "./__fixtures__/crimpGapOperations.json";
import { etkCrimpEnds, etkDrawCrimp } from "./etkDraw";
import { etkFigCrimp } from "./etkFigures";
import { etkCheckRows, etkShortSteps } from "./etkSheetModel";
import { etkHeadChips, etkStationNumbers } from "./etkStationData";
import { etkPressRequired } from "./Ob099Setup";

type Row = Record<string, unknown>;
const { clean, held, mixed } = built as unknown as Record<"clean" | "held" | "mixed", Row & { fields: Row & { crimpEnds: Row[] } }>;
const nodes = (svg: string, selector: string) => [...new DOMParser().parseFromString(svg, "image/svg+xml").querySelectorAll(selector)].map((node) => node.textContent ?? "");
/** Всё, что лист и рабочее место показывают об операции: оба рисунка, шаги, проверки, числа и чипы шапки. */
const shown = (operation: Row) => [...nodes(etkDrawCrimp(operation), "text"), ...nodes(etkFigCrimp(operation), "text"),
  JSON.stringify([etkShortSteps(operation).steps, etkCheckRows(operation), etkStationNumbers(operation), etkHeadChips(operation)])].join("\n");
const numbers = (text: string) => [...new Set(text.match(/7,123|7,456|71,3|72,9/g))].sort();
const heights = (operation: Row) => etkStationNumbers(operation).rows.filter((row) => row.what === "Высота обжима").map((row) => [row.where, row.value, row.kind]);

describe("ячейка нормы не для одного провода", () => {
  it("у контакта одного провода — оба числа, как раньше", () => {
    expect(numbers(shown(clean))).toEqual(["7,456", "72,9"]);
    expect(shown(clean)).not.toMatch(/нет нормы/);
  });

  it("ни одного числа ячейки на листе: вместо них «нет нормы»", () => {
    expect(numbers(shown(held))).toEqual([]);
    expect(nodes(etkFigCrimp(held), '[data-chip="warn"] text')).toEqual(["⚠ нет нормы"]);
    expect(heights(held).map(([, , kind]) => kind)).toEqual(["gap"]);
  });

  it("из двух проводов число — только у своего: провод без нормы стоит первым и высоты соседа не получает", () => {
    expect(numbers(shown(mixed))).toEqual(["7,123", "71,3"]);
    const figure = etkFigCrimp(mixed);
    expect(nodes(figure, "[data-crimp-height], [data-pull]")).toEqual([]); // крупное число — у провода на рисунке, а это 22 AWG
    expect(nodes(figure, '[data-chip="warn"] text')).toEqual(["⚠ нет нормы"]);
    expect(nodes(figure, "text").filter((line) => /7,123|71,3/.test(line))).toEqual([expect.stringMatching(/^24 AWG.* · 7,123 мм · не менее 71,3 Н$/)]);
    expect(etkPressRequired({ operations: [{ ...mixed, position: 1 }] }, 1)).toMatchObject({ crimpHeight: "22 AWG: —; 24 AWG: 7,123" });
  });

  it("ответ без причины — старая карта: рисунок, как раньше, берёт общее поле", () => {
    const old = { ...mixed, fields: { ...mixed.fields, crimpHeight: "7,123", pullForce: "71,3", crimpEnds: mixed.fields.crimpEnds.map(({ gap: _gap, ...entry }) => entry) } };
    expect(etkCrimpEnds(old.fields).some((entry) => "gap" in entry)).toBe(false);
    expect(etkCrimpEnds(mixed.fields).map((entry) => !!entry.gap)).toEqual([true, false]);
    expect(nodes(etkFigCrimp(old), "[data-crimp-height]")).toEqual(["7,123"]);
    expect(etkPressRequired({ operations: [{ ...old, position: 1 }] }, 1)).toMatchObject({ crimpHeight: "7,123" });
  });
});
