import { expect, it } from "vitest";
import type { CuttingQueueRow } from "./cuttingQueueApi";
import type { MachineQueueRow } from "./machineQueueApi";
import type { UnitSetup } from "./machinesApi";
import { identityVerdict, lastRecord, lineNeeds, materialKey, nextLine, NOT_CHECKED_MARK, plus, queueLines, setupVerdict, verdictText, verdictWord,
  type QueueLine } from "./machineWorkModel";

const step = (key: string, planned_start: string | null = null, crimp: MachineQueueRow["crimp"] = []): MachineQueueRow => ({
  key, task_id: "t", operation_id: "o", task_number: "", project: "708К.", item: "КБ1", pf: "", etk_position: 1, step: "Опрессовка",
  planned: "10", done: "0", left: "10", etk: [], warnings: [], job: null, crimp, planned_start });
const cut = (key: string, wire: string, over: Partial<CuttingQueueRow> = {}): CuttingQueueRow => ({ key, task_id: "t", operation_id: key, task_number: "", project: "716К.1", item: "КБ1",
  group_number: null, wire: null, wire_name: wire, length_mm: "4855", planned: "12", done: "0", left: "12", strip_a: null, strip_a_mode: null,
  strip_b: null, strip_b_mode: null, laser_mark: null, marking_mode: null, operator_names: [], warnings: [], blocked: null, setup_change: false, setup_text: "", ...over });
const held = (wire: string, contact = "", values: Record<string, string> = {}) => ({ values, wire, contact, set_by: "", set_at: null, version: 1 });
const crimp = (terminal: string, wire: string, applicator: string, crimp_height: string | null = null) => ({ terminal, wire, section: null, applicator, crimp_height, pull_force: null });
const record = (over: Partial<UnitSetup["history"][number]> = {}): UnitSetup["history"][number] => ({ at: "2026-12-10T08:00:00Z", by: "Наладчик", operation: "", reason: "под работу", values: {}, ...over });
const asStep = (row: MachineQueueRow): QueueLine => ({ kind: "step", key: `step:${row.key}`, row });
const asCut = (row: CuttingQueueRow): QueueLine => ({ kind: "cut", key: `cut:${row.key}`, row });

/** ОБ.094: длина, разделка по слоям и диаметры слоёв (модель наладки из БД.ОБ). */
const CUTTER = new Set(["length_mm", "jacket_strip_mm", "shield_strip_mm", "dielectric_strip_mm", "jacket_od_mm", "shield_od_mm", "dielectric_od_mm", "conductor_d_mm", "blades"]);
const coaxRow = cut("c", "RTK 031", { strip_a: "3/5,6/9,7", strip_b: "3/5,6/9,7", diameters: "0,51/1,52/1,95" });
const program = { stripProgram: { boundaries: [
  { layer: "dielectric", value: "3", tolerance: "±0,2" }, { layer: "braid", value: "5,6", tolerance: "±0,4" }, { layer: "jacket", value: "9,7", tolerance: "±0,4" }] } };
const ETK = { document: { operations: [{ position: 2, fields: { cutTolerance: "0…+5 мм", coax: program, coaxB: program } }] }, position: 2 };
const SET = { length_mm: "4857.5", dielectric_strip_mm: "3.1", shield_strip_mm: "5.5", jacket_strip_mm: "9.8", conductor_d_mm: "0.51", dielectric_od_mm: "1.52", shield_od_mm: "1.95" };

it("steps go by planned start (undated last, server order kept), cutting rows after them in server order", () => {
  const lines = queueLines([step("a"), step("b", "2026-12-11T08:00:00+01:00"), step("c", "2026-12-10T08:00:00+01:00")], [cut("x", "RTK 031")]);
  expect(lines.map((line) => line.key)).toEqual(["step:c", "step:b", "step:a", "cut:x"]);
});

it("«следующая» is the first row that can be taken: a blocked cutting row and a running step are skipped", () => {
  const lines = queueLines([{ ...step("a"), job: { id: "j", number: "Р-1", progress_quantity: 0 } }], [cut("x", "RTK 031", { blocked: "группа начата" }), cut("y", "RTK 031")]);
  expect(nextLine(lines)?.key).toBe("cut:y");
  expect(nextLine(queueLines([], [cut("x", "W", { blocked: "группа начата" })]))).toBeNull();
});

it("a wire written with a dot or other spacing is the same wire", () => {
  expect(materialKey("ПВАМ  0.35")).toBe(materialKey("пвам 0,35"));
});

