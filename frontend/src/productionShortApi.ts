import { api, type ProductionOperation, type ProductionTask } from "./api";

/* Закрытие задания с недостачей и сдача брака после доработки (обход 08.12, PB-2a часть B). Поля ответа сервера,
   которых ещё нет в общих типах `api.ts`: у операции — достижимое, потеря и записи брака, у задания — недостача. */

export interface StageDefect {
  id: string;
  number: string;
  version: number;
  quantity: string;
  status: string;
  operator_id: string;
  /** «Доработка» / «Списание» / «Использовать как есть»; null — решения нет. */
  disposition: string | null;
  reworked: string;
  /** Сколько ещё можно сдать после доработки (у решения «Доработка»), иначе "0". */
  rework_left: string;
}

export type ShortOperation = ProductionOperation & {
  reachable_quantity?: string;
  lost?: string;
  defects?: StageDefect[];
};

export type ShortTask = ProductionTask & { finished_short?: number; operations: ShortOperation[] };

export const UNDECIDED = "Ожидает решения";

export function finalOperation(task: ShortTask): ShortOperation | undefined {
  return task.operations.find((item) => item.final) ?? task.operations[task.operations.length - 1];
}

/** Сдано финальным этапом, недостача до тиража и брак без решения (номера по порядку этапов). */
export function taskShortfall(task: ShortTask): { good: number; short: number; undecided: string[] } {
  const good = Number(finalOperation(task)?.fact?.good ?? 0);
  const undecided = [...task.operations].sort((a, b) => a.position - b.position)
    .flatMap((item) => (item.defects ?? []).filter((defect) => defect.status === UNDECIDED).map((defect) => defect.number));
  return { good, short: Math.max(0, Math.ceil(task.quantity - good)), undecided };
}

/** Брак с решением «Доработка», который ещё можно сдать после доработки: запись и её этап. */
export function reworkRows(task: ShortTask): Array<{ defect: StageDefect; operation: ShortOperation }> {
  return [...task.operations].sort((a, b) => a.position - b.position).flatMap((operation) => (operation.defects ?? [])
    .filter((defect) => Number(defect.rework_left) > 0).map((defect) => ({ defect, operation })));
}

export const productionShortApi = {
  /** «Выполнено» с подтверждённой недостачей: число должно совпасть с недостачей на сервере (иначе 409). */
  closeShort: (taskId: string, version: number, short: number) =>
    api<{ task: ShortTask }>(`/api/production/tasks/${taskId}/status`, {
      method: "POST", body: JSON.stringify({ version, done: true, confirm_short: short }),
    }),
  /** «Сдать после доработки»: quantity штук по записи брака; operatorId — за монтажника (мастер). */
  rework: (defectId: string, version: number, quantity: number, operatorId?: string) =>
    api<{ warnings: string[] }>(`/api/production/defects/${defectId}/rework`, {
      method: "POST", body: JSON.stringify({ version, quantity, ...(operatorId ? { operator_id: operatorId } : {}) }),
    }),
};
