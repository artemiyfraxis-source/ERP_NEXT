import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Principal } from "./api";
import { historyLines, historyTitle } from "./CustomerCard";
import type { Customer, CustomerEvent, MergeQuestion } from "./customersApi";
import { CustomersPage } from "./CustomersPage";

/* «Объединить с…»: выбор второй карточки, вопрос с сервера, отпечаток, отказ, поздние ответы, скан. Организации и люди выдуманы. */

const EDITOR = { name: "Менеджер", email: "m@example.test", roles: ["pm"], access_level: "pm", permissions: { shipping: "edit", projects: "view" } } as unknown as Principal;
const customer = (id: string, name: string, more = {}) => ({
  id, name, version: 3, inn: null, kpp: null, comment: "", default_terms: null, default_carrier: "", verified_at: null, verified_by: "", archived_at: null, merged_into: null,
  names: [name], former_names: [], projects: [], shipments_count: 0, last_shipped_at: null, address_records: [], contact_records: [], unsorted: [], sorted: [], ...more }) as unknown as Customer;
const BIRCH = customer("b", "ООО «Берёзка»");
const CLOVE = customer("c", "АО «Гвоздика Связь»", { inn: "7700000016", projects: ["921К.1"] });
const VEGA = customer("v", "ООО «Вега»");
const texts = (moved: string[] = [], same: string[] = []) => ({ moved, same });
const asked = (more: Partial<MergeQuestion> = {}): MergeQuestion => ({
  source: { id: "c", name: CLOVE.name }, target: BIRCH.name, addresses: texts(["г. Клин, ул. Своя, д. 2"], ["г. Тула, ул. Мира, д. 1"]), contacts: texts(["Петров Пётр"]),
  carriers: texts(["СДЭК"]), unsorted: texts(Array.from({ length: 8 }, (_, index) => `Человек ${index + 1}`)), names: [CLOVE.name], projects: ["921К.10", "921К.2"], shipments: ["ОТГ-1", "ОТГ-2"], paper: 1,
  requisites: ["ИНН"], stays: ["ТК по умолчанию: Деловые линии"], notice: null, token: "t1", ...more });

type Call = { url: string; method: string; body: Record<string, unknown> };
let calls: Call[] = [];
let cards: Record<string, Customer> = {};
let answer: (call: Call) => Response | Promise<Response> | undefined = () => undefined;
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const URL_ = "/api/shipping/customers";
const writes = () => calls.filter((call) => call.method !== "GET");
const isAsk = (call: Call) => call.method === "GET" && call.url.includes("/merge?");
const isMerge = (call: Call) => call.method === "POST" && call.url.endsWith("/merge");

