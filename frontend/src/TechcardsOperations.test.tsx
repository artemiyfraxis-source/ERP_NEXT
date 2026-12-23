import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { OperationCardDetail, Principal, TechOperationRecord } from "./api";
import { OperationCard, paramErrors } from "./OperationCard";
import { OperationUsageBlock } from "./OperationUsage";
import { sortOperationEntries, TechcardsPage } from "./TechcardsPage";

/* Обход 21.12 (полоса L08): таблица операций и карточка операции — время, ошибки загрузки, порядок, чистая карточка. */

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); window.history.replaceState({}, "", "/"); });

const technologist: Principal = {
  user: { id: "30000000-0000-0000-0000-000000000009", email: "tech@example.test", name: "Технолог", department: "Производство" },
  roles: ["tech_lead"], access_level: "tech_lead",
  permissions: { techcards: "edit", erptctpl: "edit", tcgen: "edit", erpref: "edit" },
};

// Лужение: циклограмма взять 2 + ручные 1 + снять 2 = 5,00 с.
const tinFields = {
  opNumber: "SDR_tin", opName: "Лужение", tOp: "5,00", "Номер": "SDR_tin", "Название": "Лужение", "Машина": "CT-53D/Ванна паяльная",
  "Тип операции": "Статичный", "Время Операции": "5,00", "Время подготовки, сек": "120", "Время машины, сек/оп; сек/м": "1,00",
  "Время ручных работ для взятия полуфабриката": "2", "Время ручных работ": "1", "Время ручных работ для снятия полуфабриката": "2",
  "Скорость работы инструмента": "1", "Кол-во операций инструмента": "1",
};
const tinRow = { id: "o1", tab: "op", display_text: "Лужение", source_sheet: "БД.ОП", fields: tinFields } as TechOperationRecord;
const tinTemplate = {
  id: "sdr-tin", code: "SDR_tin", title: "SDR_tin | Лужение", name: "Лужение", category: "Лужение", steps: 1, controls: 0, tooling: 0,
  norms: { operation_seconds: "5,00", setup_seconds: "120" }, norms_known: true, changed_at: null, changed_by: "", version: "v1",
  document: { safety: "", defects: "", revision: "", steps: [{ number: "1", kind: "Операция", text: "Облудить жилу", tolerance: "-" }], tooling: [] },
  raw_rows: [],
} as unknown as OperationCardDetail & { version: string };
const props = { onBack: () => undefined, onSaveTemplate: async () => undefined, onOpSaved: () => undefined };

const library = [
  { id: "sdr-tin", code: "SDR_tin", title: "SDR_tin | Лужение", name: "Лужение", category: "Лужение", steps: 1, controls: 0, tooling: 0,
    first_step: "", step_text: "", norms: { operation_seconds: "5,00", setup_seconds: "120" }, norms_known: true, changed_at: null, changed_by: "" },
  { id: "cut", code: "CUT_WIRE_auto", title: "CUT_WIRE_auto | Резка", name: "Резка", category: "Резка линейных материалов", steps: 2, controls: 1, tooling: 1,
    first_step: "", step_text: "", norms: { operation_seconds: "3,50", setup_seconds: "180" }, norms_known: true, changed_at: null, changed_by: "" },
  { id: "fakra", code: "INS_FAKRA_PREP", title: "INS_FAKRA_PREP | Подготовка FAKRA", name: "Подготовка FAKRA", category: "Монтаж", steps: 3, controls: 1, tooling: 2,
    first_step: "", step_text: "", norms: { operation_seconds: "", setup_seconds: "" }, norms_known: true, changed_at: null, changed_by: "" },
];
const opRows = [
  tinRow,
  { id: "o2", tab: "op", display_text: "Резка", source_sheet: "БД.ОП", fields: { opNumber: "CUT_WIRE_auto", opName: "Резка", tOp: "3,50", "Номер": "CUT_WIRE_auto", "Название": "Резка", "Время Операции": "3,50" } },
  { id: "o3", tab: "op", display_text: "Подготовка FAKRA", source_sheet: "БД.ОП", fields: { opNumber: "INS_FAKRA_PREP", opName: "Подготовка FAKRA", tOp: "", "Номер": "INS_FAKRA_PREP", "Название": "Подготовка FAKRA", "Время Операции": "" } },
  { id: "o4", tab: "op", display_text: "Закупка", source_sheet: "БД.ОП", fields: { opNumber: "BUY", opName: "Закупка", tOp: "", "Номер": "BUY", "Название": "Закупка", "Время Операции": "" } },
];

