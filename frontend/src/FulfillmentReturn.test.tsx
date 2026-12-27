import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { FulfillmentLine, FulfillmentRequest } from "./api";
import { PortionIssueWindow, typedQuantity } from "./FulfillmentPortion";
import { historyReceiver } from "./FulfillmentReceiver";
import { ReturnToStockWindow, ReturnWindow } from "./FulfillmentReturn";

/* Обход 26.12.2026, «Комплектация»: «5,5» остаётся 5,5 при любом языке браузера, в возврате только выданные партии,
   после выдачи — итог без формы, получатель — последний по этой КБ или заказу. */

const lot = { id: "lot-1", warehouse: "ЦАР", grn: "FRX.26.0000001", package: "", storage_location: "1F4" };
const line = (id: string, extra: Partial<FulfillmentLine> = {}): FulfillmentLine => ({
  id, requirement_id: id, article: `A-${id}`, name: `Деталь ${id}`, unit: "шт", requirement: "2000", reserved: "0", issued: "2000",
  returned_good: "0", defective_returned: "0", defective_missing: "0", consumed: "0", lot, ...extra,
});
const wire = (extra: Partial<FulfillmentLine> = {}) => line("w", { name: "Провод", unit: "м", ...extra });
const kit = (extra: Partial<FulfillmentRequest> = {}): FulfillmentRequest => ({
  id: "r-1", number: "REQ.26.0000001", version: 3, created_at: "2026-12-01T10:00:00+01:00", requester: "Мастер",
  purpose: "614К.1 · КБ1 · Жгут", project: "614К.1", deadline: null, status: "Готово", kind: "main", handout_location: null, return_location: null,
  fully_reserved: true, lines: [wire()], ...extra,
});

