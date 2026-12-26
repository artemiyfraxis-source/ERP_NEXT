// @vitest-environment node
import { describe, expect, it } from "vitest";
import { crimpNames, etalonsOf, etalonsTogether, NO_ETALON, recordedTogether, sameWires, setupWire, type Etalon } from "./pressEtalons";

let day = 10;
const etalon = (wire: string, over: Partial<Etalon> = {}): Etalon => ({ id: wire, wire, contact: "61117-4", version: 1, values: { crimp_height_mm: "0.90" }, created_by: "Иван", created_at: `2026-11-${day++}T10:00:00+01:00`, ...over });
const wires = (list: Etalon[] | undefined) => (list ?? []).map((item) => item.wire);

describe("те же провода вместе", () => {
  it("как их ни записали: знак счёта, пробелы, цвет, запятая в названии", () => {
    for (const text of ["2×НВ4 0,5", "2x НВ4 0,5", "2 х НВ4 0,5", "2 Х НВ4 0.5", "НВ4 0,5 + НВ4 0,5", "2×Провод НВ4 0,5 мм² красный", "НВ4 0,5 красный + НВ4 0,5 черный"]) expect([text, sameWires("2×НВ4 0,5", text)]).toEqual([text, true]);
    expect(sameWires("UL1007 22 AWG + 20 AWG", "UL1007 20 AWG + UL1007 22 AWG")).toBe(true); // порядок не важен
    expect(sameWires("2×20 AWG", "2×UL1007 20 AWG")).toBe(true); // подпись сечения марки не называет
  });

  it("другое сечение, марка, число проводов или провод по калибру вместо сечения — другие", () => {
    for (const text of ["НВ4 0,5", "3×НВ4 0,5", "2×НВ4 0,75", "НВ4 0,5 + НВ4 0,75", "2×ПуГВ 0,5", "2×UL1007 20 AWG", "ПВВС 2х0,5", "НВ4 0,5 вместе", ""]) expect([text, sameWires("2×НВ4 0,5", text)]).toEqual([text, false]);
    expect(sameWires("2×UL1007 22 AWG", "2×UL1007 20 AWG")).toBe(false); // одна марка — ещё не те же провода
    expect(sameWires("22 AWG, 20 AWG вместе", "22 AWG + 20 AWG")).toBe(false); // кто с кем, карта не говорит
    // Размер — то, чем провод назван: «22 AWG (0,35 мм²)» — калибр, «0,35 мм² (22 AWG)» — сечение.
    expect([sameWires("2×22 AWG (0,35 мм²)", "2×22 AWG"), sameWires("2×0,35 мм² (22 AWG)", "2×22 AWG"), sameWires("2×0,35 мм² (22 AWG)", "2×0,35")]).toEqual([true, false, true]);
  });
});

