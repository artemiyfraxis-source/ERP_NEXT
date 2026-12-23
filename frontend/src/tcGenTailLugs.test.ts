// @vitest-environment node
import { expect, it } from "vitest";
import { genSnapshot, restoreFromSnapshot } from "./genBuildState";
import { formConfig, stateFromConfig } from "./genConfigRestore";
import { emptyState, makeGen, setTailMode, tailModeOf, type GenData, type GenState, type OpSpec } from "./tcGenLogic";
import { lugCrimpOf, lugRecordsOf, lugTypes } from "./tcGenLugs";
import { runRebuild, timeFingerprint, type RebuildItem } from "./tcGenRebuild";
import { DS, end, harness, R, TEMPLATES } from "./tcGenRealHarness.fixture";

/*
 * «Свободные концы» → «Наконечник» (владелец 29.10: «нет возможности сделать на свободные концы НШВИ, НКИ и т.д.»): хвосты
 * «Жгута НВ4» (0,2 красный и чёрный, 0,12 белый и синий — сторона В) обжимаются наконечниками справочника. Втулочные и
 * кабельные — разные операции, у каждой своя зачистка (отдельно от резки, длина из справочника), припуски L+/L− — как у
 * контакта.
 */
type Op = Record<string, unknown>;
const lug = (id: string, fields: Record<string, string>, ter_kind = "lug") => ({ id, ter_kind, fields });
const TER = [
  lug("n025", { terComponent: "НШВИ", terArticle: "НШВИ 0.25-8", mm2From: "0,2", mm2To: "0,2", awgFrom: "24", awgTo: "24", terStrip: "10", terLPlus: "2", terLMinus: "6" }),
  lug("n05", { terComponent: "НШВИ", terArticle: "НШВИ 0.5-8", mm2From: "0,5", mm2To: "0,5", terStrip: "10" }),
  lug("n-wide", { terComponent: "НШВИ", terArticleBag: "НШВИ 0.2-0.5-8", mm2From: "0,12", mm2To: "0,5", terStrip: "9" }),
  lug("nki", { terComponent: "НКИ", terArticle: "НКИ 1.5-4", mm2From: "0,1", mm2To: "1,5", terApplicator: "M31" }),
  lug("pm", { terComponent: "ПМ", terArticle: "ПМ 1.5-4", mm2From: "0,1", mm2To: "1,5" }),
  lug("sym", { terComponent: "SYM", terArticle: "SYM-001T-P0.6", mm2From: "0,08", mm2To: "0,35" }, "contact"),
];
const NKI_CARD = { id: "t-nki", title: "PRS_HKИ/НВИ/РПИ | Опрессовка наконечников", category: "Опрессовка наконечников" };
const DL: GenData = { ...DS, templates: [...TEMPLATES, NKI_CARD], lugRecords: lugRecordsOf(TER) };
const ferruleCard = TEMPLATES.find((t) => t.title.startsWith("PRS_НШВИ |"))!.id;
const stripCard = TEMPLATES.find((t) => t.title.startsWith("STRIP_WIRE |"))!.id;

const lugs = (S: GenState, type = "НШВИ"): GenState => {
  const on = setTailMode(S, "lug");
  return { ...on, tailLug: { ...on.tailLug!, type } };
};
const ops = (S: GenState, data: GenData = DL) => makeGen(data, S).buildConfig().ops as Op[];
const op = (S: GenState, key: string) => ops(S).find((o) => o.opKey === key);

it("reads the lugs only from the lug list, takes the type from the record and keeps solder lugs out of the crimp types", () => {
  const recs = lugRecordsOf(TER);
  expect(recs.map((r) => [r.type, r.article || r.articleBag, r.strip, r.lPlus])).toEqual([
    ["НШВИ", "НШВИ 0.25-8", "10", "2"], ["НШВИ", "НШВИ 0.5-8", "10", ""], ["НШВИ", "НШВИ 0.2-0.5-8", "9", ""], ["НКИ", "НКИ 1.5-4", "", ""],
    ["ПМ", "ПМ 1.5-4", "", ""]]);
  expect(lugTypes(recs)).toEqual(["НШВИ", "НКИ"]);
  expect(["НШВИ", "НШВ", "НКИ", "НВИ", "РПИ-М", "ТМЛ", "ПМ"].map(lugCrimpOf)).toEqual(["ferrule", "ferrule", "lug", "lug", "lug", "tube", null]);
});

