import { expect, it } from "vitest";
import { etkEditedAt, etkOperationTitle } from "./etkOpHead";

it("TC-04 (обход 21.12): «правлена» — the moment by the shop's clock, as the journal shows it", () => {
  // The old server stored the stamp as text in its own wall time (UTC+3): 15:25 there is 13:25 in the shop, as the journal.
  expect(etkEditedAt("21.12.2026 15:25")).toBe("21.12.2026 13:25");
  expect(etkEditedAt("01.07.2026 15:25")).toBe("01.07.2026 14:25");  // summer: the shop is UTC+2
  expect(etkEditedAt("01.01.2027 01:30")).toBe("31.12.2026 23:30");  // crosses the day and the year
  // The new server writes an aware ISO moment: the same edit, the same text.
  expect(etkEditedAt("2026-12-21T13:25:00+01:00")).toBe("21.12.2026 13:25");
  expect(etkEditedAt("2026-12-21T12:25:00Z")).toBe("21.12.2026 13:25");
  expect(etkEditedAt("2026-12-21T15:25")).toBe("21.12.2026 13:25");  // no zone — the old server
  expect(etkEditedAt("17.12.2026")).toBe("17.12.2026");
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
