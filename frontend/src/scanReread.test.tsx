import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ReceivingPage } from "./ReceivingPage";
import { WarehousePage } from "./WarehousePage";
import type { Principal, ReceivingLine, UpdProposal } from "./api";
import { forgetPersonalViews } from "./personalViews";
import { setRightsPrincipal } from "./rights";
import { forgetScanDevice } from "./ScanAgent";
import { forgetUnanswered, rereadResult, scanTrouble, type ReadScan } from "./scanReread";

const FILE = "/api/stock/receipts/files/f-1";
const REREAD = "/api/stock/receipts/scan-reread";

function reading(lines: Array<[string, string]>, extra: Partial<ReadScan> = {}, recognised: Partial<ReadScan["recognised"]> = {}): ReadScan {
  return {
    scan_file: FILE, note: "",
    recognised: { supplier: "ООО «Ромашка»", inn: "", upd_number: "771", upd_date: "2026-12-20", invoice_number: "", invoice_date: "", ...recognised },
    lines: lines.map(([article, quantity]) => ({ article, name: `Разъём ${article}`, quantity, unit: "шт" })),
    ...extra,
  };
}
const NOT_READ = reading([], {
  note: "Текст не распознан — заполните вручную. Модель распознавания не ответила: время ответа вышло",
  failure: { reason: "время ответа вышло", causes: [{ reason: "время ответа вышло" }] },
}, { supplier: "", upd_number: "", upd_date: "" });
const job = (result: ReadScan | null, id = "j1") => ({ id, status: "done", error: "", recognising: !result, scan_file: result?.scan_file ?? FILE, result });
const again = (lines: Array<[string, string]>, shown: "old" | "new", rows: number, before: number, extra: Partial<ReadScan> = {}) =>
  job(reading(lines, { reread: { shown, rows, rows_before: before }, ...extra }), "j2");

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

type Call = { path: string; method: string; body: Record<string, unknown> | null };
type Handlers = Record<string, (call: Call) => Response | Promise<Response> | undefined>;

const line: ReceivingLine = {
  id: "l1", legacy_id: "SM-1", status: "В пути", version: 1, warehouse: "ЦАР", article: "XH-2P", series: "", name: "Разъём XH",
  item_type: "Разъём", purpose: "FRX.001", supplier: "ООО «Ромашка»", ordered_quantity: "10", unit: "шт", order_number: "З-1",
  expected_arrival: "2026-12-28", quality_document_required: false, shipping_document_url: null, quality_document_url: null,
  document_quantity: null, fact_quantity: null, expiry_date: null, disposition: null, verdict: null, nonconformities: [],
  accepted_quantity: null, backorder_quantity: "0", grn: null, package: "", storage_location: null, inspector: null,
  warehouse_event_emitted: false, inspected_on: null,
};
/** The waiting list takes what the reading says for «XH-2P»; a reading without it finds nothing. */
function proposalFor(body: Record<string, unknown> | null): UpdProposal {
  const rows = (body?.lines ?? []) as Array<{ article: string; quantity: string }>;
  const found = rows.find((row) => row.article === "XH-2P");
  return {
    supplier: "ООО «Ромашка»", warehouse: "ЦАР", other_warehouses: [], invoice_numbers: [], matched: found ? 1 : 0, orders: ["З-1"], unmatched: [],
    lines: found ? [{ line, ticked: true, document_quantity: found.quantity, confidence: "article", by_invoice: false, rows: [{ index: 0, quantity: found.quantity }], warnings: [] }] : [],
    rows: found ? [{ index: 0, article: "XH-2P", name: "Разъём XH-2P", upd_name: "Разъём XH-2P", quantity: found.quantity, unit: "шт", invoice_quantity: "", invoice_unit: "", lines: ["l1"], confidence: "article" }] : [],
  };
}

