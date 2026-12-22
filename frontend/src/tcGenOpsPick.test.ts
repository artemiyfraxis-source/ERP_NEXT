// @vitest-environment node
import { describe, expect, it } from "vitest";
import {
  FINE_PITCH_MAX_MM_, GEN_RULES_, opFromFields, GEN_RULES_OPS_, makeGen, MERGED_OPS_, PITCH_TOLERANCE_MM_, pitchMm_, samePitch_, terminalCodeForPitch_,
  terminalCodeRange_, updateEndpoint, type GenData, type GenState,
} from "./tcGenLogic";
import { isNotAcceptable } from "./tcGenCheck";
import { ARCHIVED_CODES, pickData, pickHarness, REF_AFTER, REF_NOW, tmplIdOf } from "./tcGenOpsPick.fixture";

/*
 * Правила 6 (OPS-PICK, ревизия справочника операций 17.12): подбор операции по справочнику. Жгут «Пример-6» и справочник
 * в двух состояниях — tcGenOpsPick.fixture.ts. То, что карты правил 5 и ниже не меняются, — tcGenOpsPickIssued.test.ts.
 */
type Op = Record<string, unknown>;
const build = (D: GenData, S: GenState) => (makeGen(D, S).buildConfig() as { ops: Op[]; genRules?: number });
const code = (ops: Op[], key: string) => String(ops.find((o) => o.opKey === key)?.opNum ?? "");
const without = (ref: typeof REF_NOW, ...codes: string[]) => ({
  templates: ref.templates.filter((t) => !codes.includes(t.title.split("|")[0].trim())),
  ops: ref.ops.filter((o) => !codes.includes(o.opNumber)),
});
const noRow = (ref: typeof REF_NOW, ...codes: string[]) => ({ templates: ref.templates, ops: ref.ops.filter((o) => !codes.includes(o.opNumber)) });

describe("шаг терминала — числом", () => {
  it("запятая, точка, лишние нули и «мм» — одно число; первое число записи; нет числа — null", () => {
    for (const text of ["2,54", "2.54", "2.540", " 2,54 мм", "2,540mm"]) expect(pitchMm_(text), text).toBe(2.54);
    expect(pitchMm_("1,25 / 1")).toBe(1.25);
    expect(pitchMm_("3,96 (5,08)")).toBe(3.96);
    expect(pitchMm_("2")).toBe(2);
    for (const text of ["", "—", "0", "0,0", null, undefined]) expect(pitchMm_(text), String(text)).toBeNull();
  });

  it("допуск 0,005 мм: 2,54 и 2,545 — один шаг, 2,54 и 2,5 — разные", () => {
    expect(PITCH_TOLERANCE_MM_).toBe(0.005);
    expect(samePitch_(2.54, 2.545)).toBe(true);
    expect(samePitch_(1.2, 1.205)).toBe(true);
    expect(samePitch_(2.54, 2.5)).toBe(false);
    expect(samePitch_(1.2, 1.25)).toBe(false);
  });

  it("две строки монтажа: до 1,2 мм (с допуском) — INS_terminal_1.00, 1,25 мм и больше и шаг не известен — INS_terminal_2,54-6,3", () => {
    expect(FINE_PITCH_MAX_MM_).toBe(1.2);
    for (const p of [0.5, 0.8, 1, 1.2, 1.205]) expect(terminalCodeForPitch_(p), String(p)).toBe("INS_terminal_1.00");
    for (const p of [1.21, 1.25, 1.5, 2, 2.5, 2.54, 3.96, 4.2, 6.3, null]) expect(terminalCodeForPitch_(p), String(p)).toBe("INS_terminal_2,54-6,3");
  });

  it("диапазон шагов из кода строки", () => {
    expect(terminalCodeRange_("INS_terminal_1.25")).toEqual([1.25, 1.25]);
    expect(terminalCodeRange_("INS_terminal_2,54-6,3")).toEqual([2.54, 6.3]);
    expect(terminalCodeRange_("INS_terminal_2")).toEqual([2, 2]);
    expect(terminalCodeRange_("PRS_TERMINAL_auto")).toBeNull();
  });
});

