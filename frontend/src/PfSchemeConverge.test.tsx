import { act, render } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import type { EtkRoute } from "./api";
// @ts-ignore — типы node в проекте не подключены, таблица стилей читается напрямую из src
import { readFileSync } from "node:fs";
import { PfScheme } from "./PfScheme";

/* Замер → вид → замер сходится всегда. 28.12.2026 одна и та же ошибка (React #185, вместо схемы красная плашка) нашлась
   трижды: высоту схемы меняла вкладка, растянутая самой схемой; легенда полных блоков выше легенды свёрнутых; строка
   «Эскизы мелкие», которая появлялась от масштаба. Правило: ничто вне окна схемы не меняет свою высоту от того, что схема
   показывает. Здесь — сетка высот, ширин, мест, эскизов и карточек на модели раскладки: высоты строки инструментов и легенды
   считаются из того, что сейчас в разметке, как их сложил бы браузер (jsdom не верстает). */

declare const process: { env: Record<string, string | undefined> };
/** Полная сетка (шаг 1 px, несколько минут): PF_GRID=full npx vitest run src/PfSchemeConverge.test.tsx. Обычный прогон — каждая
 *  тридцатая высота, у разных карточек и режимов со сдвигом, и узкие места ниже — каждая высота. */
const FULL = process.env.PF_GRID === "full", STEP = FULL ? 1 : 30;

/** page — вкладка карточки проекта, window — окно листа, task — задание монтажника; short — оно же, когда содержимое ниже
 *  окна; fold — ещё и в блоке «Где эта операция в изделии», который перед каждой высотой закрывают и раскрывают. */
type Host = "page" | "window" | "task" | "short" | "fold";
const isTask = () => host === "task" || host === "short" || host === "fold";
type Sketches = "off" | "on" | "auto";

