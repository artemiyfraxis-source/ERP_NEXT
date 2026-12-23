import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { FulfillmentPage } from "./FulfillmentPage";
import { buildBoard, COLUMNS } from "./fulfillmentBoardModel";
import { positionStats } from "./fulfillmentShared";
import type { FulfillmentLine, FulfillmentRequest, Principal } from "./api";
import { STAFF_PATH, staffResponse } from "./fulfillmentTestStaff";

/* «Комплектация и выдача»: одна доска из двух экранов (владелец 08.12.2026). «Сегодня» — 8.12.2026. */

const principal = (permissions: Principal["permissions"]): Principal => ({
  user: { id: "10000000-0000-0000-0000-000000000001", email: "k@example.test", name: "Кладовщик", department: "Склад" },
  roles: ["foreman"], access_level: "foreman", permissions,
});
const lot = { id: "lot-1", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "", storage_location: "1F4" };
const line = (id: string, extra: Partial<FulfillmentLine> = {}): FulfillmentLine => ({
  id, requirement_id: id, article: `A-${id}`, name: `Деталь ${id}`, unit: "шт", requirement: "4", reserved: "0", issued: "0",
  returned_good: "0", defective_returned: "0", defective_missing: "0", consumed: "0", lot: null, ...extra,
});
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
const posts: Array<{ path: string; body: unknown }> = [];
function serve(requests: FulfillmentRequest[]) {
  posts.length = 0;
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (init?.method === "POST") {
      posts.push({ path, body: JSON.parse(String(init.body)) });
      return json({ request: requests[0], message: "ok", requests: [] });
    }
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests, next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path.includes("/candidates")) return json({ positions: [] });
    if (path.startsWith("/api/issues/found?")) return json({ projects: {} });
    throw new Error(`Unexpected request: ${path}`);
  });
}
const column = (title: string) => screen.getByRole("region", { name: title });
/** Пункт меню «⋯» карточки в колонке «Закрыто». */
const closedMenu = async (name: string) => {
  fireEvent.click(await within(await screen.findByRole("region", { name: "Закрыто" })).findByRole("button", { name: /Ещё действия/ }));
  fireEvent.click(await screen.findByRole("menuitem", { name }));
};

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-08T12:00:00+01:00"));
  window.localStorage.removeItem("erp.fulfillment.view");
});
afterEach(() => { vi.useRealTimers(); cleanup(); vi.restoreAllMocks(); window.localStorage.removeItem("erp.fulfillment.view"); window.history.replaceState({}, "", "/"); });

const NOW = new Date("2026-12-08T12:00:00+01:00");

it("merged board: five columns; «Выдана частично» is in «К выдаче», legacy issued and returned kits in «Закрыто»", () => {
  expect(COLUMNS.map((info) => info.title)).toEqual(["Не начата", "Набирается", "Ждёт поставки", "К выдаче", "Закрыто"]);
  const bound = (id: string) => line(id, { reserved: "4", lot });
  const board = buildBoard([
    kit("P1", "КБ1", "Новая", [line("1")]), kit("P2", "КБ1", "Недоукомплектован", [bound("2"), line("3")]),
    kit("P3", "КБ1", "Укомплектован", [bound("4")]), kit("P4", "КБ1", "Готов к выдаче", [bound("5")]),
    kit("P5", "КБ1", "КБ Выдана", [bound("6")]), kit("P6", "КБ1", "Выдана частично", [bound("7")], { kb_quantity: 60, pieces_issued: 20, pieces_covered: 40 }),
    kit("P7", "КБ1", "КБ Возвращена", [bound("8")]),
  ], NOW);
  expect(Object.fromEntries(Object.entries(board).map(([id, cards]) => [id, cards.map((card) => card.project)]))).toMatchObject({
    notStarted: ["P1"], picking: ["P2"], toIssue: ["P3", "P4", "P6"], closed: ["P5", "P7"],
  });
});

