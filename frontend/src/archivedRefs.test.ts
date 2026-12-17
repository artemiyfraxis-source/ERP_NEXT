import { expect, it } from "vitest";
import { archivedSetOf, keptArchivedCodes, keptOfDocument, withoutArchived, NO_ARCHIVED } from "./archivedRefs";

const refs = () => ({
  templates: [{ id: "t1", title: "CUT_A | Резка" }, { id: "t2", title: "OLD_OP | Старая" }],
  library: [{ id: "t1", code: "CUT_A" }, { id: "t2", code: "OLD_OP" }],
  ops: [{ opNumber: "CUT_A" }, { opNumber: "OLD_OP" }],
  archived: archivedSetOf([{ id: "t1", code: "CUT_A" }, { id: "t2", code: "OLD_OP", archived: true }], []),
});
const none = { codes: new Set<string>(), ids: new Set<string>() };

it("reads archived templates and rows into one set", () => {
  const set = archivedSetOf([{ id: "t2", code: "OLD_OP", archived: true }], [{ archived: true, fields: { opNumber: "ROW_ONLY" } }, { fields: { opNumber: "LIVE" } }]);
  expect(set).toEqual({ templateIds: ["t2"], codes: ["old_op", "row_only"] });
});

it("a new build never picks an archived operation", () => {
  const shown = withoutArchived(refs(), none);
  expect(shown.templates.map((item) => item.id)).toEqual(["t1"]);
  expect(shown.library.map((item) => item.code)).toEqual(["CUT_A"]);
  expect(shown.ops.map((item) => item.opNumber)).toEqual(["CUT_A"]);
});

it("a card that already has the archived operation keeps its template, card and time", () => {
  const kept = keptOfDocument({ operations: [{ code: "OLD_OP", template_id: "t2" }] });
  const shown = withoutArchived(refs(), kept);
  expect(shown.templates.map((item) => item.id)).toEqual(["t1", "t2"]);
  expect(shown.library.map((item) => item.code)).toEqual(["CUT_A", "OLD_OP"]);
  expect(shown.ops.map((item) => item.opNumber)).toEqual(["CUT_A", "OLD_OP"]);
  expect(keptArchivedCodes(refs().archived, kept, (code) => code)).toEqual(["old_op"]);
});

it("nothing archived — the lists are the same object", () => {
  const plain = { ...refs(), archived: NO_ARCHIVED };
  expect(withoutArchived(plain, none)).toBe(plain);
  expect(keptOfDocument(null)).toEqual({ codes: new Set(), ids: new Set() });
});
