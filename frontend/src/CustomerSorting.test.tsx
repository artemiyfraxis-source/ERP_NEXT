import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Principal } from "./api";
import { historyLines } from "./CustomerCard";
import type { Customer } from "./customersApi";
import { CustomersPage } from "./CustomersPage";

/* Разбор накопленного одним сохранением: предложения, поправки, отказ, следующий заказчик, фокус. Организации и люди выдуманы. */

const EDITOR = { name: "Менеджер", email: "m@example.test", roles: ["pm"], access_level: "pm", permissions: { shipping: "edit", projects: "view" } } as unknown as Principal;
const HOME = "г. Тула, ул. Примерная, д. 5";
const offer = (decision: string | null, why = "", more = {}) => ({ decision, why, record_id: null, value_id: null, ...more });
const value = (id: string, kind: string, text: string, proposal: unknown, more = {}) => ({
  id, kind, value: text, extra: "", uses: 1, last_project: "920К.1", last_used_at: "2026-12-24T10:00:00+01:00", decision: null, record_id: null, decided_at: null, decided_by: "", version: 1, proposal, ...more });
const address = (id: string, text: string, more = {}) => ({ id, text, consignee: "", comment: "", main: false, archived_at: null, version: 1, ...more });
const contact = (id: string, person: string, more = {}) => ({ id, person, phone: "", address_id: null, main: false, archived_at: null, version: 1, ...more });
const customer = (id: string, name: string, more = {}) => ({
  id, name, version: 3, inn: null, kpp: null, comment: "", default_terms: null, default_carrier: "", verified_at: null, verified_by: "", archived_at: null,
  names: [name], former_names: [], projects: [], shipments_count: 0, last_shipped_at: null, address_records: [], contact_records: [], unsorted: [], sorted: [], ...more }) as unknown as Customer;
const PHONE = "+7 900 555-20-01";
const TEN = [
  value("a1", "address", HOME, offer("added")), value("a2", "address", "тула примерная 5", offer("same", "тот же адрес, записан иначе", { value_id: "a1" })),
  value("a3", "address", `${HOME}, спросить на вахте`, offer(null, "похожий адрес уже есть", { value_id: "a1" })), value("a4", "address", "Самовывоз", offer("hidden", "это способ доставки")),
  value("c1", "contact", "Берёзкин Олег", offer("added"), { extra: PHONE }), value("c2", "contact", "О. Берёзкин", offer("same", "тот же телефон", { value_id: "c1" }), { extra: PHONE }),
  value("c3", "contact", "Лютикова Анна", offer(null, "телефон тот же, имя другое", { value_id: "c1" }), { extra: PHONE }), value("c4", "contact", "Клевер Пётр", offer("added")),
  value("t1", "carrier", "СДЭК", offer("added")), value("t2", "carrier", "Деловые линии", offer("hidden", "ТК по умолчанию — СДЭК")),
];
const BIRCH = customer("b", "ООО «Берёзка»", { unsorted: TEN });
const VEGA = customer("v", "ООО «Вега»", { unsorted: [value("x1", "address", "г. Клин, ул. Опытная, д. 14", offer("added"))] });
const DAISY = customer("r", "ООО «Ромашка»", { inn: "7700000016", projects: ["950К.10", "950К.2", "950К.1"],
  address_records: [address("r1", HOME, { main: true }), address("r2", "г. Клин, ул. Старая, д. 3"), address("r3", "г. Тверь, ул. Новая, д. 9")], contact_records: [contact("p1", "Иванов Иван", { main: true }), contact("p2", "Петров Пётр")],
  former_names: [{ name: "Приборы", projects: ["929К.1"] }] });
const EMPTY = customer("e", "ООО «Лютик»");

type Call = { url: string; method: string; body: Record<string, unknown> };
let calls: Call[] = [];
let cards: Record<string, Customer> = {};
let answer: (call: Call) => Response | Promise<Response> | undefined = () => undefined;
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const URL_ = "/api/shipping/customers";
const writes = () => calls.filter((call) => call.method !== "GET");
const toSort = (call: Call) => call.url.endsWith("/values/sort");
const sorted = (row: Customer) => ({ ...row, unsorted: [] }) as Customer;

