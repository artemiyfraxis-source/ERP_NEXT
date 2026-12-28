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
    const custom = handlers[`${call.method} ${path.split("?")[0]}`]?.(call)
      ?? (path.includes("/acceptances/") ? handlers["GET acceptance"]?.(call) ?? json({ detail: "Строка этой поставки с таким номером операции не принята" }, 404) : undefined);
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
    if (call.method === "POST" && /^\/api\/stock\/batches\/[^/]+\/label$/.test(path)) {
      return json({ status: "queued", reason: null, file: "j", copies: Number(call.body?.copies), job_id: "j" });
    }
    if (call.method === "GET" && path === "/api/stock/rack-layout") return json({ layout: { racks: 32, shelves: 26, perRack: {} } });
    throw new Error(`Unexpected request: ${path}`);
  });
  return calls;
}

beforeEach(() => { forgetPersonalViews(); forgetScanDevice(); window.sessionStorage.clear(); });
afterEach(() => { cleanup(); forgetPersonalViews(); forgetScanDevice(); vi.restoreAllMocks(); window.localStorage.clear(); window.sessionStorage.clear(); });

async function openSupply(lotOnPage = "") {
  render(<WarehousePage />);
  if (lotOnPage) await screen.findAllByText(lotOnPage); // the window knows the lots the list has loaded
  fireEvent.click(await screen.findByRole("button", { name: "+ Внести позиции" }));
  return screen.findByRole("dialog", { name: "Поставка" });
}

const cellOf = (label: string, row = 1) => screen.getByLabelText(`${label}, строка ${row}`) as HTMLInputElement;
const type = (label: string, value: string, row = 1) => fireEvent.change(cellOf(label, row), { target: { value } });
const showMoreColumns = () => fireEvent.click(screen.getByRole("button", { name: /^Ещё колонки/ }));
/** The row's own «Принять» in its «Место» cell (owner 10.12). */
const rowAccept = (row = 1) => screen.getByRole("button", { name: `Принять строку ${row}` });
/** «Принять все N» at the bottom: only with 2+ ready rows. */
const bulkAccept = () => screen.queryByRole("button", { name: /^Принять все \d+$/ });
/** What accepts the table now: «Принять все N» when it is there, else the first row's «Принять». */
const acceptButton = () => bulkAccept() ?? rowAccept(1);
const acceptAll = () => fireEvent.click(acceptButton());
const rowPrint = (row = 1) => screen.getByRole("button", { name: `Печать этикеток, строка ${row}` });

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
  acceptAll();
  expect(await screen.findByText("✓ принято")).toBeInTheDocument();
  const request = calls.find((call) => call.path.endsWith("/accept"))!.body!;
  expect(request).toMatchObject({ article: "CORRECT", quantity: "50", storage_location: "1F4", grn_category: "PPM", acceptance_id: expect.stringMatching(/^[0-9a-f-]{36}$/),
    learning: { action: "remember", quantity_basis: "packs", pack_size: "100", convert_quantity: true, source_line_key: "line:1" } });
});

