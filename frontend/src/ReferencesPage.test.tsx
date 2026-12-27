import { CRIMP_COLUMN_TITLE } from "./CrimpCell";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReferencesPage } from "./ReferencesPage";
import type { Principal, ProductionInstrument } from "./api";
import { dbTab, findDbTab, openDbTab } from "./test/dbTabs";

const admin: Principal = {
  user: {
    id: "10000000-0000-0000-0000-000000000001",
    email: "admin@example.test",
    name: "Администратор",
    department: "ERP",
  },
  roles: ["admin"],
  access_level: "admin",
  permissions: { erpref: "edit", procurement: "edit" },
};

function json(body: unknown) {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); window.history.replaceState({}, "", "/"); });

/** Правка ячейки как в листе: щелчок, Enter, ввод, Enter. */
function typeInCell(cell: HTMLElement, value: string) {
  fireEvent.click(cell);
  fireEvent.keyDown(cell, { key: "Enter" });
  const input = within(cell).getByRole("textbox");
  fireEvent.change(input, { target: { value } });
  fireEvent.keyDown(input, { key: "Enter" });
}

it("loads the measuring tab from the canonical registry and resolves a legacy equipment link through the parent page", async () => {
  const canonical: ProductionInstrument = {
    id: "canonical-si", legacy_unit_id: "old-equipment-unit", version: 4,
    inventory_number: "СИ.118", name: "Линейка поверочная", instrument_type: "Линейный",
    kind: "Средство измерений", parent_id: null, serial_number: "Л-118", manufacturer: "Производитель",
    doc_designation: "Л-118", quantity: 1, storage_location: "ОТК", warehouse_grn: "",
    verification_number: null, verified_at: null, verification_due: null, status: "Поверка не подтверждена",
    files: [], custom_fields: {},
  };
  const requests: string[] = [];
  window.history.replaceState({}, "", "/?section=references&tab=ob_measuring&equipment=old-equipment-unit");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input); requests.push(path);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [], tabs: { ob_measuring: 103 } });
    if (path === "/api/references/column-views") return json({ views: {}, can_edit: true });
    if (path === "/api/references/instruments") return json({ instruments: [canonical], count: 1, quantity: 1,
      custom_columns: [], can_edit_identity: false, can_edit_custom: true });
    if (path === "/api/references/instruments/old-equipment-unit") return json({ instrument: canonical });
    if (path.includes("tab=mat")) return json({ metadata: null, records: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReferencesPage principal={admin} initialTab="ob_measuring" />);
  const dialog = await screen.findByRole("dialog", { name: "Средство измерений: Линейка поверочная" });
  expect(within(dialog).getByRole("heading", { level: 2 })).toHaveTextContent("СИ.118 · Линейка поверочная");
  expect(within(dialog).queryByLabelText("Наименование")).not.toBeInTheDocument();
  expect(new URLSearchParams(window.location.search).get("equipment")).toBe(canonical.id);
  expect(dbTab("Средства измерений")).toHaveTextContent(/1$/);
  expect(requests).toContain("/api/references/instruments");
  expect(requests).toContain("/api/references/instruments/old-equipment-unit");
  expect(requests.some((path) => path.includes("tab=ob_measuring") || path.startsWith("/api/production"))).toBe(false);
  fireEvent.click(within(dialog).getByRole("button", { name: "Закрыть" }));
  expect(screen.getByText("СИ.118")).toBeInTheDocument();
});

it("refreshes the canonical measuring registry after applying an Excel roundtrip", async () => {
  const canonical: ProductionInstrument = {
    id: "canonical-si", legacy_unit_id: null, version: 4,
    inventory_number: "СИ.118", name: "Линейка поверочная", instrument_type: "Линейный",
    kind: "Средство измерений", parent_id: null, serial_number: "Л-118", manufacturer: "Производитель",
    doc_designation: "Л-118", quantity: 1, storage_location: "ОТК", warehouse_grn: "",
    verification_number: null, verified_at: null, verification_due: null, status: "Поверка не подтверждена", files: [],
  };
  let applied = false;
  let catalogReads = 0;
  const uploads: string[] = [];
  const report = {
    tab: "ob_measuring", label: "Средства измерений", dry_run: true, applied: false, file_name: "Средства измерений.xlsx",
    columns: [{ field: "Полка", title: "Полка" }], ignored_columns: [], created: [],
    updated: [{ row: 2, id: canonical.id, title: canonical.name,
      changes: [{ field: "Полка", title: "Полка", old: "Старая полка", new: "Новая полка" }] }],
    conflicts: [], not_found: [], errors: [], unchanged: 0,
  };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path === "/api/references/column-views") return json({ views: {}, can_edit: true });
    if (path === "/api/references/instruments") {
      catalogReads += 1;
      return json({ instruments: [{ ...canonical, custom_fields: { Полка: applied ? "Новая полка" : "Старая полка" } }],
        count: 1, quantity: 1, custom_columns: ["Полка"], can_edit_identity: false, can_edit_custom: true });
    }
    if (path.includes("tab=mat")) return json({ metadata: null, records: [] });
    if (path === "/api/references/import/ob_measuring/file?dry_run=1") {
      uploads.push(path); return json(report);
    }
    if (path === "/api/references/import/ob_measuring/file?dry_run=0") {
      applied = true; uploads.push(path); return json({ ...report, dry_run: false, applied: true });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReferencesPage principal={admin} initialTab="ob_measuring" />);
  await screen.findByText("Старая полка", { selector: "td" });
  expect(catalogReads).toBe(1);
  const file = new File(["PK"], "Средства измерений.xlsx", { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" });
  fireEvent.change(screen.getByLabelText("Исправленная таблица .xlsx"), { target: { files: [file] } });
  const dialog = await screen.findByRole("dialog", { name: "Загрузка исправленной таблицы: Средства измерений" });
  fireEvent.click(await within(dialog).findByRole("button", { name: "Применить: 1 изменение, 0 новых" }));
  await waitFor(() => expect(within(screen.getByRole("region", { name: "Средства измерений" })).getByText("Новая полка", { selector: "td" })).toBeInTheDocument());
  expect(catalogReads).toBe(2);
  expect(uploads).toEqual([
    "/api/references/import/ob_measuring/file?dry_run=1",
    "/api/references/import/ob_measuring/file?dry_run=0",
  ]);
});

it("edits and atomically saves all reference maps", async () => {
  let payload: unknown;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/references/maps" && init?.method === "PUT") {
      payload = JSON.parse(String(init.body));
      return json(payload);
    }
    if (path === "/api/references/maps") return json({
      suppliers: [{ key: "example.ru", value: "Поставщик" }],
      countries: [{ key: "Fraxis", value: "Россия" }],
      gost_awg: [{ key: "0,35", value: "22" }],
      can_edit: { suppliers: true, gost_awg: true },
    });
    if (path === "/api/references/bases") return json({ bases: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReferencesPage principal={admin} initialTab="suppliers" />);
  typeInCell((await screen.findByText("Поставщик", { selector: "td" })), "Новый поставщик");
  await screen.findByText("Новый поставщик", { selector: "td" });
  expect(screen.getByRole("button", { name: /^Сохранить 1\sправку$/ })).toBeInTheDocument();
  openDbTab("Изготовитель → страна");
  typeInCell(await screen.findByText("Россия", { selector: "td" }), "Китай");
  await screen.findByText("Китай", { selector: "td" });
  fireEvent.click(screen.getByRole("button", { name: /^Сохранить 2\sправки$/ }));

  await waitFor(() => expect(payload).toEqual({
    suppliers: [{ key: "example.ru", value: "Новый поставщик" }],
    countries: [{ key: "Fraxis", value: "Китай" }],
    gost_awg: [{ key: "0,35", value: "22" }],
    loaded: {  // what the screen was given: rows somebody changed since are not erased (409)
      suppliers: [{ key: "example.ru", value: "Поставщик" }],
      countries: [{ key: "Fraxis", value: "Россия" }],
      gost_awg: [{ key: "0,35", value: "22" }],
    },
  }));
  expect(await screen.findByText("Справочники сохранены целиком")).toBeInTheDocument();
});

it("shows the versioned technology snapshot as a table of its own columns", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path.startsWith("/api/references/tech-operations?")) return json({
      metadata: {
        schema_version: 14,
        source_updated_at: "2026-09-20T12:00:00+02:00",
        imported_at: "2026-09-22T10:00:00+02:00",
        record_count: 1,
      },
      records: [{
        id: "20000000-0000-0000-0000-000000000001",
        tab: "ter",
        display_text: "Обжим контакта",
        source_sheet: "БД.ТЕР",
        fields: { terArticle: "ОП-01" },
      }],
    });
    if (path === "/api/references/bases") return json({ bases: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReferencesPage principal={admin} />);
  fireEvent.click(await findDbTab(/^Терминалы/));

  expect(await screen.findByText("ОП-01")).toBeInTheDocument();
  expect(screen.queryByText(/Схема v14/)).toBeNull(); // the one-time import line is gone (owner 29.09.2026)
  expect(screen.getByRole("columnheader", { name: "Артикул контакта" })).toBeInTheDocument();
  // «Операции» is the erptctpl tab; БД.ОБ / БД.ПРОВ / БД.МАТ are working bases (owner: «с оборудованием то же самое»).
  expect(screen.queryByRole("button", { name: /^Операции/ })).toBeNull();
  // «Прочие кабели» are closed (20.10.2026); «Материалы» is dissolved into purpose tabs
  for (const kept of [/^Оборудование операционное/, /^Монтажные провода/, /^Термоусадка/, /^Оболочки/, /^Расходники/]) expect(dbTab(kept)).toBeInTheDocument();
  const materialTabs = screen.getAllByRole("menuitemradio").filter((button) => /^(Термоусадка|Оболочки|Расходники)/.test(button.textContent ?? ""));
  expect(materialTabs.map((button) => button.firstChild?.textContent)).toEqual(["Термоусадка", "Оболочки", "Расходники"]);
  expect(screen.queryByRole("button", { name: /^Материалы/ })).toBeNull();
  expect(screen.queryByRole("button", { name: /^Провода и кабели/ })).toBeNull();
});


