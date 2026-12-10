import { expect, it } from "vitest";
import { boundsText, judge, needsFromEtk, needText, parseNorm, type Need } from "./machineSetupModel";

it("reads a cut length with its one-sided ETK tolerance, a ± tolerance and ranges", () => {
  expect(parseNorm("4855мм", "0…+5 мм")).toMatchObject({ nominal: 4855, min: 4855, max: 4860, unit: "мм" });
  expect(parseNorm("9,7", "±0,2")).toMatchObject({ nominal: 9.7, min: 9.5, max: 9.9 });
  expect(parseNorm("2,45–2,55")).toMatchObject({ nominal: null, min: 2.45, max: 2.55 });
  expect(parseNorm("2,50 ± 0,05")).toMatchObject({ nominal: 2.5 });
  expect(parseNorm("4855", "-1…+2")).toMatchObject({ min: 4854, max: 4857 });
  expect(parseNorm("4855", "")).toMatchObject({ nominal: 4855, min: null, max: null });
  expect(parseNorm("по чертежу")).toBeNull();
  expect(boundsText(parseNorm("4855мм", "0…+5 мм")!)).toBe("4\u202f855–4\u202f860 мм");
});

it("judges a typed value at once: one word, comma decimals, no verdict without a tolerance or a number", () => {
  const length: Need = { kind: "number", norm: parseNorm("4855", "0…+5")! };
  expect(judge(length, "4857,5")).toBe("в допуске");
  expect(judge(length, "4853,5")).toBe("вне допуска");
  expect(judge(length, "4860,0004")).toBe("в допуске");  // the same margin as the server (0,0005)
  expect(judge(length, "")).toBe("");
  expect(judge(length, "abc")).toBe("");
  expect(judge({ kind: "number", norm: parseNorm("4855")! }, "4800")).toBe("");
  expect(judge(null, "1")).toBe("");
});

it("an applicator fits when it is any code of the ETK list (Cyrillic = Latin); a terminal must be the named one", () => {
  const applicator: Need = { kind: "name", text: "S5/M5/A2", applicator: true };
  expect(judge(applicator, "А2")).toBe("совпадает");
  expect(judge(applicator, "A7")).toBe("не совпадает");
  expect(judge({ kind: "name", text: "43030-0007", applicator: false }, "43030-0007")).toBe("совпадает");
  expect(judge({ kind: "name", text: "A: 1; B: 2", applicator: false }, "1")).toBe("");  // per section — not comparable
});

it("takes the cut length and its tolerance from the ETK operation of the job", () => {
  const document = { operations: [{ position: 1, code: "CUT_COAX+2strip", fields: { lengthKd: "4855мм", cutTolerance: "0…+5 мм" } }] };
  const needs = needsFromEtk(document, 1);
  expect(needs.length_mm && needText(needs.length_mm)).toBe("4\u202f855 мм (0…+5), 4\u202f855–4\u202f860 мм");
  expect(needsFromEtk(document, 2)).toEqual({});
});
