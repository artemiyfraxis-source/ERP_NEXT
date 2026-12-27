import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { referencesApi, type CrimpSeries, type TechOperationRecord } from "./api";
import { EquipmentCards } from "./EquipmentCards";
import { TARGETS_KEY } from "./equipmentModel";
import type { EquipmentTab } from "./referenceTabs";
import { markingApi } from "./markingApi";
import { exportToExcel } from "./test/dbTabs";

beforeEach(() => { vi.spyOn(referencesApi, "crimpTargets").mockResolvedValue({ by_code: {} }); });
afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); window.history.replaceState({}, "", "/"); });

function card(type: string, inventory: string, code?: string) {
  vi.spyOn(referencesApi, "crimpCodes").mockResolvedValue({ owners: {}, missing: [] });
  vi.spyOn(referencesApi, "equipmentModels").mockResolvedValue({ models: [] });
  vi.spyOn(referencesApi, "equipmentLinksReport").mockRejectedValue(new Error("unavailable"));
  const record = { id: "unit", tab: "ob", display_text: "Пресс", source_sheet: "", fields: {
    Тип: type, "Инв. номер": inventory, Наменование: "Пресс", ...(code === undefined ? {} : { "Код в базе терминалов": code }),
  } } as TechOperationRecord;
  render(<EquipmentCards records={[record]} operations={[]} canEdit focusId="unit" onEdit={vi.fn()} onCreate={vi.fn()}
    onChanged={vi.fn()} onNotice={vi.fn()} onError={vi.fn()} />);
}

it("shows an applicator's code, makes its number read-only and removes automatic duplication", async () => {
  card("Аппликаторы", "ОБ.106", "M10");
  await waitFor(() => expect(referencesApi.crimpCodes).toHaveBeenCalled());
  expect(screen.queryByText("ОБ.106")).not.toBeInTheDocument();
  expect(screen.getAllByText("M10").length).toBeGreaterThan(0);
  expect(screen.queryByRole("button", { name: "Ещё такой же" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /Инв\. №.*править/ })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Код терминалов.*править/ })).toBeInTheDocument();
});

it("lets the owner supply a missing applicator code without suggesting one", async () => {
  card("Аппликаторы", "ОБ.126");
  fireEvent.click(screen.getByRole("button", { name: /Код терминалов.*править/ }));
  expect(screen.getByRole("textbox", { name: /Код терминалов/ })).toHaveValue("");
  await waitFor(() => expect(referencesApi.crimpCodes).toHaveBeenCalled());
});

it("keeps automatic additional units for measuring instruments", async () => {
  card("Средства измерений", "СИ.001");
  expect(screen.getByRole("button", { name: "Ещё такой же" })).toBeInTheDocument();
  expect(screen.getByRole("button", { name: /Инв\. № СИ\.001.*править/ })).toBeInTheDocument();
  await waitFor(() => expect(referencesApi.crimpCodes).toHaveBeenCalled());
});

it("opens marking profiles from the equipment card only on demand", async () => {
  vi.spyOn(markingApi, "machines").mockResolvedValue({ machines: [], printers: [] });
  card("Оборудование", "ОБ.101");
  expect(markingApi.machines).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Профили маркировки" }));
  expect(await screen.findByRole("dialog", { name: "Профили маркировки" })).toBeVisible();
  expect(await screen.findByText(/Профилей для этих экземпляров нет/)).toBeVisible();
});

it("sets who sets up a machine from its card next to the «Оборудование» checkbox", async () => {
  const puts: Array<{ path: string; body: unknown }> = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if ((init?.method ?? "GET") === "PUT") { puts.push({ path, body: JSON.parse(String(init?.body)) }); return new Response("{}", { status: 200 }); }
    if (path === "/api/references/equipment-shown") return new Response(JSON.stringify({ ids: ["unit"] }), { status: 200 });
    if (path === "/api/references/equipment-setup-by") return new Response(JSON.stringify({ technician_ids: [] }), { status: 200 });
    throw new Error(`Unexpected request: ${path}`);
  });
  card("Оборудование", "ОБ.019");
  const select = await screen.findByRole("combobox", { name: "Кто налаживает ОБ.019" });
  expect(select).toHaveValue("operator");
  expect(within(select).getAllByRole("option").map((option) => option.textContent)).toEqual(["Сам оператор", "Наладчик"]);
  expect(within(select.closest("table") as HTMLElement).getByRole("columnheader", { name: "Кто налаживает" })).toBeInTheDocument();
  expect(screen.getByRole("checkbox", { name: "Показывать ОБ.019 в «Оборудовании»" })).toBeChecked();
  fireEvent.change(select, { target: { value: "technician" } });
  await waitFor(() => expect(puts).toEqual([{ path: "/api/references/equipment/unit/setup-by", body: { setup_by: "technician" } }]));
  await waitFor(() => expect(screen.getByRole("combobox", { name: "Кто налаживает ОБ.019" })).toHaveValue("technician"));
});

