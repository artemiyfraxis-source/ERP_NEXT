import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ShopWorkloadView, lateText } from "./ShopWorkload";
import type { ShopWorkload, WorkloadProject } from "./api";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

// The picked site lives in the address (`?site=`, SHELL-21): without resetting it a test starts on the site the previous one picked.
afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); window.history.replaceState({}, "", "/"); });

function project(overrides: Partial<WorkloadProject>): WorkloadProject {
  return {
    project: "713К.4", customer: "ООО «ТСР»", deadline: "2026-11-10", hours: 40, by_site: { "ЦАР": 40 },
    by_kind: { "Обжим": 30, "Монтаж": 10 }, ready: "2026-11-05", status: "в срок", slack_days: 5, order: 1,
    kbs: [{ index: "КБ1", name: "Жгут НВ4", run: 500, done: 0, done_source: "", remaining: 500, hours: 40, unit_hours: 0.08,
      site: "ЦАР", site_note: "", by_kind: { "Обжим": 30, "Монтаж": 10 } }],
    ...overrides,
  };
}

const DATA: ShopWorkload = {
  today: "2026-10-29", horizon_to: "2027-01-28", shift_hours: 7, sites: ["ЦАР", "ЖУК"], unassigned: "Не распределено",
  shop: "Весь цех", kinds: ["Обжим", "Монтаж"], people: { "ЦАР": 4, "ЖУК": 2 },
  projects: [
    project({}),
    project({ project: "776К.1", customer: "ООО «ЯНДЕКС»", deadline: "2026-10-26", hours: 300, by_site: { "ЖУК": 300 },
      ready: "2026-11-20", status: "не успевает", slack_days: -25, order: 2 }),
  ],
  weeks: [{ start: "2026-10-26", end: "2026-11-01", sites: {
    "ЦАР": { capacity: 140, demand: 40, planned: 40, kinds: { "Обжим": 30, "Монтаж": 10 } },
    "ЖУК": { capacity: 70, demand: 300, planned: 70, kinds: { "Обжим": 300 } },
  } }],
  bottlenecks: [{ site: "ЖУК", start: "2026-10-26", demand: 300, capacity: 70, kinds: [["Обжим", 300]] }],
  no_run: [],
};

it("shows the projects with their remaining hours, forecast and status, the late count and the week strip", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json(DATA));
  render(<ShopWorkloadView />);
  expect(await screen.findByText("713К.4")).toBeInTheDocument();
  expect(screen.getByText("776К.1")).toBeInTheDocument();
  expect(screen.getAllByText("не успевает").length).toBeGreaterThan(0);
  expect(screen.getByText(/не успевают: 1/)).toBeInTheDocument();
  // the week strip: ЖУК is overloaded (300 h needed against 70 h)
  expect(screen.getByText("300/70 ч · 429 %")).toBeInTheDocument();
  expect(screen.getByText(/Узкие места/)).toBeInTheDocument();
});

it("filters by site", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json(DATA));
  render(<ShopWorkloadView />);
  await screen.findByText("713К.4");
  fireEvent.click(screen.getByRole("radio", { name: "ЦАР" }));
  expect(screen.getByText("713К.4")).toBeInTheDocument();
  expect(screen.queryByText("776К.1")).toBeNull();
});

it("keeps the picked site in the address and reopens it after F5 (SHELL-21)", async () => {
  window.history.replaceState({}, "", "/?section=prodplan");
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json(DATA));
  const first = render(<ShopWorkloadView />);
  await screen.findByText("713К.4");
  fireEvent.click(screen.getByRole("radio", { name: "ЖУК" }));
  expect(new URLSearchParams(window.location.search).get("site")).toBe("ЖУК");
  first.unmount();

  render(<ShopWorkloadView />);
  await screen.findByText("776К.1");
  expect(screen.getByRole("radio", { name: "ЖУК" })).toHaveAttribute("aria-checked", "true");
  expect(screen.queryByText("713К.4")).toBeNull();
  fireEvent.click(screen.getByRole("radio", { name: "Все участки" }));
  expect(window.location.search).toBe("?section=prodplan");
  window.history.replaceState({}, "", "/");
});

