import { describe, expect, it } from "vitest";
import { KIT_NOT_IN_OPERATIONS_KEY_, LENGTH_MISSING_, canonNumber_, lengthValue_, initState, makeGen, parseDecimal_, parseNumberInput_, type GenData, type GenState } from "./tcGenLogic";
import { autoConfig } from "./tcGenBatch";

// Обход 08.12 (TC-GEN): «150,5» в «Длине по чертежу» становилось 1505 и ЭТК выдавалась с 10-кратной длиной реза; ЭТК 713К.4
// выдавалась без опрессовки — 8 контактов SXH («Клемма» в составе) не попадали ни в одну операцию.

const templates = [
  { id: "cut", title: "CUT_WIRE_auto | Резка", category: "Резка" },
  { id: "prs", title: "PRS_TERMINAL_2.50 | Опрессовка терминалов", category: "Опрессовка терминалов" },
  { id: "ins", title: "INS_terminal_2.50 | Монтаж терминалов", category: "Монтаж терминалов" },
];

/** Состав демо-стенда 713К.4 КБ1 (scripts/demo/seed_kitset.py): контакт записан типом «Клемма». */
const kit713 = [
  { id: "c", type: "Корпус", name: "Корпус JST XHP-4", art: "XHP-4", qty: 2 },
  { id: "t", type: "Клемма", name: "Клемма JST SXH-001T-P0.6", art: "SXH-001T-P0.6", qty: 8 },
  { id: "w", type: "Провод", name: "Провод НВ4 0,5 мм²", art: "НВ4 0,5", qty: 1.2 },
];

function data(components: GenData["components"]): GenData {
  return {
    components, assemblyInfo: { "Индекс": "КБ1", "Наименование": "Жгут питания платы XHP-4" }, templates,
    ops: [{ opNumber: "CUT_WIRE_auto", opName: "Резка", tOp: "3.50", tPrep: "60", tMachine: "" }],
    terRecords: [{ article: "SXH-001T-P0.6", step: "2.50", strip: "2", lPlus: "5", lMinus: "0", applicator: "S12", awgFrom: "28", awgTo: "22", mm2From: "0,08", mm2To: "0,35" }],
    coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [],
  };
}

/** «Межплатная» 1+1: 4 провода НВ4 между двумя XHP-4 (как на шагах обхода). */
const inter = (D: GenData): GenState => {
  const S = initState(D);
  return { ...S, tab: "inter", advancedLength: false, wires: S.wires.map((w) => ({ ...w, qty: 4 })) };
};

/** Ввод в «Длину по чертежу» — так же, как поле формы (TcGenerator: sharedLengthText + drawingLength). */
const typeLength = (S: GenState, text: string): GenState => ({ ...S, sharedLengthText: text, drawingLength: parseNumberInput_(text).value || 0 });

describe("parseNumberInput_ — числа полей генератора", () => {
  it.each([
    ["150,5", 150.5], ["150.5", 150.5], [" 150 ", 150], ["0", 0], ["1 000,5", 1000.5], ["1 000", 1000], ["12 345.25", 12345.25], ["3,50", 3.5],
  ])("«%s» → %s", (text, value) => {
    expect(parseNumberInput_(text)).toEqual({ value, error: "" });
  });

  it.each(["150,5,", "150,", ",5", "15,0,5", "1.000,5", "1,000.5", "150 мм", "abc", "-5", "1 00", "15 0", "1  000"])("«%s» — ошибка, не догадка", (text) => {
    const parsed = parseNumberInput_(text);
    expect(parsed.value).toBeNull();
    expect(parsed.error).toContain("не число");
    expect(parsed.error).toContain("150,5");
  });

  it("empty is no number and no error", () => {
    expect(parseNumberInput_("")).toEqual({ value: null, error: "" });
    expect(parseNumberInput_("   ")).toEqual({ value: null, error: "" });
    expect(parseNumberInput_(undefined)).toEqual({ value: null, error: "" });
  });

  it("parseDecimal_ reads thousands spaces and keeps its old reading of non-numbers", () => {
    expect(parseDecimal_("1 000,5")).toBe(1000.5);
    expect(parseDecimal_("150,5")).toBe(150.5);
    expect(parseDecimal_(150.5)).toBe(150.5);
    expect(parseDecimal_("0,5 мм²")).toBe(0.5);
    expect(parseDecimal_("-3")).toBe(-3);
  });

  it("canonNumber_ sends the server a dot number without spaces; a dot record stays as is", () => {
    expect(canonNumber_("3,5")).toBe("3.5");
    expect(canonNumber_("1 800")).toBe("1800");
    expect(canonNumber_("3.50")).toBe("3.50");
    expect(canonNumber_("")).toBe("");
    expect(canonNumber_("3,5,0")).toBe("3,5,0");
  });
});

