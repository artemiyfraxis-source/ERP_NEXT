import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import made from "./__fixtures__/sharedContactOperations.json";
import type { ProjectTechcard } from "./api";
import { EtkOperationStation } from "./EtkOperationStation";
import { etkCrimpEnds, etkDrawCrimp, etkParams } from "./etkDraw";
import { etkFigCrimp, etkFigLug } from "./etkFigures";
import { etkPrintPages } from "./etkPrint";
import { etkStationDocumentHtml } from "./etkPrintStation";
import { etkToleranceLines } from "./etkOperation";
import { etkCheckRows, etkShortSteps, etkSplitTolerance } from "./etkSheetModel";
import { etkHeadChips, etkStationNumbers } from "./etkStationData";
import type { MachineQueueRow } from "./machineQueueApi";
import { needsFromEtk, needText } from "./machineSetupModel";
import { lineNeeds } from "./machineWorkModel";
import { crimpFacts } from "./Ob099Queue";
import { etkPressRequired } from "./Ob099Setup";

/* Несколько проводов в одном контакте (координатор 26.12.2026): операции, какими их пишет сборщик ЭТК (backend/tests/workflows/test_techcard_build_shared_contacts.py), — на каждом выходе. Высота по
   сумме сечений — предположение: где стоит число, там стоит и пометка. */
type Row = Record<string, unknown>;
const OPERATIONS = made as unknown as Record<"summed" | "beside" | "named" | "held" | "lug", Row>;
const NOTE = "по сумме сечений 1,04 мм² — подтвердить на пробных образцах";

const plain = (html: string) => html.replace(/<style[\s\S]*?<\/style>/g, "").replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
/** Подписи рисунка по одной: у каждой своё место, и пометка нужна у своей. */
const labels = (svg: string) => [...svg.matchAll(/<text[^>]*>([^<]*)/g)].map((found) => found[1]);
const drawn = (operation: Row) => [...labels(etkDrawCrimp(operation)), ...labels(etkFigCrimp(operation))];
const documentOf = (operation: Row): Row => ({ kit: { project: "999К.1", index: "КБ1", name: "Жгут", part_quantity: "4" }, operations: [operation] });
const cardOf = (operation: Row) => ({ id: "t", project: "999К.1", item_index: "КБ1", product_name: "Жгут", revision: 1, status: "Выдана", updated_at: "2026-12-10T10:00:00Z", document: documentOf(operation) }) as unknown as ProjectTechcard;
/** Записи обжима в очереди станка — как их отдаёт сервер (`production/machine_queue.py`). */
const queueOf = (operation: Row) => etkCrimpEnds((operation.fields ?? {}) as Row).map((end) => ({ terminal: end.art ?? null, wire: end.wire ?? null, section: end.section ?? null, applicator: end.applicator || null,
  crimp_height: end.crimpHeight || null, pull_force: end.pullForce || null, crimp_height_note: end.crimpHeightNote ?? null, ...(end.gap ? { gap: end.gap } : {}) }));
const needsOf = (operation: Row, keys = new Set(["crimp_height_mm", "applicator"])) =>
  lineNeeds({ kind: "step", key: "s", row: { crimp: queueOf(operation) } as unknown as MachineQueueRow }, keys);

/** Где норма обжима видна: место → строки текста, каждая — отдельная строка таблицы, шаг, чип, подпись. */
function outputs(operation: Row): Record<string, string[]> {
  const table = (selector: string) => [...view.container.querySelectorAll(selector)].map((item) => item.textContent ?? "");
  const view = render(<EtkOperationStation operation={operation} allOps={[operation]} document={documentOf(operation)} number={1} total={1} />);
  const required = etkPressRequired(documentOf(operation), Number(operation.position)), need = needsFromEtk(documentOf(operation), Number(operation.position)).crimp_height_mm;
  const shown = {
    "шапка листа ЭТК": (etkParams(operation).sides ?? []).flatMap((side) => side.items.map(([label, value]) => `${label}: ${value}`)),
    "числа у станка": etkStationNumbers(operation).rows.map((row) => `${row.what} ${row.where}: ${row.value}`),
    "шаги у станка": etkShortSteps(operation).steps.map((step) => step.text),
    "проверки у станка": etkCheckRows(operation).map((row) => row.norm),
    "экран у станка: числа": table(".etk-st-numbers tr"), "экран у станка: чипы": table(".etk-st-chip"), "экран у станка: шаги": table(".etk-st-steps li"), "экран у станка: проверки": table(".etk-st-checks tr"),
    "чипы": etkHeadChips(operation).flatMap((group) => group.chips.map((chip) => `${chip.label}: ${chip.value} ${chip.mark ?? ""}`)),
    "лист операции на печати": [...etkStationDocumentHtml("Лист", cardOf(operation)).replace(/<svg[\s\S]*?<\/svg>/g, "").matchAll(/<(tr|li)\b[\s\S]*?<\/\1>/g)].map(([row]) => plain(row)),
    // Допуск шага на печати ЭТК, в комплекте ТД и в «Полном по СТО» делится на строки по «; » — пометка нужна в строке своего числа.
    "ЭТК на печати": etkPrintPages(cardOf(operation), []).flatMap((page) => page.blocks).flatMap((block) => ("table" in block ? block.table.rows.flatMap((row) => row.flatMap((cell) => cell.split("\n"))) : [])),
    "допуски шагов по строкам": ((operation.card as Row).steps as Row[]).flatMap((step) => etkToleranceLines(step.tolerance)).map((line) => `${line.label} ${line.value}`),
    "наладка пресса": required ? [`${required.crimpHeight} мм (${required.crimpNote ?? ""})`] : [],
    "окно наладки": need ? [needText(need).replace(/^1,3 /, "1,30 ")] : [], // окно пишет число своим видом: «1,3 мм»
    "карточка станка": [needsOf(operation).shown.crimp ?? ""],
  };
  view.unmount();
  return shown;
}

