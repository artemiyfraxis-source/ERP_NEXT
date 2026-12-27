import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { FulfillmentPage, notIssuable, partlyIssuable } from "./FulfillmentPage";
import type { FulfillmentLine, FulfillmentRequest, Principal } from "./api";
import { STAFF_PATH, staffResponse } from "./fulfillmentTestStaff";
import { basePurpose, buildBoard, chipTest, kitTitle, mainOfExtra, openExtraFor, openPositions } from "./fulfillmentBoardModel";

/* Доска и окно набора «Комплектации» (обход 12.12.2026): выдача по штукам из «Ждёт поставки», добор после частичной выдачи,
   «+ Заявка» с недостающим и «5,5», поиск по таблице, архив в адресе, окно набора с ошибкой «найдено». «Сегодня» — 7.12.2026. */

const principal: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000001", email: "receiver@example.test", name: "Кладовщик", department: "Склад" },
  roles: ["foreman"], access_level: "foreman", permissions: { fulfillment: "edit", handout: "edit" },
};
const lot = { id: "lot-1", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "", storage_location: "1F4" };
const line = (id: string, extra: Partial<FulfillmentLine> & Record<string, unknown> = {}): FulfillmentLine => ({
  id, requirement_id: id, article: `A-${id}`, name: `Деталь ${id}`, unit: "шт", requirement: "4", reserved: "0", issued: "0",
  returned_good: "0", defective_returned: "0", defective_missing: "0", consumed: "0", lot: null, ...extra,
});
const bound = (id: string, extra: Partial<FulfillmentLine> = {}) => line(id, { reserved: "4", lot, ...extra });
const absent = (id: string) => line(id, { absent_at: "2026-12-05T10:00:00+01:00", absent_by: "Кладовщик" });

let seq = 0;
const kit = (project: string, kb: string, status: string, lines: FulfillmentLine[], extra: Partial<FulfillmentRequest> = {}): FulfillmentRequest => {
  seq += 1;
  return {
    id: `r-${seq}`, number: `REQ.26.${String(seq).padStart(7, "0")}`, version: seq, created_at: "2026-12-01T10:00:00+01:00", requester: "Мастер",
    purpose: `${project} · ${kb} · Жгут`, project, deadline: null, status, kind: "main", handout_location: null, return_location: null,
    fully_reserved: false, lines, ...extra,
  };
};
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const NOW = new Date("2026-12-07T12:00:00+01:00");

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
  window.localStorage.removeItem("erp.fulfillment.view");
});
afterEach(() => {
  vi.useRealTimers(); cleanup(); vi.restoreAllMocks();
  window.localStorage.removeItem("erp.fulfillment.view");
  window.history.replaceState({}, "", "/");
});

type Handler = (path: string, init?: RequestInit) => Response | undefined;
function serve(requests: FulfillmentRequest[], more: Handler = () => undefined, lots: unknown[] = []) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    const own = more(path, init);
    if (own) return own;
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests, next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots });
    if (path.includes("/candidates")) return json({ positions: [] });
    if (path.startsWith("/api/issues/found") || path.endsWith("/found")) return json({ projects: {}, project: "", positions: [], counts: {} });
    throw new Error(`Unexpected request: ${path}`);
  });
}
const column = (title: string) => screen.findByRole("region", { name: title });

/* 713К.4 КБ1 на 20 шт: набрано на 12, остальное «нет на складе» — «Ждёт поставки». */
const waitingKit = () => kit("713К.4", "КБ1", "Недоукомплектован", [bound("1"), absent("2")], { kb_quantity: 20, pieces_covered: 12, pieces_issued: 0 });

it("partlyIssuable is false for a КБ with a quantity: it goes out by pieces", () => {
  const withQuantity = waitingKit();
  expect(partlyIssuable({ ...withQuantity, kb_quantity: null })).toBe(true);
  expect(partlyIssuable(withQuantity)).toBe(false);
});

it("notIssuable counts positions, not lines: a position split by lots is one", () => {
  const split = kit("1К.1", "КБ1", "Недоукомплектован", [bound("1"), line("1", { id: "1b" }), bound("2")]);
  // «Деталь 1» открыта (вторая строка без партии), «Деталь 2» набрана: 1 из 2 позиций, а не 2 из 3 строк.
  expect(notIssuable({ ...split, lines: [bound("1"), line("1", { id: "1b" }), bound("2")] })).toBe("набрано 1 из 2");
});