it("names the sheet's projects without hours and counts the ETK projects outside the registry, marked (F17)", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({
    ...DATA, projects: [...DATA.projects, project({ project: "716К.1", outside_registry: true, hours: 12.5, order: 3 })],
    no_etk: ["621К.2"], outside: [{ project: "716К.1", hours: 12.5 }, { project: "717К.1", hours: 0, unknown_operations: 2 }],
  }));
  render(<ShopWorkloadView />);
  await screen.findByText("713К.4");
  fireEvent.click(screen.getByRole("button", { name: "Без ЭТК: 1 проект → показать" }));
  expect(screen.getByRole("list", { name: "Проекты без выданной ЭТК" })).toHaveTextContent("621К.2");
  expect(screen.getByText(/Нет в реестре «Проекты»/)).toHaveTextContent("часы по выданной ЭТК в расчёте: 716К.1 (12,5 ч), 717К.1 (норма не задана)");
  // Строка проекта вне реестра — в таблице и в сводке, с пометкой.
  const stray = screen.getAllByRole("row").find((row) => row.textContent?.includes("716К.1"))!;
  expect(stray).toHaveTextContent("нет в реестре");
  expect(document.querySelector(".wl-summary")).toHaveTextContent("в 3 проектах");
});

it("counts the summary and the week strip by the picked site (F12)", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({
    ...DATA, unassigned: "не распределено",
    weeks: [{ ...DATA.weeks[0], sites: { ...DATA.weeks[0].sites,
      "не распределено": { capacity: 0, demand: 20, planned: 20, kinds: {} },
      "Весь цех": { capacity: 210, demand: 340, planned: 110, kinds: {} } } }],
  }));
  render(<ShopWorkloadView />);
  await screen.findByText("713К.4");
  const summary = () => document.querySelector(".wl-summary")!;
  const strip = () => Array.from(document.querySelectorAll(".wl-strip tbody th")).map((head) => head.textContent);
  expect(summary()).toHaveTextContent("осталось 340 ч в 2 проектах");
  expect(summary()).toHaveTextContent("не успевают: 1");
  expect(strip()).toEqual(["Весь цех", "ЦАР · 4 чел.", "ЖУК · 2 чел.", "Не распределено · свободная мощность цеха"]);

  fireEvent.click(screen.getByRole("radio", { name: "ЦАР" }));
  expect(summary()).toHaveTextContent("ЦАР: на 29.10.2026 · осталось 40 ч в 1 проекте");
  expect(summary()).not.toHaveTextContent("не успевают");
  expect(summary()).toHaveTextContent("ЦАР 4 чел.");
  expect(strip()).toEqual(["ЦАР · 4 чел."]);

  // «Не распределено» — своя строка: его спрос против свободной мощности участков (а не полоса «Весь цех»):
  // ЦАР 140 − 40 = 100 ч свободно, ЖУК перегружен (300 при 70) — свободного нет; 20 ч из 100 — 20 %.
  fireEvent.click(screen.getByRole("radio", { name: "Не распределено" }));
  expect(strip()).toEqual(["Не распределено · свободная мощность цеха"]);
  expect(screen.getByLabelText(/^не распределено, неделя/)).toHaveTextContent("20/100 ч · 20 %");
});

it("an empty chip filter says so and does not claim the work is done (PP-15)", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json(DATA));
  render(<ShopWorkloadView />);
  await screen.findByText("713К.4");
  fireEvent.click(screen.getByRole("button", { name: /^Без срока/ }));
  expect(screen.getByText(/В этом отборе проектов нет/)).toBeInTheDocument();
  expect(screen.queryByText(/Работы по выданным ЭТК не осталось/)).toBeNull();
});

it("marks incomplete norms next to «не успевает» for a past deadline (PP-13)", async () => {
  const late = project({ project: "708К.1", deadline: "2026-11-04", hours: 5, unknown_operations: 2, ready: null, status: "не успевает" });
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ ...DATA, projects: [late] }));
  render(<ShopWorkloadView />);
  const row = (await screen.findAllByRole("row")).find((item) => item.textContent?.includes("708К.1"))!;
  expect(row).toHaveTextContent("не успевает");
  expect(row).toHaveTextContent("нормы неполные");
});

it("shows hours next to the percent, and the rows add up to the shop row exactly", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({
    ...DATA,
    weeks: [{ start: "2026-10-26", end: "2026-11-01", sites: {
      "ЦАР": { capacity: 140, demand: 40.4, planned: 40, kinds: {} },
      "ЖУК": { capacity: 70, demand: 59.4, planned: 70, kinds: {} },
      "Не распределено": { capacity: 30, demand: 0.4, planned: 0.4, kinds: {} },
      "Весь цех": { capacity: 210, demand: 100.2, planned: 110, kinds: {} },
    } }],
  }));
  render(<ShopWorkloadView />);
  await screen.findByText("713К.4");
  const cells = Array.from(document.querySelectorAll(".wl-strip tbody tr")).map((row) => row.querySelector(".wl-pct")!.textContent!);
  expect(cells).toEqual(["100,2/210 ч · 48 %", "40,4/140 ч · 29 %", "59,4/70 ч · 85 %", "0,4/110 ч · 0 %"]);
  const demand = cells.map((text) => Number(text.split("/")[0].replace(",", ".")));
  expect(demand[1] + demand[2] + demand[3]).toBeCloseTo(demand[0], 5);
});

