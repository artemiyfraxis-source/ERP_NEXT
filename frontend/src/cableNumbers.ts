/* Текст в числовом поле окна кабеля отмечается до отправки: сервер пока принимает его в ячейки строки («AWG: abc»).
   Правила — по тому, что в базе числом и правда бывает: плоский кабель «4,8×2,34», допуск «4,8±0,2», напряжение «100 (AC) / 150 (DC)»,
   «8 (4 пары)» — годные значения, а не ошибки. Проверяются только правленые поля: старое значение никого не держит. */

type Rule = { ok: (text: string) => boolean; expected: string };
const value = (text: string) => Number(text.replace(",", "."));
const plain = (text: string) => /^\d+([.,]\d+)?$/.test(text);
const positive: Rule = { ok: (text) => plain(text) && value(text) > 0, expected: "укажите число больше нуля" };
const awg: Rule = { ok: (text) => /^(\d{1,2}|[1-4]\/0)$/.test(text), expected: "укажите номер AWG — 22 или 1/0…4/0" };
const diameter: Rule = { ok: plain, expected: "укажите число в мм не меньше нуля, например 0,5" };
const outer: Rule = {
  ok: (text) => { const parts = /^(\d+(?:[.,]\d+)?)(?:\s*[×xх*]\s*(\d+(?:[.,]\d+)?))?(?:\s*±\s*\d+(?:[.,]\d+)?)?(?:\s*\(.*\))?$/i.exec(text); return Boolean(parts) && parts!.slice(1).every((part) => part === undefined || value(part) > 0); },
  expected: "укажите число больше нуля, у плоского кабеля — «4,8×2,3»",
};
const whole: Rule = { ok: (text) => /^\d+$/.test(text) && value(text) > 0, expected: "укажите целое число больше нуля" };
const degrees: Rule = { ok: (text) => /^[+-]?\d+([.,]\d+)?$/.test(text), expected: "укажите число, например -60" };
const wholeDegrees: Rule = { ok: (text) => /^[+-]?\d+$/.test(text), expected: "укажите целое число, например -60" };
// a number with its condition: «100 (AC) / 150 (DC)», «8 (4 пары)», «50 ±2»
const leading: Rule = { ok: (text) => /^\d/.test(text) && value(/^\d+(?:[.,]\d+)?/.exec(text)![0]) > 0, expected: "начните с числа больше нуля" };

const RULES: Record<string, Rule> = {
  AWG: awg, awg, "Сечение, мм2": positive, section_mm2: positive, conductor_d_mm: positive,
  D1: diameter, D2: diameter, D3: diameter, "Наружный диаметр, мм": outer, outer_d_mm: positive, "Масса, г/м": positive,
  "Темп. от, °C": degrees, "Темп. до, °C": degrees, temp_min_c: wholeDegrees, temp_max_c: wholeDegrees, voltage_v: whole,
  "Напряжение, В": leading, "Волновое сопротивление, Ом": leading, "Погонная ёмкость, пФ/м": leading, "Частота до, ГГц": leading,
  "Радиус изгиба неподвижно, мм": leading, "Радиус изгиба многократно, мм": leading, "Число жил": leading, "Число пар": leading,
};

const SIGNED = new Set(["Темп. от, °C", "Темп. до, °C", "temp_min_c", "temp_max_c"]);
const plainMinus = (field: string, text: string) => SIGNED.has(field) ? text.replace(/^\s*[−–]\s?(?=\d)/, "-") : text;

/** Минус из даташита («−55», тире перед цифрой) — обычный минус: сервер и генератор читают числом только его. */
export function withPlainMinus<Edit extends { field: string; value: string }>(edits: Edit[], typed: Record<string, string>): [Edit[], Record<string, string>] {
  return [edits.map((edit) => ({ ...edit, value: plainMinus(edit.field, edit.value) })),
    Object.fromEntries(Object.entries(typed).map(([field, text]) => [field, plainMinus(field, text)]))];
}

/** «поле: причина» каждого правленого поля, где вместо числа текст. */
export function numberProblems(edits: Array<{ field: string; value: string }>): string[] {
  return edits.flatMap(({ field, value: typed }) => {
    const text = typed.trim();
    const rule = RULES[field];
    return !text || !rule || rule.ok(text) ? [] : [`${field}: ${rule.expected}, а не «${text}»`];
  });
}

/** Отказ окну записи сразу по всем полям; ничего не отправлено. */
export function refuseIn(problems: string[]): void {
  if (problems.length) throw new Error(problems.join("; "));
}
