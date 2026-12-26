import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Principal } from "./api";
import { historyLines, historyTitle } from "./CustomerCard";
import { isPickupText, type Customer } from "./customersApi";
import { CustomersPage } from "./CustomersPage";

/* «Заказчики»: реестр без накопленного текста и карточка, где ведут справочник. Организации, адреса и люди выдуманы. */

const who = (shipping: string, more: Record<string, unknown> = {}) => ({
  name: "Менеджер", email: "m@example.test", roles: ["pm"], access_level: "pm", permissions: { shipping, projects: "view" }, ...more,
}) as unknown as Principal;
const EDITOR = who("edit");
const READER = who("view");

const value = (id: string, kind: string, text: string, more = {}) => ({
  id, kind, value: text, extra: "", uses: 2, last_project: "920К.1", last_used_at: null, decision: null, record_id: null, decided_at: null, decided_by: "", version: 1, ...more,
});
const address = (id: string, text: string, more = {}) => ({ id, text, consignee: "", comment: "", main: false, archived_at: null, version: 1, ...more });
const contact = (id: string, person: string, more = {}) => ({ id, person, phone: "", address_id: null, main: false, archived_at: null, version: 1, ...more });
const customer = (id: string, name: string, more = {}) => ({
  id, name, version: 3, inn: null, kpp: null, comment: "", default_terms: null, default_carrier: "", verified_at: null, verified_by: "", archived_at: null,
  names: [name], projects: [], shipments_count: 0, last_shipped_at: null, address_records: [], contact_records: [], unsorted: [], sorted: [], ...more,
}) as unknown as Customer;

const BIRCH = customer("b", "ООО «Берёзка»", {
  projects: ["920К.1", "921К.3"], shipments_count: 5, last_shipped_at: "2026-12-11",
  shipments: [{ id: "s1", number: "ОТГ-0398", status: "Отгружена", shipped_at: "2026-12-11", created_at: "2026-12-09T10:00:00+01:00" }],
  unsorted: [value("v3", "carrier", "СДЭК"), value("v2", "contact", "Берёзкин Олег", { extra: "уточнить" }), value("v1", "address", "г. Тула, ул. Примерная, д. 5"), value("v4", "address", "Самовывоз")],
});
const DAISY = customer("r", "ООО «Ромашка»", {
  inn: "7700000016", kpp: "770001001", verified_at: "2026-12-24T15:20:00+01:00", verified_by: "Менеджер", default_terms: "ДОСТАВКА ТК", default_carrier: "СДЭК", comment: "До 17:00",
  names: ["ООО «Ромашка»", "ООО «Ромашка Плюс»"],
  address_records: [address("a2", "г. Калуга, ул. Садовая, д. 24"), address("a1", "г. Тула, ул. Мира, д. 1", { main: true }), address("a3", "г. Клин, ул. Старая, д. 3", { archived_at: "2026-12-01T10:00:00+01:00" })],
  contact_records: [contact("c1", "Иванов Иван", { main: true, phone: "+7 900 000-00-01", address_id: "a1" })],
  sorted: [value("v9", "address", "Самовывоз", { decision: "hidden", decided_by: "Менеджер", decided_at: "2026-12-24T12:00:00+01:00" })],
});
const GONE = customer("g", "ООО «Астра Приборы»", { archived_at: "2026-11-12T10:00:00+01:00", address_records: [address("a7", "г. Тверь, ул. Новая, д. 9")] });

type Call = { url: string; method: string; body: Record<string, unknown> };
let calls: Call[] = [];
let list: unknown[] = [];
let cards: Record<string, Customer> = {};
let answer: (call: Call) => Response | Promise<Response> | undefined = () => undefined;
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const writes = () => calls.filter((call) => call.method !== "GET");
const URL_ = "/api/shipping/customers";

