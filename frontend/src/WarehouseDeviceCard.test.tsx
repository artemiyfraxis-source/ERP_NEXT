import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { MachineRow } from "./machinesApi";
import { MachinesPage } from "./MachinesPage";
import { MfpCardView } from "./WarehouseDeviceCard";
import type { LabelPrinterView, MfpView } from "./warehouseDevicesApi";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => { vi.restoreAllMocks(); });

const BASE = {
  equipment_id: null, inventory: "", pc: "DESKTOP-F40DLD9", ip: "192.168.1.50", service: "Агент ERP · печать, приборы",
  version: "2.12.0", link: { code: "ok", text: "На связи", tone: "ok" as const }, last_seen: "2026-11-20T10:00:00+03:00",
  card: false, others: "", article: "", site: "", operations: [], family: "Принтеры и МФУ", controlled: true,
};
const TSC: MachineRow = { ...BASE, key: "printer:pc:TSC MB341", kind: "printer", name: "Принтер этикеток TSC MB341", device: "TSC MB341",
  state: { text: "Принтер виден", tone: "ok" }, station: { kind: "labels" } };
const MFP: MachineRow = { ...BASE, key: "device:pc:scan:wia", kind: "device", name: "МФУ Pantum BM2300", device: "Pantum BM2300 Series Scanner",
  state: { text: "Подключён", tone: "ok" }, station: { kind: "mfp", machine_id: "pc", scanners: ["wia"], printers: ["Pantum BM2300 Series"] } };

const LABELS: LabelPrinterView = {
  now: "2026-11-20T10:00:05+03:00", online: true, template_printer: "TSC MB341",
  agent: { last_seen: "2026-11-20T10:00:03+03:00", host: "DESKTOP-F40DLD9", printer: "TSC MB341", queue: 0, last_error: null },
  jobs: [
    { id: "j1", kind: "lot", what: "ГРН 1234/2", article: "DF13-2S", name: "Разъём Hirose", warehouse: "ЦАР", lot_id: "lot-1", copies: 2,
      by: "Кладовщик", at: "2026-11-20T09:58:00+03:00", status: "printed", finished_at: "2026-11-20T09:58:05+03:00", error: "" },
    { id: "j2", kind: "sample", what: "Пробная этикетка", article: "", name: "", warehouse: "", lot_id: null, copies: 1,
      by: "Кладовщик", at: "2026-11-20T09:50:00+03:00", status: "failed", finished_at: null, error: "Нет бумаги" },
  ],
};

function mfp(overrides: Partial<MfpView> = {}): MfpView {
  return {
    pc: { id: "pc", name: "DESKTOP-F40DLD9", version: "2.12.0", last_seen: "2026-11-20T10:00:00+03:00" }, online: true,
    scanners: [{ id: "wia", name: "Pantum BM2300 Series Scanner", present: true }],
    printers: [{ name: "Pantum BM2300 Series", driver: "Pantum BM2300 Series", present: true }],
    scans: [{ id: "s1", status: "done", error: "", by: "Кладовщик", at: "2026-11-20T09:40:00+03:00", finished_at: "2026-11-20T09:40:20+03:00",
      color: "gray", dpi: 300, pages: 2, append_to: null, scanner: "wia", file: "/api/stock/devices/scans/s1/file" }],
    prints: [{ id: "p1", title: "Паспорт.pdf", source: "upload", pages: 3, copies: 2, printer: "Pantum BM2300 Series", status: "pending",
      error: "", by: "Кладовщик", at: "2026-11-20T09:45:00+03:00", finished_at: null }],
    ...overrides,
  };
}