describe("эталоны для нескольких проводов в контакте", () => {
  const all = ["UL1007 22 AWG", "2×UL1007 22 AWG", "UL1007 20 AWG", "UL1007 22 AWG + 20 AWG", "ПуГВ 2"].map((wire) => etalon(wire));
  const pair = { wire: "UL1007 22 AWG", section: "2×22 AWG" }, lone = { wire: "UL1007 20 AWG", section: "20 AWG" };

  it("предлагается только записанный ровно для них", () => {
    expect(etalonsTogether(all, [pair])).toMatchObject({ offered: [all[1]], whole: true, missing: "" });
    expect(etalonsTogether(all, [{ wire: "UL1007", section: "22 AWG + 20 AWG" }])).toMatchObject({ offered: [all[3]], whole: true, missing: "" });
    expect(etalonsTogether(all, [{ wire: "UL1007 20 AWG", section: "2×20 AWG" }])).toEqual({ offered: [], whole: true, missing: NO_ETALON });
    expect(NO_ETALON).toBe("Эталона для этих проводов вместе нет — наладьте по пробным образцам");
  });

  it("22, 22 и 20: эталон одиночного провода не предлагается, эталон пары сам за всю операцию не берётся", () => {
    expect(etalonsTogether(all.filter((item) => item !== all[1]), [pair, lone])).toEqual({ offered: [], whole: false, missing: NO_ETALON });
    expect(etalonsTogether(all, [pair, lone])).toMatchObject({ offered: [all[1]], whole: false, missing: "" });
  });

  it("пар две, а эталон есть у одной — названо, у какой нет", () => {
    expect(etalonsTogether(all, [pair, { wire: "НВ4 0,5", section: "2×0,5 мм² (20 AWG)" }])).toMatchObject({ offered: [all[1]], whole: false, missing: "Эталона для 2×НВ4 0,5 нет — наладьте по пробным образцам" });
  });

  it("кто с кем, карта не говорит — эталона не выбрать; каждый провод в своём контакте — правила одного провода", () => {
    expect(etalonsTogether(all, [{ wire: "UL1007 22 AWG", section: "22 AWG вместе" }])).toEqual({ offered: [], whole: true, missing: NO_ETALON });
    expect([etalonsTogether(all, [lone]), etalonsTogether(all, []), etalonsTogether(all, [{ wire: "ПВВС 2х0,5", section: "0,5 мм² (20 AWG)" }])]).toEqual([null, null, null]);
  });

  it("сколько проводов в контакте, говорит сечение записи, а не имя: рядом с парой кабель «КГ 3х2,5+1х1,5» — один провод", () => {
    const cable = { wire: "КГ 3х2,5+1х1,5", section: "2,5 мм² (14 AWG)" };
    expect(etalonsTogether(all, [cable])).toBeNull();
    expect(etalonsTogether([], [pair, cable])).toEqual({ offered: [], whole: false, missing: NO_ETALON });
  });

  it("эталон кабеля узнаётся по имени провода работы; без клеммы — эталон резки, там пар нет", () => {
    const told = (wire: string, wires: string[], contact = "61117-4") => recordedTogether({ wire, contact }, wires);
    expect([told("КГ 3х2,5+1х1,5", ["КГ 3х2,5+1х1,5 2,5 мм² (14 AWG)"]), told("КГ 3x2,5 + 1x1,5", ["2,5 мм² (14 AWG)", "КГ 3×2,5+1×1,5"]), told("2×КГ 3х2,5+1х1,5", ["КГ 3х2,5+1х1,5"]), told("КГ 3х2,5+1х1,5", ["ПуГВ 2,5"])]).toEqual([false, false, true, true]);
    expect([told("2×НВ4 0,5", ["НВ4 0,5 0,5 мм² (20 AWG)"]), told("НВ4 0,5 + НВ4 0,5", ["НВ4 0,5"]), told("НВ4 0,5", []), told("2×НВ4 0,5", [], "")]).toEqual([true, true, false, false]);
  });

  it("имя провода для записи наладки: одни провода у всех обжимов — они, разные или не сказано, кто с кем, — пусто", () => {
    const own = { wire: "НВ4 0,5", section: "2×0,5 мм² (20 AWG)" };
    expect([setupWire([own]), setupWire([own, { ...own }]), setupWire([own, lone]), setupWire([{ wire: "UL1007", section: "22 AWG, 20 AWG вместе" }]), setupWire([lone]), setupWire([])]).toEqual(["2×НВ4 0,5", "2×НВ4 0,5", "", "", "UL1007 20 AWG", ""]);
    expect(crimpNames([own, lone, { wire: "", section: "" }])).toEqual(["2×НВ4 0,5", "UL1007 20 AWG"]);
  });

  it("набранный провод читается так же: «2x НВ4 0,5» — двое", () => {
    const typed = [etalon("2×НВ4 0,5"), etalon("НВ4 0,5")];
    expect(wires(etalonsTogether(typed, [{ section: "2x НВ4 0,5" }])?.offered)).toEqual(["2×НВ4 0,5"]);
    expect(etalonsTogether(typed, [{ section: "НВ4 0,5" }])).toBeNull();
  });

  it("клемма и аппликатор — те же, новые первыми", () => {
    const own = [etalon("a", { created_at: "2026-11-01T10:00:00Z" }), etalon("b", { created_at: "2026-11-02T10:00:00Z", values: { applicator: "A-12" } }), etalon("c", { values: { applicator: "A-99" } }), etalon("d", { contact: "другая" })];
    expect([wires(etalonsOf(own, "61117-4", "А-12")), wires(etalonsOf(own, "61117-4", "")), etalonsOf(own, "", "A-12")]).toEqual([["b", "a"], ["c", "b", "a"], []]);
  });
});
