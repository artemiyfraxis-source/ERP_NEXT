import type { ProductionOperator, ProductionTask } from "./api";

// Отдельно от карточки задания: список исполнителей нужен странице до того, как карточку открыли.

// Мастер площадки ставит только своих (назначенных раньше оставляем, чтобы были видны); без площадки — всех.
export function ownSite(operators: ProductionOperator[], site: string, task: ProductionTask | null) {
  if (!site) return operators;
  const assigned = new Set(task?.operations.flatMap((operation) => operation.operator_ids) ?? []);
  return operators.filter((operator) => operator.site === site || assigned.has(operator.id));
}
