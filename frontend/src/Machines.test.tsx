import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { AccessMode, Principal } from "./api";
import type { MachineCard, MachineRow, UnitSetup } from "./machinesApi";
import { MachinesPage, shortOperations } from "./MachinesPage";
import { manualJobsApi } from "./manualJobsApi";
import { visibleNav } from "./navigation";
import { machineStatus, Ob019CardView } from "./Ob019Card";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const OB019: MachineRow = {
  key: "machine:u19", kind: "machine", equipment_id: "u19", inventory: "ОБ.019",
  name: "Автомат резки и зачистки провода с лазерной маркировкой", pc: "PC-TEST", ip: "192.0.2.8",
  service: "Агент ERP · станок", version: "1.0.0", link: { code: "ok", text: "На связи", tone: "ok" },
  last_seen: "2026-11-18T10:00:00+01:00", device: "ПЛК линии резки", state: { text: "Аварийный стоп", tone: "danger" }, card: true,
  others: "", article: "EW-3185+L", site: "ЦАР", operations: ["Резка", "Резка с разделкой"], family: "Резка",
  controlled: true, setup: { code: "full", label: "полная" }, pending_setup: 1,
};
const TSC: MachineRow = {
  key: "printer:pc:tsc", kind: "printer", equipment_id: null, inventory: "", name: "Принтер этикеток", pc: "Склад",
  ip: "192.168.1.50", service: "Агент ERP · печать", version: "2.9.1",
  link: { code: "stale", text: "Нет связи с ПК", tone: "danger" }, last_seen: null, device: "TSC MB341",
  state: { text: "Принтер не найден", tone: "warn" }, card: false, others: "", article: "", site: "", operations: [],
  family: "Принтеры и МФУ", controlled: true,
};
const PLANAR: MachineRow = {
  key: "device:instrument:si2", kind: "device", equipment_id: null, inventory: "СИ.002", name: "Planar S50180", pc: "DESKTOP-PTA57QF",
  ip: "192.168.1.121", service: "Агент ERP · печать", version: "2.9.4", link: { code: "ok", text: "На связи", tone: "ok" },
  last_seen: "2026-11-18T10:00:00+01:00", device: "Planar, S50180, 26030095, 26.2.2/2", state: { text: "Подключён", tone: "ok" },
  card: false, others: "DESKTOP-5O46RH6 — не найден", article: "VNA S50180", site: "", operations: [],
  family: "Анализаторы цепей", controlled: true,
};

function card(overrides: Partial<MachineCard> = {}): MachineCard {
  return {
    equipment_id: "u19", inventory: "ОБ.019", name: OB019.name, pc: "PC-TEST", ip: "192.0.2.8",
    service: "Агент ERP · станок", service_version: "mbd 1", bridge_version: "1.0.0",
    link: { code: "ok", text: "На связи", tone: "ok" }, reported_at: "2026-11-18T10:00:00+01:00", age_seconds: 2, error: "",
    live: {
      state: { code: 105, text: "Аварийный стоп", tone: "danger" }, alarm: { code: 0, text: "Аварий нет", tone: "neutral" },
      mode: { code: 2, text: "Автомат" },
      job: { total_set: 300, total_finished: 12, batch_set: 10, batch_finished: 2, uph: 3621, program: 3, order_quantity: null,
        order_finished: null, order_number: "ED F", product: null, order_running: true },
      wire: { length_mm: 325, strip_front_mm: 5, pull_front_mm: 0, strip_back_mm: 5, pull_back_mm: 0, diameter_mm: 0.35, knife_back_mm: 0.1 },
    },
    ...overrides,
  };
}

afterEach(() => { vi.restoreAllMocks(); vi.useRealTimers(); window.history.replaceState({}, "", "/"); });

const NOT_INSTALLED: MachineRow = {
  key: "machine:u37", kind: "machine", equipment_id: null, inventory: "ОБ.037", name: "Автомат резки BZW-880", pc: "", ip: "",
  service: "Агент ERP · станок", version: "", link: { code: "not_installed", text: "Агент не установлен", tone: "neutral" },
  last_seen: null, device: "ПЛК линии резки", state: { text: "—", tone: "neutral" }, card: false, others: "",
  article: "BZW-880", site: "ЦАР", operations: ["Резка с разделкой"], family: "Резка", controlled: false,
  setup: { code: null, label: "не задано" }, pending_setup: 0,
};
const TWISTER: MachineRow = {
  key: "machine:u05", kind: "machine", equipment_id: "u05", inventory: "ОБ.005", name: "Полуавтомат для скрутки проводов", pc: "", ip: "",
  service: "", version: "", link: { code: "not_connected", text: "Нет подключения", tone: "neutral" }, last_seen: null, device: "",
  state: { text: "—", tone: "neutral" }, card: false, others: "", article: "SR-W01", site: "ЖУК", operations: ["Свивка"],
  family: "Зачистка", controlled: false, setup: { code: "simple", label: "простая" }, pending_setup: 0,
};
const SOLDER: MachineRow = {
  ...TWISTER, key: "machine:u70", equipment_id: "u70", inventory: "ОБ.070.1", name: "Станция паяльная термовоздушная", article: "8620DX-Pro",
  site: "ЦАР", operations: ["Пайка", "Усадка"], family: "Пайка и усадка", setup: { code: "none", label: "нет" },
};
const FAMILIES = ["Резка", "Резка и опрессовка", "Зачистка", "Опрессовка", "Пайка и усадка", "Маркировка", "Анализаторы цепей",
  "Принтеры и МФУ", "Прочее"];