describe("правила 6 на жгуте «Пример-6»", () => {
  it("версия: правила 6 — подбор операций с неё; последние правила (7, концы «А/Б») его включают", () => {
    expect(GEN_RULES_OPS_).toBe(6);
    expect(GEN_RULES_).toBeGreaterThan(GEN_RULES_OPS_);
    expect(build(pickData(), pickHarness(pickData(), { rules: 6 })).genRules).toBe(6);
  });

  it("монтаж терминалов по шагу числом: «1,25», «3.96», «2», «2.540», шага нет — от 1,25 мм; «0,80» — до 1,2 мм", () => {
    const D = pickData(), ops = build(D, pickHarness(D, { rules: 6 })).ops;
    // B1 КТ-125 «1,25», B2 КТ-396 «3.96», B3 КТ-080 «0,80», B4 КТ-200 «2», B5 КТ-254 «2.540», B6 КТ-000 без шага.
    expect(["insTermB1", "insTermB2", "insTermB3", "insTermB4", "insTermB5", "insTermB6"].map((k) => code(ops, k))).toEqual([
      "INS_terminal_2,54-6,3", "INS_terminal_2,54-6,3", "INS_terminal_1.00", "INS_terminal_2,54-6,3", "INS_terminal_2,54-6,3", "INS_terminal_2,54-6,3"]);
    expect(ops.find((o) => o.opKey === "insTermB2")).toMatchObject({ tOp: "8" });
    expect(ops.find((o) => o.opKey === "insTermB3")).toMatchObject({ tOp: "10" });
  });

  it("прежние правила на том же жгуте — кусок текста шага: «2» находит «1.25», «3.96» и «2.540» не находят ничего", () => {
    const D = pickData(), ops = build(D, pickHarness(D, { rules: 5 })).ops;
    expect(code(ops, "insTermB4")).toBe("INS_terminal_1.25");
    expect(code(ops, "insTermB2")).toBe("INS_terminal_1.00");
    expect(code(ops, "insTermB5")).toBe("INS_terminal_1.00");
  });

  it("слитые строки: GX12 — SDR_GX16, MR30 — SDR_MR10; справочник сейчас и после прохода по данным дают одну сборку", () => {
    const now = build(pickData(REF_NOW), pickHarness(pickData(REF_NOW), { rules: 6 })).ops;
    const after = build(pickData(REF_AFTER), pickHarness(pickData(REF_AFTER), { rules: 6 })).ops;
    expect(code(now, "solderConnA1")).toBe("SDR_GX16");
    expect(code(now, "solderConnA2")).toBe("SDR_MR10");
    expect(JSON.stringify(after)).toBe(JSON.stringify(now));
    // Ни одна операция не стоит на строке, которая уходит в архив.
    expect(now.map((o) => String(o.opNum)).filter((c) => ARCHIVED_CODES.includes(c))).toEqual([]);
  });

  it("оставшейся строки в библиотеке нет — старая: GX12, MR30 и строки шага 1.25 / 2", () => {
    const ref = without(REF_NOW, "SDR_GX16", "SDR_MR10", "INS_terminal_1.00", "INS_terminal_2,54-6,3");
    const D = pickData(ref), ops = build(D, pickHarness(D, { rules: 6 })).ops;
    expect(code(ops, "solderConnA1")).toBe("SDR_GX12");
    expect(code(ops, "solderConnA2")).toBe("SDR_MR30");
    expect(code(ops, "insTermB1")).toBe("INS_terminal_1.25");   // «1,25» — точно
    expect(code(ops, "insTermB4")).toBe("INS_terminal_2");      // «2» — точно, а не «1.25»
    expect(code(ops, "insTermB2")).toBe("INS_terminal_2");      // «3.96» — ближайшая
  });

  it("слияние: старый код → оставшийся", () => {
    expect(MERGED_OPS_).toEqual({ "INS_terminal_1.25": "INS_terminal_2,54-6,3", "INS_terminal_1.5": "INS_terminal_2,54-6,3",
      "INS_terminal_2": "INS_terminal_2,54-6,3", SDR_MR30: "SDR_MR10", SDR_GX12: "SDR_GX16", INS_NEYLON: "INS_BRAID" });
  });

  it("провод, зачищенный резкой («Без зачистки (ОТП)»), — PRS_TERMINAL_press; остальные — PRS_TERMINAL_auto; строки press нет — auto", () => {
    const D = pickData(), ops = build(D, pickHarness(D, { rules: 6 })).ops;
    expect(["prsTermB1", "prsTermB2", "prsTermB3", "prsTermB4", "prsTermB5", "prsTermB6"].map((k) => code(ops, k)))
      .toEqual(["PRS_TERMINAL_auto", "PRS_TERMINAL_auto", "PRS_TERMINAL_auto", "PRS_TERMINAL_press", "PRS_TERMINAL_auto", "PRS_TERMINAL_auto"]);
    const D2 = pickData(noRow(REF_NOW, "PRS_TERMINAL_press"));
    expect(code(build(D2, pickHarness(D2, { rules: 6 })).ops, "prsTermB4")).toBe("PRS_TERMINAL_auto");
    // Двойной обжим — тоже зачищает резка.
    let S = pickHarness(D, { rules: 6 });
    S = updateEndpoint(D, S, S.endpoints.filter((e) => e.side === "B")[0].id, { double: true });
    expect(code(build(D, S).ops, "prsTermB1")).toBe("PRS_TERMINAL_press");
  });

  it("лента тканевая — INS_tape; самозаворачивающаяся — INS_WRAP; строки INS_tape нет — INS_WRAP", () => {
    const D = pickData();
    expect(code(build(D, pickHarness(D, { rules: 6 })).ops, "insWrap")).toBe("INS_tape");
    const wrap = pickData(REF_NOW, { components: pickData().components.map((c) => (c.id === "l0" ? { ...c, art: "Лента самозаворачивающаяся 19 мм", name: "Лента самозаворачивающаяся 19 мм" } : c)) });
    expect(code(build(wrap, pickHarness(wrap, { rules: 6 })).ops, "insWrap")).toBe("INS_WRAP");
    const D2 = pickData(noRow(REF_NOW, "INS_tape"));
    expect(code(build(D2, pickHarness(D2, { rules: 6 })).ops, "insWrap")).toBe("INS_WRAP");
  });

  it("разъём без своей карты: общие «Пайка разъёма» и «Монтаж корпуса разъёма», если заведены; иначе — как раньше", () => {
    const D = pickData(REF_AFTER), g = makeGen(D, pickHarness(D, { rules: 6, general: true }));
    const ops = (g.buildConfig() as { ops: Op[] }).ops;
    expect(code(ops, "solderConnA2")).toBe("SDR_CONN");
    expect(ops.find((o) => o.opKey === "housingA2")).toMatchObject({ opNum: "INS_housing_CONN" });
    expect(String(ops.find((o) => o.opKey === "housingA2")?.label)).not.toMatch(/уточнить/);
    // Своя карта главнее общей: GX12 — SDR_GX16, корпус GX — INS_housing_GX.
    expect(code(ops, "solderConnA1")).toBe("SDR_GX16");
    expect(code(ops, "housingA1")).toBe("INS_housing_GX");
    const D0 = pickData(REF_NOW), old = build(D0, pickHarness(D0, { rules: 6, general: true })).ops;
    expect(old.find((o) => o.opKey === "solderConnA2")?.opNum).toBeFalsy();
    expect(String(old.find((o) => o.opKey === "housingA2")?.label)).toMatch(/норма — уточнить/);
  });

  it("карта пайки от другого разъёма, выбранная технологом, остаётся; при общей строке — предупреждение", () => {
    const D = pickData(REF_AFTER);
    let S = pickHarness(D, { rules: 6, general: true });
    S = updateEndpoint(D, S, S.endpoints.filter((e) => e.side === "A")[1].id, { sdrTmpl: "SDR_XT60" });
    const g = makeGen(D, S);
    expect(code((g.buildConfig() as { ops: Op[] }).ops, "solderConnA2")).toBe("SDR_XT60");
    expect(g.validate().warnings.filter((w) => /другого разъёма/.test(w))).toEqual([
      "Пайка X2 (Розетка Пример-РП5): выбрана карта SDR_XT60 другого разъёма — для разъёма без своей карты есть общая «Пайка разъёма» (SDR_CONN)"]);
    // Правила 5 — без предупреждения.
    expect(makeGen(D, { ...S, genRules: 5 }).validate().warnings.filter((w) => /другого разъёма/.test(w))).toEqual([]);
  });
});

