import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { FulfillmentPage } from "./FulfillmentPage";
import type { FulfillmentFound, FulfillmentLine, FulfillmentRequest, Principal } from "./api";
import { STAFF_PATH, staffResponse } from "./fulfillmentTestStaff";
import { kbCell, kbChipState, kitRows, pickedText } from "./FulfillmentKitTable";

/* Набор по найденному: «цех с», «на складе найдено», «Набрать найденное», «Скан ГРН» с «отменить» и разделы окна проекта.
   Сервер подменён по контракту /api/issues/found?project=…&project=… | /api/issues/projects/{проект}/found | scan-grn | scan-grn/undo |
   bind-found. «Сегодня» — 8.12.2026. */

const principal: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000001", email: "receiver@example.test", name: "Кладовщик", department: "Склад" },
  roles: ["foreman"], access_level: "foreman", permissions: { fulfillment: "edit", handout: "edit" },
};
const line = (id: string): FulfillmentLine => ({
  id, requirement_id: id, article: `A-${id}`, name: `Деталь ${id}`, unit: "шт", requirement: "4", reserved: "0", issued: "0",
  returned_good: "0", defective_returned: "0", defective_missing: "0", consumed: "0", lot: null,
});
const kit = (project: string, kb: string, id: string, extra: Partial<FulfillmentRequest> = {}): FulfillmentRequest => ({
  id, number: `REQ.26.${id}`, version: 3, created_at: "2026-12-01T10:00:00+01:00", requester: "Мастер", purpose: `${project} · ${kb} · Жгут`, project,
  deadline: "2026-12-12", status: "Новая", kind: "main", handout_location: null, return_location: null, fully_reserved: false,
  lines: [line(`${id}-1`), line(`${id}-2`)], ...extra,
});
const initial = () => [
  kit("663К.1", "КБ1", "1", { workshop_start: { planned_start: "2026-12-08T08:00:00+01:00", task_id: "t1", task_number: "ПЗ-1" }, executor: { staff_id: "staff-1", name: "Иванов С." } }),
  kit("663К.1", "КБ2", "2", { lines: [line("2-1"), line("2-2"), line("2-3")] }),
];
let requests = initial();
const lot = (grn: string, place: string, free: string) => ({ lot_id: `lot-${grn}`, grn, package: "3", free, place, warehouse: "ЦАР" });
const found: FulfillmentFound = {
  project: "663К.1",
  positions: [
    { line_id: "1-1", request_id: "1", kb: "КБ1", article: "SMA-1", name: "Розетка SMA", unit: "шт", need: "4", group: "found", match: "exact-name_article", lots: [lot("FRX.26.0000037", "1·А·2", "18")] },
    { line_id: "2-1", request_id: "2", kb: "КБ2", article: "RG316", name: "Кабель RG316", unit: "м", need: "49", group: "found", match: "exact-name_kd", lots: [lot("FRX.26.0000044", "2·Б·2", "60")] },
    { line_id: "1-2", request_id: "1", kb: "КБ1", article: "NSH", name: "Наконечник НШВИ", unit: "шт", need: "20", group: "similar", note: "не хватает: есть 5 шт", lots: [lot("FRX.26.0000012", "3·А·5", "5")] },
    { line_id: "2-2", request_id: "2", kb: "КБ2", article: "MGTF", name: "Провод МГТФ", unit: "м", need: "6", group: "absent", lots: [] },
  ],
  counts: { found: 2, similar: 1, absent: 1, picked: 0, total: 4 },
  // «Весь заказ»: позиция одной строкой по всем КБ (владелец 10.12.2026).
  items: [
    { key: "sma", article: "SMA-1", name: "Розетка SMA", unit: "шт", need: "8", taken: "0", waiting: "8", take: "8", group: "found", note: "", match: "exact-name_article",
      kbs: [{ request_id: "1", kb: "КБ1", need: "4", taken: "0", waiting: "4", take: "4" }, { request_id: "2", kb: "КБ2", need: "4", taken: "0", waiting: "4", take: "4" }],
      lots: [{ ...lot("FRX.26.0000037", "1·А·2", "18"), take: "8" }], line_ids: ["1-1", "2-1"], picked_ids: [] },
    { key: "rg", article: "RG316", name: "Кабель RG316", unit: "м", need: "49", taken: "0", waiting: "49", take: "49", group: "found", note: "", match: "exact-name_kd",
      kbs: [{ request_id: "2", kb: "КБ2", need: "49", taken: "0", waiting: "49", take: "49" }],
      lots: [{ ...lot("FRX.26.0000044", "2·Б·2", "60"), take: "49" }], line_ids: ["2-2"], picked_ids: [] },
    { key: "nsh", article: "NSH", name: "Наконечник НШВИ", unit: "шт", need: "20", taken: "0", waiting: "20", take: "5", group: "short", note: "не хватает: КБ1 — 15 шт", match: "exact",
      kbs: [{ request_id: "1", kb: "КБ1", need: "20", taken: "0", waiting: "20", take: "5" }],
      lots: [{ ...lot("FRX.26.0000012", "3·А·5", "5"), take: "5" }], line_ids: ["1-2"], picked_ids: [] },
    { key: "mgtf", article: "MGTF", name: "Провод МГТФ", unit: "м", need: "6", taken: "0", waiting: "6", take: "0", group: "absent", note: "", match: "",
      kbs: [{ request_id: "2", kb: "КБ2", need: "6", taken: "0", waiting: "6", take: "0" }], lots: [], line_ids: ["2-3"], picked_ids: [] },
  ],
};
const scanDone = {
  message: "FRX.26.0000037: Розетка SMA → КБ1 4 шт · КБ2 ждёт ещё 12 шт", lot_id: "lot-1", grn: "FRX.26.0000037", package: "3", article: "SMA-1", kb: "КБ1",
  reserved: "4", remaining: "14", waiting_kb: "КБ2", waiting_kb_need: "12", unit: "шт", bindings: [{ line_id: "1-1", lot_id: "lot-1" }], versions: { "1": 4 },
  scan_id: "scan-1",
};