function capabilities(tab: EquipmentTab, code = "A14", fail = false, fieldColumns: string[] = [TARGETS_KEY], links?: CrimpSeries[]) {
  vi.spyOn(referencesApi, "crimpCodes").mockResolvedValue({ owners: {}, missing: [] });
  vi.spyOn(referencesApi, "equipmentModels").mockResolvedValue({ models: [] });
  vi.spyOn(referencesApi, "equipmentLinksReport").mockRejectedValue(new Error("unavailable"));
  vi.mocked(referencesApi.crimpTargets).mockResolvedValue({ by_code: { A14: links ?? [
    { series: "SHR, SHD", maker: "JST", articles: ["SSH-003GA-P0.2"], doubtful: false },
    { series: "SHR, SHD", maker: "JST", articles: ["SSH-004"], doubtful: true },
  ] } });
  if (fail) vi.mocked(referencesApi.crimpTargets).mockRejectedValue(new Error("Нет связи с ERP"));
  const record = { id: "linked", tab, display_text: "Аппликатор", source_sheet: "", fields: {
    Тип: tab === "ob_applicators" ? "Аппликаторы" : tab === "ob_dies" ? "Матрицы" : "Обжимной инструмент",
    Наменование: "Обжим", "Инв. номер": "ОБ.001", "Код в базе терминалов": code, Артикул: "APLMK",
    [TARGETS_KEY]: JSON.stringify([
      { kind: "series", key: "s1", label: "JST SHR, SHD" },
      { kind: "series", key: "shr", label: "JST SHR" },
      { kind: "series", key: "shd", label: "SHD" },
      { kind: "series", key: "s2", label: "GHR" },
      { kind: "series", key: "s2", label: "GHR" },
      { kind: "series", key: "sh", label: "SH" },
    ]),
  } } as TechOperationRecord;
  render(<EquipmentCards records={[record]} operations={[]} tab={tab} fieldColumns={fieldColumns} canEdit={false}
    onEdit={vi.fn()} onCreate={vi.fn()} onChanged={vi.fn()} onNotice={vi.fn()} onError={vi.fn()} />);
}

