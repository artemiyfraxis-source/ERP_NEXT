import { expect, it } from "vitest";
import type { Principal, ProductionTask, ProductionWorkSession } from "./api";
import type { CuttingGroup } from "./cuttingGroups";
import type { NavItem } from "./navigation";
import { DEEDS, deedGroups, failedGroups, groupVerb, helpDeeds, shopDayEnd, myDeeds, noteGroups, operationVerb, overdueDays, planWindow, rowItems, sectionCounts, todayCuttingGroups, todayLine, todayOperations, urgentKey, type TodayItem, type TodayRow } from "./HomeToday";
import { myWork } from "./navigation";
import { requestMatches } from "./fulfillmentBoardModel";
import type { FulfillmentRequest } from "./api";

const row = (key: string, group: string, count: number, date: string | null = null, section = "receiving"): TodayRow => ({
  key, group, label: `Дело ${key}`, count, forms: ["позиция", "позиции", "позиций"], date, date_label: "срок", overdue: false,
  hint: "", extra: "", section, params: {}, action: "Открыть",
});

it("groups the deeds, earliest date first, and lists the empty kinds once", () => {
  const view = deedGroups([
    row("a", "Приёмка", 2, "2026-12-12"), row("b", "Приёмка", 0), row("c", "Комплектация и выдача", 3, "2026-12-11", "kitting"),
    row("d", "Отгрузка", 1, null, "intake"), row("e", "Приёмка", 1),
  ]);
  expect(view.groups.map((group) => [group.title, group.count])).toEqual([["Комплектация и выдача", 1], ["Приёмка", 2], ["Отгрузка", 1]]);  // дела, не сумма разных единиц
  expect(view.empty).toEqual(["дело b"]);
  expect(deedGroups([row("b", "Приёмка", 0)]).groups).toEqual([]);
  expect(deedGroups([{ ...row("x", "Техкарты", 0), label: "Выпустить ЭТК" }]).empty).toEqual(["выпустить ЭТК"]);
});

const item = (title: string, date: string | null = null): TodayItem => ({ title, detail: "", date, overdue: false, section: "kitting", params: { request: title } });

it("a deed with its objects counts objects, sorts by the nearest due date inside the group and keeps «ждём» last", () => {
  const view = deedGroups([
    { ...row("wait", "Комплектация", 1), action: "", items: [item("скоро", "2026-12-01")], more: 0 },
    { ...row("pick", "Комплектация", 5), items: [item("A", "2027-01-03"), item("B"), item("C")], more: 2 },
    { ...row("issue", "Комплектация", 1), items: [item("D", "2026-12-30")], more: 0 },
    { ...row("done", "Комплектация", 0), action: "", items: [], more: 0 },
  ]);
  expect(view.groups[0].rows.map((entry) => entry.key)).toEqual(["issue", "pick", "wait"]);
  // «Ждём» — не дело: в числе группы и меню его нет.
  expect(view.groups[0].count).toBe(6);
  expect(sectionCounts([{ ...row("wait", "Комплектация", 1), action: "", items: [item("скоро", "2026-12-01")], more: 0 }])).toEqual({ receiving: 0 });
  expect(view.empty).toEqual([]);
  // Главная кнопка — у ближайшего срока, а не у первой строки сервера; «ждём» кнопки не имеет.
  expect(urgentKey(view.groups, 3)).toBe("issue:0");
});

it("an answer without objects (an older server) stays one row that opens its section", () => {
  const old = { ...row("receiving_wait", "Приёмка", 2, "2026-12-11"), hint: "ЧипДип, Компэл", extra: "сегодня 1" };
  expect(rowItems(old)).toEqual([{ title: "ЧипДип, Компэл", detail: "2\u00a0позиции · сегодня 1", date: "2026-12-11", overdue: false, section: "receiving", params: {} }]);
  expect(deedGroups([old]).groups[0].count).toBe(1);
});

it("shows no number at «Снабжение»: three menu items share the section", () => {
  expect(sectionCounts([row("buy_rfq", "Снабжение", 4, null, "procurement")])).toEqual({});
  // Пункт меню считает те же дела, что главная: шесть операций одного задания — одно дело.
  expect(sectionCounts([{ ...row("shop_late", "Цех", 6, null, "production"), items: [item("614К.1")], more: 0 }])).toEqual({ production: 1 });
});

it("counts deeds per section for the menu", () => {
  expect(sectionCounts([row("a", "Приёмка", 2), row("b", "Приёмка", 1), row("c", "К", 4, null, "kitting"), row("d", "К", 0, null, "intake")]))
    .toEqual({ receiving: 3, kitting: 4, intake: 0 });
});

