import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ProductionPlanPage } from "./ProductionPlanPage";
import {
  MIN_VISIBLE_DAYS, MIN_VISIBLE_WEEKS, autoHiddenColumns, deadlineSpan, groupSheetRows, markText, orderStatuses, periodWords, projectColor, sheetDays,
  sheetMonths, sheetWeeks, startLabels, statusColumnWidth, todayScrollLeft, weekMarks,
} from "./PlanLoadSheet";
import type { Principal, ProductionPlanResult } from "./api";
import { forgetPersonalViews, setPersonalViewsUser } from "./personalViews";

const principal: Principal = {
  user: { id: "1", email: "master@example.test", name: "Мастер", department: "Производство" },
  roles: ["foreman"],
  access_level: "foreman",
  permissions: { production: "edit" },
};

const cell = (value: string, manual = false, auto = value) => ({ value, auto, manual });
const sheet = {
  comment: cell("ждём разъёмы"), status: cell("СТОП, В РАБОТЕ"), ready: cell("40"), in_plan: cell("да"),
  customer_supplied: cell("Ч/Т"), kit_checked: cell("нет"), kit_present: cell("нет"), zkp: cell("да"),
  kit_arrival: cell("2026-09-28"), tc_ready: cell("да"), test_sb: cell("да", true, "нет"), kit_picked: cell("нет"),
};

const plan: ProductionPlanResult = {
  today: "2026-09-22", calendar_from: "2026-09-15", calendar_to: "2026-11-21",
  shop_statuses: ["СТОП", "ПРВ КОМПЛ", "К ЗАПУСК", "В РАБОТЕ", "ОЖИД КОМПЛ", "ОЖИД ИНФ", "ОТК", "НА ОТГР", "ГОТОВО", "ОТГРУЖЕН"],
  supplied_values: ["НЕТ", "ДА", "Ч/Т"], arrival_values: ["Склад", "Ждем", "???"],
  blockers: ["СТОП", "ОЖИД ИНФ", "ОЖИД КОМПЛ"],
  stages: ["Новый", "В работе", "ОТК", "Принято складом", "Упаковано", "Отгружено"],
  review_values: ["не проверена", "проверена", "с погрешностями"],
  rows: [{
    project: "708К.4", customer: "Заказчик", opened_on: "2026-09-01",
    deadline: "2026-09-30", days_left: 8, work_days_left: 6, stage: "В работе", terminal: false, stage_manual: false,
    kits: [{ item_index: "КБ1", status: "В работе", manual: false, tc: true, kit: false, review: { value: "не проверена", text: "", who: "генератор", occurred_at: "2026-09-22T08:00:00+02:00" } }],
    supply: { total: 5, stock: 2, transit: 1, buying: 1, request: 1, customer_supplied: 1, customer_supplied_stock: 1, eta: "28.09.2026" },
    plan: { tasks: 1, assigned: 2, total: 3, start: "2026-09-22T09:00:00+02:00", finish: "2026-09-23T12:00:00+02:00" },
    blocker: { type: "СТОП", text: "Ждём разъёмы", since: "2026-09-22T09:00:00+02:00", who: "Мастер" },
    last: { occurred_at: "2026-09-22T09:00:00+02:00", who: "Мастер", text: "Ждём разъёмы" },
    events: [{ id: "e1", project: "708К.4", occurred_at: "2026-09-22T09:00:00+02:00", who: "Мастер", kind: "Блокер", blocker: "СТОП", text: "Ждём разъёмы", deadline: null, item_index: "", value: "" }],
    group: "hold", sheet,
    calendar: { work: ["2026-09-22", "2026-09-23"], starts: { "2026-09-22": 10 }, notes: { "2026-09-25": "П" } },
  }],
};

const stagePreview = (over: Record<string, unknown> = {}) => ({
  project: "70К.26.13", value: "Отгружено", kb: "", direction: "forward", reason_required: false, error: "", message: "",
  terminal: "", blocker: "", warnings: [], preview_token: "tok-plan",
  kbs: [{ kb: "КБ1", label: "КБ1", from: "Новый", to: "Отгружено", skipped: [], change: true, note: "", warnings: [] }],
  ...over,
});

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

// Переехавшие сюда «Загрузка в нормочасах» и «Норма и факт» ходят за своими данными: в старых тестах им отвечает 404,
// чтобы общий ответ `plan` не попадал в чужие разборщики.
const MOVED = ["/api/production/workload", "/api/production/norm-fact", "/api/production/machine-speed"];
function mockFetch(impl: (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) =>
    MOVED.some((path) => String(input).startsWith(path)) ? json({ detail: "нет данных" }, 404) : impl(input, init));
}

beforeEach(() => setPersonalViewsUser("1"));
/** Вкладка в адресе: блоки людей, станков, отчётов — не на «Плане» (критика 22.12, P4). */
const openTab = (tab: string) => window.history.replaceState({}, "", `/?section=prodplan&tab=${tab}`);
afterEach(() => { vi.restoreAllMocks(); forgetPersonalViews(); window.localStorage.removeItem("erp-zg-columns"); window.localStorage.removeItem("erp-zg-columns:user:1"); window.history.replaceState({}, "", "/"); });

function sheetRow(project: string) {
  return document.querySelector(`tr[data-project="${project}"]`) as HTMLTableRowElement;
}

it("reads the person's saved columns together with the plan: the sheet opens with them, without a wait of its own", async () => {
  let answerPlan!: () => void;
  const planAnswer = new Promise<void>((done) => { answerPlan = done; });
  const asked: string[] = [];
  mockFetch(async (input) => {
    const path = String(input);
    asked.push(path);
    if (path === "/api/auth/ui-settings") return json({ views: { "production-plan.load": { order: ["project", "deadline"], hidden: ["customer"], autoFit: false } } });
    if (path === "/api/production/calendar") return json({ holidays: [], absences: [], shift: {} });
    await planAnswer;
    return json(plan);
  });
  render(<ProductionPlanPage principal={principal} />);
  const block = screen.getByRole("region", { name: "Загрузка цеха" });
  const pageSkeleton = block.querySelector(".load-skeleton");
  expect(pageSkeleton).not.toBeNull();
  await waitFor(() => expect(asked).toContain("/api/auth/ui-settings"));
  await new Promise((done) => setTimeout(done, 20)); // the settings have answered, the plan has not
  expect(block.querySelector(".load-skeleton")).toBe(pageSkeleton);

  const headers = () => Array.from(block.querySelectorAll("th.zg-col-head")).map((head) => head.textContent);
  const first: (string | null)[][] = [];
  let ownWait = false;
  const watch = new MutationObserver(() => {
    const skeleton = block.querySelector(".load-skeleton");
    if (skeleton && skeleton !== pageSkeleton) ownWait = true;
    if (headers().length) first.push(headers());
  });
  watch.observe(block, { childList: true, subtree: true });
  answerPlan();
  await waitFor(() => expect(headers().length).toBeGreaterThan(0));
  watch.disconnect();
  expect(ownWait).toBe(false);
  expect(first[0].slice(0, 2)).toEqual(["Проект", "Дедлайн"]);
  expect(first[0]).not.toContain("Заказчик");
  expect(asked.filter((path) => path === "/api/auth/ui-settings")).toHaveLength(1);
});

