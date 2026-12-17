import { api, type KitsetLineEdit } from "./api";
import { projectEditApi } from "./projectsApi";

/** Живая заявка на комплектацию КБ, которая после правки спецификации осталась со старым количеством. */
export interface StaleKitRequest {
  index: string;
  no: string;
  status: string;
}

export interface SpecLinesSaved {
  project: string;
  updated: number;
  version: number;
  /** КБ, чья открытая заявка не пересчитана правкой: пересчёт — тот же тираж ещё раз (`PUT …/run`). */
  kits: StaleKitRequest[];
}

/** Строки спецификации: «На 1 шт» / «% брака», которых нет в правке, сервер не меняет; неверное число — 422
 *  `{message, field}` («per» / «scrap»), ничего не сохранено. */
export const projectSpecApi = {
  saveLines: (project: string, edits: Array<Partial<KitsetLineEdit> & { index: string; art: string }>) =>
    api<{ res: SpecLinesSaved }>(`/api/techcards/kitsets/${encodeURIComponent(project)}/lines`, {
      method: "PUT", body: JSON.stringify({ edits }),
    }),
  /** Пересчитать открытую заявку по спецификации: тот же тираж ещё раз, без причины и без записи в «Историю». */
  recountKit: (project: string, index: string, run: string, version: number) =>
    projectEditApi.setRun(project, index, run, version, ""),
};
