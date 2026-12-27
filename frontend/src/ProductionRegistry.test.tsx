import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { tableText, writeSaved } from "./DataTable";
import { EXPORT_CAP, ProductionRegistry, counter, flatColumns, fullDay, groupColumns, isDay, mergeRows, orderNote, orderedPeriod, periodText, span, sparseColumns, stickyColumns } from "./ProductionRegistry";
import { itemColumns, normSource, planLine, vswrModeText, vswrPlanText } from "./RegistryKbCard";
import type { KbCard, KbPlan, RegistryGroup, RegistryItem, RegistryPage } from "./productionRegistryApi";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => {
  vi.restoreAllMocks();
  window.sessionStorage.clear();
  window.history.replaceState({}, "", "/");
});

const counts = (patch: Partial<RegistryGroup["counts"]> = {}): RegistryGroup["counts"] => ({
  "В работе": 0, "Принято ОТК": 0, "Сдано на ГП": 0, "Отгружено": 0, "Брак": 0, "На доработке": 0, "Задание отменено": 0, ...patch,
});

const COAX: RegistryGroup = {
  key: "591К.3␟КБ1", project: "591К.3", item: "КБ1", name: "Кабель ВЧ RG-316, SMA–SMA",
  tasks: [{ id: "t1", number: "ПЗ-000123", quantity: 3, cancelled: false }], quantity: 3, items: 3,
  counts: counts({ "В работе": 2, "Принято ОТК": 1 }), numbered: 3, measured: 1, passed: 1, passports: 1,
  controls: ["vswr"], date_from: "2026-11-30", date_to: "2026-12-01", last: "2026-12-01T10:00:00+00:00", cancelled: false,
  no_serials: false, unnumbered: 0, archive: 0, no_qc: 0, goods: null,
};
const HARNESS: RegistryGroup = {
  ...COAX, key: "713К.4␟КБ2", project: "713К.4", item: "КБ2", name: "Жгут питания", controls: ["visual", "continuity"],
  tasks: [{ id: "t2", number: "ПЗ-000124", quantity: 2, cancelled: false }], quantity: 2, items: 2, passports: 0,
  counts: counts({ "Принято ОТК": 2 }), measured: 2, passed: 2,
};

const ITEM: RegistryItem = {
  serial_id: "s1", factory_number: "FRX.591К.3.КБ1.1", position: 1, project: "591К.3", item: "КБ1", name: COAX.name,
  task_id: "t1", task_number: "ПЗ-000123", task_cancelled: false, archive: false, etk_revision: 4, status: "Принято ОТК", stored_status: "Принято ОТК", derived: false, no_qc: false, date: "2026-12-01",
  checks: { visual: { result: "ok", value: "", checked_by: "Иванова А. А.", checked_at: "2026-12-01T09:00:00+01:00" } },
  vswr: { max_vswr: 1.27, max_vswr_mhz: 2400, norm: 1.3, verdict: "pass", verdict_name: "Годно", loss_db: 0.62, loss_norm_db: 2.4,
    loss_verdict: "pass", loss_verdict_name: "Годно", measured_at: "2026-12-01T09:00:00+01:00" },
  qc: { state: "accepted", state_name: "Годен", decided_at: "2026-12-01T10:00:00+01:00", inspector: "Иванова А. А.", defect_number: null },
  passport: { version: 1, issued_at: "2026-12-01T10:01:00+01:00", pdf_url: "/api/production/vswr/tasks/t1/serials/1/passport.pdf", public_url: "" },
  box: { number: "К-15", code: null }, goods: null,
};

const COAX_PLAN: KbPlan = {
  task_number: "ПЗ-000123", etk: { item_index: "КБ1", product_name: COAX.name, revision: 4, current_revision: 4 },
  checks: [
    { kind: "visual", title: "Внешний осмотр", criterion: "без типовых дефектов операций по СТО", source: "СТО ФРАК-003-2026, разд. 5.2", tools: "лупа 4×", required: true },
    { kind: "vswr", title: "КСВН", criterion: "≤ 1,30 в полосе 1000–3000 МГц", source: "СТО ФРАК-002-2026 п. 13.3", tools: "ВАЦ (S11, S22)", required: true },
    { kind: "passport", title: "Паспорт", criterion: "PDF по ВАЦ на изделие", source: "ЭТК «Паспорт по ВАЦ»", tools: "—", required: false },
  ],
  vswr: { mode: "all", every: null, norm: 1.3, band_mhz: [1000, 3000], norm_status: "ok", norm_reason: "", basis: "", source: "computed",
    loss_norm_db: 2.4, loss_reason: "" },
  instruments: [{ name: "Анализатор цепей S50180", number: "СИ.034", purpose: "КСВН" }], missing_instruments: [],
};
const HARNESS_PLAN: KbPlan = {
  ...COAX_PLAN, task_number: "ПЗ-000124", vswr: null, instruments: [],
  checks: [
    { kind: "visual", title: "Внешний осмотр", criterion: "без типовых дефектов", source: "СТО ФРАК-001-2026", tools: "визуально", required: true },
    { kind: "continuity", title: "Прозвонка цепей", criterion: "все цепи по таблице соединений КД", source: "КД (Э4)", tools: "мультиметр", required: true },
  ],
};

function page(groups: RegistryGroup[]): RegistryPage {
  return { groups, total: groups.length, items: groups.reduce((sum, group) => sum + group.items, 0), offset: 0, limit: 100,
    projects: ["591К.3", "713К.4"], counts: counts({ "В работе": 2, "Принято ОТК": 3 }) };
}

const HARNESS_ITEM: RegistryItem = { ...ITEM, serial_id: "s9", factory_number: "FRX.713К.4.КБ2.1", project: "713К.4", item: "КБ2", name: HARNESS.name,
  task_number: "ПЗ-000124", vswr: null, passport: null };

function serve(calls: string[] = []) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = decodeURIComponent(String(input));
    calls.push(path);
    if (path.startsWith("/api/production/registry/items")) {
      return json({ rows: [ITEM, HARNESS_ITEM], total: 2, offset: 0, limit: 100, counts: counts({ "Принято ОТК": 2 }) });
    }
    if (path.startsWith("/api/production/registry/kb")) {
      const coax = path.includes("item=КБ1");
      const card: KbCard = coax
        ? { ...COAX, shown: 1, offset: 0, limit: 200, plan_error: "", plan: COAX_PLAN, columns: ["visual", "vswr", "passport"], rows: [ITEM] }
        : { ...HARNESS, shown: 1, offset: 0, limit: 200, plan_error: "", plan: HARNESS_PLAN, columns: ["visual", "continuity"],
          rows: [{ ...ITEM, serial_id: "s9", factory_number: "FRX.713К.4.КБ2.1", item: "КБ2", vswr: null, passport: null,
            checks: { visual: ITEM.checks.visual, continuity: { result: "fail", value: "обрыв цепи 3", checked_by: "Иванова А. А.", checked_at: null } } }] };
      return json(card);
    }
    return json(page([COAX, HARNESS]));
  });
  return calls;
}

it("lists one row per КБ under its order, with counts by status, checked items, passports and period", async () => {
  const calls = serve();
  render(<ProductionRegistry />);
  const row = (await screen.findByText("Кабель ВЧ RG-316, SMA–SMA")).closest("tr")!;
  for (const text of ["КБ1", "1 из 3", "30.11 — 01.12.2026"]) expect(row).toHaveTextContent(text);
  // Задания — в карточке КБ: колонкой только по «Колонки», чтобы список входил в 16".
  expect(row).not.toHaveTextContent("ПЗ-000123");
  expect(screen.getByText(/Заказ 591К\.3/)).toBeInTheDocument();
  expect(screen.getByText(/Заказ 713К\.4/)).toBeInTheDocument();
  expect(calls[0]).toBe("/api/production/registry?limit=100");
  expect(screen.queryByRole("tab", { name: /Задание отменено/ })).not.toBeInTheDocument();
  // «Контроль», «Без №», «Архив» — по «Колонки» и в Excel: на 16" список без прокрутки вбок.
  for (const name of [/^Контроль/, /^Без №/, /^Архив/]) expect(screen.queryByRole("columnheader", { name })).not.toBeInTheDocument();
});