function page(calls: { url: string; init?: RequestInit }[]) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = decodeURIComponent(String(input));
    calls.push({ url, init });
    if (url.includes("/labels/templates/") && url.includes("/samples")) return json({ samples: [], builtin: { id: "", number: "PPM.26.000002", text: "", note: "", group: "builtin", values: {}, stamp: "" } });
    if (url.includes("/labels/templates/") && !init?.method) {
      const format={template:{elements:[]},version:null,is_default:true,form:null};
      return json({kind:"lot",fields:[],current_format:"100x50",formats:{"58x30":format,"58x40":format,"100x50":format}});
    }
    if (url.endsWith("/api/stock/devices/labels")) return json(LABELS);
    if (url.endsWith("/label/prints")) return json({ prints: 1 });
    if (url.includes("/label") && init?.method === "POST") return json({ status: "queued" });
    if (url.endsWith("/api/stock/devices/mfp/pc")) return json(mfp());
    return json({ now: "2026-11-20T10:00:05+03:00", rows: [TSC, MFP], families: ["Принтеры и МФУ"] });
  });
}

it("names the warehouse devices by what they are and opens the label printer card with recent jobs and reprint", async () => {
  const calls: { url: string; init?: RequestInit }[] = [];
  page(calls);
  render(<MachinesPage />);
  const printers = await screen.findByRole("region", { name: "Принтеры и МФУ" });
  expect(within(printers).queryByText("Без номера")).toBeNull();
  expect(within(printers).getByText("МФУ Pantum BM2300")).toBeTruthy();
  fireEvent.click(within(printers).getByText("Принтер этикеток TSC MB341"));
  const card = await screen.findByRole("dialog", { name: "Принтер этикеток TSC MB341" });
  expect(await within(card).findByText("Готов")).toBeTruthy();
  expect(within(card).getByText("Нет бумаги")).toBeTruthy();
  fireEvent.click(within(card).getByRole("button", { name: "Пробная этикетка" }));
  await waitFor(() => expect(calls.some((call) => call.url.endsWith("/api/stock/labels/test") && call.init?.method === "POST")).toBe(true));
  expect(await within(card).findByText(/Пробная этикетка отправлена/)).toBeTruthy();

  expect(within(card).queryByRole("button", { name: "Ещё раз…" })).toBeNull();
  fireEvent.click(within(card).getByText("ГРН 1234/2"));
  expect(within(card).getByRole("spinbutton", { name: "Копий" })).toHaveValue(2);
  fireEvent.click(within(card).getByRole("button", { name: "Ещё раз…" }));
  expect(await screen.findByText("Напечатать ещё 2 этикетки для ГРН 1234/2? Это будет 2-я печать.")).toBeInTheDocument();
  expect(calls.some((call) => call.url.endsWith("/api/stock/batches/lot-1/label") && call.init?.method === "POST")).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Напечатать 2 этикетки" }));
  await waitFor(() => {
    const reprint = calls.find((call) => call.url.endsWith("/api/stock/batches/lot-1/label") && call.init?.method === "POST");
    expect(JSON.parse(String(reprint?.init?.body))).toEqual({
      copies: 2, idempotency_key: expect.stringMatching(/^[0-9a-f-]{36}$/), repeat: true, source: "printer" });
  });
});

it("opens the MFP card from its tile", async () => {
  page([]);
  render(<MachinesPage />);
  fireEvent.click(await screen.findByText("МФУ Pantum BM2300"));
  const card = await screen.findByRole("dialog", { name: "МФУ Pantum BM2300" });
  expect(await within(card).findByRole("button", { name: "Сканировать" })).toBeTruthy();
  expect(within(card).getByText("Печатает «Паспорт.pdf»")).toBeTruthy();
});

