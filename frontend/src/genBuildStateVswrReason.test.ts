// @vitest-environment node
import { describe, expect, it } from "vitest";
import { GEN_STATE_KEY, genSnapshot, restoreCoaxFromConfig, restoreFromSnapshot, snapshotFromConfig } from "./genBuildState";
import { coaxVswrControl_, initState, makeGen, withCoaxVswrFromConfig, type Comp, type GenData, type GenState } from "./tcGenLogic";

/*
 * «Почему КСВН не проверяется»: причину записали в сборку выданных карт (`coax.vswrControl.reason`), а форма её не знала — любая
 * пересборка молча её теряла. Она возвращается и из снимка формы, и из сборки без снимка; у карт без причины не меняется ничего.
 */
type Row = Record<string, unknown>;
const REASON = "Контроль КСВН снят: нет переходника к прибору — КСВН не измеряется";
const components: Comp[] = [
  { id: "k", type: "Кабель", name: "RG316", art: "RG316", qty: 0.2 },
  { id: "a", type: "Соед", name: "SMA", art: "SMA-J", qty: 1 },
  { id: "b", type: "Соед", name: "MCX R/A", art: "MCX-JW R/A", qty: 1 },
];
const D: GenData = {
  components, assemblyInfo: { "Индекс": "КБ1", "Наименование": "Сборка RG316 150mm", "Кол-во": "10" }, templates: [], ops: [], terRecords: [],
  coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [],
};
const form = (patch: Partial<GenState["coax"]>): GenState => { const S = initState(D); return { ...S, coax: { ...S.coax, ...patch } }; };
const build = (S: GenState) => makeGen(D, S).buildConfig() as { coax: Row; ops: Row[] };
/** Выданная карта: сборка формы `S`, её снимок и — как после правки сборки мимо формы — своя `vswrControl`. */
const issued = (S: GenState, control?: Row): Row => {
  const cfg = build(S);
  return JSON.parse(JSON.stringify({ ...cfg, coax: { ...cfg.coax, ...(control ? { vswrControl: control } : {}) }, [GEN_STATE_KEY]: genSnapshot(components, S, {}, {}) })) as Row;
};
const reopen = (card: Row): GenState => restoreFromSnapshot(components, initState(D), snapshotFromConfig(card)!).S;
const text = (value: unknown) => JSON.stringify(value);

describe("no-VSWR reason of an issued coax card", () => {
  it("a saved form without it takes the reason of its own card: the rebuilt control is the stored one, byte for byte", () => {
    const stored = { mode: "none", every: null, reason: REASON };
    const S = reopen(issued(form({ vswrMode: "none" }), stored));
    expect(S.coax.vswrReason).toBe(REASON);
    expect(text(build(S).coax.vswrControl)).toBe(text(stored));
    // и следующий снимок уже несёт её сам
    expect(snapshotFromConfig(issued(S))!.S.coax.vswrReason).toBe(REASON);
  });

  it("a card without a saved form reads it from the recipe", () => {
    const { gen_state: _form, ...recipe } = issued(form({ vswrMode: "none" }), { mode: "none", every: null, reason: REASON });
    const S = withCoaxVswrFromConfig(restoreCoaxFromConfig(initState(D), recipe), recipe);
    expect(build(S).coax.vswrControl).toEqual({ mode: "none", every: null, reason: REASON });
  });

  it("the form's own reason wins, even an emptied one", () => {
    const stored = { mode: "none", every: null, reason: REASON };
    expect(reopen(issued(form({ vswrMode: "none", vswrReason: "Решение технолога" }), stored)).coax.vswrReason).toBe("Решение технолога");
    expect(coaxVswrControl_(reopen(issued(form({ vswrMode: "none", vswrReason: "" }), stored)).coax)).toEqual({ mode: "none", every: null });
  });

  it("cards without a reason stay as they were: no key in the form, no key in the build", () => {
    for (const mode of ["none", "all", "sample"] as const) {
      const before = form({ vswrMode: mode, vswrEvery: "20" }), S = reopen(issued(before));
      expect(S.coax).not.toHaveProperty("vswrReason");
      expect(text(build(S))).toBe(text(build(before)));
    }
    const plain = withCoaxVswrFromConfig(initState(D), { coax: { vswrControl: { mode: "none", every: null } } });
    expect(plain.coax).not.toHaveProperty("vswrReason");
    expect(coaxVswrControl_(plain.coax)).toEqual({ mode: "none", every: null });
  });

  it("it is the «why» of «не проверять» only: no other mode, no operation and no norm carries it", () => {
    const S = reopen(issued(form({ vswrMode: "none" }), { mode: "none", every: null, reason: REASON }));
    const cfg = build(S);
    const { vswrControl: _control, ...rest } = cfg.coax;
    expect(text([rest, cfg.ops])).not.toContain(REASON);
    expect(cfg.ops.some((op) => op.type === "coaxVswr")).toBe(false);
    for (const vswrMode of ["all", "sample"] as const) {
      const on = build({ ...S, coax: { ...S.coax, vswrMode } });
      expect(on.ops.some((op) => op.type === "coaxVswr")).toBe(true);
      expect(text(on)).not.toContain(REASON);
    }
    expect(text(build({ ...S, coax: { ...S.coax, vswrPassport: true } }))).not.toContain(REASON);
    // причина у другого режима — чужая: форма её не берёт
    expect(withCoaxVswrFromConfig(initState(D), { coax: { vswrControl: { mode: "all", every: null, reason: REASON } } }).coax).not.toHaveProperty("vswrReason");
    expect(reopen(issued(form({ vswrMode: "all" }), { mode: "none", every: null, reason: REASON })).coax).not.toHaveProperty("vswrReason");
  });
});
