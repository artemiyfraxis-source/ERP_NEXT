// Отдельно от `tcGenLogic`: тип экрана читает и список коаксиальных разъёмов, генератор ему не нужен.

/** Тип экрана разъёма на сборку: обжим втулки, пайка экрана, прижимной (зажим: оплётка отогнута на зажимное кольцо, гайка).
    Накручивающийся, компрессионный, Push-On и «корпусом» владелец 26.10 свёл к прижимному — старые значения открываются как «прижим». */
export const COAX_SHIELD_CLAMP = "прижим";
export const COAX_SHIELD_OPTIONS: ReadonlyArray<readonly [string, string]> = [
  ["обжим", "Обжим втулки"], ["пайка", "Пайка экрана"], ["прижим", "Прижимной (зажим)"],
];
export type CoaxShieldKind = "обжим" | "пайка" | "прижим" | "";
/** «Тип экрана» БД.КОАКС любыми словами → обжим / пайка / прижим; не распознано (или пусто) — "" (тип не выбирается по базе). */
export function coaxShieldKind_(text: string | undefined | null): CoaxShieldKind {
  const t = String(text || "").toLowerCase();
  if (/прижим|зажим|clamp|компресс|compress|накру[тч]|резьб|twist|самообжим|push-?on|корпус/.test(t)) return COAX_SHIELD_CLAMP;
  if (/пайк|паян|solder/.test(t)) return "пайка";
  if (/обжим|crimp/.test(t)) return "обжим";
  return "";
}