describe("два провода в контакте, высота по сумме сечений", () => {
  const places = outputs(OPERATIONS.summed);
  it.each(Object.keys(places))("%s: число стоит, и пометка — в той же строке", (place) => {
    const lines = places[place].filter((line) => line.includes("1,30"));
    expect(lines.length).toBeGreaterThan(0);
    for (const line of lines) expect(line).toContain("по сумме сечений");
    if (!place.includes("чипы")) for (const line of lines) expect(line).toContain(NOTE); // у чипа — слово, полная пометка — в подсказке и в таблице под ним
  });

  it("рисунок листа: короткое слово у числа, полная пометка — строкой под ним", () => {
    expect(labels(etkDrawCrimp(OPERATIONS.summed))).toEqual(expect.arrayContaining(["Высота обжима по жиле: 1,30 мм по сумме", "Отрыв: ≥ 60 Н", `Высота ${NOTE}`]));
  });

  it("рисунок у станка: пометка — рядом с крупным числом, провода — парой", () => {
    const figure = labels(etkFigCrimp(OPERATIONS.summed)), at = figure.indexOf("1,30");
    expect(figure[0]).toBe("2×UL1007 20 AWG");
    expect(figure.slice(at, at + 6)).toEqual(["1,30", "мм", "по сумме", "сечений 1,04 мм²", "подтвердить на", "пробных образцах"]);
  });

  it("наладка: провода названы парой — везде одними словами, и отрыв — без пометки: он по одному проводу", () => {
    expect(etkPressRequired(documentOf(OPERATIONS.summed), 1)).toMatchObject({ wire: "2×UL1007 20 AWG", sections: ["2×20 AWG"], crimpHeight: "1,30", crimpNote: NOTE });
    expect(crimpFacts(queueOf(OPERATIONS.summed)).wire).toBe("2×UL1007 20 AWG");
    expect(crimpFacts([{ ...queueOf(OPERATIONS.summed)[0], wire: "UL1007 20AWG", section: "20 AWG" }, { ...queueOf(OPERATIONS.summed)[0], wire: "ПуГВ", section: "0,5" }]).wire).toBe("UL1007 20AWG 20 AWG, ПуГВ 0,5 мм²"); // единица — у числа без неё
    expect(needsOf(OPERATIONS.summed).needs).toMatchObject({ wire: { text: "2×UL1007 20 AWG" }, crimp_height_mm: { norm: { nominal: 1.3 }, note: NOTE } });
    expect(etkParams(OPERATIONS.summed).sides![0].items).toContainEqual(["Отрыв", "≥ 60 Н"]);
    expect(etkParams(OPERATIONS.summed).common).toContainEqual(["Сечение жилы", "20 AWG"]);
  });
});

