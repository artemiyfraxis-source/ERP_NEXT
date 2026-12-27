import { cleanup, createEvent, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ItemAddressee, ProjectAddressee, Shipment } from "./api";
import { DispatchCard } from "./DispatchCard";
import { IntakeShipmentInfo } from "./IntakeShipmentInfo";
import { PackWindow } from "./PackWindow";
import { ItemDeliveryWindow, ProjectDataWindow } from "./ProjectData";
import type { DispatchShipment, IntakeRow } from "./productionIntakeApi";
import { ShipmentDataWindow } from "./ShipmentData";
import { ShipmentRequestWindow } from "./ShipmentRequestWindow";

/* Адрес и получатель доставки — из справочника заказчика, одним полем во всех окнах. Организации, адреса и люди выдуманы. */

vi.mock("./ScanAgent", () => ({ useScanAgent: () => ({ begin: async () => null, dialogs: () => null }), ScanDeviceLine: () => null }));

const PROJECT = "901К.2";
const address = (id: string, text: string, more = {}) => ({ id, text, consignee: "", comment: "", main: false, archived_at: null, version: 1, ...more });
const contact = (id: string, person: string, phone: string, more = {}) => ({ id, person, phone, address_id: null, main: false, archived_at: null, version: 1, ...more });
const TULA = address("a1", "г. Тула, ул. Мира, д. 1", { main: true, comment: "въезд со двора" });
const KALUGA = address("a2", "г. Калуга, ул. Садовая, д. 24", { consignee: "АО «Ромашка-Сервис»" });
const IVANOV = contact("c1", "Иванов Иван", "+7 900 555-20-07", { main: true });
const PETROVA = contact("c2", "Петрова Анна", "+7 900 555-20-08 доб. 114", { address_id: "a2" });
const DAISY = { id: "r", name: "ООО «Ромашка»", version: 1, default_terms: "ДОСТАВКА ТК", default_carrier: "СДЭК",
  address_records: [KALUGA, TULA, address("a3", "г. Клин, ул. Старая, д. 3", { archived_at: "2026-12-01T10:00:00+01:00" })], contact_records: [PETROVA, IVANOV] };

type Call = { url: string; method: string; body: Record<string, any> };
let calls: Call[] = [];
let owner: unknown;
let ownerAnswer: () => Response | Promise<Response>;
let answer: (call: Call) => Response | undefined = () => undefined;
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

const BLANK = { receiver: "", contact: "", phone: "", shipping_point: "", terms: null, carrier: "", upd_type: null };
const FULL = { receiver: "ООО «Ромашка»", contact: "Иванов И.", phone: "+7 900 555-20-07", shipping_point: "Тула, Мира 1", terms: "ДОСТАВКА ТК", carrier: "СДЭК", upd_type: "ЭДО" };
type Values = { [key in keyof typeof FULL]: string | null } & { address_id?: string | null; contact_id?: string | null };
const card = (values: Values) => ({ project: PROJECT, version: 3, updated_by: "", updated_at: null, po: "", contract: "", spec: "", invoice: "", pays: "", customer_address: "", hours: "", plan_date: null, note: "", ...values }) as unknown as ProjectAddressee;
const item = (values: Values, index = "КБ1") => {
  const { address_id = null, contact_id = null, ...effective } = values;
  return { project: PROJECT, item_index: index, name: "Жгут", version: 1, overrides: {}, effective, provenance: {}, effective_records: { address_id, contact_id }, updated_by: "", updated_at: null } as unknown as ItemAddressee;
};
const shipment = (values: Values) => ({ id: "s1", number: "ОТГ-1", version: 4, created_at: "2026-12-20T09:00:00", status: "Собрана", customer: "ООО «Ромашка»", deadline: null, upd_number: "", upd_date: null, upd_url: "",
  pl_number: "", dn_number: "", track_number: "", packed_at: null, shipped_at: null, manager: "", note: "", tk_note: "", places: 0, weight: "", boxes: [], inherited: [], missing_data: [], missing_ship: [],
  lines: [{ id: "l1", good_id: "g1", project: PROJECT, item_index: "КБ1", article: "", name: "Жгут", requested: "5", picked: "5", shortage: "0", unit: "шт", grn: null }], ...values }) as unknown as Shipment;
const row = { project: PROJECT, item_index: "КБ1", name: "Жгут", needed: "20", unit: "шт", accepted: "20", packed: "0", good_id: "g1", good_version: 2, pack_permission_remaining: "6", pack_decided: true } as IntakeRow;

const good = { id: "g1", version: 2, project: PROJECT, item_index: "КБ1", customer: "ООО «Ромашка»", article: "", name: "Жгут", ordered: "20", unit: "шт", accepted: "20", shipped: "0", remaining: "20", sent: "0", before_erp: "0", received_at: null, grn: null, note: "" };

