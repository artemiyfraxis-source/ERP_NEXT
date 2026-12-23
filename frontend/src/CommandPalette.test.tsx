import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { CommandPalette, SearchEntry, type SearchResult } from "./CommandPalette";
import { REFERENCE_TAB_GROUPS, referenceTabKey } from "./referenceTabs";
import type { Principal } from "./api";

function json(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

const RESULTS: SearchResult[] = [
  { group: "Строки закупки", title: "SM-0042 · Резистор 10 кОм", subtitle: "591К.3 · ООО Ромашка", section: "procurement", params: { tab: "sheet", q: "SM-0042" } },
  { group: "Склад", title: "FRX.26.0000003-П2", subtitle: "Резистор · 1F4 · 10 шт", section: "stock", params: { q: "FRX.26.0000003-П2" } },
];

function person(permissions: Principal["permissions"], level = "operator"): Principal {
  return { user: { id: "1", email: "a@b.c", name: "Иванов", department: "Склад" }, roles: [level], access_level: level, permissions };
}

const searches: string[] = [];
function serve(results: SearchResult[] = RESULTS, extra: { variants?: string[]; shown_for?: string | null } = {}) {
  searches.length = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = String(input);
    searches.push(url);
    return json({ query: "", results, ms: 1, ...extra });
  });
}

function press(init: KeyboardEventInit, target: EventTarget = document.body) {
  act(() => { target.dispatchEvent(new KeyboardEvent("keydown", { bubbles: true, cancelable: true, ...init })); });
}

beforeEach(() => { window.history.replaceState({}, "", "/?section=cabinet"); });
// jsdom has no `scrollIntoView`: the scroll tests put a stub on the prototype, removed here even when a test fails.
afterEach(() => { cleanup(); vi.restoreAllMocks(); delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView; });

async function mount(principal: Principal) {
  render(<CommandPalette principal={principal} />);
}

