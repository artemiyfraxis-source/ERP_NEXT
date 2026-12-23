import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ProductionPage, clock, etkRevisionNotice, goodPrefill, workedSeconds } from "./ProductionPage";
import { removalChanges } from "./masterBoardModel";
import type { Principal, ProductionOperation, ProductionTask, TaskMachineAction } from "./api";
import { machineLink } from "./ProjectEtk";
import { resetOpenDowntimes } from "./downtimeApi";
import { captureQueueRefresh } from "./test/queueRefresh";
import { etkSheetFullMode } from "./test/etkFullMode";
import { addDays, shopToday, shopWallMoment } from "./serverTime";

const principal: Principal = {
  user: {
    id: "10000000-0000-0000-0000-000000000001",
    email: "master@example.test",
    name: "Мастер",
    department: "Производство",
  },
  roles: ["foreman"],
  access_level: "foreman",
  permissions: { production: "edit" },
};

const task: ProductionTask = {
  id: "70000000-0000-0000-0000-000000000001",
  number: "ПЗ-0001",
  version: 2,
  created_at: "2026-09-22T09:00:00+02:00",
  project: "591K.3",
  item: "591K.3.КБ1",
  name: "Жгут",
  quantity: 10,
  fulfillment_request_id: null,
  deadline: "2026-10-01",
  status: "Запущено",
  launched_by: "Мастер",
  planned_start: "2026-09-22T09:00:00+02:00",
  planned_finish: "2026-09-22T09:12:00+02:00",
  assigned: 1,
  operations: [{
    id: "71000000-0000-0000-0000-000000000001",
    position: 1,
    code: "OP-01",
    stage: "Разделка",
    description: "Подготовить кабель",
    seconds_per_unit: "60",
    setup_seconds: "120",
    norm_seconds: 720,
    operator_ids: ["10000000-0000-0000-0000-000000000002"],
    planned_start: "2026-09-22T09:00:00+02:00",
    planned_finish: "2026-09-22T09:12:00+02:00",
    assigned_by: "Мастер",
  }],
};

function json(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

// Окно ЭТК монтажника открывается «У станка»; тесты ниже проверяют прежнюю карточку — «Полный по СТО» (etkTask.test.tsx — «У станка»).
etkSheetFullMode();

afterEach(() => { vi.restoreAllMocks(); resetOpenDowntimes(); window.history.replaceState({}, "", "/"); });

/** Редизайн 10.12: подробности работы (план, срок, «вместе с», норма) — в окне ЭТК, которое открывает название работы. */
async function openJob(name: string | RegExp) {
  fireEvent.click((await screen.findAllByRole("button", { name }))[0]);
  return screen.findByRole("dialog", { name: /^(ЭТК|Инструкция): / });
}
/** Работы очереди: полоса «Сейчас» и строки таблиц «Дальше» / «Выполнено». */
const jobs = () => document.querySelectorAll(".mo-now, .mo-now-group, .mo-row");

const connectedAction: TaskMachineAction = {
  etk_position: 2, equipment_id: "equipment-uuid", inventory_number: "ОБ.019", display_name: "Резка кабеля", model: "Станок резки",
  card_kind: "ob019", connectivity: { state: "ok", fresh: true, last_seen: null },
  open_permitted: true, load_permitted: true, can_open: true, can_load: true, blocker: null,
  source: { kind: "generic", task_id: task.id, operation_id: task.operations[0].id, etk_position: 2, queue_kind: "machine" },
};

it("exports the exact equipment URL contract and adds load only explicitly", () => {
  const action = { ...connectedAction, task_id: "task + /", operation_id: "operation & =" };
  const open = new URL(machineLink(action), "https://erp.test");
  expect(Object.fromEntries(open.searchParams)).toEqual({ section: "machines", equipment: "equipment-uuid", task: action.task_id,
    operation: action.operation_id, etk_position: "2" });
  expect(new URL(machineLink(action, true), open).searchParams.get("load")).toBe("1");
});

it("discovers machines only after opening the instruction, maps duplicate codes by position and shows blockers inline", async () => {
  const seen: { path: string; method: string }[] = [];
  const operation = { ...task.operations[0], etk_ops: [{ position: 2, code: "SAME" }, { position: 1, code: "SAME" }] };
  const card = { id: "issued-card", version: 1, revision: 1, status: "Выдана", project: task.project, item_index: "КБ1",
    document: { operations: [{ position: 1, code: "SAME", title: "Проверить кабель" }, { position: 2, code: "SAME", title: "Нарезать кабель" }] } };
  const actions = { task_id: task.id, operation_id: operation.id, task_version: task.version, actions: [connectedAction,
    { ...connectedAction, etk_position: 1, equipment_id: "offline-unit", inventory_number: "ОБ.099", card_kind: "ob099", can_load: false,
      connectivity: { state: "offline", fresh: false, last_seen: null }, blocker: "Станок не на связи" }] };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input); seen.push({ path, method: init?.method || "GET" });
    if (path === "/api/production/my") return json({ tasks: [{ ...task, operations: [operation] }] });
    if (path === "/api/production/my/execution") return json({ session: null, boxes: [] });
    if (path.endsWith("/etk")) return json({ card, focus: { positions: [2, 1] } });
    if (path.endsWith("/machine-actions")) return json(actions);
    if (path.endsWith("/etk/units")) return json({ units: [] });
    return json({ items: [], boxes: [] });
  });
  render(<ProductionPage principal={fitter} mine />);
  await screen.findByRole("button", { name: "Инструкция" });
  expect(seen.some(({ path }) => path.includes("/etk"))).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Инструкция" }));
  const table = await within(await screen.findByRole("region", { name: "Список операций задания" })).findByRole("table");
  await within(table).findByText("Станок не на связи");
  expect(within(table).getAllByRole("columnheader").map((cell) => cell.textContent?.trim())).toEqual([
    "№", "Операция", "Станок / модель", "Конкретный станок", "Связь", "Действие",
  ]);
  expect(within(table).getAllByRole("row").slice(1).map((row) => within(row).getAllByRole("cell")[0].textContent)).toEqual(["2", "1"]);
  expect(within(table).getAllByRole("link", { name: "Открыть станок" })).toHaveLength(2);
  expect(within(table).getAllByRole("link", { name: "Загрузить в станок" })).toHaveLength(1);
  const load = new URL(within(table).getByRole("link", { name: "Загрузить в станок" }).getAttribute("href")!, "https://erp.test");
  expect(Object.fromEntries(load.searchParams)).toEqual({ section: "machines", equipment: "equipment-uuid", task: task.id,
    operation: operation.id, etk_position: "2", load: "1" });
  fireEvent.click(within(table).getByRole("button", { name: "Проверить кабель" }));
  expect(screen.getByRole("heading", { name: /Проверить кабель/ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Править операцию" })).toBeNull();
  expect(seen.filter(({ path }) => path.endsWith("/machine-actions"))).toHaveLength(1);
  expect(seen.every(({ method }) => method === "GET")).toBe(true);
});

it("keeps the instruction readable when machine discovery fails", async () => {
  fitterFetch(task, (path) => {
    if (path.endsWith("/machine-actions")) return new Response(JSON.stringify({ detail: "Связь с оборудованием недоступна" }), { status: 503 });
    if (path.endsWith("/etk")) return json({ card: { id: "issued", revision: 1, document: { operations: [{ position: 1, title: "Разделка кабеля" }] } }, focus: { position: 1 } });
    return null;
  });
  render(<ProductionPage principal={fitter} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "ЭТК" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Связь с оборудованием недоступна");
  expect(screen.getByRole("heading", { name: /Разделка кабеля/ })).toBeInTheDocument();
  expect(screen.queryByRole("link", { name: "Загрузить в станок" })).toBeNull();
});

it.each([["port_busy", "Порт занят"], ["no_plc", "Нет связи с контроллером"], ["no_service", "Служба связи недоступна"]])(
  "shows %s and suppresses loading while viewing another employee read-only", async (state, label) => {
    const viewer: Principal = { ...fitter, permissions: { myops: "edit", production: "view" } };
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const path = String(input);
      if (path === "/api/production/operators") return json({ operators: [{ id: "employee", name: "Петров", site: "ЦАР" }] });
      if (path.includes("/my/execution")) return json({ session: null, boxes: [] });
      if (path.endsWith("/machine-actions")) return json({ task_id: task.id, operation_id: task.operations[0].id, actions: [
        { ...connectedAction, etk_position: 1, connectivity: { state, fresh: true, last_seen: null } },
      ] });
      if (path.endsWith("/etk")) return json({ card: { id: "issued", revision: 1, document: { operations: [{ position: 1, title: "Разделка кабеля" }] } }, focus: { position: 1 } });
      if (path.startsWith("/api/production/my") && !path.includes("/tasks/")) return json({ tasks: [task], can_act: false });
      return json({ items: [], units: [] });
    });
    render(<ProductionPage principal={viewer} mine />);
    fireEvent.change(await screen.findByRole("combobox", { name: "Сотрудник" }), { target: { value: "employee" } });
    await screen.findByText("Вид сотрудника Петров — только просмотр");
    fireEvent.click(screen.getByRole("button", { name: "ЭТК" }));
    expect(await screen.findByText(label)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Открыть станок" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Загрузить в станок" })).toBeNull();
  },
);

// Карточка задания открывается ссылкой `?task=` (из полосы Ганта — «Открыть задание»).
function openTaskLink(taskId: string) {
  window.history.replaceState({}, "", `/?task=${taskId}`);
}
function masterFetch(extra: (path: string, init?: RequestInit) => Response | null, tasks: ProductionTask[] = []) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const handled = extra(path, init);
    if (handled) return handled;
    if (path.includes("/operations/") && path.includes("/resources?")) return json({ enabled: false });
    if (path === "/api/production/board/resources") return json({ items: JSON.parse(String(init?.body)).items.map((_: unknown, index: number) => ({ index, resources: null })) });
    if (path === "/api/production/tasks") return json({ tasks, next_cursor: null });
    if (path.startsWith("/api/production/today")) return json({ today: "2026-09-22", now: "2026-09-22T08:00:00", working_day: true, shift: { start: "09:00", finish: "17:30" }, site: "ЦАР", sites: ["ЦАР", "ЖУК"], can_switch: true, people: [], plan: [], handed: [], overdue: { operations: [], tasks: [], projects: [] }, stuck: [] });
    if (path.startsWith("/api/techcards/kitsets")) return json({ items: [], statuses: [] });
    if (path === "/api/production/launchable") return json({ items: [] });
    if (path.startsWith("/api/production/board?")) return json({ project: "591K.3", tasks: [], future: [], skipped: [] });
    if (path.startsWith("/api/production/plan")) return json({ rows: [] });
    if (path === "/api/production/operators") return json({ operators: [
      { id: "10000000-0000-0000-0000-000000000002", name: "Оператор", site: "ЦАР" },
      { id: "10000000-0000-0000-0000-000000000003", name: "Новичок", site: "ЦАР" },
    ] });
    if (path === "/api/production/boxes") return json({ boxes: [] });
    if (path === "/api/production/defects") return json({ defects: [] });
    if (path === "/api/production/instruments") return json({ instruments: [] });
    if (path === "/api/production/qc/rejections") return json({ rejections: [] });
    if (path === "/api/production/calendar") return json({ holidays: [], absences: [] });
    if (path === "/api/production/skills") return json({
      skills: [{ operator_id: "10000000-0000-0000-0000-000000000002", operation_code: "OP-01", allowed: true, stars: 3, coefficient: "1.2" }],
      operation_codes: [{ code: "OP-01", name: "Разделка" }, { code: "OP-02", name: "Сборка" }],
    });
    if (path === "/api/issues") return json({ requests: [], next_cursor: null });
    throw new Error(`Unexpected request: ${path}`);
  });
}

it("shows tasks on a Gantt, operation fact, and assigns with a server preview and admission tags", async () => {
  const bodies: unknown[] = [];
  const withFact: ProductionTask = { ...task, operations: [{
    ...task.operations[0], fact: { good: "6", defect: "1", processed: "7" }, state: "в работе", wip: { ok: "4", closed: "2" },
  }] };
  masterFetch((path, init) => {
    if (path.endsWith("/assign") && init?.method === "POST") {
      const body = JSON.parse(String(init.body));
      bodies.push(body);
      return json({ task: withFact, warnings: [], dry: body.dry, plan: {
        start: "2026-09-22T09:00:00+02:00", finish: "2026-09-22T10:00:00+02:00",
        warnings: body.operator_ids.length > 1 ? ["Новичок: нет допуска к операции OP-01"] : [],
      } });
    }
    return null;
  }, [withFact]);

  openTaskLink(task.id);
  render(<ProductionPage principal={principal} />);
  expect(await screen.findByText(/сдано 6 из 10, брак 1 · в коробках 4 \+ 2 ждут ОТК/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /Разделка/ }));
  expect(await screen.findByText("нет допуска", { exact: false })).toBeInTheDocument();
  fireEvent.click(screen.getByLabelText("Назначить Новичок"));
  expect(await screen.findByText("Новичок: нет допуска к операции OP-01", {}, { timeout: 2000 })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Назначить" }));

  await waitFor(() => expect(bodies.at(-1)).toEqual({
    version: 2,
    operator_ids: ["10000000-0000-0000-0000-000000000002", "10000000-0000-0000-0000-000000000003"],
    // Наивное время цеха — байт в байт как до правки «время одной функцией» (не смещение смотрящего).
    // Пустой старт — первое свободное время от «сейчас»: сохранённый старт этапа в поле не подставляется (PB-TASK-A).
    requested_start: null,
    dry: false,
    confirm: false,
  }));
  expect(bodies.some((body) => (body as { dry: boolean }).dry)).toBe(true);
});

it("the task card draws its stages in the shift of the shop calendar", async () => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-09-22T08:00:00+02:00"));
  try {
    const early: ProductionTask = { ...task, operations: [{ ...task.operations[0], planned_start: "2026-09-22T07:00:00+02:00", planned_finish: "2026-09-22T09:00:00+02:00" }] };
    masterFetch((path) => path === "/api/production/calendar" ? json({ holidays: [], absences: [],
      shift: { weekdays: [0, 1, 2, 3, 4], start: "07:00", finish: "15:30", breaks: [["11:00", "11:30"]], effective_hours: "7" } }) : null, [early]);
    openTaskLink(task.id);
    render(<ProductionPage principal={principal} />);
    const bar = await screen.findByTitle(/22\.09 07:00.09:00/);
    expect(parseFloat(bar.style.left)).toBeCloseTo((1 / 7) * 100, 2);
    expect(Number(/([\d.]+)%\)?$/.exec(bar.style.width)?.[1])).toBeCloseTo((2 / 8.5 / 7) * 100, 2);
  } finally { vi.useRealTimers(); }
});

const berlinShift = { weekdays: [0, 1, 2, 3, 4], start: "07:00", finish: "15:30", breaks: [["11:00", "11:30"]], effective_hours: "7" };
const early: ProductionTask = { ...task, operations: [{ ...task.operations[0], planned_start: "2026-09-22T07:00:00+02:00", planned_finish: "2026-09-22T09:00:00+02:00" }] };
const failed = () => new Response(JSON.stringify({ detail: "сбой" }), { status: 500, headers: { "Content-Type": "application/json" } });
const stageBar = () => screen.findByTitle(/22\.09 07:00.09:00/);