beforeEach(() => {
  window.history.replaceState({}, "", "/?section=customers");
  localStorage.clear();
  vi.stubGlobal("innerWidth", 1920);  // узкий экран прячет адрес и получателя в «Колонки»
  calls = []; list = [GONE, BIRCH, DAISY]; cards = { b: BIRCH, r: DAISY, g: GONE }; answer = () => undefined;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const call = { url: String(input), method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : {} };
    calls.push(call);
    const own = await answer(call);
    if (own) return own;
    if (call.url === `${URL_}?archived=true`) return json({ customers: list });
    const found = cards[call.url.slice(URL_.length + 1).split("/")[0]];
    if (call.url.endsWith("/history")) return json({ events: [], more: false });
    return found ? json({ customer: found, notice: null }) : json({ detail: "Заказчик не найден" }, 404);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const page = async (principal = EDITOR) => { render(<CustomersPage principal={principal} />); await screen.findByRole("table"); };
const rowOf = (name: string) => screen.getByText(name).closest("tr")!;
const openCard = async (name: string, principal = EDITOR) => {
  await page(principal);
  fireEvent.click(rowOf(name));
  const card = await screen.findByRole("dialog", { name: `Заказчик ${name}` });
  await within(card).findByText("ИНН");
  return card;
};

describe("реестр", () => {
  it("показывает реквизиты и счётчики по одному значению в ячейке, без накопленного текста", async () => {
    await page();
    const birch = rowOf("ООО «Берёзка»");
    for (const text of ["без ИНН", "2", "5", "11.12.2026", "Разобрать 4", "не\u00a0проверен"]) expect(within(birch).getByText(text, { normalizer: (item) => item })).toBeInTheDocument();
    expect(screen.queryByText(/ул\. Примерная/)).toBeNull();
    const daisy = rowOf("ООО «Ромашка»");
    for (const text of ["7700000016", "Менеджер, 24.12.2026", "г. Тула, ул. Мира, д. 1", "СДЭК"]) expect(within(daisy).getByText(text)).toBeInTheDocument();
    expect(within(daisy).queryByText("г. Калуга, ул. Садовая, д. 24")).toBeNull();
  });

  it("чипы считают и отбирают; архивный — только в «В архиве»", async () => {
    await page();
    const chips = screen.getAllByRole("button").filter((item) => item.className.includes("calendar-chip")).map((item) => item.textContent);
    expect(chips).toEqual(["Все · 2", "Не проверены · 1", "Без ИНН · 1", "Не разобрано · 1", "В архиве · 1"]);
    expect(screen.queryByText("ООО «Астра Приборы»")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "В архиве · 1" }));
    expect(screen.getByText("ООО «Астра Приборы»")).toBeInTheDocument();
    expect(screen.queryByText("ООО «Берёзка»")).toBeNull();
    expect(window.location.search).toContain("filter=archive");
  });

  it("ищет по названию и ИНН, а также по № проекта", async () => {
    await page();
    fireEvent.change(screen.getByPlaceholderText("Название или ИНН"), { target: { value: "7700000016" } });
    expect(screen.getByText("ООО «Ромашка»")).toBeInTheDocument();
    expect(screen.queryByText("ООО «Берёзка»")).toBeNull();
    fireEvent.change(screen.getByPlaceholderText("Название или ИНН"), { target: { value: "921К.3" } });
    expect(screen.getByText("ООО «Берёзка»")).toBeInTheDocument();
    expect(screen.queryByText("ООО «Ромашка»")).toBeNull();
  });

  it("загрузка, пусто, отказ с «Повторить»", async () => {
    answer = () => json({ detail: "Нет доступа" }, 403);
    render(<CustomersPage principal={EDITOR} />);
    expect(screen.getByText("Загрузка…")).toBeInTheDocument();
    expect(await screen.findByRole("alert")).toHaveTextContent("Нет доступа");
    expect(screen.queryByRole("table")).toBeNull();
    answer = () => undefined; list = [];
    fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
    expect(await screen.findByText(/Заказчиков ещё нет/)).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("ответ прежнего сервера без новых полей — «—», а не ноль и не падение", async () => {
    list = [{ id: "o", name: "ООО «Лютик»", inn: null, projects: ["930К.1"], addresses: [], contacts: [], carriers: [] }];
    cards = { o: list[0] as Customer };
    await page();
    expect(within(rowOf("ООО «Лютик»")).getAllByText("—").length).toBeGreaterThan(2);
    fireEvent.click(rowOf("ООО «Лютик»"));
    const card = await screen.findByRole("dialog");
    await within(card).findByText("ИНН");
    expect(within(card).queryByRole("region", { name: "Отправки" })).toBeNull();
  });
});

it("на узком экране адрес и получатель спрятаны, «Разобрать» видно", async () => {
  vi.stubGlobal("innerWidth", 1024);
  await page();
  expect(screen.queryByText("Основной адрес")).toBeNull();
  expect(screen.getByText("Разобрать 4")).toBeInTheDocument();
});

describe("карточка", () => {
  it("факты, порядок блоков и одна главная кнопка", async () => {
    const card = await openCard("ООО «Берёзка»");
    expect(within(card).getAllByRole("heading", { level: 3 }).map((item) => item.textContent)).toEqual(["Не разобрано", "Адреса", "Получатели", "Проекты", "Отправки"]);
    expect(card.querySelectorAll(".primary")).toHaveLength(1);
    expect(within(card).getByRole("button", { name: "Разобрать накопленное · 4" })).toBeInTheDocument();
    expect(within(card).getByRole("link", { name: "ОТГ-0398" })).toHaveAttribute("href", "?section=intake&shipment=s1");
    expect(window.location.search).toContain("customer=b");
    fireEvent.click(within(card).getByRole("button", { name: "Закрыть" }));
    expect(window.location.search).not.toContain("customer=");
  });

  it("«Добавить в справочник» — одна команда с версией значения; ответ сразу в карточке и в реестре, решение можно вернуть", async () => {
    const card = await openCard("ООО «Берёзка»");
    const [first, ...rest] = [...BIRCH.unsorted].filter((item) => item.id === "v1").concat(BIRCH.unsorted.filter((item) => item.id !== "v1"));
    const now = { ...BIRCH, version: 3, unsorted: rest, sorted: [{ ...first, decision: "added", record_id: "n1", version: 2 }], address_records: [address("n1", first.value, { main: true })] } as unknown as Customer;
    answer = (call) => call.url.endsWith("/add") ? json({ customer: now, notice: null }) : undefined;
    fireEvent.click(within(within(card).getByText("г. Тула, ул. Примерная, д. 5").closest("tr")!).getByRole("button", { name: "Добавить в справочник" }));
    expect(await within(card).findByText("Адрес добавлен в справочник и сделан основным: г. Тула, ул. Примерная, д. 5")).toBeInTheDocument();
    expect(writes()).toEqual([{ url: `${URL_}/b/values/v1/add`, method: "POST", body: { version: 1, address: { main: true } } }]);
    expect(within(card).getByRole("button", { name: "Разобрать накопленное · 3" })).toBeInTheDocument();
    expect(screen.getByText("Разобрать 3")).toBeInTheDocument();
    answer = (call) => call.url.endsWith("/return") ? json({ customer: { ...BIRCH, address_records: [address("n1", first.value, { archived_at: "2026-12-26T10:00:00+01:00" })] }, notice: null }) : undefined;
    fireEvent.click(within(card).getByRole("button", { name: "Вернуть в «Не разобрано»" }));
    expect(await within(card).findByText(/Снова в «Не разобрано».*убрана в архив/)).toBeInTheDocument();
    expect(writes()[1]).toMatchObject({ url: `${URL_}/b/values/v1/return`, body: { version: 2 } });
  });

  it("«Самовывоз» можно только убрать; у ТК — «Сделать ТК по умолчанию»", async () => {
    const card = await openCard("ООО «Берёзка»");
    const pickup = within(card).getByText(/способ доставки, не адрес/).closest("tr")!;
    expect(within(pickup).getAllByRole("button").map((item) => item.textContent)).toEqual(["Убрать"]);
    const carrier = within(card).getByText("СДЭК").closest("tr")!;
    fireEvent.click(within(carrier).getByRole("button", { name: "Сделать ТК по умолчанию" }));
    await waitFor(() => expect(writes()).toEqual([{ url: `${URL_}/b/values/v3/add`, method: "POST", body: { version: 1 } }]));
  });

  it("значение с ошибкой: отказ сервера открывает окно с ним, исправленное уходит той же командой", async () => {
    const card = await openCard("ООО «Берёзка»");
    answer = (call) => call.url.endsWith("/v2/add") && !(call.body.contact as Record<string, unknown>).person ? json({ detail: "Телефон: укажите номер или оставьте пустым" }, 422) : undefined;
    fireEvent.click(within(within(card).getByText("Берёзкин Олег").closest("tr")!).getByRole("button", { name: "Добавить в справочник" }));
    const form = await screen.findByRole("dialog", { name: "Новый получатель" });
    expect(within(form).getByLabelText("Телефон")).toHaveValue("уточнить");
    expect(within(form).getByRole("alert")).toHaveTextContent("Телефон: укажите номер");
    expect(within(form).getByText("Не сохранено: исправьте 1 поле")).toBeInTheDocument();
    fireEvent.change(within(form).getByLabelText("Телефон"), { target: { value: "+7 900 000-00-05" } });
    fireEvent.click(within(form).getByRole("button", { name: "Добавить" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Новый получатель" })).toBeNull());
    expect(writes()[1].body).toEqual({ version: 1, contact: { main: true, person: "Берёзкин Олег", phone: "+7 900 000-00-05", address_id: null } });
  });

  it("«Это то же, что…» — выбор записи; без записей такой кнопки нет", async () => {
    let card = await openCard("ООО «Берёзка»");
    expect(within(card).queryByRole("button", { name: "Это то же, что…" })).toBeNull();
    cleanup();
    cards.r = { ...DAISY, unsorted: [value("v5", "address", "тула мира 1")] } as unknown as Customer;
    window.history.replaceState({}, "", "/?section=customers");
    card = await openCard("ООО «Ромашка»");
    fireEvent.click(within(card).getByRole("button", { name: "Это то же, что…" }));
    const pick = screen.getByRole("dialog", { name: "Это то же, что…" });
    expect(within(pick).getAllByRole("radio")).toHaveLength(2);  // архивного адреса в выборе нет
    fireEvent.click(within(pick).getByRole("button", { name: "Отнести к записи" }));
    expect(within(pick).getByRole("alert")).toHaveTextContent("Выберите запись");
    fireEvent.click(within(pick).getByRole("radio", { name: "г. Тула, ул. Мира, д. 1" }));
    fireEvent.click(within(pick).getByRole("button", { name: "Отнести к записи" }));
    await waitFor(() => expect(writes()).toEqual([{ url: `${URL_}/r/values/v5/same`, method: "POST", body: { version: 1, record_id: "a1" } }]));
  });

  it("адреса: основной первым, «Сделать основным», архив — после вопроса, архивный — отдельно", async () => {
    const card = await openCard("ООО «Ромашка»");
    const block = within(card).getAllByRole("region", { name: "Адреса" })[0];
    expect(block.querySelector("tbody tr")).toHaveTextContent("г. Тула, ул. Мира, д. 1");
    fireEvent.click(within(block).getByRole("button", { name: "Сделать основным: г. Калуга, ул. Садовая, д. 24" }));
    await waitFor(() => expect(writes()).toEqual([{ url: `${URL_}/r/addresses/a2/main`, method: "POST", body: { version: 1, main: true } }]));
    await within(card).findByText(/Основной адрес: г\. Калуга/);
    fireEvent.click(within(block).getByRole("button", { name: "В архив: г. Калуга, ул. Садовая, д. 24" }));
    const question = await screen.findByRole("dialog", { name: "Убрать адрес в архив?" });
    expect(writes()).toHaveLength(1);
    fireEvent.click(within(question).getByRole("button", { name: "Убрать в архив" }));
    await waitFor(() => expect(writes()[1]?.url).toBe(`${URL_}/r/addresses/a2/archive`));
    expect(within(block).getByText("В архиве · 1")).toBeInTheDocument();
  });

  it("правка шлёт только изменённое; без изменений не пишет ничего", async () => {
    const card = await openCard("ООО «Ромашка»");
    fireEvent.click(within(card).getByRole("button", { name: "Изменить…" }));
    let form = await screen.findByRole("dialog", { name: "Реквизиты заказчика" });
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Реквизиты заказчика" })).toBeNull());
    expect(writes()).toEqual([]);
    fireEvent.click(within(card).getByRole("button", { name: "Изменить…" }));
    form = await screen.findByRole("dialog", { name: "Реквизиты заказчика" });
    fireEvent.change(within(form).getByLabelText("Способ доставки по умолчанию"), { target: { value: "САМОВЫВОЗ" } });
    expect(within(form).getByLabelText("ТК по умолчанию")).toBeDisabled();  // самовывоз снимает ТК
    fireEvent.change(within(form).getByLabelText("КПП"), { target: { value: "" } });
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0]).toMatchObject({ method: "PUT", body: { version: 3, kpp: null, default_terms: "САМОВЫВОЗ", default_carrier: "" } });
    expect(Object.keys(writes()[0].body).sort()).toEqual(["default_carrier", "default_terms", "kpp", "version"]);
  });

  it("чужая правка: отказ сервера, введённое цело, следующее сохранение — с новой версией", async () => {
    const card = await openCard("ООО «Ромашка»");
    fireEvent.click(within(card).getByRole("button", { name: "Изменить…" }));
    const form = await screen.findByRole("dialog", { name: "Реквизиты заказчика" });
    fireEvent.change(within(form).getByLabelText("Комментарий"), { target: { value: "Моё" } });
    cards.r = { ...DAISY, version: 4, kpp: "770001002" } as Customer;
    answer = (call) => call.method === "PUT" && call.body.version === 3 ? json({ detail: "Заказчик изменился после загрузки формы: обновите данные" }, 409) : undefined;
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить" }));
    expect(await within(form).findByText("КПП: 770001001 → 770001002")).toBeInTheDocument();
    expect(within(form).getByLabelText("КПП")).toHaveValue("770001002");
    expect(within(form).getByLabelText("Комментарий")).toHaveValue("Моё");
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(writes()[1]?.body).toEqual({ version: 4, comment: "Моё" }));
  });

  it("чужая правка строки: отказ и свежие данные, без повторной записи", async () => {
    const card = await openCard("ООО «Берёзка»");
    cards.b = { ...BIRCH, unsorted: BIRCH.unsorted.filter((item) => item.id !== "v4") };
    answer = (call) => call.url.endsWith("/hide") ? json({ detail: "Значение уже разобрал кто-то другой: обновите данные" }, 409) : undefined;
    fireEvent.click(within(card).getByRole("button", { name: "Убрать: Самовывоз" }));
    expect(await within(card).findByText(/уже разобрал кто-то другой.*Показаны свежие данные/)).toBeInTheDocument();
    expect(within(card).queryByText(/способ доставки, не адрес/)).toBeNull();
    expect(writes()).toHaveLength(1);
  });

  it("замечание сервера видно, пока его не закроют", async () => {
    const card = await openCard("ООО «Ромашка»");
    const note = "Так раньше назывался заказчик «ООО «Лютик»»: проверьте, что это не он";
    answer = (call) => call.method === "PUT" ? json({ customer: { ...DAISY, version: 4, name: "ООО «Лютик»" }, notice: note }) : undefined;
    fireEvent.click(within(card).getByRole("button", { name: "Изменить…" }));
    const form = await screen.findByRole("dialog", { name: "Реквизиты заказчика" });
    fireEvent.change(within(form).getByLabelText("Название"), { target: { value: "ООО «Лютик»" } });
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить" }));
    expect(await screen.findByText(note)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Понятно" }));
    expect(screen.queryByText(note)).toBeNull();
  });

  it("двойное нажатие — одна команда; ответ после закрытия карточки ничего не открывает, но строку реестра обновляет", async () => {
    const card = await openCard("ООО «Берёзка»");
    let release: (response: Response) => void = () => undefined;
    answer = (call) => call.url.endsWith("/hide") ? new Promise<Response>((resolve) => { release = resolve; }) : undefined;
    const button = within(card).getByRole("button", { name: "Убрать: Самовывоз" });
    fireEvent.click(button); fireEvent.click(button);
    fireEvent.click(within(card).getByRole("button", { name: "Закрыть" }));
    release(json({ customer: { ...BIRCH, unsorted: BIRCH.unsorted.slice(0, 3) }, notice: "Проверьте" }));
    expect(await screen.findByText("Разобрать 3")).toBeInTheDocument();
    expect(writes()).toHaveLength(1);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByText("Проверьте")).toBeNull();
  });

  it("список пришёл позже команды из карточки по ссылке — строка не откатывается", async () => {
    window.history.replaceState({}, "", "/?section=customers&customer=b");
    let release: (response: Response) => void = () => undefined;
    answer = (call) => call.url.endsWith("?archived=true") ? new Promise<Response>((resolve) => { release = resolve; })
      : call.url.endsWith("/hide") ? json({ customer: { ...BIRCH, unsorted: BIRCH.unsorted.slice(0, 3) }, notice: null }) : undefined;
    render(<CustomersPage principal={EDITOR} />);
    const card = await screen.findByRole("dialog");
    fireEvent.click(await within(card).findByRole("button", { name: "Убрать: Самовывоз" }));
    await within(card).findByText("Убрано: Самовывоз");
    release(json({ customers: list }));
    expect(await screen.findByText("Разобрать 3")).toBeInTheDocument();
  });

  it("второй щелчок двойного не достаётся строке, вставшей на место разобранной", async () => {
    const card = await openCard("ООО «Берёзка»");
    fireEvent.click(within(card).getByRole("button", { name: "Убрать: Самовывоз" }), { detail: 2 });
    expect(writes()).toEqual([]);
  });

  it("свежих данных нет — экран их не обещает", async () => {
    const card = await openCard("ООО «Берёзка»");
    answer = (call) => call.url.endsWith("/hide") ? json({ detail: "Значение уже разобрал кто-то другой: обновите данные" }, 409) : call.url === `${URL_}/b` ? json({ detail: "Сбой" }, 500) : undefined;
    fireEvent.click(within(card).getByRole("button", { name: "Убрать: Самовывоз" }));
    expect(await within(card).findByText("Значение уже разобрал кто-то другой: обновите данные")).toBeInTheDocument();
  });

  it("читатель видит всё и ничего не правит", async () => {
    const card = await openCard("ООО «Берёзка»", READER);
    expect(screen.queryByRole("button", { name: "+ Заказчик" })).toBeNull();
    expect(within(card).getAllByRole("button").filter((item) => !item.className.includes("sort-head")).map((item) => item.textContent)).toEqual(["×"]);
    expect(within(card).getByText(/Только просмотр/)).toBeInTheDocument();
    cleanup();
    window.history.replaceState({}, "", "/?section=customers");
    render(<CustomersPage principal={who("edit", { viewing: { email: "x" } })} />);  // «Смотреть как сотрудник»
    await screen.findByRole("table");
    expect(screen.queryByRole("button", { name: "+ Заказчик" })).toBeNull();
  });

  it("архивный: правка закрыта, есть только возврат", async () => {
    await page();
    fireEvent.click(screen.getByRole("button", { name: "В архиве · 1" }));
    fireEvent.click(rowOf("ООО «Астра Приборы»"));
    const card = await screen.findByRole("dialog", { name: "Заказчик ООО «Астра Приборы»" });
    expect(await within(card).findByText(/В архиве с 12\.11\.2026/)).toBeInTheDocument();
    expect(within(card).queryByRole("button", { name: /Изменить|основным|В архив/ })).toBeNull();
    fireEvent.click(within(card).getByRole("button", { name: "Вернуть из архива" }));
    await waitFor(() => expect(writes()).toEqual([{ url: `${URL_}/g/restore`, method: "POST", body: { version: 3 } }]));
  });

  it("проверенный заказчик — без главной кнопки; всё разобрано — «Отметить проверенным»", async () => {
    let card = await openCard("ООО «Ромашка»");
    expect(card.querySelectorAll(".primary")).toHaveLength(0);
    expect(within(card).getByText("Ещё называют или называли: ООО «Ромашка Плюс»")).toBeInTheDocument();
    cleanup();
    cards.r = { ...DAISY, verified_at: null, verified_by: "" };
    window.history.replaceState({}, "", "/?section=customers");
    card = await openCard("ООО «Ромашка»");
    fireEvent.click(within(card).getByRole("button", { name: "Отметить проверенным" }));
    await waitFor(() => expect(writes()).toEqual([{ url: `${URL_}/r`, method: "PUT", body: { version: 3, verified: true } }]));
  });

  it("ссылка открывает карточку; не загрузилась — ошибка и «Повторить»", async () => {
    window.history.replaceState({}, "", "/?section=customers&customer=r");
    answer = (call) => call.url === `${URL_}/r` ? json({ detail: "Нет связи" }, 503) : undefined;
    render(<CustomersPage principal={EDITOR} />);
    const card = await screen.findByRole("dialog");
    expect(await within(card).findByRole("alert")).toHaveTextContent("Нет связи");
    answer = () => undefined;
    fireEvent.click(within(card).getByRole("button", { name: "Повторить" }));
    expect(await within(card).findByText("770001001")).toBeInTheDocument();
  });
});

describe("новый заказчик", () => {
  it("отказ — под полем; после заведения открывается карточка", async () => {
    await page();
    fireEvent.click(screen.getByRole("button", { name: "+ Заказчик" }));
    const form = screen.getByRole("dialog", { name: "Новый заказчик" });
    fireEvent.click(within(form).getByRole("button", { name: "Завести заказчика" }));
    expect(within(form).getByRole("alert")).toHaveTextContent("Укажите название заказчика");
    expect(writes()).toEqual([]);
    fireEvent.change(within(form).getByLabelText("Название"), { target: { value: "ООО «Лютик»" } });
    fireEvent.change(within(form).getByLabelText("ИНН"), { target: { value: "7700000017" } });
    answer = (call) => call.method === "POST" ? json({ detail: "ИНН 7700000017 с ошибкой: не сходятся контрольные цифры" }, 422) : undefined;
    fireEvent.click(within(form).getByRole("button", { name: "Завести заказчика" }));
    await waitFor(() => expect(within(form).getByLabelText("ИНН")).toBeInvalid());
    const made = customer("n", "ООО «Лютик»");
    cards.n = made;
    answer = (call) => call.method === "POST" ? json({ customer: made, notice: null }) : undefined;
    fireEvent.change(within(form).getByLabelText("ИНН"), { target: { value: "" } });
    fireEvent.click(within(form).getByRole("button", { name: "Завести заказчика" }));
    expect(await screen.findByRole("dialog", { name: "Заказчик ООО «Лютик»" })).toBeInTheDocument();
    expect(writes()[1].body).toEqual({ name: "ООО «Лютик»" });
  });
});

describe("история", () => {
  const event = (event_type: string, details: Record<string, unknown>) => ({ id: event_type, event_type, actor: "Менеджер", occurred_at: "2026-12-24T15:18:00+01:00", details });

  it("«было → стало» словами: ни кодов, ни ключей записей", () => {
    expect(historyLines(event("shipping.customer_contact_edited", { customer: "ООО «Ромашка»", value: "Иванов Иван", before_address_id: "", after_address_id: "a1", before_phone: "", after_phone: "+7 900 000-00-01" }), DAISY))
      .toEqual(["Иванов Иван", "адрес: — → г. Тула, ул. Мира, д. 1", "телефон: — → +7 900 000-00-01"]);
    expect(historyLines(event("shipping.customer_edited", { before_default_terms: "", after_default_terms: "САМОВЫВОЗ", before_verified_at: "", after_verified_at: "2026-12-24T15:18:00", before_verified_by: "", after_verified_by: "Менеджер" }), DAISY))
      .toEqual(["отмечен проверенным", "условия доставки по умолчанию: — → Самовывоз"]);
    expect(historyLines(event("shipping.customer_value_returned", { kind: "address", value: "Самовывоз", decision: "hidden" }), DAISY))
      .toEqual(["адрес: Самовывоз", "было решено: убрано"]);
  });

  it("накопленное — одной строкой; запись названа, только если она другая", () => {
    const added = (record: string) => historyLines(event("shipping.customer_value_added", { customer: "ООО «Ромашка»", kind: "contact", value: "Иванов Иван", record, main: "да" }), DAISY);
    expect(added("Иванов Иван")).toEqual(["получатель: Иванов Иван", "сделан основным"]);
    expect(added("Иванов И. И.")).toEqual(["получатель: Иванов Иван", "запись справочника: Иванов И. И.", "сделан основным"]);
  });

  it("отметка о проверке, снятие и «основной» — своими словами, а не правкой поля", () => {
    const edited = (details: Record<string, unknown>) => event("shipping.customer_edited", { customer: "ООО «Ромашка»", ...details });
    const marked = edited({ before_verified_at: "", after_verified_at: "2026-12-24T15:18:00", before_verified_by: "", after_verified_by: "Менеджер" });
    expect([historyTitle(marked), historyLines(marked, DAISY)]).toEqual(["Заказчик отмечен проверенным", []]);
    const cleared = edited({ before_verified_at: "2026-12-24T15:18:00", after_verified_at: "", before_verified_by: "Менеджер", after_verified_by: "" });
    expect([historyTitle(cleared), historyLines(cleared, DAISY)]).toEqual(["Отметка «проверен» снята", ["отмечал: Менеджер"]]);
    expect(historyTitle(edited({ before_kpp: "", after_kpp: "770001001" }))).toBe("Заказчик исправлен");
    const main = event("shipping.customer_address_main_set", { value: "г. Калуга", was_main: "г. Тула" });
    expect([historyTitle(main), historyLines(main, DAISY)]).toEqual(["Адрес заказчика сделан основным", ["г. Калуга", "был основным: г. Тула"]]);
    expect(historyTitle(event("shipping.customer_contact_main_cleared", { value: "Иванов Иван" }))).toBe("Получатель заказчика больше не основной");
  });

  it("другие написания того же человека получают «Это то же, что…», как только получатель есть в справочнике", async () => {
    cards.b = { ...BIRCH, contact_records: [contact("c5", "Берёзкин Олег", { main: true })], unsorted: [value("v6", "contact", "О. Берёзкин"), value("v7", "contact", "Берёзкин Олег Иванович"), value("v1", "address", "тула примерная 5")] } as unknown as Customer;
    const card = await openCard("ООО «Берёзка»");
    const buttons = (text: string) => within(within(card).getByText(text).closest("tr")!).getAllByRole("button").map((item) => item.textContent);
    expect(buttons("О. Берёзкин")).toEqual(["Добавить в справочник", "Это то же, что…", "Убрать"]);
    expect(buttons("Берёзкин Олег Иванович")).toEqual(["Добавить в справочник", "Это то же, что…", "Убрать"]);
    expect(buttons("тула примерная 5")).toEqual(["Добавить в справочник", "Убрать"]);  // адресов в справочнике нет
  });

  it("читается при открытии вкладки; пустая и отказ говорят словами", async () => {
    const card = await openCard("ООО «Ромашка»");
    expect(calls.some((call) => call.url.endsWith("/history"))).toBe(false);
    fireEvent.click(within(card).getByRole("tab", { name: "История" }));
    expect(await within(card).findByText("Изменений в справочнике ещё не было")).toBeInTheDocument();
    fireEvent.click(within(card).getByRole("tab", { name: "Карточка" }));
    answer = (call) => call.url.endsWith("/history") ? json({ events: [event("shipping.customer_edited", { before_kpp: "", after_kpp: "770001001" })], more: true }) : undefined;
    fireEvent.click(within(card).getByRole("tab", { name: "История" }));
    expect(await within(card).findByText("КПП: — → 770001001")).toBeInTheDocument();
    expect(within(card).getByText("Заказчик исправлен")).toBeInTheDocument();
    expect(within(card).getByText(/Показаны последние 1/)).toBeInTheDocument();
  });
});

it("самовывоз узнаётся в любом написании, похожие слова — нет", () => {
  for (const text of ["Самовывоз", "само вывоз", "САМОВЫВОЗ со склада", "сами заберут"]) expect(isPickupText(text)).toBe(true);
  for (const text of ["г. Тула, ул. Мира, д. 1", "СДЭК", ""]) expect(isPickupText(text)).toBe(false);
});