it("«Ждёт поставки» offers «Выдать на N шт…» as the main step and opens the portion window", async () => {
  serve([waitingKit()]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  const card = (await within(await column("Ждёт поставки")).findByRole("button", { name: /^Открыть 713К\.4/ })).closest("article") as HTMLElement;
  expect(within(card).getByRole("button", { name: "Выдать на N шт…" })).toBeInTheDocument();
  expect(within(card).queryByRole("button", { name: "Проверить приход…" })).not.toBeInTheDocument();
  fireEvent.click(within(card).getByRole("button", { name: "Выдать на N шт…" }));
  expect(await screen.findByRole("dialog", { name: "Выдать в цех · 713К.4 · КБ1" })).toBeInTheDocument();
});

it("a viewer without the handout right still gets «Проверить приход…» in «Ждёт поставки»", async () => {
  serve([waitingKit()]);
  render(<FulfillmentPage principal={{ ...principal, permissions: { fulfillment: "edit" } }} mode="all" />);
  const card = (await within(await column("Ждёт поставки")).findByRole("button", { name: /^Открыть 713К\.4/ })).closest("article") as HTMLElement;
  expect(within(card).getByRole("button", { name: "Проверить приход…" })).toBeInTheDocument();
  expect(within(card).queryByRole("button", { name: "Выдать на N шт…" })).not.toBeInTheDocument();
});

/* Выдано 12 из 20, а строка ещё ждёт ГРН. */
const partlyKit = () => kit("713К.4", "КБ1", "Выдана частично", [bound("1", { issued: "4", reserved: "0" }), line("2", { requirement: "60" })], { kb_quantity: 20, pieces_covered: 12, pieces_issued: 12 });

it("a partly issued КБ keeps showing what still waits, counts in «Ждут поставки» and offers «Продолжить набор…»", async () => {
  serve([partlyKit()]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  const card = (await within(await column("К выдаче")).findByRole("button", { name: /^Открыть 713К\.4/ })).closest("article") as HTMLElement;
  expect(within(card).getByText("Ещё не набрано")).toBeInTheDocument();
  expect(within(card).getByText("Деталь 2")).toBeInTheDocument();
  expect(within(card).getByText("60 шт")).toBeInTheDocument();
  expect(within(card).getByText("ждёт ГРН")).toBeInTheDocument();
  expect(within(card).getByRole("button", { name: "Продолжить набор…" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Ждут поставки/ })).toHaveTextContent("1");
});

it("a partly issued КБ with nothing left open has no open block and no «Продолжить набор…»", async () => {
  serve([kit("713К.4", "КБ1", "Выдана частично", [bound("1", { issued: "4", reserved: "0" })], { kb_quantity: 20, pieces_covered: 20, pieces_issued: 12 })]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  const card = (await within(await column("К выдаче")).findByRole("button", { name: /^Открыть 713К\.4/ })).closest("article") as HTMLElement;
  expect(within(card).queryByText("Ещё не набрано")).not.toBeInTheDocument();
  expect(within(card).queryByRole("button", { name: "Продолжить набор…" })).not.toBeInTheDocument();
});

it("the kit window shows the reason when «найдено» fails, and «Повторить» reads it again", async () => {
  let attempts = 0;
  serve([kit("713К.4", "КБ1", "Недоукомплектован", [bound("1"), line("2")])], (path) => {
    if (path.endsWith("/found") && !path.startsWith("/api/issues/found")) {
      attempts += 1;
      return attempts === 1 ? json({ detail: "проект не найден" }, 404) : json({ project: "713К.4", positions: [], counts: {} });
    }
    return undefined;
  });
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть 713К\.4/ }));
  const dialog = await screen.findByRole("dialog", { name: "713К.4" });
  expect(await within(dialog).findByText(/проект не найден/)).toBeInTheDocument();
  expect(within(dialog).queryByText("Загружаю…")).not.toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole("button", { name: "Повторить" }));
  await waitFor(() => expect(within(dialog).queryByRole("button", { name: "Повторить" })).not.toBeInTheDocument());
  expect(attempts).toBe(2);
});