const rowCodes = () => within(screen.getByRole("table")).getAllByRole("row").slice(1).map((row) => row.querySelector(".tr-code")?.textContent ?? "");

function mockLibrary(overrides: { templates?: () => Response; ops?: () => Response; detail?: Record<string, unknown> } = {}) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/techcards/templates") return overrides.templates?.() ?? json({ metadata: null, items: library });
    if (path.startsWith("/api/references/tech-operations?tab=op")) return overrides.ops?.() ?? json({ metadata: null, records: opRows });
    if (path.startsWith("/api/references/tech-operations?tab=ob")) return json({ metadata: null, records: [] });
    if (path === "/api/techcards/templates/sdr-tin") return json({ ...tinTemplate, ...(overrides.detail ?? {}) });
    if (path.endsWith("/usage")) return json({ template: { id: "sdr-tin", code: "SDR_tin", title: "Лужение" }, cards: [], issued_follow: 0, issued_edited: 0, drafts_follow: 0 });
    if (path === "/api/techcards/template-sheets") return json({ list: [], drafts: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
}

it("TCT-14: the default order goes by category as in the chips, then by name", () => {
  const sorted = sortOperationEntries([
    { code: "INS_B", name: "Монтаж Б", template: { category: "Монтаж" } },
    { code: "CUT_X", name: "Резка", template: { category: "Резка линейных материалов" } },
    { code: "INS_A", name: "Монтаж А", template: { category: "Монтаж" } },
    { code: "ZZZ", name: "Своё" },
  ]);
  expect(sorted.map((entry) => entry.code)).toEqual(["CUT_X", "INS_A", "INS_B", "ZZZ"]);
});

it("TCT-07: an empty time is red «нет норм» also for a БД.ОП row, and the chip «Нет норм» finds them", async () => {
  mockLibrary();
  render(<TechcardsPage principal={technologist} view="templates" />);
  await screen.findByText("INS_FAKRA_PREP");
  const fakra = screen.getByText("INS_FAKRA_PREP").closest("tr") as HTMLElement;
  expect(within(fakra).getByText("нет норм")).toHaveClass("danger-text");
  expect(within(screen.getByText("BUY").closest("tr") as HTMLElement).getByText("нет норм")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: /^Нет норм/ }));
  await waitFor(() => expect(rowCodes().sort()).toEqual(["BUY", "INS_FAKRA_PREP"]));
});

it("TCT-05: a failed list shows the error with «Повторить» and no table built from half the data", async () => {
  let failTemplates = true;
  mockLibrary({ templates: () => (failTemplates ? json({ detail: "Сервер недоступен" }, 500) : json({ metadata: null, items: library })) });
  const counts: number[] = [];
  render(<TechcardsPage principal={technologist} view="templates" embedded onCount={(count) => counts.push(count)} />);
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Сервер недоступен");
  expect(await screen.findByText("Список операций не загрузился — нажмите «Повторить».")).toBeInTheDocument();
  expect(screen.queryByText("нет шаблона")).toBeNull();
  expect(counts).toEqual([]);
  failTemplates = false;
  fireEvent.click(within(alert).getByRole("button", { name: "Повторить" }));
  expect(await screen.findByText("SDR_tin")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).toBeNull();
  await waitFor(() => expect(counts.at(-1)).toBe(4));
});

