// @vitest-environment node
import { describe, expect, it } from "vitest";
import { genSnapshot, restoreCoaxFromConfig, restoreFromSnapshot, snapshotFromConfig } from "./genBuildState";
import { generatorData, refsFromRecords, type BatchBom, type BatchRefs } from "./tcGenBatch";
import { coaxLengthProblem, coaxReseedPatch, fakraEndsFromBom_, initState, makeGen, withCoaxVswrFromConfig, type GenData, type GenState } from "./tcGenLogic";
import { readDraft, writeDraft, type GenDraft } from "./genDraft";
import { emptyManual } from "./manualLogic";
import { coaxMarksFromName, coaxSerialProductFromName } from "./tcGenMarks";
import erpLibrary from "../../backend/data/techcard-library-erp.json";

/*
 * Коаксиал FAKRA / HFM по новым чертежам: любая редакция в наименовании, новый артикул разъёма, этикетки на ленте, без КСВН.
 * Номера, имена и проект выдуманы.
 */
const c = (type: string, art: string, qty: number | string, name = art) => ({ id: `${type}-${art}`, type, name, art, qty });
const CODES = ["CUT_COAX_auto", "CUT_COAX+2strip", "CUT_TUT_short", "PRINT_MARK_TUBE", "PRINT_LABEL_vell", "INS_LABEL_vell", "INS_TUT", "HEAT_TYT_short", "CTRL_VSWR_coax",
  ...["INS_FAKRA_ST_PREP", "PRS_FAKRA_ST_PIN", "INS_FAKRA_ST_CONTACT", "PRS_FAKRA_ST_SHIELD", "INS_FAKRA_ST_HOUSING", "INS_FAKRA_ST_SEAL"],
  ...["PRS_HFM_SUPPORT", "PRS_HFM_PIN", "INS_HFM_CONTACT", "PRS_HFM_SHIELD", "INS_HFM_HOUSING"]];
const row = (art: string, lPlus: string, extra = {}) => ({ "Артикул": art, "Тип/Серия": "FAKRA", "Провод": "RTK 031", L1: "10", L2: "5", L3: "2", "Тип пина": "обжим", "Тип экрана": "обжим", "L+": lPlus, ...extra });
const OLD_HFM = "AMK11D-1M4Z5-Z", NEW_HFM = "AMK12D-1M4Z5-Z", STRAIGHT = "59K13O-1M4A4";
const REFS: BatchRefs = {
  templates: [...CODES.map((id) => ({ id, title: `${id} | ${id}`, category: "Операция" })),
    ...erpLibrary.templates.filter((card) => !CODES.some((code) => card.title.startsWith(`${code} |`)))],
  op: [], ter: [], wire_dia: [], coax: [row(STRAIGHT, "30"), row(OLD_HFM, "25"), row(NEW_HFM, "27")], kab_coax: [],
};
const LABEL_TUBE = c("ТУТ", "ТУТ 4/2мм, прозрачная", "0.18");
const NAME = "Кабельная сборка 200001/AB  200002/AB Датчик 7 → Узел Б 1500мм";
const data = (connectors: BatchBom["components"], name = NAME, refs = REFS): GenData => ({
  ...generatorData(refsFromRecords(refs), { index: "КБ1", name, run: "10", part_qty: "10", calc_ops: [], components: [...connectors, LABEL_TUBE, c("Кабель", "RTK 031", "6")] }), projectNo: "999Т." });
const ends = (art: string, qty: number) => [c("Разъем", art, qty)];
const built = (D: GenData, S: GenState = initState(D)) => makeGen(D, S).validate();
const coaxOf = (D: GenData) => initState(D).coax;

/** Как напечатана редакция → как её читают. */
const REVISIONS: Array<[string, string]> = [["AA", "AA"], ["AB", "AB"], ["AC", "AC"], ["ZZ", "ZZ"], ["АА", "AA"], ["АВ", "AB"], ["AВ", "AB"], ["АС", "AC"]];

