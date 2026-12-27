import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { FulfillmentPage } from "./FulfillmentPage";
import { kitRows, KitTable } from "./FulfillmentKitTable";
import type { FulfillmentFound, FulfillmentFoundItem, FulfillmentLine, FulfillmentRequest, Principal } from "./api";
import { STAFF_PATH, staffResponse } from "./fulfillmentTestStaff";

/* Критика удобства 22.12.2026, §3 «Комплектация и выдача»: ссылка на заявку с главной, предупреждение в «Берём» на узком
   экране, один счёт, одна главная кнопка по состоянию, порядок таблицы, вопрос перед потерей введённого. */

const principal: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000001", email: "k@example.test", name: "Кладовщик", department: "Склад" },
  roles: ["foreman"], access_level: "foreman", permissions: { fulfillment: "edit", handout: "edit" },
};
const lot = { id: "lot-1", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "", storage_location: "1F4" };
const line = (id: string, extra: Partial<FulfillmentLine> & Record<string, unknown> = {}): FulfillmentLine => ({
  id, requirement_id: id, article: `A-${id}`, name: `Деталь ${id}`, unit: "шт", requirement: "4", reserved: "0", issued: "0",
  returned_good: "0", defective_returned: "0", defective_missing: "0", consumed: "0", lot: null, ...extra,
});
const bound = (id: string) => line(id, { reserved: "4", lot });
const kit = (id: string, project: string, kb: string, status: string, lines: FulfillmentLine[], extra: Partial<FulfillmentRequest> = {}): FulfillmentRequest => ({
  id, number: `REQ.26.000000${id}`, version: 3, created_at: "2026-12-01T08:00:00+01:00", requester: "Мастер", purpose: `${project} · ${kb} · Жгут питания`,
  project, deadline: "2026-12-12", status, kind: "main", handout_location: null, return_location: null, fully_reserved: false, lines, ...extra,
});
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
const posts: Array<{ path: string; body: Record<string, unknown> }> = [];
let down = false;
let lots: unknown[] = [];
/** Ответ «найдено» ждёт этого обещания. */
let foundGate: Promise<void> | null = null;
function serve(requests: FulfillmentRequest[], found: Partial<FulfillmentFound> = {}) {
  posts.length = 0; down = false; lots = []; foundGate = null;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === STAFF_PATH) return staffResponse();
    if (init?.method === "POST") { posts.push({ path, body: JSON.parse(String(init.body)) }); return json({ request: requests[0], requests: [], message: "Готово" }); }
    if (down) throw new TypeError("Failed to fetch");
    if (/^\/api\/issues(\?starts=1)?$/.test(path)) return json({ requests, next_cursor: null });
    if (path === "/api/issues/lots") return json({ lots });
    if (path.startsWith("/api/issues/found?")) return json({ projects: {} });
    if (path.endsWith("/found") && foundGate) await foundGate;
    if (path.endsWith("/found")) return json({ project: "", positions: [], items: [], counts: {}, ...found });
    throw new Error(`Unexpected request: ${path}`);
  });
}
const open = (search: string) => { window.history.replaceState({}, "", search); render(<FulfillmentPage principal={principal} mode="all" />); };
const item = (key: string, extra: Partial<FulfillmentFoundItem>): FulfillmentFoundItem => ({
  key, article: `A-${key}`, name: `Деталь ${key}`, unit: "шт", need: "4", taken: "0", waiting: "4", take: "0", group: "absent", note: "", match: "",
  kbs: [{ request_id: "1", kb: "КБ1", need: "4", taken: "0", waiting: "4", take: "0" }], lots: [], line_ids: [key], picked_ids: [], ...extra,
});
const lookalikeLot = { lot_id: "l", grn: "PPM.26.000005", package: "", free: "20", place: "3A2", warehouse: "ЦАР", match: "fuzzy-article" };

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(2026, 11, 8, 12, 0));
  window.localStorage.removeItem("erp.fulfillment.view");
});
afterEach(() => { vi.useRealTimers(); cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); window.localStorage.removeItem("erp.fulfillment.view"); window.history.replaceState({}, "", "/"); });

// ---- ссылка на заявку ----------------------------------------------------------------------------------------------------