it("explains the late projects when the week strip has no overload (F12)", () => {
  expect(lateText(0, 0)).toBe("");
  expect(lateText(5, 5)).toBe("не успевают 5 проектов — срок уже прошёл");
  expect(lateText(2, 1)).toBe("не успевают 2 проекта — у 1 срок уже прошёл, у остальных готовность по прогнозу позже срока");
  expect(lateText(1, 0)).toBe("не успевают 1 проект — готовность по прогнозу позже срока");
});

it("says what went wrong when the server fails", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ detail: "нет доступа" }, 403));
  render(<ShopWorkloadView />);
  expect(await screen.findByRole("alert")).toBeInTheDocument();
});

it("shows an incomplete workload as a lower bound and keeps unknown-only KBs visible", async () => {
  const unknown = project({ hours: 0, unknown_operations: 1, by_site: {}, ready: null, status: "неполные нормы" });
  unknown.kbs[0] = { ...unknown.kbs[0], hours: 0, unit_hours: 0, unknown_operations: 1 };
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ ...DATA, projects: [unknown] }));
  render(<ShopWorkloadView />);
  await screen.findByText("713К.4");
  expect(screen.getByText(/Норма времени не задана: 1 оп./)).toHaveTextContent("Часы и прогноз рассчитаны только по известным нормам");
  expect(screen.getByText("не задана норма")).toBeInTheDocument();
  expect(screen.queryByText(/позже 28.01.2027/)).not.toBeInTheDocument();
  expect(screen.getAllByText("≥ 0").length).toBeGreaterThan(0);
  fireEvent.click(screen.getByRole("radio", { name: "ЦАР" }));
  expect(screen.getByText("713К.4")).toBeInTheDocument();
  fireEvent.click(screen.getByText("713К.4"));
  expect(screen.getByRole("table", { name: "КБ проекта 713К.4" })).toHaveTextContent("≥ 0");
});

it("folds the projects without ETK into one chip; each number opens its project (critique P10)", async () => {
  const numbers = Array.from({ length: 49 }, (_, index) => `${600 + index}К.1`);
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ ...DATA, no_etk: numbers }));
  const openProject = vi.fn();
  render(<ShopWorkloadView openProject={openProject} />);
  const chip = await screen.findByRole("button", { name: "Без ЭТК: 49 проектов → показать" });
  expect(screen.queryByText("600К.1")).toBeNull();
  expect(chip).toHaveAttribute("aria-expanded", "false");
  fireEvent.click(chip);
  expect(screen.getByRole("button", { name: "Без ЭТК: 49 проектов → скрыть" })).toHaveAttribute("aria-expanded", "true");
  fireEvent.click(screen.getByRole("button", { name: "648К.1" }));
  expect(openProject).toHaveBeenCalledWith("648К.1");
});

it("without access to «Проекты» the numbers stay text; no `no_etk` in the answer — no chip (critique P10)", async () => {
  const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async () => json({ ...DATA, no_etk: ["621К.2"] }));
  const first = render(<ShopWorkloadView />);
  fireEvent.click(await screen.findByRole("button", { name: /Без ЭТК/ }));
  expect(screen.getByText("621К.2")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "621К.2" })).toBeNull();
  first.unmount();

  fetch.mockImplementation(async () => json(DATA));
  render(<ShopWorkloadView />);
  await screen.findByText("713К.4");
  expect(screen.queryByRole("button", { name: /Без ЭТК/ })).toBeNull();
});

it("a failed count shows the error with «Повторить», not an empty shop (critique P2)", async () => {
  let down = true;
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => {
    if (down) throw new TypeError("Failed to fetch");
    return json(DATA);
  });
  render(<ShopWorkloadView />);
  expect(screen.getByRole("status", { name: "Загрузка…" })).toBeInTheDocument();
  expect(await screen.findByRole("alert")).toHaveTextContent("Нет связи с ERP");
  expect(screen.queryByText(/Работы по выданным ЭТК не осталось/)).toBeNull();
  down = false;
  fireEvent.click(screen.getByRole("button", { name: "Повторить" }));
  expect(await screen.findByText("713К.4")).toBeInTheDocument();
});
