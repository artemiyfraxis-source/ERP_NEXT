import { cleanup, act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DataTable, columnClass, compareCells, excelSafe, matchesWords, moveKey, orderColumns, readSaved, searchHint, tableText, type DataColumn } from "./DataTable";

interface Row { id: string; name: string; supplier: string; qty: number; status: string }

const rows: Row[] = [
  { id: "1", name: "Разъём JST XH", supplier: "Чип и Дип", qty: 10, status: "В пути" },
  { id: "2", name: "Провод МГТФ 0,12", supplier: "Кабель-Торг", qty: 2, status: "Принято" },
  { id: "3", name: "Разъём Molex", supplier: "Кабель-Торг", qty: 100, status: "В пути" },
];

const columns: DataColumn<Row>[] = [
  { key: "name", title: "Наименование", value: (row) => row.name },
  { key: "supplier", title: "Поставщик", value: (row) => row.supplier, filter: true },
  { key: "qty", title: "Кол-во", value: (row) => row.qty, numeric: true },
  { key: "status", title: "Статус", value: (row) => row.status, hidden: true },
];

function names() {
  return screen.getAllByRole("row").slice(1).map((row) => within(row).queryAllByRole("cell").map((cell) => cell.textContent).join("|"));
}

afterEach(() => { cleanup(); window.localStorage.clear(); vi.restoreAllMocks(); });

it("runs filtered actions on all matching rows beyond the page, respecting search and column filters", async () => {
  const run = vi.fn();
  render(<DataTable rows={rows} columns={columns} rowKey={(row) => row.id} pageSize={1}
    filteredActions={[{ label: "Печатать список", run }]} />);
  expect(screen.getAllByRole("row")).toHaveLength(2);
  fireEvent.click(screen.getByRole("button", { name: "Печатать список" }));
  expect(run).toHaveBeenLastCalledWith(rows);
  await act(async () => {});
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "Разъём" } });
  fireEvent.click(screen.getByRole("button", { name: "Фильтры" }));
  fireEvent.change(screen.getByRole("combobox", { name: "Фильтр: Поставщик" }), { target: { value: "Кабель-Торг" } });
  fireEvent.click(screen.getByRole("button", { name: "Печатать список" }));
  expect(run).toHaveBeenLastCalledWith([rows[2]]);
  await act(async () => {});
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "ничего" } });
  expect(screen.getByRole("button", { name: "Печатать список" })).toBeDisabled();
});

it("exports opted-in hidden columns with filtered rows while ordinary hidden columns stay omitted", async () => {
  let blob: Blob | null = null;
  vi.spyOn(URL, "createObjectURL").mockImplementation((value) => { blob = value as Blob; return "blob:x"; });
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
  render(<DataTable rows={rows} columns={columns.map((column) => column.key === "supplier" ? { ...column, hidden: true, export: true } : column)}
    rowKey={(row) => row.id} exportName="test" pageSize={1} />);
  expect(screen.queryByRole("columnheader", { name: "Поставщик" })).not.toBeInTheDocument();
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "Кабель-Торг" } });
  fireEvent.click(screen.getByRole("button", { name: "Excel" }));
  const text = new TextDecoder("utf-16le").decode(await blob!.arrayBuffer());
  expect(text).toBe("Наименование\tПоставщик\tКол-во\r\nПровод МГТФ 0,12\tКабель-Торг\t2\r\nРазъём Molex\tКабель-Торг\t100\r\n");
});

it.each([false, true])("group labels receive searched and filtered rows, cards=%s", (cards) => {
  const groupLabel = vi.fn((name: string, _group: Row[], filtered: Row[]) => `${name}: ${filtered.length}`);
  render(<DataTable rows={rows} columns={columns} rowKey={(row) => row.id} groupBy={(row) => row.supplier} groupLabel={groupLabel}
    groupCards cards={cards ? (row) => <span>{row.name}</span> : undefined} />);
  expect(groupLabel.mock.calls.every(([, , filtered]) => filtered.length === 3)).toBe(true);
  groupLabel.mockClear();
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "Molex" } });
  expect(groupLabel).toHaveBeenCalled();
  expect(groupLabel.mock.calls.every(([, , filtered]) => filtered.length === 1 && filtered[0].id === "3")).toBe(true);
  groupLabel.mockClear();
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: "Фильтры" }));
  groupLabel.mockClear();
  fireEvent.change(screen.getByRole("combobox", { name: "Фильтр: Поставщик" }), { target: { value: "Чип и Дип" } });
  expect(groupLabel.mock.calls.every(([, , filtered]) => filtered.length === 1 && filtered[0].id === "1")).toBe(true);
});

it("keeps grouped cards flat unless groupCards explicitly opts in, with independent header controls", () => {
  const opened = vi.fn();
  const props = { rows, columns, rowKey: (row: Row) => row.id, groupBy: (row: Row) => row.supplier,
    groupLabel: (name: string) => <label><input type="checkbox" aria-label={`Решение ${name}`} />{name}</label>,
    cards: (row: Row) => <button type="button" onClick={() => opened(row.id)}>{row.name}</button> };
  const page = render(<DataTable {...props} />);
  expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  expect(screen.getAllByRole("button").filter((button) => rows.some((row) => row.name === button.textContent))).toHaveLength(3);
  page.rerender(<DataTable {...props} groupCards />);
  expect(page.container.querySelectorAll(".dt-card-group-title")).toHaveLength(2);
  expect(page.container.querySelectorAll(".dt-card-grid > button")).toHaveLength(3);
  const decision = screen.getByRole("checkbox", { name: "Решение Кабель-Торг" });
  expect(decision.closest("button")).toBeNull();
  decision.focus(); expect(decision).toHaveFocus();
  fireEvent.click(decision); expect(decision).toBeChecked(); expect(opened).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Разъём Molex" })); expect(opened).toHaveBeenCalledWith("3");
});

it("searches every word in any column, like SUPPLYMAP", () => {
  expect(matchesWords(["Разъём Molex", "Кабель-Торг"], "molex кабель")).toBe(true);
  expect(matchesWords(["Разъём Molex", "Кабель-Торг"], "molex чип")).toBe(false);
  expect(matchesWords(["x"], "  ")).toBe(true);
});

it("sorts numbers as numbers, text in Russian order, empties last", () => {
  expect([10, 2, 100].sort((a, b) => compareCells(a, b, true))).toEqual([2, 10, 100]);
  expect(["б", "", "А"].sort((a, b) => compareCells(a, b))).toEqual(["А", "б", ""]);
  expect(compareCells("1,5", "10", true)).toBeLessThan(0);
});

it("`emptiesLast`: a descending header sort keeps empty cells at the bottom; without it the order stays as before", () => {
  type Timed = { id: string; name: string; time: string };
  const timed: Timed[] = [{ id: "a", name: "Резка", time: "4" }, { id: "b", name: "Пайка", time: "" }, { id: "c", name: "Обжим", time: "12" }];
  const cols: DataColumn<Timed>[] = [{ key: "name", title: "Операция", value: (row) => row.name }, { key: "time", title: "Время", value: (row) => row.time, numeric: true }];
  const first = () => screen.getAllByRole("row").slice(1).map((row) => within(row).getAllByRole("cell")[0].textContent);
  const { unmount } = render(<DataTable rows={timed} columns={cols} rowKey={(row) => row.id} storageKey="empties-on" emptiesLast />);
  fireEvent.click(screen.getByRole("button", { name: /Время/ }));
  expect(first()).toEqual(["Резка", "Обжим", "Пайка"]);
  fireEvent.click(screen.getByRole("button", { name: /Время/ }));
  expect(first()).toEqual(["Обжим", "Резка", "Пайка"]);
  unmount();
  // Off by default: other ungrouped tables keep the old descending order (empties first).
  render(<DataTable rows={timed} columns={cols} rowKey={(row) => row.id} storageKey="empties-off" />);
  fireEvent.click(screen.getByRole("button", { name: /Время/ }));
  fireEvent.click(screen.getByRole("button", { name: /Время/ }));
  expect(first()).toEqual(["Пайка", "Обжим", "Резка"]);
});

it("exports the shown columns as a tab table", () => {
  expect(tableText(rows.slice(0, 1), columns.slice(0, 2))).toBe("Наименование\tПоставщик\r\nРазъём JST XH\tЧип и Дип\r\n");
});

it("filters by search, column value and preset, and sorts by the header", () => {
  render(
    <DataTable
      rows={rows}
      columns={columns}
      rowKey={(row) => row.id}
      label="Поставки"
      presets={[{ label: "В пути", test: (row) => row.status === "В пути" }]}
    />,
  );
  expect(screen.queryByText("Статус")).toBeNull(); // hidden by default
  fireEvent.change(screen.getByLabelText("Поиск: Поставки"), { target: { value: "разъём" } });
  expect(names()).toHaveLength(2);
  fireEvent.change(screen.getByLabelText("Фильтр: Поставщик"), { target: { value: "Кабель-Торг" } });
  expect(names()).toEqual(["Разъём Molex|Кабель-Торг|100"]);
  fireEvent.change(screen.getByLabelText("Поиск: Поставки"), { target: { value: "" } });
  fireEvent.change(screen.getByLabelText("Фильтр: Поставщик"), { target: { value: "" } });

  fireEvent.click(screen.getByRole("button", { name: "В пути · 2" }));
  expect(names()).toHaveLength(2);
  fireEvent.click(screen.getByRole("button", { name: "Все · 3" }));

  fireEvent.click(screen.getByRole("button", { name: "Кол-во" }));
  expect(names().map((line) => line.split("|")[2])).toEqual(["2", "10", "100"]);
  fireEvent.click(screen.getByRole("button", { name: "Кол-во ▲" }));
  expect(names().map((line) => line.split("|")[2])).toEqual(["100", "10", "2"]);
  expect(screen.getByText("Показано 3 из 3")).toBeTruthy();
});

