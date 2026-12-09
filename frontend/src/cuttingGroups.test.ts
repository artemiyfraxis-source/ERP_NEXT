import { describe, expect, it } from "vitest";
import { batchItems, batchLines, cuttingLook, machineGood, taskRange, type CuttingLine, cuttingProjects, cuttingRows, labelTotals, sharesText, tubeProjectHint, tubeTotals, type CuttingGroup, type CuttingMember, type MarkingProgress } from "./cuttingGroups";

const member = (index: number, extra: Partial<CuttingMember> = {}): CuttingMember => ({
  id: `m${index}`, task_id: `t${index}`, operation_id: `o${index}`, task_version: 1, task_number: `ПЗ-${index}`, project: "708К.",
  item: `КБ${index + 1}`, name: `Кабель ${index + 1}`, position: index, assembly_quantity: 15, blank_quantity: "15", operation_quantity: "15",
  cables_per_assembly: 1, cut_length_mm: null, labels: [], good: "0", defects: "0", membership_state: "active", state: "assigned",
  operator_ids: [], planned_start: null, planned_finish: null, norm_seconds: 0, boxes: [], etk_url: "", ...extra,
});
const tube = (material: string, length_mm: string | number, quantity: string | number) => ({ material, length_mm, quantity });
const text = (value: string) => value.replaceAll(" ", " ");

describe("tubeTotals", () => {
  it("sums the same material and length over КБ: 20 + 30 pieces of 15 mm are one row of 50", () => {
    const { rows, missing } = tubeTotals([member(0, { tubes: [tube("ТУТ 2:1 Ø6", "15", 20)] }), member(1, { tubes: [tube("ТУТ 2:1 Ø6", 15, "30")] })]);
    expect(rows.map(({ material, length, quantity }) => [material, length, quantity])).toEqual([["ТУТ 2:1 Ø6", 15, 50]]);
    expect(missing).toEqual([]);
  });

  it("keeps another length or another article separate and orders by material, then length", () => {
    const { rows } = tubeTotals([
      member(0, { tubes: [tube("ТУТ 2:1 Ø6", "30", 10), tube("ТУТ 2:1 Ø6", "15,0", 20)] }),
      member(1, { tubes: [tube("ТТК 12/4", "15", 5), tube("ТУТ 2:1 Ø6", "15", 30)] }),
    ]);
    expect(rows.map(({ material, length, quantity }) => [material, length, quantity])).toEqual([
      ["ТТК 12/4", 15, 5], ["ТУТ 2:1 Ø6", 15, 50], ["ТУТ 2:1 Ø6", 30, 10]]);
  });

  it("8 КБ: the face has one row per material × length, never one per КБ", () => {
    const rows = Array.from({ length: 8 }, (_, index) => member(index, { tubes: [tube("ТУТ 2:1 Ø3", 35, 30), tube("ТУТ 2:1 Ø3", 55, 15)] }));
    expect(tubeTotals(rows).rows.map((row) => row.quantity)).toEqual([240, 120]);
  });

  it("names КБ without tube data or with a broken quantity instead of counting them as zero", () => {
    const { rows, missing } = tubeTotals([member(0, { tubes: [tube("ТУТ", 15, 10)] }), member(1), member(2, { tubes: [] }),
      member(3, { tubes: [tube("ТУТ", 15, "много")] })]);
    expect(rows.map((row) => row.quantity)).toEqual([10]);
    expect(missing).toEqual(["КБ2", "КБ3", "КБ4"]);
  });
});

