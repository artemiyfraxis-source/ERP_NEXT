// @ts-ignore — типы node в проекте не подключены (как в routeRules.test.ts): исходник сервера читается напрямую
import { readFileSync } from "node:fs";
import { cleanup, createEvent, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { Principal } from "./api";
import { candidatesOf, emptyNote, waysOf } from "./CustomerNames";
import { innInName, nameWithoutInn, type Customer, type DismissedName, type LooseName } from "./customersApi";
import { CustomersPage } from "./CustomersPage";
import { OUR_INN } from "./purchasingUpdApi";

/* «Названия без заказчика»: что написано на проектах, а в справочнике за этим никого. Организации, ИНН и люди выдуманы. */

const who = (shipping: string) => ({ name: "Менеджер", email: "m@example.test", roles: ["pm"], access_level: "pm", permissions: { shipping, projects: "view" } }) as unknown as Principal;
const customer = (id: string, name: string, more = {}) => ({
  id, name, version: 3, inn: null, kpp: null, comment: "", default_terms: null, default_carrier: "", verified_at: null, verified_by: "", archived_at: null,
  names: [name], projects: [], shipments_count: 0, last_shipped_at: null, address_records: [], contact_records: [], unsorted: [], sorted: [], shipments: [], lent: [], ...more,
});
const IRIS = [customer("i1", "ООО «Ирис»", { inn: "7700000087" }), customer("i2", "ООО «Ирис»", { inn: "7700000094" })];
const DAISY = customer("r", "ООО «Ромашка»", { inn: "7700000016", projects: ["901К.1"] });
const GONE = customer("g", "ООО «Астра Приборы»", { archived_at: "2026-11-12T10:00:00+01:00" });
const loose = (name: string, reason = "unknown", more = {}): LooseName => ({ name, reason, projects: ["926К.1"], shipments: 0, last_used_at: "2026-12-20T12:00:00+01:00", candidates: [], similar: [], ...more });
const CLOVER = loose("Клевер завод", "unknown", { projects: ["926К.1", "926К.2"], shipments: 3 });
const TWINS = loose("Ирис", "ambiguous", { projects: ["927К.1"], candidates: IRIS.map(({ id, name }) => ({ id, name })) });
const ASTRA = loose("Астра Приборы", "archived", { projects: ["928К.1"], candidates: [{ id: "g", name: GONE.name }] });
const IP = loose("ИП Ландышев П. П., ИНН 500000000100", "unknown", { projects: ["929К.1"] });

type Call = { url: string; method: string; body: Record<string, unknown> };
let calls: Call[] = [];
let names: LooseName[] = [];
let dismissed: DismissedName[] | undefined = [];
let similar: Array<{ id: string; name: string }> = [];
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
  calls = []; names = [CLOVER, TWINS, ASTRA, IP]; dismissed = []; similar = []; list = [GONE, ...IRIS, DAISY]; answer = () => undefined;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const call = { url: String(input), method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : {} };
    calls.push(call);
    const own = await answer(call);
    if (own) return own;
    if (call.url === NAMES_URL) return json({ names, dismissed });
    if (call.url.startsWith(`${URL_}/similar?`)) return json({ customers: similar });
    if (call.url === `${URL_}?archived=true`) return json({ customers: list });
    return json({ detail: "Не найдено" }, 404);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const page = async (shipping = "edit") => { render(<CustomersPage principal={who(shipping)} />); return screen.findByRole("region", { name: "Названия без заказчика" }); };
const rowOf = (name: string) => screen.getByText(name).closest("tr")!;
const buttons = (name: string) => within(rowOf(name)).queryAllByRole("button").map((item) => item.textContent?.replace(/\u00a0/g, " "));
/** Сервер принял решение: названия больше нет, заказчик — в ответе. */
const accept = (name: string, made: { id: string } & Record<string, unknown>, notice: string | null = null, undo: unknown = undefined) => {
  names = names.filter((item) => item.name !== name);
  list = (list as Array<{ id: string }>).some((row) => row.id === made.id) ? (list as Array<{ id: string }>).map((row) => row.id === made.id ? made : row) : [...list, made];
  return json({ customer: made, notice, undo });
};
const press = (name: string, caption: string, index = 0) => fireEvent.click(within(rowOf(name)).getAllByRole("button", { name: caption })[index]);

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

it("строка: название как написано, проекты по порядку, похожие с ИНН и числом проектов, отправки, дата", async () => {
  names = [{ ...CLOVER, projects: ["950К.10", "950К.2", "950К.1"] }, TWINS, ASTRA, IP];
  await page();
  const clover = rowOf("Клевер завод");
  for (const text of ["похожих нет", "3", "20.12.2026"]) expect(within(clover).getByText(text)).toBeInTheDocument();
  expect(within(clover).getAllByRole("link").map((item) => item.textContent)).toEqual(["950К.1", "950К.2", "950К.10"]);
  expect(rowOf("Ирис")).toHaveTextContent("ООО «Ирис» ИНН 7700000087 · 0 проектов");
  expect(rowOf("Ирис")).toHaveTextContent("ООО «Ирис» ИНН 7700000094 · 0 проектов");
  expect(within(rowOf("Астра Приборы")).getByText("в архиве")).toBeInTheDocument();
});

it("действия — только те, что сервер может принять", async () => {
  await page();
  expect(buttons("Клевер завод")).toEqual(["Завести", "Это тот же, что…", "Не заказчик"]);
  expect(buttons("Ирис")).toEqual(["ООО «Ирис»", "Это он", "ООО «Ирис»", "Это он", "Не заказчик"]);
  expect(buttons("Астра Приборы")).toEqual(["ООО «Астра Приборы»", "Вернуть и отнести", "Это тот же, что…", "Не заказчик"]);
  expect(buttons(IP.name)).toEqual(["Завести", "Не заказчик"]);  // заказчиков без ИНН нет — вписывать некому
  const known = [...list, customer("p", "ООО «Пион»")] as Customer[];
  const ways = (item: LooseName) => Object.entries(waysOf(item, known)).filter(([, value]) => value).map(([key]) => key);
  const acts = (item: LooseName) => candidatesOf(item, known).map((row) => [row.id, row.mark, row.act]);
  const pion = { id: "p", name: "ООО «Пион»" }, daisy = { id: "r", name: DAISY.name };
  expect([ways(IP), ways({ ...IP, similar: [pion] })]).toEqual([["create", "inn"], ["create"]]);  // вписать похожему — у него самого
  expect(acts({ ...IP, similar: [pion, daisy] })).toEqual([["p", "", "inn"], ["r", "другой ИНН", ""]]);
  expect(ways(loose("Лютик, ИНН 7700000017"))).toEqual(["create", "same"]);  // контрольные цифры неверны — всё равно что без ИНН
  expect(ways(loose("Лютик, ИНН 5040191181"))).toEqual(["create", "same"]);  // и наш собственный — тоже
  expect(acts({ ...CLOVER, similar: [pion, daisy] })).toEqual([["p", "", "same"], ["r", "", "same"]]);
  expect(acts({ ...ASTRA, candidates: [...ASTRA.candidates, { id: "i1", name: "x" }] })).toEqual([["g", "в архиве", "restore"], ["i1", "", "same"]]);
  expect(acts({ ...ASTRA, candidates: [{ id: "неизвестен", name: "x" }] })).toEqual([["неизвестен", "в архиве", ""]]);
  // Подходит нескольким: «Это он» — только у тёзок; просто похожему сервер всегда откажет.
  expect(acts({ ...TWINS, similar: [pion] })).toEqual([["i1", "", "same"], ["i2", "", "same"], ["p", "", ""]]);
  const sent = { ...TWINS, projects: [], shipments: 1 };
  expect([acts(sent).map(([, , act]) => act), emptyNote(sent, candidatesOf(sent, known))]).toEqual([["", ""], "только на отправках: заказчика выбирают в самой отправке"]);
  expect([ways(loose("Самовывоз")), acts(loose("Самовывоз", "unknown", { similar: [pion] })), emptyNote(loose("Самовывоз"), [])]).toEqual([[], [["p", "", ""]], "это способ доставки"]);
});

it("другой ИНН у тёзки: главное действие — «Завести», «Это он» нет, вписать ИНН предлагают только тем, у кого его нет", async () => {
  const plain = customer("p", "ООО «Пион»");
  list = [...list, plain];
  names = [loose("ООО «Ромашка», ИНН 7700000048", "another_inn", { candidates: [{ id: "r", name: DAISY.name }] })];
  await page();
  expect(buttons(names[0].name)).toEqual(["ООО «Ромашка»", "Завести", "Вписать ИНН…", "Не заказчик"]);
  expect(within(rowOf(names[0].name)).getByText("другой ИНН")).toBeInTheDocument();
  press(names[0].name, "Вписать ИНН…");
  const pick = await screen.findByRole("dialog", { name: "Вписать ИНН заказчику" });
  expect(within(pick).getAllByRole("radio")).toHaveLength(1);
  expect(within(pick).getByRole("radio", { name: /ООО «Пион»/ })).toBeInTheDocument();
});

it("прежний ответ сервера: без похожих, решений и причин — строка цела, «не заказчик» не предлагают", async () => {
  names = [loose("Лютик", "brand_new_reason", { projects: undefined, candidates: undefined, similar: undefined })]; dismissed = undefined;
  await page();
  expect(buttons("Лютик")).toEqual(["Завести", "Это тот же, что…"]);
  expect(within(rowOf("Лютик")).getByText("похожих нет")).toBeInTheDocument();
  expect(screen.queryByText(/brand_new_reason|Убрано/)).toBeNull();
});

describe("«Завести заказчика»", () => {
  it("название и ИНН — из текста, исходный текст уходит без изменений; строка уходит, заказчик в реестре, замечание видно", async () => {
    await page();
    fireEvent.click(within(rowOf(IP.name)).getByRole("button", { name: "Завести" }));
    const form = await screen.findByRole("dialog", { name: "Завести заказчика" });
    expect(within(form).getByLabelText("Название")).toHaveValue("ИП Ландышев П. П.");
    expect(within(form).getByLabelText("ИНН")).toHaveValue("500000000100");
    expect(within(form).getByLabelText("ИНН")).toBeDisabled();
    const made = customer("n", "ИП Ландышев П. П.", { inn: "500000000100", projects: ["929К.1"] });
    answer = (call) => call.method === "POST" ? accept(IP.name, made, "Так раньше назывался заказчик «ООО «Лютик»»: проверьте, что это не он") : undefined;
    fireEvent.click(within(form).getByRole("button", { name: "Завести заказчика" }));
    expect(await screen.findByText(`Заведён: ${IP.name} → ИП Ландышев П. П., 1 проект`)).toBeInTheDocument();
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
    press("ИНН 7700000048", "Завести");
    let form = await screen.findByRole("dialog", { name: "Завести заказчика" });
    expect(within(form).getByLabelText("ИНН")).toHaveValue("7700000048");
    fireEvent.click(within(form).getByRole("button", { name: "Завести заказчика" }));
    expect(within(form).getByText("Укажите название заказчика")).toBeInTheDocument();
    fireEvent.click(within(form).getByRole("button", { name: "Отмена" }));
    press("Лютик, ИНН 7700000017", "Завести");
    form = await screen.findByRole("dialog", { name: "Завести заказчика" });
    expect(within(form).getByLabelText("Название")).toHaveValue("Лютик");
    expect(within(form).getByLabelText("ИНН")).toHaveValue("");
    expect(writes()).toEqual([]);
  });

  it("безличное «ИП …» с другим ИНН: название правят, отказ сервера — под ним", async () => {
    names = [loose("ИП Иванов, ИНН 500000000100", "other_inn")];
    await page();
    fireEvent.click(within(rowOf("ИП Иванов, ИНН 500000000100")).getByRole("button", { name: "Завести" }));
    const form = await screen.findByRole("dialog", { name: "Завести заказчика" });
    const name = within(form).getByLabelText("Название");
    expect(name).toBeEnabled();
    const taken = "Заказчик с таким названием уже есть: «ИП Иванов». Другая организация — укажите ИНН у обеих";
    answer = (call) => call.method === "POST" && call.body.name === "ИП Иванов" ? json({ detail: taken }, 409) : undefined;
    fireEvent.click(within(form).getByRole("button", { name: "Завести заказчика" }));
    await waitFor(() => expect(name).toBeInvalid());
    expect(name).toHaveAccessibleDescription(taken);
    const made = customer("n", "ИП Иванов И. И.", { inn: "500000000100" });
    answer = (call) => call.method === "POST" ? accept("ИП Иванов, ИНН 500000000100", made) : undefined;
    fireEvent.change(name, { target: { value: "ИП Иванов И. И." } });
    fireEvent.click(within(form).getByRole("button", { name: "Завести заказчика" }));
    expect(await screen.findByText(/^Заведён: .*→ ИП Иванов И\. И\./)).toBeInTheDocument();
    expect(writes()[1].body).toEqual({ source: "ИП Иванов, ИНН 500000000100", name: "ИП Иванов И. И.", inn: "500000000100" });
  });

  it("второй менеджер: слова сервера, список и реестр перечитаны, окно закрыто", async () => {
    await page();
    fireEvent.click(within(rowOf("Клевер завод")).getByRole("button", { name: "Завести" }));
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
    fireEvent.click(within(rowOf("Клевер завод")).getByRole("button", { name: "Завести" }));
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
    fireEvent.click(within(rowOf("Клевер завод")).getByRole("button", { name: "Завести" }));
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
    names = [loose(source, "unknown", { similar: [IRIS[1], IRIS[0]].map(({ id, name }) => ({ id, name })) })];
    await page();
    const pick = await openPick(source);
    expect(within(pick).getAllByRole("heading", { level: 3 }).map((item) => item.textContent)).toEqual(["Похожие", "Остальные"]);
    expect(within(pick).getAllByRole("radio").map((item) => item.closest("label")!.textContent)).toEqual([
      "ООО «Ирис»ИНН\u00a07700000094 · 0\u00a0проектов", "ООО «Ирис»ИНН\u00a07700000087 · 0\u00a0проектов", "ООО «Ромашка»ИНН\u00a07700000016 · 1\u00a0проект"]);  // порядок сервера
    expect(within(pick).queryByText("ООО «Астра Приборы»")).toBeNull();
    fireEvent.click(within(pick).getByRole("button", { name: "Отнести к заказчику" }));
    expect(within(pick).getByRole("alert")).toHaveTextContent("Выберите заказчика");
    fireEvent.change(within(pick).getByLabelText("Найти заказчика"), { target: { value: "ромашка" } });
    fireEvent.click(within(pick).getByRole("radio"));
    answer = (call) => call.method === "POST" ? accept(source, DAISY) : undefined;
    fireEvent.click(within(pick).getByRole("button", { name: "Отнести к заказчику" }));
    expect(await screen.findByText("Отнесено: Ирис завод → ООО «Ромашка», 1 проект")).toBeInTheDocument();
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

  it("Enter в поиске и на выбранной строке ничего не отправляет — только кнопка", async () => {
    await page();
    const pick = await openPick("Клевер завод");
    const enter = (target: HTMLElement) => { if (fireEvent.keyDown(target, { key: "Enter" })) { if (target instanceof HTMLButtonElement) fireEvent.click(target); else fireEvent.submit(target.closest("form")!); } };
    fireEvent.click(within(pick).getByRole("radio", { name: /Ромашка/ }));
    enter(within(pick).getByLabelText("Найти заказчика"));
    enter(within(pick).getByRole("radio", { name: /Ромашка/ }));
    expect(writes()).toEqual([]);
    expect(within(pick).queryByRole("alert")).toBeNull();
    answer = (call) => call.method === "POST" ? accept("Клевер завод", DAISY) : undefined;
    enter(within(pick).getByRole("button", { name: "Отнести к заказчику" }));
    await waitFor(() => expect(writes()).toHaveLength(1));
    await screen.findByText(/^Отнесено/);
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

describe("в названии ИНН, у заказчика он не записан", () => {
  const LAND = customer("p", "ИП Ландышев", { version: 1 });
  const item = { ...IP, similar: [{ id: "p", name: LAND.name }] };

  it("«Вписать ИНН…» у похожего: форма открыта с ИНН, сохраняет человек; итог — вместо напоминания", async () => {
    list = [...list, LAND]; names = [item];
    await page();
    press(IP.name, "Вписать ИНН…");
    const form = await screen.findByRole("dialog", { name: "Вписать ИНН: ИП Ландышев" });
    expect(within(form).getByLabelText("ИНН")).toHaveValue("500000000100");
    expect(within(form).getByLabelText("ИНН")).toBeEnabled();
    expect(writes()).toEqual([]);
    answer = (call) => call.method === "PUT" ? accept(IP.name, { ...LAND, inn: "500000000100", version: 2, projects: ["929К.1"] }) : undefined;
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить" }));
    expect(await screen.findByText("ИНН вписан: ИП Ландышев, отнесён 1 проект")).toBeInTheDocument();
    expect(writes()).toEqual([{ url: `${URL_}/p`, method: "PUT", body: { version: 1, inn: "500000000100" } }]);  // ни одного «/names»
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByText(IP.name)).toBeNull();
    expect(screen.queryByText(/Если это он/)).toBeNull();
  });

  it("проекты к нему не встали — сказано и это; отказ остаётся в окне", async () => {
    list = [...list, LAND]; names = [IP];
    await page();
    press(IP.name, "Вписать ИНН…");
    const pick = await screen.findByRole("dialog", { name: "Вписать ИНН заказчику" });
    fireEvent.click(within(pick).getByRole("radio", { name: /Ландышев/ }));
    fireEvent.click(within(pick).getByRole("button", { name: "Вписать ИНН…" }));
    const form = await screen.findByRole("dialog", { name: "Вписать ИНН: ИП Ландышев" });
    const said = "ИНН 500000000100 уже записан у заказчика «ИП Л.»";
    answer = (call) => call.method === "PUT" ? json({ detail: said }, 409) : undefined;
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить" }));
    expect(await within(form).findByText(said)).toBeInTheDocument();
    answer = (call) => call.method === "PUT" ? json({ customer: { ...LAND, inn: "500000000100", version: 2 } }) : undefined;
    fireEvent.click(within(form).getByRole("button", { name: "Сохранить" }));
    expect(await screen.findByText("ИНН вписан: ИП Ландышев; проекты остались в списке")).toBeInTheDocument();
    expect(await screen.findByText(IP.name)).toBeInTheDocument();
  });

  it("заказчик в архиве: сначала возвращается, затем ИНН; возврат прошёл, а запись нет — повтор только записывает", async () => {
    const SOURCE = "Астра Приборы, ИНН 7700000030";
    names = [loose(SOURCE, "archived", { candidates: ASTRA.candidates })];
    await page();
    expect(buttons(SOURCE)).toEqual(["ООО «Астра Приборы»", "Вписать ИНН…", "Не заказчик"]);
    press(SOURCE, "Вписать ИНН…");
    const form = await screen.findByRole("dialog", { name: "Вписать ИНН: ООО «Астра Приборы»" });
    const back = { ...GONE, archived_at: null, version: 4 };
    let refuse = true;
    const taken = "ИНН 7700000030 уже записан у заказчика «ООО «Пион»»";
    answer = (call) => call.url.endsWith("/restore") ? accept("", back) : call.method !== "PUT" ? undefined
      : refuse ? json({ detail: taken }, 409) : accept(SOURCE, { ...back, inn: "7700000030", version: 5, projects: ["926К.1"] });
    fireEvent.click(within(form).getByRole("button", { name: "Вернуть из архива и сохранить" }));
    // Возврат уже записан — отказ говорит обо всём, что произошло.
    expect(await within(form).findByText(`Заказчик возвращён из архива, а ИНН не вписан: ${taken}`)).toBeInTheDocument();
    expect(within(form).queryByRole("button", { name: "Вернуть из архива и сохранить" })).toBeNull();
    fireEvent.click(await within(form).findByRole("button", { name: "Сохранить" }));
    expect(await within(form).findByText(taken)).toBeInTheDocument();  // второй раз возвращать нечего
    refuse = false;
    fireEvent.click(await within(form).findByRole("button", { name: "Сохранить" }));
    expect(await screen.findByText("ИНН вписан: ООО «Астра Приборы», отнесён 1 проект")).toBeInTheDocument();
    expect(writes().map((call) => [call.url, call.body.version])).toEqual([[`${URL_}/g/restore`, 3], [`${URL_}/g`, 4], [`${URL_}/g`, 4], [`${URL_}/g`, 4]]);
  });

  it("ИНН у архивного тот же — «Вернуть и отнести»", async () => {
    list = [{ ...GONE, inn: "7700000030" }, DAISY]; names = [loose("Астра Приборы, ИНН 7700000030", "archived", { candidates: ASTRA.candidates })];
    await page();
    expect(buttons(names[0].name)).toEqual(["ООО «Астра Приборы»", "Вернуть и отнести", "Не заказчик"]);
  });
});

describe("«Вернуть и отнести»", () => {
  const back = { ...GONE, archived_at: null, version: 4 };
  const bring = () => press("Астра Приборы", "Вернуть и отнести");

  it("возвращает и тут же относит к нему проекты", async () => {
    await page();
    answer = (call) => call.url.endsWith("/restore") ? json({ customer: back, notice: null }) : call.url.endsWith("/names") ? accept("Астра Приборы", { ...back, projects: ["928К.1"] }) : undefined;
    bring();
    expect(await screen.findByText("Возвращён из архива: Астра Приборы → ООО «Астра Приборы», 1 проект")).toBeInTheDocument();
    expect(writes()).toEqual([{ url: `${URL_}/g/restore`, method: "POST", body: { version: 3 } }, { url: `${URL_}/g/names`, method: "POST", body: { source: "Астра Приборы" } }]);
    expect(screen.queryByText("Астра Приборы")).toBeNull();
    expect(screen.queryByRole("button", { name: /В архиве/ })).toBeNull();  // архив пуст — отбора нет
    answer = (call) => call.url.endsWith("/archive") ? json({ customer: { ...GONE, version: 5 } }) : undefined;
    list = [{ ...GONE, version: 5 }, DAISY]; names = [ASTRA];
    fireEvent.click(screen.getByRole("button", { name: "Отменить" }));
    expect(await screen.findByText("Отменено: ООО «Астра Приборы» — в архиве, название «Астра Приборы» снова в списке")).toBeInTheDocument();
    expect(writes()[2]).toEqual({ url: `${URL_}/g/archive`, method: "POST", body: { version: 4 } });
    expect(await screen.findByText("Астра Приборы")).toBeInTheDocument();
  });

  it("вернули, а название не отнеслось — сказано именно это; строка остаётся с обычными действиями", async () => {
    await page();
    answer = (call) => {
      if (call.url.endsWith("/restore")) { list = list.map((row) => row === GONE ? back : row); return json({ customer: back, notice: null }); }
      if (!call.url.endsWith("/names") || call.method === "GET") return undefined;
      names = names.map((item) => item === ASTRA ? loose("Астра Приборы", "ambiguous", { projects: ["928К.1"], candidates: ASTRA.candidates.concat({ id: "r", name: DAISY.name }) }) : item);
      return json({ detail: "Так называются несколько заказчиков: их различает только ИНН" }, 409);
    };
    bring();
    expect(await screen.findByText("Заказчик возвращён; название не отнесено: Так называются несколько заказчиков: их различает только ИНН")).toBeInTheDocument();
    await waitFor(() => expect(buttons("Астра Приборы")).toEqual(["ООО «Астра Приборы»", "Это он", "ООО «Ромашка»", "Это он", "Не заказчик"]));
    expect(screen.queryByRole("button", { name: "Отменить" })).toBeNull();
  });

  it("не вернули — слова сервера, строка на месте", async () => {
    await page();
    answer = (call) => call.url.endsWith("/restore") ? json({ detail: "ИНН 7700000030 уже записан у заказчика «ООО «Пион»»" }, 409) : undefined;
    bring();
    expect(await screen.findByText("ИНН 7700000030 уже записан у заказчика «ООО «Пион»»")).toBeInTheDocument();
    expect(buttons("Астра Приборы")).toContain("Вернуть и отнести");
    expect(writes()).toHaveLength(1);
  });
});

it("читатель видит список и убранное без действий", async () => {
  dismissed = [AWAY];
  const table = await page("view");
  expect(within(table).getAllByText("похожих нет")).toHaveLength(2);
  expect(within(table).queryByRole("button", { name: /Завести|Это|Вписать|Вернуть|Не заказчик/ })).toBeNull();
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

const AWAY: DismissedName = { id: "d1", name: "Обучение монтажников", projects: ["83МФ.1"], shipments: 0, last_used_at: null, decided_at: "2026-12-27T10:00:00+01:00", decided_by: "Менеджер" };

describe("«Это он» и «Отменить»", () => {
  const near = () => { names = [{ ...CLOVER, similar: [{ id: "r", name: DAISY.name }] }, TWINS]; };
  const claim = (undo: unknown = { source: "Клевер завод", projects: null }) => (call: Call) =>
    call.url.endsWith("/names") ? accept("Клевер завод", { ...DAISY, projects: ["901К.1", ...CLOVER.projects] }, null, undo) : undefined;

  it("одним нажатием; отмена возвращает строку; вторая отмена после неё невозможна", async () => {
    near();
    await page();
    const saved = names;
    answer = claim();
    press("Клевер завод", "Это он");
    expect(await screen.findByText("Отнесено: Клевер завод → ООО «Ромашка», 2 проекта")).toBeInTheDocument();
    expect(writes()).toEqual([{ url: `${URL_}/r/names`, method: "POST", body: { source: "Клевер завод" } }]);
    expect(screen.queryByText("Клевер завод")).toBeNull();
    answer = (call) => call.url.endsWith("/names/remove") ? (names = saved, json({ customer: DAISY, notice: "Из этих проектов в справочник уже добавлено: г. Тула" })) : undefined;
    fireEvent.click(await screen.findByRole("button", { name: "Отменить" }));
    expect(await screen.findByText("Отменено: название «Клевер завод» снято с заказчика ООО «Ромашка»")).toBeInTheDocument();
    expect(screen.getByText(/уже добавлено: г\. Тула/)).toBeInTheDocument();
    expect(writes()[1]).toEqual({ url: `${URL_}/r/names/remove`, method: "POST", body: { source: "Клевер завод" } });
    expect(await screen.findByText("Клевер завод")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Отменить" })).toBeNull();
  });

  it("сервер отмены не дал — кнопки нет; отказ отмены — его словами", async () => {
    near();
    await page();
    answer = claim(null);
    press("Клевер завод", "Это он");
    await screen.findByText(/^Отнесено/);
    expect(screen.queryByRole("button", { name: "Отменить" })).toBeNull();
    cleanup(); near();
    await page();
    answer = claim();
    press("Клевер завод", "Это он");
    answer = (call) => call.url.endsWith("/remove") ? json({ detail: "Название уже не за заказчиком «ООО «Ромашка»»: обновите данные" }, 409) : claim()(call);
    fireEvent.click(await screen.findByRole("button", { name: "Отменить" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Название уже не за заказчиком");
  });

  it("поздний ответ: строка, решаемая следом, не получает чужого «Отменить»", async () => {
    near();
    await page();
    let release: (response: Response) => void = () => undefined;
    answer = (call) => call.url.endsWith("/names") ? new Promise<Response>((resolve) => { release = resolve; }) : undefined;
    press("Клевер завод", "Это он");
    await waitFor(() => expect(within(rowOf("Ирис")).getAllByRole("button", { name: "Это он" })[0]).toBeDisabled());  // пока идёт одно, другого не начать
    press("Ирис", "Это он"); press("Клевер завод", "Не заказчик");
    expect(writes()).toHaveLength(1);
    answer = () => undefined;
    release(accept("Клевер завод", DAISY, null, { source: "Клевер завод", projects: null }));
    expect(await screen.findByText(/^Отнесено: Клевер завод/)).toBeInTheDocument();
    expect(writes()).toHaveLength(1);
  });

  it("ответ пришёл после ухода со страницы — ничего больше не отправляется", async () => {
    near();
    await page();
    let release: (response: Response) => void = () => undefined;
    answer = (call) => call.url.endsWith("/names") ? new Promise<Response>((resolve) => { release = resolve; }) : undefined;
    press("Клевер завод", "Это он");
    cleanup();
    const before = calls.length;
    release(json({ customer: DAISY, undo: null }));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(writes()).toHaveLength(1);
    expect(calls.slice(before).every((call) => call.method === "GET")).toBe(true);
  });

  it("скан и Tab+Enter по «Это он», «Не заказчик» и «Отменить» ничего не решают; фокус на кнопке не остаётся", async () => {
    near();
    await page();
    let clock = 1_000_000;
    const key = (target: Element, name: string) => {
      clock += 8;
      const event = createEvent.keyDown(target, { key: name });
      Object.defineProperty(event, "timeStamp", { value: clock });
      if (fireEvent(target, event) && name === "Enter") fireEvent.click(target);
    };
    const scan = (target: HTMLElement) => { clock += 5000; target.focus(); for (const name of [..."FRX.831.KB2", "Tab", "Enter"]) key(target, name); };
    scan(within(rowOf("Клевер завод")).getByRole("button", { name: "Это он" }));
    scan(within(rowOf("Клевер завод")).getByRole("button", { name: "Не заказчик" }));
    expect(writes()).toEqual([]);
    answer = claim();
    press("Клевер завод", "Это он");
    const undo = await screen.findByRole("button", { name: "Отменить" });
    scan(undo);
    expect(writes()).toHaveLength(1);
    expect(document.activeElement?.textContent).not.toBe("Это он");
  });
});

describe("название подходит нескольким", () => {
  it("один проект — «Это он» отдаёт его сразу; отмена — только его", async () => {
    await page();
    const taken = { ...IRIS[1], projects: ["927К.1"] };
    answer = (call) => call.url.endsWith("/names") ? accept("Ирис", taken, null, { source: "Ирис", projects: ["927К.1"] }) : call.url.endsWith("/remove") ? json({ customer: IRIS[1] }) : undefined;
    press("Ирис", "Это он", 1);
    expect(await screen.findByText("Отнесено: Ирис → ООО «Ирис», 1 проект")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Отменить" }));
    expect(await screen.findByText(/^Отменено: 1\sпроект больше не у заказчика ООО «Ирис»$/)).toBeInTheDocument();
    expect(writes().map((call) => [call.url, call.body])).toEqual([[`${URL_}/i2/names`, { source: "Ирис", projects: ["927К.1"] }], [`${URL_}/i2/names/remove`, { source: "Ирис", projects: ["927К.1"] }]]);
  });

  it("проектов несколько — спрашивает, какие его; ничего не отмечено заранее", async () => {
    names = [{ ...TWINS, projects: ["927К.10", "927К.2"] }];
    await page();
    press("Ирис", "Это он");
    const window_ = await screen.findByRole("dialog", { name: "Чьи это проекты" });
    expect(within(window_).getAllByRole("checkbox").map((item) => [item.closest("label")!.textContent, (item as HTMLInputElement).checked])).toEqual([["927К.2", false], ["927К.10", false]]);
    fireEvent.click(within(window_).getByRole("button", { name: "Отнести проекты" }));
    expect(within(window_).getByRole("alert")).toHaveTextContent("Отметьте проекты");
    fireEvent.click(within(window_).getByRole("checkbox", { name: "927К.10" }));
    answer = (call) => call.method === "POST" ? json({ customer: { ...IRIS[0], projects: ["927К.10"] }, undo: { source: "Ирис", projects: ["927К.10"] } }) : undefined;
    names = [{ ...TWINS, projects: ["927К.2"] }];
    fireEvent.click(within(window_).getByRole("button", { name: /Отнести 1\sпроект/ }));
    expect(await screen.findByText("Отнесено: Ирис → ООО «Ирис», 1 проект")).toBeInTheDocument();
    expect(writes()[0].body).toEqual({ source: "Ирис", projects: ["927К.10"] });
    expect(await screen.findByRole("link", { name: "927К.2" })).toBeInTheDocument();  // второй остался в списке
  });
});

describe("«Не заказчик»", () => {
  it("уходит из списка и счётчика, стоит в «Убрано», «Отменить» и «Вернуть в список» возвращают", async () => {
    names = [CLOVER, TWINS];
    await page();
    answer = (call) => {
      if (call.url.endsWith("/dismiss")) { names = [TWINS]; dismissed = [{ ...AWAY, name: "Клевер завод", projects: CLOVER.projects }]; return json({ dismissed: dismissed[0] }); }
      if (call.url.endsWith("/d1/reopen")) { names = [CLOVER, TWINS]; dismissed = []; return json({ reopened: "d1" }); }
      return undefined;
    };
    press("Клевер завод", "Не заказчик");
    expect(await screen.findByText("Не заказчик: Клевер завод. Название убрано из списка")).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Названия без заказчика · 1" })).toBeInTheDocument();
    const away = (await screen.findByText("Убрано, не заказчики · 1")).closest("details")!;
    expect(within(away).getByText("27.12.2026")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Отменить" }));
    expect(await screen.findByText("Снова в списке: Клевер завод")).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Названия без заказчика · 2" })).toBeInTheDocument();
    expect(screen.queryByText(/Убрано, не заказчики/)).toBeNull();
    expect(writes().map((call) => [call.url, call.body])).toEqual([[`${NAMES_URL}/dismiss`, { source: "Клевер завод" }], [`${NAMES_URL}/d1/reopen`, {}]]);
  });

  it("список пуст, а убранное есть — отбор на месте без жёлтого, вернуть можно", async () => {
    names = []; dismissed = [AWAY];
    window.history.replaceState({}, "", "/?section=customers");
    render(<CustomersPage principal={who("edit")} />);
    const chip = await screen.findByRole("button", { name: "Названия без заказчика · 0" });
    expect(chip).not.toHaveClass("cust-loose");
    fireEvent.click(chip);
    expect(await screen.findByText("Все названия разобраны: у каждого есть заказчик или отметка «не заказчик».")).toBeInTheDocument();
    answer = (call) => call.url.endsWith("/reopen") ? json({ detail: "Название уже вернули в список: обновите данные" }, 404) : undefined;
    fireEvent.click(screen.getByText("Вернуть в список"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Название уже вернули в список");
  });
});

describe("похожие в форме «Завести заказчика»", () => {
  it("название с проектов: похожие названы сразу, «Это он» — прямо из формы", async () => {
    similar = [{ id: "r", name: DAISY.name }];
    names = [{ ...CLOVER, similar }];
    await page();
    press("Клевер завод", "Завести");
    const form = await screen.findByRole("dialog", { name: "Завести заказчика" });
    expect(await within(form).findByText("Похожие уже есть в справочнике")).toBeInTheDocument();
    answer = (call) => call.url.endsWith("/r/names") ? accept("Клевер завод", DAISY) : undefined;
    fireEvent.click(within(form).getByRole("button", { name: "Это он" }));
    expect(await screen.findByText(/^Отнесено: Клевер завод → ООО «Ромашка»/)).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("похожие названы — «Завести» заводит с первого раза; отмена убирает заведённого в архив", async () => {
    similar = [{ id: "r", name: DAISY.name }];
    await page();
    press("Клевер завод", "Завести");
    const form = await screen.findByRole("dialog", { name: "Завести заказчика" });
    await within(form).findByText("Похожие уже есть в справочнике");
    const made = customer("n", "Клевер завод", { version: 1, projects: CLOVER.projects });
    answer = (call) => call.url.endsWith("/from-name") ? accept("Клевер завод", made) : call.url.endsWith("/archive") ? json({ customer: { ...made, archived_at: "2026-12-27T10:00:00+01:00" } }) : undefined;
    fireEvent.click(within(form).getByRole("button", { name: "Завести заказчика" }));
    expect(await screen.findByText("Заведён: Клевер завод → Клевер завод, 2 проекта")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Отменить" }));
    expect(await screen.findByText(/^Отменено: Клевер завод — в архиве/)).toBeInTheDocument();
    expect(writes()[1]).toEqual({ url: `${URL_}/n/archive`, method: "POST", body: { version: 1 } });
  });

  it("вписанное руками: первое нажатие называет похожих и ничего не заводит, второе — заводит", async () => {
    similar = [{ id: "r", name: DAISY.name }];
    await page();
    fireEvent.click(screen.getByRole("button", { name: "+ Заказчик" }));
    const form = await screen.findByRole("dialog", { name: "Новый заказчик" });
    fireEvent.change(within(form).getByLabelText("Название"), { target: { value: "ООО «Ромашко»" } });
    fireEvent.click(within(form).getByRole("button", { name: "Завести заказчика" }));
    expect(await within(form).findByText("Ещё не заведён: похожие уже есть в справочнике")).toBeInTheDocument();
    expect(within(form).getByText(/ИНН\s7700000016 · 1\sпроект/)).toBeInTheDocument();
    expect(writes()).toEqual([]);
    answer = (call) => call.method === "POST" ? accept("", customer("n", "ООО «Ромашко»")) : call.url === `${URL_}/n` ? json({ customer: customer("n", "ООО «Ромашко»") }) : undefined;
    fireEvent.click(within(form).getByRole("button", { name: "Завести заказчика" }));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(await screen.findByRole("dialog", { name: "Заказчик ООО «Ромашко»" })).toBeInTheDocument();
  });

  it("прежний сервер похожих не знает — заводится с первого раза", async () => {
    answer = (call) => call.url.includes("/similar") ? json({ detail: "Не найдено" }, 404) : call.method === "POST" ? accept("", customer("n", "ООО «Пион»")) : undefined;
    await page();
    fireEvent.click(screen.getByRole("button", { name: "+ Заказчик" }));
    const form = await screen.findByRole("dialog", { name: "Новый заказчик" });
    fireEvent.change(within(form).getByLabelText("Название"), { target: { value: "ООО «Пион»" } });
    fireEvent.click(within(form).getByRole("button", { name: "Завести заказчика" }));
    await waitFor(() => expect(writes()).toHaveLength(1));
  });
});

it("ИНН и название читаются из текста так же, как на сервере", () => {
  expect(["Клевер завод, ИНН 7700000016", "ООО Клевер ИНН: 7700000016", "ИП К. (ИНН 500000000100)", "ИНН 7700000016", "Клевер, ИНН 7700000017", "Винни 7700000016", "Клевер ИНН 77000000161"].map(innInName))
    .toEqual(["7700000016", "7700000016", "500000000100", "7700000016", "", "", ""]);
  expect(["Клевер завод, ИНН 7700000016", "ИП К. (ИНН 500000000100)", "ИНН 7700000016", "ООО «Клевер»"].map(nameWithoutInn)).toEqual(["Клевер завод", "ИП К.", "", "ООО «Клевер»"]);
});

it("наш собственный ИНН — тот же, что у сервера (`OWN_INNS`)", () => {
  const { cwd } = (globalThis as unknown as { process: { cwd(): string } }).process;
  const source: string = readFileSync(`${cwd()}/../backend/app/shared/inn.py`, "utf-8");
  const own = /^OWN_INNS[^=]*=\s*frozenset\(\{([^}]*)\}\)/m.exec(source)![1].match(/\d+/g);
  expect(own).toEqual([OUR_INN]);
  expect(innInName(`ООО «Клевер», ИНН ${OUR_INN}`)).toBe("");
});
