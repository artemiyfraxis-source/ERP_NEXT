import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { failureText, type BoardTask, type ProductionOperation, type ProductionOperator, type ProductionTask } from "./api";
import { DRAG_BAR, DRAG_PF } from "./resourceBoardTypes";

const hoisted = vi.hoisted(() => ({
  draft: null as null | Record<string, unknown>,
  apply: vi.fn(async () => {}), cancel: vi.fn(), preview: vi.fn(async () => {}),
  onApplied: null as null | ((undo: unknown, message: string) => void),
  runsOf: null as null | ((project: string) => Record<string, number>),
}));

vi.mock("./useBoardAutoplan", () => ({
  useBoardAutoplan: (options: { onApplied: (undo: unknown, message: string) => void; runsOf?: (project: string) => Record<string, number> }) => {
    hoisted.onApplied = options.onApplied;
    hoisted.runsOf = options.runsOf ?? null;
    return { draft: hoisted.draft, busy: false, error: "", preview: hoisted.preview, apply: hoisted.apply, cancel: hoisted.cancel };
  },
}));
vi.mock("./ResourceScheme", () => ({
  ResourceScheme: (props: { kb: { task: { id: string }; isFuture: boolean } | null; selected?: string | null; autoplanBusy?: boolean; canEdit?: boolean; onSelect: (key: string | null) => void; onDragStart: (key: string, event: unknown) => void; onAutoplan: () => void; onShowOnGantt: (key: string) => void; onClose?: () => void }) =>
    <div data-testid="scheme" data-kb={props.kb?.task.id} data-selected={props.selected ?? ""} data-autoplan-off={props.autoplanBusy ? "1" : ""} data-can-edit={props.canEdit ? "1" : ""}>
      <button onClick={() => props.onSelect(props.kb?.isFuture ? "tc-9:2" : "o1")}>выбрать ПФ</button>
      <div role="img" aria-label="блок ПФ" draggable onDragStart={(event) => props.onDragStart(props.kb?.isFuture ? "tc-9:2" : "o1", event)} />
      <button onClick={props.onAutoplan}>Автораспределить КБ</button>
      <button onClick={() => props.onShowOnGantt("o1")}>На Ганте</button>
      <button aria-label="Закрыть схему" onClick={props.onClose}>×</button>
    </div>,
}));

import { ResourceBoard, type ResourceBoardProps } from "./ResourceBoard";

const people: ProductionOperator[] = [
  { id: "p1", name: "Иванов Иван", site: "ЦАР" },
  { id: "p2", name: "Петров Пётр", site: "ЦАР" },
  { id: "z1", name: "Зингер Антон", site: "ЖУК" },
];

const equipment = { key: "k", label: "Станок", limited: false };
function operation(id: string, position: number, patch: Partial<ProductionOperation> = {}): ProductionOperation {
  return {
    id, position, code: "", stage: `Этап ${position}`, description: "", seconds_per_unit: "60", setup_seconds: "0", norm_seconds: 3600, operator_ids: [],
    planned_start: null, planned_finish: null, assigned_by: null, shares: [], required_quantity: "10", fact: { good: "0", defect: "0", processed: "0" },
    wip: { ok: "0", closed: "0" }, state: "не начата", ...patch,
  } as ProductionOperation;
}
function task(id: string, project: string, ops: ProductionOperation[], patch: Partial<ProductionTask> = {}): ProductionTask {
  return {
    id, number: `ПЗ-${id}`, version: 3, created_at: "2026-12-01T08:00:00", project, item: "КБ1", name: "", quantity: 10, fulfillment_request_id: null,
    deadline: "2026-12-20", status: "Запущено", launched_by: "Мастер", handed_to: "", planned_start: null, planned_finish: null, assigned: 0, operations: ops, ...patch,
  } as ProductionTask;
}
const asBoard = (item: ProductionTask): BoardTask => ({ ...item, operations: item.operations.map((op) => ({ ...op, equipment })) }) as BoardTask;

const placedOp = operation("o1", 1, {
  stage: "Опрессовка", operator_ids: ["p1"], planned_start: "2026-12-08T09:00:00", planned_finish: "2026-12-08T12:00:00",
  shares: [{ operator_id: "p1", quantity: null, planned_start: "2026-12-08T09:00:00", planned_finish: "2026-12-08T12:00:00", started_at: null, finished_at: null }],
});
const freeOp = operation("o2", 2, { stage: "Резка" });
const live = task("1", "AAA", [placedOp, freeOp]);
const future = asBoard(task("f1", "BBB", [operation("f-1", 1, { stage: "Нарезка" }), operation("f-2", 2, { stage: "Обжим" })],
  { pending: true, techcard_id: "tc-9", techcard_version: 4, quantity: 8, item: "BBBКБ2", number: "Новое" }));

type Call = { path: string; method: string; body: unknown };
let calls: Call[] = [];
let todayBody: Record<string, unknown>;
let answers: Record<string, () => Response>;

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}
function todayOf(patch: Record<string, unknown> = {}) {
  return { today: "2026-12-07", now: "2026-12-07T10:00:00", working_day: true, shift: { start: "09:00", finish: "17:30" }, site: "ЦАР", sites: ["ЦАР", "ЖУК"], can_switch: true,
    people: [{ id: "p1", name: "Иванов Иван", state: "работает" }, { id: "p2", name: "Петров Пётр", state: "свободен" }], plan: [], handed: [],
    overdue: { operations: [], tasks: [], projects: [] }, stuck: [{ kind: "etk", project: "BBB", item: "КБ2", reason: "нет ЭТК", task_id: null, task_number: "", operation_id: null, position: null, stage: "", operator_name: "", since: null, fix: "techcards", fix_label: "ЭТК" }], ...patch };
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true, toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-07T10:00:00+01:00"));
  calls = []; hoisted.draft = null; hoisted.apply.mockClear(); hoisted.cancel.mockClear(); hoisted.preview.mockClear();
  todayBody = todayOf(); answers = {};
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ path, method, body });
    const custom = answers[`${method} ${path.split("?")[0]}`];
    if (custom) return custom();
    if (path.startsWith("/api/production/today")) return json(path.includes("site=") ? { ...todayBody, site: decodeURIComponent(path.split("site=")[1]) } : todayBody);
    if (path.startsWith("/api/techcards/kitsets")) return json({ statuses: ["Новый", "В работе", "Отгружено"], items: [
      { project: "AAA", customer: "ООО А", calc_source: "", updated_at: "", updated_by: "", assemblies: 1, lines: 1, kbs: [], status: "В работе", kb_stages: [], blocker: "" },
      { project: "BBB", customer: "ООО Б", calc_source: "", updated_at: "", updated_by: "", assemblies: 1, lines: 1, kbs: [], status: "В работе", kb_stages: [], blocker: "" },
      { project: "STP", customer: "", calc_source: "", updated_at: "", updated_by: "", assemblies: 1, lines: 1, kbs: [], status: "В работе", kb_stages: [], blocker: "СТОП" },
    ] });
    if (path === "/api/production/launchable") return json({ items: [{ techcard_id: "tc-9", project: "BBB", index: "КБ2", item: "BBBКБ2", name: "", customer: "", run: "8", deadline: null, launched: 0, operations: 2 }] });
    if (path.startsWith("/api/production/board?")) {
      const project = decodeURIComponent(path.split("project=")[1]);
      return json(project === "BBB" ? { project, tasks: [], future: [future], skipped: [{ techcard_id: "x", techcard_version: 1, project, index: "КБ3", name: "", reason: "нет ЭТК" }] }
        : { project, tasks: [asBoard(live)], future: [], skipped: [] });
    }
    if (path === "/api/production/board/resources") return json({ items: body.items.map((_: unknown, index: number) => ({ index, resources: null })) });
    if (path === "/api/production/board/assign") return json({ tasks: [], created: [], placed: [{ task_id: "n", task_number: "ПЗ-9", operation_id: "n1", position: 2, quantity: null, start: "", finish: "" }], refused: [], warnings: [], before: [
      { task_id: "n", task_version: 1, operation_id: "n1", operator_id: null, remove_operator_id: "p2", start: null, finish: null, quantity: null }] });
    if (path === "/api/production/board/move") return json({ tasks: [], created: [], placed: [], refused: [], warnings: [], before: [
      { task_id: "1", task_version: 4, operation_id: "o1", operator_id: "p1", remove_operator_id: "p2", start: "2026-12-08T09:00:00", finish: "2026-12-08T12:00:00", quantity: null }] });
    if (path === "/api/production/board/restore") return json({ tasks: [], before: [] });
    if (path === "/api/production/board/unassign") return json({ task: { id: "1", number: "ПЗ-1", version: 4, status: "Запущено" }, warnings: ["Сдвинуто: ПЗ-7"], before: [
      { task_id: "1", task_version: 4, operation_id: "o1", operator_id: "p1", remove_operator_id: null, start: "2026-12-08T09:00:00", finish: "2026-12-08T12:00:00", quantity: null }] });
    throw new Error(`Unexpected request: ${method} ${path}`);
  });
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.useRealTimers(); window.history.replaceState({}, "", "/"); });