it("picks the lug per wire section from the reference: the narrowest range wins, a section without a lug is flagged", () => {
  const plan = makeGen(DL, lugs(harness(DL))).tailLugPlan_();
  expect(plan.map((r) => [r.idx, r.section, r.lug ? r.lug.article || r.lug.articleBag : "", r.problem])).toEqual([
    [R.r2t, "0,2 мм²", "НШВИ 0.25-8", ""], [R.k2t, "0,2 мм²", "НШВИ 0.25-8", ""],
    [R.w12t, "0,12 мм²", "НШВИ 0.2-0.5-8", ""], [R.b12t, "0,12 мм²", "НШВИ 0.2-0.5-8", ""]]);
  // Без широкой втулки 0,12 мм² не обжать ничем — красным в форме и предупреждением при сборке.
  const narrow: GenData = { ...DL, lugRecords: DL.lugRecords!.filter((r) => r.id !== "n-wide") };
  const S = lugs(harness(narrow));
  expect(makeGen(narrow, S).tailLugPlan_().filter((r) => !r.lug).map((r) => [r.idx, r.problem]))
    .toEqual([[R.w12t, "нет наконечника под сечение"], [R.b12t, "нет наконечника под сечение"]]);
  const { warnings } = makeGen(narrow, S).validate();
  expect(warnings).toEqual(expect.arrayContaining(["Свободные концы «НВ4 0,12 белый»: нет наконечника под сечение — опрессовки не будет."]));
  expect((makeGen(narrow, S).buildConfig().ops as Op[]).find((o) => o.opKey === "prsLugF2")).toBeUndefined();
});

it("ferrules: their own strip after the cut (length from the reference) and a crimp per article with the lug per tail end", () => {
  const S = lugs(harness(DL));
  const keys = ops(S).map((o) => String(o.opKey));
  const lastCut = keys.reduce((last, key, i) => (/^cutWire/.test(key) ? i : last), -1);
  expect(keys.slice(lastCut + 1).filter((k) => /Lug/.test(k))).toEqual(["stripLugF", "stripLugF2", "prsLugF1", "prsLugF2"]);
  expect(keys.indexOf("prsLugF2")).toBeLessThan(keys.findIndex((key) => /^insTerm/.test(key)));
  expect(keys.some((k) => ["stripTail", "tinTail", "cutCap", "endCap"].includes(k))).toBe(false);
  // У полуавтомата зачистки одна настройка длины: 9 и 10 мм — две операции, от меньшей к большей.
  expect(op(S, "stripLugF")).toMatchObject({ type: "stripCable", templateId: stripCard, tutCount: 2, strip: { a: false, lenA: "", b: true, lenB: "9" }, lugArts: ["НШВИ 0.2-0.5-8"] });
  expect(op(S, "stripLugF2")).toMatchObject({ type: "stripCable", templateId: stripCard, tutCount: 2, strip: { a: false, lenA: "", b: true, lenB: "10" }, lugArts: ["НШВИ 0.25-8"] });
  const first = op(S, "prsLugF1")!;
  expect(first).toMatchObject({ type: "prsTerm", templateId: ferruleCard, side: "B",
    ep: expect.objectContaining({ termArt: "НШВИ 0.25-8", termName: "Наконечник НШВИ", label: "свободные концы" }) });
  expect((first.wires as Array<{ art: string; qty: number }>).map((w) => `${w.art} ×${w.qty}`)).toEqual(["НВ4 0,2 красный ×1", "НВ4 0,2 черный ×1"]);
  expect(makeGen(DL, S).getActiveOps().find((o) => o.opKey === "prsLugF1")!.label).toBe("Опрессовка втулочных наконечников НШВИ 0.25-8 — 2 шт");
  expect(op(S, "prsLugF2")).toMatchObject({ ep: expect.objectContaining({ termArt: "НШВИ 0.2-0.5-8" }) });
});

it("a ferrule and a ring lug on one harness are two crimps, each after its own strip; no strip length in the reference — the form's", () => {
  const S0 = lugs(harness(DL));
  const S: GenState = { ...S0, tailTin: { enabled: false, strip: "4" }, tailLug: { ...S0.tailLug!, arts: { [R.w12t]: "НКИ 1.5-4", [R.b12t]: "нки 1.5-4" } } };
  expect(ops(S).filter((o) => /Lug/.test(String(o.opKey))).map((o) => o.opKey)).toEqual(["stripLugF", "prsLugF1", "stripLugL", "prsLugL1"]);
  expect(op(S, "stripLugL")).toMatchObject({ tutCount: 2, strip: { b: true, lenB: "4" } });
  expect(op(S, "prsLugL1")).toMatchObject({ templateId: "t-nki", ep: expect.objectContaining({ termArt: "НКИ 1.5-4" }) });
  expect((op(S, "prsLugL1")!.wires as unknown[]).length).toBe(2);
  const { warnings } = makeGen(DL, S).validate();
  expect(warnings).toEqual(expect.arrayContaining([
    "Наконечник «НКИ 1.5-4»: длины зачистки нет в БД — взята «Зачистка хвоста» 4 мм.",
    "Наконечника «НКИ 1.5-4» нет в составе — добавьте его в состав КБ."]));
  // Тип «НКИ» по сечению: 0,2 и 0,12 входят в 0,1–1,5.
  expect(makeGen(DL, lugs(harness(DL), "НКИ")).tailLugPlan_().every((r) => r.lug?.article === "НКИ 1.5-4")).toBe(true);
});

