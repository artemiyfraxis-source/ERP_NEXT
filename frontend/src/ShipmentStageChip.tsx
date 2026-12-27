import { shipmentStageHint, shipmentStageLabel } from "./dispatchStage";
import { StatusChip } from "./StatusChip";

/** Где отправка сейчас — слово и цвет этапа доски, одни на всех видах; подсказка — статус записи (закрыта она или ждёт документов). */
export function ShipmentStageChip({ shipment }: { shipment: Parameters<typeof shipmentStageLabel>[0] }) {
  return <StatusChip status={shipmentStageLabel(shipment)} title={shipmentStageHint(shipment)} />;
}
