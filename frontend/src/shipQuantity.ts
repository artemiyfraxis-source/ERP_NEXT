import { formatNumber, unitKey } from "./format";
import { parseDecimal } from "./decimalInput";

/* Количество, набранное в окнах приёмки и отгрузки: «1,5» — полтора, а не пятнадцать; поле — текстовое
   (`inputMode="decimal"`), число берётся только через `parseDecimal`. Штуки — целые; последнее слово — за сервером,
   его отказ показывается под полем. */

/** Текст поля → обычная десятичная строка для сервера («1 000,50» → «1000.5», «0,0000001» → «0.0000001»): из набранного, а не из float. */
export function plainDecimal(raw: string): string {
  let text = raw.trim().replace(/[ \u00a0\u202f]/g, "").replace(",", ".").replace(/^\+/, "");
  if (text.startsWith(".")) text = `0${text}`;
  if (text.includes(".")) text = text.replace(/0+$/, "").replace(/\.$/, "");
  return text.replace(/^0+(?=\d)/, "") || "0";
}

export type Quantity = { value: number; text: string } | { error: string };

const PIECES = new Set(["шт", "pcs"]);

/** Текст поля → число и строка для сервера (с точкой) либо понятный отказ. `max` — предел, `allowZero` — 0 допустим. */
export function checkQuantity(text: string | null | undefined, options: { unit?: string | null; max?: number | null; allowZero?: boolean } = {}): Quantity {
  const raw = (text ?? "").trim();
  if (!raw) return { error: "укажите количество" };
  const value = parseDecimal(raw);
  if (value === null) return { error: "введите число, например 12 или 12,5" };
  if (value < 0 || (value === 0 && !options.allowZero)) return { error: "количество должно быть больше 0" };
  if (options.unit && PIECES.has(unitKey(options.unit)) && !Number.isInteger(value)) return { error: "штуки — только целым числом" };
  if (options.max != null && value > options.max) return { error: `больше допустимого: не более ${formatNumber(options.max)}` };
  return { value, text: plainDecimal(raw) };
}

export const isQuantityError = (result: Quantity): result is { error: string } => "error" in result;
