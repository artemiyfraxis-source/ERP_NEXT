import type { ProductionPlanRow, ProductionPlanSheetCell } from "./api";

/* Поля плана, которые сервер уже присылает, а общий тип `ProductionPlanRow` ещё не описывает: читаем их здесь,
   не трогая `api.ts`. Старый ответ без этих полей читается как раньше. */

/** Просроченная работа проекта: задание и этап, плановые даты и на сколько дней опоздали. */
export interface PlanOverdueWork { task: string; stage: string; planned_start: string; planned_finish: string; days_late: number }

/** Есть ли у проекта карточка набора в ERP; поле не пришло — считаем, что есть. */
export function hasCard(row: ProductionPlanRow): boolean {
  return (row as ProductionPlanRow & { has_card?: boolean }).has_card !== false;
}

/** Просроченные работы проекта (сервер: `calendar.overdue`). */
export function overdueWork(row: ProductionPlanRow): PlanOverdueWork[] {
  return (row.calendar as (ProductionPlanRow["calendar"] & { overdue?: PlanOverdueWork[] }) | undefined)?.overdue ?? [];
}

/** Откуда значение ячейки, если не из фактов: «mark» — от ручной отметки «Комплект набран». */
export function cellSource(cell: ProductionPlanSheetCell | undefined): string {
  return (cell as (ProductionPlanSheetCell & { source?: string }) | undefined)?.source ?? "";
}

/** Метка просрочки в ячейке «сегодня». */
export function lateWords(days: number): string {
  return `просрочено ${days} дн`;
}
