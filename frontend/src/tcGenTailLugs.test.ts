// @vitest-environment node
import { expect, it } from "vitest";
import { genSnapshot, restoreFromSnapshot } from "./genBuildState";
import { formConfig, stateFromConfig } from "./genConfigRestore";
import { emptyState, makeGen, setTailMode, tailModeOf, type GenData, type GenState, type OpSpec } from "./tcGenLogic";
import { lugCrimpOf, lugRecordsOf, lugTypes } from "./tcGenLugs";
import { runRebuild, timeFingerprint, type RebuildItem } from "./tcGenRebuild";
import { DS, end, harness, R, TEMPLATES } from "./tcGenRealHarness.fixture";
import { lugCrimpsTooEarly } from "./test/lugOrder";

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

it("a hand card chosen for the strip: a person works by the range of the reference — one operation with every length as the reference writes it; STRIP_WIRE — a number each", () => {
  const S = lugs(harness(DL)), data: GenData = { ...lengths("5–6", "7–8"), templates: [...DL.templates, { id: "t-hand", title: "STRIP_CABLE | Разделка", category: "Разделка" }] };
  const picked = (key: string, id: string): GenState => ({ ...S, selectedTemplates: { ...S.selectedTemplates, [key]: id }, manualTemplates: [...S.manualTemplates, key] });
  const both = [["stripLugF", "Зачистка под наконечники НШВИ (6 мм) — 2 конц.", "6"], ["stripLugF2", "Зачистка под наконечники НШВИ (8 мм) — 2 конц.", "8"]];
  const short = (form: GenState) => strips(form, data).map(([key, label, , len]) => [key, String(label).replace(/НШВИ [\d.-]+/, "НШВИ"), len]);
  expect([short(S), short(picked("stripLugF", stripCard))]).toEqual([both, both]);
  const hand = picked("stripLugF", "t-hand");
  expect(strips(hand, data)).toEqual([["stripLugF", "Зачистка под наконечники НШВИ (5–6 / 7–8 мм) — 4 конц.", "", "5–6 / 7–8", 4]]);
  expect([makeGen(data, hand).getActiveOps().find((o) => o.opKey === "stripLugF")!.lugArts, makeGen(data, hand).validate().error, makeGen(data, hand).tailLugPlan_().map((r) => [r.byHand, r.stripBase])[0]]).toEqual([undefined, "", [true, "5–6"]]);
  // Ручная карта только у второй длины: диапазон — у неё.
  expect(short(picked("stripLugF2", "t-hand"))).toEqual([both[0], ["stripLugF2", "Зачистка под наконечники НШВИ (7–8 мм) — 2 конц.", "7–8"]]);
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

// ── Несколько строк одного наконечника — на разные сечения ──
const bySection = (id: string, from: string, to: string, terStrip: string, terLPlus = "") => lug(id, { terComponent: "НШВИ", terArticle: "НШВИ X-8", mm2From: from, mm2To: to, terStrip, terLPlus });
const X8 = (...rows: typeof TER): GenData => ({ ...DL, lugRecords: lugRecordsOf(rows) });
/** «НШВИ X-8» выбран всем четырём хвостам: 0,2 мм² (красный, чёрный) и 0,12 (белый, синий). */
const everywhere = (data: GenData): GenState => { const S = lugs(harness(data)); return { ...S, tailLug: { ...S.tailLug!, arts: Object.fromEntries([R.r2t, R.k2t, R.w12t, R.b12t].map((idx) => [idx, "НШВИ X-8"])) } }; };

it("rows of one lug for different sections: every wire is stripped by its own row — two strips, each named by the section; the crimp and the allowance are those of the lug, as before", () => {
  const data = X8(bySection("thin", "0,1", "0,14", "7", "1"), bySection("thick", "0,2", "0,25", "10", "3"));
  const lengthsOf = (S: GenState) => { const wires = makeGen(data, { ...S, measureMode: "inner" }).buildConfig().wires as Array<{ length: number }>; return [wires[R.r2t].length, wires[R.w12t].length]; };
  const crimps = (S: GenState) => makeGen(data, S).getActiveOps().filter((o) => /^prsLug/.test(o.opKey)).map((o) => [o.opKey, o.label]);
  // Наконечник выбран — он один, первая строка; подобран по сечению — у каждого провода своя.
  const chosen = everywhere(data), auto = lugs(harness(data)), crimp = (key: string, n: number) => [key, `Опрессовка втулочных наконечников НШВИ X-8 — ${n} шт`];
  for (const [S, own, ops, long] of [[chosen, ["thin", "thin", "thin", "thin"], [crimp("prsLugF1", 4)], [61, 61]], [auto, ["thick", "thick", "thin", "thin"], [crimp("prsLugF1", 2), crimp("prsLugF2", 2)], [63, 61]]] as const) {
    expect(makeGen(data, S).tailLugPlan_().map((r) => [r.idx, r.lug?.id, r.strip, r.stripRow?.id, r.open])).toEqual([[R.r2t, own[0], "10", "thick", ""], [R.k2t, own[1], "10", "thick", ""], [R.w12t, own[2], "7", "thin", ""], [R.b12t, own[3], "7", "thin", ""]]);
    expect(strips(S, data)).toEqual([["stripLugF", "Зачистка под наконечники НШВИ X-8 (0,1–0,14 мм²) (7 мм) — 2 конц.", "", "7", 2], ["stripLugF2", "Зачистка под наконечники НШВИ X-8 (0,2–0,25 мм²) (10 мм) — 2 конц.", "", "10", 2]]);
    expect([crimps(S), lengthsOf(S), makeGen(data, S).validate().error]).toEqual([ops, long, ""]);
  }
  // Один наконечник на обе длины не обжать раньше любой из двух зачисток.
  const rest = opKeys(chosen, data).filter((key) => !/Lug/.test(key));
  expect(opKeys({ ...chosen, opOrder: [...rest, "stripLugF2", "prsLugF1", "stripLugF"] }, data)).toEqual([...rest, "stripLugF2", "stripLugF", "prsLugF1"]);
});

it("the section names no single row of the lug: the plan says why and «Проверить» stops; rows that agree are taken", () => {
  const both = X8(bySection("a", "0,1", "0,25", "7"), bySection("b", "0,2", "0,5", "10")), S = everywhere(both), plan = makeGen(both, S).tailLugPlan_();
  const why = "в БД.ТЕР несколько строк «НШВИ X-8» (0,1–0,25 мм² — 7 мм; 0,2–0,5 мм² — 10 мм), и какая из них для провода «НВ4 0,2 красный», по сечению не определить";
  expect(plan.map((r) => [r.strip, r.stripFromDb, r.open && r.open.slice(0, 20)])).toEqual([["", false, "в БД.ТЕР несколько с"], ["", false, "в БД.ТЕР несколько с"], ["7", true, ""], ["7", true, ""]]);
  expect(strips(S, both)[0].slice(1, 4)).toEqual(["Зачистка под наконечники НШВИ X-8 (? мм) — 2 конц.", "", ""]);
  const check = makeGen(both, S).validate();
  expect([plan[0].open, check.field, check.error]).toEqual([why, "Наконечник — НВ4 0,2 красный", `Длина зачистки наконечника: ${why}. Выберите другой наконечник — или поправьте сечения строк в базе, лишнюю уберите в архив и обновите страницу.`]);
  // Лишняя строка — в архиве: выбирать не из чего.
  const fixed = { ...both, lugRecords: both.lugRecords!.map((r) => (r.id === "b" ? { ...r, archived: true } : r)) };
  expect([makeGen(fixed, S).validate().error, strips(S, fixed).map((row) => row[3])]).toEqual(["", ["7"]]);
  // Длина у обеих строк одна — выбирать нечего.
  const same = X8(bySection("a", "0,1", "0,25", "5–6"), bySection("b", "0,2", "0,5", "6"));
  expect([makeGen(same, everywhere(same)).validate().error, strips(everywhere(same), same).map((row) => row[3])]).toEqual(["", ["6"]]);
});

// ── Порядок операций, который технолог сохранил сам ──
const opKeys = (S: GenState, data: GenData = DL) => makeGen(data, S).getActiveOps().map((o) => o.opKey);

it("an order saved while one strip served every lug: the strip split from it goes right after it, before the crimp of its length", () => {
  // «НШВИ 0.25-8» (prsLugF1) — 10 мм, это stripLugF2: в сохранённом порядке её ещё нет.
  const S = lugs(harness(DL)), auto = opKeys(S), rest = auto.filter((key) => !/Lug/.test(key) && key !== "cutWire");
  const saved = ["cutWire", "stripLugF", "prsLugF1", "prsLugF2", ...rest];
  expect(opKeys({ ...S, opOrder: saved })).toEqual(["cutWire", "stripLugF", "stripLugF2", "prsLugF1", "prsLugF2", ...rest]);
  // Тот же порядок уходит в сборку и на лист: операции — по нему, номера ПФ — тоже.
  expect(ops({ ...S, opOrder: saved }).map((o) => o.opKey)).toEqual(["cutWire", "stripLugF", "stripLugF2", "prsLugF1", "prsLugF2", ...rest]);
});

it("an order with both strips in it is kept as saved while every lug is crimped after its own strip; a lug that came to need the later one waits for it", () => {
  const S = lugs(harness(DL)), rest = opKeys(S).filter((key) => !/Lug/.test(key)), order = [...rest, "stripLugF2", "prsLugF1", "stripLugF", "prsLugF2"];
  expect(opKeys({ ...S, opOrder: order })).toEqual(order);
  // Длины наконечников в справочнике поменялись местами: prsLugF1 теперь нужна stripLugF.
  const turned = lengths("9", "10");
  expect(opKeys({ ...lugs(harness(turned)), opOrder: order }, turned)).toEqual([...rest, "stripLugF2", "stripLugF", "prsLugF1", "prsLugF2"]);
});

it("no crimp of a lug stands before the strip of its length, whatever order a card was saved with", () => {
  // Постоянный ряд «случайных» чисел: порядок каждый раз тот же.
  let seed = 20261223;
  const random = () => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed / 2147483648; };
  const shuffled = (list: string[]) => list.map((key) => [random(), key] as const).sort((a, b) => a[0] - b[0]).map(([, key]) => key);
  const wide = lug("nshv", { terComponent: "НШВИ", terArticle: "НШВИ 0.2-12", mm2From: "0,2", mm2To: "0,2", terStrip: "12" });
  const chosen = (arts: Record<string, string>) => (D: GenData): GenState => { const S = lugs(harness(D)); return { ...S, tailLug: { ...S.tailLug!, arts } }; };
  const forms: Array<[GenData, (D: GenData) => GenState]> = [[DL, (D) => lugs(harness(D))], [lengths("8", "8,0"), (D) => lugs(harness(D))], [lengths("5–6", "7–8", [wide]), chosen({ [R.k2t]: "НШВИ 0.2-12" })], [lengths("10", "9"), chosen({ [R.w12t]: "НКИ 1.5-4" })]];
  for (const [data, make] of forms) {
    const S = make(data), auto = opKeys(S, data);
    expect(lugCrimpsTooEarly(makeGen(data, S))).toEqual([]);
    for (let i = 0; i < 60; i++) {
      // Порядок сохранён с частью нынешних операций: остальных тогда не было.
      const opOrder = shuffled(auto).filter(() => i % 2 || random() > 0.3), gen = makeGen(data, { ...S, opOrder });
      expect([opOrder.join(), lugCrimpsTooEarly(gen), [...opKeys({ ...S, opOrder }, data)].sort()]).toEqual([opOrder.join(), [], [...auto].sort()]);
    }
  }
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