it("shows the shop sheet «ЗАГРУЗ» columns in the sheet order", async () => {
  mockFetch(async (input) => String(input) === "/api/production/calendar" ? json({ holidays: [], absences: [], shift: {} }) : json(plan));
  render(<ProductionPlanPage principal={principal} />);

  expect(await screen.findByRole("heading", { name: "Производственный план" })).toBeInTheDocument();
  await screen.findByText("708К.4");
  const heads = Array.from(document.querySelectorAll(".zg-table thead th.zg-col-head")).map((item) => item.textContent);
  expect(heads).toEqual([
    "Проект", "Заказчик", "Статус", "Блокер", "Что решить", "Готовность, %", "Готовность к запуску", "В плане", "Давальческое", "Закуплено", "Приход комплектующих", "Комплект на складе", "Комплект проверен", "Техкарта выдана", "Комплект набран", "Тестовая сборка", "Дедлайн", "Рабочих дней до дедлайна", "Комментарий",
  ]);
  // Календарь: сегодня −7 … +60 дней; над днями — строка месяцев, в шапке дня — число и день недели.
  const days = Array.from(document.querySelectorAll(".zg-table thead th.zg-day-head")).map((item) => item.textContent);
  expect(days[0]).toBe("15вт");
  expect(days.length).toBe(68);
  expect(Array.from(document.querySelectorAll(".zg-month-head")).map((item) => [item.textContent, item.getAttribute("colspan")])).toEqual([
    ["сентябрь 2026", "16"], ["октябрь", "31"], ["ноябрь", "21"],
  ]);
  expect(screen.getByText("1", { selector: ".page-count" })).toBeInTheDocument();
  const row = sheetRow("708К.4");
  // Статус — тот же чип проекта, что в «Проектах»: этап со стрелкой меню; активный блокер — значком в своей колонке.
  expect(Array.from(row.querySelectorAll(".zg-col-status .status-chip")).map((item) => item.textContent)).toEqual(["В работе▾"]);
  expect(row.querySelector(".zg-col-blocker")?.textContent).toBe("■");
  expect(row.querySelector(".zg-col-status .proj-status-btn")).not.toBeNull();
  expect(row.querySelector(".zg-col-ready")?.textContent).toBe("40%");
  expect(row.querySelector<HTMLElement>(".zg-ready i")?.style.getPropertyValue("--zg-ready")).toBe("40%");
  expect(row.querySelector(".zg-col-kit_arrival")?.textContent).toBe("28.09");
  expect(row.querySelector(".zg-col-days_left")?.className).toContain("ok");
  expect(row.querySelector(".zg-col-days_left")?.textContent).toBe("6");
  expect(row.querySelector(".zg-col-deadline")?.textContent).toBe("30.09");
  expect(row.querySelector(".zg-col-deadline")?.getAttribute("title")).toBe("Дедлайн 30.09.2026 · рабочих дней до дедлайна: 6");
  expect(row.querySelector(".zg-col-test_sb")?.className).toContain("zg-manual");
  expect(screen.getByText("В работе · 1")).toBeInTheDocument();
  // Боковой панели нет: без доступа к «Проектам» проект открывается в «Ресурсном планировании».
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("writes the sheet header in full words (no abbreviations) and keeps the meaning in tooltips", async () => {
  mockFetch(async (input) => String(input) === "/api/production/calendar" ? json({ holidays: [], absences: [], shift: {} }) : json(plan));
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("708К.4");

  const heads = Array.from(document.querySelectorAll<HTMLElement>(".zg-table thead th.zg-col-head"));
  // Владелец 14.10: «без сокращений» — подпись в шапке и есть полное название колонки.
  expect(heads.every((head) => head.getAttribute("title")!.split(" — ")[0] === head.textContent)).toBe(true);
  // Все показанные колонки закреплены; последняя отделена от календаря границей с тенью.
  expect(heads.every((head) => head.classList.contains("zg-freeze"))).toBe(true);
  expect(heads.filter((head) => head.classList.contains("zg-edge")).map((head) => head.textContent)).toEqual(["Комментарий"]);
  // Полные названия — словами ERP, а не сокращениями листа (ПП-11).
  expect(heads.map((head) => head.getAttribute("title")?.split(" — ")[0])).toEqual([
    "Проект", "Заказчик", "Статус", "Блокер", "Что решить", "Готовность, %", "Готовность к запуску", "В плане", "Давальческое", "Закуплено", "Приход комплектующих", "Комплект на складе", "Комплект проверен", "Техкарта выдана", "Комплект набран", "Тестовая сборка", "Дедлайн", "Рабочих дней до дедлайна", "Комментарий",
  ]);
  expect(heads[7].getAttribute("title")).toBe("В плане — на проект назначены операции");
  expect(heads[12].getAttribute("title")).toBe("Комплект проверен");
  // Ширина таблицы задана колонками, а не содержимым: длинный комментарий её не раздувает.
  expect(document.querySelector<HTMLElement>(".zg-table")!.style.width).toMatch(/^calc\(\d+px \+ 68 \* var\(--zg-day\)\)$/);

  const row = sheetRow("708К.4");
  expect(row.querySelector(".zg-col-comment")?.getAttribute("title")).toBe("ждём разъёмы");
  expect(row.querySelector(".zg-link")?.getAttribute("title")).toBe("Заказчик — журнал проекта");
  expect(row.querySelector(".zg-col-status")?.getAttribute("title")).toBe("СТОП, В работе — СТОП: Ждём разъёмы");
  expect(row.querySelector(".zg-col-kit_checked")?.getAttribute("title")).toBe("Комплект проверен — только ручная отметка, ERP это не считает");
  // Сегодня подсвечено и в шапке, и в строках.
  const today = document.querySelector(".zg-table thead th.zg-today");
  expect(today?.getAttribute("title")).toBe("вт 22.09.2026 · сегодня");
  expect(row.querySelectorAll("td.zg-today")).toHaveLength(1);
});

it("shows an empty plan as the calendar grid with one hint row, no sideways scroll and no «0» counter", async () => {
  mockFetch(async () => json({ ...plan, rows: [] }));
  render(<ProductionPlanPage principal={principal} />);
  const text = await screen.findByText("Проектов в плане нет — заведите проект в «Проектах».");

  expect(text.closest("td")?.className).toBe("zg-empty");
  expect(text.closest("td")?.getAttribute("colspan")).toBe(String(19 + 68));
  // Шапка календаря на месте: месяцы, 68 дней, сегодня подсвечено.
  expect(document.querySelectorAll(".zg-table thead th.zg-day-head")).toHaveLength(68);
  expect(document.querySelectorAll(".zg-table thead th.zg-month-head")).toHaveLength(3);
  expect(document.querySelector(".zg-table thead th.zg-today")?.textContent).toBe("22вт");
  expect(document.querySelector(".zg-wrap")?.className).toContain("zg-wrap-empty");
  expect(document.querySelector(".page-count")).toBeNull();
});

it("draws yes/no columns as narrow ✓ / — toggles with the full sheet name in the tooltip", async () => {
  mockFetch(async () => json(plan));
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("708К.4");
  const row = sheetRow("708К.4");

  const flags = Array.from(row.querySelectorAll<HTMLButtonElement>("button.zg-flag:not(.zg-launch)"));
  expect(flags.map((flag) => [flag.getAttribute("aria-label")?.split(" · ")[0], flag.textContent, flag.getAttribute("aria-label")?.split(": ")[1]])).toEqual([
    ["В плане", "✓", "да"], ["Закуплено", "✓", "да"], ["Комплект на складе", "—", "нет"], ["Комплект проверен", "—", "нет"],
    ["Техкарта выдана", "✓", "да"], ["Комплект набран", "—", "нет"], ["Тестовая сборка", "✓", "да"],
  ]);
  // Отметка не переключается щелчком: щелчок открывает выбор (критика 22.12, P1).
  expect(flags.every((flag) => flag.getAttribute("aria-haspopup") === "dialog")).toBe(true);
  // Короткая подпись в шапке, полное название и смысл — в подсказке.
  const head = (label: string) => Array.from(document.querySelectorAll(".zg-col-head")).find((item) => item.textContent === label)!;
  expect(head("Тестовая сборка").getAttribute("title")).toBe("Тестовая сборка");
  expect(head("Комплект на складе").getAttribute("title")).toBe("Комплект на складе — все комплектующие на складе");
  expect(head("Закуплено").getAttribute("title")).toBe("Закуплено — авто: все покупные позиции оплачены — в пути или уже пришли (давальческие не в счёт)");
  // «Давал»: «Ч/Т» коротко в ячейке, полные слова — в списке поверх неё.
  expect(row.querySelector(".zg-col-customer_supplied .zg-supplied")?.textContent).toBe("Ч/Т");
  expect(screen.getByLabelText("Давальческое · 708К.4")).toHaveValue("авто");
});

it("lets the viewer choose the sheet columns, keeps the sheet order and returns to the screen-width default", async () => {
  window.localStorage.removeItem("erp-zg-columns");
  mockFetch(async () => json(plan));
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("708К.4");
  const labels = () => Array.from(document.querySelectorAll(".zg-col-head")).map((item) => item.textContent);

  fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
  const chooser = screen.getByRole("group", { name: "Показывать колонки" });
  expect(chooser.querySelector<HTMLInputElement>("input[disabled]")?.parentElement?.textContent).toBe("Проект");
  fireEvent.click(screen.getByLabelText("Рабочих дней до дедлайна"));
  fireEvent.click(screen.getByLabelText("Закуплено"));
  expect(labels()).toEqual(["Проект", "Заказчик", "Статус", "Блокер", "Что решить", "Готовность, %", "Готовность к запуску", "В плане", "Давальческое", "Приход комплектующих", "Комплект на складе", "Комплект проверен", "Техкарта выдана", "Комплект набран", "Тестовая сборка", "Дедлайн", "Комментарий"]);
  expect(screen.getByRole("button", { name: "Колонки" })).toBeInTheDocument();
  expect(JSON.parse(window.localStorage.getItem("erp-zg-columns:user:1")!)).toMatchObject({ hidden: ["days_left", "zkp"], autoFit: false });
  // «Дн.» скрыта — светофор дедлайна переезжает в «Дедлайн».
  expect(sheetRow("708К.4").querySelector(".zg-col-deadline")?.className).toContain("zg-days ok");
  expect(sheetRow("708К.4").querySelectorAll("td.zg-freeze")).toHaveLength(17);

  fireEvent.click(screen.getByRole("button", { name: "По ширине экрана" }));
  expect(labels()).toHaveLength(19);
  expect(JSON.parse(window.localStorage.getItem("erp-zg-columns:user:1")!)).toMatchObject({ hidden: [], autoFit: true });
});

function row(overrides: Partial<ProductionPlanResult["rows"][number]>) {
  return { ...plan.rows[0], blocker: null, events: [], last: null, ...overrides };
}

const board: ProductionPlanResult = {
  ...plan,
  rows: [
    row({ project: "701К.1", customer: "Альфа", days_left: null, deadline: null }),
    row({ project: "702К.1", customer: "Бета", days_left: -2, deadline: "2026-09-20" }),
    row({ project: "703К.1", customer: "Гамма", days_left: 5, deadline: "2026-09-27", blocker: { type: "СТОП", text: "оплата", since: "2026-09-21T09:00:00+02:00", who: "Мастер" } }),
    row({ project: "704К.1", customer: "Дельта", days_left: 1, deadline: "2026-09-23", plan: null, stage: "ТК готова" }),
    row({ project: "705К.1", customer: "Эпсилон", terminal: true, stage: "Закрыт" }),
    row({ project: "706К.1", customer: "Зета", stage: "Отгружено" }),
  ],
};

function projects() {
  return Array.from(document.querySelectorAll(".zg-row")).map((item) => item.getAttribute("data-project"));
}

it("groups the sheet by stage in the plan order, overdue first, closed last on demand; collapses per stage; searches", async () => {
  const groupedBoard: ProductionPlanResult = { ...board, rows: [
    row({ project: "701К.1", customer: "Альфа", days_left: null, deadline: null, stage: "В работе" }),
    row({ project: "702К.1", customer: "Бета", days_left: -2, deadline: "2026-09-20", stage: "В работе" }),
    row({ project: "703К.1", customer: "Гамма", days_left: 5, deadline: "2026-09-27", stage: "Новый", blocker: { type: "СТОП", text: "Ждём", since: "2026-09-22", who: "Мастер" } }),
    row({ project: "704К.1", customer: "Дельта", days_left: 1, deadline: "2026-09-23", stage: "В работе" }),
    row({ project: "705К.1", customer: "Эпсилон", terminal: true, stage: "Отменён" }),
    row({ project: "706К.1", customer: "Зета", stage: "Отгружено" }),
  ] };
  mockFetch(async (input) => String(input) === "/api/production/calendar"
    ? json({ holidays: ["2026-09-24"], absences: [], shift: {} }) : json(groupedBoard));
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("Альфа");

  // Отгруженные скрыты по умолчанию (владелец 12.10), счётчик в шапке — видимые проекты.
  expect(projects()).toEqual(["703К.1", "702К.1", "704К.1", "701К.1"]);
  expect(Array.from(document.querySelectorAll(".zg-group-label")).map((item) => item.textContent)).toEqual([
    "Новый · 1", "В работе · 3",
  ]);
  expect(document.querySelector(".page-count")?.textContent).toBe("4");
  // The blocked project keeps its stage group and its chip.
  expect(within(sheetRow("703К.1").querySelector<HTMLElement>(".zg-col-blocker")!).getByRole("button", { name: /^Блокер СТОП/ })).toBeInTheDocument();
  // A collapsed stage hides its rows and stays collapsed after a remount.
  fireEvent.click(screen.getByRole("button", { name: "В работе · 3" }));
  expect(projects()).toEqual(["703К.1"]);
  expect(JSON.parse(window.localStorage.getItem("erp-zg-collapsed") ?? "null")).toEqual(["В работе"]);
  fireEvent.click(screen.getByRole("button", { name: "В работе · 3" }));
  expect(projects()).toEqual(["703К.1", "702К.1", "704К.1", "701К.1"]);
  window.localStorage.removeItem("erp-zg-collapsed");
  // «Показать отгруженные» adds the last group, folded.
  fireEvent.click(screen.getByLabelText("Показать отгруженные · 1"));
  expect(screen.getByRole("button", { name: "Отгружено · 1" })).toHaveAttribute("aria-expanded", "false");
  expect(projects()).not.toContain("706К.1");
  fireEvent.click(screen.getByRole("button", { name: "Отгружено · 1" }));
  expect(projects()).toContain("706К.1");
  // A shop holiday (24.09) is grey like a weekend.
  await waitFor(() => expect(document.querySelectorAll(".zg-table thead th.zg-day-head")[9]?.className).toContain("zg-off"));
  fireEvent.click(screen.getByLabelText("Закрытые проекты · 1"));
  expect(projects()).toContain("705К.1");
  fireEvent.change(screen.getByLabelText("Поиск проекта"), { target: { value: "эпс" } });
  expect(projects()).toEqual(["705К.1"]);
  fireEvent.change(screen.getByLabelText("Поиск проекта"), { target: { value: "нет такого" } });
  expect(screen.getByText("Под этот поиск проектов нет.")).toBeInTheDocument();
});

const STAGES = ["Новый", "В работе", "ОТК", "Принято складом", "Упаковано", "Отгружено"];
const names = (groups: ReturnType<typeof groupSheetRows>) => groups.map((group) => [group.label, group.rows.map((item) => item.project)]);

it("groupSheetRows: groups follow the stage list, empty ones are hidden, closed go last", () => {
  const rows = [
    row({ project: "A", stage: "Отгружено" }), row({ project: "B", stage: "Новый" }), row({ project: "C", stage: "ОТК" }),
    row({ project: "D", stage: "Отменён", terminal: true }), row({ project: "E", stage: "В работе" }),
  ];
  expect(names(groupSheetRows(rows, STAGES))).toEqual([["Новый", ["B"]], ["В работе", ["E"]], ["ОТК", ["C"]], ["Отгружено", ["A"]], ["Закрытые", ["D"]]]);
  // The order comes from the passed list, not from the code.
  expect(groupSheetRows(rows, ["Отгружено", "Новый"]).map((group) => group.label)).toEqual(["Отгружено", "Новый", "ОТК", "В работе", "Закрытые"]);
  expect(groupSheetRows(rows, STAGES, "нет такого")).toEqual([]);
});

it("groupSheetRows: overdue first, no deadline last, project numbers compare numerically", () => {
  const rows = [
    row({ project: "КБ10", stage: "В работе", days_left: 3 }), row({ project: "КБ9", stage: "В работе", days_left: 3 }),
    row({ project: "97К.10", stage: "В работе", days_left: null }), row({ project: "97К.9", stage: "В работе", days_left: null }),
    row({ project: "Z", stage: "В работе", days_left: -5 }), row({ project: "Y", stage: "В работе", days_left: 0 }),
  ];
  expect(groupSheetRows(rows, STAGES)[0].rows.map((item) => item.project)).toEqual(["Z", "Y", "КБ9", "КБ10", "97К.9", "97К.10"]);
});

it("groupSheetRows: a blocked project stays in its stage; an unknown stage goes after the known ones", () => {
  const blocked = row({ project: "H", stage: "ОТК", blocker: { type: "СТОП", text: "", since: "2026-09-22", who: "" } });
  const groups = groupSheetRows([blocked, row({ project: "X", stage: "Новый" }), row({ project: "W", stage: "Неизвестный" })], STAGES);
  expect(names(groups)).toEqual([["Новый", ["X"]], ["ОТК", ["H"]], ["Неизвестный", ["W"]]]);
});

it("edits sheet cells inline: a mark, back to the ERP value, a day note and the deadline", async () => {
  const payloads: Record<string, unknown>[] = [];
  mockFetch(async (input, init) => {
    if (String(input) === "/api/production/plan/events") {
      payloads.push(JSON.parse(String(init?.body)));
      return json({ event: plan.rows[0].events[0] }, 201);
    }
    return json(plan);
  });
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("708К.4");

  fireEvent.click(screen.getByLabelText("Комплект проверен · 708К.4: нет"));
  expect(payloads).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "Да" }));
  await waitFor(() => expect(payloads[0]).toMatchObject({ project: "708К.4", kind: "mark", field: "kit_checked", value: "да" }));
  // Тест С/Б marked by hand «да» over «нет»: «Убрать отметку» returns the ERP value.
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  fireEvent.click(screen.getByLabelText("Тестовая сборка · 708К.4: да"));
  fireEvent.click(screen.getByRole("button", { name: "Убрать отметку" }));
  await waitFor(() => expect(payloads[1]).toMatchObject({ field: "test_sb", value: "авто" }));

  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  const day = Array.from(sheetRow("708К.4").querySelectorAll(".zg-day"))[10];
  expect(day.textContent).toBe("П");
  fireEvent.click(day);
  fireEvent.click(await screen.findByRole("button", { name: "Убрать отметку" }));
  await waitFor(() => expect(payloads[2]).toMatchObject({ field: "day:2026-09-25", value: "" }));

  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  fireEvent.click(sheetRow("708К.4").querySelector(".zg-col-deadline")!);
  fireEvent.change(await screen.findByLabelText("Дата дедлайна"), { target: { value: "2026-10-03" } });
  fireEvent.click(screen.getByRole("button", { name: "Поставить дедлайн 03.10.2026" }));
  await waitFor(() => expect(payloads[3]).toEqual({ project: "708К.4", kind: "deadline", blocker: "", text: "", deadline: "2026-10-03" }));
});

