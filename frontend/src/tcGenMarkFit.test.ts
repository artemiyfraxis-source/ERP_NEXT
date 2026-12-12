// @vitest-environment node
import { expect, it } from "vitest";
import { markPlan } from "./GenMarkTable";
import { genSnapshot, snapshotFromConfig } from "./genBuildState";
import { initState, makeGen, type GenData, type GenState } from "./tcGenLogic";
import {
  kitMarkParse, markLenShort, markMaterialOptions, markMaterialShort, markTextLenMm, markTubeSize, markMatsFromRecords, markPlaceText, markPrinterFromConfig, markPrinterOfCalc, markRowsByConnectors, markRowsFromConfig,
  MARK_KIND_ITEM, MARK_KIND_TP80E, markRowsFromKit, markSpecs, markTargetIs, markTargets, markTubeOfSize, mergeMarkRows, newMarkRow,
} from "./tcGenMarks";
import { DSA, harness, R } from "./tcGenRealHarness.fixture";

/*
 * Маркировка ветвей и изделия (10.12, проход 713К.4.1, G09–G15): позиции состава «Маркировка "X" d/dмм» сразу дают строки меток
 * (надпись X, трубка d/d справочника, позиция привязана), цель — ветвь разъёма, метки надевает своя операция с таблицей мест,
 * «Чем печатаем» — один выбор на таблицу, по умолчанию из расчёта.
 */
const MATS = markMatsFromRecords([
  { "Наименование": "ТУТнг 4/2 черная", "Группа": "ТУТ", "Ед. изм.": "м" },
  { "Наименование": "ТУТ(HF) 4/2 белая", "Группа": "ТУТ", "Ед. изм.": "м" },
  { "Наименование": "ТУТ(HF) 4/2 прозрачная", "Группа": "ТУТ", "Ед. изм.": "м" },
  { "Наименование": "ТУТ 8/4 белая", "Группа": "ТУТ", "Ед. изм.": "м" },
  { "Наименование": "ТТК 3/1 черная", "Группа": "ТТК", "Ед. изм.": "м" },
  { "Наименование": "Бирка маркировочная TMS-SCE-1/4-2.0-4 жёлтая", "Группа": "бирка", "Ед. изм.": "шт" },
]);
const DM: GenData = { ...DSA, markMats: MATS };
const KIT_MARKS = ["5", "I3", "C", "A6"].map((text) => ({ art: `Маркировка "${text}" 4/2мм`, name: `Маркировка "${text}" 4/2мм`, qty: 1 }));

it("a kit position «Маркировка ‹X› d/dмм» is text X + tube d/d; the tube comes from the reference base, white first", () => {
  expect(kitMarkParse({ name: 'Маркировка "A6" 4/2мм' })).toEqual({ text: "A6", size: { before: 4, after: 2 } });
  expect(kitMarkParse({ name: "Бирка маркировочная" })).toBeNull();
  expect(markTubeOfSize(MATS, { before: 4, after: 2 })).toBe("ТУТ(HF) 4/2 белая");
  expect(markTubeOfSize([], { before: 4, after: 2 })).toBe("Трубка термоусаживаемая 4/2 мм");
  const rows = markRowsFromKit([...KIT_MARKS, { art: "Бирка ТМ", name: "Бирка ТМ", qty: 2 }], MATS, [{ name: "A6", art: "SMR-04V-B" }]);
  expect(rows.map((row) => [row.target, row.text, row.material, row.kit, row.qty, row.place, row.len])).toEqual([
    // Разъёма с такой надписью нет — место «По КД», не «от корпуса разъёма» без разъёма (ревью 10.12).
    ["", "5", "ТУТ(HF) 4/2 белая", 'Маркировка "5" 4/2мм', "1", "kd", "15"],
    ["", "I3", "ТУТ(HF) 4/2 белая", 'Маркировка "I3" 4/2мм', "1", "kd", "15"],
    ["", "C", "ТУТ(HF) 4/2 белая", 'Маркировка "C" 4/2мм', "1", "kd", "15"],
    ["Ветвь A6 (SMR-04V-B)", "A6", "ТУТ(HF) 4/2 белая", 'Маркировка "A6" 4/2мм', "1", "body", "15"],
  ]);
  expect(markPlaceText(newMarkRow({ place: "body", mm: "20" }))).toBe("20 мм от корпуса разъёма");
  expect(markPlaceText(newMarkRow({ place: "body" }))).toBe("от корпуса разъёма, мм по чертежу");
});

