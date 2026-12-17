/*
 * Паяльные разъёмы 2РМ / 2РМТ и детали корпуса по разъёмам (389К.3, G2, 17.12.2026). Только по правилам генератора 17.12.
 *
 * 2РМ / 2РМТ: узнаётся по названию из справочника ERP (строка состава с названием «из справочника»), иначе — по артикулу,
 * с замечанием «разъём распознан по артикулу — проверьте». Пайка — карта SDR_2RM, патрубок — INS_housing_2RM.
 * Детали корпуса (кожух, корпус, уплотнение входа скрученной трубкой) — строки состава у своего разъёма. Строка, что сама
 * стоит разъёмом у какого-нибудь конца (или в списке разъёмов состава), деталью корпуса не бывает. Сам генератор ставит
 * деталь, только когда она называет разъём или его серию, либо когда по виду (кожух D-Sub — к D-Sub) ей подходит ровно
 * один паяльный разъём; иначе спрашивает у разъёма. Уплотнение входа (трубка) сам не ставит никогда.
 */
import { normalizeArt_, parseDecimal_, type Comp, type Endpoint } from "./tcGenLogic";

/** Роль детали корпуса: деталь корпуса (кожух, корпус) — в «Монтаж корпуса»; уплотнение — своя операция INS_SEAL_TUBE. */
export type HousingRole = "housing" | "seal";
/** Деталь корпуса у разъёма: строка состава по артикулу (id `kit-N` сдвигается с составом). */
export type HousingPart = { art: string; role: HousingRole };
export const HOUSING_ROLES_: Array<[HousingRole, string]> = [["housing", "Деталь корпуса (кожух)"], ["seal", "Уплотнение входа скрученной трубкой"]];
export const SDR_2RM_CODE_ = "SDR_2RM";
export const HOUSING_2RM_CODE_ = "INS_housing_2RM";
export const SEAL_TUBE_CODE_ = "INS_SEAL_TUBE";

/** 2РМ, 2РМТ, Р2РМ… — кириллицей, с начала артикула или названия: «2РМТ42КПН50Г2В1В», «Р2РМ42БПН50Ш2В1». Латинское
 *  «2PM» внутри другого кода («XLR-2PM3») — не 2РМ. */
const RM_RE_ = /^\s*р?2\s*р\s*м\s*т?\s*\d/i;
/** В тексте названа серия 2РМ (в любом месте): «Патрубок к 2РМ18» — деталь к 2РМ, не сам разъём. */
const RM_ANY_RE_ = /(?:^|[^а-яёa-z\d])р?2\s*р\s*м\s*т?\s*\d/i;
/** Деталь, а не разъём: патрубок, кожух, гайка, зажим, корпус… к нему. */
const PART_WORD_RE_ = /патрубок|кожух|корпус|гайк|зажим|хомут|уплотн|крышк|housing|hood|clamp/i;
/** Разъём 2РМ / 2РМТ: `byBase` — узнан по названию из справочника ERP; false — только по артикулу (надо проверить). */
export function rmConn_(c: Comp | null | undefined): { byBase: boolean } | null {
  if (!c) return null;
  const title = c.title || "";
  if (PART_WORD_RE_.test(`${c.name || ""} ${title}`) && !RM_RE_.test(c.art || "")) return null;
  // Название — «Розетка 2РМТ18…»: серия может стоять после слова; артикул — с начала (не «XLR-2PM3»).
  if (c.titleRef && RM_ANY_RE_.test(title)) return { byBase: true };
  return RM_RE_.test(c.art || "") || [c.name, title].some((t) => RM_ANY_RE_.test(t || "")) ? { byBase: false } : null;
}

/** Вид разъёма для пары с деталью корпуса: «dsub» (D-Sub, DHS / DS103x — кожух DS104x), «rm» (2РМ / 2РМТ), «gx» (GX / LP). */
export type ConnKind = "dsub" | "rm" | "gx";
const KIND_RE_: Array<[ConnKind, RegExp]> = [
  ["dsub", /d[-\s]?sub|(?<![a-zа-яё])db[-\s]?\d|(?<![a-zа-яё])dh[rs]?[-\s]?\d|ds10\d\d/i], ["rm", RM_ANY_RE_], ["gx", /(?<![a-zа-яё])(?:gx|lp)[-\s]?\d/i],
];
export const connKind_ = (c: Comp) => KIND_RE_.find(([, re]) => re.test(`${c.art || ""} ${c.name || ""} ${c.title || ""}`))?.[0] || null;
/** Серия разъёма, которую называет деталь: артикул разъёма целиком или серия с размером («2РМТ18», «2РМ18»). */
function namesConn_(part: Comp, conn: Comp): boolean {
  const text = `${part.art || ""} ${part.name || ""} ${part.title || ""}`.toLowerCase().replace(/\s+/g, "");
  const art = (conn.art || conn.name || "").toLowerCase().replace(/\s+/g, "");
  if (art && text.includes(art)) return true;
  // 2РМ: серия с размером корпуса («2РМТ18» ↔ «2РМ18» — один размер).
  const rm = /р?2рмт?\d+/i.exec(art);
  if (!rm) return false;
  const size = rm[0].replace(/^р/, "").replace("рмт", "рм");
  return text.replace(/рмт/g, "рм").includes(size);
}

