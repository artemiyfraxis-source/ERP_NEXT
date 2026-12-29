import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { TcGenerator } from "./TcGenerator";
import type { KitsetBom, ProjectTechcard } from "./api";
import { runBatch, type BatchRefs } from "./tcGenBatch";
import { pressBuild } from "./test/pressBuild";

const card: ProjectTechcard = {
  id: "40000000-0000-0000-0000-000000000001", version: 1, project: "P-100", item_index: "КБ1", product_name: "Жгут XHP 150мм",
  source_calculation: "", deadline: null, status: "Черновик", revision: 0, document: null, manual_operation_keys: [],
  created_at: "2026-09-23T10:00:00+02:00", updated_at: "2026-09-23T10:00:00+02:00", issued_at: null,
};

const refs: BatchRefs = {
  templates: [
    { id: "cut", title: "CUT_WIRE_auto | Резка", category: "Резка" },
    { id: "prs", title: "PRS_TERMINAL_2.50 | Опрессовка терминалов", category: "Опрессовка терминалов" },
    { id: "ins", title: "INS_terminal_2.50 | Монтаж терминалов", category: "Монтаж терминалов" },
  ],
  op: [{ opNumber: "CUT_WIRE_auto", opName: "Резка", tOp: "12", tPrep: "60", tMachine: "3" }],
  ter: [{ id: "t1", fields: { terArticle: "SXH-001T-P0.6", terLPlus: "5", terStep: "2.50", terApplicator: "S12" } }],
  coax: [], kab_coax: [],
  wire_dia: [{ AWG: "26", "ГОСТ": "0,12", "Ø жилы": "0,41", UL1061: "—", "МГТФ": "0,9" }],
};

const kit: KitsetBom = {
  project: "P-100", index: "КБ1", name: "Жгут XHP 150мм", run: "10", part_qty: "10",
  calc_source: "https://docs.google.com/spreadsheets/d/calc/edit",
  components: [
    { id: "kit-0", kd: "", type: "Провод", name: "МГТФ 0,12", art: "МГТФ 0,12", qty: "0.3" },
    { id: "kit-1", kd: "", type: "Терминал", name: "Контакт XH", art: "SXH-001T-P0.6", qty: "4" },
    { id: "kit-2", kd: "", type: "Соед", name: "Колодка XH 2", art: "XHP-2", qty: "2" },
  ],
  calc_ops: [],
};

function json(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

afterEach(() => vi.restoreAllMocks());

it("gives the same config as opening the generator and pressing «Создать»", async () => {
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: refs.templates });
    if (path.startsWith("/api/references/tech-operations?")) {
      const tab = new URLSearchParams(path.split("?")[1]).get("tab") as keyof BatchRefs;
      const rows = tab === "ter" ? refs.ter : ((refs[tab] || []) as Array<Record<string, string>>).map((fields, i) => ({ id: `${tab}${i}`, fields }));
      return json({ metadata: null, columns: [], records: rows.map((row) => ({ tab, display_text: "", source_sheet: "", ...row })) });
    }
    if (path === "/api/references/wire-dia") {
      return json({ columns: [], series: [], records: refs.wire_dia.map((fields, i) => ({ id: `wire-dia-${i}`, display_text: "", source_sheet: "", fields })) });
    }
    if (path === "/api/references/technology/resolve-terminal") return json({ applicator: "S12", crimp_height: "", pull_force: "", by_section: [] });
    throw new Error(`Unexpected request: ${path}`);
  });
  const onBuild = vi.fn();
  render(<TcGenerator card={card} busy={false} onBuild={onBuild} onDiscard={vi.fn()} kit={kit} />);
  expect((await screen.findAllByText("Резка — МГТФ 0,12"))[0]).toBeInTheDocument();
  vi.spyOn(window, "confirm").mockReturnValue(true);
  pressBuild();
  await waitFor(() => expect(onBuild).toHaveBeenCalled());

  const [batch] = runBatch({ refs, items: [{ key: "1", bom: kit }] }).items;
  expect(batch.error).toBe("");
  // Снимок формы (gen_state) есть только у сборки из формы; пакетная сборка его не пишет.
  const { gen_state: _snapshot, ...built } = onBuild.mock.calls[0][0] as Record<string, unknown>;
  expect(batch.config).toEqual(built);
  expect((batch.config?.ops as Array<{ templateId: string }>).map((op) => op.templateId)).toEqual(["cut", "prs", "ins", "prs", "ins"]);
});

