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

// 08.12.2026 (ревью #1260): старый «на границе» (до 04.12.2026) — слова по состоянию серии, как на пульте и плитках:
// серию закрыла более поздняя попытка — история; перемер тоже на границе — ждёт решения контролёра; иначе — нужен новый замер.
it("words a legacy «на границе» row by the state of its series and never as «годен»", async () => {
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ truncated: false, rows: [
    row({ id: "a2", serial_number: "A", factory_number: "FRX.А", attempt: 2, verdict: "pass", measured_at: "2026-12-05T09:00:00Z" }),
    row({ id: "a1", serial_number: "A", factory_number: "FRX.А", attempt: 1, verdict: "border", max_vswr: 1.31 }),
    row({ id: "b1", serial_number: "B", factory_number: "FRX.Б", attempt: 1, verdict: "border", max_vswr: 1.31 }),
    row({ id: "c2", serial_number: "C", factory_number: "FRX.В", attempt: 2, verdict: "border", max_vswr: 1.32 }),
    row({ id: "c1", serial_number: "C", factory_number: "FRX.В", attempt: 1, verdict: "border", max_vswr: 1.31 }),
  ] });
  render(<VnaJournal />);
  const table = await screen.findByRole("table", { name: "Замеры прибора" });
  const result = (index: number) => (within(table).getAllByRole("row")[index + 1] as HTMLTableRowElement).cells[3];
  expect(result(0)).toHaveTextContent("годен");
  expect(result(1)).toHaveTextContent("на границе (до 04.12.2026)");
  expect(result(1)).toHaveClass("muted-text");
  expect(result(2)).toHaveTextContent("нужен новый замер");
  expect(result(2)).toHaveClass("tone-warn");
  expect(result(3)).toHaveTextContent("ждёт решения контролёра");
  expect(result(4)).toHaveTextContent("на границе (до 04.12.2026)");
  expect(within(table).getAllByText("годен")).toHaveLength(1);
});
