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
const BY_UPD = "/api/receiving/upd/scan-reread";

function reading(lines: Array<[string, string]>, extra: Partial<ReadScan> = {}, recognised: Partial<ReadScan["recognised"]> = {}): ReadScan {
  return {
    scan_file: FILE, note: "",
    recognised: { supplier: "ООО «Ромашка»", inn: "", upd_number: "771", upd_date: "2026-12-20", invoice_number: "", invoice_date: "", ...recognised },
    lines: lines.map(([article, quantity]) => ({ article, name: `Разъём ${article}`, quantity, unit: "шт", item_type: "Разъём" })),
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
    // «Принять по УПД» reads again under its own right, by the same answer
    const custom = (handlers[`${call.method} ${path.split("?")[0]}`] ?? (path === BY_UPD ? handlers[`POST ${REREAD}`] : undefined))?.(call);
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
const posted = (calls: Call[]) => calls.filter((call) => call.path === REREAD || call.path === BY_UPD);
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

// The rule: a reread never changes the rows on the screen by itself.

const table = () => screen.getByRole("table", { name: "Позиции поставки" });
/** Артикул · Кол-во · Место of every row that holds anything, accepted rows too. */
const rows = () => [...table().querySelectorAll("tbody tr")].map((row) => ["article", "quantity", "place"].map((name) => {
  const box = row.querySelector(`.wr-col-${name}`);
  return box?.querySelector("input")?.value ?? box?.querySelector(".wr-ro, .wr-place-code")?.textContent ?? "";
}).join("|")).filter((row) => row !== "||");
const laidRows = (lines: Array<[string, string]>) => lines.map(([article, quantity]) => `${article}|${quantity}|`);
const question = () => screen.queryByRole("dialog", { name: "Заменить строки?" });
const beside = () => screen.queryByRole("region", { name: "Новое чтение" });
const settle = () => act(() => new Promise((resolve) => { window.setTimeout(resolve, 30); }));

const stock = {
  id: "lot-1", version: 1, warehouse: "ЦАР", grn: "PPM.26.000101", package: "", article: "XH-2P", series: "", name: "Разъём XH-2P", item_type: "Разъём",
  purpose: "Склад", unit: "шт", storage_location: "1F4", inbound: "10", written_off: "0", reserved: "0", balance: "10", available: "10", source_receiving_ids: [],
};
const saved = { id: "r1", version: 1, warehouse: "ЦАР", supplier: "", invoice_number: "", invoice_date: null, upd_number: "", upd_date: null,
  purpose: "Склад", scan_file: "", created_at: "2026-12-27T10:00:00", created_by: "u", lots_count: 0 };
const ACCEPTS: Handlers = {
  "POST /api/stock/receipts": (call) => json({ ...saved, ...call.body }),
  "PUT /api/stock/receipts/r1": (call) => json({ ...saved, ...call.body }),
  "POST /api/stock/receipts/r1/accept": () => json({ lot: stock, label_job_id: "j", label_error: "" }),
  "GET /api/stock/batches/lot-1/label": () => json({}),
  "POST /api/receiving/upd/accept": () => json({ delivery_id: "d1", registry: { status: "created" }, lines: [{ ...line, status: "Принято", grn: "PPM.26.000102" }] }),
};
/** The awaited position of the banner is accepted in the nested «Приёмка» window, and the window closed. */
async function acceptInReceiving() {
  fireEvent.click(await screen.findByRole("button", { name: "Принять в Приёмке" }));
  const nested = within(await screen.findByRole("dialog", { name: "Принять по УПД" }));
  fireEvent.change(nested.getByLabelText("Категория для всех"), { target: { value: "PPM" } });
  fireEvent.click(nested.getByRole("button", { name: "Принять 1 поз." }));
  await nested.findByText("Проведена");
  fireEvent.click(nested.getByRole("button", { name: "Закрыть окно" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Принять по УПД" })).toBeNull());
}

const FIRST: Array<[string, string]> = [["XH-2P", "10"], ["PH-3", "6"]];
const MORE: Array<[string, string]> = [["XH-2P", "10"], ["PH-3", "60"], ["KK-7", "2"]];
const RESULTS: Record<string, { lines: Array<[string, string]>; answer: (before: number) => unknown }> = {
  "more rows": { lines: MORE, answer: (before) => again(MORE, "new", 3, before) },
  "fewer rows": { lines: [["XH-2P", "10"]], answer: (before) => again([["XH-2P", "10"]], "new", 1, before) },
  "same rows": { lines: FIRST, answer: (before) => again(FIRST, "new", 2, before) },
  "old kept": { lines: FIRST, answer: (before) => again(FIRST, "old", 1, before) },
  // what the server keeps is not what lies in the table: it was read again and left beside, or read in «Приёмка»
  "old kept, not the table's": { lines: MORE, answer: () => again(MORE, "old", 1, 3) },
  settled: { lines: MORE, answer: (before) => again(MORE, "new", 3, before, { settled: true }) },
};
/** What the person did to the table; `during` — while the answer is on its way (after an accept there is no button). */
const TABLES: Record<string, { first?: ReadScan; during?: boolean; continued?: boolean; act?: () => void | Promise<void> }> = {
  empty: { first: NOT_READ },
  "all as read": {},
  "one typed quantity": { act: () => { fireEvent.change(cell("Кол-во", 1), { target: { value: "11" } }); } },
  "one placed": { act: () => { fireEvent.change(cell("Место", 2), { target: { value: "1F4" } }); } },
  "one accepted": { during: true, act: async () => {
    fireEvent.change(cell("Место", 1), { target: { value: "1F4" } });
    fireEvent.click(screen.getByRole("button", { name: "Принять строку 1" }));
    await screen.findByText("✓ принято");
  } },
  "one added by hand": { act: () => {
    fireEvent.change(cell("Артикул", 3), { target: { value: "KK-7" } });
    fireEvent.change(cell("Кол-во", 3), { target: { value: "3" } });
  } },
  "one removed": { act: () => { fireEvent.click(screen.getByRole("button", { name: "Убрать строку 2" })); } },
  "something accepted in Приёмка": { act: acceptInReceiving },
  "continued delivery with a scan": { continued: true },
};

it.each(Object.keys(TABLES).flatMap((state) => Object.keys(RESULTS).map((result) => [state, result])))(
  "table «%s» × reading «%s»: the rows after are the rule's, nothing doubled, nothing dropped", async (state, result) => {
    const { first = reading(FIRST), during, continued, act: touch } = TABLES[state];
    const { lines, answer } = RESULTS[result];
    let release: (response: Response) => void = () => undefined;
    const calls = await openSupply({ ...uploaded(first), ...ACCEPTS, ...(continued ? CONTINUED : {}), [`POST ${REREAD}`]: () => new Promise<Response>((resolve) => { release = resolve; }) });
    if (continued) await goToOther(); else upload();
    await waitFor(() => expect(key()).toBeEnabled());
    if (state !== "empty" && !continued) expect(rows()).toEqual(laidRows(FIRST));
    if (!during) await touch?.();
    const proposals = calls.filter((call) => call.path === "/api/receiving/upd/proposal").length;
    fireEvent.click(key());
    if (during) await touch?.();
    await waitFor(() => expect(posted(calls)).toHaveLength(1));
    const before = rows();
    release(json(answer(state === "empty" ? 0 : 2)));
    await settle();

    const laid = state === "empty" && result !== "settled";
    const asked = state === "all as read" && result !== "settled" && result !== "old kept";
    if (asked) {
      expect(rows()).toEqual(before); // nothing before the yes
      const confirm = within(question()!);
      expect(confirm.getByRole("button", { name: "Оставить как есть" })).toHaveFocus();
      expect(confirm.getByRole("heading")).toHaveTextContent(`Заменить 2 строки ${result.startsWith("old") ? "сохранённым" : "новым"} чтением (${lines.length} ${lines.length === 1 ? "строка" : "строки"})?`);
      fireEvent.click(confirm.getByRole("button", { name: "Заменить 2 строки" }));
      await settle();
    }
    expect(question()).toBeNull();
    expect(rows()).toEqual(laid || asked ? laidRows(lines) : before);
    expect(new Set(rows().map((row) => row.split("|")[0])).size).toBe(rows().length);
    // the person compares by hand: the reading stands beside, and nobody is sent to «Приёмка» by it
    const kept = !laid && !asked && result !== "settled" && state !== "all as read";
    if (kept) {
      expect(within(beside()!).getAllByRole("row")).toHaveLength(lines.length + 1);
      expect(screen.getByText(/Строки не изменены — сверьте с (новым|сохранённым) чтением/)).toBeInTheDocument();
    } else expect(beside()).toBeNull();
    if (!laid && !asked) expect(calls.filter((call) => call.path === "/api/receiving/upd/proposal")).toHaveLength(proposals);
    if (result === "settled") expect(screen.getByText("Поставка уже принимается — чтение в неё не записано")).toBeInTheDocument();
  }, 20000);

it("accepted in «Приёмка», then read again: nothing is laid again, no banner comes back, and it is remembered", async () => {
  const only: Array<[string, string]> = [["XH-2P", "10"]];
  const calls = await openSupply({ ...uploaded(reading(only)), ...ACCEPTS, [`POST ${REREAD}`]: () => json(again(only, "new", 1, 1)) });
  upload();
  await waitFor(() => expect(rows()).toEqual(["XH-2P|10|"]));
  await acceptInReceiving();
  expect(rows()).toEqual([]);
  expect(screen.getByText("Принято в Приёмке: 1 позиция — их строки убраны из таблицы")).toBeInTheDocument();
  for (const count of [1, 2]) {
    fireEvent.click(key());
    await waitFor(() => expect(posted(calls)).toHaveLength(count));
    expect(await screen.findByText("Прочитано заново: 1 строка (было 1). Строки не изменены — сверьте с новым чтением")).toBeInTheDocument();
    expect(rows()).toEqual([]);
    expect(question()).toBeNull();
    expect(screen.queryByRole("button", { name: "Принять в Приёмке" })).toBeNull();
  }
});

it("«Принять» of «Приёмка» whose answer was lost may have landed: a new reading is not laid either", async () => {
  await openSupply({ ...uploaded(reading([["XH-2P", "10"]])), ...ACCEPTS, "POST /api/receiving/upd/accept": () => Promise.reject(new TypeError("Failed to fetch")),
    [`POST ${REREAD}`]: () => json(again([["XH-2P", "10"], ["PH-3", "6"]], "new", 2, 1)) });
  upload();
  fireEvent.click(await screen.findByRole("button", { name: "Принять в Приёмке" }));
  const nested = within(await screen.findByRole("dialog", { name: "Принять по УПД" }));
  fireEvent.change(nested.getByLabelText("Категория для всех"), { target: { value: "PPM" } });
  fireEvent.click(nested.getByRole("button", { name: "Принять 1 поз." }));
  await nested.findByRole("alert");
  // the nested window itself offers nothing to fill
  fireEvent.click(nested.getByRole("button", { name: "Прочитать заново" }));
  expect(await nested.findByText(/Строки не изменены — сверьте с новым чтением/)).toBeInTheDocument();
  expect(nested.queryByRole("button", { name: "Заполнить по новому чтению…" })).toBeNull();
  fireEvent.click(nested.getByRole("button", { name: "Закрыть окно" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Закрыть без сохранения?" })).getByRole("button", { name: "Закрыть без сохранения" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Принять по УПД" })).toBeNull());
  fireEvent.click(key());
  await screen.findByText(/Строки не изменены — сверьте с новым чтением/);
  expect(rows()).toEqual(["XH-2P|10|"]);
  expect(question()).toBeNull();
});

it("a row accepted here, then «Приёмка» opened: its new reading only stands beside, «Заполнить…» is not offered", async () => {
  await openSupply({ ...uploaded(reading(FIRST)), ...ACCEPTS, [`POST ${REREAD}`]: () => json(again(MORE, "new", 3, 2)) });
  upload();
  await waitFor(() => expect(rows()).toEqual(laidRows(FIRST)));
  await TABLES["one accepted"].act!();
  fireEvent.click(await screen.findByRole("button", { name: "Принять в Приёмке" }));
  const nested = within(await screen.findByRole("dialog", { name: "Принять по УПД" }));
  fireEvent.click(nested.getByRole("button", { name: "Прочитать заново" }));
  expect(await nested.findByText("Прочитано заново: 3 строки (было 2). Строки не изменены — сверьте с новым чтением")).toBeInTheDocument();
  expect(nested.queryByRole("button", { name: "Заполнить по новому чтению…" })).toBeNull();
  expect(nested.getByLabelText("По УПД: XH-2P · Разъём XH")).toHaveValue(10);
});

it("read again inside the nested «Приёмка»: the accepted row leaves the table by the reading it was accepted by", async () => {
  await openSupply({ ...uploaded(reading([["XH-2P", "1"], ["PH-3", "6"]])), ...ACCEPTS, [`POST ${REREAD}`]: () => json(again([["PH-3", "6"], ["XH-2P", "10"]], "new", 2, 2)) });
  upload();
  fireEvent.click(await screen.findByRole("button", { name: "Принять в Приёмке" }));
  const nested = within(await screen.findByRole("dialog", { name: "Принять по УПД" }));
  fireEvent.click(nested.getByRole("button", { name: "Прочитать заново" }));
  fireEvent.click(await screen.findByRole("button", { name: "Заменить 2 строки" }));
  await waitFor(() => expect(nested.getByLabelText("По УПД: XH-2P · Разъём XH")).toHaveValue(10));
  expect(rows()).toEqual(["XH-2P|1|", "PH-3|6|"]);
  fireEvent.change(nested.getByLabelText("Категория для всех"), { target: { value: "PPM" } });
  fireEvent.click(nested.getByRole("button", { name: "Принять 1 поз." }));
  await nested.findByText("Проведена");
  expect(rows()).toEqual(["PH-3|6|"]);
});

it("typing in a cell while the answer arrives: nothing changes under the cursor", async () => {
  let release: (response: Response) => void = () => undefined;
  await openSupply({ ...uploaded(reading(FIRST)), [`POST ${REREAD}`]: () => new Promise<Response>((resolve) => { release = resolve; }) });
  upload();
  await waitFor(() => expect(rows()).toEqual(laidRows(FIRST)));
  fireEvent.click(key());
  const typed = cell("Кол-во", 2);
  typed.focus();
  fireEvent.change(typed, { target: { value: "7" } });
  release(json(again(MORE, "new", 3, 2)));
  expect(await screen.findByText(/Прочитано заново: 3 строки \(было 2\)\. Строки не изменены/)).toBeInTheDocument();
  expect(document.activeElement).toBe(typed);
  expect(rows()).toEqual(["XH-2P|10|", "PH-3|7|"]);
  expect(question()).toBeNull();
});

it("«Оставить как есть»: the rows stay and the paid reading is still there to compare", async () => {
  await openSupply({ ...uploaded(reading(FIRST)), [`POST ${REREAD}`]: () => json(again(MORE, "new", 3, 2)) });
  upload();
  await waitFor(() => expect(rows()).toEqual(laidRows(FIRST)));
  fireEvent.click(key());
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Заменить строки?" })).getByRole("button", { name: "Оставить как есть" }));
  expect(rows()).toEqual(laidRows(FIRST));
  expect(within(beside()!).getByText("Разъём KK-7")).toBeInTheDocument();
  expect(question()).toBeNull();
});

it("«Оставить как есть», then read again: the stored reading is another than the table — asked again, never «оставлено прежнее» over it", async () => {
  let press = 0;
  await openSupply({ ...uploaded(reading(FIRST)), [`POST ${REREAD}`]: () => { press += 1; return json(press === 1 ? again(MORE, "new", 3, 2) : again(MORE, "old", 1, 3)); } });
  upload();
  await waitFor(() => expect(rows()).toEqual(laidRows(FIRST)));
  fireEvent.click(key());
  fireEvent.click(await screen.findByRole("button", { name: "Оставить как есть" }));
  fireEvent.click(key());
  await waitFor(() => expect(question()).not.toBeNull());
  expect(within(question()!).getByRole("heading")).toHaveTextContent("Заменить 2 строки сохранённым чтением (3 строки)?");
  fireEvent.click(within(question()!).getByRole("button", { name: "Оставить как есть" }));
  expect(within(beside()!).getByText("Разъём KK-7")).toBeInTheDocument();
  expect(rows()).toEqual(laidRows(FIRST));
  // taken at last: the table is that reading now, the third press has nothing to show
  fireEvent.click(key());
  fireEvent.click(await screen.findByRole("button", { name: "Заменить 2 строки" }));
  await waitFor(() => expect(rows()).toEqual(laidRows(MORE)));
  fireEvent.click(key());
  expect(await screen.findByText("Новое чтение не лучше прежнего — оставлено прежнее: 3 строки")).toBeInTheDocument();
  await settle();
  expect(question()).toBeNull();
  expect(beside()).toBeNull();
});

it("read again in the nested «Приёмка» and closed without accepting: the table's own button shows that reading", async () => {
  let press = 0;
  await openSupply({ ...uploaded(reading(FIRST)), ...ACCEPTS, [`POST ${REREAD}`]: () => { press += 1; return json(press === 1 ? again(MORE, "new", 3, 2) : again(MORE, "old", 1, 3)); } });
  upload();
  fireEvent.click(await screen.findByRole("button", { name: "Принять в Приёмке" }));
  const nested = within(await screen.findByRole("dialog", { name: "Принять по УПД" }));
  fireEvent.click(nested.getByRole("button", { name: "Прочитать заново" }));
  fireEvent.click(await screen.findByRole("button", { name: "Оставить как есть" }));
  fireEvent.click(nested.getByRole("button", { name: "Закрыть окно" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Принять по УПД" })).toBeNull());
  fireEvent.click(key());
  await waitFor(() => expect(question()).not.toBeNull());
  expect(rows()).toEqual(laidRows(FIRST));
});

it.each([["409", () => json({ detail: "Этот скан сейчас читается" }, 409)], ["no connection", () => Promise.reject(new TypeError("Failed to fetch"))]])(
  "a press that brings nothing (%s) leaves the earlier reading beside the table", async (_name, refusal) => {
    let press = 0;
    await openSupply({ ...uploaded(reading(FIRST)), [`POST ${REREAD}`]: () => { press += 1; return press === 1 ? json(again(MORE, "new", 3, 2)) : refusal(); } });
    upload();
    await waitFor(() => expect(rows()).toEqual(laidRows(FIRST)));
    fireEvent.change(cell("Кол-во", 1), { target: { value: "9" } });
    fireEvent.click(key());
    await screen.findByText(/Строки не изменены/);
    fireEvent.click(key());
    await waitFor(() => expect(press).toBe(2));
    await waitFor(() => expect(key()).toBeEnabled());
    expect(within(beside()!).getByText("Разъём KK-7")).toBeInTheDocument();
    expect(rows()).toEqual(["XH-2P|9|", "PH-3|6|"]);
  });

it("a reading beside the table, then the next sheet: the list becomes the whole document's, a failed sheet leaves it", async () => {
  const second = "/api/stock/receipts/files/f-2";
  let uploads = 0;
  await openSupply({
    "POST /api/stock/receipts/scan": () => {
      uploads += 1;
      return json(uploads === 1 ? job(reading(FIRST)) : uploads === 2 ? { id: "s2", status: "failed", error: "Не удалось распознать УПД", result: null, scan_file: "" }
        : job(reading([["ZZ-9", "4"]], { scan_file: second }), "s3"));
    },
    [`POST ${REREAD}`]: () => json(again(MORE, "new", 3, 2)),
    "POST /api/stock/receipts/scan-merge": () => json(job(reading([...MORE, ["ZZ-9", "4"]], { scan_file: "/api/stock/receipts/files/f-12" }), "m1")),
  });
  upload();
  await waitFor(() => expect(rows()).toEqual(laidRows(FIRST)));
  fireEvent.click(key());
  fireEvent.click(await screen.findByRole("button", { name: "Оставить как есть" }));
  upload("2.pdf");
  await screen.findByText("Не удалось распознать УПД");
  expect(within(beside()!).getAllByRole("row")).toHaveLength(MORE.length + 1);
  upload("2.pdf");
  await waitFor(() => expect(rows()).toEqual([...laidRows(FIRST), "ZZ-9|4|"])); // the next sheet's row only
  expect(within(beside()!).getByText("Разъём KK-7")).toBeInTheDocument();
  expect(within(beside()!).getByText("Разъём ZZ-9")).toBeInTheDocument();
  expect(screen.getByText("Прочитаны все листы: 4 строки. В таблицу добавлены только строки нового листа — остальные сверьте с чтением")).toBeInTheDocument();
  expect(question()).toBeNull();
});

it("another question on the screen is not answered instead: the replace waits for its turn", async () => {
  let release: (response: Response) => void = () => undefined;
  await openSupply({ ...uploaded(reading(FIRST)), [`POST ${REREAD}`]: () => new Promise<Response>((resolve) => { release = resolve; }) });
  upload();
  await waitFor(() => expect(rows()).toEqual(laidRows(FIRST)));
  fireEvent.click(key());
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  const closing = within(await screen.findByRole("dialog", { name: "Закрыть поставку?" }));
  release(json(again(MORE, "new", 3, 2)));
  await settle();
  expect(question()).toBeNull();
  fireEvent.click(closing.getByRole("button", { name: "Вернуться" }));
  expect(question()).not.toBeNull();
  expect(rows()).toEqual(laidRows(FIRST));
});

it("after a yes the header takes the new reading's values; a field typed by hand stays", async () => {
  await openSupply({ ...uploaded(reading([["XH-2P", "1"]], {}, { upd_number: "77I", upd_date: "2026-12-02" })), [`POST ${REREAD}`]: () => json(again([["XH-2P", "10"]], "new", 1, 1)) });
  upload();
  await waitFor(() => expect(screen.getByLabelText("№ УПД *")).toHaveValue("77I"));
  fireEvent.change(screen.getByLabelText("Дата УПД"), { target: { value: "2026-12-05" } });
  fireEvent.click(key());
  fireEvent.click(await screen.findByRole("button", { name: "Заменить 1 строку" }));
  await waitFor(() => expect(rows()).toEqual(["XH-2P|10|"]));
  expect(screen.getByLabelText("№ УПД *")).toHaveValue("771");
  expect(screen.getByLabelText("Дата УПД")).toHaveValue("2026-12-05");
});

it("an ЭДО file has no «Прочитать заново», here and in the nested «Приёмка»", async () => {
  await openSupply({ ...uploaded(reading([["XH-2P", "10"]], { failure: { reason: "нет таблицы" } })), ...ACCEPTS });
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: [new File(["<x/>"], "upd.xml", { type: "text/xml" })] } });
  await screen.findByText(/Файл ЭДО:/);
  expect(screen.queryByRole("button", { name: "Прочитать заново" })).toBeNull();
  fireEvent.click(await screen.findByRole("button", { name: "Принять в Приёмке" }));
  await screen.findByRole("dialog", { name: "Принять по УПД" });
  expect(screen.queryByRole("button", { name: "Прочитать заново" })).toBeNull();
  expect(screen.queryByText("Повторное чтение запускает кладовщик")).toBeNull();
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

const other = { ...saved, id: "r9", supplier: "Другой", upd_number: "9" };
const continuedWithScan = { ...other, scan_file: FILE };
const CONTINUED: Handlers = { "GET /api/stock/receipts": () => json({ receipts: [continuedWithScan] }), "GET /api/stock/receipts/r9": () => json({ receipt: continuedWithScan, lots: [] }) };
const OTHER: Handlers = { "GET /api/stock/receipts": () => json({ receipts: [other] }), "GET /api/stock/receipts/r9": () => json({ receipt: other, lots: [] }) };
async function goToOther() {
  fireEvent.click(await screen.findByRole("button", { name: "Продолжить поставку (1)" }));
  fireEvent.click(screen.getByRole("button", { name: /^Продолжить: Другой/ }));
  await waitFor(() => expect(screen.getByLabelText("Поставщик")).toHaveValue("Другой"));
}

it("a late reread answer does not land in the delivery opened meanwhile, nor its words, nor its file", async () => {
  let release: (response: Response) => void = () => undefined;
  await openSupply({ ...uploaded(NOT_READ), ...OTHER, [`POST ${REREAD}`]: () => new Promise<Response>((resolve) => { release = resolve; }) });
  upload();
  await screen.findByText(/Модель распознавания не ответила/);
  fireEvent.click(key());
  await goToOther();
  release(json(again([["LATE", "1"]], "new", 1, 0)));
  await settle();
  expect(rows()).toEqual([]);
  expect(screen.queryByText(/Прочитано заново|Читаю…|LATE|Модель распознавания/)).toBeNull();
  expect(screen.getByText("не приложен")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Прочитать заново" })).toBeNull(); // the other delivery has no scan
});

it.each([["one file", 1], ["two files", 2]])("a delivery switch during the first reading (%s): the answer applies to nothing", async (_name, count) => {
  const waiting: Array<(response: Response) => void> = [];
  const calls = await openSupply({ ...OTHER, "POST /api/stock/receipts/scan": () => new Promise<Response>((resolve) => { waiting.push(resolve); }) });
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: Array.from({ length: count }, (_, index) => new File(["x"], `${index}.pdf`, { type: "application/pdf" })) } });
  await waitFor(() => expect(waiting).toHaveLength(1));
  await goToOther();
  waiting[0](json(job(reading([["LATE", "1"]]))));
  await settle();
  expect(rows()).toEqual([]);
  expect(screen.getByLabelText("№ УПД *")).toHaveValue("9");
  expect(screen.getByText("не приложен")).toBeInTheDocument();
  expect(calls.filter((call) => call.path === "/api/stock/receipts/scan")).toHaveLength(1); // the second sheet is not even sent
  expect(screen.getByRole("button", { name: "Файл…" })).toBeEnabled();
});

it("a file whose reading failed after the switch is not offered in the other delivery", async () => {
  let release: (response: Response) => void = () => undefined;
  await openSupply({ ...OTHER, "POST /api/stock/receipts/scan": () => json(job(null)), "GET /api/stock/receipts/scan-jobs/j1": () => new Promise<Response>((resolve) => { release = resolve; }) });
  upload();
  await screen.findByText(/Распознаю УПД…/);
  await new Promise((resolve) => window.setTimeout(resolve, 1600));
  await goToOther();
  release(json({ detail: "Сервер перезапускается" }, 500));
  await settle();
  expect(screen.queryByText("Сервер перезапускается")).toBeNull();
  expect(screen.queryByRole("button", { name: "Прочитать заново" })).toBeNull();
}, 10000);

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
  await screen.findByText("Прочитано заново: 2 строки (было 0)");
  expect(posted(calls)[0].body).toEqual({ file: second });
  expect(calls.find((call) => call.path.endsWith("/scan-merge"))?.body).toEqual({ files: [FILE, second] });
  expect([cell("Артикул", 1).value, cell("Артикул", 2).value, cell("Артикул", 3).value]).toEqual(["XH-2P", "PH-3", ""]);
  expect(screen.getByRole("link", { name: "открыть" })).toHaveAttribute("href", merged);
});

it("the glueing failed: the sheet is not lost, the next press glues and pays for nothing", async () => {
  const second = "/api/stock/receipts/files/f-2";
  const merged = "/api/stock/receipts/files/f-12";
  let uploads = 0;
  let glueings = 0;
  const calls = await openSupply({
    "POST /api/stock/receipts/scan": () => {
      uploads += 1;
      return json(uploads === 1 ? job(reading([["XH-2P", "10"]])) : { id: "s2", status: "failed", error: "Не удалось распознать УПД", result: null, scan_file: second });
    },
    [`POST ${REREAD}`]: () => json(job(reading([["PH-3", "6"]], { scan_file: second, reread: { shown: "new", rows: 1, rows_before: 0 } }), "j2")),
    "POST /api/stock/receipts/scan-merge": () => {
      glueings += 1;
      return glueings === 1 ? json({ detail: "Сервер перезапускается" }, 503) : json(job(reading([["XH-2P", "10"], ["PH-3", "6"]], { scan_file: merged }), "m1"));
    },
  });
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: [new File(["x"], "1.pdf", { type: "application/pdf" }), new File(["y"], "2.pdf", { type: "application/pdf" })] } });
  await screen.findByText("Не удалось распознать УПД");
  fireEvent.click(key());
  await screen.findByText("Сервер перезапускается");
  expect(rows()).toEqual([]);
  expect(screen.getByRole("link", { name: "открыть" })).toHaveAttribute("href", second);
  fireEvent.click(key());
  await waitFor(() => expect(rows()).toEqual(["XH-2P|10|", "PH-3|6|"]));
  expect(posted(calls)).toHaveLength(1);
  expect(calls.filter((call) => call.path.endsWith("/scan-merge")).map((call) => call.body)).toEqual([{ files: [FILE, second] }, { files: [FILE, second] }]);
  expect(screen.queryByText("Сервер перезапускается")).toBeNull();
});

