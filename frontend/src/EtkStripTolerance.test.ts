import { describe, expect, it } from "vitest";
import controlSteps from "./__fixtures__/etkControlSteps.json";
import type { ProjectTechcard } from "./api";
import { etkStationDocumentHtml } from "./etkPrintStation";
import { etkCheckRows, etkSheetCheckRows } from "./etkSheetModel";
import { etkCheckNorm, etkHeadChips, etkStationNumbers } from "./etkStationData";
import { withStripFacts } from "./etkStripTolerance";
import { etkRefDocs } from "./test/etkMainRenders";

/* Допуск зачистки по умолчанию (владелец 28.12.2026): простой конец — ±1 мм («1»); конец под контакт — ±0,2 мм («там +-0.2 но все зависит от
   размера контакта»), а у контакта со своим диапазоном в БД.ТЕР норма — этот диапазон. Карта о длине говорит сама или маршрут не знает, что
   с концом будет, — число карты. */

type Row = Record<string, unknown>;
const step = (text: string, tolerance = "", kind = "Контроль") => ({ kind, text, tolerance });
const MEASURE = step("Проверить длину зачистки сторон А и В штангенциркулем.", "по КД");
const wire = (name = "НВ4 0,5 красный", length = 216): Row => ({ name, art: name, length, qty: 1 });

function cut(over: Row = {}, strip: Row = {}, steps: Row[] = [], defects = ""): Row {
  return { position: 1, type: "cutWireStrip", code: "CUT_WIRE+2strip", title: "Резка с разделкой", components: [], semis: [],
    fields: { cutTolerance: "±3 мм", lengthKd: "216 мм", wires: [wire()], strip: { a: true, b: true, lenA: "3,2", lenB: "3,2", ...strip } },
    card: { name: "Резка с разделкой", defects, tooling: [], steps: [step("Отрезать и зачистить 2–3 пробных образца (тестовый рез).", "±3 мм", "Операция"), ...steps, MEASURE] }, ...over };
}
const press = (over: Row = {}, entry: Row = {}): Row => ({ position: 2, type: "prsTerm", code: "PRS_TERMINAL_auto", side: "A", components: [], semis: [], card: { name: "Опрессовка", steps: [], tooling: [] },
  fields: { wires: [wire()], crimpEnds: [{ ends: ["A"], art: "T-1", wire: "НВ4 0,5", crimpHeight: "0,9", pullForce: "40", strip: "", ...entry }] }, ...over });

/** Строка терминала сборки, у которой зачистка в БД.ТЕР пуста, — для проводов операции. */
const empty = (item: Row): Row => ({ bySection: [{ strip: "", wires: ((item.fields as Row | undefined)?.wires as Row[] | undefined ?? []).map((own) => own.name) }] });
/** Карта из операций; `norms` — строки терминала (`terminalNorm`) по номеру операции, по умолчанию — `empty`. */
const doc = (operations: Row[], norms: Record<number, Row | null> = {}, config: Row = {}): Row =>
  ({ operations, build_config: { tab: "inter", ops: operations.map((item, index) => ({ type: item.type, side: item.side, terminalNorm: index + 1 in norms ? norms[index + 1] : empty(item), terminalNormB: item.code === "CUT_WIRE+2crimp" ? empty(item) : null })), ...config } });
const known = (document: Row, at = 0) => withStripFacts((document.operations as Row[])[at], document);
const rows = (document: Row, at = 0) => etkSheetCheckRows(known(document, at)).map((row) => [row.what, row.norm]);
const chips = (document: Row, at = 0) => etkHeadChips(known(document, at)).flatMap((group) => group.chips.filter((chip) => /^зачистка/.test(chip.label)).map((chip) => `${group.end}: ${chip.value}`));
const contact = (strip: string, wires?: string[]): Row => ({ bySection: [{ strip, ...(wires ? { wires } : {}) }] });

