import { api, type OperationCardDetail, type OperationRecordEdit, type TechOperationRecord } from "./api";

/** Карточка операции с версией: её правка уходит с версией, на которой форму открыли, — правку поверх чужой сервер
 *  не пишет (409), а форма остаётся с набранным. */
export type VersionedOperationCard = OperationCardDetail & { version: string };

/** Параметры строки БД.ОП с формы карточки: пишутся с шаблоном одной транзакцией (новое название — сервер сам). */
export interface CardOpEdits {
  op_record_id?: string;
  op_edits: Array<{ field: string; old: string; value: string }>;
}

/** Ответ сохранения: карточка и записанные строки БД.ОП. */
export type SavedOperationCard = VersionedOperationCard & { op_records: TechOperationRecord[] };

/** ЭТК, собранные по шаблону: их показывают в окне удаления шаблона-листа. */
export interface TemplateSheetUsage {
  id: string;
  title: string;
  cards: Array<{ id: string; project: string; item: string; status: string }>;
}

/** «Где используется» карточки операции: ЭТК с операциями шаблона и что сделает сохранение шаблона (сервер считает по
 *  правилу чтения ЭТК и автоматической ревизии — `etk_live.follows_template`). */
export interface OperationUsage {
  template: { id: string; code: string; title: string };
  cards: Array<{
    card_id: string; project: string; item_index: string; product_name: string; status: string; revision: number;
    follows: boolean; /** Выданная ЭТК без исходных данных: собрана вручную, автоматически не пересобирается. */ hand_built?: boolean;
    operations: Array<{ position: number; label: string; follows: boolean }>;
  }>;
  /** ЭТК, чьи операции берут шаблон (при `restricted` строк `cards` нет, число остаётся). */
  cards_count?: number;
  /** Нет права на «Техкарты проектов»: только числа, без проектов и ссылок. */
  restricted?: boolean;
  /** Выданные ЭТК, собранные вручную (без исходных данных): не пересобираются. */
  issued_hand_built?: number;
  /** Выданные ЭТК, до которых правка дойдёт новой ревизией (верхняя граница: правка, не меняющая документ, ревизии не даст). */
  issued_follow: number;
  /** Выданные ЭТК, где все операции шаблона правлены вручную: останутся как есть. */
  issued_edited: number;
  /** Черновики, которые обновятся на месте. */
  drafts_follow: number;
  /** Автоматические ревизии включены (ETK_AUTO_REVISION): без них выданные ЭТК меняются только пересборкой. */
  auto_revision?: boolean;
}

const cardPath = (templateId: string) => `/api/techcards/templates/${encodeURIComponent(templateId)}`;

export const operationCardApi = {
  card: (templateId: string) => api<VersionedOperationCard>(cardPath(templateId)),
  save: (templateId: string, record: OperationRecordEdit, baseVersion: string, op: CardOpEdits = { op_edits: [] }) =>
    api<SavedOperationCard>(cardPath(templateId), {
      method: "PUT",
      body: JSON.stringify({ ...record, base_version: baseVersion, ...op }),
    }),
  usage: (templateId: string) => api<OperationUsage>(`${cardPath(templateId)}/usage`),
  sheetUsage: (templateId: string) =>
    api<TemplateSheetUsage>(`/api/techcards/template-sheets/${encodeURIComponent(templateId)}/usage`),
};
