/* Шапка операции ЭТК — одна на все виды (обход 21.12, L07). Название: «У станка», «Полный по СТО», правка операции и
   строки «Проверки» / окна выпуска называют операцию одной функцией (TC-18: было «Резка с разделкой (1 ст.) — Провод НВ4
   0,5 мм²» у станка, «Резка с разделкой — разделка» в полном виде, «Опрессовка терминалов (А)» в окне выпуска).
   «Правлена»: момент правки по часам смотрящего, как в журнале (TC-04: шапка писала время сервера строкой). */

import { etkOpLabel } from "./etkSheetModel";
import { formatServerDateTime } from "./serverTime";

type Row = Record<string, unknown>;

const record = (value: unknown): Row => (value && typeof value === "object" && !Array.isArray(value) ? value as Row : {});

/** Название операции в карте: то, что генератор дал операции, с отличием от соседних одноимённых («· сторона А»). */
export function etkOperationTitle(operation: Row, document?: unknown): string {
  const doc = record(document);
  const all = Array.isArray(doc.operations) ? (doc.operations as unknown[]).filter((item): item is Row => !!item && typeof item === "object") : [];
  return etkOpLabel(operation, all.length ? all : [operation], record(doc.build_config));
}

// Правка операции до 21.12.2026 хранит время строкой сервера «21.12.2026 15:25» — это Москва.
const LEGACY = /^(\d{2})\.(\d{2})\.(\d{4})\s+(\d{2}):(\d{2})$/;

/** «21.12.2026 13:25» — момент правки операции (`edited.at`) по часам смотрящего: ISO-момент или прежняя строка сервера
 *  (московское время). Нераспознанное — как есть; пусто — пусто. */
export function etkEditedAt(value: unknown): string {
  const text = String(value ?? "").trim();
  if (!text) return "";
  const legacy = LEGACY.exec(text);
  const moment = legacy ? `${legacy[3]}-${legacy[2]}-${legacy[1]}T${legacy[4]}:${legacy[5]}:00+03:00` : text;
  return formatServerDateTime(moment) || text;
}
