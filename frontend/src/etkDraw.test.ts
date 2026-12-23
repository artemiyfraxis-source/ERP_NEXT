import { describe, expect, it } from "vitest";
import {
  etkCrimpEnds, etkLengthKdText,
  etkParams, etkConnectionRows, etkCutEnds, etkDrawCoax, etkDrawCrimp, etkDrawHarness, etkDrawPinout, etkDrawTubeCut, etkMarkText, etkDrawTwist, etkDrawWires, etkFigure,
  etkTolerance, etkTubePieces, etkWireColor, etkDrawnFigure,
} from "./etkDraw";
import { withCoreColors } from "./etkCoreColors";
import { etkPfArt } from "./etkPfArt";
import { etkStationDocumentHtml } from "./etkPrintStation";
import { etkHeadChips, etkStationNumbers } from "./etkStationData";
import type { EtkHousing } from "./etkDraw";
import { buildPrintDocumentHtml } from "./print";
import { etkPrintPages } from "./etkPrint";
import type { ProjectTechcard } from "./api";

const housing: EtkHousing = { title: "JST XH", art: "XHP-2", rows: 1, cols: 2, n: 2, kind: "grid", color: "#efe6cf", latch: "ramp", roof: { kind: "latch", at: "center", src: "JST eXH, Housing" },
  cavity: "square", labels: null, grid: [[1, 2]], round: null, conf: "medium", note: "", pitch: 2.5 };

it("shows the HFM support sleeve on a stripped cable without a central contact or invented crimp dimensions", () => {
  const html = etkFigure({ type: "coaxSupportCrimp", fields: { coaxEnd: { connector: "AMK11D-1M4Z5-Z", side: "А", cable: "RTK 031" } } });
  expect(html).toContain("Опорная гильза HFM");
  expect(html).toContain("11WS001_A");
  expect(html).toContain("высота обжима: нет в карте");
  expect(html).not.toContain("Центральный контакт:");
});

it.each(["HFM", "Amphenol"])("keeps %s drawing bases explicit instead of reinterpreting lengths", (dimensionOrder) => {
  const html = etkDrawCoax({ type: "coaxCut", fields: { coax: { connector: "test", l1: "2,7", l2: "1,0", l3: "8,5", dimensionOrder } } });
  expect(html).toContain("размеры от торца не заданы — согласовать разделку");
  expect(html).not.toContain("<svg");
  expect(html).not.toContain("Размеров разделки нет");
});