it("opens the КБ card on a row click — the list itself never grows a second table", async () => {
  serve();
  render(<ProductionRegistry />);
  const row = (await screen.findByText("Кабель ВЧ RG-316, SMA–SMA")).closest("tr")!;
  expect(row).toHaveAttribute("title", "Карточка КБ 591К.3 · КБ1");
  fireEvent.click(row);
  const card = await screen.findByRole("dialog", { name: "КБ КБ1 · 591К.3" });
  expect(await within(card).findByRole("region", { name: "Изделия КБ КБ1" })).toBeInTheDocument();
  expect(document.querySelector("tr.detail")).toBeNull();
  expect(screen.getAllByRole("region", { name: /^Изделия КБ/ })).toHaveLength(1);
});
it("shows the full item columns in the КБ card: checks of the plan, VSWR and loss, box — continuity only for a harness", async () => {
  serve();
  render(<ProductionRegistry />);
  fireEvent.click(await screen.findByText("Кабель ВЧ RG-316, SMA–SMA"));
  const coax = within(await screen.findByRole("dialog", { name: "КБ КБ1 · 591К.3" }));
  const items = within(await coax.findByRole("region", { name: "Изделия КБ КБ1" }));
  expect(items.getByRole("columnheader", { name: /Затухание ≤ 2,4 дБ/ })).toBeInTheDocument();
  expect(items.getByRole("columnheader", { name: /Осмотр/ })).toBeInTheDocument();
  expect(items.queryByRole("columnheader", { name: /Прозвонка|Готовая продукция/ })).not.toBeInTheDocument();
  for (const text of ["1,27", "0,62", "годно", "К-15"]) expect(items.getByText("FRX.591К.3.КБ1.1").closest("tr")).toHaveTextContent(text);
  fireEvent.click(coax.getByRole("button", { name: "Закрыть" }));
  fireEvent.click(await screen.findByText("Жгут питания"));
  const harness = within(await screen.findByRole("region", { name: "Изделия КБ КБ2" }));
  expect(harness.getByRole("columnheader", { name: /Прозвонка/ })).toBeInTheDocument();
  expect(harness.queryByRole("columnheader", { name: /КСВН|Затухание/ })).not.toBeInTheDocument();
  expect(harness.getByText("не годно · обрыв цепи 3")).toBeInTheDocument();
});

it("opens the КБ card with what is measured and how, the norm source and the method links", async () => {
  serve();
  render(<ProductionRegistry />);
  fireEvent.click(await screen.findByText("Кабель ВЧ RG-316, SMA–SMA"));
  const card = await screen.findByRole("dialog", { name: "КБ КБ1 · 591К.3" });
  // Изделия — сразу; план ОТК — своя вкладка.
  expect(await within(card).findByRole("region", { name: "Изделия КБ КБ1" })).toBeInTheDocument();
  fireEvent.click(within(card).getByRole("tab", { name: /План ОТК/ }));
  expect(await within(card).findByText("≤ 1,30 в полосе 1000–3000 МГц")).toBeInTheDocument();
  expect(within(card).getByText((_, element) => element?.tagName === "DD" && /^каждое изделие · норма ≤ 1,3 · 1\s?000–3\s?000 МГц$/.test(element.textContent ?? ""))).toBeInTheDocument();
  expect(within(card).getByText("≤ 2,4 дБ")).toBeInTheDocument();
  expect(within(card).getAllByRole("link", { name: "СТО ФРАК-002-2026" })[0]).toHaveAttribute("href", "?section=quality&tab=methods&doc=sto-002");
  expect(within(card).getAllByRole("link", { name: "СТО ФРАК-003-2026" })[0]).toHaveAttribute("href", "?section=quality&tab=methods&doc=sto-003");
  // Коаксиальный осмотр — по СТО-003, не по СТО-001; КСВН — метод СТО-002 и критерии СТО-003.
  expect(within(card).queryByRole("link", { name: "СТО ФРАК-001-2026" })).toBeNull();
  expect(within(card).getByText(/СИ\.034 Анализатор цепей S50180/)).toBeInTheDocument();
  expect(within(card).queryByRole("region", { name: "Изделия КБ КБ1" })).not.toBeInTheDocument();
});

it("hides cancelled tasks until asked and then offers their status", async () => {
  const calls = serve();
  render(<ProductionRegistry />);
  await screen.findByText("Жгут питания");
  fireEvent.click(screen.getByLabelText("Отменённые задания"));
  await waitFor(() => expect(calls.at(-1)).toContain("cancelled=true"));
  fireEvent.click(await screen.findByRole("tab", { name: /Задание отменено/ }));
  await waitFor(() => expect(calls.at(-1)).toContain("status=Задание+отменено"));
  fireEvent.click(screen.getByLabelText("Отменённые задания"));
  await waitFor(() => expect(calls.at(-1)).not.toContain("cancelled"));
  expect(calls.at(-1)).not.toContain("status=");
});

it("asks the server for the project, period and search the user picks", async () => {
  const calls = serve();
  render(<ProductionRegistry />);
  await screen.findByText("Жгут питания");
  fireEvent.change(screen.getByLabelText("Проект"), { target: { value: "713К.4" } });
  await waitFor(() => expect(calls.at(-1)).toContain("project=713К.4"));
  fireEvent.change(screen.getByLabelText("Период с"), { target: { value: "2026-11-01" } });
  await waitFor(() => expect(calls.at(-1)).toContain("date_from=2026-11-01"));
  expect(screen.getByText("с 01.11.2026")).toBeInTheDocument();
  fireEvent.change(screen.getByRole("searchbox", { name: "Поиск" }), { target: { value: "КБ1.1" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await waitFor(() => expect(calls.at(-1)).toContain("q=КБ1.1"));
});

it("keeps the КБ the server found by a factory number or a project that no column shows", async () => {
  const calls = serve();
  render(<ProductionRegistry />);
  await screen.findByText("Жгут питания");
  for (const q of ["FRX.713К.4.КБ2.1", "713К.4"]) {
    fireEvent.change(screen.getByRole("searchbox", { name: "Поиск" }), { target: { value: q } });
    fireEvent.click(screen.getByRole("button", { name: "Найти" }));
    await waitFor(() => expect(calls.at(-1)).toContain(`q=${q}`));
    expect(await screen.findByText("Жгут питания")).toBeInTheDocument();
    expect(screen.getByText("Кабель ВЧ RG-316, SMA–SMA")).toBeInTheDocument();
  }
});

it("keeps the status tab in the address and reopens it after F5 (SHELL-21)", async () => {
  window.history.replaceState({}, "", "/?section=registry");
  const calls = serve();
  const first = render(<ProductionRegistry />);
  await screen.findByText("Кабель ВЧ RG-316, SMA–SMA");
  fireEvent.click(screen.getByRole("tab", { name: /Принято ОТК/ }));
  expect(new URLSearchParams(window.location.search).get("status")).toBe("Принято ОТК");
  first.unmount();

  render(<ProductionRegistry />);
  await waitFor(() => expect(calls.at(-1)).toContain("status=Принято+ОТК"));
  expect(await screen.findByRole("tab", { name: /Принято ОТК/ })).toHaveAttribute("aria-selected", "true");
  fireEvent.click(screen.getByRole("tab", { name: /Все/ }));
  expect(window.location.search).toBe("?section=registry");
  window.history.replaceState({}, "", "/");
});

it("words the period, the VSWR mode and the plan line", () => {
  expect(periodText("", "")).toBe("за всё время");
  expect(periodText("2026-11-01", "2026-11-30")).toBe("01.11.2026 — 30.11.2026");
  expect(vswrModeText({ ...COAX_PLAN.vswr!, mode: "sample", every: 10 })).toBe("1 из 10");
  expect(vswrModeText({ ...COAX_PLAN.vswr!, mode: "none" })).toBe("не проверять");
  expect(planLine({ plan: HARNESS_PLAN, tasks: HARNESS.tasks, plan_error: "" })).toBe("ЭТК ред. 4 · Осмотр · Прозвонка");
  expect(planLine({ plan: null, tasks: HARNESS.tasks, plan_error: "" })).toBe("ЭТК не выпущена");
  expect(planLine({ plan: null, tasks: [], plan_error: "" })).toBe("Задание не запущено");
  expect(planLine({ plan: null, tasks: HARNESS.tasks, plan_error: "справочник недоступен" })).toBe("План ОТК не собран");
  expect(normSource({ ...COAX_PLAN.vswr!, source: "customer", basis: "КД 591К.3" })).toBe("норма заказчика из КД · КД 591К.3");
  expect(normSource({ ...COAX_PLAN.vswr!, source: "computed", basis: "" })).toBe("по разъёмам и кабелю (генератор ЭТК)");
  expect(normSource({ ...COAX_PLAN.vswr!, source: "ЭТК 591К.3.КБ1", basis: null })).toBe("ЭТК 591К.3.КБ1");
});

it("says the registry did not load instead of hanging", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ detail: "Недостаточно прав для раздела" }, 403));
  render(<ProductionRegistry />);
  expect(await screen.findByRole("alert")).toHaveTextContent(/Недостаточно прав|Реестр изделий не загрузился/);
});