const NONE = [["Зачистка концов А и В", "3,2 мм"]], PLAIN = [["Зачистка концов А и В", "3,2 ±1 мм"]];
const ends = (a: string, b: string) => [["Зачистка конца А", a], ["Зачистка конца В", b]];

describe("что будет с концом — по маршруту карты", () => {
  it("свободный, под пайку и в сросток без карты PRS_ — ±1 мм", () => {
    expect(rows(doc([cut()]))).toEqual(PLAIN);
    expect(rows(doc([cut(), { position: 2, type: "splice", code: "SDR_W_W", fields: {} }, { position: 3, type: "solderConn", code: "SDR_CONN", side: "A", fields: { wires: [wire()] } }]))).toEqual(PLAIN);
  });

  it("обжимают следующей операцией — ±0,2 мм; у другого конца с тем же числом — ±1 мм; строки, чипы, «Числа» и печать — одинаково", () => {
    const document = doc([cut(), press()]);
    expect(rows(document)).toEqual(ends("3,2 ±0,2 мм", "3,2 ±1 мм"));
    expect(chips(document)).toEqual(["А: 3,2 ±0,2 мм", "В: 3,2 ±1 мм"]);
    expect(etkStationNumbers(known(document)).rows.filter((row) => row.what === "Зачистка").map((row) => [row.where, row.value])).toEqual([["А", "3,2 ±0,2 мм"], ["В", "3,2 ±1 мм"]]);
    const printed = etkStationDocumentHtml("ТК", { id: "t", project: "999К.1", item_index: "КБ1", product_name: "Жгут", revision: 1, document: { kit: { part_quantity: "10" }, ...document } } as unknown as ProjectTechcard)
      .split('<section class="op">')[1].replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
    expect(printed).toContain("Зачистка А 3,2 ±0,2 мм Зачистка В 3,2 ±1 мм");
    expect(printed).toMatch(/Зачистка конца А 3,2 ±0,2 мм .*Зачистка конца В 3,2 ±1 мм/);
  });

  it("обжимает сама операция: свой конец — ±0,2 мм; лужёный — без допуска", () => {
    expect(rows(doc([cut({ type: "cutWireCrimp", code: "CUT_WIRE+1crimp", side: "B" })]))).toEqual(ends("3,2 ±1 мм", "3,2 ±0,2 мм"));
    expect(rows(doc([cut({ type: "cutWireCrimp", code: "CUT_WIRE+2crimp" })]))).toEqual([["Зачистка концов А и В", "3,2 ±0,2 мм"]]);
    expect(rows(doc([cut({ type: "cutWireCrimp", code: "CUT_WIRE+1crimp+tin", side: "A" })]))).toEqual(ends("3,2 ±0,2 мм", "3,2 мм"));
    expect(rows(doc([cut({ code: "CUT_WIRE+2strip+tin" })]))).toEqual(ends("3,2 ±1 мм", "3,2 мм"));
  });

  it("лужение и сросток гильзой (PRS_НШВИ, PRS_COPPER) конца не называют — допуска нет", () => {
    expect(rows(doc([cut(), { position: 2, type: "tin", code: "TIN", fields: { wires: [wire()] } }]))).toEqual(NONE);
    for (const code of ["PRS_НШВИ", "PRS_COPPER"]) expect(rows(doc([cut(), { position: 2, type: "splice", code, fields: {} }])), code).toEqual(NONE);
  });

  it("маршрут не знает — число карты: нет сборки или операции в карте, провод обжима не назван или не нашёлся, их два одинаковых, сборка по схеме, у проводов по-разному", () => {
    expect(rows({ operations: [cut()] })).toEqual(NONE);
    expect(etkSheetCheckRows(withStripFacts(cut(), doc([press()]))).map((row) => [row.what, row.norm])).toEqual(NONE);
    expect(etkSheetCheckRows(cut()).map((row) => [row.what, row.norm])).toEqual(NONE);
    expect(rows(doc([cut(), press({ fields: { crimpEnds: [{ ends: ["A"], art: "T-1", strip: "" }] } })]))).toEqual(ends("3,2 мм", "3,2 ±1 мм"));
    expect(rows(doc([cut(), press({ fields: { ...(press().fields as Row), wires: [wire("ПВС 3×1")] } })]))).toEqual(ends("3,2 мм", "3,2 ±1 мм"));
    expect(rows(doc([cut(), { ...cut(), position: 3 }, press()]))).toEqual(ends("3,2 мм", "3,2 ±1 мм"));
    expect(rows(doc([cut(), press()], {}, { tab: "complex" }))).toEqual(NONE);
    expect(rows(doc([cut({ fields: { ...(cut().fields as Row), wires: [wire(), wire("НВ4 0,5 синий")] } }), press()]))).toEqual(ends("3,2 мм", "3,2 ±1 мм"));
    // «НВ4 0,2» — не «НВ4 0,25»; другая длина того же провода — другой провод.
    expect(rows(doc([cut(), { ...cut({ fields: { ...(cut().fields as Row), wires: [wire("НВ4 0,5 красный", 400)] } }), position: 3 }, press({ fields: { ...(press().fields as Row), wires: [wire("НВ4 0,5 красный", 400)] } })]))).toEqual(PLAIN);
  });
});

