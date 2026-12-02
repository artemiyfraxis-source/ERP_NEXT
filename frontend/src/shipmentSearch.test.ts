import { expect, it } from "vitest";
import type { Shipment } from "./api";
import { shipmentSearch } from "./shipmentSearch";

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
