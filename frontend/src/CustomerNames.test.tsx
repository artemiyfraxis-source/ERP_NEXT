import { cleanup, createEvent, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Principal } from "./api";
import { reasonText, waysOf } from "./CustomerNames";
import { innInName, nameWithoutInn, type LooseName } from "./customersApi";
import { CustomersPage } from "./CustomersPage";

/* «Названия без заказчика»: что написано на проектах, а в справочнике за этим никого. Организации, ИНН и люди выдуманы. */

const who = (shipping: string) => ({ name: "Менеджер", email: "m@example.test", roles: ["pm"], access_level: "pm", permissions: { shipping, projects: "view" } }) as unknown as Principal;
const customer = (id: string, name: string, more = {}) => ({
  id, name, version: 3, inn: null, kpp: null, comment: "", default_terms: null, default_carrier: "", verified_at: null, verified_by: "", archived_at: null,
  names: [name], projects: [], shipments_count: 0, last_shipped_at: null, address_records: [], contact_records: [], unsorted: [], sorted: [], shipments: [], ...more,
});
const IRIS = [customer("i1", "ООО «Ирис»", { inn: "7700000087" }), customer("i2", "ООО «Ирис»", { inn: "7700000094" })];
const DAISY = customer("r", "ООО «Ромашка»", { inn: "7700000016", projects: ["901К.1"] });
const GONE = customer("g", "ООО «Астра Приборы»", { archived_at: "2026-11-12T10:00:00+01:00" });
const loose = (name: string, reason = "unknown", more = {}): LooseName => ({ name, reason, projects: ["926К.1"], shipments: 0, last_used_at: "2026-12-20T12:00:00+01:00", candidates: [], ...more });
const CLOVER = loose("Клевер завод", "unknown", { projects: ["926К.1", "926К.2"], shipments: 3 });
const TWINS = loose("Ирис", "ambiguous", { projects: ["927К.1"], candidates: IRIS.map(({ id, name }) => ({ id, name })) });
const ASTRA = loose("Астра Приборы", "archived", { projects: ["928К.1"], candidates: [{ id: "g", name: GONE.name }] });
const IP = loose("ИП Ландышев П. П., ИНН 500000000100", "unknown", { projects: ["929К.1"] });

type Call = { url: string; method: string; body: Record<string, unknown> };
let calls: Call[] = [];
let names: LooseName[] = [];
let list: unknown[] = [];
let answer: (call: Call) => Response | Promise<Response> | undefined = () => undefined;
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
const URL_ = "/api/shipping/customers";
const NAMES_URL = `${URL_}/names-without-customer`;
const writes = () => calls.filter((call) => call.method !== "GET");
const reads = (url: string) => calls.filter((call) => call.method === "GET" && call.url === url).length;