it("runs a bulk action on the selected rows and clears the selection", async () => {
  const run = vi.fn();
  render(<DataTable rows={rows} columns={columns} rowKey={(row) => row.id} bulkActions={[{ label: "Взять в работу", run }]} />);

  fireEvent.click(screen.getByLabelText("Выбрать 1"));
  fireEvent.click(screen.getByLabelText("Выбрать 3"));
  fireEvent.click(await screen.findByRole("button", { name: "Взять в работу" }));

  expect(run).toHaveBeenCalledWith([rows[0], rows[2]]);
  await screen.findByLabelText("Выбрать все показанные");
  expect(screen.queryByText("Выбрано: 2")).toBeNull();
});

it("selects a range of rows with Shift+click and clears it the same way", () => {
  const run = vi.fn();
  render(<DataTable rows={rows} columns={columns} rowKey={(row) => row.id} bulkActions={[{ label: "Взять в работу", run }]} />);
  const checked = () => ["1", "2", "3"].map((id) => (screen.getByLabelText(`Выбрать ${id}`) as HTMLInputElement).checked);

  fireEvent.click(screen.getByLabelText("Выбрать 1"));
  fireEvent.click(screen.getByLabelText("Выбрать 3"), { shiftKey: true });
  expect(checked()).toEqual([true, true, true]);
  expect(screen.getByRole("toolbar")).toHaveTextContent("Выбрано: 3");

  fireEvent.click(screen.getByLabelText("Выбрать 2"));
  fireEvent.click(screen.getByLabelText("Выбрать 1"), { shiftKey: true });
  expect(checked()).toEqual([false, false, true]);
});

it("groups rows, opens a row detail and remembers hidden columns", () => {
  const { unmount } = render(
    <DataTable
      rows={rows}
      columns={columns}
      rowKey={(row) => row.id}
      storageKey="test"
      groupBy={(row) => row.supplier}
      renderDetail={(row) => <p>Карточка {row.name}</p>}
    />,
  );
  expect(screen.getByText("Кабель-Торг", { selector: "strong" })).toBeTruthy();
  fireEvent.click(screen.getByText("Провод МГТФ 0,12"));
  expect(screen.getByText("Карточка Провод МГТФ 0,12")).toBeTruthy();

  fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
  fireEvent.click(screen.getByLabelText("Поставщик"));
  unmount();
  render(<DataTable rows={rows} columns={columns} rowKey={(row) => row.id} storageKey="test" />);
  expect(screen.queryByRole("button", { name: "Поставщик" })).toBeNull();
});

it("counts chips over the searched rows when asked (SUPPLYMAP issFilterRender_), over all rows by default", () => {
  const rows = [
    { id: "1", name: "Разъём", status: "Новая" },
    { id: "2", name: "Болт", status: "Новая" },
    { id: "3", name: "Разъём угловой", status: "Готово" },
  ];
  const columns = [
    { key: "name", title: "Наименование", value: (row: typeof rows[number]) => row.name },
    { key: "status", title: "Статус", value: (row: typeof rows[number]) => row.status },
  ];
  const presets = ["Новая", "Готово"].map((label) => ({ label, test: (row: typeof rows[number]) => row.status === label }));
  const { unmount } = render(<DataTable rows={rows} columns={columns} rowKey={(row) => row.id} label="Обычная" presets={presets} />);
  fireEvent.change(screen.getByLabelText("Поиск: Обычная"), { target: { value: "разъём" } });
  expect(screen.getByRole("button", { name: "Новая · 2" })).toBeInTheDocument();
  unmount();

  render(<DataTable rows={rows} columns={columns} rowKey={(row) => row.id} label="Заявки" presets={presets} presetCountsFollowSearch />);
  fireEvent.change(screen.getByLabelText("Поиск: Заявки"), { target: { value: "разъём" } });
  expect(screen.getByRole("button", { name: "Все · 2" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Новая · 1" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Готово · 1" })).toBeInTheDocument();
});

it("selects and clears a whole group from its header checkbox", () => {
  render(
    <DataTable
      rows={rows}
      columns={columns}
      rowKey={(row) => row.id}
      storageKey="group-select"
      groupBy={(row) => row.supplier}
      bulkActions={[{ label: "Действие", run: () => undefined }]}
    />,
  );
  const [groupA, groupB] = screen.getAllByLabelText("Выбрать группу") as HTMLInputElement[];
  fireEvent.click(groupB);
  expect((screen.getByLabelText("Выбрать 2") as HTMLInputElement).checked).toBe(true);
  expect((screen.getByLabelText("Выбрать 3") as HTMLInputElement).checked).toBe(true);
  expect((screen.getByLabelText("Выбрать 1") as HTMLInputElement).checked).toBe(false);
  fireEvent.click(screen.getByLabelText("Выбрать 3"));
  expect(groupB.indeterminate).toBe(true);
  expect(groupB.checked).toBe(false);
  fireEvent.click(groupA);
  expect(screen.getByText("Выбрано: 2")).toBeTruthy();
  fireEvent.click(groupA);
  expect(screen.getByText("Выбрано: 1")).toBeTruthy();
});

it("shows a custom group label with the selected count and hides inapplicable bulk actions", () => {
  render(
    <DataTable
      rows={rows}
      columns={columns}
      rowKey={(row) => row.id}
      storageKey="group-label"
      groupBy={(row) => row.supplier}
      groupLabel={(name, group) => `${name} · ${group[0].name}`}
      bulkActions={[
        { label: "Всегда", run: () => undefined },
        { label: "Только Чип", run: () => undefined, hidden: (picked) => !picked.some((row) => row.supplier === "Чип и Дип") },
      ]}
    />,
  );
  const header = screen.getByText("Кабель-Торг · Провод МГТФ 0,12", { selector: "strong" }).parentElement!;
  expect(header.textContent).toBe("Кабель-Торг · Провод МГТФ 0,12 · 2");
  fireEvent.click(screen.getByLabelText("Выбрать 3"));
  expect(header.textContent).toBe("Кабель-Торг · Провод МГТФ 0,12 · 2 · выбрано 1");
  expect(screen.queryByRole("button", { name: "Только Чип" })).toBeNull();
  expect(screen.getByRole("button", { name: "Всегда" })).toBeTruthy();
  fireEvent.click(screen.getByLabelText("Выбрать 1"));
  expect(screen.getByRole("button", { name: "Только Чип" })).toBeTruthy();
});