it("draws the calendar: work days in the project colour, quantity on the first day, deadline and arrival marks", async () => {
  mockFetch(async () => json(plan));
  render(<ProductionPlanPage principal={{ ...principal, roles: ["tech_lead"], access_level: "tech_lead", permissions: { production: "view" } }} />);
  await screen.findByText("708К.4");
  const days = Array.from(sheetRow("708К.4").querySelectorAll(".zg-day"));

  expect(days[7].className).toContain("zg-work-start");
  expect(days[7].className).toContain("zg-today");
  expect(days[7].textContent).toBe("10");
  expect(days[8].className).toContain("zg-work-end");
  expect(days[13].className).toContain("zg-arrival");
  expect(days[15].className).toContain("zg-deadline");
  // Read-only viewer: no inline editing.
  expect(screen.getByLabelText("В плане · 708К.4: да")).toBeDisabled();
  fireEvent.click(days[10]);
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("keeps sheet helpers stable", () => {
  expect(projectColor("708К.4")).toBe(projectColor("708К.4"));
  expect(projectColor("708К.4")).toBeGreaterThanOrEqual(0);
  expect(projectColor("708К.4")).toBeLessThan(12);
  expect(sheetDays("2026-10-02", "2026-10-05").map((day) => [day.label, day.weekday, day.off])).toEqual([
    ["02.10", "пт", false], ["03.10", "сб", true], ["04.10", "вс", true], ["05.10", "пн", false],
  ]);
  expect(sheetDays("2026-09-30", "2026-10-01")[1].monthStart).toBe(true);
  expect(sheetMonths(sheetDays("2026-12-30", "2027-01-02")).map((month) => [month.label, month.span])).toEqual([["декабрь 2026", 2], ["январь 2027", 2]]);
  // Сегодня — третьим днём слева: два дня до него остаются видны; в начале листа сдвига нет.
  const days = sheetDays("2026-09-27", "2026-12-03");
  expect(todayScrollLeft(days, "2026-10-04", 24)).toBe(5 * 24);
  expect(todayScrollLeft(days, "2026-09-28", 24)).toBe(0);
  expect(todayScrollLeft(days, "2027-01-01", 24)).toBe(0);
  expect(todayScrollLeft(days, "2026-10-04", 0)).toBe(0);
  // «По ширине экрана» (P7): отметки да/нет — знаками «Готовности к запуску»; на 27" видны все остальные колонки, и «Блокер» тоже.
  const FLAGS = ["in_plan", "zkp", "kit_present", "kit_checked", "tc_ready", "kit_picked", "test_sb"];
  expect(MIN_VISIBLE_DAYS).toBe(35);
  expect(autoHiddenColumns(2216, 24, false, 150)).toEqual(FLAGS);
  // Ноутбук: «Что решить» остаётся без отбора — «Заказчик» уходит под номер, «Блокер» — в причину; календарю три недели.
  const laptop = autoHiddenColumns(1022, 16, false, 150);
  expect(laptop).toEqual(["customer", "blocker", "ready", "launch", "in_plan", "customer_supplied", "zkp", "kit_arrival", "kit_present", "kit_checked", "tc_ready", "kit_picked", "test_sb", "days_left", "comment"]);
  expect(Math.floor((1022 - (150 + 150 + 284 + 58)) / 16)).toBeGreaterThanOrEqual(21);
  // Причине с тремя неделями календаря места нет — вместо неё узкий «Блокер»; с отбором она не уходит никогда.
  expect(autoHiddenColumns(700, 26)).toContain("reason");
  expect(autoHiddenColumns(700, 26)).not.toContain("blocker");
  expect(autoHiddenColumns(700, 26, false, 104, MIN_VISIBLE_DAYS, true)).not.toContain("reason");
  // Широкая колонка скрылась — узкая возвращается на освободившееся место.
  expect(autoHiddenColumns(1100, 46, false, 104, MIN_VISIBLE_WEEKS)).not.toContain("customer");
  for (const key of ["project", "status", "deadline"]) expect(autoHiddenColumns(600, 24)).not.toContain(key);
  expect(autoHiddenColumns(0, 24)).toEqual([]);
  expect(markText({ field: "status", value: "СТОП", text: "" })).toBe("Статус: СТОП");
  expect(markText({ field: "kit_arrival", value: "2026-10-09", text: "" })).toBe("Приход комплектующих: 09.10.2026");
  expect(markText({ field: "status", value: "К ЗАПУСК, ОЖИД ИНФ", text: "" })).toBe("Статус: КБ набрана, ОЖИД ИНФ");
  expect(markText({ field: "in_plan", value: "авто", text: "" })).toBe("В плане: расчёт ERP");
  expect(markText({ field: "day:2026-10-06", value: "П", text: "" })).toBe("Отметка 06.10.2026: П");
  expect(markText({ field: "comment", value: "", text: "" })).toBe("Комментарий: очищено");
});

const loadOperation = (id: string, position: number, stage: string, operators: string[], start: string | null, finish: string | null, state = "не начата") => ({
  id, position, code: "", stage, description: "", seconds_per_unit: 60, setup_seconds: 0,
  norm_seconds: 7200, operator_ids: operators, planned_start: start, planned_finish: finish, state,
});
const loadTask = (operations: unknown[], deadline: string | null = "2026-09-22") => ({
  id: "t1", number: "ПЗ-0001", version: 1, created_at: "2026-09-21T09:00:00", project: "708К.4", item: "КБ1", name: "Жгут",
  quantity: 10, fulfillment_request_id: null, deadline, status: "В работе", launched_by: "Мастер",
  planned_start: null, planned_finish: null, assigned: 2, operations,
});
function mockLoad(tasks: unknown[], operators: unknown[], absences: unknown[] = []) {
  mockFetch(async (input) => {
    const path = String(input);
    if (path === "/api/production/calendar") return json({ holidays: [], absences, shift: {} });
    if (path === "/api/production/tasks") return json({ tasks, next_cursor: null });
    if (path === "/api/production/operators") return json({ operators });
    return json(plan);
  });
}

it("смена календаря — шкала людей, а повторный отказ оставляет прежний календарь и говорит об этом", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-09-22T10:00:00+02:00"));
  try {
    // Полный день 07:00–15:30 — 7/7; по смене по умолчанию он читался бы неполным.
    const shift = { weekdays: [0, 1, 2, 3, 4], start: "07:00", finish: "15:30", breaks: [["11:00", "11:30"]], effective_hours: "7" };
    let reads = 0, people = 0;
    mockFetch(async (input) => {
      const path = String(input);
      if (path === "/api/production/calendar") return ++reads === 1 ? json({ holidays: [], absences: [], shift }) : json({ detail: "сбой" }, 500);
      if (path === "/api/production/tasks") return ++people === 1 ? json({ detail: "сбой" }, 500)
        : json({ tasks: [loadTask([loadOperation("o1", 1, "Резка", ["a"], "2026-09-23T07:00:00", "2026-09-23T15:30:00")], null)], next_cursor: null });
      if (path === "/api/production/operators") return json({ operators: [{ id: "a", name: "Алексеева А.", site: "ЦАР" }] });
      return json(plan);
    });
    openTab("load");
    render(<ProductionPlanPage principal={principal} />);
    const load = await screen.findByRole("region", { name: "Загрузка по людям" });
    // «Повторить» в блоке людей перечитывает и календарь: в этот раз он не отвечает.
    fireEvent.click(await within(load).findByRole("button", { name: "Повторить" }));
    expect(await within(load).findByText("Календарь цеха не обновился — показан прежний")).toBeInTheDocument();
    await waitFor(() => expect(load.textContent).toContain("7/7"));
    const machines = screen.getByRole("region", { name: "Загрузка станков" });
    expect(within(machines).getByText("Календарь цеха не обновился — показан прежний")).toBeInTheDocument();
    expect(within(machines).getByRole("button", { name: "неделя →" })).toBeInTheDocument();
    expect(reads).toBe(2);
  } finally { vi.useRealTimers(); }
});

it("shows people load as hours per shift: tone by load, late marker, absence, free people compact, unassigned", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-09-22T10:00:00+02:00"));
  try {
    mockLoad([loadTask([
      loadOperation("o1", 1, "Резка", ["a"], "2026-09-22T09:00:00", "2026-09-22T10:30:00", "выполнена"),
      loadOperation("o2", 2, "Опрессовка", ["a"], "2026-09-23T09:00:00", "2026-09-23T17:30:00"),
      loadOperation("o3", 3, "Сборка", [], null, null),
    ])], [{ id: "b", name: "Борисов Б.", site: "ЦАР" }, { id: "a", name: "Алексеева А.", site: "ЦАР" }],
    [{ operator_id: "b", from_date: "2026-09-24", to_date: "2026-09-25", kind: "Отпуск" }]);
    openTab("load");
    render(<ProductionPlanPage principal={principal} />);
    const load = await screen.findByRole("region", { name: "Загрузка по людям" });

    await waitFor(() => expect(load.querySelector(".pl-table")).not.toBeNull());
    expect(load.textContent).toContain("21 сентября – 4 октября 2026 · 2 нед.");
    const rows = Array.from(load.querySelectorAll(".pl-table tbody tr"));
    expect(rows.map((row) => row.querySelector("th b")?.textContent)).toEqual(["Алексеева А.", "Борисов Б."]);
    const mon = rows[0].querySelectorAll("td");
    expect(mon[1].textContent).toBe("1,3/7");
    expect(mon[1].className).toContain("low");
    expect(mon[1].className).not.toContain("late");
    expect(mon[2].textContent).toBe("7/7!");
    expect(mon[2].className).toContain("full");
    expect(mon[2].className).toContain("late");
    expect(mon[5].className).toContain("off");
    expect(rows[1].querySelectorAll("td")[3].className).toContain("absent");
    expect(rows[1].querySelectorAll("td")[3].textContent).toBe("отпуск");
    expect(rows[0].textContent).toContain("8,3 ч за 2 нед.");
    expect(rows[1].textContent).toContain("свободен");
  } finally {
    vi.useRealTimers();
  }
});

