/** Схема ПФ из данных доски: блоки (операции-ПФ) со входами, уровни сети, «кому быстрее всего». ЗАГЛУШКА — реализует T4. */
import type { BoardTask } from "./api";
import type { PfCandidate, PfKey, PfNode, PlanContext } from "./resourceBoardTypes";

/** Ключ ПФ операции задания (id операции) или будущего задания (`techcard_id:position`). */
export function pfKey(task: BoardTask, position: number, operationId?: string | null): PfKey {
  return operationId && !task.pending ? operationId : `${task.techcard_id ?? task.id}:${position}`;
}

/** Блоки схемы КБ по операциям задания и их `inputs`, с уровнем сети и окнами людей. */
export function pfNodes(_task: BoardTask, _plan: PlanContext): PfNode[] {
  return [];
}

/** Топ-3 человека, кто раньше всех закончит ПФ (допуск, отсутствие, вход готов не раньше конца входов). */
export function fastestFor(_key: PfKey, _nodes: PfNode[], _task: BoardTask, _plan: PlanContext): PfCandidate[] {
  return [];
}