it("a refused row keeps the server's reason in its «Проверка» cell; a stale rule offers no «Принять здесь»", async () => {
  mockApi({ "POST /api/stock/receipts/r1/accept": () => json({ detail: "Правило поставщика изменено — проверьте строку заново" }, 409) });
  await openSupply();
  type("Артикул", "A");
  type("Кол-во", "2");
  chooseCategories();
  acceptAll();
  expect(await screen.findByText("Правило поставщика изменено — проверьте строку заново")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Принять здесь" })).toBeNull();
  expect(acceptButton()).toBeDisabled(); // the refused row waits for a correction
  type("Кол-во", "3");
  expect(acceptButton()).toBeEnabled();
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
  fireEvent.click(screen.getByLabelText("Подтвердить поставщика по названию"));
  fireEvent.click(check);
  await screen.findByText("правило: CORRECT");
  expect(cellOf("Артикул")).toHaveValue("CORRECT");
  expect(calls.find((call) => call.path.endsWith("learning-preview"))!.body).toMatchObject({ confirm_supplier_name: true, supplier_inn: "" });
  expect(screen.getByLabelText("Запомнить для этого поставщика, строка 1")).not.toBeChecked();
  fireEvent.click(screen.getByLabelText("Подтвердить поставщика по названию"));
  expect(check).toBeDisabled();
  expect(cellOf("Артикул")).toHaveValue("RAW");
  expect(screen.queryByText("правило: CORRECT")).not.toBeInTheDocument();
});

it("«XHP-4@JST» in Артикул: split on leaving the cell or at once when pasted, the lookup asks for the bare article", async () => {
  const calls = mockApi();
  await openSupply();
  showMoreColumns();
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
  showMoreColumns();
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

it("pastes a legacy block with a header row: lines, places and the empty header fields", async () => {
  mockApi();
  await openSupply();
  showMoreColumns();
  const block = [
    "Контрагент\t№ УПД\tДата УПД\tНомер счета\tДата счета\tарт ПОСТАВЩИКА\tСЕРИЯ\tприход\tЕд. изм\tМесто",
    "ООО Рога\tУПД-5\t01.10.2026\tС-7\t02.10.2026\tA-1\t13\t1 500,5\tшт\t2B5",
    "\t\t\t\t\tA-2\t\t3\tм\t",
  ].join("\n");
  fireEvent.paste(cellOf("Артикул"), { clipboardData: { getData: () => block } });

  expect(cellOf("Артикул", 1)).toHaveValue("A-1");
  expect(cellOf("Партия поставщика", 1)).toHaveValue("13");
  expect(cellOf("Кол-во", 1)).toHaveValue("1500.5");
  expect(cellOf("Место", 1)).toHaveValue("2B5");
  expect(cellOf("Артикул", 2)).toHaveValue("A-2");
  expect(cellOf("Ед.", 2)).toHaveValue("м");
  expect(screen.getByLabelText("Поставщик")).toHaveValue("ООО Рога");
  expect(screen.getByLabelText("№ УПД *")).toHaveValue("УПД-5");
  expect(screen.getByLabelText("Дата УПД")).toHaveValue("2026-10-01");
  expect(screen.getByLabelText("№ счёта")).toHaveValue("С-7");
  expect(screen.getByLabelText("Дата счёта")).toHaveValue("2026-10-02");
  expect(screen.getByText(/Вставлено строк: 2, из таблицы заполнена шапка \(5\)/)).toBeInTheDocument();
});

it("a row is accepted by its own «Принять» in «Место» when it is complete; no label is printed until «Печать»", async () => {
  const calls = mockApi();
  await openSupply();
  fireEvent.change(screen.getByLabelText("Поставщик"), { target: { value: "ООО Ромашка" } });
  type("Артикул", "GHR-04V-S");
  type("Кол-во", "10");
  for (const [label, value] of [["Тип", "Соединитель"], ["Наименование", "Разъём"], ["Ед.", "шт"]]) type(label, value);
  fireEvent.change(screen.getByLabelText("№ УПД *"), { target: { value: "—" } });
  expect(screen.getByText("Укажите место")).toBeInTheDocument();
  expect(cellOf("Место")).toHaveAttribute("aria-invalid", "true");
  expect(rowAccept()).toBeDisabled();
  expect(rowPrint()).toBeDisabled(); // no ГРН yet
  type("Место", "1F4");
  expect(cellOf("Место")).not.toHaveAttribute("aria-invalid");
  type("Этикеток", "0");
  expect(screen.getByText("Этикеток — от 1 до 50")).toBeInTheDocument();
  type("Этикеток", "3");
  expect(rowAccept()).toBeEnabled();
  expect(bulkAccept()).toBeNull(); // one row: no bulk buttons
  expect(calls.some((call) => call.path.endsWith("/accept"))).toBe(false);
  fireEvent.click(rowAccept());

  expect(await screen.findByText("FRX.26.0000009", { selector: ".wr-grn" })).toBeInTheDocument();
  expect(screen.getByText("✓ принято")).toBeInTheDocument();
  expect(screen.getByText("этикетки не напечатаны — «Печать»")).toBeInTheDocument();
  const posts = calls.filter((call) => call.method === "POST").map((call) => call.path);
  expect(posts).toEqual(["/api/stock/receipts", "/api/stock/receipts/r1/accept"]); // no label job on accept
  expect(calls.find((call) => call.path === "/api/stock/receipts" && call.method === "POST")!.body).toEqual({
    warehouse: "ЦАР", supplier: "ООО Ромашка", supplier_inn: "", invoice_number: "", invoice_date: null, upd_number: "—", upd_date: null, prd_number: "", prd_date: null, purpose: "Склад",
  });
  expect(calls.find((call) => call.path.endsWith("/accept"))!.body).toMatchObject({
    article: "GHR-04V-S", quantity: "10", unit: "шт", purpose: "Склад", storage_location: "1F4", labels: 0, confirm_expected: false, grn_category: "PPM",
  });
  expect(rowPrint()).toBeEnabled();
  expect(rowPrint()).toHaveAttribute("title", "Напечатать 3 этикетки");
  expect(rowPrint()).toHaveClass("primary"); // on stock, labels not printed: the row's next step
  fireEvent.click(rowPrint()); // the first print is an ordinary job, no question
  await waitFor(() => expect(calls.find((call) => call.path.endsWith("/label"))?.body).toEqual({ copies: 3, idempotency_key: expect.stringMatching(/^[0-9a-f-]{36}$/), source: "delivery" }));
  expect(await screen.findByText(/^этикетки: 3, напечатано \d\d:\d\d$/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Принять ещё поставку" })).toBeInTheDocument();
  // a repeat asks in the ERP window naming the count, and goes as a new request
  expect(rowPrint()).toHaveTextContent("Ещё раз…");
  expect(rowPrint()).toHaveClass("secondary");
  fireEvent.click(rowPrint());
  const ask = await screen.findByRole("dialog", { name: "Напечатать ещё раз?" });
  expect(ask).toHaveTextContent(/Напечатать ещё 3 этикетки для ГРН FRX\.26\.0000009\?/);
  expect(calls.filter((call) => call.path.endsWith("/label"))).toHaveLength(1);
  fireEvent.click(within(ask).getByRole("button", { name: "Напечатать 3 этикетки" }));
  await waitFor(() => expect(calls.filter((call) => call.path.endsWith("/label"))).toHaveLength(2));
  const [first, second] = calls.filter((call) => call.path.endsWith("/label"));
  expect(second.body!.idempotency_key).not.toEqual(first.body!.idempotency_key);
  expect([first.body!.repeat, second.body!.repeat]).toEqual([undefined, true]); // journaled as a reprint
});

it("a print whose answer was lost is retried with the same key: the server answers its job, no second print", async () => {
  let attempt = 0;
  const calls = mockApi({
    "POST /api/stock/batches/40000000-0000-0000-0000-000000000001/label": () => {
      attempt += 1;
      if (attempt === 1) throw new TypeError("Failed to fetch");
      return undefined;
    },
  });
  await openSupply();
  type("Артикул", "GHR-04V-S"); type("Кол-во", "2");
  chooseCategories();
  fireEvent.click(rowAccept());
  await screen.findByText("✓ принято");
  fireEvent.click(rowPrint());
  expect(await screen.findByText(/«Печать» повторит тот же запрос/)).toBeInTheDocument();
  expect(rowPrint()).toHaveTextContent("Печать"); // not printed yet: no «Ещё раз…», no question
  fireEvent.click(rowPrint());
  await waitFor(() => expect(calls.filter((call) => call.path.endsWith("/label"))).toHaveLength(2));
  const [lost, retry] = calls.filter((call) => call.path.endsWith("/label"));
  expect(retry.body).toEqual(lost.body);
  expect(await screen.findByText(/^этикетки: 1, напечатано/)).toBeInTheDocument();
});
it("Enter in «Место» gives the same place to every following row without one; a row's own place stays", async () => {
  mockApi();
  await openSupply();
  for (const row of [1, 2, 3, 4]) type("Артикул", `ART-${row}`, row);
  type("Место", "1F6", 3);
  type("Место", "2b5", 1);
  fireEvent.keyDown(cellOf("Место", 1), { key: "Enter" });
  expect([1, 2, 3, 4].map((row) => cellOf("Место", row).value)).toEqual(["2b5", "2b5", "1F6", "2b5"]);
  expect(cellOf("Место", 5).value).toBe(""); // the blank row at the end stays blank
  await waitFor(() => expect(document.activeElement).toBe(cellOf("Место", 2)));
});

it("«Принять все N» accepts the ready rows one by one through one delivery and stops at the first refusal", async () => {
  let accepted = 0;
  const calls = mockApi({
    "POST /api/stock/receipts/r1/accept": (call) => {
      if (call.body?.article === "ART-2") return json({ detail: "«ART-2»: место 9Z9 не найдено в раскладке склада" }, 422);
      accepted += 1;
      return json({ lot: { ...lot, id: `lot-${accepted}`, grn: `PPM.26.00000${accepted}`, storage_location: String(call.body?.storage_location) }, label_job_id: null, label_error: "" });
    },
  });
  await openSupply();
  for (const row of [1, 2, 3]) { type("Артикул", `ART-${row}`, row); type("Кол-во", "1", row); type("Место", row === 2 ? "9Z9" : "1F4", row); }
  chooseCategories();
  expect(bulkAccept()).toHaveTextContent("Принять все 3");
  fireEvent.click(bulkAccept()!);

  expect(await screen.findByText("Принято: 1 позицию; строка 2 не принята — причина в строке, остальные ждут")).toBeInTheDocument();
  expect(screen.getByText("«ART-2»: место 9Z9 не найдено в раскладке склада")).toBeInTheDocument();
  expect(cellOf("Место", 2)).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByText("PPM.26.000001", { selector: ".wr-grn" })).toBeInTheDocument();
  const bodies = calls.filter((call) => call.path.endsWith("/accept")).map((call) => call.body!);
  expect(bodies.map((body) => body.article)).toEqual(["ART-1", "ART-2"]); // row 3 waits
  expect(calls.filter((call) => call.method === "POST" && call.path === "/api/stock/receipts")).toHaveLength(1);
  // row 3 by its own button joins the same delivery; the corrected row 2 goes with its operation id
  fireEvent.click(rowAccept(3));
  expect(await screen.findByText("PPM.26.000002", { selector: ".wr-grn" })).toBeInTheDocument();
  type("Место", "1F5", 2);
  fireEvent.click(rowAccept(2));
  await waitFor(() => expect(calls.filter((call) => call.path.endsWith("/accept"))).toHaveLength(4));
  expect(calls.filter((call) => call.path.endsWith("/accept")).at(-1)!.body).toMatchObject({ article: "ART-2", storage_location: "1F5", acceptance_id: bodies[1].acceptance_id });
  expect(calls.filter((call) => call.method === "POST" && call.path === "/api/stock/receipts")).toHaveLength(1);
});
it("a lost answer locks the row and its «Принять» resends it unchanged; «Принять все» stops there, the next row waits editable", async () => {
  let attempt = 0;
  const calls = mockApi({
    "POST /api/stock/receipts/r1/accept": () => { attempt += 1; if (attempt === 1) throw new TypeError("Failed to fetch"); return undefined; },
  });
  await openSupply();
  for (const row of [1, 2]) { type("Артикул", `ART-${row}`, row); type("Кол-во", "1", row); }
  chooseCategories();
  fireEvent.click(bulkAccept()!);
  expect(await screen.findByText(/^Ответ не дошёл — строка могла быть принята/)).toBeInTheDocument();
  expect(calls.filter((call) => call.path.endsWith("/accept"))).toHaveLength(1);
  // the first row may be on stock: locked as it went, no «Убрать»; the second was never sent and stays editable
  expect(cellOf("Место", 1)).toBeDisabled();
  expect(cellOf("Кол-во", 1)).toBeDisabled();
  expect(screen.queryByRole("button", { name: "Убрать строку 1" })).toBeNull();
  expect(cellOf("Место", 2)).toBeEnabled();
  expect(rowAccept(1)).toBeEnabled();
  expect(rowAccept(1)).toHaveAttribute("title", "Повторит запрос с теми же данными — второй партии не будет");
  fireEvent.click(rowAccept(1));
  await waitFor(() => expect(calls.filter((call) => call.path.endsWith("/accept"))).toHaveLength(2));
  const [lost, again] = calls.filter((call) => call.path.endsWith("/accept"));
  expect(again.body).toEqual(lost.body); // the same id and the same data: the server answers with the same lot
  expect(await screen.findByText("FRX.26.0000009", { selector: ".wr-grn" })).toBeInTheDocument();
});
it("a lost answer that did land with other data: the row shows that lot, it is never offered as a new line", async () => {
  let attempt = 0;
  const calls = mockApi({
    "POST /api/stock/receipts/r1/accept": () => {
      attempt += 1;
      if (attempt === 1) throw new TypeError("Failed to fetch");
      return json({ detail: "Повтор приёмки с тем же номером содержит другие данные" }, 409);
    },
  });
  await openSupply();
  type("Артикул", "ART-1"); type("Кол-во", "1");
  chooseCategories();
  acceptAll();
  await screen.findByText(/^Ответ не дошёл — /);
  const fetchMock = vi.mocked(globalThis.fetch);
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (input, init) => (String(input).includes("/acceptances/")
    ? json({ lot: { ...lot, grn: "PPM.26.000777", quantity: "1", storage_location: "1F4", inbound: "1" }, label_job_id: "j0", label_error: "" })
    : original(input, init)));
  acceptAll();
  expect(await screen.findByText("PPM.26.000777", { selector: ".wr-grn" })).toBeInTheDocument();
  expect(screen.getByText("Строка уже принята ранее с прежними данными: ГРН PPM.26.000777")).toBeInTheDocument();
  expect(calls.filter((call) => call.path.endsWith("/accept"))).toHaveLength(2);
  expect(screen.getByRole("button", { name: "Принять ещё поставку" })).toBeInTheDocument(); // nothing left to send
});

it("a lost answer and the acceptance not found after a 409: the row says to check the stock, nothing is resent blindly", async () => {
  let attempt = 0;
  mockApi({
    "POST /api/stock/receipts/r1/accept": () => {
      attempt += 1;
      if (attempt === 1) throw new TypeError("Failed to fetch");
      return json({ detail: "Повтор приёмки с тем же номером содержит другие данные" }, 409);
    },
  });
  await openSupply();
  type("Артикул", "ART-1"); type("Кол-во", "1");
  chooseCategories();
  acceptAll();
  await screen.findByText(/^Ответ не дошёл — /);
  const fetchMock = vi.mocked(globalThis.fetch);
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (input, init) => (String(input).includes("/acceptances/")
    ? json({ detail: "Строка этой поставки с таким номером операции не принята" }, 404) : original(input, init)));
  acceptAll();
  expect(await screen.findByText(/Строка могла быть принята ранее — проверьте склад по артикулу/)).toBeInTheDocument();
  expect(cellOf("Кол-во")).toBeDisabled();
  expect(screen.queryByRole("button", { name: "Принять строку 1" })).toBeNull(); // never resent blindly
});

it("while sending, «Принять в Приёмке» and a place pick wait; answers go to their rows by operation id", async () => {
  let release: (value: Response) => void = () => undefined;
  const calls = mockApi({
    "POST /api/stock/receipts/scan": () => json({ id: "s", status: "done", error: "", recognising: false, scan_file: "s.pdf", result: {
      scan_file: "s.pdf", note: "", recognised: { supplier: "ООО", inn: "", upd_number: "1", upd_date: "", invoice_number: "", invoice_date: "" },
      lines: [{ article: "A-1", name: "Разъём", quantity: "1", unit: "шт" }],
    } }),
    "POST /api/receiving/upd/proposal": () => json({ supplier: "ООО", warehouse: "ЦАР", other_warehouses: [], invoice_numbers: [], matched: 1, orders: ["З-1"],
      unmatched: [], lines: [{ line: { id: "l1" }, ticked: true, document_quantity: "1", confidence: "article", by_invoice: false, rows: [{ index: 0, quantity: "1" }], warnings: [] }],
      rows: [{ index: 0, article: "A-1", name: "Разъём", upd_name: "Разъём", quantity: "1", unit: "шт", invoice_quantity: "", invoice_unit: "", lines: ["l1"], confidence: "article" }] }),
    "GET /api/stock/article-info": () => json({ info: null, places: ["2A3"], expected: null }),
    "POST /api/stock/receipts/r1/accept": () => undefined,
  });
  const fetchMock = vi.mocked(globalThis.fetch);
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (input, init) => (String(input).endsWith("/accept")
    ? (calls.push({ path: String(input), method: "POST", body: JSON.parse(String(init?.body)) }), new Promise<Response>((resolve) => { release = resolve; }))
    : original(input, init)));
  await openSupply();
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: [new File(["x"], "upd.pdf", { type: "application/pdf" })] } });
  const inReceiving = await screen.findByRole("button", { name: "Принять в Приёмке" });
  chooseCategories();
  fireEvent.focus(cellOf("Место"));
  const pickPlace = await screen.findByRole("button", { name: "2A3" });
  acceptAll();
  await waitFor(() => expect(calls.some((call) => call.path.endsWith("/accept"))).toBe(true));
  expect(inReceiving).toBeDisabled();
  expect(pickPlace).toBeDisabled();
  const sent = calls.find((call) => call.path.endsWith("/accept"))!.body!;
  release(json({ lot: { ...lot, grn: "PPM.26.000101" }, label_job_id: "j", label_error: "" }));
  expect(await screen.findByText("PPM.26.000101", { selector: ".wr-grn" })).toBeInTheDocument();
  expect(sent.acceptance_id).toEqual(expect.stringMatching(/^[0-9a-f-]{36}$/));
  expect(inReceiving).toBeEnabled();
});

