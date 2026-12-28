import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ReceivingPage } from "./ReceivingPage";
import { WarehousePage } from "./WarehousePage";
import { identityApi, warehouseApi, type ReceivingLine, type ScanAgentInfo, type UpdProposal, type WarehouseReceiptScan } from "./api";
import { forgetPersonalViews } from "./personalViews";
import { forgetScanDevice } from "./ScanAgent";
import { colorQuestion, expectedBanner, reassignRow, rowQuantity, sumQuantities } from "./receivingByUpdLogic";

const base: ReceivingLine = {
  id: "", legacy_id: "", status: "В пути", version: 1, warehouse: "ЦАР", article: "", series: "", name: "",
  item_type: "Разъём", purpose: "FRX.001", supplier: "ООО «Элитан»", ordered_quantity: "10", unit: "шт",
  quality_document_required: false, shipping_document_url: null, quality_document_url: null, document_quantity: null,
  fact_quantity: null, expiry_date: null, disposition: null, verdict: null, nonconformities: [], accepted_quantity: null,
  backorder_quantity: "0", grn: null, package: "", storage_location: null, inspector: null, warehouse_event_emitted: false,
  inspected_on: null,
};
const lines: ReceivingLine[] = [
  { ...base, id: "l1", legacy_id: "SM-1", article: "XH-2P", name: "Разъём XH", order_number: "З-1", expected_arrival: "2026-10-20", version: 3 },
  { ...base, id: "l2", legacy_id: "SM-2", article: "PH-3", name: "Разъём PH", order_number: "З-2", expected_arrival: "2026-10-21", version: 4 },
  { ...base, id: "l3", legacy_id: "SM-3", article: "KK-7", name: "Клемма KK", order_number: "З-3", expected_arrival: "2026-10-22", version: 5 },
];
const scan: WarehouseReceiptScan = {
  scan_file: "/api/stock/receipts/files/f-1", note: "",
  recognised: { supplier: "ООО «Элитан»", inn: "7801234567", upd_number: "771", upd_date: "2026-10-20", invoice_number: "СЧ-45", invoice_date: "2026-10-01" },
  lines: [
    { article: "XH-2P", name: "Разъём XH-2P", quantity: "10", unit: "шт" },
    { article: "PH-3", name: "Разъём PH-3", quantity: "6", unit: "шт" },
    { article: "ZZ-9", name: "Кабель ZZ-9", quantity: "2", unit: "шт" },
  ],
};
const proposal: UpdProposal = {
  supplier: "ООО «Элитан»", warehouse: "ЦАР", other_warehouses: [], invoice_numbers: ["СЧ-45"], matched: 2, orders: ["З-1", "З-2"],
  unmatched: [2],
  lines: [
    { line: lines[0], ticked: true, document_quantity: "10", confidence: "invoice", by_invoice: true, rows: [{ index: 0, quantity: "10" }], warnings: [] },
    { line: lines[1], ticked: true, document_quantity: "6", confidence: "article", by_invoice: false, rows: [{ index: 1, quantity: "6" }], warnings: [] },
    { line: lines[2], ticked: false, document_quantity: "", confidence: "", by_invoice: false, rows: [], warnings: [] },
  ],
  rows: [
    { index: 0, article: "XH-2P", name: "Разъём XH-2P", upd_name: "Разъём XH-2P", quantity: "10", unit: "шт", invoice_quantity: "", invoice_unit: "", lines: ["l1"], confidence: "article" },
    { index: 1, article: "PH-3", name: "Разъём PH-3", upd_name: "Разъём PH-3", quantity: "6", unit: "шт", invoice_quantity: "", invoice_unit: "", lines: ["l2"], confidence: "article" },
    { index: 2, article: "ZZ-9", name: "Кабель ZZ-9", upd_name: "Кабель ZZ-9", quantity: "2", unit: "шт", invoice_quantity: "", invoice_unit: "", lines: [], confidence: "" },
  ],
};

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

type Call = { path: string; method: string; body: Record<string, unknown> | null };

function mockApi(handlers: Record<string, (call: Call) => Response | undefined> = {}) {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const call: Call = { path, method: init?.method ?? "GET", body: typeof init?.body === "string" ? JSON.parse(init.body) : null };
    calls.push(call);
    const custom = handlers[`${call.method} ${path.split("?")[0]}`]?.(call);
    if (custom) return custom;
    if (path === "/api/receiving" || path.startsWith("/api/receiving?")) return json({ lines, next_cursor: null });
    if (call.method === "POST" && path === "/api/receiving/upd/scan") return json({ id: "j1", status: "done", error: "", recognising: false, scan_file: scan.scan_file, result: scan });
    if (call.method === "POST" && path === "/api/receiving/upd/proposal") return json(proposal);
    if (path.startsWith("/api/warehouse") || path.startsWith("/api/purchasing")) return json({});
    if (path.startsWith("/api/stock/places?")) return json({ warehouse: "ЦАР", shelf: "1F", occupied: [], next_number: 1 });
    throw new Error(`Unexpected request: ${call.method} ${path}`);
  });
  return calls;
}

beforeEach(() => { localStorage.setItem("erp-table:receiving-v3", JSON.stringify({ hidden: [], sort: null, preset: "" })); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); localStorage.clear(); forgetPersonalViews(); forgetScanDevice(); });

