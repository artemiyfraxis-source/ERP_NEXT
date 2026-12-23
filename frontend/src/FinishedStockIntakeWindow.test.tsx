import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FinishedStockIntakeWindow } from "./FinishedStockIntakeWindow";

const GOOD = { id: "g1", version: 1, project: "394К.8", item_index: "КБ2", customer: "Заказчик", article: "", name: "Кабельная сборка 12", ordered: "40", unit: "шт", accepted: "30", shipped: "30", remaining: "0", sent: "30", before_erp: "0" };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
let calls: Array<{ url: string; method: string; body: Record<string, unknown> | undefined; headers: Record<string, string> }> = [];
let lotAnswers: Response[] = [];

beforeEach(() => {
  calls = []; lotAnswers = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input), method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined, headers: (init?.headers ?? {}) as Record<string, string> });
    if (url === "/api/shipping/goods") return json({ goods: [GOOD, { ...GOOD, id: "g2", project: "500К.1", item_index: "КБ1", name: "Жгут" }] });
    if (url.startsWith("/api/shipping/stock-items")) return json({ items: [{ article: "АБВГ.123", name: "Жгут питания", unit: "шт", last_project: "394К.8", last_item_index: "КБ2", last_customer: "Заказчик", last_date: "2026-11-01", last_text: "последний раз делали для 394К.8 КБ2" }] });
    if (url === "/api/shipping/stock-lots" && method === "POST") return lotAnswers.shift() ?? json({ lot: { id: "l1", grn: "FRX.26.000031" }, replayed: false });
    return json({});
  }));
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

const posts = () => calls.filter((call) => call.url === "/api/shipping/stock-lots" && call.method === "POST");
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const fillCommon = (reason: string) => { type(/Количество/ as unknown as string, "5"); type("Место хранения", "Стеллаж 3"); type(reason, "нашли на полке"); };
async function chooseLeftover() {
  type("Проект", "394К.8");
  await waitFor(() => expect(screen.getByLabelText("КБ")).not.toBeDisabled());
  fireEvent.change(screen.getByLabelText("КБ"), { target: { value: "g1" } });
}

