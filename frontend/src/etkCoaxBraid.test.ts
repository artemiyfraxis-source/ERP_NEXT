// @vitest-environment node
import { expect, it } from "vitest";
import { etkFigure, etkParams } from "./etkDraw";
import { etkShortSteps } from "./etkSheetModel";
import { etkStationNumbers } from "./etkStationData";

// G4 (17.12): коаксиал под пайку и оплётки на контакты — рисунки одного конца и ступени разделки слоями. Синтетика.
const wire = { name: "РК 50-2-11", art: "РК 50-2-11", qty: 6, length: 500 };
const cut = (strip: Record<string, unknown>) => ({ type: "cutWireStrip", code: "CUT_COAX+2strip", position: 1,
  fields: { wires: [wire], cutTolerance: "±5", strip } });
const COAX = { a: true, lenA: "", b: true, lenB: "", braidA: "", coreA: "3", braidB: "", coreB: "3" };

it("a coax cut draws its steps L1–L3 per end; a missing size is «нет в карте»", () => {
  const svg = etkFigure(cut(COAX));
  expect(svg).toContain('data-step="AL1"');
  expect(svg).toContain("L1 диэлектрик — 3 мм");
  expect(svg).toContain("L2 оплётка — нет в карте");
  expect(svg).toContain("L3 оболочка — нет в карте");
  expect(svg).toContain("Длина реза 500 мм ±5 мм");
  expect(svg).toContain('data-band="braid"');
});

it("a coax cut names the layers in steps and numbers: dielectric, not «жилы»", () => {
  const steps = etkShortSteps(cut(COAX)).steps.map((step) => step.text);
  expect(steps).toEqual(expect.arrayContaining(["Снять оболочку концов А и В: L3 нет в карте", "Снять оплётку концов А и В: L2 нет в карте",
    "Снять диэлектрик (открыть центральную жилу) концов А и В: L1 3 мм"]));
  expect(steps.some((text) => /жилы конца/.test(text))).toBe(false);
  const rows = etkStationNumbers(cut({ ...COAX, lenA: "15", lenB: "15", braidA: "8", braidB: "8" })).rows.map((row) => [row.what, row.where, row.value]);
  expect(rows).toEqual(expect.arrayContaining([["Оболочка (L3)", "А и В", "15 мм"], ["Оплётка (L2)", "А и В", "8 мм"], ["Диэлектрик (L1)", "А и В", "3 мм"]]));
  expect(etkParams(cut(COAX)).sides[0].items.map((item) => item[0])).toEqual(expect.arrayContaining(["Оболочка (L3)", "Оплётка (L2)", "Диэлектрик (L1)"]));
});

it("a jacketed cable without braid sizes keeps its old cut picture and steps", () => {
  const old = cut({ a: true, lenA: "20", b: true, lenB: "20", coreA: "3.5", coreB: "" });
  expect(etkFigure(old)).not.toContain("data-step=");
  expect(etkShortSteps(old).steps.map((step) => step.text)).toContain("Зачистить жилы конца А на 3,5 мм");
});

it("braids twisted to contacts: one end, × N, the contacts and an open method in red", () => {
  const twist = { type: "stripCable", code: "TWST_SHILED", opKey: "shieldA1", position: 5,
    fields: { shield: { note: "на контакты 1, 20, 21 (по 2 на контакт): не задано" } } };
  const svg = etkFigure(twist, 0, { config: { ops: [{ opKey: "shieldA1", tutCount: 6 }] } });
  expect(svg).toContain('data-band="braid-lead"');
  expect(svg).toContain("× 6");
  expect(svg).toContain("1, 20, 21");
  expect(svg).toContain('data-method="open"');
  const steps = etkShortSteps(twist).steps.map((step) => step.text);
  expect(steps).toEqual(["Распустить оплётку и скрутить её в вывод", "Выводы — на контакты 1, 20, 21 (по 2 на контакт); способ: не задано"]);
  // Экран многожильного кабеля «на контакт А1·20» — прежний текст и без рисунка конца.
  const multicore = { type: "stripCable", code: "TWST_SHILED", fields: { shield: { note: "скрутить в вывод, на контакт А1·20" } } };
  expect(etkFigure(multicore)).not.toContain("braid-lead");
  expect(etkShortSteps(multicore).composed).toBe(false);
});

