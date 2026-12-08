import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Principal } from "./api";
import { EquipmentPage } from "./EquipmentPage";
import {
  FALLBACK_SCALE, LabelDesigner, LabelTemplatesWindow, PREVIEW_DELAY_MS, elementName, newElement, snap, textBoxHeight, textShown, textStored,
  type TemplateElement,
} from "./LabelDesigner";
import { ProductionIntakePage } from "./ProductionIntakePage";
import { WarehousePage } from "./WarehousePage";

const FIELDS = [{ key: "grn", label: "ГРН" }, { key: "article", label: "Артикул" }, { key: "name", label: "Наименование" }];
const GRN: TemplateElement = {
  id: "el1", kind: "field", field: "grn", x_mm: 2, y_mm: 2, w_mm: 30, h_mm: 5, font_mm: 4, bold: true, align: "left", max_lines: 1, fit: "shrink", mono: true,
};
const TEMPLATE = { elements: [GRN] };
const DEFAULT = { template: { elements: [{ ...GRN, x_mm: 1 }] }, is_default: true, version: null };
const TABLE: TemplateElement[] = [
  { ...GRN, id: "table_band_head", field: "table_band_head", y_mm: 20, h_mm: 2.5, font_mm: 1.5 },
  { ...GRN, id: "table_band_1", field: "table_band_1", x_mm: 20, y_mm: 20, w_mm: 7, h_mm: 2.5, font_mm: 1.5 },
  { ...GRN, id: "rule_1", kind: "line", field: "table_band_head", y_mm: 22.5, h_mm: 0.25 },
];
const answer = (kind: string) => ({
  kind, fields: FIELDS, current_format: "58x30",
  formats: {
    "58x30": { template: TEMPLATE, is_default: false, version: 3, updated_at: "2026-12-03T16:40:00+03:00", updated_by: "Васильев А.", builtin: { elements: [GRN, ...TABLE] } },
    "58x40": DEFAULT, "100x50": DEFAULT,
  },
});
const SAMPLES = {
  samples: [
    { id: "lot-1", number: "PPM.26.000149", text: "U.FL-2LPHF6 · Сборка кабельная", note: "", group: "recent", at: "2026-12-08T13:58:00+03:00", values: { grn: "PPM.26.000149", name: "Сборка кабельная" }, stamp: "печать" },
    { id: "lot-2", number: "PPM.26.000152", text: "Разъём SMA", note: "карантин или брак — словом вместо печати", group: "check", values: { grn: "PPM.26.000152" }, stamp: "КАРАНТИН" },
  ],
  builtin: { id: "", number: "PPM.26.000002", text: "SMA-C174P · SMA-male RG-174", note: "образец ERP", group: "builtin", values: { grn: "PPM.26.000002" }, stamp: "печать" },
};
const SETTINGS = {
  printer_name: "TSC MB341", gap_mm: 2, density: 12, speed: 2, width_mm: 58, height_mm: 30, dpi: 300, code_type: "qr", offset_x_mm: 0, offset_y_mm: 0,
};
const AGENT = { last_seen: new Date().toISOString(), host: "SKLAD-PC", printer: "TSC MB341", queue: 0, last_error: "", last_job: null };

type Call = { method: string; path: string; body?: Record<string, unknown> };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
let calls: Call[] = [];
const url = (call: Call) => new URL(call.path, "http://test");

function stage(routes: Record<string, (call: Call) => Response> = {}) {
  calls = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const call: Call = { method: init?.method ?? "GET", path: String(input), body: init?.body ? JSON.parse(String(init.body)) : undefined };
    calls.push(call);
    const route = routes[`${call.method} ${call.path}`] ?? routes[`${call.method} ${url(call).pathname}`];
    if (route) return route(call);
    const pathname = url(call).pathname;
    if (pathname.endsWith("/samples")) return json(SAMPLES);
    const template = pathname.match(/^\/api\/stock\/labels\/templates\/(\w+)(?:\/([\dx]+))?(\/preview|\/test)?$/);
    if (template && call.method === "GET" && !template[2]) return json(answer(template[1]));
    if (template?.[3] === "/preview") return new Response(new TextEncoder().encode("png"), { headers: { "Content-Type": "image/png" } });
    if (template?.[3] === "/test") return json({ status: "queued", reason: "в очереди", file: "j1", copies: 1, job_id: "j1" });
    if (template && call.method === "PUT") return json({ template: call.body?.template, form: call.body?.form, is_default: false, version: 4 });
    if (template && call.method === "DELETE") return json(DEFAULT);
    if (pathname === "/api/stock/labels/grn-templates") return json({ categories: [
      { category: "PPM", current_format: "58x30", formats: { "58x30": { is_default: false } } },
      { category: "PAM", current_format: "58x30", formats: { "58x30": { is_default: true } } }] });
    if (pathname === "/api/stock/labels/settings") return json({ settings: SETTINGS, code_types: { qr: "QR-код" }, copies_max: 50 });
    if (pathname === "/api/stock/labels/agent/status") return json(AGENT);
    if (pathname === "/api/stock") return json({ lots: [], total: 0, truncated: 0, next_cursor: null });
    if (pathname === "/api/shipping/intake") return json({ rows: [] });
    return json({ detail: `Unexpected request: ${call.path}` }, 500);
  });
}

