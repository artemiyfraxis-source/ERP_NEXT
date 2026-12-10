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
  /** Сдачи после доработки по записи (PB-2a-B2): нет поля — сервер старый, сдач не показываем. */
  hand_ins?: ReworkHandIn[];
}

/** Сдача после доработки по записи брака: коробка, штуки, кто и когда; cancellable — подсказка сервера (коробку никто не
 *  брал и не проверял, решение «Доработка»), окончательно решает «Отменить сдачу…». */
export interface ReworkHandIn {
  output_id: string;
  box_id: string;
  box: string;
  good: string;
  operator_id: string;
  at: string;
  box_status: string;
  cancellable: boolean;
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

/** Решение по браку словами окна недостачи: «не принято» / «списание» / «на доработке» / «использовать как есть». */
export function decisionWord(defect: StageDefect): string {
  if (!defect.disposition) return "не принято";
  if (defect.disposition === "Доработка") return "на доработке";
  return defect.disposition.toLowerCase();
}

/** Брак за недостачей: записи брака задания с недоработанными штуками (брак − доработано), по порядку этапов. */
export function shortfallDefects(task: ShortTask): Array<{ defect: StageDefect; operation: ShortOperation; pieces: number }> {
  return [...task.operations].sort((a, b) => a.position - b.position).flatMap((operation) => (operation.defects ?? [])
    .map((defect) => ({ defect, operation, pieces: Number(defect.quantity) - Number(defect.reworked) }))
    .filter((row) => row.pieces > 0));
}

/** Брак с решением «Доработка», который ещё можно сдать после доработки: запись и её этап. */
export function reworkRows(task: ShortTask): Array<{ defect: StageDefect; operation: ShortOperation }> {
  return [...task.operations].sort((a, b) => a.position - b.position).flatMap((operation) => (operation.defects ?? [])
    .filter((defect) => Number(defect.rework_left) > 0).map((defect) => ({ defect, operation })));
}

/** Сдачи после доработки по заданию (по порядку этапов и времени): запись брака, её этап и сдача. */
export function handInRows(task: ShortTask): Array<{ defect: StageDefect; operation: ShortOperation; handIn: ReworkHandIn }> {
  return [...task.operations].sort((a, b) => a.position - b.position).flatMap((operation) => (operation.defects ?? [])
    .flatMap((defect) => (defect.hand_ins ?? []).map((handIn) => ({ defect, operation, handIn }))));
}

/** Почему сдачу после доработки уже не отменить — словом в строке (кнопки нет). */
export function handInState(defect: StageDefect, handIn: ReworkHandIn): string {
  if (handIn.cancellable) return "";
  if (defect.disposition !== "Доработка") return "остаток списан";
  if (handIn.box_status === "Подтверждена") return "принята ОТК";
  return "взята дальше";
}

export const productionShortApi = {
  /** «Выполнено» с подтверждённой недостачей: число должно совпасть с недостачей на сервере (иначе 409). */
  closeShort: (taskId: string, version: number, short: number) =>
    api<{ task: ShortTask }>(`/api/production/tasks/${taskId}/status`, {
      method: "POST", body: JSON.stringify({ version, done: true, confirm_short: short }),
    }),
  /** «Сдать после доработки»: quantity штук по записи брака; operatorId — за монтажника (мастер). key — ключ повтора:
   *  тот же до определённого ответа сервера, повтор после потерянного ответа отдаёт ту же сдачу. */
  rework: (defectId: string, version: number, quantity: number, key: string, operatorId?: string) =>
    api<{ warnings: string[] }>(`/api/production/defects/${defectId}/rework`, {
      method: "POST", headers: { "Idempotency-Key": key },
      body: JSON.stringify({ version, quantity, ...(operatorId ? { operator_id: operatorId } : {}) }),
    }),
  /** «Отменить сдачу после доработки…»: сдача и её коробка удаляются, штуки снова «осталось доработать»; version —
   *  версия записи брака из формы, reason — почему (в журнал). */
  cancelRework: (outputId: string, version: number, reason: string) =>
    api<{ warnings: string[] }>(`/api/production/rework-outputs/${outputId}/cancel`, {
      method: "POST", body: JSON.stringify({ version, reason }),
    }),
  /** «Списать остаток доработки…»: остаток брака «Доработка» — «Списание». */
  scrapRest: (defectId: string, version: number, reason: string) =>
    api<{ warnings: string[]; scrapped: string }>(`/api/production/defects/${defectId}/scrap-rest`, {
      method: "POST", body: JSON.stringify({ version, reason }),
    }),
};
