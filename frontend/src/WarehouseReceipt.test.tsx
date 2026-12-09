import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { WarehousePage } from "./WarehousePage";
import type { ScanAgentInfo, WarehouseLot } from "./api";
import { forgetPersonalViews } from "./personalViews";
import { forgetScanDevice } from "./ScanAgent";

const lot: WarehouseLot = {
  id: "40000000-0000-0000-0000-000000000001", version: 1, warehouse: "ЦАР", grn: "FRX.26.0000009", package: "",
  article: "GHR-04V-S", series: "", name: "Разъём", item_type: "Комплектующие", purpose: "Склад", unit: "шт",
  storage_location: "1F4", inbound: "10", written_off: "0", reserved: "0", balance: "10", available: "10", source_receiving_ids: [],
};
const receipt = {
  id: "r1", version: 1, warehouse: "ЦАР", supplier: "", invoice_number: "", invoice_date: null, upd_number: "", upd_date: null,
  purpose: "Склад", scan_file: "", created_at: "2026-10-23T10:00:00", created_by: "u", lots_count: 0,
};
const scanAgent: ScanAgentInfo = {
  id: "receipt-pc", pc: "TEST", version: "2.2.0", live: true,
  scanners: [{ id: "receipt-scanner", name: "Тестовый сканер" }],
};
const scanDevice = { agent_id: scanAgent.id, scanner_id: "receipt-scanner" };

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

type Call = { path: string; method: string; body: Record<string, unknown> | null };

/** The warehouse API of the supply on a mocked contract; `handlers` override single routes. */
function mockApi(handlers: Record<string, (call: Call) => Response | undefined> = {}) {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const call: Call = { path, method: init?.method ?? "GET", body: typeof init?.body === "string" ? JSON.parse(init.body) : null };
    calls.push(call);
    const custom = handlers[`${call.method} ${path.split("?")[0]}`]?.(call);
    if (custom) return custom;
    if (call.method === "GET" && path === "/api/auth/ui-settings") return json({ views: { "scan.device": scanDevice } });
    if (call.method === "GET" && path === "/api/stock/scan/agents") return json({ agents: [scanAgent] });
    if (call.method === "GET" && path.split("?")[0] === "/api/stock") return json({ lots: [], total: 0, truncated: 0, next_cursor: null });
    if (path.startsWith("/api/stock/article-info")) return json({ info: null, places: [], expected: null });
    if (path.startsWith("/api/stock/receipts?")) return json({ receipts: [] });
    if (call.method === "POST" && path === "/api/stock/receipts") return json({ ...receipt, ...call.body });
    if (call.method === "POST" && path === "/api/stock/receipts/r1/accept") {
      return json({ lot: { ...lot, storage_location: String(call.body?.storage_location) }, label_job_id: "j1", label_error: "" });
    }
    if (path.startsWith("/api/stock/places?")) return json({ warehouse: "ЦАР", shelf: "12C", occupied: ["12C1", "12C4"], next_number: 2 });
    throw new Error(`Unexpected request: ${path}`);
  });
  return calls;
}

beforeEach(() => { forgetPersonalViews(); forgetScanDevice(); });
afterEach(() => { cleanup(); forgetPersonalViews(); forgetScanDevice(); vi.restoreAllMocks(); window.localStorage.clear(); });

async function openSupply() {
  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: "+ Внести позиции" }));
  return screen.findByRole("dialog", { name: "Внести позиции" });
}

const cellOf = (label: string, row = 1) => screen.getByLabelText(`${label}, строка ${row}`) as HTMLInputElement;
const type = (label: string, value: string, row = 1) => fireEvent.change(cellOf(label, row), { target: { value } });

it("scan correction learning is opt-in and sends explicit packaging and a stable acceptance UUID", async () => {
  const calls = mockApi({
    "POST /api/stock/receipts/scan": () => json({ id: "scan", status: "done", result: {
      scan_file: "/api/stock/receipts/files/00000000-0000-0000-0000-000000000001", note: "",
      recognised: { supplier: "Поставщик", inn: "7707083893" },
      lines: [{ article: "RAW", name: "Контакт", quantity: "200", unit: "шт", file_id: "00000000-0000-0000-0000-000000000001",
        source_line_key: "line:1", invoice_quantity: "2", invoice_unit: "упак",
        original: { article: "RAW", name: "Контакт", quantity: "200", unit: "шт", invoice_quantity: "2", invoice_unit: "упак" } }],
    } }),
  });
  await openSupply();
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: [new File(["x"], "upd.pdf", { type: "application/pdf" })] } });
  const remember = await screen.findByLabelText("Запомнить для этого поставщика, строка 1");
  expect(remember).not.toBeChecked();
  expect(screen.getByLabelText("ИНН поставщика")).toHaveValue("7707083893");
  type("Артикул", "CORRECT");
  type("Кол-во", "50");
  fireEvent.click(remember);
  fireEvent.change(screen.getByLabelText("Основа количества, строка 1"), { target: { value: "packs" } });
  expect(screen.getByLabelText("Размер упаковки, строка 1")).toHaveValue("");
  fireEvent.change(screen.getByLabelText("Размер упаковки, строка 1"), { target: { value: "100" } });
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: "Принять строку 1" }));
  const dialog = within(await screen.findByRole("dialog", { name: "Принять позицию" }));
  fireEvent.change(dialog.getByLabelText("Место хранения"), { target: { value: "1F4" } });
  fireEvent.click(dialog.getByRole("button", { name: "Принять" }));
  await screen.findByText(/Принято · ГРН/);
  const request = calls.find((call) => call.path.endsWith("/accept"))!.body!;
  expect(request).toMatchObject({ article: "CORRECT", quantity: "50", acceptance_id: expect.stringMatching(/^[0-9a-f-]{36}$/),
    learning: { action: "remember", quantity_basis: "packs", pack_size: "100", convert_quantity: true, source_line_key: "line:1" } });
});