describe("под контактом всё зависит от контакта", () => {
  const WIRE = ["НВ4 0,5 красный"];
  it("диапазон контакта из БД.ТЕР — норма, пока число карты в нём; чип — число карты", () => {
    expect(rows(doc([cut(), press()], { 2: contact("3,00 - 3,50", WIRE) }))).toEqual(ends("3,00–3,50 мм", "3,2 ±1 мм"));
    expect(chips(doc([cut(), press()], { 2: contact("3,00 - 3,50", WIRE) }))).toEqual(["А: 3,2 мм", "В: 3,2 ±1 мм"]);
    // Диапазон с пометкой — тоже диапазон (БД.ТЕР пометку допускает).
    expect(rows(doc([cut(), press()], { 2: contact("3,00 - 3,50 (справочно)", WIRE) }))).toEqual(ends("3,00–3,50 мм", "3,2 ±1 мм"));
    expect(rows(doc([cut({}, { lenA: "7" }), press()], { 2: contact("6,35 - 7,62 (справочно)", WIRE) }))).toEqual(ends("6,35–7,62 мм", "3,2 ±1 мм"));
  });
  it("число карты вне диапазона контакта или диапазонов два — число карты; у контакта одно число или ничего — ±0,2 мм", () => {
    expect(rows(doc([cut(), press()], { 2: contact("4,0 - 4,5", WIRE) }))).toEqual(ends("3,2 мм", "3,2 ±1 мм"));
    expect(rows(doc([cut(), press()], { 2: { bySection: [{ strip: "3,0 - 3,5", wires: WIRE }, { strip: "3,1 - 4,0", wires: WIRE }] } }))).toEqual(ends("3,2 мм", "3,2 ±1 мм"));
    expect(rows(doc([cut(), press()], { 2: contact("3,0", WIRE) }))).toEqual(ends("3,2 ±0,2 мм", "3,2 ±1 мм"));
    expect(rows(doc([cut(), press()], { 2: contact("", WIRE) }))).toEqual(ends("3,2 ±0,2 мм", "3,2 ±1 мм"));
  });
  it.each<[string, Row | null]>([
    ["строки терминала нет", null], ["строка пустая", {}], ["сечения не названы", { bySection: [] }], ["сечение без проводов", { bySection: [{ strip: "3,0" }] }],
    ["сечение чужого провода", contact("3,0 - 3,5", ["НВ4 0,2 белый"])], ["ячейки зачистки в строке нет", { bySection: [{ section: "20 AWG", wires: ["НВ4 0,5 красный"] }] }],
    ["зачистка только у терминала целиком", { strip: "3,0 - 3,5" }], ["в ячейке слова", contact("по чертежу", ["НВ4 0,5 красный"])], ["в ячейке предел", contact("не менее 3", ["НВ4 0,5 красный"])],
    ["в ячейке число с допуском", contact("3,0±0,2", ["НВ4 0,5 красный"])],
  ])("диапазон контакта неизвестен — допуска нет: %s", (_name, terminal) => {
    expect(rows(doc([cut(), press()], { 2: terminal }))).toEqual(ends("3,2 мм", "3,2 ±1 мм"));
  });
  it("сборки у обжима нет — неизвестен; запись обжима с другим диапазоном спорит со строкой терминала — число карты", () => {
    expect(rows(doc([cut(), press()], {}, { ops: [] }))).toEqual(ends("3,2 мм", "3,2 ±1 мм"));
    expect(rows(doc([cut(), press({}, { strip: "2,5 - 4,0" })], { 2: contact("3,0 - 3,5", WIRE) }))).toEqual(ends("3,2 мм", "3,2 ±1 мм"));
  });
});

