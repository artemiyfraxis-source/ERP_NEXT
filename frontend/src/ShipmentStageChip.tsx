import { shipmentStageHint, shipmentStageLabel } from "./dispatchStage";
import { StatusChip } from "./StatusChip";

/** Где отправка сейчас — слово и цвет этапа доски, одни на всех видах; подсказка — статус записи (закрыта она или ждёт документов). */
export function ShipmentStageChip({ shipment }: { shipment: { status: string; ready_to_ship?: boolean } }) {
  return <StatusChip status={shipmentStageLabel(shipment)} title={shipmentStageHint(shipment)} />;
}
