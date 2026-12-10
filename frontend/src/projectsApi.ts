import { api, type KitsetTile } from "./api";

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
