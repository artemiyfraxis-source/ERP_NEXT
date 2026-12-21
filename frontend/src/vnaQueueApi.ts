import { api } from "./api";

/* Очередь стенда ВАЦ: `GET /api/production/vna-bench/queue` (`backend/app/workflows/vna_queue_api.py`) — что сегодня ждёт ВАЦ.
   В очереди только задания «Запущено» с замером КСВН по ЭТК и СИ, которым пора (или скоро) контроль. Ответ лёгкий и
   кэшируется на минуту: экран не опрашивает его по таймеру, а обновляет при открытии, при возврате в окно и после замера. */

export type VnaQueueVerdict = "pass" | "fail" | "held" | "none";

export interface VnaQueueUnit {
  serial_id: string;
  position: number;
  /** Заводской номер; у изделия без этикетки — null. */
  factory_number: string | null;
  verdict: VnaQueueVerdict;
  /** «годен» / «не годен» / «ждёт подтверждения» / «нет замера». */
  verdict_name: string;
  /** Время последнего замера (с поясом); null — замера нет. */
  measured_at: string | null;
}

export interface VnaQueueTask {
  task_id: string;
  number: string;
  project: string;
  /** КБ, например «КБ2». */
  kb: string;
  name: string;
  quantity: number;
  /** `ok` — ЭТК прочитана; `etk_unread` — документ ЭТК не читается: строка без норм и счёта. */
  state: "ok" | "etk_unread";
  state_text: string;
  /** Норма словами ЭТК: «≤ 1,35 до 6 ГГц»; null у непрочитанной ЭТК. */
  norm_text: string | null;
  control_text: string | null;
  /** Сколько изделий ещё мерить из скольких требует план («4 из 6»); null у непрочитанной ЭТК. */
  waiting: number | null;
  total: number | null;
  /** Изделия, которые ещё ждут замера (первые 50, по позиции). */
  units: VnaQueueUnit[];
  /** Сколько ждущих изделий не вошло в `units`. */
  units_more: number;
}

export interface VnaQueueInstrument {
  instrument_id: string;
  inventory_number: string;
  article: string | null;
  name: string;
  /** «зав. №» изготовителя. */
  serial_number: string | null;
  due_on: string | null;
  matings_left: number | null;
  /** `overdue` — контроль просрочен; `soon` — срок или ресурс подходит. */
  state: "overdue" | "soon";
  line: string;
}

export interface VnaQueue {
  generated_at: string;
  /** Сумма «ждут» по заданиям — число в заголовке блока. */
  waiting_total: number;
  tasks: VnaQueueTask[];
  instruments: VnaQueueInstrument[];
}

/** Срок кэша очереди: возврат в окно и повторное открытие экрана внутри него не ходят на сервер. */
export const VNA_QUEUE_CACHE_MS = 60_000;

let cached: { at: number; value: VnaQueue } | null = null;
let pending: Promise<VnaQueue> | null = null;

/** Очередь ВАЦ; `force` — после замера: кэш сбрасывается. Параллельные вызовы делят один запрос. */
export function loadVnaQueue(force = false): Promise<VnaQueue> {
  if (!force && cached && Date.now() - cached.at < VNA_QUEUE_CACHE_MS) return Promise.resolve(cached.value);
  if (pending) return pending;
  const request = api<VnaQueue>("/api/production/vna-bench/queue")
    .then((value) => {
      cached = { at: Date.now(), value };
      return value;
    })
    .finally(() => {
      pending = null;
    });
  pending = request;
  return request;
}

export function resetVnaQueueCache() {
  cached = null;
  pending = null;
}
