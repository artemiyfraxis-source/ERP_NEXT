import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { WarehousePage } from "./WarehousePage";
import type { WarehouseLot } from "./api";
import { capturePrintFrames } from "./testPrintFrames";
import { forgetPersonalViews } from "./personalViews";
import { defaultLayout, readLayout } from "./WarehouseColumns";
import { shopToday } from "./serverTime";

const lot: WarehouseLot = {
  id: "40000000-0000-0000-0000-000000000001",
  version: 4,
  warehouse: "ЦАР",
  grn: "FRX.26.0000001",
  package: "",
  article: "GHR-04V-S",
  series: "LOT-2409",
  name: "Разъём",
  item_type: "Комплектующие",
  purpose: "FRX.001",
  unit: "шт",
  storage_location: "1F4",
  inbound: "10",
  written_off: "0",
  reserved: "0",
  balance: "10",
  available: "10",
  source_receiving_ids: ["20000000-0000-0000-0000-000000000001"],
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); forgetPersonalViews(); });

/** The reference tools of the page sit behind «Ещё ▾». */
async function openMore() {
  fireEvent.click(await screen.findByRole("button", { name: /^Ещё/ }));
  return within(screen.getByRole("menu"));
}

/** The lot window's rare actions sit behind its own «Ещё ▾». */
async function lotMenu(name: string) {
  const dialog = within(await screen.findByRole("dialog", { name: /^Партия / }));
  fireEvent.click(dialog.getByRole("button", { name: /^Ещё/ }));
  fireEvent.click(dialog.getByRole("menuitem", { name }));
}

it("warns instead of printing when nothing is waiting to be put away", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock") return json({ lots: [], total: 0, truncated: 0, next_cursor: null });
    if (path === "/api/receiving/putaway-sheet") {
      return json({
        detail: "Нет позиций для раскладки: нужны строки «Принято» с ГРН и пустым местом на складе.",
      }, 422);
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);
  // The first test of the file pays for the cold import; under a full parallel run 1 s is not enough.
  fireEvent.click(await screen.findByRole("button", { name: "Лист перемещения" }, { timeout: 5000 }));

  expect(await screen.findByRole("alert", {}, { timeout: 5000 })).toHaveTextContent("Нет позиций для раскладки");
});

it("prints a putaway sheet for accepted lots waiting for a shelf — same mechanism as FF-8", async () => {
  const printed = capturePrintFrames();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock") return json({ lots: [], total: 0, truncated: 0, next_cursor: null });
    if (path === "/api/receiving/putaway-sheet") {
      return json({ sheet: {
        title: "ЛИСТ ПЕРЕМЕЩЕНИЯ НА СКЛАД",
        subtitle: "Позиций: 1 · сформирован 29.09.2026 10:00",
        columns: ["№", "Наименование", "ГРН", "Пакет", "Кол-во", "Ед.", "Место на складе"],
        rows: [["1", "Разъём", "FRX.26.0000001", "", "10", "шт", ""]],
        note: "",
        sign: "Разложил: ______________________        Дата: ______________",
      } });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: "Лист перемещения" }));

  await waitFor(() => expect(printed.print).toHaveBeenCalled());
  const written = printed.html[0];
  expect(written).toContain("ЛИСТ ПЕРЕМЕЩЕНИЯ НА СКЛАД");
  expect(written).toContain("Разъём");
  expect(written).toContain("FRX.26.0000001");
  expect(written).toContain("Разложил:");
});

it("writes off stock with its optimistic version and stated reason", async () => {
  let writeoff: Record<string, unknown> | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock") return json({ lots: [lot], total: 1, truncated: 0, next_cursor: null });
    if (path.endsWith("/writeoff") && init?.method === "POST") {
      writeoff = JSON.parse(String(init.body));
      return json({ lot: { ...lot, version: 5, written_off: "2", balance: "8" } });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Списать…" }));
  fireEvent.change(await screen.findByLabelText("Количество"), {
    target: { value: "2" },
  });
  expect(screen.getByLabelText("Назначение списания")).toBeRequired();
  fireEvent.change(screen.getByLabelText("Назначение списания"), {
    target: { value: " FRX.001 " },
  });
  fireEvent.change(screen.getByLabelText("Основание"), {
    target: { value: "Выдача в производство" },
  });
  fireEvent.change(screen.getByLabelText("Дата списания"), { target: { value: "2026-09-01" } });
  fireEvent.click(screen.getByRole("button", { name: "Списать" }));

  await waitFor(() => expect(writeoff).toEqual({
    version: 4,
    quantity: "2",
    purpose: "FRX.001",
    reason: "Выдача в производство",
    date: "2026-09-01",
  }));
});

it("scrap shows the fixed destination of its reason and sends no purpose", async () => {
  let writeoff: Record<string, unknown> | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock") return json({ lots: [lot], total: 1, truncated: 0, next_cursor: null });
    if (path.endsWith("/writeoff") && init?.method === "POST") {
      writeoff = JSON.parse(String(init.body));
      return json({ lot: { ...lot, version: 5, written_off: "1", balance: "9" } });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Списать…" }));
  fireEvent.change(await screen.findByLabelText("Количество"), { target: { value: "1" } });
  fireEvent.change(screen.getByLabelText("Основание"), { target: { value: "Брак" } });
  const destination = screen.getByLabelText("Назначение списания") as HTMLInputElement;
  expect(destination.value).toBe("Утилизация — брак");
  expect(destination.readOnly).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Списать" }));
  await waitFor(() => expect(writeoff).toMatchObject({ quantity: "1", purpose: "", reason: "Брак" }));
});

it("offers «Выдача в производство» as the write-off basis and needs a purpose before writing off", async () => {
  let writeoff: Record<string, unknown> | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock") return json({ lots: [lot], total: 1, truncated: 0, next_cursor: null });
    if (path.endsWith("/writeoff") && init?.method === "POST") {
      writeoff = JSON.parse(String(init.body));
      return json({ lot: { ...lot, version: 5, written_off: "1", balance: "9" } });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Списать…" }));
  expect(screen.getByRole("dialog", { name: "Списать" })).toBeInTheDocument();
  expect(screen.getByLabelText("Основание")).toHaveValue("Выдача в производство");
  fireEvent.change(screen.getByLabelText("Количество"), { target: { value: "1" } });
  fireEvent.change(screen.getByLabelText("Назначение списания"), { target: { value: "   " } });
  expect(screen.getByLabelText("Назначение списания")).toBeInvalid();
  fireEvent.change(screen.getByLabelText("Назначение списания"), { target: { value: "Иванов" } });
  expect(screen.getByLabelText("Назначение списания")).toBeValid();
  fireEvent.click(screen.getByRole("button", { name: "Списать" }));

  await waitFor(() => expect(writeoff).toEqual({ version: 4, quantity: "1", purpose: "Иванов", reason: "Выдача в производство", date: shopToday() }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Списать" })).not.toBeInTheDocument());
});

it("returns a write-off to the lot with where it comes back from", async () => {
  const written = { ...lot, written_off: "4", balance: "6", available: "6" };
  let returned: Record<string, unknown> | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock") return json({ lots: [returned ? { ...written, version: 5, written_off: "1", balance: "9", available: "9" } : written], total: 1, truncated: 0, next_cursor: null });
    if (path === `/api/stock/batches/${lot.id}/return` && init?.method === "POST") {
      returned = JSON.parse(String(init.body));
      return json({ lot: { ...written, version: 5, written_off: "1", balance: "9", available: "9" } });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  await lotMenu("Вернуть на склад…");
  expect(screen.getByLabelText("Количество возврата")).toHaveAttribute("placeholder", "не больше 4");
  expect(screen.getByLabelText("Откуда возврат")).toBeRequired();
  fireEvent.change(screen.getByLabelText("Количество возврата"), { target: { value: "3" } });
  fireEvent.change(screen.getByLabelText("Откуда возврат"), { target: { value: " FRX.001 " } });
  fireEvent.change(screen.getByLabelText("Основание возврата"), { target: { value: "Возврат: ошибочное списание" } });
  fireEvent.click(screen.getByRole("button", { name: "Вернуть" }));

  await waitFor(() => expect(returned).toEqual({
    version: 4,
    quantity: "3",
    source: "FRX.001",
    reason: "Возврат: ошибочное списание",
  }));
  await waitFor(() => expect(screen.queryByLabelText("Откуда возврат")).not.toBeInTheDocument());
});

function returnStock(destinations: unknown[] | null) {
  const written = { ...lot, written_off: "4", balance: "6", available: "6" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock") return json({ lots: [written], total: 1, truncated: 0, next_cursor: null });
    if (path === `/api/stock/batches/${lot.id}/issued-to`) {
      if (destinations === null) throw new Error("no history");
      return json({ destinations });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
}

async function openReturn() {
  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  await lotMenu("Вернуть на склад…");
}

const out = (name: string, outstanding: string) => ({ name, written_off: "4", returned: "0", outstanding, unit: "шт", last_date: "2026-09-21T12:00:00" });

it("lists where the lot was issued to and caps the return by the chosen destination", async () => {
  returnStock([out("FRX.001", "3"), out("Иванов", "1")]);
  await openReturn();

  const group = await screen.findByRole("group", { name: "Куда выдавали" });
  expect(within(group).getAllByRole("button").map((button) => button.textContent)).toEqual(["FRX.001 · осталось 3 шт", "Иванов · осталось 1 шт"]);
  expect(screen.getByLabelText("Откуда возврат")).toHaveValue("");
  fireEvent.click(within(group).getByRole("button", { name: /Иванов/ }));

  expect(screen.getByLabelText("Откуда возврат")).toHaveValue("Иванов");
  expect(screen.getByLabelText("Количество возврата")).toHaveAttribute("placeholder", "не больше 1");
});

it("preselects the only destination of the lot", async () => {
  returnStock([out("FRX.001", "3")]);
  await openReturn();

  await waitFor(() => expect(screen.getByLabelText("Откуда возврат")).toHaveValue("FRX.001"));
  expect(screen.getByLabelText("Количество возврата")).toHaveAttribute("placeholder", "не больше 3");
});

it("keeps «Откуда» free text over the whole lot when it has no issue history", async () => {
  returnStock([]);
  await openReturn();

  await waitFor(() => expect(screen.getByLabelText("Откуда возврат")).toBeRequired());
  expect(screen.queryByRole("group", { name: "Куда выдавали" })).not.toBeInTheDocument();
  expect(screen.getByLabelText("Откуда возврат")).toHaveValue("");
  expect(screen.getByLabelText("Количество возврата")).toHaveAttribute("placeholder", "не больше 4");
});

it("offers no return on a lot that was never written off", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock") return json({ lots: [lot], total: 1, truncated: 0, next_cursor: null });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  const dialog = within(await screen.findByRole("dialog", { name: /^Партия / }));
  fireEvent.click(dialog.getByRole("button", { name: /^Ещё/ }));

  expect(dialog.getByRole("menuitem", { name: "Позиция номенклатуры…" })).toBeInTheDocument();
  expect(dialog.queryByRole("menuitem", { name: "Вернуть на склад…" })).not.toBeInTheDocument();
});

it("one «Правка» form saves article, name, supplier lot and place in one row edit, then shows the lot again", async () => {
  let payload: unknown;
  const calls: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    calls.push(`${init?.method ?? "GET"} ${path}`);
    if (path.split("?")[0] === "/api/stock" && !init?.method) return json({ lots: [lot], total: 1, truncated: 0, next_cursor: null });
    if (path.endsWith("/row") && init?.method === "PUT") {
      payload = JSON.parse(String(init.body));
      return json({ lot: { ...lot, version: 5, article: "CON-001", name: "Разъём питания", series: "LOT-2410", storage_location: "2B3" }, changes: [], message: "" });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Правка…" }));
  const form = within(screen.getByRole("form", { name: "Правка партии" }));
  // Every field once, one save.
  expect(form.getAllByLabelText(/^Наименование/)).toHaveLength(1);
  expect(form.getAllByRole("button", { name: /^Сохранить/ })).toHaveLength(1);
  fireEvent.change(form.getByLabelText(/^Артикул номенклатуры/), { target: { value: "CON-001" } });
  fireEvent.change(form.getByLabelText("Наименование"), { target: { value: "Разъём питания" } });
  fireEvent.change(form.getByLabelText("Партия поставщика"), { target: { value: "LOT-2410" } });
  fireEvent.change(form.getByLabelText("Место хранения"), { target: { value: "2B3" } });
  fireEvent.click(form.getByRole("button", { name: /^Сохранить 4\sправки$/ }));

  await waitFor(() => expect(payload).toEqual({
    version: 4,
    article: "CON-001",
    name: "Разъём питания",
    series: "LOT-2410",
    storage_location: "2B3",
  }));
  expect(calls.filter((call) => call.startsWith("PUT"))).toHaveLength(1);
  // Back in the lot window, with the saved values.
  const card = within(await screen.findByRole("dialog", { name: /^Партия / }));
  expect(card.getByRole("heading", { level: 2 })).toHaveTextContent("Разъём питания");
  expect(card.getByText("2B3")).toBeInTheDocument();
});

it("«Правка» shows a server refusal under its field and a stale lot at the top, never saving silently", async () => {
  let answer = json({ detail: "Артикул обязателен" }, 422);
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock" && !init?.method) return json({ lots: [lot], total: 1, truncated: 0, next_cursor: null });
    if (path.endsWith("/row") && init?.method === "PUT") return answer;
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Правка…" }));
  const form = within(screen.getByRole("form", { name: "Правка партии" }));
  // A required field left empty is refused under it before anything is sent.
  fireEvent.change(form.getByLabelText(/^Ед\. изм\./), { target: { value: " " } });
  fireEvent.click(form.getByRole("button", { name: /^Сохранить 1\sправку$/ }));
  expect(await form.findByText("Ед. изм. — обязательное поле.")).toBeInTheDocument();
  expect(form.getByLabelText(/^Ед\. изм\./)).toHaveAttribute("aria-invalid", "true");
  fireEvent.change(form.getByLabelText(/^Ед\. изм\./), { target: { value: "шт" } });

  fireEvent.change(form.getByLabelText(/^Артикул номенклатуры/), { target: { value: "X" } });
  fireEvent.click(form.getByRole("button", { name: /^Сохранить 1\sправку$/ }));
  expect(await form.findByText("Артикул обязателен")).toHaveAttribute("id", "lot-edit-article-error");

  answer = json({ detail: "Партия изменилась после загрузки формы" }, 409);
  fireEvent.click(form.getByRole("button", { name: /^Сохранить 1\sправку$/ }));
  expect(await form.findByText(/^Не сохранено: Партия изменилась после загрузки формы\. Читаем партию заново/)).toBeInTheDocument();
  expect(screen.getByRole("form", { name: "Правка партии" })).toBeInTheDocument();
});

it("asks in an ERP window before closing «Правка» with typed changes", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock" && !init?.method) return json({ lots: [lot], total: 1, truncated: 0, next_cursor: null });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Правка…" }));
  const form = within(screen.getByRole("form", { name: "Правка партии" }));
  fireEvent.change(form.getByLabelText("Наименование"), { target: { value: "Разъём питания" } });
  fireEvent.click(form.getByRole("button", { name: "Отмена" }));
  const ask = within(await screen.findByRole("dialog", { name: "Несохранённые правки" }));
  fireEvent.click(ask.getByRole("button", { name: "Вернуться к правкам" }));
  expect(form.getByLabelText("Наименование")).toHaveValue("Разъём питания");
  fireEvent.click(form.getByRole("button", { name: "Закрыть окно" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Несохранённые правки" })).getByRole("button", { name: "Уйти без сохранения" }));
  // Back to the lot, nothing sent.
  expect(await screen.findByRole("dialog", { name: /^Партия / })).toBeInTheDocument();
  expect(screen.queryByRole("form", { name: "Правка партии" })).toBeNull();
});

it("renders the target stock table and sends its filters to the native API", async () => {
  const paths: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    paths.push(String(input));
    return json({ lots: [lot], total: 1, truncated: 0, next_cursor: null });
  });

  render(<WarehousePage />);
  expect(await screen.findByRole("columnheader", { name: "ГРН" })).toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: /^Артикул/ })).toHaveAttribute("aria-sort", "ascending");
  expect(screen.getByRole("columnheader", { name: "Место" })).toBeInTheDocument();
  expect(await screen.findByText("FRX.26.0000001")).toBeInTheDocument();

  fireEvent.change(screen.getByLabelText("Поиск по складу"), {
    target: { value: "разъём" },
  });
  fireEvent.change(screen.getByLabelText("Склад"), {
    target: { value: "ЦАР" },
  });
  fireEvent.click(screen.getByLabelText("показывать нулевые"));

  await waitFor(() => expect(paths).toContain(
    "/api/stock?sort=article&group=series&q=%D1%80%D0%B0%D0%B7%D1%8A%D1%91%D0%BC&zero=true&warehouse=%D0%A6%D0%90%D0%A0",
  ));
});

it("groups article rows by manufacturer series", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lots: [lot], total: 1, truncated: 0, next_cursor: null }));

  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  fireEvent.change(screen.getByLabelText("Группировка склада"), { target: { value: "series" } });

  expect(screen.getByText(/^LOT-2409 · 1\sартикул$/)).toBeInTheDocument();
  expect(screen.getByText("GHR-04V-S")).toBeInTheDocument();
});

