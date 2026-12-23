import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AnalyserCard, arinstStatus } from "./AnalyserCard";
import type { MachineRow } from "./machinesApi";
import { MachinesPage } from "./MachinesPage";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const PLANAR: MachineRow = {
  key: "device:instrument:si2", kind: "device", equipment_id: null, inventory: "СИ.002", name: "Анализатор цепей векторный", pc: "DESKTOP-PTA57QF",
  ip: "192.168.1.121", service: "Агент ERP · приборы", version: "2.11.1", link: { code: "ok", text: "Подключён", tone: "ok" },
  last_seen: "2026-11-20T10:00:00+01:00", device: "Planar, S50180, 26030095, 26.2.2/2", state: { text: "Подключён", tone: "ok" },
  card: false, others: "DESKTOP-5O46RH6 — не найден", article: "S50180", site: "", operations: [], family: "Анализаторы цепей",
  controlled: true, vna: "s2vna", instrument_id: "si-002",
};
const ARINST: MachineRow = {
  ...PLANAR, key: "device:instrument:si1", inventory: "СИ.001", name: "Arinst VNA-DL 1–8800 МГц", device: "Arinst VNA-DL",
  state: { text: "Не найден", tone: "warn" }, others: "", article: "VNA-DL", vna: "arinst", instrument_id: "si-001",
};
const BENCH = {
  device: { pc_name: "DESKTOP-PTA57QF", agent_online: true, agent_version: "2.11.1", instrument_number: "СИ.002", instrument_id: "si-002",
    model: "Planar S50180", serial: "26030095", s2vna_ready: true, warmup_min: 60, temperatures: null, acm: null, refusal: null, read_at: null },
  calibration: { valid: false, calibrated_at: null, valid_until: null, reason: "Калибровки нет", temperatures: null }, due: [], session: null,
};
const FILE = { id: "job-1", file_name: "Кабель 001.s1p", source: "arinst", finished_at: "2026-11-20T09:58:00+01:00", pc: "DESKTOP-PTA57QF",
  capture_settings: { points: 1001, start_hz: 1e6, stop_hz: 8.8e9 } };

const HISTORY = [
  { id: "m2", measured_at: "2026-11-27T09:44:00+00:00", factory_number: "FRX.831К.КБ1.3", serial_number: "ПЗ-0412-0003", product: "Кабельная сборка SMA RG58", item: "КБ1",
    project: "831К.", task_number: "ПЗ-0412", position: 3, attempt: 2, verdict: "pass", max_vswr: 1.27, max_vswr_mhz: 11820, norm_vswr_max: 1.99, operator: "Иванов И." },
  { id: "m1", measured_at: "2026-11-26T20:30:00+00:00", factory_number: null, serial_number: "ПЗ-0411-0001", product: "Кабель", item: "КБ2",
    project: "708К.", task_number: "ПЗ-0411", position: 1, attempt: 1, verdict: "fail", max_vswr: 2.4, max_vswr_mhz: 900, norm_vswr_max: 1.99, operator: "Петров П." },
];

function serve(calls: string[], { captures = [FILE] as unknown[], bench = BENCH as unknown } = {}) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = decodeURIComponent(String(input));
    calls.push(`${init?.method ?? "GET"} ${url}`);
    if (url === "/api/production/vna-bench/state") return json(bench);
    if (url === "/api/production/vna-bench/state?instrument_id=si-001") return json({
      source: "arinst", device: { instrument_id: "si-001", control_ready: true, supported_ops: ["connect", "close"],
        reason: null, license: { state: "not_required", message: "Связь: протокол ArinstVL" } },
      profile: null, calibration: { valid: false, status: "required" }, acceptance: { eligible: false, message: "Не введён в эксплуатацию" }, session: null, latest_trace: null,
    });
    if (url.startsWith("/api/production/vna-bench/history")) return json({ truncated: false, rows: HISTORY });
    if (url === "/api/production/vna-bench/resolve") return json({ candidates: [] });
    if (url.startsWith("/api/production/vna-bench/screens")) return json({ screens: [] });
    if (url === "/api/production/instruments") return json({ instruments: [] });
    if (url.startsWith("/api/stock/vna/jobs?")) return json({ captures });
    if (url === "/api/stock/vna/jobs" && init?.method === "POST") {
      return json({ id: "job-2", status: "done", error: "", vna: { name: "Arinst VNA-DL" }, source: "arinst", file_name: "Кабель 002.s1p",
        instrument_id: "si-001", capture_settings: null, agent: { id: "otk", pc: "DESKTOP-PTA57QF", version: "2.11.1", vna: null } });
    }
    return json({ now: "2026-11-20T10:00:02+01:00", rows: [PLANAR, ARINST], families: ["Анализаторы цепей"] });
  });
}

