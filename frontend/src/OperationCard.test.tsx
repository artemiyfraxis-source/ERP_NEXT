import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { OperationCardDetail, TechOperationRecord } from "./api";
import { OperationCard, paramsChanged } from "./OperationCard";

/* Карточка операции (обход 08.12, полоса TCT-1): погонная длина с запятой, шапка «по длине», оборудование из
   БД.ОБ, «Отмена» с изменёнными параметрами, «Карточка … сохранена», правка поверх чужой и новое название в БД.ОП. */

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => { vi.restoreAllMocks(); });

const crimp: TechOperationRecord = { id: "o3", tab: "op", display_text: "Автомат резка + опрессовка", source_sheet: "БД.ОП", fields: {
  opNumber: "CUT_WIRE+2crimp", opName: "Автомат резка + опрессовка", tOp: "4,80", "Номер": "CUT_WIRE+2crimp", "Название": "Автомат резка + опрессовка",
  "Машина": "BZW-2.0", "Тип операции": "Погонный", "Время Операции": "4,80", "Время машины, сек/оп; сек/м": "4,80",
  "Скорость проката, сек/м": "3", "Скорость работы инструмента": "0,2", "Кол-во операций инструмента": "5",
} } as TechOperationRecord;

const sdrRow: TechOperationRecord = { id: "o1", tab: "op", display_text: "Лужение", source_sheet: "БД.ОП", fields: {
  opNumber: "SDR_tin", opName: "Лужение", "Номер": "SDR_tin", "Название": "Лужение", "Машина": "CT-53D", "Тип операции": "Статичный",
  "Время подготовки, сек": "120",
} } as TechOperationRecord;

const equipment = [
  { id: "e1", tab: "ob", display_text: "x", source_sheet: "БД.ОБ", fields: { "Тип": "Оборудование", "Инв. номер": "ОБ.060", "Наменование": "Ванна паяльная", "Для базы": "CT-53D" } },
  { id: "e2", tab: "ob", display_text: "y", source_sheet: "БД.ОБ", fields: { "Тип": "Оборудование", "Инв. номер": "ОБ.061", "Наменование": "Ванна большая", "Для базы": "CT-60" } },
] as TechOperationRecord[];

const template = {
  id: "sdr-tin", code: "SDR_tin", title: "SDR_tin | Лужение", name: "Лужение", category: "Лужение", steps: 1, controls: 0, tooling: 0,
  norms: null, norms_known: true, changed_at: null, changed_by: "", version: "v1",
  document: { safety: "", defects: "", revision: "", steps: [{ number: "1", kind: "Операция", text: "Облудить жилу", tolerance: "-" }], tooling: [] },
  raw_rows: [],
} as unknown as OperationCardDetail & { version: string };

const props = { canEditTemplate: false, canEditOp: false, onBack: () => undefined, onSaveTemplate: async () => undefined, onOpSaved: () => undefined };

it("tct-07/08: a «Погонная» card says «по длине», hides the stale times and reads L with a comma", () => {
  const { container } = render(<OperationCard {...props} code="CUT_WIRE+2crimp" name="Автомат резка + опрессовка" op={crimp} />);

  expect(within(container.querySelector(".tr-head") as HTMLElement).getByText("по длине")).toBeInTheDocument();
  expect(screen.queryByText("4,80")).toBeNull();
  expect(screen.queryByText("Время машины")).toBeNull();

  const length = screen.getByLabelText("L");
  expect(length).toHaveAttribute("type", "text");
  expect(length).toHaveAttribute("inputmode", "decimal");
  fireEvent.change(length, { target: { value: "1500,5" } });
  expect(container.querySelector(".op-calc")).toHaveTextContent("1,50 с (подача 0,50 с + инструмент 1,00 с)");
  fireEvent.change(length, { target: { value: "-50" } });
  expect(screen.getByRole("alert")).toHaveTextContent("длина — число не меньше 0");
  expect(length).toHaveAttribute("aria-invalid", "true");
});

