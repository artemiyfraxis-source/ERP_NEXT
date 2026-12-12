import { render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { EtkSheet, etkBuildWarnings, etkRevisionLine } from "./ProjectEtk";
import { etkToleranceLabel } from "./etkOperation";
import { formatDuration, formatTimeBasis, formatTimeTotal } from "./etkRoute";
import type { Principal, ProjectTechcard } from "./api";
import { etkSheetFullMode } from "./test/etkFullMode";

// Эти тесты проверяют карточку операции «Полного по СТО»; «У станка» — EtkOperationStation.test.tsx.
etkSheetFullMode();

/* ЭТК-VIS-1 (11.12): время часами и минутами, «Основание» вместо «Допуск», служебные коды, дата ревизии, дубль предупреждений. */

const technologist: Principal = {
  user: { id: "30000000-0000-0000-0000-000000000001", email: "t@example.test", name: "Орлова", department: "ТО" },
  roles: ["tech_lead"], access_level: "tech_lead", permissions: { techcards: "edit", erptctpl: "edit" },
};
const NORM = "Операция 2 (PRS_TERMINAL_auto): нет нормы терминала SXH-001T-P0.6 для провода 0.5";
const TIME = "Операция 3: нет времени";

const card: ProjectTechcard = {
  id: "40000000-0000-0000-0000-000000000009", version: 4, project: "614К.1", item_index: "КБ2", product_name: "Жгут",
  source_calculation: "", deadline: null, status: "Выдана", revision: 35, manual_operation_keys: [],
  created_at: "2026-10-16T14:45:00+03:00", updated_at: "2026-12-05T10:00:00+03:00", issued_at: "2026-10-16T14:45:00+03:00",
  document: {
    kit: { project: "614К.1", index: "КБ2", name: "Жгут" },
    operations: [{
      position: 1, code: "CUT_WIRE+2crimp", side: "", connector: "1", type: "cutWire", title: "Резка", card_source: "template",
      time: [{ name: "Жгут", norm: "47,67" }], result: [{ name: "Жгут", norm: "1", unit: "шт" }],
      card: { name: "Резка", safety: "", defects: "", steps: [{ number: "1", kind: "Контроль", text: "Проверить", tolerance: "Допуск: ГОСТ Р 72182.2-2025, п. 5.5.1" }], tooling: [] },
    }],
    warnings: [NORM, TIME], accepted_warnings: [{ key: TIME, text: TIME, reason: "так надо", by: "Анна", at: "" }],
  },
};

function mockApi(revisions: unknown[] = []) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const items = String(input).endsWith("/revisions") ? revisions : [];
    return new Response(JSON.stringify({ items }), { status: 200, headers: { "Content-Type": "application/json" } });
  });
}
afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

it("formats a duration without decimal minutes", () => {
  expect(formatDuration(0)).toBe("0 мин");
  expect(formatDuration(0.5)).toBe("30 с");
  expect(formatDuration(9.99)).toBe("9 мин 59 с");
  expect(formatDuration(12.13)).toBe("12 мин");
  expect(formatDuration(47.67)).toBe("48 мин");
  expect(formatDuration(60)).toBe("1 ч");
  expect(formatDuration(616.67)).toBe("10 ч 17 мин");
  expect(formatDuration(9.999)).toBe("10 мин");  // секунды округлились до 10 минут — без «9 мин 60 с»
  expect(formatTimeBasis(616.67, 0, { after: "на партию" })).toBe("10 ч 17 мин на партию");
  expect(formatTimeBasis(12.13, 0, { before: "на изделие" })).toBe("на изделие 12 мин");
  expect(formatTimeTotal(25, 2)).toBe("≥ 25 мин, не задано у 2 операций");
});

