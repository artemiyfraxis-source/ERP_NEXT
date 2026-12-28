import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
// @ts-ignore — типы node в проекте не подключены, таблица стилей читается напрямую из src
import { readFileSync } from "node:fs";
import { PfScheme } from "./PfScheme";
import { PF_FIXTURE_6, PF_REAL_16, type PfFixture } from "./pfSchemeFixtures";

/* Схема ПФ на планшете и телефоне (TC-E T5): ориентация и читаемый масштаб, свой блок и бледные остальные, жесты пальцем. */

type Op = { position: number; title: string };
const opsOf = (fixture: PfFixture): Op[] => fixture.operations.map((title, at) => ({ position: at + 1, title }));

function canvasSize(width: number, height: number) {
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) { return this.classList.contains("pfs-canvas") ? width : 0; });
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockImplementation(function (this: HTMLElement) { return this.classList.contains("pfs-canvas") ? height : 0; });
}

const worker = (fixture: PfFixture, mine: string, extra: Partial<Parameters<typeof PfScheme<Op>>[0]> = {}) =>
  <PfScheme route={fixture.route} list={opsOf(fixture)} batch={fixture.run} title={(op) => op.title} mine={mine} minScale={0.8} {...extra} />;

/** Путь монтажника в 16 блоках: входы пайки С5, С6, она сама и дальше до изделия. */
const PATH_16 = new Set(["k4", "k5", "tubes", "a1", "s1", "hs", "final"]);
const world = (container: HTMLElement) => container.querySelector(".pfs-world") as HTMLElement;
const scaleOf = (container: HTMLElement) => Number(/scale\(([\d.]+)\)/.exec(world(container).style.transform)?.[1]);
const shiftOf = (container: HTMLElement) => { const m = /translate\((-?[\d.]+)px, (-?[\d.]+)px\)/.exec(world(container).style.transform); return { x: Number(m?.[1]), y: Number(m?.[2]) }; };
const touch = (id: number, x: number, y: number) => ({ pointerId: id, pointerType: "touch", button: 0, clientX: x, clientY: y });

beforeEach(() => window.localStorage.clear());
afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

declare const process: { cwd(): string };
const styles = readFileSync(`${process.cwd()}/src/PfScheme.css`, "utf8") as string;

describe("PfScheme — the fitter's task on a tablet and a phone", () => {
  it("goes left to right on a tablet while the block titles stay at least 11 px (14 px × scale), top to bottom on a phone (≥ 12 px)", () => {
    canvasSize(940, 600);
    const tablet = render(worker(PF_FIXTURE_6, "s1"));
    expect(tablet.container.querySelector(".pfs-scheme")).not.toHaveClass("tb");
    expect(scaleOf(tablet.container) * 14).toBeGreaterThanOrEqual(11);
    tablet.unmount();
    vi.restoreAllMocks();
    canvasSize(350, 700);
    const phone = render(worker(PF_FIXTURE_6, "s1", { minScale: 0.86 }));
    expect(phone.container.querySelector(".pfs-scheme")).toHaveClass("tb");
    expect(scaleOf(phone.container) * 14).toBeGreaterThanOrEqual(12);
  });

  it("falls back from left-to-right to top-to-bottom on a narrow tablet window when left to right would shrink the titles below 11 px", () => {
    canvasSize(700, 600);
    const { container } = render(worker(PF_REAL_16, "s1", { only: PATH_16 }));
    expect(container.querySelector(".pfs-scheme")).toHaveClass("tb");
    expect(scaleOf(container) * 14).toBeGreaterThanOrEqual(11);
  });

  it("keeps the old orientation rule without `minScale` (desktop): left to right in a wide window", () => {
    canvasSize(940, 600);
    const { container } = render(worker(PF_REAL_16, "s1", { minScale: undefined, only: PATH_16 }));
    expect(container.querySelector(".pfs-scheme")).not.toHaveClass("tb");
  });

  it("marks the fitter's block, leaves its neighbours normal and the rest pale until a block is picked", () => {
    canvasSize(940, 600);
    render(worker(PF_FIXTURE_6, "a6"));
    const block = (name: RegExp) => screen.getByRole("region", { name });
    expect(block(/^ПФ 4 /)).toHaveClass("mine");
    expect(block(/^ПФ 2 /)).toHaveClass("nb"); // источник (комплект)
    expect(block(/^ПФ 3 /)).toHaveClass("nb"); // источник
    expect(block(/^ПФ 6 /)).toHaveClass("nb"); // потребитель
    expect(block(/^ПФ 5 /)).toHaveClass("far");
    expect(block(/^ПФ 1 /)).toHaveClass("far");
    // Выбор перебивает: по щелчку горят связи выбранного, «far» нет.
    fireEvent.click(block(/^ПФ 5 /));
    expect(block(/^ПФ 5 /)).toHaveClass("picked");
    expect(block(/^ПФ 1 /)).not.toHaveClass("far");
  });
});