it("a top-up of a manual request («708К.2 / КБ1 · Довыдача: …») is titled «708К.2 · КБ1 · довыдача» and links only its own КБ", () => {
  const main = kit("", "КБ1", "Недоукомплектован", [line("1")], { purpose: "708К.2 / КБ1", project: "" });
  const other = kit("", "КБ1", "Укомплектован", [bound("2")], { purpose: "614К.1 / КБ1", project: "" });
  // Прежний ответ сервера: проект довыдачи — «708К.2 / КБ1», причина — в «названии КБ».
  const extra = kit("", "КБ1", "Новая", [line("3")], { kind: "extra", purpose: "708К.2 / КБ1 · Довыдача: недобор REQ.26.0000003", project: "708К.2 / КБ1" });
  expect(basePurpose(extra)).toBe("708К.2 / КБ1");
  expect(kitTitle(extra)).toBe("708К.2 · КБ1 · довыдача");
  expect(kitTitle(main)).toBe("708К.2 · КБ1");
  expect(openExtraFor(main, [main, other, extra])).toBe(extra);
  expect(openExtraFor(other, [main, other, extra])).toBeUndefined();
  expect(mainOfExtra(extra, [other, main, extra])).toBe(main);
  const board = buildBoard([main, other, extra], NOW);
  expect(board.notStarted.map((card) => card.title)).toContain("708К.2 · КБ1 · довыдача");
});

it("«Ждут поставки» counts a partly issued КБ that still has open lines, and lists its open positions", () => {
  const partly = partlyKit();
  expect(chipTest("supply", NOW)(partly)).toBe(true);
  expect(chipTest("supply", NOW)(kit("1К.1", "КБ1", "Выдана частично", [bound("1", { issued: "4", reserved: "0" })]))).toBe(false);
  expect(openPositions([partly])).toEqual([{ name: "Деталь 2", qty: 60, unit: "шт", absent: false, arrival: null }]);
});

/* «+ Заявка»: склад с одной позицией, 10 штук в двух партиях. */
const lots = [
  { id: "l1", warehouse: "ЦАР", grn: "PPM.26.000001", package: "", article: "CON-1", name: "Разъём", unit: "шт", storage_location: "1A1", available: "10" },
  { id: "l2", warehouse: "ЦАР", grn: "PPM.26.000002", package: "", article: "CON-2", name: "Разъём (другой)", unit: "шт", storage_location: "1A2", available: "5" },
];

it("«+ Заявка» opens in a window, takes «5,5» as 5.5, names the item first, and sends the shortage as a line without a lot", async () => {
  const created: unknown[] = [];
  serve([], (path, init) => {
    if (init?.method === "POST" && path === "/api/issues") { created.push(JSON.parse(String(init.body))); return json({ request: kit("", "КБ7", "Новая", [line("1")]) }); }
    return undefined;
  }, lots);
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: "+ Заявка" }));
  const dialog = await screen.findByRole("dialog", { name: "Новая заявка на комплектацию" });
  const form = within(dialog).getByRole("form", { name: "Новая заявка на комплектацию" });
  // Таблица по местам: место, позиция, артикул, доступно, сколько; два артикула — две строки.
  const stock = within(form).getByRole("table", { name: "Наименования на складе" });
  const rows = within(stock).getAllByRole("row").slice(1).map((row) => within(row).getAllByRole("cell").slice(0, 4).map((cell) => cell.textContent?.replace(/\s/g, " ")));
  expect(rows).toEqual([["1A1", "Разъём", "CON-1", "10 шт"], ["1A2", "Разъём (другой)", "CON-2", "5 шт"]]);
  const qty = within(form).getByLabelText("Сколько: Разъём");
  fireEvent.change(qty, { target: { value: "5,5" } });
  expect(qty).toHaveValue("5,5");
  expect(within(form).getByRole("button", { name: "Добавить: Разъём" })).toBeEnabled();
  fireEvent.change(qty, { target: { value: "12,5" } });
  fireEvent.click(within(form).getByRole("button", { name: "Добавить: Разъём" }));
  // Не хватает — положительным числом, не «−2,5».
  expect(within(form).getByText(/^Не хватает на складе: Разъём — 2,5\s*шт/)).toBeInTheDocument();
  expect(within(form).queryByText(/−/)).not.toBeInTheDocument();
  fireEvent.change(within(form).getByLabelText("Назначение"), { target: { value: "Тест 999К.1 / КБ7" } });
  fireEvent.change(within(form).getByLabelText("Дедлайн"), { target: { value: "2026-12-20" } });
  fireEvent.click(within(form).getByRole("button", { name: "Оформить заявку (1 поз.)" }));
  await waitFor(() => expect(created).toHaveLength(1));
  expect(created[0]).toMatchObject({
    lines: [
      { name: "Разъём", requirement: "10", lot_id: "l1" },
      { name: "Разъём", requirement: "2.5" },
    ],
    short_note: ["Разъём: не хватает 2,5 шт"],
  });
  expect((created[0] as { lines: Array<Record<string, unknown>> }).lines[1]).not.toHaveProperty("lot_id");
});