it("marks overload and lists the day's operations with ПЗ, hours and deadline on click", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-09-22T10:00:00+02:00"));
  try {
    mockLoad([loadTask([
      loadOperation("o1", 1, "Нарезка А", ["a"], "2026-09-22T09:00:00", "2026-09-22T17:30:00"),
      loadOperation("o2", 2, "Сборка", ["a"], "2026-09-22T09:00:00", "2026-09-22T17:30:00"),
    ], "2026-09-30")], [{ id: "a", name: "Алексеева А.", site: "" }]);
    openTab("load");
    render(<ProductionPlanPage principal={principal} />);
    const cellButton = await screen.findByRole("button", { name: "Загрузка Алексеева А. 22.09" });
    expect(cellButton.closest("td")!.className).toContain("over");
    fireEvent.click(cellButton);
    // P11: окно, а не раскрытый блок под сеткой; каждое поле — своей колонкой.
    const detail = screen.getByRole("dialog", { name: "Что в дне: Алексеева А., 22.09" });
    const [first] = within(detail).getAllByRole("row").slice(2);
    expect(Array.from(first.querySelectorAll("td")).map((item) => item.textContent)).toEqual(["ПЗ-0001", "708К.4", "КБ1", "1. Нарезка А", "09:00–17:30", "—", "30.09", "не начата"]);
    expect(detail.textContent).toContain("перегруз");
    fireEvent.click(screen.getByRole("button", { name: "Закрыть день" }));
    expect(screen.queryByRole("dialog", { name: /Что в дне/ })).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

it("«Только занятые» is on by default and hides free people until it is unticked", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-09-22T10:00:00+02:00"));
  try {
    mockLoad([loadTask([loadOperation("o1", 1, "Резка", ["a"], "2026-09-22T09:00:00", "2026-09-22T12:00:00")])],
      [{ id: "a", name: "Алексеева А.", site: "" }, { id: "b", name: "Борисов Б.", site: "" }]);
    openTab("load");
    render(<ProductionPlanPage principal={principal} />);
    await screen.findByText("Алексеева А.");
    expect(screen.getByLabelText("Только занятые")).toBeChecked();
    expect(screen.queryByText("Борисов Б.")).toBeNull();
    fireEvent.click(screen.getByLabelText("Только занятые"));
    expect(screen.getByText("Борисов Б.")).toBeInTheDocument();
    expect(screen.getByText("Алексеева А.")).toBeInTheDocument();
  } finally {
    vi.useRealTimers();
  }
});

it("shows the project stage in the shared chip, the blocker as a sign in its own column, and sizes «Статус» to the longest stage", async () => {
  const mixed: ProductionPlanResult = { ...plan, rows: [
    row({ project: "621К.2", group: "active", stage: "КБ на складе", blocker: { type: "ОЖИД КОМПЛ", text: "Ждём", since: "2026-09-22T09:00:00+02:00", who: "Мастер" } }),
    row({ project: "708К.2", group: "active", stage: "Новый", blocker: null }),
    row({ project: "614К.1", group: "active", stage: "В работе", blocker: null }),
  ] };
  mockFetch(async () => json(mixed));
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("621К.2");

  const chips = (project: string) => Array.from(sheetRow(project).querySelectorAll(".zg-col-status .status-chip"));
  // PP-16: в «Статусе» — один этап, блокер — значком «К» в своей колонке тем же тоном.
  expect(chips("621К.2").map((item) => item.textContent)).toEqual(["КБ на складе▾"]);
  expect(sheetRow("621К.2").querySelector(".zg-col-blocker .zg-block")?.getAttribute("data-tone")).toBe("warning");
  expect(sheetRow("621К.2").querySelector(".zg-col-blocker")?.textContent).toBe("К");
  expect(chips("614К.1").map((item) => item.textContent)).toEqual(["В работе▾"]);
  expect(chips("708К.2").map((item) => item.textContent)).toEqual(["Новый▾"]);
  const width = Number.parseInt(document.querySelector<HTMLElement>(".zg-table col:nth-child(3)")!.style.width, 10);
  expect(width).toBe(statusColumnWidth(mixed.rows));
  expect(width).toBeGreaterThan(statusColumnWidth([mixed.rows[1]]));
  expect(width).toBeLessThan(statusColumnWidth(mixed.rows, true));
});

it("sizes the status column by the stage chip; the blocker chip only when the «Блокер» column is hidden", () => {
  expect(orderStatuses("В РАБОТЕ, СТОП")).toEqual(["СТОП", "В РАБОТЕ"]);
  expect(orderStatuses("К ЗАПУСК, ОЖИД КОМПЛ, СТОП")).toEqual(["СТОП", "ОЖИД КОМПЛ", "К ЗАПУСК"]);
  const blocker = { type: "ОЖИД КОМПЛ", text: "", since: "", who: "" };
  const plain = statusColumnWidth([{ stage: "КБ на складе", blocker: null }]);
  // Блокер своей колонкой — «Статус» по этапу; колонка «Блокер» скрыта — чип блокера рядом с этапом, колонка шире.
  expect(statusColumnWidth([{ stage: "КБ на складе", blocker }])).toBe(plain);
  const held = statusColumnWidth([{ stage: "КБ на складе", blocker }], true);
  expect(plain).toBeGreaterThanOrEqual(84);
  expect(held).toBeGreaterThan(plain);
  expect(statusColumnWidth([])).toBe(84);
  expect(held).toBeLessThanOrEqual(400);
});

it("changes the stage, blocks and closes a project without a card from the status chip, through the plan journal (one status everywhere)", async () => {
  const bare = row({ project: "709К.1", group: "active", stage: "Новый", blocker: null });
  const payloads: Record<string, unknown>[] = [];
  mockFetch(async (input, init) => {
    const url = String(input);
    if (url.startsWith("/api/production/plan/stage-preview")) return json(stagePreview({ project: "709К.1", value: "В работе" }));
    if (url === "/api/production/plan/events") { payloads.push(JSON.parse(String(init?.body))); return json({ event: plan.rows[0].events[0] }, 201); }
    return json({ ...plan, rows: [bare] });
  });
  // Закрыть проект может только тот, кому «Проекты» открыты на правку.
  render(<ProductionPlanPage principal={{ ...principal, permissions: { production: "edit", projects: "edit" } }} />);
  await screen.findByText("709К.1");
  const menu = async () => { fireEvent.click(sheetRow("709К.1").querySelector(".proj-status-btn")!); return screen.findByRole("menu", { name: "Статус проекта 709К.1" }); };

  // Блокер — с причиной, записью «Блокер» плана.
  let box = await menu();
  fireEvent.click(within(box).getByRole("menuitem", { name: "СТОП" }));
  fireEvent.change(screen.getByLabelText("Причина СТОП"), { target: { value: "ждём разъёмы" } });
  fireEvent.click(screen.getByRole("button", { name: "Поставить" }));
  await waitFor(() => expect(payloads[0]).toMatchObject({ project: "709К.1", kind: "block", blocker: "СТОП", text: "ждём разъёмы" }));

  // Закрытие проекта — окно с обязательной причиной, запись «Статус проекта» с причиной.
  box = await menu();
  fireEvent.click(within(box).getByRole("menuitemradio", { name: "Отменён" }));
  const closing = await screen.findByRole("dialog", { name: "Отменить проект 709К.1" });
  expect(payloads).toHaveLength(1);
  expect(within(closing).getByRole("button", { name: /^Отменить проект / })).toBeDisabled();
  fireEvent.change(within(closing).getByLabelText("Причина отмены проекта"), { target: { value: "заказчик отказался" } });
  fireEvent.click(within(closing).getByRole("button", { name: /^Отменить проект / }));
  await waitFor(() => expect(payloads[1]).toMatchObject({ project: "709К.1", kind: "status", value: "Отменён", text: "заказчик отказался" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Отменить проект 709К.1" })).toBeNull());

  // Этап — то же окно подтверждения с предпросмотром плана, запись «Этап КБ» на весь проект.
  box = await menu();
  fireEvent.click(within(box).getByRole("menuitemradio", { name: "В работе" }));
  expect(await screen.findByRole("dialog")).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "Сменить этап" }));
  await waitFor(() => expect(payloads[2]).toMatchObject({ project: "709К.1", kind: "stage", item_index: "", value: "В работе" }));
});

it("opens the project card from both the number and the customer, never resource planning", async () => {
  mockFetch(async () => json(plan));
  const places: string[] = [];
  const listener = () => places.push(window.location.search);
  window.addEventListener("popstate", listener);
  window.history.replaceState({}, "", "/?section=prodplan");
  const opened: string[] = [];
  render(<ProductionPlanPage principal={principal} openProjectCard={(project) => opened.push(project)} />);
  const number = await screen.findByText("708К.4");
  fireEvent.click(number);
  // Владелец 27.11.2026: «чтобы я переходил в проект, а не в ресурсное планирование».
  fireEvent.click(sheetRow("708К.4").querySelector(".zg-link")!);
  window.removeEventListener("popstate", listener);
  expect(opened).toEqual(["708К.4", "708К.4"]);
  expect(places).toEqual([]);
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(document.querySelector(".plan-drawer")).toBeNull();
});

it("shows the project number without a link when project access is unavailable", async () => {
  mockFetch(async () => json(plan));
  const limited: Principal = { ...principal, roles: ["viewer"], access_level: "viewer", permissions: { prodplan: "view" } };
  render(<ProductionPlanPage principal={limited} />);
  expect(await screen.findByText("708К.4")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "708К.4" })).toBeNull();
});

it("hides the comment column first and shows a comment as a mark at the project number", async () => {
  window.localStorage.setItem("erp-zg-columns:user:1", JSON.stringify({ order: [], hidden: ["comment"], autoFit: false }));
  mockFetch(async () => json(plan));
  render(<ProductionPlanPage principal={principal} />);
  const number = await screen.findByText("708К.4");
  expect(number.querySelector(".zg-note-mark")).not.toBeNull();
  expect(number.getAttribute("title")).toContain("Комментарий: ждём разъёмы");
  fireEvent.click(screen.getByRole("button", { name: "Обозначения" }));
  expect(screen.getByText("комментарий", { selector: ".zg-legend span" })).toBeInTheDocument();
});