it.each(["ob_applicators", "ob_dies", "ob_tools"] as const)("shows only linked contact articles on %s", async (tab) => {
  capabilities(tab);
  const contact = await screen.findByText("SSH-003GA-P0.2");
  const cell = contact.closest("td")!;
  expect(cell).toHaveTextContent("SSH-003GA-P0.2, SSH-004?");
  expect(within(cell).getByTitle("связь под вопросом в БД.ТЕР")).toHaveTextContent("SSH-004?");
  expect(within(cell).queryByText("GHR")).not.toBeInTheDocument();
  expect(within(cell).queryByText("JST SHR, SHD")).not.toBeInTheDocument();
  expect(within(cell).queryByText("JST SHR")).not.toBeInTheDocument();
  expect(within(cell).queryByText("SHD")).not.toBeInTheDocument();
  expect(within(cell).queryByText("SH")).not.toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: "Обжимает (артикулы контактов)" })).toBeInTheDocument();
  if (tab === "ob_applicators") {
    expect(screen.queryByRole("columnheader", { name: /Артикул/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Колонки" }));
    expect(screen.queryByRole("checkbox", { name: /^Артикул/ })).not.toBeInTheDocument();
  } else expect(screen.getByRole("columnheader", { name: /^Артикул$/ })).toBeInTheDocument();
});

it("exports the full contact list including collapsed articles and uncertainty markers", async () => {
  let blob: Blob | null = null;
  vi.spyOn(URL, "createObjectURL").mockImplementation((value) => { blob = value as Blob; return "blob:x"; });
  vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
  capabilities("ob_applicators", "A14", false, [TARGETS_KEY], [
    { series: "SHR", maker: "JST", articles: ["T10", "T1", "T2", "T3", "T4", "T5", "T6"], doubtful: true },
    { series: "SHD", maker: "JST", articles: ["T1"], doubtful: false },
  ]);
  await screen.findByText("T1");
  expect(screen.queryByText("T10?")).not.toBeInTheDocument();
  exportToExcel();
  const text = new TextDecoder("utf-16le").decode(await blob!.arrayBuffer());
  expect(text).toContain("Обжимает (артикулы контактов)");
  expect(text).toContain("T1, T2?, T3?, T4?, T5?, T6?, T10?");
  expect(text).not.toContain("JST SHR, SHD");
  expect(text).not.toContain("ещё");
  expect(text).not.toContain("свернуть");
  expect(text).not.toContain("APLMK");
});

it("expands and collapses articles in place without opening the card", async () => {
  capabilities("ob_applicators", "A14", false, [TARGETS_KEY], [
    { series: "SHR", maker: "JST", articles: Array.from({ length: 8 }, (_, index) => `T${index + 1}`), doubtful: false },
  ]);
  const more = await screen.findByRole("button", { name: "ещё 2" });
  expect(more).toHaveAttribute("aria-expanded", "false");
  more.focus();
  expect(more).toHaveFocus();
  expect(screen.queryByText("T7")).not.toBeInTheDocument();
  fireEvent.click(more);
  expect(screen.getByText("T7")).toBeInTheDocument();
  expect(screen.getByText("T8")).toBeInTheDocument();
  expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  const less = screen.getByRole("button", { name: "свернуть" });
  expect(less).toHaveAttribute("aria-expanded", "true");
  fireEvent.click(less);
  expect(screen.queryByText("T7")).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: "ещё 2" })).toHaveFocus();
});

it("shows all six articles without an expansion button", async () => {
  capabilities("ob_applicators", "A14", false, [TARGETS_KEY], [
    { series: "SHR", maker: "JST", articles: ["T6", "T5", "T4", "T3", "T2", "T1"], doubtful: false },
  ]);
  const last = await screen.findByText("T6");
  expect(last.closest("td")).toHaveTextContent("T1, T2, T3, T4, T5, T6");
  expect(screen.queryByRole("button", { name: /ещё \d/ })).not.toBeInTheDocument();
});

it("retains manual targets for a tool without a code", async () => {
  capabilities("ob_dies", "");
  await waitFor(() => expect(referencesApi.crimpTargets).toHaveBeenCalled());
  expect(screen.queryByText("SSH-003GA-P0.2")).not.toBeInTheDocument();
  expect(screen.getByText("JST SHR, SHD")).toBeInTheDocument();
  expect(screen.getAllByText("GHR")).toHaveLength(1);
});

it("shows the derived column even when the raw target field is absent from column metadata", async () => {
  capabilities("ob_applicators", "A14", false, []);
  expect(await screen.findByText("SSH-003GA-P0.2")).toBeInTheDocument();
  expect(screen.getByRole("columnheader", { name: /Обжимает/ })).toBeInTheDocument();
});

it("shows a visible error when terminal links cannot be loaded", async () => {
  capabilities("ob_dies", "A14", true);
  expect(await screen.findByRole("alert")).toHaveTextContent("Нет связи с ERP");
  expect(screen.getByText("GHR")).toBeInTheDocument();
});