const SETUP: UnitSetup = {
  unit_id: "u05", inventory: "ОБ.005", name: TWISTER.name, model: "SR-W01", requires_setup: { code: "simple", label: "простая" }, reason: "",
  parameters: [{ key: "twist_pitch_mm", label: "Шаг скрутки", unit: "мм", source: "ЭТК", source_field: "Шаг", register: "" }],
  configuration: { values: { twist_pitch_mm: "20" }, wire: "", contact: "", set_by: "Слава", set_at: "2026-11-18T09:00:00+01:00", version: 3 },
  references: [], history: [], online: false,
  open_tasks: [{ id: "t1", version: 1, status: "Назначена", operation: "П-104 · Жгут · Свивка · ЭТК 4", planned_start: "2026-11-19T08:00:00+01:00", planned_finish: null, mine: true, can_confirm: true },
    { id: "t2", version: 2, status: "В работе", operation: "П-105 · Жгут · Свивка · ЭТК 1", planned_start: null, planned_finish: null, mine: false, can_confirm: false }],
};

function machines(calls: string[] = [], rows = [OB019, NOT_INSTALLED, TWISTER, SOLDER, TSC, PLANAR]) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = decodeURIComponent(String(input));
    calls.push(url);
    if (url.endsWith("/u19")) return json(card());
    if (url.endsWith("/control")) return json({ problem: "", state: 105, commands: [], offsets: [], can_edit: false });
    if (url.endsWith("/transfer")) return json({ choices: [] });
    if (url.endsWith("/card/ОБ.019")) return json({ inventory: "ОБ.019", settings: [{ title: "Провод и зачистка", fields: [
      { label: "Длина провода", value: 325, unit: "мм", read: true, key: "length_mm", kind: "u32" }] }] });
    if (url.includes("/setup-model/")) return json(SETUP);
    return json({ now: "2026-11-18T10:00:02+01:00", rows, families: FAMILIES });
  });
}

it("keeps the same seven tile slots for machines, printers and analysers with missing data", async () => {
  const emptyAnalyser: MachineRow = { ...PLANAR, key: "device:empty", inventory: "СИ.003", name: "", article: "",
    site: "", operations: [], device: "", state: { text: "—", tone: "neutral" }, pc: "", ip: "", last_seen: null };
  machines([], [OB019, NOT_INSTALLED, TWISTER, TSC, PLANAR, emptyAnalyser]);
  const { container } = render(<MachinesPage />);
  await screen.findByText("СИ.003");
  const tiles = Array.from(container.querySelectorAll<HTMLButtonElement>(".machine-tile"));
  expect(tiles).toHaveLength(6);
  for (const tile of tiles) {
    expect(Array.from(tile.children, (slot) => slot.classList[0])).toEqual([
      "machine-tile-head", "machine-tile-name", "machine-tile-article", "machine-tile-ops",
      "machine-tile-device", "machine-tile-badges", "machine-tile-foot",
    ]);
    expect(tile.type).toBe("button");
    expect(tile).not.toBeDisabled();
  }
  const emptyTile = screen.getByText("СИ.003").closest("button")!;
  expect(emptyTile.querySelector(".machine-tile-name")).toHaveTextContent("—");
  expect(emptyTile.querySelector(".machine-tile-article")).toBeEmptyDOMElement();
  expect(emptyTile.querySelector(".machine-tile-ops")).toBeEmptyDOMElement();
  expect(emptyTile.querySelector(".machine-tile-device")).toBeEmptyDOMElement();
  expect(emptyTile.querySelector(".machine-tile-badges")).toBeEmptyDOMElement();
  expect(emptyTile.querySelector(".machine-tile-foot")).toHaveTextContent("ПК не известен");
  expect(emptyTile.querySelector(".machine-tile-foot")?.children).toHaveLength(1);
  const machineTile = screen.getByText("ОБ.019").closest("button")!;
  expect(machineTile.querySelector(".machine-tile-foot")?.firstElementChild).toHaveTextContent("PC-TEST · 192.0.2.8");
  expect(machineTile.querySelector(".machine-tile-seen")).toBeTruthy();
  expect(screen.getByText("Нет агента")).toBeTruthy();
  const printer = container.querySelector<HTMLButtonElement>(".machine-group[aria-label='Принтеры и МФУ'] .machine-tile")!;
  expect(printer.querySelector(".machine-tile-article")).toHaveTextContent("TSC MB341");
  // ПК принтера молчит — состояния самого принтера нет, плитка говорит одно: связи нет.
  expect(within(printer).getByText("Нет связи с ПК")).toHaveClass("tone-danger");
  expect(within(printer).queryByText("Принтер не найден")).toBeNull();
  expect(within(screen.getByText("СИ.002").closest("button")!).getByText("Подключён")).toHaveClass("tone-ok");
  expect(within(screen.getByText("ОБ.019").closest("button")!).getByText("Аварийный стоп")).toHaveClass("tone-danger");
});

it("uses a short device kind in the header and always keeps its full name below", async () => {
  const labels: MachineRow = { ...TSC, key: "printer:labels", name: "Принтер этикеток TSC MB341", station: { kind: "labels" } };
  const mfp: MachineRow = { ...TSC, key: "device:mfp", kind: "device", name: "МФУ Pantum BM2300",
    station: { kind: "mfp", machine_id: "mfp", scanners: ["scan"], printers: ["print"] } };
  const scanner: MachineRow = { ...mfp, key: "device:scanner", name: "Сканер Pantum BM2300",
    station: { kind: "mfp", machine_id: "scan", scanners: ["scan"], printers: [] } };
  const documentPrinter: MachineRow = { ...mfp, key: "printer:document", kind: "printer", name: "Принтер документов Pantum BM2300",
    station: { kind: "mfp", machine_id: "print", scanners: [], printers: ["print"] } };
  machines([], [labels, mfp, scanner, documentPrinter]);
  render(<MachinesPage />);
  await screen.findByText(mfp.name);
  for (const [row, kind] of [[labels, "Принтер этикеток"], [mfp, "МФУ"], [scanner, "Сканер"],
    [documentPrinter, "Принтер документов"]] as const) {
    const tile = screen.getByText(row.name).closest("button")!;
    expect(tile.querySelector(".machine-tile-no")).toHaveTextContent(kind);
    expect(tile.querySelector(".machine-tile-name")).toHaveTextContent(row.name);
  }
  expect(screen.queryByText("Без номера")).toBeNull();
});

