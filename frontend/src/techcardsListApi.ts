import { api } from "./api";
import { serverDay, shopNow, type MomentInput } from "./serverTime";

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
  /** Только у не собранной карточки: что её держит, словами для ячейки; пусто — удалить можно. */
  delete_holds?: string[];
  operations: number;
  /** «ПФ не настроены»: схема ПФ только выведенная «по ПФ на операцию» — то же правило, что `pfPending` у ЭТК. */
  pf_pending: boolean;
  review_note: string | null;
  updated_at: string;
  issued_at: string | null;
  issued_local?: string | null;
}

export const techcardsListApi = {
  list: () => api<{ items: TechcardRow[] }>("/api/techcards/projects"),
  /** Окно подтверждения: что держит карточку, что пропадёт вместе с ней, какие старые черновики уйдут. */
  deletePreview: (id: string) => api<{ holds?: string[]; steps?: string[]; lost?: string[]; drafts?: string[] }>(`/api/techcards/projects/${id}/delete-preview`),
  /** «Удалить карточку ТК»: сервер удаляет только карточку, на которую ничего не опирается, иначе называет, что держит. */
  remove: (id: string, version: number) =>
    api<{ id: string; project: string; item_index: string }>(`/api/techcards/projects/${id}`, { method: "DELETE", body: JSON.stringify({ version }) }),
};

/** Карточка, ЭТК которой ещё не собирали (или собранный черновик удалили): не «Черновик», а «Не собрана». */
export const NOT_BUILT = "Не собрана";
export const statusOf = (card: Pick<TechcardRow, "status" | "has_document">): string =>
  card.status === "Черновик" && !card.has_document ? NOT_BUILT : card.status;

const natural = new Intl.Collator("ru", { numeric: true, sensitivity: "base" });

/** Порядок по умолчанию: проект, затем КБ — по-человечески (КБ2 раньше КБ10, 33МФ.2 раньше 316К.16). */
export function techcardOrder(a: Pick<TechcardRow, "project" | "item_index">, b: Pick<TechcardRow, "project" | "item_index">): number {
  return natural.compare(a.project, b.project) || natural.compare(a.item_index, b.item_index);
}

/** «Срок сдачи» строки: «04.01», а срок не этого года (по календарю цеха) — с годом: «04.01.2027». */
export function deadlineText(value: string | null, now: MomentInput = shopNow()): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(value ?? "");
  if (!match) return value ?? "";
  const serverYear = serverDay(now).slice(0, 4);
  return match[1] === serverYear ? `${match[3]}.${match[2]}` : `${match[3]}.${match[2]}.${match[1]}`;
}