const STAFF = [
  { id: "office", name: "Абрамова О.", department: "Бухгалтерия" },
  { id: "smirnova", name: "Смирнова Елена", department: "Монтажный отдел" },
  { id: "volkov", name: "Волков Дмитрий", department: "Производство" },
];
const handout = (seq: number, staff_id: string | null, name: string, issued_at = `2026-12-0${seq}T10:00:00+01:00`) =>
  ({ seq, kind: "portion" as const, pieces: 5, issued_at, issued_by: "Кладовщик", receiver: { staff_id, name } });

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
let posts: Array<{ path: string; body: any }> = [];
function serve(after?: Partial<FulfillmentRequest>) {
  posts = [];
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/auth/people") return json({ staff: STAFF });
    if (path.includes("/portion-preview")) {
      const pieces = Number(new URL(path, "http://x").searchParams.get("pieces"));
      return json({ id: "r-1", version: 3, pieces, kb_quantity: 20, pieces_issued: 0, pieces_covered: 20, pieces_after: pieces,
        lines: [{ line_id: "w", article: "A-w", name: "Провод", unit: "м", quantity: String(pieces * 0.5), off_book: false, grn: "FRX.26.0000001", package: null, storage_location: "1F4" }] });
    }
    if (init?.method === "POST") {
      posts.push({ path, body: JSON.parse(String(init.body)) });
      const pieces = posts.at(-1)!.body.pieces;
      return json({ request: { ...kit(), ...after }, message: `Выдано на ${pieces} шт.` });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
}
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const noop = () => undefined;
const stockWindow = (request: FulfillmentRequest) => render(<ReturnToStockWindow requests={[request]} close={noop} done={noop} stale={noop} />);
const goodField = () => screen.getByLabelText("Вернуть годное Провод") as HTMLInputElement;
const submitStock = () => screen.getByRole("button", { name: "Вернуть на склад" });
const type = (field: HTMLElement, value: string) => fireEvent.change(field, { target: { value } });

describe.each(["en-US", "ru-RU"])("браузер %s", (language) => {
  const locale = () => vi.spyOn(window.navigator, "language", "get").mockReturnValue(language);

  it.each([["5,5", "5.5"], ["5.5", "5.5"], ["1 000", "1000"], ["1,000", "1"], [",5", "0.5"], ["0,000001", "0.000001"]])(
    "«Вернуть на склад»: «%s» уходит как %s", async (entered, sent) => {
      locale();
      serve();
      stockWindow(kit());
      expect(goodField()).toHaveAttribute("type", "text"); // type=number терял запятую в нерусском интерфейсе
      expect(goodField()).toHaveAttribute("inputmode", "decimal");
      type(goodField(), entered);
      expect(goodField().value).toBe(entered);
      fireEvent.click(submitStock());
      await waitFor(() => expect(posts).toHaveLength(1));
      expect(posts[0].body.lines).toEqual([{ line_id: "w", returned_good: sent, defective_returned: "0", defective_missing: "0", storage_location: null }]);
    });

  it.each(["5,5,5", "abc", "12 5", "1e3", "-1", "0,0000001"])("«Вернуть на склад»: «%s» — ошибка под полем, ничего не уходит", (entered) => {
    locale();
    serve();
    stockWindow(kit({ lines: [wire(), line("p")] }));
    type(screen.getByLabelText("Вернуть годное Деталь p"), "1"); // соседнее верное поле не открывает кнопку
    type(goodField(), entered);
    expect(goodField()).toHaveAttribute("aria-invalid", "true");
    expect(within(goodField().closest("td")!).getByRole("alert")).toBeInTheDocument();
    expect(submitStock()).toBeDisabled();
    expect(screen.getByRole("group", { name: "Проверьте перед возвратом" })).toHaveTextContent("Исправьте поля с ошибкой");
  });

  it.each(["1,5", "1.5", "1,000", ",5", "abc"])("штуки: «%s» не превращается в другое число", (entered) => {
    locale();
    serve();
    stockWindow(kit({ lines: [line("p")] }));
    const field = screen.getByLabelText("Вернуть годное Деталь p");
    expect(field).toHaveAttribute("inputmode", "numeric");
    type(field, entered);
    expect(within(field.closest("td")!).getByRole("alert")).toHaveTextContent(/цел/);
    expect(submitStock()).toBeDisabled();
  });

  it.each(["5,5", "5.5", "1,000", ",5", "abc", "", "1 000", "0"])("«Выдать на N шт»: «%s» не выдаётся", async (entered) => {
    locale();
    serve();
    render(<PortionIssueWindow requests={[kit({ status: "Укомплектован", kb_quantity: 20, pieces_issued: 0, pieces_covered: 20, executor: { staff_id: "volkov", name: "Волков Дмитрий" } })]} close={noop} done={noop} stale={noop} />);
    const field = screen.getByLabelText("Выдать сейчас") as HTMLInputElement;
    expect(field).toHaveAttribute("type", "text");
    type(field, entered);
    expect(field.value).toBe(entered);
    expect(await screen.findByRole("alert")).toHaveTextContent("от 1 до 20");
    expect(screen.getByRole("button", { name: /^Выдать на/ })).toBeDisabled();
  });
});

it("typedQuantity: пусто — 0 без ошибки; тысячи через пробел в штуках", () => {
  expect(typedQuantity("  ", false)).toEqual({ value: 0, error: "" });
  expect(typedQuantity("1 000", true)).toEqual({ value: 1000, error: "" });
});

it("«Вернуть на склад»: больше оставшегося на волос — отказ, а не подрезанное число", () => {
  serve();
  stockWindow(kit({ lines: [wire({ issued: "5" })] }));
  type(goodField(), "5,00005");
  expect(submitStock()).toBeDisabled();
});

it("«Комплект вернулся»: непонятное число не читается как «всё израсходовано»", () => {
  serve();
  render(<ReturnWindow requests={[kit({ status: "КБ Возвращена", return_location: "Р-1", lines: [wire({ issued: "10" })] })]} close={noop} done={noop} stale={noop} />);
  const field = screen.getByLabelText("Годное Провод");
  type(field, "abc");
  expect(within(field.closest("td")!).getByRole("alert")).toHaveTextContent("Введите число");
  expect(screen.getByRole("button", { name: "Провести" })).toBeDisabled();
  type(field, "5,5");
  expect(screen.getByRole("button", { name: "Провести: списать 1 поз., вернуть 1" })).toBeEnabled();
  expect(screen.getByRole("group", { name: "Проверьте перед проведением" })).toHaveTextContent("Списать в производство: 1 поз. Провод 4,5 м");
});

it("в возврате только партии, из которых выдавали", () => {
  serve();
  const second = { ...lot, id: "lot-2", grn: "PPM.26.000015" };
  stockWindow(kit({ lines: [wire({ issued: "10", lot: { ...lot, grn: "PPM.26.000013" } }), wire({ id: "w2", issued: "0", reserved: "15", lot: second })] }));
  expect(screen.getByText("A-w · PPM.26.000013")).toBeInTheDocument();
  expect(screen.queryByText(/PPM\.26\.000015|2 партии/)).not.toBeInTheDocument();
});

/* Одна позиция: сначала строка «есть, не заведено» (без партии — годное на склад с неё сервер не принимает), потом партия. */
const mixed = () => [wire({ id: "off", issued: "4", lot: null, off_book: true } as Partial<FulfillmentLine>), wire({ id: "lot", issued: "6" })];
const sentLines = () => Object.fromEntries(posts.at(-1)!.body.lines.map((item: any) => [item.line_id, [item.returned_good, item.defective_returned, item.defective_missing]]));

it.each([
  ["3", "", { lot: ["3", "0", "0"] }],
  ["3", "7", { lot: ["3", "3", "0"], off: ["0", "4", "0"] }],
  // Больше, чем выдано из партий: остаток уходит строке без партии, и отказывает сервер, — число не подрезается.
  ["8", "", { lot: ["6", "0", "0"], off: ["2", "0", "0"] }],
])("«Вернуть на склад»: годное %s и брак «%s» — сначала в строки партий", async (good, defect, expected) => {
  serve();
  stockWindow(kit({ lines: mixed() }));
  type(goodField(), good);
  type(screen.getByLabelText("Брак возвращён Провод"), defect);
  fireEvent.click(submitStock());
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(sentLines()).toEqual(expected);
});

it("брак не занимает место в партии: брак 4, затем годное 5 — всё годное уходит в партию", async () => {
  serve();
  const lines = mixed();
  const view = stockWindow(kit({ lines }));
  type(screen.getByLabelText("Брак возвращён Провод"), "4");
  fireEvent.click(submitStock());
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(sentLines()).toEqual({ off: ["0", "4", "0"] }); // только брак — в строку без партии, партию не трогаем

  view.unmount();
  stockWindow(kit({ version: 4, lines: [{ ...lines[0], defective_returned: "4" }, lines[1]] }));
  type(goodField(), "5");
  fireEvent.click(submitStock());
  await waitFor(() => expect(posts).toHaveLength(2));
  expect(sentLines()).toEqual({ lot: ["5", "0", "0"] });
});

it("«Комплект вернулся»: только брак — в строку без партии", async () => {
  serve();
  render(<ReturnWindow requests={[kit({ status: "КБ Возвращена", return_location: "Р-1", lines: mixed() })]} close={noop} done={noop} stale={noop} />);
  type(screen.getByLabelText("Брак не возвращён Провод"), "4");
  fireEvent.click(screen.getByRole("button", { name: /^Провести/ }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(sentLines()).toEqual({ off: ["0", "0", "4"], lot: ["0", "0", "0"] });
});

it("дробные доли по строкам сходятся с вписанным до 1e-6", async () => {
  serve();
  stockWindow(kit({ lines: [wire({ id: "off", issued: "0.333333", lot: null }), wire({ id: "lot", issued: "0.666667" })] }));
  type(goodField(), "0,5");
  type(screen.getByLabelText("Брак возвращён Провод"), "0,4");
  type(screen.getByLabelText("Брак не возвращён Провод"), "0,1");
  fireEvent.click(submitStock());
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(sentLines()).toEqual({ lot: ["0.5", "0.066667", "0.1"], off: ["0", "0.333333", "0"] });
});

it("«Комплект вернулся»: годное сначала в строки партий", async () => {
  serve();
  render(<ReturnWindow requests={[kit({ status: "КБ Возвращена", return_location: "Р-1", lines: mixed() })]} close={noop} done={noop} stale={noop} />);
  type(screen.getByLabelText("Годное Провод"), "3");
  fireEvent.click(screen.getByRole("button", { name: /^Провести/ }));
  await waitFor(() => expect(posts).toHaveLength(1));
  expect(sentLines()).toEqual({ lot: ["3", "0", "0"], off: ["0", "0", "0"] });
});

it("таблица возврата на телефоне — карточки: у каждого значения подпись", () => {
  serve();
  stockWindow(kit());
  expect(screen.getByRole("table", { name: "Что возвращается на склад" })).toHaveClass("fb-cards");
  expect(goodField().closest("td")).toHaveAttribute("data-label", "Вернуть годное");
});

it("«Спишется со склада» на телефоне — карточки с подписями", async () => {
  serve();
  render(<PortionIssueWindow requests={[kit({ status: "Укомплектован", kb_quantity: 20, pieces_issued: 0, pieces_covered: 20 })]} close={noop} done={noop} stale={noop} />);
  const table = screen.getByRole("table", { name: "Спишется со склада" });
  expect(table).toHaveClass("fb-cards");
  expect((await within(table).findByText("FRX.26.0000001")).closest("td")).toHaveAttribute("data-label", "ГРН / партия");
});

const portionKit = (extra: Partial<FulfillmentRequest> = {}) => kit({ status: "Укомплектован", kb_quantity: 20, pieces_issued: 0, pieces_covered: 20, ...extra });
const windowOf = (requests: FulfillmentRequest[]) => <PortionIssueWindow requests={requests} close={noop} done={noop} stale={noop} />;
const receiverSelect = async () => (await screen.findByLabelText("Получил")) as HTMLSelectElement;

async function handOut(pieces: string) {
  type(screen.getByLabelText("Выдать сейчас"), pieces);
  type(await receiverSelect(), "volkov");
  await waitFor(() => expect(screen.getByRole("button", { name: `Выдать на ${pieces} шт` })).toBeEnabled());
  const button = screen.getByRole("button", { name: `Выдать на ${pieces} шт` });
  button.focus();
  fireEvent.click(button);
  expect(button).not.toHaveFocus();
  await screen.findByRole("table", { name: "Списано со склада" });
}

it("после выдачи — только итог; «Выдать ещё» ждёт свежий список и возвращает форму с тем же получателем", async () => {
  const done = handout(1, "volkov", "Волков Дмитрий");
  const after = portionKit({ version: 4, status: "Выдана частично", pieces_issued: 5, handouts: [done] });
  serve(after);
  const view = render(windowOf([portionKit()]));
  await handOut("5");
  expect(posts[0].body).toEqual({ version: 3, pieces: 5, received_by: { staff_id: "volkov", name: "Волков Дмитрий" } });
  const dialog = screen.getByRole("dialog");
  expect(within(dialog).queryByRole("textbox")).not.toBeInTheDocument();
  expect(within(dialog).queryByRole("combobox")).not.toBeInTheDocument();
  expect(within(dialog).queryByRole("table", { name: "Спишется со склада" })).not.toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: /^Выдать на/ })).not.toBeInTheDocument();
  expect(dialog).toHaveTextContent("Получил: Волков Дмитрий");
  expect(dialog).toHaveTextContent("Осталось выдать: 15 шт");
  expect(within(within(dialog).getByRole("table", { name: "Списано со склада" })).getByText("2,5")).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "Готово" })).toBeInTheDocument();
  expect(within(dialog).getByRole("button", { name: "Выдать ещё" })).toBeDisabled(); // список ещё не перечитан
  view.rerender(windowOf([after]));
  view.rerender(windowOf([{ ...after }])); // второе перечитывание ничего не меняет
  expect(dialog).toHaveTextContent("Осталось выдать: 15 шт");
  fireEvent.click(within(dialog).getByRole("button", { name: "Выдать ещё" }));
  expect((screen.getByLabelText("Выдать сейчас") as HTMLInputElement).value).toBe("15");
  expect((await receiverSelect()).value).toBe("volkov");
  expect(posts).toHaveLength(1);
});

