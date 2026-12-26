import { expect, it } from "vitest";
import { badText, judge, needsFromEtk, needText, orderRows, parseNorm, sourceEtalon, sourceNeeds, sourceTogether, type Need } from "./machineSetupModel";

it("judges a typed value at once: one word, comma decimals; an empty value where a norm exists is «не записано»", () => {
  const length: Need = { kind: "number", norm: parseNorm("4855", "0…+5")! };
  expect(judge(length, "4857,5")).toBe("в допуске");
  expect(judge(length, "4853,5")).toBe("вне допуска");
  expect(judge(length, "4860,0004")).toBe("в допуске");  // the same margin as the server (0,0005)
  expect(judge(length, "")).toBe("не записано");
  expect(judge(length, "abc")).toBe("");
  expect(judge({ kind: "number", norm: parseNorm("4855")! }, "4800")).toBe("");  // nominal only — not judged
  // A nominal without tolerance (layer Ø, wire strip) is optional when empty; the press's crimp height stays required (server rule).
  expect(judge({ kind: "number", norm: parseNorm("1,95")! }, "", "shield_od_mm")).toBe("");
  expect(judge({ kind: "number", norm: parseNorm("2,50")! }, "", "crimp_height_mm")).toBe("не записано");
  expect(judge(null, "1")).toBe("");
  expect(judge(null, "")).toBe("");
});

it("an applicator fits when it is any code of the ETK list (Cyrillic = Latin); a terminal must be the named one", () => {
  const applicator: Need = { kind: "name", text: "S5/M5/A2", applicator: true };
  expect(judge(applicator, "А2")).toBe("совпадает");
  expect(judge(applicator, "A7")).toBe("не совпадает");
  expect(judge(applicator, "")).toBe("не записано");
  expect(judge({ kind: "name", text: "43030-0007", applicator: false }, "43030-0007")).toBe("совпадает");
  expect(judge({ kind: "name", text: "A: 1; B: 2", applicator: false }, "1")).toBe("");  // per section — not comparable
});

it("a setup task without a queue row learns from the ETK itself that two wires share a contact; a lone wire — as before", () => {
  const etk = (section: string, gap?: string) => ({ position: 2, document: { operations: [{ position: 2, code: "PRS", fields: { crimpEnds: [{ ends: ["A"], art: "T-1", wire: "НВ4 0,5", section, crimpHeight: "", ...(gap ? { gap } : {}) }] } }] } });
  const together = sourceTogether(null, etk("2×0,5 мм² (20 AWG)", "причина"));
  expect(together).toEqual({ crimps: [{ wire: "НВ4 0,5", section: "2×0,5 мм² (20 AWG)" }], wire: "2×НВ4 0,5", reason: true, heights: [{ text: "нормы нет: причина", none: true }] });
  expect(needsFromEtk(etk("2×0,5 мм² (20 AWG)").document, 2).wire).toEqual({ kind: "name", text: "2×НВ4 0,5", applicator: false, together: true });
  expect(needsFromEtk(etk("0,5 мм² (20 AWG)").document, 2)).not.toHaveProperty("wire");  // a lone wire — as before
  const etalon = (wire: string) => ({ id: wire, wire, contact: "T-1", version: 1, values: { crimp_height_mm: "1.24" }, created_by: "Иван", created_at: "2026-12-20T10:00:00+01:00" });
  expect(sourceEtalon([etalon("НВ4 0,5")], together, "T-1", "")).toMatchObject({ etalon: null, partly: null, missing: expect.stringMatching(/^Эталона для этих проводов вместе нет/) });
  expect(sourceEtalon([etalon("НВ4 0,5"), etalon("2×НВ4 0,5")], together, "T-1", "").etalon?.wire).toBe("2×НВ4 0,5");
  expect([sourceTogether(null, etk("0,5 мм² (20 AWG)")), sourceTogether(null, null)]).toEqual([null, null]);
  // An answer of the queue without the crimps of its row (an older server): the ETK says it.
  const bare = { kind: "step", key: "s", row: { key: "s" } } as unknown as Parameters<typeof sourceTogether>[0];
  expect(sourceTogether(bare, etk("2×0,5 мм² (20 AWG)", "причина"))).toEqual(together);
});

