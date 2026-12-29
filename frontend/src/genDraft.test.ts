// @vitest-environment node
import { describe, expect, it } from "vitest";
import { genSnapshot, restoreCoaxFromConfig, restoreFromSnapshot, snapshotFromConfig } from "./genBuildState";
import { readDraft, writeDraft, type GenDraft } from "./genDraft";
import { emptyManual } from "./manualLogic";
import { emptyState, initState, makeGen, type Comp, type GenData, type GenState } from "./tcGenLogic";

/*
 * Черновик генератора: «поля нет» — тоже значение. Что форма убрала сама, засев выданной карты не возвращает; чего черновик не знал — берётся из засева.
 */
type Row = Record<string, unknown>;
const stored = (value: unknown) => JSON.parse(JSON.stringify(value)) as Row;
const draft = (patch: Partial<GenDraft> = {}): GenDraft => ({ S: emptyState(), manual: emptyManual(), terEdits: {}, coaxAdd: {}, complexTopology: undefined, accepted: {}, ...patch });
/** Поля, которых нет в форме `bare`: «S.branchSide», «coax.shieldB», «manual.extra». */
const FIELDS = (() => { const S = emptyState(); delete S.tailTin; delete S.coax.vswrMode; delete S.coax.vswrEvery; return writeDraft(draft({ S })).unset; })();
const bare = () => { const S = emptyState() as unknown as Row, coax = S.coax as Row; FIELDS.forEach((field) => { const [part, key] = field.split("."); if (part === "S") delete S[key]; if (part === "coax") delete coax[key]; }); return draft({ S: S as unknown as GenState }); };
/** Засев карты, у которого есть каждое из них. */
const seed = (): GenDraft => {
  const S = { ...emptyState() } as unknown as Row, coax = { ...(S.coax as Row) }, manual = { ...emptyManual() } as unknown as Row;
  FIELDS.forEach((field) => { const [part, key] = field.split("."); (part === "S" ? S : part === "coax" ? coax : manual)[key] = `карта ${key}`; });
  return draft({ S: { ...S, coax } as unknown as GenState, manual: manual as unknown as GenDraft["manual"], terEdits: { a1: { lPlus: "5" } }, accepted: { w1: "так решено", w2: "проверено" } });
};
const at = (value: GenDraft, field: string) => { const [part, key] = field.split("."); return ((part === "S" ? value.S : part === "coax" ? value.S.coax : value.manual) as unknown as Row)[key]; };