it("a lost next sheet over rows with a typed value: the document is attached, the rows stay", async () => {
  const second = "/api/stock/receipts/files/f-2";
  const merged = "/api/stock/receipts/files/f-12";
  let uploads = 0;
  await openSupply({
    "POST /api/stock/receipts/scan": () => {
      uploads += 1;
      return json(uploads === 1 ? job(reading([["XH-2P", "10"]])) : { id: "s2", status: "failed", error: "Не удалось распознать УПД", result: null, scan_file: second });
    },
    [`POST ${REREAD}`]: () => json(job(reading([["PH-3", "6"]], { scan_file: second, reread: { shown: "new", rows: 1, rows_before: 0 } }), "j2")),
    "POST /api/stock/receipts/scan-merge": () => json(job(reading([["XH-2P", "10"], ["PH-3", "6"]], { scan_file: merged }), "m1")),
  });
  upload();
  await waitFor(() => expect(rows()).toEqual(["XH-2P|10|"]));
  fireEvent.change(cell("Кол-во", 1), { target: { value: "9" } });
  upload("2.pdf");
  await screen.findByText("Не удалось распознать УПД");
  fireEvent.click(key());
  expect(await screen.findByText("Прочитано заново: 2 строки (было 1). Строки не изменены — сверьте с новым чтением")).toBeInTheDocument();
  expect(rows()).toEqual(["XH-2P|9|"]);
  expect(screen.getByRole("link", { name: "открыть" })).toHaveAttribute("href", merged);
});