describe("рядом с парой — одиночный провод того же сечения", () => {
  const places = outputs(OPERATIONS.beside);
  it.each(Object.keys(places).filter((place) => !/окно наладки|карточка станка/.test(place)))("%s: у высоты пары — пометка с её проводами, у одиночного — его число", (place) => {
    const lines = places[place].filter((line) => line.includes("1,30"));
    expect(lines.length).toBeGreaterThan(0);
    for (const line of lines) expect(line).toMatch(/2×20 AWG.*по сумме сечений/);
    expect(places[place].join("\n")).toContain("1,00");
    // Строка одного одиночного провода пометки не несёт.
    for (const line of places[place].filter((text) => text.includes("1,00") && !text.includes("1,30"))) expect(line).not.toContain("по сумме");
  });

  it("одной высоты у шага нет — станок её не спрашивает", () => {
    expect([places["окно наладки"], places["карточка станка"]]).toEqual([[], [""]]);
    expect(needsOf(OPERATIONS.beside).needs).not.toHaveProperty("wire");
  });

  it("рисунки: число пары не стоит без пометки", () => {
    expect(labels(etkDrawCrimp(OPERATIONS.beside))).toEqual(expect.arrayContaining(["Высота обжима по жиле: по сечениям", `2×20 AWG: 1,30 мм (${NOTE})`, "20 AWG: 1,00 мм"]));
    expect(labels(etkFigCrimp(OPERATIONS.beside))).toEqual(expect.arrayContaining(["по сумме", "сечений 1,04 мм²", "20 AWG · 1,00 мм · не менее 60 Н"]));
    // Пара — не первой строкой: на рисунке она в списке «Другие сечения партии», и пометка — у её числа.
    const fields = OPERATIONS.beside.fields as Row, turned = { ...OPERATIONS.beside, fields: { ...fields, crimpEnds: [...(fields.crimpEnds as Row[])].reverse() } };
    expect(labels(etkFigCrimp(turned))).toContain(`2×20 AWG · 1,30 мм (${NOTE}) · не менее 60 Н`);
  });

  it("две пары с одной высотой и разной суммой: у числа — обе пометки", () => {
    const [first] = OPERATIONS.summed.fields ? ((OPERATIONS.summed.fields as Row).crimpEnds as Row[]) : [];
    const other = { ...first, wire: "НВ4 0,5", section: "2×0,5 мм² (20 AWG)", crimpHeightNote: NOTE.replace("1,04", "1") };
    const operation = { ...OPERATIONS.summed, fields: { ...(OPERATIONS.summed.fields as Row), crimpEnds: [first, other] } };
    expect(labels(etkDrawCrimp(operation)).slice(-4)).toEqual(["Высота обжима по жиле: по сечениям", "Отрыв: ≥ 60 Н", `2×20 AWG: 1,30 мм (${NOTE})`, `2×0,5 мм² (20 AWG): 1,30 мм (${NOTE.replace("1,04", "1")})`]);
    expect(needsOf(operation).shown.crimp).toBe(`1,30 мм (${NOTE}; ${NOTE.replace("1,04", "1")})`);
  });
});

describe("запись этих же проводов в базе и отказ", () => {
  it("норма из записи пары — как норма производителя: числа без пометок", () => {
    const all = [...Object.values(outputs(OPERATIONS.named)).flat(), ...drawn(OPERATIONS.named)].join("\n");
    expect(all).toContain("1,12");
    expect(all).not.toMatch(/по сумме|расч/);
    expect(labels(etkFigCrimp(OPERATIONS.named))[0]).toBe("UL1007 22 AWG + 20 AWG");
    expect(etkParams(OPERATIONS.named).common).toContainEqual(["Сечение жилы", "22 AWG, 20 AWG"]);
    expect(needsOf(OPERATIONS.named).needs.wire).toMatchObject({ text: "UL1007 22 AWG + 20 AWG" });
  });

  it("нормы паре нет — нет и высоты одного её провода (0,90), ни одиночного соседа (1,00) вместо неё", () => {
    const all = [...Object.values(outputs(OPERATIONS.held)).flat(), ...drawn(OPERATIONS.held)];
    expect(all.join("\n")).not.toContain("0,90");
    for (const line of all.filter((text) => text.includes("1,00"))) expect(line).toContain("20 AWG");
    expect(labels(etkFigCrimp(OPERATIONS.held))).toEqual(expect.arrayContaining(["2×UL1007 22 AWG", "⚠ нет нормы", "20 AWG · 1,00 мм · не менее 60 Н"]));
    expect(etkPressRequired(documentOf(OPERATIONS.held), 1)).toMatchObject({ crimpHeight: "2×22 AWG: —; 20 AWG: 1,00" });
    expect(needsOf(OPERATIONS.held).shown).not.toHaveProperty("crimp");
  });

  it("наконечник на два провода: манжета — по их сечению вместе (2×0,75 мм² — красная, до 1,5), отрыв — одного провода", () => {
    const figure = labels(etkFigLug(OPERATIONS.lug));
    expect(figure).toEqual(expect.arrayContaining(["2×НВ4 0,75 красный", "манжета красная", "не менее 90 Н"]));
    expect(labels(etkDrawCrimp(OPERATIONS.lug))).toContain("манжета · красная");
    const [first] = (OPERATIONS.lug.fields as Row).crimpEnds as Row[];
    const thick = { ...OPERATIONS.lug, fields: { ...(OPERATIONS.lug.fields as Row), crimpEnds: [{ ...first, section: "2×1 мм² (18 AWG)" }] } };
    expect(labels(etkFigLug(thick))).toContain("манжета синяя");
  });
});

