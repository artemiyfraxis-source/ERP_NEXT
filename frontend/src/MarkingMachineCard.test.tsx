import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiError, productionApi } from "./api";
import type { CuttingGroup } from "./cuttingGroups";
import { machinesApi, type MachineRow, type MachineTaskContext, type UnitSetup } from "./machinesApi";
import { MarkingMachineCard } from "./MarkingMachineCard";
import { analyseRow, seriesHint, splitPasted } from "./markingCardSeries";
import { markingApi, markingProblem, type MarkingBatch, type MarkingCatalog, type MarkingMachineState, type MarkingPreview, type MarkingSourceProgress } from "./markingApi";
import { markingOutsideApi } from "./markingOutsideApi";

const ROW: MachineRow = {
  key: "machine:unit", kind: "machine", equipment_id: "unit", inventory: "ОБ.101", name: "Полуавтомат флажковых этикеток", pc: "SK-JOKI",
  ip: "192.168.1.70", service: "Агент ERP · печать", version: "2.11.0", link: { code: "ok", text: "На связи", tone: "ok" },
  last_seen: "2026-11-20T14:05:00+01:00", device: "Godex EZ2350i", state: { text: "Принтер виден", tone: "ok" }, card: false,
  marking: true, others: "", article: "ZCUT-RT430", site: "ЦАР", operations: ["Маркировка"], family: "Маркировка", controlled: true,
  setup: { code: "simple", label: "простая" }, pending_setup: 0,
};
const geometry = { width_mm: 30, height_mm: 12, rotation: 0 as const, feed_direction: "height" as const, zones: [{ x: 1, y: 1, width: 28, height: 10 }],
  blank_zones: [], offset_x_mm: 0, offset_y_mm: 0, min_font_mm: 1.6, max_font_mm: 5, max_lines: 2, alignment: "center" as const };
const CATALOG: MarkingCatalog = {
  machines: [{ equipment_id: "unit", inventory_number: "ОБ.101", name: "ZCUT-RT430", binding: { version: 1, machine_id: "pc", printer: "Godex EZ2350i" },
    profiles: [{ id: "flag", equipment_id: "unit", name: "Флажок 30×12", version: 3, calibrated: true, geometry }] }],
  printers: [{ machine_id: "pc", pc: "SK-JOKI", name: "Godex EZ2350i", driver: "Godex", port: "USB001", kind: "gdi_png", present: true, online: true }],
};
const STATE: MarkingMachineState = {
  inventory: "ОБ.101", name: ROW.name, state: { text: "Готов", tone: "ok" }, counter: { value: 312 }, last_seen: "2026-11-20T14:05:00+01:00",
  marking: { printer: "Godex EZ2350i", present: true, queue: 0, last_job: null },
  connection: { pc: "SK-JOKI", ip: "192.168.1.70", agent: "Агент печати", version: "2.11.0", link: { code: "ok", text: "На связи", tone: "ok" },
    last_seen: "2026-11-20T14:05:00+01:00", extra: [["Принтер", "Godex EZ2350i"]], error: "" },
  journal: [],
};
const GROUP = { id: "g1", number: "гр.3", version: 4, recipe_version: 2, recipe_key: "k", kind: "labels", kind_name: "Печать этикеток", project: "708К.",
  site: "ЦАР", state: "open", membership_frozen: false, planned_start: "2026-11-21T08:00:00+01:00", planned_finish: null, norm_seconds: 600,
  rows: [{ id: "m1", task_id: "t1", operation_id: "o1", task_version: 2, task_number: "1", project: "708К.", item: "КБ1", name: "Жгут", position: 1,
    assembly_quantity: 40, blank_quantity: "40", operation_quantity: "40", cables_per_assembly: 1, cut_length_mm: null, labels: [], good: "0", defects: "0",
    membership_state: "active", state: "waiting", operator_ids: [], planned_start: null, planned_finish: null, norm_seconds: 600, boxes: [], etk_url: "" }],
} as unknown as CuttingGroup;
const label = (text: string, quantity = 1) => ({ key: text, task_id: "", text, material: "", quantity, serial: null, png_b64: "iVBORw0KGgo=", sha256: "x" });
const jobPreview = (hash: string, total: number, extra: Partial<MarkingPreview> = {}): MarkingPreview => ({ manifest_hash: hash.repeat(64).slice(0, 64),
  profile_id: "flag", profile_version: 3, binding_version: 1, source_snapshot: {}, labels: [label("КБ1-1"), label("КБ1-2")], total,
  width_mm: 30, height_mm: 12, orientation: "portrait", dpi: 203, etk_size: null, profile_matches: true, ...extra });

beforeEach(() => {
  vi.spyOn(markingApi, "machines").mockResolvedValue(structuredClone(CATALOG));
  vi.spyOn(markingApi, "machineState").mockResolvedValue(structuredClone(STATE));
  vi.spyOn(markingApi, "cuttingGroups").mockResolvedValue({ groups: [GROUP] });
  vi.spyOn(markingApi, "progress").mockResolvedValue({ printed: 0, remaining: 40, remaining_labels: 40 });
  vi.spyOn(markingApi, "preview").mockResolvedValue(jobPreview("p", 40));
  vi.spyOn(productionApi, "mine").mockResolvedValue({ tasks: [], cutting_groups: [] });
  vi.spyOn(machinesApi, "setup").mockResolvedValue({ unit_id: "unit", inventory: "ОБ.101", name: "", model: "", requires_setup: { code: "simple", label: "простая" },
    reason: "", parameters: [{ key: "size", label: "Размер этикетки", unit: "", source: "ЭТК", source_field: "", register: "" }], configuration: null,
    references: [], open_tasks: [], history: [], online: true } as UnitSetup);
  sessionStorage.clear();
});
afterEach(() => { vi.restoreAllMocks(); });

const incoming: MachineTaskContext = { taskId: "t1", operationId: "o1", loadRequested: true, action: {
  etk_position: 2, equipment_id: "unit", inventory_number: "ОБ.101", display_name: "Маркировка", model: null, card_kind: "marking",
  connectivity: { state: "ok", fresh: true, last_seen: null }, open_permitted: true, load_permitted: true, can_open: true, can_load: true, blocker: null,
  source: { kind: "marking", source: { group_id: "g1", version: 4 }, selected: ["t1:1:0"] } } };