it("two files at once, the second not read in time: its sheet stays attached, as the words say", async () => {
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
  expect(screen.getByText("УПД не распознан за 4 мин — заполните вручную, скан прикреплён")).toBeInTheDocument();
  expect(screen.queryByText("не приложен")).toBeNull();
  expect(screen.getByRole("link", { name: "открыть" })).toHaveAttribute("href", second);
  expect(key()).toBeEnabled();
}, 30000);

it.each([["edit"], ["view"]])("whoever enters the delivery by hand has the button (scanning — %s)", async (scan) => {
  who({ warehouse: "edit", scan });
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

it("«Принять по УПД»: the reason under the scan; an untouched delivery is refilled after one yes", async () => {
  const partly = reading([["XH-2P", "1"]], { note: "Модель не прочитала стр. 2", failure: { reason: "не прочитаны стр. 2 из 2" } });
  const calls = await openByUpd(partly, { [`POST ${REREAD}`]: () => json(again([["XH-2P", "10"]], "new", 1, 1)) });
  expect(await screen.findByText("Модель не прочитала стр. 2. Причина: не прочитаны стр. 2 из 2")).toBeInTheDocument();
  expect(byUpdQuantity()).toHaveValue(1);
  fireEvent.click(key());
  const confirm = within(await screen.findByRole("dialog", { name: "Заменить строки?" }));
  expect(confirm.getByRole("heading")).toHaveTextContent("Заменить 1 строку новым чтением (1 строка)?");
  await waitFor(() => expect(confirm.getByRole("button", { name: "Оставить как есть" })).toHaveFocus());  // окно ставит фокус чуть позже, чем появляется
  expect(byUpdQuantity()).toHaveValue(1);
  expect(calls.filter((call) => call.path === "/api/receiving/upd/proposal")).toHaveLength(1);
  fireEvent.click(confirm.getByRole("button", { name: "Заменить 1 строку" }));
  await waitFor(() => expect(byUpdQuantity()).toHaveValue(10));
  expect(await screen.findByText("Прочитано заново: 1 строка (было 1)")).toBeInTheDocument();
  expect(question()).toBeNull();
  expect(beside()).toBeNull();
  expect(posted(calls)).toHaveLength(1);
});

it("«Принять по УПД»: «Оставить как есть» — the delivery stays, the new reading stands beside", async () => {
  await openByUpd(reading([["XH-2P", "1"]]), { [`POST ${REREAD}`]: () => json(again([["XH-2P", "10"]], "new", 1, 1)) });
  await screen.findByRole("heading", { name: "Поставка: ООО «Ромашка»" });
  fireEvent.click(key());
  fireEvent.click(await screen.findByRole("button", { name: "Оставить как есть" }));
  expect(byUpdQuantity()).toHaveValue(1);
  expect(within(beside()!).getByText("10")).toBeInTheDocument();
  expect(screen.getByText("Прочитано заново: 1 строка (было 1). Строки не изменены — сверьте с новым чтением")).toBeInTheDocument();
  expect(question()).toBeNull();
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

it("«Принять по УПД» with the receiving right only: the button reads under that right", async () => {
  who({ receiving: "edit" });
  const calls = await openByUpd(reading([["XH-2P", "1"]], { failure: { reason: "не прочитаны стр. 2 из 2" } }), { [`POST ${BY_UPD}`]: () => json(again([["XH-2P", "10"]], "new", 1, 1)) });
  expect(await screen.findByText("Прочитано не всё: не прочитаны стр. 2 из 2")).toBeInTheDocument();
  expect(screen.queryByText("Повторное чтение запускает кладовщик")).toBeNull();
  fireEvent.click(key());
  expect(await screen.findByRole("dialog", { name: "Заменить строки?" })).toBeInTheDocument();
  expect(calls.filter((call) => call.method === "POST" && call.path.endsWith("/scan-reread")).map((call) => call.path)).toEqual([BY_UPD]);
});

// sheets

const pdfs = (count: number) => Array.from({ length: count }, (_, index) => new File(["x"], `${index + 1}.pdf`, { type: "application/pdf" }));

it("more sheets than one document takes: refused at once with the count and the limit, nothing is sent", async () => {
  const calls = await openSupply(uploaded(reading([["XH-2P", "10"]])));
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: pdfs(21) } });
  expect(await screen.findByText("Выбрано листов: 21, а в одном документе — не больше 20. Ничего не загружено: выберите меньше файлов или склейте листы в один PDF")).toBeInTheDocument();
  expect(calls.filter((call) => call.path.endsWith("/scan"))).toHaveLength(0);
  // the sheets already read count too, and stay
  upload();
  await waitFor(() => expect(rows()).toEqual(["XH-2P|10|"]));
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: pdfs(20) } });
  expect(await screen.findByText(/^Листов уже 1, с новыми — 21, а в одном документе — не больше 20/)).toBeInTheDocument();
  expect(calls.filter((call) => call.path.endsWith("/scan"))).toHaveLength(1);
  expect(rows()).toEqual(["XH-2P|10|"]);
  expect(key()).toBeEnabled();
});

