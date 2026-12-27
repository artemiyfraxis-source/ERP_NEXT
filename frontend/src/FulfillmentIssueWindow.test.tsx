import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { FulfillmentLine, FulfillmentRequest } from "./api";
import { FulfillmentIssueWindow, issueRows, wayOf } from "./FulfillmentIssueWindow";

/* «Выдать в цех» — одно окно выдачи (обход 26.12.2026, KIT-14): какие КБ, сколько, кому и что уходит на сервер; что спишет
   сервер, держит backend/tests/fulfillment/test_issue_one_window.py. */

const lot = (grn: string, storage_location: string, extra: object = {}) => ({ id: grn, warehouse: "ЦАР", grn, package: "", storage_location, ...extra });
const line = (id: string, extra: Partial<FulfillmentLine> = {}): FulfillmentLine => ({
  id, requirement_id: id, article: `A-${id}`, name: `Деталь ${id}`, unit: "шт", requirement: "10", reserved: "10", issued: "0",
  returned_good: "0", defective_returned: "0", defective_missing: "0", consumed: "0", lot: lot("FRX.26.0000001", "10A1"), ...extra,
});
const wire = line("w", { name: "Провод", unit: "м", lot: lot("FRX.26.0000002", "2A1", { package: "3" }) });
const kit = (kb: string, extra: Partial<FulfillmentRequest> = {}): FulfillmentRequest => ({
  id: kb, number: `REQ.${kb}`, version: 3, created_at: "2026-12-01T10:00:00+01:00", requester: "Мастер", purpose: `614К.1 · ${kb} · Жгут`,
  project: "614К.1", deadline: null, status: "Укомплектован", kind: "main", handout_location: null, return_location: null, fully_reserved: true,
  lines: [wire], ...extra,
});
const portionKit = (kb = "КБ1", extra: Partial<FulfillmentRequest> = {}) => kit(kb, { kb_quantity: 20, pieces_issued: 0, pieces_covered: 20, ...extra });
const STAFF = [
  { id: "office", name: "Абрамова О.", department: "Бухгалтерия" },
  { id: "smirnova", name: "Смирнова Елена", department: "Монтажный отдел" },
  { id: "volkov", name: "Волков Дмитрий", department: "Производство" },
];
const handout = (seq: number, staff_id: string | null, name: string) =>
  ({ seq, kind: "portion" as const, pieces: 5, issued_at: `2026-12-0${seq}T10:00:00+01:00`, issued_by: "Кладовщик", receiver: { staff_id, name } });

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
let posts: any[] = [];
let previews: string[] = [];
/** Ответ на выдачу: заявки после неё или отказ; `wait` держит ответ, пока его не отпустят. */
function serve(answer: () => Response | Promise<Response> = () => json({ requests: [], message: "Выдано." }), preview?: (path: string) => Promise<Response> | null) {
  posts = []; previews = [];
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/auth/people") return json({ staff: STAFF });
    if (path.includes("/portion-preview")) {
      previews.push(path);
      const own = preview?.(path);
      if (own) return own;
      const pieces = Number(new URL(path, "http://x").searchParams.get("pieces"));
      return json({ id: "r", version: 3, pieces, lines: [{ line_id: "w", article: "A-w", name: "Провод", unit: "м", quantity: String(pieces * 0.5), off_book: false, grn: "FRX.26.0000002", package: "3", storage_location: "2A1" }] });
    }
    if (init?.method === "POST" && path === "/api/issues/hand-out") { posts.push(JSON.parse(String(init.body))); return answer(); }
    throw new Error(`Unexpected request: ${path}`);
  });
}
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const calls = { close: vi.fn(), done: vi.fn(), stale: vi.fn(), lost: vi.fn() };
const windowOf = (all: FulfillmentRequest[], asked = [all[0].id], byPieces = false) =>
  <FulfillmentIssueWindow all={all} asked={asked} byPieces={byPieces} {...calls} />;
