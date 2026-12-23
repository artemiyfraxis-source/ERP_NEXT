import { act, renderHook } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ApiError, productionApi, type AutoplanContext, type AutoplanPreview, type AutoplanProposal } from "./api";
import { BERLIN, NEW_YORK, YEKATERINBURG, inBrowserZone } from "./test/browserZone";
import { draftOf, useBoardAutoplan } from "./useBoardAutoplan";

function proposal(over: Partial<AutoplanProposal>): AutoplanProposal {
  return {
    task_id: "t1", task_version: 3, task_number: "ПЗ-1", operation_id: "o1", position: 1, stage: "Резка", code: "CUT",
    operator_id: "p1", operator_name: "Иванов И.", start: "2026-12-08T09:00:00+01:00", finish: "2026-12-08T11:00:00+01:00",
    machine: "", setup_label: "", changeover_seconds: 0, setup_seconds: 0, batched: false, ...over,
  };
}

const preview: AutoplanPreview = {
  period: { start: "2026-12-08T09:00:00+01:00", last_day: "2026-12-12" },
  scope: { tasks: 1, new: 1, fitters: 2 },
  new_tasks: [{ task_id: "n1", techcard_id: "tc1", project: "708К", index: "КБ2", name: "Жгут", quantity: 5, deadline: null }],
  proposals: [
    proposal({}),
    proposal({ task_id: "n1", task_number: "Новое · КБ2", operation_id: "nop", position: 2, operator_id: "p2", operator_name: "Петров П.", new: true,
      start: "2026-12-09T09:00:00+01:00", finish: "2026-12-09T12:00:00+01:00" }),
  ],
  batches: [],
  unplaced: [{ operation_id: "o9", task_id: "t1", task_number: "ПЗ-1", position: 3, reason: "Нет допуска" }, { operation_id: null, task_id: null, techcard_id: "tc7", task_number: "КБ5", position: 4, reason: "Нет тиража" }],
  warnings: ["Станок занят"],
  stats: { changeovers: 0, changeovers_naive: 0, saved_seconds: 0 },
  fingerprint: "fp1",
};

const context = {
  tasks: [{ id: "t1", number: "ПЗ-1", project: "708К", item: "КБ1", name: "", deadline: null }, { id: "t2", number: "ПЗ-2", project: "708К", item: "КБ3", name: "", deadline: null }],
  new: [{ techcard_id: "tc1", project: "708К", index: "КБ2", name: "", run: "5", deadline: null, operations: 3, skipped: "" }, { techcard_id: "tc7", project: "708К", index: "КБ5", name: "", run: "5", deadline: null, operations: 3, skipped: "" }],
  fitters: [{ id: "p1", name: "Иванов И.", site: "ЦАР", free_seconds: 1 }, { id: "p2", name: "Петров П.", site: "ЦАР", free_seconds: 1 }],
} as unknown as AutoplanContext;

afterEach(() => vi.restoreAllMocks());

it("maps proposals to ghosts with new KB keys, finish and deadline verdict", () => {
  const draft = draftOf({ project: "708К" }, preview, "2026-12-09");
  expect(draft.ghosts.map((item) => [item.key, item.isNew, item.taskId, item.techcardId])).toEqual([["o1", false, "t1", null], ["tc1:2", true, null, "tc1"]]);
  expect(draft.finish).toBe(new Date("2026-12-09T12:00:00+01:00").getTime());
  expect(draftOf({ project: "708К" }, preview, "2026-12-09").meetsDeadline).toBe(true);
  expect(draftOf({ project: "708К" }, preview, "2026-12-08").meetsDeadline).toBe(false);
  expect(draftOf({ project: "708К" }, preview, null).meetsDeadline).toBeNull();
  expect(draft.unplaced).toEqual([{ key: "o9", reason: "Нет допуска" }, { key: "tc7:4", reason: "Нет тиража" }]);
  expect(draft.warnings).toEqual(["Станок занят"]);
});

it("one КБ excludes every other task and card of the project", async () => {
  vi.spyOn(productionApi, "autoplanContext").mockResolvedValue(context);
  const run = vi.spyOn(productionApi, "autoplanPreview").mockResolvedValue(preview);
  const { result } = renderHook(() => useBoardAutoplan({ site: "ЦАР", deadlineOf: () => null, onApplied: vi.fn() }));
  await act(() => result.current.preview({ project: "708К", kb: { taskId: "t1", techcardId: null } }));
  expect(run).toHaveBeenCalledWith({ mode: "project", project: "708К", people: ["p1", "p2"], exclude: ["t2", "tc1", "tc7"], site: "ЦАР" });
  expect(result.current.draft?.fingerprint).toBe("fp1");
});

