import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { useState } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { hasUnsaved } from "./EditSection";
import { IntakeShipmentInfo } from "./IntakeShipmentInfo";
import type { DispatchShipment } from "./productionIntakeApi";
import { UpdReadingsProvider, usePageUpdReadings, type Landed } from "./updReadings";

/* Файл УПД читается минутами: окно, из которого его загрузили, могут закрыть раньше. Прочитанное ложится в отправку один раз, чужую
   правку без вопроса не заменяет, а после ухода со страницы не делается ничего. */

const base = {
  id: "s1", number: "ОТГ-1", version: 3, created_at: "2026-11-20", status: "Упакована", customer: "Заказчик", receiver: "Организация", shipping_point: "Москва", contact: "", phone: "+7 900",
  terms: "ДОСТАВКА ТК", carrier: "СДЭК", deadline: null, upd_type: "БУМАГА", upd_number: "", upd_date: null, upd_url: "", pl_number: "PL1", dn_number: "DN1", track_number: "", packed_at: "2026-11-20",
  shipped_at: null, manager: "", note: "", tk_note: "", places: 1, weight: "", boxes: [], lines: [], inherited: [], missing_data: [], missing_ship: ["№ УПД", "файл УПД"],
} as unknown as DispatchShipment;
type Call = { path: string; body: Record<string, unknown> };
let calls: Call[];
/** Прочитано ли уже; какой стала отправка на сервере; что ответит запись. */
let read: "" | "done" | "failed"; let onServer: DispatchShipment; let apply: (body: Record<string, unknown>) => unknown;
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
const landed = vi.fn<(id: string, landed: Landed) => void>();
const job = () => ({ id: "j1", status: read || "recognising", error: read === "failed" ? "не читается" : "", ...(read === "done" ? { result: { scan_file: "scan.pdf", recognised: { upd_number: "498", upd_date: "2026-11-28", invoice_number: "" } } } : {}) });

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  calls = []; read = ""; onServer = base; landed.mockClear();
  apply = () => ({ status: "applied", invoice: "", shipment: { ...onServer, version: onServer.version + 1, upd_number: "498", upd_url: "/f/1" } });
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input), body = typeof init?.body === "string" ? JSON.parse(init.body) : {};
    calls.push({ path, body });
    if (path.startsWith("/api/shipping/shipments?shipment=")) return json({ shipments: [onServer] });
    if (path.endsWith("/upd-scan/file") || path.includes("/upd-scan/jobs/")) return json(job());
    if (path.endsWith("/upd-scan/merge")) return json({ ...job(), id: "m1" });
    if (path.endsWith("/upd-scan/apply")) return json(apply(body));
    if (path.endsWith("/upd-files")) return json({ shipment: { ...onServer, version: onServer.version + 1, upd_url: "/f/2" } });
    return json({});
  }));
});
afterEach(() => { cleanup(); vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

let setCard: (open: boolean) => void;
function Page({ shipments = [base] }: { shipments?: DispatchShipment[] }) {
  const [open, setOpen] = useState(true);
  setCard = setOpen;
  const [readings, question] = usePageUpdReadings({ onShipment: () => undefined, report: (shipment, outcome) => { landed(shipment.id, outcome); } });
  return <UpdReadingsProvider value={readings}>{open && shipments.map((shipment) => <IntakeShipmentInfo key={shipment.id} shipment={shipment} rights={{ canEdit: true, canHistory: false }} pl="" dn=""
    onShipment={() => undefined} onHistory={() => undefined} onConflict={() => undefined} />)}{question}</UpdReadingsProvider>;
}
const pdf = (name = "upd.pdf") => new File(["%PDF"], name, { type: "application/pdf" });
const choose = (...files: File[]) => fireEvent.change(screen.getByLabelText("Файл УПД PL1"), { target: { files } });
const count = (part: string) => calls.filter((call) => call.path.includes(part)).length;
const pass = (ms = 1600) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });
/** Загрузили файл и закрыли карточку, пока он читается. */
const chooseAndClose = async (...files: File[]) => {
  choose(...(files.length ? files : [pdf()]));
  await waitFor(() => expect(count("/upd-scan/file")).toBe(1));
  await pass(10);
  act(() => setCard(false));
};
const button = () => screen.getByRole("button", { name: "Загрузить файл УПД PL1" });

it("карточку закрыли, пока файл читается: прочитанное ложится поверх нынешней отправки один раз, итог говорит страница", async () => {
  render(<Page />);
  await chooseAndClose();
  onServer = { ...base, version: 7, phone: "+7 901" } as DispatchShipment;  // за это время правили другое поле
  await pass(); expect(count("/upd-scan/apply")).toBe(0);
  read = "done"; await pass();
  await waitFor(() => expect(landed).toHaveBeenCalledTimes(1));
  expect(calls.filter((call) => call.path.endsWith("/apply")).map((call) => call.body)).toEqual([expect.objectContaining({ version: 7, scan_file: "scan.pdf", upd_number: "498", seen: { upd_type: "БУМАГА", upd_number: "", upd_date: null, upd_url: "" } })]);
  expect(landed.mock.calls[0]).toEqual(["s1", { result: expect.objectContaining({ recognised: true, fresh: true, number: "498" }) }]);
  await pass(300_000);
  expect(count("/upd-scan/apply")).toBe(1);
  expect(landed).toHaveBeenCalledTimes(1);
});