it("loads the КБ card with the list filters and exports its items", async () => {
  const calls = serve();
  render(<ProductionRegistry />);
  await screen.findByText("Жгут питания");
  fireEvent.click(screen.getByRole("tab", { name: /Принято ОТК/ }));
  await waitFor(() => expect(calls.at(-1)).toContain("status=Принято+ОТК"));
  fireEvent.click(await screen.findByText("Кабель ВЧ RG-316, SMA–SMA"));
  const card = await screen.findByRole("dialog", { name: "КБ КБ1 · 591К.3" });
  // Статус списка — вкладкой карточки (её можно сбросить), один счётчик под изделиями.
  expect(await within(card).findByText(/^Найдено 1 из 3$/)).toBeInTheDocument();
  expect(within(card).getByRole("tab", { name: /Принято ОТК/ })).toHaveAttribute("aria-selected", "true");
  expect(within(within(card).getByRole("region", { name: "Изделия КБ КБ1" })).getByRole("button", { name: "Excel" })).toBeInTheDocument();
  const kb = calls.filter((path) => path.startsWith("/api/production/registry/kb"));
  expect(kb).toHaveLength(1);
  expect(kb[0]).toContain("status=Принято+ОТК");
});
it("shows the КБ without a plan when the ETK plan could not be built", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.startsWith("/api/production/registry/kb")) {
      return json({ ...COAX, shown: 3, offset: 0, limit: 200, plan: null, plan_error: "план ОТК задания ПЗ-000123 не собран: справочник недоступен",
        columns: ["vswr"], rows: [ITEM] } satisfies KbCard);
    }
    return json(page([COAX]));
  });
  render(<ProductionRegistry />);
  fireEvent.click(await screen.findByText("Кабель ВЧ RG-316, SMA–SMA"));
  const card = within(await screen.findByRole("dialog"));
  expect(await card.findByText("План ОТК не собран")).toBeInTheDocument();   // шапка: ЭТК
  fireEvent.click(card.getByRole("tab", { name: /План ОТК/ }));
  expect(await card.findByText(/справочник недоступен/)).toBeInTheDocument();
  fireEvent.click(card.getByRole("tab", { name: /Изделия/ }));
  expect(card.getAllByText(/План ОТК не собран/).length).toBeGreaterThan(0);
  expect(within(card.getByRole("region", { name: "Изделия КБ КБ1" })).getByRole("columnheader", { name: /^КСВН/ })).toBeInTheDocument();
});

const SHIPPED: RegistryGroup = {
  ...COAX, key: "591К.3␟КБ3", item: "КБ3", name: "Кабель отгруженный", counts: counts({ "Принято ОТК": 0, "Сдано на ГП": 1, "Отгружено": 2 }),
  no_qc: 2, goods: { grn: "ГРН-000042", ordered: 3, accepted: 3, packed: 2, sent: 2, state: "Частично отгружено", shipped_at: "2026-12-05" },
};
const BARE: RegistryGroup = {
  ...COAX, key: "228К.21␟КБ1", project: "228К.21", item: "КБ1", name: "Шлейф без номеров", tasks: [], quantity: 2000, items: 0, numbered: 0,
  measured: 0, passed: 0, passports: 0, controls: [], counts: counts({ "Сдано на ГП": 500, "Отгружено": 1500 }), no_serials: true,
  date_from: "2026-10-02", date_to: "2026-10-09",
  goods: { grn: "ГРН-000007", ordered: 2000, accepted: 2000, packed: 2000, sent: 1500, state: "Частично отгружено", shipped_at: "2026-10-09" },
};

it("offers the «Отгружено» tab, tags КБ without serials, puts «без ОТК» in its own column and hides empty columns", async () => {
  const calls: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    calls.push(decodeURIComponent(String(input)));
    return json({ ...page([SHIPPED, BARE]), counts: counts({ "Сдано на ГП": 501, "Отгружено": 1502 }) });
  });
  render(<ProductionRegistry />);
  const bare = (await screen.findByText("Шлейф без номеров")).closest("tr")!;
  expect(bare).toHaveTextContent("без номеров");
  expect(bare).toHaveTextContent(/1\s500/);
  expect(bare).toHaveTextContent("500");
  // Счётчики — неразрывным пробелом: узкий почти не виден в мелких цифрах (REG-1217-17).
  expect(screen.getByRole("tab", { name: /Отгружено/ }).textContent).toContain("1\u00a0502");
  expect(screen.getByRole("columnheader", { name: /Без ОТК/ })).toBeInTheDocument();
  expect(screen.queryByText(/без ОТК 2/)).not.toBeInTheDocument();
  expect(screen.getByText(/отгружено 1\s500/)).toBeInTheDocument();
  expect(screen.getByText(/отгружено 2$/)).toBeInTheDocument();
  for (const name of [/Брак/, /Доработка/, /^В работе/, /^Принято ОТК/, /^Отменено/, /^Не учтено/]) {
    expect(screen.queryByRole("columnheader", { name })).not.toBeInTheDocument();
  }
  expect(screen.getByRole("columnheader", { name: /^Отгружено/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("tab", { name: /Отгружено/ }));
  await waitFor(() => expect(calls.at(-1)).toContain("status=Отгружено"));
});
it("shows a rare column only once some КБ on the page has something in it", () => {
  const titles = (groups: RegistryGroup[], cancelled = false) => groupColumns(sparseColumns(groups, cancelled)).map((column) => column.title);
  expect(titles([COAX])).not.toContain("Брак");
  expect(titles([{ ...COAX, counts: counts({ "Брак": 1 }) }])).toContain("Брак");
  expect(titles([COAX])).toEqual(expect.arrayContaining(["В работе", "Принято ОТК", "Проверено", "Паспорта"]));
  expect(groupColumns(sparseColumns([COAX])).find((column) => column.key === "controls")).toMatchObject({ hidden: true, export: true });
  const idle = { ...COAX, counts: counts({ "Сдано на ГП": 3 }), measured: 0, passports: 0, controls: [] };
  for (const title of ["В работе", "Принято ОТК", "Проверено", "Паспорта", "Не учтено", "Без ОТК"]) expect(titles([idle])).not.toContain(title);
  expect(titles([{ ...idle, unaccounted: 5 }])).toContain("Не учтено");
  const cancelled = { ...COAX, cancelled: true, quantity: 0, counts: counts({ "Задание отменено": 3 }) };
  expect(titles([cancelled])).not.toContain("Отменено");
  expect(titles([cancelled], true)).toContain("Отменено");
  expect(counter(380074)).toBe("380\u00a0074");
});
it("opens the card of a КБ without serials with the warehouse figures instead of items", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (String(input).startsWith("/api/production/registry/kb")) {
      return json({ ...BARE, shown: 0, offset: 0, limit: 200, plan: null, plan_error: "", columns: [], rows: [] } satisfies KbCard);
    }
    return json(page([BARE]));
  });
  render(<ProductionRegistry />);
  fireEvent.click(await screen.findByText("Шлейф без номеров"));
  const card = await screen.findByRole("dialog", { name: "КБ КБ1 · 228К.21" });
  expect(await within(card).findByText(/Изделия этой КБ сделаны без заводских номеров/)).toBeInTheDocument();
  const goods = within(within(card).getByLabelText("Склад готовой продукции"));
  expect(goods.getByText("Отгружено").nextElementSibling).toHaveTextContent(/^1\s500$/);
  expect(goods.getByText("Последняя отгрузка").nextElementSibling).toHaveTextContent("09.10.2026");
  expect(within(card).getByText("ГРН-000007")).toBeInTheDocument();
  expect(within(card).queryByRole("region", { name: "Изделия КБ КБ1" })).not.toBeInTheDocument();
});

it("marks a shipped item without a QC decision", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (String(input).startsWith("/api/production/registry/kb")) {
      return json({ ...COAX, shown: 1, offset: 0, limit: 200, plan: null, plan_error: "", columns: [], rows: [{ ...ITEM, status: "Отгружено", stored_status: "В работе", derived: true, no_qc: true, qc: null }] } satisfies KbCard);
    }
    return json(page([COAX]));
  });
  render(<ProductionRegistry />);
  fireEvent.click(await screen.findByText("Кабель ВЧ RG-316, SMA–SMA"));
  expect(await within(await screen.findByRole("dialog")).findByText("Отгружено · без ОТК")).toBeInTheDocument();
});

const ARCHIVE_ROW: RegistryItem = {
  ...ITEM, serial_id: "a1", factory_number: "FRX.591К.3.КБ1.9", position: 9, task_id: "", task_number: "", archive: true, etk_revision: null,
  status: "Отгружено", stored_status: "Отгружено", derived: true, no_qc: true, checks: {}, vswr: null, qc: null, passport: null, box: null,
};

