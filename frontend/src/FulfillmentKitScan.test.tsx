import { cleanup, createEvent, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useState } from "react";
import { FulfillmentPage } from "./FulfillmentPage";
import { KitFoot, KitTable, kbCell, kitRows, onShelf } from "./FulfillmentKitTable";
import { CorrectUnitWindow } from "./FulfillmentUnitFix";
import { offBookQtyError, wholePiecesError } from "./FulfillmentBulkLots";
import { PageWindow } from "./PageWindow";
import { useScanAnywhere } from "./scanHandoff";
import type { FulfillmentFound, FulfillmentFoundItem, FulfillmentLine, FulfillmentRequest, Principal } from "./api";
import { STAFF_PATH, staffResponse } from "./fulfillmentTestStaff";

/* Окно «Набор» после обхода 26.12.2026: скан ловится где бы ни стоял фокус и сразу ставит коробку в резерв; галочки
   ставит только человек; выданные и лежащие на полке КБ остаются в таблице; кнопка строки не ведёт в тупик. */

const principal: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000001", email: "k@example.test", name: "Кладовщик", department: "Склад" },
  roles: ["foreman"], access_level: "foreman", permissions: { fulfillment: "edit", handout: "edit" },
};
const lotOf = (id: string, place = "1A2") => ({ id, warehouse: "ЦАР", grn: `PPM.26.${id}`, package: "", storage_location: place });
const line = (id: string, key: string, extra: Partial<FulfillmentLine> = {}): FulfillmentLine => ({
  id, requirement_id: id, article: `A-${key}`, name: `Деталь ${key}`, unit: "шт", requirement: "4", reserved: "0", issued: "0",
  returned_good: "0", defective_returned: "0", defective_missing: "0", consumed: "0", lot: null, ...extra,
});
const kit = (id: string, kb: string, status: string, lines: FulfillmentLine[], extra: Partial<FulfillmentRequest> = {}): FulfillmentRequest => ({
  id, number: `REQ.26.000000${id}`, version: 1, created_at: "2026-12-01T10:00:00+01:00", requester: "Мастер", purpose: `713К.4 · ${kb} · Жгут`, project: "713К.4",
  deadline: null, status, kind: "main", handout_location: null, return_location: null, fully_reserved: false, lines, ...extra,
});
const foundLot = (id: string, free: string, place = "1A2", extra = {}) => ({ lot_id: id, grn: `PPM.26.${id}`, package: "", free, place, warehouse: "ЦАР", match: "exact", ...extra });
const item = (key: string, extra: Partial<FulfillmentFoundItem> = {}): FulfillmentFoundItem => ({
  key, article: `A-${key}`, name: `Деталь ${key}`, unit: "шт", need: "4", taken: "0", waiting: "4", take: "4", group: "found", note: "", match: "exact",
  kbs: [{ request_id: "1", kb: "КБ1", need: "4", taken: "0", waiting: "4", take: "4" }], lots: [foundLot(`00000${key}`, "50")], line_ids: [`1-${key}`], picked_ids: [], ...extra,
});
const answer = (items?: FulfillmentFoundItem[]): FulfillmentFound => ({ project: "713К.4", positions: [], counts: { found: 0, similar: 0, absent: 0, picked: 0, total: 0 }, items });
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

let requests: FulfillmentRequest[] = [];
let found = answer([]);
let posts: Array<{ path: string; body: Record<string, unknown> }> = [];
/** Ответ на скан; по умолчанию — встала в резерв. */
let onScan: (path: string, code: string) => Response | Promise<Response> = () => json({});
const reserved = (code: string, project = "713К.4", kb = "КБ1", key = "a") => json({ message: `${code} → ${project} ${kb}: 4 шт`, project, lot_id: "l", grn: code, package: "",
  article: `A-${key}`, name: `Деталь ${key}`, unit: "шт", kb, reserved: "4", remaining: "0", waiting_kb: "", waiting_kb_need: "0", bindings: [], versions: { "1": 2 }, scan_id: `scan-${code}` });
let takeGate: Promise<void> | null = null;
function serve() {
  posts = []; takeGate = null; onScan = (_path, code) => reserved(code);
  requests = [kit("1", "КБ1", "Новая", [line("1-a", "a"), line("1-b", "b"), line("1-c", "c")])];
  found = answer([item("a"), item("b"), item("c")]);
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = decodeURIComponent(String(input));
    if (path === STAFF_PATH) return staffResponse();
    if (init?.method === "POST") {
      const body = JSON.parse(String(init.body)) as Record<string, unknown>;
      posts.push({ path, body });
      if (path.endsWith("/scan-grn")) return onScan(path, String(body.code));
      if (path.endsWith("/take-items") && takeGate) await takeGate;
      return json({ message: "Взято", items: [], requests: [] });
    }
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests, next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path.startsWith("/api/issues/found?")) return json({ projects: {} });
    if (path.endsWith("/found")) return json(found);
    throw new Error(`Unexpected request: ${path}`);
  });
}
const scans = () => posts.filter((post) => post.path.endsWith("/scan-grn")).map((post) => [post.path, post.body.code]);
const HERE = "/api/issues/projects/713К.4/scan-grn";
async function open() {
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click((await screen.findAllByRole("button", { name: /^Открыть 713К\.4/ }))[0]);
  const dialog = await screen.findByRole("dialog", { name: "713К.4" });
  await within(dialog).findAllByRole("checkbox");
  return dialog;
}

/* Сканер: клавиши по 5 мс туда, где сейчас фокус; Enter и пробел нажимают кнопку, если их не отменили, — как в браузере. */
let clock = 10_000;
function press(key: string, gap = 5) {
  clock += gap;
  const at = (document.activeElement ?? document.body) as HTMLElement;
  const event = createEvent.keyDown(at, { key });
  Object.defineProperty(event, "timeStamp", { value: clock });
  const goes = fireEvent(at, event);
  if (goes && at instanceof HTMLInputElement && ["text", "search"].includes(at.type) && key.length === 1) fireEvent.change(at, { target: { value: at.value + key } });
  if (goes && key === "Enter" && at instanceof HTMLButtonElement) fireEvent.click(at);
  else if (goes && key === "Enter" && at instanceof HTMLInputElement && at.form) fireEvent.submit(at.form);
  if (goes && key === " " && at.matches("button, input[type=checkbox]")) fireEvent.click(at);
}
const scan = (code: string, end = "Enter") => { for (const key of code) press(key); press(end); };
/** Щелчок мышью: фокус на кнопке, как в браузере. */
const click = (element: HTMLElement) => { element.focus(); fireEvent.click(element); };
const tick = (dialog: HTMLElement, key: string) => within(dialog).getByRole("checkbox", { name: `Взять: Деталь ${key}` });

