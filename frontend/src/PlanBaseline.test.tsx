import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PlanBaseline, delayText, readBaseline, type BaselineResult, type BaselineRow } from "./PlanBaseline";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const row = (over: Partial<BaselineRow>): BaselineRow => ({
  task_id: "t1", task_number: "ПЗ-0001", project: "591К.3", item: "591К.3.КБ1", quantity: 10,
  planned_start: "2026-10-13T09:00:00+02:00", planned_finish: "2026-10-14T17:30:00+02:00", status: "Запущено",
  started_at: null, finished_at: null, done_quantity: "0", start_delay_minutes: null, finish_delay_minutes: null,
  late_start: false, late_finish: false, shortfall: "0", short: false, started: false, finished: false, ...over,
});

const fixed: BaselineResult = {
  tolerance_minutes: 60,
  baseline: { id: "b2", number: 2, created_at: "2026-10-13T08:30:00+02:00", created_by: "Мастер", skipped: 0, tasks: 3, outside: 1 },
  rows: [
    row({ task_id: "t1", task_number: "ПЗ-0001", started: true, started_at: "2026-10-13T12:00:00+02:00", late_start: true, start_delay_minutes: 180 }),
    row({ task_id: "t2", task_number: "ПЗ-0002", status: "Выполнено", started: true, finished: true, started_at: "2026-10-13T09:00:00+02:00",
      finished_at: "2026-10-16T10:00:00+02:00", late_finish: true, finish_delay_minutes: 2 * 24 * 60 + 4 * 60 + 30, done_quantity: "8", short: true, shortfall: "2" }),
    row({ task_id: "t3", task_number: "ПЗ-0003" }),
  ],
};

afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

it("words a delay in minutes, hours and days", () => {
  expect(delayText(null)).toBe("");
  expect(delayText(0)).toBe("");
  expect(delayText(40)).toBe("на 40 мин");
  expect(delayText(180)).toBe("на 3 ч");
  expect(delayText(2 * 24 * 60)).toBe("на 2 дн");
  expect(delayText(2 * 24 * 60 + 4 * 60 + 30)).toBe("на 2 дн 4 ч");
});

it("reads a foreign or empty answer as «not fixed»", () => {
  expect(readBaseline({ rows: [{ project: "708К.4" }] })).toEqual({ tolerance_minutes: 60, baseline: null, rows: [], summary: undefined });
  expect(readBaseline(null).baseline).toBeNull();
  expect(readBaseline(fixed).rows).toHaveLength(3);
});

it("shows the snapshot, the totals and only deviating tasks by default", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json(fixed));
  render(<PlanBaseline canEdit />);

  expect(await screen.findByText("ПЗ-0001")).toBeInTheDocument();
  expect(screen.getByText(/Базовый план №2 от/)).toBeInTheDocument();
  expect(screen.getByText("вне базового плана: 1")).toBeInTheDocument();
  expect(screen.getByText("Начато позже: 1")).toBeInTheDocument();
  expect(screen.getByText("Закончено позже: 1")).toBeInTheDocument();
  expect(screen.getByText("Недодано: 1")).toBeInTheDocument();
  expect(screen.getByText("По плану: 1")).toBeInTheDocument();
  expect(screen.getByText("Начато позже на 3 ч")).toBeInTheDocument();
  expect(screen.getByText("Закончено позже на 2 дн 4 ч")).toBeInTheDocument();
  expect(screen.getByText("Недодано 2 шт")).toBeInTheDocument();
  // План и факт — в своих колонках, одно значение в ячейке (F10).
  expect(screen.getAllByRole("columnheader").map((head) => head.textContent)).toEqual(expect.arrayContaining([
    "Начало по плану", "Начато", "Конец по плану", "Закончено", "План, шт", "Сдано, шт"]));
  expect(screen.getByText("8")).toHaveClass("is-short");
  // По плану — под чипом «Все», не в отклонениях.
  expect(screen.queryByText("ПЗ-0003")).toBeNull();
});

it("says «Отклонений нет» when tasks run by the plan: the default chip is not an empty filter", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ ...fixed, rows: [fixed.rows[2]] }));
  render(<PlanBaseline canEdit />);
  expect(await screen.findByText("Отклонений нет: задания идут по базовому плану")).toBeInTheDocument();
  expect(screen.queryByText(/ничего нет/)).toBeNull();
});

it("fixes a new baseline with one click and shows it", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) =>
    init?.method === "POST" ? json(fixed, 201) : json({ tolerance_minutes: 60, baseline: null, rows: [] }));
  render(<PlanBaseline canEdit />);

  expect(await screen.findByText(/Базовый план не зафиксирован/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Зафиксировать план" }));

  await waitFor(() => expect(screen.getByText(/Базовый план №2 от/)).toBeInTheDocument());
  expect(fetch).toHaveBeenCalledWith("/api/production/plan/baseline", expect.objectContaining({ method: "POST" }));
});

