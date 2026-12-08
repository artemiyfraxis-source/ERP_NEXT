import { api } from "./api";
import type { BoardAssignResult, ProductionMachineBinding } from "./api";

/** Окно доли ДО действия (что вернёт «Отменить»). `operator_id: null` — доли до действия не было: при возврате снимают
 *  долю `remove_operator_id`. `task_version` — версия задания ПОСЛЕ действия (по ней доска проверяет, что её не меняли). */
export interface BoardWindowBefore {
  task_id: string;
  task_version: number;
  operation_id: string;
  operator_id: string | null;
  remove_operator_id: string | null;
  start: string | null;
  finish: string | null;
  quantity: number | null;
}

/** Ответ /board/move и /board/assign: как у назначения, плюс окна до действия. */
export type BoardMoveResult = BoardAssignResult & { before: BoardWindowBefore[] };

export interface BoardMovePayload {
  operation_id: string;
  task_id: string;
  task_version: number;
  from_operator_id: string;
  to_operator_id: string;
  requested_start?: string | null;
  machine_bindings?: ProductionMachineBinding[];
}

/** Ответ /board/unassign: задание после снятия, предупреждения и окна до снятия (для «Отменить»). */
export interface BoardUnassignResult {
  task: { id: string; number: string; version: number; status: string };
  warnings: string[];
  before: BoardWindowBefore[];
}

export interface BoardRestoreResult {
  tasks: Array<{ id: string; number: string; version: number; status: string }>;
  /** Окна до самой отмены — чтобы её повторить. */
  before: BoardWindowBefore[];
  /** «ПЗ-0123: … — назначено без станка», если возвращённой доле станок не назначить. */
  warnings?: string[];
}

export const boardMoveApi = {
  /** Долю операции — другому монтажнику и/или на другое время одной транзакцией. 409 — доска устарела. */
  move: (payload: BoardMovePayload) =>
    api<BoardMoveResult>("/api/production/board/move", { method: "POST", body: JSON.stringify(payload) }),
  /** «Снять» монтажника с операции: окна до снятия (снятая доля и сдвинутые у бригады) — в `before`. 409 — доска устарела. */
  unassign: (payload: { task_id: string; task_version: number; operation_id: string; operator_id: string }) =>
    api<BoardUnassignResult>("/api/production/board/unassign", { method: "POST", body: JSON.stringify(payload) }),
  /** «Отменить»: вернуть окна `before` (из move/assign) ровно как были. 409 «Доска изменилась…» — после действия задания менялись. */
  restore: (before: BoardWindowBefore[]) => {
    const versions = new Map<string, number>();
    for (const item of before) versions.set(item.task_id, item.task_version);
    return api<BoardRestoreResult>("/api/production/board/restore", {
      method: "POST",
      body: JSON.stringify({
        items: before,
        expected: [...versions].map(([task_id, task_version]) => ({ task_id, task_version })),
      }),
    });
  },
};

/** Версии заданий ДО действия по списку окон `before` (для UndoStep.from): только задания, что были на доске. */
export function versionsBefore(before: BoardWindowBefore[], known: ReadonlyMap<string, number>): Record<string, number> {
  const result: Record<string, number> = {};
  for (const item of before) {
    const version = known.get(item.task_id);
    if (version !== undefined) result[item.task_id] = version;
  }
  return result;
}

/** После отмены шага `done`: у каждого задания из ответа новая версия. Более старые шаги ждут версию «после своего действия»,
 *  а это ровно та, с какой начался отменённый шаг (`done.from`) — заменяем её новой, иначе вторая отмена получит 409. */
export function rebaseSteps<T extends { before: BoardWindowBefore[] }>(
  steps: T[], done: { from?: Record<string, number> }, restored: Array<{ id: string; version: number }>,
): T[] {
  const started = done.from ?? {};
  const fresh = new Map(restored.map((item) => [item.id, item.version]));
  return steps.map((step) => ({
    ...step,
    before: step.before.map((item) => {
      const next = fresh.get(item.task_id);
      return next !== undefined && started[item.task_id] === item.task_version ? { ...item, task_version: next } : item;
    }),
  }));
}
