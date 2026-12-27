import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, onTestFinished, vi } from "vitest";
import { ReferencesPage } from "./ReferencesPage";
import { HookupWireTable, parseTempRange } from "./CableStructure";
import { CableTable, coaxMaxGhz } from "./CableTables";
import { CATEGORIES } from "./cableCategory";
import { plainRender, render, blockHeadings, blockLine, blockLines, blockRows, blockTables, listHead, listHeads } from "./test/blocks";
import type { CableRow, Principal } from "./api";
import { findDbTab, inColumns, openDbTab } from "./test/dbTabs";

/* «База данных» → «Кабели и провода» (owner 04.10.2026): coax / hookup / multi-core cables, D1–D3 edited in the coax tab,
   a row moved between the lists, and the regrouped tab bar with a count on every chip. */

const admin: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000001", email: "admin@example.test", name: "Администратор", department: "ERP" },
  roles: ["admin"],
  access_level: "admin",
  permissions: { erpref: "edit", erptctpl: "edit", procurement: "edit" },
};
const COLUMNS = ["Марка", "Тип провода", "Сечение, мм2", "AWG", "Число жил", "Наружный диаметр, мм", "Волновое сопротивление, Ом"];
const wire = (id: string, fields: Record<string, string>) => ({ id, tab: "prov" as const, display_text: fields["Марка"], source_sheet: "БД.ПРОВ", fields });
const dia = (id: string, cable: string, D1: string, D2: string, D3: string) => ({ id, cable, D1, D2, D3 });
const ROWS: CableRow[] = [
  { id: "w-rg316", kind: "coax", auto_kind: "coax", reason: "тип «коаксиальный»", manual: false, cable: "RG316",
    record: wire("w-rg316", { "Марка": "RG316", "Тип провода": "коаксиальный", "Число жил": "1", "Наружный диаметр, мм": "2,45", "Волновое сопротивление, Ом": "50" }),
    dia: dia("d-316", "RG-316", "0,5", "1,48", "1,95"), dia_hint: null },
  { id: "w-rg58au", kind: "coax", auto_kind: "coax", reason: "тип «коаксиальный»", manual: false, cable: "RG-58 A/U",
    record: wire("w-rg58au", { "Марка": "RG-58 A/U", "Тип провода": "коаксиальный", "Число жил": "1", "Наружный диаметр, мм": "4,95" }),
    dia: null, dia_hint: dia("d-58", "RG58", "1", "2,95", "3,5") },
  { id: "dia:d-58", kind: "coax", auto_kind: "coax", reason: "есть в таблице D1 · D2 · D3", manual: false, cable: "RG58",
    record: null, dia: dia("d-58", "RG58", "1", "2,95", "3,5"), dia_hint: null },
  { id: "w-ul", kind: "wire", auto_kind: "wire", reason: "одна жила", manual: false, cable: "UL1061 22AWG",
    record: wire("w-ul", { "Марка": "UL1061 22AWG", "Тип провода": "монтажный", "Сечение, мм2": "0,33", "AWG": "22", "Число жил": "1", "Наружный диаметр, мм": "1,3", "Цвет": "чёрный" }),
    dia: null, dia_hint: null,
    hookup: { series: "UL1061", gauge_id: "g22", insulation: "ПВХ", outer_d_mm: 1.3, voltage_v: 300, temp_min_c: -10, temp_max_c: 80 } },
  { id: "w-pvam", kind: "wire", auto_kind: "wire", reason: "одна жила", manual: false, cable: "ПВАМ 0,50",
    record: wire("w-pvam", { "Марка": "ПВАМ 0,50", "Тип провода": "силовой", "Сечение, мм2": "0,5", "Число жил": "1" }),
    dia: null, dia_hint: null, hookup: null, hookup_problem: "",
    hookup_suggestion: { series: "ПВАМ", gauge_id: "g20", insulation: "", outer_d_mm: null, voltage_v: 48, temp_min_c: null, temp_max_c: null } },
  { id: "w-agr", kind: "wire", auto_kind: "wire", reason: "тип «силиконовый»", manual: false, cable: "AGR2 Core 0,3",
    record: wire("w-agr", { "Марка": "AGR2 Core 0,3", "Тип провода": "силиконовый", "Сечение, мм2": "0,3" }),
    dia: null, dia_hint: null, hookup: null, hookup_problem: "сечения 0,3 мм² нет в таблице сечений",
    hookup_suggestion: { series: "AGR2 Core", gauge_id: "", insulation: "", outer_d_mm: null, voltage_v: null, temp_min_c: null, temp_max_c: null } },
  { id: "w-ksp", kind: "multi", auto_kind: "multi", reason: "жил: 4", manual: false, cable: "КСПВГ 4x0,20",
    record: wire("w-ksp", { "Марка": "КСПВГ 4x0,20", "Тип провода": "многожильный", "Число жил": "4", "Наружный диаметр, мм": "3,6" }),
    dia: null, dia_hint: null },
];
const GAUGES = [
  { id: "g22", awg: "22", section_mm2: 0.35, conductor_d_mm: 0.64, strands: "", label: "22 AWG · 0,35 мм²", wires: 1 },
  { id: "g20", awg: "20", section_mm2: 0.5, conductor_d_mm: 0.81, strands: "", label: "20 AWG · 0,5 мм²", wires: 0 },
  { id: "g07", awg: "", section_mm2: 0.07, conductor_d_mm: null, strands: "", label: "0,07 мм²", wires: 0 },
];
ROWS[0].card = {
  id: "c-316", name: "RG-316", family: "Гибкий тонкий", verified: false, confidence: "не проверено", changes: [], sources: [],
  layers: [{ layer: "core", label: "Жила", material: "SCCS", diameter_mm: 0.51 }],
  connectors: [{ family: "SMA", max_ghz: 3, max_note: "", span_to_ghz: null }, { family: "BNC", max_ghz: 2, max_note: "2–3 ГГц", span_to_ghz: 2 }],
  markers: [
    { freq_mhz: 433, peak: false, vswr_max: 1.1, vswr_ref: 1.4, note: "строже паспорта сборки" },
    { freq_mhz: 2450, peak: false, vswr_max: 1.22, vswr_ref: 1.4, note: "" },
    { freq_mhz: null, peak: true, vswr_max: 1.25, vswr_ref: null, note: "" },
  ],
  attenuation: [
    { freq_mhz: 433, kind: "nominal", value: 0.548, unit: "dB/m", ref_length_m: 1, temp_c: null, loss_db_m: 0.548, derived: false, interpolated: true, source: "", basis: "интерполировано (лог-лог) между 400 и 1000 МГц" },
    { freq_mhz: 2450, kind: "typical", value: 50.3, unit: "dB/100ft", ref_length_m: 30.48, temp_c: 20, loss_db_m: 1.6503, derived: true, interpolated: false, source: "https://example.test/rg316.pdf", basis: "" },
  ],
  span_from_mhz: 10, span_to_ghz: 3, span_note: "", fc_ghz: 65.3, fc_note: "calc (D 1.52, d 0.51, Vp 69.5 %)",
  max_operating_ghz: 3, max_operating_note: "3 (MIL M17/113)", notes: "Одинарный экран выше 3 ГГц излучает.",
  params: { impedance_ohm: 50, max_power_w: 173, max_power_at_mhz: 1000 }, param_notes: { impedance_ohm: "50 ±2" },
};
ROWS[0].card.verified = true;
ROWS[0].card.confidence = "средняя";
ROWS[0].card_exact = true;
function json(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

type Call = { path: string; method: string; body: unknown };

// «В архив» (L15b): ids, ушедшие в архив, — в следующих ответах «/cables» их нет (как у сервера), счётчик архива растёт.
const shelf = { ids: new Set<string>(), usage: { places: ["партия FRX.26.0000042"], total: 1, complete: true } as { places: string[]; total: number; complete: boolean } | null };
function mockApi(calls: Call[] = [], rows: CableRow[] = ROWS) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const method = init?.method ?? "GET";
    calls.push({ path, method, body: init?.body ? JSON.parse(String(init.body)) : null });
    if (path === "/api/references/maps") return json({ suppliers: [{ key: "склад", value: "Склад" }], countries: [], gost_awg: [], can_edit: { suppliers: true, gost_awg: true } });
    if (path === "/api/references/bases") return json({
      bases: [], tabs: { ob: 192, ter: 528, coax: 181, kab_awg: 22, mat: 0, heat_shrink: 2, cov: 0, kab_coax: 30, prov: 52, cab_coax: 47, cab_multi: 9, cab_lan: 0 },
      cables: { coax: 47, wire: 52, multi: 9 }, gauges: 24,
    });
    if (path === "/api/references/cables") return json({ columns: [...COLUMNS, "Цвета", "Поставщик"], counts: { coax: 3, wire: 3, multi: 1 },
      archived_counts: { coax: 0, wire: shelf.ids.size, multi: 0, lan: 0 }, rows: rows.filter((row) => !shelf.ids.has(row.record?.id ?? "")), gauges: GAUGES });
    if (path.startsWith("/api/references/coverings?")) return json({ counts: {}, titles: {}, rows: [] });
    if (path.endsWith("/hookup")) return json({ hookup: rows[4].hookup_suggestion, record: rows[4].record });
    if (path.startsWith("/api/references/wire-gauges")) return json(GAUGES[0]);
    if (path === "/api/references/cables/diameters") return json(dia("d-new", "x", "", "", ""));
    if (path.startsWith("/api/references/cables/")) return json(rows[0]);
    if (path.startsWith("/api/references/tech-operations/") && path.endsWith("/reissue")) return json({ cards: [], total: 0, checked: 0, more: 0, twin: "", auto: true, touches: false });
    if (path.startsWith("/api/references/tech-operations/") && path.endsWith("/usage")) {
      return shelf.usage ? json(shelf.usage) : new Response(JSON.stringify({ detail: "нет связи" }), { status: 500, headers: { "Content-Type": "application/json" } });
    }
    if (path.startsWith("/api/references/tech-operations/") && path.endsWith("/archive") && method === "POST") {
      const id = path.split("/")[4];
      shelf.ids.add(id);
      return json({ id, tab: "prov", archived: true, reason: "x" });
    }
    if (path.startsWith("/api/references/tech-operations/") && method === "PATCH") return json(rows[0].record);
    if (path.startsWith("/api/references/tech-operations/") && path.endsWith("/tab") && method === "PUT") return json(rows[0].record);
    if (path.startsWith("/api/references/tech-operations?tab=op")) return json({ metadata: null, records: [
      { id: "o1", tab: "op", display_text: "Резка", source_sheet: "БД.ОП", fields: { opNumber: "CUT_WIRE_auto" } },
      { id: "o2", tab: "op", display_text: "Пайка", source_sheet: "БД.ОП", fields: { opNumber: "SDR_PCB" } },
    ] });
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, records: [] });
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: [
      { id: "cut-a", code: "CUT_WIRE_auto", side: "A", title: "CUT_WIRE_auto | Резка (A)", name: "Резка", category: "Резка", steps: 1, tooling: 1 },
      { id: "cut-b", code: "CUT_WIRE_auto", side: "B", title: "CUT_WIRE_auto | Резка (B)", name: "Резка", category: "Резка", steps: 1, tooling: 1 },
      { id: "strip", code: "STRIP_WIRE", side: "", title: "STRIP_WIRE | Разделка", name: "Разделка", category: "Разделка", steps: 1, tooling: 1 },
    ] });
    if (path === "/api/techcards/connector-families") return json({ items: [{ family: "mf", title: "Micro-Fit", sample: "43025", housing: {} }, { family: "jst", title: "JST", sample: "XH", housing: {} }], match: null });
    throw new Error(`Unexpected request: ${method} ${path}`);
  });
  return calls;
}