it("MFP: one «Сканировать» (colour, best resolution), the last scan to open, print waits for a file", async () => {
  const calls: { url: string; init?: RequestInit }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    calls.push({ url: String(input), init });
    return json({ id: "s2", status: "pending" });
  });
  const reload = vi.fn();
  render(<MfpCardView view={mfp({ prints: [] })} reload={reload} machineId="pc" />);
  expect(within(screen.getByRole("status", { name: "Состояние МФУ" })).getByText("Готово")).toBeTruthy();
  expect(screen.queryByRole("radiogroup", { name: "Цвет" })).toBeNull();
  expect(screen.queryByRole("radiogroup", { name: "Разрешение" })).toBeNull();
  expect(screen.getByText("Цветной, наибольшее разрешение сканера (до 600 dpi)")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Сканировать" }));
  await waitFor(() => expect(calls[0]?.url).toBe("/api/stock/devices/mfp/pc/scan"));
  expect(JSON.parse(String(calls[0].init?.body))).toEqual({ scanner: "wia" });
  await waitFor(() => expect(reload).toHaveBeenCalled());

  fireEvent.click(screen.getByRole("button", { name: /Добавить страницу к скану/ }));
  await waitFor(() => expect(JSON.parse(String(calls[1]?.init?.body)).append_to).toBe("s1"));

  const last = screen.getByLabelText("Последний скан");
  expect(within(last).getByRole("link", { name: "Открыть" }).getAttribute("href")).toBe("/api/stock/devices/scans/s1/file");
  expect(within(last).getByRole("link", { name: "Скачать PDF" }).getAttribute("href")).toBe("/api/stock/devices/scans/s1/file?download=1");
  const print = screen.getByRole("button", { name: "Печатать — выберите файл" }) as HTMLButtonElement;
  expect(print.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("Файл для печати"), { target: { files: [new File(["%PDF-1.4"], "Паспорт.pdf", { type: "application/pdf" })] } });
  fireEvent.click(screen.getByRole("button", { name: "Печатать" }));
  await waitFor(() => expect(calls.some((call) => call.url.startsWith("/api/stock/devices/mfp/pc/print?printer=Pantum+BM2300+Series&copies=1&idempotency_key="))).toBe(true));
  expect(calls.find((call) => call.url.includes("/print?"))?.url).toMatch(/&color=true$/);
});