describe("перевод карты правил 5 на правила 6", () => {
  it("залипшие карты прежней сборки перевыбираются по новым правилам; окно «Перевести» показывает разницу", () => {
    const D = pickData();
    const S5 = pickHarness(D, { rules: 5 });
    const stuck = { ...S5, selectedTemplates: makeGen(D, S5).stickTemplates() || S5.selectedTemplates };
    const diff = makeGen(D, stuck).rulesDiff_();
    expect(diff.some((row) => row.before === "INS_terminal_1.25" && row.after === "INS_terminal_2,54-6,3")).toBe(true);
    const ops = build(D, { ...stuck, genRules: 6 }).ops;
    expect([code(ops, "insTermB4"), code(ops, "solderConnA1"), code(ops, "prsTermB4"), code(ops, "insWrap")])
      .toEqual(["INS_terminal_2,54-6,3", "SDR_GX16", "PRS_TERMINAL_press", "INS_tape"]);
  });

  it("ручной выбор технолога не перевыбирается", () => {
    const D = pickData();
    const S5 = pickHarness(D, { rules: 5 });
    const S = { ...S5, genRules: 6, selectedTemplates: { ...S5.selectedTemplates, insTermB4: tmplIdOf("INS_terminal_1.5") }, manualTemplates: ["insTermB4"] };
    expect(code(build(D, S).ops, "insTermB4")).toBe("INS_terminal_1.5");
  });
});