it("tct-12/06: «Машина» is chosen from БД.ОБ; «Отмена» with changed parameters asks; a params-only save is announced", async () => {
  const saved: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    if (String(input).startsWith("/api/references/tech-operations/o1") && init?.method === "PATCH") {
      return json({ ...sdrRow, fields: { ...sdrRow.fields, "Машина": "CT-60" } });
    }
    throw new Error(`Unexpected request: ${String(input)}`);
  });
  render(<OperationCard {...props} canEditOp code="SDR_tin" name="Лужение" op={sdrRow} equipment={equipment} onSaved={(code) => saved.push(code)} />);
  fireEvent.click(screen.getByRole("button", { name: "Править" }));

  const machine = screen.getByLabelText("Машина");
  expect(machine.tagName).toBe("SELECT");
  expect([...(machine as HTMLSelectElement).options].map((option) => option.value)).toEqual(["", "CT-53D", "CT-60"]);
  fireEvent.change(machine, { target: { value: "CT-60" } });

  fireEvent.click(screen.getByRole("button", { name: "Отмена" }));
  // Вопрос — окном ERP, не window.confirm (walk 21.12, TCT-12).
  const ask = screen.getByRole("dialog", { name: "Несохранённые параметры операции" });
  expect(ask).toHaveTextContent("Изменённые параметры операции пропадут.");
  fireEvent.click(within(ask).getByRole("button", { name: "Вернуться к правке" }));
  expect(screen.getByLabelText("Машина")).toHaveValue("CT-60"); // declined — the edit stays

  fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));
  await waitFor(() => expect(saved).toEqual(["SDR_tin"]));
});

it("a machine not in БД.ОБ stays selected and is marked", () => {
  render(<OperationCard {...props} canEditOp code="SDR_tin" name="Лужение" op={{ ...sdrRow, fields: { ...sdrRow.fields, "Машина": "Паяльник" } }} equipment={equipment} />);
  fireEvent.click(screen.getByRole("button", { name: "Править" }));
  expect(screen.getByLabelText("Машина")).toHaveValue("Паяльник");
  expect(screen.getByRole("option", { name: "Паяльник (нет в БД.ОБ)" })).toBeInTheDocument();
});