describe("fields the form writes by leaving them out", () => {
  it("the list is whole: the side of the branches, the coax and the manual assembly among them", () => {
    expect(FIELDS).toEqual(expect.arrayContaining(["S.branchSide", "S.topology", "S.coaxLenFrom", "S.jacketShrink", "S.tailTin", "coax.labelProfile", "coax.shieldB", "coax.vswrMode", "manual.extra"]));
    expect(FIELDS).toHaveLength(new Set(FIELDS).size);
    expect(FIELDS.length).toBeGreaterThan(40);
  });

  it.each(FIELDS)("%s: absent in the form is absent in the opened draft, whatever the card has", (field) => {
    expect(at(readDraft(seed(), stored(writeDraft(bare()))), field)).toBeUndefined();
  });

  it("what the form has comes back as it was", () => {
    const own = seed(), back = readDraft(draft(), stored(writeDraft(own)));
    expect(stored(back)).toEqual(stored(own));
  });

  it("a field the draft did not know yet comes from the card; an older draft takes from it what it lacks by age, not what the form had removed", () => {
    const base = seed(), later = { ...base, S: { ...base.S, later: "новое поле" } as unknown as GenState };
    expect(readDraft(later, stored(writeDraft(bare()))).S).toHaveProperty("later", "новое поле");
    const old = readDraft(base, stored(bare())), kept = FIELDS.filter((field) => at(old, field) !== undefined);
    // Убирает сама форма · номер на изделии, который форма карты без снимка теряла · новый рецепт коаксиала — как было (restoreCoaxState) · причина — только у «Не проверять».
    const removed = ["S.branchSide", "S.topology", "S.coaxLenFrom", "S.jacketShrink", "coax.labelProfile", "manual.extra", "manual.kdDropped", "manual.kdVersion"], lost = ["coax.serialMark", "coax.serialProduct", "coax.markTubeLen"],
      recipe = ["fakraCutStrip", "fakraTwoEnds", "cables", "lengthBasis", "finishedLength", "finishedLengthFrom", "lPlusA", "lPlusB", "markMaterial", "markProtect", "marks", "connColor"].map((key) => `coax.${key}`);
    expect(FIELDS.filter((field) => !kept.includes(field)).sort()).toEqual([...removed, ...lost, ...recipe, "coax.vswrReason"].sort());
    for (const field of kept) expect([field, at(old, field)]).toEqual([field, at(base, field)]);
  });

  it("a coax card without a saved form: the serial number and the label profile its form used to lose do not walk into an older draft", () => {
    const profile = { id: "p1", name: "Лента 12 мм", lengthMm: 24 }, marks = [{ text: "FRX.1.X-1.{№}", place: "middle", scope: "assembly", serial: true, qr: true }];
    const card = (serial: Row) => restoreCoaxFromConfig(emptyState(), { mode: "coax", ops: [], coax: { cableLength: "250", markMaterial: serial.carrier, markProtect: true, marks, labelProfile: profile, serial: { productKind: "custom", designation: "X-1", ...serial } } });
    for (const [serial, coax] of [[{ carrier: "tape", profile }, { serialMark: true, serialProduct: "X-1", labelProfile: profile }], [{ carrier: "tube", tubeLengthMm: 40 }, { serialMark: true, markTubeLen: "40" }]] as const) {
      const base = draft({ S: card(serial) });
      expect(base.S.coax).toMatchObject(coax);
      const { serialMark: _mark, serialProduct: _product, labelProfile: _profile, markTubeLen: _length, ...then } = base.S.coax, form = draft({ S: { ...base.S, coax: { ...then, len: "300" } } });
      // Черновик открывается каким его оставили: длина — его, метки — его, номера и профиля нет ни в старом виде, ни в новом.
      for (const saved of [form, writeDraft(form)]) expect(readDraft(base, stored(saved)).S.coax).toEqual(form.S.coax);
      // Набрано в черновике — остаётся.
      expect(readDraft(base, stored(draft({ S: { ...base.S, coax: { ...base.S.coax, serialProduct: "Y-2" } } }))).S.coax).toMatchObject({ ...coax, serialProduct: "Y-2" });
    }
  });

  it("«почему КСВН не проверяется» reaches an older draft only with «Не проверять»", () => {
    const base = seed(), reason = (vswrMode: "none" | "all") => { const form = bare(); return readDraft(base, stored({ ...form, S: { ...form.S, coax: { ...form.S.coax, vswrMode } } })).S.coax.vswrReason; };
    expect([reason("none"), reason("all")]).toEqual(["карта vswrReason", undefined]);
  });

  it("a cleared terminal edit and a withdrawn «принято как есть» do not come back from the card", () => {
    for (const form of [bare(), writeDraft(bare())]) {
      const back = readDraft(seed(), stored({ ...form, accepted: { w2: "проверено" } }));
      expect([back.terEdits, back.accepted]).toEqual([{}, { w2: "проверено" }]);
    }
  });

  it("a broken draft goes through as it is: the form's own check drops it", () => {
    for (const rubbish of [null, "черновик", [], { S: "форма" }, { S: { coax: null } }, { S: {}, manual: 5, unset: "S.branchSide" }]) expect(() => readDraft(seed(), rubbish)).not.toThrow();
    expect(readDraft(seed(), { S: "форма" }).S).toBe("форма");
  });
});

it("a coax length typed by hand stays typed: a saved form does not take «длина взята из состава» back from the seed", () => {
  const components: Comp[] = [{ id: "k", type: "Кабель", name: "RG316", art: "RG316", qty: 0.2 }, { id: "a", type: "Соед", name: "SMA", art: "SMA-J", qty: 1 }, { id: "b", type: "Соед", name: "MCX", art: "MCX-J", qty: 1 }];
  const D: GenData = { components, assemblyInfo: { "Индекс": "КБ1", "Наименование": "Сборка RG316", "Кол-во": "10" }, templates: [{ id: "cut", title: "CUT_COAX+2strip | Резка", category: "Резка" }], ops: [], terRecords: [], coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [] };
  const fresh = initState(D), warned = (S: GenState) => makeGen(D, S).validate().warnings.some((line) => line.startsWith("Длина кабеля взята из состава"));
  expect([fresh.coaxLenFrom, warned(fresh)]).toEqual(["bom", true]);
  const reopened = (S: GenState) => restoreFromSnapshot(components, initState(D), snapshotFromConfig(stored({ gen_state: genSnapshot(components, S, {}, {}) }))!).S;
  const typed = reopened({ ...fresh, coaxLenFrom: undefined, coax: { ...fresh.coax, len: "250" } });
  expect([typed.coax.len, typed.coaxLenFrom, warned(typed)]).toEqual(["250", undefined, false]);
  expect(warned(reopened(fresh))).toBe(true);
});
