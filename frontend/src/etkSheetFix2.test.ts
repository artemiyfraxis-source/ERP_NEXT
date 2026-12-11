import { describe, expect, it } from "vitest";
import { etkDrawCrimp, etkIsLugCrimp, etkLugCuffColor, etkMeasuresText, ETK_CHECK_HEIGHT } from "./etkDraw";
import { etkPfArt, etkPfOpsShown } from "./etkPfArt";
import { harnessModel } from "./etkPfScheme";
import { etkCheckRows, etkShortSteps } from "./etkSheetModel";
import { etkStationNumbers } from "./etkStationData";
import type { EtkPfGroup } from "./etkRoute";

const LUG_CHECK = "Проверить соответствие геометрии обжима: у предизолированных штампованных наконечников зону обжима осмотреть и высоту обжима измерить невозможно " +
  "(ГОСТ Р 72182.2-2025, п. 5.5.7.7) — проверить, что гнездо матрицы соответствует цвету манжеты.";

const lug = (extra: Record<string, unknown> = {}, section = "2,5") => ({
  type: "prsTerm", code: "PRS_НКИ/НВИ/РПИ",
  fields: { crimpHeight: "", pullForce: "40", crimpEnds: [{ ends: ["A"], art: "РПИ-М 2,5-4", section, crimpHeight: "", pullForce: "40" }] },
  card: { steps: [{ number: "1", kind: "Операция", text: "Обжать." }, { number: "2", kind: "Контроль", text: LUG_CHECK, tolerance: "" }] },
  ...extra,
});

describe("«высоту не измеряют» — не проверка высоты", () => {
  it("does not take «измерить невозможно» for a height measurement", () => {
    expect(etkMeasuresText(LUG_CHECK, ETK_CHECK_HEIGHT)).toBe(false);
    expect(etkMeasuresText("Измерить высоту обжима по жиле микрометром.", ETK_CHECK_HEIGHT)).toBe(true);
    expect(etkMeasuresText("Высоту обжима не измеряют.", ETK_CHECK_HEIGHT)).toBe(false);
    expect(etkMeasuresText("Высота обжима не контролируется; измерить высоту обжима у открытых контактов.", ETK_CHECK_HEIGHT)).toBe(true);
  });

  it("keeps the step as a plain visual check row, with no height row, no gap and no figure label", () => {
    const rows = etkCheckRows(lug());
    expect(rows).toHaveLength(1);
    expect(rows[0].what).toMatch(/^Проверить соответствие геометрии обжима: у предизолированных/);
    expect(rows[0].measured).toBe(false);
    expect(rows.some((row) => /Высота обжима/.test(row.what))).toBe(false);
    expect(etkStationNumbers(lug()).rows.some((row) => row.what === "Высота обжима")).toBe(false);
    expect(etkDrawCrimp(lug())).not.toMatch(/Высота обжима|нет нормы/);
  });

  it("still shows a height gap where the card does measure the height", () => {
    const open = { type: "prsTerm", code: "PRS_TERMINAL", fields: { crimpHeight: "", crimpEnds: [{ ends: ["A"], art: "X", crimpHeight: "" }] },
      card: { steps: [{ number: "1", kind: "Контроль", text: "Измерить высоту обжима по жиле микрометром." }] } };
    expect(etkCheckRows(open).some((row) => row.what === "Высота обжима")).toBe(true);
    expect(etkStationNumbers(open).rows.some((row) => row.what === "Высота обжима" && row.kind === "gap")).toBe(true);
  });
});

describe("ссылки на шаги в «Проверить»", () => {
  const crimp = (steps: Array<Record<string, string>>) => ({ type: "prsTerm", code: "PRS_TERMINAL",
    fields: { crimpEnds: [{ ends: ["A"], art: "X", crimpHeight: "0,9", applicator: "A14" }] }, card: { steps } });

  it("drops the reference where the short steps are composed, text stays grammatical", () => {
    const op = crimp([
      { number: "1", kind: "Операция", text: "Обжать." },
      { number: "4", kind: "Контроль", text: "Контролировать каждое опрессованное соединение внешним осмотром по переходу 4 (контроль исполнителем — 100 %).", tolerance: "" },
      { number: "5", kind: "Контроль", text: "Контролировать геометрию обжима партии по переходу 5: в начале смены, после наладки.", tolerance: "" },
      { number: "6", kind: "Контроль", text: "Осмотреть зону обжима (см. переходы 5–10) целиком.", tolerance: "" },
    ]);
    expect(etkShortSteps(op).composed).toBe(true);
    const what = etkCheckRows(op).map((row) => row.what);
    expect(what[0]).toBe("Контролировать каждое опрессованное соединение внешним осмотром (контроль исполнителем — 100 %)");
    expect(what[1]).toBe("Контролировать геометрию обжима партии: в начале смены, после наладки");
    expect(what[2]).toBe("Осмотреть зону обжима целиком");
    expect(what.join(" ")).not.toMatch(/переход/);
  });

  it("renumbers the reference to the shown card steps where the card's own list is shown", () => {
    const op = { type: "other", card: { steps: [
      { number: "1", kind: "Операция", text: "Первый." },
      { number: "2", kind: "Контроль", text: "Проверить рез." },
      { number: "3", kind: "Операция", text: "Третий." },
      { number: "4", kind: "Контроль", text: "Осмотреть результат по переходу 3.", tolerance: "" },
    ] } };
    expect(etkShortSteps(op).composed).toBe(false);
    expect(etkCheckRows(op).find((row) => /Осмотреть/.test(row.what))!.what).toBe("Осмотреть результат по переходу 2");
  });
});

