import { act, fireEvent, render, screen } from "@testing-library/react";
// @ts-ignore — типы node в проекте не подключены, таблица стилей читается напрямую из src
import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Principal, ProjectTechcard } from "./api";
import { PfScheme, pfZoomStorageKey } from "./PfScheme";
import { PF_FIXTURE_6, PF_REAL_10, PF_REAL_16, type PfFixture } from "./pfSchemeFixtures";
import { EtkSheet } from "./ProjectEtk";

/* Боевая ошибка 28.12.2026: карточка проекта → «ТК» → «Схема ПФ», щелчок по «Схеме жгута» над схемой — вместо схемы
   красная плашка (React #185). Вкладка листа на странице не имеет своей высоты, её растягивает сама схема; схема мерила
   себя по ней и при дробной высоте раскрытой «Схемы жгута» теряла по 2 px на каждом проходе. jsdom не верстает, поэтому
   здесь маленькая модель раскладки: высоты блоков вкладки складываются, как в браузере, clientHeight — целый. */

const HARNESS_OPEN = 243.265625, HARNESS_CLOSED = 35, TOOLS = 49;
/** Строка легенды: у полных блоков обозначений больше, чем у свёрнутых, — на узком окне строк тоже больше. */
let footHigh: () => number = () => 29;
/** Высота вкладки в окне листа (своя, от содержимого не зависит); null — лист на странице. */
let framed: number | null = null;
/** Ширина окна схемы, px, и высота блоков «с экрана» (null — не мерить). */
let wide = 2250;
let blockHigh: ((block: HTMLElement) => number) | null = null;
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
  framed = null; watchers = []; wide = 2250; blockHigh = null; footHigh = () => 29;
  window.localStorage.clear();
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify({ items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) { return this.classList.contains("pfs-canvas") && !hidden(this) ? wide : 0; });
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockImplementation(function (this: HTMLElement) {
    if (hidden(this)) return 0;
    if (this.classList.contains("pfs-canvas")) return Math.round(canvasHeight());
    if (this.classList.contains("etk-scheme-panel")) return framed ?? Math.round(canvasTop() + canvasHeight() + footHigh() + 1);
    return 0;
  });
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockImplementation(function (this: HTMLElement) {
    if (hidden(this)) return 0;
    return this.classList.contains("pfs-foot") ? footHigh() : this.dataset.pf && blockHigh ? blockHigh(this) : 0;
  });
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
    expect(px(canvasOf(container), "--pf-avail-h")).toBe(900 - HARNESS_CLOSED - 1 - TOOLS - footHigh() - 2);
    toggleHarness();
    expect(px(canvasOf(container), "--pf-avail-h")).toBe(Math.floor(900 - HARNESS_OPEN - 1 - TOOLS - footHigh() - 2));
    expect(screen.queryByText(/Схема ПФ не нарисовалась/)).toBeNull();
  });
});

