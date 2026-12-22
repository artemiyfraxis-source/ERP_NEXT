import { act, cleanup, fireEvent, render, screen, within, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { CuttingGroupCard } from "./CuttingGroupCard";
import { ProductionPage } from "./ProductionPage";
import { cuttingLabels, cuttingLabelsPage, cuttingLabelsTitle, cuttingRows, type CuttingGroup } from "./cuttingGroups";
import type { Principal, ProductionTask } from "./api";
import { buildPrintDocumentHtml, openPrintDocument } from "./print";
import { captureQueueRefresh } from "./test/queueRefresh";

vi.mock("./print", async (original) => ({ ...await original<typeof import("./print")>(), openPrintDocument: vi.fn() }));
// Открытые простои (простой группы до «Начать») — без запроса: тесты считают свои запросы.
const openDowntimes = vi.hoisted(() => ({ items: [] as unknown[], refresh: 0 }));
vi.mock("./downtimeApi", async (original) => ({ ...await original<typeof import("./downtimeApi")>(),
  useOpenDowntimes: () => ({ items: openDowntimes.items, error: "" }),
  refreshOpenDowntimes: () => { openDowntimes.refresh += 1; return Promise.resolve(); } }));
afterEach(() => { vi.restoreAllMocks(); openDowntimes.items = []; openDowntimes.refresh = 0; });

const group: CuttingGroup = {
  id: "group-1", number: "РЗ-0001", version: 1, recipe_version: 1, recipe_key: "recipe", project: "708К.", site: "ЦАР",
  state: "open", membership_frozen: false, planned_start: "2026-11-17T09:00:00+03:00", planned_finish: "2026-11-17T13:00:00+03:00", norm_seconds: 14400,
  rows: Array.from({ length: 4 }, (_, index) => ({
    id: `member-${index}`, task_id: `task-${index}`, operation_id: `op-${index}`, task_version: 1,
    task_number: `ПЗ-${index + 1}`, project: "708К.", item: `КБ${index + 1}`, name: `Кабель ${index + 1}`, position: index,
    assembly_quantity: 15, blank_quantity: "60", operation_quantity: "15", cables_per_assembly: 4, cut_length_mm: 700 + index * 100,
    labels: [
      { text: `FRX.708К.12090${index}/AA.{№}`, material: "Трубка", qty: "1" },
      { text: "Разъём А", material: "Трубка", qty: "1" }, { text: "Разъём В", material: "Трубка", qty: "1" },
    ],
    good: "0", defects: "0", membership_state: "active", state: "assigned", operator_ids: ["operator"],
    planned_start: "2026-11-17T09:00:00+03:00", planned_finish: "2026-11-17T10:00:00+03:00", norm_seconds: 3600,
    boxes: [], etk_url: `/api/production/my/tasks/task-${index}/operations/op-${index}/etk`,
  })),
};
/** Факты полосы группы по порядку: «Осталось…» крупно, затем остальные. */
const facts = () => Array.from(document.querySelectorAll(".mo-now-facts dd")).map((cell) => cell.textContent);
const ranges = Object.fromEntries(group.rows.map((row) => [row.id, { first: 1, last: 15 }]));
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const plain = (rows: CuttingGroup["rows"]) => rows.map((row) => ({ ...row, labels: [] }));
const working: CuttingGroup = { ...group, version: 2, state: "frozen", session: {
  id: "session-1", task_id: "task-0", operation_id: "op-0", operator_id: "operator", cutting_group_id: group.id,
  started_at: new Date(Date.now() - 120000).toISOString(), status: "В работе", pause_started_at: null, pause_seconds: 0,
} };

it("starts one group and renders a working timer with separate PF and blank quantities", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ group: working, outputs: [] }));
  render(<CuttingGroupCard group={group} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Инструкция" }));
  expect(screen.getByRole("heading", { name: "Резка · 708К. · ПФ 1 Заготовки · 4 КБ" })).toBeTruthy();
  expect(document.querySelector(".mo-now-sub")).toHaveTextContent("РЗ-0001 · ЦАР · КБ1, КБ2, КБ3, КБ4 · план");
  expect(screen.getAllByRole("button", { name: "Начать" })).toHaveLength(1);
  expect(screen.getByRole("button", { name: "Начать" })).toBeEnabled();
  // Редизайн 17.12: до «Начать» одна главная — «Начать»; «Брак…» появляется у начатой группы.
  expect(screen.queryByRole("button", { name: "Брак…" })).toBeNull();
  expect(screen.getAllByRole("button", { name: "Простой…" })).toHaveLength(1);
  expect(screen.getByRole("button", { name: "Простой…" })).toBeEnabled();
  expect(screen.getAllByRole("row")).toHaveLength(5);
  expect(screen.getAllByText("60")).toHaveLength(4);
  fireEvent.click(screen.getByRole("button", { name: "Начать" }));
  await screen.findByText(/^Сейчас в работе · с \d\d:\d\d · 0:02$/);
  expect(screen.getByRole("button", { name: "Готово…" })).toHaveClass("primary");
  // «Начать» ends the operator's own open downtime on the server: the shared list is read again at once.
  expect(openDowntimes.refresh).toBe(1);
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(String(fetch.mock.calls[0][0])).toContain("/cutting-groups/group-1/start");
  expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toEqual({ version: 1 });
  // Walk 09.12: «Брак…» records a defect only — no «Годные», no «Сдать группу».
  fireEvent.click(screen.getByRole("button", { name: "Брак…" }));
  const dialog = screen.getByRole("dialog", { name: "Брак группы резки" });
  expect(within(dialog).queryByLabelText(/Годные/)).toBeNull();
  expect(within(dialog).queryByRole("button", { name: "Сдать группу" })).toBeNull();
  expect(within(dialog).getByRole("button", { name: "Записать брак" })).toBeDisabled();
});