const open = (...args: Parameters<typeof windowOf>) => { Object.values(calls).forEach((spy) => spy.mockReset()); calls.stale.mockResolvedValue(true); return render(windowOf(...args)); };
const type = (field: HTMLElement, value: string) => fireEvent.change(field, { target: { value } });
const pieces = (kb = "КБ1") => screen.getByLabelText(`Выдать сейчас, шт: ${kb}`) as HTMLInputElement;
const receiver = async () => (await screen.findByLabelText("Получил")) as HTMLSelectElement;
const button = (name: string | RegExp) => screen.getByRole("button", { name });
const rowsOf = (name: string) => within(screen.getByRole("table", { name })).getAllByRole("row").slice(1).map((row) => [...row.querySelectorAll("td")].map((cell) => cell.textContent));

describe("что уходит на сервер", () => {
  const cases: Array<[string, FulfillmentRequest, boolean, string, object]> = [
    ["КБ без количества — целиком", kit("КБ1"), false, "", { kind: "whole" }],
    ["все 20 из «Выдать в цех…» — «КБ выдана»", portionKit(), false, "", { kind: "whole" }],
    ["все 20 из «Выдать на N шт…» — запись по штукам, как из прежнего окна", portionKit(), true, "", { kind: "portion", pieces: 20 }],
    ["5 из 20", portionKit(), false, "5", { kind: "portion", pieces: 5 }],
    ["последние 15 — по штукам", portionKit("КБ1", { status: "Выдана частично", pieces_issued: 5 }), false, "", { kind: "portion", pieces: 15 }],
    ["набирается, набрано на 7", portionKit("КБ1", { status: "Недоукомплектован", pieces_covered: 7, lines: [wire, line("z", { lot: null, reserved: "0" })] }), true, "", { kind: "portion", pieces: 7 }],
    ["заявка без количества набрана частью", kit("КБ1", { status: "Недоукомплектован", lines: [wire, line("z", { lot: null, reserved: "0" })] }), false, "", { kind: "picked" }],
    ["ответ прежнего сервера без «набрано на» — целиком", kit("КБ1", { kb_quantity: 20 }), false, "", { kind: "whole" }],
  ];
  it.each(cases)("%s", async (_name, request, byPieces, entered, expected) => {
    serve();
    open([request], undefined, byPieces);
    if (entered) type(pieces(), entered);
    type(await receiver(), "volkov");
    const main = screen.getAllByRole("button").at(-1)!;
    await waitFor(() => expect(main).toBeEnabled());
    fireEvent.click(main);
    await waitFor(() => expect(posts).toEqual([{ requests: [{ id: "КБ1", version: 3, ...expected }], received_by: { staff_id: "volkov", name: "Волков Дмитрий" } }]));
  });

  it("несколько КБ одним нажатием, каждая своим видом", async () => {
    serve();
    const picked = kit("КБ10", { status: "Недоукомплектован", lines: [wire, line("z", { lot: null, reserved: "0" })] });
    open([picked, portionKit(), kit("КБ2"), portionKit("КБ3", { status: "Новая", pieces_covered: 0, lines: [line("z", { lot: null, reserved: "0" })] })], ["КБ1", "КБ2"]);
    // По номеру КБ; набранная частью стоит без галочки — её рассыпать на довыдачу решает человек.
    expect(screen.getAllByRole("checkbox").map((box) => [box.getAttribute("aria-label"), (box as HTMLInputElement).checked, (box as HTMLInputElement).disabled])).toEqual([
      ["Выдать КБ1", true, false], ["Выдать КБ2", true, false], ["Выдать КБ3", false, true], ["Выдать КБ10", false, false],
    ]);
    expect(screen.queryByRole("table", { name: "В довыдачу" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Выдать КБ10"));
    expect(rowsOf("В довыдачу")).toEqual([["Деталь z", "A-z", "ждёт ГРН", "10 шт", "шт"]]);
    type(pieces(), "15");
    type(await receiver(), "volkov");
    const main = button("Выдать: КБ1 — 15 шт, КБ2, КБ10 — набранное");
    await waitFor(() => expect(main).toBeEnabled());
    // Одна партия на три КБ — одной строкой: 7,5 + 10 + 10.
    expect(rowsOf("Спишется со склада")).toEqual([["2A1 · ЦАР", "Провод", "A-w", "FRX.26.0000002", "3", "27,5 м", "м"]]);
    fireEvent.click(main);
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].requests).toEqual([{ id: "КБ1", version: 3, kind: "portion", pieces: 15 }, { id: "КБ2", version: 3, kind: "whole" }, { id: "КБ10", version: 3, kind: "picked" }]);
  });
});

it("«Спишется со склада»: по местам, «есть, не заведено» — внизу и без списания; на телефоне у каждого значения подпись", () => {
  serve();
  open([kit("КБ1", { lines: [line("a", { lot: null, reserved: "0", off_book: true } as Partial<FulfillmentLine>), line("b", { lot: lot("FRX.26.0000009", "") }), line("c"), wire] })]);
  expect(rowsOf("Спишется со склада").map((cells) => [cells[0], cells[1], cells[4], cells[5]])).toEqual([
    ["2A1 · ЦАР", "Провод", "3", "10 м"], ["10A1 · ЦАР", "Деталь c", "—", "10 шт"], ["без места · ЦАР", "Деталь b", "—", "10 шт"], ["—", "Деталь a", "—", "без списания шт"],
  ]);
  expect(screen.getByRole("heading", { name: /^Спишется со склада: 3\s*позиции · без списания: 1\s*позиция$/ })).toBeInTheDocument();
  expect(screen.getByRole("table", { name: "Спишется со склада" })).toHaveClass("fb-cards");
  expect(screen.getByText("FRX.26.0000009").closest("td")).toHaveAttribute("data-label", "ГРН");
  // Пакет партии — своим столбцом: «ГРН · 3» читалось как «из трёх партий». Пакетов нет — нет и столбца.
  expect(within(screen.getByRole("table", { name: "Спишется со склада" })).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Место", "Позиция", "Артикул КД", "ГРН", "Пакет", "Спишется", "Ед."]);
  cleanup();
  open([kit("КБ1", { lines: [line("c")] })]);
  expect(screen.queryByRole("columnheader", { name: "Пакет" })).not.toBeInTheDocument();
});

it.each(["5,5", "5.5", "1,000", ",5", "abc", "", "1 000", "0", "21"])("«%s» шт не выдаётся", async (entered) => {
  serve();
  open([portionKit("КБ1", { executor: { staff_id: "volkov", name: "Волков Дмитрий" } })]);
  expect(pieces()).toHaveAttribute("type", "text");
  expect(pieces()).toHaveAttribute("inputmode", "numeric");
  await waitFor(() => expect(button("Выдать комплект")).toBeEnabled());
  type(pieces(), entered);
  expect(pieces().value).toBe(entered);
  expect(screen.getByRole("alert")).toHaveTextContent("от 1 до 20");
  expect(button("Выдать")).toBeDisabled();
  expect(previews).toEqual([]);
  fireEvent.click(button("КБ1: все 20 шт"));
  expect(pieces().value).toBe("20");
});

it("поздний ответ на прежнее число не подменяет таблицу нового", async () => {
  let release = () => {};
  serve(undefined, (path) => path.endsWith("pieces=5") ? new Promise((resolve) => {
    release = () => resolve(json({ lines: [{ line_id: "w", article: "A-w", name: "Провод", unit: "м", quantity: "2.5", off_book: false, grn: "FRX.26.0000002", package: "3", storage_location: "2A1" }] }));
  }) : null);
  open([portionKit()]);
  type(pieces(), "5");
  await waitFor(() => expect(previews).toHaveLength(1));
  expect(screen.getByText("Считаю…")).toBeInTheDocument();
  type(pieces(), "8");
  await waitFor(() => expect(rowsOf("Спишется со склада")[0].at(-2)).toBe("4 м"));
  release();
  await new Promise((resolve) => setTimeout(resolve, 20));
  expect(rowsOf("Спишется со склада")[0].at(-2)).toBe("4 м");
});

it("не посчиталось, что спишется, — причина и «Повторить», выдать нельзя", async () => {
  let broken = true;
  serve(undefined, () => broken ? Promise.resolve(json({ detail: "Сервер занят" }, 500)) : null);
  open([portionKit("КБ1", { executor: { staff_id: "volkov", name: "Волков Дмитрий" } })]);
  type(pieces(), "5");
  expect(await screen.findByRole("alert")).toHaveTextContent("Сервер занят");
  expect(button("Выдать 5 шт")).toBeDisabled();
  broken = false;
  fireEvent.click(button("Повторить"));
  await waitFor(() => expect(button("Выдать 5 шт")).toBeEnabled());
});

async function handOut(entered: string) {
  type(pieces(), entered);
  type(await receiver(), "volkov");
  const main = button(`Выдать ${entered} шт`);
  await waitFor(() => expect(main).toBeEnabled());
  main.focus();
  fireEvent.click(main);
  fireEvent.click(main); // двойное нажатие
  expect(main).not.toHaveFocus();
}

it("после выдачи — только итог; «Выдать ещё» возвращает форму с остатком и тем же получателем", async () => {
  const after = portionKit("КБ1", { version: 4, status: "Выдана частично", pieces_issued: 5, handouts: [handout(1, "volkov", "Волков Дмитрий")] });
  serve(() => json({ requests: [after], message: "Выдано: 614К.1 · КБ1 — 5 шт (всего 5 из 20)." }));
  const view = open([portionKit()], undefined, true);
  await handOut("5");
  await screen.findByRole("table", { name: "Списано со склада" });
  expect(posts).toHaveLength(1);
  const dialog = screen.getByRole("dialog", { name: "Выдано · 614К.1 · КБ1" });
  expect(within(dialog).queryByRole("textbox")).not.toBeInTheDocument();
  expect(within(dialog).queryByRole("combobox")).not.toBeInTheDocument();
  expect(within(dialog).getAllByRole("button").map((item) => item.textContent)).toEqual(["×", "Выдать ещё", "Готово"]);
  expect(dialog).toHaveTextContent("Получил: Волков Дмитрий");
  expect(dialog).toHaveTextContent("Осталось выдать: КБ1 — 15 шт"); // из ответа, список страницы ещё прежний
  expect(rowsOf("Списано со склада")[0].at(-2)).toBe("2,5 м");
  expect(calls.done.mock.calls).toEqual([[undefined]]); // итог показывает окно, странице повторять нечего
  view.rerender(windowOf([after], undefined, true));
  view.rerender(windowOf([{ ...after }], undefined, true)); // второе перечитывание ничего не меняет
  expect(dialog).toHaveTextContent("Осталось выдать: КБ1 — 15 шт");
  fireEvent.click(button("Выдать ещё"));
  expect(pieces().value).toBe("15");
  expect((await receiver()).value).toBe("volkov");
  await waitFor(() => expect(button("Выдать 15 шт")).toBeEnabled());
  expect(posts).toHaveLength(1);
});

it("после последней части — итог без «Выдать ещё»; окно с итогом стоит, когда заявка закрылась и ушла из заказа", async () => {
  const after = portionKit("КБ1", { version: 4, status: "Готово", pieces_issued: 20 });
  serve(() => json({ requests: [after], message: "Выдано." }));
  const view = open([portionKit("КБ1", { status: "Выдана частично", pieces_issued: 5 })]);
  await handOut("15");
  await screen.findByRole("table", { name: "Списано со склада" });
  view.rerender(windowOf([after], ["КБ1"]));
  expect(screen.getByRole("dialog")).toHaveTextContent("Осталось выдать: ничего");
  expect(screen.queryByRole("button", { name: "Выдать ещё" })).not.toBeInTheDocument();
  fireEvent.click(button("Готово"));
  expect(calls.close).toHaveBeenCalled();
});

it("другой человек выдал часть, пока окно открыто: отказ, отметка снята, повтор — только после взгляда на новые числа", async () => {
  serve(() => json({ detail: "КБ1 (REQ.КБ1): заявка изменилась после загрузки — обновите экран. Ничего не выдано." }, 409));
  const view = open([portionKit()]);
  await handOut("5");
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("КБ1 (REQ.КБ1): заявка изменилась после загрузки. Ничего не выдано. Данные обновлены."));
  expect(calls.stale).toHaveBeenCalledTimes(1);
  expect(calls.lost).not.toHaveBeenCalled();
  expect(calls.done).not.toHaveBeenCalled();
  view.rerender(windowOf([portionKit("КБ1", { version: 4, status: "Выдана частично", pieces_issued: 5 })]));
  expect(screen.getByRole("status")).toHaveTextContent("614К.1 · КБ1: заявка изменилась — проверьте, сколько уже в цехе, и отметьте заново.");
  const box = screen.getByLabelText("Выдать КБ1");
  expect(box).not.toBeChecked();
  expect(button("Выдать")).toBeDisabled();
  fireEvent.click(box);
  expect(screen.queryByRole("status")).not.toBeInTheDocument();
  await waitFor(() => expect(button("Выдать 5 шт")).toBeEnabled()); // вписанное число на месте
});

it.each([
  ["Заявку или её партии меняли одновременно с вами. Ничего не выдано.", "Заявку или её партии меняли одновременно с вами. Ничего не выдано. Данные обновлены."],
  ["Заявку или её партии меняли одновременно с вами — повторите действие", "Заявку или её партии меняли одновременно с вами — повторите действие. Ничего не выдано. Данные обновлены."],
])("409 прямо говорит, что ничего не выдано: «%s»", async (detail, shown) => {
  serve(() => json({ detail }, 409));
  open([kit("КБ1")]);
  type(await receiver(), "volkov");
  fireEvent.click(button("Выдать комплект"));
  await waitFor(() => expect(screen.getByRole("alert").textContent).toBe(shown));
});

it.each([
  ["отказ 409", () => json({ detail: "КБ1 (REQ.КБ1): заявка изменилась после загрузки — обновите экран. Ничего не выдано." }, 409), /Ничего не выдано\. Список не обновился — закройте окно и откройте снова\.$/],
  ["обрыв связи", () => Promise.reject(new TypeError("Failed to fetch")), /^Результат неизвестен.* Список не обновился — закройте окно и откройте снова\.$/],
])("список не перечитался (%s): окно не говорит «данные обновлены»", async (_name, answer, shown) => {
  serve(answer);
  open([kit("КБ1")]);
  calls.stale.mockResolvedValue(false);
  type(await receiver(), "volkov");
  fireEvent.click(button("Выдать комплект"));
  await waitFor(() => expect(screen.getByRole("alert").textContent).toMatch(shown));
  expect(screen.getByRole("alert")).not.toHaveTextContent("Данные обновлены");
});

it("два отказа подряд: КБ, снятая после первого, вторым не отмечается сама", async () => {
  serve(() => json({ detail: "КБ1 (REQ.КБ1): заявка изменилась после загрузки — обновите экран. Ничего не выдано." }, 409));
  const view = open([kit("КБ1"), kit("КБ2")], ["КБ1", "КБ2"]);
  type(await receiver(), "volkov");
  fireEvent.click(button("Выдать: КБ1, КБ2"));
  await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Данные обновлены."));
  view.rerender(windowOf([kit("КБ1", { version: 4 }), kit("КБ2")], ["КБ1", "КБ2"]));
  const warned = "614К.1 · КБ1: заявка изменилась — проверьте, сколько уже в цехе, и отметьте заново.";
  const state = () => [screen.getByLabelText("Выдать КБ1"), screen.getByLabelText("Выдать КБ2")].map((box) => (box as HTMLInputElement).checked);
  expect(state()).toEqual([false, true]);
  await waitFor(() => expect(button("Выдать: КБ2")).toBeEnabled());
  fireEvent.click(button("Выдать: КБ2"));
  await waitFor(() => expect(posts).toHaveLength(2));
  await waitFor(() => expect(button("Выдать: КБ2")).toBeEnabled());
  expect(posts[1].requests).toEqual([{ id: "КБ2", version: 3, kind: "whole" }]);
  expect(state()).toEqual([false, true]);
  expect(screen.getByRole("status")).toHaveTextContent(warned);
});

it("четыре КБ и больше: кнопка называет число, а что уйдёт — строка над ней", async () => {
  serve();
  open([portionKit("КБ1"), kit("КБ2"), kit("КБ3"), kit("КБ4", { status: "Недоукомплектован", lines: [wire, line("z", { lot: null, reserved: "0" })] })], ["КБ1", "КБ2", "КБ3"]);
  type(pieces(), "15");
  expect(screen.queryByText(/^Всего:/)).not.toBeInTheDocument(); // три КБ названы в самой кнопке
  fireEvent.click(screen.getByLabelText("Выдать КБ4"));
  expect(button("Выдать: 4 КБ")).toBeInTheDocument();
  expect(screen.getByText(/^Всего:/)).toHaveTextContent("Всего: КБ1 — 15 шт, КБ2 — весь комплект, КБ3 — весь комплект, КБ4 — набранное");
});

it("выдали две КБ частью: «Выдать ещё» не отмечает ни одну", async () => {
  const after = ["КБ1", "КБ2"].map((kb) => portionKit(kb, { version: 4, status: "Выдана частично", pieces_issued: 5 }));
  serve(() => json({ requests: after, message: "Выдано." }));
  open([portionKit("КБ1"), portionKit("КБ2")], ["КБ1", "КБ2"], true);
  type(pieces("КБ1"), "5");
  type(pieces("КБ2"), "5");
  type(await receiver(), "volkov");
  await waitFor(() => expect(button("Выдать: КБ1 — 5 шт, КБ2 — 5 шт")).toBeEnabled());
  fireEvent.click(button("Выдать: КБ1 — 5 шт, КБ2 — 5 шт"));
  fireEvent.click(await screen.findByRole("button", { name: "Выдать ещё" }));
  expect(screen.getAllByRole("checkbox").map((box) => (box as HTMLInputElement).checked)).toEqual([false, false]);
  expect(button("Выдать")).toBeDisabled();
});

it("связь оборвалась, а сервер выдал: повтором ничего не уходит, окно говорит, что КБ уже выдана", async () => {
  serve(() => Promise.reject(new TypeError("Failed to fetch")));
  const view = open([kit("КБ1"), kit("КБ2")], ["КБ1"]);
  type(await receiver(), "volkov");
  fireEvent.click(button("Выдать: КБ1"));
  expect(await screen.findByRole("alert")).toHaveTextContent("Результат неизвестен");
  view.rerender(windowOf([kit("КБ1", { version: 5, status: "Готово" }), kit("КБ2")], ["КБ1"]));
  expect(screen.getByRole("status")).toHaveTextContent("614К.1 · КБ1: уже выдана.");
  expect(screen.queryByLabelText("Выдать КБ1")).not.toBeInTheDocument();
  expect(button("Выдать")).toBeDisabled();
  expect(posts).toHaveLength(1);
});

it("окно закрыли до ответа: отказ говорит страница, сама она ничего не повторяет", async () => {
  let release = () => {};
  serve(() => new Promise((resolve) => { release = () => resolve(json({ detail: "Партия FRX.26.0000002 заблокирована: требуется решение ОТК" }, 422)); }));
  const view = open([kit("КБ1")]);
  type(await receiver(), "volkov");
  fireEvent.click(button("Выдать комплект"));
  view.unmount();
  release();
  await waitFor(() => expect(calls.lost.mock.calls).toEqual([["Партия FRX.26.0000002 заблокирована: требуется решение ОТК"]]));
  expect(posts).toHaveLength(1);
});

it("окно закрыли до ответа, а выдача прошла: итог говорит страница", async () => {
  let release = () => {};
  serve(() => new Promise((resolve) => { release = () => resolve(json({ requests: [], message: "Выдано: 614К.1 · КБ1." })); }));
  const view = open([kit("КБ1")]);
  type(await receiver(), "volkov");
  fireEvent.click(button("Выдать комплект"));
  view.unmount();
  release();
  await waitFor(() => expect(calls.done.mock.calls).toEqual([["Выдано: 614К.1 · КБ1."]]));
});

it("скан, пока открыто окно, ничего не нажимает", async () => {
  serve();
  open([kit("КБ1", { executor: { staff_id: "volkov", name: "Волков Дмитрий" } })]);
  const main = button("Выдать комплект");
  await waitFor(() => expect(main).toBeEnabled());
  main.focus();
  for (const key of ["F", "R", "X", "Enter"]) fireEvent.keyDown(main, { key });
  expect(screen.getByRole("alert")).toHaveTextContent("Скан здесь не принимается");
  expect(posts).toHaveLength(0);
});

it("вписанное число держит окно: «×» спрашивает; нетронутое закрывается сразу", async () => {
  serve();
  open([portionKit()]);
  type(pieces(), "7");
  fireEvent.click(button("Закрыть"));
  expect(await screen.findByRole("dialog", { name: "Закрыть без сохранения?" })).toBeInTheDocument();
  expect(calls.close).not.toHaveBeenCalled();
  fireEvent.click(button("Остаться"));
  type(pieces(), "20");
  fireEvent.click(button("Отмена"));
  expect(calls.close).toHaveBeenCalledTimes(1);
});

it("получатель: исполнитель, потом последний по КБ, потом по заказу; чужой заказ не подставляется", async () => {
  serve();
  const own = portionKit("КБ1", { handouts: [handout(1, "volkov", "Волков Дмитрий"), handout(2, "smirnova", "Смирнова Елена")] });
  const sibling = portionKit("КБ2", { handouts: [handout(3, "volkov", "Волков Дмитрий")] });
  const foreign = portionKit("КБ3", { project: "708К.2", purpose: "708К.2 · КБ3", handouts: [handout(4, "office", "Абрамова О.")] });
  const view = open([own, sibling, foreign]);
  const select = await receiver();
  await waitFor(() => expect(select.value).toBe("smirnova"));
  expect(screen.getByText("последний получатель этого заказа")).toBeInTheDocument();
  // Перечитанный список с чужой выдачей по этой КБ не меняет фамилию под рукой.
  view.rerender(windowOf([{ ...own, version: 4, handouts: [...own.handouts!, handout(5, "volkov", "Волков Дмитрий")] }, sibling, foreign]));
  expect(select.value).toBe("smirnova");
  // Цеховые первыми, остальные — ниже.
  expect([...select.querySelectorAll("optgroup")].map((group) => group.label)).toEqual(["Цех", "Остальные сотрудники"]);
  expect([...select.options].map((option) => option.value)).toEqual(["", "smirnova", "volkov", "office", "__other__"]);
  cleanup();

  open([portionKit("КБ1", { handouts: [] }), sibling, foreign]);
  await waitFor(async () => expect((await receiver()).value).toBe("volkov")); // по КБ не выдавали — по заказу
  cleanup();

  open([portionKit("КБ1", { executor: { staff_id: "office", name: "Абрамова О." }, handouts: own.handouts })]);
  await waitFor(async () => expect((await receiver()).value).toBe("office")); // исполнитель главнее
  expect(screen.getByText("исполнитель задания")).toBeInTheDocument();
});

it("строки окна: КБ заказа по номеру, без закрытых и отменённых; заявка без проекта — одна", () => {
  const all = [kit("КБ10"), kit("КБ2"), kit("КБ1", { status: "Готово" }), kit("КБ3", { status: "Отменена" }), kit("КБ4", { project: "708К.2" }),
    kit("рем", { project: "", purpose: "Ремонт стенда" }), kit("рем2", { project: "", purpose: "Ремонт стенда" })];
  expect(issueRows(all, ["КБ10"]).map((request) => request.id)).toEqual(["КБ2", "КБ10"]);
  expect(issueRows(all, ["рем"]).map((request) => request.id)).toEqual(["рем"]);
  expect(issueRows(all, ["нет"])).toEqual([]);
  expect(wayOf(kit("КБ1", { status: "Готово" }))).toBeNull();
});