it("tags a КБ whose numbers were assigned in ERP after shipment, and marks «без номеров» only without any", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json(page([{ ...COAX, archive: 1200, numbered: 1203 }, BARE])));
  render(<ProductionRegistry />);
  const row = (await screen.findByText("Кабель ВЧ RG-316, SMA–SMA")).closest("tr")!;
  expect(within(row).getByText("архив")).toHaveAttribute("title", expect.stringMatching(/^Архивные номера \(1\s200\): присвоены в ERP после отгрузки/));
  expect(row).not.toHaveTextContent("без номеров");
  expect(screen.getByText("Шлейф без номеров").closest("tr")).toHaveTextContent("без номеров");
});
it("says the numbers were assigned in ERP without QC for a КБ known only by archive numbers — no plan, no «Проверено»", async () => {
  const archived = { ...COAX, tasks: [], archive: 100, numbered: 100, items: 100, measured: 0, passports: 0 };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (String(input).startsWith("/api/production/registry/kb")) {
      return json({ ...archived, shown: 1, offset: 0, limit: 200, plan: null, plan_error: "", columns: [], rows: [ARCHIVE_ROW] } satisfies KbCard);
    }
    return json(page([archived]));
  });
  render(<ProductionRegistry />);
  const row = (await screen.findByText("Кабель ВЧ RG-316, SMA–SMA")).closest("tr")!;
  expect(row).not.toHaveTextContent("из 100");   // «Проверено» — «—»: ОТК по архивным номерам не было
  fireEvent.click(row);
  const card = await screen.findByRole("dialog");
  expect(await within(card).findByText(/Номера присвоены в ERP после отгрузки.*ОТК по ним не проводился/)).toBeInTheDocument();
  for (const text of ["ЭТК не выпущена", "Задание не запущено", "Что и как мерится", "не найдена"]) expect(card).not.toHaveTextContent(text);
});

it("shows an archive row with its number and status, «присвоен в ERP» instead of a task, and does not open the QC window", async () => {
  const calls = serve();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = decodeURIComponent(String(input));
    calls.push(path);
    if (path.startsWith("/api/production/registry/kb")) {
      return json({ ...COAX, archive: 1, shown: 2, offset: 0, limit: 200, plan: COAX_PLAN, plan_error: "", columns: ["visual", "vswr", "passport"], rows: [ITEM, ARCHIVE_ROW] } satisfies KbCard);
    }
    return json(page([{ ...COAX, archive: 1 }]));
  });
  render(<ProductionRegistry />);
  fireEvent.click(await screen.findByText("Кабель ВЧ RG-316, SMA–SMA"));
  const items = await within(await screen.findByRole("dialog")).findByRole("region", { name: "Изделия КБ КБ1" });
  const row = within(items).getByText("FRX.591К.3.КБ1.9").closest("tr")!;
  expect(row).toHaveTextContent("присвоен в ERP");
  expect(row).toHaveClass("reg-archive");
  expect(row).not.toHaveAttribute("title");
  fireEvent.click(row);
  fireEvent.keyDown(row, { key: "Enter" });
  expect(calls.filter((path) => path.includes("/qc/"))).toHaveLength(0);
  expect(screen.queryByRole("dialog", { name: /^ОТК · / })).not.toBeInTheDocument();
  // Обычная строка того же КБ по-прежнему открывает ОТК.
  expect(within(items).getByText("FRX.591К.3.КБ1.1").closest("tr")).toHaveAttribute("title", expect.stringContaining("Карточка ОТК изделия"));
});

it("pages a big КБ card: one counter, the next page on scroll (a button without IntersectionObserver), fresh again on reopen", async () => {
  const calls: string[] = [];
  const many = (from: number, n: number) => Array.from({ length: n }, (_, index) => ({ ...ITEM, serial_id: `p${from + index}`, factory_number: `FRX.591К.3.КБ1.${from + index}`, position: from + index }));
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = decodeURIComponent(String(input));
    calls.push(path);
    if (path.startsWith("/api/production/registry/kb")) {
      const offset = Number(new URL(path, "http://x").searchParams.get("offset") ?? 0);
      return json({ ...COAX, items: 350000, shown: 350000, offset, limit: 200, plan: COAX_PLAN, plan_error: "", columns: ["visual"], rows: many(offset + 1, 200) } satisfies KbCard);
    }
    return json(page([{ ...COAX, items: 350000 }]));
  });
  render(<ProductionRegistry />);
  fireEvent.click(await screen.findByText("Кабель ВЧ RG-316, SMA–SMA"));
  let card = within(await screen.findByRole("dialog", { name: "КБ КБ1 · 591К.3" }));
  expect(await card.findByText(/^Изделий 350\s000 · показано 200$/)).toBeInTheDocument();
  fireEvent.click(card.getByRole("button", { name: "Показать ещё" }));
  expect(await card.findByText(/^Изделий 350\s000 · показано 400$/)).toBeInTheDocument();
  // Один счётчик: у таблицы нет второго «Показано … из …», кнопки страниц с числом нет.
  expect(card.queryByText(/Показано \d/)).not.toBeInTheDocument();
  expect(card.queryByText(/текущая страница|текущую страницу/)).not.toBeInTheDocument();
  // Окно открыто снова — страницы читаются заново (паспорт и замер могли смениться), не из кэша.
  fireEvent.click(card.getAllByRole("button", { name: "Закрыть" })[0]);
  fireEvent.click(screen.getByText("Кабель ВЧ RG-316, SMA–SMA"));
  card = within(await screen.findByRole("dialog", { name: "КБ КБ1 · 591К.3" }));
  await card.findByText(/^Изделий 350\s000 · показано 200$/);
  fireEvent.click(card.getByRole("button", { name: "Показать ещё" }));
  await card.findByText(/^Изделий 350\s000 · показано 400$/);
  const kb = calls.filter((path) => path.startsWith("/api/production/registry/kb"));
  expect(kb).toHaveLength(4);
  expect(kb[0]).toContain("limit=200");
  expect(kb[0]).not.toContain("offset=");
  expect(kb[1]).toContain("offset=200");
  expect(kb[2]).not.toContain("offset=");
  expect(kb[3]).toContain("offset=200");
});
const QC_ITEM = {
  item: { serial_id: "s1", position: 1, serial_number: "ПЗ-000123-0001", factory_number: "FRX.591К.3.КБ1.1", short: ".КБ1.1", state: "accepted",
    state_name: "Годен", attempt: 1, version: 1, review_version: 1, reason: "", defect_number: null, defect_character: "", defect_description: "",
    decided_at: "2026-12-01T10:00:00+01:00", inspector: "Иванова А. А.", disposition: null, act_reference: "", disposed_by: "", disposed_at: null,
    task: { id: "t1", number: "ПЗ-000123", project: "591К.3", item: "591К.3.КБ1", name: COAX.name, quantity: 3 },
    etk: { item_index: "КБ1", product_name: "", revision: 4, current_revision: 4 }, handed_at: null, status: "Принято ОТК", can_check: true,
    blocked: "", state_label: "Годен" },
  checks: [{ position: 1, kind: "visual", title: "Внешний осмотр", criterion: "без дефектов", source: "СТО", tools: "лупа", required: true,
    result: "ok", value: "", instrument_id: null, suggested_instrument_id: null, checked_by: "Иванова А. А.", checked_at: null }],
  vswr: null, measurements: [], attempts: [], instruments: [], defects: [], sto: { designation: "СТО ФРАК-001-2026", revision: "3", title: "" },
  machine: { vna: false, analyser_id: null, link: "" },
} as never;

