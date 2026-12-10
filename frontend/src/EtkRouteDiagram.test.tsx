import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EtkRoute } from "./api";
import { EtkRouteDiagram, etkGeoSame } from "./EtkRouteDiagram";
import { etkPfComponentInputs, etkPfOutput } from "./etkRoute";

/* Обход 08.12 (дорожка TC-PF): «+» в шапке «Схема ПФ» давал React #185 и пустую страницу, масштаб 1,1 держал её
   упавшей после F5; блок ПФ мешал основу (вход на изделие, выход и время на партию), выход был первой строкой. */

const route = {
  source: "derived", final: "b2",
  blocks: [
    { key: "b1", name: "Провода обжаты", ops: [1], final: false, minutes: 25, unit_minutes: 0.25, rolled_minutes: 0.25, rolled_ops: 1 },
    { key: "b2", name: "Жгут", ops: [2], final: true, inputs: 1, minutes: 10, unit_minutes: 0.1, rolled_minutes: 0.35, rolled_ops: 2 },
  ],
  edges: [{ from: "b1", to: "b2", per_unit: 1 }],
} as unknown as EtkRoute;

const list = [
  { position: 1, type: "cutWireCrimp", title: "Резка", time: [{ norm: "25" }],
    components: [{ name: "Провод ПВАМ 1,5 белый", norm: "184,8", unit: "М." }, { name: "Контакт Molex", norm: "1400", unit: "Шт." }],
    result: [{ name: "ПВАМ 1,5 белый 264 мм, обжатый терминал", norm: "700", unit: "Шт." }, { name: "ПВАМ 1,5 черный 264 мм, обжатый терминал", norm: "700", unit: "Шт." }] },
  { position: 2, type: "insHousing", title: "Монтаж", time: [{ norm: "10" }], result: [{ name: "Жгут", norm: "100", unit: "шт" }] },
];

const diagram = () => <EtkRouteDiagram route={route} list={list} batch={100} current={1} onPick={() => undefined}
  title={(operation) => operation.title} art={() => null} />;

/** Разметка без вёрстки jsdom: рамка схемы «min-width: 100%» от обёртки (её ширина — схема × масштаб) или своя
 *  min-width, если задана; блоки — от масштаба. Так jsdom повторяет петлю, которой падала схема при 110 %. */
function fakeLayout() {
  const width = (node: HTMLElement) => {
    if (!node.classList.contains("etk-dag")) return 0;
    const own = parseFloat(node.style.minWidth);
    const parent = parseFloat((node.parentElement as HTMLElement | null)?.style.width ?? "");
    return Math.max(1000, Number.isFinite(own) ? own : Number.isFinite(parent) ? parent : 0);
  };
  vi.spyOn(HTMLElement.prototype, "scrollWidth", "get").mockImplementation(function (this: HTMLElement) { return width(this); });
  vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockImplementation(function (this: HTMLElement) { return this.classList.contains("etk-dag") ? 400 : 0; });
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) { return this.classList.contains("etk-dag-scroll") ? 1200 : 0; });
}

beforeEach(() => window.localStorage.clear());
afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

