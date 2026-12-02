import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ProductionRegistry, periodText } from "./ProductionRegistry";
import type { RegistryPage, RegistryRow } from "./productionRegistryApi";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

afterEach(() => vi.restoreAllMocks());

const ACCEPTED: RegistryRow = {
  serial_id: "s1", factory_number: "FRX.591К.3.КБ1.1", position: 1, project: "591К.3", item: "КБ1", name: "Кабель ВЧ RG-316",
  task_id: "t1", task_number: "ПЗ-000123", etk_revision: 4, status: "Принято ОТК", date: "2026-12-01",
  vswr: { max_vswr: 1.27, max_vswr_mhz: 2400, norm: 1.3, verdict: "pass", verdict_name: "Годно", loss_db: 0.62, loss_norm_db: 2.4,
    loss_verdict: "pass", loss_verdict_name: "Годно", measured_at: "2026-12-01T09:00:00+03:00" },
  qc: { state: "accepted", state_name: "Годен", decided_at: "2026-12-01T10:00:00+03:00", inspector: "Иванова А. А.", defect_number: null },
  passport: { version: 1, issued_at: "2026-12-01T10:01:00+03:00", pdf_url: "/api/production/vswr/tasks/t1/serials/1/passport.pdf", public_url: "https://erp.example/p/x?k=1" },
  box: { number: "К-15", code: null },
  goods: { grn: "ГП.26.0001", state: "На складе ГП", accepted: 5, sent: 0, location: "" },
};
const IN_WORK: RegistryRow = { ...ACCEPTED, serial_id: "s2", factory_number: null, position: 2, status: "В работе", date: "2026-11-30",
  vswr: null, qc: null, passport: null, box: null, goods: null };

function page(rows: RegistryRow[], total = rows.length): RegistryPage {
  return { rows, total, offset: 0, limit: 200, projects: ["591К.3", "713К.4"],
    counts: { "В работе": 1, "Принято ОТК": 1, "Сдано на ГП": 0, "Брак": 0, "На доработке": 0 } };
}

it("shows one dense row per item: number, project, КБ, status, VSWR, ОТК decision, passport, box and goods", async () => {
  const calls: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    calls.push(String(input));
    return json(page([ACCEPTED, IN_WORK]));
  });
  render(<ProductionRegistry />);
  const row = (await screen.findByText("FRX.591К.3.КБ1.1")).closest("tr")!;
  for (const text of ["591К.3", "КБ1", "ПЗ-000123", "ред. 4", "Принято ОТК", "1,27", "≤ 1,3", "Годно", "0,62",
    "01.12.2026", "Иванова А. А.", "К-15", "На складе ГП"]) expect(row).toHaveTextContent(text);
  expect(within(row).getByRole("link", { name: "PDF" })).toHaveAttribute("href", ACCEPTED.passport!.pdf_url);
  expect(screen.getByText("№ 2 · не выдан")).toBeInTheDocument();
  expect(screen.getByText("за всё время")).toBeInTheDocument();
  expect(screen.getByRole("tab", { name: /Принято ОТК/ })).toHaveTextContent("1");
  expect(calls[0]).toBe("/api/production/registry?limit=200");
});

it("asks the server for the status, project, period and search the user picks", async () => {
  const calls: string[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    calls.push(decodeURIComponent(String(input)));
    return json(page([ACCEPTED]));
  });
  render(<ProductionRegistry />);
  await screen.findByText("FRX.591К.3.КБ1.1");
  fireEvent.click(screen.getByRole("tab", { name: /Принято ОТК/ }));
  await waitFor(() => expect(calls.at(-1)).toContain("status=Принято+ОТК"));
  fireEvent.change(screen.getByLabelText("Проект"), { target: { value: "713К.4" } });
  await waitFor(() => expect(calls.at(-1)).toContain("project=713К.4"));
  fireEvent.change(screen.getByLabelText("Период с"), { target: { value: "2026-11-01" } });
  await waitFor(() => expect(calls.at(-1)).toContain("date_from=2026-11-01"));
  expect(screen.getByText("с 01.11.2026")).toBeInTheDocument();
  const search = screen.getByRole("searchbox", { name: "Поиск" });
  fireEvent.change(search, { target: { value: "КБ1.1" } });
  fireEvent.click(screen.getByRole("button", { name: "Найти" }));
  await waitFor(() => expect(calls.at(-1)).toContain("q=КБ1.1"));
});

it("tells the period in words", () => {
  expect(periodText("", "")).toBe("за всё время");
  expect(periodText("2026-11-01", "2026-11-30")).toBe("01.11.2026 — 30.11.2026");
  expect(periodText("", "2026-11-30")).toBe("по 30.11.2026");
});

it("says the registry did not load instead of hanging", async () => {
  vi.spyOn(globalThis, "fetch").mockResolvedValue(json({ detail: "Недостаточно прав для раздела" }, 403));
  render(<ProductionRegistry />);
  expect(await screen.findByRole("alert")).toHaveTextContent(/Недостаточно прав|Реестр изделий не загрузился/);
});