let values: Values;
beforeEach(() => {
  calls = []; values = { ...BLANK }; owner = { customer: DAISY, name: "ООО «Ромашка»", reason: null }; ownerAnswer = () => json(owner); answer = () => undefined;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const call = { url: String(input), method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : {} };
    calls.push(call);
    const own = answer(call);
    if (own) return own;
    if (call.url.includes("/customers/of-project")) return ownerAnswer();
    if (call.url.includes("item-addressee")) return json({ project: PROJECT, items: [item(values)] });
    if (call.url.includes("project-addressees")) return json({ addressees: [card(values)] });
    if (call.url.endsWith("/api/shipping/goods")) return json({ goods: [good] });
    if (call.url.includes("project-addressee")) return json({ addressee: call.method === "PUT" ? { ...card(values), version: 4 } : card(values) });
    if (call.url.includes("project-ship")) return json({ shipment: { ...shipment(BLANK), version: 1 } });
    if (call.url.includes("/shipments/")) return json({ shipment: { ...shipment(values), version: 9, status: "Упакована", pl_number: "PL-1", dn_number: "DN-1" } });
    return json({});
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const writes = () => calls.filter((call) => call.method !== "GET");
/** Окно: как открыть, какой кнопкой сохранить и где в запросе лежат поля доставки. `created` — заводится новый документ: он
 *  перенимает записи карточки проекта ссылками. `noTerms` — способа доставки в этой форме нет. */
interface Form { open: () => unknown; save: () => void; sent: () => Record<string, any> | undefined; again?: () => void; created?: boolean; noTerms?: boolean }
const press = (name: string | RegExp) => fireEvent.click(screen.getByRole("button", { name }));
const FORMS: Record<string, Form> = {
  "Данные отправки (приёмка)": { open: () => render(<DispatchCard project={PROJECT} canEdit close={vi.fn()} />), save: () => press("Сохранить"), sent: () => writes()[0]?.body },
  "Данные отправки проекта": { open: () => render(<ProjectDataWindow project={PROJECT} customer="ООО «Ромашка»" stored={card(values)} canManage close={vi.fn()} onSaved={vi.fn()} />), save: () => press("Сохранить"), sent: () => writes()[0]?.body },
  "Доставка КБ": { open: () => render(<ItemDeliveryWindow project={PROJECT} items={[item(values)]} close={vi.fn()} onSaved={vi.fn()} />), save: () => press("Сохранить доставку"), sent: () => writes()[0]?.body.fields },
  "Данные отправки": { open: () => render(<ShipmentDataWindow shipment={shipment(values)} close={vi.fn()} onSaved={vi.fn()} />), save: () => press("Сохранить"), sent: () => writes().find((call) => call.url.endsWith("/head"))?.body },
  "Карточка отправки на доске": { open: () => { render(<IntakeShipmentInfo shipment={shipment(values) as DispatchShipment} rights={{ canEdit: true, canHistory: false }} pl="" dn="" onShipment={vi.fn()} onHistory={vi.fn()} onConflict={vi.fn()} />); press("Редактировать: Получатель"); },
    save: () => press("Сохранить"), sent: () => writes().find((call) => call.url.endsWith("/head"))?.body, noTerms: true },
  "Заявка на отгрузку": { open: async () => { render(<ShipmentRequestWindow initialProject={PROJECT} close={vi.fn()} reload={vi.fn()} />);
    fireEvent.change(await screen.findByLabelText("Отгрузить КБ1"), { target: { value: "5" } }); }, save: () => press(/^Создать заявку/), sent: () => writes().find((call) => call.url.endsWith("/shipments"))?.body, created: true },
  "Упаковка": { open: () => { render(<PackWindow project={PROJECT} rows={[row]} shipments={[] as DispatchShipment[]} rights={{ canEdit: true, canManage: false, canWarehouse: true, canUnship: false }} reload={vi.fn()} close={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Сколько упаковать КБ1"), { target: { value: "5" } }); }, save: () => press(/^Упаковать 5 шт/), again: () => press(/^Повторить/), sent: () => writes().find((call) => call.url.endsWith("/head"))?.body },
};
const NAMES = Object.keys(FORMS);
const choose = async (field: string, option: string | RegExp) => { fireEvent.click(await screen.findByRole("combobox", { name: field })); fireEvent.click(screen.getByRole("option", { name: option })); };
const settled = () => screen.findByText(/Заказчик в справочнике/);

describe.each(NAMES)("%s", (name) => {
  const form = FORMS[name];

  it("выбранные записи уходят ссылками без текста; организация — грузополучатель адреса", async () => {
    await form.open();
    await choose("Адрес доставки", /Калуга/);
    await choose("Получатель", /Петрова/);
    expect(screen.getByRole("group", { name: "Адрес доставки" })).toHaveTextContent(KALUGA.text);
    expect(screen.getByRole("group", { name: "Телефон" })).toHaveTextContent(PETROVA.phone);
    expect(screen.getAllByText("из справочника")).toHaveLength(3);
    expect(screen.getByLabelText("Организация")).toHaveValue("АО «Ромашка-Сервис»");
    form.save();
    await waitFor(() => expect(form.sent()).toBeDefined());
    const sent = form.sent()!;
    expect(sent).toMatchObject({ address_id: "a2", contact_id: "c2", receiver: "АО «Ромашка-Сервис»" });
    for (const key of ["shipping_point", "contact", "phone"]) expect(sent).not.toHaveProperty(key);
  });

  it(form.created ? "записи карточки проекта переходят в новый документ ссылками" : "запись стоит, а человек её не трогал: ключей в запросе нет", async () => {
    values = { ...FULL, shipping_point: TULA.text, contact: IVANOV.person, address_id: "a1", contact_id: "c1" };
    await form.open();
    await settled();
    expect(await screen.findByRole("group", { name: "Адрес доставки" })).toHaveTextContent(TULA.text);
    fireEvent.change(screen.getByLabelText("Организация"), { target: { value: "ООО «Другая»" } });
    form.save();
    await waitFor(() => expect(form.sent()).toBeDefined());
    expect(form.sent()).toMatchObject({ receiver: "ООО «Другая»" });
    expect(Object.fromEntries(Object.entries(form.sent()!).filter(([key]) => /^(address_id|contact_id|shipping_point|contact|phone)$/.test(key)))).toEqual(form.created ? { address_id: "a1", contact_id: "c1" } : {});
  });

  it("«×» снимает ссылку (null) и оставляет текст; вписанное поверх уходит текстом", async () => {
    values = { ...FULL, shipping_point: TULA.text, contact: IVANOV.person, address_id: "a1", contact_id: "c1" };
    await form.open();
    await settled();
    fireEvent.click(await screen.findByRole("button", { name: "Адрес доставки: отвязать от справочника" }));
    const field = screen.getByLabelText("Адрес доставки");
    expect(field).toHaveValue(TULA.text);
    fireEvent.change(field, { target: { value: "г. Тула, ул. Мира, д. 1, склад 2" } });
    form.save();
    await waitFor(() => expect(form.sent()).toBeDefined());
    expect(form.sent()).toMatchObject({ shipping_point: "г. Тула, ул. Мира, д. 1, склад 2" });
    expect([form.sent()!.address_id, form.sent()!.contact_id]).toEqual(form.created ? [undefined, "c1"] : [null, undefined]);
  });

  it("заказчика нет в справочнике: поля как раньше и ссылка «завести»; текст уходит без ключей", async () => {
    owner = { customer: null, name: "ООО «Стойка-Про»", reason: "unknown" };
    await form.open();
    const line = await screen.findByText(/Заказчика нет в справочнике: ООО «Стойка-Про»/);
    expect(within(line).getByRole("link", { name: "завести" })).toHaveAttribute("href", `?${new URLSearchParams({ section: "customers", filter: "names", q: "ООО «Стойка-Про»" })}`);
    expect(screen.queryByRole("combobox", { name: "Адрес доставки" })).toBeNull();
    fireEvent.change(screen.getByLabelText("Адрес доставки"), { target: { value: "г. Тула, ул. Оружейная, 12" } });
    form.save();
    await waitFor(() => expect(form.sent()).toBeDefined());
    expect(form.sent()).toMatchObject({ shipping_point: "г. Тула, ул. Оружейная, 12" });
    expect(Object.keys(form.sent()!).filter((key) => key.endsWith("_id"))).toEqual([]);
  });

  it.skipIf(form.noTerms)("самовывоз прячет выбор; ссылки не уходят", async () => {
    await form.open();
    await choose("Получатель", /Иванов/);
    fireEvent.change(screen.getByLabelText("Способ доставки"), { target: { value: "САМОВЫВОЗ" } });
    expect(screen.queryByRole("combobox", { name: /Адрес|Получатель/ })).toBeNull();
    expect(screen.queryByText(/Заказчик в справочнике/)).toBeNull();
    expect(screen.getByLabelText("Получатель")).toHaveValue(IVANOV.person);
    // Карточка проекта сначала узнаёт, есть ли у КБ свой адрес: до ответа «Сохранить» не нажимается.
    await waitFor(() => { if (!form.sent()) form.save(); expect(form.sent()).toBeDefined(); });
    expect(form.sent()).toMatchObject({ terms: "САМОВЫВОЗ", contact: IVANOV.person });
    expect(Object.keys(form.sent()!).filter((key) => key.endsWith("_id"))).toEqual([]);
  });

  it("отказ сервера — его словами, выбор на месте", async () => {
    const said = "Адрес в архиве: верните его в карточке заказчика «ООО «Ромашка»» или выберите другой";
    await form.open();
    await choose("Адрес доставки", /Калуга/);
    answer = (call) => call.method !== "GET" && JSON.stringify(call.body).includes("address_id") ? json({ detail: said }, 422) : undefined;
    form.save();
    expect(await screen.findByText(new RegExp("Адрес в архиве: верните его в карточке"))).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Адрес доставки" })).toHaveTextContent(KALUGA.text);
  });
});

describe.each(NAMES)("запись убрали в архив, пока окно открыто: %s", (name) => {
  it("после отказа список перечитан, записи в нём нет, повтор её не шлёт", async () => {
    const form = FORMS[name];
    await form.open();
    await choose("Адрес доставки", /Калуга/);
    owner = { customer: { ...DAISY, address_records: [TULA, { ...KALUGA, archived_at: "2026-12-27T10:00:00+01:00" }] }, name: "ООО «Ромашка»", reason: null };
    answer = (call) => call.method !== "GET" && JSON.stringify(call.body).includes('"a2"') ? json({ detail: "Адрес в архиве" }, 422) : undefined;
    form.save();
    expect(await screen.findByText(/Адрес в архиве/)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("group", { name: "Адрес доставки" })).toBeNull());
    expect(screen.getByLabelText("Адрес доставки")).toHaveValue(KALUGA.text);
    fireEvent.click(screen.getByRole("combobox", { name: "Адрес доставки: выбрать из справочника" }));
    expect(screen.queryByRole("option", { name: /Калуга/ })).toBeNull();
    fireEvent.click(screen.getByRole("option", { name: /Тула/ }));
    const before = writes().length;
    (form.again ?? form.save)();
    await waitFor(() => expect(writes().length).toBeGreaterThan(before));
    await waitFor(() => expect(JSON.stringify(writes().slice(before).map((call) => call.body))).toContain('"a1"'));
    expect(JSON.stringify(writes().slice(before).map((call) => call.body))).not.toContain('"a2"');
  });
});

describe.each(NAMES)("отправку оставили с прежним текстом: %s", (name) => {
  it.each([["ссылка снята (null)", { address_id: null, contact_id: null }], ["прежний ответ без ключей", {}]])("%s — текст стоит как вписанный, ничего не выбрано", async (_shape, ids) => {
    values = { ...FULL, ...ids };
    await FORMS[name].open();
    await settled();
    await waitFor(() => expect(screen.getByRole("textbox", { name: "Адрес доставки" })).toHaveValue(FULL.shipping_point));
    expect(screen.getByRole("textbox", { name: "Получатель" })).toHaveValue(FULL.contact);
    expect(screen.queryByRole("group", { name: "Адрес доставки" })).toBeNull();
    expect(screen.queryByText(/^(из справочника|как у проекта)$/)).toBeNull();
    fireEvent.change(screen.getByLabelText("Организация"), { target: { value: "ООО «Другая»" } });
    FORMS[name].save();
    await waitFor(() => expect(FORMS[name].sent()).toBeDefined());
    expect(Object.keys(FORMS[name].sent()!).filter((key) => key.endsWith("_id"))).toEqual([]);
  });
});

describe("слова сервера не теряются", () => {
  const kept = "Прежняя доставка осталась в упакованных отправках: PL901К.2-1";
  it("упаковка в новую отправку: `warning` ответа — под сообщением об успехе, и если шаг пришлось повторить", async () => {
    let broken = true;
    answer = (call) => call.url.includes("project-ship") ? json({ shipment: { ...shipment(BLANK), version: 1 }, warning: kept })
      : call.url.endsWith("/head") && broken ? json({ detail: "нет связи" }, 503) : undefined;
    values = { ...FULL };
    FORMS["Упаковка"].open();
    await settled();
    fireEvent.change(screen.getByLabelText("Организация"), { target: { value: "ООО «Другая»" } });
    FORMS["Упаковка"].save();
    await screen.findByRole("button", { name: /^Повторить/ });
    broken = false;
    press(/^Повторить/);
    expect(await screen.findByText(/^Упаковано: 901К\.2 · PL-1$/)).toHaveClass("success-banner");
    expect(screen.getByText(kept).closest(".warning-inline")).toBeInTheDocument();
  });

  it.each([["слова сервера", { warnings: ["Перепечатайте PL-1", "Трек X записан по прежним данным: проверьте его"] }, ["Перепечатайте PL-1", "Трек X записан по прежним данным: проверьте его"]], ["прежний сервер", {}, ["Перепечатайте этикетки и документы"]]])("«Взять данные КБ»: %s", async (_name, more, said) => {
    values = { ...FULL };
    answer = (call) => call.body.refresh_delivery ? json({ shipment: { ...shipment(values), version: 5 }, ...more }) : undefined;
    FORMS["Данные отправки"].open();
    press("Взять данные КБ");
    expect(await screen.findByText("Доставка обновлена")).toHaveClass("success-banner");
    for (const text of said) expect(screen.getByText(text).closest(".warning-inline")).toBeInTheDocument();
  });
});

describe("упаковка: «Повторить» шлёт то, что собрано при первом нажатии", () => {
  const second = { ...row, item_index: "КБ2", good_id: "g2" } as IntakeRow;
  /** Экран перечитывает строки: КБ1 упакована целиком и из выбора ушла; `left` — что осталось. */
  function Host({ left }: { left: IntakeRow[] }) {
    const [rows, setRows] = useState<IntakeRow[]>([row, second]);
    return <PackWindow project={PROJECT} rows={rows} shipments={[]} rights={{ canEdit: true, canManage: false, canWarehouse: true, canUnship: false }} reload={async () => setRows(left)} close={vi.fn()} />;
  }
  const own = { ...FULL, terms: "САМОВЫВОЗ", carrier: "", shipping_point: "" };
  const headOf = (call: Call) => { const { version: _version, ...fields } = call.body; return fields; };
  const heads = () => writes().filter((call) => call.url.endsWith("/head"));
  const start = async (left: IntakeRow[]) => {
    answer = (call) => call.url.includes("item-addressees") ? json({ project: PROJECT, items: [item(own), item(BLANK, "КБ2")] })
      : call.url.includes("project-ship") ? json({ shipment: { ...shipment(own), version: 1 }, warning: "Прежняя доставка осталась в упакованных отправках: PL901К.2-1" })
      : call.url.endsWith("/head") && heads().length === 1 ? json({ detail: "нет связи" }, 503) : undefined;
    render(<Host left={left} />);
    await waitFor(() => expect(screen.getByLabelText("Способ доставки")).toHaveValue("САМОВЫВОЗ"));
    fireEvent.change(screen.getByLabelText("Сколько упаковать КБ1"), { target: { value: "6" } });
    fireEvent.change(screen.getByLabelText("Организация"), { target: { value: "ООО «Другая»" } });
    press(/^Упаковать 6 шт/);
    await screen.findByRole("button", { name: "Повторить: Данные отправки" });
  };

  it("КБ упакована целиком, осталась другая без доставки: способ и ТК заказчика в повтор не попадают", async () => {
    await start([second]);
    expect(screen.getByLabelText("Способ доставки")).toHaveValue("САМОВЫВОЗ");
    press("Повторить: Данные отправки");
    await waitFor(() => expect(heads()).toHaveLength(2));
    expect(headOf(heads()[0])).toEqual({ receiver: "ООО «Другая»" });
    expect(headOf(heads()[1])).toEqual(headOf(heads()[0]));
  });

  it("упаковывать больше нечего: форма с «Повторить» остаётся, повтор тот же", async () => {
    await start([]);
    press("Повторить: Данные отправки");
    await waitFor(() => expect(heads()).toHaveLength(2));
    expect(headOf(heads()[1])).toEqual(headOf(heads()[0]));
    expect(await screen.findByText(/^Упаковано: 901К\.2 · PL-1$/)).toHaveClass("success-banner");
    expect(screen.getByText(/^Прежняя доставка осталась/).closest(".warning-inline")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Повторить/ })).toBeNull();
  });

  it.each([["осталась другая КБ", [second]], ["ничего не осталось", []]])("«Не повторять» (%s): слова сервера, сказанные до сбоя, остаются на экране", async (_name, left) => {
    await start(left as IntakeRow[]);
    press("Не повторять");
    expect(screen.queryByRole("button", { name: /^Повторить/ })).toBeNull();
    expect(screen.getByText("Прежняя доставка осталась в упакованных отправках: PL901К.2-1")).toBeInTheDocument();
  });

  it("поправленное после сбоя уходит поправленным", async () => {
    await start([second]);
    fireEvent.change(screen.getByLabelText("Организация"), { target: { value: "АО «Третья»" } });
    press("Повторить: Данные отправки");
    await waitFor(() => expect(heads()).toHaveLength(2));
    expect(headOf(heads()[1])).toEqual({ receiver: "АО «Третья»" });
  });
});

describe("сохранили, сервер сказал слово, окно осталось открытым", () => {
  const said = ["Данные доставки изменены: перепечатайте PL901К.2-1"];
  const moved = "г. Калуга, ул. Садовая, д. 24, корп. 2";
  it.each(["Данные отправки", "Данные отправки проекта"])("%s: поля — из ответа, следующее сохранение прежний адрес не вернёт", async (name) => {
    const form = FORMS[name];
    values = { ...FULL };
    await form.open();
    await choose("Адрес доставки: выбрать из справочника", /Калуга/);
    const stored = { ...FULL, shipping_point: moved, address_id: "a2" };  // запись за это время поправили: сервер записал новый текст
    answer = (call) => call.method === "PUT" ? json({ shipment: { ...shipment(stored), version: 5 }, addressee: { ...card(stored), version: 5 }, ...("address_id" in call.body ? { warnings: said } : {}) }) : undefined;
    form.save();
    expect(await screen.findByText(/перепечатайте PL901К.2-1/)).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Адрес доставки" })).toHaveTextContent(moved);
    fireEvent.change(screen.getByLabelText("Организация"), { target: { value: "ООО «Другая»" } });
    const before = writes().length;
    form.save();
    await waitFor(() => expect(writes().length).toBe(before + 1));
    expect(writes().at(-1)!.body).toEqual({ version: 5, receiver: "ООО «Другая»", ...(name === "Данные отправки проекта" ? { project: PROJECT } : {}) });
  });
});

describe("доставка КБ: запись от карточки проекта", () => {
  const inherited = () => ({ ...item({ ...FULL, shipping_point: TULA.text, contact: IVANOV.person, address_id: "a1", contact_id: "c1" }), provenance: { shipping_point: "project", contact: "project", phone: "project" } }) as unknown as ItemAddressee;
  const show = async (items: ItemAddressee[]) => { render(<ItemDeliveryWindow project={PROJECT} items={items} close={vi.fn()} onSaved={vi.fn()} />); await settled(); };

  it("«как у проекта», без «×»; выбор другой записи — своя запись КБ", async () => {
    await show([inherited()]);
    expect(screen.getAllByText("как у проекта")).toHaveLength(3);
    expect(screen.queryByRole("button", { name: /отвязать/ })).toBeNull();
    await choose("Адрес доставки: выбрать другую запись", /Калуга/);
    expect(screen.getByRole("button", { name: "Адрес доставки: отвязать от справочника" })).toBeInTheDocument();
    press("Сохранить доставку");
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body.fields).toEqual({ address_id: "a2" });
  });

  it("«Ввести другой адрес…» без правки сохранять нечего; вписанное — свой текст КБ, ключа нет", async () => {
    await show([inherited()]);
    await choose("Адрес доставки: выбрать другую запись", "Ввести другой адрес…");
    expect(screen.getByRole("button", { name: "Сохранить доставку" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Адрес доставки"), { target: { value: "г. Омск" } });
    press("Сохранить доставку");
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body.fields).toEqual({ shipping_point: "г. Омск" });
  });

  it("своя запись КБ снимается «×», как раньше", async () => {
    await show([{ ...inherited(), provenance: { shipping_point: "item", contact: "project", phone: "project" } } as unknown as ItemAddressee]);
    press("Адрес доставки: отвязать от справочника");
    press("Сохранить доставку");
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body.fields).toEqual({ address_id: null });
  });
});

it("доставка нескольких КБ: выбор уходит всем в `fields`, разные значения названы", async () => {
  render(<ItemDeliveryWindow project={PROJECT} items={[item({ ...FULL, address_id: "a1" }), item({ ...FULL, shipping_point: "Клин" }, "КБ2")]} close={vi.fn()} onSaved={vi.fn()} />);
  fireEvent.click(await screen.findByText("разные — выбрать из справочника"));
  fireEvent.click(screen.getByRole("option", { name: /Тула/ }));
  press("Сохранить доставку");
  await waitFor(() => expect(writes()).toHaveLength(1));
  expect(writes()[0].url).toMatch(/item-addressees\/bulk$/);
  expect(writes()[0].body.items.map((line: { fields: unknown }) => line.fields)).toEqual([{ address_id: "a1" }, { address_id: "a1" }]);
});

describe("список записей", () => {
  const open = async (more: Partial<Values> = {}) => { values = { ...BLANK, ...more } as Values; FORMS["Данные отправки проекта"].open(); await settled(); };
  const names = () => within(screen.getByRole("listbox")).getAllByRole("option").map((option) => option.textContent);

  it("адреса: основной первым, без архивных, последней — «Ввести другой адрес…»", async () => {
    await open();
    fireEvent.click(screen.getByRole("combobox", { name: "Адрес доставки" }));
    expect(names()).toEqual(["г. Тула, ул. Мира, д. 1основной · въезд со двора", "г. Калуга, ул. Садовая, д. 24принимает АО «Ромашка-Сервис»", "Ввести другой адрес…"]);
  });

  it("получатели выбранного адреса — первыми", async () => {
    await open();
    fireEvent.click(screen.getByRole("combobox", { name: "Получатель" }));
    expect(names()[0]).toContain("Иванов Иван");
    fireEvent.keyDown(screen.getByRole("combobox", { name: "Получатель" }), { key: "Escape" });
    expect(screen.queryByRole("listbox")).toBeNull();
    await choose("Адрес доставки", /Калуга/);
    fireEvent.click(screen.getByRole("combobox", { name: "Получатель" }));
    expect(names()[0]).toBe("Петрова Анна+7 900 555-20-08 доб. 114 · для этого адреса");
  });

  it("клавиши: стрелки и Enter выбирают; Esc закрывает только список, а не окно", async () => {
    const close = vi.fn();
    values = { ...BLANK };
    render(<ProjectDataWindow project={PROJECT} customer="" stored={card(values)} canManage close={close} onSaved={vi.fn()} />);
    await settled();
    const box = screen.getByRole("combobox", { name: "Адрес доставки" });
    fireEvent.keyDown(box, { key: "ArrowDown" });
    fireEvent.keyDown(box, { key: "Escape" });
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(close).not.toHaveBeenCalled();
    fireEvent.keyDown(box, { key: "ArrowDown" });
    fireEvent.keyDown(box, { key: "ArrowDown" });
    expect(box).toHaveAttribute("aria-activedescendant", within(screen.getByRole("listbox")).getAllByRole("option")[1].id);
    fireEvent.keyDown(box, { key: "Enter" });
    expect(screen.getByRole("group", { name: "Адрес доставки" })).toHaveTextContent(KALUGA.text);
    expect(writes()).toEqual([]);
  });

  it("скан ничего не выбирает и не отвязывает", async () => {
    await open({ address_id: "a1", shipping_point: TULA.text });
    let clock = 1_000_000;
    const scan = (target: Element) => { clock += 5000; for (const key of [..."FRX.831", "Enter"]) { clock += 8; const event = createEvent.keyDown(target, { key }); Object.defineProperty(event, "timeStamp", { value: clock }); if (fireEvent(target, event) && key === "Enter") fireEvent.click(target); } };
    fireEvent.click(screen.getByRole("combobox", { name: "Получатель" }));
    scan(screen.getByRole("combobox", { name: "Получатель" }));
    scan(screen.getByRole("button", { name: "Адрес доставки: отвязать от справочника" }));
    expect(screen.queryByRole("group", { name: "Получатель" })).toBeNull();
    expect(screen.getByRole("group", { name: "Адрес доставки" })).toHaveTextContent(TULA.text);
  });

  it("«Ввести другой адрес…» — обычное поле, вернуться к выбору можно; тот же выбор, что лежит, ключа не шлёт", async () => {
    await open({ ...FULL, address_id: "a1", shipping_point: TULA.text });
    fireEvent.click(screen.getByRole("combobox", { name: "Адрес доставки: выбрать другую запись" }));
    fireEvent.click(screen.getByRole("option", { name: "Ввести другой адрес…" }));
    expect(screen.getByLabelText("Адрес доставки")).toHaveValue(TULA.text);
    await choose("Адрес доставки: выбрать из справочника", /Тула/);
    fireEvent.change(screen.getByLabelText("Организация"), { target: { value: "ООО «Другая»" } });
    press("Сохранить");
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body).toEqual({ project: PROJECT, version: 3, receiver: "ООО «Другая»" });
  });
});

describe("подставляется и показывается", () => {
  it("способ и ТК заказчика — только в пустую форму, стёртое не возвращается", async () => {
    FORMS["Данные отправки проекта"].open();
    await settled();
    await waitFor(() => expect(screen.getByLabelText("Перевозчик")).toHaveValue("СДЭК"));
    fireEvent.change(screen.getByLabelText("Способ доставки"), { target: { value: "" } });
    expect(screen.getByLabelText("Способ доставки")).toHaveValue("");
    cleanup();
    values = { ...BLANK, receiver: "АО «Другая»" };
    FORMS["Данные отправки проекта"].open();
    await settled();
    expect(screen.getByLabelText("Способ доставки")).toHaveValue("");
    cleanup();
    values = { ...BLANK, receiver: "ООО «Ромашка»" };  // название заказчика подставил сервер — форма пуста
    FORMS["Данные отправки проекта"].open();
    await waitFor(() => expect(screen.getByLabelText("Перевозчик")).toHaveValue("СДЭК"));
  });

  it("справочник ответил позже, чем начали печатать: набранное и курсор на месте", async () => {
    let release: (response: Response) => void = () => undefined;
    ownerAnswer = () => new Promise<Response>((resolve) => { release = resolve; });
    FORMS["Данные отправки проекта"].open();
    const field = screen.getByLabelText("Адрес доставки");
    fireEvent.focus(field);
    release(json(owner));
    await settled();
    expect(screen.getByLabelText("Адрес доставки")).toBe(field);
    fireEvent.change(field, { target: { value: "г. Клин" } });
    expect(field).toHaveValue("г. Клин");
  });

  it("заказчик без записей: поля как раньше, ссылка — в его карточку", async () => {
    owner = { customer: { ...DAISY, address_records: [], contact_records: [] }, name: "ООО «Ромашка»", reason: null };
    FORMS["Данные отправки проекта"].open();
    const line = await settled();
    expect(line).toHaveTextContent("адресов и получателей у него нет");
    expect(within(line).getByRole("link", { name: "добавить в справочнике" })).toHaveAttribute("href", "?section=customers&customer=r");
    expect(screen.queryByRole("combobox", { name: "Адрес доставки" })).toBeNull();
  });

  it("вернулись из карточки заказчика — записи перечитаны, набранное цело", async () => {
    FORMS["Данные отправки проекта"].open();
    await settled();
    fireEvent.change(screen.getByLabelText("Организация"), { target: { value: "Набрано" } });
    const link = screen.getByRole("link", { name: "изменить в справочнике" });
    link.addEventListener("click", (event) => event.preventDefault());
    fireEvent.click(link);
    const before = calls.filter((call) => call.url.includes("of-project")).length;
    fireEvent.focus(window);
    await waitFor(() => expect(calls.filter((call) => call.url.includes("of-project"))).toHaveLength(before + 1));
    expect(screen.getByLabelText("Организация")).toHaveValue("Набрано");
  });

  it.each([["ambiguous", "Заказчик подходит нескольким в справочнике"], ["archived", "Заказчик в архиве справочника"], ["other_inn", "У заказчика в справочнике не записан этот ИНН"], ["new_reason", "Заказчика нет в справочнике"]])("почему заказчика нет: %s", async (reason, text) => {
    owner = { customer: null, name: "ООО «Ирис»", reason };
    FORMS["Данные отправки проекта"].open();
    expect(await screen.findByText(new RegExp(`^${text}: ООО «Ирис»`))).toBeInTheDocument();
  });

  it("прежний сервер справочника не знает — форма как раньше, без строки и ошибок", async () => {
    ownerAnswer = () => json({ detail: [{ type: "uuid_parsing", loc: ["path", "customer_id"] }] }, 422);
    FORMS["Данные отправки проекта"].open();
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(screen.getByLabelText("Адрес доставки")).toHaveValue("");
    expect(screen.queryByText(/справочник/)).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("читатель видит текст и отметку, выбора нет и справочник не спрашивается", async () => {
    values = { ...FULL, shipping_point: TULA.text, address_id: "a1" };
    render(<DispatchCard project={PROJECT} canEdit={false} close={vi.fn()} />);
    expect(await screen.findByLabelText("Адрес доставки")).toHaveValue(TULA.text);
    expect(screen.getByLabelText("Адрес доставки")).toBeDisabled();
    expect(screen.getByText("из справочника")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /справочник/ })).toBeNull();
    expect(calls.some((call) => call.url.includes("of-project"))).toBe(false);
  });

  it("пустая карточка: «Подставить» основные записи — выбор ссылками", async () => {
    FORMS["Данные отправки (приёмка)"].open();
    const line = await screen.findByRole("region", { name: "Данные доставки того же заказчика" });
    expect(line).toHaveTextContent("Основное в справочнике: адрес г. Тула, ул. Мира, д. 1 · получатель Иванов Иван, +7 900 555-20-07");
    fireEvent.click(within(line).getByRole("button", { name: "Подставить" }));
    press("Сохранить");
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body).toEqual({ project: PROJECT, version: 3, address_id: "a1", contact_id: "c1", terms: "ДОСТАВКА ТК", carrier: "СДЭК" });
  });

  const reprint = "Данные доставки изменены: перепечатайте PL901К.2-1, DN901К.2-1";
  it.each(["Данные отправки", "Данные отправки (приёмка)", "Данные отправки проекта", "Упаковка", "Карточка отправки на доске"])("слова сервера о бумагах видны: %s", async (name) => {
    FORMS[name].open();
    await choose("Адрес доставки", /Калуга/);
    answer = (call) => call.method === "PUT" && "address_id" in call.body ? json({ shipment: { ...shipment(BLANK), version: 9, status: "Упакована", pl_number: "PL901К.2-1", dn_number: "DN901К.2-1" }, addressee: card(BLANK), warnings: [reprint] }) : undefined;
    FORMS[name].save();
    expect(await screen.findByText(new RegExp("перепечатайте PL901К.2-1, DN901К.2-1"))).toBeInTheDocument();
  });

  it("упаковка: доставка КБ пришла позже справочника — её способ не затёрт; подставленное уходит, когда своего нет", async () => {
    let release: () => void = () => undefined;
    const base = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).includes("item-addressees")) await new Promise<void>((resolve) => { release = resolve; });
      return base(input, init);
    }));
    values = { ...BLANK, receiver: "ООО «Ромашка»", terms: "САМОВЫВОЗ" };
    FORMS["Упаковка"].open();
    await settled();
    expect(screen.getByLabelText("Способ доставки")).toHaveValue("");
    release();
    await waitFor(() => expect(screen.getByLabelText("Способ доставки")).toHaveValue("САМОВЫВОЗ"));
    cleanup(); vi.stubGlobal("fetch", base); calls = [];
    values = { ...BLANK, receiver: "ООО «Ромашка»" };
    FORMS["Упаковка"].open();
    await waitFor(() => expect(screen.getByLabelText("Перевозчик")).toHaveValue("СДЭК"));
    FORMS["Упаковка"].save();
    await waitFor(() => expect(FORMS["Упаковка"].sent()).toMatchObject({ terms: "ДОСТАВКА ТК", carrier: "СДЭК" }));
  });

  it("окно упаковки с подставленными способом и ТК закрывается без вопроса", async () => {
    const close = vi.fn();
    render(<PackWindow project={PROJECT} rows={[row]} shipments={[]} rights={{ canEdit: true, canManage: false, canWarehouse: true, canUnship: false }} reload={vi.fn()} close={close} />);
    await settled();
    await waitFor(() => expect(screen.getByLabelText("Перевозчик")).toHaveValue("СДЭК"));
    fireEvent.click(screen.getByRole("button", { name: /Закрыть/ }));
    expect(close).toHaveBeenCalled();
  });

  it("нажатие мышью по строке списка не уводит фокус: список не закрывается раньше щелчка", async () => {
    FORMS["Данные отправки проекта"].open();
    fireEvent.click(await screen.findByRole("combobox", { name: "Адрес доставки" }));
    expect(fireEvent.mouseDown(screen.getByRole("option", { name: /Калуга/ }))).toBe(false);
    fireEvent.click(screen.getByRole("option", { name: /Калуга/ }));
    expect(screen.getByRole("group", { name: "Адрес доставки" })).toHaveTextContent(KALUGA.text);
  });
});

