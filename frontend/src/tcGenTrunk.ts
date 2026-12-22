/*
 * Ствол «Сложной сборки» и нитяной бандаж (389К.3, G1, 17.12.2026).
 *
 * Слой «Оплётка, рукав» формы режется отрезками на ветви разъёмов стороны А. Общая трубка поверх всех ветвей (ТВ-40 Ø15
 * 1200 мм поверх четырёх жгутов) — тот же слой с «Где: на ствол»: один отрезок длины по чертежу, режется целиком вместе с
 * отрезками ветвей (одна резка рукавов) и надевается в изделии, после трубок ветвей, до монтажа разъёмов стороны В.
 * «Нитяной бандаж» (ГОСТ 23586-96, карта INS_LACE) — места, где (по умолчанию оба конца трубки ствола), расстояние от
 * торца, нить — строка состава целиком (нормы расхода нет), по желанию ТУТ поверх бандажа (поле `cover`: режется с трубками,
 * надевает, надвигает на бандаж и усаживает лист бандажа — сборщик ЭТК добавляет эти шаги по полю; карты усадки HEAT_* говорят
 * о паяном соединении, не о бандаже). Всё — только по правилам генератора 17.12 (`genRules`).
 */
import { normalizeArt_, parseDecimal_, type Comp, type OpSpec, type SleeveKind, type WrapSlot } from "./tcGenLogic";

/** Где бандаж: оба конца трубки ствола (по умолчанию: КД не указывает места — Q8, решение 17.12), один конец, по чертежу. */
export type LaceEnd = "both" | "one" | "kd" | "sideA" | "sideB";
/** «Нитяной бандаж» формы. Нить и ТУТ поверх — артикулом строки состава (id строки `kit-N` позиционный и сдвигается с
 *  составом): пусто у нити — первая строка «Нитки» состава, пусто у ТУТ — без трубки поверх. `places` пусто — по `end`
 *  (оба конца — 2, один — 1), `tutLen` пусто — строка ТУТ в метрах поровну на места. Нет поля — бандажа нет. */
export type LaceState = { on: boolean; places: string; end: LaceEnd; dist: string; thread: string; tut: string; tutLen: string };

export const LACE_CODE_ = "INS_LACE";
/** Карта монтажа длинной трубки (правила 4): время от длины трубки по строке БД.ОП. */
export const TUT_LONG_CODE_ = "INS_TUT_long";
/** Длина трубки пригодна для времени от длины: одно число больше нуля («1400», «1,4»), не «1400-1500» и не пусто — сервер читает так же. */
export const lengthUsable_ = (len: string) => /^\d+(?:[.,]\d+)?$/.test(len.trim()) && parseFloat(len.trim().replace(",", ".")) > 0;
/** Длинная карта без пригодной длины — время «не задано» (считать не от чего), не плоские 25 с. */
export const longNoNorm_ = (card: string, len: string): { noNorm?: true } => (card === TUT_LONG_CODE_ && !lengthUsable_(len) ? { noNorm: true } : {});
/** Выбор «Где бандаж» на форме; `endB` — буква стороны В по правилам карты («Б» — правила 7). */
export const laceEnds_ = (endB = "В"): Array<[LaceEnd, string]> => [["both", "Оба конца трубки ствола"], ["one", "Один конец трубки ствола"], ["sideA", "Конец трубки со стороны А"], ["sideB", `Конец трубки со стороны ${endB}`], ["kd", "По чертежу"]];
/** Бандаж по умолчанию (владелец/заказчик не указал места): оба конца трубки ствола, без ТУТ поверх. */
export const laceDefault_ = (): LaceState => ({ on: true, places: "", end: "both", dist: "", thread: "", tut: "", tutLen: "" });

/** Слой «на ствол»: рукав (оплётка, трубка ПВХ, гофра) с «Где: на ствол». Лента так не режется — у неё «весь ствол» и так. */
export const isTrunkSlot_ = (slot: Pick<WrapSlot, "kind" | "where">) => slot.kind === "braid" && slot.where === "trunk";

