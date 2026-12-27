import { cleanup, createEvent, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, type Principal } from "./api";
import { historyLines, historyTitle, lateRefusal } from "./CustomerCard";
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

/** Клавиша через `gap` мс после прежней (время — её собственное) и то, что сделал бы браузер, если её не отменили: знак встаёт в поле,
 *  Enter нажимает кнопку или отправляет форму, пробел выбирает и нажимает. */
let clock = 1_000_000;
function press(target: Element, key: string, gap: number) {
  clock += gap;
  const event = createEvent.keyDown(target, { key });
  Object.defineProperty(event, "timeStamp", { value: clock });
  if (!fireEvent(target, event)) return;
  const field = target instanceof HTMLTextAreaElement || (target instanceof HTMLInputElement && target.type !== "radio") ? target : null;
  if (field && key.length === 1) fireEvent.change(field, { target: { value: field.value + key } });
  else if (target instanceof HTMLButtonElement && (key === "Enter" || key === " ")) fireEvent.click(target);
  else if (key === "Enter" && !(target instanceof HTMLTextAreaElement)) { const form = target.closest("form"); if (form) fireEvent.submit(form); }
}
/** Скан этикетки: код очередью и конец — Enter, как у наших сканеров; бывает и Tab с Enter следом. */
const scanInto = (target: Element, tail = ["Enter"]) => { clock += 5000; for (const key of [..."FRX.831.KB2.3", ...tail]) press(target, key, 8); };
const typeInto = (target: Element, text: string) => { clock += 5000; for (const key of text) press(target, key, 120); };