describe("карточка отправки на доске", () => {
  const board = (more: Partial<Values> = {}, onShipment = vi.fn()) => {
    values = { ...FULL, ...more };
    return { onShipment, ...render(<IntakeShipmentInfo shipment={shipment(values) as DispatchShipment} rights={{ canEdit: true, canHistory: false }} pl="" dn="" onShipment={onShipment} onHistory={vi.fn()} onConflict={vi.fn()} />) };
  };

  it("вне правки: отметка у выбранного, справочник не спрашивается; карандаш адреса открывает блок с выбором", async () => {
    board({ address_id: "a1", shipping_point: TULA.text });
    expect(screen.getAllByText("из справочника")).toHaveLength(1);
    expect(calls).toEqual([]);
    press("Изменить: Адрес");
    await waitFor(() => expect(screen.getByRole("combobox", { name: "Адрес доставки: выбрать другую запись" })).toHaveFocus());
  });

  it("выбор той же записи поверх набранного текста — тоже правка: уходит одна ссылка", async () => {
    board({ shipping_point: TULA.text });
    press("Редактировать: Получатель");
    await choose("Адрес доставки: выбрать из справочника", /Тула/);
    expect(screen.getByText("● не сохранено")).toBeInTheDocument();
    press("Сохранить");
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body).toEqual({ version: 4, address_id: "a1" });
  });

  it("«Отмена» забывает выбор: следующая правка его не отправит", async () => {
    board({ shipping_point: TULA.text });
    press("Редактировать: Получатель");
    await choose("Адрес доставки: выбрать из справочника", /Калуга/);
    press("Отмена");
    expect(screen.getByText(TULA.text)).toBeInTheDocument();
    press("Редактировать: Получатель");
    fireEvent.change(screen.getByLabelText("Организация"), { target: { value: "ООО «Другая»" } });
    press("Сохранить");
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body).toEqual({ version: 4, receiver: "ООО «Другая»" });
  });

  it("открыли другую отправку — выбор и правка прежней к ней не относятся", async () => {
    const { rerender } = board({ shipping_point: "" });
    press("Редактировать: Получатель");
    await choose("Адрес доставки", /Калуга/);
    rerender(<IntakeShipmentInfo shipment={{ ...shipment(values), id: "s2" } as DispatchShipment} rights={{ canEdit: true, canHistory: false }} pl="" dn="" onShipment={vi.fn()} onHistory={vi.fn()} onConflict={vi.fn()} />);
    expect(screen.queryByRole("group", { name: "Адрес доставки" })).toBeNull();
    press("Редактировать: Получатель");
    press("Сохранить");
    expect(writes()).toEqual([]);
  });

  it("«перепечатайте PL…» одной отправки на карточку другой не переходит", async () => {
    const { rerender } = board({ shipping_point: "" });
    answer = (call) => call.method === "PUT" ? json({ shipment: { ...shipment(values), version: 5 }, warnings: ["перепечатайте PL-А"] }) : undefined;
    press("Редактировать: Получатель");
    await choose("Адрес доставки", /Калуга/);
    press("Сохранить");
    expect(await screen.findByText(/перепечатайте PL-А/)).toBeInTheDocument();
    rerender(<IntakeShipmentInfo shipment={{ ...shipment(values), id: "s2" } as DispatchShipment} rights={{ canEdit: true, canHistory: false }} pl="" dn="" onShipment={vi.fn()} onHistory={vi.fn()} onConflict={vi.fn()} />);
    expect(screen.queryByText(/перепечатайте PL-А/)).toBeNull();
  });

  it("самовывоз: адреса и выбора нет, получатель — текст", async () => {
    board({ terms: "САМОВЫВОЗ", carrier: "", contact_id: "c1" });
    press("Редактировать: Получатель");
    expect(screen.queryByLabelText("Адрес доставки")).toBeNull();
    expect(screen.getByRole("textbox", { name: "Получатель" })).toHaveValue("Иванов И.");
    expect(screen.queryByText(/Заказчик в справочнике/)).toBeNull();
  });
});