it("«Принять по УПД» refuses 21 sheets the same way", async () => {
  const calls = mockApi();
  render(<ReceivingPage />);
  fireEvent.click(await screen.findByRole("button", { name: "Принять по УПД" }));
  fireEvent.change(await screen.findByLabelText("Файл УПД"), { target: { files: pdfs(21) } });
  expect(await screen.findByText(/^Выбрано листов: 21, а в одном документе — не больше 20/)).toBeInTheDocument();
  expect(calls.filter((call) => call.path.endsWith("/scan"))).toHaveLength(0);
});

// a sheet that is no УПД (server: scan_foreign.py): 1 2 3 — sheets of the УПД, С — a bill, О — a blank back

const SHEET: Record<string, [string, string]> = { "1": ["XH-2P", "10"], "2": ["PH-3", "6"], "3": ["KK-7", "2"], "С": ["Ч-1", "7"] };
const named = (document: string) => [...document].filter((sheet) => sheet !== "О").map((sheet) => SHEET[sheet]);
/** The server's answer for the sheets so far, e.g. «1С2»: `main`'s — header of the first sheet that has one, the rows of all — and
 *  the question beside it. */
function sheets(document: string, file: string): ReadScan {
  const lines = named(document);
  const bill = { upd_number: "СЧ-900", supplier: "ООО «Чужой»" };
  const answer = reading(lines, { scan_file: file }, !lines.length ? { supplier: "", upd_number: "", upd_date: "" } : document.replaceAll("О", "")[0] === "С" ? bill : {});
  const at = [...document].map((sheet, index) => [sheet, index + 1] as const).filter(([sheet]) => sheet !== "О");
  const marks = at.flatMap(([sheet, place], index) => (sheet === "С" ? [[index, `лист ${place} «счёт.pdf»`] as [number, string]] : []));
  if (!marks.length) return answer;
  return { ...answer, foreign: { marks, words: marks.length === document.length ? "Документ не похож на УПД" : `${marks.map(([, sheet]) => sheet).join(", ").replace(/^л/, "Л")} — не УПД` } };
}
/** A server that reads the sheets one by one and glues them; the reread gives `document` whole. */
function foreignServer(document: string): Handlers {
  let taken = 0;
  return {
    "POST /api/stock/receipts/scan": () => { taken += 1; return json(job(sheets(document[taken - 1], `/f/${taken}`), `s${taken}`)); },
    "POST /api/stock/receipts/scan-merge": (call) => json(job(sheets(document.slice(0, (call.body!.files as string[]).length), "/f/glued"), "m")),
    [`POST ${REREAD}`]: () => json(job({ ...sheets(document, "/f/glued"), reread: { shown: "new", rows: 9, rows_before: 1 } }, "r")),
  };
}
const number = () => (screen.getByLabelText(/^№ УПД/) as HTMLInputElement).value;
const placeAll = () => screen.queryByRole("button", { name: /^Внести всё/ });
const marked = () => within(table()).queryAllByText(/с листа \d «счёт\.pdf», не УПД/).map((mark) => mark.closest("tr")!.querySelector<HTMLInputElement>(".wr-col-article input")!.value);
/** The same document with the question taken away: what `main` lays, by the same way in. */
function asMain(handlers: Handlers): Handlers {
  return Object.fromEntries(Object.entries(handlers).map(([route, handler]) => [route, async (call: Call) => {
    const answer = await (await handler(call))!.json();
    return json({ ...answer, result: { ...answer.result, foreign: null } });
  }]));
}
async function comeIn(way: string, document: string, calls: Call[]) {
  if (way === "sheet by sheet") {
    for (let count = 1; count <= document.length; count += 1) {
      upload(`${count}.pdf`);
      await waitFor(() => expect(screen.getByRole("link", { name: "открыть" })).toHaveAttribute("href", count === 1 ? "/f/1" : "/f/glued"));
      await waitFor(() => expect(screen.getByText(`${count} стр. ·`, { exact: false })).toBeInTheDocument());
      await settle();
    }
    return;
  }
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: pdfs(document.length) } });
  await waitFor(() => expect(key()).toBeEnabled());
  await settle();
  if (way !== "read again") return;
  fireEvent.click(key());
  await waitFor(() => expect(posted(calls)).toHaveLength(1));
  await settle();
}