it("sets the screen group of a model from its card and shows it in the model list", async () => {
  const puts: Array<{ path: string; body: unknown }> = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if ((init?.method ?? "GET") === "PUT") { const body = JSON.parse(String(init?.body)); puts.push({ path, body }); return new Response(JSON.stringify({ id: "m1", screen_group: body.group }), { status: 200 }); }
    if (path === "/api/references/equipment-shown") return new Response(JSON.stringify({ ids: [] }), { status: 200 });
    if (path === "/api/references/equipment-setup-by") return new Response(JSON.stringify({ technician_ids: [] }), { status: 200 });
    throw new Error(`Unexpected request: ${path}`);
  });
  vi.spyOn(referencesApi, "crimpCodes").mockResolvedValue({ owners: {}, missing: [] });
  vi.spyOn(referencesApi, "equipmentModels").mockResolvedValue({
    models: [{ id: "m1", screen_group: "cut" } as never],
    screen_groups: [{ code: "cut", label: "Резка" }, { code: "cut_crimp", label: "Резка и опрессовка" }],
  });
  vi.spyOn(referencesApi, "equipmentLinksReport").mockRejectedValue(new Error("unavailable"));
  const record = { id: "unit", tab: "ob", display_text: "Станок", source_sheet: "", equipment_model_id: "m1", equipment_screen_group: "cut", fields: {
    Тип: "Оборудование", "Инв. номер": "ОБ.019", Наменование: "Станок",
  } } as TechOperationRecord;
  render(<EquipmentCards records={[record]} operations={[]} canEdit focusId="unit" onEdit={vi.fn()} onCreate={vi.fn()}
    onChanged={vi.fn()} onNotice={vi.fn()} onError={vi.fn()} />);
  const select = await screen.findByRole("combobox", { name: "Группа на экране" });
  await waitFor(() => expect(select).toHaveValue("cut"));
  expect(screen.queryByText(/Авто — группа/)).toBeNull();
  expect(within(select).getAllByRole("option").map((option) => option.textContent)).toEqual(["авто", "Резка", "Резка и опрессовка"]);
  expect(screen.getByRole("columnheader", { name: "Группа на экране" })).toBeInTheDocument();
  fireEvent.change(select, { target: { value: "cut_crimp" } });
  await waitFor(() => expect(puts).toEqual([{ path: "/api/references/equipment-models/m1/screen-group", body: { group: "cut_crimp" } }]));
  await waitFor(() => expect(screen.getByRole("combobox", { name: "Группа на экране" })).toHaveValue("cut_crimp"));
  fireEvent.change(screen.getByRole("combobox", { name: "Группа на экране" }), { target: { value: "" } });
  await waitFor(() => expect(puts[1]).toEqual({ path: "/api/references/equipment-models/m1/screen-group", body: { group: null } }));
  expect(await screen.findByText("Авто — группа по названию и операциям.")).toBeInTheDocument();
});

it("shows the operations of a model by their Russian name first, the code as a small second line", async () => {
  vi.spyOn(referencesApi, "crimpCodes").mockResolvedValue({ owners: {}, missing: [] });
  vi.spyOn(referencesApi, "equipmentModels").mockResolvedValue({ models: [{ id: "m1", role: "operational" } as never] });
  vi.spyOn(referencesApi, "equipmentLinksReport").mockRejectedValue(new Error("unavailable"));
  const record = { id: "unit", tab: "ob", display_text: "Станок", source_sheet: "", equipment_model_id: "m1", fields: {
    Тип: "Оборудование", "Инв. номер": "ОБ.019", Наменование: "Станок",
  } } as TechOperationRecord;
  const operation = { id: "op1", tab: "op", display_text: "", source_sheet: "", equipment_links: [{ model_id: "m1" }],
    fields: { Номер: "CUT_WIRE+2strip+2mark", Название: "Резка с разделкой + маркировка" } } as unknown as TechOperationRecord;
  render(<EquipmentCards records={[record]} operations={[operation]} canEdit focusId="unit" onEdit={vi.fn()} onCreate={vi.fn()}
    onChanged={vi.fn()} onNotice={vi.fn()} onError={vi.fn()} />);
  const name = await screen.findByText("Резка с разделкой + маркировка");
  const line = name.closest(".eq-op-line") as HTMLElement;
  expect(line.firstElementChild).toBe(name);
  expect(within(line).getByText("CUT_WIRE+2strip+2mark")).toHaveClass("eq-op-code");
});