it("soldering with braids to contacts draws the cup with the core and the braid lead; a set method is said", () => {
  const solder = (method: string) => ({ type: "solderConn", code: "SDR_DB", position: 7, connector: "DS1035-78M",
    fields: { shieldBundle: { contacts: "1, 20, 21", method } } });
  const open = etkFigure(solder(""));
  expect(open).toContain('data-cup="core"');
  expect(open).toContain('data-cup="braid"');
  expect(open).toContain('data-method="open"');
  expect(etkFigure(solder("свить в вывод и паять в чашку"))).toContain("свить в вывод и паять в чашку");
});

/** Подписи «L1–L3» на размерах и выносные линии: прямоугольник подписи не пересекает ни одну выносную. */
function overlaps(svg: string): string[] {
  const labels = [...svg.matchAll(/<text x="([\d.-]+)" y="([\d.-]+)" text-anchor="middle" font-size="12.5" font-weight="600"[^>]*>(L\d)<\/text>/g)]
    .map((m) => ({ x: Number(m[1]), y: Number(m[2]), text: m[3] }));
  const lines = [...svg.matchAll(/<line x1="([\d.-]+)" y1="([\d.-]+)" x2="([\d.-]+)" y2="([\d.-]+)" stroke="#55666b" stroke-width=".7" data-role="extension"\/>/g)]
    .map((m) => ({ x: Number(m[1]), y1: Math.min(Number(m[2]), Number(m[4])), y2: Math.max(Number(m[2]), Number(m[4])) }));
  expect(labels.length).toBeGreaterThan(0);
  return labels.flatMap((label) => lines.filter((line) => Math.abs(line.x - label.x) < 10 && line.y1 < label.y + 2 && line.y2 > label.y - 12)
    .map((line) => `${label.text}@${label.x} × выносная x=${line.x}`));
}

it("cut figure: step labels never cross an extension line, short or long sizes", () => {
  for (const sizes of [COAX, { ...COAX, lenA: "1", braidA: "1", coreA: "1", lenB: "1", braidB: "1", coreB: "1" },
    { ...COAX, lenA: "125,5", braidA: "118–120", coreA: "12,5–13", lenB: "200", braidB: "", coreB: "0,5" }]) {
    const svg = etkFigure(cut(sizes));
    expect(overlaps(svg)).toEqual([]);
  }
  const long = etkFigure(cut({ ...COAX, braidA: "118–120", coreA: "12,5–13" }));
  expect(long).toContain("А: L2 оплётка — 118–120 мм");
  expect(long).toContain("А: L1 диэлектрик — 12,5–13 мм");
});

it("hood parts put on: the parts on the cable, ends not yet soldered; without `housingOn` no figure here", async () => {
  const { etkDrawHousingOn } = await import("./etkDraw");
  const op = { type: "insTut", opKey: "insSleeves", position: 2 };
  const config = { ops: [{ opKey: "insSleeves", housingOn: [{ art: "DS1045-26PA1", end: "X1", side: "A" }, { art: "DS1045-26PA1", end: "X2", side: "B" }] }] };
  const svg = etkDrawHousingOn(op, { config });
  expect(svg.match(/data-hood=/g)).toHaveLength(2);
  expect(svg).toContain("на X1");
  expect(svg).toContain("концы X1, X2 ещё не распаяны");
  expect(etkDrawHousingOn(op, { config: { ops: [{ opKey: "insSleeves" }] } })).toBe("");
});

it("split hood assembly: two halves around the soldered connector, the tube ends at the hood; only with `hoodSplit`", async () => {
  const { etkDrawSplitHood } = await import("./etkDraw");
  const op = { type: "insHousing", opKey: "housingA1", connector_article: "DHS-26M", components: [{ art: "DHS-26M" }, { art: "Кожух К-26" }] };
  const svg = etkDrawSplitHood(op, { config: { ops: [{ opKey: "housingA1", hoodSplit: true, braidContacts: "1, 20" }] } });
  expect(svg.match(/data-part="hood-(?:upper|lower)"/g)).toHaveLength(2);
  expect(svg).toContain("Кожух К-26");
  expect(svg).toContain("кончается у кожуха");
  expect(svg).toContain("1, 20");
  expect(etkDrawSplitHood(op, { config: { ops: [{ opKey: "housingA1" }] } })).toBe("");
});