describe("EtkRouteDiagram zoom", () => {
  it("«+» zooms to 110 % without an endless re-measure, and the stored 1.1 renders after a reload", () => {
    fakeLayout();
    const first = render(diagram());
    fireEvent.click(screen.getByRole("button", { name: "Схема крупнее" }));
    expect(screen.getByRole("button", { name: /Масштаб 110 %/ })).toBeInTheDocument();
    expect(window.localStorage.getItem("etk-dag-zoom:card")).toBe("1.1");
    // Рамка в масштабе — не шире видимой ширины (1200 / 1,1), а не 100 % обёртки, растущей с каждым замером.
    expect(first.container.querySelector<HTMLElement>(".etk-dag")!.style.minWidth).toBe("1090px");
    first.unmount();

    render(diagram());
    expect(screen.getByRole("button", { name: /Масштаб 110 %/ })).toBeInTheDocument();
    expect(screen.getAllByRole("region").length + screen.getAllByLabelText(/^ПФ /).length).toBeGreaterThan(0);
  });

  it("a crash inside the scheme keeps the ETK, forgets the stored zoom and can draw the scheme again", () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    window.localStorage.setItem("etk-dag-zoom:card", "1.1");
    let broken = true;
    render(<EtkRouteDiagram route={route} list={list} batch={100} current={1} onPick={() => undefined}
      title={(operation) => { if (broken) throw new Error("boom"); return operation.title; }} art={() => null} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Схема ПФ не нарисовалась");
    expect(window.localStorage.getItem("etk-dag-zoom:card")).toBeNull();
    broken = false;
    fireEvent.click(screen.getByRole("button", { name: "Показать схему снова" }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Схема крупнее" })).toBeInTheDocument();
  });

  it("treats sub-pixel jitter as the same geometry", () => {
    const box = { x: 10, y: 20, w: 300, h: 120 };
    expect(etkGeoSame({ boxes: { a: box }, w: 1000, h: 400 }, { boxes: { a: { ...box, h: 120.5 } }, w: 1000, h: 400 })).toBe(true);
    expect(etkGeoSame({ boxes: { a: box }, w: 1000, h: 400 }, { boxes: { a: box }, w: 1100, h: 400 })).toBe(false);
    expect(etkGeoSame({ boxes: {}, w: 1000, h: 400 }, { boxes: { a: box }, w: 1000, h: 400 })).toBe(false);
  });
});

describe("ПФ block: one basis — the batch", () => {
  it("inputs, output and time are per batch, the basis is written, several result rows are summed", () => {
    render(diagram());
    expect(screen.getByText("в блоках — на партию ЭТК 100 шт")).toBeInTheDocument();
    const pf = screen.getByLabelText("ПФ 1 · Провода обжаты");
    const inputs = within(pf).getByLabelText("Вход");
    expect(inputs).toHaveTextContent("Провод ПВАМ 1,5 белый — 184,8 м");
    expect(inputs).toHaveTextContent("Контакт Molex — 1 400 шт");
    expect(within(pf).getByText(/25 мин/)).toHaveTextContent("25 мин на партию");
    const out = within(pf).getByLabelText("Выход ПФ 1");
    expect(out).toHaveTextContent("→ Провода обжаты");
    expect(out).toHaveTextContent("1 400 шт");
    expect(out).not.toHaveTextContent("и ещё");
  });

  it("etkPfOutput sums one unit, lists different units and falls back to the scheme need", () => {
    const rows = (output: Array<{ name?: string; norm?: string; unit?: string }>) => ({ name: "ПФ", output });
    const plain = (text: string) => text.replace(/\s/g, " ");
    const both = etkPfOutput(rows([{ name: "А", norm: "700", unit: "Шт." }, { name: "Б", norm: "700", unit: "шт" }]));
    expect([both.name, plain(both.qty), plain(both.title)]).toEqual(["ПФ", "1 400 шт", "А — 700 шт\nБ — 700 шт".replace(/\s/g, " ")]);
    expect(plain(etkPfOutput(rows([{ name: "А", norm: "2,5", unit: "м" }, { name: "Б", norm: "3", unit: "шт" }])).qty)).toBe("2,5 м + 3 шт");
    expect(plain(etkPfOutput(rows([{ name: "Провода", norm: "", unit: "шт" }]), 50).qty)).toBe("50 шт");
    expect(etkPfOutput(rows([{ name: "Короткое", norm: "25", unit: "шт" }])).name).toBe("Короткое");
    expect(plain(etkPfComponentInputs({ components: [{ name: "Провод", norm: "184,8", unit: "М." }] })[0].qty)).toBe("184,8 м");
  });
});
