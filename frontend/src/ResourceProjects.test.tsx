import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { BoardData, BoardTask, KitsetTile, ProductionOperation, ProductionTask } from "./api";
import type { TodayStuck } from "./productionTodayApi";
import { projectRows, ResourceProjects, type ResourceProjectsProps } from "./ResourceProjects";

function operation(id: string, position: number, patch: Partial<ProductionOperation> = {}): ProductionOperation {
  return {
    id, position, code: "", stage: `Этап ${position}`, description: "", seconds_per_unit: "60", setup_seconds: "0", norm_seconds: 3600, operator_ids: [],
    planned_start: null, planned_finish: null, assigned_by: null, shares: [], required_quantity: "10", state: "не начата", ...patch,
  } as ProductionOperation;
}
function task(id: string, project: string, ops: ProductionOperation[], patch: Partial<ProductionTask> = {}): ProductionTask {
  return {
    id, number: `ПЗ-${id}`, version: 1, created_at: "2026-12-01T08:00:00", project, item: "КБ1", name: "", quantity: 10, fulfillment_request_id: null,
    deadline: null, status: "Запущено", launched_by: "Мастер", handed_to: "", planned_start: null, planned_finish: null, assigned: 0, operations: ops, ...patch,
  } as ProductionTask;
}
const equipment = { key: "k", label: "Станок", limited: false };
const asBoard = (item: ProductionTask): BoardTask => ({ ...item, operations: item.operations.map((op) => ({ ...op, equipment })) }) as BoardTask;
const tile = (project: string, patch: Partial<KitsetTile> = {}): KitsetTile => ({
  project, customer: `Заказчик ${project}`, calc_source: "", updated_at: "", updated_by: "", assemblies: 1, lines: 1, kbs: [], status: "В работе", kb_stages: [], blocker: "", ...patch,
});

const tasks = [
  task("1", "BBB", [operation("a", 1), operation("b", 2, { operator_ids: ["p1"] })]),
  task("2", "AAA", [operation("c", 1)]),
  task("3", "CCC", [operation("d", 1)]),
  task("4", "STP", [operation("e", 1)]),
];
const deadlines = {
  bbb: { deadline: "2026-12-18", days_left: 11 }, aaa: { deadline: "2026-12-05", days_left: -2 }, ccc: { deadline: "2026-12-10", days_left: 3 },
  stp: { deadline: "2026-12-12", days_left: 5 },
};
const tiles = { statuses: ["Новый", "В работе", "Отгружено"], items: [tile("AAA"), tile("BBB"), tile("CCC"), tile("STP", { blocker: "СТОП" })] };

function props(patch: Partial<ResourceProjectsProps> = {}): ResourceProjectsProps {
  return {
    tasks, ready: [], tiles, projectDeadlines: deadlines, stuck: [], boards: {}, open: [], selected: null, runs: {}, today: "2026-12-07",
    canEdit: true, canOpenProject: true,
    onToggle: vi.fn(), onSelect: vi.fn(), onRun: vi.fn(), onAutoplan: vi.fn(), onHandBack: vi.fn(), onOpenProject: vi.fn(), ...patch,
  };
}