describe("«Календарь цеха» и шкала дня", () => {
  beforeEach(() => { vi.useFakeTimers({ toFake: ["Date"] }); vi.setSystemTime(new Date("2026-09-22T08:00:00+02:00")); });
  afterEach(() => vi.useRealTimers());

  it("не загрузился ни разу: сообщение с «Повторить», «Назначить этап» закрыт; после повтора — открыт и по смене цеха", async () => {
    let ok = false;
    masterFetch((path) => path === "/api/production/calendar" ? (ok ? json({ holidays: [], absences: [], shift: berlinShift }) : failed()) : null, [early]);
    openTaskLink(task.id);
    render(<ProductionPage principal={principal} />);
    const banner = (await screen.findByText(/Календарь цеха не загружен/)).closest("[role=alert]") as HTMLElement;
    fireEvent.click(await stageBar());
    expect(screen.queryByRole("dialog", { name: /Назначить этап/ })).toBeNull();
    ok = true;
    fireEvent.click(within(banner).getByRole("button", { name: "Повторить" }));
    await waitFor(() => expect(screen.queryByText(/Календарь цеха не загружен/)).toBeNull());
    expect(parseFloat((await stageBar()).style.left)).toBeCloseTo((1 / 7) * 100, 2);
    fireEvent.click(await stageBar());
    expect(await screen.findByRole("dialog", { name: /Назначить этап/ })).toBeInTheDocument();
  });

  it("обрыв при перечитывании: прежняя смена остаётся, назначать можно", async () => {
    let reads = 0;
    const width = async () => Number(/([\d.]+)%\)?$/.exec((await stageBar()).style.width)?.[1]);
    masterFetch((path, init) => {
      if (path === "/api/production/calendar") return ++reads === 1 ? json({ holidays: [], absences: [], shift: berlinShift }) : failed();
      if (path.endsWith("/cancel") && init?.method === "POST") return json({ task: early });
      return null;
    }, [early]);
    openTaskLink(task.id);
    render(<ProductionPage principal={principal} />);
    expect(await width()).toBeCloseTo((2 / 8.5 / 7) * 100, 2);
    // Любое действие перечитывает страницу; календарь в этот раз не отвечает.
    fireEvent.click(screen.getByRole("button", { name: "Отменить задание" }));
    fireEvent.click(within(await screen.findByRole("dialog", { name: "Отменить задание?" })).getByRole("button", { name: "Отменить задание" }));
    expect(await screen.findByText("Календарь цеха не обновился — показан прежний")).toBeInTheDocument();
    expect(reads).toBe(2);
    expect(await width()).toBeCloseTo((2 / 8.5 / 7) * 100, 2);
    fireEvent.click(await stageBar());
    expect(await screen.findByRole("dialog", { name: /Назначить этап/ })).toBeInTheDocument();
  });

  it("карточка не рисуется на смене по умолчанию, пока календарь в пути", async () => {
    let release = () => {};
    const gate = new Promise<void>((resolve) => { release = resolve; });
    const fetch = masterFetch(() => null, [early]);
    const answer = fetch.getMockImplementation()!;
    fetch.mockImplementation(async (input, init) => {
      if (String(input) !== "/api/production/calendar") return answer(input, init);
      await gate;
      return json({ holidays: [], absences: [], shift: berlinShift });
    });
    openTaskLink(task.id);
    render(<ProductionPage principal={principal} />);
    await waitFor(() => expect(fetch.mock.calls.some(([url]) => String(url) === "/api/production/calendar")).toBe(true));
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 50)); });
    expect(screen.queryByTitle(/22\.09 07:00.09:00/)).toBeNull();
    release();
    expect(Number(/([\d.]+)%\)?$/.exec((await stageBar()).style.width)?.[1])).toBeCloseTo((2 / 8.5 / 7) * 100, 2);
  });

  it("доска без календаря только смотрится, с ним — полосы переносятся", async () => {
    let ok = false;
    masterFetch((path) => path === "/api/production/calendar" ? (ok ? json({ holidays: [], absences: [], shift: berlinShift }) : failed()) : null,
      [{ ...early, operations: [{ ...early.operations[0], shares: [{ operator_id: "10000000-0000-0000-0000-000000000002", quantity: null,
        planned_start: "2026-09-22T07:00:00+02:00", planned_finish: "2026-09-22T09:00:00+02:00", started_at: null, finished_at: null }] }] }]);
    window.history.replaceState({}, "", "/?view=plan");
    render(<ProductionPage principal={principal} />);
    const bar = () => document.querySelector(".rb-bar") as HTMLElement;
    const banner = (await screen.findByText(/Календарь цеха не загружен/)).closest("[role=alert]") as HTMLElement;
    await waitFor(() => expect(bar()).not.toBeNull());
    expect(bar().draggable).toBe(false);
    expect(document.querySelector(".rb-row[data-person]")?.textContent).not.toContain("свободно");
    ok = true;
    fireEvent.click(within(banner).getByRole("button", { name: "Повторить" }));
    await waitFor(() => expect(bar().draggable).toBe(true));
    expect(document.querySelector(".rb-row[data-person]")?.textContent).toMatch(/свободно [\d,]+ ч/);
    expect(screen.queryByText(/Календарь цеха не загружен/)).toBeNull();
  });
});

