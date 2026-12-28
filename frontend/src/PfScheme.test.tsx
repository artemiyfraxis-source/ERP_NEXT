import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PfScheme, pfMinutes, pfSizesSame, pfZoomStorageKey, type PfBlockContext, type PfSchemeGeometry } from "./PfScheme";
import { PF_FIXTURE_17, PF_FIXTURE_6, PF_REAL_10, PF_REAL_12, PF_REAL_16, type PfFixture } from "./pfSchemeFixtures";

/* Схема ПФ для чтения (TC-E T2, макеты TC-MOCK 01/02/05): выбор и подсветка, «Вписать», свёрнутые блоки большой
   схемы, сквозные слоты для T3a/T3b/T4/T5. */

type Op = { position: number; title: string };
const opsOf = (fixture: PfFixture): Op[] => fixture.operations.map((title, at) => ({ position: at + 1, title }));

/** Окно схемы заданного размера (jsdom не верстает): размер — у `.pfs-canvas`, блоки — по оценке раскладки. */
function canvasSize(width: number, height: number) {
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) { return this.classList.contains("pfs-canvas") ? width : 0; });
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockImplementation(function (this: HTMLElement) { return this.classList.contains("pfs-canvas") ? height : 0; });
}

function scheme(fixture: PfFixture, extra: Partial<Parameters<typeof PfScheme<Op>>[0]> = {}) {
  return <PfScheme route={fixture.route} list={opsOf(fixture)} batch={fixture.run} title={(op) => op.title} onPick={() => undefined} {...extra} />;
}

const box = (name: RegExp) => screen.getByRole("region", { name });
const world = (container: HTMLElement) => container.querySelector(".pfs-world") as HTMLElement;

beforeEach(() => window.localStorage.clear());
afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