describe("«Эскизы» — the sketch in every block", () => {
  const PICTURE = '<svg viewBox="0 0 700 218"></svg>';
  const choose = vi.fn();
  /** Низкий рисунок: блок с эскизом почти не выше блока без него. */
  const LOW_PICTURE = '<svg viewBox="0 0 700 60"></svg>';
  type Extra = { choice?: boolean | null; zoomKey?: string; picture?: string };
  const sheet = (fixture: PfFixture, { choice = null, zoomKey, picture = PICTURE }: Extra = {}) => <div className="etk-scheme-panel">
    <details className="etk-schema"><summary>Схема жгута</summary></details>
    <PfScheme route={fixture.route} list={fixture.operations.map((title, at) => ({ position: at + 1, title }))} batch={fixture.run} title={(op) => op.title}
      onPick={() => undefined} art={() => ({ main: { svg: picture }, layers: "" })} sketches={{ choice, choose }} zoomKey={zoomKey} />
  </div>;
  const high = (value: number) => vi.stubGlobal("innerHeight", value);
  const pictures = () => document.querySelectorAll(".pfs-bart").length;
  const scale = () => Number(document.querySelector(".pfs-zoom-now")!.textContent!.replace(/\D/g, "")) / 100;
  const worldHigh = () => parseFloat(document.querySelector<HTMLElement>(".pfs-world")!.style.height);
  const worldWide = () => parseFloat(document.querySelector<HTMLElement>(".pfs-world")!.style.width);
  /** Блоки на экране выше оценки — как с длинными названиями; с эскизом ещё выше. */
  const tallBlocks = () => { blockHigh = (block) => (block.classList.contains("pfs-compact") ? 32 : 60 + block.querySelectorAll(".pfs-bops li").length * 21 + (block.querySelector(".pfs-bart") ? 105 : 0)); };
  afterEach(() => choose.mockReset());

  it("on by itself where the whole scheme with sketches still reads on the screen (2560 wide, 10 and 16 ПФ), off on a laptop", () => {
    high(1300);
    const first = render(sheet(PF_REAL_10));
    expect(screen.getByRole("switch", { name: "Эскизы" })).toBeChecked();
    expect(pictures()).toBe(10);
    first.unmount();
    const second = render(sheet(PF_REAL_16));
    expect(pictures()).toBe(16);
    second.unmount();
    high(768); wide = 1056;
    render(sheet(PF_REAL_16));
    expect(screen.getByRole("switch", { name: "Эскизы" })).not.toBeChecked();
    expect(pictures()).toBe(0);
  });

  it("the person's choice wins; blocks with sketches never fold and «Вписать» shows the whole scheme on the page and in the window", () => {
    high(768); wide = 1056; tallBlocks();
    const { container, unmount } = render(sheet(PF_REAL_16, { choice: true }));
    expect(pictures()).toBe(16);
    expect(container.querySelectorAll(".pfs-compact")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Вписать" }));
    expect(worldWide() * scale()).toBeLessThanOrEqual(wide + 6);
    expect(worldHigh() * scale()).toBeLessThanOrEqual(canvasHeight() + 6);
    fireEvent.click(screen.getByRole("switch", { name: "Эскизы" }));
    expect(choose).toHaveBeenCalledWith(false);
    unmount();

    // Окно листа: широкий экран и ноутбук 1366×768.
    [[700, 2400], [500, 1272]].forEach(([frame, width]) => {
      framed = frame; wide = width;
      const view = render(<div className="page-window">{sheet(PF_REAL_16, { choice: true })}</div>);
      resized();
      expect(pictures()).toBe(16);
      expect(worldWide() * scale()).toBeLessThanOrEqual(wide + 6);
      expect(px(canvasOf(document), "--pf-need-h")).toBeLessThanOrEqual(px(canvasOf(document), "--pf-avail-h") + 1);
      view.unmount();
    });
  });

  it("measuring converges with the sketches on: opening the harness scheme changes nothing on the page and re-fits in the window", () => {
    high(1300); tallBlocks();
    const { unmount } = render(sheet(PF_REAL_16));
    resized();
    const before = canvasHeight();
    expect(pictures()).toBe(16);
    toggleHarness();
    toggleHarness();
    toggleHarness();
    expect(canvasHeight()).toBe(before);
    expect(pictures()).toBe(16);
    // Полоса прокрутки страницы забрала 17 px — эскизы не мигают.
    wide -= 17; resized();
    expect(pictures()).toBe(16);
    unmount();

    framed = 1100; wide = 2400;
    render(<div className="page-window">{sheet(PF_REAL_16, { choice: true })}</div>);
    resized();
    const closed = px(canvasOf(document), "--pf-avail-h");
    toggleHarness();
    expect(closed - px(canvasOf(document), "--pf-avail-h")).toBeGreaterThan(200);
    expect(pictures()).toBe(16);
  });

  it("a legend taller for full blocks than for folded ones does not swing the window: full, folded and automatic sketches converge at every height", () => {
    // Полные блоки — легенда в три строки, свёрнутые — в две; операция на касании 36 px и выше оценки. До 28.12 — React #185
    // на высотах 392–399 (полные ↔ свёрнутые) и 429–434 (эскизы сами ↔ свёрнутые).
    wide = 1272;
    let row = 36;
    footHigh = () => (document.querySelector(".pfs-compact") ? 49 : 69);
    blockHigh = (block) => (block.classList.contains("pfs-compact") ? 32 : 40 + block.querySelectorAll(".pfs-bops li").length * row + (block.querySelector(".pfs-bart") ? 34 : 0));
    const log = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const seen = new Set<string>();
    ([[36, 386, 404, false], [36, 430, 432, false], [52, 424, 440, null], [52, 520, 522, null]] as const).forEach(([high, from, to, choice]) => {
      row = high;
      for (framed = from; framed <= to; framed += 1) {
        const view = render(<div className="page-window">{sheet(PF_FIXTURE_6, { choice, picture: LOW_PICTURE })}</div>);
        resized();
        seen.add(document.querySelector(".pfs-compact") ? "folded" : pictures() ? "sketches" : "full");
        view.unmount();
      }
    });
    expect([...seen].sort()).toEqual(["folded", "full", "sketches"]);
    expect(log).not.toHaveBeenCalled();
  });

  it("the largest legend counts only for this window width", () => {
    let legend = 69;
    footHigh = () => legend;
    framed = 700; wide = 1272;
    const { rerender } = render(<div className="page-window">{sheet(PF_REAL_10, { choice: false })}</div>);
    resized();
    const avail = () => px(canvasOf(document), "--pf-avail-h");
    const tall = avail();
    legend = 29;
    rerender(<div className="page-window">{sheet(PF_REAL_10, { choice: false })}</div>);
    expect(avail()).toBe(tall);
    vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockImplementation(() => 1500);
    rerender(<div className="page-window">{sheet(PF_REAL_10, { choice: false })}</div>);
    expect(avail()).toBe(tall + 40);
  });

  it("sketches chosen by the person but too small to read: one press by the switch turns them off; «Мельче» never makes the scheme bigger", () => {
    framed = 500; wide = 1272;
    render(<div className="page-window">{sheet(PF_REAL_16, { choice: true })}</div>);
    resized();
    const fitted = scale();
    expect(fitted).toBeLessThan(0.3);
    expect(screen.getByRole("button", { name: "Схема мельче" })).toBeDisabled();
    fireEvent.wheel(canvasOf(document), { deltaY: 200 });
    expect(scale()).toBeLessThanOrEqual(fitted);
    fireEvent.click(screen.getByRole("button", { name: "Схема крупнее" }));
    expect(scale()).toBeGreaterThan(fitted);
    expect(screen.getByRole("button", { name: "Эскизы мелкие — выключить" })).not.toHaveClass("off");
    fireEvent.click(screen.getByRole("button", { name: "Эскизы мелкие — выключить" }));
    expect(choose).toHaveBeenCalledWith(false);
  });

  it("the line is not shown while the sketches read, but keeps its place: appearing, it would wrap the tools and change the scale", () => {
    high(1300);
    const { rerender } = render(sheet(PF_REAL_10, { choice: true }));
    expect(screen.getByText("Эскизы мелкие — выключить")).toHaveClass("off");
    expect(rulesOf("visibility: hidden")).toContain(".pfs-tiny.off");
    // Включились сами — выключать нечего.
    rerender(sheet(PF_REAL_10, { choice: null }));
    expect(screen.queryByText("Эскизы мелкие — выключить")).toBeNull();
  });

  it("outside the ТК sheet a remembered large zoom stays as it was left", () => {
    window.localStorage.setItem(pfZoomStorageKey("c"), "1.9");
    render(<PfScheme route={PF_REAL_10.route} list={PF_REAL_10.operations.map((title, at) => ({ position: at + 1, title }))} batch={1} title={(op) => op.title} zoomKey="c" />);
    resized();
    expect(scale()).toBe(1.9);
  });

  it("the block's card does not repeat the sketch already on the block; without sketches on the blocks it is open at once", () => {
    high(1300);
    const { rerender } = render(sheet(PF_REAL_10, { choice: true }));
    fireEvent.click(screen.getByRole("region", { name: /^ПФ 1 · / }));
    expect(document.querySelector(".pfs-pop .pfs-art")).toBeNull();
    expect(screen.getByRole("button", { name: "Эскиз" })).toBeInTheDocument();
    rerender(sheet(PF_REAL_10, { choice: false }));
    expect(document.querySelector(".pfs-pop .pfs-art")).not.toBeNull();
  });

  it("after zooming in on the page one finger moves the scheme up and down too", () => {
    high(1300);
    const { container } = render(sheet(PF_REAL_10, { choice: false }));
    resized();
    expect(container.querySelector(".pfs-scheme")).not.toHaveClass("free");
    for (let step = 0; step < 6; step += 1) fireEvent.click(screen.getByRole("button", { name: "Схема крупнее" }));
    expect(container.querySelector(".pfs-scheme")).toHaveClass("free");
  });

  it("a remembered zoom that would cut the edges opens as the whole scheme", () => {
    high(1300);
    window.localStorage.setItem(pfZoomStorageKey("c"), "1.9");
    render(sheet(PF_REAL_10, { choice: false, zoomKey: "c" }));
    resized();
    expect(scale()).toBeLessThanOrEqual(1);
  });

  it("the choice is remembered for the person and survives a reopened sheet", () => {
    const withPictures = { ...card, document: { ...card.document, operations: PF_REAL_10.operations.map((title, at) => ({ position: at + 1, code: `OP-${at + 1}`, type: "cutWire", title,
      fields: { wires: [{ art: "НВ4 0,2 красный", qty: 1, length: 210 }] }, card: { name: title, steps: [] } })) } } as unknown as ProjectTechcard;
    high(1300);
    const open = () => { const view = render(<EtkSheet card={withPictures} principal={principal} onChange={() => undefined} />); fireEvent.click(screen.getByRole("tab", { name: /^Схема ПФ/ })); resized(); return view; };
    const { unmount } = open();
    expect(screen.getByRole("switch", { name: "Эскизы" })).toBeChecked();
    fireEvent.click(screen.getByRole("switch", { name: "Эскизы" }));
    expect(pictures()).toBe(0);
    unmount();
    open();
    expect(screen.getByRole("switch", { name: "Эскизы" })).not.toBeChecked();
    expect(window.localStorage.getItem("etk-fold:u:pf-sketches")).toBe("0");
    // Вкладка карточки и окно листа над ней — один выбор сразу, без переоткрытия.
    const over = render(<EtkSheet card={withPictures} principal={principal} onChange={() => undefined} />);
    fireEvent.click(over.getAllByRole("tab", { name: /^Схема ПФ/ })[1]); resized();
    const [under, above] = screen.getAllByRole("switch", { name: "Эскизы" });
    fireEvent.click(above);
    expect(above).toBeChecked();
    expect(under).toBeChecked();
  });
});