// Раскладка колонок пишется в localStorage эффектом таблицы: чистим и до теста, и после размонтирования (cleanup идёт
// после afterEach файла), иначе поздняя запись предыдущего теста попадает в следующий.
beforeEach(() => { window.localStorage.clear(); shelf.ids.clear(); shelf.usage = { places: ["партия FRX.26.0000042"], total: 1, complete: true }; });
afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); });
// The coax table has no hidden column since 25.10; a saved layout with nothing hidden — as a user's own one.
const showAllCoax = (hidden: string[] = []) => window.localStorage.setItem("erp-table:db:cables:coax:2510", JSON.stringify({ hidden }));

it("groups the tabs by what the shop picks from and shows a count on every chip", async () => {
  mockApi();
  render(<ReferencesPage principal={admin} initialTab="mat" />);
  // RD8: the header shows the open group's tabs; every group with its tabs is in the menu «Группа вкладок ▾».
  fireEvent.click(screen.getByRole("button", { name: /^Группа вкладок/ }));
  const nav = screen.getByRole("menu", { name: "Вкладки базы данных" });
  const groups = within(nav).getAllByRole("group").map((group) => ({
    title: group.getAttribute("aria-label"),
    tabs: within(group).getAllByRole("menuitemradio").map((button) => button.firstChild?.textContent),
  }));
  expect(groups).toEqual([
    // БД.ОБ split into six own catalogs (PR #844)
    { title: "Техкарты", tabs: ["Операции", "Оборудование операционное", "Средства измерений", "Оборудование обеспечивающее", "Аппликаторы", "Матрицы", "Инструмент"] },
    // owner 26.10.2026: «Наконечники» — свой список БД.ТЕР сразу за «Терминалами»
    { title: "Разъёмы и контакты", tabs: ["Разъёмы", "Коаксиальные разъёмы", "Терминалы", "Наконечники"] },
    { title: "Кабели и провода", tabs: ["Коаксиальные кабели", "Монтажные провода", "Многожильные кабели", "Кабели Ethernet"] },
    // Heat shrink owns its catalog; the other coverings and consumables remain separate.
    { title: "Материалы", tabs: ["Термоусадка", "Оболочки", "Расходники"] },
    { title: "Соответствия", tabs: ["Домен → поставщик", "Изготовитель → страна", "Сечения AWG ↔ мм²"] },
  ]);
  const chip = (name: string) => within(nav).getByRole("menuitemradio", { name });
  const expected: Array<[string, string]> = [
    ["Операции", "3"], // CUT_WIRE_auto (A/B — one card), STRIP_WIRE, SDR_PCB from БД.ОП
    ["Оборудование операционное", "0"], ["Разъёмы", "2"], ["Коаксиальные разъёмы", "181"], ["Терминалы", "528"],
    ["Коаксиальные кабели", "47"], ["Монтажные провода", "52"], ["Сечения AWG ↔ мм²", "24"], ["Многожильные кабели", "9"],
    ["Домен → поставщик", "1"], ["Изготовитель → страна", "0"],
    ["Термоусадка", "0"], ["Оболочки", "0"], ["Расходники", "0"],
  ];
  for (const [name, n] of expected) await waitFor(() => expect(chip(name).querySelector(".rf-tab-count")).toHaveTextContent(new RegExp(`^${n}$`)));
  expect(screen.queryByText("СПР.КАБ")).toBeNull();
});

it("opens the old tab keys on the tabs that replaced them", async () => {
  mockApi();
  const { unmount } = render(<ReferencesPage principal={admin} initialTab="kab_coax" />);
  expect(await findDbTab(/^Коаксиальные кабели/)).toHaveAttribute("aria-pressed", "true");
  unmount();
  window.localStorage.setItem("erp-db-tab", "prov");
  render(<ReferencesPage principal={admin} />);
  expect(await findDbTab(/^Монтажные провода/)).toHaveAttribute("aria-pressed", "true");
});

it("shows each cable in its own list with the parameters of that list", async () => {
  mockApi();
  render(<ReferencesPage principal={admin} initialTab="cab_coax" />);

  // coax: D1–D3 of the generator's row next to the cable's own parameters; a D-table-only cable is a row too
  expect(await screen.findByText("RG316")).toBeInTheDocument();
  expect(listHead().getByRole("columnheader", { name: "D1 жила, мм" })).toBeInTheDocument();
  expect(screen.getByText("0,5")).toBeInTheDocument();
  expect(listHead().getByRole("columnheader", { name: "D3 оплётка, мм" })).toBeInTheDocument(); // D1–D3 are «нужные» (owner 23.10)
  expect(screen.getAllByText("RG58").length).toBeGreaterThan(0);
  expect(listHead().getByRole("columnheader", { name: "Волновое сопротивление, Ом" })).toBeInTheDocument();
  expect(screen.queryByText("UL1061 22AWG")).toBeNull();
  expect(screen.queryByText("КСПВГ 4x0,20")).toBeNull();

  // one frequency column «Частота до, ГГц» (owner 25.10); the cut-off and the VNA span are the card's, no other one anywhere
  expect(listHead().getByRole("columnheader", { name: "Частота до, ГГц" })).toBeInTheDocument();
  for (const name of ["Рабочая частота, ГГц", "Диапазон частот", "Диапазон VNA", "Частота среза, ГГц", "Карточка", "Вкладка", "Почему здесь"]) {
    expect(screen.queryByRole("columnheader", { name })).toBeNull();
  }

  // hook-up wires: the conductor comes from the size table; an unparsed wire says so
  openDbTab(/^Монтажные провода/);
  expect(await screen.findByText("UL1061 22AWG")).toBeInTheDocument();
  expect(screen.queryByText("RG316")).toBeNull();
  const cell = (cable: string, header: string) => {
    const row = screen.getByText(cable).closest("tr") as HTMLElement;
    const index = screen.getAllByRole("columnheader").findIndex((head) => head.textContent === header);
    return row.querySelectorAll("td")[index];
  };
  // «Серия» — the group header and a column again (owner 25.10: it groups the colours of a mark)
  expect(listHead().getByRole("columnheader", { name: "Серия" })).toBeInTheDocument();
  expect(cell("UL1061 22AWG", "Сечение, мм²")).toHaveTextContent(/^0,35$/); // the size row, not the БД.ПРОВ 0,33
  expect(cell("UL1061 22AWG", "Ø жилы, мм")).toHaveTextContent(/^0,64$/);
  expect(cell("UL1061 22AWG", "Температура, °C")).toHaveTextContent("−10 … +80");
  expect(cell("AGR2 Core 0,3", "Марка провода")).toHaveTextContent("не разобран");
  expect(screen.getByRole("button", { name: /Не разобраны · 2/ })).toBeInTheDocument();

  openDbTab(/^Многожильные кабели/);
  expect(await screen.findByText("КСПВГ 4x0,20")).toBeInTheDocument();
  expect(screen.getByText("КСПВГ")).toBeInTheDocument(); // owner 15.10.2026: one group per mark, not «КСПВ / КСПВГ»
  expect(listHead().getByRole("columnheader", { name: "Число жил" })).toBeInTheDocument();

  // «Прочие кабели» are closed (20.10.2026): no chip, three lists only
  expect(screen.queryByRole("button", { name: /^Прочие кабели/ })).toBeNull();
});