describe("высот у операции несколько, и у одной — пометка", () => {
  const CALC = "расчётная: вне диапазона производителя, от 16 AWG +10 % — подтвердить на пробных образцах";
  const end = (over: Row): Row => ({ ends: ["A"], art: "T-1", wire: "UL1007", section: "22 AWG", applicator: "A7", crimpHeight: "0,90", pullForce: "44", ...over });
  const pair = end({ wire: "UL1007 20 AWG", section: "2×20 AWG", crimpHeight: "1,30", crimpHeightNote: NOTE });
  const operationOf = (crimpHeight: string, ...ends: Row[]): Row => ({ ...OPERATIONS.beside, fields: { ...(OPERATIONS.beside.fields as Row), crimpHeight, crimpEnds: ends } });

  it("расчётная рядом с нормой производителя: рисунки называют, какая из них расчётная", () => {
    const operation = operationOf("22 AWG: 0,90; 14 AWG: 1,43", end({}), end({ section: "14 AWG", crimpHeight: "1,43", crimpHeightNote: CALC }));
    expect(labels(etkDrawCrimp(operation)).slice(-3)).toEqual(["Отрыв: ≥ 60 Н", "22 AWG: 0,90 мм", "14 AWG: 1,43 мм (расчётная)"]); // полная пометка — в таблице чисел над рисунком
    expect(labels(etkFigCrimp(operation))).toContain(`14 AWG · 1,43 мм (${CALC}) · не менее 44 Н`);
  });

  it("расчётная рядом с нормой производителя: лист и печать делят норму проверки на строки, и пометка — в своей", () => {
    const norm = `22 AWG: 0,90; 14 AWG: 1,43 мм (14 AWG — ${CALC})`; // так её пишет сборщик, `heights_text`
    expect(etkToleranceLines(norm).map((line) => [line.label, line.value].filter(Boolean).join(": "))).toEqual(["22 AWG: 0,90 мм", `14 AWG: 1,43 мм (${CALC})`]);
    expect(etkSplitTolerance(norm).tolerance).toBe(`22 AWG: 0,90 мм; 14 AWG: 1,43 мм (${CALC})`);
  });

  it("разные контакты концов «1,30 (А) / 1,00 (Б)»: пометка — со своими проводами", () => {
    const sheet = labels(etkDrawCrimp(operationOf("1,30 (А) / 1,00 (Б)", pair, end({ ends: ["B"], section: "20 AWG", crimpHeight: "1,00" }))));
    expect(sheet.slice(-2)).toEqual([`Конец A, 2×20 AWG: 1,30 мм (${NOTE})`, "Конец B, 20 AWG: 1,00 мм"]);
  });

  it("три провода с сечениями: пометка — двумя строками, а не за край рисунка", () => {
    const section = "22 AWG + 0,5 мм² (20 AWG) + 0,75 мм² (18 AWG)";
    const sheet = labels(etkDrawCrimp(operationOf(`${section}: 1,60; 22 AWG: 0,90`, end({ section, crimpHeight: "1,60", crimpHeightNote: NOTE.replace("1,04", "1,58") }), end({}))));
    expect(sheet.slice(-3)).toEqual([`${section}: 1,60 мм`, `(${NOTE.replace("1,04", "1,58")})`, "22 AWG: 0,90 мм"]);
  });

  it("у первой записи своей высоты нет: общая строка операции — с пометкой той высоты, что в ней", () => {
    const operation = operationOf("2×20 AWG: 1,30", end({ crimpHeight: "" }), pair), figure = labels(etkFigCrimp(operation));
    expect(figure[figure.indexOf("2×20 AWG: 1,30") + 2]).toBe("по сумме");
    expect(labels(etkDrawCrimp(operation)).at(-1)).toBe(`2×20 AWG: 1,30 мм (${NOTE})`);
  });

  it("одна высота с одной пометкой и несколько высот производителя — рисунок прежний", () => {
    const calculated = operationOf("1,43", end({ section: "14 AWG", crimpHeight: "1,43", crimpHeightNote: CALC })), own = operationOf("22 AWG: 0,90; 20 AWG: 1,00", end({}), end({ section: "20 AWG", crimpHeight: "1,00" }));
    expect(labels(etkDrawCrimp(calculated)).slice(-2)).toEqual(["Высота обжима по жиле: 1,43 мм расч.", "Отрыв: ≥ 60 Н"]);
    expect(labels(etkDrawCrimp(own)).slice(-2)).toEqual(["Высота обжима по жиле: 22 AWG: 0,90; 20 AWG: 1,00 мм", "Отрыв: ≥ 60 Н"]);
  });
});
