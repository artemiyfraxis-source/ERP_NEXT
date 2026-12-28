// @vitest-environment node
import { describe, expect, it } from "vitest";
import server from "./__fixtures__/terminalKeys.json";
import { oneSpelling, terminalKey } from "./terminalKey";
import { initState, makeGen, terFromFields, type GenData, type TerRec } from "./tcGenLogic";
import { pairsFromSeries, pickTerminals } from "./terminalPick";

/* Ключ терминала у генератора и у сервера — один. Ответы сервера — в __fixtures__/terminalKeys.json (пишет и сверяет backend/tests/references/terminal_key_cases.py). */
const data = (records: TerRec[], components: GenData["components"] = []): GenData => ({ components, assemblyInfo: {}, templates: [], ops: [], terRecords: records, coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [] });
const row = (article: string, id = article, more: Record<string, string> = {}): TerRec => ({ ...terFromFields(id, { terArticle: article.replace(/\*$/, ""), ...more }), ...(article.endsWith("*") ? { archived: true } : {}) });
const lookup = (records: TerRec[]) => { const D = data(records); return makeGen(D, initState(D)); };

describe("ключ терминала — тот же, что у сервера", () => {
  it("каждый артикул общего списка получает ключ сервера", () => {
    const wrong = (server.keys as Array<[string, string]>).filter(([article, key]) => terminalKey(article) !== key).map(([article, key]) => ({ article, server: key, form: terminalKey(article) }));
    expect(server.keys.length).toBeGreaterThan(1500);
    expect(wrong).toEqual([]);
  });

  it("форма берёт ту же строку базы, что и карта", () => {
    const answers = (server.lookups as Array<[string, string[], number | null]>).map(([asked, rows]) => {
      const found = lookup(rows.map((article, at) => row(article, String(at)))).findTerRecord_(asked);
      return [asked, rows, found ? Number(found.id) : null];
    });
    expect(answers).toEqual(server.lookups);
  });

  it("буквы меняются только рядом с латинской, знак дроби — часть артикула", () => {
    expect(["SСZH–003T", "НВИ", "ТМ−50", null].map(oneSpelling)).toEqual(["SCZH-003T", "НВИ", "ТМ-50", ""]);
    expect(new Set(["НВИ 2.5-4", "НВИ 2,5-4", "НВИ 25-4"].map(terminalKey)).size).toBe(3);
  });
});

describe("генератор находит строку, как бы артикул ни набрали", () => {
  it("другое тире и буква-двойник — в базе или в составе; россыпь — своим артикулом", () => {
    const typed = lookup([row("SСZH–003T-P0.5", "a", { terStrip: "2,5" })]), kept = lookup([row("SCZH-003T-P0.5", "b", { terArticleBag: "BCZH–003T-P0.5" })]);
    expect([typed.findTerRecord_("SCZH-003T-P0.5")?.id, kept.findTerRecord_("SСZH—003T-P0.5")?.id, kept.findTerRecord_("BCZH-003T-P0.5")?.id]).toEqual(["a", "b", "b"]);
    expect(kept.findTerRecord_("SCZH-003T-P05")).toBeNull();
  });

  it("строки одного артикула на разные сечения находятся все — и по артикулу россыпи с другим тире", () => {
    const rows = [row("КТ-77", "thin", { terArticleBag: "КТ-77-B" }), row("КТ-77", "thick", {}), row("КТ-9", "other", { terArticleBag: "КТ-77-B" })];
    expect(lookup(rows).terRowsOf_("КТ–77").map((item) => item.id)).toEqual(["thin", "thick"]);
    expect(lookup(rows).terRowsOf_("КТ–77–B").map((item) => item.id)).toEqual(["thin", "other"]);
  });

  it("выбор терминала по парам базы разъёмов — по тому же ключу", () => {
    const comp = (id: string, type: string, art: string, qty: number) => ({ id, type, name: art, art, qty });
    const D = data([], [comp("x", "Соед", "XHP-4", 1), comp("p", "Соед", "PHR-4", 1), comp("cab", "Соед", "LP-12-J04", 1), comp("t1", "Терминал", "SXН–001T-P0.6", 4), comp("t2", "Терминал", "SPH-002T-P0.5S", 4)]);
    const S = initState(D), ep = S.endpoints[0], form = { ...S, endpoints: S.endpoints.map((e) => (e.id === ep.id ? { ...e, connId: "x" } : e)) };
    const pairs = { XHP4: pairsFromSeries("XHP-4", { match: { series: "xh", terminals: ["SXH-001T-P0.6"] }, series: [] }) };
    expect(pickTerminals(makeGen(D, form), form, pairs)[ep.id]).toBe("t1");
  });
});