beforeEach(() => { window.localStorage.removeItem("erp.fulfillment.view"); clock += 5000; serve(); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

// ---- скан -----------------------------------------------------------------------------------------------------------------

it("a scan after «Взять», after a click on a tick and with the focus nowhere all reserve the box; the scanner's Enter presses nothing", async () => {
  const dialog = await open();
  scan("PPM.26.000001");
  await within(dialog).findByText("PPM.26.000001 → 713К.4 КБ1: 4 шт");
  click(within(dialog).getByRole("button", { name: "Взять 4 шт: Деталь a" }));
  scan("PPM.26.000002");
  await waitFor(() => expect(scans()).toHaveLength(2));
  await waitFor(() => expect(tick(dialog, "b")).toBeEnabled());
  click(tick(dialog, "b"));
  expect(tick(dialog, "b")).not.toBeChecked();
  scan("PPM.26.000003");
  await waitFor(() => expect(scans()).toHaveLength(3));
  expect(tick(dialog, "b")).not.toBeChecked();
  (document.activeElement as HTMLElement).blur();
  scan("PPM.26 000004", "Tab");   // пробел внутри кода, конец — Tab
  await waitFor(() => expect(scans()).toEqual([[HERE, "PPM.26.000001"], [HERE, "PPM.26.000002"], [HERE, "PPM.26.000003"], [HERE, "PPM.26 000004"]]));
  expect(posts.filter((post) => post.path.endsWith("/take-items"))).toHaveLength(1);
});

it("a scan while «Взять» is on its way waits for the answer and is sent then; a second end of the same scan presses nothing", async () => {
  let release = () => {};
  takeGate = new Promise((resolve) => { release = resolve; });
  const dialog = await open();
  click(within(dialog).getByRole("button", { name: "Взять 4 шт: Деталь a" }));
  scan("PPM.26.000002"); press("Enter"); press("Tab");
  expect(await within(dialog).findByText("Ставлю в резерв: PPM.26.000002")).toBeInTheDocument();
  expect(scans()).toEqual([]);
  release();
  await waitFor(() => expect(scans()).toEqual([[HERE, "PPM.26.000002"]]));
  expect(posts.filter((post) => post.path.endsWith("/take-items"))).toHaveLength(1);
});

it("a scan typed over search words sends the code alone, not glued to them", async () => {
  const dialog = await open();
  const field = within(dialog).getByRole("searchbox", { name: "Скан ГРН или поиск по набору" });
  field.focus();
  fireEvent.change(field, { target: { value: "деталь" } });
  scan("PPM.26.000001");
  await waitFor(() => expect(scans()).toEqual([[HERE, "PPM.26.000001"]]));
  await waitFor(() => expect(field).toHaveValue(""));
});

it("a box of another order: a question first, then the reserve with «отменить»; a fast next scan does not wipe the question", async () => {
  onScan = (path, code) => path !== HERE ? reserved(code, "901К.1") : code === "PPM.26.000099"
    ? json({ detail: "PPM.26.000099 (DT06): в заявках проекта 713К.4 нет ждущей позиции с этим артикулом — подберите позицию вручную" }, 422) : reserved(code);
  const dialog = await open();
  scan("PPM.26.000099");
  scan("PPM.26.000001");
  const ask = await within(dialog).findByRole("button", { name: "Поставить другому заказу" });
  await within(dialog).findByText("PPM.26.000001 → 713К.4 КБ1: 4 шт");
  expect(scans()).toEqual([[HERE, "PPM.26.000099"], [HERE, "PPM.26.000001"]]);
  const line_ = ask.closest(".kit-note-line")!;
  expect(line_).toHaveTextContent("PPM.26.000099 (DT06): в заявках проекта 713К.4 нет ждущей позиции с этим артикулом. Поставить в резерв заказу, который её ждёт?");
  await waitFor(() => expect(ask).toBeEnabled());
  click(ask);
  expect(document.activeElement).not.toBe(ask);
  expect(await within(dialog).findByText("Проект 901К.1: PPM.26.000099 → 901К.1 КБ1: 4 шт")).toBeInTheDocument();
  expect(scans()[2]).toEqual(["/api/issues/scan-grn", "PPM.26.000099"]);
  await waitFor(() => expect(within(dialog).getByRole("button", { name: "отменить" })).toBeEnabled());
  click(within(dialog).getByRole("button", { name: "отменить" }));
  await waitFor(() => expect(posts.at(-1)).toMatchObject({ path: "/api/issues/projects/901К.1/scan-grn/undo", body: { scan_id: "scan-PPM.26.000099" } }));
});

it("a box that is empty or unknown is refused without the question; the refusal stays until it is closed", async () => {
  onScan = (_path, code) => json({ detail: `ГРН ${code} не найден на складе — подберите позицию вручную` }, 422);
  const dialog = await open();
  scan("PPM.26.000077");
  expect(await within(dialog).findByText("ГРН PPM.26.000077 не найден на складе — подберите позицию вручную")).toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: "Поставить другому заказу" })).not.toBeInTheDocument();
  onScan = (_path, code) => reserved(code);
  scan("PPM.26.000001");
  await within(dialog).findByText("PPM.26.000001 → 713К.4 КБ1: 4 шт");
  const refused = within(dialog).getByText(/PPM\.26\.000077/).closest(".kit-note-line") as HTMLElement;
  click(within(refused).getByRole("button", { name: "Убрать сообщение" }));
  expect(within(dialog).queryByText(/PPM\.26\.000077/)).not.toBeInTheDocument();
});

it.each<[string, Record<string, unknown>, string, boolean]>([
  ["another colour, by the rule", { reason: "lookalike", rule: "other_colour" }, "партия синяя, в КБ1 красный, единица партии (м) не совпадает с позицией (шт)", false],
  ["another colour, no rule in the answer", { reason: "lookalike" }, "партия синяя, в КБ1 красный — возьмите через «Выбрать…»", false],
  ["a rule of tomorrow", { reason: "lookalike", rule: "something_new" }, "слова сервера про «Выбрать…»", true],
  ["any other refusal", { reason: "no_waiting_position" }, "нет ждущей позиции с этим артикулом", true],
])("the window adds its own advice only when the refusal has none, the row is pointed at either way — %s", async (_name, code, words, hinted) => {
  found = answer([item("a", { group: "similar", take: "0", match: "fuzzy-other_colour", note: "другой цвет: партия синяя, в КБ красный" }), item("b")]);
  onScan = (_path, grn) => json({ detail: `${grn}: ${words}`, ...code }, 422);
  const dialog = await open();
  scan("PPM.26.00000a");
  const text = (await within(dialog).findByText((content) => content.includes(words))).textContent ?? "";
  expect(text.includes("В этом заказе она похожа на «Деталь a»")).toBe(hinted);
  if (!hinted) expect(text).toBe(`PPM.26.00000a: ${words}`);
  expect(dialog.querySelector('[data-kit-item="a"]')).toHaveClass("is-focus");
});