const brief = { counts: found.counts, found: [{ line_id: "1-1", request_id: "1" }, { line_id: "2-1", request_id: "2" }] };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const posts: Array<{ path: string; body: Record<string, unknown>; key?: string | null }> = [];
const gets: string[] = [];
const deletes: Array<{ path: string; body: Record<string, unknown> }> = [];
// «Взять» на весь заказ: ok — ответ; lost — первый ответ потерян (обрыв связи), повтор — ответ; fail — 500.
let takeMode: "ok" | "lost" | "fail" = "ok";
let foundBody: FulfillmentFound = found;
let scanFails = false;
let undoStatus = 200;
let bindStatus = 200;
let scanGate: Promise<void> | null = null;
let scanProject = "663К.1";
let scanDetail = "ГРН FRX.26.9999999 не найден на складе";
function serve() {
  posts.length = 0; gets.length = 0; deletes.length = 0; takeMode = "ok"; foundBody = found; scanFails = false; undoStatus = 200; bindStatus = 200; scanGate = null; requests = initial();
  scanProject = "663К.1"; scanDetail = "ГРН FRX.26.9999999 не найден на складе";
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (init?.method === "DELETE") {
      deletes.push({ path, body: JSON.parse(String(init.body)) });
      return json({ request: requests[0] });
    }
    if (init?.method === "POST") {
      posts.push({ path, body: JSON.parse(String(init.body)), key: new Headers(init.headers).get("Idempotency-Key") });
      if (path.endsWith("/scan-grn")) {
        if (scanGate) await scanGate;
        return scanFails ? json({ detail: scanDetail }, 422) : json({ ...scanDone, project: scanProject });
      }
      if (path.endsWith("/scan-grn/undo")) return undoStatus === 200 ? json({ requests }) : json({ detail: "Заявку изменили после скана — обнови экран и сними резерв вручную" }, undoStatus);
      if (path.endsWith("/bind-found") && bindStatus !== 200) return json({ detail: bindStatus === 409 ? "Заявка изменилась, обновите доску" : "Нечего набирать: найденных позиций нет" }, bindStatus);
      if (path.endsWith("/take-items") && takeMode === "fail") return json({ detail: "Внутренняя ошибка" }, 500);
      if (path.endsWith("/take-items") && takeMode === "lost") { takeMode = "ok"; throw new TypeError("Failed to fetch"); }
      if (path.endsWith("/absent-items")) return json({ message: "Отмечено «нет на складе»: Провод МГТФ, строк 1", changed: 1, requests: [] });
      if (path.endsWith("/take-items")) return json({ message: "«Розетка SMA»: взято 8 шт — КБ1 4, КБ2 4.", items: [], requests: [] });
      if (path.endsWith("/bind-found")) { requests = requests.map((request) => ({ ...request, version: request.version + 1 })); return json({ reserved_positions: 2, partial_positions: 0, requests }); }
      return json({ request: requests[0], message: "ok", requests: [] });
    }
    gets.push(path);
    if (path === "/api/issues" || path === "/api/issues?starts=1") return json({ requests, next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [
      { id: "lot-ZZZ", warehouse: "ЦАР", grn: "FRX.26.0000777", package: "", article: "ZZZ", name: "Прочее", unit: "шт", storage_location: "9A9", available: "3" },
      { id: "lot-FRX.26.0000012", warehouse: "ЦАР", grn: "FRX.26.0000012", package: "3", article: "NSH-1", name: "Наконечник", unit: "шт", storage_location: "3·А·5", available: "5" },
    ] });
    if (path.includes("/candidates")) return json({ positions: [] });
    if (path.startsWith("/api/issues/found?")) return json({ projects: { "663К.1": brief } });
    if (path.endsWith("/found")) return json(foundBody);
    throw new Error(`Unexpected request: ${path}`);
  });
}
const batches = () => gets.filter((path) => path.startsWith("/api/issues/found?"));

beforeEach(() => { window.localStorage.removeItem("erp.fulfillment.view"); });
afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.removeItem("erp.fulfillment.view"); });

it("board: one batched «найдено» for all projects, «цех с», per-card counts; «Набрать найденное · N» sends this card's lines and only their versions", async () => {
  serve();
  render(<FulfillmentPage principal={principal} mode="all" />);
  const card = (await screen.findByRole("button", { name: /^Открыть 663К\.1( · |$)/ })).closest("article") as HTMLElement;
  expect(within(card).getByText("08.12")).toBeInTheDocument();
  expect(await within(card).findByText("2 из 5", { exact: false })).toBeInTheDocument();
  expect(gets).toContain("/api/issues?starts=1");
  expect(batches()).toEqual([`/api/issues/found?project=${encodeURIComponent("663К.1")}`]);
  expect(gets.some((path) => path.includes("/projects/") && path.endsWith("/found"))).toBe(false);
  // «Набрать найденное» — в «⋯» карточки: на самой карточке одна кнопка следующего шага (обход 09.12).
  fireEvent.click(within(card).getByRole("button", { name: /Ещё действия/ }));
  fireEvent.click(await screen.findByRole("menuitem", { name: "Набрать найденное (2)" }));
  await waitFor(() => expect(posts.find((post) => post.path.endsWith("/bind-found"))).toBeTruthy());
  const bind = posts.find((post) => post.path.endsWith("/bind-found"))!;
  expect(bind.path).toBe("/api/issues/projects/663%D0%9A.1/bind-found");
  expect(bind.body).toEqual({ line_ids: ["1-1", "2-1"], versions: { "1": 3, "2": 3 } });
  expect(await screen.findByText("663К.1 · КБ1, КБ2: назначено поз. 2")).toBeInTheDocument();
  // The reload brought new versions: «найдено» is read again, once.
  await waitFor(() => expect(batches()).toHaveLength(2));
});

it("board: a reload with the same requests and versions does not re-read «найдено»", async () => {
  serve();
  render(<FulfillmentPage principal={principal} mode="all" />);
  await screen.findByRole("button", { name: /^Открыть 663К\.1( · |$)/ });
  await waitFor(() => expect(batches()).toHaveLength(1));
  const input = screen.getByRole("searchbox", { name: "Поиск по доске или скан ГРН" });
  fireEvent.change(input, { target: { value: "FRX.26.0000037" } });
  fireEvent.submit(input.closest("form")!);
  expect(await screen.findByText(scanDone.message)).toBeInTheDocument();
  await waitFor(() => expect(gets.filter((path) => path.startsWith("/api/issues?")).length).toBe(2));
  expect(batches()).toHaveLength(1);
});