it("incoming job selects its exact group/version and ETK label subset, printing stays explicit", async () => {
  const enqueue = vi.spyOn(markingApi, "enqueue").mockResolvedValue({ id: "b1", total: 40, jobs: [] } as unknown as MarkingBatch);
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} incoming={incoming} />);
  await waitFor(() => expect(screen.getByRole("radio", { name: "708К. · гр.3" })).toBeChecked());
  expect(screen.getByRole("tab", { name: /Из заданий/ })).toHaveAttribute("aria-selected", "true");
  await waitFor(() => expect(markingApi.preview).toHaveBeenCalledWith(expect.objectContaining({
    source: { group_id: "g1", version: 4 }, selected: ["t1:1:0"], remaining: true }), expect.anything()));
  expect(enqueue).not.toHaveBeenCalled();
  expect(screen.queryByRole("button", { name: "Выбрать надписи…" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("radio", { name: "708К. · гр.3" }));
  expect(enqueue).not.toHaveBeenCalled();
  await waitFor(() => expect(screen.getByRole("button", { name: "Печатать 40 этикеток" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Печатать 40 этикеток" }));
  await waitFor(() => expect(enqueue).toHaveBeenCalledTimes(1));
  expect(enqueue).toHaveBeenCalledWith(expect.objectContaining({ selected: ["t1:1:0"], source: { group_id: "g1", version: 4 }, manifest_hash: jobPreview("p", 40).manifest_hash }));
});

it("stale incoming marking source never falls back to an available group", async () => {
  const enqueue = vi.spyOn(markingApi, "enqueue");
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} incoming={{ ...incoming,
    action: { ...incoming.action, source: { kind: "marking", source: { group_id: "g1", version: 3 }, selected: [] } } }} />);
  expect(await screen.findByText(/Задание маркировки из инструкции изменилось/)).toBeVisible();
  expect(screen.getByRole("radio", { name: "708К. · гр.3" })).not.toBeChecked();
  expect(screen.getByRole("radio", { name: "708К. · гр.3" })).toBeDisabled();
  expect(markingApi.preview).not.toHaveBeenCalled();
  expect(enqueue).not.toHaveBeenCalled();
});

it("Back during trial-label validation never queues a print after the card is closed", async () => {
  const enqueue = vi.spyOn(markingApi, "enqueue");
  const view = render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} incoming={incoming} />);
  const trial = await screen.findByRole("button", { name: "Пробная · 1" });
  await waitFor(() => expect(trial).toBeEnabled());
  let finish!: (result: MarkingPreview) => void;
  vi.mocked(markingApi.preview).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  fireEvent.click(trial);
  view.unmount();
  await act(async () => { finish(jobPreview("t", 1)); });
  expect(enqueue).not.toHaveBeenCalled();
});

it("expands the last number of a text to «по №», keeping leading zeros, each × copies", () => {
  const plain = analyseRow({ text: "Жгут FRX.663К.2.КБ4.1", last: "4", copies: "1" });
  expect(plain.texts).toEqual(["Жгут FRX.663К.2.КБ4.1", "Жгут FRX.663К.2.КБ4.2", "Жгут FRX.663К.2.КБ4.3", "Жгут FRX.663К.2.КБ4.4"]);
  expect(seriesHint(plain)).toBe("КБ4.1, КБ4.2 … КБ4.4 — номер меняется сам");
  const zeros = analyseRow({ text: "Разъём X01", last: "12", copies: "2" });
  expect(zeros.texts[0]).toBe("Разъём X01");
  expect(zeros.texts[11]).toBe("Разъём X12");
  expect(zeros.count).toBe(24);
  expect(analyseRow({ text: "A99", last: "101", copies: "1" }).texts).toEqual(["A99", "A100", "A101"]);
  expect(analyseRow({ text: "К3 мм", last: "5", copies: "1" }).texts).toEqual(["К3 мм", "К4 мм", "К5 мм"]);
  expect(analyseRow({ text: "ПИТАНИЕ +24В", last: "", copies: "4" })).toMatchObject({ texts: ["ПИТАНИЕ +24В"], count: 4, error: "", range: null });
  expect(analyseRow({ text: "   ", last: "5", copies: "1" }).count).toBe(0);
});

it("refuses «по №» smaller than the first number, a text without a number and wrong copies, with a row message", () => {
  expect(analyseRow({ text: "A5", last: "3", copies: "1" }).error).toBe("«по №» меньше первого номера (5)");
  expect(analyseRow({ text: "ПИТАНИЕ", last: "3", copies: "1" }).error).toBe("В надписи нет числа — «по №» не нужен");
  expect(analyseRow({ text: "A1", last: "x", copies: "1" }).error).toBe("«по №» — целое число");
  expect(analyseRow({ text: "A1", last: "", copies: "0" }).error).toMatch(/не меньше 1/);
  expect(analyseRow({ text: "A1", last: "", copies: "501" }).error).toMatch(/не больше 500/);
  expect(analyseRow({ text: "A1", last: "", copies: "" }).error).toMatch(/Копий/);
  // A long series is not expanded: the card checks the total.
  expect(analyseRow({ text: "A1", last: "600", copies: "1" })).toMatchObject({ texts: [], count: 600, error: "" });
});

it("splits pasted lines: tab-separated copies from Excel, «× N» suffix, blank lines dropped", () => {
  expect(splitPasted("A\t2\r\n\r\nB × 3\nC")).toEqual([{ text: "A", copies: "2" }, { text: "B", copies: "3" }, { text: "C", copies: "1" }]);
});

it("opens on the jobs with what is left, prints the chosen group in the print window of this printer", async () => {
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} />);
  expect(await screen.findByText("Готов")).toBeVisible();
  expect(screen.getByText(/сегодня 312 этикеток/)).toBeVisible();
  expect(screen.queryByRole("button", { name: "Журнал" })).not.toBeInTheDocument();
  const tabs = screen.getByRole("tablist", { name: "Что печатаем" });
  await waitFor(() => expect(within(tabs).getByRole("tab", { name: /Из заданий\s*1/ })).toHaveAttribute("aria-selected", "true"));
  const button = screen.getByRole("button", { name: "Печатать…" });
  expect(button).toBeDisabled();
  fireEvent.click(await screen.findByRole("radio", { name: "708К. · гр.3" }));
  await waitFor(() => expect(screen.getByRole("button", { name: "Печатать 40 этикеток" })).toBeEnabled());
  expect(markingApi.progress).toHaveBeenCalledWith({ group_id: "g1" }, expect.anything());
  // The pult is on the card: preview of the remaining labels, no second window.
  expect(markingApi.preview).toHaveBeenCalledWith({ profile_id: "flag", profile_version: 3, source: { group_id: "g1", version: 4 }, selected: [], remaining: true }, expect.anything());
  expect(await screen.findByAltText("Этикетка: КБ1-1")).toBeVisible();
  expect(screen.getByRole("list", { name: "Следующие этикетки" })).toHaveTextContent("КБ1-2");
  expect(screen.queryByRole("dialog", { name: "Печать надписей" })).not.toBeInTheDocument();
});