it("«?section=kitting&q=<№>&request=<id>» opens that request's window on its КБ and leaves the board searched; closing drops the id from the address", async () => {
  serve([kit("1", "728К.1", "КБ1", "Новая", [line("a")]), kit("2", "728К.1", "КБ2", "Новая", [line("b")]), kit("3", "730К.1", "КБ1", "Новая", [line("c")])]);
  open("/?section=kitting&q=REQ.26.0000002&request=2");
  const dialog = await screen.findByRole("dialog", { name: "728К.1" });
  expect(within(dialog).getByRole("tab", { name: /^КБ2/ })).toHaveAttribute("aria-selected", "true");
  expect(within(dialog).getByText("REQ.26.0000002")).toBeInTheDocument();
  expect(window.location.search).toContain("request=2");  // F5 открывает то же окно
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(window.location.search).toBe("?section=kitting&q=REQ.26.0000002");
  expect(screen.getByRole("searchbox", { name: "Поиск по доске или скан ГРН" })).toHaveValue("REQ.26.0000002");
  expect(screen.queryByRole("button", { name: /^Открыть 730К\.1/ })).not.toBeInTheDocument();
});

it("the link reaches a cancelled request too (its own window), an unknown id says so and keeps the search", async () => {
  serve([kit("1", "728К.1", "КБ1", "Новая", [line("a")]), kit("2", "728К.1", "КБ2", "Отменена", [line("b")])]);
  open("/?section=kitting&request=2");
  const dialog = await screen.findByRole("dialog", { name: "REQ.26.0000002" });
  expect(within(dialog).queryByRole("tablist", { name: "Заявки проекта" })).not.toBeInTheDocument();
  cleanup();
  open("/?section=kitting&q=REQ.26.0009999&request=gone");
  expect(await screen.findByRole("alert")).toHaveTextContent("Заявка REQ.26.0009999 не найдена — возможно, её удалили.");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  await waitFor(() => expect(window.location.search).toBe("?section=kitting&q=REQ.26.0009999"));  // адрес чистит эффект после отрисовки
});

it("a link followed while the screen is already open (popstate) opens its request; the table is searched by `q` as well", async () => {
  serve([kit("1", "728К.1", "КБ1", "Новая", [line("a")]), kit("2", "730К.1", "КБ1", "Новая", [line("b")])]);
  window.localStorage.setItem("erp.fulfillment.view", "table");
  open("/?section=kitting&q=728К.1");
  expect(await screen.findByText("REQ.26.0000001")).toBeInTheDocument();
  expect(screen.queryByText("REQ.26.0000002")).not.toBeInTheDocument();
  window.history.pushState({}, "", "/?section=kitting&q=REQ.26.0000002&request=2");
  window.dispatchEvent(new PopStateEvent("popstate"));
  expect(await screen.findByRole("dialog", { name: "730К.1" })).toBeInTheDocument();
});

// ---- предупреждение в «Берём» ---------------------------------------------------------------------------------------------

it("narrow screen: the doubt stands inside «Берём» under the button, «Осталось» and «ГРН» come before the КБ; the wide screen keeps its order and «Примечание»", () => {
  const request = kit("1", "728К.1", "КБ1", "Новая", [line("x"), line("y")]);
  const found = { project: "728К.1", positions: [], counts: { found: 0, similar: 1, absent: 1, picked: 0, total: 2 },
    items: [item("x", { group: "similar", note: "похожий артикул", match: "fuzzy-article", lots: [lookalikeLot] }), item("y", {})] } as FulfillmentFound;
  const heads = () => screen.getAllByRole("columnheader").map((head) => head.textContent).filter(Boolean);
  const table = <KitTable project="728К.1" requests={[request]} found={found} lots={[]} busy={false} canEdit run={() => {}} />;
  const view = render(table);
  expect(heads()).toEqual(["Место", "Набрано", "Позиция", "Артикул КД", "КБ1", "Нужно", "Взято", "Осталось", "Ед.", "ГРН", "На месте", "Примечание", "Берём"]);
  view.unmount();
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query.startsWith("(max-width"), media: query, addEventListener: () => {}, removeEventListener: () => {} }));
  render(table);
  expect(heads()).toEqual(["Место", "Набрано", "Позиция", "Осталось", "ГРН", "КБ1", "Нужно", "Взято", "На месте", "Артикул КД", "Берём"]);
  const take = screen.getByRole("button", { name: "Выбрать партию: Деталь x" }).closest("td")!;
  expect(take).toHaveClass("kit-take");
  expect(take).toHaveTextContent("похожий артикул — проверьте");
});