describe("архивная карта в черновике формы (#1501)", () => {
  const archivedGx12 = { templateIds: [tmplIdOf("SDR_GX12")], codes: ["sdr_gx12"], names: { [tmplIdOf("SDR_GX12")]: "SDR_GX12" } };
  const draft = (rules: number) => {
    const D = pickData(REF_AFTER, { archived: archivedGx12 });
    const S = pickHarness(D, { rules });
    return { D, S: { ...S, selectedTemplates: { ...S.selectedTemplates, solderConnA1: tmplIdOf("SDR_GX12") } } };
  };

  it("правила 6: предупреждение называет архивную карту и замену", () => {
    const { D, S } = draft(6);
    const g = makeGen(D, S);
    expect(code((g.buildConfig() as { ops: Op[] }).ops, "solderConnA1")).toBe("SDR_GX16");
    expect(g.validate().warnings.filter((w) => /в архиве/.test(w))).toEqual([
      "«Пайка разъёма X1 — GX12-5P гнездо»: карта SDR_GX12 в архиве — в форме вместо неё SDR_GX16. Проверьте операцию: при сохранении ЭТК встанет SDR_GX16."]);
  });

  it("правила 5: замены нет — операция не пропадает молча: «замены нет», названа оставшаяся строка", () => {
    const { D, S } = draft(5);
    const g = makeGen(D, S);
    expect(g.validate().warnings.filter((w) => /в архиве/.test(w))).toEqual([
      "«Пайка разъёма X1 — GX12-5P гнездо»: карта SDR_GX12 в архиве, замены в библиотеке нет (строка слита в SDR_GX16) — выберите карту, иначе операции не будет в ЭТК."]);
  });

  it("архивная карта, которая есть в этой ЭТК (в библиотеке формы она осталась), — без предупреждения", () => {
    const D = pickData(REF_NOW, { archived: archivedGx12 });
    const S = pickHarness(D, { rules: 5 });
    expect(makeGen(D, S).validate().warnings.filter((w) => /в архиве/.test(w))).toEqual([]);
  });
});

