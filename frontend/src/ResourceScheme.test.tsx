import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import type { BoardTask } from "./api";
import type { GhostSlot, KbRef, PfCandidate, PfNode } from "./resourceBoardTypes";
import { ResourceScheme, type ResourceSchemeProps } from "./ResourceScheme";
import { parseServerTime } from "./serverTime";

const kb: KbRef = { task: { id: "t1", project: "708К", item: "КБ1", quantity: 10, run: "12" } as unknown as BoardTask, isFuture: false };
const at = (hhmm: string) => parseServerTime(`2026-12-08T${hhmm}:00`)!.getTime();

function node(key: string, position: number, level: number, inputs: string[], over: Partial<PfNode> = {}): PfNode {
  return { key, taskId: "t1", techcardId: null, position, title: `Этап ${position}`, ops: "Резка · Обжим", seconds: 7200, inputs, final: false, level, state: "free", slots: [], ...over };
}

const nodes: PfNode[] = [
  node("a", 1, 0, [], { state: "done", slots: [{ operatorId: "p1", operatorName: "Иванов И.", start: at("09:00"), finish: at("11:00"), quantity: null }] }),
  node("b", 2, 1, ["a"], { state: "progress", slots: [{ operatorId: "p1", operatorName: "Иванов И.", start: at("11:00"), finish: at("12:30"), quantity: null }] }),
  node("c", 3, 1, ["a"]),
  node("d", 4, 2, ["b", "c"], { final: true }),
];

function props(over: Partial<ResourceSchemeProps> = {}): ResourceSchemeProps {
  return { kb, nodes, ghosts: [], selected: null, onSelect: vi.fn(), onDragStart: vi.fn(), candidates: [], onPickCandidate: vi.fn(), onShowOnGantt: vi.fn(), onAutoplan: vi.fn(), autoplanBusy: false, canEdit: true, ...over };
}

it("renders blocks, arrows and states with the header", () => {
  const { container } = render(<ResourceScheme {...props()} />);
  expect(screen.getByRole("heading").textContent).toContain("12 шт");
  expect(container.querySelectorAll("[data-pf]")).toHaveLength(4);
  expect(container.querySelectorAll(".pfs-edge:not(.pfs-edge-hit)")).toHaveLength(4);
  expect(container.querySelector('[data-pf="a"]')?.className).toContain("rs-done");
  expect(container.querySelector('[data-pf="a"]')?.textContent).toContain("Иванов · 08.12 09:00–11:00 · сделано");
  expect(container.querySelector('[data-pf="b"]')?.className).toContain("rs-progress");
  expect(container.querySelector('[data-pf="c"]')?.textContent).toContain("не назначен");
});

it("shows a ghost proposal on a free block", () => {
  const ghost: GhostSlot = { key: "c", taskId: "t1", techcardId: null, position: 3, isNew: false, operatorId: "p2", operatorName: "Петров П.", start: at("10:00"), finish: at("12:00"), quantity: null };
  const { container } = render(<ResourceScheme {...props({ ghosts: [ghost] })} />);
  expect(container.querySelector('[data-pf="c"]')?.className).toContain("rs-ghost");
  expect(container.querySelector('[data-pf="c"]')?.textContent).toContain("→ Петров 08.12");
});

it("selects a free block by click and Enter, clears it on Escape", () => {
  const p = props({ selected: "c" });
  const { container } = render(<ResourceScheme {...p} />);
  const free = container.querySelector('[data-pf="d"]') as HTMLElement;
  fireEvent.click(free);
  expect(p.onSelect).toHaveBeenLastCalledWith("d");
  // Блок выбирается и кнопкой заголовка (клавиатура: Enter на ней даёт щелчок).
  fireEvent.click(container.querySelector('[data-pf="d"] .pfs-btitle') as HTMLElement);
  expect(p.onSelect).toHaveBeenLastCalledWith("d");
  fireEvent.keyDown(free, { key: "Escape" });
  expect(p.onSelect).toHaveBeenLastCalledWith(null);
  fireEvent.click(container.querySelector('[data-pf="a"]') as HTMLElement);
  expect(p.onSelect).not.toHaveBeenCalledWith("a");
});