beforeEach(() => {
  window.history.replaceState({}, "", "/?section=customers&filter=names");
  localStorage.clear();
  vi.stubGlobal("innerWidth", 1920);
  calls = []; names = [CLOVER, TWINS, ASTRA, IP]; list = [GONE, ...IRIS, DAISY]; answer = () => undefined;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const call = { url: String(input), method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : {} };
    calls.push(call);
    const own = await answer(call);
    if (own) return own;
    if (call.url === NAMES_URL) return json({ names });
    if (call.url === `${URL_}?archived=true`) return json({ customers: list });
    return json({ detail: "Не найдено" }, 404);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const page = async (shipping = "edit") => { render(<CustomersPage principal={who(shipping)} />); return screen.findByRole("region", { name: "Названия без заказчика" }); };
const rowOf = (name: string) => screen.getByText(name).closest("tr")!;
const buttons = (name: string) => within(rowOf(name)).queryAllByRole("button").map((item) => item.textContent?.replace(/\u00a0/g, " "));
/** Сервер принял решение: названия больше нет, заказчик — в ответе. */
const accept = (name: string, made: unknown, notice: string | null = null) => { names = names.filter((item) => item.name !== name); return json({ customer: made, notice }); };

it("отбор стоит последним в ряду и только когда есть что решать; выбор меняет таблицу", async () => {
  window.history.replaceState({}, "", "/?section=customers");
  render(<CustomersPage principal={who("edit")} />);
  const chip = await screen.findByRole("button", { name: "Названия без заказчика · 4" });
  const row = [...chip.parentElement!.querySelectorAll("button")];
  expect(row[row.length - 1]).toBe(chip);
  expect(chip).toHaveClass("cust-loose");
  fireEvent.click(chip);
  expect(await screen.findByRole("region", { name: "Названия без заказчика" })).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Заказчики" })).toBeNull();
  cleanup();
  names = [];
  window.history.replaceState({}, "", "/?section=customers");
  render(<CustomersPage principal={who("edit")} />);
  await screen.findByRole("region", { name: "Заказчики" });
  await waitFor(() => expect(reads(NAMES_URL)).toBe(2));
  expect(screen.queryByRole("button", { name: /Названия без заказчика/ })).toBeNull();
});

it("строка: название как написано, почему, похожие с ИНН, ссылки на проекты, отправки, дата", async () => {
  await page();
  const clover = rowOf("Клевер завод");
  for (const text of ["нет в справочнике", "3", "20.12.2026"]) expect(within(clover).getByText(text)).toBeInTheDocument();
  expect(within(clover).getAllByRole("link").map((item) => item.getAttribute("href"))).toEqual(["?section=projects&project=926%D0%9A.1", "?section=projects&project=926%D0%9A.2"]);
  expect(within(rowOf("Ирис")).getByText("подходит нескольким: впишите ИНН в название на проекте")).toBeInTheDocument();
  expect(within(rowOf("Ирис")).getByText("ООО «Ирис», ИНН 7700000087")).toBeInTheDocument();
  expect(within(rowOf("Ирис")).getByText("ООО «Ирис», ИНН 7700000094")).toBeInTheDocument();
  expect(within(rowOf("Астра Приборы")).getByText("заказчик в архиве")).toBeInTheDocument();
});

it("действия — только те, что сервер может принять", async () => {
  await page();
  expect(buttons("Клевер завод")).toEqual(["Завести заказчика", "Это тот же, что…"]);
  expect(buttons("Ирис")).toEqual(["ООО «Ирис», ИНН 7700000087", "ООО «Ирис», ИНН 7700000094"]);  // решать нечем: только посмотреть похожих
  expect(buttons("Астра Приборы")).toEqual(["ООО «Астра Приборы»", "Вернуть из архива", "Это тот же, что…"]);
  const ways = (item: LooseName) => Object.entries(waysOf(item)).filter(([, value]) => value).map(([key]) => key);
  expect(ways(loose("Ирис, ИНН 500000000100", "other_inn"))).toEqual(["create", "inn"]);
  expect(ways({ ...ASTRA, name: "Астра Приборы, ИНН 500000000100" })).toEqual(["inn", "restore"]);
  expect(ways(loose("Лютик, ИНН 7700000017"))).toEqual(["create", "same"]);  // контрольные цифры неверны — всё равно что без ИНН
  expect(buttons(IP.name)).toEqual(["Завести заказчика", "Вписать ИНН заказчику…"]);
  expect(ways({ ...ASTRA, candidates: [...ASTRA.candidates, { id: "g2", name: "ООО «Астра Приборы»" }] })).toEqual(["same"]);
  expect(ways(loose("Самовывоз"))).toEqual([]);
});

it("незнакомая причина читается по-русски и строку не ломает", async () => {
  names = [loose("Лютик", "brand_new_reason", { projects: undefined, candidates: undefined }), loose("Пион, ИНН 500000000100", "other_inn")];
  await page();
  expect(within(rowOf("Лютик")).getByText("нет в справочнике")).toBeInTheDocument();
  expect(buttons("Лютик")).toEqual(["Завести заказчика", "Это тот же, что…"]);
  expect(within(rowOf("Пион, ИНН 500000000100")).getByText("у заказчика с таким названием не записан этот ИНН — впишите ИНН в его карточке")).toBeInTheDocument();
  expect(screen.queryByText(/brand_new_reason/)).toBeNull();
  expect(reasonText(loose("Самовывоз"))).toBe("это способ доставки: исправьте заказчика на проекте");
});

describe("«Завести заказчика»", () => {
  it("название и ИНН — из текста, исходный текст уходит без изменений; строка уходит, заказчик в реестре, замечание видно", async () => {
    await page();
    fireEvent.click(within(rowOf(IP.name)).getByRole("button", { name: "Завести заказчика" }));
    const form = await screen.findByRole("dialog", { name: "Завести заказчика" });
    expect(within(form).getByLabelText("Название")).toHaveValue("ИП Ландышев П. П.");
    expect(within(form).getByLabelText("ИНН")).toHaveValue("500000000100");
    expect(within(form).getByLabelText("ИНН")).toBeDisabled();
    const made = customer("n", "ИП Ландышев П. П.", { inn: "500000000100", projects: ["929К.1"] });
    answer = (call) => call.method === "POST" ? accept(IP.name, made, "Так раньше назывался заказчик «ООО «Лютик»»: проверьте, что это не он") : undefined;
    fireEvent.click(within(form).getByRole("button", { name: "Завести заказчика" }));
    expect(await screen.findByText("Заведён: ИП Ландышев П. П. — 1 проект")).toBeInTheDocument();
    expect(writes()).toEqual([{ url: `${URL_}/from-name`, method: "POST", body: { source: IP.name, name: "ИП Ландышев П. П.", inn: "500000000100" } }]);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByText(IP.name)).toBeNull();
    expect(screen.getByText(/Так раньше назывался заказчик/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Все · 4" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Названия без заказчика · 3" })).toBeInTheDocument();
  });

  it("одно «ИНН …» без названия: название вписывают; ИНН с ошибкой не подставляется", async () => {
    names = [loose("ИНН 7700000048"), loose("Лютик, ИНН 7700000017")];
    await page();
    fireEvent.click(within(rowOf("ИНН 7700000048")).getByRole("button", { name: "Завести заказчика" }));
    let form = await screen.findByRole("dialog", { name: "Завести заказчика" });
    expect(within(form).getByLabelText("ИНН")).toHaveValue("7700000048");
    fireEvent.click(within(form).getByRole("button", { name: "Завести заказчика" }));
    expect(within(form).getByText("Укажите название заказчика")).toBeInTheDocument();
    fireEvent.click(within(form).getByRole("button", { name: "Отмена" }));
    fireEvent.click(within(rowOf("Лютик, ИНН 7700000017")).getByRole("button", { name: "Завести заказчика" }));
    form = await screen.findByRole("dialog", { name: "Завести заказчика" });
    expect(within(form).getByLabelText("Название")).toHaveValue("Лютик");
    expect(within(form).getByLabelText("ИНН")).toHaveValue("");
    expect(writes()).toEqual([]);
  });

  it("второй менеджер: слова сервера, список и реестр перечитаны, окно закрыто", async () => {
    await page();
    fireEvent.click(within(rowOf("Клевер завод")).getByRole("button", { name: "Завести заказчика" }));
    const form = await screen.findByRole("dialog", { name: "Завести заказчика" });
    const said = "Название уже отнесено к заказчику «ООО «Клевер»»";
    answer = (call) => { if (call.method !== "POST") return undefined; names = names.filter((item) => item !== CLOVER); list = [...list, customer("k", "ООО «Клевер»", { projects: CLOVER.projects })]; return json({ detail: said }, 409); };
    fireEvent.click(within(form).getByRole("button", { name: "Завести заказчика" }));
    expect(await screen.findByText(said)).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByText("Клевер завод")).toBeNull();
    expect(await screen.findByRole("button", { name: "Все · 4" })).toBeInTheDocument();
    expect(writes()).toHaveLength(1);
  });

  it("другой отказ остаётся в окне, введённое цело", async () => {
    await page();
    fireEvent.click(within(rowOf("Клевер завод")).getByRole("button", { name: "Завести заказчика" }));
    const form = await screen.findByRole("dialog", { name: "Завести заказчика" });
    fireEvent.change(within(form).getByLabelText("Комментарий"), { target: { value: "Из проекта" } });
    answer = (call) => call.method === "POST" ? json({ detail: "Проектов с этим названием стало больше: повторите действие" }, 409) : undefined;
    fireEvent.click(within(form).getByRole("button", { name: "Завести заказчика" }));
    expect(await within(form).findByText("Проектов с этим названием стало больше: повторите действие")).toBeInTheDocument();
    expect(within(form).getByLabelText("Комментарий")).toHaveValue("Из проекта");
    expect(within(form).getByLabelText("Название")).not.toBeInvalid();  // отказ всей команды, а не названия
    const taken = "Заказчик с таким названием уже есть: «ООО «Клевер завод»». Другая организация — укажите ИНН у обеих";
    answer = (call) => call.method === "POST" ? json({ detail: taken }, 409) : undefined;
    fireEvent.click(within(form).getByRole("button", { name: "Завести заказчика" }));
    expect(await within(form).findByText(taken)).toBeInTheDocument();
    expect(within(form).getByLabelText("Название")).toBeInvalid();
  });

  it("два замечания сервера видны целиком", async () => {
    await page();
    fireEvent.click(within(rowOf("Клевер завод")).getByRole("button", { name: "Завести заказчика" }));
    const form = await screen.findByRole("dialog", { name: "Завести заказчика" });
    const notice = "Так раньше назывался заказчик «ООО «Лютик»»: проверьте, что это не он. ИНН в названии не проходит проверку — не записан";
    answer = (call) => call.method === "POST" ? accept("Клевер завод", customer("n", "Клевер завод"), notice) : undefined;
    fireEvent.click(within(form).getByRole("button", { name: "Завести заказчика" }));
    expect(await screen.findByText(notice)).toBeInTheDocument();
  });
});