it("a stale rule conflict cannot be overridden by the receiving confirmation button", async () => {
  mockApi({ "POST /api/stock/receipts/r1/accept": () => json({ detail: "Правило поставщика изменено — проверьте строку заново" }, 409) });
  await openSupply();
  type("Артикул", "A");
  type("Кол-во", "2");
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: "Принять строку 1" }));
  const dialog = within(await screen.findByRole("dialog", { name: "Принять позицию" }));
  fireEvent.change(dialog.getByLabelText("Место хранения"), { target: { value: "1F4" } });
  fireEvent.click(dialog.getByRole("button", { name: "Принять" }));
  await dialog.findByText("Правило поставщика изменено — проверьте строку заново");
  expect(dialog.queryByRole("button", { name: "Всё равно принять" })).toBeNull();
});

it("a supplier without INN needs explicit name confirmation before applying a rule", async () => {
  const calls = mockApi({
    "POST /api/stock/receipts/scan": () => json({ id: "scan", status: "done", result: {
      scan_file: "/api/stock/receipts/files/file", note: "", recognised: { supplier: "Поставщик", inn: "" },
      lines: [{ article: "RAW", name: "Контакт", quantity: "2", unit: "шт", file_id: "file", source_line_key: "line:1",
        original: { article: "RAW", name: "Контакт", quantity: "2", unit: "шт", invoice_quantity: "2", invoice_unit: "шт" } }],
    } }),
    "POST /api/stock/receipts/learning-preview": () => json({ learning: {
      rule_id: "rule", rule_version: 1, supplier_key: "name:поставщик", active: true, article: "CORRECT",
      manufacturer: "", stock_unit: "шт", pack_size: "", quantity_basis: "base", quantity: null, warning: "",
    } }),
  });
  await openSupply();
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: [new File(["x"], "upd.pdf", { type: "application/pdf" })] } });
  const check = await screen.findByRole("button", { name: "Проверить правило" });
  expect(check).toBeDisabled();
  fireEvent.click(screen.getByLabelText("Подтвердить поставщика по названию, строка 1"));
  fireEvent.click(check);
  await screen.findByText("Применено правило поставщика");
  expect(cellOf("Артикул")).toHaveValue("CORRECT");
  expect(calls.find((call) => call.path.endsWith("learning-preview"))!.body).toMatchObject({ confirm_supplier_name: true, supplier_inn: "" });
  expect(screen.getByLabelText("Запомнить для этого поставщика, строка 1")).not.toBeChecked();
  fireEvent.click(screen.getByLabelText("Подтвердить поставщика по названию, строка 1"));
  expect(check).toBeDisabled();
  expect(cellOf("Артикул")).toHaveValue("RAW");
  expect(screen.queryByText("Применено правило поставщика")).not.toBeInTheDocument();
});

it("«XHP-4@JST» in Артикул: split on leaving the cell or at once when pasted, the lookup asks for the bare article", async () => {
  const calls = mockApi();
  await openSupply();
  type("Артикул", "XHP-4@JST");
  expect(cellOf("Артикул")).toHaveValue("XHP-4@JST"); // not while typing
  fireEvent.blur(cellOf("Артикул"));
  await waitFor(() => expect(cellOf("Артикул")).toHaveValue("XHP-4"));
  expect(cellOf("Производитель")).toHaveValue("JST");
  await waitFor(() => expect(calls.some((call) => call.path.startsWith("/api/stock/article-info?q=XHP-4&"))).toBe(true));

  const second = cellOf("Артикул", 2);
  fireEvent.change(cellOf("Производитель", 2), { target: { value: "Molex Inc." } });
  fireEvent.paste(second, { clipboardData: { getData: () => "0039012085@Molex" } });
  await waitFor(() => expect(cellOf("Артикул", 2)).toHaveValue("0039012085"));
  expect(cellOf("Производитель", 2)).toHaveValue("Molex Inc.");
});