it("tct-02: a renamed card goes out as ONE save — the template with the БД.ОП parameters; the server renames the row", async () => {
  const fetches: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => { fetches.push(String(input)); throw new Error(`Unexpected request: ${String(input)}`); });
  const saves: unknown[][] = [];
  const saved: string[] = [];
  render(<OperationCard {...props} canEditTemplate canEditOp code="SDR_tin" name="Лужение" template={template} op={sdrRow} initialEdit
    equipment={equipment} onSaveTemplate={async (...args) => { saves.push(args); }} onSaved={(code) => saved.push(code)} />);

  fireEvent.change(screen.getByLabelText("Наименование операции"), { target: { value: "Лужение жил" } });
  fireEvent.change(screen.getByLabelText("Машина"), { target: { value: "CT-60" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить шаблон" }));

  await waitFor(() => expect(saved).toEqual(["SDR_tin"]));
  // no separate БД.ОП write and no preflight: one request from the page (the «Где используется» read is not a write)
  expect(fetches.filter((url) => !url.endsWith("/usage"))).toEqual([]);
  expect(saves).toHaveLength(1);
  expect(saves[0][0]).toMatchObject({ name: "Лужение жил" });
  expect(saves[0][1]).toEqual({ op_record_id: "o1", op_edits: [{ field: "Машина", old: "CT-53D", value: "CT-60" }] });
});

it("a refused save (someone changed the card, or no right on «Справочник») keeps the form with what was typed", async () => {
  const onSaveTemplate = vi.fn(async () => { throw new Error("Карточку операции SDR_tin изменили после того, как вы открыли правку."); });
  render(<OperationCard {...props} canEditTemplate canEditOp code="SDR_tin" name="Лужение" template={template} op={sdrRow} initialEdit onSaveTemplate={onSaveTemplate} />);

  fireEvent.change(screen.getByLabelText("Шаг 1"), { target: { value: "Облудить жилу на 2/3" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить шаблон" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("Карточку операции SDR_tin изменили после того, как вы открыли правку");
  expect(screen.getByLabelText("Шаг 1")).toHaveValue("Облудить жилу на 2/3");
  expect(onSaveTemplate).toHaveBeenCalledTimes(1);
});

it("parameters count as changed only where the technologist typed", () => {
  expect(paramsChanged({ a: "1", b: "2" }, { a: "1", b: "2" })).toBe(false);
  expect(paramsChanged({ a: "1" }, {})).toBe(false);
  expect(paramsChanged({ a: "1" }, { a: "3" })).toBe(true);
});

it("RD9: «Где используется» — ЭТК шаблона со строкой «Открыть ЭТК» и фраза, что сделает сохранение, до сохранения", async () => {
  const usage = {
    template: { id: "sdr-tin", code: "SDR_tin", title: "Лужение" },
    cards: [
      { card_id: "c1", project: "614К.1", item_index: "КБ1", product_name: "Жгут питания", status: "Выдана", revision: 2, follows: true,
        operations: [{ position: 3, label: "Лужение", follows: true }] },
      { card_id: "c2", project: "713К.4", item_index: "КБ1", product_name: "Жгут XHP", status: "Выдана", revision: 1, follows: false,
        operations: [{ position: 2, label: "Лужение", follows: false }, { position: 4, label: "Лужение", follows: false }] },
      { card_id: "c3", project: "621К.2", item_index: "КБ1", product_name: "Кабель", status: "Черновик", revision: 0, follows: true,
        operations: [{ position: 1, label: "Лужение", follows: true }] },
    ],
    issued_follow: 1, issued_edited: 1, drafts_follow: 1, auto_revision: true,
  };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (String(input) === "/api/techcards/templates/sdr-tin/usage") return json(usage);
    throw new Error(`Unexpected request: ${String(input)}`);
  });
  const { unmount } = render(<OperationCard {...props} canEditTemplate code="SDR_tin" name="Лужение" template={template} />);
  const block = await screen.findByRole("region", { name: "Где используется" });
  const effect = "Изменение дойдёт до 1 выданной ЭТК новой ревизией и обновит 1 черновик; 1 ЭТК с ручной правкой операции останется как есть.";
  expect(await within(block).findByText(effect)).toBeInTheDocument();
  const rows = within(block).getAllByRole("row").slice(1);
  expect(rows.map((row) => row.textContent)).toEqual([
    expect.stringContaining("614К.1КБ1Жгут питанияВыдана2оп. 3новая ревизия"),
    expect.stringContaining("713К.4КБ1Жгут XHPВыдана1оп. 2, оп. 4правлена вручную — останется"),
    expect.stringContaining("621К.2КБ1КабельЧерновик—оп. 1черновик обновится"),
  ]);
  expect(within(rows[0]).getByRole("link", { name: "Открыть ЭТК" })).toHaveAttribute("href", "?section=techcards&card=c1");
  // Правка: та же фраза в строке «Сохранить» — до нажатия.
  fireEvent.click(screen.getByRole("button", { name: "Править" }));
  expect(await screen.findByText(`Сохранение — в библиотеку. ${effect}`)).toBeInTheDocument();
  unmount();
});

it("RD9: без автоматических ревизий фраза честно говорит «при их пересборке»", async () => {
  const { usageEffect } = await import("./OperationUsage");
  const usage = { template: { id: "t", code: "T", title: "T" }, cards: [{ card_id: "c", project: "1", item_index: "КБ1", product_name: "", status: "Выдана", revision: 1, follows: true, operations: [] }],
    issued_follow: 2, issued_edited: 0, drafts_follow: 0, auto_revision: false };
  expect(usageEffect(usage)).toBe("Изменение дойдёт до 2 выданных ЭТК при их пересборке.");
});

it("RD9: «останется / останутся» и «собрана вручную» по числу", async () => {
  const { usageEffect } = await import("./OperationUsage");
  const base = { template: { id: "t", code: "T", title: "T" }, cards: [], cards_count: 9, issued_follow: 0, issued_edited: 1, drafts_follow: 0, auto_revision: true };
  expect(usageEffect(base)).toBe("Изменение выданных ЭТК не изменит; 1 ЭТК с ручной правкой операции останется как есть.");
  for (const n of [2, 4, 5, 11]) expect(usageEffect({ ...base, issued_edited: n })).toContain(`${n} ЭТК с ручной правкой операции останутся как есть`);
  expect(usageEffect({ ...base, issued_edited: 21 })).toContain("останется");
  expect(usageEffect({ ...base, issued_edited: 0, issued_hand_built: 2 })).toBe("Изменение выданных ЭТК не изменит; 2 ЭТК, собранных вручную, не пересобираются.");
});

it("RD9: без права на «Техкарты проектов» — фраза с числами, без таблицы и ссылок", async () => {
  const usage = { template: { id: "sdr-tin", code: "SDR_tin", title: "Лужение" }, cards: [], cards_count: 3, restricted: true,
    issued_follow: 2, issued_edited: 0, drafts_follow: 0, auto_revision: true };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    if (String(input) === "/api/techcards/templates/sdr-tin/usage") return json(usage);
    throw new Error(`Unexpected request: ${String(input)}`);
  });
  const { unmount } = render(<OperationCard {...props} canEditTemplate code="SDR_tin" name="Лужение" template={template} />);
  const block = await screen.findByRole("region", { name: "Где используется" });
  expect(await within(block).findByText("Изменение дойдёт до 2 выданных ЭТК новой ревизией.")).toBeInTheDocument();
  expect(within(block).queryByRole("table")).toBeNull();
  expect(within(block).queryByRole("link")).toBeNull();
  unmount();
});
