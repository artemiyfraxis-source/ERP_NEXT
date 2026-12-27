import type { ProjectAddressee } from "./api";
import { buildBoard, type BoardCard, type BoardRights } from "./intakeBoard";
import type { DispatchShipment } from "./productionIntakeApi";

/* Отправка, которой на доске нет: отгружена больше месяца назад или отменена. Карточка у неё та же, что у остальных: с чем
   она открылась — с доски, из журнала или по ссылке, — человеку не важно. */
export function offBoardCard(shipment: DispatchShipment, addressees: Array<Pick<ProjectAddressee, "project" | "terms" | "carrier">>, rights: BoardRights): BoardCard {
  // Старая отгруженная: доска собирает её карточку, если смотреть с её дня, — с тем, чего не хватает, чтобы закрыть.
  const day = String(shipment.shipped_at ?? "").slice(0, 10);
  if (/^\d{4}-\d{2}-\d{2}$/.test(day)) {
    const card = buildBoard({ rows: [], shipments: [shipment], addressees, rights, now: new Date(`${day}T12:00:00Z`) }).find((item) => item.shipment);
    if (card) return card;
  }
  return {
    id: `s:${shipment.id}`, column: "shipped", stage: "", started: [], project: [...new Set(shipment.lines.map((line) => line.project))].join(" + "), customer: shipment.customer,
    kbs: [], shipment, kbLine: "", kbShort: "", kbCount: 0, kbRows: [], more: "", brief: "", todo: { manager: [], warehouse: [] }, shipReady: false, closed: true,
    code: shipment.pl_number, blocker: null, action: null, extra: [], deadline: shipment.deadline, gaps: false, search: "", sortDay: day,
  };
}