it("types an article and a quantity: the lookup fills only the empty cells, quietly, with the supply's data", async () => {
  const calls = mockApi({
    "GET /api/stock/article-info": () => json({
      info: { name: "N-male RG-58", series: "N", item_type: "Коаксиальный соединитель", manufacturer: "Amphenol", source: "разбор кода" },
      places: [], expected: null,
    }),
  });
  await openSupply();
  fireEvent.change(screen.getByLabelText("Поставщик"), { target: { value: "ООО Ромашка" } });
  fireEvent.change(screen.getByLabelText("№ счёта"), { target: { value: "С-7" } });
  type("Партия поставщика", "МОЯ");
  type("Артикул", "N-C58P");
  type("Кол-во", "10");

  await waitFor(() => expect(cellOf("Наименование")).toHaveValue("N-male RG-58"));
  expect(cellOf("Партия поставщика")).toHaveValue("МОЯ");
  expect(cellOf("Производитель")).toHaveValue("Amphenol");
  expect(cellOf("Наименование")).toHaveClass("wr-auto");
  expect(cellOf("Партия поставщика")).not.toHaveClass("wr-auto");
  const lookup = calls.find((call) => call.path.startsWith("/api/stock/article-info"))!;
  const query = new URLSearchParams(lookup.path.split("?")[1]);
  expect(Object.fromEntries(query)).toEqual({ q: "N-C58P", supplier: "ООО Ромашка", invoice_number: "С-7", warehouse: "ЦАР" });

  fireEvent.change(cellOf("Наименование"), { target: { value: "Моё" } });
  expect(cellOf("Наименование")).not.toHaveClass("wr-auto");
});

it("pastes a legacy block with a header row: lines and the empty header fields", async () => {
  mockApi();
  await openSupply();
  const block = [
    "Контрагент\t№ УПД\tДата УПД\tНомер счета\tДата счета\tарт ПОСТАВЩИКА\tСЕРИЯ\tприход\tЕд. изм",
    "ООО Рога\tУПД-5\t01.10.2026\tС-7\t02.10.2026\tA-1\t13\t1 500,5\tшт",
    "\t\t\t\t\tA-2\t\t3\tм",
  ].join("\n");
  fireEvent.paste(cellOf("Артикул"), { clipboardData: { getData: () => block } });

  expect(cellOf("Артикул", 1)).toHaveValue("A-1");
  expect(cellOf("Партия поставщика", 1)).toHaveValue("13");
  expect(cellOf("Кол-во", 1)).toHaveValue("1500.5");
  expect(cellOf("Артикул", 2)).toHaveValue("A-2");
  expect(cellOf("Ед.", 2)).toHaveValue("м");
  expect(screen.getByLabelText("Поставщик")).toHaveValue("ООО Рога");
  expect(screen.getByLabelText("№ УПД *")).toHaveValue("УПД-5");
  expect(screen.getByLabelText("Дата УПД")).toHaveValue("2026-10-01");
  expect(screen.getByLabelText("№ счёта")).toHaveValue("С-7");
  expect(screen.getByLabelText("Дата счёта")).toHaveValue("2026-10-02");
  expect(screen.getByText(/Вставлено строк: 2, из таблицы заполнена шапка \(5\)/)).toBeInTheDocument();
});

it("accepts a row: the supply is created first, then the position with its place and labels; the row turns read-only", async () => {
  const calls = mockApi();
  await openSupply();
  fireEvent.change(screen.getByLabelText("Поставщик"), { target: { value: "ООО Ромашка" } });
  type("Артикул", "GHR-04V-S");
  type("Кол-во", "10");
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: "Принять строку 1" }));

  const dialog = within(await screen.findByRole("dialog", { name: "Принять позицию" }));
  expect(dialog.getByText("GHR-04V-S · Разъём · 10 шт")).toBeInTheDocument();
  fireEvent.click(dialog.getByRole("button", { name: "Принять" }));
  expect(await dialog.findByRole("alert")).toHaveTextContent("Укажите место");
  expect(dialog.getByLabelText("Место хранения")).toHaveAttribute("aria-invalid", "true");
  expect(calls.some((call) => call.path.endsWith("/accept"))).toBe(false);
  fireEvent.change(dialog.getByLabelText("Место хранения"), { target: { value: "1F4" } });
  expect(dialog.getByLabelText("Место хранения")).not.toHaveAttribute("aria-invalid");
  expect(dialog.queryByRole("alert")).toBeNull();
  fireEvent.change(dialog.getByLabelText("Этикеток"), { target: { value: "3" } });
  fireEvent.click(dialog.getByRole("button", { name: "Принять" }));

  expect(await screen.findByText(/Принято · ГРН FRX\.26\.0000009 · место 1F4/)).toBeInTheDocument();
  expect(screen.queryByRole("dialog", { name: "Принять позицию" })).toBeNull();
  expect(screen.getByText(/этикеток 3/)).toBeInTheDocument();
});