const artOf_ = (c: Comp) => c.art || c.name || "";
/** Строки состава — детали корпуса: тип или название «корпус», «кожух», «патрубок», «housing», «hood». `connIds` — строки,
 *  что стоят разъёмом у какого-нибудь конца или в списке разъёмов состава: они деталью корпуса не бывают. */
export const housingRows_ = (comps: Comp[], connIds: Set<string> = new Set()) => comps.filter((c) => /корпус|кожух|патрубок|housing|hood/i.test(`${c.type || ""} ${c.name || ""}`)
  && !/^соед/i.test(c.type || "") && !connIds.has(c.id));
const byArt_ = (comps: Comp[], art: string) => {
  const key = normalizeArt_(art);
  return key ? comps.find((c) => normalizeArt_(artOf_(c)) === key) || null : null;
};

/** Почему деталь корпуса поставлена к разъёму сама: «называет разъём» / «по виду: …» (строкой «Проверки»). */
export type AutoPair = { part: Comp; why: string };
/** Деталь корпуса, которую генератор ставит сам: деталь называет разъём или его серию (из паяльных — ровно один такой);
 *  иначе по виду — ровно один паяльный разъём того же вида (кожух D-Sub — к D-Sub). Число на изделие не в счёт: ×1 к ×1 —
 *  почти всегда случайность. Ключ — id строки разъёма. `connIds` — строки-разъёмы (деталью не бывают). */
export function autoHousingPairs_(comps: Comp[], solderConnRows: Comp[], connIds: Set<string> = new Set(solderConnRows.map((c) => c.id))): Map<string, AutoPair[]> {
  const out = new Map<string, AutoPair[]>();
  const put = (conn: Comp, pair: AutoPair) => out.set(conn.id, [...(out.get(conn.id) || []), pair]);
  housingRows_(comps, connIds).forEach((row) => {
    const named = solderConnRows.filter((c) => namesConn_(row, c));
    if (named.length === 1) { put(named[0], { part: row, why: `называет разъём ${artOf_(named[0])}` }); return; }
    if (named.length > 1) return;
    const kind = connKind_(row);
    const same = kind ? solderConnRows.filter((c) => connKind_(c) === kind) : [];
    if (same.length === 1) put(same[0], { part: row, why: `по виду: ${KIND_WORD_[kind!]} — единственный такой паяльный разъём` });
  });
  return out;
}
const KIND_WORD_: Record<ConnKind, string> = { dsub: "D-Sub", rm: "2РМ / 2РМТ", gx: "GX / LP" };
/** Строки «корпус», которые генератор сам не поставил ни к одному разъёму и которых нет ни у одного разъёма. */
export function ambiguousHousingRows_(comps: Comp[], solderConnRows: Comp[], chosen: Set<string>, connIds?: Set<string>): Comp[] {
  const auto = new Set([...autoHousingPairs_(comps, solderConnRows, connIds).values()].flat().map((p) => p.part.id));
  return housingRows_(comps, connIds).filter((c) => !auto.has(c.id) && !chosen.has(normalizeArt_(artOf_(c))));
}

/** Детали корпуса разъёма: свои (выбраны технологом, `[]` — нет деталей), иначе — пара по составу. Строка-разъём
 *  деталью не бывает и среди своих (`blocked` — выбрана, но это разъём). */
export function housingPartsOf_(ep: Endpoint, comps: Comp[], solderConnRows: Comp[], connIds: Set<string> = new Set(solderConnRows.map((c) => c.id))): Array<HousingPart & { comp: Comp | null; auto: boolean; why?: string; blocked?: boolean }> {
  if (ep.housingParts) return ep.housingParts.map((part) => {
    const comp = byArt_(comps, part.art);
    return { ...part, comp: comp && connIds.has(comp.id) ? null : comp, auto: false, ...(comp && connIds.has(comp.id) ? { blocked: true } : {}) };
  });
  return (autoHousingPairs_(comps, solderConnRows, connIds).get(ep.connId) || []).map(({ part, why }) => ({ art: artOf_(part), role: "housing" as const, comp: part, auto: true, why }));
}

/** Деталь на один корпус: строка состава поровну на разъёмы, что её берут (0,25 трубки на один X9; DS1045 × 2 — по 1). */
export function housingPartRow_(comp: Comp, holders: number): { art: string; name: string; qty: number; unit: string } {
  const qty = parseDecimal_(comp.qty) || 0;
  return { art: artOf_(comp), name: comp.name || artOf_(comp), qty: holders > 0 ? Math.round((qty / holders) * 10000) / 10000 : qty, unit: comp.unit || "" };
}