beforeEach(() => window.history.replaceState({}, "", "/?section=machines"));
afterEach(() => vi.restoreAllMocks());

it("opens the VNA workplace in the Planar card, keeps the passport folded in «Подключение» and the link in the address", async () => {
  const calls: string[] = [];
  serve(calls);
  render(<MachinesPage canQuality />);
  fireEvent.click(await screen.findByText("СИ.002"));
  const card = await screen.findByRole("dialog", { name: /СИ\.002/ });
  expect(await within(card).findByRole("heading", { name: "ВАЦ СИ.002 Planar S50180" })).toBeTruthy();
  expect(within(card).getByRole("button", { name: "Открыть сеанс" })).toBeEnabled();
  // Владелец 04.12.2026: шапка рабочего места одна — «скан · Журнал замеров · ⋯ · Закрыть»; подключение — «··· → Справка».
  expect(within(card).queryByRole("tab")).toBeNull();
  expect(card.querySelector(".machine-card-head")).toBeNull();
  const head = card.querySelector(".vb-top")!;
  expect(within(head as HTMLElement).getByRole("button", { name: "Журнал замеров" })).toBeTruthy();
  expect(screen.queryByRole("dialog", { name: "Подключение ВАЦ" })).toBeNull();
  fireEvent.click(within(card).getByRole("button", { name: "Справка: подключение и прибор" }));
  const connection = await screen.findByRole("dialog", { name: "Подключение ВАЦ" });
  expect(within(connection).getByText("Калибровки нет")).toBeTruthy();
  expect(within(connection).getByText("Planar, S50180, 26030095, 26.2.2/2")).toBeTruthy();
  expect(within(connection).queryByText("DESKTOP-5O46RH6 — не найден")).toBeNull();
  expect(new URLSearchParams(window.location.search).get("tab")).toBe("vna");
  fireEvent.click(within(connection).getByRole("button", { name: "Закрыть" }));
  fireEvent.click(within(head as HTMLElement).getByRole("button", { name: "Закрыть" }));
  expect(new URLSearchParams(window.location.search).get("tab")).toBeNull();
});

it.each([true, false])("header and connection use the bound agent when its online state is %s", async (online) => {
  serve([], { bench: { ...BENCH, device: { ...BENCH.device, pc_name: "DESKTOP-5O46RH6", bound_pc: "DESKTOP-5O46RH6",
    agent_online: online, agent_version: "2.12.0", agent_ip: "192.168.1.99", vna_online: false, serial: null, s2vna_ready: null,
    last_seen_pc: "DESKTOP-PTA57QF", last_seen_at: "2026-11-20T16:09:00+01:00",
    refusal: { code: online ? "vna_not_connected" : "agent_offline", message: "ВАЦ не подключён. Последний раз виден на DESKTOP-PTA57QF. Включите ВАЦ, подключите USB и запустите S2VNA." },
  } } });
  render(<AnalyserCard row={PLANAR} benchNumber="СИ.002" canQuality close={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: "Справка: подключение и прибор" }));
  const connection = await screen.findByRole("dialog", { name: "Подключение ВАЦ" });
  expect(within(connection).getByText(online ? "Агент на связи" : "Агент не на связи")).toBeTruthy();
  expect(within(connection).getByText("2.12.0")).toBeTruthy();
  expect(within(connection).getAllByText("DESKTOP-5O46RH6").length).toBeGreaterThan(0);
  expect(within(connection).getByText("192.168.1.99")).toBeTruthy();
  expect(within(connection).getByText(/Последний раз ВАЦ виден .* на DESKTOP-PTA57QF/)).toBeTruthy();
  expect(within(connection).queryByText("192.168.1.121")).toBeNull();
});

it("an old «ОТК → ВАЦ» bookmark opens the analyser card the workplace drives", async () => {
  window.history.replaceState({}, "", "/?section=machines&tab=vna");
  serve([]);
  render(<MachinesPage canQuality />);
  const card = await screen.findByRole("dialog", { name: /СИ\.002/ });
  expect(await within(card).findByRole("heading", { name: "ВАЦ СИ.002 Planar S50180" })).toBeTruthy();
});

