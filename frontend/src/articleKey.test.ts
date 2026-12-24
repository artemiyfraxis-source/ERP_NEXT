// @vitest-environment node
import { describe, expect, it } from "vitest";
import fixture from "./__fixtures__/articleKeys.json";
import { bareArticle, matchArticle, terminalKey } from "./articleKey";
import { lugByArt, lugRecordsOf, lugRivals } from "./tcGenLugs";
import { emptyState, initState, makeGen, normalizeArt_, terFromFields, updateEndpoint, type GenData } from "./tcGenLogic";
import { pairsFromSeries, normalizeTerminalArt } from "./terminalPick";

/*
 * Состав пишет «НВИ 2,5-4», база — «НВИ 2.5-4»: генератор строки не находил и предлагал «Записать в БД» то, что там уже есть; а «1.0» читал как «10».
 * Написания — общие с сервером: __fixtures__/articleKeys.json; его половина — backend/tests/references/test_article_keys.py. Доказано это для базы с одной строкой
 * артикула: рядом с другими строками первый проход сервера отвечает иначе (articleKey.ts).
 */
const GROUPS = fixture.groups as Array<{ key: string; spellings: string[]; why: string }>;
const KNOWN = GROUPS.filter((group) => group.key.length >= 3);
/** База, где каждый артикул записан последним из своих написаний. */
const rows = KNOWN.map((group, i) => ({ id: `r${i}`, tab: "lug", ter_kind: "lug", fields: { terArticle: group.spellings.at(-1)! } as Record<string, string> }));
const base = (records = rows.map((row) => terFromFields(row.id, row.fields))): GenData => ({ components: [], assemblyInfo: {}, templates: [], ops: [], terRecords: records, coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [] });
const find = (art: string, D = base()) => makeGen(D, emptyState()).findTerRecord_(art)?.id ?? null;

describe("one key for every spelling of an article", () => {
  it.each(GROUPS.map((group) => [group.key || "(пусто)", group] as const))("%s", (_name, group) => {
    expect(group.spellings.map(terminalKey)).toEqual(group.spellings.map(() => group.key));
    // Короткие артикулы сравнивает сам ключ базы; у прочих сравнений он тот же без этого правила.
    if (group.key.length >= 3 && /\d/.test(group.key)) for (const art of group.spellings) if (bareArticle(art).length >= 3) expect([normalizeArt_(art), normalizeTerminalArt(art)]).toEqual([group.key, group.key.toUpperCase()]);
  });

  it("different groups are different articles", () => {
    expect(new Set(GROUPS.map((group) => group.key)).size).toBe(GROUPS.length);
  });
});

describe("which row is taken when the base has several of one article", () => {
  const rec = (id: string, article: string, archived = false, articleBag = "") => ({ id, article, articleBag, ...(archived ? { archived } : {}) });
  const pick = (rows: Array<ReturnType<typeof rec>>, art: string) => { const match = matchArticle(rows, art); return match.row?.id ?? match.rivals; };
  it.each([
    ["a live row before an archived one written letter for letter as asked", [rec("old", "КТ-1,5", true), rec("live", "КТ 1.5")], "КТ-1,5", "live"],
    ["an archived row where no live one is", [rec("old", "КТ-1,5", true), rec("other", "КТ-15")], "кт 1.5", "old"],
    ["of several archived — the one written as asked", [rec("a", "КТ-1,5", true), rec("b", "КТ 1.5", true)], "кт1.5", "b"],
    ["of several archived none is written so — neither", [rec("a", "КТ-1,5", true), rec("b", "КТ 1.5", true)], "КТ_1.5", ["КТ 1.5", "КТ-1,5"]],
    ["«X(N)» is an article of its own: no live row for the archived «X»", [rec("old", "SXH-001T-P0.6", true), rec("reel", "SXH-001T-P0,6(N)")], "SXH-001T-P0.6", "old"],
    ["«X» and «X(N)», both live, are two contacts", [rec("plain", "SXH-001T-P0.6"), rec("reel", "SXH-001T-P0.6(N)")], "SXH-001T-P0,6", "plain"],
    ["rows written the same are one terminal: the first (which of them a wire gets, its section says)", [rec("first", "КТ-1,5"), rec("second", "кт - 1,5")], "КТ-1.5", "first"],
    ["the BAG article of one row and the REEL article of another", [rec("reel", "КТ-1,5"), rec("bag", "КТ-9", false, "КТ-1.5")], "КТ-1,5", ["КТ-1,5", "КТ-1.5"]],
    ["nothing asked, nothing found", [rec("a", "КТ-1,5")], " - ", []],
  ] as const)("%s", (_name, rows, art, expected) => expect(pick([...rows], art)).toEqual(expected));
});

