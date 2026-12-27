import { formatNumber } from "./format";

/* Неполный замер КСВН — файл не покрыл полосу или конец сборки: одно правило и одни слова в окнах файлов, на стенде и в журнале. */

const mhz = (value: number) => formatNumber(value, { digits: 0 });

/** Файл не покрыл полосу нормы или конец сборки: по нему изделие не годно и не брак — нужен новый замер. Поля нет (старый сервер) — по его причине. */
export const isIncomplete = (measurement: { verdict: string; verdict_reason?: string; incomplete?: boolean } | null | undefined): boolean =>
  measurement?.verdict === "fail" && (measurement.incomplete ?? (/не покрывает полосу|Не измерен конец|нет точек в требуемой полосе/.test(measurement.verdict_reason ?? "")
    && !/КСВН выше нормы/.test(measurement.verdict_reason ?? "")));

/** Чего не хватает неполному замеру: «файл не покрывает полосу 1 000–3 000 МГц»; оба конца одинаково — одной фразой. */
export function incompleteText(reason: string | undefined, band: [number | null, number | null] | null | undefined): string {
  const range = band?.[0] != null && band[1] != null ? ` ${mhz(band[0])}–${mhz(band[1])} МГц` : " нормы";
  const parts = (reason ?? "").split("; ").filter(Boolean).map((part) => part.replace(/файл не покрывает полосу нормы целиком/, `файл не покрывает полосу${range}`));
  const bare = parts.map((part) => part.replace(/^Конец [АБ]: /, ""));
  const text = parts.length === 2 && bare[0] === bare[1] ? bare[0] : parts.join("; ") || `файл не покрывает полосу${range}`;
  return text.replace(/^(Конец|Не)/, (word) => word.toLowerCase());
}
