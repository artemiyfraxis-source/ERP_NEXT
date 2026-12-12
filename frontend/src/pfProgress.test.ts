import { describe, expect, it } from "vitest";
import type { ProductionOperation, ProductionTask } from "./api";
import { activeTasks, pfProgress, pfProgressSummary, shortName } from "./pfProgress";

const names = { a: "Смирнова Елена Петровна", b: "Волков Дмитрий", c: "Орлов Игорь" };

function operation(key: string, patch: Partial<ProductionOperation> = {}): ProductionOperation {
  return { id: `o-${key}`, position: 1, code: "", stage: "Этап", description: "", seconds_per_unit: "0", setup_seconds: "0", norm_seconds: 0,
    operator_ids: [], planned_start: null, planned_finish: null, assigned_by: null, stage_key: key, state: "не начата", ...patch };
}

function task(id: string, operations: ProductionOperation[], patch: Partial<ProductionTask> = {}): ProductionTask {
  return { id, number: `ПЗ-${id}`, version: 1, created_at: "2026-12-01", project: "708К.2", item: "КБ1", name: "", quantity: 40, fulfillment_request_id: null,
    deadline: null, status: "Запущено", launched_by: "", planned_start: null, planned_finish: null, assigned: 0, operations, ...patch };
}

const share = (operator_id: string, patch = {}) => ({ operator_id, quantity: null, planned_start: null, planned_finish: null, started_at: null, finished_at: null, ...patch });

describe("pfProgress", () => {
  it("сделано, в работе «18 из 40», ждёт назначенного, не назначен", () => {
    const result = pfProgress([task("1", [
      operation("b1", { state: "выполнена", fact: { good: "40", defect: "0", processed: "40" }, operator_ids: ["b"], shares: [share("b", { finished_at: "2026-12-10T12:00:00" })] }),
      operation("b3", { state: "в работе", fact: { good: "18", defect: "0", processed: "18" }, operator_ids: ["a"], shares: [share("a", { started_at: "2026-12-11T08:30:00" })] }),
      operation("b4", { operator_ids: ["a"], shares: [share("a", { planned_start: "2026-12-11T08:00:00" })] }),
      operation("b5"),
    ])], { names });
    expect(result.b1).toEqual({ state: "done", done: 40, total: 40, who: "Волков Д." });
    expect(result.b3).toEqual({ state: "work", done: 18, total: 40, who: "Смирнова Е. · с 11.12" });
    expect(result.b4).toEqual({ state: "wait", done: 0, total: 40, who: "Смирнова Е. · с 11.12" });
    expect(result.b5).toEqual({ state: "none", done: 0, total: 40 });
  });

  it("доли по людям: в работе — только взявшие и не закончившие, несколько — «+N»", () => {
    const result = pfProgress([task("1", [operation("x", { state: "в работе", fact: { good: "10", defect: "0", processed: "10" }, operator_ids: ["a", "b", "c"], shares: [
      share("a", { started_at: "2026-12-11T08:00:00" }), share("b", { started_at: "2026-12-10T09:00:00" }), share("c", { started_at: "2026-12-09T09:00:00", finished_at: "2026-12-10T09:00:00" })] })])], { names });
    expect(result.x.who).toBe("Смирнова Е. +1 · с 10.12");
  });

  it("количество берётся из required_quantity, а не из тиража задания", () => {
    const result = pfProgress([task("1", [operation("x", { required_quantity: "240", state: "в работе", fact: { good: "60", defect: "0", processed: "60" } })])]);
    expect(result.x).toMatchObject({ done: 60, total: 240 });
  });

  it("отменённое задание не учитывается никогда", () => {
    expect(pfProgress([task("1", [operation("x", { state: "в работе" })], { status: "Отменено" })])).toEqual({});
  });

  it("окно из задания — считается только оно; без него — несколько заданий складываются", () => {
    const first = task("1", [operation("x", { state: "в работе", fact: { good: "10", defect: "0", processed: "10" } })]);
    const second = task("2", [operation("x", { operator_ids: ["a"] })], { quantity: 20 });
    expect(pfProgress([first, second], { taskId: "2", names }).x).toMatchObject({ state: "wait", done: 0, total: 20 });
    expect(pfProgress([first, second], { names }).x).toMatchObject({ state: "work", done: 10, total: 60 });
  });

  it("выполненное прошлое задание не мешает активному, а когда все выполнены — блок сделан", () => {
    const old = task("1", [operation("x", { state: "выполнена" })]);
    const fresh = task("2", [operation("x", { state: "в работе", fact: { good: "5", defect: "0", processed: "5" } })]);
    expect(pfProgress([old, fresh]).x).toMatchObject({ state: "work", done: 5, total: 40 });
    expect(pfProgress([old]).x).toMatchObject({ state: "done", done: 40, total: 40 });
  });

  it("голая операция {stage_key, state} и операция с null не роняют расчёт", () => {
    const bare = { stage_key: "a", state: "в работе" } as unknown as ProductionOperation;
    const nulls = { stage_key: "b", state: null, operator_ids: null, shares: null, fact: null, required_quantity: null, planned_start: null, planned_finish: null } as unknown as ProductionOperation;
    const result = pfProgress([{ id: "1", status: "Запущено", quantity: 40, operations: [bare, nulls] } as unknown as ProductionTask], { names });
    expect(result.a).toEqual({ state: "work", done: 0, total: 40 });
    expect(result.b).toEqual({ state: "none", done: 0, total: 40 });
  });

  it("задание без операций и доля с null-датами", () => {
    const share = { operator_id: "a", quantity: null, planned_start: null, planned_finish: null, started_at: null, finished_at: null };
    expect(pfProgress([{ id: "1", status: "Запущено" } as unknown as ProductionTask])).toEqual({});
    expect(pfProgress([task("1", [operation("x", { state: "в работе", shares: [share], operator_ids: undefined as unknown as string[] })])], { names }).x.who).toBe("Смирнова Е.");
  });

  it("операция без блока и будущее задание доски не считаются", () => {
    expect(pfProgress([task("1", [operation("", { stage_key: null })]), task("2", [operation("y")], { pending: true })])).toEqual({});
  });
});