beforeEach(() => {
  localStorage.clear(); vi.stubGlobal("innerWidth", 1920);
  calls = []; cards = { b: BIRCH, v: VEGA, r: DAISY, e: EMPTY }; answer = () => undefined;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const call = { url: String(input), method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : {} };
    calls.push(call);
    const own = await answer(call);
    if (own) return own;
    if (call.url === `${URL_}?archived=true`) return json({ customers: Object.values(cards) });
    if (call.url === `${URL_}/unsorted`) return json({ total: Object.keys(cards).length, customers: Object.values(cards).filter((row) => row.unsorted.length).map((row) => ({ id: row.id, name: row.name, unsorted: row.unsorted.length })) });
    const id = call.url.slice(URL_.length + 1).split("/")[0];
    if (toSort(call)) cards[id] = sorted(cards[id]);
    return cards[id] ? json({ customer: cards[id], notice: null }) : json({ detail: "Не найдено" }, 404);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const open = async (id: string) => {
  window.history.replaceState({}, "", `/?section=customers&customer=${id}`);
  render(<CustomersPage principal={EDITOR} />);
  const card = await screen.findByRole("dialog", { name: `Заказчик ${cards[id].name}` });
  await within(card).findByText("ИНН");
  return card;
};
const group = (card: HTMLElement, text: string) => within(card).getByRole("radiogroup", { name: `Решение: ${text}` });
const decide = (card: HTMLElement, text: string, decision: string) => fireEvent.click(within(group(card, text)).getByRole("radio", { name: decision }));
const chosen = (card: HTMLElement, text: string) => within(group(card, text)).queryAllByRole("radio").find((item) => item.getAttribute("aria-checked") === "true")?.textContent ?? null;
const button = (card: HTMLElement, name: string | RegExp) => within(card).getByRole("button", { name });
const rowOf = (card: HTMLElement, text: string) => group(card, text).closest("tr")!;

describe("предложения и одно сохранение", () => {
  it("десять значений: решения предложены, запрос один, до него ничего не записано", async () => {
    const card = await open("b");
    expect(["Берёзкин Олег, " + PHONE, "О. Берёзкин, " + PHONE, "Самовывоз", "СДЭК", "Деловые линии", `${HOME}, спросить на вахте`].map((text) => chosen(card, text)))
      .toEqual(["Добавить", "То же, что", "Убрать", "По умолчанию", "Убрать", null]);
    expect(rowOf(card, HOME)).toHaveTextContent("станет основным");
    expect(rowOf(card, "тула примерная 5")).toHaveTextContent(`${HOME} — тот же адрес, записан иначе`);
    expect(rowOf(card, `${HOME}, спросить на вахте`)).toHaveTextContent(`Решите сами: похожий адрес уже есть — ${HOME}`);
    expect(rowOf(card, HOME)).toHaveTextContent("24.12.2026");
    expect(within(card).getByText("Без решения: 2 · ещё заказчиков с неразобранным: 1 из 4")).toBeInTheDocument();
    expect(card.querySelectorAll(".primary")).toHaveLength(1);
    expect(writes()).toEqual([]);
    fireEvent.click(button(card, "Сохранить разбор · 8"));
    expect(await within(card).findByText("Разобрано: 8, без решения осталось 2")).toBeInTheDocument();
    expect(writes()).toEqual([{ url: `${URL_}/b/values/sort`, method: "POST", body: { decisions: [
      { value_id: "a1", version: 1, decision: "added", address: { main: true } }, { value_id: "a2", version: 1, decision: "same", as_value: "a1" }, { value_id: "a4", version: 1, decision: "hidden" },
      { value_id: "c1", version: 1, decision: "added", contact: { main: true } }, { value_id: "c2", version: 1, decision: "same", as_value: "c1" }, { value_id: "c4", version: 1, decision: "added" },
      { value_id: "t1", version: 1, decision: "added" }, { value_id: "t2", version: 1, decision: "hidden" }] } }]);
    expect(screen.getByRole("dialog", { name: "Заказчик ООО «Берёзка»" })).toBeInTheDocument();
  });

  it("поправки: основная переходит к следующему, отнесённое к убранному снова ждёт решения, ТК по умолчанию одна, повторное нажатие снимает решение", async () => {
    const card = await open("b");
    decide(card, HOME, "Убрать");
    expect(rowOf(card, "тула примерная 5")).toHaveTextContent("запись, к которой его отнесли, не добавляется");
    decide(card, "тула примерная 5", "Добавить");
    expect(rowOf(card, "тула примерная 5")).toHaveTextContent("станет основным");
    decide(card, "Деловые линии", "По умолчанию");
    expect([chosen(card, "СДЭК"), chosen(card, "Деловые линии")]).toEqual(["Убрать", "По умолчанию"]);
    expect(rowOf(card, "СДЭК")).toHaveTextContent("ТК по умолчанию — Деловые линии");
    decide(card, "Клевер Пётр", "Добавить");
    expect(chosen(card, "Клевер Пётр")).toBeNull();
    expect(within(group(card, "Самовывоз")).getByRole("radio", { name: "Добавить" })).toBeDisabled();
    fireEvent.click(button(card, /^Сохранить разбор/));
    await waitFor(() => expect(writes()).toHaveLength(1));
    const sent = writes()[0].body.decisions as Array<Record<string, unknown>>;
    expect(sent.find((item) => item.value_id === "a2")).toEqual({ value_id: "a2", version: 1, decision: "added", address: { main: true } });
    expect(sent.some((item) => item.value_id === "c4" || item.value_id === "a3")).toBe(false);
  });

  it("«То же, что» с похожим — сразу к нему; без похожего — выбор записи, и только «Сохранить разбор» пишет", async () => {
    cards.r = { ...DAISY, unsorted: [value("u1", "address", "вход со двора", offer(null, "в адресе нет номера дома")), value("u2", "address", "клин старая 3", offer("same", "", { record_id: "r2" }))] } as unknown as Customer;
    const card = await open("r");
    fireEvent.click(button(card, "Другая запись для: клин старая 3"));
    let pick = await screen.findByRole("dialog", { name: "Это то же, что…" });
    expect(within(pick).getAllByRole("radio")).toHaveLength(3);
    fireEvent.click(within(pick).getByRole("radio", { name: "г. Тверь, ул. Новая, д. 9" }));
    fireEvent.click(within(pick).getByRole("button", { name: "Отнести к записи" }));
    await waitFor(() => expect(rowOf(card, "клин старая 3")).toHaveTextContent("г. Тверь, ул. Новая, д. 9"));
    decide(card, "вход со двора", "То же, что");
    pick = await screen.findByRole("dialog", { name: "Это то же, что…" });
    fireEvent.click(within(pick).getByRole("radio", { name: HOME }));
    fireEvent.click(within(pick).getByRole("button", { name: "Отнести к записи" }));
    await waitFor(() => expect(button(card, "Сохранить разбор · 2")).toBeEnabled());
    expect(writes()).toEqual([]);
    fireEvent.click(button(card, "Сохранить разбор · 2"));
    await waitFor(() => expect(writes()[0]?.body).toEqual({ decisions: [{ value_id: "u1", version: 1, decision: "same", record_id: "r1" }, { value_id: "u2", version: 1, decision: "same", record_id: "r3" }] }));
  });

  it("похожая запись одна — одно нажатие «То же, что» берёт её; подходят двое — названы оба, и выбирает человек", async () => {
    const two = "похожее имя — Берёзкин Олег; Берёзкин Остап";
    cards.r = { ...DAISY, contact_records: [contact("o1", "Берёзкин Олег", { main: true }), contact("o2", "Берёзкин Остап")], unsorted: [
      value("u1", "contact", "Берёзкин О.", offer(null, two)), value("u2", "contact", "Олег Берёзкин", offer(null, "похожее имя", { record_id: "o1" }))] } as unknown as Customer;
    const card = await open("r");
    expect(rowOf(card, "Берёзкин О.")).toHaveTextContent(`Решите сами: ${two}`);
    decide(card, "Олег Берёзкин", "То же, что");
    expect(chosen(card, "Олег Берёзкин")).toBe("То же, что");
    decide(card, "Берёзкин О.", "То же, что");
    const pick = await screen.findByRole("dialog", { name: "Это то же, что…" });
    expect(within(pick).getAllByRole("radio").filter((item) => (item as HTMLInputElement).checked)).toEqual([]);
    fireEvent.click(within(pick).getByRole("radio", { name: "Берёзкин Остап" }));
    fireEvent.click(within(pick).getByRole("button", { name: "Отнести к записи" }));
    await waitFor(() => expect(button(card, "Сохранить разбор · 2")).toBeEnabled());
    fireEvent.click(button(card, "Сохранить разбор · 2"));
    await waitFor(() => expect(writes()[0]?.body).toEqual({ decisions: [{ value_id: "u1", version: 1, decision: "same", record_id: "o2" }, { value_id: "u2", version: 1, decision: "same", record_id: "o1" }] }));
  });

  it("опечатку исправляют до сохранения: уходит вместе со всеми", async () => {
    const card = await open("b");
    fireEvent.click(button(card, "Исправить и добавить: Клевер Пётр"));
    const form = await screen.findByRole("dialog", { name: "Исправить и добавить получателя" });
    fireEvent.change(within(form).getByLabelText("Телефон"), { target: { value: "+7 900 555-20-07" } });
    fireEvent.click(within(form).getByRole("button", { name: "Добавить исправленным" }));
    await waitFor(() => expect(rowOf(card, "Клевер Пётр")).toHaveTextContent("исправлено: Клевер Пётр, +7 900 555-20-07"));
    expect(writes()).toEqual([]);
    fireEvent.click(button(card, "Сохранить разбор · 8"));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect((writes()[0].body.decisions as Array<{ value_id: string }>).find((item) => item.value_id === "c4"))
      .toEqual({ value_id: "c4", version: 1, decision: "added", contact: { person: "Клевер Пётр", phone: "+7 900 555-20-07", address_id: null } });
  });

  it("прежний сервер ничего не предлагает: решает человек, следующего заказчика нет", async () => {
    cards = { b: { ...BIRCH, unsorted: TEN.map(({ proposal: _gone, ...item }) => item) } as unknown as Customer };
    answer = (call) => call.url === `${URL_}/unsorted` ? json({ detail: "Нет такого" }, 422) : undefined;
    const card = await open("b");
    expect(button(card, "Сохранить разбор · 0")).toBeDisabled();
    expect(within(card).queryByRole("button", { name: /следующий/i })).toBeNull();
    decide(card, HOME, "Добавить");
    expect(button(card, "Сохранить разбор · 1")).toBeEnabled();
  });
});

describe("отказ и двое сразу", () => {
  it("отказано в одном — не записано ничего: поправки целы, строка названа", async () => {
    answer = (call) => toSort(call) ? json({ detail: "«Клевер Пётр»: Телефон: укажите номер" }, 422) : undefined;
    const card = await open("b");
    decide(card, `${HOME}, спросить на вахте`, "Убрать");
    fireEvent.click(button(card, "Сохранить разбор · 9"));
    expect(await within(card).findByText("Ничего не записано. «Клевер Пётр»: Телефон: укажите номер")).toBeInTheDocument();
    expect(rowOf(card, "Клевер Пётр")).toHaveTextContent("Телефон: укажите номер");
    expect(rowOf(card, "Клевер Пётр").className).toContain("cust-refused");
    expect([chosen(card, `${HOME}, спросить на вахте`), within(card).getByRole("button", { name: "Сохранить разбор · 9" })]).toEqual(["Убрать", expect.anything()]);
    decide(card, "Клевер Пётр", "Убрать");
    expect(rowOf(card, "Клевер Пётр").className).not.toContain("cust-refused");
  });

  it("часть уже разобрал другой: свежие данные, свои поправки на месте, повтор — без разобранного", async () => {
    const card = await open("b");
    decide(card, "Лютикова Анна, " + PHONE, "Добавить");
    cards.b = { ...BIRCH, unsorted: TEN.filter((item) => item.id !== "a4") } as unknown as Customer;
    answer = (call) => toSort(call) && writes().length === 1 ? json({ detail: "«Самовывоз»: Значение уже разобрал кто-то другой: обновите данные" }, 409) : undefined;
    fireEvent.click(button(card, "Сохранить разбор · 9"));
    expect(await within(card).findByText(/Ничего не записано.*Показаны свежие данные/)).toBeInTheDocument();
    expect(chosen(card, "Лютикова Анна, " + PHONE)).toBe("Добавить");
    fireEvent.click(button(card, "Сохранить разбор · 8"));
    await waitFor(() => expect(writes()).toHaveLength(2));
    expect((writes()[1].body.decisions as Array<{ value_id: string }>).map((item) => item.value_id)).toEqual(["a1", "a2", "c1", "c2", "c3", "c4", "t1", "t2"]);
  });

  it("поправки не пропадают молча: × спрашивает, одни предложения — нет", async () => {
    const card = await open("b");
    decide(card, "Клевер Пётр", "Убрать");
    fireEvent.click(button(card, "Закрыть"));
    fireEvent.click(within(await screen.findByRole("dialog", { name: "Закрыть без сохранения?" })).getByRole("button", { name: "Остаться" }));
    expect(chosen(card, "Клевер Пётр")).toBe("Убрать");
    cleanup();
    fireEvent.click(button(await open("b"), "Закрыть"));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("следующий заказчик", () => {
  it("«Сохранить и следующий» — запись и сразу карточка следующего по реестру, фокус на первом решении", async () => {
    const card = await open("b");
    fireEvent.click(button(card, "Сохранить и следующий →"));
    const next = await screen.findByRole("dialog", { name: "Заказчик ООО «Вега»" });
    expect(await within(next).findByText("ООО «Берёзка» — разобрано: 8, без решения осталось 2")).toBeInTheDocument();
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    expect(window.location.search).toContain("customer=v");
    await waitFor(() => expect(document.activeElement).toBe(within(group(next, "г. Клин, ул. Опытная, д. 14")).getByRole("radio", { name: "Добавить" })));
    fireEvent.click(button(next, "Сохранить разбор · 1"));
    expect(await within(next).findByText("Разобрано: 1")).toBeInTheDocument();
    expect(writes().map((call) => call.url)).toEqual([`${URL_}/b/values/sort`, `${URL_}/v/values/sort`]);
    fireEvent.click(button(next, "Закрыть"));
    expect(window.location.search).not.toContain("customer=");
  });

  it("решать нечего — к следующему можно и без сохранения", async () => {
    cards.b = { ...BIRCH, unsorted: [TEN[2]] } as unknown as Customer;
    const card = await open("b");
    expect(within(card).getByText("Выберите решения и сохраните все разом")).toBeInTheDocument();
    fireEvent.click(button(card, "Следующий неразобранный →"));
    expect(await screen.findByRole("dialog", { name: "Заказчик ООО «Вега»" })).toBeInTheDocument();
    expect(writes()).toEqual([]);
  });

  it("отказ следующего не открывает; последний говорит, что больше не осталось", async () => {
    answer = (call) => toSort(call) ? json({ detail: "«СДЭК»: ТК по умолчанию уже «Деловые линии»" }, 409) : undefined;
    const card = await open("b");
    fireEvent.click(button(card, "Сохранить и следующий →"));
    await within(card).findByText(/^Ничего не записано/);
    expect(calls.filter((call) => call.url === `${URL_}/v`)).toEqual([]);
    answer = () => undefined;
    cards.v = sorted(VEGA);  // пока разбирали, следующего разобрал другой
    fireEvent.click(button(card, "Сохранить и следующий →"));
    expect(await within(card).findByText(/Больше не разобранных нет$/)).toBeInTheDocument();
  });

  it("порядок считает экран: ответ базы в своём порядке никого не перескакивает, тёзки тоже по очереди", async () => {
    const row = (id: string, name: string) => customer(id, name, { unsorted: [value(`${id}1`, "address", "г. Клин, ул. Опытная, д. 14", offer("added"))] });
    // Как отдала бы база побайтно: «Ёлка» раньше «Астры», латиница и кавычки — впереди.
    cards = Object.fromEntries([row("4", "ЁЛКА"), row("1", "Астра"), row("5", "Жасмин"), row("3", "Дуб"), row("2", "Дуб")].map((item) => [item.id, item]));
    let card = await open("1");
    const seen: string[] = [];
    for (let step = 0; step < 4; step += 1) {
      fireEvent.click(button(card, "Сохранить и следующий →"));
      await waitFor(() => expect(new URLSearchParams(window.location.search).get("customer")).not.toBe(seen[seen.length - 1] ?? "1"));
      seen.push(new URLSearchParams(window.location.search).get("customer")!);
      card = screen.getByRole("dialog");
      await within(card).findByText("ИНН");
    }
    expect(seen).toEqual(["2", "3", "4", "5"]);
  });

  it("поздний отказ следующего — под его номером: удавшееся сохранение первого его не снимает", async () => {
    let release: (response: Response) => void = () => undefined;
    const card = await open("b");
    fireEvent.click(button(card, "Сохранить и следующий →"));
    const next = await screen.findByRole("dialog", { name: "Заказчик ООО «Вега»" });
    await within(next).findByText("ИНН");
    answer = (call) => call.url === `${URL_}/v/values/sort` ? new Promise<Response>((resolve) => { release = resolve; }) : undefined;
    fireEvent.click(button(next, "Сохранить разбор · 1"));
    fireEvent.click(button(next, "Закрыть"));
    release(json({ detail: "Заказчик в архиве: сначала верните его" }, 409));
    const refusal = "Не сохранено. ООО «Вега»: Заказчик в архиве: сначала верните его";
    expect(await screen.findByText(refusal)).toBeInTheDocument();
    answer = () => undefined;
    const save = async (name: string) => {
      fireEvent.click(screen.getByText(name, { selector: "td, td *" }).closest("tr")!);
      const opened = await screen.findByRole("dialog", { name: `Заказчик ${name}` });
      await within(opened).findByText("ИНН");
      fireEvent.click(button(opened, "Отметить"));
      fireEvent.click(within(await screen.findByRole("dialog", { name: /^Отметить проверенным/ })).getByRole("button", { name: "Отметить проверенным" }));
      await within(opened).findByText("Заказчик проверен");
      fireEvent.click(button(opened, "Закрыть"));
    };
    await save("ООО «Берёзка»");
    expect(screen.getByText(refusal)).toBeInTheDocument();
    await save("ООО «Вега»");
    expect(screen.queryByText(refusal)).toBeNull();
  });

  it("карточку закрыли раньше ответа — поздний ответ ничего не открывает", async () => {
    let release: (response: Response) => void = () => undefined;
    answer = (call) => toSort(call) ? new Promise<Response>((resolve) => { release = resolve; }) : undefined;
    const card = await open("b");
    fireEvent.click(button(card, "Сохранить и следующий →"));
    fireEvent.click(button(card, "Закрыть"));
    release(json({ customer: sorted(BIRCH), notice: null }));
    await screen.findByRole("table");
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(calls.filter((call) => call.url === `${URL_}/v`)).toEqual([]);
  });
});

describe("клавиатура", () => {
  it("стрелки ведут по решениям и сами ничего не выбирают; после сохранения фокус не теряется", async () => {
    cards.b = { ...BIRCH, unsorted: TEN.slice(0, 3) } as unknown as Customer;
    const card = await open("b");
    const add = within(group(card, HOME)).getByRole("radio", { name: "Добавить" });
    add.focus();
    fireEvent.keyDown(add, { key: "ArrowRight" });
    expect([document.activeElement?.textContent, chosen(card, HOME)]).toEqual(["Убрать", "Добавить"]);  // «То же, что» пропущено: относить ещё не к чему
    answer = (call) => toSort(call) ? json({ customer: { ...BIRCH, unsorted: [TEN[2]] }, notice: null }) : undefined;
    const save = button(card, "Сохранить разбор · 2");
    save.focus(); fireEvent.click(save);
    await within(card).findByText("Разобрано: 2, без решения осталось 1");
    expect(within(card).queryByText(/^Без решения/)).toBeNull();  // число названо один раз
    expect(within(card).getByText("Ещё заказчиков с неразобранным: 1 из 4")).toBeInTheDocument();
    await waitFor(() => expect(group(card, `${HOME}, спросить на вахте`).contains(document.activeElement)).toBe(true));
  });
});

describe("карточка", () => {
  it("пустая карточка: главный шаг — вписать ИНН; «Отметить» спрашивает и не запрещает", async () => {
    const card = await open("e");
    expect([...card.querySelectorAll(".primary")].map((item) => item.textContent)).toEqual(["Вписать ИНН…"]);
    fireEvent.click(button(card, "Отметить"));
    const question = await screen.findByRole("dialog", { name: "Отметить проверенным: ООО «Лютик»?" });
    expect(question).toHaveTextContent("ИНН не записан.");
    expect(writes()).toEqual([]);
    fireEvent.click(within(question).getByRole("button", { name: "Отметить проверенным" }));
    await waitFor(() => expect(writes()).toEqual([{ url: `${URL_}/e`, method: "PUT", body: { version: 3, verified: true } }]));
  });

  it("неразобранное названо в вопросе о проверке", async () => {
    const card = await open("b");
    fireEvent.click(button(card, "Отметить"));
    expect(await screen.findByRole("dialog", { name: /^Отметить проверенным/ })).toHaveTextContent("ИНН не записан, не разобрано: 10.");
  });

  it("вписали ИНН — итог говорит, сколько проектов встало", async () => {
    const card = await open("e");
    fireEvent.click(button(card, "Вписать ИНН…"));
    const form = await screen.findByRole("dialog", { name: "Реквизиты заказчика" });
    answer = (call) => call.method === "PUT" ? json({ customer: { ...EMPTY, version: 4, inn: "7700000048", projects: ["929К.1"] }, notice: null }) : undefined;
    fireEvent.change(within(form).getByLabelText("ИНН"), { target: { value: "7700000048" } });
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить" }));
    expect(await within(card).findByText(/^ИНН вписан: 7700000048, отнесён 1\sпроект$/)).toBeInTheDocument();
  });

  it("основной адрес в архив: вопрос говорит об этом и предлагает следующего", async () => {
    const card = await open("r");
    fireEvent.click(button(card, `В архив: ${HOME}`));
    const question = await screen.findByRole("dialog", { name: "Убрать основной адрес в архив?" });
    const heirs = within(question).getByRole("radiogroup", { name: "Основным станет" });
    expect(within(heirs).getByRole("radio", { name: "г. Клин, ул. Старая, д. 3" })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(within(heirs).getByRole("radio", { name: "г. Тверь, ул. Новая, д. 9" }));
    fireEvent.click(within(question).getByRole("button", { name: "Убрать в архив" }));
    await waitFor(() => expect(writes()).toEqual([{ url: `${URL_}/r/addresses/r1/archive`, method: "POST", body: { version: 1, next_main: "r3" } }]));
  });

  it("остаётся один получатель — он и назван; неосновной уходит без слов об основном", async () => {
    const card = await open("r");
    fireEvent.click(button(card, "В архив: Иванов Иван"));
    const question = await screen.findByRole("dialog", { name: "Убрать основного получателя в архив?" });
    expect(question).toHaveTextContent("Основным станет: Петров Пётр");
    fireEvent.click(within(question).getByRole("button", { name: "Отмена" }));
    fireEvent.click(button(card, "В архив: Петров Пётр"));
    expect(await screen.findByRole("dialog", { name: "Убрать получателя в архив?" })).not.toHaveTextContent("Основным");
    expect(writes()).toEqual([]);
  });

  it("прежнее название убирают после вопроса с проектами", async () => {
    const card = await open("r");
    fireEvent.click(button(card, "Убрать название: Приборы"));
    const question = await screen.findByRole("dialog", { name: "Убрать название «Приборы»?" });
    expect(question).toHaveTextContent("929К.1");
    fireEvent.click(within(question).getByRole("button", { name: "Убрать название" }));
    await waitFor(() => expect(writes()).toEqual([{ url: `${URL_}/r/names/remove`, method: "POST", body: { source: "Приборы" } }]));
    expect(await within(card).findByText("Название убрано: Приборы")).toBeInTheDocument();
  });

  it("проекты — по порядку номеров", async () => {
    const card = await open("r");
    expect(within(within(card).getByRole("region", { name: "Проекты" })).getAllByRole("link").map((item) => item.textContent)).toEqual(["950К.1", "950К.2", "950К.10"]);
  });

  it("«История» называет всех, кого правка адреса не тронула", () => {
    const event = { id: "e", event_type: "shipping.customer_address_edited", actor: "Менеджер", occurred_at: "2026-12-27T10:00:00+01:00",
      details: { value: HOME, before_text: "г. Тула", after_text: HOME, skipped_pickup: "проекта 901К.5, проекта 902К.5, проекта 903К.5, проекта 904К.5, проекта 905К.5, проекта 906К.5", kept_papers: "PL901К.1-1" } };
    expect(historyLines(event, DAISY)).toEqual([HOME, `адрес: г. Тула → ${HOME}`,
      "не изменено (самовывоз): проекта 901К.5, проекта 902К.5, проекта 903К.5, проекта 904К.5, проекта 905К.5, проекта 906К.5", "не изменено (на бумаге): PL901К.1-1"]);
  });
});
