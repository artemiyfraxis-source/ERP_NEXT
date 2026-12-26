import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { IntakeShipmentInfo } from "./IntakeShipmentInfo";
import type { DispatchShipment } from "./productionIntakeApi";

const base = {
  id: "s1", number: "ОТГ-1", version: 3, created_at: "2026-11-20", status: "Упакована", customer: "Заказчик", receiver: "Организация",
  shipping_point: "Москва", contact: "", phone: "+7 900", terms: "ДОСТАВКА ТК", carrier: "СДЭК", deadline: null,
  upd_type: "БУМАГА", upd_number: "У-1", upd_date: null, upd_url: "", pl_number: "PL1", dn_number: "DN1", track_number: "TRK-1",
  packed_at: "2026-11-20", shipped_at: null, manager: "", note: "", tk_note: "", places: 1, weight: "", boxes: [], lines: [], inherited: [],
  missing_data: [], missing_ship: ["файл УПД"],
} as unknown as DispatchShipment;

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
let scanFails = false;
let calls: Array<{ url: string; method: string; body: Record<string, unknown> }> = [];
beforeEach(() => {
  calls = []; scanFails = false;
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const body = typeof init?.body === "string" ? JSON.parse(init.body) : {};
    calls.push({ url: String(input), method: init?.method ?? "GET", body });
    if (String(input).endsWith("/upd-files")) return json({ shipment: { ...base, version: 4, upd_url: "/api/shipping/files/f9" } });
    if (String(input).endsWith("/upd-scan/file")) return scanFails ? json({ detail: "не читается" }, 422)
      : json({ id: "j1", status: "done", result: { scan_file: "scan1.pdf", recognised: { upd_number: "498", upd_date: "2026-11-28", invoice_number: "" } } });
    if (String(input).endsWith("/upd-scan/apply")) return json({ status: "applied", invoice: "", shipment: { ...base, version: 4, upd_url: "/api/shipping/files/f9", upd_number: "498", upd_date: "2026-11-28" } });
    if (String(input).endsWith("/tk-note")) return json({ shipment: { ...base, version: 4, tk_note: body.tk_note } });
    if (String(input).endsWith("/head")) return json({ shipment: { ...base, ...body, version: 4 } });
    return json({ shipment: { ...base, ...body, version: Number(body.version) + 1 } });
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const writes = () => calls.filter((call) => call.method !== "GET");
const show = (shipment: DispatchShipment, onShipment = vi.fn(), canHistory = false, onConflict = vi.fn()) => render(<IntakeShipmentInfo shipment={shipment} gaps={shipment.missing_ship}
  rights={{ canEdit: true, canHistory }} pl="PL1" dn="DN1" onShipment={onShipment} onHistory={vi.fn()} onConflict={onConflict} />);

describe("IntakeShipmentInfo", () => {
  it("documents: upload the УПД file with the version; the screen gets the shipment from the answer", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const onShipment = vi.fn();
    show(base, onShipment);
    expect(screen.getByRole("button", { name: "Загрузить файл УПД PL1" })).toHaveTextContent("загрузить");
    expect(screen.getByRole("button", { name: "Загрузить файл УПД PL1" })).toHaveClass("gap-cell-btn");
    const input = screen.getByLabelText("Файл УПД PL1") as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["%PDF"], "upd.pdf", { type: "application/pdf" })] } });
    await waitFor(() => expect(onShipment).toHaveBeenCalledWith(expect.objectContaining({ upd_url: "/api/shipping/files/f9", upd_number: "498", version: 4 })));
    expect(calls.map((call) => call.url)).toEqual(["/api/shipping/shipments/s1/upd-scan/file", "/api/shipping/shipments/s1/upd-scan/apply"]);
    expect(calls[1].body).toMatchObject({ version: 3, scan_file: "scan1.pdf", upd_number: "498", upd_date: "2026-11-28", number: "replace" });
  });

  it("when recognition fails the file is still attached by the plain upload and № / дата stay to fill", async () => {
    scanFails = true;
    const onShipment = vi.fn();
    show({ ...base, upd_number: "" } as DispatchShipment, onShipment);
    fireEvent.change(screen.getByLabelText("Файл УПД PL1"), { target: { files: [new File(["%PDF"], "upd.pdf", { type: "application/pdf" })] } });
    await waitFor(() => expect(onShipment).toHaveBeenCalledWith(expect.objectContaining({ upd_url: "/api/shipping/files/f9" })));
    expect(calls.at(-1)).toMatchObject({ url: "/api/shipping/upd-files", body: { shipment_id: "s1", version: 3 } });
    expect(await screen.findByRole("alert")).toHaveTextContent("распознать не удалось");
  });

  it("another typed № asks before it is replaced: «Оставить» sends number keep", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(false);
    const onShipment = vi.fn();
    show(base, onShipment);
    fireEvent.change(screen.getByLabelText("Файл УПД PL1"), { target: { files: [new File(["%PDF"], "upd.pdf", { type: "application/pdf" })] } });
    await waitFor(() => expect(calls.at(-1)?.url).toBe("/api/shipping/shipments/s1/upd-scan/apply"));
    expect(calls.at(-1)?.body).toMatchObject({ number: "keep" });
    expect(window.confirm).toHaveBeenCalledWith(expect.stringContaining("«У-1» на «498»"));
  });

  it("removing the file is confirmed and goes through the documents save with every value", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    show({ ...base, upd_url: "/api/shipping/files/f1" });
    expect(screen.getByRole("link", { name: "Открыть файл УПД PL1" })).toHaveAttribute("href", "/api/shipping/files/f1");
    fireEvent.click(screen.getByRole("button", { name: "Убрать файл УПД PL1" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toMatchObject({ url: "/api/shipping/shipments/s1/documents", method: "PUT",
      body: { version: 3, upd_type: "БУМАГА", upd_number: "У-1", upd_date: null, upd_url: "", track_number: "TRK-1" } });
  });

  it("section «Документы»: № УПД saved with the track resent; «Получатель» saved through the head", async () => {
    show(base);
    const documents = within(screen.getByRole("region", { name: "Документы" }));
    fireEvent.click(documents.getByRole("button", { name: "Редактировать: Документы" }));
    fireEvent.change(documents.getByRole("textbox", { name: "№ УПД" }), { target: { value: "У-2" } });
    expect(documents.getByText("● не сохранено")).toBeInTheDocument();
    fireEvent.click(documents.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0].body).toEqual({ version: 3, upd_type: "БУМАГА", upd_number: "У-2", upd_date: null, upd_url: "", track_number: "TRK-1" });
    const recipient = within(screen.getByRole("region", { name: "Получатель" }));
    fireEvent.click(recipient.getByRole("button", { name: "Изменить: Получатель" }));
    fireEvent.change(recipient.getByRole("textbox", { name: "Получатель" }), { target: { value: "Петров" } });
    fireEvent.submit(recipient.getByRole("textbox", { name: "Получатель" }));  // Enter в поле
    await waitFor(() => expect(writes()).toHaveLength(2));
    expect(writes()[1].url).toBe("/api/shipping/shipments/s1/head");
    expect(writes()[1].body).toEqual({ version: 3, contact: "Петров" });
  });

  it("carrier comment is saved by its own request; copy buttons for track, phone and address", async () => {
    show(base);
    expect(screen.getByRole("button", { name: "Скопировать трек-номер" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Скопировать телефон" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Скопировать адрес" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Изменить: Для перевозчика" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Для перевозчика" }), { target: { value: "Звонить за час" } });
    fireEvent.blur(screen.getByRole("textbox", { name: "Для перевозчика" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]).toMatchObject({ url: "/api/shipping/shipments/s1/tk-note", method: "PUT", body: { version: 3, tk_note: "Звонить за час" } });
  });

  it("shipped: the head is read-only with «Исправить историю…» for the admin; documents stay editable, «Ждём» is not editable", () => {
    show({ ...base, status: "Отгружена", shipped_at: "2026-11-22" }, vi.fn(), true);
    expect(screen.queryByRole("button", { name: "Изменить: Получатель" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Изменить: Трек-номер" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Изменить: Для перевозчика" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Изменить: № УПД" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Исправить историю PL1" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Изменить: Ждём" })).not.toBeInTheDocument();
    expect(screen.getByText("22.11.2026")).toBeInTheDocument();
  });

  it("409: the screen reloads the shipment and the field says «Отгрузка изменилась — данные обновлены, повторите»", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => json({ detail: "Отгрузка изменилась после загрузки формы" }, 409)));
    const onConflict = vi.fn().mockResolvedValue(undefined);
    const onShipment = vi.fn();
    show(base, onShipment, false, onConflict);
    fireEvent.click(screen.getByRole("button", { name: "Изменить: Получатель" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Получатель" }), { target: { value: "Петров" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Отгрузка изменилась — данные обновлены, повторите");
    expect(onConflict).toHaveBeenCalledTimes(1);
    expect(onShipment).not.toHaveBeenCalled();
  });

  it("empty values are a calm «—», pickup hides the carrier and the address", () => {
    show({ ...base, terms: "САМОВЫВОЗ", carrier: "Самовывоз", phone: "", contact: "", shipping_point: "Склад", track_number: "", track_required: false, missing_ship: [] });
    const recipient = screen.getByRole("region", { name: "Получатель" });
    expect(recipient.querySelector('[data-label="Получатель"]')).toHaveTextContent("—");
    expect(recipient.querySelector('[data-label="Адрес"]')).toHaveTextContent("самовывоз");
    // Телефон нужен и самовывозу: пустой — «внести», а не тихий прочерк.
    expect(recipient.querySelector('[data-label="Телефон"]')).toHaveTextContent("внести");
    expect(screen.getByRole("region", { name: "Доставка" }).querySelector('[data-label="ТК"]')).toHaveTextContent("—");
  });

  it("an empty required field is a warm «внести»: it opens the block, «—» stores the dash, and «Ждём» is gone", async () => {
    const onShipment = vi.fn();
    show({ ...base, phone: "", shipping_point: "", missing_ship: ["телефон получателя", "адрес доставки"] } as DispatchShipment, onShipment);
    expect(screen.queryByText("Ждём")).not.toBeInTheDocument();
    const recipient = within(screen.getByRole("region", { name: "Получатель" }));
    fireEvent.click(recipient.getByRole("button", { name: "внести: Телефон" }));
    await waitFor(() => expect(recipient.getByRole("textbox", { name: "Телефон" })).toHaveFocus());
    fireEvent.click(recipient.getByRole("button", { name: "Нет данных: телефон" }));
    fireEvent.click(recipient.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(onShipment).toHaveBeenCalledWith(expect.objectContaining({ phone: "—" })));
    expect(writes()[0]).toMatchObject({ url: "/api/shipping/shipments/s1/head", method: "PUT", body: { version: 3, phone: "—" } });
    await waitFor(() => expect(recipient.getByRole("button", { name: "внести: Телефон" })).toHaveFocus());
    fireEvent.click(recipient.getByRole("button", { name: "внести: Адрес" }));
    fireEvent.change(recipient.getByRole("textbox", { name: "Адрес доставки" }), { target: { value: "Тула, ул. Мира 1" } });
    fireEvent.click(recipient.getByRole("button", { name: "Сохранить" }));
    await waitFor(() => expect(writes().at(-1)?.body).toEqual({ version: 3, shipping_point: "Тула, ул. Мира 1" }));
  });

  it("the УПД type select offers only ЭДО and Бумажный; «—» sets «Без УПД»", async () => {
    const onShipment = vi.fn();
    show({ ...base, upd_type: null, missing_ship: ["тип УПД"] } as DispatchShipment, onShipment);
    const documents = within(screen.getByRole("region", { name: "Документы" }));
    fireEvent.click(documents.getByRole("button", { name: "внести: УПД" }));
    expect(within(documents.getByRole("combobox", { name: "УПД" })).getAllByRole("option").map((option) => option.textContent)).toEqual(["из карточки проекта", "ЭДО", "Бумажный"]);
    fireEvent.click(documents.getByRole("button", { name: "Нет данных: УПД" }));
    await waitFor(() => expect(calls[0]?.body).toMatchObject({ upd_type: "БЕЗ УПД" }));
  });
});