beforeEach(() => {
  localStorage.clear(); vi.stubGlobal("innerWidth", 1920);
  calls = []; cards = { b: BIRCH, c: CLOVE, v: VEGA }; answer = () => undefined;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const call = { url: String(input), method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : {} };
    calls.push(call);
    const own = await answer(call);
    if (own) return own;
    if (call.url === `${URL_}?archived=true`) return json({ customers: Object.values(cards) });
    if (call.url === `${URL_}/unsorted`) return json({ total: 3, customers: [] });
    if (call.url.startsWith(`${URL_}/similar`)) return json({ customers: [{ id: "c", name: CLOVE.name }] });
    if (call.url.startsWith(`${URL_}/names-without-customer`)) return json({ names: [], dismissed: [] });
    if (isAsk(call)) return json({ question: asked(call.url.endsWith("other=v") ? { source: { id: "v", name: VEGA.name }, token: "v1" } : {}) });
    if (isMerge(call)) {
      cards.c = customer("c", CLOVE.name, { archived_at: "2026-12-27T10:00:00", merged_into: { id: "b", name: BIRCH.name } });
      cards.b = { ...BIRCH, projects: ["921К.2", "921К.10"] };
      return json({ customer: cards.b, merged: cards.c, notice: null });
    }
    const id = call.url.slice(URL_.length + 1).split("/")[0];
    return cards[id] ? json({ customer: cards[id], notice: null }) : json({ detail: "Не найдено" }, 404);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const open = async (id = "b") => {
  window.history.replaceState({}, "", `/?section=customers&customer=${id}`);
  render(<CustomersPage principal={EDITOR} />);
  const card = await screen.findByRole("dialog", { name: `Заказчик ${cards[id].name}` });
  await within(card).findByText("ИНН");
  return card;
};
const start = async (pick: RegExp = /Гвоздика/) => {
  fireEvent.click(within(await open()).getByRole("button", { name: "Объединить с…" }));
  fireEvent.click(await within(await screen.findByRole("dialog", { name: "Объединить с…" })).findByRole("button", { name: pick }));
};
const question = (name = CLOVE.name) => screen.findByRole("dialog", { name: `Объединить с ${name}?` });

describe("«Объединить с…»", () => {
  it("похожие первыми, себя и архивных нет; вопрос перечисляет, что перейдёт, и ничего не пишет", async () => {
    cards.a = customer("a", "ООО «Архивная»", { archived_at: "2026-12-01T10:00:00" });
    fireEvent.click(within(await open()).getByRole("button", { name: "Объединить с…" }));
    const pick = await screen.findByRole("dialog", { name: "Объединить с…" });
    await within(pick).findByText("Похожие");
    expect(within(within(pick).getByRole("group", { name: "Вторая карточка" })).getAllByRole("button").map((item) => item.textContent?.replaceAll("\u00a0", " "))).toEqual([
      "АО «Гвоздика Связь»ИНН 7700000016 · 1 проект", "ООО «Вега»без ИНН · 0 проектов"]);
    fireEvent.click(within(pick).getByRole("button", { name: /Гвоздика/ }));
    const window_ = await question();
    const rows = (await within(window_).findAllByRole("row")).map((row) => [...row.children].map((cell) => cell.textContent));
    expect(rows).toEqual([
      ["Адреса", "1", "г. Клин, ул. Своя, д. 2"], ["Адреса, которые есть у обеих", "1", "г. Тула, ул. Мира, д. 1станет одной записью, пустое в ней заполнится"], ["Получатели", "1", "Петров Пётр"], ["Перевозчики", "1", "СДЭК"],
      ["Не разобрано", "8", "Человек 1; Человек 2; Человек 3; Человек 4; Человек 5; Человек 6 ещё 2"], ["Названия", "1", CLOVE.name], ["Проекты", "2", "921К.2; 921К.10"],
      ["Отправки", "2", "ОТГ-1; ОТГ-2на бумаге или закрыты: 1 — в них ничего не изменится"], ["Реквизиты", "1", "ИННвпишутся сюда"]]);
    expect(within(window_).getByText(/останется только в архиве: ТК по умолчанию: Деловые линии/)).toBeInTheDocument();
    fireEvent.click(within(window_).getByRole("button", { name: "Не разобрано: показать ещё 2" }));
    expect(within(window_).getByText(/Человек 7; Человек 8/)).toBeInTheDocument();
    expect(within(window_).getByRole("button", { name: "Перенести 16 и объединить" })).toBeEnabled();
    expect(writes()).toEqual([]);
  });

  it("нажатие уходит с отпечатком; карточка и реестр обновились сразу обе", async () => {
    await start();
    fireEvent.click(await within(await question()).findByRole("button", { name: "Перенести 16 и объединить" }));
    expect(await screen.findByText("Объединено: АО «Гвоздика Связь» — в архиве, всё из неё здесь")).toBeInTheDocument();
    expect(writes()).toEqual([{ url: `${URL_}/b/merge`, method: "POST", body: { other: "c", token: "t1" } }]);
    expect(screen.queryByRole("dialog", { name: /Объединить/ })).toBeNull();
    expect(screen.getByRole("button", { name: "В архиве · 1", hidden: true })).toBeInTheDocument();
  });

  it("отказ сервера стоит в окне, кнопка не нажимается; «Другая карточка» возвращает к выбору", async () => {
    answer = (call) => isAsk(call) && call.url.endsWith("other=c") ? json({ detail: "У карточек разные ИНН. Это разные организации" }, 409) : undefined;
    await start();
    const window_ = await question();
    expect(await within(window_).findByRole("alert")).toHaveTextContent("разные организации");
    expect(within(window_).getByRole("button", { name: "Объединить" })).toBeDisabled();
    fireEvent.click(within(window_).getByRole("button", { name: "Другая карточка" }));
    const again = await screen.findByRole("dialog", { name: "Объединить с…" });
    expect(within(again).queryByRole("alert")).toBeNull();
    fireEvent.click(within(again).getByRole("button", { name: /Вега/ }));
    expect(await within(await question(VEGA.name)).findByRole("button", { name: /^Перенести/ })).toBeEnabled();
  });

  it("пока читали, что-то изменилось: отказ сказан, вопрос прочитан заново, второе нажатие — уже с новым отпечатком", async () => {
    let token = "t1";
    answer = (call) => {
      if (isAsk(call)) return json({ question: asked({ token }) });
      if (isMerge(call) && token === "t1") { token = "t2"; return json({ detail: "Карточки изменились, пока вы читали: проверьте" }, 409); }
      return undefined;
    };
    await start();
    fireEvent.click(await within(await question()).findByRole("button", { name: /^Перенести/ }));
    expect(await screen.findByText(/Карточки изменились/)).toBeInTheDocument();
    await waitFor(() => expect(calls.filter(isAsk)).toHaveLength(2));
    fireEvent.click(await within(await question()).findByRole("button", { name: /^Перенести/ }));
    await screen.findByText(/^Объединено/);
    expect(writes().map((call) => call.body.token)).toEqual(["t1", "t2"]);
  });

  it("поздний ответ о прежней карточке к новой не относится", async () => {
    let release: (response: Response) => void = () => undefined;
    answer = (call) => isAsk(call) && call.url.endsWith("other=c") ? new Promise((resolve) => { release = resolve; }) : undefined;
    await start();
    fireEvent.click(within(await question()).getByRole("button", { name: "Другая карточка" }));
    fireEvent.click(await screen.findByRole("button", { name: /Вега/ }));
    const window_ = await question(VEGA.name);
    await within(window_).findByRole("button", { name: /^Перенести/ });
    release(json({ question: asked() }));
    await new Promise((done) => setTimeout(done, 20));
    fireEvent.click(within(window_).getByRole("button", { name: /^Перенести/ }));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body).toEqual({ other: "v", token: "v1" });
  });

  it("окно закрыли раньше отказа — он на реестре; двойное нажатие — один запрос", async () => {
    let release: (response: Response) => void = () => undefined;
    answer = (call) => isMerge(call) ? new Promise((resolve) => { release = resolve; }) : undefined;
    await start();
    const press = await within(await question()).findByRole("button", { name: /^Перенести/ });
    fireEvent.click(press); fireEvent.click(press);
    fireEvent.click(within(await question()).getByRole("button", { name: "Отмена" }));
    fireEvent.click(within(screen.getByRole("dialog", { name: `Заказчик ${BIRCH.name}` })).getByRole("button", { name: "Закрыть" }));
    release(json({ detail: "Карточки изменились" }, 409));
    expect(await screen.findByText(`Не сохранено. ${BIRCH.name}: Карточки изменились`)).toBeInTheDocument();
    expect(writes()).toHaveLength(1);
  });

  it("скан и Enter за ним кнопку «Перенести» не нажимают, а после нажатия фокуса на ней нет", async () => {
    await start();
    const press = await within(await question()).findByRole("button", { name: /^Перенести/ });
    press.focus();
    for (const key of ["G", "R", "N", "1", "2", "Enter"]) fireEvent.keyDown(press, { key });
    expect(writes()).toEqual([]);
    fireEvent.click(press);
    expect(press).not.toHaveFocus();
    await waitFor(() => expect(writes()).toHaveLength(1));
  });
});

describe("объединённая карточка", () => {
  it("вернуть из архива нельзя, есть куда перейти", async () => {
    cards.c = customer("c", CLOVE.name, { archived_at: "2026-12-27T10:00:00", merged_into: { id: "b", name: BIRCH.name } });
    const card = await open("c");
    expect(within(card).getByText(/Объединена с ООО «Берёзка», 27.12.2026/)).toBeInTheDocument();
    expect(within(card).queryByRole("button", { name: "Вернуть из архива" })).toBeNull();
    expect(within(card).queryByRole("button", { name: "Объединить с…" })).toBeNull();
    fireEvent.click(within(card).getByRole("button", { name: "Открыть карточку" }));
    expect(await screen.findByRole("dialog", { name: `Заказчик ${BIRCH.name}` })).toBeInTheDocument();
  });

  it("прежний сервер объединять не умеет — кнопки нет", async () => {
    const { merged_into: _none, ...old } = BIRCH;
    cards.b = old as Customer;
    expect(within(await open()).queryByRole("button", { name: "Объединить с…" })).toBeNull();
  });

  it("история говорит словами, без номеров", () => {
    const event = { id: "1", actor: "Менеджер", occurred_at: "2026-12-27T10:00:00", event_type: "shipping.customer_merged", details: {
      customer: BIRCH.name, moved_from: CLOVE.name, value: "адресов: 2, проектов: 1", project: "921К.1", before_inn: "", after_inn: "7700000016", ids: { from: "x", addresses: { a: "b" } } } } as CustomerEvent;
    expect(historyTitle(event)).toBe("Объединено: в эту карточку перешла вторая");
    expect(historyLines(event, BIRCH)).toEqual(["адресов: 2, проектов: 1", `от кого: ${CLOVE.name}`, "проект: 921К.1", "ИНН: — → 7700000016"]);
  });
});
