import { api } from "./api";

/* «Очередь станка» (production/machine_queue.py): шаги ЭТК открытых заданий для станка без управления, кроме резки
   (резка — в «Очереди резки»). Сервер читает все открытые задания — опрос раз в минуту. */

export interface MachineQueueEtk {
  /** «Жало», «Температура» … — название параметра ЭТК по-русски. */
  label: string;
  /** «» — в ЭТК не задано. */
  value: string;
  source: string;
}

/** Запись обжима шага ЭТК (`fields.crimpEnds`): один конец или сечение; пусто — `null`. Есть только у шагов опрессовки. */
export interface MachineQueueCrimp {
  terminal: string | null;
  wire: string | null;
  section: string | null;
  applicator: string | null;
  crimp_height: string | null;
  pull_force: string | null;
  /** Норма вне таблицы производителя (владелец 10.12.2026): «расчётная: … — подтвердить на пробных образцах»; норма производителя — `null`. */
  crimp_height_note?: string | null;
  pull_force_note?: string | null;
  /** Почему у этого провода нет нормы: ячейка базы не для одного провода. Высота другого провода шага — не его высота. */
  gap?: string;
}

export interface MachineQueueJob { id: string; number: string; progress_quantity: number | null }

export interface MachineQueueRow {
  key: string;
  task_id: string;
  operation_id: string;
  task_number: string;
  project: string;
  /** КБ. */
  item: string;
  /** Полуфабрикат. */
  pf: string;
  etk_position: string | number | null;
  /** Операция ЭТК по-русски. */
  step: string;
  planned: string;
  done: string;
  left: string;
  etk: MachineQueueEtk[];
  warnings: string[];
  /** Работа, начатая по этой строке. */
  job: MachineQueueJob | null;
  /** Только у шагов опрессовки. */
  crimp?: MachineQueueCrimp[];
  /** Плановое начало операции (ISO). */
  planned_start?: string | null;
}

/** Шаг опрессовки, в ЭТК которого не указан ни один станок: в очередь пресса он не попадает. */
export interface MachineQueueUnnamed { key: string; task_number: string; project: string; item: string; etk_position: number; step: string }

export interface MachineQueue { equipment_id: string; inventory: string; version: string; rows: MachineQueueRow[];
  /** Только у ответа сервера после 09.12; старый ответ — нет поля. */
  unnamed_crimps?: MachineQueueUnnamed[] }

export const machineQueueApi = {
  queue: (equipmentId: string, signal?: AbortSignal) =>
    api<MachineQueue>(`/api/production/machine-queue?equipment_id=${encodeURIComponent(equipmentId)}`, { signal }),
};