describe("ревью #1523", () => {
  it("записи шага из БД.ТЕР: отрицательный, ноль, пусто, тире — шага нет; 1,2049 и 1,205 — до 1,2 мм; «1,25 / 1», «2,54 мм» — от 1,25", () => {
    for (const text of ["-1,0", "0", "", "—"]) expect(pitchMm_(text), text).toBeNull();
    const card = (text: string) => terminalCodeForPitch_(pitchMm_(text));
    expect(card("1,2049")).toBe("INS_terminal_1.00");
    expect(card("1,205")).toBe("INS_terminal_1.00");
    expect(card("1,25 / 1")).toBe("INS_terminal_2,54-6,3");
    expect(card("2,54 мм")).toBe("INS_terminal_2,54-6,3");
    expect(card("-1,0")).toBe("INS_terminal_2,54-6,3");   // шага нет — строка от 1,25
  });

  it("шага нет и строки от 1,25 мм в библиотеке нет — прежний ход: первая карта категории «Монтаж терминалов» (cands[0])", () => {
    const D = pickData(without(REF_NOW, "INS_terminal_2,54-6,3"));
    const ops = build(D, pickHarness(D, { rules: 6 })).ops;
    // КТ-000 без шага; первая карта категории в библиотеке — INS_terminal_1.00.
    expect(D.templates.find((t) => t.category === "Монтаж терминалов")?.title).toMatch(/^INS_terminal_1\.00 /);
    expect(code(ops, "insTermB6")).toBe("INS_terminal_1.00");
  });

  it("нет INS_TUT_long: правила 6 недоступны — сборка целиком и метка версии по правилам 3, строка «Проверки» говорит об этом", () => {
    const D = pickData(without(REF_NOW, "INS_TUT_long", "HEAT_TYT_long"));
    const at = (rules: number) => build(D, pickHarness(D, { rules }));
    const six = at(6), three = at(3);
    expect(six.genRules).toBe(3);
    expect(JSON.stringify(six)).toBe(JSON.stringify(three));                       // операции и метка не расходятся
    expect(JSON.stringify(build(D, pickHarness(D, { rules: six.genRules! })))).toBe(JSON.stringify(six));   // пересборка по метке — та же
    expect(code(six.ops, "insTermB4")).toBe("INS_terminal_1.25");                  // правила 6 не включились
    const warnings = makeGen(D, pickHarness(D, { rules: 6 })).validate().warnings;
    expect(warnings).toContain("В справочнике нет операции INS_TUT_long (карта и строка БД.ОП) — правила 6 недоступны: карта собрана по правилам 3");
    expect(makeGen(D, pickHarness(D, { rules: 3 })).validate().warnings.filter((w) => /INS_TUT_long/.test(w))).toEqual([]);
    // INS_TUT_long есть — правила 6 и метка 6.
    expect(build(pickData(), pickHarness(pickData(), { rules: 6 })).genRules).toBe(6);
  });

  it("строка про архив и строка про недоступные правила — предупреждения, принимаемые с причиной; сборку карты правил 5 не меняют", () => {
    const archived = { templateIds: [tmplIdOf("SDR_GX12")], codes: ["sdr_gx12"], names: { [tmplIdOf("SDR_GX12")]: "SDR_GX12" } };
    const D = pickData(REF_AFTER, { archived }), plain = pickData(REF_AFTER);
    const S0 = pickHarness(D, { rules: 5 });
    const S = { ...S0, selectedTemplates: { ...S0.selectedTemplates, solderConnA1: tmplIdOf("SDR_GX12") } };
    const g = makeGen(D, S), v = g.validate();
    expect(v.error).toBe("");
    const lines = v.warnings.filter((w) => /в архиве|недоступны/.test(w));
    expect(lines.length).toBeGreaterThan(0);
    lines.forEach((w) => expect(isNotAcceptable(w), w).toBe(false));
    expect(JSON.stringify(g.buildConfig())).toBe(JSON.stringify(makeGen(plain, S).buildConfig()));
  });

  it("INS_tape на ленте вручную, а в строке БД.ОП — станок: строка «проверьте станок и время», выбор тот же", () => {
    const machineRow = (ref: typeof REF_NOW) => ({ templates: ref.templates, ops: ref.ops.map((o) => (o.opNumber === "INS_tape" ? { ...o, machine: "/Машина бандажная для кабельных жгутов" } : o)) });
    const D = pickData(machineRow(REF_NOW)), g = makeGen(D, pickHarness(D, { rules: 6 }));
    expect(code((g.buildConfig() as { ops: Op[] }).ops, "insWrap")).toBe("INS_tape");
    expect(g.validate().warnings.filter((w) => /станок/.test(w))).toEqual([
      "Лента вручную — INS_tape, а в строке БД.ОП станок «Машина бандажная для кабельных жгутов»: проверьте станок и время INS_tape"]);
    // Станка в строке нет, лента самозаворачивающаяся (INS_WRAP) или правила 5 — строки нет.
    const none = (data: GenData, rules = 6) => makeGen(data, pickHarness(data, { rules })).validate().warnings.filter((w) => /станок «/.test(w));
    expect(none(pickData())).toEqual([]);
    expect(none(D, 5)).toEqual([]);
    const wrap = pickData(machineRow(REF_NOW), { components: pickData().components.map((c) => (c.id === "l0" ? { ...c, art: "Лента самозаворачивающаяся 19 мм", name: "Лента самозаворачивающаяся 19 мм" } : c)) });
    expect(none(wrap)).toEqual([]);
  });

  it("строка БД.ОП несёт «Машину» в форму; пустая — поля нет", () => {
    expect(opFromFields({ opNumber: "INS_tape", "Машина": "/Машина бандажная" }).machine).toBe("/Машина бандажная");
    expect("machine" in opFromFields({ opNumber: "INS_TUT" })).toBe(false);
  });
});