it("adds the lug's L+ / L− to the tail wire like a contact's, and «Длина реза по КД» cuts without them", () => {
  const len = (S: GenState, idx: number) => (makeGen(DL, S).buildConfig().wires as Array<{ length: number }>)[idx].length;
  const S = lugs(harness(DL));
  expect(len({ ...S, measureMode: "inner" }, R.r2t)).toBe(62);
  expect(len({ ...S, measureMode: "outer" }, R.r2t)).toBe(54);
  expect(len({ ...S, measureMode: "cut" }, R.r2t)).toBe(60);
  expect(len({ ...S, measureMode: "inner" }, R.w12t)).toBe(60);  // у широкой втулки припусков нет
  expect(len({ ...setTailMode(S, "tin"), measureMode: "inner" }, R.r2t)).toBe(60);
});

it("old forms open as before; the lug choice is saved with the form and survives the snapshot", () => {
  const old = harness(DL);
  expect(old.tailLug).toBeUndefined();
  expect(tailModeOf(old)).not.toBe("lug");
  expect(tailModeOf(setTailMode(old, "tin"))).toBe("tin");
  expect(setTailMode(old, "tin").tailLug).toBeUndefined();
  const S0 = lugs(old);
  const S: GenState = { ...S0, tailLug: { ...S0.tailLug!, arts: { [R.w12t]: "НКИ 1.5-4" } } };
  expect(tailModeOf(S)).toBe("lug");
  expect(setTailMode(S, "cap")).toMatchObject({ cap: { enabled: true }, tailTin: { enabled: false }, tailLug: { enabled: false, type: "НШВИ" } });
  const restored = restoreFromSnapshot(DL.components, emptyState(), genSnapshot(DL.components, S, {}, {})).S;
  expect(restored.tailLug).toEqual({ enabled: true, type: "НШВИ", arts: { [R.w12t]: "НКИ 1.5-4" } });
  expect(ops(restored).map((o) => o.opKey)).toEqual(ops(S).map((o) => o.opKey));
});

// ── Одна длина на операцию STRIP_WIRE (23.12) ──
const strips = (S: GenState, data: GenData = DL) => makeGen(data, S).getActiveOps().filter((o) => /^stripLug/.test(o.opKey)).map((o) => [o.opKey, o.label, o.strip!.lenA, o.strip!.lenB, o.tutCount]);
/** Справочник с другими длинами: «НШВИ 0.25-8» — `narrow`, «НШВИ 0.2-0.5-8» — `wide`. */
const lengths = (narrow: string, wide: string, more: typeof TER = []): GenData => ({ ...DL, lugRecords: lugRecordsOf([...TER.map((r) => ({ ...r, fields: { ...r.fields,
  ...(r.id === "n025" ? { terStrip: narrow } : r.id === "n-wide" ? { terStrip: wide } : {}) } })), ...more]) });

it("the range of the reference reaches the stripper as its larger number, and equal numbers are one operation however they are written", () => {
  const S = lugs(harness(DL)), one = (data: GenData) => strips(S, data);
  expect(one(lengths("5–6", "5 - 6"))).toEqual([["stripLugF", "Зачистка под наконечники НШВИ (6 мм) — 4 конц.", "", "6", 4]]);
  expect(one(lengths("8", "8.0"))).toEqual([["stripLugF", "Зачистка под наконечники НШВИ (8 мм) — 4 конц.", "", "8", 4]]);
  // Длина одна — операция одна и та же, что была: наконечники в ней не перечисляются.
  expect((makeGen(lengths("8", "8.0"), S).buildConfig().ops as Op[]).filter((o) => "lugArts" in o)).toEqual([]);
  expect(one(lengths("5–6", "7–8"))).toEqual([["stripLugF", "Зачистка под наконечники НШВИ 0.25-8 (6 мм) — 2 конц.", "", "6", 2], ["stripLugF2", "Зачистка под наконечники НШВИ 0.2-0.5-8 (8 мм) — 2 конц.", "", "8", 2]]);
  expect(makeGen(lengths("5–6", "7–8"), S).tailLugPlan_().map((r) => [r.strip, r.stripBase, r.stripFromDb])).toEqual([["6", "5–6", true], ["6", "5–6", true], ["8", "7–8", true], ["8", "7–8", true]]);
  expect(JSON.stringify(makeGen(lengths("5–6", "7–8"), S).buildConfig())).not.toMatch(/5–6|7–8/);
});