it("edits a technology row with the old value and hides editing for non-admins", async () => {
  let patched: unknown;
  const record = { id: "20000000-0000-0000-0000-000000000002", tab: "prov", display_text: "МГТФ", source_sheet: "БД.ПРОВ", fields: { Марка: "МГТФ", Сечение: "0,35" } };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path.startsWith("/api/references/tech-operations/") && init?.method === "PATCH") {
      patched = JSON.parse(String(init.body));
      return json(record);
    }
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, records: [record] });
    if (path === "/api/references/bases") return json({ bases: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  const { unmount } = render(<ReferencesPage principal={admin} />);
  fireEvent.click(await findDbTab("Терминалы"));
  fireEvent.click((await screen.findAllByText("МГТФ"))[0]); // RD8: у того, кто правит, строка сразу открывает окно записи
  fireEvent.change(screen.getByLabelText(/^Сечение/), { target: { value: "0,5" } });
  fireEvent.click(screen.getByRole("button", { name: /^Сохранить 1\sправку$/ }));

  await waitFor(() => expect(patched).toEqual({ edits: [{ field: "Сечение", old: "0,35", value: "0,5" }] }));
  expect(await screen.findByText(/^Сохранено: 1\sправка$/)).toBeInTheDocument();
  unmount();

  render(<ReferencesPage principal={{ ...admin, roles: ["foreman"], access_level: "foreman", permissions: { erpref: "view" } }} />);
  expect((await screen.findAllByText("МГТФ")).length).toBeGreaterThan(0);
  expect(screen.queryByRole("button", { name: "Править" })).toBeNull();
});

it("«Справочник: добавление» (наладчик): adds rows, edits cells, but the name is read-only and no columns are added", async () => {
  let patched: unknown;
  const record = { id: "20000000-0000-0000-0000-000000000002", tab: "ter", display_text: "МГТФ", source_sheet: "БД.ТЕР", fields: { Марка: "МГТФ", Сечение: "0,35" } };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path.startsWith("/api/references/tech-operations/") && init?.method === "PATCH") {
      patched = JSON.parse(String(init.body));
      return json(record);
    }
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, records: [record] });
    if (path === "/api/references/bases") return json({ bases: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReferencesPage principal={{ ...admin, roles: ["operator"], access_level: "operator", permissions: { erpref: "view", erprefadd: "edit" } }} />);
  fireEvent.click(await findDbTab("Терминалы"));
  expect(await screen.findByRole("button", { name: "+ Запись" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "+ Столбец" })).toBeNull();
  fireEvent.click((await screen.findAllByText("МГТФ"))[0]);
  expect(screen.getByLabelText(/^Марка/)).toHaveAttribute("readonly");
  expect(screen.queryByLabelText("Перенести в")).toBeNull();  // a move to «Наконечники» is the editor's
  fireEvent.change(screen.getByLabelText(/^Сечение/), { target: { value: "0,5" } });
  fireEvent.click(screen.getByRole("button", { name: /^Сохранить 1\sправку$/ }));
  await waitFor(() => expect(patched).toEqual({ edits: [{ field: "Сечение", old: "0,35", value: "0,5" }] }));
});

it("offers the create form on an empty tab from the known column schema", async () => {
  let created: unknown;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/tech-operations" && init?.method === "POST") {
      created = JSON.parse(String(init.body));
      return json({ id: "1", tab: "mat", display_text: "Трубка", source_sheet: "", fields: {} });
    }
    if (path.startsWith("/api/references/tech-operations?")) return json({
      metadata: null, columns: ["Наименование", "Группа"], records: [],
    });
    if (path === "/api/references/bases") return json({ bases: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReferencesPage principal={admin} />);
  fireEvent.click(await findDbTab("Коаксиальные разъёмы"));
  const add = await screen.findByRole("button", { name: "+ Запись" });
  await waitFor(() => expect(add).toBeEnabled());
  fireEvent.click(add);
  const form = screen.getByRole("form", { name: /^Новая запись/ });
  fireEvent.change(within(form).getByLabelText(/^Наименование/), { target: { value: "Трубка" } });
  expect(within(form).getByLabelText(/^Группа/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Сохранить запись" }));

  await waitFor(() => expect(created).toEqual({ tab: "coax", fields: { Наименование: "Трубка", Группа: "" } }));
});

it("opens the retired «Ø изоляции по маркам» key (kab_awg) on the hookup wires and has no tab of that name", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, records: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path === "/api/references/cables") return json({ columns: [], counts: { coax: 0, wire: 0, multi: 0 }, rows: [], gauges: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReferencesPage principal={admin} initialTab="kab_awg" />);
  expect(await findDbTab(/^Монтажные провода/)).toHaveAttribute("aria-pressed", "true");
  expect(screen.queryByRole("button", { name: /Ø изоляции по маркам/ })).toBeNull();
  expect(screen.queryByLabelText("Артикул провода")).toBeNull();
});

it("shows record counts on the tabs and opens a base from its tab", async () => {
  const opened: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [
      { id: "coax", label: "БД.КОАКС — коаксиал", editable: true, icon: "📡", sub: "разделка", count: 42 },
    ] });
    if (path.startsWith("/api/references/tech-operations?")) {
      opened.push(path);
      return json({ metadata: null, records: [] });
    }
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReferencesPage principal={admin} />);
  const prov = await findDbTab("Коаксиальные разъёмы");
  await waitFor(() => expect(prov).toHaveTextContent("42"));
  expect(screen.queryByRole("button", { name: "Операции" })).toBeNull(); // no erptctpl grant
  fireEvent.click(prov);
  await waitFor(() => expect(opened.some((path) => path.includes("tab=coax"))).toBe(true));
});