it("«Брак…» posts one КБ with good 0 and the chosen cut in the description; it needs a cut on a combined group", async () => {
  const lines = [
    { member_id: "member-0", task_id: "task-0", task_number: "ПЗ-1", item: "КБ1", item_name: "Кабель 1", key: "1:1", kind: "cut" as const,
      setup_key: "a", setup_change: true, setup_text: "Заправьте HB4", art: "HB4 0,75", name: "белый", length_mm: 220,
      strip_a: null, strip_b: null, text: "", place: "", plan: 30, done: 10, left: 20, warnings: [] },
    { member_id: "member-0", task_id: "task-0", task_number: "ПЗ-1", item: "КБ1", item_name: "Кабель 1", key: "1:2", kind: "cut" as const,
      setup_key: "a", setup_change: false, setup_text: "", art: "HB4 0,75", name: "синий", length_mm: 180,
      strip_a: null, strip_b: null, text: "", place: "", plan: 30, done: 0, left: 30, warnings: [] },
  ];
  const combined: CuttingGroup = { ...working, recipe_version: 3, kind: "cut", lines, rows: [{ ...plain(group.rows)[0], lines }] };
  const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ group: combined, outputs: [] }));
  render(<CuttingGroupCard group={combined} readOnly={false} onBehalfOf="operator" renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Брак…" }));
  const dialog = screen.getByRole("dialog", { name: "Брак группы резки" });
  fireEvent.change(within(dialog).getByLabelText("Брак, шт"), { target: { value: "2" } });
  fireEvent.change(within(dialog).getByLabelText("Характер брака"), { target: { value: "Длина" } });
  fireEvent.change(within(dialog).getByLabelText("Описание брака"), { target: { value: "Короткий рез" } });
  expect(within(dialog).getByRole("button", { name: "Записать брак" })).toBeDisabled();
  fireEvent.change(within(dialog).getByLabelText("Отрезок"), { target: { value: "1:2" } });
  fireEvent.change(within(dialog).getByLabelText("Брак, шт"), { target: { value: "16" } });
  expect(within(dialog).getByRole("button", { name: "Записать брак" })).toBeDisabled();
  expect(within(dialog).getByText("Больше остатка (15 шт)")).toBeInTheDocument();
  fireEvent.change(within(dialog).getByLabelText("Брак, шт"), { target: { value: "2" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Записать брак" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Брак группы резки" })).toBeNull());
  expect(String(fetch.mock.calls[0][0])).toBe("/api/production/cutting-groups/group-1/submit?on_behalf_of=operator");
  expect(JSON.parse(String(fetch.mock.calls[0][1]?.body)).rows).toEqual([{ member_id: "member-0", good_quantity: "0", defect_quantity: "2",
    defect_character: "Длина", defect_description: "Отрезок: HB4 0,75 синий · 180 мм. Короткий рез" }]);
});