it("groups article rows by ГРН, packages of one ГРН under one header", async () => {
  const second = { ...lot, id: "40000000-0000-0000-0000-000000000002", package: "2", article: "GHR-06V-S" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lots: [lot, second], total: 2, truncated: 0, next_cursor: null }));

  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  fireEvent.change(screen.getByLabelText("Группировка склада"), { target: { value: "grn" } });

  expect(screen.getByText(/^FRX\.26\.0000001 · 2\sартикула$/)).toBeInTheDocument();
  expect(screen.getByText("GHR-06V-S")).toBeInTheDocument();
});

it("opens the lot window by a click anywhere on the row; × closes it", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lots: [lot], total: 1, truncated: 0, next_cursor: null }));

  render(<WarehousePage />);
  fireEvent.click(await screen.findByText("GHR-04V-S"));
  const dialog = within(await screen.findByRole("dialog", { name: "Партия FRX.26.0000001" }));
  // No card is put into the table: the window is the card.
  expect(document.querySelector(".stock-cards-row")).toBeNull();
  // The main action is the last of the bottom row; the rare ones are behind «Ещё ▾».
  const bottom = dialog.getAllByRole("button").filter((button) => button.closest(".lot-window-foot"));
  expect(bottom.map((button) => button.textContent)).toEqual(["Ещё ▾", "Этикетка…", "Правка…", "Переместить…", "Списать…"]);
  expect(bottom[bottom.length - 1]).toHaveClass("primary");
  expect(dialog.getByText("Назначение")).toBeInTheDocument();
  fireEvent.click(dialog.getByRole("button", { name: "Закрыть окно" }));
  expect(screen.queryByRole("dialog", { name: "Партия FRX.26.0000001" })).not.toBeInTheDocument();
});

it("keeps an unnamed legacy lot expandable so its article can be entered", async () => {
  const unnamed = { ...lot, article: "", name: "", series: "", grn: "OLD.26.0000299" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lots: [unnamed], total: 1, truncated: 0, next_cursor: null }));

  render(<WarehousePage />);
  expect(await screen.findByText("Без наименования")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /^Открыть партию/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Правка…" }));

  const form = within(screen.getByRole("form", { name: "Правка партии" }));
  expect(form.getByRole("button", { name: "Сохранить" })).toBeDisabled();
  expect(form.getByLabelText(/^Артикул номенклатуры/)).toHaveValue("");
});

const page2 = { ...lot, id: "40000000-0000-0000-0000-000000000002", grn: "FRX.26.0000002", balance: "5", available: "4" };

it("shows the first server page at once and joins the next page on «Показать ещё»", async () => {
  const paths: string[] = [];
  let release!: () => void;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path !== "/api/stock/item-types" && !path.startsWith("/api/stock/totals") && !path.startsWith("/api/purchasing") && !path.startsWith("/api/auth/ui-settings")) paths.push(path);
    if (path.split("?")[0] === "/api/stock" && !path.includes("after=")) return json({ lots: [lot], total: 2, truncated: 1, next_cursor: "cursor-1" });
    if (path === "/api/stock?after=cursor-1&sort=article&group=series") { await gate; return json({ lots: [page2], total: 2, truncated: 0, next_cursor: null }); }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);

  // The first page is on screen while the page2 was never asked for.
  expect(await screen.findByRole("button", { name: /^Открыть партию/ })).toBeInTheDocument();
  expect(paths).toEqual(["/api/stock?sort=article&group=series"]);
  expect(screen.getByRole("status")).toHaveTextContent("Показано 1 из 2");

  fireEvent.click(screen.getByRole("button", { name: "Показать ещё" }));
  expect(await screen.findByRole("button", { name: "Загружаем…" })).toBeDisabled();
  release();
  // Owner 27.10.2026: a row is one lot — the second page's lot of the same article is its own row.
  await waitFor(() => expect(screen.getAllByRole("button", { name: /^Открыть партию/ })).toHaveLength(2));
  expect(screen.queryByRole("button", { name: "Показать ещё" })).toBeNull();
});

it("«Загрузить всё» reads every remaining page", async () => {
  const third = { ...lot, id: "40000000-0000-0000-0000-000000000003", grn: "FRX.26.0000003" };
  const paths: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path !== "/api/stock/item-types" && !path.startsWith("/api/stock/totals") && !path.startsWith("/api/purchasing") && !path.startsWith("/api/auth/ui-settings")) paths.push(path);
    if (path.split("?")[0] === "/api/stock" && !path.includes("after=")) return json({ lots: [lot], total: 3, truncated: 2, next_cursor: "c1" });
    if (path === "/api/stock?after=c1&sort=article&group=series") return json({ lots: [page2], total: 3, truncated: 1, next_cursor: "c2" });
    if (path === "/api/stock?after=c2&sort=article&group=series") return json({ lots: [third], total: 3, truncated: 0, next_cursor: null });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: "Загрузить всё" }));
  await waitFor(() => expect(screen.getAllByRole("button", { name: /^Открыть партию/ })).toHaveLength(3));
  expect(paths).toEqual(["/api/stock?sort=article&group=series", "/api/stock?after=c1&sort=article&group=series", "/api/stock?after=c2&sort=article&group=series"]);
});

