import { describe, expect, it } from "vitest";
import fixture from "./fixtures/ds1071OpenEndKb2.json";
import coaxFixture from "./__fixtures__/coaxSerialEtk.json";
import {
  ETK_SHORT_STEP_KINDS, etkCheckRows, etkHandoff, etkIsMeasured, etkOpKind, etkOpLabel, etkShortSteps, etkSplitTolerance,
} from "./etkSheetModel";

type Row = Record<string, unknown>;

const wireDoc = fixture.document as unknown as Row;
const wireOps = wireDoc.operations as Row[];
const coaxDoc = coaxFixture.document as unknown as Row;
const coaxOps = coaxDoc.operations as Row[];

const texts = (op: Row) => etkShortSteps(op).steps.map((step) => step.text);

/** Резка с обжимом и лужением выдуманного «999К.1 Жгут датчиков ЖД-1». */
function cutOp(over: { fields?: Row; position?: number; name?: string; code?: string } = {}): Row {
  return {
    position: over.position ?? 1, type: "cutWireCrimp", code: over.code ?? "CUT_WIRE+1crimp+tin", side: "A", connector: "", connector_article: "",
    card: {
      name: over.name ?? "Автомат резка + опрессовка",
      steps: [
        { number: "1", kind: "Операция", text: "Ввести параметры по шапке карты.", tolerance: "" },
        { number: "2", kind: "Контроль", text: "ИНСТРУМЕНТАЛЬНЫЙ КОНТРОЛЬ: Измерить общую длину отрезков линейкой.", tolerance: "IPC/WHMA-A-620F (Раздел 3)" },
        { number: "3", kind: "Контроль", text: "Измерить микрометром высоту опрессовки.", tolerance: "0,85–0,95 мм по ГОСТ 99999-01" },
        { number: "4", kind: "Контроль", text: "ВИЗУАЛЬНЫЙ КОНТРОЛЬ: Осмотреть зачищенные концы.", tolerance: "IPC/WHMA-A-620F (Раздел 3)" },
      ],
      tooling: [
        { section: "Инструмент", name: "Линейка металлическая 300 мм", inventory_number: "" },
        { section: "Инструмент", name: "MK-1 | Микрометр для высоты обжима", inventory_number: "СИ.999" },
        { section: "Оборудование", name: "Станок резки и обжима", inventory_number: "ОБ.999" },
      ],
    },
    components: [{ art: "T-999-01", name: "Контакт T-999-01", unit: "Шт.", norm: "100" }],
    result: [{ name: "Провод нарезан", norm: "100", unit: "Шт." }],
    fields: {
      lengthKd: "160мм", cutTolerance: "±3 мм",
      strip: { a: true, b: true, lenA: "3.2", lenB: "5" },
      wires: [{ name: "НВ4 0,5 красный", art: "НВ4 0,5 красный", qty: 1, length: 160, pins: [] }],
      applicator: "A14", crimpHeight: "0,85–0,95", pullForce: "40",
      crimpEnds: [{ ends: ["A"], art: "T-999-01", wire: "НВ4 0,5", section: "20 AWG", applicator: "A14", crimpHeight: "0,85–0,95", pullForce: "40", strip: "3.2" }],
      ...over.fields,
    },
  };
}