it("takes the cut length and its tolerance from the ETK operation; the long dash crimp height of a press too", () => {
  const document = { operations: [{ position: 1, code: "CUT_COAX+2strip", fields: { lengthKd: "4855мм", cutTolerance: "0…+5 мм" } }] };
  const needs = needsFromEtk(document, 1);
  expect(needs.length_mm && needText(needs.length_mm)).toBe("4\u202f855 мм (0…+5), 4\u202f855–4\u202f860 мм");
  expect(needsFromEtk(document, 2)).toEqual({});
  const press = { operations: [{ position: 3, fields: { crimpEnds: [{ ends: ["A"], art: "39-00-0039", wire: "ПуГВ", section: "0,5", applicator: "A-0039", crimpHeight: "1,10—1,20" }] } }] };
  expect(needsFromEtk(press, 3).crimp_height_mm).toMatchObject({ kind: "number", norm: { min: 1.1, max: 1.2 } });
});

it("a height that is not the maker's own brings its mark: of two wires in one contact, and a calculated one", () => {
  const sum = "по сумме сечений 1,04 мм² — подтвердить на пробных образцах";
  const press = (note: string) => ({ operations: [{ position: 3, fields: { crimpEnds: [{ ends: ["A"], art: "T-1", wire: "UL1007 20 AWG", section: "2×20 AWG", applicator: "A7", crimpHeight: "1,30 ± 0,05", crimpHeightNote: note }] } }] });
  const need = needsFromEtk(press(sum), 3).crimp_height_mm;
  expect(need).toMatchObject({ note: sum });
  expect(needText(need)).toBe(`1,30 ± 0,05 мм, 1,25–1,35 мм (${sum})`);
  const calculated = "расчётная: вне диапазона производителя, от 22 AWG +10 % — подтвердить на пробных образцах";
  expect(needText(needsFromEtk(press(calculated), 3).crimp_height_mm)).toBe(`1,30 ± 0,05 мм, 1,25–1,35 мм (${calculated})`);
  expect(needsFromEtk(press(""), 3).crimp_height_mm).not.toHaveProperty("note"); // the maker's own: as it was
});

it("the chosen row's values win over the ETK's own: length from the row with the ETK tolerance, wire from the row", () => {
  const row = { key: "c", task_id: "t", operation_id: "o", task_number: "", project: "716К.1", item: "КБ1", group_number: null, wire: null, wire_name: "RTK 031",
    length_mm: "4900", planned: "1", done: "0", left: "1", strip_a: null, strip_a_mode: null, strip_b: null, strip_b_mode: null, laser_mark: null, marking_mode: null,
    operator_names: [], warnings: [], blocked: null, setup_change: false, setup_text: "" };
  const etk = { document: { operations: [{ position: 1, fields: { lengthKd: "4855", cutTolerance: "0…+5" } }] }, position: 1 };
  const needs = sourceNeeds({ kind: "cut", key: "cut:c", row }, new Set(["length_mm"]), etk);
  expect(needs.length_mm).toMatchObject({ norm: { nominal: 4900, min: 4900, max: 4905 } });
  expect(needs.wire).toEqual({ kind: "name", text: "RTK 031", applicator: false });
});

it("rows: needed first, then those with a value, the rest folded; the disabled reason names each difference", () => {
  const rows = [{ key: "a" }, { key: "b" }, { key: "c" }, { key: "d" }];
  expect(orderRows(rows, (row) => row.key === "c", (row) => row.key === "a")).toEqual({ shown: [{ key: "c" }, { key: "a" }], more: [{ key: "b" }, { key: "d" }] });
  // Nothing has a norm or a value but the wire: the whole form stays open (nothing to fold away from).
  expect(orderRows(rows, () => false, (row) => row.key === "a")).toEqual({ shown: rows, more: [] });
  expect(badText([{ label: "Длина реза", verdict: "вне допуска" }])).toBe("1 вне допуска: длина реза — поправьте и сделайте пробную");
  expect(badText([{ label: "Длина реза", verdict: "вне допуска" }, { label: "Ножи", verdict: "не записано" }]))
    .toBe("2 не по ЭТК: длина реза (вне допуска), ножи (не записано) — поправьте и сделайте пробную");
});
