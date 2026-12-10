import { expect, it } from "vitest";
import type { CuttingQueueRow } from "./cuttingQueueApi";
import type { MachineQueueRow } from "./machineQueueApi";
import { materialKey, needsOf, plus, queueLines, setupVerdict, verdictText, verdictWord } from "./machineWorkModel";

const step = (key: string, planned_start: string | null = null, crimp: MachineQueueRow["crimp"] = []): MachineQueueRow => ({
  key, task_id: "t", operation_id: "o", task_number: "", project: "708К.", item: "КБ1", pf: "", etk_position: 1, step: "Опрессовка",
  planned: "10", done: "0", left: "10", etk: [], warnings: [], job: null, crimp, planned_start });
const cut = (key: string, wire: string): CuttingQueueRow => ({ key, task_id: "t", operation_id: key, task_number: "", project: "716К.1", item: "КБ1",
  group_number: null, wire: null, wire_name: wire, length_mm: "4855", planned: "12", done: "0", left: "12", strip_a: null, strip_a_mode: null,
  strip_b: null, strip_b_mode: null, laser_mark: null, marking_mode: null, operator_names: [], warnings: [], blocked: null, setup_change: false, setup_text: "" });
const held = (wire: string, contact = "", applicator = "") => ({ values: (applicator ? { applicator } : {}) as Record<string, string>, wire, contact, set_by: "", set_at: null, version: 1 });
const crimp = (terminal: string, wire: string, applicator: string) => ({ terminal, wire, section: null, applicator, crimp_height: null, pull_force: null });

it("steps go by planned start (undated last, server order kept), cutting rows after them in server order", () => {
  const lines = queueLines([step("a"), step("b", "2026-12-11T08:00:00+03:00"), step("c", "2026-12-10T08:00:00+03:00")], [cut("x", "RTK 031")]);
  expect(lines.map((line) => line.key)).toEqual(["step:c", "step:b", "step:a", "cut:x"]);
});

it("a wire written with a dot or other spacing is the same wire", () => {
  expect(materialKey("ПВАМ  0.35")).toBe(materialKey("пвам 0,35"));
});

it("the last setup fits when wire, terminal and one of the ETK applicators match; else names what differs", () => {
  const needs = needsOf({ kind: "step", key: "s", row: step("s", null, [crimp("43030-0007", "ПВАМ 0,5", "S5/M5/A2"), crimp("43030-0007", "ПВАМ 0,5", "S5/M5/A2")]) });
  expect(setupVerdict(needs, held("ПВАМ 0.5", "43030-0007", "А2"))).toEqual({ kind: "fits" });
  const other = setupVerdict(needs, held("ПВАМ 0,35", "43030-0007", "A7"));
  expect(verdictWord(other)).toBe("нужна: провод, аппликатор");
  expect(verdictText(other)).toBe("нужна наладка: Провод ПВАМ 0,5 (стоит ПВАМ 0,35); Аппликатор S5/M5/A2 (стоит A7)");
});

it("nothing recorded on the machine — everything the row needs is a difference; a row that needs nothing is not judged", () => {
  expect(verdictText(setupVerdict(needsOf({ kind: "cut", key: "c", row: cut("c", "RTK 031") }), null))).toBe("нужна наладка: Провод RTK 031");
  expect(setupVerdict(needsOf({ kind: "step", key: "s", row: step("s") }), held("ПВАМ 0,5"))).toEqual({ kind: "none" });
  // Two different terminals in one step are not compared (no single answer).
  expect(needsOf({ kind: "step", key: "s", row: step("s", null, [crimp("A", "W", ""), crimp("B", "W", "")]) }).contact).toBe("");
});

it("«+N» adds to the recorded total and never goes below zero", () => {
  expect(plus(18, 10)).toBe(28);
  expect(plus(null, 1)).toBe(1);
  expect(plus(0, -5)).toBe(0);
});
