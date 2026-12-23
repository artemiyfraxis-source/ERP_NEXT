import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { CustomersPage } from "./CustomersPage";
import { DispatchCard } from "./DispatchCard";

/* Подсказка «как у этого заказчика раньше» (01.12.2026): показывается только у пустой карточки, подставляет по клику
   и сама ничего не сохраняет. */

const empty = {
  project: "540К.1", version: 0, receiver: "", shipping_point: "", contact: "", phone: "", terms: null, carrier: "", upd_type: null,
  updated_by: "", updated_at: null, po: "", contract: "", spec: "", invoice: "", pays: "", customer_address: "", hours: "",
};
const filled = { ...empty, version: 3, receiver: "Своя", shipping_point: "Тула", carrier: "СДЭК" };
const past = (project: string, point: string, source = "project") => ({
  source, project, customer: "ООО «МЕГАТРОН»", updated_at: "2026-11-03T09:00:00+01:00",
  addressee: { ...empty, project, receiver: "Мегатрон", shipping_point: point, contact: "Иван", phone: "+7 903 111-22-33", carrier: "СДЭК", terms: "ДОСТАВКА ТК" },
});

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
let card: Record<string, unknown> = empty;
let suggestions: unknown[] = [];
let calls: Array<{ url: string; method: string; body?: Record<string, unknown> }> = [];

beforeEach(() => {
  calls = []; card = empty; suggestions = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input), method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url.includes("/addressee-suggestions")) return json({ suggestions });
    if (url.startsWith("/api/shipping/project-addressee?")) return json({ addressee: card });
    if (url === "/api/shipping/customers") return json({ customers: [{
      id: "c1", name: "ООО «МЕГАТРОН»", inn: "7701234567", last_project: "533К.12", upd_type: "ЭДО", updated_at: null, projects: ["533К.12"],
      addresses: [{ value: "г. Москва, ул. Ленина д. 5", extra: "", uses: 4, last_project: "533К.12", last_used_at: null }],
      contacts: [{ value: "Иван", extra: "+7 903 111-22-33", uses: 2, last_project: "533К.12", last_used_at: null }],
      carriers: [{ value: "СДЭК", extra: "", uses: 5, last_project: "533К.12", last_used_at: null }],
    }] });
    return json({ addressee: card });
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const open = async (canEdit = true) => {
  render(<DispatchCard project="540К.1" customer="ООО МЕГАТРОН" canEdit={canEdit} close={() => undefined} />);
  await waitFor(() => expect(screen.getByLabelText("Организация")).toBeInTheDocument());
};

describe("подсказка данных доставки заказчика", () => {
  it("у пустой карточки показывает «Как в …» и подставляет по клику, ничего не сохраняя", async () => {
    suggestions = [past("533К.12", "г. Москва, ул. Ленина д. 5")];
    await open();
    const line = await screen.findByRole("region", { name: "Данные доставки того же заказчика" });
    expect(line).toHaveTextContent("Как в 533К.12 (ООО «МЕГАТРОН», 03.11.2026): адрес г. Москва, ул. Ленина д. 5 · получатель Иван, +7 903 111-22-33 · ТК СДЭК");
    expect(calls.some((call) => call.url.includes("customer=" + encodeURIComponent("ООО МЕГАТРОН")))).toBe(true);
    expect(screen.getByLabelText("Адрес доставки")).toHaveValue("");
    fireEvent.click(within(line).getByRole("button", { name: "Подставить" }));
    expect(screen.getByLabelText("Адрес доставки")).toHaveValue("г. Москва, ул. Ленина д. 5");
    expect(screen.getByLabelText("Получатель")).toHaveValue("Иван");
    expect(screen.getByLabelText("Телефон")).toHaveValue("+7 903 111-22-33");
    expect(screen.queryByRole("region", { name: "Данные доставки того же заказчика" })).toBeNull();
    expect(calls.filter((call) => call.method !== "GET")).toEqual([]);
    // подставленное можно поправить и сохранить обычной кнопкой
    fireEvent.change(screen.getByLabelText("Телефон"), { target: { value: "+7 900 000-00-00" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(calls.some((call) => call.method === "PUT")).toBe(true));
    expect(calls.find((call) => call.method === "PUT")?.body).toMatchObject({ project: "540К.1", shipping_point: "г. Москва, ул. Ленина д. 5", phone: "+7 900 000-00-00" });
  });

  it("другие варианты — по кнопке, каждый подставляется отдельно", async () => {
    suggestions = [past("533К.12", "Москва", "directory"), past("534К.1", "Тула"), past("535К.1", "Казань")];
    await open();
    expect(await screen.findByRole("region", { name: "Данные доставки того же заказчика" })).toHaveTextContent("Как у ООО «МЕГАТРОН» (чаще всего, последний проект 533К.12)");
    fireEvent.click(screen.getByRole("button", { name: "Другие варианты (2)" }));
    fireEvent.click(screen.getByRole("button", { name: "Подставить из 535К.1" }));
    expect(screen.getByLabelText("Адрес доставки")).toHaveValue("Казань");
  });

  it("не показывается у заполненной карточки и у просмотра", async () => {
    suggestions = [past("533К.12", "Москва")];
    card = filled;
    await open();
    expect(screen.queryByRole("region", { name: "Данные доставки того же заказчика" })).toBeNull();
    cleanup(); card = empty;
    await open(false);
    expect(screen.queryByRole("region", { name: "Данные доставки того же заказчика" })).toBeNull();
    expect(calls.filter((call) => call.url.includes("/addressee-suggestions"))).toEqual([]);
  });

  it("без подходящего заказчика строки нет", async () => {
    suggestions = [];
    await open();
    await waitFor(() => expect(calls.some((call) => call.url.includes("/addressee-suggestions"))).toBe(true));
    expect(screen.queryByRole("region", { name: "Данные доставки того же заказчика" })).toBeNull();
  });
});

describe("страница «Заказчики»", () => {
  it("отказ или обрыв связи — ошибка и «Повторить», а не «Справочник пуст»", async () => {
    const answer = vi.mocked(fetch).getMockImplementation()!;
    vi.mocked(fetch).mockImplementationOnce(async () => new Response(JSON.stringify({ detail: "Нет доступа" }), { status: 403 }));
    render(<CustomersPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Нет доступа");
    expect(screen.queryByText(/Справочник пуст/)).toBeNull();
    expect(screen.queryByRole("table")).toBeNull();
    vi.mocked(fetch).mockImplementation(answer);
    fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
    expect(await screen.findByText("ООО «МЕГАТРОН»")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("показывает заказчика, ИНН, адреса, получателей, ТК и последний проект", async () => {
    render(<CustomersPage />);
    expect(await screen.findByText("ООО «МЕГАТРОН»")).toBeInTheDocument();
    for (const text of ["7701234567", "г. Москва, ул. Ленина д. 5 ×4", "Иван, +7 903 111-22-33 ×2", "СДЭК ×5", "533К.12"]) {
      expect(screen.getByText(text)).toBeInTheDocument();
    }
  });
});