it("a late answer after the window is closed sends no queued code", async () => {
  let release = () => {};
  onScan = async (_path, code) => { await new Promise<void>((resolve) => { release = resolve; }); return reserved(code); };
  const dialog = await open();
  scan("PPM.26.000001"); scan("PPM.26.000002");
  await within(dialog).findByText("Ставлю в резерв: PPM.26.000001 · в очереди ещё 1");
  click(within(dialog).getByRole("button", { name: "Закрыть" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Закрыть без сохранения?" })).getByRole("button", { name: "Закрыть без сохранения" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  release();
  await new Promise((resolve) => setTimeout(resolve, 30));
  expect(scans()).toHaveLength(1);
});

/* Повторный скан: сервер отказывает, а коробка уже в резерве — «отменить» остаётся, вопроса нет, второго резерва нет. */
const taken = (code: string, detail: string) => json({ detail: `${code} (A-a): ${detail}` }, 422);
it.each([["in the queue", true], ["after the answer", false]])("the same box scanned twice (%s): «уже в резерве», the first line keeps «отменить», no question", async (_name, queued) => {
  let count = 0;
  onScan = (_path, code) => {
    count += 1;
    if (count > 1) return taken(code, "в проекте 713К.4 эта позиция уже набрана — ни одна КБ её не ждёт");
    requests = [{ ...requests[0], version: 2, lines: [line("1-a", "a", { reserved: "4", lot: { ...lotOf("000001"), id: "l" } }), ...requests[0].lines.slice(1)] }];
    return reserved(code);
  };
  const dialog = await open();
  scan("PPM.26.000001");
  if (!queued) await waitFor(() => expect(within(dialog).queryByText(/^Ставлю в резерв/)).not.toBeInTheDocument());
  scan("PPM.26.000001");
  expect(await within(dialog).findByText("PPM.26.000001 уже в резерве: 713К.4 КБ1. Повторный скан ничего не изменил.")).toBeInTheDocument();
  expect(within(dialog).getByText("PPM.26.000001 → 713К.4 КБ1: 4 шт")).toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: "Поставить другому заказу" })).not.toBeInTheDocument();
  await waitFor(() => expect(within(dialog).getByRole("button", { name: "отменить" })).toBeEnabled());
  click(within(dialog).getByRole("button", { name: "отменить" }));
  await waitFor(() => expect(posts.at(-1)).toMatchObject({ path: "/api/issues/projects/713К.4/scan-grn/undo", body: { scan_id: "scan-PPM.26.000001" } }));
  await waitFor(() => expect(within(dialog).queryByText(/PPM\.26\.000001/)).not.toBeInTheDocument());
});

it("a box given to another order and scanned again is not offered a second time", async () => {
  onScan = (path, code) => path === HERE ? taken(code, "в заявках проекта 713К.4 нет ждущей позиции с этим артикулом — подберите позицию вручную") : reserved(code, "901К.1");
  const dialog = await open();
  scan("PPM.26.000099");
  const ask = await within(dialog).findByRole("button", { name: "Поставить другому заказу" });
  await waitFor(() => expect(ask).toBeEnabled());
  click(ask);
  scan("PPM.26.000099");  // пришёл, пока ставим другому заказу
  expect(await within(dialog).findByText("PPM.26.000099 уже в резерве: 901К.1 КБ1. Повторный скан ничего не изменил.")).toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: "Поставить другому заказу" })).not.toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "отменить" })).toBeInTheDocument();
  expect(scans().filter(([path]) => path === "/api/issues/scan-grn")).toHaveLength(1);
});

it("a box given to a request without a project (server: project \"\") and scanned again is not offered a second time", async () => {
  onScan = (path, code) => path === HERE ? taken(code, "в заявках проекта 713К.4 нет ждущей позиции с этим артикулом — подберите позицию вручную")
    : json({ message: `${code} → 708К.2 · КБ1: 4 шт`, project: "", lot_id: "l", grn: code, package: "", article: "DT06", name: "Вилка", unit: "шт", kb: "", reserved: "4", remaining: "0", waiting_kb: "",
      waiting_kb_need: "0", bindings: [], versions: { m: 2 }, scan_id: null });
  const dialog = await open();
  scan("PPM.26.000099");
  const ask = await within(dialog).findByRole("button", { name: "Поставить другому заказу" });
  await waitFor(() => expect(ask).toBeEnabled());
  click(ask);
  expect(await within(dialog).findByText("Заявка без проекта: PPM.26.000099 → 708К.2 · КБ1: 4 шт")).toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: "отменить" })).not.toBeInTheDocument();  // у ручной заявки отмены нет
  await waitFor(() => expect(within(dialog).queryByText(/^Ставлю в резерв/)).not.toBeInTheDocument());
  scan("PPM.26.000099");
  expect(await within(dialog).findByText("PPM.26.000099 уже в резерве: заявка без проекта. Повторный скан ничего не изменил.")).toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: "Поставить другому заказу" })).not.toBeInTheDocument();
  expect(scans().filter(([path]) => path === "/api/issues/scan-grn")).toHaveLength(1);
});

it("a refusal with an unknown reason code speaks the server's words, whatever they say: no question, no «уже в резерве»", async () => {
  const detail = "PPM.26.000001 (A-a): в заявках проекта 713К.4 нет ждущей позиции с этим артикулом";
  let count = 0;
  onScan = (_path, code) => (count += 1) === 1 ? reserved(code) : json({ detail, reason: "something_new" }, 422);
  const dialog = await open();
  scan("PPM.26.000001"); scan("PPM.26.000001");
  expect(await within(dialog).findByText(detail)).toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: "Поставить другому заказу" })).not.toBeInTheDocument();
  expect(within(dialog).queryByText(/уже в резерве/)).not.toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "отменить" })).toBeInTheDocument();
});