it("hideSearch removes only the search box: filters, columns and the table stay", () => {
  const props = { label: "Тест", rows, columns, rowKey: (row: Row) => row.id, storageKey: "t-hide" };
  const { rerender } = render(<DataTable {...props} />);
  expect(screen.getByRole("searchbox")).toBeInTheDocument();
  rerender(<DataTable {...props} hideSearch />);
  expect(screen.queryByRole("searchbox")).toBeNull();
  expect(screen.getByRole("button", { name: "Фильтры" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Колонки" })).toBeInTheDocument();
  expect(names()).toHaveLength(3);
});

describe("column sizing and number cells", () => {
  interface Line { id: string; name: string; note: string; qty: number | string | null; code: string }
  const lines: Line[] = [
    { id: "1", name: "Разъём Molex Micro-Fit 3.0, 12 pin, корпус розетки", note: "", qty: "12345.500", code: "A-1" },
    { id: "2", name: "Провод МГТФ", note: "срочно", qty: null, code: "" },
  ];
  const sized: DataColumn<Line>[] = [
    { key: "code", title: "Код", value: (line) => line.code },
    { key: "name", title: "Наименование", value: (line) => line.name, wrap: true, maxWidth: 420 },
    { key: "qty", title: "Кол-во", value: (line) => line.qty, numeric: true },
    { key: "note", title: "Примечание", value: (line) => line.note, width: 120 },
  ];

  it("sizes columns by content and gives the spare width to an empty last column", () => {
    const { container } = render(<DataTable rows={lines} columns={sized} rowKey={(line) => line.id} label="Позиции" />);
    const table = container.querySelector("table")!;
    expect(table).toHaveClass("sized");
    const heads = [...table.querySelectorAll("thead th")];
    expect(heads.map((th) => th.className)).toEqual(["fit key", "text fit", "num fit", "", "dt-fill"]);
    expect(heads[3]).toHaveStyle({ width: "120px" });
    expect(heads[4]).toHaveAttribute("aria-hidden", "true");
    expect(screen.getAllByRole("columnheader")).toHaveLength(4); // the filler is not a column for a screen reader
    for (const row of table.querySelectorAll("tbody tr")) expect(row.lastElementChild).toHaveClass("dt-fill");
    const wrap = table.querySelector("td.text .cell-wrap") as HTMLElement;
    expect(wrap.style.getPropertyValue("--cell-max")).toBe("420px");
  });

  /** A laid-out page for `measureGrow`: the box is `room` wide, while measuring (`dt-measure`) the table and each heading take
      `total` / `heads` px; `cut` — a cell text that the cell itself cuts with «…» (scrollWidth over clientWidth). */
  function layout(room: number, total: number, heads: Record<string, number>, cut?: { selector: string; by: number }) {
    vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) {
      return this.classList.contains("table-wrap") ? room : cut && this.matches(cut.selector) ? 100 : 0;
    });
    vi.spyOn(HTMLElement.prototype, "scrollWidth", "get").mockImplementation(function (this: HTMLElement) {
      return cut && this.matches(cut.selector) ? 100 + cut.by : 0;
    });
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
      const measuring = Boolean(this.closest(".dt-measure"));
      const width = !measuring ? 0 : this instanceof HTMLTableElement ? total : heads[this.dataset.col ?? ""] ?? 0;
      return { width, height: 0, top: 0, left: 0, right: width, bottom: 0, x: 0, y: 0, toJSON: () => ({}) } as DOMRect;
    });
  }
  const growing = sized.map((column) => (column.key === "name" ? { ...column, grow: true } : column));
  const nameHead = (container: HTMLElement) => container.querySelector("thead th.grow") as HTMLElement;

  it("stops a grow column at its longest text on a wide screen: the rest goes to the filler at the end", () => {
    layout(2500, 900, { name: 410 });
    const { container } = render(<DataTable rows={lines} columns={growing} rowKey={(line) => line.id} />);
    expect(nameHead(container).style.width).toBe("434px"); // 410 + a margin of 24
    expect(container.querySelector("table")).toHaveClass("dt-capped");
    expect(container.querySelector("table")).not.toHaveClass("dt-measure");
    for (const row of container.querySelectorAll("thead tr, tbody tr")) expect(row.lastElementChild).toHaveClass("dt-fill");
  });

  it("a short text keeps the column short", () => {
    layout(2500, 560, { name: 70 });
    const { container } = render(<DataTable rows={lines} columns={growing} rowKey={(line) => line.id} />);
    expect(nameHead(container).style.width).toBe("94px");
  });

  it("a text longer than the screen: no cap and no filler, the column wraps in what is left (1366 without a scrollbar)", () => {
    layout(1056, 1700, { name: 1200 });
    const { container } = render(<DataTable rows={lines} columns={growing} rowKey={(line) => line.id} />);
    expect(nameHead(container).style.width).toBe("");
    expect(container.querySelector(".dt-fill")).toBeNull();
    expect(container.querySelector("table")).not.toHaveClass("dt-capped");
  });

  it("counts a text the cell cuts with «…» whole", () => {
    layout(2500, 900, { name: 180 }, { selector: ".cut", by: 260 });
    const columns = growing.map((column) => column.key === "name"
      ? { ...column, wrap: false, render: (line: Line) => <span className="cut" style={{ overflowX: "hidden", maxWidth: "none" }}>{line.name}</span> } : column);
    const { container } = render(<DataTable rows={lines} columns={columns} rowKey={(line) => line.id} />);
    expect(nameHead(container).style.width).toBe("464px"); // 180 + 260 + 24
  });

  it("an empty table keeps its columns over the full width, the group header spans the filler of a capped one", () => {
    layout(2500, 900, { name: 410 });
    const { container, rerender } = render(<DataTable rows={[]} columns={growing} rowKey={(line) => line.id} />);
    expect(container.querySelector(".dt-fill")).toBeNull();
    expect(container.querySelector("td.empty")).toHaveAttribute("colspan", "4");
    rerender(<DataTable rows={lines} columns={growing} rowKey={(line) => line.id} groupBy={() => "Все"} />);
    expect(container.querySelector("tr.group-row td")).toHaveAttribute("colspan", "5");
  });

  const saveWidths = (key: string, widths: Record<string, number>) => window.localStorage.setItem(`erp-table:${key}`, JSON.stringify({ widths }));

  it("a dragged grow column without wrapping is exactly the user's width: its cut text does not widen it back", () => {
    saveWidths("t-dragged", { name: 150 });
    layout(2500, 700, { name: 150 }, { selector: ".dt-clip", by: 400 });
    const columns = growing.map((column) => (column.key === "name" ? { ...column, wrap: false } : column));
    const { container } = render(<DataTable rows={lines} columns={columns} rowKey={(line) => line.id} storageKey="t-dragged" />);
    expect(nameHead(container).style.width).toBe("152px"); // 150 of the text + the cell padding (2 px in jsdom)
    fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
    fireEvent.click(screen.getByRole("button", { name: "Шире: Наименование" }));
    expect(nameHead(container).style.width).toBe("168px");
    fireEvent.click(screen.getByRole("button", { name: "Уже: Наименование" }));
    fireEvent.click(screen.getByRole("button", { name: "Уже: Наименование" }));
    expect(nameHead(container).style.width).toBe("136px");
  });

  /** Counts the layout passes of the measurement. */
  const passes = () => {
    const add = vi.spyOn(DOMTokenList.prototype, "add");
    return () => add.mock.calls.filter((names) => names.includes("dt-measure")).length;
  };

  it("no column moves while the user types, on a chip, a sort or an empty result — and nothing is measured again", () => {
    layout(2500, 900, { code: 70, name: 410, qty: 90 });
    const count = passes();
    const table = (extra: number) => <DataTable rows={lines} columns={growing.map((column) => ({ ...column }))} rowKey={(line) => line.id}
      presets={[{ label: "Срочные", test: (line) => line.note === "срочно" }]} rowTitle={() => String(extra)} />;
    const { container, rerender } = render(table(0));
    const widths = () => [...container.querySelectorAll<HTMLElement>("thead th")].map((head) => head.style.width);
    const start = widths();
    expect(start).toEqual(["70px", "434px", "90px", "120px", ""]);
    expect(count()).toBe(1);
    const search = screen.getByRole("searchbox");
    for (const text of ["п", "провод", "нет такого", ""]) {
      fireEvent.change(search, { target: { value: text } });
      expect(widths()).toEqual(start);
    }
    fireEvent.click(screen.getByRole("button", { name: /Срочные/ }));
    fireEvent.click(screen.getByRole("button", { name: "Код" }));
    expect(widths()).toEqual(start);
    rerender(table(1)); // the screen draws again with columns declared in its body
    expect(widths()).toEqual(start);
    expect(count()).toBe(1);
  });

  it("the rows of the next pages count: a longer text there widens the column from the start", () => {
    layout(2500, 900, { name: 104 }); // the shown row: 11 letters × 7 + 27
    const { container } = render(<DataTable rows={[lines[1], lines[0]]} columns={growing} rowKey={(line) => line.id} pageSize={1} />);
    expect(Number.parseFloat(nameHead(container).style.width)).toBeGreaterThan(lines[0].name.length * 7);
  });

  it("a table wider than its box is not measured at all", () => {
    const count = passes();
    layout(1056, 1700, { name: 1200 }, { selector: ".table-wrap", by: 1100 });
    render(<DataTable rows={lines} columns={growing} rowKey={(line) => line.id} />);
    expect(count()).toBe(0);
  });

  it("lets a grow column take the spare width instead of the filler while there is none to spare", () => {
    const columns = sized.map((column) => (column.key === "name" ? { ...column, grow: true, minWidth: 300 } : column));
    const { container } = render(<DataTable rows={lines} columns={columns} rowKey={(line) => line.id} />);
    expect(container.querySelector(".dt-fill")).toBeNull();
    expect(container.querySelector("thead th.grow")).toHaveTextContent("Наименование");
    expect((container.querySelector("td.grow .cell-wrap") as HTMLElement).style.getPropertyValue("--cell-min")).toBe("300px");
  });

  it("spans the empty row and the group header over the filler too", () => {
    const { container, rerender } = render(<DataTable rows={[]} columns={sized} rowKey={(line) => line.id} />);
    expect(container.querySelector("td.empty")).toHaveAttribute("colspan", "5");
    rerender(<DataTable rows={lines} columns={sized} rowKey={(line) => line.id} groupBy={() => "Все"} />);
    expect(container.querySelector("tr.group-row td")).toHaveAttribute("colspan", "5");
  });

  it("keeps the screen's widths when its table has a fixed layout", () => {
    const real = window.getComputedStyle.bind(window);
    vi.spyOn(window, "getComputedStyle").mockImplementation((element, pseudo) => {
      const style = real(element, pseudo);
      return element instanceof HTMLTableElement ? { ...style, tableLayout: "fixed" } as CSSStyleDeclaration : style;
    });
    const { container } = render(<DataTable rows={lines} columns={sized} rowKey={(line) => line.id} />);
    expect(container.querySelector("table")).not.toHaveClass("sized");
    expect(container.querySelector(".fit, .dt-fill")).toBeNull();
  });

  it("writes numbers the Russian way, right-aligned, and an empty cell as a dash", () => {
    const { container } = render(<DataTable rows={lines} columns={sized} rowKey={(line) => line.id} />);
    const qty = [...container.querySelectorAll("tbody td.num")].map((td) => td.textContent);
    expect(qty).toEqual(["12\u202f345,5", "—"]);
    expect(container.querySelectorAll("tbody .cell-empty")).toHaveLength(3); // пустые кол-во, код и примечание
    // Sorting and the Excel export still use the raw value.
    expect(tableText(lines.slice(0, 1), sized.slice(2, 3))).toBe("Кол-во\r\n12345.500\r\n");
  });

  it("aligns a column on request and says what the search looks in", () => {
    const column: DataColumn<Line> = { key: "code", title: "Код", value: (line) => line.code, align: "center" };
    expect(columnClass(column, 1, true)).toBe("align-center fit");
    expect(columnClass({ ...column, numeric: true, align: "right" }, 0, false)).toBe("num key");
    expect(searchHint(sized)).toBe("Поиск: код, наименование, кол-во…");
    expect(searchHint([{ key: "grn", title: "ГРН", value: () => "" }, { key: "n", title: "№", value: () => "" }])).toBe("Поиск: ГРН, №…");
    render(<DataTable rows={lines} columns={sized} rowKey={(line) => line.id} label="Позиции" />);
    expect(screen.getByLabelText("Поиск: Позиции")).toHaveAttribute("placeholder", "Поиск: код, наименование, кол-во…");
  });
});

it("opens a clickable row from the keyboard", () => {
  const onRowClick = vi.fn();
  render(<DataTable rows={rows} columns={columns} rowKey={(row) => row.id} onRowClick={onRowClick} />);
  const row = screen.getByText("Разъём Molex").closest("tr")!;
  expect(row).toHaveAttribute("tabindex", "0");
  fireEvent.keyDown(row, { key: "Enter" });
  expect(onRowClick).toHaveBeenCalledWith(rows[2]);
  fireEvent.keyDown(row, { key: "a" });
  expect(onRowClick).toHaveBeenCalledTimes(1);
});

it("labels every cell with its column for the phone card layout, unless the screen keeps a table", () => {
  const { container, unmount } = render(<DataTable rows={rows} columns={columns} rowKey={(row) => row.id} label="Склад" />);
  expect(screen.getByRole("region", { name: "Склад" })).toHaveClass("data-table", "dt-cards");
  const cells = within(screen.getByText("Разъём Molex").closest("tr")!).getAllByRole("cell").filter((cell) => !cell.classList.contains("dt-fill"));
  expect(cells.map((cell) => cell.getAttribute("data-label"))).toEqual(["Наименование", "Поставщик", "Кол-во"]);
  expect(container.querySelector("td.dt-fill")).not.toHaveAttribute("data-label");
  unmount();
  render(<DataTable rows={rows} columns={columns} rowKey={(row) => row.id} label="Лист" phoneCards={false} />);
  expect(screen.getByRole("region", { name: "Лист" })).not.toHaveClass("dt-cards");
});