it("positions are counted by article + name + unit: a lot split is one position", () => {
  const split = [line("1", { article: "X", name: "N", reserved: "2", lot }), line("2", { article: "X", name: "N", reserved: "2", lot })];
  expect(positionStats([...split, line("3")])).toEqual({ total: 2, done: 0, absent: 0, waiting: 2 });
  expect(positionStats(split.map((item) => ({ ...item, requirement: "2" })))).toMatchObject({ total: 1, done: 1 });
});

it("a viewer of picking only sees the hint instead of silently missing buttons", async () => {
  serve([kit("P1", "КБ1", "Новая", [line("1")]), kit("P3", "КБ1", "Укомплектован", [line("4", { reserved: "4", lot })])]);
  render(<FulfillmentPage principal={principal({ fulfillment: "view", handout: "view" })} mode="all" />);
  await screen.findByRole("region", { name: "К выдаче" });
  expect(screen.getByText("только просмотр")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /^Выдать/ })).not.toBeInTheDocument();
});

it("a partly issued КБ in «К выдаче»: «выдано X из Q», primary «Выдать ещё…», visible «Закрыть остаток…»; the extra shows amber and links both ways", async () => {
  const bound = (id: string) => line(id, { reserved: "4", lot });
  const main = kit("801К.1", "КБ2", "Выдана частично", [bound("1")], { kb_quantity: 30, pieces_issued: 20, pieces_covered: 30, deadline: "2026-12-10", handouts: [] });
  const done = kit("801К.1", "КБ3", "КБ Выдана", [bound("2")], { kb_quantity: 30, pieces_issued: 30, pieces_covered: 30 });
  const extra = kit("801К.1", "КБ2", "Новая", [line("3"), line("4")], { kind: "extra", purpose: "801К.1 · КБ2 · Довыдача: брак при опрессовке" });
  serve([main, done, extra]);
  render(<FulfillmentPage principal={principal({ fulfillment: "edit", handout: "edit" })} mode="all" />);
  const shop = await screen.findByRole("region", { name: "К выдаче" });
  expect(within(shop).getByText("20", { selector: "b" })).toBeInTheDocument();
  expect(within(shop).getByRole("button", { name: "Выдать ещё…" })).toBeInTheDocument();
  // Одна кнопка следующего шага — «Выдать ещё…»; «Закрыть остаток…» — в «⋯» карточки (обход 09.12).
  expect(within(shop).queryByRole("button", { name: "Закрыть остаток…" })).not.toBeInTheDocument();
  fireEvent.click(within(within(shop).getByRole("button", { name: "Выдать ещё…" }).closest("article")!).getByRole("button", { name: /Ещё действия/ }));
  expect(await screen.findByRole("menuitem", { name: "Закрыть остаток…" })).toBeInTheDocument();
  fireEvent.keyDown(document.activeElement!, { key: "Escape" });
  expect(within(shop).queryByRole("button", { name: "Выдать набранное…" })).not.toBeInTheDocument();
  // КБ2 has an open extra: amber «довыдача: 2 поз.» instead of a full green bar.
  expect(within(shop).getByText("довыдача: 2 поз.")).toBeInTheDocument();
  // The extra is its own card with the title «проект · КБ · довыдача» and the reason.
  const card = (await screen.findByRole("button", { name: "Открыть 801К.1 · КБ2 · довыдача" })).closest("article") as HTMLElement;
  expect(within(card).getByText("брак при опрессовке")).toBeInTheDocument();
  expect(within(card).getByRole("button", { name: "801К.1 · КБ2 ↗" })).toBeInTheDocument();
  expect(within(card).getByText(/\(в «К выдаче»\)/)).toBeInTheDocument();
});

