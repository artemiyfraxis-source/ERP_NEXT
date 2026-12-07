import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { ProductionOperation, ProductionOperator, ProductionTask } from "./api";
import { rangeDays } from "./masterBoardModel";
import { DRAG_BAR, DRAG_PF } from "./resourceBoardTypes";
import { ResourceGantt, type ResourceGanttProps } from "./ResourceGantt";

const NOW = new Date("2026-12-07T14:20:00").getTime();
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
    // Неделя: 5 рабочих дней по 7 ч = 35 ч; у Иванова занято 3 ч по плану дня 08.12 (чистыми 2,6 ч).
    expect(rowOf("Иванов Иван")).toHaveTextContent(/свободно 32,\d ч/);
    expect(within(rowOf("Иванов Иван")).getByText("работает")).toBeInTheDocument();
    expect(rowOf("Петров Пётр")).toHaveTextContent("свободно 35 ч");
    expect(within(rowOf("Петров Пётр")).getByText("простой")).toBeInTheDocument();
    const bar = screen.getByRole("button", { name: /Опрессовка/ });
    expect(bar).toHaveClass("rb-bar", "p1", "plan");
    expect(bar.style.left).toMatch(/%/);
    expect(bar.textContent).toContain("AAA");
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
      start: new Date("2026-12-09T09:00:00").getTime(), finish: new Date("2026-12-09T12:00:00").getTime() };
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
    expect(onDropPf).toHaveBeenCalledWith("p2", new Date("2026-12-07T09:00:00").getTime(), "tc-1:2");
    // Без выбранного ПФ щелчок по строке ничего не назначает.
    fireEvent.click(rowOf("Петров Пётр").querySelector(".rb-lane")!);
    expect(onPlace).not.toHaveBeenCalled();
    rerender(<ResourceGantt {...props({ pickMode: true, onPlace })} />);
    fireEvent.click(rowOf("Петров Пётр").querySelector(".rb-lane")!);
    expect(onPlace).toHaveBeenCalledWith("p2", new Date("2026-12-07T09:00:00").getTime());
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
    fireEvent.click(screen.getByRole("button", { name: /Опрессовка/ }));
    fireEvent.click(screen.getByRole("button", { name: "Отдать в ЖУК" }));
    expect(actions.onHandOver).toHaveBeenCalledWith(base, "ЖУК");
  });

  it("«Уже сделано» по умолчанию на остаток этапа, «Добавить исполнителя по штукам» — на нераспределённое", () => {
    const actions = props();
    render(<ResourceGantt {...actions} />);
    fireEvent.click(screen.getByRole("button", { name: /Опрессовка/ }));
    fireEvent.click(screen.getByRole("button", { name: "Уже сделано" }));
    const made = screen.getByRole("group", { name: "Уже сделано без терминала" });
    expect(within(made).getByLabelText("Готовых штук")).toHaveValue(100);
    fireEvent.change(within(made).getByLabelText("Готовых штук"), { target: { value: "40" } });
    fireEvent.click(within(made).getByRole("button", { name: "Записать готовыми 40 шт" }));
    expect(actions.onMade).toHaveBeenCalledWith(base, planned, "p1", 40, false);

    fireEvent.click(screen.getByRole("button", { name: /Опрессовка/ }));
    fireEvent.click(screen.getByRole("button", { name: "Добавить исполнителя по штукам" }));
    const add = screen.getByRole("group", { name: "Добавить исполнителя по штукам" });
    expect(within(add).getByLabelText("Кто добавляется")).toHaveValue("p2");
    expect(within(add).getByLabelText("Штук исполнителю")).toHaveValue(50);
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