it("карточку закрыли и открыли снова: файл всё ещё читается, второй раз его не загрузить", async () => {
  render(<Page />);
  await chooseAndClose();
  act(() => setCard(true));
  expect(button()).toBeDisabled();
  expect(button()).toHaveTextContent("Распознаём…");
  read = "done"; await pass();
  await waitFor(() => expect(button()).toBeEnabled());
  expect(landed).toHaveBeenCalledTimes(1);  // спросило то окно, которого уже нет: говорит страница
});

it.each([["Отмена", 1], ["Заменить", 2]] as const)("пока читали, № и файл внесли на другом ПК: «было → станет», ответ «%s»", async (answer, writes) => {
  apply = (body) => body.agreed ? { status: "applied", invoice: "", shipment: { ...onServer, version: 9 } }
    : { status: "held", changes: [{ field: "number", before: "У-7", after: "498", changed: true, by: "Ульяна", at: null }] };
  render(<Page />);
  await chooseAndClose();
  onServer = { ...base, version: 8, upd_number: "У-7" } as DispatchShipment;
  read = "done"; await pass();
  const dialog = await screen.findByRole("dialog", { name: "Заменить то, что внесли, пока читался файл УПД?" });
  expect(dialog).toHaveTextContent("PL1");
  expect(dialog).toHaveTextContent("№: У-7 → 498 · изменено, последняя правка — Ульяна");
  expect(landed).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole("button", { name: answer }));
  await waitFor(() => expect(landed).toHaveBeenCalledTimes(1));
  expect(count("/upd-scan/apply")).toBe(writes);
  expect(calls.filter((call) => call.path.endsWith("/apply")).some((call) => call.body.agreed)).toBe(answer === "Заменить");
  if (answer === "Отмена") expect(landed.mock.calls[0][1].error).toMatch(/остались как есть/);
});

it.each(["пока читается", "пока стоит вопрос"])("со страницы ушли, %s: ни запросов, ни записи, ни строки", async (when) => {
  apply = () => ({ status: "held", changes: [{ field: "number", before: "У-7", after: "498", changed: true, by: "", at: null }] });
  const view = render(<Page />);
  await chooseAndClose();
  if (when === "пока стоит вопрос") { read = "done"; await pass(); await screen.findByRole("dialog"); }
  view.unmount();
  const before = calls.length;
  read = "done";
  await pass(300_000);
  expect(calls.length).toBe(before);
  expect(landed).not.toHaveBeenCalled();
});

it("ушли со страницы, а карточка открыта: готовое чтение никто не спрашивает и не пишет", async () => {
  const view = render(<Page />);
  choose(pdf());
  await waitFor(() => expect(count("/upd-scan/file")).toBe(1));
  read = "done";
  await pass(1000);  // до следующего вопроса серверу ещё полсекунды
  view.unmount();
  await pass(5000);
  expect(count("/upd-scan/apply")).toBe(0);
  expect(count("/upd-files")).toBe(0);
});

it("пока файл читается, уход со страницы — несохранённое; закрыть карточку это не мешает", async () => {
  render(<Page />);
  await chooseAndClose();
  expect(hasUnsaved()).toBe(true);
  expect(hasUnsaved("s1")).toBe(false);
  expect(hasUnsaved("")).toBe(false);
  read = "done"; await pass();
  await waitFor(() => expect(hasUnsaved()).toBe(false));
});

it.each([[false, 1], [true, 0]] as const)("не прочиталось, карточки нет; другой файл в отправке уже есть: %s", async (other, attached) => {
  render(<Page />);
  await chooseAndClose();
  onServer = { ...base, version: 6, upd_url: other ? "/f/чужой" : "" } as DispatchShipment;
  read = "failed"; await pass();
  await waitFor(() => expect(landed).toHaveBeenCalledTimes(1));
  expect(count("/upd-files")).toBe(attached);
  if (other) expect(landed.mock.calls[0][1].error).toMatch(/в отправке уже другой файл/);
  else expect(calls.find((call) => call.path.endsWith("/upd-files"))!.body).toMatchObject({ shipment_id: "s1", version: 6 });
});

it("листы: карточку закрыли на чтении первого — склеиваются и ложатся целым документом; ушли со страницы — не склеиваются", async () => {
  for (const leave of [false, true]) {
    calls = []; read = ""; landed.mockClear();
    const view = render(<Page />);
    await chooseAndClose(pdf("1.pdf"), pdf("2.pdf"));
    if (leave) view.unmount();
    read = "done";
    await pass(20_000);
    expect(count("/upd-scan/merge")).toBe(leave ? 0 : 1);
    expect(count("/upd-scan/apply")).toBe(leave ? 0 : 1);
    expect(landed).toHaveBeenCalledTimes(leave ? 0 : 1);
    cleanup();
  }
});

it("карточка на экране — всё как раньше: отвечает она, странице сказать нечего", async () => {
  read = "done";
  render(<Page />);
  choose(pdf());
  await waitFor(() => expect(count("/upd-scan/apply")).toBe(1));
  expect(calls.find((call) => call.path.endsWith("/apply"))!.body).toEqual({ version: 3, scan_file: "scan.pdf", upd_number: "498", upd_date: "2026-11-28", invoice_number: "", number: "replace" });
  await waitFor(() => expect(button()).toBeEnabled());
  expect(landed).not.toHaveBeenCalled();
});