it("keeps «Наладка» one window behind its button: never opens by itself; a pending ETK setup shows inside it", async () => {
  render(<MarkingMachineCard row={{ ...ROW, pending_setup: 2 }} canWrite close={() => undefined} />);
  await screen.findByText("Готов");
  expect(screen.queryByRole("dialog", { name: /^Наладка/ })).not.toBeInTheDocument();
  expect(screen.queryByLabelText("Причина")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Наладка · ждёт" }));
  const setup = await screen.findByRole("dialog", { name: /^Наладка/ });
  expect(await within(setup).findByRole("region", { name: "Запрос на наладку из ЭТК" })).toBeVisible();
  expect(within(setup).queryByRole("button", { name: "Профили и принтер" })).not.toBeInTheDocument();
  fireEvent.click(within(setup).getAllByRole("button", { name: "Закрыть" })[0]);
  expect(screen.queryByRole("dialog", { name: /^Наладка/ })).not.toBeInTheDocument();
});

it("prints own text: series expanded to plain lines, count on the button, big preview with pager, trial of one label", async () => {
  const preview: MarkingPreview = { manifest_hash: "h".repeat(64), profile_id: "flag", profile_version: 3, binding_version: 1, source_snapshot: {},
    labels: [label("ПИТАНИЕ +24В", 4), label("X1-1"), label("X1-2")], total: 6, width_mm: 30, height_mm: 12, orientation: "portrait", dpi: 203 };
  const batch: MarkingBatch = { id: "b1", status: "pending", status_label: "В очереди", total: 6, reprint_of: null, jobs: [] };
  vi.spyOn(markingApi, "manualPreview").mockResolvedValue(preview);
  vi.spyOn(markingApi, "manualEnqueue").mockResolvedValue(batch);
  vi.spyOn(markingApi, "batch").mockResolvedValue(batch);
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} />);
  await screen.findByText("Готов");
  fireEvent.click(screen.getByRole("tab", { name: "Свой текст" }));
  fireEvent.change(screen.getByLabelText("Надпись 1"), { target: { value: "ПИТАНИЕ +24В" } });
  fireEvent.change(screen.getByLabelText("Копий в строке 1"), { target: { value: "4" } });
  fireEvent.click(screen.getByRole("button", { name: "Добавить строку" }));
  fireEvent.change(screen.getByLabelText("Надпись 2"), { target: { value: "X1-1" } });
  fireEvent.change(screen.getByLabelText("по № в строке 2"), { target: { value: "2" } });
  expect(screen.getByText("X1-1, X1-2 — номер меняется сам")).toBeVisible();
  expect(screen.getByLabelText("Итого в строке 2")).toHaveTextContent("2");
  fireEvent.click(screen.getByRole("button", { name: "По № провода" }));
  expect(screen.getByRole("button", { name: "По № провода" })).toHaveAttribute("aria-pressed", "true");
  expect(await screen.findByAltText("Этикетка: ПИТАНИЕ +24В")).toBeVisible();
  expect(screen.getByText("6 этикеток")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Следующая этикетка" }));
  expect(screen.getByRole("list", { name: "Следующие этикетки" })).toHaveTextContent("X1-2");
  const print = await screen.findByRole("button", { name: "Печатать 6 этикеток" });
  await waitFor(() => expect(print).toBeEnabled());
  fireEvent.click(print);
  await waitFor(() => expect(markingApi.manualEnqueue).toHaveBeenCalledTimes(1));
  const sent = vi.mocked(markingApi.manualEnqueue).mock.calls[0][0];
  expect(sent).toMatchObject({ profile_id: "flag", profile_version: 3, order: "number", numbering: null, manifest_hash: "h".repeat(64),
    lines: [{ text: "ПИТАНИЕ +24В", quantity: 4 }, { text: "X1-1", quantity: 1 }, { text: "X1-2", quantity: 1 }] });
  expect(JSON.stringify(sent)).not.toContain("{№");
  expect(await screen.findByText(/Поставлено в очередь \d\d:\d\d · 6 этикеток/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Пробная · 1" }));
  await waitFor(() => expect(markingApi.manualEnqueue).toHaveBeenCalledTimes(2));
  expect(vi.mocked(markingApi.manualEnqueue).mock.calls[1][0]).toMatchObject({ trial: true });
});

it("keeps leading zeros of a series in the request and pastes several lines into rows; Enter in the last row adds a row", async () => {
  const spy = vi.spyOn(markingApi, "manualPreview").mockResolvedValue(shownPreview("z", 24));
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} />);
  await screen.findByText("Готов");
  fireEvent.click(screen.getByRole("tab", { name: "Свой текст" }));
  fireEvent.change(screen.getByLabelText("Надпись 1"), { target: { value: "Разъём X01" } });
  fireEvent.change(screen.getByLabelText("по № в строке 1"), { target: { value: "12" } });
  fireEvent.change(screen.getByLabelText("Копий в строке 1"), { target: { value: "2" } });
  expect(screen.getByLabelText("Итого в строке 1")).toHaveTextContent("24");
  expect(screen.getByText("X01, X02 … X12 — номер меняется сам")).toBeVisible();
  await waitFor(() => expect(spy).toHaveBeenCalledTimes(1));
  const request = spy.mock.calls[0][0];
  expect(request.lines).toHaveLength(12);
  expect(request.lines[0]).toEqual({ text: "Разъём X01", quantity: 2 });
  expect(request.lines[11]).toEqual({ text: "Разъём X12", quantity: 2 });
  fireEvent.keyDown(screen.getByLabelText("Надпись 1"), { key: "Enter" });
  expect(screen.getByLabelText("Надпись 2")).toHaveValue("");
  fireEvent.paste(screen.getByLabelText("Надпись 2"), { clipboardData: { getData: () => "ПИТАНИЕ\t3\nGND × 2\nPE" } });
  expect(screen.getByLabelText("Надпись 2")).toHaveValue("ПИТАНИЕ");
  expect(screen.getByLabelText("Копий в строке 2")).toHaveValue(3);
  expect(screen.getByLabelText("Надпись 3")).toHaveValue("GND");
  expect(screen.getByLabelText("Копий в строке 3")).toHaveValue(2);
  expect(screen.getByLabelText("Надпись 4")).toHaveValue("PE");
  expect(screen.queryByRole("button", { name: "Вставить список" })).not.toBeInTheDocument();
});

it("shows an inline row error for «по №» below the first number and blocks printing", async () => {
  const spy = vi.spyOn(markingApi, "manualPreview").mockResolvedValue(shownPreview("e"));
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} />);
  await screen.findByText("Готов");
  fireEvent.click(screen.getByRole("tab", { name: "Свой текст" }));
  fireEvent.change(screen.getByLabelText("Надпись 1"), { target: { value: "КБ5" } });
  fireEvent.change(screen.getByLabelText("по № в строке 1"), { target: { value: "3" } });
  expect(screen.getByRole("alert")).toHaveTextContent("«по №» меньше первого номера (5)");
  expect(screen.getByRole("button", { name: /^Печатать/ })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Пробная · 1" })).toBeDisabled();
  await new Promise((resolve) => setTimeout(resolve, 600));
  expect(spy).not.toHaveBeenCalled();
});

it("says why it cannot print when the printer is offline", async () => {
  vi.spyOn(markingApi, "machines").mockResolvedValue({ ...structuredClone(CATALOG), printers: [{ ...CATALOG.printers[0], online: false }] });
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} />);
  fireEvent.click(await screen.findByRole("tab", { name: "Свой текст" }));
  expect(await screen.findByText(/Принтер не на связи — проверьте питание, кабель и агент/)).toBeVisible();
  expect(screen.getByRole("button", { name: /^Печатать/ })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Пробная · 1" })).toBeDisabled();
});

const shownPreview = (hash: string, total = 1): MarkingPreview => ({ manifest_hash: hash.repeat(64).slice(0, 64), profile_id: "flag", profile_version: 3,
  binding_version: 1, source_snapshot: {}, labels: [label("A", total)], total, width_mm: 30, height_mm: 12, orientation: "portrait", dpi: 203 });

it("aborts the stale preview when the text changes, and prints with the hash of the preview on screen", async () => {
  const signals: AbortSignal[] = [];
  const spy = vi.spyOn(markingApi, "manualPreview").mockImplementation((body, signal) => {
    if (signal) signals.push(signal);
    return Promise.resolve(shownPreview(body.lines[0].text === "A" ? "a" : "b"));
  });
  const batch: MarkingBatch = { id: "b1", status: "pending", status_label: "В очереди", total: 1, reprint_of: null, jobs: [] };
  vi.spyOn(markingApi, "manualEnqueue").mockResolvedValue(batch);
  vi.spyOn(markingApi, "batch").mockResolvedValue(batch);
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} />);
  await screen.findByText("Готов");
  fireEvent.click(screen.getByRole("tab", { name: "Свой текст" }));
  const field = screen.getByRole("textbox", { name: "Надпись 1" });
  fireEvent.change(field, { target: { value: "A" } });
  await waitFor(() => expect(spy).toHaveBeenCalledTimes(1));
  fireEvent.change(field, { target: { value: "B" } });
  expect(signals[0].aborted).toBe(true);
  await waitFor(() => expect(spy).toHaveBeenCalledTimes(2));
  const print = await screen.findByRole("button", { name: "Печатать 1 этикетку" });
  fireEvent.click(print);
  await waitFor(() => expect(markingApi.manualEnqueue).toHaveBeenCalledTimes(1));
  expect(vi.mocked(markingApi.manualEnqueue).mock.calls[0][0].manifest_hash).toBe("b".repeat(64));
  // No fresh preview for the print itself: the two calls above were the debounced ones.
  expect(spy).toHaveBeenCalledTimes(2);
});