it("submits all KB quantities atomically and keeps the retry key and form after an error", async () => {
  const answers = [json({ detail: "Повторите запрос" }, 503), json({ group: working, outputs: [] })];
  const all = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) =>
    String(input).includes("/machines/runs/") ? json({ runs: [] }) : answers.shift()!);
  const submits = () => all.mock.calls.filter(([input]) => !String(input).includes("/machines/runs/"));
  // «Сдать…» stays the hand-in of a group without per-row «Готово» (tubes, labels).
  render(<CuttingGroupCard group={{ ...working, kind: "tubes", rows: plain(group.rows) }} readOnly={false} onBehalfOf="operator" renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Сдать…" }));
  fireEvent.change(screen.getByLabelText("Годные КБ1"), { target: { value: "4" } });
  fireEvent.change(screen.getByLabelText("Брак КБ1"), { target: { value: "1" } });
  expect(screen.getByRole("button", { name: "Сдать группу" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Характер брака КБ1"), { target: { value: "Размер" } });
  fireEvent.change(screen.getByLabelText("Описание брака КБ1"), { target: { value: "Короткий рез" } });
  fireEvent.click(screen.getByRole("button", { name: "Сдать группу" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Повторите запрос");
  expect(screen.getByLabelText("Годные КБ1")).toHaveValue("4");
  fireEvent.click(screen.getByRole("button", { name: "Сдать группу" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  const fetch = { mock: { calls: submits() } };
  expect(fetch.mock.calls).toHaveLength(2);
  expect(fetch.mock.calls[0][1]?.headers).toEqual(fetch.mock.calls[1][1]?.headers);
  expect(String(fetch.mock.calls[0][0])).toBe("/api/production/cutting-groups/group-1/submit?on_behalf_of=operator");
  const payload = JSON.parse(String(fetch.mock.calls[0][1]?.body));
  expect(payload.rows).toHaveLength(4);
  expect(payload.rows[0]).toMatchObject({ member_id: "member-0", good_quantity: "4", defect_quantity: "1", defect_description: "Короткий рез" });
  expect(payload.rows[1].good_quantity).toBe("15");
});

it("fills «Готово» of the КБ of that length from the ОБ.019 count, wires per ПФ taken into account", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => String(input).includes("/machines/runs/cutting/group-1")
    ? json({ runs: [{ run_id: "w1", inventory: "ОБ.019", length_mm: "700", count: 20, runs: 2, unknown: false,
      closed_at: "2026-11-19T10:05:00+03:00", closed_by: "Слава" }] })
    : json({ group: working, outputs: [] }));
  render(<CuttingGroupCard group={{ ...working, kind: "cut", rows: plain(group.rows) }} readOnly={false} onBehalfOf="operator" renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Готово…" }));
  await waitFor(() => expect(screen.getByLabelText("Сколько готово КБ1")).toHaveValue("5"));
  expect(screen.getByText(/Счётчик ОБ.019: 20 шт провода 700 мм, прогонов: 2.*«Готово» заполнено/)).toBeInTheDocument();
  expect(screen.getByLabelText("Сколько готово КБ2")).toHaveValue("15");
});

it("starts and stops group downtime and prevents submission during it", async () => {
  const paused: CuttingGroup = { ...working, version: 3, session: { ...working.session!, status: "Пауза", pause_started_at: new Date().toISOString() },
    downtime: { id: "down-1", reason: "other", reason_name: "Другое", comment: "Настройка", started_at: new Date().toISOString() } };
  const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(json({ group: paused, outputs: [] })).mockResolvedValueOnce(json({ group: working, outputs: [] }));
  render(<CuttingGroupCard group={working} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Простой…" }));
  fireEvent.change(screen.getByLabelText("Причина"), { target: { value: "other" } });
  expect(screen.getByRole("button", { name: "Начать простой" })).toBeDisabled();
  expect(screen.getByText("Для «Другое» напишите комментарий")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Комментарий"), { target: { value: "Настройка" } });
  fireEvent.click(screen.getByRole("button", { name: "Начать простой" }));
  const stop = await screen.findByRole("button", { name: "Закончить простой" });
  expect(stop).toHaveClass("primary");
  expect(screen.getByText(/^Простой · Другое · с \d\d:\d\d$/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Брак…" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Простой…" })).toBeNull();
  fireEvent.click(stop);
  await waitFor(() => expect(screen.getByRole("button", { name: "Брак…" })).toBeEnabled());
  expect(String(fetch.mock.calls[0][0])).toContain("/downtime/start");
  expect(String(fetch.mock.calls[1][0])).toContain("/downtime/stop");
});

it("blocks execution for partial views, another active session, and a different performer", () => {
  const { rerender } = render(<CuttingGroupCard group={{ ...group, partial_view: true }} readOnly={false} renderInstruction={() => null} />);
  expect(screen.queryByRole("button", { name: "Начать" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Простой…" })).toBeNull();
  rerender(<CuttingGroupCard group={group} activeSession={working.session} readOnly={false} renderInstruction={() => null} />);
  expect(screen.getByRole("button", { name: "Начать" })).toBeDisabled();
  expect(screen.getByText("Сначала сдайте начатую работу")).toBeInTheDocument();
  rerender(<CuttingGroupCard group={working} performerId="someone-else" readOnly={false} renderInstruction={() => null} />);
  expect(screen.getByText("Группу ведёт другой сотрудник")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Брак…" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Простой…" })).toBeNull();
});

it("produces 17 label rows per KB in member order, preserving serial presentation and totals", () => {
  const labels = cuttingLabels({ ...group, rows: [...group.rows].reverse() }, ranges);
  expect(labels).toHaveLength(17 * 4);
  expect(labels[0].text).toBe("FRX.708К.120900/AA.1");
  expect(labels[14].text).toBe("FRX.708К.120900/AA.15");
  expect(labels[15]).toMatchObject({ text: "Разъём А", quantity: 15 });
  expect(labels[16]).toMatchObject({ text: "Разъём В", quantity: 15 });
  expect(labels[17].item).toBe("КБ2");
  expect(cuttingLabelsTitle(labels).replaceAll("\u00a0", " ")).toBe("Этикетки: 68 видов, 180 шт.");
  const page = cuttingLabelsPage(group, labels);
  expect(page.subtitle).toBe(`708К. · РЗ-0001 · ${cuttingLabelsTitle(labels)}`);
  expect(buildPrintDocumentHtml("Этикетки группы", [page])).toContain("FRX.708К.120900/AA.1");
  const withPadding = { ...group, rows: [{ ...group.rows[0], labels: [{ text: "КБ-{№:3}", qty: 2 }] }] };
  expect(cuttingLabels(withPadding, ranges)[0]).toMatchObject({ text: "КБ-001", quantity: 2 });
});

it("refuses missing or inconsistent serials and excludes split members", () => {
  expect(() => cuttingLabels(group, {})).toThrow("Нет номеров изделий");
  expect(() => cuttingLabels(group, { ...ranges, "member-0": { first: 2, last: 4 } })).toThrow("Нет номеров изделий");
  expect(cuttingRows({ ...group, rows: [{ ...group.rows[0], membership_state: "split" }] })).toHaveLength(0);
});

it("loads the combined labels on demand and keeps the complete paper list separate", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ serial: { first: 1, last: 15 } }));
  render(<CuttingGroupCard group={group} readOnly={false} renderInstruction={() => null} />);
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Этикетки группы" }));
  expect(await screen.findByText("Этикетки: 68 видов, 180 шт.")).toBeTruthy();
  expect(fetch).toHaveBeenCalledTimes(4);
  fireEvent.click(screen.getByRole("button", { name: "Список / PDF" }));
  expect(openPrintDocument).toHaveBeenCalledTimes(1);
  const pages = vi.mocked(openPrintDocument).mock.calls[0][1];
  expect(pages[0].blocks[0]).toHaveProperty("table.rows.length", 68);
});

it("blocks printing when one KB cannot load and respects a partial read-only view", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ detail: "Нет доступа" }, 403));
  render(<CuttingGroupCard group={{ ...group, partial_view: true }} readOnly renderInstruction={() => null} />);
  expect(screen.queryByRole("button", { name: "Начать" })).toBeNull();
  expect(screen.getByText(/только назначенные вам КБ/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Этикетки группы" }));
  expect(await screen.findByRole("alert")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Печатать все" })).toBeDisabled();
});

it("uses real groups instead of duplicate child cards in MyQueue and counts a group once", async () => {
  const principal: Principal = {
    user: { id: "operator", name: "Монтажник", email: "fitter@example.test", department: "Производство" },
    roles: [], permissions: { myops: "edit" },
  };
  const duplicates = group.rows.map((row): ProductionTask => ({
    id: row.task_id, number: row.task_number, version: 1, created_at: "2026-11-17", project: row.project,
    item: row.item, name: row.name, quantity: 15, fulfillment_request_id: null, deadline: null, status: "Запущено", launched_by: "Мастер",
    planned_start: row.planned_start, planned_finish: row.planned_finish, assigned: 1,
    operations: [{ id: row.operation_id, position: 1, code: "PF", stage: "Заготовки", description: "", seconds_per_unit: "1", setup_seconds: "0", norm_seconds: 15,
      operator_ids: ["operator"], planned_start: row.planned_start, planned_finish: row.planned_finish, assigned_by: "Мастер" }],
  }));
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = String(input);
    if (url === "/api/production/my") return json({ tasks: duplicates, cutting_groups: [group] });
    if (url === "/api/production/my/execution") return json({ session: null, boxes: [] });
    throw new Error(`Unexpected request: ${url}`);
  });
  const { container } = render(<ProductionPage principal={principal} mine />);
  await screen.findByRole("region", { name: "Резка · 708К. · ПФ 1 Заготовки · 4 КБ" });
  expect(container.querySelectorAll(".cutting-group")).toHaveLength(1);
  expect(container.querySelector(".page-count")?.textContent).toBe("к выполнению: 1");
  expect(screen.queryByText(/Резка списком/)).toBeNull();
  expect(screen.queryByText(/Операции вам пока не назначены/)).toBeNull();
});

it("«&operation=» of a group's member opens that group's card; the group already in «Сейчас» gets no second one", async () => {
  const principal: Principal = { user: { id: "operator", name: "Монтажник", email: "fitter@example.test", department: "Производство" }, roles: [], permissions: { myops: "edit" } };
  const later = { ...group, id: "later-group", number: "РЗ-0002", project: "709К.", planned_start: "2099-01-01T08:00:00",
    rows: group.rows.map((row) => ({ ...row, id: `later-${row.id}`, task_id: `later-${row.task_id}`, operation_id: `later-${row.operation_id}` })) };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/production/my") return json({ tasks: [], cutting_groups: [group, later] });
    if (path.endsWith("/execution")) return json({ session: null, boxes: [] });
    return json({ items: [], units: [] });
  });
  window.history.replaceState({}, "", `/?section=myops&operation=${later.rows[0].operation_id}`);
  const first = render(<ProductionPage principal={principal} mine />);
  expect(await screen.findByRole("dialog", { name: /группа РЗ-0002/ })).toBeInTheDocument();
  expect(window.location.search).toBe("?section=myops");
  first.unmount();
  window.history.replaceState({}, "", `/?section=myops&operation=${group.rows[0].operation_id}`);
  render(<ProductionPage principal={principal} mine />);
  await waitFor(() => expect(window.location.search).toBe("?section=myops"));
  expect(screen.queryByRole("dialog")).toBeNull();
  window.history.replaceState({}, "", "/");
});

