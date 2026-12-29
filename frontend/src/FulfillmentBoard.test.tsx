import { cleanup, createEvent, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { FulfillmentPage } from "./FulfillmentPage";
import type { FulfillmentLine, FulfillmentRequest, Principal } from "./api";
import { STAFF_PATH, staffResponse } from "./fulfillmentTestStaff";
import { SCAN_TAIL_MS } from "./scanKeys";

/* Доска «Запросов на комплектацию» и «Выдачи со списанием»: колонки, карточка = проект в колонке, окно, пакетные кнопки.
   Правила колонок — в fulfillmentBoard.test.ts. «Сегодня» — 7.12.2026. */

const principal: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000001", email: "receiver@example.test", name: "Кладовщик", department: "Склад" },
  roles: ["foreman"],
  access_level: "foreman",
  permissions: { fulfillment: "edit", handout: "edit" },
};
const lot = { id: "lot-1", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "", storage_location: "1F4" };
const line = (id: string, extra: Partial<FulfillmentLine> & Record<string, unknown> = {}): FulfillmentLine => ({
  id, requirement_id: id, article: `A-${id}`, name: `Деталь ${id}`, unit: "шт", requirement: "4", reserved: "0", issued: "0",
  returned_good: "0", defective_returned: "0", defective_missing: "0", consumed: "0", lot: null, ...extra,
});
const bound = (id: string) => line(id, { reserved: "4", lot });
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

function json(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}
const posts: Array<{ path: string; body: unknown }> = [];
function serve(requests: FulfillmentRequest[]) {
  posts.length = 0;
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (init?.method === "POST") { posts.push({ path, body: JSON.parse(String(init.body)) }); return json({ request: requests[0], message: "ok", requests: [] }); }
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests, next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path.includes("/candidates")) return json({ positions: [] });
    if (path === "/api/issues/shortage") return json({ lines: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
}
const column = (title: string) => screen.getByRole("region", { name: title });

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-07T12:00:00+01:00"));
  window.localStorage.removeItem("erp.fulfillment.view");
});
afterEach(() => {
  vi.useRealTimers();
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  window.localStorage.removeItem("erp.fulfillment.view");
  window.history.replaceState({}, "", "/");
});

it("the board is the default, requests fall into its columns, the table is the second tab", async () => {
  serve([
    kit("34К.1", "КБ1", "Новая", [line("1"), line("2")], { deadline: "2026-12-05" }),
    kit("846К.1", "КБ1", "Новая", [bound("1"), line("2")], { deadline: "2026-12-09" }),
    kit("663К.2", "КБ1", "Недоукомплектован", [bound("1"), absent("2")], { deadline: "2026-12-20" }),
    kit("789К.1", "КБ1", "Укомплектован", [bound("1")], { handout_place: "Зона выдачи" }),
    kit("503К.7", "КБ1", "Готов к выдаче", [bound("1")], { handout_location: "5F1A" }),
  ]);
  render(<FulfillmentPage principal={principal} mode="all" />);

  expect(await screen.findByRole("tab", { name: "Доска", selected: true })).toBeInTheDocument();
  expect(within(column("Не начата")).getByRole("button", { name: /^Открыть 34К\.1( · |$)/ })).toBeInTheDocument();
  expect(within(column("Не начата")).getByText("Просрочено · 1")).toBeInTheDocument();
  expect(within(column("Не начата")).getByText("срок 05.12")).toHaveClass("late");
  expect(within(column("Набирается")).getByRole("button", { name: /^Открыть 846К\.1( · |$)/ })).toBeInTheDocument();
  expect(within(column("Ждёт поставки")).getByRole("button", { name: /^Открыть 663К\.2( · |$)/ })).toBeInTheDocument();
  expect(within(column("Ждёт поставки")).getByText("Деталь 2")).toBeInTheDocument();
  expect(within(column("К выдаче")).getByRole("button", { name: /^Открыть 789К\.1( · |$)/ })).toBeInTheDocument();
  expect(within(column("К выдаче")).getByRole("button", { name: /^Открыть 503К\.7( · |$)/ })).toBeInTheDocument();

  fireEvent.click(screen.getByRole("tab", { name: "Таблица" }));
  expect(await screen.findByRole("group", { name: "Быстрый отбор" })).toBeInTheDocument();
  expect(window.localStorage.getItem("erp.fulfillment.view")).toBe("table");
});