it("board scan: posts only the code, opens the project with the answer and «отменить» in its window; the next scans go on in the window", async () => {
  serve();
  render(<FulfillmentPage principal={principal} mode="all" />);
  await screen.findByRole("button", { name: /^Открыть 663К\.1( · |$)/ });
  const input = screen.getByRole("searchbox", { name: "Поиск по доске или скан ГРН" });
  expect(input).toHaveFocus();
  // Русская раскладка сканера: «АКЧю26ю0000037» — тоже скан, сервер его понимает.
  fireEvent.change(input, { target: { value: "АКЧю26ю0000037" } });
  fireEvent.submit(input.closest("form")!);
  const dialog = await screen.findByRole("dialog", { name: "663К.1" });
  expect(posts.find((post) => post.path.endsWith("/scan-grn"))!.path).toBe("/api/issues/scan-grn");
  expect(posts.find((post) => post.path.endsWith("/scan-grn"))!.body).toEqual({ code: "АКЧю26ю0000037" });
  expect(await within(dialog).findByText(scanDone.message)).toBeInTheDocument();
  const field = within(dialog).getByRole("searchbox", { name: "Скан ГРН или поиск по набору" });
  await waitFor(() => expect(field).toHaveFocus());
  fireEvent.click(within(dialog).getByRole("button", { name: "отменить" }));
  await waitFor(() => expect(posts.find((post) => post.path.endsWith("/scan-grn/undo"))).toBeTruthy());
  expect(posts.find((post) => post.path.endsWith("/scan-grn/undo"))!.path).toBe("/api/issues/projects/663%D0%9A.1/scan-grn/undo");
  expect(posts.find((post) => post.path.endsWith("/scan-grn/undo"))!.body).toEqual({ scan_id: "scan-1", versions: scanDone.versions });
  await waitFor(() => expect(within(dialog).queryByText(scanDone.message)).not.toBeInTheDocument());
  scanFails = true;
  fireEvent.change(field, { target: { value: "FRX.26.9999999" } });
  fireEvent.submit(field.closest("form")!);
  expect(await within(dialog).findByText("ГРН FRX.26.9999999 не найден на складе")).toBeInTheDocument();
  await waitFor(() => expect(field).toHaveFocus());
});

/** Как сканер (и userEvent.type): символ за символом в текущее значение поля, затем Enter. */
function typeScan(input: HTMLInputElement, text: string) {
  for (const char of text) fireEvent.change(input, { target: { value: input.value + char } });
  fireEvent.submit(input.closest("form")!);
}

it("«Скан ГРН» never disables the field: Enter queues the code and clears the field at once — two fast scans never glue", async () => {
  serve();
  render(<FulfillmentPage principal={principal} mode="all" />);
  await screen.findByRole("button", { name: /^Открыть 663К\.1( · |$)/ });
  const input = screen.getByRole("searchbox", { name: "Поиск по доске или скан ГРН" }) as HTMLInputElement;
  let release = () => {};
  scanGate = new Promise<void>((resolve) => { release = resolve; });
  typeScan(input, "FRX.26.0000037");
  expect(input.value).toBe("");
  await waitFor(() => expect(posts.filter((post) => post.path.endsWith("/scan-grn"))).toHaveLength(1));
  expect(input).not.toBeDisabled();
  expect(input).toHaveFocus();
  typeScan(input, "FRX.26.0000044");
  typeScan(input, "FRX.26.0000051");
  expect(input.value).toBe("");
  expect(posts.filter((post) => post.path.endsWith("/scan-grn"))).toHaveLength(1);
  scanGate = null;
  release();
  await waitFor(() => expect(posts.filter((post) => post.path.endsWith("/scan-grn")).map((post) => post.body.code)).toEqual([
    "FRX.26.0000037", "FRX.26.0000044", "FRX.26.0000051",
  ]));
  // Первый скан открыл окно проекта: фокус — в его поле, поле доски под окном фокус не отбирает.
  await waitFor(() => expect(screen.getByRole("searchbox", { name: "Скан ГРН или поиск по набору" })).toHaveFocus());
});

it("undo refused with 409: the undo line goes away, the board reloads and the reason stays", async () => {
  serve();
  render(<FulfillmentPage principal={principal} mode="all" />);
  await screen.findByRole("button", { name: /^Открыть 663К\.1( · |$)/ });
  const input = screen.getByRole("searchbox", { name: "Поиск по доске или скан ГРН" });
  fireEvent.change(input, { target: { value: "FRX.26.0000037" } });
  fireEvent.submit(input.closest("form")!);
  expect(await within(await screen.findByRole("dialog")).findByText(scanDone.message)).toBeInTheDocument();
  const reloads = gets.filter((path) => path.startsWith("/api/issues?")).length;
  undoStatus = 409;
  fireEvent.click(screen.getByRole("button", { name: "отменить" }));
  expect(await screen.findByText("Заявку изменили после скана — обнови экран и сними резерв вручную")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "отменить" })).not.toBeInTheDocument();
  await waitFor(() => expect(gets.filter((path) => path.startsWith("/api/issues?")).length).toBe(reloads + 1));
});

it("without the right to edit: no «найдено» read, no scan field, no button", async () => {
  serve();
  render(<FulfillmentPage principal={{ ...principal, permissions: { fulfillment: "view", handout: "view" } }} mode="all" />);
  await screen.findByRole("button", { name: /^Открыть 663К\.1( · |$)/ });
  expect(screen.queryByRole("searchbox", { name: "Поиск по доске или скан ГРН" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Набрать найденное/ })).not.toBeInTheDocument();
  expect(batches()).toEqual([]);
});

const itemRows = (dialog: HTMLElement) => within(dialog).getAllByRole("row").filter((row) => row.hasAttribute("data-kit-item"));
const takes = () => posts.filter((post) => post.path.endsWith("/take-items"));
const openProject = async () => {
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть 663К\.1( · |$)/ }));
  return screen.findByRole("dialog", { name: "663К.1" });
};