it("a step fits when wire, terminal, one of the ETK applicators and the crimp height in tolerance match; else names what differs", () => {
  const keys = new Set(["applicator", "crimp_height_mm"]);
  const needs = lineNeeds(asStep(step("s", null, [crimp("43030-0007", "ПВАМ 0,5", "S5/M5/A2", "2,50 ± 0,05"), crimp("43030-0007", "ПВАМ 0,5", "S5/M5/A2", "2,50 ± 0,05")])), keys);
  expect(setupVerdict(needs, held("ПВАМ 0.5", "43030-0007", { applicator: "А2", crimp_height_mm: "2.55" }), record())).toEqual({ kind: "fits" });
  const other = setupVerdict(needs, held("ПВАМ 0,35", "43030-0007", { applicator: "A7" }), record());
  expect(verdictWord(other)).toBe("нужна: провод, аппликатор");
  expect(verdictText(other)).toBe("нужна наладка: Провод ПВАМ 0,5 (стоит ПВАМ 0,35); Аппликатор S5/M5/A2 (стоит A7)");
  const high = setupVerdict(needs, held("ПВАМ 0,5", "43030-0007", { applicator: "A2", crimp_height_mm: "2.56" }), record());
  expect(verdictText(high)).toBe("провод тот же — проверьте высоту обжима: 2,50 ± 0,05 мм");
});

it("a crimp height calculated outside the maker's table is checked as before and named as calculated (#1382)", () => {
  const note = "расчётная: вне диапазона производителя, от 22 AWG +10 % — подтвердить на пробных образцах";
  const needs = lineNeeds(asStep(step("s", null, [{ ...crimp("SYM-001T-P0.6", "НВ4 0,5", "A7", "0,99–1,10"), crimp_height_note: note }])),
    new Set(["applicator", "crimp_height_mm"]));
  const high = setupVerdict(needs, held("НВ4 0,5", "SYM-001T-P0.6", { applicator: "A7", crimp_height_mm: "1.12" }), record());
  expect(verdictText(high)).toBe(`провод тот же — проверьте высоту обжима: 0,99–1,10 мм (${note})`);
  expect(setupVerdict(needs, held("НВ4 0,5", "SYM-001T-P0.6", { applicator: "A7", crimp_height_mm: "1.05" }), record())).toEqual({ kind: "fits" });
});

it("a wire of the step without a norm: the height of the other wire is not asked of the machine", () => {
  const keys = new Set(["applicator", "crimp_height_mm"]), other = crimp("T-1", "НВ4 0,2", "A7", "0,80–0,90");
  const needs = (gap: { gap?: string }) => lineNeeds(asStep(step("s", null, [{ ...crimp("T-1", "НВ4 0,5", "A7"), ...gap }, other])), keys).needs;
  expect(needs({ gap: "запись о нескольких проводах" })).toMatchObject({ contact: { text: "T-1" } });
  expect(needs({ gap: "запись о нескольких проводах" }).crimp_height_mm).toBeUndefined();
  expect(needs({}).crimp_height_mm).toBeDefined(); // a queue answered without the reason: as before
});

