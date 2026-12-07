import { expect, it } from "vitest";
import { cableRecFromFields, initState, makeGen, type GenData } from "./tcGenLogic";
import { KD_PRINT_KEY, MARK_KIND_TP80E, newMarkRow } from "./tcGenMarks";
import { DSA } from "./tcGenRealHarness.fixture";

/*
 * Ø трубки TP80E под меткой по КД (07.12): кабель — «Наружный диаметр, мм» записи БД.ПРОВ, провод — таблица Ø проводов; Ø под
 * меткой неизвестен (выводы покупного изделия, провод не из справочника) — самая большая трубка со склада (Ø 6) и
 * предупреждение, а не молча самая малая (Ø 3,2 не налезет на кабель или пучок).
 */
const D0: GenData = { ...DSA, templates: [...DSA.templates,
  { id: "print-mark-печать-маркировки-на-трубке-и-ленте", title: "PRINT_MARK | Печать маркировки на трубке и ленте", category: "Монтаж маркировки" }] };
const CABLE = "ParLan Patch U/UTP Cat5e 4x2x0,60";

function gen(wire: { art: string; qty: number }, cableRecords: GenData["cableRecords"] = []) {
  const D: GenData = { ...D0, cableRecords, components: [
    { id: "w", type: "Провод", name: wire.art, art: wire.art, qty: wire.qty },
    { id: "x1", type: "Соед", name: "Розетка DB-9F", art: "DB-9F", qty: 1 }, { id: "x2", type: "Соед", name: "Колодка XH 4", art: "XHP-4", qty: 1 }] };
  const S0 = initState(D);
  const S = { ...S0, mark: true, markRows: [newMarkRow({ target: "Жгут целиком", text: "02.414", material: MARK_KIND_TP80E, place: "kd" })] };
  const g = makeGen(D, S);
  const print = g.getActiveOps().find((o) => o.opKey === KD_PRINT_KEY)!;
  return { tube: print.tutParts!.map((p) => p.art), warnings: g.kdMarkDiaWarnings_() };
}
const rec = (od: string) => cableRecFromFields({ "Марка": CABLE, "Число жил": "8 (4 пары)", "Экран": "U/UTP", "Наружный диаметр, мм": od }, "lan")!;
const T32 = "Трубка термоусаживаемая маркировочная Ø 3,2 мм", T6 = "Трубка термоусаживаемая маркировочная Ø 6 мм";

it("наружный Ø кабеля — из записи БД.ПРОВ (первое число поля)", () => {
  expect([rec("5,2").od, rec("5,2±0,2").od, rec("≈ 6").od, rec("").od]).toEqual([5.2, 5.2, 6, undefined]);
});

it("кабель: трубка по наружному Ø записи БД.ПРОВ, без предупреждения", () => {
  // Ø 5,2 + 0,5 > 3,2 → Ø 6; тонкий кабель Ø 2,4 + 0,5 ≤ 3,2 → Ø 3,2 — Ø взят у кабеля, а не «неизвестен».
  expect(gen({ art: CABLE, qty: 0.45 }, [rec("5,2")])).toEqual({ tube: [T6], warnings: [] });
  expect(gen({ art: CABLE, qty: 0.45 }, [rec("2,4")])).toEqual({ tube: [T32], warnings: [] });
});

it("Ø под меткой неизвестен — трубка Ø 6 и предупреждение, не молча Ø 3,2", () => {
  const warn = ["Ø под меткой «02.414» неизвестен — взята трубка Ø 6"];
  // Кабель без записи БД.ПРОВ (или без наружного Ø) и провод не из таблицы Ø — оба «неизвестен».
  expect(gen({ art: CABLE, qty: 0.45 })).toEqual({ tube: [T6], warnings: warn });
  expect(gen({ art: CABLE, qty: 0.45 }, [rec("")])).toEqual({ tube: [T6], warnings: warn });
  expect(gen({ art: "Выводы сервопривода 24AWG", qty: 0.2 })).toEqual({ tube: [T6], warnings: warn });
});

it("тонкий провод из таблицы Ø — по-прежнему Ø 3,2, без предупреждения", () => {
  expect(gen({ art: "НВ4 0,2 белый", qty: 0.3 })).toEqual({ tube: [T32], warnings: [] });
});

it("предупреждение — в validate(), конфиг собирается", () => {
  const D: GenData = { ...D0, components: [
    { id: "w", type: "Провод", name: "Выводы сервопривода 24AWG", art: "Выводы сервопривода 24AWG", qty: 0.2 },
    { id: "x1", type: "Соед", name: "Розетка DB-9F", art: "DB-9F", qty: 1 }, { id: "x2", type: "Соед", name: "Колодка XH 4", art: "XHP-4", qty: 1 }] };
  const S0 = initState(D);
  const S = { ...S0, advancedLength: true, wires: S0.wires.map((w) => ({ ...w, length: 200 })), mark: true,
    markRows: [newMarkRow({ target: "Жгут целиком", text: "02.501", material: MARK_KIND_TP80E, place: "kd" })] };
  const v = makeGen(D, S).validate();
  expect(v.error).toBe("");
  expect(v.warnings).toContain("Ø под меткой «02.501» неизвестен — взята трубка Ø 6");
});
