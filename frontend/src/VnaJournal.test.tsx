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

// Обход 26.12.2026: у одного изделия «1,564 не годен», «1,597 годен» за день читались как противоречие — нормы были разные.
it("puts the norm next to every verdict; without a norm — a dash", async () => {
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ truncated: false, rows: [
    row({ id: "a", max_vswr: 1.564, verdict: "fail", norm_vswr_max: 1.55 }), row({ id: "b", max_vswr: 1.6, verdict: "pass", norm_vswr_max: 1.6 }),
    row({ id: "c", norm_vswr_max: null, verdict: "not_assessed" })] });
  render(<VnaJournal />);
  const table = await screen.findByRole("table", { name: "Замеры прибора" });
  const cells = within(table).getAllByRole("row").slice(1).map((line) => [4, 5].map((at) => (line as HTMLTableRowElement).cells[at].textContent));
  expect(cells).toEqual([["1,564 на 3\u202f000 МГц", "≤ 1,55"], ["1,600 на 3\u202f000 МГц", "≤ 1,60"], ["1,200 на 3\u202f000 МГц", "—"]]);
});

it("calls a sweep that did not cover the band incomplete, not a reject", async () => {
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ truncated: false, rows: [row({ id: "a", max_vswr: 1.21, verdict: "fail", ...{ incomplete: true } }), row({ id: "b", max_vswr: 1.42, verdict: "fail" })] });
  render(<VnaJournal />);
  const table = await screen.findByRole("table", { name: "Замеры прибора" });
  const cells = within(table).getAllByRole("row").slice(1).map((line) => (line as HTMLTableRowElement).cells[3]);
  expect(cells.map((cell) => [cell.textContent, cell.className])).toEqual([["неполный замер", "tone-warn"], ["не годен", "tone-danger"]]);
});

// 0258, СТО ФРАК-002 п. 12.4.1: причина повторного измерения видна в журнале рядом с попыткой.
it("shows the re-measure reason next to the attempt", async () => {
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ truncated: false, rows: [
    row({ id: "a2", attempt: 2, remeasure_reason: "загрязнение соединителей" }), row({ id: "b1", factory_number: "FRX.Б" })] });
  render(<VnaJournal />);
  const table = await screen.findByRole("table", { name: "Замеры прибора" });
  expect(within(table).getByText(/повторно: загрязнение соединителей/)).toBeInTheDocument();
  expect(within(table).getAllByText(/повторно:/)).toHaveLength(1);
});

// Ревью #1273: пустая причина (null или «») ничего не показывает.
it("shows nothing for an empty or missing re-measure reason", async () => {
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ truncated: false, rows: [
    row({ id: "a2", attempt: 2, remeasure_reason: null }), row({ id: "b2", factory_number: "FRX.Б", attempt: 2, remeasure_reason: "" })] });
  render(<VnaJournal />);
  const table = await screen.findByRole("table", { name: "Замеры прибора" });
  expect(within(table).getAllByText(/попытка 2/)).toHaveLength(2);
  expect(within(table).queryByText(/повторно:/)).not.toBeInTheDocument();
});

// Своя сборка (17.12.2026): в журнале с заводским № по выбору человека или «без номера», вместо КБ — «Своя сборка».
it("lists own assemblies with their chosen factory number or «без номера»", async () => {
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ truncated: false, rows: [
    row({ id: "o1", kind: "adhoc", run_id: "r1", factory_number: "FRX.M.x.SMSF.1", serial_number: "", item: "", project: "",
      task_number: "", position: 0, product: "Сборка SMA-C316P – SMA-C316F, RG-316, 500 мм" }),
    row({ id: "o2", kind: "adhoc", run_id: "r2", factory_number: null, serial_number: "", item: "", project: "", task_number: "",
      position: 0, product: "Сборка N – SMA", verdict: "not_assessed" }),
  ] });
  render(<VnaJournal />);
  const table = await screen.findByRole("table", { name: "Замеры прибора" });
  const cells = (index: number) => (within(table).getAllByRole("row")[index + 1] as HTMLTableRowElement).cells;
  expect(cells(0)[1]).toHaveTextContent("FRX.M.x.SMSF.1");
  expect(cells(0)[2]).toHaveTextContent("Своя сборка · Сборка SMA-C316P – SMA-C316F, RG-316, 500 мм");
  expect(cells(1)[1]).toHaveTextContent("без номера");
  expect(cells(1)[3]).toHaveTextContent("норма не определена — решает контролёр");
});

it("names an adapter without correction next to an own assembly", async () => {
  vi.spyOn(vnaBenchApi, "history").mockResolvedValue({ truncated: false, rows: [
    row({ id: "o1", kind: "adhoc", run_id: "r1", factory_number: null, serial_number: "", item: "", project: "", task_number: "",
      position: 0, product: "Сборка", adapter_note: "без поправки на переход ВО.047" })] });
  render(<VnaJournal />);
  expect(await screen.findByText(/без поправки на переход ВО\.047/)).toBeInTheDocument();
});