describe("the generator finds the row whatever the sign is", () => {
  it.each(KNOWN.map((group, i) => [group.key, group, `r${i}`] as const))("%s", (_name, group, id) => {
    for (const art of group.spellings) expect([art, find(art), lugByArt(lugRecordsOf(rows), art)?.id ?? null]).toEqual([art, id, id]);
  });

  it("no neighbour is taken when the base has no such row: «1,0» is not «10»", () => {
    for (const [i, group] of KNOWN.entries()) {
      const others = rows.filter((_, at) => at !== i);
      // «(N)» — своё правило генератора (ниже): контакт без пометки он находит.
      if (!group.key.endsWith("n")) for (const art of group.spellings) expect([art, find(art, base(others.map((row) => terFromFields(row.id, row.fields)))), lugByArt(lugRecordsOf(others), art)]).toEqual([art, null, null]);
    }
  });

  it("as before: the BAG article, the maker's word in front, JST's «(N)» of one contact only", () => {
    const D = base([terFromFields("bag", { terArticle: "", terArticleBag: "BVI-2.5" }), terFromFields("sym", { terArticle: "SYM-001T-P0.6" }), terFromFields("sxh", { terArticle: "SXH-001T-P0.6" })]);
    expect(["BVI 2,5", "КВТ BVI-2,5", "JST SYM-001T-P0,6", "SYM-001T-P0,6(N)", "JST SYM-001T-P0.6 (N)", "SXH-001T-P0.6(N)"].map((art) => find(art, D))).toEqual(["bag", "bag", "sym", "sym", "sym", null]);
  });

  it("two rows of one article written differently: neither, whatever the kit writes — a lug and a contact alike", () => {
    const twins = [{ id: "dot", ter_kind: "lug", fields: { terArticle: "НВИ 2.5-4" } }, { id: "comma", ter_kind: "lug", fields: { terArticle: "НВИ 2,5-4" } }], D = base(twins.map((row) => terFromFields(row.id, row.fields)));
    for (const art of ["НВИ 2,5-4", "нви 2.5-4", "НВИ 2,5 - 4", "КВТ НВИ 2,5-4"]) {
      const both = ["НВИ 2,5-4", "НВИ 2.5-4"], lugs = lugRecordsOf(twins);
      expect([art, find(art, D), makeGen(D, emptyState()).terRivals_(art)]).toEqual([art, null, both]);
      if (!art.startsWith("КВТ")) expect([lugByArt(lugs, art), lugRivals(lugs, art)]).toEqual([null, both]);
    }
    expect(makeGen(base(), emptyState()).terRivals_("НВИ 2,5-4")).toEqual([]);
  });

  it("a lug found in the base, which states no allowance for lugs, still says that the cut has none; a contact's allowance is added", () => {
    const cut = (term: string, fields: Record<string, string>) => {
      const D: GenData = { ...base([terFromFields("t", fields)]), assemblyInfo: { "Индекс": "КБ1", "Наименование": "Жгут 150мм" }, components: [{ id: "w", type: "Провод", name: "МГТФ 0,2", art: "МГТФ 0,2", qty: 0.15 },
        { id: "t", type: "Терминал", name: term, art: term, qty: 2 }, { id: "c", type: "Соед", name: "Колодка К-2", art: "Колодка К-2", qty: 2 }] };
      let S = { ...initState(D), tab: "inter" as const };
      S.endpoints.forEach((ep) => { S = { ...updateEndpoint(D, S, ep.id, { method: "crimp", termId: "t" }), tab: "inter" as const }; });
      const { tone, formula, value } = makeGen(D, S).cutLengthInfo();
      return [tone, formula, value];
    };
    const none = ["warn", "⚠ L+/L− не найдены в БД.ТЕР — длина реза = длине по чертежу", "150 мм"];
    expect(cut("НВИ 2,5-4", { terArticle: "НВИ 2.5-4", terStrip: "5–6" })).toEqual(none);
    expect(cut("НВИ 2,5-4", { terArticle: "НВИ 25-4", terLPlus: "9" })).toEqual(none); // чужой припуск не берётся
    expect(cut("КТ-1,5", { terArticle: "КТ-1.5", terLPlus: "4" })[2]).toBe("158 мм");
  });

  it("the connector base names a terminal with a point, the kit with a comma: the pair holds", () => {
    expect(pairsFromSeries("SMR-02V-B", { match: { series: "s", terminals: ["SYM-001T-P0.6"] }, series: [] })).toEqual([normalizeTerminalArt("SYM-001T-P0,6")]);
  });
});