it.each(["together", "sheet by sheet", "read again"].flatMap((way) => ["С12", "1С2", "12С", "С", "СС", "1ОС"].map((document) => [way, document])))(
  "a document with a sheet that is no УПД — %s, %s: nothing is laid before the press, after it — what would have been", async (way, document) => {
    if (way !== "together" && document.length < 2) return;
    // without the question, into an empty table
    await openSupply(asMain(foreignServer(document)));
    fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: pdfs(document.length) } });
    await waitFor(() => expect(rows()).toHaveLength(named(document).length));
    const main = { rows: rows(), number: number(), supplier: (screen.getByLabelText("Поставщик") as HTMLInputElement).value };
    cleanup(); vi.restoreAllMocks(); forgetUnanswered();

    const calls = await openSupply(foreignServer(document));
    await comeIn(way, document, calls);
    const laid = way === "sheet by sheet" ? document.slice(0, document.indexOf("С")) : ""; // the УПД's sheets that came before it
    expect(await screen.findByText(/Из этого чтения ничего не внесено/)).toBeInTheDocument();
    expect(rows()).toEqual(laidRows(named(laid)));
    expect(number()).toBe(named(laid).length ? "771" : "");
    expect(question()).toBeNull();
    expect(marked()).toEqual([]);
    const list = within(beside()!).getAllByRole("row").slice(1).map((row) => row.textContent ?? "");
    const all = [...document].every((sheet) => sheet === "С");
    expect(list).toHaveLength(named(document).length);
    if (!all) expect(list[0]).toMatch(/Разъём Ч-1 · с листа \d «счёт\.pdf», не УПД/); // in sight without a scroll

    expect(placeAll()).toHaveTextContent(new RegExp(`^Внести всё \\(${named(document).length} строк`));
    fireEvent.click(placeAll()!);
    if (laid) fireEvent.click(within(await screen.findByRole("dialog", { name: "Заменить строки?" })).getByRole("button", { name: /^Заменить/ }));
    await waitFor(() => expect(rows()).toEqual(main.rows));
    expect([number(), (screen.getByLabelText("Поставщик") as HTMLInputElement).value]).toEqual(laid ? ["771", "ООО «Ромашка»"] : [main.number, main.supplier]);
    expect(marked()).toEqual(all ? [] : ["Ч-1"]);
    expect(placeAll()).toBeNull();
    expect(screen.getByText(all ? "Документ не похож на УПД: проверьте № и поставщика" : /— не УПД: чужие строки помечены, лишние уберите; проверьте № и поставщика$/)).toBeInTheDocument();
    if (all) return;
    fireEvent.click(screen.getByRole("button", { name: `Убрать строку ${main.rows.indexOf("Ч-1|7|") + 1}` })); // the person takes the bill's row out
    expect(rows()).toEqual(laidRows(named(document.replaceAll("С", ""))));
    expect(marked()).toEqual([]);
  }, 20000);