// Отказы сервера (pick_scan.py, kit_pick_scan.py, application.py): вопрос — только на «нет ждущей позиции».
it.each([
  ["nobody waits here", "PPM.26.000099 (DT06): в заявках проекта 713К.4 нет ждущей позиции с этим артикулом — подберите позицию вручную", true],
  ["already picked", "PPM.26.000099 (DT06): в проекте 713К.4 эта позиция уже набрана — ни одна КБ её не ждёт", false],
  ["quarantine", "PPM.26.000099: партия в карантине — подберите вручную", false],
  ["held", "PPM.26.000099: партия на удержании — подберите вручную", false],
  ["another unit", "Единица партии (шт) не совпадает с позицией (кг) — подберите вручную", false],
  ["reserve of another КБ", "PPM.26.000099 (DT06): партию держит резерв КБ2 проекта 713К.4 — подберите вручную", false],
  ["nothing free", "У выбранных партий нет доступного остатка", false],
  ["several packages", "У ГРН PPM.26.000099 несколько пакетов (1, 2) — отсканируйте этикетку пакета или подберите вручную", false],
  ["empty", "ГРН PPM.26.000099: партия пуста — на складе ничего не осталось", false],
  ["unknown", "ГРН PPM.26.000099 не найден на складе — подберите позицию вручную", false],
])("a refusal speaks the server's words; the other-order question only when nobody waits here — %s", async (_name, detail, asks) => {
  onScan = () => json({ detail }, 422);
  const dialog = await open();
  scan("PPM.26.000099");
  const alert = await within(dialog).findByRole("alert");
  if (asks) expect(alert).toHaveTextContent("Поставить в резерв заказу, который её ждёт?");
  else expect(alert).toHaveTextContent(detail);
  expect(within(dialog).queryAllByRole("button", { name: "Поставить другому заказу" })).toHaveLength(asks ? 1 : 0);
});

it("to a КБ tab and back while a box is on its way: the answer reaches the table on screen, a new scan waits for the first", async () => {
  let release = () => {};
  onScan = async (_path, code) => { if (code === "PPM.26.000001") await new Promise<void>((resolve) => { release = resolve; }); return reserved(code); };
  const dialog = await open();
  scan("PPM.26.000001");
  await within(dialog).findByText("Ставлю в резерв: PPM.26.000001");
  fireEvent.click(within(dialog).getByRole("tab", { name: /^КБ1/ }));
  fireEvent.click(within(dialog).getByRole("tab", { name: "Весь заказ" }));
  expect(await within(dialog).findByText("Ставлю в резерв: PPM.26.000001")).toBeInTheDocument();
  scan("PPM.26.000002");
  expect(await within(dialog).findByText("Ставлю в резерв: PPM.26.000001 · в очереди ещё 1")).toBeInTheDocument();
  expect(scans()).toHaveLength(1);
  release();
  await waitFor(() => expect(scans()).toEqual([[HERE, "PPM.26.000001"], [HERE, "PPM.26.000002"]]));
  expect(await within(dialog).findByText("PPM.26.000002 → 713К.4 КБ1: 4 шт")).toBeInTheDocument();
});

