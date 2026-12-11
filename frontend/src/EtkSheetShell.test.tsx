import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EtkRoute, Principal, ProjectTechcard } from "./api";
import { EtkSheet } from "./ProjectEtk";
import { etkTocGroups } from "./EtkSheetShell";
import { EtkSheetModeProvider, etkSheetModeKey, useEtkSheetMode } from "./etkSheetMode";

const route: EtkRoute = {
  source: "derived", final: "b3",
  blocks: [
    { key: "b1", name: "Резка провода", ops: [1], final: false, components: [], outputs: 1, inputs: 0, minutes: 0, unit_minutes: 0, rolled_minutes: 0, rolled_ops: 1 },
    { key: "b2", name: "Опрессовка", ops: [2, 3], final: false, components: [], outputs: 1, inputs: 1, minutes: 0, unit_minutes: 0, rolled_minutes: 0, rolled_ops: 3 },
    { key: "b3", name: "Изделие", ops: [4], final: true, components: [], outputs: 1, inputs: 1, minutes: 0, unit_minutes: 0, rolled_minutes: 0, rolled_ops: 4 },
  ],
  edges: [{ from: "b1", to: "b2", per_unit: 1 }, { from: "b2", to: "b3", per_unit: 1 }],
};

function techcard(withRoute: boolean): ProjectTechcard {
  return {
    id: "t1", version: 3, project: "999К.1", item_index: "КБ1", product_name: "Жгут датчиков ЖД-1", status: "Выдана", revision: 3,
    issued_at: "2026-12-01T10:00:00", updated_at: "2026-12-09T10:00:00",
    document: {
      kit: { part_quantity: "40" },
      operations: [1, 2, 3, 4].map((position) => ({ position, code: "CUT_WIRE_auto", type: "cutWire", title: `Операция ${position}` })),
      ...(withRoute ? { route } : {}),
    },
  } as unknown as ProjectTechcard;
}

const principal = (id = "u1"): Principal => ({ user: { id, email: "t@x.ru", name: "Технолог", department: "" }, roles: [], permissions: { techcards: "view" } });

function sheet(withRoute = true, user = "u1") {
  return <EtkSheet card={techcard(withRoute)} principal={principal(user)} onChange={() => undefined} />;
}

