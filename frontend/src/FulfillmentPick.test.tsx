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
const lot = (grn: string, place: string, free: string) => ({ lot_id: `lot-${grn}`, grn, package: "3", free, place });
const found: FulfillmentFound = {
  project: "663К.1",
  positions: [
    { line_id: "1-1", request_id: "1", kb: "КБ1", article: "SMA-1", name: "Розетка SMA", unit: "шт", need: "4", group: "found", lots: [lot("FRX.26.0000037", "1·А·2", "18")] },
    { line_id: "2-1", request_id: "2", kb: "КБ2", article: "RG316", name: "Кабель RG316", unit: "м", need: "49", group: "found", lots: [lot("FRX.26.0000044", "2·Б·2", "60")] },
    { line_id: "1-2", request_id: "1", kb: "КБ1", article: "NSH", name: "Наконечник НШВИ", unit: "шт", need: "20", group: "similar", lots: [lot("FRX.26.0000012", "3·А·5", "5")] },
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
function serve() {
  posts.length = 0; gets.length = 0; scanFails = false; undoStatus = 200; bindStatus = 200; scanGate = null; requests = initial();
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (init?.method === "POST") {
      posts.push({ path, body: JSON.parse(String(init.body)) });
      if (path.endsWith("/scan-grn")) {
        if (scanGate) await scanGate;
        return scanFails ? json({ detail: "ГРН FRX.26.9999999 не найден на складе" }, 422) : json({ ...scanDone, project: "663К.1" });
      }
      if (path.endsWith("/scan-grn/undo")) return undoStatus === 200 ? json({ requests }) : json({ detail: "Заявку изменили после скана — обнови экран и сними резерв вручную" }, undoStatus);
      if (path.endsWith("/bind-found") && bindStatus !== 200) return json({ detail: bindStatus === 409 ? "Заявка изменилась, обновите доску" : "Нечего набирать: найденных позиций нет" }, bindStatus);
      if (path.endsWith("/bind-found")) { requests = requests.map((request) => ({ ...request, version: request.version + 1 })); return json({ reserved_positions: 2, partial_positions: 0, requests }); }
      return json({ request: requests[0], message: "ok", requests: [] });
    }
    gets.push(path);
    if (path === "/api/issues" || path === "/api/issues?starts=1") return json({ requests, next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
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
  render(<FulfillmentPage principal={principal} mode="pick" />);
  const card = (await screen.findByRole("button", { name: "Открыть 663К.1" })).closest("article") as HTMLElement;
  expect(within(card).getByText("08.12")).toBeInTheDocument();
  expect(await within(card).findByText("2 из 4", { exact: false })).toBeInTheDocument();
  expect(gets).toContain("/api/issues?starts=1");
  expect(batches()).toEqual([`/api/issues/found?project=${encodeURIComponent("663К.1")}`]);
  expect(gets.some((path) => path.includes("/projects/") && path.endsWith("/found"))).toBe(false);
  fireEvent.click(within(card).getByRole("button", { name: "Набрать найденное · 2" }));
  await waitFor(() => expect(posts.find((post) => post.path.endsWith("/bind-found"))).toBeTruthy());
  const bind = posts.find((post) => post.path.endsWith("/bind-found"))!;
  expect(bind.path).toBe("/api/issues/projects/663%D0%9A.1/bind-found");
  expect(bind.body).toEqual({ line_ids: ["1-1", "2-1"], versions: { "1": 3, "2": 3 } });
  expect(await screen.findByText("663К.1: назначено поз. 2")).toBeInTheDocument();
  // The reload brought new versions: «найдено» is read again, once.
  await waitFor(() => expect(batches()).toHaveLength(2));
});

it("board: a reload with the same requests and versions does not re-read «найдено»", async () => {
  serve();
  render(<FulfillmentPage principal={principal} mode="pick" />);
  await screen.findByRole("button", { name: "Открыть 663К.1" });
  await waitFor(() => expect(batches()).toHaveLength(1));
  const input = screen.getByPlaceholderText("Сканируйте ГРН с этикетки");
  fireEvent.change(input, { target: { value: "FRX.26.0000037" } });
  fireEvent.submit(input.closest("form")!);
  expect(await screen.findByText(scanDone.message)).toBeInTheDocument();
  await waitFor(() => expect(gets.filter((path) => path.startsWith("/api/issues?")).length).toBe(2));
  expect(batches()).toHaveLength(1);
});

it("board «Скан ГРН»: posts only the code, keeps focus, shows the result line, undoes it and shows the Russian error inline", async () => {
  serve();
  render(<FulfillmentPage principal={principal} mode="pick" />);
  await screen.findByRole("button", { name: "Открыть 663К.1" });
  const input = screen.getByPlaceholderText("Сканируйте ГРН с этикетки");
  expect(input).toHaveFocus();
  fireEvent.change(input, { target: { value: "FRX.26.0000037" } });
  fireEvent.submit(input.closest("form")!);
  expect(screen.queryByLabelText("Проект для скана ГРН")).not.toBeInTheDocument();
  expect(await screen.findByText(scanDone.message)).toBeInTheDocument();
  expect(posts.find((post) => post.path.endsWith("/scan-grn"))!.path).toBe("/api/issues/scan-grn");
  expect(posts.find((post) => post.path.endsWith("/scan-grn"))!.body).toEqual({ code: "FRX.26.0000037" });
  await waitFor(() => expect(input).toHaveFocus());
  fireEvent.click(screen.getByRole("button", { name: "отменить" }));
  await waitFor(() => expect(posts.find((post) => post.path.endsWith("/scan-grn/undo"))).toBeTruthy());
  expect(posts.find((post) => post.path.endsWith("/scan-grn/undo"))!.path).toBe("/api/issues/projects/663%D0%9A.1/scan-grn/undo");
  expect(posts.find((post) => post.path.endsWith("/scan-grn/undo"))!.body).toEqual({ scan_id: "scan-1", versions: scanDone.versions });
  await waitFor(() => expect(screen.queryByText(scanDone.message)).not.toBeInTheDocument());
  scanFails = true;
  fireEvent.change(input, { target: { value: "FRX.26.9999999" } });
  fireEvent.submit(input.closest("form")!);
  expect(await screen.findByText("ГРН FRX.26.9999999 не найден на складе")).toBeInTheDocument();
  await waitFor(() => expect(input).toHaveFocus());
});

/** Как сканер (и userEvent.type): символ за символом в текущее значение поля, затем Enter. */
function typeScan(input: HTMLInputElement, text: string) {
  for (const char of text) fireEvent.change(input, { target: { value: input.value + char } });
  fireEvent.submit(input.closest("form")!);
}

it("«Скан ГРН» never disables the field: Enter queues the code and clears the field at once — two fast scans never glue", async () => {
  serve();
  render(<FulfillmentPage principal={principal} mode="pick" />);
  await screen.findByRole("button", { name: "Открыть 663К.1" });
  const input = screen.getByPlaceholderText("Сканируйте ГРН с этикетки") as HTMLInputElement;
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
  await waitFor(() => expect(input).toHaveFocus());
});

it("undo refused with 409: the undo line goes away, the board reloads and the reason stays", async () => {
  serve();
  render(<FulfillmentPage principal={principal} mode="pick" />);
  await screen.findByRole("button", { name: "Открыть 663К.1" });
  const input = screen.getByPlaceholderText("Сканируйте ГРН с этикетки");
  fireEvent.change(input, { target: { value: "FRX.26.0000037" } });
  fireEvent.submit(input.closest("form")!);
  expect(await screen.findByText(scanDone.message)).toBeInTheDocument();
  const reloads = gets.filter((path) => path.startsWith("/api/issues?")).length;
  undoStatus = 409;
  fireEvent.click(screen.getByRole("button", { name: "отменить" }));
  expect(await screen.findByText("Заявку изменили после скана — обнови экран и сними резерв вручную")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "отменить" })).not.toBeInTheDocument();
  await waitFor(() => expect(gets.filter((path) => path.startsWith("/api/issues?")).length).toBe(reloads + 1));
});

it("without the right to edit: no «найдено» read, no scan field, no button", async () => {
  serve();
  render(<FulfillmentPage principal={{ ...principal, permissions: { fulfillment: "view", handout: "view" } }} mode="pick" />);
  await screen.findByRole("button", { name: "Открыть 663К.1" });
  expect(screen.queryByPlaceholderText("Сканируйте ГРН с этикетки")).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Набрать найденное/ })).not.toBeInTheDocument();
  expect(batches()).toEqual([]);
});