it("asks before saving a past or overlapping start, one problem per line, and resends with confirm", async () => {
  const bodies: Array<Record<string, unknown>> = [];
  masterFetch((path, init) => {
    if (path.endsWith("/assign") && init?.method === "POST") {
      const body = JSON.parse(String(init.body));
      bodies.push(body);
      const notices = [
        { kind: "past", text: "Старт 14.12.2026 09:46 — в прошлом (сейчас 17.12.2026 11:20)" },
        { kind: "overlap", text: "Волков Дмитрий занят(а): ПЗ-0002 · этап 3, 14.12.2026 09:46–14.12.2026 11:42" },
        { kind: "before_previous", text: "Старт раньше окончания предыдущего этапа (17.12.2026 14:20)" },
      ];
      return json({ task, warnings: [], dry: body.dry, plan: {
        start: "2026-12-14T09:46:00+01:00", finish: "2026-12-14T11:42:00+01:00", warnings: [notices[0].text], notices,
        saved: body.dry || body.confirm === true,
      } });
    }
    return null;
  }, [task]);
  openTaskLink(task.id);
  render(<ProductionPage principal={principal} />);
  fireEvent.click(await screen.findByRole("button", { name: /Разделка/ }));
  expect(await screen.findByText(/первое свободное время: 14\.12 09:46/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Назначить" }));

  const window_ = await screen.findByRole("dialog", { name: "Назначить с предупреждениями?" });
  const lines = within(window_).getAllByRole("listitem").map((item) => item.textContent);
  expect(lines).toEqual([
    "Старт в прошломСтарт 14.12.2026 09:46 — в прошлом (сейчас 17.12.2026 11:20)",
    "Люди заняты" + "Волков Дмитрий занят(а): ПЗ-0002 · этап 3, 14.12.2026 09:46–14.12.2026 11:42",
    "Вход не готовСтарт раньше окончания предыдущего этапа (17.12.2026 14:20)",
  ]);
  expect(bodies.filter((body) => body.dry === false).map((body) => body.confirm)).toEqual([false]);
  fireEvent.click(within(window_).getByRole("button", { name: "Назначить всё равно" }));
  await waitFor(() => expect(bodies.filter((body) => body.dry === false).map((body) => body.confirm)).toEqual([false, true]));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Назначить с предупреждениями?" })).toBeNull());
  // Предупреждения не превращаются в зелёный успех над страницей.
  expect(document.querySelector(".success-banner")).toBeNull();
});

it("«Изменить» in the start confirmation saves nothing", async () => {
  const bodies: Array<Record<string, unknown>> = [];
  masterFetch((path, init) => {
    if (path.endsWith("/assign") && init?.method === "POST") {
      const body = JSON.parse(String(init.body));
      bodies.push(body);
      return json({ task, warnings: [], dry: body.dry, plan: { start: task.planned_start, finish: task.planned_finish, warnings: [],
        notices: [{ kind: "past", text: "Старт в прошлом" }], saved: Boolean(body.dry) } });
    }
    return null;
  }, [task]);
  openTaskLink(task.id);
  render(<ProductionPage principal={principal} />);
  fireEvent.click(await screen.findByRole("button", { name: /Разделка/ }));
  await screen.findByText(/первое свободное время: /);
  fireEvent.click(screen.getByRole("button", { name: "Назначить" }));
  const dialog = await screen.findByRole("dialog", { name: "Назначить с предупреждениями?" });
  fireEvent.click(within(dialog).getByRole("button", { name: "Изменить" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Назначить с предупреждениями?" })).toBeNull());
  expect(bodies.filter((body) => body.dry === false).map((body) => body.confirm)).toEqual([false]);
});

it("cancels a task through an ERP window that lists what is affected, not a browser confirm", async () => {
  const browser = vi.spyOn(window, "confirm");
  const posts: unknown[] = [];
  const busy: ProductionTask = { ...task, operations: [{ ...task.operations[0], state: "в работе", wip: { ok: "4", closed: "2" } }] };
  masterFetch((path, init) => {
    if (path.endsWith("/cancel") && init?.method === "POST") { posts.push(JSON.parse(String(init.body))); return json({ task: { ...busy, status: "Отменено" } }); }
    return null;
  }, [busy]);
  openTaskLink(task.id);
  render(<ProductionPage principal={principal} />);
  fireEvent.click(await screen.findByRole("button", { name: "Отменить задание" }));
  const dialog = await screen.findByRole("dialog", { name: "Отменить задание?" });
  expect(within(dialog).getByText(/Работа идёт: этап 1/)).toBeInTheDocument();
  expect(within(dialog).getByText(/Штуки в коробках: этап 1 — 4 \+ 2 ждут ОТК/)).toBeInTheDocument();
  expect(within(dialog).getByText(/Назначены люди: Оператор/)).toBeInTheDocument();
  expect(posts).toEqual([]);
  fireEvent.click(within(dialog).getByRole("button", { name: "Отменить задание" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(browser).not.toHaveBeenCalled();
});

it("keeps the open task in the address: closing writes history, Back reopens the card", async () => {
  masterFetch(() => null, [task]);
  openTaskLink(task.id);
  render(<ProductionPage principal={principal} />);
  fireEvent.click(await screen.findByRole("button", { name: "← Экран мастера" }));
  expect(window.location.search).not.toContain("task=");
  expect(screen.queryByRole("button", { name: "Отменить задание" })).toBeNull();

  window.history.replaceState({}, "", `/?task=${task.id}`);
  act(() => { window.dispatchEvent(new PopStateEvent("popstate")); });
  expect(await screen.findByRole("button", { name: "Отменить задание" })).toBeInTheDocument();
});

it("does not assign a production operation until its physical machine is explicitly chosen", async () => {
  const posts: Array<Record<string, unknown>> = [];
  masterFetch((path, init) => {
    if (path.includes("/resources?")) return json({ enabled: true, task_version: 2, site: "ЦАР", requirements: [
      { etk_position: 4, family: "Резка", machines: [{ id: "ОБ.004:2", name: "Резка", model: "EW", site: "ЦАР" }] },
    ] });
    if (path.endsWith("/assign") && init?.method === "POST") {
      posts.push(JSON.parse(String(init.body)));
      return json({ task, plan: { start: task.planned_start, finish: task.planned_finish, warnings: [] }, warnings: [] });
    }
    return null;
  }, [task]);
  openTaskLink(task.id);
  render(<ProductionPage principal={principal} />);
  fireEvent.click(await screen.findByRole("button", { name: /Разделка/ }));
  const selector = await screen.findByLabelText("Станок · операция ЭТК 4");
  expect(screen.getByRole("button", { name: "Назначить" })).toBeDisabled();
  expect(posts).toEqual([]);
  fireEvent.change(selector, { target: { value: "ОБ.004:2" } });
  await waitFor(() => expect(screen.getByRole("button", { name: "Назначить" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Назначить" }));
  await waitFor(() => expect(posts.some((post) => post.dry === false && JSON.stringify(post.machine_bindings) === JSON.stringify([{ etk_position: 4, machine_id: "ОБ.004:2" }]))).toBe(true));
});

it("applies schedule bindings by operation id only after explicit machine selection", async () => {
  const posts: unknown[] = [];
  const op = task.operations[0];
  masterFetch((path, init) => {
    if (path.endsWith("/schedule")) return json({ variants: [{ transfer_batch: 10, first_ready: task.planned_finish, finish: task.planned_finish,
      idle_seconds: 0, warnings: [], operations: [{ operation_id: op.id, position: 1, operator_ids: op.operator_ids,
        start: task.planned_start, finish: task.planned_finish, automatic: true }] }] });
    if (path.includes("/resources?")) return json({ enabled: true, task_version: 2, requirements: [
      { etk_position: 4, family: "Резка", machines: [{ id: "ОБ.004:2", name: "Резка", model: "EW", site: "ЦАР" }] },
    ] });
    if (path.endsWith("/schedule/apply")) { posts.push(JSON.parse(String(init?.body))); return json({ task }); }
    return null;
  }, [task]);
  openTaskLink(task.id);
  render(<ProductionPage principal={principal} />);
  fireEvent.click(await screen.findByRole("button", { name: "Авторасчёт плана" }));
  const selector = await screen.findByLabelText("Станок · операция ЭТК 4");
  expect(screen.getByRole("button", { name: "Применить" })).toBeDisabled();
  fireEvent.change(selector, { target: { value: "ОБ.004:2" } });
  fireEvent.click(screen.getByRole("button", { name: "Применить" }));
  await waitFor(() => expect(posts).toEqual([{ version: 2, replan: false, max_crew: 1, transfer_batch: 10,
    machine_bindings: { [op.id]: [{ etk_position: 4, machine_id: "ОБ.004:2" }] } }]));
});

it("keeps «—» in the competency matrix: only set codes are saved", async () => {
  let payload: unknown;
  masterFetch((path, init) => {
    if (path === "/api/production/skills" && init?.method === "PUT") {
      payload = JSON.parse(String(init.body));
      return new Response(null, { status: 204 });
    }
    return null;
  });

  render(<ProductionPage principal={principal} />);
  fireEvent.click(await screen.findByRole("button", { name: "Компетенции" }));
  expect(await screen.findByLabelText("Допуск и звёзды: Сборка — Оператор")).toHaveValue("");
  expect(screen.getByRole("button", { name: "Сохранить" })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Допуск и звёзды: Сборка — Новичок"), { target: { value: "2" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить 1 изменение" }));

  await waitFor(() => expect(payload).toEqual({ operators: [{
    operator_id: "10000000-0000-0000-0000-000000000003", expected: [],
    skills: [{ operation_code: "OP-02", allowed: true, stars: 2, coefficient: "1" }],
  }] }));
});

it("saves shop holidays through the production calendar", async () => {
  let payload: unknown;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/production/tasks") return json({ tasks: [], next_cursor: null });
    if (path === "/api/production/operators") return json({ operators: [] });
    if (path === "/api/production/boxes") return json({ boxes: [] });
    if (path === "/api/production/defects") return json({ defects: [] });
    if (path === "/api/production/instruments") return json({ instruments: [] });
    if (path === "/api/production/qc/rejections") return json({ rejections: [] });
    if (path === "/api/production/calendar" && init?.method === "PUT") {
      payload = JSON.parse(String(init.body));
      return new Response(null, { status: 204 });
    }
    if (path === "/api/production/calendar") return json({ holidays: [], absences: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ProductionPage principal={principal} />);
  fireEvent.click(await screen.findByRole("button", { name: "Календарь цеха" }));
  fireEvent.change(await screen.findByLabelText("Нерабочий день"), { target: { value: "2026-11-04" } });
  fireEvent.click(screen.getByRole("button", { name: "Добавить праздник" }));
  fireEvent.click(screen.getByRole("button", { name: "Сохранить календарь" }));

  await waitFor(() => expect(payload).toEqual({
    holidays: ["2026-11-04"], absences: [],
    shift: {
      weekdays: [0, 1, 2, 3, 4], start: "09:00", finish: "17:30",
      breaks: [["13:00", "13:30"]], effective_hours: "7",
    },
    expected: { holidays: [], absences: [], shift: null },
  }));
});

it("keeps the calendar closed to edits until the saved calendar has loaded", async () => {
  let release!: () => void;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  let payload: { holidays: string[] } | undefined;
  let calendarReads = 0; // the page reads the calendar itself first; the window's own read is the one held back
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/production/tasks") return json({ tasks: [], next_cursor: null });
    if (path === "/api/production/operators") return json({ operators: [] });
    if (path === "/api/production/boxes") return json({ boxes: [] });
    if (path === "/api/production/defects") return json({ defects: [] });
    if (path === "/api/production/instruments") return json({ instruments: [] });
    if (path === "/api/production/qc/rejections") return json({ rejections: [] });
    if (path === "/api/production/calendar" && init?.method === "PUT") {
      payload = JSON.parse(String(init.body));
      return new Response(null, { status: 204 });
    }
    if (path === "/api/production/calendar") { calendarReads += 1; if (calendarReads > 1) await gate; return json({ holidays: ["2026-11-03"], absences: [] }); }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ProductionPage principal={principal} />);
  fireEvent.click(await screen.findByRole("button", { name: "Календарь цеха" }));
  expect(await screen.findByText("Загрузка календаря…")).toBeTruthy();
  expect(screen.queryByLabelText("Нерабочий день")).toBeNull();
  release();
  fireEvent.change(await screen.findByLabelText("Нерабочий день"), { target: { value: "2026-11-04" } });
  fireEvent.click(screen.getByRole("button", { name: "Добавить праздник" }));
  fireEvent.click(screen.getByRole("button", { name: "Сохранить календарь" }));

  await waitFor(() => expect(payload?.holidays).toEqual(["2026-11-03", "2026-11-04"]));
});

function calendarFetch(calendar: (n: number, init?: RequestInit) => Response, puts: unknown[]) {
  let reads = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/production/tasks") return json({ tasks: [], next_cursor: null });
    if (path === "/api/production/operators") return json({ operators: [] });
    if (path === "/api/production/boxes") return json({ boxes: [] });
    if (path === "/api/production/defects") return json({ defects: [] });
    if (path === "/api/production/instruments") return json({ instruments: [] });
    if (path === "/api/production/qc/rejections") return json({ rejections: [] });
    if (path === "/api/production/calendar" && init?.method === "PUT") { puts.push(JSON.parse(String(init.body))); return conflict(); }
    if (path === "/api/production/calendar") { reads += 1; return calendar(reads, init); }
    throw new Error(`Unexpected request: ${path}`);
  });
}
const conflict = () => new Response(JSON.stringify({ detail: "Календарь изменён" }), { status: 409, headers: { "Content-Type": "application/json" } });
const broken = () => new Response(JSON.stringify({ detail: "Сервер недоступен" }), { status: 500, headers: { "Content-Type": "application/json" } });

it("offers no form and no save when the calendar fails to load, and shows the server's data after a retry", async () => {
  const puts: unknown[] = [];
  // read 1 = the page itself, read 2 = the window (fails), read 3 = retry
  calendarFetch((n) => (n === 2 ? broken() : json({ holidays: ["2026-11-03"], absences: [] })), puts);
  render(<ProductionPage principal={principal} />);
  fireEvent.click(await screen.findByRole("button", { name: "Календарь цеха" }));
  expect(await screen.findByRole("button", { name: "Загрузить ещё раз" })).toBeTruthy();
  expect(screen.queryByLabelText("Нерабочий день")).toBeNull();
  expect((screen.getByRole("button", { name: "Сохранить календарь" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Загрузить ещё раз" }));
  expect(await screen.findByLabelText("Нерабочий день")).toBeTruthy();
  expect(screen.getByRole("button", { name: /Удалить нерабочий день/ })).toBeTruthy();
  expect(puts).toEqual([]);
});

it("closes the window after a failed load without asking about unsaved changes", async () => {
  calendarFetch((n) => (n === 2 ? broken() : json({ holidays: [], absences: [] })), []);
  render(<ProductionPage principal={principal} />);
  fireEvent.click(await screen.findByRole("button", { name: "Календарь цеха" }));
  await screen.findByRole("button", { name: "Загрузить ещё раз" });
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  await waitFor(() => expect(screen.queryByRole("button", { name: "Загрузить ещё раз" })).toBeNull());
  expect(screen.queryByText("Закрыть без сохранения?")).toBeNull();
});

it("does not open an empty form when «Загрузить заново» fails after a conflict", async () => {
  const puts: unknown[] = [];
  // 1 page, 2 window, 3 reload (fails), 4 retry
  calendarFetch((n) => (n === 3 ? broken() : json({ holidays: ["2026-11-03"], absences: [] })), puts);
  render(<ProductionPage principal={principal} />);
  fireEvent.click(await screen.findByRole("button", { name: "Календарь цеха" }));
  fireEvent.change(await screen.findByLabelText("Нерабочий день"), { target: { value: "2026-11-04" } });
  fireEvent.click(screen.getByRole("button", { name: "Добавить праздник" }));
  fireEvent.click(screen.getByRole("button", { name: "Сохранить календарь" }));
  fireEvent.click(await screen.findByRole("button", { name: "Загрузить заново, отменив свои правки" }));
  expect(await screen.findByRole("button", { name: "Загрузить ещё раз" })).toBeTruthy();
  expect(screen.queryByLabelText("Нерабочий день")).toBeNull();
  expect((screen.getByRole("button", { name: "Сохранить календарь" }) as HTMLButtonElement).disabled).toBe(true);
  expect(puts).toHaveLength(1);
  fireEvent.click(screen.getByRole("button", { name: "Загрузить ещё раз" }));
  expect(await screen.findByLabelText("Нерабочий день")).toBeTruthy();
  expect(puts).toHaveLength(1);
});

it("lays the shop calendar out in two blocks and lists what is saved with a way to remove it", async () => {
  let payload: { holidays: string[]; absences: Array<{ operator_id: string; from_date: string; to_date: string; kind: string }>; shift: { weekdays: number[] } } | undefined;
  const absence = { id: "78000000-0000-0000-0000-000000000001", operator_id: "10000000-0000-0000-0000-000000000002", from_date: "2026-10-05", to_date: "2026-10-09", kind: "Отпуск" };
  masterFetch((path, init) => {
    if (path === "/api/production/calendar" && init?.method === "PUT") {
      payload = JSON.parse(String(init.body));
      return new Response(null, { status: 204 });
    }
    return path === "/api/production/calendar" ? json({ holidays: ["2026-11-04", "2026-10-12"], absences: [absence], shift: null }) : null;
  });
  render(<ProductionPage principal={principal} />);
  fireEvent.click(await screen.findByRole("button", { name: "Календарь цеха" }));

  const shiftBlock = await screen.findByRole("region", { name: "Смена" });
  const offDays = screen.getByRole("region", { name: "Нерабочие дни и отсутствия" });
  expect(within(shiftBlock).getByRole("heading", { name: "Смена" })).toBeInTheDocument();
  expect(within(offDays).getByRole("heading", { name: "Нерабочие дни и отсутствия" })).toBeInTheDocument();
  expect(screen.queryByText(/Чистое время — без обеда/)).not.toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: "Сохранить календарь" })).toHaveLength(1);

  // Сохранённое видно по-русски и по порядку дат, у каждого — своё «убрать».
  await waitFor(() => expect(within(offDays).getByRole("button", { name: "Удалить нерабочий день 12.10.2026" })).toBeInTheDocument());
  const chips = Array.from(offDays.querySelectorAll(".holiday-chip")).map((chip) => chip.textContent);
  expect(chips).toEqual(["12.10.2026×", "04.11.2026×"]);
  const row = within(offDays).getByRole("row", { name: /Оператор.*Отпуск/ });
  expect(within(row).getByText("05.10.2026")).toBeInTheDocument();
  expect(within(row).getByText("09.10.2026")).toBeInTheDocument();

  // «Добавить» активна, только когда поля заполнены.
  const addHoliday = within(offDays).getByRole("button", { name: "Добавить праздник" });
  const addAbsence = within(offDays).getByRole("button", { name: "Добавить отсутствие" });
  expect(addHoliday).toBeDisabled();
  expect(addAbsence).toBeDisabled();
  fireEvent.change(within(offDays).getByLabelText("С"), { target: { value: "2026-10-20" } });
  expect(addAbsence).toBeEnabled();
  fireEvent.click(addAbsence);
  expect(within(offDays).getAllByRole("row")).toHaveLength(3);

  // Рабочие дни — переключатели: суббота включается, понедельник выключается.
  const saturday = within(shiftBlock).getByRole("button", { name: "Сб" });
  expect(saturday).toHaveAttribute("aria-pressed", "false");
  fireEvent.click(saturday);
  fireEvent.click(within(shiftBlock).getByRole("button", { name: "Пн" }));
  expect(saturday).toHaveAttribute("aria-pressed", "true");
  expect(within(shiftBlock).getByRole("button", { name: "Пн" })).toHaveAttribute("aria-pressed", "false");

  fireEvent.click(within(offDays).getByRole("button", { name: "Удалить нерабочий день 12.10.2026" }));
  fireEvent.click(within(offDays).getByRole("button", { name: /Удалить отсутствие: Оператор, 05.10.2026/ }));
  fireEvent.click(screen.getByRole("button", { name: "Сохранить календарь" }));

  await waitFor(() => expect(payload).toBeDefined());
  expect(payload?.holidays).toEqual(["2026-11-04"]);
  expect(payload?.absences).toEqual([{ operator_id: absence.operator_id, from_date: "2026-10-20", to_date: "2026-10-20", kind: "Отпуск" }]);
  expect(payload?.shift.weekdays).toEqual([1, 2, 3, 4, 5]);
});

it("shows a registered leave request in the calendar without a way to remove it and never saves it back", async () => {
  let payload: { absences: unknown[] } | undefined;
  const leave = {
    id: "78000000-0000-0000-0000-000000000002", operator_id: "10000000-0000-0000-0000-000000000002",
    from_date: "2026-10-12", to_date: "2026-10-25", kind: "Отпуск", leave_request_id: "79000000-0000-0000-0000-000000000001",
  };
  masterFetch((path, init) => {
    if (path === "/api/production/calendar" && init?.method === "PUT") {
      payload = JSON.parse(String(init.body));
      return new Response(null, { status: 204 });
    }
    return path === "/api/production/calendar" ? json({ holidays: [], absences: [leave], shift: null }) : null;
  });
  render(<ProductionPage principal={principal} />);
  fireEvent.click(await screen.findByRole("button", { name: "Календарь цеха" }));

  const offDays = await screen.findByRole("region", { name: "Нерабочие дни и отсутствия" });
  const row = await within(offDays).findByRole("row", { name: /Отпуск.*по заявлению/ });
  expect(within(row).queryByRole("button")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Сохранить календарь" }));
  await waitFor(() => expect(payload).toBeDefined());
  expect(payload?.absences).toEqual([]);
});

it("asks before closing the shop calendar with an unsaved absence and saves it from the question (walk 09.12)", async () => {
  let payload: { absences: unknown[] } | undefined;
  masterFetch((path, init) => {
    if (path === "/api/production/calendar" && init?.method === "PUT") {
      payload = JSON.parse(String(init.body));
      return new Response(null, { status: 204 });
    }
    return path === "/api/production/calendar" ? json({ holidays: [], absences: [], shift: null }) : null;
  });
  render(<ProductionPage principal={principal} />);
  fireEvent.click(await screen.findByRole("button", { name: "Календарь цеха" }));
  const offDays = await screen.findByRole("region", { name: "Нерабочие дни и отсутствия" });
  await waitFor(() => expect(screen.getByRole("button", { name: "Сохранить календарь" })).toBeEnabled());
  // Nothing changed — closes at once.
  fireEvent.click(within(screen.getByRole("dialog", { name: "Календарь цеха" })).getByRole("button", { name: "Закрыть" }));
  expect(screen.queryByRole("dialog", { name: "Календарь цеха" })).toBeNull();
  fireEvent.click(await screen.findByRole("button", { name: "Календарь цеха" }));
  const again = await screen.findByRole("region", { name: "Нерабочие дни и отсутствия" });
  expect(again).not.toBe(offDays);
  await waitFor(() => expect(screen.getByRole("button", { name: "Сохранить календарь" })).toBeEnabled());
  fireEvent.change(within(again).getByLabelText("С"), { target: { value: "2026-12-15" } });
  fireEvent.click(within(again).getByRole("button", { name: "Добавить отсутствие" }));
  fireEvent.click(within(screen.getByRole("dialog", { name: "Календарь цеха" })).getByRole("button", { name: "Закрыть" }));
  const ask = screen.getByRole("dialog", { name: "Несохранённые изменения календаря" });
  fireEvent.click(within(ask).getByRole("button", { name: "Вернуться к календарю" }));
  expect(screen.queryByRole("dialog", { name: "Несохранённые изменения календаря" })).toBeNull();
  expect(within(again).getAllByRole("row")).toHaveLength(2);
  fireEvent.keyDown(screen.getByRole("dialog", { name: "Календарь цеха" }), { key: "Escape" });
  fireEvent.click(within(screen.getByRole("dialog", { name: "Несохранённые изменения календаря" })).getByRole("button", { name: "Сохранить календарь" }));
  await waitFor(() => expect(payload?.absences).toHaveLength(1));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Календарь цеха" })).toBeNull());
});

it("starts the first operation from an issued GRN and package", async () => {
  let payload: unknown;
  const operatorPrincipal: Principal = {
    user: { id: "10000000-0000-0000-0000-000000000002", email: "operator@example.test", name: "Оператор", department: "Производство" },
    roles: ["operator"], access_level: "operator", permissions: { myops: "edit" },
  };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/production/my") return json({ tasks: [task] });
    if (path === "/api/production/my/execution") return json({ session: null, boxes: [] });
    if (path.endsWith("/inputs")) return json({ boxes: [], materials: [{
      fulfillment_line_id: "72000000-0000-0000-0000-000000000001",
      article: "WIRE-1", name: "Провод", unit: "м", grn: "PPM.26.0000001",
      package: "П1", issued: "10", consumed: "0", reserved: "0", available: "10",
    }] });
    if (path.endsWith("/work/start") && init?.method === "POST") {
      payload = JSON.parse(String(init.body));
      return json({ session: {} });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ProductionPage principal={{ ...operatorPrincipal, permissions: { myops: "edit", production: "view" } }} mine />);
  const details = await openJob(task.operations[0].stage);
  expect(within(details).getByText("норма 0,2 ч на 10 шт (подготовка 2 мин + 1 мин на изделие)")).toBeInTheDocument();
  expect(screen.queryByText("Ещё не сдавали")).not.toBeInTheDocument();
  fireEvent.keyDown(details, { key: "Escape" });
  // Первая операция с выданными партиями: «Начать» открывает окно выбора партий (без партий — начала бы сразу).
  fireEvent.click(await screen.findByRole("button", { name: "Начать" }));
  fireEvent.change(await screen.findByLabelText("Количество из партии PPM.26.0000001 П1"), { target: { value: "3" } });
  fireEvent.click(screen.getByRole("button", { name: "Начать работу" }));

  await waitFor(() => expect(payload).toEqual({
    inputs: [],
    materials: [{ fulfillment_line_id: "72000000-0000-0000-0000-000000000001", quantity: "3" }],
  }));
});

it("corrects one output of a returned box and shows that it waits for the master again", async () => {
  const requests: Array<{ path: string; body: unknown }> = [];
  const operatorPrincipal: Principal = {
    user: { id: "10000000-0000-0000-0000-000000000002", email: "operator@example.test", name: "Оператор", department: "Производство" },
    roles: ["operator"], access_level: "operator", permissions: { myops: "edit" },
  };
  const returned = {
    id: "74000000-0000-0000-0000-000000000002", number: "000002-6", version: 4,
    task_id: task.id, operation_id: task.operations[0].id, item: task.item, operation_position: 2,
    operator_id: operatorPrincipal.user.id, quantity: "10", consumed: "0", reserved: "0", rejected: "0",
    available: "10", status: "Возвращена", created_at: "2026-09-22T09:00:00+02:00",
    closed_at: null, closed_by: null, confirmed_at: null, confirmed_by: null, return_reason: "Пересчитать",
  };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/production/my") return json({ tasks: [task] });
    if (path === "/api/production/my/execution") return json({ session: null, boxes: [returned] });
    if (path.endsWith("/inputs")) return json({ boxes: [], materials: [] });
    if (path === `/api/production/boxes/${returned.id}/outputs`) return json({ outputs: [{
      id: "75000000-0000-0000-0000-000000000001", good_quantity: "10", defect_quantity: "0",
      finished_at: "2026-09-22T10:00:00+02:00", correction_of_id: null,
    }] });
    if (init?.method === "POST") {
      requests.push({ path, body: JSON.parse(String(init.body)) });
      return json({ box: returned });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ProductionPage principal={operatorPrincipal} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "Исправить" }));
  const good = await screen.findByLabelText("Годные в коробке 000002-6");
  await waitFor(() => expect(good).toHaveValue("10"));
  fireEvent.change(good, { target: { value: "8" } });
  fireEvent.click(screen.getByRole("button", { name: "Исправить на 8 шт" }));
  await waitFor(() => expect(requests).toEqual([
    {
      path: `/api/production/boxes/${returned.id}/correct`,
      body: {
        version: 4, output_id: "75000000-0000-0000-0000-000000000001",
        good_quantity: "8", defect_quantity: "0", defect_character: "", defect_description: "",
      },
    },
  ]));
  const dialog = await screen.findByRole("dialog", { name: "Коробка исправлена — подпишите заново" });
  expect(dialog).toHaveTextContent("000002-6");
  expect(screen.queryByRole("button", { name: "Доложить" })).not.toBeInTheDocument();
});

it("starts a later stage by typed box numbers and shows the new box code to write on it", async () => {
  const requests: Array<{ path: string; body: unknown }> = [];
  const operatorPrincipal: Principal = {
    user: { id: "10000000-0000-0000-0000-000000000002", email: "operator@example.test", name: "Оператор", department: "Производство" },
    roles: ["operator"], access_level: "operator", permissions: { myops: "edit" },
  };
  const later = { ...task, operations: [{ ...task.operations[0], position: 2 }] };
  const session = {
    id: "76000000-0000-0000-0000-000000000001", task_id: later.id, operation_id: later.operations[0].id,
    operator_id: operatorPrincipal.user.id, status: "В работе", started_at: "2026-09-22T09:00:00+02:00",
    paused_at: null, pause_seconds: 0, finished_at: null, version: 1,
  };
  let current: typeof session | null = null;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/production/my") return json({ tasks: [later] });
    if (path === "/api/production/my/execution") return json({ session: current, boxes: [] });
    if (path.endsWith("/inputs")) return json({ boxes: [], materials: [] });
    if (init?.method === "POST") {
      requests.push({ path, body: JSON.parse(String(init.body)) });
      if (path.endsWith("/work/start")) { current = session; return json({ session }); }
      current = null;
      return json({ session, box: {
        id: "74000000-0000-0000-0000-000000000009", number: "000007-5", code: "180К.11·КБ1·22.09·ОП01·3",
        task_id: later.id, operation_id: later.operations[0].id, item: "КБ1", operation_position: 2, quantity: "5", closed_at: "2026-09-22T10:00:00+02:00",
      }, output_id: "x", defect: null });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ProductionPage principal={operatorPrincipal} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "Начать" }));
  fireEvent.change(await screen.findByLabelText("Номера коробок"), { target: { value: "000001-8, 000002-6\n" } });
  fireEvent.click(screen.getByRole("button", { name: "Начать работу" }));
  fireEvent.click(await screen.findByRole("button", { name: "Сдать…" }));
  fireEvent.change(await screen.findByLabelText("Годные изделия"), { target: { value: "5" } });
  fireEvent.click(screen.getByRole("button", { name: /^Сдать( \d+ шт)?$/ }));

  const dialog = await screen.findByRole("dialog", { name: "Подпишите коробку" });
  expect(within(dialog).getByLabelText("Код коробки")).toHaveTextContent("180К.11·КБ1·22.09·ОП01·3");
  expect(dialog).toHaveTextContent("В коробке 5 шт");
  expect(dialog).toHaveTextContent("№ учёта 000007-5");
  expect(within(dialog).getByRole("button", { name: "Печать этикетки" })).toBeEnabled();
  expect(requests[0].body).toEqual({ inputs: ["000001-8", "000002-6"], materials: [] });
  fireEvent.click(within(screen.getByRole("dialog", { name: "Подпишите коробку" })).getByRole("button", { name: "Готово" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

it("groups the operator queue by plan day and hides start for a completed operation", async () => {
  const operatorPrincipal: Principal = {
    user: { id: "10000000-0000-0000-0000-000000000002", email: "operator@example.test", name: "Оператор", department: "Производство" },
    roles: ["operator"], access_level: "operator", permissions: { myops: "edit" },
  };
  // «Сегодня» и «завтра» цеха — как их считает очередь, на любом ПК.
  const today = shopToday();
  const at = (days: number, hour: number) => new Date(shopWallMoment(addDays(today, days), hour * 60)).toISOString();
  const done: ProductionTask = { ...task, id: "70000000-0000-0000-0000-000000000009", number: "ПЗ-0009", operations: [{
    ...task.operations[0], planned_start: at(0, 9), planned_finish: at(0, 23),
    fact: { good: "10", defect: "0", processed: "10" }, state: "выполнена", mates: ["Мастер"],
  }] };
  const next: ProductionTask = { ...task, operations: [{
    ...task.operations[0], planned_start: at(1, 9), planned_finish: at(1, 10), state: "не начата", mates: [],
  }] };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/production/my") return json({ tasks: [done, next] });
    if (path === "/api/production/my/execution") return json({ session: null, boxes: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ProductionPage principal={operatorPrincipal} mine />);

  // Единственная невыполненная — в полосе «Сейчас» с днём плана.
  expect(await screen.findByText(/^Следующая работа · Завтра · /)).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: "Начать" })).toHaveLength(1);
  // Сделанное свёрнуто под невыполненным: «Начать» не ищут среди готового.
  expect(screen.getByText("Выполнено · 1")).toBeInTheDocument();
  expect(screen.getByText(/^Следующая работа · Завтра · /).closest("details")).toBeNull();
  // «Вместе с» — в подробностях выполненной работы (окно ЭТК), не строкой в очереди.
  expect(screen.queryByText(/вместе с: Мастер/)).not.toBeInTheDocument();
  fireEvent.click(document.querySelector(".mo-finished .mo-col-op button") as HTMLElement);
  expect(await screen.findByText(/вместе с: Мастер/)).toBeInTheDocument();
  // В «Выполнено» — без заголовков дней (walk 08.12: «Сегодня · …» повторялся внутри свёрнутого): сегодня сделано всё,
  // поэтому заголовка «Сегодня» нет вовсе.
  expect(screen.queryByText(/^Сегодня · /)).not.toBeInTheDocument();
  expect(document.querySelectorAll(".mo-finished .mo-day")).toHaveLength(0);
});

it("«&operation=» (кнопка главной) открывает окно этой работы; неизвестный номер — обычная очередь без ошибки", async () => {
  const operation = { ...task.operations[0], state: "не начата" as const, mates: [] };
  const serve = () => fitterFetch({ ...task, operations: [operation] }, (path) =>
    path.endsWith("/etk") ? json({ card: { id: "issued", revision: 1, document: { operations: [{ position: 1, title: "Разделка кабеля" }] } }, focus: { position: 1 } }) : null);
  serve();
  window.history.replaceState({}, "", `/?section=myops&operation=${operation.id}`);
  const first = render(<ProductionPage principal={fitter} mine />);
  const dialog = await screen.findByRole("dialog", { name: /^(ЭТК|Инструкция): / });
  expect(within(dialog).getByRole("button", { name: "Начать" })).toBeInTheDocument();
  // Адрес отработал: закрыли окно, обновили страницу — снова очередь.
  expect(window.location.search).toBe("?section=myops");
  first.unmount();

  serve();
  window.history.replaceState({}, "", "/?section=myops&operation=gone");
  render(<ProductionPage principal={fitter} mine />);
  await screen.findByRole("button", { name: "Начать" });
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});

it("shows each cutting assignment once as a card", async () => {
  const operatorPrincipal: Principal = {
    user: { id: "10000000-0000-0000-0000-000000000002", email: "operator@example.test", name: "Оператор", department: "Производство" },
    roles: ["operator"], access_level: "operator", permissions: { myops: "edit" },
  };
  const cut: ProductionTask = { ...task, id: "70000000-0000-0000-0000-0000000000c1", number: "ПЗ-0101", operations: [{ ...task.operations[0], id: "71000000-0000-0000-0000-0000000000c1", state: "не начата", mates: [] }] };
  const other: ProductionTask = { ...task, id: "70000000-0000-0000-0000-0000000000c2", number: "ПЗ-0102", operations: [{ ...task.operations[0], id: "71000000-0000-0000-0000-0000000000c2", state: "не начата", mates: [] }] };
  const row = { key: "k", task_id: cut.id, operation_id: cut.operations[0].id, task_number: "ПЗ-0101", project: "708К.", item: "КБ1", group_number: null,
    wire: "RG316", wire_name: "RG316", length_mm: "100", planned: "10", done: "0", left: "10", strip_a: null, strip_a_mode: null, strip_b: null,
    strip_b_mode: null, laser_mark: null, marking_mode: null, operator_names: [], warnings: [], blocked: null, setup_change: true, setup_text: "Заправьте RG316" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/production/my") return json({ tasks: [cut, other] });
    if (path === "/api/production/my/execution") return json({ session: null, boxes: [] });
    if (path.includes("/cutting-queue/machines")) return json({ machines: [{ machine_id: "ОБ.1", machine_name: "Станок", rows: 1, left: "10", projects: 1 }] });
    if (path.includes("/cutting-queue")) return json({ machine_id: "ОБ.1", version: "v", rows: [row] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ProductionPage principal={operatorPrincipal} mine />);

  await waitFor(() => expect(screen.getAllByRole("button", { name: "Начать" })).toHaveLength(2));
  expect(jobs()).toHaveLength(2);
  expect(document.querySelector(".cq")).toBeNull();
  expect(screen.queryByText("Операции вам пока не назначены", { exact: false })).toBeNull();
});

const WHO = "10000000-0000-0000-0000-000000000002";

it("warns in the remove window that the last fitter of an untouched task cancels it", () => {
  const operators = [{ id: WHO, name: "Оператор", site: "ЦАР", department: "" }];
  const untouched: ProductionTask = { ...task, operations: [{ ...task.operations[0], operator_ids: [WHO], state: "не начата" }] };
  const line = "Других исполнителей у задания нет и работы по нему не было — задание ПЗ-0001 отменится, 10 шт снова станут новым заданием КБ.";
  expect(removalChanges(untouched.operations[0], WHO, operators, untouched)).toContain(line);
  // Работа была (сдано по этапу) или остаётся другой исполнитель — задание остаётся.
  const worked = { ...untouched, operations: [{ ...untouched.operations[0], fact: { good: "1", defect: "0", processed: "1" } }] };
  expect(removalChanges(worked.operations[0], WHO, operators, worked)).not.toContain(line);
  const crew = { ...untouched, operations: [{ ...untouched.operations[0], operator_ids: [WHO, "10000000-0000-0000-0000-000000000003"] }] };
  expect(removalChanges(crew.operations[0], WHO, operators, crew)).not.toContain(line);
});

// Сетевой график (ARCH-TRACK-2, B4): две нарезки идут в сборку, сборка — финал; вторая нарезка режет по 2 на изделие.
const cutA = "71000000-0000-0000-0000-0000000000a1";
const cutB = "71000000-0000-0000-0000-0000000000b2";
const assembly = "71000000-0000-0000-0000-0000000000c3";
const stageOp = (id: string, position: number, stage: string, extra: Partial<ProductionOperation>): ProductionOperation => ({
  ...task.operations[0], id, position, stage, code: `OP-0${position}`, operator_ids: [], planned_start: null, planned_finish: null,
  ...extra,
});
const branched: ProductionTask = { ...task, assigned: 0, operations: [
  stageOp(cutA, 1, "Нарезка А", { inputs: [], first: true, final: false, required_quantity: "10" }),
  stageOp(cutB, 2, "Нарезка Б", { inputs: [], first: true, final: false, required_quantity: "20", fact: { good: "5", defect: "0", processed: "5" }, state: "в работе" }),
  stageOp(assembly, 3, "Сборка", {
    inputs: [
      { operation_id: cutA, position: 1, per_unit: "1", transfer_batch: null },
      { operation_id: cutB, position: 2, per_unit: "2", transfer_batch: null },
    ],
    first: false, final: true, required_quantity: "10",
  }),
] };
const FEEDS = "из этапов 1 «Нарезка А», 2 «Нарезка Б» ×2";
const operatorPrincipal: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000002", email: "operator@example.test", name: "Оператор", department: "Производство" },
  roles: ["operator"], access_level: "operator", permissions: { myops: "edit" },
};

it("shows on the task Gantt where the assembly takes its parts from, and how many each branch must hand in", async () => {
  masterFetch(() => null, [branched]);
  openTaskLink(task.id);
  render(<ProductionPage principal={principal} />);

  // «Из этапов …» — только на сборке; у нарезок (начало веток) этой строки нет.
  expect(await screen.findAllByText(FEEDS)).toHaveLength(1);
  // Нарезка Б сдаёт 20 по заданию на 10 изделий, а не тираж.
  expect(screen.getByText(/сдано 5 из 20/)).toBeInTheDocument();
  expect(screen.queryByText(/из 10/)).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole("button", { name: /^2 Нарезка Б/ }));
  expect(await screen.findByText(/591K\.3 · КБ1 × 10 · сдать 20 шт/)).toBeInTheDocument();
});

it("keeps a chain task as it was: no «из этапов», the second stage reads «с этапа 1»", async () => {
  const chain: ProductionTask = { ...task, operations: [
    stageOp(cutA, 1, "Резка", { inputs: [], first: true, final: false, required_quantity: "10" }),
    stageOp(cutB, 2, "Обжим", {
      operator_ids: ["10000000-0000-0000-0000-000000000002"],
      inputs: [{ operation_id: cutA, position: 1, per_unit: "1", transfer_batch: null }], first: false, final: true, required_quantity: "10",
    }),
  ] };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/production/my") return json({ tasks: [{ ...chain, operations: [chain.operations[1]] }] });
    if (path === "/api/production/my/execution") return json({ session: null, boxes: [] });
    if (path.endsWith("/inputs")) return json({ boxes: [], materials: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ProductionPage principal={operatorPrincipal} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "Начать" }));
  expect(await screen.findByText("Перед началом отметьте коробки, из которых берёте детали")).toBeInTheDocument();
  expect(await screen.findByText(/Готовых коробок с этапа 1 пока нет — введите код с коробки/)).toBeInTheDocument();
  expect(screen.queryByText(/из этапов/)).not.toBeInTheDocument();
  expect(screen.queryByText(/сдать/)).not.toBeInTheDocument();
});

it("tells the fitter of the assembly which stages the boxes come from, and lets a branch start take materials", async () => {
  // «Мои операции» отдают задание с одной операцией — названия входов в нём лежат в самих входах (`stage`).
  const named = (operation: ProductionOperation): ProductionOperation => ({
    ...operation,
    inputs: operation.inputs?.map((input) => ({ ...input, stage: branched.operations.find((item) => item.id === input.operation_id)?.stage })),
  });
  const mineTask = (operation: ProductionOperation): ProductionTask => ({ ...branched, operations: [{ ...named(operation), operator_ids: [operatorPrincipal.user.id] }] });
  let mine = mineTask(branched.operations[2]);
  const box = (number: string, position: number, operationId: string) => ({
    id: `74000000-0000-0000-0000-00000000000${position}`, number, version: 1, task_id: branched.id, operation_id: operationId, item: branched.item,
    operation_position: position, operator_id: "x", quantity: "5", consumed: "0", reserved: "0", rejected: "0", available: "5",
    status: "Подтверждена", created_at: "2026-09-22T09:00:00+02:00", closed_at: null, closed_by: null, confirmed_at: null, confirmed_by: null, return_reason: "",
  });
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/production/my") return json({ tasks: [mine] });
    if (path === "/api/production/my/execution") return json({ session: null, boxes: [] });
    if (path.endsWith("/inputs")) return json(mine.operations[0].id === assembly
      ? { boxes: [box("000001-8", 1, cutA), box("000002-6", 2, cutB)], materials: [] }
      : { boxes: [], materials: [{ fulfillment_line_id: "72000000-0000-0000-0000-000000000001", article: "WIRE-1", name: "Провод", unit: "м", grn: "PPM.26.0000001", package: "П1", issued: "10", consumed: "0", reserved: "0", available: "10" }] });
    throw new Error(`Unexpected request: ${path}`);
  });

  // Сборка: коробки с нескольких этапов, штуки на изделие — в карточке и в форме старта.
  const { unmount } = render(<ProductionPage principal={operatorPrincipal} mine />);
  // Карточка монтажника — без «из этапов … ×N»: этапы видны на коробках.
  fireEvent.click(await screen.findByRole("button", { name: "Начать" }));
  expect(screen.queryByText(new RegExp(FEEDS))).not.toBeInTheDocument();
  // Форма старта — без «×N» и «сданные»: этап написан на коробке; по одной коробке с этапа — отмечены сразу.
  expect(await screen.findByText("Перед началом отметьте коробки, из которых берёте детали")).toBeInTheDocument();
  expect(screen.queryByText(/сданные/)).not.toBeInTheDocument();
  expect(await screen.findByRole("button", { name: /000001-8.*5 шт · этап 1/ })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByRole("button", { name: /000002-6.*5 шт · этап 2/ })).toHaveAttribute("aria-pressed", "true");
  fireEvent.click(screen.getByRole("button", { name: /000002-6/ }));
  expect(screen.getByRole("button", { name: /000002-6/ })).toHaveAttribute("aria-pressed", "false");
  expect(screen.getByRole("button", { name: /000001-8/ })).toHaveAttribute("aria-pressed", "true");
  fireEvent.click(screen.getByRole("button", { name: "Ввести код вручную" }));
  expect(screen.getByLabelText("Номера коробок")).toBeInTheDocument();
  unmount();

  // Вторая нарезка стоит под номером 2, но входов у неё нет: коробок не просит, берёт материалы комплекта.
  mine = mineTask(branched.operations[1]);
  render(<ProductionPage principal={operatorPrincipal} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "Начать" }));
  expect(await screen.findByLabelText("Количество из партии PPM.26.0000001 П1")).toBeInTheDocument();
  expect(screen.queryByLabelText("Номера коробок")).not.toBeInTheDocument();
  expect(screen.getByText(/сдать 20 шт/)).toBeInTheDocument();
});

// Owner 04.10.2026: «почему эти два блока вообще тут» — очередь ОТК, брак и средства измерения живут в разделе «ОТК».
// Owner 13.10.2026: «ОТК подтверждает и все» — «Коробки на подтверждение» мастера убраны, коробки экран не тянет.
it("keeps only planning on the resource planning screen: no box confirmation, no QC blocks", async () => {
  const adminPrincipal: Principal = { ...principal, roles: ["admin"], access_level: "admin", permissions: { production: "edit" } };
  const box = (id: string, number: string, status: string) => ({
    id, number, version: 1, task_id: task.id, operation_id: task.operations[0].id, item: task.item,
    operation_position: 1, operator_id: "10000000-0000-0000-0000-000000000002", quantity: "5", consumed: "0", reserved: "0", rejected: "0",
    available: "5", status, created_at: "2026-09-22T09:00:00+02:00", closed_at: null, closed_by: null,
    confirmed_at: null, confirmed_by: null, return_reason: "",
  });
  const requested: string[] = [];
  masterFetch((path) => {
    requested.push(path);
    return path === "/api/production/boxes"
      ? json({ boxes: [box("74000000-0000-0000-0000-000000000011", "000011-2", "Закрыта оператором"), box("74000000-0000-0000-0000-000000000012", "000012-0", "Подтверждена")] })
      : null;
  }, [task]);
  render(<ProductionPage principal={adminPrincipal} />);

  expect(await screen.findByRole("button", { name: "Календарь цеха" })).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "Коробки на подтверждение" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Подтвердить" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Вернуть…" })).not.toBeInTheDocument();
  // Отдельного шага «Запустить задание» нет (владелец 22.10): задание создаёт первое действие доски.
  // Вкладок и окон «Простои» / «Автоплан» нет: заголовок — только «Календарь цеха» и «Компетенции».
  expect(screen.getByRole("button", { name: "Компетенции" })).toBeInTheDocument();
  // Вкладки — «Цех сейчас», «План по людям», «Сроки проектов» (RD6); ни «Простоев», ни «Автоплана».
  expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["Цех сейчас", "План по людям", "Сроки проектов"]);
  expect(screen.queryByRole("button", { name: "Автоплан" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Простои" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "+ Запустить задание" })).not.toBeInTheDocument();
  for (const title of ["Очередь ОТК", "Средства измерения", "Брак ОТК", "Брак цеха"]) {
    expect(screen.queryByRole("heading", { name: title })).not.toBeInTheDocument();
  }
  expect(screen.queryByRole("button", { name: "+ Добавить СИ" })).not.toBeInTheDocument();
  expect(screen.queryByLabelText("Годные ОТК 000012-0")).not.toBeInTheDocument();
  // Данные ОТК и коробки экран планирования больше не тянет.
  expect(requested).not.toContain("/api/production/boxes");
  expect(requested).not.toContain("/api/production/defects");
  expect(requested).not.toContain("/api/production/instruments");
  expect(requested).not.toContain("/api/production/qc/rejections");
});

// Access levels (owner 04.10.2026): the planning actions belong to edit on «Ресурсное планирование» (`production`), whoever
// holds it; a view grant reads the board, and «Задания» (`myops`) is a screen of its own.
it("gives the planning actions by edit on production alone, whatever the level is called", async () => {
  for (const level of ["tech_lead", "foreman", "operator", "commercial"]) {
    masterFetch(() => null, [task]);
    const view = render(<ProductionPage principal={{ ...principal, roles: [level], access_level: level, permissions: { production: "edit" } }} />);
    expect(await screen.findByRole("button", { name: "Компетенции" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Календарь цеха" })).toBeInTheDocument();
    view.unmount();
    vi.restoreAllMocks();
  }
});

it("keeps the planning actions away from a view grant on production", async () => {
  const requested: string[] = [];
  masterFetch((path) => { requested.push(path); return null; }, [task]);
  window.history.replaceState({}, "", "/?view=plan");  // доска «План по людям»
  render(<ProductionPage principal={{ ...principal, roles: ["commercial"], access_level: "commercial", permissions: { production: "view" } }} />);

  await waitFor(() => expect(requested).toContain("/api/production/operators"));
  expect(screen.getByRole("heading", { name: "Ресурсное планирование", level: 1 })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Автоплан" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Календарь цеха" })).not.toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: "Коробки на подтверждение" })).not.toBeInTheDocument();
});

it("asks for nothing of the planning board without a view on production", async () => {
  const requested: string[] = [];
  masterFetch((path) => { requested.push(path); return null; }, [task]);
  render(<ProductionPage principal={{ ...principal, roles: ["operator"], access_level: "operator", permissions: { myops: "edit" } }} />);

  await waitFor(() => expect(requested).toContain("/api/production/tasks"));
  expect(requested).not.toContain("/api/production/operators");
  expect(requested).not.toContain("/api/production/boxes");
  expect(screen.queryByRole("button", { name: "Автоплан" })).not.toBeInTheDocument();
});

// Вид сотрудника: планировщик выбирает монтажника и видит его очередь без кнопок действий; сотрудник выбора не видит.
function viewAsFetch(requested: string[]) {
  const fitterId = "10000000-0000-0000-0000-000000000002";
  const returned = {
    id: "74000000-0000-0000-0000-000000000009", number: "000009-6", version: 1, task_id: task.id, operation_id: task.operations[0].id,
    item: task.item, operation_position: 2, operator_id: fitterId, quantity: "10", consumed: "0", reserved: "0", rejected: "0",
    available: "10", status: "Возвращена", created_at: "2026-09-22T09:00:00+02:00", closed_at: null, closed_by: null,
    confirmed_at: null, confirmed_by: null, return_reason: "Пересчитать",
  };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    requested.push(path);
    if (path.startsWith("/api/production/my/execution")) return json({ session: null, boxes: path.includes("operator_id") ? [returned, { ...returned, id: "74000000-0000-0000-0000-000000000010", number: "000010-6", status: "Израсходована" }] : [] });
    if (path.startsWith("/api/production/my")) return json({ tasks: path.includes("operator_id") ? [task] : [] });
    if (path === "/api/production/operators") return json({ viewer_site: "ЦАР", operators: [
      { id: fitterId, name: "Оператор", site: "ЦАР" }, { id: "x2", name: "Жуковский", site: "ЖУК" },
    ] });
    throw new Error(`Unexpected request: ${path}`);
  });
  return fitterId;
}

