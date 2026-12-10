import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { FulfillmentPage } from "./FulfillmentPage";
import type { FulfillmentFound, FulfillmentLine, FulfillmentRequest, Principal } from "./api";
import { STAFF_PATH, staffResponse } from "./fulfillmentTestStaff";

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
  id, number: `REQ.26.${id}`, version: 3, created_at: "2026-12-01T10:00:00+03:00", requester: "Мастер", purpose: `${project} · ${kb} · Жгут`, project,
  deadline: "2026-12-12", status: "Новая", kind: "main", handout_location: null, return_location: null, fully_reserved: false,
  lines: [line(`${id}-1`), line(`${id}-2`)], ...extra,
});
const initial = () => [
  kit("663К.1", "КБ1", "1", { workshop_start: { planned_start: "2026-12-08T08:00:00+03:00", task_id: "t1", task_number: "ПЗ-1" }, executor: { staff_id: "staff-1", name: "Иванов С." } }),
  kit("663К.1", "КБ2", "2"),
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
};
const scanDone = {
  message: "FRX.26.0000037: Розетка SMA → КБ1 4 шт · КБ2 ждёт ещё 12 шт", lot_id: "lot-1", grn: "FRX.26.0000037", package: "3", article: "SMA-1", kb: "КБ1",
  reserved: "4", remaining: "14", waiting_kb: "КБ2", waiting_kb_need: "12", unit: "шт", bindings: [{ line_id: "1-1", lot_id: "lot-1" }], versions: { "1": 4 },
  scan_id: "scan-1",
};

const brief = { counts: found.counts, found: [{ line_id: "1-1", request_id: "1" }, { line_id: "2-1", request_id: "2" }] };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const posts: Array<{ path: string; body: Record<string, unknown> }> = [];
const gets: string[] = [];
let scanFails = false;
let undoStatus = 200;
let bindStatus = 200;
let scanGate: Promise<void> | null = null;
let scanProject = "663К.1";
let scanDetail = "ГРН FRX.26.9999999 не найден на складе";
function serve() {
  posts.length = 0; gets.length = 0; scanFails = false; undoStatus = 200; bindStatus = 200; scanGate = null; requests = initial();
  scanProject = "663К.1"; scanDetail = "ГРН FRX.26.9999999 не найден на складе";
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (init?.method === "POST") {
      posts.push({ path, body: JSON.parse(String(init.body)) });
      if (path.endsWith("/scan-grn")) {
        if (scanGate) await scanGate;
        return scanFails ? json({ detail: scanDetail }, 422) : json({ ...scanDone, project: scanProject });
      }
      if (path.endsWith("/scan-grn/undo")) return undoStatus === 200 ? json({ requests }) : json({ detail: "Заявку изменили после скана — обнови экран и сними резерв вручную" }, undoStatus);
      if (path.endsWith("/bind-found") && bindStatus !== 200) return json({ detail: bindStatus === 409 ? "Заявка изменилась, обновите доску" : "Нечего набирать: найденных позиций нет" }, bindStatus);
      if (path.endsWith("/take-lines")) return json({ message: "Взято 0 из 1 поз. Не взято: Розетка SMA (КБ1) — уже набрана.", taken: 0, requests: [],
        lines: [{ request_id: "1", line_id: "1-1", kb: "КБ1", name: "Розетка SMA", unit: "шт", taken: "0", short: "0", grns: [], refused: "уже набрана" }] });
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
    if (path.endsWith("/found")) return json(found);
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
  expect(await within(card).findByText("2 из 4", { exact: false })).toBeInTheDocument();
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

it("project window: one table in walking order, found rows ticked, «Взять отмеченные (N)» sends the lines; a refusal stays in its row", async () => {
  serve();
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть 663К\.1( · |$)/ }));
  const dialog = await screen.findByRole("dialog", { name: "663К.1" });
  await within(dialog).findByRole("button", { name: "Взять отмеченные (2)" });
  const rows = within(dialog).getAllByRole("row").filter((row) => row.hasAttribute("data-kit-line"));
  // По местам хранения — как идти по складу; ждущее без места — после.
  expect(rows.map((row) => row.getAttribute("data-kit-line"))).toEqual(["1-1", "2-1", "1-2", "2-2"]);
  expect(within(rows[0]).getByRole("checkbox")).toBeChecked();
  // Место с площадкой; подпись — чем совпало: наименование или тот же артикул КД (ревью RD3).
  expect(rows[0]).toHaveTextContent("1·А·2 · ЦАР");
  expect(rows[0]).toHaveTextContent("по наименованию");
  expect(rows[1]).toHaveTextContent("тот же артикул");
  expect(within(rows[2]).queryByRole("checkbox")).not.toBeInTheDocument();  // «похоже» — выбор, не галочка
  expect(within(rows[2]).getByRole("button", { name: "Выбрать…" })).toBeInTheDocument();
  expect(rows[3]).toHaveTextContent("ждёт поставки");
  expect(within(dialog).queryByRole("region", { name: "Найдено на складе" })).not.toBeInTheDocument();
  expect(within(dialog).getByText("Отмечено", { exact: false })).toHaveTextContent("Отмечено 2 из 4 · в резерв: 4 шт · 49 м");
  fireEvent.click(within(dialog).getByRole("checkbox", { name: "Взять: Кабель RG316, КБ2" }));
  fireEvent.click(within(dialog).getByRole("button", { name: "Взять отмеченные (1)" }));
  await waitFor(() => expect(posts.find((post) => post.path.endsWith("/take-lines"))).toBeTruthy());
  expect(posts.find((post) => post.path.endsWith("/take-lines"))!.body).toEqual({ lines: [{ request_id: "1", line_id: "1-1" }], versions: { "1": 3, "2": 3 } });
  expect(await within(dialog).findByText("не взято: уже набрана")).toBeInTheDocument();
  expect(within(dialog).getByText("Взято 0 из 1 поз. Не взято: Розетка SMA (КБ1) — уже набрана.")).toBeInTheDocument();
});

