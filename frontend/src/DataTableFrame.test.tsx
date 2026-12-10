import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DataTable, TableFrameContext, type DataColumn } from "./DataTable";

/* Стандарт списка (PRINCIPLES §4, «База данных» RD8 10.12.2026): одна строка инструментов в одном порядке, пустые и почти
   пустые колонки, строка под списком. */

type Row = { id: string; name: string; note: string; rare: string; supplier: string; size: string };

const rows: Row[] = Array.from({ length: 40 }, (_, index) => ({
  id: `r${index}`, name: `Запись ${index + 1}`, note: "", rare: index === 0 ? "редкое" : "", supplier: index === 0 ? "ООО Поставщик" : "",
  size: String(index % 5),
}));
const columns: DataColumn<Row>[] = [
  { key: "name", title: "Наименование", value: (row) => row.name },
  { key: "size", title: "Размер, мм", numeric: true, value: (row) => row.size },
  { key: "note", title: "Примечание", value: (row) => row.note },
  { key: "rare", title: "Редкая колонка", value: (row) => row.rare },
  { key: "supplier", title: "Поставщик", value: (row) => row.supplier },
];

afterEach(() => { cleanup(); localStorage.clear(); });

function list(extra: Partial<Parameters<typeof DataTable<Row>>[0]> = {}) {
  return <DataTable label="Записи" rows={rows} columns={columns} rowKey={(row) => row.id} storageKey="test:frame" exportName="Записи" frame blocks
    presets={[{ label: "Без размера", test: (row) => row.size === "0" }]} sortHint="размер, затем наименование"
    primary={<button type="button" className="primary small">+ Запись</button>}
    columnTools={<button type="button" className="secondary small">+ Столбец</button>} {...extra} />;
}

describe("DataTable `frame`", () => {
  it("lays one toolbar out in the standard order: search · chips · «Колонки» · «Excel ▾» · «+ Запись» last", () => {
    render(list());
    const bar = document.querySelector(".dt-frame-bar") as HTMLElement;
    const order = within(bar).getAllByRole("button").map((button) => button.textContent);
    expect(order).toEqual(["Все · 40", "Без размера · 8", "Колонки", "Excel ▾", "+ Запись"]);
    expect(within(bar).getByRole("searchbox")).toHaveAttribute("data-scan-target");
    expect(bar.firstElementChild).toHaveClass("table-search");
    // «+ Столбец» is in «Колонки», not in the toolbar
    expect(within(bar).queryByRole("button", { name: "+ Столбец" })).toBeNull();
    fireEvent.click(within(bar).getByRole("button", { name: "Колонки" }));
    expect(screen.getByRole("button", { name: "+ Столбец" })).toBeInTheDocument();
  });

  it("does not show or offer a column empty in every row, hides an almost empty one by default, keeps supply", () => {
    render(list());
    const heads = screen.getAllByRole("columnheader").map((head) => head.textContent?.replace(/[▲▼]/g, "").trim());
    expect(heads).toEqual(["Наименование", "Размер, мм", "Поставщик"]);
    fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
    const offered = within(screen.getByRole("group", { name: "Показывать колонки" })).getAllByRole("checkbox").map((box) => box.closest("label")?.textContent);
    expect(offered).toContain("Редкая колонка"); // 1 of 40 — hidden, still in «Колонки»
    expect(offered).not.toContain("Примечание"); // empty everywhere — nowhere
  });

  it("shows a hidden almost-empty column when a search finds the row whose value is in it", () => {
    render(list());
    const heads = () => screen.getAllByRole("columnheader").map((head) => head.textContent?.replace(/[▲▼]/g, "").trim());
    expect(heads()).not.toContain("Редкая колонка");
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "редкое" } });
    expect(heads()).toContain("Редкая колонка");
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "" } });
    expect(heads()).not.toContain("Редкая колонка");
  });

  it("keeps every column of a short list (a few rows say little by their gaps)", () => {
    render(list({ rows: rows.slice(0, 5) }));
    expect(screen.getAllByRole("columnheader").map((head) => head.textContent)).toContain("Примечание");
  });

  it("says under the list how many a search left, the order of the rows and that a row opens the record", () => {
    render(list({ onRowClick: () => undefined }));
    const foot = () => (document.querySelector(".dt-frame-foot") as HTMLElement).textContent;
    expect(foot()).toBe("порядок: размер, затем наименование · щелчок по строке открывает запись");
    fireEvent.click(screen.getByRole("button", { name: "Без размера · 8" }));
    expect(foot()).toMatch(/^Найдено 8 из 40 · порядок/);
  });

  it("puts the screen's file actions into «Excel ▾» after the list's own export", () => {
    const upload = vi.fn();
    render(<TableFrameContext.Provider value={{ exportItems: [{ label: "Загрузить исправленную…", onSelect: upload }] }}>{list()}</TableFrameContext.Provider>);
    fireEvent.click(screen.getByRole("button", { name: /^Excel/ }));
    expect(screen.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Выгрузить в Excel — как на экране", "Загрузить исправленную…"]);
    fireEvent.click(screen.getByRole("menuitem", { name: "Загрузить исправленную…" }));
    expect(upload).toHaveBeenCalledTimes(1);
  });

  it("makes the search the scan target: a key with nothing focused lands in it, a key in a field does not", () => {
    render(<><input aria-label="Другое поле" />{list()}</>);
    (document.activeElement as HTMLElement | null)?.blur();
    fireEvent.keyDown(document.body, { key: "5" });
    expect(document.activeElement).toBe(screen.getByRole("searchbox"));
    screen.getByLabelText("Другое поле").focus();
    fireEvent.keyDown(screen.getByLabelText("Другое поле"), { key: "7" });
    expect(document.activeElement).toBe(screen.getByLabelText("Другое поле"));
  });

  it("leaves a list without `frame` as it was: chips under the toolbar, a plain «Excel»", () => {
    render(list({ frame: false }));
    expect(document.querySelector(".dt-frame-bar")).toBeNull();
    expect(screen.getByRole("button", { name: "Excel" })).toBeInTheDocument();
    expect(screen.getAllByRole("columnheader").map((head) => head.textContent)).toContain("Примечание");
  });
});