it("a stored «tiles» opens the board, a stored «table» the table; the archive is a table without tabs", async () => {
  serve([kit("34К.1", "КБ1", "Новая", [line("1")])]);
  window.localStorage.setItem("erp.fulfillment.view", "table");
  const first = render(<FulfillmentPage principal={principal} mode="all" />);
  expect(await screen.findByRole("group", { name: "Быстрый отбор" })).toBeInTheDocument();
  first.unmount();
  window.localStorage.setItem("erp.fulfillment.view", "tiles");
  render(<FulfillmentPage principal={principal} mode="all" />);
  expect(await screen.findByRole("button", { name: /^Открыть 34К\.1( · |$)/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Архив" }));
  expect(screen.queryByRole("tab", { name: "Доска" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Открыть 34К\.1( · |$)/ })).not.toBeInTheDocument();
});

it("a card opens the project in a window with every active КБ and no «← К заявкам»; Esc closes it", async () => {
  serve([kit("728К.2", "КБ1", "Новая", [line("1")]), kit("728К.2", "КБ2", "Недоукомплектован", [bound("1")]), kit("999К.1", "КБ1", "Новая", [line("1")])]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click((await screen.findAllByRole("button", { name: /^Открыть 728К\.2( · |$)/ }))[0]);
  const dialog = await screen.findByRole("dialog", { name: "728К.2" });
  const tabs = within(dialog).getByRole("tablist", { name: "Заявки проекта" });
  expect(within(tabs).getByRole("tab", { name: "КБ1 · ждут 1 — нет" })).toBeInTheDocument();
  expect(within(tabs).getByRole("tab", { name: "КБ2 ✓ — набрано" })).toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: "← К заявкам" })).not.toBeInTheDocument();
  fireEvent.keyDown(dialog, { key: "Escape" });
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

it("a request without a project is its own card titled by its purpose (number small aside) and opens its request card", async () => {
  const manual = kit("", "", "Новая", [line("1")], { purpose: "Ремонт стенда" });
  serve([manual]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  const title = await screen.findByRole("button", { name: "Открыть Ремонт стенда" });
  expect(within(title.closest("article")!).getByTitle("Номер заявки")).toHaveTextContent(manual.number);
  fireEvent.click(title);
  const dialog = await screen.findByRole("dialog", { name: manual.number });
  expect(within(dialog).getByText(/Набрано 0 из 1 поз\./)).toBeInTheDocument();
  expect(within(dialog).queryByRole("tablist", { name: "Заявки проекта" })).not.toBeInTheDocument();
});

it("«Передать к выдаче: КБ…» (in «⋯» while another КБ is picked) confirms once and completes every finished КБ, one after another", async () => {
  const done1 = kit("663К.1", "КБ2", "Недоукомплектован", [bound("1")]);
  const done2 = kit("663К.1", "КБ8", "Недоукомплектован", [bound("1")]);
  const open = kit("663К.1", "КБ3", "Недоукомплектован", [bound("1"), line("2")]);
  serve([done1, done2, open]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  const card = (await screen.findByRole("button", { name: /^Открыть 663К\.1( · |$)/ })).closest("article") as HTMLElement;
  expect(within(card).getByText("КБ2, КБ8 набраны полностью")).toBeInTheDocument();
  expect(within(card).getByText("ждут ГРН 1")).toBeInTheDocument();
  // Одна кнопка следующего шага — «Продолжить набор…»; готовые КБ передаются к выдаче из «⋯».
  expect(within(card).getAllByRole("button", { name: /…$|^Передать/ }).map((button) => button.textContent)).toEqual(["Продолжить набор…"]);
  fireEvent.click(within(card).getByRole("button", { name: /Ещё действия/ }));
  fireEvent.click(await screen.findByRole("menuitem", { name: "Передать к выдаче: КБ2, КБ8" }));
  const asked = await screen.findByRole("dialog", { name: "Передать к выдаче: КБ2, КБ8?" });
  expect(posts).toEqual([]);
  fireEvent.click(within(asked).getByRole("button", { name: "Передать к выдаче" }));
  await waitFor(() => expect(posts.map((post) => post.path)).toEqual([`/api/issues/${done1.id}/complete`, `/api/issues/${done2.id}/complete`]));
  expect(posts.map((post) => post.body)).toEqual([{ version: done1.version }, { version: done2.version }]);
});

it("a viewer without the picking right gets no action buttons on the board, but can open the card", async () => {
  serve([kit("34К.1", "КБ1", "Новая", [line("1")]), kit("789К.1", "КБ1", "Укомплектован", [bound("1")])]);
  render(<FulfillmentPage principal={{ ...principal, permissions: { fulfillment: "view" } }} mode="all" />);
  expect(await screen.findByRole("button", { name: /^Открыть 34К\.1( · |$)/ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Набрать…" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Отправить на выдачу/ })).not.toBeInTheDocument();
});

it("handout columns; «Выдать в цех…» of a card with two ready КБ opens the issue window with both ticked", async () => {
  const picking = kit("663К.2", "КБ17", "Недоукомплектован", [bound("1"), line("2")], { deadline: "2026-12-08" });
  const ready = kit("789К.1", "КБ1", "Готов к выдаче", [bound("1")], { handout_location: "5F1A" });
  const sent = kit("789К.1", "КБ2", "Укомплектован", [bound("1")], { handout_place: "Зона выдачи" });
  const inShop = kit("713К.4", "КБ3", "КБ Выдана", [bound("1")], { at_issued: "2026-12-05T10:00:00+01:00", handouts: [
    { seq: 1, kind: "whole", pieces: null, issued_at: "2026-12-05T10:00:00+01:00", issued_by: "Кладовщик", receiver: { staff_id: "staff-1", name: "Иванов" } }] });
  const extra = kit("713К.4", "КБ2", "КБ Выдана", [bound("1")], { kind: "extra", at_issued: "2026-12-06T10:00:00+01:00" });
  const back = kit("115К.4", "КБ1", "КБ Возвращена", [bound("1")], { at_returned: "2026-12-06T10:00:00+01:00", return_location: "3B1" });
  const closed = kit("503К.6", "КБ1", "Готово", [bound("1")], { at_closed: "2026-12-01T10:00:00+01:00" });
  const old = kit("100К.1", "КБ1", "Готово", [bound("1")], { at_closed: "2026-10-01T10:00:00+02:00" });
  serve([picking, ready, sent, inShop, extra, back, closed, old]);
  render(<FulfillmentPage principal={principal} mode="all" />);

  expect(await within(await screen.findByRole("region", { name: "Набирается" })).findByRole("button", { name: /^Открыть 663К\.2( · |$)/ })).toBeInTheDocument();
  expect(within(column("К выдаче")).getByText("5F1A")).toBeInTheDocument();
  expect(within(column("К выдаче")).getByText("Зона выдачи · не отправлен")).toBeInTheDocument();
  // «В цехе» и «Возвращено» на доске нет: старые «КБ Выдана» / «КБ Возвращена» лежат в «Закрыто».
  expect(screen.queryByRole("region", { name: "В цехе" })).not.toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Возвращено" })).not.toBeInTheDocument();
  expect(within(column("Закрыто")).getByRole("button", { name: "Открыть 713К.4 · КБ3" })).toBeInTheDocument();
  // Кому выдано — своей строкой, дата — ниже (на 1024 «05.12 · И…» не читалось).
  const closedCard = within(column("Закрыто")).getByRole("button", { name: "Открыть 713К.4 · КБ3" });
  expect(within(closedCard).getByText("Иванов")).toHaveClass("is-who");
  expect(within(closedCard).getByText("05.12")).toBeInTheDocument();
  expect(within(column("Закрыто")).getByRole("button", { name: "Открыть 713К.4 · КБ2 · довыдача" })).toBeInTheDocument();
  expect(within(column("Закрыто")).getByRole("button", { name: /^Открыть 115К\.4( · |$)/ })).toBeInTheDocument();
  expect(within(column("Закрыто")).getByRole("button", { name: /^Открыть 503К\.6( · |$)/ })).toBeInTheDocument();
  expect(within(column("Закрыто")).queryByRole("button", { name: /^Открыть 100К\.1( · |$)/ })).not.toBeInTheDocument();

  fireEvent.click(within(column("К выдаче")).getByRole("button", { name: "Выдать в цех…" }));
  // Одно окно выдачи сразу поверх доски, обе КБ отмечены.
  const chooser = await screen.findByRole("dialog", { name: "Выдать в цех · 789К.1" });
  expect(screen.getAllByRole("dialog")).toEqual([chooser]);
  expect(within(chooser).getByLabelText("Выдать КБ1")).toBeChecked();
  expect(within(chooser).getByLabelText("Выдать КБ2")).toBeChecked();
  fireEvent.click(within(chooser).getByRole("button", { name: "Закрыть" }));

  // «Выдать набранное…» of a single kit opens the same window.
  fireEvent.click(within(column("Набирается")).getByRole("button", { name: /Ещё действия/ }));
  fireEvent.click(await screen.findByRole("menuitem", { name: "Выдать набранное…" }));
  expect(await screen.findByRole("dialog", { name: "Выдать в цех · 663К.2 · КБ17" })).toHaveTextContent("набранное: 1 поз.");
});

it("«Выдать набранное…» of a card with several КБ ticks none: one press never closes them all", async () => {
  const lines = [bound("1"), line("2")];
  serve([kit("663К.2", "КБ1", "Недоукомплектован", lines), kit("663К.2", "КБ2", "Недоукомплектован", lines)]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  await within(await screen.findByRole("region", { name: "Набирается" })).findByRole("button", { name: /^Открыть 663К\.2/ });
  fireEvent.click(within(column("Набирается")).getByRole("button", { name: /Ещё действия/ }));
  fireEvent.click(await screen.findByRole("menuitem", { name: "Выдать набранное…" }));
  const dialog = await screen.findByRole("dialog", { name: "Выдать в цех · 663К.2" });
  expect(within(dialog).getAllByRole("checkbox").map((box) => (box as HTMLInputElement).checked)).toEqual([false, false]);
  expect(within(dialog).getByRole("button", { name: "Выдать" })).toBeDisabled();
  expect(within(dialog).queryByRole("table", { name: "В довыдачу" })).not.toBeInTheDocument();
  fireEvent.click(within(dialog).getByLabelText("Выдать КБ2"));
  expect(within(dialog).getByRole("button", { name: "Выдать: КБ2 — набранное" })).toBeInTheDocument();
});

it("legacy «КБ Выдана» sits in «Закрыто»: «Комплект вернулся…» is in «⋯»; the archive link is at the bottom", async () => {
  const inShop = kit("713К.4", "КБ3", "КБ Выдана", [bound("1")], { at_issued: "2026-12-05T10:00:00+01:00" });
  const other = kit("713К.4", "КБ4", "КБ Выдана", [bound("1")], { at_issued: "2026-12-05T10:00:00+01:00" });
  serve([inShop, other]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  await screen.findByRole("button", { name: /^Открыть 713К\.4( · |$)/ });
  expect(screen.queryByRole("button", { name: "Комплект вернулся…" })).not.toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "Вернуть на склад…" })).not.toBeInTheDocument();
  fireEvent.click(within(column("Закрыто")).getByRole("button", { name: /Ещё действия/ }));
  expect(screen.queryByRole("menuitem", { name: "Вернуть на склад…" })).not.toBeInTheDocument();
  fireEvent.click(await screen.findByRole("menuitem", { name: "Комплект вернулся…" }));
  const dialog = await screen.findByRole("dialog", { name: /Комплект вернулся/ });
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть" }));
  fireEvent.click(screen.getByRole("button", { name: "Старше 30 дней — в архиве" }));
  expect(await screen.findByRole("button", { name: "Активные" })).toBeInTheDocument();
});

it("search narrows the cards and «Просрочено» keeps overdue ones; «Сбросить» clears both", async () => {
  serve([
    kit("34К.1", "КБ1", "Новая", [line("1")], { deadline: "2026-12-01", requester: "Иванов" }),
    kit("846К.1", "КБ1", "Новая", [line("1")], { deadline: "2026-12-20", requester: "Петров" }),
    kit("789К.1", "КБ1", "Укомплектован", [bound("1")], { requester: "Сидоров" }),
  ]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  expect(await screen.findByRole("button", { name: /^Открыть 846К\.1( · |$)/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Просрочено 1" }));
  expect(screen.queryByRole("button", { name: /^Открыть 846К\.1( · |$)/ })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Открыть 34К\.1( · |$)/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Сбросить" }));
  fireEvent.change(screen.getByLabelText("Поиск по доске или скан ГРН"), { target: { value: "петров" } });
  expect(screen.queryByRole("button", { name: /^Открыть 34К\.1( · |$)/ })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Открыть 846К\.1( · |$)/ })).toBeInTheDocument();
  // Стадия, где заявки есть, а отбор их скрыл, — «ничего не найдено»; пустая и без отбора — узкая полоса, поиск её не трогает.
  expect(within(column("К выдаче")).getByText("Ничего не найдено.")).toBeInTheDocument();
  expect(within(column("Набирается")).getByRole("button", { name: "Набирается 0" })).toHaveAttribute("aria-expanded", "false");
});

it("a column shows the first 20 cards and «ещё N · показать» for the rest; 300 requests render", async () => {
  serve(Array.from({ length: 300 }, (_, index) => kit(`П${index}`, "КБ1", "Новая", [line("1")], { deadline: "2026-12-20" })));
  render(<FulfillmentPage principal={principal} mode="all" />);
  await screen.findByRole("button", { name: /^Открыть П0( · |$)/ });
  expect(within(column("Не начата")).getAllByRole("button", { name: /^Открыть П/ })).toHaveLength(20);
  fireEvent.click(within(column("Не начата")).getByRole("button", { name: "ещё 280 · показать" }));
  expect(within(column("Не начата")).getAllByRole("button", { name: /^Открыть П/ })).toHaveLength(40);
});

it("«К выдаче»: a partly issued КБ with pieces lists each handout with its receiver, a portion with its pieces", async () => {
  serve([kit("846К.1", "КБ3", "Выдана частично", [bound("1")], { kb_quantity: 60, pieces_issued: 24, pieces_covered: 60, pieces_left: 36, handouts: [
    { seq: 1, kind: "portion", pieces: 4, issued_at: "2026-12-05T10:00:00+01:00", issued_by: "Кладовщик", receiver: { staff_id: "staff-1", name: "Иванов" } },
    { seq: 2, kind: "portion", pieces: 20, issued_at: "2026-12-06T10:00:00+01:00", issued_by: "Кладовщик", receiver: { staff_id: null, name: "Петров" } }] })]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  const shop = await screen.findByRole("region", { name: "К выдаче" });
  expect(await within(shop).findByText("выдана 05.12 · 4 шт · Иванов")).toBeInTheDocument();
  expect(within(shop).getByText("выдана 06.12 · 20 шт · Петров")).toBeInTheDocument();
});

it("one card — one next-step button; «Выдать в цех…» of a single ready КБ opens the issue window at once (обход 09.12, J4)", async () => {
  const ready = kit("614К.1", "КБ2", "Готов к выдаче", [bound("1")], { handout_location: "Полка выдачи 2" });
  serve([ready, kit("621К.2", "КБ1", "Новая", [line("1")])]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  const card = (await screen.findByRole("button", { name: "Открыть 614К.1 · КБ2" })).closest("article") as HTMLElement;
  expect(within(card).getByTitle("Номер заявки")).toHaveTextContent(ready.number);
  expect(within(card).getAllByRole("button").map((button) => button.textContent)).toEqual(["614К.1 · КБ2", "⋯", "Выдать в цех…"]);
  expect(within(column("Не начата")).getAllByRole("button", { name: "Набрать…" })).toHaveLength(1);
  fireEvent.click(within(card).getByRole("button", { name: "Выдать в цех…" }));
  const dialog = await screen.findByRole("dialog", { name: "Выдать в цех · 614К.1 · КБ2" });
  expect(within(dialog).getByRole("table", { name: "Спишется со склада" })).toHaveTextContent("FRX.26.0000001");
  expect(within(dialog).getAllByRole("button").map((button) => button.textContent).slice(-2)).toEqual(["Отмена", "Выдать комплект"]);
});

it("one field searches the board and takes a ГРН scan in any layout: the lot goes where it is needed and that project opens", async () => {
  const picking = kit("713К.4", "КБ1", "Новая", [line("1")]);
  const spy = serve([picking, kit("621К.2", "КБ1", "Новая", [line("1")])]);
  spy.mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (init?.method === "POST" && path === "/api/issues/scan-grn") {
      const body = JSON.parse(String(init.body));
      posts.push({ path, body });
      // Сервер — судья: «621К» не этикетка ГРН (поле остаётся поиском); «ЗЗЬю26ю000013» — PPM.26.000013 в русской раскладке.
      if (!/26ю|\.26\./.test(body.code)) return new Response(JSON.stringify({ detail: `«${body.code}» — не этикетка ГРН: отсканируй ГРН партии или подбери позицию вручную` }), { status: 422, headers: { "Content-Type": "application/json" } });
      return json({ project: "713К.4", message: "PPM.26.000013: Деталь 1 → КБ1 4 шт", lot_id: "lot-1", grn: "PPM.26.000013", package: "", article: "A-1", kb: "КБ1",
        request_id: picking.id, line_id: "1", reserved: "4", remaining: "0", waiting_kb: null, waiting_kb_need: null, unit: "шт", bindings: [], versions: {}, scan_id: "s-1" });
    }
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [picking, kit("621К.2", "КБ1", "Новая", [line("1")])], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path.startsWith("/api/issues/found") || path.endsWith("/found")) return json({ projects: {}, project: "713К.4", positions: [], counts: {} });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<FulfillmentPage principal={principal} mode="all" />);
  const field = await screen.findByRole("searchbox", { name: "Поиск по доске или скан ГРН" });
  // Слова — фильтр, на сервер ничего не уходит.
  fireEvent.change(field, { target: { value: "проект 621" } });
  fireEvent.submit(field.closest("form")!);
  expect(posts).toEqual([]);
  // Код без пробелов с цифрой — на сервер; «не этикетка ГРН» — остаётся поиском, без ошибки.
  fireEvent.change(field, { target: { value: "621К" } });
  fireEvent.submit(field.closest("form")!);
  await waitFor(() => expect(field).toHaveValue("621К"));
  expect(posts.map((post) => post.body)).toEqual([{ code: "621К" }]);
  expect(screen.queryByRole("button", { name: /^Открыть 713К\.4/ })).not.toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  // Сканер в русской раскладке: резерв там, где ждут, и окно этого проекта с ответом.
  fireEvent.change(field, { target: { value: "ЗЗЬю26ю000013" } });
  fireEvent.submit(field.closest("form")!);
  await waitFor(() => expect(posts.map((post) => post.body)).toEqual([{ code: "621К" }, { code: "ЗЗЬю26ю000013" }]));
  const dialog = await screen.findByRole("dialog", { name: "713К.4" });
  expect(await within(dialog).findByText("PPM.26.000013: Деталь 1 → КБ1 4 шт")).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "отменить" })).toBeInTheDocument();
});

// ---- обход 26.12.2026 (полоса F27) -----------------------------------------------------------------------------------------

const cardOf = async (name: string | RegExp) => (await screen.findByRole("button", { name })).closest("article") as HTMLElement;

it("work due in two days stands above «Позже» though the shop set no date; without both it says «Дата цеха не задана» (KIT-20)", async () => {
  const start = (day: string) => ({ workshop_start: { planned_start: `${day}T08:00:00+01:00`, task_id: "t", task_number: "ПЗ-1" } });
  serve([kit("1К.1", "КБ1", "Новая", [line("1")], { deadline: "2026-12-07" }), kit("2К.1", "КБ1", "Новая", [line("1")], { deadline: "2026-12-09" }),
    kit("3К.1", "КБ1", "Новая", [line("1")], { deadline: "2026-12-17" }), kit("4К.1", "КБ1", "Новая", [line("1")], { deadline: "2026-12-30", ...start("2026-12-20") })]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  await screen.findByRole("button", { name: /^Открыть 1К\.1/ });
  const heads = within(column("Не начата")).getAllByRole("button").filter((button) => button.hasAttribute("aria-expanded") && button.classList.contains("board-group-head"));
  expect(heads.map((button) => button.textContent)).toEqual(["▾Срок в ближайшие 2 дня · 2 · 2 КБ", "▾Позже · 1 · 1 КБ", "▾Дата цеха не задана · 1 · 1 КБ"]);
  expect(heads[0]).toHaveClass("is-soon");
});

it("an empty stage is a strip that opens to its rule and folds back; «Ждёт поставки» with work is a column; a board without work keeps its columns", async () => {
  serve([kit("1К.1", "КБ1", "Новая", [line("1")])]);
  const first = render(<FulfillmentPage principal={principal} mode="all" />);
  await screen.findByRole("button", { name: /^Открыть 1К\.1/ });
  fireEvent.click(within(column("Ждёт поставки")).getByRole("button", { name: "Ждёт поставки 0" }));
  expect(within(column("Ждёт поставки")).getByText(/Всё, что набирается, есть на складе\./)).toBeInTheDocument();
  fireEvent.click(within(column("Ждёт поставки")).getByRole("button", { name: "Свернуть" }));
  expect(within(column("Ждёт поставки")).getByRole("button", { name: "Ждёт поставки 0" })).toBeInTheDocument();
  first.unmount();
  serve([kit("1К.1", "КБ1", "Недоукомплектован", [absent("1")])]);
  const second = render(<FulfillmentPage principal={principal} mode="all" />);
  expect(await within(await screen.findByRole("region", { name: "Ждёт поставки" })).findByRole("button", { name: /^Открыть 1К\.1/ })).toBeInTheDocument();
  expect(within(column("Ждёт поставки")).getByText("всё оставшееся отмечено «нет на складе»")).toBeInTheDocument();
  second.unmount();
  serve([]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  expect(await screen.findByText("Новых заявок, где ничего не набрано, нет.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Ждёт поставки 0" })).not.toBeInTheDocument();
});

it("the card of one request does not repeat its name or number; the card of several КБ names the ready ones (M-3)", async () => {
  const manual = kit("", "", "Недоукомплектован", [bound("1")], { purpose: "Стенд 5" });
  const partly = kit("", "", "Недоукомплектован", [bound("1"), line("2")], { purpose: "Стенд 6" });
  const picked = kit("", "", "Укомплектован", [bound("1")], { purpose: "Стенд 7" });
  serve([manual, partly, picked, kit("663К.1", "КБ2", "Недоукомплектован", [bound("1")]), kit("663К.1", "КБ8", "Недоукомплектован", [bound("1")])]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  const card = await cardOf("Открыть Стенд 5");
  expect(within(card).getByRole("button", { name: "Передать к выдаче" })).toBeInTheDocument();
  expect(within(card).getByText("набрано полностью")).toBeInTheDocument();
  for (const [name, request] of [["Открыть Стенд 5", manual], ["Открыть Стенд 6", partly], ["Открыть Стенд 7", picked]] as const) expect(within(await cardOf(name)).getAllByText(new RegExp(request.number))).toHaveLength(1);
  expect(within(await cardOf(/^Открыть 663К\.1/)).getByRole("button", { name: "Передать к выдаче: КБ2, КБ8" })).toBeInTheDocument();
});

it("the card counts positions, not lines: a position from two lots is one, the lots are named beside (KIT-16)", async () => {
  const second = { ...lot, id: "lot-2", grn: "FRX.26.0000002" };
  serve([kit("1К.1", "КБ1", "Укомплектован", [bound("1"), line("1b", { article: "A-1", name: "Деталь 1", reserved: "4", lot: second }), line("2", { reserved: "4", lot: { ...lot, id: "lot-3" } })]),
    kit("2К.1", "КБ1", "Укомплектован", [line("1", { off_book: true }), line("1b", { article: "A-1", name: "Деталь 1", off_book: true })])]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  expect(await cardOf(/^Открыть 1К\.1/)).toHaveTextContent(/2\s*позиции, 3\s*партии/);
  expect(await cardOf(/^Открыть 2К\.1/)).toHaveTextContent(/1\s*позиция/);
  expect(await cardOf(/^Открыть 2К\.1/)).not.toHaveTextContent(/парти/);
});

it("«проект отменён» marks the card and refuses nothing; an answer without the field (old server) marks nothing (PRJ-07)", async () => {
  serve([kit("1К.1", "КБ1", "Новая", [line("1")], { project_cancelled: true } as Partial<FulfillmentRequest>), kit("2К.1", "КБ1", "Новая", [line("1")], { project_cancelled: false } as Partial<FulfillmentRequest>), kit("3К.1", "КБ1", "Новая", [line("1")])]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  const card = await cardOf(/^Открыть 1К\.1/);
  expect(within(card).getByText("проект отменён")).toBeInTheDocument();
  expect(within(card).getByRole("button", { name: "Набрать…" })).toBeEnabled();
  expect(screen.getAllByText("проект отменён")).toHaveLength(1);
});

it("phone: one stage at a time under tabs; a search that empties the chosen stage shows the one with the find; the filters are behind «Отбор»", async () => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.startsWith("(max-width"), media: query, addEventListener: () => {}, removeEventListener: () => {} }));
  serve([kit("1К.1", "КБ1", "Недоукомплектован", [bound("1"), line("2")]), kit("2К.1", "КБ1", "Укомплектован", [bound("1")]), kit("3К.1", "КБ1", "Готово", [bound("1")], { at_closed: "2026-12-05T10:00:00+01:00" })]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  const tabs = await screen.findByRole("tablist", { name: "Стадия" });
  expect(within(tabs).getAllByRole("tab").map((tab) => tab.textContent)).toEqual(["Не начата 0", "Набирается 1", "Ждёт поставки 0", "К выдаче 1", "Закрыто 1"]);
  // Открывается первая стадия, где есть работа.
  expect(screen.getAllByRole("region").map((region) => region.getAttribute("aria-label"))).toEqual(["Набирается"]);
  fireEvent.click(within(tabs).getByRole("tab", { name: "Ждёт поставки 0" }));
  await waitFor(() => expect(column("Ждёт поставки")).toHaveTextContent("Всё, что набирается, есть на складе."));
  fireEvent.click(within(tabs).getByRole("tab", { name: "К выдаче 1" }));
  expect(within(column("К выдаче")).getByRole("button", { name: /^Открыть 2К\.1/ })).toBeInTheDocument();
  fireEvent.change(screen.getByRole("searchbox", { name: "Поиск по доске или скан ГРН" }), { target: { value: "1К.1" } });
  expect(within(column("Набирается")).getByRole("button", { name: /^Открыть 1К\.1/ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Просрочено/ })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Отбор" }));
  fireEvent.click(screen.getByRole("button", { name: "Выдано частично 0" }));
  expect(screen.getByRole("button", { name: "Отбор · 1" })).toHaveAttribute("aria-expanded", "true");
  fireEvent.click(screen.getByRole("button", { name: "Сбросить" }));
  expect(within(column("К выдаче")).getByRole("button", { name: /^Открыть 2К\.1/ })).toBeInTheDocument();
});

/* Сканер по 5 мс туда, где фокус после щелчка мышью; ответ — какие нажатия экран себе забрал. */
let clock = 50_000;
function scan(code: string) {
  clock += 5000;
  return [...code, "Enter"].map((key) => {
    clock += 5;
    const at = (document.activeElement ?? document.body) as HTMLElement;
    const event = createEvent.keyDown(at, { key });
    Object.defineProperty(event, "timeStamp", { value: clock });
    const goes = fireEvent(at, event);
    if (goes && key === "Enter" && at instanceof HTMLButtonElement) fireEvent.click(at);
    return !goes;
  });
}
const scans = () => posts.filter((post) => post.path === "/api/issues/scan-grn").map((post) => (post.body as { code: string }).code);

it("a scan after a click on a chip, a group head, in the open «⋯» and on the customer list goes to the reserve and changes nothing else", async () => {
  serve([kit("1К.1", "КБ1", "Новая", [line("1")], { customer: "ООО Пример" })]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  await screen.findByRole("button", { name: /^Открыть 1К\.1/ });
  const chip = screen.getByRole("button", { name: "Просрочено 0" });
  chip.focus();
  scan("PPM.26.000001");
  await waitFor(() => expect(scans()).toEqual(["PPM.26.000001"]));
  expect(chip).toHaveAttribute("aria-pressed", "false");
  // Открытое меню карточки: пункт не нажат, меню закрылось, код ушёл в поле доски.
  fireEvent.click(await screen.findByRole("button", { name: /Ещё действия/ }));
  await waitFor(() => expect(document.activeElement).toHaveAttribute("role", "menuitem"));
  scan("PPM.26.000002");
  await waitFor(() => expect(scans()).toEqual(["PPM.26.000001", "PPM.26.000002"]));
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  await new Promise((resolve) => setTimeout(resolve, SCAN_TAIL_MS + 10));
  // Список заказчиков под фокусом: буквы до него не доходят (поиск по букве сменил бы заказчика), стрелка — доходит.
  const customer = screen.getByRole("combobox", { name: "Заказчик" });
  customer.focus();
  expect(scan("PPM.26.000003").every(Boolean)).toBe(true);
  await waitFor(() => expect(scans()).toEqual(["PPM.26.000001", "PPM.26.000002", "PPM.26.000003"]));
  expect(customer).toHaveValue("");
  expect(fireEvent.keyDown(customer, { key: "ArrowDown" })).toBe(true);
});

it("a menu scan never leaves an open window for the board's field under it", async () => {
  serve([kit("1К.1", "КБ1", "Новая", [line("1")])]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  await screen.findByRole("button", { name: /^Открыть 1К\.1/ });
  const menu = screen.getByRole("button", { name: /Ещё действия/ });
  render(<div data-page-window="" />);
  fireEvent.click(menu);
  await waitFor(() => expect(document.activeElement).toHaveAttribute("role", "menuitem"));
  scan("PPM.26.000004");
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(scans()).toEqual([]);
  expect(screen.getByRole("searchbox", { name: "Поиск по доске или скан ГРН" })).toHaveValue("");
});

it("without the picking right a scan beside the search finds the lot's request, in the Russian layout too; nothing is sent", async () => {
  serve([kit("1К.1", "КБ1", "Укомплектован", [line("1", { reserved: "4", lot: { ...lot, grn: "PPM.26.000013" } })]), kit("2К.1", "КБ1", "Укомплектован", [bound("1")])]);
  render(<FulfillmentPage principal={{ ...principal, permissions: { fulfillment: "view", handout: "edit" } }} mode="all" />);
  await screen.findByRole("button", { name: /^Открыть 1К\.1/ });
  (document.activeElement as HTMLElement).blur();
  scan("ЗЗЬю26ю000013");
  await waitFor(() => expect(screen.getByRole("searchbox", { name: "Поиск по доске" })).toHaveValue("PPM.26.000013"));
  expect(screen.getByRole("button", { name: /^Открыть 1К\.1/ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Открыть 2К\.1/ })).not.toBeInTheDocument();
  expect(posts).toEqual([]);
});

it("without the picking right a scan in the Russian layout from the open «⋯» finds the lot too; words typed by hand stay as typed", async () => {
  serve([kit("1К.1", "КБ1", "Укомплектован", [line("1", { reserved: "4", lot: { ...lot, grn: "PPM.26.000013" } })]), kit("2К.1", "КБ1", "Укомплектован", [bound("1")])]);
  render(<FulfillmentPage principal={{ ...principal, permissions: { fulfillment: "view", handout: "edit" } }} mode="all" />);
  await screen.findByRole("button", { name: /^Открыть 1К\.1/ });
  const field = screen.getByRole("searchbox", { name: "Поиск по доске" });
  for (const typed of ["2К.1", "нет такой"]) {
    fireEvent.change(field, { target: { value: typed } });
    fireEvent.submit((field as HTMLInputElement).form!);
    expect(field).toHaveValue(typed);
  }
  fireEvent.click(screen.getByRole("button", { name: "Сбросить" }));
  fireEvent.click(screen.getAllByRole("button", { name: /Ещё действия/ })[0]);
  await waitFor(() => expect(document.activeElement).toHaveAttribute("role", "menuitem"));
  scan("ЗЗЬю26ю000013");
  await waitFor(() => expect(field).toHaveValue("PPM.26.000013"));
  expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Открыть 1К\.1/ })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Открыть 2К\.1/ })).not.toBeInTheDocument();
  expect(posts).toEqual([]);
});