describe("«Длина по чертежу» → длина реза и выдача ЭТК", () => {
  it("«150,5» gives a 150,5 mm drawing length, not 1505: cut = 150,5 + L+ of both terminals", () => {
    const D = data(kit713);
    const S = typeLength(inter(D), "150,5");
    const check = makeGen(D, S).validate();
    expect(check.error).toBe("");
    expect((check.cfg.wires as Array<{ length: number }>)[0].length).toBe(160.5);
  });

  it("«1 000,5» is 1000,5 mm", () => {
    const D = data(kit713);
    const S = typeLength(inter(D), "1 000,5");
    expect(S.drawingLength).toBe(1000.5);
    expect((makeGen(D, S).validate().cfg.wires as Array<{ length: number }>)[0].length).toBe(1010.5);
  });

  it.each(["150,5,", "15,0,5", "150мм"])("«%s» stops «Создать» with the field named — no ETK with a guessed length", (text) => {
    const D = data(kit713);
    const check = makeGen(D, typeLength(inter(D), text)).validate();
    expect(check.error).toBe(`Поле «Длина по чертежу»: «${text}» — не число: введите число, например 150,5.`);
    expect(check.field).toBe("Длина по чертежу");
    expect(check.cfg).toEqual({});
  });

  it("an empty length names the real field «Длина по чертежу» with «ёлочки» and points at it", () => {
    const D = data(kit713);
    const check = makeGen(D, inter(D)).validate();
    expect(check.error).toBe(LENGTH_MISSING_);
    expect(check.error).toBe("Укажите длину кабелей — поле «Длина по чертежу» в блоке «Кабели».");
    expect(check.error).not.toContain('"');
    expect(check.field).toBe("Длина по чертежу");
  });

  it("a per-cable length that is missing names the cable row", () => {
    const D = data(kit713);
    const S: GenState = { ...inter(D), advancedLength: true };
    const check = makeGen(D, { ...S, wires: S.wires.map((w) => ({ ...w, length: 0 })) }).validate();
    expect(check.error).toBe("Укажите длину кабеля 1 — поле «Длина по чертежу» в строке кабеля, блок «Кабели».");
    expect(check.field).toBe("Длина кабеля 1");
  });

  it("a time norm typed with a comma reaches the server as a number; a broken one stops «Создать»", () => {
    const D = data(kit713);
    const S = typeLength(inter(D), "150");
    const cut = makeGen(D, S).getActiveOps().find((spec) => spec.type === "cutWire")!;
    const timed = (tOp: string): GenState => ({ ...S, times: { [cut.opKey]: { tmpl: "cut", tPrep: "1 800", tOp, tMachine: "" } } });
    const ok = makeGen(D, timed("3,5")).validate();
    expect(ok.error).toBe("");
    expect((ok.cfg.ops as Array<Record<string, unknown>>)[0]).toMatchObject({ tOp: "3.5", tPrep: "1800" });
    const bad = makeGen(D, timed("3,5,0")).validate();
    expect(bad.error).toContain("Поле «Операция, сек/шт:");
    expect(bad.error).toContain("«3,5,0» — не число");
  });

  it("a broken number in a hidden option (toggle off) does not stop «Создать»", () => {
    const D = data(kit713);
    const S = typeLength(inter(D), "150");
    expect(makeGen(D, { ...S, freeStrip: { enabled: false, len: "5,5," } }).validate().error).toBe("");
    expect(makeGen(D, { ...S, twist: { ...S.twist, enabled: true, pitch: "1O" } }).validate().field).toBe("Шаг свивки");
  });
});

