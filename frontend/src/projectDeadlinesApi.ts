import { api } from "./api";

/* «Сроки проектов» планировщика (`workflows/project_deadlines_api.py`): срок, «горит» (правило «Проектов» и главной),
   прогноз готовности «Загрузки», запас в рабочих днях и состояние из него, шаг, который держит проект, чей он и может ли
   смотрящий его сделать (`can`). Только чтение. */

export type DeadlineState = "не успевает" | "риск" | "нет прогноза" | "в срок" | "без срока";
/** Куда ведёт строка: карточка проекта, комплектация, «План по людям», ОТК, приёмка с производства, техкарты, снабжение. */
export type DeadlinePlace = "project" | "kitting" | "plan" | "quality" | "intake" | "techcards" | "procurement" | "";

/** Один шаг проекта: чей он, где делается и может ли смотрящий его сделать. */
export interface DeadlineStep { step: string; owner: string; place: DeadlinePlace; can: boolean }

export interface DeadlineRow {
  project: string;
  customer: string;
  deadline: string | null;
  /** Рабочих дней до дедлайна от сегодня (минус — прошёл). */
  work_days_left: number | null;
  /** Срок горит: не больше 5 рабочих дней или прошёл — то же правило, что в «Проектах» и на главной. */
  burning: boolean;
  /** Прогноз готовности «Загрузки». */
  ready: string | null;
  /** Конец плана: самое позднее плановое окно ещё не сделанных операций запущенных заданий проекта (то, что назначил мастер). */
  planned_finish: string | null;
  /** Прогноз — лишь нижняя граница: есть нераспределённые ПФ, «Загрузка» ставит их на любую свободную мощность. */
  ready_lower_bound: boolean;
  /** Чем считан запас: позднее из прогноза и конца плана. */
  slack_basis: "прогноз" | "план";
  /** Из запаса в рабочих днях: < 0 «не успевает», 0–2 «риск», ≥ 3 «в срок». */
  state: DeadlineState;
  /** Почему нет прогноза (пусто, если он есть). */
  no_forecast: string;
  /** Рабочих дней между прогнозом и дедлайном: плюс — запас, минус — опоздание. */
  slack_days: number | null;
  hours: number | null;
  stage: string;
  /** ПФ запущенных заданий без исполнителя (как на доске); пока они есть, прогноза нет. */
  unassigned: number;
  step: string;
  owner: string;
  place: DeadlinePlace;
  /** Смотрящий может сделать этот шаг (правка нужного раздела); нет — шаг текстом, кто его делает. */
  can: boolean;
  /** Каждый шаг отдельно: отправка на комплектацию (менеджер) идёт параллельно выпуску ТК (технолог). `step` и `owner` — они же
   *  строкой, `place` и `can` — первого; прежний сервер присылает только их. */
  steps?: DeadlineStep[];
}

export interface ProjectDeadlinesData {
  today: string;
  rows: DeadlineRow[];
}

export const projectDeadlinesApi = {
  load: () => api<ProjectDeadlinesData>("/api/production/deadlines"),
};