it("opens the templates tab by its own key without the reference book (ID-3)", async () => {
  const paths: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    paths.push(path);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: [
      { id: "cut", code: "CUT_WIRE_auto", side: "", title: "CUT_WIRE_auto | Резка", name: "Резка", category: "Резка", steps: 1, tooling: 1 },
    ] });
    if (path === "/api/techcards/connector-families") return json({ items: [], match: null });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReferencesPage principal={{ ...admin, roles: ["foreman"], access_level: "foreman", permissions: { erptctpl: "view" } }} />);
  expect(await screen.findByText("CUT_WIRE_auto")).toBeInTheDocument();
  expect(screen.getByRole("heading", { name: "База данных", level: 1 })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Терминалы" })).toBeNull();
  await waitFor(() => expect(dbTab(/^Операции/)).toHaveTextContent("1"));
  expect(paths.every((path) => path.startsWith("/api/techcards/"))).toBe(true); // nothing of the reference book
});

it("lets the buyer edit supplier maps and shows no separate ГОСТ→AWG map (it is the СПР.КАБ table)", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({
      suppliers: [{ key: "склад", value: "Склад" }], countries: [], gost_awg: [{ key: "0,35", value: "22" }],
      can_edit: { suppliers: true, gost_awg: false },
    });
    if (path === "/api/references/bases") return json({ bases: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReferencesPage principal={{ ...admin, roles: ["tech_lead"], access_level: "tech_lead", permissions: { erpref: "view", procurement: "edit" } }} initialTab="suppliers" />);
  expect(await screen.findByText("Склад", { selector: "td" })).toHaveClass("dt-editable");
  expect(screen.queryByRole("button", { name: "ГОСТ → AWG" })).toBeNull();
  expect(screen.getByRole("button", { name: "+ Запись" })).toBeInTheDocument(); // saving appears with the first edit
});

it("shows no D1–D3 at the connectors (they are the cable's) and keeps them out of the edit form", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path === "/api/references/cables") return json({ columns: [], counts: { coax: 0, wire: 0, multi: 0, lan: 0 }, rows: [], gauges: [] });
    if (path.startsWith("/api/references/tech-operations?tab=kab_coax")) return json({
      metadata: null, columns: ["Кабель", "D1", "D2", "D3"],
      records: [{ id: "k", tab: "kab_coax", display_text: "RG58", source_sheet: "", fields: { Кабель: "RG58", D1: "1", D2: "2,95", D3: "3,5" } }],
    });
    if (path.startsWith("/api/references/tech-operations?tab=coax")) return json({
      metadata: null, columns: ["Артикул", "Провод", "D1", "D2", "D3", "L1"],
      records: [
        { id: "c1", tab: "coax", display_text: "BNC", source_sheet: "БД.КОАКС", fields: { Артикул: "BNC-C58P", Провод: "RG-58", D1: "9", D2: "9", D3: "9", L1: "5" } },
        { id: "c2", tab: "coax", display_text: "N", source_sheet: "БД.КОАКС", fields: { Артикул: "N-111/10D", Провод: "10D-FB", D1: "", D2: "", D3: "", L1: "7" } },
      ],
    });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReferencesPage principal={admin} initialTab="coax" />);
  expect(await screen.findByText("BNC-C58P")).toBeInTheDocument();
  expect(screen.queryByText(/2,95/)).toBeNull(); // D кабеля в таблице разъёмов нет (владелец 17.10)
  expect(screen.queryByRole("columnheader", { name: /D1/ })).toBeNull();
  // RD8: у того, кто правит, строка сразу открывает окно записи (карточка разъёма — для чтения).
  fireEvent.click(screen.getByText("BNC-C58P"));
  expect(screen.getByLabelText(/^L1/)).toBeInTheDocument();
  expect(screen.queryByLabelText(/^D1/)).toBeNull();
});

it("shows БД.ОБ as cards by type with every column and the БД.ОП operations that use the unit", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path.includes("tab=ob")) return json({ metadata: null, records: [
      { id: "e1", tab: "ob", display_text: "EW-05F", source_sheet: "БД.ОБ", fields: { baseValue: "EW-05F+M/Автомат", "Тип": "Оборудование", "Инв. номер": "ОБ.015", "Наменование": "Автомат мерной резки", "Производитель": "Eraser", "Для базы": "EW-05F+M/Автомат", "Стоимость": "900 000,00" } },
      { id: "e2", tab: "ob", display_text: "Линейка", source_sheet: "БД.ОБ", fields: { "Тип": "Инструмент", "Инв. номер": "ОБ.048", "Наменование": "Линейка", "Для базы": "Линейка" } },
    ] });
    if (path.includes("tab=op")) return json({ metadata: null, records: [
      { id: "o1", tab: "op", display_text: "Резка", source_sheet: "БД.ОП", fields: { opNumber: "CUT_WIRE_auto", "Машина": "EW-05F+M/Автомат" } },
    ] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReferencesPage principal={admin} initialTab="ob" />);
  expect(await screen.findByText("ОБ.015")).toBeInTheDocument();
  expect(screen.getAllByText(/2 модели · 2 шт\./).length).toBeGreaterThan(0);
  expect(dbTab("Инструмент")).toBeInTheDocument();
  // «Операций» — число операций БД.ОП, что ссылаются на единицу.
  await waitFor(() => expect(within(screen.getByText("ОБ.015").closest("tr") as HTMLElement).getAllByRole("cell").map((cell) => cell.textContent)).toContain("1"));

  fireEvent.click(screen.getByText("ОБ.015"));
  expect(within(screen.getByRole("dialog", { name: "Карточка оборудования" })).getByText("900 000,00")).toBeInTheDocument();
  expect(screen.getByText("CUT_WIRE_auto")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /^Наименование: Автомат мерной резки — править/ })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Ещё такой же" })).toBeInTheDocument();
  expect(screen.queryByRole("columnheader", { name: "Код терминалов" })).toBeNull(); // only crimp tools and dies have terminal codes
});