it("project window: a scanned ГРН of a found row (any layout) ticks it and pins that lot; other codes go to the server scan, words stay a filter", async () => {
  serve();
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть 663К\.1( · |$)/ }));
  const dialog = await screen.findByRole("dialog", { name: "663К.1" });
  fireEvent.click(await within(dialog).findByRole("checkbox", { name: "Отметить все найденные" }));
  expect(within(dialog).getByRole("button", { name: "Взять отмеченные (0)" })).toBeDisabled();
  const input = within(dialog).getByRole("searchbox", { name: "Скан ГРН или поиск по набору" });
  // Сканер в русской раскладке: «АКЧю26ю0000044» = FRX.26.0000044.
  fireEvent.change(input, { target: { value: "АКЧю26ю0000044" } });
  fireEvent.submit(input.closest("form")!);
  expect(within(dialog).getByRole("checkbox", { name: "Взять: Кабель RG316, КБ2" })).toBeChecked();
  expect(within(dialog).getByText("Отмечено: Кабель RG316 (КБ2) — FRX.26.0000044")).toBeInTheDocument();
  expect(within(dialog).getByText("FRX.26.0000044 · скан")).toBeInTheDocument();
  expect(input).toHaveValue("");
  expect(posts.find((post) => post.path.endsWith("/scan-grn"))).toBeUndefined();
  fireEvent.click(within(dialog).getByRole("button", { name: "Взять отмеченные (1)" }));
  await waitFor(() => expect(posts.find((post) => post.path.endsWith("/take-lines"))).toBeTruthy());
  expect(posts.find((post) => post.path.endsWith("/take-lines"))!.body).toEqual({
    lines: [{ request_id: "2", line_id: "2-1", lots: [{ lot_id: "lot-FRX.26.0000044" }] }], versions: { "1": 3, "2": 3 },
  });
  // Коробка другого проекта: на сервер, ответ называет проект и даёт «отменить».
  scanProject = "999К.1";
  fireEvent.change(input, { target: { value: "FRX.26.0000099" } });
  fireEvent.submit(input.closest("form")!);
  await waitFor(() => expect(posts.find((post) => post.path === "/api/issues/scan-grn")).toBeTruthy());
  expect(posts.find((post) => post.path === "/api/issues/scan-grn")!.body).toEqual({ code: "FRX.26.0000099" });
  expect(await within(dialog).findByText(`Проект 999К.1: ${scanDone.message}`)).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "отменить" })).toBeInTheDocument();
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
  expect(within(dialog).getAllByRole("row").filter((row) => row.hasAttribute("data-kit-line")).map((row) => row.getAttribute("data-kit-line"))).toEqual(["1-2"]);
  expect(posts.filter((post) => post.path.endsWith("/scan-grn"))).toHaveLength(scans);
});