async function scanInReceiving() {
  render(<ReceivingPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Принять по УПД" }));
  const window = await screen.findByRole("dialog", { name: "Принять по УПД" });
  fireEvent.change(within(window).getByLabelText("Файл УПД"), { target: { files: [new File(["%PDF"], "upd.pdf", { type: "application/pdf" })] } });
  await screen.findByRole("heading", { name: "Поставка: ООО «Элитан»" });
  return window;
}

it("a recognised УПД opens its supplier's delivery pre-filled: matched lines ticked with «По УПД», how found, rows without a pair", async () => {
  const calls = mockApi();
  await scanInReceiving();

  expect(screen.getByLabelText("Пришло: XH-2P · Разъём XH")).toBeChecked();
  expect(screen.getByLabelText("По УПД: XH-2P · Разъём XH")).toHaveValue(10);
  expect(screen.getByLabelText("Пришло: PH-3 · Разъём PH")).toBeChecked();
  expect(screen.getByLabelText("По УПД: PH-3 · Разъём PH")).toHaveValue(6);
  expect(screen.getByLabelText("Пришло: KK-7 · Клемма KK")).not.toBeChecked();
  expect(screen.getByLabelText("По УПД: KK-7 · Клемма KK")).toHaveValue(null);
  // Факт — видимым числом: столько же, сколько по УПД.
  expect(screen.getByLabelText("Факт: PH-3 · Разъём PH")).toHaveValue(6);
  expect(screen.getByText("как в УПД")).toBeInTheDocument();
  expect(screen.getByText("недовоз −4 шт → дозавоз")).toBeInTheDocument();
  expect(screen.getByText("по счёту")).toBeInTheDocument();
  expect(screen.getByText("по артикулу")).toBeInTheDocument();
  expect(screen.getByLabelText("УПД №")).toHaveValue("771");
  expect(screen.getByLabelText("Дата УПД")).toHaveValue("2026-10-20");
  const rows = within(screen.getByRole("region", { name: "Строки УПД" }));
  expect(rows.getByLabelText("Позиция приёмки для строки УПД 3")).toHaveValue("");
  expect(screen.getByText("без пары: 1")).toBeInTheDocument();
  const asked = calls.find((call) => call.path === "/api/receiving/upd/proposal");
  expect(asked?.body?.recognised).toEqual(scan.recognised);
  expect((asked?.body?.lines as unknown[]).length).toBe(3);
  expect(screen.getByRole("button", { name: "Принять 2 поз." })).toBeEnabled();
});

it("unticked lines stay out, a changed quantity goes, the scan and its header go with «Провести поставку»", async () => {
  const calls = mockApi({
    "POST /api/receiving/upd/accept": (call) => json({
      delivery_id: "d1", upd_file: "/api/receiving/files/u1", registry: { status: "created" },
      lines: (call.body?.lines as { id: string }[]).map((item) => ({ ...lines.find((line) => line.id === item.id)!, status: "Принято", grn: "CSM-01" })),
    }),
  });
  await scanInReceiving();
  fireEvent.click(screen.getByLabelText("Пришло: PH-3 · Разъём PH"));
  fireEvent.change(screen.getByLabelText("Факт: XH-2P · Разъём XH"), { target: { value: "9" } });
  fireEvent.change(screen.getByLabelText("Место для всех"), { target: { value: "1F4" } });
  // ГРН-23.11: категория у каждой отмеченной позиции, без подстановки по умолчанию.
  fireEvent.click(screen.getByRole("button", { name: "Принять 1 поз." }));
  expect(calls.some((call) => call.path === "/api/receiving/upd/accept")).toBe(false);
  fireEvent.change(screen.getByLabelText("Категория ГРН: XH-2P · Разъём XH"), { target: { value: "PPM" } });
  fireEvent.click(screen.getByRole("button", { name: "Принять 1 поз." }));

  await waitFor(() => expect(calls.some((call) => call.path === "/api/receiving/upd/accept")).toBe(true));
  const sent = calls.find((call) => call.path === "/api/receiving/upd/accept")!.body!;
  expect(sent.lines).toEqual([{ id: "l1", version: 3, document_quantity: "10", fact_quantity: "9", storage_location: "1F4",
    grn_category: "PPM", grn_context: {}, expiry_required: false, upd_rows: [{ article: "XH-2P", name: "Разъём XH-2P" }] }]);
  expect(sent).toMatchObject({ scan_file: scan.scan_file, recognised: scan.recognised, document_number: "771", document_date: "2026-10-20", warehouse: "ЦАР", shipping_document_url: null });
  expect(await screen.findByText("CSM-01")).toBeInTheDocument();
  expect(await screen.findByText(/Принято 1 позиция, ГРН присвоены/)).toBeInTheDocument();
});

it("a УПД row without a pair is assigned to a waiting line: the line is ticked with the row's quantity", async () => {
  mockApi();
  await scanInReceiving();
  fireEvent.change(screen.getByLabelText("Позиция приёмки для строки УПД 3"), { target: { value: "l3" } });

  expect(screen.getByLabelText("Пришло: KK-7 · Клемма KK")).toBeChecked();
  expect(screen.getByLabelText("По УПД: KK-7 · Клемма KK")).toHaveValue(2);
  expect(screen.queryByText("без пары: 1")).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Позиция приёмки для строки УПД 1"), { target: { value: "" } });
  expect(screen.getByLabelText("Пришло: XH-2P · Разъём XH")).not.toBeChecked();
});

it("nothing waiting for the УПД's supplier says where to take it in", async () => {
  mockApi({ "POST /api/receiving/upd/proposal": () => json({ ...proposal, lines: [], matched: 0, orders: [], unmatched: [0, 1, 2] }) });
  render(<ReceivingPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Принять по УПД" }));
  fireEvent.change(await screen.findByLabelText("Файл УПД"), { target: { files: [new File(["%PDF"], "upd.pdf")] } });

  expect(await screen.findByText(/В листе ожидания нет позиций поставщика «ООО «Элитан»» и счёта СЧ-45/)).toBeInTheDocument();
});

it("«По УПД» on a waiting group sends that group's supplier and warehouse with the scan", async () => {
  const calls = mockApi();
  render(<ReceivingPage />);
  fireEvent.click(await screen.findByRole("button", { name: "По УПД: ООО «Элитан»" }));
  fireEvent.change(await screen.findByLabelText("Файл УПД"), { target: { files: [new File(["%PDF"], "upd.pdf")] } });
  await screen.findByRole("heading", { name: "Поставка: ООО «Элитан»" });

  expect(calls.find((call) => call.path === "/api/receiving/upd/proposal")?.body).toMatchObject({ warehouse: "ЦАР", supplier: "ООО «Элитан»" });
});

it("«Склад → Поставка»: a scanned УПД awaited in «Приёмка» shows the banner and opens the same pre-filled delivery", async () => {
  mockApi({
    "GET /api/stock": () => json({ lots: [], total: 0, truncated: 0, next_cursor: null }),
    "GET /api/stock/receipts": () => json({ receipts: [] }),
    "GET /api/stock/article-info": () => json({ info: null, places: [], expected: null }),
    "POST /api/stock/receipts/scan": () => json({ id: "j1", status: "done", error: "", recognising: false, scan_file: scan.scan_file, result: scan }),
  });
  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: "+ Внести позиции" }));
  fireEvent.change(await screen.findByLabelText("Файл УПД"), { target: { files: [new File(["%PDF"], "upd.pdf")] } });

  expect(await screen.findByText(/Эти позиции ожидаются в Приёмке \(2 строки, заказы З-1, З-2\)/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Принять в Приёмке" }));
  const window = await screen.findByRole("dialog", { name: "Принять по УПД" });
  expect(within(window).getByLabelText("По УПД: PH-3 · Разъём PH")).toHaveValue(6);
});

// --- сканер ---------------------------------------------------------------------------------------------------

const SCANNER_PC: ScanAgentInfo = { id: "m-1", pc: "СКЛАД", scanners: [{ id: "s-1", name: "Pantum" }], version: "2.2.0", live: true };
const OFFICE_PC: ScanAgentInfo = { id: "m-2", pc: "ОФИС", scanners: [{ id: "s-9", name: "Canon" }], version: "2.2.0", live: true };
async function openScanStep(agents: ScanAgentInfo[] | null, chosen?: { agent_id: string; scanner_id: string }) {
  const calls = mockApi({ "POST /api/receiving/upd/scan-jobs": () => json({ id: "j9", status: "failed", error: "Нет бумаги" }) });
  vi.spyOn(identityApi, "uiSettings").mockResolvedValue({ views: chosen ? { "scan.device": chosen } : {} });
  vi.spyOn(identityApi, "saveUiSetting").mockResolvedValue(undefined as never);
  const listing = vi.spyOn(warehouseApi, "scanAgents");
  if (agents) listing.mockResolvedValue({ agents }); else listing.mockRejectedValue(new Error("offline"));
  render(<ReceivingPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Принять по УПД" }));
  const window = within(await screen.findByRole("dialog", { name: "Принять по УПД" }));
  await waitFor(() => expect(window.queryByText("Проверяем сканеры…")).toBeNull());
  return { window, calls };
}
const jobs = (calls: Call[]) => calls.filter((call) => call.path === "/api/receiving/upd/scan-jobs");

it("exactly one scanner online and none chosen: «Сканировать» uses it at once, the line names it", async () => {
  const { window, calls } = await openScanStep([SCANNER_PC]);
  const scanKey = window.getByRole("button", { name: "Сканировать" });
  expect(scanKey).toBeEnabled();
  expect(scanKey).toHaveClass("primary");
  expect(window.getByTestId("scan-device")).toHaveTextContent("Сканер: Pantum · СКЛАД — единственный на связи");
  expect(window.queryByRole("button", { name: "Выбрать сканер…" })).toBeNull();
  expect(window.queryByText(/Сканировать нельзя/)).toBeNull();
  fireEvent.click(scanKey);
  await waitFor(() => expect(jobs(calls)).toHaveLength(1)); // без окна выбора
  expect(jobs(calls)[0].body).toEqual({ agent_id: "m-1", target_scanner: "s-1" });
  expect(screen.queryByRole("dialog", { name: "Выбор сканера" })).toBeNull();
});

it("two scanners online, none chosen: «Выбрать сканер…» is the main key, «Сканировать» is off with the reason; the choice turns it on", async () => {
  const { window, calls } = await openScanStep([SCANNER_PC, OFFICE_PC]);
  const scanKey = window.getByRole("button", { name: "Сканировать" });
  expect(scanKey).toBeDisabled();
  expect(scanKey).toHaveAccessibleDescription("Сканировать нельзя: сканер не выбран");
  expect(window.getByRole("button", { name: "Файл…" })).toHaveClass("secondary");
  const choose = window.getByRole("button", { name: "Выбрать сканер…" });
  expect(choose).toHaveClass("primary");
  fireEvent.click(choose);
  fireEvent.click(await screen.findByRole("button", { name: "Pantum · СКЛАД" }));
  expect(jobs(calls)).toHaveLength(0); // выбор сам ничего не сканирует

  await waitFor(() => expect(window.getByRole("button", { name: "Сканировать" })).toBeEnabled());
  expect(window.getByRole("button", { name: "Сканировать" })).toHaveClass("primary");
  expect(window.queryByRole("button", { name: "Выбрать сканер…" })).toBeNull();
  fireEvent.click(window.getByRole("button", { name: "Сканировать" }));
  await waitFor(() => expect(jobs(calls)).toHaveLength(1));
  expect(jobs(calls)[0].body).toEqual({ agent_id: "m-1", target_scanner: "s-1" });
});

it("no scanner in the network: «Файл…» is the main key and the setup guide is still one press away", async () => {
  const { window, calls } = await openScanStep([]);
  expect(window.getByRole("button", { name: "Сканировать" })).toBeDisabled();
  expect(window.getByText(/Сканировать нельзя: сканеров в сети нет/)).toBeInTheDocument();
  expect(window.getByRole("button", { name: "Файл…" })).toHaveClass("primary");
  expect(window.queryByRole("button", { name: "Выбрать сканер…" })).toBeNull();
  vi.spyOn(warehouseApi, "scanAgentInstallToken").mockRejectedValue(new Error("нет"));
  fireEvent.click(window.getByRole("button", { name: "Как подключить сканер" }));
  expect(await screen.findByRole("dialog", { name: "Установка сканера" })).toBeInTheDocument();
  expect(jobs(calls)).toHaveLength(0); // ссылка только показывает, как подключить
});

it("the scanner list did not load: the reason says so, a file still works", async () => {
  const { window } = await openScanStep(null);
  expect(window.getByRole("button", { name: "Сканировать" })).toHaveAccessibleDescription(/^Сканировать нельзя: список сканеров недоступен — проверьте связь с ERP/);
  expect(window.getByRole("button", { name: "Сканировать" })).toBeDisabled();
  expect(window.getByRole("button", { name: "Файл…" })).toHaveClass("primary");
  expect(window.getByRole("button", { name: "Как подключить сканер" })).toBeEnabled();
});

it("a chosen scanner: «Сканировать» is the main key, as before", async () => {
  const { window } = await openScanStep([SCANNER_PC], { agent_id: "m-1", scanner_id: "s-1" });
  expect(window.getByRole("button", { name: "Сканировать" })).toBeEnabled();
  expect(window.getByRole("button", { name: "Сканировать" })).toHaveClass("primary");
  expect(window.getByRole("button", { name: "Файл…" })).toHaveClass("secondary");
  expect(window.queryByText(/Сканировать нельзя/)).toBeNull();
});

// --- logic ----------------------------------------------------------------------------------------------------

it("sums quantities without floating noise and takes the invoiced figure in the order's unit", () => {
  expect(sumQuantities(["0.1", "0.2"])).toBe("0.3");
  expect(sumQuantities(["6", "4"])).toBe("10");
  const roll = { ...proposal.rows[0], quantity: "300", unit: "м", invoice_quantity: "3", invoice_unit: "рул." };
  expect(rowQuantity(roll, { ...lines[0], unit: "рул" })).toBe("3");
  expect(rowQuantity(roll, { ...lines[0], unit: "м" })).toBe("300");
});

it("reassigning a shared row takes it off every line it was on", () => {
  const rows = [
    { line: lines[0], ticked: true, document: "10", shares: [{ index: 0, quantity: "10" }] },
    { line: lines[1], ticked: true, document: "8", shares: [{ index: 0, quantity: "5" }, { index: 1, quantity: "3" }] },
    { line: lines[2], ticked: false, document: "", shares: [] },
  ];
  const moved = reassignRow(rows, { ...proposal.rows[0], quantity: "15" }, "l3");
  expect(moved.map((row) => [row.ticked, row.document])).toEqual([[false, ""], [true, "3"], [true, "15"]]);
});

it("the banner names the matched lines and orders; nothing matched — no banner", () => {
  expect(expectedBanner(proposal)).toBe("Эти позиции ожидаются в Приёмке (2 строки, заказы З-1, З-2)");
  expect(expectedBanner({ ...proposal, lines: proposal.lines.map((item) => ({ ...item, rows: [] })) })).toBe("");
  expect(expectedBanner(null)).toBe("");
});

describe("a doubtful quantity of the УПД", () => {
  const MISSING = "В документе 4 строки / 2 440,50 ₽, прочитано 3 / 2 074,00 ₽ — недостающие строки сверьте с документом";
  const doubtfulScan = { ...scan, missing: MISSING, lines: scan.lines.map((item, index) => index === 0 ? { ...item, check: "проверьте количество по документу" } : item) };
  const doubtfulProposal: UpdProposal = {
    ...proposal,
    lines: proposal.lines.map((item, index) => index === 0
      ? { ...item, document_quantity: "", check: true, read_quantity: "10", warnings: ["кол-во × цена ≠ сумма"] } : item),
    rows: proposal.rows.map((row, index) => index === 0 ? { ...row, check: true } : row),
  };
  const open = async () => {
    const calls = mockApi({
      "POST /api/receiving/upd/scan": () => json({ id: "j1", status: "done", error: "", recognising: false, scan_file: scan.scan_file, result: doubtfulScan }),
      "POST /api/receiving/upd/proposal": () => json(doubtfulProposal),
      "POST /api/receiving/upd/accept": (call) => json({ delivery_id: "d1", upd_file: "/f", registry: null,
        lines: (call.body?.lines as { id: string }[]).map((item) => ({ ...lines.find((line) => line.id === item.id)!, status: "Принято", grn: "PPM-01" })) }),
    });
    await scanInReceiving();
    fireEvent.change(screen.getByLabelText("Категория для всех"), { target: { value: "PPM" } });
    return calls;
  };
  const sentLines = (calls: Call[]) => calls.find((call) => call.path === "/api/receiving/upd/accept")?.body?.lines as { id: string; document_quantity: string; fact_quantity: string; read_quantity?: string }[] | undefined;

  it("an unread row says so instead of «не пришло», and asks for the number once it is ticked", async () => {
    mockApi({ "POST /api/receiving/upd/proposal": () => json({ ...proposal,
      lines: proposal.lines.map((item, index) => index === 0 ? { ...item, ticked: false, check: true, document_quantity: "", read_quantity: "", rows: [{ index: 0, quantity: "0" }] } : item),
      rows: proposal.rows.map((row, index) => index === 0 ? { ...row, check: true, quantity: "" } : row) }) });
    await scanInReceiving();
    const row = screen.getByLabelText("Пришло: XH-2P · Разъём XH").closest("tr")!;
    expect(within(row).getByText("кол-во не прочитано")).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Пришло: XH-2P · Разъём XH"));
    expect(within(row).getByText("проверьте количество по документу")).toBeInTheDocument();
    expect(within(row).queryByRole("button", { name: /^Верно/ })).toBeNull();
    expect(screen.getByLabelText("По УПД: XH-2P · Разъём XH")).toHaveValue(null);
  });

  it("is asked for when it was not read at all, never shown as the ordered one — an answer without the marks too", async () => {
    const unread: UpdProposal = { ...proposal,
      lines: proposal.lines.map((item, index) => index === 0 ? { ...item, ticked: true, document_quantity: "", rows: [{ index: 0, quantity: "0" }] } : item) };
    const calls = mockApi({ "POST /api/receiving/upd/proposal": () => json(unread) });
    await scanInReceiving();
    expect(screen.getByLabelText("По УПД: XH-2P · Разъём XH")).toHaveValue(null);
    expect(screen.getByRole("button", { name: "Принять 2 поз." })).toBeDisabled();
    fireEvent.submit(screen.getByLabelText("По УПД: XH-2P · Разъём XH").closest("form")!);
    expect(sentLines(calls)).toBeUndefined();
  });

  it("is marked in the row, holds the delivery back and is never sent by itself", async () => {
    const calls = await open();
    expect((calls.find((call) => call.path === "/api/receiving/upd/proposal")!.body!.lines as { check: string }[]).map((item) => item.check))
      .toEqual(["проверьте количество по документу", "", ""]);
    expect(screen.getByText(MISSING)).toBeInTheDocument();
    const document = screen.getByLabelText("По УПД: XH-2P · Разъём XH");
    expect(document).toHaveValue(null);
    expect(document).toHaveAttribute("placeholder", "10?");
    expect(screen.getByLabelText("Факт: XH-2P · Разъём XH")).toHaveValue(null);
    expect(within(document.closest("tr")!).getByText("проверьте количество по документу")).toBeInTheDocument();
    expect(screen.getByLabelText("По УПД: PH-3 · Разъём PH")).toHaveValue(6);  // an ordinary row stays pre-filled
    const accept = screen.getByRole("button", { name: "Принять 2 поз." });
    expect(accept).toBeDisabled();
    fireEvent.submit(document.closest("form")!);
    expect(sentLines(calls)).toBeUndefined();
  });

  it("goes as confirmed with «Верно»", async () => {
    const calls = await open();
    fireEvent.click(screen.getByRole("button", { name: "Верно, 10 шт: XH-2P · Разъём XH" }));
    fireEvent.click(screen.getByRole("button", { name: "Принять 2 поз." }));
    await waitFor(() => expect(sentLines(calls)).toBeDefined());
    expect(sentLines(calls)!.map((item) => [item.id, item.document_quantity, item.fact_quantity])).toEqual([["l1", "10", "10"], ["l2", "6", "6"]]);
    expect(sentLines(calls)!.map((item) => item.read_quantity)).toEqual(["10", undefined]); // for the journal
  });

  it("goes as typed from the paper, and stays doubtful on another line it is moved to", async () => {
    const calls = await open();
    fireEvent.change(screen.getByLabelText("Позиция приёмки для строки УПД 1"), { target: { value: "l3" } });
    expect(screen.getByLabelText("По УПД: KK-7 · Клемма KK")).toHaveValue(null);
    expect(screen.getByRole("button", { name: "Принять 2 поз." })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("По УПД: KK-7 · Клемма KK"), { target: { value: "8" } });
    fireEvent.click(screen.getByRole("button", { name: "Принять 2 поз." }));
    await waitFor(() => expect(sentLines(calls)).toBeDefined());
    expect(sentLines(calls)!.map((item) => [item.id, item.document_quantity, item.fact_quantity])).toEqual([["l2", "6", "6"], ["l3", "8", "8"]]);
  });

  it("«Верно» is not said by the Enter a scanner ends with", async () => {
    await open();
    const sure = screen.getByRole("button", { name: "Верно, 10 шт: XH-2P · Разъём XH" });
    sure.focus();
    expect(fireEvent.keyDown(sure, { key: "Enter" })).toBe(false); // the browser makes no click of a cancelled key
    expect(screen.getByLabelText("По УПД: XH-2P · Разъём XH")).toHaveValue(null);
    expect(fireEvent.keyDown(sure, { key: " " })).toBe(true);
    fireEvent.click(sure);
    expect(screen.getByLabelText("По УПД: XH-2P · Разъём XH")).toHaveValue(10);
  });

  it("a row taken off its position asks nothing there: the number typed for the position is the storekeeper's own", async () => {
    const calls = await open();
    fireEvent.change(screen.getByLabelText("Позиция приёмки для строки УПД 1"), { target: { value: "" } });
    fireEvent.click(screen.getByLabelText("Пришло: XH-2P · Разъём XH"));
    fireEvent.click(screen.getByRole("button", { name: "Принять 2 поз." }));
    await waitFor(() => expect(sentLines(calls)).toBeDefined());
    expect(sentLines(calls)![0]).toMatchObject({ id: "l1", document_quantity: "10" });
    expect(sentLines(calls)![0].read_quantity).toBeUndefined();
  });
});

describe("a file with unknown characters", () => {
  const remark = "В файле есть знаки без расшифровки (стр. 1, 3) — сверьте количества и цены с документом";
  const answer = (result: object, found: UpdProposal) => mockApi({
    "POST /api/receiving/upd/scan": () => json({ id: "j1", status: "done", error: "", recognising: false, scan_file: "/f", result }),
    "POST /api/receiving/upd/proposal": () => json(found),
  });

  it("says so above the table, once", async () => {
    answer({ ...scan, remark }, proposal);
    await scanInReceiving();
    expect(screen.getAllByText(remark)).toHaveLength(1);
  });

  it("says so where nothing of it is awaited", async () => {
    answer({ ...scan, remark }, { ...proposal, lines: [], rows: [], unmatched: [], matched: 0, orders: [] });
    render(<ReceivingPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Принять по УПД" }));
    fireEvent.change(await screen.findByLabelText("Файл УПД"), { target: { files: [new File(["%PDF"], "upd.pdf", { type: "application/pdf" })] } });
    expect(await screen.findByText(new RegExp(`^${remark.replace(/[()]/g, "\\$&")}\\. В листе ожидания нет позиций`))).toBeInTheDocument();
  });

  it("an answer without the field says nothing", async () => {
    answer(scan, proposal);
    await scanInReceiving();
    expect(screen.queryByText(/расшифровки/)).toBeNull();
  });
});

// --- a hookup wire by its colour (28.12.2026) --------------------------------------------------------------------

const wire = { ...base, article: "НВ-4 600 0,20", unit: "м", ordered_quantity: "500", item_type: "Провод Монтажный" };
const [blackLine, greenLine]: ReceivingLine[] = [
  { ...wire, id: "w1", legacy_id: "SM-1", name: "Провод черный", order_number: "З-1", version: 1 }, { ...wire, id: "w2", legacy_id: "SM-2", name: "Провод зеленый", order_number: "З-2", version: 1 }];
const wireRow = (index: number, colour: string, colors: string[]) => ({ index, article: "НВ-4 600 0,20", name: `Провод ${colour}`, upd_name: `Провод ${colour}`, quantity: "500", unit: "м",
  invoice_quantity: "", invoice_unit: "", lines: [], confidence: "article" as const, wire: true, colors });
/** A green row on the black order, unticked by the server; the green order is open too when `both`. */
const crossed = (both = false): UpdProposal => ({ ...proposal, matched: 0, unmatched: [], orders: ["З-1"], rows: [wireRow(0, "зеленый", ["зелёный"])], lines: [
  { line: blackLine, ticked: false, document_quantity: "500", confidence: "article", by_invoice: false, rows: [{ index: 0, quantity: "500" }], warnings: [], wire: true, colors: ["чёрный"], says: [["заказе", ["чёрный"]]], ticks: true },
  ...(both ? [{ line: greenLine, ticked: false, document_quantity: "", confidence: "" as const, by_invoice: false, rows: [], warnings: [], wire: true, colors: ["зелёный"], says: [["заказе", ["зелёный"]]] as Array<[string, string[]]> }] : [])] });
const ASK = "в УПД — зелёный, в заказе — чёрный — проверьте цвет";
const acceptedLines = (call: Call) => json({ delivery_id: "d1", upd_file: "", registry: null, lines: (call.body?.lines as { id: string }[]).map((item) => ({ ...blackLine, id: item.id, status: "Принято", grn: "PPM-1" })) });

it("a wire of another colour is asked about: one press takes it as ordered, a scanner's Enter and a bare tick do not", async () => {
  const calls = mockApi({ "POST /api/receiving/upd/proposal": () => json(crossed()), "POST /api/receiving/upd/accept": acceptedLines });
  await scanInReceiving();
  const black = "НВ-4 600 0,20 · Провод черный";
  expect(screen.getByText(ASK)).toBeInTheDocument();
  expect(screen.getByLabelText(`Пришло: ${black}`)).not.toBeChecked();
  expect(screen.getByLabelText(`Пришло: ${black}`).closest("tr")).not.toHaveClass("off"); // the question is not dimmed as a line that did not come
  expect(screen.getByText(/проверьте цвет провода у/)).toHaveTextContent("проверьте цвет провода у 1");
  fireEvent.click(screen.getByLabelText(`Пришло: ${black}`)); // the tick alone answers nothing
  expect(screen.getByRole("button", { name: "Принять 1 поз." })).toBeDisabled();
  expect(screen.getByText(/проверьте цвет провода у/)).toBeInTheDocument();
  const yes = screen.getByRole("button", { name: `Пришёл чёрный — верно: ${black}` });
  yes.focus();
  for (const key of "4601234") fireEvent.keyDown(yes, { key });
  expect(fireEvent.keyDown(yes, { key: "Enter" })).toBe(false);
  expect(screen.getByText(ASK)).toBeInTheDocument();
  fireEvent.click(yes);
  expect(screen.queryByText(ASK)).toBeNull();
  fireEvent.change(screen.getByLabelText(`Категория ГРН: ${black}`), { target: { value: "PPM" } });
  fireEvent.click(screen.getByRole("button", { name: "Принять 1 поз." }));
  await waitFor(() => expect(calls.some((call) => call.path === "/api/receiving/upd/accept")).toBe(true));
  expect((calls.find((call) => call.path === "/api/receiving/upd/accept")!.body!.lines as unknown[])[0]).toMatchObject({
    id: "w1", confirm_color: true, confirm_size: false, upd_rows: [{ article: "НВ-4 600 0,20", name: "Провод зеленый" }] });
});

it("the row laid on the order of its own colour is asked about no more; laid on another one — asked again", async () => {
  mockApi({ "POST /api/receiving/upd/proposal": () => json(crossed(true)) });
  await scanInReceiving();
  const target = screen.getByLabelText("Позиция приёмки для строки УПД 1");
  fireEvent.change(target, { target: { value: "w2" } });
  expect(screen.queryByText(ASK)).toBeNull();
  expect(screen.getByLabelText("Пришло: НВ-4 600 0,20 · Провод зеленый")).toBeChecked();
  fireEvent.change(target, { target: { value: "w1" } });
  expect(screen.getByText(ASK)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /^Пришёл чёрный — верно/ }));
  fireEvent.change(target, { target: { value: "w2" } });
  fireEvent.change(target, { target: { value: "w1" } });
  expect(screen.getByText(ASK)).toBeInTheDocument(); // the answer was about the row that stood there then
});

it("another colour came: «Пересорт» takes the question away, ticks the line and goes without an answer about the colour", async () => {
  const calls = mockApi({ "POST /api/receiving/upd/proposal": () => json(crossed()), "POST /api/receiving/upd/accept": acceptedLines });
  await scanInReceiving();
  const black = "НВ-4 600 0,20 · Провод черный";
  expect(screen.getByText("Пришёл другой цвет — отметьте «Пересорт» или примите через «Склад → Поставка»")).toBeInTheDocument();
  expect(screen.getByLabelText(`Отклонение: ${black}`)).toBeEnabled(); // on an unticked line too: it is the way out
  fireEvent.change(screen.getByLabelText(`Отклонение: ${black}`), { target: { value: "peresort" } });
  expect(screen.queryByText(ASK)).toBeNull();
  expect(screen.getByLabelText(`Пришло: ${black}`)).toBeChecked();
  fireEvent.change(screen.getByLabelText(`Отклонение: ${black}`), { target: { value: "none" } });
  expect(screen.getByText(ASK)).toBeInTheDocument(); // the reel stays — asked again
  fireEvent.change(screen.getByLabelText(`Отклонение: ${black}`), { target: { value: "peresort" } });
  fireEvent.change(screen.getByLabelText(`Категория ГРН: ${black}`), { target: { value: "PPM" } });
  fireEvent.click(screen.getByRole("button", { name: "Принять 1 поз." }));
  await waitFor(() => expect(calls.some((call) => call.path === "/api/receiving/upd/accept")).toBe(true));
  const [sent] = calls.find((call) => call.path === "/api/receiving/upd/accept")!.body!.lines as Record<string, unknown>[];
  expect(sent).toMatchObject({ id: "w1", deviation: "peresort" });
  expect(sent).not.toHaveProperty("confirm_color");
  expect(sent).toMatchObject({ confirm_size: false }); // nothing was answered
});

it("«Пересорт» takes back «the ordered colour came»: with «—» again the question is there again", async () => {
  mockApi({ "POST /api/receiving/upd/proposal": () => json(crossed()) });
  await scanInReceiving();
  fireEvent.click(screen.getByRole("button", { name: /^Пришёл чёрный — верно/ }));
  expect(screen.queryByText(ASK)).toBeNull();
  const deviation = screen.getByLabelText("Отклонение: НВ-4 600 0,20 · Провод черный");
  fireEvent.change(deviation, { target: { value: "peresort" } });
  fireEvent.change(deviation, { target: { value: "none" } });
  expect(screen.getByText(ASK)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Принять 1 поз." })).toBeDisabled();
});

it("a lot whose name has no colour: the button says so, the hint says where the colour can be written", async () => {
  const plain = crossed();
  plain.lines[0] = { ...plain.lines[0], colors: undefined, says: [["заказе", []]] };
  mockApi({ "POST /api/receiving/upd/proposal": () => json(plain) });
  await scanInReceiving();
  expect(screen.getByText("в УПД — зелёный, в заказе цвет не указан — проверьте цвет")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Принять без цвета в названии/ })).toBeEnabled();
  expect(screen.getByText(/во «Входном контроле»: «Паспорт и масса» → «Наименование по УПД»$/)).toBeInTheDocument();
  expect(screen.queryByText(/отметьте «Пересорт»/)).toBeNull();
});