it("«Весь заказ»: one row per position over all КБ — sums, a coloured column per КБ, found ticked; «Взять отмеченные (N)» counts rows and sends positions, «в резерв» per unit", async () => {
  serve();
  const dialog = await openProject();
  await within(dialog).findByRole("button", { name: "Взять отмеченные (2)" });
  const rows = itemRows(dialog);
  // По местам хранения — как идти по складу; ждущее без места — после.
  expect(rows.map((row) => row.getAttribute("data-kit-item"))).toEqual(["sma", "rg", "nsh", "mgtf"]);
  // «Розетка SMA» нужна в КБ1 и КБ2 — одна строка: по столбцу на КБ (сколько ей нужно), «Нужно» суммой, одна кнопка на 8 шт.
  const cells = within(rows[0]).getAllByRole("cell").map((cell) => cell.textContent);
  // «Набрано» — между «Место» и «Позиция»: ничего не взято — пусто.
  expect(cells.slice(1, 8)).toEqual(["1·А·2 · ЦАР", "", "Розетка SMA", "SMA-1", "4", "4", "8"]);
  expect(within(rows[0]).getByRole("button", { name: "Взять 8 шт: Розетка SMA (КБ1, КБ2)" })).toHaveTextContent("Взять 8");
  expect(within(rows[0]).getByRole("checkbox")).toBeChecked();
  // «Берём» (владелец 17.12): взять со склада — основная кнопка, «есть, не заведено» — исключение, другим видом.
  expect(within(rows[0]).getByRole("button", { name: /^Взять 8 шт/ })).toHaveClass("kit-take-one", "is-main");
  const offBook = within(rows[3]).getByRole("button", { name: /^Есть, не заведено/ });
  expect(offBook).toHaveClass("kit-take-one", "kit-offbook-one");
  expect(offBook).not.toHaveClass("is-main");
  // Цвет КБ никогда не единственный сигнал: у каждой ячейки слова.
  const kbCells = (row: HTMLElement) => [...row.querySelectorAll("td.kit-kb")].map((cell) => [cell.getAttribute("data-kb"), cell.getAttribute("aria-label")]);
  expect(kbCells(rows[0])).toEqual([
    ["ready", "КБ1: нужно 4 шт — можно выдать (на складе есть, «Взять» возьмёт 4)"],
    ["ready", "КБ2: нужно 4 шт — можно выдать (на складе есть, «Взять» возьмёт 4)"],
  ]);
  // Совпало по наименованию — примечание просит проверить; тот же артикул — примечания нет.
  expect(rows[0].querySelector(".kit-note")).toHaveTextContent("найдено по наименованию — проверьте");
  expect(rows[1].querySelector(".kit-note")).toHaveTextContent(/^$/);
  // Позиции нет в КБ — пустая ячейка со словами.
  expect(kbCells(rows[1])).toEqual([[null, "КБ1: позиции нет"], ["ready", "КБ2: нужно 49 м — можно выдать (на складе есть, «Взять» возьмёт 49)"]]);
  // Не хватает: «Взять» берёт сколько есть, без галочки по умолчанию; ячейка КБ — «не полностью» и сколько есть.
  expect(within(rows[2]).getByRole("checkbox")).not.toBeChecked();
  expect(kbCells(rows[2])[0]).toEqual(["part", "КБ1: нужно 20 шт — есть не полностью (на складе ещё 5, не хватает 15 шт)"]);
  expect(rows[2].querySelector(".kit-note")).toHaveTextContent("не хватает 15 шт");
  // Телефон: та же раскладка по КБ строкой меток в карточке позиции.
  expect([...rows[0].querySelectorAll(".kit-kb-mark")].map((mark) => [mark.textContent, mark.getAttribute("data-kb")])).toEqual([["КБ1 4", "ready"], ["КБ2 4", "ready"]]);
  expect(within(rows[2]).getByRole("button", { name: "Взять 5 шт: Наконечник НШВИ (КБ1)" })).toBeInTheDocument();
  expect(kbCells(rows[3])[1]).toEqual(["none", "КБ2: нужно 6 м — нет на складе"]);
  // Легенда цветов — у таблицы; чипы КБ — того же цвета по худшей позиции.
  expect(within(dialog).getByRole("list", { name: "Цвета КБ" })).toHaveTextContent("нетне полностьюможно выдатьвыдано");
  expect(within(dialog).getByRole("tab", { name: /^КБ1/ })).toHaveAttribute("data-kb", "part");
  expect(within(dialog).getByRole("tab", { name: /^КБ2/ })).toHaveAttribute("data-kb", "none");
  // Метры и штуки не складываются.
  expect(within(dialog).getByText("Отмечено", { exact: false })).toHaveTextContent("Отмечено 2 из 4 · в резерв: 8 шт · 49 м");
  fireEvent.click(within(dialog).getByRole("checkbox", { name: "Взять: Наконечник НШВИ (КБ1)" }));
  expect(within(dialog).getByText("Отмечено", { exact: false })).toHaveTextContent("Отмечено 3 из 4 · в резерв: 13 шт · 49 м");
  fireEvent.click(within(dialog).getByRole("checkbox", { name: "Взять: Кабель RG316 (КБ2)" }));
  fireEvent.click(within(dialog).getByRole("button", { name: "Взять отмеченные (2)" }));
  await waitFor(() => expect(takes()).toHaveLength(1));
  expect(takes()[0].path).toBe("/api/issues/projects/663%D0%9A.1/take-items");
  expect(takes()[0].body).toEqual({ items: [
    { article: "SMA-1", name: "Розетка SMA", unit: "шт" }, { article: "NSH", name: "Наконечник НШВИ", unit: "шт" },
  ], versions: { "1": 3, "2": 3 } });
  expect(await within(dialog).findByText("«Розетка SMA»: взято 8 шт — КБ1 4, КБ2 4.")).toBeInTheDocument();
});

it("«Весь заказ»: every КБ of the order is a column header that opens its tab — no split line, no sub-rows", async () => {
  serve();
  const dialog = await openProject();
  await within(dialog).findByRole("button", { name: "Взять отмеченные (2)" });
  const heads = within(dialog).getAllByRole("columnheader").filter((head) => head.classList.contains("kit-kb"));
  expect(heads.map((head) => [head.textContent, head.getAttribute("title")])).toEqual([["КБ1", "КБ1: не полностью"], ["КБ2", "КБ2: нет"]]);
  expect(dialog.querySelector(".kit-split")).toBeNull();
  expect(itemRows(dialog)).toHaveLength(4);
  fireEvent.click(within(dialog).getByRole("button", { name: "Открыть КБ2" }));
  expect(within(dialog).getByRole("tab", { name: /^КБ2/ })).toHaveAttribute("aria-selected", "true");
  await waitFor(() => expect(itemRows(dialog)).toHaveLength(0));
});

