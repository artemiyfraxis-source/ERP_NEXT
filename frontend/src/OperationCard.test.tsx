import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { OperationCardDetail, TechOperationRecord } from "./api";
import { OperationCard, paramsChanged, renamedFields } from "./OperationCard";

/* Карточка операции (обход 08.12, полоса TCT-1): погонная длина с запятой, шапка «по длине провода», оборудование из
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

it("tct-07/08: a «Погонная» card says «по длине провода», hides the stale times and reads L with a comma", () => {
  const { container } = render(<OperationCard {...props} code="CUT_WIRE+2crimp" name="Автомат резка + опрессовка" op={crimp} />);

  expect(within(container.querySelector(".tr-head") as HTMLElement).getByText("по длине провода")).toBeInTheDocument();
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
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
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
  expect(confirm).toHaveBeenCalledWith("Выйти без сохранения? Изменённые параметры операции пропадут.");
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

it("tct-02 + version: a renamed card checks its version first, renames the БД.ОП row, then saves the template", async () => {
  const calls: Array<{ method: string; path: string; body: unknown }> = [];
  const templateSaves: unknown[] = [];
  const saved: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    const method = init?.method ?? "GET";
    calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : null });
    if (path === "/api/techcards/templates/sdr-tin") return json(template);
    if (path.startsWith("/api/references/tech-operations/o1") && method === "PATCH") return json(sdrRow);
    throw new Error(`Unexpected request: ${method} ${path}`);
  });
  render(<OperationCard {...props} canEditTemplate canEditOp code="SDR_tin" name="Лужение" template={template} op={sdrRow} initialEdit
    onSaveTemplate={async (draft) => { templateSaves.push(draft); }} onSaved={(code) => saved.push(code)} />);

  fireEvent.change(screen.getByLabelText("Наименование операции"), { target: { value: "Лужение жил" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));

  await waitFor(() => expect(saved).toEqual(["SDR_tin"]));
  expect(calls.map((call) => `${call.method} ${call.path.split("?")[0]}`)).toEqual(["GET /api/techcards/templates/sdr-tin", "PATCH /api/references/tech-operations/o1"]);
  expect((calls[1].body as { edits: unknown[] }).edits).toEqual([
    { field: "opName", old: "Лужение", value: "Лужение жил" }, { field: "Название", old: "Лужение", value: "Лужение жил" },
  ]);
  expect(templateSaves).toMatchObject([{ name: "Лужение жил" }]);
});

it("a card changed by someone else since the form opened is not written — the form keeps what was typed", async () => {
  const writes: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (init?.method && init.method !== "GET") writes.push(`${init.method} ${path}`);
    if (path === "/api/techcards/templates/sdr-tin") return json({ ...template, version: "v2" });
    throw new Error(`Unexpected request: ${path}`);
  });
  const onSaveTemplate = vi.fn(async () => undefined);
  render(<OperationCard {...props} canEditTemplate canEditOp code="SDR_tin" name="Лужение" template={template} op={sdrRow} initialEdit onSaveTemplate={onSaveTemplate} />);

  fireEvent.change(screen.getByLabelText("Шаг 1"), { target: { value: "Облудить жилу на 2/3" } });
  fireEvent.click(screen.getByRole("button", { name: "Сохранить" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("Карточку операции изменили после того, как вы открыли правку");
  expect(screen.getByLabelText("Шаг 1")).toHaveValue("Облудить жилу на 2/3");
  expect(writes).toEqual([]);
  expect(onSaveTemplate).not.toHaveBeenCalled();
});

it("parameters count as changed only where the technologist typed; a rename goes into the БД.ОП name fields the row has", () => {
  expect(paramsChanged({ a: "1", b: "2" }, { a: "1", b: "2" })).toBe(false);
  expect(paramsChanged({ a: "1" }, {})).toBe(false);
  expect(paramsChanged({ a: "1" }, { a: "3" })).toBe(true);
  expect(renamedFields({ opName: "А", x: "1" }, { opName: "А", x: "2" }, "Б")).toEqual({ opName: "Б", x: "2" });
});