describe("pfProgressSummary", () => {
  it("«сделано 2 из 6 ПФ · в работе 1 · ждёт 3»; пока ход не по всем блокам — пусто", () => {
    const state = (value: "done" | "work" | "wait" | "none") => ({ state: value });
    const all = { a: state("done"), b: state("done"), c: state("work"), d: state("wait"), e: state("none"), f: state("none") };
    expect(pfProgressSummary(all, 6)).toBe("сделано 2 из 6 ПФ · в работе 1 · ждёт 3");
    expect(pfProgressSummary({ a: state("done") }, 6)).toBe("");
  });
});

describe("shortName", () => {
  it("фамилия и инициал", () => {
    expect(shortName("Смирнова Елена Петровна")).toBe("Смирнова Е.");
    expect(shortName("Орлов")).toBe("Орлов");
  });
});

describe("лист ТК — только действующие задания", () => {
  const running = (id: string, quantity: number, state: ProductionOperation["state"] = "в работе") =>
    task(id, [operation("x", { state, fact: { good: "5", defect: "0", processed: "5" } })], { number: `ПЗ-${id}`, quantity });

  it("карточка только с выполненным заданием — хода нет совсем", () => {
    const finished = task("1", [operation("x", { state: "выполнена" })], { status: "Выполнено" });
    expect(activeTasks([finished])).toEqual([]);
    expect(pfProgress(activeTasks([finished]))).toEqual({});
  });

  it("отменённое + выполненное + одно действующее — считается только действующее", () => {
    const tasks = [task("1", [operation("x", { state: "выполнена" })], { status: "Выполнено" }),
      task("2", [operation("x", { state: "в работе" })], { status: "Отменено" }), running("3", 40), task("4", [operation("x")], { pending: true })];
    const active = activeTasks(tasks);
    expect(active.map((item) => item.id)).toEqual(["3"]);
    expect(pfProgress(active).x).toMatchObject({ state: "work", done: 5, total: 40 });
    expect(pfProgressSummary({ x: { state: "work" } }, 1, active)).toBe("Задание ПЗ-3: сделано 0 из 1 ПФ · в работе 1");
  });

  it("два действующих — числа суммируются, оба номера названы", () => {
    const active = activeTasks([running("0101", 40), running("0104", 40)]);
    expect(pfProgress(active).x).toMatchObject({ done: 10, total: 80 });
    expect(pfProgressSummary({ x: { state: "work" } }, 1, active)).toBe("Задания ПЗ-0101, ПЗ-0104 (всего 80 шт): сделано 0 из 1 ПФ · в работе 1");
  });

  it("окно задания: выполненное задание всё равно показывается", () => {
    const finished = task("1", [operation("x", { state: "выполнена" })], { status: "Выполнено" });
    expect(pfProgress([finished], { taskId: "1" }).x).toMatchObject({ state: "done", done: 40, total: 40 });
  });
});
