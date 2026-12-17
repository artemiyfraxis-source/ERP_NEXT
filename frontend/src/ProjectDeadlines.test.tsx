import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Principal } from "./api";
import { ProjectDeadlines, shortReason, signedDays } from "./ProjectDeadlines";
import type { DeadlineRow } from "./projectDeadlinesApi";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => { vi.restoreAllMocks(); window.history.replaceState({}, "", "/"); });

const planner: Principal = {
  user: { id: "p1", name: "Планировщик", email: "p@example.test", department: "Производство" },
  roles: ["staff"], access_level: "staff",
  permissions: { production: "edit", projects: "view", fulfillment: "edit" },
} as unknown as Principal;

function row(overrides: Partial<DeadlineRow>): DeadlineRow {
  return { project: "801К.1", customer: "Заказчик", deadline: "2026-12-23", work_days_left: 9, ready: "2026-12-12", planned_finish: null, state: "в срок",
    no_forecast: "", slack_days: 7, hours: 12, stage: "В работе", unassigned: 0, step: "Изготовить 40 шт", owner: "цех", place: "plan",
    burning: false, can: true, ...overrides };
}

const rows = [
  row({ project: "716К.1", state: "не успевает", deadline: "2026-12-11", ready: "2026-12-15", slack_days: -2, planned_finish: "2026-12-29", step: "Распределить 7 ПФ", owner: "мастер",
    work_days_left: 1, burning: true }),
  row({ project: "802К.1", state: "нет прогноза", ready: null, slack_days: null, no_forecast: "ЭТК не выдана — часов работы нет",
    step: "Выпустить ТК", owner: "технолог", place: "techcards", can: false }),
  row({ project: "715К.1", state: "риск", deadline: "2026-12-21", ready: "2026-12-18", slack_days: 1, work_days_left: 7 }),
  row({ project: "708К.2", deadline: "2027-01-15", step: "Набрать комплект", owner: "склад", place: "kitting" }),
];

it("lists projects with forecast, signed slack in working days, the holding step, whose it is and where to act", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ today: "2026-12-10", rows }));
  const openPlan = vi.fn();
  render(<ProjectDeadlines principal={planner} openPlan={openPlan} />);

  const table = await screen.findByRole("region", { name: "Сроки проектов" });
  const late = within(table).getByText("716К.1").closest("tr")!;
  expect(within(late).getByText("не успевает")).toBeInTheDocument();
  expect(within(late).getByText("−2")).toHaveClass("tone-danger");
  expect(within(late).getByText("15.12")).toBeInTheDocument();
  expect(within(late).getByText("мастер")).toBeInTheDocument();
  expect(within(late).getByText("+1")).toHaveClass("tone-danger");  // горит — правило «Проектов»
  fireEvent.click(within(late).getByRole("button", { name: "Распределить…" }));
  expect(openPlan).toHaveBeenCalledWith("716К.1");

  const bare = within(table).getByText("802К.1").closest("tr")!;
  // Причина — коротко в ячейке, полностью в подсказке; план виден рядом с прогнозом.
  expect(within(bare).getByText("ЭТК не выдана")).toHaveAttribute("title", "ЭТК не выдана — часов работы нет");
  expect(within(late).getByText("29.12")).toBeInTheDocument();
  // Шаг не его — текстом, кто делает.
  expect(within(bare).queryByRole("button", { name: "Выпустить ТК…" })).toBeNull();
  expect(within(bare).getByText("делает технолог")).toBeInTheDocument();

  // Цвет запаса — по слову состояния: «+1» при «риск» — жёлтый.
  const risk = within(table).getByText("715К.1").closest("tr")!;
  expect(within(risk).getByText("+1")).toHaveClass("tone-warn");

  const next = within(table).getByText("708К.2").closest("tr")!;
  expect(within(next).getByText("15.01.2027")).toBeInTheDocument();  // другой год — с годом
  fireEvent.click(within(next).getByRole("button", { name: "Набрать комплект…" }));
  expect(new URLSearchParams(window.location.search).get("section")).toBe("kitting");
  expect(new URLSearchParams(window.location.search).get("q")).toBe("708К.2");
});

it("reads once on open and again only by «Обновить»", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ today: "2026-12-10", rows }));
  render(<ProjectDeadlines principal={planner} openPlan={vi.fn()} />);
  await screen.findByRole("region", { name: "Сроки проектов" });
  expect(fetch).toHaveBeenCalledTimes(1);

  fireEvent.click(screen.getByRole("button", { name: "Обновить" }));
  await screen.findByRole("button", { name: "Обновить" });
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("says how many ПФ are not distributed instead of a forecast", () => {
  expect(shortReason("не распределено 2 ПФ")).toBe("не распределено 2 ПФ");
  expect(shortReason("нормы времени не заданы: 3 оп.")).toBe("нормы не заданы");
});

it("signs working days", () => {
  expect([signedDays(4), signedDays(-3), signedDays(0), signedDays(null)]).toEqual(["+4", "−3", "0", ""]);
});