describe("карта говорит сама — допуска по умолчанию нет", () => {
  const said = (steps: Row[], defects = "", strip: Row = {}) => rows(doc([cut({}, strip, steps, defects), press()]));
  it.each([
    ["диапазон", step("Задать длину зачистки.", "2–4 мм", "Операция")],
    ["«не более»", step("Задать длину зачистки не более 5 мм.", "", "Операция")],
    ["«не более» с числом карты", step("Задать длину зачистки: не более 3,2 мм.", "", "Операция")],
    ["«не должна превышать»", step("Длина зачистки не должна превышать 4 мм.")],
    ["«+0,5/−0»", step("Измерить длину зачистки.", "+0,5/−0 мм")],
    ["«±0,5 мм»", step("Измерить длину зачистки.", "±0,5 мм")],
    ["предел отдельным предложением", step("Измерить длину зачистки. Отклонение — до 0,4 мм.")],
    ["конец назван после числа", step("Длина зачистки: 5–6 мм для стороны А.")],
    ["зазор у шага о длине зачистки", step("Погрузить конец на длину зачистки.", "Зазор: 0,5–1,5 мм", "Операция")],
    ["сторона в другом шаге", step("Настроить нож.", "Сторона А: не более 4 мм", "Операция")],
  ])("%s", (_name, item) => expect(said([item]).flat().join(" ")).not.toMatch(/±1 мм|±0,2 мм/));

  it.each([
    ["зачистка словом, допуск отдельно", step("Зачистку измерить штангенциркулем.", "±0,5 мм", "Операция")],
    ["зачистка глаголом, предел в допуске", step("Зачистить концы провода.", "не более 5 мм", "Операция")],
    ["зачистка глаголом, диапазон", step("Зачистить концы провода.", "2 - 4 мм", "Операция")],
    ["допуск другой величины у шага со словом «зачист…»", step("Осмотреть: проволоки не повреждены зачисткой.", "Вылет жилы — не более 1,5 мм", "Операция")],
    ["допуск как у длины реза, но не тестовый рез", step("Зачистить концы провода.", "±3 мм", "Операция")],
    ["тестовый рез с другим допуском", step("Отрезать и зачистить образец (тестовый рез).", "±2 мм", "Операция")],
  ])("допуск шага без слов «длина зачистки»: %s", (_name, item) => expect(said([item])).toEqual(NONE));

  /** Шаг в другой операции этой же карты: пайка, обжим, подготовка. Провод и конец не разбираются — сомнение. */
  const elsewhere = (item: Row, defects = "") => rows(doc([cut(), press(), { position: 3, type: "solderConn", code: "SDR_2RM", side: "B", fields: { wires: [wire()] }, card: { name: "Пайка", steps: [item], defects, tooling: [] } }]));
  it.each([
    ["SDR_2RM: глубина чашки", step("Проверить длину зачистки жилы — на глубину чашки контакта: по КД; если в КД не задано — для контакта Ø 1,0 и 1,5 мм — 6,0 мм, Ø 2,0 мм — 7,5 мм, Ø 3,0 мм — 8,0 мм, плюс до 1,0 мм.", "по КД; ГОСТ 23590-79, п. 25, табл. 2")],
    ["PREP_FOLD: допуск «зачистка 10±2 мм»", step("Сложить жилу вдвое.", "зачистка 10±2 мм", "Операция")],
    ["SDR_QS8: предел в шаге о длине зачистки", step("Зачистить провод на длину чашки; нелуженый участок — не более 1 мм. Длину зачистки сверить штангенциркулем.", "не более 1 мм")],
    ["PRS_TERMINAL_press: длина хвостовика плюс 1 мм", step("Проверить зачистку проводов партии: длина — по ДИ контакта, при отсутствии — длина хвостовика плюс 1 мм (до 1 мм²).", "по ДИ")],
    ["допуск без подписи", step("Зачистку проверить.", "±0,5 мм")],
    ["диапазон без подписи", step("Зачистить конец.", "5–6 мм", "Операция")],
  ])("предел в другой операции карты молчит у всех концов: %s", (_name, item) => expect(elsewhere(item)).toEqual(NONE));
  it("в дефектах другой операции — тоже; шаги других операций не о длине зачистки допуску не мешают", () => {
    expect(elsewhere(step("Припаять."), "Зачистка длиннее 5 мм.")).toEqual(NONE);
    for (const item of [step("Припаять провод к чашке."), step("Осмотреть обжим: проволоки не повреждены зачисткой.", "Вылет жилы — по ДИ, не более 1,5 мм (ГОСТ 23592-96, п. 4.6.7)"), step("Измерить высоту обжима.", "0,85–0,95 мм"), step("Осмотреть.", "нелужёный участок не более 1 мм")]) {
      expect(elsewhere(item), String(item.text)).toEqual(ends("3,2 ±0,2 мм", "3,2 ±1 мм"));
    }
  });

  // Название предела у шага со словом о зачистке: неизвестное — о зачистке, из списка других величин — нет.
  it.each([
    ["длина с диапазоном", "Зачистить концы.", "длина 5–6 мм"], ["«по КД» после предела", "Зачистить концы.", "10±2 мм по КД"], ["незнакомое название", "Зачистить концы.", "глубина ножа 5–6 мм"],
    ["другая величина и длина в одной фразе", "Зачистить концы.", "вылет не более 1 мм, длина 5–6 мм"], ["другая величина и длина через «;»", "Зачистить концы.", "вылет не более 1 мм; 5–6 мм"],
    ["другая величина рядом с зачисткой", "Зачистить концы.", "вылет зачищенной жилы 5–6 мм"], ["предел в тексте", "Зачистить концы. Длина 5–6 мм.", "по КД"], ["предел в тексте до зачистки", "Выдержать 5–6 мм; зачистить концы.", ""],
    ["«зачищ…» в тексте", "Проверить зачищенный конец.", "не более 4 мм"], ["«зачищ…» с пределом", "Зачищенный конец не длиннее 4 мм.", ""], ["снятие изоляции", "Снять изоляцию с конца.", "6 мм"],
    ["± без мм", "Зачистить концы.", "±0,5"], ["± без мм с числом", "Зачистить концы.", "5 ±0,5"], ["± без мм с названием", "Зачистить концы.", "длина 5±0,5"], ["(+/-) без мм", "Зачистить концы.", "(+/-) 0,5"],
    ["+/− без мм", "Проверить длину зачистки.", "+0,5/−0"], ["слово предела без мм", "Зачистить концы.", "не более 5"], ["диапазон без мм", "Проверить длину зачистки.", "5–6"],
    ["точка в «п. 4.2»", "Проверить зачистку по п. 4.2 — 5–6 мм.", ""], ["точка в «табл. 1» и «ГОСТ»", "Зачистка по ГОСТ 23587-96, табл. 1 не более 5 мм.", ""], ["«п. 4.2» в допуске", "Измерить.", "зачистка по п. 4.2 не более 5 мм"],
    ["вылет в другой фразе, «п. 4.2» у зачистки", "Проверить вылет. Зачистка, п. 4.2, 5–6 мм.", ""],
  ])("другая операция, шаг о зачистке — предел снимает допуск у всей карты: %s", (_name, text, tolerance) => {
    expect(elsewhere(step(text, tolerance, "Операция"))).toEqual(NONE);
  });
  it.each(["Зачищенный конец длиннее 4 мм.", "Зачистка по п. 4.2 длиннее 5 мм.", "Зачистка вне ±0,5", "Обрыв жилы; зачищено больше 6 мм"])("другая операция, дефект: %s", (defects) => {
    expect(elsewhere(step("Припаять."), defects)).toEqual(NONE);
  });
  it.each([
    ["вылет", "Осмотреть: проволоки не повреждены зачисткой.", "Вылет жилы — по ДИ, не более 1,5 мм (ГОСТ 23592-96, п. 4.6.7)"], ["вылет по п. 4.2", "Зачистить концы.", "вылет по п. 4.2 не более 1,5 мм"],
    ["зазор", "Ввести зачищенную жилу в чашку.", "зазор 0,2–1,5 мм"], ["нахлёст", "Надвинуть трубку на зачищенный конец.", "нахлёст — по КД, при отсутствии — не менее 5 мм"], ["высота", "Обжать зачищенный конец.", "высота 0,9 ±0,05 мм"],
    ["нелужёный участок", "Облудить зачищенные концы на длину соединения по КД.", "нелуженый участок у торца изоляции — не более 1 мм"], ["оголённый участок сварки", "Сварить зачищенные жилы.", "оголённый участок до изоляции — по КД, при отсутствии в КД — не более 1,5 мм"],
    ["от края оболочки", "Обрезать зачищенные жилы.", "длина от края оболочки по ДИ вилки, при отсутствии в ДИ — не более 15 мм"], ["две величины из списка", "Облудить зачищенный конец.", "зазор 0,5–1,0 мм (нелужёный участок не более 1 мм)"],
    ["предела нет", "Зачистить провод на длину по ДИ контакта, не повреждая проволоки сверх п. 5.4.6, табл. 1.", "по ДИ"], ["только пункт", "Зачистить концы.", "п. 5.4.6"],
  ])("другая операция назвала другую величину — допуск остаётся: %s", (_name, text, tolerance) => {
    expect(elsewhere(step(text, tolerance, "Операция"))).toEqual(ends("3,2 ±0,2 мм", "3,2 ±1 мм"));
  });
  it.each(["±0,5", "5 ±0,5", "не более 5", "5–6"])("своя операция: допуск без «мм» — «%s»", (tolerance) => {
    expect(said([step("Зачистить концы провода.", tolerance, "Операция")])).toEqual(NONE);
  });

  it("предел в дефектах", () => {
    expect(said([], "Зачищенный конец длиннее 4 мм.")).toEqual(NONE);
    expect(said([], "Чрезмерный вылет жил. Допустимый вылет: от 0,10 до 0,50 мм.")).toEqual(ends("3,2 ±0,2 мм", "3,2 ±1 мм")); // вылет — мера обжима
  });
  it("свои числа карты и допуск тестового реза пределом не считаются", () => {
    expect(said([step("Задать длину реза 216 мм, длину зачистки А 3,2 мм, В 3,2 мм.", "", "Операция")])).toEqual(ends("3,2 ±0,2 мм", "3,2 ±1 мм"));
  });
  it("свой допуск или диапазон поля сильнее и не удваивается", () => {
    expect(said([], "", { lenA: "3,2 ±0,2", lenB: "3–4" })).toEqual(ends("3,2 ±0,2 мм", "3–4 мм"));
  });
  it("диапазон, названный для конца прямо, — норма, только пока число карты в нём; из шага о высоте обжима не берётся", () => {
    expect(said([step("Ввести длину зачистки стороны А и стороны В.", "Сторона В: 3–4 мм", "Операция")])).toEqual(ends("3,2 мм", "3–4 мм"));
    expect(said([step("Ввести длину зачистки стороны В.", "Сторона В: 2–3 мм", "Операция")])).toEqual(NONE);
    expect(said([step("Задать длину зачистки и высоту обжима.", "Сторона А: 3–4 мм", "Операция")])).toEqual(NONE);
  });
});

