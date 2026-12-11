import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { Principal, ProjectTechcard } from "./api";
import { EtkSheet } from "./ProjectEtk";
import { etkParams } from "./etkDraw";
import { buildPrintDocumentHtml } from "./print";
import { etkPrintPages } from "./etkPrint";
import { etkStationDocumentHtml } from "./etkPrintStation";
import { etkSheetFullMode } from "./test/etkFullMode";

etkSheetFullMode();

const principal: Principal = { user: { id: "u", email: "t@x.ru", name: "Технолог", department: "" }, roles: [], permissions: {} };

const steps = [
  { number: "1", kind: "Операция", text: "Зачистить провод.", tolerance: "0,85–0,95 мм по ГОСТ 23587-96" },
  { number: "2", kind: "Контроль", text: "Измерить длину.", tolerance: "±2 мм" },
  { number: "3", kind: "Контроль", text: "Осмотреть.", tolerance: "IPC/WHMA-A-620F (Раздел 3)" },
  { number: "4", kind: "Операция", text: "Уложить в тару.", tolerance: "" },
  { number: "5", kind: "Контроль", text: "Испытать на разрыв.", tolerance: "Н" },
];

function card(fields: Record<string, unknown>, extra: Record<string, unknown> = {}): ProjectTechcard {
  return {
    id: "t1", version: 1, project: "999К.1", item_index: "КБ1", product_name: "Жгут", revision: 1,
    document: { kit: { part_quantity: "4" }, operations: [{
      position: 1, code: "CUT_WIRE+1crimp", type: "prsTerm", title: "Резка и опрессовка", fields,
      card: { name: "Резка", safety: "", defects: "", steps, tooling: [] }, ...extra,
    }] },
  } as unknown as ProjectTechcard;
}

beforeEach(() => {
  window.localStorage.clear();
  vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
    new Response(JSON.stringify({ items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it("steps: «№ · Описание операции · Допуск · Основание», number and reference in their own cells, marks by measurement", async () => {
  render(<EtkSheet card={card({})} principal={principal} onChange={() => undefined} />);
  const table = await screen.findByRole("table", { name: "Ход операции" });
  expect(within(table).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["№", "Описание операции", "Допуск", "Основание"]);
  const rows = Array.from(table.querySelectorAll("tbody > tr"));
  expect(rows[0].querySelector(".etk-step-tol")).toHaveTextContent("0,85–0,95 мм");
  expect(rows[0].querySelector(".etk-step-tol")).not.toHaveTextContent("ГОСТ");
  expect(rows[0].querySelector(".etk-step-ref")).toHaveTextContent("ГОСТ 23587-96");
  expect(rows[0].querySelector(".etk-step-ref")).not.toHaveTextContent("0,85");
  // Только ссылка — «Допуск» пуст.
  expect(rows[2].querySelector(".etk-step-tol")).toBeEmptyDOMElement();
  expect(rows[2].querySelector(".etk-step-ref")).toHaveTextContent("IPC/WHMA-A-620F (Раздел 3)");
  // Измеряемый контроль — красная метка «Контроль», проверка без числа — нейтральная «проверка».
  expect(within(rows[1] as HTMLElement).getByText("Контроль")).not.toHaveClass("neutral");
  expect(within(rows[2] as HTMLElement).getByText("проверка")).toHaveClass("neutral");
  expect(within(rows[2] as HTMLElement).queryByText("Контроль")).toBeNull();
  // Голая единица без числа — ни допуск, ни основание.
  expect(rows[4].querySelector(".etk-step-ref")).toBeEmptyDOMElement();
  expect(rows[4].querySelector(".etk-step-tol")).toBeEmptyDOMElement();
});

it("parameter block: groups side by side, label and value, wires as a table; no service wording", async () => {
  const fields = {
    lengthKd: "300мм", cutTolerance: "±5", applicator: "A1", crimpHeight: "", pullForce: "30",
    wires: [{ art: "ПВАМ 0,5 черный", outerDiameter: "1,6", coreDiameter: "0,81" }, { art: "ПВАМ 0,35 белый", outerDiameter: "1,4", coreDiameter: "0,64" }],
    crimpEnds: [{ ends: ["A"], art: "T-1", wire: "ПВАМ 0,5", section: "0,5 мм²", applicator: "", crimpHeight: "", pullForce: "30" },
      { ends: ["A"], art: "T-1", wire: "ПВАМ 0,35", section: "0,35 мм²", applicator: "A2", crimpHeight: "0,8", pullForce: "30" }],
  };
  const { container } = render(<EtkSheet card={card(fields)} principal={principal} onChange={() => undefined} />);
  const block = await screen.findByLabelText("Параметры операции");
  expect(within(block).getByRole("region", { name: "Сторона А" })).toHaveTextContent("Отрыв≥ 30 Н");
  expect(within(block).getByRole("region", { name: "Общие" })).toHaveTextContent("Длина реза300 мм");
  const wires = within(block).getByRole("region", { name: "Провода" });
  expect(within(wires).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Провод", "Внешний диаметр", "Диаметр жилы"]);
  expect(wires).toHaveTextContent("0,5 мм²1,6 мм0,81 мм");
  expect(container.textContent).toContain("нет в карте");
  expect(container.textContent).not.toMatch(/не задано|по умолчанию|уточнить|Длина по КД/);
});

it("one wording for the same card on screen (full mode), params and both prints: «нет в карте» / «типовое»", async () => {
  const fixture = card({ lengthKd: "300мм", crimpEnds: [{ ends: ["A"], art: "T-1", applicator: "", crimpHeight: "", pullForce: "" }] },
    { type: "solder", code: "SOLDER_x", title: "Пайка", fields: { lengthKd: "300мм", crimpEnds: [{ ends: ["A"], art: "T-1", applicator: "", crimpHeight: "", pullForce: "" }] } });
  const { container } = render(<EtkSheet card={fixture} principal={principal} onChange={() => undefined} />);
  await screen.findByLabelText("Параметры операции");
  const full = buildPrintDocumentHtml("ТК", etkPrintPages(fixture, []));
  const sheets = etkStationDocumentHtml("ТК", fixture, {});
  for (const text of [container.textContent ?? "", full, sheets]) expect(text).not.toMatch(/не задано|по умолчанию|уточнить|Длина по КД/);
  expect(full).toContain("нет в карте");
  expect(sheets).toContain("нет в карте");
  // Значение ERP вместо карты — «типовое» в тексте параметров.
  expect(etkParams({ type: "solder", fields: {}, side: "A" }).sides.flatMap((side) => side.items).map((item) => item[1]).join(" ")).not.toContain("по умолчанию");
});