describe("drawing revision in the KB name", () => {
  it.each(REVISIONS.flatMap(([typed, read]) => ["/", "_", ""].map((sign) => [typed, read, sign] as const)))("%s is read as %s after «%s»", (typed, read, sign) => {
    const article = `200002${sign}${read}`;
    for (const separator of [" → ", " - ", " – ", " — "]) {
      const name = `Кабельная сборка 200001${sign}${typed}  200002${sign}${typed} Датчик X1-4${separator}Узел Б`;
      expect(coaxSerialProductFromName(name)).toBe(article);
      expect(coaxMarksFromName(name, "999Т.")).toEqual([
        { text: `FRX.999Т.${article}.{№}`, place: "middle", minMm: 100 },
        { text: "Датчик X1-4", place: "A", minMm: 100 }, { text: "Узел Б", place: "B", minMm: 100 },
      ]);
    }
  });

  it("a hyphen inside a name splits nothing, the arrow wins over a dash, and the cable length is no part of a label", () => {
    const labels = (rest: string, both = false) => coaxMarksFromName(`200002/AC ${rest}`, "", both).slice(1).map((mark) => [mark.place, mark.text]);
    expect(labels("Датчик X1-4")).toEqual([["A", "Датчик X1-4"]]);
    expect(labels("Датчик - левый → Узел Б")).toEqual([["A", "Датчик - левый"], ["B", "Узел Б"]]);
    expect(labels("Датчик 7 - Узел Б - верх")).toEqual([["A", "Датчик 7"], ["B", "Узел Б - верх"]]);
    for (const length of ["1500мм", "1500 мм", "- 1500мм", "L=1500 мм", "1,5 м", "1.5м", "- 1,5 м", "(1500мм)"]) expect(labels(`Датчик 7 - Узел 2 ${length}`)).toEqual([["A", "Датчик 7"], ["B", "Узел 2"]]);
    expect(labels("- Датчик 7", true)).toEqual([["A", "Датчик 7"], ["B", "Датчик 7"]]);
    expect(labels("Датчик 7 → Узел X4M")).toEqual([["A", "Датчик 7"], ["B", "Узел X4M"]]);
  });

  it("a length, a cable type and a word are no drawing", () => {
    for (const name of ["Кабель 12000мм", "Кабель 12000ММ", "Кабель 15000см", "Кабель RG-58/CU 500мм", "Кабель RG 213/BU", "Кабель 200001/ABC", "Кабель 200001/ЖЩ", "Кабель X200001/AB", "Кабель 1234AB", ""]) {
      expect(coaxSerialProductFromName(name)).toBe("");
      expect(coaxMarksFromName(name)).toEqual([]);
    }
  });
});