it("the scanner, sheet by sheet, the bill first: the УПД that follows is not laid over its head", async () => {
  const agent = { id: "pc", pc: "СКЛАД", version: "2.6.0", live: true, scanners: [{ id: "s", name: "Pantum" }] };
  let started = 0;
  await openSupply({ ...foreignServer("С1"),
    "GET /api/stock/scan/agents": () => json({ agents: [agent] }),
    "POST /api/stock/receipts/scan-jobs": () => { started += 1; return json(job(sheets("С1"[started - 1], `/f/${started}`), `a${started}`)); } });
  fireEvent.click(await screen.findByRole("button", { name: "Сканировать" }));
  expect(await screen.findByText(/^Документ не похож на УПД\. Из этого чтения ничего не внесено/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "+ Страница" }));
  expect(await screen.findByText(/^Лист 1 «счёт\.pdf» — не УПД\. Из этого чтения ничего не внесено/)).toBeInTheDocument();
  expect(rows()).toEqual([]);
  expect(number()).toBe("");
  expect(placeAll()).toHaveTextContent("Внести всё (2 строки)");
});

it("a blank back scanned as its own sheet asks nothing: the rows lie down as ever", async () => {
  await openSupply(foreignServer("О1О2"));
  await comeIn("sheet by sheet", "О1О2", []);
  expect(rows()).toEqual(laidRows(named("12")));
  expect(beside()).toBeNull();
  expect(screen.queryByText(/не УПД|не похож/)).toBeNull();
});