describe("PfScheme — reading the scheme", () => {
  it("draws a block per ПФ by its number: name, minutes per product, «×N на изделие», operations with sheet numbers; kit dashed, product bold", () => {
    const { container } = render(scheme(PF_FIXTURE_6));
    const blocks = within(screen.getByRole("region", { name: "Схема полуфабрикатов" })).getAllByRole("region");
    expect(blocks.map((block) => block.getAttribute("aria-label"))).toEqual([
      "ПФ 1 · Нарезанные провода", "ПФ 2 · Трубки, оплётка, метки", "ПФ 3 · Сросток С1", "ПФ 4 · Ветвь A6", "ПФ 5 · Ветвь B3", "ПФ 6 · Жгут ЖД-1",
    ]);
    const first = box(/^ПФ 1 /);
    expect(first).toHaveClass("kit");
    expect(within(first).getByText("1,2 мин")).toBeInTheDocument();
    expect(first.querySelector(".pfs-bsub")).toHaveTextContent("комплект · ×6 на ПФ 3");
    expect(within(first).getByRole("list", { name: "Операции ПФ 1" })).toHaveTextContent("01Резка и обжим 6 проводов");
    expect(box(/^ПФ 6 /)).toHaveClass("final");
    // Сводка как в макете: ПФ, операции, минуты на изделие (rolled_minutes изделия, как считает сервер) и на тираж.
    expect(container.querySelector(".pfs-sum")).toHaveTextContent(/^6 ПФ · 14 операций · 31 мин на изделие · 20 ч 44 мин на тираж$/);
    // Подписи на стрелках — что передаётся; стрелки комплекта пунктиром.
    expect([...container.querySelectorAll(".pfs-label")].map((label) => label.textContent)).toEqual(expect.arrayContaining(["6 проводов ×6", "трубки ТУТ", "метка A6", "оплётка"]));
    expect(container.querySelectorAll(".pfs-edge.kit").length).toBeGreaterThan(0);
    // Подписи есть — в легенде строка о них; «×6» у комплекта — значение самой схемы (стрелка «на изделие ×6»).
    expect(container.querySelector(".pfs-legend")).toHaveTextContent("подпись у стрелки — что передаётся");
    
    expect(box(/^ПФ 2 /).querySelector(".pfs-bsub")).toHaveTextContent(/^комплект$/);
    expect(box(/^ПФ 3 /).querySelector(".pfs-bsub")).toBeNull();
    // Боковой прокрутки и «‹ ›» больше нет.
    expect(screen.queryByRole("button", { name: /Схема (влево|вправо)/ })).toBeNull();
  });

  it("shows the run summary in the head next to the totals (one line); nothing when there is none", () => {
    const { container, rerender } = render(scheme(PF_FIXTURE_6, { headNote: "Задание ПЗ-0003: сделано 2 из 6 ПФ · в работе 1 · ждёт 3" }));
    const head = container.querySelector(".pfs-tools") as HTMLElement;
    expect(head.querySelector(".pfs-sum")).toBeInTheDocument();
    expect(head.querySelector(".pfs-note")).toHaveTextContent("Задание ПЗ-0003: сделано 2 из 6 ПФ · в работе 1 · ждёт 3");
    expect(head.querySelector(".pfs-sum + .pfs-note")).not.toBeNull();
    rerender(scheme(PF_FIXTURE_6));
    expect(container.querySelector(".pfs-note")).toBeNull();
  });

  it("selects a block on the first click: its links and neighbours light up, the card shows its inputs; Esc and a click on the field drop it", () => {
    const { container } = render(scheme(PF_FIXTURE_6));
    fireEvent.click(box(/^ПФ 3 /));
    expect(box(/^ПФ 3 /)).toHaveClass("picked");
    expect(box(/^ПФ 1 /)).toHaveClass("near");
    expect(box(/^ПФ 6 /)).toHaveClass("dim");
    expect(container.querySelectorAll(".pfs-edge.on")).toHaveLength(4); // 1→3, 2→3, 3→4, 3→5
    const card = screen.getByRole("group", { name: "Карточка ПФ 3" });
    expect(within(card).getByLabelText("Вход")).toHaveTextContent("ПФ 1 6 проводов");
    expect(card).toHaveTextContent("→ ПФ 4 «Ветвь A6», ПФ 5 «Ветвь B3»");
    // Наведение на другой блок выбор не перебивает.
    fireEvent.mouseEnter(box(/^ПФ 6 /));
    expect(container.querySelectorAll(".pfs-edge.on")).toHaveLength(4);
    fireEvent.keyDown(box(/^ПФ 3 /), { key: "Escape" });
    expect(container.querySelector(".pfs-block.picked")).toBeNull();
    fireEvent.click(box(/^ПФ 3 /));
    const canvas = container.querySelector(".pfs-canvas") as HTMLElement;
    fireEvent.pointerDown(canvas, { button: 0, pointerId: 1, clientX: 5, clientY: 5 });
    fireEvent.pointerUp(canvas, { button: 0, pointerId: 1, clientX: 5, clientY: 5 });
    expect(container.querySelector(".pfs-block.picked")).toBeNull();
    expect(screen.queryByRole("group", { name: /^Карточка/ })).toBeNull();
  });

  it("opens an operation only from the selected block; the open block's operations open at once", () => {
    const onPick = vi.fn();
    render(scheme(PF_FIXTURE_6, { onPick, marked: [8] }));
    expect(box(/^ПФ 4 /)).toHaveAttribute("aria-current", "step");
    fireEvent.click(within(box(/^ПФ 3 /)).getByRole("button", { name: /^06/ }));
    expect(onPick).not.toHaveBeenCalled();
    expect(box(/^ПФ 3 /)).toHaveClass("picked");
    fireEvent.click(within(box(/^ПФ 3 /)).getByRole("button", { name: /^07/ }));
    expect(onPick).toHaveBeenLastCalledWith(7);
    fireEvent.click(within(box(/^ПФ 4 /)).getByRole("button", { name: /^09/ }));
    expect(onPick).toHaveBeenLastCalledWith(9);
    // Карточка выбранного ПФ 3: «Открыть операции» — его первая операция.
    fireEvent.click(within(screen.getByRole("group", { name: "Карточка ПФ 3" })).getByRole("button", { name: "Открыть операции" }));
    expect(onPick).toHaveBeenLastCalledWith(6);
  });

  it("drags the field, zooms with the wheel at the cursor and with «− +», remembers the zoom and «Вписать» goes back to the whole scheme", () => {
    canvasSize(1300, 560);
    const { container, unmount } = render(scheme(PF_FIXTURE_6, { zoomKey: "card" }));
    const fitted = world(container).style.transform;
    const percent = () => container.querySelector(".pfs-zoom-now")!.textContent;
    const fit = percent();
    const canvas = container.querySelector(".pfs-canvas") as HTMLElement;
    fireEvent.pointerDown(canvas, { button: 0, pointerId: 1, clientX: 100, clientY: 100 });
    fireEvent.pointerMove(canvas, { pointerId: 1, clientX: 160, clientY: 130 });
    fireEvent.pointerUp(canvas, { pointerId: 1, clientX: 160, clientY: 130 });
    expect(world(container).style.transform).not.toBe(fitted);
    expect(percent()).toBe(fit);
    fireEvent.wheel(canvas, { deltaY: -200, clientX: 300, clientY: 200 });
    expect(Number(percent()!.replace(/\D/g, ""))).toBeGreaterThan(Number(fit!.replace(/\D/g, "")));
    fireEvent.click(screen.getByRole("button", { name: "Схема мельче" }));
    // Масштаб пишется в браузер после конца жеста (или при закрытии схемы), не на каждый шаг.
    expect(window.localStorage.getItem(pfZoomStorageKey("card"))).toBeNull();
    unmount();
    const stored = window.localStorage.getItem(pfZoomStorageKey("card"));
    expect(stored).not.toBeNull();
    const again = render(scheme(PF_FIXTURE_6, { zoomKey: "card" }));
    // Крупнее окна — открыта вписанной (края не обрезаны), сам масштаб в браузере не забыт; мельче окна — как оставили.
    expect(again.container.querySelector(".pfs-zoom-now")!.textContent).toBe(fit);
    expect(window.localStorage.getItem(pfZoomStorageKey("card"))).toBe(stored);
    again.unmount();
    window.localStorage.setItem(pfZoomStorageKey("card"), "0.8");
    const small = render(scheme(PF_FIXTURE_6, { zoomKey: "card" }));
    expect(small.container.querySelector(".pfs-zoom-now")!.textContent).toBe("80 %");
    fireEvent.click(screen.getByRole("button", { name: "Вписать" }));
    expect(small.container.querySelector(".pfs-zoom-now")!.textContent).toBe(fit);
    expect(window.localStorage.getItem(pfZoomStorageKey("card"))).toBeNull();
    expect(world(small.container).style.transform).toBe(fitted);
  });

  it("leaves the wheel to the page in a task unless Ctrl is held", () => {
    canvasSize(1300, 560);
    const { container } = render(scheme(PF_FIXTURE_6, { wheelZoom: false, onPick: undefined }));
    const canvas = container.querySelector(".pfs-canvas") as HTMLElement;
    const before = container.querySelector(".pfs-zoom-now")!.textContent;
    fireEvent.wheel(canvas, { deltaY: -200 });
    expect(container.querySelector(".pfs-zoom-now")!.textContent).toBe(before);
    fireEvent.wheel(canvas, { deltaY: -200, ctrlKey: true });
    expect(container.querySelector(".pfs-zoom-now")!.textContent).not.toBe(before);
  });

  it("fits the whole scheme into the window: 6 blocks at 1366 and 2560 stay full; 17 blocks fold into one line each at 1366", () => {
    canvasSize(1310, 520);
    const six = render(scheme(PF_FIXTURE_6));
    expect(six.container.querySelectorAll(".pfs-block.pfs-compact")).toHaveLength(0);
    six.unmount();
    vi.restoreAllMocks();
    canvasSize(2460, 1020);
    const big = render(scheme(PF_FIXTURE_17));
    expect(big.container.querySelectorAll(".pfs-block.pfs-compact")).toHaveLength(0);
    big.unmount();
    vi.restoreAllMocks();
    canvasSize(1310, 480);
    const onPick = vi.fn();
    const { container } = render(scheme(PF_FIXTURE_17, { onPick }));
    expect(container.querySelectorAll(".pfs-block.pfs-compact")).toHaveLength(17);
    const splice = box(/^ПФ 11 · Сросток С2/);
    expect(within(splice).queryByRole("list")).toBeNull();
    expect(splice).toHaveTextContent(/^ПФ 11Сросток С2$/);
    // Операции — во всплывающей карточке по щелчку; оттуда открываются сразу.
    fireEvent.click(splice);
    const card = screen.getByRole("group", { name: "Карточка ПФ 11" });
    expect(within(card).getByRole("list", { name: "Операции ПФ 11" })).toHaveTextContent("22Опрессовка гильзы С223Усадка ТУТ на С2");
    expect(card).toHaveTextContent("2,4 мин на изделие");
    expect(card).toHaveTextContent("→ ПФ 14 «Ствол A»");
    fireEvent.click(within(card).getByRole("button", { name: /^23/ }));
    expect(onPick).toHaveBeenCalledWith(23);
  });

  it("puts the small card of the selected block where it covers neither the block, its inputs nor its consumer; the sketch is open until «Скрыть эскиз»", () => {
    canvasSize(1310, 480);
    let geometry: PfSchemeGeometry | null = null;
    const art = () => ({ main: { svg: "<svg></svg>" } }) as unknown as ReturnType<NonNullable<Parameters<typeof PfScheme<Op>>[0]["art"]>>;
    render(scheme(PF_FIXTURE_17, { art, overlay: (geo) => { geometry = geo; return null; } }));
    fireEvent.click(box(/^ПФ 11 · /));
    const card = screen.getByRole("group", { name: "Карточка ПФ 11" });
    const left = parseFloat(card.style.left), top = parseFloat(card.style.top), width = parseFloat(card.style.width);
    const overlaps = (key: string) => {
      const rect = geometry!.rect(key)!;
      return left < rect.x + rect.width && rect.x < left + width && top < rect.y + rect.height && rect.y < top + 160;
    };
    expect(["sp2", "brA3", "brA4", "trA"].filter(overlaps)).toEqual([]);
    // Эскиз виден сразу; спрятанный остаётся спрятанным и у следующего блока.
    expect(within(card).getByRole("img", { name: "Эскиз ПФ 11" })).toBeInTheDocument();
    fireEvent.click(within(card).getByRole("button", { name: "Скрыть эскиз" }));
    expect(within(card).queryByRole("img")).toBeNull();
    fireEvent.click(box(/^ПФ 14 · /));
    expect(within(screen.getByRole("group", { name: "Карточка ПФ 14" })).queryByRole("img")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Эскиз" }));
    expect(screen.getByRole("img", { name: "Эскиз ПФ 14" })).toBeInTheDocument();
  });

  it("the wheel over the block's card scrolls the card and does not zoom; operations of a folded block stand above the sketch", () => {
    canvasSize(1310, 480);
    const art = () => ({ main: { svg: "<svg></svg>" } }) as unknown as ReturnType<NonNullable<Parameters<typeof PfScheme<Op>>[0]["art"]>>;
    const { container } = render(scheme(PF_FIXTURE_17, { art }));
    fireEvent.click(box(/^ПФ 11 · /));
    const card = screen.getByRole("group", { name: "Карточка ПФ 11" });
    const sketch = within(card).getByRole("img", { name: "Эскиз ПФ 11" }), operations = within(card).getByRole("list", { name: "Операции ПФ 11" });
    expect(operations.compareDocumentPosition(sketch) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const zoom = container.querySelector(".pfs-zoom-now")!.textContent;
    // `true` — действие браузера (прокрутка карточки) не отменено.
    expect(fireEvent.wheel(sketch, { deltaY: 200 })).toBe(true);
    expect(container.querySelector(".pfs-zoom-now")!.textContent).toBe(zoom);
    expect(fireEvent.wheel(container.querySelector(".pfs-canvas")!, { deltaY: 200 })).toBe(false);
    expect(container.querySelector(".pfs-zoom-now")!.textContent).not.toBe(zoom);
  });

  it("lays the scheme top to bottom on a phone and hides the kit labels there", () => {
    canvasSize(390, 600);
    const { container } = render(scheme(PF_FIXTURE_6));
    expect(container.querySelector(".pfs-scheme")).toHaveClass("tb");
    const labels = [...container.querySelectorAll(".pfs-label")].map((label) => label.textContent);
    expect(labels).not.toContain("6 проводов");
    expect(container.querySelector(".pfs-legend")).toBeNull();
  });
});

describe("PfScheme — real-shaped cards (T2R)", () => {
  it("keeps the legend and the hint under the canvas, never over the scheme", () => {
    canvasSize(1272, 460);
    const { container } = render(scheme(PF_REAL_10));
    expect(container.querySelector(".pfs-canvas .pfs-legend, .pfs-canvas .pfs-hint")).toBeNull();
    const foot = container.querySelector(".pfs-foot")!;
    expect(foot.querySelector(".pfs-legend")).toHaveTextContent("комплект — набор деталей на всё изделие");
    expect(foot.querySelector(".pfs-hint")).toHaveTextContent("тяните фон — двигать");
    expect(foot.previousElementSibling).toHaveClass("pfs-canvas");
  });

  it("shortens or hides a long arrow label; the full text stays in the arrow's tooltip and the label's title", () => {
    canvasSize(1272, 460);
    const { container } = render(scheme(PF_REAL_12));
    const long = "МС 0,35 синий — 2 шт, МС 0,35 белый — 2 шт, МС 0,35 серый — 1 шт";
    const labels = [...container.querySelectorAll<HTMLElement>(".pfs-label")];
    expect(labels.some((label) => label.textContent?.startsWith(long))).toBe(false);
    const tips = [...container.querySelectorAll(".pfs-edge-hit title")].map((title) => title.textContent ?? "");
    expect(tips.some((tip) => tip.includes(long))).toBe(true);
    // Подпись короче полной — полная в её подсказке; перечень разных проводов — «7 поз.», не сумма штук.
    const sum = labels.find((label) => label.title.includes(long));
    expect(sum).toBeTruthy();
    expect(sum!.textContent).toBe("7 поз.");
    labels.forEach((label) => expect(label.title.length).toBeGreaterThan(label.textContent!.length));
  });

  it("folds the 16-block card at 1366 and shows full blocks at 2560; kit arrows carry no labels when folded", () => {
    canvasSize(1272, 460);
    const small = render(scheme(PF_REAL_16));
    expect(small.container.querySelectorAll(".pfs-block.pfs-compact")).toHaveLength(16);
    expect(Number(small.container.querySelector(".pfs-zoom-now")!.textContent!.replace(/\D/g, ""))).toBeGreaterThanOrEqual(70);
    const kitTexts = ["ТТК 6/2", "Оплётка ПЭТ-4", "Маркировка «D»", "1 шт"];
    const shown = [...small.container.querySelectorAll(".pfs-label")].map((label) => label.textContent ?? "");
    expect(shown.filter((text) => kitTexts.some((kit) => text.startsWith(kit)))).toEqual([]);
    small.unmount();
    vi.restoreAllMocks();
    canvasSize(2420, 800);
    const big = render(scheme(PF_REAL_16));
    expect(big.container.querySelectorAll(".pfs-block.pfs-compact")).toHaveLength(0);
    expect(Number(big.container.querySelector(".pfs-zoom-now")!.textContent!.replace(/\D/g, ""))).toBeGreaterThanOrEqual(80);
  });
});

describe("PfScheme — shared kit bus and trunks (T2R review)", () => {
  const onEdges = (container: HTMLElement) => [...container.querySelectorAll(".pfs-edge.on")].map((path) => path.getAttribute("data-edge")).sort();

  it("selecting a kit or a consumer highlights exactly its links, drawn over the bus; the legend explains the bus", () => {
    canvasSize(2420, 800);
    const { container } = render(scheme(PF_REAL_16));
    expect(container.querySelector(".pfs-legend")).toHaveTextContent("линии комплектов идут общей шиной — связи блока видны по щелчку");
    // ПФ 1 (k1) кормит только ветвь a4 — на общей шине горит одна его стрелка, остальные притушены.
    fireEvent.click(box(/^ПФ 1 · /));
    expect(onEdges(container)).toEqual(["k1>a4"]);
    const paths = [...container.querySelectorAll(".pfs-edge")];
    expect(paths[paths.length - 1]).toHaveClass("on");
    expect(container.querySelectorAll(".pfs-edge.dim").length).toBe(paths.length - 1);
    // Потребитель a1 (ПФ 9): его входы из комплектов и выход.
    fireEvent.click(box(/^ПФ 9 · /));
    expect(onEdges(container)).toEqual(["a1>s1", "braid>a1", "k2>a1", "mark>a1", "tubes>a1"]);
    // На общих отрезках шины подсказки одной стрелки нет.
    const tips = [...container.querySelectorAll(".pfs-edge-hit title")].map((title) => title.textContent ?? "");
    expect(tips.some((tip) => tip.startsWith("ПФ 1 → "))).toBe(false);
  });

  it("names a trunk by its distinct sources and lists each source before its items", () => {
    canvasSize(2420, 800);
    const { container } = render(scheme(PF_REAL_16));
    const trunk = [...container.querySelectorAll<HTMLElement>(".pfs-label")].find((label) => /^из \d+ комплект/.test(label.textContent ?? ""));
    expect(trunk).toBeTruthy();
    expect(trunk!.textContent).toBe("из 3 комплектов");
    expect(trunk!.title).toBe("→ ПФ 13: ПФ 4 Резка хвостов + лужение: МС 0,2 синий ×2, белый ×2 — 4 шт; ПФ 5 Резка + обжим T-QX5510, зачистка — X7, X9: МС 0,2 синий ×2, белый, серый — 4 шт; ПФ 6 Резка трубок: ТТК 2/1 — 2 шт");
  });
});

describe("PfScheme — pass-through API for the next TC-E tasks", () => {
  it("renders progress on a block, the slots, the overlay in window coordinates and reports block clicks", () => {
    const onBlockClick = vi.fn();
    const seen: PfBlockContext<Op>[] = [];
    let geometry: PfSchemeGeometry | null = null;
    render(scheme(PF_FIXTURE_6, {
      progress: { s1: { state: "work", done: 18, total: 40, who: "Смирнова Е." }, b3: { state: "none", who: "не назначен" } },
      renderOps: (context) => { seen.push(context); return <p data-testid={`ops-${context.number}`}>{context.operations.length} оп.</p>; },
      blockFooter: (context) => (context.progress ? <small>подвал {context.number}</small> : null),
      blockClassName: (context) => (context.number === 4 ? "far" : undefined),
      overlay: (geo) => { geometry = geo; return <span data-testid="hint">подсказка</span>; },
      onBlockClick,
    }));
    const work = box(/^ПФ 3 /);
    expect(work).toHaveClass("st-work");
    expect(within(work).getByText("в работе")).toBeInTheDocument();
    expect(work).toHaveTextContent("18 / 40 шт");
    expect(within(work).getByText("Смирнова Е.")).toBeInTheDocument();
    expect(within(box(/^ПФ 5 /)).getByText("не назначен", { selector: ".pfs-chip" })).toBeInTheDocument();
    expect(screen.getByTestId("ops-3")).toHaveTextContent("2 оп.");
    expect(within(box(/^ПФ 1 /)).queryByRole("list")).toBeNull();
    expect(within(work).getByText("подвал 3")).toBeInTheDocument();
    expect(box(/^ПФ 4 /)).toHaveClass("far");
    expect(seen.find((context) => context.key === "s1")?.operations.map((item) => item.position)).toEqual([6, 7]);
    expect(screen.getByTestId("hint").closest(".pfs-overlay")).not.toBeNull();
    expect(geometry!.rect("s1")).toMatchObject({ width: expect.any(Number), height: expect.any(Number) });
    expect(geometry!.rect("nope")).toBeNull();
    fireEvent.click(work);
    expect(onBlockClick).toHaveBeenCalledWith("s1", expect.objectContaining({ number: 3, name: "Сросток С1" }));
  });

  it("can be driven from outside: `selected` picks the block, `onSelect` hears the clicks; `only` and `mine` show a fitter's part", () => {
    const onSelect = vi.fn();
    const { rerender } = render(scheme(PF_FIXTURE_6, { selected: "a6", onSelect }));
    expect(box(/^ПФ 4 /)).toHaveClass("picked");
    fireEvent.click(box(/^ПФ 5 /));
    expect(onSelect).toHaveBeenCalledWith("b3");
    expect(box(/^ПФ 4 /)).toHaveClass("picked"); // выбор — снаружи
    rerender(scheme(PF_FIXTURE_6, { only: new Set(["s1", "a6", "end"]), mine: "a6", onPick: undefined }));
    const shown = within(screen.getByRole("region", { name: "Схема полуфабрикатов" })).getAllByRole("region").map((block) => block.getAttribute("aria-label"));
    expect(shown).toEqual(["ПФ 3 · Сросток С1", "ПФ 4 · Ветвь A6", "ПФ 6 · Жгут ЖД-1"]);
    expect(within(box(/^ПФ 4 /)).getByText("ваше задание")).toBeInTheDocument();
    expect(within(box(/^ПФ 4 /)).queryByRole("button", { name: /^08/ })).toBeNull();
  });
});

describe("zoom memory per card", () => {
  it("two cards do not share the zoom; a card without a key remembers nothing", () => {
    canvasSize(1300, 560);
    const first = render(scheme(PF_FIXTURE_17, { zoomKey: "card-17:card" }));
    const fit17 = first.container.querySelector(".pfs-zoom-now")!.textContent;
    fireEvent.click(screen.getByRole("button", { name: "Схема мельче" }));
    fireEvent.click(screen.getByRole("button", { name: "Схема мельче" }));
    const zoomed = first.container.querySelector(".pfs-zoom-now")!.textContent;
    expect(zoomed).not.toBe(fit17);
    first.unmount();
    const other = render(scheme(PF_FIXTURE_6, { zoomKey: "card-6:card" }));
    const fit6 = other.container.querySelector(".pfs-zoom-now")!.textContent;
    other.unmount();
    const plain = render(scheme(PF_FIXTURE_6));
    expect(plain.container.querySelector(".pfs-zoom-now")!.textContent).toBe(fit6);
    plain.unmount();
    expect(render(scheme(PF_FIXTURE_17, { zoomKey: "card-17:card" })).container.querySelector(".pfs-zoom-now")!.textContent).toBe(zoomed);
    expect(window.localStorage.getItem(pfZoomStorageKey("card-6:card"))).toBeNull();
  });
});

describe("pfSizesSame", () => {
  it("treats sub-pixel jitter as the same geometry, so the scheme does not re-measure forever", () => {
    const a = new Map([["b1", { height: 120 }], ["b2", { height: 80 }]]);
    expect(pfSizesSame(a, new Map([["b1", { height: 120.5 }], ["b2", { height: 80 }]]))).toBe(true);
    expect(pfSizesSame(a, new Map([["b1", { height: 121.5 }], ["b2", { height: 80 }]]))).toBe(false);
    expect(pfSizesSame(a, new Map([["b1", { height: 120 }]]))).toBe(false);
    expect(pfSizesSame(a, new Map([["b1", { height: 120 }], ["b3", { height: 80 }]]))).toBe(false);
  });
});

describe("pfMinutes", () => {
  it("writes minutes per product as in the mockup", () => {
    expect(pfMinutes(1.24)).toBe("1,2 мин");
    expect(pfMinutes(14.4)).toBe("14 мин");
    expect(pfMinutes(65)).toBe("1 ч 5 мин");
    expect(pfMinutes(0.02)).toBe("1 с");
    expect(pfMinutes(0, 2)).toBe("норма не задана");
    expect(pfMinutes(2, 1)).toBe("≥ 2 мин");
  });
});

describe("PfScheme — compactFooter", () => {
  it("draws the planning line inside a folded block only, and the block is taller by the line", () => {
    canvasSize(1310, 480);
    const { container } = render(scheme(PF_FIXTURE_17, { compactFooter: ({ key }) => <i className="cf">{key}</i> }));
    expect(container.querySelectorAll(".pfs-block.pfs-compact")).toHaveLength(17);
    expect(container.querySelectorAll(".pfs-block .cf")).toHaveLength(17);
  });
  it("full blocks do not draw it", () => {
    canvasSize(2560, 1300);
    const { container } = render(scheme(PF_FIXTURE_6, { compactFooter: () => <i className="cf" /> }));
    expect(container.querySelectorAll(".pfs-block .cf")).toHaveLength(0);
  });
});
