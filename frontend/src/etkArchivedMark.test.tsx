import { render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Principal, ProjectTechcard } from "./api";
import { EtkSheet } from "./ProjectEtk";
import { etkPrintPages } from "./etkPrint";
import { etkStationDocumentHtml } from "./etkPrintStation";
import { isArchivedOperation } from "./archivedRefs";
import { EtkOperationStation } from "./EtkOperationStation";
import { etkSheetFullMode } from "./test/etkFullMode";

etkSheetFullMode();

/* «В архив» (#1501, OPS-PICK): операция выданной ЭТК, чья карта ушла в архив, остаётся в ЭТК со своим временем, но лист и
   печать говорят рядом с ней «операция в архиве», а не показывают её обычной строкой. */

const principal = { user: { id: "u", email: "t@x.ru", name: "Технолог", department: "" }, roles: [], permissions: { techcards: "view" } } as unknown as Principal;
const op = (position: number, code: string, title: string) => ({
  position, code, connector: "1", side: "", type: "cutWire", title, template_id: code.toLowerCase(),
  card: { name: title, safety: "", defects: "", steps: [{ number: "1", kind: "Операция", text: "Сделать", tolerance: "" }], tooling: [] },
  components: [], semis: [], result: [], time: [],
});
const card = { id: "t", version: 3, project: "900К.1", item_index: "КБ1", product_name: "Жгут Пример", revision: 1, status: "Выдана",
  manual_operation_keys: [], document: { kit: { part_quantity: "10" },
    operations: [op(1, "SDR_GX12", "Пайка разъёма X1"), op(2, "SDR_GX16", "Пайка разъёма X2")] } } as unknown as ProjectTechcard;

afterEach(() => vi.restoreAllMocks());

it("код операции сравнивается с архивом без регистра, без «| название» и пометки стороны", () => {
  const codes = new Set(["sdr_gx12"]);
  expect(isArchivedOperation({ code: "SDR_GX12" }, codes)).toBe(true);
  expect(isArchivedOperation({ code: "SDR_GX12 (А)" }, codes)).toBe(true);
  expect(isArchivedOperation({ code: "SDR_GX16" }, codes)).toBe(false);
  expect(isArchivedOperation({}, codes)).toBe(false);
});

it("лист ЭТК помечает операцию в архиве, другие — нет", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => new Response(JSON.stringify(
    String(input).includes("/operations/archived") ? { codes: ["sdr_gx12"] } : { items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
  render(<EtkSheet card={card} principal={principal} onChange={() => undefined} />);
  const marks = await screen.findAllByText(/операция в архиве/);
  expect(marks).toHaveLength(1);
  expect(marks[0].closest("article")?.textContent).toMatch(/Пайка разъёма X1/);
});

it("нет прав или связи — лист без пометки, без ошибки", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify({ detail: "нет прав" }), { status: 403, headers: { "Content-Type": "application/json" } }));
  render(<EtkSheet card={card} principal={principal} onChange={() => undefined} />);
  expect(await screen.findAllByText(/Пайка разъёма X1/)).not.toHaveLength(0);
  expect(screen.queryByText(/операция в архиве/)).not.toBeInTheDocument();
});

it("печать: в маршруте и в заголовке листа операции, и на листе операции у стола", () => {
  const archived = new Set(["sdr_gx12"]);
  const pages = etkPrintPages(card, [], {}, null, null, null, archived);
  expect(pages.find((p) => p.title.startsWith("Операция 1."))?.title).toMatch(/\(операция в архиве\)$/);
  expect(pages.find((p) => p.title.startsWith("Операция 2."))?.title).not.toMatch(/архив/);
  const route = JSON.stringify(pages[0].blocks);
  expect(route).toMatch(/Пайка разъёма X1[^"]*\(операция в архиве\)/);
  expect(etkPrintPages(card, [], {}).map((p) => p.title).join(" ")).not.toMatch(/архив/);
  const html = etkStationDocumentHtml("Листы", card, { archived });
  expect(html.match(/операция в архиве/g)).toHaveLength(1);
});

it("«У станка»: та же пометка рядом с номером операции", () => {
  const ops = (card.document as { operations: Array<Record<string, unknown>> }).operations;
  const { rerender } = render(<EtkOperationStation operation={ops[0]} allOps={ops} document={card.document as Record<string, unknown>} number={1} total={2} archived />);
  expect(screen.getByText("операция в архиве")).toBeInTheDocument();
  rerender(<EtkOperationStation operation={ops[1]} allOps={ops} document={card.document as Record<string, unknown>} number={2} total={2} />);
  expect(screen.queryByText("операция в архиве")).not.toBeInTheDocument();
});
