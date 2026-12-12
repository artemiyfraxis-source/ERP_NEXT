/** Журнал ревизий ЭТК: кто выпустил, и список «Что изменилось» у автоматической ревизии. */

export interface RevisionChange { operation_key: string; label: string; field: string; old: unknown; new: unknown }

export interface RevisionAccepted { text: string; reason: string; by: string; at: string }

/** Принятое как есть в этой ревизии (`diff.accepted`: кто и когда — от сервера). */
export function revisionAccepted(diff: unknown): RevisionAccepted[] {
  const raw = diff && typeof diff === "object" && !Array.isArray(diff) ? (diff as { accepted?: unknown }).accepted : null;
  if (!Array.isArray(raw)) return [];
  return raw.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object" && String(item.reason ?? "").trim() !== "")
    .map((item) => ({ text: String(item.text || item.key || ""), reason: String(item.reason), by: String(item.by ?? ""), at: String(item.at ?? "") }));
}

/** Список изменений ревизии: массив {operation_key, label, field, old, new} (или обёртка {changes: [...]}). */
export function revisionChanges(diff: unknown): RevisionChange[] {
  const raw = Array.isArray(diff) ? diff : diff && typeof diff === "object" ? (diff as { changes?: unknown }).changes : null;
  if (!Array.isArray(raw)) return [];
  return raw.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object").map((item) => ({
    operation_key: String(item.operation_key ?? ""), label: String(item.label ?? ""), field: String(item.field ?? ""),
    old: item.old, new: item.new,
  }));
}

/** Значение в таблице изменений: пусто — тире, список — через «; », остальное как есть. */
export function changeValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (Array.isArray(value)) return value.length ? value.map(changeValue).join("; ") : "—";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

export function revisionActor(revision: { source?: string; actor_name: string }): string {
  return revision.source === "auto" ? "автоматически" : revision.actor_name;
}

/** Изменения по операциям, в порядке появления. */
export function changesByOperation(changes: RevisionChange[]): { key: string; label: string; items: RevisionChange[] }[] {
  const groups = new Map<string, { key: string; label: string; items: RevisionChange[] }>();
  for (const change of changes) {
    const key = change.operation_key || change.label;
    const group = groups.get(key) ?? { key, label: change.label || change.operation_key, items: [] };
    group.items.push(change);
    groups.set(key, group);
  }
  return [...groups.values()];
}

/** Что изменила ревизия, одной строкой для подвала листа: «изменена операция 8», «изменены операции 3, 8», «изменены все операции» (`total` — всего в карте),
 *  «изменено операций: 9» (больше шести), «изменена схема ПФ».
 *  `positionOf` по ключу операции даёт её номер в ЭТК; ключ без операции в документе пропускается. Нет списка изменений
 *  (первый выпуск, старая ревизия без diff) — пустая строка: не выдумываем. */
export function revisionSummary(diff: unknown, positionOf: (operationKey: string) => number | null, total = 0): string {
  const changes = revisionChanges(diff);
  const positions = [...new Set(changes.filter((item) => item.operation_key).map((item) => positionOf(item.operation_key))
    .filter((value): value is number => value !== null))].sort((a, b) => a - b);
  const parts: string[] = [];
  // После массового перевыпуска «операции 1, 2, 3, … 23» не читается: все операции — словом, больше шести — числом.
  if (positions.length > 1 && total > 0 && positions.length >= total) parts.push("изменены все операции");
  else if (positions.length > 6) parts.push(`изменено операций: ${positions.length}`);
  else if (positions.length) parts.push(`${positions.length === 1 ? "изменена операция" : "изменены операции"} ${positions.join(", ")}`);
  if (changes.some((item) => !item.operation_key && /схем/i.test(item.field || item.label))) parts.push("изменена схема ПФ");
  return parts.join("; ");
}