it("opens the item window at once when the search hit an exact factory number, and the list keeps its КБ with that one item", async () => {
  const calls: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = decodeURIComponent(String(input));
    calls.push(path);
    if (path.startsWith("/api/production/registry/kb")) {
      return json({ ...COAX, shown: 1, offset: 0, limit: 1, plan: COAX_PLAN, plan_error: "", columns: ["visual", "vswr"], rows: [ITEM] } satisfies KbCard);
    }
    const one = { ...COAX, items: 1, counts: counts({ "Принято ОТК": 1 }) };
    return json({ ...page([one]), items: 1, counts: counts({ "Принято ОТК": 1 }), exact: path.includes("q=FRX") });
  });
  const { qualityApi } = await import("./qualityApi");
  vi.spyOn(qualityApi, "item").mockResolvedValue(QC_ITEM);
  render(<ProductionRegistry />);
  await screen.findByText("Кабель ВЧ RG-316, SMA–SMA");
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  fireEvent.change(screen.getByRole("searchbox", { name: "Поиск" }), { target: { value: "FRX.591К.3.КБ1.1" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  const item = await screen.findByRole("dialog", { name: "ОТК · FRX.591К.3.КБ1.1" });
  expect(calls.filter((path) => path.startsWith("/api/production/registry/kb")).at(-1)).toContain("limit=1");
  expect(screen.getByRole("tab", { name: /Все/ })).toHaveTextContent("1");
  // «Кол-во» в точном поиске — найдено из заказа КБ: строка согласна сама с собой.
  expect(screen.getAllByText("Кабель ВЧ RG-316, SMA–SMA").find((node) => node.closest("tr"))!.closest("tr")).toHaveTextContent(/1 из 3/);
  fireEvent.click(within(item).getAllByRole("button", { name: "Закрыть" })[0]);
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  // Вкладка статуса с тем же номером окно не повторяет; новый поиск того же номера — открывает снова.
  fireEvent.click(screen.getByRole("tab", { name: /Принято ОТК/ }));
  await waitFor(() => expect(calls.at(-1)).toContain("status=Принято+ОТК"));
  await new Promise((resolve) => setTimeout(resolve, 50));
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  expect(await screen.findByRole("dialog", { name: "ОТК · FRX.591К.3.КБ1.1" })).toBeInTheDocument();
});
it("takes a filter cleared from the menu into the tab memory and does not reload on the same address", async () => {
  window.history.replaceState({}, "", "/?section=registry");
  const calls = serve();
  const first = render(<ProductionRegistry />);
  await screen.findByText("Жгут питания");
  fireEvent.change(screen.getByRole("searchbox", { name: "Поиск" }), { target: { value: "КБ2" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await waitFor(() => expect(calls.at(-1)).toContain("q=КБ2"));
  const loaded = calls.length;
  window.dispatchEvent(new PopStateEvent("popstate"));   // тот же адрес (повторный щелчок по разделу) — список не трогаем
  expect(calls).toHaveLength(loaded);
  window.history.replaceState({}, "", "/?section=registry");   // «Реестр изделий» в меню: адрес без отбора
  window.dispatchEvent(new PopStateEvent("popstate"));
  await waitFor(() => expect(calls.at(-1)).toBe("/api/production/registry?limit=100"));
  first.unmount();
  render(<ProductionRegistry />);   // F5 — снятый отбор не возвращается
  await waitFor(() => expect(calls.length).toBeGreaterThan(loaded + 1));
  expect(calls.at(-1)).toBe("/api/production/registry?limit=100");
  expect(screen.getByRole("searchbox", { name: "Поиск" })).toHaveValue("");
});

it("keeps the search, project, period and cancelled in the address and brings them back after F5 and from another section", async () => {
  window.history.replaceState({}, "", "/?section=registry");
  const calls = serve();
  const first = render(<ProductionRegistry />);
  await screen.findByText("Жгут питания");
  fireEvent.change(screen.getByLabelText("Проект"), { target: { value: "713К.4" } });
  fireEvent.change(screen.getByLabelText("Период с"), { target: { value: "2026-11-01" } });
  await waitFor(() => expect(calls.at(-1)).toContain("date_from=2026-11-01"));
  fireEvent.change(screen.getByRole("searchbox", { name: "Поиск" }), { target: { value: "Molex" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await waitFor(() => expect(calls.at(-1)).toContain("q=Molex"));
  const address = new URLSearchParams(window.location.search);
  expect([address.get("q"), address.get("project"), address.get("from")]).toEqual(["Molex", "713К.4", "2026-11-01"]);
  first.unmount();

  const again = render(<ProductionRegistry />);   // F5: тот же адрес
  await waitFor(() => expect(calls.at(-1)).toMatch(/q=Molex.*project=713К\.4|project=713К\.4.*q=Molex/));
  expect(screen.getByRole("searchbox", { name: "Поиск" })).toHaveValue("Molex");
  again.unmount();

  window.history.replaceState({}, "", "/?section=registry");   // вернулись из другого раздела: адрес без отбора
  render(<ProductionRegistry />);
  await waitFor(() => expect(calls.at(-1)).toContain("date_from=2026-11-01"));
  expect(new URLSearchParams(window.location.search).get("q")).toBe("Molex");
});

it("says what the order header counts: ordered, in statuses, shipped and not accounted", async () => {
  const extra = { ...HARNESS, quantity: 40, items: 40, unnumbered: 1, unaccounted: 0, counts: counts({ "Сдано на ГП": 20, "Отгружено": 20, "Брак": 1 }) };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ ...page([extra]), total: 5 }));
  render(<ProductionRegistry />);
  const row = (await screen.findByText("Жгут питания")).closest("tr")!;
  // «Без №» — редкость: по «Колонки» и в Excel, не в строке.
  expect(screen.queryByRole("columnheader", { name: /Без №/ })).not.toBeInTheDocument();
  expect(row).not.toHaveTextContent("без №");
  // Склад принял на штуку больше заказа: «в статусах 41» при «заказано 40» — «сверх заказа +1», а не молча.
  expect(screen.getByText(/КБ · заказано 40 шт · в статусах 41 · отгружено 20 · сверх заказа \+1$/)).toBeInTheDocument();
  expect(screen.getByText("Показано 1 КБ из 5")).toBeInTheDocument();
  // Тождество по КБ без отбора: заказано = в статусах (без отменённых) − сверх заказа + не учтено.
  const short = { ...extra, quantity: 60, unaccounted: 19, counts: counts({ "Сдано на ГП": 21, "Отгружено": 20 }) };
  const cancelled = { ...extra, quantity: 0, unaccounted: 0, counts: counts({ "Задание отменено": 40 }) };
  expect(orderNote([short, cancelled])).toBe(" КБ · заказано 60 шт · в статусах 41 · отгружено 20 · не учтено 19");
  expect(orderNote([short, cancelled], { cancelledShown: true })).toBe(" КБ · заказано 60 шт · в статусах 41 (без отменённых) · отгружено 20 · не учтено 19 · отменено 40");
  for (const rows of [[short], [extra]]) {
    const inStatuses = Object.values(rows[0].counts).reduce((sum, value) => sum + value, 0);
    expect(rows[0].quantity).toBe(inStatuses - Math.max(inStatuses - rows[0].quantity, 0) + (rows[0].unaccounted ?? 0));
  }
  // Под отбором статуса сервер «не учтено» не считает — шапка так и говорит.
  expect(orderNote([{ ...short, unaccounted: null }], { status: "Отгружено" })).toBe(" КБ · заказано 60 шт · в статусах 41 · отгружено 20 · отбор по статусу");
});
it("pages the «По изделиям» list from the server: one request per page, a new filter starts over", async () => {
  const calls: string[] = [];
  const many = (from: number, n: number) => Array.from({ length: n }, (_, index) => ({ ...ITEM, serial_id: `p${from + index}`, factory_number: `FRX.591К.3.КБ1.${from + index}` }));
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = decodeURIComponent(String(input));
    calls.push(path);
    if (path.startsWith("/api/production/registry/items")) {
      const offset = Number(new URL(path, "http://x").searchParams.get("offset") ?? 0);
      return json({ rows: many(offset + 1, 100), total: 250, offset, limit: 100, counts: counts({ "В работе": 250 }) });
    }
    return json(page([COAX, HARNESS]));
  });
  render(<ProductionRegistry />);
  await screen.findByText("Жгут питания");
  fireEvent.click(screen.getByRole("button", { name: "По изделиям" }));
  expect(await screen.findByText("Показано 100 из 250 изделий")).toBeInTheDocument();
  const items = () => calls.filter((path) => path.startsWith("/api/production/registry/items"));
  expect(items()).toHaveLength(1);
  expect(items()[0]).toContain("limit=100");
  expect(calls.some((path) => path.startsWith("/api/production/registry/kb"))).toBe(false);
  // Вкладки — штуки изделий с сервера плоского списка.
  expect(screen.getByRole("tab", { name: /В работе/ }).textContent).toContain("250");
  fireEvent.click(screen.getByRole("tab", { name: /В работе/ }));
  await waitFor(() => expect(items().at(-1)).toContain("status=В+работе"));
  expect(items().at(-1)).not.toContain("offset=");
});
it("words the VSWR plan without a half band and hides the norm source without a norm", async () => {
  expect(vswrPlanText({ ...COAX_PLAN.vswr!, norm: null, norm_reason: "нет КСВ в БД", band_mhz: [1, null as unknown as number] }))
    .toBe("каждое изделие · норма не задана (нет КСВ в БД)");
  expect(vswrPlanText(COAX_PLAN.vswr!)).toMatch(/^каждое изделие · норма ≤ 1,3 · 1\s?000–3\s?000 МГц$/);
  const plan: KbPlan = { ...COAX_PLAN, vswr: { ...COAX_PLAN.vswr!, norm: null, norm_reason: "нет КСВ в БД" },
    checks: [{ ...COAX_PLAN.checks[0], criterion: "Проверить положение контакта; типовую глубину не применять; Второй пункт",
      points: ["Проверить положение контакта; типовую глубину не применять", "Второй пункт"] }] };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => String(input).startsWith("/api/production/registry/kb")
    ? json({ ...COAX, shown: 1, offset: 0, limit: 200, plan, plan_error: "", columns: ["visual", "vswr"], rows: [ITEM] } satisfies KbCard)
    : json(page([COAX])));
  render(<ProductionRegistry />);
  fireEvent.click(await screen.findByText("Кабель ВЧ RG-316, SMA–SMA"));
  const card = within(await screen.findByRole("dialog", { name: "КБ КБ1 · 591К.3" }));
  fireEvent.click(await card.findByRole("tab", { name: /План ОТК/ }));
  // Коротко — первый пункт одной строкой, все пункты — в подсказке; «Полный текст ЭТК» — списком.
  expect(card.getByText("Проверить положение контакта; типовую глубину не применять")).toHaveAttribute("title",
    "Проверить положение контакта; типовую глубину не применять\nВторой пункт");
  fireEvent.click(card.getByRole("button", { name: "Полный текст ЭТК" }));
  const points = (await card.findByText("Второй пункт")).closest("ul")!;
  expect(within(points).getAllByRole("listitem").map((item) => item.textContent)).toEqual(
    ["Проверить положение контакта; типовую глубину не применять", "Второй пункт"]);
  expect(card.queryByText("Основание нормы")).not.toBeInTheDocument();
});

it("exports words, Russian dates and decimal commas, and the order of each КБ", () => {
  const items = tableText([{ ...ITEM, checks: { ...ITEM.checks, dimensions: { result: "ok", value: "4855 мм", checked_by: "", checked_at: null } } }],
    itemColumns(["visual", "dimensions", "vswr"], COAX_PLAN));
  for (const text of ["годно\t", "годно · 4855 мм", "1,27", "0,62", "01.12.2026", "выдан 01.12.2026", "ред. 4", "Принято ОТК"]) expect(items).toContain(text);
  for (const raw of ["\tok", "T10:00", "1.27", "версия"]) expect(items).not.toContain(raw);
  const groups = tableText([COAX], groupColumns());
  expect(groups.split("\r\n")[0].split("\t")[0]).toBe("Заказ");
  for (const text of ["591К.3\tКБ1", "ПЗ-000123", "1 из 3", "30.11 — 01.12.2026"]) expect(groups).toContain(text);
  // Числовые колонки — только числа (СУММ в Excel), «без №» и «без ОТК» — своими колонками; точный поиск — «Найдено».
  const cell = (text: string, title: string) => {
    const [head, row] = text.split("\r\n");
    return row.split("\t")[head.split("\t").indexOf(title)];
  };
  const shipped = { ...SHIPPED, quantity: 40, unnumbered: 1, counts: counts({ "Сдано на ГП": 20, "Отгружено": 20 }), no_qc: 2 };
  const sheet = tableText([shipped], groupColumns());
  expect([cell(sheet, "Кол-во"), cell(sheet, "Без №"), cell(sheet, "Отгружено"), cell(sheet, "Без ОТК")]).toEqual(["40", "1", "20", "2"]);
  const exact = tableText([{ ...COAX, items: 1, quantity: 1200 }], groupColumns(undefined, true));
  expect([cell(exact, "Найдено"), cell(exact, "Кол-во")]).toEqual(["1", "1200"]);
  expect(groupColumns().find((column) => column.key === "found")).toMatchObject({ hidden: true, export: true });
  expect(flatColumns().map((column) => column.title)).toEqual(["Заводской №", "Заказ", "КБ", "Изделие", "Задание", "Статус", "ОТК", "Паспорт", "Дата"]);
  expect(span("2025-12-30", "2026-01-02")).toBe("30.12.2025 — 02.01.2026");
});

// Ревью #1351: окна действий ОТК (`QcRejectWindow`, `VswrUploadWindow`) теперь встают на место окна, из которого открыты.
// Реестр открывает изделие только на просмотр: окон действий там нет, окно изделия открывается и закрывается как прежде.
it("opens an item of the registry read-only from the «По изделиям» list: no action windows, and closing returns the focus to its row", async () => {
  serve();
  const { qualityApi } = await import("./qualityApi");
  vi.spyOn(qualityApi, "item").mockResolvedValue(QC_ITEM);
  render(<ProductionRegistry />);
  await screen.findByText("Кабель ВЧ RG-316, SMA–SMA");
  fireEvent.click(screen.getByRole("button", { name: "По изделиям" }));
  const items = await screen.findByRole("region", { name: "Реестр изделий по изделиям" });
  const row = (await within(items).findByText("FRX.591К.3.КБ1.1")).closest("tr")!;
  row.tabIndex = 0;
  row.focus();
  fireEvent.click(row);
  const item = await screen.findByRole("dialog", { name: "ОТК · FRX.591К.3.КБ1.1" });
  await within(item).findByRole("table", { name: "Чек-лист ОТК изделия" });
  for (const name of [/^Брак/, /^На доработку/, /Загрузить файл замера/, /Измерить КСВН/]) {
    expect(within(item).queryByRole("button", { name })).not.toBeInTheDocument();
  }
  fireEvent.click(within(item).getAllByRole("button", { name: "Закрыть" })[0]);
  expect(screen.queryByRole("dialog", { name: /^ОТК · / })).not.toBeInTheDocument();
  expect(document.activeElement).toBe(row);
});

it("lists items flat «По изделиям»: one row per item with its order and КБ, the view kept in the address", async () => {
  window.history.replaceState({}, "", "/?section=registry");
  const calls = serve();
  render(<ProductionRegistry />);
  await screen.findByText("Кабель ВЧ RG-316, SMA–SMA");
  fireEvent.click(screen.getByRole("button", { name: "По изделиям" }));
  expect(screen.getByRole("button", { name: "По изделиям" })).toHaveAttribute("aria-pressed", "true");
  expect(new URLSearchParams(window.location.search).get("view")).toBe("items");
  const items = await screen.findByRole("region", { name: "Реестр изделий по изделиям" });
  const first = (await within(items).findByText("FRX.591К.3.КБ1.1")).closest("tr")!;
  for (const text of ["591К.3", "КБ1", "ПЗ-000123", "Принято ОТК", "Годен", "01.12.2026"]) expect(first).toHaveTextContent(text);
  expect(within(items).getByText("FRX.713К.4.КБ2.1")).toBeInTheDocument();
  expect(within(items).queryByText("Заказ 591К.3")).not.toBeInTheDocument();
  expect(screen.getByText("Показано 2 из 2 изделий")).toBeInTheDocument();
  // Часть номера — тот же поиск сервера, изделия по нему.
  fireEvent.change(screen.getByRole("searchbox", { name: "Поиск" }), { target: { value: "КБ1.1" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await waitFor(() => expect(calls.filter((path) => path.startsWith("/api/production/registry/items") && path.includes("q=КБ1.1")).length).toBeGreaterThan(0));
  fireEvent.click(screen.getByRole("button", { name: "По КБ" }));
  expect(new URLSearchParams(window.location.search).get("view")).toBeNull();
  expect(await screen.findByRole("region", { name: "Реестр изделий по КБ" })).toBeInTheDocument();
});

it("shows an unknown project from the address as chosen and says it has no items", async () => {
  window.history.replaceState({}, "", "/?section=registry&project=NOPE");
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ ...page([]), total: 0, items: 0, counts: counts() }));
  render(<ProductionRegistry />);
  expect(await screen.findByText("Заказа NOPE в реестре нет — выберите другой проект или «Проект: все»")).toBeInTheDocument();
  const select = screen.getByLabelText("Проект") as HTMLSelectElement;
  expect(select.value).toBe("NOPE");
  expect(select.selectedOptions[0].textContent).toBe("NOPE — изделий нет");
  // Длинная пометка не раздвигает панель: список проектов ограничен по ширине, полный текст — в подсказке.
  expect(select).toHaveClass("reg-project");
  expect(select).toHaveAttribute("title", "NOPE — изделий нет");
});

it("swaps a reversed period from the address and from the inputs instead of an empty list", async () => {
  window.history.replaceState({}, "", "/?section=registry&from=2026-12-20&to=2026-12-01");
  const calls = serve();
  render(<ProductionRegistry />);
  await waitFor(() => expect(calls[0]).toContain("date_from=2026-12-01&date_to=2026-12-20"));
  expect(screen.getByText("01.12.2026 — 20.12.2026")).toBeInTheDocument();
  const address = new URLSearchParams(window.location.search);
  expect([address.get("from"), address.get("to")]).toEqual(["2026-12-01", "2026-12-20"]);
  fireEvent.change(screen.getByLabelText("Период с"), { target: { value: "2026-12-25" } });
  await waitFor(() => expect(calls.at(-1)).toContain("date_from=2026-12-20&date_to=2026-12-25"));
  expect(orderedPeriod({ date_from: "2026-12-02", date_to: "2026-12-01" })).toEqual({ date_from: "2026-12-01", date_to: "2026-12-02" });
});

it("asks once for a typed date: not for every year digit, only a full date from 2000", async () => {
  const calls = serve();
  render(<ProductionRegistry />);
  await screen.findByText("Жгут питания");
  const input = screen.getByLabelText("Период с");
  for (const value of ["0002-12-01", "0020-12-01", "0202-12-01", "2026-12-01"]) fireEvent.change(input, { target: { value } });
  await waitFor(() => expect(calls.at(-1)).toContain("date_from=2026-12-01"));
  await new Promise((resolve) => setTimeout(resolve, 450));
  expect(calls.filter((path) => path.includes("date_from="))).toHaveLength(1);
  expect([fullDay("0202-12-01"), fullDay("2026-12-01"), fullDay("")]).toEqual([false, true, false]);
  // Очищенное поле — сразу, без ожидания.
  fireEvent.change(input, { target: { value: "" } });
  await waitFor(() => expect(calls.at(-1)).toBe("/api/production/registry?limit=100"));
});

it("limits the search to 200 characters the server takes", async () => {
  window.history.replaceState({}, "", `/?section=registry&q=${"1".repeat(250)}`);
  const calls = serve();
  render(<ProductionRegistry />);
  await screen.findByText("Жгут питания");
  expect(screen.getByRole("searchbox", { name: "Поиск" })).toHaveAttribute("maxLength", "200");
  expect(new URL(calls[0], "http://x").searchParams.get("q")).toHaveLength(200);
  expect(screen.getByRole("searchbox", { name: "Поиск" })).toHaveAttribute("placeholder", "№, заказ, КБ, задание");
});

it("shows cancelled items in «Отменено» and no «Проверено N из …» for a cancelled КБ", async () => {
  const cancelled = { ...HARNESS, cancelled: true, quantity: 0, items: 40, measured: 0, counts: counts({ "Задание отменено": 40 }),
    tasks: [{ id: "t2", number: "ПЗ-000124", quantity: 40, cancelled: true }] };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => json(String(input).includes("cancelled=true")
    ? { ...page([COAX, cancelled]), counts: counts({ "В работе": 2, "Принято ОТК": 1, "Задание отменено": 40 }) } : page([COAX])));
  render(<ProductionRegistry />);
  await screen.findByText("Кабель ВЧ RG-316, SMA–SMA");
  expect(screen.queryByRole("columnheader", { name: /Отменено/ })).not.toBeInTheDocument();
  fireEvent.click(screen.getByLabelText("Отменённые задания"));
  const row = (await screen.findByText("Жгут питания")).closest("tr")!;
  expect(screen.getByRole("columnheader", { name: /Отменено/ })).toBeInTheDocument();
  expect(row).toHaveClass("reg-cancelled");
  expect(row).toHaveTextContent("40");
  expect(row).not.toHaveTextContent("из 40");
});

