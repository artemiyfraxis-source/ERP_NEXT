// @ts-ignore — типы node в проекте не подключены, таблицы стилей читаются напрямую из src
import { readFileSync } from "node:fs";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DataTable, type DataColumn, type DataTableProps } from "./DataTable";

/* Общие правила таблиц на любом экране (обход 26.12.2026, полоса F01): широкая таблица блоками едет за пальцем, на
   телефоне карточки по ширине экрана, пустой отбор так и называется, чипы умеют считать группы. */

declare const process: { cwd(): string };
const css = (name: string) => readFileSync(`${process.cwd()}/src/${name}`, "utf8") as string;

type Part = { id: string; name: string; maker: string; order: string };
const rows: Part[] = [
  { id: "a", name: "Разъём XH", maker: "JST", order: "1" },
  { id: "b", name: "Разъём PH", maker: "JST", order: "1" },
  { id: "c", name: "Контакт", maker: "Molex", order: "2" },
];
const columns: DataColumn<Part>[] = [
  { key: "name", title: "Наименование", value: (row) => row.name },
  { key: "maker", title: "Производитель", value: (row) => row.maker, filter: true },
];
const table = (extra: Partial<DataTableProps<Part>> = {}) => <DataTable label="Детали" rows={rows} columns={columns} rowKey={(row) => row.id}
  emptyText="Деталей ещё нет — добавьте первую." {...extra} />;
const search = (value: string) => fireEvent.change(screen.getByRole("searchbox"), { target: { value } });

afterEach(() => { window.localStorage.clear(); vi.restoreAllMocks(); });

describe("nothing found is not an empty list", () => {
  it("keeps the screen's own words for a list without rows, and «Загрузка…» while it loads", () => {
    const { rerender } = render(table({ rows: [] }));
    expect(screen.getByText("Деталей ещё нет — добавьте первую.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Сбросить" })).toBeNull();
    search("zzz");
    expect(screen.getByText("Деталей ещё нет — добавьте первую.")).toBeInTheDocument();
    rerender(table({ rows: [], loading: true }));
    expect(screen.getByText("Загрузка…")).toBeInTheDocument();
  });

  it.each([["table", {}], ["blocks", { blocks: true }], ["cards", { cards: (row: Part) => <b>{row.name}</b> }]] as const)(
    "says a search found nothing and «Сбросить» brings the rows back (%s)", (_, extra) => {
      render(table(extra));
      search("zzz");
      expect(screen.getByText("Ничего не найдено — измените поиск")).toBeInTheDocument();
      expect(screen.queryByText(/Деталей ещё нет/)).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "Сбросить" }));
      expect(screen.getByRole("searchbox")).toHaveValue("");
      expect(screen.getByText("Контакт")).toBeInTheDocument();
    });

  it("names the filters when they are what hid the rows", () => {
    const { rerender } = render(table());
    fireEvent.click(screen.getByRole("button", { name: "Фильтры" }));
    fireEvent.change(screen.getByRole("combobox", { name: "Фильтр: Производитель" }), { target: { value: "Molex" } });
    search("XH");
    expect(screen.getByText("Ничего не найдено — измените поиск или фильтры")).toBeInTheDocument();
    search("");
    rerender(table({ rows: rows.slice(0, 2) })); // the filtered maker went away with a reload
    expect(screen.getByText("Ничего не найдено — измените фильтры")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Сбросить" }));
    expect(screen.getByText("Разъём XH")).toBeInTheDocument();
  });

  it("names the chip that hides what the search found; «Показать все» takes off the chip, not the search", () => {
    render(table({ presets: [{ label: "Molex", test: (row) => row.maker === "Molex" }], defaultPreset: "Molex" }));
    search("XH");
    expect(screen.getByText("В отборе «Molex» ничего нет")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Показать все" }));
    expect(screen.getByRole("searchbox")).toHaveValue("XH");
    expect(screen.getByText("Разъём XH")).toBeInTheDocument();
    expect(screen.queryByText("Контакт")).toBeNull();
  });

  it("keeps the screen's words for the list as it opens: its default chip leaves nothing and nobody searched", () => {
    render(table({ presets: [{ label: "С отклонениями", test: () => false }, { label: "Molex", test: () => false }], defaultPreset: "С отклонениями", emptyText: "Отклонений нет: задания идут по плану" }));
    expect(screen.getByText("Отклонений нет: задания идут по плану")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Показать все" })).toBeNull();
    search("XH"); // now the person asked: the chip hides what was found
    expect(screen.getByText("В отборе «С отклонениями» ничего нет")).toBeInTheDocument();
    search("");
    expect(screen.getByText("Отклонений нет: задания идут по плану")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /^Molex · 0/ }));
    expect(screen.getByText("В отборе «Molex» ничего нет")).toBeInTheDocument();
  });

  it("adds the screen's own next step under the common words, never under an empty list", () => {
    const { rerender } = render(table({ emptyHint: "«Проверить артикул» покажет корпус." }));
    search("zzz");
    expect(screen.getByText("Ничего не найдено — измените поиск")).toBeInTheDocument();
    expect(screen.getByText("«Проверить артикул» покажет корпус.")).toBeInTheDocument();
    rerender(table({ rows: [], emptyHint: "«Проверить артикул» покажет корпус." }));
    expect(screen.queryByText("«Проверить артикул» покажет корпус.")).toBeNull();
  });

  it("speaks only for the rows it has when the server has more", () => {
    const onSearch = vi.fn();
    const { rerender } = render(table({ onSearch, searchButton: "Проверить артикул" }));
    search("zzz");
    expect(screen.getByText("Среди показанных ничего не найдено — нажмите «Проверить артикул» или измените поиск")).toBeInTheDocument();
    rerender(table({ countText: (shown) => `Показано ${shown} из 900` }));
    expect(screen.getByText("Среди показанных ничего не найдено — измените поиск")).toBeInTheDocument();
  });
});

