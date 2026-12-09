import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { BulkLotsPanel, type BulkPosition } from "./FulfillmentBulkLots";

/* «ГРН на все КБ» (ревью #1297): партия в другой единице видна до выбора — пометка «другая единица», отметить нельзя. */

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
const lot = (id: string, grn: string, unit: string, available: string) => ({
  id, warehouse: "ЦАР", grn, package: "", article: "НВ4 0,5", name: "Провод НВ4 0,5 мм²", unit, storage_location: "1F6", available,
});

it("a lot in another unit is marked «другая единица» and cannot be ticked; the same unit spelled otherwise can", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (String(input).startsWith("/api/issues/lots")) return json({ lots: [lot("a", "PPM.26.000015", "шт", "200"), lot("b", "PPM.26.000016", "пог. м", "500")] });
    throw new Error(`Unexpected request: ${String(input)}`);
  });
  const position: BulkPosition = { article: "НВ4 0,5", name: "Провод НВ4 0,5 мм²", unit: "м", kbs: [] };
  render(<BulkLotsPanel project="713К.4" position={position} versionKey="1" busy={false} run={() => {}} onClose={() => {}} />);
  const other = await screen.findByRole("checkbox", { name: "ГРН PPM.26.000015" });
  expect(other).toBeDisabled();
  expect(screen.getByText("другая единица")).toBeInTheDocument();
  expect(screen.getByRole("checkbox", { name: "ГРН PPM.26.000016" })).toBeEnabled();  // «пог. м» is «м»
});