describe("coax column order (owner 23.10: «сделай сортировку нормальную, чтобы своя инфа в своём месте»)", () => {
  const OWN = ["Артикул поставщика", "Цена поставщика, ₽/м", "Дата цены", "Материал жилы", "Материал диэлектрика", "Материал экрана", "Материал оболочки"];
  // an old server: the shared БД.ПРОВ columns, «Изоляция» among them (no column of any list since 23.10)
  const BASE = [...COLUMNS, "Изоляция", "Экран", "Стандарт", "Производители", "Поставщик", "Цвета", "Источник данных"];
  // the coax list's columns (owner 23.10 «Только нужные» + 25.10 per column), in the group order: each diameter next to its
  // layer, one frequency «Частота до», the card's parameters a column even before the БД.ПРОВ has one
  const VISIBLE = [
    "Марка кабеля", "Стандарт", "Производители", "D1 жила, мм", "Материал жилы", "Материал диэлектрика", "D2 диэлектрик, мм",
    "Материал экрана", "D3 оплётка, мм", "Материал оболочки", "Наружный диаметр, мм", "Волновое сопротивление, Ом", "Погонная ёмкость, пФ/м",
    "Частота до, ГГц", "Радиус изгиба неподвижно, мм", "Радиус изгиба многократно, мм", "Масса, г/м",
    "Поставщик", "Артикул поставщика", "Цена поставщика, ₽/м",
  ];
  const withColumns = (columns: string[], own: string[]) => {
    mockApi();
    const answer = vi.mocked(globalThis.fetch).getMockImplementation()!;
    vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => String(input) === "/api/references/cables"
      ? json({ columns, custom_columns: own, counts: { coax: 3, wire: 3, multi: 1 }, rows: ROWS, gauges: GAUGES })
      : answer(input, init));
  };
  const heads = () => listHeads().map((head) => head.textContent ?? "").filter(Boolean);

  it("shows the list's «Только нужные» by default, in the group order", async () => {
    withColumns([...BASE, ...OWN], OWN);
    render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    await screen.findByText("RG316");
    expect(heads()).toEqual(VISIBLE);
  });

  it("has no hidden column: «Колонки» offers the table's columns, «Показать все» adds none, the removed ones are nowhere", async () => {
    withColumns([...BASE, ...OWN], OWN);
    render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    await screen.findByText("RG316");
    fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
    const boxes = within(screen.getByRole("group", { name: "Показывать колонки" })).getAllByRole("checkbox") as HTMLInputElement[];
    expect(boxes.map((box) => box.parentElement?.textContent?.replace(/Удалить$/, ""))).toEqual(VISIBLE);
    expect(boxes.every((box) => box.checked)).toBe(true);
    expect(screen.getByRole("button", { name: "Показать все" })).toBeDisabled();
    for (const gone of ["Цвета", "Дата цены", "Источник данных", "Напряжение макс., В", "Рабочая частота, ГГц", "Частота среза, ГГц", "Диапазон VNA",
      "Диапазон частот", "Карточка", "Вкладка", "Почему здесь"]) expect(heads()).not.toContain(gone);
  });

  it("does not draw the material columns before they are added", async () => {
    showAllCoax();
    withColumns([...BASE, "Артикул поставщика", "Цена поставщика, ₽/м", "Дата цены"], ["Артикул поставщика", "Цена поставщика, ₽/м", "Дата цены"]);
    render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    await screen.findByText("RG316");
    expect(heads()).toEqual(VISIBLE.filter((name) => !name.startsWith("Материал")));
  });

  it("ignores a coax layout saved before the columns of 25.10 (the old keys)", async () => {
    window.localStorage.setItem("erp-table:db:cables:coax:5-2", JSON.stringify({ order: ["__card", "cable"], hidden: [] }));
    window.localStorage.setItem("erp-table:db:cables:coax:2310", JSON.stringify({ hidden: ["D1", "Поставщик"] }));
    withColumns([...BASE, ...OWN], OWN);
    render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    await screen.findByText("RG316");
    expect(heads()).toEqual(VISIBLE);
  });

  it("shows the multicore list's own columns: identification, core insulation, screen type, screen, jacket, supply", async () => {
    withColumns([...BASE, ...OWN, "Материал изоляции жилы"], [...OWN, "Материал изоляции жилы"]);
    render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    await screen.findByText("RG316");
    openDbTab(/^Многожильные кабели/);
    await screen.findByText("КСПВГ 4x0,20");
    expect(heads()).toEqual([
      "Марка кабеля", "Тип провода", "Стандарт", "Производители", "AWG", "Сечение, мм²", "Число жил", "Материал жилы", "Материал изоляции жилы", "Экран",
      "Материал экрана", "Материал оболочки", "Наружный диаметр, мм", "Поставщик", "Артикул поставщика", "Цена поставщика, ₽/м",
    ]);
  });

  it("fills a parameter column from БД.ПРОВ, else from the card; a family card's value is muted «как у»", async () => {
    const family: CableRow = { ...ROWS[1], card: { ...ROWS[0].card!, name: "RG-58", params: { capacitance_pf_m: 101, weight_g_m: 38 } }, card_exact: false };
    const exact: CableRow = { ...ROWS[0], card: { ...ROWS[0].card!, params: { impedance_ohm: 51, capacitance_pf_m: 95, bend_static_mm: 10 } } };
    showAllCoax();
    mockApi([], [exact, family, ROWS[2]]);
    render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    await screen.findByText("RG316");
    const cell = (cable: string, header: string) => {
      const line = screen.getByText(cable, { selector: "td.key strong" }).closest("tr") as HTMLElement;
      const index = screen.getAllByRole("columnheader").findIndex((head) => head.textContent === header);
      return line.querySelectorAll("td")[index] as HTMLElement;
    };
    expect(cell("RG316", "Волновое сопротивление, Ом")).toHaveTextContent(/^50$/); // the БД.ПРОВ cell beats the card's 51
    expect(cell("RG316", "Погонная ёмкость, пФ/м")).toHaveTextContent(/^95$/);
    expect(within(cell("RG316", "Погонная ёмкость, пФ/м")).getByText("95")).toHaveAttribute("title", "по карточке RG-316");
    expect(cell("RG316", "Радиус изгиба неподвижно, мм")).toHaveTextContent(/^10$/);
    expect(cell("RG316", "Масса, г/м")).toHaveTextContent(/^—$/);
    const borrowed = within(cell("RG-58 A/U", "Погонная ёмкость, пФ/м")).getByText("101");
    expect(borrowed).not.toHaveClass("muted"); // one colour in the table (owner 19.10); whose value — in the tooltip
    expect(borrowed).toHaveAttribute("title", "как у RG-58");
    expect(cell("RG58", "Погонная ёмкость, пФ/м")).toHaveTextContent(/^—$/); // no card, no cell
  });

  it("shows the supplier's page of a cable as «открыть» next to the supplier columns", async () => {
    const linked: CableRow = { ...ROWS[0], record: { ...ROWS[0].record!, fields: { ...ROWS[0].record!.fields, "Ссылка": "https://gsm-repiteri.ru/prodazha/cable/kabel-rg-316-50-om" } } };
    const columns = [...BASE, "Артикул поставщика", "Ссылка", "Цена поставщика, ₽/м", "Дата цены"];
    showAllCoax();
    mockApi([], [linked, ROWS[1], ROWS[2]]);
    const answer = vi.mocked(globalThis.fetch).getMockImplementation()!;
    vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => String(input) === "/api/references/cables"
      ? json({ columns, custom_columns: ["Артикул поставщика", "Ссылка", "Цена поставщика, ₽/м", "Дата цены"], counts: { coax: 3, wire: 0, multi: 0 }, rows: [linked, ROWS[1], ROWS[2]], gauges: GAUGES })
      : answer(input, init));
    render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    await screen.findByText("RG316");
    const shown = heads();
    expect(shown.slice(shown.indexOf("Поставщик"))).toEqual(["Поставщик", "Артикул поставщика", "Ссылка", "Цена поставщика, ₽/м"]); // no «Дата цены»
    const link = screen.getByRole("link", { name: "Открыть страницу RG316 у поставщика" });
    expect(link).toHaveTextContent(/^открыть$/);
    expect(link).toHaveAttribute("href", "https://gsm-repiteri.ru/prodazha/cable/kabel-rg-316-50-om");
  });

  it("gives «Частота до» from the cable's cell, else its card's rated frequency, else the top of the card's range — a family card's too (owner 01.12), never the cut-off", () => {
    const own: CableRow = { ...ROWS[0], record: { ...ROWS[0].record!, fields: { ...ROWS[0].record!.fields, "Частота до, ГГц": "2,5" } } };
    expect(coaxMaxGhz(own)).toEqual({ text: "2,5" });
    expect(coaxMaxGhz(ROWS[0])).toEqual({ text: "3", from: "рабочая частота по карточке RG-316" });
    expect(coaxMaxGhz({ ...ROWS[0], card_exact: false })).toEqual({ text: "3", from: "рабочая частота как у RG-316" });
    const unrated = { ...ROWS[0].card!, name: "RG-58", max_operating_ghz: null, span_to_ghz: 1 };
    expect(coaxMaxGhz({ ...ROWS[0], card: unrated })).toEqual({ text: "1", from: "верх диапазона частот по карточке RG-58" });
    expect(coaxMaxGhz({ ...ROWS[0], card: unrated, card_exact: false })).toEqual({ text: "1", from: "верх диапазона частот как у RG-58" });
    expect(coaxMaxGhz({ ...ROWS[0], card: { ...unrated, span_to_ghz: null } })).toBeNull(); // f_c 65,3 is no value
    expect(coaxMaxGhz(ROWS[2])).toBeNull();
  });

  it("shows «Частота до» in the table as the VSWR norm reads it and writes the cell even before the row has it", async () => {
    const calls = mockApi();
    render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    await screen.findByText("RG316");
    const index = screen.getAllByRole("columnheader").findIndex((head) => head.textContent === "Частота до, ГГц");
    const cell = screen.getByText("RG316", { selector: "td.key strong" }).closest("tr")!.querySelectorAll("td")[index] as HTMLElement;
    expect(within(cell).getByText("3")).toHaveAttribute("title", "рабочая частота по карточке RG-316");
    expect(cell).toHaveClass("dt-editable");
    fireEvent.click(cell);
    fireEvent.keyDown(cell, { key: "Enter" });
    const input = within(cell).getByRole("textbox");
    expect(input).toHaveValue("");
    fireEvent.change(input, { target: { value: "6" } });
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() => expect(calls.find((call) => call.method === "PATCH")?.body)
      .toEqual({ edits: [{ field: "Частота до, ГГц", old: "", value: "6" }] }));
  });
});

it("lists coax cables like a catalogue: series groups in order, base mark before its variants, groups start open and collapse", async () => {
  const lmr: CableRow = { id: "w-lmr", kind: "coax", auto_kind: "coax", reason: "тип «коаксиальный»", manual: false, cable: "LMR-195",
    record: wire("w-lmr", { "Марка": "LMR-195" }), dia: null, dia_hint: null };
  mockApi([], [lmr, ...ROWS]);
  // Settle initial fetches and table effects before testing a single user click.
  await act(async () => { plainRender(<ReferencesPage principal={admin} initialTab="cab_coax" />); });
  // A block per family; its heading folds the block, which starts open.
  const rg = await screen.findByRole("button", { name: /^RG58 2$/ });
  // owner 19.10: a group per mark family (RG58 = RG-58 and its A/U); single-row families of a head with no mate go to «Прочие», last
  const lmrGroup = screen.getByRole("button", { name: /^Прочие 2$/ });
  expect(rg.compareDocumentPosition(lmrGroup) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(rg).toHaveAttribute("aria-expanded", "true");
  const marks = screen.getAllByRole("row").map((line) => line.querySelector("td.key")?.textContent).filter(Boolean);
  expect(marks).toEqual(["RG-58 A/U", "RG58", "LMR-195", "RG316"]); // owner 25.10: rows without diameter last in their group
  expect(rg).toHaveAttribute("aria-expanded", "true");
  fireEvent.click(rg);
  expect(rg).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByText("RG-58 A/U")).toBeNull();
  expect(screen.getByText("LMR-195")).toBeInTheDocument();
  fireEvent.click(rg);
  expect(screen.getByText("RG-58 A/U")).toBeInTheDocument();
});

it("opens a coax card a tester reads at the VNA: markers, the source's loss, compatible connectors — nothing else", async () => {
  const connector = (id: string, fields: Record<string, string>) => ({ id, fields: { coaxWire: "RG-316", ...fields } });
  const withConnectors: CableRow = { ...ROWS[0], connectors: [
    connector("k1", { coaxArticle: "S-111L", coaxType: "SMA-male", "Серия": "SMA", "Монтаж": "обжимной", "Ссылка": "https://gsm-repiteri.ru/a", "Цена, ₽": "250" }),
    connector("k2", { coaxArticle: "S-111L NGT", coaxType: "SMA-male", "Серия": "SMA", "Монтаж": "обжимной", "Ссылка": "https://gsm-repiteri.ru/b", "Цена, ₽": "310,5" }),
    connector("k3", { coaxArticle: "BNC-C316P", coaxType: "BNC-male" }),
    connector("k4", { coaxArticle: "SMA-C316J", coaxType: "SMA-female" }),
  ] };
  mockApi([], [withConnectors, ...ROWS.slice(1)]);
  render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
  fireEvent.click(await screen.findByText("RG316"));
  const card = screen.getByRole("region", { name: "Карточка кабеля RG-316" });
  expect(within(card).getByText("проверено по datasheet · достоверность средняя")).toBeInTheDocument();
  // the rated operating limit and the TE11 cut-off are two numbers, never one
  const electrical = screen.getByRole("region", { name: "Электрические" });
  expect(within(electrical).getByText("Частота до").parentElement).toHaveTextContent(/Частота до\s*3 ГГц/);
  expect(within(electrical).getByText("Частота среза").parentElement).toHaveTextContent(/≈ 65,3 ГГц/);
  const markers = within(card).getByRole("table", { name: "Маркеры VNA" });
  expect(within(markers).getByText("КСВН — норма приёмки (предложено)")).toBeInTheDocument();
  expect(within(markers).getByRole("columnheader", { name: "Паспорт ≤" })).toBeInTheDocument();
  const rows = within(markers).getAllByRole("row").slice(1).map((row) => row.textContent);
  expect(rows).toEqual(["433 МГц1,11,4≈ 0,55", "2,45 ГГц1,221,41,65", "Peak — максимум по диапазону1,25——"]);
  // owner 19.10: construction, the card file's connector list and the parameters are not in the card any more
  for (const name of ["Конструкция", "Разъёмы", "Параметры кабеля"]) expect(within(card).queryByRole("table", { name })).toBeNull();
  expect(within(card).queryByText("Волновое сопротивление")).toBeNull();
  // compatible connectors come from БД.КОАКС: series → type, mount, supplier, price, count; SMA before BNC (the shop's order)
  const connectors = within(card).getByRole("table", { name: "Совместимые разъёмы" });
  expect(within(connectors).getByText("из БД.КОАКС · 4")).toBeInTheDocument();
  expect(within(connectors).getAllByRole("row").slice(1).map((row) => [...row.querySelectorAll("td")].map((cell) => cell.textContent)))
    .toEqual([
      ["SMA", "SMA-female", "—", "—", "—", "1"],
      ["", "SMA-male", "обжимной", "gsm-repiteri.ru", "250–310,5", "2"],
      ["BNC", "BNC-male", "—", "—", "—", "1"],
    ]);
  expect(within(connectors).getByText("SMA-male")).toHaveAttribute("title", "S-111L, S-111L NGT");
  const datasheet = within(card).getByRole("table", { name: "Затухание по источнику" });
  expect(datasheet).toHaveTextContent("50,3 дБ/100 фут");
  expect(within(datasheet).queryByRole("columnheader", { name: "t, °C" })).toBeInTheDocument(); // one point has a temperature
  expect(datasheet).toHaveTextContent("интерполяция 400–1000 МГц");
  expect(within(datasheet).getByText("пересчёт")).toBeInTheDocument();
  expect(within(datasheet).queryByRole("columnheader", { name: "Единица" })).toBeNull(); // the unit sits next to the source value, not in a column of its own
  expect(within(datasheet).getByRole("link", { name: "example.test" })).toHaveAttribute("href", "https://example.test/rg316.pdf");
});