const THREAD_RE_ = /(?<![а-яё])нит(?:к|ь|и)|thread|капрон\w*\s+нит/i;
const SHRINK_RE_ = /термоусад|(?<![а-яёa-z])(?:тут|ттк)(?![а-яёa-z])/i;
const text_ = (c: Comp) => `${c.type || ""} ${c.name || ""} ${c.art || ""} ${c.title || ""}`;
const artOf_ = (c: Comp) => c.art || c.name || "";
const qty_ = (c: Comp) => parseDecimal_(c.qty) || 0;
const byArt_ = (comps: Comp[], art: string) => {
  const key = normalizeArt_(art);
  return key ? comps.find((c) => normalizeArt_(artOf_(c)) === key) || null : null;
};

/** Строки «Нитки» состава. */
export const threadRows_ = (comps: Comp[]) => comps.filter((c) => THREAD_RE_.test(text_(c)) && !/провод|кабель|wire|cable/i.test(c.type || ""));
/** Термоусадочные трубки состава — кандидаты «ТУТ поверх бандажа». */
export const laceTutRows_ = (comps: Comp[]) => comps.filter((c) => SHRINK_RE_.test(text_(c)));

/** Нить бандажа: выбранная строка; не выбрана — первая «Нитки» состава. `gone` — выбранной строки в составе больше нет. */
export function laceThread_(comps: Comp[], lace: LaceState): { comp: Comp | null; gone: boolean } {
  if (lace.thread.trim()) {
    const comp = byArt_(comps, lace.thread);
    return { comp, gone: !comp };
  }
  return { comp: threadRows_(comps)[0] || null, gone: false };
}
/** ТУТ поверх бандажа: null — без трубки; `gone` — выбранной строки нет в составе. */
export function laceTut_(comps: Comp[], lace: LaceState): { comp: Comp | null; gone: boolean } {
  if (!lace.tut.trim()) return { comp: null, gone: false };
  const comp = byArt_(comps, lace.tut);
  return { comp, gone: !comp };
}
/** Мест бандажа: своё число; нет — по «Где» (оба конца — 2, один — 1, по чертежу — 0: нужно число). */
export function lacePlaces_(lace: LaceState): number {
  const own = parseInt(lace.places, 10);
  if (own > 0) return own;
  return lace.end === "both" ? 2 : lace.end === "kd" ? 0 : 1;
}
/** Длина отрезка ТУТ поверх бандажа, мм: своя; нет — остаток строки состава в метрах (за вычетом `usedMm` — отрезков той же
 *  трубки в других операциях изделия) поровну на места («0,1 м» на 2 места — 50). Остатка нет — "" (форма спросит длину). */
export function laceTutLen_(lace: LaceState, tut: Comp | null, places: number, usedMm = 0): string {
  const own = lace.tutLen.trim().replace(",", ".");
  if (own) return own;
  if (!tut || places <= 0 || !/^\s*м\.?\s*$/i.test(tut.unit || "")) return "";
  const mm = Math.round((qty_(tut) * 1000 - usedMm) / places);
  return mm > 0 ? String(mm) : "";
}

/** Рукав на ствол, как его надевает изделие: материал, длина по чертежу, вид. */
export type TrunkSleeve = { comp: Comp; len: string; kind: SleeveKind; gapA?: string; gapB?: string };
/** Слова рукава для подписи (из tcGenLogic: sleeveWord_ / sleeveArt_), чтобы подписи ствола и ветвей совпадали. */
export type SleeveWords = { on: (kind: SleeveKind, art: string) => string; art: (kind: SleeveKind, art: string) => string; onCard: (kind: SleeveKind) => string };

const mm_ = (len: string) => (len ? `${len.replace(".", ",")} мм` : "? мм");

