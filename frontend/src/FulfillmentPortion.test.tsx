import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { FulfillmentPage, remainderClosedText } from "./FulfillmentPage";
import { pieceRow } from "./fulfillmentBoardModel";
import type { FulfillmentLine, FulfillmentRequest, Principal } from "./api";
import { STAFF_PATH, staffResponse } from "./fulfillmentTestStaff";

/* «Выдать на N шт», «Закрыть остаток», «Сдано больше, чем выдано»: доска «Выдача со списанием» и три окна. «Сегодня» — 7.12.2026. */

const principal = (handout: "edit" | "view"): Principal => ({
  user: { id: "10000000-0000-0000-0000-000000000001", email: "receiver@example.test", name: "Кладовщик", department: "Склад" },
  roles: ["foreman"], access_level: "foreman", permissions: { fulfillment: "edit", handout },
});
const lot = { id: "lot-1", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "", storage_location: "1F4" };
const line = (id: string, extra: Partial<FulfillmentLine> = {}): FulfillmentLine => ({
  id, requirement_id: id, article: `A-${id}`, name: `Деталь ${id}`, unit: "шт", requirement: "120", reserved: "120", issued: "0",
  returned_good: "0", defective_returned: "0", defective_missing: "0", consumed: "0", lot, ...extra,
});
const kit = (kb: string, status: string, extra: Partial<FulfillmentRequest> = {}): FulfillmentRequest => ({
  id: `r-${kb}`, number: `REQ.26.${kb}`, version: 3, created_at: "2026-12-01T10:00:00+01:00", requester: "Мастер",
  purpose: `663К.1 · ${kb} · Жгут`, project: "663К.1", deadline: "2026-12-12", status, kind: "main", handout_location: null, return_location: null,
  fully_reserved: true, lines: [line("1"), line("2", { name: "Кабель", unit: "м", requirement: "36", reserved: "36" })],
  kb_quantity: 60, pieces_issued: 0, pieces_waived: 0, pieces_covered: 60, pieces_left: 60, ready_pieces: null, over_reported: null, ...extra,
});

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const calls: Array<{ method: string; path: string; body?: unknown }> = [];
let failWith: Response | null = null;
function serve(requests: FulfillmentRequest[]) {
  calls.length = 0;
  failWith = null;
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    const method = init?.method ?? "GET";
    calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests, next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path.includes("/portion-preview")) {
      const pieces = Number(new URL(path, "http://x").searchParams.get("pieces"));
      return json({ id: requests[0].id, version: 3, pieces, kb_quantity: 60, pieces_issued: 0, pieces_covered: 60, pieces_after: pieces, lines: [
        { line_id: "1", article: "A-1", name: "Деталь 1", unit: "шт", quantity: String(pieces * 2), off_book: false, grn: "FRX.26.0000001", package: null, storage_location: "1F4" },
        { line_id: "2", article: "A-2", name: "Кабель", unit: "м", quantity: String(pieces * 0.6), off_book: false, grn: "FRX.26.0000002", package: null, storage_location: null },
      ] });
    }
    if (method === "POST") return failWith ?? json({ request: requests[0], requests: [{ ...requests[0], version: 4, status: "Выдана частично", pieces_issued: 20 }], released: [], message: "Готово: сделано" });
    throw new Error(`Unexpected request: ${path}`);
  });
}
const posts = () => calls.filter((call) => call.method === "POST");

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date("2026-12-07T12:00:00+01:00"));
  window.localStorage.setItem("erp.fulfillment.view", "tiles");
});
afterEach(() => { vi.useRealTimers(); cleanup(); vi.restoreAllMocks(); window.localStorage.removeItem("erp.fulfillment.view"); });