describe("coax cable card window (owner 19.10: «нормальная карточка, открывающаяся, с нужными данными»)", () => {
  const FIELDS = {
    "Тип провода": "коаксиальный", "Материал жилы": "SCCS", "Жила: проволок × диаметр, мм": "7 × 0,17", "Материал диэлектрика": "FEP",
    "Материал экрана": "посеребрённая медь", "Материал оболочки": "FEP", "Поставщик": "gsm-repiteri.ru", "Артикул поставщика": "RG316-50",
    "Ссылка": "https://gsm-repiteri.ru/prodazha/cable/rg316", "Цена поставщика, ₽/м": "86", "Дата цены": "2026-10-19",
    "Стандарт": "MIL-C-17/113", "Темп. от, °C": "-55", "Темп. до, °C": "200", "Напряжение, В": "1000",
    "Радиус изгиба неподвижно, мм": "10", "Погонная ёмкость, пФ/м": "96", "Источник данных": "gsm-repiteri.ru, 19.10.2026",
  };
  const full: CableRow = { ...ROWS[0], record: { ...ROWS[0].record!, fields: { ...ROWS[0].record!.fields, ...FIELDS } } };
  const section = (name: string) => within(screen.getByRole("dialog", { name: "Карточка кабеля RG316" })).getByRole("region", { name });
  const value = (scope: HTMLElement, label: string) => within(scope).getByText(label).parentElement!.querySelector("dd")!.textContent;

  it("opens as a window on a row click with the cable's data in sections: construction, electrical, mechanics, then the VNA blocks", async () => {
    mockApi([], [full, ...ROWS.slice(1)]);
    render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    expect(screen.queryByRole("dialog")).toBeNull();
    fireEvent.click(await screen.findByText("RG316"));
    const window_ = within(screen.getByRole("dialog", { name: "Карточка кабеля RG316" })).getByLabelText("Основное");
    // header: family, supplier, article, link, price with its date, standard
    expect(value(window_, "Тип / семейство")).toBe("Гибкий тонкий");
    expect(value(window_, "Поставщик")).toBe("gsm-repiteri.ru");
    expect(value(window_, "Артикул поставщика")).toBe("RG316-50");
    expect(within(window_).getByRole("link", { name: "Открыть страницу RG316 у поставщика" })).toHaveAttribute("href", "https://gsm-repiteri.ru/prodazha/cable/rg316");
    expect(value(window_, "Цена")).toBe("86 ₽/м от 19.10.2026");
    expect(value(window_, "Стандарт")).toBe("MIL-C-17/113");
    expect(value(window_, "Источник данных")).toBe("gsm-repiteri.ru, 19.10.2026"); // no column since 25.10, the card keeps it
    const construction = section("Конструкция");
    expect(value(construction, "Жила (D1)")).toBe("SCCS · 7 × 0,17 · 0,5 мм");
    expect(value(construction, "Диэлектрик (D2)")).toBe("FEP · 1,48 мм");
    expect(value(construction, "Экран (D3)")).toBe("посеребрённая медь · 1,95 мм");
    expect(value(construction, "Оболочка (наружный)")).toBe("FEP · 2,45 мм");
    const electrical = section("Электрические");
    expect(value(electrical, "Волновое сопротивление")).toBe("50 Ом");
    expect(value(electrical, "Погонная ёмкость")).toBe("96 пФ/м");
    expect(value(electrical, "Частота до")).toBe("3 ГГц");
    expect(value(electrical, "Диапазон VNA")).toBe("10 МГц – 3 ГГц"); // the measurement settings — only in the card
    expect(value(electrical, "Частота среза")).toBe("≈ 65,3 ГГц");
    expect(value(electrical, "Затухание")).toBe("≈ 0,55 на 433 МГц · 1,65 на 2,45 ГГц (дБ/м)");
    expect(value(electrical, "Напряжение")).toBe("1000 В");
    const mechanics = section("Механика и условия");
    expect(value(mechanics, "Радиус изгиба неподвижно")).toBe("10 мм");
    expect(value(mechanics, "Температура")).toBe("−55 … +200 °C");
    // the existing blocks stay
    expect(screen.getByRole("table", { name: "Маркеры VNA" })).toBeInTheDocument();
    expect(screen.getByRole("table", { name: "Совместимые разъёмы" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Закрыть карточку" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("shows «—» for what the cable lacks, never an empty value or a raw key", async () => {
    mockApi();
    render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    fireEvent.click(await screen.findByText("RG-58 A/U"));
    const dialog = screen.getByRole("dialog", { name: "Карточка кабеля RG-58 A/U" });
    const window_ = within(dialog).getByLabelText("Основное");
    for (const [name, label] of [["Конструкция", "Жила (D1)"], ["Конструкция", "Диэлектрик (D2)"], ["Электрические", "Погонная ёмкость"],
      ["Электрические", "Частота до"], ["Электрические", "Диапазон VNA"], ["Механика и условия", "Масса"], ["Механика и условия", "Температура"]]) {
      expect(value(within(dialog).getByRole("region", { name }), label)).toBe("—");
    }
    expect(value(window_, "Цена")).toBe("—");
    expect(value(window_, "Поставщик")).toBe("—");
    expect(dialog.textContent).not.toMatch(/undefined|null|NaN/);
  });

  it("opens the existing editor behind «Править» and comes back to the card", async () => {
    mockApi([], [full, ...ROWS.slice(1)]);
    render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    fireEvent.click(await screen.findByText("RG316"));
    fireEvent.click(screen.getByRole("button", { name: "Править" }));
    const window_ = within(screen.getByRole("dialog", { name: "Запись RG316" }));
    expect(window_.getByLabelText("Поставщик")).toHaveValue("gsm-repiteri.ru");
    expect(screen.queryByRole("region", { name: "Конструкция" })).toBeNull();
    fireEvent.click(window_.getByRole("button", { name: "Отмена" }));
    expect(screen.getByRole("region", { name: "Конструкция" })).toBeInTheDocument();
  });
});

it("lists no compatible connectors when БД.КОАКС has none for the cable, with or without a card", async () => {
  mockApi([], [{ ...ROWS[0], connectors: [] }, { ...ROWS[1], connectors: [] }, ROWS[2]]);
  render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
  fireEvent.click(await screen.findByText("RG316"));
  expect(within(screen.getByRole("table", { name: "Совместимые разъёмы" })).getByText("Разъёмов в БД.КОАКС нет")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть карточку" }));
  fireEvent.click(screen.getByText("RG-58 A/U")); // no card: the block stands alone
  expect(screen.queryByRole("region", { name: /Карточка кабеля/ })).toBeNull();
  expect(within(screen.getByRole("table", { name: "Совместимые разъёмы" })).getByText("Разъёмов в БД.КОАКС нет")).toBeInTheDocument();
});

it("names the family when a variant borrows its compatible connectors", async () => {
  const connector = (id: string, fields: Record<string, string>) => ({ id, fields: { coaxWire: "RG-316", ...fields } });
  mockApi([], [{ ...ROWS[0], connectors: [connector("k1", { coaxArticle: "S-111L", coaxType: "SMA-male" })], connectors_family: "RG-316" }, ...ROWS.slice(1)]);
  render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
  fireEvent.click(await screen.findByText("RG316"));
  expect(within(screen.getByRole("table", { name: "Совместимые разъёмы" })).getByText("из БД.КОАКС · как у RG-316 · 1")).toBeInTheDocument();
});

it("structures a hook-up wire from its БД.ПРОВ suggestion and edits a size row", async () => {
  const calls = mockApi();
  render(<ReferencesPage principal={admin} initialTab="cab_wire" />);
  fireEvent.click(await screen.findByText("ПВАМ 0,50"));
  const wireWindow = within(screen.getByRole("dialog", { name: "Провод ПВАМ 0,50" }));
  expect(wireWindow.getByLabelText("Сечение")).toHaveValue("20 AWG · 0,5 мм² · жила Ø 0,81 мм");
  fireEvent.change(wireWindow.getByLabelText("Ø наружный, мм"), { target: { value: "1,6" } });
  fireEvent.click(wireWindow.getByRole("button", { name: /^Сохранить 1/ }));
  await waitFor(() => expect(calls.find((call) => call.path === "/api/references/tech-operations/w-pvam")).toMatchObject({ method: "PATCH", body: { edits: [], hookup: {
    series: "ПВАМ", gauge_id: "g20", insulation: "", outer_d_mm: "1,6", voltage_v: "48", temp_min_c: "", temp_max_c: "", old: null,
  } } }));
  expect(calls.filter((call) => call.method !== "GET")).toHaveLength(1); // the mirrored cells are written by the server

  openDbTab(/^Сечения AWG/);
  // REF-W23: no AWG is «—» with the hint, not a cut «только ГОСТ»
  fireEvent.click(await screen.findByTitle(/^Только ГОСТ/));
  const size = within(screen.getByRole("dialog", { name: "Сечение 0,07 мм²" })); // a small window, not a row unfolded
  expect(size.getByRole("button", { name: "Удалить сечение…" })).toBeInTheDocument(); // no wire on 0,07
  expect(size.getByRole("button", { name: "Сохранить" })).toBeDisabled(); // nothing changed — nothing to write
  fireEvent.change(size.getByLabelText("Ø жилы, мм"), { target: { value: "0,3" } });
  fireEvent.click(size.getByRole("button", { name: /^Сохранить 1/ }));
  await waitFor(() => expect(calls.find((call) => call.path === "/api/references/wire-gauges/g07")).toMatchObject({
    method: "PUT", body: { awg: "", section_mm2: "0,07", conductor_d_mm: "0,3", strands: "" },
  }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Сечение 0,07 мм²" })).toBeNull());
});

describe("hook-up wire window and a mistaken record «В архив»", () => {
  it("opens a wire in a window, asks before closing a changed one and shows the empty numbers as a dash", async () => {
    mockApi();
    render(<ReferencesPage principal={admin} initialTab="cab_wire" />);
    const mark = await screen.findByText("ПВАМ 0,50");
    expect(screen.queryAllByText("—").length).toBeGreaterThan(0);
    fireEvent.click(mark);
    const window = screen.getByRole("dialog", { name: "Провод ПВАМ 0,50" });
    expect(within(window).getByLabelText("Сечение")).toHaveValue("20 AWG · 0,5 мм² · жила Ø 0,81 мм");
    fireEvent.click(within(window).getByRole("button", { name: "Отмена" })); // nothing changed: closes at once
    expect(screen.queryByRole("dialog", { name: "Провод ПВАМ 0,50" })).toBeNull();

    fireEvent.click(screen.getByText("ПВАМ 0,50"));
    fireEvent.change(screen.getByLabelText("Ø наружный, мм"), { target: { value: "1,6" } });
    fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
    expect(screen.getByRole("dialog", { name: "Несохранённые правки" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Вернуться к правкам" }));
    expect(screen.getByLabelText("Ø наружный, мм")).toHaveValue("1,6");
    fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
    fireEvent.click(screen.getByRole("button", { name: "Уйти без сохранения" }));
    expect(screen.queryByRole("dialog", { name: "Провод ПВАМ 0,50" })).toBeNull();
  });

  it("opens «+ Запись» of the wires in a window", async () => {
    mockApi();
    render(<ReferencesPage principal={admin} initialTab="cab_wire" />);
    fireEvent.click(await screen.findByRole("button", { name: "+ Запись" }));
    expect(screen.getByRole("dialog", { name: "Новый монтажный провод" })).toBeInTheDocument();
  });

  it("archives a wire with a reason after showing where it is used; the row leaves the list and «Архив · 1» appears", async () => {
    const calls: Call[] = [];
    mockApi(calls);
    render(<ReferencesPage principal={admin} initialTab="cab_wire" />);
    fireEvent.click(await screen.findByText("ПВАМ 0,50"));
    fireEvent.click(screen.getByRole("button", { name: "В архив…" }));
    const confirm = screen.getByRole("dialog", { name: "В архив: ПВАМ 0,50" });
    expect(await within(confirm).findByText("партия FRX.26.0000042")).toBeInTheDocument(); // information, not a refusal
    const submit = within(confirm).getByRole("button", { name: "В архив" });
    expect(submit).toBeDisabled(); // the reason is required
    fireEvent.change(within(confirm).getByLabelText("Причина"), { target: { value: "дубль марки" } });
    fireEvent.click(submit);
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "В архив: ПВАМ 0,50" })).toBeNull());
    expect(calls.find((call) => call.method === "POST" && call.path.endsWith("/archive"))).toMatchObject({
      path: "/api/references/tech-operations/w-pvam/archive", body: { reason: "дубль марки" } });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Провод ПВАМ 0,50" })).toBeNull());
    expect(screen.queryByText("ПВАМ 0,50")).toBeNull();
    expect(await screen.findByRole("button", { name: "Архив · 1" })).toBeInTheDocument();
  });

  it("archives even when the usage check failed, and says so", async () => {
    mockApi();
    shelf.usage = null;
    render(<ReferencesPage principal={admin} initialTab="cab_wire" />);
    fireEvent.click(await screen.findByText("ПВАМ 0,50"));
    fireEvent.click(screen.getByRole("button", { name: "В архив…" }));
    expect(await screen.findByText(/Не удалось проверить, где используется/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Причина"), { target: { value: "ошибка" } });
    fireEvent.click(screen.getByRole("button", { name: "В архив" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "В архив: ПВАМ 0,50" })).toBeNull());
  });

  it("offers «В архив…» in the coax cable card too", async () => {
    mockApi();
    render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    fireEvent.click(await screen.findByText("RG316"));
    expect(screen.getByRole("button", { name: "В архив…" })).toBeInTheDocument();
  });
});

it("edits D1–D3 right in the coax tab and copies them from the cable's family", async () => {
  const calls = mockApi();
  render(<ReferencesPage principal={admin} initialTab="cab_coax" />);

  fireEvent.click(await screen.findByText("RG316"));
  expect(screen.queryByLabelText("D2 диэлектрик, мм")).toBeNull(); // the card first, the editor behind «Править»
  fireEvent.click(screen.getByRole("button", { name: "Править" }));
  fireEvent.change(screen.getByLabelText("D2 диэлектрик, мм"), { target: { value: "1,5" } });
  fireEvent.click(screen.getByRole("button", { name: /^Сохранить 1/ }));
  await waitFor(() => expect(calls.filter((call) => call.method !== "GET")).toEqual([{ path: "/api/references/tech-operations/w-rg316", method: "PATCH", body: {
    edits: [], diameters: { dia_id: "d-316", old: { D1: "0,5", D2: "1,48", D3: "1,95" }, value: { D1: "0,5", D2: "1,5", D3: "1,95" } },
  } }])); // nothing else changed
  expect(await screen.findByText("«RG316» сохранён")).toBeInTheDocument();
  await waitFor(() => expect(calls.filter((call) => call.path === "/api/references/cables")).toHaveLength(2)); // reloaded

  calls.length = 0;
  fireEvent.click(screen.getByRole("button", { name: "Закрыть карточку" }));
  fireEvent.click(screen.getByText("RG-58 A/U"));
  fireEvent.click(screen.getByRole("button", { name: "Править" }));
  fireEvent.click(screen.getByRole("checkbox", { name: "Пустые D1–D3 — как у RG58: 1 · 2,95 · 3,5" }));
  fireEvent.change(screen.getByLabelText("D1 жила, мм"), { target: { value: "1,1" } }); // what was typed stays
  fireEvent.click(screen.getByRole("button", { name: /^Сохранить 2/ }));
  await waitFor(() => expect(calls.find((call) => call.method === "PATCH")?.body).toEqual({ edits: [],
    diameters: { dia_id: null, old: { D1: "", D2: "", D3: "" }, value: { D1: "1,1", D2: "2,95", D3: "3,5" } },
  }));
});

it("moves a cable to another list from its window, after an ERP question that says its filled values are kept", async () => {
  const calls = mockApi();
  const native = vi.spyOn(window, "confirm");
  render(<ReferencesPage principal={admin} initialTab="cab_wire" />);

  fireEvent.click(await screen.findByText("ПВАМ 0,50"));
  expect(screen.getByText("по правилу: одна жила")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Перенести в"), { target: { value: "multi" } });
  expect(screen.getByText("Заполненные значения строки сохранятся при переносе.")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Перенести в «Многожильные кабели»" }));
  // «Отмена» of the question: nothing is written, the record's window stays as it was
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Перенести «ПВАМ 0,50» в «Многожильные кабели»?" })).getByRole("button", { name: "Отмена" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Перенести в «Многожильные кабели»" })).toBeEnabled());
  expect(calls.filter((call) => call.method !== "GET")).toEqual([]);
  expect(screen.getByLabelText("Перенести в")).toHaveValue("multi");

  fireEvent.click(screen.getByRole("button", { name: "Перенести в «Многожильные кабели»" }));
  const question = await screen.findByRole("dialog", { name: "Перенести «ПВАМ 0,50» в «Многожильные кабели»?" });
  expect(question).toHaveTextContent("Заполненные значения строки сохранятся");
  fireEvent.click(within(question).getByRole("button", { name: "Перенести" }));
  await waitFor(() => expect(calls.filter((call) => call.method !== "GET"))
    .toEqual([{ path: "/api/references/tech-operations/w-pvam", method: "PATCH", body: { edits: [], tab: "cab_multi" } }]));
  expect(native).not.toHaveBeenCalled();
  expect(await screen.findByText("«ПВАМ 0,50» перенесён во вкладку «Многожильные кабели», заполненные значения сохранены")).toBeInTheDocument();
});

it("shows the cable lists read-only without the reference edit right", async () => {
  mockApi();
  render(<ReferencesPage principal={{ ...admin, roles: ["foreman"], access_level: "foreman", permissions: { erpref: "view" } }} initialTab="cab_coax" />);
  fireEvent.click(await screen.findByText("RG316"));
  expect(screen.getByRole("dialog", { name: "Карточка кабеля RG316" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Править" })).toBeNull();
  expect(screen.queryByLabelText("D1 жила, мм")).toBeNull();
  expect(screen.queryByRole("button", { name: "+ Запись" })).toBeNull();
});

it("groups the hook-up wires by series with the series name only in the header, sizes by number, a row per colour", () => {
  const gauge = (id: string, section: number) => ({ id, awg: "", section_mm2: section, conductor_d_mm: null, strands: "", label: `${section} мм²`, wires: 1 });
  const wire = (series: string, mark: string, gauge_id: string, color: string, voltage: number) => ({
    id: `${mark}:${color}`, kind: "wire" as const, auto_kind: "wire" as const, reason: "", manual: false, cable: mark, dia: null, dia_hint: null,
    record: { id: `${mark}:${color}`, tab: "prov" as const, display_text: mark, source_sheet: "БД.ПРОВ", fields: { "Марка": mark, "Цвет": color, "Материал оболочки": "ПВХ-пластикат",
      "Поставщик": "Снабкабель (snabcable.ru)", "Ссылка": "https://snabcable.ru/mounting/mgtf-mgtfe/pv-3-pugv/", "Погонная ёмкость, пФ/м": "" } },
    hookup: { series, gauge_id, insulation: "ПВХ", outer_d_mm: 2, voltage_v: voltage, temp_min_c: -50, temp_max_c: 65 },
  });
  const data = {
    columns: ["Марка", "Цвета", "Цвет", "Материал оболочки", "Поставщик", "Ссылка", "Погонная ёмкость, пФ/м"], custom_columns: ["Ссылка", "Погонная ёмкость, пФ/м"], counts: { coax: 0, wire: 5, multi: 0 }, gauges: [gauge("s10", 10), gauge("s16", 16), gauge("s25", 2.5), gauge("s4", 4)],
    rows: [wire("ПуГВ", "ПуГВ 10", "s10", "синий", 450), wire("ПуГВ", "ПуГВ 16", "s16", "", 450), wire("ПуГВ", "ПуГВ 2,5", "s25", "жёлто-зелёный", 450),
      wire("ПуГВ", "ПуГВ 4", "s4", "красный", 450), wire("ПуГВ", "ПуГВ 2,5", "s25", "белый", 450)],
  } as unknown as Parameters<typeof HookupWireTable>[0]["data"];
  render(<HookupWireTable data={data} canEdit={false} onSaved={() => undefined} onError={() => undefined} kindSelect={() => null} />);

  // «Серия» is a column again (owner 25.10: it groups the colours of a mark); the jacket material right before
  // «Ø наружный» (owner 23.10: core → jacket → outer Ø)
  const heads = listHeads().map((head) => head.textContent);
  expect(heads[heads.indexOf("Ø наружный, мм") - 1]).toBe("Материал оболочки");
  // the монтажные columns (owner 23.10 + 25.10) in the group order, nothing hidden; the structure's «Изоляция» is no column
  expect(heads).toEqual(["Марка провода", "Цвет", "Серия", "AWG", "Сечение, мм²", "Структура жилы", "Ø жилы, мм", "Материал оболочки",
    "Ø наружный, мм", "Напряжение, В", "Температура, °C", "Поставщик", "Ссылка"]);
  expect(heads).not.toContain("Изоляция");
  // the coax parameters are not a column of this list; the supplier's page — «открыть», right after the supplier
  expect(heads).not.toContain("Погонная ёмкость, пФ/м");
  expect(heads[heads.indexOf("Поставщик") + 1]).toBe("Ссылка");
  expect(screen.getAllByRole("link", { name: /^Открыть страницу ПуГВ/ })[0]).toHaveAttribute("href", "https://snabcable.ru/mounting/mgtf-mgtfe/pv-3-pugv/");
  // the header is the series name only; voltage and temperature are in every row (owner 25.10)
  expect(blockLines()).toEqual(["ПуГВ · 5"]);
  expect(screen.queryByText(/450 В|−50 … \+65 °C/)).toBeNull();
  const body = blockRows();
  const cellText = (tr: HTMLElement, header: string) => tr.querySelectorAll("td")[heads.indexOf(header)]?.textContent;
  expect(body.map((tr) => cellText(tr, "Температура, °C"))).toEqual(Array(5).fill("−50 … +65"));
  expect(body.map((tr) => cellText(tr, "Напряжение, В"))).toEqual(Array(5).fill("450"));
  // 2,5 · 4 · 10 · 16, not the text order 10 · 16 · 2,5 · 4
  const marks = blockRows().map((tr) => tr.querySelector("strong")?.textContent);
  expect(marks).toEqual(["ПуГВ 2,5", "ПуГВ 2,5", "ПуГВ 4", "ПуГВ 10", "ПуГВ 16"]);
  // each colour its own row (owner 20.10: «каждый цвет своя строка»): «Цвет» — a dot and the name; no colour — a dash;
  // the multicore list «Цвета» is no column here
  expect(heads).toContain("Цвет");
  expect(heads).not.toContain("Цвета");
  const rows25 = screen.getAllByText("ПуГВ 2,5").map((node) => node.closest("tr") as HTMLElement);
  expect(rows25.map((row) => row.querySelector(".wire-color")?.textContent)).toEqual(["белый", "жёлто-зелёный"]);
  expect(rows25.map((row) => row.querySelectorAll(".wire-dot").length)).toEqual([1, 1]);
  const row16 = screen.getByText("ПуГВ 16").closest("tr") as HTMLElement;
  expect(row16.querySelector(".wire-dot")).toBeNull();
  expect(within(row16).getAllByText("—").length).toBeGreaterThan(0);
});

describe("coax cells edited right in the table (owner 14.10: «ещё бы как-то столбцы отредактировать»)", () => {
  const cellOf = (cable: string, header: string) => {
    const line = screen.getByText(cable, { selector: "td.key strong" }).closest("tr") as HTMLElement;
    const index = screen.getAllByRole("columnheader").findIndex((head) => head.textContent === header);
    return line.querySelectorAll("td")[index] as HTMLElement;
  };
  const type = (cell: HTMLElement, value: string) => {
    fireEvent.click(cell);
    fireEvent.keyDown(cell, { key: "Enter" });
    const input = within(cell).getByRole("textbox");
    fireEvent.change(input, { target: { value } });
    fireEvent.keyDown(input, { key: "Enter" });
    return input;
  };

  it("keeps «Производители» with the identification, «Поставщик» with the supply, and writes a БД.ПРОВ cell with its old value", async () => {
    showAllCoax();
    const calls = mockApi();
    render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    await screen.findByText("RG316");
    const heads = screen.getAllByRole("columnheader").map((head) => head.textContent);
    expect(heads.indexOf("Производители")).toBeLessThan(heads.indexOf("D1 жила, мм"));
    expect(heads.indexOf("Поставщик")).toBeGreaterThan(heads.indexOf("Масса, г/м"));

    type(cellOf("RG316", "Волновое сопротивление, Ом"), "75");
    await waitFor(() => expect(calls.find((call) => call.method === "PATCH")).toMatchObject({
      path: "/api/references/tech-operations/w-rg316",
      body: { edits: [{ field: "Волновое сопротивление, Ом", old: "50", value: "75" }] },
    }));
    await waitFor(() => expect(calls.filter((call) => call.path === "/api/references/cables")).toHaveLength(2)); // reloaded
    expect(screen.queryByText(/сохранён/)).toBeNull(); // no banner per cell
    expect(screen.queryByText("Карточка RG-316")).toBeNull(); // the row did not open
  });

  it("writes D1–D3 of a cell the way the editor does: the old three and the new one", async () => {
    showAllCoax();
    const calls = mockApi();
    render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    await screen.findByText("RG316");
    type(cellOf("RG316", "D2 диэлектрик, мм"), "1,5");
    await waitFor(() => expect(calls.find((call) => call.path === "/api/references/cables/diameters")?.body).toEqual({
      cable: "RG316", dia_id: "d-316", old: { D1: "0,5", D2: "1,48", D3: "1,95" }, value: { D1: "0,5", D2: "1,5", D3: "1,95" },
    }));
  });

  it("keeps the typed value with the reason when the cell was changed meanwhile", async () => {
    mockApi();
    const fetchMock = vi.mocked(globalThis.fetch);
    const answer = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) => init?.method === "PATCH"
      ? new Response(JSON.stringify({ detail: "Не записано ничего — отклонено полей: 1; Экран: запись уже поменяли — откройте её заново" }), { status: 409, headers: { "Content-Type": "application/json" } })
      : answer(input, init));
    render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    await screen.findByText("RG316");
    const input = type(cellOf("RG316", "Наружный диаметр, мм"), "2,5");
    expect(await screen.findByRole("alert")).toHaveTextContent("Ячейку уже поменяли — в таблице свежее значение. Enter запишет ваше, Esc отменит.");
    expect(input).toHaveValue("2,5");
  });

  it("leaves the mark, the card and fields the record lacks to the record window; no edit right — no editable cells", async () => {
    showAllCoax();
    mockApi();
    const { unmount } = render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    await screen.findByText("RG316");
    expect(cellOf("RG316", "Марка кабеля")).not.toHaveClass("dt-editable");
    expect(cellOf("RG316", "Масса, г/м")).not.toHaveClass("dt-editable"); // the БД.ПРОВ row has no such cell: its window adds it
    expect(cellOf("RG316", "Поставщик")).not.toHaveClass("dt-editable");
    expect(cellOf("RG58", "Волновое сопротивление, Ом")).not.toHaveClass("dt-editable"); // a D-table-only cable has no БД.ПРОВ row
    expect(cellOf("RG58", "Частота до, ГГц")).not.toHaveClass("dt-editable");
    expect(cellOf("RG58", "D1 жила, мм")).toHaveClass("dt-editable");
    unmount();

    render(<ReferencesPage principal={{ ...admin, roles: ["foreman"], access_level: "foreman", permissions: { erpref: "view" } }} initialTab="cab_coax" />);
    await screen.findByText("RG316");
    expect(document.querySelector("td.dt-editable")).toBeNull();
  });
});

describe("«+ Столбец» (owner 14.10: «добавить свои столбцы»)", () => {
  it("asks the name in a window, adds the column to the table and lets it be edited in the cell", async () => {
    const calls = mockApi();
    const answer = vi.mocked(globalThis.fetch).getMockImplementation()!;
    let added = false;
    vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/api/references/tech-operations/columns" && init?.method === "POST") {
        calls.push({ path, method: "POST", body: JSON.parse(String(init.body)) });
        added = true;
        return json({ tab: "prov", name: "Полка", records: 7 });
      }
      if (path === "/api/references/cables" && added) {
        calls.push({ path, method: "GET", body: null });
        const rows = ROWS.map((row) => row.record ? { ...row, record: { ...row.record, fields: { ...row.record.fields, "Полка": "" } } } : row);
        return json({ columns: [...COLUMNS, "Цвета", "Полка"], custom_columns: ["Полка"], counts: { coax: 3, wire: 3, multi: 1 }, rows, gauges: GAUGES });
      }
      return answer(input, init);
    });
    render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    await screen.findByText("RG316");
    expect(screen.queryByRole("columnheader", { name: "Полка" })).toBeNull();

    fireEvent.click(inColumns("+ Столбец"));
    const dialog = screen.getByRole("dialog", { name: "Новый столбец" });
    expect(within(dialog).getByRole("button", { name: "Добавить столбец" })).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Название столбца"), { target: { value: "Полка" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Добавить столбец" }));

    expect((await screen.findAllByRole("columnheader", { name: "Полка" }))[0]).toBeInTheDocument();
    expect(calls.find((call) => call.method === "POST")?.body).toEqual({ tab: "cab_coax", name: "Полка" });
    expect(screen.queryByRole("dialog", { name: "Новый столбец" })).toBeNull();

    const line = screen.getByText("RG316", { selector: "td.key strong" }).closest("tr") as HTMLElement;
    const index = screen.getAllByRole("columnheader").findIndex((head) => head.textContent === "Полка");
    const cell = line.querySelectorAll("td")[index] as HTMLElement;
    expect(cell).toHaveClass("dt-editable");
    fireEvent.click(cell);
    fireEvent.keyDown(cell, { key: "Enter" });
    const input = within(cell).getByRole("textbox");
    fireEvent.change(input, { target: { value: "А-12" } });
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() => expect(calls.find((call) => call.method === "PATCH")).toMatchObject({
      path: "/api/references/tech-operations/w-rg316", body: { edits: [{ field: "Полка", old: "", value: "А-12" }] },
    }));
  });

  it("shows the server's reason in the window and keeps it open", async () => {
    mockApi();
    const answer = vi.mocked(globalThis.fetch).getMockImplementation()!;
    vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => String(input).endsWith("/tech-operations/columns")
      ? new Response(JSON.stringify({ detail: "Столбец «Цвета» уже есть в таблице" }), { status: 422, headers: { "Content-Type": "application/json" } })
      : answer(input, init));
    render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    await screen.findByText("RG316");
    fireEvent.click(inColumns("+ Столбец"));
    fireEvent.change(screen.getByLabelText("Название столбца"), { target: { value: "Цвета" } });
    fireEvent.click(screen.getByRole("button", { name: "Добавить столбец" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Столбец «Цвета» уже есть в таблице");
    expect(screen.getByRole("dialog", { name: "Новый столбец" })).toBeInTheDocument();
  });

  it("is on every cable list and hidden without the edit right", async () => {
    mockApi();
    const { unmount } = render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    await screen.findByText("RG316");
    for (const list of ["Монтажные провода", "Многожильные кабели", "Коаксиальные кабели"]) {
      fireEvent.click(screen.getByRole("button", { name: new RegExp(`^${list}`) }));
      await waitFor(() => expect(inColumns("+ Столбец")).toBeInTheDocument());
    }
    unmount();
    render(<ReferencesPage principal={{ ...admin, roles: ["foreman"], access_level: "foreman", permissions: { erpref: "view" } }} initialTab="cab_coax" />);
    await screen.findByText("RG316");
    fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
    expect(screen.queryByRole("button", { name: "+ Столбец" })).toBeNull();
  });
});

