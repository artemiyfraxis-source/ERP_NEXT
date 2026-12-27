import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { calcDraft, cancelHint, FulfillmentPage } from "./FulfillmentPage";
import { extrasOf, issuedText, receiversOf, requestHistory } from "./FulfillmentHistory";
import { ApiError, type FulfillmentCalcLine, type FulfillmentHandout, type FulfillmentLine, type FulfillmentRequest, type Principal } from "./api";
import { STAFF_PATH, staffResponse } from "./fulfillmentTestStaff";

/* Обход 26.12.2026, полоса F07: заявка по расчёту не теряет недостающее, карточка КБ с «Историей», архив, кнопки без
   заведомого отказа. */

const principal: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000001", email: "k@example.test", name: "Кладовщик", department: "Склад" },
  roles: ["admin"], access_level: "admin", permissions: { fulfillment: "edit", handout: "edit" },
};
const lot = { id: "lot-1", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "", storage_location: "1F4" };
const line = (id: string, extra: Partial<FulfillmentLine> & Record<string, unknown> = {}): FulfillmentLine => ({
  id, requirement_id: id, article: `A-${id}`, name: `Деталь ${id}`, unit: "шт", requirement: "4", reserved: "0", issued: "0",
  returned_good: "0", defective_returned: "0", defective_missing: "0", consumed: "0", lot: null, ...extra,
});
const bound = (id: string, extra: Partial<FulfillmentLine> = {}) => line(id, { reserved: "4", lot, ...extra });
const issued = (id: string, extra: Partial<FulfillmentLine> = {}) => line(id, { issued: "4", lot, ...extra });
const kit = (id: string, purpose: string, status: string, lines: FulfillmentLine[], extra: Partial<FulfillmentRequest> = {}): FulfillmentRequest => ({
  id, number: `REQ.26.000000${id}`, version: 3, created_at: "2026-12-01T08:00:00+01:00", requester: "Мастер", purpose,
  project: purpose.includes(" · ") ? purpose.split(" · ")[0] : "", deadline: "2026-12-12", status, kind: "main", handout_location: null, return_location: null,
  fully_reserved: false, lines, ...extra,
});
const handout = (seq: number, pieces: number | null, name: string, at: string, kind: FulfillmentHandout["kind"] = "portion"): FulfillmentHandout =>
  ({ seq, kind, pieces, issued_at: at, issued_by: "Сидорова Мария", receiver: { staff_id: null, name } });
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const posts: Array<{ path: string; body: Record<string, any> }> = [];
type Extra = (path: string, init?: RequestInit) => unknown;
function serve(requests: FulfillmentRequest[], { found = {}, lots = [], more }: { found?: object; lots?: unknown[]; more?: Extra } = {}) {
  posts.length = 0;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    const own = more?.(path, init);
    if (init?.method === "POST") posts.push({ path, body: JSON.parse(String(init.body)) });
    if (own !== undefined) return json(await own);
    if (init?.method === "POST") return json({ request: requests[0], message: "Готово" });
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests, next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots });
    if (path.startsWith("/api/issues/found?")) return json({ projects: {} });
    if (path.endsWith("/found")) return json({ project: "", positions: [], items: [], counts: {}, ...found });
    throw new Error(`Unexpected request: ${path}`);
  });
}
const open = (search: string) => { window.history.replaceState({}, "", search); render(<FulfillmentPage principal={principal} mode="all" />); };
const text = (node: Element | null) => (node?.textContent ?? "").replace(/\s/g, " ");

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(2026, 11, 26, 12, 0));
  window.localStorage.removeItem("erp.fulfillment.view");
});
afterEach(() => { vi.useRealTimers(); cleanup(); vi.restoreAllMocks(); window.localStorage.removeItem("erp.fulfillment.view"); window.history.replaceState({}, "", "/"); });

// ---- «Заявка по расчёту» (KIT-03) ------------------------------------------------------------------------------------------

const pick = (qty: string, extra: Partial<FulfillmentCalcLine["picks"][number]> = {}) => ({
  lot_id: "l1", warehouse: "ЦАР", grn: "PPM.26.000023", package: "", article: "РК50", name: "Кабель РК50-2-21", unit: "м", storage_location: "4B1", qty, ...extra });
const calc = (extra: Partial<FulfillmentCalcLine>): FulfillmentCalcLine => ({ name: "РК50-2-21", qty: "250", unit: "м", found: true, short: "170", picks: [pick("80")], ...extra });
const sum = (lines: Array<{ requirement: string }>) => Math.round(lines.reduce((total, item) => total + Number(item.requirement), 0) * 1e6) / 1e6;

it("calcDraft: the lines always add up to the need; the missing part is one line without a lot", () => {
  expect(calcDraft(calc({}))).toEqual([
    { article: "РК50", name: "Кабель РК50-2-21", unit: "м", requirement: "80", lot_id: "l1" },
    { article: "РК50", name: "Кабель РК50-2-21", unit: "м", requirement: "170" }]);
  expect(calcDraft(calc({ found: false, short: "250", picks: [] }))).toEqual([{ article: "", name: "РК50-2-21", unit: "м", requirement: "250" }]);
  // Подбор округлён до сотых: ни крошек ждущей строкой, ни потерянных тысячных.
  expect(calcDraft(calc({ qty: "10.125", short: "0", picks: [pick("10.12")] }))).toEqual([expect.objectContaining({ requirement: "10.125", lot_id: "l1" })]);
  expect(calcDraft(calc({ qty: "0.3", short: "0", picks: [pick("0.1"), pick("0.2", { lot_id: "l2" })] })).map((item) => item.requirement)).toEqual(["0.1", "0.2"]);
  // Подобраны разные артикулы: чья это нехватка, не видно — ждёт под именем из расчёта.
  const mixed = calcDraft(calc({ picks: [pick("50"), pick("30", { lot_id: "l2", article: "RG-58", name: "Кабель RG-58" })] }));
  expect(mixed.at(-1)).toEqual({ article: "", name: "РК50-2-21", unit: "м", requirement: "170" });
  expect(sum(mixed)).toBe(250);
  // Партия в другой единице не берётся: 250 м не превращаются в 250 шт.
  expect(calcDraft(calc({ short: "0", picks: [pick("250", { unit: "шт" })] }))).toEqual([{ article: "", name: "РК50-2-21", unit: "м", requirement: "250" }]);
  expect(calcDraft(calc({ qty: "0", found: false, short: "0", picks: [] }))).toEqual([]);  // такая строка завалила бы всю заявку
});