it("a place outside the rack layout is said while typing; a server refusal about a place marks «Место»", async () => {
  mockApi({ "GET /api/stock/rack-layout": () => json({ layout: { racks: 5, shelves: 6, perRack: { "2": 3 } } }) });
  await openSupply();
  type("Артикул", "A-1"); type("Кол-во", "1");
  chooseCategories();
  await waitFor(() => expect(acceptButton()).toBeEnabled());
  type("Место", "99Z9");
  expect(await screen.findByText("Места 99Z9 нет в раскладке склада")).toBeInTheDocument();
  expect(cellOf("Место")).toHaveAttribute("aria-invalid", "true");
  type("Место", "2D1"); // rack 2 has three shelves A..C
  expect(screen.getByText("Места 2D1 нет в раскладке склада")).toBeInTheDocument();
  type("Место", "на полу");
  expect(screen.getByText("Место — вида 1F4, 17C120 или 12C7B")).toBeInTheDocument();
  type("Место", "2с1"); // a Cyrillic «с» reads as the Latin C
  expect(acceptButton()).toBeEnabled();
});

it("«Ед.» is a pick from the units table: a known spelling becomes its one form, an unknown one is a cell error", async () => {
  const calls = mockApi();
  await openSupply();
  type("Артикул", "A-1"); type("Кол-во", "1");
  chooseCategories();
  type("Ед.", "штт");
  expect(screen.getByText("Незнакомая единица «штт»: выберите из списка")).toBeInTheDocument();
  expect(cellOf("Ед.")).toHaveAttribute("aria-invalid", "true");
  type("Ед.", "Метров");
  fireEvent.blur(cellOf("Ед."));
  expect(cellOf("Ед.")).toHaveValue("м");
  fireEvent.paste(cellOf("Артикул", 2), { clipboardData: { getData: () => "Артикул\tКол-во\tЕд.\nB-2\t3\tШт." } });
  expect(cellOf("Ед.", 2)).toHaveValue("шт");
  type("Ед.", "Упак.", 1);
  chooseCategories();
  acceptAll();
  await waitFor(() => expect(calls.filter((call) => call.path.endsWith("/accept"))).toHaveLength(2));
  expect(calls.filter((call) => call.path.endsWith("/accept")).map((call) => call.body!.unit)).toEqual(["уп", "шт"]);
});

it("«Проверить правило» with no rule found is a remark: the row stays ready", async () => {
  mockApi({
    "POST /api/stock/receipts/scan": () => json({ id: "scan", status: "done", result: {
      scan_file: "/api/stock/receipts/files/file", note: "", recognised: { supplier: "Поставщик", inn: "7707083893" },
      lines: [{ article: "RAW", name: "Контакт", quantity: "2", unit: "шт", file_id: "file", source_line_key: "line:1",
        original: { article: "RAW", name: "Контакт", quantity: "2", unit: "шт", invoice_quantity: "2", invoice_unit: "шт" } }],
    } }),
    "POST /api/stock/receipts/learning-preview": () => json({ learning: null }),
  });
  await openSupply();
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: [new File(["x"], "upd.pdf", { type: "application/pdf" })] } });
  await screen.findByRole("button", { name: "Проверить правило" });
  chooseCategories(); // a header edit after the click would drop the late answer: complete the row first
  fireEvent.click(screen.getByRole("button", { name: "Проверить правило" }));
  expect(await screen.findByText("правило не найдено")).toBeInTheDocument();
  // the rule controls sit in the row's «Проверка» cell — no sub-row under the article
  const cell = screen.getByText("правило не найдено").closest("td")!;
  expect(cell).toHaveClass("wr-col-status");
  expect(within(cell).getByText(/По УПД: 2/)).toBeInTheDocument();
  expect(within(cell).getByLabelText("Запомнить для этого поставщика, строка 1")).toBeInTheDocument();
  expect(document.querySelector(".wr-sub-row")).toBeNull();
  expect(rowAccept()).toBeEnabled();
});

it("the УПД header is fixed once a row is on stock; the second row joins the same delivery", async () => {
  const calls = mockApi();
  await openSupply();
  for (const row of [1, 2]) {
    type("Артикул", `ART-${row}`, row);
    type("Кол-во", "1", row);
  }
  chooseCategories();
  expect(screen.getByLabelText("№ счёта")).toBeEnabled();
  fireEvent.click(rowAccept(1));
  await screen.findByText("✓ принято");
  for (const label of ["Поставщик", "№ УПД *", "Дата УПД", "№ счёта", "ИНН поставщика"]) expect(screen.getByLabelText(label)).toBeDisabled();
  expect(screen.getByRole("button", { name: "Файл…" })).toBeDisabled();
  expect(screen.getByText(/шапка закреплена/)).toBeInTheDocument();
  expect(screen.getByLabelText("Категория ГРН для всех строк")).toBeEnabled(); // the rows' default is not the header
  fireEvent.click(rowAccept(2));
  await waitFor(() => expect(calls.filter((call) => call.path.endsWith("/accept"))).toHaveLength(2));
  expect(calls.filter((call) => call.method === "POST" && call.path === "/api/stock/receipts")).toHaveLength(1);
  expect(calls.some((call) => call.method === "PUT")).toBe(false);
  expect(new Set(calls.filter((call) => call.path.endsWith("/accept")).map((call) => call.path))).toEqual(new Set(["/api/stock/receipts/r1/accept"]));
});
it("a 409 «ожидается в Приёмке»: the row says why and goes with the next «Принять» only after «Принять здесь»", async () => {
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
  chooseCategories();
  expect(await screen.findByText("ожидается в Приёмке: заказ № 17")).toBeInTheDocument();
  fireEvent.focus(cellOf("Место"));
  expect(screen.getByText(/уже лежит:/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "2A3" }));
  expect(cellOf("Место")).toHaveValue("2A3");
  acceptAll();

  expect(await screen.findByText("Позиция ожидается в Приёмке: заказ 17. Принять здесь всё равно?")).toBeInTheDocument();
  expect(screen.queryByText("FRX.26.0000009", { selector: ".wr-grn" })).toBeNull();
  expect(rowAccept()).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Принять здесь" }));
  acceptAll();

  expect(await screen.findByText("FRX.26.0000009", { selector: ".wr-grn" })).toBeInTheDocument();
  expect(screen.getByText("Принтер не отвечает")).toBeInTheDocument();
  expect(attempts).toBe(2);
  expect(calls.filter((call) => call.path.endsWith("/accept")).map((call) => call.body?.confirm_expected)).toEqual([false, true]);
});

it("marks a busy place without blocking it, and prints the label once more on request", async () => {
  const calls = mockApi({
    "POST /api/stock/batches/40000000-0000-0000-0000-000000000001/label": () => json({ status: "queued", reason: "", file: "j", copies: 1, job_id: "j" }),
  });
  await openSupply();
  type("Артикул", "GHR-04V-S");
  type("Кол-во", "2");
  chooseCategories();
  fireEvent.focus(cellOf("Место"));
  type("Место", "12C4");
  await waitFor(() => expect(cellOf("Место")).toHaveClass("place-busy"));
  expect(screen.getByText(/Здесь уже лежит другая позиция/)).toBeInTheDocument();
  acceptAll();

  await screen.findByText("✓ принято");
  fireEvent.click(rowPrint());
  await waitFor(() => expect(calls.some((call) => call.path.endsWith("/label"))).toBe(true));
});

it("resumes a recent supply: its accepted lots come back as read-only rows", async () => {
  mockApi({
    "GET /api/stock/receipts": () => json({ receipts: [{ ...receipt, supplier: "ООО Ромашка", upd_number: "5", lots_count: 1 }] }),
    "GET /api/stock/receipts/r1": () => json({ receipt: { ...receipt, supplier: "ООО Ромашка", upd_number: "5", lots_count: 1 }, lots: [lot] }),
  });
  await openSupply();
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить поставку/ }));
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить: / }));

  expect(await screen.findByText("FRX.26.0000009", { selector: ".wr-grn" })).toBeInTheDocument();
  expect(screen.getByText("1F4")).toBeInTheDocument();
  expect(screen.getByLabelText("Поставщик")).toHaveValue("ООО Ромашка");
  expect(screen.getByLabelText("№ УПД *")).toHaveValue("5");
});

it("the opened delivery has its own «Закрыть поставку…»: the same confirmation, then the window starts a new delivery", async () => {
  const calls = mockApi({
    "GET /api/stock/receipts": () => json({ receipts: [{ ...receipt, supplier: "ООО Ромашка", upd_number: "5", lots_count: 1 }] }),
    "GET /api/stock/receipts/r1": () => json({ receipt: { ...receipt, supplier: "ООО Ромашка", upd_number: "5", lots_count: 1 }, lots: [lot] }),
    "GET /api/stock/receipts/r1/unaccepted": () => json({ lines: 2, accepted: 1, missing: ["CON-2"] }),
    "POST /api/stock/receipts/r1/close": () => json({ id: "r1", closed: true }),
  });
  await openSupply();
  expect(screen.queryByRole("button", { name: "Закрыть поставку…" })).not.toBeInTheDocument(); // no delivery opened yet
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить поставку/ }));
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить: / }));
  await screen.findByText("FRX.26.0000009", { selector: ".wr-grn" });
  fireEvent.click(await screen.findByRole("button", { name: "Закрыть поставку…" }));
  expect(await screen.findByText("Из 2 строк скана принято 1; не принята: CON-2.")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Причина закрытия"), { target: { value: "Скан посчитан неверно" } });
  fireEvent.click(screen.getByRole("button", { name: "Закрыть поставку" }));
  await waitFor(() => expect(calls.find((call) => call.path.endsWith("/r1/close"))?.body).toEqual({ reason: "Скан посчитан неверно" }));
  await waitFor(() => expect(screen.getByLabelText("№ УПД *")).toHaveValue(""));
});

it("closing the shown delivery names the typed rows that are dropped", async () => {
  const finished = false;
  mockApi({
    "GET /api/stock/receipts": () => json({ receipts: [{ ...receipt, supplier: "ООО Ромашка", upd_number: "5", lots_count: 1 }] }),
    "GET /api/stock/receipts/r1": () => json({ receipt: { ...receipt, supplier: "ООО Ромашка", upd_number: "5", lots_count: 1 }, lots: [lot] }),
    "GET /api/stock/receipts/r1/unaccepted": () => json({ lines: 2, accepted: finished ? 2 : 1, missing: finished ? [] : ["CON-2"], finished }),
  });
  await openSupply();
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить поставку/ }));
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить: / }));
  await screen.findByText("FRX.26.0000009", { selector: ".wr-grn" });
  type("Артикул", "A", 2); type("Кол-во", "1", 2);
  fireEvent.click(await screen.findByRole("button", { name: "Закрыть поставку…" }));
  expect(await screen.findByText("В окне 1 непринятая строка — она будет сброшена.")).toBeInTheDocument();
  const ask = screen.getByRole("dialog", { name: "Закрыть поставку" });
  // the danger button is on the left, the way back on the right
  const buttons = within(ask).getAllByRole("button").map((button) => button.textContent);
  expect(buttons.indexOf("Закрыть поставку")).toBeLessThan(buttons.indexOf("Вернуться"));
  fireEvent.click(within(ask).getByRole("button", { name: "Вернуться" }));
});

