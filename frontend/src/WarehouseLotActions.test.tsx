import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { WarehousePage } from "./WarehousePage";
import { stockQuantity } from "./WarehouseScan";
import { forgetPersonalViews } from "./personalViews";
import type { WarehouseLot } from "./api";
import { shopToday } from "./serverTime";

/* Product walk 08.12.2026, lane ST-2: stock quantities with a Russian comma, the write-off date window, the lot card from
   «Таблица склада», focus after a write-off, the group order of a column sort, the empty nomenclature search. */

const lot: WarehouseLot = {
  id: "42000000-0000-0000-0000-000000000001", version: 4, warehouse: "ЦАР", grn: "PPM.26.000009", package: "",
  article: "ТУТ-6/3", series: "S-1", name: "Термоусадка", item_type: "Материалы", purpose: "Склад", unit: "м",
  storage_location: "2A3", inbound: "120", written_off: "6", reserved: "0", balance: "114", available: "114", source_receiving_ids: [],
};

type Call = { method: string; path: string; body?: Record<string, unknown> };

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

/** The stock answers with `lots`; `routes` take «METHOD path-prefix»; anything else is an empty or refused answer. */
function stage(lots: WarehouseLot[], routes: Record<string, (call: Call) => Response> = {}) {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const call: Call = { method: init?.method ?? "GET", path: String(input), body: init?.body ? JSON.parse(String(init.body)) : undefined };
    calls.push(call);
    const route = Object.entries(routes).find(([key]) => `${call.method} ${call.path}`.startsWith(key));
    if (route) return route[1](call);
    if (call.path.split("?")[0] === "/api/stock" && call.method === "GET") return json({ lots, total: lots.length, truncated: 0, next_cursor: null });
    if (call.path.startsWith("/api/stock/totals")) return json({ group: "series", groups: [], articles: [] });
    if (call.path.startsWith("/api/auth/ui-settings")) return json({ views: {} });
    return json({ detail: `Unexpected request: ${call.path}` }, 500);
  });
  return calls;
}

const posts = (calls: Call[]) => calls.filter((call) => call.method === "POST");

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); forgetPersonalViews(); });

/** The lot window's rare actions sit behind its own «Ещё ▾». */
async function lotMenu(name: string) {
  const dialog = within(await screen.findByRole("dialog", { name: /^Партия / }));
  fireEvent.click(dialog.getByRole("button", { name: /^Ещё/ }));
  fireEvent.click(dialog.getByRole("menuitem", { name }));
}

async function openWriteoff() {
  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Списать…" }));
  return within(await screen.findByRole("dialog", { name: "Списать" }));
}

describe("stockQuantity — the one reading of a typed stock quantity (parseDecimal)", () => {
  it.each([
    ["2,5", "2.5"], ["2.5", "2.5"], ["2.75", "2.75"], ["25", "25"], [" 1 000,5 ", "1000.5"], [",5", "0.5"], ["3,", "3"], ["0,000001", "0.000001"],
  ])("«%s» goes to the server as %s", (typed, sent) => {
    expect(stockQuantity(typed)).toMatchObject({ text: sent });
  });

  it.each([
    ["", "Укажите количество."], ["abc", "Количество — число, например 2,5"], ["2,5кг", "Количество — число, например 2,5"],
    ["1,2,3", "Количество — число, например 2,5"], ["0", "Количество должно быть больше нуля."], ["-1", "Количество должно быть больше нуля."],
    ["1,1234567", "Не больше 6 знаков после запятой."],
  ])("«%s» is refused: %s", (typed, error) => {
    expect(stockQuantity(typed)).toEqual({ error });
  });
});

