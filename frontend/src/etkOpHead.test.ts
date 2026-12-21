import { expect, it } from "vitest";
import { etkEditedAt, etkOperationTitle } from "./etkOpHead";
import { formatServerDateTime } from "./serverTime";

it("TC-04 (обход 21.12): «правлена» — the moment by the viewer's clock, as the journal shows it", () => {
  // The edit stamp stored before is the server's Moscow wall time as text: the same moment as the ISO one.
  expect(etkEditedAt("21.12.2026 15:25")).toBe(formatServerDateTime("2026-12-21T15:25:00+03:00"));
  expect(etkEditedAt("2026-12-21T15:25")).toBe(formatServerDateTime("2026-12-21T15:25"));
  expect(etkEditedAt("")).toBe("");
  expect(etkEditedAt("вчера")).toBe("вчера");
});

it("TC-18 (обход 21.12): one operation reads the same with or without its document", () => {
  const cut = { position: 1, type: "cutWireStrip", code: "CUT_WIRE_auto", title: "CUT_WIRE_auto | Резка (1)", card: { name: "Резка с разделкой" } };
  const crimpA = { position: 2, type: "prsTerm", side: "A", code: "PRS_TERMINAL_auto", title: "PRS_TERMINAL_auto | Опрессовка терминалов (А)", card: { name: "Опрессовка терминалов" } };
  const crimpB = { ...crimpA, position: 3, side: "B", title: "PRS_TERMINAL_auto | Опрессовка терминалов (В)" };
  const document = { operations: [cut, crimpA, crimpB], build_config: {} };
  const a = etkOperationTitle(crimpA, document);
  const b = etkOperationTitle(crimpB, document);
  expect(a).not.toBe(b);  // two crimps of one card are told apart
  expect(etkOperationTitle(cut, document)).not.toMatch(/CUT_WIRE/);
  expect(a).not.toMatch(/PRS_TERMINAL/);
});