describe("columns the user arranges: order, width, caption", () => {
  const heads = () => screen.getAllByRole("columnheader").map((head) => head.textContent);
  const table = (key = "arrange") => <DataTable rows={rows} columns={columns} rowKey={(row) => row.id} storageKey={key} exportName="Поставки" />;

  it("moves, widens and renames columns from «Колонки», remembers them and exports in that order", async () => {
    const { unmount } = render(table());
    fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
    const chooser = screen.getByRole("group", { name: "Показывать колонки" });
    fireEvent.click(within(chooser).getByRole("button", { name: "Ниже: Наименование" }));
    fireEvent.change(within(chooser).getByLabelText("Своя подпись: Кол-во"), { target: { value: "Штук" } });
    fireEvent.click(within(chooser).getByRole("button", { name: "Шире: Поставщик" })); // not measured in jsdom: 120 + 16
    expect(heads()).toEqual(["Поставщик", "Наименование", "Штук"]);
    expect(within(chooser).getByRole("button", { name: /Ширина Поставщик: 136 пикселей/ })).toHaveTextContent(/^136\spx$/);
    expect(JSON.parse(window.localStorage.getItem("erp-table:arrange")!)).toMatchObject({
      order: ["supplier", "name", "qty", "status"], widths: { supplier: 136 }, titles: { qty: "Штук" }, hidden: ["status"],
    });
    unmount();

    render(table());
    expect(heads()).toEqual(["Поставщик", "Наименование", "Штук"]);
    const supplier = screen.getByRole("columnheader", { name: "Поставщик" });
    expect(supplier).toHaveClass("dt-w");
    expect(supplier.style.getPropertyValue("--dt-w")).toBe("136px");
    expect(screen.getByText("Чип и Дип", { selector: "td > div" })).toHaveClass("dt-clip"); // a narrowed column cuts long text
    expect(screen.getByRole("columnheader", { name: "Штук" })).toHaveAttribute("title", "Кол-во"); // the real name on hover
    expect(screen.getByLabelText("Поиск: Таблица")).toHaveAttribute("placeholder", "Поиск: поставщик, наименование, штук…");

    // Excel follows the user's order, visibility and captions.
    let blob: Blob | null = null;
    vi.spyOn(URL, "createObjectURL").mockImplementation((value) => { blob = value as Blob; return "blob:x"; });
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    fireEvent.click(screen.getByRole("button", { name: "Excel" }));
    const text = new TextDecoder("utf-16le").decode(new Uint8Array(await blob!.arrayBuffer()).slice(2));
    expect(text.split("\r\n")[0]).toBe("Поставщик\tНаименование\tШтук");

    fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
    fireEvent.click(screen.getByRole("button", { name: "Сбросить вид" }));
    expect(heads()).toEqual(["Наименование", "Поставщик", "Кол-во"]);
    expect(JSON.parse(window.localStorage.getItem("erp-table:arrange")!)).toMatchObject({ hidden: ["status"], sort: null, preset: "" });
    expect(JSON.parse(window.localStorage.getItem("erp-table:arrange")!)).not.toHaveProperty("order");
  });

  it("reads the state saved before columns could move: hidden, sort and the screen's own fields stay", () => {
    window.localStorage.setItem("erp-table:old", JSON.stringify({ hidden: ["supplier", "status"], sort: { key: "qty", direction: -1 }, preset: "", groups: { a: 1 }, widths: { name: "wide" }, order: "name" }));
    expect(readSaved("old")).not.toHaveProperty("widths");
    expect(readSaved("old")).not.toHaveProperty("order");
    render(table("old"));
    expect(heads()).toEqual(["Наименование", "Кол-во ▼"]);
    expect(names().map((line) => line.split("|")[1])).toEqual(["100", "10", "2"]);
    expect(screen.getByRole("columnheader", { name: "Наименование" })).not.toHaveClass("dt-w"); // a broken width is ignored
    expect(readSaved("old")).toMatchObject({ groups: { a: 1 }, hidden: ["supplier", "status"] }); // a screen's own field survives the table's writes
  });

  it("puts a column the saved order does not know after its left neighbour", () => {
    expect(orderColumns(columns, ["qty", "name"]).map((column) => column.key)).toEqual(["qty", "status", "name", "supplier"]);
    expect(orderColumns(columns, undefined)).toBe(columns);
    expect(moveKey(["a", "b", "c"], "a", "c")).toEqual(["b", "c", "a"]);
    expect(moveKey(["a", "b", "c"], "c", "a")).toEqual(["c", "a", "b"]);
  });

  it("moves a column by dragging its header and resizes it by dragging the edge", () => {
    render(table("drag"));
    const head = (title: string) => screen.getByRole("columnheader", { name: title });
    fireEvent.dragStart(head("Кол-во"));
    fireEvent.dragOver(head("Наименование"));
    expect(head("Наименование")).toHaveClass("dt-drop-before");
    fireEvent.drop(head("Наименование"));
    expect(heads()).toEqual(["Кол-во", "Наименование", "Поставщик"]);

    const handle = head("Поставщик").querySelector(".dt-resize")!;
    fireEvent(handle, new MouseEvent("pointerdown", { clientX: 100, bubbles: true }));
    act(() => {
      handle.dispatchEvent(new MouseEvent("pointermove", { clientX: 160 }));
      handle.dispatchEvent(new MouseEvent("pointerup"));
      handle.dispatchEvent(new MouseEvent("pointermove", { clientX: 400 })); // released: no longer follows
    });
    expect(head("Поставщик").style.getPropertyValue("--dt-w")).toBe("180px");
    fireEvent.doubleClick(handle);
    expect(head("Поставщик")).not.toHaveClass("dt-w");
    expect(JSON.parse(window.localStorage.getItem("erp-table:drag")!).order).toEqual(["qty", "name", "supplier", "status"]);
  });
});

