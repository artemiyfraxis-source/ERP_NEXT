import { api, type KitsetRunResult, type KitsetTile } from "./api";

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
  /** Где делается шаг: tc · kit · shop · qc · stock (`project_now.next_action`); пусто — шага нет. */
  next_place?: string;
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
  ordered: string;
  made: string;
  shipped: string;
  blocker_text: string;
  kit_eta: string | null;
  terminal: boolean;
  rights: { work: boolean; quality: boolean; shipping: boolean; kitting: boolean };
  kbs: ProjectNowKb[];
}

export const projectNowApi = {
  now: (project: string) => api<ProjectNow>(`/api/techcards/kitsets/${encodeURIComponent(project)}/now`),
};

/** Тираж КБ с причиной (окно «Изменить тираж»): причина уходит записью «было → стало» в журнал проекта. */
export const projectEditApi = {
  setRun: (project: string, index: string, run: number, version: number, reason: string) =>
    api<{ res: KitsetRunResult & { journal_error?: string } }>(`/api/techcards/kitsets/${encodeURIComponent(project)}/run`, {
      method: "PUT", body: JSON.stringify({ index, run, version, reason }),
    }),
};