async function askCalc(lines: FulfillmentCalcLine[]) {
  const created = kit("9", "990К.1", "Новая", []);
  const list: FulfillmentRequest[] = [];
  serve(list, { more: (path, init) => {
    if (path === "/api/issues/calc-preview") return { project: "990К.1", lines };
    if (path !== "/api/issues" || init?.method !== "POST") return undefined;
    const body = JSON.parse(String(init.body));
    const request = { ...created, lines: body.lines.map((item: any, index: number) => line(String(index), { ...item, reserved: item.lot_id ? item.requirement : "0", lot: item.lot_id ? lot : null })) };
    list.push(request);
    return { request };
  } });
  open("/?section=kitting");
  fireEvent.click(await screen.findByRole("button", { name: "Заявка по расчёту" }));
  fireEvent.change(screen.getByLabelText("Ссылка на расчёт"), { target: { value: "https://docs.google.com/spreadsheets/d/X" } });
  fireEvent.click(screen.getByRole("button", { name: "Подобрать" }));
  await screen.findByText(/^Позиций: /);
  fireEvent.change(screen.getByLabelText("Дедлайн по расчёту"), { target: { value: "2027-01-15" } });
}

it("need 250 m, 80 in stock: the request waits for 170 and the message leads to it", async () => {
  await askCalc([calc({}), calc({ name: "DT06-2S", qty: "5", unit: "шт", found: false, short: "5", picks: [] })]);
  expect(text(screen.getByText(/^Не хватает на складе/))).toBe("Не хватает на складе: Кабель РК50-2-21 — 170 м; DT06-2S — 5 шт. Заявка оформится, недостающее останется в ней без ГРН.");
  fireEvent.click(screen.getByRole("button", { name: "Оформить заявку (2 поз.)" }));
  await waitFor(() => expect(posts.at(-1)?.path).toBe("/api/issues"));
  const { lines, short_note: note } = posts.at(-1)!.body;
  expect(lines.map((item: any) => [item.name, item.requirement, item.lot_id ?? ""])).toEqual([["Кабель РК50-2-21", "80", "l1"], ["Кабель РК50-2-21", "170", ""], ["DT06-2S", "5", ""]]);
  expect(note).toEqual(["Кабель РК50-2-21: не хватает 170 м", "DT06-2S: нет на складе — 5 шт"]);
  const toast = await screen.findByRole("status");
  expect(text(toast)).toContain("Заявка REQ.26.0000009 создана: 2 позиции, ждут ГРН: 2 — «Набирается»");
  fireEvent.click(within(toast).getByRole("button", { name: "открыть" }));
  const dialog = await screen.findByRole("dialog");
  expect(text(dialog)).toContain("Набрано 0 из 2 поз.");
  expect(within(dialog).queryByRole("button", { name: "Передать к выдаче" })).not.toBeInTheDocument();
});

it("a calculation with a fraction of a piece is warned in its row and still goes", async () => {
  await askCalc([calc({ name: "DT06-2S", qty: "12.5", unit: "шт", found: false, short: "12.5", picks: [] }), calc({ qty: "0.5", found: false, short: "0.5", picks: [] })]);
  expect(screen.getByText("DT06-2S").closest("tr")).toHaveTextContent("штуки дробные — проверьте");
  expect(screen.getAllByText("штуки дробные — проверьте")).toHaveLength(1);  // 0,5 м — обычное число
  fireEvent.click(screen.getByRole("button", { name: "Оформить заявку (2 поз.)" }));
  await waitFor(() => expect(posts.at(-1)?.body.lines[0].requirement).toBe("12.5"));
});

it("a lot in another unit: the header counts the position as short, like its row, and «Недобор» says why", async () => {
  await askCalc([calc({ short: "0", picks: [pick("250", { unit: "шт" })] }), calc({ name: "XHP-4", qty: "5", unit: "шт", short: "0", picks: [pick("5", { lot_id: "l2", unit: "шт", name: "Корпус XHP-4" })] })]);
  expect(screen.getByText("Позиций: 2 · полностью: 1 · с недобором: 1 · нет на складе: 0")).toBeInTheDocument();
  expect(text(screen.getByText("РК50-2-21").closest("tr"))).toContain("недобор 250 м");
  fireEvent.click(screen.getByRole("button", { name: "Оформить заявку (2 поз.)" }));
  await waitFor(() => expect(posts.at(-1)?.body.short_note).toEqual(["РК50-2-21: не хватает 250 м, на складе есть в другой единице (шт) — исправьте единицу партии"]));
});

it("nothing found: the request is still possible, every position waits", async () => {
  await askCalc([calc({ name: "DT06-2S", qty: "5", unit: "шт", found: false, short: "5", picks: [] })]);
  fireEvent.click(screen.getByRole("button", { name: "Оформить заявку (1 поз.)" }));
  await waitFor(() => expect(posts.at(-1)?.body.lines).toEqual([{ article: "", name: "DT06-2S", unit: "шт", requirement: "5" }]));
});