describe("cells edited right in the table, like a sheet", () => {
  function setup(save = vi.fn(async (_row: Row, _value: string) => undefined as unknown)) {
    const onEdited = vi.fn(async () => undefined);
    const detail = vi.fn((row: Row) => <p>Карточка {row.name}</p>);
    const editable: DataColumn<Row>[] = [
      { key: "name", title: "Наименование", value: (row) => row.name },
      { key: "supplier", title: "Поставщик", value: (row) => row.supplier, edit: { save } },
      // «Кол-во» of a delivered row is closed: the column decides per row.
      { key: "qty", title: "Кол-во", value: (row) => row.qty, numeric: true, edit: { save, enabled: (row) => row.status !== "Принято" } },
    ];
    render(<DataTable rows={rows} columns={editable} rowKey={(row) => row.id} rowLabel={(row) => row.name} renderDetail={detail} onEdited={onEdited} />);
    const cell = (name: string, key: string) => {
      const line = screen.getByText(name).closest("tr")!;
      return line.querySelectorAll("td")[["name", "supplier", "qty"].indexOf(key)] as HTMLElement;
    };
    return { save, onEdited, detail, cell };
  }

  it("opens a cell by typing, writes it with Enter through the record's save and moves down", async () => {
    const { save, onEdited, detail, cell } = setup();
    const target = cell("Разъём JST XH", "supplier");
    fireEvent.click(target);
    expect(target).toHaveClass("dt-active");
    expect(detail).not.toHaveBeenCalled(); // an editable cell does not open the row
    fireEvent.keyDown(target, { key: "Э" });
    const input = screen.getByLabelText("Поставщик: Разъём JST XH");
    expect(input).toHaveValue("Э");
    fireEvent.change(input, { target: { value: "Элитан " } });
    fireEvent.keyDown(input, { key: "Enter" });
    await vi.waitFor(() => expect(screen.queryByLabelText("Поставщик: Разъём JST XH")).toBeNull());
    expect(save).toHaveBeenCalledWith(rows[0], "Элитан");
    expect(onEdited).toHaveBeenCalledTimes(1);
    expect(cell("Провод МГТФ 0,12", "supplier")).toHaveClass("dt-active");
    expect(document.activeElement).toBe(cell("Провод МГТФ 0,12", "supplier"));
  });

  it("cancels with Esc, moves with Tab past closed cells, and leaves read-only cells to the row", async () => {
    const { save, detail, cell } = setup();
    const target = cell("Провод МГТФ 0,12", "supplier");
    fireEvent.doubleClick(target);
    const input = screen.getByLabelText("Поставщик: Провод МГТФ 0,12");
    expect(input).toHaveValue("Кабель-Торг");
    fireEvent.change(input, { target: { value: "Другой" } });
    fireEvent.keyDown(input, { key: "Escape" });
    expect(screen.queryByLabelText("Поставщик: Провод МГТФ 0,12")).toBeNull();
    expect(target).toHaveTextContent("Кабель-Торг");
    expect(save).not.toHaveBeenCalled();

    // «Кол-во» of the delivered row is closed: Tab goes on to the next row's first editable cell.
    expect(cell("Провод МГТФ 0,12", "qty")).not.toHaveClass("dt-editable");
    fireEvent.keyDown(target, { key: "Tab" });
    expect(cell("Разъём Molex", "supplier")).toHaveClass("dt-active");
    fireEvent.keyDown(cell("Разъём Molex", "supplier"), { key: "Enter" });
    fireEvent.keyDown(screen.getByLabelText("Поставщик: Разъём Molex"), { key: "Tab" }); // unchanged: nothing to write
    await vi.waitFor(() => expect(cell("Разъём Molex", "qty")).toHaveClass("dt-active"));
    expect(save).not.toHaveBeenCalled();

    fireEvent.click(screen.getByText("Разъём Molex"));
    expect(detail).toHaveBeenCalled(); // the key column still opens the record
  });

  it("keeps the typed value and shows the refusal in the cell, then writes over the fresh value", async () => {
    const save = vi.fn(async (_row: Row, _value: string) => undefined as unknown).mockRejectedValueOnce(new Error("Ячейку уже поменяли — в таблице свежее значение."));
    const { onEdited, cell } = setup(save);
    fireEvent.click(cell("Разъём Molex", "qty"));
    fireEvent.keyDown(cell("Разъём Molex", "qty"), { key: "5" });
    const input = screen.getByLabelText("Кол-во: Разъём Molex");
    expect(input).toHaveAttribute("inputmode", "decimal");
    fireEvent.change(input, { target: { value: "50" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(await screen.findByRole("alert")).toHaveTextContent("Ячейку уже поменяли");
    expect(input).toHaveValue("50");
    expect(input).toHaveAttribute("aria-invalid", "true");
    expect(onEdited).toHaveBeenCalledTimes(1); // the rows are read again under the open cell
    fireEvent.keyDown(input, { key: "Enter" });
    await vi.waitFor(() => expect(screen.queryByLabelText("Кол-во: Разъём Molex")).toBeNull());
    expect(save).toHaveBeenLastCalledWith(rows[2], "50");
  });

  it("pastes one value into a selected range, a copied column downwards, and fills down with Ctrl+D", async () => {
    const { save, cell } = setup();
    fireEvent.click(cell("Разъём JST XH", "supplier"));
    fireEvent.click(cell("Разъём Molex", "supplier"), { shiftKey: true });
    expect(cell("Провод МГТФ 0,12", "supplier")).toHaveClass("dt-in-range");
    fireEvent.paste(cell("Разъём Molex", "supplier"), { clipboardData: { getData: () => "Элитан" } });
    await screen.findByText("Поставщик: записано ячеек — 3");
    expect(save.mock.calls.map(([row, value]) => `${row.id}=${value}`)).toEqual(["1=Элитан", "2=Элитан", "3=Элитан"]);

    save.mockClear();
    fireEvent.click(cell("Провод МГТФ 0,12", "supplier"));
    fireEvent.paste(cell("Провод МГТФ 0,12", "supplier"), { clipboardData: { getData: () => "А\tлишнее\r\nБ\r\nВ\r\n" } });
    await vi.waitFor(() => expect(save).toHaveBeenCalledTimes(2)); // two rows from the cell down: «В» has no row
    expect(save.mock.calls.map(([row, value]) => `${row.id}=${value}`)).toEqual(["2=А", "3=Б"]);

    save.mockClear();
    fireEvent.keyDown(cell("Провод МГТФ 0,12", "supplier"), { key: "d", code: "KeyD", ctrlKey: true }); // the value from above
    await vi.waitFor(() => expect(save).toHaveBeenCalledWith(rows[1], "Чип и Дип"));
  });

  describe("a choice cell (owner 16.10: «редактирование везде сделать как в экселе»)", () => {
    const STATUSES = [
      { value: "s-way", label: "В пути", aliases: ["едет"] },
      { value: "s-done", label: "Принято" },
      { value: "s-back", label: "Возврат" },
    ];
    const statusOf = (row: Row) => STATUSES.find((item) => item.label === row.status)!.value;
    function choice(save = vi.fn(async (_row: Row, _value: string) => undefined as unknown)) {
      const onEdited = vi.fn(async () => undefined);
      const list: DataColumn<Row>[] = [
        { key: "name", title: "Наименование", value: (row) => row.name },
        { key: "status", title: "Статус", value: (row) => row.status, edit: { save, value: statusOf, options: () => STATUSES } },
        { key: "why", title: "Почему", value: () => "по правилу", computed: true },
      ];
      render(<DataTable rows={rows} columns={list} rowKey={(row) => row.id} rowLabel={(row) => row.name} onEdited={onEdited} />);
      const cell = (name: string, index = 1) => screen.getByText(name).closest("tr")!.querySelectorAll("td")[index] as HTMLElement;
      return { save, cell, onEdited };
    }

    it("opens a list in the cell: a typed letter picks an option, Enter writes its value and moves down", async () => {
      const { save, cell } = choice();
      fireEvent.click(cell("Разъём JST XH"));
      fireEvent.keyDown(cell("Разъём JST XH"), { key: "в" });
      const select = screen.getByRole("combobox", { name: "Статус: Разъём JST XH" });
      expect(select).toHaveValue("s-way"); // «в» — the first option starting with it («В пути», then «Возврат»)
      fireEvent.keyDown(select, { key: "ArrowDown" });
      fireEvent.change(select, { target: { value: "s-done" } }); // arrows in a closed list only move the draft
      expect(save).not.toHaveBeenCalled();
      fireEvent.keyDown(select, { key: "Enter" });
      await vi.waitFor(() => expect(save).toHaveBeenCalledWith(rows[0], "s-done"));
      await vi.waitFor(() => expect(cell("Провод МГТФ 0,12")).toHaveClass("dt-active"));
    });

    it("writes a pick by the mouse at once; Esc closes without writing; the computed cell is read-only", async () => {
      const { save, cell } = choice();
      fireEvent.click(cell("Разъём Molex"));
      fireEvent.click(cell("Разъём Molex")); // the active cell opens
      let select = screen.getByRole("combobox", { name: "Статус: Разъём Molex" });
      expect(select).toHaveValue("s-way");
      expect(within(select).getAllByRole("option").map((option) => option.textContent)).toEqual(["В пути", "Принято", "Возврат"]);
      fireEvent.keyDown(select, { key: "Escape" });
      expect(screen.queryByRole("combobox")).toBeNull();
      fireEvent.doubleClick(cell("Разъём Molex"));
      select = screen.getByRole("combobox", { name: "Статус: Разъём Molex" });
      fireEvent.pointerDown(select);
      fireEvent.change(select, { target: { value: "s-back" } });
      await vi.waitFor(() => expect(save).toHaveBeenCalledWith(rows[2], "s-back"));
      await vi.waitFor(() => expect(screen.queryByRole("combobox")).toBeNull());
      expect(cell("Разъём Molex", 2)).toHaveClass("dt-computed");
      expect(cell("Разъём Molex", 2)).not.toHaveClass("dt-editable");
    });

    it("shows the server's refusal under the list and keeps the pick", async () => {
      const save = vi.fn(async (_row: Row, _value: string) => undefined as unknown).mockRejectedValueOnce(new Error("Ячейку уже поменяли"));
      const { cell } = choice(save);
      fireEvent.doubleClick(cell("Разъём JST XH"));
      const select = screen.getByRole("combobox", { name: "Статус: Разъём JST XH" });
      fireEvent.change(select, { target: { value: "s-done" } });
      expect(await screen.findByRole("alert")).toHaveTextContent("Ячейку уже поменяли");
      expect(select).toHaveValue("s-done");
      expect(select).toHaveAttribute("aria-invalid", "true");
    });

    it("pastes a text that names an option by its label or another spelling, refuses one that names none, copies what it shows", async () => {
      const { save, cell } = choice();
      fireEvent.click(cell("Разъём JST XH"));
      fireEvent.paste(cell("Разъём JST XH"), { clipboardData: { getData: () => "принято\r\nедет\r\nкуда-то\r\n" } });
      await screen.findByText(/Не записано 1 из 3: Разъём Molex — «куда-то» — нет в списке/);
      expect(save.mock.calls.map(([row, value]) => `${row.id}=${value}`)).toEqual(["1=s-done", "2=s-way"]);
      const data = { setData: vi.fn() };
      fireEvent.copy(cell("Разъём JST XH"), { clipboardData: data });
      expect(data.setData).toHaveBeenCalledWith("text/plain", "В пути");
    });
  });

  it("has no editable cells without an edit on the column", () => {
    const { container } = render(<DataTable rows={rows} columns={columns} rowKey={(row) => row.id} />);
    expect(container.querySelector("td.dt-editable")).toBeNull();
    expect(screen.queryByText(/Ctrl\+D/)).toBeNull();
  });
});

describe("the header sorts inside every group (owner 19.10: «сделай просто вверху столбцов сортировку»)", () => {
  const stock: Row[] = [
    { id: "a1", name: "Б-разъём", supplier: "Чип и Дип", qty: 5, status: "" },
    { id: "a2", name: "А-разъём", supplier: "Чип и Дип", qty: 50, status: "" },
    { id: "a3", name: "В-разъём", supplier: "Чип и Дип", qty: 1, status: "" },
    { id: "b1", name: "Провод 2", supplier: "Кабель-Торг", qty: 7, status: "" },
    { id: "b2", name: "Провод 1", supplier: "Кабель-Торг", qty: 3, status: "" },
  ];
  const table = () => <DataTable rows={stock} columns={columns} rowKey={(row) => row.id} storageKey="grouped" groupBy={(row) => row.supplier} groupSort />;
  const order = () => screen.getAllByRole("row").slice(1).map((row) => row.classList.contains("group-row")
    ? `[${row.querySelector("strong")?.textContent}]` : row.querySelector("td")?.textContent);

  it("a header click sorts the rows of every group up, then down, then back; the order of groups stays", () => {
    const { unmount } = render(table());
    const catalogue = ["[Чип и Дип]", "Б-разъём", "А-разъём", "В-разъём", "[Кабель-Торг]", "Провод 2", "Провод 1"];
    expect(order()).toEqual(catalogue);
    expect(screen.queryByRole("combobox", { name: /Сортировка группы/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Кол-во" }));
    expect(order()).toEqual(["[Чип и Дип]", "В-разъём", "Б-разъём", "А-разъём", "[Кабель-Торг]", "Провод 1", "Провод 2"]);
    fireEvent.click(screen.getByRole("button", { name: /Кол-во/ }));
    expect(order()).toEqual(["[Чип и Дип]", "А-разъём", "Б-разъём", "В-разъём", "[Кабель-Торг]", "Провод 2", "Провод 1"]);
    // remembered with the table's key
    unmount();
    render(table());
    expect(order()).toEqual(["[Чип и Дип]", "А-разъём", "Б-разъём", "В-разъём", "[Кабель-Торг]", "Провод 2", "Провод 1"]);
    fireEvent.click(screen.getByRole("button", { name: /Кол-во/ }));
    expect(order()).toEqual(catalogue);
  });

  it("keeps the header sort of other grouped tables as it was", () => {
    render(<DataTable rows={stock} columns={columns} rowKey={(row) => row.id} groupBy={(row) => row.supplier} />);
    expect(screen.queryByRole("combobox", { name: /Сортировка группы/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Кол-во" }));
    expect(order()[0]).toBe("[Чип и Дип]");
    expect(order()[1]).toBe("В-разъём");
  });
});

it("shows every row at once with an unlimited page (the cable lists: 369 multi-core cables and more)", () => {
  const many: Row[] = Array.from({ length: 450 }, (_, index) => ({ id: String(index), name: `Кабель ${index}`, supplier: index % 2 ? "А" : "Б", qty: index, status: "" }));
  const { container } = render(<DataTable rows={many} columns={columns} rowKey={(row) => row.id} groupBy={(row) => row.supplier} pageSize={Infinity} />);
  expect(container.querySelectorAll("tbody tr:not(.group-row)")).toHaveLength(450);
  expect(screen.getByText("Показано 450 из 450")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Показать ещё" })).toBeNull();
});

it("shows «Удалить» in «Колонки» only for a column that can be removed and calls it", () => {
  const remove = vi.fn();
  const columns: DataColumn<Row>[] = [
    { key: "name", title: "Название", value: (row) => row.name },
    { key: "shelf", title: "Полка", value: () => "", remove },
  ];
  render(<DataTable rows={rows} columns={columns} rowKey={(row) => row.id} />);
  fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
  expect(screen.queryByRole("button", { name: "Удалить столбец: Название" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Удалить столбец: Полка" }));
  expect(remove).toHaveBeenCalledTimes(1);
});

it("a column new since the saved layout follows its own default; columns the user saw keep their saved visibility (owner 19.10)", () => {
  type R = { id: string; a: string; b: string; c: string; d: string };
  const cols: DataColumn<R>[] = [
    { key: "a", title: "А", value: (row) => row.a },
    { key: "b", title: "Б", value: (row) => row.b },
    { key: "c", title: "В скрытая", value: (row) => row.c, hidden: true },
    { key: "d", title: "Г новая", value: (row) => row.d },
  ];
  // Сохранено, когда были только «А» и «Б», «Б» пользователь скрыл.
  window.localStorage.setItem("erp-table:known-test", JSON.stringify({ hidden: ["b"], known: ["a", "b"] }));
  render(<DataTable rows={[{ id: "1", a: "1", b: "2", c: "3", d: "4" }]} columns={cols} rowKey={(row) => row.id} storageKey="known-test" />);
  const heads = screen.getAllByRole("columnheader").map((head) => head.textContent ?? "");
  expect(heads.some((text) => text.startsWith("А"))).toBe(true);
  expect(heads.some((text) => text.startsWith("Б"))).toBe(false);
  expect(heads.some((text) => text.startsWith("В скрытая"))).toBe(false);
  expect(heads.some((text) => text.startsWith("Г новая"))).toBe(true);
  expect(JSON.parse(window.localStorage.getItem("erp-table:known-test") ?? "{}").known).toEqual(["a", "b", "c", "d"]);
});

describe("groups as blocks (owner 25.10.2026: «визуал БД один», как «Оболочки»)", () => {
  interface Part { id: string; name: string; series: string; size: number; maker: string; note: string }
  const parts: Part[] = [
    { id: "a", name: "МГТФ 0,12", series: "МГТФ", size: 0.12, maker: "Камкабель", note: "" },
    { id: "b", name: "МГТФ 0,35", series: "МГТФ", size: 0.35, maker: "Камкабель", note: "" },
    { id: "c", name: "НВ-4 0,5", series: "НВ-4", size: 0.5, maker: "", note: "" },
    { id: "d", name: "НВ-4 0,2", series: "НВ-4", size: 0.2, maker: "Спецкабель", note: "" },
  ];
  const partColumns = (save?: (row: Part, value: string) => Promise<unknown>): DataColumn<Part>[] => [
    { key: "name", title: "Марка", value: (row) => row.name },
    { key: "size", title: "Сечение", value: (row) => row.size, numeric: true },
    { key: "maker", title: "Производитель", value: (row) => row.maker, edit: save ? { save } : undefined },
    { key: "note", title: "Примечание", value: (row) => row.note },
  ];
  const tables = () => [...document.querySelectorAll<HTMLTableElement>(".data-table.dt-blocks > .table-wrap > table")];
  const headings = () => [...document.querySelectorAll(".dt-block-title")].map((node) => {
    const copy = node.cloneNode(true) as HTMLElement;
    copy.querySelectorAll("[aria-hidden]").forEach((icon) => icon.remove());
    return copy.textContent?.trim();
  });
  const marks = (table: HTMLTableElement) => [...table.querySelectorAll("tbody tr")].map((row) => row.querySelector("td")?.textContent);
  const show = (extra: Partial<Parameters<typeof DataTable<Part>>[0]> = {}) => render(<DataTable label="Провода" rows={parts} columns={partColumns()}
    rowKey={(row) => row.id} groupBy={(row) => row.series} blocks storageKey="blocks-test" exportName="Провода"
    presets={[{ label: "Без производителя", test: (row) => !row.maker }]} {...extra} />);

  it("draws a heading with the count and its own table per group; one toolbar, one chip row, no footer", () => {
    show();
    expect(headings()).toEqual(["МГТФ 2", "НВ-4 2"]);
    expect(tables().map((table) => table.getAttribute("aria-label"))).toEqual(["МГТФ", "НВ-4"]);
    expect(tables().map(marks)).toEqual([["МГТФ 0,12", "МГТФ 0,35"], ["НВ-4 0,5", "НВ-4 0,2"]]);
    tables().forEach((table) => expect(within(table).getAllByRole("columnheader").map((head) => head.textContent)).toEqual(["Марка", "Сечение", "Производитель", "Примечание"]));
    expect(screen.getAllByRole("searchbox")).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: "Колонки" })).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: "Excel" })).toHaveLength(1);
    expect(screen.getAllByRole("group", { name: "Быстрый отбор" })).toHaveLength(1);
    // the counts are in the headings; the keys of the in-cell editing — the toolbar's «?» (owner 25.10.2026)
    expect(screen.queryByText(/^Показано/)).toBeNull();
    expect(screen.queryByRole("note")).toBeNull(); // nothing to edit in this list
  });

  it("puts the editing keys under one «?» at the toolbar, not under every block", () => {
    show({ columns: partColumns(async () => undefined) });
    expect(screen.getAllByRole("note", { name: /^Правка в таблице: Щелчок по ячейке/ })).toHaveLength(1);
    expect(screen.queryByText(/Ctrl\+D — заполнить вниз/)).toBeNull();
  });

  it("hides a block the search or a chip leaves empty; the counts follow", () => {
    show();
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "0,35" } });
    expect(headings()).toEqual(["МГТФ 1"]);
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: /^Без производителя · 1/ }));
    expect(headings()).toEqual(["НВ-4 1"]);
    fireEvent.click(screen.getByRole("button", { name: /^Без производителя/ }));
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "нет такого" } });
    expect(headings()).toEqual([]);
    expect(screen.getByText("Ничего не найдено — измените поиск")).toBeInTheDocument();
  });

  it("applies «Колонки» to every block", () => {
    show();
    fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
    fireEvent.click(within(screen.getByRole("group", { name: "Показывать колонки" })).getByRole("checkbox", { name: "Примечание" }));
    tables().forEach((table) => expect(within(table).queryByRole("columnheader", { name: "Примечание" })).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Ниже: Марка" }));
    tables().forEach((table) => expect(within(table).getAllByRole("columnheader")[0]).toHaveTextContent("Сечение"));
  });

  it("sorts inside every block by a header click in any of them; the blocks stay in place", () => {
    show();
    fireEvent.click(within(tables()[1]).getByRole("button", { name: "Сечение" }));
    expect(headings()).toEqual(["МГТФ 2", "НВ-4 2"]);
    expect(tables().map(marks)).toEqual([["МГТФ 0,12", "МГТФ 0,35"], ["НВ-4 0,2", "НВ-4 0,5"]]);
    fireEvent.click(within(tables()[0]).getByRole("button", { name: /Сечение/ }));
    expect(tables().map(marks)).toEqual([["МГТФ 0,35", "МГТФ 0,12"], ["НВ-4 0,5", "НВ-4 0,2"]]);
    tables().forEach((table) => expect(within(table).getByRole("columnheader", { name: /Сечение/ })).toHaveAttribute("aria-sort", "descending"));
  });

  it("sorts a list shown in pages as a whole inside each block, before the page is cut", () => {
    show({ pageSize: 3 });
    fireEvent.click(within(tables()[0]).getByRole("button", { name: "Сечение" }));
    expect(tables().map(marks)).toEqual([["МГТФ 0,12", "МГТФ 0,35"], ["НВ-4 0,2"]]);
    expect(headings()).toEqual(["МГТФ 2", "НВ-4 2"]); // the count is the block's, not the page's
  });

  it("edits a cell inside a block; Tab and Enter go on into the next block", async () => {
    const save = vi.fn(async () => undefined);
    const onEdited = vi.fn();
    render(<DataTable label="Провода" rows={parts} columns={partColumns(save)} rowKey={(row) => row.id} groupBy={(row) => row.series} blocks onEdited={onEdited} />);
    const cell = (table: number, row: number) => tables()[table].querySelectorAll("tbody tr")[row].querySelectorAll("td")[2] as HTMLElement;
    fireEvent.click(cell(0, 1));
    expect(cell(0, 1)).toHaveClass("dt-active");
    fireEvent.keyDown(cell(0, 1), { key: "ArrowDown" });
    expect(cell(1, 0)).toHaveClass("dt-active"); // the next block's first row
    fireEvent.keyDown(cell(1, 0), { key: "Enter" });
    const input = within(cell(1, 0)).getByRole("textbox");
    fireEvent.change(input, { target: { value: "Кабэкс" } });
    await act(async () => { fireEvent.keyDown(input, { key: "Enter" }); });
    expect(save).toHaveBeenCalledWith(parts[2], "Кабэкс");
    expect(onEdited).toHaveBeenCalled();
    expect(cell(1, 1)).toHaveClass("dt-active");
  });

  it("puts sub-blocks under their section heading and shows each block its own columns", () => {
    render(<DataTable label="Оболочки" rows={parts} columns={partColumns()} rowKey={(row) => row.id} groupBy={(row) => row.series} blocks
      blockSection={(name) => name === "МГТФ" ? undefined : "Провода НВ"} blockColumns={(name) => name === "НВ-4" ? ["name", "maker"] : undefined} />);
    expect(screen.getByRole("heading", { level: 2, name: "МГТФ 2" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 2, name: "Провода НВ 2" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 3, name: "НВ-4 2" })).toBeInTheDocument();
    expect(within(tables()[0]).getAllByRole("columnheader")).toHaveLength(4);
    expect(within(tables()[1]).getAllByRole("columnheader").map((head) => head.textContent)).toEqual(["Марка", "Производитель"]);
    expect(tables()[1].querySelector("tbody tr")!.querySelectorAll("td:not(.dt-fill)")).toHaveLength(2);
  });

  it("is one block titled by the list when the list has no groups", () => {
    render(<DataTable label="Сечения AWG ↔ мм²" rows={parts} columns={partColumns()} rowKey={(row) => row.id} blocks />);
    expect(headings()).toEqual(["Сечения AWG ↔ мм² 4"]);
    expect(tables()).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Свернуть все" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Сечения AWG ↔ мм² 4" }));
    expect(tables()).toHaveLength(0);
  });

  it("starts open, toggles a block without opt-in, and keeps its count and accessible target", () => {
    show({ collapsibleGroups: true, foldedByDefault: true });
    const toggle = screen.getByRole("button", { name: "МГТФ 2" });
    const target = document.getElementById(toggle.getAttribute("aria-controls")!);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(target).toBeVisible();
    toggle.focus();
    expect(toggle).toHaveFocus();
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(target).toHaveAttribute("hidden");
    expect(screen.queryByText("МГТФ 0,12")).toBeNull();
    expect(tables().map(marks)).toEqual([["НВ-4 0,5", "НВ-4 0,2"]]);
    fireEvent.click(toggle);
    expect(target).not.toHaveAttribute("hidden");
    expect(tables()).toHaveLength(2);
  });

  it("folds and unfolds all blocks with one toolbar control", () => {
    show({ compactBelow: 10 }); // Block controls stay available even for a short list.
    expect(screen.getAllByRole("button", { name: "Свернуть все" })).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Свернуть все" }));
    expect(tables()).toHaveLength(0);
    expect(headings()).toEqual(["МГТФ 2", "НВ-4 2"]);
    fireEvent.click(screen.getByRole("button", { name: "Развернуть все" }));
    expect(tables()).toHaveLength(2);
  });

  it("persists folds with column widths, isolates storage keys, and restores on remount", () => {
    localStorage.setItem("erp-table:blocks-test", JSON.stringify({ widths: { name: 180 }, foldedBlocks: ["МГТФ"], foldedSections: [] }));
    const view = show();
    expect(tables().map(marks)).toEqual([["НВ-4 0,5", "НВ-4 0,2"]]);
    fireEvent.click(screen.getByRole("button", { name: "НВ-4 2" }));
    expect(readSaved("blocks-test")).toMatchObject({ widths: { name: 180 }, foldedBlocks: ["МГТФ", "НВ-4"] });
    view.rerender(<DataTable label="Провода" rows={parts} columns={partColumns()} rowKey={(row) => row.id} groupBy={(row) => row.series} blocks storageKey="other-blocks" />);
    expect(tables()).toHaveLength(2);
    expect(readSaved("other-blocks").foldedBlocks).toEqual([]);
    view.unmount();
    show();
    expect(tables()).toHaveLength(0);
  });

  it("folds every block even when the browser falls back to showing the list in pages", () => {
    show({ pageSize: 2 });
    expect(tables()).toHaveLength(1);
    fireEvent.click(screen.getByRole("button", { name: "Свернуть все" }));
    expect(readSaved("blocks-test").foldedBlocks).toEqual(["МГТФ", "НВ-4"]);
    expect(tables()).toHaveLength(0);
  });

  it.each(["search", "filter", "chip"])("temporarily opens matching blocks for a %s and preserves saved folds", (mode) => {
    show({ columns: partColumns().map((column) => ({ ...column, filter: column.key === "maker" })) });
    fireEvent.click(screen.getByRole("button", { name: "Свернуть все" }));
    const saved = readSaved("blocks-test").foldedBlocks;
    const narrow = (value: boolean) => {
      if (mode === "search") fireEvent.change(screen.getByRole("searchbox"), { target: { value: value ? "НВ-4" : "" } });
      else if (mode === "chip") fireEvent.click(screen.getByRole("button", { name: /^Без производителя/ }));
      else {
        if (!screen.queryByRole("combobox", { name: "Фильтр: Производитель" })) fireEvent.click(screen.getByRole("button", { name: /^Фильтры/ }));
        fireEvent.change(screen.getByRole("combobox", { name: "Фильтр: Производитель" }), { target: { value: value ? "Спецкабель" : "" } });
      }
    };
    narrow(true);
    expect(tables().length).toBeGreaterThan(0);
    expect(readSaved("blocks-test").foldedBlocks).toEqual(saved);
    fireEvent.click(screen.getByRole("button", { name: mode === "search" ? "НВ-4 2" : "НВ-4 1" }));
    expect(tables()).toHaveLength(0);
    narrow(false);
    expect(tables()).toHaveLength(0);
    narrow(true);
    expect(tables().length).toBeGreaterThan(0);
    expect(readSaved("blocks-test").foldedBlocks).toEqual(saved);
  });

  it("folds a whole section, keeps child choices, restores it, and opens it for matching searches", () => {
    const props = { blockSection: (name: string) => name === "НВ-4" ? "Провода НВ" : undefined };
    let view = show(props);
    fireEvent.click(screen.getByRole("button", { name: "НВ-4 2" }));
    const section = screen.getByRole("button", { name: "Провода НВ 2" });
    const controls = section.getAttribute("aria-controls")!.split(" ").map((id) => document.getElementById(id));
    fireEvent.click(section);
    expect(section).toHaveAttribute("aria-expanded", "false");
    expect(controls.every((node) => node?.hasAttribute("hidden"))).toBe(true);
    expect(screen.queryByRole("button", { name: "НВ-4 2" })).toBeNull();
    view.unmount();
    view = show(props);
    expect(screen.getByRole("button", { name: "Провода НВ 2" })).toHaveAttribute("aria-expanded", "false");
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "НВ-4" } });
    expect(screen.getByRole("button", { name: "Провода НВ 2" })).toHaveAttribute("aria-expanded", "true");
    expect(tables()).toHaveLength(1);
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "" } });
    expect(screen.getByRole("button", { name: "Провода НВ 2" })).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(screen.getByRole("button", { name: "Провода НВ 2" }));
    expect(screen.getByRole("button", { name: "НВ-4 2" })).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(screen.getByRole("button", { name: "Развернуть все" }));
    expect(tables()).toHaveLength(2);
  });

  it("tolerates malformed saved folds and unavailable storage", () => {
    localStorage.setItem("erp-table:blocks-test", JSON.stringify({ foldedBlocks: "wrong", foldedSections: [null, 7] }));
    const get = vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("disabled"); });
    const set = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("full"); });
    try {
      show();
      fireEvent.click(screen.getByRole("button", { name: "Свернуть все" }));
      expect(tables()).toHaveLength(0);
      fireEvent.click(screen.getByRole("button", { name: "Развернуть все" }));
      expect(tables()).toHaveLength(2);
    } finally { get.mockRestore(); set.mockRestore(); }
    expect(readSaved("blocks-test")).toMatchObject({ foldedBlocks: [], foldedSections: [] });
  });

  it.each(["block", "section"])("refreshes paste and arrow targets when a %s folds after selecting a cell", async (mode) => {
    const save = vi.fn(async () => undefined);
    const tail = { ...parts[0], id: "tail", name: "Другой провод", series: "Другое" };
    show({ rows: [...parts, tail], columns: partColumns(save), blockSection: (name) => name === "НВ-4" ? "Провода НВ" : undefined });
    const cell = (id: string) => document.querySelector<HTMLElement>(`td[data-row="${id}"][data-col="maker"]`)!;
    fireEvent.click(cell("b"));
    fireEvent.click(screen.getByRole("button", { name: mode === "block" ? "НВ-4 2" : "Провода НВ 2" }));
    await act(async () => { fireEvent.paste(cell("b"), { clipboardData: { getData: () => "Первый\nВторой" } }); });
    expect(save.mock.calls).toEqual([[parts[1], "Первый"], [tail, "Второй"]]);
    fireEvent.keyDown(cell("b"), { key: "ArrowDown" });
    expect(cell("tail")).toHaveClass("dt-active");
    fireEvent.keyDown(cell("tail"), { key: "ArrowUp" });
    expect(cell("b")).toHaveClass("dt-active");
    fireEvent.click(screen.getByRole("button", { name: mode === "block" ? "НВ-4 2" : "Провода НВ 2" }));
    save.mockClear();
    await act(async () => { fireEvent.paste(cell("b"), { clipboardData: { getData: () => "Первый\nВторой" } }); });
    expect(save.mock.calls).toEqual([[parts[1], "Первый"], [parts[2], "Второй"]]);
  });

  it.each(["block", "section"])("excludes a folded %s from Shift-selection and the bulk action", async (mode) => {
    const run = vi.fn();
    const tail = { ...parts[0], id: "tail", name: "Другой провод", series: "Другое" };
    show({ rows: [...parts, tail], bulkActions: [{ label: "Действие", run }],
      blockSection: (name) => name === "НВ-4" ? "Провода НВ" : undefined });
    fireEvent.click(screen.getByRole("checkbox", { name: "Выбрать b" }));
    fireEvent.click(screen.getByRole("button", { name: mode === "block" ? "НВ-4 2" : "Провода НВ 2" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Выбрать tail" }), { shiftKey: true });
    expect(screen.getByRole("toolbar")).toHaveTextContent("Выбрано: 2");
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Действие" })); });
    expect(run).toHaveBeenCalledWith([parts[1], tail]);
  });

  it("excludes previously selected folded rows from bulk actions", async () => {
    const run = vi.fn();
    show({ bulkActions: [{ label: "Действие", run }] });
    fireEvent.click(screen.getByRole("checkbox", { name: "Выбрать a" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Выбрать c" }));
    fireEvent.click(screen.getByRole("button", { name: /^НВ-4 2/ }));
    expect(screen.getByRole("toolbar")).toHaveTextContent("Выбрано: 1");
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Действие" })); });
    expect(run).toHaveBeenCalledWith([parts[0]]);
  });

  it.each(["block", "section"])("moves a folded %s's active cell to the first visible editable cell and restores Tab entry", (mode) => {
    const save = vi.fn(async () => undefined);
    show({ columns: partColumns(save).map((column) => column.edit
      ? { ...column, edit: { ...column.edit, enabled: (row) => row.id !== "a" } } : column),
      blockSection: (name) => name === "НВ-4" ? "Провода НВ" : undefined });
    const cell = (id: string) => document.querySelector<HTMLElement>(`td[data-row="${id}"][data-col="maker"]`)!;
    fireEvent.click(cell("c"));
    expect(cell("c")).toHaveFocus();
    fireEvent.click(screen.getByRole("button", { name: mode === "block" ? "НВ-4 2" : "Провода НВ 2" }));
    expect(cell("b")).toHaveClass("dt-active");
    expect(cell("b")).toHaveFocus();
    expect(document.querySelectorAll('td[tabindex="0"]')).toHaveLength(1);
    expect(cell("b")).toHaveAttribute("tabindex", "0");
    fireEvent.click(screen.getByRole("button", { name: "МГТФ 2" }));
    expect(document.querySelectorAll("td.dt-active")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Развернуть все" }));
    expect(document.querySelectorAll('td[tabindex="0"]')).toHaveLength(1);
    expect(cell("b")).toHaveAttribute("tabindex", "0");
  });

  it("skips folded sections when moving between editable blocks or pasting multiple rows", async () => {
    const save = vi.fn(async () => undefined);
    const tail = { ...parts[0], id: "tail", name: "Другой провод", series: "Другое" };
    show({ rows: [...parts, tail], columns: partColumns(save), blockSection: (name) => name === "НВ-4" ? "Провода НВ" : undefined });
    fireEvent.click(screen.getByRole("button", { name: "Провода НВ 2" }));
    const lastFirst = tables()[0].querySelectorAll("tbody tr")[1].querySelectorAll("td")[2];
    const next = tables()[1].querySelector("tbody tr")!.querySelectorAll("td")[2];
    fireEvent.click(lastFirst);
    fireEvent.keyDown(lastFirst, { key: "ArrowDown" });
    expect(next).toHaveClass("dt-active");
    fireEvent.click(lastFirst);
    await act(async () => { fireEvent.paste(lastFirst, { clipboardData: { getData: () => "Первый\nВторой" } }); });
    expect(save.mock.calls).toEqual([[parts[1], "Первый"], [tail, "Второй"]]);
  });
});

it("opens groups folded by default, a click opens one, a search opens them all", () => {
  render(<DataTable rows={rows} columns={columns} rowKey={(row) => row.id} label="Склад" groupBy={(row) => row.supplier} collapsibleGroups foldedByDefault />);
  expect(screen.queryByText("Разъём Molex")).toBeNull();
  const fold = screen.getByRole("button", { name: /Кабель-Торг/ });
  expect(fold.getAttribute("aria-expanded")).toBe("false");
  fireEvent.click(fold);
  expect(screen.getByText("Разъём Molex")).toBeTruthy();
  expect(screen.queryByText("Разъём JST XH")).toBeNull();
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "разъём" } });
  expect(screen.getByText("Разъём JST XH")).toBeTruthy();
  expect(screen.getByText("Разъём Molex")).toBeTruthy();
});

it("opens and folds every group of a folded list at once", () => {
  render(<DataTable rows={rows} columns={columns} rowKey={(row) => row.id} label="Склад" groupBy={(row) => row.supplier} collapsibleGroups foldedByDefault />);
  fireEvent.click(screen.getByRole("button", { name: "Развернуть все" }));
  expect(screen.getByText("Разъём JST XH")).toBeTruthy();
  expect(screen.getByText("Разъём Molex")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Свернуть все" }));
  expect(screen.queryByText("Разъём Molex")).toBeNull();
});

it("renderAll puts every row in the table with no «Показать ещё»; the default still pages", () => {
  const many: Row[] = Array.from({ length: 1600 }, (_, at) => ({ id: String(at), name: `Провод ${at}`, supplier: "А", qty: at, status: "" }));
  const start = performance.now();
  const { unmount } = render(<DataTable rows={many} columns={columns} rowKey={(row) => row.id} renderAll />);
  const took = performance.now() - start;
  expect(screen.getAllByRole("row")).toHaveLength(1601);
  expect(screen.queryByRole("button", { name: "Показать ещё" })).toBeNull();
  console.info(`renderAll 1600 rows: ${Math.round(took)} ms`);
  unmount();
  render(<DataTable rows={many} columns={columns} rowKey={(row) => row.id} />);
  expect(screen.getAllByRole("row")).toHaveLength(201);
  expect(screen.getByRole("button", { name: "Показать ещё" })).toBeInTheDocument();
});

describe("server-paged lists: countText, exportValue, openRow", () => {
  it("keeps the footer and the export as they were without the new props", () => {
    render(<DataTable rows={rows} columns={columns} rowKey={(row) => row.id} />);
    expect(screen.getByText("Показано 3 из 3")).toBeInTheDocument();
    expect(tableText(rows.slice(0, 1), columns.slice(0, 3))).toBe("Наименование\tПоставщик\tКол-во\r\nРазъём JST XH\tЧип и Дип\t10\r\n");
  });

  it("words the footer by countText while no client filter narrows the rows", () => {
    render(<DataTable rows={rows} columns={columns} rowKey={(row) => row.id} countText={(shown) => `Показано ${shown} КБ из 120`} />);
    expect(screen.getByText("Показано 3 КБ из 120")).toBeInTheDocument();
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "Molex" } });
    expect(screen.getByText("Показано 1 из 1 (всего 3)")).toBeInTheDocument();
  });

  it("exports exportValue instead of the raw value", () => {
    const dated: DataColumn<Row>[] = [{ key: "qty", title: "Кол-во", value: (row) => row.qty, numeric: true, exportValue: (row) => `${row.qty},5` }];
    expect(tableText(rows.slice(0, 2), dated)).toBe("Кол-во\r\n10,5\r\n2,5\r\n");
  });

  it("opens the row of openRow and opens it again on a new object after the user collapsed it", () => {
    const detail = (row: Row) => <p>Подробно: {row.name}</p>;
    const view = render(<DataTable rows={rows} columns={columns} rowKey={(row) => row.id} renderDetail={detail} openRow={{ key: "3" }} />);
    expect(screen.getByText("Подробно: Разъём Molex")).toBeInTheDocument();
    fireEvent.click(screen.getByText("Разъём Molex"));
    expect(screen.queryByText("Подробно: Разъём Molex")).not.toBeInTheDocument();
    view.rerender(<DataTable rows={rows} columns={columns} rowKey={(row) => row.id} renderDetail={detail} openRow={{ key: "3" }} />);
    expect(screen.getByText("Подробно: Разъём Molex")).toBeInTheDocument();
  });
});