describe("эскиз обжима предизолированного наконечника", () => {
  it("draws cuff, crimp zone and contact part — no open-barrel callouts, no height dimension", () => {
    const svg = etkDrawCrimp(lug());
    for (const word of ["манжета", "зона обжима", "контактная часть"]) expect(svg).toContain(word);
    expect(svg).not.toMatch(/фиксатор|окно|выход жил|обжим по изоляции|data-role="extension"/);
    expect(svg).toContain("Отрыв: ≥ 40 Н<");
    expect(svg).toContain("манжета · синяя");
  });

  it("keys on the card code, else on the terminal articles; an open contact keeps its figure", () => {
    expect(etkIsLugCrimp({ code: "PRS_НКИ/НВИ/РПИ" })).toBe(true);
    expect(etkIsLugCrimp({ code: "", fields: { crimpEnds: [{ ends: ["A"], art: "НВИ 1,25-3" }] } })).toBe(true);
    expect(etkIsLugCrimp({ code: "PRS_TERMINAL_auto", fields: { crimpEnds: [{ ends: ["A"], art: "DF13-2428SCF" }] } })).toBe(false);
    expect(etkDrawCrimp({ type: "prsTerm", code: "PRS_TERMINAL_auto", fields: { crimpHeight: "0,9" } })).toContain("окно");
  });

  it("colours the cuff by the section range and leaves it grey when unknown or mixed", () => {
    expect(etkLugCuffColor(["0,5", "1,5"])?.name).toBe("красная");
    expect(etkLugCuffColor(["2,5"])?.name).toBe("синяя");
    expect(etkLugCuffColor(["4", "6"])?.name).toBe("жёлтая");
    expect(etkLugCuffColor(["1,5", "4"])).toBeNull();
    expect(etkLugCuffColor([])).toBeNull();
    expect(etkDrawCrimp(lug({}, ""))).not.toMatch(/синяя|красная|жёлтая/);
  });
});

function group(extra: Partial<EtkPfGroup> = {}): EtkPfGroup {
  return { key: "b", number: 1, label: "2", name: "ПФ", final: false, ops: [1], components: [], inputs: [], output: [], minutes: 0, ...extra };
}

describe("сростки: метка и рисунок считают одно", () => {
  it("draws 3 and 4 wires per splice as the operation label says, named as the label names them", () => {
    const label = "Сростки X10, X9 опрессовкой гильзой — 2 шт по 3, 4 провода: ГС-2.5 ×2";
    const op = { position: 1, type: "splice", code: "PRS_SPLICE", semis: [] };
    const art = etkPfArt({ group: group(), operations: [op], document: { build_config: { ops: [{ type: "splice", label, units: 2, branch: "X10, X9" }] }, operations: [op] } })!;
    const svg = art.main && "svg" in art.main ? art.main.svg : "";
    expect(svg).toContain("X10 · 3 провода");
    expect(svg).toContain("X9 · 4 провода");
    expect(svg).not.toContain("2 провода");
  });
});

