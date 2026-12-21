import { describe, expect, it } from "vitest";
import { etkEndText } from "./etkEndLetter";
import fixture from "./fixtures/ds1071OpenEndKb2.json";
import coaxFixture from "./__fixtures__/coaxSerialEtk.json";
import {
  ETK_SHORT_STEP_KINDS, etkBenchText, etkCheckRows, etkHandoff, etkIsMeasured, etkOpKind, etkOpLabel, etkOpShortLabel, etkOpShortLabels, etkShortSteps, etkSplitTolerance,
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

describe("etkShortSteps: ссылки на переходы", () => {
  const withSteps = (steps: Array<[string, string]>): Row => ({
    type: "prsTerm", card: { steps: steps.map(([kind, text], index) => ({ number: String(index + 1), kind, text, tolerance: "" })) }, fields: {},
  });

  it("шаг «Контроль», на который ссылаются, остаётся в списке, а ссылка идёт по номерам списка", () => {
    const op = withSteps([
      ["Операция", "Заправить провод."],
      ["Контроль", "Измерить длину линейкой."],
      ["Операция", "Обжать по переходу 2."],
      ["Контроль", "Осмотреть."],
    ]);
    expect(etkShortSteps(op).steps.map((step) => step.text)).toEqual(["Заправить провод.", "Измерить длину линейкой.", "Обжать по переходу 2."]);
    const shifted = withSteps([["Контроль", "Осмотреть."], ["Операция", "Заправить."], ["Операция", "Повторить, см. переход 2."]]);
    expect(texts(shifted)).toEqual(["Заправить.", "Повторить, см. переход 1."]);
  });

  it("диапазоны, падежи и «п.»/«шаг» переписываются; скрытые внутри диапазона шаги показываются", () => {
    const op = withSteps([
      ["Операция", "Раз."],
      ["Контроль", "Два (контроль)."],
      ["Контроль", "Три (контроль)."],
      ["Операция", "Четыре."],
      ["Операция", "Проверить переходы 2–3, затем по переходу 4, шаги 1 и 4, п. 4. Переходов 2-4 достаточно."],
    ]);
    expect(texts(op).at(-1)).toBe("Проверить переходы 2–3, затем по переходу 4, шаги 1 и 4, п. 4. Переходов 2-4 достаточно.");
    expect(texts(op)).toHaveLength(5);
    const hidden = withSteps([
      ["Контроль", "Лишний."],
      ["Операция", "Раз."],
      ["Контроль", "Два."],
      ["Операция", "Переходы 2–3 и переходу 3, переходе 3, переходом 2, п. 3, шага 2."],
    ]);
    expect(texts(hidden).at(-1)).toBe("Переходы 1–2 и переходу 2, переходе 2, переходом 1, п. 2, шага 1.");
  });

  it("ссылка на несуществующий шаг и «п.» стандарта не меняются", () => {
    const op = withSteps([["Контроль", "Лишний."], ["Операция", "Шаг по ГОСТ 23594-79, п. 1.1.1 и п. 3; см. переход 9."]]);
    expect(texts(op)).toEqual(["Шаг по ГОСТ 23594-79, п. 1.1.1 и п. 3; см. переход 9."]);
  });

  it("размер после слова «шаг» — не ссылка: «с шагом 3 мм», «шаг 2,5 мм» не переписываются и шагов не тянут", () => {
    const op = withSteps([
      ["Контроль", "Лишний."],
      ["Операция", "Раз."],
      ["Контроль", "Скрытый контроль."],
      ["Операция", "Свить с шагом 3 мм, шаг 2,5 мм, шаг 2 витка; затем по переходу 2 с контролем."],
    ]);
    expect(texts(op)).toEqual(["Раз.", "Свить с шагом 3 мм, шаг 2,5 мм, шаг 2 витка; затем по переходу 1 с контролем."]);
  });

  it("ссылка из подтянутого шага тянет и его цель", () => {
    const op = withSteps([["Операция", "Старт, по переходу 2."], ["Контроль", "Контроль, см. переход 3."], ["Контроль", "Глубже."], ["Контроль", "Лишний."]]);
    expect(texts(op)).toEqual(["Старт, по переходу 2.", "Контроль, см. переход 3.", "Глубже."]);
  });
});

describe("etkShortSteps", () => {
  it("резка: числа этого изделия в шагах, а не «по шапке карты»", () => {
    const result = etkShortSteps(cutOp());
    expect(result).toMatchObject({ kind: "cut", composed: true });
    expect(texts(cutOp())).toEqual([
      "Заправить провод НВ4 0,5 красный",
      "Задать длину реза 160 ±3 мм",
      "Зачистить конец А на 3,2 мм под контакт",
      "Зачистить конец Б на 5 мм под лужение",
      "Обжать конец А контактом T-999-01 (20 AWG): аппликатор A14, высота обжима 0,85–0,95 мм",
      "Облудить конец Б на длину зачистки",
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
      .toEqual(["Зачистить конец Б на 4 мм под контакт", "Обжать конец Б контактом T-999-02: аппликатор A7, высота обжима 1,10–1,20 мм"]);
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

describe("etkBenchText: пустые ссылки на чертёж", () => {
  it.each([["по чертежу", ""], ["Согласно чертежу", ""], ["по чертежу и документации изготовителя разъёма", ""], ["L разделки — по чертежу", "L разделки — по чертежу"]])("%j → %j", (text, bench) => {
    expect(etkBenchText(text)).toBe(bench);
  });
});

describe("etkSplitTolerance / etkIsMeasured", () => {
  it.each([
    ["0,85–0,95 мм по ГОСТ 99999-01", "0,85–0,95 мм", "ГОСТ 99999-01"],
    ["IPC/WHMA-A-620F (Раздел 3)", "", "IPC/WHMA-A-620F (Раздел 3)"],
    ["Согласно КД", "", "Согласно КД"],
    ["по чертежу", "", "по чертежу"],
    ["Согласно чертежу", "", "Согласно чертежу"],
    ["по чертежу и документации изготовителя разъёма", "", "по чертежу и документации изготовителя разъёма"],
    ["по чертежу или документации изготовителя разъёма", "", "по чертежу или документации изготовителя разъёма"],
    ["нахлёст — по чертежу, при отсутствии — не менее 5 мм", "не менее 5 мм", "по чертежу"],
    ["L разделки — по чертежу", "", "L разделки — по чертежу"],
    ["29,4 Н (IPC/WHMA-A-620F)", "29,4 Н", "IPC/WHMA-A-620F"],
    ["Время: ≤ 2,0 сек\n\nЗазор: 0,5 - 1,5 мм", "Время: ≤ 2,0 сек; Зазор: 0,5–1,5 мм", ""],
    ["(+/-) 10 °C", "± 10 °C", ""],
    // Ссылка в скобках вынута целиком — от скобок ничего не остаётся («чашка ≥ 75 % ( , )», SDR_GX16 / SDR_BANANA).
    ["чашка ≥ 75 % (ГОСТ Р МЭК 61191-4-2019, п. 5.4.11.2)", "чашка ≥ 75 %", "ГОСТ Р МЭК 61191-4-2019; п. 5.4.11.2"],
    ["не более 1 мм (ГОСТ 23586-96, п. 7.5)", "не более 1 мм", "ГОСТ 23586-96; п. 7.5"],
    ["Вылет жилы — по документации изготовителя, не более 1,5 мм (ГОСТ 23592-96, п. 4.6.7); ГОСТ Р 72182.2-2025, п. 5.5.2",
      "Вылет жилы — не более 1,5 мм", "ГОСТ 23592-96; п. 4.6.7; по документации изготовителя; ГОСТ Р 72182.2-2025, п. 5.5.2"],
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

describe("etkCheckRows: остальное требование шага", () => {
  const op = (text: string): Row => ({ ...cutOp(), card: { name: "Резка трубки", steps: [{ number: "1", kind: "Контроль", text, tolerance: "" }], tooling: [] } });

  it("величина — заголовком строки, остальные предложения шага — под ней", () => {
    const [row] = etkCheckRows(op("Проверить длину и положение трубки L. Трубка без надрывов, проколов и заломов; изоляция проводов не повреждена."), undefined, { wrapLen: "30" });
    expect(row.what).toBe("Длина и положение");
    expect(row.rest).toBe("Трубка без надрывов, проколов и заломов; изоляция проводов не повреждена");
  });

  it("шаг только про измерение — остатка нет", () => {
    expect(etkCheckRows(op("Проверить длину и положение трубки L."), undefined, { wrapLen: "30" })[0].rest).toBe("");
  });

  it("шаг без величины — остаток пуст (весь текст уже в «Что проверить»)", () => {
    expect(etkCheckRows(op("Осмотреть края отрезков. Рез должен быть ровным."))[0].rest).toBe("");
  });
});

describe("etkCheckRows", () => {
  it("что · чем · норма: инструмент из карты операции, норма — число шага или изделия", () => {
    expect(etkCheckRows(cutOp())).toEqual([
      { number: "2", what: "Длина реза", kind: "Инструментальный контроль", tool: "Линейка металлическая 300 мм", norm: "160 ±3 мм", reference: "IPC/WHMA-A-620F (Раздел 3)", measured: true, rest: "", note: "" },
      { number: "3", what: "Высота обжима", kind: "", tool: "MK-1 — Микрометр для высоты обжима · СИ.999", norm: "0,85–0,95 мм", reference: "ГОСТ 99999-01", measured: true, rest: "", note: "" },
      { number: "4", what: "Осмотреть зачищенные концы", kind: "Визуальный контроль", tool: "", norm: "IPC/WHMA-A-620F (Раздел 3)", reference: "IPC/WHMA-A-620F (Раздел 3)", measured: false, rest: "", note: "" },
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
    expect(rows.find((row) => row.number === "8")).toMatchObject({ what: "Длина реза, зачистка, лужение", norm: "170 ±3 мм; А 3,2 мм, Б 3 мм" });
    expect(etkCheckRows(wireOps[1]).map((row) => [row.kind, row.tool, row.measured]))
      .toEqual([["Контроль фиксации (защёлкнул — потяни)", "", false], ["Визуальный контроль", "", false]]);
    // Что проверить — само указание шага, а не его заголовок.
    expect(etkCheckRows(wireOps[1]).map((row) => row.what)).toEqual([
      expect.stringMatching(/^Произвести легкое потягивание за провод в обратном направлении/),
      expect.stringMatching(/^Правильность распиновки по цветовой маркировке проводов: осмотреть лицевую/),
    ]);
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
    // Буква конца — «А» / «Б» (etkEndText): метка генератора «Надеть гильзу (В)» на листе — «Надеть гильзу (Б)».
    expect(labels).toEqual(config.ops.map((op) => etkEndText(String(op.label))));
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
    expect(etkHandoff(coaxOps[5], coaxDoc)).toMatchObject({ block: "Кабель с трубками и деталями", label: "4", nextPf: "ПФ 5", qty: 15 });
    expect(etkHandoff(wireOps[0], { ...wireDoc, route: undefined })).toBeNull();
    expect(etkHandoff(wireOps[0], null)).toBeNull();
  });

  it("результат без нормы — количество по схеме и тиражу", () => {
    const op = { ...wireOps[0], result: [{ name: "Провода", norm: "", unit: "Шт." }] };
    expect(etkHandoff(op, wireDoc)).toMatchObject({ qty: 500, unit: "шт" });
  });
});

describe("ревью #1391: числа листа не теряются и не выдумываются", () => {
  const prs = (crimpEnds: Row[], strip: Row = {}): Row => ({
    type: "prsTerm", side: "A", fields: { crimpEnds, strip },
    card: { steps: [
      { number: "1", kind: "Контроль", text: "Измерить микрометром высоту опрессовки.", tolerance: "IPC/WHMA-A-620F (Раздел 5)" },
      { number: "2", kind: "Контроль", text: "Провести испытание на разрыв.", tolerance: "" },
      { number: "3", kind: "Контроль", text: "Измерить длину зачистки штангенциркулем.", tolerance: "" },
    ] },
  });

  it("1. расчётная норма — с пометкой в шаге и в проверке, пометка отдельно данными", () => {
    const op = prs([{ ends: ["A"], art: "T-999-03", section: "0,35 мм²", applicator: "A9", crimpHeight: "0,99–1,10", pullForce: "30",
      crimpHeightNote: "расчётная: ближайшее сечение +10 %", pullForceNote: "расчётная: по сечению" }]);
    const step = etkShortSteps(op).steps.find((item) => item.text.startsWith("Обжать"));
    expect(step).toMatchObject({
      text: "Обжать конец А контактом T-999-03 (0,35 мм²): аппликатор A9, высота обжима 0,99–1,10 мм (расчётная: ближайшее сечение +10 %)",
      note: "расчётная: ближайшее сечение +10 %",
    });
    const [height, pull] = etkCheckRows(op);
    expect(height).toMatchObject({ norm: "0,99–1,10 мм (расчётная: ближайшее сечение +10 %)", note: "расчётная: ближайшее сечение +10 %", measured: true });
    expect(pull).toMatchObject({ norm: "≥ 30 Н (расчётная: по сечению)", note: "расчётная: по сечению" });
    const own = { ...op, card: { steps: [{ number: "1", kind: "Контроль", text: "Измерить высоту опрессовки.", tolerance: "0,99–1,10 мм" }] } };
    expect(etkCheckRows(own)[0].norm).toBe("0,99–1,10 мм (расчётная: ближайшее сечение +10 %)");
  });

  it("2. зачистка — по записи каждого конца, не первой", () => {
    const op = prs([
      { ends: ["A"], art: "T-999-03", section: "20 AWG", crimpHeight: "0,9", strip: "3" },
      { ends: ["B"], art: "T-999-04", section: "20 AWG", crimpHeight: "1,0", strip: "4" },
    ]);
    const steps = texts(op);
    expect(steps).toContain("Зачистить конец А на 3 мм под контакт");
    expect(steps).toContain("Зачистить конец Б на 4 мм под контакт");
    expect(etkCheckRows(op)[2].norm).toBe("А 3 мм, Б 4 мм");
    const same = prs([{ ends: ["A"], art: "T-1", crimpHeight: "0,9", strip: "3" }, { ends: ["B"], art: "T-2", crimpHeight: "1,0", strip: "3" }]);
    expect(texts(same)).toContain("Зачистить концы А и Б на 3 мм под контакт");
    const cut = cutOp({ code: "CUT_WIRE+2crimp", fields: { strip: {}, crimpEnds: [
      { ends: ["A"], art: "T-999-01", section: "20 AWG", crimpHeight: "0,9", strip: "3" },
      { ends: ["B"], art: "T-999-02", section: "20 AWG", crimpHeight: "1,0", strip: "4" }] } });
    expect(texts(cut)).toEqual(expect.arrayContaining(["Зачистить конец А на 3 мм под контакт", "Зачистить конец Б на 4 мм под контакт"]));
    const sections = prs([
      { ends: ["A"], art: "T-1", section: "0,35 мм²", crimpHeight: "0,7", strip: "3" },
      { ends: ["A"], art: "T-1", section: "0,5 мм²", crimpHeight: "0,8", strip: "3,5" },
    ]);
    expect(texts(sections)).toEqual(expect.arrayContaining(["Зачистить конец А (0,35 мм²) на 3 мм под контакт", "Зачистить конец А (0,5 мм²) на 3,5 мм под контакт"]));
  });

  it("3. разные нормы сечений подписаны сечением или концом", () => {
    const op = prs([
      { ends: ["A"], art: "T-1", section: "0,35 мм²", crimpHeight: "0,60–0,70", pullForce: "20" },
      { ends: ["A"], art: "T-1", section: "0,5 мм²", crimpHeight: "0,80–0,90", pullForce: "30" },
    ]);
    expect(etkCheckRows(op)[0].norm).toBe("0,35 мм²: 0,60–0,70 мм; 0,5 мм²: 0,80–0,90 мм");
    expect(etkCheckRows(op)[1].norm).toBe("0,35 мм²: ≥ 20 Н; 0,5 мм²: ≥ 30 Н");
    const ends = prs([{ ends: ["A"], art: "T-1", crimpHeight: "0,7" }, { ends: ["B"], art: "T-2", crimpHeight: "0,9" }]);
    expect(etkCheckRows(ends)[0].norm).toBe("конец А: 0,7 мм; конец Б: 0,9 мм");
    const one = prs([{ ends: ["A"], art: "T-1", section: "0,35 мм²", crimpHeight: "0,7" }, { ends: ["B"], art: "T-2", section: "0,5 мм²", crimpHeight: "0,7" }]);
    expect(etkCheckRows(one)[0].norm).toBe("0,7 мм");
  });

  it.each([
    ["по п. 5.3", "", "по п. 5.3"],
    ["IEC 60352-2", "", "IEC 60352-2"],
    ["ISO 9001", "", "ISO 9001"],
    ["DIN 46228-4", "", "DIN 46228-4"],
    ["MIL-STD-202", "", "MIL-STD-202"],
    ["МЭК 60352-2", "", "МЭК 60352-2"],
    ["СТО ФРАК-001", "", "СТО ФРАК-001"],
    ["ТУ 16-505.437-82", "", "ТУ 16-505.437-82"],
    ["РД 50-123", "", "РД 50-123"],
    ["ОСТ 4.091.001", "", "ОСТ 4.091.001"],
    ["ГОСТ 23587-96", "", "ГОСТ 23587-96"],
    ["IPC/WHMA-A-620 п. 5.3", "", "IPC/WHMA-A-620 п. 5.3"],
    ["Раздел 3; ±3 мм", "±3 мм", "Раздел 3"],
    ["0,85–0,95 мм по ГОСТ 99999-01", "0,85–0,95 мм", "ГОСТ 99999-01"],
    ["не менее 34,3 Н", "не менее 34,3 Н", ""],
    ["табл. 2, рис. 4", "", "табл. 2, рис. 4"],
  ])("4. %j → допуск %j, ссылка %j", (text, tolerance, reference) => {
    expect(etkSplitTolerance(text)).toEqual({ tolerance, reference });
    expect(etkIsMeasured({ kind: "Контроль", tolerance: text })).toBe(tolerance !== "");
  });

  it("5. тираж — partQty конфигурации, затем комплект; «×N на изделие» стрелки; без тиража — null", () => {
    const route = { blocks: [
      { key: "w", name: "Провода", ops: [1], final: false }, { key: "f", name: "Жгут ЖД-1", ops: [2], final: true },
    ], edges: [{ from: "w", to: "f", per_unit: 2 }] };
    const op = { position: 1, result: [] };
    expect(etkHandoff(op, { route, kit: { part_quantity: "10" } })).toMatchObject({ qty: 20, nextPf: "ПФ 2" });
    expect(etkHandoff(op, { route, kit: { part_quantity: "10" }, build_config: { partQty: 40 } })).toMatchObject({ qty: 80 });
    expect(etkHandoff(op, { route, build_config: { partQty: "5" } })).toMatchObject({ qty: 10 });
    const none = etkHandoff(op, { route });
    expect(none).toMatchObject({ qty: null, block: "Провода" });
    expect(none?.text).toBe("Сдать: Провода → ПФ 2 «Жгут ЖД-1»");
  });

  it("6. зачистка диапазоном или с допуском остаётся как в карте", () => {
    expect(texts(cutOp({ fields: { crimpEnds: [{ ends: ["A"], art: "T-1", crimpHeight: "0,9", strip: "3,2±0,2" }], strip: { a: true, b: true, lenA: "", lenB: "4–5" } } })))
      .toEqual(expect.arrayContaining(["Зачистить конец А на 3,2±0,2 мм под контакт", "Зачистить конец Б на 4–5 мм под лужение"]));
  });

  it("7. запись без сечения подписана проводом", () => {
    const op = prs([
      { ends: ["A"], art: "T-1", wire: "НВ4 0,2", section: "", crimpHeight: "0,7" },
      { ends: ["A"], art: "T-1", wire: "НВ4 0,5", section: "", crimpHeight: "0,9" },
    ]);
    expect(texts(op)).toEqual(expect.arrayContaining([
      "Обжать конец А контактом T-1 (НВ4 0,2): высота обжима 0,7 мм", "Обжать конец А контактом T-1 (НВ4 0,5): высота обжима 0,9 мм"]));
    expect(etkCheckRows(op)[0].norm).toBe("НВ4 0,2: 0,7 мм; НВ4 0,5: 0,9 мм");
  });

  it("8. последняя операция ПФ — наибольший номер, порядок списка блока не важен", () => {
    const route = { blocks: [{ key: "a", name: "Ветвь A6", ops: [5, 3], final: true }], edges: [] };
    const doc = { route, kit: { part_quantity: "4" } };
    expect(etkHandoff({ position: 5 }, doc)).toMatchObject({ block: "Ветвь A6", qty: 4, final: true });
    expect(etkHandoff({ position: 3 }, doc)).toBeNull();
  });

  it.each([
    ["не более 2", "не более 2", ""],
    ["не менее 34,3", "не менее 34,3", ""],
    ["34,3", "34,3", ""],
    ["2–3", "2–3", ""],
    ["3-5", "3–5", ""],
    ["5 Вт", "5 Вт", ""],
    ["10 МОм", "10 МОм", ""],
    ["20 мс", "20 мс", ""],
    ["0,5 Н·м", "0,5 Н·м", ""],
    ["ГОСТ 23587-96 3 мм", "3 мм", "ГОСТ 23587-96"],
    ["ГОСТ Р МЭК 61191-4-2019", "", "ГОСТ Р МЭК 61191-4-2019"],
    ["ГОСТ Р МЭК 61191-4-2019 0,5 мм", "0,5 мм", "ГОСТ Р МЭК 61191-4-2019"],
    ["ГОСТ IEC 60352-2", "", "ГОСТ IEC 60352-2"],
    ["п. 5.3 0,5–1,5 мм", "0,5–1,5 мм", "п. 5.3"],
    ["без наплывов", "", "без наплывов"],
    ["IPC/WHMA-A-620F (Раздел 3, 4, 5)", "", "IPC/WHMA-A-620F (Раздел 3, 4, 5)"],
    // «ДИ», расписанное сборщиком ЭТК (etk_wording, 12.12): ссылка, а не часть допуска
    ["(240 ± 10) °С, по документации изготовителя припоя", "(240 ± 10) °С", "по документации изготовителя припоя"],
    ["по документации изготовителя (15 мм)", "(15 мм)", "по документации изготовителя"],  // как было с «по ДИ (15 мм)»
    ["по документации изготовителя трубки", "", "по документации изготовителя трубки"],
    ["по руководству изготовителя станка", "", "по руководству изготовителя станка"],
    ["по КД или документации изготовителя разъёма", "", "по КД или документации изготовителя разъёма"],
    ["Высота 1,2 мм по документации Weipu", "Высота 1,2 мм", "по документации Weipu"],
  ])("a. %j → допуск %j, ссылка %j", (text, tolerance, reference) => {
    expect(etkSplitTolerance(text)).toEqual({ tolerance, reference });
    expect(etkIsMeasured({ kind: "Контроль", tolerance: text })).toBe(tolerance !== "");
  });

  it("a2. «по документации изготовителя» без предмета у станка не показывается, как «по ДИ»", () => {
    expect(etkBenchText("по документации изготовителя")).toBe("");
    expect(etkBenchText("По документации изготовителя; ГОСТ Р 72182.2-2025, п. 7.1, табл. 4")).toBe("ГОСТ Р 72182.2-2025, п. 7.1, табл. 4");
    expect(etkBenchText("по КД / документации изготовителя")).toBe("");
    expect(etkBenchText("по документации изготовителя трубки")).toBe("по документации изготовителя трубки");
  });

  it("b. пометка расчётной нормы не приклеивается к чужому допуску", () => {
    const op = prs([{ ends: ["A"], art: "T-1", crimpHeight: "0,99–1,10", crimpHeightNote: "расчётная: +10 %" }]);
    const step = { number: "1", kind: "Контроль", text: "Измерить микрометром высоту опрессовки.", tolerance: "±0,02 мм" };
    expect(etkCheckRows({ ...op, card: { steps: [step] } })[0]).toMatchObject({ norm: "±0,02 мм", note: "расчётная: +10 %" });
    const pull = prs([{ ends: ["A"], art: "T-1", crimpHeight: "0,9", pullForce: "30", pullForceNote: "расчётная: по сечению" }]);
    const both = { number: "1", kind: "Контроль", text: "Измерить высоту опрессовки, провести испытание на разрыв.", tolerance: "0,9 мм" };
    expect(etkCheckRows({ ...pull, card: { steps: [both] } })[0]).toMatchObject({ norm: "0,9 мм", note: "расчётная: по сечению" });
  });

  it("c. зачистка 0 — ни шага, ни нормы", () => {
    const op = prs([{ ends: ["A"], art: "T-1", crimpHeight: "0,9", strip: "0" }, { ends: ["B"], art: "T-2", crimpHeight: "1,0", strip: "0,0" }]);
    expect(texts(op).some((text) => text.startsWith("Зачистить"))).toBe(false);
    expect(etkCheckRows(op)[2].norm).toBe("");
  });

  it("d. одна длина, разные сечения концов — по строке на конец со своим сечением", () => {
    const op = prs([
      { ends: ["A"], art: "T-1", section: "0,35 мм²", crimpHeight: "0,7", strip: "3" },
      { ends: ["B"], art: "T-2", section: "0,5 мм²", crimpHeight: "0,9", strip: "3" },
    ]);
    const steps = texts(op).filter((text) => text.startsWith("Зачистить"));
    expect(steps).toEqual(["Зачистить конец А (0,35 мм²) на 3 мм под контакт", "Зачистить конец Б (0,5 мм²) на 3 мм под контакт"]);
    expect(etkCheckRows(op)[2].norm).toBe("А (0,35 мм²) 3 мм, Б (0,5 мм²) 3 мм");
  });

  it("9. метка: qty — на изделие (и у коаксиальных: на сборку или по кабелю сборки)", () => {
    expect(texts({ type: "insMark", code: "PRINT_MARK_TUBE", card: { name: "Печать маркировки" },
      fields: { marks: [{ target: "Ветвь A6", text: "A6", qty: "2", batch: "80", length: "20" }] } }))
      .toEqual(["Напечатать «A6» — 2 шт на изделие, длина 20 мм"]);
  });
});

describe("лист «У станка» на демо-карте (TC-D3): что читалось плохо", () => {
  it("пустая ссылка «по КД» нормой проверки не становится; ссылка остаётся для «Полного по СТО»", () => {
    expect(etkBenchText("по КД / ЭТК")).toBe("");
    expect(etkBenchText("Согласно КД; ГОСТ 23592-96")).toBe("ГОСТ 23592-96");
    expect(etkBenchText("IPC/WHMA-A-620F (Раздел 3)")).toBe("IPC/WHMA-A-620F (Раздел 3)");
    // Допуск испытания на разрыв «Н» без числа (демо 708К.2, операция 6) — не норма.
    expect(etkBenchText("Н")).toBe("");
    const op = cutOp();
    (op.card as { steps: Row[] }).steps = [{ number: "1", kind: "Контроль", text: "Осмотреть трубку.", tolerance: "по КД / ЭТК" }];
    expect(etkCheckRows(op)[0]).toMatchObject({ norm: "", reference: "по КД / ЭТК", measured: false });
  });

  it("партия разной длины со своими допусками — допуск при каждой длине, длины не повторяются", () => {
    const wires = [150, 150, 440, 1000].map((length) => ({ name: "ПВАМ 0,5 черный", art: "ПВАМ 0,5 черный", qty: 1, length }));
    const op = cutOp({ code: "CUT_WIRE_auto", fields: { wires, lengthKd: "", cutTolerance: "150 мм ±3 мм; 440 мм ±4 мм; 1000 мм ±7 мм", strip: {} } });
    expect(texts(op)).toContain("Задать длину реза 150 ±3 мм ×2, 440 ±4 мм ×1, 1000 ±7 мм ×1");
    const shared = cutOp({ code: "CUT_WIRE_auto", fields: { wires, lengthKd: "", cutTolerance: "±3 мм", strip: {} } });
    expect(texts(shared)).toContain("Задать длину реза 150 мм ×2, 440 мм ×1, 1000 мм ×1, допуск ±3 мм");
  });

  it("что проверяют — первое предложение целиком, точка «п. 1.1.1» в скобках его не обрывает", () => {
    const op = cutOp();
    (op.card as { steps: Row[] }).steps = [{ number: "4", kind: "Контроль",
      text: "Проверить трубку визуально: надпись соответствует КД (ГОСТ 23594-79, п. 1.1.1) и читается. Изоляция не повреждена.", tolerance: "" }];
    expect(etkCheckRows(op)[0].what).toBe("Проверить трубку визуально: надпись соответствует КД (ГОСТ 23594-79, п. 1.1.1) и читается. Изоляция не повреждена");
  });
});

describe("проверки «что · чем · норма» по-человечески (TC-D3, второй круг)", () => {
  const step = (text: string, tolerance = "") => ({ number: "5", kind: "Контроль", text, tolerance });
  const withSteps = (op: Row, steps: Row[]) => ({ ...op, card: { ...(op.card as Row), steps } });

  it("визуальная проверка: указание вместо заголовка, вид проверки — пометкой", () => {
    const op = withSteps(cutOp(), [step("ВИЗУАЛЬНЫЙ КОНТРОЛЬ (IPC/WHMA-A-620F): Проверить качество реза. Торцы должны быть ровными, перпендикулярными оси провода. Не допускается: повреждение изоляции, наличие заусенцев.", "IPC/WHMA-A-620F (Раздел 3)")]);
    expect(etkCheckRows(op)[0]).toMatchObject({
      what: "Качество реза: торцы должны быть ровными, перпендикулярными оси провода. Не допускается: повреждение изоляции, наличие заусенцев",
      kind: "Визуальный контроль", measured: false,
    });
  });

  it("«Осмотреть <что>» не переставляется (падеж) — текст шага как есть", () => {
    const op = withSteps(cutOp(), [step("ВИЗУАЛЬНЫЙ КОНТРОЛЬ: Осмотреть скрутку по всей длине. Повив должен быть равномерным.")]);
    expect(etkCheckRows(op)[0]).toMatchObject({ what: "Осмотреть скрутку по всей длине. Повив должен быть равномерным", kind: "Визуальный контроль" });
  });

  it("«измерить длину тестовых образцов» — длина реза этого изделия, измерение, линейка; фраза-норма не повторяется", () => {
    const op = withSteps(cutOp(), [step("ИНСТРУМЕНТАЛЬНЫЙ КОНТРОЛЬ: Измерить длину тестовых образцов металлической линейкой. Длина должна соответствовать заданной с учетом допуска.", "IPC/WHMA-A-620F (Раздел 3)")]);
    expect(etkCheckRows(op)[0]).toMatchObject({ what: "Длина реза", kind: "Инструментальный контроль", norm: "160 ±3 мм", measured: true, tool: "Линейка металлическая 300 мм" });
    const strip = withSteps(cutOp(), [step("Измерить длину зачистки штангенциркулем.")]);
    expect(etkCheckRows(strip)[0].what).toBe("Зачистка");
  });

  it("резка трубок: длина по КД строкой с назначением", () => {
    const op = withSteps({ type: "cutTut", fields: { lengthKd: "35 мм (концевые); 55 мм (центральные)" }, card: {} }, [step("ИНСТРУМЕНТАЛЬНЫЙ КОНТРОЛЬ: Замерить длину тестовых отрезков штангенциркулем или линейкой.", "по КД")]);
    expect(etkCheckRows(op)[0]).toMatchObject({ what: "Длина реза", norm: "35 мм (концевые); 55 мм (центральные)", measured: true });
  });

  it("шаг свивки: число изделия с допуском шага", () => {
    const op = withSteps({ type: "twist", fields: { twist: { pitch: "20", count: 2 } }, card: {} }, [step("ИНСТРУМЕНТАЛЬНЫЙ КОНТРОЛЬ: Измерить шаг скрутки линейкой.", "(+/-) 1 мм")]);
    expect(etkCheckRows(op)[0]).toMatchObject({ what: "Шаг свивки", norm: "20 ±1 мм", measured: true });
  });

  it("предложение-норма без величины не становится содержанием", () => {
    const op = withSteps(cutOp(), [step("ИНСТРУМЕНТАЛЬНЫЙ КОНТРОЛЬ ГЕОМЕТРИИ: Измерить микрометром высоту опрессовки по жиле. Значение должно строго укладываться в заданный интервал по спецификации (datasheet).", "по КД")]);
    expect(etkCheckRows(op)[0]).toMatchObject({ what: "Высота обжима", kind: "Инструментальный контроль геометрии" });
  });
});

describe("числа резки (TC-D3, второй круг)", () => {
  const wires = (lengths: number[]) => lengths.map((length) => ({ name: "ПВАМ 0,5 черный", art: "ПВАМ 0,5 черный", qty: 1, length }));

  it("допуск не вида «±N мм» — при своей длине в скобках, а не вся строка допусков", () => {
    const op = cutOp({ code: "CUT_WIRE_auto", fields: { wires: wires([150, 440]), lengthKd: "", cutTolerance: "150 мм ±3 мм; 440 мм 0…+5 мм", strip: {} } });
    expect(texts(op)).toContain("Задать длину реза 150 ±3 мм ×1, 440 мм (0…+5 мм) ×1");
  });

  it("больше трёх длин — шаг отсылает к таблице, список не повторяется", () => {
    const op = cutOp({ code: "CUT_WIRE_auto", fields: { wires: wires([150, 230, 300, 440, 1000]), lengthKd: "", cutTolerance: "±3 мм", strip: {} } });
    expect(texts(op)).toContain("Задать длины реза по таблице: 5 длин, 150…1000 мм");
  });

  it("монтаж: строка «Гнёзда» — только до четырёх гнёзд", () => {
    const pins = (count: number): Row => ({ type: "insTerm", connector_article: "DS-04", fields: { wires: Array.from({ length: count }, (_, at) => ({ name: `НВ4 0,2 красный ${at}`, art: "НВ4 0,2 красный", pins: [at + 1] })) } });
    expect(texts(pins(4)).some((text) => text.startsWith("Гнёзда:"))).toBe(true);
    expect(texts(pins(5)).some((text) => text.startsWith("Гнёзда:"))).toBe(false);
    expect(texts(pins(5))[0]).toMatch(/по таблице присоединений/);
  });
});

describe("etkOpShortLabel — короткая строка оглавления", () => {
  it("keeps action and object, drops the lists, quoted marks and dimensions", () => {
    expect(etkOpShortLabel("Печать маркировки на трубке TP80E — «USB.PWR» Ø 6 × 15 мм, «FRX.663К.2.КБ7.{№}» Ø 6 × 30 мм")).toBe("Печать маркировки на трубке TP80E");
    expect(etkOpShortLabel("Надеть ТТК X4 «A6» — ТТК 12/4")).toBe("Надеть ТТК X4");
    expect(etkOpShortLabel("Резка трубки ТВ-50 ПВХ 8мм, 120 мм")).toBe("Резка трубки ТВ-50 ПВХ");
    expect(etkOpShortLabel("Автомат резка + опрессовка · НВ4 0,5 красный, 320 мм · T-01 / лужение")).toBe("Автомат резка + опрессовка");
  });
  it("leaves a short label as it is and never returns an empty line", () => {
    expect(etkOpShortLabel("Резка трубок ТУТ")).toBe("Резка трубок ТУТ");
    expect(etkOpShortLabel("Монтаж терминалов в колодку X1")).toBe("Монтаж терминалов в колодку X1");
    expect(etkOpShortLabel("«A6»")).toBe("«A6»");
  });
});

describe("etkOpShortLabels — одинаковые короткие строки одной карты", () => {
  it("четыре резки с разными предметами остаются различимыми, без размеров и длинных списков", () => {
    const labels = ["Резка с разделкой — X1", "Резка с разделкой — X3, X4", "Резка с разделкой — ПВАМ 1,0 красный, 320 мм", "Резка с разделкой — X5 · НВ4 0,5, 200 мм"];
    const shorts = etkOpShortLabels(labels);
    expect(shorts).toEqual(["Резка с разделкой — X1", "Резка с разделкой — X3, X4", "Резка с разделкой — ПВАМ 1,0 красный", "Резка с разделкой — X5"]);
    expect(new Set(shorts).size).toBe(4);
  });
  it("одна операция и операции с разными короткими строками остаются с обычной короткой строкой", () => {
    expect(etkOpShortLabels(["Резка с разделкой — X1", "Монтаж терминалов в колодку X1"])).toEqual(["Резка с разделкой", "Монтаж терминалов в колодку X1"]);
  });
  it("длинный предмет обрезается многоточием", () => {
    const [first] = etkOpShortLabels([`Резка с разделкой — ${"ПВАМ ".repeat(20)}`, "Резка с разделкой — X1"]);
    expect(first.endsWith("…")).toBe(true);
    expect(first.length).toBeLessThan(70);
  });
});
