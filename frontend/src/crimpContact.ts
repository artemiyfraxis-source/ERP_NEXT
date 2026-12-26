/** Сечение записи обжима словами сервера (`references/technology.py`, `SharedContact.label`): один провод — «20 AWG», «1,5 мм² (16 AWG)»; несколько в одном контакте —
 *  «2×1,5 мм² (16 AWG)», «22 AWG + 0,5 мм² (20 AWG)»; какие из них вместе, карта не говорит — «22 AWG, 20 AWG вместе». */

const UNSAID = /\s+вместе$/;
/** Карта говорит, что в контакте несколько проводов, но не какие из них встречаются: «22 AWG, 20 AWG вместе». */
export const unsaidWires = (section: string) => UNSAID.test(section.trim());
/** Запись — о нескольких проводах в одном контакте. */
export const sharedContact = (section: string) => unsaidWires(section) || contactWires(section).length > 1;

/** Счёт перед проводом, как его пишет карта и как набирает человек: «2×НВ4 0,5», «2x НВ4 0,5», «2 х НВ4 0,5». Заглавная «X» — счёт только с пробелом: «6XV1830-0EH10» — артикул кабеля. */
const TIMES = /^([2-9]|1\d)\s*(?:×|\*|[xх]|[XХ](?=\s))\s*(\S.*)$/;
/** Провода контакта по одному: «2×20 AWG» — два «20 AWG», «НВ4 0,5 + НВ4 0,75» — два разных, «22+20 AWG» — как в справочнике; один провод — он сам; кто с кем не сказано — какие есть. */
export function contactWires(section: string): string[] {
  if (unsaidWires(section)) return section.trim().replace(UNSAID, "").split(/,\s+/);
  const parts = section.split(/\s+\+\s+|(?<=\d)\s*\+\s*(?=\d)/).map((part) => part.trim()).filter(Boolean);
  const unit = /AWG|мм[²2]?/i.exec(parts[parts.length - 1] ?? "")?.[0]; // «22+20 AWG»: калибр сказан один раз
  return parts.map((part) => (unit && /^\d+(?:[.,]\d+)?$/.test(part) ? `${part} ${unit}` : part)).flatMap((part) => {
    const times = TIMES.exec(part);
    return times ? Array.from({ length: Number(times[1]) }, () => times[2].trim()) : [part];
  });
}

/** Сечение проводов контакта вместе, мм²: число перед «мм²», иначе первое число строки («0.75»); калибр — не сечение, и карта, не сказавшая, кто с кем, — тоже: null. */
export function contactMm2(section: string): number | null {
  if (unsaidWires(section)) return null;
  const sizes = contactWires(section).map((text) => {
    const found = /(\d+(?:[.,]\d+)?)\s*(?:мм|mm)/i.exec(text) ?? /^\s*(\d+(?:[.,]\d+)?)(?![\d.,]|\s*AWG)/i.exec(text);
    return found ? Number(found[1].replace(",", ".")) : 0;
  });
  return sizes.length && sizes.every((size) => size > 0) ? Math.round(sizes.reduce((sum, size) => sum + size, 0) * 1000) / 1000 : null;
}

/** Провода одного контакта так, как их зовут у станка и на рисунке: «2×UL1007 20 AWG»; разного сечения — общим именем с сечениями, «UL1007 22 AWG + 20 AWG». Провод в контакте один — пусто:
 *  у каждого экрана для него свои слова. */
export function wiresTogether(wire: string, section: string): string {
  if (!sharedContact(section)) return "";
  const sizes = contactWires(section), name = wire.trim();
  const numbers = (text: string): string[] => text.replace(/\./g, ",").match(/\d+(?:,\d+)?/g) ?? [], [size] = numbers(sizes[0]);
  const alike = new Set(sizes).size === 1 && !!name && !/^\d+ провод/.test(name) && (!size || numbers(name).includes(size)); // имя уже говорит сечение
  return alike ? (unsaidWires(section) ? `${name} вместе` : `${sizes.length}×${name}`) : [name, section.trim()].filter(Boolean).join(" ");
}

/** Сечение с единицей: «0,5» — «0,5 мм²»; «20 AWG» и «2×20 AWG» — как есть. */
export const sectionWithUnit = (section: string) => (!section || /мм|AWG/i.test(section) ? section : `${section} мм²`);

/* ── Высота обжима для показа ───────────────────────────────────────────────────────────────────────────────────────
   Высота не из таблицы производителя несёт пометку: «расчётная: …» у провода вне таблицы, «по сумме сечений …» у нескольких проводов в контакте. Это предположение, поэтому число без пометки
   не показывают нигде (координатор 26.12.2026): текст берут отсюда. Кто высоту только сравнивает или передаёт, назван с причиной в `crimpHeightReaders.test.ts`; на сервере то же —
   `backend/app/shared/crimp_norm.py`. */

/** Число и что о нём сказано: «1,22–1,30 мм (по сумме сечений 1,04 мм² — подтвердить на пробных образцах)». */
export const withMark = (text: string, note?: string | null) => (note?.trim() ? `${text} (${note.trim()})` : text);
export const heightText = (height: string, note?: string | null) => withMark(`${height} мм`, note);

/** Текст для узкой ячейки: число не отрывается от своей единицы на новую строку («1 мм²», «20 AWG»). */
export const unbroken = (text: string) => text.replace(/(\d) (?=мм|AWG)/g, "$1\u00a0");

/** Слово пометки для короткой формы: «расчётная», «по сумме сечений». */
export const markWord = (note?: string | null) => /^(?:расчётная|по сумме сечений)/.exec(note?.trim() ?? "")?.[0] ?? note?.trim() ?? "";
const NOTE = /\s*\((расчётная|по сумме сечений)[^)]*\)\s*$/;
/** Короткая форма — число и слово пометки по отдельности: «1,30 мм» и «по сумме сечений». Только там, где полный текст стоит рядом на том же экране (чип шапки — над таблицей чисел). */
export function normMark(value: string): { value: string; mark: string } {
  const found = NOTE.exec(value);
  return found ? { value: value.slice(0, found.index).trim(), mark: found[1] } : { value: value.trim(), mark: "" };
}
/** То же слово на рисунке, где полной пометке нет места: «расч.», «по сумме»; полная — строками на том же рисунке. */
export const figureMark = (note: string) => (!note.trim() ? "" : /^по сумме сечений/.test(note.trim()) ? "по сумме" : "расч.");

/** Норма проверки с высотами по сечениям, у которой пометка стоит в конце и названа сечением: «22 AWG: 0,90; 14 AWG: 1,43 мм (14 AWG — расчётная: …)». Лист и печать делят её на строки —
 *  у каждой высоты своя пометка. Другой текст — как есть. */
export function marksByLine(text: string): string {
  const found = /^(.+) мм \((.+)\)$/s.exec(text.trim());
  if (!found) return text;
  const pair = (part: string, sign: string, at = part.indexOf(sign)) => (at < 0 ? null : ([part.slice(0, at).trim(), part.slice(at + sign.length).trim()] as const));
  const heights = found[1].split(/;\s+/).map((part) => pair(part, ": ")), marks = found[2].split(/;\s+/).map((part) => pair(part, " — "));
  if (heights.includes(null) || marks.includes(null) || !marks.every((mark) => heights.some((own) => own![0] === mark![0]))) return text;
  return heights.map((own) => `${own![0]}: ${heightText(own![1], marks.find((mark) => mark![0] === own![0])?.[1])}`).join("; ");
}