it("another colour came: the УПД row taken off the line leaves nothing to ask and nothing to accept", async () => {
  mockApi({ "POST /api/receiving/upd/proposal": () => json(crossed()) });
  await scanInReceiving();
  fireEvent.change(screen.getByLabelText("Позиция приёмки для строки УПД 1"), { target: { value: "" } });
  expect(screen.queryByText(ASK)).toBeNull();
  expect(screen.getByLabelText("Пришло: НВ-4 600 0,20 · Провод черный")).not.toBeChecked();
});

it("a wire of two colours is confirmed as ordered; the answer falls when any row leaves the line", async () => {
  const two = crossed();
  two.rows = [wireRow(0, "черный/красный", ["чёрный", "красный"]), wireRow(1, "зеленый", ["зелёный"])];
  two.lines[0] = { ...two.lines[0], colors: ["чёрный", "красный"], says: [["заказе", ["чёрный", "красный"]]], rows: [{ index: 0, quantity: "250" }, { index: 1, quantity: "250" }] };
  mockApi({ "POST /api/receiving/upd/proposal": () => json(two) });
  await scanInReceiving();
  fireEvent.click(screen.getByRole("button", { name: /^Верно: как в заказе/ }));
  expect(screen.getByText("провод — как в заказе")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Позиция приёмки для строки УПД 2"), { target: { value: "" } });
  expect(screen.getByRole("button", { name: /^Верно: как в заказе/ })).toBeEnabled();
  fireEvent.click(screen.getByRole("button", { name: /^Верно: как в заказе/ }));
  fireEvent.click(screen.getByRole("button", { name: /^изменить/ }));
  expect(screen.getByText(/проверьте цвет$/)).toBeInTheDocument();
});

it("the lot's own name is shown when it is not the order's: the invoice says green under a black order", async () => {
  const billed = crossed();
  billed.rows = [wireRow(0, "черный", ["чёрный"])];
  billed.lines[0] = { ...billed.lines[0], line: { ...blackLine, document_name: "Пров. монт. зеленый" }, colors: ["зелёный"], says: [["заказе", ["чёрный"]], ["счёте", ["зелёный"]]] };
  mockApi({ "POST /api/receiving/upd/proposal": () => json(billed) });
  await scanInReceiving();
  expect(screen.getByText("в УПД — чёрный, в заказе — чёрный, в счёте — зелёный — проверьте цвет")).toBeInTheDocument();
  expect(screen.getByText("партия: Пров. монт. зеленый")).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: /^Пришёл/ }).map((item) => item.textContent!.split(":")[0])).toEqual(["Пришёл зелёный — верно"]);
});