describe("контакты состава вне операций", () => {
  it("a kit contact typed «Клемма» is offered as the terminal and picked for both connectors", () => {
    const D = data(kit713);
    const opened = initState(D);
    expect(makeGen(D, opened).bomLists().terms.map((c) => c.art)).toEqual(["SXH-001T-P0.6"]);
    expect(opened.endpoints.map((ep) => [ep.side, ep.termId, ep.method])).toEqual([["A", "t", "crimp"], ["B", "t", "crimp"]]);
    // Вкладка — как до 08.12: «Клемма» не переводит состав на «Сложную сборку».
    expect(opened.tab).toBe("inter");
    const S = inter(D);
    const check = makeGen(D, typeLength(S, "150")).validate();
    expect(check.unusedKit).toEqual([]);
    expect((check.cfg.ops as Array<{ type: string }>).map((op) => op.type)).toContain("prsTerm");
  });

  it("contacts no operation uses are named for an explicit «Создать без них»", () => {
    const D = data(kit713);
    const S = typeLength(inter(D), "150");
    const bare: GenState = { ...S, endpoints: S.endpoints.map((ep) => ({ ...ep, termId: "", termAuto: false })) };
    const check = makeGen(D, bare).validate();
    expect(check.error).toBe("");
    expect(check.unusedKit).toEqual(["SXH-001T-P0.6 × 8 — контакт"]);
  });

  it("«Сложная сборка» without a chosen cable: the kit wire is named — an ETK without a cut needs «Создать без них»", () => {
    const D = data(kit713);
    const S: GenState = { ...initState(D), tab: "complex", wires: [{ idx: 0, compId: "", length: 0, qty: 1 }] };
    const check = makeGen(D, S).validate();
    expect(check.error).toBe("");
    expect((check.cfg.ops as Array<{ type: string }>).some((op) => /^cutWire/.test(op.type))).toBe(false);
    expect(check.unusedKit).toEqual(["НВ4 0,5 × 1,2 — провод"]);
  });

  it("contacts used on one side only are not reported", () => {
    const D = data(kit713);
    const S = typeLength(inter(D), "150");
    const oneSide: GenState = { ...S, endpoints: S.endpoints.map((ep) => (ep.side === "B" ? { ...ep, termId: "", termAuto: false } : ep)) };
    expect(makeGen(D, oneSide).validate().unusedKit).toEqual([]);
  });

  it("«Клеммник» is a connector, not a crimp contact", () => {
    const D = data([...kit713, { id: "k", type: "Клеммник", name: "Клеммник винтовой 2P", art: "DG301-5.0-02P", qty: 1 }]);
    expect(makeGen(D, initState(D)).bomLists().terms.map((c) => c.art)).toEqual(["SXH-001T-P0.6"]);
  });
});