it("a device tile states one thing: the device state, not the agent link next to it", async () => {
  const missing: MachineRow = { ...PLANAR, key: "device:instrument:si1", inventory: "СИ.001", name: "Planar S50180 №1",
    state: { text: "Не найден", tone: "warn" } };
  machines([], [OB019, NOT_INSTALLED, TSC, PLANAR, missing]);
  render(<MachinesPage />);
  const tile = (await screen.findByText("СИ.001")).closest("button")!;
  expect(within(tile).getByText("Не найден")).toHaveClass("tone-warn");
  expect(within(tile).queryByText("На связи")).toBeNull();
  expect(tile.querySelector(".machine-tile-state")).toBeNull();
  expect(within(screen.getByText("СИ.002").closest("button")!).getByText("Подключён")).toHaveClass("tone-ok");
  // A machine keeps its link in the corner and its own state below.
  const machineTile = screen.getByText("ОБ.019").closest("button")!;
  expect(within(machineTile).getByText("На связи")).toBeVisible();
  expect(within(machineTile).getByText("Аварийный стоп")).toBeVisible();
});

it("the search finds a tile by the words it shows, «Нет агента» and the device state, and still by the old words", async () => {
  const missing: MachineRow = { ...PLANAR, key: "device:instrument:si1", inventory: "СИ.001", name: "Planar №1", state: { text: "Не найден", tone: "warn" } };
  machines([], [OB019, NOT_INSTALLED, TWISTER, PLANAR, missing]);
  render(<MachinesPage />);
  const search = await screen.findByRole("searchbox", { name: "Поиск оборудования" });
  fireEvent.change(search, { target: { value: "нет агента" } });
  expect(screen.getByText("ОБ.037")).toBeTruthy();
  expect(screen.queryByText("ОБ.019")).toBeNull();
  fireEvent.change(search, { target: { value: "агент не установлен" } });
  expect(screen.getByText("ОБ.037")).toBeTruthy();
  fireEvent.change(search, { target: { value: "не найден" } });
  expect(screen.getByText("СИ.001")).toBeTruthy();
});

it("shows one list grouped by purpose; the link is a badge; «Только подключённые» filters", async () => {
  const calls: string[] = [];
  machines(calls);
  render(<MachinesPage />);
  expect(await screen.findByRole("region", { name: "Резка" })).toBeTruthy();
  expect(screen.queryByRole("tab", { name: "Запросы на наладку" })).toBeNull();
  expect(screen.getByRole("tab", { name: "Журнал работ" })).toBeVisible();
  expect(screen.queryByText(/С управлением|Без управления/)).toBeNull();
  // Groups follow the order of the API's families; an empty group is not drawn.
  expect(screen.getAllByRole("region").map((region) => region.getAttribute("aria-label"))).toEqual(
    ["Резка", "Зачистка", "Пайка и усадка", "Анализаторы цепей", "Принтеры и МФУ"]);
  // ОБ.019 — in its group, with the article, the site, the operations and «Ждёт наладки».
  const cutting = screen.getByRole("region", { name: "Резка" });
  const tile = within(cutting).getByText("ОБ.019").closest("button")!;
  expect(within(tile).getByText("EW-3185+L · ЦАР")).toBeTruthy();
  // Short capabilities under «Резка»; the full operation names stay in the tooltip and the search.
  expect(within(tile).getByText("Резка + разделка").getAttribute("title")).toBe("Резка, Резка с разделкой");
  expect(within(tile).getByText("Ждёт наладки").className).toContain("tone-warn");
  expect(within(tile).getByText("Наладка: полная")).toBeTruthy();
  expect(within(tile).getByText("Аварийный стоп").className).toContain("tone-danger");
  // The connection stays a badge on the tile, also for equipment without control.
  const absent = screen.getByText("ОБ.037").closest("button")!;
  expect(absent.className).toContain("is-absent");
  const twister = screen.getByText("ОБ.005").closest("button")!;
  expect(within(twister).getByText("Нет подключения")).toBeTruthy();
  expect(within(twister).getByText("SR-W01 · ЖУК")).toBeTruthy();
  expect(within(screen.getByText("ОБ.070.1").closest("button")!).getByText("Наладка: нет")).toBeTruthy();
  const printers = screen.getByRole("region", { name: "Принтеры и МФУ" });
  const devices = screen.getByRole("region", { name: "Анализаторы цепей" });
  expect(within(printers).getByText("Нет связи с ПК").className).toContain("tone-danger");
  expect(within(devices).getAllByText("СИ.002")).toHaveLength(1);

  const only = screen.getByRole("checkbox", { name: /Только подключённые/ });
  expect(only.closest("label")!.textContent).toBe("Только подключённые2");  // ОБ.019 и Planar; TSC — нет связи с ПК
  fireEvent.click(only);
  expect(screen.queryByText("ОБ.005")).toBeNull();
  expect(screen.queryByText("ОБ.037")).toBeNull();
  expect(screen.getByText("ОБ.019")).toBeTruthy();
  expect(screen.queryByRole("region", { name: "Зачистка" })).toBeNull();
  fireEvent.click(only);
  expect(screen.getByText("ОБ.005")).toBeTruthy();

  fireEvent.click(within(devices).getByText("СИ.002"));
  const info = await screen.findByRole("dialog", { name: /СИ\.002/ });
  expect(within(info).getByText("DESKTOP-5O46RH6 — не найден")).toBeTruthy();
  expect(within(info).getByText("VNA S50180")).toBeTruthy();
  fireEvent.click(within(info).getByRole("button", { name: "Закрыть" }));
  expect(calls.some((url) => url.includes("/setup-model/"))).toBe(false);

  fireEvent.click(screen.getByText("ОБ.019"));
  const dialog = await screen.findByRole("dialog", { name: /ОБ\.019/ });
  // The drawing shows what is on the machine now.
  await waitFor(() => expect(within(dialog).getByLabelText("Длина провода")).toHaveValue("325,00"));
  expect(within(dialog).getByText("3 621 шт/ч")).toBeTruthy();
  expect(calls).toContain("/api/production/machines/u19");
  expect(within(dialog).queryByRole("button", { name: "Наладка · ждёт" })).toBeNull();
});

