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
  return { project: "801К.1", customer: "Заказчик", deadline: "2026-12-23", work_days_left: 9, ready: "2026-12-12", planned_finish: null, ready_lower_bound: false, slack_basis: "прогноз", state: "в срок",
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

it("names both parallel steps, each with its owner and only the button the viewer may press", async () => {
  const both = row({ project: "717К.1", step: "Отправить на комплектацию · Выпустить ТК", owner: "менеджер, технолог", place: "project", can: false, steps: [
    { step: "Отправить на комплектацию", owner: "менеджер", place: "project", can: false }, { step: "Выпустить ТК", owner: "технолог", place: "techcards", can: true }] });
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ today: "2026-12-10", rows: [both] }));
  render(<ProjectDeadlines principal={{ ...planner, permissions: { ...planner.permissions, techcards: "edit" } } as Principal} openPlan={vi.fn()} />);
  const tr = within(await screen.findByRole("region", { name: "Сроки проектов" })).getByText("717К.1").closest("tr")!;
  expect(within(tr).getByText("менеджер, технолог")).toBeInTheDocument();
  expect(within(tr).getByText("Отправить на комплектацию").parentElement).toHaveTextContent("делает менеджер");
  fireEvent.click(within(within(tr).getByText("Выпустить ТК").parentElement!).getByRole("button", { name: "Выпустить ТК…" }));
  expect(new URLSearchParams(window.location.search).get("section")).toBe("techcards");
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

it("shows a lower bound, an overdue plan and the button inside the step cell", async () => {
  const more = [
    row({ project: "713К.10", state: "не успевает", deadline: "2026-12-01", ready: "2026-12-10", ready_lower_bound: true, slack_days: -7,
      no_forecast: "ещё не распределено 44 ПФ", planned_finish: "2026-12-08", step: "Распределить 44 ПФ", owner: "мастер", work_days_left: -7, burning: true }),
  ];
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ today: "2026-12-10", rows: more }));
  render(<ProjectDeadlines principal={planner} openPlan={vi.fn()} />);
  const table = await screen.findByRole("region", { name: "Сроки проектов" });
  const late = within(table).getByText("713К.10").closest("tr")!;
  expect(within(late).getByText("не раньше 10.12")).toHaveAttribute("title", "ещё не распределено 44 ПФ");
  expect(within(late).getByText("08.12")).toHaveClass("tone-danger");
  expect(within(late).getByText("08.12")).toHaveAttribute("title", "План просрочен, переставьте");
  expect(within(late).getByText("Распределить 44 ПФ").parentElement).toContainElement(within(late).getByRole("button", { name: "Распределить…" }));
});

it("keeps the reason of an overdue project without a forecast and explains it in the tooltip", async () => {
  const late = row({ project: "663К.3", state: "не успевает", deadline: "2026-09-01", ready: null, slack_days: -72, work_days_left: -72,
    no_forecast: "ЭТК не выдана — часов работы нет", step: "Выпустить ТК", owner: "технолог", place: "techcards", can: false, burning: true });
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ today: "2026-12-10", rows: [late] }));
  render(<ProjectDeadlines principal={planner} openPlan={vi.fn()} />);
  const table = await screen.findByRole("region", { name: "Сроки проектов" });
  const tr = within(table).getByText("663К.3").closest("tr")!;
  expect(within(tr).getByText("не успевает")).toBeInTheDocument();
  expect(within(tr).getByText("ЭТК не выдана")).toHaveAttribute("title", "срок прошёл, прогноза нет: ЭТК не выдана — часов работы нет");
  fireEvent.click(within(table).getByRole("button", { name: /Не успевают/ }));
  expect(within(table).getByText("663К.3")).toBeInTheDocument();
});

it("says how many ПФ are not distributed instead of a forecast", () => {
  expect(shortReason("не распределено 2 ПФ")).toBe("не распределено 2 ПФ");
  expect(shortReason("нормы времени не заданы: 3 оп.")).toBe("нормы не заданы");
});

it("signs working days", () => {
  expect([signedDays(4), signedDays(-3), signedDays(0), signedDays(null)]).toEqual(["+4", "−3", "0", ""]);
});