it("shows the terminal-code column in the instances table of a crimp tool only", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path.includes("tab=ob")) return json({ metadata: null, records: [
      { id: "c1", tab: "ob", display_text: "Пресс", source_sheet: "БД.ОБ", fields: { baseValue: "Пресс", "Тип": "Обжимной инструмент", "Инв. номер": "ОБ.101", "Наменование": "Пресс", "Для базы": "Пресс", "Код терминалов": "KT-77" } },
    ] });
    if (path.includes("tab=op")) return json({ metadata: null, records: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReferencesPage principal={admin} initialTab="ob" />);
  fireEvent.click(await screen.findByText("ОБ.101"));
  expect(within(screen.getByRole("dialog", { name: "Карточка оборудования" })).getByRole("columnheader", { name: "Код терминалов" })).toBeInTheDocument();
});

it("БД-1: terminals show Russian headers and «гнездо/штырь» instead of the sheet's English words", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path.startsWith("/api/references/tech-operations?")) return json({
      metadata: null,
      columns: ["Product Name", "Series", "Тип\n контакта", "Артикул\n контакта (REEL)", "Высота обжима проводника , мм", "Усилие обрыва контакта, N", "От AWG", "До AWG", "Максисмальная сила тока, А", "Ссылка на DATASHEET на сайте производителя"],
      records: [
        { id: "t1", tab: "ter", display_text: "DS1070", source_sheet: "БД.ТЕР", fields: { "Product Name": "DS1070", "Series": "I-DS1070", "Тип\n контакта": "Female", "Артикул\n контакта (REEL)": "T-DS1070-SC600", "Высота обжима проводника , мм": "28 AWG: 0,52–0,58; 26 AWG: 0,56–0,62", "Усилие обрыва контакта, N": "28 AWG: 10\n26 AWG: 20", "От AWG": "30", "До AWG": "26", "Максисмальная сила тока, А": "3", "Ссылка на DATASHEET на сайте производителя": "https://example.test/ds1070-datasheet-with-a-very-long-address.pdf" } },
        { id: "t2", tab: "ter", display_text: "DS1073", source_sheet: "БД.ТЕР", fields: { "Product Name": "DS1073", "Series": "I-DS1073", "Тип\n контакта": "Male (Pin)", "Артикул\n контакта (REEL)": "T-DS1073-PC800", "Высота обжима проводника , мм": "", "Усилие обрыва контакта, N": "", "От AWG": "22", "До AWG": "22", "Максисмальная сила тока, А": "3", "Ссылка на DATASHEET на сайте производителя": "" } },
      ],
    });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReferencesPage principal={admin} initialTab="ter" />);
  expect(await screen.findByText("T-DS1070-SC600")).toBeInTheDocument();
  const headers = screen.getAllByRole("columnheader").map((header) => header.textContent?.trim());
  expect(headers[0]).toBe("Артикул контакта (катушка)");
  // the series is said in the heading of the block, not in every row (REF-W13)
  expect(headers).not.toContain("Серия");
  for (const russian of ["Тип контакта", "Артикул контакта (катушка)", CRIMP_COLUMN_TITLE, "AWG", "Макс. ток, А"]) expect(headers).toContain(russian);
  expect(headers.join("|")).not.toMatch(/Product|Series|REEL|DATASHEET|, N/);
  // Обжим: по строке на сечение, сечение один раз; пустой обжим — одно «—»; «От/До AWG» — одна колонка «30–26».
  const crimpRows = Array.from(document.querySelectorAll(".crimp-row")).map((row) => row.textContent);
  expect(crimpRows).toEqual(["28 AWG0,52–0,58—10 Н", "26 AWG0,56–0,62—20 Н"]);
  expect(screen.getByText("30–26")).toBeInTheDocument();
  expect(headers).not.toContain("От AWG");
  // Female/Male → гнездо/штырь (значение в форме правки остаётся как на листе).
  expect(screen.getByText("гнездо")).toBeInTheDocument();
  expect(screen.getByText("штырь")).toBeInTheDocument();
  expect(screen.queryByText("Female")).toBeNull();
  // Ссылка на даташит по умолчанию скрыта — строка остаётся одной строкой, колонка включается в «Колонки».
  expect(headers.join("|")).not.toMatch(/Даташит/);
});

it("БД-5: equipment shows «ЦАР» whatever case the sheet wrote and lists units as table rows", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path.includes("tab=ob")) return json({ metadata: null, records: [
      { id: "e1", tab: "ob", display_text: "x", source_sheet: "БД.ОБ", fields: { "Тип": "Инструмент", "Инв. номер": "ОБ.048", "Наменование": "Дифманометр", "Расположение": "Цар", "Для базы": "DT-8920" } },
    ] });
    if (path.includes("tab=op")) return json({ metadata: null, records: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReferencesPage principal={admin} initialTab="ob" />);
  const row = (await screen.findByText("ОБ.048")).closest("tr") as HTMLElement;
  expect(within(row).getByText("ЦАР")).toBeInTheDocument();
  expect(screen.queryByText("Цар")).toBeNull();
  fireEvent.click(row);
  expect(screen.getByText("Экземпляры")).toBeInTheDocument();
  expect(within(screen.getByText("Экземпляры").closest(".tr-block") as HTMLElement).getByText("ЦАР")).toBeInTheDocument();
});

const unitFields = (inv: string, extra: Record<string, string> = {}) => ({
  "Тип": "Оборудование", "Инв. номер": inv, "Наменование": "Станция паяльная", "Артикул": "8620DX-Pro", "Производитель": "SUGON",
  "Расположение": "ЦАР", "Для базы": "8620DX-Pro/Станция паяльная", ...extra,
});

it("collapses the units of one model into a row with a count and an inventory range; search finds a unit", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path.includes("tab=ob")) return json({ metadata: null, records: [
      ...[1, 2, 3].map((k) => ({ id: `u${k}`, tab: "ob", display_text: "x", source_sheet: "БД.ОБ", fields: unitFields(`ОБ.070.${k}`) })),
      { id: "s1", tab: "ob", display_text: "y", source_sheet: "БД.ОБ", fields: { "Тип": "Оборудование", "Инв. номер": "ОБ.044", "Наменование": "Блок питания", "Артикул": "APS3010H", "Для базы": "APS3010H/Блок питания" } },
    ] });
    if (path.includes("tab=op")) return json({ metadata: null, records: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReferencesPage principal={admin} initialTab="ob" />);
  expect(await screen.findByText("ОБ.070.1–3")).toBeInTheDocument();
  expect(screen.getByText("3 шт.")).toBeInTheDocument();
  expect(screen.getByText("ОБ.044")).toBeInTheDocument();
  expect(screen.queryByText("ОБ.070.2")).toBeNull();
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "ОБ.070.2" } });
  expect(screen.getByText("ОБ.070.1–3")).toBeInTheDocument();
  expect(screen.queryByText("ОБ.044")).toBeNull();
  fireEvent.click(screen.getByText("ОБ.070.1–3"));
  expect(screen.getByText("Экземпляры")).toBeInTheDocument();
  expect(screen.getByText("ОБ.070.2")).toBeInTheDocument();
});