function mockApi(handlers: Handlers = {}) {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const call: Call = { path, method: init?.method ?? "GET", body: typeof init?.body === "string" ? JSON.parse(init.body) : null };
    calls.push(call);
    const custom = handlers[`${call.method} ${path.split("?")[0]}`]?.(call);
    if (custom) return custom;
    if (path.includes("/acceptances/")) return json({ detail: "нет" }, 404);
    if (path === "/api/auth/ui-settings") return json({ views: {} });
    if (path === "/api/stock/scan/agents") return json({ agents: [] });
    if (path.split("?")[0] === "/api/stock") return json({ lots: [], total: 0, truncated: 0, next_cursor: null });
    if (path.startsWith("/api/stock/article-info")) return json({ info: null, places: [], expected: null });
    if (path.startsWith("/api/stock/receipts?")) return json({ receipts: [] });
    if (path === "/api/stock/rack-layout") return json({ layout: { racks: 32, shelves: 26, perRack: {} } });
    if (path.startsWith("/api/stock/places?")) return json({ warehouse: "ЦАР", shelf: "1F", occupied: [], next_number: 1 });
    if (path === "/api/receiving" || path.startsWith("/api/receiving?")) return json({ lines: [line], next_cursor: null });
    if (path === "/api/receiving/upd/proposal") return json(proposalFor(call.body));
    if (path.startsWith("/api/warehouse") || path.startsWith("/api/purchasing")) return json({});
    throw new Error(`Unexpected request: ${call.method} ${path}`);
  });
  return calls;
}
const posted = (calls: Call[]) => calls.filter((call) => call.path === REREAD);
const upload = (name = "upd.pdf") => fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: [new File(["x"], name, { type: "application/pdf" })] } });
const key = () => screen.getByRole("button", { name: "Прочитать заново" });
const cell = (label: string, row = 1) => screen.getByLabelText(`${label}, строка ${row}`) as HTMLInputElement;
const who = (permissions: Record<string, string>) => setRightsPrincipal({ user: { id: "u" }, roles: [], permissions } as unknown as Principal);

async function openSupply(handlers: Handlers) {
  const calls = mockApi(handlers);
  render(<WarehousePage />);
  fireEvent.click(await screen.findByRole("button", { name: "+ Внести позиции" }));
  await screen.findByRole("dialog", { name: "Поставка" });
  return calls;
}
const uploaded = (answer: ReadScan): Handlers => ({ "POST /api/stock/receipts/scan": () => json(job(answer)) });

beforeEach(() => { forgetPersonalViews(); forgetScanDevice(); forgetUnanswered(); window.sessionStorage.clear(); });
afterEach(() => {
  cleanup(); setRightsPrincipal(null); vi.useRealTimers(); vi.restoreAllMocks(); forgetPersonalViews(); forgetScanDevice();
  window.localStorage.clear(); window.sessionStorage.clear();
});

it("says why a reading is not whole and what came of another one, also from an older answer", () => {
  expect(scanTrouble(NOT_READ)).toBe("Текст не распознан — заполните вручную. Модель распознавания не ответила: время ответа вышло");
  expect(scanTrouble(reading([], { note: "УПД не удалось распознать — заполните вручную", failure: { reason: "ошибка сервера при чтении" } })))
    .toBe("УПД не удалось распознать — заполните вручную. Причина: ошибка сервера при чтении");
  expect(scanTrouble(reading([["A", "1"]], { failure: { causes: [{ reason: "не прочитаны стр. 2 из 3" }] } })))
    .toBe("Прочитано не всё: не прочитаны стр. 2 из 3");
  // an older answer has no `failure`: rows — nothing to say; no rows — its note is the reason
  expect(scanTrouble(reading([["A", "1"]], { note: "Строки прочитаны со скана (1)" }))).toBe("");
  expect(scanTrouble(reading([], { note: "Текст не распознан — заполните вручную" }))).toBe("Текст не распознан — заполните вручную");
  expect(scanTrouble(reading([]))).toBe("");
  expect(scanTrouble(reading([["A", "1"]], { note: "Прочитать заново лучше не получилось (строк стало меньше: 0, было 1)", reread: { shown: "old", rows: 0, rows_before: 1 } })))
    .toBe("Прочитать заново лучше не получилось (строк стало меньше: 0, было 1)");
  expect(rereadResult(reading([["A", "1"], ["B", "2"]]), false).text).toBe("Прочитано заново: 2 строки");
  expect(rereadResult(reading([["A", "1"]]), true).text).toBe("Дочитано прежнее чтение: 1 строка");
});