it("opens on Ctrl+K and closes on Esc", async () => {
  serve();
  await mount(person({ warehouse: "view" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  press({ key: "k", code: "KeyK", ctrlKey: true });
  expect(await screen.findByRole("dialog", { name: "Поиск" })).toBeInTheDocument();
  expect(screen.getByRole("combobox")).toHaveFocus();
  fireEvent.keyDown(screen.getByRole("combobox"), { key: "Escape" });
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("«/» opens outside inputs only", async () => {
  serve();
  await mount(person({ warehouse: "view" }));
  const field = document.createElement("input");
  document.body.appendChild(field);
  field.focus();
  press({ key: "/", code: "Slash" }, field);
  expect(screen.queryByRole("dialog")).toBeNull();
  press({ key: "/", code: "Slash" });
  expect(await screen.findByRole("dialog")).toBeInTheDocument();
  field.remove();
});

it("searches after the debounce, groups the answer and walks it with the arrows", async () => {
  serve();
  await mount(person({ warehouse: "view", procurement: "view" }));
  press({ key: "k", code: "KeyK", ctrlKey: true });
  const input = await screen.findByRole("combobox");
  fireEvent.change(input, { target: { value: "резистор" } });
  fireEvent.change(input, { target: { value: "резистор 10" } });
  await screen.findByText("SM-0042 · Резистор 10 кОм");
  expect(searches).toEqual(["/api/search?q=%D1%80%D0%B5%D0%B7%D0%B8%D1%81%D1%82%D0%BE%D1%80%2010"]);
  expect(screen.getByRole("group", { name: "Строки закупки" })).toBeInTheDocument();
  expect(screen.getByRole("group", { name: "Склад" })).toBeInTheDocument();
  const options = screen.getAllByRole("option");
  expect(options[0]).toHaveAttribute("aria-selected", "true");
  fireEvent.keyDown(input, { key: "ArrowDown" });
  expect(options[1]).toHaveAttribute("aria-selected", "true");
  fireEvent.keyDown(input, { key: "ArrowUp" });
  fireEvent.keyDown(input, { key: "ArrowUp" });
  expect(screen.getAllByRole("option").at(-1)).toHaveAttribute("aria-selected", "true");
});

it("Enter opens the selected result with its parameters", async () => {
  serve();
  await mount(person({ warehouse: "view", procurement: "view" }));
  press({ key: "k", code: "KeyK", ctrlKey: true });
  const input = await screen.findByRole("combobox");
  fireEvent.change(input, { target: { value: "резистор" } });
  await screen.findByText("FRX.26.0000003-П2");
  fireEvent.keyDown(input, { key: "ArrowDown" });
  fireEvent.keyDown(input, { key: "Enter" });
  expect(window.location.search).toBe("?section=stock&q=FRX.26.0000003-%D0%9F2");
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("a GRN offers the warehouse at once, before the server answers", async () => {
  serve([]);
  await mount(person({ warehouse: "view" }));
  press({ key: "k", code: "KeyK", ctrlKey: true });
  const input = await screen.findByRole("combobox");
  fireEvent.change(input, { target: { value: "PPM.26.0000001" } });
  expect(screen.getAllByRole("option")[0]).toHaveTextContent("PPM.26.0000001");
  fireEvent.keyDown(input, { key: "Enter" });
  expect(window.location.search).toBe("?section=stock&q=PPM.26.0000001");
});

it("commands are filtered by the sections the user can open", async () => {
  serve([]);
  await mount(person({ warehouse: "view" }));
  press({ key: "k", code: "KeyK", ctrlKey: true });
  await screen.findByRole("combobox");
  const names = screen.getAllByRole("option").map((option) => option.textContent);
  expect(names).toEqual(["СкладПерейти"]);
  cleanup();
  serve([]);
  await mount(person({ procurement: "view", receiving: "view", newrequest: "edit", warehouse: "view", projects: "view" }));
  press({ key: "k", code: "KeyK", ctrlKey: true });
  await screen.findByRole("combobox");
  expect(screen.getAllByRole("option").map((option) => option.querySelector(".palette-title")?.textContent)).toEqual([
    "Оформить заявку", "Сегодня", "Запросы КП", "Закупка", "Счета и поставки", "Склад", "Приёмка", "Поставщики", "Номенклатура", "УПД",
    "Внутренние проекты",
  ]);
  const input = screen.getByRole("combobox");
  fireEvent.change(input, { target: { value: "поставщики" } });
  expect(screen.getAllByRole("option").map((option) => option.querySelector(".palette-title")?.textContent)).toEqual(["Поставщики", "Счета и поставки", "Закупка"]);
  fireEvent.keyDown(input, { key: "Enter" });
  // The purchasing reference books left «Снабжение» (Витя's edit 4): «Справочники → Закупка».
  expect(window.location.search).toBe("?section=purchasingrefs&tab=directory");
});

it("«Мои заявки» and the «Заявки» register are one search away now that the menu has no items for them", async () => {
  serve([]);
  await mount(person({ myrequests: "edit", requests: "edit" }));
  press({ key: "k", code: "KeyK", ctrlKey: true });
  const input = await screen.findByRole("combobox");
  fireEvent.change(input, { target: { value: "заявки" } });
  expect(screen.getAllByRole("option").map((option) => option.querySelector(".palette-title")?.textContent))
    .toEqual(expect.arrayContaining(["Мои заявки", "Реестр заявок"]));
});

it("a search result for a moved tab lands in its new section", async () => {
  serve([{ group: "Поставщики", title: "Ромашка", subtitle: "", section: "procurement", params: { tab: "directory", q: "Ромашка" } }]);
  await mount(person({ procurement: "view" }));
  press({ key: "k", code: "KeyK", ctrlKey: true });
  fireEvent.change(await screen.findByRole("combobox"), { target: { value: "ромашка" } });
  fireEvent.click(await screen.findByText("Ромашка"));
  expect(new URL(window.location.href).searchParams.get("section")).toBe("purchasingrefs");
});

it("an admin sees every command", async () => {
  serve([]);
  render(<CommandPalette principal={person({}, "admin")} />);
  press({ key: "k", code: "KeyK", ctrlKey: true });
  await screen.findByRole("combobox");
  expect(screen.getAllByRole("option").length).toBeGreaterThanOrEqual(4);
});

it("the visible entry «Поиск по ERP» with its Ctrl+K hint opens the palette", async () => {
  serve([]);
  render(<><SearchEntry /><CommandPalette principal={person({ warehouse: "view" })} /></>);
  const entry = screen.getByRole("button", { name: "Поиск по ERP" });
  expect(entry).toHaveTextContent("Ctrl+K");
  expect(screen.queryByRole("dialog")).toBeNull();
  fireEvent.click(entry);
  expect(await screen.findByRole("dialog", { name: "Поиск" })).toBeInTheDocument();
  expect(screen.getByRole("combobox")).toHaveFocus();
});

it("a result of a new group says where it lives and opens that place", async () => {
  serve([{ group: "База данных", title: "Наконечник кольцевой 6 мм", subtitle: "База данных → Наконечники", section: "references", params: { tab: "lug", q: "Наконечник кольцевой 6 мм" } }]);
  await mount(person({ erpref: "view" }));
  press({ key: "k", code: "KeyK", ctrlKey: true });
  fireEvent.change(await screen.findByRole("combobox"), { target: { value: "кольцевой" } });
  expect(await screen.findByText("База данных → Наконечники")).toBeInTheDocument();
  fireEvent.click(await screen.findByText("Наконечник кольцевой 6 мм"));
  const url = new URL(window.location.href);
  expect([url.searchParams.get("section"), url.searchParams.get("tab"), url.searchParams.get("q")]).toEqual(["references", "lug", "Наконечник кольцевой 6 мм"]);
});

it("section words find the menu section once something is typed, and an empty field stays short", async () => {
  serve([]);
  await mount(person({ shipping: "view", warehouse: "view", erpref: "view" }));
  press({ key: "k", code: "KeyK", ctrlKey: true });
  const input = await screen.findByRole("combobox");
  const titles = () => screen.getAllByRole("option").map((option) => option.querySelector(".palette-title")?.textContent);
  expect(titles()).toEqual(["Склад"]);
  fireEvent.change(input, { target: { value: "упаковка" } });
  expect(titles()).toEqual(expect.arrayContaining(["Отправки", "Приёмка с производства"]));
  expect(titles()).not.toContain("Отгрузка");
  fireEvent.change(input, { target: { value: "наконечники" } });
  expect(titles()).toEqual(["База данных → Наконечники"]);
  fireEvent.keyDown(input, { key: "Enter" });
  expect(window.location.search).toBe("?section=references&tab=lug");
  fireEvent.keyDown(document.body, { key: "k", code: "KeyK", ctrlKey: true });
  fireEvent.change(await screen.findByRole("combobox"), { target: { value: "оборудование" } });
  expect(titles()).toEqual(expect.arrayContaining(["Склад → Оборудование", "База данных → Оборудование операционное"]));
});


it.each([
  ["отправки", "Отправки", "view=data"],
  ["упаковано", "Доска: упаковано", "tab=packed"],
  ["журнал отправок", "Журнал отправок", "view=journal"],
  ["журнал отгрузки", "Журнал отправок", "view=journal"],
  ["позиции отправок", "Позиции отправок", "view=positions"],
  ["все позиции", "Позиции отправок", "view=positions"],
])("«%s» → «%s»: the command opens the intake view of that name", async (typed, label, target) => {
  serve([]);
  render(<CommandPalette principal={person({ shipping: "view" })} />);
  press({ key: "k", code: "KeyK", ctrlKey: true });
  const input = await screen.findByRole("combobox");
  fireEvent.change(input, { target: { value: typed } });
  expect(screen.getAllByRole("option")[0].querySelector(".palette-title")?.textContent).toBe(label);
  fireEvent.keyDown(input, { key: "Enter" });
  expect(window.location.search).toBe(`?section=intake&${target}`);
});

it("«Заказчики» is found by its name with a shipping key, and not offered without one", async () => {
  serve([]);
  const titles = () => screen.queryAllByRole("option").map((option) => option.querySelector(".palette-title")?.textContent);
  const { unmount } = render(<CommandPalette principal={person({ shipping_goods: "view" })} />);
  press({ key: "k", code: "KeyK", ctrlKey: true });
  const input = await screen.findByRole("combobox");
  fireEvent.change(input, { target: { value: "заказчики" } });
  expect(titles()).toEqual(["Заказчики"]);
  fireEvent.keyDown(input, { key: "Enter" });
  expect(window.location.search).toBe("?section=customers");
  unmount();
  render(<CommandPalette principal={person({ warehouse: "edit", erpref: "edit" })} />);
  press({ key: "k", code: "KeyK", ctrlKey: true });
  fireEvent.change(await screen.findByRole("combobox"), { target: { value: "заказчики" } });
  expect(titles()).not.toContain("Заказчики");
});

it("every reference tab is offered from the screen registry and opens with Enter", async () => {
  serve([]);
  render(<CommandPalette principal={person({}, "admin")} />);
  for (const tab of REFERENCE_TAB_GROUPS.flatMap((group) => group.tabs)) {
    press({ key: "k", code: "KeyK", ctrlKey: true });
    const input = await screen.findByRole("combobox");
    fireEvent.change(input, { target: { value: tab.label } });
    const option = screen.getByText(`База данных → ${tab.label}`).closest('[role="option"]')!;
    fireEvent.mouseMove(option);
    fireEvent.keyDown(input, { key: "Enter" });
    expect(new URLSearchParams(window.location.search).get("tab")).toBe(tab.id);
  }
});

it.each(["erpref", "erptctpl"] as const)("reference jumps respect the individual %s key", async (permission) => {
  serve([]);
  await mount(person({ [permission]: "view" }));
  press({ key: "k", code: "KeyK", ctrlKey: true });
  fireEvent.change(await screen.findByRole("combobox"), { target: { value: "База данных" } });
  for (const tab of REFERENCE_TAB_GROUPS.flatMap((group) => group.tabs)) {
    expect(Boolean(screen.queryByText(`База данных → ${tab.label}`))).toBe(referenceTabKey(tab.id) === permission);
  }
});

it.each([
  ["Отгрузки", "Отгрузка → ОТГ-9", "intake", { tab: "journal", q: "ОТГ-9" }],
  ["Задания цеха", "Задания цеха → ПЗ-9", "production", { task: "task-9" }],
  ["Техкарты", "Техкарты → 591К.3", "techcards", { project: "591К.3", card: "card-9" }],
  ["Оборудование", "База данных → Оборудование операционное", "references", { tab: "ob", equipment: "unit-9" }],
] as const)("renders %s with its place and navigates there", async (group, subtitle, section, params) => {
  serve([{ group, title: "Найденная запись", subtitle, section, params }]);
  await mount(person({}, "admin"));
  press({ key: "k", code: "KeyK", ctrlKey: true });
  fireEvent.change(await screen.findByRole("combobox"), { target: { value: "запись" } });
  expect(await screen.findByRole("group", { name: group })).toHaveTextContent(subtitle);
  fireEvent.click(screen.getByText("Найденная запись"));
  const actual = new URLSearchParams(window.location.search);
  expect(actual.get("section")).toBe(section);
  for (const [key, value] of Object.entries(params)) expect(actual.get(key)).toBe(value);
});


it("searches the same capability-gated sections as the sidebar", async () => {
  serve([]);
  // «Наладка оборудования» needs the integration (capability) and the `eqsetup` section, as in the sidebar.
  const { unmount } = render(<CommandPalette principal={person({})} capabilities={{ equipmentSetup: true }} />);
  press({ key: "k", code: "KeyK", ctrlKey: true });
  fireEvent.change(await screen.findByRole("combobox"), { target: { value: "Наладка оборудования" } });
  expect(screen.queryByText("Наладка оборудования")).toBeNull();
  unmount();
  render(<CommandPalette principal={person({ eqsetup: "view" })} capabilities={{ equipmentSetup: true }} />);
  press({ key: "k", code: "KeyK", ctrlKey: true });
  fireEvent.change(await screen.findByRole("combobox"), { target: { value: "Наладка оборудования" } });
  fireEvent.click(screen.getByText("Наладка оборудования"));
  expect(new URLSearchParams(window.location.search).get("section")).toBe("equipmentsetup");
});


// SHELL-06…07 (walk 08.12.2026): Enter opens what was typed, never the first unrelated row.
const titlesOf = () => screen.getAllByRole("option").map((option) => option.querySelector(".palette-title")?.textContent);

it("a section named by the query leads the data rows and opens with Enter", async () => {
  serve([
    { group: "База данных", title: "RG1.37", subtitle: "База данных → Коаксиальные кабели", section: "references", params: { tab: "cab_coax" }, rank: 2 },
    { group: "Сотрудники", title: "Кузнецов Игорь", subtitle: "Склад", section: "staff", params: { user: "1" }, rank: 2 },
  ]);
  await mount(person({}, "admin"));
  press({ key: "k", code: "KeyK", ctrlKey: true });
  const input = await screen.findByRole("combobox");
  fireEvent.change(input, { target: { value: "склад" } });
  await screen.findByText("RG1.37");
  expect(titlesOf()[0]).toBe("Склад");
  expect(screen.getAllByRole("group")[0]).toHaveAccessibleName("Разделы");
  fireEvent.keyDown(input, { key: "Enter" });
  expect(window.location.search).toBe("?section=stock");
});

it("«проекты» opens the «Проекты» section, not «Внутренние проекты»", async () => {
  serve([]);
  await mount(person({}, "admin"));
  press({ key: "k", code: "KeyK", ctrlKey: true });
  const input = await screen.findByRole("combobox");
  fireEvent.change(input, { target: { value: "проекты" } });
  expect(titlesOf().slice(0, 2)).toEqual(["Проекты", "Внутренние проекты"]);
  fireEvent.keyDown(input, { key: "Enter" });
  expect(window.location.search).toBe("?section=projects");
});

it("a row named exactly as typed beats the rows that only mention it", async () => {
  // The server's order is reversed here on purpose: the palette itself puts the exact name first.
  serve(([
    { group: "Проекты", title: "614К.1", subtitle: "Проект", section: "projects", params: { project: "614К.1" }, rank: 0 },
    { group: "Строки закупки", title: "SM-10 · Провод", subtitle: "614К.1", section: "procurement", params: { tab: "sheet", q: "SM-10" }, rank: 2 },
  ] as SearchResult[]).reverse());
  await mount(person({}, "admin"));
  press({ key: "k", code: "KeyK", ctrlKey: true });
  const input = await screen.findByRole("combobox");
  fireEvent.change(input, { target: { value: "614К.1" } });
  await screen.findByText("SM-10 · Провод");
  expect(titlesOf()[0]).toBe("614К.1");
  fireEvent.keyDown(input, { key: "Enter" });
  expect(new URLSearchParams(window.location.search).get("project")).toBe("614К.1");
});

it("a query typed on the other layout finds the section and says what the rows are for", async () => {
  serve([{ group: "База данных", title: "RG1.37", subtitle: "", section: "references", params: { tab: "cab_coax" }, rank: 2 }],
    { variants: ["склад"], shown_for: "склад" });
  await mount(person({}, "admin"));
  press({ key: "k", code: "KeyK", ctrlKey: true });
  const input = await screen.findByRole("combobox");
  fireEvent.change(input, { target: { value: "crkfl" } });
  expect(await screen.findByText("По «crkfl» ничего нет — показано по «склад»")).toBeInTheDocument();
  expect(titlesOf()[0]).toBe("Склад");
  fireEvent.keyDown(input, { key: "Enter" });
  expect(window.location.search).toBe("?section=stock");
});

async function typeQuery(principal: Principal, value: string, results: SearchResult[] = [], extra: { variants?: string[]; shown_for?: string | null } = {}) {
  serve(results, extra);
  await mount(principal);
  press({ key: "k", code: "KeyK", ctrlKey: true });
  const input = await screen.findByRole("combobox");
  fireEvent.change(input, { target: { value } });
  return input;
}

it("SH-05: what was typed leads the other-layout readings", async () => {
  // «RG» read on the other layout is «кп»: the sections of that reading come after the RG rows, never first.
  await typeQuery(person({}, "admin"), "RG", [
    { group: "Склад", title: "RG-316 · лот", subtitle: "", section: "stock", params: { q: "RG-316" }, rank: 2 },
  ], { variants: ["кп"], shown_for: null });
  await screen.findByText("RG-316 · лот");
  const titles = screen.getAllByRole("option").map((option) => option.querySelector(".palette-title")?.textContent);
  // The «кп» reading (Запросы КП, Закупка) is not offered while «RG» itself found rows.
  expect(titles[0]).toBe("База данных → Коаксиальные кабели");
  expect(titles).not.toContain("Запросы КП");
  expect(titles).not.toContain("Закупка");
});

it("SH-06: word forms and personal commands are found", async () => {
  const user = person({ newrequest: "edit", myrequests: "edit", requests: "edit" });
  for (const [typed, expected] of [["заявка", "Оформить заявку"], ["заявку", "Мои заявки"], ["пароль", "Моя карточка"], ["моя карточка", "Моя карточка"]] as const) {
    cleanup();
    await typeQuery(user, typed);
    const titles = screen.getAllByRole("option").map((option) => option.querySelector(".palette-title")?.textContent);
    expect(titles, typed).toContain(expected);
  }
});

it("the arrow keeps the active row in view; the mouse does not scroll", async () => {
  const scroll = vi.fn();
  Element.prototype.scrollIntoView = scroll;
  const rows = Array.from({ length: 30 }, (_, i) => ({ group: "Склад", title: `Лот ${i}`, subtitle: "", section: "stock", params: {}, rank: 2 }));
  const input = await typeQuery(person({ warehouse: "view" }), "лот", rows);
  await screen.findByText("Лот 29");
  scroll.mockClear();
  fireEvent.keyDown(input, { key: "ArrowDown" });
  await waitFor(() => expect(scroll).toHaveBeenCalledTimes(1));
  expect((scroll.mock.instances[0] as HTMLElement).id).toBe(screen.getByRole("combobox").getAttribute("aria-activedescendant"));
  scroll.mockClear();
  fireEvent.mouseMove(screen.getByText("Лот 7"));
  expect(screen.getByText("Лот 7").closest("[role=option]")).toHaveAttribute("aria-selected", "true");
  expect(scroll).not.toHaveBeenCalled();
});

it("an arrow pressed the moment the answer is drawn scrolls to the row it picked, not to the first one", async () => {
  // The answer is committed and its effects are not run yet (React runs them in a later task): a MutationObserver callback
  // is the microtask in between — the moment a fast hand (or a busy machine) presses the arrow.
  const scroll = vi.fn();
  Element.prototype.scrollIntoView = scroll;
  const rows = Array.from({ length: 30 }, (_, i) => ({ group: "Склад", title: `Лот ${i}`, subtitle: "", section: "stock", params: {}, rank: 2 }));
  const input = await typeQuery(person({ warehouse: "view" }), "лот", rows);
  const pressed = new Promise<void>((done) => {
    const watch = new MutationObserver(() => {
      if (!document.getElementById("palette-r29")) return;
      watch.disconnect();
      fireEvent.keyDown(input, { key: "ArrowDown" });
      done();
    });
    watch.observe(document.body, { childList: true, subtree: true });
  });
  await pressed;
  await waitFor(() => expect(input.getAttribute("aria-activedescendant")).toBe("palette-r1"));
  await waitFor(() => expect(scroll).toHaveBeenCalled());
  expect(scroll.mock.instances.map((row) => (row as HTMLElement).id)).toEqual(["palette-r1"]);
});

it("the second «Закупка» is the one scrolled to and named by aria-activedescendant", async () => {
  const scroll = vi.fn();
  Element.prototype.scrollIntoView = scroll;
  const input = await typeQuery(person({ procurement: "view" }), "закупка");
  const ids = screen.getAllByRole("option").map((option) => option.id);
  expect(new Set(ids).size).toBe(ids.length);
  const second = screen.getAllByRole("option").findIndex((option) => option.querySelector(".palette-title")?.textContent === "Закупка" && option.textContent?.includes("Справочники"));
  for (let step = 0; step < second; step++) fireEvent.keyDown(input, { key: "ArrowDown" });
  await waitFor(() => expect(input.getAttribute("aria-activedescendant")).toBe(ids[second]));
  expect((scroll.mock.instances.at(-1) as HTMLElement).id).toBe(ids[second]);
});

it("«crk» typed for «скл» finds «Склад» though part numbers match it as typed", async () => {
  await typeQuery(person({ warehouse: "view" }), "crk", [
    { group: "Склад", title: "CRK-100 · лот", subtitle: "", section: "stock", params: { q: "CRK-100" }, rank: 2 },
  ], { variants: ["скл"], shown_for: null });
  await screen.findByText("CRK-100 · лот");
  expect(screen.getAllByRole("option").map((option) => option.querySelector(".palette-title")?.textContent)).toContain("Склад");
});

it("a word form ranks below an exact name", async () => {
  await typeQuery(person({ requests: "edit", myrequests: "edit", newrequest: "edit" }), "мои заявки");
  expect(titlesOf()[0]).toBe("Мои заявки");
  cleanup();
  await typeQuery(person({ requests: "edit", myrequests: "edit", newrequest: "edit" }), "заявки");
  expect(titlesOf().indexOf("Реестр заявок")).toBeLessThan(titlesOf().indexOf("Оформить заявку"));
});

it("two sections of one name say where each one is", async () => {
  await typeQuery(person({ procurement: "view" }), "закупка");
  const rows = screen.getAllByRole("option").filter((option) => option.querySelector(".palette-title")?.textContent === "Закупка");
  expect(rows.map((row) => row.querySelector(".palette-sub")?.textContent).sort()).toEqual(["Перейти · Снабжение", "Перейти · Справочники"]);
});