it("«Весь заказ»: a scanned ГРН of a row (any layout) ticks it and pins that lot; other codes go to the server scan, words stay a filter", async () => {
  serve();
  const dialog = await openProject();
  const all = await within(dialog).findByRole("checkbox", { name: "Отметить все найденные" });
  fireEvent.click(all);
  fireEvent.click(all);
  expect(within(dialog).getByRole("button", { name: "Взять отмеченные (0)" })).toBeDisabled();
  const input = within(dialog).getByRole("searchbox", { name: "Скан ГРН или поиск по набору" });
  // Сканер в русской раскладке: «АКЧю26ю0000037» = FRX.26.0000037 — строка «Розетка SMA» на обе КБ.
  fireEvent.change(input, { target: { value: "АКЧю26ю0000037" } });
  fireEvent.submit(input.closest("form")!);
  expect(within(dialog).getByRole("checkbox", { name: "Взять: Розетка SMA (КБ1, КБ2)" })).toBeChecked();
  expect(within(dialog).getByText("Отмечено: Розетка SMA — FRX.26.0000037")).toBeInTheDocument();
  expect(within(dialog).getByText("FRX.26.0000037 · скан")).toBeInTheDocument();
  expect(input).toHaveValue("");
  expect(posts.find((post) => post.path.endsWith("/scan-grn"))).toBeUndefined();
  fireEvent.click(within(dialog).getByRole("button", { name: "Взять отмеченные (1)" }));
  await waitFor(() => expect(takes()).toHaveLength(1));
  expect(takes()[0].body).toEqual({ items: [{ article: "SMA-1", name: "Розетка SMA", unit: "шт", lot_id: "lot-FRX.26.0000037", only_lot: false }], versions: { "1": 3, "2": 3 } });
  // Коробка другого проекта: на сервер, ответ называет проект и даёт «отменить».
  scanProject = "999К.1";
  fireEvent.change(input, { target: { value: "FRX.26.0000099" } });
  fireEvent.submit(input.closest("form")!);
  await waitFor(() => expect(posts.find((post) => post.path === "/api/issues/scan-grn")).toBeTruthy());
  expect(posts.find((post) => post.path === "/api/issues/scan-grn")!.body).toEqual({ code: "FRX.26.0000099" });
  expect(await within(dialog).findByText(`Проект 999К.1: ${scanDone.message}`)).toBeInTheDocument();
  // Сервер: «не этикетка ГРН» — ввод остаётся поиском, без ошибки.
  scanFails = true; scanDetail = "«4A1» — не этикетка ГРН: отсканируй ГРН партии или подбери позицию вручную";
  fireEvent.change(input, { target: { value: "4A1" } });
  fireEvent.submit(input.closest("form")!);
  await waitFor(() => expect(input).toHaveValue("4A1"));
  expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
  // Слова — это поиск: строки фильтруются, на сервер ничего не уходит.
  const scans = posts.filter((post) => post.path.endsWith("/scan-grn")).length;
  fireEvent.change(input, { target: { value: "наконечник" } });
  fireEvent.submit(input.closest("form")!);
  expect(itemRows(dialog).map((row) => row.getAttribute("data-kit-item"))).toEqual(["nsh"]);
  expect(posts.filter((post) => post.path.endsWith("/scan-grn"))).toHaveLength(scans);
});

it("«Весь заказ»: «Выбрать…» on a lookalike opens the picker with the server's lots first; the chosen lot goes to all КБ in one call", async () => {
  const lookalike: FulfillmentFound = { ...found, items: [{ ...found.items![2], group: "similar", take: "0", note: "похожий артикул", match: "fuzzy-name_in",
    kbs: [{ request_id: "1", kb: "КБ1", need: "20", taken: "0", waiting: "20", take: "0" }] }] };
  const spy = serve();
  const base = spy.getMockImplementation()!;
  spy.mockImplementation(async (input, init) => String(input).includes("/projects/") && String(input).endsWith("/found") ? json(lookalike) : base(input, init));
  const dialog = await openProject();
  const row = await waitFor(() => { const rows = itemRows(dialog); expect(rows).toHaveLength(1); return rows[0]; });
  expect(row.querySelector(".kit-note")).toHaveTextContent("похожий артикул — проверьте");
  expect(row.querySelector("td.kit-kb")).toHaveAttribute("aria-label", "КБ1: нужно 20 шт — есть не полностью (на складе похожая партия — проверьте)");
  expect(within(row).queryByRole("checkbox")).not.toBeInTheDocument();
  fireEvent.click(within(row).getByRole("button", { name: "Выбрать партию: Наконечник НШВИ (КБ1)" }));
  const picker = within(dialog).getByRole("searchbox", { name: "Поиск партии для Деталь 1-2" }).closest(".lot-picker") as HTMLElement;
  const rows = within(picker).getAllByRole("row").slice(1);
  expect(rows[0]).toHaveTextContent("FRX.26.0000012");
  // Почему партия стоит первой — своим столбцом; причина проверки — над поиском, та же, что у кнопки строки.
  expect(rows[0]).toHaveTextContent(/похоже/);
  expect(picker).toHaveTextContent("похожий артикул — проверьте");
  // Блок под строкой лежит в видимой ширине рамки таблицы и пересчитывается при её изменении (иначе «Доступно» и кнопки уезжают за край).
  const detail = picker.closest(".kit-detail") as HTMLElement;
  expect(detail).not.toBeNull();
  const box = detail.closest(".table-wrap") as HTMLElement;
  expect(box.style.getPropertyValue("--kit-detail-width")).toBe(`${box.clientWidth}px`);
  Object.defineProperty(box, "clientWidth", { configurable: true, value: 777 });
  window.dispatchEvent(new Event("resize"));
  await waitFor(() => expect(box.style.getPropertyValue("--kit-detail-width")).toBe("777px"));
  expect(within(picker).getByRole("columnheader", { name: "Доступно" })).toBeInTheDocument();
});

it("a single КБ tab keeps its rows per line (the request card), not the merged rows", async () => {
  serve();
  const dialog = await openProject();
  await within(dialog).findByRole("button", { name: "Взять отмеченные (2)" });
  fireEvent.click(within(dialog).getByRole("tab", { name: /^КБ2/ }));
  await waitFor(() => expect(itemRows(dialog)).toHaveLength(0));
  for (const name of ["Деталь 2-1", "Деталь 2-2", "Деталь 2-3"]) expect(within(dialog).getAllByText(name).length).toBeGreaterThan(0);
  expect(within(dialog).queryByText("Деталь 1-1")).not.toBeInTheDocument();
});

it.each([[409, "Заявка изменилась, обновите доску"], [422, "Нечего набирать: найденных позиций нет"]])("board «Набрать найденное»: %i shows the Russian detail inline", async (status, detail) => {
  serve();
  render(<FulfillmentPage principal={principal} mode="all" />);
  const card = (await screen.findByRole("button", { name: /^Открыть 663К\.1( · |$)/ })).closest("article") as HTMLElement;
  await within(card).findByText("2 из 5", { exact: false });
  bindStatus = status;
  fireEvent.click(within(card).getByRole("button", { name: /Ещё действия/ }));
  fireEvent.click(await screen.findByRole("menuitem", { name: "Набрать найденное (2)" }));
  expect(await screen.findByRole("alert")).toHaveTextContent(detail);
});

