// @vitest-environment node
import { expect, it } from "vitest";
import fixture from "./__fixtures__/terSections.json";
import { rowSizes, rowsForSection, sectionOf, wireRowFinder } from "./terSection";
import { emptyState, makeGen, terFromFields, type GenData } from "./tcGenLogic";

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

it("without the sizes table the nearest AWG is taken; a row says for which wires it is", () => {
  expect([sectionOf("МГТФ 0,35", null, null), sectionOf("ПВ-3 1,0", null, undefined)]).toEqual([{ awg: 22, mm2: 0.35 }, { awg: 18, mm2: 1 }]);
  expect(["thin", "only24", "to1.5", "both", "none"].map((key) => rowSizes(ROWS[key]))).toEqual(["30–26 AWG", "24 AWG", "0,75–1.5 мм²", "24–22 AWG", "сечение не записано"]);
});
