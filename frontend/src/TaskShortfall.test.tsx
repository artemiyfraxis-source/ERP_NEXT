import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReworkList, ShortCloseWindow } from "./TaskShortfall";
import { reworkRows, taskShortfall, type ShortTask, type StageDefect } from "./productionShortApi";

function defect(overrides: Partial<StageDefect> = {}): StageDefect {
  return { id: "d1", number: "Б-000012", version: 2, quantity: "3", status: "Решение принято", operator_id: "u1",
    disposition: "Доработка", reworked: "1", rework_left: "2", ...overrides };
}

function task(): ShortTask {
  const operation = (position: number, extra: object) => ({
    id: `o${position}`, position, code: "", stage: position === 1 ? "Резка" : "Монтаж", description: "", seconds_per_unit: "0",
    setup_seconds: "0", norm_seconds: 0, operator_ids: ["u1"], planned_start: null, planned_finish: null, assigned_by: null,
    shares: [], inputs: [], ...extra,
  });
  return {
    id: "t1", number: "ПЗ-0001", version: 7, quantity: 100, item: "КБ1", operations: [
      operation(1, { fact: { good: "97", defect: "3", processed: "100" }, defects: [defect(), defect({ id: "d2", number: "Б-000014", status: "Ожидает решения", disposition: null, rework_left: "0" })] }),
      operation(2, { final: true, fact: { good: "97", defect: "0", processed: "97" }, defects: [] }),
    ],
  } as unknown as ShortTask;
}

afterEach(() => vi.restoreAllMocks());

it("counts the shortfall from the final stage and lists undecided defects and rework rows", () => {
  expect(taskShortfall(task())).toEqual({ good: 97, short: 3, undecided: ["Б-000014"] });
  expect(reworkRows(task()).map((row) => row.defect.number)).toEqual(["Б-000012"]);
});

it("closes with the shortfall number the window states", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ task: {} }), { status: 200, headers: { "Content-Type": "application/json" } }));
  const refresh = vi.fn(async () => undefined);
  const close = vi.fn();
  render(<ShortCloseWindow task={task()} close={close} refresh={refresh} />);
  expect(screen.getByText(/Брак без решения: Б-000014/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Отметить «Выполнено» — недостача 3 шт" }));
  await waitFor(() => expect(close).toHaveBeenCalled());
  const [path, init] = fetch.mock.calls[0];
  expect(String(path)).toBe("/api/production/tasks/t1/status");
  expect(JSON.parse(String(init?.body))).toEqual({ version: 7, done: true, confirm_short: 3 });
});

it("hands in rework up to what is left and explains a too large number under the field", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ warnings: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
  render(<ReworkList task={task()} canAct refresh={async () => undefined} />);
  fireEvent.click(screen.getByRole("button", { name: "Сдать после доработки…" }));
  const field = screen.getByRole("spinbutton", { name: "Доработано, шт" });
  fireEvent.change(field, { target: { value: "3" } });
  expect(screen.getByText("Доработать можно не больше 2 шт")).toBeTruthy();
  fireEvent.change(field, { target: { value: "2" } });
  fireEvent.click(screen.getByRole("button", { name: "Сдать 2 шт" }));
  await waitFor(() => expect(fetch).toHaveBeenCalled());
  const [path, init] = fetch.mock.calls[0];
  expect(String(path)).toBe("/api/production/defects/d1/rework");
  expect(JSON.parse(String(init?.body))).toEqual({ version: 2, quantity: 2, operator_id: "u1" });
});
