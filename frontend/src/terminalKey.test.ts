// @vitest-environment node
import { describe, expect, it } from "vitest";
import server from "./__fixtures__/terminalKeys.json";
import { decimalKey, oneSpelling, terminalKey } from "./terminalKey";
import { initState, makeGen, normalizeArt_, terFromFields, updateEndpoint, type GenData, type TerRec } from "./tcGenLogic";
import { collectChecks, openDocumentWarnings, terminalWarnings } from "./tcGenCheck";
import { searchRows } from "./searchText";
import { pairsFromSeries, pickTerminals } from "./terminalPick";

/* Ключ терминала у генератора и у сервера — один. Ответы сервера — в __fixtures__/terminalKeys.json (пишет и сверяет backend/tests/references/terminal_key_cases.py). */
const data = (records: TerRec[], components: GenData["components"] = []): GenData => ({ components, assemblyInfo: {}, templates: [], ops: [], terRecords: records, coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [] });
const row = (article: string, id = article, more: Record<string, string> = {}): TerRec => ({ ...terFromFields(id, { terArticle: article.replace(/\*$/, ""), ...more }), ...(article.endsWith("*") ? { archived: true } : {}) });
const lookup = (records: TerRec[]) => { const D = data(records); return makeGen(D, initState(D)); };