it("the answer about the colour does not tick a line held back by something else", async () => {
  const held = crossed();
  held.lines[0] = { ...held.lines[0], ticks: false, warnings: ["В УПД 5 бухта, в заказе м — проверьте количество"] };
  mockApi({ "POST /api/receiving/upd/proposal": () => json(held) });
  await scanInReceiving();
  fireEvent.click(screen.getByRole("button", { name: /^Пришёл чёрный — верно/ }));
  expect(screen.queryByText(ASK)).toBeNull();
  expect(screen.getByLabelText("Пришло: НВ-4 600 0,20 · Провод черный")).not.toBeChecked();
});

// --- another series or size -----------------------------------------------------------------------------------------

const OTHER_SIZE = "в УПД — НВ-4 0,20, в заказе — НВ-4 0,35 — проверьте размер";
/** «0,20» on an order for «0,35», unticked by the server; the order for «0,20» is open too when `both`. */
const wrongSize = (both = false, colour = "черный"): UpdProposal => ({ ...crossed(), rows: [{ ...wireRow(0, colour, [colour === "черный" ? "чёрный" : "зелёный"]), mark: "НВ-4 0,20" }], lines: [
  { ...crossed().lines[0], mark: "НВ-4 0,35", another_wire: { "НВ-4 0,20": OTHER_SIZE } },
  ...(both ? [{ ...crossed(true).lines[1], line: { ...greenLine, name: "Провод черный 0,20" }, colors: ["чёрный"], says: [["заказе", ["чёрный"]]] as Array<[string, string[]]>, mark: "НВ-4 0,20" }] : [])] });