it("puts the designation first in a one-line «Изделие» only when the whole name does not fit", async () => {
  const { splitDesignation, NameCell } = await import("./ProductionRegistry");
  expect(splitDesignation("Кабельная сборка ЛКФТ.301.07.02500.18.201.00")).toEqual({ designation: "ЛКФТ.301.07.02500.18.201.00", rest: "Кабельная сборка" });
  expect(splitDesignation("Жгут датчиков ЖДТ.413.00.00 с термоусадкой")).toEqual({ designation: "ЖДТ.413.00.00", rest: "Жгут датчиков с термоусадкой" });
  expect(splitDesignation("Кабель питания контроллера")).toBeNull();
  expect(splitDesignation("Кабельная сборка RG-316 SMA–SMA, L=500 мм")).toBeNull();
  const name = "Кабельная сборка ЛКФТ.301.07.02500.18.201.00";
  const { container, unmount } = render(<NameCell name={name} />);
  const cell = container.querySelector(".reg-name")!;
  expect(cell).toHaveAttribute("title", name);
  expect(cell.textContent).toBe(name);   // jsdom без canvas: «входит» — как записано
  unmount();
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({ font: "", measureText: () => ({ width: 500 }) } as never);
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockReturnValue(200);
  const narrow = render(<NameCell name={name} />);
  expect(narrow.container.querySelector(".reg-designation")).toHaveTextContent("ЛКФТ.301.07.02500.18.201.00");
  expect(narrow.container.querySelector(".reg-name")!.textContent).toBe("ЛКФТ.301.07.02500.18.201.00 Кабельная сборка");
});