it("the return window: empty inputs, «Израсходовано в цехе» computed, summary before «Провести»; the post is the same two requests", async () => {
  const shipped = kit("35К.М.35", "КБ1", "КБ Выдана", [line("1", { article: "R", name: "Розетка", reserved: "4", issued: "10", lot }), line("2", { article: "C", name: "Кабель", unit: "м", reserved: "6", issued: "6", lot })]);
  serve([shipped]);
  render(<FulfillmentPage principal={principal({ fulfillment: "edit", handout: "edit" })} mode="all" />);
  await closedMenu("Комплект вернулся…");
  const dialog = await screen.findByRole("dialog", { name: /Комплект вернулся/ });
  expect(within(dialog).getByLabelText("Годное Кабель")).toHaveValue(null);
  fireEvent.change(within(dialog).getByLabelText("Годное Кабель"), { target: { value: "0.5" } });
  fireEvent.change(within(dialog).getByLabelText("Место возврата"), { target: { value: "Р-1" } });
  const summary = within(dialog).getByRole("group", { name: "Проверьте перед проведением" });
  expect(summary).toHaveTextContent("Списать в производство: 2 поз.");
  expect(summary).toHaveTextContent("Вернуть на склад: 1 поз.");
  fireEvent.click(within(dialog).getByRole("button", { name: "Провести: списать 2 поз., вернуть 1" }));
  await waitFor(() => expect(posts.map((post) => post.path.split("/").pop())).toEqual(["returned", "complete-return"]));
  expect(posts[0].body).toMatchObject({ return_location: "Р-1" });
  expect((posts[1].body as { lines: Array<{ returned_good: string }> }).lines.map((item) => item.returned_good)).toEqual(["0", "0.5"]);
  // Партии уже в ячейке 1F4: разбор не двигает их на место возврата (перемещение двигает всю партию, а не выданную часть).
  expect((posts[1].body as { lines: Array<{ storage_location: string | null }> }).lines.map((item) => item.storage_location)).toEqual([null, null]);
});

