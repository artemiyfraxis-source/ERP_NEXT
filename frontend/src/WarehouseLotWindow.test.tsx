import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { WarehousePage } from "./WarehousePage";
import { refusedField } from "./WarehouseLotWindow";
import { forgetPersonalViews } from "./personalViews";
import type { WarehouseLot } from "./api";

/* Lane ST-3 review (coordinator, 10.12.2026): the lot window stays current after a refusal or an operation that takes the
   lot out of the table, keeps «В базу данных…» for a reference editor who only reads the stock, and its windows ask
   before dropping typed input. */

const lot: WarehouseLot = {
  id: "43000000-0000-0000-0000-000000000001", version: 4, warehouse: "ЦАР", grn: "PPM.26.000009", package: "",
  article: "ТУТ-6/3", series: "S-1", name: "Термоусадка", item_type: "Материалы", purpose: "RND", unit: "м",
  storage_location: "2A3", inbound: "120", written_off: "6", reserved: "0", balance: "114", available: "114", source_receiving_ids: [],
};

type Call = { method: string; path: string; body?: Record<string, unknown> };

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

/** `stock()` answers the table, `byGrn()` the lot read by itself (`?q=<ГРН>&zero=true`); `routes` take «METHOD path-prefix». */
function stage(stock: () => WarehouseLot[], routes: Record<string, (call: Call) => Response> = {}, byGrn: () => WarehouseLot[] = stock) {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const call: Call = { method: init?.method ?? "GET", path: String(input), body: init?.body ? JSON.parse(String(init.body)) : undefined };
    calls.push(call);
    const route = Object.entries(routes).find(([key]) => `${call.method} ${call.path}`.startsWith(key));
    if (route) return route[1](call);
    if (call.path.split("?")[0] === "/api/stock" && call.method === "GET") {
      const lots = call.path.includes("zero=true") && call.path.includes("q=") ? byGrn() : stock();
      return json({ lots, total: lots.length, truncated: 0, next_cursor: null });
    }
    if (call.path.startsWith("/api/stock/totals")) return json({ group: "series", groups: [], articles: [] });
    if (call.path.startsWith("/api/auth/ui-settings")) return json({ views: {} });
    if (call.path.startsWith("/api/stock/journal")) return json({ rows: [], total: 0, truncated: 0 });
    return json({ detail: `Unexpected request: ${call.path}` }, 500);
  });
  return calls;
}

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); forgetPersonalViews(); });

async function openLot() {
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть партию/ }));
  return within(await screen.findByRole("dialog", { name: /^Партия / }));
}

it("a reference editor who only reads the stock keeps «В базу данных…» behind «Ещё»", async () => {
  stage(() => [lot], { "GET /api/references": () => json({ metadata: null, records: [] }) });
  render(<WarehousePage readOnly canEditReferences />);
  const card = await openLot();
  for (const name of ["Списать…", "Правка…", "Переместить…", "Этикетка…"]) expect(card.queryByRole("button", { name })).toBeNull();
  fireEvent.click(card.getByRole("button", { name: /^Ещё/ }));
  expect(card.getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["В базу данных…"]);
  fireEvent.click(card.getByRole("menuitem", { name: "В базу данных…" }));
  expect(await screen.findByRole("dialog", { name: "В базу данных" })).toBeInTheDocument();
});

it("a «Правка» refused for a stale lot reads the lot again, lists what changed, keeps the typed values and saves on the new version", async () => {
  let server = lot;
  const changed = { ...lot, version: 5, description: "чужая правка", storage_location: "2A4" };
  const puts: Call[] = [];
  stage(() => [server], {
    [`PUT /api/stock/batches/${lot.id}/row`]: (call) => {
      puts.push(call);
      if (call.body?.version !== server.version) {
        server = changed;
        return json({ detail: "Партия изменилась после загрузки формы" }, 409);
      }
      server = { ...server, version: server.version + 1, name: String(call.body?.name ?? server.name) };
      return json({ lot: server, changes: [], message: "" });
    },
  });
  render(<WarehousePage />);
  const card = await openLot();
  fireEvent.click(card.getByRole("button", { name: "Правка…" }));
  const form = within(screen.getByRole("form", { name: "Правка партии" }));
  // The purpose reads in full words, as in the lot window.
  expect(form.getByLabelText(/^Назначение/)).toHaveValue("НИОКР (опытный образец)");
  // Someone changes the lot meanwhile.
  server = changed;
  fireEvent.change(form.getByLabelText("Наименование"), { target: { value: "Термоусадка 6/3" } });
  fireEvent.click(form.getByRole("button", { name: /^Сохранить 1\sправку$/ }));

  const note = within(await form.findByRole("status", { name: "Что изменилось" }));
  expect(note.getByText(/^Описание: «—» → «чужая правка»/)).toBeInTheDocument();
  expect(note.getByText(/^Место хранения: «2A3» → «2A4»/)).toBeInTheDocument();
  // The typed name stays, the untouched place takes the new value.
  expect(form.getByLabelText("Наименование")).toHaveValue("Термоусадка 6/3");
  expect(form.getByLabelText("Место хранения")).toHaveValue("2A4");

  fireEvent.click(form.getByRole("button", { name: /^Сохранить 1\sправку$/ }));
  await waitFor(() => expect(puts).toHaveLength(2));
  // Only the typed field, on the version read again: someone else's place and description are not taken back.
  expect(puts[1].body).toEqual({ version: 5, name: "Термоусадка 6/3" });
  expect(within(await screen.findByRole("dialog", { name: /^Партия / })).getByRole("heading", { level: 2 })).toHaveTextContent("Термоусадка 6/3");
});