it("a project split over two columns: each card counts and binds only its own КБ", async () => {
  serve();
  requests = [requests[0], { ...requests[1], status: "Недоукомплектован" }];
  render(<FulfillmentPage principal={principal} mode="all" />);
  const cards = (await screen.findAllByRole("button", { name: /^Открыть 663К\.1( · |$)/ })).map((button) => button.closest("article") as HTMLElement);
  expect(cards).toHaveLength(2);
  const [fresh, started] = cards;
  expect(await within(fresh).findByText("1 из 2", { exact: false })).toBeInTheDocument();
  expect(within(started).getByText("на складе найдено ещё", { exact: false })).toHaveTextContent("на складе найдено ещё 1 поз.");
  fireEvent.click(within(started).getByRole("button", { name: /Ещё действия/ }));
  fireEvent.click(await screen.findByRole("menuitem", { name: "Набрать найденное (1)" }));
  await waitFor(() => expect(posts.find((post) => post.path.endsWith("/bind-found"))).toBeTruthy());
  expect(posts.find((post) => post.path.endsWith("/bind-found"))!.body).toEqual({ line_ids: ["2-1"], versions: { "2": 3 } });
});

it("a «Набирается» card with nothing more found hides the «на складе найдено ещё 0 поз.» line", async () => {
  const spy = serve();
  const base = spy.getMockImplementation()!;
  let asked = 0;
  spy.mockImplementation(async (input, init) => String(input).startsWith("/api/issues/found?")
    ? (asked += 1, json({ projects: { "663К.1": { counts: found.counts, found: [] } } })) : base(input, init));
  requests = [{ ...requests[0], status: "Недоукомплектован" }, requests[1]];
  render(<FulfillmentPage principal={principal} mode="all" />);
  await screen.findAllByRole("button", { name: /^Открыть 663К\.1( · |$)/ });
  await waitFor(() => expect(asked).toBeGreaterThan(0));
  expect(screen.queryByText(/найдено ещё/)).not.toBeInTheDocument();
});

it("project window: two fast scans go to the server one after another, never in parallel (ревью RD3)", async () => {
  serve();
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть 663К\.1( · |$)/ }));
  const dialog = await screen.findByRole("dialog", { name: "663К.1" });
  const input = await within(dialog).findByRole("searchbox", { name: "Скан ГРН или поиск по набору" }) as HTMLInputElement;
  let release = () => {};
  scanGate = new Promise<void>((resolve) => { release = resolve; });
  fireEvent.change(input, { target: { value: "FRX.26.0000091" } });
  fireEvent.submit(input.closest("form")!);
  fireEvent.change(input, { target: { value: "FRX.26.0000092" } });
  fireEvent.submit(input.closest("form")!);
  await waitFor(() => expect(posts.filter((post) => post.path === "/api/issues/scan-grn")).toHaveLength(1));
  scanGate = null;
  release();
  await waitFor(() => expect(posts.filter((post) => post.path === "/api/issues/scan-grn").map((post) => post.body.code)).toEqual([
    "FRX.26.0000091", "FRX.26.0000092",
  ]));
});

it("«Весь заказ»: «Взять» in the row's «Берём» cell takes that position for all its КБ; «Выдать комплекты» says why it is off", async () => {
  serve();
  const dialog = await openProject();
  await within(dialog).findByRole("button", { name: "Взять отмеченные (2)" });
  const row = itemRows(dialog)[0];
  expect(row.querySelector(".kit-note")).toHaveTextContent("найдено по наименованию — проверьте");
  const issue = within(dialog).getByRole("button", { name: "Выдать комплекты" });
  expect(issue).toBeDisabled();
  expect(document.getElementById(issue.getAttribute("aria-describedby")!)).toHaveTextContent("нечего выдавать");
  fireEvent.click(within(row).getByRole("button", { name: "Взять 8 шт: Розетка SMA (КБ1, КБ2)" }));
  await waitFor(() => expect(takes()).toHaveLength(1));
  expect(takes()[0].body).toEqual({ items: [{ article: "SMA-1", name: "Розетка SMA", unit: "шт" }], versions: { "1": 3, "2": 3 } });
  expect(row).toHaveClass("is-focus");
});

const issueReads = () => gets.filter((path) => path === "/api/issues" || path === "/api/issues?starts=1").length;

it("«Весь заказ»: «Взять» carries one Idempotency-Key per press; a lost answer is repeated once with the same key", async () => {
  serve();
  takeMode = "lost";
  const dialog = await openProject();
  fireEvent.click(await within(dialog).findByRole("button", { name: "Взять 8 шт: Розетка SMA (КБ1, КБ2)" }));
  await waitFor(() => expect(takes()).toHaveLength(2));
  const [first, again] = takes();
  expect(first.key).toBeTruthy();
  expect(again.key).toBe(first.key);
  expect(again.body).toEqual(first.body);
  expect(await within(dialog).findByText("«Розетка SMA»: взято 8 шт — КБ1 4, КБ2 4.")).toBeInTheDocument();
  // Следующее нажатие — новый ключ.
  fireEvent.click(within(dialog).getByRole("button", { name: "Взять 8 шт: Розетка SMA (КБ1, КБ2)" }));
  await waitFor(() => expect(takes()).toHaveLength(3));
  expect(takes()[2].key).not.toBe(first.key);
});

it("«Весь заказ»: any failure of «Взять» re-reads the project before the reason shows — never an error over a stale table", async () => {
  serve();
  takeMode = "fail";
  const dialog = await openProject();
  const button = await within(dialog).findByRole("button", { name: "Взять 8 шт: Розетка SMA (КБ1, КБ2)" });
  const before = issueReads();
  fireEvent.click(button);
  expect(await screen.findByText("Внутренняя ошибка")).toBeInTheDocument();
  expect(takes()).toHaveLength(1);
  expect(issueReads()).toBeGreaterThan(before);
});

it("«Весь заказ»: «Нет на складе» from the row's «⋯» is one server command for every КБ of the position", async () => {
  serve();
  const dialog = await openProject();
  await within(dialog).findByRole("button", { name: "Взять отмеченные (2)" });
  fireEvent.click(within(dialog).getByRole("button", { name: "Ещё действия: Провод МГТФ" }));
  fireEvent.click(within(dialog).getByRole("menuitem", { name: "Нет на складе" }));
  await waitFor(() => expect(posts.filter((post) => post.path.endsWith("/absent-items"))).toHaveLength(1));
  const [post] = posts.filter((item) => item.path.endsWith("/absent-items"));
  expect(post.path).toBe("/api/issues/projects/663%D0%9A.1/absent-items");
  expect(post.body).toEqual({ items: [{ article: "MGTF", name: "Провод МГТФ", unit: "м" }], absent: true, versions: { "1": 3, "2": 3 } });
  expect(posts.filter((item) => item.path.endsWith("/absent"))).toHaveLength(0);
});