it("project window: «Выбрать…» opens the picker with the lots the server found for the row first, with the reason", async () => {
  serve();
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть 663К\.1( · |$)/ }));
  const dialog = await screen.findByRole("dialog", { name: "663К.1" });
  fireEvent.click(await within(dialog).findByRole("button", { name: "Выбрать…" }));
  const picker = within(dialog).getByRole("searchbox", { name: "Поиск партии для Деталь 1-2" }).closest(".lot-picker") as HTMLElement;
  expect(picker).toHaveTextContent("не хватает: есть 5 шт");
  // Найденная сервером партия — первой и с пометкой, хотя поиск по наименованию строки её не нашёл бы.
  const rows = within(picker).getAllByRole("row").slice(1);
  expect(rows[0]).toHaveTextContent("FRX.26.0000012");
  expect(rows[0]).toHaveTextContent("найдено для строки");
});

it.each([[409, "Заявка изменилась, обновите доску"], [422, "Нечего набирать: найденных позиций нет"]])("board «Набрать найденное»: %i shows the Russian detail inline", async (status, detail) => {
  serve();
  render(<FulfillmentPage principal={principal} mode="all" />);
  const card = (await screen.findByRole("button", { name: /^Открыть 663К\.1( · |$)/ })).closest("article") as HTMLElement;
  await within(card).findByText("2 из 4", { exact: false });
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

it("project window: «Взять» in the row's «Берём» cell takes just that line; the chip says the state, the reason is quiet; «Выдать комплекты» says why it is off", async () => {
  serve();
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть 663К\.1( · |$)/ }));
  const dialog = await screen.findByRole("dialog", { name: "663К.1" });
  const row = (await within(dialog).findAllByRole("row")).find((item) => item.getAttribute("data-kit-line") === "2-1")!;
  expect(row.querySelector(".status-chip")).toHaveTextContent("найдено · тот же артикул");
  const similar = within(dialog).getAllByRole("row").find((item) => item.getAttribute("data-kit-line") === "1-2")!;
  expect(similar.querySelector(".status-chip")).toHaveTextContent("не хватает: есть 5 шт");
  expect(within(similar).queryByRole("button", { name: /^Взять/ })).not.toBeInTheDocument();
  const issue = within(dialog).getByRole("button", { name: "Выдать комплекты" });
  expect(issue).toBeDisabled();
  expect(document.getElementById(issue.getAttribute("aria-describedby")!)).toHaveTextContent("нечего выдавать");
  fireEvent.click(within(row).getByRole("button", { name: "Взять 49 м: Кабель RG316, КБ2" }));
  await waitFor(() => expect(posts.find((post) => post.path.endsWith("/take-lines"))).toBeTruthy());
  expect(posts.find((post) => post.path.endsWith("/take-lines"))!.body).toEqual({ lines: [{ request_id: "2", line_id: "2-1" }], versions: { "1": 3, "2": 3 } });
});