it("«К выдаче»: a КБ with a quantity shows «выдано X из Q», «Выдать на N шт…» is primary", async () => {
  serve([kit("КБ1", "Укомплектован", { pieces_issued: 0, pieces_covered: 60 })]);
  render(<FulfillmentPage principal={principal("edit")} mode="all" />);
  const button = await screen.findByRole("button", { name: "Выдать на N шт…" });
  expect(button).toHaveClass("primary");
  const column = screen.getByRole("region", { name: "К выдаче" });
  expect(within(column).getByText("60 шт")).toBeInTheDocument();
  expect(within(column).getByRole("img", { name: /набрано на 60/ })).toBeInTheDocument();
});

it("without the handout right the portion buttons are not offered", async () => {
  serve([kit("КБ1", "Укомплектован"), kit("КБ2", "Выдана частично", { pieces_issued: 20, pieces_covered: 40, over_reported: 5 })]);
  render(<FulfillmentPage principal={principal("view")} mode="all" />);
  await screen.findAllByRole("button", { name: /^Открыть 663К\.1( · |$)/ });
  expect(screen.queryByRole("button", { name: "Выдать на N шт…" })).not.toBeInTheDocument();
  expect(screen.queryByText(/Сдано больше, чем выдано/)).not.toBeInTheDocument();
});

it("portion window: all the pieces by default, preview per line, the button posts the pieces and the window shows the message", async () => {
  serve([kit("КБ1", "Укомплектован")]);
  render(<FulfillmentPage principal={principal("edit")} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: "Выдать на N шт…" }));
  const dialog = await screen.findByRole("dialog", { name: /^Выдать в цех/ });
  const input = within(dialog).getByLabelText(/^Выдать сейчас/) as HTMLInputElement;
  expect(input.value).toBe("60");
  fireEvent.change(input, { target: { value: "20" } });
  expect(input.value).toBe("20");
  const table = await within(dialog).findByRole("table", { name: "Спишется со склада" });
  await waitFor(() => expect(within(table).getByText("40")).toBeInTheDocument()); // 20 pcs × 2 per piece
  expect(within(table).getByText("FRX.26.0000002")).toBeInTheDocument();
  expect(within(table).getByText("2")).toBeInTheDocument(); // norm on 1 pc: 120 / 60
  expect(calls.some((call) => call.path.includes("portion-preview?pieces=20"))).toBe(true);
  // «Получил» обязателен: пока никто не выбран, кнопка выключена.
  expect(within(dialog).getByRole("button", { name: "Выдать 20 шт" })).toBeDisabled();
  fireEvent.change(await within(dialog).findByLabelText("Получил"), { target: { value: "staff-1" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Выдать 20 шт" }));
  await waitFor(() => expect(posts()).toHaveLength(1));
  expect(posts()[0]).toMatchObject({ path: "/api/issues/hand-out", body: { requests: [{ id: "r-КБ1", version: 3, kind: "portion", pieces: 20 }], received_by: { staff_id: "staff-1", name: "Иванов С." } } });
  // The result shows in the window itself (and in the toast above it); the window stays until «Готово».
  expect((await screen.findAllByText(/Готово: сделано/)).length).toBeGreaterThan(0);
  expect(within(dialog).getByRole("status")).toHaveTextContent("Готово: сделано");
  fireEvent.click(within(dialog).getByRole("button", { name: "Готово" }));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

it("portion window: «Норма на 1 шт» is the whole position ÷ КБ — after a portion its issued part still counts", async () => {
  // Деталь 1: 120 шт на КБ 60 → норма 2; после первой части позиция — выданная строка 40 + резерв 80.
  serve([kit("КБ1", "Выдана частично", { pieces_issued: 20, pieces_covered: 60, lines: [
    line("1", { requirement: "80", reserved: "80" }),
    line("1i", { article: "A-1", name: "Деталь 1", requirement: "40", reserved: "0", issued: "40" }),
    line("2", { name: "Кабель", unit: "м", requirement: "36", reserved: "36" }),
  ] })]);
  render(<FulfillmentPage principal={principal("edit")} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: "Выдать ещё…" }));
  const dialog = await screen.findByRole("dialog", { name: /^Выдать в цех/ });
  const table = await within(dialog).findByRole("table", { name: "Спишется со склада" });
  const row = (await within(table).findByText("Деталь 1")).closest("tr") as HTMLElement;
  expect(within(row).getByText("2")).toBeInTheDocument();
  expect(within(row).queryByText("1,33")).not.toBeInTheDocument();
});

it("portion window: a number above the maximum blocks the button and asks no preview", async () => {
  serve([kit("КБ1", "Выдана частично", { pieces_issued: 20, pieces_covered: 50 })]);
  render(<FulfillmentPage principal={principal("edit")} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: "Выдать ещё…" }));
  const dialog = await screen.findByRole("dialog", { name: /^Выдать в цех/ });
  const input = within(dialog).getByLabelText(/^Выдать сейчас/) as HTMLInputElement;
  expect(input.value).toBe("30"); // 50 covered - 20 issued
  fireEvent.change(input, { target: { value: "31" } });
  expect(within(dialog).getByRole("alert")).toHaveTextContent("Набрано только на 30 шт — введите число от 1 до 30");
  expect(within(dialog).getByRole("button", { name: "Выдать" })).toBeDisabled();
  expect(calls.filter((call) => call.path.includes("pieces=31"))).toHaveLength(0);
});