const mutate = async (_key: string, run: () => Promise<unknown>) => { try { await run(); } catch { /* страница показала бы ошибку */ } };

function mount(patch: Partial<ResourceBoardProps> = {}) {
  const props: ResourceBoardProps = {
    tasks: [live, task("3", "STP", [operation("s1", 1)])], operators: people, skills: [], absences: [], holidays: [], projectDeadlines: { aaa: { deadline: "2026-12-12", days_left: 5 }, bbb: { deadline: "2026-12-30", days_left: 23 } },
    canEdit: true, busy: "", mutate, openTask: vi.fn(), openProject: vi.fn(), ...patch,
  };
  return { ...render(<ResourceBoard {...props} />), props };
}
const row = (name: string) => screen.getByText(name).closest(".rb-row") as HTMLElement;
const lane = (name: string) => row(name).querySelector(".rb-lane") as HTMLElement;
const dt = (data: Record<string, string>) => ({ dataTransfer: { getData: (type: string) => data[type] ?? "", types: Object.keys(data), setData: vi.fn(), effectAllowed: "" } });
const posts = (path: string) => calls.filter((call) => call.path === path && call.method === "POST");
async function openFuture() {
  fireEvent.click(await screen.findByRole("button", { name: "Проект BBB" }));
  fireEvent.click(await screen.findByTitle(/Показать схему ПФ BBB · КБ2/));
  await screen.findByTestId("scheme");
}

