import { contactWires, sharedContact, unsaidWires, wiresTogether } from "./crimpContact";
import type { UnitSetup } from "./machinesApi";
import { applicatorCodes, applicatorKey, plainKey } from "./Ob099Queue";

/* Эталоны для обжима нескольких проводов в одном контакте (координатор 26.12.2026) — одни правила окна пресса и окна наладки станка без связи. Высота одного провода паре не годится, поэтому ей
   предлагают только эталон, записанный ровно для этих проводов вместе; нет такого — окно говорит об этом и записывать не мешает. Обжим одного провода — по-прежнему в самих окнах. */

export type Etalon = UnitSetup["references"][number];
/** Что обжимает операция: провод и сечение записи обжима ЭТК. */
export interface CrimpedWires { wire?: string | null; section?: string | null }

const ADVICE = "наладьте по пробным образцам и запишите";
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

export interface EtalonsTogether<T extends Etalon> {
  /** Записаны ровно для тех проводов, что здесь вместе. */ offered: T[];
  /** Операция обжимает только их: эталон берётся сам. Рядом с парой есть другой провод — у него своя высота, и эталон одного из них за всю операцию не говорит. */ whole: boolean;
  /** Чего нет — строкой окна; пусто — есть. */ missing: string;
}
/** Несколько проводов в одном контакте: какие эталоны им предлагать. null — таких контактов у операции нет. */
export function etalonsTogether<T extends Etalon>(references: T[], crimps: CrimpedWires[]): EtalonsTogether<T> | null {
  const held = [...new Set(crimps.map((crimp) => wiresTogether(crimp.wire ?? "", crimp.section ?? "") || `${crimp.wire ?? ""} ${crimp.section ?? ""}`.trim()))];
  const pairs = held.filter(sharedContact);
  if (!pairs.length) return null;
  const found = pairs.map((pair) => references.filter((item) => sameWires(pair, item.wire))), lacking = pairs.filter((_pair, at) => !found[at].length);
  return { offered: references.filter((item) => found.some((own) => own.includes(item))), whole: held.length === 1,
    missing: !lacking.length ? "" : lacking.length === pairs.length ? NO_ETALON : `Эталона для ${lacking.join(", ")} нет — ${ADVICE}` };
}