it("pages «По изделиям» without duplicate rows and checks impossible dates before asking", () => {
  const a = { ...ITEM, serial_id: "a" };
  const b = { ...ITEM, serial_id: "b" };
  expect(mergeRows([a, b], [{ ...b }, { ...ITEM, serial_id: "c" }]).map((row) => row.serial_id)).toEqual(["a", "b", "c"]);
  expect([isDay("2026-12-01"), isDay("2026-13-45"), isDay("2026-02-30"), isDay("2028-02-29"), isDay("1.12.2026")]).toEqual(["2026-12-01", "", "", "2028-02-29", ""]);
});

it("ignores an impossible date in the address instead of sending it", async () => {
  window.history.replaceState({}, "", "/?section=registry&from=2026-13-45&to=2026-12-20");
  const calls = serve();
  render(<ProductionRegistry />);
  await waitFor(() => expect(calls[0]).toBeDefined());
  expect(calls[0]).not.toContain("2026-13-45");
  expect(calls[0]).toContain("date_to=2026-12-20");
});

it("keeps a rare column once shown while later pages and filters have nothing in it", async () => {
  const none = sparseColumns([COAX]);
  const scrap = sparseColumns([{ ...COAX, counts: counts({ "Брак": 1 }) }]);
  expect(stickyColumns(scrap, none, false).scrap).toBe(true);
  expect(stickyColumns({ ...scrap, cancelled: true }, none, false).cancelled).toBe(false);
  let withScrap = true;
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json(page([withScrap ? { ...COAX, counts: counts({ "Брак": 1, "В работе": 2 }) } : COAX])));
  render(<ProductionRegistry />);
  expect(await screen.findByRole("columnheader", { name: /Брак/ })).toBeInTheDocument();
  withScrap = false;
  fireEvent.click(screen.getByRole("tab", { name: /В работе/ }));
  await waitFor(() => expect(screen.getByRole("tab", { name: /В работе/ })).toHaveAttribute("aria-selected", "true"));
  expect(screen.getByRole("columnheader", { name: /Брак/ })).toBeInTheDocument();
});

it("shows the new columns «Отменено», «Не учтено», «Без ОТК» to a user with a column set saved before them", async () => {
  // Набор, сохранённый прежней версией: «Без ОТК» была скрытой колонкой Excel «no_qc».
  writeSaved("production-registry-groups", { hidden: ["project", "tasks", "found", "unnumbered", "no_qc"],
    known: ["project", "item", "name", "tasks", "found", "quantity", "unnumbered", "work", "accepted", "goods", "shipped", "no_qc", "measured", "passports", "controls", "period"] });
  const cancelled = { ...HARNESS, cancelled: true, quantity: 0, counts: counts({ "Задание отменено": 2 }) };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json(page([{ ...COAX, no_qc: 2, unaccounted: 5 }, cancelled])));
  window.history.replaceState({}, "", "/?section=registry&cancelled=1");
  render(<ProductionRegistry />);
  for (const name of [/^Отменено/, /^Не учтено/, /^Без ОТК/]) expect(await screen.findByRole("columnheader", { name })).toBeInTheDocument();
  window.localStorage.clear();
});