it("the answer that comes while the КБ tab is open is there on return, and the window closes without a question", async () => {
  let release = () => {};
  onScan = async (_path, code) => { await new Promise<void>((resolve) => { release = resolve; }); return reserved(code); };
  const dialog = await open();
  scan("PPM.26.000001");
  await within(dialog).findByText("Ставлю в резерв: PPM.26.000001");
  fireEvent.click(within(dialog).getByRole("tab", { name: /^КБ1/ }));
  release();
  await new Promise((resolve) => setTimeout(resolve, 30));
  fireEvent.click(within(dialog).getByRole("tab", { name: "Весь заказ" }));
  expect(await within(dialog).findByText("PPM.26.000001 → 713К.4 КБ1: 4 шт")).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole("tab", { name: /^КБ1/ }));
  click(within(dialog).getByRole("button", { name: "Закрыть" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
});

/* Код причины (`reason` рядом с `detail`) решает, что бы ни говорил текст: текст здесь у всех один и «подсказывает» вопрос.
   `placed` — коробку уже ставили из этого окна. */
const WORDS = "PPM.26.000001 (A-a): слова сервера, нет ждущей позиции, уже набрана";
type Answer = "question" | "in reserve" | "search" | "words";
it.each<[string, Answer, Answer]>([
  ["no_waiting_position", "question", "in reserve"], ["already_picked", "words", "in reserve"], ["no_free_stock", "words", "in reserve"], ["not_a_grn", "words", "words"],
  ...["lot_not_found", "lot_empty", "not_issuable", "several_packages", "no_project", "request_gone", "lookalike", "unit_mismatch", "held_by_other_kb", "changed", "a_code_of_tomorrow", "toString"]
    .map((reason): [string, Answer, Answer] => [reason, "words", "words"]),
])("the server's reason decides, not its text — %s", async (reason, fresh, placed) => {
  const dialog = await open();
  const field = within(dialog).getByRole("searchbox", { name: "Скан ГРН или поиск по набору" });
  const seen = async (): Promise<Answer> => {
    await waitFor(() => expect(within(dialog).queryByText(/^Ставлю в резерв/)).not.toBeInTheDocument());
    if ((field as HTMLInputElement).value === "PPM.26.000001") { expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument(); return "search"; }
    if (within(dialog).queryByRole("button", { name: "Поставить другому заказу" })) return "question";
    if (within(dialog).queryByText(/уже в резерве/)) return "in reserve";
    return within(dialog).queryByText(WORDS) ? "words" : Promise.reject(new Error("a silent refusal"));
  };
  const refuse = () => json({ detail: WORDS, reason }, 422);
  onScan = refuse;
  scan("PPM.26.000001");
  await waitFor(() => expect(scans()).toHaveLength(1));
  expect(await seen()).toBe(fresh);
  for (const x of within(dialog).queryAllByRole("button", { name: "Убрать сообщение" })) fireEvent.click(x);
  onScan = (_path, code) => {
    requests = [{ ...requests[0], version: 2, lines: [line("1-a", "a", { reserved: "4", lot: { ...lotOf("000001"), id: "l" } }), ...requests[0].lines.slice(1)] }];
    return reserved(code);
  };
  scan("PPM.26.000001");
  await within(dialog).findByText("PPM.26.000001 → 713К.4 КБ1: 4 шт");
  onScan = refuse;
  scan("PPM.26.000001");
  await waitFor(() => expect(scans()).toHaveLength(3));
  expect(await seen()).toBe(placed);
  expect(within(dialog).getByRole("button", { name: "отменить" })).toBeInTheDocument();
});

const NO_LABEL = "«4607001234567» — не этикетка ГРН: отсканируйте ГРН партии или подберите позицию вручную";
it.each([["with the reason code", { reason: "not_a_grn" }], ["old server, by the text", {}]])("not a ГРН label (%s): typed by hand — a search; a stranger's sticker from the scanner — the server's words over a full table", async (_name, extra) => {
  onScan = (_path, code) => json({ detail: NO_LABEL.replace("4607001234567", code), ...extra }, 422);
  const dialog = await open();
  const field = within(dialog).getByRole("searchbox", { name: "Скан ГРН или поиск по набору" });
  const rows = () => within(dialog).getAllByRole("row").filter((row) => row.hasAttribute("data-kit-item"));
  scan("4607001234567");
  expect(await within(dialog).findByText(NO_LABEL)).toBeInTheDocument();
  expect(field).toHaveValue("");
  expect(rows()).toHaveLength(3);
  expect(within(dialog).queryByRole("button", { name: "Поставить другому заказу" })).not.toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole("button", { name: "Убрать сообщение" }));
  // Наклейка полки: по ней есть строки — это поиск и со сканера.
  await waitFor(() => expect(within(dialog).queryByText(/^Ставлю в резерв/)).not.toBeInTheDocument());
  scan("PPM.26.00000b");
  await waitFor(() => expect(field).toHaveValue("PPM.26.00000b"));
  expect(rows()).toHaveLength(1);
  // Набрано руками — поиск, даже если ничего не нашлось.
  fireEvent.change(field, { target: { value: "4607001234567" } });
  fireEvent.submit((field as HTMLInputElement).form!);
  await waitFor(() => expect(scans()).toHaveLength(3));
  await waitFor(() => expect(field).toHaveValue("4607001234567"));
  expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
  expect(within(dialog).getByText(/^По запросу ничего нет/)).toBeInTheDocument();
});

function Listener({ onCode }: { onCode: (code: string) => void }) {
  useScanAnywhere(onCode, true);
  const [open_, setOpen] = useState(false);
  return <><input aria-label="Причина" /><button type="button" onClick={() => setOpen(true)}>окно</button>
    {open_ && <PageWindow label="Окно" close={() => setOpen(false)}><button type="button">внутри</button></PageWindow>}</>;
}
it("useScanAnywhere on a page: any focus but a typed field; a window on top takes its own keys; hand typing is not a scan", () => {
  const got = vi.fn();
  render(<Listener onCode={got} />);
  scan("PPM.26.000001");
  screen.getByRole("textbox", { name: "Причина" }).focus();
  scan("PPM.26.000002");
  expect(screen.getByRole("textbox", { name: "Причина" })).toHaveValue("PPM.26.000002");
  (document.activeElement as HTMLElement).blur();
  for (const key of "PPM.26.000003") press(key, 120);
  press("Enter", 120);
  screen.getByRole("button", { name: "окно" }).click();
  return waitFor(() => screen.getByRole("dialog")).then(() => { scan("PPM.26.000004"); expect(got.mock.calls).toEqual([["PPM.26.000001"]]); });
});

it("the board takes a scan with the focus beside its field", async () => {
  render(<FulfillmentPage principal={principal} mode="all" />);
  await screen.findAllByRole("button", { name: /^Открыть 713К\.4/ });
  (document.activeElement as HTMLElement).blur();
  scan("PPM.26.000001");
  await waitFor(() => expect(scans()).toEqual([["/api/issues/scan-grn", "PPM.26.000001"]]));
});

// ---- галочки --------------------------------------------------------------------------------------------------------------

it("ticks stay as the person left them over two new «найдено» answers, a row that went away and came back, and a visit to a КБ tab", async () => {
  const dialog = await open();
  click(tick(dialog, "a"));                       // снята
  const states = () => ["a", "b", "c"].map((key) => (within(dialog).queryByRole("checkbox", { name: `Взять: Деталь ${key}` }) as HTMLInputElement | null)?.checked ?? null);
  expect(states()).toEqual([false, true, true]);
  // «c» взята (пропала из берущихся), пришла новая версия заявок — новый ответ склада.
  const reread = async (next: FulfillmentFoundItem[]) => {
    found = answer(next);
    requests = requests.map((request) => ({ ...request, version: request.version + 1 }));
    scan("PPM.26.000001");
    const at = scans().length;
    await waitFor(() => expect(scans().length).toBeGreaterThanOrEqual(at));
  };
  await reread([item("a"), item("b"), item("c", { group: "absent", take: "0", lots: [] })]);
  await waitFor(() => expect(states()).toEqual([false, true, null]));
  // «c» была отмечена, и её партия пропала: галочка снята, об этом сказано; вернулась партия — сама галочка не вернётся.
  expect(await within(dialog).findByText("Галочка снята, свободной партии больше нет: «Деталь c» (была PPM.26.00000c)")).toBeInTheDocument();
  await reread([item("a", { lots: [foundLot("000009", "7")] }), item("b"), item("c")]);
  await waitFor(() => expect(states()).toEqual([false, true, false]));
  fireEvent.click(within(dialog).getByRole("tab", { name: /^КБ1/ }));
  fireEvent.click(within(dialog).getByRole("tab", { name: "Весь заказ" }));
  await waitFor(() => expect(states()).toEqual([false, true, false]));
  expect(within(dialog).getByText("PPM.26.000001 → 713К.4 КБ1: 4 шт")).toBeInTheDocument();
});

it("«Отметить все найденные» off, then «Взять» in one row: the other ticks do not come back", async () => {
  const dialog = await open();
  click(within(dialog).getByRole("checkbox", { name: "Отметить все найденные" }));
  expect(within(dialog).getByRole("button", { name: "Взять отмеченные (0)" })).toBeDisabled();
  found = answer([item("a", { group: "picked", take: "0", waiting: "0", taken: "4" }), item("b"), item("c")]);
  requests = requests.map((request) => ({ ...request, version: 2 }));
  click(within(dialog).getByRole("button", { name: "Взять 4 шт: Деталь a" }));
  await waitFor(() => expect(within(dialog).queryByRole("button", { name: "Взять 4 шт: Деталь a" })).not.toBeInTheDocument());
  expect(within(dialog).getByRole("button", { name: "Взять отмеченные (0)" })).toBeDisabled();
});

// ---- строки: выданные КБ, тупики, место -------------------------------------------------------------------------------------

/* КБ1 выдана, КБ2 на полке выдачи, КБ3 набирается. */
const three = () => [
  kit("1", "КБ1", "Готово", [line("1-a", "a", { requirement: "10", issued: "10", lot: lotOf("000001") }), line("1-z", "z", { requirement: "2", issued: "2", lot: lotOf("000002", "2D2") })]),
  kit("2", "КБ2", "Готов к выдаче", [line("2-a", "a", { requirement: "5", reserved: "5", lot: lotOf("000001") }), line("2-y", "y", { requirement: "3", reserved: "3", lot: lotOf("000003") })]),
  kit("3", "КБ3", "Новая", [line("3-a", "a", { requirement: "7" })]),
];
const openItem = (extra: Partial<FulfillmentFoundItem> = {}) => item("a", { need: "7", waiting: "7", take: "7", line_ids: ["3-a"], kbs: [{ request_id: "3", kb: "КБ3", need: "7", taken: "0", waiting: "7", take: "7" }], ...extra });
/** Новый ответ сервера (F06): закрытые и лежащие на полке КБ — в `items[]`, суммы уже по всем КБ. */
const wholeAnswer = () => answer([
  openItem({ need: "22", taken: "15", line_ids: ["3-a"], picked_ids: ["1-a", "2-a"], ...{ issued: "10" }, kbs: [
    { request_id: "1", kb: "КБ1", need: "10", taken: "10", waiting: "0", take: "0", issued: "10", closed: true }, { request_id: "2", kb: "КБ2", need: "5", taken: "5", waiting: "0", take: "0", issued: "0", closed: true },
    { request_id: "3", kb: "КБ3", need: "7", taken: "0", waiting: "7", take: "7" }] as FulfillmentFoundItem["kbs"] }),
  item("z", { need: "2", taken: "2", waiting: "0", take: "0", group: "picked", line_ids: [], picked_ids: ["1-z"], kbs: [{ request_id: "1", kb: "КБ1", need: "2", taken: "2", waiting: "0", take: "0" }], lots: [foundLot("000002", "0", "2D2")] }),
  item("y", { need: "3", taken: "3", waiting: "0", take: "0", group: "picked", line_ids: [], picked_ids: ["2-y"], kbs: [{ request_id: "2", kb: "КБ2", need: "3", taken: "3", waiting: "0", take: "0" }], lots: [foundLot("000003", "0")] }),
]);

it.each([["today's answer (open КБ only)", () => answer([openItem()])], ["the new answer (every КБ, F06)", wholeAnswer]])("one issued, one shelved, one open КБ: every position stays, «Нужно» is the sum of the КБ columns — %s", (_name, body) => {
  const all = three();
  const rows = kitRows(body(), all);
  expect(rows.map((row) => [row.item.name, row.need, row.taken, row.left, row.action, row.state])).toEqual([
    ["Деталь a", 22, 15, 7, "take", "найдено"], ["Деталь y", 3, 3, 0, "", "взято"], ["Деталь z", 2, 2, 0, "", "выдано"]]);
  for (const row of rows) expect(all.reduce((sum, request) => sum + (kbCell(row, request)?.need ?? 0), 0)).toBe(row.need);
  expect(all.map((request) => kbCell(rows[0], request)?.state)).toEqual(["issued", "ready", "stock"]);
  expect(rows[0].kbs).toEqual(["КБ1", "КБ2", "КБ3"]);
});

/* Сервер (F06) складывает в `taken` и выданные КБ: взятое КБ1 — не «часть взята» у КБ2, которая только ждёт похожую партию. */
const kb = (id: string, name: string, taken: string, waiting: string, closed?: boolean) => ({ request_id: id, kb: name, need: "4", taken, waiting, take: "0", ...(closed === undefined ? {} : { closed }) });
const waitingBeside = (note: string, match: string, kbs: FulfillmentFoundItem["kbs"], extra: Partial<FulfillmentFoundItem> = {}) => kitRows(answer([item("a", { group: "similar", need: "8", taken: "4", waiting: "4", take: "0",
  note, match, kbs, lots: [foundLot("000005", "9")], line_ids: ["2-a"], picked_ids: ["1-a"], ...extra })]),
  [kit("1", "КБ1", kbs[0] && (kbs[0] as { closed?: boolean }).closed ? "Готово" : "Недоукомплектован", [line("1-a", "a", { issued: "4", lot: lotOf("000001") })]), kit("2", "КБ2", "Новая", [line("2-a", "a")])])[0];
it.each([
  ["a lookalike", "похожий артикул", "fuzzy-article", { check: "похожий артикул — проверьте", rest: "" }],
  ["the same КД article, another name", "тот же артикул КД, наименование другое — проверьте", "exact-kd", { check: "тот же артикул КД, наименование другое — проверьте", rest: "" }],
  ["another unit", "другая единица", "exact", { check: "", rest: "другая единица" }],
])("an issued КБ1 beside a waiting КБ2 makes no shortage: only the warning — %s", (_name, note, match, expected) => {
  const row = waitingBeside(note, match, [kb("1", "КБ1", "4", "0", true), kb("2", "КБ2", "0", "4", false)]);
  expect(row).toMatchObject(expected);
  expect(row.note).not.toMatch(/не хватает/);
});
it("a real shortage is still written: an open КБ has a part (new and old answer), the lots are not enough beside an issued КБ", () => {
  const partly = [kb("1", "КБ1", "4", "0", true), { ...kb("2", "КБ2", "1", "3", false) }];
  expect(waitingBeside("похожий артикул", "fuzzy-article", partly, { waiting: "3", taken: "5" }).rest).toBe("не хватает 3 шт");
  expect(waitingBeside("похожий артикул", "fuzzy-article", [kb("1", "КБ1", "4", "0"), kb("2", "КБ2", "0", "4")]).rest).toBe("не хватает 4 шт");
  expect(waitingBeside("", "exact", [kb("1", "КБ1", "4", "0", true), { ...kb("2", "КБ2", "0", "4", false), take: "1" }], { group: "short", take: "1" }).rest).toBe("не хватает 3 шт");
});

it("a reserve on the handout shelf has no «Снять резерв» (the server refuses it); a wholly closed order shows what was issued", () => {
  const all = three();
  const view = render(<KitTable project="713К.4" requests={all} found={wholeAnswer()} lots={[]} busy={false} canEdit run={() => {}} />);
  fireEvent.click(screen.getByRole("button", { name: "Ещё действия: Деталь a" }));
  expect(screen.getAllByRole("menuitem").map((entry) => entry.textContent)).not.toContainEqual(expect.stringMatching(/^Снять резерв/));
  view.unmount();
  render(<KitTable project="713К.4" requests={all.slice(0, 1)} found={answer([])} lots={[]} busy={false} canEdit run={() => {}} />);
  expect(screen.queryByText("Позиций нет.")).not.toBeInTheDocument();
  expect(screen.getAllByRole("row").slice(1).map((row) => row.getAttribute("data-kit-item"))).toHaveLength(2);
  expect(screen.queryByRole("button", { name: /^(Взять|Выбрать|Есть, не заведено)/ })).not.toBeInTheDocument();
});

it("a wholly issued order offers nothing to do: no scan field, no grey step, no «Отмена»; a scan says where to go", async () => {
  requests = three().slice(0, 1).map((request) => ({ ...request, at_closed: new Date().toISOString(), at_issued: new Date().toISOString() }));
  found = answer([]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click((await screen.findAllByRole("button", { name: /^Открыть 713К\.4/ }))[0]);
  const dialog = await screen.findByRole("dialog", { name: "713К.4" });
  expect(await within(dialog).findByText("Все КБ проекта уже выданы")).toBeInTheDocument();
  expect(within(dialog).queryByRole("searchbox")).not.toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: /^(Отмена|Выдать комплекты)$/ })).not.toBeInTheDocument();
  expect(within(dialog).queryByRole("checkbox")).not.toBeInTheDocument();
  scan("PPM.26.000001");
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("PPM.26.000001: в резерв не встала — все КБ этого заказа выданы.");
  expect(scans()).toEqual([]);
});