describe("окно прихода ГП", () => {
  it("остаток: показывает «было N, отгружено M», шлёт good_id и печатает этикетку по ГРН из ответа", async () => {
    const print = vi.fn(async () => undefined);
    render(<FinishedStockIntakeWindow close={vi.fn()} onPrintLabel={print} />);
    await chooseLeftover();
    expect(screen.getByText(/в заказе было 40 шт, отгружено 30 шт/)).toBeInTheDocument();
    fillCommon("Откуда взялось");
    fireEvent.click(screen.getByRole("button", { name: "Оприходовать и напечатать этикетку" }));
    expect(await screen.findByText("FRX.26.000031")).toBeInTheDocument();
    expect(posts()).toHaveLength(1);
    expect(posts()[0].body).toMatchObject({ origin: "leftover", good_id: "g1", quantity: "5", location: "Стеллаж 3", reason: "нашли на полке" });
    expect(print).toHaveBeenCalledWith("FRX.26.000031");
  });

  it("остаток: отказ сервера показан словами сервера, повтор идёт с тем же ключом", async () => {
    lotAnswers = [json({ detail: "КБ2 ещё держит штуки на складе ERP" }, 409)];
    render(<FinishedStockIntakeWindow close={vi.fn()} onPrintLabel={vi.fn(async () => undefined)} />);
    await chooseLeftover();
    fillCommon("Откуда взялось");
    fireEvent.click(screen.getByRole("button", { name: "Оприходовать и напечатать этикетку" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("КБ2 ещё держит штуки на складе ERP");
    fireEvent.click(screen.getByRole("button", { name: "Оприходовать и напечатать этикетку" }));
    await screen.findByText("FRX.26.000031");
    expect(posts()).toHaveLength(2);
    expect(posts()[1].body?.idempotency_key).toBe(posts()[0].body?.idempotency_key);
  });

  it("на склад: подсказка заполняет артикул и название, в запрос уходят article/name/unit", async () => {
    const print = vi.fn(async () => undefined);
    render(<FinishedStockIntakeWindow close={vi.fn()} onPrintLabel={print} />);
    fireEvent.click(screen.getByRole("tab", { name: "Сделано на склад, без заказа" }));
    type("Изделие — поиск по КД или наименованию", "жгут");
    fireEvent.click(await screen.findByRole("button", { name: /АБВГ.123/ }));
    expect(screen.getByLabelText("Артикул КД")).toHaveValue("АБВГ.123");
    fillCommon("Зачем сделали");
    fireEvent.click(screen.getByRole("button", { name: "Оприходовать и напечатать этикетку" }));
    await screen.findByText("FRX.26.000031");
    expect(posts()[0].body).toMatchObject({ origin: "stock", article: "АБВГ.123", name: "Жгут питания", unit: "шт", quantity: "5", reason: "нашли на полке" });
    expect(print).toHaveBeenCalledWith("FRX.26.000031");
  });

  it("проверяет обязательные поля по-русски и ничего не шлёт", async () => {
    render(<FinishedStockIntakeWindow close={vi.fn()} onPrintLabel={vi.fn()} />);
    fireEvent.click(screen.getByRole("button", { name: "Оприходовать и напечатать этикетку" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Не оприходовано: исправьте 4 поля");
    // Отказ — под своим полем, поле помечено, курсор в первом из них.
    for (const [label, message] of [["Проект", "Укажите номер проекта"], [/Количество/, "Количество — число"], ["Место хранения", "Укажите место хранения"], ["Откуда взялось", "Заполните «Откуда взялось»"]] as const) {
      const field = screen.getByLabelText(label);
      expect(field).toHaveAttribute("aria-invalid", "true");
      expect(field).toHaveAccessibleDescription(expect.stringContaining(message));
    }
    expect(screen.getByLabelText("Проект")).toHaveFocus();
    await chooseLeftover();
    expect(screen.getByLabelText("Проект")).not.toHaveAttribute("aria-invalid");
    type(/Количество/ as unknown as string, "0");
    fireEvent.click(screen.getByRole("button", { name: "Оприходовать и напечатать этикетку" }));
    expect(screen.getByLabelText(/Количество/)).toHaveAccessibleDescription("Количество должно быть больше нуля");
    type(/Количество/ as unknown as string, "0,5");
    fireEvent.click(screen.getByRole("button", { name: "Оприходовать и напечатать этикетку" }));
    expect(screen.getByLabelText(/Количество/)).toHaveAccessibleDescription(expect.stringContaining("штуки — только целым числом"));
    type(/Количество/ as unknown as string, "2"); type("Место хранения", "А1");
    fireEvent.click(screen.getByRole("button", { name: "Оприходовать и напечатать этикетку" }));
    expect(screen.getByLabelText("Откуда взялось")).toHaveAccessibleDescription("Заполните «Откуда взялось»");
    expect(screen.getByRole("alert")).toHaveTextContent("Не оприходовано: исправьте 1 поле");
    expect(posts()).toHaveLength(0);
  });

  it("набранное не пропадает по Esc и ×: окно спрашивает; пустое и проведённое закрываются сразу", async () => {
    const close = vi.fn();
    render(<FinishedStockIntakeWindow close={close} onPrintLabel={vi.fn(async () => undefined)} />);
    fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
    expect(close).toHaveBeenCalledTimes(1);
    type("Место хранения", "А1");
    fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
    expect(screen.getByRole("dialog", { name: "Закрыть без сохранения?" })).toBeInTheDocument();
    expect(close).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Остаться" }));
    await chooseLeftover();
    fillCommon("Откуда взялось");
    fireEvent.click(screen.getByRole("button", { name: "Оприходовать и напечатать этикетку" }));
    await screen.findByText("FRX.26.000031");
    fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
    expect(close).toHaveBeenCalledTimes(2);
  });

  it("печать не удалась: приход остался, есть «Печать» для повтора", async () => {
    const print = vi.fn().mockRejectedValueOnce(new Error("принтер недоступен")).mockResolvedValue(undefined);
    render(<FinishedStockIntakeWindow close={vi.fn()} onPrintLabel={print} />);
    await chooseLeftover();
    fillCommon("Откуда взялось");
    fireEvent.click(screen.getByRole("button", { name: "Оприходовать и напечатать этикетку" }));
    expect(await screen.findByText(/принтер недоступен/)).toBeInTheDocument();
    expect(screen.getByText("FRX.26.000031")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Печать" }));
    await waitFor(() => expect(print).toHaveBeenCalledTimes(2));
    expect(posts()).toHaveLength(1);
  });
});
