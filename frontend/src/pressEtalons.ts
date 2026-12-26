import { contactWires, sharedContact, unsaidWires, wiresTogether } from "./crimpContact";
import type { UnitSetup } from "./machinesApi";
import { applicatorCodes, applicatorKey, plainKey } from "./Ob099Queue";

/* Эталоны для обжима нескольких проводов в одном контакте (координатор 26.12.2026) — одни правила окна пресса и окна наладки станка без связи. Высота одного провода паре не годится, поэтому ей
   предлагают только эталон, записанный ровно для этих проводов вместе; нет такого — окно говорит об этом и записывать не мешает. Обжим одного провода — по-прежнему в самих окнах. Сколько проводов в
   контакте, говорит сечение записи обжима ЭТК; по имени провода это угадывают только там, где ЭТК не прочитана: «КГ 3х2,5+1х1,5» — кабель. */

export type Etalon = UnitSetup["references"][number];
/** Что обжимает операция: провод и сечение записи обжима ЭТК. */
export interface CrimpedWires { wire?: string | null; section?: string | null }

const ADVICE = "наладьте по пробным образцам"; // записанная наладка эталоном не становится: `equipment_setup_references` приложение только читает
export const NO_ETALON = `Эталона для этих проводов вместе нет — ${ADVICE}`;

/** Марка и сечение провода: «Провод НВ4 0,5 мм² красный» → НВ4 и 0,5 мм²; цвет не важен. «0,5 мм² (20 AWG)» — провод по сечению, «UL1007 20 AWG» — по калибру: это разные провода. */
function strand(text: string): { make: string; size: string } {
  const mm = /(\d+(?:[.,]\d+)?)\s*(?:мм|mm)/i.exec(text), awg = /AWG\s*(\d{1,2})(?!\d)|(?<!\d)(\d{1,2})\s*AWG/i.exec(text), plain = /(?<=^|\s)(\d+(?:[.,]\d+)?)(?=[\s,;]|$)/.exec(text);
  const size = mm && (!awg || mm.index < awg.index) ? mm : awg ?? plain;
  if (!size) return { make: plainKey(text), size: "" };
  return { make: plainKey(text.slice(0, size.index).replace(/^\s*провод\s+/i, "")), size: size === awg ? `awg${Number(awg[1] ?? awg[2])}` : `mm${Number(size[1].replace(",", "."))}` };
}

/** Те же провода вместе: столько же, каждому находится свой — того же сечения и той же марки (марки нет у подписи сечения — «2×20 AWG»). */
export function sameWires(one: string, other: string): boolean {
  if (unsaidWires(one) || unsaidWires(other)) return false;
  const rest = contactWires(other).map(strand);
  return contactWires(one).length === rest.length && contactWires(one).map(strand).every((own) => {
    const at = rest.findIndex((item) => item.size === own.size && (item.make === own.make || (!!own.size && (!item.make || !own.make))));
    return at >= 0 && rest.splice(at, 1).length > 0;
  });
}

/** Эталоны этой клеммы и этого аппликатора (аппликатор в эталоне не записан — подходит), новые первыми. */
export function etalonsOf<T extends Etalon>(references: T[], contact: string, applicator: string): T[] {
  const key = plainKey(contact), wanted = plainKey(applicator);
  return !key ? [] : references.filter((item) => plainKey(item.contact) === key)
    .filter((item) => !wanted || !item.values.applicator || applicatorCodes(applicator).has(applicatorKey(item.values.applicator)))
    .sort((a, b) => b.created_at.localeCompare(a.created_at));
}

/** Эталон записан для нескольких проводов в одном контакте — судя по его подписи. Подпись, которая целиком стоит в имени провода самой работы (`wires`), — этот провод и есть; без клеммы это эталон
 *  резки, и «2х0,5» там — кабель. */
export function recordedTogether({ wire, contact }: Pick<Etalon, "wire" | "contact">, wires: string[]): boolean {
  const key = (text: string) => plainKey(text.replace(/[×*]/g, "x"));
  return !!contact.trim() && sharedContact(wire) && !wires.some((own) => key(own).includes(key(wire)));
}

/** Провода обжимов операции, у каждого контакта — своё имя: «2×НВ4 0,5», «НВ4 0,75». */
export const crimpNames = (crimps: CrimpedWires[]) =>
  [...new Set(crimps.map(({ wire, section }) => wiresTogether(wire ?? "", section ?? "") || (wire ?? "").trim()).filter(Boolean))];
/** Имя провода для записи наладки: провода у всех обжимов одни — они; разные или карта не говорит, кто с кем, — пусто, их называет наладчик. */
export function setupWire(crimps: CrimpedWires[]): string {
  const names = crimpNames(crimps);
  return names.length === 1 && !crimps.some(({ section }) => unsaidWires(section ?? "")) ? names[0] : "";
}

export interface EtalonsTogether<T extends Etalon> {
  /** Записаны ровно для тех проводов, что здесь вместе. */ offered: T[];
  /** Операция обжимает только их: эталон берётся сам. Рядом с парой есть другой провод — у него своя высота, и эталон одного из них за всю операцию не говорит. */ whole: boolean;
  /** Чего нет — строкой окна; пусто — есть. */ missing: string;
}
/** Несколько проводов в одном контакте: какие эталоны им предлагать. null — таких контактов у операции нет. */
export function etalonsTogether<T extends Etalon>(references: T[], crimps: CrimpedWires[]): EtalonsTogether<T> | null {
  const name = ({ wire, section }: CrimpedWires) => wiresTogether(wire ?? "", section ?? "") || `${wire ?? ""} ${section ?? ""}`.trim();
  const pairs = [...new Set(crimps.filter(({ section }) => sharedContact(section ?? "")).map(name))];
  if (!pairs.length) return null;
  const found = pairs.map((pair) => references.filter((item) => sameWires(pair, item.wire))), lacking = pairs.filter((_pair, at) => !found[at].length);
  return { offered: references.filter((item) => found.some((own) => own.includes(item))), whole: new Set(crimps.map(name)).size === 1,
    missing: !lacking.length ? "" : lacking.length === pairs.length ? NO_ETALON : `Эталона для ${lacking.join(", ")} нет — ${ADVICE}` };
}