it("a delivery the server says is finished has no «Закрыть поставку…»", async () => {
  mockApi({
    "GET /api/stock/receipts": () => json({ receipts: [{ ...receipt, supplier: "ООО Ромашка", upd_number: "5", lots_count: 1 }] }),
    "GET /api/stock/receipts/r1": () => json({ receipt: { ...receipt, supplier: "ООО Ромашка", upd_number: "5", lots_count: 1 }, lots: [lot] }),
    "GET /api/stock/receipts/r1/unaccepted": () => json({ lines: 1, accepted: 1, missing: [], finished: true }),
  });
  await openSupply();
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить поставку/ }));
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить: / }));
  await screen.findByText("FRX.26.0000009", { selector: ".wr-grn" });
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(screen.queryByRole("button", { name: "Закрыть поставку…" })).not.toBeInTheDocument();
});

it("the list of deliveries to continue closes on Esc", async () => {
  mockApi({ "GET /api/stock/receipts": () => json({ receipts: [{ ...receipt, id: "r1", supplier: "Открытая", upd_number: "5", continuable: true }] }) });
  await openSupply();
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить поставку/ }));
  expect(await screen.findByRole("list", { name: "Незаконченные поставки" })).toBeInTheDocument();
  fireEvent.keyDown(document.body, { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("list", { name: "Незаконченные поставки" })).not.toBeInTheDocument());
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить поставку/ }));
  fireEvent.mouseDown(document.body);
  await waitFor(() => expect(screen.queryByRole("list", { name: "Незаконченные поставки" })).not.toBeInTheDocument());
});

it("a row equal to a lot of the CLOSED delivery of the same УПД asks first and «Принять все» stops there", async () => {
  const calls = mockApi({
    "GET /api/stock/receipts": () => json({ receipts: [{ ...receipt, id: "r2", supplier: "ООО Ромашка", upd_number: "—", lots_count: 0 }] }),
    "GET /api/stock/receipts/r2": () => json({ receipt: { ...receipt, id: "r2", supplier: "ООО Ромашка", upd_number: "—", lots_count: 0 }, lots: [],
      earlier: [{ ...lot, article: "XHP-4", inbound: "50.000", unit: "шт", grn: "PPM.26.000050", delivery_closed_at: "2026-11-30T10:00:00+01:00" }] }),
    "POST /api/stock/receipts/r2/accept": (call) => json({ lot: { ...lot, id: `l-${call.body?.article}`, grn: `PPM.26.0${call.body?.article}`,
      storage_location: String(call.body?.storage_location) }, label_job_id: null, label_error: "" }),
  });
  await openSupply();
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить поставку/ }));
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить: / }));
  await screen.findByText(/Поставка продолжена/);
  type("Артикул", "xhp-4", 1); type("Кол-во", "50", 1);
  type("Артикул", "C", 2); type("Кол-во", "1", 2);
  chooseCategories();
  expect(await screen.findByText("уже принято в закрытой поставке от 30.11: ГРН PPM.26.000050")).toBeInTheDocument();
  fireEvent.click(bulkAccept()!);
  expect(await screen.findByText(/повторяет принятую в закрытой поставке от 30\.11 \(ГРН PPM\.26\.000050\)/)).toBeInTheDocument();
  expect(calls.filter((call) => call.path.endsWith("/accept"))).toHaveLength(0);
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
  showMoreColumns();
  expect(cellOf("Производитель")).toHaveValue("JST");
  expect(cellOf("Наименование")).toHaveAttribute("title", `По УПД: ${printed}`);
  expect(cellOf("Наименование", 2)).toHaveValue("Хомут 2,5×100"); // nothing in the catalog: the model's name stays
  expect(screen.getByLabelText("№ ПРД")).toHaveValue("916, 917");
  expect(screen.getByLabelText("Дата ПРД")).toHaveValue("2026-10-19");
  expect(screen.getByLabelText("№ счёта")).toHaveValue("45");

  chooseCategories();

  acceptAll();
  await waitFor(() => expect(screen.getAllByText("✓ принято")).toHaveLength(2));
  expect(calls.find((call) => call.method === "POST" && call.path === "/api/stock/receipts")!.body).toMatchObject({
    invoice_number: "45", prd_number: "916, 917", prd_date: "2026-10-19", scan_file: "scan-3.pdf",
  });
  expect(calls.find((call) => call.path.endsWith("/accept") && call.body?.article === "SXH-001T-P0.6")!.body).toMatchObject({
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

it("starts with one blank row, adds the next when the article is typed, and offers «Убрать» only on filled rows", async () => {
  mockApi();
  await openSupply();
  expect(screen.getAllByLabelText(/^Артикул, строка/)).toHaveLength(1);
  expect(screen.queryByRole("button", { name: "Убрать строку 1" })).toBeNull();
  type("Артикул", "GHR-04V-S");
  expect(screen.getAllByLabelText(/^Артикул, строка/)).toHaveLength(2);
  expect(screen.getByRole("button", { name: "Убрать строку 1" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Убрать строку 2" })).toBeNull();
  expect(rowAccept(1)).toBeDisabled(); // the row's own «Принять» waits for a complete row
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

it("OLD · старые остатки (без документов): offered for all rows and per row, sent as OLD without a УПД", async () => {
  const calls = mockApi();
  await openSupply();
  const all = screen.getByLabelText("Категория ГРН для всех строк") as HTMLSelectElement;
  expect([...all.options].map((option) => option.textContent)).toContain("OLD · старые остатки (без документов)");
  fireEvent.change(all, { target: { value: "OLD" } });
  type("Артикул", "OLD-1");
  type("Кол-во", "3");
  chooseCategories();
  showMoreColumns();
  const row = screen.getByLabelText("Категория ГРН, строка 1") as HTMLSelectElement;
  expect([...row.options].map((option) => option.value)).toContain("OLD");
  acceptAll();
  await waitFor(() => expect(calls.some((call) => call.path.endsWith("/accept"))).toBe(true));
  expect(calls.find((call) => call.path.endsWith("/accept"))!.body).toMatchObject({ article: "OLD-1", grn_category: "OLD" });
});

it("OLD for all rows: № УПД has no star, the document fields wait with a hint; mixed rows and switching back keep what was typed", async () => {
  mockApi();
  await openSupply();
  const upd = () => screen.getByLabelText(/^№ УПД/) as HTMLInputElement;
  const all = screen.getByLabelText("Категория ГРН для всех строк") as HTMLSelectElement;
  expect(upd().closest("label")!.textContent).toContain("*");
  fireEvent.change(upd(), { target: { value: "УПД-77" } });

  fireEvent.change(all, { target: { value: "OLD" } });
  expect(upd().closest("label")!.textContent).not.toContain("*");
  expect(upd()).toBeDisabled();
  expect(screen.getByLabelText("Дата УПД")).toBeDisabled();
  expect(screen.getByRole("button", { name: "Файл…" })).toBeDisabled();
  expect(screen.getByText("у старых остатков документов нет")).toBeInTheDocument();

  fireEvent.change(all, { target: { value: "PPM" } });
  expect(upd()).toBeEnabled();
  expect(upd().value).toBe("УПД-77");  // введённое не потеряно
  expect(upd().closest("label")!.textContent).toContain("*");

  // одна строка со своей категорией (не OLD) — поля документов как раньше
  fireEvent.change(all, { target: { value: "OLD" } });
  type("Артикул", "X-1");
  type("Кол-во", "1");
  showMoreColumns();
  fireEvent.change(screen.getByLabelText("Категория ГРН, строка 1"), { target: { value: "PPM" } });
  expect(upd()).toBeEnabled();
});

it("OLD for all rows: the delivery is saved WITHOUT УПД, invoice and scan; the form keeps them for a switch back", async () => {
  const calls = mockApi({ "POST /api/stock/receipts/scan": () => json(job("s1", answer("s.pdf"))) });
  await openSupply();
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: [new File(["x"], "a.pdf", { type: "application/pdf" })] } });
  expect(await screen.findByText(/Скан: /)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText(/^№ УПД/), { target: { value: "УПД-77" } });
  fireEvent.change(screen.getByLabelText("№ счёта"), { target: { value: "СЧ-1" } });

  const all = screen.getByLabelText("Категория ГРН для всех строк") as HTMLSelectElement;
  fireEvent.change(all, { target: { value: "OLD" } });
  expect(screen.getByLabelText("№ счёта")).toBeDisabled();
  expect(screen.getByLabelText("№ ПРД")).toBeDisabled();
  expect(screen.getByText(/старые остатки, без документов/)).toBeInTheDocument();
  type("Артикул", "OLD-1");
  type("Кол-во", "3");
  chooseCategories();
  acceptAll();
  await waitFor(() => expect(calls.some((call) => call.path.endsWith("/accept"))).toBe(true));
  const created = calls.find((call) => call.path === "/api/stock/receipts" && call.method === "POST")!.body!;
  expect(created).toMatchObject({ upd_number: "", upd_date: null, invoice_number: "", invoice_date: null, prd_number: "", prd_date: null });
  expect(created).not.toHaveProperty("scan_file");
  expect(calls.some((call) => call.method === "PUT")).toBe(false);

  fireEvent.change(all, { target: { value: "PPM" } });
  expect(screen.getByLabelText(/^№ УПД/)).toHaveValue("УПД-77");
  expect(screen.getByLabelText("№ счёта")).toHaveValue("СЧ-1");
  expect(screen.getByText(/Скан: /)).toBeInTheDocument();
});

it("OLD on an existing delivery without documents: the header update carries no typed document fields", async () => {
  const saved = { ...receipt, supplier: "ООО Ромашка", upd_number: "—", lots_count: 0 };
  const calls = mockApi({
    "GET /api/stock/receipts": () => json({ receipts: [saved] }),
    "GET /api/stock/receipts/r1": () => json({ receipt: saved, lots: [] }),
  });
  await openSupply();
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить поставку/ }));
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить: / }));
  await waitFor(() => expect(screen.getByLabelText("Поставщик")).toHaveValue("ООО Ромашка"));
  fireEvent.change(screen.getByLabelText("№ счёта"), { target: { value: "СЧ-9" } });
  fireEvent.change(screen.getByLabelText("Категория ГРН для всех строк"), { target: { value: "OLD" } });
  type("Артикул", "OLD-2");
  type("Кол-во", "2");
  chooseCategories();
  acceptAll();
  await waitFor(() => expect(calls.some((call) => call.path.endsWith("/accept"))).toBe(true));
  const puts = calls.filter((call) => call.method === "PUT");
  puts.forEach((put) => expect(put.body).toMatchObject({ upd_number: "—", invoice_number: "" }));
  expect(screen.getByLabelText("№ счёта")).toHaveValue("СЧ-9");
});

