import { render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Principal, ProjectTechcard } from "./api";
import { EtkSheet } from "./ProjectEtk";

/* Блок «Комплект ТД» на экране ЭТК: после «Выдать ЭТК» (новая ревизия карты) он перечитывается сам — автоматический
   выпуск виден без повторного открытия карты. */

const principal = { user: { id: "u", email: "t@x.ru", name: "Технолог", department: "" }, roles: [], permissions: { techcards: "view" } } as unknown as Principal;

function card(issued: boolean): ProjectTechcard {
  return { id: "t", version: issued ? 4 : 3, project: "621К.2", item_index: "КБ1", product_name: "Жгут", revision: issued ? 1 : 0,
    status: issued ? "Выдана" : "Черновик", issued_at: issued ? "2026-12-10T09:00:00" : null, manual_operation_keys: [], review_note: null,
    document: { kit: { part_quantity: "10" }, operations: [{ position: 1, code: "CUT_WIRE", connector: "1", side: "", type: "cutWire",
      title: "Резка", template_id: "cut-wire", card: { name: "Резка", safety: "", defects: "", steps: [], tooling: [] },
      components: [], semis: [], result: [], time: [] }] } } as unknown as ProjectTechcard;
}

const activeIssue = {
  id: "i1", version: 3, project_card_id: "t", change_no: 0, status: "active", status_label: "действует", etk_revision: 1,
  current_etk_revision: 1, has_changes: false, sequence_no: 5, org_code: "ЮТНВ", method_code: "85", litera: "",
  designations: { vtd: "ЮТНВ.40185.00005", mk: "", ke: "", ok: "", ok_tk: "", vm: "", vo: "" },
  signatories: {}, notice_no: "", reason: "", workshop: "Цех электромонтажа", site: "ЦАР",
  created_at: "2026-12-10T09:00:00", created_by: "система", approved_at: "2026-12-10T09:00:00", annulled_at: null,
};

afterEach(() => vi.restoreAllMocks());

it("the TD kit block reloads after the ETK is issued", async () => {
  let issued = false;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    const body = path.endsWith("/td-kit") ? { etk_issued: issued, etk_revision: issued ? 1 : 0, issues: issued ? [activeIssue] : [] }
      : path.endsWith("/normcontrol") ? { findings: [] } : { items: [] };
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
  const view = render(<EtkSheet card={card(false)} principal={principal} onChange={() => undefined} />);
  expect(await screen.findByText(/сначала «Выдать ЭТК»/)).toBeInTheDocument();

  issued = true; // «Выдать ЭТК» вернул выданную карту: экран получает её через onChange
  view.rerender(<EtkSheet card={card(true)} principal={principal} onChange={() => undefined} />);

  expect(await screen.findByText("ЮТНВ.40185.00005")).toBeInTheDocument();
  expect(screen.queryByText(/сначала «Выдать ЭТК»/)).toBeNull();
});