it("the new record form asks for the essentials first, proposes the inventory number and keeps the rest folded", async () => {
  const posted: Array<Record<string, unknown>> = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path.startsWith("/api/references/tech-operations/equipment-number")) return json({ inventory: "ОБ.105", row: "190" });
    if (path.includes("tab=ob")) return json({ metadata: null, columns: ["№", "Тип", "Инв. номер", "Артикул", "Наменование", "Производитель", "Расположение", "Стоимость", "Для базы"], records: [
      { id: "s1", tab: "ob", display_text: "y", source_sheet: "БД.ОБ", fields: unitFields("ОБ.104") },
    ] });
    if (path.includes("tab=op")) return json({ metadata: null, records: [] });
    if (path === "/api/references/tech-operations" && init?.method === "POST") {
      posted.push(JSON.parse(String(init.body)));
      return json({ id: "n1", tab: "ob", display_text: "x", source_sheet: "", fields: {} });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReferencesPage principal={admin} initialTab="ob" />);
  fireEvent.click(await screen.findByRole("button", { name: "+ Запись" }));
  await waitFor(() => expect(screen.getByLabelText("Инв. номер")).toHaveValue("ОБ.105"));
  expect(screen.getByLabelText("Тип")).toHaveValue("Оборудование");
  expect(screen.queryByLabelText("Поле Стоимость")).not.toBeVisible();
  expect(screen.queryByLabelText("Поле №")).toBeNull();
  fireEvent.change(screen.getByLabelText("Наименование"), { target: { value: "Новый станок" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить запись" }));
  await waitFor(() => expect(posted).toHaveLength(1));
  expect((posted[0].fields as Record<string, string>)["Наменование"]).toBe("Новый станок");
  expect((posted[0].fields as Record<string, string>)["Инв. номер"]).toBe("ОБ.105");
});

it("БД.ОБ: the machine card is a window — the list stays, another row switches it, × and Esc close it, a reload reopens it", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path.includes("tab=ob")) return json({ metadata: null, records: [
      { id: "a1", tab: "ob", display_text: "x", source_sheet: "БД.ОБ", fields: unitFields("ОБ.010", { "Срок окупаемости": "14 мес.", "Стоимость": "900 000,00" }) },
      { id: "b1", tab: "ob", display_text: "y", source_sheet: "БД.ОБ", fields: { "Тип": "Оборудование", "Инв. номер": "ОБ.044", "Наменование": "Блок питания", "Артикул": "APS3010H", "Для базы": "APS3010H/Блок питания" } },
    ] });
    if (path.includes("tab=op")) return json({ metadata: null, records: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  window.history.replaceState({}, "", "/");
  const { unmount } = render(<ReferencesPage principal={admin} initialTab="ob" />);
  fireEvent.click(await screen.findByText("ОБ.010"));
  const panel = screen.getByRole("dialog", { name: "Карточка оборудования" });
  expect(within(panel).getAllByText("Станция паяльная").length).toBeGreaterThan(0);
  expect(within(panel).getByText("8620DX-Pro · SUGON · Оборудование · ЦАР")).toBeInTheDocument();
  expect(within(panel).getByText("расчёт")).toBeInTheDocument(); // окупаемость is derived
  expect(screen.getByText("Блок питания")).toBeInTheDocument(); // the list is still there
  expect(window.location.search).toContain("equipment=a1");

  fireEvent.click(screen.getByText("Блок питания"));
  expect(within(screen.getByRole("dialog", { name: "Карточка оборудования" })).getByText("APS3010H · Оборудование")).toBeInTheDocument();
  expect(window.location.search).toContain("equipment=b1");

  fireEvent.keyDown(screen.getByRole("dialog", { name: "Карточка оборудования" }), { key: "Escape" });
  expect(screen.queryByRole("dialog", { name: "Карточка оборудования" })).toBeNull();
  expect(window.location.search).not.toContain("equipment");
  expect(screen.getByText("ОБ.010")).toBeInTheDocument();

  fireEvent.click(screen.getByText("ОБ.010"));
  fireEvent.click(screen.getByRole("button", { name: "Закрыть карточку" }));
  expect(screen.queryByRole("dialog", { name: "Карточка оборудования" })).toBeNull();

  fireEvent.click(screen.getByText("ОБ.010"));
  unmount();
  render(<ReferencesPage principal={admin} initialTab="ob" />);
  expect(await screen.findByRole("dialog", { name: "Карточка оборудования" })).toBeInTheDocument();
  window.history.replaceState({}, "", "/");
});

it("БД.ОБ: a click on a value edits it in the card — a model value goes to every unit, a unit's place to that unit only; operations are only listed", async () => {
  const patched: Array<{ id: string; edits: Array<{ field: string; old: string; value: string }> }> = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path.includes("tab=ob")) return json({ metadata: null, records: [
      { id: "a1", tab: "ob", display_text: "x", source_sheet: "БД.ОБ", fields: unitFields("ОБ.010.1") },
      { id: "a2", tab: "ob", display_text: "x", source_sheet: "БД.ОБ", fields: unitFields("ОБ.010.2") },
    ] });
    if (path.includes("tab=op")) return json({ metadata: null, records: [
      { id: "o1", tab: "op", display_text: "Усадка", source_sheet: "БД.ОП", fields: { opNumber: "HEAT_TYT_short", "Название": "Усадка", "Машина": "8620DX-Pro/Станция паяльная" } },
    ] });
    if (path === "/api/references/tech-operations/crimp-codes") return json({ missing: [] });
    const id = path.match(/tech-operations\/(a\d)$/)?.[1];
    if (id && init?.method === "PATCH") {
      patched.push({ id, ...JSON.parse(String(init.body)) });
      return json({ id, tab: "ob", display_text: "x", source_sheet: "БД.ОБ", fields: {} });
    }
    throw new Error(`Unexpected request: ${path}`);
  });
  window.history.replaceState({}, "", "/");
  render(<ReferencesPage principal={admin} initialTab="ob" />);
  fireEvent.click(await screen.findByText("Станция паяльная"));
  const card = screen.getByRole("dialog", { name: "Карточка оборудования" });
  expect(within(card).getByRole("button", { name: "Править запись" })).toBeInTheDocument(); // no separate edit form
  expect(within(card).getByText("HEAT_TYT_short")).toBeInTheDocument();
  expect(within(card).queryByLabelText("Найти операцию")).toBeNull(); // tied in the operation's card
  expect(within(card).queryByRole("button", { name: /Отвязать/ })).toBeNull();

  fireEvent.click(within(card).getByRole("button", { name: "Артикул: 8620DX-Pro — править" }));
  const article = within(card).getByLabelText("Артикул");
  fireEvent.change(article, { target: { value: "8620DX-Pro2" } });
  fireEvent.keyDown(article, { key: "Enter" });
  await waitFor(() => expect(patched).toHaveLength(2));
  expect(patched.map((item) => item.id).sort()).toEqual(["a1", "a2"]);
  expect(patched.every((item) => item.edits[0].field === "Артикул" && item.edits[0].old === "8620DX-Pro" && item.edits[0].value === "8620DX-Pro2")).toBe(true);

  fireEvent.click(within(screen.getByRole("dialog", { name: "Карточка оборудования" })).getByRole("button", { name: "Расположение ОБ.010.2: ЦАР — править" }));
  const place = screen.getByLabelText("Расположение ОБ.010.2");
  fireEvent.change(place, { target: { value: "ЖУК" } });
  fireEvent.blur(place);
  await waitFor(() => expect(patched).toHaveLength(3));
  expect(patched[2]).toMatchObject({ id: "a2", edits: [{ field: "Расположение", old: "ЦАР", value: "ЖУК" }] });
  window.history.replaceState({}, "", "/");
});