it("«Только подключённые» keeps only what is on line now, not everything with an agent", async () => {
  const stale: MachineRow = { ...OB019, key: "machine:u94", equipment_id: "u94", inventory: "ОБ.094", card: false,
    link: { code: "stale", text: "Нет связи с ПК станка", tone: "danger" }, state: { text: "—", tone: "neutral" } };
  const lost: MachineRow = { ...TSC, key: "printer:pc:lost", device: "Godex G500", pc: "Маркировка",
    link: { code: "ok", text: "На связи", tone: "ok" }, state: { text: "Принтер не найден", tone: "warn" } };
  const seen: MachineRow = { ...TSC, key: "printer:pc:seen", device: "TSC TE200", pc: "Склад-2",
    link: { code: "ok", text: "На связи", tone: "ok" }, state: { text: "Принтер виден", tone: "ok" } };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
    json({ now: "2026-11-18T10:00:02+01:00", rows: [OB019, stale, lost, seen, PLANAR], families: FAMILIES }));
  render(<MachinesPage />);
  const only = await screen.findByRole("checkbox", { name: /Только подключённые/ });
  expect(only.closest("label")!.textContent).toBe("Только подключённые3");
  fireEvent.click(only);
  expect(screen.getByText("ОБ.019")).toBeTruthy();
  expect(screen.queryByText("ОБ.094")).toBeNull();  // мост станка молчит
  expect(screen.queryByText("Godex G500")).toBeNull();  // агент на связи, а принтера не видно
  expect(screen.getByText("Склад-2", { exact: false })).toBeTruthy();
  expect(screen.getByText("СИ.002")).toBeTruthy();
});

it("«Только подключённые» keeps a connected printer in an error state and hides one with no agent", async () => {
  const broken: MachineRow = { ...TSC, key: "printer:pc:broken", device: "Godex ZX420", pc: "Маркировка",
    link: { code: "ok", text: "На связи", tone: "ok" }, state: { text: "Ошибка печати", tone: "danger" } };
  const none: MachineRow = { ...TSC, key: "printer:pc:none", device: "Zebra ZD220", pc: "Склад-3",
    link: { code: "not_installed", text: "Нет агента", tone: "neutral" }, state: { text: "—", tone: "neutral" } };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
    json({ now: "2026-12-22T10:00:00+01:00", rows: [broken, none], families: FAMILIES }));
  render(<MachinesPage />);
  fireEvent.click(await screen.findByRole("checkbox", { name: /Только подключённые/ }));
  expect(screen.getByText("Godex ZX420")).toBeTruthy();
  expect(screen.queryByText("Zebra ZD220")).toBeNull();
});

it("hides an МФУ-or-scanner tile the agent has not seen for a day until «Показать отключённые»", async () => {
  const mfp: MachineRow = { ...TSC, key: "printer:pc-a:canon", name: "МФУ Canon iR C3326", device: "Canon iR C3326 UFR II", pc: "DESKTOP-PTA57QF",
    link: { code: "ok", text: "На связи", tone: "ok" }, state: { text: "Принтер виден", tone: "ok" },
    station: { kind: "mfp", machine_id: "pc-a", scanners: ["sg"], printers: ["Canon iR C3326 UFR II"] }, stale: false };
  const gone: MachineRow = { ...mfp, key: "device:pc-b:scan:sg", name: "Сканер Color Network ScanGear 2 USB", device: "Color Network ScanGear 2 USB",
    pc: "OLD-PC", station: { kind: "mfp", machine_id: "pc-b", scanners: ["sg"], printers: [] }, stale: true };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
    json({ now: "2026-12-02T10:00:00+01:00", rows: [mfp, gone], families: FAMILIES }));
  render(<MachinesPage />);
  expect(await screen.findByText("МФУ Canon iR C3326")).toBeTruthy();
  expect(screen.queryByText("Сканер Color Network ScanGear 2 USB")).toBeNull();
  const toggle = screen.getByRole("checkbox", { name: /Показать отключённые/ });
  expect(toggle.closest("label")!.textContent).toBe("Показать отключённые1");
  fireEvent.click(toggle);
  expect(screen.getByText("Сканер Color Network ScanGear 2 USB")).toBeTruthy();
});