it("a late answer for the former warehouse is not shown under the new one", async () => {
  let answer: (value: unknown) => void = () => {};
  serve([], { more: (path) => path === "/api/issues/calc-preview" ? new Promise((resolve) => { answer = resolve; }) : undefined });
  open("/?section=kitting");
  fireEvent.click(await screen.findByRole("button", { name: "Заявка по расчёту" }));
  fireEvent.change(screen.getByLabelText("Ссылка на расчёт"), { target: { value: "https://docs.google.com/spreadsheets/d/X" } });
  fireEvent.click(screen.getByRole("button", { name: "Подобрать" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  fireEvent.change(screen.getByLabelText("Склад расчёта"), { target: { value: "ЖУК" } });
  answer({ project: "990К.1", lines: [calc({})] });
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(screen.queryByText(/^Позиций: /)).not.toBeInTheDocument();
  expect(screen.getByText("Склад сменился — нажмите «Подобрать» заново.")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Подобрать" })).toBeEnabled();
});

it("a past deadline is a warning under the field, the request is still created", async () => {
  await askCalc([calc({})]);
  expect(screen.queryByText(/^Срок уже прошёл/)).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Дедлайн по расчёту"), { target: { value: "0002-12-25" } });
  expect(screen.queryByText(/^Срок уже прошёл/)).not.toBeInTheDocument();  // год ещё набирают
  fireEvent.change(screen.getByLabelText("Дедлайн по расчёту"), { target: { value: "2026-12-25" } });
  expect(screen.getByText("Срок уже прошёл — заявка встанет в «Просрочено»")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /^Оформить заявку/ }));
  await waitFor(() => expect(posts.at(-1)?.body.deadline).toBe("2026-12-25"));
});

const stock = [{ id: "l1", warehouse: "ЦАР", grn: "PPM.26.000023", package: "", article: "A-x", name: "Деталь x", unit: "шт", storage_location: "4B1", available: "20" }];
it.each([
  ["прежний ответ", { status: "Новая" }, undefined, "Заявка REQ.26.0000005 создана: 1 позиция — «Набирается»"],
  ["новый ответ", { status: "Укомплектован", project_cancelled: false }, ["Срок уже прошёл"], "Заявка REQ.26.0000005 создана: 1 позиция — «К выдаче». Срок уже прошёл"],
])("«+ Заявка», %s: the message names the number and the state; a fraction of a piece is a warning in its row", async (_name, extra, warnings, message) => {
  const made = { ...kit("5", "Стенд 5", "Новая", [bound("x")]), ...extra } as FulfillmentRequest;
  serve([made], { lots: stock, more: (path, init) => path === "/api/issues" && init?.method === "POST" ? { request: made, ...(warnings ? { warnings } : {}) } : undefined });
  open("/?section=kitting");
  fireEvent.click(await screen.findByRole("button", { name: "+ Заявка" }));
  fireEvent.change(screen.getByLabelText("Назначение"), { target: { value: "Стенд 5" } });
  fireEvent.change(screen.getByLabelText("Дедлайн"), { target: { value: "2027-01-20" } });
  const field = await screen.findByLabelText("Сколько: Деталь x");
  fireEvent.change(field, { target: { value: "1,5" } });
  expect(field.closest("td")).toHaveTextContent("штуки дробные — проверьте");
  expect(screen.getByRole("button", { name: "Добавить: Деталь x" })).toBeEnabled();
  fireEvent.change(field, { target: { value: "4" } });
  fireEvent.click(screen.getByRole("button", { name: "Добавить: Деталь x" }));
  fireEvent.click(screen.getByRole("button", { name: "Оформить заявку (1 поз.)" }));
  expect(text(await screen.findByText(/^Заявка REQ|создана/))).toContain(message);
  expect(posts.at(-1)!.body.picked_by_hand).toBe(true);  // расчёт этого не шлёт — см. точное тело запроса в FulfillmentPage.test
});

// ---- отмена и удаление (KIT-08) --------------------------------------------------------------------------------------------

it("a partly issued КБ offers «Закрыть остаток…», never cancel or delete — the server refuses both", async () => {
  serve([kit("1", "713К.4 · КБ1", "Выдана частично", [issued("a"), bound("a2")], { kb_quantity: 20, pieces_issued: 5, pieces_covered: 5 })]);
  open("/?section=kitting&request=1");
  const dialog = await screen.findByRole("dialog");
  const close = await within(dialog).findByRole("button", { name: "Закрыть остаток…" });
  expect(within(dialog).queryByRole("button", { name: "Отменить заявку" })).not.toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: "Ещё действия: REQ.26.0000001" })).not.toBeInTheDocument();
  fireEvent.click(close);
  expect(await screen.findByRole("dialog", { name: "Закрыть остаток · КБ1" })).toBeInTheDocument();
  expect(posts).toEqual([]);
});

it("cancel and delete stay where nothing has been issued; a closed КБ has neither", async () => {
  serve([kit("1", "713К.4 · КБ1", "Недоукомплектован", [bound("a"), line("b")]), kit("2", "730К.1 · КБ1", "Готово", [issued("c")], { at_closed: "2026-12-20T10:00:00+01:00" })]);
  open("/?section=kitting&request=1");
  const dialog = await screen.findByRole("dialog");
  expect(await within(dialog).findByRole("button", { name: "Отменить заявку" })).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "Ещё действия: REQ.26.0000001" })).toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: "Закрыть остаток…" })).not.toBeInTheDocument();
  cleanup();
  open("/?section=kitting&request=2");
  const closed = await screen.findByRole("dialog");
  expect(await within(closed).findByRole("button", { name: "Довыдать…" })).toBeInTheDocument();
  expect(within(closed).queryByRole("button", { name: "Ещё действия: REQ.26.0000002" })).not.toBeInTheDocument();
});

