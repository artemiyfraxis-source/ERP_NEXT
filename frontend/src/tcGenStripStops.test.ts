// @vitest-environment node
import { expect, it } from "vitest";
import stops from "./__fixtures__/stripStops.json";
import { formConfig } from "./genConfigRestore";
import { genSnapshot } from "./genBuildState";
import { generatorData, refsFromRecords, runBatch, type BatchBom } from "./tcGenBatch";
import { runRebuild, type RebuildRefs } from "./tcGenRebuild";
import { GEN_RULES_, initState, updateEndpoint, withEndNames_, type Endpoint, type GenState } from "./tcGenLogic";

/*
 * Нет верного числа для зачистки — нет и карты: генератор отвечает ошибкой, а не предупреждением. Пакетный прогон предупреждений генератора не читает — карта с
 * предупреждением ушла бы в выпуск. Тексты — в __fixtures__/stripStops.json: с ними же backend/tests/workflows/test_techcards_all.py проверяет, что пакет такую карту не
 * собирает и не выдаёт. База выдуманная.
 */
const card = (id: string, category: string) => ({ id, title: `${id} | ${category}`, category });
const refs = (...rows: Array<Record<string, string>>): RebuildRefs => ({ templates: [card("CUT_WIRE_auto", "Резка"), card("CUT_COAX+2strip", "Резка"), card("STRIP_WIRE", "Разделка"), card("STRIP_CABLE", "Разделка"),
  card("PRS_TERMINAL_auto", "Опрессовка терминалов"), card("INS_terminal_2.50", "Монтаж терминалов"), card("SDR_DB", "Пайка")], op: [], coax: [], kab_coax: [], wire_dia: [],
  ter: rows.map((fields, i) => ({ id: `t${i}`, fields: { terArticle: "X", terStep: "2.50", terApplicator: "S12", ...fields } })), prov: [{ cable_kind: "multi", fields: { "Марка": "LiYY 2x0,25", "Число жил": "2", "Сечение, мм2": "0,25" } }] });
const bom = (cable: string): BatchBom => ({ project: "П-1", index: "КБ1", name: "Жгут опытный 180мм", run: "10", part_qty: "10", calc_ops: [], components: [{ id: "cab", type: "Кабель", name: cable, art: cable, qty: "0.18" },
  { id: "ter", type: "Терминал", name: "X", art: "X", qty: "4" }, { id: "hub", type: "Соед", name: "Колодка К-2", art: "Колодка К-2", qty: "2" }] });
const bulk = (...rows: Array<Record<string, string>>) => runBatch({ refs: refs(...rows), items: [{ key: "1", bom: bom("LiYY 2x0,25") }] }).items[0];

it("the bulk run: rows of the terminal that all fit the wire and differ, or words instead of a length, are an error, not a warning", () => {
  // То же с одной длиной — карта собирается.
  expect([bulk({ terStrip: "2,0-2,5" }).error, !!bulk({ terStrip: "2,0-2,5" }).config]).toEqual(["", true]);
  expect(bulk({ mm2From: "0,2", mm2To: "0,35", terStrip: "2,0-2,5" }, { mm2From: "0,25", mm2To: "0,5", terStrip: "3,0-3,5" })).toEqual({ key: "1", config: null, error: stops.rows, warnings: [] });
  expect(bulk({ terStrip: "по месту" })).toEqual({ key: "1", config: null, error: stops.words, warnings: [] });
});

it("a rebuild of a saved card: a wrong number typed for the jacket or the braid is an error, too", () => {
  /** Выданная карта, в чьей сохранённой форме у конца А стоит `typed`; `ends` — оба конца. */
  const rebuilt = (cable: string, ends: Partial<Endpoint>, typed: Partial<Endpoint>) => {
    const own = refs({ terStrip: "2,0-2,5" }), D = generatorData(refsFromRecords(own), bom(cable));
    let S: GenState = { ...withEndNames_({ ...initState(D), genRules: GEN_RULES_ }), tab: "inter" };
    S.endpoints.forEach((ep) => { S = updateEndpoint(D, S, ep.id, ends); });
    const form = (state: GenState) => ({ build_config: { ...formConfig(D, S)!, gen_state: genSnapshot(D.components, state, {}, {}) }, operations: [] });
    return [S, updateEndpoint(D, S, "a1", typed)].map((state) => { const [item] = runRebuild({ mode: "rebuild", refs: own, items: [{ key: "1", bom: bom(cable) as never, document: form(state) }] }).items; return [item.error, !!item.config, item.warnings]; });
  };
  const [jacket, wrongJacket] = rebuilt("LiYY 2x0,25", { method: "crimp" }, { jacket: "15,," });
  expect([jacket.slice(0, 2), wrongJacket]).toEqual([["", true], [stops.jacket, false, []]]);
  const [braid, wrongBraid] = rebuilt("РК 50-2-11", { method: "solder", jacket: "15", shieldStrip: "8", solderStrip: "4" }, { shieldStrip: "8–9" });
  expect([braid.slice(0, 2), wrongBraid]).toEqual([["", true], [stops.braid, false, []]]);
});