it("disables printing until the current preview is ready", async () => {
  let release: (value: MarkingPreview) => void = () => undefined;
  const spy = vi.spyOn(markingApi, "manualPreview").mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }))
    .mockResolvedValue(shownPreview("c"));
  vi.spyOn(markingApi, "manualEnqueue").mockResolvedValue({ id: "b1", status: "pending", status_label: "", total: 1, reprint_of: null, jobs: [] });
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} />);
  await screen.findByText("Готов");
  fireEvent.click(screen.getByRole("tab", { name: "Свой текст" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Надпись 1" }), { target: { value: "A" } });
  await waitFor(() => expect(spy).toHaveBeenCalledTimes(1));
  expect(screen.getByRole("button", { name: /^Печатать/ })).toBeDisabled();
  expect(markingApi.manualEnqueue).not.toHaveBeenCalled();
  expect(screen.getByText("Обновляем предпросмотр…", { selector: ".marking-bar-notes span" })).toBeVisible();
  await act(async () => { release(shownPreview("a")); });
  await waitFor(() => expect(screen.getByRole("button", { name: "Печатать 1 этикетку" })).toBeEnabled());
});

it("turns a Pydantic 422 into readable Russian", () => {
  const cap = new ApiError("HTTP 422", 422, [{ loc: ["body", "lines", 0, "quantity"], type: "less_than_equal", msg: "x", ctx: { le: 500 } }]);
  expect(markingProblem(cap, "?")).toBe("Копий: не больше 500");
  const order = new ApiError("HTTP 422", 422, [{ loc: ["body", "numbering"], type: "value_error", msg: "Value error, Номера: «с» не больше «по»" }]);
  expect(markingProblem(order, "?")).toBe("Номера: «с» не больше «по»");
  expect(markingProblem(new ApiError("За один раз — не более 500 этикеток", 422, "За один раз — не более 500 этикеток"), "?")).toBe("За один раз — не более 500 этикеток");
});

it.each(["", "0", "1.5", "501"])("rejects invalid per-row copies %j before preview or printing", async (copies) => {
  const spy = vi.spyOn(markingApi, "manualPreview").mockResolvedValue(shownPreview("v"));
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} />);
  await screen.findByText("Готов");
  fireEvent.click(screen.getByRole("tab", { name: "Свой текст" }));
  fireEvent.change(screen.getByLabelText("Надпись 1"), { target: { value: "X1" } });
  fireEvent.change(screen.getByLabelText("Копий в строке 1"), { target: { value: copies } });
  expect(screen.getByRole("alert")).toHaveTextContent(/Копий/);
  expect(screen.getByRole("button", { name: /^Печатать/ })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Пробная · 1" })).toBeDisabled();
  await new Promise((resolve) => setTimeout(resolve, 600));
  expect(spy).not.toHaveBeenCalled();
});

it("blocks an oversized series without NaN totals, and shows the total error once", async () => {
  const spy = vi.spyOn(markingApi, "manualPreview").mockResolvedValue(shownPreview("r"));
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} />);
  await screen.findByText("Готов");
  fireEvent.click(screen.getByRole("tab", { name: "Свой текст" }));
  fireEvent.change(screen.getByLabelText("Надпись 1"), { target: { value: "X1" } });
  fireEvent.change(screen.getByLabelText("по № в строке 1"), { target: { value: "501" } });
  expect(screen.getByRole("alert")).toHaveTextContent("За один раз — не более 500 этикеток");
  fireEvent.change(screen.getByLabelText("по № в строке 1"), { target: { value: "500" } });
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Копий в строке 1"), { target: { value: "2" } });
  expect(screen.getByRole("alert")).toHaveTextContent("За один раз — не более 500 этикеток");
  expect(screen.getByRole("button", { name: /^Печатать/ })).toBeDisabled();
  expect(document.body).not.toHaveTextContent("NaN");
  await new Promise((resolve) => setTimeout(resolve, 600));
  expect(spy).not.toHaveBeenCalled();
});

it("shows calibration state in the picker and blocks an uncalibrated profile", async () => {
  const catalog = structuredClone(CATALOG);
  catalog.machines[0].profiles[0].calibrated = false;
  vi.mocked(markingApi.machines).mockResolvedValue(catalog);
  vi.spyOn(markingApi, "manualPreview").mockResolvedValue(shownPreview("c"));
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} />);
  await screen.findByText("Готов");
  fireEvent.click(screen.getByRole("tab", { name: "Свой текст" }));
  expect(screen.getByRole("option", { name: "30 × 12 мм · нужна калибровка" })).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText("Этикетка"), { target: { value: "flag" } });
  expect(screen.getByText("нужна калибровка", { selector: ".marking-chip" })).toBeVisible();
  fireEvent.change(screen.getByLabelText("Надпись 1"), { target: { value: "A" } });
  expect(screen.getByText("Профиль не откалиброван — «Наладка» → «Профили и принтер»")).toBeVisible();
  expect(screen.getByRole("button", { name: /^Печатать/ })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Пробная · 1" })).toBeDisabled();
});

it("uses server raster dimensions for preview and waits for the new profile's preview", async () => {
  vi.mocked(markingApi.machines).mockResolvedValue(TWO_PROFILES());
  vi.spyOn(markingApi, "manualPreview").mockImplementation((body) => Promise.resolve({ ...shownPreview("d"),
    profile_id: body.profile_id, width_mm: body.profile_id === "small" ? 9 : 30, height_mm: body.profile_id === "small" ? 25 : 12 }));
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} />);
  await screen.findByText("Готов");
  fireEvent.click(screen.getByRole("tab", { name: "Свой текст" }));
  fireEvent.change(screen.getByLabelText("Надпись 1"), { target: { value: "A" } });
  await screen.findByAltText("Этикетка: A");
  fireEvent.change(screen.getByLabelText("Этикетка"), { target: { value: "small" } });
  expect(screen.getByRole("button", { name: /^Печатать/ })).toBeDisabled();
  const image = await screen.findByAltText("Этикетка: A");
  expect(image).toHaveAttribute("width", String(Math.round(9 * 203 / 25.4)));
  expect(image).toHaveAttribute("height", String(Math.round(25 * 203 / 25.4)));
  expect(screen.getByRole("button", { name: "Печатать 1 этикетку" })).toBeEnabled();
  expect(screen.getByText("1 этикетка")).toBeVisible();
});