it("apply builds an undo step incl. created tasks, and cancel drops the draft", async () => {
  vi.spyOn(productionApi, "autoplanContext").mockResolvedValue(context);
  vi.spyOn(productionApi, "autoplanPreview").mockResolvedValue(preview);
  const apply = vi.spyOn(productionApi, "autoplanApply").mockResolvedValue({ applied: 2, tasks: [{ id: "t1", number: "ПЗ-1", version: 4 }], created: [{ id: "c1", number: "ПЗ-9" }] });
  vi.spyOn(productionApi, "list").mockResolvedValue({ tasks: [{ id: "c1", version: 1, techcard_id: "tc1", operations: [{ id: "real2", position: 2 }] }], next_cursor: null } as never);
  const onApplied = vi.fn();
  const { result } = renderHook(() => useBoardAutoplan({ site: "", deadlineOf: () => null, onApplied }));
  await act(() => result.current.preview({ project: "708К" }));
  await act(() => result.current.apply());
  expect(apply.mock.calls[0][0]).toMatchObject({ fingerprint: "fp1", items: [{ task_id: "t1", operation_id: "o1", operator_id: "p1" }, { task_id: "n1", operation_id: "nop", operator_id: "p2" }] });
  const [undo, message] = onApplied.mock.calls[0];
  expect(undo.before).toEqual([
    { task_id: "t1", task_version: 4, operation_id: "o1", operator_id: null, remove_operator_id: "p1", start: null, finish: null, quantity: null },
    { task_id: "c1", task_version: 1, operation_id: "real2", operator_id: null, remove_operator_id: "p2", start: null, finish: null, quantity: null },
  ]);
  expect(message).toContain("2");
  expect(result.current.draft).toBeNull();
});

it("apply warnings («… — назначено без станка») reach the toast text", async () => {
  vi.spyOn(productionApi, "autoplanContext").mockResolvedValue(context);
  vi.spyOn(productionApi, "autoplanPreview").mockResolvedValue(preview);
  const warning = "ПЗ-1: Операция ЭТК №1: на площадке ЦАР нет действующего станка ОБ.094 из ЭТК — назначено без станка";
  vi.spyOn(productionApi, "autoplanApply").mockResolvedValue({ applied: 1, tasks: [{ id: "t1", number: "ПЗ-1", version: 4 }], created: [], warnings: [warning] });
  const onApplied = vi.fn();
  const { result } = renderHook(() => useBoardAutoplan({ site: "", deadlineOf: () => null, onApplied }));
  await act(() => result.current.preview({ project: "708К" }));
  await act(() => result.current.apply());
  expect(onApplied.mock.calls[0][1]).toBe(`Назначено 1 ПФ · ${warning}`);
});

it("a stale fingerprint (409) shows the board-changed message", async () => {
  vi.spyOn(productionApi, "autoplanContext").mockResolvedValue(context);
  vi.spyOn(productionApi, "autoplanPreview").mockResolvedValue(preview);
  vi.spyOn(productionApi, "autoplanApply").mockRejectedValue(new ApiError("conflict", 409));
  const onApplied = vi.fn();
  const { result } = renderHook(() => useBoardAutoplan({ site: "", deadlineOf: () => null, onApplied }));
  await act(() => result.current.preview({ project: "708К" }));
  await act(() => result.current.apply());
  expect(result.current.error).toBe("Доска изменилась — пересчитайте");
  expect(onApplied).not.toHaveBeenCalled();
  act(() => result.current.cancel());
  expect(result.current.error).toBe("");
});

const press = { enabled: true, task_version: 3, requirements: [{ etk_position: 1, family: "Пресс", machines: [{ id: "m1", name: "Пресс", model: "X", site: "ЦАР" }] }] };
const withMachines: AutoplanPreview = { ...preview, proposals: [proposal({ resources: press }), preview.proposals[1]] };

it("предложение со станками: draft.machines, «Применить» без выбора не пишет, с выбором шлёт machine_bindings", async () => {
  vi.spyOn(productionApi, "autoplanContext").mockResolvedValue(context);
  vi.spyOn(productionApi, "autoplanPreview").mockResolvedValue(withMachines);
  const apply = vi.spyOn(productionApi, "autoplanApply").mockResolvedValue({ applied: 2, tasks: [], created: [], before: [
    { task_id: "t1", task_version: 4, operation_id: "o1", operator_id: null, remove_operator_id: "p1", start: null, finish: null, quantity: null }] });
  const onApplied = vi.fn();
  const { result } = renderHook(() => useBoardAutoplan({ site: "", deadlineOf: () => null, onApplied }));
  await act(() => result.current.preview({ project: "708К" }));
  expect(result.current.draft?.machines).toEqual([{ operationId: "o1", version: 3, resources: press, label: "ПЗ-1 · Резка · Иванов И." }]);
  await act(() => result.current.apply());
  expect(apply).not.toHaveBeenCalled();
  expect(result.current.error).toContain("станки");
  await act(() => result.current.apply({ o1: [{ etk_position: 1, machine_id: "m1" }] }));
  expect(apply.mock.calls[0][0].items).toEqual([
    { task_id: "t1", operation_id: "o1", operator_id: "p1", machine_bindings: [{ etk_position: 1, machine_id: "m1" }] },
    { task_id: "n1", operation_id: "nop", operator_id: "p2" },
  ]);
  // Окна до применения — от сервера (он вернёт и сдвинутое), без догадок по предложению.
  expect(onApplied.mock.calls[0][0].before).toEqual([
    { task_id: "t1", task_version: 4, operation_id: "o1", operator_id: null, remove_operator_id: "p1", start: null, finish: null, quantity: null }]);
});