it("portion window: closes by «×» in the header (no «Закрыть» text button), Esc too, focus returns to the opener", async () => {
  serve([kit("КБ1", "Укомплектован")]);
  render(<FulfillmentPage principal={principal("edit")} mode="all" />);
  const opener = await screen.findByRole("button", { name: "Выдать на N шт…" });
  opener.focus();
  fireEvent.click(opener);
  const dialog = await screen.findByRole("dialog", { name: /^Выдать в цех/ });
  const close = within(dialog).getByRole("button", { name: "Закрыть" });
  expect(close).toHaveTextContent("×");
  expect(within(dialog).getAllByRole("button", { name: "Закрыть" })).toHaveLength(1);
  fireEvent.click(close);
  expect(screen.queryByRole("dialog", { name: /^Выдать в цех/ })).not.toBeInTheDocument();
  expect(opener).toHaveFocus();
});

it("portion window: a stale version (409) stays in the window as an error and the list is read again", async () => {
  serve([kit("КБ1", "Укомплектован")]);
  render(<FulfillmentPage principal={principal("edit")} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: "Выдать на N шт…" }));
  const dialog = await screen.findByRole("dialog", { name: /^Выдать в цех/ });
  await within(dialog).findByRole("table", { name: "Спишется со склада" });
  fireEvent.change(await within(dialog).findByLabelText("Получил"), { target: { value: "staff-2" } });
  await waitFor(() => expect(within(dialog).getByRole("button", { name: "Выдать 60 шт" })).toBeEnabled());
  failWith = json({ detail: "Заявка изменилась — обновите" }, 409);
  fireEvent.click(within(dialog).getByRole("button", { name: "Выдать 60 шт" }));
  await waitFor(() => expect(within(dialog).getByRole("alert")).toHaveTextContent("Заявка изменилась — обновите. Ничего не выдано. Данные обновлены."));
  await waitFor(() => expect(calls.filter((call) => /^\/api\/issues(\?starts=1)?$/.test(call.path)).length).toBeGreaterThan(1));
});