it("OLD in a delivery that already holds a УПД stays refused: the hint says to make a separate delivery", async () => {
  mockApi({
    "GET /api/stock/receipts": () => json({ receipts: [{ ...receipt, supplier: "ООО Ромашка", upd_number: "5", lots_count: 1 }] }),
    "GET /api/stock/receipts/r1": () => json({ receipt: { ...receipt, supplier: "ООО Ромашка", upd_number: "5", lots_count: 1 }, lots: [lot] }),
  });
  await openSupply();
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить поставку/ }));
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить: / }));
  await screen.findByText("FRX.26.0000009", { selector: ".wr-grn" });
  fireEvent.change(screen.getByLabelText("Категория ГРН для всех строк"), { target: { value: "OLD" } });
  expect(screen.getByText("в этой поставке есть УПД № 5 — старые остатки внесите отдельной поставкой")).toBeInTheDocument();
  expect(screen.getByLabelText("№ УПД *")).toHaveValue("5");
});

/** What a row needs besides the article and quantity: «Тип», «Наименование», «Ед.», «Место» and the delivery's
 *  № УПД («—» when a test has no УПД). Only empty fields are filled; the ГРН category is the delivery's (PPM). */
function chooseCategories() {
  for (const [label, value] of [["Тип", "Соединитель"], ["Наименование", "Разъём"], ["Ед.", "шт"], ["Место", "1F4"]]) {
    screen.queryAllByLabelText(new RegExp(`^${label}, строка [0-9]+$`)).forEach((cell) => {
      const row = Number(cell.getAttribute("aria-label")!.split(" ").pop());
      const article = screen.getByLabelText(`Артикул, строка ${row}`) as HTMLInputElement;
      if (article.value && !(cell as HTMLInputElement).value) fireEvent.change(cell, { target: { value } });
    });
  }
  const upd = screen.getByLabelText(/^№ УПД/) as HTMLInputElement;
  if (!upd.value && !upd.disabled) fireEvent.change(upd, { target: { value: "—" } });
}

it("says what a row lacks while it is typed; the delivery's № УПД is asked once, under its field", async () => {
  mockApi({ "GET /api/stock/item-types": () => json({ types: ["Соединитель"], counts: {}, choices: ["Соединитель", "Кабель"] }) });
  await openSupply();
  type("Артикул", "Разъём SMA");
  type("Кол-во", "2");
  expect(await screen.findByText("Укажите тип, наименование, единицу и место")).toBeInTheDocument();
  expect([cellOf("Тип"), cellOf("Наименование"), cellOf("Ед."), cellOf("Место"), cellOf("Кол-во")].map((cell) => cell.getAttribute("aria-invalid"))).toEqual(["true", "true", "true", "true", null]);
  expect(screen.getByText("Укажите № УПД поставки или «—», если УПД нет")).toBeInTheDocument();
  expect(screen.getByLabelText("№ УПД *")).toHaveAttribute("aria-invalid", "true");
  fireEvent.change(screen.getByLabelText("№ УПД *"), { target: { value: "—" } });
  expect(screen.getByLabelText("№ УПД *")).not.toHaveAttribute("aria-invalid");
  expect(screen.queryByText("Укажите № УПД поставки или «—», если УПД нет")).not.toBeInTheDocument();
  type("Тип", "Разьемчик");
  type("Наименование", "Разъём SMA");
  type("Ед.", "шт");
  type("Место", "1F4");
  expect(await screen.findByText("Тип «Разьемчик» не из списка: выберите тип из списка")).toBeInTheDocument();
  expect(cellOf("Тип")).toHaveAttribute("aria-invalid", "true");
  type("Тип", "кабель");
  fireEvent.blur(cellOf("Тип"));
  expect(cellOf("Тип")).toHaveValue("Кабель");
  type("Кол-во", "2,5");
  expect(screen.getByText("2,5 шт — штуки только целые: проверьте кол-во или единицу")).toBeInTheDocument();
  type("Кол-во", "2");
  expect(screen.getByText("артикул похож на наименование")).toBeInTheDocument(); // a warning, the row is ready
  expect(rowAccept()).toBeEnabled();
});

it("a PPM row with a real № УПД waits for the scan; a row of its own category does not", async () => {
  mockApi();
  await openSupply();
  type("Артикул", "A-1");
  type("Кол-во", "1");
  chooseCategories();
  fireEvent.change(screen.getByLabelText("№ УПД *"), { target: { value: "УПД-7" } });
  expect(screen.getByText("Приложите скан или файл УПД поставки")).toBeInTheDocument();
  expect(acceptButton()).toBeDisabled();
  expect(screen.getByText(/ждут скан УПД/)).toBeInTheDocument();
  showMoreColumns();
  fireEvent.change(screen.getByLabelText("Категория ГРН, строка 1"), { target: { value: "PAM" } });
  expect(screen.getByText("Укажите назначение или оборудование")).toBeInTheDocument();
  fireEvent.change(screen.getAllByLabelText("Назначение")[1], { target: { value: "Ремонт" } });
  expect(rowAccept()).toBeEnabled();
});

it("× with typed rows asks before closing; nothing typed — closes at once", async () => {
  mockApi();
  await openSupply();
  type("Артикул", "A-1");
  fireEvent.click(screen.getByRole("button", { name: "Закрыть" }));
  const ask = await screen.findByRole("dialog", { name: "Закрыть поставку?" });
  expect(within(ask).getByText("Не принято строк: 1. Они не сохранятся.")).toBeInTheDocument();
  fireEvent.click(within(ask).getByRole("button", { name: "Вернуться" }));
  expect(screen.getByRole("dialog", { name: "Поставка" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Закрыть поставку?" })).getByRole("button", { name: "Закрыть без приёмки" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Поставка" })).toBeNull());
});

/** One row sent, its answer lost (the lot may be on stock). */
async function lostRow(handlers: Record<string, (call: Call) => Response | undefined> = {}) {
  let attempt = 0;
  const calls = mockApi({
    "POST /api/stock/receipts/r1/accept": () => { attempt += 1; if (attempt === 1) throw new TypeError("Failed to fetch"); return undefined; },
    ...handlers,
  });
  await openSupply();
  type("Артикул", "ART-1"); type("Кол-во", "1");
  chooseCategories();
  acceptAll();
  await screen.findByText(/^Ответ не дошёл — /);
  return calls;
}

it("closing with a row of unknown outcome asks the server first and names what is still unknown", async () => {
  const calls = await lostRow();
  await waitFor(() => expect(window.sessionStorage.getItem("erp.receipt.unresolved.r1") ?? "").toContain("ART-1"));
  const unload = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(unload);
  expect(unload.defaultPrevented).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Закрыть" }));
  const ask = await screen.findByRole("dialog", { name: "Закрыть поставку?" });
  expect(calls.some((call) => call.path.includes("/acceptances/"))).toBe(true);
  expect(within(ask).getByText("По 1 строке исход неизвестен — партия могла быть принята. Проверьте склад по артикулу: ART-1.")).toBeInTheDocument();
  expect(within(ask).queryByText(/не сохранятся/)).toBeNull();
  fireEvent.click(within(ask).getByRole("button", { name: "Вернуться" }));
  fireEvent.click(screen.getByRole("button", { name: "Закрыть" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Закрыть поставку?" })).getByRole("button", { name: "Закрыть всё равно" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Поставка" })).toBeNull());
  expect(window.sessionStorage.getItem("erp.receipt.unresolved.r1")).toContain("ART-1"); // kept until resolved
});

it("closing finds the lot of a row whose answer was lost: the row is shown accepted, the next × closes", async () => {
  await lostRow({ "GET acceptance": () => json({ lot: { ...lot, grn: "PPM.26.000555" }, label_job_id: "j", label_error: "" }) });
  fireEvent.click(screen.getByRole("button", { name: "Закрыть" }));
  expect(await screen.findByText("PPM.26.000555", { selector: ".wr-grn" })).toBeInTheDocument();
  expect(screen.getByText("Ответ нашёлся: строк принято — 1")).toBeInTheDocument();
  expect(screen.queryByRole("dialog", { name: "Закрыть поставку?" })).toBeNull();
  await waitFor(() => expect(window.sessionStorage.getItem("erp.receipt.unresolved.r1")).toBeNull());
  fireEvent.click(screen.getByRole("button", { name: "Закрыть" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Поставка" })).toBeNull());
});

it("re-opened after a close (or F5), the window continues that delivery and brings the row back locked, resent as it went", async () => {
  const calls = await lostRow({
    "GET /api/stock/receipts/r1": () => json({ receipt: { ...receipt, upd_number: "—" }, lots: [] }),
  });
  const first = calls.find((call) => call.path.endsWith("/accept"))!.body;
  fireEvent.click(screen.getByRole("button", { name: "Закрыть" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Закрыть поставку?" })).getByRole("button", { name: "Закрыть всё равно" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Поставка" })).toBeNull());
  fireEvent.click(screen.getByRole("button", { name: "+ Внести позиции" }));
  expect(await screen.findByText(/^Ответ не дошёл — /)).toBeInTheDocument();
  expect(cellOf("Артикул")).toHaveValue("ART-1");
  expect(cellOf("Кол-во")).toBeDisabled();
  await waitFor(() => expect(calls.filter((call) => call.path.includes("/acceptances/")).length).toBeGreaterThan(0));
  acceptAll();
  await waitFor(() => expect(calls.filter((call) => call.path.endsWith("/accept"))).toHaveLength(2));
  expect(calls.filter((call) => call.path.endsWith("/accept"))[1].body).toEqual(first);
  expect(await screen.findByText("FRX.26.0000009", { selector: ".wr-grn" })).toBeInTheDocument();
});

it("a stuck row has no «×»: «Проверить ещё раз» asks the server, «Снять строку» needs a confirmation naming the article", async () => {
  await lostRow({
    "POST /api/stock/receipts/r1/accept": (() => { let attempt = 0; return () => { attempt += 1; if (attempt === 1) throw new TypeError("Failed to fetch"); return json({ detail: "Повтор приёмки с тем же номером содержит другие данные" }, 409); }; })(),
  });
  acceptAll();
  expect(await screen.findByText(/Строка могла быть принята ранее — проверьте склад по артикулу/)).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Убрать строку 1" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Проверить ещё раз" }));
  expect(await screen.findByText("«ART-1»: партии с этим номером операции на складе нет — проверьте склад по артикулу")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Снять строку — я проверил склад" }));
  const ask = await screen.findByRole("dialog", { name: "Снять строку?" });
  expect(ask).toHaveTextContent("Строка «ART-1» могла быть принята на склад. Снимите её, только если проверили склад по артикулу «ART-1» и этой партии там нет.");
  fireEvent.click(within(ask).getByRole("button", { name: "Снять строку" }));
  await waitFor(() => expect(screen.queryByText(/Строка могла быть принята ранее/)).toBeNull());
  expect(cellOf("Артикул")).toHaveValue("");
  await waitFor(() => expect(window.sessionStorage.getItem("erp.receipt.unresolved.r1")).toBeNull());
});

