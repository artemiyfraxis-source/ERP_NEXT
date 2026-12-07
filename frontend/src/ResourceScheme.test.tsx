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
  expect(container.querySelectorAll(".rs-block")).toHaveLength(4);
  expect(container.querySelectorAll(".rs-arrow")).toHaveLength(4);
  expect(container.querySelector('[data-key="a"]')?.className).toContain("done");
  expect(container.querySelector('[data-key="a"]')?.textContent).toContain("Иванов · 08.12 09:00–11:00 · сделано");
  expect(container.querySelector('[data-key="b"]')?.className).toContain("progress");
  expect(container.querySelector('[data-key="c"]')?.textContent).toContain("не назначен");
});

it("shows a ghost proposal on a free block", () => {
  const ghost: GhostSlot = { key: "c", taskId: "t1", techcardId: null, position: 3, isNew: false, operatorId: "p2", operatorName: "Петров П.", start: at("10:00"), finish: at("12:00"), quantity: null };
  const { container } = render(<ResourceScheme {...props({ ghosts: [ghost] })} />);
  expect(container.querySelector('[data-key="c"]')?.className).toContain("ghost");
  expect(container.querySelector('[data-key="c"]')?.textContent).toContain("→ Петров 08.12");
});

it("selects a free block by click and Enter, clears it on Escape", () => {
  const p = props({ selected: "c" });
  const { container } = render(<ResourceScheme {...p} />);
  const free = container.querySelector('[data-key="d"]') as HTMLElement;
  fireEvent.click(free);
  expect(p.onSelect).toHaveBeenLastCalledWith("d");
  fireEvent.keyDown(container.querySelector('[data-key="c"]') as HTMLElement, { key: "Enter" });
  expect(p.onSelect).toHaveBeenLastCalledWith("c");
  fireEvent.keyDown(free, { key: "Escape" });
  expect(p.onSelect).toHaveBeenLastCalledWith(null);
  fireEvent.click(container.querySelector('[data-key="a"]') as HTMLElement);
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
  fireEvent.click(container.querySelector('[data-key="b"] .rs-show') as HTMLElement);
  expect(p.onShowOnGantt).toHaveBeenCalledWith("b");
  expect(container.querySelector('[data-key="b"]')?.getAttribute("draggable")).not.toBe("true");
  const free = container.querySelector('[data-key="c"]') as HTMLElement;
  expect(free.getAttribute("draggable")).toBe("true");
  fireEvent.dragStart(free);
  expect(p.onDragStart).toHaveBeenCalledWith("c", expect.anything());
  fireEvent.click(screen.getByRole("button", { name: "Автораспределить КБ" }));
  expect(p.onAutoplan).toHaveBeenCalled();
});

it("read-only mode hides autoplan and has no drag", () => {
  const { container } = render(<ResourceScheme {...props({ canEdit: false })} />);
  expect(screen.queryByRole("button", { name: "Автораспределить КБ" })).toBeNull();
  expect(container.querySelector('[data-key="c"]')?.getAttribute("draggable")).not.toBe("true");
});

it("empty states", () => {
  const { rerender } = render(<ResourceScheme {...props({ kb: null, nodes: [] })} />);
  expect(screen.getByText("Выберите КБ справа")).toBeTruthy();
  rerender(<ResourceScheme {...props({ nodes: [] })} />);
  expect(screen.getByText("Нет ЭТК — схему не построить")).toBeTruthy();
});