it("«Принтеры и МФУ»: one Canon is one tile that tells the printer and the scanner apart, a gone one is hidden at once", async () => {
  const canon: MachineRow = { ...TSC, key: "printer:pc-a:canon", name: "МФУ Canon iR C3326", device: "Canon iR C3326 (UFR II)", pc: "DESKTOP-PTA57QF",
    link: { code: "ok", text: "На связи", tone: "ok" }, state: { text: "Принтер виден · Сканер не найден", tone: "warn" },
    station: { kind: "mfp", machine_id: "pc-a", scanners: ["own", "sg"], printers: ["Canon iR C3326 (UFR II)"], aliases: ["Canon iR C3326 UFR II"] }, stale: false };
  const removed: MachineRow = { ...canon, key: "printer:pc-o:canon", name: "Принтер документов Canon iR C3326", pc: "DESKTOP-5O46RH6",
    link: { code: "stale", text: "Нет связи с ПК", tone: "danger" }, state: { text: "Принтер не найден", tone: "warn" },
    station: { kind: "mfp", machine_id: "pc-o", scanners: [], printers: ["Canon iR C3326 ( )"], aliases: [] }, stale: true };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
    json({ now: "2026-12-03T10:00:00+01:00", rows: [canon, removed], families: FAMILIES }));
  render(<MachinesPage />);
  const tile = (await screen.findByText("МФУ Canon iR C3326")).closest("button")!;
  expect(within(tile).getByText("Принтер виден · Сканер не найден")).toBeTruthy();
  expect(screen.queryByText("Принтер документов Canon iR C3326")).toBeNull();
  expect(screen.getAllByText(/Canon iR C3326/).filter((node) => node.tagName !== "OPTION")).not.toHaveLength(0);
  expect(screen.getByRole("checkbox", { name: /Показать отключённые/ }).closest("label")!.textContent).toBe("Показать отключённые1");
});

it("a row whose group the API does not list stands in its own group before «Прочее»", async () => {
  const odd: MachineRow = { ...TWISTER, key: "machine:u12", equipment_id: "u12", inventory: "ОБ.012", family: "Плазма" };
  const other: MachineRow = { ...TWISTER, key: "machine:u13", equipment_id: "u13", inventory: "ОБ.013", family: "Прочее" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
    json({ now: "2026-11-18T10:00:02+01:00", rows: [other, odd, OB019], families: FAMILIES }));
  render(<MachinesPage />);
  expect(await screen.findByRole("region", { name: "Плазма" })).toBeTruthy();
  expect(screen.getAllByRole("region").map((region) => region.getAttribute("aria-label"))).toEqual(["Резка", "Плазма", "Прочее"]);
  expect(within(screen.getByRole("region", { name: "Плазма" })).getByText("ОБ.012")).toBeTruthy();
});

it("hides site switch when machines are on one site and shows devices", async () => {
  machines([], [OB019, NOT_INSTALLED, TSC, PLANAR]);
  render(<MachinesPage />);
  expect(await screen.findByText("ОБ.019")).toBeTruthy();
  expect(screen.queryByRole("radiogroup", { name: "Участок" })).toBeNull();
  expect(screen.getByRole("region", { name: "Принтеры и МФУ" })).toBeTruthy();
  expect(screen.getByRole("region", { name: "Анализаторы цепей" })).toBeTruthy();
});

it("filters by site and searches by number, name, article, PC or IP", async () => {
  machines();
  render(<MachinesPage />);
  const zhuk = await screen.findByRole("radio", { name: /ЖУК/ });
  expect(zhuk.textContent).toBe("ЖУК1");
  fireEvent.click(zhuk);
  expect(screen.getByText("ОБ.005")).toBeTruthy();
  expect(screen.queryByText("ОБ.037")).toBeNull();
  expect(screen.queryByRole("region", { name: "Принтеры и МФУ" })).toBeNull();
  expect(screen.queryByRole("region", { name: "Анализаторы цепей" })).toBeNull();
  fireEvent.click(screen.getByRole("radio", { name: /Все участки/ }));
  expect(screen.getByRole("region", { name: "Принтеры и МФУ" })).toBeTruthy();
  expect(screen.getByRole("region", { name: "Анализаторы цепей" })).toBeTruthy();
  const search = screen.getByRole("searchbox", { name: "Поиск оборудования" });
  fireEvent.change(search, { target: { value: "8620dx" } });
  expect(screen.getByText("ОБ.070.1")).toBeTruthy();
  expect(screen.queryByText("ОБ.005")).toBeNull();
  fireEvent.change(search, { target: { value: "pc-test" } });
  expect(screen.getByText("ОБ.019")).toBeTruthy();
  fireEvent.change(search, { target: { value: "нет такого" } });
  expect(screen.getByText("Ничего не найдено по «нет такого»")).toBeTruthy();
});