describe("«Это тот же, что…»", () => {
  const openPick = async (name: string) => { fireEvent.click(within(rowOf(name)).getByRole("button", { name: "Это тот же, что…" })); return screen.findByRole("dialog", { name: "Это тот же, что…" }); };

  it("похожие первыми, остальные поиском; архивных в выборе нет; уходит исходный текст", async () => {
    const source = "Ирис завод";
    names = [loose(source)];
    await page();
    const pick = await openPick(source);
    expect(within(pick).getAllByRole("heading", { level: 3 }).map((item) => item.textContent)).toEqual(["Похожие", "Остальные"]);
    expect(within(pick).getAllByRole("radio")).toHaveLength(3);
    expect(within(pick).queryByText("ООО «Астра Приборы»")).toBeNull();
    fireEvent.click(within(pick).getByRole("button", { name: "Отнести к заказчику" }));
    expect(within(pick).getByRole("alert")).toHaveTextContent("Выберите заказчика");
    fireEvent.change(within(pick).getByLabelText("Найти заказчика"), { target: { value: "ромашка" } });
    fireEvent.click(within(pick).getByRole("radio"));
    answer = (call) => call.method === "POST" ? accept(source, DAISY) : undefined;
    fireEvent.click(within(pick).getByRole("button", { name: "Отнести к заказчику" }));
    expect(await screen.findByText("Отнесено: ООО «Ромашка» — 1 проект")).toBeInTheDocument();
    expect(writes()).toEqual([{ url: `${URL_}/r/names`, method: "POST", body: { source } }]);
    expect(await screen.findByText("За каждым названием на проектах и отправках есть заказчик.")).toBeInTheDocument();
  });

  it("отказ — словами сервера и в окне, выбор цел", async () => {
    await page();
    const pick = await openPick("Клевер завод");
    const said = "Заказчик в архиве: сначала верните его";
    answer = (call) => call.method === "POST" ? json({ detail: said }, 409) : undefined;
    fireEvent.click(within(pick).getByRole("radio", { name: /Ромашка/ }));
    fireEvent.click(within(pick).getByRole("button", { name: "Отнести к заказчику" }));
    expect(await within(pick).findByText(said)).toBeInTheDocument();
    expect(within(pick).getByRole("radio", { name: /Ромашка/ })).toBeChecked();
  });

  it("окно закрыли раньше ответа: отказ виден на странице, решённое название уходит из списка", async () => {
    await page();
    let release: (response: Response) => void = () => undefined;
    const slow = (call: Call) => call.method === "POST" ? new Promise<Response>((resolve) => { release = resolve; }) : undefined;
    let pick = await openPick("Клевер завод");
    answer = slow;
    fireEvent.click(within(pick).getByRole("radio", { name: /Ромашка/ }));
    fireEvent.click(within(pick).getByRole("button", { name: "Отнести к заказчику" }));
    fireEvent.click(within(pick).getByRole("button", { name: "Отмена" }));
    answer = () => undefined;
    release(json({ detail: "Заказчик в архиве: сначала верните его" }, 409));
    expect(await screen.findByText("Не сохранено. Клевер завод: Заказчик в архиве: сначала верните его")).toBeInTheDocument();
    pick = await openPick("Клевер завод");
    answer = slow;
    fireEvent.click(within(pick).getByRole("radio", { name: /Ромашка/ }));
    fireEvent.click(within(pick).getByRole("button", { name: "Отнести к заказчику" }));
    fireEvent.click(within(pick).getByRole("button", { name: "Отмена" }));
    answer = () => undefined;
    release(accept("Клевер завод", DAISY));
    await waitFor(() => expect(screen.queryByText("Клевер завод")).toBeNull());
    expect(screen.queryByText(/Не сохранено/)).toBeNull();  // удавшееся решение снимает прежний отказ
  });

  it("скан ничего не выбирает и не относит", async () => {
    await page();
    const pick = await openPick("Клевер завод");
    fireEvent.click(within(pick).getByRole("radio", { name: /Ромашка/ }));
    let clock = 1_000_000;
    const press = (target: Element, key: string) => {
      clock += 8;
      const event = createEvent.keyDown(target, { key });
      Object.defineProperty(event, "timeStamp", { value: clock });
      if (!fireEvent(target, event)) return;
      if (key === "Enter") fireEvent.submit(target.closest("form")!);
      else if (target instanceof HTMLInputElement && target.type === "search") fireEvent.change(target, { target: { value: target.value + key } });
    };
    const search = () => within(pick).getByLabelText("Найти заказчика");
    for (const target of [search, () => within(pick).getByRole("radio", { name: /Ромашка/ }), () => within(pick).getByRole("button", { name: "Отнести к заказчику" })]) {
      clock += 5000;
      const place = target();  // первые буквы скана успевают сузить список — потом он возвращается
      for (const key of [..."FRX.831.KB2.3", "Enter"]) press(place, key);
    }
    expect(search()).toHaveValue("");
    expect(within(pick).getByRole("radio", { name: /Ромашка/ })).toBeChecked();
    expect(within(pick).getAllByRole("alert")[0]).toHaveTextContent("Скан не принят");
    expect(writes()).toEqual([]);
  });
});