it("«Аппликаторы» is a tab of its own; «＋» at an A-code of «Коды обжима без записи» opens a new applicator with that code", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path.includes("tab=ob")) return json({ metadata: null, records: [
      { id: "a1", tab: "ob", display_text: "x", source_sheet: "БД.ОБ", fields: unitFields("ОБ.010.1") },
    ] });
    if (path.includes("tab=op")) return json({ metadata: null, records: [] });
    if (path === "/api/references/tech-operations/crimp-codes") return json({ owners: {}, missing: [{ code: "A8", count: 43 }, { code: "M10", count: 43 }] });
    throw new Error(`Unexpected request: ${path}`);
  });
  window.history.replaceState({}, "", "/");
  render(<ReferencesPage principal={admin} initialTab="ob_applicators" />);
  expect(await findDbTab(/^Аппликаторы$/)).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "Создать запись для кода A8" }));
  expect(await screen.findByLabelText("Тип")).toHaveValue("Аппликаторы");
  expect(screen.getByLabelText("Код в базе терминалов")).toHaveValue("A8");
  window.history.replaceState({}, "", "/");
});

it("an M-code and an S-code are applicators too (owner 29.10: M — ОТП, A — автомат, S — незачищенные)", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path.includes("tab=ob")) return json({ metadata: null, records: [
      { id: "a1", tab: "ob", display_text: "x", source_sheet: "БД.ОБ", fields: unitFields("ОБ.010.1") },
    ] });
    if (path.includes("tab=op")) return json({ metadata: null, records: [] });
    if (path === "/api/references/tech-operations/crimp-codes") return json({ owners: {}, missing: [{ code: "A8", count: 43 }, { code: "M10", count: 43 }] });
    throw new Error(`Unexpected request: ${path}`);
  });
  window.history.replaceState({}, "", "/");
  render(<ReferencesPage principal={admin} initialTab="ob_applicators" />);
  expect(await findDbTab(/^Аппликаторы$/)).toBeInTheDocument();
  fireEvent.click(await screen.findByRole("button", { name: "Создать запись для кода M10" }));
  expect(await screen.findByLabelText("Тип")).toHaveValue("Аппликаторы");
  expect(screen.getByLabelText("Код в базе терминалов")).toHaveValue("M10");
  window.history.replaceState({}, "", "/");
});

it("a link from the global search opens its tab and fills the search with the word", async () => {
  window.history.replaceState({}, "", "/?section=references&tab=coax&q=sma");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, records: [] });
    throw new Error(`Unexpected request: ${path}`);
  });

  render(<ReferencesPage principal={admin} />);
  expect(await findDbTab(/^Коаксиальные разъёмы/)).toHaveAttribute("aria-pressed", "true");
  await waitFor(() => expect(screen.getByRole("searchbox")).toHaveValue("sma"));
  openDbTab(/^Терминалы/);
  await waitFor(() => expect(window.location.search).not.toContain("q="));
});

/* RD8, fix round (reviewer 10.12.2026): copy, rights of coax, «Расходники» create, «Тип контакта» words. */
const terColumns = ["Product Name", "Series", "Тип контакта", "Артикул контакта (REEL)", "Артикул контакта (BAG)", "Аппликатор", "Поставщик", "Артикул поставщика", "Цена", "Дата цены", "Ссылка"];
const terRecord = { id: "t1", tab: "ter", display_text: "DS1070", source_sheet: "БД.ТЕР", fields: {
  "Product Name": "DS1070", Series: "I-DS1070", "Тип контакта": "Female", "Артикул контакта (REEL)": "T-DS1070-SC600", "Артикул контакта (BAG)": "T-DS1070-B",
  Аппликатор: "A-12", Поставщик: "Платан", "Артикул поставщика": "PL-77", Цена: "3,5", "Дата цены": "01.12.2026", Ссылка: "https://example.test/p" } };

it("«Копировать» does not take the article, the bag article, the supply or the applicator of the source", async () => {
  const posted: Array<{ tab: string; fields: Record<string, string> }> = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path === "/api/references/tech-operations" && init?.method === "POST") { posted.push(JSON.parse(String(init.body))); return json(terRecord); }
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, columns: terColumns, records: [terRecord] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  fireEvent.click(await screen.findByText("T-DS1070-SC600"));
  fireEvent.click(await screen.findByRole("button", { name: "Копировать" }));
  const form = await screen.findByRole("form", { name: /^Новая запись/ });
  for (const label of [/^Артикул контакта \(катушка\)/, /^Артикул контакта \(пакет\)/, /^Аппликатор/, /^Поставщик/, /^Артикул поставщика/, /^Цена/, /^Дата цены/, /^Ссылка/]) {
    expect(within(form).getByLabelText(label)).toHaveValue("");
  }
  expect(within(form).getByLabelText(/^Серия/)).toHaveValue("I-DS1070"); // the type's own data is kept
  fireEvent.change(within(form).getByLabelText(/^Артикул контакта \(катушка\)/), { target: { value: "T-NEW" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить запись" }));
  await waitFor(() => expect(posted).toHaveLength(1));
  const sent = posted[0].fields;
  expect(sent["Артикул контакта (REEL)"]).toBe("T-NEW");
  for (const key of ["Артикул контакта (BAG)", "Аппликатор", "Поставщик", "Артикул поставщика", "Цена", "Дата цены", "Ссылка"]) expect(sent[key]).toBe("");
  expect(sent.Series).toBe("I-DS1070");
});

it("«В архив…» of a terminal window shows where it is used, asks a reason and takes the row out of the list", async () => {
  const posted: Array<{ path: string; body: unknown }> = [];
  let archived = false;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path === "/api/references/tech-operations/t1/usage") return json({ places: ["ЭТК 100К.1 поз. КБ1, выдана"], total: 3, complete: false });
    if (path === "/api/references/tech-operations/t1/reissue") return json({ cards: [], total: 0, checked: 0, more: 0, twin: "", auto: true, touches: false });
    if (path === "/api/references/tech-operations/t1/archive" && init?.method === "POST") {
      posted.push({ path, body: JSON.parse(String(init.body)) }); archived = true; return json({ id: "t1", tab: "ter", archived: true, reason: "дубль" });
    }
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, columns: terColumns, archived_count: archived ? 1 : 0, records: archived ? [] : [terRecord] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  fireEvent.click(await screen.findByText("T-DS1070-SC600"));
  fireEvent.click(await screen.findByRole("button", { name: "В архив…" }));
  const confirm = screen.getByRole("dialog", { name: /^В архив: / });
  expect(await within(confirm).findByText("ЭТК 100К.1 поз. КБ1, выдана")).toBeInTheDocument();
  expect(within(confirm).getByText("и ещё 2")).toBeInTheDocument();
  expect(within(confirm).getByText(/не успела пройти все места/)).toBeInTheDocument();
  fireEvent.change(within(confirm).getByLabelText("Причина"), { target: { value: "дубль" } });
  fireEvent.click(within(confirm).getByRole("button", { name: "В архив" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: /^В архив: / })).toBeNull());
  expect(posted).toEqual([{ path: "/api/references/tech-operations/t1/archive", body: { reason: "дубль" } }]);
  expect(await screen.findByText(/перенесена в архив/)).toBeInTheDocument();
  await waitFor(() => expect(screen.queryByText("T-DS1070-SC600")).toBeNull());
  expect(screen.getByRole("button", { name: "Архив · 1" })).toBeInTheDocument();
});