describe("etkShortSteps", () => {
  it("резка: числа этого изделия в шагах, а не «по шапке карты»", () => {
    const result = etkShortSteps(cutOp());
    expect(result).toMatchObject({ kind: "cut", composed: true });
    expect(texts(cutOp())).toEqual([
      "Заправить провод НВ4 0,5 красный",
      "Задать длину реза 160 ±3 мм",
      "Зачистить конец А на 3,2 мм под контакт",
      "Зачистить конец В на 5 мм под лужение",
      "Обжать конец А контактом T-999-01 (20 AWG): аппликатор A14, высота обжима 0,85–0,95 мм",
      "Облудить конец В на длину зачистки",
    ]);
    expect(result.steps.every((step) => step.kind === "Операция")).toBe(true);
    expect(result.steps.map((step) => step.number)).toEqual(["1", "2", "3", "4", "5", "6"]);
  });

  it("резка без длины по КД: шага с длиной нет, температура ванны не выдумана", () => {
    const op = cutOp({ fields: { lengthKd: "", wires: [{ name: "НВ4 0,5 красный", art: "НВ4 0,5 красный", qty: 1, length: "", pins: [] }] } });
    const steps = texts(op);
    expect(steps.some((text) => /длину реза|мм ×/.test(text))).toBe(false);
    expect(steps.join(" ")).not.toMatch(/°C|240/);
    expect(steps).toContain("Зачистить конец А на 3,2 мм под контакт");
  });

  it("резка: партия разной длины — каждая длина со своим числом проводов", () => {
    const op = cutOp({ fields: { lengthKd: "", wires: [
      { name: "НВ4 0,5 красный", qty: 3, length: 180 }, { name: "НВ4 0,5 черный", qty: 1, length: 200 }] } });
    expect(texts(op)).toContain("Задать длину реза 180 мм ×3, 200 мм ×1, допуск ±3 мм");
  });

  it("резка без единого числа — шаги карты (только «Операция») как есть", () => {
    const op = cutOp({ code: "CUT_WIRE", fields: { lengthKd: "", cutTolerance: "", strip: {}, wires: [], applicator: "", crimpHeight: "", crimpEnds: [] } });
    op.type = "cutWire";
    const result = etkShortSteps(op);
    expect(result).toMatchObject({ kind: "cut", composed: false });
    expect(result.steps).toEqual([{ number: "1", kind: "Операция", text: "Ввести параметры по шапке карты.", tolerance: "" }]);
  });

  it("норма «не задано» числом не считается", () => {
    const op = cutOp({ fields: { crimpEnds: [{ ends: ["A"], art: "T-999-01", applicator: "", crimpHeight: "не задано", strip: "" }] } });
    expect(texts(op)).toContain("Обжать конец А контактом T-999-01");
  });

  it("свивка, разделка, обжим, маркировка — шаги с числами операции", () => {
    expect(texts({ type: "twist", fields: { twist: { pitch: "20", pairs: "1) НВ4 0,2 белый + НВ4 0,2 синий", count: 1 } } }))
      .toEqual(["Свить пару 1 (НВ4 0,2 белый + НВ4 0,2 синий) с шагом 20 мм"]);
    expect(etkShortSteps({ type: "twist", fields: { twist: { pitch: "", pairs: "", count: 1 } }, card: { steps: [] } }).composed).toBe(false);
    expect(texts({ type: "stripCable", fields: { strip: { a: true, b: false, lenA: "25", lenB: "", coreA: "4" } } }))
      .toEqual(["Снять оболочку с конца А на 25 мм", "Зачистить жилы конца А на 4 мм"]);
    expect(texts({ type: "prsTermB", side: "B", fields: { crimpEnds: [{ ends: ["B"], art: "T-999-02", applicator: "A7", crimpHeight: "1,10–1,20", strip: "4" }] } }))
      .toEqual(["Зачистить конец В на 4 мм под контакт", "Обжать конец В контактом T-999-02: аппликатор A7, высота обжима 1,10–1,20 мм"]);
    expect(texts({ type: "insMark", code: "INS_MARK", card: { name: "Надеть метки" },
      fields: { marks: [{ target: "Ветвь A6", text: "A6", place: "30 мм от колодки", qty: "1" }] } }))
      .toEqual(["Надеть метку «A6» на Ветвь A6, 30 мм от колодки"]);
  });

  it("монтаж терминалов фикстуры: колодка, число контактов и гнёзда по проводам", () => {
    const result = etkShortSteps(wireOps[1]);
    expect(result).toMatchObject({ kind: "insert", composed: true });
    expect(result.steps[0].text).toBe("Вставить 3 контакта в колодку I-DS1071-SCB01X3 по таблице присоединений, до щелчка фиксатора");
    expect(result.steps[1].text).toMatch(/^Гнёзда: 1 — \S+, 2 — \S+, 3 — \S+$/);
  });

  it("резка фикстуры: длина 170 ±3 мм и ванна из текста карты", () => {
    const steps = texts(wireOps[0]);
    expect(steps).toContain("Задать длину реза 170 ±3 мм");
    expect(steps).toContain("Нагреть ванну до 240 °C (±10 °C)");
    expect(steps.join(" ")).not.toMatch(/по КД|по ДИ|по шапке/);
  });

  it("коаксиальные операции и виды без составителя — шаги карты", () => {
    coaxOps.forEach((op) => {
      const result = etkShortSteps(op);
      expect(result.composed).toBe(false);
      expect(result.steps.every((step) => step.kind !== "Контроль")).toBe(true);
    });
    expect(etkOpKind({ type: "heatTut" })).toBeNull();
    expect(ETK_SHORT_STEP_KINDS).toEqual(["cut", "strip", "crimp", "tin", "twist", "insert", "mark"]);
  });
});