it("«Закрыть остаток…» is in «⋯» of the «К выдаче» card of a partly issued kit: the window lists what returns and posts the version", async () => {
  serve([kit("КБ1", "Выдана частично", { pieces_issued: 20, pieces_covered: 20, lines: [line("1", { issued: "40", reserved: "80" }), line("2", { name: "Кабель", unit: "м", requirement: "36", reserved: "0", lot: null })] })]);
  render(<FulfillmentPage principal={principal("edit")} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: /Ещё действия/ }));
  fireEvent.click(await screen.findByRole("menuitem", { name: "Закрыть остаток…" }));
  const dialog = await screen.findByRole("dialog", { name: /Закрыть остаток/ });
  const table = within(dialog).getByRole("table", { name: "Вернётся на склад" });
  expect(within(table).getByText("Деталь 1")).toBeInTheDocument();
  expect(within(table).getByText("80")).toBeInTheDocument();
  expect(within(table).queryByText("Кабель")).not.toBeInTheDocument();
  // Without a reason nothing is posted (walk 09.12: the kit shrank 20 → 5 without a trace).
  fireEvent.click(within(dialog).getByRole("button", { name: "Больше не выдавать" }));
  expect(await within(dialog).findByText("Укажите причину: почему остаток КБ больше не выдают")).toBeInTheDocument();
  expect(within(dialog).getByLabelText(/Причина/)).toHaveAttribute("aria-invalid", "true");
  expect(posts()).toHaveLength(0);
  fireEvent.change(within(dialog).getByLabelText(/Причина/), { target: { value: " Заказчик сократил партию " } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Больше не выдавать" }));
  await waitFor(() => expect(posts()).toHaveLength(1));
  expect(posts()[0]).toMatchObject({ path: "/api/issues/r-КБ1/close-remainder", body: { version: 3, reason: "Заказчик сократил партию" } });
});

it("a closed remainder keeps the original КБ: the board bar and the card say «выдано 5 из 20, остаток закрыт» with who and why", () => {
  const closed = kit("КБ1", "Готово", { kb_quantity: 5, pieces_issued: 5, pieces_covered: 5, lines: [line("1", { issued: "10", reserved: "0" })],
    remainder_closed: { kb_quantity: 20, by: "Кладовщик", at: "2026-12-09T10:00:00+01:00", reason: "Заказчик сократил партию" } });
  expect(pieceRow(closed)).toMatchObject({ total: 20, issued: 5 });
  expect(remainderClosedText(closed)).toMatch(/^выдано 5 из 20, остаток закрыт: Кладовщик, 09\.12\.2026.* — Заказчик сократил партию$/);
  expect(remainderClosedText({ ...closed, remainder_closed: null })).toBe("");
});

it("over-report: the amber line names the pieces, the window shows сдано / выдано / подтверждено and confirms them", async () => {
  serve([kit("КБ1", "Выдана частично", { pieces_issued: 20, pieces_waived: 2, pieces_covered: 40, ready_pieces: 27, over_reported: 5 })]);
  render(<FulfillmentPage principal={principal("edit")} mode="all" />);
  expect(await screen.findByText(/Сдано больше, чем выдано, на/)).toHaveTextContent("на 5 шт");
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить…" }));
  const dialog = await screen.findByRole("dialog", { name: /Подтвердить сверх выданного/ });
  const table = within(dialog).getByRole("table", { name: "Сдано и выдано" });
  expect(within(table).getByText("27 шт")).toBeInTheDocument();
  expect(within(table).getByText("20 шт")).toBeInTheDocument();
  expect(within(table).getByText("2 шт")).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole("button", { name: "Подтвердить 5 шт" }));
  await waitFor(() => expect(posts()).toHaveLength(1));
  expect(posts()[0]).toMatchObject({ path: "/api/issues/r-КБ1/confirm-over-report", body: { version: 3, pieces: 5 } });
});