it("MFP: a retry after a lost answer keeps the key, a new print after success gets a new one", async () => {
  const keys: Record<string, string[]> = { print: [], test: [], copy: [] };
  let lose = true;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    if (url.includes("/print?")) keys.print.push(new URL(url, "http://x").searchParams.get("idempotency_key") ?? "");
    if (url.endsWith("/print-test")) keys.test.push(JSON.parse(String(init?.body)).idempotency_key);
    if (url.endsWith("/scans/s1/print")) keys.copy.push(JSON.parse(String(init?.body)).idempotency_key);
    if (lose) throw new TypeError("Failed to fetch");
    return json({ id: "p2", status: "pending" });
  });
  render(<MfpCardView view={mfp({ prints: [] })} reload={() => undefined} machineId="pc" />);
  const passport = new File(["%PDF-1.4"], "Паспорт.pdf", { type: "application/pdf", lastModified: 1 });
  fireEvent.change(screen.getByLabelText("Файл для печати"), { target: { files: [passport] } });
  fireEvent.click(screen.getByRole("button", { name: "Печатать" }));
  await waitFor(() => expect(keys.print).toHaveLength(1));
  await waitFor(() => expect((screen.getByRole("button", { name: "Пробная страница" }) as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(screen.getByRole("button", { name: "Пробная страница" }));
  await waitFor(() => expect(keys.test).toHaveLength(1));
  lose = false;
  fireEvent.click(screen.getByRole("button", { name: "Печатать" }));
  await waitFor(() => expect(keys.print).toHaveLength(2));
  expect(keys.print[1]).toBe(keys.print[0]);
  expect(keys.print[0]).toMatch(/\S/);
  fireEvent.click(screen.getByRole("button", { name: "Пробная страница" }));
  await waitFor(() => expect(keys.test).toHaveLength(2));
  expect(keys.test[1]).toBe(keys.test[0]);
  fireEvent.click(screen.getByRole("button", { name: "Пробная страница" }));
  await waitFor(() => expect(keys.test).toHaveLength(3));
  expect(keys.test[2]).not.toBe(keys.test[1]);

  fireEvent.click(screen.getByRole("button", { name: "Напечатать копию" }));
  await waitFor(() => expect(keys.copy).toHaveLength(1));
  fireEvent.click(await screen.findByRole("button", { name: "Напечатать копию" }));
  await waitFor(() => expect(keys.copy).toHaveLength(2));
  expect(keys.copy[1]).not.toBe(keys.copy[0]);
});

it("MFP: an old agent says what to update, and no link stops both actions", () => {
  const { rerender } = render(<MfpCardView view={mfp({ printers: [], prints: [], pc: { id: "pc", name: "DESKTOP-F40DLD9", version: "2.11.1", last_seen: null } })}
    reload={() => undefined} machineId="pc" />);
  expect(screen.getByText("Готово к скану · печать не настроена")).toBeTruthy();
  expect(screen.getByText("Обновите агент ERP на ПК DESKTOP-F40DLD9 до 2.12.0 — тогда ERP увидит принтер МФУ")).toBeTruthy();
  expect(screen.getByText("Печатать нельзя: принтер МФУ не найден")).toBeTruthy();
  rerender(<MfpCardView view={mfp({ online: false })} reload={() => undefined} machineId="pc" />);
  expect(screen.getByText("Нет связи с ПК").className).toContain("tone-danger");
  expect((screen.getByRole("button", { name: "Сканировать" }) as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByText("Сканировать нельзя: нет связи с ПК")).toBeTruthy();
});

it("the printer card shows what it prints; a tile or the old template link opens «Шаблоны этикеток», which guards its drafts", async () => {
  window.history.replaceState({}, "", "/?section=machines&printer=labels&templates=1&label_kind=intake");
  const calls: { url: string; init?: RequestInit }[] = []; page(calls);
  render(<MachinesPage />);
  const card = within(await screen.findByRole("dialog", { name: "Принтер этикеток TSC MB341" }));
  const tiles = within(await card.findByRole("region", { name: "Печатает по шаблонам" }));
  expect(tiles.getByRole("button", { name: "Партия склада (ГРН) — открыть в редакторе" }).querySelector("img"))
    .toHaveAttribute("src", "/api/stock/labels/templates/lot/58x30/sample.png?category=PPM&printer_name=TSC+MB341");
  expect(tiles.getByRole("button", { name: "СИ и принадлежности — открыть в редакторе" }).querySelector("img"))
    .toHaveAttribute("src", "/api/stock/labels/templates/instrument/58x30/sample.png");
  expect(card.getByLabelText("Подключение")).toHaveTextContent("Подключение: ПК DESKTOP-F40DLD9 · очередь Windows «TSC MB341»");
  // The old link «…&templates=1&label_kind=intake» opens the editor on the ГП label, FRX, of the printer's profile.
  const editor = within(await screen.findByRole("dialog", { name: "Шаблоны этикеток" }));
  await waitFor(() => expect(calls.some((call) => call.url.includes("/labels/templates/intake?category=FRX&printer_name=TSC+MB341"))).toBe(true));
  fireEvent.click(await editor.findByRole("button", { name: "Текст" }));
  fireEvent.click(editor.getByRole("button", { name: "Закрыть" }));
  expect(await screen.findByRole("dialog", { name: "Несохранённый шаблон" })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть без сохранения" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Шаблоны этикеток" })).toBeNull());
  // Closed: the thumbnails are drawn again (the saved templates may have changed), and «Настройки печати» from the
  // editor has no link that would reload the page under its drafts.
  expect(tiles.getByRole("button", { name: "Партия склада (ГРН) — открыть в редакторе" }).querySelector("img")?.getAttribute("src")).toMatch(/&v=1$/);
  fireEvent.click(tiles.getByRole("button", { name: "СИ и принадлежности — открыть в редакторе" }));
  await screen.findByRole("dialog", { name: "Шаблоны этикеток" });
  await waitFor(() => expect(calls.some((call) => call.url.endsWith("/labels/templates/instrument"))).toBe(true));
  window.history.replaceState({}, "", "/");
});