it("names the day in Russian", () => {
  expect(todayLine("2026-12-10")).toBe("четверг, 10.12.2026");
  expect(todayLine("")).toBe("");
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
  const result = todayOperations([task([
    op("running", { state: "в работе", planned_start: "2026-12-15T08:00:00" }),
    op("today", { planned_start: "2026-12-10T13:00:00" }),
    op("late", { planned_start: "2026-12-08T08:00:00" }),
    op("unplanned", {}),
    op("tomorrow", { planned_start: "2026-12-11T08:00:00" }),
    op("done", { state: "выполнена", planned_start: "2026-12-10T08:00:00" }),
  ])], "2026-12-10");
  expect(result.open.map((item) => item.operation.id)).toEqual(["running", "today", "late", "unplanned"]);
  expect(result.done).toBe(1);
});

it("the operation says the same verb as «Задания»", () => {
  const entry = (extra: Partial<ProductionTask["operations"][number]>) => { const operation = op("o1", extra); return { task: task([operation]), operation }; };
  const session = (id: string, status: string) => ({ task_id: "t1", operation_id: id, status }) as ProductionWorkSession;
  // «в работе» этапа — не моя начатая работа: у меня её ещё только начать.
  expect(operationVerb(entry({ state: "в работе" }), null)).toBe("Начать");
  expect(operationVerb(entry({}), session("o1", "В работе"))).toBe("Сдать…");
  expect(operationVerb(entry({}), session("o1", "Пауза"))).toBe("Продолжить");
  expect(operationVerb(entry({}), session("other", "В работе"))).toBe("");
  expect(operationVerb(entry({ readiness: { state: "waiting_stage", text: "" } as never }), null)).toBe("");
});

const cutting = (extra: Partial<CuttingGroup> = {}): CuttingGroup => ({
  id: "g1", number: "ГР-0001", version: 1, recipe_version: 2, recipe_key: "k", kind: "cut", project: "614К.1", site: "ЦАР", state: "open", membership_frozen: false,
  planned_start: "2026-12-10T08:00:00", planned_finish: "2026-12-10T10:00:00", norm_seconds: 0, session: null,
  rows: [{ id: "m1", task_id: "t1", operation_id: "o1", position: 1, state: "waiting", membership_state: "active" }] as never, ...extra });

it("a cutting group is today's work of the fitter", () => {
  const ids = (...groups: CuttingGroup[]) => todayCuttingGroups(groups, "2026-12-10").map((group) => group.id);
  expect(ids(cutting())).toEqual(["g1"]);
  expect(ids(cutting({ planned_start: "2026-12-11T08:00:00" }), cutting({ rows: [{ ...cutting().rows[0], state: "done" }] as never }))).toEqual([]);
  const run = (operator: string, status: string) => ({ operator_id: operator, status, cutting_group_id: "g1" }) as ProductionWorkSession;
  expect(groupVerb(cutting(), null, "me")).toBe("Начать");
  expect(groupVerb(cutting({ session: run("me", "В работе") }), null, "me")).toBe("Сдать…");
  expect(groupVerb(cutting({ session: run("me", "Пауза") }), null, "me")).toBe("Продолжить");
  expect(groupVerb(cutting({ session: run("other", "В работе") }), null, "me")).toBe("");
  expect(groupVerb(cutting({ partial_view: true }), null, "me")).toBe("");
});

it("a group the server could not count keeps its place and goes to the person it belongs to", () => {
  const failed = [{ group: "Приёмка", sections: ["receiving"] }, { group: "Цех", sections: ["production"] }];
  const groups = deedGroups([row("a", "Приёмка", 1)], failed).groups;
  expect(groups.map((group) => [group.title, group.count, Boolean(group.failed)])).toEqual([["Приёмка", 1, true], ["Цех", 0, true]]);
  const master: Principal = { user: { id: "1", email: "", name: "", department: "Производство" }, roles: ["foreman"], access_level: "foreman",
    permissions: { production: "edit", myops: "edit", receiving: "edit" } };
  expect(failedGroups(failed, master, myWork(master))).toEqual({ own: [failed[1]], help: [failed[0]] });
});

it("collapses the same event about the same project into one line with all its unread ids", () => {
  const note = (id: string, title: string, read = false, reference = title) => ({ id, title, read, created_at: `2026-12-08T17:1${id}:00`, type: "ship", body: id, reference }) as never;
  const groups = noteGroups([note("1", "Разрешения: 614К.1"), note("2", "Разрешения: 614К.1"), note("3", "Трек", true), note("4", "Разрешения: 591К.3", true)]);
  expect(groups.map((group) => [group.item.id, group.ids, group.unread])).toEqual([["2", ["2", "1"], true], ["4", [], false], ["3", [], false]]);
  // Один заголовок о разных заданиях — разные события.
  expect(noteGroups([note("1", "Можно начинать", false, "ПЗ-0001"), note("2", "Можно начинать", false, "ПЗ-0003")])).toHaveLength(2);
});

