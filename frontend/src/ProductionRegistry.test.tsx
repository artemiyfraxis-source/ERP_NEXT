import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ProductionRegistry, groupColumns, normSource, periodText, planLine, vswrModeText } from "./ProductionRegistry";
import type { KbCard, KbPlan, RegistryGroup, RegistryItem, RegistryPage } from "./productionRegistryApi";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => vi.restoreAllMocks());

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
  checks: { visual: { result: "ok", value: "", checked_by: "Иванова А. А.", checked_at: "2026-12-01T09:00:00+03:00" } },
  vswr: { max_vswr: 1.27, max_vswr_mhz: 2400, norm: 1.3, verdict: "pass", verdict_name: "Годно", loss_db: 0.62, loss_norm_db: 2.4,
    loss_verdict: "pass", loss_verdict_name: "Годно", measured_at: "2026-12-01T09:00:00+03:00" },
  qc: { state: "accepted", state_name: "Годен", decided_at: "2026-12-01T10:00:00+03:00", inspector: "Иванова А. А.", defect_number: null },
  passport: { version: 1, issued_at: "2026-12-01T10:01:00+03:00", pdf_url: "/api/production/vswr/tasks/t1/serials/1/passport.pdf", public_url: "" },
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

function serve(calls: string[] = []) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = decodeURIComponent(String(input));
    calls.push(path);
    if (path.startsWith("/api/production/registry/kb")) {
      const coax = path.includes("item=КБ1");
      const card: KbCard = coax
        ? { ...COAX, shown: 1, offset: 0, limit: 200, plan_error: "", plan: COAX_PLAN, columns: ["visual", "vswr", "passport"], rows: [ITEM] }
        : { ...HARNESS, shown: 2, offset: 0, limit: 200, plan_error: "", plan: HARNESS_PLAN, columns: ["visual", "continuity"],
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
  for (const text of ["КБ1", "ПЗ-000123", "1 из 3", "КСВН", "30.11.2026 — 01.12.2026"]) expect(row).toHaveTextContent(text);
  expect(screen.getByText(/Заказ 591К\.3/)).toBeInTheDocument();
  expect(screen.getByText(/Заказ 713К\.4/)).toBeInTheDocument();
  expect(calls[0]).toBe("/api/production/registry?limit=100");
  expect(screen.queryByRole("tab", { name: /Задание отменено/ })).not.toBeInTheDocument();
});

it("opens a coax КБ into its items with VSWR and loss against the ETK norms", async () => {
  serve();
  render(<ProductionRegistry />);
  fireEvent.click(await screen.findByText("Кабель ВЧ RG-316, SMA–SMA"));
  const items = await screen.findByRole("region", { name: "Изделия КБ КБ1" });
  expect(within(items).getByRole("columnheader", { name: /КСВН ≤ 1,3/ })).toBeInTheDocument();
  expect(within(items).getByRole("columnheader", { name: /Затухание ≤ 2,4 дБ/ })).toBeInTheDocument();
  expect(within(items).getByRole("columnheader", { name: /Осмотр/ })).toBeInTheDocument();
  expect(within(items).queryByRole("columnheader", { name: /Прозвонка/ })).not.toBeInTheDocument();
  const row = within(items).getByText("FRX.591К.3.КБ1.1").closest("tr")!;
  for (const text of ["1,27", "Годно", "0,62", "годно", "Иванова А. А.", "К-15"]) expect(row).toHaveTextContent(text);
  expect(screen.getByText(/ЭТК ред\. 4 · Осмотр · КСВН ≤ 1,3 \(каждое изделие\) · Паспорт/)).toBeInTheDocument();
});

it("shows a harness КБ with continuity and no VSWR columns at all", async () => {
  serve();
  render(<ProductionRegistry />);
  fireEvent.click(await screen.findByText("Жгут питания"));
  const items = await screen.findByRole("region", { name: "Изделия КБ КБ2" });
  expect(within(items).getByRole("columnheader", { name: /Прозвонка/ })).toBeInTheDocument();
  expect(within(items).queryByRole("columnheader", { name: /КСВН|Затухание/ })).not.toBeInTheDocument();
  expect(within(items).getByText("не годно · обрыв цепи 3")).toBeInTheDocument();
});