it("MFP: the printer is chosen for the ОТК passports and to print them right after the measurement", async () => {
  const calls: { url: string; init?: RequestInit }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    calls.push({ url: String(input), init });
    return json({ passport_printer: null });
  });
  const reload = vi.fn();
  const canon = { printers: [{ name: "Canon iR C3326", driver: "Canon Generic Plus UFR II", present: true }], scanners: [], prints: [] };
  const { rerender } = render(<MfpCardView view={mfp(canon)} reload={reload} machineId="pc" />);
  const auto = screen.getByRole("checkbox", { name: "Печатать паспорт сразу после замера" }) as HTMLInputElement;
  expect(auto.disabled).toBe(true);
  fireEvent.click(screen.getByRole("checkbox", { name: /Печатать паспорта ОТК на «Canon iR C3326»/ }));
  await waitFor(() => expect(calls[0]?.url).toBe("/api/stock/devices/mfp/pc/passport-printer"));
  expect(calls[0].init?.method).toBe("PUT");
  expect(JSON.parse(String(calls[0].init?.body))).toEqual({ printer: "Canon iR C3326", auto_print: true });

  rerender(<MfpCardView view={mfp({ ...canon, passport_printer: { machine_id: "pc", pc: "DESKTOP-PTA57QF", printer: "Canon iR C3326",
    auto_print: true, online: true } })} reload={reload} machineId="pc" />);
  expect((screen.getByRole("checkbox", { name: "Печатать паспорт сразу после замера" }) as HTMLInputElement).checked).toBe(true);
  fireEvent.click(screen.getByRole("checkbox", { name: "Печатать паспорт сразу после замера" }));
  await waitFor(() => expect(JSON.parse(String(calls[1]?.init?.body))).toEqual({ printer: "Canon iR C3326", auto_print: false }));

  rerender(<MfpCardView view={mfp({ passport_printer: { machine_id: "other", pc: "DESKTOP-PTA57QF", printer: "Canon iR C3326",
    auto_print: true, online: true } })} reload={reload} machineId="pc" />);
  expect(screen.getByText("Сейчас паспорта печатает «Canon iR C3326» на ПК DESKTOP-PTA57QF")).toBeTruthy();
});

it("MFP: print «Цветная / Ч/б» — colour by default, the choice goes to every print and is remembered for the PC", async () => {
  window.localStorage.removeItem("mfp-print-color:pc");
  const calls: { url: string; init?: RequestInit }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    calls.push({ url: String(input), init });
    return json({ id: "p2", status: "pending" });
  });
  const { unmount } = render(<MfpCardView view={mfp({ prints: [] })} reload={() => undefined} machineId="pc" />);
  expect(screen.getByRole("radio", { name: "Цветная" }).getAttribute("aria-checked")).toBe("true");
  fireEvent.click(screen.getByRole("radio", { name: "Ч/б" }));
  fireEvent.click(screen.getByRole("button", { name: "Пробная страница" }));
  await waitFor(() => expect(calls.some((call) => call.url.endsWith("/print-test"))).toBe(true));
  expect(JSON.parse(String(calls.find((call) => call.url.endsWith("/print-test"))?.init?.body)).color).toBe(false);
  fireEvent.click(screen.getByRole("button", { name: "Напечатать копию" }));
  await waitFor(() => expect(calls.some((call) => call.url.endsWith("/scans/s1/print"))).toBe(true));
  expect(JSON.parse(String(calls.find((call) => call.url.endsWith("/scans/s1/print"))?.init?.body)).color).toBe(false);
  unmount();
  render(<MfpCardView view={mfp({ prints: [{ id: "p9", title: "Акт.pdf", source: "upload", color: false, pages: 1, copies: 1,
    printer: "Pantum BM2300 Series", status: "spooled", error: "", by: "Кладовщик", at: "2026-11-20T09:45:00+03:00", finished_at: null }] })}
    reload={() => undefined} machineId="pc" />);
  expect(screen.getByRole("radio", { name: "Ч/б" }).getAttribute("aria-checked")).toBe("true");
  expect(screen.getByText(/· ч\/б/)).toBeTruthy();
  window.localStorage.removeItem("mfp-print-color:pc");
});

