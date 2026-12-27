import { expect, it } from "vitest";
import type { Shipment } from "./api";
import { matchesShipment, shipmentSearch } from "./shipmentSearch";

it("still finds the shipment by the old ОТГ number (paper forms) and by its PL and project", () => {
  const shipment = {
    id: "s1", number: "ОТГ-20261101-01", status: "Упакована", customer: "Заказчик", pl_number: "PL828К.-1", dn_number: "DN828К.-1",
    created_at: "2026-11-01T12:00:00", boxes: [], lines: [{ project: "828К.", item_index: "КБ3", article: "", name: "Жгут", requested: "1", picked: "1", shortage: "0", unit: "шт" }],
  } as unknown as Shipment;
  const text = shipmentSearch(shipment).join(" ");
  expect(text).toContain("ОТГ-20261101-01");
  expect(text).toContain("PL828К.-1");
  expect(text).toContain("828К.");
});

it("matches every word in any order, by the stage word and by the record status; no lines and empty query are fine", () => {
  const shipment = { id: "s1", number: "ОТГ-1", status: "Упакована", ready_to_ship: true, customer: "Заказчик", pl_number: "PL1-1", created_at: "2026-11-01T12:00:00", boxes: [],
    lines: [{ project: "1К.1", item_index: "КБ2", article: "", name: "Жгут", requested: "1", picked: "1", shortage: "0", unit: "шт", grn: "FRX.26.000001" }] } as unknown as Shipment;
  for (const query of ["", "  ", "кб2 pl1", "На отгрузку", "упакована", "frx.26"]) expect([query, matchesShipment(shipment, query)]).toEqual([query, true]);
  expect(matchesShipment(shipment, "КБ2 СДЭК")).toBe(false);
  expect(matchesShipment({ ...shipment, lines: [] }, "PL1-1")).toBe(true);
});
