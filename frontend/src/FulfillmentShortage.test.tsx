import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { FulfillmentPage } from "./FulfillmentPage";
import type { FulfillmentFound, FulfillmentFoundItem, FulfillmentLine, FulfillmentRequest, Principal } from "./api";
import { STAFF_PATH, staffResponse } from "./fulfillmentTestStaff";

/* «Ждёт поставки»: список недостающего в колонке доски и окно набора с него (владелец 29.12.2026). «Сегодня» — 7.12.2026. */
const principal: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000001", email: "k@example.test", name: "Кладовщик", department: "Склад" },
  roles: ["foreman"], access_level: "foreman", permissions: { fulfillment: "edit", handout: "edit" },
};
const line = (id: string, article: string, extra: Record<string, unknown> = {}) => ({
  id, requirement_id: id, article, name: `Деталь ${article}`, unit: "шт", requirement: "4", reserved: "0", issued: "0",
  returned_good: "0", defective_returned: "0", defective_missing: "0", consumed: "0", lot: null, ...extra }) as FulfillmentLine;
const kit = (id: string, project: string, deadline: string, articles: string[], extra: Partial<FulfillmentRequest> = {}): FulfillmentRequest => ({
  id, number: `REQ.26.000000${id}`, version: 1, created_at: "2026-12-01T10:00:00+01:00", requester: "Мастер", purpose: `${project} · КБ1 · Жгут`, project, deadline,
  status: "Недоукомплектован", kind: "main", handout_location: null, return_location: null, fully_reserved: false,
  lines: [line(`${id}-0`, "ЕСТЬ", { off_book: true }), ...articles.map((article) => line(`${id}-${article}`, article))], ...extra });
const lacks = (request_id: string, article: string, quantity: string, extra = {}) => ({
  request_id, line_id: `${request_id}-${article}`, item: `${article}|`, article, name: `Деталь ${article}`, colour: "", unit: "шт", quantity, ...extra });
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const foundOf = (request: FulfillmentRequest): FulfillmentFound => ({ project: request.project!, positions: [], counts: { found: 0, similar: 0, absent: 0, picked: 0, total: 0 },
  items: request.lines.slice(1).map((item) => ({ key: `${item.article}|${item.name}|шт`.toLowerCase(), article: item.article, name: item.name, unit: "шт", need: "4", taken: "0", waiting: "4", take: "0", group: "absent",
    note: "", match: "", kbs: [{ request_id: request.id, kb: "КБ1", need: "4", taken: "0", waiting: "4", take: "0" }], lots: [], line_ids: [item.id], picked_ids: [] }) as FulfillmentFoundItem) });