it("project window: sections, checkboxes only on found rows, «Назначить отмеченные» sends the line ids; a scan field is there too", async () => {
  serve();
  render(<FulfillmentPage principal={principal} mode="pick" />);
  fireEvent.click(await screen.findByRole("button", { name: "Открыть 663К.1" }));
  const dialog = await screen.findByRole("dialog", { name: "663К.1" });
  const sectionFound = await within(dialog).findByRole("region", { name: "Найдено на складе" });
  expect(within(sectionFound).getByText("1·А·2")).toBeInTheDocument();
  expect(within(sectionFound).getByText("FRX.26.0000044", { exact: false })).toBeInTheDocument();
  const similar = within(dialog).getByRole("region", { name: "Похожее или не хватает" });
  expect(similar).toHaveTextContent("Наконечник НШВИ");
  expect(within(similar).queryByRole("checkbox")).not.toBeInTheDocument();
  expect(within(dialog).getByRole("region", { name: "Нет на складе" })).toHaveTextContent("Провод МГТФ");
  expect(within(dialog).getByRole("region", { name: "Набрано" })).toBeInTheDocument();
  expect(within(dialog).getByRole("region", { name: "Спишется со склада" })).toBeInTheDocument();
  expect(within(dialog).getByPlaceholderText("Сканируйте ГРН с этикетки")).toBeInTheDocument();
  fireEvent.click(within(sectionFound).getByRole("checkbox", { name: "Отметить: Кабель RG316, КБ2" }));
  fireEvent.click(within(sectionFound).getByRole("button", { name: "Назначить отмеченные · 1" }));
  await waitFor(() => expect(posts.find((post) => post.path.endsWith("/bind-found"))).toBeTruthy());
  expect(posts.find((post) => post.path.endsWith("/bind-found"))!.body).toEqual({ line_ids: ["1-1"], versions: { "1": 3, "2": 3 } });
  expect(await screen.findByText("Назначено поз.: 2")).toBeInTheDocument();
});