it("records the machine setup by the task from its card, by hand only with a reason", async () => {
  const posts: { url: string; body: unknown }[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = decodeURIComponent(String(input));
    if (init?.method === "POST") { posts.push({ url, body: JSON.parse(String(init.body)) }); return json({ ok: true, version: 4, values: {} }); }
    if (url.includes("/setup-model/")) return json(SETUP);
    if (url.includes("/machine-queue")) return json({ equipment_id: "u05", inventory: "ОБ.005", version: "v", rows: [] });
    if (url.includes("/cutting-queue")) return json({ machine_id: null, version: "v", rows: [] });
    if (url.includes("/manual-jobs/options")) return json({ machines: [{ id: "u05", inventory: "ОБ.005", name: "Станок", running: null }], wires: [], contacts: [], references: [], can_edit: true });
    if (url.includes("/manual-jobs")) return json({ date_from: "", date_to: "", rows: [], can_edit: true, downtimes: [] });
    return json({ now: "", rows: [TWISTER], families: FAMILIES });
  });
  render(<MachinesPage canWrite />);
  fireEvent.click(await screen.findByText("ОБ.005"));
  // A machine without control opens its work card; «Наладка…» takes its place (no window over a window).
  const card = await screen.findByRole("dialog", { name: /ОБ\.005/ });
  fireEvent.click(within(card).getByRole("button", { name: "Наладка…" }));
  const dialog = await screen.findByRole("dialog", { name: "Наладка ОБ.005" });
  expect(screen.queryByRole("dialog", { name: /^ОБ\.005/ })).toBeNull();
  // One window (RD7): own setup task first, «Настроено» next to «Стоит сейчас», one button bottom-right.
  expect(await within(dialog).findByText("Наладка: простая")).toBeTruthy();
  const purpose = within(dialog).getByRole("combobox", { name: "Для чего" }) as HTMLSelectElement;
  expect(purpose.value).toBe("task:t1");
  expect((within(dialog).getByRole("option", { name: /П-105/ }) as HTMLOptionElement).disabled).toBe(true);
  const pitch = within(dialog).getByRole("textbox", { name: "Шаг скрутки, настроено" }) as HTMLInputElement;
  expect(pitch.value).toBe("20");
  fireEvent.change(pitch, { target: { value: "22" } });
  fireEvent.click(within(dialog).getByRole("button", { name: "Настроено по заданию" }));
  expect(await within(dialog).findByText("Записано")).toBeTruthy();
  expect(posts[0]).toEqual({ url: "/api/production/setup-model/ОБ.005/configuration",
    body: { expected_version: 3, task_id: "t1", task_version: 1, values: { twist_pitch_mm: "22" }, wire: "", contact: "", reason: "" } });
  fireEvent.change(purpose, { target: { value: "manual" } });
  const byHand = within(dialog).getByRole("button", { name: "Записать наладку" }) as HTMLButtonElement;
  expect(byHand.disabled).toBe(true);
  fireEvent.change(within(dialog).getByRole("textbox", { name: "Причина" }), { target: { value: "смена ролика" } });
  expect(byHand.disabled).toBe(false);
});

it("shows an honest empty text, and another one when the filter hides everything", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ now: "", rows: [] }));
  render(<MachinesPage />);
  expect(await screen.findByText(/отметьте станок в БД\.ОБ галочкой/)).toBeTruthy();
  fireEvent.click(screen.getByRole("checkbox", { name: /Только подключённые/ }));
  expect(screen.getByText(/Нет подключённого оборудования/)).toBeTruthy();
});

it("polls every 3 seconds only while the tab is visible", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ now: "", rows: [OB019] }));
  render(<MachinesPage />);
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(1));
  await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
  expect(fetch).toHaveBeenCalledTimes(2);
  Object.defineProperty(document, "visibilityState", { configurable: true, value: "hidden" });
  document.dispatchEvent(new Event("visibilitychange"));
  await act(async () => { await vi.advanceTimersByTimeAsync(9000); });
  expect(fetch).toHaveBeenCalledTimes(2);
  Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
  document.dispatchEvent(new Event("visibilitychange"));
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(3));
});

it("no link to the machine PC: one red line with the time and the length, no fact table, no raw agent text", () => {
  const { container } = render(<Ob019CardView card={card({
    link: { code: "stale", text: "Нет связи с ПК станка", tone: "danger" }, age_seconds: 3 * 3600 + 60, error_raw: "dial tcp 127.0.0.1:5020: refused" })} />);
  const status = screen.getByRole("status", { name: "Состояние станка" });
  expect(status.className).toContain("is-danger");
  expect(within(status).getByText(/^Нет связи с ПК станка с \d\d:\d\d \(3 ч\)$/)).toBeTruthy();
  expect(within(status).getByText(/ниже серым — значения на \d\d:\d\d/)).toBeTruthy();
  expect(container.querySelector(".machine-summary.machine-old, [aria-label='Последние полученные данные']")).toBeNull();
  // The agent's own text lives only in the «Подключение» fold.
  expect(within(status).queryByText(/5020/)).toBeNull();
  expect(screen.getByText("Подключение", { selector: "summary" })).toBeInTheDocument();
  expect(screen.getByText(/5020/).closest("details")).not.toBeNull();
});

it("names the open operator panel in operator words: PC is up, the machine is silent; the raw error stays in «Подключение»", () => {
  const text = "Открыт пульт станка на ПК — закройте его, чтобы ERP могла управлять станком";
  render(<Ob019CardView card={card({ link: { code: "port_busy", text, tone: "warn" },
    error: "mbd: busy: PXS_HMI is running, bus refused", live: null, plc_seen_at: "2026-11-18T09:30:00+01:00" })} />);
  const status = screen.getByRole("status", { name: "Состояние станка" });
  expect(status.className).toContain("is-warn");
  expect(within(status).getByText(/^ПК на связи, станок молчит с \d\d:\d\d$/)).toBeTruthy();
  expect(within(status).getByText(text)).toBeTruthy();
  expect(screen.getAllByText(text)).toHaveLength(1);
  expect(within(status).queryByText(/PXS_HMI|busy/)).toBeNull();
  expect(screen.getByText(/PXS_HMI/).closest("details")).not.toBeNull();
});

it("PC up, machine silent: says so with a pointer to «Подключение», where the PC, address and agent answer are", () => {
  render(<Ob019CardView card={card({ link: { code: "no_plc", text: "ПЛК не отвечает", tone: "danger" }, error: "COM8 занят", live: null })} />);
  const status = screen.getByRole("status", { name: "Состояние станка" });
  expect(within(status).getByText("ПК на связи, станок ещё не отвечал")).toBeTruthy();
  expect(within(status).getByText("Станок не отвечает — подробности в «Подключении»")).toBeTruthy();
  expect(status).not.toHaveTextContent("COM8");
  const fold = screen.getByText("Подключение", { selector: "summary" });
  expect(fold).toHaveTextContent("ПК PC-TEST, 192.0.2.8, агент 1.0.0");
  expect(within(fold.closest("details")!).getByText("COM8 занят")).toBeInTheDocument();
});

