import { isIncomplete } from "./vswrIncomplete";

/** Старые замеры КСВН «на границе» (до 04.12.2026; с 04.12 решает один замер — СТО ФРАК-002 изм. 2, #1191).
 *  Одна запись — одни слова на всех экранах (пульт ВАЦ, плитки КБ, выбор изделия, журнал, паспорта): слова зависят
 *  от состояния серии, а не от экрана. Сервер и сохранённые вердикты не меняются; «годен» для серии, которую сервер
 *  ещё держит (паспорт, приёмка ОТК), не пишется никогда. */

export type LegacyBorderState = "open" | "awaiting_controller" | "closed";

export const LEGACY_BORDER: Record<LegacyBorderState, { word: string; long: string; tone: "warn" | "neutral" }> = {
  // Серия открыта, сервер ждёт новый замер (он решает сам по норме + U).
  open: { word: "нужен новый замер", long: "старый замер «на границе» (до 04.12.2026) — нужен новый замер", tone: "warn" },
  // Перемер тоже «на границе»: новый замер сервер не примет — решает контролёр («Принять» / «Брак», `vswr.awaiting_controller`).
  awaiting_controller: { word: "ждёт решения контролёра",
    long: "старый замер «на границе» (до 04.12.2026), перемер тоже на границе — ждёт решения контролёра", tone: "warn" },
  // Серию закрыл более поздний замер или решение: строка — только история.
  closed: { word: "на границе (до 04.12.2026)", long: "старый замер «на границе» (до 04.12.2026)", tone: "neutral" },
};

/** Состояние серии по записи замера: не последняя запись изделия — история; последняя — открыта или ждёт контролёра
 *  (перемер, `repeat_of`; так же решает сервер, `vswr.awaiting_controller`). Не «на границе» — null. */
export function legacyBorderState(row: { verdict: string; repeat_of?: string | null }, latest: boolean): LegacyBorderState | null {
  if (row.verdict !== "border") return null;
  if (!latest) return "closed";
  return row.repeat_of ? "awaiting_controller" : "open";
}

/** Состояние объекта на пульте стенда по его вердикту в сеансе: ждёт решения — контролёр; не окончательный — нужен
 *  новый замер (следующее подключение); окончательный без решения — история. */
export function benchBorderState(verdict: { code: string; final: boolean; decision_needed?: boolean }): LegacyBorderState | null {
  if (verdict.code !== "border") return null;
  if (verdict.decision_needed) return "awaiting_controller";
  return verdict.final ? "closed" : "open";
}

/** Слово с заглавной буквы (чипы и плитки). */
export const capitalized = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

type Tone = "success" | "danger" | "warning" | "neutral";
const TONE: Record<"warn" | "neutral", Tone> = { warn: "warning", neutral: "neutral" };

/** Последняя запись изделия КБ одним словом с тоном (плитки, «Прошлый замер», выбор изделия): старый «на границе» — по
 *  состоянию серии; «годно», ждущее контролёра (#1151), — «Ждёт подтверждения контролёра». */
export function latestVerdict(latest: { verdict: string; repeat_of?: string | null; awaits_confirmation?: boolean; verdict_reason?: string; incomplete?: boolean }): { word: string; tone: Tone } {
  const state = legacyBorderState(latest, true);
  if (state) return { word: capitalized(LEGACY_BORDER[state].word), tone: TONE[LEGACY_BORDER[state].tone] };
  if (latest.awaits_confirmation || latest.verdict === "held") return { word: "Ждёт подтверждения контролёра", tone: "warning" };
  if (latest.verdict === "pass") return { word: "Годен", tone: "success" };
  if (isIncomplete(latest)) return { word: "Неполный замер", tone: "warning" };   // не брак: нужен новый
  if (latest.verdict === "fail") return { word: "Не годен", tone: "danger" };
  return { word: "Измерено", tone: "neutral" };
}

const BIG: Record<string, { word: string; tone: string }> = {
  pass: { word: "ГОДЕН", tone: "ok" }, fail: { word: "НЕ ГОДЕН", tone: "danger" }, not_assessed: { word: "НЕ ОЦЕНИВАЕТСЯ", tone: "neutral" },
};

/** Большое слово итога объекта в сеансе (пульт ВАЦ, поле вердикта ОТК). Старый «на границе»: у СИ окончательный —
 *  «ГОДЕН» (в пределах нормы ± U, как карточка СИ, #1198), у КБ — состояние серии; «НА ГРАНИЦЕ» не пишется. */
export function verdictBig(verdict: { code: string; final: boolean; decision_needed?: boolean }, instrument: boolean): { word: string; tone: string } {
  if (verdict.code !== "border") return BIG[verdict.code] ?? BIG.not_assessed;
  if (instrument && verdict.final) return BIG.pass;
  const state = benchBorderState(verdict) ?? "open";
  return { word: LEGACY_BORDER[state].word.toUpperCase(), tone: LEGACY_BORDER[state].tone };
}

/** Замер изделия, который в счёт: сделанный до доработки (`vswr_gap`) — нет, ни в «измерено», ни для паспорта. */
export const countedMeasure = <T,>(serial: { latest: T | null; vswr_gap?: string }): T | null => (serial.vswr_gap ? null : serial.latest);
