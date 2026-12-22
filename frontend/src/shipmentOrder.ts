import type { Shipment } from "./api";
import { parseServerTime, serverDay } from "./serverTime";

type DatedShipment = Pick<Shipment, "id" | "created_at" | "shipped_at" | "deadline">;

/** SQLite returns the shop's wall time without an offset; PostgreSQL returns an instant. */
export function shipmentCreatedDay(created: string): string {
  return serverDay(created) || created.slice(0, 10);
}

export function shipmentDay(shipment: DatedShipment): string {
  return shipment.shipped_at ?? shipment.deadline ?? shipmentCreatedDay(shipment.created_at);
}

export function shipmentDateKind(shipment: DatedShipment): string {
  return shipment.shipped_at ? "факт" : shipment.deadline ? "план" : "создана";
}

/** Момент создания: строка без пояса — время цеха (serverTime). */
const createdTime = (value: string) => parseServerTime(value)?.getTime() ?? Number.NaN;
const microseconds = (value: string) => Number((/\.(\d+)/.exec(value)?.[1] ?? "").padEnd(6, "0").slice(3, 6));

/** Display order only; never use this to change stock allocation or picking order. */
export function compareShipments(a: DatedShipment, b: DatedShipment): number {
  const dayA = shipmentDay(a), dayB = shipmentDay(b);
  return (dayA < dayB ? 1 : dayA > dayB ? -1 : 0)
    || createdTime(b.created_at) - createdTime(a.created_at)
    || microseconds(b.created_at) - microseconds(a.created_at)
    || (a.id < b.id ? 1 : a.id > b.id ? -1 : 0);
}