describe("printed tape labels", () => {
  const marks = [
    { text: "120907/AA, дата, № монтажника", qty: "1" },
    { text: "Camera 14 → Splitter B C6", qty: "4" },
    { text: "<Этикетка & надпись>", qty: "2" },
    { text: "Последняя этикетка", qty: "3" },
  ];

  it("draws every printed label separately, retaining its full text and count, without a cable", () => {
    const drawing = etkFigure({ type: "coaxCutTut", code: "PRINT_MARK_LABEL", fields: { marks } });
    const document = new DOMParser().parseFromString(drawing, "image/svg+xml");
    expect(document.querySelector("parsererror")).toBeNull();
    const labels = [...document.querySelectorAll("[data-mark-label]")];
    expect(labels).toHaveLength(4);
    expect(labels.map((label) => label.getAttribute("aria-label"))).toEqual(marks.map((mark) => mark.text));
    expect(labels.map((label) => [...label.querySelectorAll("text")].at(-1)!.textContent)).toEqual(["×1", "×4", "×2", "×3"]);
    expect(document.querySelectorAll("rect")).toHaveLength(4);
    expect(drawing).not.toContain("#6b7c86");
    const firstRow = labels.slice(0, 3).map((label) => label.querySelector("rect")!);
    expect(new Set(firstRow.map((rect) => rect.getAttribute("y"))).size).toBe(1);
    expect(Number(firstRow[0].getAttribute("x")) + Number(firstRow[0].getAttribute("width"))).toBeLessThan(Number(firstRow[1].getAttribute("x")));
    expect(Number(labels[3].querySelector("rect")!.getAttribute("y"))).toBeGreaterThan(Number(firstRow[0].getAttribute("y")) + Number(firstRow[0].getAttribute("height")));
  });

  it("supports saved coaxMarks and generator operation keys; installation is not a print sketch", () => {
    expect(etkFigure({ type: "coaxCutTut", opKey: "coaxPrintLabel", fields: { coaxMarks: [{ text: "КБ1" }] } })).toContain(">×1<");
    expect(etkFigure({ type: "cutTut", tmplHint: "PRINT_MARK_LABEL", marks: [{ text: "КБ1", qty: 2 }] })).toContain(">×2<");
    expect(etkFigure({ type: "coaxInsTut", code: "INS_MARK_LABEL", fields: { coaxMarks: marks } })).not.toContain("data-mark-label");
    expect(etkFigure({ type: "coaxCutTut", code: "PRINT_MARK_LABEL" })).toContain("Надписи этикеток не заданы");
  });

  it("draws the real wire-label builder output when PRINT_MARK_LABEL replaces unavailable TP80E", () => {
    // From test_etk_wire_marks.wire_mark_config(), built with PRINT_MARK_LABEL: no fields.marks are emitted.
    const texts = ["XS1.1 to X2.2", "X2.2 to XS1.1", "XS1.2 to С1", "С1 to XS1.2"];
    const operation = { type: "cutTut", code: "PRINT_MARK_LABEL", fields: { markMedia: { kind: "tape", sizeMm: 9 } },
      result: texts.map((text) => ({ name: `${text} — 15 мм`, norm: "500", unit: "Шт." })) };
    const drawing = etkFigure(operation), document = new DOMParser().parseFromString(drawing, "image/svg+xml");
    const labels = [...document.querySelectorAll("[data-mark-label]")];
    expect(labels.map((label) => label.getAttribute("aria-label"))).toEqual(texts);
    expect(labels.map((label) => [...label.querySelectorAll("text")].at(-1)!.textContent)).toEqual(texts.map(() => "×500"));
    expect(document.querySelectorAll("rect")).toHaveLength(texts.length);
    expect(drawing).not.toMatch(/Надписи этикеток не заданы|#6b7c86|15 мм/);
  });

  it("preserves length-free result text and reads structured marking pieces when results are absent", () => {
    const output = etkFigure({ type: "cutTut", code: "PRINT_MARK_LABEL", result: [
      { name: "XS1.1 to X2.2 длинная надпись", norm: "25" },
    ] });
    expect(output).toContain('aria-label="XS1.1 to X2.2 длинная надпись"');
    expect(output).toContain(">×25<");
    const pieces = etkFigure({ type: "cutTut", code: "PRINT_MARK_LABEL", fields: { tutParts: [
      { art: "Маркировка «A6» 4/2мм", count: 3, len: "15" }, { name: "Маркировка «I3» 4/2мм", count: 4, len: "15" },
    ] } });
    expect(pieces).toContain('aria-label="A6"');
    expect(pieces).toContain('aria-label="I3"');
    expect(pieces).toContain(">×3<");
    expect(pieces).toContain(">×4<");
  });
});

describe("etkParams (шапка: Сторона А | Общие | Сторона В)", () => {
  const find = (items: ReadonlyArray<readonly [string, string, ...unknown[]]>) => Object.fromEntries(items.map(([label, value]) => [label, value]));

  it("fills both side columns of the crimp-both operation", () => {
    const params = etkParams({
      type: "cutWireCrimp", code: "CUT_WIRE+2crimp", fields: {
        lengthKd: "300мм", cutTolerance: "±5", strip: { a: true, b: true, lenA: "1,7", lenB: "2,5" },
        crimpEnds: [
          { ends: ["A"], art: "SSHL-002T-P0.2", wire: "UL1061", section: "30 AWG", applicator: "A4", crimpHeight: "0,44 - 0,48", pullForce: "5", strip: "1,7" },
          { ends: ["B"], art: "SXH-001T", wire: "UL1061", section: "30 AWG", applicator: "A2", crimpHeight: "0,60 - 0,75", pullForce: "9.8 - 39.2", strip: "2,5" },
        ],
      }, times: { operation_seconds: "4", setup_seconds: "3600" },
    });
    expect(params.sides.map((side) => side.title)).toEqual(["Сторона А", "Сторона В"]);
    expect(find(params.sides[0].items)).toEqual({
      "Терминал": "SSHL-002T-P0.2", "Аппликатор": "A4", "Высота обжима": "0,44–0,48 мм", "Отрыв": "≥ 5 Н", "Зачистка": "1,7 мм" });
    expect(find(params.sides[1].items)).toMatchObject({ "Терминал": "SXH-001T", "Аппликатор": "A2", "Отрыв": "9,8–39,2 Н", "Зачистка": "2,5 мм" });
    expect(find(params.common)).toEqual({
      "Длина реза": "300 мм", "Допуск реза": "±5 мм", "Внешний диаметр": "—", "Сечение жилы": "30 AWG", "Время": "4 с на шт. · подгот. 60 мин" });
  });

  it("jacketed cable on the rotor and at the connector: the jacket and the cores, two lines per side (owner 15.10)", () => {
    const strip = { a: true, b: true, lenA: "20", lenB: "20", coreA: "3,5", coreB: "" };
    const rotor = etkParams({ type: "cutWireStrip", code: "CUT_COAX+2strip", fields: { strip, wires: [{ name: "UL2575 26AWG", length: "400" }] } });
    expect(find(rotor.sides[0].items)).toEqual({ "Разделка оболочки": "20 мм", "Зачистка жил": "3,5 мм" });
    expect(find(rotor.sides[1].items)).toEqual({ "Разделка оболочки": "20 мм", "Зачистка жил": "нет в карте" });
    const byHand = etkParams({ type: "stripCable", code: "STRIP_CABLE", side: "A", fields: { strip: { a: true, b: false, lenA: "20", lenB: "", coreA: "3,5" } } });
    expect(byHand.sides.map((side) => [side.title, find(side.items)])).toEqual([["Сторона А", { "Разделка оболочки": "20 мм", "Зачистка жил": "3,5 мм" }]]);
    // Эскиз резки: у конца — оболочка и жилы.
    const svg = etkDrawWires({ type: "cutWireStrip", code: "CUT_COAX+2strip", fields: { strip, wires: [{ name: "UL2575 26AWG", length: "400" }] } });
    expect(svg).toContain(">20 мм, жилы 3,5 мм<");
    expect(svg).toContain(">20 мм, жилы ?<");
  });

  it("USB core strip on its own operation: only the «Зачистка жил» line, no empty jacket line (owner 26.10)", () => {
    const op = (side: "A" | "B", strip: Record<string, unknown>) => etkParams({ type: "stripCable", code: "STRIP_CABLE_usb_2.0", side, fields: { strip } });
    const a = op("A", { a: true, lenA: "", b: false, lenB: "", coreA: "3–4" });
    expect(a.sides.map((side) => [side.title, find(side.items)])).toEqual([["Сторона А", { "Зачистка жил": "3–4 мм" }]]);
    const b = op("B", { a: false, lenA: "", b: true, lenB: "", coreB: "3–4" });
    expect(b.sides.map((side) => [side.title, find(side.items)])).toEqual([["Сторона В", { "Зачистка жил": "3–4 мм" }]]);
  });

  it("one-side crimp: side В has only the strip length, a free end without strip has no column", () => {
    const fields = { applicator: "A19", strip: { a: true, b: true, lenA: "1,2", lenB: "3" },
      crimpEnds: [{ ends: ["A"], art: "SSH-003T-P0.2-H", wire: "W", section: "28 AWG", applicator: "A19", crimpHeight: "0,43 – 0,47", pullForce: "", strip: "1,2" }] };
    const params = etkParams({ type: "cutWireCrimp", code: "CUT_WIRE+1crimp", side: "A", fields });
    expect(params.sides.map((side) => side.title)).toEqual(["Сторона А", "Сторона В"]);
    expect(params.sides[1].items).toEqual([["Зачистка", "3 мм"]]);
    expect(find(params.sides[0].items)).toMatchObject({ "Высота обжима": "0,43–0,47 мм", "Отрыв": "нет в карте" });
    const bare = etkParams({ type: "cutWireCrimp", code: "CUT_WIRE+1crimp", side: "A", fields: { ...fields, strip: { a: true, b: false, lenA: "1,2", lenB: "" } } });
    expect(bare.sides.map((side) => side.title)).toEqual(["Сторона А"]);
  });

  it("a cut batch of two sections: crimp height, pull force and diameters a line per section, all lengths (713К.4, 16.10)", () => {
    const fields = {
      lengthKd: "130мм", strip: { a: true, b: false, lenA: "2,5", lenB: "" },
      wires: [{ art: "НВ4 0,12 синий", length: 130, outerDiameter: 1.3, conductorDiameter: 0.41 },
        { art: "НВ4 0,12 белый", length: 120, outerDiameter: 1.3, conductorDiameter: 0.41 },
        { art: "НВ4 0,5 красный", length: 120, outerDiameter: 1.8, conductorDiameter: 0.81 }],
      crimpEnds: [
        { ends: ["A"], art: "SYM-001T-P0.6", wire: "НВ4 0,12", section: "0,12 мм² (26 AWG)", applicator: "A7", crimpHeight: "0,80 - 0,90", pullForce: "14,7", strip: "2,5" },
        { ends: ["A"], art: "SYM-001T-P0.6", wire: "НВ4 0,5", section: "0,5 мм² (20 AWG)", applicator: "A7", crimpHeight: "", pullForce: "", strip: "2,5" }],
    };
    const params = etkParams({ type: "cutWireCrimp", code: "CUT_WIRE+1crimp", side: "A", fields });
    const side = Object.fromEntries(params.sides[0].items.map(([label, , rows]) => [label, rows]));
    expect(side["Аппликатор"]).toBeUndefined();
    expect(side["Высота обжима"]).toEqual([["0,12 мм² (26 AWG)", "0,80–0,90 мм"], ["0,5 мм² (20 AWG)", "нет в карте"]]);
    expect(side["Отрыв"]).toEqual([["0,12 мм² (26 AWG)", "≥ 14,7 Н"], ["0,5 мм² (20 AWG)", "нет в карте"]]);
    const common = Object.fromEntries(params.common.map(([label, value, rows]) => [label, rows ?? value]));
    expect(common["Длина реза"]).toBe("120 мм ×2, 130 мм ×1");
    expect(common["Внешний диаметр"]).toEqual([["0,12 мм² (26 AWG)", "1,3 мм"], ["0,5 мм² (20 AWG)", "1,8 мм"]]);
    expect(common["Диаметр жилы"]).toEqual([["0,12 мм² (26 AWG)", "0,41 мм"], ["0,5 мм² (20 AWG)", "0,81 мм"]]);
  });

  it("different wires in one contact: the diameters of each, by its name (23.12.2026)", () => {
    const joint = (section: string, wires: Array<Record<string, unknown>>) => Object.fromEntries(etkParams({ type: "prsTerm", side: "A", fields: {
      wires, crimpEnds: [{ ends: ["A"], art: "НВИ 2,5-4", wire: "НВ4", section, applicator: "M32", crimpHeight: "", pullForce: "200", strip: "5–6" }] },
    }).common.map(([label, value, rows]) => [label, rows ?? value]));
    const red = { art: "НВ4 1,5 красный", outerDiameter: 2.5, conductorDiameter: 1.29 }, black = { art: "НВ4 0,75 черный", outerDiameter: 2.1, conductorDiameter: 1.02 };
    for (const section of ["2,25 мм² (два провода)", ""]) { // the section of a joint; unknown — the card does not say who meets whom
      expect(joint(section, [red, black])).toMatchObject({
        "Внешний диаметр": [["НВ4 1,5 красный", "2,5 мм"], ["НВ4 0,75 черный", "2,1 мм"]],
        "Диаметр жилы": [["НВ4 1,5 красный", "1,29 мм"], ["НВ4 0,75 черный", "1,02 мм"]] });
    }
    // Colours of one size: one value, as before; a wire the base has no diameter of is not hidden behind the other.
    expect(joint("3 мм² (два провода)", [red, { ...red, art: "НВ4 1,5 синий" }])).toMatchObject({ "Внешний диаметр": "2,5 мм", "Диаметр жилы": "1,29 мм" });
    expect(joint("3 мм² (два провода)", [red, { art: "НВ4 1,5 синий" }])["Внешний диаметр"]).toEqual([["НВ4 1,5 красный", "2,5 мм"], ["НВ4 1,5 синий", "—"]]);
  });

  it("a norm calculated outside the maker's table says so beside the value (owner 10.12.2026, 713К.4 КБ1)", () => {
    const note = "расчётная: вне диапазона производителя, от 22 AWG +10 % — подтвердить на пробных образцах";
    const fields = {
      strip: { a: true, b: false, lenA: "2,5", lenB: "" },
      crimpEnds: [
        { ends: ["A"], art: "SYM-001T-P0.6", wire: "НВ4 0,12", section: "0,12 мм² (26 AWG)", applicator: "A7", crimpHeight: "0,80 - 0,90", pullForce: "14,7", strip: "2,5" },
        { ends: ["A"], art: "SYM-001T-P0.6", wire: "НВ4 0,5", section: "0,5 мм² (20 AWG)", applicator: "A7", crimpHeight: "0,99–1,10", pullForce: "63,7", strip: "2,5",
          crimpHeightNote: note, pullForceNote: "по сечению, как у других контактов JST" }],
    };
    const params = etkParams({ type: "cutWireCrimp", code: "CUT_WIRE+1crimp", side: "A", fields });
    const side = Object.fromEntries(params.sides[0].items.map(([label, , rows]) => [label, rows]));
    expect(side["Высота обжима"]).toEqual([["0,12 мм² (26 AWG)", "0,80–0,90 мм"], ["0,5 мм² (20 AWG)", `0,99–1,10 мм (${note})`]]);
    expect(side["Отрыв"]).toEqual([["0,12 мм² (26 AWG)", "≥ 14,7 Н"], ["0,5 мм² (20 AWG)", "≥ 63,7 Н (по сечению, как у других контактов JST)"]]);
    expect(etkCrimpEnds(fields)[0]).not.toHaveProperty("crimpHeightNote");
  });

  it("marks the tinned end and keeps side В of an issued ETK without lengths as «нет в карте»", () => {
    const issued = crimpTin({ strip: { a: true, b: false, lenA: "1,2", lenB: "" }, cutTolerance: "(+/-)1мм" });
    const params = etkParams(issued);
    expect(find(params.sides[1].items)).toEqual({ "Зачистка": "нет в карте (лужение)" });
    expect(find(params.common)["Допуск реза"]).toBe("±1 мм");
    expect(find(etkParams(crimpTin()).common)["Допуск реза"]).toBe("±3 мм");
  });

  it("reads wire diameters when the data has them", () => {
    const params = etkParams({ type: "cutWire", fields: { wires: [{ art: "МГТФ", outerDiameter: "1.2", conductorDiameter: "0.5" }] } });
    expect(find(params.common)).toMatchObject({ "Внешний диаметр": "1,2 мм", "Диаметр жилы": "0,5 мм" });
  });

  it("an operation without sides shows only «Общие»; legacy crimp fields stay there", () => {
    const params = etkParams({ type: "insMark", fields: { perItem: "2", params: "L = 300 мм", note: "из бухты" }, times: { operation_seconds: "6", setup_seconds: "120" } });
    expect(params.sides).toEqual([]);
    expect(params.common).toEqual([["На изделие", "2 шт."], ["Параметры", "L = 300 мм"], ["Примечание", "из бухты"], ["Время", "6 с на шт. · подгот. 2 мин"]]);
    expect(etkParams({ type: "prsTerm", fields: { applicator: "AP-1", crimpHeight: "" } }).common.slice(0, 2))
      .toEqual([["Аппликатор", "AP-1"], ["Высота обжима", "нет в карте"]]);
  });
});

/** 719К.2 КБ1, операция 1: резка 104 мм, сторона А обжата SSH-003T-P0.2-H на автомате, конец В облужен. */
function crimpTin(fields: Record<string, unknown> = {}, op: Record<string, unknown> = {}) {
  return {
    type: "cutWireCrimp", code: "CUT_WIRE+1crimp+tin", side: "A", connector: "обжим + лужение",
    components: [
      { art: "Силиконовый 28AWG черный", name: "Силиконовый 28AWG черный", norm: "10,4", unit: "М." },
      { art: "SSH-003T-P0.2-H", name: "Терминал", norm: "100", unit: "Шт." },
    ],
    fields: {
      cutTolerance: "±3 мм", lengthKd: "104мм", applicator: "A19", crimpHeight: "0,43 – 0,47",
      strip: { a: true, b: true, lenA: "1,2", lenB: "3" },
      wires: [{ name: "Силиконовый 28AWG черный", art: "Силиконовый 28AWG черный", qty: 2, length: 104, pins: [] }],
      ...fields,
    },
    ...op,
  };
}

describe("etkDrawWires — ends of the cut wire per automat combination", () => {
  const kinds = (operation: Record<string, unknown>) => {
    const ends = etkCutEnds(operation);
    return [ends.a.kind, ends.b.kind];
  };
  const marks = (svg: string) => [...svg.matchAll(/data-end="([AB]:\w+)"/g)].map((m) => m[1]);

  it("crimp A + tin B: terminal on A, tinned B with the tin strip length, L between wire tips", () => {
    const op = crimpTin();
    expect(etkCutEnds(op)).toEqual({
      a: { kind: "crimp", len: "1,2", terminal: "SSH-003T-P0.2-H" },
      b: { kind: "tin", len: "3", terminal: "" },
    });
    const svg = etkDrawWires(op);
    expect(new Set(marks(svg))).toEqual(new Set(["A:crimp", "B:tin"]));
    expect(svg).toContain(">1,2 мм<");
    expect(svg).toContain(">3 мм<");
    expect(svg).not.toContain(">?<");
    expect(svg).toContain("L = 104 мм ±3 мм");
    expect(svg).toContain("обжат терминал SSH-003T-P0.2-H");
    expect(svg).toContain(">лужение<");
    expect(svg).toContain("#c9ced3"); // припой, а не медь на конце В
  });

  it("crimp A only: terminal on A, B as the strip field says", () => {
    const bare = crimpTin({ strip: { a: true, b: false, lenA: "3,5", lenB: "" } }, { code: "CUT_WIRE+1crimp", connector: "обжим" });
    expect(kinds(bare)).toEqual(["crimp", "none"]);
    expect(marks(etkDrawWires(bare))).toEqual(["A:crimp"]);
    const stripped = crimpTin({ strip: { a: true, b: true, lenA: "3,5", lenB: "5" } }, { code: "CUT_WIRE+1crimp" });
    expect(kinds(stripped)).toEqual(["crimp", "strip"]);
    expect(etkDrawWires(stripped)).toContain(">5 мм<");
    expect(etkDrawWires(stripped)).not.toContain("лужение");
  });

  it("crimp B side and crimp A+B: the terminal is drawn on the crimped side(s)", () => {
    expect(kinds(crimpTin({}, { code: "CUT_WIRE+1crimp", side: "B" }))).toEqual(["strip", "crimp"]);
    const both = crimpTin({}, { code: "CUT_WIRE+2crimp" });
    expect(kinds(both)).toEqual(["crimp", "crimp"]);
    expect(new Set(marks(etkDrawWires(both)))).toEqual(new Set(["A:crimp", "B:crimp"]));
  });

  it("tin both and strip only", () => {
    const tinBoth = { type: "cutWireStrip", code: "CUT_WIRE+2tin", fields: {
      strip: { a: true, b: true, lenA: "3", lenB: "3" }, wires: [{ art: "ПВ3", qty: 1, length: 300 }] } };
    expect(kinds(tinBoth)).toEqual(["tin", "tin"]);
    expect(new Set(marks(etkDrawWires(tinBoth)))).toEqual(new Set(["A:tin", "B:tin"]));
    const strip = { type: "cutWireStrip", code: "CUT_WIRE+2strip", fields: {
      strip: { a: true, b: true, lenA: "5", lenB: "5" }, wires: [{ art: "ПВ3", qty: 1, length: 300 }] } };
    expect(kinds(strip)).toEqual(["strip", "strip"]);
    const svg = etkDrawWires(strip);
    expect(new Set(marks(svg))).toEqual(new Set(["A:strip", "B:strip"]));
    expect(svg).not.toContain("лужение");
    expect(svg).not.toContain("обжат");
    expect(kinds({ type: "cutWire", code: "CUT_WIRE_auto", fields: { wires: [{ art: "ПВ3" }] } })).toEqual(["none", "none"]);
  });
});

describe("etkDrawWires — a cut batch of mixed lengths (owner 17.10, 713К.4 X5/X6: «тут один чёрный 200 мм»)", () => {
  const wire = (art: string, length: number, qty = 1) => ({ name: art, art, qty, length, pins: [] });
  const batch = (wires: unknown[], cutTolerance = "±3 мм") => ({
    type: "cutWireCrimp", code: "CUT_WIRE+1crimp", side: "B",
    components: [{ art: "T-DS1071-SC600", name: "Терминал", norm: "2000", unit: "Шт." }],
    fields: { cutTolerance, lengthKd: "180 мм ×3, 200 мм ×1", strip: { a: true, b: true, lenA: "5", lenB: "2,5" }, wires },
  });
  const marks = (svg: string) => [...svg.matchAll(/data-end="([AB]:\w+)"/g)].map((m) => m[1]);
  const dims = (svg: string) => [...svg.matchAll(/data-cut-length="(\d*)">.*?<text[^>]*>([^<]*)<\/text>/g)].map((m) => m[2]);

  it("draws a dimension line per length with its count, shorter wires shorter", () => {
    const op = batch([wire("НВ4 0,2 красный", 180), wire("НВ4 0,2 красный", 180), wire("НВ4 0,2 черный", 180), wire("НВ4 0,2 черный", 200)]);
    const svg = etkDrawWires(op);
    expect(dims(svg)).toEqual(["L = 180 мм ±3 мм · 3 шт.", "L = 200 мм ±3 мм · 1 шт."]);
    expect(svg).not.toContain("L = 180 мм ±3 мм<");
    expect(marks(svg)).toEqual(["A:strip", "B:crimp", "A:strip", "B:crimp", "A:strip", "B:crimp", "A:strip", "B:crimp"]);
    const widths = [...svg.matchAll(/<rect x="[\d.]+" y="[\d.]+" width="([\d.]+)" height="8"/g)].map((m) => Number(m[1]));
    expect(widths).toHaveLength(4);
    expect(widths[0]).toBe(widths[2]);
    expect(widths[3]).toBeGreaterThan(widths[0]);
    expect(etkParams(op).common).toContainEqual(["Длина реза", "180 мм ×3, 200 мм ×1"]);
  });

  it("takes each length's own tolerance, counts wire qty and draws every wire on its own compact row", () => {
    const many = [wire("ПВ3 красный", 600), ...Array.from({ length: 9 }, () => wire("ПВ3 черный", 150)), wire("ПВ3 синий", 300, 2)];
    const svg = etkDrawWires(batch(many, "150, 300 мм ±3 мм; 600 мм ±5 мм"));
    expect(dims(svg)).toEqual(["L = 150 мм ±3 мм · 9 шт.", "L = 300 мм ±3 мм · 2 шт.", "L = 600 мм ±5 мм · 1 шт."]);
    expect(svg.match(/height="8" rx="2.5"/g)).toHaveLength(11);
    expect(svg).not.toContain("и ещё");
  });

  it("is compact: ten wires take about 24 units a row, text is at least 11 units, every wire is drawn", () => {
    const ten = Array.from({ length: 10 }, (_, i) => wire(`НВ4 0,2 провод ${i}`, 160));
    const svg = etkDrawWires(batch(ten));
    const height = Number(svg.match(/viewBox="0 0 \d+ (\d+)"/)![1]);
    expect(height).toBeLessThan(10 * 26 + 80);
    expect([...svg.matchAll(/font-size="([\d.]+)"/g)].every((m) => Number(m[1]) >= 11)).toBe(true);
    expect(svg.match(/height="8" rx="2.5"/g)).toHaveLength(10);
    expect(svg).toContain(">5 мм<");
    expect(svg).toContain(">2,5 мм<");
  });

  it("names the ends in the headers with Latin letters and keeps the letter out of the cells", () => {
    const svg = etkDrawWires(batch([wire("НВ4 0,2 красный", 180)]));
    expect(svg).toContain(">Конец A<");
    expect(svg).toContain(">Конец B<");
    expect(svg).not.toMatch(/>[AB] \d/);
  });

  it("a group of several wires gets a plain bracket without arrowheads, one wire gets only the label", () => {
    const several = etkDrawWires(batch([wire("ПВ3 красный", 180), wire("ПВ3 черный", 180)]));
    const bracket = several.match(/<path data-role="dimension"[^>]*>/)![0];
    expect(bracket).not.toContain("marker");
    expect(bracket).toMatch(/d="M607,[\d.]+ H612 V[\d.]+ H607"/);
    const one = etkDrawWires(batch([wire("ПВ3 красный", 180)]));
    expect(one).not.toContain('data-role="dimension"');
    expect(one).toContain("L = 180 мм ±3 мм");
  });

  it("a long name stays whole and inside its column: no squeeze when it fits, a squeeze to the column when it does not", () => {
    const fits = etkDrawWires(batch([wire("НВ-4 0,35 оранжевый", 180, 11)]));
    expect(fits).toContain(">НВ-4 0,35 оранжевый × 11<");
    expect(fits).not.toContain("textLength");
    const long = "НВ-4 0,35 бело-коричневый × 12";
    const svg = etkDrawWires(batch([wire("НВ-4 0,35 бело-коричневый", 180, 12)]));
    expect(svg).toContain(`>${long}<`);
    expect(svg).toMatch(/<text x="20"[^>]*textLength="150"[^>]*>НВ-4 0,35 бело-коричневый × 12</);
    expect(etkDrawWires(batch([wire("НВ4 0,2 красный", 180)]))).not.toContain("textLength");
  });

  it("past the row limit says how many wires are not drawn", () => {
    const svg = etkDrawWires(batch(Array.from({ length: 45 }, (_, i) => wire(`ПВ3 ${i}`, 100))));
    expect(svg.match(/height="8" rx="2.5"/g)).toHaveLength(40);
    expect(svg).toContain("и ещё 5 проводов");
  });

  it("one length stays one dimension in the operation's order", () => {
    const svg = etkDrawWires(batch([wire("НВ4 0,2 красный", 180), wire("НВ4 0,2 черный", 180)]));
    expect(svg).toContain("L = 180 мм ±3 мм");
    expect(svg).not.toContain("data-cut-length");
    expect(svg).not.toContain("шт.");
  });
});

describe("etkDraw* sketches", () => {
  it("colours wires by name and draws cut wires with the length dimension", () => {
    expect(etkWireColor("ПВ3 красный")).toBe("#d7322d");
    expect(etkWireColor("ПВ3")).toBe("#6b7c86");
    const svg = etkDrawWires({ type: "cutWire", fields: { cutTolerance: "±5", strip: { a: true, lenA: "6" },
      wires: [{ art: "ПВ3 <черный>", qty: 2, length: 300 }] } });
    expect(svg).toContain("<svg");
    expect(svg).toContain("L = 300 мм ±5 мм");
    expect(svg).toContain(">6 мм<");
    expect(etkTolerance("(+/-)1мм")).toBe("±1 мм");
    expect(etkTolerance("±0.5")).toBe("±0,5 мм");
    expect(etkTolerance("+0,5/-1 мм")).toBe("+0,5/-1 мм");
    expect(svg).toContain("ПВ3 &lt;черный&gt; × 2");
    expect(etkDrawWires({ type: "prsTerm", fields: { wires: [{ art: "x" }] } })).toBe("");
  });

  it("draws the coax strip steps or says the base has no sizes", () => {
    expect(etkDrawCoax({ fields: { coax: { cable: "RG-174", l1: "3", l2: "5", l3: "9", d1: "0,5" } } })).toContain("L3 = 9 мм");
    expect(etkDrawCoax({ fields: { coax: { connector: "SMA", l2: "5" } } })).toContain("Размеров разделки нет в базе коакса для SMA");
    expect(etkDrawCoax({ fields: { coax: { cable: "RG-174", l1: "3", l2: "5", l3: "9" } } })).not.toContain("Сторона А");
  });

  it("draws any combination of L1–L3 and leaves out the absent layers and their dimensions", () => {
    const draw = (l: Record<string, string>) => etkDrawCoax({ fields: { coax: { cable: "RG-316", ...l } } });
    const bands = (svg: string) => [...svg.matchAll(/data-band="(\w+)"/g)].map((m) => m[1]).sort();
    const full = draw({ l1: "3", l2: "6", l3: "9" });
    expect(bands(full)).toEqual(["braid", "conductor", "dielectric", "jacket"]);
    ["L1 = 3 мм", "L2 = 6 мм", "L3 = 9 мм"].forEach((t) => expect(full).toContain(t));
    const clamp = draw({ l1: "3", l2: "6", l3: "" });
    expect(bands(clamp)).toEqual(["braid", "conductor", "jacket"]);
    expect(clamp).toContain("L2 = 6 мм");
    expect(clamp).not.toContain("L3 =");
    const twist = draw({ l1: "3", l2: "", l3: "9" });
    expect(bands(twist)).toEqual(["conductor", "dielectric", "jacket"]);
    expect(twist).toContain("L3 = 9 мм");
    expect(twist).not.toContain("L2 =");
    const only = draw({ l1: "3" });
    expect(bands(only)).toEqual(["conductor", "jacket"]);
    expect(only).toContain("L1 = 3 мм");
    expect(only).not.toMatch(/L[23] =/);
    expect(draw({ l1: "", l2: "6" })).toContain("Размеров разделки нет");
    const flush = draw({ l3: "21,25" });
    expect(bands(flush)).toEqual(["braid", "jacket"]);
    expect(flush).toContain("L3 = 21,25 мм");
    expect(flush).toContain("заподлицо с торцом");
    expect(flush).not.toMatch(/L[12] =/);
  });

  it("draws both ends of a cut with stripping on the machine, each with its side", () => {
    const drawn = etkDrawCoax({ type: "coaxCut", fields: {
      coax: { cable: "RG-316", connector: "MMCX", l1: "1,8", l2: "4,5", l3: "10" },
      coaxB: { cable: "RG-316", connector: "N", l1: "3", l2: "6", l3: "9" },
    } });
    expect(drawn.match(/<svg/g)).toHaveLength(1);
    expect(drawn).toContain("А — MMCX");
    expect(drawn).toContain("В — N");
    expect(drawn).toContain('data-part="break"');
    expect(drawn).toContain('>10</text>');
    expect(drawn).toContain('>9</text>');
  });

  it("draws the crimp only for prsTerm with the crimp height field", () => {
    const checks = { steps: [{ kind: "Контроль", text: "Измерить высоту обжима по жиле микрометром." }, { kind: "Контроль", text: "Испытание на разрыв: усилие отрыва не менее нормы." }] };
    const missing = etkDrawCrimp({ type: "prsTerm", card: checks, fields: { crimpHeight: "", pullForce: "" } });
    expect(missing).toContain("Высота обжима по жиле: ⚠ нет нормы");
    expect(missing).toContain("Отрыв: ⚠ нет нормы");
    expect(missing).toContain("<title>Нет нормы обжима в справочнике терминалов для этого сечения</title>");
    expect(missing).not.toMatch(/БД\.|нет в БД|>Отрыв: —</);
    expect(etkDrawCrimp({ type: "prsTerm", fields: { crimpHeight: "", pullForce: "40" } })).toContain("Отрыв: ≥ 40 Н<");
    expect(etkDrawCrimp({ type: "prsTerm", fields: {} })).toBe("");
  });

  it("warns «нет нормы» only for a parameter the card measures; the unmeasured one is not drawn", () => {
    // Предизолированный наконечник: в карте только усилие отрыва и осмотр, высоту не меряют.
    const card = { steps: [{ kind: "Контроль", text: "Испытание на разрыв: усилие отрыва не менее нормы." }, { kind: "Контроль", text: "ВИЗУАЛЬНЫЙ КОНТРОЛЬ: оболочка не повреждена." }] };
    const svg = etkDrawCrimp({ type: "prsTerm", card, fields: { crimpHeight: "", pullForce: "" } });
    expect(svg).toContain("Отрыв: ⚠ нет нормы");
    expect(svg).not.toContain("Высота обжима");
    expect(svg).not.toContain('data-role="extension"');
    const none = etkDrawCrimp({ type: "prsTerm", card: { steps: [{ kind: "Контроль", text: "Осмотр." }] }, fields: { crimpHeight: "", pullForce: "" } });
    expect(none).not.toContain("нет нормы");
    expect(none).not.toContain("Отрыв");
    // Норма есть — подпись остаётся, меряют её или нет.
    expect(etkDrawCrimp({ type: "prsTerm", fields: { crimpHeight: "0,9", pullForce: "" } })).toContain("Высота обжима по жиле: 0,9 мм");
  });

  it("marks a calculated crimp norm with «расч.» next to the value and leaves a table norm unmarked", () => {
    const calc = etkDrawCrimp({ type: "prsTerm", fields: { crimpHeight: "1,05", pullForce: "30", crimpEnds: [
      { ends: ["A"], art: "X", crimpHeight: "1,05", pullForce: "30", crimpHeightNote: "расчётная: ближайшее сечение +10 %" }] } });
    expect(calc).toContain("Высота обжима по жиле: 1,05 мм расч.<");
    expect(calc).toContain("Отрыв: ≥ 30 Н<");
    expect(etkDrawCrimp({ type: "prsTerm", fields: { crimpHeight: "1,05", pullForce: "30" } })).not.toContain("расч.");
  });
  it("does not mark the shown norm as calculated when the note belongs to another section's entry", () => {
    const svg = etkDrawCrimp({ type: "prsTerm", fields: { crimpHeight: "0,90", pullForce: "34,3", crimpEnds: [
      { ends: ["A"], art: "X", section: "0,35", crimpHeight: "0,90", pullForce: "34,3" },
      { ends: ["A"], art: "X", section: "0,5", crimpHeight: "0,99–1,10", pullForce: "63,7", crimpHeightNote: "расчётная: ближайшее сечение +10 %" }] } });
    expect(svg).toContain("Высота обжима по жиле: 0,90 мм<");
    expect(svg).not.toContain("расч.");
  });

  it("writes «L: нет в карте» on the wire cut figure for wires without a length", () => {
    const svg = etkDrawWires({ type: "cutWire", fields: { wires: [{ name: "ПВАМ 0,5 черный", art: "ПВАМ 0,5 черный", qty: 2 }] } });
    expect(svg).toContain("L: нет в карте");
    expect(svg).not.toContain("по КД");
  });

  it("writes the twist pitch from the card or «шаг: нет в карте», never «по КД»", () => {
    const pairs = "1) красный + черный";
    expect(etkDrawTwist({ fields: { twist: { pairs } } })).toContain("шаг: нет в карте");
    expect(etkDrawTwist({ fields: { twist: { pairs, pitch: "25" } } })).toContain("шаг 25 мм");
  });

  it("wraps the connector summary under the top view so it is not cut by the right edge", () => {
    const small = { ...housing, title: "Connfly DS1071 (Dupont 2,54)", n: 3, cols: 3, grid: [[1, 2, 3]], pitch: 2.54, conf: "high" };
    const svg = etkDrawPinout({ type: "insTerm", housing: small, fields: { wires: [{ art: "синий", pins: [1] }] } });
    const lines = [...svg.matchAll(/<text x="545"[^>]*>([^<]*)<\/text>/g)].map((match) => match[1]);
    expect(lines.join(" ")).toContain("Connfly DS1071 (Dupont 2,54) · 2,54 мм · 3 конт.");
    expect(lines.length).toBeGreaterThan(2); // подпись «вид сверху…» и сводка в две строки и больше
    expect(Math.max(...lines.map((line) => line.length))).toBeLessThanOrEqual(31);
  });

  it("wraps a long housing caption inside the figure and shifts the drawing down", () => {
    const long = { ...housing, art: "SMP-04V-BC", title: "JST SM (розетка), серия с длинным названием для проверки переноса подписи", n: 4, cols: 4, grid: [[1, 2, 3, 4]], pitch: 2.5, conf: "high", body: null,
      roof: { kind: "latch", at: "ends", src: "JST" }, mate: { lock: "catch" } } as unknown as EtkHousing;
    const svg = etkDrawPinout({ type: "insTerm", housing: long, fields: { wires: [{ art: "синий", pins: [1] }] } });
    const lines = [...svg.matchAll(/<text x="20" y="(?:16|28)" font-size="11" fill="#5f7470">([^<]*)</g)].map((hit) => hit[1]);
    expect(lines.length).toBeGreaterThan(1);
    lines.forEach((line) => expect(Array.from(line).length).toBeLessThanOrEqual(100));
    expect(lines.join(" ")).toContain("вид со стороны проводов");
    const short = etkDrawPinout({ type: "insTerm", housing, fields: { wires: [{ art: "синий", pins: [1] }] } });
    expect(short.match(/<text x="20" y="28" font-size="11"/g) ?? []).toHaveLength(0);
  });

  it("names the housing cavities without a wire «пусто» in the legend, only when the cavity count is known", () => {
    const four = { ...housing, n: 4, cols: 4, grid: [[1, 2, 3, 4]] };
    const svg = etkDrawPinout({ type: "insTerm", housing: four, fields: { wires: [{ art: "синий", pins: [1, 3] }] } });
    expect(svg).toContain("конт. 2 — пусто");
    expect(svg).toContain("конт. 4 — пусто");
    expect(svg).not.toContain("конт. 1 — пусто");
    const unknown = etkDrawPinout({ type: "insTerm", housing: { ...housing, n: undefined }, fields: { wires: [{ art: "синий", pins: [1] }] } });
    expect(unknown).not.toContain("пусто");
  });
  it("many empty cavities are one line «пусто: 2–4, 7, 9» under the legend, not a row each", () => {
    const ten = { ...housing, n: 10, cols: 10, grid: [[1, 2, 3, 4, 5, 6, 7, 8, 9, 10]] };
    const svg = etkDrawPinout({ type: "insTerm", housing: ten, fields: { wires: [{ art: "красный", pins: [1, 5, 6, 8] }] } });
    expect(svg).toContain("пусто: 2–4, 7, 9, 10");
    expect(svg).not.toContain("конт. 2 — пусто");
  });


  it("draws the pinout, the housing op and the twist", () => {
    expect(etkDrawPinout({ type: "prsTerm", connector: "XS1", fields: { pinout: true, wires: [{ art: "красный", pins: [2] }] } }))
      .toContain("конт. 2 — красный");
    expect(etkDrawPinout({ type: "insTerm", housing, fields: { wires: [{ art: "синий", pins: [1] }] } }))
      .toContain("XHP-2 · JST XH, шаг 2,5 мм · вид со стороны проводов, защёлка сверху");
    // Прямоугольный корпус — ещё и та же картинка, развёрнутая видом сверху: провод контакта 1 виден на торце снизу.
    const op = etkDrawPinout({ type: "insTerm", housing, fields: { wires: [{ art: "синий", pins: [1] }] } });
    expect(op).toContain("вид сверху, провода снизу");
    expect(op.match(/fill="#2463c7"/g)?.length).toBeGreaterThanOrEqual(3);
    expect(etkDrawTwist({ fields: { twist: { pitch: "20", pairs: "1) красный + черный" } } })).toContain("шаг 20 мм");
    // Order of renderEtk_: prsTerm never takes the pinout, it takes the crimp.
    expect(etkFigure({ type: "prsTerm", fields: { crimpHeight: "1", pinout: true, wires: [{ art: "a", pins: [1] }] } })).toContain("обжим по жиле");
  });

  it("shows the other end of each wire in the housing legend and lists the connections", () => {
    const links = [{ pin: 3, wire: "черный", dir: "from", peer: { end: "А1", pin: 1 } }, { pin: 1, wire: "черный", dir: "from", peer: { end: "А1", pin: 2 } }];
    const svg = etkDrawPinout({ type: "insTerm", housing, fields: { wires: [{ art: "черный", pins: [3, 1] }], links } });
    expect(svg).toContain("конт. 1 — черный <tspan font-weight=\"700\" fill=\"#00554f\">← А1:2</tspan>");
    expect(svg).toContain("конт. 3 — черный <tspan font-weight=\"700\" fill=\"#00554f\">← А1:1</tspan>");
    // Обозначение по КД главнее ключа; у физической схемы конец — объект, а не строка (не «[object Object]»).
    const named = [{ pin: 1, wire: "черный", dir: "to", peer: { end: "В1", conn: "999-B", label: "X5", pin: 2 } },
      { pin: 3, wire: "черный", dir: "to", peer: { end: { idx: 0, unit: 1, side: "B" }, kind: "pin", epId: "e2", conn: "999-B", label: "X6", pin: 4 } }];
    const legend = etkDrawPinout({ type: "insTerm", housing, fields: { wires: [{ art: "черный", pins: [3, 1] }], links: named } });
    expect(legend).toContain("→ X5:2");
    expect(legend).toContain("→ X6:4");
    expect(legend).not.toContain("object");
    expect(etkConnectionRows([
      { wire: "черный", from: { end: "А1", conn: "SHR-06V-S-B", label: "", pin: 1 }, to: { end: "В1", conn: "SHR-06V-S-B", label: "GIMBAL", pin: 3 } },
      "мусор",
    ])).toEqual([["1", "черный", "А1 · SHR-06V-S-B", "1", "В1 GIMBAL · SHR-06V-S-B", "3"]]);
    expect(etkConnectionRows(undefined)).toEqual([]);
  });

  it("draws the harness scheme only from two nodes", () => {
    expect(etkDrawHarness({ nodes: [{ id: "A", conn: "A" }], edges: [] })).toBe("");
    const svg = etkDrawHarness({
      nodes: [{ id: "XHP-2", conn: "XHP-2", side: "A", depth: 0, housing }, { id: "Сростки", conn: "Сростки ×1", kind: "splice", depth: 1 }],
      edges: [{ from: "XHP-2", to: "Сростки", wires: ["красный"], count: 2, length: 300 }],
    });
    expect(svg).toContain("2 пров. · 300 мм");
    expect(svg).toContain(">JST XH · 2,5 мм<");
    expect(svg).toContain(">2 конт. · сторона А<");
  });
});

describe("etkPrint with sketches (etkPrintHtml_)", () => {
  it("puts the harness on the cover and each operation's sketch on its page", () => {
    const card = { id: "t", project: "P-1", item_index: "01", product_name: "Жгут", revision: 1, document: {
      topology: { nodes: [{ id: "A", conn: "A", depth: 0 }, { id: "B", conn: "B", depth: 1 }], edges: [{ from: "A", to: "B", wires: ["x"], count: 1, length: 0 }] },
      operations: [{ position: 1, code: "CUT_WIRE_auto", type: "cutWire", fields: { wires: [{ art: "ПВ3", qty: 1, length: 100 }] } }],
    } } as unknown as ProjectTechcard;
    const html = buildPrintDocumentHtml("ТК", etkPrintPages(card, []));
    expect(html).toContain("<h2>Схема жгута</h2><div class=\"fig\"><svg");
    expect(html).toContain('data-cut-length="100"');
    expect(html).not.toContain("Таблица соединений");
    (card.document as Record<string, unknown>).connections = [{ wire: "x", from: { end: "А1", conn: "A", pin: 1 }, to: { end: "В1", conn: "B", pin: 3 } }];
    // Таблица соединений есть — на титуле схема связей Э4 вместо схемы жгута и плоской таблицы (владелец 14.10).
    const linked = buildPrintDocumentHtml("ТК", etkPrintPages(card, []));
    expect(linked).toMatch(/<h2>Схема связей<\/h2>[\s\S]*data-end="А1"[\s\S]*data-end="В1"[\s\S]*data-a="А1·1" data-b="В1·3"/);
    expect(linked).not.toContain("<h2>Таблица соединений</h2>");
    expect(linked).not.toContain("<h2>Схема жгута</h2>");
  });
});

describe("coax operation sketches (796К.2 КБ1, owner 15.10: «эскизов нет»)", () => {
  const end = { cable: "RG316", connector: "MMCX-Male RG316", l1: "1,8", l2: "4,5", l3: "10", side: "А", pinType: "пайка" };

  it("draws every coax operation from its own data", () => {
    const cut = etkFigure({ type: "coaxCut", components: [{ art: "RG316", norm: "20,2", unit: "М." }], fields: { lengthKd: "1010мм", cutTolerance: "±8 мм" } });
    expect(cut).toContain("L = 1010 мм ±8 мм");
    expect(cut).toContain("RG316");
    const tut = etkFigure({ type: "coaxCutTut", components: [{ art: "ТУТ 5/2,5мм, черная", norm: "40", unit: "Шт." }], fields: { lengthKd: "20мм" } });
    expect(tut).toContain("L = 20 мм");
    expect(tut).toContain("на партию: 40 шт");
    const pin = etkFigure({ type: "coaxPin", fields: { coaxEnd: end } });
    expect(pin).toContain("Сторона А · MMCX-Male RG316");
    expect(pin).toContain("Центральный контакт: припаять на жилу"); // пол в данных не задан — контакт нейтральный
    expect(pin).toContain("L1 = 1,8 мм · L2 = 4,5 мм · L3 = 10 мм");
    expect(etkFigure({ type: "coaxHousing", fields: { coaxEnd: { ...end, side: "В", connector: "N-111L" } } })).toContain("Сторона В · N-111L");
    const parts = { kind: "tube", name: "ТУТ 5/2,5мм, черная", count: 2, cable: "RG316", length: "20" };
    expect(etkFigure({ type: "coaxInsTut", fields: { coaxParts: parts } })).toContain("Надеть: ТУТ 5/2,5мм, черная × 2");
    expect(etkFigure({ type: "coaxHeat", fields: { coaxParts: parts } })).toContain("Усадить: ТУТ 5/2,5мм, черная × 2");
    expect(etkFigure({ type: "coaxShield", fields: { coaxParts: { ...parts, kind: "sleeve", name: "" } } })).toContain("обжать шестигранником");
    for (const svg of [cut, tut, pin]) expect(svg).not.toMatch(/undefined|NaN/);
  });

  it("clamp shield (прижимной, owner 19.10): the housing sketch shows the braid on the cone and the tightened nut, the put-on shows the clamp set — no sleeve, no crimp", () => {
    const clamp = { ...end, connector: "N-112B", shield: "прижим" };
    const housing = etkFigure({ type: "coaxHousing", fields: { coaxEnd: clamp } });
    expect(housing).toContain("оплётка зажата кольцом");
    expect(housing).toContain("гайка затянута");
    expect(housing).toContain("шайба и уплотнитель");
    expect(housing).not.toMatch(/undefined|NaN|втулк|шестигранник/);
    // Тот же корпус без «прижим» — прежний вид SMA в разрезе, без зажимного кольца.
    expect(etkFigure({ type: "coaxHousing", fields: { coaxEnd: end } })).not.toContain("оплётка зажата кольцом");
    const parts = { kind: "sleeve", name: "Втулка", count: 2, cable: "RG316", length: "", clampSides: ["А"],
      ends: [{ ...end, shield: "прижим" }, { ...end, side: "В", shield: "обжим" }] };
    const putOn = etkFigure({ type: "coaxInsSleeve", fields: { coaxParts: parts } });
    expect(putOn).toContain("data-part=\"clamp-set\"");
    expect(putOn).toContain("гайка, шайба, уплотнитель, кольцо");
    expect(putOn).toContain("data-part=\"sleeve\"");  // обжимной конец В — по-прежнему втулка
    expect(putOn).not.toMatch(/undefined|NaN/);
  });

  it("keeps the strip sketch for stripping and draws nothing without data", () => {
    expect(etkFigure({ type: "coaxStrip", fields: { coax: end } })).toContain("L1 = 1,8 мм");
    expect(etkFigure({ type: "coaxPin", fields: {} })).toBe("");
    // Резка без длины — «L: нет в карте», а не пустой размер и не «по КД».
    expect(etkFigure({ type: "coaxCut", fields: {} })).toContain("L: нет в карте");
    expect(etkFigure({ type: "coaxCut", fields: {} })).not.toContain("по КД");
  });
});

describe("cut of tubes (owner 16.10, 713К.4 КБ1: no picture)", () => {
  const cut = { type: "cutTut", code: "CUT_TUT_short", result: [{ name:
    "Трубки нарезаны: ТТК 8/2мм, черная — 3 шт по 15 мм; ТТК 12/4мм, черная — 2 шт по 25 мм; Маркировка «5» — 4 шт по 12 мм", norm: "3", unit: "шт" }] };

  it("reads the pieces from the result: kind, count, length", () => {
    expect(etkTubePieces(cut)).toEqual([
      { label: "ТТК 8/2мм", count: 3, len: "15", name: "ТТК 8/2мм, черная" }, { label: "ТТК 12/4мм", count: 2, len: "25", name: "ТТК 12/4мм, черная" }, { label: "Маркировка «5»", count: 4, len: "12" },
    ]);
    expect(etkTubePieces({ type: "cutTut", result: [{ name: "Трубка ТТК 3/1 нарезана: 2 шт по 120 мм; 2 шт по 110 мм" }] }))
      .toEqual([{ label: "ТТК 3/1", count: 2, len: "120" }, { label: "ТТК 3/1", count: 2, len: "110" }]);
    // Результат строкой на вид и длину («ТТК 8/2мм, черная — 15 мм», 1500 шт на партию).
    expect(etkTubePieces({ type: "cutTut", result: [{ name: "ТТК 8/2мм, черная — 15 мм", norm: "1500", unit: "шт." }, { name: "ТТК 4,8/1,6мм — 20 мм", norm: "30" }] }))
      .toEqual([{ label: "ТТК 8/2мм", count: 1500, len: "15", perBatch: true, name: "ТТК 8/2мм, черная" }, { label: "ТТК 4,8/1,6мм", count: 30, len: "20", perBatch: true }]);
    // Данные сервера (`tutParts`) главнее текста.
    expect(etkTubePieces({ ...cut, fields: { tutParts: [{ art: "ТТК 5/2", count: 1, len: "40" }] } })).toEqual([{ label: "ТТК 5/2", count: 1, len: "40" }]);
  });

  it("draws a dark bar per kind with «вид ×число · длина» and goes into the sketch, the ПФ thumbnail and the print", () => {
    const svg = etkDrawTubeCut(cut);
    expect(svg).toContain("ТТК 8/2мм ×3 · 15 мм");
    expect(svg).toContain("ТТК 12/4мм ×2 · 25 мм");
    expect(svg.match(/<rect /g)?.length).toBeGreaterThanOrEqual(6);
    // Лист «У станка» рисует резку трубок по рендеру 09 (etkFigures.ts); прежняя планка остаётся в блоке «Результат».
    expect(etkFigure(cut)).toContain('data-fig="tubecut"');
  });

  it("marking op PRINT_MARK_TUBE (old code INS_MARK_TUBE_AUTO in issued ETKs too): light tubes with the printed text ON the tube, no dark fill (owner 17.10)", () => {
    const mark = { type: "cutTut", code: "PRINT_MARK_TUBE", result: [{ name: "Трубки нарезаны: Маркировка «5» — 4 шт по 15 мм; Маркировка «I3» — 2 шт по 15 мм; Маркировка «C» — 3 шт по 20 мм; Маркировка «A6» — 1 шт по 12 мм" }] };
    const svg = etkDrawTubeCut(mark);
    for (const text of ["5", "I3", "C", "A6"]) expect(svg).toContain(`font-weight="700" fill="#17272b">${text}</text>`);
    expect(svg).toContain("Маркировка «5» ×4 · 15 мм");
    expect(svg).toContain('fill="#fbfaf5"');
    expect(svg).not.toContain("#3b4147");
    expect(etkFigure(mark)).toBe(svg);
    expect(etkDrawTubeCut({ ...mark, code: "INS_MARK_TUBE_AUTO" })).toBe(svg);
    expect(etkMarkText("Маркировка «I3»")).toBe("I3");
    expect(etkMarkText("Маркировка \"C\" 4/2мм")).toBe("C");
    // Резка обычной трубки (другая карта) остаётся тёмной планкой.
    expect(etkDrawTubeCut({ ...mark, code: "CUT_TUT_short" })).toContain("#3b4147");
  });

  it("draws nothing for other operations or a result that is not a tube list", () => {
    expect(etkDrawTubeCut({ type: "cutWire", result: cut.result })).toBe("");
    expect(etkDrawTubeCut({ type: "cutTut", result: [{ name: "ТУТ" }] })).toBe("");
    expect(etkDrawTubeCut({ type: "cutTut", result: [{ name: "Оплётка нарезана: 2 шт по 120 мм" }] })).toBe("");
  });
});


describe("FAKRA cut parameters and strip sketches", () => {
  const end = { connector: "59K13O-1M4A4", cable: "RTK 031", l1: "3,0", l2: "4,6", l3: "9,7", dimensionOrder: "XYZ" };
  it("draws distances from the tip and keeps the raw X/Y/Z source out of the presentation", () => {
    const operation = { type: "coaxCut", fields: { coax: end, coaxB: { ...end, l1: "1,7", l2: "6,4", l3: "11,6" } } };
    const before = JSON.stringify(operation), drawing = etkDrawCoax(operation);
    expect(drawing).not.toContain("Размеров разделки нет");
    for (const label of ["А —", "В —"])
      expect(drawing).toContain(label);
    for (const label of ["12,7 ±0,4", "7,6 ±0,4", "3 ±0,2", "13,3 ±0,4", "8,1 ±0,4", "1,7 ±0,2"])
      expect(drawing).toContain(label);
    const params = JSON.stringify(etkParams(operation));
    for (const value of ["12,7 ±0,4", "7,6 ±0,4", "13,3 ±0,4", "8,1 ±0,4"])
      expect(params).not.toContain(value); // геометрия — только в эскизе
    expect(params).not.toContain("от торца");
    expect(params).toContain("Разъём");
    expect(drawing + params).not.toMatch(/Источник:|Исходные размеры|Контроль разделки|X =|Y =|Z =/);
    expect(JSON.stringify(operation)).toBe(before);
  });
  it("propagates explicit source tolerances and refuses incomplete or reversed raw dimensions", () => {
    const drawing = etkDrawCoax({ fields: { coax: { ...end, l1: "3,0±0,1", l2: "4,6±0,3", l3: "9,7±0,2" } } });
    expect(drawing).toContain("Оболочка = 12,7 ±0,3");
    expect(drawing).toContain("Оплётка = 7,6 ±0,4");
    for (const change of [{ l2: "" }, { l1: "9,7", l3: "3" }]) {
      const missing = etkDrawCoax({ fields: { coax: { ...end, ...change } } });
      expect(missing).toContain("Программа от торца не рассчитана");
      expect(missing).not.toContain("<svg");
    }
  });
  it("does not convert non-XYZ legacy rows", () => {
    const drawing = etkDrawCoax({ fields: { coax: { ...end, dimensionOrder: undefined } } });
    expect(drawing).toContain("L3 = 9,7 мм");
    expect(drawing).not.toContain("12,7");
  });
  it("draws just B for a mixed pair", () => {
    const drawing = etkDrawCoax({ type: "coaxCut", fields: { coaxB: end } });
    expect(drawing).toContain("В —");
    expect(drawing).not.toContain("А —");
  });
  it("shows the cutter only the cut length, not the finished length or allowances (owner 17.11)", () => {
    const params = etkParams({ type: "coaxCut", fields: { finishedLength: 4800, lPlusA: 30, lPlusB: 25, lengthKd: "4855мм", cutTolerance: "0…+5 мм", drawingTolerance: "0…+10 мм" } });
    expect(JSON.stringify(params)).not.toContain("Длина готового изделия L");
    expect(JSON.stringify(params)).not.toMatch(/Припуск|L по КД|Допуск изделия/);
    expect(JSON.stringify(params)).toContain("Длина реза");
    expect(JSON.stringify(params)).toContain("4855 мм");
  });
});

describe("etkLengthKdText (обход 08.12, techcards1:TC-20)", () => {
  it("shows the stored «264мм» with a space and leaves other values as they are", () => {
    expect(etkLengthKdText("264мм")).toBe("264 мм");
    expect(etkLengthKdText("10055мм")).toBe("10055 мм");
    expect(etkLengthKdText("264 мм")).toBe("264 мм");
    expect(etkLengthKdText("20 мм (центральные); 30 мм (концевые)")).toBe("20 мм (центральные); 30 мм (концевые)");
    expect(etkLengthKdText("")).toBe("");
  });
  it("TC-10 (обход 21.12): десятичная точка хранимой длины — запятой на экране", () => {
    expect(etkLengthKdText("255.5мм")).toBe("255,5 мм");
    expect(etkLengthKdText("180.5 мм ×3, 200 мм ×1")).toBe("180,5 мм ×3, 200 мм ×1");
  });
});

describe("десятичный знак на рисунке резки", () => {
  it("длина зачистки с точкой из карты («3.2») печатается с запятой", () => {
    const svg = etkDrawWires({ type: "cutWireStrip", code: "CUT_WIRE+2strip", fields: { strip: { a: true, b: true, lenA: "2,5", lenB: "3.2" }, wires: [{ name: "НВ4 0,2 белый", length: "320", qty: 1 }] } });
    expect(svg).toContain(">3,2 мм<");
    expect(svg).toContain(">2,5 мм<");
    expect(svg).not.toContain("3.2");
  });
});

describe("пайка на разъём без номеров контактов", () => {
  const NOTICE = "Распиновки нет в карте — провода без контактов";
  const wire = (name: string, extra: Record<string, unknown> = {}) => ({ name, art: name, qty: 1, ...extra });
  const solder = (wires: unknown[], extra: Record<string, unknown> = {}) =>
    ({ type: "solderConn", code: "SDR_XT30", connector: "XT30U", connector_article: "XT30U-M", fields: { wires }, ...extra });
  const thin = [wire("ПВАМ 0,35 красный"), wire("ПВАМ 0,35 черный")];

  it("рисунок пайки получает красную строку, а лужение и провода на нём остаются", () => {
    const figure = etkFigure(solder(thin, { fields: { wires: thin, strip: { a: true, lenA: "3" } } }));
    expect(figure).toContain('data-part="no-pinout"');
    expect(figure).toContain(NOTICE);
    expect(figure).toContain('data-fig="solder"');
    expect(figure).toContain("лужение 3");
    const [, width, height] = figure.match(/viewBox="0 0 (\d+) (\d+)"/)!.map(Number);
    expect(figure).toContain(`<g transform="translate(0,${Math.round(width / 20)})">`);
    expect(height).toBeGreaterThan(Math.round(width / 20));
  });

  it("проводов больше шести (рисунка пайки нет): торец колодки из справочника, без неё — список проводов", () => {
    const many = Array.from({ length: 8 }, (_, at) => wire(`МГТФ 0,12 ${at + 1}`));
    const listed = etkFigure(solder(many, { code: "SDR_PCB" }));
    expect(listed).toContain(`${NOTICE}:`);
    expect(listed).toContain("МГТФ 0,12 8 × 1");
    const faced = etkFigure(solder(many, { housing }));
    expect(faced).toContain(`${NOTICE}:`);
    expect(faced).toContain("XHP-2");
  });

  // Форма настоящего документа: провода операции без `cores`, жилы — только у кабеля в `build_config.wires`.
  const oneCable = () => {
    const operation = { ...solder([wire("LiYCY 4x0,25", { pins: [], length: 500 })]), opKey: "solderConnA1" };
    return { build_config: { wires: [{ art: "LiYCY 4x0,25", name: "LiYCY 4x0,25", qty: 1, length: 500, cores: 4 }] }, operations: [operation] };
  };

  it("один кабель из четырёх жил — четыре проводника: жилы дочитываются из настроек документа", () => {
    const document = oneCable();
    expect(etkFigure(document.operations[0])).not.toContain("Распиновки нет");
    const [read] = withCoreColors(document.operations, document);
    expect(etkFigure(read)).toContain(NOTICE);
    // Комплект ТД даёт операцию как есть и сам документ.
    expect(etkFigure(document.operations[0], 0, { config: document.build_config }, document)).toContain(NOTICE);
  });

  // Контакты именами («V», «GND») сборщик в операцию не переносит: они остаются в распиновке настроек по ключу конца.
  const red = "ПВАМ 0,35 красный", black = "ПВАМ 0,35 черный";
  const entry = (name: string, pins: string, at = 0) => ({ pos: at, art: name, pins });
  const named = (end: Record<string, unknown> = {}, operation: Record<string, unknown> = {}, extra: Record<string, unknown> = {}) => {
    const wires = thin.map((item) => ({ ...item, pins: [] }));
    const own = { ...solder(wires), opKey: "solderConnB1", side: "B", ...operation };
    const pinout = { ends: [{ end: "В1", conn: "XT30U-M", wires: [entry(red, "V"), entry(black, "GND", 1)], ...end }] };
    return { build_config: { wires: [], pinout }, operations: [own], ...extra };
  };
  const links = (conn: string, names: string[] = [red, black], key = "В1") => names.map((name, at) =>
    ({ wire: name, from: { end: key, conn, pin: at + 1 }, to: { end: "А1", conn: "XHP-2", pin: at + 1 } }));
  const read = (document: { operations: unknown[] }) => withCoreColors(document.operations as Array<Record<string, unknown>>, document)[0];
  const recorded = (document: { operations: unknown[] }) => (read(document) as { fields: { recordedPinout?: unknown } }).fields.recordedPinout;

  it("контакты записаны только в распиновке настроек — красной строки нет, в том числе в комплекте ТД", () => {
    const document = named();
    expect(recorded(document)).toEqual([{ pins: "V", wire: red }, { pins: "GND", wire: black }]);
    expect(etkFigure(read(document))).not.toContain("data-part=\"no-pinout\"");
    expect(etkFigure(document.operations[0], 0, { config: document.build_config }, document)).not.toContain("no-pinout");
  });

  it("контакты только в таблице соединений: экран и комплект ТД согласны", () => {
    const operation = { ...solder(thin), opKey: "solderConnB1", side: "B" };
    const document = { connections: links("XT30U-M"), operations: [operation] };
    expect(recorded(document)).toEqual([{ pins: "1", wire: red }, { pins: "2", wire: black }]);
    expect(etkFigure(read(document))).not.toContain("no-pinout");
    expect(etkFigure(operation, 0, {}, document)).not.toContain("no-pinout");
    expect(etkFigure(operation)).toContain(NOTICE);
  });

  it.each<[string, ReturnType<typeof named>]>([
    ["другой конец", named({ end: "А1" })],
    ["другой разъём и другие провода", named({ conn: "XHP-2", wires: [entry("МГТФ 0,12", "1")] })],
    ["разъём заменён правкой, провода те же", named({}, { connector_article: "GX12-2", edited: { at: "2026-12-01" } })],
    ["разъём заменён, карта переснята из правленой операции", named({}, { connector_article: "GX12-2", card_source: "edited" })],
    ["разъём другой и аналогом не объявлен", named({}, { connector_article: "GX12-2" })],
    ["разъём тот же, а провода заменены", named({ wires: [entry("МГТФ 0,12 белый", "1"), entry(black, "GND", 1)] })],
    ["та же пара в соединениях прежнего разъёма", named({}, { connector_article: "GX12-2", edited: { at: "2026-12-01" } }, { connections: links("XT30U-M") })],
    ["в соединениях чужие провода", named({ wires: [] }, {}, { connections: links("XT30U-M", ["МГТФ 0,12", "МГТФ 0,2"]) })],
  ])("запись не от этой пайки — строка остаётся: %s", (_name, document) => {
    expect(recorded(document)).toBeUndefined();
    expect(etkFigure(read(document))).toContain(NOTICE);
  });

  // Аналог из комплекта подставляет сервер при выдаче документа (etk_parts): строка комплектующих «по КД: тот, применён этот».
  const substituted = { components: [{ art: "XT30U-M аналог", kd: "XT30U-M" }] };

  it("разъём заменён аналогом из комплекта (по КД в комплектующих) — контакты всё равно эти", () => {
    const document = named({}, { connector_article: "XT30U-M аналог", ...substituted });
    expect(recorded(document)).toHaveLength(2);
    expect(etkFigure(read(document))).not.toContain("no-pinout");
    const edited = named({}, { connector_article: "XT30U-M аналог", edited: { at: "2026-12-01" }, ...substituted });
    expect(recorded(edited)).toBeUndefined();
  });

  // Всё, что лист говорит о контактах: рисунок, строка «Чисел», чип шапки, печать листа и печать комплекта.
  const said = (document: ReturnType<typeof named>) => {
    const operation = { ...read(document), position: 1 };
    const card = { id: "c1", version: 1, project: "999К.9", item_index: "КБ1", product_name: "Демо", status: "Выдана", revision: 1,
      updated_at: "2026-12-01T10:00:00", document: { ...document, operations: [operation] } } as unknown as ProjectTechcard;
    return { figure: etkFigure(operation), rows: etkStationNumbers(operation).rows.filter((row) => row.what === "Распиновка"),
      chips: etkHeadChips(operation).flatMap((group) => group.chips).filter((chip) => chip.label.startsWith("распиновка")),
      sheet: etkStationDocumentHtml("Листы", card), kit: JSON.stringify(etkPrintPages(card, [])),
      td: etkFigure(document.operations[0], 0, {}, document) };
  };

  it("контакты только в настройках карты: рисунок, строка, чип и обе печати называют одни и те же", () => {
    const { figure, rows, chips, sheet, kit, td } = said(named());
    const listed = `V — ${red}; GND — ${black}`;
    expect(rows.map((row) => [row.value, row.kind])).toEqual([[listed, "ok"]]);
    expect(chips.map((chip) => [chip.value, chip.gap])).toEqual([[listed, false]]);
    for (const drawn of [figure, td, sheet, kit.replaceAll("\\\"", "\"")]) {
      expect(drawn).not.toContain("контакт — нет в карте");
      expect(drawn).toContain(">контакт V<");
      expect(drawn).toContain(">контакт GND<");
    }
    expect(figure).toContain(">→ XT30U:V<");
    expect(sheet).toContain(listed);
    expect(kit).toContain(`Распиновка: ${listed}`);
  });

  it("контакт записан не у всех: на рисунке у одного провода он назван, у другого — «нет в карте», как в строке и чипе", () => {
    const { figure, rows, chips, td } = said(named({ wires: [entry(red, "V")] }));
    expect(rows.map((row) => [row.where.endsWith(black), row.kind])).toEqual([[false, "ok"], [true, "gap"]]);
    expect(chips.map((chip) => chip.gap)).toEqual([false, true]);
    for (const drawn of [figure, td]) {
      expect(drawn).toContain(">контакт V<");
      expect(drawn.match(/контакт — нет в карте/g)).toHaveLength(1);
      expect(drawn).toContain(`Нет контакта в карте у проводов: ${black}`);
    }
  });

  it("контакт записан не у всех проводов — строка называет те, у которых его нет", () => {
    const document = named({ wires: [entry(red, "V")] });
    const figure = etkFigure(read(document));
    expect(figure).toContain(`Нет контакта в карте у проводов: ${black}`);
    expect(figure).not.toContain("Распиновки нет в карте");
  });

  it("контакт в самой операции не у всех проводов — тоже названы оставшиеся, в том числе без рисунка пайки", () => {
    const partial = solder([wire(red, { pins: [1] }), wire(black)]);
    expect(etkFigure(partial)).toContain(`Нет контакта в карте у проводов: ${black}`);
    const many = Array.from({ length: 8 }, (_, at) => wire(`МГТФ 0,12 ${at + 1}`, at < 6 ? { pins: [at + 1] } : {}));
    const listed = etkFigure(solder(many, { code: "SDR_PCB" }));
    expect(listed).toContain("МГТФ 0,12 7 × 1");
    expect(listed).not.toContain("МГТФ 0,12 1 × 1");
    const faced = etkFigure(solder(many, { housing }));
    expect(faced).toContain("Нет контакта в карте у проводов: МГТФ 0,12 7,");
    expect(faced).toContain("XHP-2");
  });

  it("миниатюра ПФ — без красной строки и списка проводов", () => {
    const many = Array.from({ length: 8 }, (_, at) => wire(`МГТФ 0,12 ${at + 1}`));
    expect(etkDrawnFigure(solder(many, { code: "SDR_PCB" }))).toBe("");
    expect(etkDrawnFigure(solder(thin))).not.toContain("Распиновки нет");
    const group = { key: "g1", name: "Плата", label: "1", ops: [1], final: false };
    const art = etkPfArt({ group: group as never, document: {}, operations: [solder(many, { code: "SDR_PCB", position: 1 })] });
    expect(JSON.stringify(art)).not.toContain("Распиновки нет");
  });

  it.each<[string, Record<string, unknown>]>([
    ["контакты названы", solder([wire("ПВАМ 0,35 красный", { pins: [1] }), wire("ПВАМ 0,35 черный", { pins: [2] })])],
    ["контакты названы только в связях операции", solder(thin, { fields: { wires: thin, links: [{ pin: 1, peer: { conn: "X2" } }, { pin: 2, peer: { conn: "X2" } }] } })],
    ["один провод — контакт подразумевается", solder([wire("ПВАМ 0,35 красный")])],
    ["силовая пара от 1 мм²", solder([wire("НВ4 1,5 красный"), wire("НВ4 1,5 черный")])],
    ["наконечник", solder(thin, { code: "SDR_НК" })],
    ["банан", solder(thin, { code: "SDR_BANANA" })],
    ["сросток проводов", solder(thin, { code: "SDR_W_W" })],
    ["колодка-наконечник справочника", solder(thin, { code: "", housing: { ...housing, kind: "lug", n: 1 } })],
    ["операция × N — пробелы в её таблице концов", solder(thin, { fields: { wires: thin, groupEnds: [{ label: "X1", wire: "ПВАМ 0,35 красный", pin: "" }] } })],
    ["не пайка на разъём", { ...solder(thin), type: "solder" }],
  ])("строки нет: %s", (_name, operation) => {
    expect(etkFigure(operation)).not.toContain("Распиновки нет");
  });

  it("жила с AWG без «мм²» силовой парой не считается — как в предупреждении сервера", () => {
    expect(etkFigure(solder([wire("Силиконовый 12AWG красный"), wire("Силиконовый 12AWG черный")]))).toContain(NOTICE);
  });
});
