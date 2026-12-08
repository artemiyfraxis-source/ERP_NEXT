import { api, type OperationCardDetail, type OperationRecordEdit } from "./api";

/** Карточка операции с версией: её правка уходит с версией, на которой форму открыли, — правку поверх чужой сервер
 *  не пишет (409), а форма остаётся с набранным. */
export type VersionedOperationCard = OperationCardDetail & { version: string };

/** ЭТК, собранные по шаблону: их показывают в окне удаления шаблона-листа. */
export interface TemplateSheetUsage {
  id: string;
  title: string;
  cards: Array<{ project: string; item: string; status: string }>;
}

const cardPath = (templateId: string) => `/api/techcards/templates/${encodeURIComponent(templateId)}`;

export const operationCardApi = {
  card: (templateId: string) => api<VersionedOperationCard>(cardPath(templateId)),
  save: (templateId: string, record: OperationRecordEdit, baseVersion: string) =>
    api<VersionedOperationCard>(cardPath(templateId), {
      method: "PUT",
      body: JSON.stringify({ ...record, base_version: baseVersion }),
    }),
  sheetUsage: (templateId: string) =>
    api<TemplateSheetUsage>(`/api/techcards/template-sheets/${encodeURIComponent(templateId)}/usage`),
};

/** Текст отказа, когда карточку изменили после открытия правки (то же говорит сервер на 409). */
export const CARD_CHANGED = "Карточку операции изменили после того, как вы открыли правку. Ваша правка не записана и осталась в форме: скопируйте нужное, нажмите «Отмена» и откройте карточку заново.";