describe("a new FAKRA / HFM card", () => {
  it.each([[STRAIGHT, 1], [OLD_HFM, 4], [NEW_HFM, 4]] as const)("%s ×2: %i cable(s), tape labels, no VSWR and a card that builds", (art, cables) => {
    for (const [revision] of REVISIONS) for (const separator of ["→", "-"]) {
      const D = data(ends(art, 2), `Кабельная сборка 200001/${revision}  200002/${revision} Датчик 7 ${separator} Узел Б 1500мм`), S = initState(D);
      expect(S.tab).toBe("coax");
      expect(S.coax).toMatchObject({ markMaterial: "tape", markProtect: true, vswrMode: "none", finishedLength: "1500", tutLen: "60" });
      expect(S.coax.marks!.map((mark) => mark.place)).toEqual(["middle", "A", "B"]);
      S.coax.finishedLengthFrom = "user";
      const { cfg, error } = built(D, S), ops = cfg.ops as Array<{ opKey: string; type: string; units?: number }>, coax = cfg.coax as Record<string, unknown>;
      expect(error).toBe("");
      expect(ops[0]).toMatchObject({ opKey: "coaxFakraCutStrip", units: cables, stripSides: ["A", "B"] });
      expect(ops.find((op) => op.opKey === "coaxPrintLabel")?.units).toBe(3 * cables);
      expect(ops.some((op) => op.type === "coaxVswr")).toBe(false);
      expect(coax.vswrControl).toEqual({ mode: "none", every: null });
    }
  });

  it("the new connector takes the route of the old one, and its allowance only from its own row", () => {
    const route = (art: string) => makeGen(data(ends(art, 2)), initState(data(ends(art, 2)))).getActiveOps().map((op) => [op.opKey, op.units ?? 1, op.tmplHint]);
    expect(route(NEW_HFM)).toEqual(route(OLD_HFM));
    expect(route(NEW_HFM).slice(0, 1)).toEqual([["coaxFakraCutStrip", 4, "CUT_COAX+2strip"]]);
    expect(route(NEW_HFM)).toContainEqual(["coaxSupportCrimpA", 4, "PRS_HFM_SUPPORT"]);
    expect([coaxOf(data(ends(OLD_HFM, 2))).lPlusA, coaxOf(data(ends(NEW_HFM, 2))).lPlusA]).toEqual(["25", "27"]);

    // Записи нового артикула в БД.КОАКС нет: чужой запас не берётся, форма называет разъём и не собирает карту.
    const D = data(ends(NEW_HFM, 2), NAME, { ...REFS, coax: [row(STRAIGHT, "30"), row(OLD_HFM, "25")] }), S = initState(D);
    expect(S.coax).toMatchObject({ lPlusA: "", lPlusB: "", cables: 4 });
    expect(makeGen(D, S).coaxInfo("A").text).toBe(`⚠ «${NEW_HFM}» нет в БД.КОАКС — добавьте ниже`);
    expect(built(D, S).error).toBe(coaxLengthProblem(S.coax));
    expect(built(D, S).error).toContain("припуски L+");
  });

  it("no end names in the KB: the length is never a label, the card asks for the label texts", () => {
    for (const tail of ["", " 1500мм", " - 1500мм", " – 1500 мм", " 1,5 м", " 1.5м", " - 1,5 м", " L=1500мм"]) {
      const D = data(ends(NEW_HFM, 2), `Кабельная сборка 200002/AB${tail}`), S = initState(D);
      S.coax.finishedLengthFrom = "user"; if (!S.coax.finishedLength) S.coax.finishedLength = "1500";
      expect(S.coax.marks!.map((mark) => [mark.place, mark.text])).toEqual([["middle", "FRX.999Т.200002/AB.{№}"], ["A", ""], ["B", ""]]);
      expect(built(D, S).error).toBe("Задайте надписи и места этикеток: не ближе 100 мм от разъёма.");
      S.coax.marks = S.coax.marks!.map((mark) => mark.text ? mark : { ...mark, text: "Датчик 7" });
      expect(built(D, S).error).toBe("");
      expect(coaxMarksFromName(`200002/AB${tail}`).map((mark) => mark.place)).toEqual(["middle"]); // обычный коакс и один конец FAKRA — как были
    }
  });

  it.each([["1", 1], ["2", 2], ["4", 4], ["", 4]] as const)("channel count «%s» in БД.КОАКС: %i cable(s)", (channels, cables) => {
    const refs = (count: string): BatchRefs => ({ ...REFS, coax: [row(NEW_HFM, "27", count ? { "Количество каналов": count } : {})] });
    const assumed = "Числа каналов в БД.КОАКС нет, взято 4 — сверьте с КД.";
    const D = data(ends(NEW_HFM, 2), NAME, refs(channels)), S = initState(D); S.coax.finishedLengthFrom = "user";
    const count = (at: GenData, of: GenState) => [makeGen(at, of).coaxCables_(), makeGen(at, of).getActiveOps()[0].units, built(at, of).warnings.includes(assumed)];
    expect(S.coax.cables).toBe(cables);
    expect(count(D, S)).toEqual([cables, cables, !channels]);
    // Число внесли в справочник, когда форма уже открыта: берётся оно, а не записанное в форме.
    const blank = data(ends(NEW_HFM, 2), NAME, refs("")), open = initState(blank); open.coax.finishedLengthFrom = "user";
    expect(count(D, open)).toEqual([cables, cables, !channels]);
    // Форма, взятая из старой карты без числа кабелей, — то же правило.
    const copied = { ...open, coax: { ...open.coax, cables: undefined } };
    expect(count(D, copied)).toEqual([cables, cables, !channels]);
    // Числа в справочнике нет — технолог ставит своё.
    if (!channels) expect(count(D, { ...open, coax: { ...open.coax, cables: 2 } }).slice(0, 2)).toEqual([2, 2]);
  });

  it("one name goes on both FAKRA ends; a cable with one such end keeps it on end A", () => {
    const labels = (connectors: BatchBom["components"]) => coaxOf(data(connectors, "Кабельная сборка 200002/AB Датчик 7 1500мм")).marks!.map((mark) => `${mark.place} ${mark.text}`);
    expect(labels(ends(NEW_HFM, 2))).toEqual(["middle FRX.999Т.200002/AB.{№}", "A Датчик 7", "B Датчик 7"]);
    expect(labels(ends(STRAIGHT, 2))).toEqual(["middle FRX.999Т.200002/AB.{№}", "A Датчик 7", "B Датчик 7"]);
    expect(labels(ends(STRAIGHT, 1))).toEqual(["middle FRX.999Т.200002/AB.{№}", "A Датчик 7"]);
  });

  it.each([2, 3, 8])("%i FAKRA ends in one KB", (count) => {
    for (const connectors of [ends(STRAIGHT, count), ends(NEW_HFM, count), [c("Разъем", STRAIGHT, 1), c("Разъем", OLD_HFM, count - 1)]]) {
      const D = data(connectors), S = initState(D); S.coax.finishedLengthFrom = "user";
      expect(fakraEndsFromBom_(connectors)).toMatchObject({ extra: count - 2 });
      const { cfg, error } = built(D, S);
      if (count === 2) { expect(error).toBe(""); continue; }
      expect(error).toContain("В этой КБ больше двух концов FAKRA — это жгут");
      expect(error).toContain(`в составе их ${count}`);
      expect(cfg).toEqual({});
    }
  });

  it("an ordinary coax cable keeps its own defaults", () => {
    const D = data([c("Разъем", "SMA-M", 2)]), S = initState(D);
    expect(S.coax.vswrMode).toBe("all");
    expect(S.coax.markMaterial).not.toBe("tape");
    expect(S.coax.fakraTwoEnds).toBeUndefined();
  });
});