it("cancelHint counts positions once and names the lots apart, quantities with a comma", () => {
  const request = kit("1", "713К.4 · КБ1", "Недоукомплектован", [bound("a", { reserved: "7.25", unit: "м" }), bound("a", { id: "a2", unit: "м", lot: { ...lot, id: "lot-2", grn: "FRX.26.0000002" } })]);
  expect(cancelHint(request).replace(/\u00a0/g, " ")).toContain("Освободится резерв: 1 позиция, 2 партии\n· Деталь a — 7,25 м (FRX.26.0000001)");
});

// ---- шапка окна и подвал (KIT-09, KIT-17) ----------------------------------------------------------------------------------

it("the window shows the deadline of the nearest OPEN КБ; with none open the date is neutral", async () => {
  const closed = kit("1", "800К.1 · КБ1", "Готово", [issued("a")], { deadline: "2026-12-24", at_closed: "2026-12-26T09:00:00+01:00" });
  serve([closed, kit("2", "800К.1 · КБ2", "Новая", [line("b")], { deadline: "2027-01-15" })]);
  open("/?section=kitting&request=2");
  expect(await within(await screen.findByRole("dialog")).findByTitle("Срок заявки")).toHaveTextContent("срок 15.01");
  cleanup();
  serve([closed]);
  open("/?section=kitting&request=1");
  const due = await within(await screen.findByRole("dialog")).findByTitle("Срок заявки");
  expect(due).toHaveTextContent("срок 24.12");
  expect(due.className.trim()).toBe("fb-due");
});

it("no «нечего выдавать» and no grey «Выдать комплекты» beside a working «Выдать на N шт…»", async () => {
  serve([kit("1", "713К.4 · КБ1", "Выдана частично", [issued("a"), bound("a2")], { kb_quantity: 20, pieces_issued: 5, pieces_covered: 20 })]);
  open("/?section=kitting");
  fireEvent.click((await screen.findAllByRole("button", { name: /^Открыть 713К\.4/ }))[0]);
  const dialog = await screen.findByRole("dialog");
  expect(await within(dialog).findByRole("button", { name: "Выдать на N шт…" })).toBeEnabled();
  expect(within(dialog).queryByRole("button", { name: "Выдать комплекты" })).not.toBeInTheDocument();
  expect(text(dialog)).not.toMatch(/нечего выдавать/i);
});

it.each([["Выдать на N шт…", "Выдать в цех · 713К.4 · КБ1"], ["Вернуть на склад…", /^Вернуть на склад/]])("«%s» stands in place of the kit window; closed, the kit is back with its marks and the scan field in focus", async (action, title) => {
  const positions = [{ line_id: "b", request_id: "1", kb: "КБ1", article: "A-b", name: "Деталь b", unit: "шт", need: "4", group: "absent", lots: [] }];
  const items = [{ key: "b", article: "A-b", name: "Деталь b", unit: "шт", need: "4", taken: "0", waiting: "4", take: "4", group: "found", note: "", match: "exact",
    kbs: [{ request_id: "1", kb: "КБ1", need: "4", taken: "0", waiting: "4", take: "4" }], lots: [{ lot_id: "l", grn: "PPM.26.000009", package: "", free: "20", place: "3A2", take: "4" }], line_ids: ["b"], picked_ids: [] }];
  serve([kit("1", "713К.4 · КБ1", "Выдана частично", [issued("a"), bound("a2"), line("b")], { kb_quantity: 20, pieces_issued: 5, pieces_covered: 10 })], { found: { positions, items } });
  open("/?section=kitting");
  fireEvent.click((await screen.findAllByRole("button", { name: /^Открыть 713К\.4/ }))[0]);
  const dialog = await screen.findByRole("dialog", { name: "713К.4" });
  if (typeof title === "string") {
    const box = await within(dialog).findByRole("checkbox", { name: /Деталь b/ });
    const marked = (box as HTMLInputElement).checked;
    fireEvent.click(box);
    fireEvent.click(within(dialog).getByRole("button", { name: action }));
    const over = await screen.findByRole("dialog", { name: title });
    expect(screen.getAllByRole("dialog")).toEqual([over]);
    fireEvent.click(within(over).getByRole("button", { name: "Отмена" }));
    await waitFor(() => expect(screen.getAllByRole("dialog")).toEqual([dialog]));
    expect(within(dialog).getByRole("checkbox", { name: /Деталь b/ })).toHaveProperty("checked", !marked);
    await waitFor(() => expect(document.activeElement).toHaveAttribute("data-kit-scan"));
  } else {
    fireEvent.click(within(dialog).getByRole("tab", { name: /^КБ1/ }));
    fireEvent.click(await within(dialog).findByRole("button", { name: action }));
    const over = await screen.findByRole("dialog", { name: title });
    expect(screen.getAllByRole("dialog")).toEqual([over]);
    fireEvent.click(within(over).getByRole("button", { name: "Отмена" }));
    await waitFor(() => expect(screen.getAllByRole("dialog")).toEqual([dialog]));
    expect(within(dialog).getByRole("tab", { name: /^КБ1/ })).toHaveAttribute("aria-selected", "true");
    await waitFor(() => expect(document.activeElement).toBe(dialog));  // поля скана на вкладке КБ нет — Enter ничего не нажмёт
  }
  expect(posts).toEqual([]);
});

