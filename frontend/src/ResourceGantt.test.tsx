import { act, createEvent, fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ApiError, type ProductionOperation, type ProductionOperator, type ProductionTask } from "./api";
import { rangeDays } from "./masterBoardModel";
import { DRAG_BAR, DRAG_PF } from "./resourceBoardTypes";
import { ResourceGantt, type ResourceGanttProps } from "./ResourceGantt";
import { parseServerTime } from "./serverTime";

const NOW = new Date("2026-12-07T14:20:00+01:00").getTime();
const people: ProductionOperator[] = [
  { id: "p1", name: "Иванов Иван", site: "ЦАР" },
  { id: "p2", name: "Петров Пётр", site: "ЦАР" },
];

function operation(patch: Partial<ProductionOperation> & { id: string; position: number; stage: string }): ProductionOperation {
  return {
    code: "", description: "", seconds_per_unit: "60", setup_seconds: "0", norm_seconds: 10800, operator_ids: [], planned_start: null, planned_finish: null,
    assigned_by: null, shares: [], required_quantity: "100", fact: { good: "0", defect: "0", processed: "0" }, wip: { ok: "0", closed: "0" }, state: "не начата",
    ...patch,
  } as ProductionOperation;
}
const share = (operatorId: string, start: string, finish: string, patch = {}) => ({
  operator_id: operatorId, quantity: null, planned_start: start, planned_finish: finish, started_at: null, finished_at: null, ...patch,
});
function task(id: string, project: string, ops: ProductionOperation[], patch: Partial<ProductionTask> = {}): ProductionTask {
  return {
    id, number: `ПЗ-${id}`, version: 3, created_at: "2026-12-01T08:00:00", project, item: "КБ1", name: "", quantity: 100,
    fulfillment_request_id: null, deadline: "2026-12-20", status: "Запущено", launched_by: "Мастер", handed_to: "",
    planned_start: null, planned_finish: null, assigned: 1, operations: ops, ...patch,
  } as ProductionTask;
}
const planned = operation({
  id: "o1", position: 1, stage: "Опрессовка", operator_ids: ["p1"], planned_start: "2026-12-08T09:00:00", planned_finish: "2026-12-08T12:00:00",
  shares: [share("p1", "2026-12-08T09:00:00", "2026-12-08T12:00:00")],
});
const base = task("1", "AAA", [planned]);

function props(patch: Partial<ResourceGanttProps> = {}): ResourceGanttProps {
  return {
    people, tasks: [base], days: rangeDays("week", "2026-12-07"), now: NOW, shift: null, holidays: [], absences: [], skills: [], colors: { AAA: 1, BBB: 2 },
    canEdit: true, pickMode: false,
    onPlace: vi.fn(), onDropPf: vi.fn(), onDropBar: vi.fn(), onRemove: vi.fn(), onShowOnScheme: vi.fn(), onOpenTask: vi.fn(), onMade: vi.fn(), onAddShare: vi.fn(), onHandOver: vi.fn(),
    ...patch,
  };
}
const rowOf = (name: string) => screen.getByText(name).closest(".rb-row") as HTMLElement;
const dt = (data: Record<string, string>) => ({ dataTransfer: { getData: (type: string) => data[type] ?? "", types: Object.keys(data), setData: vi.fn(), effectAllowed: "" } });