it("«Архив · N» lists the archived records and «Вернуть из архива» brings one back with a reason", async () => {
  const posted: unknown[] = [];
  let planFails = true;
  let archived = true;
  const shelved = { ...terRecord, archived: true, archive_reason: "дубль", archive_by: "Технолог", archive_at: "2026-12-22T10:00:00" };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path === "/api/references/tech-operations/t1/return-plan") {
      if (planFails) return new Response(JSON.stringify({ detail: "нет связи" }), { status: 500, headers: { "Content-Type": "application/json" } });
      return json({ brought: [{ field: "terStep", old: "1,5", new: "1,7" }] });
    }
    if (path === "/api/references/tech-operations/t1/reissue") return new Promise<Response>(() => {}); // the ETK check never answers
    if (path === "/api/references/tech-operations/t1/unarchive" && init?.method === "POST") {
      posted.push(JSON.parse(String(init.body))); archived = false; return json({ id: "t1", tab: "ter", archived: false, reason: "нужна" });
    }
    if (path.startsWith("/api/references/tech-operations?") && path.includes("include_archived=true")) {
      return json({ metadata: null, columns: terColumns, archived_count: archived ? 1 : 0, records: archived ? [shelved] : [terRecord] });
    }
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, columns: terColumns, archived_count: archived ? 1 : 0, records: archived ? [] : [terRecord] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  fireEvent.click(await screen.findByRole("button", { name: "Архив · 1" }));
  expect(await screen.findByText("Технолог")).toBeInTheDocument();
  expect(screen.getByText("дубль")).toBeInTheDocument();
  expect(screen.queryByText("Записей нет.")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Вернуть из архива" }));
  const window = screen.getByRole("dialog", { name: /^Вернуть из архива: / });
  expect(within(window).getByText("дубль")).toBeInTheDocument();
  await within(window).findByRole("button", { name: "Повторить" });
  expect(within(window).queryByLabelText("Причина")).toBeNull(); // nothing to confirm before the answer: the server may refuse a terminal
  planFails = false;
  fireEvent.click(await within(window).findByRole("button", { name: "Повторить" }));
  expect(within(window).getByRole("button", { name: "Вернуть из архива" })).toBeDisabled(); // the cells are not shown yet
  expect(await within(window).findByText("Шаг: 1,5 → 1,7")).toBeInTheDocument();  // shown before the return writes it
  expect(within(window).getByText("Проверяю выданные ЭТК…")).toBeInTheDocument(); // the return does not wait for it
  fireEvent.change(within(window).getByLabelText("Причина"), { target: { value: "нужна" } });
  fireEvent.click(within(window).getByRole("button", { name: "Вернуть из архива" }));
  await waitFor(() => expect(posted).toEqual([{ reason: "нужна", brought: [{ field: "terStep", old: "1,5", new: "1,7" }] }]));
  expect(await screen.findByText(/возвращена из архива/)).toBeInTheDocument();
});

it("a terminal whose part another row has: the archive window says the server's refusal at once and asks no reason, either way", async () => {
  const shelved = { ...terRecord, id: "t2", archived: true, archive_reason: "дубль", archive_by: "Технолог", archive_at: "2026-12-22T10:00:00" };
  const words = { t1: "В архив нельзя: у строки в архиве «97030-0001» тот же артикул.\nСначала очистите ячейку.", t2: "Вернуть нельзя: «97030-0001» — та же деталь" };
  const asked: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    const plan = /tech-operations\/(t[12])\/return-plan$/.exec(path);
    if (plan) return json({ brought: [], refused: words[plan[1] as "t1" | "t2"] });
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, columns: terColumns, archived_count: 1,
      records: path.includes("include_archived=true") ? [terRecord, shelved] : [terRecord] });
    if (/\/(usage|reissue)$/.test(path)) asked.push(path);
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  fireEvent.click(await screen.findByText("T-DS1070-SC600"));
  fireEvent.click(await screen.findByRole("button", { name: "В архив…" }));
  const archive = screen.getByRole("dialog", { name: /^В архив: / });
  expect(within(archive).queryByLabelText("Причина")).toBeNull(); // the answer first
  expect([...(await within(archive).findByRole("alert")).children].map((line) => line.textContent)).toEqual(words.t1.split("\n")); // why, then what to do
  expect(within(archive).queryByLabelText("Причина")).toBeNull();
  expect(within(archive).queryByRole("button", { name: "В архив" })).toBeNull();
  expect(asked).toEqual([]); // neither the places nor the issued ETK are looked for: nothing will happen
  fireEvent.click(within(archive).getByRole("button", { name: "Отмена" }));
  fireEvent.click(within(screen.getByRole("dialog")).getAllByRole("button", { name: /Закрыть/ })[0]);
  fireEvent.click(await screen.findByRole("button", { name: "Архив · 1" }));
  fireEvent.click(await screen.findByRole("button", { name: "Вернуть из архива" }));
  const back = screen.getByRole("dialog", { name: /^Вернуть из архива: / });
  expect(await within(back).findByRole("alert")).toHaveTextContent(words.t2);
  expect(within(back).getByText("дубль")).toBeInTheDocument();
  expect(within(back).queryByLabelText("Причина")).toBeNull();
  expect(within(back).queryByRole("button", { name: "Вернуть из архива" })).toBeNull();
});

it("«В архив…» of a record with an active twin names the issued ETK that move to it instead of the promise", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path === "/api/references/tech-operations/t1/usage") return json({ places: ["ЭТК 614К.1 поз. КБ1, выдана"], total: 1, complete: true });
    if (path === "/api/references/tech-operations/t1/reissue") return json({ cards: [{ card_id: "c1", project: "614К.1", item: "КБ1", product: "Жгут" }],
      total: 1, checked: 1, more: 0, twin: "T-DS1070-SC600", auto: true, touches: true });
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, columns: terColumns, archived_count: 0, records: [terRecord] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  fireEvent.click(await screen.findByText("T-DS1070-SC600"));
  fireEvent.click(await screen.findByRole("button", { name: "В архив…" }));
  const confirm = screen.getByRole("dialog", { name: /^В архив: / });
  expect(await within(confirm).findByText("1 выданная ЭТК перейдёт на действующую запись T-DS1070-SC600 и получит новую редакцию автоматически: 614К.1 КБ1."))
    .toBeInTheDocument();
  expect(within(confirm).queryByText(/находят её как раньше/)).toBeNull();
});

it("«В архив…» of the last active record of a key says the ETK go to an archived one, and that other contacts' calculated forces were not checked", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path === "/api/references/tech-operations/t1/usage") return json({ places: [], total: 0, complete: true });
    if (path === "/api/references/tech-operations/t1/reissue") return json({ cards: [{ card_id: "c1", project: "614К.1", item: "КБ1", product: "Жгут" }],
      total: 1, checked: 1, more: 0, twin: "", auto: true, touches: true, pull: true });
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, columns: terColumns, archived_count: 1, records: [terRecord] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  fireEvent.click(await screen.findByText("T-DS1070-SC600"));
  fireEvent.click(await screen.findByRole("button", { name: "В архив…" }));
  const confirm = screen.getByRole("dialog", { name: /^В архив: / });
  expect(await within(confirm).findByText("1 выданная ЭТК получит новую редакцию автоматически — действующей записи T-DS1070-SC600 не останется, ЭТК возьмут данные всех архивных записей: 614К.1 КБ1."))
    .toBeInTheDocument();
  expect(within(confirm).getByText(/ЭТК других контактов, где усилие отрыва взято как самое частое/)).toBeInTheDocument();
  expect(within(confirm).queryByText(/находят её как раньше/)).toBeNull();
});