describe("панель «Проекты»", () => {
  it("проекты идут по сроку ДЛ, просроченный ДЛ красный, СТОП — серой строкой внизу без раскрытия", () => {
    render(<ResourceProjects {...props()} />);
    const names = screen.getAllByRole("button", { name: /^Проект / }).map((button) => button.getAttribute("aria-label"));
    expect(names).toEqual(["Проект AAA", "Проект CCC", "Проект BBB"]);
    expect(screen.getByText("ДЛ 05.12")).toHaveClass("late");
    expect(screen.getByText("ДЛ 10.12")).toHaveClass("soon");
    expect(screen.getByText("ДЛ 18.12")).toHaveClass("ok");
    const stop = screen.getByText("СТОП").closest(".rb-pr") as HTMLElement;
    expect(stop).toHaveClass("stop");
    expect(within(stop).queryByRole("button")).toBeNull();
    expect(stop.compareDocumentPosition(screen.getByLabelText("Проект BBB")) & Node.DOCUMENT_POSITION_PRECEDING).toBeTruthy();
  });

  it("не назначено считает ПФ без исполнителя и часы по норме; КБ к запуску без доски — отдельным числом, не операциями ЭТК", () => {
    // /launchable.operations — шаги ЭТК (4), а не ПФ: в «не назначено … ПФ» их не складываем (PROD-07).
    const ready = [{ techcard_id: "t1", project: "BBB", index: "КБ2", item: "BBBКБ2", name: "", customer: "", run: "5", deadline: null, launched: 0, operations: 4 }];
    const rows = projectRows({ ...props({ ready }) });
    expect(rows.find((row) => row.project === "BBB")).toMatchObject({ free: 1, newKb: 1, hours: 1, deadline: "2026-12-18", late: false });
    expect(rows.find((row) => row.project === "AAA")).toMatchObject({ free: 1, newKb: 0, late: true });
    render(<ResourceProjects {...props({ ready })} />);
    expect(screen.getByText("не назначено 1 ПФ · 1 ч · КБ к запуску: 1")).toBeInTheDocument();
  });

  it("раскрытый проект считает по доске: итог проекта — сумма строк КБ, часы будущих КБ по норме ПФ; шапка — сумма проектов", () => {
    const ready = [{ techcard_id: "tc9", project: "BBB", index: "КБ2", item: "BBBКБ2", name: "", customer: "", run: "8", deadline: null, launched: 0, operations: 17 }];
    const future = asBoard({ ...task("f1", "BBB", [operation("f-1", 1), operation("f-2", 2), operation("f-3", 3)], { pending: true, techcard_id: "tc9", techcard_version: 4, quantity: 8, item: "BBBКБ2" }) });
    const board: BoardData = { project: "BBB", tasks: [asBoard(tasks[0])], future: [future], skipped: [] };
    const rows = projectRows({ ...props({ ready, boards: { BBB: board } }) });
    // Задание: 1 свободный ПФ из 2; будущая КБ: 3 ПФ (не 17 операций ЭТК) → 4 ПФ, 4 ч.
    expect(rows.find((row) => row.project === "BBB")).toMatchObject({ free: 4, newKb: 0, hours: 4 });
    render(<ResourceProjects {...props({ ready, open: ["BBB"], boards: { BBB: board } })} />);
    expect(screen.getByText("не назначено 1")).toBeInTheDocument();
    expect(screen.getByText("не назначено 3")).toBeInTheDocument();
    expect(screen.getByText("не назначено 4 ПФ · 4 ч")).toBeInTheDocument();
    // Шапка: BBB 4 + AAA 1 + CCC 1 (СТОП не считается).
    expect(screen.getByText("не назначено 6 ПФ")).toBeInTheDocument();
  });

  it("неверный тираж будущей КБ: «Автораспределить» проекта недоступно, причина видна строкой", () => {
    const future = asBoard({ ...task("f1", "BBB", [operation("f-1", 1)], { pending: true, techcard_id: "tc9", quantity: 8, item: "BBBКБ2" }) });
    const board: BoardData = { project: "BBB", tasks: [], future: [future], skipped: [] };
    const { rerender } = render(<ResourceProjects {...props({ open: ["BBB"], boards: { BBB: board }, runs: { tc9: "0" } })} />);
    expect(screen.getByRole("button", { name: "Автораспределить проект BBB" })).toBeDisabled();
    expect(screen.getByText("Тираж BBB · КБ2 — от 1 до 8 шт: исправьте, чтобы автораспределить")).toBeInTheDocument();
    rerender(<ResourceProjects {...props({ open: ["BBB"], boards: { BBB: board }, runs: { tc9: "5" } })} />);
    expect(screen.getByRole("button", { name: "Автораспределить проект BBB" })).toBeEnabled();
    expect(screen.queryByText(/исправьте, чтобы автораспределить/)).toBeNull();
  });

  it("«стоит и почему» из «Сегодня» — подсказкой в строке проекта", () => {
    const stuck = [{ kind: "etk", project: "CCC", item: "КБ1", reason: "нет ЭТК", task_id: null, task_number: "", operation_id: null, position: null, stage: "", operator_name: "", since: null, fix: "techcards", fix_label: "ЭТК" }] as TodayStuck[];
    render(<ResourceProjects {...props({ stuck })} />);
    expect(screen.getByText("стоит: нет ЭТК")).toBeInTheDocument();
  });

  it("раскрытие зовёт переключатель; «Только с нераспределёнными» и поиск прячут лишнее", () => {
    const onToggle = vi.fn();
    const { rerender } = render(<ResourceProjects {...props({ onToggle })} />);
    fireEvent.click(screen.getByRole("button", { name: "Проект CCC" }));
    expect(onToggle).toHaveBeenCalledWith("CCC");
    const withAssigned = [...tasks.slice(0, 1), task("2", "AAA", [operation("c", 1, { operator_ids: ["p1"] })]), ...tasks.slice(2)];
    rerender(<ResourceProjects {...props({ onToggle, tasks: withAssigned })} />);
    fireEvent.click(screen.getByRole("checkbox", { name: /Только с нераспределёнными/ }));
    expect(screen.queryByRole("button", { name: "Проект AAA" })).toBeNull();
    expect(screen.getByRole("button", { name: "Проект CCC" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("checkbox", { name: /Только с нераспределёнными/ }));
    fireEvent.change(screen.getByRole("searchbox", { name: "Поиск проекта" }), { target: { value: "bbb" } });
    expect(screen.queryByRole("button", { name: "Проект CCC" })).toBeNull();
    expect(screen.getByRole("button", { name: "Проект BBB" })).toBeInTheDocument();
  });

  it("раскрытый проект: КБ заданий и будущие задания с тиражом, КБ без ЭТК серой строкой; выбор КБ и тираж", () => {
    const future = asBoard({ ...task("f1", "BBB", [operation("f-1", 1), operation("f-2", 2)], { pending: true, techcard_id: "tc9", techcard_version: 4, quantity: 8, item: "BBBКБ2" }) });
    const board: BoardData = {
      project: "BBB", tasks: [asBoard(tasks[0])], future: [future],
      skipped: [{ techcard_id: "x", techcard_version: 1, project: "BBB", index: "КБ3", name: "", reason: "нет ЭТК у техкарты" }],
    };
    const onSelect = vi.fn();
    const onRun = vi.fn();
    const onAutoplan = vi.fn();
    render(<ResourceProjects {...props({ open: ["BBB"], boards: { BBB: board }, onSelect, onRun, onAutoplan })} />);
    const kbs = document.querySelectorAll(".rb-kbr");
    expect(kbs).toHaveLength(3);
    expect(screen.getByText("не назначено 1")).toBeInTheDocument();      // у задания один ПФ без исполнителя
    expect(screen.getByText("не назначено 2")).toBeInTheDocument();      // новое задание: оба ПФ
    expect(screen.getByText("нет ЭТК")).toBeInTheDocument();
    const run = screen.getByRole("spinbutton", { name: /Тираж/ });
    expect(run).toHaveValue(8);
    fireEvent.change(run, { target: { value: "3" } });
    expect(onRun).toHaveBeenCalledWith("tc9", "3");
    fireEvent.click(screen.getByTitle(/Показать схему ПФ BBB · КБ2/));
    expect(onSelect).toHaveBeenCalledWith("BBB", { task: expect.objectContaining({ id: "f1", quantity: 8 }), isFuture: true });
    // У строк КБ своей кнопки нет: проект — в его строке, одна КБ — «Автораспределить КБ» на схеме (PROD-26).
    expect(screen.queryByRole("button", { name: /Автораспределить BBB · КБ/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Автораспределить проект BBB" }));
    expect(onAutoplan).toHaveBeenCalledWith({ project: "BBB" });
  });

  it("тираж меньше остатка и неверное значение: подсказка «от 1 до N», в КБ идёт введённый тираж", () => {
    const future = asBoard({ ...task("f1", "BBB", [operation("f-1", 1)], { pending: true, techcard_id: "tc9", quantity: 8, item: "BBBКБ2" }) });
    const board: BoardData = { project: "BBB", tasks: [], future: [future], skipped: [] };
    const onSelect = vi.fn();
    const { rerender } = render(<ResourceProjects {...props({ open: ["BBB"], boards: { BBB: board }, runs: { tc9: "12" } })} />);
    expect(screen.getByText("от 1 до 8")).toBeInTheDocument();
    rerender(<ResourceProjects {...props({ open: ["BBB"], boards: { BBB: board }, runs: { tc9: "3" }, onSelect })} />);
    fireEvent.click(screen.getByTitle(/Показать схему ПФ/));
    expect(onSelect).toHaveBeenCalledWith("BBB", { task: expect.objectContaining({ quantity: 3 }), isFuture: true });
  });

  it("«Открыть проект» зовёт переход; без доступа ссылки нет; доска ещё грузится — «Загрузка…»", () => {
    const onOpenProject = vi.fn();
    const { rerender } = render(<ResourceProjects {...props({ open: ["AAA"], boards: { AAA: undefined }, onOpenProject })} />);
    expect(screen.getByText("Загрузка…")).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Открыть проект" })[0]);
    expect(onOpenProject).toHaveBeenCalledWith("AAA");
    rerender(<ResourceProjects {...props({ canOpenProject: false })} />);
    expect(screen.queryByRole("button", { name: "Открыть проект" })).toBeNull();
  });

  it("КБ, отданную в ЖУК, здесь не назначают: строку не выбрать, «Автораспределить» нет — подпись «назначает площадка», «Вернуть» есть", () => {
    const handed = asBoard(task("h1", "BBB", [operation("h-1", 1), operation("h-2", 2)], { handed_to: "ЖУК", delivered: 0 }));
    const board: BoardData = { project: "BBB", tasks: [handed], future: [], skipped: [] };
    const onSelect = vi.fn();
    const onAutoplan = vi.fn();
    const onHandBack = vi.fn();
    render(<ResourceProjects {...props({ open: ["BBB"], boards: { BBB: board }, onSelect, onAutoplan, onHandBack })} />);
    const row = document.querySelector<HTMLElement>(".rb-kbr")!;

    expect(row).toHaveTextContent("отдано в ЖУК");
    expect(row).toHaveTextContent("в ЖУК: назначает площадка");
    const pick = row.querySelector<HTMLButtonElement>(".rb-kb-main")!;
    expect(pick).toBeDisabled();
    fireEvent.click(pick);
    expect(onSelect).not.toHaveBeenCalled();
    expect(within(row).queryByRole("button", { name: /Автораспределить/ })).toBeNull();
    expect(pick).toHaveAttribute("title", expect.stringContaining("Вернуть на распределение"));
    fireEvent.click(within(row).getByRole("button", { name: "Вернуть на распределение" }));
    expect(onHandBack).toHaveBeenCalledWith(handed);
  });

  it("зрителю без правки кнопок распределения нет", () => {
    render(<ResourceProjects {...props({ canEdit: false })} />);
    expect(screen.queryByRole("button", { name: /Автораспределить/ })).toBeNull();
  });
});