it("shows the same group totals on page 1 as after «Загрузить всё», the numbers come from the server; a row is one lot", async () => {
  const totals = {
    group: "series",
    groups: [{ group: "LOT-2409", articles: 1, balance: "15", reserved: "0", available: "14", lots: 2, units: ["шт"] }],
    articles: [{ group: "LOT-2409", article: "ghr-04v-s", balance: "15", reserved: "0", available: "14", lots: 2, units: ["шт"] }],
  };
  const requested: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    requested.push(path);
    if (path.startsWith("/api/stock/totals")) return json(totals);
    if (path.split("?")[0] === "/api/stock" && !path.includes("after=")) return json({ lots: [lot], total: 2, truncated: 1, next_cursor: "cursor-1" });
    if (path === "/api/stock?after=cursor-1&sort=article&group=series") return json({ lots: [page2], total: 2, truncated: 0, next_cursor: null });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);
  const header = await screen.findByText(/2\sпартии · остаток 15 шт/);
  expect(screen.getByText(/^LOT-2409 · 1\sартикул$/)).toBeInTheDocument();
  expect(screen.getByRole("status")).not.toHaveTextContent("по показанным");
  const onPageOne = header.textContent;

  fireEvent.click(screen.getByRole("button", { name: "Загрузить всё" }));
  await waitFor(() => expect(screen.getAllByRole("button", { name: /^Открыть партию/ })).toHaveLength(2));
  expect(screen.getByText(/2\sпартии · остаток 15 шт/).textContent).toBe(onPageOne);
  expect(requested.filter((path) => path.startsWith("/api/stock/totals")).length).toBeGreaterThan(0);
});

it("updates only the edited row after a write-off and does not re-read the list", async () => {
  const paths: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path !== "/api/stock/item-types") paths.push(`${init?.method ?? "GET"} ${path}`);
    if (path.split("?")[0] === "/api/stock") return json({ lots: [lot, page2], total: 2, truncated: 0, next_cursor: null });
    if (path.endsWith("/writeoff")) return json({ lot: { ...lot, version: 5, written_off: "2", balance: "8", available: "8" } });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);
  fireEvent.click((await screen.findAllByRole("button", { name: /^Открыть партию/ }))[0]);
  fireEvent.click((await screen.findAllByRole("button", { name: "Списать…" }))[0]);
  fireEvent.change(await screen.findByLabelText("Количество"), { target: { value: "2" } });
  fireEvent.change(screen.getByLabelText("Назначение списания"), { target: { value: "FRX.001" } });
  fireEvent.change(screen.getByLabelText("Основание"), { target: { value: "Выдача в производство" } });
  fireEvent.click(screen.getByRole("button", { name: "Списать" }));

  await waitFor(() => expect(paths.some((entry) => entry.endsWith("/writeoff"))).toBe(true));
  await waitFor(() => expect(screen.getAllByText("8 шт", { exact: false }).length).toBeGreaterThan(0));
  expect(paths.filter((entry) => entry === "GET /api/stock?sort=article&group=series")).toHaveLength(1);
});

const layout = { layout: { racks: 20, shelves: 6, perRack: {} } };

it("moves a whole storage location, the target picked from the rack layout with the first free №", async () => {
  let payload: unknown;
  const onShelf = { ...lot, id: "40000000-0000-0000-0000-000000000009", grn: "FRX.26.0000009", storage_location: "18C3B" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock" && !init?.method) return json({ lots: [lot, onShelf], total: 2, truncated: 0, next_cursor: null });
    if (path === "/api/stock/rack-layout") return json(layout);
    if (path === "/api/stock/places?warehouse=%D0%A6%D0%90%D0%A0&shelf=20B") return json({ warehouse: "ЦАР", shelf: "20B", occupied: ["20B1", "20B2", "20B3", "20B4"], next_number: 5 });
    if (path === "/api/stock/locations/move" && init?.method === "POST") {
      payload = JSON.parse(String(init.body));
      return json({ lots: [{ ...onShelf, storage_location: "20B5B" }] });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);
  await screen.findAllByRole("button", { name: /^Открыть партию/ });
  fireEvent.click(screen.getByRole("button", { name: "↔ Переместить" }));
  const dialog = screen.getByRole("dialog", { name: "Переместить" });
  fireEvent.change(within(dialog).getByLabelText("Исходное место"), { target: { value: "18С3" } });
  expect(within(dialog).getByText(/Уедет партий: 1 — 18C3B/)).toBeInTheDocument();
  fireEvent.change(await within(dialog).findByLabelText("Стеллаж"), { target: { value: "20" } });
  fireEvent.change(within(dialog).getByLabelText("Полка"), { target: { value: "B" } });
  await waitFor(() => expect(within(dialog).getByLabelText("№ на полке")).toHaveValue(5));
  expect(within(dialog).getByText(/первый свободный № на полке 20B/)).toBeInTheDocument();
  expect(within(dialog).queryByLabelText("Другой склад")).toBeNull();
  fireEvent.click(within(dialog).getByRole("button", { name: "Переместить" }));

  await waitFor(() => expect(payload).toEqual({ warehouse: "ЦАР", source_location: "18C3", target_location: "20B5" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

it("moves the lot opened from its card: ГРН preset, no package field, other warehouse keeps the place", async () => {
  let payload: unknown;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock" && !init?.method) return json({ lots: [lot], total: 1, truncated: 0, next_cursor: null });
    if (path === "/api/stock/rack-layout") return json(layout);
    if (path === `/api/stock/batches/${lot.id}/move` && init?.method === "POST") {
      payload = JSON.parse(String(init.body));
      return json({ lot: { ...lot, version: 5, warehouse: "ЖУК" } });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Переместить…" }));
  // The lot window steps aside: no window on a window.
  expect(screen.queryByRole("dialog", { name: /^Партия / })).toBeNull();
  const dialog = screen.getByRole("dialog", { name: "Переместить" });
  expect(within(dialog).getByLabelText("Партия")).toHaveTextContent("ГРН FRX.26.0000001");
  expect(within(dialog).getByLabelText("Партия")).toHaveTextContent("Разъём · 10 шт · ЦАР, место 1F4");
  expect(within(dialog).queryByLabelText("ГРН партии")).toBeNull();
  expect(within(dialog).queryByLabelText("Пакет")).toBeNull();
  fireEvent.click(within(dialog).getByRole("button", { name: "Переместить" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("Укажите новое место или склад.");
  fireEvent.change(within(dialog).getByLabelText("Другой склад"), { target: { value: "ЖУК" } });
  // F16: another warehouse needs a place there, or the explicit «Без места» — the old shelf code is never carried over.
  expect(within(dialog).getByText(/уедет на ЖУК целиком/).textContent).not.toMatch(/останется прежним/);
  fireEvent.click(within(dialog).getByRole("button", { name: "Переместить" }));
  expect(await within(dialog).findByText("Укажите место на складе ЖУК или отметьте «Без места».")).toBeInTheDocument();
  expect(payload).toBeUndefined();
  fireEvent.click(within(dialog).getByLabelText("Без места"));
  expect(within(dialog).getByText(/уедет на ЖУК целиком.*без места/)).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole("button", { name: "Переместить" }));

  await waitFor(() => expect(payload).toEqual({ version: 4, storage_location: "", warehouse: "ЖУК" }));
  // The move done, the lot window is back with the lot as it is now.
  expect(await screen.findByRole("dialog", { name: /^Партия / })).toHaveTextContent("ЖУК");
});

it("asks for the package only when one typed ГРН has several", async () => {
  let path_: string | undefined;
  const second = { ...lot, id: "40000000-0000-0000-0000-000000000002", package: "2", storage_location: "1F5" };
  const first = { ...lot, package: "1" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock" && !init?.method) return json({ lots: [first, second], total: 2, truncated: 0, next_cursor: null });
    if (path === "/api/stock/rack-layout") return json(layout);
    if (path.endsWith("/move") && init?.method === "POST") {
      path_ = path;
      return json({ lot: second });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);
  await screen.findAllByRole("button", { name: /^Открыть партию/ });
  fireEvent.click(screen.getByRole("button", { name: "↔ Переместить" }));
  const dialog = screen.getByRole("dialog", { name: "Переместить" });
  fireEvent.click(within(dialog).getByRole("button", { name: "Одну партию (ГРН)" }));
  fireEvent.change(within(dialog).getByLabelText("ГРН партии"), { target: { value: "frx.26.0000001" } });
  fireEvent.change(within(dialog).getByLabelText("Пакет"), { target: { value: second.id } });
  expect(within(dialog).getByRole("status")).toHaveTextContent("Разъём · 10 шт · ЦАР, место 1F5");
  fireEvent.change(within(dialog).getByLabelText("Другой склад"), { target: { value: "ЖУК" } });
  fireEvent.click(within(dialog).getByLabelText("Без места"));
  fireEvent.click(within(dialog).getByRole("button", { name: "Переместить" }));

  await waitFor(() => expect(path_).toBe(`/api/stock/batches/${second.id}/move`));
});

it("writes an old address as is from «Правка» and shows a lot without a place", async () => {
  let payload: unknown;
  const unplaced = { ...lot, storage_location: "" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock" && !init?.method) return json({ lots: [unplaced], total: 1, truncated: 0, next_cursor: null });
    if (path.endsWith("/row") && init?.method === "PUT") {
      payload = JSON.parse(String(init.body));
      return json({ lot: { ...lot, version: 5, storage_location: "A-01" } });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);
  fireEvent.change(await screen.findByLabelText("Группировка склада"), { target: { value: "place" } });
  expect(await screen.findByText(/^Без места · 1\sартикул$/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /^Открыть партию/ }));
  expect(within(await screen.findByRole("dialog", { name: /^Партия / })).getByText("без места")).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "Правка…" }));
  fireEvent.change(screen.getByLabelText("Место хранения"), { target: { value: " A-01 " } });
  fireEvent.click(screen.getByRole("button", { name: /^Сохранить 1\sправку$/ }));

  await waitFor(() => expect(payload).toEqual({ version: 4, storage_location: "A-01" }));
});

it("edits row details and sends only changed text fields without stock quantities", async () => {
  let payload: Record<string, unknown> | undefined;
  const stocked = { ...lot, inbound: "10", written_off: "2", balance: "8", available: "8", manufacturer: "Molex" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock" && !init?.method) return json({ lots: [stocked], total: 1, truncated: 0, next_cursor: null });
    if (path.endsWith("/row") && init?.method === "PUT") {
      payload = JSON.parse(String(init.body));
      return json({ lot: { ...stocked, version: 5 }, changes: [], message: "Строка FRX.26.0000001 обновлена: 4 поле(й)." });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Правка…" }));
  const form = within(screen.getByRole("form", { name: "Правка партии" }));
  expect(form.queryByText(/ключ строки/)).toBeNull();
  expect(form.queryByLabelText("ГРН")).toBeNull();
  fireEvent.change(form.getByLabelText("Тип"), { target: { value: " Разъёмы " } });
  fireEvent.change(form.getByLabelText("Место хранения"), { target: { value: "A-01" } });
  fireEvent.change(form.getByLabelText("Производитель"), { target: { value: "" } });
  for (const label of ["Приход", "Списано", "Резерв"]) expect(form.queryByLabelText(label)).not.toBeInTheDocument();
  expect(form.queryByRole("spinbutton")).not.toBeInTheDocument();
  expect(form.queryByText(/Баланс станет|Пустое число/)).not.toBeInTheDocument();
  fireEvent.click(form.getByRole("button", { name: /^Сохранить 3\sправки$/ }));

  await waitFor(() => expect(payload).toEqual({
    version: 4,
    item_type: "Разъёмы",
    storage_location: "A-01",
    manufacturer: "",
  }));
});

it("sends «Срок годности обязателен» from the lot card only when it changed", async () => {
  let payload: Record<string, unknown> | undefined;
  const required = { ...lot, grn_contract_version: 1, expiry_required: true, expiry_date: null };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock" && !init?.method) return json({ lots: [required], total: 1, truncated: 0, next_cursor: null });
    if (path.endsWith("/row") && init?.method === "PUT") {
      payload = JSON.parse(String(init.body));
      return json({ lot: { ...required, expiry_required: false, version: 5 }, changes: [], message: "ok" });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Правка…" }));
  const form = within(screen.getByRole("form", { name: "Правка партии" }));
  const box = form.getByLabelText("обязателен");
  expect(box).toBeChecked();
  fireEvent.click(box);
  fireEvent.click(form.getByRole("button", { name: /^Сохранить 1\sправку$/ }));

  await waitFor(() => expect(payload).toEqual({ version: 4, expiry_required: false }));
});

it("does not send a row edit when nothing changed", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lots: [lot], total: 1, truncated: 0, next_cursor: null }));

  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Правка…" }));
  const form = within(screen.getByRole("form", { name: "Правка партии" }));
  expect(form.getByRole("button", { name: "Сохранить" })).toBeDisabled();
  expect(form.getByText("Изменений нет")).toBeInTheDocument();
  fireEvent.submit(screen.getByRole("form", { name: "Правка партии" }));
  expect(fetch.mock.calls.every(([, init]) => !init?.method)).toBe(true);
});

it.each([[1, "1 партия"], [2, "2 партии"], [5, "5 партий"], [11, "11 партий"], [21, "21 партия"], [22, "22 партии"], [867, "867 партий"]])("labels the server's lot count %s with its Russian noun", async (total, label) => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lots: [lot], total, truncated: 0, next_cursor: null }));
  render(<WarehousePage />);
  await waitFor(() => expect(document.querySelector(".page-count")).toHaveTextContent(String(label)));
});

it("keeps manual refresh for remote changes and updates column availability from new lot versions", async () => {
  let current = { ...lot, manufacturer: "" };
  let reads = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (String(input).split("?")[0] === "/api/stock") reads += 1;
    return json({ lots: [current], total: 1, truncated: 0, next_cursor: null });
  });
  render(<WarehousePage />);
  await screen.findByText(lot.article);
  expect(openChooser().queryByLabelText("Производитель")).not.toBeInTheDocument();
  current = { ...current, version: 5, manufacturer: "Molex" };
  fireEvent.click(screen.getByRole("button", { name: "Обновить" }));
  await waitFor(() => expect(openChooser().getByLabelText("Производитель")).toBeInTheDocument());
  expect(reads).toBe(2);
  current = { ...current, version: 6, manufacturer: "" };
  fireEvent.click(screen.getByRole("button", { name: "Обновить" }));
  await waitFor(() => expect(openChooser().queryByLabelText("Производитель")).not.toBeInTheDocument());
  expect(reads).toBe(3);
});