it("without ОТК on edit the Planar card says who runs the workplace and never asks the bench", async () => {
  const calls: string[] = [];
  serve(calls);
  render(<MachinesPage />);
  fireEvent.click(await screen.findByText("СИ.002"));
  const card = await screen.findByRole("dialog", { name: /СИ\.002/ });
  expect(within(card).getByText("Рабочее место ВАЦ открыто сотрудникам с «ОТК» на правку.")).toBeTruthy();
  expect(calls.some((call) => call.includes("/vna-bench/"))).toBe(false);
});

it("the Arinst card says why it is not found, takes the newest ArinstVL file with its own result and lists the last files", async () => {
  const calls: string[] = [];
  serve(calls);
  render(<MachinesPage canQuality />);
  fireEvent.click(await screen.findByText("СИ.001"));
  const card = await screen.findByRole("dialog", { name: /СИ\.001/ });
  expect(within(card).getByRole("tab", { name: "Управление через ERP" })).toHaveAttribute("aria-selected", "true");
  fireEvent.click(within(card).getByRole("tab", { name: "Файл из ArinstVL" }));
  expect(within(card).getByText(/Не найден: на DESKTOP-PTA57QF ArinstVL не запущена/)).toBeTruthy();
  const table = await within(card).findByRole("table", { name: "Последние файлы Arinst" });
  expect(within(table).getByText("Кабель 001.s1p")).toBeTruthy();
  expect(within(table).getByText("1–8 800 МГц")).toBeTruthy();
  expect(within(card).queryByText("Калибровки нет")).toBeNull();  // no Planar workplace on the Arinst
  fireEvent.click(within(card).getByRole("button", { name: "Забрать файл из ArinstVL" }));
  expect(await within(card).findByText(/Получен .*: Кабель 002\.s1p/)).toBeTruthy();
  expect(calls).toContain("POST /api/stock/vna/jobs");
  await waitFor(() => expect(calls.filter((call) => call.startsWith("GET /api/stock/vna/jobs?instrument_id=si-001"))).toHaveLength(2));
});

it("names the Arinst state in operator words from what the agent reports", () => {
  expect(arinstStatus({ ...ARINST, state: { text: "Подключён", tone: "ok" } }).tone).toBe("tone-ok");
  expect(arinstStatus({ ...ARINST, link: { code: "stale", text: "Нет связи с ПК", tone: "danger" } }))
    .toEqual({ text: "Нет связи с агентом на DESKTOP-PTA57QF (Нет связи с ПК)", tone: "tone-danger" });
  expect(arinstStatus({ ...ARINST, state: { text: "Установлена программа", tone: "warn" }, version: "2.9.2" }).text)
    .toContain("агент 2.9.2 старый");
});

it("selects the registered Arinst workplace and moves between fallback tabs using the keyboard", async () => {
  const calls: string[] = []; serve(calls);
  render(<AnalyserCard row={ARINST} benchNumber="СИ.002" canQuality close={() => {}} />);
  expect(await screen.findByText("Связь: протокол ArinstVL")).toBeInTheDocument();
  expect(screen.queryByText(/Пробный режим|Лицензия активна/)).toBeNull();
  expect(calls).toContain("GET /api/production/vna-bench/state?instrument_id=si-001");
  expect(calls).not.toContain("GET /api/production/vna-bench/state");
  const control = screen.getByRole("tab", { name: "Управление через ERP" });
  const file = screen.getByRole("tab", { name: "Файл из ArinstVL" });
  expect(control).toHaveClass("on");
  fireEvent.keyDown(control, { key: "ArrowRight" });
  expect(file).toHaveFocus(); expect(file).toHaveAttribute("aria-selected", "true");
  fireEvent.keyDown(file, { key: "Home" });
  expect(control).toHaveFocus(); expect(control).toHaveAttribute("aria-selected", "true");
});

it("does not request Arinst state or recent files without quality edit permission", () => {
  const calls: string[] = []; serve(calls);
  render(<AnalyserCard row={ARINST} benchNumber="СИ.002" canQuality={false} close={() => {}} />);
  expect(screen.getByText("Рабочее место Arinst открыто сотрудникам с «ОТК» на правку.")).toBeInTheDocument();
  expect(calls).toHaveLength(0);
});