it("keeps the deeds of the person's own screens; full access keeps all", () => {
  const person = (level: string): Principal => ({ user: { id: "1", email: "", name: "", department: "" }, roles: [level], access_level: level, permissions: {} });
  const rows = [row("a", "Приёмка", 1), row("b", "ОТК", 2, null, "quality"), row("c", "Комплектация", 3, null, "kitting")];
  const work = [{ id: "quality", label: "ОТК" }, { id: "registry", label: "Реестр изделий" }] as NavItem[];
  expect(myDeeds(rows, person("foreman"), work).map((item) => item.key)).toEqual(["b"]);
  expect(myDeeds(rows, person("superadmin"), []).map((item) => item.key)).toEqual(["a", "b", "c"]);
});

it("shows both dates of a plan that crosses midnight", () => {
  expect(planWindow("2026-12-09T09:07:00", "2026-12-09T10:03:00")).toBe("09.12 09:07–10:03");
  expect(planWindow("2026-12-08T17:19:00", "2026-12-09T09:06:00")).toBe("08.12 17:19 – 09.12 09:06");
  expect(planWindow("2026-12-08T17:19:00", null)).toBe("08.12 17:19");
});

it("an inspector without the reference books still sees «Отдать на поверку»: the registry is one of her screens", () => {
  const inspector: Principal = { user: { id: "1", email: "", name: "", department: "" }, roles: ["foreman"], access_level: "foreman",
    permissions: { quality: "edit", myops: "edit", receiving: "edit" } };
  const rows = [row("instruments_due", "ОТК", 1, null, "references"), row("receiving_wait", "Приёмка", 2)];
  expect(myDeeds(rows, inspector, myWork(inspector)).map((item) => item.key)).toEqual(["instruments_due"]);
});

it("ends the shop day at the shop's (Berlin) midnight, whatever the browser's zone, on clock-change days too", () => {
  expect(shopDayEnd("2026-12-10").toISOString()).toBe("2026-12-10T23:00:00.000Z");
  expect(shopDayEnd("2026-12-31").toISOString()).toBe("2026-12-31T23:00:00.000Z");
  expect(shopDayEnd("2027-03-28").toISOString()).toBe("2027-03-28T22:00:00.000Z");
  expect(shopDayEnd("2027-10-31").toISOString()).toBe("2027-10-31T23:00:00.000Z");
});

it("puts a department's own deeds first and the rest under «Могу помочь»; no department mapping — rows as before", () => {
  const master: Principal = { user: { id: "1", email: "", name: "", department: "Производственный отдел" }, roles: ["foreman"], access_level: "foreman",
    permissions: { production: "edit", myops: "edit", receiving: "edit", warehouse: "edit", fulfillment: "edit" } };
  const rows = [row("a", "Приёмка", 2), row("b", "Задания", 1, null, "production")];
  const work = myWork(master);
  expect(myDeeds(rows, master, work).map((item) => item.key)).toEqual(["b"]);
  expect(helpDeeds(rows, master, work).map((item) => item.key)).toEqual(["a"]);
  const stranger = { ...master, user: { ...master.user, department: "КБ" } };
  expect(helpDeeds(rows, stranger, myWork(stranger))).toEqual([]);
  expect(helpDeeds(rows, { ...master, roles: ["admin"], access_level: "admin" }, [])).toEqual([]);
});

it("marks a plan that ended before today's server day as overdue, in whole days", () => {
  expect(overdueDays("2026-12-08T17:19:00+01:00", "2026-12-21")).toBe(13);
  expect(overdueDays("2026-12-20T23:00:00+01:00", "2026-12-21")).toBe(1);
  expect(overdueDays("2026-12-21T00:30:00+01:00", "2026-12-21")).toBe(0);
  expect(overdueDays("2026-12-22T10:00:00+01:00", "2026-12-21")).toBe(0);
  expect(overdueDays(null, "2026-12-21")).toBe(0);
});

it("says «дело» in the right form", () => {
  expect([1, 2, 5, 11, 21].map((n) => DEEDS(n).replace("\u00a0", " "))).toEqual(["1 дело", "2 дела", "5 дел", "11 дел", "21 дело"]);
});

it("the kitting board search finds a request by the number and by the project the home button passes", () => {
  const request = { number: "REQ.26.0000002", purpose: "614К.1 · КБ2", requester: "x", status: "Новая", lines: [] } as unknown as FulfillmentRequest;
  expect(requestMatches(request, "REQ.26.0000002")).toBe(true);
  expect(requestMatches(request, "614К.1")).toBe(true);
  expect(requestMatches(request, "708К.2")).toBe(false);
});