it("opens the КБ card with what is measured and how, the norm source and the method links", async () => {
  serve();
  render(<ProductionRegistry />);
  fireEvent.click(await screen.findByRole("button", { name: "Карточка КБ 591К.3 · КБ1" }));
  const card = await screen.findByRole("dialog", { name: "КБ КБ1 · 591К.3" });
  expect(await within(card).findByText("≤ 1,30 в полосе 1000–3000 МГц")).toBeInTheDocument();
  expect(within(card).getByText((_, element) => element?.tagName === "DD" && /^каждое изделие · норма ≤ 1,3 · 1\s?000–3\s?000 МГц$/.test(element.textContent ?? ""))).toBeInTheDocument();
  expect(within(card).getByText("≤ 2,4 дБ")).toBeInTheDocument();
  expect(within(card).getAllByRole("link", { name: "СТО ФРАК-002-2026" })[0]).toHaveAttribute("href", "?section=quality&tab=methods&doc=sto-002");
  expect(within(card).getAllByRole("link", { name: "СТО ФРАК-003-2026" })[0]).toHaveAttribute("href", "?section=quality&tab=methods&doc=sto-003");
  // Коаксиальный осмотр — по СТО-003, не по СТО-001; КСВН — метод СТО-002 и критерии СТО-003.
  expect(within(card).queryByRole("link", { name: "СТО ФРАК-001-2026" })).toBeNull();
  expect(within(card).getByText(/СИ\.034 Анализатор цепей S50180/)).toBeInTheDocument();
  expect(within(card).getByRole("region", { name: "Изделия КБ КБ1" })).toBeInTheDocument();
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

it("loads a КБ once for the expanded row and its card, with the list filters, and exports its items", async () => {
  const calls = serve();
  render(<ProductionRegistry />);
  await screen.findByText("Жгут питания");
  fireEvent.click(screen.getByRole("tab", { name: /Принято ОТК/ }));
  await waitFor(() => expect(calls.at(-1)).toContain("status=Принято+ОТК"));
  fireEvent.click(await screen.findByText("Кабель ВЧ RG-316, SMA–SMA"));
  const items = await screen.findByRole("region", { name: "Изделия КБ КБ1" });
  expect(within(items).getByRole("button", { name: "Excel" })).toBeInTheDocument();
  expect(screen.getByText(/Изделия по отбору: 1 из 3/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Карточка КБ 591К.3 · КБ1" }));
  await screen.findByRole("dialog", { name: "КБ КБ1 · 591К.3" });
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
  expect(await screen.findByText(/справочник недоступен/)).toBeInTheDocument();
  expect(screen.getByText(/План ОТК не собран/)).toBeInTheDocument();
  expect(within(screen.getByRole("region", { name: "Изделия КБ КБ1" })).getByRole("columnheader", { name: /^КСВН/ })).toBeInTheDocument();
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

it("offers the «Отгружено» tab, tags КБ without serials and hides Брак/Доработка while they are zero", async () => {
  const calls: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    calls.push(decodeURIComponent(String(input)));
    return json({ ...page([SHIPPED, BARE]), counts: counts({ "Сдано на ГП": 501, "Отгружено": 1502 }) });
  });
  render(<ProductionRegistry />);
  const bare = (await screen.findByText("Шлейф без номеров")).closest("tr")!;
  expect(bare).toHaveTextContent("без номеров");
  expect(bare).toHaveTextContent("1500");
  expect(bare).toHaveTextContent("500");
  expect(screen.getByRole("tab", { name: /Отгружено/ })).toHaveTextContent("1502");
  expect(screen.getByText("без ОТК 2")).toBeInTheDocument();
  expect(screen.getByText(/отгружено 1500/)).toBeInTheDocument();
  expect(screen.getByText(/отгружено 2$/)).toBeInTheDocument();
  expect(screen.queryByRole("columnheader", { name: /Брак/ })).not.toBeInTheDocument();
  expect(screen.queryByRole("columnheader", { name: /Доработка/ })).not.toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: /^Отгружено/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole("tab", { name: /Отгружено/ }));
  await waitFor(() => expect(calls.at(-1)).toContain("status=Отгружено"));
});

it("shows Брак and Доработка columns once some КБ has such items", () => {
  const titles = (groups: RegistryGroup[]) => groupColumns(() => undefined, { scrap: groups.some((g) => g.counts["Брак"] > 0), rework: groups.some((g) => g.counts["На доработке"] > 0) }).map((c) => c.title);
  expect(titles([COAX])).not.toContain("Брак");
  expect(titles([{ ...COAX, counts: counts({ "Брак": 1 }) }])).toContain("Брак");
});

it("opens the card of a КБ without serials with the warehouse figures instead of items", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (String(input).startsWith("/api/production/registry/kb")) {
      return json({ ...BARE, shown: 0, offset: 0, limit: 200, plan: null, plan_error: "", columns: [], rows: [] } satisfies KbCard);
    }
    return json(page([BARE]));
  });
  render(<ProductionRegistry />);
  fireEvent.click(await screen.findByRole("button", { name: "Карточка КБ 228К.21 · КБ1" }));
  const card = await screen.findByRole("dialog", { name: "КБ КБ1 · 228К.21" });
  expect(await within(card).findByText(/Изделия этой КБ сделаны без заводских номеров/)).toBeInTheDocument();
  expect(within(card).getByText("1500 шт · 09.10.2026")).toBeInTheDocument();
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
  expect(await screen.findByText("Отгружено · без ОТК")).toBeInTheDocument();
});