it("an unread scan says why; one press — one request, the rows come into the form", async () => {
  const calls = await openSupply({ ...uploaded(NOT_READ), [`POST ${REREAD}`]: () => json(again([["XH-2P", "10"], ["PH-3", "6"]], "new", 2, 0)) });
  upload();
  expect(await screen.findByText(/Модель распознавания не ответила: время ответа вышло/)).toBeInTheDocument();
  expect(screen.queryByText("Повторное чтение запускает кладовщик")).toBeNull();
  const button = key();
  act(() => { fireEvent.click(button); fireEvent.click(button); });
  expect(await screen.findByText("Прочитано заново: 2 строки (было 0)")).toBeInTheDocument();
  expect(posted(calls)).toHaveLength(1);
  expect(posted(calls)[0].body).toEqual({ file: FILE });
  expect(cell("Артикул", 1)).toHaveValue("XH-2P");
  expect(cell("Кол-во", 2)).toHaveValue("6");
  expect(screen.getByLabelText("№ УПД *")).toHaveValue("771");
  expect(screen.queryByText(/Модель распознавания не ответила/)).toBeNull();
});

it("a better reading takes the place of untouched rows only: typed values and hand rows stay, no row twice", async () => {
  const first = reading([["XH-2P", "1"], ["PH-3", "6"]], {}, { upd_number: "77I" });
  await openSupply({ ...uploaded(first), [`POST ${REREAD}`]: () => json(again([["XH-2P", "10"], ["PH-3", "60"], ["KK-7", "2"]], "new", 3, 2)) });
  upload();
  await waitFor(() => expect(cell("Артикул", 2)).toHaveValue("PH-3"));
  fireEvent.change(cell("Место", 1), { target: { value: "1F4" } }); // the first row is the storekeeper's now
  fireEvent.change(cell("Артикул", 3), { target: { value: "KK-7" } }); // typed by hand
  fireEvent.change(cell("Кол-во", 3), { target: { value: "3" } });
  fireEvent.click(key());
  expect(await screen.findByText("Прочитано заново: 3 строки (было 2). Строки с вашим вводом не заменены (2) — сверьте их с документом, нет ли повторов")).toBeInTheDocument();
  expect([cell("Артикул", 1).value, cell("Кол-во", 1).value, cell("Место", 1).value]).toEqual(["XH-2P", "1", "1F4"]);
  expect([cell("Артикул", 2).value, cell("Кол-во", 2).value]).toEqual(["KK-7", "3"]);
  expect([cell("Артикул", 3).value, cell("Кол-во", 3).value]).toEqual(["PH-3", "60"]);
  expect(cell("Артикул", 4)).toHaveValue("");
  expect(screen.getByLabelText("№ УПД *")).toHaveValue("771"); // what the old reading put there gives way
});

it("a header field typed by hand is not replaced", async () => {
  await openSupply({ ...uploaded(reading([["XH-2P", "1"]], {}, { upd_number: "77I" })), [`POST ${REREAD}`]: () => json(again([["XH-2P", "10"]], "new", 1, 1)) });
  upload();
  await waitFor(() => expect(screen.getByLabelText("№ УПД *")).toHaveValue("77I"));
  fireEvent.change(screen.getByLabelText("№ УПД *"), { target: { value: "5" } });
  fireEvent.click(key());
  await screen.findByText("Прочитано заново: 1 строка (было 1)");
  expect(screen.getByLabelText("№ УПД *")).toHaveValue("5");
  expect(cell("Кол-во", 1)).toHaveValue("10");
});

it("a reading that is not better leaves the table as it is and says so", async () => {
  await openSupply({ ...uploaded(reading([["XH-2P", "10"]])), [`POST ${REREAD}`]: () => json(again([["XH-2P", "10"]], "old", 0, 1)) });
  upload();
  await waitFor(() => expect(cell("Артикул", 1)).toHaveValue("XH-2P"));
  fireEvent.click(key());
  expect(await screen.findByText("Новое чтение не лучше прежнего — оставлено прежнее: 1 строка")).toBeInTheDocument();
  expect(cell("Артикул", 1)).toHaveValue("XH-2P");
  expect(cell("Артикул", 2)).toHaveValue("");
});