it("two wires in one contact are a setup of their own: named together, their height with its mark; a setup for one of them does not fit", () => {
  const keys = new Set(["applicator", "crimp_height_mm"]), note = "по сумме сечений 1,04 мм² — подтвердить на пробных образцах";
  const pair = { ...crimp("T-1", "UL1007 20 AWG", "A7", "1,30"), section: "2×20 AWG", crimp_height_note: note };
  const needs = lineNeeds(asStep(step("s", null, [pair])), keys);
  expect(needs.needs).toMatchObject({ wire: { text: "2×UL1007 20 AWG" }, crimp_height_mm: { kind: "number", note } });
  expect(setupVerdict(needs, held("2×UL1007 20 AWG", "T-1", { applicator: "A7", crimp_height_mm: "1.3" }), record())).toEqual({ kind: "fits" });
  expect(verdictText(setupVerdict(needs, held("UL1007 20 AWG", "T-1", { applicator: "A7", crimp_height_mm: "1.0" }), record()))).toBe("нужна наладка: Провод 2×UL1007 20 AWG (стоит UL1007 20 AWG)");
  expect(verdictText(setupVerdict(needs, held("2×UL1007 20 AWG", "T-1", { applicator: "A7", crimp_height_mm: "1.4" }), record()))).toBe(`провод тот же — проверьте высоту обжима: 1,30 мм (${note})`);
  // The pair and a lone wire of the step need two heights: neither is asked of the machine.
  expect(lineNeeds(asStep(step("s", null, [pair, { ...crimp("T-1", "UL1007 20 AWG", "A7", "1,00"), section: "20 AWG" }])), keys).needs).toEqual({
    contact: { kind: "name", text: "T-1", applicator: false }, applicator: { kind: "name", text: "A7", applicator: true } });
  // …so what stands on the machine — the lone wire's 1,00 of the job before — does not pass for the whole step.
  const both = lineNeeds(asStep(step("s", null, [pair, { ...crimp("T-1", "UL1007 20 AWG", "A7", "1,00"), section: "20 AWG" }])), keys);
  expect(verdictText(setupVerdict(both, held("UL1007 20 AWG", "T-1", { applicator: "A7", crimp_height_mm: "1.0" }), record()))).toBe("проверьте высоту обжима");
  // How many wires there are, the section says, not the name: one core of a cable is compared as any lone wire.
  const cable = lineNeeds(asStep(step("s", null, [{ ...crimp("T-1", "КГ 3х2,5+1х1,5", "A7", "1,95"), section: "2,5 мм² (14 AWG)" }])), keys).needs.wire;
  expect(cable).toEqual({ kind: "name", text: "КГ 3х2,5+1х1,5", applicator: false });
  // The card does not say which wires meet: no wire to compare, not even the lone one of the step.
  for (const section of ["22 AWG, 20 AWG вместе", "20 AWG вместе"]) {
    const unsaid = { ...crimp("T-1", "UL1007", "A7"), section, gap: "карта не говорит, какие провода вместе" };
    for (const beside of [[], [{ ...crimp("T-1", "UL1007 18 AWG", "A7", "1,20"), section: "18 AWG" }]]) expect(lineNeeds(asStep(step("s", null, [unsaid, ...beside])), keys).needs).not.toHaveProperty("wire");
  }
  // A calculated height of one wire has its mark in the need as well; the wire itself is compared as before.
  const one = lineNeeds(asStep(step("s", null, [{ ...crimp("T-1", "НВ4 0,5", "A7", "0,99–1,10"), crimp_height_note: "расчётная: вне диапазона" }])), keys).needs;
  expect(one).toMatchObject({ crimp_height_mm: { note: "расчётная: вне диапазона" }, wire: { kind: "name", text: "НВ4 0,5", applicator: false } });
  expect(one.wire).not.toHaveProperty("together");
  // The same two wires however the setter wrote them, and never one of them.
  for (const [text, kind] of [["2x UL1007 20 AWG", "fits"], ["2 х UL1007 20 AWG красный", "fits"], ["3×UL1007 20 AWG", "needed"], ["2×UL1007 22 AWG", "needed"]] as const) {
    expect(setupVerdict(needs, held(text, "T-1", { applicator: "A7", crimp_height_mm: "1.3" }), record()).kind).toBe(kind);
  }
});

it("nothing recorded on the machine — everything the row needs is a difference; a row that needs nothing is not judged", () => {
  expect(verdictText(setupVerdict(lineNeeds(asCut(cut("c", "RTK 031"))), null))).toBe("нужна наладка: Провод RTK 031");
  expect(setupVerdict(lineNeeds(asStep(step("s"))), held("ПВАМ 0,5"))).toEqual({ kind: "none" });
  // Two different terminals in one step are not compared (no single answer).
  expect(lineNeeds(asStep(step("s", null, [crimp("A", "W", ""), crimp("B", "W", "")]))).needs.contact).toBeUndefined();
});

it("a cutter fits only when length, strip layers and layer diameters all match a checked setup in tolerance", () => {
  const needs = lineNeeds(asCut(coaxRow), CUTTER, ETK);
  expect(needs.needs.length_mm).toMatchObject({ kind: "number", norm: { min: 4855, max: 4860 } });
  expect(needs.needs.jacket_strip_mm).toMatchObject({ kind: "number", norm: { min: 9.3, max: 10.1 } });
  expect(setupVerdict(needs, held("RTK 031", "", SET), record())).toEqual({ kind: "fits" });
  expect(verdictText(setupVerdict(needs, held("RTK 031", "", SET), record()))).toBe("наладка подходит — новая не нужна");
  // The record's date is shown so the operator judges its age himself.
  expect(verdictText(setupVerdict(needs, held("RTK 031", "", SET), record()), "10.11 08:00")).toBe("наладка от 10.11 08:00 — подходит, новая не нужна");
});