it("project window «Скан ГРН» sends the versions of that project's requests", async () => {
  serve();
  render(<FulfillmentPage principal={principal} mode="pick" />);
  fireEvent.click(await screen.findByRole("button", { name: "Открыть 663К.1" }));
  const dialog = await screen.findByRole("dialog", { name: "663К.1" });
  const input = within(dialog).getByPlaceholderText("Сканируйте ГРН с этикетки");
  fireEvent.change(input, { target: { value: "FRX.26.0000037" } });
  fireEvent.submit(input.closest("form")!);
  await waitFor(() => expect(posts.find((post) => post.path.endsWith("/scan-grn"))).toBeTruthy());
  const scan = posts.find((post) => post.path.endsWith("/scan-grn"))!;
  expect(scan.path).toBe("/api/issues/projects/663%D0%9A.1/scan-grn");
  expect(scan.body).toEqual({ code: "FRX.26.0000037", versions: { "1": 3, "2": 3 } });
});

it.each([[409, "Заявка изменилась, обновите доску"], [422, "Нечего набирать: найденных позиций нет"]])("board «Набрать найденное»: %i shows the Russian detail inline", async (status, detail) => {
  serve();
  render(<FulfillmentPage principal={principal} mode="pick" />);
  const card = (await screen.findByRole("button", { name: "Открыть 663К.1" })).closest("article") as HTMLElement;
  const button = await within(card).findByRole("button", { name: "Набрать найденное · 2" });
  bindStatus = status;
  fireEvent.click(button);
  expect(await screen.findByRole("alert")).toHaveTextContent(detail);
});

it("a project split over two columns: each card counts and binds only its own КБ", async () => {
  serve();
  requests = [requests[0], { ...requests[1], status: "Недоукомплектован" }];
  render(<FulfillmentPage principal={principal} mode="pick" />);
  const cards = (await screen.findAllByRole("button", { name: "Открыть 663К.1" })).map((button) => button.closest("article") as HTMLElement);
  expect(cards).toHaveLength(2);
  const [fresh, started] = cards;
  expect(await within(fresh).findByText("1 из 2", { exact: false })).toBeInTheDocument();
  expect(within(started).getByText("на складе найдено ещё", { exact: false })).toHaveTextContent("на складе найдено ещё 1 поз.");
  fireEvent.click(within(started).getByRole("button", { name: "Набрать найденное · 1" }));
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
  render(<FulfillmentPage principal={principal} mode="pick" />);
  await screen.findAllByRole("button", { name: "Открыть 663К.1" });
  await waitFor(() => expect(asked).toBeGreaterThan(0));
  expect(screen.queryByText(/найдено ещё/)).not.toBeInTheDocument();
});
