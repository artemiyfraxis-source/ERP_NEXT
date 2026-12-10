import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReworkList, ShortCloseWindow } from "./TaskShortfall";
import { reworkRows, shortfallDefects, taskShortfall, type ShortTask, type StageDefect } from "./productionShortApi";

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
      operation(1, { fact: { good: "97", defect: "3", processed: "100" }, defects: [defect(), defect({ id: "d2", number: "Б-000014", status: "Ожидает решения", disposition: null, reworked: "0", rework_left: "0" })] }),
      operation(2, { final: true, fact: { good: "97", defect: "0", processed: "97" }, defects: [] }),
    ],
  } as unknown as ShortTask;
}

afterEach(() => vi.restoreAllMocks());

it("counts the shortfall from the final stage and lists undecided defects and rework rows", () => {
  expect(taskShortfall(task())).toEqual({ good: 97, short: 3, undecided: ["Б-000014"] });
  expect(reworkRows(task()).map((row) => row.defect.number)).toEqual(["Б-000012"]);
  // За недостачей — недоработанные штуки каждой записи брака: 3 − 1 и 3 − 0.
  expect(shortfallDefects(task()).map((row) => [row.defect.number, row.pieces])).toEqual([["Б-000012", 2], ["Б-000014", 3]]);
});