it("lists candidates for the selected block, picks one, greys the blocked", () => {
  const candidates: PfCandidate[] = [
    { operatorId: "p2", operatorName: "Петров П.", start: at("10:00"), finish: at("14:00") },
    { operatorId: "p3", operatorName: "Сидоров С.", start: at("10:00"), finish: at("10:00"), blocked: "нет допуска" },
  ];
  const p = props({ selected: "c", candidates });
  render(<ResourceScheme {...p} />);
  fireEvent.click(screen.getByRole("button", { name: /Петров/ }));
  expect(p.onPickCandidate).toHaveBeenCalledWith("c", candidates[0]);
  expect(screen.getByText(/старт 08.12 10:00/)).toBeTruthy();
  const blocked = screen.getByRole("button", { name: /Сидоров/ }) as HTMLButtonElement;
  expect(blocked.disabled).toBe(true);
  expect(blocked.textContent).toContain("нет допуска");
});

it("assigned block jumps to the Gantt, free block drags, autoplan button calls back", () => {
  const p = props();
  const { container } = render(<ResourceScheme {...p} />);
  fireEvent.click(container.querySelector('[data-pf="b"] .rs-show') as HTMLElement);
  expect(p.onShowOnGantt).toHaveBeenCalledWith("b");
  expect(container.querySelector('[data-pf="b"]')?.getAttribute("draggable")).not.toBe("true");
  const free = container.querySelector('[data-pf="c"]') as HTMLElement;
  expect(free.getAttribute("draggable")).toBe("true");
  const setData = vi.fn();
  fireEvent.dragStart(free, { dataTransfer: { setData } });
  expect(setData).toHaveBeenCalledWith("application/x-erp-pf", "c");
  expect(p.onDragStart).toHaveBeenCalledWith("c", expect.anything());
  fireEvent.dragStart(container.querySelector('[data-pf="b"]') as HTMLElement);
  expect(p.onDragStart).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole("button", { name: "Автораспределить КБ" }));
  expect(p.onAutoplan).toHaveBeenCalled();
});

it("read-only mode hides autoplan and has no drag", () => {
  const { container } = render(<ResourceScheme {...props({ canEdit: false })} />);
  expect(screen.queryByRole("button", { name: "Автораспределить КБ" })).toBeNull();
  expect(container.querySelector('[data-pf="c"]')?.getAttribute("draggable")).not.toBe("true");
});

it("empty states", () => {
  const { rerender } = render(<ResourceScheme {...props({ kb: null, nodes: [] })} />);
  expect(screen.getByText("Выберите КБ справа")).toBeTruthy();
  rerender(<ResourceScheme {...props({ nodes: [] })} />);
  expect(screen.getByText("Нет ЭТК — схему не построить")).toBeTruthy();
});

it("numbers blocks by order, shows minutes per product and hours per task", () => {
  const { container } = render(<ResourceScheme {...props()} />);
  expect(container.querySelector('[data-pf="d"]')?.textContent).toContain("ПФ 4");
  // 7200 с на 10 шт задания = 12 мин на изделие; 2 ч на задание — в статусной строке.
  expect(container.querySelector('[data-pf="c"] .pfs-btime')?.textContent).toBe("12 мин");
  expect(container.querySelector('[data-pf="c"] .rs-status')?.textContent).toContain("2 ч");
});

it("does not select an assigned block", () => {
  const p = props();
  const { container } = render(<ResourceScheme {...p} />);
  fireEvent.click(container.querySelector('[data-pf="b"] .pfs-btitle') as HTMLElement);
  expect(p.onSelect).not.toHaveBeenCalledWith("b");
});

it("shows no block card for the selected block (the block itself carries everything)", () => {
  const { container } = render(<ResourceScheme {...props({ selected: "c" })} />);
  expect(container.querySelector(".pfs-pop")).toBeNull();
  expect(container.querySelector('[data-pf="c"]')?.getAttribute("draggable")).toBe("true");
});

it("«Закрыть схему» стоит в строке инструментов и зовёт onClose; без onClose кнопки нет", () => {
  const onClose = vi.fn();
  const { rerender } = render(<ResourceScheme {...props({ onClose })} />);
  fireEvent.click(screen.getByRole("button", { name: "Закрыть схему" }));
  expect(onClose).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("button", { name: "Закрыть схему" })).toHaveAttribute("title", "Закрыть схему");
  rerender(<ResourceScheme {...props()} />);
  expect(screen.queryByRole("button", { name: "Закрыть схему" })).not.toBeInTheDocument();
});