/** Где бандаж — словами листа ЭТК (`end` операции lace); `endB` — буква стороны В («Б» — правила 7). */
export function laceEndText_(lace: LaceState, trunks: TrunkSleeve[], words: SleeveWords, sides?: { A: string; B: string }, endB = "В"): string {
  if (lace.end === "kd" || !trunks.length) return "по чертежу";
  const tube = trunks.map((t) => words.art(t.kind, artOf_(t.comp))).join(", ");
  if (lace.end === "sideA" || lace.end === "sideB") {
    const side = lace.end === "sideA" ? "А" : endB, list = sides?.[lace.end === "sideA" ? "A" : "B"] || "";
    return `конец трубки ${tube} на стволе со стороны ${side}${list ? ` (${list})` : ""}`;
  }
  return `${lace.end === "both" ? "оба конца" : "один конец"} трубки ${tube} на стволе`;
}

/** Правила 5 (G5): стороны для слов листа и «расстояние — нет в карте» вместо «по чертежу». */
export type TrunkSheet = { sides: { A: string; B: string } };

/** Операции изделия: надеть рукава ствола → бандаж (с ТУТ поверх и её усадкой, если задана). Ставятся после трубок изделия,
 *  до монтажа разъёмов стороны В (ветви стороны А уже собраны в свои ПФ со своими трубками). */
export function trunkOps_(trunks: TrunkSleeve[], lace: LaceState | null, comps: Comp[], words: SleeveWords, coverUsedMm = 0, sheet: TrunkSheet | null = null, endB = "В"): OpSpec[] {
  const out: OpSpec[] = trunks.map((t, i) => ({
    // Норма INS_TUT — на короткий отрезок на проводе, не на трубку по всему стволу: время не берётся, его ставит технолог.
    // INS_TUT_long (правила 4) считает время от длины трубки сама.
    type: "insWrap", opKey: `trunk${i ? i + 1 : ""}`, tmplHint: words.onCard(t.kind), cat: "Монтаж", wrapKind: t.kind, wrapCut: true, ...(words.onCard(t.kind) === TUT_LONG_CODE_ ? longNoNorm_(TUT_LONG_CODE_, t.len) : { noNorm: true }),
    wrapArt: artOf_(t.comp), wrapName: t.comp.name || artOf_(t.comp), wrapLen: t.len, branch: "ствол",
    ...(parseDecimal_(t.gapA || "") > 0 || parseDecimal_(t.gapB || "") > 0 ? { trunkGap: { A: (t.gapA || "").trim(), B: (t.gapB || "").trim() } } : {}),
    label: `Надеть ${words.on(t.kind, artOf_(t.comp))} на ствол — ${words.art(t.kind, artOf_(t.comp))}, ${mm_(t.len)}`,
  }));
  if (!lace?.on) return out;
  const places = lacePlaces_(lace);
  const thread = laceThread_(comps, lace).comp;
  const tut = laceTut_(comps, lace).comp;
  const end = laceEndText_(lace, trunks, words, sheet?.sides, endB);
  const dist = parseDecimal_(lace.dist) > 0 ? String(parseDecimal_(lace.dist)) : "";
  out.push({
    type: "lace", opKey: "lace", tmplHint: LACE_CODE_, cat: "Монтаж", places: Math.max(1, places), laceEnd: end,
    ...(dist ? { distanceMm: dist } : sheet ? { laceNoDistance: true } : {}),
    ...(thread ? { material: { art: artOf_(thread), name: thread.name || artOf_(thread), qty: qty_(thread), unit: thread.unit || "" } } : {}),
    // ТУТ поверх бандажа (контракт сборщика, G1): её шаги на листе бандажа — только по этому полю.
    ...(tut ? { cover: { art: artOf_(tut), name: tut.name || artOf_(tut), lengthMm: laceTutLen_(lace, tut, places, coverUsedMm) } } : {}),
    label: `Нитяной бандаж — ${places || "?"} ${places === 1 ? "место" : places > 1 && places < 5 ? "места" : "мест"}: ${end}${dist ? `, ${dist.replace(".", ",")} мм от торца` : sheet ? ", расстояние от торца — нет в карте" : ""}${tut ? (sheet ? `, поверх бандажа — ${artOf_(tut)}` : `, поверх ${artOf_(tut)}`) : ""}`,
  });
  return out;
}

