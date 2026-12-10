import { api } from "./api";
import type { TodayOperationRef, TodayPersonState } from "./productionTodayApi";

/* «Цех сейчас» мастера участка (`workflows/shop_now_api.py`): кто чем занят, что ждёт и стоит, станки — одним чтением.
   Что можно сделать в строке, решает сервер по правам смотрящего (`can`, `can_end`). */

export interface ShopNowPerson {
  id: string;
  name: string;
  state: TodayPersonState;
  work: (TodayOperationRef & {
    since: string | null;
    paused_since: string | null;
    /** Доля монтажника в этой операции, шт; null — доли с окном нет. */
    quantity: number | null;
    done: number | null;
    remaining: number | null;
  }) | null;
  downtime: {
    id: string;
    reason_name: string;
    reason: string;
    since: string;
    task_number: string;
    project: string;
    item: string;
    task_id: string | null;
    can_end: boolean;
  } | null;
  absence: { kind: string; from: string; to: string } | null;
  planned: number;
  done: number;
  next: (TodayOperationRef & { planned_start: string | null }) | null;
}

export type ShopWaitingKind = "late" | "task_late" | "downtime" | "blocker" | "skill" | "input" | "etk" | "kit";
export type ShopFix = "task" | "skills" | "techcards" | "issues" | "prodplan" | "workload";

export interface ShopWaiting {
  kind: ShopWaitingKind;
  project: string;
  item: string;
  task_id: string | null;
  task_number: string;
  operation_id: string | null;
  position: number | null;
  stage: string;
  operator_name: string;
  /** С какого времени стоит (простой, блокер); null — у просроченного. */
  since: string | null;
  /** Какой срок прошёл: плановый конец доли или срок задания; null — у причин. */
  due: string | null;
  reason: string;
  remaining: number | null;
  fix: ShopFix;
  downtime_id: string | null;
  can_end: boolean;
}

/** Одно из четырёх слов: каждое состояние станка каждого вида сведено к ним на сервере (`shop_now_api.MACHINE_WORDS`). */
export type MachineWord = "работает" | "стоит" | "наладка" | "нет связи";

export interface ShopMachine {
  inventory: string;
  equipment_id: string | null;
  name: string;
  state: MachineWord;
  /** Что сообщает станок своими словами. */
  reported: string;
  /** Станок сообщает аварию. */
  alarm: boolean;
  job: string;
  done: number | null;
  of: number | null;
  /** `done` — за сегодня (маркиратор: этикеток), иначе счётчик станка. */
  today: boolean;
  downtime: { reason: string; since: string } | null;
  last_seen: string | null;
}

export interface ShopNow {
  today: string;
  now: string;
  working_day: boolean;
  shift: { start: string; finish: string };
  site: string;
  sites: string[];
  can_switch: boolean;
  can: { assign: boolean; end_downtime: boolean; pick_kit: boolean; issue_etk: boolean };
  people: ShopNowPerson[];
  waiting: ShopWaiting[];
  handed: Array<{ task_id: string; task_number: string; project: string; item: string; name: string; quantity: number; delivered: number; remaining: number; deadline: string | null }>;
  machines: ShopMachine[];
  machines_offline: number;
}

/** То, что экран перечитывает раз в минуту: шапка, люди, станки (без «Ждёт и стоит»). */
export type ShopNowLive = Omit<ShopNow, "waiting" | "handed">;

const query = (site: string) => (site ? `?site=${encodeURIComponent(site)}` : "");

export const shopNowApi = {
  load: (site = "") => api<ShopNow>(`/api/production/shop-now${query(site)}`),
  people: (site = "") => api<ShopNowLive>(`/api/production/shop-now/people${query(site)}`),
};