it("a check of the issued ETK cut by its time budget says how many were checked, and the manual revision when auto is off", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path === "/api/references/tech-operations/t1/usage") return json({ places: [], total: 0, complete: true });
    if (path === "/api/references/tech-operations/t1/reissue") return json({ cards: [{ card_id: "c1", project: "614К.1", item: "КБ1", product: "Жгут" }],
      total: 5, checked: 3, more: 2, twin: "T-DS1070-SC600", auto: false, touches: true });
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, columns: terColumns, archived_count: 0, records: [terRecord] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  fireEvent.click(await screen.findByText("T-DS1070-SC600"));
  fireEvent.click(await screen.findByRole("button", { name: "В архив…" }));
  const confirm = screen.getByRole("dialog", { name: /^В архив: / });
  expect(await within(confirm).findByText(/при обновлении ЭТК вручную \(автоматическое обновление выключено\)/)).toBeInTheDocument();
  expect(within(confirm).getByText("Проверено 3 из 5 выданных ЭТК, где запись названа так же; остальные могут получить новую редакцию.")).toBeInTheDocument();
});

it("a failed read of the archive says so with «Повторить», not an empty list", async () => {
  let fail = true;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path.startsWith("/api/references/tech-operations?") && path.includes("include_archived=true")) {
      if (fail) return new Response(JSON.stringify({ detail: "нет связи" }), { status: 500, headers: { "Content-Type": "application/json" } });
      return json({ metadata: null, columns: terColumns, archived_count: 1, records: [{ ...terRecord, archived: true, archive_reason: "дубль" }] });
    }
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, columns: terColumns, archived_count: 1, records: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  fireEvent.click(await screen.findByRole("button", { name: "Архив · 1" }));
  expect(await screen.findByText(/Не удалось загрузить «Терминалы — архив»/)).toBeInTheDocument();
  expect(screen.queryByText("В архиве записей нет.")).toBeNull();
  fail = false;
  fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
  expect(await screen.findByText("дубль")).toBeInTheDocument();
});

it("a person with only the «add» right sees no «В архив…»", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, columns: terColumns, archived_count: 0, records: [terRecord] });
    if (path.startsWith("/api/techcards/") || path.startsWith("/api/references/tech-operations/crimp")) return json({ items: [], series: [], owners: {} });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReferencesPage principal={{ ...admin, roles: ["operator"], permissions: { erpref: "view", erprefadd: "edit" } }} initialTab="ter" />);
  fireEvent.click(await screen.findByText("T-DS1070-SC600"));
  expect(await screen.findByRole("dialog")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "В архив…" })).toBeNull();
});

it("«Тип контакта» in the window is a choice of the list's words and stores the sheet's value", async () => {
  const patched: unknown[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path.startsWith("/api/references/tech-operations/") && init?.method === "PATCH") { patched.push(JSON.parse(String(init.body))); return json(terRecord); }
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, columns: terColumns, records: [terRecord] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  fireEvent.click(await screen.findByText("T-DS1070-SC600"));
  const type = await screen.findByLabelText(/^Тип контакта/) as HTMLSelectElement;
  expect(type.tagName).toBe("SELECT");
  expect(within(type).getByRole("option", { name: "гнездо" })).toBeInTheDocument();
  expect(type.selectedOptions[0].textContent).toBe("гнездо");
  fireEvent.change(type, { target: { value: "Male" } });
  fireEvent.click(screen.getByRole("button", { name: /^Сохранить 1\sправку$/ }));
  await waitFor(() => expect(patched).toEqual([{ edits: [{ field: "Тип контакта", old: "Female", value: "Male" }] }]));
});

it("coax connectors: «Справочник: добавление» opens the card on a click, only the full editor opens the window", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path === "/api/references/cables") return json({ columns: [], counts: { coax: 0, wire: 0, multi: 0, lan: 0 }, rows: [], gauges: [] });
    if (path.startsWith("/api/references/tech-operations?tab=kab_coax")) return json({ metadata: null, columns: ["Кабель"], records: [] });
    if (path.startsWith("/api/references/tech-operations?tab=coax")) return json({ metadata: null, columns: ["Артикул", "Провод", "L1"],
      records: [{ id: "c1", tab: "coax", display_text: "BNC", source_sheet: "БД.КОАКС", fields: { Артикул: "BNC-C58P", Провод: "RG-58", L1: "5" } }] });
    throw new Error(`Unexpected request: ${path}`);
  });
  const setter: Principal = { ...admin, roles: ["operator"], access_level: "operator", permissions: { erpref: "view", erprefadd: "edit" } };
  const { unmount } = render(<ReferencesPage principal={setter} initialTab="coax" />);
  fireEvent.click(await screen.findByText("BNC-C58P"));
  expect(screen.queryByRole("form", { name: /^Запись/ })).toBeNull();
  expect(screen.getByRole("button", { name: "+ Запись" })).toBeInTheDocument(); // adding stays
  unmount();
  render(<ReferencesPage principal={admin} initialTab="coax" />);
  fireEvent.click(await screen.findByText("BNC-C58P"));
  expect(await screen.findByRole("form", { name: /^Запись/ })).toBeInTheDocument();
});

it("«Расходники»: «+ Запись» from the toolbar fills «Группа» with the list's group", async () => {
  let created: { fields: Record<string, string> } | undefined;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [] });
    if (path === "/api/references/bases") return json({ bases: [] });
    if (path === "/api/references/tech-operations" && init?.method === "POST") { created = JSON.parse(String(init.body)); return json({ id: "m2", tab: "mat", display_text: "Х", source_sheet: "", fields: {} }); }
    if (path.startsWith("/api/references/tech-operations?")) return json({ metadata: null, columns: ["Наименование", "Группа"],
      records: [{ id: "m1", tab: "mat", display_text: "Лента", source_sheet: "", fields: { Наименование: "Лента", Группа: "припой/флюс" } }] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReferencesPage principal={admin} initialTab="mat_use" />);
  const add = await screen.findByRole("button", { name: "+ Запись" });
  await waitFor(() => expect(add).toBeEnabled());
  fireEvent.click(add);
  const form = await screen.findByRole("form", { name: /^Новая запись/ });
  expect(within(form).getByLabelText(/^Группа/)).toHaveValue("припой/флюс");
  fireEvent.change(within(form).getByLabelText(/^Наименование/), { target: { value: "Трубка" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить запись" }));
  await waitFor(() => expect(created?.fields).toEqual({ Наименование: "Трубка", Группа: "припой/флюс" }));
});

it("takes the opened connector series out of the address when another tab is picked", async () => {
  window.history.replaceState({}, "", "/?section=references&tab=suppliers&series=jst-gh&equipment=u1");
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path === "/api/references/maps") return json({ suppliers: [], countries: [], gost_awg: [], can_edit: {} });
    if (path === "/api/references/bases") return json({ bases: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  render(<ReferencesPage principal={admin} initialTab="suppliers" />);
  await screen.findByText("Поставщик", { selector: "th, td, button, span" }).catch(() => undefined);
  openDbTab("Изготовитель → страна");
  const params = new URLSearchParams(window.location.search);
  expect(params.get("series")).toBeNull();
  expect(params.get("equipment")).toBeNull();
});