it("sends the supply header before the first acceptance and the labels count with it", async () => {
  const calls = mockApi();
  await openSupply();
  fireEvent.change(screen.getByLabelText("Поставщик"), { target: { value: "ООО Ромашка" } });
  fireEvent.change(screen.getByLabelText("Дата счёта"), { target: { value: "2026-10-02" } });
  type("Артикул", "GHR-04V-S");
  type("Кол-во", "10");
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: "Принять строку 1" }));
  const dialog = within(await screen.findByRole("dialog", { name: "Принять позицию" }));
  fireEvent.change(dialog.getByLabelText("Место хранения"), { target: { value: "1F4" } });
  fireEvent.change(dialog.getByLabelText("Этикеток"), { target: { value: "3" } });
  fireEvent.click(dialog.getByRole("button", { name: "Принять" }));
  await screen.findByText(/Принято · ГРН/);

  const posts = calls.filter((call) => call.method === "POST").map((call) => call.path);
  expect(posts).toEqual(["/api/stock/receipts", "/api/stock/receipts/r1/accept"]);
  expect(calls.find((call) => call.path === "/api/stock/receipts" && call.method === "POST")!.body).toEqual({
    warehouse: "ЦАР", supplier: "ООО Ромашка", supplier_inn: "", invoice_number: "", invoice_date: "2026-10-02", upd_number: "—", upd_date: null, prd_number: "", prd_date: null, purpose: "Склад",
  });
  expect(calls.find((call) => call.path.endsWith("/accept"))!.body).toMatchObject({
    article: "GHR-04V-S", quantity: "10", unit: "шт", purpose: "Склад", storage_location: "1F4", labels: 3, confirm_expected: false,
  });
});

it("a later header edit goes up with the version before the next acceptance", async () => {
  const calls = mockApi({ "PUT /api/stock/receipts/r1": (call) => json({ ...receipt, ...call.body, version: 2 }) });
  await openSupply();
  for (const row of [1, 2]) {
    type("Артикул", `ART-${row}`, row);
    type("Кол-во", "1", row);
  }
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: "Принять строку 1" }));
  let dialog = within(await screen.findByRole("dialog", { name: "Принять позицию" }));
  fireEvent.change(dialog.getByLabelText("Место хранения"), { target: { value: "1F4" } });
  fireEvent.click(dialog.getByRole("button", { name: "Принять" }));
  await screen.findByText(/Принято · ГРН/);

  fireEvent.change(screen.getByLabelText("№ счёта"), { target: { value: "С-9" } });
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: "Принять строку 2" }));
  dialog = within(await screen.findByRole("dialog", { name: "Принять позицию" }));
  fireEvent.change(dialog.getByLabelText("Место хранения"), { target: { value: "1F5" } });
  fireEvent.click(dialog.getByRole("button", { name: "Принять" }));
  await waitFor(() => expect(calls.filter((call) => call.path.endsWith("/accept"))).toHaveLength(2));

  const put = calls.find((call) => call.method === "PUT")!;
  expect(put.body).toMatchObject({ invoice_number: "С-9", version: 1 });
  expect(calls.filter((call) => call.method === "POST" && call.path === "/api/stock/receipts")).toHaveLength(1);
});

it("a 409 «ожидается в Приёмке» shows the reason and accepts only on «Всё равно принять»", async () => {
  let attempts = 0;
  const calls = mockApi({
    "GET /api/stock/article-info": () => json({ info: null, places: ["1F4", "2A3"], expected: { order_number: "17", supplier: "ООО" } }),
    "POST /api/stock/receipts/r1/accept": (call) => {
      attempts += 1;
      if (!call.body?.confirm_expected) return json({ detail: "Позиция ожидается в Приёмке: заказ 17. Принять здесь всё равно?" }, 409);
      return json({ lot, label_job_id: null, label_error: "Принтер не отвечает" });
    },
  });
  await openSupply();
  type("Артикул", "GHR-04V-S");
  type("Кол-во", "2");
  expect(await screen.findByText("ожидается в Приёмке: заказ № 17")).toBeInTheDocument();
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: "Принять строку 1" }));
  const dialog = within(await screen.findByRole("dialog", { name: "Принять позицию" }));
  expect(dialog.getByText("уже лежит:")).toBeInTheDocument();
  fireEvent.click(dialog.getByRole("button", { name: "2A3" }));
  expect(dialog.getByLabelText("Место хранения")).toHaveValue("2A3");
  fireEvent.click(dialog.getByRole("button", { name: "Принять" }));

  expect(await dialog.findByText("Позиция ожидается в Приёмке: заказ 17. Принять здесь всё равно?")).toBeInTheDocument();
  expect(screen.queryByText(/Принято · ГРН/)).toBeNull();
  fireEvent.click(dialog.getByRole("button", { name: "Всё равно принять" }));

  expect(await screen.findByText(/Принято · ГРН/)).toBeInTheDocument();
  expect(screen.getByText("Принтер не отвечает")).toBeInTheDocument();
  expect(attempts).toBe(2);
  expect(calls.filter((call) => call.path.endsWith("/accept")).map((call) => call.body?.confirm_expected)).toEqual([false, true]);
});

it("marks a busy place in the acceptance window without blocking it, and prints the label once more on request", async () => {
  const calls = mockApi({
    "POST /api/stock/batches/40000000-0000-0000-0000-000000000001/label": () => json({ status: "queued", reason: "", file: "j", copies: 1, job_id: "j" }),
  });
  await openSupply();
  type("Артикул", "GHR-04V-S");
  type("Кол-во", "2");
  chooseCategories();
  fireEvent.click(screen.getByRole("button", { name: "Принять строку 1" }));
  const dialog = within(await screen.findByRole("dialog", { name: "Принять позицию" }));
  const place = dialog.getByLabelText("Место хранения");
  fireEvent.change(place, { target: { value: "12C4" } });
  await waitFor(() => expect(place).toHaveClass("place-busy"));
  expect(dialog.getByText(/Здесь уже лежит другая позиция/)).toBeInTheDocument();
  fireEvent.click(dialog.getByRole("button", { name: "Принять" }));

  fireEvent.click(await screen.findByRole("button", { name: "Этикетка ещё раз" }));
  await waitFor(() => expect(calls.some((call) => call.path.endsWith("/label"))).toBe(true));
  expect(await screen.findByText(/этикеток 1/)).toBeInTheDocument();
});