describe("ни лужению, ни оболочке, ни ступеням", () => {
  it("кабель: у оболочки — число карты, у жил — ±1 мм; коаксиал — без допуска", () => {
    const cable = doc([cut({ code: "CUT_CABLE+2strip" }, { lenA: "20", lenB: "25", coreA: "3,5", coreB: "3–4" })]);
    expect(rows(cable)).toEqual([["Снятие оболочки конца А", "20 мм"], ["Снятие оболочки конца В", "25 мм"], ["Зачистка жил конца А", "3,5 ±1 мм"], ["Зачистка жил конца В", "3–4 мм"]]);
    const coax = doc([cut({ code: "CUT_COAX+2strip" }, { lenA: "15", lenB: "15", braidA: "8", braidB: "8", coreA: "3", coreB: "3" })]);
    expect(rows(coax).flat().join(" ")).not.toMatch(/±/);
  });
});

/* Предохранитель: по всем картам эталона и всем шагам «Контроль» шаблонов цеха — на маршрутах с известным исходом у каждого конца. */
describe("допуск по умолчанию не спорит с картой", () => {
  const FATES: Array<[string, Row, Record<"A" | "B", string>]> = [
    ["оба простые", doc([cut({}, { lenB: "6" })]), { A: "±1 мм", B: "±1 мм" }],
    ["А под контакт, В простой", doc([cut({}, { lenB: "6" }), press()]), { A: "±0,2 мм", B: "±1 мм" }],
    ["оба под контакт", doc([cut({ type: "cutWireCrimp", code: "CUT_WIRE+2crimp" }, { lenB: "6" })]), { A: "±0,2 мм", B: "±0,2 мм" }],
    ["В лудят", doc([cut({ code: "CUT_WIRE+2strip+tin" }, { lenB: "6" })]), { A: "±1 мм", B: "" }],
    ["кабель, только оболочка", doc([cut({ code: "CUT_CABLE+2strip" }, { lenB: "6" })]), { A: "", B: "" }],
    ["маршрута нет", { operations: [cut({}, { lenB: "6" })] }, { A: "", B: "" }],
  ];
  const VALUE = { A: "3,2", B: "6" };
  // Проверка текста — своя, без правил модуля: шаг о длине зачистки с любым числом в мм, кроме чисел карты, со знаком или словом предела.
  const states = (text: string) => /длин[а-яё]*(?:,| и)?\s+зачистк|L зачистк/i.test(text)
    && (/±|\+\/-|не более|не менее|превыш|≤|≥/i.test(text) && /\d\s*мм/.test(text) || [...text.matchAll(/(\d+(?:,\d+)?)\s*мм(?!²)/g)].some((found) => !["3,2", "6", "216"].includes(found[1])));
  /** Допуск с миллиметрами у шага со словом «зачист…»; то же — для другой операции карты, когда допуск ни о чём другом не говорит. */
  const stem = (text: string, tolerance: string) => /зачи[сщ]/i.test(text) && /\d\s*мм(?!²)/.test(tolerance);
  const phrase = (text: string) => text.split(/[;\n]|\.\s/).some((part) => /зачи[сщ]/i.test(part) && /\d\s*мм(?!²)/.test(part));

  it.each(FATES)("%s: каждый конец — только свой допуск; карта назвала предел — никакого", (_name, document, fate) => {
    const wrong: string[] = [];
    for (const [text, tolerance] of controlSteps as string[][]) {
      const operations = document.operations as Row[], own = operations[0], operation = { ...own, card: { ...(own.card as Row), steps: [step(text, tolerance), MEASURE] } };
      const card = { ...document, operations: [operation, ...operations.slice(1)] }, shown = etkSheetCheckRows(known(card)), said = states(`${text} ${tolerance}`) || stem(text, tolerance);
      const lines = [...shown.map((row) => `${row.what} ${row.norm}`), ...etkStationNumbers(known(card)).rows.map((row) => `${row.what} ${row.where} ${row.value}`)];
      for (const line of lines) {
        for (const end of ["A", "B"] as const) for (const other of ["±1 мм", "±0,2 мм"]) if (line.includes(`${VALUE[end]} ${other}`) && (said || fate[end] !== other)) wrong.push(`${text} | ${tolerance} → ${line}`);
        if (/оболочк|лужени/i.test(line.split(/;/)[0]) && !/зачистка/i.test(line) && /±(?:1|0,2) мм/.test(line)) wrong.push(`не зачистка: ${line}`);
      }
      // Прежняя строка печати, где лист ничего не разводит, — слово в слово.
      etkCheckRows(operation).forEach((row) => { if (!etkCheckNorm(row).gap && /^L зачистки — /.test(row.norm) && !shown.some((item) => item.norm.includes(row.norm))) wrong.push(`слова карты потеряны: ${row.norm}`); });
    }
    // Тот же шаг — в другой операции этой карты: назвал предел длины зачистки, и допуска нет ни у одного конца.
    let silenced = 0;
    for (const [text, tolerance] of controlSteps as string[][]) {
      if (!(/длин[а-яё]*(?:,| и)?\s+зачистк|L зачистк/i.test(`${text} ${tolerance}`) && /\d\s*мм(?!²)/.test(`${text} ${tolerance}`)) && !phrase(text) && !phrase(tolerance)) continue;
      silenced += 1;
      const operations = document.operations as Row[], card = { ...document, operations: [...operations, { position: 9, type: "solderConn", code: "SDR_CONN", fields: {}, card: { steps: [step(text, tolerance)] } }] };
      const lines = [...etkSheetCheckRows(known(card)).map((row) => row.norm), ...etkStationNumbers(known(card)).rows.filter((row) => /зачистка/i.test(row.what)).map((row) => row.value)];
      if (lines.some((line) => /(?:3,2|(?<![\d,])6) ±(?:1|0,2) мм/.test(line))) wrong.push(`в другой операции: ${text} | ${tolerance} → ${lines.join(" · ")}`);
    }
    expect(silenced).toBeGreaterThan(5);
    expect(wrong).toEqual([]);
  });

  it("карты эталона: допуск — у известных концов, диапазон — где число в нём, остальное — числа карты", () => {
    const shown = Object.entries(etkRefDocs()).flatMap(([name, document]) => ((document.operations ?? []) as Row[]).filter((item) => item.card).flatMap((item) =>
      etkSheetCheckRows(withStripFacts(item, document)).filter((row) => /^Зачистка кон/.test(row.what)).map((row) => `${name} ${String(item.position)}: ${row.what} · ${row.norm}`)));
    expect(shown).toEqual([
      // Шаг лужения операции 3 («…на длину зачистки», зазор 0,5–1,5 мм) называет предел — допуска нет у всей карты; диапазон конца В — норма.
      "713К.4 1: Зачистка конца А · 2,5 мм", "713К.4 1: Зачистка конца В · 5 мм", "713К.4 2: Зачистка конца А · 5 мм", "713К.4 2: Зачистка конца В · 2,5 мм",
      "713К.4 3: Зачистка конца А · 5 мм", "713К.4 3: Зачистка конца В · 2–3 мм", "713К.4 4: Зачистка конца А · 2,5 мм", "713К.4 4: Зачистка конца В · 5 мм", "713К.4 5: Зачистка концов А и В · 2,5 мм",
      // Карта молчит: диапазон контакта, ±0,2 мм под контактом и ±1 мм у свободных концов.
      "допуск зачистки 1: Зачистка конца А · 3,00–3,50 мм", "допуск зачистки 1: Зачистка конца В · 4 ±1 мм", "допуск зачистки 3: Зачистка конца А · 2,5 ±0,2 мм", "допуск зачистки 3: Зачистка конца В · 6 ±1 мм"]);
  });
});