it("МФУ: one Canon under two queues prints to the vendor-driver queue, the alias is only named", async () => {
  const urls: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => { urls.push(decodeURIComponent(String(input))); return json({ id: "p3", status: "pending" }); });
  render(<MfpCardView view={mfp({ prints: [], printers: [
    { name: "Canon iR C3326 UFR II", driver: "Microsoft IPP Class Driver", present: true, alias: true },
    { name: "Canon iR C3326 (UFR II)", driver: "Canon Generic Plus UFR II", present: true, alias: false }] })} reload={() => undefined} machineId="pc" />);
  fireEvent.change(screen.getByLabelText("Файл для печати"), { target: { files: [new File(["%PDF-1.4"], "a.pdf", { type: "application/pdf" })] } });
  fireEvent.click(screen.getByRole("button", { name: "Печатать" }));
  await waitFor(() => expect(urls.some((url) => url.includes("/print?"))).toBe(true));
  expect(urls.find((url) => url.includes("/print?"))).toContain("printer=Canon+iR+C3326+(UFR+II)");
  expect(screen.getByText(/Canon iR C3326 UFR II · Microsoft IPP Class Driver \(та же очередь другого драйвера\)/)).toBeTruthy();
});

// ПК ОТК, 04.12.2026: очередь Windows «Canon iR C3326 (UFR II)» осталась, а МФУ хаб потерял на дни (агент 2.15.1).
const CANON = { name: "Canon iR C3326 (UFR II)", driver: "Canon Generic Plus UFR II", present: true };
const statusTitle = () => screen.getByRole("status", { name: "Состояние МФУ" }).querySelector("strong")?.textContent;
const sent = (id: string, inQueue?: boolean): MfpView["prints"][number] => ({ id, title: `Каталог ${id}.pdf`, source: "upload", pages: 44,
  copies: 1, printer: CANON.name, status: "spooled", error: "", by: "ОТК", at: "2026-12-04T09:00:00+03:00",
  finished_at: "2026-12-04T09:00:05+03:00", ...(inQueue === undefined ? {} : { in_pc_queue: inQueue }) });

it("МФУ не подключено к ПК: важнее «Сканер МФУ не найден», задания — «Ждёт в очереди ПК»", () => {
  const { container } = render(<MfpCardView view={mfp({
    scanners: [{ id: "wia", name: "Canon iR C3326 Scanner", present: false }],
    printers: [{ ...CANON, connected: false }], prints: [sent("a", true), sent("b", false)] })} reload={() => undefined} machineId="pc" />);
  const strip = screen.getByRole("status", { name: "Состояние МФУ" });
  expect(within(strip).getByText("МФУ не подключено к ПК").className).toContain("tone-danger");
  expect(within(strip).getByText("Windows не видит МФУ по USB — проверьте питание МФУ и кабель (лучше прямо в ПК, без хаба). "
    + "Задания ждут в очереди ПК и напечатаются после подключения · в очереди: 1")).toBeTruthy();
  expect(screen.queryByText("Сканер МФУ не найден")).toBeNull();
  const rows = within(screen.getByRole("region", { name: "Последние задания печати" })).getAllByRole("row");
  expect(within(rows[1]).getByText("Ждёт в очереди ПК").className).toContain("tone-warn");
  expect(within(rows[2]).getByText("Отправлено на МФУ").className).toContain("tone-ok");
  const facts = container.querySelector(".machine-connection") as HTMLElement;
  expect(within(facts).getByText("МФУ по USB").nextElementSibling?.textContent).toBe("не подключено");
});

it("МФУ не подключено: идёт скан или печать — показывается работа; без заданий в очереди — без счётчика", () => {
  const { rerender } = render(<MfpCardView view={mfp({ printers: [{ ...CANON, connected: false }] })} reload={() => undefined} machineId="pc" />);
  expect(screen.getByText("Печатает «Паспорт.pdf»")).toBeTruthy();
  rerender(<MfpCardView view={mfp({ printers: [{ ...CANON, connected: false }], prints: [sent("c")] })} reload={() => undefined} machineId="pc" />);
  expect(screen.getByText("МФУ не подключено к ПК")).toBeTruthy();
  expect(screen.getByText(/напечатаются после подключения$/)).toBeTruthy();
  expect(screen.getByText("Отправлено на МФУ")).toBeTruthy();
});

