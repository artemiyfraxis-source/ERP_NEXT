import { expect, it } from "vitest";
import { initState, makeGen, type GenData, type OpSpec } from "./tcGenLogic";
import {
  KD_MARK_TUBE_SIZES_MM, KD_PRINT_KEY, kdMarkLen, kdMarkTubeMm, MARK_KIND_TP80E, markIsTp80e, markMaterialSource, markRowsFromConfig, newMarkRow,
} from "./tcGenMarks";
import { bundleDiaMm } from "./tcGenWireMarks";
import { DSA, fullHarness } from "./tcGenRealHarness.fixture";

/*
 * Метки по КД на нашей маркировочной трубке (владелец 07.12): строка «Термотрубка TP80E (авто Ø)» печатается на Supvan TP80E
 * (карта PRINT_MARK, ПФ «Напечатанная маркировка»), Ø трубки — сам по тому, что под меткой (на складе 3,2 и 6), длина — 15 мм,
 * заводской номер — 30; трубка — расходник, не позиция состава. Надеть и усадить — как метки-трубки состава.
 */
const TP80E: GenData = { ...DSA, templates: [...DSA.templates,
  { id: "print-mark-печать-маркировки-на-трубке-и-ленте", title: "PRINT_MARK | Печать маркировки на трубке и ленте", category: "Монтаж маркировки" }] };
// Трубки TP80E нет в справочнике — наименование то же, что у маркировки проводов (markerTubeName).
const T32 = "Трубка термоусаживаемая маркировочная Ø 3,2 мм", T6 = "Трубка термоусаживаемая маркировочная Ø 6 мм";

function harness() {
  const S = fullHarness(TP80E);
  return { ...S, markRows: [
    // Один тонкий провод НВ4 0,2 (Ø 1,1) → Ø 3,2.
    newMarkRow({ target: "Провод НВ4 0,2 белый", text: "SA2.OUT", material: MARK_KIND_TP80E, place: "dist", mm: "20", qty: "1" }),
    // Разъём «5»: два провода НВ4 0,5 (Ø 1,4) → пучок 2,8 → Ø 6.
    newMarkRow({ target: "Разъём 5 (SMR-02V-B)", text: "02.201", material: MARK_KIND_TP80E, place: "conn", qty: "1" }),
    // Заводской номер на изделии: весь жгут → Ø 6, длина 30 мм.
    newMarkRow({ target: "Изделие КБ1", text: "FRX.713К.4.КБ1.{№:3}", material: MARK_KIND_TP80E, place: "item", qty: "1" }),
    // Трубка состава остаётся своей резкой на Godex.
    ...S.markRows.filter((row) => row.text === "I3"),
  ] };
}

it("Ø трубки — меньший со склада не меньше Ø под меткой + 0,5 мм; пучок двух проводов — их сумма; размеры — одна константа", () => {
  expect(KD_MARK_TUBE_SIZES_MM).toEqual([3.2, 6]);
  // Ø неизвестен (0) — самая большая трубка (07.12), не самая малая.
  expect([0, 1.1, 2.7, 2.8, 5.5, 9].map(kdMarkTubeMm)).toEqual([6, 3.2, 3.2, 6, 6, 6]);
  expect(bundleDiaMm([1.4, 1.4])).toBe(2.8);
  expect(bundleDiaMm([1.1])).toBe(1.1);
  expect(bundleDiaMm([1, 1, 1, 1, 1, 1, 1])).toBeCloseTo(3.31, 2);
  expect([kdMarkLen({ text: "X1" }), kdMarkLen({ text: "КБ1.{№}" }), kdMarkLen({ text: "X1", len: "22" })]).toEqual([15, 30, 22]);
  expect(markIsTp80e(MARK_KIND_TP80E)).toBe(true);
  expect(markMaterialSource(MARK_KIND_TP80E, [], [])).toBe("ref");
});

