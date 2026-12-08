/* Поля чисел в ERP — текстовые `<input inputMode="decimal">`, разбираются через `parseDecimal`, а не `type="number"`:
   в браузере с нерусским интерфейсом `type=number` теряет запятую («12,5» → 125). */

/** «12,5», «12.5», «1 000», «1 000,5» → число; пусто или не число → null. Одна запятая или точка. */
export function parseDecimal(text: string | null | undefined): number | null {
  if (text == null) return null;
  const cleaned = text.replace(/[\s\u00a0\u202f]/g, "");
  if (!/^[+-]?(\d+([.,]\d*)?|[.,]\d+)$/.test(cleaned)) return null;
  const value = Number(cleaned.replace(",", "."));
  return Number.isFinite(value) ? value : null;
}

/** Целое число (в том числе «5,0»). */
export function isWholeNumber(text: string | null | undefined): boolean {
  const value = parseDecimal(text);
  return value !== null && Number.isInteger(value);
}