it("МФУ на USB подключено или неизвестно (старый агент, сеть): прежние «Готово» и «Отправлено на МФУ»", () => {
  const { container, rerender } = render(<MfpCardView view={mfp({ printers: [{ ...CANON, connected: true }], prints: [sent("d", false)] })}
    reload={() => undefined} machineId="pc" />);
  expect(statusTitle()).toBe("Готово");
  expect(screen.getByText("Отправлено на МФУ")).toBeTruthy();
  const facts = () => container.querySelector(".machine-connection") as HTMLElement;
  expect(within(facts()).getByText("МФУ по USB").nextElementSibling?.textContent).toBe("подключено");
  rerender(<MfpCardView view={mfp({ printers: [{ ...CANON, connected: null }], prints: [sent("e")] })} reload={() => undefined} machineId="pc" />);
  expect(statusTitle()).toBe("Готово");
  expect(within(facts()).queryByText("МФУ по USB")).toBeNull();
  // Другая очередь того же аппарата (не та, что печатает) не решает состояние.
  rerender(<MfpCardView view={mfp({ printers: [{ ...CANON, name: "Canon IPP", connected: false, alias: true }, { ...CANON, connected: null }],
    prints: [] })} reload={() => undefined} machineId="pc" />);
  expect(statusTitle()).toBe("Готово");
});

it("МФУ Canon: «Подключить МФУ к Windows» скачивает установщик; у другого МФУ кнопки нет", () => {
  const { rerender } = render(<MfpCardView view={mfp({ printers: [CANON] })} reload={() => undefined} machineId="pc" />);
  const link = screen.getByRole("link", { name: "Подключить МФУ к Windows" }) as HTMLAnchorElement;
  expect(link.getAttribute("href")).toBe("/mfp/install-canon-ir-c3326.cmd");
  expect(link.getAttribute("download")).toBe("Подключить МФУ Canon.cmd");
  rerender(<MfpCardView view={mfp({ printers: [{ name: "Pantum -Printer", driver: "Pantum BM2300W Series", present: true }] })}
    reload={() => undefined} machineId="pc" />);
  expect(screen.queryByRole("link", { name: "Подключить МФУ к Windows" })).toBeNull();
});

it("МФУ: «С двух сторон» есть от двух страниц и включён, у одной страницы его нет; выбор уходит в запрос", async () => {
  const urls: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => { urls.push(decodeURIComponent(String(input))); return json({ id: "p4", status: "pending" }); });
  render(<MfpCardView view={mfp({ prints: [] })} reload={() => undefined} machineId="pc" />);
  const pick = (file: File) => fireEvent.change(screen.getByLabelText("Файл для печати"), { target: { files: [file] } });
  pick(new File(["<< /Type /Pages /Kids [3 0 R] /Count 3 >>"], "Паспорт.pdf", { type: "application/pdf" }));
  const mine = () => document.querySelector<HTMLInputElement>("input[name=mfp-duplex]");
  await waitFor(() => expect(mine()).not.toBeNull());
  const box = mine()!;
  expect(box.checked).toBe(true);
  fireEvent.click(box);
  fireEvent.click(screen.getByRole("button", { name: "Печатать" }));
  await waitFor(() => expect(urls.some((url) => url.includes("/print?"))).toBe(true));
  expect(urls.find((url) => url.includes("/print?"))).toContain("duplex=false");
  pick(new File(["x"], "Фото.png", { type: "image/png" }));
  await waitFor(() => expect(mine()).toBeNull());
});

it("МФУ: список заданий называет двустороннюю печать, паспорт — как раньше", () => {
  const job = (id: string, source: "upload" | "passport", duplex: boolean) => ({ id, title: `${id}.pdf`, source, duplex, pages: 2, copies: 1,
    printer: "Pantum BM2300 Series", status: "spooled" as const, error: "", by: "Кладовщик", at: "2026-11-20T09:45:00+03:00", finished_at: null });
  render(<MfpCardView view={mfp({ prints: [job("a", "upload", true), job("b", "upload", false), job("c", "passport", true)] })}
    reload={() => undefined} machineId="pc" />);
  expect(screen.getAllByText(/· двусторонняя/)).toHaveLength(1);
  expect(screen.getByText(/паспорт ОТК, двусторонний/)).toBeTruthy();
});
