import { api } from "./api";
import type { TdIssue } from "./tdTypes";

/** Блок «Комплект ТД» одним запросом (backend td_issues_api.td_kit): выдана ли ЭТК, её ревизия и выпуски карты
 *  (новые сверху). Без признака выдачи блок не отличит черновик ЭТК (выпуск нельзя) от выданной карты без выпусков. */
export interface TdKit {
  etk_issued: boolean;
  etk_revision: number;
  issues: TdIssue[];
}

export const getTdKit = (cardId: string) => api<TdKit>(`/api/techcards/projects/${encodeURIComponent(cardId)}/td-kit`);
