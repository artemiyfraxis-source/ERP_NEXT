import { render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { VnaJournal } from "./VnaJournal";
import { vnaBenchApi, type VnaHistoryRow } from "./vnaBenchApi";

afterEach(() => vi.restoreAllMocks());

const row = (extra: Partial<VnaHistoryRow>): VnaHistoryRow => ({
  id: "m1", measured_at: "2026-12-02T09:10:00Z", factory_number: "FRX.591К.3.КБ1.1", serial_number: "S1", product: "Кабель",
  item: "591К.3.КБ1", project: "591К", task_number: "ПЗ-0001", position: 1, attempt: 1, verdict: "pass",
  max_vswr: 1.2, max_vswr_mhz: 3000, norm_vswr_max: 1.3, operator: "Контролёр", ...extra,
});

// 08.12.2026: старый замер «на границе» (до 04.12) лежит в пределах нормы ± U, то есть ≤ норма + U — в журнале он «годен» (#1198).
it("shows a legacy «на границе» measurement as «годен» and never the old term", async () => {
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ truncated: false, rows: [
    row({ id: "m1", verdict: "border", max_vswr: 1.31 }), row({ id: "m2", verdict: "fail", factory_number: "FRX.591К.3.КБ1.2" })] });
  render(<VnaJournal />);
  const table = await screen.findByRole("table", { name: "Замеры прибора" });
  const legacy = within(table).getByText("FRX.591К.3.КБ1.1").closest("tr")!;
  expect(within(legacy).getByText("годен")).toHaveClass("tone-ok");
  expect(within(table).getByText("не годен")).toHaveClass("tone-danger");
  expect(screen.queryByText(/на границе/i)).not.toBeInTheDocument();
});
