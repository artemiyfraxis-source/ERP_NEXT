import { expect, it } from "vitest";
import type { Principal, ProductionTask } from "./api";
import type { NavItem } from "./navigation";
import { deedGroups, myDeeds, sectionCounts, todayLine, todayOperations, type TodayRow } from "./HomeToday";

const row = (key: string, group: string, count: number, date: string | null = null, section = "receiving"): TodayRow => ({
  key, group, label: `Дело ${key}`, count, forms: ["позиция", "позиции", "позиций"], date, date_label: "срок", overdue: false,
  hint: "", extra: "", section, params: {}, action: "Открыть",
});

it("groups the deeds, earliest date first, and lists the empty kinds once", () => {
  const view = deedGroups([
    row("a", "Приёмка", 2, "2026-12-12"), row("b", "Приёмка", 0), row("c", "Комплектация и выдача", 3, "2026-12-11", "kitting"),
    row("d", "Отгрузка", 1, null, "intake"), row("e", "Приёмка", 1),
  ]);
  expect(view.groups.map((group) => [group.title, group.count])).toEqual([["Комплектация и выдача", 3], ["Приёмка", 3], ["Отгрузка", 1]]);
  expect(view.empty).toEqual(["дело b"]);
  expect(deedGroups([row("b", "Приёмка", 0)]).groups).toEqual([]);
  expect(deedGroups([{ ...row("x", "Техкарты", 0), label: "Выпустить ЭТК" }]).empty).toEqual(["выпустить ЭТК"]);
});

it("counts deeds per section for the menu", () => {
  expect(sectionCounts([row("a", "Приёмка", 2), row("b", "Приёмка", 1), row("c", "К", 4, null, "kitting"), row("d", "К", 0, null, "intake")]))
    .toEqual({ receiving: 3, kitting: 4, intake: 0 });
});

it("names the day in Russian", () => {
  expect(todayLine(new Date(2026, 11, 10))).toBe("четверг, 10.12.2026");
});

const op = (id: string, extra: Partial<ProductionTask["operations"][number]>) => ({
  id, position: 1, code: "", stage: `Операция ${id}`, description: "", seconds_per_unit: "0", setup_seconds: "0", norm_seconds: 0,
  operator_ids: ["me"], planned_start: null, planned_finish: null, assigned_by: null, ...extra,
});
const task = (operations: ProductionTask["operations"]): ProductionTask => ({
  id: "t1", number: "ПЗ-0001", version: 1, created_at: "", project: "614К.1", item: "1", name: "Жгут", quantity: 100,
  fulfillment_request_id: null, deadline: null, status: "Запущено", launched_by: "", planned_start: null, planned_finish: null,
  assigned: 1, operations,
});

it("keeps today's open operations: running, planned up to today, unplanned; not tomorrow's or done", () => {
  const now = new Date(2026, 11, 10, 9, 0);
  const result = todayOperations([task([
    op("running", { state: "в работе", planned_start: "2026-12-15T08:00:00" }),
    op("today", { planned_start: "2026-12-10T13:00:00" }),
    op("late", { planned_start: "2026-12-08T08:00:00" }),
    op("unplanned", {}),
    op("tomorrow", { planned_start: "2026-12-11T08:00:00" }),
    op("done", { state: "выполнена", planned_start: "2026-12-10T08:00:00" }),
  ])], now);
  expect(result.open.map((item) => item.operation.id)).toEqual(["running", "today", "late", "unplanned"]);
  expect(result.done).toBe(1);
});

it("keeps the deeds of the person's own screens; full access keeps all", () => {
  const person = (level: string): Principal => ({ user: { id: "1", email: "", name: "", department: "" }, roles: [level], access_level: level, permissions: {} });
  const rows = [row("a", "Приёмка", 1), row("b", "ОТК", 2, null, "quality"), row("c", "Комплектация", 3, null, "kitting")];
  const work = [{ id: "quality", label: "ОТК" }, { id: "registry", label: "Реестр изделий" }] as NavItem[];
  expect(myDeeds(rows, person("foreman"), work).map((item) => item.key)).toEqual(["b"]);
  expect(myDeeds(rows, person("superadmin"), []).map((item) => item.key)).toEqual(["a", "b", "c"]);
});