it("a marked row accepted as it is goes with its source line", async () => {
  const answer = sheets("1С", FILE);
  answer.lines = answer.lines.map((line, index) => ({ ...line, file_id: "f-1", source_line_key: `line:${index + 1}`, original: { article: line.article, name: line.name, quantity: line.quantity, unit: line.unit } as never }));
  const calls = await openSupply({ ...uploaded(answer), ...ACCEPTS });
  upload();
  fireEvent.click(await screen.findByRole("button", { name: "Внести всё (2 строки)" }));
  await waitFor(() => expect(marked()).toEqual(["Ч-1"]));
  fireEvent.change(cell("Место", 2), { target: { value: "1F4" } });
  fireEvent.click(screen.getByRole("button", { name: "Принять строку 2" }));
  await screen.findByText("✓ принято");
  expect(calls.find((call) => call.path.endsWith("/r1/accept"))!.body).toMatchObject({ article: "Ч-1", learning: { file_id: "f-1", source_line_key: "line:2" } });
});

it("only a header was read of the bill: it is not taken either, «Внести шапку» takes it", async () => {
  const answer = { ...reading([], {}, { upd_number: "СЧ-900" }), foreign: { words: "Документ не похож на УПД", marks: [] } } as ReadScan;
  await openSupply(uploaded(answer));
  upload();
  await screen.findByText(/^Документ не похож на УПД\. Из этого чтения ничего не внесено/);
  expect(number()).toBe("");
  fireEvent.click(screen.getByRole("button", { name: "Внести шапку" }));
  await waitFor(() => expect(number()).toBe("СЧ-900"));
});