it("both changed the same field: the note takes the focus, the field shows both values, an overwrite is its own button", async () => {
  let server = lot;
  const theirs = { ...lot, version: 5, storage_location: "2A9" };
  const puts: Call[] = [];
  stage(() => [server], {
    [`PUT /api/stock/batches/${lot.id}/row`]: (call) => {
      puts.push(call);
      if (call.body?.version !== server.version) return json({ detail: "Партия изменилась после загрузки формы" }, 409);
      server = { ...server, version: server.version + 1, storage_location: String(call.body?.storage_location ?? server.storage_location), name: String(call.body?.name ?? server.name) };
      return json({ lot: server, changes: [], message: "" });
    },
  });
  render(<WarehousePage />);
  const card = await openLot();
  fireEvent.click(card.getByRole("button", { name: "Правка…" }));
  const form = within(screen.getByRole("form", { name: "Правка партии" }));
  fireEvent.change(form.getByLabelText("Место хранения"), { target: { value: "5C1" } });
  fireEvent.change(form.getByLabelText("Наименование"), { target: { value: "Термоусадка 6/3" } });
  server = theirs; // a colleague saved another place meanwhile
  fireEvent.click(form.getByRole("button", { name: /^Сохранить 2\sправки$/ }));

  const note = await form.findByRole("alert", { name: "Что изменилось" });
  await waitFor(() => expect(note).toHaveFocus());
  expect(note).toHaveTextContent("Место хранения: «2A3» → «2A9» — вы тоже правили это поле");
  expect(form.getByText(/у коллеги: «2A9» · у вас: «5C1»/)).toBeInTheDocument();
  // The usual save is gone: the overwrite is a button of its own.
  expect(form.queryByRole("button", { name: /^Сохранить 2\sправки$/ })).toBeNull();
  expect(puts).toHaveLength(1);
  fireEvent.click(form.getByRole("button", { name: "Сохранить поверх чужих правок (1)" }));
  await waitFor(() => expect(puts).toHaveLength(2));
  expect(puts[1].body).toEqual({ version: 5, storage_location: "5C1", name: "Термоусадка 6/3" });
});

it("«взять значение коллеги» drops the person's edit of that field and brings the usual save back", async () => {
  let server = lot;
  const puts: Call[] = [];
  stage(() => [server], {
    [`PUT /api/stock/batches/${lot.id}/row`]: (call) => {
      puts.push(call);
      if (call.body?.version !== server.version) return json({ detail: "Партия изменилась после загрузки формы" }, 409);
      server = { ...server, version: server.version + 1, name: String(call.body?.name ?? server.name) };
      return json({ lot: server, changes: [], message: "" });
    },
  });
  render(<WarehousePage />);
  const card = await openLot();
  fireEvent.click(card.getByRole("button", { name: "Правка…" }));
  const form = within(screen.getByRole("form", { name: "Правка партии" }));
  fireEvent.change(form.getByLabelText("Место хранения"), { target: { value: "5C1" } });
  fireEvent.change(form.getByLabelText("Наименование"), { target: { value: "Термоусадка 6/3" } });
  server = { ...lot, version: 5, storage_location: "2A9" };
  fireEvent.click(form.getByRole("button", { name: /^Сохранить 2\sправки$/ }));
  fireEvent.click(await form.findByRole("button", { name: "взять значение коллеги" }));
  expect(form.getByLabelText("Место хранения")).toHaveValue("2A9");
  expect(form.queryByText(/у коллеги:/)).toBeNull();
  fireEvent.click(form.getByRole("button", { name: /^Сохранить 1\sправку$/ }));
  await waitFor(() => expect(puts).toHaveLength(2));
  expect(puts[1].body).toEqual({ version: 5, name: "Термоусадка 6/3" });
});

it("a write-off refused for a stale lot shows the lot's new balance", async () => {
  let server = lot;
  stage(() => [server], {
    [`POST /api/stock/batches/${lot.id}/writeoff`]: () => { server = { ...lot, version: 6, written_off: "100", balance: "20", available: "20" }; return json({ detail: "Партия изменилась после загрузки формы" }, 409); },
  });
  render(<WarehousePage />);
  const card = await openLot();
  fireEvent.click(card.getByRole("button", { name: "Списать…" }));
  const dialog = within(await screen.findByRole("dialog", { name: "Списать" }));
  fireEvent.change(dialog.getByLabelText("Количество"), { target: { value: "50" } });
  fireEvent.change(dialog.getByLabelText("Назначение списания"), { target: { value: "713К.4" } });
  fireEvent.click(dialog.getByRole("button", { name: "Списать" }));
  expect(await dialog.findByRole("alert")).toHaveTextContent("Данные партии прочитаны заново — проверьте остаток");
  expect(dialog.getByLabelText("Партия")).toHaveTextContent("20 м");
  fireEvent.click(dialog.getByRole("button", { name: "Отмена" }));
  const back = within(await screen.findByRole("dialog", { name: /^Партия / }));
  expect(back.getByText("Остаток", { selector: "dt" }).nextElementSibling).toHaveTextContent("20 м");
});