it("a delivery already being accepted: nothing of the reading goes into the form", async () => {
  await openSupply({ ...uploaded(NOT_READ), [`POST ${REREAD}`]: () => json(again([["XH-2P", "10"]], "new", 1, 0, { settled: true })) });
  upload();
  await screen.findByText(/Модель распознавания не ответила/);
  fireEvent.change(cell("Артикул", 1), { target: { value: "HAND" } });
  fireEvent.click(key());
  expect(await screen.findByText("Поставка уже принимается — чтение в неё не записано")).toBeInTheDocument();
  expect(cell("Артикул", 1)).toHaveValue("HAND");
  expect(cell("Артикул", 2)).toHaveValue("");
});

it("an upload answered as settled lays nothing into the form and says so", async () => {
  await openSupply(uploaded(reading([["XH-2P", "10"]], { settled: true })));
  upload();
  expect(await screen.findByText("Поставка уже принимается — чтение в неё не записано")).toBeInTheDocument();
  expect(cell("Артикул", 1)).toHaveValue("");
  expect(screen.getByRole("link", { name: "открыть" })).toHaveAttribute("href", FILE);
});

it.each([
  [404, "Скан не найден — загрузите его заново", "Скан не найден — загрузите его заново"],
  [422, "Заново читается только скан УПД (PDF, JPG, PNG) — загрузите его через «Файл…»", "Заново читается только скан УПД (PDF, JPG, PNG) — загрузите его через «Файл…»"],
  [409, "Этот скан сейчас читается — подождите ответа", "Этот скан уже читается — подождите минуту и нажмите «Прочитать заново»"],
])("a refusal %s is said in words and the button stays", async (status, detail, shown) => {
  await openSupply({ ...uploaded(NOT_READ), [`POST ${REREAD}`]: () => json({ detail }, status) });
  upload();
  await screen.findByText(/Модель распознавания не ответила/);
  fireEvent.click(key());
  expect(await screen.findByText(shown)).toBeInTheDocument();
  expect(key()).toBeEnabled();
});