it("название с ИНН: «Вписать ИНН заказчику…» открывает карточку без запроса; вписали и закрыли — названия в списке нет", async () => {
  const plain = customer("p", "ИП Ландышев", { version: 1 });
  list = [...list, plain];
  await page();
  fireEvent.click(within(rowOf(IP.name)).getByRole("button", { name: "Вписать ИНН заказчику…" }));
  const pick = await screen.findByRole("dialog", { name: "Вписать ИНН заказчику" });
  expect(within(pick).getAllByRole("heading", { level: 3 }).map((item) => item.textContent)).toEqual(["Похожие", "Остальные"]);
  answer = (call) => call.method === "GET" && call.url === `${URL_}/p` ? json({ customer: plain })
    : call.method === "PUT" ? accept(IP.name, { ...plain, inn: "500000000100", version: 2 }) : undefined;
  fireEvent.click(within(pick).getByRole("radio", { name: /Ландышев/ }));
  fireEvent.click(within(pick).getByRole("button", { name: "Открыть карточку заказчика" }));
  const card = await screen.findByRole("dialog", { name: "Заказчик ИП Ландышев" });
  expect(writes()).toEqual([]);
  expect(screen.queryByRole("dialog", { name: "Вписать ИНН заказчику" })).toBeNull();
  expect(await within(card).findByText(/Если это он — «Изменить…» и ИНН 500000000100/)).toBeInTheDocument();
  fireEvent.click(within(card).getByRole("button", { name: "Изменить…" }));
  const form = await screen.findByRole("dialog", { name: "Реквизиты заказчика" });
  fireEvent.change(within(form).getByLabelText("ИНН"), { target: { value: "500000000100" } });
  fireEvent.click(within(form).getByRole("button", { name: "Сохранить" }));
  await within(card).findByText("Реквизиты сохранены");
  const before = reads(NAMES_URL);
  fireEvent.click(within(card).getByRole("button", { name: "Закрыть" }));
  await waitFor(() => expect(reads(NAMES_URL)).toBe(before + 1));
  expect(screen.queryByText(IP.name)).toBeNull();
  expect(writes().map((call) => call.url)).toEqual([`${URL_}/p`]);  // ни одного «/names»
});