it("offers «Журнал склада» to the administrator only", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (String(input).startsWith("/api/stock/journal")) return json({ rows: [], total: 0, truncated: 0 });
    return json({ lots: [lot], total: 1, truncated: 0, next_cursor: null });
  });

  const { unmount } = render(<WarehousePage />);
  expect(await screen.findByText("FRX.26.0000001")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Журнал склада" })).not.toBeInTheDocument();
  expect((await openMore()).queryByRole("menuitem", { name: "Журнал склада" })).not.toBeInTheDocument();
  unmount();

  render(<WarehousePage admin />);
  fireEvent.click((await openMore()).getByRole("menuitem", { name: "Журнал склада" }));
  expect(await screen.findByText("Ничего не нашлось.")).toBeInTheDocument();
});

it("ID-6: view mode reads the stock with no entry, move, writeoff or edit control", async () => {
  const requested: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    requested.push(`${init?.method ?? "GET"} ${path}`);
    if (path.split("?")[0] === "/api/stock") return json({ lots: [lot], total: 1, truncated: 0, next_cursor: null });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage readOnly />);

  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  expect(await screen.findByRole("dialog", { name: "Партия FRX.26.0000001" })).toBeInTheDocument();
  expect(screen.getByText("Склад открыт вам только на просмотр.")).toBeInTheDocument();
  for (const name of ["+ Внести позиции", "↔ Переместить", "Стеллажи", "Типы", "Выгрузить", "Загрузить правки", "Лист перемещения", "Списать…", "Правка…", "Переместить…", "Этикетка…"]) {
    expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
  }
  // Nothing is left for «Ещё» to hold, so the menu itself is gone; the read-only tools stay.
  expect(screen.queryByRole("button", { name: /^Ещё/ })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Обновить" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Таблица склада" })).toBeInTheDocument();
  // The page only reads.
  expect(requested.every((call) => call === "GET /api/stock?sort=article&group=series" || call.startsWith("GET /api/stock/totals") || call.startsWith("GET /api/purchasing/items/for-lots")
    || call === "GET /api/auth/ui-settings")).toBe(true); // the page only reads (its own layout included)
});

it("«История» is in the lot window for the storekeeper too, not for a view-only user (owner 12.10.2026)", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lots: [lot], total: 1, truncated: 0, next_cursor: null }));
  const { unmount } = render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  expect(await screen.findByRole("region", { name: "История партии" })).toBeInTheDocument();
  unmount();

  render(<WarehousePage readOnly />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  await screen.findByRole("dialog", { name: /^Партия / });
  expect(screen.queryByRole("region", { name: "История партии" })).not.toBeInTheDocument();
});

it("«История» in the lot window lists the journal of its ГРН only (administrator)", async () => {
  const requested: string[] = [];
  const at = "2026-09-01T10:00:00+00:00";
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.startsWith("/api/stock/journal")) {
      requested.push(path);
      return json({ rows: [
        { occurred_at: at, kind: "Списание", lot: "FRX.26.0000001", name: "Разъём", event: "2 шт · Выдача в производство", warehouse: "ЦАР", who: "Иванов" },
        { occurred_at: at, kind: "Приход", lot: "FRX.26.00000011", name: "Другое", event: "5 шт", warehouse: "ЦАР", who: "Петров" },
      ], total: 2, truncated: 0 });
    }
    return json({ lots: [lot], total: 1, truncated: 0, next_cursor: null });
  });

  render(<WarehousePage admin />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));

  const history = within(await screen.findByRole("region", { name: "История партии" }));
  expect(await history.findByText("2 шт · Выдача в производство")).toBeInTheDocument();
  expect(history.queryByText("Петров")).toBeNull();
  expect(requested.some((path) => path.includes("FRX.26.0000001"))).toBe(true);
});

it("keeps the daily actions in the row and the reference tools behind «Ещё ▾»", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lots: [lot], total: 1, truncated: 0, next_cursor: null }));

  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  for (const name of ["+ Внести позиции", "↔ Переместить", "Лист перемещения", "Обновить"]) {
    expect(screen.getByRole("button", { name })).toBeInTheDocument();
  }
  // Not in the row any more, and not rendered while the menu is closed.
  for (const name of ["Стеллажи", "Типы", "Выгрузить", "Загрузить правки", "Журнал склада"]) {
    expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name })).not.toBeInTheDocument();
  }
  const trigger = screen.getByRole("button", { name: /^Ещё/ });
  expect(trigger).toHaveAttribute("aria-expanded", "false");

  const menu = await openMore();
  expect(trigger).toHaveAttribute("aria-expanded", "true");
  // «Загрузить правки» is the administrator's: the server answers a storekeeper 403, so the storekeeper does not see it.
  expect(menu.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Стеллажи", "Типы", "Выгрузить"]);
});

it("«Ещё ▾» holds «Загрузить правки», «Журнал склада» and «Распознавание УПД» too for the administrator", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lots: [lot], total: 1, truncated: 0, next_cursor: null }));

  render(<WarehousePage admin />);
  const menu = await openMore();
  expect(menu.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Стеллажи", "Типы", "Выгрузить", "Загрузить правки", "Журнал склада", "Распознавание УПД"]);
});

it("a menu item runs its action and closes the menu; Escape and a tap outside close it as well", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lots: [lot], total: 1, truncated: 0, next_cursor: null }));

  render(<WarehousePage admin />);
  fireEvent.click((await openMore()).getByRole("menuitem", { name: "Загрузить правки" }));
  expect(screen.getByRole("region", { name: "Загрузить правки склада" })).toBeInTheDocument();
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();

  const trigger = screen.getByRole("button", { name: /^Ещё/ });
  await openMore();
  fireEvent.keyDown(screen.getByRole("menu"), { key: "Escape" });
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();

  await openMore();
  fireEvent.pointerDown(document.body);
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();

  // Pressing the trigger again closes it, too.
  await openMore();
  fireEvent.click(trigger);
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
});

it("the column the rows are grouped by is the group header, not a column of every row", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lots: [lot], total: 1, truncated: 0, next_cursor: null }));

  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  // Grouped by series (the default): «Серия» is the header «LOT-2409 · 1».
  expect(screen.queryByRole("columnheader", { name: "Партия поставщика" })).not.toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: "Тип" })).toBeInTheDocument();

  fireEvent.change(screen.getByLabelText("Группировка склада"), { target: { value: "type" } });
  expect(screen.getByRole("columnheader", { name: "Партия поставщика" })).toBeInTheDocument();
  expect(screen.queryByRole("columnheader", { name: "Тип" })).not.toBeInTheDocument();

  fireEvent.change(screen.getByLabelText("Группировка склада"), { target: { value: "" } });
  expect(screen.getByRole("columnheader", { name: "Партия поставщика" })).toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: "Тип" })).toBeInTheDocument();
});

// Two lots of different articles, series, types and warehouses: the rows to sort and to pin a column on.
const second: WarehouseLot = { ...lot, id: "40000000-0000-0000-0000-000000000002", grn: "FRX.26.0000002", article: "AAA-01", name: "Винт", item_type: "Крепёж", series: "LOT-2410", storage_location: "2A1", balance: "40", available: "40", warehouse: "ЖУК" };

/** The headers of the table on screen, left to right (the sort arrow cut off). */
function headerNames(root: { getAllByRole: typeof screen.getAllByRole } = screen) {
  return root.getAllByRole("columnheader").map((header) => header.textContent?.replace(/\s*[▲▼]$/, ""));
}

function mockStock(lots: WarehouseLot[]) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lots, total: lots.length, truncated: 0, next_cursor: null }));
}

/** The chooser list of «Колонки», opened (it stays open while the viewer works the table). */
function openChooser() {
  if (!screen.queryByRole("group", { name: "Показывать колонки" })) fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
  return within(screen.getByRole("group", { name: "Показывать колонки" }));
}

it("the default order is the one of the SUPPLYMAP stock view: тип, ГРН, остаток, место, серия, артикул, наименование, склад", async () => {
  mockStock([lot]);

  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  // Grouped by series (the default): «Серия» is the group header, not a column. «Партий» is off: a row is one lot, it
  // would read 1 everywhere; the place is one «Место».
  expect(headerNames()).toEqual(["Тип", "ГРН", "Свободно", "Резерв", "Место", "Принято", "Артикул номенклатуры", "Наименование", "Склад"]);

  fireEvent.change(screen.getByLabelText("Группировка склада"), { target: { value: "" } });
  expect(headerNames()).toEqual(["Тип", "ГРН", "Свободно", "Резерв", "Место", "Принято", "Партия поставщика", "Артикул номенклатуры", "Наименование", "Склад"]);
});