it("the state of a КБ is written once: in the window head for a single КБ, in the request line for several", async () => {
  const count = (dialog: HTMLElement, word: string) => within(dialog).getAllByText(word).length;
  for (const [status, lines, word] of [["Укомплектован", [bound("a")], "К выдаче"], ["Готово", [issued("a")], "Закрыто"]] as const) {
    serve([kit("1", "713К.4 · КБ1", status, [...lines], { at_closed: "2026-12-26T09:00:00+01:00" })]);
    open("/?section=kitting&request=1");
    const dialog = await screen.findByRole("dialog");
    await within(dialog).findByRole("tab", { name: "История" });
    expect(count(dialog, word)).toBe(1);
    expect(within(dialog).getByText(word).closest(".fb-window-head")).not.toBeNull();
    // «не отправлен» стояло только в строке заявки — теперь в шапке вместе с состоянием.
    expect(within(dialog).queryAllByText("не отправлен")).toHaveLength(status === "Укомплектован" ? 1 : 0);
    cleanup();
  }
  serve([kit("1", "713К.4 · КБ1", "Готово", [issued("a")]), kit("2", "713К.4 · КБ2", "Новая", [line("b")])]);
  open("/?section=kitting&request=1");
  const dialog = await screen.findByRole("dialog");
  await within(dialog).findByRole("tab", { name: "История" });
  expect(count(dialog, "Закрыто")).toBe(1);
});

// ---- скан на вкладке КБ и пока таблица грузится (MISS-kitting-1) ----------------------------------------------------------------

/** Код в темпе сканера и Enter — туда, где сейчас фокус (после щелчка мимо поля это `<body>`). */
async function scan(code: string, target: Element = document.activeElement ?? document.body) {
  await act(async () => {});  // окно на экране раньше, чем его слушатель клавиш: дать эффектам встать
  let at = 1_000_000 + Math.floor(performance.now());
  for (const key of [...code, "Enter"]) {
    const event = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true });
    Object.defineProperty(event, "timeStamp", { value: at += 10 });
    fireEvent(target, event);
  }
}
const scanned = (grn: string) => ({ message: `${grn}: Деталь b → КБ1 4 шт`, lot_id: "l9", grn, package: "", article: "A-b", name: "Деталь b", kb: "КБ1", reserved: "4", remaining: "0", waiting_kb: null, waiting_kb_need: null,
  unit: "шт", bindings: [], versions: { 1: 4 }, scan_id: "s1" });

it("КБ tab: a scan with the focus on a button goes into the reserve, answers in place and never presses the button", async () => {
  serve([kit("1", "713К.4 · КБ1", "Недоукомплектован", [bound("a"), line("b")])], { more: (path) => path.endsWith("/scan-grn") ? scanned("PPM.26.000009") : undefined });
  open("/?section=kitting&request=1");
  const dialog = await screen.findByRole("dialog");
  const button = await within(dialog).findByRole("button", { name: "Отменить заявку" });
  button.focus();
  await scan("PPM.26.000009");
  expect(await within(dialog).findByText("PPM.26.000009: Деталь b → КБ1 4 шт")).toBeInTheDocument();
  expect(posts).toEqual([{ path: `/api/issues/projects/${encodeURIComponent("713К.4")}/scan-grn`, body: { code: "PPM.26.000009" } }]);
  expect(screen.getAllByRole("dialog")).toHaveLength(1);  // Enter сканера не открыл вопрос об отмене
  expect(within(dialog).getByRole("tab", { name: "История" })).toBeInTheDocument();  // вкладка та же
  // Ответ с «отменить» — на окно: на «Весь заказ» он тот же.
  fireEvent.click(within(dialog).getByRole("tab", { name: "Весь заказ" }));
  expect(await within(dialog).findByLabelText("Скан ГРН или поиск по набору")).toBeInTheDocument();
  expect(within(dialog).getByText("PPM.26.000009: Деталь b → КБ1 4 шт")).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "отменить" })).toBeInTheDocument();
});

it("a scan while the table still says «Загружаю…» is not lost; its answer stays when the table comes", async () => {
  let ready: () => void = () => {};
  const gate = new Promise<void>((resolve) => { ready = resolve; });
  serve([kit("1", "713К.4 · КБ1", "Недоукомплектован", [bound("a"), line("b")])], { more: (path) => path.endsWith("/scan-grn") ? scanned("PPM.26.000009")
    : path.endsWith("/found") ? gate.then(() => ({ project: "713К.4", positions: [], items: [], counts: {} })) : undefined });
  open("/?section=kitting");
  fireEvent.click((await screen.findAllByRole("button", { name: /^Открыть 713К\.4/ }))[0]);
  const dialog = await screen.findByRole("dialog");
  expect(within(dialog).getByText("Загружаю…")).toBeInTheDocument();
  await scan("PPM.26.000009", document.body);
  expect(await within(dialog).findByText("PPM.26.000009: Деталь b → КБ1 4 шт")).toBeInTheDocument();
  ready();
  expect(await within(dialog).findByLabelText("Скан ГРН или поиск по набору")).toBeInTheDocument();
  expect(within(dialog).getAllByText("PPM.26.000009: Деталь b → КБ1 4 шт")).toHaveLength(1);
  expect(posts).toHaveLength(1);
});

it("a scan nobody can take says so: a closed order on its КБ tab, a request without a project", async () => {
  serve([kit("1", "713К.4 · КБ1", "Готово", [issued("a")], { at_closed: "2026-12-26T09:00:00+01:00" }), kit("2", "Стенд 5", "Новая", [line("b")])]);
  open("/?section=kitting&request=1");
  await screen.findByRole("tab", { name: "История" });
  await scan("PPM.26.000009", document.body);
  expect(await screen.findByText(/^PPM\.26\.000009: в резерв не встала — все КБ этого заказа выданы/)).toBeInTheDocument();
  cleanup();
  open("/?section=kitting&request=2");
  await screen.findByRole("tab", { name: "История" });
  await scan("PPM.26.000009", document.body);
  expect(await screen.findByText(/^PPM\.26\.000009: в резерв не встала — у этой заявки нет проекта/)).toBeInTheDocument();
  expect(posts).toEqual([]);
});