it("loads only the chosen group member instruction and machine actions, and keeps completed groups accessible", async () => {
  const principal: Principal = { user: { id: "operator", name: "Монтажник", email: "fitter@example.test", department: "Производство" }, roles: [], permissions: { myops: "edit" } };
  const finished = { ...group, id: "finished-group", number: "РЗ-0002", project: "709К.", kind: "cut" as const,
    rows: group.rows.map((row) => ({ ...row, labels: [], id: `finished-${row.id}`, task_id: `finished-${row.task_id}`, state: "done", good: "15" })) };
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/production/my") return json({ tasks: [], cutting_groups: [{ ...group, kind: "cut", rows: group.rows.map((row) => ({ ...row, labels: [] })) }, finished] });
    if (path.endsWith("/execution")) return json({ session: null, boxes: [] });
    if (path.endsWith("/etk")) return json({ card: { id: "issued", revision: 1, document: { operations: [{ position: 1, title: "Нарезать кабель" }] } }, focus: { position: 1 } });
    if (path.endsWith("/machine-actions")) return json({ task_id: path.split("/")[5], operation_id: path.split("/")[7], actions: [] });
    return json({ items: [], units: [] });
  });
  const { container } = render(<ProductionPage principal={principal} mine />);
  await screen.findByText("Выполнено · 1");
  // Редизайн 10.12: невыполненная группа — в полосе «Сейчас», выполненная — строкой «Выполнено».
  expect(container.querySelectorAll(".cutting-strip, .mo-row")).toHaveLength(2);
  expect(container.querySelector(".page-count")).toHaveTextContent("к выполнению: 1");
  expect(container.querySelector(".mo-finished")).not.toHaveAttribute("open");
  expect(fetch.mock.calls.some(([path]) => String(path).includes("/etk"))).toBe(false);
  fireEvent.click(within(screen.getByRole("region", { name: "Резка кабеля · 708К. · 4 КБ" })).getByRole("button", { name: "Инструкция" }));
  await screen.findByRole("heading", { name: /Нарезать кабель/ });
  expect(fetch.mock.calls.filter(([path]) => String(path).endsWith("/machine-actions")).map(([path]) => String(path)))
    .toEqual(["/api/production/my/tasks/task-0/operations/op-0/etk/machine-actions"]);
  const dialog = screen.getByRole("dialog", { name: "Инструкция группы резки" });
  fireEvent.change(within(dialog).getByRole("combobox"), { target: { value: "member-2" } });
  await waitFor(() => expect(fetch.mock.calls.filter(([path]) => String(path).endsWith("/machine-actions")).map(([path]) => String(path)))
    .toEqual(["/api/production/my/tasks/task-0/operations/op-0/etk/machine-actions", "/api/production/my/tasks/task-2/operations/op-2/etk/machine-actions"]));
  fireEvent.keyDown(dialog, { key: "Escape" });
  fireEvent.click(screen.getByText("Выполнено · 1"));
  expect(container.querySelector(".mo-finished")).toHaveAttribute("open");
  fireEvent.click(within(container.querySelector(".mo-finished") as HTMLElement).getByRole("button", { name: /^Резка кабеля · группа РЗ-0002/ }));
  expect(await screen.findByRole("region", { name: "Резка кабеля · 709К. · 4 КБ" })).toBeInTheDocument();
});

it("shows «Обновить из ЭТК» only for a stale open group and re-pins it", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ group: { ...group, version: 5 } }));
  const stale = { ...group, etk_stale: true };
  const { unmount } = render(<CuttingGroupCard group={group} readOnly={false} canRefreshEtk renderInstruction={() => null} />);
  expect(screen.queryByRole("button", { name: "Обновить из ЭТК" })).toBeNull();
  unmount();
  const second = render(<CuttingGroupCard group={stale} readOnly={false} renderInstruction={() => null} />);
  expect(screen.queryByRole("button", { name: "Обновить из ЭТК" })).toBeNull();
  second.unmount();
  render(<CuttingGroupCard group={stale} readOnly={false} canRefreshEtk renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Обновить из ЭТК" }));
  await waitFor(() => expect(screen.queryByRole("button", { name: "Обновить из ЭТК" })).toBeNull());
  expect(String(fetch.mock.calls[0][0])).toContain("/cutting-groups/group-1/refresh-etk");
  expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toEqual({ version: 1 });
});

it("shows label progress failures inside the group instruction", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ detail: "Прогресс печати недоступен" }, 503));
  render(<CuttingGroupCard group={{ ...group, kind: "labels" }} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Подробно" }));
  expect(await within(screen.getByRole("dialog", { name: "Подробно по КБ" })).findByRole("alert"))
    .toHaveTextContent("Прогресс печати недоступен");
});

