import type { TechOperationRecord } from "./api";
import { headerKey } from "./referenceLabels";

// Crimp heights and pull forces: the list gives them in one spelling, a save answers with the stored text.
const RESPELLED = /^(ter(ins)?crimpheight|terpullforce(min|max)|(высота обжима|усилие обрыва).*)$/;

/** The row of the list after a save (REF-W10: reopened at once it showed the old value until the list was read again):
 *  the server's answer over the row, what only the list carries (the contact card, the group) kept until the list comes.
 *  A crimp cell nobody edited keeps the list's spelling — its stored text would read as somebody's change. */
export function withAnswer<T extends TechOperationRecord>(row: T, answer: TechOperationRecord | null | undefined, edited: Iterable<string>): T {
  if (answer?.id !== row.id || !answer.fields || typeof answer.fields !== "object") return row;
  const own = new Set(edited);
  const fields = Object.fromEntries(Object.entries(answer.fields).map(([field, value]) =>
    [field, field in row.fields && !own.has(field) && RESPELLED.test(headerKey(field)) ? row.fields[field] : value]));
  return { ...row, ...answer, fields };
}
