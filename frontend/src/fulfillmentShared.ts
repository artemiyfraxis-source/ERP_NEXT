import { ApiError, failureText } from "./api";
import type { FulfillmentLine } from "./api";
import { absentMark } from "./FulfillmentBulkLots";
import { closedLine } from "./FulfillmentPage";

/* Общее для доски, окон и таблицы «Комплектация и выдача»: позиция = артикул + название + единица (деление строки по
   партиям позицию не умножает), счётчики в позициях и текст «заявку изменили». */

// Единица позиции — как `_unit_key` сервера (fulfillment/domain.py): «шт» ≡ «Шт.», «м» ≡ «m»; иначе одна позиция с разным
// написанием единицы делилась на экране на две группы, а сервер считает норму по одной.
const UNIT_SYNONYMS: Record<string, string> = { m: "м", "метр": "м", "метры": "м", "штука": "шт", pcs: "шт" };
export function unitKey(unit: string | null | undefined): string {
  const folded = String(unit ?? "").trim().replace(/\.+$/, "").toLocaleLowerCase("ru");
  return UNIT_SYNONYMS[folded] ?? folded;
}

/** Позиция комплекта — артикул + название + единица (как `portion_group_key` сервера при выдаче частями). */
export function positionKey(line: Pick<FulfillmentLine, "article" | "name" | "unit">): string {
  const fold = (value: unknown) => String(value ?? "").trim().toLocaleLowerCase("ru");
  return [fold(line.article), fold(line.name), unitKey(line.unit)].join("|");
}

/** Потребность каждой позиции на всю КБ: сумма её строк (выданные части, партии, ожидание). */
export function positionNeeds(lines: readonly FulfillmentLine[]): Map<string, number> {
  const need = new Map<string, number>();
  for (const line of lines) need.set(positionKey(line), (need.get(positionKey(line)) ?? 0) + Number(line.requirement));
  return need;
}

export interface PositionStats {
  /** Позиций всего; позиция набрана, когда закрыты все её строки. */
  total: number;
  done: number;
  /** Открытые позиции, все открытые строки которых отмечены «нет на складе». */
  absent: number;
  /** Открытые позиции, ждущие ГРН. */
  waiting: number;
}

/** Счётчики КБ в позициях: одна позиция — одна единица, сколько бы партий ни закрывало её строки. */
export function positionStats(lines: readonly FulfillmentLine[]): PositionStats {
  const groups = new Map<string, FulfillmentLine[]>();
  for (const line of lines) {
    const key = positionKey(line);
    groups.set(key, [...(groups.get(key) ?? []), line]);
  }
  const stats: PositionStats = { total: groups.size, done: 0, absent: 0, waiting: 0 };
  for (const list of groups.values()) {
    const open = list.filter((line) => !closedLine(line));
    if (open.length === 0) stats.done += 1;
    else if (open.every((line) => absentMark(line) !== null)) stats.absent += 1;
    else stats.waiting += 1;
  }
  return stats;
}

/** Текст, когда сервер ответил 409: заявку изменили, список перечитан. */
export const RENEWED_TEXT = "Заявку уже изменили — данные обновлены";

/** Текст ошибки действия: для 409 — «заявку уже изменили», иначе причина сервера. */
export const actionFailure = (reason: unknown, fallback: string) =>
  reason instanceof ApiError && reason.status === 409 ? RENEWED_TEXT : failureText(reason, fallback);