it("offers retry after a preview error and never prints while the preview is missing", async () => {
  const spy = vi.spyOn(markingApi, "manualPreview").mockRejectedValueOnce(new ApiError("Надпись не помещается", 422, "Надпись не помещается"))
    .mockResolvedValue(shownPreview("s"));
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} />);
  await screen.findByText("Готов");
  fireEvent.click(screen.getByRole("tab", { name: "Свой текст" }));
  fireEvent.change(screen.getByLabelText("Надпись 1"), { target: { value: "A" } });
  const retry = await screen.findByRole("button", { name: "Повторить предпросмотр" });
  expect(screen.getByText("Надпись не помещается")).toBeVisible();
  expect(screen.getByRole("button", { name: /^Печатать/ })).toBeDisabled();
  fireEvent.click(retry);
  await waitFor(() => expect(spy).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(screen.getByRole("button", { name: "Печатать 1 этикетку" })).toBeEnabled());
  expect(screen.queryByText("Надпись не помещается")).not.toBeInTheDocument();
});

it("closing own-text during trial validation cannot enqueue after unmount", async () => {
  let release: (value: MarkingPreview) => void = () => undefined;
  const spy = vi.spyOn(markingApi, "manualPreview").mockImplementation((body) => body.trial
    ? new Promise((resolve) => { release = resolve; }) : Promise.resolve(shownPreview("u")));
  const enqueue = vi.spyOn(markingApi, "manualEnqueue");
  const view = render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} />);
  await screen.findByText("Готов");
  fireEvent.click(screen.getByRole("tab", { name: "Свой текст" }));
  fireEvent.change(screen.getByLabelText("Надпись 1"), { target: { value: "A" } });
  await screen.findByAltText("Этикетка: A");
  fireEvent.click(screen.getByRole("button", { name: "Пробная · 1" }));
  expect(spy).toHaveBeenLastCalledWith(expect.objectContaining({ trial: true }));
  view.unmount();
  await act(async () => { release(shownPreview("t")); });
  expect(enqueue).not.toHaveBeenCalled();
});

it("disables own-text printing when polled printer presence changes, despite an online catalog", async () => {
  vi.spyOn(markingApi, "manualPreview").mockResolvedValue(shownPreview("p"));
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} />);
  await screen.findByText("Готов");
  fireEvent.click(screen.getByRole("tab", { name: "Свой текст" }));
  fireEvent.change(screen.getByLabelText("Надпись 1"), { target: { value: "A" } });
  const print = screen.getByRole("button", { name: "Печатать 1 этикетку" });
  await waitFor(() => expect(print).toBeEnabled());
  vi.mocked(markingApi.machineState).mockResolvedValue({ ...structuredClone(STATE), marking: { ...STATE.marking!, present: false } });
  fireEvent(document, new Event("visibilitychange"));
  expect(await screen.findByText(/Принтер не на связи — проверьте питание, кабель и агент/)).toBeVisible();
  expect(screen.queryByText("Готов")).not.toBeInTheDocument();
  expect(print).toBeDisabled();
  expect(screen.getByRole("button", { name: "Пробная · 1" })).toBeDisabled();
  vi.mocked(markingApi.machineState).mockResolvedValue(structuredClone(STATE));
  fireEvent(document, new Event("visibilitychange"));
  await waitFor(() => expect(print).toBeEnabled());
});

const TWO_PROFILES = (): MarkingCatalog => ({ ...structuredClone(CATALOG), machines: [{ ...structuredClone(CATALOG.machines[0]), profiles: [
  { id: "flag", equipment_id: "unit", name: "Флажок 30×12", version: 3, calibrated: true, geometry },
  { id: "small", equipment_id: "unit", name: "Флажок 25×9", version: 5, calibrated: true, geometry: { ...geometry, width_mm: 9, height_mm: 25 } },
] }] });
const ETK_PROGRESS: MarkingSourceProgress = { printed: 0, remaining: 12, remaining_labels: 12, label_size: { width_mm: 25, height_mm: 9, material: "Флажок 25×9 мм" },
  sizes_differ: false, wire_mm: [1.6] };

async function pickGroup() {
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} />);
  await screen.findByText("Готов");
  fireEvent.click(await screen.findByRole("radio", { name: "708К. · гр.3" }));
}