it("lets a planner view a fitter's queue read-only", async () => {
  const requested: string[] = [];
  const fitterId = viewAsFetch(requested);
  render(<ProductionPage principal={{ ...principal, roles: ["foreman"], access_level: "foreman", permissions: { production: "view", myops: "view" } }} mine />);

  const select = await screen.findByRole("combobox", { name: "Сотрудник" });
  // Мастер площадки ЦАР видит только монтажников своей площадки.
  expect(within(select).queryByRole("option", { name: "Жуковский" })).not.toBeInTheDocument();
  fireEvent.change(select, { target: { value: fitterId } });

  expect(await screen.findByText("Вид сотрудника Оператор — только просмотр")).toBeInTheDocument();
  expect(await screen.findByText("ПЗ-0001", { exact: false, selector: ".mo-now-sub" })).toBeInTheDocument();
  expect(screen.queryByText("Ещё не сдавали")).not.toBeInTheDocument();
  expect(requested).toContain(`/api/production/my?operator_id=${fitterId}`);
  expect(screen.getByText("000009-6")).toBeInTheDocument();
  // Только коробки, которым нужно действие оператора: израсходованные в панели не показываются.
  expect(screen.queryByText("000010-6")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Начать" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Исправить" })).not.toBeInTheDocument();
  // Заголовки не говорят «Мои», пока смотрим чужое; кнопка возвращает к своим заданиям.
  expect(screen.getByRole("heading", { level: 1, name: "Задания" })).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "Коробки на исправление: Оператор" })).toBeInTheDocument();
  expect(screen.queryByText("Коробки на исправление")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Вернуться к моим заданиям" }));
  await waitFor(() => expect(screen.queryByText("Вид сотрудника Оператор — только просмотр")).not.toBeInTheDocument());
  expect(select).toHaveValue("");
  expect(screen.getByRole("heading", { level: 1, name: "Мои задания" })).toBeInTheDocument();
});

