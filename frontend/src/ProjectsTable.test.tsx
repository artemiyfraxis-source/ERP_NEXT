import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ProjectsTable, tcIssued, tcState, workOver } from "./ProjectsTable";
import type { ProjectRow } from "./projectsApi";

const kb = (index: string, tc: boolean) => ({ index, status: "Новый", manual: false, tc, kit: false, skipped: [], review: null });
const row = (patch: Partial<ProjectRow> = {}): ProjectRow => ({
  project: "713К.4", customer: "АО Заказчик", calc_source: "", updated_at: "2026-12-17T09:00:00", updated_by: "", assemblies: 2, lines: 4,
  kbs: ["КБ1", "КБ2"], status: "Новый", kb_stages: [kb("КБ1", false), kb("КБ2", false)], blocker: "", ...patch,
} as ProjectRow);

afterEach(() => { cleanup(); localStorage.clear(); vi.unstubAllGlobals(); });

it("shows the manual «ТК готова» next to the real «нет» and keeps the filter on the same signal as the column", () => {
  const manual = row({ tc_ready: true, tc_manual: "да" });
  expect(tcState(manual).text).toBe("нет · вручную «готова»");
  expect(tcState(manual).title).toContain("отмечено вручную: ТК готова");
  expect(tcIssued(manual)).toBe(false);
  expect(tcState(row()).text).toBe("нет");
  const issued = row({ kb_stages: [kb("КБ1", true), kb("КБ2", true)] });
  expect(tcIssued(issued)).toBe(true);
});

const list = { items: [row({ blocker: "ОЖИД КОМПЛ", blocker_text: "Ждем приезда запчастей", next_step: "Выпустить ТК" })], statuses: [], stages: ["Новый"], terminals: [], blockers: [] };
const principal = { permissions: { projects: "view" } } as never;

const KEY = "erp-table:projects-table";
it("«Дальше» stands right after «Этап»; a person's own order and widths stay his", () => {
  const seen = (saved?: object) => {
    cleanup(); localStorage.clear();
    if (saved) localStorage.setItem(KEY, JSON.stringify(saved));
    return headers(1366).filter(Boolean);
  };
  // Таблицу открывали, но не переставляли: сохранены скрытые колонки, порядка нет — новый порядок виден и здесь.
  const known = ["project", "customer", "status", "tc", "kit", "deadline", "left", "made", "shipped", "blocker", "blocker_text", "next", "updated"];
  for (const saved of [undefined, { hidden: ["kit", "shipped", "blocker_text", "updated"], known, sort: null, preset: "Открытые" }]) {
    expect(seen(saved)).toEqual(["Проект", "Заказчик", "Этап", "Дальше", "ТК", "Дедлайн", "Осталось", "Сделано, шт", "Блокер"].map((title) => expect.stringContaining(title)));
  }
  const own = seen({ hidden: ["kit", "shipped", "blocker_text", "updated"], known, order: known, widths: { next: 320 } });
  expect(own.at(-1)).toContain("Дальше");
  expect(JSON.parse(localStorage.getItem(KEY)!)).toMatchObject({ order: known, widths: { next: 320 } });
});

it("a shipped project stays in «Открытые» until closed, but nothing is asked of it: like on the home page", () => {
  const shipped = row({ status: "Готово", ordered: "70", shipped: "70", burning: false, deadline: null });
  for (const value of [{ ...shipped, work_over: true }, shipped, row({ status: "Отгружено" }), row({ terminal: true })]) expect(workOver(value as ProjectRow)).toBe(true);
  expect(workOver(row({ ordered: "70", shipped: "69" }))).toBe(false);
  render(<ProjectsTable list={{ ...list, items: [{ ...shipped, work_over: true }] } as never} canEdit={false} open={vi.fn()} changed={vi.fn()} principal={principal} />);
  for (const [chip, count] of [["Открытые", 1], ["Горят", 0], ["Без техкарты", 0], ["ТК не проверены", 0], ["Ждут комплект", 0], ["Без срока", 0], ["Закрытые", 0]] as const) {
    expect(screen.getByRole("button", { name: `${chip} · ${count}` })).toBeInTheDocument();
  }
});

it("two steps of different people stand together, each with its own link; the search finds both", () => {
  const technologist = { roles: [], permissions: { projects: "view", tcgen: "edit" } } as never;
  const both = row({ next_step: "Отправить на комплектацию · Выпустить ТК", next_place: "send", next_steps: [{ step: "Отправить на комплектацию", place: "send" }, { step: "Выпустить ТК", place: "tc" }] });
  render(<ProjectsTable list={{ ...list, items: [both] } as never} canEdit={false} open={vi.fn()} changed={vi.fn()} principal={technologist} />);
  expect(screen.getByRole("button", { name: "Выпустить ТК" }).closest("td")).toHaveTextContent("Отправить на комплектацию · Выпустить ТК");
  fireEvent.change(screen.getByLabelText(/Поиск проекта/), { target: { value: "Выпустить ТК" } });
  expect(screen.getByRole("button", { name: "Выпустить ТК" })).toBeInTheDocument();
});

it("a step done in the card itself is plain text: the row opens the card", () => {
  const next = (next_step: string, next_place: string) => ({ ...list, items: [row({ next_step, next_place })] });
  for (const [step, place] of [["Закрыть проект", "close"], ["Отправить на комплектацию", "send"], ["Заявка на отгрузку", "ship"]]) {
    render(<ProjectsTable list={next(step, place) as never} canEdit={false} open={vi.fn()} changed={vi.fn()} principal={principal} />);
    expect(screen.getByText(step)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: step })).toBeNull();
    cleanup();
  }
});

function headers(width: number) {
  vi.stubGlobal("innerWidth", width);
  render(<ProjectsTable list={list as never} canEdit={false} open={vi.fn()} changed={vi.fn()} principal={principal} />);
  return [...document.querySelectorAll("th")].map((th) => th.textContent ?? "");
}

it("at 1536 px «Комплект» and «Отгружено» are off by default, «Дальше» stays; at 1920 px they are on", () => {
  const narrow = headers(1536).join("|");
  expect(narrow).not.toContain("Комплект");
  expect(narrow).not.toContain("Отгружено");
  expect(narrow).toContain("Дальше");
  cleanup(); localStorage.clear();
  const wide = headers(1920).join("|");
  expect(wide).toContain("Комплект");
  expect(wide).toContain("Отгружено");
});