it("resumes a recent supply: its accepted lots come back as read-only rows", async () => {
  mockApi({
    "GET /api/stock/receipts": () => json({ receipts: [{ ...receipt, supplier: "ООО Ромашка", upd_number: "5", lots_count: 1 }] }),
    "GET /api/stock/receipts/r1": () => json({ receipt: { ...receipt, supplier: "ООО Ромашка", upd_number: "5", lots_count: 1 }, lots: [lot] }),
  });
  await openSupply();
  fireEvent.change(await screen.findByLabelText("Продолжить поставку"), { target: { value: "r1" } });

  expect(await screen.findByText(/Принято · ГРН FRX\.26\.0000009 · место 1F4/)).toBeInTheDocument();
  expect(screen.getByLabelText("Поставщик")).toHaveValue("ООО Ромашка");
  expect(screen.getByLabelText("№ УПД *")).toHaveValue("5");
});

it("scans a УПД: fills the empty header fields, appends the lines and shows the note", async () => {
  mockApi({
    "POST /api/stock/receipts/scan": () => json({ id: "f1", status: "done", error: "", result: null, recognising: true, scan_file: "scan-1.pdf" }),
    "GET /api/stock/receipts/scan-jobs/f1": () => json({ id: "f1", status: "done", error: "", recognising: false, scan_file: "scan-1.pdf", result: {
      scan_file: "scan-1.pdf", note: "Распознано: 1 строка. Проверьте.",
      recognised: { supplier: "ООО Скан", inn: "", upd_number: "17", upd_date: "03.10.2026", invoice_number: "", invoice_date: "" },
      lines: [{ article: "Z-1", name: "Зет", quantity: "4", unit: "шт" }],
    } }),
  });
  await openSupply();
  fireEvent.change(screen.getByLabelText("№ счёта"), { target: { value: "С-1" } });
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: [new File(["x"], "upd.pdf", { type: "application/pdf" })] } });

  expect(await screen.findByText("Распознано: 1 строка. Проверьте.")).toBeInTheDocument();
  expect(screen.getByLabelText("Поставщик")).toHaveValue("ООО Скан");
  expect(screen.getByLabelText("Дата УПД")).toHaveValue("2026-10-03");
  expect(screen.getByLabelText("№ счёта")).toHaveValue("С-1");
  expect(cellOf("Артикул")).toHaveValue("Z-1");
  expect(cellOf("Наименование")).toHaveValue("Зет");
});

it("a scanned line: the catalog name replaces the model's, the printed УПД line stays on the cell and goes with «Принять»", async () => {
  const printed = "Контакт обжимной SXH-001T-P0.6 (JST) упаковка 6000 шт, код 00-00042353";
  const calls = mockApi({
    "POST /api/stock/receipts/scan": () => json({ id: "f2", status: "done", error: "", result: {
      scan_file: "scan-3.pdf", note: "",
      recognised: { supplier: "ООО Скан", inn: "", upd_number: "17", upd_date: "2026-10-20", invoice_number: "45", invoice_date: "2026-10-01", prd_number: "916, 917", prd_date: "2026-10-19" },
      lines: [
        { article: "SXH-001T-P0.6", name: "Контакт обжимной JST SXH, 0,08–0,2 мм²", upd_name: printed, item_type: "Терминал", manufacturer: "JST", quantity: "6000", unit: "шт" },
        { article: "Z-9", name: "Хомут 2,5×100", upd_name: "Хомут нейлоновый 2,5х100 белый", item_type: "", manufacturer: "", quantity: "2", unit: "упак" },
      ],
    }, recognising: false, scan_file: "scan-3.pdf" }),
    "GET /api/stock/article-info": (call) => call.path.includes("q=SXH-001T-P0.6")
      ? json({ info: { name: "Контакт SXH-001T-P0.6", item_type: "Контакт", source: "партия OLD.26.0000001" }, places: [], expected: null })
      : json({ info: null, places: [], expected: null }),
  });
  await openSupply();
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: [new File(["x"], "upd.pdf", { type: "application/pdf" })] } });

  await waitFor(() => expect(cellOf("Наименование")).toHaveValue("Контакт SXH-001T-P0.6"));
  expect(cellOf("Тип")).toHaveValue("Контакт");
  expect(cellOf("Производитель")).toHaveValue("JST");
  expect(cellOf("Наименование")).toHaveAttribute("title", `По УПД: ${printed}`);
  expect(cellOf("Наименование", 2)).toHaveValue("Хомут 2,5×100"); // nothing in the catalog: the model's name stays
  expect(screen.getByLabelText("№ ПРД")).toHaveValue("916, 917");
  expect(screen.getByLabelText("Дата ПРД")).toHaveValue("2026-10-19");
  expect(screen.getByLabelText("№ счёта")).toHaveValue("45");

  chooseCategories();

  fireEvent.click(screen.getByRole("button", { name: "Принять строку 1" }));
  const dialog = within(await screen.findByRole("dialog", { name: "Принять позицию" }));
  fireEvent.change(dialog.getByLabelText("Место хранения"), { target: { value: "1F4" } });
  fireEvent.click(dialog.getByRole("button", { name: "Принять" }));
  await screen.findByText(/Принято · ГРН/);
  expect(calls.find((call) => call.method === "POST" && call.path === "/api/stock/receipts")!.body).toMatchObject({
    invoice_number: "45", prd_number: "916, 917", prd_date: "2026-10-19", scan_file: "scan-3.pdf",
  });
  expect(calls.find((call) => call.path.endsWith("/accept"))!.body).toMatchObject({
    name: "Контакт SXH-001T-P0.6", item_type: "Контакт", manufacturer: "JST", upd_name: printed,
  });
});