describe("chips count", () => {
  const presets = [{ label: "JST", test: (row: Part) => row.maker === "JST" }];
  const chips = () => [...document.querySelectorAll(".calendar-chip")].map((chip) => chip.textContent);
  it("rows by default, the groups of `presetCountBy` when the screen asks", () => {
    const { rerender } = render(table({ presets }));
    expect(chips()).toEqual(["Все · 3", "JST · 2"]);
    rerender(table({ presets, presetCountBy: (row) => row.order }));
    expect(chips()).toEqual(["Все · 2", "JST · 1"]);
  });
});

describe("a block table wider than the screen", () => {
  beforeEach(() => {
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(300);
    vi.spyOn(HTMLElement.prototype, "getClientRects").mockReturnValue([{}] as unknown as DOMRectList); // jsdom has no layout
  });
  const wide = (extra: Partial<DataTableProps<Part>> = {}) => render(table({ blocks: true, columns: columns.map((column) => ({ ...column, width: 500 })), ...extra }));
  const wrap = () => document.querySelector<HTMLElement>(".table-wrap.dt-scroll-x")!;
  const bar = () => wrap().querySelector<HTMLElement>(".dt-hscroll")!;
  const finger = (type: "pointerDown" | "pointerMove" | "pointerUp" | "pointerCancel", x: number, y: number, target: Element = wrap().querySelector("td")!, pointerType = "touch") =>
    fireEvent[type](target, { pointerId: 1, isPrimary: true, pointerType, clientX: x, clientY: y });

  it("has no inline width — cards on a phone take the screen, a wide table its own `--dt-table-width`", () => {
    wide();
    const inner = wrap().querySelector("table")!;
    expect(inner.style.width).toBe("");
    expect(inner.style.getPropertyValue("--dt-table-width")).toBe("1000px");
    expect(css("styles.css")).toContain(".data-table.dt-blocks table.grid.wide.dt-fixed { width: var(--dt-table-width, 100%); }");
    const phone = css("responsive.css");
    expect(phone).toContain(".data-table.dt-cards.dt-blocks > .table-wrap > table.grid.wide.dt-fixed { width: 100%; transform: none; }");
    expect(phone).toContain(".data-table.dt-cards.dt-blocks > .table-wrap > .dt-hscroll { display: none; }");
  });

  it("goes with a finger drawn sideways", () => {
    wide();
    finger("pointerDown", 200, 100);
    finger("pointerMove", 195, 101); // not yet a direction
    expect(bar().scrollLeft).toBe(0);
    finger("pointerMove", 120, 104);
    expect(bar().scrollLeft).toBe(80);
    finger("pointerMove", 150, 160); // once it went sideways, it stays with the table
    expect(bar().scrollLeft).toBe(50);
    finger("pointerUp", 150, 160);
    finger("pointerMove", 20, 160);
    expect(bar().scrollLeft).toBe(50);
  });

  it("leaves an up-and-down move, a mouse and the browser's own gesture alone", () => {
    wide();
    finger("pointerDown", 200, 100);
    finger("pointerMove", 196, 140);
    finger("pointerMove", 100, 140);
    expect(bar().scrollLeft).toBe(0);
    finger("pointerDown", 200, 100, undefined, "mouse");
    finger("pointerMove", 100, 100, undefined, "mouse");
    expect(bar().scrollLeft).toBe(0);
    finger("pointerDown", 200, 100);
    finger("pointerCancel", 200, 100);
    finger("pointerMove", 100, 100);
    expect(bar().scrollLeft).toBe(0);
    expect(css("styles.css")).toMatch(/\.dt-scroll-x \{ touch-action: pan-y pinch-zoom; \}/);
  });

  it("leaves a finger inside a field to the field", () => {
    wide({ columns: [{ key: "name", title: "Наименование", value: (row) => row.name, width: 1000, render: () => <input aria-label="Поле" /> }] });
    const field = screen.getAllByLabelText("Поле")[0];
    finger("pointerDown", 200, 100, field);
    finger("pointerMove", 100, 100, field);
    expect(bar().scrollLeft).toBe(0);
  });
});

