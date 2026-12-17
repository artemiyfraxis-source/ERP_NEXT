import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import type { BoardTask } from "./api";
import type { GhostSlot, KbRef, PfCandidate, PfNode } from "./resourceBoardTypes";
import { ResourceScheme, type ResourceSchemeProps } from "./ResourceScheme";

const kb: KbRef = { task: { id: "t1", project: "708К", item: "КБ1", quantity: 10, run: "12" } as unknown as BoardTask, isFuture: false };
const at = (hhmm: string) => new Date(`2026-12-08T${hhmm}:00`).getTime();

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
  // 7200 с на 12 шт = 10 мин на изделие; 2 ч на задание — в статусной строке.
  expect(container.querySelector('[data-pf="c"] .pfs-btime')?.textContent).toBe("10 мин");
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