it("scans from the scanner: waits for the PC, then fills the header like a file upload", async () => {
  const calls = mockApi({
    "POST /api/stock/receipts/scan-jobs": () => json({ id: "s1", status: "pending" }),
    "GET /api/stock/receipts/scan-jobs/s1": () => json({
      id: "s1", status: "done", error: "",
      result: {
        scan_file: "scan-2.pdf", note: "Распознано: 1 строка.",
        recognised: { supplier: "ООО Сканер", inn: "", upd_number: "21", upd_date: "", invoice_number: "", invoice_date: "" },
        lines: [{ article: "S-1", name: "Эс", quantity: "2", unit: "шт" }],
      },
    }),
  });
  await openSupply();
  fireEvent.click(screen.getByRole("button", { name: "Сканировать" }));

  expect(await screen.findByText("Распознано: 1 строка.")).toBeInTheDocument();
  expect(screen.getByLabelText("Поставщик")).toHaveValue("ООО Сканер");
  expect(cellOf("Артикул")).toHaveValue("S-1");
  expect(calls.some((call) => call.method === "POST" && call.path === "/api/stock/receipts/scan-jobs")).toBe(true);
  expect(calls.find((call) => call.method === "POST" && call.path === "/api/stock/receipts/scan-jobs")!.body)
    .toEqual({ agent_id: scanDevice.agent_id, target_scanner: scanDevice.scanner_id });
  expect(screen.getByRole("button", { name: "+ Страница" })).toBeEnabled();
});

it("a scan in, its answer not yet: «Распознаю УПД…» until the background reading is stored", async () => {
  let polls = 0;
  mockApi({
    "POST /api/stock/receipts/scan-jobs": () => json({ id: "r1", status: "pending" }),
    "GET /api/stock/receipts/scan-jobs/r1": () => json(++polls < 2
      ? { id: "r1", status: "done", error: "", result: null, recognising: true, scan_file: "r.pdf" }
      : { id: "r1", status: "done", error: "", recognising: false, scan_file: "r.pdf", result: answer("r.pdf", "R-1") }),
  });
  await openSupply();
  fireEvent.click(screen.getByRole("button", { name: "Сканировать" }));
  expect(await screen.findByText("Распознаю УПД…", { exact: false })).toBeInTheDocument();
  expect(await screen.findByText("Распознано.", {}, { timeout: 4000 })).toBeInTheDocument();
  expect(cellOf("Артикул")).toHaveValue("R-1");
  expect(screen.queryByText(/Распознаю УПД/)).toBeNull();
});

it("shows the scanner error in red and frees the buttons", async () => {
  mockApi({
    "POST /api/stock/receipts/scan-jobs": () => json({ id: "s2", status: "pending" }),
    "GET /api/stock/receipts/scan-jobs/s2": () => json({ id: "s2", status: "failed", error: "Сканер не отвечает", result: null }),
  });
  await openSupply();
  fireEvent.click(screen.getByRole("button", { name: "Сканировать" }));

  const status = await screen.findByText("Сканер не отвечает");
  expect(status).toHaveClass("error");
  expect(screen.getByRole("button", { name: "Сканировать" })).toBeEnabled();
  expect(screen.getByRole("button", { name: "Файл…" })).toBeEnabled();
});

it("cancels a waiting scan: DELETE goes out and the buttons come back", async () => {
  const calls = mockApi({
    "POST /api/stock/receipts/scan-jobs": () => json({ id: "s3", status: "pending" }),
    "GET /api/stock/receipts/scan-jobs/s3": () => json({ id: "s3", status: "pending", error: "", result: null }),
    "DELETE /api/stock/receipts/scan-jobs/s3": () => json({ id: "s3", status: "failed" }),
  });
  await openSupply();
  fireEvent.click(screen.getByRole("button", { name: "Сканировать" }));

  expect(await screen.findByText(/Положите УПД на стекло сканера/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Сканировать" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Файл…" })).toBeDisabled();
  fireEvent.click(screen.getByText("Отменить"));

  await waitFor(() => expect(screen.getByRole("button", { name: "Сканировать" })).toBeEnabled());
  expect(calls.some((call) => call.method === "DELETE" && call.path === "/api/stock/receipts/scan-jobs/s3")).toBe(true);
  expect(screen.queryByText(/Положите УПД/)).toBeNull();
});

