import { parseDecimal } from "./decimalInput";
import { formatNumber } from "./format";

/** Один разбор допуска ЭТК на экране (RD7 10.12.2026; ревью: у пресса и у окна наладки было два разных): как у сервера
 *  `press_setup_check.bounds` / `nominal` — «1,10–1,20» (дефис, короткое и длинное тире), «2,50 ± 0,05», одно число —
 *  номинал без допуска; числа без знака, единица — только «мм» (тот же `_NUMBER`); границы включительно с запасом
 *  сервера 0,0005 (`MARGIN`). Числа — `parseDecimal` (запятая).
 *  Им пользуются карточка ОБ.099, окно наладки станка без связи и карточка «счёт вручную». */

export const MARGIN = 0.0005;
/** Границы без хвостов двоичной арифметики: 9,7 − 0,2 = 9,5, а не 9,4999…. */
const round = (value: number) => Math.round(value * 1e6) / 1e6;
/** Число допуска — как `_NUMBER` сервера (`press_setup_check`): без знака, запятая или точка. «-1,10–1,20» сервер не
 *  разбирает — и экран его не судит. */
const NUMBER = "(\\d+(?:[.,]\\d+)?)";
const DASH = "[–—-]";
/** Отклонения отдельного допуска ЭТК («0…+5», «−0,5…+0,5», «±0,2») — со знаком: у сервера такого разбора нет. */
const SIGNED = "([+−-]?\\d+(?:[.,]\\d+)?)";

/** Число со знаком: «+5», «-0,2», «−0,2» (`parseDecimal` берёт и знак, «−» — минус). */
export function signedNumber(text: string): number | null {
  return parseDecimal(text.replace(/\s+/g, "").replace(/^−/, "-"));
}
/** Как сервер: снимается только «мм» в конце. */
const withoutUnit = (text: string) => (text ?? "").replace(/\s*мм\s*$/, "").trim();

/** Допуск ЭТК числами: «1,10–1,20» / «1,10—1,20» / «1,10-1,20» → [1,10; 1,20]; «1,15 ± 0,05» → [1,10; 1,20]; одно число —
 *  только с данным допуском `tolerance` (± от номинала), иначе null; другой вид (по сечениям «0,5: 1,10; …») — null. */
export function toleranceBounds(text: string | null | undefined, tolerance: number | null = null): [number, number] | null {
  const value = withoutUnit(text ?? "");
  if (!value) return null;
  let match = new RegExp(`^${NUMBER}\\s*${DASH}\\s*${NUMBER}$`).exec(value);
  if (match) {
    const low = signedNumber(match[1]), high = signedNumber(match[2]);
    return low === null || high === null ? null : [low, high];
  }
  match = new RegExp(`^${NUMBER}\\s*±\\s*${NUMBER}$`).exec(value);
  if (match) {
    const middle = signedNumber(match[1]), spread = signedNumber(match[2]);
    return middle === null || spread === null ? null : [round(middle - spread), round(middle + spread)];
  }
  const middle = nominalOf(value);
  return middle !== null && tolerance !== null ? [round(middle - tolerance), round(middle + tolerance)] : null;
}

/** Одно число («2,50», «2,50 мм») — номинал; всё прочее — null. */
export function nominalOf(text: string | null | undefined): number | null {
  const value = withoutUnit(text ?? "");
  return new RegExp(`^${NUMBER}$`).test(value) ? signedNumber(value) : null;
}

/** В границах, включительно, с запасом сервера. Без нижней или верхней границы — только по другой. */
export function inBounds(value: number, min: number | null, max: number | null): boolean {
  return (min === null || value >= min - MARGIN) && (max === null || value <= max + MARGIN);
}

/** Норма числом: номинал и границы (обе, одна или ни одной — «только номинал»), единица и текст «как в ЭТК». */
export interface Norm { nominal: number | null; min: number | null; max: number | null; unit: string; text: string }

const shown = (value: number) => formatNumber(value, { digits: 3 });

/** Норма из номинала и отдельного допуска ЭТК: «4855мм» + «0…+5 мм» → 4 855, 4 855–4 860; «±0,2» → ±; номинал сам по
 *  себе может быть допуском («2,45–2,55», «2,50 ± 0,05»). Без допуска — только номинал. Не разобрать — null. */
export function parseNorm(nominalText: string, toleranceText = "", unit = "мм"): Norm | null {
  const own = toleranceBounds(nominalText);
  const nominalClean = withoutUnit(nominalText ?? "");
  if (own) {
    const plusMinus = new RegExp(`^${NUMBER}\\s*±`).exec(nominalClean);
    return { nominal: plusMinus ? signedNumber(plusMinus[1]) : null, min: own[0], max: own[1], unit, text: `${nominalClean} ${unit}`.trim() };
  }
  const nominal = nominalOf(nominalClean);
  if (nominal === null) return null;
  const tolerance = withoutUnit(toleranceText ?? "");
  if (!tolerance) return { nominal, min: null, max: null, unit, text: `${shown(nominal)} ${unit}`.trim() };
  const symmetric = new RegExp(`^±\\s*${SIGNED}$`).exec(tolerance);
  if (symmetric) {
    const delta = signedNumber(symmetric[1]);
    return delta === null ? null : { nominal, min: round(nominal - delta), max: round(nominal + delta), unit, text: `${shown(nominal)} ± ${shown(delta)} ${unit}`.trim() };
  }
  const span = new RegExp(`^${SIGNED}\\s*(?:…|\\.\\.\\.|\\.\\.|[–—])\\s*${SIGNED}$`).exec(tolerance);
  if (span) {
    const low = signedNumber(span[1]), high = signedNumber(span[2]);
    if (low === null || high === null) return null;
    return { nominal, min: round(nominal + low), max: round(nominal + high), unit, text: `${shown(nominal)} ${unit} (${tolerance})` };
  }
  return { nominal, min: null, max: null, unit, text: `${shown(nominal)} ${unit}` };
}

/** «4 855–4 860 мм», «от 2,45 мм», «» без границ. */
export function boundsText(norm: Norm): string {
  if (norm.min !== null && norm.max !== null) return `${shown(norm.min)}–${shown(norm.max)} ${norm.unit}`.trim();
  if (norm.min !== null) return `от ${shown(norm.min)} ${norm.unit}`.trim();
  if (norm.max !== null) return `до ${shown(norm.max)} ${norm.unit}`.trim();
  return "";
}