describe("ключ терминала — тот же, что у сервера", () => {
  it("каждый артикул общего списка получает ключ сервера", () => {
    const wrong = (server.keys as Array<[string, string, string]>).filter(([article, key, sign]) => terminalKey(article) !== key || decimalKey(article) !== sign)
      .map(([article, key, sign]) => ({ article, server: [key, sign], form: [terminalKey(article), decimalKey(article)] }));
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

  it("строки одного артикула на разные сечения находятся все; россыпь двух контактов — только буква в букву, как на сервере", () => {
    const rows = [row("КТ-77", "thin", { terArticleBag: "КТ-77-B" }), row("КТ-77", "thick", {}), row("КТ-9", "other", { terArticleBag: "КТ-77-B" })];
    expect(lookup(rows).terRowsOf_("КТ–77").map((item) => item.id)).toEqual(["thin", "thick"]);
    expect(lookup(rows).terRowsOf_("КТ-77-B").map((item) => item.id)).toEqual(["thin", "other"]);
    expect(lookup(rows).terLookup_("КТ–77–B")).toEqual({ row: null, several: ["КТ-77", "КТ-9"] });
    // Запятая в составе, точка в базе: все строки артикула, и только его.
    const lugs = [row("НВИ 25-4", "x"), row("НВИ 2.5-4", "a"), row("НВИ 2.5-4", "b")];
    expect(lookup(lugs).terRowsOf_("НВИ 2,5-4").map((item) => item.id)).toEqual(["a", "b"]);
  });

  it("выбор терминала по парам базы разъёмов — по тому же ключу", () => {
    const comp = (id: string, type: string, art: string, qty: number) => ({ id, type, name: art, art, qty });
    const D = data([], [comp("x", "Соед", "XHP-4", 1), comp("p", "Соед", "PHR-4", 1), comp("cab", "Соед", "LP-12-J04", 1), comp("t1", "Терминал", "SXН–001T-P0.6", 4), comp("t2", "Терминал", "SPH-002T-P0.5S", 4)]);
    const S = initState(D), ep = S.endpoints[0], form = { ...S, endpoints: S.endpoints.map((e) => (e.id === ep.id ? { ...e, connId: "x" } : e)) };
    const pairs = { XHP4: pairsFromSeries("XHP-4", { match: { series: "xh", terminals: ["SXH-001T-P0.6"] }, series: [] }) };
    expect(pickTerminals(makeGen(D, form), form, pairs)[ep.id]).toBe("t1");
  });
});

/* Чем кончается поиск артикула, набранного не так, как в базе, — на всех артикулах зеркала БД.ТЕР. «Раньше» — поиск до 29.12.2026: без дефисов, точек, скобок и пробелов, но с
   одним лишь ASCII-дефисом; числа закреплены: другое число — другое правило. */
/** Раньше и теперь: одно и то же · теперь нашлось · больше не находится (вместо значений — подсказка) · нашлась другая строка. */
const PINNED: Record<string, number[]> = {
  "как в базе": [617, 0, 0, 0], "другое тире": [254, 363, 0, 0], "буквы-двойники": [508, 109, 0, 0], "запятая вместо точки": [493, 124, 0, 0], "точка вместо запятой": [609, 8, 0, 0],
  "без точек": [498, 0, 119, 0], "без дефисов": [558, 0, 59, 0],
};
describe("артикулы зеркала БД.ТЕР, набранные по-разному", () => {
  const mirror = server.mirror as Array<[string, string]>, records = mirror.map(([reel, bag], at) => terFromFields(String(at), { terArticle: reel, terArticleBag: bag }));
  const gen = lookup(records), articles = [...new Set(mirror.flat().filter(Boolean))], cells = (record: TerRec) => [record.article, record.articleBag || ""].filter(Boolean);
  const before = (asked: string): TerRec | null => {
    const by = (want: string) => (want.length >= 3 ? records.find((r) => cells(r).some((a) => normalizeArt_(a) === want)) : undefined), words = asked.trim().split(/\s+/);
    return records.find((r) => cells(r).some((a) => a.toLowerCase().trim() === asked.toLowerCase().trim())) ?? by(normalizeArt_(asked)) ?? (words.length > 1 ? by(normalizeArt_(words.slice(1).join(" "))) : undefined) ?? null;
  };
  const TWINS: Record<string, string> = { A: "А", C: "С", E: "Е", H: "Н", K: "К", M: "М", O: "О", P: "Р", T: "Т", X: "Х" };
  const SPELLINGS: Record<string, (article: string) => string> = {
    "как в базе": (a) => a, "другое тире": (a) => a.replace(/-/g, "–"), "буквы-двойники": (a) => a.replace(/[ACEHKMOPTX]/g, (letter) => TWINS[letter]),
    "запятая вместо точки": (a) => a.replace(/(?<=\d)\.(?=\d)/g, ","), "точка вместо запятой": (a) => a.replace(/(?<=\d),(?=\d)/g, "."),
    "без точек": (a) => a.replace(/\./g, ""), "без дефисов": (a) => a.replace(/-/g, ""),
  };
  /** Артикулы, у которых поиск раньше и теперь отвечает: одно и то же · теперь нашлось · больше не находится · нашлась другая строка. */
  const counted = (spell: (article: string) => string) => articles.reduce((sum, article) => {
    const now = gen.findTerRecord_(spell(article)), old = before(spell(article));
    sum[now === old ? 0 : !old ? 1 : !now ? 2 : 3] += 1;
    return sum;
  }, [0, 0, 0, 0]);

  it("сколько нашлось и сколько перестало — числа из описания", () => {
    expect([articles.length, Object.fromEntries(Object.entries(SPELLINGS).map(([name, spell]) => [name, counted(spell)]))]).toEqual([617, PINNED]);
  });

  it.each(Object.keys(SPELLINGS))("%s: по ключу — значения и без подсказки; только похоже — подсказка и ни одного значения", (name) => {
    const wrong: string[] = [];
    for (const article of articles) {
      const asked = SPELLINGS[name](article), D = data(records, [{ id: "t", type: "Терминал", name: asked, art: asked, qty: 2 }, { id: "c", type: "Соед", name: "XHP-2", art: "XHP-2", qty: 1 }, { id: "w", type: "Провод", name: "НВ4 0,2", art: "НВ4 0,2", qty: 1 }]);
      const S = updateEndpoint(D, { ...initState(D), tab: "inter" }, "a1", { termId: "t", method: "crimp" }), form = makeGen(D, S), found = form.findTerRecord_(asked), hint = form.similarTerminals_();
      const byKey = !!found && cells(found).some((own) => terminalKey(own) === terminalKey(asked) || decimalKey(own) === decimalKey(asked)), old = before(asked);
      if (found ? !byKey || hint.length > 0 : form.terRowsOf_(asked).length > 0 || !!form.epStripLen_(S.endpoints[0]).replace("—", "")) wrong.push(`${asked}: значения не по ключу`);
      if (!found && old && !(hint.length === 1 && hint[0].like.some((own) => cells(old).includes(own)))) wrong.push(`${asked}: было ${old.article}, а подсказки нет`);
    }
    expect(wrong).toEqual([]);
  });

  it("слова подсказки: похожая одна — названа, несколько — «похожих строк несколько»; лист показывает ту же строку", () => {
    const like = (asked: string, ...base: string[]) => { const D = data(base.map((article, at) => row(article, String(at))), [{ id: "t", type: "Терминал", name: asked, art: asked, qty: 2 }, { id: "c", type: "Соед", name: "XHP-2", art: "XHP-2", qty: 1 }]);
      return terminalWarnings(makeGen(D, updateEndpoint(D, { ...initState(D), tab: "inter" }, "a1", { termId: "t", method: "crimp" })).similarTerminals_()); };
    expect(like("НВИ 15-3", "НВИ 1.5-3", "НВИ 1.5-4")).toEqual([{ text: "«НВИ 15-3» нет в БД.ТЕР, похоже на «НВИ 1.5-3» — исправьте артикул", label: "Терминал А1" }]);
    expect(like("НШВ 2.5-16", "НШВ 25-16", "НШВ 10-12")[0].text).toBe("«НШВ 2.5-16» нет в БД.ТЕР, похоже на «НШВ 25-16» — исправьте артикул");
    expect(like("НВИ 15-4", "НВИ 1.5-4", "НВИ 15.4")[0].text).toBe("«НВИ 15-4» нет в БД.ТЕР, похожих строк несколько — исправьте артикул");
    expect([like("НВИ 15-3", "НВИ 1.5-3*")[0].text, like("НВИ 15-3", "НВИ 1.5-3*", "НВИ 1,5/3")[0].text]).toEqual(["«НВИ 15-3» нет в БД.ТЕР, похоже на «НВИ 1.5-3» — исправьте артикул", "«НВИ 15-3» нет в БД.ТЕР, похоже на «НВИ 1,5/3» — исправьте артикул"]);
    expect([like("НВИ 1,5-3", "НВИ 1.5-3"), like("Нет такого", "НВИ 1.5-3")]).toEqual([[], []]);
    // Артикул в базе есть, но под его ключом две действующие строки: значений нет, названы обе — и правят базу, а не состав.
    expect(like("SCZH 003T-P0.5", "SCZH-003T-P0.5", "SCZH–003T-P0.5")).toEqual([{ text: "«SCZH 003T-P0.5»: в БД.ТЕР один и тот же артикул записан несколькими строками: «SCZH-003T-P0.5», «SCZH–003T-P0.5» — оставьте одну действующую", art: "SCZH-003T-P0.5" }]);
    const several = collectChecks({ terminals: like("SCZH 003T-P0.5", "SCZH-003T-P0.5", "SCZH–003T-P0.5") })[0];
    expect([several.title, several.fixLabel, several.target, openDocumentWarnings({ warnings: [several.stored] })[0].title]).toEqual(["Несколько строк терминала в БД.ТЕР", "Открыть терминал…", { kind: "terminal", art: "SCZH-003T-P0.5" }, "Несколько строк терминала в БД.ТЕР"]);
    expect(openDocumentWarnings({ warnings: [several.stored] })[0].text).toBe(several.text);
    // «Открыть терминал…» ищет первый артикул — справочник показывает и двойника, чем бы они ни отличались.
    for (const twin of [..."‐‑‒–—−"].map((dash) => `SCZH${dash}003T-P0.5`).concat("SСZH-003T-Р0.5", "SCZH_003T/P0.5")) {
      const [{ art }] = like("SCZH 003T-P0.5", "SCZH-003T-P0.5", twin), rows = ["SCZH-003T-P0.5", twin, "SCZH-002T-P0.5"];
      expect(searchRows(rows, (own) => [own], art!)).toEqual(rows.slice(0, 2));
    }
    const [{ text }] = like("НВИ 15-3", "НВИ 1.5-3");
    expect(openDocumentWarnings({ warnings: [text] })).toEqual([{ id: text, level: "warn", title: "Терминала нет в БД.ТЕР", text: `${text}.` }]);
  });
});