it("TCT-05: failed БД.ОП rows — the same error state, not rows with empty machine and time", async () => {
  let failOps = true;
  mockLibrary({ ops: () => (failOps ? json({ detail: "Нет связи с базой" }, 500) : json({ metadata: null, records: opRows })) });
  render(<TechcardsPage principal={technologist} view="templates" />);
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Нет связи с базой");
  expect(screen.queryByText("SDR_tin")).toBeNull();
  failOps = false;
  fireEvent.click(within(alert).getByRole("button", { name: "Повторить" }));
  expect(await screen.findByText("BUY")).toBeInTheDocument();
});

it("TCT-01: an untouched card closes without asking; a changed one asks", async () => {
  mockLibrary();
  render(<TechcardsPage principal={technologist} view="templates" />);
  fireEvent.click(await screen.findByText("SDR_tin"));
  const window1 = await screen.findByRole("dialog", { name: "Операция SDR_tin" });
  expect(await within(window1).findByRole("button", { name: "Сохранить шаблон" })).toBeInTheDocument(); // the technologist opens it in edit
  fireEvent.click(within(window1).getByRole("button", { name: "Закрыть" }));
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Операция SDR_tin" })).toBeNull());
  expect(screen.queryByRole("dialog", { name: "Несохранённые правки" })).toBeNull();

  fireEvent.click(screen.getByText("SDR_tin"));
  const window2 = await screen.findByRole("dialog", { name: "Операция SDR_tin" });
  fireEvent.change(await within(window2).findByLabelText("Шаг 1"), { target: { value: "Облудить жилу на 2/3" } });
  fireEvent.click(within(window2).getByRole("button", { name: "Закрыть" }));
  expect(await screen.findByRole("dialog", { name: "Несохранённые правки" })).toBeInTheDocument();
});

it("TCT-04: an archived operation opens in view with the archive note, not straight in edit", async () => {
  const archived = library.map((item) => (item.id === "sdr-tin" ? { ...item, archived: true, archive_reason: "Заменена", archive_by: "Технолог", archive_at: "2026-12-18T10:00:00+01:00" } : item));
  mockLibrary({ templates: () => json({ metadata: null, items: archived }), detail: { archived: true, archive_reason: "Заменена", archive_by: "Технолог", archive_at: "2026-12-18T10:00:00+01:00" } });
  render(<TechcardsPage principal={technologist} view="templates" />);
  fireEvent.click(await screen.findByText("SDR_tin"));
  const card = await screen.findByRole("dialog", { name: "Операция SDR_tin" });
  expect(await within(card).findByText("Операция в архиве")).toBeInTheDocument();
  expect(within(card).getByRole("button", { name: "Править" })).toBeInTheDocument();
  expect(within(card).queryByRole("button", { name: "Сохранить шаблон" })).toBeNull();
});

it("TCT-10: «Шаблоны-листы» is kept in the address", async () => {
  mockLibrary();
  render(<TechcardsPage principal={technologist} view="templates" />);
  await screen.findByText("SDR_tin");
  fireEvent.click(screen.getByRole("button", { name: "Шаблоны-листы" }));
  expect(new URLSearchParams(window.location.search).get("sheets")).toBe("1");
});

it("TCT-02: read-only times follow what is typed; the head shows the БД.ОП time, not a stale template norm", () => {
  const { rerender, container } = render(<OperationCard {...props} canEditTemplate={false} canEditOp code="SDR_tin" name="Лужение" template={tinTemplate} op={tinRow} />);
  const head = () => container.querySelector(".tr-head") as HTMLElement;
  expect(head()).toHaveTextContent("5,00 с на операцию");
  fireEvent.click(screen.getByRole("button", { name: "Править" }));
  fireEvent.change(screen.getByLabelText("Ручные работы: взять ПФ"), { target: { value: "10" } });
  const norms = screen.getByRole("group", { name: "Нормы времени" });
  expect(within(norms).getByText("13,00")).toBeInTheDocument();
  expect(head()).toHaveTextContent("13,00 с на операцию");
  // After the save the row is 13,00 while the template's norm is still 5,00: the head follows the row.
  rerender(<OperationCard {...props} canEditTemplate={false} canEditOp code="SDR_tin" name="Лужение" template={tinTemplate} op={{ ...tinRow, fields: { ...tinFields, tOp: "13,00", "Время Операции": "13,00", "Время ручных работ для взятия полуфабриката": "10" } }} />);
  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Выйти без сохранения" }));
  expect(head()).toHaveTextContent("13,00 с на операцию");
});