it("says an exact archive number has no item window instead of silently showing its КБ", async () => {
  const archived = { ...ITEM, serial_id: "a9", factory_number: "FRX.591К.3.КБ1.9", archive: true, task_id: "", task_number: "" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = decodeURIComponent(String(input));
    if (path.startsWith("/api/production/registry/kb")) return json({ ...COAX, shown: 1, offset: 0, limit: 1, plan: null, plan_error: "", columns: [], rows: [archived] } satisfies KbCard);
    return json({ ...page([{ ...COAX, items: 1 }]), exact: path.includes("q=FRX") });
  });
  render(<ProductionRegistry />);
  await screen.findByText("Кабель ВЧ RG-316, SMA–SMA");
  fireEvent.change(screen.getByRole("searchbox", { name: "Поиск" }), { target: { value: "FRX.591К.3.КБ1.9" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  expect(await screen.findByText("FRX.591К.3.КБ1.9 — архивный номер: карточки изделия нет (номер присвоен в ERP после отгрузки)")).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
});

it("exports the whole «По изделиям» selection to Excel page by page, with progress and a cap", async () => {
  const many = (from: number, n: number) => Array.from({ length: n }, (_, index) => ({ ...ITEM, serial_id: `p${from + index}`, factory_number: `FRX.591К.3.КБ1.${from + index}` }));
  let total = 1200;
  const calls: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = decodeURIComponent(String(input));
    calls.push(path);
    if (path.startsWith("/api/production/registry/items")) {
      const params = new URL(path, "http://x").searchParams;
      const offset = Number(params.get("offset") ?? 0);
      const limit = Number(params.get("limit"));
      return json({ rows: many(offset + 1, Math.max(Math.min(limit, total - offset), 0)), total, offset, limit, counts: counts({ "В работе": total }) });
    }
    return json(page([COAX]));
  });
  const blobs: Blob[] = [];
  vi.spyOn(URL, "createObjectURL").mockImplementation((blob) => { blobs.push(blob as Blob); return "blob:x"; });
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
  const clicked = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
  render(<ProductionRegistry />);
  await screen.findByText("Кабель ВЧ RG-316, SMA–SMA");
  fireEvent.click(screen.getByRole("button", { name: "По изделиям" }));
  await screen.findByText(/Показано 100 из 1\s200 изделий/);
  fireEvent.click(screen.getByRole("button", { name: "Excel" }));
  await waitFor(() => expect(clicked).toHaveBeenCalledTimes(1));
  const pages = calls.filter((path) => path.includes("limit=500"));
  expect(pages.map((path) => new URL(path, "http://x").searchParams.get("offset") ?? "0")).toEqual(["0", "500", "1000"]);
  const text = new TextDecoder("utf-16le").decode(new Uint8Array(await blobs[0].arrayBuffer()).slice(2));
  expect(text.trim().split("\r\n")).toHaveLength(1 + 1200);
  // Больше потолка — не выгружается, экран говорит, что сузить.
  total = EXPORT_CAP + 1;
  fireEvent.click(screen.getByRole("button", { name: "Excel" }));
  expect(await screen.findByText(/Excel выгружает не больше 20\s000: сузьте отбор/)).toBeInTheDocument();
  expect(clicked).toHaveBeenCalledTimes(1);
});

it("says «можно выпустить» in «По изделиям» only for an item with a QC decision and a passing measurement, never for one handed over without QC", async () => {
  const ready: RegistryItem = { ...ITEM, serial_id: "r1", factory_number: "FRX.591К.3.КБ1.11", passport: null, passport_state: "ready", accepted_by: "review" };
  const waiting: RegistryItem = { ...ITEM, serial_id: "r2", factory_number: "FRX.591К.3.КБ1.12", passport: null, passport_state: "waiting", vswr_gap: "нет годного замера КСВН",
    status: "В работе", vswr: null, awaiting_vswr: true };
  const handed: RegistryItem = { ...ITEM, serial_id: "r3", factory_number: "FRX.591К.3.КБ1.13", passport: null, passport_state: null, status: "Сдано на ГП",
    stored_status: "В работе", derived: true, no_qc: true, accepted_by: null, qc: null, vswr: null };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => String(input).startsWith("/api/production/registry/items")
    ? json({ rows: [ready, waiting, handed], total: 3, offset: 0, limit: 100, counts: counts({ "Принято ОТК": 1, "В работе": 1, "Сдано на ГП": 1 }) })
    : json(page([COAX])));
  render(<ProductionRegistry />);
  await screen.findByText("Кабель ВЧ RG-316, SMA–SMA");
  fireEvent.click(screen.getByRole("button", { name: "По изделиям" }));
  const row = async (number: string) => (await screen.findByText(number)).closest("tr")!;
  expect(await row("FRX.591К.3.КБ1.11")).toHaveTextContent("можно выпустить");
  expect(within(await row("FRX.591К.3.КБ1.12")).getByText("ждёт замера КСВН")).toHaveAttribute("title", "нет годного замера КСВН");
  const handedRow = await row("FRX.591К.3.КБ1.13");
  expect(handedRow).toHaveTextContent("Сдано на ГП · без ОТК");
  expect(handedRow).not.toHaveTextContent("можно выпустить");
  expect(screen.getAllByText("можно выпустить")).toHaveLength(1);
});

it("rereads the open КБ card after its item window closes: a stale «можно выпустить» does not stay", async () => {
  const calls: string[] = [];
  let state: RegistryItem["passport_state"] = "ready";
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = decodeURIComponent(String(input));
    calls.push(path);
    if (path.startsWith("/api/production/registry/kb")) {
      return json({ ...COAX, shown: 1, offset: 0, limit: 200, plan: COAX_PLAN, plan_error: "", columns: ["visual", "vswr"],
        rows: [{ ...ITEM, passport: state === "issued" ? ITEM.passport : null, passport_state: state }] } satisfies KbCard);
    }
    return json(page([COAX]));
  });
  const { qualityApi } = await import("./qualityApi");
  vi.spyOn(qualityApi, "item").mockResolvedValue(QC_ITEM);
  render(<ProductionRegistry />);
  fireEvent.click(await screen.findByText("Кабель ВЧ RG-316, SMA–SMA"));
  const card = within(await screen.findByRole("dialog", { name: "КБ КБ1 · 591К.3" }));
  expect(await card.findByText("можно выпустить")).toBeInTheDocument();
  // Паспорт выпустили в окне изделия (или где-то ещё) — окно закрыли: карточка перечитана, «можно выпустить» нет.
  state = "issued";
  fireEvent.click(card.getByText("FRX.591К.3.КБ1.1"));
  const itemWindow = await screen.findByRole("dialog", { name: "ОТК · FRX.591К.3.КБ1.1" });
  await within(itemWindow).findByRole("table", { name: "Чек-лист ОТК изделия" });
  fireEvent.click(within(itemWindow).getAllByRole("button", { name: "Закрыть" })[0]);
  await waitFor(() => expect(card.queryByText("можно выпустить")).not.toBeInTheDocument());
  expect(card.getByRole("link", { name: "PDF" })).toBeInTheDocument();
  expect(calls.filter((path) => path.startsWith("/api/production/registry/kb"))).toHaveLength(2);
});

it("fixes the list period and «Отменённые задания» when the card opens, shows them and keeps them for the card's own search", async () => {
  window.history.replaceState({}, "", "/?section=registry&from=2026-11-01&to=2026-11-30&cancelled=1");
  const calls = serve();
  render(<ProductionRegistry />);
  fireEvent.click(await screen.findByText("Кабель ВЧ RG-316, SMA–SMA"));
  const card = within(await screen.findByRole("dialog", { name: "КБ КБ1 · 591К.3" }));
  expect(await card.findByText("Период: 01.11.2026 — 30.11.2026 · с отменёнными")).toBeInTheDocument();
  const kb = () => calls.filter((path) => path.startsWith("/api/production/registry/kb"));
  expect(kb()[0]).toContain("date_from=2026-11-01");
  expect(kb()[0]).toContain("date_to=2026-11-30");
  expect(kb()[0]).toContain("cancelled=true");
  // Поиск карточки — с тем же снимком отбора.
  fireEvent.change(card.getByRole("searchbox", { name: "Поиск изделий КБ" }), { target: { value: "КБ1.1" } });
  fireEvent.click(card.getByRole("button", { name: "Найти" }));
  await waitFor(() => expect(kb().at(-1)).toContain("q=КБ1.1"));
  expect(kb().at(-1)).toContain("date_from=2026-11-01");
  expect(kb().at(-1)).toContain("cancelled=true");
});

it("opens the card without a list period or «Отменённые задания» with the defaults: the whole КБ, no cancelled tasks", async () => {
  const calls = serve();
  render(<ProductionRegistry />);
  fireEvent.click(await screen.findByText("Кабель ВЧ RG-316, SMA–SMA"));
  const card = within(await screen.findByRole("dialog", { name: "КБ КБ1 · 591К.3" }));
  await card.findByRole("region", { name: "Изделия КБ КБ1" });
  const kb = calls.filter((path) => path.startsWith("/api/production/registry/kb"));
  expect(kb[0]).not.toMatch(/date_from|date_to|cancelled/);
  expect(card.queryByText("Отбор списка")).not.toBeInTheDocument();
});
