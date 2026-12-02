/** Телефон при потере фокуса — то же правило, что в `normalize_phone` на сервере: «+7 XXX XXX-XX-XX» для 11 цифр
 * с 7/8 и для 10 цифр без кода страны (владелец: «везде можно через +7 вводить»). Текст, несколько номеров,
 * короткие и иные номера остаются как введены. */
export function normalizePhone(raw: string): string {
  const value = raw.replace(/\s+/g, " ").trim();
  if (!value || /[^\d\s()+\-.]/.test(value)) return value;
  if ((value.match(/\+/g) ?? []).length > 1 || (value.includes("+") && !value.startsWith("+"))) return value;
  const digits = value.replace(/\D/g, "");
  let national = "";
  if (digits.length === 11 && "78".includes(digits[0])) national = digits.slice(1);
  else if (digits.length === 10) national = digits;
  else return value;
  return `+7 ${national.slice(0, 3)} ${national.slice(3, 6)}-${national.slice(6, 8)}-${national.slice(8)}`;
}