const ARCHIVE_ROW: RegistryItem = {
  ...ITEM, serial_id: "a1", factory_number: "FRX.591К.3.КБ1.9", position: 9, task_id: "", task_number: "", archive: true, etk_revision: null,
  status: "Отгружено", stored_status: "Отгружено", derived: true, no_qc: true, checks: {}, vswr: null, qc: null, passport: null, box: null,
};

it("tags a КБ whose numbers were assigned in ERP after shipment, and marks «без номеров» only without any", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json(page([{ ...COAX, archive: 1200, numbered: 1203 }, BARE])));
  render(<ProductionRegistry />);
  const row = (await screen.findByText("Кабель ВЧ RG-316, SMA–SMA")).closest("tr")!;
  const tag = within(row).getByText(/номера в ERP: 1\s?200/);
  expect(tag).toHaveAttribute("title", "Номера присвоены в ERP после отгрузки, на изделиях не нанесены");
  expect(row).not.toHaveTextContent("без номеров");
  expect(screen.getByText("Шлейф без номеров").closest("tr")).toHaveTextContent("без номеров");
});

it("says «Задание не запущено» for a КБ known only by archive numbers", async () => {
  const archived = { ...COAX, tasks: [], archive: 100, numbered: 100 };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (String(input).startsWith("/api/production/registry/kb")) {
      return json({ ...archived, shown: 1, offset: 0, limit: 200, plan: null, plan_error: "", columns: [], rows: [ARCHIVE_ROW] } satisfies KbCard);
    }
    return json(page([archived]));
  });
  render(<ProductionRegistry />);
  fireEvent.click(await screen.findByRole("button", { name: "Карточка КБ 591К.3 · КБ1" }));
  const card = await screen.findByRole("dialog");
  expect(await within(card).findByText("Задание не запущено")).toBeInTheDocument();
  expect(card).not.toHaveTextContent("ЭТК не выпущена");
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
  const items = await screen.findByRole("region", { name: "Изделия КБ КБ1" });
  const row = within(items).getByText("FRX.591К.3.КБ1.9").closest("tr")!;
  expect(row).toHaveTextContent("присвоен в ERP");
  expect(row).toHaveClass("reg-archive");
  expect(row).not.toHaveAttribute("title");
  fireEvent.click(row);
  fireEvent.keyDown(row, { key: "Enter" });
  expect(calls.filter((path) => path.includes("/qc/"))).toHaveLength(0);
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  // Обычная строка того же КБ по-прежнему открывает ОТК.
  expect(within(items).getByText("FRX.591К.3.КБ1.1").closest("tr")).toHaveAttribute("title", expect.stringContaining("Карточка ОТК изделия"));
});

it("pages a big КБ card: shows «Показано … из …», appends the next page and caches by offset", async () => {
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
  expect(await screen.findByText(/Показано 200 из 350\s?000/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Показать ещё 200" }));
  expect(await screen.findByText(/Показано 400 из 350\s?000/)).toBeInTheDocument();
  expect(screen.getByText(/текущая страница|текущую страницу/)).toBeInTheDocument();
  // Окно «Карточка» берёт обе страницы из кэша: первая — тот же запрос, вторая — новый запрос со смещением 200.
  fireEvent.click(screen.getByRole("button", { name: "Карточка КБ 591К.3 · КБ1" }));
  await screen.findByRole("dialog", { name: "КБ КБ1 · 591К.3" });
  const kb = calls.filter((path) => path.startsWith("/api/production/registry/kb"));
  expect(kb).toHaveLength(2);
  expect(kb[0]).toContain("limit=200");
  expect(kb[0]).not.toContain("offset=");
  expect(kb[1]).toContain("offset=200");
});