it("«Весь заказ»: «Снять резерв: КБ · ГРН» in the row's «⋯» takes that КБ's reserve off with the КБ tab's command", async () => {
  serve();
  const bound = { ...line("2-3"), article: "RG316", name: "Кабель RG316", unit: "м", requirement: "49", reserved: "49",
    lot: { id: "lot-FRX.26.0000044", warehouse: "ЦАР", grn: "FRX.26.0000044", package: "3", storage_location: "2·Б·2" } } as FulfillmentLine;
  requests = [requests[0], { ...requests[1], lines: [line("2-1"), line("2-2"), bound] }];
  foundBody = { ...found, items: found.items!.map((item) => item.key === "rg"
    ? { ...item, taken: "49", waiting: "0", take: "0", group: "picked" as const, line_ids: [], picked_ids: ["2-3"],
      picked_articles: ["RG-316-Б", "RG316-ЧЁРН"], substitute: true } : item) };
  render(<FulfillmentPage principal={principal} mode="all" />);
  // КБ2 с резервом — в другой колонке доски: у проекта две карточки, окно проекта открывает любая.
  fireEvent.click((await screen.findAllByRole("button", { name: /^Открыть 663К\.1( · |$)/ }))[0]);
  const dialog = await screen.findByRole("dialog", { name: "663К.1" });
  fireEvent.click(within(dialog).getByRole("tab", { name: /^Весь заказ/ }));
  // «Набрано»: артикул взятой партии из базы и метка «замена» (не артикул КД); у взятой строки в «Берём» пусто, без прочерка.
  const picked = (await within(dialog).findByRole("row", { name: /Кабель RG316/ })).querySelector("td.kit-picked")!;
  // Две партии разных артикулов — первый и «+1», как в «ГРН»; полный список — в подсказке.
  expect(picked).toHaveTextContent(/^заменаRG-316-Б \+1$/);
  expect(picked).toHaveClass("is-sub");
  expect(picked).toHaveAttribute("title", "Замена: в КД RG316, набрано RG-316-Б, RG316-ЧЁРН");
  expect(within(dialog).getByRole("row", { name: /Кабель RG316/ }).querySelector("td.kit-take")).toHaveTextContent(/^$/);
  fireEvent.click(await within(dialog).findByRole("button", { name: "Ещё действия: Кабель RG316" }));
  fireEvent.click(within(dialog).getByRole("menuitem", { name: "Снять резерв: КБ2 · FRX.26.0000044 · 49 м" }));
  await waitFor(() => expect(deletes).toHaveLength(1));
  expect(deletes[0]).toEqual({ path: "/api/issues/2/lines/2-3/bind", body: { version: 3 } });
});

it("project window keeps an issued («Готово») КБ: its chip and column stay, green, КБ in number order", async () => {
  serve();
  const done = { ...requests[0], status: "Готово", lines: requests[0].lines.map((item) => ({ ...item, issued: item.requirement })) };
  requests = [requests[1], done];
  const spy = vi.mocked(globalThis.fetch);
  const base = spy.getMockImplementation()!;
  spy.mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/issues" || path === "/api/issues?starts=1") return json({ requests, next_cursor: null });
    return base(input, init);
  });
  const dialog = await openProject();
  const tabs = await within(dialog).findByRole("tablist", { name: "Заявки проекта" });
  expect(within(tabs).getAllByRole("tab").map((tab) => [tab.textContent, tab.getAttribute("data-kb")])).toEqual([
    ["Весь заказ", null], ["КБ1 · закрыто", "issued"], ["КБ2 · ждут 3", "none"],
  ]);
  await within(dialog).findByRole("button", { name: /^Взять отмеченные/ });
  expect(within(dialog).getAllByRole("columnheader").filter((head) => head.classList.contains("kit-kb")).map((head) => head.textContent)).toEqual(["КБ1", "КБ2"]);
  // Серая «Выдать комплекты» называет первую незакрытую КБ, а не выданную КБ1, что стоит первой по номеру.
  const issue = within(dialog).getByRole("button", { name: "Выдать комплекты" });
  expect(document.getElementById(issue.getAttribute("aria-describedby")!)).toHaveTextContent(/^нечего выдавать: КБ2 — набрано/);
});

/* КБ столбцами с цветом (владелец 10.12.2026): правила ячейки и чипа без окна. */
it("kbCell: выдано, можно выдать и нет — по ответу «найдено» и по строкам КБ, которых сервер набора уже не читает", () => {
  const sma = { ...line("9-1"), article: "SMA-1", name: "Розетка SMA", unit: "шт" };
  const bound = { id: "l", grn: "FRX.26.0000037" } as unknown as FulfillmentLine["lot"];
  // КБ1 выдана целиком (сервер набора её не читает), КБ2 — к выдаче (взято), КБ3 ждёт и ничего не нашлось, в КБ4 позиции нет.
  const issued = kit("663К.1", "КБ1", "9", { status: "КБ Выдана", lines: [{ ...sma, issued: "4", lot: bound }] });
  const ready = kit("663К.1", "КБ2", "10", { status: "Готов к выдаче", lines: [{ ...sma, id: "10-1", reserved: "4", lot: bound }] });
  const waiting = kit("663К.1", "КБ3", "11", { lines: [{ ...sma, id: "11-1" }] });
  const other = kit("663К.1", "КБ4", "12");
  const body: FulfillmentFound = { ...found, items: [{ key: "sma", article: "SMA-1", name: "Розетка SMA", unit: "шт", need: "4", taken: "0", waiting: "4", take: "0",
    group: "absent", note: "", match: "", kbs: [{ request_id: "11", kb: "КБ3", need: "4", taken: "0", waiting: "4", take: "0" }], lots: [], line_ids: ["11-1"], picked_ids: [] }] };
  const all = [issued, ready, waiting, other];
  const [row] = kitRows(body, all);
  expect(all.map((request) => kbCell(row, request)?.state ?? null)).toEqual(["issued", "ready", "none", null]);
  expect(kbCell(row, issued)!.text).toBe("КБ1: нужно 4 шт — выдано");
  // Чип — по худшей позиции; закрытая заявка — «выдано»; без своих позиций в ответе — по строкам заявки.
  expect(all.map((request) => kbChipState(request, [row]))).toEqual(["issued", "ready", "none", "none"]);
  // Часть взята, на складе больше нет — «не полностью».
  const partly: FulfillmentFound = { ...body, items: [{ ...body.items![0], kbs: [{ ...body.items![0].kbs[0], need: "8", taken: "4" }] }] };
  expect(kbCell(kitRows(partly, all)[0], waiting)!.state).toBe("part");
});