/** Отрезки ТУТ поверх бандажа — в «Резку трубок» (идут в изделие). */
export function laceTutPieces_(lace: LaceState | null, comps: Comp[], usedMm = 0): Array<{ art: string; name: string; len: string; count: number }> {
  if (!lace?.on) return [];
  const tut = laceTut_(comps, lace).comp;
  const places = lacePlaces_(lace);
  if (!tut || places <= 0) return [];
  return [{ art: artOf_(tut), name: tut.name || artOf_(tut), len: laceTutLen_(lace, tut, places, usedMm), count: places }];
}
/** Что не даёт собрать бандаж (ошибка, не предупреждение): ТУТ поверх без числа мест — её не отрезать. */
export function laceProblem_(lace: LaceState | null, comps: Comp[]): string {
  if (!lace?.on) return "";
  if (laceTut_(comps, lace).comp && lacePlaces_(lace) <= 0) return "Нитяной бандаж: укажите число мест — без него ТУТ поверх бандажа не отрезать.";
  return "";
}

/** Что мешает стволу и бандажу дать верную карту — предупреждения «Проверки» (принимаются с причиной). */
export function trunkWarnings_(trunks: TrunkSleeve[], lace: LaceState | null, comps: Comp[], hasCard: (code: string) => boolean, words: SleeveWords, coverUsedMm = 0, sheet = false): string[] {
  const out: string[] = [];
  trunks.filter((t) => !(parseDecimal_(t.len) > 0)).forEach((t) => out.push(`Рукав на ствол ${words.art(t.kind, artOf_(t.comp))}: не задана длина по чертежу — укажите её в слое.`));
  if (!lace?.on) return out;
  const thread = laceThread_(comps, lace);
  if (thread.gone) out.push(`Нитяной бандаж: выбранной нити «${lace.thread}» нет в составе — выберите строку ниток.`);
  else if (!thread.comp) out.push("Нитяной бандаж: в составе нет ниток — добавьте строку «Нитки» в состав, иначе в комплект нить не попадёт.");
  else if (!(qty_(thread.comp) > 0)) out.push(`Нитяной бандаж: у строки «${artOf_(thread.comp)}» не задано количество — нить берётся из состава.`);
  if (lace.end !== "kd" && !trunks.length) out.push("Нитяной бандаж на концах трубки ствола, а рукава «на ствол» нет — выберите у слоя «Где: на ствол» или «По чертежу».");
  if (lacePlaces_(lace) <= 0) out.push("Нитяной бандаж: укажите число мест.");
  if (!(parseDecimal_(lace.dist) > 0)) out.push(`Нитяной бандаж: расстояние бандажа от торца не задано — на листе будет «${sheet ? "нет в карте" : "по чертежу"}».`);
  const tut = laceTut_(comps, lace);
  if (tut.gone) out.push(`Нитяной бандаж: выбранной ТУТ «${lace.tut}» нет в составе — выберите трубку или «без трубки».`);
  else if (tut.comp && !laceTutLen_(lace, tut.comp, lacePlaces_(lace), coverUsedMm)) out.push(coverUsedMm > 0
    ? `Нитяной бандаж: длина ТУТ поверх бандажа (${artOf_(tut.comp)}) не задана, а строка состава уже занята другими операциями (${Math.round(coverUsedMm)} мм на изделие) — укажите длину.`
    : `Нитяной бандаж: длина ТУТ поверх бандажа (${artOf_(tut.comp)}) не задана — укажите её.`);
  if (!hasCard(LACE_CODE_)) out.push(`Нет карты ${LACE_CODE_} «Нитяной бандаж» в библиотеке шаблонов — бандаж не попадёт в ЭТК.`);
  return out;
}