it("starts with one blank row, adds the next when the article is typed, and offers no buttons on blank rows", async () => {
  mockApi();
  await openSupply();
  expect(screen.getAllByLabelText(/^Артикул, строка/)).toHaveLength(1);
  expect(screen.queryByRole("button", { name: "Принять строку 1" })).toBeNull();
  type("Артикул", "GHR-04V-S");
  expect(screen.getAllByLabelText(/^Артикул, строка/)).toHaveLength(2);
  expect(screen.getByRole("button", { name: "Принять строку 1" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Принять строку 2" })).toBeNull();
});


const job = (id: string, result: unknown) => ({ id, status: "done", error: "", recognising: false, result });

const answer = (scan_file: string, ...articles: string[]) => ({
  scan_file, note: "Распознано.",
  recognised: { supplier: "ООО Скан", inn: "", upd_number: "17", upd_date: "", invoice_number: "", invoice_date: "" },
  lines: articles.map((article) => ({ article, name: "Н", quantity: "1", unit: "шт" })),
});

function scannerPages(files: string[]) {
  let started = 0;
  return mockApi({
    "POST /api/stock/receipts/scan-jobs": () => json({ id: `p${++started}`, status: "pending" }),
    "GET /api/stock/receipts/scan-jobs/p1": () => json({ id: "p1", status: "done", error: "", result: answer(files[0], "A-1") }),
    "GET /api/stock/receipts/scan-jobs/p2": () => json({ id: "p2", status: "done", error: "", result: answer(files[1], "A-2") }),
    "GET /api/stock/receipts/scan-jobs/p3": () => json({ id: "p3", status: "done", error: "", result: answer(files[2], "A-3") }),
    // The merged answer holds every sheet's lines, the first sheet's again too (as the server answers).
    "POST /api/stock/receipts/scan-merge": () => json(job("m1", answer("merged.pdf", "A-1", "A-2"))),
  });
}

it("a second sheet is merged with the first one: scan-merge gets both links, the line count is page-wide", async () => {
  const calls = scannerPages(["p1.pdf", "p2.pdf", "p3.pdf"]);
  await openSupply();
  fireEvent.click(screen.getByRole("button", { name: "Сканировать" }));
  expect(await screen.findByText("Скан:", { exact: false })).toBeInTheDocument();
  expect(screen.getByText(/1 стр\./)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "+ Страница" }));
  expect(await screen.findByText(/2 стр\./)).toBeInTheDocument();
  const merge = calls.filter((call) => call.path === "/api/stock/receipts/scan-merge");
  expect(merge).toHaveLength(1);
  expect(merge[0].body).toEqual({ files: ["p1.pdf", "p2.pdf"] });
  expect(screen.getByRole("link", { name: "открыть" })).toHaveAttribute("href", "merged.pdf");
  expect(cellOf("Артикул", 1)).toHaveValue("A-1");
  expect(cellOf("Артикул", 2)).toHaveValue("A-2");
  // 26.10: the first sheet's lines are not added twice — only the new sheet's line follows (+ the trailing blank row).
  expect(screen.getAllByLabelText(/^Артикул, строка/)).toHaveLength(3);
});

it("«Сканировать заново» drops the pages and the scan", async () => {
  const calls = scannerPages(["p1.pdf", "p2.pdf", "p3.pdf"]);
  await openSupply();
  fireEvent.click(screen.getByRole("button", { name: "Сканировать" }));
  expect(await screen.findByText(/1 стр\./)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Сканировать заново" }));
  await waitFor(() => expect(calls.filter((call) => call.path === "/api/stock/receipts/scan-jobs" && call.method === "POST")).toHaveLength(2));
  expect(await screen.findByText(/1 стр\./)).toBeInTheDocument();
  expect(calls.some((call) => call.path === "/api/stock/receipts/scan-merge")).toBe(false);
});

it("an ЭДО XML is posted as is, fills header and lines and is shown as a file, not a scan", async () => {
  const calls = mockApi({
    "POST /api/stock/receipts/scan": () => json({ id: "e1", status: "done", error: "", recognising: false, scan_file: "edo-1.xml", result: {
      scan_file: "edo-1.xml", note: "Электронный УПД (ЭДО) — данные из файла",
      recognised: { supplier: "ООО Ромашка", inn: "7701000019", upd_number: "РЭ-1", upd_date: "2026-09-15", invoice_number: "", invoice_date: "" },
      lines: [{ article: "RT-2", name: "Разъём РТ-2", quantity: "100", unit: "шт", supplier_code: "RT-2@TEST" }],
    } }),
  });
  await openSupply();
  expect(screen.getByLabelText("Файл УПД")).toHaveAttribute("accept", expect.stringContaining(".xml"));
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: [new File(["<xml/>"], "upd.xml", { type: "text/xml" })] } });

  expect(await screen.findByText("Электронный УПД (ЭДО) — данные из файла")).toBeInTheDocument();
  expect(screen.getByLabelText("Поставщик")).toHaveValue("ООО Ромашка");
  expect(screen.getByLabelText("№ УПД *")).toHaveValue("РЭ-1");
  expect(cellOf("Артикул")).toHaveValue("RT-2");
  expect(screen.getByText(/Файл ЭДО:/)).toBeInTheDocument();
  expect(screen.queryByText("+ Страница")).not.toBeInTheDocument();
  expect(calls.filter((call) => call.path === "/api/stock/receipts/scan-merge")).toHaveLength(0);
});