it("the machine header has only «Закрыть»; the journal is a fold inside the body, «Подключение» is the last one", async () => {
  machines();
  vi.spyOn(manualJobsApi, "list").mockResolvedValue({ date_from: "", date_to: "", rows: [], can_edit: false, waiting_count: 0 });
  globalThis.window.history.replaceState({}, "", "/?section=machines&equipment=u19");
  const { container } = render(<MachinesPage />);
  const journal = await screen.findByText("Журнал станка", { selector: "summary" });
  expect(screen.queryByRole("button", { name: "Журнал" })).toBeNull();
  expect(screen.queryByRole("dialog", { name: "Журнал станка" })).toBeNull();
  const header = container.ownerDocument.querySelector(".machine-card-head")!;
  expect(within(header as HTMLElement).getAllByRole("button").map((button) => button.textContent)).toEqual(["Закрыть"]);
  const summaries = [...container.ownerDocument.querySelectorAll("details.machine-extra > summary")].map((item) => item.textContent ?? "");
  expect(summaries[summaries.length - 1]).toMatch(/^Подключение/);
  expect(summaries.findIndex((text) => text.startsWith("Журнал станка"))).toBeLessThan(summaries.length - 1);
  fireEvent.click(journal);
  expect(await screen.findByText("Записей пока нет")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Все параметры" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Ручная работа" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Наладка" })).toBeNull();
  expect(screen.queryByRole("dialog", { name: "Все параметры" })).toBeNull();
});

it("says the state, the link and the next step once at the top; an alarm leads", () => {
  const { rerender } = render(<Ob019CardView card={card()} />);
  let status = screen.getByRole("status", { name: "Состояние станка" });
  expect(within(status).getByText("Аварийный стоп")).toBeTruthy();
  expect(within(status).getByText(/^на связи \d\d:\d\d$/)).toBeTruthy();
  expect(within(status).getByText("Отпустите аварийную кнопку на станке и нажмите «Сброс»")).toBeTruthy();
  expect(within(status).queryByText(/Аварийная остановка/)).toBeNull();  // the red mushroom is said once, on the command row
  const running = card();
  running.live = { ...running.live!, state: { code: 103, text: "Работает", tone: "ok" } };
  rerender(<Ob019CardView card={running} />);
  status = screen.getByRole("status", { name: "Состояние станка" });
  expect(within(status).getByText("Режет 12 из 300")).toBeTruthy();
  expect(status.className).not.toContain("is-");
  const alarm = card();
  alarm.live = { ...alarm.live!, alarm: { code: 6, text: "Нет провода", tone: "danger" } };
  rerender(<Ob019CardView card={alarm} />);
  expect(within(screen.getByRole("status", { name: "Состояние станка" })).getByText("Авария: Нет провода")).toBeTruthy();
});

it("says once, in plain words, that the operator panel is open on the PC (the agent's raw line is translated)", () => {
  const text = "Открыт пульт станка на ПК — закройте его, чтобы ERP могла управлять станком";
  render(<Ob019CardView card={card({ link: { code: "port_busy", text, tone: "warn" }, error: text, live: null })} />);
  expect(screen.getAllByText(text)).toHaveLength(1);
  expect(screen.queryByText(/PXS_HMI|busy/)).toBeNull();
});

it("opens «Оборудование» for Производство or Задания view", () => {
  const user = { id: "1", email: "u@example.test", name: "Сотрудник", department: "Цех" };
  const as = (permissions: Record<string, AccessMode>): Principal => ({ user, roles: ["operator"], access_level: "operator", permissions });
  expect(visibleNav(as({ myops: "view" })).some((item) => item.id === "machines")).toBe(true);
  expect(visibleNav(as({ production: "view" })).some((item) => item.id === "machines")).toBe(true);
  expect(visibleNav(as({ quality: "edit" })).some((item) => item.id === "machines")).toBe(true);  // карточка ВАЦ (20.11)
  // Склад открывает его тоже: шаблоны этикеток ГРН живут в карточке принтера TSC (владелец 23.11.2026).
  expect(visibleNav(as({ warehouse: "edit" })).some((item) => item.id === "machines")).toBe(true);
  expect(visibleNav(as({ receiving: "edit" })).some((item) => item.id === "machines")).toBe(false);
});

it("a planned machine without a БД.ОБ entry says so calmly instead of a setup error", async () => {
  const calls: string[] = [];
  machines(calls);
  render(<MachinesPage canWrite />);
  fireEvent.click(await screen.findByText("ОБ.037"));
  const dialog = await screen.findByRole("dialog", { name: /ОБ\.037/ });
  expect(within(dialog).getByText(/Станка нет в БД\.ОБ/)).toBeTruthy();
  expect(within(dialog).queryByRole("alert")).toBeNull();
  expect(calls.some((url) => url.includes("/setup-model/"))).toBe(false);
});

it("the next step of a ready machine is the Пуск reason of the command row, or «нажмите Пуск» when nothing is missing", () => {
  const ready = card();
  ready.live = { ...ready.live!, state: { code: 102, text: "Готов, ждёт пуска", tone: "ok" } };
  expect(machineStatus(ready, "").hint).toBe("Значения на станке ✓ — нажмите «Пуск»");
  expect(machineStatus(ready, "выберите задание").hint).toBe("Выберите задание");
  expect(machineStatus(ready, "опустите ролики").hint).toBe("Опустите ролики");
  expect(machineStatus(ready, "ждём записи задания").hint).toBe("Ждём записи задания");
  // Unknown (no right to start, not loaded yet): the general step.
  expect(machineStatus(ready, "сначала «Записать в станок»", 2).hint).toBe("Запишите 2 изменения в станок, затем «Пуск»");
  expect(machineStatus(ready, "", 5).hint).toBe("Запишите 5 изменений в станок, затем «Пуск»");
  expect(machineStatus(ready).hint).toBe("Выберите, что режем, проверьте значения на чертеже и нажмите «Пуск»");
  const running = card();
  running.live = { ...running.live!, state: { code: 103, text: "Работает", tone: "ok" } };
  expect(machineStatus(running, "уже режет").hint).not.toMatch(/Стоп/);  // «Стоп» is a button, not a step to repeat
});

it("opens the work card only for a machine without control that is in БД.ОБ; others keep the facts window", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = decodeURIComponent(String(input));
    if (url.includes("/machine-queue")) return json({ equipment_id: "u70", inventory: "ОБ.070.1", version: "v", rows: [] });
    if (url.includes("/cutting-queue")) return json({ machine_id: null, version: "v", rows: [] });
    if (url.includes("/manual-jobs/options")) return json({ machines: [{ id: "u05", inventory: "ОБ.005", name: "Станок", running: null }], wires: [], contacts: [], references: [], can_edit: true });
    if (url.includes("/manual-jobs")) return json({ date_from: "", date_to: "", rows: [], can_edit: true, downtimes: [] });
    return json({ now: "", rows: [SOLDER, NOT_INSTALLED, TSC], families: FAMILIES });
  });
  render(<MachinesPage canWrite />);
  fireEvent.click(await screen.findByText("ОБ.070.1"));
  const card = await screen.findByRole("dialog", { name: /ОБ\.070\.1/ });
  expect(within(card).getByRole("status", { name: "Состояние станка" }).textContent).toContain("Свободен");
  expect(within(card).queryByRole("button", { name: "Ручная работа" })).toBeNull();
  fireEvent.click(within(card).getByRole("button", { name: "Закрыть окно" }));
  // Without a БД.ОБ record the old facts window stays (nothing to start a job on).
  fireEvent.click(screen.getByText("ОБ.037"));
  const info = await screen.findByRole("dialog", { name: /ОБ\.037/ });
  expect(within(info).getByRole("region", { name: "Сведения" })).toBeTruthy();
  expect(within(info).queryByRole("status", { name: "Состояние станка" })).toBeNull();
});