it("«Сложная сборка»: печать TP80E (PRINT_MARK) с Ø по проводам под меткой, длины 15/30, надеть и усадить; состав не трогает", () => {
  const S = harness();
  const gen = makeGen(TP80E, S);
  const ops = gen.getActiveOps();
  const print = ops.find((o) => o.opKey === KD_PRINT_KEY)!;
  expect([print.type, print.tmplHint, print.tmplWant, print.markTube, print.kdPrint, print.pf]).toEqual(["cutTut", "PRINT_MARK", "PRINT_MARK", true, true, "pf-wmprint"]);
  expect(print.tutParts).toEqual([{ art: T32, name: T32, count: 1, len: "15" }, { art: T6, name: T6, count: 1, len: "15" }, { art: T6, name: T6, count: 1, len: "30" }]);
  expect((print.marks as Array<{ text: string; name: string; lengthMm?: number }>).map((m) => [m.text, m.name, m.lengthMm]))
    .toEqual([["SA2.OUT", T32, 15], ["02.201", T6, 15], ["FRX.713К.4.КБ1.{№:3}", T6, 30]]);
  expect(print.label).toBe("Печать маркировки на трубке TP80E — «SA2.OUT» Ø 3,2 × 15 мм, «02.201» Ø 6 × 15 мм, «FRX.713К.4.КБ1.{№:3}» Ø 6 × 30 мм");
  // Трубка состава «I3» — своей резкой на Godex, как раньше.
  expect(ops.find((o) => o.opKey === "cutMark")!.tutParts!.map((p) => p.art)).toEqual(["Маркировка \"I3\" 4/2мм"]);
  // Разъём «5» — ветвь: надеть и усадить метку там; метки на проводе и на изделии — в изделии.
  const branch = ops.filter((o) => o.pf === "pf-A1" && o.markTube);
  expect(branch.map((o) => [o.opKey, o.tmplHint, o.tutCount, o.shrinkMaterials])).toEqual([
    ["onMarkA1", "INS_TUT", 1, [{ art: T6, name: T6 }]], ["heatMarkA1", "HEAT_TYT_short", 1, [{ art: T6, name: T6 }]]]);
  // Метки изделия — своей операцией «Надеть метки» с таблицей «метка → куда» (10.12, G09), а не строкой в «Надеть трубки».
  const finalOn = ops.find((o) => o.pf === "pf-final" && o.opKey === "onMark")!;
  expect(finalOn.label).toBe("Надеть метки — «SA2.OUT», «FRX.713К.4.КБ1.{№:3}»");
  expect((finalOn.marks as Array<{ text: string }>).map((m) => m.text)).toEqual(["SA2.OUT", "FRX.713К.4.КБ1.{№:3}"]);
  expect(ops.some((o) => o.pf === "pf-final" && o.opKey.startsWith("insSleeves") && /маркировка/.test(o.label))).toBe(false);
  expect(ops.find((o) => o.pf === "pf-final" && o.opKey === "heatMark")!.tutCount).toBe(2);
  // Ни одна метка TP80E не уходит в «Маркировку» (бирки) и не становится позицией состава.
  expect(ops.some((o: OpSpec) => o.type === "insMark")).toBe(false);
  expect(TP80E.components.some((c) => /Термотрубка маркировочная/.test(`${c.art} ${c.name}`))).toBe(false);
  const graph = gen.pfGraph()!;
  expect(graph.blocks.find((b) => b.key === "pf-wmprint")).toMatchObject({ name: "Напечатанная маркировка", kit: true });
  expect(graph.edges.filter((e) => e.from === "pf-wmprint").map((e) => [e.to, e.items])).toEqual([
    ["pf-final", ["Маркировка «SA2.OUT» — 1 шт", "Маркировка «FRX.713К.4.КБ1.{№:3}» — 1 шт"]], ["pf-A1", ["Маркировка «02.201» — 1 шт"]]]);
  // Резка Godex отдаёт только свою трубку состава: напечатанные метки TP80E приходят один раз, из ПФ принтера.
  expect(graph.edges.filter((e) => e.from === "pf-mark").map((e) => [e.to, e.items])).toEqual([["pf-A2", ["Маркировка «I3» — 1 шт"]]]);
  const into = (text: string) => graph.edges.filter((e) => e.items.some((item) => item.startsWith(`Маркировка ${text}`))).map((e) => e.from);
  expect([into("«02.201»"), into("«SA2.OUT»"), into("«I3»")]).toEqual([["pf-wmprint"], ["pf-wmprint"], ["pf-mark"]]);
});

