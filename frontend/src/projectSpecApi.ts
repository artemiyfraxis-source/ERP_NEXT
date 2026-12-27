import { api, type KitsetIssueAssembly, type KitsetLot } from "./api";
import { projectEditApi } from "./projectsApi";

/** КБ можно отправить на комплектацию: живой заявки нет, набирать есть что. Одно правило на окно отправки и на число в
 *  главной кнопке карточки. */
export const canSendKb = (kb: KitsetIssueAssembly) => !kb.request && kb.has_items && !kb.nothing_to_pick;

/** Живая заявка на комплектацию КБ, которая после правки спецификации осталась со старым количеством. */
export interface StaleKitRequest {
  index: string;
  no: string;
  status: string;
  /** Заявку можно пересчитать тем же тиражом; false — комплект на выдаче или выдан: недостающее — «Довыдачей». */
  resizable: boolean;
}

/** Что стало с заявкой на комплектацию после правки «Наименования»: пустая `reason` — позиции переименованы вместе с
 *  составом, иначе заявка осталась с прежним наименованием и почему. */
export interface KitRequestNames {
  index: string;
  no: string;
  status: string;
  /** «extra» — довыдача; нет поля — основная заявка. */
  kind?: string;
  positions: string[];
  reason: string;
  /** Открытая заявка: у артикула несколько строк или другое имя — какая позиция переименована, сервер не решает. */
  unclear?: boolean;
  /** ГРН, под которыми стоят переименованные позиции: партию брали под прежним именем. */
  lots?: string[];
}

export interface SpecLinesSaved {
  project: string;
  updated: number;
  version: number;
  /** КБ, чья открытая заявка не пересчитана правкой: пересчёт — тот же тираж ещё раз (`PUT …/run`). */
  kits: StaleKitRequest[];
  /** Нет поля — ответ прежней версии сервера. */
  names?: KitRequestNames[];
}

/** Правка строки: только изменённые ячейки; `base` — что экран в них видел (чужую правку той же ячейки сервер не
 *  перезапишет: 409 `{message, conflict, current}`). `lot` — только при выборе ГРН (null — снять привязку). */
export interface SpecLineEdit {
  index: string;
  art: string;
  /** Место строки в КБ: две строки одного артикула правятся каждая своя. */
  pos?: number;
  per?: string;
  scrap?: string;
  name?: string;
  link?: string;
  lot?: KitsetLot | null;
  base?: Record<string, unknown>;
}

/** Строки спецификации: «На 1 шт» / «% брака», которых нет в правке, сервер не меняет; неверное число — 422
 *  `{message, field}` («per» / «scrap»), ничего не сохранено. */
export const projectSpecApi = {
  saveLines: (project: string, edits: SpecLineEdit[]) =>
    api<{ res: SpecLinesSaved }>(`/api/techcards/kitsets/${encodeURIComponent(project)}/lines`, {
      method: "PUT", body: JSON.stringify({ edits }),
    }),
  /** Пересчитать открытую заявку по спецификации: тот же тираж ещё раз, без причины и без записи в «Историю». */
  recountKit: (project: string, index: string, run: string, version: number) =>
    projectEditApi.setRun(project, index, run, version, ""),
};

type SpecSaveState = { idle: () => Promise<void>; unsaved: () => boolean };
const open = new Map<string, SpecSaveState>();

/** Очередь сохранений открытой «Спецификации» проекта — для карточки: «Снабжение» читается после неё, уход с
 *  несохранёнными строками спрашивается. Нет открытой вкладки — сохранять нечего. */
export const specSaves = {
  register(project: string, state: SpecSaveState) {
    open.set(project, state);
    return () => { if (open.get(project) === state) open.delete(project); };
  },
  idle: (project: string) => open.get(project)?.idle() ?? Promise.resolve(),
  unsaved: (project: string) => open.get(project)?.unsaved() ?? false,
};
