/* «В архив»: что видит генератор. Читает он весь справочник (в том числе архивные операции), чтобы пересборка ЭТК не теряла
   операцию и её время; выбирает же для нового — только действующие. Архивная операция остаётся тем кодам и шаблонам, которые
   уже стоят в этой ЭТК, и только для строк, которые в ней есть: выбор «добавить новую» архивных не показывает никогда.
   Сопоставление — как у сервера (`backend/app/modules/techcards/archive_keep.py`): id шаблона (и id бывшей стороны (A)/(B)) или
   код без учёта регистра, без «КОД | », без пометки стороны (один ключ и у архива, и у ЭТК). Операция без кода и id собрана без
   карточки: архивная ей не нужна, остаётся предупреждение. Общие случаи — `archiveKeepCases.json` (их же гоняет pytest). */

/** `names` — код шаблона по его id (у архивных шаблонов): предупреждение формы называет карту, которой в выборе уже нет. */
export type ArchivedSet = { templateIds: string[]; codes: string[]; names?: Record<string, string> };
export type Kept = { codes: string[]; ids: string[]; undecided: boolean };
export const NO_ARCHIVED: ArchivedSet = { templateIds: [], codes: [] };
export const NOTHING_KEPT: Kept = { codes: [], ids: [], undecided: false };

const SIDE_MARK = /\s*\([AaBbАаВв]\)\s*$/;
const FORMER_SIDE_ID = /^(.+)-[abав]$/;

/** Код как его пишут библиотека и ЭТК: без регистра, «КОД | название» и пометки стороны. */
export const codeKey = (code: unknown) => String(code ?? "").split("|")[0].trim().replace(SIDE_MARK, "").trim().toLowerCase();

function templateKeys(id: unknown): string[] {
  const own = String(id ?? "").trim();
  if (!own) return [];
  const former = own.match(FORMER_SIDE_ID);
  return former ? [own, former[1]] : [own];
}

/** Архивные шаблоны и коды из ответов `templates(true)` и `techOperations("op", …, true)`. */
export function archivedSetOf(templates: Array<{ id: string; code?: string; archived?: boolean }>, ops: Array<{ archived?: boolean; fields: Record<string, string> }>): ArchivedSet {
  const found = templates.filter((item) => item.archived);
  return {
    templateIds: found.map((item) => item.id),
    names: Object.fromEntries(found.map((item) => [item.id, item.code || ""])),
    codes: [...new Set([...found.map((item) => item.code || ""), ...ops.filter((row) => row.archived).map((row) => row.fields.opNumber || row.fields["Номер"] || "")]
      .map(codeKey).filter(Boolean))],
  };
}

type Document = { operations?: unknown; build_config?: unknown } | null | undefined;
type OpLike = Record<string, unknown>;
const listOf = (value: unknown): OpLike[] => (Array.isArray(value) ? value.filter((item): item is OpLike => !!item && typeof item === "object") : []);

/** Операции, которые ЭТК уже содержит: её документ и сохранённая форма генератора (`inputs` / `build_config.ops`). */
export function keptOfDocument(document: Document): Kept {
  const codes = new Set<string>();
  const ids = new Set<string>();
  let undecided = false;
  const take = (code: unknown, templateId: unknown) => {
    const key = codeKey(code);
    const keys = templateKeys(templateId);
    if (!key && !keys.length) { undecided = true; return; }
    if (key) codes.add(key);
    keys.forEach((id) => ids.add(id));
  };
  listOf(document?.operations).forEach((op) => take(op.code, op.template_id));
  const forms = [document?.build_config].map((form) => (form && typeof form === "object" ? (form as { ops?: unknown }).ops : undefined));
  forms.forEach((ops) => listOf(ops).filter((op) => op.opNum || op.templateId || op.code).forEach((op) => take(op.opNum || op.code, op.templateId)));
  return { codes: [...codes], ids: [...ids], undecided };
}

type Refs = { templates: Array<{ id: string; title: string }>; ops: Array<{ opNumber: string }>; library?: Array<{ id: string; code: string }>; archived: ArchivedSet };

/** Справочники генератора для этой ЭТК: архивные операции остаются только тем, что в ней уже есть. Выбор «добавить новую» (`library`) архивных не содержит никогда. */
export function withoutArchived<R extends Refs>(refs: R, kept: Kept = NOTHING_KEPT): R {
  const { templateIds, codes } = refs.archived;
  if (!templateIds.length && !codes.length) return refs;
  const hiddenIds = new Set(templateIds);
  const hiddenCodes = new Set(codes);
  const isArchived = (id: string, code: string) => hiddenIds.has(id) || hiddenCodes.has(codeKey(code));
  const keptIds = new Set(kept.ids);
  const keptCodes = new Set(kept.codes);
  const hidden = (id: string, code: string) => isArchived(id, code) && !keptIds.has(id) && !keptCodes.has(codeKey(code));
  return {
    ...refs,
    templates: refs.templates.filter((item) => !hidden(item.id, item.title)),
    ops: refs.ops.filter((item) => !(hiddenCodes.has(codeKey(item.opNumber)) && !keptCodes.has(codeKey(item.opNumber)))),
    ...(refs.library ? { library: refs.library.filter((item) => !isArchived(item.id, item.code)) } : {}),
  };
}

/** Коды операций ЭТК, которые сейчас в архиве: строка «операция в архиве» на форме генератора. */
export function keptArchivedCodes(archived: ArchivedSet, kept: Kept, names: (code: string) => string): string[] {
  const set = new Set(kept.codes);
  return archived.codes.filter((code) => set.has(code)).map(names);
}

/** Операция листа ЭТК, чья карта сейчас в архиве (`codes` — ключи `codeKey` из GET /techcards/operations/archived): лист и
 *  печать пишут рядом «операция в архиве», а не показывают её обычной строкой. Сравнение — по коду, как у сервера. */
export function isArchivedOperation(operation: { code?: unknown } | Record<string, unknown>, codes: ReadonlySet<string>): boolean {
  const key = codeKey((operation as { code?: unknown }).code);
  return !!key && codes.has(key);
}
export const ARCHIVED_OPERATION_MARK = "операция в архиве";