describe("«Вернуть из архива»", () => {
  const back = { ...GONE, archived_at: null, version: 4 };
  const press = () => fireEvent.click(within(rowOf("Астра Приборы")).getByRole("button", { name: "Вернуть из архива" }));

  it("возвращает и тут же относит к нему проекты", async () => {
    await page();
    answer = (call) => call.url.endsWith("/restore") ? json({ customer: back, notice: null }) : call.url.endsWith("/names") ? accept("Астра Приборы", { ...back, projects: ["928К.1"] }) : undefined;
    press();
    expect(await screen.findByText("Возвращён из архива: ООО «Астра Приборы» — 1 проект")).toBeInTheDocument();
    expect(writes()).toEqual([{ url: `${URL_}/g/restore`, method: "POST", body: { version: 3 } }, { url: `${URL_}/g/names`, method: "POST", body: { source: "Астра Приборы" } }]);
    expect(screen.queryByText("Астра Приборы")).toBeNull();
    expect(screen.getByRole("button", { name: "В архиве · 0" })).toBeInTheDocument();
  });

  it("вернули, а название не отнеслось — сказано именно это; строка остаётся с обычными действиями", async () => {
    await page();
    answer = (call) => {
      if (call.url.endsWith("/restore")) { list = list.map((row) => row === GONE ? back : row); return json({ customer: back, notice: null }); }
      if (!call.url.endsWith("/names") || call.method === "GET") return undefined;
      names = names.map((item) => item === ASTRA ? loose("Астра Приборы", "ambiguous", { projects: ["928К.1"], candidates: ASTRA.candidates.concat({ id: "r", name: DAISY.name }) }) : item);
      return json({ detail: "Так называются несколько заказчиков: их различает только ИНН" }, 409);
    };
    press();
    expect(await screen.findByText("Заказчик возвращён; название не отнесено: Так называются несколько заказчиков: их различает только ИНН")).toBeInTheDocument();
    expect(within(rowOf("Астра Приборы")).getByText(/впишите ИНН в название на проекте/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "В архиве · 0" })).toBeInTheDocument();
    names = [loose("Астра Приборы")];
  });

  it("не вернули — слова сервера, строка на месте", async () => {
    await page();
    answer = (call) => call.url.endsWith("/restore") ? json({ detail: "ИНН 7700000030 уже записан у заказчика «ООО «Пион»»" }, 409) : undefined;
    press();
    expect(await screen.findByText("ИНН 7700000030 уже записан у заказчика «ООО «Пион»»")).toBeInTheDocument();
    expect(buttons("Астра Приборы")).toContain("Вернуть из архива");
    expect(writes()).toHaveLength(1);
  });
});

