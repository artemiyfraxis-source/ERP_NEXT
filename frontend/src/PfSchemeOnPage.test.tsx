import { act, fireEvent, render, screen } from "@testing-library/react";
// @ts-ignore — типы node в проекте не подключены, таблица стилей читается напрямую из src
import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Principal, ProjectTechcard } from "./api";
import { PF_REAL_10 } from "./pfSchemeFixtures";
import { EtkSheet } from "./ProjectEtk";

/* Боевая ошибка 28.12.2026: карточка проекта → «ТК» → «Схема ПФ», щелчок по «Схеме жгута» над схемой — вместо схемы
   красная плашка (React #185). Вкладка листа на странице не имеет своей высоты, её растягивает сама схема; схема мерила
   себя по ней и при дробной высоте раскрытой «Схемы жгута» теряла по 2 px на каждом проходе. jsdom не верстает, поэтому
   здесь маленькая модель раскладки: высоты блоков вкладки складываются, как в браузере, clientHeight — целый. */

const HARNESS_OPEN = 243.265625, HARNESS_CLOSED = 35, TOOLS = 49, FOOT = 29;
/** Высота вкладки в окне листа (своя, от содержимого не зависит); null — лист на странице. */
let framed: number | null = null;
let watchers: Array<() => void> = [];

const principal = { user: { id: "u", email: "t@example.test", name: "Технолог", department: "" }, roles: [], permissions: {} } as unknown as Principal;
const card = {
  id: "t", version: 1, project: "999К.5", item_index: "КБ7", product_name: "Жгут", revision: 1, status: "Выдана",
  document: {
    topology: {
      nodes: [{ id: "A", conn: "I-DS1071-SCB01X4", side: "A", depth: 0 }, { id: "B", conn: "PHR-4", side: "B", depth: 1 }],
      edges: [{ from: "A", to: "B", wires: ["НВ4 0,2 красный"], count: 4, length: 210 }],
    },
    operations: PF_REAL_10.operations.map((title, at) => ({ position: at + 1, code: `OP-${at + 1}`, type: "cutWire", title, card: { name: title, steps: [] } })),
    route: PF_REAL_10.route,
  },
} as unknown as ProjectTechcard;

/** Скрытая вкладка («Операции» открыты) размеров не имеет. */
const hidden = (node: HTMLElement) => Boolean(node.closest("[hidden]"));
/** Правила настоящего PfScheme.css, на которых стоит модель: высота по вкладке — только в окне листа, на странице — --pf-auto-h. */
const css = (readFileSync("src/PfScheme.css", "utf8") as string).replace(/\/\*[\s\S]*?\*\//g, "");
const rulesOf = (property: string) => [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter(([, , body]) => body.includes(property)).map(([, selector]) => selector.trim());
const px = (node: HTMLElement, name: string) => parseFloat(node.style.getPropertyValue(name)) || 0;
const canvasOf = (root: ParentNode) => root.querySelector<HTMLElement>(".pfs-canvas")!;
const harnessHeight = () => (document.querySelector<HTMLDetailsElement>(".etk-scheme-panel > .etk-schema")?.open ? HARNESS_OPEN : HARNESS_CLOSED);
const canvasTop = () => harnessHeight() + 1 + TOOLS;
/** Правила PfScheme.css: в окне листа — видимая часть или нужная схеме высота, на странице — высота самой схемы. */
const canvasHeight = () => {
  const node = document.querySelector<HTMLElement>(".pfs-canvas");
  if (!node) return 0;
  const avail = px(node, "--pf-avail-h");
  return avail ? Math.max(avail, px(node, "--pf-need-h")) : px(node, "--pf-auto-h") || 430;
};

beforeEach(() => {
  framed = null; watchers = [];
  window.localStorage.clear();
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify({ items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) { return this.classList.contains("pfs-canvas") && !hidden(this) ? 2250 : 0; });
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockImplementation(function (this: HTMLElement) {
    if (hidden(this)) return 0;
    if (this.classList.contains("pfs-canvas")) return Math.round(canvasHeight());
    if (this.classList.contains("etk-scheme-panel")) return framed ?? Math.round(canvasTop() + canvasHeight() + FOOT + 1);
    return 0;
  });
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockImplementation(function (this: HTMLElement) { return this.classList.contains("pfs-foot") && !hidden(this) ? FOOT : 0; });
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
    const top = this.classList.contains("pfs-canvas") ? canvasTop() : 0;
    return { x: 0, y: top, top, left: 0, right: 0, bottom: top, width: 0, height: 0, toJSON: () => ({}) } as DOMRect;
  });
  vi.stubGlobal("ResizeObserver", class {
    run: () => void;
    constructor(callback: () => void) { this.run = callback; watchers.push(callback); }
    observe() {}
    unobserve() {}
    disconnect() { watchers = watchers.filter((item) => item !== this.run); }
  });
});
afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); window.localStorage.clear(); });

const resized = () => act(() => { [...watchers].forEach((run) => run()); });
function toggleHarness() {
  const harness = document.querySelector<HTMLDetailsElement>(".etk-scheme-panel > .etk-schema")!;
  act(() => { harness.open = !harness.open; });
  fireEvent(harness, new Event("toggle"));
  resized();
}

describe("«Схема ПФ» with the harness scheme open", () => {
  it("the stylesheet lets the scheme take the tab's height in the sheet window only", () => {
    expect(rulesOf("var(--pf-need-h")).toEqual([".page-window .etk-scheme-panel > .pfs-scheme > .pfs-canvas"]);
    expect(rulesOf("var(--pf-auto-h")).toEqual([".pfs-canvas"]);
  });

  it("on the page (project card): opening «Схема жгута» neither breaks the scheme nor changes its height", () => {
    const log = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const { container } = render(<EtkSheet card={card} principal={principal} onChange={() => undefined} />);
    fireEvent.click(screen.getByRole("tab", { name: /^Схема ПФ/ }));
    resized();
    const before = canvasHeight();
    toggleHarness();
    expect(screen.queryByText(/Схема ПФ не нарисовалась/)).toBeNull();
    expect(container.querySelectorAll(".pfs-block")).toHaveLength(10);
    expect(canvasHeight()).toBe(before);
    toggleHarness();
    expect(canvasHeight()).toBe(before);
    // Окно схемы — по самой схеме: по вкладке, которую она растягивает, ничего не меряется.
    expect(px(canvasOf(container), "--pf-avail-h")).toBe(0);
    expect(log.mock.calls.filter(([text]) => String(text).includes("схема ПФ"))).toEqual([]);
  });

  it("in the sheet window the scheme still fits what is visible below the harness scheme", () => {
    framed = 900;
    const { container } = render(<div className="page-window"><EtkSheet card={card} principal={principal} onChange={() => undefined} compactHead /></div>);
    fireEvent.click(screen.getByRole("tab", { name: /^Схема ПФ/ }));
    resized();
    expect(px(canvasOf(container), "--pf-avail-h")).toBe(900 - HARNESS_CLOSED - 1 - TOOLS - FOOT - 2);
    toggleHarness();
    expect(px(canvasOf(container), "--pf-avail-h")).toBe(Math.floor(900 - HARNESS_OPEN - 1 - TOOLS - FOOT - 2));
    expect(screen.queryByText(/Схема ПФ не нарисовалась/)).toBeNull();
  });
});