describe("project split hint", () => {
  it("stays empty for one project", () => {
    const rows = [member(0, { tubes: [tube("ТУТ", 15, 20)] }), member(1, { tubes: [tube("ТУТ", 15, 30)] })];
    expect(tubeProjectHint(rows, tubeTotals(rows).rows)).toEqual([]);
  });

  it("one tube size: pieces per project in the summary unit", () => {
    const rows = [member(0, { tubes: [tube("ТУТ", 15, 20)] }), member(1, { project: "709К.", tubes: [tube("ТУТ", 15, 30)] }),
      member(2, { tubes: [tube("ТУТ", 15, 30)] })];
    expect(cuttingProjects(rows)).toEqual(["708К.", "709К."]);
    expect(tubeProjectHint(rows, tubeTotals(rows).rows).map(text)).toEqual(["708К.: 50 шт; 709К.: 30 шт"]);
  });

  it("several sizes: the hint names the material and length of each cut", () => {
    const rows = [member(0, { tubes: [tube("ТУТ", 15, 20), tube("ТУТ", 30, 4)] }), member(1, { project: "709К.", tubes: [tube("ТУТ", 15, 30)] })];
    expect(tubeProjectHint(rows, tubeTotals(rows).rows).map(text)).toEqual([
      "ТУТ · 15 мм — 708К.: 20 шт; 709К.: 30 шт", "ТУТ · 30 мм — 708К.: 4 шт"]);
  });
});

describe("labelTotals", () => {
  const row = (task_id: string, total: number, printed: number) => ({ task_id, task_number: "", item: "", quantity: 15,
    printed: 0, remaining: 15, remaining_labels: total - printed, total_labels: total, printed_labels: printed });
  const progress = (rows: MarkingProgress["rows"]): MarkingProgress => ({ rows, printed: 0, remaining: 0, remaining_labels: 0 });

  it("28 КБ: label pieces in all, printed and left over the shown КБ", () => {
    const members = Array.from({ length: 28 }, (_, index) => member(index));
    const answer = progress(members.map((item, index) => row(item.task_id, 45, index < 10 ? 45 : 3)));
    expect(labelTotals(members, answer)).toMatchObject({ total: 1260, printed: 450 + 18 * 3, remaining: 18 * 42 });
  });

  it("counts only shown КБ (partial view, split or cancelled members) and each task once", () => {
    const group = { rows: [member(0), member(1, { membership_state: "split" }), member(2, { membership_state: "cancelled" }), member(3)] } as CuttingGroup;
    const shown = cuttingRows(group);
    const answer = progress([row("t0", 30, 10), row("t1", 300, 0), row("t2", 300, 0), row("t3", 30, 0), row("t9", 999, 0)]);
    expect(labelTotals([...shown, shown[0]], answer)).toMatchObject({ total: 60, printed: 10, remaining: 50 });
  });

  it("unknown, never zero: no progress, a missing КБ row, or an older server without label counts", () => {
    expect(labelTotals([member(0)], null)).toBeNull();
    expect(labelTotals([member(0), member(1)], progress([row("t0", 30, 0)]))).toBeNull();
    const old = { task_id: "t0", task_number: "", item: "", quantity: 15, printed: 0, remaining: 15, remaining_labels: 45 };
    expect(labelTotals([member(0)], progress([old]))).toBeNull();
  });

  it("splits what is left by project", () => {
    const members = [member(0), member(1, { project: "709К." }), member(2)];
    const totals = labelTotals(members, progress([row("t0", 45, 15), row("t1", 45, 15), row("t2", 30, 10)]))!;
    expect(text(sharesText(totals.projects))).toBe("708К.: 50 шт; 709К.: 30 шт");
  });
});

const line = (item: string, key: string, extra: Partial<CuttingLine> = {}): CuttingLine => ({
  member_id: `m-${item}`, task_id: `t-${item}`, task_number: `ПЗ-${item}`, item, item_name: "Жгут", key, kind: "cut",
  setup_key: "a", setup_change: false, setup_text: "", art: "HB4 0,75", name: "белый", length_mm: 220,
  strip_a: { length_mm: 6, mode: "full" }, strip_b: { length_mm: 6, mode: "full" }, text: "", place: "",
  plan: 4, done: 0, left: 4, warnings: [], ...extra,
});