// ---- «История» (KIT-13) ----------------------------------------------------------------------------------------------------

const twice = () => kit("1", "713К.4 · КБ1", "Готово", [
  issued("wire", { name: "Провод НВ4", unit: "м", issued: "6", returned_good: "1.5" }), issued("wire2", { article: "A-wire", name: "Провод НВ4", unit: "м", issued: "18", returned_good: "0.25" }),
  issued("pin", { name: "Клемма", defective_missing: "3", lot: null })], {
  kb_quantity: 15, pieces_issued: 15, at_issued: "2026-12-26T10:52:00+01:00", at_closed: "2026-12-26T11:20:00+01:00",
  remainder_closed: { kb_quantity: 20, by: "Сидорова Мария", at: "2026-12-26T11:20:00+01:00", reason: "заказчик сократил партию" },
  handouts: [handout(1, 5, "Смирнова Елена", "2026-12-26T10:52:00+01:00"), handout(2, 10, "Волков Дмитрий", "2026-12-26T11:03:00+01:00")] });

it("«История»: two handouts to different people, returns, defects, an extra request and the closed remainder", async () => {
  const main = twice();
  const extra = kit("2", "713К.4 · КБ1 · Довыдача: брак при опрессовке", "Новая", [line("pin")], { kind: "extra", project: "713К.4", created_at: "2026-12-26T11:30:00+01:00" });
  serve([main, extra]);
  open("/?section=kitting&request=1");
  const dialog = await screen.findByRole("dialog");
  expect(text(await within(dialog).findByText("Получил"))).toBe("Получил");
  expect(within(dialog).getByText("Смирнова Елена, Волков Дмитрий")).toBeInTheDocument();
  expect(text(within(dialog).getByText(/^2\sвыдачи/))).toBe("2 выдачи, последняя 26.12.2026 11:03");
  expect(within(dialog).getByRole("columnheader", { name: "Вернули" })).toBeInTheDocument();
  expect(within(dialog).getByRole("columnheader", { name: "Брак" })).toBeInTheDocument();
  const tabs = within(within(dialog).getByRole("tablist", { name: "Карточка заявки" })).getAllByRole("tab");
  expect(tabs.map((tab) => tab.textContent)).toEqual(["Позиции", "История"]);
  fireEvent.click(tabs[1]);
  const rows = within(within(dialog).getByRole("table", { name: "История" })).getAllByRole("row").slice(1).map((row) => within(row).getAllByRole("cell").map((cell) => text(cell)));
  expect(rows).toEqual([
    ["01.12 08:00", "Заявка создана", "—", "Мастер", "—", "—"],
    ["26.12 10:52", "Выдано в цех", "5 шт из 20", "Сидорова Мария", "Смирнова Елена", "—"],
    ["26.12 11:03", "Выдано в цех", "10 шт из 20", "Сидорова Мария", "Волков Дмитрий", "—"],
    ["26.12 11:20", "Остаток закрыт", "5 шт из 20", "Сидорова Мария", "—", "заказчик сократил партию"],
    ["26.12 11:30", "Довыдача", "1 позиция", "Мастер", "—", "REQ.26.0000002 · не начата · брак при опрессовке"],
    ["—", "Вернули на склад", "1,75 м", "—", "—", "Провод НВ4 · FRX.26.0000001"],
    ["—", "Брак не возвращён", "3 шт", "—", "—", "Клемма"]]);
  expect(within(dialog).getByText(/^Возврат и брак показаны итогом/)).toBeInTheDocument();
});

it("«История» with `returns`: when, who, what and where; what the list does not cover stays a total without a date", async () => {
  const main = { ...twice(), returns: [
    { at: "2026-12-26T11:25:00+01:00", by: "Сидорова Мария", lines: [{ line_id: "wire", name: "Провод НВ4", qty: "1.5", unit: "м", to: "stock" }, { line_id: "pin", name: "Клемма", qty: "2", unit: "шт", to: "scrap_missing" }] },
    { at: "2026-12-26T11:40:00+01:00", by: "Орлов Пётр", lines: [] }] };
  const rows = requestHistory(main).filter((row) => /Верн|Брак|Возврат/.test(row.what)).map((row) => [row.at.slice(0, 16), row.what, text({ textContent: row.quantity } as Element), row.who, row.note]);
  expect(rows).toEqual([
    ["2026-12-26T11:25", "Вернули на склад", "1,5 м", "Сидорова Мария", "Провод НВ4 · FRX.26.0000001"],
    ["2026-12-26T11:25", "Брак не возвращён", "2 шт", "Сидорова Мария", "Клемма"],
    ["2026-12-26T11:40", "Возврат принят", "", "Орлов Пётр", ""],
    ["", "Вернули на склад", "0,25 м", "", "Провод НВ4 · FRX.26.0000001"],
    ["", "Брак не возвращён", "1 шт", "", "Клемма"]]);
  // Всё с датой — строки «показаны итогом» нет; пустой список и null читаются как прежний ответ.
  const full = kit("1", "713К.4 · КБ1", "Готово", [issued("wire", { unit: "м", returned_good: "1.5" })], { returns: [main.returns[0]] } as never);
  serve([full]);
  open("/?section=kitting&request=1");
  fireEvent.click(await screen.findByRole("tab", { name: "История" }));
  expect(screen.getByRole("table", { name: "История" })).toHaveTextContent("26.12 11:25");
  expect(screen.queryByText(/^Возврат и брак показаны итогом/)).not.toBeInTheDocument();
  for (const returns of [[], null]) expect(requestHistory({ ...twice(), returns } as never)).toEqual(requestHistory(twice()));
});