describe("ревью #1278: опрессовка, «Клемма» без БД.ТЕР, пакет, границы длины", () => {
  it("a contact chosen in «Терминал» whose crimp operation has no card counts as unused — «Монтаж в разъём» does not take it", () => {
    const D = { ...data(kit713), templates: templates.filter((t) => t.id !== "prs") };
    const S = typeLength(inter(D), "150");
    expect(S.endpoints.every((ep) => ep.termId === "t")).toBe(true);
    const check = makeGen(D, S).validate();
    expect(check.error).toBe("");
    const types = (check.cfg.ops as Array<{ type: string }>).map((op) => op.type);
    expect(types).toContain("insTerm");
    expect(types).not.toContain("prsTerm");
    expect(check.unusedKit).toEqual(["SXH-001T-P0.6 × 8 — контакт"]);
  });

  it("a «Клемма» row without a БД.ТЕР record (WAGO) is not seeded into crimping and is named as not in operations", () => {
    const wago = { id: "g", type: "Клемма", name: "Клемма WAGO 221-412", art: "221-412", qty: 2 };
    const D = data([...kit713, wago]);
    const opened = initState(D);
    expect(makeGen(D, opened).bomLists().terms.map((c) => c.art)).toEqual(["SXH-001T-P0.6"]);
    expect(opened.endpoints.map((ep) => ep.termId)).toEqual(["t", "t"]);
    const check = makeGen(D, typeLength(inter(D), "150")).validate();
    expect(check.unusedKit).toEqual(["221-412 × 2 — клемма, нет в БД.ТЕР"]);
    expect((check.cfg.ops as Array<{ ep?: { termArt?: string } }>).some((op) => op.ep?.termArt === "221-412")).toBe(false);
  });

  it("bulk generation holds an ETK whose kit rows are in no operation: draft config with the list, not issued", () => {
    // Длина — из наименования сборки, как у пакетной генерации по расчёту.
    const named = (D: GenData): GenData => ({ ...D, assemblyInfo: { ...D.assemblyInfo, "Наименование": "Жгут XHP-4 150мм" } });
    const D = named({ ...data(kit713), templates: templates.filter((t) => t.id !== "prs") });
    const result = autoConfig(D);
    expect(result.error).toBe("");
    // Пакетная форма контакты не раздаёт: «нет распиновки» (12.12) держит карту и само по себе — здесь это вторая фраза hold.
    expect(result.hold).toMatch(/^Состав КБ не вошёл в операции: SXH-001T-P0\.6 × 8 — контакт\. Нет распиновки у разъёма .*откройте в генераторе и задайте гнёзда$/);
    expect(result.config?.[KIT_NOT_IN_OPERATIONS_KEY_]).toEqual(["SXH-001T-P0.6 × 8 — контакт"]);
    const clean = autoConfig(named(data(kit713)));
    expect(clean.hold ?? "").not.toContain("Состав КБ");
    expect(clean.config).not.toHaveProperty(KIT_NOT_IN_OPERATIONS_KEY_);
  });

  it.each([
    ["0,5", "Поле «Длина по чертежу»: «0,5» — не меньше 1."],
    ["100000", "Поле «Длина по чертежу»: «100000» — не больше 50000."],
    ["1,000", "Поле «Длина по чертежу»: Уточните длину: 1 мм или 1000 мм — введите без разделителя тысяч."],
  ])("«%s» in «Длина по чертежу» stops «Создать»", (text, error) => {
    const D = data(kit713);
    const check = makeGen(D, typeLength(inter(D), text)).validate();
    expect(check.error).toBe(error);
    expect(check.field).toBe("Длина по чертежу");
  });

  it("a per-cable length out of bounds stops «Создать» too (same w.length as «Распиновка и сростки»)", () => {
    const D = data(kit713);
    const S: GenState = { ...inter(D), advancedLength: true };
    const check = makeGen(D, { ...S, wires: S.wires.map((w) => ({ ...w, length: 0.5 })) }).validate();
    expect(check.error).toBe("Поле «Длина кабеля 1»: «0,5» — не меньше 1.");
  });

  it("coax lengths are checked under the labels the screen uses", () => {
    const D = data(kit713);
    const S: GenState = { ...inter(D), tab: "coax", coax: { ...inter(D).coax, lengthBasis: "cut", len: "1,000" } };
    expect(makeGen(D, S).validate().field).toBe("Длина коакс-кабеля");
  });

  it("lengthValue_ puts into the form only a length that passes the rule — «1,000», «0,5», «100000» leave no length (no 11 mm cut preview)", () => {
    expect(lengthValue_("150,5")).toBe(150.5);
    expect(lengthValue_("1 000,5")).toBe(1000.5);
    expect(lengthValue_("1,000")).toBe(0);
    expect(lengthValue_("0,5")).toBe(0);
    expect(lengthValue_("100000")).toBe(0);
    expect(lengthValue_("15,0,5")).toBe(0);
  });
});
