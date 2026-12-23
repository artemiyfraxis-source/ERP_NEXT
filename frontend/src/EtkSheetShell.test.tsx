import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EtkRoute, Principal, ProjectTechcard } from "./api";
import { EtkSheet } from "./ProjectEtk";
import { EtkTabs, etkTocGroups } from "./EtkSheetShell";
import { revisionSummary } from "./etkRevisions";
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
  it("keeps one row: tabs on the left, the mode switch with its caption on the right; the revision goes to the bottom bar", async () => {
    const { container } = render(<EtkSheet card={techcard(true)} principal={principal()} onChange={() => undefined} compactHead />);
    expect(container.querySelector(".etk-sheet-head")).toBeNull();
    const row = container.querySelector(".etk-tabbar-compact") as HTMLElement;
    expect(within(row).getByRole("tablist")).toBeInTheDocument();
    expect(row).not.toHaveTextContent("Жгут датчиков ЖД-1");
    expect(row).not.toHaveTextContent(/ревизия 3/);
    expect(within(row).getByRole("radiogroup", { name: "Текст во всём документе" })).toBeInTheDocument();
    expect(within(row).getByText("Текст во всём документе")).toBeInTheDocument();
    const footer = container.querySelector(".etk-sheet-footer") as HTMLElement;
    expect(footer).toHaveTextContent(/^Ред\. 3 от /);
    expect(within(footer).getByRole("button", { name: "Печать комплекта" })).toHaveClass("primary");
    expect(within(footer).getByRole("button", { name: "Листы всех операций" })).toBeInTheDocument();
    expect(within(footer).getByRole("button", { name: "Печать листа операции" })).toBeInTheDocument();
    await waitFor(() => expect(fetch).toHaveBeenCalled());
  });
});

