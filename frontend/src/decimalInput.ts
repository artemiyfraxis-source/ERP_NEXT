/* Поля чисел в ERP — текстовые `<input inputMode="decimal">`, разбираются через `parseDecimal`, а не `type="number"`:
   в браузере с нерусским интерфейсом `type=number` теряет запятую («12,5» → 125).
   Правила:
   - одна запятая или одна точка — всегда десятичный разделитель: «1,000» = 1, «1.000» = 1 (в цеху «1,000 кг» — один
     килограмм). Английское «1,000» как тысяча здесь НЕ понимается: набирайте «1 000» или «1000».
   - пробел, NBSP и U+202F — разделители тысяч только в правильных группах: первая 1–3 цифры, остальные ровно по 3
     («1 000», «12 345,5»); «12 5», «10 00», «1 0000» — не число (null). */

const GROUPED = /^[+-]?\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d*)?$/;
const PLAIN = /^[+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)$/;

/** «12,5», «12.5», «1 000», «1 000,5» → число; пусто или не число → null. */
export function parseDecimal(text: string | null | undefined): number | null {
  if (text == null) return null;
  const trimmed = text.trim();
  if (!PLAIN.test(trimmed) && !GROUPED.test(trimmed)) return null;
  const value = Number(trimmed.replace(/[ \u00a0\u202f]/g, "").replace(",", "."));
  return Number.isFinite(value) ? value : null;
}

/** Целое число (в том числе «5,0»). */
export function isWholeNumber(text: string | null | undefined): boolean {
  const value = parseDecimal(text);
  return value !== null && Number.isInteger(value);
}