describe("a card built before keeps its choice", () => {
  /** Выданная карта: трубка, КСВН у каждой, и признака новой карты в её форме нет. */
  const issued = (D: GenData): GenState => { const S = initState(D), { fakraTwoEnds: _new, ...coax } = S.coax; return { ...S, coax: { ...coax, markMaterial: "tube", vswrMode: "all", finishedLengthFrom: "user" } }; };
  it.each([STRAIGHT, NEW_HFM])("%s: from the saved form and from the build config", (art) => {
    const D = data(ends(art, 2)), S = issued(D), config = makeGen(D, S).buildConfig();
    const snap = snapshotFromConfig(JSON.parse(JSON.stringify({ gen_state: genSnapshot(D.components, S, {}, {}) })))!;
    const reopened = [restoreFromSnapshot(D.components, initState(D), snap).S, withCoaxVswrFromConfig(restoreCoaxFromConfig(initState(D), config), config)];
    for (const back of reopened) {
      expect(back.coax).toMatchObject({ markMaterial: "tube", vswrMode: "all" });
      expect(back.coax.fakraTwoEnds).toBeUndefined();
      expect((makeGen(D, back).buildConfig().ops as unknown[])).toEqual(config.ops);
    }
    // Карта старше настройки «Контроль КСВН»: режима нет — и не появляется.
    const { vswrControl: _none, ...coax } = config.coax as Record<string, unknown>;
    expect(withCoaxVswrFromConfig(restoreCoaxFromConfig(initState(D), { ...config, coax }), { ...config, coax }).coax.vswrMode).toBeUndefined();
  });

  it("a saved form older than the VSWR setting stays without a mode, and its operations stay", () => {
    const D = data(ends(STRAIGHT, 2)), { vswrMode: _mode, vswrEvery: _every, ...coax } = issued(D).coax, S: GenState = { ...issued(D), coax };
    const config = makeGen(D, S).buildConfig();
    expect(config.coax).not.toHaveProperty("vswrControl");
    const snap = snapshotFromConfig(JSON.parse(JSON.stringify({ gen_state: genSnapshot(D.components, S, {}, {}) })))!;
    expect(snap.S.coax.vswrMode).toBeUndefined();
    // Так открывают карту форма и «Пересобрать»: режима нет в снимке — берётся из сборки.
    const back = withCoaxVswrFromConfig(restoreFromSnapshot(D.components, initState(D), snap).S, config);
    expect(back.coax.vswrMode).toBeUndefined();
    const again = makeGen(D, back).buildConfig();
    expect(again.coax).not.toHaveProperty("vswrControl");
    expect(again.ops).toEqual(config.ops);
    expect((again.ops as Array<{ type: string }>).some((op) => op.type === "coaxVswr")).toBe(true);
  });

  it("a FAKRA draft with «трубка» keeps it, in the old format and in the new one", () => {
    const D = data(ends(STRAIGHT, 2)), S = initState(D), form: GenDraft = { S: { ...S, coax: { ...S.coax, markMaterial: "tube", vswrMode: "all" } }, manual: emptyManual(), terEdits: {}, coaxAdd: {}, complexTopology: undefined, accepted: {} };
    const base: GenDraft = { ...form, S };
    expect(base.S.coax).toMatchObject({ markMaterial: "tape", vswrMode: "none" });
    const { fakraTwoEnds: _new, ...before } = form.S.coax;
    for (const saved of [writeDraft(form), form, { ...form, S: { ...form.S, coax: before } }])
      expect(readDraft(base, JSON.parse(JSON.stringify(saved))).S.coax).toMatchObject({ markMaterial: "tube", vswrMode: "all" });
  });

  it("an HFM card saved as one cable does not become four", () => {
    const D = data(ends(OLD_HFM, 2)), S = issued(D); delete S.coax.cables;
    const config = makeGen(D, S).buildConfig();
    expect((config.coax as Record<string, unknown>).cables).toBeUndefined();
    const snap = snapshotFromConfig(JSON.parse(JSON.stringify({ gen_state: genSnapshot(D.components, S, {}, {}) })))!;
    for (const back of [restoreFromSnapshot(D.components, initState(D), snap).S, restoreCoaxFromConfig(initState(D), config)])
      expect((makeGen(D, back).buildConfig().ops as Array<{ units?: number }>)[0].units).toBe(1);
  });

  it("more than two ends: a saved card still opens with the warning, and the offer to fill it anew leaves VSWR alone", () => {
    const D = data(ends(STRAIGHT, 4)), S = issued(D), { error, warnings } = built(D, S);
    expect(error).toBe("");
    expect(warnings.join("\n")).toMatch(/В составе 4 конца FAKRA\/HFM/);
    const patch = coaxReseedPatch(D, S);
    expect(patch.markMaterial).toBe("tape");
    for (const key of ["vswrMode", "fakraTwoEnds"]) expect(patch).not.toHaveProperty(key);
  });
});