it("labels a reference as «Основание» and a numeric value as «Допуск»", () => {
  for (const text of ["ГОСТ Р 72182.2-2025, п. 5.5.1", "по КД", "по ДИ", "прил. 3", "табл. 5", "п. 7.2.1", "СТО 12.34", "Допуск по КД",
    "пример допусков — ГОСТ Р 72182.2-2025, табл. 5 (п. 7.2.1)"]) expect(etkToleranceLabel(text), text).toBe("Основание");
  for (const text of ["±3 мм", "19,6 (А) / 29,4 (В) Н", "2–3 мм", "≤ 2,0 сек", "± 0,1"]) expect(etkToleranceLabel(text), text).toBe("Допуск");
});

it("builds the head line with the date of the current revision and the first issue", () => {
  const stamp = (value: string | null | undefined) => `«${value}»`;
  expect(etkRevisionLine(card, [{ revision: 35, occurred_at: "2026-12-05T09:00:00+03:00" }], stamp))
    .toBe("ревизия 35 от «2026-12-05T09:00:00+03:00» · первый выпуск 16.10.2026");
  expect(etkRevisionLine(card, [], stamp)).toBe("ревизия 35 от «2026-12-05T10:00:00+03:00» · первый выпуск 16.10.2026");
  expect(etkRevisionLine({ ...card, revision: 1 }, [], stamp)).toBe("ревизия 1 от «2026-12-05T10:00:00+03:00»");
});

it("lists in «Предупреждения сборки» only what the banner does not carry", () => {
  expect(etkBuildWarnings(card.document, false)).toEqual([NORM, TIME]);
  expect(etkBuildWarnings(card.document, true)).toEqual([`${TIME} — принято: так надо`]);
  expect(etkBuildWarnings({ ...card.document, accepted_warnings: [] }, true)).toEqual([]);
});

it("shows the sheet without service codes, in hours, with «Основание» and one copy of the warning", async () => {
  mockApi([{ id: "r35", revision: 35, reason: "правка", occurred_at: "2026-12-05T09:00:00+03:00", actor_name: "Орлова", diff: {} }]);
  const { container } = render(<EtkSheet card={card} principal={technologist} onChange={vi.fn()} />);
  expect(await screen.findByText(/ревизия 35 от 05\.12/)).toHaveTextContent("первый выпуск 16.10.2026");
  expect(screen.queryByText(/выдана 16/)).not.toBeInTheDocument();
  const line = screen.getByText("операция 1 из 1");
  expect(line).toHaveAttribute("title", "CUT_WIRE+2crimp");
  expect(line.closest("small")).not.toHaveTextContent("CUT_WIRE");
  expect(container).not.toHaveTextContent("по шаблону");
  expect(container).toHaveTextContent("48 мин");
  expect(container).not.toHaveTextContent("47,67");
  // Ссылка на норму — в своей колонке «Основание», а не в колонке «Допуск».
  const steps = within(container.querySelector(".etk-steps") as HTMLElement);
  expect(steps.getByRole("columnheader", { name: "Норма (ссылка)" })).toBeInTheDocument();
  expect(container.querySelector(".etk-step-ref")).toHaveTextContent("ГОСТ Р 72182.2-2025");
  expect(container.querySelector(".etk-step-tol")).toHaveTextContent(/^—$/);
  // плашка несёт непринятое, блок — только принятое
  expect(screen.getByText("Есть непринятые предупреждения: 1.").closest(".etk-open-warnings")).toHaveTextContent("Нет нормы обжима");
  const block = container.querySelector(".etk-warnings") as HTMLElement;
  expect(block).toHaveTextContent("Принятые предупреждения сборки · 1");
  expect(block).toHaveTextContent("принято: так надо");
});

it("prints the date of the current revision in the cover subtitle", async () => {
  const { etkPrintPages } = await import("./etkPrint");
  const journal = [{ id: "r35", revision: 35, occurred_at: "2026-12-05T09:00:00+03:00", reason: "правка", actor_name: "Орлова", diff: {} }] as never;
  const cover = etkPrintPages(card, journal, {})[0];
  expect(cover.subtitle).toMatch(/ревизия 35 от 05\.12\.2026/);
  expect(etkPrintPages({ ...card, status: "Черновик" }, [], {})[0].subtitle).toMatch(/ревизия 35$/);
});