it("same wire, another length or strip: «провод тот же — проверьте длину и разделку: …», never «подходит»", () => {
  const needs = lineNeeds(asCut(coaxRow), CUTTER, ETK);
  const verdict = setupVerdict(needs, held("RTK 031", "", { ...SET, length_mm: "3200", jacket_strip_mm: "12" }), record());
  expect(verdictText(verdict)).toBe("провод тот же — проверьте длину и разделку: 4\u202f855 мм, 3/5,6/9,7");
  expect(verdictWord(verdict)).toBe("проверить: длину и разделку");
  // Nothing of the cut recorded (only the wire): every group the row specifies is named.
  expect(verdictText(setupVerdict(needs, held("RTK 031"), record()))).toBe(
    "провод тот же — проверьте длину, разделку и диаметры слоёв: 4\u202f855 мм, 3/5,6/9,7, Ø 0,51/1,52/1,95 мм");
});

it("without the ETK program the coax strip cannot be confirmed by layer, and the length is compared with its nominal only", () => {
  const needs = lineNeeds(asCut(coaxRow), CUTTER, null);
  expect(needs.loose).toEqual(["strip"]);
  const verdict = setupVerdict(needs, held("RTK 031", "", { ...SET, length_mm: "4855" }), record());
  expect(verdictText(verdict)).toBe("провод тот же — проверьте разделку: 3/5,6/9,7");
  // 4 857,5 is in the ETK tolerance but differs from the nominal: without the tolerance it is not confirmed.
  expect(verdictWord(setupVerdict(needs, held("RTK 031", "", SET), record()))).toBe("проверить: длину и разделку");
});

it("ends A and B stripped differently cannot stand as one set of layers — the strip is to be checked", () => {
  const other = { stripProgram: { boundaries: [{ layer: "dielectric", value: "4", tolerance: "±0,2" }] } };
  const etk = { ...ETK, document: { operations: [{ position: 2, fields: { cutTolerance: "0…+5 мм", coax: program, coaxB: other } }] } };
  const needs = lineNeeds(asCut({ ...coaxRow, strip_b: "4" }), CUTTER, etk);
  expect(needs.loose).toEqual(["strip"]);
  expect(needs.shown.strip).toBe("А 3/5,6/9,7, Б 4");
});

it("a setup accepted «как есть» or not checked against the ETK is never «подходит», even when the values fit", () => {
  const needs = lineNeeds(asCut(coaxRow), CUTTER, ETK);
  const asIs = setupVerdict(needs, held("RTK 031", "", SET), record({ as_is: true, as_is_reason: "нет ножей" }));
  expect(verdictText(asIs)).toBe("последняя наладка принята «как есть» — проверьте длину, разделку и диаметры слоёв: 4\u202f855 мм, 3/5,6/9,7, Ø 0,51/1,52/1,95 мм");
  expect(verdictWord(asIs)).toBe("проверить: принята «как есть»");
  const server = setupVerdict(needs, held("RTK 031", "", SET), record({ not_checked: "ЭТК не прочитана: задание не найдено" }));
  expect(verdictText(server)).toMatch(/^последняя наладка не сверена с ЭТК — проверьте длину/);
  const window = setupVerdict(needs, held("RTK 031", "", SET), record({ reason: `под работу ПЗ-1 · ${NOT_CHECKED_MARK}: ЭТК не прочитана` }));
  expect(verdictWord(window)).toBe("проверить: не сверена с ЭТК");
  // A different wire is still «нужна наладка» first.
  expect(setupVerdict(needs, held("ПВАМ 0,5", "", SET), record({ as_is: true })).kind).toBe("needed");
});

it("the latest journal record is the one standing; rows other than the next are judged by wire, terminal, applicator only", () => {
  expect(lastRecord([record({ at: "2026-12-10T09:00:00Z", reason: "b" }), record({ at: "2026-12-10T08:00:00Z", reason: "a" })])?.reason).toBe("b");
  const needs = lineNeeds(asCut(coaxRow), CUTTER, null);
  expect(identityVerdict(needs, held("RTK 031"))).toEqual({ kind: "none" });
  expect(verdictWord(identityVerdict(needs, held("ПВАМ 0,5")))).toBe("нужна: провод");
});

it("plain wire strips map to the start/end strip parameters of the machine's model", () => {
  const row = cut("w", "ПВАМ 0,5", { length_mm: "120", strip_a: "6", strip_b: "4", strip_a_mode: "full", strip_b_mode: "full" });
  const needs = lineNeeds(asCut(row), new Set(["length_mm", "strip_front_mm", "strip_back_mm"]));
  expect(Object.keys(needs.needs).sort()).toEqual(["length_mm", "strip_back_mm", "strip_front_mm", "wire"]);
  expect(setupVerdict(needs, held("ПВАМ 0,5", "", { length_mm: "120", strip_front_mm: "6", strip_back_mm: "4" }), record())).toEqual({ kind: "fits" });
  // One strip parameter on the machine and two different ends: cannot be one value — checked by hand.
  expect(lineNeeds(asCut(row), new Set(["length_mm", "strip_mm"])).loose).toEqual(["strip"]);
});