it("«Колонки» switches the optional columns off and remembers the choice; the name stays", async () => {
  mockStock([lot]);

  const { unmount } = render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  const chooser = openChooser();
  expect(chooser.getByLabelText("Наименование")).toBeDisabled();
  expect(chooser.queryByLabelText("Партия поставщика")).not.toBeInTheDocument();
  expect(chooser.getByLabelText("Место")).toBeChecked();
  expect(chooser.getByLabelText("Место")).toBeDisabled();
  expect(chooser.getByLabelText("Свободно")).toBeChecked();
  expect(chooser.getByLabelText("Свободно")).toBeDisabled();
  fireEvent.click(chooser.getByLabelText("Тип"));
  expect(headerNames()).toEqual(["ГРН", "Свободно", "Резерв", "Место", "Принято", "Артикул номенклатуры", "Наименование", "Склад"]);
  expect(screen.getByText("GHR-04V-S")).toBeInTheDocument();
  unmount();

  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  expect(headerNames()).toEqual(["ГРН", "Свободно", "Резерв", "Место", "Принято", "Артикул номенклатуры", "Наименование", "Склад"]);
});

it("↑/↓ in «Колонки» move a column one step; the order is remembered in this browser", async () => {
  mockStock([lot]);

  const { unmount } = render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  const chooser = openChooser();
  // The first one cannot go up, the last one cannot go down.
  expect(chooser.getByRole("button", { name: "Выше: Тип" })).toBeDisabled();
  // Empty maker and document columns are absent; the warehouse closes this chooser.
  expect(chooser.getByRole("button", { name: "Ниже: Склад" })).toBeDisabled();

  fireEvent.click(chooser.getByRole("button", { name: "Ниже: Тип" }));
  expect(headerNames()).toEqual(["ГРН", "Тип", "Свободно", "Резерв", "Место", "Принято", "Артикул номенклатуры", "Наименование", "Склад"]);
  // Three steps: past purpose, the name and our article; empty articles are absent.
  fireEvent.click(chooser.getByRole("button", { name: "Выше: Склад" }));
  fireEvent.click(chooser.getByRole("button", { name: "Выше: Склад" }));
  fireEvent.click(chooser.getByRole("button", { name: "Выше: Склад" }));
  expect(headerNames()).toEqual(["ГРН", "Тип", "Свободно", "Резерв", "Место", "Принято", "Склад", "Артикул номенклатуры", "Наименование"]);
  // The list of the chooser follows the table, with the name in its place.
  expect(chooser.getAllByRole("listitem").map((item) => item.textContent?.replace(/[↑↓]/g, ""))).toEqual(["ГРН", "Тип", "Свободно", "Резерв", "Остаток", "Партий", "Место", "Принято", "Склад", "Артикул номенклатуры",
    "Наименование", "Назначение"]);
  unmount();

  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  expect(headerNames()).toEqual(["ГРН", "Тип", "Свободно", "Резерв", "Место", "Принято", "Склад", "Артикул номенклатуры", "Наименование"]);
});

it("a column moves past the one that is switched off, and the group column keeps its place meanwhile", async () => {
  mockStock([lot]);

  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  const chooser = openChooser();
  expect(chooser.getByLabelText("Партий")).not.toBeChecked();
  // «Партий» is off (by default), but still in the list: «Место» steps over it and over «Доступно», «Резерв», «Остаток» and «ГРН» to the front.
  for (let step = 0; step < 6; step += 1) fireEvent.click(chooser.getByRole("button", { name: "Выше: Место" }));
  expect(headerNames()).toEqual(["Место", "Тип", "ГРН", "Свободно", "Резерв", "Принято", "Артикул номенклатуры", "Наименование", "Склад"]);

  // «Серия» is the group header now: grouping by type frees it, and it stands where the default order put it.
  fireEvent.change(screen.getByLabelText("Группировка склада"), { target: { value: "type" } });
  expect(headerNames()).toEqual(["Место", "ГРН", "Свободно", "Резерв", "Принято", "Партия поставщика", "Артикул номенклатуры", "Наименование", "Склад"]);
});

it("the chooser of «Колонки» keeps the focus on the arrow that was pressed; Escape and a tap outside close it", async () => {
  mockStock([lot]);

  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  const chooser = openChooser();
  const down = chooser.getByRole("button", { name: "Ниже: Тип" });
  down.focus();
  fireEvent.click(down);
  // The list is re-ordered under the finger: the same arrow of the same column is focused again.
  expect(chooser.getByRole("button", { name: "Ниже: Тип" })).toHaveFocus();

  const trigger = screen.getByRole("button", { name: "Колонки" });
  expect(trigger).toHaveAttribute("aria-expanded", "true");
  fireEvent.keyDown(chooser.getByRole("button", { name: "Ниже: Тип" }), { key: "Escape" });
  expect(screen.queryByRole("group", { name: "Показывать колонки" })).not.toBeInTheDocument();
  expect(trigger).toHaveFocus();
  expect(trigger).toHaveAttribute("aria-expanded", "false");

  openChooser();
  fireEvent.pointerDown(document.body);
  expect(screen.queryByRole("group", { name: "Показывать колонки" })).not.toBeInTheDocument();
});

it("«По умолчанию» puts the order and the shown columns back", async () => {
  mockStock([lot]);

  const { unmount } = render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  const chooser = openChooser();
  fireEvent.click(chooser.getByLabelText("Тип"));
  fireEvent.click(chooser.getByRole("button", { name: "Выше: Склад" }));
  fireEvent.click(chooser.getByRole("button", { name: "Выше: Склад" }));
  expect(headerNames()).toEqual(["ГРН", "Свободно", "Резерв", "Место", "Принято", "Артикул номенклатуры", "Склад", "Наименование"]);

  fireEvent.click(chooser.getByRole("button", { name: "По умолчанию" }));
  expect(headerNames()).toEqual(["Тип", "ГРН", "Свободно", "Резерв", "Место", "Принято", "Артикул номенклатуры", "Наименование", "Склад"]);
  unmount();

  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  expect(headerNames()).toEqual(["Тип", "ГРН", "Свободно", "Резерв", "Место", "Принято", "Артикул номенклатуры", "Наименование", "Склад"]);
});

it("a damaged or old saved set gives the default order; a column the saved order does not know is added", async () => {
  mockStock([lot]);
  // The key of the previous version (hidden columns only) is not read at all.
  window.localStorage.setItem("erp-table:stock-columns", JSON.stringify(["type", "grn"]));
  window.localStorage.setItem("erp-table:stock-columns:v3", "{not json");

  const { unmount } = render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  expect(headerNames()).toEqual(["Тип", "ГРН", "Свободно", "Резерв", "Место", "Принято", "Артикул номенклатуры", "Наименование", "Склад"]);
  unmount();

  window.localStorage.setItem("erp-table:stock-columns:v3", JSON.stringify({ grouped: { order: ["warehouse", "name", "bogus", "grn", "grn"], hidden: ["name", "type", "bogus"] } }));
  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  // The name cannot be hidden by a saved set; the unknown ones are dropped, the missing ones follow in the default order;
  // ГРН, «Свободно» and «Место» never stand right of the name.
  expect(headerNames()).toEqual(["Склад", "ГРН", "Свободно", "Место", "Наименование", "Резерв", "Принято", "Артикул номенклатуры"]);
});

it("the first column stays in view when the table is scrolled sideways: Тип, or ГРН when the rows are grouped by type", async () => {
  mockStock([lot, second]);

  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  const pinned = () => [...document.querySelectorAll(".stock-table .stock-pin")].map((cell) => cell.textContent?.replace(/\s*[▲▼]$/, ""));
  // Grouped by series: «Тип» leads, in the header and in both rows.
  expect(pinned()).toEqual(["Тип", "Комплектующие", "Крепёж"]);

  // Grouped by type: the column is the group header, ГРН leads.
  fireEvent.change(screen.getByLabelText("Группировка склада"), { target: { value: "type" } });
  expect(pinned()).toEqual(["ГРН", "FRX.26.0000001", "FRX.26.0000002"]);

  // The viewer's order decides: the pin follows the first column on screen.
  const chooser = openChooser();
  fireEvent.click(chooser.getByRole("button", { name: "Выше: Свободно" }));
  expect(pinned()).toEqual(["Свободно", "10\u00a0шт", "40\u00a0шт"]);
  expect(chooser.getByLabelText("Свободно")).toBeChecked();
  expect(chooser.getByLabelText("Свободно")).toBeDisabled();
  fireEvent.click(chooser.getByRole("button", { name: "Ниже: Свободно" }));
  expect(pinned()).toEqual(["ГРН", "FRX.26.0000001", "FRX.26.0000002"]);
});

it("a click on a header still sorts the rows; the sort column keeps its sort after a reorder", async () => {
  mockStock([lot, second]);

  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  fireEvent.change(screen.getByLabelText("Группировка склада"), { target: { value: "" } });
  const articles = () => [...document.querySelectorAll(".stock-article-row")].map((row) => within(row as HTMLElement).queryByText(/^(GHR-04V-S|AAA-01)$/)?.textContent);
  // «Артикул» ascending to begin with.
  expect(articles()).toEqual(["AAA-01", "GHR-04V-S"]);

  fireEvent.click(screen.getByRole("button", { name: /^Артикул/ }));
  expect(screen.getByRole("columnheader", { name: /^Артикул/ })).toHaveAttribute("aria-sort", "descending");
  expect(articles()).toEqual(["GHR-04V-S", "AAA-01"]);

  fireEvent.click(screen.getByRole("button", { name: /^Свободно/ }));
  expect(screen.getByRole("columnheader", { name: /^Свободно/ })).toHaveAttribute("aria-sort", "ascending");
  expect(articles()).toEqual(["GHR-04V-S", "AAA-01"]);

  // Moving the sorted column does not drop the sort.
  fireEvent.click(openChooser().getByRole("button", { name: "Ниже: Свободно" }));
  expect(headerNames()).toEqual(["Тип", "ГРН", "Резерв", "Свободно", "Место", "Принято", "Партия поставщика", "Артикул номенклатуры", "Наименование", "Склад"]);
  expect(screen.getByRole("columnheader", { name: /^Свободно/ })).toHaveAttribute("aria-sort", "ascending");
});

it("a sort column that leaves the table gives the order back to the article", async () => {
  mockStock([lot, second]);

  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  fireEvent.change(screen.getByLabelText("Группировка склада"), { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: /^Тип/ }));
  expect(screen.getByRole("columnheader", { name: /^Тип/ })).toHaveAttribute("aria-sort", "ascending");

  fireEvent.click(openChooser().getByLabelText("Тип"));
  await waitFor(() => expect(screen.getByRole("columnheader", { name: /^Артикул/ })).toHaveAttribute("aria-sort", "ascending"));
  expect(screen.queryByRole("columnheader", { name: /^Тип/ })).not.toBeInTheDocument();
});

it("the lot table has its own order and set of columns; «Назначение» is off until asked for", async () => {
  mockStock([lot]);

  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  // A change of the grouped table does not touch the lot table.
  fireEvent.click(openChooser().getByRole("button", { name: "Ниже: Тип" }));
  fireEvent.click(screen.getByRole("button", { name: "Таблица склада" }));
  const table = screen.getByRole("table", { name: "Таблица склада" });
  expect(headerNames(within(table))).toEqual(["Тип", "ГРН", "Свободно", "Резерв", "Место", "Принято", "Партия поставщика", "Артикул номенклатуры", "Наименование", "Склад"]);

  const chooser = openChooser();
  fireEvent.click(chooser.getByLabelText("Назначение"));
  expect(headerNames(within(table))).toEqual(["Тип", "ГРН", "Свободно", "Резерв", "Место", "Принято", "Партия поставщика", "Артикул номенклатуры", "Наименование", "Назначение", "Склад"]);
  expect(within(table).getByText("FRX.001")).toBeInTheDocument();
  // Two steps: past the name and our article; empty maker/supplier articles are absent.
  fireEvent.click(chooser.getByRole("button", { name: "Выше: Назначение" }));
  fireEvent.click(chooser.getByRole("button", { name: "Выше: Назначение" }));
  expect(headerNames(within(table))).toEqual(["Тип", "ГРН", "Свободно", "Резерв", "Место", "Принято", "Партия поставщика", "Назначение", "Артикул номенклатуры", "Наименование", "Склад"]);

  // Back to the article table: its own order is as the viewer left it.
  fireEvent.click(screen.getByRole("button", { name: "Остатки по позициям" }));
  expect(headerNames()).toEqual(["ГРН", "Тип", "Свободно", "Резерв", "Место", "Принято", "Артикул номенклатуры", "Наименование", "Склад"]);
});