it("shows the refusal of an empty fix and hides the button from a viewer", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => init?.method === "POST"
    ? json({ detail: "Фиксировать нечего: у запущенных заданий нет плановых сроков — сначала назначьте операции" }, 422)
    : json({ tolerance_minutes: 60, baseline: null, rows: [] }));
  const { unmount } = render(<PlanBaseline canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Зафиксировать план" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Фиксировать нечего");
  unmount();

  render(<PlanBaseline canEdit={false} />);
  expect(await screen.findByText(/его фиксирует мастер планирования/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Зафиксировать план" })).toBeNull();
});

it("keeps the titled panel with one line when every task is closed (F10)", async () => {
  const closed: BaselineResult = {
    ...fixed,
    baseline: { ...fixed.baseline!, outside: 0 },
    rows: [row({ task_id: "t9", task_number: "ПЗ-0022", status: "Выполнено", finished: true, closed_by_shipment: true,
      finished_at: "2026-11-09T09:35:00+01:00", done_quantity: "10" })],
  };
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json(closed));
  render(<PlanBaseline canEdit />);
  expect(await screen.findByRole("button", { name: "Зафиксировать новый план" })).toBeTruthy();
  const panel = screen.getByRole("region", { name: "План и факт" });
  expect(panel).toHaveTextContent("План и факт");
  expect(panel).toHaveTextContent(/Базовый план №2 от .*: все задания закрыты, отклонений нет/);
  expect(screen.queryByText("Закончено позже: 0")).toBeNull();
  expect(screen.queryByRole("table")).toBeNull();
});

it("does not claim «no deviations» while tasks sit outside the snapshot (PP-12)", async () => {
  const closed: BaselineResult = {
    ...fixed,
    baseline: { ...fixed.baseline!, outside: 5 },
    rows: [row({ task_id: "t9", task_number: "ПЗ-0022", status: "Выполнено", finished: true, finished_at: "2026-11-09T09:35:00+01:00", done_quantity: "10" })],
  };
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json(closed));
  render(<PlanBaseline canEdit />);
  const panel = await screen.findByRole("region", { name: "План и факт" });
  await screen.findByText("вне базового плана: 5");
  expect(panel).toHaveTextContent("задания снимка закрыты; 5 новых заданий вне базового плана — зафиксируйте новый");
  expect(panel).not.toHaveTextContent("отклонений нет");
});

it("sends one POST for two synchronous clicks (PP-11)", async () => {
  let posts = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
    if (init?.method !== "POST") return json({ tolerance_minutes: 60, baseline: null, rows: [] });
    posts += 1;
    return posts === 1 ? json(fixed, 201) : json({ detail: "Снимок уже сделан" }, 409);
  });
  render(<PlanBaseline canEdit />);
  const button = await screen.findByRole("button", { name: "Зафиксировать план" });
  fireEvent.click(button);
  fireEvent.click(button);
  await waitFor(() => expect(screen.getByText(/Базовый план №2 от/)).toBeInTheDocument());
  expect(posts).toBe(1);
  expect(screen.queryByRole("alert")).toBeNull();
});

it("reloads instead of showing a red error when the snapshot was already made (409)", async () => {
  let posted = false;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) => {
    if (init?.method === "POST") { posted = true; return json({ detail: "Снимок уже сделан, обновите страницу" }, 409); }
    return posted ? json(fixed) : json({ tolerance_minutes: 60, baseline: null, rows: [] });
  });
  render(<PlanBaseline canEdit />);
  fireEvent.click(await screen.findByRole("button", { name: "Зафиксировать план" }));
  await waitFor(() => expect(screen.getByText(/Базовый план №2 от/)).toBeInTheDocument());
  expect(screen.queryByRole("alert")).toBeNull();
});

it("shows a shipment-closed row neutrally next to an open task", async () => {
  const mixed: BaselineResult = {
    ...fixed,
    rows: [
      row({ task_id: "t9", task_number: "ПЗ-0022", status: "Выполнено", finished: true, closed_by_shipment: true, finished_at: "2026-11-09T09:35:00+01:00", done_quantity: "10" }),
      row({ task_id: "t8", task_number: "ПЗ-0023" }),
    ],
  };
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json(mixed));
  render(<PlanBaseline canEdit />);
  expect(await screen.findByLabelText("План и факт")).toBeTruthy();
  // Закрытое по отгрузке не отклонение: в счётчиках «Закончено позже» нуль, «По плану» считает оба задания.
  expect(screen.getByText("Закончено позже: 0")).toBeTruthy();
  expect(screen.getByText("По плану: 2")).toBeTruthy();
});