it("«+N» adds to the recorded total and never goes below zero", () => {
  expect(plus(18, 10)).toBe(28);
  expect(plus(null, 1)).toBe(1);
  expect(plus(0, -5)).toBe(0);
});

/** ОБ.019 без агента: зачистка и стягивание начала и конца. */
const OB019 = new Set(["length_mm", "strip_front_mm", "strip_back_mm", "pull_front_mm", "pull_back_mm"]);
const wireRow = (mode: "full" | "partial") => cut("w", "ПВАМ 0,5", { length_mm: "120", strip_a: "6", strip_b: "6", strip_a_mode: mode, strip_b_mode: mode });
const FULL_6 = { length_mm: "120", strip_front_mm: "6", strip_back_mm: "6", pull_front_mm: "8", pull_back_mm: "8" };

it("a partial strip is compared by the pull the server's recipe gives (half the strip); a setup for a full strip does not fit it", () => {
  expect(setupVerdict(lineNeeds(asCut(wireRow("full")), OB019), held("ПВАМ 0,5", "", FULL_6), record())).toEqual({ kind: "fits" });
  const partial = setupVerdict(lineNeeds(asCut(wireRow("partial")), OB019), held("ПВАМ 0,5", "", FULL_6), record());
  expect(verdictText(partial)).toBe("провод тот же — проверьте разделку: 6 · частичная");
  expect(setupVerdict(lineNeeds(asCut(wireRow("partial")), OB019), held("ПВАМ 0,5", "", { ...FULL_6, pull_front_mm: "3", pull_back_mm: "3" }), record()))
    .toEqual({ kind: "fits" });
  // A machine without pull parameters cannot record a partial strip: it is to be checked.
  const noPull = new Set(["length_mm", "strip_front_mm", "strip_back_mm"]);
  expect(lineNeeds(asCut(wireRow("partial")), noPull).loose).toEqual(["strip"]);
  expect(lineNeeds(asCut({ ...wireRow("partial"), strip_b_mode: "full" }), noPull).shown.strip).toBe("6 · частичная А");
});

it("a machine without a setup model never «подходит» when the row sets a length or a strip — unknown is «проверьте»", () => {
  const needs = lineNeeds(asCut(cut("c", "RTK 031", { strip_a: "9,7/4,6/3", strip_b: "9,7/4,6/3" })), new Set());
  expect(needs.loose).toEqual(["length", "strip"]);
  expect(verdictText(setupVerdict(needs, held("RTK 031"), record()))).toBe("провод тот же — проверьте длину и разделку: 4\u202f855 мм, 9,7/4,6/3");
  // The model lacks only the length: the length is unknown, not skipped.
  expect(lineNeeds(asCut(wireRow("full")), new Set(["strip_front_mm", "strip_back_mm"])).loose).toEqual(["length"]);
});

it("coax is recognised by the ETK, not by a «/»: a one-layer program is compared on the cutter", () => {
  const one = { stripProgram: { boundaries: [{ layer: "dielectric", value: "9,7", tolerance: "±0,2" }] } };
  const etk = { document: { operations: [{ position: 2, fields: { cutTolerance: "0…+5 мм", coax: one } }] }, position: 2 };
  const row = cut("c", "RTK 031", { strip_a: "9,7", strip_a_mode: "full" });
  const needs = lineNeeds(asCut(row), CUTTER, etk);
  expect(needs.needs.dielectric_strip_mm).toMatchObject({ kind: "number", norm: { min: 9.5, max: 9.9 } });
  expect(needs.loose).toEqual([]);
  expect(setupVerdict(needs, held("RTK 031", "", { length_mm: "4856", dielectric_strip_mm: "9.6" }), record())).toEqual({ kind: "fits" });
  expect(verdictText(setupVerdict(needs, held("RTK 031", "", { length_mm: "4856", dielectric_strip_mm: "8" }), record()))).toBe("провод тот же — проверьте разделку: 9,7");
});

it("a stored setup without a journal record is never «подходит»", () => {
  const needs = lineNeeds(asCut(coaxRow), CUTTER, ETK);
  const verdict = setupVerdict(needs, held("RTK 031", "", SET), null);
  expect(verdictText(verdict)).toBe("проверьте: записи о наладке в журнале нет");
  expect(verdictWord(verdict)).toBe("проверить: нет записи в журнале");
});
