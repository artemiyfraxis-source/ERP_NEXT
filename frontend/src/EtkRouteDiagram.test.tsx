import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EtkRoute } from "./api";
import { EtkRouteDiagram } from "./EtkRouteDiagram";
import { etkPfComponentInputs, etkPfOutput } from "./etkRoute";

/* Обёртка над PfScheme со старыми props (TC-E T2): генератор и лист ТК не меняются. Обход 08.12 (дорожка TC-PF): «+» в
   шапке «Схема ПФ» давал React #185 и пустую страницу, масштаб 1,1 держал её упавшей после F5. */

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

const diagram = (extra: Partial<Parameters<typeof EtkRouteDiagram<(typeof list)[number]>>[0]> = {}) => <EtkRouteDiagram route={route} list={list} batch={100} current={1}
  onPick={() => undefined} title={(operation) => operation.title} art={() => null} zoomKey="c1" {...extra} />;

beforeEach(() => window.localStorage.clear());
afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

describe("EtkRouteDiagram zoom", () => {
  it("«+» zooms to 110 %, the stored 1.1 renders after a reload and «Вписать» forgets it", () => {
    const first = render(diagram());
    fireEvent.click(screen.getByRole("button", { name: "Схема крупнее" }));
    expect(first.container.querySelector(".pfs-zoom-now")).toHaveTextContent("110 %");
    expect((first.container.querySelector(".pfs-world") as HTMLElement).style.transform).toContain("scale(1.1)");
    first.unmount();
    // Ключ — карточка и вид; пишется после жеста или при закрытии схемы.
    expect(window.localStorage.getItem("pf-scheme-zoom:c1:card")).toBe("1.1");

    const again = render(diagram());
    expect(again.container.querySelector(".pfs-zoom-now")).toHaveTextContent("110 %");
    fireEvent.click(screen.getByRole("button", { name: "Вписать" }));
    expect(window.localStorage.getItem("pf-scheme-zoom:c1:card")).toBeNull();
  });

  it("a crash inside the scheme keeps the ETK, forgets the stored zoom and can draw the scheme again", () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    window.localStorage.setItem("pf-scheme-zoom:card", "1.1");
    window.localStorage.setItem("etk-dag-zoom:card", "1.1");
    let broken = true;
    render(<EtkRouteDiagram route={route} list={list} batch={100} current={1} onPick={() => undefined}
      title={(operation) => { if (broken) throw new Error("boom"); return operation.title; }} art={() => null} />);
    expect(screen.getByRole("alert")).toHaveTextContent("Схема ПФ не нарисовалась");
    expect(window.localStorage.getItem("pf-scheme-zoom:card")).toBeNull();
    expect(window.localStorage.getItem("etk-dag-zoom:card")).toBeNull();
    broken = false;
    fireEvent.click(screen.getByRole("button", { name: "Показать схему снова" }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Схема крупнее" })).toBeInTheDocument();
  });
});

describe("EtkRouteDiagram keeps the old props", () => {
  it("draws the blocks, the summary and the actions; `heading={false}` leaves the summary to the host", () => {
    const { container, rerender } = render(diagram({ actions: <button type="button">Во весь экран</button> }));
    expect(container.querySelector(".pfs-sum")).toHaveTextContent("2 ПФ · 2 операции · 0,4 мин на изделие · 35 мин на тираж");
    expect(screen.getByRole("button", { name: "Во весь экран" })).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "ПФ 2 · Жгут" })).getByRole("list", { name: "Операции ПФ 2" })).toHaveTextContent("02Монтаж");
    rerender(diagram({ heading: false }));
    expect(container.querySelector(".pfs-sum")).toBeNull();
  });

  it("opens operations through `onPick`, the ПФ document through `onOpenPf` and the task through `taskHref`; `opNote` is a muted note", () => {
    const onPick = vi.fn(), onOpenPf = vi.fn();
    render(diagram({ onPick, onOpenPf, taskHref: (key) => (key === "b1" ? "?section=production&task=t1" : null), opNote: (operation) => (operation.position === 2 ? "шаг 20 мм" : "") }));
    // Блок открытой операции (current 1) открывает операции с первого щелчка.
    fireEvent.click(within(screen.getByRole("region", { name: "ПФ 1 · Провода обжаты" })).getByRole("button", { name: /^01/ }));
    expect(onPick).toHaveBeenLastCalledWith(1);
    expect(screen.getByRole("button", { name: /^02/ }).querySelector(".pfs-onote")).toHaveTextContent("шаг 20 мм");
    fireEvent.click(screen.getByRole("region", { name: "ПФ 1 · Провода обжаты" }));
    const card = screen.getByRole("group", { name: "Карточка ПФ 1" });
    fireEvent.click(within(card).getByRole("button", { name: "Открыть ЭТК этого ПФ" }));
    expect(onOpenPf).toHaveBeenCalledWith("b1");
    expect(within(card).getByRole("link", { name: "Открыть задание" })).toHaveAttribute("href", "?section=production&task=t1");
    fireEvent.click(screen.getByRole("region", { name: "ПФ 2 · Жгут" }));
    expect(within(screen.getByRole("group", { name: "Карточка ПФ 2" })).queryByRole("link")).toBeNull();
  });

  it("in a fitter's task (no `onPick`): his ПФ is marked, his operations lit and not clickable, the wheel scrolls the page", () => {
    const { container } = render(diagram({ onPick: undefined, current: 2, marked: [2] }));
    const mine = screen.getByRole("region", { name: "ПФ 2 · Жгут" });
    expect(mine).toHaveClass("mine");
    expect(within(mine).getByText("ваше задание")).toBeInTheDocument();
    expect([...container.querySelectorAll(".pfs-op.on .pfs-ono")].map((item) => item.textContent)).toEqual(["02"]);
    expect(screen.queryByRole("button", { name: /^0[12]/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Схема мельче" }));
    cleanup();
    expect(window.localStorage.getItem("pf-scheme-zoom:c1:task")).toBe("0.9");
  });
});

describe("ПФ card: one basis — the batch", () => {
  it("inputs and output of the selected ПФ are per batch, several result rows are summed; the block shows minutes per product", () => {
    render(diagram());
    const pf = screen.getByRole("region", { name: "ПФ 1 · Провода обжаты" });
    expect(within(pf).getByText("0,3 мин")).toBeInTheDocument(); // 0,25 мин на изделие
    fireEvent.click(pf);
    const card = screen.getByRole("group", { name: "Карточка ПФ 1" });
    const inputs = within(card).getByLabelText("Вход");
    expect(inputs).toHaveTextContent("Провод ПВАМ 1,5 белый — 184,8 м");
    expect(inputs).toHaveTextContent("Контакт Molex — 1 400 шт");
    const out = within(card).getByLabelText("Выход ПФ 1");
    // Выход — сколько на тираж, без повтора названия блока (T2R).
    expect(out).toHaveTextContent("Выход: 1 400 шт на тираж");
    expect(out).not.toHaveTextContent("Провода обжаты");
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