it("takes the label size and the wire Ø from the ETK: picks the matching profile and says «из ЭТК»", async () => {
  vi.spyOn(markingApi, "machines").mockResolvedValue(TWO_PROFILES());
  vi.spyOn(markingApi, "progress").mockResolvedValue(structuredClone(ETK_PROGRESS));
  vi.mocked(markingApi.preview).mockResolvedValue(jobPreview("p", 12, { profile_id: "small", profile_version: 5, etk_size: { width_mm: 25, height_mm: 9 } }));
  await pickGroup();
  await waitFor(() => expect(screen.getByLabelText("Этикетка")).toHaveValue("small"));
  expect(await screen.findByText("из ЭТК", { selector: ".marking-chip" })).toBeVisible();
  expect(screen.getByText("Ø провода 1,6 мм · из ЭТК")).toBeVisible();
  await waitFor(() => expect(markingApi.preview).toHaveBeenLastCalledWith(expect.objectContaining({ profile_id: "small", profile_version: 5, remaining: true }), expect.anything()));
  expect(screen.queryByLabelText(/причина/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Через КБ по проводу" }));
  await waitFor(() => expect(markingApi.preview).toHaveBeenLastCalledWith(expect.objectContaining({ interleave: true }), expect.anything()));
});

it("does not say «Готов» when the server refuses the label layout: «Не печатается», next step, chip «не печатается»", async () => {
  vi.mocked(markingApi.preview).mockRejectedValue(new ApiError("Текстовая зона выходит за правый край печати", 422, "Текстовая зона выходит за правый край печати"));
  await pickGroup();
  const strip = screen.getByRole("status", { name: "Состояние принтера" });
  await waitFor(() => expect(within(strip).getByText("Не печатается")).toBeVisible());
  expect(within(strip).queryByText("Готов")).not.toBeInTheDocument();
  expect(within(strip).getByText(/Этикетка .* не печатается — исправьте профиль в «Наладка»/)).toBeVisible();
  expect(screen.getByText("не печатается", { selector: ".marking-chip" })).toBeVisible();
  expect(screen.queryByText("откалибрована", { selector: ".marking-chip" })).not.toBeInTheDocument();
});

it("a preview that merely failed to arrive (no server refusal) keeps the strip «Готов»", async () => {
  vi.mocked(markingApi.preview).mockRejectedValue(new Error("network"));
  await pickGroup();
  await waitFor(() => expect(markingApi.preview).toHaveBeenCalled());
  expect(within(screen.getByRole("status", { name: "Состояние принтера" })).getByText("Готов")).toBeVisible();
});

it("says when the ETK has no label size or wire Ø, and asks no reason", async () => {
  await pickGroup();
  expect(await screen.findByText("размер в ЭТК не указан", { selector: ".marking-chip" })).toBeVisible();
  expect(screen.getByText("Ø провода в ЭТК не указан")).toBeVisible();
  await waitFor(() => expect(screen.getByRole("button", { name: "Печатать 40 этикеток" })).toBeEnabled());
});

it("prints the task with the hash of the preview on screen; the trial is one real label (limit 1) with its own preview", async () => {
  const batch: MarkingBatch = { id: "b1", status: "pending", status_label: "В очереди", total: 40, reprint_of: null, jobs: [] };
  vi.spyOn(markingApi, "enqueue").mockResolvedValue(batch);
  vi.spyOn(markingApi, "batch").mockResolvedValue({ ...batch, status: "spooled" });
  await pickGroup();
  const print = await screen.findByRole("button", { name: "Печатать 40 этикеток" });
  await waitFor(() => expect(print).toBeEnabled());
  // The trial gets its own one-label preview; then the remaining count and the preview come again from the server.
  vi.mocked(markingApi.progress).mockResolvedValue({ printed: 1, remaining: 39, remaining_labels: 39 });
  vi.mocked(markingApi.preview).mockResolvedValue(jobPreview("s", 39)).mockResolvedValueOnce(jobPreview("t", 1));
  fireEvent.click(screen.getByRole("button", { name: "Пробная · 1" }));
  await waitFor(() => expect(markingApi.enqueue).toHaveBeenCalledTimes(1));
  expect(markingApi.preview).toHaveBeenCalledWith({ profile_id: "flag", profile_version: 3, source: { group_id: "g1", version: 4 },
    selected: [], remaining: true, limit: 1 });
  expect(vi.mocked(markingApi.enqueue).mock.calls[0][0]).toEqual({ profile_id: "flag", profile_version: 3, source: { group_id: "g1", version: 4 },
    selected: [], remaining: true, limit: 1, manifest_hash: "t".repeat(64), idempotency_key: expect.any(String) });
  expect(await screen.findByText(/Пробная этикетка поставлена в очередь/)).toBeVisible();
  await waitFor(() => expect(screen.getByRole("button", { name: "Печатать 39 этикеток" })).toBeEnabled());
  const previews = vi.mocked(markingApi.preview).mock.calls.length;
  fireEvent.click(screen.getByRole("button", { name: "Печатать 39 этикеток" }));
  await waitFor(() => expect(markingApi.enqueue).toHaveBeenCalledTimes(2));
  const body = vi.mocked(markingApi.enqueue).mock.calls[1][0];
  expect(body.manifest_hash).toBe("s".repeat(64));
  expect(body).not.toHaveProperty("limit");
  expect(body).not.toHaveProperty("reason");
  expect(vi.mocked(markingApi.preview).mock.calls.length).toBe(previews);
});

it("needs a reason when the profile is not the ETK size, and sends it with the batch", async () => {
  vi.spyOn(markingApi, "progress").mockResolvedValue(structuredClone(ETK_PROGRESS));
  vi.mocked(markingApi.preview).mockResolvedValue(jobPreview("m", 12, { etk_size: { width_mm: 25, height_mm: 9 }, profile_matches: false }));
  vi.spyOn(markingApi, "enqueue").mockResolvedValue({ id: "b1", status: "spooled", status_label: "", total: 12, reprint_of: null, jobs: [] });
  vi.spyOn(markingApi, "batch").mockResolvedValue({ id: "b1", status: "spooled", status_label: "", total: 12, reprint_of: null, jobs: [] });
  await pickGroup();
  const reason = await screen.findByLabelText(/Профиль 30 × 12 мм, в ЭТК 25 × 9 мм — причина/);
  expect(screen.getByText("в ЭТК 25 × 9 мм", { selector: ".marking-chip" })).toHaveClass("is-warn");
  const print = screen.getByRole("button", { name: "Печатать 12 этикеток" });
  expect(print).toBeDisabled();
  expect(screen.getByRole("button", { name: "Пробная · 1" })).toBeDisabled();
  expect(screen.getByText("Укажите причину — размер этикетки не как в ЭТК")).toBeVisible();
  fireEvent.change(reason, { target: { value: " нет ленты 25×9 " } });
  expect(print).toBeEnabled();
  fireEvent.click(print);
  await waitFor(() => expect(markingApi.enqueue).toHaveBeenCalledTimes(1));
  expect(vi.mocked(markingApi.enqueue).mock.calls[0][0]).toMatchObject({ reason: "нет ленты 25×9", manifest_hash: "m".repeat(64) });
});

it("offers «Отметить напечатанные вне ERP» only for a labels group, not for a task operation", async () => {
  vi.spyOn(markingOutsideApi, "list").mockResolvedValue({ rows: [] });
  vi.spyOn(markingOutsideApi, "mark").mockResolvedValue({ rows: [], dry_run: true });
  vi.spyOn(productionApi, "mine").mockResolvedValue({ cutting_groups: [], tasks: [{ id: "t9", version: 3, project: "713К.", item: "КБ2", name: "Жгут",
    operations: [{ id: "op9", code: "INS_MARK_AUTO", stage: "Маркировка", state: "ожидает", planned_start: null }] }] } as unknown as Awaited<ReturnType<typeof productionApi.mine>>);
  await pickGroup();
  fireEvent.click(screen.getByRole("button", { name: "Отметить напечатанные вне ERP" }));
  const outside = await screen.findByRole("dialog", { name: "Отметить напечатанные вне ERP" });
  fireEvent.click(within(outside).getByRole("button", { name: "Закрыть" }));
  fireEvent.click(screen.getByRole("radio", { name: "713К. · КБ2" }));
  await waitFor(() => expect(markingApi.preview).toHaveBeenLastCalledWith(expect.objectContaining({ source: { task_id: "t9", operation_id: "op9", version: 3 } }), expect.anything()));
  expect(screen.queryByRole("button", { name: "Отметить напечатанные вне ERP" })).not.toBeInTheDocument();
});

it("keeps the old print window as the expert path «Выбрать надписи…»", async () => {
  await pickGroup();
  fireEvent.click(await screen.findByRole("button", { name: "Выбрать надписи…" }));
  const window = await screen.findByRole("dialog", { name: "Печать надписей" });
  expect(within(window).getByText("708К. · гр.3 · ОБ.101")).toBeVisible();
  await within(window).findByRole("option", { name: "ОБ.101 · ZCUT-RT430" });
  fireEvent.click(within(window).getByRole("button", { name: "Обновить предпросмотр" }));
  await waitFor(() => expect(markingApi.preview).toHaveBeenLastCalledWith({ profile_id: "flag", profile_version: 3, source: { group_id: "g1", version: 4 }, selected: [], remaining: true }));
});

it("sends the wire Ø of own text to the journal and refuses a wrong one", async () => {
  const spy = vi.spyOn(markingApi, "manualPreview").mockResolvedValue(shownPreview("w"));
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} />);
  await screen.findByText("Готов");
  fireEvent.click(screen.getByRole("tab", { name: "Свой текст" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Надпись 1" }), { target: { value: "A" } });
  fireEvent.change(screen.getByLabelText("Ø провода, мм"), { target: { value: "1,6" } });
  await waitFor(() => expect(spy).toHaveBeenLastCalledWith(expect.objectContaining({ wire_mm: 1.6 }), expect.anything()));
  fireEvent.change(screen.getByLabelText("Ø провода, мм"), { target: { value: "75" } });
  expect(await screen.findByRole("alert")).toHaveTextContent("Ø провода — число от 0,1 до 60 мм");
  expect(screen.getByRole("button", { name: /^Печатать/ })).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Ø провода, мм"), { target: { value: "" } });
  await waitFor(() => expect(spy.mock.calls.at(-1)?.[0]).not.toHaveProperty("wire_mm"));
});

it("sends the reason only to the batch, never to the preview, and shows the server's string 422 as is", async () => {
  vi.spyOn(markingApi, "progress").mockResolvedValue(structuredClone(ETK_PROGRESS));
  vi.mocked(markingApi.preview).mockResolvedValue(jobPreview("m", 12, { etk_size: { width_mm: 25, height_mm: 9 }, profile_matches: false }));
  vi.spyOn(markingApi, "enqueue").mockRejectedValue(new ApiError("Размер этикетки не как в ЭТК — укажите причину", 422,
    "Размер этикетки не как в ЭТК — укажите причину"));
  await pickGroup();
  fireEvent.change(await screen.findByLabelText(/— причина/), { target: { value: "нет ленты" } });
  fireEvent.click(screen.getByRole("button", { name: "Пробная · 1" }));
  expect(await screen.findByText("Размер этикетки не как в ЭТК — укажите причину")).toBeVisible();
  for (const [body] of vi.mocked(markingApi.preview).mock.calls) expect(body).not.toHaveProperty("reason");
  expect(vi.mocked(markingApi.enqueue).mock.calls[0][0]).toMatchObject({ limit: 1, reason: "нет ленты" });
});

it("takes the wire Ø from the КБ rows when the task has no common list; no ETK size in the preview asks no reason", async () => {
  vi.spyOn(markingApi, "progress").mockResolvedValue({ printed: 0, remaining: 12, remaining_labels: 12, label_size: null, sizes_differ: false, wire_mm: [],
    rows: [{ printed: 0, remaining: 6, remaining_labels: 6, label_size: null, wire_mm: [2.1] }, { printed: 0, remaining: 6, remaining_labels: 6, label_size: null, wire_mm: [1.6, 2.1] }] });
  vi.mocked(markingApi.preview).mockResolvedValue(jobPreview("n", 12, { etk_size: null, profile_matches: true }));
  await pickGroup();
  expect(await screen.findByText("Ø провода 1,6; 2,1 мм · из ЭТК")).toBeVisible();
  expect(await screen.findByText("размер в ЭТК не указан", { selector: ".marking-chip" })).toBeVisible();
  expect(screen.queryByLabelText(/— причина/)).not.toBeInTheDocument();
});

it("shows the server's refusal when everything left is already queued", async () => {
  vi.mocked(markingApi.preview).mockRejectedValue(new ApiError("Все выбранные надписи уже напечатаны или стоят в очереди печати", 422,
    "Все выбранные надписи уже напечатаны или стоят в очереди печати"));
  await pickGroup();
  expect(await screen.findByText("Все выбранные надписи уже напечатаны или стоят в очереди печати")).toBeVisible();
  expect(screen.getByRole("button", { name: "Печатать 40 этикеток" })).toBeDisabled();
  expect(screen.getByRole("button", { name: "Пробная · 1" })).toBeDisabled();
});

it("does not enqueue a trial whose fresh first label differs from the preview on screen: refreshes it and asks again", async () => {
  vi.spyOn(markingApi, "enqueue");
  await pickGroup();
  await waitFor(() => expect(screen.getByRole("button", { name: "Пробная · 1" })).toBeEnabled());
  const shown = vi.mocked(markingApi.preview).mock.calls.length;
  vi.mocked(markingApi.preview).mockResolvedValueOnce(jobPreview("t", 1, { labels: [label("КБ1-3")] }));
  fireEvent.click(screen.getByRole("button", { name: "Пробная · 1" }));
  expect(await screen.findByText("Предпросмотр изменился — проверьте и нажмите ещё раз")).toBeVisible();
  expect(markingApi.enqueue).not.toHaveBeenCalled();
  // The trial preview plus a fresh on-screen preview.
  await waitFor(() => expect(vi.mocked(markingApi.preview).mock.calls.length).toBe(shown + 2));
});

it("does not enqueue a trial when the fresh preview says the profile no longer matches the ETK", async () => {
  vi.spyOn(markingApi, "enqueue");
  await pickGroup();
  await waitFor(() => expect(screen.getByRole("button", { name: "Пробная · 1" })).toBeEnabled());
  vi.mocked(markingApi.preview).mockResolvedValueOnce(jobPreview("t", 1, { etk_size: { width_mm: 25, height_mm: 9 }, profile_matches: false }));
  fireEvent.click(screen.getByRole("button", { name: "Пробная · 1" }));
  expect(await screen.findByText("Предпросмотр изменился — проверьте и нажмите ещё раз")).toBeVisible();
  expect(markingApi.enqueue).not.toHaveBeenCalled();
});

it("after a 409 reloads the jobs (new version), the remaining count and the preview, so the next click is not the same refusal", async () => {
  vi.mocked(markingApi.cuttingGroups).mockResolvedValueOnce({ groups: [GROUP] }).mockResolvedValue({ groups: [{ ...GROUP, version: 5 } as CuttingGroup] });
  vi.spyOn(markingApi, "enqueue").mockRejectedValueOnce(new ApiError("Задание изменилось — обновите предпросмотр", 409, "Задание изменилось — обновите предпросмотр"))
    .mockResolvedValue({ id: "b1", status: "spooled", status_label: "", total: 40, reprint_of: null, jobs: [] });
  vi.spyOn(markingApi, "batch").mockResolvedValue({ id: "b1", status: "spooled", status_label: "", total: 40, reprint_of: null, jobs: [] });
  await pickGroup();
  const print = await screen.findByRole("button", { name: "Печатать 40 этикеток" });
  await waitFor(() => expect(print).toBeEnabled());
  const progressCalls = vi.mocked(markingApi.progress).mock.calls.length;
  fireEvent.click(print);
  expect(await screen.findByText(/Задание изменилось — обновите предпросмотр — задания и предпросмотр обновлены/)).toBeVisible();
  await waitFor(() => expect(markingApi.cuttingGroups).toHaveBeenCalledTimes(2));
  expect(vi.mocked(markingApi.progress).mock.calls.length).toBeGreaterThan(progressCalls);
  await waitFor(() => expect(markingApi.preview).toHaveBeenLastCalledWith(expect.objectContaining({ source: { group_id: "g1", version: 5 } }), expect.anything()));
  await waitFor(() => expect(screen.getByRole("button", { name: "Печатать 40 этикеток" })).toBeEnabled());
  fireEvent.click(screen.getByRole("button", { name: "Печатать 40 этикеток" }));
  await waitFor(() => expect(markingApi.enqueue).toHaveBeenCalledTimes(2));
  expect(vi.mocked(markingApi.enqueue).mock.calls[1][0].source).toEqual({ group_id: "g1", version: 5 });
});

it("refreshes the task preview on «Обновить предпросмотр»", async () => {
  await pickGroup();
  await screen.findByAltText("Этикетка: КБ1-1");
  const refresh = await screen.findByRole("button", { name: "Обновить предпросмотр" });
  await waitFor(() => expect(refresh).toBeEnabled());
  const calls = vi.mocked(markingApi.preview).mock.calls.length;
  fireEvent.click(refresh);
  await waitFor(() => expect(vi.mocked(markingApi.preview).mock.calls.length).toBe(calls + 1));
});

it("clears the reason when the profile changes", async () => {
  vi.spyOn(markingApi, "machines").mockResolvedValue(TWO_PROFILES());
  vi.mocked(markingApi.preview).mockResolvedValue(jobPreview("m", 40, { etk_size: { width_mm: 25, height_mm: 9 }, profile_matches: false }));
  await pickGroup();
  fireEvent.change(await screen.findByLabelText(/— причина/), { target: { value: "нет ленты" } });
  expect(screen.getByLabelText(/— причина/)).toHaveValue("нет ленты");
  fireEvent.change(screen.getByLabelText("Этикетка"), { target: { value: "small" } });
  await waitFor(() => expect(markingApi.preview).toHaveBeenLastCalledWith(expect.objectContaining({ profile_id: "small" }), expect.anything()));
  expect(await screen.findByLabelText(/— причина/)).toHaveValue("");
});

it("drops the result of the last enqueue when the tab, the job or the profile changes", async () => {
  vi.spyOn(markingApi, "machines").mockResolvedValue(TWO_PROFILES());
  vi.spyOn(markingApi, "enqueue").mockResolvedValue({ id: "b1", status: "spooled", status_label: "", total: 1, reprint_of: null, jobs: [] });
  vi.spyOn(markingApi, "batch").mockResolvedValue({ id: "b1", status: "spooled", status_label: "", total: 1, reprint_of: null, jobs: [] });
  await pickGroup();
  const trial = async () => {
    await waitFor(() => expect(screen.getByRole("button", { name: "Пробная · 1" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Пробная · 1" }));
    expect(await screen.findByText(/Пробная этикетка поставлена в очередь/)).toBeVisible();
  };
  await trial();
  fireEvent.click(screen.getByRole("tab", { name: "Свой текст" }));
  expect(screen.queryByText(/Пробная этикетка поставлена в очередь/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("tab", { name: /Из заданий/ }));
  await trial();
  fireEvent.change(screen.getByLabelText("Этикетка"), { target: { value: "small" } });
  await waitFor(() => expect(screen.queryByText(/Пробная этикетка поставлена в очередь/)).not.toBeInTheDocument());
});

it("strip and print blocker follow one rule: a printer the catalog calls offline is never «Готов»", async () => {
  vi.spyOn(markingApi, "machines").mockResolvedValue({ ...structuredClone(CATALOG), printers: [{ ...CATALOG.printers[0], online: false }] });
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} />);
  const strip = await screen.findByRole("status", { name: "Состояние принтера" });
  await waitFor(() => expect(strip).toHaveTextContent("Принтер не на связи"));
  expect(strip).not.toHaveTextContent("Готов");
  expect(strip).toHaveClass("is-danger");
  fireEvent.click(await screen.findByRole("radio", { name: "708К. · гр.3" }));
  expect(await screen.findByText(/Принтер не на связи — проверьте питание, кабель и агент/)).toBeVisible();
  expect(screen.getByRole("button", { name: /^Печатать/ })).toBeDisabled();
});

it("says «Нет связи с ПК принтера» in the strip when the agent link is down", async () => {
  vi.mocked(markingApi.machineState).mockResolvedValue({ ...structuredClone(STATE), state: { text: "Нет связи с ПК", tone: "danger" },
    connection: { ...STATE.connection, link: { code: "stale", text: "Нет связи с ПК", tone: "danger" } } });
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} />);
  expect(await screen.findByText("Нет связи с ПК принтера", { selector: ".machine-status-title" })).toBeVisible();
  expect(screen.getByRole("status", { name: "Состояние принтера" })).toHaveClass("is-danger");
});

const failedBatch = (pending: boolean): MarkingBatch => ({ id: "b1", status: "failed", status_label: "Ошибка печати", total: 3, reprint_of: null, pending: pending ? 1 : 0,
  jobs: [
    { id: "j1", sequence: 1, status: "spooled", status_label: "Передано", message: "", text: "A1" },
    { id: "j2", sequence: 2, status: "failed", status_label: "Ошибка", text: "Жгут КБ4.2",
      message: "Надпись выходит за край печати: принтер печатает по ширине 3,0–97,0 мм, текст до 99,4 мм — уменьшите зону текста в «Наладке»" },
    { id: "j3", sequence: 3, status: pending ? "pending" : "cancelled", status_label: pending ? "В очереди" : "Отменена", message: "", text: "A3" },
  ] });

it("a batch with a failed label and one waiting label shows the cause in operator words and unblocks after «Отменить оставшиеся»", async () => {
  sessionStorage.setItem("marking-card:local:unit:batch", "b1");
  let current = failedBatch(true);
  vi.spyOn(markingApi, "batch").mockImplementation(() => Promise.resolve(structuredClone(current)));
  const cancel = vi.spyOn(markingApi, "cancelRest").mockImplementation(() => { current = failedBatch(false); return Promise.resolve({ ...current, withdrawn: 1 }); });
  vi.spyOn(markingApi, "manualPreview").mockResolvedValue(shownPreview("f"));
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} />);
  const failed = (await screen.findAllByText(/Надпись выходит за край печати: принтер печатает по ширине 3,0–97,0 мм, текст до 99,4 мм — уменьшите зону текста в «Наладке»/)).find((node) => node.closest(".marking-failed"))!;
  expect(failed).toBeVisible();
  expect(failed.closest(".marking-failed")).not.toHaveTextContent("Исключение при вызове");
  expect(failed.closest(".marking-failed")).not.toHaveTextContent("Raster");
  expect(screen.getByText("Печать остановилась")).toBeVisible();
  fireEvent.click(screen.getByRole("tab", { name: "Свой текст" }));
  fireEvent.change(screen.getByLabelText("Надпись 1"), { target: { value: "A" } });
  await screen.findByAltText("Этикетка: A");
  expect(screen.getByRole("button", { name: /^Печатать/ })).toBeDisabled();
  expect(screen.getByText(/Партия остановилась из-за ошибки печати — отмените оставшиеся \(1\)/, { selector: ".marking-bar-notes span" })).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Отменить оставшиеся 1…" }));
  fireEvent.click(screen.getByRole("button", { name: "Отменить 1 эт." }));
  await waitFor(() => expect(cancel).toHaveBeenCalledWith("b1", "Остановлена оператором"));
  await waitFor(() => expect(screen.getByRole("button", { name: "Печатать 1 этикетку" })).toBeEnabled());
  expect(screen.queryByText("Печать остановилась")).not.toBeInTheDocument();
});

it("a batch that is really printing shows «Печатает N из M», a progress block and the cancel action, and blocks a second batch", async () => {
  sessionStorage.setItem("marking-card:local:unit:batch", "b1");
  const printing: MarkingBatch = { id: "b1", status: "pending", status_label: "Печатается", total: 120, reprint_of: null, pending: 82, printed: 37, progress_label: "Напечатано 37 из 120",
    jobs: [{ id: "j1", sequence: 38, status: "taken", status_label: "Печатается", message: "", text: "663К.2.КБ4.2" },
      { id: "j2", sequence: 39, status: "pending", status_label: "В очереди", message: "", text: "663К.2.КБ4.2" }] };
  vi.spyOn(markingApi, "batch").mockResolvedValue(printing);
  vi.spyOn(markingApi, "manualPreview").mockResolvedValue(shownPreview("g"));
  render(<MarkingMachineCard row={ROW} canWrite close={() => undefined} />);
  const strip = await screen.findByRole("status", { name: "Состояние принтера" });
  await waitFor(() => expect(strip).toHaveTextContent("Печатает 37 из 120"));
  expect(strip).not.toHaveClass("is-danger");
  expect(screen.getByRole("group", { name: "Ход печати" })).toHaveTextContent("37 из 120");
  expect(screen.getByRole("button", { name: "Отменить оставшиеся 82…" })).toBeVisible();
  expect(screen.queryByRole("button", { name: /пауз/i })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("tab", { name: "Свой текст" }));
  fireEvent.change(screen.getByLabelText("Надпись 1"), { target: { value: "A" } });
  await screen.findByAltText("Этикетка: A");
  expect(screen.getByRole("button", { name: /^Печатать/ })).toBeDisabled();
  expect(screen.getByText("Идёт печать — дождитесь конца текущей партии")).toBeVisible();
});