it("an ЭДО file does not go together with other files", async () => {
  mockApi({});
  await openSupply();
  const files = [new File(["x"], "a.xml", { type: "text/xml" }), new File(["x"], "b.pdf", { type: "application/pdf" })];
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files } });
  expect(await screen.findByText("Файл ЭДО — целый документ: выберите один файл")).toBeInTheDocument();
});

it("several files are uploaded one by one and merged once", async () => {
  let uploaded = 0;
  const calls = mockApi({
    "POST /api/stock/receipts/scan": () => json(job(`f${++uploaded}`, answer(`f${uploaded}.pdf`, `F-${uploaded}`))),
    "POST /api/stock/receipts/scan-merge": () => json(job("m1", answer("merged.pdf", "F-1"))),
  });
  await openSupply();
  const files = ["a", "b", "c"].map((name) => new File(["x"], `${name}.pdf`, { type: "application/pdf" }));
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files } });
  expect(await screen.findByText(/3 стр\./)).toBeInTheDocument();
  const merge = calls.filter((call) => call.path === "/api/stock/receipts/scan-merge");
  expect(merge).toHaveLength(1);
  expect(merge[0].body).toEqual({ files: ["f1.pdf", "f2.pdf", "f3.pdf"] });
});

/** What «Принять» needs besides the article and quantity: the ГРН category, «Тип», «Наименование» and the delivery's
 *  № УПД («—» when a test has no УПД). Only empty fields are filled. */
function chooseCategories() {
  screen.queryAllByLabelText("Категория ГРН",{exact:true}).forEach(select=>{if(!(select as HTMLSelectElement).value)fireEvent.change(select,{target:{value:"PPM"}});});
  for (const [label, value] of [["Тип", "Соединитель"], ["Наименование", "Разъём"], ["Ед.", "шт"]]) {
    screen.queryAllByLabelText(new RegExp(`^${label}, строка [0-9]+$`)).forEach((cell) => {
      if (!(cell as HTMLInputElement).value) fireEvent.change(cell, { target: { value } });
    });
  }
  const upd = screen.getByLabelText("№ УПД *") as HTMLInputElement;
  if (!upd.value) fireEvent.change(upd, { target: { value: "—" } });
}

it("«Принять» says what the line lacks instead of opening the window; a type off the list and a name in the article are marked", async () => {
  mockApi({ "GET /api/stock/item-types": () => json({ types: ["Соединитель"], counts: {}, choices: ["Соединитель", "Кабель"] }) });
  await openSupply();
  type("Артикул", "Разъём SMA");
  type("Кол-во", "2");
  screen.queryAllByLabelText("Категория ГРН", { exact: true }).forEach((select) => fireEvent.change(select, { target: { value: "PPM" } }));
  expect(await screen.findByText(/Артикул похож на наименование/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Принять строку 1" }));
  expect(await screen.findByText("Укажите № УПД поставки или «—», если УПД нет")).toBeInTheDocument();
  expect(screen.getByLabelText("№ УПД *")).toHaveAttribute("aria-invalid", "true");
  expect(cellOf("Артикул")).not.toHaveAttribute("aria-invalid");
  fireEvent.change(screen.getByLabelText("№ УПД *"), { target: { value: "—" } });
  expect(screen.getByLabelText("№ УПД *")).not.toHaveAttribute("aria-invalid");
  expect(screen.queryByText("Укажите № УПД поставки или «—», если УПД нет")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Принять строку 1" }));
  // «Ед.» is required too: no silent «шт» (walk 09.12).
  expect(await screen.findByText("Укажите тип, наименование и единицу")).toBeInTheDocument();
  expect(screen.getByLabelText("№ УПД *")).not.toHaveAttribute("aria-invalid");
  expect([cellOf("Тип"), cellOf("Наименование"), cellOf("Ед."), cellOf("Кол-во")].map((cell) => cell.getAttribute("aria-invalid"))).toEqual(["true", "true", "true", null]);
  type("Тип", "Разьемчик");
  type("Наименование", "Разъём SMA");
  type("Ед.", "шт");
  await waitFor(() => expect(cellOf("Тип")).toHaveAttribute("aria-invalid", "true"));
  fireEvent.click(screen.getByRole("button", { name: "Принять строку 1" }));
  expect(await screen.findByText("Тип «Разьемчик» не из списка: выберите тип из списка")).toBeInTheDocument();
  expect(screen.queryByRole("dialog", { name: "Принять позицию" })).not.toBeInTheDocument();
  type("Тип", "кабель");
  fireEvent.blur(cellOf("Тип"));
  expect(cellOf("Тип")).toHaveValue("Кабель");
  fireEvent.click(screen.getByRole("button", { name: "Принять строку 1" }));
  expect(await screen.findByRole("dialog", { name: "Принять позицию" })).toBeInTheDocument();
});