describe("скан сканером", () => {
  const REFUSED = "Скан не принят: здесь заполняют руками";
  it.each([["Enter", ["Enter"]], ["Tab и Enter", ["Tab", "Enter"]]])("в окне правки (конец — %s): название прежнее, не записано; набранное руками цело и сохраняется", async (_name, tail) => {
    const card = await openCard("ООО «Ромашка»");
    fireEvent.click(within(card).getByRole("button", { name: "Изменить…" }));
    const form = await screen.findByRole("dialog", { name: "Реквизиты заказчика" });
    const name = within(form).getByLabelText("Название");
    typeInto(name, " 2");
    scanInto(name, tail);
    expect(name).toHaveValue("ООО «Ромашка» 2");
    expect(within(form).getByRole("alert")).toHaveTextContent(REFUSED);
    scanInto(within(form).getByLabelText("Комментарий"), tail);
    expect(within(form).getByLabelText("Комментарий")).toHaveValue("До 17:00");
    scanInto(within(form).getByLabelText("Способ доставки по умолчанию"), tail);
    scanInto(within(form).getByRole("button", { name: "Сохранить" }), tail);
    expect(writes()).toEqual([]);
    clock += 5000; press(name, "Enter", 0);  // рукой Enter сохраняет как всегда
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body).toEqual({ version: 3, name: "ООО «Ромашка» 2" });
  });

  it("в окне нового заказчика и на его кнопке — никого не заводит", async () => {
    await page();
    fireEvent.click(screen.getByRole("button", { name: "+ Заказчик" }));
    const form = screen.getByRole("dialog", { name: "Новый заказчик" });
    for (const target of [within(form).getByLabelText("Название"), within(form).getByLabelText("ИНН"), within(form).getByRole("button", { name: "Завести заказчика" })]) scanInto(target);
    expect(within(form).getByLabelText("Название")).toHaveValue("");
    expect(within(form).getByLabelText("ИНН")).toHaveValue("");
    expect(writes()).toEqual([]);
    expect(screen.getByRole("dialog", { name: "Новый заказчик" })).toBeInTheDocument();
  });

  it("в окне «Это то же, что…» с единственной выбранной записью — ничего не относит", async () => {
    cards.b = { ...BIRCH, address_records: [address("a9", "г. Тула, ул. Примерная, д. 5", { main: true })] } as unknown as Customer;
    const card = await openCard("ООО «Берёзка»");
    fireEvent.click(within(within(card).getAllByText("г. Тула, ул. Примерная, д. 5")[0].closest("tr")!).getByRole("button", { name: "Это то же, что…" }));
    const pick = screen.getByRole("dialog", { name: "Это то же, что…" });
    expect(within(pick).getByRole("radio")).toBeChecked();
    for (const target of [within(pick).getByRole("radio"), within(pick).getByRole("button", { name: "Отнести к записи" })]) scanInto(target);
    expect(within(pick).getAllByRole("alert")[0]).toHaveTextContent(REFUSED);
    expect(writes()).toEqual([]);
    clock += 5000; press(within(pick).getByRole("radio"), "Enter", 0);
    await waitFor(() => expect(writes()).toHaveLength(1));
  });

  it("после скана слова сервера видны: «Это то же, что…» — скан, выбор мышью, отказ 409 и 422", async () => {
    cards.b = { ...BIRCH, address_records: [address("a9", "г. Тула, ул. Примерная, д. 5", { main: true }), address("a8", "г. Клин, ул. Старая, д. 3")] } as unknown as Customer;
    const card = await openCard("ООО «Берёзка»");
    fireEvent.click(within(within(card).getAllByText("г. Тула, ул. Примерная, д. 5")[0].closest("tr")!).getByRole("button", { name: "Это то же, что…" }));
    const pick = screen.getByRole("dialog", { name: "Это то же, что…" });
    const radio = within(pick).getByRole("radio", { name: "г. Клин, ул. Старая, д. 3" });
    for (const [status, detail] of [[409, "Адрес в архиве: сначала верните его"], [422, "Выберите запись справочника"]] as const) {
      answer = (call) => call.url.endsWith("/same") ? json({ detail }, status) : undefined;
      scanInto(radio);
      expect(within(pick).getByRole("alert")).toHaveTextContent(REFUSED);
      fireEvent.click(within(pick).getAllByRole("radio").find((item) => !(item as HTMLInputElement).checked)!);
      expect(within(pick).queryByRole("alert")).toBeNull();  // мышью ответили — о скане больше не говорим
      scanInto(radio);
      fireEvent.click(within(pick).getByRole("button", { name: "Отнести к записи" }));  // и сразу кнопкой после скана
      await waitFor(() => expect(within(pick).getByRole("alert").textContent).toBe(detail));
      scanInto(radio);
      expect(within(pick).getByRole("alert").textContent).toBe(`${detail}. ${REFUSED}`);  // новый скан слов сервера не прячет
    }
  });

  it("после скана слова сервера видны: реквизиты — общий отказ 409 и 500, вставка снимает слова о скане", async () => {
    const card = await openCard("ООО «Ромашка»");
    fireEvent.click(within(card).getByRole("button", { name: "Изменить…" }));
    const form = await screen.findByRole("dialog", { name: "Реквизиты заказчика" });
    const comment = within(form).getByLabelText("Комментарий");
    for (const [status, detail] of [[409, "Заказчик в архиве: сначала верните его"], [500, "Сбой ERP, повторите"]] as const) {
      answer = (call) => call.method === "PUT" ? json({ detail }, status) : undefined;
      scanInto(comment);
      expect(within(form).getByRole("alert")).toHaveTextContent(REFUSED);
      fireEvent.change(comment, { target: { value: `Вставлено ${status}` } });
      expect(within(form).queryByRole("alert")).toBeNull();
      scanInto(comment);
      fireEvent.click(within(form).getByRole("button", { name: "Сохранить" }));
      await waitFor(() => expect(within(form).getByRole("alert").textContent).toContain(detail));
      expect(within(form).queryByText(new RegExp(REFUSED))).toBeNull();
    }
  });

  it("на вопросе об архиве и на кнопках карточки — ничего не нажимает", async () => {
    const card = await openCard("ООО «Берёзка»");
    for (const name of ["Убрать: Самовывоз", "Изменить…", "В архив…", "Закрыть"]) scanInto(within(card).getByRole("button", { name }));
    expect(within(card).getByRole("alert")).toHaveTextContent("Скан не принят: в карточке заказчика ничего не сканируют.");
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    fireEvent.click(within(card).getByRole("button", { name: "В архив…" }));
    const question = await screen.findByRole("dialog", { name: "Убрать в архив: ООО «Берёзка»?" });
    for (const name of ["Отмена", "Убрать в архив"]) scanInto(within(question).getByRole("button", { name }));
    expect(question).toBeInTheDocument();
    expect(writes()).toEqual([]);
  });
});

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
    fireEvent.change(screen.getByPlaceholderText("Название, ИНН, № проекта или получатель"), { target: { value: "7700000016" } });
    expect(screen.getByText("ООО «Ромашка»")).toBeInTheDocument();
    expect(screen.queryByText("ООО «Берёзка»")).toBeNull();
    fireEvent.change(screen.getByPlaceholderText("Название, ИНН, № проекта или получатель"), { target: { value: "921К.3" } });
    expect(screen.getByText("ООО «Берёзка»")).toBeInTheDocument();
    expect(screen.queryByText("ООО «Ромашка»")).toBeNull();
  });

  it("ищет и по накопленному: получатель и адрес, ещё не разобранные, и записанный адрес, хоть он и не основной", async () => {
    await page();
    const search = screen.getByPlaceholderText("Название, ИНН, № проекта или получатель");
    for (const [query, found, other] of [["Берёзкин", "ООО «Берёзка»", "ООО «Ромашка»"], ["Примерная", "ООО «Берёзка»", "ООО «Ромашка»"], ["Калуга", "ООО «Ромашка»", "ООО «Берёзка»"], ["Иванов Иван", "ООО «Ромашка»", "ООО «Берёзка»"]]) {
      fireEvent.change(search, { target: { value: query } });
      expect(screen.getByText(found)).toBeInTheDocument();
      expect(screen.queryByText(other)).toBeNull();
    }
    fireEvent.change(search, { target: { value: "zzz" } });
    expect(screen.getByText("Ничего не найдено — измените поиск")).toBeInTheDocument();
  });

  it("проекты записаны за архивным: видно в строке, «Это тот же» отдаёт их насовсем, «Отменить» возвращает", async () => {
    const lent = [{ customer_id: "g", name: "ООО «Астра Приборы»", source: "Астра Приборы", projects: ["951К.1", "951К.2"] }];
    list = [GONE, BIRCH, { ...DAISY, lent, projects: ["951К.1", "951К.2"] }];
    await page();
    expect(screen.getByRole("columnheader", { name: /За архивным/ })).toBeInTheDocument();
    fireEvent.click(within(rowOf("ООО «Ромашка»")).getByRole("button", { name: /^2\sпроекта$/ }));
    const window_ = await screen.findByRole("dialog", { name: "Проекты записаны за архивным" });
    expect(screen.getAllByRole("dialog")).toHaveLength(1);  // карточку щелчок не открыл
    expect(within(window_).getByText("951К.1, 951К.2")).toBeInTheDocument();
    answer = (call) => call.url.endsWith("/names") ? (list = [GONE, BIRCH, DAISY], json({ customer: { ...DAISY, lent: [] }, undo: { source: "Астра Приборы", projects: ["951К.1", "951К.2"] } })) : undefined;
    fireEvent.click(within(window_).getByRole("button", { name: "Это тот же" }));
    expect(await screen.findByText("Отнесено: ООО «Астра Приборы», в архиве → ООО «Ромашка», 2 проекта")).toBeInTheDocument();
    expect(writes()).toEqual([{ url: `${URL_}/r/names`, method: "POST", body: { source: "Астра Приборы", projects: ["951К.1", "951К.2"] } }]);
    expect(screen.queryByRole("dialog")).toBeNull();
    await waitFor(() => expect(screen.queryByRole("columnheader", { name: /За архивным/ })).toBeNull());  // таких больше нет — нет и колонки
    fireEvent.click(screen.getByRole("button", { name: "Отменить" }));
    await waitFor(() => expect(writes()[1]).toEqual({ url: `${URL_}/r/names/remove`, method: "POST", body: { source: "Астра Приборы", projects: ["951К.1", "951К.2"] } }));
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

describe("записанный ИНН меняется только после вопроса", () => {
  const change = async (inn: string) => {
    const card = await openCard("ООО «Ромашка»");
    fireEvent.click(within(card).getByRole("button", { name: "Изменить…" }));
    const form = await screen.findByRole("dialog", { name: "Реквизиты заказчика" });
    fireEvent.change(within(form).getByLabelText("ИНН"), { target: { value: inn } });
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить" }));
    return form;
  };

  it("другой ИНН: в вопросе оба номера; «Отмена» ничего не пишет и оставляет введённое", async () => {
    const form = await change("7700000048");
    const question = await screen.findByRole("dialog", { name: "Заменить ИНН?" });
    expect(question).toHaveTextContent("записан ИНН 7700000016, а в форме — 7700000048");
    fireEvent.click(within(question).getByRole("button", { name: "Отмена" }));
    await waitFor(() => expect(within(form).getByRole("button", { name: "Сохранить" })).toBeEnabled());
    expect(writes()).toEqual([]);
    expect(within(form).getByLabelText("ИНН")).toHaveValue("7700000048");
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить" }));
    fireEvent.click(within(await screen.findByRole("dialog", { name: "Заменить ИНН?" })).getByRole("button", { name: "Заменить ИНН" }));
    await waitFor(() => expect(writes()).toEqual([{ url: `${URL_}/r`, method: "PUT", body: { version: 3, inn: "7700000048" } }]));
  });

  it("стереть ИНН — тоже вопрос", async () => {
    await change("");
    expect(await screen.findByRole("dialog", { name: "Стереть ИНН?" })).toBeInTheDocument();
    expect(writes()).toEqual([]);
  });

  it("первый ИНН — без вопроса", async () => {
    const card = await openCard("ООО «Берёзка»");
    fireEvent.click(within(card).getByRole("button", { name: "Изменить…" }));
    const form = await screen.findByRole("dialog", { name: "Реквизиты заказчика" });
    fireEvent.change(within(form).getByLabelText("ИНН"), { target: { value: "7700000048" } });
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(writes()).toHaveLength(1));
  });
});

it("служебное решения о названии («что было накоплено до него») в истории не показывается", () => {
  const event = { id: "e", event_type: "shipping.customer_name_added", actor: "Менеджер", occurred_at: "2026-12-27T10:00:00+01:00",
    details: { customer: "ООО «Ромашка»", source: "Приборы", projects: 1, known_values: { "0f0c": [3, "901К.1", "2026-12-25T10:00:00"] } } };
  expect(historyLines(event, DAISY)).toEqual(["как на проекте: Приборы", "привязано проектов: 1"]);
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

  it("исправление накопленного идёт со свежей версией: значение успели убрать и вернуть — отказ, затем «Добавить» проходит", async () => {
    const card = await openCard("ООО «Берёзка»");
    let version = 1;
    const refusal = "Телефон: укажите номер или оставьте пустым";
    answer = (call) => !call.url.endsWith("/v2/add") ? undefined : call.body.version !== version ? json({ detail: "Значение уже разобрал кто-то другой: обновите данные" }, 409)
      : (call.body.contact as Record<string, unknown>).phone ? undefined : json({ detail: refusal }, 422);
    fireEvent.click(within(within(card).getByText("Берёзкин Олег").closest("tr")!).getByRole("button", { name: "Добавить в справочник" }));
    const form = await screen.findByRole("dialog", { name: "Новый получатель" });
    version = 3;  // убрали и вернули
    cards.b = { ...BIRCH, unsorted: BIRCH.unsorted.map((item) => item.id === "v2" ? { ...item, version } : item) };
    fireEvent.change(within(form).getByLabelText("Телефон"), { target: { value: "+7 900 000-00-05" } });
    fireEvent.click(within(form).getByRole("button", { name: "Добавить" }));
    expect(await within(form).findByText("Значение уже разобрал кто-то другой. Показаны свежие данные")).toBeInTheDocument();
    expect(within(form).getByLabelText("Телефон")).toHaveValue("+7 900 000-00-05");
    fireEvent.click(within(form).getByRole("button", { name: "Добавить" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Новый получатель" })).toBeNull());
    expect(writes().map((call) => call.body.version)).toEqual([1, 1, 3]);
  });

  it("исправляемого значения больше нет — окно закрывается со словами сервера", async () => {
    const card = await openCard("ООО «Берёзка»");
    answer = (call) => call.url.endsWith("/v2/add") ? json({ detail: "Телефон: укажите номер" }, 422) : undefined;
    fireEvent.click(within(within(card).getByText("Берёзкин Олег").closest("tr")!).getByRole("button", { name: "Добавить в справочник" }));
    const form = await screen.findByRole("dialog", { name: "Новый получатель" });
    cards.b = { ...BIRCH, unsorted: BIRCH.unsorted.filter((item) => item.id !== "v2") };
    answer = (call) => call.url.endsWith("/v2/add") ? json({ detail: "Значение уже разобрал кто-то другой: обновите данные" }, 409) : undefined;
    fireEvent.click(within(form).getByRole("button", { name: "Добавить" }));
    expect(await within(card).findByText("Значение уже разобрал кто-то другой. Показаны свежие данные")).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: "Новый получатель" })).toBeNull();
  });

  it("отказ после закрытия карточки виден на реестре", async () => {
    const card = await openCard("ООО «Берёзка»");
    let release: (response: Response) => void = () => undefined;
    answer = (call) => call.url.endsWith("/hide") ? new Promise<Response>((resolve) => { release = resolve; }) : undefined;
    fireEvent.click(within(card).getByRole("button", { name: "Убрать: Самовывоз" }));
    fireEvent.click(within(card).getByRole("button", { name: "Закрыть" }));
    release(json({ detail: "Заказчик в архиве: сначала верните его" }, 409));
    expect(await screen.findByRole("alert")).toHaveTextContent("Не сохранено. ООО «Берёзка»: Заказчик в архиве: сначала верните его");
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Понятно" }));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(lateRefusal("ООО «Берёзка»", new TypeError("fetch"))).toMatch(/проверьте, записалось ли$/);  // связь оборвалась: «не сохранено» было бы догадкой
    expect(lateRefusal("ООО «Берёзка»", new ApiError("Сбой", 500))).not.toContain("Не сохранено");
  });

  it("поздний отказ снимает удавшееся сохранение того же заказчика — не открытие карточки и не чужое сохранение", async () => {
    let release: (response: Response) => void = () => undefined;
    const later = (call: Call) => call.url.endsWith("/hide") ? new Promise<Response>((resolve) => { release = resolve; }) : undefined;
    let card = await openCard("ООО «Берёзка»");
    answer = later;
    fireEvent.click(within(card).getByRole("button", { name: "Убрать: Самовывоз" }));
    fireEvent.click(within(card).getByRole("button", { name: "Закрыть" }));
    release(json({ detail: "Заказчик в архиве: сначала верните его" }, 409));
    const banner = /Не сохранено\. ООО «Берёзка»/;
    await screen.findByText(banner);
    answer = () => undefined;
    const reopen = async (name: string) => { fireEvent.click(rowOf(name)); const found = await screen.findByRole("dialog", { name: `Заказчик ${name}` }); await within(found).findByText("ИНН"); return found; };
    card = await reopen("ООО «Ромашка»");
    fireEvent.click(within(card).getByRole("button", { name: "Снять отметку" }));
    await within(card).findByText("Отметка о проверке снята");
    fireEvent.click(within(card).getByRole("button", { name: "Закрыть" }));
    card = await reopen("ООО «Берёзка»");
    expect(screen.getByText(banner)).toBeInTheDocument();
    fireEvent.click(within(card).getByRole("button", { name: "Отметить" }));
    await within(card).findByText("Заказчик проверен");
    expect(screen.queryByText(banner)).toBeNull();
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
    fireEvent.click(await screen.findByRole("button", { name: "Понятно" }));  // карточка видна, когда окно правки закроется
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
  it("ИНН и КПП — только свои знаки и длина; отказ под полем без запроса", async () => {
    await page();
    fireEvent.click(screen.getByRole("button", { name: "+ Заказчик" }));
    const form = screen.getByRole("dialog", { name: "Новый заказчик" });
    const [inn, kpp] = [within(form).getByLabelText("ИНН"), within(form).getByLabelText("КПП")];
    fireEvent.change(within(form).getByLabelText("Название"), { target: { value: "ООО «Лютик»" } });
    fireEvent.change(inn, { target: { value: "ИНН 7700 00001" } });
    fireEvent.change(kpp, { target: { value: "7700-01" } });
    expect(inn).toHaveValue("770000001"); expect(kpp).toHaveValue("770001");
    fireEvent.click(within(form).getByRole("button", { name: "Завести заказчика" }));
    expect(within(form).getAllByRole("alert").map((item) => item.textContent)).toEqual(["ИНН — 10 цифр у организации или 12 у предпринимателя", "КПП — 9 знаков, например 770101001"]);
    expect(writes()).toEqual([]);
    fireEvent.change(inn, { target: { value: "7700000016" } });
    fireEvent.change(kpp, { target: { value: "7700ab001" } });  // буквы на 5–6 месте бывают
    fireEvent.click(within(form).getByRole("button", { name: "Завести заказчика" }));
    await waitFor(() => expect(writes()[0]?.body).toEqual({ name: "ООО «Лютик»", inn: "7700000016", kpp: "7700AB001" }));
  });

  it("окно закрыли раньше ответа — карточка сама не открывается, заказчик в списке", async () => {
    await page();
    fireEvent.click(screen.getByRole("button", { name: "+ Заказчик" }));
    const form = screen.getByRole("dialog", { name: "Новый заказчик" });
    fireEvent.change(within(form).getByLabelText("Название"), { target: { value: "ООО «Лютик»" } });
    let release: (response: Response) => void = () => undefined;
    answer = (call) => call.method === "POST" ? new Promise<Response>((resolve) => { release = resolve; }) : undefined;
    fireEvent.click(within(form).getByRole("button", { name: "Завести заказчика" }));
    fireEvent.click(within(form).getByRole("button", { name: "Отмена" }));
    fireEvent.click(await screen.findByRole("button", { name: "Закрыть без сохранения" }));
    release(json({ customer: customer("n", "ООО «Лютик»"), notice: null }));
    expect(await screen.findByText("ООО «Лютик»")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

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

  it("название с проектов и отвязанный проект читаются словами", () => {
    const unlinked = event("shipping.customer_project_unlinked", { customer: "ООО «Ромашка»", project: "901К.1", source: "ООО «Клевер»" });
    expect([historyTitle(unlinked), historyLines(unlinked, DAISY)]).toEqual(["Проект отвязан от заказчика: на нём другое название", ["проект: 901К.1", "как на проекте: ООО «Клевер»"]]);
    const added = event("shipping.customer_name_added", { customer: "ООО «Ромашка»", source: "Ромашка завод", projects: 2 });
    expect([historyTitle(added), historyLines(added, DAISY)]).toEqual(["Название с проектов записано за заказчиком", ["как на проекте: Ромашка завод", "привязано проектов: 2"]]);
  });

  it("незнакомое поле — «прочее» и только словами: ни ключа, ни хеша, ни «true»", () => {
    const lines = (details: Record<string, unknown>) => historyLines(event("shipping.customer_edited", details), DAISY);
    expect(lines({ mystery_id: "0f8fad5b-d9cb-469f-a165-70867728950e", digest: "856872c13cf5a1", flag: true, flag2: "false", at: "2026-12-24T15:18:00", nested: { a: 1 } })).toEqual([]);
    expect(lines({ before_owner: "0f8fad5b-d9cb-469f-a165-70867728950e", after_owner: "7c9e6679-7425-40de-944b-e07fc1f90ae7" })).toEqual([]);
    expect(lines({ note: "Со слов менеджера", before_area: "Юг", after_area: "Север" })).toEqual(["прочее: Со слов менеджера", "прочее: Юг → Север"]);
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