describe("write-off and return windows", () => {
  it.each([["2,5", "2.5"], ["2.75", "2.75"]])("«%s» writes off %s, never ten times more", async (typed, sent) => {
    const calls = stage([lot], {
      [`POST /api/stock/batches/${lot.id}/writeoff`]: () => json({ lot: { ...lot, version: 5 } }),
    });
    const dialog = await openWriteoff();
    const quantity = dialog.getByLabelText("Количество");
    expect(quantity).toHaveAttribute("inputmode", "decimal");
    expect(quantity).not.toHaveAttribute("type", "number");
    fireEvent.change(quantity, { target: { value: typed } });
    fireEvent.change(dialog.getByLabelText("Назначение списания"), { target: { value: "713К.4" } });
    fireEvent.click(dialog.getByRole("button", { name: "Списать" }));
    await waitFor(() => expect(posts(calls)).toHaveLength(1));
    expect(posts(calls)[0].body).toMatchObject({ version: 4, quantity: sent, purpose: "713К.4" });
  });

  it("a quantity that is not a number is refused in Russian and nothing is sent", async () => {
    const calls = stage([lot]);
    const dialog = await openWriteoff();
    fireEvent.change(dialog.getByLabelText("Количество"), { target: { value: "2,5 м" } });
    fireEvent.change(dialog.getByLabelText("Назначение списания"), { target: { value: "713К.4" } });
    fireEvent.click(dialog.getByRole("button", { name: "Списать" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent("Количество — число, например 2,5");
    expect(posts(calls)).toHaveLength(0);
  });

  it("the date is between the lot's receipt and today; outside it nothing is sent; the server's refusal is shown", async () => {
    const today = shopToday();
    const calls = stage([lot], {
      "GET /api/stock/journal": () => json({ rows: [
        { occurred_at: "2026-11-20T09:00:00", kind: "Списание", lot: lot.grn, name: lot.name, event: "6 м", warehouse: "ЦАР", who: "Иванов" },
        { occurred_at: "2026-11-02T10:30:00", kind: "Событие", lot: lot.grn, name: lot.name, event: "Внесено вручную", warehouse: "ЦАР", who: "Петров" },
        { occurred_at: "2026-01-01T10:30:00", kind: "Событие", lot: "OTHER.26.1", name: "Другое", event: "Внесено", warehouse: "ЦАР", who: "Петров" },
      ], total: 3, truncated: 0 }),
      [`POST /api/stock/batches/${lot.id}/writeoff`]: () => json({ detail: "Дата списания раньше прихода партии." }, 422),
    });
    const dialog = await openWriteoff();
    const date = dialog.getByLabelText("Дата списания");
    expect(date).toHaveAttribute("max", today);
    await waitFor(() => expect(date).toHaveAttribute("min", "2026-11-02"));
    fireEvent.change(dialog.getByLabelText("Количество"), { target: { value: "1" } });
    fireEvent.change(dialog.getByLabelText("Назначение списания"), { target: { value: "713К.4" } });

    fireEvent.change(date, { target: { value: "2026-11-01" } });
    fireEvent.submit(date.closest("form")!);
    expect(await dialog.findByRole("alert")).toHaveTextContent("не раньше прихода партии 02.11.2026");
    fireEvent.change(date, { target: { value: "2099-01-01" } });
    fireEvent.submit(date.closest("form")!);
    expect(await dialog.findByRole("alert")).toHaveTextContent("не позже сегодняшней");
    expect(posts(calls)).toHaveLength(0);

    fireEvent.change(date, { target: { value: "2026-11-02" } });
    fireEvent.submit(date.closest("form")!);
    expect(await dialog.findByRole("alert")).toHaveTextContent("Дата списания раньше прихода партии.");
    expect(posts(calls)[0].body).toMatchObject({ date: "2026-11-02", quantity: "1" });
  });

  it("a return takes «1,5» as 1.5 and stops above what went out", async () => {
    const written = { ...lot, written_off: "4" };
    const calls = stage([written], {
      [`GET /api/stock/batches/${lot.id}/issued-to`]: () => json({ destinations: [] }),
      [`POST /api/stock/batches/${lot.id}/return`]: () => json({ lot: { ...written, version: 5 } }),
    });
    render(<WarehousePage />);
    fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
    await lotMenu("Вернуть на склад…");
    const dialog = within(await screen.findByRole("dialog", { name: "Вернуть на склад" }));
    fireEvent.change(dialog.getByLabelText("Откуда возврат"), { target: { value: "713К.4" } });
    fireEvent.change(dialog.getByLabelText("Количество возврата"), { target: { value: "4,5" } });
    fireEvent.click(dialog.getByRole("button", { name: "Вернуть" }));
    expect(await dialog.findByRole("alert")).toHaveTextContent("Вернуть можно не больше 4 м.");
    expect(posts(calls)).toHaveLength(0);

    fireEvent.change(dialog.getByLabelText("Количество возврата"), { target: { value: "1,5" } });
    fireEvent.click(dialog.getByRole("button", { name: "Вернуть" }));
    await waitFor(() => expect(posts(calls)).toHaveLength(1));
    expect(posts(calls)[0].body).toMatchObject({ quantity: "1.5", source: "713К.4" });
  });

  it("after a write-off the lot window is back with the focus on «Списать…»", async () => {
    stage([lot], {
      [`POST /api/stock/batches/${lot.id}/writeoff`]: () => json({ lot: { ...lot, version: 5, written_off: "7", balance: "113", available: "113" } }),
    });
    const dialog = await openWriteoff();
    fireEvent.change(dialog.getByLabelText("Количество"), { target: { value: "1" } });
    fireEvent.change(dialog.getByLabelText("Назначение списания"), { target: { value: "713К.4" } });
    fireEvent.click(dialog.getByRole("button", { name: "Списать" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Списать" })).not.toBeInTheDocument());
    await waitFor(() => expect(screen.getByRole("button", { name: "Списать…" })).toHaveFocus());
    expect(screen.getByText("Остаток", { selector: "dt" }).nextElementSibling).toHaveTextContent("113 м");
  });
});

it("the passport line reads «2,75 г» and «Техническое описание»", async () => {
  stage([{ ...lot, unit_mass_g: "2.75", datasheet: "https://example.com/ds.pdf" }]);
  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  const passport = await screen.findByLabelText("Паспорт партии");
  expect(passport).toHaveTextContent("Масса 1 шт: 2,75 г");
  expect(passport).toHaveTextContent("Техническое описание: https://example.com/ds.pdf");
  expect(passport.textContent).not.toContain("Datasheet");
});

it("a sort by «Свободно» orders the groups too, not only the lots inside a group", async () => {
  const lots = [
    { ...lot, id: "42000000-0000-0000-0000-00000000000a", grn: "PPM.26.0000A", series: "A", available: "300", balance: "300" },
    { ...lot, id: "42000000-0000-0000-0000-00000000000b", grn: "PPM.26.0000B", series: "B", available: "5", balance: "5" },
    { ...lot, id: "42000000-0000-0000-0000-00000000000c", grn: "PPM.26.0000C", series: "C", available: "40", balance: "40" },
  ];
  stage(lots);
  render(<WarehousePage />);
  await screen.findByText("PPM.26.0000A");
  const groups = () => [...document.querySelectorAll(".stock-group-label")].map((label) => label.textContent?.split(" · ")[0]);
  expect(groups()).toEqual(["A", "B", "C"]);
  fireEvent.click(screen.getByRole("button", { name: /^Свободно/ }));
  await waitFor(() => expect(groups()).toEqual(["B", "C", "A"]));
  fireEvent.click(screen.getByRole("button", { name: /^Свободно/ }));
  await waitFor(() => expect(groups()).toEqual(["A", "C", "B"]));
});

it("«Таблица склада»: a row opens the lot window with its actions; the name is the keyboard way in; Esc closes it", async () => {
  stage([lot]);
  render(<WarehousePage />);
  await screen.findByText(lot.grn);
  fireEvent.click(screen.getByRole("button", { name: "Таблица склада" }));
  const table = within(screen.getByRole("table", { name: "Таблица склада" }));
  const name = table.getByRole("button", { name: `Открыть партию ${lot.grn}` });
  expect(name).toHaveAttribute("aria-haspopup", "dialog");
  fireEvent.click(table.getByText(lot.grn).closest("tr")!);
  const card = within(await screen.findByRole("dialog", { name: `Партия ${lot.grn}` }));
  for (const action of ["Списать…", "Переместить…", "Правка…", "Этикетка…"]) expect(card.getByRole("button", { name: action })).toBeInTheDocument();
  expect(card.getByRole("region", { name: "История партии" })).toBeInTheDocument();
  fireEvent.click(card.getByRole("button", { name: /^Ещё/ }));
  expect(card.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Вернуть на склад…", "Позиция номенклатуры…", "Отменить последнее…"]);
  fireEvent.click(card.getByRole("button", { name: /^Ещё/ }));
  fireEvent.keyDown(document.body, { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("dialog", { name: `Партия ${lot.grn}` })).not.toBeInTheDocument());
  // The keyboard opens it too.
  fireEvent.click(name);
  expect(await screen.findByRole("dialog", { name: `Партия ${lot.grn}` })).toBeInTheDocument();
});

it("«Позиция номенклатуры…» says it searches and that nothing was found", async () => {
  stage([lot], { "GET /api/purchasing/items?q=": () => json({ items: [], counts: {}, total: 0, page: 1, page_size: 50 }) });
  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  await lotMenu("Позиция номенклатуры…");
  const dialog = within(await screen.findByRole("dialog", { name: "Позиция номенклатуры" }));
  fireEvent.change(dialog.getByLabelText("Найти позицию номенклатуры"), { target: { value: "Клемма" } });
  expect(dialog.getByRole("status")).toHaveTextContent("Ищем…");
  await waitFor(() => expect(dialog.getByRole("status")).toHaveTextContent("Ничего не найдено по «Клемма»"));
});