describe("etkSplitTolerance / etkIsMeasured", () => {
  it.each([
    ["0,85–0,95 мм по ГОСТ 99999-01", "0,85–0,95 мм", "ГОСТ 99999-01"],
    ["IPC/WHMA-A-620F (Раздел 3)", "", "IPC/WHMA-A-620F (Раздел 3)"],
    ["Согласно КД", "", "Согласно КД"],
    ["29,4 Н (IPC/WHMA-A-620F)", "29,4 Н", "IPC/WHMA-A-620F"],
    ["Время: ≤ 2,0 сек\n\nЗазор: 0,5 - 1,5 мм", "Время: ≤ 2,0 сек; Зазор: 0,5–1,5 мм", ""],
    ["(+/-) 10 °C", "± 10 °C", ""],
    ["", "", ""],
  ])("%j → допуск %j, норма %j", (text, tolerance, reference) => {
    expect(etkSplitTolerance(text)).toEqual({ tolerance, reference });
  });

  it.each([
    [{ kind: "Контроль", tolerance: "0,68–0,73 мм" }, true],
    [{ kind: "Контроль", tolerance: "0,85–0,95 мм по ГОСТ 99999-01" }, true],
    [{ kind: "Контроль", tolerance: "IPC/WHMA-A-620F (Раздел 3)" }, false],
    [{ kind: "Контроль", tolerance: "по КД" }, false],
    [{ kind: "Контроль", tolerance: "" }, false],
    [{ kind: "Операция", tolerance: "± 10 °C" }, false],
  ])("%j → %s", (step, measured) => {
    expect(etkIsMeasured(step)).toBe(measured);
  });

  it("в фикстуре измеряются только шаги с числом", () => {
    const steps = (wireOps[0].card as { steps: Row[] }).steps;
    expect(steps.filter(etkIsMeasured).map((step) => step.number)).toEqual(["9", "10"]);
  });
});

describe("etkCheckRows", () => {
  it("что · чем · норма: инструмент из карты операции, норма — число шага или изделия", () => {
    expect(etkCheckRows(cutOp())).toEqual([
      { number: "2", what: "Длина реза", tool: "Линейка металлическая 300 мм", norm: "160 ±3 мм", reference: "IPC/WHMA-A-620F (Раздел 3)", measured: true },
      { number: "3", what: "Высота обжима", tool: "MK-1 — Микрометр для высоты обжима · СИ.999", norm: "0,85–0,95 мм", reference: "ГОСТ 99999-01", measured: true },
      { number: "4", what: "Визуальный контроль", tool: "", norm: "IPC/WHMA-A-620F (Раздел 3)", reference: "IPC/WHMA-A-620F (Раздел 3)", measured: false },
    ]);
  });

  it("инструмента нет в карте — пусто, не выдумывается", () => {
    const op = cutOp();
    (op.card as Row).tooling = [];
    expect(etkCheckRows(op).map((row) => row.tool)).toEqual(["", "", ""]);
  });

  it("фикстура: высота обжима микрометром, отрыв разрывной машиной", () => {
    const rows = etkCheckRows(wireOps[0]);
    expect(rows).toHaveLength(7);
    expect(rows.find((row) => row.number === "9")).toMatchObject({ what: "Высота обжима", norm: "0,68–0,73 мм", measured: true, tool: expect.stringContaining("микрометр") });
    expect(rows.find((row) => row.number === "10")).toMatchObject({ what: "Отрыв", norm: "29,4 Н", tool: expect.stringContaining("разрывная") });
    expect(rows.find((row) => row.number === "8")).toMatchObject({ what: "Длина реза, зачистка, лужение", norm: "170 ±3 мм; А 3,2 мм, В 3 мм" });
    expect(etkCheckRows(wireOps[1]).map((row) => [row.what, row.tool, row.measured]))
      .toEqual([["Контроль фиксации", "", false], ["Визуальный контроль", "", false]]);
  });
});