it("keeps the viewed employee in the address and puts a returned box above the queue with a mark on its card (walk 08.12)", async () => {
  const requested: string[] = [];
  const fitterId = viewAsFetch(requested);
  window.history.replaceState(null, "", `/?section=myops&operator=${fitterId}`);
  try {
    const { container } = render(<ProductionPage principal={{ ...principal, roles: ["foreman"], access_level: "foreman", permissions: { production: "view", myops: "view" } }} mine />);
    // После F5 открывается очередь того же сотрудника, без повторного выбора.
    expect(await screen.findByText("Вид сотрудника Оператор — только просмотр")).toBeInTheDocument();
    expect(requested).toContain(`/api/production/my?operator_id=${fitterId}`);
    expect(await screen.findByText(/Коробку 000009-6 вернули с ОТК: Пересчитать/)).toBeInTheDocument();
    // Коробка на исправление — над очередью и в счётчике.
    const panel = screen.getByRole("heading", { name: "Коробки на исправление: Оператор" });
    const card = container.querySelector(".mo-now") as HTMLElement;
    expect(panel.compareDocumentPosition(card) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(container.querySelector(".page-count")).toHaveTextContent("к выполнению: 2");
    fireEvent.click(screen.getByRole("button", { name: "Вернуться к моим заданиям" }));
    await waitFor(() => expect(new URL(window.location.href).searchParams.get("operator")).toBeNull());
  } finally {
    window.history.replaceState(null, "", "/");
  }
});

it("renders no boxes panel when the operator has nothing to correct", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/production/my") return json({ tasks: [task] });
    if (path === "/api/production/my/execution") return json({ session: null, boxes: [{
      id: "74000000-0000-0000-0000-000000000011", number: "000011-6", version: 1, task_id: task.id, operation_id: task.operations[0].id,
      item: task.item, operation_position: 2, operator_id: "x", quantity: "10", consumed: "10", reserved: "0", rejected: "0",
      available: "0", status: "Израсходована", created_at: "2026-09-22T09:00:00+02:00", closed_at: null, closed_by: null,
      confirmed_at: null, confirmed_by: null, return_reason: null,
    }] });
    throw new Error(`Unexpected request: ${path}`);
  });
  const { container } = render(<ProductionPage principal={{ ...principal, roles: ["operator"], access_level: "operator", permissions: { myops: "edit" } }} mine />);
  await screen.findByRole("heading", { level: 1, name: "Мои задания" });
  await waitFor(() => expect(container.querySelector(".execution-current, .mo-now")).toBeInTheDocument());
  expect(container.querySelector(".execution-boxes")).not.toBeInTheDocument();
  expect(screen.queryByText("000011-6")).not.toBeInTheDocument();
});

it("tells a planner with the selector to pick an employee when their own view is empty", async () => {
  viewAsFetch([]);
  render(<ProductionPage principal={{ ...principal, roles: ["foreman"], access_level: "foreman", permissions: { production: "view", myops: "view" } }} mine />);
  expect(await screen.findByText("Вам операции не назначены. Выберите сотрудника, чтобы увидеть его задания.")).toBeInTheDocument();
});

it("keeps the old empty text for staff without the selector", async () => {
  viewAsFetch([]);
  render(<ProductionPage principal={{ ...principal, roles: ["operator"], access_level: "operator", permissions: { myops: "edit" } }} mine />);
  expect(await screen.findByText(/Операции вам пока не назначены/)).toBeInTheDocument();
});

it("shows no employee selector to ordinary staff", async () => {
  const requested: string[] = [];
  viewAsFetch(requested);
  render(<ProductionPage principal={{ ...principal, roles: ["operator"], access_level: "operator", permissions: { myops: "edit" } }} mine />);

  await waitFor(() => expect(requested).toContain("/api/production/my"));
  expect(screen.queryByRole("combobox", { name: "Сотрудник" })).not.toBeInTheDocument();
  expect(requested).not.toContain("/api/production/operators");
});

const fitter: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000002", email: "operator@example.test", name: "Оператор", department: "Производство" },
  roles: ["operator"], access_level: "operator", permissions: { myops: "edit" },
};

// Мастер у своих заданий: видит норму и «факт / норма» (оператор — нет, владелец 20.11).
const masterFitter: Principal = { ...fitter, permissions: { myops: "edit", production: "view" } };

function readyTask(readiness: ProductionOperation["readiness"], extra: Partial<ProductionOperation> = {}): ProductionTask {
  return { ...task, operations: [{ ...task.operations[0], position: 2, first: false, readiness, ...extra }] };
}

function fitterFetch(mine: ProductionTask, extra: (path: string, init?: RequestInit) => Response | null = () => null) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const handled = extra(path, init);
    if (handled) return handled;
    if (path === "/api/production/my") return json({ tasks: [mine] });
    if (path === "/api/production/my/execution") return json({ session: null, boxes: [] });
    if (path.endsWith("/inputs")) return json({ boxes: [], materials: [] });
    if (path === "/api/production/qc/rework") return json({ items: [], box_rework: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
}

// «На доработке» вверху «Моих заданий» (22.12): раньше строка пряталась в окне ЭТК выполненной операции и только у заданий по ПФ.
const reworkOwed = { items: [{ serial_id: "s1", short: ".КБ1.3", number: "FRX.591К.3.КБ1.3", reason: "Скол изолятора", attempt: 1, project: "591К.3", item_index: "КБ1" }], box_rework: [] };
it.each([["обычное задание", undefined], ["задание по ПФ", [{ position: 1, code: "OP-01" }]]])("shows owed rework above «Сейчас» by one read, the counter unchanged: %s", async (_kind, etk_ops) => {
  const final = { ...task.operations[0], final: true, etk_ops } as ProductionOperation;
  const done = { ...task, id: "70000000-0000-0000-0000-000000000009", operations: [{ ...final, id: "71000000-0000-0000-0000-000000000009", state: "выполнена" }] };
  const spy = fitterFetch(task, (path) => {
    if (path === "/api/production/my") return json({ tasks: [{ ...task, operations: [final] }, done] });
    return path === "/api/production/qc/rework" ? json(reworkOwed) : null;
  });
  render(<ProductionPage principal={fitter} mine />);
  const block = await screen.findByRole("region", { name: "Доработка от ОТК" });
  expect(within(block).getByRole("heading", { name: "На доработке · 1 шт" })).toBeInTheDocument();
  expect(within(block).getByRole("button", { name: "Сдать после доработки FRX.591К.3.КБ1.3" })).toBeInTheDocument();
  const now = screen.getByRole("region", { name: "Сейчас" });
  expect(block.compareDocumentPosition(now) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.getByText("к выполнению: 1")).toBeInTheDocument();
  const reads = () => spy.mock.calls.map(([input]) => String(input)).filter((path) => path.includes("rework"));
  expect(reads()).toEqual(["/api/production/qc/rework"]);
  // Окно ЭТК открыто — второй раз доработка не показана и не спрошена.
  fireEvent.click(within(now).getByRole("button", { name: /^(ЭТК|Инструкция)$/ }));
  await screen.findByRole("dialog");
  expect(screen.getAllByRole("button", { name: /Сдать после доработки/, hidden: true })).toHaveLength(1);
  expect(reads()).toHaveLength(1);
});

it("shows no rework block when nothing is owed, and none in another employee's queue", async () => {
  const spy = fitterFetch(task);
  const { unmount } = render(<ProductionPage principal={fitter} mine />);
  await screen.findByRole("region", { name: "Сейчас" });
  await waitFor(() => expect(spy.mock.calls.some(([input]) => String(input) === "/api/production/qc/rework")).toBe(true));
  expect(screen.queryByRole("region", { name: "Доработка от ОТК" })).toBeNull();
  unmount();
  vi.restoreAllMocks();
  const asked: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/production/operators") return json({ operators: [{ id: "employee", name: "Петров", site: "ЦАР" }] });
    if (path.includes("/my/execution")) return json({ session: null, boxes: [] });
    if (path.startsWith("/api/production/my")) return json({ tasks: path.includes("operator_id") ? [task] : [], can_act: true });
    if (path === "/api/production/qc/rework") { asked.push(path); return json(reworkOwed); }
    return json({ items: [], units: [] });
  });
  render(<ProductionPage principal={{ ...fitter, permissions: { myops: "edit", production: "edit" } }} mine />);
  fireEvent.change(await screen.findByRole("combobox", { name: "Сотрудник" }), { target: { value: "employee" } });
  await screen.findByRole("region", { name: "Сейчас" });
  expect(screen.queryByRole("region", { name: "Доработка от ОТК" })).toBeNull();
  expect(asked).toEqual([]);
});

const readyBoxes = [
  { id: "74000000-0000-0000-0000-000000000011", number: "000011-1", quantity: "6", operation_position: 1, stage: "Разделка" },
  { id: "74000000-0000-0000-0000-000000000012", number: "000012-9", quantity: "4", operation_position: 1, stage: "Разделка" },
];

it("shows the input readiness line on the fitter's card", async () => {
  fitterFetch(readyTask({ state: "waiting_master", text: "ждёт: Разделка — коробка ещё у мастера", boxes: [] }));
  render(<ProductionPage principal={fitter} mine />);
  expect(await screen.findByText("ждёт: Разделка — коробка ещё у мастера")).toBeInTheDocument();
});

it("starts by tapping ready box chips and keeps typed numbers as a fallback", async () => {
  let payload: unknown;
  fitterFetch(readyTask({ state: "ready", text: "можно начинать", boxes: readyBoxes }, { remaining: "10" }), (path, init) => {
    if (path.endsWith("/work/start") && init?.method === "POST") { payload = JSON.parse(String(init.body)); return json({ session: {} }); }
    return null;
  });
  render(<ProductionPage principal={fitter} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "Начать" }));
  const first = await screen.findByRole("button", { name: /000011-1/ });
  const second = screen.getByRole("button", { name: /000012-9/ });
  // Все готовые коробки отмечены сразу: «Начать работу» — ещё одно нажатие.
  expect(first).toHaveAttribute("aria-pressed", "true");
  expect(second).toHaveAttribute("aria-pressed", "true");
  fireEvent.click(second);
  expect(second).toHaveAttribute("aria-pressed", "false");
  fireEvent.click(second);
  fireEvent.click(screen.getByRole("button", { name: "Ввести код вручную" }));
  fireEvent.change(screen.getByLabelText("Номера коробок"), { target: { value: "000099-4, 000011-1" } });
  fireEvent.click(screen.getByRole("button", { name: "Начать работу" }));
  await waitFor(() => expect(payload).toEqual({ inputs: ["000011-1", "000012-9", "000099-4"], materials: [] }));
});

