import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ProjectsTable, tcIssued, tcState } from "./ProjectsTable";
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
