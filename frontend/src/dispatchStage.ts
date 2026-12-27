/* Единая лестница этапов отправки (владелец 29.10.2026): одна на «Данные отправок» (менеджер) и «Приёмка с
   производства» (кладовщик). Этап проекта приходит словом сервера, этап отправки считается по её статусу и
   проекту; чего не знаем (Новый, ТК готова, КБ набрана…) — «В ожидании».
   Одно состояние — одно слово: доска, «Отправки», «Журнал», карточка и итоги действий называют отправку
   `shipmentStageLabel`, цвет слова — `statusTone.ts`. Статус записи («Упакована», «Закрыта»…) — подсказка, скрытая
   колонка «Статус отправки» и Excel. */

export type DispatchStage = "waiting" | "production" | "ready" | "accepted" | "packed" | "to_ship" | "shipped";

export const DISPATCH_STAGES: ReadonlyArray<readonly [DispatchStage, string]> = [
  ["waiting", "В ожидании"], ["production", "В производстве"], ["ready", "Готово"], ["accepted", "Принято"],
  ["packed", "Упаковано"], ["to_ship", "На отгрузку"], ["shipped", "Отгружено"],
];

// «Готово» (производство закончено), «ОТК» (на проверке) и «ОТК пройден» — уже не в цехе и ждут приёмки складом.
const PROJECT_STAGE: Record<string, DispatchStage> = {
  "В работе": "production", "Готово": "ready", "ОТК": "ready", "ОТК пройден": "ready", "Принято складом": "accepted",
  "Упаковано": "packed", "Отгружено": "shipped",
};

/** Номер этапа на лестнице (для «не дальше принято» и сравнения). */
export const stageRank = (stage: DispatchStage) => DISPATCH_STAGES.findIndex(([key]) => key === stage);
/** Русское название этапа. */
export const stageLabel = (stage: DispatchStage | null) => stage ? DISPATCH_STAGES.find(([key]) => key === stage)?.[1] ?? "" : "Отменена";

export function projectDispatchStage(projectStage: string): DispatchStage {
  return PROJECT_STAGE[projectStage] ?? "waiting";
}

export function shipmentDispatchStage(shipment: { status: string; ready_to_ship?: boolean }, projectStage: string): DispatchStage | null {
  if (shipment.status === "Отменена") return null;
  if (shipment.status === "Отгружена" || shipment.status === "Закрыта") return "shipped";
  // Набранная без документов (самовывоз), которой всего хватает, уезжает так же, как упакованная: доска ставит её туда же.
  if (shipment.ready_to_ship && ["Собрана", "Упакована"].includes(shipment.status)) return "to_ship";
  if (shipment.status === "Упакована") return "packed";
  const own = projectDispatchStage(projectStage);
  return stageRank(own) > stageRank("accepted") ? "accepted" : own;
}

/** Заявка или её строка, в которую ещё ничего не набрано. */
export const NOT_PICKED = "Не набрано";
/** Слово этапа отправки — колонка доски, в которой она стоит; отменённая — «Отменена». Пустая заявка ждёт в «Принято», но
 *  принятого в ней нет: «Не набрано», как у её строк. */
export function shipmentStageLabel(shipment: { status: string; ready_to_ship?: boolean; lines?: Array<{ picked: string | number }> }): string {
  if (shipment.status === "Новая" && !shipment.lines?.some((line) => Number(String(line.picked).replace(",", ".")) > 0)) return NOT_PICKED;
  return stageLabel(shipmentDispatchStage(shipment, "Принято складом"));
}

/** Что значит статус записи — подсказка к слову этапа: закрытая и ждущая документов обе «Отгружено». */
const STATUS_HINT: Record<string, string> = {
  "Новая": "ничего не набрано", "Собрана": "набрана, документы не сформированы", "Упакована": "упакована", "Отгружена": "уехала, не закрыта",
  "Закрыта": "уехала, документы на месте", "Отменена": "набранное вернулось на склад",
};
export const shipmentStageHint = (shipment: { status: string }) => STATUS_HINT[shipment.status] ? `Статус «${shipment.status}»: ${STATUS_HINT[shipment.status]}` : `Статус «${shipment.status}»`;