it("offers the remainder of the fitter's share as one tap, the field itself starts empty", async () => {
  const session = {
    id: "76000000-0000-0000-0000-000000000002", task_id: task.id, operation_id: task.operations[0].id,
    operator_id: fitter.user.id, status: "В работе", started_at: "2026-09-22T09:00:00+02:00",
    paused_at: null, pause_seconds: 0, finished_at: null, version: 1,
  };
  fitterFetch(readyTask({ state: "ready", text: "можно начинать", boxes: [] }, { remaining: "7" }), (path) => {
    if (path === "/api/production/my/execution") return json({ session, boxes: [] });
    return null;
  });
  render(<ProductionPage principal={fitter} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "Сдать…" }));
  const input = await screen.findByLabelText("Годные изделия");
  expect(input).toHaveValue("");
  fireEvent.click(screen.getByRole("button", { name: "Вписать 7 шт" }));
  expect(input).toHaveValue("7");
});

it("opens the operation's ETK read-only on that operation through the production endpoint", async () => {
  const etk = {
    id: "80000000-0000-0000-0000-000000000001", version: 1, project: "591K.3", item_index: "КБ1", product_name: "Жгут",
    source_calculation: "", deadline: null, status: "Выдана", revision: 1, manual_operation_keys: [],
    created_at: "2026-09-20T09:00:00+02:00", updated_at: "2026-09-20T09:00:00+02:00", issued_at: "2026-09-20T09:00:00+02:00",
    document: { operations: [
      { position: 1, code: "OP-01", title: "Разделка кабеля" },
      { position: 2, code: "OP-02", title: "Опрессовка терминалов" },
    ] },
  };
  fitterFetch(readyTask({ state: "ready", text: "можно начинать", boxes: [] }, { code: "OP-02" }), (path) => {
    if (path.endsWith("/etk")) return json({ card: etk, focus: { position: 2, code: "OP-02" } });
    if (path.includes("/api/techcards/projects/")) return json({ items: [] });
    return null;
  });
  render(<ProductionPage principal={fitter} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "ЭТК" }));
  // Только операция задания: без списка операций ЭТК слева и без «← Назад / Далее» к чужим операциям.
  expect(await screen.findByRole("heading", { name: /Опрессовка терминалов/ })).toBeInTheDocument();
  expect(screen.queryByRole("navigation", { name: "Маршрут ЭТК" })).not.toBeInTheDocument();
  expect(screen.queryByText("Разделка кабеля")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Назад|Далее/ })).not.toBeInTheDocument();
  expect(document.querySelector(".etk-sheet")).not.toBeNull();
  expect(screen.queryByRole("button", { name: "Выпустить ЭТК" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Пересобрать/ })).not.toBeInTheDocument();
});

it("opens the fitter's ETK in a window with «Оснастка» and «Ход операции» expanded, the rest collapsed, and remembers what this user changed", async () => {
  window.localStorage.clear();
  const etk = {
    id: "80000000-0000-0000-0000-000000000001", version: 1, project: "591K.3", item_index: "КБ1", product_name: "Жгут",
    source_calculation: "", deadline: null, status: "Выдана", revision: 1, manual_operation_keys: [],
    created_at: "2026-09-20T09:00:00+02:00", updated_at: "2026-09-20T09:00:00+02:00", issued_at: "2026-09-20T09:00:00+02:00",
    document: {
      operations: [{ position: 2, code: "OP-02", title: "Опрессовка терминалов",
        card: { name: "Опрессовка терминалов", safety: "Работать в очках", steps: [{ number: "1", kind: "Операция", text: "Обжать терминал" }] } }],
      connections: [
        { wire: "НВ4 0,2 белый", from: { end: "A1", conn: "DS1071", pin: 3 }, to: { end: "B1", conn: "XHP-4", pin: 2 } },
        { wire: "НВ4 0,2 красный", from: { end: "A1", conn: "DS1071", pin: 1 }, to: { end: "B1", conn: "XHP-4", pin: 1 } },
      ],
    },
  };
  const seen: string[] = [];
  fitterFetch(readyTask({ state: "ready", text: "можно начинать", boxes: [] }, { code: "OP-02" }), (path) => {
    seen.push(path);
    if (path.endsWith("/etk")) return json({ card: etk, focus: { position: 2, code: "OP-02" } });
    // У монтажника нет раздела «Проекты»: чертёж КБ ему не читается — схема строится по ЭТК.
    if (path.includes("/harness/")) return new Response(JSON.stringify({ detail: "Раздел «Проекты» вам не открыт." }), { status: 403, headers: { "Content-Type": "application/json" } });
    if (path.includes("/api/techcards/projects/")) return json({ items: [] });
    return null;
  });
  const first = render(<ProductionPage principal={fitter} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "ЭТК" }));
  // Окно поверх списка (16.10): ЭТК не раздвигает карточки, закрывается кнопкой.
  const dialog = await screen.findByRole("dialog", { name: "ЭТК: Разделка" });
  const steps = await within(dialog).findByRole("region", { name: "Ход операции" });
  expect(steps.querySelector("details")).toHaveAttribute("open");
  expect(screen.getByRole("region", { name: "Оснастка" }).querySelector("details")).toHaveAttribute("open");
  expect(screen.getByRole("region", { name: "Вход" }).querySelector("details")).not.toHaveAttribute("open");
  expect(screen.getByText("Требование безопасности").closest("details")).not.toHaveAttribute("open");
  const schema = screen.getByText("Схема Э4").closest("details")!;
  expect(schema).not.toHaveAttribute("open");
  // Схема строится только открытой: чертёж не запрошен, пока блок закрыт.
  expect(seen.some((path) => path.includes("/harness/"))).toBe(false);

  fireEvent.click(screen.getByText("Схема Э4"));
  // Чертежа монтажнику не прочитать — схема связей по таблице соединений ЭТК, как в генераторе (владелец 14.10).
  const map = await screen.findByRole("img", { name: "Провода с контакта на контакт, сростки и хвосты" });
  expect([...map.querySelectorAll('[data-end="A1"] .pin-links-row')].map((row) => `${row.getAttribute("data-pin")}:${row.getAttribute("data-wires") ?? ""}`))
    .toEqual(["1:2", "2:", "3:1"]);
  expect([...map.querySelectorAll(".pin-links-line")].map((line) => `${line.getAttribute("data-a")}→${line.getAttribute("data-b")}`)).toEqual(["A1·3→B1·2", "A1·1→B1·1"]);
  expect(screen.queryByText("Таблица соединений · 2")).toBeNull();
  expect(map.closest(".etk-e4")).toBeNull();

  // Закрыл «Ход операции» — запомнилось «закрыт»; открыл «Вход» — «открыт».
  fireEvent.click(within(steps).getByText("Ход операции"));
  await waitFor(() => expect(steps.querySelector("details")).not.toHaveAttribute("open"));
  fireEvent.click(within(screen.getByRole("region", { name: "Вход" })).getByText("Вход"));
  await waitFor(() => expect(window.localStorage.getItem(`etk-fold:${fitter.user.id}:sec:Вход`)).toBe("1"));
  expect(window.localStorage.getItem(`etk-fold:${fitter.user.id}:sec:Ход операции`)).toBe("0");
  expect(window.localStorage.getItem(`etk-fold:${fitter.user.id}:schema`)).toBe("1");
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  first.unmount();

  render(<ProductionPage principal={fitter} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "ЭТК" }));
  expect((await screen.findByRole("region", { name: "Ход операции" })).querySelector("details")).not.toHaveAttribute("open");
  expect(screen.getByRole("region", { name: "Вход" }).querySelector("details")).toHaveAttribute("open");
  expect(screen.getByRole("region", { name: "Оснастка" }).querySelector("details")).toHaveAttribute("open");
  window.localStorage.clear();
});

// «ЭТК у стола» (редизайн 10.12, макет 02): оглавление блоков слева, окно на «Ходе операции», подробности работы свёрнуты,
// «Начать» — в строке действий окна.
it("opens the fitter's ETK at the bench: contents 1–6, «Ход операции» current, «Начать» in the window's action row", async () => {
  const etk = {
    id: "80000000-0000-0000-0000-000000000002", version: 1, project: "591K.3", item_index: "КБ1", product_name: "Жгут",
    source_calculation: "", deadline: null, status: "Выдана", revision: 1, manual_operation_keys: [],
    created_at: "2026-09-20T09:00:00+02:00", updated_at: "2026-09-20T09:00:00+02:00", issued_at: "2026-09-20T09:00:00+02:00",
    document: { operations: [{ position: 2, code: "OP-02", title: "Опрессовка терминалов",
      card: { name: "Опрессовка терминалов", steps: [{ number: "1", kind: "Операция", text: "Обжать терминал" }], defects: "Недосыл: терминал не дошёл; Надрез изоляции: видна жила" } }] },
  };
  fitterFetch(readyTask({ state: "ready", text: "можно начинать", boxes: readyBoxes }), (path) => {
    if (path.endsWith("/etk")) return json({ card: etk, focus: { position: 2, code: "OP-02" } });
    if (path.includes("/api/techcards/projects/")) return json({ items: [] });
    return null;
  });
  render(<ProductionPage principal={fitter} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "ЭТК" }));
  const dialog = await screen.findByRole("dialog", { name: "ЭТК: Разделка" });
  const contents = await within(dialog).findByRole("navigation", { name: "Содержание операции" });
  // Номера — по блокам, которые операция показывает (порядок ЭТК, erp-screens §6).
  await waitFor(() => expect(within(contents).getAllByRole("button").map((button) => button.textContent).slice(0, 4))
    .toEqual(["1Вход", "2Оснастка", "3Ход операции", "4Дефекты · 1"]));
  expect(within(contents).getByRole("button", { name: /Ход операции/ })).toHaveAttribute("aria-current", "true");
  // Нажал «Дефекты» — блок раскрылся.
  fireEvent.click(within(contents).getByRole("button", { name: /Дефекты/ }));
  expect(within(dialog).getByLabelText("Типовые дефекты")).toHaveAttribute("open");
  // План, срок, «вместе с» — свёрнутой строкой; схема ПФ и станки — ниже операции.
  expect(within(dialog).getByText(/^О работе/).closest("details")).not.toHaveAttribute("open");
  const foot = dialog.querySelector(".win-foot") as HTMLElement;
  expect(foot).toHaveTextContent("можно начинать");
  // «Простой…» — в строке действий окна, не в свёрнутом «О работе».
  expect(within(foot).getByRole("button", { name: "Простой…" })).toBeInTheDocument();
  expect(within(dialog).getByText(/^О работе/).closest("details")?.querySelector("button[aria-haspopup='dialog']")).toBeNull();
  // Две коробки одного этапа: «Начать» закрывает ЭТК и открывает окно выбора коробок — не окно на окне.
  fireEvent.click(within(foot).getByRole("button", { name: "Начать" }));
  expect(await screen.findByRole("dialog", { name: "Начать работу" })).toBeInTheDocument();
  expect(screen.queryByRole("dialog", { name: "ЭТК: Разделка" })).not.toBeInTheDocument();
});

it("«Начать» в окне ЭТК у стола не закрывает окно: работа начинается, монтажник остаётся читать", async () => {
  let started = 0;
  fitterFetch(readyTask({ state: "ready", text: "можно начинать", boxes: [readyBoxes[0]] }), (path, init) => {
    if (path.endsWith("/work/start") && init?.method === "POST") { started += 1; return json({ session: {} }); }
    if (path.endsWith("/etk")) return json({ card: { id: "80000000-0000-0000-0000-000000000003", version: 1, project: "591K.3", item_index: "КБ1", product_name: "Жгут", source_calculation: "", deadline: null, status: "Выдана", revision: 1, manual_operation_keys: [], created_at: "2026-09-20T09:00:00+02:00", updated_at: "2026-09-20T09:00:00+02:00", issued_at: "2026-09-20T09:00:00+02:00", document: { operations: [] } }, focus: { position: 2, code: "OP-02" } });
    if (path.includes("/api/techcards/projects/")) return json({ items: [] });
    return null;
  });
  render(<ProductionPage principal={fitter} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "ЭТК" }));
  const dialog = await screen.findByRole("dialog", { name: "ЭТК: Разделка" });
  fireEvent.click(within(dialog.querySelector(".win-foot") as HTMLElement).getByRole("button", { name: "Начать" }));
  await waitFor(() => expect(started).toBe(1));
  expect(screen.getByRole("dialog", { name: "ЭТК: Разделка" })).toBeInTheDocument();
  expect(screen.queryByRole("dialog", { name: "Начать работу" })).not.toBeInTheDocument();
});

it("при открытом простое полоса «Сейчас» говорит «Простой», главная кнопка — «Закончить простой», «Сдать…» вторая", async () => {
  const session = {
    id: "76000000-0000-0000-0000-000000000009", task_id: task.id, operation_id: task.operations[0].id,
    operator_id: fitter.user.id, status: "В работе", started_at: "2026-09-22T09:00:00+02:00",
    paused_at: null, pause_seconds: 0, finished_at: null, version: 1,
  };
  fitterFetch(readyTask({ state: "ready", text: "можно начинать", boxes: [] }), (path) => {
    if (path === "/api/production/my/execution") return json({ session, boxes: [] });
    if (path === "/api/production/downtime/open") return json({ downtimes: [{
      id: "d9", task_id: task.id, operation_id: task.operations[0].id, operator_id: fitter.user.id, operator_name: "Элина", whole_task: false,
      reason: "no_material", reason_name: "Нет материала", comment: "", started_at: "2026-09-22T09:30:00+02:00", started_by_name: "Элина",
      ended_at: null, ended_by_name: "", open: true, seconds: 600, project: "591K.3", task_number: "ПЗ-0001", item: "КБ1", stage: "Разделка",
    }] });
    return null;
  });
  render(<ProductionPage principal={fitter} mine />);
  const strip = await screen.findByRole("region", { name: "Сейчас" });
  await waitFor(() => expect(within(strip).getAllByRole("button", { name: "Закончить простой" })).toHaveLength(1));
  expect(strip.querySelector(".mo-now-kicker")?.textContent).toMatch(/^Простой · Нет материала · с /);
  expect(strip.querySelector(".mo-now-actions > .primary")?.textContent).toBe("Закончить простой");
  expect(within(strip).getByRole("button", { name: "Сдать…" })).toHaveClass("secondary");
});

it("loads the ETK sketches of the fitter's operation through the production endpoints, not the techcards ones", async () => {
  const etk = {
    id: "80000000-0000-0000-0000-000000000001", version: 1, project: "591K.3", item_index: "КБ1", product_name: "Жгут",
    source_calculation: "", deadline: null, status: "Выдана", revision: 1, manual_operation_keys: [],
    created_at: "2026-09-20T09:00:00+02:00", updated_at: "2026-09-20T09:00:00+02:00", issued_at: "2026-09-20T09:00:00+02:00",
    document: { operations: [{ position: 1, code: "OP-01", title: "Разделка кабеля" }] },
  };
  const seen: string[] = [];
  fitterFetch(readyTask({ state: "ready", text: "можно начинать", boxes: [] }, { code: "OP-01" }), (path) => {
    seen.push(path);
    if (path.endsWith("/etk")) return json({ card: etk, focus: { position: 1, code: "OP-01" } });
    if (path.endsWith("/etk/sketches")) return json({ items: [{ operation_key: "OP-01::::", file_name: "a.png", size: 3, uploaded_by: "Технолог", uploaded_at: "2026-09-20T10:00:00+02:00" }] });
    return null;
  });
  render(<ProductionPage principal={fitter} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "ЭТК" }));
  await waitFor(() => expect(document.querySelector(".etk-sketch img")).not.toBeNull());
  expect(document.querySelector(".etk-sketch img")?.getAttribute("src")).toMatch(/^\/api\/production\/my\/tasks\/.+\/operations\/.+\/etk\/sketches\/OP-01%3A%3A%3A%3A\?v=/);
  expect(seen.some((path) => path.endsWith("/etk/sketches"))).toBe(true);
  expect(seen.some((path) => path.includes("/api/techcards/") && path.includes("/sketches"))).toBe(false);
});

// Демо «задачи монтажника на этапе 3» (владелец 16.10): ждущий этап не зелёный, счётчик — только активные, код операции
// монтажнику не показывается.
it("greys out «Начать» on a stage waiting for its input with the reason next to it and counts only active cards", async () => {
  const waiting = readyTask({ state: "waiting_stage", text: "ждёт этап 1 «Разделка»: сдано 0 из 10", boxes: [], source_position: 1, handed: "0", need: "10" });
  const finished: ProductionTask = { ...task, id: "70000000-0000-0000-0000-000000000009", operations: [{
    ...task.operations[0], id: "71000000-0000-0000-0000-000000000009", state: "выполнена", fact: { good: "10", defect: "0", processed: "10" },
  }] };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/production/my") return json({ tasks: [waiting, finished] });
    if (path === "/api/production/my/execution") return json({ session: null, boxes: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ProductionPage principal={fitter} mine />);

  // Ждёт вход: в полосе «Сейчас» вместо «Начать» — причина словами (на планшете подсказок нет).
  expect(await screen.findByText("ждёт этап 1 «Разделка»: сдано 0 из 10")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Начать" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Начать работу" })).not.toBeInTheDocument();
  expect(screen.getByText("к выполнению: 1", { selector: ".page-count" })).toBeInTheDocument();
  expect(screen.getByText("Выполнено · 1")).toBeInTheDocument();
  expect(screen.queryByText("OP-01")).not.toBeInTheDocument();
  expect(screen.queryByText("Ещё не сдавали")).not.toBeInTheDocument();
});