it("«Заявка по расчёту» opens in a window too", async () => {
  serve([], () => undefined, lots);
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: "Заявка по расчёту" }));
  expect(await screen.findByRole("dialog", { name: "Заявка по расчёту" })).toBeInTheDocument();
});

const tableOn = () => window.localStorage.setItem("erp.fulfillment.view", "table");

it("the table search finds a request by a line's article and ГРН; a search with no hit says so, not «Заявок нет»", async () => {
  tableOn();
  const one = kit("713К.4", "КБ1", "Недоукомплектован", [bound("1", { article: "PVAM-1.5-BK" }), line("2")]);
  const two = kit("621К.2", "КБ1", "Новая", [line("3", { article: "KSP-9" })]);
  serve([one, two]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  const search = await screen.findByRole("searchbox");
  fireEvent.change(search, { target: { value: "PVAM-1.5" } });
  await waitFor(() => expect(screen.queryByText(one.number)).toBeInTheDocument());
  expect(screen.queryByText(two.number)).not.toBeInTheDocument();
  fireEvent.change(search, { target: { value: "FRX.26.0000001" } });
  await waitFor(() => expect(screen.queryByText(one.number)).toBeInTheDocument());
  fireEvent.change(search, { target: { value: "нетничего" } });
  expect(await screen.findByText(/^Ничего не найдено — измените поиск/)).toBeInTheDocument();
  expect(screen.queryByText(/^Заявок нет/)).not.toBeInTheDocument();
});

it("a click on a table row opens the request in a window titled by its purpose; a project link opens the project window", async () => {
  tableOn();
  const one = kit("", "КБ2", "Недоукомплектован", [line("1")], { purpose: "614К.1 / КБ2", project: "" });
  const two = kit("728К.2", "КБ1", "Недоукомплектован", [bound("2")]);
  serve([one, two]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click(await screen.findByText(one.number));
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByText("614К.1 · КБ2", { selector: "strong" })).toBeInTheDocument();
  fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  fireEvent.click(screen.getByRole("button", { name: "728К.2" }));
  expect(await screen.findByRole("dialog", { name: "728К.2" })).toBeInTheDocument();
});

it("the archive lives in the address; a cancelled request waits for nothing and shows «—»", async () => {
  tableOn();
  const cancelled = kit("621К.2", "КБ1", "Отменена", [line("1"), line("2")]);
  serve([cancelled]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: "Архив" }));
  expect(window.location.search).toContain("archive=1");
  const row = (await screen.findByText(cancelled.number)).closest("tr") as HTMLElement;
  const headers = within(row.closest("table")!).getAllByRole("columnheader").map((cell) => cell.textContent ?? "");
  const cells = within(row).getAllByRole("cell");
  // «Ждут ГРН» и пустая «Выдано, шт» в архиве места не занимают (KIT-21); на их месте — когда закрыта и кто получил.
  expect(headers.some((title) => /^(Ждут ГРН|Выдано, шт)/.test(title))).toBe(false);
  expect(cells[headers.findIndex((title) => title.startsWith("Закрыта"))]).toHaveTextContent("—");
  expect(cells[headers.findIndex((title) => title.startsWith("Получил"))]).toHaveTextContent("—");
  fireEvent.click(screen.getByRole("button", { name: "Активные" }));
  expect(window.location.search).not.toContain("archive");
});

it("the archive opens again after a reload (`&archive=1`)", async () => {
  tableOn();
  window.history.replaceState({}, "", "/?section=kitting&archive=1");
  serve([kit("621К.2", "КБ1", "Готово", [bound("1", { issued: "4", reserved: "0" })], { at_closed: "2026-12-01T10:00:00+01:00" })]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  expect(await screen.findByRole("button", { name: "Активные" })).toBeInTheDocument();
});