it("each length is stripped on the sides that have it; three lengths — three operations by growing length", () => {
  const S0 = lugs(harness(DL)), more = [lug("nshv", { terComponent: "НШВИ", terArticle: "НШВИ 0.2-12", mm2From: "0,2", mm2To: "0,2", terStrip: "12" })];
  const S: GenState = { ...S0, tails: [...S0.tails!, end(R.y2, 0, "A")], tailLug: { ...S0.tailLug!, arts: { [R.r2t]: "НШВИ 0.25-8", [R.y2]: "НШВИ 0.25-8", [R.k2t]: "НШВИ 0.2-12" } } };
  const free = { ...S, endpoints: S.endpoints.map((ep) => ({ ...ep, pins: { ...ep.pins, ...(ep.side === "A" ? { [R.y2]: "" } : {}) } })) };
  expect(strips(free, lengths("10", "9", more)).map((row) => row.filter((_x, i) => i !== 1))).toEqual([["stripLugF", "", "9", 2], ["stripLugF2", "10", "10", 2], ["stripLugF3", "", "12", 1]]);
});

it("a word instead of the length in the reference stops the card and says which lug to correct", () => {
  const data = lengths("по месту", "9"), check = makeGen(data, lugs(harness(data))).validate();
  expect([check.field, check.error]).toEqual(["Наконечник — НВ4 0,2 красный", "Наконечник «НШВИ 0.25-8»: длина зачистки в справочнике — «по месту», а не число. Исправьте её в строке наконечника."]);
});

it("two rows of one lug: neither is taken — chosen or picked by the section — and both are named", () => {
  const data = lengths("10", "9", [lug("twin", { terComponent: "НШВИ", terArticle: "НШВИ 0,25-8", mm2From: "0,2", mm2To: "0,2", terStrip: "7–8", terLPlus: "3" })]), named = "в справочнике несколько строк: «НШВИ 0,25-8», «НШВИ 0.25-8»";
  const auto = lugs(harness(data)), chosen: GenState = { ...auto, tailLug: { ...auto.tailLug!, arts: { [R.r2t]: "НШВИ 0.25-8", [R.k2t]: "ншви 0,25 - 8" } } };
  for (const S of [auto, chosen]) {
    expect(makeGen(data, S).tailLugPlan_().slice(0, 2).map((r) => [r.lug, r.problem])).toEqual([[null, named], [null, named]]);
    const check = makeGen(data, S).validate();
    expect([check.error, check.warnings.filter((text) => text.includes("несколько строк"))]).toEqual(["", ["красный", "черный"].map((colour) => `Свободные концы «НВ4 0,2 ${colour}»: ${named} — опрессовки не будет.`)]);
    expect(strips(S, data)).toEqual([["stripLugF", "Зачистка под наконечники НШВИ (9 мм) — 2 конц.", "", "9", 2]]);
  }
  // Лишняя строка — в архив: наконечник снова берётся, со своей длиной.
  const fixed = { ...data, lugRecords: data.lugRecords!.map((r) => (r.id === "twin" ? { ...r, archived: true } : r)) };
  expect(strips(auto, fixed)).toEqual(strips(auto));
  // Тип наконечника состава говорят и обе строки, если он у них один: концам не подбирается наконечник другого типа.
  const kit: GenData = { ...data, lugRecords: lugRecordsOf([...TER.filter((r) => r.id === "n025"), ...["НКИ 1.5-4", "НКИ 1,5-4"].map((terArticle, i) => lug(`nki${i}`, { terComponent: "НКИ", terArticle, mm2From: "0,1", mm2To: "1,5" }))]),
    components: [...DL.components, { id: "nki", type: "Терминал", name: "НКИ 1,5-4", art: "НКИ 1,5-4", qty: 4 }] };
  const gen = makeGen(kit, { ...auto, tailLug: { enabled: true, type: "" } });
  expect([gen.tailLugType_(), new Set(gen.tailLugPlan_().map((r) => r.problem))]).toEqual(["НКИ", new Set(["в справочнике несколько строк: «НКИ 1,5-4», «НКИ 1.5-4»"])]);
});