it("PROD-06: у нового задания с набранным тиражом шапка — тираж, норма на штуку — без наладки", () => {
  // 500 шт: наладка 600 с + 1,5 мин × 500 = 45600 с; набрано 100: 600 + 90 × 100 = 9600 с (норма уже пересчитана withRun).
  const task = { id: "n1", project: "999К", item: "КБ1", quantity: 100, run: "500", techcard_id: "tc",
    operations: [{ id: "o1", position: 1, setup_seconds: "600" }] } as unknown as BoardTask;
  const one = [node("o1", 1, 0, [], { seconds: 9600, final: true })];
  const { container } = render(<ResourceScheme {...props({ kb: { task, isFuture: true }, nodes: one })} />);
  expect(screen.getByRole("heading").textContent).toContain("100 шт");
  expect(screen.getByRole("heading").textContent).not.toContain("500");
  expect(container.querySelector('[data-pf="o1"] .pfs-btime')?.textContent).toBe("1,5 мин");
});

it("PROD-04: блок раньше конца входа помечен «раньше входа ПФ N», вход без плана — тоже; строка схемы называет блок", () => {
  const slot = (from: string, to: string) => ({ operatorId: "p", operatorName: "Смирнова А.", start: at(from), finish: at(to), quantity: null });
  const early = [
    node("a", 1, 0, [], { state: "assigned", slots: [slot("17:00", "18:30")] }),
    node("b", 2, 1, ["a"], { slots: [slot("16:00", "16:30")], state: "assigned" }),
    node("c", 3, 0, [], { final: true }),
    node("d", 4, 1, ["c"], { slots: [slot("10:00", "11:00")], state: "assigned" }),
  ];
  const task = { ...kb.task, operations: early.map((item) => ({ id: item.key, position: item.position, inputs: item.inputs.map((input) => ({ operation_id: input, transfer_batch: null })) })) } as unknown as BoardTask;
  const { container } = render(<ResourceScheme {...props({ kb: { task, isFuture: false }, nodes: early })} />);
  const mark = container.querySelector('[data-pf="b"] .rs-early-mark');
  expect(mark?.textContent).toContain("раньше входа ПФ 1");
  expect(mark?.getAttribute("title")).toContain("ПФ 2 раньше входа: ПФ 1 будет готов 08.12 18:30");
  expect(container.querySelector('[data-pf="d"] .rs-early-mark')?.getAttribute("title")).toContain("Вход ПФ 3 ещё не назначен");
  expect(container.querySelector('[data-pf="a"] .rs-early-mark')).toBeNull();
  expect(container.querySelector(".rs-order")?.textContent).toContain("ПФ 2 раньше входа: ПФ 1 будет готов 08.12 18:30");
});

it("строка порядка при трёх и более заметках: первые две и «ещё N», все — в подсказке", () => {
  const slot = (from: string, to: string) => ({ operatorId: "p", operatorName: "Смирнова А.", start: at(from), finish: at(to), quantity: null });
  const many = [
    node("a", 1, 0, [], { state: "assigned", slots: [slot("17:00", "18:30")] }),
    node("b", 2, 1, ["a"], { slots: [slot("16:00", "16:30")], state: "assigned" }),
    node("c", 3, 1, ["a"], { slots: [slot("16:00", "16:30")], state: "assigned" }),
    node("d", 4, 1, ["a"], { slots: [slot("16:00", "16:30")], state: "assigned" }),
  ];
  const task = { ...kb.task, operations: many.map((item) => ({ id: item.key, position: item.position, inputs: item.inputs.map((input) => ({ operation_id: input, transfer_batch: null })) })) } as unknown as BoardTask;
  const { container } = render(<ResourceScheme {...props({ kb: { task, isFuture: false }, nodes: many })} />);
  const line = container.querySelector(".rs-order") as HTMLElement;
  expect(line.textContent).toContain("; ещё 1");
  expect(line.getAttribute("title")?.split("; ")).toHaveLength(3);
});

it("PROD-27: свободный ПФ достаётся с клавиатуры — заголовок блока в порядке Tab (нативная кнопка), Enter/пробел = щелчок", () => {
  const p = props();
  const { container } = render(<ResourceScheme {...p} />);
  const title = container.querySelector('[data-pf="c"] .pfs-btitle') as HTMLButtonElement;
  expect(title.tagName).toBe("BUTTON");
  expect(title.tabIndex).toBe(0);
  title.focus();
  expect(document.activeElement).toBe(title);
  fireEvent.click(title); // Enter и пробел на кнопке браузер превращает в click
  expect(p.onSelect).toHaveBeenCalledWith("c");
});
