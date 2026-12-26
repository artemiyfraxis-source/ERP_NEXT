/** Сечение записи обжима словами сервера (`references/technology.py`, `SharedContact.label`): один провод — «20 AWG», «1,5 мм² (16 AWG)»; несколько в одном контакте —
 *  «2×1,5 мм² (16 AWG)», «22 AWG + 0,5 мм² (20 AWG)»; какие из них вместе, карта не говорит — «22 AWG, 20 AWG вместе». */

const UNSAID = /\s+вместе$/;
/** Карта говорит, что в контакте несколько проводов, но не какие из них встречаются: «22 AWG, 20 AWG вместе». */
export const unsaidWires = (section: string) => UNSAID.test(section.trim());
/** Запись — о нескольких проводах в одном контакте. */
export const sharedContact = (section: string) => unsaidWires(section) || contactWires(section).length > 1;

/** Сечения проводов контакта по одному: «2×20 AWG» — два «20 AWG»; один провод — он сам; кто с кем не сказано — какие есть. */
export function contactWires(section: string): string[] {
  if (unsaidWires(section)) return section.trim().replace(UNSAID, "").split(/,\s+/);
  return section.split(/\s\+\s/).map((part) => part.trim()).filter(Boolean).flatMap((part) => {
    const times = /^([2-9]|1\d)×(.+)$/.exec(part);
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

const NOTE = /\s*\((расчётная|по сумме сечений)[^)]*\)\s*$/;
/** Пометка нормы не из таблицы производителя, что стоит у числа: «1,30 мм (по сумме сечений 1,04 мм² — …)» — число без неё и её слово; своя норма — слова нет. */
export function normMark(value: string): { value: string; mark: string } {
  const found = NOTE.exec(value);
  return found ? { value: value.slice(0, found.index).trim(), mark: found[1] } : { value: value.trim(), mark: "" };
}
/** То же слово на рисунке, где полной пометке нет места: «расч.», «по сумме»; полная — строкой на том же рисунке. */
export const figureMark = (note: string) => (!note.trim() ? "" : /^по сумме сечений/.test(note.trim()) ? "по сумме" : "расч.");
/** Из пометок нормы («; » между ними) — только высоты проводов вместе. */
export const sumNotes = (note: string) => note.split("; ").filter((part) => figureMark(part) === "по сумме").join("; ");