it("a card with several КБ: none is ticked, a typed number ticks its own КБ, and one press hands out only that one", async () => {
  serve([kit("КБ1", "Укомплектован", { id: "a" }), kit("КБ2", "Укомплектован", { id: "b", pieces_covered: 40 })]);
  render(<FulfillmentPage principal={principal("edit")} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: "Выдать на N шт…" }));
  const dialog = await screen.findByRole("dialog", { name: /^Выдать в цех/ });
  const second = within(dialog).getByLabelText("Выдать сейчас, шт: КБ2") as HTMLInputElement;
  // Ничего не выбрано — ничего не уйдёт: ни галочек, ни чисел в полях, кнопка выключена.
  for (const kb of ["КБ1", "КБ2"]) expect(within(dialog).getByLabelText(`Выдать ${kb}`)).not.toBeChecked();
  expect(second.value).toBe("");
  expect(within(dialog).getByRole("button", { name: "Выдать" })).toBeDisabled();
  fireEvent.change(within(dialog).getByLabelText("Выдать сейчас, шт: КБ1"), { target: { value: "5" } });
  expect(within(dialog).getByLabelText("Выдать КБ1")).toBeChecked();
  expect(within(dialog).getByLabelText("Выдать КБ2")).not.toBeChecked();
  fireEvent.change(await within(dialog).findByLabelText("Получил"), { target: { value: "staff-1" } });
  const issue = within(dialog).getByRole("button", { name: "Выдать: КБ1 — 5 шт" });
  await waitFor(() => expect(issue).toBeEnabled());
  expect(within(within(dialog).getByRole("table", { name: "Спишется со склада" })).getByText("10")).toBeInTheDocument();
  // Вторую КБ добавляют галочкой: в поле — всё, что можно; снятая — снова пустая.
  fireEvent.click(within(dialog).getByLabelText("Выдать КБ2"));
  expect(second.value).toBe("40");
  await waitFor(() => expect(within(dialog).getByRole("button", { name: "Выдать: КБ1 — 5 шт, КБ2 — 40 шт" })).toBeEnabled());
  // Одна таблица на обе КБ: Деталь 1 — (5 + 40) × 2, одной строкой.
  expect(within(within(dialog).getByRole("table", { name: "Спишется со склада" })).getByText("90")).toBeInTheDocument();
  fireEvent.click(within(dialog).getByLabelText("Выдать КБ2"));
  expect(second.value).toBe("");
  fireEvent.click(within(dialog).getByRole("button", { name: "Выдать: КБ1 — 5 шт" }));
  await waitFor(() => expect(posts()).toHaveLength(1));
  expect((posts()[0].body as { requests: unknown }).requests).toEqual([{ id: "a", version: 3, kind: "portion", pieces: 5 }]);
});

it("portion window: the blocked-lot error shows the GRN as a link to the warehouse", async () => {
  serve([kit("КБ1", "Укомплектован")]);
  render(<FulfillmentPage principal={principal("edit")} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: "Выдать на N шт…" }));
  const dialog = await screen.findByRole("dialog", { name: /^Выдать в цех/ });
  await within(dialog).findByRole("table", { name: "Спишется со склада" });
  fireEvent.change(await within(dialog).findByLabelText("Получил"), { target: { value: "staff-2" } });
  await waitFor(() => expect(within(dialog).getByRole("button", { name: "Выдать 60 шт" })).toBeEnabled());
  failWith = json({ detail: "Партия FRX.26.0000001 заблокирована: требуется решение ОТК" }, 422);
  fireEvent.click(within(dialog).getByRole("button", { name: "Выдать 60 шт" }));
  const alert = await within(dialog).findByRole("alert");
  expect(alert).toHaveTextContent("Партия FRX.26.0000001 заблокирована: требуется решение ОТК");
  expect(within(alert).getByRole("link", { name: "FRX.26.0000001" })).toHaveAttribute("href", "?section=stock&q=FRX.26.0000001");
});

it("«Закрыть остаток»: the preview counts positions, not lines — a split position and an off-book remainder count once each", async () => {
  // Обход 12.12, 713К.4 КБ1: SXH «есть, не заведено» 100 + ждёт 60, XHP «есть, не заведено» целиком (строки без партии), НВ4 на партии → 2 позиции без партии.
  serve([kit("КБ1", "Выдана частично", { kb_quantity: 20, pieces_issued: 12, pieces_covered: 12, lines: [
    line("sxh-off", { article: "SXH", name: "Клемма", requirement: "100", reserved: "0", issued: "96", lot: null }),
    line("sxh-wait", { article: "SXH", name: "Клемма", requirement: "60", reserved: "0", issued: "0", lot: null }),
    line("xhp", { article: "XHP", name: "Корпус", requirement: "40", reserved: "0", issued: "24", lot: null }),
    line("nv4", { article: "НВ4", name: "Провод", unit: "м", requirement: "24", reserved: "9.6", issued: "14.4" }),
  ] })]);
  render(<FulfillmentPage principal={principal("edit")} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: /Ещё действия/ }));
  fireEvent.click(await screen.findByRole("menuitem", { name: "Закрыть остаток…" }));
  const dialog = await screen.findByRole("dialog", { name: /Закрыть остаток/ });
  expect(within(dialog).getByRole("heading", { level: 2 })).toHaveTextContent("Закрыть остаток · 663К.1 · КБ1");
  expect(within(dialog).getByText("Снимается потребность без партии: 2 позиции")).toBeInTheDocument();
  expect(within(dialog).getByText("Вернётся в свободный остаток: 1 позиция")).toBeInTheDocument();
});

