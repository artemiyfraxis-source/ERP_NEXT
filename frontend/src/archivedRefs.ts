/* «В архив»: что видит генератор. Читает он весь справочник (в том числе архивные операции), чтобы пересборка старой ЭТК не
   теряла операцию и её время; выбирает же для нового — только действующие. Архивная операция остаётся доступной ровно тем
   кодам и шаблонам, которые уже стоят в ЭТК. */

export type ArchivedSet = { templateIds: string[]; codes: string[] };
export const NO_ARCHIVED: ArchivedSet = { templateIds: [], codes: [] };

const key = (code: string) => code.trim().toLowerCase();

/** Архивные шаблоны и коды из ответов `templates(true)` и `techOperations("op", …, true)`. */
export function archivedSetOf(templates: Array<{ id: string; code?: string; archived?: boolean }>, ops: Array<{ archived?: boolean; fields: Record<string, string> }>): ArchivedSet {
  const found = templates.filter((item) => item.archived);
  return {
    templateIds: found.map((item) => item.id),
    codes: [...new Set([...found.map((item) => item.code || ""), ...ops.filter((row) => row.archived).map((row) => row.fields.opNumber || row.fields["Номер"] || "")]
      .map(key).filter(Boolean))],
  };
}

/** Операции ЭТК, которые она уже содержит: коды и id шаблонов — им архив не мешает. */
export function keptOfDocument(document: { operations?: Array<{ code?: unknown; template_id?: unknown }> } | null | undefined): { codes: Set<string>; ids: Set<string> } {
  const operations = Array.isArray(document?.operations) ? document!.operations! : [];
  return {
    codes: new Set(operations.map((op) => key(String(op?.code ?? ""))).filter(Boolean)),
    ids: new Set(operations.map((op) => String(op?.template_id ?? "")).filter(Boolean)),
  };
}

/** Справочники для выбора операции в генераторе: без архивных, кроме тех, что уже стоят в этой ЭТК. */
export function withoutArchived<R extends { templates: Array<{ id: string; title: string }>; library: Array<{ id: string; code: string }>; ops: Array<{ opNumber: string }>; archived: ArchivedSet }>(
  refs: R, kept: { codes: Set<string>; ids: Set<string> },
): R {
  const { templateIds, codes } = refs.archived;
  if (!templateIds.length && !codes.length) return refs;
  const hiddenIds = new Set(templateIds);
  const hiddenCodes = new Set(codes);
  const hidden = (id: string, code: string) => (hiddenIds.has(id) || hiddenCodes.has(key(code))) && !kept.ids.has(id) && !kept.codes.has(key(code));
  return {
    ...refs,
    templates: refs.templates.filter((item) => !hidden(item.id, item.title.split("|")[0])),
    library: refs.library.filter((item) => !hidden(item.id, item.code)),
    ops: refs.ops.filter((item) => !(hiddenCodes.has(key(item.opNumber)) && !kept.codes.has(key(item.opNumber)))),
  };
}

/** Коды операций ЭТК, которые сейчас в архиве: строка «операция в архиве» на форме генератора. */
export function keptArchivedCodes(archived: ArchivedSet, kept: { codes: Set<string> }, names: (code: string) => string): string[] {
  return archived.codes.filter((code) => kept.codes.has(code)).map(names);
}