it("all rows on stock: «Напечатать все этикетки (N)» prints every unprinted row, «Принять ещё поставку» starts the next one", async () => {
  const calls = mockApi({
    "POST /api/stock/receipts/r1/accept": (call) => json({ lot: { ...lot, id: `l-${call.body?.article}`, grn: `PPM.26.0${call.body?.article}`, storage_location: String(call.body?.storage_location) },
      label_job_id: null, label_error: "" }),
  });
  await openSupply();
  fireEvent.change(screen.getByLabelText("Поставщик"), { target: { value: "ООО Ромашка" } });
  for (const row of [1, 2, 3]) { type("Артикул", String(row), row); type("Кол-во", "1", row); }
  chooseCategories();
  type("Этикеток", "2", 2);
  expect(screen.queryByRole("button", { name: /^Напечатать все этикетки/ })).toBeNull();
  fireEvent.click(bulkAccept()!);
  expect(await screen.findByText("Принято: 3 позиции — напечатайте этикетки")).toBeInTheDocument();
  expect(calls.some((call) => call.path.endsWith("/label"))).toBe(false); // no auto-print
  const printAll = screen.getByRole("button", { name: "Напечатать все этикетки (4)" });
  expect(screen.queryByText("Закрыть", { selector: "footer button" })).toBeNull(); // PRINCIPLES §3
  expect(screen.getByRole("button", { name: "Принять ещё поставку" })).toHaveClass("primary");
  fireEvent.click(printAll);
  await waitFor(() => expect(calls.filter((call) => call.path.endsWith("/label"))).toHaveLength(3));
  expect(calls.filter((call) => call.path.endsWith("/label")).map((call) => [call.path.split("/")[4], call.body?.copies])).toEqual([["l-1", 1], ["l-2", 2], ["l-3", 1]]);
  await waitFor(() => expect(screen.queryByRole("button", { name: /^Напечатать все этикетки/ })).toBeNull());

  fireEvent.click(screen.getByRole("button", { name: "Принять ещё поставку" }));
  expect(screen.getByLabelText("Поставщик")).toHaveValue("");
  expect(screen.getAllByLabelText(/^Артикул, строка/)).toHaveLength(1);
  // the next delivery is a new receipt, not the old one
  type("Артикул", "4"); type("Кол-во", "1");
  chooseCategories();
  fireEvent.click(rowAccept());
  await waitFor(() => expect(calls.filter((call) => call.method === "POST" && call.path === "/api/stock/receipts")).toHaveLength(2));
});

it("a row whose «Принять» is on its way is locked; the other rows stay editable and queue behind it", async () => {
  const releases: Array<(value: Response) => void> = [];
  const calls = mockApi();
  const fetchMock = vi.mocked(globalThis.fetch);
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (input, init) => (String(input).endsWith("/accept")
    ? (calls.push({ path: String(input), method: "POST", body: JSON.parse(String(init?.body)) }), new Promise<Response>((resolve) => { releases.push(resolve); }))
    : original(input, init)));
  await openSupply();
  for (const row of [1, 2]) { type("Артикул", `ART-${row}`, row); type("Кол-во", "1", row); }
  chooseCategories();
  fireEvent.click(rowAccept(1));
  await waitFor(() => expect(calls.filter((call) => call.path.endsWith("/accept"))).toHaveLength(1));
  expect(rowAccept(1)).toBeDisabled();
  expect(rowAccept(1)).toHaveTextContent("Принимаем…");
  expect(cellOf("Кол-во", 1)).toBeDisabled();
  expect(cellOf("Кол-во", 2)).toBeEnabled();
  fireEvent.click(rowAccept(2)); // queued behind row 1: one delivery, never two
  expect(calls.filter((call) => call.path.endsWith("/accept"))).toHaveLength(1);
  releases[0](json({ lot: { ...lot, id: "l1", grn: "PPM.26.000201" }, label_job_id: null, label_error: "" }));
  expect(await screen.findByText("PPM.26.000201", { selector: ".wr-grn" })).toBeInTheDocument();
  await waitFor(() => expect(calls.filter((call) => call.path.endsWith("/accept"))).toHaveLength(2));
  releases[1](json({ lot: { ...lot, id: "l2", grn: "PPM.26.000202" }, label_job_id: null, label_error: "" }));
  expect(await screen.findByText("PPM.26.000202", { selector: ".wr-grn" })).toBeInTheDocument();
  expect(calls.filter((call) => call.method === "POST" && call.path === "/api/stock/receipts")).toHaveLength(1);
});

it("a second «Принять» before the delivery is created joins the same delivery: one POST /receipts, both lots in it", async () => {
  let created: ((value: Response) => void) | null = null;
  const calls = mockApi({
    "POST /api/stock/receipts/r1/accept": (call) => json({ lot: { ...lot, id: `l-${call.body?.article}`, grn: `PPM.26.0${call.body?.article}`,
      storage_location: String(call.body?.storage_location) }, label_job_id: null, label_error: "" }),
  });
  const fetchMock = vi.mocked(globalThis.fetch);
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (input, init) => (String(input) === "/api/stock/receipts" && init?.method === "POST"
    ? (calls.push({ path: String(input), method: "POST", body: JSON.parse(String(init?.body)) }),
      new Promise<Response>((resolve) => { created = resolve; }))
    : original(input, init)));
  await openSupply();
  for (const row of [1, 2]) { type("Артикул", `${row}`, row); type("Кол-во", "1", row); }
  chooseCategories();
  fireEvent.click(rowAccept(1));
  await waitFor(() => expect(created).not.toBeNull());
  fireEvent.click(rowAccept(2)); // before the answer to «create delivery»
  const posted = calls.find((call) => call.method === "POST" && call.path === "/api/stock/receipts")!.body;
  created!(json({ ...receipt, ...posted, found: false }));
  expect(await screen.findByText("PPM.26.01", { selector: ".wr-grn" })).toBeInTheDocument();
  expect(await screen.findByText("PPM.26.02", { selector: ".wr-grn" })).toBeInTheDocument();
  expect(calls.filter((call) => call.method === "POST" && call.path === "/api/stock/receipts")).toHaveLength(1);
  expect(calls.filter((call) => call.path.endsWith("/accept")).map((call) => call.path)).toEqual(["/api/stock/receipts/r1/accept", "/api/stock/receipts/r1/accept"]);
});

it("the server returns an open delivery of this УПД: the window says who started it, loads its rows and accepts nothing yet", async () => {
  const started = { ...receipt, supplier: "ООО Ромашка", upd_number: "—", created_by: "Сидорова М.", created_at: "2026-12-10T09:15:00", lots_count: 1,
    invoice_number: "15", purpose: "" };
  const calls = mockApi({
    "POST /api/stock/receipts": () => json({ ...started, found: true }),
    "GET /api/stock/receipts/r1": () => json({ receipt: started, lots: [{ ...lot, article: "XHP-4", inbound: "50", unit: "шт", grn: "PPM.26.000050" }] }),
    // the typed «Назначение» fills the found delivery's empty one: the header goes up with its version
    "PUT /api/stock/receipts/r1": (call) => json({ ...started, ...call.body, version: 2 }),
  });
  await openSupply();
  fireEvent.change(screen.getByLabelText("Поставщик"), { target: { value: "ООО Ромашка" } });
  fireEvent.change(screen.getByLabelText("№ счёта"), { target: { value: "16" } });
  fireEvent.change(screen.getByLabelText("Назначение"), { target: { value: "591К.3" } });
  for (const row of [1, 2]) { type("Артикул", row === 1 ? "XHP-4" : "A-2", row); type("Кол-во", "50", row); }
  chooseCategories();
  fireEvent.click(rowAccept(2));
  expect(await screen.findByText(/^Поставка по этому УПД уже начата Сидорова М\., 10\.12 09:15 — продолжаем её: принято позиций — 1/)).toBeInTheDocument();
  // the delivery's header is kept, the differing field is named; a typed value fills only an empty field
  expect(screen.getByText(/Шапка — начатой поставки: счёт №: в начатой поставке 15, вы ввели 16 — оставлено 15\./)).toBeInTheDocument();
  expect(screen.getByLabelText("№ счёта")).toHaveValue("15");
  expect(screen.getAllByLabelText("Назначение")[0]).toHaveValue("591К.3");
  expect(screen.getByText("PPM.26.000050", { selector: ".wr-grn" })).toBeInTheDocument();
  expect(calls.some((call) => call.path.endsWith("/accept"))).toBe(false); // the storekeeper looks first
  // the typed XHP-4 (now row 2) repeats the accepted row
  expect(screen.getByText("уже принято в этой поставке: ГРН PPM.26.000050")).toBeInTheDocument();
  fireEvent.click(rowAccept(3));
  await waitFor(() => expect(calls.filter((call) => call.path.endsWith("/accept"))).toHaveLength(1));
  expect(calls.filter((call) => call.method === "POST" && call.path === "/api/stock/receipts")).toHaveLength(1); // the delivery is kept
  expect(calls.find((call) => call.method === "PUT")!.body).toMatchObject({ invoice_number: "15", purpose: "591К.3", version: 1 });
});

it("a row equal to one already accepted asks «Принять ещё раз?»; «Принять все» stops there", async () => {
  const calls = mockApi({
    "GET /api/stock/receipts": () => json({ receipts: [{ ...receipt, supplier: "ООО Ромашка", upd_number: "—", lots_count: 1 }] }),
    "GET /api/stock/receipts/r1": () => json({ receipt: { ...receipt, supplier: "ООО Ромашка", upd_number: "—", lots_count: 1 },
      lots: [{ ...lot, article: "XHP-4", inbound: "50.000", unit: "шт", grn: "PPM.26.000050" }] }),
    "POST /api/stock/receipts/r1/accept": (call) => json({ lot: { ...lot, id: `l-${call.body?.article}`, grn: `PPM.26.0${call.body?.article}`,
      storage_location: String(call.body?.storage_location) }, label_job_id: null, label_error: "" }),
  });
  await openSupply();
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить поставку/ })); // F5 in the middle
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить: / }));
  await screen.findByText("PPM.26.000050", { selector: ".wr-grn" });
  type("Артикул", "A", 2); type("Кол-во", "1", 2);
  type("Артикул", "xhp-4", 3); type("Кол-во", "50", 3);
  type("Артикул", "C", 4); type("Кол-во", "1", 4);
  chooseCategories();
  expect(screen.getByText("уже принято в этой поставке: ГРН PPM.26.000050")).toBeInTheDocument();
  fireEvent.click(bulkAccept()!);
  expect(await screen.findByText(/^Принято: 1 позицию; строка 3 повторяет принятую в этой поставке \(ГРН PPM\.26\.000050\)/)).toBeInTheDocument();
  expect(calls.filter((call) => call.path.endsWith("/accept")).map((call) => call.body!.article)).toEqual(["A"]);
  // its own «Принять» asks in the ERP window; «Вернуться» sends nothing
  fireEvent.click(rowAccept(3));
  let ask = await screen.findByRole("dialog", { name: "Принять ещё раз?" });
  expect(ask).toHaveTextContent("В этой поставке уже есть 50.000 шт XHP-4, ГРН PPM.26.000050");
  fireEvent.click(within(ask).getByRole("button", { name: "Вернуться" }));
  expect(calls.filter((call) => call.path.endsWith("/accept"))).toHaveLength(1);
  fireEvent.click(rowAccept(3));
  ask = await screen.findByRole("dialog", { name: "Принять ещё раз?" });
  fireEvent.click(within(ask).getByRole("button", { name: "Принять ещё раз" }));
  await waitFor(() => expect(calls.filter((call) => call.path.endsWith("/accept")).map((call) => call.body!.article)).toEqual(["A", "xhp-4"]));
  // the rest goes on without a question
  fireEvent.click(rowAccept(4));
  await waitFor(() => expect(calls.filter((call) => call.path.endsWith("/accept"))).toHaveLength(3));
});