it("TCT-02: in the template edit the computed «Время операции» row shows the recalculated time", () => {
  render(<OperationCard {...props} canEditTemplate canEditOp code="SDR_tin" name="Лужение" template={tinTemplate} op={tinRow} initialEdit />);
  fireEvent.change(screen.getByLabelText("Ручные работы: взять ПФ"), { target: { value: "10" } });
  expect(within(screen.getByRole("group", { name: "Нормы времени" })).getByText("13,00")).toBeInTheDocument();
});

it("TCT-13/18/09: the head reads the name first and the code under it; no «Код» row, no service text, machine «Название (модель)»", () => {
  const { container } = render(<OperationCard {...props} canEditTemplate={false} canEditOp={false} code="SDR_tin" name="Лужение" op={tinRow} />);
  const head = container.querySelector(".tr-head") as HTMLElement;
  expect(within(head).getByRole("heading", { name: "Лужение" })).toBeInTheDocument();
  expect(within(head).getByText("SDR_tin")).toHaveClass("tr-code");
  expect(within(screen.getByRole("group", { name: "Идентификация" })).queryByText("Код")).toBeNull();
  expect(container).not.toHaveTextContent("ERP не использует");
  expect(container).not.toHaveTextContent("Время — большее из ручных работ");
  expect(screen.getByText("Ванна паяльная (CT-53D)")).toBeInTheDocument();
});

it("TCT-17: a refused save names the fields — aria-invalid and the reason under each field", async () => {
  const reason = "Время подготовки: укажите число не меньше нуля или оставьте пустым, а не «-5»; Ручные работы: укажите число не меньше нуля или оставьте пустым, а не «abc»";
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ detail: reason }, 422));
  render(<OperationCard {...props} canEditTemplate={false} canEditOp code="SDR_tin" name="Лужение" op={tinRow} />);
  fireEvent.click(screen.getByRole("button", { name: "Править" }));
  fireEvent.change(screen.getByLabelText("Время подготовки"), { target: { value: "-5" } });
  fireEvent.change(screen.getByLabelText("Ручные работы"), { target: { value: "abc" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
  await waitFor(() => expect(screen.getByLabelText("Время подготовки")).toHaveAttribute("aria-invalid", "true"));
  expect(screen.getByLabelText("Ручные работы")).toHaveAttribute("aria-invalid", "true");
  expect(screen.getByText("укажите число не меньше нуля или оставьте пустым, а не «abc»")).toBeInTheDocument();
  expect(screen.getByText("Не сохранено: исправьте отмеченные поля")).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Ручные работы"), { target: { value: "1" } });
  expect(screen.getByLabelText("Ручные работы")).not.toHaveAttribute("aria-invalid");
  expect(paramErrors("Время подготовки: плохо; Неизвестное: x", ["Время подготовки"])).toEqual({ "Время подготовки": "плохо" });
});

it("«Где используется»: «новая ревизия» shared by every row is said once above the table", () => {
  const card = (id: string) => ({ card_id: id, project: `61${id}К.1`, item_index: "КБ1", product_name: "Жгут", status: "Выдана", revision: 2, follows: true,
    operations: [{ position: 1, label: "Лужение", follows: true }] });
  render(<OperationUsageBlock state={{ loading: false, error: "", data: {
    template: { id: "t", code: "SDR_tin", title: "Лужение" }, cards: [card("1"), card("2")], issued_follow: 2, issued_edited: 0, drafts_follow: 0 } }} />);
  expect(screen.getByText("новая ревизия")).toBeInTheDocument();
  expect(screen.getAllByText("новая ревизия")).toHaveLength(1);
  expect(screen.queryByRole("columnheader", { name: "Правка шаблона" })).toBeNull();
});