it("«История» of an old request without `handouts` keeps the date it has and invents nobody", () => {
  const old = kit("1", "713К.4 · КБ1", "Готово", [issued("a")], { at_issued: "2026-10-05T15:20:00+02:00" });
  expect(requestHistory(old).map((row) => [row.what, row.quantity, row.who, row.receiver, row.note])).toEqual([
    ["Заявка создана", "", "Мастер", "", ""], ["Выдано в цех", "", "", "", "кто выдал и кто получил, не записано"]].reverse());
  expect(receiversOf(old)).toBe("");
  expect(issuedText(old)).toBe("05.10.2026 15:20");
  // Часть выдач записана, часть — раньше: видно, сколько ушло без записи.
  const mixed = kit("1", "713К.4 · КБ1", "Выдана частично", [issued("a")], { kb_quantity: 20, pieces_issued: 12, at_issued: "2026-12-02T09:00:00+01:00",
    handouts: [handout(1, 5, "Волков Дмитрий", "2026-12-10T09:00:00+01:00")] });
  expect(requestHistory(mixed).slice(1).map((row) => [row.quantity.replace(/\s/g, " "), row.receiver])).toEqual([["7 шт из 20", ""], ["5 шт из 20", "Волков Дмитрий"]]);
  // Ответ без строк и новых полей — не падает.
  expect(requestHistory({ ...old, lines: undefined, handouts: undefined } as unknown as FulfillmentRequest)).toHaveLength(1);
});

it("an extra request belongs to the last КБ issued before it, not to every request of the КБ", () => {
  const first = kit("1", "713К.4 · КБ1", "Готово", [issued("a")], { created_at: "2026-11-01T08:00:00+01:00" });
  const second = kit("2", "713К.4 · КБ1", "Готово", [issued("a")], { created_at: "2026-12-10T08:00:00+01:00" });
  const extra = kit("3", "713К.4 · КБ1 · Довыдача: брак", "Готово", [issued("a")], { kind: "extra", created_at: "2026-11-05T08:00:00+01:00" });
  const all = [first, second, extra, kit("4", "713К.4 · КБ2 · Довыдача: брак", "Новая", [line("a")], { kind: "extra" })];
  expect(extrasOf(first, all).map((item) => item.id)).toEqual(["3"]);
  expect(extrasOf(second, all)).toEqual([]);
});

// ---- строка вкладки КБ и «Довыдать» (KIT-18, KIT-19) -------------------------------------------------------------------------

it("a line whose lot is in another unit leads to «Исправить единицу…», not to a list with a disabled key", async () => {
  serve([kit("1", "800К.1 · КБ2", "Новая", [line("flux", { unit: "кг", requirement: "0.05" })])], { found: { positions: [{ line_id: "flux", request_id: "1", kb: "КБ2", article: "", name: "", unit: "кг", need: "0.05",
    group: "similar", note: "другая единица", lots: [{ lot_id: "l", grn: "PPM.26.000012", package: "", free: "18", place: "3B1", warehouse: "ЖУК" }] }] } });
  open("/?section=kitting&request=1");
  const dialog = await screen.findByRole("dialog");
  const main = await within(dialog).findByRole("button", { name: "Исправить единицу…" });
  expect(text(main.closest("tr"))).toContain("0,05 кг");
  fireEvent.click(within(dialog).getByRole("button", { name: /^Ещё действия: Деталь/ }));
  expect((await screen.findAllByRole("menuitem")).map((entry) => entry.textContent)).toEqual(["Выбрать ГРН…", "Есть, не заведено…", "Нет на складе"]);
  fireEvent.click(main);
  expect(await screen.findByRole("dialog", { name: /^Исправить единицу позиции/ })).toBeInTheDocument();
});

it.each([
  ["прежний ответ", "similar", "по наименованию есть PPM.26.000015, но занята: в резерве у других заявок", "0", {}],
  ["новый ответ", "similar", "на складе PPM.26.000015: вся партия уже взята в этот заказ", "", { nothing_to_take: true }],
])("%s: a lot with nothing left to take gives its reason and the not-found action, no empty list", async (_name, group, note, free, more) => {
  serve([kit("1", "713К.4 · КБ1", "Новая", [line("a")])], { found: { positions: [{ line_id: "a", request_id: "1", kb: "КБ1", article: "", name: "", unit: "шт", need: "4", group, note, ...more,
    lots: free ? [{ lot_id: "l", grn: "PPM.26.000015", package: "", free, place: "1A3" }] : [] }] } });
  open("/?section=kitting&request=1");
  const row = (await screen.findByText(note)).closest("tr")!;
  expect(text(row)).not.toContain("не найдено на складе");
  expect(within(row).getAllByRole("button").map((button) => button.textContent)).toEqual(["Есть, не заведено…", "⋯"]);
});