// ── Карты, собранные до разделения ──
/** Карта, какой её писал генератор до 23.12: одна зачистка на все длины наконечников вида, время к ней введено вручную. */
const typed = { tmpl: stripCard, tPrep: "77", tOp: "8", tMachine: "" };
const times = (config: Op | null | undefined) => ((config?.ops as Op[]) || []).filter((o) => /^stripLug/.test(String(o.opKey))).map((o) => [o.opKey, o.tPrep, o.tOp, (o.strip as Op).lenB]);

it("the time typed to the old single operation stays on every operation it became, and the length typed for a lug without its own stays too", () => {
  const data = lengths("10", ""), S0 = lugs(harness(data)), S: GenState = { ...S0, tailTin: { enabled: false, strip: "4" } };
  const old = { type: "stripCable", opKey: "stripLugF", label: "Зачистка под наконечники НШВИ (10 / 4 мм) — 4 конц.", tutCount: 4 } as OpSpec;
  const saved: GenState = { ...S, times: { stripLugF: { ...typed, fp: timeFingerprint(old, S.endpoints) } as never } };
  const refs = { templates: data.templates, op: [], ter: [...TER.map((r) => ({ ...r, fields: { ...r.fields, ...(r.id === "n-wide" ? { terStrip: "" } : {}) } })), ...DS.terRecords.map((r, i) => ({ id: `c${i}`, ter_kind: "contact", fields: { ...r.fields, terStep: r.step, terStrip: r.strip, terLPlus: r.lPlus } }))],
    coax: [], kab_coax: [], wire_dia: [], prov: [] };
  const bom = { index: "КБ1", name: "Кабельная сборка Жгут НВ4", run: "500", part_qty: "500", calc_ops: [], components: data.components } as unknown as RebuildItem["bom"];
  const built = (state: GenState) => runRebuild({ mode: "rebuild", refs, items: [{ key: "1", bom, document: { build_config: { ...makeGen(data, S).buildConfig(), gen_state: genSnapshot(data.components, state, {}, {}) }, operations: [] } }] }).items[0];
  const now = built(saved);
  expect([now.error, now.dropped, times(now.config)]).toEqual(["", [], [["stripLugF", "77", "8", "4"], ["stripLugF2", "77", "8", "10"]]]);
  // Отпечаток — уже новой операции: следующая пересборка ничего не меняет.
  const next = runRebuild({ mode: "rebuild", refs, items: [{ key: "1", bom, document: { build_config: now.config!, operations: [] } }] }).items[0];
  expect([next.dropped, next.config]).toEqual([[], now.config]);
  // Другая работа (наконечник сменили) — время снимается, как раньше.
  expect(built({ ...saved, times: { stripLugF: { ...typed, fp: timeFingerprint({ ...old, tutCount: 3 }, S.endpoints) } as never } }).dropped).toEqual(["«Зачистка под наконечники НШВИ 0.2-0.5-8 (4 мм) — 2 конц.»: изменились разъём, терминал или число — введённое время снято"]);
});

it("the same card without its saved form: the recipe gives back the typed time and the typed length", () => {
  const data = lengths("10", ""), S0 = lugs(harness(data)), S: GenState = { ...S0, tailTin: { enabled: false, strip: "4" } };
  const config = JSON.parse(JSON.stringify(formConfig(data, S))) as Op, list = config.ops as Op[], at = list.findIndex((o) => o.opKey === "stripLugF");
  list.splice(at, 2, { ...list[at], label: "Зачистка под наконечники НШВИ (10 / 4 мм) — 4 конц.", tutCount: 4, tPrep: "77", tOp: "8", strip: { a: false, lenA: "", b: true, lenB: "10 / 4" } });
  const back = stateFromConfig(data, config, { ms: Infinity })!;
  expect([back.S.tailTin?.strip, back.S.tailLug?.type, times(formConfig(data, back.S) as Op)]).toEqual(["4", "НШВИ", [["stripLugF", "77", "8", "4"], ["stripLugF2", "77", "8", "10"]]]);
  // Уже разделённая карта возвращается сама в себя: в названиях у неё артикулы, тип — из справочника.
  const split = JSON.parse(JSON.stringify(formConfig(data, back.S))) as Op, again = stateFromConfig(data, split, { ms: Infinity })!;
  expect([again.S.tailTin?.strip, again.S.tailLug?.type, (formConfig(data, again.S) as Op).ops]).toEqual(["4", "НШВИ", split.ops]);
});