it("another size is asked about; one press answers it, the server hears both answers", async () => {
  const calls = mockApi({ "POST /api/receiving/upd/proposal": () => json(wrongSize()), "POST /api/receiving/upd/accept": acceptedLines });
  await scanInReceiving();
  const title = "НВ-4 600 0,20 · Провод черный";
  expect(screen.getByText(OTHER_SIZE)).toBeInTheDocument();
  expect(screen.getByText(/проверьте провод у/)).toBeInTheDocument();
  expect(screen.getByText(/^Пришёл другой провод — отметьте «Пересорт»/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: `Пришёл НВ-4 0,35 — верно: ${title}` }));
  expect(screen.queryByText(OTHER_SIZE)).toBeNull();
  fireEvent.change(screen.getByLabelText(`Категория ГРН: ${title}`), { target: { value: "PPM" } });
  fireEvent.click(screen.getByRole("button", { name: "Принять 1 поз." }));
  await waitFor(() => expect(calls.some((call) => call.path === "/api/receiving/upd/accept")).toBe(true));
  expect((calls.find((call) => call.path === "/api/receiving/upd/accept")!.body!.lines as unknown[])[0]).toMatchObject({ confirm_size: true });
  expect((calls.find((call) => call.path === "/api/receiving/upd/accept")!.body!.lines as unknown[])[0]).not.toHaveProperty("confirm_color"); // it was not asked
});