it("an unanswered earlier job is asked first and its answer shown — no paid reading; the next press is one", async () => {
  let polls = 0;
  const calls = await openSupply({
    "POST /api/stock/receipts/scan": () => json(job(null)),
    "GET /api/stock/receipts/scan-jobs/j1": () => {
      polls += 1;
      if (polls === 1) return json({ detail: "Сервер перезапускается" }, 500);
      return polls === 2 ? json(job(null)) : json(job(reading([["XH-2P", "10"]])));
    },
    [`POST ${REREAD}`]: () => json(again([["XH-2P", "10"]], "old", 0, 1)),
  });
  upload();
  await screen.findByText("Сервер перезапускается", {}, { timeout: 4000 });
  expect(screen.getByRole("link", { name: "открыть" })).toHaveAttribute("href", FILE);
  fireEvent.click(key());
  expect(await screen.findByText(/Читаю… до 4 минут/)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Файл…" })).toBeDisabled();
  expect(await screen.findByText("Дочитано прежнее чтение: 1 строка", {}, { timeout: 4000 })).toBeInTheDocument();
  expect(posted(calls)).toHaveLength(0);
  expect(cell("Артикул", 1)).toHaveValue("XH-2P");
  expect(screen.queryByText("Сервер перезапускается")).toBeNull();
  fireEvent.click(key());
  await screen.findByText("Новое чтение не лучше прежнего — оставлено прежнее: 1 строка");
  expect(posted(calls)).toHaveLength(1);
}, 15000);

it("the wait says how long it goes and ends after 4 minutes", async () => {
  const calls = await openSupply({
    ...uploaded(NOT_READ), [`POST ${REREAD}`]: () => json(job(null, "j2")), "GET /api/stock/receipts/scan-jobs/j2": () => json(job(null, "j2")),
  });
  upload();
  await screen.findByText(/Модель распознавания не ответила/);
  vi.useFakeTimers({ shouldAdvanceTime: true });
  fireEvent.click(key());
  await act(() => vi.advanceTimersByTimeAsync(65_000));
  expect(screen.getByText(/Читаю… до 4 минут/).textContent).toContain("прошло 1:0");
  await act(() => vi.advanceTimersByTimeAsync(180_000));
  expect(screen.getByText("Ответа нет 4 минуты. «Прочитать заново» сначала проверит, не дочитал ли сервер")).toBeInTheDocument();
  expect(screen.queryByText(/Читаю…/)).toBeNull();
  const asked = calls.filter((call) => call.path.endsWith("/scan-jobs/j2")).length;
  await act(() => vi.advanceTimersByTimeAsync(10_000));
  expect(calls.filter((call) => call.path.endsWith("/scan-jobs/j2"))).toHaveLength(asked);
}, 30000);

it("«Не ждать» and a closed window: a late answer is not applied and nothing more is asked", async () => {
  let release: (response: Response) => void = () => undefined;
  const calls = await openSupply({ ...uploaded(NOT_READ), [`POST ${REREAD}`]: () => new Promise<Response>((resolve) => { release = resolve; }) });
  upload();
  await screen.findByText(/Модель распознавания не ответила/);
  fireEvent.click(key());
  fireEvent.click(await screen.findByRole("button", { name: "Не ждать" }));
  await act(async () => { release(json(again([["LATE", "1"]], "new", 1, 0))); await Promise.resolve(); });
  expect(cell("Артикул", 1)).toHaveValue("");
  expect(screen.queryByText(/Прочитано заново/)).toBeNull();
  expect(key()).toBeEnabled();

  forgetUnanswered();
  fireEvent.click(key());
  cleanup();
  const before = calls.length;
  release(json(job(null, "j3")));
  await new Promise((resolve) => window.setTimeout(resolve, 1800));
  expect(calls).toHaveLength(before);
});

it("a late answer does not land in the delivery opened meanwhile", async () => {
  let release: (response: Response) => void = () => undefined;
  const other = { id: "r9", version: 1, warehouse: "ЦАР", supplier: "Другой", invoice_number: "", invoice_date: null, upd_number: "9",
    upd_date: null, purpose: "Склад", scan_file: "", created_at: "2026-12-20T10:00:00", created_by: "u", lots_count: 0 };
  await openSupply({
    ...uploaded(NOT_READ), [`POST ${REREAD}`]: () => new Promise<Response>((resolve) => { release = resolve; }),
    "GET /api/stock/receipts": () => json({ receipts: [other] }),
    "GET /api/stock/receipts/r9": () => json({ receipt: other, lots: [] }),
  });
  upload();
  await screen.findByText(/Модель распознавания не ответила/);
  fireEvent.click(key());
  fireEvent.click(screen.getByRole("button", { name: "Продолжить поставку (1)" }));
  fireEvent.click(screen.getByRole("button", { name: /^Продолжить: Другой/ }));
  await waitFor(() => expect(screen.getByLabelText("Поставщик")).toHaveValue("Другой"));
  await act(async () => { release(json(again([["LATE", "1"]], "new", 1, 0))); await Promise.resolve(); });
  expect(cell("Артикул", 1)).toHaveValue("");
  expect(screen.queryByText(/Прочитано заново|Читаю…/)).toBeNull();
});

it("a sheet that did not arrive is read again and glued to the one before it", async () => {
  const second = "/api/stock/receipts/files/f-2";
  const merged = "/api/stock/receipts/files/f-12";
  let uploads = 0;
  const calls = await openSupply({
    "POST /api/stock/receipts/scan": () => {
      uploads += 1;
      return json(uploads === 1 ? job(reading([["XH-2P", "10"]]))
        : { id: "s2", status: "failed", error: "Не удалось распознать УПД", result: null, scan_file: second });
    },
    [`POST ${REREAD}`]: () => json(job(reading([["PH-3", "6"]], { scan_file: second, reread: { shown: "new", rows: 1, rows_before: 0 } }), "j2")),
    "POST /api/stock/receipts/scan-merge": () => json(job(reading([["XH-2P", "10"], ["PH-3", "6"]], { scan_file: merged }), "m1")),
  });
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: [new File(["x"], "1.pdf", { type: "application/pdf" }), new File(["y"], "2.pdf", { type: "application/pdf" })] } });
  await screen.findByText("Не удалось распознать УПД");
  fireEvent.click(key());
  await screen.findByText("Прочитано заново: 1 строка (было 0)");
  expect(posted(calls)[0].body).toEqual({ file: second });
  expect(calls.find((call) => call.path.endsWith("/scan-merge"))?.body).toEqual({ files: [FILE, second] });
  expect([cell("Артикул", 1).value, cell("Артикул", 2).value, cell("Артикул", 3).value]).toEqual(["XH-2P", "PH-3", ""]);
  expect(screen.getByRole("link", { name: "открыть" })).toHaveAttribute("href", merged);
});