it("switches the calendar to weeks: one column a week, bar, launch and deadline inside the week, choice remembered", async () => {
  mockFetch(async () => json(plan));
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("708К.4");
  fireEvent.click(screen.getByRole("button", { name: "Недели" }));

  const heads = Array.from(document.querySelectorAll(".zg-table thead th.zg-week-head"));
  // 15.09 (вт) … 21.11 (сб): первая и последняя неделя неполные.
  expect(heads).toHaveLength(10);
  expect(heads[0].textContent).toBe("15.09–20.09");
  expect(heads[1].className).toContain("zg-today");
  const weeks = Array.from(sheetRow("708К.4").querySelectorAll("td.zg-week"));
  expect(weeks).toHaveLength(10);
  expect(weeks[1].className).toContain("zg-work-start");
  expect(weeks[1].textContent).toBe("10");
  expect(weeks[2].querySelector(".zg-week-deadline")).not.toBeNull();
  expect(window.localStorage.getItem("erp-zg-scale")).toBe(JSON.stringify("week"));
  fireEvent.click(screen.getByRole("button", { name: "Обозначения" }));
  expect(screen.getByText("эта неделя")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Дни" }));
  expect(document.querySelectorAll(".zg-table thead th.zg-week-head")).toHaveLength(0);
  expect(window.localStorage.getItem("erp-zg-scale")).toBeNull();
});

it("opens a sheet cell editor from the keyboard and shows «—» in empty cells", async () => {
  const bare = row({ project: "709К.1", deadline: null, days_left: null, group: "active", sheet: { ...sheet, ready: cell(""), kit_arrival: cell("") } });
  mockFetch(async () => json({ ...plan, rows: [bare] }));
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("709К.1");
  const ready = sheetRow("709К.1").querySelector<HTMLElement>(".zg-col-ready")!;
  expect(ready.tabIndex).toBe(0);
  fireEvent.keyDown(ready, { key: "Enter" });
  expect(await screen.findByRole("dialog", { name: "Правка: 709К.1" })).toBeInTheDocument();
  expect(["ready", "kit_arrival", "deadline"].map((key) => sheetRow("709К.1").querySelector(`.zg-col-${key}`)?.textContent)).toEqual(["—", "—", "—"]);
});

it("keeps calendar helpers: period in words, launch quantity on the first working day, weeks from Monday", () => {
  expect(periodWords("2026-10-03", "2026-12-09")).toBe("3 октября – 9 декабря 2026");
  expect(periodWords("2026-10-05", "2026-10-18")).toBe("5–18 октября 2026");
  expect(periodWords("2026-12-28", "2027-01-10")).toBe("28 декабря 2026 – 10 января 2027");
  // Запуск в субботу на полосе сб–пн: число встаёт на понедельник (ПП-4); одиночный выходной — остаётся на месте.
  const days = sheetDays("2026-10-09", "2026-10-13");
  expect(startLabels(days, new Set(["2026-10-10", "2026-10-11", "2026-10-12"]), { "2026-10-10": 140 })).toEqual({ "2026-10-12": 140 });
  expect(startLabels(days, new Set(["2026-10-10"]), { "2026-10-10": 140 })).toEqual({ "2026-10-10": 140 });
  expect(startLabels(days, new Set(["2026-10-09"]), { "2026-10-09": 5 })).toEqual({ "2026-10-09": 5 });
  const weeks = sheetWeeks(sheetDays("2026-10-03", "2026-10-20"));
  expect(weeks.map((week) => [week.from, week.to])).toEqual([
    ["2026-10-03", "2026-10-04"], ["2026-10-05", "2026-10-11"], ["2026-10-12", "2026-10-18"], ["2026-10-19", "2026-10-20"],
  ]);
  const marks = weekMarks(weeks[1], { deadline: "2026-10-09", sheet: { kit_arrival: cell("2026-10-05") },
    calendar: { work: ["2026-10-07", "2026-10-08"], starts: { "2026-10-07": 12 }, notes: { "2026-10-08": "П" } } });
  expect(marks.bar).toEqual({ from: 2 / 7, to: 4 / 7 });
  expect(marks.quantity).toBe(12);
  expect(marks.deadline).toBe(5 / 7);
  expect(marks.arrival).toBe(0);
  expect(marks.notes).toEqual(["08.10: П"]);
});

it("полоса «срок»: сегодня → дедлайн, просрочка — от дедлайна до сегодня, без дедлайна нет", () => {
  expect(deadlineSpan({ deadline: "2026-10-16", calendar: { work: [], starts: {}, notes: {} } }, "2026-10-12")).toEqual({ from: "2026-10-12", to: "2026-10-16", late: false });
  expect(deadlineSpan({ deadline: "2026-10-16", calendar: { work: ["2026-10-09", "2026-10-13"], starts: {}, notes: {} } }, "2026-10-12")).toEqual({ from: "2026-10-09", to: "2026-10-16", late: false });
  expect(deadlineSpan({ deadline: "2026-10-12", calendar: undefined }, "2026-10-12")).toEqual({ from: "2026-10-12", to: "2026-10-12", late: false });
  expect(deadlineSpan({ deadline: "2026-10-08", calendar: { work: ["2026-10-13"], starts: {}, notes: {} } }, "2026-10-12")).toEqual({ from: "2026-10-08", to: "2026-10-12", late: true });
  expect(deadlineSpan({ deadline: null, calendar: { work: ["2026-10-13"], starts: {}, notes: {} } }, "2026-10-12")).toBeNull();
  // Недели: доли недели 12–18.10 и 19–20.10 для полосы 12.10–21.10 не нужны; проверяем частичную неделю и пустую.
  const weeks = sheetWeeks(sheetDays("2026-10-03", "2026-10-20"));
  const row = { deadline: "2026-10-14", sheet: undefined as never, calendar: { work: [], starts: {}, notes: {} } };
  const span = deadlineSpan(row, "2026-10-08");
  expect(weekMarks(weeks[0], row, span).span).toBeNull();
  expect(weekMarks(weeks[1], row, span).span).toEqual({ from: 3 / 7, to: 1, late: false });
  expect(weekMarks(weeks[2], row, span).span).toEqual({ from: 0, to: 3 / 7, late: false });
  expect(weekMarks(weeks[3], row, span).span).toBeNull();
  expect(weekMarks(weeks[1], row).span).toBeNull();
  const late = deadlineSpan({ ...row, deadline: "2026-10-06" }, "2026-10-14");
  expect(weekMarks(weeks[1], { ...row, deadline: "2026-10-06" }, late).span).toEqual({ from: 1 / 7, to: 1, late: true });
});

// «Загрузка в нормочасах», «Норма и факт» и «Простои» переехали сюда из «Ресурсного планирования» (владелец 07.12.2026).
it("shows the workload and norm-vs-fact sections and opens «Простои» from the page", async () => {
  const requested: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    requested.push(path);
    if (path === "/api/production/calendar") return json({ holidays: [], absences: [], shift: {} });
    if (path === "/api/production/workload") return json({ today: "2026-09-22", horizon_to: "2026-10-22", shift_hours: 8, sites: [], unassigned: "", shop: "", kinds: [], people: {}, projects: [], weeks: [], bottlenecks: [], no_run: [] });
    if (path.startsWith("/api/production/downtime")) return json({ detail: "нет данных" }, 404);
    if (MOVED.some((moved) => path.startsWith(moved))) return json({ detail: "нет данных" }, 404);
    return json(plan);
  });
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("708К.4");
  await waitFor(() => expect(requested).toContain("/api/production/workload"));
  // Отчёты и задания людей читаются, когда открыли их вкладку, а не все сразу (P4).
  expect(requested.some((path) => path.startsWith("/api/production/norm-fact") || path === "/api/production/tasks")).toBe(false);
  fireEvent.click(screen.getByRole("tab", { name: "Загрузка" }));
  expect(await screen.findByRole("region", { name: "Проекты: часы и прогноз" })).toBeInTheDocument();
  await waitFor(() => expect(requested).toContain("/api/production/tasks"));
  expect(requested.filter((path) => path === "/api/production/workload")).toHaveLength(1);
  fireEvent.click(screen.getByRole("tab", { name: "Отчёты" }));
  expect(screen.getByRole("region", { name: "Норма и факт" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Открыть отчёт о простоях" }));
  await waitFor(() => expect(requested.some((path) => path.startsWith("/api/production/downtime"))).toBe(true));
});

it("hides the moved sections without view access to «Ресурсное планирование»", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json(plan));
  render(<ProductionPlanPage principal={{ ...principal, access_level: "viewer", permissions: { warehouse: "view" } }} />);
  await screen.findByRole("heading", { name: "Производственный план" });
  expect(screen.queryByRole("tab", { name: "Отчёты" })).toBeNull();
  expect(screen.getAllByRole("tab").map((item) => item.textContent)).toEqual(["План", "Загрузка", "План и факт"]);
  expect(screen.queryByRole("region", { name: "Норма и факт" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Открыть отчёт о простоях" })).not.toBeInTheDocument();
});

it("a foreman keeps the sheet but cannot close a project, and a refused deadline stays inside its window (F3, F9)", async () => {
  const bare = { ...row({ project: "709К.1", group: "active", stage: "Новый", blocker: null, deadline: "2026-12-20" }), deadline_source: "journal", deadline_fallback: null };
  mockFetch(async (input, init) => {
    const url = String(input);
    if (url === "/api/production/plan/events" && init?.method === "POST") return json({ detail: "Дедлайн не ставили в журнале проекта — убирать нечего." }, 422);
    return json({ ...plan, rows: [bare] });
  });
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("709К.1");
  fireEvent.click(sheetRow("709К.1").querySelector(".proj-status-btn")!);
  const menu = await screen.findByRole("menu", { name: "Статус проекта 709К.1" });
  expect(within(menu).queryByRole("menuitemradio", { name: "Отменён" })).toBeNull();
  fireEvent.keyDown(menu, { key: "Escape" });

  fireEvent.click(sheetRow("709К.1").querySelector("td.zg-col-deadline")!);
  fireEvent.click(await screen.findByRole("button", { name: "Убрать дедлайн" }));
  const pop = await screen.findByRole("dialog", { name: "Правка: 709К.1" });
  expect(await within(pop).findByRole("alert")).toHaveTextContent("убирать нечего");
  expect(document.querySelectorAll(".page-head ~ .error-banner")).toHaveLength(0);
});

it("two clicks in the same tick on a mark choice send one request, not two (PP-01)", async () => {
  const payloads: Record<string, unknown>[] = [];
  mockFetch(async (input, init) => {
    const url = String(input);
    if (url === "/api/production/plan/events") { payloads.push(JSON.parse(String(init?.body))); return json({ event: plan.rows[0].events[0] }, 201); }
    return json(plan);
  });
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("708К.4");
  fireEvent.click(sheetRow("708К.4").querySelector<HTMLElement>(".zg-col-in_plan .zg-flag")!);
  const no = screen.getByRole("button", { name: "Нет" });
  fireEvent.click(no);
  fireEvent.click(no);
  await waitFor(() => expect(payloads.length).toBe(1));
  await new Promise((resolve) => setTimeout(resolve, 30));
  expect(payloads.length).toBe(1);
});

const offline = async () => { throw new TypeError("Failed to fetch"); };

it("shows a skeleton while loading, never the empty words (critique P2)", async () => {
  mockFetch(() => new Promise<Response>(() => {}));
  render(<ProductionPlanPage principal={principal} />);
  expect(screen.getAllByRole("status", { name: "Загрузка…" }).length).toBe(1);
  // Плана нет — нет и чисел «Просрочено 0»: полоса исключений рисуется только по прочитанному плану.
  expect(screen.queryByRole("group", { name: "Требуют решения" })).toBeNull();
  fireEvent.click(screen.getByRole("tab", { name: "Загрузка" }));
  expect(screen.getAllByRole("status", { name: "Загрузка…" }).length).toBeGreaterThanOrEqual(3);
  fireEvent.click(screen.getByRole("tab", { name: "План и факт" }));
  expect(screen.getAllByRole("status", { name: "Загрузка…" }).length).toBe(1);
  expect(screen.queryByText(/Проектов в плане нет/)).toBeNull();
  expect(screen.queryByText(/Базовый план не зафиксирован/)).toBeNull();
  expect(screen.queryByText("Сотрудников цеха пока нет.")).toBeNull();
  expect(screen.queryByRole("table", { name: "Загрузка цеха по проектам" })).toBeNull();
});

it("a failed load shows only the error and «Повторить», and the retry brings the plan (critique P2)", async () => {
  let down = true;
  mockFetch(async (input) => {
    if (down) return offline();
    const url = String(input);
    return url === "/api/production/calendar" ? json({ holidays: [], absences: [], shift: {} })
      : url === "/api/production/plan/baseline" ? json({ tolerance_minutes: 60, baseline: null, rows: [] }) : json({ ...plan, rows: [] });
  });
  render(<ProductionPlanPage principal={principal} />);
  const sheetBlock = screen.getByRole("region", { name: "Загрузка цеха" });
  expect(await within(sheetBlock).findByRole("alert")).toHaveTextContent("Нет связи с ERP");
  expect(screen.queryByRole("group", { name: "Требуют решения" })).toBeNull();
  expect(screen.queryByText(/Проектов в плане нет/)).toBeNull();
  expect(screen.queryByText("Сотрудников цеха пока нет.")).toBeNull();

  down = false;
  fireEvent.click(within(sheetBlock).getByRole("button", { name: "Повторить" }));
  // Пустой план — только теперь, после успешного ответа.
  expect(await screen.findByText("Проектов в плане нет — заведите проект в «Проектах».")).toBeInTheDocument();
  expect(within(sheetBlock).queryByRole("alert")).toBeNull();
  down = true;
  fireEvent.click(screen.getByRole("tab", { name: "План и факт" }));
  const baseline = screen.getByRole("region", { name: "План и факт" });
  expect(await within(baseline).findByRole("alert")).toHaveTextContent("Нет связи с ERP");
  expect(within(baseline).queryByRole("button", { name: "Зафиксировать план" })).toBeNull();
  expect(screen.queryByText(/Базовый план не зафиксирован/)).toBeNull();
  down = false;
  fireEvent.click(within(baseline).getByRole("button", { name: "Повторить" }));
  expect(await screen.findByText(/Базовый план не зафиксирован/)).toBeInTheDocument();
});

const written = (field: string, value: string) => ({ id: `w-${field}`, project: "708К.4", occurred_at: "2026-09-22T10:15:00+02:00", who: "Мастер",
  kind: "Отметка плана", blocker: "", text: "", deadline: null, item_index: "", field, value });

it("a write followed by a failed re-read shows the written value, marked «не перечитано», and says so (critique P2)", async () => {
  let posted = false;
  let down = true;
  let posts = 0;
  mockFetch(async (input, init) => {
    const url = String(input);
    if (init?.method === "POST") posts += 1;
    if (url === "/api/production/plan/events") { posted = true; return json({ event: written("kit_checked", "да") }, 201); }
    if (url === "/api/production/plan" && posted) {
      if (down) return offline();
      return json({ ...plan, rows: [{ ...plan.rows[0], sheet: { ...sheet, kit_checked: cell("да", true, "нет") } }] });
    }
    return json(plan);
  });
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("708К.4");
  fireEvent.click(screen.getByLabelText("Комплект проверен · 708К.4: нет"));
  fireEvent.click(screen.getByRole("button", { name: "Да" }));

  const block = screen.getByRole("region", { name: "Загрузка цеха" });
  expect(await within(block).findByRole("alert")).toHaveTextContent("Отметка записана, но план не перечитан");
  // Окно закрылось, а записанное видно в ячейке — второй раз «Да» не нажмут.
  expect(screen.queryByRole("dialog")).toBeNull();
  const flag = screen.getByLabelText("Комплект проверен · 708К.4: да, не перечитано");
  expect(flag).toHaveTextContent("✓");
  expect(flag.closest("td")).toHaveClass("zg-unread", "zg-manual");
  expect(flag.closest("td")!.title).toBe("Отмечено вручную — Мастер, 22.09 10:15. ERP это не считает · не перечитано");
  fireEvent.click(flag);
  expect(screen.getByRole("dialog", { name: "Правка: 708К.4" })).toHaveTextContent("Сейчас да — отмечено вручную");
  expect(within(screen.getByRole("dialog")).getByRole("button", { name: "Да" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));

  down = false;
  fireEvent.click(within(block).getByRole("button", { name: "Повторить" }));
  await waitFor(() => expect(within(block).queryByRole("alert")).toBeNull());
  expect(screen.getByLabelText("Комплект проверен · 708К.4: да").closest("td")).not.toHaveClass("zg-unread");
  expect(posts).toBe(1);
});

it("a deadline written but not re-read shows the new date and names it (critique P2)", async () => {
  let posted = false;
  let posts = 0;
  mockFetch(async (input, init) => {
    const url = String(input);
    if (init?.method === "POST") posts += 1;
    if (url === "/api/production/plan/events") { posted = true; return json({ event: plan.rows[0].events[0] }, 201); }
    if (url === "/api/production/plan" && posted) return offline();
    return json(plan);
  });
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("708К.4");
  fireEvent.click(sheetRow("708К.4").querySelector(".zg-col-deadline")!);
  fireEvent.change(await screen.findByLabelText("Дата дедлайна"), { target: { value: "2026-10-03" } });
  fireEvent.click(screen.getByRole("button", { name: "Поставить дедлайн 03.10.2026" }));
  expect(await within(screen.getByRole("region", { name: "Загрузка цеха" })).findByRole("alert")).toHaveTextContent("Дедлайн записан, но план не перечитан");
  expect(sheetRow("708К.4").querySelector(".zg-col-deadline")).toHaveTextContent("03.10");
  expect(sheetRow("708К.4").querySelector(".zg-col-deadline")).toHaveClass("zg-unread");
  // Старое число дней рядом с новой датой врало бы — пусто, пока сервер не посчитал.
  const left = sheetRow("708К.4").querySelector<HTMLElement>(".zg-col-days_left")!;
  expect(left.textContent).toBe("");
  expect(left.title).toBe("Дни до нового дедлайна не посчитаны · не перечитано");
  expect(left.className).not.toMatch(/\b(late|soon|ok)\b/);
  expect(posts).toBe(1);
});

// Отпуск с сегодняшнего дня на месяц: сетка людей обязана его показать, как только календарь пришёл.
const onLeave = () => {
  const day = (shift: number) => new Date(Date.now() + shift * 864e5).toISOString().slice(0, 10);
  return { holidays: [], shift: {}, absences: [{ operator_id: "u7", from_date: day(-7), to_date: day(30), kind: "отпуск" }] };
};
const shopAnswer = (url: string) => url === "/api/production/calendar" ? json(onLeave())
  : url === "/api/production/tasks" ? json({ tasks: [] })
    : url === "/api/production/operators" ? json({ operators: [{ id: "u7", name: "Отпускник", site: "ЦАР" }] }) : null;
const CALENDAR_WARNING = "Календарь не загружен — отсутствия и праздники не показаны";
const SHIFT_UNKNOWN = "Календарь не загружен — смена, отсутствия и праздники неизвестны";

it.each(["Загрузка по людям", "Загрузка станков"])("«Повторить» in «%s» after a total failure brings back the calendar too (critique P2)", async (name) => {
  let down = true;
  mockFetch(async (input) => down ? offline() : shopAnswer(String(input)) ?? json(plan));
  openTab("load");
  render(<ProductionPlanPage principal={principal} />);
  const retried = screen.getByRole("region", { name });
  const retry = await within(retried).findByRole("button", { name: "Повторить" });
  down = false;
  fireEvent.click(retry);
  const people = screen.getByRole("region", { name: "Загрузка по людям" });
  expect((await within(people).findAllByText("отпуск")).length).toBeGreaterThan(0);
  expect(within(people).queryByText(CALENDAR_WARNING)).toBeNull();
});

it("a calendar that failed alone is named where absences and holidays are drawn, with «Повторить» (critique P2)", async () => {
  let down = true;
  mockFetch(async (input) => {
    const url = String(input);
    if (url === "/api/production/calendar" && down) return offline();
    return shopAnswer(url) ?? json(plan);
  });
  render(<ProductionPlanPage principal={principal} />);
  const sheetBlock = screen.getByRole("region", { name: "Загрузка цеха" });
  // The sheet holds dates only: drawn, with the warning. Hours need the shift: no grid on a default one.
  expect(await within(sheetBlock).findByText(CALENDAR_WARNING)).toBeInTheDocument();
  await waitFor(() => expect(sheetBlock.querySelector(".zg-table")).not.toBeNull());
  fireEvent.click(screen.getByRole("tab", { name: "Загрузка" }));
  const blocks = ["Загрузка по людям", "Загрузка станков"].map((name) => screen.getByRole("region", { name }));
  for (const block of blocks) {
    expect(await within(block).findByText(SHIFT_UNKNOWN)).toBeInTheDocument();
    expect(within(block).queryByRole("button", { name: "неделя →" })).toBeNull();
    expect(block.querySelector("table")).toBeNull();
  }
  down = false;
  fireEvent.click(within(blocks[0]).getByRole("button", { name: "Повторить" }));
  expect((await within(blocks[0]).findAllByText("отпуск")).length).toBeGreaterThan(0);
  for (const block of blocks) {
    expect(within(block).queryByText(/^Календарь не загружен/)).toBeNull();
    expect(within(block).getByRole("button", { name: "неделя →" })).toBeInTheDocument();
  }
  fireEvent.click(screen.getByRole("tab", { name: "План" }));
  expect(screen.queryByText(/^Календарь не загружен/)).toBeNull();
});

it("does not draw the people grid before the calendar answers: nobody on leave looks free (critique P2)", async () => {
  mockFetch(async (input) => String(input) === "/api/production/calendar" ? new Promise<Response>(() => {}) : shopAnswer(String(input)) ?? json(plan));
  openTab("load");
  render(<ProductionPlanPage principal={principal} />);
  const people = await screen.findByRole("region", { name: "Загрузка по людям" });
  expect(within(people).getByRole("status", { name: "Загрузка…" })).toBeInTheDocument();
  expect(within(people).queryByText("Отпускник")).toBeNull();
});

it("after a status-menu write that was not re-read the row shows it, closes the menu and takes no second press", async () => {
  let posts = 0;
  let written = false;
  let down = true;
  let fail!: () => void;
  const held = new Promise<Response>((_resolve, reject) => { fail = () => reject(new TypeError("Failed to fetch")); });
  mockFetch(async (input, init) => {
    const url = String(input);
    if (init?.method === "POST") { posts += 1; written = true; return json({ event: plan.rows[0].events[0] }, 201); }
    if (url === "/api/production/plan" && written && down) return held;
    return json(plan);
  });
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("708К.4");
  const cellOf = (key: string) => sheetRow("708К.4").querySelector<HTMLElement>(`.zg-col-${key}`)!;
  fireEvent.click(cellOf("status").querySelector(".proj-status-btn")!);
  fireEvent.click(await screen.findByRole("menuitem", { name: "Снять СТОП" }));
  // Пока план перечитывается, меню уже не открыть.
  await waitFor(() => expect(cellOf("status").querySelector(".proj-status-btn")).toBeNull());
  fail();
  const block = screen.getByRole("region", { name: "Загрузка цеха" });
  expect(await within(block).findByRole("alert")).toHaveTextContent("Изменение записано, но план не перечитан");
  for (const key of ["status", "blocker", "tc_ready", "kit_picked"]) expect(cellOf(key)).toHaveClass("zg-unread");
  expect(cellOf("blocker").textContent).toBe("—");
  expect(cellOf("status").title).toContain("не перечитано");
  expect(cellOf("status").querySelector(".proj-status-btn")).toBeNull();
  expect(screen.queryByRole("menuitem", { name: "Снять СТОП" })).toBeNull();
  fireEvent.click(cellOf("status").querySelector(".status-chip")!);
  expect(screen.queryByRole("menu")).toBeNull();
  expect(posts).toBe(1);

  down = false;
  fireEvent.click(within(block).getByRole("button", { name: "Повторить" }));
  await waitFor(() => expect(cellOf("status")).not.toHaveClass("zg-unread"));
  expect(cellOf("status").querySelector(".proj-status-btn")).not.toBeNull();
  expect(posts).toBe(1);
});

it("a mark set from the status menu and not re-read shows in its column", async () => {
  let written = false;
  mockFetch(async (input, init) => {
    if (init?.method === "POST") { written = true; return json({ event: plan.rows[0].events[0] }, 201); }
    if (String(input) === "/api/production/plan" && written) return offline();
    return json(plan);
  });
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("708К.4");
  fireEvent.click(sheetRow("708К.4").querySelector(".proj-status-btn")!);
  fireEvent.click(await screen.findByRole("menuitemradio", { name: "КБ: да" }));
  expect(await screen.findByLabelText("Комплект набран · 708К.4: да, не перечитано")).toHaveTextContent("✓");
});

const later = () => {
  let answer!: (value: Response) => void;
  let refuse!: (reason: unknown) => void;
  const promise = new Promise<Response>((done, fail) => { answer = done; refuse = fail; });
  return { promise, answer, refuse };
};
const marked = (kit: ReturnType<typeof cell>) => ({ ...plan, rows: [{ ...plan.rows[0], sheet: { ...sheet, kit_checked: kit } }] });
const setKitChecked = () => {
  fireEvent.click(screen.getByLabelText(/^Комплект проверен · 708К.4/));
  fireEvent.click(screen.getByRole("button", { name: "Да" }));
};

it("while the status menu is sending, a cell of the same row writes nothing (review #1608)", async () => {
  const post = later();
  let posts = 0;
  mockFetch(async (input, init) => {
    if (init?.method === "POST") { posts += 1; return posts === 1 ? post.promise : json({ event: plan.rows[0].events[0] }, 201); }
    return json(plan);
  });
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("708К.4");
  fireEvent.click(sheetRow("708К.4").querySelector(".proj-status-btn")!);
  fireEvent.click(await screen.findByRole("menuitemradio", { name: "КБ: да" }));
  fireEvent.click(screen.getByLabelText("Комплект набран · 708К.4: нет"));
  const yes = screen.getByRole("button", { name: "Да" });
  expect(yes).toBeDisabled();
  fireEvent.click(yes);
  expect(posts).toBe(1);
  post.answer(json({ event: plan.rows[0].events[0] }, 201));
  await waitFor(() => expect(yes).not.toBeDisabled());
  expect(posts).toBe(1);
});

// Порядок: запись без перечитывания → «Повторить» (чтение задержано) → ещё запись со своим чтением → ответ старого.
async function retryOvertakenByAWrite(newer: () => Promise<Response>) {
  const held = later();
  let planReads = 0;
  mockFetch(async (input, init) => {
    if (init?.method === "POST") return json({ event: plan.rows[0].events[0] }, 201);
    if (String(input) !== "/api/production/plan") return json(plan);
    planReads += 1;
    if (planReads === 1) return json(plan);
    if (planReads === 2) return offline();
    return planReads === 3 ? held.promise : newer();
  });
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("708К.4");
  fireEvent.click(sheetRow("708К.4").querySelector(".zg-col-deadline")!);
  fireEvent.change(await screen.findByLabelText("Дата дедлайна"), { target: { value: "2026-10-03" } });
  fireEvent.click(screen.getByRole("button", { name: "Поставить дедлайн 03.10.2026" }));
  const block = screen.getByRole("region", { name: "Загрузка цеха" });
  fireEvent.click(await within(block).findByRole("button", { name: "Повторить" }));
  setKitChecked();
  await waitFor(() => expect(planReads).toBe(4));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  return { block, held };
}
const settled = () => new Promise((resolve) => setTimeout(resolve, 30));

it("a stale failure of an older read says nothing over the newer plan (review #1608)", async () => {
  const { block, held } = await retryOvertakenByAWrite(async () => json(marked(cell("да", true, "нет"))));
  held.refuse(new TypeError("Failed to fetch"));
  await settled();
  expect(within(block).queryByRole("alert")).toBeNull();
  expect(screen.getByLabelText("Комплект проверен · 708К.4: да")).toHaveTextContent("✓");
});

it("an older answer does not overwrite the newer plan (review #1608)", async () => {
  const { held } = await retryOvertakenByAWrite(async () => json(marked(cell("да", true, "нет"))));
  held.answer(json(plan));
  await settled();
  expect(screen.getByLabelText("Комплект проверен · 708К.4: да")).toHaveTextContent("✓");
});

it("an older answer does not clear «не перечитано» after the newer read failed (review #1608)", async () => {
  const { block, held } = await retryOvertakenByAWrite(offline);
  held.answer(json(plan));
  await settled();
  expect(screen.getByLabelText("Комплект проверен · 708К.4: да, не перечитано")).toHaveTextContent("✓");
  expect(within(block).getByRole("alert")).toHaveTextContent("Отметка записана, но план не перечитан");
  // Обе неперечитанные записи на месте.
  expect(sheetRow("708К.4").querySelector(".zg-col-deadline")).toHaveClass("zg-unread");
});

it.each([["перечитан", false], ["не перечитан", true]])("gives the focus back to the status cell after a menu write (план %s)", async (_name, fails) => {
  let written = false;
  mockFetch(async (input, init) => {
    if (init?.method === "POST") { written = true; return json({ event: plan.rows[0].events[0] }, 201); }
    if (String(input) === "/api/production/plan" && written && fails) return offline();
    return json(plan);
  });
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("708К.4");
  fireEvent.click(sheetRow("708К.4").querySelector(".proj-status-btn")!);
  const item = await screen.findByRole("menuitem", { name: "Снять СТОП" });
  item.focus();
  fireEvent.click(item);
  const status = () => sheetRow("708К.4").querySelector<HTMLElement>(".zg-col-status")!;
  await waitFor(() => expect(document.activeElement).toBe(fails ? status() : status().querySelector(".proj-status-btn")));
});

// ── Критика 22.12 (L4): сначала исключения, вкладки, один набор проектов ──
const forecastRow = (project: string, over: Record<string, unknown> = {}) => ({
  project, customer: "ООО «Вне реестра»", deadline: "2026-10-16", hours: 40, by_site: { "не распределено": 40 }, by_kind: { "Монтаж": 40 }, ready: "2026-11-09",
  status: "не успевает", slack_days: -24, order: 1,
  kbs: [{ index: "КБ1", name: "Жгут", run: 10, done: 0, done_source: "", remaining: 10, hours: 40, unit_hours: 4, site: "не распределено", site_note: "", by_kind: {} }], ...over,
});
const workloadOf = (projects: unknown[], over: Record<string, unknown> = {}) => ({
  today: "2026-09-22", horizon_to: "2027-09-28", shift_hours: 8, sites: ["ЦАР", "ЖУК"], unassigned: "не распределено", shop: "Весь цех", kinds: ["Монтаж"], people: { "ЦАР": 2, "ЖУК": 0 },
  projects, bottlenecks: [], no_run: [], no_etk: [], outside: [],
  weeks: [{ start: "2026-09-21", end: "2026-09-27", sites: {
    "ЦАР": { capacity: 64, demand: 5, planned: 5, kinds: {} }, "ЖУК": { capacity: 0, demand: 0, planned: 0, kinds: {} },
    "не распределено": { capacity: 0, demand: 110, planned: 59, kinds: {} }, "Весь цех": { capacity: 64, demand: 115, planned: 64, kinds: {} } } }], ...over,
});
const exceptional: ProductionPlanResult = { ...plan, rows: [
  row({ project: "701К.1", customer: "Альфа", days_left: null, work_days_left: null, deadline: null }),
  row({ project: "702К.1", customer: "Бета", days_left: -2, work_days_left: -1, deadline: "2026-09-20" }),
  row({ project: "703К.1", customer: "Гамма", days_left: 5, work_days_left: 3, deadline: "2026-09-27", blocker: { type: "СТОП", text: "оплата", since: "2026-09-21T09:00:00+02:00", who: "Мастер" } }),
  row({ project: "705К.1", customer: "Эпсилон", terminal: true, stage: "Отменён", deadline: null }),
  row({ project: "706К.1", customer: "Зета", stage: "Отгружено", deadline: "2026-09-01", days_left: -21 }),
] };
function withWorkload(answer: () => Response | Promise<Response>, rows: ProductionPlanResult = exceptional) {
  const sent: Array<[string, string]> = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    sent.push([(init?.method ?? "GET").toUpperCase(), path]);
    if (path === "/api/production/workload") return answer();
    if (path === "/api/production/calendar") return json({ holidays: [], absences: [], shift: {} });
    if (path === "/api/production/tasks") return json({ tasks: [], next_cursor: null });
    if (path === "/api/production/operators") return json({ operators: [{ id: "a", name: "Алексеева А.", site: "ЦАР" }] });
    if (path.startsWith("/api/production/machine-load")) return json({ detail: "нет данных" }, 404);
    if (MOVED.some((moved) => path.startsWith(moved))) return json({ detail: "нет данных" }, 404);
    return json(rows);
  });
  return sent;
}
const strip = () => screen.getByRole("group", { name: "Требуют решения" });
const chips = () => Array.from(strip().querySelectorAll(".plp-ex")).map((item) => item.textContent);

it("counts what needs a decision above the sheet; a number filters the rows, shows the reason and the action (P3)", async () => {
  withWorkload(async () => json(workloadOf([forecastRow("703К.1"), forecastRow("999К.4", { outside_registry: true })])));
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByRole("button", { name: /вне реестра/ });
  // Отгруженные и закрытые решения не требуют: 706К.1 с прошедшим сроком и 705К.1 без срока не в счёт.
  expect(chips()).toEqual(["Просрочено 1", "Не успевают 1", "Стоят 1", "Без срока 1", "Загрузка недели 180 % →"]);
  fireEvent.click(within(strip()).getByRole("button", { name: "Просрочено 1" }));
  await waitFor(() => expect(projects()).toEqual(["702К.1"]));
  expect(new URLSearchParams(window.location.search).get("show")).toBe("overdue");
  expect(sheetRow("702К.1").querySelector(".zg-why-text")?.textContent).toBe("Срок прошёл: 1 раб. день");
  // Действие открывает то же окно «Дедлайн»; ничего не записано.
  fireEvent.click(screen.getByRole("button", { name: "Перенести срок · 702К.1" }));
  expect(screen.getByRole("dialog", { name: "Правка: 702К.1" })).toHaveTextContent("Дедлайн");
  fireEvent.keyDown(window, { key: "Escape" });
  fireEvent.click(within(strip()).getByRole("button", { name: "Без срока 1" }));
  expect(projects()).toEqual(["701К.1"]);
  expect(screen.getByRole("button", { name: "Задать срок · 701К.1" })).toBeInTheDocument();
  fireEvent.click(within(strip()).getByRole("button", { name: "Стоят 1" }));
  expect(sheetRow("703К.1").querySelector(".zg-why-text")?.textContent).toBe("СТОП: оплата");
  fireEvent.click(screen.getByRole("button", { name: "Снять блокер… · 703К.1" }));
  expect(screen.getByRole("dialog", { name: "Правка: 703К.1" })).toHaveTextContent("Снять блокер");
  fireEvent.keyDown(window, { key: "Escape" });
  fireEvent.click(screen.getByRole("button", { name: "Показать все 3" }));
  expect(projects()).toEqual(["702К.1", "703К.1", "701К.1"]);
  expect(window.location.search).not.toContain("show");
});

it("the sheet stays the registry's projects; one line under it names the rest and opens them in «Загрузка» (P5, decision 10.12)", async () => {
  withWorkload(async () => json(workloadOf([forecastRow("999К.4", { outside_registry: true }), forecastRow("998К.1", { outside_registry: true, status: "в срок" }), forecastRow("702К.1", { deadline: "2026-09-20" })], { no_etk: ["701К.1"] })));
  render(<ProductionPlanPage principal={principal} />);
  const line = await screen.findByRole("button", { name: "В листе 3 проекта. Ещё 2 проекта вне реестра учтены в загрузке, из них не успевают: 1 →" });
  expect(document.querySelector(".page-count")?.textContent).toBe("3");
  await waitFor(() => expect(projects()).toEqual(["702К.1", "703К.1", "701К.1"]));
  // Число полосы — только проекты листа: 999К.4 назван строкой ниже.
  expect(chips()).toContain("Не успевают 1");
  fireEvent.click(line);
  const table = screen.getByRole("region", { name: "Проекты: часы и прогноз" });
  expect(within(table).getByRole("button", { name: /^Нет в реестре/ })).toHaveAttribute("aria-pressed", "true");
  const shown = () => Array.from(table.querySelectorAll("tbody tr td:first-child b")).map((item) => item.textContent);
  expect(shown()).toEqual(["999К.4", "998К.1"]);
  // Таблица стоит первой: ради неё и пришли.
  expect(table.compareDocumentPosition(screen.getByRole("region", { name: "Загрузка по людям" })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(document.querySelector(".wl-summary")).toHaveTextContent("проектов: 5 = 3 в листе плана + 2 вне реестра");
  // Нажали здесь другой отбор и пришли по ссылке снова — опять «Нет в реестре», а не прошлый отбор (ревью #1640).
  fireEvent.click(within(table).getByRole("button", { name: /^В срок/ }));
  expect(shown()).toEqual(["998К.1"]);
  fireEvent.click(screen.getByRole("tab", { name: "План" }));
  fireEvent.click(screen.getByRole("button", { name: /вне реестра/ }));
  expect(within(screen.getByRole("region", { name: "Проекты: часы и прогноз" })).getByRole("button", { name: /^Нет в реестре/ })).toHaveAttribute("aria-pressed", "true");
  // Отбор по ссылке не остаётся личным выбором: со вкладки открывается вся таблица.
  fireEvent.click(screen.getByRole("tab", { name: "План" }));
  fireEvent.click(screen.getByRole("tab", { name: "Загрузка" }));
  const all = screen.getByRole("region", { name: "Проекты: часы и прогноз" });
  expect(within(all).getByRole("button", { name: /^Все/ })).toHaveTextContent("5");
  const row = (project: string) => within(all).getAllByRole("row").find((item) => item.textContent?.includes(project))!;
  expect(Array.from(row("999К.4").querySelectorAll("td")).map((cell) => cell.textContent)).toContain("нет");
  expect(row("701К.1")).toHaveTextContent("без ЭТК");
  expect(row("703К.1")).toHaveTextContent("работы нет");
});

it("«Часы проекта» opens «Загрузка» with the project's window", async () => {
  withWorkload(async () => json(workloadOf([forecastRow("701К.9", { deadline: "2026-10-16" })])), { ...plan, rows: [row({ project: "701К.9", deadline: "2026-10-16", days_left: 24 })] });
  render(<ProductionPlanPage principal={principal} />);
  fireEvent.click(await screen.findByRole("button", { name: "Часы проекта · 701К.9" }));
  expect(screen.getByRole("tab", { name: "Загрузка" })).toHaveAttribute("aria-selected", "true");
  const card = screen.getByRole("dialog", { name: "Часы проекта 701К.9" });
  expect(within(card).getByRole("table", { name: "КБ проекта 701К.9" })).toBeInTheDocument();
});

it("the hours nobody holds stand as their own row under the people, with the shop's free hours (P5)", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-09-22T10:00:00+02:00"));
  try {
    withWorkload(async () => json(workloadOf([])));
    openTab("load");
    render(<ProductionPlanPage principal={principal} />);
    const people = await screen.findByRole("region", { name: "Загрузка по людям" });
    const loose = await waitFor(() => { const found = people.querySelector(".pl-loose"); expect(found).not.toBeNull(); return found!; });
    expect(Array.from(loose.querySelectorAll("td")).map((item) => [item.textContent, item.colSpan, item.className])).toEqual([
      ["110 ч · у людей свободно 59 ч", 7, "pl-loose-week over"], ["—", 7, "pl-loose-week"]]);
    // Никто не назначен — это сказано словами, но часы цеха не пропадают.
    expect(people).toHaveTextContent("никто не назначен");
  } finally { vi.useRealTimers(); }
});

it("a failed forecast is named, never shown as «Не успевают 0»; the retry brings it (P3, P2)", async () => {
  let down = true;
  withWorkload(async () => down ? json({ detail: "сбой" }, 500) : json(workloadOf([forecastRow("702К.1", { deadline: "2026-09-20" })])));
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("702К.1");
  await waitFor(() => expect(chips()).toEqual(["Просрочено 1", "Не успевают —", "Стоят 1", "Без срока 1", "Загрузка недели — →"]));
  expect(within(strip()).getByRole("alert")).toHaveTextContent("Прогноз не загружен");
  down = false;
  fireEvent.click(within(strip()).getByRole("button", { name: "Повторить" }));
  await waitFor(() => expect(chips()).toContain("Не успевают 1"));
  // Срок уже прошёл: причина строки в этом отборе — прошедший срок, а не пустая ячейка.
  fireEvent.click(within(strip()).getByRole("button", { name: "Не успевают 1" }));
  expect(sheetRow("702К.1").querySelector(".zg-why-text")?.textContent).toBe("Срок прошёл: 1 раб. день");
});

it("an old answer without the new fields still draws the strip and the sheet; a foreign workload answer is a failure, not zeros", async () => {
  const bare = { ...row({ project: "707К.1", deadline: "2026-09-20", days_left: -2 }), work_days_left: undefined, group: undefined, calendar: undefined, sheet: undefined };
  withWorkload(async () => json({ detail: "старый сервер" }), { ...plan, rows: [bare] } as ProductionPlanResult);
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("707К.1");
  expect(sheetRow("707К.1").querySelector(".zg-why-text")?.textContent).toBe("Срок прошёл: 2 дн. назад");
  expect(sheetRow("707К.1").querySelector(".zg-col-launch")?.textContent).toBe("—");
  await waitFor(() => expect(chips()).toContain("Не успевают —"));
});

it("the tabs work from the keyboard, live in the address and keep the sheet's search (P4)", async () => {
  withWorkload(async () => json(workloadOf([])));
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("702К.1");
  fireEvent.change(screen.getByLabelText("Поиск проекта"), { target: { value: "бет" } });
  const tablist = screen.getByRole("tablist", { name: "Разделы плана" });
  fireEvent.keyDown(within(tablist).getByRole("tab", { name: "План" }), { key: "ArrowRight" });
  expect(within(tablist).getByRole("tab", { name: "Загрузка" })).toHaveFocus();
  expect(new URLSearchParams(window.location.search).get("tab")).toBe("load");
  expect(screen.queryByRole("region", { name: "Загрузка цеха" })).toBeNull();
  fireEvent.keyDown(within(tablist).getByRole("tab", { name: "Загрузка" }), { key: "Home" });
  expect(window.location.search).not.toContain("tab=");
  expect(projects()).toEqual(["702К.1"]);
  expect(screen.getByLabelText("Поиск проекта")).toHaveValue("бет");
});

// ── Ревью #1640 ──
it("a new deadline re-reads the forecast: the project leaves «Не успевают» together with «Просрочено» (review #1640)", async () => {
  let deadline = "2026-09-20";
  const line = () => ({ ...plan, rows: [row({ project: "702К.1", deadline, days_left: deadline < "2026-09-22" ? -2 : 60, work_days_left: deadline < "2026-09-22" ? -1 : 43 })] });
  const asked: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    asked.push(`${(init?.method ?? "GET").toUpperCase()} ${path}`);
    if (path === "/api/production/plan/events") { deadline = (JSON.parse(String(init!.body)) as { deadline: string }).deadline; return json({ event: null }, 201); }
    if (path === "/api/production/workload") return json(workloadOf([forecastRow("702К.1", deadline < "2026-09-22" ? { deadline } : { deadline, status: "в срок", ready: "2026-11-09", slack_days: 12 })]));
    if (path === "/api/production/calendar") return json({ holidays: [], absences: [], shift: {} });
    return json(line());
  });
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("702К.1");
  await waitFor(() => expect(chips().slice(0, 2)).toEqual(["Просрочено 1", "Не успевают 1"]));
  fireEvent.click(screen.getByRole("button", { name: "Перенести срок · 702К.1" }));
  fireEvent.change(screen.getByLabelText("Дата дедлайна"), { target: { value: "2026-11-21" } });
  fireEvent.click(screen.getByRole("button", { name: "Поставить дедлайн 21.11.2026" }));
  await waitFor(() => expect(chips().slice(0, 2)).toEqual(["Просрочено 0", "Не успевают 0"]));
  expect(sheetRow("702К.1").querySelector(".zg-col-reason")?.textContent).toBe("—");
  expect(asked.filter((call) => call === "GET /api/production/workload")).toHaveLength(2);
});

it("«?show=late» waits for the forecast and names its failure, never «проектов нет» (review #1640, P2)", async () => {
  window.history.replaceState({}, "", "/?section=prodplan&show=late");
  let answer!: (response: Response) => void;
  let tries = 0;
  withWorkload(() => ++tries === 1 ? new Promise<Response>((done) => { answer = done; }) : json(workloadOf([forecastRow("702К.1", { deadline: "2026-09-20" })])));
  render(<ProductionPlanPage principal={principal} />);
  const block = screen.getByRole("region", { name: "Загрузка цеха" });
  expect(await within(block).findByText("Считаю прогноз…")).toBeInTheDocument();
  expect(screen.queryByText(/проектов нет/)).toBeNull();
  answer(json({ detail: "сбой" }, 500));
  expect(await within(block).findByRole("alert")).toHaveTextContent("Прогноз не загружен");
  expect(screen.queryByText(/проектов нет/)).toBeNull();
  // Отказ назван один раз: в листе, без второй такой же строки над ним.
  expect(screen.getAllByRole("alert")).toHaveLength(1);
  fireEvent.click(within(block).getByRole("button", { name: "Повторить" }));
  await waitFor(() => expect(projects()).toEqual(["702К.1"]));
});

it("without «Ресурсное планирование» a link with «?show=late» shows the whole sheet", async () => {
  window.history.replaceState({}, "", "/?section=prodplan&show=late");
  mockFetch(async () => json(exceptional));
  render(<ProductionPlanPage principal={{ ...principal, roles: ["viewer"], access_level: "viewer", permissions: { prodplan: "view" } }} />);
  await screen.findByText("702К.1");
  expect(projects()).toEqual(["702К.1", "703К.1", "701К.1"]);
  expect(chips()).toEqual(["Просрочено 1", "Стоят 1", "Без срока 1"]);
});

it("the numbers follow the search: a press shows exactly as many rows (review #1640)", async () => {
  withWorkload(async () => json(workloadOf([])));
  render(<ProductionPlanPage principal={principal} />);
  await screen.findByText("702К.1");
  fireEvent.change(screen.getByLabelText("Поиск проекта"), { target: { value: "альфа" } });
  await waitFor(() => expect(chips().slice(0, 4)).toEqual(["Просрочено 0", "Не успевают 0", "Стоят 0", "Без срока 1"]));
  fireEvent.click(within(strip()).getByRole("button", { name: "Без срока 1" }));
  expect(projects()).toEqual(["701К.1"]);
});

it("«Загрузка» says when the plan itself did not load, and a shipped project is neither late nor «без часов» there (review #1640)", async () => {
  let down = true;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/production/workload") return json(workloadOf([forecastRow("706К.1", { deadline: "2026-09-01" }), forecastRow("702К.1", { deadline: "2026-09-20" })], { no_etk: ["701К.1", "720К.1"] }));
    if (path === "/api/production/calendar") return json({ holidays: [], absences: [], shift: {} });
    if (path === "/api/production/tasks") return json({ tasks: [], next_cursor: null });
    if (path === "/api/production/operators") return json({ operators: [] });
    if (path.startsWith("/api/production/machine-load")) return json({ detail: "нет данных" }, 404);
    return down ? json({ detail: "сбой" }, 500) : json({ ...exceptional, rows: [...exceptional.rows, row({ project: "720К.1", stage: "Отгружено" })] });
  });
  openTab("load");
  render(<ProductionPlanPage principal={principal} />);
  const alert = await screen.findByText(/^План не загружен/);
  down = false;
  fireEvent.click(within(alert.closest<HTMLElement>("[role=alert]")!).getByRole("button", { name: "Повторить" }));
  await waitFor(() => expect(document.querySelector(".wl-summary")).toHaveTextContent("проектов: 4 = 3 в листе плана + 1 уже отгружен, часы остались · без часов: 2 · не успевают: 1"));
  expect(screen.queryByText(/^План не загружен/)).toBeNull();
  const table = screen.getByRole("region", { name: "Проекты: часы и прогноз" });
  expect(table).not.toHaveTextContent("720К.1");
  expect(within(table).getAllByRole("row").find((item) => item.textContent?.includes("706К.1"))).toHaveTextContent("отгружен");
  fireEvent.click(screen.getByRole("tab", { name: "План" }));
  await screen.findByText("702К.1");
  expect(chips()).toContain("Не успевают 1");
});