it.each([
  ["today: similar with nothing free, part taken", { taken: "25", note: "не хватает: КБ1 — 15 шт", lots: [foundLot("000001", "0")] }, "не хватает 15 шт"],
  ["today: «у других заявок» about this order's own lot", { taken: "0", note: "по наименованию есть PPM.26.000001, но занята: в резерве у других заявок", lots: [foundLot("000001", "0")] }, "свободного нет: PPM.26.000001 в резерве, в том числе у этого заказа"],
  ["today: held by others", { taken: "0", note: "по наименованию есть PPM.26.000008, но занята: в резерве у других заявок", lots: [foundLot("000008", "0")] }, "по наименованию есть PPM.26.000008, но занята: в резерве у других заявок"],
  ["new: the whole lot is in this order", { taken: "0", nothing_to_take: true, note: "PPM.26.000001: вся партия уже взята в этот заказ", lots: [foundLot("000001", "25")] }, "PPM.26.000001: вся партия уже взята в этот заказ"],
  ["new: the free rest is counted for another КБ", { taken: "0", nothing_to_take: true, note: "PPM.26.000001: свободный остаток партии посчитан для КБ1 этого заказа", lots: [foundLot("000001", "4")] }, "PPM.26.000001: свободный остаток партии посчитан для КБ1 этого заказа"],
  ["new: part taken, the note keeps the shortage and names the holder", { taken: "25", nothing_to_take: true, note: "не хватает: КБ1 — 15 шт; PPM.26.000001: вся партия уже взята в этот заказ", lots: [foundLot("000001", "0")] }, "не хватает: КБ1 — 15 шт; PPM.26.000001: вся партия уже взята в этот заказ"],
  ["new: part taken, only the holder", { taken: "25", nothing_to_take: true, note: "PPM.26.000001: вся партия уже взята в этот заказ", lots: [foundLot("000001", "0")] }, "не хватает 15 шт · PPM.26.000001: вся партия уже взята в этот заказ"],
])("a position with nothing left to take is no lookalike: «Есть, не заведено…» and the reason in the row — %s", (_name, extra, rest) => {
  const request = kit("1", "КБ1", "Недоукомплектован", [line("1-a", "a", { requirement: "15" }), line("1-t", "a", { requirement: "25", reserved: "25", lot: lotOf("000001") })]);
  const need = Number(extra.taken) + 15;
  const [row] = kitRows(answer([item("a", { group: "similar", take: "0", waiting: "15", need: String(need), picked_ids: extra.taken === "0" ? [] : ["1-t"],
    kbs: [{ request_id: "1", kb: "КБ1", need: String(need), taken: extra.taken, waiting: "15", take: "0" }], ...extra } as Partial<FulfillmentFoundItem>)]), [request]);
  expect(row).toMatchObject({ action: "offbook", rest, check: "" });
  expect(kbCell(row, request)!.text).not.toMatch(/похожая|нет на складе/);
});