it("«Закрыть остаток»: after success the window keeps the original КБ and shows only what the server returned, in the past tense", async () => {
  const open = kit("КБ1", "Выдана частично", { kb_quantity: 20, pieces_issued: 12, pieces_covered: 12, lines: [
    line("nv4", { article: "НВ4", name: "Провод", unit: "м", requirement: "24", reserved: "9.6", issued: "14.4" }),
  ] });
  const requests = [open];
  serve(requests);
  render(<FulfillmentPage principal={principal("edit")} mode="all" />);
  fireEvent.click(await screen.findByRole("button", { name: /Ещё действия/ }));
  fireEvent.click(await screen.findByRole("menuitem", { name: "Закрыть остаток…" }));
  const dialog = await screen.findByRole("dialog", { name: /Закрыть остаток/ });
  fireEvent.change(within(dialog).getByLabelText(/Причина/), { target: { value: "заказчик сократил партию" } });
  // Сервер уменьшил КБ до выданного (12) и вернул резерв НВ4; список после перечитывания — уже закрытая заявка.
  const closed = { ...open, status: "Готово", version: 4, kb_quantity: 12, pieces_left: 0,
    lines: [line("nv4", { article: "НВ4", name: "Провод", unit: "м", requirement: "14.4", reserved: "0", issued: "14.4" })],
    remainder_closed: { kb_quantity: 20, by: "Кладовщик", at: "2026-12-07T12:00:00+01:00", reason: "заказчик сократил партию" } };
  // Одна позиция на двух партиях: окно и итог сервера говорят «1 позиция, 2 партии» (ревью #1444).
  const message = "Больше не выдаём: выдано 12 из 20 шт, остаток закрыт. Резерв вернулся на склад: 1 позиция, 2 партии.";
  failWith = json({ request: closed, message, released: [
    { line_id: "nv4", lot_id: "lot-1", grn: "FRX.26.0000001", name: "Провод", unit: "м", quantity: "9.6" },
    { line_id: "nv4b", lot_id: "lot-2", grn: "FRX.26.0000002", name: "Провод", unit: "м", quantity: "2" },
  ] });
  requests.splice(0, 1, closed);
  fireEvent.click(within(dialog).getByRole("button", { name: "Больше не выдавать" }));
  expect(await within(dialog).findByRole("status")).toHaveTextContent(message);
  await waitFor(() => expect(calls.filter((call) => /^\/api\/issues(\?starts=1)?$/.test(call.path)).length).toBeGreaterThan(1));
  expect(within(dialog).getByText((_, node) => node?.textContent === "Выдано 12 из 20 шт" && node.tagName === "SPAN")).toBeInTheDocument();
  expect(within(dialog).queryByText(/из 12 шт/)).not.toBeInTheDocument();
  expect(within(dialog).getByText("20 шт")).toBeInTheDocument(); // «КБ1 · 20 шт» в шапке, не 12
  expect(within(dialog).getByText("Вернулось в свободный остаток: 1 позиция, 2 партии")).toBeInTheDocument();
  expect(within(within(dialog).getByRole("table", { name: "Вернулось на склад" })).getByText("9,6")).toBeInTheDocument();
  expect(within(dialog).queryByText(/Вернётся|Резерва к возврату нет|Невыданный резерв вернётся/)).not.toBeInTheDocument();
});