it("читатель видит список и причины без действий", async () => {
  const table = await page("view");
  expect(within(table).getByText("подходит нескольким: впишите ИНН в название на проекте")).toBeInTheDocument();
  expect(within(table).queryByRole("button", { name: /Завести|Это тот же|Вписать|Вернуть/ })).toBeNull();
  expect(within(table).queryByText("Действия")).toBeNull();
});

it("прежний сервер списка не знает — отбора нет и ошибки нет; сбой — ошибка и «Повторить»", async () => {
  window.history.replaceState({}, "", "/?section=customers");
  answer = (call) => call.url === NAMES_URL ? json({ detail: [{ type: "uuid_parsing", loc: ["path", "customer_id"] }] }, 422) : undefined;
  render(<CustomersPage principal={who("edit")} />);
  await screen.findByRole("region", { name: "Заказчики" });
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.queryByRole("button", { name: /Названия без заказчика/ })).toBeNull();
  cleanup();
  answer = (call) => call.url === NAMES_URL ? json({ detail: "Сбой ERP" }, 500) : undefined;
  render(<CustomersPage principal={who("edit")} />);
  expect(await screen.findByRole("alert")).toHaveTextContent("Названия без заказчика не загрузились");
  answer = () => undefined;
  fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
  expect(await screen.findByRole("button", { name: "Названия без заказчика · 4" })).toBeInTheDocument();
});

it("ИНН и название читаются из текста так же, как на сервере", () => {
  expect(["Клевер завод, ИНН 7700000016", "ООО Клевер ИНН: 7700000016", "ИП К. (ИНН 500000000100)", "ИНН 7700000016", "Клевер, ИНН 7700000017", "Винни 7700000016", "Клевер ИНН 77000000161"].map(innInName))
    .toEqual(["7700000016", "7700000016", "500000000100", "7700000016", "", "", ""]);
  expect(["Клевер завод, ИНН 7700000016", "ИП К. (ИНН 500000000100)", "ИНН 7700000016", "ООО «Клевер»"].map(nameWithoutInn)).toEqual(["Клевер завод", "ИП К.", "", "ООО «Клевер»"]);
});
