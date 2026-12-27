import { api, type KitsetRunResult, type KitsetTile } from "./api";

/** Шаг «Дальше» и где он делается. Шагов два, когда их делают разные люди сразу: отправка на комплектацию и выпуск ТК.
 *  `next_step` — они же одной строкой, `next_place` — место первого; прежний сервер присылает только их. */
export interface NextStepItem { step: string; place: string }

/** Шаги «Дальше» из ответа, и прежнего тоже. */
export function nextSteps(row: { next_step?: string; next_place?: string; next_steps?: NextStepItem[] } | null | undefined): NextStepItem[] {
  return row?.next_steps ?? (row?.next_step ? [{ step: row.next_step, place: row.next_place ?? "" }] : []);
}

/** Строка таблицы «Проекты» (UX-проход 09.12.2026, макет manager 01): плитка проекта плюс срок, остаток рабочих дней,
 *  тираж / изготовлено (принято на склад ГП) / отгружено (уехало) и ожидаемый приход комплектующих. Числа — строками
 *  без лишних нулей, как у остальных количеств API. */
export interface ProjectRow extends KitsetTile {
  deadline?: string | null;
  work_days_left?: number | null;
  /** Срок горит — правило сервера `project_deadlines.burning` (≤ 5 рабочих дней по календарю цеха или просрочен). */
  burning?: boolean;
  /** «Дальше» по лестнице этапов (`project_now.next_step`). */
  next_step?: string;
  /** Где делается шаг: tc · kit · shop · qc · stock · ship · send · run · close (`project_now.next_action`); пусто — шага нет. */
  next_place?: string;
  next_steps?: NextStepItem[];
  /** Работы по проекту больше нет: отменён, этап «Отгружено» или весь тираж уехал (`project_now.work_over`) — срок не горит, ТК и
   *  комплект ему не нужны. Прежний сервер не присылает. */
  work_over?: boolean;
  ordered?: string;
  made?: string;
  shipped?: string;
  blocker_text?: string;
  kit_eta?: string | null;
  /** Проект отменён (терминальный статус реестра или журнала). */
  terminal?: boolean;
}

export interface ProjectList {
  items: ProjectRow[];
  statuses: string[];
  stages?: string[];
  terminals?: string[];
  blockers?: string[];
}

export const projectsListApi = {
  list: (sort = "upd") => api<ProjectList>(`/api/techcards/kitsets?sort=${encodeURIComponent(sort)}`),
};

/** Строка КБ вкладки «Где сейчас»: числа — строками; `null` — раздел читателю не открыт, число не показывается. */
export interface ProjectNowKb {
  index: string;
  name: string;
  run: string;
  /** Заявка на комплектацию словом («отправлен», «набран», «выдан», «не отправлен»); пусто — комплектация не открыта. */
  kit: string;
  kit_request: string;
  /** Подсказка к слову комплектации: «Комплект выдан не полностью — остаток закрыт». */
  kit_note?: string;
  in_work: string | null;
  task_id: string | null;
  tasks: number;
  defects: number | null;
  accepted: string | null;
  waiting_pack: string | null;
  packed: string | null;
  sent: string | null;
}

export interface ProjectNow {
  project: string;
  customer: string;
  deadline: string | null;
  work_days_left: number | null;
  burning: boolean;
  next_step: string;
  next_place: string;
  next_steps?: NextStepItem[];
  ordered: string;
  made: string;
  shipped: string;
  blocker_text: string;
  kit_eta: string | null;
  terminal: boolean;
  /** Уехало сверх тиража, шт (по КБ набора); прежний сервер не присылает. */
  over_shipped?: string;
  rights: { work: boolean; quality: boolean; shipping: boolean; kitting: boolean };
  kbs: ProjectNowKb[];
}

export const projectNowApi = {
  now: (project: string) => api<ProjectNow>(`/api/techcards/kitsets/${encodeURIComponent(project)}/now`),
};

/** Что сделает смена тиража КБ — предпросмотр сервера (`POST …/run/preview`, ревью #1343 B1): тот же `change_kitset_run`,
 *  откатанный. Окно показывает только это — своих расчётов у окна нет. */
export interface RunPreview {
  project: string;
  index: string;
  run_from: string;
  run_to: string;
  /** Версия карточки, с которой считан предпросмотр. */
  version: number;
  /** Отказ: такой тираж сервер не примет (меньше принятого на склад ГП, не целое число). */
  refusals: string[];
  /** Сохранение — с кодами подтверждённых (`confirmed`): «work» — работа по КБ начата, «kit» — комплект выдан. */
  warnings: Array<{ code: string; text: string }>;
  lines: Array<{ art: string; name: string; unit: string; before: string; after: string; short: string | null }>;
  tasks?: number;
  /** «Заказано» готовой продукции КБ; null — строки ГП нет. */
  ordered?: { from: string; to: string } | null;
  ship_error?: string;
  kit?: { no: string; status: string; changed: boolean; note?: string; items?: Record<string, string> } | null;
  kit_error?: string;
  /** Запись, которую сохранение положит в «Историю», шаблоном: причина — на месте `reason_placeholder` в конце; пусто —
   *  тираж тот же (только пересчёт следом). */
  journal?: string;
  reason_placeholder?: string;
  reserve?: boolean;
}

export type RunSaved = KitsetRunResult & { journal?: string };

/** Тираж КБ: причина обязательна для смены (сервер пишет её в журнал в одной транзакции с тиражом); тот же тираж ещё
 *  раз — только пересчёт «Заказано» и заявки следом; `confirmed` — коды показанных и подтверждённых предупреждений предпросмотра. */
export const projectEditApi = {
  previewRun: (project: string, index: string, run: string, version: number) =>
    api<RunPreview>(`/api/techcards/kitsets/${encodeURIComponent(project)}/run/preview`, {
      method: "POST", body: JSON.stringify({ index, run, version }),
    }),
  setRun: (project: string, index: string, run: string, version: number, reason: string, confirmed: string[] = []) =>
    api<{ res: RunSaved }>(`/api/techcards/kitsets/${encodeURIComponent(project)}/run`, {
      method: "PUT", body: JSON.stringify({ index, run, version, reason, confirmed }),
    }),
};