const previews = () => calls.filter((call) => url(call).pathname.endsWith("/preview"));
const canvas = () => within(screen.getByRole("group", { name: /Макет этикетки/ }));
const props = () => within(screen.getByRole("complementary", { name: "Свойства элемента" }));
const list = () => within(screen.getByRole("region", { name: "Элементы" }));

async function designer(props: Partial<Parameters<typeof LabelDesigner>[0]> = {}) {
  stage();
  render(<LabelDesigner initialKind="lot" printerName="TSC MB341" {...props} />);
  await screen.findByRole("group", { name: /Макет этикетки/ });
}
const grnBox = () => canvas().getByRole("button", { name: "ГРН" });

afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("snaps to the grid and makes new elements inside the label; texts show fields by Russian name", () => {
  expect(snap(3.26)).toBe(3.5);
  expect(snap(3.24)).toBe(3);
  expect(snap(3.24, 0.1)).toBeCloseTo(3.2);
  const qr = newElement("qr", [GRN], [58, 30], "grn");
  expect(qr).toMatchObject({ id: "el2", kind: "qr", x_mm: 2, y_mm: 2 });
  expect(qr.y_mm + qr.h_mm).toBeLessThanOrEqual(30);
  expect(newElement("text", [], [58, 40]).text).toBe("Текст");
  expect(textShown("Приход {received_at} · {x}", [{ key: "received_at", label: "Дата прихода" }])).toBe("Приход {Дата прихода} · {x}");
  expect(textStored("Приход {дата прихода}", [{ key: "received_at", label: "Дата прихода" }])).toBe("Приход {received_at}");
  expect(textBoxHeight(2, 2)).toBe(7.3);
  expect(elementName({ ...GRN, kind: "text", text: "Количество" }, FIELDS, "intake")).toBe("Подпись «Количество»");
  expect(elementName({ ...GRN, kind: "qr" }, FIELDS, "instrument")).toBe("QR — карточка СИ");
  expect(elementName({ ...GRN, kind: "line", w_mm: 0.3, h_mm: 10 }, FIELDS, "lot")).toBe("Линия вертикальная");
});

it("opens on the PPM lot template of the printer: the category tree, its elements and the template's properties", async () => {
  await designer();
  await canvas().findByRole("button", { name: "ГРН" });
  const load = calls.find((call) => url(call).pathname === "/api/stock/labels/templates/lot")!;
  expect(url(load).searchParams.get("category")).toBe("PPM");
  expect(url(load).searchParams.get("printer_name")).toBe("TSC MB341");
  const tree = within(screen.getByRole("navigation", { name: "Шаблоны" }));
  expect(tree.getByRole("button", { name: /Закупные производственные материалы \(PPM\)/ })).toHaveAttribute("aria-current", "true");
  await waitFor(() => expect(within(tree.getByRole("button", { name: /\(PPM\)/ })).getByLabelText("свой макет")).toBeInTheDocument());
  expect(within(tree.getByRole("button", { name: /\(PPM\)/ })).getByLabelText("свой макет")).toBeInTheDocument();
  expect(within(tree.getByRole("button", { name: /\(PAM\)/ })).queryByLabelText("свой макет")).toBeNull();
  const template = within(screen.getByRole("complementary", { name: "Свойства шаблона" }));
  expect(template.getByText("Закупные производственные материалы (PPM)")).toBeInTheDocument();
  expect(template.getByRole("radio", { name: "58 × 30" })).toHaveAttribute("aria-checked", "true");
  expect(template.getByText(/Сохранён .*, Васильев А\./)).toBeInTheDocument();
  expect(list().getByRole("button", { name: "ГРН" })).toHaveTextContent("PPM.26.000149");  // the value of the latest printed lot
  expect(screen.getByText("Изменений нет — сохранять нечего")).toBeInTheDocument();
});