describe("Excel: текст, похожий на формулу или число, остаётся текстом", () => {
  it("один пробел в начале перед «=», «+», «-», «@», табуляцией, CR и LF; отрицательные числа, даты и одиночный «-» — как есть", () => {
    expect(excelSafe("=1+1")).toBe(" =1+1");
    expect(excelSafe("@SUM(A1)")).toBe(" @SUM(A1)");
    expect(excelSafe("-5")).toBe("-5");
    expect(excelSafe("-1,5")).toBe("-1,5");
    expect(excelSafe("-5 шт")).toBe(" -5 шт");
    expect(excelSafe("+7 900 555-01-91")).toBe(" +7 900 555-01-91");
    expect(excelSafe("+79005550191")).toBe(" +79005550191");
    expect(excelSafe("+3")).toBe(" +3");
    expect(excelSafe("\tзаметка")).toBe(" \tзаметка");
    expect(excelSafe("\r=1")).toBe(" \r=1");
    expect(excelSafe("\n=1")).toBe(" \n=1");
    expect(excelSafe("08.12.2026")).toBe("08.12.2026");
    expect(excelSafe("-")).toBe("-");
    expect(excelSafe("Жгут = 2 шт")).toBe("Жгут = 2 шт");
  });

  it("tableText: число остаётся числом; табуляция и перевод строки в начале становятся одним пробелом перед текстом", () => {
    type Note = { id: string; note: string; qty: number; phone: string };
    const columns: DataColumn<Note>[] = [
      { key: "note", title: "Комментарий", value: (row) => row.note },
      { key: "qty", title: "Кол-во", value: (row) => row.qty, numeric: true },
      { key: "phone", title: "Телефон", value: (row) => row.phone },
    ];
    expect(tableText([
      { id: "1", note: "\t=HYPERLINK(\"x\")", qty: -5, phone: "+7 900 000-00-00" },
      { id: "2", note: "\n=1", qty: 3, phone: "+79005550191" },
      { id: "3", note: "@SUM(A1)", qty: 0, phone: "-5 шт" },
    ], columns)).toBe("Комментарий\tКол-во\tТелефон\r\n"
      + " =HYPERLINK(\"x\")\t-5\t +7 900 000-00-00\r\n"
      + " =1\t3\t +79005550191\r\n"
      + " @SUM(A1)\t0\t -5 шт\r\n");
  });
});
