import { afterEach, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { InstrumentCard } from "./InstrumentCard";
import type { ProductionInstrument } from "./api";

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
afterEach(() => vi.restoreAllMocks());

const record = (patch: Partial<ProductionInstrument> = {}) => ({
  id: "i1", version: 1, inventory_number: "СИ.900", name: "Мультиметр", instrument_type: "тип", kind: "Средство измерений", category: "СИ",
  parent_id: null, serial_number: "1", manufacturer: "М", doc_designation: "", quantity: 1, storage_location: "", warehouse_grn: "",
  verification_number: "С-1", verified_at: "2026-12-20", verification_due: "2026-12-25", status: "Действует", files: [], ...patch,
}) as ProductionInstrument;

function show(item: ProductionInstrument) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({}));
  render(<InstrumentCard record={item} onRecord={vi.fn()} source="references" canEditIdentity={false} canEdit={false}
    referenceFields={false} customColumns={[]} revision={0} close={vi.fn()} onChanged={vi.fn()} onAccessory={vi.fn()} onEdit={vi.fn()} />);
}

it("shows the verification date and the same display status as the list", () => {
  show(record({ display_status: "До 30 дней" }));
  expect(screen.getByText("Дата поверки")).toBeInTheDocument();
  expect(screen.getByText("20.12.2026")).toBeInTheDocument();
  expect(screen.getByText("До 30 дней")).toBeInTheDocument();
});

it("falls back to the stored status when an older answer has no display status or date", () => {
  show(record({ display_status: undefined, verified_at: null }));
  expect(screen.getByText("Действует")).toBeInTheDocument();
  expect(screen.queryByText("Дата поверки")).toBeNull();
});