it("трубка этого Ø из справочника БД.МАТ — как у маркировки проводов (светлая первой); позиции состава не берутся", () => {
  const refs = [{ name: "ТУТ 6/3 черная", group: "ТУТ", unit: "м" }, { name: "ТУТ 6/3 белая", group: "ТУТ", unit: "м" },
    { name: "ТУТ 3,2/1,6 белая", group: "ТУТ", unit: "м" }];
  const D: GenData = { ...TP80E, markMats: refs, components: [...TP80E.components, { id: "kit32", type: "Маркировка", name: "ТУТ 3,2/1,6 желтая", art: "ТУТ 3,2/1,6 желтая", qty: 1 }] };
  const print = makeGen(D, harness()).getActiveOps().find((o) => o.opKey === KD_PRINT_KEY)!;
  expect(print.tutParts!.map((p) => [p.art, p.len])).toEqual([["ТУТ 3,2/1,6 белая", "15"], ["ТУТ 6/3 белая", "15"], ["ТУТ 6/3 белая", "30"]]);
});

it("конфиг сборки: печать несёт kdPrint, метки и надписи; сохранённая карта возвращает строки TP80E", () => {
  const cfg = makeGen(TP80E, harness()).buildConfig() as { ops: Array<Record<string, unknown>> };
  const print = cfg.ops.find((op) => op.opKey === KD_PRINT_KEY)!;
  expect([print.type, print.kdPrint, print.markTube, print.markTexts]).toEqual(["cutTut", true, true, ["SA2.OUT", "02.201", "FRX.713К.4.КБ1.{№:3}"]]);
  expect(print.wireMarks).toBeUndefined();
  const rows = markRowsFromConfig(cfg).filter((row) => row.material === MARK_KIND_TP80E);
  expect(rows.map((row) => [row.target, row.text, row.place])).toEqual([
    ["Провод НВ4 0,2 белый", "SA2.OUT", "dist"], ["Разъём 5 (SMR-02V-B)", "02.201", "conn"], ["Изделие КБ1", "FRX.713К.4.КБ1.{№:3}", "item"]]);
});

it("открытие без снимка формы: строки в прежнем порядке, длина по умолчанию не запоминается, заданная — да", () => {
  const S0 = harness();
  const S = { ...S0, markRows: [S0.markRows[0], newMarkRow({ target: "Изделие КБ1", text: "КБ1", material: "Хлястик", place: "item" }),
    { ...S0.markRows[1], len: "22" }, S0.markRows[2]] };
  const rows = markRowsFromConfig(makeGen(TP80E, S).buildConfig());
  expect(rows.map((row) => [row.text, row.material, row.len ?? ""])).toEqual([
    ["SA2.OUT", MARK_KIND_TP80E, ""], ["КБ1", "Хлястик", ""], ["02.201", MARK_KIND_TP80E, "22"], ["FRX.713К.4.КБ1.{№:3}", MARK_KIND_TP80E, ""]]);
  // Автодлина пересчитывается: номер в надписи — 30 мм.
  expect(kdMarkLen({ text: rows[0].text + ".{№}", len: rows[0].len })).toBe(30);
});

it("простая сборка: метка TP80E — печать, надеть, усадить; остальные метки — «Маркировка», как раньше", () => {
  const D: GenData = { ...TP80E, components: [
    { id: "w", type: "Провод", name: "НВ4 0,2 белый", art: "НВ4 0,2 белый", qty: 0.3 },
    { id: "x1", type: "Соед", name: "Розетка DB-9F", art: "DB-9F", qty: 1 }, { id: "x2", type: "Соед", name: "Колодка XH 4", art: "XHP-4", qty: 1 }] };
  const S0 = initState(D);
  const S = { ...S0, mark: true, markRows: [newMarkRow({ target: "Жгут целиком", text: "02.201", material: MARK_KIND_TP80E, place: "kd" }),
    newMarkRow({ target: "Изделие", text: "КБ1", material: "Хлястик", place: "item" })] };
  const ops = makeGen(D, S).getActiveOps();
  expect(ops.filter((o) => o.markTube).map((o) => o.opKey)).toEqual([KD_PRINT_KEY, "onMark", "heatMark"]);
  expect(ops.find((o) => o.opKey === KD_PRINT_KEY)!.tutParts).toEqual([{ art: T32, name: T32, count: 1, len: "15" }]);
  expect((ops.find((o) => o.type === "insMark")!.marks as Array<{ text: string }>).map((m) => m.text)).toEqual(["КБ1"]);
  // Без строк TP80E простая сборка — байт в байт как раньше: трубок-меток нет.
  expect(makeGen(D, { ...S, markRows: [S.markRows[1]] }).getActiveOps().some((o) => o.markTube)).toBe(false);
});