it("F5 with typed rows that are not accepted asks before leaving; nothing typed — no question", async () => {
  mockApi();
  await openSupply();
  const quiet = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(quiet);
  expect(quiet.defaultPrevented).toBe(false);
  type("Артикул", "A-1");
  const unload = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(unload);
  expect(unload.defaultPrevented).toBe(true);
});

it("rows typed while the scan is read stay: the answer fills the header gaps and goes below them, never over them", async () => {
  let answer: ((value: Response) => void) | null = null;
  mockApi({
    "POST /api/stock/receipts/scan": () => json({ id: "f9", status: "done", error: "", result: null, recognising: true, scan_file: "scan-9.pdf" }),
  });
  const fetchMock = vi.mocked(globalThis.fetch);
  const original = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (input, init) => (String(input) === "/api/stock/receipts/scan-jobs/f9"
    ? new Promise<Response>((resolve) => { answer = resolve; })
    : original(input, init)));
  await openSupply();
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: [new File(["x"], "upd.pdf", { type: "application/pdf" })] } });
  await waitFor(() => expect(answer).not.toBeNull());
  type("Артикул", "MINE-1"); type("Кол-во", "3"); // typed in the seconds before the answer
  fireEvent.change(screen.getByLabelText("Поставщик"), { target: { value: "Мой поставщик" } });
  answer!(json({ id: "f9", status: "done", error: "", recognising: false, scan_file: "scan-9.pdf", result: {
    scan_file: "scan-9.pdf", note: "Распознано: 1 строка.", recognised: { supplier: "ООО Скан", inn: "", upd_number: "17" },
    lines: [{ article: "Z-1", name: "Зет", quantity: "4", unit: "шт" }],
  } }));
  expect(await screen.findByText("Распознано: 1 строка.")).toBeInTheDocument();
  expect(cellOf("Артикул", 1)).toHaveValue("MINE-1");
  expect(cellOf("Кол-во", 1)).toHaveValue("3");
  expect(cellOf("Артикул", 2)).toHaveValue("Z-1");
  expect(screen.getByLabelText("Поставщик")).toHaveValue("Мой поставщик");
  expect(screen.getByLabelText("№ УПД *")).toHaveValue("17");
});

it("«Продолжить поставку» offers only deliveries that can be continued; none — no list", async () => {
  mockApi({
    "GET /api/stock/receipts": () => json({ receipts: [
      { ...receipt, id: "r1", supplier: "Открытая", upd_number: "5", continuable: true },
      { ...receipt, id: "r2", supplier: "Принятая", upd_number: "6", continuable: false },
    ] }),
  });
  await openSupply();
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить поставку \(1\)/ }));
  const list = await screen.findByRole("list", { name: "Незаконченные поставки" });
  expect(within(list).getAllByRole("listitem").map((item) => item.textContent)).toEqual([expect.stringMatching(/^Открытая · УПД 5/)]);
});

it("«Закрыть поставку…» sits in the row of the list: it names what is not accepted, needs a reason, and the delivery leaves the list", async () => {
  let closed = false;
  const calls = mockApi({
    "GET /api/stock/receipts": () => json({ receipts: closed ? [] : [{ ...receipt, id: "r1", supplier: "Открытая", upd_number: "5", continuable: true }] }),
    "GET /api/stock/receipts/r1/unaccepted": () => json({ lines: 5, accepted: 4, missing: ["CON-5 — Разъём"] }),
    "POST /api/stock/receipts/r1/close": () => { closed = true; return json({ id: "r1", closed: true }); },
  });
  await openSupply();
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить поставку/ }));
  fireEvent.click(await screen.findByRole("button", { name: /^Закрыть поставку: Открытая/ }));
  expect(await screen.findByText("Из 5 строк скана принято 4; не принята: CON-5 — Разъём.")).toBeInTheDocument();
  const confirm = screen.getByRole("button", { name: "Закрыть поставку" });
  expect(confirm).toBeDisabled(); // the reason is mandatory
  fireEvent.change(screen.getByLabelText("Причина закрытия"), { target: { value: "Строка принята отдельно" } });
  fireEvent.click(confirm);
  expect(await screen.findByText("Поставка закрыта")).toBeInTheDocument();
  expect(calls.find((call) => call.path.endsWith("/close"))?.body).toEqual({ reason: "Строка принята отдельно" });
  await waitFor(() => expect(screen.queryByRole("button", { name: /^Продолжить поставку/ })).not.toBeInTheDocument());
});

it("the rack layout did not load: the header says places are checked by their form only, once", async () => {
  mockApi({ "GET /api/stock/rack-layout": () => json({ detail: "ошибка" }, 500) });
  await openSupply();
  expect(await screen.findByText(/раскладка стеллажей не загрузилась: место проверяется по виду/)).toBeInTheDocument();
});

it("a file with unknown characters says so above the table on a line of its own, and nothing is held", async () => {
  const remark = "В файле есть знаки без расшифровки (стр. 1, 3) — сверьте количества и цены с документом";
  const missing = "В документе 2 строки, прочитано 1 — недостающие строки сверьте с документом";
  mockApi({
    "POST /api/stock/receipts/scan": () => json({ id: "scan", status: "done", result: {
      scan_file: "/api/stock/receipts/files/f", note: "", missing, remark, recognised: { supplier: "Поставщик", inn: "", upd_number: "7" },
      lines: [{ article: "B-2", name: "Разъём B-2", quantity: "20", unit: "шт" }],
    } }),
  });
  await openSupply();
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: [new File(["x"], "upd.pdf", { type: "application/pdf" })] } });
  const lines = [await screen.findByText(missing), screen.getByText(remark)]; // the whole text of an element each
  expect(lines.map((line) => line.classList.contains("warning-inline"))).toEqual([true, true]);
  expect(lines[0].nextElementSibling).toBe(lines[1]);
  chooseCategories();
  expect(cellOf("Кол-во", 1)).toHaveValue("20");
  expect(rowAccept(1)).toBeEnabled();
});

it("a doubtful quantity of the УПД waits beside the empty cell: the row goes only as confirmed or as typed", async () => {
  const check = "проверьте количество по документу";
  const line = (article: string, extra: Record<string, string> = {}) => ({ article, name: `Разъём ${article}`, quantity: "20", unit: "шт", ...extra });
  const missing = "В документе 4 строки, прочитано 3 — недостающие строки сверьте с документом";
  const calls = mockApi({
    "POST /api/stock/receipts/scan": () => json({ id: "scan", status: "done", result: {
      scan_file: "/api/stock/receipts/files/f", note: "", missing, recognised: { supplier: "Поставщик", inn: "", upd_number: "7" },
      lines: [line("A-1", { check }), line("B-2"), line("C-3", { check })],
    } }),
  });
  await openSupply();
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: [new File(["x"], "upd.pdf", { type: "application/pdf" })] } });
  expect(await screen.findByText(missing)).toBeInTheDocument();
  chooseCategories();
  expect(cellOf("Кол-во", 1)).toHaveValue("");
  expect(cellOf("Кол-во", 1)).toHaveAttribute("placeholder", "20?");
  expect(cellOf("Кол-во", 2)).toHaveValue("20"); // an ordinary row stays as the УПД has it
  expect(screen.getAllByText("Проверьте количество по документу")).toHaveLength(2);
  expect(rowAccept(1)).toBeDisabled();
  expect(rowAccept(2)).toBeEnabled();
  expect(rowAccept(3)).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Верно, 20 шт, строка 1" }));
  type("Кол-во", "2", 3);
  expect(screen.queryByText("Проверьте количество по документу")).toBeNull();
  acceptAll();
  await waitFor(() => expect(calls.filter((call) => call.path.endsWith("/accept"))).toHaveLength(3));
  expect(calls.filter((call) => call.path.endsWith("/accept")).map((call) => [call.body!.article, call.body!.quantity])).toEqual([["A-1", "20"], ["B-2", "20"], ["C-3", "2"]]);
  expect(calls.filter((call) => call.path.endsWith("/accept")).map((call) => call.body!.read_quantity)).toEqual(["20", undefined, "20"]); // for the journal
});

it("«+ Страница»: a row of the first sheet the whole document makes doubtful asks for its number; a typed one stays", async () => {
  const check = "проверьте количество по документу";
  const row = (article: string, extra: Record<string, unknown> = {}) => {
    const read = { article, name: `Разъём ${article}`, upd_name: `Разъём ${article}`, quantity: "20", unit: "шт" };
    return { ...read, original: read, file_id: "f", source_line_key: `line:${article}`, ...extra };
  };
  const head = { note: "", recognised: { supplier: "ООО Скан", inn: "", upd_number: "17" } };
  mockApi({
    "POST /api/stock/receipts/scan-jobs": () => json({ id: "p1", status: "pending" }),
    "GET /api/stock/receipts/scan-jobs/p1": () => json({ id: "p1", status: "done", error: "", result: { ...head, scan_file: "p1.pdf", lines: [row("A-1"), row("A-2"), row("A-3")] } }),
    "POST /api/stock/receipts/scan-merge": () => json(job("m1", { ...head, scan_file: "merged.pdf", lines: [row("A-1", { check }), row("A-2", { check }), row("A-3"), row("B-1")] })),
  });
  await openSupply();
  fireEvent.click(screen.getByRole("button", { name: "Сканировать" }));
  expect(await screen.findByText(/1 стр\./)).toBeInTheDocument();
  type("Кол-во", "7", 2);
  fireEvent.click(screen.getByRole("button", { name: "+ Страница" }));
  expect(await screen.findByText(/2 стр\./)).toBeInTheDocument();
  expect([1, 2, 3, 4].map((at) => (cellOf("Кол-во", at) as HTMLInputElement).value)).toEqual(["", "7", "20", "20"]);
  const sure = screen.getByRole("button", { name: "Верно, 20 шт, строка 1" });
  expect(fireEvent.keyDown(sure, { key: "Enter" })).toBe(false);
  fireEvent.click(sure);
  expect(cellOf("Кол-во", 1)).toHaveValue("20");
});