it("another size and another colour are one question with one answer; the row laid on its own size is not asked about", async () => {
  mockApi({ "POST /api/receiving/upd/proposal": () => json(wrongSize(true, "зеленый")) });
  await scanInReceiving();
  expect(screen.getByText(`${OTHER_SIZE}; ${ASK}`)).toBeInTheDocument();
  expect(screen.getAllByRole("button", { name: /^Верно: как в заказе/ })).toHaveLength(1);
  cleanup();
  vi.restoreAllMocks();
  mockApi({ "POST /api/receiving/upd/proposal": () => json(wrongSize(true)) });
  await scanInReceiving();
  const target = screen.getByLabelText("Позиция приёмки для строки УПД 1");
  fireEvent.change(target, { target: { value: "w2" } });
  expect(screen.queryByText(/проверьте размер/)).toBeNull();
  fireEvent.change(target, { target: { value: "w1" } });
  expect(screen.getByText(OTHER_SIZE)).toBeInTheDocument();
});

type Says = Array<[string, string[]]>;
it.each<[string[], string[], Says, string]>([ // the same table as `test_the_question_by_the_colours`
  [["зелёный"], ["зелёный"], [["заказе", ["зелёный"]]], ""],
  [["зелёный"], ["чёрный"], [["заказе", ["чёрный"]]], ASK],
  [[], ["чёрный"], [["заказе", ["чёрный"]]], "в УПД цвет не указан, в заказе — чёрный — проверьте цвет"],
  [["чёрный"], [], [["заказе", []]], "в УПД — чёрный, в заказе цвет не указан — проверьте цвет"],
  [[], [], [["заказе", []]], ""],
  [["чёрный", "красный"], ["чёрный", "красный"], [["заказе", ["чёрный", "красный"]]], "в УПД — чёрный, красный, в заказе — чёрный, красный — проверьте цвет"],
  [["чёрный"], ["зелёный"], [["заказе", ["чёрный"]], ["счёте", ["зелёный"]]], "в УПД — чёрный, в заказе — чёрный, в счёте — зелёный — проверьте цвет"],
  [["чёрный"], [], [["заказе", ["чёрный"]], ["счёте", []]], "в УПД — чёрный, в заказе — чёрный, в счёте цвет не указан — проверьте цвет"],
  [["чёрный"], ["чёрный"], [["заказе", []], ["счёте", ["чёрный"]]], ""],
  [["зелёный"], ["зелёный"], [["артикуле", ["чёрный"]], ["заказе", ["зелёный"]]], "в УПД — зелёный, в артикуле — чёрный, в заказе — зелёный — проверьте цвет"],
])("the question by the colours: УПД %j, the lot %j, the order %j", (printed, lot, says, question) => {
  const row = { colors: lot, says, shares: [{ index: 0, quantity: "1", colors: printed }] };
  expect(colorQuestion({ ...row, wire: true })).toBe(question);
  expect(colorQuestion(row)).toBe(""); // no wire on either side
  expect(colorQuestion({ ...row, wire: true, color_checked: true })).toBe("");
  expect(colorQuestion({ ...row, wire: true, deviation: "peresort" })).toBe(""); // the reel goes back
  expect(colorQuestion({ ...row, wire: true, deviation: "brak" })).toBe(question);
});