it("cut group: «Резка кабеля» with КБ, length and pieces only, no label block", () => {
  render(<CuttingGroupCard group={{ ...group, kind: "cut", kind_name: "Резка кабеля", rows: plain(group.rows) }} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Инструкция" }));
  expect(screen.getByRole("heading", { name: "Резка кабеля · 708К. · 4 КБ" })).toBeTruthy();
  expect(screen.getAllByRole("columnheader").map((cell) => cell.textContent?.trim())).toEqual(["КБ", "Длина, мм", "Шт.", "Осталось, шт", "Готово, шт", ""]);
  expect(screen.queryByRole("button", { name: "Этикетки группы" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Печатать оставшиеся" })).toBeNull();
});

it("labels group: printed / remaining per КБ and «Печатать оставшиеся» follows label pieces left", async () => {
  const answer = (remaining: number, labels = remaining * 3) => ({ rows: group.rows.map((row, index) => ({ task_id: row.task_id,
    task_number: row.task_number, item: row.item, quantity: 15, printed: 15 - remaining, remaining: index === 0 ? remaining : 0,
    remaining_labels: index === 0 ? labels : 0 })), printed: 0, remaining, remaining_labels: labels });
  const fetch = vi.spyOn(globalThis, "fetch").mockResolvedValue(json(answer(5)));
  const { unmount } = render(<CuttingGroupCard group={{ ...group, kind: "labels" }} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Подробно" }));
  expect(screen.getByRole("heading", { name: "Печать этикеток · 708К. · 4 КБ" })).toBeTruthy();
  await waitFor(() => expect(screen.getByRole("button", { name: "Печатать оставшиеся" })).toBeEnabled());
  expect(String(fetch.mock.calls[0][0])).toBe("/api/production/marking/progress?group_id=group-1");
  expect(within(screen.getByRole("dialog", { name: "Подробно по КБ" })).getAllByRole("columnheader").map((cell) => cell.textContent?.trim()))
    .toEqual(["КБ", "Этикеток, шт", "Напечатано, шт", "Осталось, шт", "Изделий без этикеток"]);
  expect(screen.queryByText("Длина, мм")).toBeNull();
  unmount();
  fetch.mockResolvedValue(json(answer(0)));
  const second = render(<CuttingGroupCard group={{ ...group, kind: "labels" }} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Подробно" }));
  await waitFor(() => expect(within(screen.getByRole("dialog", { name: "Подробно по КБ" })).getAllByText("0")).toHaveLength(8));
  expect(screen.getByRole("button", { name: "Печатать оставшиеся" })).toBeDisabled();
  second.unmount();
  // Every item's numbered labels printed, fixed ones left: no item remains, the button stays enabled.
  fetch.mockResolvedValue(json(answer(0, 30)));
  render(<CuttingGroupCard group={{ ...group, kind: "labels" }} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Подробно" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Печатать оставшиеся" })).toBeEnabled());
});

it("tubes group: material, length and pieces, one value per column", () => {
  const rows = plain(group.rows).map((row, index) => ({ ...row, tubes: [
    { material: "ТУТ 2:1 Ø3", length_mm: 35, quantity: 30 + index }, { material: "ТУТ 2:1 Ø3", length_mm: 55, quantity: 15 }] }));
  render(<CuttingGroupCard group={{ ...group, kind: "tubes", rows }} readOnly={false} renderInstruction={() => null} />);
  // Редизайн 17.12: на полосе — только работа; трубки итогом по материалу × длине — за «Материалы», КБ — за «Подробно».
  expect(screen.queryByRole("region", { name: "Трубки группы, итого" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Материалы" }));
  const face = within(screen.getByRole("dialog", { name: "Материалы группы" })).getByRole("region", { name: "Трубки группы, итого" });
  expect(within(face).getAllByRole("columnheader").map((cell) => cell.textContent?.trim())).toEqual(["Материал", "Длина, мм", "План, шт"]);
  expect(within(face).getAllByRole("row").slice(1).map((row) => within(row).getAllByRole("cell").map((cell) => cell.textContent)))
    .toEqual([["ТУТ 2:1 Ø3", "35", "126"], ["ТУТ 2:1 Ø3", "55", "60"]]);
  expect(screen.queryByText(/По проектам/)).toBeNull();
  fireEvent.keyDown(screen.getByRole("dialog", { name: "Материалы группы" }), { key: "Escape" });
  expect(facts()).toEqual(["60\u00a0шт", "0 из 4"]);
  fireEvent.click(screen.getByRole("button", { name: "Подробно" }));
  expect(screen.getByRole("heading", { name: "Резка трубок · 708К. · 4 КБ" })).toBeTruthy();
  const dialog = screen.getByRole("dialog", { name: "Подробно по КБ" });
  expect(within(dialog).getAllByRole("columnheader").map((cell) => cell.textContent?.trim())).toEqual(["КБ", "Материал", "Длина, мм", "Шт."]);
  expect(within(dialog).getAllByRole("row")).toHaveLength(9);
});

it("old mixed group (no kind) keeps the wide table and the label block", () => {
  render(<CuttingGroupCard group={group} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Инструкция" }));
  expect(screen.getByRole("heading", { name: "Резка · 708К. · ПФ 1 Заготовки · 4 КБ" })).toBeTruthy();
  expect(screen.getByText("Длина реза, мм")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Этикетки группы" })).toBeTruthy();
});

it("«Готово» on a KB row posts a one-row group submit; the input is locked until the group is started", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) =>
    String(input).includes("/machines/runs/") ? json({ runs: [] }) : json({ group: working, outputs: [] }));
  const cut = { ...group, kind: "cut" as const, rows: plain(group.rows) };
  const { rerender } = render(<CuttingGroupCard group={cut} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Инструкция" }));
  expect(screen.getByLabelText("Сколько готово КБ2")).toBeDisabled();
  expect(screen.getByRole("button", { name: "Готово КБ2" })).toBeDisabled();
  rerender(<CuttingGroupCard group={{ ...cut, session: working.session }} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Инструкция" }));
  expect(screen.getByLabelText("Сколько готово КБ2")).toHaveValue("15");
  fireEvent.change(screen.getByLabelText("Сколько готово КБ2"), { target: { value: "6" } });
  await waitFor(() => expect(screen.getByRole("button", { name: "Готово КБ2" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Готово КБ2" }));
  await waitFor(() => expect(fetch.mock.calls.some(([input]) => String(input).includes("/submit"))).toBe(true));
  const call = fetch.mock.calls.find(([input]) => String(input).includes("/submit"))!;
  const body = JSON.parse(String((call[1] as RequestInit).body));
  expect(body.rows).toHaveLength(1);
  expect(body.rows[0]).toMatchObject({ member_id: "member-1", good_quantity: "6", defect_quantity: "0" });
});

it("row «Готово» takes whole pieces only", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ runs: [] }));
  const cut = { ...group, kind: "cut" as const, rows: plain(group.rows), session: working.session };
  render(<CuttingGroupCard group={cut} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Инструкция" }));
  const input = screen.getByLabelText("Сколько готово КБ2");
  await waitFor(() => expect(screen.getByRole("button", { name: "Готово КБ2" })).toBeEnabled());
  fireEvent.change(input, { target: { value: "2.5" } });
  expect(screen.getByRole("button", { name: "Готово КБ2" })).toBeDisabled();
  // MYOPS-11: «11,5» остаётся как набрано (не 115), «Готово» серая, причина словами.
  fireEvent.change(input, { target: { value: "11,5" } });
  expect(input).toHaveValue("11,5");
  expect(input).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByRole("button", { name: "Готово КБ2" })).toBeDisabled();
  expect(screen.getByText("«Готово» — целое число штук от 1 до остатка КБ: КБ2")).toBeInTheDocument();
  fireEvent.change(input, { target: { value: "3" } });
  expect(screen.getByRole("button", { name: "Готово КБ2" })).toBeEnabled();
});

it("row «Готово» says why it waits: not started, on downtime, or run by another operator", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ runs: [] }));
  const cut = { ...group, kind: "cut" as const, rows: plain(group.rows) };
  const hint = () => screen.getByRole("button", { name: "Готово КБ2" }).getAttribute("title");
  const { rerender } = render(<CuttingGroupCard group={cut} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Инструкция" }));
  expect(hint()).toBe("Сначала нажмите «Начать»");
  const paused = { ...working.session!, status: "Пауза", pause_started_at: new Date().toISOString() };
  rerender(<CuttingGroupCard group={{ ...cut, session: paused }} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Инструкция" }));
  expect(hint()).toBe("Сначала закончите простой");
  const other = { ...working.session!, operator_id: "someone", operator_name: "Петров" };
  rerender(<CuttingGroupCard group={{ ...cut, session: other }} readOnly={false} performerId="operator" renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Инструкция" }));
  expect(hint()).toBe("Группу ведёт Петров");
  // The viewer runs the session but sees only part of the group: not «Начать» — it is submitted on the full card.
  rerender(<CuttingGroupCard group={{ ...cut, session: working.session, partial_view: true }} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Инструкция" }));
  expect(hint()).toBe("Видна не вся группа — сдают на полной карточке группы");
  rerender(<CuttingGroupCard group={{ ...cut, session: working.session }} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Инструкция" }));
  await waitFor(() => expect(hint()).toBeNull());
});

it("«Готово» waits for the ОБ.019 count; unavailable — said and enabled; after a hand-in the count is read again", async () => {
  let answer: () => Promise<Response> = () => new Promise(() => {});
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => String(input).includes("/machines/runs/cutting/")
    ? answer() : json({ group: working, outputs: [] }));
  const cut = { ...working, kind: "cut" as const, rows: plain(group.rows) };
  const { rerender, unmount } = render(<CuttingGroupCard group={cut} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Готово…" }));
  expect(screen.getByText("Читается счётчик станка…")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Готово КБ1" })).toBeDisabled();
  unmount();
  answer = async () => json({ detail: "Нет связи" }, 503);
  render(<CuttingGroupCard group={cut} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Готово…" }));
  expect(await screen.findByText(/Счётчик станка недоступен/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Готово КБ1" })).toBeEnabled();
  expect(screen.getByLabelText("Сколько готово КБ1")).toHaveValue("15");
  cleanup();
  // Two КБ of 700 мм: a run of 20 fills 15 and 5; КБ1 handed in → the server offers what is left, read again.
  const same = { ...cut, rows: cut.rows.map((row, index) => ({ ...row, blank_quantity: "15", cables_per_assembly: "1", cut_length_mm: index === 1 ? 700 : row.cut_length_mm })) };
  const run = (count: number) => json({ runs: [{ run_id: "w1", inventory: "ОБ.019", length_mm: "700", count, runs: 1, unknown: false,
    closed_at: "2026-11-19T10:05:00+03:00", closed_by: "Слава" }] });
  answer = async () => run(20);
  const view = render(<CuttingGroupCard group={same} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Готово…" }));
  await waitFor(() => expect(screen.getByLabelText("Сколько готово КБ2")).toHaveValue("5"));
  expect(screen.getByLabelText("Сколько готово КБ1")).toHaveValue("15");
  answer = async () => run(5);
  const handed = { ...same, version: same.version + 1, rows: same.rows.map((row, index) => index === 0 ? { ...row, good: "15", state: "done" as const } : row) };
  view.rerender(<CuttingGroupCard group={handed} readOnly={false} renderInstruction={() => null} />);
  await waitFor(() => expect(screen.getByText(/Счётчик ОБ.019: 5 шт провода 700 мм/)).toBeInTheDocument());
  expect(screen.queryByText(/Счётчик ОБ.019: 20 шт/)).toBeNull();
  expect(screen.getByLabelText("Сколько готово КБ2")).toHaveValue("5");
  expect(fetch.mock.calls.filter(([input]) => String(input).includes("/machines/runs/cutting/")).length).toBeGreaterThanOrEqual(4);
  void rerender;
});

it("a hung ОБ.019 count unlocks «Готово» after 10 s with the «недоступен» line", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => String(input).includes("/machines/runs/cutting/")
      ? new Promise<Response>(() => {}) : json({ group: working, outputs: [] }));
    const cut = { ...working, kind: "cut" as const, rows: plain(group.rows) };
    render(<CuttingGroupCard group={cut} readOnly={false} renderInstruction={() => null} />);
    fireEvent.click(screen.getByRole("button", { name: "Готово…" }));
    expect(screen.getByRole("button", { name: "Готово КБ1" })).toBeDisabled();
    await act(async () => { vi.advanceTimersByTime(10_000); });
    expect(screen.getByText(/Счётчик станка недоступен/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Готово КБ1" })).toBeEnabled();
  } finally {
    vi.useRealTimers();
  }
});

it("shows the group norm to the master only", () => {
  const { rerender } = render(<CuttingGroupCard group={group} readOnly={false} renderInstruction={() => null} />);
  expect(screen.queryByText(/норма \d/)).toBeNull();
  rerender(<CuttingGroupCard group={group} readOnly={false} master renderInstruction={() => null} />);
  expect(screen.getByText(/норма 240 мин/)).toBeTruthy();
});


it("labels group: «Отметить напечатанные вне ERP» opens its window and a mark reloads «Напечатано / Осталось»", async () => {
  const progress = (printed: number) => ({ rows: group.rows.map((row) => ({ task_id: row.task_id, task_number: row.task_number,
    item: row.item, quantity: 15, printed, remaining: 15 - printed, remaining_labels: (15 - printed) * 3, total_labels: 45, printed_labels: printed * 3 })),
    printed: printed * 4, remaining: (15 - printed) * 4, remaining_labels: (15 - printed) * 12 });
  let marked = false;
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    if (url.startsWith("/api/production/marking/progress")) return json(progress(marked ? 1 : 0));
    if (url.startsWith("/api/production/marking/outside?")) return json({ rows: [] });
    const body = JSON.parse(String(init?.body));
    if (!body.dry_run) marked = true;
    return json({ dry_run: body.dry_run, added: 4, rows: group.rows.map((row) => ({ task_id: row.task_id, item: row.item,
      task_number: row.task_number, serial: 1, text: `FRX.${row.item}.1`, quantity: 1, state: "new" })) });
  });
  render(<CuttingGroupCard group={{ ...group, kind: "labels" }} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Подробно" }));
  await waitFor(() => expect(within(screen.getByRole("dialog", { name: "Подробно по КБ" })).getAllByText("0")).toHaveLength(4));
  fireEvent.keyDown(screen.getByRole("dialog", { name: "Подробно по КБ" }), { key: "Escape" });
  // MYOPS-12: на полосе одна главная; «Отметить напечатанные вне ERP» — в окне «Этикетки группы».
  expect(screen.queryByRole("button", { name: "Отметить напечатанные вне ERP" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Этикетки группы" }));
  fireEvent.click(within(screen.getByRole("dialog", { name: "Этикетки группы" })).getByRole("button", { name: "Отметить напечатанные вне ERP" }));
  const dialog = screen.getByRole("dialog", { name: "Отметить напечатанные вне ERP" });
  fireEvent.click(await within(dialog).findByRole("button", { name: /^Отметить 4\sэтикетки$/ }));
  await waitFor(() => expect(fetch.mock.calls.filter(([url]) => String(url).startsWith("/api/production/marking/progress"))).toHaveLength(2));
  fireEvent.keyDown(dialog, { key: "Escape" });
  // Face counters follow the reload: 4 КБ × 45 label pieces, 3 of each КБ marked printed.
  expect(facts()).toEqual(["168\u00a0шт", "12 из 180", "0 из 4"]);
  fireEvent.click(screen.getByRole("button", { name: "Подробно" }));
  await waitFor(() => expect(within(screen.getByRole("dialog", { name: "Подробно по КБ" })).getAllByText("14")).toHaveLength(4));
  expect(fetch.mock.calls.filter(([url]) => String(url).startsWith("/api/production/marking/progress"))).toHaveLength(2);
});

it("«Отметить напечатанные вне ERP» needs the print right; «Печатать оставшиеся» stays", async () => {
  const { setRightsPrincipal } = await import("./rights");
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ rows: [], printed: 0, remaining: 0, remaining_labels: 0 }));
  setRightsPrincipal({ user: { id: "operator" }, roles: [], permissions: { myops: "edit", print: "view" } } as unknown as Principal);
  try {
    render(<CuttingGroupCard group={{ ...group, kind: "labels" }} readOnly={false} renderInstruction={() => null} />);
    expect(screen.getByRole("button", { name: "Печатать оставшиеся" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Отметить напечатанные вне ERP" })).toBeNull();
  } finally {
    setRightsPrincipal(null);
  }
});

it("read-only labels group has no «Отметить напечатанные вне ERP»", () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ rows: [], printed: 0, remaining: 0, remaining_labels: 0 }));
  render(<CuttingGroupCard group={{ ...group, kind: "labels" }} readOnly renderInstruction={() => null} />);
  expect(screen.queryByRole("button", { name: "Отметить напечатанные вне ERP" })).toBeNull();
});

it("labels face: counters over the shown КБ, split by project only when КБ of several projects are shown", async () => {
  const rows = group.rows.map((row, index) => ({ ...row, project: index < 3 ? "708К." : "709К.", state: index === 0 ? "done" as const : row.state }));
  const answer = { rows: rows.map((row, index) => ({ task_id: row.task_id, task_number: row.task_number, item: row.item, quantity: 15,
    printed: 0, remaining: 15, remaining_labels: 45 - index * 5, total_labels: 45, printed_labels: index * 5 })), printed: 0, remaining: 60, remaining_labels: 150 };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json(answer));
  const counters = () => facts().slice(0, 2);
  const { unmount } = render(<CuttingGroupCard group={{ ...group, kind: "labels", rows }} readOnly={false} renderInstruction={() => null} />);
  await waitFor(() => expect(counters()).toEqual(["150\u00a0шт", "30 из 180"]));
  expect(facts()[2]).toBe("1 из 4");
  expect(screen.getByText(/Осталось по проектам/).textContent?.replaceAll("\u00a0", " ")).toBe("Осталось по проектам: 708К.: 120 шт; 709К.: 30 шт");
  unmount();
  // Partial view of the first two КБ: no other КБ leaks into the counters, one project — no hint.
  render(<CuttingGroupCard group={{ ...group, kind: "labels", partial_view: true, rows: rows.slice(0, 2) }} readOnly={false} renderInstruction={() => null} />);
  await waitFor(() => expect(counters()).toEqual(["85\u00a0шт", "5 из 90"]));
  expect(screen.queryByText(/Осталось по проектам/)).toBeNull();
});

it("tubes face: two projects get the allocation hint; a КБ without tubes is named", () => {
  const rows = plain(group.rows).map((row, index) => ({ ...row, project: index < 2 ? "708К." : "709К.",
    tubes: index === 3 ? [] : [{ material: "ТУТ 2:1 Ø3", length_mm: "15", quantity: index < 2 ? 20 + index * 10 : 30 }] }));
  render(<CuttingGroupCard group={{ ...group, kind: "tubes", rows }} readOnly={false} renderInstruction={() => null} />);
  expect(screen.getByText("Нет трубок в ЭТК: КБ4")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Материалы" }));
  expect(screen.getByText(/^По проектам/).textContent?.replaceAll("\u00a0", " ")).toBe("По проектам: 708К.: 50 шт; 709К.: 30 шт");
  expect(within(screen.getByRole("dialog", { name: "Материалы группы" })).getByText("Нет трубок в ЭТК: КБ4")).toBeInTheDocument();
});

it("a started group's «Готово…» table keeps the typed quantity through the automatic queue refresh (OP-1/OP-2)", async () => {
  const refresh = captureQueueRefresh();
  const principal: Principal = { user: { id: "operator", name: "Монтажник", email: "fitter@example.test", department: "Производство" }, roles: [], permissions: { myops: "edit" } };
  const started = { ...working, kind: "cut" as const, rows: plain(group.rows) };
  let loads = 0;
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/production/my") { loads += 1; return json({ tasks: [], cutting_groups: [started] }); }
    if (path.endsWith("/execution")) return json({ session: { ...started.session, task_id: "task-0", operation_id: "op-0" }, boxes: [] });
    if (path.includes("/machines/runs/")) return json({ runs: [] });
    return json({ items: [], units: [] });
  });
  render(<ProductionPage principal={principal} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "Готово…" }));
  const dialog = screen.getByRole("dialog", { name: "Готово по КБ" });
  const qty = within(dialog).getByLabelText("Сколько готово КБ2");
  fireEvent.change(qty, { target: { value: "6" } });
  const before = loads;
  refresh();
  await waitFor(() => expect(loads).toBeGreaterThan(before));
  await waitFor(() => expect(fetch.mock.calls.filter(([input]) => String(input).endsWith("/execution")).length).toBeGreaterThan(before));
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(screen.getByRole("dialog", { name: "Готово по КБ" })).toBeInTheDocument();
  expect(screen.getByLabelText("Сколько готово КБ2")).toBe(qty);
  expect(qty).toHaveValue("6");
});

it("MYOPS-06: the card handed to another group drops the open «Готово по КБ»; a handed-in group closes it", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => String(input).includes("/machines/runs/") ? json({ runs: [] })
    : json({ group: { ...cut1, version: 3, rows: cut1.rows.map((row) => ({ ...row, good: "15", state: "done" })) }, outputs: [] }));
  const cut1 = { ...working, kind: "cut" as const, rows: plain(group.rows).slice(0, 1) };
  const { rerender } = render(<CuttingGroupCard group={cut1} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Готово…" }));
  expect(screen.getByRole("dialog", { name: "Готово по КБ" })).toBeInTheDocument();
  // Another group in the same strip (ProductionQueue renders the card without a key).
  rerender(<CuttingGroupCard group={{ ...group, id: "group-2", number: "РЗ-0003", kind: "tubes", rows: plain(group.rows) }} readOnly={false} renderInstruction={() => null} />);
  expect(screen.queryByRole("dialog", { name: "Готово по КБ" })).toBeNull();
  expect(screen.getByRole("button", { name: "Начать" })).toHaveClass("primary");
  // Back to the started group: «Готово» of its last КБ closes the window (nothing left to hand in).
  rerender(<CuttingGroupCard group={cut1} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Готово…" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Готово КБ1" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Готово КБ1" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Готово по КБ" })).toBeNull());
});

it("MYOPS-07: a group hand-in shows «Подпишите коробку» for each new box; a double tap hands in once; the queue reloads after", async () => {
  const outputs = [
    { member_id: "member-0", output_id: "o1", box_id: "b1", box_number: "К-000141", box_code: "716К.1·КБ1·17.12·Б07·1", quantity: "12", item: "КБ1", operation_position: 1, closed_at: null },
    { member_id: "member-1", output_id: "o2", box_id: "b2", box_number: "К-000142", box_code: "716К.1·КБ2·17.12·Б07·1", quantity: "15", item: "КБ2", operation_position: 1, closed_at: null },
  ];
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => String(input).includes("/machines/runs/") ? json({ runs: [] })
    : json({ group: { ...working, version: 3 }, outputs }));
  const reloads: string[] = [];
  const mutate = async (_key: string, action: () => Promise<unknown>) => { await action(); reloads.push("reload"); };
  render(<CuttingGroupCard group={{ ...working, kind: "tubes", rows: plain(group.rows).slice(0, 2) }} readOnly={false} mutate={mutate} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Сдать…" }));
  const hand = screen.getByRole("button", { name: "Сдать группу" });
  fireEvent.click(hand);
  fireEvent.click(hand);
  expect(await screen.findByText("716К.1·КБ1·17.12·Б07·1", { normalizer: (text) => text })).toBeInTheDocument();
  expect(fetch.mock.calls.filter(([input]) => String(input).includes("/submit"))).toHaveLength(1);
  expect(screen.getByRole("dialog", { name: "Подпишите коробку" })).toHaveTextContent("12 шт");
  expect(screen.getByRole("button", { name: "Печать этикетки" })).toBeEnabled();
  expect(reloads).toEqual([]);
  fireEvent.click(screen.getByRole("button", { name: "Готово" }));
  expect(await screen.findByText(/716К\.1·КБ2/)).toBeInTheDocument();
  expect(reloads).toEqual([]);
  fireEvent.click(screen.getByRole("button", { name: "Готово" }));
  await waitFor(() => expect(reloads).toEqual(["reload"]));
  expect(screen.queryByRole("dialog", { name: "Подпишите коробку" })).toBeNull();
});

it("MYOPS-11: «Сдать группу» keeps «11,5» as typed, refuses it with a reason and sends whole pieces only", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => String(input).includes("/machines/runs/") ? json({ runs: [] })
    : json({ group: working, outputs: [] }));
  render(<CuttingGroupCard group={{ ...working, kind: "tubes", rows: plain(group.rows).slice(0, 1) }} readOnly={false} renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Сдать…" }));
  const dialog = screen.getByRole("dialog", { name: "Сдать группу резки" });
  expect(within(dialog).getByText("Годные, шт")).toBeInTheDocument();
  expect(within(dialog).getByText("Брак, шт")).toBeInTheDocument();
  const good = within(dialog).getByLabelText("Годные КБ1");
  fireEvent.change(good, { target: { value: "11,5" } });
  expect(good).toHaveValue("11,5");
  expect(good).toHaveAttribute("aria-invalid", "true");
  expect(within(dialog).getByRole("button", { name: "Сдать группу" })).toBeDisabled();
  expect(within(dialog).getByRole("status")).toHaveTextContent("КБ1: годные — целое число штук");
  fireEvent.change(good, { target: { value: "16" } });
  expect(within(dialog).getByRole("status")).toHaveTextContent("КБ1: больше остатка (15 шт)");
  fireEvent.change(good, { target: { value: "11,0" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Сдать группу" }));
  await waitFor(() => expect(fetch.mock.calls.some(([input]) => String(input).includes("/submit"))).toBe(true));
  const call = fetch.mock.calls.find(([input]) => String(input).includes("/submit"))!;
  expect(JSON.parse(String((call[1] as RequestInit).body)).rows[0]).toMatchObject({ good_quantity: "11", defect_quantity: "0" });
});

it("MYOPS-14: «Простой…» before «Начать» posts the group downtime; an open one turns the strip into «Закончить простой»", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ group: { ...group, version: 2 }, outputs: [] }));
  const { rerender } = render(<CuttingGroupCard group={group} readOnly={false} performerId="operator" renderInstruction={() => null} />);
  fireEvent.click(screen.getByRole("button", { name: "Простой…" }));
  fireEvent.click(within(screen.getByRole("dialog", { name: "Простой группы резки" })).getByRole("button", { name: "Начать простой" }));
  await waitFor(() => expect(openDowntimes.refresh).toBe(1));
  expect(String(fetch.mock.calls[0][0])).toContain("/cutting-groups/group-1/downtime/start");
  expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toEqual({ version: 1, reason: "no_material", comment: "" });
  // The open downtime comes from the shop's open downtimes (the group has no session yet).
  openDowntimes.items = [{ id: "d1", task_id: "task-1", operation_id: "op-1", operator_id: "operator", reason: "no_material",
    reason_name: "Нет материала", comment: "", started_at: "2026-12-17T12:20:00+03:00", open: true }];
  rerender(<CuttingGroupCard group={{ ...group, version: 2 }} readOnly={false} performerId="operator" renderInstruction={() => null} />);
  expect(await screen.findByText(/^Простой · Нет материала · с \d\d:\d\d$/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Закончить простой" })).toHaveClass("primary");
  expect(screen.getByRole("button", { name: "Начать" })).toHaveClass("secondary");
  expect(screen.queryByRole("button", { name: "Простой…" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Закончить простой" }));
  await waitFor(() => expect(fetch.mock.calls.some(([input]) => String(input).includes("/downtime/stop"))).toBe(true));
  expect(openDowntimes.refresh).toBe(2);
});