it("adds from the toolbar, says what changed, and «Сохранить» sends the template with its version", async () => {
  await designer();
  await canvas().findByRole("button", { name: "ГРН" });
  fireEvent.click(within(screen.getByRole("toolbar", { name: "Добавить" })).getByRole("button", { name: "Текст" }));
  expect(canvas().getByRole("button", { name: "Подпись «Текст»" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByText("Изменено: 1 элемент — Подпись «Текст»")).toBeInTheDocument();
  fireEvent.change(props().getByLabelText("Текст"), { target: { value: "Партия {ГРН} · " } });
  fireEvent.change(props().getByLabelText("Вставить поле в текст"), { target: { value: "article" } });
  expect(props().getByLabelText("Текст")).toHaveValue("Партия {ГРН} · {Артикул}");
  fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
  expect(await screen.findByText("Шаблон сохранён")).toBeInTheDocument();
  const put = calls.find((call) => call.method === "PUT")!;
  expect(url(put).pathname).toBe("/api/stock/labels/templates/lot/58x30");
  expect(put.body?.version).toBe(3);
  expect((put.body?.template as { elements: TemplateElement[] }).elements[1]).toMatchObject({ kind: "text", text: "Партия {grn} · {article}" });
  expect(screen.getByRole("button", { name: "Сохранить" })).toBeDisabled();
});

it("drags on the 0,5 mm grid, resizes by a corner, nudges with arrows, undoes and redoes, removes with Delete", async () => {
  await designer();
  const box = await canvas().findByRole("button", { name: "ГРН" });
  fireEvent.pointerDown(box, { button: 0, clientX: 100, clientY: 100, pointerId: 1 });
  fireEvent.pointerMove(box, { clientX: 100 + 5 * FALLBACK_SCALE + 1, clientY: 100 + 2 * FALLBACK_SCALE, pointerId: 1 });
  fireEvent.pointerUp(box, { pointerId: 1 });
  expect(props().getByLabelText("X, мм")).toHaveValue("7");
  expect(props().getByLabelText("Y, мм")).toHaveValue("4");
  const corner = grnBox().querySelector(".ld-handle.corner")!;
  fireEvent.pointerDown(corner, { button: 0, clientX: 0, clientY: 0, pointerId: 2 });
  fireEvent.pointerMove(corner, { clientX: 4 * FALLBACK_SCALE, clientY: 1.5 * FALLBACK_SCALE, pointerId: 2 });
  fireEvent.pointerUp(corner, { pointerId: 2 });
  expect(props().getByLabelText("Ширина, мм")).toHaveValue("34");
  expect(props().getByLabelText("Высота, мм")).toHaveValue("6,5");
  // A click on the element put the focus on the label: the keys go where the focus really is.
  const label = screen.getByRole("group", { name: /Макет этикетки 58 × 30/ });
  expect(document.activeElement).toBe(label);
  const key = (init: Record<string, unknown>) => fireEvent.keyDown(document.activeElement!, init);
  key({ key: "ArrowLeft", code: "ArrowLeft" });
  expect(props().getByLabelText("X, мм")).toHaveValue("6,5");
  key({ key: "ArrowUp", code: "ArrowUp", shiftKey: true });
  expect(props().getByLabelText("Y, мм")).toHaveValue("3");
  // Ctrl+Z in the Russian layout («я») and Ctrl+Shift+Z with Caps Lock («Я»): the key's place counts.
  key({ key: "я", code: "KeyZ", ctrlKey: true });
  expect(props().getByLabelText("Y, мм")).toHaveValue("4");
  key({ key: "Я", code: "KeyZ", ctrlKey: true, shiftKey: true });
  expect(props().getByLabelText("Y, мм")).toHaveValue("3");
  fireEvent.click(screen.getByRole("button", { name: "Отменить действие" }));
  expect(props().getByLabelText("Y, мм")).toHaveValue("4");
  fireEvent.click(screen.getByRole("button", { name: "Повторить действие" }));
  expect(props().getByLabelText("Y, мм")).toHaveValue("3");
  // Typing in a field is the field's: no nudge.
  fireEvent.keyDown(props().getByLabelText("X, мм"), { key: "ArrowLeft", code: "ArrowLeft" });
  expect(props().getByLabelText("X, мм")).toHaveValue("6,5");
  // From the element list too: the row's button has the focus after a click.
  const row = list().getByRole("button", { name: "ГРН" });
  row.focus();
  fireEvent.click(row);
  key({ key: "Delete", code: "Delete" });
  expect(canvas().queryByRole("button", { name: "ГРН" })).toBeNull();
  expect(screen.getByText("Этикетка пустая — добавьте поле.")).toBeInTheDocument();
  expect(screen.getByText("Изменено: 1 элемент — ГРН (удалён)")).toBeInTheDocument();
  // The deleted row's button is gone: the focus is back on the label, Ctrl+Z still works and brings the element back.
  expect(document.activeElement).toBe(label);
  key({ key: "z", code: "KeyZ", ctrlKey: true });
  expect(canvas().getByRole("button", { name: "ГРН" })).toBeInTheDocument();
  // The same after «Удалить элемент» in the properties.
  fireEvent.click(canvas().getByRole("button", { name: "ГРН" }));
  fireEvent.click(props().getByRole("button", { name: "Удалить элемент" }));
  expect(document.activeElement).toBe(label);
  key({ key: "z", code: "KeyZ", ctrlKey: true });
  expect(canvas().getByRole("button", { name: "ГРН" })).toBeInTheDocument();
});

it("the eye hides an element without deleting it; the band grid is one «Таблица» put back from the built-in", async () => {
  await designer();
  await canvas().findByRole("button", { name: "ГРН" });
  fireEvent.click(list().getByRole("button", { name: "Скрыть «ГРН»" }));
  expect(canvas().queryByRole("button", { name: "ГРН" })).toBeNull();
  expect(list().getByRole("button", { name: "ГРН" })).toHaveTextContent("скрыт");
  fireEvent.click(within(screen.getByRole("toolbar", { name: "Добавить" })).getByRole("button", { name: "Таблица" }));
  expect(canvas().getByRole("button", { name: "Таблица полос" })).toHaveAttribute("aria-pressed", "true");
  expect(list().getAllByRole("button", { name: "Таблица полос" })).toHaveLength(1);
  expect(within(screen.getByRole("toolbar", { name: "Добавить" })).getByRole("button", { name: "Таблица" })).toBeDisabled();
  fireEvent.change(props().getByLabelText("Y, мм"), { target: { value: "21" } });  // the whole grid moves together
  fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
  await waitFor(() => expect(calls.some((call) => call.method === "PUT")).toBe(true));
  const saved = (calls.find((call) => call.method === "PUT")!.body?.template as { elements: TemplateElement[] }).elements;
  expect(saved[0]).toMatchObject({ id: "el1", hidden: true });
  expect(saved.slice(1).map((item) => [item.id, item.y_mm])).toEqual([["table_band_head", 21], ["table_band_1", 21], ["rule_1", 23.5]]);
});

it("text properties: letters in mm with points, bold and inversion switches, alignment, wrapping that grows the box", async () => {
  await designer();
  fireEvent.click(await canvas().findByRole("button", { name: "ГРН" }));
  fireEvent.change(props().getByLabelText("Высота букв, мм"), { target: { value: "2,3" } });
  expect(props().getByText("≈ 9 pt")).toBeInTheDocument();
  fireEvent.click(props().getByRole("switch", { name: "Жирный" }));
  fireEvent.click(props().getByRole("switch", { name: "Инверсия" }));
  fireEvent.click(props().getByRole("radio", { name: "центр" }));
  fireEvent.change(props().getByLabelText("Шрифт"), { target: { value: "main" } });
  fireEvent.change(props().getByLabelText("Подпись"), { target: { value: "ГРН" } });
  fireEvent.change(props().getByLabelText("Колонка подписи, мм"), { target: { value: "6,2" } });
  fireEvent.click(props().getByRole("radio", { name: "переносить" }));
  expect(props().getByLabelText("Строк до")).toHaveValue("2");
  expect(props().getByLabelText("Высота, мм")).toHaveValue("8,3");
  fireEvent.change(props().getByLabelText("Высота, мм"), { target: { value: "5" } });
  expect(props().getByRole("status")).toHaveTextContent("В высоту 5 мм помещается строк: 1 из 2");
  fireEvent.click(props().getByRole("button", { name: "Подогнать высоту" }));
  expect(props().getByLabelText("Высота, мм")).toHaveValue("8,3");
  fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
  await waitFor(() => expect(calls.some((call) => call.method === "PUT")).toBe(true));
  expect((calls.find((call) => call.method === "PUT")!.body?.template as { elements: TemplateElement[] }).elements[0]).toMatchObject({
    font_mm: 2.3, bold: false, invert: true, align: "center", mono: false, caption: "ГРН", caption_mm: 6.2, max_lines: 2, fit: "shrink", h_mm: 8.3,
  });
});

it("a field typed out of range on one element does not carry over to the next one selected", async () => {
  await designer();
  await canvas().findByRole("button", { name: "ГРН" });
  fireEvent.click(within(screen.getByRole("toolbar", { name: "Добавить" })).getByRole("button", { name: "Текст" }));
  fireEvent.click(canvas().getByRole("button", { name: "ГРН" }));
  fireEvent.change(props().getByLabelText("Колонка подписи, мм"), { target: { value: "99" } });  // above its 29,5
  expect(props().getByLabelText("Колонка подписи, мм")).toHaveValue("99");
  fireEvent.click(canvas().getByRole("button", { name: "Подпись «Текст»" }));
  expect(props().getByLabelText("Колонка подписи, мм")).toHaveValue("0");
});

it("a user who may not test-print the real samples starts on the built-in one", async () => {
  stage({ "GET /api/stock/labels/templates/lot/samples": () => json({ ...SAMPLES, test_print: false }) });
  render(<LabelDesigner initialKind="lot" printerName="TSC MB341" />);
  await screen.findByRole("group", { name: /Макет этикетки/ });
  await waitFor(() => expect(previews()).toHaveLength(1));
  expect(previews()[0].body?.sample).toBeNull();
  expect(screen.getByRole("button", { name: "Пример" })).toHaveTextContent("PPM.26.000002");
});

it("the preview draws the draft on the chosen sample, once after a burst of edits", async () => {
  await designer();
  await waitFor(() => expect(previews()).toHaveLength(1));
  expect(previews()[0].body).toMatchObject({ template: TEMPLATE, sample: "lot-1" });
  expect(await screen.findByRole("img", { name: "Предпросмотр этикетки 58 × 30" })).toHaveAttribute("src", `data:image/png;base64,${btoa("png")}`);
  fireEvent.click(screen.getByRole("button", { name: "Пример" }));
  const options = within(screen.getByRole("listbox", { name: "Примеры" }));
  expect(options.getByText("Недавно напечатанные")).toBeInTheDocument();
  expect(options.getByText("Проверить, что всё влезает")).toBeInTheDocument();
  fireEvent.click(options.getByRole("option", { name: /PPM\.26\.000152/ }));
  await waitFor(() => expect(previews()).toHaveLength(2));
  expect(previews()[1].body?.sample).toBe("lot-2");
  fireEvent.click(canvas().getByRole("button", { name: "ГРН" }));
  for (const size of ["5", "6", "7"]) fireEvent.change(props().getByLabelText("Высота букв, мм"), { target: { value: size } });
  await waitFor(() => expect(previews()).toHaveLength(3));
  expect((previews()[2].body?.template as { elements: TemplateElement[] }).elements[0].font_mm).toBe(7);
  await act(() => new Promise((resolve) => setTimeout(resolve, PREVIEW_DELAY_MS + 200)));
  expect(previews()).toHaveLength(3);
});

it("«Пробная печать» sends the draft unsaved on the sample, the saved template when nothing changed", async () => {
  await designer();
  await canvas().findByRole("button", { name: "ГРН" });
  fireEvent.click(screen.getByRole("button", { name: /Пробная печать на TSC MB341/ }));
  await waitFor(() => expect(calls.filter((call) => url(call).pathname.endsWith("/test"))).toHaveLength(1));
  expect(calls.find((call) => url(call).pathname.endsWith("/test"))!.body).toEqual({ copies: 1, sample: "lot-1" });
  fireEvent.click(within(screen.getByRole("toolbar", { name: "Добавить" })).getByRole("button", { name: "Линия" }));
  expect(screen.getByRole("button", { name: /Пробная печать/ })).toHaveTextContent("напечатает черновик, не сохраняя");
  fireEvent.click(screen.getByRole("button", { name: /Пробная печать/ }));
  await waitFor(() => expect(calls.filter((call) => url(call).pathname.endsWith("/test"))).toHaveLength(2));
  const draft = calls.filter((call) => url(call).pathname.endsWith("/test"))[1];
  expect((draft.body?.template as { elements: TemplateElement[] }).elements).toHaveLength(2);
  expect(url(draft).searchParams.get("category")).toBe("PPM");
  expect(calls.some((call) => call.method === "PUT")).toBe(false);
});

it("each ГП template printing can pick is in the tree: FRX, R&D (НИОКР) and old acts without a category", async () => {
  await designer();
  const tree = within(screen.getByRole("navigation", { name: "Шаблоны" }));
  const intake = () => calls.filter((call) => url(call).pathname === "/api/stock/labels/templates/intake").map((call) => url(call).searchParams.get("category"));
  fireEvent.click(tree.getByRole("button", { name: "Этикетка ГП — акт приёмки НИОКР" }));
  await waitFor(() => expect(intake()).toEqual(["R&D"]));
  expect(await screen.findByText("Этикетка ГП (R&D)")).toBeInTheDocument();
  fireEvent.click(tree.getByRole("button", { name: /Этикетка ГП — старые акты/ }));
  await waitFor(() => expect(intake()).toEqual(["R&D", null]));
  expect(await screen.findByText("Этикетка ГП (старые акты)")).toBeInTheDocument();
  expect(screen.queryByText("Учёт формы")).toBeNull();  // no category, no form metadata
  fireEvent.click(screen.getByRole("button", { name: "Сбросить к стандартному…" }));
  fireEvent.click(within(await screen.findByRole("dialog", { name: "Сбросить шаблон" })).getByRole("button", { name: "Сбросить" }));
  await waitFor(() => expect(calls.some((call) => call.method === "DELETE" && url(call).pathname === "/api/stock/labels/templates/intake/58x30" && !url(call).search)).toBe(true));
});

it("a stamp: its kind's texts, square when resized, saved with its three lines; a size field takes «0,3»", async () => {
  await designer();
  await canvas().findByRole("button", { name: "ГРН" });
  fireEvent.click(within(screen.getByRole("toolbar", { name: "Добавить" })).getByRole("button", { name: "Печать" }));
  const stamp = canvas().getByRole("button", { name: "Печать ВК" });
  expect(props().getByLabelText("В центре")).toHaveValue("ВК");  // a lot: the incoming-inspection stamp
  expect(props().getByLabelText("Под надписью")).toHaveValue("ГОДЕН");
  expect(props().getByLabelText("По кругу")).toHaveValue("FRAXIS · ВХОДНОЙ КОНТРОЛЬ");
  expect(stamp).toHaveStyle({ width: `${10.2 * FALLBACK_SCALE}px` });
  const corner = stamp.querySelector(".ld-handle.corner")!;
  fireEvent.pointerDown(corner, { button: 0, clientX: 0, clientY: 0, pointerId: 1 });
  fireEvent.pointerMove(corner, { clientX: 2 * FALLBACK_SCALE, clientY: 0, pointerId: 1 });
  fireEvent.pointerUp(corner, { pointerId: 1 });
  expect(props().getByLabelText("Ширина, мм")).toHaveValue(props().getByLabelText("Высота, мм").getAttribute("value"));
  fireEvent.change(props().getByLabelText("По кругу"), { target: { value: "FRAXIS · ВК" } });
  // «0,3» goes through «0», below the minimum: the field keeps what is typed and takes 0,3.
  fireEvent.click(canvas().getByRole("button", { name: "ГРН" }));
  const caption = props().getByLabelText("Колонка подписи, мм");
  fireEvent.change(props().getByLabelText("Высота, мм"), { target: { value: "0" } });
  expect(props().getByLabelText("Высота, мм")).toHaveValue("0");
  fireEvent.change(props().getByLabelText("Высота, мм"), { target: { value: "0,3" } });
  expect(props().getByLabelText("Высота, мм")).toHaveValue("0,3");
  fireEvent.change(caption, { target: { value: "99" } });
  fireEvent.blur(caption);
  expect(caption).toHaveValue("29,5");  // out of range: brought into it when the field is left
  fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
  await waitFor(() => expect(calls.some((call) => call.method === "PUT")).toBe(true));
  const [grn, saved] = (calls.find((call) => call.method === "PUT")!.body?.template as { elements: TemplateElement[] }).elements;
  expect(grn).toMatchObject({ h_mm: 0.3, caption_mm: 29.5 });
  expect(saved).toMatchObject({ kind: "stamp", text: "ВК", sub: "ГОДЕН", ring: "FRAXIS · ВК" });
  expect(saved.w_mm).toBe(saved.h_mm);
});

it("the tree opens the СИ template without a category and the ГП label as FRX", async () => {
  await designer();
  await canvas().findByRole("button", { name: "ГРН" });
  const tree = within(screen.getByRole("navigation", { name: "Шаблоны" }));
  fireEvent.click(tree.getByRole("button", { name: "СИ и принадлежности" }));
  fireEvent.click(tree.getByRole("button", { name: /Переходы, кабели, нагрузки/ }));
  await waitFor(() => expect(calls.some((call) => url(call).pathname === "/api/stock/labels/templates/instrument")).toBe(true));
  const instrument = calls.find((call) => url(call).pathname === "/api/stock/labels/templates/instrument")!;
  expect(url(instrument).search).toBe("");
  expect(await screen.findByText(/Категория ГРН у СИ не выбирается/)).toBeInTheDocument();
  fireEvent.click(tree.getByRole("button", { name: /Этикетка ГП — при проведении акта приёмки/ }));
  await waitFor(() => expect(calls.some((call) => url(call).pathname === "/api/stock/labels/templates/intake")).toBe(true));
  expect(url(calls.find((call) => url(call).pathname === "/api/stock/labels/templates/intake")!).searchParams.get("category")).toBe("FRX");
  expect(await screen.findByText("Этикетка ГП (FRX)")).toBeInTheDocument();
});

it("a stale version answers «Шаблон изменили — обновите»; «Обновить» takes the server's template", async () => {
  stage({ "PUT /api/stock/labels/templates/lot/58x30": () => json({ detail: "Шаблон изменили, обновите" }, 409) });
  render(<LabelDesigner initialKind="lot" printerName="TSC MB341" />);
  await screen.findByRole("group", { name: /Макет этикетки/ });
  fireEvent.click(await canvas().findByRole("button", { name: "ГРН" }));
  fireEvent.change(props().getByLabelText("Высота букв, мм"), { target: { value: "3" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
  const alert = await screen.findByRole("alert");
  expect(alert).toHaveTextContent("Шаблон изменили — обновите");
  fireEvent.click(within(alert).getByRole("button", { name: "Обновить" }));
  await waitFor(() => expect(screen.getByText("Изменений нет — сохранять нечего")).toBeInTheDocument());
});

it("«Сбросить к стандартному…» asks first, then sends DELETE with the version and the category", async () => {
  await designer();
  await canvas().findByRole("button", { name: "ГРН" });
  fireEvent.click(screen.getByRole("button", { name: "Сбросить к стандартному…" }));
  const confirm = within(await screen.findByRole("dialog", { name: "Сбросить шаблон" }));
  expect(calls.some((call) => call.method === "DELETE")).toBe(false);
  fireEvent.click(confirm.getByRole("button", { name: "Сбросить" }));
  expect(await screen.findByText("Шаблон сброшен к стандартному")).toBeInTheDocument();
  const reset = calls.find((call) => call.method === "DELETE")!;
  expect([url(reset).pathname, url(reset).searchParams.get("version"), url(reset).searchParams.get("category")]).toEqual(["/api/stock/labels/templates/lot/58x30", "3", "PPM"]);
  expect(screen.getByText("Стандартный шаблон — ещё не меняли")).toBeInTheDocument();
});

it("«Учёт формы» keeps the form metadata of a category template; «Отменить изменения» brings the saved one back", async () => {
  await designer();
  await canvas().findByRole("button", { name: "ГРН" });
  fireEvent.change(screen.getByLabelText("Номер утверждённой формы"), { target: { value: "Ф-1" } });
  fireEvent.change(screen.getByLabelText("Редакция формы"), { target: { value: "2" } });
  fireEvent.change(screen.getByLabelText("Дата введения формы"), { target: { value: "2026-11-23" } });
  expect(screen.getByText(/Изменено: 1 элемент — реквизиты формы/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
  await screen.findByText("Шаблон сохранён");
  expect(calls.find((call) => call.method === "PUT")!.body?.form).toEqual({ form_id: "Ф-1", form_revision: "2", form_effective_date: "2026-11-23" });
  fireEvent.change(screen.getByLabelText("Редакция формы"), { target: { value: "3" } });
  fireEvent.click(screen.getByRole("button", { name: "Отменить изменения" }));
  expect(screen.getByLabelText("Редакция формы")).toHaveValue("2");
});

it("a viewer sees the saved template on its sample, with no toolbar, no «Сохранить» and no POST preview", async () => {
  await designer({ readOnly: true });
  await canvas().findByRole("button", { name: "ГРН" });
  expect(screen.queryByRole("toolbar", { name: "Добавить" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Сохранить" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Сбросить к стандартному…" })).toBeNull();
  expect(screen.getByRole("img", { name: "Предпросмотр этикетки 58 × 30" })).toHaveAttribute("src", "/api/stock/labels/templates/lot/58x30/sample.png?category=PPM&printer_name=TSC+MB341");
  await act(() => new Promise((resolve) => setTimeout(resolve, PREVIEW_DELAY_MS + 200)));
  expect(previews()).toHaveLength(0);
});

it("«Шаблоны этикеток» asks before closing with unsaved drafts", async () => {
  stage();
  const close = vi.fn();
  render(<LabelTemplatesWindow initialKind="lot" printerName="TSC MB341" host="SKLAD-PC" close={close} />);
  const window = within(screen.getByRole("dialog", { name: "Шаблоны этикеток" }));
  expect(await window.findByText("все виды этикеток · печать на TSC MB341, ПК SKLAD-PC, 300 dpi")).toBeInTheDocument();
  await screen.findByRole("group", { name: /Макет этикетки/ });
  await canvas().findByRole("button", { name: "ГРН" });
  fireEvent.click(within(screen.getByRole("toolbar", { name: "Добавить" })).getByRole("button", { name: "Рамка" }));
  fireEvent.click(window.getByRole("button", { name: "Закрыть" }));
  const ask = within(await screen.findByRole("dialog", { name: "Несохранённый шаблон" }));
  fireEvent.click(ask.getByRole("button", { name: "Вернуться к шаблонам" }));
  expect(close).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: "Отменить изменения" }));
  fireEvent.click(window.getByRole("button", { name: "Закрыть" }));
  expect(close).toHaveBeenCalled();
});

async function openTemplateTab() {
  fireEvent.click(await screen.findByRole("button", { name: "Настройка печати" }));
  const dialog = within(await screen.findByRole("dialog", { name: "Настройка печати этикеток" }));
  expect(await dialog.findByRole("region", { name: "Печать этикеток ГРН" })).toBeInTheDocument();
  expect(await dialog.findByRole("status", { name: "Агент печати" })).toHaveTextContent("принтер TSC MB341");
  expect(dialog.getByRole("link", { name: "Шаблоны этикеток в карточке принтера" })).toBeInTheDocument();
  return dialog;
}

it("«Склад» → «Настройка печати»: the printer and the link to the label templates", async () => {
  stage();
  render(<WarehousePage />);
  const dialog = await openTemplateTab();
  expect(dialog.getByRole("link", { name: "Шаблоны этикеток в карточке принтера" })).toHaveAttribute("href", expect.stringContaining("printer=labels"));
});

const keeper = (permissions: Principal["permissions"]) => ({
  user: { id: "u1", email: "k@example.test", name: "Кладовщик", department: "Склад" },
  roles: ["foreman"], access_level: "foreman", permissions,
}) as unknown as Principal;

it("«Приёмка с производства» → «Настройка печати» opens on the intake label; no warehouse access — no button", async () => {
  stage();
  const { unmount } = render(<ProductionIntakePage principal={keeper({ shipping_goods: "edit", warehouse: "edit" })} />);
  const dialog = await openTemplateTab();
  expect(dialog.getByRole("link", { name: "Шаблоны этикеток в карточке принтера" })).toHaveAttribute("href", expect.stringContaining("label_kind=intake"));
  unmount();
  render(<ProductionIntakePage principal={keeper({ shipping_goods: "edit" })} />);
  await screen.findByRole("heading", { name: "Приёмка с производства" });
  expect(screen.queryByRole("button", { name: "Настройка печати" })).not.toBeInTheDocument();
});

it("«Оборудование» keeps the ТСД card; the label printer is gone from it", async () => {
  stage({
    "GET /api/devices/scanner-log": () => json({ lines: [] }),
    "GET /api/devices/client-errors": () => json({ errors: [] }),
  });
  render(<EquipmentPage admin />);
  expect(await screen.findByRole("region", { name: "ТСД" })).toBeInTheDocument();
  expect(screen.queryByRole("region", { name: "Печать этикеток ГРН" })).not.toBeInTheDocument();
  expect(calls.some((call) => call.path.startsWith("/api/stock/labels"))).toBe(false);
});