it("reports what the form would refuse instead of building", () => {
  const empty = { ...kit, components: [] };
  const broken = { ...kit, components: null as unknown as KitsetBom["components"] };
  const { items } = runBatch({ refs, items: [{ key: "a", bom: empty }, { key: "b", bom: broken }] });
  expect(items[0]).toEqual({ key: "a", config: null, error: "Выберите шаблон хотя бы для одной операции.", warnings: [] });
  expect(items[1].config).toBeNull();
  expect(items[1].error).toMatch(/^генератор не справился: /);
});

it("batch: an archived operation is never chosen for a new card; a card that already has it keeps it", () => {
  const archivedRefs: BatchRefs = { ...refs, archived: { templateIds: ["cut"], codes: ["cut_wire_auto"] } };
  const plain = runBatch({ refs, items: [{ key: "1", bom: kit }] }).items[0];
  const fresh = runBatch({ refs: archivedRefs, items: [{ key: "1", bom: kit, kept: null }] }).items[0];
  const holder = runBatch({ refs: archivedRefs, items: [{ key: "1", bom: kit, kept: { codes: ["cut_wire_auto"], ids: [], undecided: false } }] }).items[0];

  const ids = (item: typeof plain) => ((item.config?.ops as Array<{ templateId: string }> | undefined) ?? []).map((op) => op.templateId);
  expect(ids(plain)).toContain("cut");
  expect(ids(fresh)).not.toContain("cut");
  expect(holder.config).toEqual(plain.config);
  // an operation without code and template id warns, but opens no archived operation to the card
  const unsure = runBatch({ refs: archivedRefs, items: [{ key: "1", bom: kit, kept: { codes: [], ids: [], undecided: true } }] }).items[0];
  expect(ids(unsure)).not.toContain("cut");
  expect(unsure.warnings.join(" ")).toContain("с архивом она не сопоставляется");
});

it("a live terminal and its archived twin under one key: the live row is taken; rows without any mark give the first one, as before, and never none", () => {
  const twin = (terArticle: string, terLPlus: string, archived?: boolean): BatchRefs["ter"][number] => ({ id: terArticle, fields: { terArticle, terLPlus, terStep: "2.50", terApplicator: "S12" }, ...(archived === undefined ? {} : { archived }) });
  const typed: KitsetBom = { ...kit, components: kit.components.map((c) => (c.id === "kit-1" ? { ...c, art: "SCZH 003T-P0.5" } : c)) };
  const length = (...ter: BatchRefs["ter"]) => { const [made] = runBatch({ refs: { ...refs, ter }, items: [{ key: "1", bom: typed }] }).items; return [made.error, (made.config!.wires as Array<{ length: number }>)[0].length]; };
  const live = twin("SCZH-003T-P0.5", "5"), dash = "SCZH–003T-P0.5";
  expect([length(live, twin(dash, "9", true)), length(twin(dash, "9", true), live)]).toEqual([["", 160], ["", 160]]);
  expect([length(live, twin(dash, "9")), length(twin(dash, "9"), live)]).toEqual([["", 160], ["", 168]]);
  // Архивные известны, а действующих две — чья нужна, не сказать: ни одной, и форма говорит об этом строкой «Проверки».
  expect(length(live, twin(dash, "9"), twin("X-1", "1", true))).toEqual(["", 150]);
});
