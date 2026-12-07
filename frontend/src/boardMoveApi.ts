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

export interface BoardRestoreResult {
  tasks: Array<{ id: string; number: string; version: number; status: string }>;
  /** Окна до самой отмены — чтобы её повторить. */
  before: BoardWindowBefore[];
}

export const boardMoveApi = {
  /** Долю операции — другому монтажнику и/или на другое время одной транзакцией. 409 — доска устарела. */
  move: (payload: BoardMovePayload) =>
    api<BoardMoveResult>("/api/production/board/move", { method: "POST", body: JSON.stringify(payload) }),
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