const kitHolder = { kind: "kit", label: "REQ.26.0000012 · 719К.2 КБ12", quantity: "100", unit: "шт" };
const reservedLot: WarehouseLot = { ...lot, reserved: "100", available: "0", balance: "100", reserve_holders: [kitHolder] };
const reservedSecond: WarehouseLot = { ...reservedLot, id: "40000000-0000-0000-0000-000000000003", grn: "FRX.26.0000003", reserved: "50", available: "10", balance: "60", reserve_holders: [{ ...kitHolder, label: "REQ.26.0000013 · 720К.1", quantity: "50" }] };

it("«Резерв» stands after «Остаток» in both tables: the reserve of the lot, the holders in the tooltip, a dim dash when nothing is held", async () => {
  mockStock([reservedLot, reservedSecond, { ...second, reserved: "0" }]);

  render(<WarehousePage />);
  await screen.findAllByText("GHR-04V-S");
  const rows = () => [...document.querySelectorAll(".stock-article-row")] as HTMLElement[];
  const cell = (row: HTMLElement) => row.querySelectorAll("td")[3];
  // Positions table: ГРН · Свободно · Резерв; each lot of GHR-04V-S is its own row (owner 27.10.2026).
  const lotsOf = rows().filter((row) => within(row).queryByText("GHR-04V-S"));
  expect(lotsOf).toHaveLength(2);
  const held = lotsOf.find((row) => within(row).queryByText("FRX.26.0000003"))!;
  expect(cell(held)).toHaveTextContent("50 шт");
  expect(cell(held)).toHaveAttribute("title", "REQ.26.0000013 · 720К.1 — 50\u00a0шт");
  const free = rows().find((row) => within(row).queryByText("AAA-01"))!;
  expect(cell(free)).toHaveTextContent("—");
  expect(cell(free)).toHaveClass("stock-dim");

  // The group header says it, too.
  expect(screen.getByText(/свободно 10 шт \(остаток 160, резерв 150\)/)).toBeInTheDocument();
  // The free stock leads: «Свободно» is the first quantity, the raw balance is in its tooltip.
  expect(cell(held).previousElementSibling).toHaveTextContent("10 шт");
  expect(cell(held).previousElementSibling).toHaveAttribute("title", "остаток 60\u00a0шт · резерв 50\u00a0шт");

  // Lot table: the reserve of one lot, right after «Остаток».
  fireEvent.click(screen.getByRole("button", { name: "Таблица склада" }));
  const table = within(screen.getByRole("table", { name: "Таблица склада" }));
  expect(headerNames(table).slice(2, 4)).toEqual(["Свободно", "Резерв"]);
  expect(within(screen.getByRole("columnheader", { name: /^Свободно/ })).getByRole("button")).toHaveAttribute("title", "остаток минус резерв");
  const lotRow = table.getByText("FRX.26.0000003").closest("tr")!;
  expect(within(lotRow).getByText("50 шт")).toHaveAttribute("title", "REQ.26.0000013 · 720К.1 — 50\u00a0шт");
  expect(within(lotRow).getByText("10 шт").closest("td")!).toHaveAttribute("title", "остаток 60\u00a0шт · резерв 50\u00a0шт");
});

it("a lot window leads with the free quantity; the balance and the reserve stand beside it, each labelled", async () => {
  mockStock([reservedSecond]);

  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  const card = within(await screen.findByRole("article", { name: "Партия FRX.26.0000003" }));
  const fact = (term: string) => card.getByText(term, { selector: "dt" }).nextElementSibling;
  expect(fact("Свободно")).toHaveTextContent("10 шт");
  expect(fact("Свободно")).toHaveClass("big");
  expect(fact("Остаток")).toHaveTextContent("60 шт");
  expect(fact("Резерв")).toHaveTextContent("50 шт");
});

it("the reserve of a group and of the page head come from the server sums, a row shows its own lot", async () => {
  const totals = {
    group: "series",
    groups: [{ group: "LOT-2409", articles: 1, balance: "300", reserved: "180", available: "120", lots: 4, units: ["шт"],
      by_unit: [{ unit: "шт", balance: "300", reserved: "180", available: "120" }] }],
    articles: [{ group: "LOT-2409", article: "ghr-04v-s", balance: "300", reserved: "180", available: "120", lots: 4, units: ["шт"] }],
  };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.startsWith("/api/stock/totals")) return json(totals);
    return json({ lots: [reservedLot], total: 4, truncated: 3, next_cursor: "cursor-1" });
  });

  render(<WarehousePage />);
  expect(await screen.findByText("в резерве 180 шт · свободно 120 шт")).toBeInTheDocument();
  expect(await screen.findByText(/свободно 120 шт \(остаток 300, резерв 180\)/)).toBeInTheDocument();
  expect(document.querySelectorAll(".stock-article-row td")[3]).toHaveTextContent("100 шт");
});

it("the article table sorts by «Резерв» and «Свободно»; «Остаток» is an optional column there", async () => {
  mockStock([reservedLot, { ...second, reserved: "0" }]);

  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  expect(screen.queryByRole("columnheader", { name: "Остаток" })).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Группировка склада"), { target: { value: "" } });
  const articles = () => [...document.querySelectorAll(".stock-article-row")].map((row) => within(row as HTMLElement).queryByText(/^(GHR-04V-S|AAA-01)$/)?.textContent);
  fireEvent.click(screen.getByRole("button", { name: /^Резерв/ }));
  expect(articles()).toEqual(["AAA-01", "GHR-04V-S"]);
  fireEvent.click(screen.getByRole("button", { name: /^Резерв/ }));
  expect(articles()).toEqual(["GHR-04V-S", "AAA-01"]);

  fireEvent.click(screen.getByRole("button", { name: /^Свободно/ }));
  expect(articles()).toEqual(["GHR-04V-S", "AAA-01"]);
  fireEvent.click(screen.getByRole("button", { name: /^Свободно/ }));
  expect(articles()).toEqual(["AAA-01", "GHR-04V-S"]);

  fireEvent.click(openChooser().getByLabelText("Остаток"));
  expect(headerNames()).toContain("Остаток");
});

it("a saved set that does not know «Резерв» or «Свободно» gets them next to their neighbours of the default order", async () => {
  mockStock([lot]);
  window.localStorage.setItem("erp-table:stock-columns:v3", JSON.stringify({
    grouped: { order: ["grn", "balance", "lots", "place", "series", "article", "name", "warehouse", "type"], hidden: ["type"] },
    flat: { order: ["warehouse", "balance", "available", "name", "grn"], hidden: ["purpose"] },
  }));

  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  expect(headerNames()).toEqual(["ГРН", "Свободно", "Резерв", "Остаток", "Партий", "Место", "Принято", "Артикул номенклатуры", "Наименование", "Склад"]);
  fireEvent.click(screen.getByRole("button", { name: "Таблица склада" }));
  expect(headerNames(within(screen.getByRole("table", { name: "Таблица склада" })))).toEqual(["Склад", "Остаток", "Место", "Принято", "Партия поставщика", "Артикул номенклатуры", "Свободно", "Резерв", "ГРН", "Наименование", "Тип"]);
});

it("a long name is cut to its column and carries the full text as a tooltip", async () => {
  const long = "Разъём вилка GHR-04V-S, 4 контакта, шаг 1.25 мм, угловой, на плату, позолоченный";
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lots: [{ ...lot, name: long }], total: 1, truncated: 0, next_cursor: null }));

  render(<WarehousePage />);
  const name = await screen.findByRole("button", { name: /^Открыть партию/ });
  expect(name).toHaveTextContent(long);
  expect(name).toHaveAttribute("title", long);
  expect(screen.getByText("GHR-04V-S").closest("td")).toHaveAttribute("title", "GHR-04V-S");
});

it("asks the server to sort the whole stock when a column is clicked, from the first page", async () => {
  const paths: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    paths.push(path);
    if (path.split("?")[0] === "/api/stock") return json({ lots: [lot], total: 1, truncated: 0, next_cursor: null });
    return json({ group: "series", groups: [], articles: [] });
  });

  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  fireEvent.change(screen.getByLabelText("Группировка склада"), { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: /^ГРН/ }));
  fireEvent.click(screen.getByRole("button", { name: /^ГРН/ }));

  await waitFor(() => expect(paths).toContain("/api/stock?sort=grn&desc=true"));
});

it("a row is one lot: the loaded page keeps the server's lot order, not a sum over the article", async () => {
  // Two lots of one article around a lot of another: by «Свободно» descending the article's lots stand apart.
  const big = { ...lot, id: "l-big", grn: "OLD.26.0000008", balance: "744", available: "744", reserved: "0" };
  const small = { ...lot, id: "l-small", grn: "OLD.26.0000030", balance: "3", available: "3", reserved: "0" };
  const middle = { ...lot, id: "l-mid", grn: "OLD.26.0000019", article: "RP-SMA", name: "RP-SMA-male", balance: "500", available: "500", reserved: "0" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock") return json({ lots: [big, middle, small], total: 3, truncated: 0, next_cursor: null });
    return json({ group: "", groups: [], articles: [] });
  });

  render(<WarehousePage />);
  await screen.findByText("OLD.26.0000008");
  fireEvent.change(screen.getByLabelText("Группировка склада"), { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: /^Свободно/ }));
  fireEvent.click(screen.getByRole("button", { name: /^Свободно/ }));

  await waitFor(() => expect(screen.getByRole("columnheader", { name: /^Свободно/ })).toHaveAttribute("aria-sort", "descending"));
  const grns = screen.getAllByText(/^OLD\.26\.00000(08|19|30)$/).map((cell) => cell.textContent);
  expect(grns).toEqual(["OLD.26.0000008", "OLD.26.0000019", "OLD.26.0000030"]);
});

function lotFetch() {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock" && !init?.method) return json({ lots: [lot], total: 1, truncated: 0, next_cursor: null });
    throw new Error(`Unexpected request: ${path}`);
  });
}

it("keeps the search hint and removes direct quantity editing (owner 23.11)", async () => {
  lotFetch();

  render(<WarehousePage />);
  expect(await screen.findByPlaceholderText("Скан, ГРН, место или слова: артикул, название…")).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Правка…" }));
  const form = within(screen.getByRole("form", { name: "Правка партии" }));
  for (const label of ["Приход", "Списано", "Резерв"]) expect(form.queryByLabelText(label)).not.toBeInTheDocument();
  expect(form.queryByRole("spinbutton")).not.toBeInTheDocument();
  expect(form.queryByText(/Баланс станет|Пустое число/)).not.toBeInTheDocument();
  expect(form.queryByText(/меняются только движениями/)).not.toBeInTheDocument();
});

