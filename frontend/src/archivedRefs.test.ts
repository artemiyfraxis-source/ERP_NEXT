import { expect, it } from "vitest";
import { NO_ARCHIVED, NOTHING_KEPT, archivedSetOf, codeKey, keptArchivedCodes, keptOfDocument, withoutArchived } from "./archivedRefs";

const refs = () => ({
  templates: [{ id: "t1", title: "CUT_A | Резка" }, { id: "t2", title: "OLD_OP | Старая" }],
  library: [{ id: "t1", code: "CUT_A" }, { id: "t2", code: "OLD_OP" }],
  ops: [{ opNumber: "CUT_A" }, { opNumber: "OLD_OP" }],
  archived: archivedSetOf([{ id: "t1", code: "CUT_A" }, { id: "t2", code: "OLD_OP", archived: true }], []),
});

it("reads archived templates and rows into one set", () => {
  const set = archivedSetOf([{ id: "t2", code: "OLD_OP", archived: true }], [{ archived: true, fields: { opNumber: "ROW_ONLY" } }, { fields: { opNumber: "LIVE" } }]);
  expect(set).toEqual({ templateIds: ["t2"], codes: ["old_op", "row_only"] });
});

it("a new build never picks an archived operation", () => {
  const shown = withoutArchived(refs(), NOTHING_KEPT);
  expect(shown.templates.map((item) => item.id)).toEqual(["t1"]);
  expect(shown.library.map((item) => item.code)).toEqual(["CUT_A"]);
  expect(shown.ops.map((item) => item.opNumber)).toEqual(["CUT_A"]);
});

it("a card that already has the operation keeps its template and time, but the «add new» picker never lists it", () => {
  const kept = keptOfDocument({ operations: [{ code: "OLD_OP", template_id: "t2" }] });
  const shown = withoutArchived(refs(), kept);
  expect(shown.templates.map((item) => item.id)).toEqual(["t1", "t2"]);
  expect(shown.ops.map((item) => item.opNumber)).toEqual(["CUT_A", "OLD_OP"]);
  expect(shown.library.map((item) => item.code)).toEqual(["CUT_A"]);
  expect(keptArchivedCodes(refs().archived, kept, (code) => code)).toEqual(["old_op"]);
});

it("matches real-shaped documents: no template id, another case, a side mark, a former side id, the saved form", () => {
  expect(keptOfDocument({ operations: [{ code: "old_op" }] }).codes).toEqual(["old_op"]);
  expect(keptOfDocument({ operations: [{ code: " Old_Op " }] }).codes).toEqual(["old_op"]);
  expect(codeKey("OLD_OP (А)")).toBe("old_op");
  expect(codeKey("OLD_OP | Старая")).toBe("old_op");
  expect(codeKey("CUT_COAX+2strip")).toBe("cut_coax+2strip");
  expect(keptOfDocument({ operations: [{ code: "X", template_id: "t2-a" }] }).ids).toEqual(["t2-a", "t2"]);
  const fromForm = keptOfDocument({ operations: [], build_config: { ops: [{ templateId: "t2", opNum: "OLD_OP" }] } });
  expect(withoutArchived(refs(), fromForm).templates.map((item) => item.id)).toEqual(["t1", "t2"]);
  // each of them keeps the archived template of a rebuild
  for (const operation of [{ code: "old_op" }, { code: "OLD_OP (В)" }, { template_id: "t2-b" }, { code: "OLD_OP | Старая", template_id: "zzz" }]) {
    expect(withoutArchived(refs(), keptOfDocument({ operations: [operation] })).templates.map((item) => item.id)).toContain("t2");
  }
});

it("an operation that cannot be matched keeps every archived card and says so", () => {
  const kept = keptOfDocument({ operations: [{ position: 2, title: "Без кода" }] });
  expect(kept.undecided).toBe(true);
  expect(withoutArchived(refs(), kept).templates.map((item) => item.id)).toEqual(["t1", "t2"]);
  expect(withoutArchived(refs(), kept).library.map((item) => item.code)).toEqual(["CUT_A"]); // the picker still hides it
});

it("nothing archived — the lists are the same object", () => {
  const plain = { ...refs(), archived: NO_ARCHIVED };
  expect(withoutArchived(plain, NOTHING_KEPT)).toBe(plain);
  expect(keptOfDocument(null)).toEqual({ codes: [], ids: [], undecided: false });
});
