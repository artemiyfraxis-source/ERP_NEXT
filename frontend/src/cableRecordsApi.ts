import { ApiError, api, cableTab, failureText, type CableDiameters, type CableKind, type HookupPayload, type TechOperationRecord } from "./api";
import { refusedFields } from "./recordFields";

/* Запись кабеля и провода — одним запросом (REF-W01, MISS-references-2): ячейки строки, D1–D3, строение монтажного провода
   и перенос в другой список сервер пишет одной транзакцией (`POST` / `PATCH /tech-operations`), отказ любой части не
   оставляет ничего. */

export type FieldEdit = { field: string; old: string; value: string };
export type DiametersPart = { dia_id: string | null; old: Record<string, string>; value: Record<string, string> };
export type HookupPart = HookupPayload & { old: HookupPayload | null };
/** Коаксиальный кабель получил другую марку: какие D1–D3 у него теперь и какие разъёмы ещё называют прежнюю. */
export type MarkChange = { old: string; new: string; dia: CableDiameters | null; connectors: Array<{ id: string; article: string; wire: string }> };
/** Кто называет марку, которую сервер отказался менять (рядом с `detail` отказа). */
export type MarkInUse = { text: string; places: string[]; connectors: Array<{ article: string; wire: string }> };

export const cableRecordsApi = {
  create: (kind: CableKind, fields: Record<string, string>, parts: { hookup?: HookupPart; diameters?: DiametersPart } = {}) =>
    api<TechOperationRecord>("/api/references/tech-operations", { method: "POST", body: JSON.stringify({ tab: cableTab(kind), fields, ...parts }) }),
  save: (recordId: string, edits: FieldEdit[], parts: { hookup?: HookupPart; diameters?: DiametersPart; moveTo?: CableKind } = {}) => {
    const { moveTo, ...rest } = parts;
    return api<TechOperationRecord & { mark_change?: MarkChange }>(`/api/references/tech-operations/${recordId}`, {
      method: "PATCH", body: JSON.stringify({ edits, ...rest, ...(moveTo ? { tab: cableTab(moveTo) } : {}) }) });
  },
};

// Слова отказа → «поле: причина», как их раскладывает окно записи. Сервер называет поля строения своими именами.
const WORDS: Array<[RegExp, string]> = [
  [/^Марка провода обязательна/i, "Марка: заполните — провод без марки не найти"],
  [/^Серия провода обязательна/i, "series: заполните"],
  [/^Выберите сечение из таблицы сечений/i, "gauge_id: выберите сечение из списка"],
  [/^Наружный Ø, мм:/i, "outer_d_mm:"],
  [/^Напряжение, В:/i, "voltage_v:"],
  [/^Темп\. от, °C:/i, "temp_min_c:"],
  [/^Темп\. до, °C:/i, "temp_max_c:"],
  [/^Температура «от» должна быть ниже «до»/i, "temp_min_c: должна быть ниже «до»"],
];
const GAUGE_WORDS: Array<[RegExp, string]> = [
  [/^AWG укажите целым числом/i, "awg: укажите целым числом"],
  [/^Такой AWG уже есть/i, "awg: такой уже есть"],
  [/^Такое сечение уже есть/i, "section_mm2: такое уже есть"],
];
const reworded = (text: string, words: Array<[RegExp, string]>) =>
  words.reduce((now, [pattern, to]) => now.replace(pattern, to), text);

/** Отказ для окна записи: поле впереди причины; 409, который не про чужую правку («Запись занята…», «прежней строки больше
    нет»), остаётся словами сервера — перечитывать нечего, а окно на каждый 409 обещало бы «читаем её заново». */
export function windowFailure(reason: unknown, kind: "wire" | "cable" | "gauge", fallback: string): Error {
  let text = failureText(reason, fallback);
  if (kind === "wire") text = reworded(text, WORDS);
  if (kind === "gauge") text = reworded(text, GAUGE_WORDS);
  const body = reason instanceof ApiError ? reason.body as { existing?: unknown } | undefined : undefined;
  if (body?.existing && !/^Марка:/.test(text)) text = `Марка: ${text}`;
  const stale = reason instanceof ApiError && reason.status === 409 && /уже поменяли/i.test(text);
  return Object.assign(new Error(text), stale ? { status: 409 } : {});
}

/** Марку нельзя сменить: её называют карточки, наборы, разъёмы. `null` — отказ о другом. */
export function markInUse(reason: unknown): MarkInUse | null {
  if (!(reason instanceof ApiError) || reason.status !== 422) return null;
  const body = reason.body as { places?: unknown; connectors?: unknown } | undefined;
  if (!Array.isArray(body?.places) || !Array.isArray(body?.connectors)) return null;
  return { text: reason.message.replace(/^Марка:\s*/, ""), places: body.places as string[], connectors: body.connectors as MarkInUse["connectors"] };
}

/** Какие из этих полей успел поменять коллега (по словам отказа). */
export function staleFields(text: string, names: string[]): string[] {
  const { fields } = refusedFields(text, names, (name) => name);
  return names.filter((name) => /уже поменяли/i.test(fields[name] ?? ""));
}
