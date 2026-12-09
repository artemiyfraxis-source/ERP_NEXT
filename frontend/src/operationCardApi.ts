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

const cardPath = (templateId: string) => `/api/techcards/templates/${encodeURIComponent(templateId)}`;

export const operationCardApi = {
  card: (templateId: string) => api<VersionedOperationCard>(cardPath(templateId)),
  save: (templateId: string, record: OperationRecordEdit, baseVersion: string, op: CardOpEdits = { op_edits: [] }) =>
    api<SavedOperationCard>(cardPath(templateId), {
      method: "PUT",
      body: JSON.stringify({ ...record, base_version: baseVersion, ...op }),
    }),
  sheetUsage: (templateId: string) =>
    api<TemplateSheetUsage>(`/api/techcards/template-sheets/${encodeURIComponent(templateId)}/usage`),
};
