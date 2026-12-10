import { api } from "./api";

/* «Сроки проектов» планировщика (`workflows/project_deadlines_api.py`): дедлайн, прогноз готовности «Загрузки», запас в
   рабочих днях, шаг, который держит проект, и чей он. Только чтение. */

export type DeadlineState = "не успевает" | "риск" | "нет прогноза" | "в срок" | "без срока";
/** Куда ведёт строка: карточка проекта, комплектация, «План по людям», ОТК, приёмка с производства. */
export type DeadlinePlace = "project" | "kitting" | "plan" | "quality" | "intake" | "";

export interface DeadlineRow {
  project: string;
  customer: string;
  deadline: string | null;
  /** Рабочих дней до дедлайна от сегодня (минус — прошёл). */
  work_days_left: number | null;
  /** Прогноз готовности «Загрузки». */
  ready: string | null;
  state: DeadlineState;
  /** Почему нет прогноза (пусто, если он есть). */
  no_forecast: string;
  /** Рабочих дней между прогнозом и дедлайном: плюс — запас, минус — опоздание. */
  slack_days: number | null;
  hours: number | null;
  stage: string;
  /** Операций запущенных заданий без исполнителя. */
  unassigned: number;
  step: string;
  owner: string;
  place: DeadlinePlace;
}

export interface ProjectDeadlinesData {
  today: string;
  rows: DeadlineRow[];
}

export const projectDeadlinesApi = {
  load: () => api<ProjectDeadlinesData>("/api/production/deadlines"),
};