it("«Довыдать»: a refusal of the server that names one position stands under its field", async () => {
  serve([kit("1", "713К.4 · КБ1", "Готово", [issued("a", { unit: "м" }), issued("b")])], { more: (path) => { if (path.endsWith("/extra")) throw new ApiError("«Деталь a» нет в комплекте REQ.26.0000001", 422); return undefined; } });
  open("/?section=kitting&request=1");
  fireEvent.click(await screen.findByRole("button", { name: "Довыдать…" }));
  const dialog = await screen.findByRole("dialog", { name: /^Довыдать/ });
  fireEvent.change(screen.getByLabelText("Причина довыдачи"), { target: { value: "брак" } });
  fireEvent.change(screen.getByLabelText("Довыдать Деталь a"), { target: { value: "1,5" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Создать довыдачу (1 поз.)" }));
  const refusal = await within(dialog).findByText("«Деталь a» нет в комплекте REQ.26.0000001");
  expect(refusal.closest("td")).toContainElement(screen.getByLabelText("Довыдать Деталь a"));
  expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Довыдать Деталь a"), { target: { value: "2" } });
  expect(refusal.closest("small")).not.toBeInTheDocument();
});

it("«Довыдать»: pieces are whole, a wrong number is named under its field; «По комплекту» is the whole КБ", async () => {
  serve([kit("1", "713К.4 · КБ1", "Готово", [issued("a", { requirement: "10" }), issued("a2", { article: "A-a", name: "Деталь a", requirement: "30" })])]);
  open("/?section=kitting&request=1");
  fireEvent.click(await screen.findByRole("button", { name: "Довыдать…" }));
  const dialog = await screen.findByRole("dialog", { name: /^Довыдать/ });
  expect(within(dialog).getAllByRole("row")).toHaveLength(2);
  expect(text(within(dialog).getAllByRole("row")[1])).toContain("40 шт");
  fireEvent.change(screen.getByLabelText("Причина довыдачи"), { target: { value: "брак" } });
  const field = screen.getByLabelText("Довыдать Деталь a");
  for (const [value, error] of [["1,5", "В штуках — целое число"], ["пять", "Укажите число больше нуля"]]) {
    fireEvent.change(field, { target: { value } });
    expect(within(dialog).getByText(error)).toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: /^Создать довыдачу/ })).toBeDisabled();
  }
  fireEvent.change(field, { target: { value: "2" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Создать довыдачу (1 поз.)" }));
  await waitFor(() => expect(posts.at(-1)?.body.lines).toEqual([{ article: "A-a", name: "Деталь a", unit: "шт", quantity: "2" }]));
});

// ---- архив и таблица (KIT-21, KIT-29) --------------------------------------------------------------------------------------

const headers = () => screen.getAllByRole("columnheader").map((cell) => cell.textContent?.replace(/[▲▼↑↓⇅].*$/, "").trim()).filter(Boolean);
async function excel() {
  let blob: Blob | undefined;
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: (value: Blob) => { blob = value; return "blob:x"; }, revokeObjectURL: () => {} }));
  fireEvent.click(screen.getByRole("button", { name: "Excel" }));
  await waitFor(() => expect(blob).toBeDefined());
  const buffer = await new Promise<ArrayBuffer>((resolve) => { const reader = new FileReader(); reader.onload = () => resolve(reader.result as ArrayBuffer); reader.readAsArrayBuffer(blob!); });
  return new TextDecoder("utf-16le").decode(buffer).replace(/^﻿/, "").split(/\r?\n/)[0].split("\t").map((cell) => cell.replace(/"/g, ""));
}

it("the archive starts with the last closed, says when and to whom; Excel keeps «Ждут ГРН», «Выдано, шт» and «Заявитель»", async () => {
  serve([
    kit("1", "590К.2 · КБ1", "Готово", [issued("a")], { at_closed: "2026-10-14T13:25:00+02:00", handouts: [handout(1, null, "Смирнова Елена", "2026-10-14T13:25:00+02:00", "whole")] }),
    kit("2", "601К.1 · КБ1", "Отменена", [line("b")], { at_closed: "2026-12-20T10:00:00+01:00" }),
    kit("3", "605К.4 · КБ1", "Готово", [issued("c")], { at_closed: "2026-11-12T10:00:00+01:00", at_issued: null })]);
  open("/?section=kitting&archive=1");
  await screen.findByText("REQ.26.0000001");
  expect(screen.getAllByText(/^REQ\.26/).map((cell) => cell.textContent)).toEqual(["REQ.26.0000002", "REQ.26.0000003", "REQ.26.0000001"]);
  expect(headers()).toEqual(expect.arrayContaining(["Закрыта", "Получил"]));
  expect(headers()).not.toEqual(expect.arrayContaining(["Ждут ГРН"]));
  expect(headers()).not.toEqual(expect.arrayContaining(["Выдано, шт"]));
  const row = screen.getByText("REQ.26.0000001").closest("tr")!;
  expect(text(row)).toContain("14.10");
  expect(text(row)).toContain("Смирнова Елена");
  expect(await excel()).toEqual(expect.arrayContaining(["Закрыта", "Получил", "Ждут ГРН", "Выдано, шт", "Заявитель"]));
});

it("the table drops an empty «Цех с» and «Заявитель» from the screen, not from Excel; «Цех с» is back with the first start", async () => {
  window.localStorage.setItem("erp.fulfillment.view", "table");
  serve([kit("1", "713К.4 · КБ1", "Новая", [line("a")])]);
  open("/?section=kitting");
  await screen.findByText("REQ.26.0000001");
  expect(headers()).not.toEqual(expect.arrayContaining(["Цех с"]));
  expect(headers()).not.toEqual(expect.arrayContaining(["Заявитель"]));
  expect(await excel()).toEqual(expect.arrayContaining(["Цех с", "Заявитель"]));
  cleanup();
  serve([kit("1", "713К.4 · КБ1", "Новая", [line("a")], { workshop_start: { planned_start: "2027-01-08T08:00:00+01:00", task_id: "t", task_number: "1" } })]);
  open("/?section=kitting");
  await screen.findByText("REQ.26.0000001");
  expect(headers()).toEqual(expect.arrayContaining(["Цех с"]));
});