describe("combined group lines", () => {
  const lines = [
    line("КБ4", "1:0", { setup_change: true, setup_text: "Заправьте HB4 0,75 белый", plan: 4, done: 4, left: 0 }),
    line("КБ9", "1:0", { plan: 4 }),
    line("КБ12", "2:0", { setup_change: true, setup_text: "Заправьте HB4 0,75 синий", plan: 8 }),
  ];

  it("looks like a batch for recipe version 3 whatever the kind", () => {
    expect(cuttingLook({ recipe_version: 3, kind: "labels", rows: [] } as unknown as CuttingGroup)).toBe("batch");
    expect(cuttingLook({ recipe_version: 2, kind: "labels", rows: [] } as unknown as CuttingGroup)).toBe("labels");
  });

  it("flattens member lines in member order when the group has no flat list, and drops cancelled КБ", () => {
    const group = { recipe_version: 3, rows: [member(0, { lines: [lines[0]].map((l) => ({ ...l, member_id: "m0" })) }),
      member(1, { membership_state: "cancelled", lines: [{ ...lines[1], member_id: "m1" }] })] } as unknown as CuttingGroup;
    expect(batchLines(group).map((l) => l.item)).toEqual(["КБ4"]);
    const flat = { ...group, lines: [{ ...lines[1], member_id: "m0" }, { ...lines[0], member_id: "m0" }] } as CuttingGroup;
    expect(batchLines(flat).map((l) => l.item)).toEqual(["КБ9", "КБ4"]);
  });

  it("puts a separator before each setup block with its pieces and positions, keeping server order", () => {
    const items = batchItems(lines);
    expect(items.map((i) => i.type)).toEqual(["setup", "line", "line", "setup", "line"]);
    expect(items[0]).toMatchObject({ text: "Заправьте HB4 0,75 белый", pieces: 8, positions: 2 });
    expect(items[3]).toMatchObject({ text: "Заправьте HB4 0,75 синий", pieces: 8, positions: 1 });
  });

  it("filters to unfinished and searches by КБ or wire, dropping empty blocks", () => {
    const open = batchItems(lines, { onlyOpen: true });
    expect(open.filter((i) => i.type === "line")).toHaveLength(2);
    expect(open[0]).toMatchObject({ type: "setup", pieces: 4, positions: 1 });
    expect(batchItems(lines, { query: "кб12" }).map((i) => i.type)).toEqual(["setup", "line"]);
    expect(batchItems(lines, { query: "нет такого" })).toEqual([]);
  });

  it("names the task range numerically", () => {
    expect(taskRange([member(10, { task_number: "ПЗ-0101" }), member(2, { task_number: "ПЗ-0085" })])).toBe("ПЗ-0085…ПЗ-0101");
    expect(taskRange([member(0)])).toBe("ПЗ-0");
  });
});

describe("machineGood", () => {
  it("divides the machine count by the server's wires per ПФ, not by the ПФ quantity (2 ПФ per item, 09.12.2026)", () => {
    const rows = [member(0, { cut_length_mm: 325, assembly_quantity: 10, operation_quantity: "20", blank_quantity: "40", cables_per_assembly: "4" }),
      member(1, { cut_length_mm: 325, assembly_quantity: 10, operation_quantity: "20", blank_quantity: "40", cables_per_assembly: "4" })];
    // 40 wires cut: 10 ПФ of КБ1 (40 ÷ 4), nothing left for КБ2 — not 20 + 0 as by 40 ÷ 20.
    expect(machineGood(rows, "325", 40)).toEqual({ m0: "10", m1: "0" });
  });

  it("without the server's field (an older answer) keeps blanks ÷ ПФ, never 1 wire per ПФ", () => {
    const rows = [member(0, { cut_length_mm: 325, operation_quantity: "4", blank_quantity: "8", cables_per_assembly: undefined as unknown as string })];
    expect(machineGood(rows, "325", 8)).toEqual({ m0: "4" });
  });
});