it("the footer does not send to lookalikes when there are none; a free lookalike still opens «Выбрать…», Esc closes the picker and not the window", async () => {
  found = answer([item("a", { group: "similar", take: "0", taken: "1", note: "не хватает: КБ1 — 4 шт", lots: [foundLot("000001", "0")], kbs: [{ request_id: "1", kb: "КБ1", need: "5", taken: "1", waiting: "4", take: "0" }] }),
    item("b", { group: "similar", take: "0", note: "похожий артикул", match: "fuzzy-article", lots: [foundLot("000005", "9")] })]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click((await screen.findAllByRole("button", { name: /^Открыть 713К\.4/ }))[0]);
  const dialog = await screen.findByRole("dialog", { name: "713К.4" });
  expect(await within(dialog).findByText("Проверьте похожие партии: 1 поз.")).toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: "Выбрать партию: Деталь a" })).not.toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole("button", { name: "Выбрать партию: Деталь b" }));
  const search = within(dialog).getByRole("searchbox", { name: /^Поиск партии/ });
  search.focus();
  // Выбор открыт — Tab с последней кнопки окна всё равно остаётся в окне.
  const last = within(dialog).getAllByRole("button").filter((button) => !(button as HTMLButtonElement).disabled).at(-1)!;
  last.focus();
  expect(fireEvent.keyDown(last, { key: "Tab" })).toBe(false);
  expect(dialog).toContainElement(document.activeElement as HTMLElement);
  expect(document.activeElement).not.toBe(last);
  search.focus();
  fireEvent.keyDown(search, { key: "Escape" });
  await waitFor(() => expect(within(dialog).queryByRole("searchbox", { name: /^Поиск партии/ })).not.toBeInTheDocument());
  expect(dialog).toBeInTheDocument();
  fireEvent.keyDown(document.activeElement!, { key: "Escape" });
  await waitFor(() => expect(dialog).not.toBeInTheDocument());
});