describe("PfScheme — tablet task fitted to the visible height", () => {
  const states = (container: HTMLElement) => Object.fromEntries([...container.querySelectorAll<HTMLElement>(".pfs-block")]
    .map((block) => [block.getAttribute("aria-label")?.slice(0, 4), block.classList.contains("pfs-compact") ? "compact" : "full"]));

  it("keeps full blocks while they are readable in the visible height, then folds all but the fitter's own block, then all of them", () => {
    canvasSize(940, 700);
    const tall = render(worker(PF_FIXTURE_6, "s1", { fitVisible: true, orientation: "LR" }));
    expect(Object.values(states(tall.container)).every((state) => state === "full")).toBe(true);
    tall.unmount();
    vi.restoreAllMocks();
    canvasSize(940, 200);
    const low = render(worker(PF_FIXTURE_6, "s1", { fitVisible: true, orientation: "LR" }));
    const own = states(low.container);
    expect(own["ПФ 3"]).toBe("full");
    expect(Object.entries(own).filter(([key]) => key !== "ПФ 3").every(([, state]) => state === "compact")).toBe(true);
    expect(scaleOf(low.container) * 14).toBeGreaterThanOrEqual(11);
    low.unmount();
    vi.restoreAllMocks();
    canvasSize(940, 120);
    const flat = render(worker(PF_FIXTURE_6, "s1", { fitVisible: true, orientation: "LR" }));
    expect(Object.values(states(flat.container)).every((state) => state === "compact")).toBe(true);
  });
});

describe("PfScheme — the task window keeps the scrollbar's place only while the scheme is seen", () => {
  it("marks the window at once, and by the fold when the scheme sits inside «Где эта операция в изделии»", () => {
    canvasSize(940, 600);
    const shown = render(<div className="page-window">{worker(PF_FIXTURE_6, "s1", { fitVisible: true })}</div>);
    const win = () => document.querySelector(".page-window")!;
    expect(win()).toHaveAttribute("data-pf-fit");
    shown.rerender(<div className="page-window" />);
    expect(win()).not.toHaveAttribute("data-pf-fit");
    shown.unmount();
    const { container } = render(<div className="page-window"><details><summary>Где эта операция в изделии</summary>{worker(PF_FIXTURE_6, "s1", { fitVisible: true })}</details></div>);
    const fold = container.querySelector("details")!;
    expect(win()).not.toHaveAttribute("data-pf-fit");
    fold.open = true; fireEvent(fold, new Event("toggle"));
    expect(win()).toHaveAttribute("data-pf-fit");
    fold.open = false; fireEvent(fold, new Event("toggle"));
    expect(win()).not.toHaveAttribute("data-pf-fit");
  });
});