it("the return window: the place goes only to a line with good back into a lot without a cell; an empty form says «всё израсходовано»", async () => {
  const homeless = { ...lot, id: "lot-2", storage_location: "" };
  const shipped = kit("35К.М.35", "КБ1", "КБ Возвращена", [line("1", { article: "R", name: "Розетка", reserved: "0", issued: "10", lot: homeless }), line("2", { article: "C", name: "Кабель", unit: "м", reserved: "0", issued: "6", lot: homeless })], { return_location: "Р-1" });
  serve([shipped]);
  render(<FulfillmentPage principal={principal({ fulfillment: "edit", handout: "edit" })} mode="all" />);
  await closedMenu("Разнести…");
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByRole("button", { name: "Провести: всё израсходовано (2 поз.)" })).toBeEnabled();
  expect(within(dialog).getByLabelText("Место возврата")).toHaveAttribute("maxLength", "16");
  fireEvent.change(within(dialog).getByLabelText("Годное Розетка"), { target: { value: "3" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Провести: списать 2 поз., вернуть 1" }));
  await waitFor(() => expect(posts.map((post) => post.path.split("/").pop())).toEqual(["complete-return"]));
  expect((posts[0].body as { lines: Array<{ storage_location: string | null }> }).lines.map((item) => item.storage_location)).toEqual(["Р-1", null]);
});

it("the return window: «Принять, разобрать позже» only marks the kit returned with the place — no write-off yet", async () => {
  const shipped = kit("35К.М.35", "КБ1", "КБ Выдана", [line("1", { article: "R", name: "Розетка", reserved: "0", issued: "10", lot })]);
  serve([shipped]);
  render(<FulfillmentPage principal={principal({ fulfillment: "edit", handout: "edit" })} mode="all" />);
  await closedMenu("Комплект вернулся…");
  const dialog = await screen.findByRole("dialog", { name: /Комплект вернулся/ });
  const later = within(dialog).getByRole("button", { name: "Принять, разобрать позже" });
  expect(later).toBeDisabled();
  fireEvent.change(within(dialog).getByLabelText("Место возврата"), { target: { value: "Р-1" } });
  fireEvent.click(later);
  await waitFor(() => expect(posts.map((post) => post.path.split("/").pop())).toEqual(["returned"]));
  expect(posts[0].body).toMatchObject({ return_location: "Р-1" });
});

const issuedKit = (status: string, lines: FulfillmentLine[], extra: Partial<FulfillmentRequest> = {}) => kit("35К.М.35", "КБ1", status, lines, extra);
const rose = (extra: Partial<FulfillmentLine> = {}) => line("1", { article: "R", name: "Розетка", reserved: "10", issued: "10", lot, ...extra });

it("«Вернуть на склад…»: «Готово» and «Выдана частично» only; the post carries only what comes back now, capped by issued minus already returned", async () => {
  serve([issuedKit("Готово", [rose({ returned_good: "3", defective_returned: "1" })], { at_closed: "2026-12-08T10:00:00+01:00", at_issued: "2026-12-08T10:00:00+01:00" })]);
  render(<FulfillmentPage principal={principal({ fulfillment: "edit", handout: "edit" })} mode="all" />);
  await closedMenu("Вернуть на склад…");
  const dialog = await screen.findByRole("dialog", { name: /Вернуть на склад/ });
  expect(within(dialog).queryByText(/Израсходовано|Списать в производство|разобрать позже/)).not.toBeInTheDocument();
  expect(within(dialog).getByText("4 шт")).toBeInTheDocument(); // «Уже вернули»: 3 good + 1 defect
  const good = within(dialog).getByLabelText("Вернуть годное Розетка");
  const submit = within(dialog).getByRole("button", { name: "Вернуть на склад" });
  expect(submit).toBeDisabled();
  fireEvent.change(good, { target: { value: "7" } }); // cap is 10 - 4 = 6
  expect(submit).toBeDisabled();
  fireEvent.change(good, { target: { value: "2" } });
  expect(within(dialog).queryByLabelText("Место на складе")).not.toBeInTheDocument(); // the lot has its cell
  expect(within(dialog).getByRole("group", { name: "Проверьте перед возвратом" })).toHaveTextContent("Вернуть на склад: 1 поз.");
  fireEvent.click(submit);
  await waitFor(() => expect(posts.map((post) => post.path.split("/").pop())).toEqual(["return-to-stock"]));
  expect(posts[0].body).toMatchObject({ lines: [{ line_id: "1", returned_good: "2", defective_returned: "0", defective_missing: "0", storage_location: null }] });
});

it("«Вернуть на склад…»: a lot without a cell asks for a place; legacy «КБ Выдана» has no such action", async () => {
  const homeless = { ...lot, id: "lot-2", storage_location: "" };
  serve([issuedKit("Выдана частично", [rose({ lot: homeless })], { kb_quantity: 60, pieces_issued: 20, pieces_covered: 40 })]);
  render(<FulfillmentPage principal={principal({ fulfillment: "edit", handout: "edit" })} mode="all" />);
  fireEvent.click(await within(await screen.findByRole("region", { name: "К выдаче" })).findByRole("button", { name: /Ещё действия/ }));
  fireEvent.click(await screen.findByRole("menuitem", { name: "Вернуть на склад…" }));
  const dialog = await screen.findByRole("dialog", { name: /Вернуть на склад/ });
  fireEvent.change(within(dialog).getByLabelText("Вернуть годное Розетка"), { target: { value: "3" } });
  const submit = within(dialog).getByRole("button", { name: "Вернуть на склад" });
  expect(submit).toBeDisabled();
  fireEvent.change(within(dialog).getByLabelText("Место на складе"), { target: { value: "Р-1" } });
  fireEvent.click(submit);
  await waitFor(() => expect(posts.map((post) => post.path.split("/").pop())).toEqual(["return-to-stock"]));
  expect(posts[0].body).toMatchObject({ lines: [{ returned_good: "3", storage_location: "Р-1" }] });
});

it("«Вернуть на склад…»: a line without a lot never asks for a place and never sends one", async () => {
  serve([issuedKit("Готово", [rose({ lot: null })], { at_closed: "2026-12-08T10:00:00+01:00", at_issued: "2026-12-08T10:00:00+01:00" })]);
  render(<FulfillmentPage principal={principal({ fulfillment: "edit", handout: "edit" })} mode="all" />);
  await closedMenu("Вернуть на склад…");
  const dialog = await screen.findByRole("dialog", { name: /Вернуть на склад/ });
  fireEvent.change(within(dialog).getByLabelText("Вернуть годное Розетка"), { target: { value: "1" } });
  expect(within(dialog).queryByLabelText("Место на складе")).not.toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole("button", { name: "Вернуть на склад" }));
  await waitFor(() => expect(posts.map((post) => post.path.split("/").pop())).toEqual(["return-to-stock"]));
  expect(posts[0].body).toMatchObject({ lines: [{ returned_good: "1", storage_location: null }] });
});

it("legacy «КБ Выдана» in «Закрыто» offers «Комплект вернулся…» but not «Вернуть на склад…»", async () => {
  serve([issuedKit("КБ Выдана", [rose()])]);
  render(<FulfillmentPage principal={principal({ fulfillment: "edit", handout: "edit" })} mode="all" />);
  fireEvent.click(await within(await screen.findByRole("region", { name: "Закрыто" })).findByRole("button", { name: /Ещё действия/ }));
  expect(await screen.findByRole("menuitem", { name: "Комплект вернулся…" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "Вернуть на склад…" })).not.toBeInTheDocument();
});

it("«Вернуть на склад…» is not offered once everything issued has come back", async () => {
  serve([issuedKit("Готово", [rose({ returned_good: "8", defective_returned: "1", defective_missing: "1" })], { at_closed: "2026-12-08T10:00:00+01:00", at_issued: "2026-12-08T10:00:00+01:00" })]);
  render(<FulfillmentPage principal={principal({ fulfillment: "edit", handout: "edit" })} mode="all" />);
  fireEvent.click(await within(await screen.findByRole("region", { name: "Закрыто" })).findByRole("button", { name: /Ещё действия/ }));
  expect(await screen.findByRole("menuitem", { name: "Открыть" })).toBeInTheDocument();
  expect(screen.queryByRole("menuitem", { name: "Вернуть на склад…" })).not.toBeInTheDocument();
});

it("a «Готово» without a closing date stays in «Закрыто» by its issue date", async () => {
  serve([issuedKit("Готово", [rose()], { at_closed: null, at_issued: "2026-12-07T10:00:00+01:00" })]);
  render(<FulfillmentPage principal={principal({ fulfillment: "edit", handout: "edit" })} mode="all" />);
  expect(await within(await screen.findByRole("region", { name: "Закрыто" })).findByText(/^35К\.М\.35( · |$)/)).toBeInTheDocument();
});

it("«Вернуть на склад…»: after a 409 the typed numbers stay and the retry sends the fresh version", async () => {
  let version = 5;
  const sent: unknown[] = [];
  const current = () => issuedKit("Готово", [rose()], { id: "r-stale", version, at_closed: "2026-12-08T10:00:00+01:00", at_issued: "2026-12-08T10:00:00+01:00" });
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (init?.method === "POST") {
      const body = JSON.parse(String(init.body)) as { version: number };
      sent.push(body);
      if (body.version !== version) return json({ detail: "Заявка изменилась — обнови экран" }, 409);
      return json({ request: current(), message: "ok" });
    }
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests: [current()], next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path.startsWith("/api/issues/found?")) return json({ projects: {} });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<FulfillmentPage principal={principal({ fulfillment: "edit", handout: "edit" })} mode="all" />);
  await closedMenu("Вернуть на склад…");
  const dialog = await screen.findByRole("dialog", { name: /Вернуть на склад/ });
  fireEvent.change(within(dialog).getByLabelText("Вернуть годное Розетка"), { target: { value: "2" } });
  version = 6; // someone else changed the kit meanwhile
  fireEvent.click(within(dialog).getByRole("button", { name: "Вернуть на склад" }));
  expect(await within(dialog).findByRole("alert")).toHaveTextContent("уже изменили");
  await waitFor(() => expect(within(dialog).getByLabelText("Вернуть годное Розетка")).toHaveValue(2));
  await waitFor(() => expect(within(dialog).getByRole("button", { name: "Вернуть на склад" })).toBeEnabled());
  fireEvent.click(within(dialog).getByRole("button", { name: "Вернуть на склад" }));
  await waitFor(() => expect(sent).toHaveLength(2));
  expect(sent[1]).toMatchObject({ version: 6, lines: [{ returned_good: "2" }] });
});