it("a continued delivery keeps the words of its document", async () => {
  const receipt = { ...continuedWithScan, scan_remark: "Лист 2 «счёт.pdf» — не УПД" };
  await openSupply({ ...CONTINUED, "GET /api/stock/receipts/r9": () => json({ receipt, lots: [] }) });
  await goToOther();
  expect(screen.getByText("Лист 2 «счёт.pdf» — не УПД")).toBeInTheDocument();
});

it("a table somebody started takes nothing of such a document, by a press neither", async () => {
  await openSupply(foreignServer("1С"));
  fireEvent.change(cell("Артикул", 1), { target: { value: "HAND" } });
  fireEvent.change(screen.getByLabelText("Файл УПД"), { target: { files: pdfs(2) } });
  expect(await screen.findByText(/Из этого чтения ничего не внесено\. Таблица уже начата: недостающее внесите вручную/)).toBeInTheDocument();
  expect(rows()).toEqual(["HAND||"]);
  expect(placeAll()).toBeNull();
});

it("«Оставить как есть» returns to the question with the sheet still named", async () => {
  await openSupply(foreignServer("1С"));
  await comeIn("sheet by sheet", "1С", []);
  fireEvent.click(placeAll()!);
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Заменить строки?" })).getByRole("button", { name: "Оставить как есть" }));
  expect(rows()).toEqual(laidRows(named("1")));
  expect(screen.getByText(/^Лист 2 «счёт\.pdf» — не УПД\. Из этого чтения ничего не внесено/)).toBeInTheDocument();
});

it.each(["С1", "1С", "С"])("«Принять по УПД», %s: no delivery opens by itself; «Внести всё» asks the waiting list as ever, the row is marked", async (document) => {
  const calls = await openByUpd(sheets(document, FILE));
  expect(await screen.findByText(/Из этого чтения ничего не внесено/)).toBeInTheDocument();
  await settle();
  const asked = () => calls.filter((call) => call.path === "/api/receiving/upd/proposal");
  expect(asked()).toHaveLength(0);
  fireEvent.click(placeAll()!);
  await waitFor(() => expect(asked()).toHaveLength(1));
  expect((asked()[0].body!.lines as Array<{ article: string }>).map((row) => row.article)).toEqual(named(document).map(([article]) => article));
  if (document === "С") return;
  await screen.findByRole("heading", { name: "Поставка: ООО «Ромашка»" });
  expect(byUpdQuantity()).toHaveValue(10);
  expect(screen.getByText(/— не УПД: чужие строки помечены/)).toBeInTheDocument();
});

it("«Принять по УПД»: a reread that finds a stranger leaves the opened delivery and asks", async () => {
  await openByUpd(reading([["XH-2P", "1"]]), { [`POST ${REREAD}`]: () => json(job({ ...sheets("1С", FILE), reread: { shown: "new", rows: 2, rows_before: 1 } }, "r")) });
  await screen.findByRole("heading", { name: "Поставка: ООО «Ромашка»" });
  fireEvent.click(key());
  expect(await screen.findByText(/^Лист 2 «счёт\.pdf» — не УПД\. Из этого чтения ничего не внесено/)).toBeInTheDocument();
  expect(byUpdQuantity()).toHaveValue(1);
  fireEvent.click(placeAll()!);
  expect(byUpdQuantity()).toHaveValue(1);
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Заменить строки?" })).getByRole("button", { name: "Заменить 1 строку" }));
  await waitFor(() => expect(byUpdQuantity()).toHaveValue(10));
});

it("a continued delivery whose document is an ЭДО file has no «Прочитать заново»; an older server says nothing — it has", async () => {
  for (const [edo, buttons] of [[true, 0], [undefined, 1]] as const) {
    const receipt = { ...continuedWithScan, ...(edo === undefined ? {} : { scan_edo: edo }) };
    await openSupply({ ...CONTINUED, "GET /api/stock/receipts/r9": () => json({ receipt, lots: [] }) });
    await goToOther();
    expect(screen.getByText(edo ? /Файл ЭДО:/ : /Скан:/)).toBeInTheDocument();
    expect(screen.queryAllByRole("button", { name: "Прочитать заново" })).toHaveLength(buttons);
    cleanup();
  }
});

it("a list longer than its box says how many rows are below, until it is scrolled to the end", async () => {
  const sizes = { clientHeight: 100, scrollHeight: 180, offsetHeight: 30 };
  for (const [name, value] of Object.entries(sizes)) vi.spyOn(HTMLElement.prototype, name as "clientHeight", "get").mockReturnValue(value);
  vi.spyOn(HTMLElement.prototype, "offsetTop", "get").mockImplementation(function (this: HTMLElement) { return this instanceof HTMLTableRowElement ? 30 * this.rowIndex : 0; });
  const long: Array<[string, string]> = Array.from({ length: 5 }, (_, index) => [`A-${index}`, "1"]);
  await openSupply({ ...uploaded(reading([["A-0", "1"]])), [`POST ${REREAD}`]: () => json(again(long, "new", 5, 1)) });
  upload();
  await waitFor(() => expect(rows()).toEqual(["A-0|1|"]));
  fireEvent.change(cell("Кол-во", 1), { target: { value: "2" } });
  fireEvent.click(key());
  expect(await screen.findByText("Ниже ещё 3 строки — прокрутите список")).toBeInTheDocument();
  beside()!.scrollTop = 80;
  fireEvent.scroll(beside()!);
  expect(screen.getByText("Показаны последние строки")).toBeInTheDocument();
});