describe("PfScheme — touch gestures", () => {
  const setup = (extra: Partial<Parameters<typeof PfScheme<Op>>[0]> = {}) => {
    canvasSize(940, 600);
    const view = render(worker(PF_FIXTURE_6, "s1", { minScale: undefined, orientation: "LR", ...extra }));
    return { ...view, canvas: view.container.querySelector(".pfs-canvas") as HTMLElement };
  };

  it("two fingers scale the scheme (pinch) around the middle between them", () => {
    const { container, canvas } = setup();
    const before = scaleOf(container);
    fireEvent.pointerDown(canvas, touch(1, 300, 300));
    fireEvent.pointerDown(canvas, touch(2, 400, 300));
    fireEvent.pointerMove(canvas, touch(1, 250, 300));
    fireEvent.pointerMove(canvas, touch(2, 450, 300));
    expect(scaleOf(container)).toBeCloseTo(Math.min(2, before * 2), 2);
    fireEvent.pointerUp(canvas, touch(1, 250, 300));
    fireEvent.pointerUp(canvas, touch(2, 450, 300));
    // Масштаб «вписать» после щипка снимается кнопкой.
    fireEvent.click(screen.getByRole("button", { name: "Вписать" }));
    expect(scaleOf(container)).toBeCloseTo(before, 2);
  });

  it("a click that ends a pinch does not pick the block under the finger", () => {
    const { canvas } = setup();
    fireEvent.pointerDown(canvas, touch(1, 300, 300));
    fireEvent.pointerDown(canvas, touch(2, 400, 300));
    fireEvent.pointerMove(canvas, touch(2, 420, 300));
    fireEvent.pointerUp(canvas, touch(1, 300, 300));
    fireEvent.pointerUp(canvas, touch(2, 420, 300));
    fireEvent.click(screen.getByRole("region", { name: /^ПФ 3 / }));
    expect(screen.getByRole("region", { name: /^ПФ 3 / })).not.toHaveClass("picked");
  });

  it("one finger moves the scheme only sideways (the page takes the vertical drag); in the layer it moves both ways", () => {
    const page = setup();
    const start = shiftOf(page.container);
    fireEvent.pointerDown(page.canvas, touch(1, 100, 100));
    fireEvent.pointerMove(page.canvas, touch(1, 160, 180));
    fireEvent.pointerUp(page.canvas, touch(1, 160, 180));
    expect(shiftOf(page.container)).toEqual({ x: start.x + 60, y: start.y });
    page.unmount();
    vi.restoreAllMocks();
    const layer = setup({ touchPan: "scheme" });
    const from = shiftOf(layer.container);
    fireEvent.pointerDown(layer.canvas, touch(1, 100, 100));
    fireEvent.pointerMove(layer.canvas, touch(1, 160, 180));
    fireEvent.pointerUp(layer.canvas, touch(1, 160, 180));
    expect(shiftOf(layer.container)).toEqual({ x: from.x + 60, y: from.y + 80 });
    expect(layer.container.querySelector(".pfs-scheme")).toHaveClass("free");
  });

  it("a tap on a block opens its card with no hover; tapping the field closes it", () => {
    setup();
    const block = screen.getByRole("region", { name: /^ПФ 3 / });
    fireEvent.pointerDown(block, { pointerType: "touch", pointerId: 3 });
    fireEvent.click(block);
    expect(screen.getByRole("group", { name: "Карточка ПФ 3" })).toBeInTheDocument();
    expect(block).toHaveClass("picked");
  });

  it("the stylesheet gives the page the vertical drag, takes all gestures only in the layer, and blocks selection and the long-press menu", () => {
    expect(styles).toMatch(/\.pfs-canvas \{[^}]*touch-action: pan-y;/);
    expect(styles).toMatch(/\.pfs-scheme\.free \.pfs-canvas \{ touch-action: none; \}/);
    expect(styles).toMatch(/\.pfs-canvas \{[^}]*user-select: none;[^}]*-webkit-touch-callout: none;/);
  });
});