function itemsFetch(calls: string[], posted: string[] = []) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    calls.push(path);
    if (path.split("?")[0] === "/api/stock" && !init?.method) return json({ lots: [lot], total: 1, truncated: 0, next_cursor: null });
    if (path.startsWith("/api/purchasing/items/for-lots")) {
      return json({ [lot.id]: { item_id: "i1", name: "Разъём SMA (номенклатура)", category: "connector", via: "chain" } });
    }
    if (path.startsWith("/api/purchasing/items?")) {
      return json({ items: [{ id: "i2", name: "Другая позиция", part_number: null, unit: "шт" }], counts: {}, total: 1, page: 1, page_size: 100 });
    }
    if (path === "/api/purchasing/items/link-lot") { posted.push(String(init?.body)); return json({}); }
    throw new Error(`Unexpected request: ${path}`);
  });
}

it("shows the nomenclature item under the lot and links a lot by hand", async () => {
  const calls: string[] = [];
  const posted: string[] = [];
  itemsFetch(calls, posted);
  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  expect(await screen.findByText(/Позиция номенклатуры: Разъём SMA \(номенклатура\)/)).toBeInTheDocument();
  expect(calls.filter((path) => path.startsWith("/api/purchasing/items/for-lots"))).toEqual([`/api/purchasing/items/for-lots?ids=${lot.id}`]);
  await lotMenu("Позиция номенклатуры…");
  fireEvent.change(screen.getByLabelText("Найти позицию номенклатуры"), { target: { value: "друг" } });
  fireEvent.click(await screen.findByRole("button", { name: "Связать" }));
  await waitFor(() => expect(posted).toEqual([JSON.stringify({ lot_id: lot.id, item_id: "i2" })]));
});

it("shows the supply a lot came with in its window, leaving empty parts out", async () => {
  const supplied: WarehouseLot = {
    ...lot,
    receipt: { id: "r1", supplier: "ООО Ромашка", invoice_number: "С-7", invoice_date: "2026-10-02", upd_number: "", upd_date: "2026-10-01" },
  };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ lots: [supplied], total: 1, truncated: 0, next_cursor: null }));

  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  const docs = within(await screen.findByRole("region", { name: "Документы" }));
  expect(docs.getByText("Поставщик").nextElementSibling).toHaveTextContent("ООО Ромашка");
  expect(docs.getByText("Счёт").nextElementSibling).toHaveTextContent("С-7 от 02.10.2026");
  expect(docs.getByText("УПД").nextElementSibling).toHaveTextContent("от 01.10.2026");
  expect(docs.queryByText("ПРД")).toBeNull();
});

// Owner 26.10.2026: «склад увеличиваем: там должно быть, но скрыто — наименование по счёту, по УПД, даты, файлы, номера».
const documented: WarehouseLot = {
  ...lot, name: "Контакт обжимной JST SXH", upd_name: "Контакт обжимной SXH-001T-P0.6 (JST) упаковка 6000 шт", invoice_name: "",
  receipt: {
    id: "r1", supplier: "ООО Пример", invoice_number: "45", invoice_date: "2026-10-01", upd_number: "17", upd_date: "2026-10-20",
    prd_number: "916", prd_date: "2026-10-19", scan_file: "/api/stock/receipts/files/f1",
  },
};

it("the lot table hides the document columns until switched on in «Колонки»; they read the lot's delivery", async () => {
  mockStock([documented]);
  render(<WarehousePage />);
  await screen.findByText(documented.article);
  fireEvent.click(await screen.findByRole("button", { name: "Таблица склада" }));
  await screen.findByRole("table", { name: "Таблица склада" });
  expect(screen.queryByRole("columnheader", { name: "Наим. по УПД" })).not.toBeInTheDocument();
  expect(screen.queryByRole("columnheader", { name: "№ ПРД" })).not.toBeInTheDocument();
  expect(screen.queryByRole("columnheader", { name: "Файл счёта" })).not.toBeInTheDocument();

  const chooser = openChooser();
  for (const name of ["Наим. по УПД", "№ счёта", "Дата УПД", "№ ПРД", "Дата ПРД", "Файл УПД"]) {
    const box = chooser.getByRole("checkbox", { name });
    expect(box).not.toBeChecked();
    fireEvent.click(box);
  }
  const table = within(screen.getByRole("table", { name: "Таблица склада" }));
  expect(await table.findByText("Контакт обжимной SXH-001T-P0.6 (JST) упаковка 6000 шт")).toBeInTheDocument();
  expect(table.getByText("45")).toBeInTheDocument();
  expect(table.getByText("20.10.2026")).toBeInTheDocument();
  expect(table.getByText("916")).toBeInTheDocument();
  expect(table.getByText("19.10.2026")).toBeInTheDocument();
  expect(table.getByRole("link", { name: `Файл УПД партии ${lot.grn}` })).toHaveAttribute("href", "/api/stock/receipts/files/f1");
});

it("the lot window shows its documents read-only", async () => {
  mockStock([documented]);
  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  const docs = within(await screen.findByRole("region", { name: "Документы" }));
  expect(docs.getByText("№ 17 от 20.10.2026")).toBeInTheDocument();
  expect(docs.getByText("№ 916 от 19.10.2026")).toBeInTheDocument();
  expect(docs.getByText("Контакт обжимной SXH-001T-P0.6 (JST) упаковка 6000 шт")).toBeInTheDocument();
  expect(docs.getByRole("link", { name: "открыть" })).toHaveAttribute("href", "/api/stock/receipts/files/f1");
  expect(docs.queryByRole("textbox")).toBeNull();
});

// Owner 28.10.2026: «Артикул производителя», «Артикул поставщика», «Артикул номенклатуры» — наш общепринятый.
const nshv: WarehouseLot = {
  ...lot, article: "НШВ 6,0-12", name: "Наконечник штыревой втулочный, НШВ 6,0-12, 100 шт", manufacturer: "Vell",
  maker_article: "VLnhv-6.0-12(100)", supplier_article: "1396474",
};

it("the lot table shows the maker's and the supplier's article beside ours once switched on in «Колонки»", async () => {
  mockStock([nshv]);
  render(<WarehousePage />);
  await screen.findByText(nshv.article);
  fireEvent.click(await screen.findByRole("button", { name: "Таблица склада" }));
  const table = within(await screen.findByRole("table", { name: "Таблица склада" }));
  expect(table.getByRole("columnheader", { name: /^Артикул номенклатуры/ })).toBeInTheDocument();
  expect(table.queryByRole("columnheader", { name: /^Артикул производителя/ })).toBeNull();

  const chooser = openChooser();
  for (const name of ["Артикул производителя", "Артикул поставщика"]) fireEvent.click(chooser.getByRole("checkbox", { name }));
  // They widen the table, so they stand after the table's own columns: the name and ГРН stay on a 16" screen (STK-20).
  expect(headerNames(table)).toEqual(["Тип", "ГРН", "Свободно", "Резерв", "Место", "Принято", "Партия поставщика", "Артикул номенклатуры",
    "Наименование", "Склад", "Артикул производителя", "Артикул поставщика"]);
  // «Колонки» lists them in the same order as the table.
  const shown = headerNames(table);
  expect(chooser.getAllByRole("checkbox").map((box) => box.closest("label")!.textContent).filter((name) => shown.includes(name!))).toEqual(shown);
  expect(await table.findByText("VLnhv-6.0-12(100)")).toBeInTheDocument();
  expect(table.getByText("1396474")).toBeInTheDocument();

  // The position table has them too, sortable like the rest.
  fireEvent.click(screen.getByRole("button", { name: "Остатки по позициям" }));
  const positions = openChooser();
  for (const name of ["Артикул производителя", "Артикул поставщика"]) fireEvent.click(positions.getByRole("checkbox", { name }));
  fireEvent.click(screen.getByRole("button", { name: /^Артикул поставщика/ }));
  expect(screen.getByRole("columnheader", { name: /^Артикул поставщика/ })).toHaveAttribute("aria-sort", "ascending");
});

it("a column filled in under 5 % of the lots is neither shown nor offered in «Колонки» (owner 23.10, STK-20)", async () => {
  const many = Array.from({ length: 40 }, (_, index) => ({
    ...lot, id: `40000000-0000-0000-0000-${String(index).padStart(12, "0")}`, grn: `FRX.26.${String(index).padStart(7, "0")}`,
    maker_article: index === 0 ? "VL-1" : "", supplier_article: index < 4 ? "S-1" : "",
  }));
  mockStock(many);
  render(<WarehousePage />);
  await screen.findByText("FRX.26.0000000");
  fireEvent.click(screen.getByRole("button", { name: "Таблица склада" }));
  const chooser = openChooser();
  expect(chooser.queryByRole("checkbox", { name: "Артикул производителя" })).toBeNull(); // 1 of 40
  expect(chooser.getByRole("checkbox", { name: "Артикул поставщика" })).toBeInTheDocument(); // 4 of 40
});

it("the 5 % rule is decided per read: «Показать ещё» does not take a column away, a column switched on stays", async () => {
  const make = (from: number, count: number, fill: (index: number) => Partial<WarehouseLot>) => Array.from({ length: count }, (_, offset) => {
    const index = from + offset;
    return { ...lot, id: `40000000-0000-0000-0000-${String(index).padStart(12, "0")}`, grn: `FRX.26.${String(index).padStart(7, "0")}`, ...fill(index) };
  });
  const first = make(0, 20, (index) => ({ supplier_article: index < 2 ? "S-1" : "", maker_article: index === 0 ? "VL-1" : "" }));
  const second = make(20, 60, () => ({}));
  // This browser keeps a «Таблица склада» with «Артикул производителя» switched on by the person.
  window.localStorage.setItem("erp-table:stock-columns:v3", JSON.stringify({ flat: { order: defaultLayout("flat").order, hidden: ["balance", "purpose", "maker", "supplier_article", "upd_name", "invoice_name", "invoice_number", "invoice_date", "upd_number", "upd_date", "prd_number", "prd_date", "upd_file"] } }));
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock") return path.includes("after=") ? json({ lots: second, total: 80, truncated: 0, next_cursor: null }) : json({ lots: first, total: 80, truncated: 60, next_cursor: "c1" });
    return json({});
  });
  render(<WarehousePage />);
  await screen.findByText("FRX.26.0000000");
  fireEvent.click(screen.getByRole("button", { name: "Таблица склада" }));
  await screen.findByRole("table", { name: "Таблица склада" });
  await waitFor(() => expect(screen.getByRole("button", { name: "Загрузить всё" })).toBeEnabled());
  await new Promise((resolve) => setTimeout(resolve, 400)); // the table's own re-read after the switch
  const chooser = openChooser();
  // 2 of 20 = 10 %: offered. 1 of 20 = 5 %: offered, and switched on by the person anyway.
  expect(chooser.getByRole("checkbox", { name: "Артикул поставщика" })).toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: /^Артикул производителя/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Загрузить всё" }));
  await screen.findByText("FRX.26.0000079");
  // 2 of 80 and 1 of 80 now, but the read of the stock decided: nothing vanishes in the middle of the work.
  expect(openChooser().getByRole("checkbox", { name: "Артикул поставщика" })).toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: /^Артикул производителя/ })).toBeInTheDocument();
});

