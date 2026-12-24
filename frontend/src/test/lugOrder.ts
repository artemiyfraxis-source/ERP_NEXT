import type { Gen } from "../tcGenLogic";
import { lugArt } from "../tcGenLugs";

const mm = (text: string) => Number(text.replace(",", "."));

/** Опрессовки наконечников свободных концов, что стоят раньше зачистки на свою длину. У всякой собранной карты — пусто, в каком бы порядке технолог ни сохранил операции. */
export function lugCrimpsTooEarly(gen: Gen): string[] {
  const ops = gen.getActiveOps(), plan = gen.tailLugPlan_().filter((row) => row.lug);
  return ops.flatMap((op, at) => {
    const before = ops.slice(0, at), end = /^end\.(.+)\.crimp$/.exec(op.opKey)?.[1], kind = /^prsLug([FLT])\d+$/.exec(op.opKey)?.[1];
    if (end) return before.some((x) => x.opKey === `end.${end}.strip`) ? [] : [`${op.opKey} раньше зачистки этого конца`];
    if (!kind) return [];
    const stripped = before.filter((x) => x.opKey.startsWith(`stripLug${kind}`)).flatMap((x) => [x.strip!.lenA, x.strip!.lenB]).map(mm);
    const needs = plan.filter((row) => lugArt(row.lug!) === op.termArt && op.lugEnds!.some((x) => x.idx === row.idx)).map((row) => mm(row.strip));
    return [...new Set(needs)].filter((len) => !stripped.includes(len)).map((len) => `${op.opKey} раньше зачистки на ${len} мм`);
  });
}