it("shows the fitter's own share, what was handed of it and how many pieces can be started now", async () => {
  // `output` — сданное по доле, число сервера (обход 17.12, MYOPS-02: не «доля − остаток»).
  const share = { operator_id: fitter.user.id, quantity: 4, planned_start: "2026-09-22T09:00:00+02:00", planned_finish: "2026-09-22T09:06:00+02:00", started_at: null, finished_at: null, output: "1" };
  fitterFetch(readyTask({ state: "ready", text: "можно начинать", boxes: readyBoxes, available: "10" },
    { my_share: share, remaining: "3", fact: { good: "5", defect: "0", processed: "5" }, state: "в работе" }));
  render(<ProductionPage principal={masterFitter} mine />);

  // Полоса «Сейчас»: своих осталось 3, сдано 1 из своих 4; на входе 10 шт, осталось сделать 3.
  expect(await screen.findByText("можно начать · в 2 коробках на входе 10 шт")).toBeInTheDocument();
  expect(screen.getByText("1 из 4")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Начать" })).toBeEnabled();
  const details = await openJob("Разделка");
  expect(within(details).getByText("ваша доля 4 из 10")).toBeInTheDocument();
  expect(within(details).getByText("сдано вами 1 из 4 · по этапу 5 из 10")).toBeInTheDocument();
  // Норма — на свою долю: 2 мин подготовки + 1 мин × 4 шт.
  expect(within(details).getByText("норма 0,1 ч на 4 шт (подготовка 2 мин + 1 мин на изделие)")).toBeInTheDocument();
});

it("says once that the work was started earlier than planned", async () => {
  const share = { operator_id: fitter.user.id, quantity: null, planned_start: "2026-09-22T09:00:00+02:00", planned_finish: "2026-09-22T11:50:00+02:00", started_at: "2026-09-22T06:22:00+02:00", finished_at: null };
  fitterFetch(readyTask({ state: "ready", text: "можно начинать", boxes: [] }, { my_share: share }));
  render(<ProductionPage principal={fitter} mine />);
  await openJob("Разделка");
  expect(await screen.findByText("— начато раньше на 2 ч 38 мин")).toBeInTheDocument();
  expect(screen.getAllByText(/начато раньше/)).toHaveLength(1);
  expect(screen.getByText(/^взял 22.09/)).toBeInTheDocument();
});

it("«Начать» с тремя коробками по 20 и остатком 30: отмечены две, строка «отмечено 40 шт из 30 нужно», третью можно добавить", async () => {
  const three = [...readyBoxes.slice(0, 1), readyBoxes[1], { ...readyBoxes[1], id: "74000000-0000-0000-0000-000000000013", number: "000013-5" }].map((box) => ({ ...box, quantity: "20" }));
  fitterFetch(readyTask({ state: "ready", text: "можно начинать", boxes: three }, { remaining: "30" }));
  render(<ProductionPage principal={fitter} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "Начать" }));
  await screen.findByRole("button", { name: "Начать работу" });
  expect(screen.getByRole("button", { name: /000011-1/ })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByRole("button", { name: /000012-9/ })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByRole("button", { name: /000013-5/ })).toHaveAttribute("aria-pressed", "false");
  expect(document.querySelector(".sw-covered")?.textContent?.replace(/\u00a0/g, " ")).toContain("отмечено 40 шт из 30 нужно");
});

it("keeps «Начать» disabled with a reason once every box is unticked, then lets it go", async () => {
  fitterFetch(readyTask({ state: "ready", text: "можно начинать", boxes: readyBoxes }, { remaining: "10" }));
  render(<ProductionPage principal={fitter} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "Начать" }));
  const go = await screen.findByRole("button", { name: "Начать работу" });
  expect(go).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: /000011-1/ }));
  fireEvent.click(screen.getByRole("button", { name: /000012-9/ }));
  expect(go).toBeDisabled();
  expect(screen.getByText("Выберите коробку или введите её код")).toBeInTheDocument();
  expect(screen.queryByLabelText("Номера коробок")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /000011-1/ }));
  expect(go).toBeEnabled();
  expect(screen.queryByText("Выберите коробку или введите её код")).not.toBeInTheDocument();
});

it("limits the «Годные» prefill by the taken input boxes", async () => {
  expect(goodPrefill("7", undefined)).toBe("7");
  expect(goodPrefill("7", null)).toBe("7");
  expect(goodPrefill("7", "4")).toBe("4");
  expect(goodPrefill("7", "12")).toBe("7");
  expect(goodPrefill(undefined, "4")).toBe("");
  const session = {
    id: "76000000-0000-0000-0000-000000000003", task_id: task.id, operation_id: task.operations[0].id,
    operator_id: fitter.user.id, status: "В работе", started_at: "2026-09-22T09:00:00+02:00",
    paused_at: null, pause_seconds: 0, finished_at: null, version: 1, input_limit: "4",
  };
  fitterFetch(readyTask({ state: "ready", text: "можно начинать", boxes: [] }, { remaining: "7" }), (path) => {
    if (path === "/api/production/my/execution") return json({ session, boxes: [] });
    return null;
  });
  render(<ProductionPage principal={fitter} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "Сдать…" }));
  const input = await screen.findByLabelText("Годные изделия");
  expect(input).toHaveValue("");
  fireEvent.click(screen.getByRole("button", { name: "Вписать 4 шт" }));
  expect(input).toHaveValue("4");
});

it("titles an overdue operation that was never started «Просрочено · план», a started one «Начато ранее»", async () => {
  const old = { planned_start: "2026-10-04T09:00:00+02:00", planned_finish: "2026-10-04T12:00:00+02:00" };
  const idle = readyTask({ state: "ready", text: "можно начинать", boxes: [] }, old);
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-10-05T10:00:00+02:00"));
  try {
    fitterFetch(idle);
    const { unmount } = render(<ProductionPage principal={fitter} mine />);
    expect(await screen.findByText(/Просрочено · план 04\.10/)).toBeInTheDocument();
    expect(screen.queryByText(/Начато ранее/)).not.toBeInTheDocument();
    unmount();
    const begun = readyTask({ state: "ready", text: "можно начинать", boxes: [] }, { ...old, fact: { processed: "3", good: "3", defect: "0" } } as Partial<ProductionOperation>);
    vi.restoreAllMocks();
    fitterFetch(begun);
    render(<ProductionPage principal={fitter} mine />);
    expect(await screen.findByText(/Начато ранее · 04\.10/)).toBeInTheDocument();
  } finally { vi.useRealTimers(); }
});

// Работа за сотрудника (12.10.2026): мастер с правкой планирования делает всё, что монтажник, — от его имени.
it("lets a master work for a fitter: banner, start on her behalf with a replay key", async () => {
  const fitterId = "10000000-0000-0000-0000-000000000002";
  const calls: Array<{ path: string; key: string | null }> = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (init?.method === "POST") {
      calls.push({ path, key: new Headers(init.headers).get("Idempotency-Key") });
      return json({ session: {} });
    }
    calls.push({ path, key: null });
    if (path.includes("/etk")) throw new Error(`ЭТК не нужна: ${path}`);
    if (path.startsWith("/api/production/my/execution")) return json({ session: null, boxes: [] });
    if (path.startsWith("/api/production/my")) return path.includes("operator_id")
      ? json({ tasks: [{ ...task, operations: [{ ...task.operations[0], readiness: { state: "ready", text: "можно начинать", boxes: [] } }] }], can_act: true })
      : json({ tasks: [], can_act: true });
    if (path === "/api/production/operators") return json({ viewer_site: "ЦАР", operators: [{ id: fitterId, name: "Оператор", site: "ЦАР" }] });
    if (path.includes("/inputs")) return json({ boxes: [], materials: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ProductionPage principal={{ ...principal, permissions: { production: "edit", myops: "edit" } }} mine />);

  fireEvent.change(await screen.findByRole("combobox", { name: "Сотрудник" }), { target: { value: fitterId } });
  expect(await screen.findByText("Работаете за сотрудника Оператор")).toBeInTheDocument();
  expect(screen.queryByText(/только просмотр/)).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Вернуться к моим заданиям" })).toBeInTheDocument();
  expect(await screen.findByText("можно начинать")).toBeInTheDocument();
  const details = await openJob("Разделка");
  expect(within(details).getByText(/^план /, { selector: ".mo-window" })).toHaveTextContent(/^план 22\.09 \d\d:00–\d\d:12$/);
  // Мастеру код операции виден (монтажнику — нет).
  expect(within(details).getByText("OP-01", { selector: ".op-code" })).toBeInTheDocument();
  fireEvent.keyDown(details, { key: "Escape" });
  // Первая операция без выданных партий — «Начать» начинает сразу, одним нажатием.
  fireEvent.click(screen.getByRole("button", { name: "Начать" }));

  await waitFor(() => expect(calls.some((call) => call.path.endsWith(`/work/start?on_behalf_of=${fitterId}`))).toBe(true));
  expect(calls.find((call) => call.path.includes("/work/start"))?.key).toBeTruthy();
  expect(calls.some((call) => call.path.endsWith(`/inputs?operator_id=${fitterId}`))).toBe(true);
});

it("puts pause and «Сдать…» on the running card with its timer, and the fact against the norm on a finished one", async () => {
  const startedAt = new Date(Date.now() - 42 * 60_000).toISOString();
  const session = {
    id: "76000000-0000-0000-0000-000000000005", task_id: task.id, operation_id: task.operations[0].id,
    operator_id: fitter.user.id, status: "В работе", started_at: startedAt, pause_started_at: null, pause_seconds: 0,
  };
  const finished: ProductionTask = { ...task, id: "70000000-0000-0000-0000-000000000008", operations: [{
    ...task.operations[0], state: "выполнена", fact: { good: "10", defect: "0", processed: "10" },
    time_fact: { actual_seconds: 98 * 60, norm_seconds: 90 * 60, percent: 109, finishes: 1 },
  }] };
  const posted: Array<{ path: string; key: string | null }> = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (init?.method === "POST") { posted.push({ path, key: new Headers(init.headers).get("Idempotency-Key") }); return json({ session }); }
    if (path === "/api/production/my") return json({ tasks: [finished, task] });
    if (path === "/api/production/my/execution") return json({ session, boxes: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ProductionPage principal={masterFitter} mine />);

  // Начало 42 мин назад: после полуночи это вчера — тогда с датой («в работе с 16.10 23:58»).
  expect(await screen.findByText(/^Сейчас в работе · с (\d\d\.\d\d )?\d\d:\d\d · 0:4[12]$/)).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: /Идёт работа/ })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Начать" })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Сдать…" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Пауза" }));
  await waitFor(() => expect(posted).toEqual([{ path: `/api/production/work/${session.id}/pause`, key: `${session.id}:pause:0:` }]));
  // Факт против нормы — в подробностях выполненной работы.
  fireEvent.click(document.querySelector(".mo-finished .mo-col-op button") as HTMLElement);
  expect(await screen.findByText("факт 1:38 · норма 1:30 · 109 %")).toBeInTheDocument();
});

it.each([null, "cutting-group"])("shows orphan session controls only for standalone work (%s)", async (cuttingGroupId) => {
  const session = {
    id: "orphan-session", task_id: task.id, operation_id: task.operations[0].id,
    operator_id: fitter.user.id, status: "В работе", started_at: new Date().toISOString(),
    pause_started_at: null, pause_seconds: 0, cutting_group_id: cuttingGroupId,
  };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/production/my") return json({ tasks: [] });
    if (path === "/api/production/my/execution") return json({ session, boxes: [] });
    if (path.startsWith("/api/production/cutting-groups")) return json({ groups: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  const { container } = render(<ProductionPage principal={fitter} mine />);
  if (cuttingGroupId) {
    await screen.findByText(/Операции вам пока не назначены/);
    expect(container.querySelector(".execution-current")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Отменить начало…" })).not.toBeInTheDocument();
  } else {
    // Идёт работа вне очереди — панель вверху; «операции не назначены» под ней была бы неправдой.
    expect(await screen.findByRole("heading", { name: "Идёт работа" })).toBeInTheDocument();
    expect(screen.queryByText(/Операции вам пока не назначены/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Пауза" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Отменить начало…" })).toBeInTheDocument();
  }
});

it("counts worked time without pauses", () => {
  expect(clock(5880)).toBe("1:38");
  expect(clock(59)).toBe("0:00");
  const base = { id: "s", task_id: "t", operation_id: "o", operator_id: "u", started_at: "2026-10-12T14:00:00+02:00", input_limit: null };
  expect(workedSeconds({ ...base, status: "В работе", pause_started_at: null, pause_seconds: 600 }, new Date("2026-10-12T15:00:00+02:00"))).toBe(3000);
  expect(workedSeconds({ ...base, status: "Пауза", pause_started_at: "2026-10-12T14:30:00+02:00", pause_seconds: 0 }, new Date("2026-10-12T15:00:00+02:00"))).toBe(1800);
});

const pfPrincipal: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000002", email: "operator@example.test", name: "Оператор", department: "Производство" },
  roles: ["operator"], access_level: "operator", permissions: { myops: "edit" },
};

function mockMine(operation: ProductionOperation) {
  const mine: ProductionTask = { ...task, operations: [{ ...operation, operator_ids: [pfPrincipal.user.id] }] };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/production/my") return json({ tasks: [mine] });
    if (path === "/api/production/my/execution") return json({ session: null, boxes: [] });
    if (path.endsWith("/inputs")) return json({ boxes: [{
      id: "74000000-0000-0000-0000-000000000001", number: "000001-8", code: "180К.11·КБ1·13.10·Б07·3", version: 1, task_id: task.id, operation_id: "x", item: task.item,
      operation_position: 2, operator_id: "x", quantity: "5", consumed: "0", reserved: "0", rejected: "0", available: "5",
      status: "Подтверждена", created_at: "2026-09-22T09:00:00+02:00", closed_at: null, closed_by: null, confirmed_at: null, confirmed_by: null, return_reason: "",
    }], materials: [] });
    if (path.endsWith("/etk")) return json({ card: { document: { operations: [
      { position: 5, card: { steps: [{ kind: "КОНТРОЛЬ", text: "Высота обжима", tolerance: "1,2 мм" }], defects: "" } },
    ] } }, focus: { position: 5, positions: [5, 6, 7], code: "OP-01" } });
    throw new Error(`Unexpected request: ${path}`);
  });
}

it("shows a semi-finished task card: ПФ name, operation numbers, inputs and collapsed requirements", async () => {
  mockMine({ ...task.operations[0], position: 3, stage: "Опрессовка", first: false,
    etk_ops: [{ position: 5, code: "OP-5", stage: "Зачистка" }, { position: 6, code: "OP-6", stage: "Опрессовка" }, { position: 7, code: "OP-7", stage: "Контроль" }] });
  render(<ProductionPage principal={pfPrincipal} mine />);
  expect(await screen.findByText("ПФ 3 · Опрессовка")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Инструкция" })).toBeInTheDocument();
  await openJob("ПФ 3 · Опрессовка");
  expect(screen.getByText("оп. 05–07")).toBeInTheDocument();
  expect(await screen.findByText(/Получить от предыдущей задачи/)).toBeInTheDocument();
  expect(await screen.findByText(/180К\.11·КБ1·13\.10·Б07·3/)).toBeInTheDocument();
  fireEvent.click(screen.getByText("Требования"));
  expect(await screen.findByText(/Контроль: Высота обжима \(допуск: 1,2 мм\)/)).toBeInTheDocument();
});

it("keeps an old one-ETK-operation card as it was: stage name, ЭТК button, no ПФ blocks", async () => {
  mockMine({ ...task.operations[0], first: false });
  render(<ProductionPage principal={pfPrincipal} mine />);
  expect(await screen.findByText("Разделка")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "ЭТК" })).toBeInTheDocument();
  expect(screen.queryByText("Требования")).not.toBeInTheDocument();
  expect(screen.queryByText(/ПФ-/)).not.toBeInTheDocument();
});

it("says when the card got a newer revision than the task was launched with", () => {
  expect(etkRevisionNotice({ pinned: 1, current: 2, newer: true, fallback: null }))
    .toBe("Есть новая ревизия ТК 2 — задание идёт по ревизии 1");
  expect(etkRevisionNotice({ pinned: 2, current: 2, newer: false, fallback: null })).toBe("");
  expect(etkRevisionNotice({ pinned: 1, current: 2, newer: false, fallback: "Ревизия 1 не найдена — показана текущая ЭТК" }))
    .toBe("Ревизия 1 не найдена — показана текущая ЭТК");
  expect(etkRevisionNotice(undefined)).toBe("");
});