it("shortens cutting capabilities to «Резка + …», drops duplicates and keeps other operations readable", () => {
  // ОБ.019 as БД.ОБ lists it (owner 23.11: «Резка + разделка, маркировка»).
  expect(shortOperations(["Резка", "Резка с разделкой", "Резка с разделкой+ маркировка", "Резка линейных материалов"]))
    .toBe("Резка + разделка, маркировка");
  expect(shortOperations(["Резка линейных материалов"])).toBe("Резка линейных материалов");
  expect(shortOperations(["Резка", "Резка линейных материалов"])).toBe("Резка");
  expect(shortOperations(["Резка"])).toBe("Резка");
  expect(shortOperations(["Резка с разделкой", "резка  с разделкой"])).toBe("Резка + разделка");
  expect(shortOperations(["Опрессовка терминалов", "Резка с разделкой + маркировка", "Опрессовка терминалов"]))
    .toBe("Опрессовка терминалов, Резка + разделка, маркировка");
  expect(shortOperations(["Резка линейных материалов", "Плазменная зачистка"])).toBe("Резка линейных материалов, Плазменная зачистка");
  expect(shortOperations([])).toBe("");
});

it("the old «ОТК → ВАЦ» link without an analyser in the registry says so instead of landing silently", async () => {
  window.history.replaceState({}, "", "/?section=machines&tab=vna");
  machines([], [OB019, TSC]);
  render(<MachinesPage canQuality />);
  expect(await screen.findByText(/Анализатор не подключён: в реестре СИ нет действующего ВАЦ с программой/)).toBeTruthy();
});

it("the «no analyser» banner is not shown when an Arinst analyser is known, and goes away when one appears", async () => {
  window.history.replaceState({}, "", "/?section=machines&tab=vna");
  const ARINST: MachineRow = { ...PLANAR, key: "device:arinst", inventory: "СИ.001", vna: "arinst" };
  machines([], [OB019, ARINST]);
  render(<MachinesPage canQuality />);
  await screen.findByText("СИ.001");
  expect(screen.queryByText(/Анализатор не подключён: в реестре СИ/)).toBeNull();
});

it("says over the tiles what is wrong in the server's switch of the machines", async () => {
  const notice = "В выключателе подписанного обмена названо неизвестное: OБ.019 — проверьте номер станка";
  vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
    json({ now: "2026-12-23T10:00:00+01:00", rows: [OB019], families: FAMILIES, notice }));
  render(<MachinesPage />);
  expect(await screen.findByText(notice)).toBeInTheDocument();
});

it("says in «Подключение» how the agent and the server confirm the exchange; an old server without the field shows no line", () => {
  const text = "прежний, по токену — обновите агент на ПК";
  const { rerender } = render(<Ob019CardView card={card({ channel: { signed: false, signed_only: false, text } })} />);
  const fold = screen.getByText("Подключение", { selector: "summary" }).closest("details")!;
  expect(within(fold).getByText("Обмен с сервером").nextElementSibling).toHaveTextContent(text);
  rerender(<Ob019CardView card={card({})} />);
  expect(screen.queryByText("Обмен с сервером")).toBeNull();
});