describe("вкладки листа", () => {
  it("are real tabs with counts; «Операции» is open first and the others are hidden panels", async () => {
    render(sheet());
    const list = screen.getByRole("tablist", { name: "Разделы листа ТК" });
    expect(within(list).getAllByRole("tab").map((tab) => tab.getAttribute("aria-label") ?? tab.textContent)).toEqual(["Операции 4", "Схема ПФ 3", "Комплект ТД (ЕСТД)", "Журнал 0"]);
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

describe("заголовки ПФ одинаковой короткой части", () => {
  it("keeps the object of the full name when two blocks shorten to the same heading, and leaves a unique heading plain", () => {
    const block = (key: string, name: string, ops: number[]) => ({ key, name, ops, final: false, components: [], outputs: 1, inputs: 0, minutes: 0, unit_minutes: 0, rolled_minutes: 0, rolled_ops: ops.length });
    const same: EtkRoute = { source: "derived", final: "b4", blocks: [block("b1", "Резка + зачистка — X1", [1]), block("b2", "Резка + зачистка — X3, X4", [2]), block("b3", "Монтаж", [3]), { ...block("b4", "Изделие", [4]), final: true }],
      edges: [{ from: "b1", to: "b4", per_unit: 1 }, { from: "b2", to: "b4", per_unit: 1 }, { from: "b3", to: "b4", per_unit: 1 }] };
    const groups = etkTocGroups(same, [1, 2, 3, 4].map((position) => ({ position })), (item) => `Операция ${item.position}`);
    const headings = groups.map((group) => group.heading);
    expect(headings.filter((heading) => /Резка \+ зачистка/.test(heading)).sort()).toEqual(expect.arrayContaining([expect.stringContaining("— X1"), expect.stringContaining("— X3, X4")]));
    expect(headings.some((heading) => /Монтаж$/.test(heading))).toBe(true);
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

describe("оглавление и нижняя полоса окна", () => {
  const long = "Печать маркировки на трубке TP80E — «USB.PWR» Ø 6 × 15 мм, «FRX.663К.2.КБ7.{№}» Ø 6 × 30 мм";

  it("shows a short line per operation and keeps the full label in the tooltip and in the operation head", async () => {
    const card = techcard(false);
    (card.document!.operations as Array<Record<string, unknown>>)[0].title = long;
    render(<EtkSheet card={card} principal={principal()} onChange={() => undefined} />);
    const toc = screen.getByRole("navigation", { name: "Операции листа" });
    const first = within(toc).getAllByRole("button")[0];
    expect(first).toHaveTextContent("Печать маркировки на трубке TP80E");
    expect(first).not.toHaveTextContent("USB.PWR");
    expect(first).toHaveAttribute("title", expect.stringContaining("USB.PWR"));
    await waitFor(() => expect(fetch).toHaveBeenCalled());
  });

  it("names the changed operation in the bottom bar from the journal of the current revision", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => new Response(JSON.stringify(String(input).endsWith("/revisions")
      ? { items: [{ id: "r3", revision: 3, reason: "Правка", actor_name: "Технолог", occurred_at: "2026-12-09T10:00:00", diff: { changes: [
        { operation_key: "CUT_WIRE_auto::2::", label: "Операция 2", field: "Шаги", old: "а", new: "б" }] } }] }
      : { items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
    const card = techcard(false);
    (card.document!.operations as Array<Record<string, unknown>>).forEach((operation, at) => { operation.connector = String(at + 1); });
    const { container } = render(<EtkSheet card={card} principal={principal()} onChange={() => undefined} compactHead />);
    await waitFor(() => expect(container.querySelector(".etk-sheet-footer")).toHaveTextContent("Ред. 3 от 09.12.2026 · изменена операция 2"));
  });

  it("dates the bottom bar and the head by the stamp on the card when the journal is closed to the employee", async () => {
    const card = { ...techcard(false), revision_local: "2026-12-02T00:30:00" };
    const fitter = { ...principal(), permissions: { myops: "view" } } as Principal;
    const { container } = render(<EtkSheet card={card} principal={fitter} onChange={() => undefined} compactHead />);
    const footer = container.querySelector(".etk-sheet-footer") as HTMLElement;
    expect(footer).toHaveTextContent("Ред. 3 от 02.12.2026");
    expect(footer).not.toHaveTextContent("09.12.2026");
    expect(vi.mocked(fetch).mock.calls.some(([input]) => String(input).includes("/revisions"))).toBe(false);
    cleanup();
    const plain = render(<EtkSheet card={card} principal={fitter} onChange={() => undefined} />);
    expect(plain.container.querySelector(".etk-sheet-head")).toHaveTextContent("ревизия 3 от 02.12.2026 00:30");
    await waitFor(() => expect(plain.container.querySelector(".etk-sheet-head")).toBeInTheDocument());
  });

  it("revisionSummary lists the touched operation numbers and says nothing when the journal has no list", () => {
    const at = (key: string) => ({ a: 3, b: 8 } as Record<string, number>)[key] ?? null;
    expect(revisionSummary({ changes: [{ operation_key: "b", field: "x" }] }, at)).toBe("изменена операция 8");
    expect(revisionSummary({ changes: [{ operation_key: "b" }, { operation_key: "a" }, { operation_key: "b" }] }, at)).toBe("изменены операции 3, 8");
    expect(revisionSummary({ changes: [{ operation_key: "", label: "Схема ПФ", field: "Схема ПФ" }] }, at)).toBe("изменена схема ПФ");
    expect(revisionSummary({ changes: [{ operation_key: "zz" }] }, at)).toBe("");
    expect(revisionSummary(null, at)).toBe("");
  });

  it("revisionSummary after a mass re-issue says «все операции» / the count instead of a long list", () => {
    const at = (key: string) => Number(key.slice(1));
    const diff = (count: number) => ({ changes: Array.from({ length: count }, (_, i) => ({ operation_key: `k${i + 1}`, field: "x" })) });
    expect(revisionSummary(diff(23), at, 23)).toBe("изменены все операции");
    expect(revisionSummary(diff(2), at, 2)).toBe("изменены все операции");
    expect(revisionSummary(diff(9), at, 23)).toBe("изменено операций: 9");
    expect(revisionSummary(diff(6), at, 23)).toBe("изменены операции 1, 2, 3, 4, 5, 6");
    expect(revisionSummary(diff(1), at, 1)).toBe("изменена операция 1");
    expect(revisionSummary(diff(23), at)).toBe("изменено операций: 23");
  });

  it("does not offer the picture upload at the machine, only in «Полный по СТО» and only to who edits the card", async () => {
    const editor = { ...principal(), permissions: { techcards: "edit" } } as Principal;
    const { rerender } = render(<EtkSheet card={techcard(true)} principal={editor} onChange={() => undefined} compactHead />);
    expect(screen.queryByRole("button", { name: "Загрузить картинку эскиза" })).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: "Полный по СТО" }));
    expect(await screen.findByRole("button", { name: "Загрузить картинку эскиза" })).toBeInTheDocument();
    rerender(<EtkSheet card={techcard(true)} principal={principal()} onChange={() => undefined} compactHead />);
    expect(screen.queryByRole("button", { name: "Загрузить картинку эскиза" })).toBeNull();
  });
});

it("etkPfShortName cuts a generator's PF name to its first clause", async () => {
  const { etkPfShortName } = await import("./EtkSheetShell");
  expect(etkPfShortName("Сторона А собрана: провода вставлены в разъём Molex 39012140")).toBe("Сторона А собрана");
  expect(etkPfShortName("Провода нарезаны: ПВАМ 1,5 белый — 7 шт по 264 мм; ПВАМ 1,5 черный")).toBe("Провода нарезаны");
  expect(etkPfShortName("Жгут питания стойки")).toBe("Жгут питания стойки");
  // накопительное название: заголовок — последнее звено, без хвоста «1 шт по»
  expect(etkPfShortName("Провода нарезаны — 1 шт по ; трубка надета на провода")).toBe("Трубка надета на провода");
  expect(etkPfShortName("Провода нарезаны — 1 шт по")).toBe("Провода нарезаны");
});

describe("заголовки ПФ накопительных названий и стороны операций", () => {
  const block = (key: string, name: string, ops: number[], final = false) => ({ key, name, ops, final, components: [], outputs: 1, inputs: 0, minutes: 0, unit_minutes: 0, rolled_minutes: 0, rolled_ops: ops.length });
  it("три ПФ «Сторона А собрана» остаются различимыми и без «1 шт по»", () => {
    const route: EtkRoute = { source: "derived", final: "b4", blocks: [block("b1", "Провода нарезаны — 1 шт по", [1]), block("b2", "Сторона А собрана: провода в разъёме X1", [2]),
      block("b3", "Сторона А собрана: провода в разъёме X1; обжаты терминалы (сторона В)", [3]), block("b4", "Изделие", [4], true)],
      edges: [{ from: "b1", to: "b4", per_unit: 1 }, { from: "b2", to: "b4", per_unit: 1 }, { from: "b3", to: "b4", per_unit: 1 }] };
    const headings = etkTocGroups(route, [1, 2, 3, 4].map((position) => ({ position })), (item) => `Операция ${item.position}`).map((group) => group.heading);
    expect(new Set(headings).size).toBe(headings.length);
    expect(headings.join("|")).not.toMatch(/шт по/);
  });
  it("одноимённые операции: в списке видна сторона А / В", () => {
    const route: EtkRoute = { source: "derived", final: "b1", blocks: [block("b1", "Жгут", [1, 2], true)], edges: [] };
    const groups = etkTocGroups(route, [{ position: 1, side: "A" }, { position: 2, side: "B" }, { position: 3, side: "A" }], (item) => (item.position === 3 ? "Резка" : "Пайка разъёма X1…X10 — TS-1"));
    const titles = groups.flatMap((group) => group.items.map((item) => item.title));
    expect(titles).toEqual(["Пайка разъёма X1…X10 — TS-1 (сторона А)", "Пайка разъёма X1…X10 — TS-1 (сторона В)", "Резка"]);
  });
  it("число вкладки — отдельным элементом с отступом, не текстовым пробелом", () => {
    const { container } = render(<EtkTabs prefix="t" value="ops" onChange={() => undefined} tabs={[{ id: "ops", label: "Операции", count: 16 } as never]} />);
    const n = container.querySelector(".etk-tab-n");
    expect(n?.textContent).toBe("16");
    expect(n?.previousSibling?.textContent).toBe("Операции");
  });
});
