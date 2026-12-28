import type { ProductionTask } from "./api";
import { cuttingKindTitle, cuttingLook, cuttingRows, type CuttingGroup, type CuttingKind } from "./cuttingGroups";

// Две строки карточки задания, что нужны и «Сегодня»: отдельно от `ProductionQueue`, чтобы главная не тянула всю очередь.

/** Название группы резки в строке очереди: вид работы, группа, сколько КБ. */
export function cuttingTitle(group: CuttingGroup): string {
  const rows = cuttingRows(group);
  const look = cuttingLook(group);
  const kind = look === "batch" ? cuttingKindTitle[group.kind ?? "cut"] : look === "mixed" ? "Резка" : cuttingKindTitle[look as CuttingKind];
  return `${kind} · группа ${group.number} · ${rows.length} КБ`;
}

/** Выполнена ли карточка «Моих заданий»: операция выполнена или свою долю монтажник закончил. */
export function isDoneCard(task: ProductionTask): boolean {
  const operation = task.operations[0];
  return Boolean(operation && (operation.state === "выполнена" || operation.my_share?.finished_at));
}
