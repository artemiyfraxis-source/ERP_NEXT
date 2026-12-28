import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { Principal } from "./api";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ProductionIntakePage } from "./ProductionIntakePage";
import { setRightsPrincipal } from "./rights";
import { forgetPersonalViews } from "./personalViews";

const base = { user: { id: "u1", email: "k@example.test", name: "Сотрудник", department: "Склад" }, roles: ["foreman"], access_level: "foreman" };
const warehouse = { ...base, permissions: { shipping_goods: "edit" as const } };
const manager = { ...base, permissions: { shipping: "edit" as const } };
const both = { ...base, permissions: { shipping: "edit" as const, shipping_goods: "edit" as const } };
const viewer = { ...base, permissions: { shipping: "view" as const } };

const row = (over: Record<string, unknown>) => ({
  project: "591К.3", customer: "Заказчик", deadline: "2026-11-12", item_index: "КБ1", name: "Жгут", unit: "шт", stage: "В работе",
  project_stage: "В работе", pack_decided: false, needed: "40", launched: "40", delivered: "26", accepted: "6", packed: "0", sent: "0", remaining: "20",
  good_id: "g1", good_version: 1, grn: "ГП.26.0000001", location: "", tasks: [{ number: "ПЗ-0001", status: "Запущено", site: "ЖУК", quantity: 40, delivered: "26" }], ...over,
});
/** 591К.3 КБ1: цех сдал 20, принято 6 (на складе 6, упаковать можно 6); 600К.1 «Новый» — ждёт запуска. */
const ROWS = [
  row({ pack_permission_remaining: "6", pack_permission_quantity: "6" }),
  row({ project: "600К.1", customer: "Ожидающий", item_index: "КБ7", name: "Шлейф", stage: "Новый", project_stage: "Новый", needed: "8", launched: "0", delivered: "0", accepted: "0", remaining: "8", good_id: null, tasks: [] }),
  row({ project: "710К.2", customer: "Без разрешения", item_index: "КБ2", name: "Кабель", needed: "10", launched: "10", delivered: "10", accepted: "10", remaining: "0", tasks: [] }),
];
const line = (over: Record<string, unknown> = {}) => ({ id: "l1", good_id: "g1", project: "828К.", item_index: "КБ3", article: "", name: "Жгут для ТМЛР", requested: "45", picked: "45", shortage: "0", unit: "шт", grn: "ГП.26.0000126", ...over });
const shipment = (over: Record<string, unknown> = {}) => ({
  id: "s1", number: "ОТГ-20261124-01", version: 3, created_at: "2026-11-05T09:00:00", status: "Упакована", customer: "ООО «НТЦ Альбатрос»", receiver: "", shipping_point: "",
  contact: "", phone: "", terms: null, carrier: "", deadline: "2026-12-02", upd_type: null, upd_number: "", upd_date: null, upd_url: "", pl_number: "PL828К.-1", dn_number: "DN828К.-1",
  track_number: "", packed_at: "2026-11-05", shipped_at: null, manager: "", note: "", tk_note: "", places: 1, weight: "", boxes: [], inherited: [],
  missing_data: ["способ доставки", "адрес"], missing_ship: ["способ доставки", "адрес", "тип УПД"], ready_for_track: false, ready_to_ship: false,
  lines: [line()], ...over,
});
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
let calls: Array<{ url: string; method: string; body: unknown }> = [];
let intakeRows: unknown[] = ROWS;
let shipments: unknown[] = [];
let forecast: Record<string, unknown> = {};

function stub() {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input), method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/shipping/intake") return json({ rows: intakeRows });
    if (url === "/api/shipping/shipments" && method === "GET") return json({ shipments });
    if (url.startsWith("/api/shipping/shipments?shipment=")) return json({ shipments: [] });
    if (url.startsWith("/api/shipping/item-addressees?")) return json({ items: [] });
    if (url === "/api/shipping/project-addressees") return json({ addressees: [] });
    if (url === "/api/shipping/forecast") return json({ projects: forecast });
    if (url.startsWith("/api/shipping/project-pack-permissions?")) return json({ project: "710К.2", permissions: [{ item_index: "КБ2", name: "Кабель", quantity: "0", consumed: "0", remaining: "0", physical_remaining: "10", version: 0 }] });
    if (url.endsWith("/head")) return json({ shipment: shipment({ version: 4, contact: "Петров" }) });
    if (url.endsWith("/issue-document")) return json({ shipment: shipment() });
    if (/\/shipments\/[^/]+\/ship$/.test(url)) return json({ shipment: shipment(), closed: false, why: "" });
    return json({});
  }));
}
beforeEach(() => { vi.useFakeTimers({ now: new Date("2026-11-09T12:00:00+01:00"), toFake: ["Date"] }); window.localStorage.clear(); forgetPersonalViews(); intakeRows = ROWS; shipments = []; forecast = {}; setRightsPrincipal(null); stub(); });
afterEach(() => { cleanup(); setRightsPrincipal(null); vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals(); window.history.replaceState({}, "", "/"); });

const column = (name: string) => screen.getByRole("region", { name });
const cardsIn = (name: string) => [...column(name).querySelectorAll(".board-card")] as HTMLElement[];
const writes = () => calls.filter((call) => call.method !== "GET");
const load = async (principal: Principal = warehouse) => { render(<ProductionIntakePage principal={principal} />); await screen.findByRole("region", { name: "Производство" }); };


const SHIPMENTS = () => [
  shipment(),
  shipment({ id: "s2", pl_number: "PL711К.3-1", dn_number: "DN711К.3-1", ready_to_ship: true, missing_data: [], missing_ship: [], carrier: "ПЭК", terms: "ДОСТАВКА ТК", track_number: "10482377165", customer: "АО «Радиоком»",
    lines: [line({ id: "l2", project: "711К.3", item_index: "КБ1" })] }),
  shipment({ id: "s3", pl_number: "PL533К.11-2", status: "Закрыта", shipped_at: "2026-11-05", carrier: "СДЭК", terms: "ДОСТАВКА ТК", customer: "ООО «МЕГАТРОН»",
    lines: [line({ id: "l3", project: "533К.11", item_index: "КБ2", name: "Жгут питания" })], missing_data: [], missing_ship: [] }),
  shipment({ id: "s4", pl_number: "", dn_number: "", status: "Собрана", customer: "Набранный", deadline: null, lines: [line({ id: "l4", project: "690К.1", item_index: "КБ1" })] }),
];