describe("трубка ПВХ и гофра", () => {
  const tooling = [{ section: "Инструмент", name: "Линейка металлическая" }, { section: "Инструмент", name: "Рулетка" }, { section: "Инструмент", name: "Лента измерительная" }];
  const cutOp = { type: "cutTut", code: "CUT_TUT_long", fields: { tutParts: [{ art: "Трубка ТВ-50 ПВХ 8мм", count: 4, len: "300" }] },
    card: { tooling, steps: [{ number: "1", kind: "Операция", text: "Задать длину отрезка L по КД.", tolerance: "по КД" },
      { number: "2", kind: "Контроль", text: "Проверить длину L пробных образцов линейкой, свыше 1000 мм — рулеткой.", tolerance: "по КД" }] } };

  it("composes the tube cut steps with the length and count, and the length check row carries the norm and the tool", () => {
    const short = etkShortSteps(cutOp, { wrapKind: "tube" });
    expect(short.composed).toBe(true);
    expect(short.steps[0].text).toMatch(/^Задать длину отрезка 300 мм, нарезать 4\s+шт$/);
    expect(etkShortSteps(cutOp).composed).toBe(false);
    const row = etkCheckRows(cutOp, undefined, { wrapKind: "tube" })[0];
    expect(row.what).toBe("Длина отрезка");
    expect(row.norm).toBe("300 мм");
    expect(row.tool).toContain("Линейка");
    expect(row.tool).toContain("Рулетка");
  });

  it("gives the put-on length check the section length and the tape from the card tooling", () => {
    const op = { type: "insWrap", code: "INS_TUT", card: { tooling, steps: [{ number: "1", kind: "Контроль",
      text: "Контролировать: длина и положение трубки — по КД; трубка без надрывов.", tolerance: "по КД" }] } };
    const row = etkCheckRows(op, undefined, { wrapKind: "tube", wrapLen: "120" })[0];
    expect(row.norm).toBe("120 мм");
    expect(row.tool).toContain("Лента измерительная");
    expect(etkCheckRows(op, undefined, { wrapKind: "tube" })[0].norm).not.toMatch(/мм/);
  });

  const put = (code: string, gen: Record<string, unknown>) => {
    const ops = [
      { position: 1, type: "insTerm", code: "INS_housing", fields: { wires: [{ name: "НВ4 0,5 красный", pins: [1, 2] }] } },
      { position: 2, type: "insWrap", code, components: [] },
      { position: 3, type: "heatTut", code: "HEAT_TTK_short", components: [{ art: "ТТК 4,8/1,6", norm: "1", unit: "шт" }] },
    ];
    const config = { ops: [{ type: "insTerm" }, { type: "insWrap", ...gen }, { type: "heatTut" }] };
    const draw = (positions: number[], at: number) => etkPfArt({ group: group({ ops: etkPfOpsShown(positions, at, config.ops[at - 1]) }),
      operations: ops.filter((op) => etkPfOpsShown(positions, at, config.ops[at - 1]).includes(op.position)),
      document: { build_config: config, operations: ops }, batch: 1 })!;
    return draw;
  };
  const svgOf = (art: ReturnType<ReturnType<typeof put>>) => (art.main && "svg" in art.main ? art.main.svg : "");

  it("draws the PVC tube and the corrugated tube as their own kinds with the length, not as braid or heat-shrink", () => {
    const tube = svgOf(put("INS_TUT", { wrapKind: "tube", wrapLen: "120" })([1, 2], 2));
    expect(tube).toContain('data-part="pvc-tube"');
    expect(tube).toContain("трубка ПВХ");
    expect(tube).toContain("120 мм");
    expect(tube).not.toMatch(/data-part="braid"|data-part="sleeve"|Термоусадка|усажена/);
    const rib = svgOf(put("INS_гофра_неразрез", { wrapKind: "corrugated", wrapLen: "80" })([1, 2], 2));
    expect(rib).toContain('data-part="corrugated"');
    expect(rib).toContain("гофра");
    expect(rib).toContain("80 мм");
  });

  it("does not show a later heat-shrink on the put-on operation picture", () => {
    const draw = put("INS_TUT", { wrapKind: "tube", wrapLen: "120" });
    expect(svgOf(draw([1, 2, 3], 2))).not.toContain('data-part="sleeve"');
    expect(etkPfOpsShown([1, 2, 3], 2, { wrapKind: "tube" })).toEqual([1, 2]);
    expect(etkPfOpsShown([1, 2, 3], 2, {})).toEqual([1, 2, 3]);
    // Сама усадка в ПФ без рукава рисуется как была.
    expect(svgOf(draw([1, 3], 3))).toContain('data-part="sleeve"');
  });

  it("names the form's sleeve slot by its material on the harness overview", () => {
    const state = (name: string) => ({ build_config: { gen_state: { S: { wires: [{ idx: 0, compId: "w", length: 100 }], endpoints: [{ side: "A", label: "X1", wireIdxs: [0], braidLen: "50" }],
      wrap: { slots: [{ kind: "braid", mat: "m" }] } }, kit: [{ id: "w", key: "wire|НВ4 0,5 красный" }, { id: "m", key: `mat|${name}` }] } } });
    expect(harnessModel(state("Трубка ТВ-50 ПВХ 8мм").build_config)!.braidKind).toBe("tube");
    expect(harnessModel(state("Гофра ПП 16").build_config)!.braidKind).toBe("corrugated");
    expect(harnessModel(state("XP-3").build_config)!.braidKind).toBe("braid");
  });
});