it("the row edit changes the maker's and the supplier's article", async () => {
  let payload: Record<string, unknown> | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock" && !init?.method) return json({ lots: [nshv], total: 1, truncated: 0, next_cursor: null });
    if (path.endsWith("/row") && init?.method === "PUT") {
      payload = JSON.parse(String(init.body));
      return json({ lot: { ...nshv, version: nshv.version + 1 }, changes: [], message: "Строка обновлена: 2 поле(й)." });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Правка…" }));
  const form = within(screen.getByRole("form", { name: "Правка партии" }));
  expect(form.getByLabelText(/^Артикул номенклатуры/)).toHaveValue("НШВ 6,0-12");
  expect(form.getByLabelText("Артикул производителя")).toHaveValue("VLnhv-6.0-12(100)");
  fireEvent.change(form.getByLabelText("Артикул производителя"), { target: { value: " VLnhv-6.0-12 " } });
  fireEvent.change(form.getByLabelText("Артикул поставщика"), { target: { value: "" } });
  fireEvent.click(form.getByRole("button", { name: /^Сохранить 2\sправки$/ }));

  await waitFor(() => expect(payload).toEqual({ version: nshv.version, maker_article: "VLnhv-6.0-12", supplier_article: "" }));
});

// Coordinator 08.12.2026 (#1272): the conversion creates a ГП act — without «Отгрузка — склад» on edit the card has no button.
it("«В готовую продукцию…» is in the lot window's «Ещё» only with «Отгрузка — склад» on edit", async () => {
  mockStock([lot]);
  const { unmount } = render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  let dialog = within(await screen.findByRole("dialog", { name: /^Партия / }));
  fireEvent.click(dialog.getByRole("button", { name: /^Ещё/ }));
  expect(dialog.queryByRole("menuitem", { name: "В готовую продукцию…" })).toBeNull();
  unmount();
  mockStock([lot]);
  render(<WarehousePage canFinish />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  dialog = within(await screen.findByRole("dialog", { name: /^Партия / }));
  fireEvent.click(dialog.getByRole("button", { name: /^Ещё/ }));
  expect(dialog.getByRole("menuitem", { name: "В готовую продукцию…" })).toBeInTheDocument();
});

it("the lot history merges the prints that have no journal record from the print queue", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.startsWith("/api/stock/journal")) return json({ rows: [], total: 0, truncated: 0 });
    if (path.endsWith("/label/history")) return json({ rows: [{
      occurred_at: "2026-09-01T10:00:00+00:00", kind: "Этикетки", lot: "FRX.26.0000001", name: "Разъём", warehouse: "ЦАР",
      event: "Этикетки напечатаны: 3 шт · Кладовщик", who: "Кладовщик" }] });
    return json({ lots: [lot], total: 1, truncated: 0, next_cursor: null });
  });
  render(<WarehousePage admin />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  const history = within(await screen.findByRole("region", { name: "История партии" }));
  expect(await history.findByText("Этикетки напечатаны: 3 шт · Кладовщик")).toBeInTheDocument();
});


// Owner 10.12.2026: «на складе нет даты приёмки» — «Принято» stands right after «Место», the day is the server's (Moscow).
it("«Принято» shows the acceptance day of each lot, empty for an old lot, with the reason in its tooltip", async () => {
  const accepted = { ...lot, id: "lot-new", grn: "PPM.26-0001", received_on: "2026-12-10", received_legacy: false };
  const old = { ...lot, id: "lot-old", grn: "OLD.0001", received_on: null, received_legacy: true };
  mockStock([accepted, old]);
  render(<WarehousePage />);
  await screen.findAllByText("GHR-04V-S");
  fireEvent.change(screen.getByLabelText("Группировка склада"), { target: { value: "" } });
  const names = headerNames();
  expect(names[names.indexOf("Место") + 1]).toBe("Принято");
  const table = screen.getByRole("table");
  expect(within(table).getByText("10.12.2026")).toBeInTheDocument();
  expect(within(table).getByTitle("принято до переноса в ERP")).toHaveTextContent("—");
  expect(openChooser().getByLabelText("Принято")).toBeChecked();
  fireEvent.click(screen.getByRole("button", { name: "Таблица склада" }));
  expect(within(screen.getByRole("table", { name: "Таблица склада" })).getByText("10.12.2026")).toBeInTheDocument();
});

it("«Принято» is the server's day as a string: the browser's clock and zone play no part", async () => {
  // The server already cut the Moscow day (01:30 on the 10th Moscow time is the 9th for a browser far west): a Date of
  // the browser is made to say another day, and the cell must still read the server's one.
  mockStock([{ ...lot, received_on: "2026-12-10", received_legacy: false }]);
  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  expect(screen.getByText("10.12.2026")).toBeInTheDocument();
  const clock = vi.spyOn(Date.prototype, "getDate").mockReturnValue(9);
  const zone = vi.spyOn(Date.prototype, "toLocaleDateString").mockReturnValue("09.12.2026");
  try {
    fireEvent.change(screen.getByLabelText("Группировка склада"), { target: { value: "" } }); // renders the cells again
    expect(screen.getByText("10.12.2026")).toBeInTheDocument();
    expect(screen.queryByText("09.12.2026")).not.toBeInTheDocument();
  } finally {
    clock.mockRestore();
    zone.mockRestore();
  }
});

it("a person who hid «Принято» keeps it hidden after a reload, and it stays in «Колонки»", async () => {
  const layout = defaultLayout("flat");
  window.localStorage.setItem("erp-table:stock-columns:v3", JSON.stringify({ flat: { order: layout.order, hidden: [...layout.hidden, "received_on"] } }));
  mockStock([{ ...lot, received_on: "2026-12-10", received_legacy: false }]);
  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  fireEvent.click(screen.getByRole("button", { name: "Таблица склада" }));
  expect(headerNames(within(screen.getByRole("table", { name: "Таблица склада" })))).not.toContain("Принято");
  expect(openChooser().getByLabelText("Принято")).not.toBeChecked();
});

it("a click on «Принято» asks the server to sort the whole stock by the day of acceptance", async () => {
  const paths: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    paths.push(String(input));
    if (String(input).split("?")[0] === "/api/stock") return json({ lots: [lot], total: 1, truncated: 0, next_cursor: null });
    return json({ group: "series", groups: [], articles: [] });
  });
  render(<WarehousePage />);
  await screen.findByText("GHR-04V-S");
  fireEvent.change(screen.getByLabelText("Группировка склада"), { target: { value: "" } });
  fireEvent.click(screen.getByRole("button", { name: /^Принято/ }));
  await waitFor(() => expect(paths).toContain("/api/stock?sort=received_on"));
});

it("the lot window says the day the lot was accepted", async () => {
  mockStock([{ ...lot, received_on: "2026-12-10", received_legacy: false }]);
  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  const facts = within((await screen.findByRole("dialog")).querySelector(".lot-window-facts") as HTMLElement);
  expect(facts.getByText("Принято").nextElementSibling).toHaveTextContent("10.12.2026");
});

it("a person's saved column set gets «Принято» once, after «Место», without losing the rest of their choice", () => {
  const saved = { order: ["grn", "available", "place", "name", "warehouse"], hidden: ["warehouse"] };
  const layout = readLayout("flat", saved);
  expect(layout.order.indexOf("received_on")).toBe(layout.order.indexOf("place") + 1);
  expect(layout.hidden).not.toContain("received_on");
  expect(layout.hidden).toContain("warehouse");
});

const lotB: WarehouseLot = { ...lot, id: "40000000-0000-0000-0000-000000000002", grn: "FRX.26.0000002", article: "AAA-1", name: "Кабель", series: "LOT-1", balance: "111.5", available: "111.5", unit: "м" };

it("«Таблица склада» is sorted by the server (ГРН at first) and the headers sort it", async () => {
  const urls: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock") { urls.push(path); return json({ lots: [lot, lotB], total: 2, truncated: 0, next_cursor: null }); }
    if (path.startsWith("/api/stock/totals")) return json({ group: "series", groups: [], articles: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<WarehousePage />);
  await screen.findAllByRole("button", { name: /^Открыть партию/ });
  fireEvent.click(screen.getByRole("button", { name: "Таблица склада" }));
  const table = await screen.findByRole("table", { name: "Таблица склада" });
  await waitFor(() => expect(urls.some((url) => /sort=grn/.test(url) && !/group=\w/.test(url))).toBe(true));
  const grn = within(table).getByRole("button", { name: /^ГРН/ });
  expect(grn.closest("th")).toHaveAttribute("aria-sort", "ascending");
  fireEvent.click(within(table).getByRole("button", { name: /^Тип/ }));
  await waitFor(() => expect(urls.at(-1)).toMatch(/sort=type/));
  expect(within(table).getByRole("button", { name: /^Тип/ }).closest("th")).toHaveAttribute("aria-sort", "ascending");
  fireEvent.click(within(table).getByRole("button", { name: /^Тип/ }));
  await waitFor(() => expect(urls.at(-1)).toMatch(/desc=true/));
});

it("an empty search says what was not found and resets in one click; the «нулевые» advice only without a query", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock") return json({ lots: /q=/.test(path) ? [] : [lot], total: /q=/.test(path) ? 0 : 1, truncated: 0, next_cursor: null });
    if (path.startsWith("/api/stock/totals")) return json({ group: "series", groups: [], articles: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<WarehousePage />);
  await screen.findAllByRole("button", { name: /^Открыть партию/ });
  fireEvent.change(screen.getByLabelText("Поиск по складу"), { target: { value: "несуществующее" } });
  expect(await screen.findByText(/По «несуществующее» ничего не найдено/)).toBeInTheDocument();
  expect(screen.queryByText(/показывать нулевые», чтобы/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Сбросить поиск" }));
  expect(screen.getByLabelText("Поиск по складу")).toHaveValue("");
  expect((await screen.findAllByRole("button", { name: /^Открыть партию/ })).length).toBe(1);
});

it("quantities of the table and the group header are in the Russian format, tooltips too", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock") return json({ lots: [{ ...lotB, balance: "33000", available: "33000", unit: "шт" }], total: 1, truncated: 0, next_cursor: null });
    if (path.startsWith("/api/stock/totals")) return json({ group: "series", groups: [{ group: "LOT-1", articles: 1, balance: "33000", reserved: "0", available: "33000", lots: 1, units: ["шт"] }], articles: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<WarehousePage />);
  const row = (await screen.findByRole("button", { name: /^Открыть партию/ })).closest("tr")!;
  expect(row.textContent).toContain("33\u202f000\u00a0шт");
  expect(screen.getByText(/остаток 33 000 шт/)).toBeInTheDocument();
});

it("focus returns to the row button after an action window on the lot window and Escape", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/stock" && !init?.method) return json({ lots: [lot], total: 1, truncated: 0, next_cursor: null });
    if (path.startsWith("/api/stock/totals")) return json({ group: "series", groups: [], articles: [] });
    if (path.endsWith("/writeoff") && init?.method === "POST") return json({ lot: { ...lot, version: 5, written_off: "2", balance: "8", available: "8" } });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<WarehousePage />);
  const opener = await screen.findByRole("button", { name: /^Открыть партию/ });
  opener.focus();
  fireEvent.click(opener);
  fireEvent.click(await screen.findByRole("button", { name: "Списать…" }));
  fireEvent.change(await screen.findByLabelText("Количество"), { target: { value: "2" } });
  fireEvent.change(screen.getByLabelText("Назначение списания"), { target: { value: "Иванов" } });
  fireEvent.click(screen.getByRole("button", { name: "Списать" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Списать" })).not.toBeInTheDocument());
  fireEvent.keyDown(await screen.findByRole("dialog", { name: /^Партия / }), { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("dialog", { name: /^Партия / })).not.toBeInTheDocument());
  expect(document.activeElement).toBe(screen.getByRole("button", { name: /^Открыть партию/ }));
});