it("counts models with a problem once and names the kinds that have rows as sub-chips", async () => {
  vi.spyOn(referencesApi, "crimpCodes").mockResolvedValue({ owners: {}, missing: [] });
  const info = (id: string) => ({ id, name: id, article: "", maker: "", role: "operational", role_confirmed: false, display: `Модель ${id}`,
    unit_ids: [], inventory_numbers: [], operations: 1 }) as never;
  vi.spyOn(referencesApi, "equipmentModels").mockResolvedValue({ models: [] });
  vi.spyOn(referencesApi, "equipmentLinksReport").mockResolvedValue({
    counts: {}, operations: [{ operation_id: "o", number: "1", column: "Машина", position: 0, text: "х", reason: "unmatched", candidates: [] }],
    tools: [], templates: [], models_without_units: [info("a"), info("b")], models_units_disagree: [info("b")], roles_unconfirmed: [info("a"), info("c")],
  });
  const record = { id: "unit", tab: "ob", display_text: "Станок", source_sheet: "", fields: { Тип: "Оборудование", "Инв. номер": "ОБ.019", Наменование: "Станок" } } as TechOperationRecord;
  render(<EquipmentCards records={[record]} operations={[]} canEdit onEdit={vi.fn()} onCreate={vi.fn()}
    onChanged={vi.fn()} onNotice={vi.fn()} onError={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: /^Требуют разбора · 3\s+модели · 1\s+ячейка$/ }));
  for (const label of ["Ячейки операций без модели · 1", "Вид не подтверждён · 2", "Модели без единиц · 2", "Единицы расходятся · 1"]) {
    expect(screen.getByRole("button", { name: label })).toBeInTheDocument();
  }
  // a kind with nothing to sort has no chip
  expect(screen.queryByRole("button", { name: /· 0$/ })).toBeNull();
  expect(screen.queryByText(/Без привязки/)).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Модели без единиц · 2" }));
  expect(screen.getByRole("heading", { name: /Модели без единиц/ })).toBeInTheDocument();
  expect(screen.queryByRole("heading", { name: /Вид не подтверждён/ })).toBeNull();
});

it("never shows 0 for the chip while unlinked cells wait", async () => {
  vi.spyOn(referencesApi, "crimpCodes").mockResolvedValue({ owners: {}, missing: [] });
  vi.spyOn(referencesApi, "equipmentModels").mockResolvedValue({ models: [] });
  vi.spyOn(referencesApi, "equipmentLinksReport").mockResolvedValue({
    counts: {}, operations: [{ operation_id: "o", number: "1", column: "Машина", position: 0, text: "х", reason: "unmatched", candidates: [] }],
    tools: [], templates: [], models_without_units: [], models_units_disagree: [], roles_unconfirmed: [],
  });
  const record = { id: "unit", tab: "ob", display_text: "Станок", source_sheet: "", fields: { Тип: "Оборудование", "Инв. номер": "ОБ.019", Наменование: "Станок" } } as TechOperationRecord;
  render(<EquipmentCards records={[record]} operations={[]} canEdit onEdit={vi.fn()} onCreate={vi.fn()}
    onChanged={vi.fn()} onNotice={vi.fn()} onError={vi.fn()} />);
  fireEvent.click(await screen.findByRole("button", { name: /^Требуют разбора · 0\s+моделей · 1\s+ячейка$/ }));
  expect(screen.getByRole("heading", { name: /Ячейки операций без модели/ })).toBeInTheDocument();
});

/* REF-W04 (27.12.2026): the «Обслуживает» pick is the one input of the card that is not written at once. */
function supporting(units = 1) {
  vi.spyOn(referencesApi, "crimpCodes").mockResolvedValue({ owners: {}, missing: [] });
  vi.spyOn(referencesApi, "equipmentModels").mockResolvedValue({ models: [] });
  vi.spyOn(referencesApi, "equipmentLinksReport").mockRejectedValue(new Error("unavailable"));
  const unit = (id: string, inventory: string, name: string, role: string) => ({ id, tab: role === "supporting" ? "ob_support" : "ob", display_text: name,
    source_sheet: "", equipment_model_id: `m-${id}`, equipment_role: role, serves_unit_ids: [], fields: { Тип: "Оборудование", "Инв. номер": inventory, Наменование: name } });
  const air = unit("air", "ОБ.200", "Компрессор", "supporting");
  // a second unit of the same model
  const twin = { ...unit("air2", "ОБ.201", "Компрессор", "supporting"), equipment_model_id: air.equipment_model_id };
  const records = [unit("press", "ОБ.010", "Пресс", "operational"), air, ...(units > 1 ? [twin] : [])] as unknown as TechOperationRecord[];
  const edit = vi.fn();
  const changed = vi.fn();
  const failed = vi.fn();
  render(<EquipmentCards records={records.slice(1)} familyRecords={records} operations={[]} tab="ob_support" canEdit focusId="air" onEdit={edit} onCreate={vi.fn()}
    onChanged={changed} onNotice={vi.fn()} onError={failed} />);
  return { edit, changed, failed };
}
const cardWindow = () => screen.queryByRole("dialog", { name: "Карточка оборудования" });
const question = () => screen.queryByRole("dialog", { name: "Несохранённые правки" });
const pickMachine = () => {
  fireEvent.click(screen.getByRole("button", { name: "Выбрать машины" }));
  fireEvent.click(screen.getByRole("checkbox", { name: /Пресс/ }));
};
const stay = () => fireEvent.click(screen.getByRole("button", { name: "Вернуться к правкам" }));