it("a lot taken out of the table stays current in its window; a lot gone from the stock closes it with a line why", async () => {
  let table = [lot];
  let alone = [lot];
  stage(() => table, {}, () => alone);
  render(<WarehousePage />);
  await openLot();
  // Written off to zero elsewhere (or «В готовую продукцию»): the table without zero lots drops it; read alone it says 0.
  table = [];
  alone = [{ ...lot, version: 7, written_off: "120", balance: "0", available: "0" }];
  fireEvent.click(screen.getByRole("button", { name: "Обновить" }));
  const card = within(screen.getByRole("dialog", { name: /^Партия / }));
  expect(await card.findByText("Партия списана целиком — остатка нет.")).toBeInTheDocument();
  expect(card.getByText("Остаток", { selector: "dt" }).nextElementSibling).toHaveTextContent("0 м");
  expect(card.getByRole("button", { name: "Списать…" })).toBeDisabled();
  // Gone from the stock altogether.
  alone = [];
  fireEvent.click(screen.getByRole("button", { name: "Обновить" }));
  expect(await screen.findByText("Партии PPM.26.000009 больше нет на складе — окно закрыто.")).toBeInTheDocument();
  expect(screen.queryByRole("dialog", { name: /^Партия / })).toBeNull();
});

it("shows the maker's and the supplier's article in the lot window, whatever columns the table shows", async () => {
  stage(() => [{ ...lot, maker_article: "VL-6/3", supplier_article: "1396474" }]);
  render(<WarehousePage readOnly />);
  const card = await openLot();
  expect(card.getByText(/арт\. производителя VL-6\/3 · арт\. поставщика 1396474/)).toBeInTheDocument();
});

it("«Отменить последнее» folds away after an undo and says what was taken back", async () => {
  const calls = stage(() => [lot], {
    [`GET /api/stock/batches/${lot.id}/undo`]: () => json({ undo: { label: "Списание 6 м", occurred_at: "2026-12-10T10:00:00" }, reason: "" }),
    [`POST /api/stock/batches/${lot.id}/undo`]: () => json({ lot: { ...lot, version: 5, written_off: "0", balance: "120", available: "120" }, undone: "Списание 6 м" }),
  });
  render(<WarehousePage />);
  const card = await openLot();
  fireEvent.click(card.getByRole("button", { name: /^Ещё/ }));
  fireEvent.click(card.getByRole("menuitem", { name: "Отменить последнее…" }));
  fireEvent.click(await card.findByRole("button", { name: "Отменить последнее" }));
  expect(await card.findByText("Отменено: Списание 6 м")).toBeInTheDocument();
  expect(card.queryByRole("group", { name: "Отмена последнего движения" })).toBeNull();
  expect(calls.filter((call) => call.method === "POST")).toHaveLength(1);
  // The preview is not read again by itself: a second undo needs the menu again.
  expect(calls.filter((call) => call.method === "GET" && call.path.endsWith("/undo"))).toHaveLength(1);
});

it("«Списать» asks before Esc drops a typed quantity", async () => {
  stage(() => [lot]);
  render(<WarehousePage />);
  const card = await openLot();
  fireEvent.click(card.getByRole("button", { name: "Списать…" }));
  const dialog = within(await screen.findByRole("dialog", { name: "Списать" }));
  fireEvent.change(dialog.getByLabelText("Количество"), { target: { value: "2" } });
  fireEvent.keyDown(document.body, { key: "Escape" });
  const ask = within(await screen.findByRole("dialog", { name: "Несохранённые правки" }));
  fireEvent.click(ask.getByRole("button", { name: "Вернуться" }));
  expect(dialog.getByLabelText("Количество")).toHaveValue("2");
  fireEvent.keyDown(document.body, { key: "Escape" });
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Несохранённые правки" })).getByRole("button", { name: "Закрыть без сохранения" }));
  expect(await screen.findByRole("dialog", { name: /^Партия / })).toBeInTheDocument();
  // Nothing typed: Esc just hands back.
  fireEvent.click(screen.getByRole("button", { name: "Списать…" }));
  await screen.findByRole("dialog", { name: "Списать" });
  fireEvent.keyDown(document.body, { key: "Escape" });
  expect(await screen.findByRole("dialog", { name: /^Партия / })).toBeInTheDocument();
});

it("a refusal that says «вместо» is not put under «Место хранения»", () => {
  expect(refusedField(new Error("Укажите артикул вместо названия"))).toBeNull();
  expect(refusedField(new Error("Место 99Z1 не из раскладки"))).toBe("storage_location");
  expect(refusedField(new Error("Неизвестное место «99Z1»"))).toBe("storage_location");
});
