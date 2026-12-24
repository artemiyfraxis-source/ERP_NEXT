// @vitest-environment node
import { expect, it } from "vitest";
import answers from "./__fixtures__/terRowAnswers.json";
import fixture from "./__fixtures__/terSections.json";
import { rowSizes, rowsForSection, sectionOf, wireRowFinder } from "./terSection";
import { cableRecFromFields, emptyState, initState, makeGen, terFromFields, updateEndpoint, type GenData, type GenState } from "./tcGenLogic";
import { CASE_GOST, rowCases, rowCasesHash, type RowCase } from "./test/terRowCases";

/* Примеры — общие с сервером: ту же __fixtures__/terSections.json читает backend/tests/references/test_ter_sections.py. */
type Row = { awgFrom: string; awgTo: string; mm2From: string; mm2To: string };
type SectionCase = { wire: string; row?: { awg: string; mm2: string }; folded?: boolean; awg: number; mm2: number; why: string };
const ROWS = Object.fromEntries(Object.entries(fixture.rows).map(([key, row]): [string, Row] => [key, { awgFrom: "", awgTo: "", mm2From: "", mm2To: "", ...row }]));

it.each(fixture.articles.map((item) => [`${item.asked}: ${item.why}`, item] as const))("the rows of a terminal — %s", (_name, { asked, rows, take }) => {
  const terRecords = rows.map((row, at) => { const [terArticle, terArticleBag] = [row].flat(); return terFromFields(String(at), { terArticle, terArticleBag: terArticleBag ?? "" }); });
  const D = { components: [], assemblyInfo: {}, templates: [], ops: [], terRecords, coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [] } as unknown as GenData;
  expect(makeGen(D, emptyState()).terRowsOf_(asked).map((row) => Number(row.id))).toEqual(take);
});

it("the row of the cable bases that says the section is found by the mark alone", () => {
  const find = wireRowFinder(fixture.cables);
  expect(fixture.marks.map(({ name, why }) => { const row = find(name); return [name, why, row && fixture.cables.indexOf(row)]; })).toEqual(fixture.marks.map(({ name, why, row }) => [name, why, row]));
});

it.each((fixture.sections as SectionCase[]).map((item) => [`${item.wire}${item.folded ? ", сложен" : ""}: ${item.why}`, item] as const))("%s", (_name, { wire, row, folded, awg, mm2 }) => {
  expect(sectionOf(wire, row ?? null, fixture.gost_awg, folded)).toEqual({ awg, mm2 });
});

it.each(fixture.picks.map((item) => [`${item.wire} из ${item.rows.join(" / ")}: ${item.why}`, item] as const))("%s", (_name, { wire, rows, pick }) => {
  const own = rows.map((key) => ROWS[key]).map((row) => ({ ...row }));
  expect(rowsForSection(own, sectionOf(wire, null, fixture.gost_awg)).map((row) => own.indexOf(row))).toEqual(pick);
});

/** На что ставит станок сборка с этим проводом: длина, мм; «x» — сборки нет, поле «Зачистка А1»; «-» — длины нет. */
function machineOf({ asked, wire, gost, folded, rows, cables }: RowCase): string {
  const part = (id: string, type: string, art: string, qty: number) => ({ id, type, name: art, art, qty });
  const D: GenData = { components: [part("w", "Провод", wire, 0.2), part("c", "Соед", "К-2", 2), part("t", "Терминал", asked, 4)], assemblyInfo: { "Индекс": "КБ1", "Наименование": "Жгут 200мм", "Кол-во": "10" }, templates: [], ops: [], coaxRecords: [], coaxCableDia: null, calcOps: [],
    terRecords: rows.map(({ article, strip, ...sizes }, at) => terFromFields(String(at), { terArticle: article, terStrip: strip, ...sizes })), wireDia: { marks: [], byAwg: {}, byGost: {}, gostAwg: gost ? CASE_GOST : {} },
    cableRecords: cables.map((row) => cableRecFromFields({ "Марка": row.mark, "Цвет": row.color, "Артикул поставщика": row.supplier, "AWG": row.awg, "Сечение, мм2": row.mm2 }, "wire")!) };
  let S: GenState = { ...initState(D), tab: folded ? "complex" : "inter" };
  S.endpoints.forEach((ep) => { S = updateEndpoint(D, S, ep.id, { method: "crimp", connId: "c", termId: "t", otp: true, ...(folded ? { fold: true } : {}) }); });
  const gen = makeGen(D, S);
  if (gen.validate().field === "Зачистка А1") return "x";
  const length = gen.getActiveOps().find((op) => /^cutWire/.test(op.type))!.strip?.lenA;
  return length ? String(Number(length.replace(",", "."))) : "-";
}

it("the machine is set by the very row the server prints the norms of on the sheet, or the card stops: 5230 random pairs of a terminal's rows and a wire", () => {
  const cases = rowCases(answers.seed, answers.cases), sheet = answers.answers.join("").split("").map((letter) => (answers.letters as Record<string, string>)[letter] ?? letter);
  expect([rowCasesHash(cases), sheet.length]).toEqual([answers.hash, cases.length]); // тот же ряд, что у сервера
  expect(cases.flatMap((item, at) => { const machine = machineOf(item); return machine === sheet[at] ? [] : [{ at, machine, sheet: sheet[at], item }]; }).slice(0, 3)).toEqual([]);
}, 120_000);

it("without the sizes table the nearest AWG is taken; a row says for which wires it is", () => {
  expect([sectionOf("МГТФ 0,35", null, null), sectionOf("ПВ-3 1,0", null, undefined)]).toEqual([{ awg: 22, mm2: 0.35 }, { awg: 18, mm2: 1 }]);
  expect(["thin", "only24", "to1.5", "both", "none"].map((key) => rowSizes(ROWS[key]))).toEqual(["30–26 AWG", "24 AWG", "0,75–1.5 мм²", "24–22 AWG", "сечение не записано"]);
});