it("opens a task from the global search link", async () => {
  window.history.replaceState({}, "", `/?section=production&task=${task.id}`);
  masterFetch(() => null, [task]);
  try {
    render(<ProductionPage principal={principal} />);
    expect(await screen.findByRole("button", { name: /Экран мастера/ })).toBeInTheDocument();
    expect(screen.getAllByText(task.number, { exact: false }).length).toBeGreaterThan(0);
  } finally { window.history.replaceState({}, "", "/"); }
});


it("opens an older task outside the first page of planning", async () => {
  window.history.replaceState({}, "", `/?section=production&task=${task.id}`);
  const fetcher = masterFetch((path) => path.includes("?task=") ? json({ tasks: [task], next_cursor: null }) : null, []);
  try {
    render(<ProductionPage principal={principal} />);
    expect(await screen.findByRole("button", { name: /Экран мастера/ })).toBeInTheDocument();
    expect(fetcher).toHaveBeenCalledWith(expect.stringContaining(`?task=${task.id}`), expect.anything());
  } finally { window.history.replaceState({}, "", "/"); }
});


function cutListTasks(): ProductionTask[] {
  return [1, 2, 3].map((index) => ({
    ...task, id: `cut-task-${index}`, number: `ПЗ-00${index}`, project: "708К.", item: `708К.КБ${index}`, name: `Кабельная сборка ${index}`,
    operations: [{ ...task.operations[0], id: `cut-op-${index}`, position: 1, stage: "Заготовки", first: true,
      operator_ids: [pfPrincipal.user.id], etk_ops: [{ position: 1, code: "CUT", stage: "Резка" }] }],
  }));
}

function mockCutQueue(tasks: ProductionTask[], session: unknown = null) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/production/my") return json({ tasks });
    if (path === "/api/production/my/execution") return json({ session, boxes: [] });
    if (path.endsWith("/inputs")) return json({ boxes: [], materials: [] });
    if (path.endsWith("/etk")) return json({ card: { document: { operations: [] } }, focus: { positions: [1] } });
    throw new Error(`Unexpected request: ${path}`);
  });
}

it("shows every PF assignment as its own card without preloading instructions or machine actions", async () => {
  const fetch = mockCutQueue(cutListTasks());
  render(<ProductionPage principal={pfPrincipal} mine />);
  // Полоса «Сейчас» — первая, две другие — строками «Дальше», у каждой своя «Начать».
  await waitFor(() => expect(screen.getAllByRole("button", { name: "Начать" })).toHaveLength(3));
  expect(jobs()).toHaveLength(3);
  expect(screen.getByRole("table", { name: "Дальше" })).toBeInTheDocument();
  expect(fetch.mock.calls.some(([url]) => String(url).includes("/etk"))).toBe(false);
});

it("keeps the running PF card and prevents starting another assignment", async () => {
  const tasks = cutListTasks();
  mockCutQueue(tasks, { id: "cut-session", task_id: tasks[1].id, operation_id: tasks[1].operations[0].id,
    operator_id: pfPrincipal.user.id, status: "В работе", started_at: new Date().toISOString(), pause_seconds: 0, pause_started_at: null, input_limit: null });
  render(<ProductionPage principal={pfPrincipal} mine />);
  await screen.findByRole("button", { name: "Сдать…" });
  expect(jobs()).toHaveLength(3);
  // Пока идёт работа, другие не начинаются: «Начать» в строках нет, причина — над таблицей.
  expect(screen.queryByRole("button", { name: "Начать" })).not.toBeInTheDocument();
  expect(screen.getByText("Следующую работу можно начать после «Сдать…»")).toBeInTheDocument();
});

it("hides the norm and the fact/norm from the operator, but keeps the plan window", async () => {
  fitterFetch(readyTask({ state: "ready", text: "можно начинать", boxes: readyBoxes, available: "10" },
    { time_fact: { actual_seconds: 98 * 60, norm_seconds: 90 * 60, percent: 109, finishes: 1 } }));
  render(<ProductionPage principal={fitter} mine />);
  expect(await screen.findByRole("button", { name: "Начать" })).toBeInTheDocument();
  await openJob("Разделка");
  expect(screen.getAllByText(/^план /).length).toBeGreaterThan(0);
  expect(screen.queryByText(/норма \d/)).not.toBeInTheDocument();
  expect(screen.queryByText(/факт .* норма/)).not.toBeInTheDocument();
});

function queueFixture() {
  const mk = (suffix: string, number: string): ProductionTask => ({ ...task, id: `70000000-0000-0000-0000-0000000000${suffix}`, number, operations: [{ ...task.operations[0], id: `71000000-0000-0000-0000-0000000000${suffix}`, state: "не начата", mates: [] }] });
  const cut = mk("f1", "ПЗ-0401");
  const other = mk("f2", "ПЗ-0402");
  const row = { key: "k", task_id: cut.id, operation_id: cut.operations[0].id, task_number: "ПЗ-0401", project: "708К.", item: "КБ1", group_number: null,
    wire: "RG316", wire_name: "RG316", wire_title: "RG316", length_mm: "100", planned: "10", done: "0", left: "10", strip_a: null, strip_a_mode: null, strip_b: null,
    strip_b_mode: null, laser_mark: null, marking_mode: null, operator_names: [], warnings: [], blocked: null, setup_change: true, setup_text: "Заправьте RG316" };
  const principal: Principal = {
    user: { id: "10000000-0000-0000-0000-000000000002", email: "operator@example.test", name: "Оператор", department: "Производство" },
    roles: ["operator"], access_level: "operator", permissions: { myops: "edit" },
  };
  return { cut, other, row, principal };
}

it("renders assigned cards without consulting the cutting queue or machine actions", async () => {
  const { cut, other, principal: operatorPrincipal } = queueFixture();
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/production/my") return json({ tasks: [cut, other] });
    if (path === "/api/production/my/execution") return json({ session: null, boxes: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ProductionPage principal={operatorPrincipal} mine />);
  await waitFor(() => expect(screen.getAllByRole("button", { name: "Начать" })).toHaveLength(2));
  expect(jobs()).toHaveLength(2);
  expect(fetch.mock.calls.some(([url]) => /cutting-queue|machine-actions|\/etk/.test(String(url)))).toBe(false);
});

it("restores own assignment cards after viewing another employee", async () => {
  const { cut, other, principal: base } = queueFixture();
  const fitterId = "10000000-0000-0000-0000-000000000009";
  const master: Principal = { ...base, roles: ["foreman"], access_level: "foreman", permissions: { production: "view", myops: "edit" } };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.startsWith("/api/production/my/execution")) return json({ session: null, boxes: [] });
    if (path.startsWith("/api/production/my")) return json({ tasks: path.includes("operator_id") ? [other] : [cut, other] });
    if (path === "/api/production/operators") return json({ viewer_site: "ЦАР", operators: [{ id: fitterId, name: "Монтажник", site: "ЦАР" }] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ProductionPage principal={master} mine />);
  await waitFor(() => expect(screen.getAllByRole("button", { name: "Начать" })).toHaveLength(2));
  fireEvent.change(screen.getByRole("combobox", { name: "Сотрудник" }), { target: { value: fitterId } });
  await screen.findByText("Вид сотрудника Монтажник — только просмотр");
  await waitFor(() => expect(jobs()).toHaveLength(1));
  expect(screen.queryByRole("button", { name: "Начать" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Вернуться к моим заданиям" }));
  await waitFor(() => expect(screen.getAllByRole("button", { name: "Начать" })).toHaveLength(2));
});

// OP-1 (walk 08.12): открытая форма переживает перечитывание очереди. OP-2 добавил автоперечитывание — проверяем, что
// минутный таймер и возврат на вкладку не стирают введённое и не закрывают окно.
const myCalls = (spy: { mock: { calls: unknown[][] } }) => spy.mock.calls.filter(([input]) => String(input) === "/api/production/my").length;
const handInSession = {
  id: "76000000-0000-0000-0000-000000000003", task_id: task.id, operation_id: task.operations[0].id,
  operator_id: fitter.user.id, status: "В работе", started_at: "2026-09-22T09:00:00+02:00",
  paused_at: null, pause_seconds: 0, finished_at: null, version: 1,
};

it("keeps the typed quantity and the open hand-in window through the automatic refresh", async () => {
  const refresh = captureQueueRefresh();
  let loads = 0;
  const spy = fitterFetch(readyTask({ state: "ready", text: "можно начинать", boxes: [] }, { remaining: "7" }), (path) => {
    if (path === "/api/production/my") return json({ tasks: [readyTask({ state: "ready", text: "можно начинать", boxes: [] }, { remaining: loads++ ? "6" : "7" })] });
    if (path === "/api/production/my/execution") return json({ session: handInSession, boxes: [] });
    return null;
  });
  render(<ProductionPage principal={fitter} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "Сдать…" }));
  const input = await screen.findByLabelText("Годные изделия");
  fireEvent.change(input, { target: { value: "5" } });
  const before = myCalls(spy);
  refresh();
  await screen.findByText(/^6\sшт$/, { selector: ".mo-now-big" });
  expect(myCalls(spy)).toBeGreaterThan(before);
  expect(screen.getByRole("dialog", { name: "Сдать работу" })).toBeInTheDocument();
  expect(screen.getByLabelText("Годные изделия")).toBe(input);
  expect(input).toHaveValue("5");
});

it("keeps the box-correction window and its typed quantity through the automatic refresh", async () => {
  const refresh = captureQueueRefresh();
  const operatorPrincipal: Principal = {
    user: { id: "10000000-0000-0000-0000-000000000002", email: "operator@example.test", name: "Оператор", department: "Производство" },
    roles: ["operator"], access_level: "operator", permissions: { myops: "edit" },
  };
  const returned = {
    id: "74000000-0000-0000-0000-000000000002", number: "000002-6", version: 4,
    task_id: task.id, operation_id: task.operations[0].id, item: task.item, operation_position: 2,
    operator_id: operatorPrincipal.user.id, quantity: "10", consumed: "0", reserved: "0", rejected: "0",
    available: "10", status: "Возвращена", created_at: "2026-09-22T09:00:00+02:00",
    closed_at: null, closed_by: null, confirmed_at: null, confirmed_by: null, return_reason: "Пересчитать",
  };
  let loads = 0;
  const spy = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/production/my") return json({ tasks: [{ ...task, operations: [{ ...task.operations[0], remaining: loads++ ? "3" : "4" }] }] });
    if (path === "/api/production/my/execution") return json({ session: null, boxes: [returned] });
    if (path.endsWith("/inputs")) return json({ boxes: [], materials: [] });
    if (path === `/api/production/boxes/${returned.id}/outputs`) return json({ outputs: [{
      id: "75000000-0000-0000-0000-000000000001", good_quantity: "10", defect_quantity: "0",
      finished_at: "2026-09-22T10:00:00+02:00", correction_of_id: null,
    }] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ProductionPage principal={operatorPrincipal} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "Исправить" }));
  const good = await screen.findByLabelText("Годные в коробке 000002-6");
  await waitFor(() => expect(good).toHaveValue("10"));
  fireEvent.change(good, { target: { value: "8" } });
  const before = myCalls(spy);
  refresh();
  await screen.findByText(/^3\sшт$/, { selector: ".mo-now-big" });
  expect(myCalls(spy)).toBeGreaterThan(before);
  expect(screen.getByLabelText("Годные в коробке 000002-6")).toBe(good);
  expect(good).toHaveValue("8");
});

it("skips the automatic refresh while an action is in flight", async () => {
  const refresh = captureQueueRefresh();
  const spy = fitterFetch(readyTask({ state: "ready", text: "можно начинать", boxes: [] }), (path, init) => {
    if (path === "/api/production/my/execution") return json({ session: handInSession, boxes: [] });
    // «Пауза» не отвечает: действие идёт, очередь не перечитывается под ним.
    if (init?.method === "POST") return new Promise<Response>(() => undefined) as unknown as Response;
    return null;
  });
  render(<ProductionPage principal={fitter} mine />);
  fireEvent.click(await screen.findByRole("button", { name: "Пауза" }));
  await waitFor(() => expect(spy.mock.calls.some(([, init]) => (init as RequestInit | undefined)?.method === "POST")).toBe(true));
  const before = myCalls(spy);
  refresh();
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(myCalls(spy)).toBe(before);
});

it("offers «Повторить» after a failed queue load and shows the queue once it loads", async () => {
  let fail = true;
  fitterFetch(readyTask({ state: "ready", text: "можно начинать", boxes: [] }), (path) => {
    if (path === "/api/production/my" && fail) return new Response(JSON.stringify({ detail: "Сервер недоступен" }), { status: 503, headers: { "Content-Type": "application/json" } });
    return null;
  });
  render(<ProductionPage principal={fitter} mine />);
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Сервер недоступен");
  // Ошибка загрузки — не «операций нет» и без счётчика.
  expect(screen.queryByText(/Операции вам пока не назначены/)).not.toBeInTheDocument();
  expect(document.querySelector(".page-count")).toBeNull();
  fail = false;
  fireEvent.click(within(alert).getByRole("button", { name: "Повторить" }));
  expect(await screen.findByRole("button", { name: "Начать" })).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("says «Сотрудник не найден» for an unknown ?operator= and links back to the master's screen", async () => {
  const requested: string[] = [];
  viewAsFetch(requested);
  window.history.replaceState(null, "", "/?section=myops&operator=00000000-0000-0000-0000-00000000dead");
  render(<ProductionPage principal={{ ...principal, roles: ["foreman"], access_level: "foreman", permissions: { production: "view", myops: "view" } }} mine />);
  expect(await screen.findByText("Сотрудник не найден", { selector: ".view-strip span" })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Экран мастера" })).toHaveAttribute("href", "?section=production");
  expect(screen.queryByRole("button", { name: "Повторить" })).not.toBeInTheDocument();
  expect(screen.queryByText(/Вид сотрудника/)).not.toBeInTheDocument();
  expect(screen.queryByText(/Операции сотруднику не назначены/)).not.toBeInTheDocument();
});

it("shows two returned boxes, the rest behind «ещё N…», and the card's mark opens its box", async () => {
  const operatorPrincipal: Principal = {
    user: { id: "10000000-0000-0000-0000-000000000002", email: "operator@example.test", name: "Оператор", department: "Производство" },
    roles: ["operator"], access_level: "operator", permissions: { myops: "edit" },
  };
  const box = (n: number, operationId: string) => ({
    id: `74000000-0000-0000-0000-00000000010${n}`, number: `00010${n}-1`, version: 1, task_id: task.id, operation_id: operationId,
    item: task.item, operation_position: n, operator_id: operatorPrincipal.user.id, quantity: "10", consumed: "0", reserved: "0", rejected: "0",
    available: "10", status: "Возвращена", created_at: "2026-09-22T09:00:00+02:00", closed_at: null, closed_by: null,
    confirmed_at: null, confirmed_by: null, return_reason: "Пересчитать",
  });
  const boxes = [box(1, "other-1"), box(2, "other-2"), box(3, task.operations[0].id)];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/production/my") return json({ tasks: [task] });
    if (path === "/api/production/my/execution") return json({ session: null, boxes });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ProductionPage principal={operatorPrincipal} mine />);
  const more = await screen.findByRole("button", { name: "ещё 1…" });
  expect(screen.getAllByRole("button", { name: "Исправить" })).toHaveLength(2);
  expect(document.getElementById(`returned-box-${boxes[2].id}`)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: /Коробку 000103-1 вернули с ОТК/ }));
  await waitFor(() => expect(document.activeElement?.id).toBe(`returned-box-${boxes[2].id}`));
  expect(more).not.toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: "Исправить" })).toHaveLength(3);
});

it("a failed staff request with a valid ?operator= keeps the employee's queue and offers «Повторить», not «Сотрудник не найден»", async () => {
  const requested: string[] = [];
  const fitterId = viewAsFetch(requested);
  const base = vi.mocked(globalThis.fetch).getMockImplementation()!;
  let staffFails = true;
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
    if (String(input) === "/api/production/operators" && staffFails) {
      return new Response(JSON.stringify({ detail: "Сервер недоступен" }), { status: 503, headers: { "Content-Type": "application/json" } });
    }
    return base(input, init);
  });
  window.history.replaceState(null, "", `/?section=myops&operator=${fitterId}`);
  render(<ProductionPage principal={{ ...principal, roles: ["foreman"], access_level: "foreman", permissions: { production: "view", myops: "view" } }} mine />);
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Не удалось загрузить список сотрудников");
  expect(await screen.findByText("ПЗ-0001", { exact: false, selector: ".mo-now-sub" })).toBeInTheDocument();
  expect(screen.queryByText("Сотрудник не найден")).not.toBeInTheDocument();
  expect(screen.getByText("Вид сотрудника — только просмотр")).toBeInTheDocument();
  staffFails = false;
  fireEvent.click(within(alert).getByRole("button", { name: "Повторить" }));
  expect(await screen.findByText("Вид сотрудника Оператор — только просмотр")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});