describe("«Монтажные провода» and the other cable lists across the base (owner 14.10: «пройдись по базе в целом»)", () => {
  const headerIndex = (name: string) => screen.getAllByRole("columnheader").findIndex((head) => head.textContent === name);
  const cellIn = (mark: string, column: string) =>
    screen.getByText(mark, { selector: "td.key strong" }).closest("tr")!.querySelectorAll("td")[headerIndex(column)] as HTMLElement;

  describe("every cell of a parsed wire like a sheet (owner 16.10: «редактирование везде сделать как в экселе»)", () => {
    const old = { series: "UL1061", gauge_id: "g22", insulation: "ПВХ", outer_d_mm: "1,3", voltage_v: "300", temp_min_c: "-10", temp_max_c: "80" };
    const hookupPut = (calls: Call[]) => calls.find((call) => call.method === "PUT" && call.path.endsWith("/hookup"));
    async function open() {
      const calls = mockApi();
      render(<ReferencesPage principal={admin} initialTab="cab_wire" />);
      await screen.findByText("UL1061 22AWG", { selector: "td.key strong" });
      return calls;
    }

    it("picks the size from «Сечения AWG ↔ мм²» in the cell and writes it with the wire's old values", async () => {
      const calls = await open();
      const cell = cellIn("UL1061 22AWG", "Сечение, мм²");
      fireEvent.click(cell);
      fireEvent.keyDown(cell, { key: "Enter" });
      const select = within(cell).getByRole("combobox", { name: "Сечение, мм²: UL1061 22AWG" });
      expect(within(select).getAllByRole("option").map((option) => option.textContent))
        .toEqual(["0,07 мм²", "22 AWG · 0,35 мм² · жила Ø 0,64 мм", "20 AWG · 0,5 мм² · жила Ø 0,81 мм"]);
      expect(select).toHaveValue("g22");
      fireEvent.keyDown(select, { key: "ArrowDown" });
      fireEvent.change(select, { target: { value: "g20" } });
      expect(hookupPut(calls)).toBeUndefined(); // an arrow only moves the pick
      fireEvent.keyDown(select, { key: "Enter" });
      await waitFor(() => expect(hookupPut(calls)?.body).toEqual({ ...old, gauge_id: "g20", old }));
      expect(cellIn("UL1061 22AWG", "Ø жилы, мм")).toHaveClass("dt-computed"); // by the size, not a cell of its own
      expect(cellIn("ПВАМ 0,50", "Сечение, мм²")).not.toHaveClass("dt-editable"); // not parsed — its window sets it up
    });

    it("pastes «20» into AWG as the size row of 20 AWG", async () => {
      const calls = await open();
      const cell = cellIn("UL1061 22AWG", "AWG");
      fireEvent.click(cell);
      fireEvent.paste(cell, { clipboardData: { getData: () => "20" } });
      await waitFor(() => expect(hookupPut(calls)?.body).toEqual({ ...old, gauge_id: "g20", old }));
    });

    it("types the temperature as «−60 … +200» into the pair; a text that is no range is refused in the cell", async () => {
      const calls = await open();
      const cell = cellIn("UL1061 22AWG", "Температура, °C");
      fireEvent.click(cell);
      fireEvent.keyDown(cell, { key: "ж" });
      const input = within(cell).getByRole("textbox");
      fireEvent.change(input, { target: { value: "жарко" } });
      fireEvent.keyDown(input, { key: "Enter" });
      expect(await within(cell).findByRole("alert")).toHaveTextContent("Температура — «от … до», например −60 … +200");
      expect(hookupPut(calls)).toBeUndefined();
      fireEvent.change(input, { target: { value: "−60 … +200" } });
      fireEvent.keyDown(input, { key: "Enter" });
      await waitFor(() => expect(hookupPut(calls)?.body).toEqual({ ...old, temp_min_c: "-60", temp_max_c: "200", old }));
    });

    it("writes the row's colour typed as text by the palette and «Тип провода» as text; the list is the window's «Вкладка», no column", async () => {
      const calls = await open();
      const color = cellIn("UL1061 22AWG", "Цвет");
      fireEvent.click(color);
      fireEvent.keyDown(color, { key: "Enter" });
      const input = within(color).getByRole("textbox");
      expect(input).toHaveValue("чёрный");
      fireEvent.change(input, { target: { value: " кр " } });
      fireEvent.keyDown(input, { key: "Enter" });
      await waitFor(() => expect(calls.find((call) => call.method === "PATCH")?.body)
        .toEqual({ edits: [{ field: "Цвет", old: "чёрный", value: "красный" }] }));
      expect(cellIn("UL1061 22AWG", "Тип провода")).toHaveClass("dt-editable"); // a column of the монтажные since 25.10
      expect(screen.queryByRole("columnheader", { name: "Вкладка" })).toBeNull();
      expect(screen.queryByRole("columnheader", { name: "Почему здесь" })).toBeNull();
      fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
      expect(screen.queryByRole("checkbox", { name: "Вкладка" })).toBeNull();
    });
  });

  it("shows every multi-core cable at once with every group open, and a header click sorts inside every group", () => {
    // owner 16.10: «раскрыть до конца … выключить ограничение на 300 шт»; 19.10: «сделай просто вверху столбцов сортировку»
    const many: CableRow[] = Array.from({ length: 380 }, (_, index) => {
      const family = index % 2 ? "КСПВГ" : "МКЭШ";
      const mark = `${family} ${index + 2}x0,5`;
      return { id: `m${index}`, kind: "multi", auto_kind: "multi", reason: "жил", manual: false, cable: mark, dia: null, dia_hint: null,
        record: wire(`m${index}`, { "Марка": mark, "Тип провода": "многожильный", "Число жил": String(index + 2), "Наружный диаметр, мм": String((index % 7) + 3) }) };
    });
    const data = { columns: COLUMNS, counts: { coax: 0, wire: 0, multi: many.length }, rows: many, gauges: [] } as unknown as Parameters<typeof CableTable>[0]["data"];
    const { unmount } = render(<CableTable kind="multi" data={data} canEdit={false} onSaved={() => undefined} onError={() => undefined} />);
    expect(blockRows()).toHaveLength(380);
    // the counts are in the block headings (25.10: no «Показано N из M» under the blocks)
    expect(blockLines().map((line) => line.split(" · ")[1])).toEqual(["190", "190"]);
    expect(screen.queryByText(/^Показано/)).toBeNull();
    expect(screen.queryByRole("button", { name: "Показать ещё" })).toBeNull();
    const sections = () => {
      const result: Array<{ name: string; diameters: string[] }> = [];
      // a block per group (25.10): its heading and its own table
      const head = listHeads().findIndex((cell) => cell.textContent?.startsWith("Наружный диаметр, мм"));
      blockTables().forEach((table, index) => result.push({ name: blockLine(blockHeadings()[index]).split(" · ")[0],
        diameters: [...table.querySelectorAll("tbody tr")].map((line) => line.querySelectorAll("td")[head].textContent ?? "") }));
      return result;
    };
    const before = sections();
    expect(before).toHaveLength(2);
    expect(before.map((group) => group.diameters.length)).toEqual([190, 190]); // both groups open to the end
    // a click on the header of any block sorts the rows of every block (25.10: a table per block, one sort)
    fireEvent.click(within(blockTables()[1]).getByRole("button", { name: "Наружный диаметр, мм" }));
    fireEvent.click(within(blockTables()[0]).getByRole("button", { name: /Наружный диаметр, мм/ }));
    expect(blockTables().map((table) => within(table).getByRole("columnheader", { name: /Наружный диаметр, мм/ }).getAttribute("aria-sort"))).toEqual(["descending", "descending"]);
    const after = sections();
    expect(after.map((group) => group.name)).toEqual(before.map((group) => group.name));
    const down = (values: string[]) => [...values].sort((a, b) => Number(b) - Number(a));
    expect(after.map((group) => group.diameters)).toEqual(before.map((group) => down(group.diameters)));
    unmount();
    render(<CableTable kind="multi" data={data} canEdit={false} onSaved={() => undefined} onError={() => undefined} />);
    expect(sections()[0].diameters).toEqual(after[0].diameters); // remembered with the list's layout
  });

  it("has no «Категория» column (a column of no list since 23.10) even from an old server", () => {
    mockApi();
    const row: CableRow = { id: "w-x", kind: "multi", auto_kind: "multi", reason: "жил: 4", manual: false, cable: "ПВ-3 1,5", dia: null, dia_hint: null,
      record: wire("w-x", { "Марка": "ПВ-3 1,5", "Категория": "" }) };
    const data = { columns: ["Марка", "Категория"], counts: { coax: 0, wire: 0, multi: 1 }, rows: [row], gauges: [] } as unknown as Parameters<typeof CableTable>[0]["data"];
    render(<CableTable kind="multi" data={data} canEdit onSaved={() => undefined} onError={() => undefined} />);
    expect(screen.queryByRole("columnheader", { name: "Категория" })).toBeNull();
  });

  it("parses a temperature range the way the shop writes it", () => {
    expect(parseTempRange("−60 … +200")).toEqual({ min: "-60", max: "200" });
    expect(parseTempRange("от -40 до +85 °C")).toEqual({ min: "-40", max: "85" });
    expect(parseTempRange("-60...200")).toEqual({ min: "-60", max: "200" });
    expect(parseTempRange("-60 - 200")).toEqual({ min: "-60", max: "200" });
    expect(parseTempRange("-55–125")).toEqual({ min: "-55", max: "125" });
    expect(parseTempRange("… +80")).toEqual({ min: "", max: "80" });
    expect(parseTempRange("-10,5 … 70")).toEqual({ min: "-10,5", max: "70" });
    expect(parseTempRange("  ")).toEqual({ min: "", max: "" });
    expect(() => parseTempRange("200")).toThrow("например −60 … +200");
    expect(() => parseTempRange("+200 … -60")).toThrow("«от» больше «до»");
  });

  it("writes the outer Ø of a parsed wire in the cell with the wire's old values", async () => {
    const calls = mockApi();
    render(<ReferencesPage principal={admin} initialTab="cab_wire" />);
    await screen.findByText("UL1061 22AWG", { selector: "td.key strong" });
    expect(cellIn("ПВАМ 0,50", "Ø наружный, мм")).not.toHaveClass("dt-editable"); // не разобран — правка в окне провода
    const cell = cellIn("UL1061 22AWG", "Ø наружный, мм");
    fireEvent.click(cell);
    fireEvent.keyDown(cell, { key: "Enter" });
    const input = within(cell).getByRole("textbox");
    fireEvent.change(input, { target: { value: "1,4" } });
    fireEvent.keyDown(input, { key: "Enter" });
    const old = { series: "UL1061", gauge_id: "g22", insulation: "ПВХ", outer_d_mm: "1,3", voltage_v: "300", temp_min_c: "-10", temp_max_c: "80" };
    await waitFor(() => expect(calls.find((call) => call.method === "PUT" && call.path.endsWith("/hookup"))).toEqual({
      path: "/api/references/cables/w-ul/hookup", method: "PUT", body: { ...old, outer_d_mm: "1,4", old },
    }));
  });

  it("has «Без Ø» and «Без цвета» chips on the hook-up wires and «Без Ø» on the multi-core cables", async () => {
    mockApi();
    render(<ReferencesPage principal={admin} initialTab="cab_wire" />);
    await screen.findByText("UL1061 22AWG", { selector: "td.key strong" });
    fireEvent.click(screen.getByRole("button", { name: /^Без Ø · 2/ }));
    expect(screen.queryByText("UL1061 22AWG", { selector: "td.key strong" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^Без цвета · 2/ }));
    expect(screen.getByText("ПВАМ 0,50", { selector: "td.key strong" })).toBeInTheDocument();
    openDbTab(/^Многожильные кабели/);
    await screen.findByText("КСПВГ 4x0,20", { selector: "td.key strong" });
    expect(screen.queryByRole("button", { name: /^Без Ø/ })).toBeNull(); // у всех многожильных Ø есть — чипа нет
  });

  it("removes an empty own БД.ПРОВ column from «Колонки» after a confirm window", async () => {
    const calls = mockApi();
    const answer = vi.mocked(globalThis.fetch).getMockImplementation()!;
    vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
      const path = String(input);
      if (path === "/api/references/tech-operations/columns/remove") {
        calls.push({ path, method: "POST", body: JSON.parse(String(init?.body)) });
        return json({ tab: "prov", name: "Полка", records: 7 });
      }
      if (path === "/api/references/cables") {
        calls.push({ path, method: "GET", body: null });
        const rows = ROWS.map((row) => row.record ? { ...row, record: { ...row.record, fields: { ...row.record.fields, "Полка": "" } } } : row);
        return json({ columns: [...COLUMNS, "Цвета", "Полка"], custom_columns: ["Полка"], counts: { coax: 3, wire: 3, multi: 1 }, rows, gauges: GAUGES });
      }
      return answer(input, init);
    });
    render(<ReferencesPage principal={admin} initialTab="cab_multi" />);
    await screen.findByText("КСПВГ 4x0,20", { selector: "td.key strong" });
    fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
    fireEvent.click(screen.getByRole("button", { name: "Удалить столбец: Полка" }));
    const dialog = screen.getByRole("dialog", { name: "Удалить столбец" });
    fireEvent.click(within(dialog).getByRole("button", { name: "Удалить столбец" }));
    await waitFor(() => expect(calls.find((call) => call.path.endsWith("/columns/remove"))?.body).toEqual({ tab: "cab_multi", name: "Полка" }));
    expect(await screen.findByText("Столбец «Полка» удалён")).toBeInTheDocument();
  });
});