beforeEach(() => {
  window.localStorage.clear();
  vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
    new Response(JSON.stringify({ items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

describe("шапка листа ТК", () => {
  it("is one line: sheet, project and КБ, product, revision with date, status, batch", async () => {
    const { container } = render(sheet());
    const head = container.querySelector(".etk-sheet-head") as HTMLElement;
    expect(head).toHaveTextContent("Лист ТК");
    expect(head).toHaveTextContent("999К.1 · КБ1");
    expect(head).toHaveTextContent("Жгут датчиков ЖД-1");
    expect(head).toHaveTextContent(/ревизия 3 от /);
    expect(head).toHaveTextContent("Выдана");
    expect(head).toHaveTextContent("тираж 40 шт");
    await waitFor(() => expect(fetch).toHaveBeenCalled());
  });

  it("keeps the actions of the sheet on its right", async () => {
    const onRebuild = vi.fn();
    const { container } = render(<EtkSheet card={techcard(true)} principal={{ ...principal(), permissions: { techcards: "view", tcgen: "view" } } as Principal} onChange={() => undefined} onRebuild={onRebuild} />);
    const actions = container.querySelector(".etk-sheet-head .etk-sheet-head-actions") as HTMLElement;
    fireEvent.click(within(actions).getByRole("button", { name: "Пересобрать" }));
    expect(onRebuild).toHaveBeenCalled();
    await waitFor(() => expect(fetch).toHaveBeenCalled());
  });
});

describe("шапка в окне хозяина", () => {
  it("shows only the revision, the batch and the actions in the row of the tabs when the host already names the product and status", async () => {
    const { container } = render(<EtkSheet card={techcard(true)} principal={principal()} onChange={() => undefined} compactHead />);
    expect(container.querySelector(".etk-sheet-head")).toBeNull();
    const row = container.querySelector(".etk-tabbar-compact") as HTMLElement;
    expect(within(row).getByRole("tablist")).toBeInTheDocument();
    expect(row).toHaveTextContent(/ревизия 3 от /);
    expect(row).toHaveTextContent("тираж 40 шт");
    expect(row).not.toHaveTextContent("Жгут датчиков ЖД-1");
    expect(within(row).getByRole("radiogroup", { name: "Текст во всём документе" })).toBeInTheDocument();
    await waitFor(() => expect(fetch).toHaveBeenCalled());
  });
});

describe("вкладки листа", () => {
  it("are real tabs with counts; «Операции» is open first and the others are hidden panels", async () => {
    render(sheet());
    const list = screen.getByRole("tablist", { name: "Разделы листа ТК" });
    expect(within(list).getAllByRole("tab").map((tab) => tab.textContent?.replace(/\s+/g, " "))).toEqual(["Операции 4", "Схема ПФ 3", "Комплект ТД (ЕСТД)", "Журнал 0"]);
    expect(screen.getByRole("tab", { name: /^Операции/ })).toHaveAttribute("aria-selected", "true");
    const ops = screen.getByRole("tabpanel", { name: /^Операции/ });
    expect(ops).toHaveAttribute("id", screen.getByRole("tab", { name: /^Операции/ }).getAttribute("aria-controls"));
    // Схема, комплект ТД и журнал — в скрытых панелях, не над документом.
    expect(screen.queryByRole("region", { name: "Схема полуфабрикатов" })).toBeNull();
    expect(screen.queryByRole("tabpanel", { name: /^Комплект ТД/ })).toBeNull();
    await waitFor(() => expect(fetch).toHaveBeenCalled());
  });

  it("move with the arrow keys, Home and End, carrying the focus; only the open tab is in the tab order", async () => {
    render(sheet());
    const first = screen.getByRole("tab", { name: /^Операции/ });
    first.focus();
    fireEvent.keyDown(first, { key: "ArrowRight" });
    const scheme = screen.getByRole("tab", { name: /^Схема ПФ/ });
    expect(scheme).toHaveAttribute("aria-selected", "true");
    expect(scheme).toHaveFocus();
    expect(scheme).toHaveAttribute("tabindex", "0");
    expect(first).toHaveAttribute("tabindex", "-1");
    expect(await screen.findByRole("region", { name: "Схема полуфабрикатов" })).toBeInTheDocument();
    fireEvent.keyDown(scheme, { key: "End" });
    expect(screen.getByRole("tab", { name: /^Журнал/ })).toHaveFocus();
    expect(screen.getByRole("tabpanel", { name: /^Журнал/ })).toHaveTextContent("Журнал ревизий пуст.");
    fireEvent.keyDown(screen.getByRole("tab", { name: /^Журнал/ }), { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: /^Операции/ })).toHaveFocus();
    fireEvent.keyDown(screen.getByRole("tab", { name: /^Операции/ }), { key: "ArrowLeft" });
    expect(screen.getByRole("tab", { name: /^Журнал/ })).toHaveAttribute("aria-selected", "true");
    await waitFor(() => expect(fetch).toHaveBeenCalled());
  });

  it("put the document set of the ЕСТД into its own tab, off the first screen", async () => {
    render(sheet());
    fireEvent.click(screen.getByRole("tab", { name: /^Комплект ТД/ }));
    const panel = screen.getByRole("tabpanel", { name: /^Комплект ТД/ });
    expect(panel.querySelector(".td-issues, [class*=td-]")).not.toBeNull();
    await waitFor(() => expect(fetch).toHaveBeenCalled());
  });

  it("call the tab «Схема» when the card has no ПФ scheme", async () => {
    render(sheet(false));
    expect(screen.getByRole("tab", { name: "Схема" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: /^Схема ПФ/ })).toBeNull();
    await waitFor(() => expect(fetch).toHaveBeenCalled());
  });
});

describe("оглавление операций", () => {
  it("groups the operations by ПФ with the numbers of the card and highlights the current one", async () => {
    render(sheet());
    const toc = screen.getByRole("navigation", { name: "Операции листа" });
    expect([...toc.querySelectorAll(".etk-toc-pf")].map((node) => node.textContent)).toEqual(["ПФ 1 · Резка провода", "ПФ 2 · Опрессовка", "ПФ 3 · Изделие"]);
    expect(within(toc).getAllByRole("button").map((button) => button.textContent)).toEqual(["1Операция 1", "2Операция 2", "3Операция 3", "4Операция 4"]);
    expect(within(toc).getByRole("button", { name: /^1/ })).toHaveAttribute("aria-current", "true");
    fireEvent.click(within(toc).getByRole("button", { name: /^3/ }));
    expect(screen.getByRole("heading", { level: 3 })).toHaveTextContent("Операция 3");
    expect(within(toc).getByRole("button", { name: /^3/ })).toHaveAttribute("aria-current", "true");
    expect(within(toc).getByRole("button", { name: /^1/ })).not.toHaveAttribute("aria-current");
    await waitFor(() => expect(fetch).toHaveBeenCalled());
  });

  it("is a flat list when the card has no ПФ scheme", async () => {
    render(sheet(false));
    const toc = screen.getByRole("navigation", { name: "Операции листа" });
    expect(toc.querySelector(".etk-toc-pf")).toBeNull();
    expect(within(toc).getAllByRole("button")).toHaveLength(4);
    await waitFor(() => expect(fetch).toHaveBeenCalled());
  });

  it("turns into a select under 1100 px so the document keeps the width", async () => {
    vi.stubGlobal("matchMedia", (query: string) => ({ matches: true, media: query, addEventListener: () => undefined, removeEventListener: () => undefined }));
    render(sheet());
    expect(screen.queryByRole("navigation", { name: "Операции листа" })).toBeNull();
    const select = screen.getByRole("combobox", { name: "Операция" });
    expect(within(select).getAllByRole("option")).toHaveLength(4);
    fireEvent.change(select, { target: { value: "2" } });
    expect(screen.getByRole("heading", { level: 3 })).toHaveTextContent("Операция 3");
    await waitFor(() => expect(fetch).toHaveBeenCalled());
  });

  it("puts operations outside the scheme blocks at the end instead of losing them", () => {
    const groups = etkTocGroups(route, [1, 2, 3, 4, 5].map((position) => ({ position })), (item) => `Операция ${item.position}`);
    expect(groups.map((group) => group.items.map((item) => item.number))).toEqual([[1], [2, 3], [4], [5]]);
    expect(groups[3].heading).toBe("");
  });
});

describe("режим «У станка / Полный по СТО»", () => {
  it("is «У станка» by default, shows on the document root and is chosen by a radio group", async () => {
    const { container } = render(sheet());
    const root = container.querySelector(".etk-sheet") as HTMLElement;
    expect(root).toHaveAttribute("data-etk-mode", "station");
    const group = screen.getByRole("radiogroup", { name: "Текст во всём документе" });
    expect(within(group).getByRole("radio", { name: "У станка" })).toBeChecked();
    fireEvent.click(within(group).getByRole("radio", { name: "Полный по СТО" }));
    expect(root).toHaveAttribute("data-etk-mode", "full");
    expect(screen.getByRole("heading", { level: 3 })).toBeInTheDocument(); // карточка операции та же в обоих режимах
    await waitFor(() => expect(fetch).toHaveBeenCalled());
  });

  it("survives a reload and is kept per user", async () => {
    const first = render(sheet(true, "u1"));
    fireEvent.click(screen.getByRole("radio", { name: "Полный по СТО" }));
    expect(window.localStorage.getItem(etkSheetModeKey("u1"))).toBe("full");
    first.unmount();
    const again = render(sheet(true, "u1"));
    expect(again.container.querySelector(".etk-sheet")).toHaveAttribute("data-etk-mode", "full");
    again.unmount();
    const other = render(sheet(true, "u2"));
    expect(other.container.querySelector(".etk-sheet")).toHaveAttribute("data-etk-mode", "station");
    other.unmount();
    // Выбор «У станка» — значение по умолчанию: запись не копится.
    render(sheet(true, "u1"));
    fireEvent.click(screen.getByRole("radio", { name: "У станка" }));
    expect(window.localStorage.getItem(etkSheetModeKey("u1"))).toBeNull();
    await waitFor(() => expect(fetch).toHaveBeenCalled());
  });

  it("is read by useEtkSheetMode inside the provider and defaults to «У станка» outside it", () => {
    function Probe() {
      const { mode, setMode } = useEtkSheetMode();
      return <button type="button" onClick={() => setMode("full")}>{mode}</button>;
    }
    const outside = render(<Probe />);
    fireEvent.click(screen.getByRole("button"));
    expect(screen.getByRole("button")).toHaveTextContent("station");
    outside.unmount();
    render(<EtkSheetModeProvider user="u9"><Probe /></EtkSheetModeProvider>);
    fireEvent.click(screen.getByRole("button"));
    expect(screen.getByRole("button")).toHaveTextContent("full");
  });

  it("does not wrap the task view in tabs; it has the one «У станка / Полный по СТО» switch", async () => {
    render(<EtkSheet card={techcard(true)} principal={principal()} onChange={() => undefined} task focus={{ position: 2 }} />);
    expect(screen.queryByRole("tablist")).toBeNull();
    expect(screen.getAllByRole("radiogroup")).toHaveLength(1);
    await waitFor(() => expect(fetch).not.toHaveBeenCalledTimes(0));
  });
});