it("a status write re-reads the forecast too: lifting a blocker updates «Не успевают» and «Стоят» (review #1640)", async () => {
  let blocked = true;
  const asked: string[] = [];
  const held = () => ({ ...plan, rows: [row({ project: "703К.1", deadline: "2026-10-16", days_left: 24, blocker: blocked ? { type: "СТОП", text: "оплата", since: "2026-09-21T09:00:00+02:00", who: "Мастер" } : null })] });
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    asked.push(`${(init?.method ?? "GET").toUpperCase()} ${path}`);
    if (path === "/api/production/plan/events") { blocked = false; return json({ event: null }, 201); }
    if (path === "/api/production/workload") return json(workloadOf([forecastRow("703К.1", blocked ? {} : { status: "в срок", ready: "2026-10-10", slack_days: 6 })]));
    if (path === "/api/production/calendar") return json({ holidays: [], absences: [], shift: {} });
    return json(held());
  });
  render(<ProductionPlanPage principal={principal} />);
  await waitFor(() => expect(chips().slice(1, 3)).toEqual(["Не успевают 1", "Стоят 1"]));
  fireEvent.click(await screen.findByRole("button", { name: "Снять блокер… · 703К.1" }));
  fireEvent.click(screen.getByRole("button", { name: "Снять СТОП" }));
  await waitFor(() => expect(chips().slice(1, 3)).toEqual(["Не успевают 0", "Стоят 0"]));
  expect(asked.filter((call) => call === "GET /api/production/workload")).toHaveLength(2);
});