it("a second sheet that ran out of time does not take the place of the first one's file", async () => {
  const second = "/api/stock/receipts/files/f-2";
  let uploads = 0;
  await openSupply({
    "POST /api/stock/receipts/scan": () => {
      uploads += 1;
      return json(uploads === 1 ? job(reading([["XH-2P", "10"]])) : { ...job(null, "s2"), scan_file: second });
    },
    "GET /api/stock/receipts/scan-jobs/s2": () => json({ ...job(null, "s2"), scan_file: second }),
  });
  vi.useFakeTimers({ shouldAdvanceTime: true });
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: [new File(["x"], "1.pdf", { type: "application/pdf" }), new File(["y"], "2.pdf", { type: "application/pdf" })] } });
  await act(() => vi.advanceTimersByTimeAsync(250_000));
  expect(screen.getByText(/УПД не распознан за 4 мин/)).toBeInTheDocument();
  expect(screen.getByText("не приложен")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "открыть" })).toHaveAttribute("href", second);
  expect(key()).toBeEnabled();
}, 30000);

it("without the scanning right there is no button: the reason and who reads again", async () => {
  who({ warehouse: "edit", scan: "view" });
  await openSupply(uploaded(NOT_READ));
  upload();
  expect(await screen.findByText(/Модель распознавания не ответила/)).toBeInTheDocument();
  expect(screen.getByText("Повторное чтение запускает кладовщик")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Прочитать заново" })).toBeNull();
});

it("a storekeeper with both rights has the button", async () => {
  who({ warehouse: "edit", scan: "edit" });
  await openSupply(uploaded(NOT_READ));
  upload();
  await screen.findByText(/Модель распознавания не ответила/);
  expect(key()).toBeEnabled();
  expect(screen.queryByText("Повторное чтение запускает кладовщик")).toBeNull();
});

// «Принять по УПД»

async function openByUpd(first: ReadScan, handlers: Handlers = {}) {
  localStorage.setItem("erp-table:receiving-v3", JSON.stringify({ hidden: [], sort: null, preset: "" }));
  const calls = mockApi({ "POST /api/receiving/upd/scan": () => json(job(first)), ...handlers });
  render(<ReceivingPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Принять по УПД" }));
  await screen.findByRole("dialog", { name: "Принять по УПД" });
  upload();
  return calls;
}
const byUpdQuantity = () => screen.getByLabelText("По УПД: XH-2P · Разъём XH");
const counted = () => screen.getByLabelText("Факт: XH-2P · Разъём XH");

it("«Принять по УПД»: the reason under the scan, a better reading refills the delivery", async () => {
  const partly = reading([["XH-2P", "1"]], { note: "Модель не прочитала стр. 2", failure: { reason: "не прочитаны стр. 2 из 2" } });
  const calls = await openByUpd(partly, { [`POST ${REREAD}`]: () => json(again([["XH-2P", "10"]], "new", 1, 1)) });
  expect(await screen.findByText("Модель не прочитала стр. 2. Причина: не прочитаны стр. 2 из 2")).toBeInTheDocument();
  expect(byUpdQuantity()).toHaveValue(1);
  fireEvent.click(key());
  expect(await screen.findByText("Прочитано заново: 1 строка (было 1)")).toBeInTheDocument();
  await waitFor(() => expect(byUpdQuantity()).toHaveValue(10));
  expect(posted(calls)).toHaveLength(1);
});

it("«Принять по УПД»: typed values are never replaced — the new reading waits for a yes", async () => {
  await openByUpd(reading([["XH-2P", "1"]]), { [`POST ${REREAD}`]: () => json(again([["XH-2P", "10"]], "new", 1, 1)) });
  await screen.findByRole("heading", { name: "Поставка: ООО «Ромашка»" });
  fireEvent.change(counted(), { target: { value: "7" } });
  fireEvent.click(key());
  await screen.findByText("Прочитано заново: 1 строка (было 1)");
  expect(counted()).toHaveValue(7);
  expect(byUpdQuantity()).toHaveValue(1);
  fireEvent.click(screen.getByRole("button", { name: "Заполнить по новому чтению…" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Заполнить по новому чтению?" })).getByRole("button", { name: "Заполнить заново" }));
  await waitFor(() => expect(byUpdQuantity()).toHaveValue(10));
  expect(counted()).toHaveValue(10);
  expect(screen.queryByRole("button", { name: "Заполнить по новому чтению…" })).toBeNull();
});

it.each([
  ["old", again([["XH-2P", "1"]], "old", 0, 1), "Новое чтение не лучше прежнего — оставлено прежнее: 1 строка"],
  ["settled", again([["XH-2P", "10"]], "new", 1, 1, { settled: true }), "Поставка уже принимается — чтение в неё не записано"],
])("«Принять по УПД»: %s — the delivery stays as it was", async (_name, answer, shown) => {
  await openByUpd(reading([["XH-2P", "1"]]), { [`POST ${REREAD}`]: () => json(answer) });
  await screen.findByRole("heading", { name: "Поставка: ООО «Ромашка»" });
  fireEvent.change(counted(), { target: { value: "7" } });
  fireEvent.click(key());
  expect(await screen.findByText(shown)).toBeInTheDocument();
  expect(counted()).toHaveValue(7);
  expect(byUpdQuantity()).toHaveValue(1);
  expect(screen.queryByRole("button", { name: "Заполнить по новому чтению…" })).toBeNull();
});

it("«Принять по УПД»: nothing read — the reason and the button on the first screen; the reading opens the delivery", async () => {
  await openByUpd(NOT_READ, { [`POST ${REREAD}`]: () => json(again([["XH-2P", "10"]], "new", 1, 0)) });
  expect(await screen.findByText(/Модель распознавания не ответила/)).toBeInTheDocument();
  fireEvent.click(key());
  await screen.findByRole("heading", { name: "Поставка: ООО «Ромашка»" });
  expect(byUpdQuantity()).toHaveValue(10);
  expect(screen.getByText("Прочитано заново: 1 строка (было 0)")).toBeInTheDocument();
});

it("«Принять по УПД»: a reading that did not arrive is read again from the same file", async () => {
  const calls = await openByUpd(NOT_READ, {
    "POST /api/receiving/upd/scan": () => json(job(null)),
    "GET /api/receiving/upd/scan-jobs/j1": () => json({ detail: "Нет связи с сервером" }, 500),
  });
  await screen.findByText("Нет связи с сервером", {}, { timeout: 4000 });
  expect(key()).toBeEnabled();
  // the earlier job is asked first: still refused — said, and no paid reading is started
  fireEvent.click(key());
  await waitFor(() => expect(calls.filter((call) => call.path === "/api/receiving/upd/scan-jobs/j1")).toHaveLength(2));
  expect(posted(calls)).toHaveLength(0);
});

it("«Принять по УПД» with the receiving right only: the reason and the line, no button", async () => {
  who({ receiving: "edit", scan: "edit" });
  await openByUpd(reading([["XH-2P", "1"]], { failure: { reason: "не прочитаны стр. 2 из 2" } }));
  expect(await screen.findByText("Прочитано не всё: не прочитаны стр. 2 из 2")).toBeInTheDocument();
  expect(screen.getByText("Повторное чтение запускает кладовщик")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Прочитать заново" })).toBeNull();
});