it("a lookalike keeps its doubt when the server's note names only the shortage (part of the position is taken)", () => {
  const request = kit("1", "728К.1", "КБ1", "Недоукомплектован", [bound("x"), line("y")]);
  const [row] = kitRows({ project: "", positions: [], counts: {} as FulfillmentFound["counts"], items: [item("x", { group: "similar", need: "8", taken: "4", waiting: "4",
    note: "не хватает: КБ1 — 4 шт", match: "fuzzy-article", lots: [lookalikeLot], line_ids: ["y"], picked_ids: ["x"], kbs: [{ request_id: "1", kb: "КБ1", need: "8", taken: "4", waiting: "4", take: "0" }] })] }, [request]);
  expect(row).toMatchObject({ check: "похожий артикул — проверьте", rest: "не хватает 4 шт", note: "похожий артикул — проверьте · не хватает 4 шт" });
});

it("a merged row taken in part says «частично»; the window counts positions like the board card", async () => {
  const requests = [kit("1", "728К.1", "КБ1", "Недоукомплектован", [bound("x")]), kit("2", "728К.1", "КБ2", "Недоукомплектован", [line("y", { article: "A-x", name: "Деталь x" })])];
  serve(requests, { items: [item("x", { need: "8", taken: "4", waiting: "4", line_ids: ["y"], picked_ids: ["x"], kbs: [
    { request_id: "1", kb: "КБ1", need: "4", taken: "4", waiting: "0", take: "0" }, { request_id: "2", kb: "КБ2", need: "4", taken: "0", waiting: "4", take: "0" }] })] });
  open("/?section=kitting");
  const card = (await screen.findByRole("button", { name: /^Открыть 728К\.1/ })).closest("article")!;
  expect(card).toHaveTextContent("набрано 1 из 2 поз.");
  fireEvent.click(within(card).getByRole("button", { name: /^Открыть/ }));
  const dialog = await screen.findByRole("dialog", { name: "728К.1" });
  expect(dialog).toHaveTextContent("набрано 1 из 2 поз. по всем КБ");
  expect(await within(dialog).findByText("частично")).toBeInTheDocument();
});

// ---- главная кнопка по состоянию ------------------------------------------------------------------------------------------