describe("etkOpLabel", () => {
  it("три одноимённые резки различаются проводом", () => {
    const ops = ["НВ4 0,5 красный", "НВ4 0,5 черный", "НВ4 0,2 желтый"].map((name, index) =>
      cutOp({ position: index + 1, fields: { wires: [{ name, art: name, qty: 1, length: 160 }] } }));
    const labels = ops.map((op) => etkOpLabel(op, ops));
    expect(new Set(labels).size).toBe(3);
    expect(labels[0]).toBe("Автомат резка + опрессовка · НВ4 0,5 красный, 160 мм");
    labels.forEach((label) => expect(label).not.toMatch(/CUT_WIRE|cutWire/));
  });

  it("четыре одноимённые резки: провод, длина, конец; полная копия — номер операции", () => {
    const red = [{ name: "НВ4 0,5 красный", art: "НВ4 0,5 красный", qty: 1, length: 320 }];
    const ops = [
      cutOp({ position: 1, fields: { wires: red, lengthKd: "320мм" } }),
      cutOp({ position: 2, fields: { wires: red, lengthKd: "450мм" } }),
      cutOp({ position: 3, code: "CUT_WIRE+2crimp", fields: { wires: red, lengthKd: "320мм" } }),
      cutOp({ position: 4, fields: { wires: red, lengthKd: "320мм" } }),
    ];
    const labels = ops.map((op) => etkOpLabel(op, ops));
    expect(new Set(labels).size).toBe(4);
    expect(labels[0]).toBe("Автомат резка + опрессовка · НВ4 0,5 красный, 320 мм · T-999-01 / лужение · оп. 01");
    expect(labels[2]).toBe("Автомат резка + опрессовка · НВ4 0,5 красный, 320 мм · T-999-01 / T-999-01");
  });

  it("разноимённые операции — своё имя; метка генератора важнее", () => {
    expect(wireOps.map((op) => etkOpLabel(op, wireOps, wireDoc.build_config as Row)))
      .toEqual(["Автомат резка + опрессовка + лужение", "Монтаж терминалов"]);
    const config = coaxDoc.build_config as { ops: Row[] };
    const labels = coaxOps.map((op) => etkOpLabel(op, coaxOps, config as unknown as Row));
    expect(labels).toEqual(config.ops.map((op) => op.label));
    expect(new Set(labels).size).toBe(coaxOps.length);
  });
});

describe("etkHandoff", () => {
  it("последняя операция ПФ: сколько и в какой ПФ сдать", () => {
    expect(etkHandoff(wireOps[0], wireDoc)).toMatchObject({
      block: "Нарезанные и обжатые провода", label: "1", qty: 1500, unit: "шт", nextPf: "ПФ 2", final: false,
    });
    expect(etkHandoff(wireOps[0], wireDoc)?.text).toMatch(/^Сдать: Нарезанные и обжатые провода — 1\s500\sшт → ПФ 2 «/);
    expect(etkHandoff(wireOps[1], wireDoc)).toMatchObject({ label: "2", qty: 500, nextPf: "", next: [], final: true });
  });

  it("не последняя операция ПФ и ЭТК без схемы — null", () => {
    expect(etkHandoff(coaxOps[3], coaxDoc)).toBeNull();
    expect(etkHandoff(coaxOps[5], coaxDoc)).toMatchObject({ block: "Кабель с трубками и деталями", label: "2", nextPf: "ПФ 3", qty: 15 });
    expect(etkHandoff(wireOps[0], { ...wireDoc, route: undefined })).toBeNull();
    expect(etkHandoff(wireOps[0], null)).toBeNull();
  });

  it("результат без нормы — количество по схеме и тиражу", () => {
    const op = { ...wireOps[0], result: [{ name: "Провода", norm: "", unit: "Шт." }] };
    expect(etkHandoff(op, wireDoc)).toMatchObject({ qty: 500, unit: "шт" });
  });
});
