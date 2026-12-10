import { api } from "./api";

/** Строка «Техкарт проектов» — сводка без документа ЭТК (на проде 173 карточки целиком не отвечали за 20 с);
 *  саму ЭТК открытой карточки читает `techcardsApi.get(id)`. */
export interface TechcardRow {
  id: string;
  version: number;
  project: string;
  item_index: string;
  product_name: string;
  deadline: string | null;
  status: "Черновик" | "Выдана";
  revision: number;
  /** ЭТК собрана (у черновика может ещё не быть документа). */
  has_document: boolean;
  operations: number;
  /** «ПФ не настроены»: схема ПФ только выведенная «по ПФ на операцию» — то же правило, что `pfPending` у ЭТК. */
  pf_pending: boolean;
  review_note: string | null;
  updated_at: string;
  issued_at: string | null;
}

export const techcardsListApi = {
  list: () => api<{ items: TechcardRow[] }>("/api/techcards/projects"),
};

const natural = new Intl.Collator("ru", { numeric: true, sensitivity: "base" });

/** Порядок по умолчанию: проект, затем КБ — по-человечески (КБ2 раньше КБ10, 33МФ.2 раньше 316К.16). */
export function techcardOrder(a: Pick<TechcardRow, "project" | "item_index">, b: Pick<TechcardRow, "project" | "item_index">): number {
  return natural.compare(a.project, b.project) || natural.compare(a.item_index, b.item_index);
}