let asked = 0;
let answer: () => Response | Promise<Response>;
function serve(requests: FulfillmentRequest[], lines: unknown[]) {
  asked = 0;
  answer = () => json({ lines });
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = decodeURIComponent(String(input));
    if (path === STAFF_PATH) return staffResponse();
    if (path === "/api/issues/shortage") { asked += 1; return answer(); }
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests, next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots: [] });
    if (path.startsWith("/api/issues/found?")) return json({ projects: {} });
    const project = /projects\/(.+)\/found$/.exec(path)?.[1];
    if (project) return json(foundOf(requests.find((request) => request.project === project)!));
    throw new Error(`Unexpected request: ${path}`);
  });
}
const waiting = () => screen.findByRole("region", { name: "Ждёт поставки" });
const table = () => screen.findByRole("table", { name: "Чего не хватает набираемым КБ" });
const scrolled = vi.fn();
beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] }); vi.setSystemTime(new Date("2026-12-07T12:00:00+01:00"));
  window.localStorage.removeItem("erp.fulfillment.view");
  scrolled.mockReset(); Element.prototype.scrollIntoView = function (this: Element) { scrolled(this.getAttribute("data-kit-item")); };
});
afterEach(() => { vi.useRealTimers(); cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

const two = () => [kit("1", "713К.4", "2026-12-20", ["SMA", "PHR-6"]), kit("2", "614К.1", "2026-12-01", ["SMA"])];
const three = [lacks("2", "SMA", "70"), lacks("1", "SMA", "80"), lacks("1", "PHR-6", "20")];

it("one row per item: «Всего» with the unit, a column per project by deadline, «—» where nothing lacks; item and total are pinned", async () => {
  serve(two(), three);
  render(<FulfillmentPage principal={principal} mode="all" />);
  const grid = await table();
  expect(within(grid).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Позиция", "Всего", "614К.101.12", "713К.420.12"]);
  expect(within(grid).getByText("01.12")).toHaveClass("late");
  expect(within(grid).getAllByRole("row").slice(1).map((row) => [...row.children].map((cell) => cell.textContent?.trim()))).toEqual([
    ["SMA Деталь SMA", "150 шт", "70", "80"], ["PHR-6 Деталь PHR-6", "20 шт", "—", "20"]]);
  for (const row of within(grid).getAllByRole("row")) expect([...row.children].slice(0, 2).map((cell) => cell.className)).toEqual(["it", "all"]);
  const column = await waiting();
  expect(within(column).getByText(/^Не хватает: 2/)).toBeInTheDocument();
  expect(within(column).getByText("склад делится между проектами по сроку")).toBeInTheDocument();
  expect(within(column).queryByText("Ждут целиком")).not.toBeInTheDocument();
  expect(asked).toBe(1);
});

it("a click on a project's number opens its kit window on that line, once scrolled to; the article is no button", async () => {
  serve(two(), three);
  render(<FulfillmentPage principal={principal} mode="all" />);
  const grid = await table();
  expect(within(grid).getAllByRole("button")).toHaveLength(3);
  fireEvent.click(within(grid).getByRole("button", { name: /^713К\.4: не хватает 20 шт, PHR-6/ }));
  const dialog = await screen.findByRole("dialog", { name: "713К.4" });
  await waitFor(() => expect(dialog.querySelector(".kit-row.is-focus")).not.toBeNull());
  expect([...dialog.querySelectorAll(".kit-row.is-focus")].map((row) => row.getAttribute("data-kit-item"))).toEqual(["phr-6|деталь phr-6|шт"]);
  expect(scrolled.mock.calls).toEqual([["phr-6|деталь phr-6|шт"]]);
});

it("a window opened from its card points at no line and scrolls nowhere, as before", async () => {
  serve(two(), three);
  render(<FulfillmentPage principal={principal} mode="all" />);
  await table();
  fireEvent.click(screen.getByRole("button", { name: /^Открыть 713К\.4/ }));
  const dialog = await screen.findByRole("dialog", { name: "713К.4" });
  await waitFor(() => expect(dialog.querySelectorAll(".kit-row")).toHaveLength(2));
  expect(dialog.querySelector(".is-focus")).toBeNull();
  expect(scrolled).not.toHaveBeenCalled();
});

it("a request without a project opens its own window", async () => {
  serve([kit("1", "", "2026-12-20", ["SMA"], { purpose: "708К.9 / КБ1", project: "" })], [lacks("1", "SMA", "4")]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click(within(await table()).getByRole("button", { name: /^708К\.9: не хватает 4 шт/ }));
  expect(await screen.findByRole("dialog", { name: "REQ.26.0000001" })).toBeInTheDocument();
});

/** Ширина блока таблицы: jsdom раскладки не считает. */
const width = (px: number) => vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(function (this: HTMLElement) { return this.classList.contains("sh-wrap") ? px : 0; });
const heads = async () => within(await table()).getAllByRole("columnheader").slice(2).map((cell) => (cell.firstChild as HTMLElement).textContent);
const numbers = async () => within(await table()).getAllByRole("row").slice(1).map((row) => [...row.children].slice(1).map((cell) => Number.parseFloat(cell.textContent!.replace(",", ".")) || 0));

it.each<[string, number, number]>([["the width is not known", 0, 6], ["1366", 396, 2], ["1920", 528, 4], ["2560", 748, 6]])(
  "many projects (%s): the first by deadline, the rest is one last column «прочие», every row adds up; «ещё N» and «прочие» open them in place", async (_name, box, shown) => {
    width(box);
    const many = Array.from({ length: 9 }, (_, index) => kit(String(index + 1), `81${index}К.1`, `2026-12-${String(28 - index)}`, ["SMA", "PHR-6"]));
    serve(many, many.flatMap((request, index) => [lacks(request.id, "SMA", String(index + 1.5)), ...(index < 2 ? [lacks(request.id, "PHR-6", "7")] : [])]));
    render(<FulfillmentPage principal={principal} mode="all" />);
    const all = many.map((request) => request.project).reverse();
    expect(await heads()).toEqual([...all.slice(0, shown), "прочие"]);
    const sums = async () => { for (const [total, ...cells] of await numbers()) expect(cells.reduce((sum, value) => sum + value, 0)).toBeCloseTo(total, 6); };
    await sums();
    expect(within(await table()).getByText(/^14/, { selector: "td.all" })).toHaveTextContent("14 шт"); // PHR-6 нужен двум последним — вся в «прочих»
    expect((await numbers()).at(-1)!.at(-1)).toBe(14);
    fireEvent.click(screen.getByRole("button", { name: new RegExp(`^ещё ${9 - shown}.проект`) }));
    expect(await heads()).toEqual(all);
    await sums();
    fireEvent.click(screen.getByRole("button", { name: "Свернуть проекты" }));
    expect(await heads()).toHaveLength(shown + 1);
    fireEvent.click(within(await table()).getByRole("button", { name: /^Прочие проекты: 14 шт, PHR-6/ }));
    expect(await heads()).toEqual(all);
    expect((await table()).parentElement).toHaveFocus();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

it("few projects that fit: no «прочие» and nothing to open", async () => {
  width(396);
  serve(two(), three);
  render(<FulfillmentPage principal={principal} mode="all" />);
  expect(await heads()).toEqual(["614К.1", "713К.4"]);
  expect(screen.queryByRole("button", { name: /^ещё/ })).not.toBeInTheDocument();
});

it("the item is one line: article, then its name; the full text is in the title", async () => {
  serve(two(), [lacks("1", "НВ-4 0,5", "5", { colour: "красный", name: "Провод НВ-4 0,5 красный", unit: "м" })]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  const cell = within(await table()).getByRole("rowheader");
  expect(cell).toHaveAttribute("title", "НВ-4 0,5 · Провод НВ-4 0,5 красный");
  expect(cell.querySelectorAll("small, br, div")).toHaveLength(0);
  expect([cell.querySelector("b")?.textContent, cell.querySelector(".sh-name")?.textContent]).toEqual(["НВ-4 0,5", "Провод НВ-4 0,5 красный"]);
});

it("a kit issued in part whose lines are still open is in the list; one issued in part with nothing open is not", async () => {
  const partly = kit("3", "708К.2", "2026-12-03", ["TNC"], { status: "Выдана частично", kb_quantity: 4, pieces_issued: 1 } as Partial<FulfillmentRequest>);
  serve([...two(), partly], [lacks("3", "TNC", "4"), ...three]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  expect(await heads()).toEqual(["614К.1", "708К.2", "713К.4"]);
  fireEvent.click(within(await table()).getByRole("button", { name: /^708К\.2: не хватает 4 шт, TNC/ }));
  expect(await screen.findByRole("dialog", { name: "708К.2" })).toBeInTheDocument();
});

it("«Копировать» puts the table on the clipboard and says so; a browser that refuses is said too", async () => {
  const written: string[] = [];
  vi.stubGlobal("navigator", Object.assign(Object.create(navigator), { clipboard: { writeText: async (text: string) => { if (written.length) throw new Error("no"); written.push(text); } } }));
  serve(two(), three);
  render(<FulfillmentPage principal={principal} mode="all" />);
  await table();
  fireEvent.click(screen.getByRole("button", { name: "Копировать" }));
  expect(await screen.findByText(/^Скопировано/)).toBeInTheDocument();
  expect(written).toEqual(["Артикул\tНаименование\tЕд.\tВсего\t614К.1 (01.12)\t713К.4 (20.12)\nSMA\tДеталь SMA\tшт\t150\t70\t80\nPHR-6\tДеталь PHR-6\tшт\t20\t\t20"]);
  fireEvent.click(screen.getByRole("button", { name: "Копировать" }));
  expect(await screen.findByText("Браузер не дал скопировать")).toBeInTheDocument();
  // Отбор включён — первой строкой, какой.
  written.length = 0;
  fireEvent.change(screen.getByRole("searchbox", { name: /Поиск по доске/ }), { target: { value: "614К.1" } });
  fireEvent.click(screen.getByRole("button", { name: /^Просрочено/ }));
  fireEvent.click(screen.getByRole("button", { name: "Копировать" }));
  expect(await screen.findByText(/^Скопировано по отбору/)).toBeInTheDocument();
  expect(written[0].split("\n")).toEqual(["Отбор: поиск «614К.1», Просрочено", "Артикул\tНаименование\tЕд.\tВсего\t614К.1 (01.12)", "SMA\tДеталь SMA\tшт\t70\t70"]);
});

it("the board's search narrows the list too; requests that wait entirely stay as cards under it", async () => {
  const whole = kit("3", "699К.3", "2026-12-05", ["TNC"], { lines: [line("3-TNC", "TNC", { absent_at: "2026-12-05T10:00:00+01:00", absent_by: "Кладовщик" })] });
  serve([...two(), whole], [lacks("3", "TNC", "4"), ...three]);
  render(<FulfillmentPage principal={principal} mode="all" />);
  await table();
  const column = await waiting();
  expect(within(column).getByText("Ждут целиком")).toBeInTheDocument();
  const card = within(column).getByRole("button", { name: /^Открыть 699К\.3/ });
  expect((await table()).compareDocumentPosition(card) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  fireEvent.change(screen.getByRole("searchbox", { name: /Поиск по доске/ }), { target: { value: "614К.1" } });
  expect(within(await table()).getAllByRole("row").slice(1).map((row) => row.children[1].textContent)).toEqual(["70 шт"]);
  expect(asked).toBe(1);
});

it("nothing lacks — a strip that says so; not counted yet, refused or an old server never says it", async () => {
  serve(two(), []);
  const first = render(<FulfillmentPage principal={principal} mode="all" />);
  const strip = () => within(screen.getByRole("region", { name: "Ждёт поставки" })).getByRole("button", { name: "Ждёт поставки 0" });
  await waitFor(() => expect(strip()).toHaveAttribute("title", "Пусто. Всё, что набирается, есть на складе."));
  first.unmount();

  serve(two(), []);
  answer = () => json({ detail: "Not Found" }, 404);
  const second = render(<FulfillmentPage principal={principal} mode="all" />);
  await waitFor(() => expect(strip()).toHaveAttribute("title", "Пусто. Чего не хватает, не посчитано — обновите."));
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  second.unmount();

  serve(two(), three);
  let release = () => {};
  answer = () => new Promise((resolve) => { release = () => resolve(json({ detail: "База занята" }, 503)); });
  render(<FulfillmentPage principal={principal} mode="all" />);
  await screen.findByRole("button", { name: /^Открыть 713К\.4/ });
  expect(strip()).toHaveAttribute("title", "Пусто. Считаю, чего не хватает…");
  answer = () => json({ lines: three });
  release();
  const alert = await screen.findByRole("alert");
  expect(await waiting()).not.toHaveTextContent("есть на складе");
  fireEvent.click(within(alert).getByRole("button", { name: "Повторить" }));
  expect(await table()).toBeInTheDocument();
  expect(within(await waiting()).queryByRole("alert")).not.toBeInTheDocument();
});

it("phone: a list per item with «Всего» and project chips, the tab counts positions", async () => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.startsWith("(max-width"), media: query, addEventListener: () => {}, removeEventListener: () => {} }));
  serve(two(), three);
  render(<FulfillmentPage principal={principal} mode="all" />);
  fireEvent.click(await screen.findByRole("tab", { name: "Ждёт поставки 2 поз." }));
  const items = within(await waiting()).getAllByRole("listitem");
  expect(items.map((item) => item.textContent?.replace(/\s+/g, " "))).toEqual(["SMA Деталь SMA150 шт614К.1 70713К.4 80", "PHR-6 Деталь PHR-620 шт713К.4 20"]);
  expect(within(await waiting()).queryByRole("table")).not.toBeInTheDocument();
  fireEvent.click(within(items[1]).getByRole("button", { name: /^713К\.4/ }));
  expect(await screen.findByRole("dialog", { name: "713К.4" })).toBeInTheDocument();
});

it.each([["no list", {}], ["a list of another shape", { lines: { SMA: 4 } }], ["nothing at all", null]])("an answer with %s is «не посчитано», never «всё есть на складе»", async (_name, body) => {
  serve(two(), []);
  answer = () => json(body);
  render(<FulfillmentPage principal={principal} mode="all" />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Чего не хватает, не посчитано — обновите.");
  expect(await waiting()).not.toHaveTextContent("есть на складе");
  answer = () => json({ lines: three });
  fireEvent.click(within(await screen.findByRole("alert")).getByRole("button", { name: "Повторить" }));
  expect(await table()).toBeInTheDocument();
});