describe("заявка на отгрузку", () => {
  const form = FORMS["Заявка на отгрузку"];

  it("запись карточки уже в архиве: заявка уходит текстом, справочник её не останавливает", async () => {
    values = { ...FULL, shipping_point: "г. Клин, ул. Старая, д. 3", address_id: "a3" };
    await form.open();
    await settled();
    form.save();
    await waitFor(() => expect(form.sent()).toBeDefined());
    expect(form.sent()).toMatchObject({ shipping_point: "г. Клин, ул. Старая, д. 3" });
    expect(form.sent()).not.toHaveProperty("address_id");
  });

  it("адрес набран раньше, чем пришла карточка: её запись к набранному не приписывается", async () => {
    let release: () => void = () => undefined;
    const base = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).includes("project-addressees")) await new Promise<void>((resolve) => { release = resolve; });
      return base(input, init);
    }));
    values = { ...FULL, shipping_point: TULA.text, contact: IVANOV.person, address_id: "a1", contact_id: "c1" };
    await form.open();
    await settled();
    fireEvent.click(screen.getByRole("combobox", { name: "Адрес доставки" }));
    fireEvent.click(screen.getByRole("option", { name: "Ввести другой адрес…" }));
    fireEvent.change(screen.getByLabelText("Адрес доставки"), { target: { value: "г. Омск" } });
    release();
    await waitFor(() => expect(screen.getByLabelText("Тип УПД")).toHaveValue("ЭДО"));
    form.save();
    await waitFor(() => expect(form.sent()).toBeDefined());
    expect(form.sent()).toMatchObject({ shipping_point: "г. Омск", contact_id: "c1" });
    expect(form.sent()).not.toHaveProperty("address_id");
  });

  it("у КБ своя доставка: способ и ТК заказчика в заявку не подставляются", async () => {
    answer = (call) => call.url.includes("item-addressees") ? json({ project: PROJECT, items: [{ ...item(BLANK), overrides: { terms: "САМОВЫВОЗ" } }] }) : undefined;
    await form.open();
    await settled();
    await waitFor(() => expect(calls.some((call) => call.url.includes("item-addressees"))).toBe(true));
    form.save();
    await waitFor(() => expect(form.sent()).toBeDefined());
    expect(form.sent()).toMatchObject({ terms: null, carrier: "" });
  });

  it("подставленные способ и ТК — не ввод: заявка закрывается без вопроса", async () => {
    const close = vi.fn();
    render(<ShipmentRequestWindow initialProject={PROJECT} close={close} reload={vi.fn()} />);
    await waitFor(() => expect(screen.getByLabelText("Перевозчик")).toHaveValue("СДЭК"));
    press("Закрыть окно");
    expect(close).toHaveBeenCalled();
  });
});