it("kbCell: «Выдана частично» — жёлтый «выдано N из M», пока остаток не выдан; закрытый остаток — зелёный", () => {
  const sma = { ...line("20-1"), article: "SMA-1", name: "Розетка SMA", unit: "шт" };
  const bound = { id: "l", grn: "FRX.26.0000037" } as unknown as FulfillmentLine["lot"];
  // Выдача частями: выданная часть — своя строка (выдано целиком), остаток — строка с резервом.
  const partly = kit("663К.1", "КБ1", "20", { status: "Выдана частично", lines: [
    { ...sma, requirement: "5", issued: "5", lot: bound }, { ...sma, id: "20-2", requirement: "15", reserved: "15", lot: bound }] });
  const viaFound: FulfillmentFound = { ...found, items: [{ key: "sma", article: "SMA-1", name: "Розетка SMA", unit: "шт", need: "20", taken: "20", waiting: "0", take: "0",
    group: "picked", note: "", match: "", kbs: [{ request_id: "20", kb: "КБ1", need: "20", taken: "20", waiting: "0", take: "0" }], lots: [], line_ids: [], picked_ids: ["20-1", "20-2"] }] };
  const [row] = kitRows(viaFound, [partly]);
  expect(kbCell(row, partly)).toEqual({ state: "part", need: 20, text: "КБ1: нужно 20 шт — есть не полностью (выдано 5 из 20)" });
  expect(kbChipState(partly, [row])).toBe("part");
  // Та же заявка без ответа «найдено» (по строкам) — так же.
  // Та же заявка, которую сервер набора не читает (по строкам заявки и ключу позиции), — так же.
  expect(kbCell({ ...row, item: { ...row.item, kbs: [] } }, partly)!.text).toBe("КБ1: нужно 20 шт — есть не полностью (выдано 5 из 20)");
  // Остаток закрыт — КБ выдана.
  const closed = { ...partly, remainder_closed: { kb_quantity: 5, by: "Мастер", at: null, reason: "хватит" } };
  expect(kbCell(row, closed)!.state).toBe("issued");
  expect(kbChipState(closed, [row])).toBe("issued");
});

it("kbCell: общий склад на две КБ — КБ1 можно выдать, КБ2 не полностью; похожая партия с отметкой «нет на складе»", () => {
  const body: FulfillmentFound = { ...found, items: [
    { key: "nsh", article: "NSH", name: "Наконечник НШВИ", unit: "шт", need: "40", taken: "0", waiting: "40", take: "25", group: "short", note: "не хватает: КБ2 — 15 шт", match: "exact",
      kbs: [{ request_id: "1", kb: "КБ1", need: "20", taken: "0", waiting: "20", take: "20" }, { request_id: "2", kb: "КБ2", need: "20", taken: "0", waiting: "20", take: "5" }],
      lots: [{ ...lot("FRX.26.0000012", "3·А·5", "25"), take: "25" }], line_ids: ["1-1", "2-1"], picked_ids: [] },
    { key: "mgtf", article: "MGTF", name: "Провод МГТФ", unit: "м", need: "6", taken: "0", waiting: "6", take: "0", group: "similar", note: "похожий артикул", match: "fuzzy-x",
      kbs: [{ request_id: "2", kb: "КБ2", need: "6", taken: "0", waiting: "6", take: "0" }], lots: [lot("FRX.26.0000044", "2·Б·2", "60")], line_ids: ["2-2"], picked_ids: [] },
  ] };
  const reqs = initial();
  reqs[1] = { ...reqs[1], lines: reqs[1].lines.map((item) => item.id === "2-2" ? { ...item, absent_at: "2026-12-09T10:00:00", absent_by: "Кладовщик" } as FulfillmentLine : item) };
  const rows = kitRows(body, reqs);
  const nsh = rows.find((row) => row.item.key === "nsh")!;
  expect(reqs.map((request) => kbCell(nsh, request)!.state)).toEqual(["ready", "part"]);
  expect(kbCell(nsh, reqs[1])!.text).toBe("КБ2: нужно 20 шт — есть не полностью (на складе ещё 5, не хватает 15 шт)");
  expect(nsh.note).toBe("не хватает 15 шт");
  const mgtf = rows.find((row) => row.item.key === "mgtf")!;
  expect(mgtf.note).toBe("похожий артикул — проверьте · отмечено «нет на складе»");
  expect(kbCell(mgtf, reqs[1])).toMatchObject({ state: "part", text: "КБ2: нужно 6 м — есть не полностью (на складе похожая партия — проверьте, отмечено «нет на складе»)" });
  expect(kbCell(mgtf, reqs[0])).toBeNull();
});

it("a repeat request («Довыдача») of a КБ has the same name in its column header and on its chip", async () => {
  serve();
  requests = [...requests, kit("663К.1", "КБ1", "3", { kind: "extra", number: "REQ.26.3", lines: [line("3-1")] })];
  const spy = vi.mocked(globalThis.fetch);
  const base = spy.getMockImplementation()!;
  spy.mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/issues" || path === "/api/issues?starts=1") return json({ requests, next_cursor: null });
    return base(input, init);
  });
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click((await screen.findAllByRole("button", { name: /^Открыть 663К\.1( · |$)/ }))[0]);
  const dialog = await screen.findByRole("dialog", { name: "663К.1" });
  await within(dialog).findByRole("button", { name: /^Взять отмеченные/ });
  expect(within(dialog).getAllByRole("columnheader").filter((head) => head.classList.contains("kit-kb")).map((head) => head.textContent))
    .toEqual(["КБ1", "КБ1 довыд.", "КБ2"]);
  expect(within(dialog).getByRole("tab", { name: /^КБ1 довыд\. · ждут 1 — / })).toBeInTheDocument();
});

it("«Набрано»: the tooltip says replacement, refinement or «сравнить не удалось» as the server decided; same — just the article", () => {
  const item = { article: "DS1035-78M", picked_articles: ["DS1035-78-MBNS"] };
  expect(pickedText({ ...item, substitute: false, picked_relation: "refined" })).toBe("Уточнение артикула: в КД DS1035-78M, набрано DS1035-78-MBNS");
  expect(pickedText({ ...item, substitute: false, picked_relation: "unsure" })).toBe("Набрано: DS1035-78-MBNS · в КД DS1035-78M — сравнить не удалось");
  expect(pickedText({ ...item, substitute: false, picked_relation: "same" })).toBe("Набрано: DS1035-78-MBNS");
  expect(pickedText({ ...item, substitute: true, picked_relation: "replaced" })).toBe("Замена: в КД DS1035-78M, набрано DS1035-78-MBNS");
  expect(pickedText({ ...item, picked_articles: [] })).toBe("");
});
