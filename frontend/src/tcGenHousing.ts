/*
 * Паяльные разъёмы 2РМ / 2РМТ и детали корпуса по разъёмам (389К.3, G2, 17.12.2026). Только по правилам генератора 17.12.
 *
 * 2РМ / 2РМТ: узнаётся по названию из справочника ERP (строка состава с названием «из справочника»), иначе — по артикулу,
 * с замечанием «разъём распознан по артикулу — проверьте». Пайка — карта SDR_2RM, патрубок — INS_housing_2RM.
 * Детали корпуса (кожух, корпус, уплотнение входа скрученной трубкой) — строки состава у своего разъёма. Сам генератор
 * ставит деталь только когда пара однозначна: строку «корпус» с тем же числом на изделие, что у одной строки разъёмов;
 * иначе спрашивает у разъёма. Уплотнение входа (трубка) сам не ставит никогда.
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

/** 2РМ, 2РМТ, Р2РМ… (кириллица и латиница), за серией — цифры размера корпуса. */
const RM_RE_ = /(?:^|[^а-яёa-z\d])р?2\s*[рp]\s*[мm]\s*[тt]?\s*\d/i;
/** Разъём 2РМ / 2РМТ: `byBase` — узнан по названию из справочника ERP; false — только по артикулу (надо проверить). */
export function rmConn_(c: Comp | null | undefined): { byBase: boolean } | null {
  if (!c) return null;
  if (c.titleRef && RM_RE_.test(c.title || "")) return { byBase: true };
  return RM_RE_.test(`${c.art || ""} ${c.name || ""} ${c.title || ""}`) ? { byBase: false } : null;
}

const artOf_ = (c: Comp) => c.art || c.name || "";
/** Строки состава — детали корпуса: тип или название «корпус», «кожух», «патрубок», «housing», «hood». */
export const housingRows_ = (comps: Comp[]) => comps.filter((c) => /корпус|кожух|патрубок|housing|hood/i.test(`${c.type || ""} ${c.name || ""}`)
  && !/^соед/i.test(c.type || ""));
const byArt_ = (comps: Comp[], art: string) => {
  const key = normalizeArt_(art);
  return key ? comps.find((c) => normalizeArt_(artOf_(c)) === key) || null : null;
};

/** Деталь корпуса, которую генератор ставит сам: строка «корпус» → строка разъёмов с тем же числом на изделие, если такая
 *  строка одна (DS1045 × 2 → две вилки DHS-78M × 2, а не 78 бананов). Ключ — id строки разъёма; нет пары — строки нет. */
export function autoHousingPairs_(comps: Comp[], solderConnRows: Comp[]): Map<string, Comp[]> {
  const out = new Map<string, Comp[]>();
  housingRows_(comps).forEach((row) => {
    const qty = parseDecimal_(row.qty);
    const same = solderConnRows.filter((c) => qty > 0 && parseDecimal_(c.qty) === qty);
    if (same.length === 1) out.set(same[0].id, [...(out.get(same[0].id) || []), row]);
  });
  return out;
}
/** Строки «корпус», которые генератор сам не поставил ни к одному разъёму и которых нет ни у одного разъёма. */
export function ambiguousHousingRows_(comps: Comp[], solderConnRows: Comp[], chosen: Set<string>): Comp[] {
  const auto = new Set([...autoHousingPairs_(comps, solderConnRows).values()].flat().map((c) => c.id));
  return housingRows_(comps).filter((c) => !auto.has(c.id) && !chosen.has(normalizeArt_(artOf_(c))));
}

/** Детали корпуса разъёма: свои (выбраны технологом, `[]` — нет деталей), иначе — пара по составу. */
export function housingPartsOf_(ep: Endpoint, comps: Comp[], solderConnRows: Comp[]): Array<HousingPart & { comp: Comp | null; auto: boolean }> {
  if (ep.housingParts) return ep.housingParts.map((part) => ({ ...part, comp: byArt_(comps, part.art), auto: false }));
  return (autoHousingPairs_(comps, solderConnRows).get(ep.connId) || []).map((comp) => ({ art: artOf_(comp), role: "housing" as const, comp, auto: true }));
}

/** Деталь на один корпус: строка состава поровну на разъёмы, что её берут (0,25 трубки на один X9; DS1045 × 2 — по 1). */
export function housingPartRow_(comp: Comp, holders: number): { art: string; name: string; qty: number; unit: string } {
  const qty = parseDecimal_(comp.qty) || 0;
  return { art: artOf_(comp), name: comp.name || artOf_(comp), qty: holders > 0 ? Math.round((qty / holders) * 10000) / 10000 : qty, unit: comp.unit || "" };
}