it("closes with the shortfall number the window states", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ task: {} }), { status: 200, headers: { "Content-Type": "application/json" } }));
  const refresh = vi.fn(async () => undefined);
  const close = vi.fn();
  render(<ShortCloseWindow task={task()} close={close} refresh={refresh} />);
  const why = screen.getByRole("table", { name: "Брак за недостачей" });
  expect(Array.from(why.querySelectorAll("tbody tr")).map((row) => Array.from(row.children).map((cell) => cell.textContent))).toEqual([
    ["Б-000012", "1 «Резка»", "2", "на доработке"], ["Б-000014", "1 «Резка»", "3", "не принято"]]);
  expect(screen.getByText("КБ недополучит 3 шт. Их можно запустить отдельным заданием: остаток к запуску КБ вырастет на 3 шт.")).toBeTruthy();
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
  const field = screen.getByRole("textbox", { name: "Доработано, шт" }) as HTMLInputElement;
  expect(field.value).toBe("2");
  fireEvent.change(field, { target: { value: "3" } });
  expect(screen.getByText("Доработать можно не больше 2 шт")).toBeTruthy();
  expect((screen.getByRole("button", { name: "Сдать" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(field, { target: { value: "1,5" } });
  expect(screen.getByText("Целое число штук, не меньше 1")).toBeTruthy();
  fireEvent.change(field, { target: { value: "1" } });
  expect((screen.getByRole("button", { name: "Доработано: меньше на 1" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Доработано: больше на 1" }));
  expect(field.value).toBe("2");
  expect((screen.getByRole("button", { name: "Доработано: больше на 1" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Сдать 2 шт" }));
  await waitFor(() => expect(fetch).toHaveBeenCalled());
  const [path, init] = fetch.mock.calls[0];
  expect(String(path)).toBe("/api/production/defects/d1/rework");
  expect(JSON.parse(String(init?.body))).toEqual({ version: 2, quantity: 2, operator_id: "u1" });
  expect(new Headers(init?.headers).get("Idempotency-Key")).toBeTruthy();
});

it("keeps the replay key after a lost answer and sends the same key again", async () => {
  const fetch = vi.spyOn(globalThis, "fetch")
    .mockRejectedValueOnce(new TypeError("Failed to fetch"))
    .mockResolvedValue(new Response(JSON.stringify({ warnings: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
  render(<ReworkList task={task()} canAct refresh={async () => undefined} />);
  fireEvent.click(screen.getByRole("button", { name: "Сдать после доработки…" }));
  fireEvent.click(screen.getByRole("button", { name: "Сдать 2 шт" }));
  await waitFor(() => expect(screen.getByRole("alert")).toBeTruthy());
  fireEvent.click(screen.getByRole("button", { name: "Сдать 2 шт" }));
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
  const keys = fetch.mock.calls.map(([, init]) => new Headers(init?.headers).get("Idempotency-Key"));
  expect(keys[0]).toBeTruthy();
  expect(keys[1]).toBe(keys[0]);
});

// --- PB-2a-B2: «Отменить сдачу после доработки…» и «Списать остаток доработки…» в строке ---------------------------------

function withHandIns(): ShortTask {
  const value = task();
  value.operations[0].defects![0].hand_ins = [
    { output_id: "out1", box_id: "b1", box: "000123-4", good: "1", operator_id: "u1", at: "2026-09-22T10:00:00", box_status: "Закрыта оператором", cancellable: true },
    { output_id: "out2", box_id: "b2", box: "000124-2", good: "1", operator_id: "u1", at: "2026-09-22T11:00:00", box_status: "Израсходована", cancellable: false },
  ];
  return value;
}

function rowsOf(name: string): string[][] {
  return Array.from(screen.getByRole("table", { name }).querySelectorAll("tbody tr"))
    .map((row) => Array.from(row.children).map((cell) => cell.textContent ?? ""));
}

it("lists rework hand-ins with the cancel action in the row or the reason it is gone", () => {
  render(<ReworkList task={withHandIns()} canAct refresh={async () => undefined} names={{ u1: "Оператор" }} />);
  const rows = rowsOf("Сдано после доработки");
  expect(rows.map((row) => row.slice(0, 5))).toEqual([
    ["Б-000012", "1 «Резка»", "000123-4", "1", "Оператор"], ["Б-000012", "1 «Резка»", "000124-2", "1", "Оператор"]]);
  expect(rows[0][6]).toBe("Отменить сдачу…");
  expect(rows[1][6]).toBe("взята дальше");
  expect(screen.getAllByRole("button", { name: "Отменить сдачу…" })).toHaveLength(1);
  expect(rowsOf("Брак на доработке")[0][5]).toBe("Сдать после доработки…Списать остаток доработки…");
});

it("cancels a hand-in only with a reason and names the numbers", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ warnings: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
  render(<ReworkList task={withHandIns()} canAct refresh={async () => undefined} />);
  fireEvent.click(screen.getByRole("button", { name: "Отменить сдачу…" }));
  expect(screen.getByText("Коробка 000123-4 удаляется, 1 шт снова ждут доработки по браку Б-000012.")).toBeTruthy();
  expect(screen.getByText("После отмены осталось доработать").nextElementSibling?.textContent).toBe("3 шт");
  const submit = screen.getByRole("button", { name: "Отменить сдачу 1 шт" });
  fireEvent.click(submit);
  expect(screen.getByText("Укажите причину — она останется в журнале действий")).toBeTruthy();
  expect((submit as HTMLButtonElement).disabled).toBe(true);
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.change(screen.getByRole("textbox", { name: "Причина" }), { target: { value: "сдали 1, а доработано 0" } });
  fireEvent.click(screen.getByRole("button", { name: "Отменить сдачу 1 шт" }));
  await waitFor(() => expect(fetch).toHaveBeenCalled());
  const [path, init] = fetch.mock.calls[0];
  expect(String(path)).toBe("/api/production/rework-outputs/out1/cancel");
  expect(JSON.parse(String(init?.body))).toEqual({ version: 2, reason: "сдали 1, а доработано 0" });
});

it("scraps the rework rest with a reason", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify({ warnings: [], scrapped: "2" }), { status: 200, headers: { "Content-Type": "application/json" } }));
  render(<ReworkList task={task()} canAct refresh={async () => undefined} />);
  fireEvent.click(screen.getByRole("button", { name: "Списать остаток доработки…" }));
  expect(screen.getByText("Списать").nextElementSibling?.textContent).toBe("2 шт");
  fireEvent.change(screen.getByRole("textbox", { name: "Причина" }), { target: { value: "порвали жилу" } });
  fireEvent.click(screen.getByRole("button", { name: "Списать 2 шт" }));
  await waitFor(() => expect(fetch).toHaveBeenCalled());
  const [path, init] = fetch.mock.calls[0];
  expect(String(path)).toBe("/api/production/defects/d1/scrap-rest");
  expect(JSON.parse(String(init?.body))).toEqual({ version: 2, reason: "порвали жилу" });
});

it("shows hand-ins without actions to a viewer", () => {
  render(<ReworkList task={withHandIns()} canAct={false} refresh={async () => undefined} />);
  expect(screen.queryByRole("button", { name: "Отменить сдачу…" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Списать остаток доработки…" })).toBeNull();
  expect(rowsOf("Сдано после доработки")[1][6]).toBe("взята дальше");
});