it("поздний ответ о выдаче не переносится на другую КБ: вкладки ждут, а пропавшая из списка КБ оставляет свой итог", async () => {
  const fetch = serve();
  const answer = fetch.getMockImplementation()!;
  let release = () => {};
  fetch.mockImplementation(async (input, init) => {
    if (init?.method === "POST") await new Promise<void>((resolve) => { release = resolve; });
    return answer(input, init);
  });
  const first = portionKit();
  const second = portionKit({ id: "r-2", purpose: "614К.1 · КБ2 · Жгут" });
  const view = render(windowOf([first, second]));
  type(screen.getByLabelText("Выдать сейчас"), "5");
  type(await receiverSelect(), "volkov");
  await waitFor(() => expect(screen.getByRole("button", { name: "Выдать на 5 шт" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Выдать на 5 шт" }));
  expect(screen.getByRole("tab", { name: "КБ2" })).toBeDisabled();
  view.rerender(windowOf([second])); // список перечитали, пока ответа нет, и КБ1 в нём уже нет
  release();
  await screen.findByRole("table", { name: "Списано со склада" });
  const dialog = screen.getByRole("dialog");
  expect(within(dialog).getByRole("heading", { level: 2 })).toHaveTextContent("Выдано · 614К.1 · КБ1");
  expect(within(dialog).queryByRole("textbox")).not.toBeInTheDocument();
  expect(within(dialog).queryByRole("button", { name: /Выдать/ })).not.toBeInTheDocument();
  expect(posts.map((post) => post.path)).toEqual(["/api/issues/r-1/issue-portion"]);
});

it("после последней части — итог без «Выдать ещё» и без «все 0»", async () => {
  const after = portionKit({ version: 4, status: "Готово", pieces_issued: 20 });
  serve(after);
  const view = render(windowOf([portionKit()]));
  await handOut("20");
  view.rerender(windowOf([after]));
  const dialog = screen.getByRole("dialog");
  expect(dialog).toHaveTextContent("Осталось выдать: 0 шт");
  expect(within(dialog).queryByRole("button", { name: "Выдать ещё" })).not.toBeInTheDocument();
  expect(dialog).not.toHaveTextContent(/все 0|Введите, на сколько/);
});

it("получатель: исполнитель, потом последний по КБ, потом по заказу; чужой заказ не подставляется", async () => {
  serve();
  const own = portionKit({ handouts: [handout(1, "volkov", "Волков Дмитрий"), handout(2, "smirnova", "Смирнова Елена")] });
  const sibling = portionKit({ id: "r-2", purpose: "614К.1 · КБ2", handouts: [handout(3, "volkov", "Волков Дмитрий")] });
  const foreign = portionKit({ id: "r-3", project: "708К.2", handouts: [handout(4, "office", "Абрамова О.")] });
  const view = render(windowOf([own, sibling, foreign]));
  const select = await receiverSelect();
  await waitFor(() => expect(select.value).toBe("smirnova"));
  // Перечитанный список с чужой выдачей по этой КБ не меняет фамилию под рукой.
  view.rerender(windowOf([{ ...own, version: 4, handouts: [...own.handouts!, handout(5, "volkov", "Волков Дмитрий")] }, sibling, foreign]));
  expect(select.value).toBe("smirnova");
  // Цеховые первыми, остальные — ниже.
  expect([...select.querySelectorAll("optgroup")].map((group) => group.label)).toEqual(["Цех", "Остальные сотрудники"]);
  expect([...select.options].map((option) => option.value)).toEqual(["", "smirnova", "volkov", "office", "__other__"]);
  cleanup();

  const fresh = portionKit({ handouts: [] });
  render(windowOf([fresh, sibling, foreign]));
  await waitFor(async () => expect((await receiverSelect()).value).toBe("volkov")); // по КБ не выдавали — по заказу
  cleanup();

  render(windowOf([portionKit({ executor: { staff_id: "office", name: "Абрамова О." }, handouts: own.handouts })]));
  await waitFor(async () => expect((await receiverSelect()).value).toBe("office")); // исполнитель главнее
  cleanup();

  render(windowOf([fresh, foreign]));
  expect((await receiverSelect()).value).toBe(""); // никого
});

it("historyReceiver: разные заказы, уволенный, вписанный от руки — никого", () => {
  const requests = (...handouts: ReturnType<typeof handout>[]) => [kit({ handouts })];
  expect(historyReceiver(STAFF, requests())).toBe("");
  expect(historyReceiver(STAFF, requests(handout(1, "volkov", "Волков Дмитрий"), handout(2, "gone", "Волков Дмитрий")))).toBe("");
  expect(historyReceiver(STAFF, requests(handout(1, null, "Подрядчик П.")))).toBe("");
  expect(historyReceiver(STAFF, requests(handout(1, null, "Смирнова Елена")))).toBe("smirnova");
  expect(historyReceiver(STAFF, [...requests(handout(1, "volkov", "Волков Дмитрий")), kit({ id: "x", project: "708К.2" })])).toBe("");
  // Заявка без проекта берёт только свои выдачи.
  const manual = kit({ id: "m", project: "" });
  expect(historyReceiver(STAFF, [manual], [manual, kit({ id: "n", project: "", handouts: [handout(1, "volkov", "Волков Дмитрий")] })])).toBe("");
});

it("скан, пока открыто окно выдачи или возврата, ничего не нажимает", async () => {
  serve();
  stockWindow(kit());
  type(goodField(), "1");
  submitStock().focus();
  for (const key of ["F", "R", "X", "Enter"]) fireEvent.keyDown(submitStock(), { key });
  expect(screen.getByRole("alert")).toHaveTextContent("Скан здесь не принимается");
  expect(posts).toHaveLength(0);
});

it("отказ сервера об одной позиции — под её заполненным полем, а не строкой сверху; правка поля его снимает", async () => {
  const text = "«Деталь a», возврат: штуки — целым числом, а указано 1,5";
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => String(input) === "/api/auth/people" ? json({ staff: STAFF })
    : new Response(JSON.stringify({ detail: text }), { status: 422, headers: { "Content-Type": "application/json" } }));
  stockWindow(kit({ lines: [wire(), line("a")] }));
  type(goodField(), "5,5");
  const field = screen.getByLabelText("Брак не возвращён Деталь a");
  type(field, "2");
  fireEvent.click(submitStock());
  const said = await screen.findByText(text);
  expect(said.closest("td")).toContainElement(field);
  expect(document.querySelector(".error-banner")).toBeNull();
  expect(goodField().value).toBe("5,5");
  type(field, "3");
  expect(field.closest("td")).not.toHaveTextContent("целым числом");
});