it.each([
  ["Esc", () => fireEvent.keyDown(cardWindow()!, { key: "Escape" })],
  ["×", () => fireEvent.click(screen.getByRole("button", { name: "Закрыть карточку" }))],
  ["a click outside", () => fireEvent.mouseDown(cardWindow()!.parentElement!)],
] as const)("leaving the card by %s with machines picked asks; staying keeps the pick", async (_name, leave) => {
  supporting();
  pickMachine();
  leave();
  expect(question()).toBeInTheDocument();
  stay();
  expect(screen.getByRole("checkbox", { name: /Пресс/ })).toBeChecked();
  leave();
  fireEvent.click(screen.getByRole("button", { name: "Уйти без сохранения" }));
  expect(cardWindow()).toBeNull();
  await waitFor(() => expect(referencesApi.crimpCodes).toHaveBeenCalled());
});

it("«Править запись» asks too: the editor would drop the pick", async () => {
  const { edit } = supporting();
  pickMachine();
  fireEvent.click(screen.getByRole("button", { name: "Править запись" }));
  expect(edit).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Уйти без сохранения" }));
  expect(edit).toHaveBeenCalled();
});

it.each([
  ["nothing picked", () => fireEvent.click(screen.getByRole("button", { name: "Выбрать машины" }))],
  ["picked and unpicked", () => { pickMachine(); fireEvent.click(screen.getByRole("checkbox", { name: /Пресс/ })); }],
  ["picked and «Отмена»", () => { pickMachine(); fireEvent.click(screen.getByRole("button", { name: "Отмена" })); }],
] as const)("%s: the card closes at once", (_name, act) => {
  supporting();
  act();
  fireEvent.click(screen.getByRole("button", { name: "Закрыть карточку" }));
  expect(question()).toBeNull();
  expect(cardWindow()).toBeNull();
});

it("a refused «Обслуживает» keeps the list, the ticks and says why; the next save writes and closes", async () => {
  const write = vi.spyOn(referencesApi, "setEquipmentServes").mockRejectedValueOnce(new Error("Запись занята — повторите")).mockResolvedValue({} as never);
  const { changed, failed } = supporting();
  pickMachine();
  fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Не сохранено: Запись занята — повторите");
  expect(screen.getByRole("checkbox", { name: /Пресс/ })).toBeChecked();
  expect(failed).toHaveBeenCalledWith("Запись занята — повторите");
  expect(changed).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
  await waitFor(() => expect(screen.queryByRole("checkbox", { name: /Пресс/ })).toBeNull());
  expect(screen.queryByRole("alert")).toBeNull();
  expect(write).toHaveBeenLastCalledWith("air", ["press"]);
  expect(changed).toHaveBeenCalledTimes(1);
});

it("«Выбрать машины» at another unit of the model asks before the ticks are dropped", async () => {
  supporting(2);
  const picker = () => screen.getAllByRole("button", { name: "Выбрать машины" });
  fireEvent.click(picker()[0]);
  fireEvent.click(screen.getByRole("checkbox", { name: /Пресс/ }));
  fireEvent.click(picker()[0]); // the only one left: the other unit's
  expect(question()).toBeInTheDocument();
  stay();
  expect(screen.getByRole("checkbox", { name: /Пресс/ })).toBeChecked();
  fireEvent.click(picker()[0]);
  fireEvent.click(screen.getByRole("button", { name: "Уйти без сохранения" }));
  expect(screen.getByRole("checkbox", { name: /Пресс/ })).not.toBeChecked(); // the other unit's list, from what it has
  expect(screen.getAllByRole("checkbox", { name: /Пресс/ })).toHaveLength(1);
  await waitFor(() => expect(referencesApi.crimpCodes).toHaveBeenCalled());
});