it("the footer's main button follows the state: передать к выдаче → выдать; the question is an ERP window with a verb", async () => {
  const native = vi.spyOn(window, "confirm");
  serve([kit("1", "728К.1", "КБ1", "Недоукомплектован", [bound("x")]), kit("2", "728К.1", "КБ2", "Укомплектован", [bound("y")])]);
  open("/?section=kitting");
  fireEvent.click((await screen.findAllByRole("button", { name: /^Открыть 728К\.1/ }))[0]);
  const dialog = await screen.findByRole("dialog", { name: "728К.1" });
  const main = await within(dialog).findByRole("button", { name: "Передать к выдаче: КБ1" });
  expect(main).toHaveClass("primary");
  expect(within(dialog).getByRole("button", { name: "Выдать: КБ2 · 1 поз." })).toHaveClass("secondary");
  expect(within(dialog).queryByRole("button", { name: /^Взять отмеченные/ })).not.toBeInTheDocument();
  fireEvent.click(main);
  const asked = await screen.findByRole("dialog", { name: "Передать к выдаче: КБ1?" });
  fireEvent.click(within(asked).getByRole("button", { name: "Отмена" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Передать к выдаче: КБ1?" })).not.toBeInTheDocument());
  expect(posts).toEqual([]);
  fireEvent.click(main);
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Передать к выдаче: КБ1?" })).getByRole("button", { name: "Передать к выдаче" }));
  await waitFor(() => expect(posts.map((post) => post.path)).toEqual(["/api/issues/1/complete"]));
  expect(native).not.toHaveBeenCalled();
});

it("a line's main action follows what the stock holds; «нет на складе» is said only once it is marked", async () => {
  serve([kit("1", "728К.1", "КБ1", "Новая", [line("x"), line("y"), line("z")])], { positions: [
    { line_id: "x", request_id: "1", kb: "КБ1", article: "", name: "", unit: "шт", need: "4", group: "found", lots: [{ ...lookalikeLot, grn: "PPM.26.000001", place: "1F4", match: "exact" }] },
    { line_id: "y", request_id: "1", kb: "КБ1", article: "", name: "", unit: "шт", need: "4", group: "similar", note: "похожий артикул", lots: [lookalikeLot] },
    { line_id: "z", request_id: "1", kb: "КБ1", article: "", name: "", unit: "шт", need: "4", group: "absent", lots: [] }] });
  open("/?section=kitting&request=1");
  const dialog = await screen.findByRole("dialog", { name: "728К.1" });
  const row = async (name: string) => (await within(dialog).findByText(name)).closest("tr") as HTMLElement;
  const buttons = (of: HTMLElement) => within(of).getAllByRole("button").map((button) => button.textContent);
  expect(await within(dialog).findByText("не найдено на складе")).toBeInTheDocument();
  expect(within(dialog).queryByText(/поставки/)).not.toBeInTheDocument();
  expect(buttons(await row("Деталь x"))).toEqual(["Взять PPM.26.000001", "⋯"]);
  expect(buttons(await row("Деталь y"))).toEqual(["Выбрать…", "⋯"]);
  expect(await row("Деталь y")).toHaveTextContent("похожий артикул — проверьте: PPM.26.000005");
  expect(buttons(await row("Деталь z"))).toEqual(["Есть, не заведено…", "⋯"]);  // то же, что в «Весь заказ» (KIT-19)
  fireEvent.click(within(await row("Деталь z")).getByRole("button", { name: /^Ещё действия/ }));
  expect((await screen.findAllByRole("menuitem")).map((entry) => entry.textContent)).toEqual(["Выбрать ГРН…", "Нет на складе", "Исправить единицу позиции…"]);
});

it.each([["окно заявки", { project: "", purpose: "728К.1 / КБ1" }], ["вкладка КБ проекта", {}]])("%s: until the stock answers for THIS version the main key is off — a press can never land on the key that takes its place", async (_name, extra) => {
  const absent: Partial<FulfillmentFound> = { positions: [{ line_id: "z", request_id: "1", kb: "КБ1", article: "", name: "", unit: "шт", need: "4", group: "absent", lots: [] }] };
  const requests = [kit("1", "728К.1", "КБ1", "Новая", [line("z")], extra)];
  serve(requests, absent);
  let answer = () => {};
  const hold = () => { foundGate = new Promise((resolve) => { answer = resolve; }); };
  hold();
  open("/?section=kitting&request=1");
  const dialog = await screen.findByRole("dialog");
  const key = async (name: string) => within(dialog).findByRole("button", { name });
  expect(await key("ищем на складе…")).toBeDisabled();
  expect(within(dialog).getByRole("button", { name: "Ещё действия: Деталь z" })).toBeDisabled();
  expect(within(dialog).queryByRole("button", { name: "Есть, не заведено…" })).not.toBeInTheDocument();
  answer();
  const mark = await key("Есть, не заведено…");
  expect(mark).toBeEnabled();
  expect(within(dialog).getByRole("button", { name: "Ещё действия: Деталь z" })).toBeEnabled();
  // Действие подняло версию заявки: снова ждём ответа, прежний не в счёт.
  hold();
  requests[0] = { ...requests[0], version: 4 };
  fireEvent.click(mark);
  fireEvent.click(await screen.findByRole("button", { name: "Отметить" }));
  expect(await key("ищем на складе…")).toBeDisabled();
  expect(within(dialog).queryByRole("button", { name: "Есть, не заведено…" })).not.toBeInTheDocument();
  answer();
  expect(await key("Есть, не заведено…")).toBeEnabled();
  expect(posts).toHaveLength(1);
});

// ---- таблица --------------------------------------------------------------------------------------------------------------

it("the table: nearest deadline first, closed last; the next step in the row; the project is not repeated in «Назначение»", async () => {
  window.localStorage.setItem("erp.fulfillment.view", "table");
  serve([kit("1", "614К.1", "КБ1", "Готово", [line("a", { issued: "4", lot })], { deadline: "2026-12-01", at_closed: "2026-12-07T08:00:00+01:00" }),
    kit("2", "728К.1", "КБ1", "Новая", [line("b")], { deadline: "2027-01-20" }), kit("3", "730К.1", "КБ2", "Укомплектован", [bound("c")], { deadline: "2026-12-09" })]);
  open("/?section=kitting");
  await screen.findByText("REQ.26.0000003");
  const rows = screen.getAllByRole("row").filter((row) => /REQ\./.test(row.textContent ?? ""));
  expect(rows.map((row) => /REQ\.26\.\d{7}/.exec(row.textContent ?? "")![0])).toEqual(["REQ.26.0000003", "REQ.26.0000002", "REQ.26.0000001"]);
  expect(within(rows[0]).getByText("КБ2 · Жгут питания")).toBeInTheDocument();
  expect(within(rows[0]).getByText("09.12")).toBeInTheDocument();
  expect(within(rows[1]).getByText("20.01.2027")).toBeInTheDocument();
  expect(within(rows[1]).getByRole("button", { name: "Набрать… 728К.1 · КБ1" })).toBeInTheDocument();
  fireEvent.click(within(rows[0]).getByRole("button", { name: "Выдать в цех… 730К.1 · КБ2" }));
  expect(await screen.findByRole("dialog", { name: "Выдать в цех · 730К.1 · КБ2" })).toBeInTheDocument();
});

// ---- доска ----------------------------------------------------------------------------------------------------------------

it("«Ждёт поставки»: the first missing items and one line about the unknown dates; a known date stays at its item", async () => {
  const absent = (id: string, extra = {}) => line(id, { absent_at: "2026-12-05T08:00:00+01:00", absent_by: "Кладовщик", ...extra });
  serve([kit("1", "728К.1", "КБ1", "Недоукомплектован", [bound("0"), absent("1", { arrival: { date: "2026-12-20", kind: "expected", overdue: false, source: "заказ 5" } }), absent("2"), absent("3"), absent("4")])]);
  open("/?section=kitting");
  const column = await screen.findByRole("region", { name: "Ждёт поставки" });
  expect(await within(column).findByText("Деталь 1")).toBeInTheDocument();
  expect(within(column).getByText("приход ~20.12")).toBeInTheDocument();
  expect(within(column).getByText("Деталь 2")).toBeInTheDocument();
  expect(within(column).queryByText("Деталь 3")).not.toBeInTheDocument();
  expect(within(column).getByText("ещё 2 · срок не известен: 3 поз.")).toBeInTheDocument();
});

it("laptop: «Закрыто» is a link that opens the column; a search that finds only a closed request shows it by itself", async () => {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: query === "(max-width: 1500px)", media: query, addEventListener: () => {}, removeEventListener: () => {} }));
  serve([kit("1", "728К.1", "КБ1", "Новая", [line("a")]), kit("2", "614К.1", "КБ1", "КБ Выдана", [line("b", { issued: "4", lot })])]);
  open("/?section=kitting");
  const link = await screen.findByRole("button", { name: "Закрыто 1" });
  expect(screen.queryByRole("region", { name: "Закрыто" })).not.toBeInTheDocument();
  fireEvent.click(link);
  expect(screen.getByRole("region", { name: "Закрыто" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Скрыть закрытые" }));
  fireEvent.change(screen.getByRole("searchbox", { name: "Поиск по доске или скан ГРН" }), { target: { value: "614К.1" } });
  expect(within(screen.getByRole("region", { name: "Закрыто" })).getByRole("button", { name: /^Открыть 614К\.1/ })).toBeInTheDocument();
});

it("a failed first load says so with «Повторить» and no «заявок нет»; the retry fills the board", async () => {
  serve([kit("1", "728К.1", "КБ1", "Новая", [line("a")])]);
  down = true;
  open("/?section=kitting");
  const retry = await screen.findByRole("button", { name: "Повторить" });
  expect(screen.getByRole("alert")).toHaveTextContent("Нет связи с ERP");
  expect(screen.queryByRole("region", { name: "Не начата" })).not.toBeInTheDocument();
  down = false;
  fireEvent.click(retry);
  expect(await screen.findByRole("button", { name: /^Открыть 728К\.1/ })).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

// ---- введённое не теряется ------------------------------------------------------------------------------------------------

it("«Новая заявка», «Довыдать» and a box still on its way to the reserve ask before they close; an untouched window closes at once", async () => {
  serve([kit("1", "728К.1", "КБ1", "КБ Выдана", [line("a", { issued: "4", lot })]), kit("2", "730К.1", "КБ1", "Новая", [line("x")])],
    { items: [item("x", { group: "found", take: "4", match: "exact", lots: [{ ...lookalikeLot, grn: "PPM.26.000001", match: "exact" }], kbs: [{ request_id: "2", kb: "КБ1", need: "4", taken: "0", waiting: "4", take: "4" }] })] });
  open("/?section=kitting");
  const escape = (dialog: HTMLElement) => fireEvent.keyDown(dialog, { key: "Escape" });
  const stay = async () => fireEvent.click(within(await screen.findByRole("dialog", { name: "Закрыть без сохранения?" })).getByRole("button", { name: "Остаться" }));

  fireEvent.click(await screen.findByRole("button", { name: "+ Заявка" }));
  escape(await screen.findByRole("dialog", { name: "Новая заявка на комплектацию" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  fireEvent.click(screen.getByRole("button", { name: "+ Заявка" }));
  const create = await screen.findByRole("dialog", { name: "Новая заявка на комплектацию" });
  fireEvent.change(within(create).getByLabelText("Назначение"), { target: { value: "48К.13" } });
  escape(create);
  await stay();
  expect(within(create).getByLabelText("Назначение")).toHaveValue("48К.13");
  fireEvent.click(within(create).getByRole("button", { name: "Отмена" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Закрыть без сохранения?" })).getByRole("button", { name: "Закрыть без сохранения" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

  fireEvent.click(screen.getByRole("button", { name: /^Открыть 728К\.1/ }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "728К.1" })).getByRole("tab", { name: /^КБ1/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Довыдать…" }));
  const extra = await screen.findByRole("dialog", { name: "Довыдать · 728К.1 · КБ1" });
  fireEvent.change(within(extra).getByLabelText("Причина довыдачи"), { target: { value: "брак" } });
  fireEvent.click(within(extra).getByRole("button", { name: "Закрыть" }));
  await stay();
  expect(within(extra).getByLabelText("Причина довыдачи")).toHaveValue("брак");
  fireEvent.click(within(extra).getByRole("button", { name: "Отмена" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Закрыть без сохранения?" })).getByRole("button", { name: "Закрыть без сохранения" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "728К.1" })).getByRole("button", { name: "Закрыть" }));

  // Окно набора: коробка, которую сервер ещё ставит в резерв, — не законченное дело; поставлена — окно закрывается сразу.
  let release = () => {};
  const base = vi.mocked(globalThis.fetch).getMockImplementation()!;
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
    if (!String(input).endsWith("/scan-grn")) return base(input, init);
    await new Promise<void>((resolve) => { release = resolve; });
    return json({ message: "PPM.26.000001 → 730К.1 КБ1: 4 шт", project: "730К.1", grn: "PPM.26.000001", article: "A-x", name: "Деталь x", unit: "шт", versions: {}, bindings: [], scan_id: "s" });
  });
  fireEvent.click(await screen.findByRole("button", { name: /^Открыть 730К\.1/ }));
  const pick = await screen.findByRole("dialog", { name: "730К.1" });
  const field = await within(pick).findByRole("searchbox", { name: "Скан ГРН или поиск по набору" });
  fireEvent.change(field, { target: { value: "PPM.26.000001" } });
  fireEvent.submit(field);
  expect(await within(pick).findByText("Ставлю в резерв: PPM.26.000001")).toBeInTheDocument();
  escape(pick);
  await stay();
  release();
  expect(await within(pick).findByText("PPM.26.000001 → 730К.1 КБ1: 4 шт")).toBeInTheDocument();
  await waitFor(() => expect(within(pick).queryByText(/^Ставлю в резерв/)).not.toBeInTheDocument());
  escape(pick);
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
});

// ---- «Новая заявка»: вписанное, но не добавленное -------------------------------------------------------------------------

const stockLot = (id: string, warehouse: string, name: string, available: string) => ({ id, warehouse, grn: `PPM.26.00000${id}`, package: "", article: "", name, unit: "м", storage_location: `1F${id}`, available });
async function openCreate() {
  serve([]);
  lots = [stockLot("1", "ЦАР", "Провод", "100"), stockLot("2", "ЦАР", "Кабель", "50"), stockLot("3", "ЖУК", "Провод", "30")];
  open("/?section=kitting");
  await waitFor(() => expect(screen.queryByText("Загружаю…")).not.toBeInTheDocument());
  fireEvent.click(screen.getByRole("button", { name: "+ Заявка" }));
  const form = await screen.findByRole("form", { name: "Новая заявка на комплектацию" });
  const type = (label: string, value: string) => fireEvent.change(within(form).getByLabelText(label), { target: { value } });
  type("Назначение", "48К.13"); type("Дедлайн", "2026-12-20");
  type("Сколько: Кабель", "5");
  fireEvent.click(within(form).getByRole("button", { name: "Добавить: Кабель" }));
  type("Сколько: Провод", "12,5");
  type("Склад", "ЖУК");
  expect(within(form).getByLabelText("Сколько: Провод")).toHaveValue("");  // число осталось на своём складе
  type("Сколько: Провод", "40");
  return form;
}
const lines = () => (posts[0].body.lines as Array<{ name: string; requirement: string; lot_id?: string }>).map((item) => [item.name, item.requirement, item.lot_id]);

it("«Новая заявка» asks before it leaves typed quantities out: «Добавить все» takes them from their own warehouses and creates nothing yet", async () => {
  const form = await openCreate();
  fireEvent.click(within(form).getByRole("button", { name: "Оформить заявку (1 поз.)" }));
  const asked = await screen.findByRole("dialog", { name: "Вписано, но не добавлено" });
  expect(asked).toHaveTextContent("Вписано, но не добавлено: 2 строки");
  expect(within(asked).getAllByRole("listitem").map((entry) => entry.textContent)).toEqual(["Провод — 12,5 м · ЦАР", "Провод — 40 м · ЖУК"]);
  expect(posts).toEqual([]);
  fireEvent.click(within(asked).getByRole("button", { name: "Добавить все" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Вписано, но не добавлено" })).not.toBeInTheDocument());
  expect(posts).toEqual([]);
  expect(within(form).getByLabelText("Сколько: Провод")).toHaveValue("");
  fireEvent.click(within(form).getByRole("button", { name: "Оформить заявку (2 поз.)" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(lines()).toEqual([["Кабель", "5", "2"], ["Провод", "12.5", "1"], ["Провод", "30", "3"], ["Провод", "10", undefined]]);
});

it("«Создать без них» creates only what was added; «Отмена» goes back with the numbers in place; not a number is named", async () => {
  const form = await openCreate();
  fireEvent.change(within(form).getByLabelText("Сколько: Провод"), { target: { value: "много" } });
  const submit = () => fireEvent.click(within(form).getByRole("button", { name: "Оформить заявку (1 поз.)" }));
  submit();
  let asked = await screen.findByRole("dialog", { name: "Вписано, но не добавлено" });
  expect(asked).toHaveTextContent("Провод — «много» — не количество · ЖУК");
  fireEvent.click(within(asked).getByRole("button", { name: "Отмена" }));
  expect(within(form).getByLabelText("Сколько: Провод")).toHaveValue("много");
  submit();
  asked = await screen.findByRole("dialog", { name: "Вписано, но не добавлено" });
  fireEvent.click(within(asked).getByRole("button", { name: "Создать без них" }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(lines()).toEqual([["Кабель", "5", "2"]]);
});

it("«Заявка по расчёту»: Enter picks only from the link field, not from «Назначение» or «Дедлайн»", async () => {
  serve([]);
  open("/?section=kitting");
  fireEvent.click(await screen.findByRole("button", { name: "Заявка по расчёту" }));
  const url = screen.getByLabelText("Ссылка на расчёт");
  fireEvent.change(url, { target: { value: "https://docs.google.com/spreadsheets/d/X/edit" } });
  expect(url.closest("form")).toBeNull();  // неявной отправки формы по Enter нет ни из одного поля
  for (const label of ["Назначение по расчёту", "Дедлайн по расчёту"]) fireEvent.keyDown(screen.getByLabelText(label), { key: "Enter" });
  expect(posts).toEqual([]);
  fireEvent.keyDown(url, { key: "Enter" });
  await waitFor(() => expect(posts.map((post) => post.path)).toEqual(["/api/issues/calc-preview"]));
});
