import { expect, it } from "vitest";
import { shipmentTitle } from "./shipmentTitle";

const line = (project: string, item_index: string, picked = "1") => ({ project, item_index, picked }) as never;

it("называет отправку проектом, КБ и PL без номера ОТГ", () => {
  expect(shipmentTitle({ lines: [line("828К.", "КБ3")], pl_number: "PL828К.-1", created_at: "2026-11-01T09:05:00" })).toBe("828К. · КБ3 · PL828К.-1");
  expect(shipmentTitle({ lines: [line("828К.", "КБ1"), line("533К.11", "КБ2"), line("828К.", "КБ1")], pl_number: "", created_at: "" })).toBe("828К. + 533К.11 · КБ1, КБ2");
  expect(shipmentTitle({ lines: ["КБ1", "КБ2", "КБ3", "КБ4", "КБ5"].map((kb) => line("711К.3", kb)), pl_number: "PL711К.3-1", created_at: "" })).toBe("711К.3 · КБ1, КБ2, КБ3 и ещё 2 · PL711К.3-1");
  const unpacked = (at: string) => shipmentTitle({ lines: [line("828К.", "КБ3")], pl_number: "", created_at: at });
  expect(unpacked("2026-11-01T09:05:00")).toBe("828К. · КБ3 · от 01.11 09:05");
  expect(unpacked("2026-11-01T14:30:00+01:00")).not.toBe(unpacked("2026-11-01T09:05:00"));
});
