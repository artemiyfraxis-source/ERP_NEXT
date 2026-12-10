import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ProjectNowTab } from "./ProjectNowTab";
import type { ProjectNow } from "./projectsApi";

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

const kb = (over: Record<string, unknown> = {}) => ({
  index: "КБ2", name: "Жгут питания блока Molex 12P", run: "40", kit: "набрана", kit_request: "REQ.26.0000004",
  in_work: "0", task_id: "t2", tasks: 1, defects: 1, accepted: "40", waiting_pack: "5", packed: "15", sent: "20", ...over,
});

const now = (over: Partial<ProjectNow> = {}): ProjectNow => ({
  project: "614К.1", customer: "ООО «Стойка-Про»", deadline: "2027-01-02", work_days_left: 16, burning: false, next_step: "Изготовить 100 шт", next_place: "shop", ordered: "140", made: "40", shipped: "20",
  blocker_text: "", kit_eta: "2026-12-29", terminal: false, rights: { work: true, quality: true, shipping: true, kitting: true },
  kbs: [kb({ index: "КБ1", name: "Жгут питания стойки", run: "100", in_work: "100", task_id: "t1", defects: 0, accepted: "0", waiting_pack: "0", packed: "0", sent: "0" }), kb()],
  ...over,
});

const shipment = (id: string, status: string, picked: string, extra: Record<string, unknown> = {}) => ({
  id, number: `ОТГ-${id}`, version: 1, created_at: "2026-12-01T10:00:00", status, customer: "ООО «Стойка-Про»", receiver: "", shipping_point: "",
  contact: "", phone: "", terms: null, carrier: "СДЭК", deadline: null, upd_type: "ЭДО", upd_number: "", upd_date: null, upd_url: "", pl_number: `PL614К.1-${id}`,
  dn_number: "", track_number: "", packed_at: null, shipped_at: null, manager: "", note: "", tk_note: "", places: 1, weight: "", boxes: [],
  lines: [{ id: `l${id}`, good_id: "g2", project: "614К.1", item_index: "КБ2", article: "", name: "Жгут", requested: picked, picked, shortage: "0", unit: "шт", grn: null }],
  inherited: [], missing_data: [], missing_ship: [], ...extra,
});

describe("ProjectNowTab", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.history.replaceState({}, "", "/?section=projects&project=614К.1");
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = decodeURIComponent(String(input));
      if (url === "/api/shipping/intake") return json({ rows: [] });
      if (url.startsWith("/api/shipping/shipments")) return json({ shipments: [shipment("1", "Отгружена", "20", { shipped_at: "2026-12-08", track_number: "СДЭК-1048822031", upd_number: "УПД-0614/1" }), shipment("2", "Упакована", "15")] });
      if (url.startsWith("/api/shipping/project-addressees")) return json({ addressees: [] });
      return json({});
    }));
  });

  it("shows a row per КБ with numbers that lead where they come from", async () => {
    render(<ProjectNowTab now={now()} canManage permitPacking={vi.fn()} refreshKey={0} />);
    const table = screen.getByRole("table", { name: "Где сейчас по КБ" });
    const row = within(table).getByText("КБ2").closest("tr")!;
    expect(row).toHaveTextContent("набрана");
    fireEvent.click(within(row).getByRole("button", { name: "1" }));
    expect(window.location.search).toBe(`?section=quality&project=${encodeURIComponent("614К.1")}`);
    const first = within(table).getByText("КБ1").closest("tr")!;
    fireEvent.click(within(first).getByRole("button", { name: "100" }));
    expect(window.location.search).toBe("?section=production&task=t1");
    // «Отгружено» КБ2 — одна отправка: ссылка ведёт прямо в её окно на доске.
    await screen.findByText("PL614К.1-1");
    fireEvent.click(within(row).getByRole("button", { name: "20" }));
    expect(window.location.search).toBe("?section=intake&shipment=1");
    // Ноль — не ссылка.
    expect(within(first).queryByRole("button", { name: "0" })).toBeNull();
    // «На ГП» — доска приёмки, суженная до проекта.
    fireEvent.click(within(row).getByRole("button", { name: "40" }));
    expect(window.location.search).toBe(`?section=intake&q=${encodeURIComponent("614К.1")}`);
  });

  it("says a kit with a closed remainder is not issued, with the board's word", () => {
    render(<ProjectNowTab now={now({ kbs: [kb({ kit: "остаток закрыт", kit_note: "Комплект выдан не полностью — остаток закрыт" })] })} canManage permitPacking={vi.fn()} refreshKey={0} />);
    const chip = screen.getByText("остаток закрыт");
    expect(chip.closest("[title]")?.getAttribute("title")).toBe("Комплект выдан не полностью — остаток закрыт · Заявка REQ.26.0000004");
  });

  it("lets a manual «КБ набрана» win in the row and keeps the closed remainder in the tooltip", () => {
    render(<ProjectNowTab now={now({ kbs: [kb({ kit: "набрана · отмечено вручную", kit_note: "Комплект выдан не полностью — остаток закрыт" })] })} canManage permitPacking={vi.fn()} refreshKey={0} />);
    const chip = screen.getByText("набрана · отмечено вручную");
    expect(chip.closest("[title]")?.getAttribute("title")).toBe("Комплект выдан не полностью — остаток закрыт · Заявка REQ.26.0000004");
  });

  it("lists the project's shipments with track and УПД", async () => {
    render(<ProjectNowTab now={now()} canManage permitPacking={vi.fn()} refreshKey={0} />);
    const block = await screen.findByRole("region", { name: "Отгрузки проекта" });
    const sent = (await within(block).findByText("PL614К.1-1")).closest("tr")!;
    expect(sent).toHaveTextContent("08.12.2026");
    expect(sent).toHaveTextContent("СДЭК-1048822031");
    expect(sent).toHaveTextContent("№ УПД-0614/1");
    expect(within(block).getByText("PL614К.1-2").closest("tr")).toHaveTextContent("Упакована");
  });

  it("hides the columns of sections the reader cannot open and says so", () => {
    const limited = now({
      rights: { work: false, quality: false, shipping: false, kitting: true },
      kbs: [kb({ in_work: null, task_id: null, defects: null, accepted: null, waiting_pack: null, packed: null, sent: null })],
    });
    render(<ProjectNowTab now={limited} canManage={false} permitPacking={vi.fn()} refreshKey={0} />);
    const table = screen.getByRole("table", { name: "Где сейчас по КБ" });
    expect(within(table).queryByRole("columnheader", { name: "Брак" })).toBeNull();
    expect(within(table).queryByRole("columnheader", { name: "Отгружено" })).toBeNull();
    expect(within(table).getByRole("columnheader", { name: "Комплектация" })).toBeTruthy();
    expect(screen.getByText(/«ОТК», «Приёмка с производства» вам не открыты/)).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Отгрузки проекта" })).toBeNull();
    expect(fetch).not.toHaveBeenCalled();
  });
});