it("пока идёт «Применить», новый расчёт не стартует и не перетирает состояние", async () => {
  vi.spyOn(productionApi, "autoplanContext").mockResolvedValue(context);
  const run = vi.spyOn(productionApi, "autoplanPreview").mockResolvedValue(preview);
  let finish: (value: Awaited<ReturnType<typeof productionApi.autoplanApply>>) => void = () => {};
  vi.spyOn(productionApi, "autoplanApply").mockReturnValue(new Promise((resolve) => { finish = resolve; }));
  vi.spyOn(productionApi, "list").mockResolvedValue({ tasks: [], next_cursor: null } as never);
  const { result } = renderHook(() => useBoardAutoplan({ site: "", deadlineOf: () => null, onApplied: vi.fn() }));
  await act(() => result.current.preview({ project: "708К" }));
  let applying: Promise<void> = Promise.resolve();
  act(() => { applying = result.current.apply(); });
  await act(() => result.current.preview({ project: "708К", kb: { taskId: "t1", techcardId: null } }));
  expect(run).toHaveBeenCalledTimes(1);
  await act(async () => { finish({ applied: 2, tasks: [{ id: "t1", number: "ПЗ-1", version: 4 }], created: [] }); await applying; });
  expect(result.current.draft).toBeNull();
  expect(result.current.busy).toBe(false);
});

it.each([["Берлин", BERLIN], ["Нью-Йорк", NEW_YORK], ["Екатеринбург", YEKATERINBURG]])("время предложения без пояса — часы цеха в любом поясе браузера (%s)", (_, zone) => {
  const naive: AutoplanPreview = { ...preview, new_tasks: [], proposals: [proposal({ start: "2026-12-08T09:00:00", finish: "2026-12-08T23:30:00" })] };

  const draft = inBrowserZone(zone, () => draftOf({ project: "708К" }, naive, "2026-12-08"));

  expect(draft.ghosts[0].start).toBe(Date.parse("2026-12-08T09:00:00+01:00"));
  expect(draft.ghosts[0].finish).toBe(Date.parse("2026-12-08T23:30:00+01:00"));
  // 23:30 цеха — ещё 08.12 цеха (в Берлине уже 21:30, но ДЛ — день цеха).
  expect(draft.meetsDeadline).toBe(true);
});

it("введённый тираж КБ идёт в контекст, предпросмотр и «Применить» (PROD-01)", async () => {
  const contextCall = vi.spyOn(productionApi, "autoplanContext").mockResolvedValue(context);
  const run = vi.spyOn(productionApi, "autoplanPreview").mockResolvedValue({ ...preview, proposals: [proposal({})] });
  const apply = vi.spyOn(productionApi, "autoplanApply").mockResolvedValue({ applied: 1, tasks: [{ id: "t1", number: "ПЗ-1", version: 4 }], created: [], before: [] });
  const runsOf = vi.fn(() => ({ tc1: 10 }));
  const { result } = renderHook(() => useBoardAutoplan({ site: "", deadlineOf: () => null, runsOf, onApplied: vi.fn() }));
  await act(() => result.current.preview({ project: "708К" }));
  expect(runsOf).toHaveBeenCalledWith("708К");
  expect(contextCall.mock.calls[0][0]).toMatchObject({ runs: { tc1: 10 } });
  expect(run.mock.calls[0][0]).toMatchObject({ runs: { tc1: 10 } });
  await act(() => result.current.apply());
  expect(apply.mock.calls[0][0]).toMatchObject({ runs: { tc1: 10 } });
});

it("без введённого тиража поля runs нет — сервер берёт весь тираж КБ", async () => {
  vi.spyOn(productionApi, "autoplanContext").mockResolvedValue(context);
  const run = vi.spyOn(productionApi, "autoplanPreview").mockResolvedValue(preview);
  const { result } = renderHook(() => useBoardAutoplan({ site: "", deadlineOf: () => null, runsOf: () => ({}), onApplied: vi.fn() }));
  await act(() => result.current.preview({ project: "708К" }));
  expect(run.mock.calls[0][0]).not.toHaveProperty("runs");
});