const css = (readFileSync("src/PfScheme.css", "utf8") as string).replace(/\/\*[\s\S]*?\*\//g, "");
const ZOOM_NOW = Number(/\.pfs-zoom-now \{[^}]*width: (\d+)px/.exec(css)?.[1] ?? 0);

let host: Host = "window", high = 600, wide = 1272;
/** Стрелки без подписей: легенда у полных и свёрнутых блоков одна. */
let plain = false;
let watchers: Array<() => void> = [];
/** Высоту по вкладке окно схемы берёт только в окне листа; на странице — свою (--pf-auto-h). */
const WINDOW_ONLY = /\.page-window \.etk-scheme-panel > \.pfs-scheme > \.pfs-canvas \{[^}]*--pf-avail-h/.test(css);
/** Полоса прокрутки, px, и занято ли её место всегда (scrollbar-gutter): тогда ширина от высоты схемы не зависит. */
const BAR = 17;
const guttered = [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter(([, , body]) => body.includes("scrollbar-gutter: stable")).map(([, selector]) => selector).join();
/** Разные высоты окна схемы, которые она перебрала после одной перемены размера. */
let passes: string[] = [];
/** Сколько точек сетки пройдено — чтобы пустой прогон не был зелёным. */
let points = 0;

/** Замер модели до следующей перемены разметки один и тот же — иначе каждое чтение высоты складывало бы всю вкладку заново. */
let changes: MutationObserver | null = null;
const measured = new Map<string, number>();
function once(key: string, count: () => number): number {
  if (changes?.takeRecords().length) measured.clear();
  let value = measured.get(key);
  if (value === undefined) { value = count(); measured.set(key, value); }
  return value;
}

/** Строк во flex-wrap: сколько рядов займут элементы такой ширины. */
function rows(widths: number[], room: number, gap: number): number {
  let count = 1, used = 0;
  widths.forEach((width) => { if (used > 0 && used + gap + width > room) { count += 1; used = width; } else used += (used > 0 ? gap : 0) + width; });
  return count;
}
const textWidth = (node: Element, size: number) => (node.textContent ?? "").trim().length * size;
function toolsHigh(tools: Element, room = inner()): number {
  const widths = [...tools.children].flatMap((child) => {
    if (child.classList.contains("pfs-sp")) return [];
    if (child.classList.contains("pfs-zoom")) return [128 + Math.max(ZOOM_NOW, 16 + (child.querySelector(".pfs-zoom-now")?.textContent?.length ?? 0) * 8.4)];
    if (child.classList.contains("pfs-actions")) return [112];
    return [textWidth(child, 6.6) + (child.classList.contains("pfs-switch") ? 26 : 0)];
  });
  const lines = rows(widths, room - 24, 12);
  return 19 + lines * 30 + (lines - 1) * 8;
}
function footHigh(foot: Element | null, width = inner()): number {
  if (!foot) return 0;
  const legend = [...(foot.querySelector(".pfs-legend")?.children ?? [])].map((span) => textWidth(span, 6) + (span.querySelector("i") ? 26 : 0));
  const hint = foot.querySelector(".pfs-hint"), room = width - 24;
  const own = legend.reduce((sum, width) => sum + width + 16, -16), side = hint ? textWidth(hint, 6) : 0;
  const lines = rows(legend, room, 16);
  return 13 + (hint && (lines > 1 || own + 16 + side > room) ? lines + 1 : lines) * 16;
}
const blockHigh = (block: Element) => (block.classList.contains("pfs-compact") ? 32
  : 38 + ((block.querySelector(".pfs-bname")?.textContent?.length ?? 0) > 17 ? 18 : 0) + (block.querySelector(".pfs-bsub") ? 18 : 0)
    + block.querySelectorAll(".pfs-bops li").length * (isTask() ? 36 : 21) + (block.querySelector(".pfs-bart") ? 86 : 0));

const px = (node: HTMLElement | null, name: string) => parseFloat(node?.style.getPropertyValue(name) ?? "") || 0;
const canvasNow = () => document.querySelector<HTMLElement>(".pfs-canvas");
function canvasHigh(): number {
  const node = canvasNow(), avail = px(node, "--pf-avail-h");
  if (host === "window" || (host === "page" && !WINDOW_ONLY)) return Math.max(avail || 430, px(node, "--pf-need-h"));
  if (isTask()) return avail || 300;
  return px(node, "--pf-auto-h") || 420;
}
/** Высота над схемой с долей меньше половины пикселя — как у раскрытой «Схемы жгута» (243,27): на ней сходилось не всё. */
const ABOVE = 35.27;
const canvasTop = (width = inner()) => once(`top ${width}`, () => ABOVE + 1 + toolsHigh(document.querySelector(".pfs-tools")!, width));
const below = () => (host === "task" ? 400 : host === "page" || host === "window" ? 0 : 20) + (isTask() ? 96 : 1);
const folded = () => document.querySelector<HTMLDetailsElement>("details")?.open === false;
const contentHigh = (width: number) => folded() ? 200 : canvasTop(width) + canvasHigh() + footHigh(document.querySelector(".pfs-foot"), width) + below();
/** Ширина схемы: содержимое выше рамки — полоса прокрутки отнимает своё (на странице — у страницы, над листом ещё шапка карточки). */
function inner(): number {
  return once(`inner ${host} ${high} ${wide}`, innerNow);
}
function innerNow(): number {
  if (!document.querySelector(".pfs-tools")) return wide;
  if (host === "window" && guttered.includes(".etk-scheme-panel")) return wide - BAR;
  if (guttered.includes("[data-pf-fit]") && document.querySelector(".page-window[data-pf-fit]")) return wide - BAR;
  return contentHigh(wide) + (host === "page" ? 240 : 0) > high + 0.5 ? wide - BAR : wide;
}

// React в сборке для разработки снимает стек вызова на каждый элемент — в сетке из десятков тысяч перерисовок это почти всё время.
const stackLimit = (Error as unknown as { stackTraceLimit: number }).stackTraceLimit;
beforeAll(() => { Object.defineProperty(Error, "stackTraceLimit", { configurable: true, get: () => 0, set: () => undefined }); });
afterAll(() => { Object.defineProperty(Error, "stackTraceLimit", { configurable: true, writable: true, value: stackLimit }); });

beforeEach(() => {
  watchers = []; measured.clear(); plain = false;
  changes = new MutationObserver(() => measured.clear());
  changes.observe(document.body, { subtree: true, childList: true, attributes: true, characterData: true });
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) { return this.classList.contains("pfs-canvas") ? inner() : 0; });
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockImplementation(function (this: HTMLElement) { return this.dataset.pf ? parseFloat(this.style.width) : wide; });
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockImplementation(function (this: HTMLElement) {
    if (this.classList.contains("pfs-canvas")) return Math.round(canvasHigh());
    const frame = this.classList.contains("page-window") || this.classList.contains("etk-scheme-panel");
    if (!frame) return 0;
    // Окно задания с коротким содержимым — по содержимому, не выше предела; вкладка на странице — по содержимому.
    if (host === "short" || host === "fold") return Math.min(high, Math.round(contentHigh(inner())));
    return host === "page" ? Math.round(contentHigh(inner())) : high;
  });
  vi.spyOn(HTMLElement.prototype, "offsetHeight", "get").mockImplementation(function (this: HTMLElement) {
    if (this.dataset.pf) return blockHigh(this);
    return this.classList.contains("pfs-foot") ? footHigh(this) : this.classList.contains("pfs-tools") ? toolsHigh(this) : this.classList.contains("pfs-pin") ? 96 : 0;
  });
  vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
    const canvas = this.classList.contains("pfs-canvas");
    if (canvas) {
      const style = (this as HTMLElement).style, now = [host === "page" ? style.getPropertyValue("--pf-auto-h") : "", style.getPropertyValue("--pf-avail-h")].filter(Boolean).join("/");
      if (passes[passes.length - 1] !== now) passes.push(now);
    }
    const top = canvas ? canvasTop() : 0;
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
afterEach(() => { changes?.disconnect(); vi.restoreAllMocks(); vi.unstubAllGlobals(); window.localStorage.clear(); document.body.innerHTML = ""; });

/** Жгут: `kits` комплектов → ветви → сборка → изделие; подписи и «×N» — только у стрелок комплектов (у свёрнутых блоков их нет). */
function harness(kits: number): { route: EtkRoute; list: Array<{ position: number; title: string }> } {
  const branches = Math.max(1, Math.round(kits / 2)), list: Array<{ position: number; title: string }> = [];
  const ops = (count: number) => Array.from({ length: count }, () => { list.push({ position: list.length + 1, title: `Операция ${list.length + 1}` }); return list.length; });
  const block = (key: string, name: string, count: number, extra: object = {}) => ({ key, name, ops: ops(count), final: false, minutes: 10, unit_minutes: 1, rolled_minutes: 1, rolled_ops: count, ...extra });
  const blocks = [
    ...Array.from({ length: kits }, (_, at) => block(`k${at}`, `Комплект ${at + 1}`, 1, { kit: true })),
    ...Array.from({ length: branches }, (_, at) => block(`b${at}`, `Ветвь X${at + 1}`, 2 + (at % 2))),
    block("s", "Пайка и усадка трубок", 3), block("final", "Жгут", 2, { final: true, inputs: 1 }),
  ];
  const edges = [
    ...Array.from({ length: kits }, (_, at) => ({ from: `k${at}`, to: `b${at % branches}`, per_unit: 1, ...(plain ? {} : { item: `детали ${at + 1}` }) })),
    ...Array.from({ length: branches }, (_, at) => ({ from: `b${at}`, to: "s", per_unit: 1 })), { from: "s", to: "final", per_unit: 1 },
  ];
  return { route: { source: "generated", final: "final", blocks, edges } as unknown as EtkRoute, list };
}

const art = () => ({ main: { svg: '<svg viewBox="0 0 700 218"></svg>' }, layers: "" });
const choose = () => undefined;
const title = (op: { title: string }) => op.title;
const pick = () => undefined;

function scheme(card: ReturnType<typeof harness>, sketches: Sketches) {
  const task = isTask();
  const body = <PfScheme route={card.route} list={card.list} batch={10} title={title} art={art} onPick={task ? undefined : pick}
    headNote={`Задание ПЗ-0003: сделано 2 из 6 ПФ${card.route.blocks.length > 10 ? " · в работе 1 · ждёт 3" : ""}`} actions={<button type="button">Править схему</button>}
    {...(task ? { mine: "b0", fitVisible: true, minScale: 0.8, footer: <div>Получить … Сдать …</div>, wheelZoom: false }
      : { sketches: { choice: sketches === "auto" ? null : sketches === "on", choose } })} />;
  if (task) return <div className="page-window" style={{ maxHeight: high }}>{host === "fold" ? <details><summary>Где эта операция в изделии</summary>{body}</details> : body}</div>;
  const panel = <div className="etk-scheme-panel">{body}</div>;
  return host === "window" ? <div className="page-window">{panel}</div> : panel;
}

/** Все высоты подряд, вверх и вниз (вид помнит прошлый): точки, где схема упала или перебрала больше трёх высот. */
function sweep(kits: number, sketches: Sketches, from: number, to: number, step = STEP): string[] {
  const card = harness(kits), bad: string[] = [];
  let view = null as ReturnType<typeof render> | null;
  const at = (value: number) => {
    if (bad.length > 7) return; // схема уже не сходится — дальше только долго
    high = value; passes = []; points += 1;
    vi.stubGlobal("innerHeight", value);
    try {
      if (!view) view = render(scheme(card, sketches));
      else if (host === "short" || host === "fold") view.rerender(scheme(card, sketches));
      const fold = document.querySelector("details");
      if (fold) {
        fold.open = false; act(() => { fold.dispatchEvent(new Event("toggle")); });
        fold.open = true; // `toggle` браузер пришлёт позже — а размеры сообщит сразу
        act(() => { [...watchers].forEach((run) => run()); });
        act(() => { fold.dispatchEvent(new Event("toggle")); });
      }
      act(() => { window.dispatchEvent(new Event("resize")); [...watchers].forEach((run) => run()); });
      // Полоса прокрутки сменила ширину — браузер сообщает о ней ещё раз.
      for (let width = inner(), turn = 0; turn < 6; turn += 1) {
        act(() => { [...watchers].forEach((run) => run()); });
        if (inner() === width) break;
        width = inner();
      }
      if (passes.length > 4) bad.push(`${host} ${wide} ${sketches} комплектов ${kits} высота ${value}: ${passes.join(" → ")}`);
    } catch (reason) {
      bad.push(`${host} ${wide} ${sketches} комплектов ${kits} высота ${value}: ${String(reason).slice(0, 40)}`);
      view = null; watchers = []; document.body.innerHTML = "";
    }
  };
  // Вид помнит прошлый (запас у порогов): вверх — подряд, назад — скачками, как меняют размер окна.
  for (let value = from + (step === 1 ? 0 : (kits * 11 + sketches.length * 7 + wide) % step); value <= to; value += step) at(value);
  for (let value = to; value >= from; value -= step === 1 ? 7 : 67) at(value);
  (view as ReturnType<typeof render> | null)?.unmount();
  return bad;
}

const WIDTHS: Record<Host, number[]> = { page: [986, 1056, 1610], window: [950, 1100, 1146, 1190, 1272, 1786], task: [660, 840, 950, 1040], short: [840, 950], fold: [840, 950] };

describe("measuring the scheme reaches a fixed point at every size", () => {
  it.each((["window", "page", "task", "short", "fold"] as Host[]).flatMap((place) => WIDTHS[place].map((width) => [place, width] as const)))("%s, canvas %i px wide", (place, width) => {
    host = place; wide = width; points = 0;
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const bad: string[] = [];
    (place === "page" || place === "window" ? ["off", "on", "auto"] as Sketches[] : ["off"] as Sketches[]).forEach((sketches) => {
      for (let kits = 2; kits <= 8; kits += 1) { plain = kits % 2 === 1; bad.push(...sweep(kits, sketches, 300, 900)); }
    });
    if (bad.length) throw new Error(`${bad.length} точек не сходятся:\n${bad.slice(0, 12).join("\n")}`);
    expect(points).toBeGreaterThan(150);
  }, FULL ? 1_800_000 : 180_000);

  // Узкие места, где схема падала: каждая высота подряд и в обычном прогоне.
  it.each([
    ["window", 1146, "on", 4, 650, 700], // «Эскизы мелкие» переносила строку инструментов: 69 % ↔ 70 %, комплекты в одну ↔ две подколонки
    ["window", 1100, "off", 4, 420, 640], // легенда полных блоков выше легенды свёрнутых
    ["task", 840, "off", 4, 380, 430], // слева направо ↔ сверху вниз: без легенды и с замером чужого вида
    ["short", 840, "off", 4, 1260, 1300], // окно задания ниже предела: его высоту задавала сама схема
    ["window", 780, "off", 8, 390, 500, "plain"], // полоса прокрутки вкладки сужала её, инструменты переносились
    ["short", 950, "off", 2, 340, 370, "plain"], // то же — полоса прокрутки окна задания
    ["fold", 950, "off", 2, 330, 380, "plain"], // то же в миг, когда блок уже раскрыт, а `toggle` ещё не пришёл
    ["page", 1056, "off", 6, 300, 420], // вкладку на странице растягивала сама схема (доля пикселя меньше половины)
  ] as Array<[Host, number, Sketches, number, number, number, "plain"?]>)("%s, canvas %i px, sketches %s, %i kits: every height from %i to %i", (place, width, sketches, kits, from, to, arrows) => {
    host = place; wide = width; plain = arrows === "plain";
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    expect(sweep(kits, sketches, from, to, 1)).toEqual([]);
  }, 60_000);
});