describe("доска по стадиям", () => {
  it("каждая колонка рисует свои карточки: проект · заказчик, список КБ, ГРН; ни сроков, ни доставки — доставка только в окне", async () => {
    shipments = SHIPMENTS();
    await load();
    const production = cardsIn("Производство");
    expect(production).toHaveLength(1);
    expect(production[0].textContent).toContain("591К.3");
    expect(production[0].querySelector(".kb-list")!.textContent!.replace(/\u00a0/g, " ")).toContain("сдано цехом 20 · принято 6 из 40 · осталось 34");
    expect(production[0].textContent).not.toMatch(/срок|прогноз/);
    // Группы — наши этапы: «В работе» открыта (там КБ, сданная цехом), «Новый» свёрнут — только счётчик.
    expect(within(column("Производство")).getByRole("button", { name: /В работе · 1 проект · 1 КБ/ })).toHaveAttribute("aria-expanded", "true");
    expect(within(column("Производство")).getByRole("button", { name: /Новый · 1 проект · 1 КБ/ })).toHaveAttribute("aria-expanded", "false");
    expect(within(column("Производство")).queryByRole("button", { name: /Цех сдал|В ожидании/ })).toBeNull();
    expect(production[0].querySelector(".kb-list td.nm")!.textContent).toBe("Жгут");
    expect(screen.queryByText("КБ7")).toBeNull();
    fireEvent.click(within(column("Производство")).getByRole("button", { name: /Новый/ }));
    expect(screen.getByText("КБ7")).toBeInTheDocument();
    expect(screen.getByText("Шлейф")).toBeInTheDocument();
    expect(column("Производство").textContent).not.toMatch(/ждёт запуска|ничего не сдал/);
    expect(cardsIn("Принято").map((card) => card.textContent)).toEqual([expect.stringContaining("591К.3"), expect.stringContaining("710К.2"), expect.stringContaining("690К.1")]);
    expect(cardsIn("Принято")[0].querySelector(".kb-list")!.textContent).toMatch(/КБ1.*6.шт.*ГП\.26\.0000001.*можно упаковать/);
    const packed = cardsIn("Упаковано");
    expect(packed).toHaveLength(1);
    expect(packed[0].textContent).toContain("828К.");
    expect(packed[0].textContent).toContain("ООО «НТЦ Альбатрос»");
    expect(packed[0].querySelector(".kb-list td.kb")!.textContent).toBe("КБ3");
    expect(packed[0].querySelector(".board-card-head .board-card-pl")!.textContent).toBe("PL828К.-1");
    // Срок 02.12 и доставка — в окне: на карточке ни «доставка не выбрана», ни «срок».
    expect(packed[0].textContent).not.toMatch(/доставка|срок/);
    expect(cardsIn("На отгрузку")[0].textContent).not.toMatch(/срок/);
    expect(cardsIn("На отгрузку")[0].textContent).toContain("✓ Данные есть · ПЭК");
    // Закрытая отгруженная — одна строка: шапка с «✓», без списка КБ и блоков.
    const closed = cardsIn("Отгружено")[0];
    expect(closed).toHaveClass("is-closed");
    expect(within(closed).getByLabelText("Закрыта")).toBeInTheDocument();
    expect(closed.querySelector(".board-card-kb, .kb-list, .todo")).toBeNull();
    expect(closed.textContent).not.toMatch(/СДЭК|отгружено/);
  });

  it("КБ в работе, ничего не сдано: карточка со строками «КБ · название · в работе» в группе «В работе»", async () => {
    intakeRows = [row({ project: "663К.1", customer: "НПК", item_index: "КБ1", delivered: "0", accepted: "0", remaining: "40" }), row({ project: "663К.1", customer: "НПК", item_index: "КБ2", delivered: "0", accepted: "0", remaining: "40" })];
    await load();
    const card = cardsIn("Производство")[0];
    expect(card).not.toHaveClass("is-closed");
    expect([...card.querySelectorAll(".kb-list tr")].map((tr) => tr.textContent)).toEqual(["КБ1·Жгутв работе", "КБ2·Жгутв работе"].map((text) => expect.stringContaining(text.replace("·", ""))));
    expect(within(column("Производство")).getByRole("button", { name: /В работе · 1 проект · 2 КБ/ })).toBeInTheDocument();
  });

  it("«ОТГ» нет ни на доске, ни в окне карточки", async () => {
    shipments = SHIPMENTS();
    await load(manager);
    const text = () => document.body.textContent ?? "";
    expect(text()).not.toMatch(/ОТГ/);
    fireEvent.click(within(cardsIn("Упаковано")[0]).getByRole("button", { name: /^Открыть 828К\./ }));
    expect(await screen.findByRole("dialog", { name: /Карточка 828К\. · КБ3 · PL828К\.-1/ })).toBeInTheDocument();
    expect(text()).not.toMatch(/ОТГ/);
    expect(document.querySelector("[aria-label*='ОТГ']")).toBeNull();
  });

  it("блоки «Менеджер» / «Склад»: чего не хватает по ролям; склад ждёт менеджера, а не читает чужое «вносит»", async () => {
    shipments = SHIPMENTS();
    await load(warehouse);
    const packed = cardsIn("Упаковано")[0];
    expect(packed.querySelector(".todo")).toBeNull();
    expect(packed.textContent).toContain("ждём менеджера: способ доставки, адрес, тип УПД");
    expect(packed.querySelector(".board-card-act")).toBeNull();
    const noPermit = cardsIn("Принято").find((card) => card.textContent!.includes("710К.2"))!;
    expect(noPermit.textContent).toContain("нет разрешения");
    expect(noPermit.querySelector(".todo-wait")!.textContent).toBe("ждём менеджера");
    const assembled = cardsIn("Принято").find((card) => card.textContent!.includes("690К.1"))!;
    // Кнопка «Сформировать PL» — единственное, что карточка говорит о PL.
    expect(assembled.querySelector(".todo")).toBeNull();
    expect(within(assembled).getByRole("button", { name: "Сформировать PL" })).toBeInTheDocument();
    cleanup();
    await load(manager);
    const asManager = cardsIn("Упаковано")[0];
    expect(asManager.querySelector('.todo[data-role="manager"]')!.textContent).toBe("Менеджер · внестиспособ доставкиадрестип УПД");
    expect(within(asManager).getByRole("button", { name: "Внести данные…" })).toBeInTheDocument();
    cleanup();
    await load(both);
    const asBoth = cardsIn("Принято").find((card) => card.textContent!.includes("710К.2"))!;
    expect(asBoth.querySelector(".todo")).toBeNull();
    expect(cardsIn("Упаковано")[0].querySelectorAll(".todo")).toHaveLength(1);
  });

  it("кнопки следующей стадии по ролям: склад принимает и упаковывает, менеджер разрешает упаковку", async () => {
    shipments = SHIPMENTS();
    await load(warehouse);
    expect(within(cardsIn("Производство")[0]).getByRole("button", { name: "Принять КБ1…" })).toBeInTheDocument();
    expect(within(cardsIn("Принято")[0]).getByRole("button", { name: "Упаковать КБ1…" })).toBeInTheDocument();
    expect(within(cardsIn("На отгрузку")[0]).getByRole("button", { name: "Отгрузить" })).toBeEnabled();
    cleanup();
    await load(manager);
    expect(within(cardsIn("Производство")[0]).queryByRole("button", { name: /^Принять/ })).toBeNull();
    const noPermit = cardsIn("Принято").find((card) => card.textContent!.includes("710К.2"))!;
    expect(within(noPermit).getByRole("button", { name: "Разрешить упаковку…" })).toBeInTheDocument();
    // Отгружает склад: у менеджера на карточке кнопки нет, в окне — выключенная с пояснением.
    expect(within(cardsIn("На отгрузку")[0]).queryByRole("button", { name: "Отгрузить" })).toBeNull();
    fireEvent.click(within(cardsIn("На отгрузку")[0]).getByRole("button", { name: /^Открыть 711К\.3/ }));
    const shipWindow = await screen.findByRole("dialog", { name: /Карточка 711К\.3/ });
    expect(within(shipWindow).getByRole("button", { name: /^Отгрузить/ })).toBeDisabled();
    expect(shipWindow.textContent).toContain("отгружает склад");
    cleanup();
    await load(viewer);
    expect(document.querySelectorAll(".board-card-act")).toHaveLength(0);
  });

  it("«Принять на склад…» открывает окно приёмки с КБ карточки", async () => {
    await load(warehouse);
    fireEvent.click(within(cardsIn("Производство")[0]).getByRole("button", { name: "Принять КБ1…" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog.textContent).toContain("КБ1");
  });

  it("«Сформировать PL» шлёт issue-document со своей версией; «Отгрузить» спрашивает без ОТГ и шлёт /ship с версией", async () => {
    shipments = SHIPMENTS();
    const ask = vi.spyOn(window, "confirm").mockReturnValue(true);
    await load(warehouse);
    fireEvent.click(within(cardsIn("Принято").find((card) => card.textContent!.includes("690К.1"))!).getByRole("button", { name: "Сформировать PL" }));
    await waitFor(() => expect(writes()).toEqual([expect.objectContaining({ url: "/api/shipping/shipments/s4/issue-document", method: "POST", body: expect.objectContaining({ version: 3 }) })]));
    await screen.findByText(/PL сформирован: 690К\.1/);
    fireEvent.click(within(cardsIn("На отгрузку")[0]).getByRole("button", { name: "Отгрузить" }));
    expect(ask).toHaveBeenCalledWith(expect.stringContaining("711К.3 · КБ1 · PL711К.3-1"));
    expect(ask.mock.calls.at(-1)![0]).not.toMatch(/ОТГ/);
    await waitFor(() => expect(writes().at(-1)).toMatchObject({ url: "/api/shipping/shipments/s2/ship", method: "POST", body: expect.objectContaining({ version: 3 }) }));
  });

  it("пакетная упаковка: «больше заказа» — окно ERP; «Отгрузить больше заказа» повторяет с подтверждением, «Вернуться» пропускает группу", async () => {
    intakeRows = [ROWS[0], row({ item_index: "КБ2", name: "Кабель", good_id: "g2", pack_permission_remaining: "4", pack_permission_quantity: "4", accepted: "4", remaining: "4", needed: "10" }), ...ROWS.slice(1)];
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    let attempts = 0;
    const base = (globalThis.fetch as unknown as ReturnType<typeof vi.fn>).getMockImplementation() as (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>;
    (globalThis.fetch as unknown as ReturnType<typeof vi.fn>).mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input) === "/api/shipping/project-ship") {
        const body = JSON.parse(String(init?.body)); calls.push({ url: String(input), method: "POST", body });
        attempts += 1;
        return body.confirm_beyond_order ? json({ shipment: shipment(), shipped: false, closed: false, why: "", replayed: false, warning: "Прежняя доставка осталась в PL591К.3-1" })
          : json({ detail: "x", kind: "beyond_order", remainder: "4", requested: "6", rows: [{ good_id: "g1", project: "591К.3", item_index: "КБ1", ordered: "10", remainder: "4", requested: "6" }] }, 409);
      }
      return base(input, init);
    });
    await load();
    fireEvent.click(within(cardsIn("Принято")[0]).getByRole("button", { name: /^Ещё действия/ }));
    fireEvent.click(await screen.findByRole("menuitem", { name: /Упаковать все разрешённые КБ/ }));
    const dialog = await screen.findByRole("dialog", { name: "Больше заказа" });
    expect(confirm).toHaveBeenCalledTimes(1);  // обычный вопрос «Упаковать N КБ?»; про заказ — только окно ERP
    fireEvent.click(within(dialog).getByRole("button", { name: "Отгрузить больше заказа" }));
    await waitFor(() => expect(calls.filter((call) => call.url === "/api/shipping/project-ship")).toHaveLength(2));
    const sent = calls.filter((call) => call.url === "/api/shipping/project-ship");
    expect((sent[0].body as Record<string, unknown>).confirm_beyond_order).toBeUndefined();
    expect((sent[1].body as Record<string, unknown>).confirm_beyond_order).toBe(true);
    expect(await screen.findByText(/^591К\.3: Упаковано 2 КБ · [\d\s]+ шт$/)).toHaveClass("success-banner");
    expect(screen.getByText("Прежняя доставка осталась в PL591К.3-1").closest(".warning-inline")).toBeInTheDocument();
    expect(attempts).toBe(2);
  });

  it("поиск по PL, КБ и треку скрывает чужие карточки во всех колонках", async () => {
    shipments = SHIPMENTS();
    await load(warehouse);
    const search = screen.getByRole("searchbox", { name: "Поиск по доске" });
    fireEvent.change(search, { target: { value: "PL711" } });
    expect(cardsIn("На отгрузку")).toHaveLength(1);
    expect(cardsIn("Упаковано")).toHaveLength(0);
    expect(cardsIn("Производство")).toHaveLength(0);
    expect(within(column("На отгрузку")).getByText(/1 из 1/)).toBeInTheDocument();
    fireEvent.change(search, { target: { value: "10482377165" } });
    expect(cardsIn("На отгрузку")).toHaveLength(1);
    fireEvent.change(search, { target: { value: "КБ1 жгут" } });
    expect(cardsIn("Производство")).toHaveLength(1);
    fireEvent.change(search, { target: { value: "ничего-такого" } });
    expect(document.querySelectorAll(".board-card")).toHaveLength(0);
    expect(within(column("Упаковано")).getByText("Ничего не найдено.")).toBeInTheDocument();
  });

  it("чип «Только с пробелами» оставляет карточки с блокером", async () => {
    shipments = SHIPMENTS();
    await load(warehouse);
    fireEvent.click(screen.getByRole("button", { name: "Только с пробелами" }));
    expect(cardsIn("На отгрузку")).toHaveLength(0);
    expect(cardsIn("Упаковано")).toHaveLength(1);
    expect(cardsIn("Отгружено")).toHaveLength(0);
  });

  it("«ещё N»: в колонке 20 карточек, остальные — по кнопке", async () => {
    shipments = Array.from({ length: 25 }, (_, index) => shipment({ id: `d${index}`, pl_number: `PL${index}-1`, status: "Закрыта", shipped_at: "2026-11-05", missing_data: [], missing_ship: [],
      lines: [line({ id: `dl${index}`, project: `${900 + index}К.1` })] }));
    intakeRows = [];
    await load(warehouse);
    expect(cardsIn("Отгружено")).toHaveLength(20);
    fireEvent.click(within(column("Отгружено")).getByRole("button", { name: "ещё 5 · показать" }));
    expect(cardsIn("Отгружено")).toHaveLength(25);
    expect(within(column("Отгружено")).getByRole("button", { name: /Старше 30 дней — в «Журнале»/ })).toBeInTheDocument();
  });

  it("окно карточки: шаги PL → DN → УПД → трек и правка на месте шапки с версией", async () => {
    shipments = SHIPMENTS();
    await load(warehouse);
    fireEvent.click(within(cardsIn("Упаковано")[0]).getByRole("button", { name: /^Открыть 828К\./ }));
    const dialog = await screen.findByRole("dialog");
    expect([...dialog.querySelectorAll(".board-step")].map((step) => step.getAttribute("data-step"))).toEqual(["PL", "DN", "УПД", "Трек"]);
    expect(within(dialog).getByRole("button", { name: /Позиции \(1\)/ })).toBeInTheDocument();
    expect(within(dialog).getByText("Жгут для ТМЛР")).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Изменить: Получатель" }));
    fireEvent.change(within(dialog).getByRole("textbox", { name: "Получатель" }), { target: { value: "Петров" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(writes()).toEqual([expect.objectContaining({ url: "/api/shipping/shipments/s1/head", method: "PUT", body: { version: 3, contact: "Петров" } })]));
    await waitFor(() => expect(within(dialog).getByText("Петров")).toBeInTheDocument());
  });

  it("карточка отправки: «Закрыть» при несохранённой правке спрашивает окном, «Уйти без сохранения» закрывает", async () => {
    shipments = SHIPMENTS();
    await load(warehouse);
    fireEvent.click(within(cardsIn("Упаковано")[0]).getByRole("button", { name: /^Открыть 828К\./ }));
    const dialog = await screen.findByRole("dialog", { name: /Карточка/ });
    fireEvent.click(within(dialog).getByRole("button", { name: "Редактировать: Документы" }));
    fireEvent.change(within(dialog).getByRole("textbox", { name: "№ УПД" }), { target: { value: "У-9" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть окно" }));
    fireEvent.click(await screen.findByRole("button", { name: "Вернуться к правкам" }));
    expect(screen.getByRole("dialog", { name: /Карточка/ })).toBeInTheDocument();
    fireEvent.click(within(screen.getByRole("dialog", { name: /Карточка/ })).getByRole("button", { name: "Закрыть окно" }));
    fireEvent.click(await screen.findByRole("button", { name: "Уйти без сохранения" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: /Карточка/ })).toBeNull());
  });

  it("главная кнопка «Внести УПД…» открывает окно сразу в правке поля УПД", async () => {
    shipments = SHIPMENTS();
    shipments = [shipment({ missing_data: [], missing_ship: ["тип УПД"] })];
    await load(manager);
    fireEvent.click(within(cardsIn("Упаковано")[0]).getByRole("button", { name: "Внести УПД…" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("combobox", { name: "УПД" })).toBeInTheDocument();
  });

  it("?shipment=<id> открывает окно этой отправки, ?tab= подсвечивает колонку", async () => {
    shipments = SHIPMENTS();
    window.history.replaceState({}, "", "/?shipment=s2&tab=ship");
    await load(warehouse);
    expect(await screen.findByRole("dialog", { name: /Карточка 711К\.3 · КБ1 · PL711К\.3-1/ })).toBeInTheDocument();
    expect(column("На отгрузку").className).toContain("is-picked");
  });

  it("«Мои действия» оставляет карточки с кнопкой; «Отгрузить все готовые» — при двух готовых", async () => {
    shipments = [...SHIPMENTS(), shipment({ id: "s5", pl_number: "PL800К.1-1", ready_to_ship: true, missing_data: [], missing_ship: [], lines: [line({ id: "l5", project: "800К.1" })] })];
    await load(warehouse);
    expect(within(column("На отгрузку")).getByRole("button", { name: "Отгрузить все готовые · 2" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Мои действия" }));
    expect(cardsIn("Отгружено")).toHaveLength(0);
    expect(cardsIn("На отгрузку")).toHaveLength(2);
  });

  it("можно принять часть КБ: 4 КБ в карточке, отмечена только КБ3 — в окно приёмки идёт одна строка, у несданных поле пустое", async () => {
    const kb = (item_index: string, over: Record<string, unknown> = {}) => row({ project: "800К.1", customer: "Четыре КБ", item_index, name: `Узел ${item_index}`, needed: "10", launched: "10", delivered: "0", accepted: "0", remaining: "10", tasks: [], ...over });
    intakeRows = [kb("КБ1"), kb("КБ2"), kb("КБ3", { delivered: "4" }), kb("КБ4")];
    await load(warehouse);
    // Кнопка карточки принимает то, что сдал цех, — одну КБ3, а не всё подряд.
    fireEvent.click(within(cardsIn("Производство")[0]).getByRole("button", { name: "Принять КБ3…" }));
    let intake = screen.getAllByRole("dialog").at(-1)!;
    expect(intake.textContent).toContain("КБ3");
    expect(intake.textContent).not.toMatch(/КБ1|КБ2|КБ4/);
    fireEvent.click(within(intake).getByRole("button", { name: "Закрыть окно" }));
    // Окно карточки: флажки у КБ, «Принять выбранные» — только отмеченные; несданная КБ без подставленного остатка.
    fireEvent.click(within(cardsIn("Производство")[0]).getByRole("button", { name: /^Открыть 800К\.1/ }));
    const card = await screen.findByRole("dialog", { name: /Карточка 800К\.1/ });
    expect(within(card).getByRole("checkbox", { name: "Отметить КБ3" })).toBeChecked();
    expect(within(card).getByRole("checkbox", { name: "Отметить КБ1" })).not.toBeChecked();
    fireEvent.click(within(card).getByRole("checkbox", { name: "Отметить КБ1" }));
    fireEvent.click(within(card).getByRole("button", { name: "Принять выбранные · 2 КБ" }));
    intake = screen.getAllByRole("dialog").at(-1)!;
    expect(intake.textContent).toMatch(/КБ1[\s\S]*КБ3/);
    expect(intake.textContent).not.toMatch(/КБ2|КБ4/);
    const quantities = [...intake.querySelectorAll("input")].filter((input) => input.type === "number" || input.inputMode === "decimal" || input.className.includes("ship-qty"));
    expect(quantities.map((input) => input.value)).toEqual(["", "4"]);
    fireEvent.click(within(intake).getByRole("button", { name: "Закрыть окно" }));
    fireEvent.click(within(card).getByRole("checkbox", { name: "Отметить КБ1" }));
    fireEvent.click(within(card).getByRole("checkbox", { name: "Отметить КБ3" }));
    expect(within(card).queryByRole("button", { name: /Принять выбранные/ })).toBeNull();
  });

  it("«Сформировать DN» показывается, когда у отправки есть PL без DN (слова сервера)", async () => {
    shipments = [shipment({ dn_number: "", missing_ship: ["DN не сформирован", "тип УПД"], missing_data: [] })];
    await load(warehouse);
    expect(cardsIn("Упаковано")[0].querySelector(".todo")).toBeNull();
    fireEvent.click(within(cardsIn("Упаковано")[0]).getByRole("button", { name: "Сформировать DN" }));
    await waitFor(() => expect(writes()).toEqual([expect.objectContaining({ url: "/api/shipping/shipments/s1/issue-document", body: expect.objectContaining({ document: "dn" }) })]));
  });

  it("«Новая» без набранного ведёт в окно упаковки; «Собрана» готовая к отгрузке — в «На отгрузку»", async () => {
    shipments = [shipment({ id: "n1", status: "Новая", pl_number: "", dn_number: "", lines: [line({ picked: "0" })] }),
      shipment({ id: "n2", status: "Собрана", ready_to_ship: true, missing_ship: [], missing_data: [], lines: [line({ id: "l9", project: "777К.1" })] })];
    intakeRows = [];
    await load(warehouse);
    const empty = cardsIn("Принято")[0];
    expect(empty.querySelector('.todo[data-role="warehouse"] .miss')!.textContent).toBe("набрать позиции");
    expect(within(empty).queryByRole("button", { name: "Сформировать PL" })).toBeNull();
    expect(within(empty).getByRole("button", { name: "Открыть упаковку…" })).toBeInTheDocument();
    expect(within(cardsIn("На отгрузку")[0]).getByRole("button", { name: "Отгрузить" })).toBeEnabled();
  });

  it("«Отгружено» без № УПД: блокер по правилам закрытия и кнопка ведёт к полю", async () => {
    shipments = [shipment({ status: "Отгружена", shipped_at: "2026-11-05", upd_type: "БЕЗ УПД", missing_data: ["адрес доставки"], missing_ship: ["адрес доставки"], dn_number: "" })];
    intakeRows = [];
    await load(both);
    const sent = cardsIn("Отгружено")[0];
    expect([...sent.querySelectorAll('.todo[data-role="manager"] .miss')].map((chip) => chip.textContent)).toEqual(["№ УПД", "файл УПД"]);
    expect(sent).not.toHaveClass("is-closed");
    fireEvent.click(within(sent).getByRole("button", { name: "Внести УПД…" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("combobox", { name: "УПД" })).toBeInTheDocument();
  });

  it("шаг DN не говорит «после PL», когда PL уже есть; «Заполнить данные…» ведёт к первому пустому полю", async () => {
    shipments = [shipment({ dn_number: "", missing_ship: ["DN не сформирован", "адрес доставки"], missing_data: ["адрес доставки"] })];
    await load(warehouse);
    fireEvent.click(within(cardsIn("Упаковано")[0]).getByRole("button", { name: "Сформировать DN" }));
    cleanup(); stub(); setRightsPrincipal(null);
    shipments = [shipment({ missing_ship: ["адрес доставки"], missing_data: ["адрес доставки"] })];
    await load(manager);
    fireEvent.click(within(cardsIn("Упаковано")[0]).getByRole("button", { name: "Внести данные…" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("textbox", { name: "Адрес доставки" })).toBeInTheDocument();
    expect(within(dialog).queryByText("после PL")).toBeNull();
  });

  it("старые ссылки окна журнала открывают вид «Журнал»: ?tab=journal&shipment= — одну отправку с выходом ко всем", async () => {
    shipments = SHIPMENTS();
    window.history.replaceState({}, "", "/?section=intake&tab=journal&shipment=s2");
    render(<ProductionIntakePage principal={warehouse} />);
    const journal = within(await screen.findByRole("region", { name: "Журнал отгрузок" }));
    expect(screen.getByRole("tab", { name: "Журнал" })).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(journal.getByText("КБ1")).toBeInTheDocument();
    expect(journal.queryByText("КБ3")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Показать все отправки" }));
    expect((await screen.findAllByText(/КБ3/)).length).toBeGreaterThan(0);
    expect(window.location.search).toBe("?section=intake&view=journal");
  });

  it("меню «⋯»: фокус внутрь, стрелки, Esc возвращает фокус на кнопку; данные проекта открываются и у наблюдателя", async () => {
    await load(viewer);
    const card = cardsIn("Принято")[0] ?? cardsIn("Производство")[0];
    const button = within(card).getByRole("button", { name: /^Ещё действия/ });
    button.focus();
    fireEvent.click(button);
    const items = within(card).getAllByRole("menuitem");
    expect(items[0]).toHaveFocus();
    expect(items[0].textContent).toBe("Данные доставки проекта…");
    fireEvent.keyDown(items[0], { key: "ArrowDown" });
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(within(card).queryByRole("menu")).toBeNull();
    expect(button).toHaveFocus();
  });

  it("INT-12/INT-10: у отгруженной нет «Действия…» — редкие действия в «⋯» окна; «Уже отгружена…» стало «Отметить отгруженной без данных…»", async () => {
    const admin = { ...base, roles: ["admin"], access_level: "admin", permissions: { shipping: "edit" as const, shipping_goods: "edit" as const } };
    shipments = SHIPMENTS();
    await load(admin as Principal);
    const shipped = cardsIn("Отгружено").find((item) => item.textContent!.includes("533К.11"))!;
    const shippedMenu = within(shipped).queryByRole("button", { name: /^Ещё действия/ });
    if (shippedMenu) { fireEvent.click(shippedMenu); expect(within(shipped).queryByRole("menuitem", { name: "Действия…" })).toBeNull(); }
    const packed = cardsIn("Упаковано").find((item) => item.textContent!.includes("828К."))!;
    fireEvent.click(within(packed).getByRole("button", { name: /^Ещё действия/ }));
    expect(within(packed).queryByRole("menuitem", { name: "Уже отгружена…" })).toBeNull();
    fireEvent.click(within(packed).getByRole("menuitem", { name: "Отметить отгруженной без данных…" }));
    expect(await screen.findByRole("heading", { name: /^Отметить отгруженной без данных · / })).toBeInTheDocument();
    cleanup(); stub(); shipments = SHIPMENTS();
    await load(admin as Principal);
    fireEvent.click(cardsIn("Отгружено").find((item) => item.textContent!.includes("533К.11"))!);
    const win = await screen.findByRole("dialog", { name: /^Карточка / });
    fireEvent.click(within(win).getByRole("button", { name: /^Ещё действия/ }));
    expect(within(win).getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Печать PL", "Печать DN", "Печать этикеток коробов…", "Откатить отгрузку…"]);
  });

  it("недобор 994, пришло ещё 10 штук: «Набрать 10 шт» в окне — тот же /pick, «Набрано» растёт до 15, недобор 984", async () => {
    const before = shipment({ status: "Собрана", pl_number: "", dn_number: "", missing_ship: [], missing_data: [],
      lines: [line({ project: "591К.3", item_index: "КБ1", name: "Жгут", requested: "999", picked: "5", shortage: "994" })] });
    shipments = [before];
    // На складе по КБ1: принято 15, в отправки взято 5 — свободно 10.
    intakeRows = [row({ accepted: "15", packed: "5", pack_permission_remaining: "0" })];
    stub();
    const base = (globalThis.fetch as unknown as { getMockImplementation: () => (input: RequestInfo | URL, init?: RequestInit) => Promise<Response> }).getMockImplementation();
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).endsWith("/pick")) {
        calls.push({ url: String(input), method: "POST", body: JSON.parse(String(init?.body)) });
        shipments = [{ ...before, version: 4, lines: [line({ project: "591К.3", item_index: "КБ1", name: "Жгут", requested: "999", picked: "15", shortage: "984" })] }];
        intakeRows = [row({ accepted: "15", packed: "15", pack_permission_remaining: "0" })];
        return json({ shipment: shipments[0] });
      }
      return base(input, init);
    }));
    window.history.replaceState({}, "", "/?shipment=s1");
    await load(warehouse);
    const win = await screen.findByRole("dialog", { name: /^Карточка / });
    expect(within(win).getByRole("button", { name: /Позиции \(1\)/ })).toHaveTextContent("недобор 994 шт");
    fireEvent.click(within(win).getByRole("button", { name: "Набрать до 10\u00a0шт" }));
    await waitFor(() => expect(writes()).toEqual([{ url: "/api/shipping/shipments/s1/pick", method: "POST", body: { version: 3 } }]));
    const after = await screen.findByRole("dialog", { name: /^Карточка / });
    await waitFor(() => expect(within(after).getByRole("button", { name: /Позиции \(1\)/ })).toHaveTextContent("недобор 984 шт"));
    const kb = within(after).getByRole("cell", { name: "КБ1" }).closest("tr")!;
    expect(within(kb).getByText("15 шт")).toBeInTheDocument();
    expect(within(kb).getByText("984 шт")).toHaveClass("tone-warn");
    expect(within(after).getByRole("status")).toHaveTextContent("Набрано 10 шт из 10 шт");
    expect(within(after).queryByRole("button", { name: /^Набрать до/ })).toBeNull();
  });

  it("ни прогноза, ни срока: ни на карточках «Производства», ни в окне карточки", async () => {
    forecast = { "591К.3": { ready: "2026-11-20", status: "не успевает", slack_days: -8 } };
    await load();
    const card = cardsIn("Производство").find((item) => item.textContent!.includes("591К.3"))!;
    expect(card.textContent).not.toMatch(/прогноз|срок/);
    fireEvent.click(within(card).getByRole("button", { name: /^Открыть 591К\.3/ }));
    const dialog = await screen.findByRole("dialog", { name: /Карточка 591К\.3/ });
    expect(dialog.textContent).not.toMatch(/прогноз|срок/);
    expect(dialog.querySelector(".board-window-blocker, .board-window-sub")).toBeNull();
    expect(screen.queryByRole("button", { name: "Срок горит" })).toBeNull();
  });

  it("кладовщик разрешает упаковку: «Разрешить упаковку…» в «Принято» открывает окно с правкой", async () => {
    await load(warehouse);
    const noPermit = cardsIn("Принято").find((card) => card.textContent!.includes("710К.2"))!;
    // Склад ждёт менеджера, но разрешить может и сам — через «⋯» (владелец 27.11).
    expect(within(noPermit).queryByRole("button", { name: "Разрешить упаковку…" })).toBeNull();
    fireEvent.click(within(noPermit).getByRole("button", { name: /^Ещё действия/ }));
    fireEvent.click(within(noPermit).getByRole("menuitem", { name: "Разрешить упаковку…" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Разрешения упаковки 710К.2" }));
    expect(await dialog.findByLabelText("Разрешить ещё КБ2")).toBeEnabled();
  });

  it("разрешения, открытые с карточки, отмечают только КБ карточки: в запрос уходит одна она", async () => {
    const base = vi.mocked(fetch).getMockImplementation()!;
    const permission = (item_index: string, version = 0) => ({ item_index, name: "Кабель", unit: "шт", quantity: "0", consumed: "0", remaining: "0", physical_remaining: "10", version });
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      if (!String(input).startsWith("/api/shipping/project-pack-permissions")) return base(input, init);
      if (init?.method === "POST") calls.push({ url: String(input), method: "POST", body: JSON.parse(String(init.body)) });
      return json({ permissions: [permission("КБ1"), permission("КБ2"), permission("КБ3", 2)] });
    });
    await load(manager);
    const noPermit = cardsIn("Принято").find((card) => card.textContent!.includes("710К.2"))!;
    fireEvent.click(within(noPermit).getByRole("button", { name: "Разрешить упаковку…" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Разрешения упаковки 710К.2" }));
    fireEvent.click(await dialog.findByRole("button", { name: "Разрешить 10 шт · КБ2" }));
    await waitFor(() => expect(writes()).toHaveLength(1));
    expect(writes()[0].body).toMatchObject({ project: "710К.2", lines: [{ item_index: "КБ2", quantity: "10", version: 0 }] });
    expect((writes()[0].body as { lines: unknown[] }).lines).toHaveLength(1);
  });

  it("«⋯ Данные доставки проекта…» есть на карточках «Производства» и «Принято» и открывает карточку проекта", async () => {
    await load(warehouse);
    for (const name of ["Производство", "Принято"]) {
      const card = cardsIn(name)[0];
      fireEvent.click(within(card).getByRole("button", { name: /^Ещё действия/ }));
      expect(within(card).getByRole("menuitem", { name: "Данные доставки проекта…" })).toBeInTheDocument();
      fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    }
  });

  it("ГРН — кнопка печати: клик шлёт этикетку и показывает тост «Ещё раз»; без права склада ГРН — просто текст", async () => {
    await load(warehouse);
    const grn = within(cardsIn("Принято")[0]).getByRole("button", { name: "Печать этикетки ГП.26.0000001" });
    fireEvent.click(grn);
    await waitFor(() => expect(writes()).toEqual([expect.objectContaining({ url: `/api/shipping/intake/${encodeURIComponent("ГП.26.0000001")}/label`, method: "POST" })]));
    const toast = await screen.findByText(/отправлена на принтер/);
    expect(toast.closest(".intake-toast")!.textContent).toContain("ГП.26.0000001");
    expect(screen.queryByText("Печать")).toBeNull();
    fireEvent.click(within(toast.closest(".intake-toast") as HTMLElement).getByRole("button", { name: "Ещё раз" }));
    await waitFor(() => expect(writes()).toHaveLength(2));
    // Карточка не открылась от клика по ГРН.
    expect(screen.queryByRole("dialog", { name: /Карточка/ })).toBeNull();
    cleanup();
    await load(manager);
    expect(within(cardsIn("Принято")[0]).queryByRole("button", { name: /Печать этикетки/ })).toBeNull();
    expect(cardsIn("Принято")[0].textContent).toContain("ГП.26.0000001");
  });

  it("окно карточки: ГРН печатает, а откат акта — отдельная ссылка «Откатить…» у руководителя", async () => {
    intakeRows = [row({ accepted: "6", delivered: "6", remaining: "0", pack_permission_remaining: "6", grn: null,
      acts: [{ grn: "FRX.26.000014", quantity: "6", received_at: "2026-11-05T09:00:00", location: "A1", grn_contract_version: 1, quality_state: "RELEASED" }] })];
    const admin = { ...both, roles: ["admin"], access_level: "admin" };
    await load(admin as Principal);
    fireEvent.click(within(cardsIn("Принято")[0]).getByRole("button", { name: /^Открыть 591К\.3/ }));
    const dialog = within(await screen.findByRole("dialog", { name: /Карточка 591К\.3/ }));
    expect(dialog.queryByRole("button", { name: "Печать" })).toBeNull();
    fireEvent.click(dialog.getByRole("button", { name: "Печать этикетки FRX.26.000014" }));
    await waitFor(() => expect(writes()).toEqual([expect.objectContaining({ url: "/api/shipping/intake/FRX.26.000014/label" })]));
    fireEvent.click(dialog.getByRole("button", { name: "Откатить акт приёмки FRX.26.000014" }));
    expect(await screen.findByRole("dialog", { name: "Акт приёмки FRX.26.000014" })).toBeInTheDocument();
  });

  it("«Журнал → По позициям» (бывшие «Все позиции (Excel)»): одна таблица КБ и отправок без «ОТГ», фильтр «Только с пробелами»", async () => {
    shipments = SHIPMENTS();
    await load(manager);
    expect(screen.queryByRole("link", { name: /Данные отправок/ })).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "Журнал" }));
    fireEvent.click(screen.getByRole("tab", { name: "По позициям" }));
    expect(window.location.search).toContain("view=positions");
    expect(screen.getByRole("tab", { name: "Журнал" })).toHaveAttribute("aria-selected", "true");
    const dialog = within(await screen.findByRole("region", { name: "Все позиции" }));
    const rowOf = (project: string, kb: string) => dialog.getAllByRole("row").find((row) => [project, kb].every((text) => [...row.querySelectorAll("td")].some((cell) => cell.textContent === text)));
    expect(await dialog.findByText("PL828К.-1")).toBeInTheDocument();
    expect([rowOf("828К.", "КБ3"), rowOf("591К.3", "КБ1")]).not.toContain(undefined);
    expect(dialog.getAllByRole("table")).toHaveLength(1);
    expect(dialog.getByText("PL711К.3-1")).toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/ОТГ-\d/);
    expect(dialog.getByRole("button", { name: /Excel/ })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Только с пробелами" }));
    expect(rowOf("711К.3", "КБ1")).toBeUndefined();
    expect(rowOf("828К.", "КБ3")).toBeDefined();
  });

  it("вид «Отправки» (бывшая вкладка «Данные отправок») пишется в адрес и открывается снова после F5 (SHELL-21)", async () => {
    window.history.replaceState({}, "", "/?section=intake");
    shipments = SHIPMENTS();
    await load(manager);
    fireEvent.click(screen.getByRole("tab", { name: "Отправки" }));
    expect(window.location.search).toBe("?section=intake&view=data");
    cleanup();
    render(<ProductionIntakePage principal={manager} />);
    expect(await screen.findByRole("tab", { name: "Отправки" })).toHaveAttribute("aria-selected", "true");
    fireEvent.click(screen.getByRole("tab", { name: "Доска" }));
    expect(window.location.search).toBe("?section=intake");
    window.history.replaceState({}, "", "/");
  });

  it("?filter=gaps (старая ссылка «Данные отправок») включает чип «Только с пробелами»", async () => {
    window.history.replaceState({}, "", "/?section=intake&filter=gaps");
    shipments = SHIPMENTS();
    await load(manager);
    expect(screen.getByRole("button", { name: "Только с пробелами" })).toHaveAttribute("aria-pressed", "true");
    expect(cardsIn("Упаковано")).toHaveLength(1);
    expect(cardsIn("На отгрузку")).toHaveLength(0);
  });
});

describe("шапка: виды слева, создание и ⚙ справа", () => {
  const both1 = { ...base, permissions: { shipping: "edit" as const, shipping_goods: "edit" as const, warehouse: "edit" as const } };
  const tab = (name: string) => screen.getByRole("tab", { name });

  it("три вида; справа только «+ Заявка», «+ Приход» и ⚙; таблиц за кнопками нет", async () => {
    await load(both1);
    expect(within(screen.getByRole("tablist", { name: "Вид" })).getAllByRole("tab").map((item) => item.textContent)).toEqual(["Доска", "Отправки", "Журнал"]);
    const actions = document.querySelector(".page-actions") as HTMLElement;
    expect(within(actions).getAllByRole("button").map((item) => item.getAttribute("aria-label") ?? item.textContent)).toEqual(["Заявка на отгрузку", "Приход ГП на склад", "Настройка печати"]);
    expect(within(actions).getAllByRole("button").map((item) => item.textContent)).toEqual(["+ Заявка", "+ Приход", "⚙"]);
    expect(within(actions).getAllByRole("button").map((item) => item.title)).toEqual(["Заявка на отгрузку", "Приход ГП на склад", "Настройка печати"]);
    fireEvent.click(within(actions).getByRole("button", { name: "Заявка на отгрузку" }));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });

  it("«Заказчики» — ссылка на раздел справочников", async () => {
    await load(manager);
    const link = screen.getByRole("link", { name: "Заказчики" });
    expect(link).toHaveAttribute("href", "?section=customers");
    fireEvent.click(link);
    expect(window.location.search).toBe("?section=customers");
  });

  it("вид помнится за сотрудником: меню открывает последний, у другого — доска; «Журнал» помнит «По позициям»", async () => {
    window.history.replaceState({}, "", "/?section=intake");
    await load(both1);
    fireEvent.click(tab("Журнал"));
    fireEvent.click(tab("По позициям"));
    fireEvent.click(tab("Доска"));
    fireEvent.click(tab("Журнал"));
    expect(tab("По позициям")).toHaveAttribute("aria-selected", "true");
    cleanup(); window.history.replaceState({}, "", "/?section=intake");
    const { unmount } = render(<ProductionIntakePage principal={both1} />);
    expect(await screen.findByRole("region", { name: "Все позиции" })).toBeInTheDocument();
    expect(window.location.search).toBe("?section=intake&view=positions");
    unmount(); window.history.replaceState({}, "", "/?section=intake");
    await load({ ...both1, user: { ...both1.user, id: "u2" } });
    expect(tab("Доска")).toHaveAttribute("aria-selected", "true");
  });

  it("ссылка на проект, отправку или колонку открывает доску, что бы ни помнилось; испорченная память — тоже доску", async () => {
    window.localStorage.setItem("erp-intake-view:u1", JSON.stringify({ view: "positions", journal: "positions" }));
    for (const query of ["q=591К.3", "tab=accepted", "filter=gaps"]) {
      window.history.replaceState({}, "", `/?section=intake&${query}`);
      await load(both1);
      expect(tab("Доска")).toHaveAttribute("aria-selected", "true");
      cleanup();
    }
    window.history.replaceState({}, "", "/?section=intake");
    for (const broken of ["{", "null", '{"view":"grid"}']) {
      window.localStorage.setItem("erp-intake-view:u1", broken);
      await load(both1);
      cleanup();
    }
  });

  it("поиск на доске ждёт возвращения из «Журнала»", async () => {
    await load(both1);
    fireEvent.change(screen.getByRole("searchbox", { name: "Поиск по доске" }), { target: { value: "710К.2" } });
    fireEvent.click(tab("Журнал"));
    fireEvent.click(tab("Доска"));
    expect(screen.getByRole("searchbox", { name: "Поиск по доске" })).toHaveValue("710К.2");
  });
});

describe("«+ Приход»: приход ГП на склад", () => {
  it("кнопка есть у склада и заменяет «+ Позиция ГП»; у менеджера без права склада её нет", async () => {
    await load(warehouse);
    expect(screen.getByRole("button", { name: "Приход ГП на склад" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "+ Позиция ГП" })).toBeNull();
    cleanup();
    await load(manager);
    expect(screen.queryByRole("button", { name: "Приход ГП на склад" })).toBeNull();
    expect(screen.queryByRole("button", { name: "+ Позиция ГП" })).toBeNull();
  });

  it("кнопка открывает окно прихода", async () => {
    await load(warehouse);
    fireEvent.click(screen.getByRole("button", { name: "Приход ГП на склад" }));
    expect(await screen.findByRole("dialog", { name: "Приход готовой продукции" })).toBeInTheDocument();
  });
});

/* Обход 26.12.2026: одна отправка — одна карточка с любого вида, итог действия — в том же окне, ссылка не ломает доску. */
describe("карточка отправки с любого вида и итог действия", () => {
  type Reply = (url: string, init?: RequestInit) => Response | Promise<Response> | undefined;
  const answer = (reply: Reply) => {
    const plain = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const own = reply(String(input), init);
      if (own && init?.method && init.method !== "GET") calls.push({ url: String(input), method: init.method, body: init.body ? JSON.parse(String(init.body)) : undefined });
      const response = await (own ?? plain(input, init));
      // Как на сервере: отпустил — следующая доска показывает отправку уехавшей.
      const id = init?.method === "POST" && response.ok ? String(input).match(/\/shipments\/([^/]+)\/ship$/)?.[1] : undefined;
      if (id) shipments = (shipments as Array<{ id: string }>).map((item) => item.id === id ? { ...item, status: "Отгружена", shipped_at: "2026-11-09" } : item);
      return response;
    });
  };
  const at = (query: string) => window.history.replaceState({}, "", `/?section=intake${query}`);
  const cardDialog = () => screen.findByRole("dialog", { name: /^Карточка / });
  const ready = (over: Record<string, unknown> = {}) => shipment({ id: "s2", pl_number: "PL711К.3-1", ready_to_ship: true, missing_data: [], missing_ship: [], lines: [line({ id: "l2", project: "711К.3", item_index: "КБ1" })], ...over });
  const old = (over: Record<string, unknown> = {}) => shipment({ id: "old", pl_number: "", dn_number: "", status: "Отгружена", shipped_at: "2026-08-01", upd_type: "БУМАГА", upd_number: "17", missing_data: [], missing_ship: [], lines: [line({ id: "lo", project: "533К.14" })], ...over });

  it("INT-15: ссылка на неизвестную отправку — сообщение и рабочая доска; два перечитывания подряд слов не стирают и её больше не ищут", async () => {
    shipments = SHIPMENTS();
    at("&shipment=00000000-0000-0000-0000-000000000000&focus=Телефон");
    answer((url) => url.includes("shipments?shipment=") ? json({ detail: "Отгрузка не найдена" }, 404) : undefined);
    await load(both);
    expect(screen.getByRole("alert")).toHaveTextContent("Отправка из ссылки не найдена");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(cardsIn("Упаковано")).toHaveLength(1);
    expect(window.location.search).toBe("?section=intake");
    for (let turn = 0; turn < 2; turn += 1) {
      fireEvent.click(within(cardsIn("Принято").find((card) => card.textContent!.includes("690К.1"))!).getByRole("button", { name: "Сформировать PL" }));
      await screen.findByText(/PL сформирован: 690К\.1/);
      await waitFor(() => expect(calls.filter((call) => call.url === "/api/shipping/intake")).toHaveLength(turn + 2));
      expect(screen.getByRole("alert")).toHaveTextContent("Отправка из ссылки не найдена");
      expect(cardsIn("Упаковано")).toHaveLength(1);
    }
    expect(vi.mocked(fetch).mock.calls.filter(([input]) => String(input).includes("shipments?shipment="))).toHaveLength(1);
    fireEvent.click(screen.getByRole("tab", { name: "Отправки" }));
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("INT-15: сервер об одной отправке не ответил — доска всё равно открыта, а ссылка цела", async () => {
    shipments = SHIPMENTS();
    at("&shipment=s99");
    answer((url) => url.includes("shipments?shipment=") ? json({ detail: "База занята" }, 503) : undefined);
    await load(warehouse);
    expect(screen.getByRole("alert")).toHaveTextContent("База занята");
    expect(cardsIn("Упаковано")).toHaveLength(1);
    expect(window.location.search).toContain("shipment=s99");
  });

  it("INT-15: закрытая карточка убирает отправку из адреса — F5 её не открывает", async () => {
    shipments = SHIPMENTS();
    at("&shipment=s2&focus=Телефон");
    await load(manager);
    fireEvent.click(within(await cardDialog()).getByRole("button", { name: "Закрыть окно" }));
    await screen.findByRole("button", { name: "Уйти без сохранения" }).then((button) => fireEvent.click(button), () => undefined);
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(window.location.search).toBe("?section=intake");
    cleanup();
    await load(manager);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("INT-12: старая отправка без PL — та же карточка по ссылке, из «Отправок», «По отправкам» и «По позициям»", async () => {
    shipments = [old()];
    intakeRows = [];
    const check = async () => {
      const dialog = await cardDialog();
      expect(dialog).toHaveAccessibleName(/^Карточка 533К\.14 · КБ3 · от 05\.11 /);
      expect(within(dialog).getByText("Отгружено", { selector: ".status-chip" })).toBeInTheDocument();
      expect(within(dialog).getByText("Не закрыта: нет файла УПД")).toBeInTheDocument();
      expect(screen.getAllByRole("dialog")).toHaveLength(1);
      fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть окно" }));
      await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    };
    at("&shipment=old");
    await load(both);
    await check();
    fireEvent.click(screen.getByRole("tab", { name: "Отправки" }));
    fireEvent.click(screen.getByRole("button", { name: /^Все · 1$/ }));
    fireEvent.click(screen.getByRole("button", { name: /^Открыть 533К\.14/ }));
    await check();
    fireEvent.click(screen.getByRole("tab", { name: "Журнал" }));
    fireEvent.click(screen.getByRole("button", { name: /^Открыть 533К\.14/ }));
    await check();
    fireEvent.click(screen.getByRole("tab", { name: "По позициям" }));
    fireEvent.click(screen.getAllByRole("row").find((row) => row.textContent!.includes("533К.14"))!);
    await check();
  });

  it("INT-12: отменённая отправка по ссылке — карточка только для чтения", async () => {
    at("&shipment=gone");
    answer((url) => url.includes("shipments?shipment=") ? json({ shipments: [shipment({ id: "gone", status: "Отменена" })] }) : undefined);
    await load(both);
    const dialog = within(await cardDialog());
    expect(dialog.getByText("Отменена", { selector: ".status-chip" })).toBeInTheDocument();
    expect(dialog.queryByRole("button", { name: /^(Редактировать|внести|Внести|Отгрузить|Сформировать)/ })).toBeNull();
  });

  it("отгрузку откатили на другом ПК: доска перечитала — «Отгружено» к новому отказу не возвращается", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const ready = { missing_data: [], missing_ship: [], ready_to_ship: true };
    const mine = (over = {}) => shipment({ ...ready, ...over });
    const other = (over = {}) => shipment({ id: "s7", pl_number: "PL591К.3-2", lines: [line({ id: "l7", project: "591К.3", item_index: "КБ1" })], ...ready, ...over });
    shipments = [mine(), other()];
    let refused = false;
    answer((url, init) => {
      if (init?.method !== "POST" || !url.endsWith("/ship")) return undefined;
      const first = url.endsWith("/s1/ship");
      if (first && refused) return json({ detail: "Отгрузка изменилась после загрузки формы" }, 409);
      // Пока отгружали вторую, первую откатили на другом ПК.
      shipments = first ? [mine({ status: "Отгружена", version: 4, shipped_at: "2026-11-09" }), other()] : [mine({ version: 5 }), other({ status: "Отгружена", version: 4, shipped_at: "2026-11-09" })];
      return json({ shipment: shipments[first ? 0 : 1], closed: false });
    });
    await load(both);
    const cardOf = (pl: string) => cardsIn("На отгрузку").find((card) => card.textContent!.includes(pl));
    const ship = async (pl: string) => { await waitFor(() => expect(cardOf(pl)).toBeDefined()); fireEvent.click(within(cardOf(pl)!).getByRole("button", { name: "Отгрузить" })); };
    const shipped = (project: RegExp) => screen.queryAllByText((text, node) => node!.classList.contains("success-banner") && project.test(text));
    await ship("PL828К.-1");
    await waitFor(() => expect(shipped(/828К\./)).toHaveLength(1));
    await ship("PL591К.3-2");
    await waitFor(() => expect(shipped(/591К\.3/)).toHaveLength(1));
    refused = true;
    await ship("PL828К.-1");
    expect(await screen.findByRole("alert")).toHaveTextContent("Отгрузка изменилась после загрузки формы");
    expect(shipped(/828К\./)).toHaveLength(0);
  });

  it("INT-06: 409 на «Отгрузить» — отказ в окне, где нажали; на странице под ним его нет", async () => {
    shipments = [ready()];
    intakeRows = [];
    vi.spyOn(window, "confirm").mockReturnValue(true);
    answer((url) => url.endsWith("/s2/ship") ? json({ detail: "Отгрузка изменилась после загрузки формы" }, 409) : undefined);
    at("&shipment=s2");
    await load(warehouse);
    fireEvent.click(within(await cardDialog()).getByRole("button", { name: /^Отгрузить/ }));
    await waitFor(() => expect(screen.getAllByText(/Отгрузка изменилась после загрузки формы/)).toHaveLength(1));
    const dialog = await cardDialog();
    expect(within(dialog).getByRole("alert")).toHaveTextContent("Отгрузить: Отгрузка изменилась после загрузки формы");
    // Карточку закрыли — отказ стоит на странице и назван, пока его не закроют: сам он не исчезает.
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть окно" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Отгрузить · 711К.3 · КБ1 · PL711К.3-1: Отгрузка изменилась");
    fireEvent.click(screen.getByRole("button", { name: /^Закрыть сообщение: Отгрузить/ }));
    fireEvent.click(within(cardsIn("На отгрузку")[0]).getByRole("button", { name: /^Открыть 711К\.3/ }));
    expect(within(await cardDialog()).queryByRole("alert")).toBeNull();
  });

  it("INT-06: «Отгрузить» удалось — окно говорит какую; ответ пришёл после закрытия — слова на странице, вторая отправка не тронута", async () => {
    shipments = [ready(), ready({ id: "s6", pl_number: "PL800К.1-1", lines: [line({ id: "l6", project: "800К.1" })] })];
    intakeRows = [];
    vi.spyOn(window, "confirm").mockReturnValue(true);
    let finish: (value: Response) => void = () => undefined;
    answer((url) => url.endsWith("/ship") ? new Promise((resolve) => { finish = resolve; }) : undefined);
    at("&shipment=s2");
    await load(warehouse);
    fireEvent.click(within(await cardDialog()).getByRole("button", { name: /^Отгрузить/ }));
    fireEvent.click(within(await cardDialog()).getByRole("button", { name: "Закрыть окно" }));
    finish(json({ shipment: ready({ status: "Отгружена" }) }));
    expect(await screen.findByText("Отгружена 1 отправка: 711К.3 · КБ1 · PL711К.3-1")).toHaveClass("success-banner");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(writes().map((call) => call.url)).toEqual(["/api/shipping/shipments/s2/ship"]);
  });

  it("две готовые, одну сервер не отпустил: уехавшая и отказ названы оба", async () => {
    shipments = [ready(), ready({ id: "s6", pl_number: "PL800К.1-1", lines: [line({ id: "l6", project: "800К.1" })] })];
    intakeRows = [];
    vi.spyOn(window, "confirm").mockReturnValue(true);
    answer((url) => url.endsWith("/s6/ship") ? json({ detail: "Нет трека" }, 422) : undefined);
    await load(warehouse);
    fireEvent.click(screen.getByRole("button", { name: "Отгрузить все готовые · 2" }));
    expect(await screen.findByText("Отгружена 1 отправка: 711К.3 · КБ1 · PL711К.3-1")).toHaveClass("success-banner");
    expect(await screen.findByRole("alert")).toHaveTextContent("Отгрузить · 800К.1 · КБ3 · PL800К.1-1: Нет трека");
  });

  it("INT-07: созданная заявка названа на странице с этапом и вопросом сервера; «Открыть» ведёт в её карточку", async () => {
    const question = "«терминал ТК, самовывоз с терминала» — это адрес доставки? Если груз забирает сам заказчик, выберите условие «Самовывоз»";
    const fresh = shipment({ id: "new", pl_number: "PL591К.3-9", lines: [line({ id: "ln", project: "591К.3", item_index: "КБ1", picked: "5" })] });
    const good = { id: "g1", version: 1, project: "591К.3", item_index: "КБ1", customer: "Заказчик", article: "", name: "Жгут", ordered: "40", unit: "шт", accepted: "6", shipped: "0", remaining: "6", sent: "0", before_erp: "0", received_at: null, grn: null, note: "" };
    answer((url, init) => {
      if (url.endsWith("/shipments") && init?.method === "POST") { shipments = [fresh]; return json({ shipment: fresh, warnings: [question] }); }
      return url.endsWith("/api/shipping/goods") ? json({ goods: [good] }) : undefined;
    });
    await load(manager);
    fireEvent.click(screen.getByRole("button", { name: "Заявка на отгрузку" }));
    fireEvent.change(await screen.findByLabelText(/Проект \/ заказчик/), { target: { value: "591к.3" } });
    fireEvent.change(await screen.findByLabelText("Отгрузить КБ1"), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: /^Создать заявку/ }));
    expect(await screen.findByText("Заявка создана: 591К.3 · КБ1 · PL591К.3-9, этап «Упаковано»")).toHaveClass("success-banner");
    expect(screen.getByText(question).closest(".warning-inline")).toBeInTheDocument();
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Открыть 591К.3 · КБ1 · PL591К.3-9" }));
    expect(await screen.findByRole("dialog", { name: /^Карточка 591К\.3 · КБ1 · PL591К\.3-9/ })).toBeInTheDocument();
  });

  it("INT-07: отменённая заявка остаётся в своём окне: «Отменена» и куда вернулось набранное", async () => {
    shipments = [ready({ ready_to_ship: false })];
    intakeRows = [];
    answer((url) => { if (!url.endsWith("/s2/cancel")) return undefined; shipments = [ready({ status: "Отменена", ready_to_ship: false, version: 4 })]; return json({ shipment: shipments[0] }); });
    at("&shipment=s2");
    await load(manager);
    fireEvent.click(within(await cardDialog()).getByRole("button", { name: /^Ещё действия/ }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Отменить заявку…" }));
    fireEvent.click(screen.getByRole("button", { name: "Отменить заявку" }));
    expect(await screen.findByText(/^Заявка отменена: 711К\.3 · КБ1 · PL711К\.3-1/)).toBeInTheDocument();
    const dialog = await cardDialog();
    expect(within(dialog).getByText("Отменена", { selector: ".status-chip" })).toBeInTheDocument();
    expect(cardsIn("Упаковано")).toHaveLength(0);
  });

  it("два перечитывания подряд: опоздавший первый ответ не возвращает прежние данные", async () => {
    shipments = [ready()];
    intakeRows = [];
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const lists: Array<(value: Response) => void> = [];
    let hold = false;
    answer((url, init) => hold && url === "/api/shipping/shipments" && !init?.method ? new Promise((resolve) => lists.push(resolve)) : undefined);
    at("&shipment=s2");
    await load({ ...both, roles: ["admin"], access_level: "admin" } as Principal);
    hold = true;
    // Действие самой карточки и действие экрана перечитывают список каждое само.
    fireEvent.click(within(await cardDialog()).getByRole("button", { name: /^Ещё действия/ }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Отменить заявку…" }));
    fireEvent.click(screen.getByRole("button", { name: "Отменить заявку" }));
    await waitFor(() => expect(lists).toHaveLength(1));
    fireEvent.click(within(await cardDialog()).getByRole("button", { name: /^Отгрузить/ }));
    await waitFor(() => expect(lists).toHaveLength(2));
    lists[1](json({ shipments: [ready({ status: "Отгружена", shipped_at: "2026-11-09", version: 5 })] }));
    await waitFor(() => expect(cardsIn("Отгружено")).toHaveLength(1));
    lists[0](json({ shipments: [ready()] }));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(cardsIn("Отгружено")).toHaveLength(1);
    expect(cardsIn("На отгрузку")).toHaveLength(0);
  });

  /** Две открытые отправки одного проекта: `s1` — старая, `s7` — новее, а принятого и не упакованного — 6 шт КБ1. */
  const pair = () => [shipment({ lines: [line({ project: "591К.3", item_index: "КБ1" })], pl_number: "PL591К.3-1" }),
    shipment({ id: "s7", created_at: "2026-11-08T09:00:00", pl_number: "PL591К.3-2", lines: [line({ id: "l7", project: "591К.3", item_index: "КБ1" })] })];
  const packWindow = () => screen.findByRole("dialog", { name: "Упаковка 591К.3" });

  it("«Изменить упаковку…» из меню отправки — в эту отправку, а не в новейшую, и ничего не отмечено", async () => {
    shipments = pair();
    await load(both);
    const own = cardsIn("Упаковано").find((card) => card.textContent!.includes("PL591К.3-1"))!;
    fireEvent.click(within(own).getByRole("button", { name: /^Ещё действия/ }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Изменить упаковку…" }));
    const pack = within(await packWindow());
    expect(await pack.findByLabelText("Куда упаковать")).toHaveValue("s1");
    expect(pack.getByRole("checkbox", { name: "Упаковать КБ1" })).not.toBeChecked();
  });

  it("итог действия окна упаковки стоит один раз и на верхнем экране: в окне, в карточке поверх него, на странице после закрытия", async () => {
    shipments = pair();
    answer((url) => url.endsWith("/labels") ? json({ detail: "принтер занят" }, 422) : undefined);
    await load(both);
    fireEvent.click(within(cardsIn("Упаковано").find((card) => card.textContent!.includes("PL591К.3-1"))!).getByRole("button", { name: /^Ещё действия/ }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Изменить упаковку…" }));
    const pack = await packWindow();
    fireEvent.click(within(within(pack).getByRole("button", { name: /^Открыть 591К\.3.*PL591К\.3-1$/ }).closest("tr")!).getByRole("button", { name: "Этикетки коробов" }));
    const stands = () => screen.getAllByRole("alert", { hidden: true }).map((item) => [item.textContent!.replace(/·.*·/, "·"), item.closest('[role="dialog"]')?.getAttribute("aria-label")?.split(" ")[0]]);
    const told = "Этикетки коробов · PL591К.3-1: принтер занят";
    await waitFor(() => expect(stands()).toEqual([[told, "Упаковка"]]));
    fireEvent.click(within(pack).getByRole("button", { name: /^Открыть 591К\.3.*PL591К\.3-2$/ }));
    await cardDialog();
    expect(stands()).toEqual([[told, "Карточка"]]);  // карточка другой отправки: отказ назван своей
    fireEvent.click(within(await cardDialog()).getByRole("button", { name: "Закрыть окно" }));
    await waitFor(() => expect(stands()).toEqual([[told, "Упаковка"]]));
    fireEvent.click(within(pack).getByRole("button", { name: "Закрыть окно" }));
    await waitFor(() => expect(stands()).toEqual([[told, undefined]]));
  });

  it("«Открыть упаковку…» пустой заявки — в неё саму", async () => {
    shipments = [...pair(), shipment({ id: "s8", status: "Новая", pl_number: "", dn_number: "", lines: [line({ id: "l8", project: "591К.3", item_index: "КБ1", picked: "0", shortage: "45" })] })];
    await load(warehouse);
    fireEvent.click(within(cardsIn("Принято").find((card) => within(card).queryByRole("button", { name: "Открыть упаковку…" }))!).getByRole("button", { name: "Открыть упаковку…" }));
    const pack = within(await packWindow());
    expect(await pack.findByLabelText("Куда упаковать")).toHaveValue("s8");
    expect(pack.getByRole("checkbox", { name: "Упаковать КБ1" })).not.toBeChecked();
  });

  it("PL в окне упаковки — та же карточка поверх него, и когда она уже лежала под ним; «Открыть упаковку…» с неё возвращает к набранному", async () => {
    shipments = [shipment({ id: "s8", status: "Новая", pl_number: "", dn_number: "", lines: [line({ id: "l8", project: "591К.3", item_index: "КБ1", picked: "0", shortage: "45" })] })];
    at("&shipment=s8");
    await load(warehouse);
    fireEvent.click(within(await cardDialog()).getByRole("button", { name: "Открыть упаковку…" }));
    const pack = within(await packWindow());
    fireEvent.click(await pack.findByRole("checkbox", { name: "Упаковать КБ1" }));
    const top = () => screen.getAllByRole("dialog").at(-1)!.getAttribute("aria-label");
    expect(top()).toBe("Упаковка 591К.3");
    fireEvent.click(pack.getByRole("button", { name: /^Открыть 591К\.3/ }));
    expect(top()).toMatch(/^Карточка 591К\.3/);
    expect(screen.getAllByRole("dialog")).toHaveLength(2);
    fireEvent.click(within(await cardDialog()).getByRole("button", { name: "Открыть упаковку…" }));
    await waitFor(() => expect(top()).toBe("Упаковка 591К.3"));
    expect(screen.getAllByRole("dialog")).toHaveLength(1);
    expect(pack.getByRole("checkbox", { name: "Упаковать КБ1" })).toBeChecked();
  });

  it("«Отметить отгруженной без данных…» с доски: отказ — в окне, страница перечитала отправку, повтор уходит со свежей версией", async () => {
    shipments = [shipment()];
    intakeRows = [];
    answer((url) => {
      if (!url.endsWith("/s1/ship")) return undefined;
      const stale = !writes().length;
      if (stale) shipments = [shipment({ version: 4 })];
      return stale ? json({ detail: "Отгрузка изменилась после загрузки формы" }, 409) : json({ shipment: shipment({ version: 5, status: "Отгружена", shipped_at: "2026-11-09" }), closed: false });
    });
    await load({ ...both, roles: ["admin"], access_level: "admin" } as Principal);
    fireEvent.click(within(cardsIn("Упаковано")[0]).getByRole("button", { name: /^Ещё действия/ }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Отметить отгруженной без данных…" }));
    fireEvent.change(screen.getByLabelText("Почему без данных"), { target: { value: "позже" } });
    fireEvent.click(screen.getByRole("button", { name: "Отметить отгруженной" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Отгрузка изменилась — данные обновлены");
    expect(screen.getByRole("alert").closest('[role="dialog"]')).not.toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Отметить отгруженной" }));
    expect(await screen.findByText(/^Отмечена отгруженной без данных: 828К\./)).toHaveClass("success-banner");
    expect(writes().map((call) => (call.body as { version: number }).version)).toEqual([3, 4]);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  const fresh = (over: Record<string, unknown> = {}) => shipment({ id: "s8", created_at: "2026-11-01T09:00:00", status: "Новая", pl_number: "", dn_number: "", missing_ship: [], missing_data: [],
    lines: [line({ id: "l8", project: "591К.3", item_index: "КБ1", picked: "0", shortage: "45" })], ...over });

  it("окно упаковки открыто для одной отправки, а позвали с карточки другой: адрес — эта другая, набранное цело, низ говорит, куда пойдёт", async () => {
    shipments = [...pair(), fresh()];
    await load(warehouse);
    const own = cardsIn("Упаковано").find((card) => card.textContent!.includes("PL591К.3-1"))!;
    fireEvent.click(within(own).getByRole("button", { name: /^Ещё действия/ }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Изменить упаковку…" }));
    const pack = within(await packWindow());
    const into = () => pack.getByLabelText<HTMLSelectElement>("Куда упаковать").value;
    await waitFor(() => expect(into()).toBe("s1"));
    fireEvent.click(pack.getByRole("checkbox", { name: "Упаковать КБ1" }));
    fireEvent.change(pack.getByLabelText("Сколько упаковать КБ1"), { target: { value: "4" } });
    const callFrom = async () => {
      fireEvent.click(pack.getByRole("button", { name: /^Открыть 591К\.3 · КБ1 · от 01\.11/ }));
      fireEvent.click(within(await cardDialog()).getByRole("button", { name: "Открыть упаковку…" }));
      await waitFor(() => expect(screen.queryByRole("dialog", { name: /^Карточка/ })).toBeNull());
    };
    await callFrom();
    expect(into()).toBe("s8");
    expect(pack.getByLabelText("Сколько упаковать КБ1")).toHaveValue("4");
    expect(pack.getByText("добавится в 591К.3 · КБ1 · от 01.11 09:00")).toBeInTheDocument();
    expect(pack.getByRole("button", { name: /^Добавить в 591К\.3 · КБ1 · от 01\.11/ })).toBeInTheDocument();
    // Человек сам выбрал другую и снова пришёл с той же карточки — опять она.
    fireEvent.change(pack.getByLabelText("Куда упаковать"), { target: { value: "s7" } });
    expect(into()).toBe("s7");
    await callFrom();
    expect(into()).toBe("s8");
  });

  it("под окном упаковки карточка с несохранённой правкой: PL другой отправки спрашивает, прежде чем её сменить", async () => {
    shipments = [...pair(), fresh()];
    at("&shipment=s8");
    await load(both);
    const under = within(await cardDialog());
    fireEvent.click(under.getByRole("button", { name: "Редактировать: Документы" }));
    fireEvent.change(under.getByRole("textbox", { name: "№ УПД" }), { target: { value: "У-9" } });
    fireEvent.click(under.getByRole("button", { name: "Открыть упаковку…" }));
    const pl = () => fireEvent.click(screen.getByRole("button", { name: /^Открыть 591К\.3 · КБ1 · PL591К\.3-2/ }));
    await packWindow();
    pl();
    fireEvent.click(await screen.findByRole("button", { name: "Вернуться к правкам" }));
    expect(under.getByRole("textbox", { name: "№ УПД", hidden: true })).toHaveValue("У-9");
    pl();
    fireEvent.click(await screen.findByRole("button", { name: "Уйти без сохранения" }));
    expect(await screen.findByRole("dialog", { name: /^Карточка 591К\.3 · КБ1 · PL591К\.3-2/ })).toBeInTheDocument();
  });

  it("карточку закрыли, пока «Отметить отгруженной…» ждало ответа: чем кончилось, говорит страница", async () => {
    shipments = [shipment()];
    intakeRows = [];
    let finish: (value: Response) => void = () => undefined;
    answer((url) => url.endsWith("/s1/ship") ? new Promise((resolve) => { finish = resolve; }) : undefined);
    at("&shipment=s1");
    await load({ ...both, roles: ["admin"], access_level: "admin" } as Principal);
    fireEvent.click(within(await cardDialog()).getByRole("button", { name: /^Ещё действия/ }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Отметить отгруженной без данных…" }));
    fireEvent.change(screen.getByLabelText("Почему без данных"), { target: { value: "позже" } });
    fireEvent.click(screen.getByRole("button", { name: "Отметить отгруженной" }));
    fireEvent.click(within(screen.getByRole("dialog", { name: /^Отметить/ })).getByRole("button", { name: "Закрыть окно" }));
    fireEvent.click(await screen.findByRole("button", { name: "Закрыть без сохранения" }));
    fireEvent.click(within(await cardDialog()).getByRole("button", { name: "Закрыть окно" }));
    finish(json({ detail: "Отправка уже уехала" }, 422));
    expect(await screen.findByRole("alert")).toHaveTextContent("Отметить отгруженной без данных · 828К. · КБ3 · PL828К.-1: Отправка уже уехала");
  });

  it("окно закрыли до ответа, другое действие отказало, и только потом первое удалось: отказ цел, обе отправки названы", async () => {
    shipments = [shipment(), ready()];
    intakeRows = [];
    vi.spyOn(window, "confirm").mockReturnValue(true);
    let finish: (value: Response) => void = () => undefined;
    answer((url) => url.endsWith("/s1/ship") ? new Promise((resolve) => { finish = resolve; }) : url.endsWith("/s2/ship") ? json({ detail: "Нет трека" }, 422) : undefined);
    await load({ ...both, roles: ["admin"], access_level: "admin" } as Principal);
    fireEvent.click(within(cardsIn("Упаковано")[0]).getByRole("button", { name: /^Ещё действия/ }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Отметить отгруженной без данных…" }));
    fireEvent.change(screen.getByLabelText("Почему без данных"), { target: { value: "позже" } });
    fireEvent.click(screen.getByRole("button", { name: "Отметить отгруженной" }));
    fireEvent.click(within(screen.getByRole("dialog", { name: /^Отметить/ })).getByRole("button", { name: "Закрыть окно" }));
    fireEvent.click(await screen.findByRole("button", { name: "Закрыть без сохранения" }));
    fireEvent.click(within(cardsIn("На отгрузку")[0]).getByRole("button", { name: "Отгрузить" }));
    const refused = "Отгрузить · 711К.3 · КБ1 · PL711К.3-1: Нет трека";
    expect(await screen.findByRole("alert")).toHaveTextContent(refused);
    finish(json({ shipment: shipment({ status: "Отгружена", shipped_at: "2026-11-09" }), closed: false }));
    expect(await screen.findByText(/^Отмечена отгруженной без данных: 828К\./)).toHaveClass("success-banner");
    await waitFor(() => expect(calls.filter((call) => call.url === "/api/shipping/intake")).toHaveLength(3));
    expect(screen.getAllByRole("alert").map((item) => item.textContent)).toEqual([refused]);
  });

  it("список не перечитался — это не итог действия: его строка рядом, снимает её удачное чтение", async () => {
    shipments = [shipment({ status: "Собрана", pl_number: "", missing_ship: [], missing_data: [] })];
    intakeRows = [];
    await load(warehouse);
    let broken = true;
    answer((url) => broken && url === "/api/shipping/intake" ? json({ detail: "База занята" }, 503) : undefined);
    const make = () => fireEvent.click(within(cardsIn("Принято")[0]).getByRole("button", { name: "Сформировать PL" }));
    make();
    expect(await screen.findByRole("alert")).toHaveTextContent("База занята");
    expect(screen.getByText(/^PL сформирован/)).toHaveClass("success-banner");
    broken = false;
    await waitFor(() => expect(within(cardsIn("Принято")[0]).getByRole("button", { name: "Сформировать PL" })).toBeEnabled());
    make();
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(await screen.findByText(/^PL сформирован/)).toBeInTheDocument();
  });
});

describe("файл УПД читается дольше, чем открыто окно: хозяин чтения — страница", () => {
  const pdf = new File(["%PDF"], "upd.pdf", { type: "application/pdf" });
  /** Чтение кончается, когда скажут; отправка на сервере — со своей нынешней версией. */
  const slowReading = () => {
    let ready = false;
    const now = shipment({ version: 9, upd_type: "БУМАГА" });
    const plain = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = String(input);
      const upload = url.endsWith("/upd-scan/file");
      const answer = upload ? (calls.push({ url, method: "POST", body: undefined }), json({})) : await plain(input, init);  // тело загрузки — форма, а не JSON
      if (upload || url.includes("/upd-scan/jobs/")) return json(ready ? { id: "j", status: "done", result: { scan_file: "scan.pdf", recognised: { upd_number: "498", upd_date: "2026-11-08", invoice_number: "" } } } : { id: "j", status: "recognising", error: "" });
      if (url.startsWith("/api/shipping/shipments?shipment=")) return json({ shipments: [now] });
      if (url.endsWith("/upd-scan/apply")) return json({ status: "applied", invoice: "", shipment: { ...now, version: 10, upd_number: "498", upd_url: "/f/1" } });
      return answer;
    });
    return () => { ready = true; };
  };
  const applied = () => calls.filter((call) => call.url.endsWith("/upd-scan/apply"));
  const reading = () => calls.some((call) => call.url.endsWith("/upd-scan/file"));

  it("загрузили в карточке и закрыли её: итог — строкой на доске, один раз; № внесён поверх нынешней версии", async () => {
    shipments = [shipment({ upd_type: "БУМАГА", missing_ship: ["№ УПД", "файл УПД"], missing_ship_codes: ["upd_number", "upd_file"] })];
    const finish = slowReading();
    await load(both);
    fireEvent.click(within(cardsIn("Упаковано")[0]).getByRole("button", { name: /^Открыть/ }));
    const dialog = await screen.findByRole("dialog", { name: /Карточка/ });
    fireEvent.change(within(dialog).getByLabelText(/^Файл УПД/), { target: { files: [pdf] } });
    await waitFor(() => expect(reading()).toBe(true));
    fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть окно" }));
    expect(screen.queryByRole("dialog")).toBeNull();  // закрыть карточку чтение не мешает
    finish();
    expect(await screen.findByText(/УПД № 498 внесён из файла/, undefined, { timeout: 4000 })).toHaveClass("success-banner");
    expect(applied()).toHaveLength(1);
    expect(applied()[0].body).toMatchObject({ version: 9, seen: { upd_number: "" } });
    expect(screen.getAllByText(/УПД № 498 внесён из файла/)).toHaveLength(1);
  });

  it("загрузили в «Отправках» и ушли на «Доску»: итог — на странице; вернулись раньше — ячейка всё ещё «Распознаём…»", async () => {
    shipments = [shipment({ upd_type: "БУМАГА", missing_ship: ["файл УПД"], missing_ship_codes: ["upd_file"] })];
    const finish = slowReading();
    await load(both);
    fireEvent.click(screen.getByRole("tab", { name: "Отправки" }));
    fireEvent.change(await screen.findByLabelText(/^Файл: Файл УПД/), { target: { files: [pdf] } });
    await waitFor(() => expect(reading()).toBe(true));
    fireEvent.click(screen.getByRole("tab", { name: "Доска" }));
    fireEvent.click(screen.getByRole("tab", { name: "Отправки" }));
    const cell = document.querySelector<HTMLElement>('td[data-key="upd_url"]')!;
    expect(within(cell).getByRole("button")).toBeDisabled();
    expect(cell).toHaveTextContent("Распознаём…");
    fireEvent.click(screen.getByRole("tab", { name: "Доска" }));
    finish();
    expect(await screen.findByText(/УПД № 498 внесён из файла/, undefined, { timeout: 4000 })).toBeInTheDocument();
    expect(applied()).toHaveLength(1);
  });

  /** Загрузили файл в «Отправках» и вернулись на «Доску»: он читается дальше. */
  const readOn = async (pl: string) => {
    fireEvent.click(screen.getByRole("tab", { name: "Отправки" }));
    fireEvent.change(await screen.findByLabelText(new RegExp(`^Файл: Файл УПД .*${pl}$`)), { target: { files: [pdf] } });
    await waitFor(() => expect(reading()).toBe(true));
    fireEvent.click(screen.getByRole("tab", { name: "Доска" }));
  };
  const own = (over: Record<string, unknown>) => shipment({ upd_type: "БУМАГА", missing_ship: ["файл УПД"], missing_ship_codes: ["upd_file"], ...over });

  it("над карточкой проекта окно упаковки, а файл другой отправки читается: PL открывается без вопроса о несохранённом", async () => {
    intakeRows = [row({ project: "591К.3", customer: "Заказчик", item_index: "КБ1", name: "Жгут", needed: "10", launched: "10", delivered: "10", accepted: "10", packed: "2", remaining: "0", stage: "Принято складом", project_stage: "Принято складом",
      good_id: "g1", good_version: 1, pack_permission_remaining: "5", pack_allowed: true })];
    shipments = [own({}), shipment({ id: "s2", pl_number: "PL591К.3-2", dn_number: "DN591К.3-2", lines: [line({ id: "l2", project: "591К.3", item_index: "КБ1" })] })];
    slowReading();
    await load(both);
    await readOn("PL828К\\.-1");
    fireEvent.click(within(cardsIn("Принято")[0]).getByRole("button", { name: /^Открыть 591К\.3/ }));
    const under = await screen.findByRole("dialog", { name: /^Карточка 591К\.3/ });
    fireEvent.click(within(under).getByRole("button", { name: /^Упаковать/ }));
    fireEvent.click(await screen.findByRole("button", { name: /^Открыть 591К\.3 · КБ1 · PL591К\.3-2/ }));
    expect(await screen.findByRole("dialog", { name: /^Карточка 591К\.3 · КБ1 · PL591К\.3-2/ })).toBeInTheDocument();
    expect(screen.queryByRole("dialog", { name: /уйти\?|Несохранённые/ })).toBeNull();
  });

  it("отказ позднего чтения назван «Загрузить УПД», а «Внести ещё раз» стоит на странице под чужой карточкой и в своей", async () => {
    shipments = [own({})];
    const finish = slowReading();
    const plain = vi.mocked(fetch).getMockImplementation()!;
    let offline = true;
    vi.mocked(fetch).mockImplementation(async (input, init) => { if (offline && String(input).startsWith("/api/shipping/shipments?shipment=")) throw new TypeError("Failed to fetch"); return plain(input, init); });
    await load(both);
    await readOn("PL828К\\.-1");
    finish();
    const again = await screen.findByRole("button", { name: "Внести ещё раз" }, { timeout: 4000 });
    expect(again.closest('.upd-kept [role="status"]')).toHaveTextContent(/^Загрузить УПД · 828К\. · КБ3 · PL828К\.-1: УПД № 498 прочитана, но не внесена — Нет связи с ERP/);
    fireEvent.click(within(cardsIn("Упаковано")[0]).getByRole("button", { name: /^Открыть/ }));
    const dialog = await screen.findByRole("dialog", { name: /^Карточка/ });
    expect(screen.getAllByRole("button", { name: "Внести ещё раз", hidden: true })).toHaveLength(1);
    offline = false;
    fireEvent.click(within(dialog).getByRole("button", { name: "Внести ещё раз" }));
    expect(await screen.findByText(/УПД № 498 внесён из файла/)).toBeInTheDocument();
    expect(applied()).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "Внести ещё раз", hidden: true })).toBeNull();
  });

  it("сервер отказал позднему чтению: строка отказа названа «Загрузить УПД», а не «Сканировать УПД»", async () => {
    shipments = [own({})];
    const finish = slowReading();
    const plain = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementation(async (input, init) => String(input).endsWith("/upd-scan/apply") ? json({ detail: "Закрытую отправку не меняют" }, 422) : plain(input, init));
    await load(both);
    await readOn("PL828К\\.-1");
    finish();
    const refusal = await screen.findByText(/Закрытую отправку не меняют/, undefined, { timeout: 4000 });
    expect(refusal).toHaveTextContent(/^Загрузить УПД · 828К\. · КБ3 · PL828К\.-1: Закрытую отправку не меняют$/);
    expect(screen.queryByRole("button", { name: "Внести ещё раз" })).toBeNull();
  });

  it("пока файл читается, УПД внесли сканером: обе строки на месте, № скана без вопроса не заменён", async () => {
    shipments = [own({})];
    const finish = slowReading();
    const plain = vi.mocked(fetch).getMockImplementation()!;
    const now = own({ version: 12, upd_number: "С-1", upd_url: "/f/скан" });
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = String(input), body = typeof init?.body === "string" ? JSON.parse(init.body) : {};
      if (url.startsWith("/api/shipping/shipments?shipment=")) return json({ shipments: [now] });
      if (url.endsWith("/upd-scan/apply")) { calls.push({ url, method: "POST", body }); return json(body.agreed ? { status: "applied", invoice: "", shipment: { ...now, version: 13, upd_number: "498" } }
        : { status: "held", changes: [{ field: "number", before: "С-1", after: "498", changed: true, by: "Склад", at: null }, { field: "file", before: "/f/скан", after: null, changed: true, by: "Склад", at: null }] }); }
      return plain(input, init);
    });
    await load(both);
    await readOn("PL828К\\.-1");
    finish();
    const question = await screen.findByRole("dialog", { name: "Заменить то, что внесли, пока читался файл УПД?" }, { timeout: 4000 });
    expect(question).toHaveTextContent("№: С-1 → 498");
    expect(question).toHaveTextContent("Файл: приложенный → этот скан");
    await new Promise((done) => setTimeout(done, 450));  // сразу после появления вопрос нажатий не принимает
    fireEvent.click(within(question).getByRole("button", { name: "Отмена" }));
    expect(await screen.findByRole("button", { name: "Внести ещё раз" })).toBeInTheDocument();
    expect(applied().map((call) => Boolean((call.body as Record<string, unknown>).agreed))).toEqual([false]);
  });
});