it("«Журнал замеров» in the card header opens its own window: measurements newest first, filtered by date", async () => {
  const calls: string[] = [];
  serve(calls);
  render(<AnalyserCard row={PLANAR} benchNumber="СИ.002" canQuality close={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: "Журнал замеров" }));
  const window_ = await screen.findByRole("dialog", { name: "Журнал замеров ВАЦ" });
  const table = await within(window_).findByRole("table", { name: "Замеры прибора" });
  const rows = within(table).getAllByRole("row").slice(1);
  expect(rows).toHaveLength(2);
  expect(within(rows[0]).getByText("FRX.831К.КБ1.3")).toBeTruthy();
  expect(within(rows[0]).getByText("27.11 10:44")).toBeTruthy();   // часы цеха (Берлин), не UTC
  expect(within(rows[0]).getByText("годен")).toBeTruthy();
  expect(within(rows[0]).getByText("Иванов И.")).toBeTruthy();
  expect(within(rows[0]).getByText(/КБ1 · 831К\./)).toBeTruthy();
  expect(within(rows[1]).getByText("ПЗ-0411 · № 1")).toBeTruthy();   // номера ещё нет — задание и позиция
  expect(within(rows[1]).getByText("не годен")).toBeTruthy();
  fireEvent.change(screen.getByLabelText("Замеры с даты"), { target: { value: "2026-11-27" } });
  await waitFor(() => expect(calls).toContain("GET /api/production/vna-bench/history?date_from=2026-11-27"));
  fireEvent.change(screen.getByLabelText("Замеры по дату"), { target: { value: "2026-11-28" } });
  await waitFor(() => expect(calls).toContain("GET /api/production/vna-bench/history?date_from=2026-11-27&date_to=2026-11-28"));
});

it("a link with `?vna=classic` opens the old window; closing the card takes it out of the address, and the browser does not remember it", async () => {
  serve([]);
  window.history.replaceState({}, "", "/?section=machines&tab=vna&vna=classic");
  render(<MachinesPage canQuality />);
  const card = await screen.findByRole("dialog", { name: /СИ\.002/ });
  expect(await within(card).findByText(/Старое окно стенда — временно/, {}, { timeout: 15000 })).toBeInTheDocument();
  expect(window.location.search).toContain("vna=classic");
  document.querySelectorAll("link[data-vna-classic]").forEach((one) => fireEvent.load(one));
  await waitFor(() => expect(card.querySelector(".vnac-strip")).not.toBeNull());
  fireEvent.click(within(card).getByRole("button", { name: "Закрыть" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  await waitFor(() => expect(window.location.search).toBe("?section=machines"));
  expect(window.localStorage.getItem("erp-vna-window")).toBeNull();
}, 30000);

it("a second otk_serial link on the open page searches the new number", async () => {
  const calls: string[] = [];
  serve(calls);
  window.history.replaceState({}, "", "/?section=machines&tab=vna");
  render(<MachinesPage canQuality />);
  await screen.findByRole("dialog", { name: /СИ\.002/ });
  expect(calls.filter((call) => call.startsWith("POST") && call.endsWith("/resolve"))).toHaveLength(0);
  for (const number of ["FRX.831К.КБ1.3", "FRX.831К.КБ1.4"]) {
    act(() => { window.history.pushState({}, "", `/?section=machines&tab=vna&otk_serial=${encodeURIComponent(number)}`); window.dispatchEvent(new PopStateEvent("popstate")); });
    expect(await screen.findByText(new RegExp(`Изделие с заводским номером «${number.replace(/\./g, "\.")}» не найдено`))).toBeTruthy();
  }
  expect(calls.filter((call) => call === "POST /api/production/vna-bench/resolve")).toHaveLength(2);
});

it("a link with otk_serial opens the VNA card and searches that factory number on the bench", async () => {
  window.history.replaceState({}, "", "/?section=machines&otk_serial=FRX.831%D0%9A.%D0%9A%D0%911.3");
  const calls: string[] = [];
  serve(calls);
  render(<MachinesPage canQuality />);
  const card = await screen.findByRole("dialog", { name: /СИ\.002/ });
  expect(await within(card).findByText(/Изделие с заводским номером «FRX\.831К\.КБ1\.3» не найдено/)).toBeTruthy();
  expect(calls).toContain("POST /api/production/vna-bench/resolve");
  fireEvent.click(within(card).getByRole("button", { name: "Закрыть" }));
  expect(new URLSearchParams(window.location.search).get("otk_serial")).toBeNull();
});