it("«Продолжить» another delivery drops what was said of the scan before it", async () => {
  const missing = "В документе 7 строк, прочитано 6 — недостающие строки сверьте с документом";
  const open = { ...receipt, id: "r7", supplier: "ООО Другой", continuable: true };
  mockApi({
    "GET /api/stock/receipts": () => json({ receipts: [open] }),
    "GET /api/stock/receipts/r7": () => json({ receipt: open, lots: [] }),
    "GET /api/stock/receipts/r7/unaccepted": () => json({ finished: false }),
    "POST /api/stock/receipts/scan": () => json({ id: "scan", status: "done", result: {
      scan_file: "/f", note: "", missing, recognised: { supplier: "Поставщик", inn: "", upd_number: "7" }, lines: [] } }),
  });
  await openSupply();
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: [new File(["x"], "upd.pdf", { type: "application/pdf" })] } });
  expect(await screen.findByText(missing)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /^Продолжить поставку/ }));
  fireEvent.click(await screen.findByRole("button", { name: /^Продолжить: / }));
  await waitFor(() => expect(screen.queryByText(missing)).toBeNull());
});

// ── a hookup wire by its colour (owner's photo, 28.12.2026) ──

const BLACK = "Провод НВ-4 600 0,20 черный";
const GREEN = "Провод НВ-4 600 0,20 зеленый";
const DOUBT = "в УПД цвет не указан — проверьте";
const wireLine = (name: string) => ({ article: "НВ-4 600 0,20", name, upd_name: name, item_type: "Провод Монтажный", quantity: "100", unit: "м" });
/** The scan of a УПД with wires; `answer` — «article-info» by the document name of the row. */
async function scanWires(names: string[], answer: (document: string) => unknown, handlers: Parameters<typeof mockApi>[0] = {}, lotOnPage = "") {
  const calls = mockApi({
    "POST /api/stock/receipts/scan": () => json({ id: "scan", status: "done", result: {
      scan_file: "/api/stock/receipts/files/f", note: "", recognised: { supplier: "ООО", upd_number: "5" }, lines: names.map(wireLine) } }),
    "GET /api/stock/article-info": (call) => json(answer(new URLSearchParams(call.path.split("?")[1]).get("document") ?? "")),
    ...handlers,
  });
  await openSupply(lotOnPage);
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: [new File(["x"], "upd.pdf", { type: "application/pdf" })] } });
  await screen.findByLabelText(`Наименование, строка ${names.length}`);
  return calls;
}
const countLine = () => document.querySelector(".wr-count")!.textContent!.replace(/\s+/g, " ").trim();
const info = { name: "", series: "", item_type: "Провод Монтажный", unit: "м", source: "партия PPM.26.000009" };

it("two colours of one wire: each row gets the name of its own document line; the refusal of the other colour asks for a look", async () => {
  const names: Record<string, string> = { [BLACK]: "Провод НВ-4 600 0,20 мм² чёрный", [GREEN]: "Провод НВ-4 600, 0,20, зеленый" };
  const calls = await scanWires([BLACK, GREEN], (document) => ({ info: { ...info, name: names[document] }, places: [], expected: null,
    wire: { name: names[document], source: "ref", doubt: "" } }));
  await waitFor(() => expect(cellOf("Наименование", 1)).toHaveValue(names[BLACK]));
  await waitFor(() => expect(cellOf("Наименование", 2)).toHaveValue(names[GREEN]));
  expect(cellOf("Наименование", 1)).toHaveClass("wr-auto");
  type("Место", "1F4", 1);
  fireEvent.click(rowAccept(1));
  await waitFor(() => expect(calls.some((call) => call.path.endsWith("/accept"))).toBe(true));
  expect(calls.find((call) => call.path.endsWith("/accept"))!.body).toMatchObject({ confirm_color: false }); // nobody looked: the server checks
});

it("a wire without a readable colour keeps the document's name, not italic, and waits for a look", async () => {
  const document = "Провод НВ-4 600 0,20";
  const calls = await scanWires([document], () => ({ info, places: [], expected: null,
    wire: { name: document, source: "document", doubt: DOUBT } }));
  await screen.findByText(DOUBT);
  expect(countLine()).toBe("Строк 1 · готовы 0 · проверить цвет 1"); // a question, not «с ошибкой»
  expect(cellOf("Наименование")).toHaveValue(document);
  expect(cellOf("Наименование")).not.toHaveClass("wr-auto");
  type("Место", "1F4");
  expect(rowAccept(1)).toBeDisabled();
  expect(screen.queryByLabelText("готова")).toBeNull();
  const yes = screen.getByRole("button", { name: /^Верно: как в УПД\s*, строка 1$/ });
  yes.focus();
  for (const key of "4601234567890") fireEvent.keyDown(yes, { key });
  expect(fireEvent.keyDown(yes, { key: "Enter" })).toBe(false); // the scanner's Enter answers nothing
  expect(screen.getByText(DOUBT)).toBeInTheDocument();
  fireEvent.click(yes);
  expect(screen.queryByText(DOUBT)).toBeNull();
  fireEvent.click(rowAccept(1));
  await waitFor(() => expect(calls.some((call) => call.path.endsWith("/accept"))).toBe(true));
  expect(calls.find((call) => call.path.endsWith("/accept"))!.body).toMatchObject({ name: document, upd_name: document, confirm_color: true });
});

it("the colour typed into the name is the storekeeper's: the mark goes and no later answer replaces it", async () => {
  await scanWires(["Провод НВ-4 600 0,20"], () => ({ info: { ...info, name: "Провод из справочника" }, places: [], expected: null,
    wire: { name: "Провод НВ-4 600 0,20", source: "document", doubt: DOUBT } }));
  await screen.findByText(DOUBT);
  type("Наименование", BLACK);
  expect(screen.queryByText(DOUBT)).toBeNull();
  type("Артикул", "НВ-4 600 0,200");
  await new Promise((done) => setTimeout(done, 350));
  expect(cellOf("Наименование")).toHaveValue(BLACK);
  expect(screen.queryByText(DOUBT)).toBeNull();
});

it("a late answer goes to the row it was asked for: the row above was removed meanwhile", async () => {
  const waiting: Array<() => void> = [];
  await scanWires([BLACK, GREEN], () => null, {
    // the answers are held from the first lookup on: nothing depends on when its timer fires
    "GET /api/stock/article-info": (call) => new Promise<Response>((done) => {
      const name = `для ${new URLSearchParams(call.path.split("?")[1]).get("document")}`;
      waiting.push(() => done(json({ info: { ...info, name }, places: [], expected: null, wire: { name, source: "stock", doubt: "" } })));
    }) as unknown as Response,
  });
  await waitFor(() => expect(waiting).toHaveLength(2));
  fireEvent.click(screen.getByRole("button", { name: "Убрать строку 1" }));
  expect(cellOf("Наименование", 1)).toHaveValue(GREEN);
  waiting.forEach((answer) => answer());
  await new Promise((done) => setTimeout(done, 50));
  expect(cellOf("Наименование", 1)).not.toHaveValue(`для ${BLACK}`);
});

it("the server's refusal of a colour brings the document's name back and asks for a look", async () => {
  let refused = false;
  await scanWires([BLACK], () => ({ info: { ...info, name: GREEN }, places: [], expected: null }), { // an old server: no `wire`
    "POST /api/stock/receipts/r1/accept": (call) => {
      if (call.body?.confirm_color) return undefined;
      refused = true;
      return json({ detail: "Цвет по УПД: чёрный, в наименовании — зелёный. Подтвердите цвет в строке или впишите другой" }, 422);
    },
  });
  await waitFor(() => expect(cellOf("Наименование")).toHaveValue(GREEN));
  type("Место", "1F4");
  fireEvent.click(rowAccept(1));
  await screen.findByText("Цвет по УПД: чёрный, в наименовании — зелёный");
  expect(refused).toBe(true);
  expect(cellOf("Наименование")).toHaveValue(BLACK);
  fireEvent.click(screen.getByRole("button", { name: /^Цвет по УПД: чёрный — верно/ }));
  fireEvent.click(rowAccept(1));
  expect(await screen.findByText("✓ принято")).toBeInTheDocument();
});

it("«Принять все» accepts the clear rows and names the wires left for a look, also one the server asks about", async () => {
  const names = [BLACK, "Провод НВ-4 600 0,20", GREEN, "Провод НВ-4 600 0,20 красный"];
  const calls = await scanWires(names, (document) => ({ info, places: [], expected: null,
    wire: { name: document, source: "document", doubt: document === names[1] ? DOUBT : "", said: "" } }), {
    "POST /api/stock/receipts/r1/accept": (call) => (call.body?.name === GREEN && !call.body.confirm_color
      ? json({ detail: "Цвет по УПД: зелёный, в наименовании — чёрный. Подтвердите цвет в строке или впишите другой" }, 422) : undefined),
  });
  await screen.findByText(DOUBT);
  names.forEach((_name, index) => type("Место", "1F4", index + 1));
  names.forEach((_name, index) => type("Кол-во", String(index + 1), index + 1));
  fireEvent.click(screen.getByRole("button", { name: "Принять все 3" }));
  expect(await screen.findByText("Принято: 2 позиции — напечатайте этикетки. Проверьте цвет провода: строки 2, 3")).toBeInTheDocument();
  expect(calls.filter((call) => call.path.endsWith("/accept")).map((call) => call.body!.name)).toEqual([names[0], names[2], names[3]]);
  expect(screen.getAllByText(DOUBT)).toHaveLength(1);
  expect(screen.getByText("Цвет по УПД: зелёный, в наименовании — чёрный")).toBeInTheDocument();
});

it("the name wraps in a text area: Enter still goes one row down, a pasted line break becomes a space", async () => {
  mockApi();
  await openSupply();
  const name = screen.getByLabelText("Наименование, строка 1");
  expect(name.tagName).toBe("TEXTAREA");
  type("Артикул", "A");
  fireEvent.change(name, { target: { value: "Провод НВ-4 600 0,20\nзеленый" } });
  expect(name).toHaveValue("Провод НВ-4 600 0,20 зеленый");
  expect(name.parentElement).toHaveAttribute("data-value", "Провод НВ-4 600 0,20 зеленый"); // the copy that gives the height
  name.focus();
  expect(fireEvent.keyDown(name, { key: "Enter" })).toBe(false);
  expect(screen.getByLabelText("Наименование, строка 2")).toHaveFocus();
});

it("the colourless name of a lot on the screen gives way to the server's name: the row goes without a refusal", async () => {
  const right = "Провод НВ-4 600 0,20 мм² чёрный";
  const known = { ...lot, article: "НВ-4 600 0,20", name: "Провод НВ-4 600, 0,20", item_type: "Провод Монтажный", unit: "м" };
  const calls = await scanWires([BLACK], () => ({ info: { ...info, name: right }, places: [], expected: null, wire: { name: right, source: "ref", doubt: "", said: "" } }), {
    "GET /api/stock": () => json({ lots: [known], total: 1, truncated: 0, next_cursor: null }),
  }, known.name);
  await waitFor(() => expect(cellOf("Наименование")).toHaveValue(right));
  expect(cellOf("Наименование")).toHaveClass("wr-auto");
  type("Место", "1F4");
  fireEvent.click(rowAccept(1));
  await waitFor(() => expect(calls.some((call) => call.path.endsWith("/accept"))).toBe(true));
  expect(calls.find((call) => call.path.endsWith("/accept"))!.body).toMatchObject({ name: right, confirm_color: false });
});