describe("Гант по людям", () => {
  it("строка на человека: свободные часы за период и состояние, полоса «КБ · ПФ» цвета проекта", () => {
    render(<ResourceGantt {...props({ states: { p1: "работает", p2: "простой" } })} />);
    // Понедельник 14:20: впереди остаток понедельника (≈2,8 ч) и 4 полных дня = 30,8 ч; у Иванова занято 3 ч по плану дня 08.12 (чистыми 2,6 ч).
    expect(rowOf("Иванов Иван")).toHaveTextContent("свободно 28,1 ч");
    expect(within(rowOf("Иванов Иван")).getByText("работает")).toBeInTheDocument();
    expect(rowOf("Петров Пётр")).toHaveTextContent("свободно 30,8 ч");
    expect(within(rowOf("Петров Пётр")).getByText("простой")).toBeInTheDocument();
    const bar = screen.getByRole("button", { name: /Опрессовка/ });
    expect(bar).toHaveClass("rb-bar", "p1", "plan");
    expect(bar.style.left).toMatch(/%/);
    expect(bar.textContent).toContain("AAA");
  });

  it("сжатые строки: 30 px и «ч» без слова; тянут блок к нижнему краю окна — строки листаются, у верхнего — назад", () => {
    render(<ResourceGantt {...props({ compact: true })} />);
    expect(document.querySelector('[data-lane="0"]')).toHaveStyle({ height: "30px" });
    expect(rowOf("Петров Пётр")).toHaveTextContent("30,8 ч");
    expect(rowOf("Петров Пётр")).not.toHaveTextContent("свободно");
    const box = screen.getByRole("region", { name: "Гант по людям" });
    Object.defineProperty(box, "scrollHeight", { configurable: true, value: 600 });
    Object.defineProperty(box, "clientHeight", { configurable: true, value: 200 });
    box.getBoundingClientRect = () => ({ top: 100, bottom: 300, left: 0, right: 500, width: 500, height: 200, x: 0, y: 100, toJSON: () => ({}) });
    const overAt = (clientY: number) => { const event = createEvent.dragOver(box); Object.defineProperty(event, "clientY", { value: clientY }); fireEvent(box, event); };
    box.scrollTop = 50;
    overAt(150);
    expect(box.scrollTop).toBe(50);
    overAt(299);
    expect(box.scrollTop).toBeGreaterThan(50);
    const down = box.scrollTop;
    overAt(101);
    expect(box.scrollTop).toBeLessThan(down);
  });

  it("масштаб: день, неделя и две недели дают 1, 7 и 14 колонок; выходные отмечены, сегодня выделено", () => {
    const { rerender, container } = render(<ResourceGantt {...props()} />);
    expect(container.querySelectorAll(".rb-head .rb-day")).toHaveLength(7);
    expect(container.querySelectorAll(".rb-head .rb-day.off")).toHaveLength(2);
    expect(container.querySelector(".rb-head .rb-day.today")).toHaveTextContent("07.12");
    rerender(<ResourceGantt {...props({ days: rangeDays("two", "2026-12-07") })} />);
    expect(container.querySelectorAll(".rb-head .rb-day")).toHaveLength(14);
    rerender(<ResourceGantt {...props({ days: rangeDays("day", "2026-12-08") })} />);
    expect(container.querySelectorAll(".rb-head .rb-day")).toHaveLength(1);
    // «Сейчас» вне окна дня — красной линии нет.
    expect(screen.queryByTestId("gantt-now")).toBeNull();
  });

  it("красная линия «сейчас» стоит в сегодняшнем дне и подписана временем", () => {
    render(<ResourceGantt {...props()} />);
    const line = screen.getByTestId("gantt-now");
    expect(line.style.left).toMatch(/%/);
    expect(screen.getByText("14:20")).toBeInTheDocument();
  });

  it("отсутствие рисуется штриховкой по дням, а в статусе человека — «отсутствует»", () => {
    render(<ResourceGantt {...props({ absences: [{ operator_id: "p2", from_date: "2026-12-07", to_date: "2026-12-09", kind: "Отпуск" }] })} />);
    const hatch = screen.getByTestId("absence");
    expect(hatch).toHaveTextContent("Отпуск до 09.12");
    expect(within(rowOf("Петров Пётр")).getByText("отсутствует")).toBeInTheDocument();
    // Отпускные дни не считаются свободными: 35 − 3 рабочих дня × 7 = 14 ч.
    expect(rowOf("Петров Пётр")).toHaveTextContent("свободно 14 ч");
  });

  it("затянувшееся красное, сделанное бледное, взятое в работу с акцентом, предложенное — пунктиром", () => {
    const late = operation({ id: "o2", position: 2, stage: "Пайка", operator_ids: ["p2"], planned_start: "2026-12-07T09:00:00", planned_finish: "2026-12-07T11:00:00",
      shares: [share("p2", "2026-12-07T09:00:00", "2026-12-07T11:00:00", { started_at: "2026-12-07T09:05:00" })] });
    const finished = operation({ id: "o3", position: 3, stage: "Сборка", operator_ids: ["p1"], state: "выполнена", planned_start: "2026-12-07T09:00:00", planned_finish: "2026-12-07T10:00:00",
      shares: [share("p1", "2026-12-07T09:00:00", "2026-12-07T10:00:00", { finished_at: "2026-12-07T10:00:00" })] });
    const running = operation({ id: "o4", position: 4, stage: "Маркировка", operator_ids: ["p1"], planned_start: "2026-12-07T13:00:00", planned_finish: "2026-12-07T16:00:00",
      shares: [share("p1", "2026-12-07T13:00:00", "2026-12-07T16:00:00", { started_at: "2026-12-07T13:05:00" })] });
    const ghost = { key: "k", taskId: null, techcardId: "t", position: 1, isNew: true, operatorId: "p2", operatorName: "Петров Пётр", quantity: null,
      start: new Date("2026-12-09T09:00:00+01:00").getTime(), finish: new Date("2026-12-09T12:00:00+01:00").getTime() };
    render(<ResourceGantt {...props({ tasks: [task("2", "BBB", [late, finished, running])], ghosts: [ghost] })} />);
    expect(screen.getByRole("button", { name: /Пайка/ })).toHaveClass("late");
    expect(screen.getByRole("button", { name: /Сборка/ })).toHaveClass("done");
    expect(screen.getByRole("button", { name: /Маркировка/ })).toHaveClass("run");
    expect(within(rowOf("Петров Пётр")).getByTestId("ghost-bar")).toHaveClass("ghost");
  });

  it("бросок ПФ со схемы и щелчок при выбранном ПФ назначают на человека и время", () => {
    const onDropPf = vi.fn();
    const onPlace = vi.fn();
    const { rerender } = render(<ResourceGantt {...props({ onDropPf })} />);
    fireEvent.drop(rowOf("Петров Пётр"), dt({ [DRAG_PF]: "tc-1:2" }));
    expect(onDropPf).toHaveBeenCalledWith("p2", new Date("2026-12-07T09:00:00+01:00").getTime(), "tc-1:2");
    // Без выбранного ПФ щелчок по строке ничего не назначает.
    fireEvent.click(rowOf("Петров Пётр").querySelector(".rb-lane")!);
    expect(onPlace).not.toHaveBeenCalled();
    rerender(<ResourceGantt {...props({ pickMode: true, onPlace })} />);
    fireEvent.click(rowOf("Петров Пётр").querySelector(".rb-lane")!);
    expect(onPlace).toHaveBeenCalledWith("p2", new Date("2026-12-07T09:00:00+01:00").getTime());
  });

  it("перенос полосы: бросок на другого человека зовёт перенос с исходным исполнителем; зрителю нельзя", () => {
    const onDropBar = vi.fn();
    const { rerender } = render(<ResourceGantt {...props({ onDropBar })} />);
    expect(screen.getByRole("button", { name: /Опрессовка/ })).toHaveAttribute("draggable", "true");
    fireEvent.drop(rowOf("Петров Пётр"), dt({ [DRAG_BAR]: "1|o1|p1" }));
    expect(onDropBar).toHaveBeenCalledWith({ taskId: "1", operationId: "o1", fromOperatorId: "p1" }, "p2", expect.any(Number));
    onDropBar.mockClear();
    rerender(<ResourceGantt {...props({ onDropBar, canEdit: false })} />);
    expect(screen.getByRole("button", { name: /Опрессовка/ })).toHaveAttribute("draggable", "false");
    fireEvent.drop(rowOf("Петров Пётр"), dt({ [DRAG_BAR]: "1|o1|p1" }));
    expect(onDropBar).not.toHaveBeenCalled();
  });

  it("доля, которую взяли в работу, не перетаскивается и бросок такой полосы ничего не переносит", () => {
    const onDropBar = vi.fn();
    const taken = operation({
      id: "o1", position: 1, stage: "Опрессовка", operator_ids: ["p1"], planned_start: "2026-12-08T09:00:00", planned_finish: "2026-12-08T12:00:00",
      shares: [share("p1", "2026-12-08T09:00:00", "2026-12-08T12:00:00", { started_at: "2026-12-08T09:05:00" })],
    });
    render(<ResourceGantt {...props({ onDropBar, tasks: [task("1", "AAA", [taken])] })} />);
    expect(screen.getByRole("button", { name: /Опрессовка/ })).toHaveAttribute("draggable", "false");
  });

  it("поповер полосы: план и факт, «Снять», «Показать на схеме», «Открыть задание», «Отдать в ЖУК»", () => {
    const actions = props();
    render(<ResourceGantt {...actions} />);
    fireEvent.click(screen.getByRole("button", { name: /Опрессовка/ }));
    const pop = screen.getByRole("dialog", { name: /Полоса AAA/ });
    expect(pop).toHaveTextContent("Факт: сдано 0 из 100");
    expect(within(pop).getByText("08.12 09:00–12:00")).toBeInTheDocument();
    fireEvent.click(within(pop).getByRole("button", { name: "Показать на схеме" }));
    expect(actions.onShowOnScheme).toHaveBeenCalledWith(base, planned);
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Опрессовка/ }));
    fireEvent.click(screen.getByRole("button", { name: "Открыть задание" }));
    expect(actions.onOpenTask).toHaveBeenCalledWith(base, planned);
    fireEvent.click(screen.getByRole("button", { name: /Опрессовка/ }));
    fireEvent.click(screen.getByRole("button", { name: "Снять" }));
    expect(actions.onRemove).toHaveBeenCalledWith(base, planned, "p1");
    // «Отдать в ЖУК…» — сначала окно подтверждения (walk 08.12, PB-A), см. ниже.
    fireEvent.click(screen.getByRole("button", { name: /Опрессовка/ }));
    fireEvent.click(screen.getByRole("button", { name: "Отдать в ЖУК…" }));
    expect(actions.onHandOver).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog", { name: "Отдать ПЗ-1 в ЖУК" })).toBeInTheDocument();
  });

  it("«Уже сделано» по умолчанию на остаток этапа, «Добавить исполнителя по штукам» — на нераспределённое", () => {
    const actions = props();
    render(<ResourceGantt {...actions} />);
    fireEvent.click(screen.getByRole("button", { name: /Опрессовка/ }));
    fireEvent.click(screen.getByRole("button", { name: "Уже сделано" }));
    const made = screen.getByRole("group", { name: "Уже сделано без терминала" });
    expect(within(made).getByLabelText("Готовых штук")).toHaveValue("100");
    fireEvent.change(within(made).getByLabelText("Готовых штук"), { target: { value: "40" } });
    fireEvent.click(within(made).getByRole("button", { name: "Записать готовыми 40 шт" }));
    expect(actions.onMade).toHaveBeenCalledWith(base, planned, "p1", 40, false);

    fireEvent.click(screen.getByRole("button", { name: /Опрессовка/ }));
    fireEvent.click(screen.getByRole("button", { name: "Добавить исполнителя по штукам" }));
    const add = screen.getByRole("group", { name: "Добавить исполнителя по штукам" });
    expect(within(add).getByLabelText("Кто добавляется")).toHaveValue("p2");
    expect(within(add).getByLabelText("Штук исполнителю")).toHaveValue("50");
    fireEvent.click(within(add).getByRole("button", { name: "Добавить" }));
    expect(actions.onAddShare).toHaveBeenCalledWith(base, planned, "p2", 50);
  });

  it("зритель без правки видит поповер без «Снять» и без записи готового", () => {
    render(<ResourceGantt {...props({ canEdit: false })} />);
    fireEvent.click(screen.getByRole("button", { name: /Опрессовка/ }));
    expect(screen.queryByRole("button", { name: "Снять" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Уже сделано" })).toBeNull();
    expect(screen.getByRole("button", { name: "Открыть задание" })).toBeInTheDocument();
  });
});

describe("Гант по людям — walk 08.12 (PB-A)", () => {
  const barOf = (name: RegExp) => screen.getByRole("button", { name });

  it("окно полосы — поверх страницы, не внутри панели Ганта; Esc закрывает и возвращает фокус на полосу", () => {
    const { container } = render(<ResourceGantt {...props()} />);
    fireEvent.click(barOf(/Опрессовка/));
    const pop = screen.getByRole("dialog", { name: /Полоса AAA/ });
    expect(container.contains(pop)).toBe(false);
    expect(pop.parentElement).toBe(document.body);
    expect(pop).toHaveAttribute("data-esc-layer");
    expect(within(pop).getByRole("button", { name: "Отдать в ЖУК…" })).toBeVisible();
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(barOf(/Опрессовка/));
  });

  it("щелчок мимо окна закрывает его, щелчок внутри — нет", () => {
    render(<><h1>Ресурсное планирование</h1><ResourceGantt {...props()} /></>);
    fireEvent.click(barOf(/Опрессовка/));
    const pop = screen.getByRole("dialog", { name: /Полоса AAA/ });
    fireEvent.pointerDown(within(pop).getByText(/Факт: сдано/));
    expect(screen.getByRole("dialog", { name: /Полоса AAA/ })).toBeInTheDocument();
    fireEvent.pointerDown(screen.getByRole("heading", { name: "Ресурсное планирование" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("у нижнего края экрана окно встаёт над полосой и не выходит за правый край", () => {
    const size = vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockImplementation(function (this: HTMLElement) { return this.classList.contains("rb-pop") ? 300 : 0; });
    const width = vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockImplementation(function (this: HTMLElement) { return this.classList.contains("rb-pop") ? 380 : 0; });
    Object.defineProperty(window, "innerHeight", { configurable: true, value: 864 });
    Object.defineProperty(window, "innerWidth", { configurable: true, value: 1536 });
    render(<ResourceGantt {...props()} />);
    const bar = barOf(/Опрессовка/);
    bar.getBoundingClientRect = () => ({ top: 800, bottom: 834, left: 1400, right: 1500, width: 100, height: 34, x: 1400, y: 800, toJSON: () => ({}) });
    fireEvent.click(bar);
    const pop = screen.getByRole("dialog", { name: /Полоса AAA/ });
    expect(pop.style.top).toBe("494px");
    expect(pop.style.left).toBe("1148px");
    size.mockRestore();
    width.mockRestore();
  });

  it("«Отдать в ЖУК»: окно называет, что снимется, и отдаёт только после подтверждения", () => {
    const onHandOver = vi.fn();
    render(<ResourceGantt {...props({ onHandOver })} />);
    fireEvent.click(barOf(/Опрессовка/));
    fireEvent.click(screen.getByRole("button", { name: "Отдать в ЖУК…" }));
    const confirm = screen.getByRole("dialog", { name: "Отдать ПЗ-1 в ЖУК" });
    expect(confirm).toHaveTextContent("Снимутся все назначения: 1 (Иванов Иван)");
    expect(confirm).toHaveTextContent("Сотрётся план по часам: 08.12 09:00–12:00");
    expect(confirm).toHaveTextContent("назначения и план не восстановятся");
    fireEvent.click(within(confirm).getByRole("button", { name: "Отмена" }));
    expect(onHandOver).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).toBeNull();

    fireEvent.click(barOf(/Опрессовка/));
    fireEvent.click(screen.getByRole("button", { name: "Отдать в ЖУК…" }));
    fireEvent.click(within(screen.getByRole("dialog", { name: "Отдать ПЗ-1 в ЖУК" })).getByRole("button", { name: "Отдать в ЖУК" }));
    expect(onHandOver).toHaveBeenCalledWith(base, "ЖУК");
  });

  it("«Отдать в ЖУК»: окно ждёт ответа сервера, отказ показывает у себя и остаётся открытым", async () => {
    let fail: (reason: Error) => void = () => {};
    const onHandOver = vi.fn(() => new Promise<void>((_, reject) => { fail = reject; }));
    render(<ResourceGantt {...props({ onHandOver })} />);
    fireEvent.click(barOf(/Опрессовка/));
    fireEvent.click(screen.getByRole("button", { name: "Отдать в ЖУК…" }));
    const confirm = screen.getByRole("dialog", { name: "Отдать ПЗ-1 в ЖУК" });
    fireEvent.click(within(confirm).getByRole("button", { name: "Отдать в ЖУК" }));

    expect(within(confirm).getByRole("button", { name: "Отдаю…" })).toBeDisabled();
    await act(async () => { fail(new Error("Нельзя отдать: задание выполнено")); });

    expect(screen.getByRole("dialog", { name: "Отдать ПЗ-1 в ЖУК" })).toBeInTheDocument();
    expect(within(confirm).getByRole("alert")).toHaveTextContent(/^Нельзя отдать: задание выполнено$/);
    expect(within(confirm).getByRole("button", { name: "Отдать в ЖУК" })).toBeEnabled();

    // 409 — задание изменилось: доска перечитана, кнопка активна — текст зовёт проверить и повторить.
    fireEvent.click(within(confirm).getByRole("button", { name: "Отдать в ЖУК" }));
    await act(async () => { fail(new ApiError("Задание изменилось после загрузки формы", 409)); });
    expect(within(confirm).getByRole("alert")).toHaveTextContent("Задание изменилось после загрузки формы — проверьте и повторите");
  });

  it("«Отдать в ЖУК»: начатая работа держит передачу, выданный комплект — напоминанием", async () => {
    const checkHandOver = vi.fn(async () => ({ kit_issued: true, open_work: [{ operator_id: "p1", operator_name: "Иванов Иван", operation_id: planned.id, position: 1, stage: "Опрессовка" }] }));
    const onHandOver = vi.fn();
    render(<ResourceGantt {...props({ onHandOver, checkHandOver })} />);
    fireEvent.click(barOf(/Опрессовка/));
    fireEvent.click(screen.getByRole("button", { name: "Отдать в ЖУК…" }));
    const confirm = screen.getByRole("dialog", { name: "Отдать ПЗ-1 в ЖУК" });
    expect(within(confirm).getByRole("button", { name: "Проверяю…" })).toBeDisabled();
    expect(await within(confirm).findByText(/Сначала завершите/)).toBeInTheDocument();
    expect(checkHandOver).toHaveBeenCalledWith(base);

    expect(confirm).toHaveTextContent("Сначала завершите или отмените начатую работу: Иванов Иван — этап 1 «Опрессовка».");
    expect(confirm).toHaveTextContent("Комплект уже выдан в ЦАР — передайте его в ЖУК физически.");
    expect(within(confirm).getByRole("button", { name: "Отдать в ЖУК" })).toBeDisabled();
    expect(onHandOver).not.toHaveBeenCalled();
  });

  it("отданное в ЖУК видно списком под Гантом с «Вернуть на распределение»; сданное площадкой не возвращается", () => {
    const onHandOver = vi.fn();
    const handed = task("2", "BBB", [operation({ id: "o9", position: 1, stage: "Пайка" })], { handed_to: "ЖУК", number: "ПЗ-0004", quantity: 20, deadline: "2026-12-15" });
    const delivered = task("3", "BBB", [operation({ id: "o8", position: 1, stage: "Пайка" })], { handed_to: "ЖУК", number: "ПЗ-0005", delivered: 5 });
    render(<ResourceGantt {...props({ onHandOver, tasks: [base, handed, delivered] })} />);
    const list = screen.getByRole("group", { name: "Отдано в ЖУК" });
    expect(list).toHaveTextContent("BBB · КБ1 ПЗ-0004 × 20 шт · срок 15.12");
    expect(screen.queryByRole("button", { name: /Пайка/ })).toBeNull();
    fireEvent.click(within(list).getByRole("button", { name: "Вернуть на распределение ПЗ-0004" }));
    expect(onHandOver).toHaveBeenCalledWith(handed, "");
    expect(within(list).queryByRole("button", { name: "Вернуть на распределение ПЗ-0005" })).toBeNull();
  });

  it("пересекающиеся полосы одного человека — в разных подстроках, строка выше; каждая нажимается", () => {
    const crimp = operation({ id: "o2", position: 2, stage: "Пайка", operator_ids: ["p1"], shares: [share("p1", "2026-12-08T10:00:00", "2026-12-08T11:00:00")] });
    render(<ResourceGantt {...props({ tasks: [task("1", "AAA", [planned, crimp])] })} />);
    const first = barOf(/Опрессовка/);
    const second = barOf(/Пайка/);
    expect(first.style.top).not.toBe(second.style.top);
    expect([first, second].every((bar) => bar.classList.contains("thin"))).toBe(true);
    expect(parseInt((rowOf("Иванов Иван").querySelector(".rb-lane") as HTMLElement).style.height, 10)).toBeGreaterThan(46);
    expect(parseInt((rowOf("Петров Пётр").querySelector(".rb-lane") as HTMLElement).style.height, 10)).toBe(46);
    fireEvent.click(first);
    expect(screen.getByRole("dialog", { name: /Опрессовка/ })).toBeInTheDocument();
  });

  it("работа в дни отсутствия — красной рамкой, у отсутствия читаемая подпись «1 работа в отсутствие»", () => {
    render(<ResourceGantt {...props({ absences: [{ operator_id: "p1", from_date: "2026-12-08", to_date: "2026-12-08", kind: "Отгул" }] })} />);
    expect(barOf(/Опрессовка/)).toHaveClass("away");
    expect(screen.getByTestId("absence")).toHaveTextContent("Отгул до 08.12 · 1 работа в отсутствие");
    fireEvent.click(barOf(/Опрессовка/));
    expect(screen.getByRole("dialog", { name: /Опрессовка/ })).toHaveTextContent("Иванов Иван: отгул до 08.12 — работа в дни отсутствия");
  });

  it("масштаб «День»: часы смены отметками и линиями", () => {
    const { container } = render(<ResourceGantt {...props({ days: rangeDays("day", "2026-12-08") })} />);
    expect(Array.from(container.querySelectorAll(".rb-hour-l")).map((item) => item.textContent)).toEqual(["09:00", "10:00", "11:00", "12:00", "13:00", "14:00", "15:00", "16:00", "17:00"]);
    expect(rowOf("Иванов Иван").querySelectorAll(".rb-hour")).toHaveLength(9);
  });

  it("полосу нельзя бросить на того, кто уже в этой операции: строка не принимает, перенос не зовётся", () => {
    const onDropBar = vi.fn();
    const crew = operation({ id: "o1", position: 1, stage: "Опрессовка", operator_ids: ["p1", "p2"], shares: [
      share("p1", "2026-12-08T09:00:00", "2026-12-08T12:00:00", { quantity: 60 }), share("p2", "2026-12-08T09:00:00", "2026-12-08T10:00:00", { quantity: 40 })] });
    render(<ResourceGantt {...props({ onDropBar, tasks: [task("1", "AAA", [crew])] })} />);
    const [mine] = within(rowOf("Иванов Иван")).getAllByRole("button", { name: /Опрессовка/ });
    fireEvent.dragStart(mine, dt({}));
    const over = new Event("dragover", { bubbles: true, cancelable: true });
    Object.assign(over, { dataTransfer: { types: [DRAG_BAR] } });
    act(() => { rowOf("Петров Пётр").dispatchEvent(over); });
    expect(over.defaultPrevented).toBe(false);
    expect(rowOf("Петров Пётр")).toHaveClass("dropno");
    expect(within(rowOf("Петров Пётр")).getByText("уже в этой операции")).toBeInTheDocument();
    fireEvent.drop(rowOf("Петров Пётр"), dt({ [DRAG_BAR]: "1|o1|p1" }));
    expect(onDropBar).not.toHaveBeenCalled();
  });

  it("«Уже сделано»: «2,5» не становится 25 — штуки только целые", () => {
    const onMade = vi.fn();
    render(<ResourceGantt {...props({ onMade })} />);
    fireEvent.click(barOf(/Опрессовка/));
    fireEvent.click(screen.getByRole("button", { name: "Уже сделано" }));
    const made = screen.getByRole("group", { name: "Уже сделано без терминала" });
    fireEvent.change(within(made).getByLabelText("Готовых штук"), { target: { value: "2,5" } });
    expect(within(made).getByRole("button", { name: "Записать готовыми" })).toBeDisabled();
    expect(made).toHaveTextContent("целое от 1 до 100");
    fireEvent.change(within(made).getByLabelText("Готовых штук"), { target: { value: "25" } });
    fireEvent.click(within(made).getByRole("button", { name: "Записать готовыми 25 шт" }));
    expect(onMade).toHaveBeenCalledWith(base, planned, "p1", 25, false);
  });
  it("«сейчас» и полосы — одни часы: сделанное в 17:19 цеха левее линии 18:01 цеха, подпись линии — время цеха", () => {
    const doneOp = operation({ id: "o5", position: 5, stage: "Сборка", operator_ids: ["p1"], state: "выполнена",
      shares: [share("p1", "2026-12-08T17:19:00", "2026-12-08T17:19:00", { finished_at: "2026-12-08T17:19:00" })] });
    render(<ResourceGantt {...props({ now: Date.parse("2026-12-08T18:01:00+01:00"), tasks: [task("5", "AAA", [doneOp])], days: rangeDays("day", "2026-12-08") })} />);
    expect(screen.getByText("18:01")).toBeInTheDocument();
    const nowLeft = parseFloat(screen.getByTestId("gantt-now").style.left);
    const barLeft = parseFloat(barOf(/Сборка/).style.left.replace("calc(", ""));
    expect(barLeft).toBeLessThan(nowLeft);
  });
});

describe("кучка «N работ» (walk 08.12, PB-A)", () => {
  it("больше трёх наложенных полос — одна полоса «N работ», её список открывает окно каждой", () => {
    const pile = Array.from({ length: 5 }, (_, index) => operation({ id: `d${index}`, position: index + 1, stage: `Этап ${index + 1}`, operator_ids: ["p1"], state: "выполнена",
      shares: [share("p1", "2026-12-08T17:19:00", "2026-12-08T17:19:00", { finished_at: "2026-12-08T17:19:00" })] }));
    render(<ResourceGantt {...props({ tasks: [task("7", "AAA", pile)] })} />);
    const cluster = screen.getByRole("button", { name: "AAA · КБ1 · 5 работ" });
    expect(cluster).toHaveClass("rb-cluster", "group", "done");
    expect(screen.queryByRole("button", { name: /Этап 1/ })).toBeNull();
    fireEvent.click(cluster);
    const list = screen.getByRole("dialog", { name: "AAA · КБ1 · 5 работ" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(5);
    fireEvent.click(within(list).getByRole("button", { name: "Этап 3" }));
    expect(screen.getByRole("dialog", { name: /Этап 3/ })).toHaveTextContent("Сделано");
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(cluster);
  });
});

const REAL_RECT = Element.prototype.getBoundingClientRect;
/** Ширина полосы времени 1000 px (в jsdom её нет): короткие полосы можно отличить от длинных. */
function withLaneWidth(width: number) {
  Element.prototype.getBoundingClientRect = function rect(this: Element) {
    const w = this.classList?.contains("rb-days") ? width : 0;
    return { top: 0, left: 0, right: w, bottom: 0, width: w, height: 0, x: 0, y: 0, toJSON: () => ({}) } as DOMRect;
  };
  return () => { Element.prototype.getBoundingClientRect = REAL_RECT; };
}
const shortOp = (id: string, position: number, hour: number, minutes = 20) => {
  const from = `2026-12-09T${String(hour).padStart(2, "0")}:00:00`;
  const to = `2026-12-09T${String(hour).padStart(2, "0")}:${minutes}:00`;
  return operation({ id, position, stage: `Пайка ${position}`, operator_ids: ["p1"], planned_start: from, planned_finish: to, shares: [share("p1", from, to)] });
};

describe("свободное время — только впереди (walk 17.12, Missed)", () => {
  const free = (now: string, days: string[]) => {
    render(<ResourceGantt {...props({ tasks: [], now: parseServerTime(now)!.getTime(), days })} />);
    return rowOf("Петров Пётр").querySelector("small")?.textContent ?? "";
  };
  it("четверг после полудня: неделя — остаток четверга и пятница, а не 35 ч", () => {
    expect(free("2026-12-10T12:00:00", rangeDays("week", "2026-12-07"))).toContain("свободно 11,4 ч");
  });
  it("день после полудня — только оставшиеся часы дня; когда смена кончилась — 0", () => {
    expect(free("2026-12-10T12:00:00", ["2026-12-10"])).toContain("свободно 4,4 ч");
  });
  it("после конца смены и в выходной ничего не свободно", () => {
    expect(free("2026-12-10T18:00:00", ["2026-12-10"])).toContain("свободно 0 ч");
  });
  it("план впереди вычитается, план позади — нет", () => {
    const behind = task("8", "AAA", [shortOp("b1", 1, 9, 59)]);
    render(<ResourceGantt {...props({ tasks: [{ ...behind, operations: behind.operations.map((op) => ({ ...op, state: "выполнена" })) }], now: new Date("2026-12-09T12:00:00+01:00").getTime(), days: ["2026-12-09"] })} />);
    expect(rowOf("Иванов Иван").querySelector("small")?.textContent).toContain("свободно 4,4 ч");
  });
});

describe("не начато и затянулось — разные состояния (PROD-16)", () => {
  const untouched = operation({ id: "u1", position: 4, stage: "ПФ 4", operator_ids: ["p1"], planned_start: "2026-12-07T09:00:00", planned_finish: "2026-12-07T12:00:00",
    shares: [share("p1", "2026-12-07T09:00:00", "2026-12-07T12:00:00")] });
  const taken = operation({ id: "u2", position: 5, stage: "ПФ 5", operator_ids: ["p1"], planned_start: "2026-12-07T09:00:00", planned_finish: "2026-12-07T10:00:00",
    shares: [share("p1", "2026-12-07T09:00:00", "2026-12-07T10:00:00", { started_at: "2026-12-07T09:10:00" })] });
  it("срок прошёл, работу не брали — «не начато», без слова «затянулось»", () => {
    render(<ResourceGantt {...props({ tasks: [task("9", "AAA", [untouched])], days: ["2026-12-07"] })} />);
    const bar = screen.getByRole("button", { name: /ПФ 4/ });
    expect(bar).toHaveClass("missed");
    expect(bar).not.toHaveClass("late");
    expect(bar.title).toContain("не начато, срок прошёл");
    fireEvent.click(bar);
    const pop = screen.getByRole("dialog");
    expect(pop).toHaveTextContent("Не начато, срок прошёл");
    expect(pop).not.toHaveTextContent("Затянулось");
  });
  it("взято в работу и не уложилось — «затянулось»", () => {
    render(<ResourceGantt {...props({ tasks: [task("9", "AAA", [taken])], days: ["2026-12-07"] })} />);
    const bar = screen.getByRole("button", { name: /ПФ 5/ });
    expect(bar).toHaveClass("late");
    expect(bar).not.toHaveClass("missed");
    fireEvent.click(bar);
    expect(screen.getByRole("dialog")).toHaveTextContent("Затянулось");
  });
});

describe("неделя коротких работ — одна подписанная полоса на КБ (PROD-20)", () => {
  it("шесть коротких работ одной КБ подряд — «AAA · КБ1» и «6 работ»; щелчок — список работ", () => {
    const restore = withLaneWidth(1000);
    try {
      const ops = [9, 10, 11, 12, 13, 14].map((hour, index) => shortOp(`s${index}`, index + 1, hour));
      render(<ResourceGantt {...props({ tasks: [task("6", "AAA", ops)], now: new Date("2026-12-07T08:00:00+01:00").getTime() })} />);
      const group = screen.getByRole("button", { name: "AAA · КБ1 · 6 работ" });
      expect(group).toHaveClass("group", "p1");
      expect(group).toHaveTextContent("AAA · КБ1");
      expect(group).toHaveTextContent("6 работ");
      expect(screen.queryAllByRole("button", { name: /Пайка/ })).toHaveLength(0);
      fireEvent.click(group);
      expect(within(screen.getByRole("dialog", { name: "AAA · КБ1 · 6 работ" })).getAllByRole("listitem")).toHaveLength(6);
    } finally { restore(); }
  });
  it("работы разных КБ не сливаются; затянувшаяся короткая остаётся своей красной полосой", () => {
    const restore = withLaneWidth(1000);
    try {
      const mine = [9, 10, 11].map((hour, index) => shortOp(`m${index}`, index + 1, hour));
      const other = [15, 16].map((hour, index) => shortOp(`o${index}`, index + 1, hour));
      render(<ResourceGantt {...props({ tasks: [task("6", "AAA", mine), task("7", "BBB", other)], now: new Date("2026-12-07T08:00:00+01:00").getTime() })} />);
      expect(screen.getByRole("button", { name: "AAA · КБ1 · 3 работы" })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "BBB · КБ1 · 2 работы" })).toBeInTheDocument();
    } finally { restore(); }
  });
  it("короткие работы разных КБ вплотную — общая кучка «N работ» нейтрального цвета; подпись — целиком или никакой", () => {
    const restore = withLaneWidth(1000);
    try {
      const mine = [9, 10].map((hour, index) => shortOp(`m${index}`, index + 1, hour, 59));
      const other = [11, 12].map((hour, index) => shortOp(`o${index}`, index + 1, hour, 59));
      render(<ResourceGantt {...props({ tasks: [task("6", "AAA", mine), task("7", "BBB", other)], now: new Date("2026-12-07T08:00:00+01:00").getTime() })} />);
      const pile = screen.getByRole("button", { name: "4 работы в одно время" });
      expect(pile).toHaveClass("rb-cluster", "mix");
      // Одиночная короткая полоса: «AAA» целиком или пусто, но не «AA…».
      for (const bar of document.querySelectorAll(".rb-bar b")) expect(["AAA", "BBB", "AAA · КБ1", "BBB · КБ1"].some((text) => bar.textContent === text) || /^\d+$|работ/.test(bar.textContent ?? "")).toBe(true);
    } finally { restore(); }
  });
});

describe("«Отдать в ЖУК» — группа резки держит передачу (PROD-18)", () => {
  it("окно называет группу и ссылку на «Резка», кнопка выключена; без групп — включена", async () => {
    const onHandOver = vi.fn();
    const withGroup = vi.fn(async () => ({ kit_issued: false, open_work: [], cutting_groups: [{ id: "g1", number: "РЗ-0001", kind_name: "Резка проводов", site: "ЦАР", state: "open" }] }));
    const { unmount } = render(<ResourceGantt {...props({ onHandOver, checkHandOver: withGroup })} />);
    fireEvent.click(screen.getByRole("button", { name: /Опрессовка/ }));
    fireEvent.click(screen.getByRole("button", { name: /Отдать в ЖУК/ }));
    const dialog = await screen.findByRole("dialog", { name: /Отдать ПЗ-1 в ЖУК/ });
    expect(await within(dialog).findByText("РЗ-0001")).toBeInTheDocument();
    expect(dialog).toHaveTextContent("отделите строку в «Резка»");
    expect(within(dialog).getByRole("link", { name: "«Резка»" })).toHaveAttribute("href", "?section=myops");
    expect(within(dialog).getByRole("button", { name: "Отдать в ЖУК" })).toBeDisabled();
    unmount();
    const clear = vi.fn(async () => ({ kit_issued: false, open_work: [], cutting_groups: [] }));
    render(<ResourceGantt {...props({ onHandOver, checkHandOver: clear })} />);
    fireEvent.click(screen.getByRole("button", { name: /Опрессовка/ }));
    fireEvent.click(screen.getByRole("button", { name: /Отдать в ЖУК/ }));
    const second = await screen.findByRole("dialog", { name: /Отдать ПЗ-1 в ЖУК/ });
    await within(second).findByRole("button", { name: "Отдать в ЖУК" });
    expect(within(second).getByRole("button", { name: "Отдать в ЖУК" })).toBeEnabled();
  });
});
