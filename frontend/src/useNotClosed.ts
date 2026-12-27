import { useEffect, useState } from "react";
import type { Shipment } from "./api";
import { closingGaps } from "./intakeBoard";
import { intakeApi, type DispatchShipment } from "./productionIntakeApi";
import { notClosed } from "./ServerSaid";

/** Почему открытая отправка не закрылась, хотя всё внесено (файл — не УПД). Список этого не говорит: ради ответа сервер читает
 *  сам файл, поэтому окно спрашивает об одной отправке — и только об отгруженной, где по полям не хватает ничего. */
export function useNotClosed(shipment: Shipment | undefined): string[] {
  const own = notClosed(shipment);
  const ask = shipment?.status === "Отгружена" && Boolean(shipment.upd_url) && !closingGaps(shipment as DispatchShipment).length;
  const key = ask && !own.length ? `${shipment.id}:${shipment.version}` : "";
  const [found, setFound] = useState<{ key: string; why: string[] }>({ key: "", why: [] });
  useEffect(() => {
    if (!key) return;
    let live = true;  // ответ о прежней отправке или версии уже не нужен
    intakeApi.shipments(key.slice(0, key.lastIndexOf(":"))).then(({ shipments }) => { if (live) setFound({ key, why: notClosed(shipments?.[0]) }); }).catch(() => undefined);
    return () => { live = false; };
  }, [key]);
  return own.length ? own : key && found.key === key ? found.why : [];
}