it("«На месте» counts every lot «Взять» takes from, the tooltip splits it by place; a lookalike shows its first lot", () => {
  const two = item("a", { need: "40", waiting: "40", take: "40", lots: [foundLot("000013", "25", "1A2", { take: "25" }), foundLot("000015", "30", "1A3", { take: "15" })] });
  render(<KitTable project="713К.4" requests={[kit("1", "КБ1", "Новая", [line("1-a", "a")])]} found={answer([two])} lots={[]} busy={false} canEdit run={() => {}} />);
  const row = screen.getAllByRole("row")[1];
  expect(row.querySelector(".kit-free")).toHaveTextContent(/^55$/);
  expect(row.querySelector(".kit-grn")).toHaveAttribute("title", "PPM.26.000013 — 1A2 · ЦАР: 25, возьмёт 25\nPPM.26.000015 — 1A3 · ЦАР: 30, возьмёт 15");
  const [similar] = kitRows(answer([item("a", { ...two, group: "similar", take: "0", note: "похожий артикул", match: "fuzzy-article" })]), [kit("1", "КБ1", "Новая", [line("1-a", "a")])]);
  expect(onShelf(similar)).toBe(25);
});

// ---- единица --------------------------------------------------------------------------------------------------------------

it("a lot in another unit: the row's button is «Исправить единицу…», the window replaces the kit window, brings the lot's unit and takes whole pieces only", async () => {
  requests = [kit("1", "КБ1", "Новая", [line("1-a", "a", { unit: "кг", requirement: "0.05" }), line("1-b", "b"), line("1-c", "c")])];
  found = answer([item("b"), item("c"), item("a", { unit: "кг", need: "0.05", waiting: "0.05", group: "similar", take: "0", note: "другая единица", lots: [foundLot("000012", "18")], kbs: [{ request_id: "1", kb: "КБ1", need: "0.05", taken: "0", waiting: "0.05", take: "0" }] })]);
  const base = vi.mocked(globalThis.fetch).getMockImplementation()!;
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => String(input) === "/api/issues/lots"
    ? json({ lots: [{ id: "000012", warehouse: "ЦАР", grn: "PPM.26.000012", package: "", article: "A-a", name: "Деталь a", unit: "шт", storage_location: "3B1", available: "18" }] }) : base(input, init));
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click((await screen.findAllByRole("button", { name: /^Открыть 713К\.4/ }))[0]);
  const kitWindow = await screen.findByRole("dialog", { name: "713К.4" });
  expect(await within(kitWindow).findByText("партия в шт, нужно в кг")).toBeInTheDocument();
  expect(kitWindow.querySelector('[data-kit-item="a"] .kit-free')).toHaveTextContent(/^18\sшт$/);
  click(tick(kitWindow, "b"));
  fireEvent.click(within(kitWindow).getByRole("button", { name: "Исправить единицу: Деталь a" }));
  const fix = await screen.findByRole("dialog", { name: /^Исправить единицу позиции/ });
  expect(kitWindow.closest("[data-page-window]")).toHaveAttribute("hidden");
  expect(fix).toHaveTextContent(/сейчас 0,05\sкг/);
  expect(within(fix).getByLabelText("Новая единица *")).toHaveValue("шт");
  fireEvent.change(within(fix).getByLabelText("Количество в новой единице *"), { target: { value: "0,5" } });
  fireEvent.change(within(fix).getByLabelText("Причина *"), { target: { value: "тюбик" } });
  fireEvent.click(within(fix).getByRole("button", { name: "Исправить единицу" }));
  expect(await within(fix).findByRole("alert")).toHaveTextContent("В штуках — целое число");
  expect(posts).toEqual([]);
  fireEvent.change(within(fix).getByLabelText("Количество в новой единице *"), { target: { value: "1" } });
  fireEvent.click(within(fix).getByRole("button", { name: "Исправить единицу" }));
  await waitFor(() => expect(posts).toEqual([{ path: "/api/issues/1/lines/1-a/unit", body: { version: 1, unit: "шт", quantity: "1", reason: "тюбик" } }]));
  // Набор вернулся на место, отметки — прежние.
  await waitFor(() => expect(screen.queryByRole("dialog", { name: /^Исправить единицу позиции/ })).not.toBeInTheDocument());
  expect(kitWindow.closest("[data-page-window]")).not.toHaveAttribute("hidden");
  expect([tick(kitWindow, "b"), tick(kitWindow, "c")].map((box) => (box as HTMLInputElement).checked)).toEqual([false, true]);
});

it("a scan into the unit window is neither a reason nor a press of the button", () => {
  render(<CorrectUnitWindow request={kit("1", "КБ1", "Новая", [])} line={line("1-a", "a", { unit: "кг" })} project="713К.4" lotUnit="шт" close={() => {}} done={() => {}} />);
  fireEvent.change(screen.getByLabelText("Количество в новой единице *"), { target: { value: "2" } });
  screen.getByLabelText("Причина *").focus();
  scan("PPM.26.000001");
  expect(posts).toEqual([]);
  expect(screen.getByLabelText("Причина *")).not.toHaveValue("PPM.26.000001");
  expect(screen.getByRole("alert")).toHaveTextContent(/^Скан не принят/);
});

it("whole pieces — one rule for every quantity field; the off-book field speaks with a comma", () => {
  expect(["0,5", "1.5", 2.5, "3", "", "abc"].map((value) => Boolean(wholePiecesError(value, "шт")))).toEqual([true, true, true, false, false, false]);
  expect(["Шт.", "штука", "pcs", "м", "кг"].map((unit) => Boolean(wholePiecesError("1,5", unit)))).toEqual([true, true, true, false, false]);
  expect(offBookQtyError("2,5", 14, "шт")).toBe("В штуках — целое число");
  expect(offBookQtyError("700", 614.5, "м")).toBe("Больше, чем ждут: не больше 614,5 м");
});

// ---- строка кнопок --------------------------------------------------------------------------------------------------------

it("the main button is the next possible step: a dead «Взять отмеченные (0)» does not hold its place", () => {
  const step = { id: "issue", label: "Выдать: КБ2 · 1 поз.", run: () => {} };
  const dead = { id: "take", label: "Взять отмеченные (0)", run: () => {}, disabled: true };
  const view = render(<KitFoot busy={false} steps={[step]} take={dead} />);
  expect(screen.getByRole("button", { name: step.label })).toHaveClass("primary");
  expect(screen.getByRole("button", { name: dead.label })).toHaveClass("secondary");
  view.rerender(<KitFoot busy={false} steps={[step]} take={{ ...dead, label: "Взять отмеченные (1)", disabled: false }} />);
  expect(screen.getByRole("button", { name: "Взять отмеченные (1)" })).toHaveClass("primary");
  expect(screen.getAllByRole("button").filter((button) => button.classList.contains("primary"))).toHaveLength(1);
  view.rerender(<KitFoot busy={false} steps={[]} take={dead} />);
  expect(screen.getByRole("button", { name: dead.label })).toHaveClass("primary");
});