describe("phone rules of the shared sheets", () => {
  const phoneOf = (sheet: string) => sheet.split("@media (max-width: 720px)").slice(1).join("\n");
  it("shows a column's name at the cells of a group row", () => {
    expect(phoneOf(css("responsive.css"))).toMatch(/\.group-row\.dt-group-cells > td:not\(\.key\)::before \{ content: attr\(data-label\); \}/);
  });
  it("lets a «Состав» card grow with its fields", () => {
    expect(phoneOf(css("responsive.css"))).toMatch(/\.kit-sostav > table\.grid > tbody > tr:nth-child\(n\) \{\s*display: grid; height: auto;/);
  });
});

describe("«Колонки» and the stage menu", () => {
  it("wraps a long column name and scrolls the list down, not sideways", () => {
    render(table());
    fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
    expect(document.querySelector(".column-scroll > ol.column-list > li")).not.toBeNull();
    const sheet = css("styles.css");
    expect(sheet).toMatch(/^\.column-item \.check-inline \{[^}]*white-space: normal;/m);
    expect(sheet).toMatch(/^\.column-scroll \{ max-height: [^;]*; overflow: auto; \}/m);
    expect(sheet).not.toMatch(/^\.column-list \{[^}]*max-height/m);
  });
  it("keeps «Поставить» whole beside a long reason, and a menu not yet placed out of the page's width", () => {
    const sheet = css("styles.css");
    expect(sheet).toMatch(/^\.psm-reason > button \{ flex: none; white-space: nowrap; \}/m);
    expect(sheet).toMatch(/^\.psm-reason \{ display: flex; align-items: flex-end;/m);
    expect(sheet).toMatch(/^\.proj-status-menu\[style\*="visibility: hidden"\] \{ position: fixed;/m);
  });
});
