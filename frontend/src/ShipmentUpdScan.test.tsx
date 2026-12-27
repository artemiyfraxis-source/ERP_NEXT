import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Shipment, WarehouseReceiptScan } from "./api";
import { ShipmentUpdScan } from "./ShipmentUpdScan";

/* Сам сканер, опрос и склейка страниц — useUpdScan (проверен у приёмки); здесь — что делает карточка отправки с ответом. */
const scan = vi.hoisted(() => ({ answer: (_: unknown) => undefined as void, cancel: vi.fn(), from: vi.fn(), pages: [] as string[] }));
vi.mock("./useUpdScan", () => ({ isEdoFile: () => false, useUpdScan: (_api: unknown, onAnswer: (answer: unknown) => void) => {
  scan.answer = onAnswer;
  return { scanning: false, status: "", error: "", statusText: "", pages: scan.pages, fromScanner: scan.from, cancel: scan.cancel, agentDialogs: () => null };
} }));

const shipment = (over: Record<string, unknown> = {}) => ({ id: "s1", version: 5, status: "Отгружена", created_at: "2026-12-10T09:00:00", pl_number: "PL900К.1-1", upd_type: "БУМАГА", upd_number: "", upd_url: "",
  lines: [{ id: "l1", project: "900К.1", item_index: "КБ2", picked: "5" }], ...over }) as unknown as Shipment;
const read = (upd_number = "77", scan_file = "f.pdf") => ({ scan_file, recognised: { upd_number, upd_date: "2026-12-26", invoice_number: "" }, lines: [] }) as unknown as WarehouseReceiptScan;
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });
let applied: Array<Record<string, unknown>>;
let reply: () => Response;
beforeEach(() => {
  applied = []; scan.pages = []; scan.cancel.mockClear(); scan.from.mockClear();
  reply = () => json({ status: "applied", invoice: "", shipment: shipment({ version: 5 + applied.length, upd_number: "77", upd_url: "/f" }) });
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    if (!String(input).endsWith("/upd-scan/apply")) return json({});
    applied.push(JSON.parse(String(init!.body)));
    return reply();
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const show = (value = shipment()) => { const onApplied = vi.fn(), close = vi.fn(); render(<ShipmentUpdScan shipment={value} close={close} onApplied={onApplied} />); return { onApplied, close }; };
const arrives = (answer: WarehouseReceiptScan) => act(async () => { scan.answer(answer); });

it("прочитанное ложится в отправку с её версией; следующая страница — уже поверх новой; слова сервера видны", async () => {
  const { onApplied } = show();
  await arrives(read());
  expect(await screen.findByText("УПД № 77 внесён")).toHaveClass("success-banner");
  reply = () => json({ status: "applied", invoice: "", shipment: { ...shipment({ version: 7, upd_number: "77" }), not_closed_why: "Нельзя закрыть: файл — не УПД" } });
  await arrives(read("77", "f12.pdf"));
  expect(applied.map(({ version, scan_file, number }) => [version, scan_file, number])).toEqual([[5, "f.pdf", "replace"], [6, "f12.pdf", "replace"]]);
  expect(screen.getByText("Нельзя закрыть: файл — не УПД").closest(".warning-inline")).toBeInTheDocument();
  expect(onApplied).toHaveBeenCalledTimes(2);
});

it("другой уже внесённый № без ответа человека не меняется: до ответа запроса нет, «Отмена» оставляет прежний", async () => {
  show(shipment({ upd_number: "12" }));
  await arrives(read());
  const question = await screen.findByRole("dialog", { name: "Заменить № УПД на «77»?" });
  expect(applied).toEqual([]);
  fireEvent.click(within(question).getByRole("button", { name: "Отмена" }));
  expect(await screen.findByText("Скан УПД приложен, № оставлен прежний — 12")).toBeInTheDocument();
  expect(applied).toHaveLength(1);
  expect(applied[0]).toMatchObject({ number: "keep" });
});

it("№ вписали с другого ПК, пока документ читался: сервер отвечает конфликтом — вопрос, а не замена", async () => {
  show();
  reply = () => applied.length === 1 ? json({ status: "conflict", current: "12", found: "77" }) : json({ status: "applied", invoice: "", shipment: shipment({ version: 7, upd_number: "77" }) });
  await arrives(read());
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Заменить № УПД на «77»?" })).getByRole("button", { name: "Заменить на «77»" }));
  await waitFor(() => expect(applied).toHaveLength(2));
  expect(applied[1]).toMatchObject({ number: "replace" });
});

it("окно закрыли, пока документ читался: сканирование остановлено, поздний ответ отправку не трогает", async () => {
  const { close, onApplied } = show();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть окно" }));
  expect(scan.cancel).toHaveBeenCalledOnce();
  expect(close).toHaveBeenCalledOnce();
  cleanup();
  await arrives(read());
  expect(applied).toEqual([]);
  expect(onApplied).not.toHaveBeenCalled();
});

it("отказ сервера — словами в окне", async () => {
  show();
  reply = () => json({ detail: "Отгрузка изменилась после загрузки формы" }, 409);
  await arrives(read());
  expect(await screen.findByRole("alert")).toHaveTextContent("Отгрузка изменилась");
});