describe("доска «Ресурсное планирование»", () => {
  it("без вкладок: тулбар с участком ЦАР / ЖУК, масштабом и периодом словами; люди только выбранной площадки", async () => {
    mount();
    expect(screen.queryByRole("tab")).toBeNull();
    expect(await screen.findByRole("radio", { name: "ЦАР" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByText("Неделя 07.12–13.12")).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Неделя" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByText("Иванов Иван")).toBeInTheDocument();
    expect(screen.queryByText("Зингер Антон")).toBeNull();
    await waitFor(() => expect(row("Иванов Иван")).toHaveTextContent("работает"));
    fireEvent.click(screen.getByRole("radio", { name: "День" }));
    expect(screen.getByText(/^День 07\.12/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("radio", { name: "2 недели" }));
    expect(screen.getByText("2 недели 07.12–20.12")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Вперёд" }));
    expect(screen.getByText("2 недели 21.12–03.01")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Сегодня" }));
    expect(screen.getByText("2 недели 07.12–20.12")).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("radio", { name: "ЖУК" }));
    expect(await screen.findByText("Зингер Антон")).toBeInTheDocument();
    expect(screen.queryByText("Иванов Иван")).toBeNull();
    expect(calls.some((call) => call.path === "/api/production/today?site=%D0%96%D0%A3%D0%9A")).toBe(true);
  });

  it("мастер, привязанный к площадке, видит только своих и без переключателя", async () => {
    todayBody = todayOf({ site: "ЖУК", can_switch: false, sites: ["ЖУК"] });
    mount({ site: "ЖУК" });
    expect(await screen.findByText("Зингер Антон")).toBeInTheDocument();
    expect(screen.queryByText("Иванов Иван")).toBeNull();
    expect(screen.queryByRole("radio", { name: "ЦАР" })).toBeNull();
    expect(screen.getByText("Участок ЖУК")).toBeInTheDocument();
  });

  it("проекты по ДЛ; раскрытие грузит доску проекта; СТОП серой строкой; «стоит и почему»; ?project= раскрывает проект", async () => {
    window.history.replaceState({}, "", "/?project=AAA");
    mount();
    await screen.findByRole("button", { name: "Проект BBB" });
    const buttons = screen.getAllByRole("button", { name: /^Проект / });
    expect(buttons.map((item) => item.getAttribute("aria-label"))).toEqual(["Проект AAA", "Проект BBB"]);
    expect(await screen.findByText("СТОП")).toBeInTheDocument();
    expect(await screen.findByText("стоит: нет ЭТК")).toBeInTheDocument();
    await waitFor(() => expect(calls.some((call) => call.path === "/api/production/board?project=AAA")).toBe(true));
    expect(calls.some((call) => call.path.startsWith("/api/production/board?project=BBB"))).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Проект BBB" }));
    await waitFor(() => expect(calls.some((call) => call.path === "/api/production/board?project=BBB")).toBe(true));
    expect(await screen.findByText("нет ЭТК", { selector: ".rb-kb-r" })).toBeInTheDocument();
  });

  it("бросок свободного ПФ будущей КБ на человека назначает его по ссылке на техкарту с тиражом", async () => {
    mount();
    await openFuture();
    fireEvent.change(screen.getByRole("spinbutton", { name: /Тираж/ }), { target: { value: "5" } });
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_PF]: "tc-9:2" }));
    await waitFor(() => expect(posts("/api/production/board/assign")).toHaveLength(1));
    expect(posts("/api/production/board/assign")[0].body).toEqual({
      operator_id: "p2", requested_start: "2026-12-07T09:00:00+01:00",
      items: [{ techcard_id: "tc-9", techcard_version: 4, position: 2, run: 5 }],
    });
    expect(await screen.findByText(/Назначено BBB · КБ2 · Обжим → Петров Пётр/)).toBeInTheDocument();
  });

  it("«Добавить исполнителя по штукам» шлёт старт с поясом цеха — первое свободное время, 10:00 сегодня", async () => {
    vi.setSystemTime(new Date("2026-12-07T09:50:00+01:00"));  // ближайшие 15 минут — 10:00
    answers["POST /api/production/tasks/1/operations/o1/share"] = () => json({ task: live, warnings: [], plan: { start: null, finish: null, warnings: [] } });
    mount();
    fireEvent.click(await screen.findByRole("button", { name: /Опрессовка/ }));
    fireEvent.click(screen.getByRole("button", { name: "Добавить исполнителя по штукам" }));
    fireEvent.change(screen.getByLabelText("Кто добавляется"), { target: { value: "p2" } });
    fireEvent.change(screen.getByLabelText("Штук исполнителю"), { target: { value: "4" } });
    fireEvent.click(screen.getByRole("button", { name: "Добавить" }));
    await waitFor(() => expect(posts("/api/production/tasks/1/operations/o1/share")).toHaveLength(1));
    expect(posts("/api/production/tasks/1/operations/o1/share")[0].body).toMatchObject({
      version: 3, operator_id: "p2", quantity: 4, requested_start: "2026-12-07T10:00:00+01:00" });
  });

  it.each([["свободна", ""], ["перечитывает задания", "board-reload"]])("отказ 422 — слова сервера как есть (страница %s)", async (_, busy) => {
    answers["POST /api/production/board/assign"] = () => json({ detail: "Обновите страницу" }, 422);
    const shown: string[] = [];
    // Как ProductionPage.mutate: отказ страница показывает через failureText.
    mount({ busy, mutate: async (_key, run) => { try { await run(); } catch (reason) { shown.push(failureText(reason, "Операция с заданием не выполнена")); } } });
    await openFuture();
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_PF]: "tc-9:2" }));
    if (busy) expect(await screen.findByText("Не назначено: Обновите страницу")).toBeInTheDocument();
    else await waitFor(() => expect(shown).toEqual(["Обновите страницу"]));
  });

  it("ПФ существующего задания назначается по id операции; щелчок по строке при выбранном ПФ делает то же, что бросок", async () => {
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Проект AAA" }));
    fireEvent.click(await screen.findByTitle(/Показать схему ПФ AAA/));
    fireEvent.click(await screen.findByRole("button", { name: "выбрать ПФ" }));
    fireEvent.click(lane("Петров Пётр"));
    await waitFor(() => expect(posts("/api/production/board/assign")).toHaveLength(1));
    expect(posts("/api/production/board/assign")[0].body).toEqual({
      operator_id: "p2", requested_start: "2026-12-07T09:00:00+01:00", items: [{ task_id: "1", task_version: 3, operation_id: "o1" }],
    });
  });

  it("бросок полосы на другого человека — перенос одним запросом; полоса выделена КБ на схеме", async () => {
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Проект AAA" }));
    fireEvent.click(await screen.findByTitle(/Показать схему ПФ AAA/));
    await screen.findByTestId("scheme");
    expect(screen.getByRole("button", { name: /Опрессовка/ })).toHaveClass("kb");
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_BAR]: "1|o1|p1" }));
    await waitFor(() => expect(posts("/api/production/board/move")).toHaveLength(1));
    expect(posts("/api/production/board/move")[0].body).toEqual({
      operation_id: "o1", task_id: "1", task_version: 3, from_operator_id: "p1", to_operator_id: "p2", requested_start: "2026-12-07T09:00:00+01:00",
    });
  });

  it("«На Ганте» переводит Гант на неделю окна ПФ и подсвечивает полосу; окно на показанной неделе Гант не двигает", async () => {
    const far = operation("o1", 1, {
      stage: "Опрессовка", operator_ids: ["p1"], planned_start: "2026-12-22T09:00:00", planned_finish: "2026-12-22T12:00:00",
      shares: [{ operator_id: "p1", quantity: null, planned_start: "2026-12-22T09:00:00", planned_finish: "2026-12-22T12:00:00", started_at: null, finished_at: null }],
    });
    const farTask = task("1", "AAA", [far, freeOp]);
    answers["GET /api/production/board"] = () => json({ project: "AAA", tasks: [asBoard(farTask)], future: [], skipped: [] });
    mount({ tasks: [farTask] });
    expect(screen.getByText("Неделя 07.12–13.12")).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Проект AAA" }));
    fireEvent.click(await screen.findByTitle(/Показать схему ПФ AAA/));
    await screen.findByTestId("scheme");
    fireEvent.click(screen.getByRole("button", { name: "На Ганте" }));
    expect(await screen.findByText("Неделя 21.12–27.12")).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: /Опрессовка/ })).toHaveClass("focus");
  });

  it("схему можно закрыть: ×, повторный щелчок по выбранной КБ и Esc (первый Esc снимает выбор ПФ); вид возвращается", async () => {
    const { container } = mount();
    const open = async () => {
      if (!screen.queryByRole("button", { name: /Показать схему ПФ AAA/ }) && !screen.queryByTitle(/Показать схему ПФ AAA/)) fireEvent.click(await screen.findByRole("button", { name: "Проект AAA" }));
      fireEvent.click(await screen.findByTitle(/Показать схему ПФ AAA/));
      await screen.findByTestId("scheme");
    };
    await open();
    expect(container.querySelector(".rb-layout")).toHaveClass("split");
    fireEvent.click(screen.getByRole("button", { name: "Закрыть схему" }));
    expect(screen.queryByTestId("scheme")).not.toBeInTheDocument();
    expect(container.querySelector(".rb-layout")).not.toHaveClass("split");
    expect(container.querySelector(".rb-legend")).toBeInTheDocument();
    await open();
    fireEvent.click(screen.getByTitle(/Показать схему ПФ AAA/));
    expect(screen.queryByTestId("scheme")).not.toBeInTheDocument();
    await open();
    fireEvent.click(screen.getByRole("button", { name: "выбрать ПФ" }));
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.getByTestId("scheme")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByTestId("scheme")).not.toBeInTheDocument();
  });

  it("выбрана КБ — доска делится на Гант и схему (split), строки Ганта сжаты; без КБ — прежний вид", async () => {
    const { container } = mount();
    expect(container.querySelector(".rb-layout")).not.toHaveClass("split");
    fireEvent.click(await screen.findByRole("button", { name: "Проект AAA" }));
    fireEvent.click(await screen.findByTitle(/Показать схему ПФ AAA/));
    await screen.findByTestId("scheme");
    expect(container.querySelector(".rb-layout")).toHaveClass("split");
    expect(screen.getByText("Иванов Иван").closest(".rb-row")?.querySelector("small")?.textContent).toMatch(/^\d/);
    expect(container.querySelector('[data-lane="0"]')).toHaveStyle({ height: "30px" });
  });

  it("поповер: «Открыть задание» открывает задание на операции; «Показать на схеме» выбирает КБ; «Снять» спрашивает подтверждение", async () => {
    const { props } = mount();
    fireEvent.click(await screen.findByRole("button", { name: /Опрессовка/ }));
    fireEvent.click(screen.getByRole("button", { name: "Открыть задание" }));
    expect(props.openTask).toHaveBeenCalledWith("1", "o1");
    fireEvent.click(screen.getByRole("button", { name: /Опрессовка/ }));
    fireEvent.click(screen.getByRole("button", { name: "Показать на схеме" }));
    expect((await screen.findByTestId("scheme")).dataset.kb).toBe("1");
    fireEvent.click(screen.getByRole("button", { name: /Опрессовка/ }));
    fireEvent.click(screen.getByRole("button", { name: "Снять" }));
    const confirm = await screen.findByRole("dialog", { name: "Снять Иванов Иван с этапа" });
    expect(within(confirm).getByText("План Иванов Иван 08.12 09:00–12:00 освободится.")).toBeInTheDocument();
    expect(posts("/api/production/tasks/1/operations/o1/share")).toHaveLength(0);
  });

  it("«Отменить» после назначения и Ctrl+Z возвращают окна через restore; устаревшую доску говорят словами", async () => {
    mount();
    await openFuture();
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_PF]: "tc-9:2" }));
    fireEvent.click(await screen.findByRole("button", { name: "Отменить" }));
    await waitFor(() => expect(posts("/api/production/board/restore")).toHaveLength(1));
    expect(posts("/api/production/board/restore")[0].body).toEqual({
      items: [{ task_id: "n", task_version: 1, operation_id: "n1", operator_id: null, remove_operator_id: "p2", start: null, finish: null, quantity: null }],
      expected: [{ task_id: "n", task_version: 1 }],
    });
    expect(await screen.findByText(/Отменено: Назначено BBB/)).toBeInTheDocument();
    // Ctrl+Z после переноса.
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_BAR]: "1|o1|p1" }));
    await screen.findByText(/Перенос AAA · КБ1 · Опрессовка на Петров Пётр/);
    answers["POST /api/production/board/restore"] = () => json({ detail: "Доска изменилась" }, 409);
    fireEvent.keyDown(window, { key: "z", code: "KeyZ", ctrlKey: true });
    expect(await screen.findByText("Доска изменилась, отменить нельзя — обновите")).toBeInTheDocument();
    expect(posts("/api/production/board/restore")).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Отменить" })).toBeNull();
  });

  it("«Отменить» вернул долю без станка — предупреждение сервера видно строкой доски", async () => {
    mount();
    await openFuture();
    const warning = "ПЗ-0009: Операция ЭТК №1: на площадке ЖУК нет действующего станка ОБ.094 из ЭТК — назначено без станка";
    answers["POST /api/production/board/restore"] = () => json({ tasks: [], before: [], warnings: [warning] });
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_PF]: "tc-9:2" }));
    fireEvent.click(await screen.findByRole("button", { name: "Отменить" }));
    expect(await screen.findByText(warning)).toBeInTheDocument();
  });

  it("устаревшая доска при назначении: «Доска изменилась — обновите»", async () => {
    answers["POST /api/production/board/assign"] = () => json({ detail: "stale" }, 409);
    mount();
    await openFuture();
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_PF]: "tc-9:2" }));
    expect(await screen.findByText(/Доска изменилась — обновите/)).toBeInTheDocument();
  });

  it("предпросмотр автораспределения: пунктир, «готово … успевает к ДЛ», «Применить» и «Отмена»", async () => {
    hoisted.draft = {
      scope: { project: "AAA" }, finish: new Date("2026-12-10T14:00:00+01:00").getTime(), meetsDeadline: true, unplaced: [], warnings: [], fingerprint: "f", machines: [],
      ghosts: [{ key: "k", taskId: "1", techcardId: null, position: 2, isNew: false, operatorId: "p2", operatorName: "Петров Пётр", quantity: null,
        start: new Date("2026-12-09T09:00:00+01:00").getTime(), finish: new Date("2026-12-09T12:00:00+01:00").getTime() }],
    };
    mount();
    const banner = await screen.findByText(/Автораспределение AAA/);
    expect(banner.closest(".rb-autobar")).toHaveTextContent("готово 10.12 14:00");
    expect(banner.closest(".rb-autobar")).toHaveTextContent("успевает к ДЛ");
    expect(within(row("Петров Пётр")).getByTestId("ghost-bar")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Применить" }));
    expect(hoisted.apply).toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
    expect(hoisted.cancel).toHaveBeenCalled();
    // Применённое автораспределение попадает в стопку отмены.
    act(() => hoisted.onApplied?.({ label: "Автораспределение AAA", before: [{ task_id: "1", task_version: 4, operation_id: "o2", operator_id: null, remove_operator_id: "p2", start: null, finish: null, quantity: null }] }, "Автораспределение AAA: 2 ПФ"));
    fireEvent.click(await screen.findByRole("button", { name: "Отменить" }));
    await waitFor(() => expect(posts("/api/production/board/restore")).toHaveLength(1));
  });

  it("«Автораспределить» на проекте и на КБ зовёт предпросмотр с охватом", async () => {
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Автораспределить проект AAA" }));
    expect(hoisted.preview).toHaveBeenCalledWith({ project: "AAA" });
    await openFuture();
    fireEvent.click(screen.getByRole("button", { name: "Автораспределить КБ" }));
    expect(hoisted.preview).toHaveBeenLastCalledWith({ project: "BBB", kb: { taskId: null, techcardId: "tc-9" } });
  });

  it("зритель без правки: назначать нечем — бросок и перенос ничего не шлют", async () => {
    mount({ canEdit: false });
    fireEvent.click(await screen.findByRole("button", { name: "Проект AAA" }));
    fireEvent.click(await screen.findByTitle(/Показать схему ПФ AAA/));
    await screen.findByTestId("scheme");
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_PF]: "o1" }));
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_BAR]: "1|o1|p1" }));
    expect(posts("/api/production/board/assign")).toHaveLength(0);
    expect(posts("/api/production/board/move")).toHaveLength(0);
    expect(screen.queryByRole("button", { name: /Автораспределить проект/ })).toBeNull();
  });
  async function openRemoveDialog() {
    fireEvent.click(await screen.findByRole("button", { name: /Опрессовка/ }));
    fireEvent.click(screen.getByRole("button", { name: "Снять" }));
    return screen.findByRole("dialog", { name: "Снять Иванов Иван с этапа" });
  }

  it("«Снять» идёт через /board/unassign, а «Отменить» возвращает окна до снятия", async () => {
    mount();
    const confirm = await openRemoveDialog();
    fireEvent.click(within(confirm).getByRole("button", { name: "Снять Иванов Иван" }));
    await waitFor(() => expect(posts("/api/production/board/unassign")).toHaveLength(1));
    expect(posts("/api/production/board/unassign")[0].body).toEqual({ task_id: "1", task_version: 3, operation_id: "o1", operator_id: "p1" });
    expect(posts("/api/production/tasks/1/operations/o1/share")).toHaveLength(0);
    expect(await screen.findByText("Сдвинуто: ПЗ-7")).toBeInTheDocument();
    fireEvent.click(await screen.findByRole("button", { name: "Отменить" }));
    await waitFor(() => expect(posts("/api/production/board/restore")).toHaveLength(1));
    expect(posts("/api/production/board/restore")[0].body).toMatchObject({ expected: [{ task_id: "1", task_version: 4 }] });
  });

  it("Ctrl+Z не отменяет, пока открыто окно «Снять»", async () => {
    mount();
    await openFuture();
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_PF]: "tc-9:2" }));
    await screen.findByRole("button", { name: "Отменить" });
    await openRemoveDialog();
    fireEvent.keyDown(window, { key: "z", code: "KeyZ", ctrlKey: true });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(posts("/api/production/board/restore")).toHaveLength(0);
  });

  it("шаг отмены остаётся, пока запрос не удался; при сбое сети можно повторить", async () => {
    mount();
    await openFuture();
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_PF]: "tc-9:2" }));
    answers["POST /api/production/board/restore"] = () => json({ detail: "boom" }, 500);
    fireEvent.click(await screen.findByRole("button", { name: "Отменить" }));
    await waitFor(() => expect(posts("/api/production/board/restore")).toHaveLength(1));
    delete answers["POST /api/production/board/restore"];
    fireEvent.click(await screen.findByRole("button", { name: "Отменить" }));
    await waitFor(() => expect(posts("/api/production/board/restore")).toHaveLength(2));
    expect(await screen.findByText(/Отменено: Назначено BBB/)).toBeInTheDocument();
  });

  it("две отмены подряд по одному заданию: вторая уходит с версией после первой отмены", async () => {
    let moves = 0;
    answers["POST /api/production/board/move"] = () => {
      moves += 1;
      return json({ tasks: [], created: [], placed: [], refused: [], warnings: [], before: [
        { task_id: "1", task_version: 3 + moves, operation_id: "o1", operator_id: "p1", remove_operator_id: "p2", start: "2026-12-08T09:00:00", finish: "2026-12-08T12:00:00", quantity: null }] });
    };
    answers["POST /api/production/board/restore"] = () => json({ tasks: [{ id: "1", number: "ПЗ-1", version: 9, status: "Запущено" }], before: [] });
    const { rerender, props } = mount();
    await screen.findByRole("button", { name: /Опрессовка/ });
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_BAR]: "1|o1|p1" }));
    await waitFor(() => expect(moves).toBe(1));
    await screen.findByText(/Перенос AAA/);
    rerender(<ResourceBoard {...props} tasks={[{ ...live, version: 4 }, props.tasks[1]]} />);
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_BAR]: "1|o1|p1" }));
    await waitFor(() => expect(moves).toBe(2));
    await waitFor(() => expect(screen.getByRole("button", { name: "Отменить" })).not.toBeDisabled());
    fireEvent.click(screen.getByRole("button", { name: "Отменить" }));
    await waitFor(() => expect(posts("/api/production/board/restore")).toHaveLength(1));
    expect(posts("/api/production/board/restore")[0].body).toMatchObject({ expected: [{ task_id: "1", task_version: 5 }] });
    fireEvent.keyDown(window, { key: "z", code: "KeyZ", ctrlKey: true });
    await waitFor(() => expect(posts("/api/production/board/restore")).toHaveLength(2));
    // Версия первого шага (4) заменена версией после первой отмены (9).
    expect(posts("/api/production/board/restore")[1].body).toMatchObject({ expected: [{ task_id: "1", task_version: 9 }] });
  });

  it("взятая в работу доля не перетаскивается и не переносится", async () => {
    const taken = task("1", "AAA", [{ ...placedOp, shares: [{ ...placedOp.shares![0], started_at: "2026-12-07T09:30:00" }] }, freeOp]);
    mount({ tasks: [taken] });
    const bar = await screen.findByRole("button", { name: /Опрессовка/ });
    expect(bar).toHaveAttribute("draggable", "false");
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_BAR]: "1|o1|p1" }));
    expect(await screen.findByText(/уже взял\(а\) работу — переносить нельзя/)).toBeInTheDocument();
    expect(posts("/api/production/board/move")).toHaveLength(0);
  });

  const press = { enabled: true, task_version: 3, requirements: [{ etk_position: 1, family: "Пресс", machines: [{ id: "m1", name: "Пресс", model: "X", site: "ЦАР" }] }] };

  it("перенос на другого человека выбирает станки и шлёт machine_bindings; по времени у того же человека — без них", async () => {
    answers["POST /api/production/board/resources"] = () => json({ items: [{ index: 0, resources: press }] });
    mount();
    await screen.findByRole("button", { name: /Опрессовка/ });
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_BAR]: "1|o1|p1" }));
    const picker = await screen.findByRole("dialog", { name: "Станки для назначения" });
    expect(posts("/api/production/board/move")).toHaveLength(0);
    fireEvent.change(within(picker).getByLabelText("Станок · операция ЭТК 1"), { target: { value: "m1" } });
    fireEvent.click(within(picker).getByRole("button", { name: "Назначить с выбранными станками" }));
    await waitFor(() => expect(posts("/api/production/board/move")).toHaveLength(1));
    expect(posts("/api/production/board/move")[0].body).toMatchObject({ to_operator_id: "p2", machine_bindings: [{ etk_position: 1, machine_id: "m1" }] });
    fireEvent.drop(row("Иванов Иван"), dt({ [DRAG_BAR]: "1|o1|p1" }));
    await waitFor(() => expect(posts("/api/production/board/move")).toHaveLength(2));
    expect(posts("/api/production/board/move")[1].body).not.toHaveProperty("machine_bindings");
    expect(posts("/api/production/board/resources")).toHaveLength(1);
  });

  it("«Применить» автораспределения с нужными станками сначала просит выбрать станки и передаёт их по операциям", async () => {
    hoisted.draft = {
      scope: { project: "AAA" }, finish: null, meetsDeadline: null, unplaced: [], warnings: [], fingerprint: "fp-m",
      ghosts: [], machines: [{ operationId: "o2", version: 3, resources: press, label: "ПЗ-1 · Резка · Петров Пётр" }],
    };
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Применить" }));
    expect(hoisted.apply).not.toHaveBeenCalled();
    const picker = await screen.findByRole("dialog", { name: "Станки для автораспределения" });
    expect(within(picker).getByRole("button", { name: "Применить с выбранными станками" })).toBeDisabled();
    fireEvent.change(within(picker).getByLabelText("Станок · операция ЭТК 1"), { target: { value: "m1" } });
    fireEvent.click(within(picker).getByRole("button", { name: "Применить с выбранными станками" }));
    expect(hoisted.apply).toHaveBeenCalledWith({ o2: [{ etk_position: 1, machine_id: "m1" }] });
  });

  // ── Обход 17.12 (PB-BOARD) ─────────────────────────────────────────────────────────────────────────────────────────
  const launchedN = (assigned: boolean) => task("n", "BBB", [
    operation("n1", 1, { stage: "Нарезка", operator_ids: assigned ? ["p2"] : [] }), operation("n2", 2, { stage: "Обжим" }),
  ], { version: 1, techcard_id: "tc-9", item: "BBBКБ2", quantity: 8, number: "ПЗ-9" });
  const assignedAnswer = () => json({ tasks: [launchedN(true)], created: [{ id: "n", number: "ПЗ-9", techcard_id: "tc-9" }],
    placed: [{ task_id: "n", task_number: "ПЗ-9", operation_id: "n1", position: 1, quantity: null, start: "", finish: "" }], refused: [], warnings: [],
    before: [{ task_id: "n", task_version: 1, operation_id: "n1", operator_id: null, remove_operator_id: "p2", start: null, finish: null, quantity: null }] });

  it("PROD-03: действие, которое отменить нельзя, — тост без «Отменить», и Ctrl+Z не отменяет прежний шаг", async () => {
    mount();
    await openFuture();
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_PF]: "tc-9:2" }));
    await screen.findByRole("button", { name: "Отменить" });
    answers["POST /api/production/board/unassign"] = () => json({ task: { id: "1", number: "ПЗ-1", version: 4, status: "Запущено" },
      warnings: ["Отменить нельзя: монтажник уже брал работу"], before: [] });
    const confirm = await openRemoveDialog();
    fireEvent.click(within(confirm).getByRole("button", { name: "Снять Иванов Иван" }));
    expect(await screen.findByText("Снят Иванов Иван: AAA · КБ1 · Опрессовка · отменить нельзя: монтажник уже брал работу")).toBeInTheDocument();
    // Причина — в тосте; заметка над Гантом её не повторяет.
    expect(screen.queryByText("Отменить нельзя: монтажник уже брал работу")).toBeNull();
    expect(screen.queryByRole("button", { name: "Отменить" })).toBeNull();
    fireEvent.keyDown(window, { key: "z", code: "KeyZ", ctrlKey: true });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(posts("/api/production/board/restore")).toHaveLength(0);
  });

  it("PROD-03: снятие отменило задание — тост так и говорит", async () => {
    answers["POST /api/production/board/unassign"] = () => json({ task: { id: "1", number: "ПЗ-1", version: 4, status: "Отменено" }, warnings: [], before: [] });
    mount();
    const confirm = await openRemoveDialog();
    fireEvent.click(within(confirm).getByRole("button", { name: "Снять Иванов Иван" }));
    expect(await screen.findByText(/· задание отменено — отменить нельзя$/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Отменить" })).toBeNull();
  });

  it("PROD-15: «Снять» не отдаёт предупреждения странице (зелёным «успехом») — они только в заметке доски", async () => {
    const results: unknown[] = [];
    mount({ mutate: async (_key, run) => { results.push(await run()); } });
    const confirm = await openRemoveDialog();
    fireEvent.click(within(confirm).getByRole("button", { name: "Снять Иванов Иван" }));
    expect(await screen.findByText("Сдвинуто: ПЗ-7")).toBeInTheDocument();
    expect(results).toEqual([{}]);
  });

  it("PROD-08: второй бросок сразу после первого по новой КБ идёт по созданному заданию, без 409", async () => {
    answers["POST /api/production/board/assign"] = assignedAnswer;
    mount();
    await openFuture();
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_PF]: "tc-9:1" }));
    await screen.findByText(/Назначено BBB · КБ2 · Нарезка → Петров Пётр/);
    await waitFor(() => expect(screen.getByTestId("scheme")).toHaveAttribute("data-kb", "n"));
    // Ключ ПФ из схемы до перечитывания — тот же этап созданного задания.
    fireEvent.drop(row("Иванов Иван"), dt({ [DRAG_PF]: "tc-9:2" }));
    await waitFor(() => expect(posts("/api/production/board/assign")).toHaveLength(2));
    expect(posts("/api/production/board/assign")[1].body).toMatchObject({ operator_id: "p1", items: [{ task_id: "n", task_version: 1, operation_id: "n2" }] });
  });

  it("PROD-08: 409 по только что запущенной КБ — доска перечитывается и бросок повторяется по заданию один раз", async () => {
    let assigns = 0;
    answers["POST /api/production/board/assign"] = () => {
      assigns += 1;
      return assigns === 1 ? json({ detail: "По этой КБ уже запущен весь тираж или техкарта больше не выдана — обновите доску" }, 409) : assignedAnswer();
    };
    let boardReads = 0;
    answers["GET /api/production/board"] = () => {
      boardReads += 1;
      return json(boardReads === 1 ? { project: "BBB", tasks: [], future: [future], skipped: [] } : { project: "BBB", tasks: [asBoard(launchedN(true))], future: [], skipped: [] });
    };
    mount();
    await openFuture();
    fireEvent.drop(row("Иванов Иван"), dt({ [DRAG_PF]: "tc-9:2" }));
    await waitFor(() => expect(posts("/api/production/board/assign")).toHaveLength(2));
    expect(posts("/api/production/board/assign")[0].body).toMatchObject({ items: [{ techcard_id: "tc-9", position: 2 }] });
    expect(posts("/api/production/board/assign")[1].body).toMatchObject({ items: [{ task_id: "n", task_version: 1, operation_id: "n2" }] });
    expect(screen.queryByText(/Доска изменилась — обновите/)).toBeNull();
  });

  it("PROD-08: 409 по другой причине (КБ ещё к запуску) не повторяется — «Доска изменилась — обновите»", async () => {
    answers["POST /api/production/board/assign"] = () => json({ detail: "Техкарта перевыпущена" }, 409);
    mount();
    await openFuture();
    fireEvent.drop(row("Иванов Иван"), dt({ [DRAG_PF]: "tc-9:2" }));
    expect(await screen.findByText(/Доска изменилась — обновите/)).toBeInTheDocument();
    expect(posts("/api/production/board/assign")).toHaveLength(1);
  });

  it("выбранный ПФ будущей КБ не теряется, когда КБ стала заданием после перечитывания", async () => {
    let launched = false;
    answers["GET /api/production/board"] = () => json(launched ? { project: "BBB", tasks: [asBoard(launchedN(true))], future: [], skipped: [] }
      : { project: "BBB", tasks: [], future: [future], skipped: [] });
    const { rerender, props } = mount();
    await openFuture();
    fireEvent.click(screen.getByRole("button", { name: "выбрать ПФ" }));
    expect(screen.getByTestId("scheme")).toHaveAttribute("data-selected", "tc-9:2");
    launched = true;
    rerender(<ResourceBoard {...props} tasks={[...props.tasks, launchedN(true)]} />);
    await waitFor(() => expect(screen.getByTestId("scheme")).toHaveAttribute("data-kb", "n"));
    await waitFor(() => expect(screen.getByTestId("scheme")).toHaveAttribute("data-selected", "n2"));
  });

  it("пока идёт назначение (проверка станков), блоки не тащатся, схема пишет «Назначаю …», второй бросок отклоняется и не запоминается", async () => {
    let release: (value: Response) => void = () => {};
    answers["POST /api/production/board/resources"] = () => new Promise<Response>((resolve) => { release = resolve; }) as unknown as Response;
    mount();
    await openFuture();
    expect(screen.getByTestId("scheme")).toHaveAttribute("data-can-edit", "1");
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_PF]: "tc-9:2" }));
    await waitFor(() => expect(posts("/api/production/board/resources")).toHaveLength(1));
    expect(screen.getByText("Назначаю BBB · КБ2 · Обжим…")).toBeInTheDocument();
    expect(screen.getByTestId("scheme")).toHaveAttribute("data-can-edit", "");
    fireEvent.drop(row("Иванов Иван"), dt({ [DRAG_PF]: "tc-9:1" }));
    expect(await screen.findByText("Не назначено: Подождите: назначается BBB · КБ2 · Обжим")).toBeInTheDocument();
    delete answers["POST /api/production/board/resources"];
    release(json({ items: [{ index: 0, resources: null }] }));
    await waitFor(() => expect(posts("/api/production/board/assign")).toHaveLength(1));
    await waitFor(() => expect(screen.queryByText(/^Назначаю /)).toBeNull());
    await new Promise((resolve) => setTimeout(resolve, 20));
    // Отклонённый бросок нигде не ждал.
    expect(posts("/api/production/board/assign")).toHaveLength(1);
    expect(posts("/api/production/board/assign")[0].body).toMatchObject({ operator_id: "p2" });
    expect(screen.getByTestId("scheme")).toHaveAttribute("data-can-edit", "1");
  });

  it("страница ещё перечитывает задания после записи — следующее назначение идёт сразу, задания перечитываются потом", async () => {
    const keys: string[] = [];
    const { rerender, props } = mount({ mutate: async (key, run) => { keys.push(key); await run(); } });
    await openFuture();
    rerender(<ResourceBoard {...props} busy="board-assign" />);
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_PF]: "tc-9:2" }));
    await waitFor(() => expect(posts("/api/production/board/assign")).toHaveLength(1));
    expect(keys).toEqual([]);
    rerender(<ResourceBoard {...props} busy="" />);
    await waitFor(() => expect(keys).toEqual(["board-reload"]));
  });

  it("перенос ПФ, которого уже нет на доске, называет причину", async () => {
    mount();
    await openFuture();
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_PF]: "unknown-op" }));
    expect(await screen.findByText(/ПФ → Петров Пётр: этого ПФ больше нет на доске — КБ изменилась/)).toBeInTheDocument();
  });

  it("PROD-25: изменилось задание одного проекта — перечитывается только его доска и один раз; действие само доски не читает", async () => {
    const { rerender, props } = mount();
    fireEvent.click(await screen.findByRole("button", { name: "Проект AAA" }));
    fireEvent.click(await screen.findByRole("button", { name: "Проект BBB" }));
    const reads = (project: string) => calls.filter((call) => call.path === `/api/production/board?project=${project}`).length;
    await waitFor(() => expect(reads("AAA") + reads("BBB")).toBe(2));
    const launchables = calls.filter((call) => call.path === "/api/production/launchable").length;
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_BAR]: "1|o1|p1" }));
    await screen.findByText(/Перенос AAA/);
    expect(reads("AAA")).toBe(1);
    rerender(<ResourceBoard {...props} tasks={[{ ...live, version: 4 }, props.tasks[1]]} />);
    await waitFor(() => expect(reads("AAA")).toBe(2));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(reads("AAA")).toBe(2);
    expect(reads("BBB")).toBe(1);
    // Версия задания сменилась, состав заданий тот же — КБ к запуску не перечитываются.
    expect(calls.filter((call) => call.path === "/api/production/launchable").length).toBe(launchables);
  });

  it("PROD-01: введённый тираж уходит в автораспределение; неверный — «Автораспределить» недоступно", async () => {
    mount();
    await openFuture();
    fireEvent.change(screen.getByRole("spinbutton", { name: /Тираж/ }), { target: { value: "5" } });
    expect(hoisted.runsOf?.("BBB")).toEqual({ "tc-9": 5 });
    fireEvent.change(screen.getByRole("spinbutton", { name: /Тираж/ }), { target: { value: "0" } });
    expect(hoisted.runsOf?.("BBB")).toEqual({});
    expect(screen.getByRole("button", { name: "Автораспределить проект BBB" })).toBeDisabled();
    // У схемы своя причина, а не «Считаю…»: кнопка не занята, щелчок говорит, что исправить.
    expect(screen.getByTestId("scheme")).toHaveAttribute("data-autoplan-off", "");
    fireEvent.click(screen.getByRole("button", { name: "Автораспределить КБ" }));
    expect(hoisted.preview).not.toHaveBeenCalled();
    expect(screen.getAllByText("Тираж BBB · КБ2 — от 1 до 8 шт: исправьте, чтобы автораспределить").length).toBeGreaterThan(0);
  });

  it("PROD-28: легенда — только проекты с полосой в показанном периоде", async () => {
    mount();
    const legend = () => document.querySelector(".rb-legend") as HTMLElement;
    await screen.findByRole("button", { name: /Опрессовка/ });
    expect(legend()).toHaveTextContent("AAA");
    expect(legend()).not.toHaveTextContent("STP");
    fireEvent.click(screen.getByRole("button", { name: "Вперёд" }));
    await waitFor(() => expect(legend()).not.toHaveTextContent("AAA"));
  });

  it("тираж изменили после предпросмотра — предпросмотр отменён, «посчитайте заново»; неверный тираж — «Применить» недоступно", async () => {
    hoisted.draft = { scope: { project: "BBB" }, finish: null, meetsDeadline: null, unplaced: [], warnings: [], fingerprint: "f", machines: [], ghosts: [] };
    mount();
    await openFuture();
    fireEvent.change(screen.getByRole("spinbutton", { name: /Тираж/ }), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: "Автораспределить КБ" }));
    expect(hoisted.preview).toHaveBeenCalledTimes(1);
    hoisted.cancel.mockClear();
    fireEvent.change(screen.getByRole("spinbutton", { name: /Тираж/ }), { target: { value: "6" } });
    await waitFor(() => expect(hoisted.cancel).toHaveBeenCalled());
    expect(await screen.findByText("Тираж изменён — посчитайте автораспределение заново")).toBeInTheDocument();
    // «Применить» по устаревшему тиражу не пишет.
    fireEvent.click(screen.getByRole("button", { name: "Применить" }));
    expect(hoisted.apply).not.toHaveBeenCalled();
    fireEvent.change(screen.getByRole("spinbutton", { name: /Тираж/ }), { target: { value: "0" } });
    expect(screen.getByRole("button", { name: "Применить" })).toBeDisabled();
  });

  /** BBB · КБ2 с ранним запуском: строк с этим именем две — открыть будущую («новое задание»). */
  async function openNewKb() {
    fireEvent.click(await screen.findByRole("button", { name: "Проект BBB" }));
    const items = await screen.findAllByTitle(/Показать схему ПФ BBB · КБ2/);
    fireEvent.click(items.find((item) => item.textContent?.includes("новое задание")) ?? items[0]);
    await screen.findByTestId("scheme");
  }

  it("повтор после 409 не идёт в более раннее задание той же КБ — словами, без второго запроса", async () => {
    const older = asBoard(task("old", "BBB", [operation("o-1", 1, { operator_ids: ["p1"] }), operation("o-2", 2, { stage: "Обжим" })],
      { version: 2, techcard_id: "tc-9", item: "BBBКБ2", quantity: 4, number: "ПЗ-5", created_at: "2026-11-01T08:00:00" }));
    answers["POST /api/production/board/assign"] = () => json({ detail: "По этой КБ уже запущен весь тираж" }, 409);
    let boardReads = 0;
    answers["GET /api/production/board"] = () => {
      boardReads += 1;
      return json(boardReads === 1 ? { project: "BBB", tasks: [older], future: [future], skipped: [] } : { project: "BBB", tasks: [older], future: [], skipped: [] });
    };
    mount();
    await openNewKb();
    fireEvent.drop(row("Иванов Иван"), dt({ [DRAG_PF]: "tc-9:2" }));
    expect(await screen.findByText(/КБ уже запущена раньше \(ПЗ-5\), нового задания нет — ПФ не назначен/)).toBeInTheDocument();
    expect(posts("/api/production/board/assign")).toHaveLength(1);
  });

  it("повтор после 409 при нескольких заданиях КБ идёт в новое, а не в раннее", async () => {
    const older = asBoard(task("old", "BBB", [operation("o-1", 1), operation("o-2", 2, { stage: "Обжим" })],
      { version: 2, techcard_id: "tc-9", item: "BBBКБ2", quantity: 4, number: "ПЗ-5", created_at: "2026-11-01T08:00:00" }));
    let assigns = 0;
    answers["POST /api/production/board/assign"] = () => { assigns += 1; return assigns === 1 ? json({ detail: "stale" }, 409) : assignedAnswer(); };
    let boardReads = 0;
    answers["GET /api/production/board"] = () => {
      boardReads += 1;
      return json(boardReads === 1 ? { project: "BBB", tasks: [older], future: [future], skipped: [] }
        : { project: "BBB", tasks: [older, asBoard({ ...launchedN(true), created_at: "2026-12-07T09:59:00" })], future: [], skipped: [] });
    };
    mount();
    await openNewKb();
    fireEvent.drop(row("Иванов Иван"), dt({ [DRAG_PF]: "tc-9:2" }));
    await waitFor(() => expect(posts("/api/production/board/assign")).toHaveLength(2));
    expect(posts("/api/production/board/assign")[1].body).toMatchObject({ items: [{ task_id: "n", operation_id: "n2" }] });
  });

  it("первое назначение будущей КБ с ранним запуском: схема на созданном задании, остаток тиража остаётся будущей КБ", async () => {
    const older = asBoard(task("old", "BBB", [operation("o-1", 1), operation("o-2", 2, { stage: "Обжим" })],
      { version: 2, techcard_id: "tc-9", item: "BBBКБ2", quantity: 4, number: "ПЗ-5", created_at: "2026-11-01T08:00:00" }));
    answers["GET /api/production/board"] = () => json({ project: "BBB", tasks: [older], future: [future], skipped: [] });
    answers["POST /api/production/board/assign"] = () => json({ tasks: [{ ...launchedN(true), quantity: 5, created_at: "2026-12-07T10:00:00" }],
      created: [{ id: "n", number: "ПЗ-9" }], placed: [{ task_id: "n", task_number: "ПЗ-9", operation_id: "n1", position: 1, quantity: null, start: "", finish: "" }],
      refused: [], warnings: [], before: [{ task_id: "n", task_version: 1, operation_id: "n1", operator_id: null, remove_operator_id: "p2", start: null, finish: null, quantity: null }] });
    mount();
    await openNewKb();
    fireEvent.change(screen.getByRole("spinbutton", { name: /Тираж/ }), { target: { value: "5" } });
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_PF]: "tc-9:1" }));
    await waitFor(() => expect(screen.getByTestId("scheme")).toHaveAttribute("data-kb", "n"));
    // Остаток: 8 − 5 = 3 шт остаются будущей КБ.
    expect(await screen.findByText(/× 3 шт · 2 ПФ · новое задание/)).toBeInTheDocument();
    // Следующий ПФ схемы (теперь — ПФ созданного задания) — в созданное задание, не в раннее ПЗ-5.
    fireEvent.drop(row("Иванов Иван"), dt({ [DRAG_PF]: "n2" }));
    await waitFor(() => expect(posts("/api/production/board/assign")).toHaveLength(2));
    expect(posts("/api/production/board/assign")[1].body).toMatchObject({ items: [{ task_id: "n", operation_id: "n2" }] });
  });

  it("доска проекта не загрузилась — «Повторить» читает её снова", async () => {
    let fail = true;
    answers["GET /api/production/board"] = () => (fail ? json({ detail: "boom" }, 500) : json({ project: "BBB", tasks: [], future: [future], skipped: [] }));
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Проект BBB" }));
    fail = false;
    fireEvent.click(await screen.findByRole("button", { name: "Повторить" }));
    expect(await screen.findByTitle(/Показать схему ПФ BBB · КБ2/)).toBeInTheDocument();
  });

  it("возврат в окно перечитывает раскрытые проекты не чаще раза в 30 с и не во время выбора ПФ", async () => {
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Проект AAA" }));
    const reads = () => calls.filter((call) => call.path === "/api/production/board?project=AAA").length;
    await waitFor(() => expect(reads()).toBe(1));
    // ОТК списал штуку — заданий столько же, а КБ снова к запуску: список перечитывается вместе с проектами.
    const launchables = () => calls.filter((call) => call.path === "/api/production/launchable").length;
    const first = launchables();
    fireEvent.focus(window);
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect([reads(), launchables()]).toEqual([1, first]);
    vi.setSystemTime(new Date("2026-12-07T10:01:00+01:00"));
    fireEvent.focus(window);
    await waitFor(() => expect([reads(), launchables()]).toEqual([2, first + 1]));
    fireEvent.click(await screen.findByTitle(/Показать схему ПФ AAA/));
    fireEvent.click(await screen.findByRole("button", { name: "выбрать ПФ" }));
    vi.setSystemTime(new Date("2026-12-07T10:02:00+01:00"));
    fireEvent.focus(window);
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(reads()).toBe(2);
  });

  it("список «к запуску» не прочитался при возврате в окно — КБ остаётся на доске, строка говорит об этом; прочитался — строка ушла", async () => {
    let fail = false;
    const answer = () => json({ items: [{ techcard_id: "tc-9", project: "BBB", index: "КБ2", item: "BBBКБ2", name: "", customer: "", run: "8", deadline: null, launched: 0, written_off: 0, remainder: 8, operations: 2 }] });
    answers["GET /api/production/launchable"] = () => { if (fail) throw new TypeError("Failed to fetch"); return answer(); };
    mount();
    expect(await screen.findByRole("button", { name: "Проект BBB" })).toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    fail = true;
    vi.setSystemTime(new Date("2026-12-07T10:01:00+01:00"));
    fireEvent.focus(window);
    expect(await screen.findByRole("status")).toHaveTextContent(/Нет связи|не обновился/);
    expect(screen.getByRole("button", { name: "Проект BBB" })).toBeInTheDocument();
    fail = false;
    vi.setSystemTime(new Date("2026-12-07T10:02:00+01:00"));
    fireEvent.focus(window);
    await waitFor(() => expect(screen.queryByRole("status")).not.toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Проект BBB" })).toBeInTheDocument();
  });

  it("перенос, начатый на будущей КБ до ответа назначения и отпущенный после, идёт в созданное задание (тираж 10 из 30), второго запуска нет", async () => {
    const future30 = asBoard({ ...future, quantity: 30 } as ProductionTask);
    answers["GET /api/production/board"] = () => json({ project: "BBB", tasks: [], future: [future30], skipped: [] });
    let release: (value: Response) => void = () => {};
    let assigns = 0;
    answers["POST /api/production/board/assign"] = () => {
      assigns += 1;
      if (assigns > 1) return assignedAnswer();
      return new Promise<Response>((resolve) => { release = resolve; }) as unknown as Response;
    };
    mount();
    await openFuture();
    fireEvent.change(screen.getByRole("spinbutton", { name: /Тираж/ }), { target: { value: "10" } });
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_PF]: "tc-9:1" }));
    await waitFor(() => expect(posts("/api/production/board/assign")).toHaveLength(1));
    expect(posts("/api/production/board/assign")[0].body).toMatchObject({ items: [{ techcard_id: "tc-9", position: 1, run: 10 }] });
    // Перенос ПФ 2 начат до ответа…
    fireEvent.dragStart(screen.getByRole("img", { name: "блок ПФ" }), dt({}));
    release(json({ tasks: [{ ...launchedN(true), quantity: 10, created_at: "2026-12-07T10:00:00" }], created: [{ id: "n", number: "ПЗ-9" }],
      placed: [{ task_id: "n", task_number: "ПЗ-9", operation_id: "n1", position: 1, quantity: null, start: "", finish: "" }], refused: [], warnings: [],
      before: [{ task_id: "n", task_version: 1, operation_id: "n1", operator_id: null, remove_operator_id: "p2", start: null, finish: null, quantity: null }] }));
    await screen.findByText(/Назначено BBB · КБ2 · Нарезка → Петров Пётр/);
    // …и отпущен после: остаток 20 шт ещё будущая КБ с тем же ключом, но ПФ идёт в созданное задание.
    expect(screen.getByText("из 20")).toBeInTheDocument();
    fireEvent.drop(row("Иванов Иван"), dt({ [DRAG_PF]: "tc-9:2" }));
    await waitFor(() => expect(posts("/api/production/board/assign")).toHaveLength(2));
    expect(posts("/api/production/board/assign")[1].body).toMatchObject({ items: [{ task_id: "n", operation_id: "n2" }] });
    expect(posts("/api/production/board/assign").filter((call) => JSON.stringify(call.body).includes("techcard_id"))).toHaveLength(1);
  });

  it("мастер ушёл на другую КБ до ответа назначения — схема остаётся там, а не прыгает на созданное задание", async () => {
    let release: (value: Response) => void = () => {};
    answers["POST /api/production/board/assign"] = () => new Promise<Response>((resolve) => { release = resolve; }) as unknown as Response;
    mount();
    fireEvent.click(await screen.findByRole("button", { name: "Проект AAA" }));
    await openFuture();
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_PF]: "tc-9:1" }));
    await waitFor(() => expect(posts("/api/production/board/assign")).toHaveLength(1));
    fireEvent.click(await screen.findByTitle(/Показать схему ПФ AAA/));
    await waitFor(() => expect(screen.getByTestId("scheme")).toHaveAttribute("data-kb", "1"));
    release(assignedAnswer());
    await screen.findByText(/Назначено BBB · КБ2/);
    expect(screen.getByTestId("scheme")).toHaveAttribute("data-kb", "1");
  });

  it("ответ доски, запрошенный до назначения, не затирает влитое созданное задание", async () => {
    let stale: (value: Response) => void = () => {};
    let reads = 0;
    answers["GET /api/production/board"] = () => {
      reads += 1;
      if (reads === 1) return json({ project: "BBB", tasks: [], future: [future], skipped: [] });
      return new Promise<Response>((resolve) => { stale = resolve; }) as unknown as Response;
    };
    answers["POST /api/production/board/assign"] = assignedAnswer;
    const { rerender, props } = mount();
    await openFuture();
    // Чужое изменение задания проекта BBB — доска перечитывается, ответ задерживается.
    rerender(<ResourceBoard {...props} tasks={[...props.tasks, task("x", "BBB", [operation("x1", 1)], { status: "Выполнено" })]} />);
    await waitFor(() => expect(reads).toBe(2));
    fireEvent.drop(row("Петров Пётр"), dt({ [DRAG_PF]: "tc-9:1" }));
    await waitFor(() => expect(screen.getByTestId("scheme")).toHaveAttribute("data-kb", "n"));
    stale(json({ project: "BBB", tasks: [], future: [future], skipped: [] }));
    await new Promise((resolve) => setTimeout(resolve, 30));
    expect(screen.getByTestId("scheme")).toHaveAttribute("data-kb", "n");
  });
});