// owner 20.10.2026: «у каждого своя структура» — each list has its own columns, the server sends them per list.
describe("columns of each cable list (БД.ПРОВ cable_kind)", () => {
  const BY_KIND = {
    coax: ["Марка", "Тип провода", "Наружный диаметр, мм", "Волновое сопротивление, Ом", "Материал диэлектрика", "Поставщик", "Полка коакса"],
    wire: ["Марка", "Тип провода", "Сечение, мм2", "AWG", "Число жил", "Наружный диаметр, мм", "Цвета", "Материал оболочки", "Полка проводов"],
    multi: ["Марка", "Тип провода", "Число жил", "Наружный диаметр, мм", "Материал изоляции жилы", "Полка многожильных"],
  };
  const OWN = { coax: ["Материал диэлектрика", "Полка коакса"], wire: ["Материал оболочки", "Полка проводов"], multi: ["Материал изоляции жилы", "Полка многожильных"] };
  const ALL = [...new Set(Object.values(BY_KIND).flat())];
  const withKinds = (calls: Call[] = []) => {
    mockApi(calls);
    const answer = vi.mocked(globalThis.fetch).getMockImplementation()!;
    vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => String(input) === "/api/references/cables"
      ? json({ columns: ALL, custom_columns: [...new Set(Object.values(OWN).flat())], columns_by_kind: BY_KIND, custom_columns_by_kind: OWN,
        counts: { coax: 3, wire: 3, multi: 1 }, rows: ROWS, gauges: GAUGES })
      : answer(input, init));
    return calls;
  };
  const chooser = () => within(screen.getByRole("group", { name: "Показывать колонки" })).getAllByRole("checkbox").map((box) => box.parentElement?.textContent ?? "");

  it("offers in «Колонки» only the columns of the open list", async () => {
    withKinds();
    render(<ReferencesPage principal={admin} initialTab="cab_wire" />);
    await screen.findByText("UL1061 22AWG");
    fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
    let names = chooser();
    expect(names).toContain("Полка проводов");
    for (const alien of ["Полка коакса", "Полка многожильных", "Материал диэлектрика", "Материал изоляции жилы"]) expect(names).not.toContain(alien);

    openDbTab(/^Многожильные кабели/);
    await screen.findByText("КСПВГ 4x0,20");
    fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
    names = chooser();
    expect(names).toContain("Полка многожильных");
    for (const alien of ["Полка проводов", "Полка коакса", "Цвета", "Материал оболочки"]) expect(names).not.toContain(alien);

    openDbTab(/^Коаксиальные кабели/);
    await screen.findByText("RG316");
    fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
    names = chooser();
    expect(names).toContain("Полка коакса");
    expect(names).toContain("Материал диэлектрика");
    for (const alien of ["Полка проводов", "Полка многожильных", "Цвета", "Материал изоляции жилы"]) expect(names).not.toContain(alien);
  });

  it("opens a row's editor with the fields of its own list only", async () => {
    withKinds();
    const multi = ROWS.find((row) => row.kind === "multi")!;
    // a filled value of another list's column that the migration left in the row is not offered
    const was = multi.record!.fields;
    multi.record!.fields = { ...was, "Материал изоляции жилы": "ПВХ", "Цвета": "серый" };
    onTestFinished(() => { multi.record!.fields = was; });
    render(<ReferencesPage principal={admin} initialTab="cab_multi" />);
    fireEvent.click(await screen.findByText("КСПВГ 4x0,20"));
    const window_ = within(screen.getByRole("dialog", { name: "Запись КСПВГ 4x0,20" }));
    expect(window_.getByLabelText("Материал изоляции жилы")).toHaveValue("ПВХ");
    expect(window_.queryByLabelText("Цвета")).toBeNull();
    expect(window_.queryByLabelText("Полка проводов")).toBeNull();
  });

  it("«+ Столбец» and the removal go to the list's own base (tab), «+ Запись» creates a row of that list", async () => {
    const calls = withKinds();
    const answer = vi.mocked(globalThis.fetch).getMockImplementation()!;
    vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => {
      const path = String(input);
      if (init?.method === "POST" && path.startsWith("/api/references/tech-operations")) {
        calls.push({ path, method: "POST", body: JSON.parse(String(init.body)) });
        return json({ tab: "prov", name: "Х", records: 1, id: "new", display_text: "Новый", fields: {}, source_sheet: "БД.ПРОВ" });
      }
      return answer(input, init);
    });
    render(<ReferencesPage principal={admin} initialTab="cab_multi" />);
    await screen.findByText("КСПВГ 4x0,20");
    fireEvent.click(inColumns("+ Столбец"));
    const dialog = screen.getByRole("dialog", { name: "Новый столбец" });
    fireEvent.change(within(dialog).getByLabelText("Название столбца"), { target: { value: "Полка Х" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Добавить столбец" }));
    await waitFor(() => expect(calls.find((call) => call.path.endsWith("/columns"))?.body).toEqual({ tab: "cab_multi", name: "Полка Х" }));

    fireEvent.click(screen.getByRole("button", { name: "Удалить столбец: Полка многожильных" }));
    fireEvent.click(within(screen.getByRole("dialog", { name: "Удалить столбец" })).getByRole("button", { name: "Удалить столбец" }));
    await waitFor(() => expect(calls.find((call) => call.path.endsWith("/columns/remove"))?.body).toEqual({ tab: "cab_multi", name: "Полка многожильных" }));

    fireEvent.click(screen.getByRole("button", { name: "+ Запись" }));
    fireEvent.change(within(screen.getByRole("dialog", { name: "Новая запись кабеля" })).getByLabelText(/^Марка/), { target: { value: "ПВС 3x1" } });
    fireEvent.click(screen.getByRole("button", { name: "Сохранить запись" }));
    await waitFor(() => expect(calls.find((call) => call.path === "/api/references/tech-operations")?.body)
      .toMatchObject({ tab: "cab_multi", fields: { "Марка": "ПВС 3x1" } }));
  });

  it("keeps the user's «Колонки» choice of the coax list across a reload; a removed column is not offered", async () => {
    withKinds();
    const first = render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    await screen.findByText("RG316");
    expect(listHead().getByRole("columnheader", { name: "Полка коакса" })).toBeInTheDocument(); // a new own column is shown
    fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
    expect(screen.queryByRole("checkbox", { name: "Диапазон VNA" })).toBeNull();
    fireEvent.click(screen.getByRole("checkbox", { name: "Поставщик" })); // switched off by the user
    expect(screen.queryByRole("columnheader", { name: "Поставщик" })).toBeNull();
    first.unmount();

    render(<ReferencesPage principal={admin} initialTab="cab_coax" />);
    await screen.findByText("RG316");
    expect(screen.queryByRole("columnheader", { name: "Поставщик" })).toBeNull();
    expect(listHead().getByRole("columnheader", { name: "Частота до, ГГц" })).toBeInTheDocument();
  });
});

describe("columns removed from a list 25.10 (owner: «всё, что без галочки, удаляй»)", () => {
  const REMOVED = { coax: ["Цвета", "Напряжение, В", "Источник данных"], wire: ["Закупок", "Источник данных", "Дата цены"],
    multi: ["Цвета", "Дата цены", "Источник данных"] };
  const withRemoved = () => {
    mockApi();
    const answer = vi.mocked(globalThis.fetch).getMockImplementation()!;
    vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => String(input) === "/api/references/cables"
      ? json({ columns: COLUMNS, columns_by_kind: { coax: COLUMNS, wire: [...COLUMNS, "Цвет", "Поставщик"], multi: COLUMNS },
        custom_columns_by_kind: { coax: [], wire: [], multi: [] }, removed_columns_by_kind: REMOVED,
        counts: { coax: 3, wire: 3, multi: 1 }, rows: ROWS, gauges: GAUGES })
      : answer(input, init));
  };

  it("keeps a removed value of an existing row in its editor, offers none of them to a new row", async () => {
    withRemoved();
    const multi = ROWS.find((row) => row.kind === "multi")!;
    const was = multi.record!.fields;
    multi.record!.fields = { ...was, "Цвета": "серый", "Источник данных": "Паритет, 15.10.2026" };
    onTestFinished(() => { multi.record!.fields = was; });
    render(<ReferencesPage principal={admin} initialTab="cab_multi" />);
    expect(screen.queryByRole("columnheader", { name: "Цвета" })).toBeNull();
    fireEvent.click(await screen.findByText("КСПВГ 4x0,20"));
    const window_ = within(screen.getByRole("dialog", { name: "Запись КСПВГ 4x0,20" }));
    expect(window_.getByLabelText("Цвета")).toHaveValue("серый");
    expect(window_.getByLabelText("Источник данных")).toHaveValue("Паритет, 15.10.2026");

    fireEvent.click(screen.getByRole("button", { name: "+ Запись" }));
    const dialog = screen.getByRole("dialog", { name: "Новая запись кабеля" });
    expect(within(dialog).queryByLabelText("Цвета")).toBeNull();
    expect(within(dialog).queryByLabelText("Источник данных")).toBeNull();
    expect(within(dialog).getByLabelText(/^Марка/)).toBeInTheDocument();
  });

  it("shows «Источник данных» in a монтажный wire's window, not in the table", async () => {
    withRemoved();
    const wireRow = ROWS.find((row) => row.id === "w-ul")!;
    const was = wireRow.record!.fields;
    wireRow.record!.fields = { ...was, "Источник данных": "Склад ЦАР", "Закупок": "4" };
    onTestFinished(() => { wireRow.record!.fields = was; });
    render(<ReferencesPage principal={admin} initialTab="cab_wire" />);
    await screen.findByText("UL1061 22AWG", { selector: "td.key strong" });
    for (const name of ["Источник данных", "Закупок", "Дата цены", "Вкладка", "Почему здесь"]) expect(screen.queryByRole("columnheader", { name })).toBeNull();
    fireEvent.click(screen.getByText("UL1061 22AWG", { selector: "td.key strong" }));
    expect(screen.getByLabelText("Источник данных")).toHaveValue("Склад ЦАР");
    expect(screen.getByLabelText("Закупок")).toHaveValue("4");
  });
});