it("«Вид / материал» lists real materials only: no text-bearing kit positions, tubes of the row's own size", () => {
  const row = markRowsFromKit(KIT_MARKS.slice(0, 1), MATS)[0];
  const options = markMaterialOptions(row, [...KIT_MARKS, { art: "Бирка ТМ" }], MATS, true);
  expect(options).toEqual(["Термотрубка", "Хлястик", "Термотрубка TP80E (авто Ø)", "Бирка ТМ", "Бирка маркировочная TMS-SCE-1/4-2.0-4 жёлтая",
    "ТУТнг 4/2 черная", "ТУТ(HF) 4/2 белая", "ТУТ(HF) 4/2 прозрачная"]);
  expect(options.some((name) => /"/.test(name))).toBe(false);
  // Строка без размера — все трубки справочника.
  expect(markMaterialOptions(newMarkRow({ material: "Термотрубка" }), [], MATS, false)).toContain("ТУТ 8/4 белая");
});

it("the composition position stays linked: the ETK consumes it, the table shows the reference tube; saved configs round-trip", () => {
  const [row] = markRowsFromKit(KIT_MARKS.slice(3), MATS, [{ name: "A6", art: "SMR-04V-B" }]);
  const [spec] = markSpecs([row], KIT_MARKS);
  expect(spec).toMatchObject({ art: 'Маркировка "A6" 4/2мм', name: 'Маркировка "A6" 4/2мм', kit: true, material: "ТУТ(HF) 4/2 белая",
    target: "Ветвь A6 (SMR-04V-B)", place: "от корпуса разъёма, мм по чертежу", placeKind: "body", lengthMm: 15 });
  expect(markRowsFromConfig({ ops: [{ type: "insMark", marks: [spec] }] })).toEqual([row]);
});

it("an old config (material = the kit position, «Разъём X (…)») opens unchanged and builds the same marks", () => {
  const old = { type: "insMark", marks: [{ art: 'Маркировка "5" 4/2мм', name: 'Маркировка "5" 4/2мм', qty: 1, target: "Разъём 5 (SMR-02V-B)", text: "5",
    place: "у разъёма", placeKind: "conn", placeMm: "", lengthMm: 15 }] };
  const rows = markRowsFromConfig({ ops: [old] });
  expect(rows).toEqual([newMarkRow({ target: "Разъём 5 (SMR-02V-B)", text: "5", material: 'Маркировка "5" 4/2мм', place: "conn", qty: "1", len: "15" })]);
  expect(rows[0].kit).toBeUndefined();
  expect(markSpecs(rows, KIT_MARKS)).toEqual(old.marks);
  // «Разъём X (…)» и «Ветвь X (…)» указывают на один разъём.
  expect([markTargetIs("Разъём 5 (SMR-02V-B)", "5"), markTargetIs("Ветвь 5 (SMR-02V-B)", "5"), markTargetIs("Ветвь 55", "5")]).toEqual([true, true, false]);
  expect(markTargets([{ name: "5", art: "SMR-02V-B" }], [])).toEqual(["Жгут целиком", "Ветвь 5 (SMR-02V-B)", "Разъём 5 (SMR-02V-B)"]);
});

it("a new КБ opens with the marks table pre-filled from the composition; «По разъёмам» adds no rows for connectors without marks", () => {
  const S = initState(DM);
  expect(S.mark).toBe(true);
  expect(S.markRows.map((row) => [row.text, row.material, row.kit])).toEqual(KIT_MARKS.map((m) => [m.art.match(/"(.+)"/)![1], "ТУТ(HF) 4/2 белая", m.art]));
  const gen = makeGen(DM, harness(DM));
  const byConn = markRowsByConnectors(gen.markConnectors_(), "", gen.markComps_(), MATS);
  expect(byConn.map((row) => [row.target, row.text])).toEqual([
    ["Ветвь 5 (SMR-02V-B)", "5"], ["Ветвь I3 (SMR-02V-B)", "I3"], ["Ветвь C (SMP-02V-BC)", "C"], ["Ветвь A6 (SMR-04V-B)", "A6"]]);
  // Повторное «По разъёмам» после смены цели не дублирует позицию состава.
  const moved = byConn.map((row, i) => (i === 0 ? { ...row, target: "Жгут целиком" } : row));
  expect(mergeMarkRows(moved, byConn)).toHaveLength(4);
});

const withMarks = (S0: GenState, rows = markRowsFromKit(KIT_MARKS, MATS)): GenState => ({ ...S0, mark: true, markRows: rows });

it("G09: marks without a branch are put on by «Надеть метки» with their places table — after the tubes, before the side-B connectors; shrink after", () => {
  const gen = makeGen(DM, withMarks(harness(DM)));
  const ops = gen.getActiveOps();
  const final = ops.filter((o) => o.pf === "pf-final").map((o) => o.opKey);
  expect(final.indexOf("onMark")).toBeGreaterThanOrEqual(0);
  expect(final.indexOf("onMark")).toBeLessThan(final.indexOf("insTermB1"));
  expect(final.indexOf("heatMark")).toBeGreaterThan(final.indexOf("insTermB2"));
  const fit = ops.find((o) => o.opKey === "onMark")!;
  expect(fit.label).toBe("Надеть метки — «5», «I3», «C», «A6»");
  expect(fit.tmplHint).toBe("INS_TUT");
  expect((fit.marks as Array<{ text: string; art: string; material?: string }>).map((m) => [m.text, m.art, m.material])).toEqual(
    KIT_MARKS.map((m) => [m.art.match(/"(.+)"/)![1], m.art, "ТУТ(HF) 4/2 белая"]));
  // Метки уходят в сохранённую сборку у операции надевания — сервер строит из них таблицу мест.
  const saved = (gen.buildConfig().ops as Array<{ opKey: string; marks?: Array<{ text: string }> }>).find((o) => o.opKey === "onMark")!;
  expect(saved.marks!.map((m) => m.text)).toEqual(["5", "I3", "C", "A6"]);
  // Позиции состава печатаются и режутся (их и списывает печать); «Надеть трубки» меток больше не перечисляет.
  expect(ops.find((o) => o.opKey === "cutMark")!.tutParts!.map((p) => p.art)).toEqual(KIT_MARKS.map((m) => m.art));
  expect(ops.some((o) => o.opKey.startsWith("insSleeves") && /маркировка/.test(o.label))).toBe(false);
});

it("G12: a mark on «Ветвь X» goes to that branch: put on and shrunk there, with its table (owner order 16.10: contacts, tubes, marks, shrink)", () => {
  const S0 = harness(DM);
  const gen0 = makeGen(DM, S0);
  const rows = markRowsByConnectors(gen0.markConnectors_(), "", gen0.markComps_(), MATS).map((row) => ({ ...row, mm: "20" }));
  const ops = makeGen(DM, withMarks(S0, rows)).getActiveOps();
  const a4 = ops.filter((o) => o.pf === "pf-A4").map((o) => o.opKey);
  expect(a4).toEqual(["insTermA4", "onMarkA4", "heatMarkA4"]);
  const fit = ops.find((o) => o.opKey === "onMarkA4")!;
  expect(fit.label).toBe("Надеть метки X4 «A6» — «A6»");
  expect((fit.marks as Array<{ target: string; place: string }>)[0]).toMatchObject({ target: "Ветвь A6 (SMR-04V-B)", place: "20 мм от корпуса разъёма" });
});

it("G13: «Чем печатаем» — the calc's PRINT_MARK picks the portable TP80E, the form's choice wins, the plan line says all three steps", () => {
  const templates = [...DSA.templates, { id: "print-mark", title: "PRINT_MARK | Печать маркировки на трубке и ленте", category: "Монтаж маркировки" }];
  const calc: GenData = { ...DM, templates, calcOps: [{ code: "PRINT_MARK", comp: "", n: "4", l: "", req: "" }] };
  const S = withMarks(harness(calc));
  const portable = makeGen(calc, S);
  expect(portable.markPrinter_()).toBe("portable");
  const cut = portable.getActiveOps().find((o) => o.opKey === "cutMark")!;
  expect([cut.tmplHint, cut.label]).toEqual(["PRINT_MARK", "Печать маркировки на TP80E — «5» 15 мм, «I3» 15 мм, «C» 15 мм, «A6» 15 мм"]);
  expect(markPlan(portable.getActiveOps(), S.markRows)).toEqual({
    line: "4 метки · печать: портативный принтер TP80E · надеть до монтажа разъёмов · усадка",
    where: "задание «Печать маркировки» появится в очереди принтера (портативный принтер TP80E) после запуска КБ в производство" });
  const tube = makeGen(calc, { ...S, markPrint: "tube" });
  expect(tube.getActiveOps().find((o) => o.opKey === "cutMark")!.tmplHint).toBe("PRINT_MARK_TUBE");
  // Расчёт не называет принтер — маркиратор с резкой, как до 10.12.
  expect(makeGen({ ...DM, templates }, S).markPrinter_()).toBe("tube");
  expect([markPrinterOfCalc(["PRINT_MARK_TUBE"]), markPrinterOfCalc(["CUT_WIRE"])]).toEqual(["tube", null]);
});

it("review 10.12: the print operation carries the texts — TP80E as marks (the label window), ZCUT as queue texts only", () => {
  const templates = [...DSA.templates, { id: "print-mark", title: "PRINT_MARK | Печать маркировки на трубке и ленте", category: "Монтаж маркировки" }];
  const calc: GenData = { ...DM, templates, calcOps: [{ code: "PRINT_MARK", comp: "", n: "4", l: "", req: "" }] };
  const S = withMarks(harness(calc));
  type Saved = { opKey: string; marks?: Array<{ text: string }>; markTexts?: string[] };
  const saved = (S2: GenState) => (makeGen(calc, S2).buildConfig().ops as Saved[]);
  const portable = saved(S).find((o) => o.opKey === "cutMark")!;
  expect(portable.marks!.map((m) => m.text)).toEqual(["5", "I3", "C", "A6"]);
  expect(portable.markTexts).toEqual(["5", "I3", "C", "A6"]);
  // The fitting operation keeps its marks for the places table (server: fields.markPlaces, never counted as labels).
  expect(saved(S).find((o) => o.opKey === "onMark")!.marks!.map((m) => m.text)).toEqual(["5", "I3", "C", "A6"]);
  const tube = saved({ ...S, markPrint: "tube" }).find((o) => o.opKey === "cutMark")!;
  expect(tube.marks).toBeUndefined();
  expect(tube.markTexts).toEqual(["5", "I3", "C", "A6"]);
  // Two marks of one text per item — printed twice.
  const two = withMarks(harness(calc), markRowsFromKit(KIT_MARKS, MATS).map((row, i) => (i === 0 ? { ...row, qty: "2" } : row)));
  expect(saved(two).find((o) => o.opKey === "cutMark")!.markTexts).toEqual(["5", "5", "I3", "C", "A6"]);
  // A fractional quantity («1,5» typed or from the composition) must not break the form: rounded up.
  const frac = withMarks(harness(calc), markRowsFromKit(KIT_MARKS, MATS).map((row, i) => (i === 0 ? { ...row, qty: "1,5" } : row)));
  expect(saved(frac).find((o) => o.opKey === "cutMark")!.markTexts).toEqual(["5", "5", "I3", "C", "A6"]);
  // The cutter-printer does not substitute the item number: a serial text never enters its queue, and the form says so.
  const serial = withMarks(harness(calc), markRowsFromKit(KIT_MARKS, MATS).map((row, i) => (i === 0 ? { ...row, text: "FRX.{№:3}" } : row)));
  const cutterGen = makeGen(calc, { ...serial, markPrint: "tube" });
  const cutter = cutterGen.buildConfig();
  expect(((cutter.ops as Saved[]).find((o) => o.opKey === "cutMark")!.markTexts || []).some((text) => text.includes("{№"))).toBe(false);
  expect(cutterGen.validate().warnings.some((text) => text.includes("номер не подставляет"))).toBe(true);
  expect(makeGen(calc, serial).validate().warnings.some((text) => text.includes("номер не подставляет"))).toBe(false);
});

it("ПФ split (review 10.12): a mark without a branch keeps the connectors in the product; a tag mark does not change the split", () => {
  // The rule: a tube mark aimed at the whole harness, a wire or the serial number is put on in the product before the connectors
  // are mounted (a tube does not pass over an assembled connector) — so the connectors are not assembled ahead as their own ПФ.
  const blocks = (S: GenState) => makeGen(DM, S).pfGraph()!.blocks.map((b) => b.key).filter((key) => /^pf-[AB]\d/.test(key));
  const S0 = harness(DM);
  // No branches, no marks: a harness with splices and 2+ connectors assembles each connector as its own ПФ.
  expect(blocks({ ...S0, mark: false })).toEqual(["pf-A1", "pf-A2", "pf-A3", "pf-A4", "pf-B1", "pf-B2"]);
  // Branches + branch marks: the ПФ are the side-A branches, each with its mark.
  const gen0 = makeGen(DM, S0);
  const onBranches = markRowsByConnectors(gen0.markConnectors_(), "", gen0.markComps_(), MATS);
  expect(blocks(withMarks(S0, onBranches))).toEqual(["pf-A1", "pf-A2", "pf-A3", "pf-A4"]);
  // No branches + a product-level tube mark (TP80E on the whole harness, on a wire, the serial number): no connector ПФ.
  for (const [target, text] of [["Жгут целиком", "W1"], ["Провод НВ4 0,2 красный", "W2"], ["Жгут целиком", "FRX.713К.4.КБ1.{№:3}"]]) {
    expect(blocks(withMarks(S0, [newMarkRow({ target, text, material: MARK_KIND_TP80E, place: "item" })]))).toEqual([]);
  }
  // A tag («Хлястик») on the whole harness is tied on the finished harness: the split stays as without marks.
  expect(blocks(withMarks(S0, [newMarkRow({ target: "Жгут целиком", text: "W1", material: MARK_KIND_ITEM, place: "item" })])))
    .toEqual(["pf-A1", "pf-A2", "pf-A3", "pf-A4", "pf-B1", "pf-B2"]);
});

it("an old card keeps its printer on rebuild: taken from its own print card, not from today's calc", () => {
  const config = { ops: [{ opKey: "cutMark", opNum: "PRINT_MARK_TUBE" }], gen_state: genSnapshot(DM.components, harness(DM), {}, {}) };
  expect(markPrinterFromConfig(config)).toBe("tube");
  expect(snapshotFromConfig(config)!.S.markPrint).toBe("tube");
  expect(markPrinterFromConfig({ ops: [{ opKey: "cutMark", opNum: "CUT_TUT_short" }] })).toBeNull();
});

it("G14: a wire end in a splice names the connectors behind it, never the internal splice name «С1»", () => {
  const S = { ...harness(DM), wireMarks: { enabled: true, mat: "", len: "", dist: "" } };
  const rows = makeGen(DM, S).wireMarkList_().rows;
  const texts = rows.flatMap((row) => [row.textA, row.textB]);
  expect(texts.some((text) => /(^|\s)С\d/.test(text))).toBe(false);
  // Красный 0,2 от сростка к X5: на конце А — разъёмы за сростком («5» и второй красный на X5).
  const red = rows.find((row) => row.idx === R.r2 && row.unit === 0)!;
  expect(red.textA).toBe("5/X5 to X5.1");
});

it("G15: the tube list for wire marks holds only tubes that go on the wire and shrink tight", () => {
  const S = { ...harness(DM), wireMarks: { enabled: true, kind: "tube" as const, mat: "", len: "", dist: "" } };
  const gen = makeGen(DM, S);
  const rows = gen.wireMarkList_().rows;
  const dia = gen.wireMarkDia_(rows);
  expect(dia).toBeGreaterThan(0);
  const choices = gen.wireMarkTubeChoices_(rows);
  expect(choices.length).toBeGreaterThan(0);
  expect(choices.length).toBeLessThan(gen.wireMarkTubeOptions_().length);
  expect(choices).not.toContain("ТУТ 8/4 белая");
});

it("review 10.12 small fixes: real d/d sizes only, all tubes when none fits, text longer than the tube", () => {
  // «TMS-SCE-1/4-2.0-4» is a tag article, not a 1/4 tube: the tag row keeps every tube of the reference.
  expect(markTubeSize("Бирка маркировочная TMS-SCE-1/4-2.0-4 жёлтая")).toBeNull();
  expect([markTubeSize("ТУТ(HF) 4/2 белая"), markTubeSize("ТТК 4,8/1,6"), markTubeSize('Маркировка "A6" 4/2мм')])
    .toEqual([{ before: 4, after: 2 }, { before: 4.8, after: 1.6 }, { before: 4, after: 2 }]);
  const tag = newMarkRow({ material: "Бирка маркировочная TMS-SCE-1/4-2.0-4 жёлтая" });
  expect(markMaterialOptions(tag, [], MATS, false)).toEqual(expect.arrayContaining(["ТУТ(HF) 4/2 белая", "ТУТ 8/4 белая", "ТТК 3/1 черная"]));
  // Short material names; a TP80E mark names its Ø.
  expect(markMaterialShort("ТУТнг 4/2 черная")).toBe("ТУТ 4/2 чёрн.");
  expect(markMaterialShort("Термотрубка TP80E (авто Ø)", [], 3.2)).toBe("TP80E Ø 3,2");
  // The text-length rule is calibrated on the TP80E serial (30 mm): it fits; «XP1/XS2/XS3» does not fit 15 mm.
  expect(markLenShort(newMarkRow({ text: "FRX.713К.4.КБ1.{№:3}", material: "Термотрубка TP80E (авто Ø)" }))).toBeNull();
  expect(markTextLenMm("XP1/XS2/XS3")).toBe(20);
  expect(markLenShort(newMarkRow({ text: "XP1/XS2/XS3", material: "ТУТ(HF) 4/2 белая", len: "15" }))).toBe(20);
  expect(markLenShort(newMarkRow({ text: "A6", material: "ТУТ(HF) 4/2 белая", len: "15" }))).toBeNull();
  expect(markLenShort(newMarkRow({ text: "XP1/XS2/XS3", material: "Хлястик" }))).toBeNull();
  // Wire marks: no tube goes onto the wire — the list holds every tube and the form says so.
  const S = { ...harness(DM), wireMarks: { enabled: true, kind: "tube" as const, mat: "", len: "", dist: "" } };
  const thin: GenData = { ...DM, markMats: markMatsFromRecords([{ "Наименование": "ТТК 1/0,5 черная", "Группа": "ТТК", "Ед. изм.": "м" }]) };
  const gen = makeGen(thin, S);
  const rows = gen.wireMarkList_().rows;
  expect(gen.wireMarkTubeChoices_(rows)).toEqual(gen.wireMarkTubeOptions_());
  expect(gen.wireMarkTubeOptions_().length).toBeGreaterThan(0);
  expect(gen.wireMarkTubeNote_(rows)).toBe("ни одна трубка не подходит по Ø");
  expect(makeGen(DM, S).wireMarkTubeNote_(rows)).toBe("");
});
