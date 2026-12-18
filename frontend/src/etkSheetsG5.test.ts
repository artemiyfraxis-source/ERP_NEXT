// @vitest-environment node
import { describe, expect, it } from "vitest";
import { etkGroupColumns, etkGroupEnds, etkFigLace } from "./etkFigOps";
import { etkShortSteps } from "./etkSheetModel";
import { etkMarkPhase } from "./etkOperation";

/* Листы G5 (18.12): другой конец провода, фаза меток, свёрнутые метки, бандаж «нет в карте». Данные выдуманы. */
type Row = Record<string, unknown>;
const marks = (n: number): Row[] => Array.from({ length: n }, (_, i) => ({ text: `X${i + 1}`, target: `Разъём X${i + 1} (Штекер)`, material: "Метки", place: "на корпусе штекера", qty: "1", batch: "2" }));
const markOp = (fields: Row): Row => ({ type: "insMark", code: "INS_MARK_AUTO", title: "Установка флажковой маркировки", fields, card: { name: "Установка флажковой маркировки", steps: [] }, result: [] });

describe("таблица концов «× N»", () => {
  const rows = Array.from({ length: 30 }, (_, i) => ({ epId: `e${i}`, label: `X${i + 1}`, wire: "МГТФ 0,2", pin: "1", other: `X7:${i + 1}` }));
  it("читает другой конец; у прежнего листа поля нет и столбцов три на 78 строк", () => {
    const op = { type: "solderConn", fields: { groupEnds: rows } };
    expect(etkGroupEnds(op)[2]).toEqual({ label: "X3", wire: "МГТФ 0,2", pin: "1", other: "X7:3" });
    const old = { type: "solderConn", fields: { groupEnds: rows.map(({ other: _other, ...rest }) => rest) } };
    expect(etkGroupEnds(old).every((row) => row.other === "")).toBe(true);
    const many = (other: boolean) => etkGroupColumns(Array.from({ length: 78 }, (_, i) => ({ label: `X${i + 1}`, wire: "W", pin: "1", other: other ? "X7:1" : "" })));
    expect(many(false)).toHaveLength(3);
    expect(many(true)).toHaveLength(2); // с четвёртым столбцом — по два, чтобы читалось на 1366
  });
});

describe("метки операции", () => {
  it("фаза из листа: печать — печатают, а не надевают; без поля работает прежний вывод по слову в названии", () => {
    expect(etkMarkPhase(markOp({ marks: marks(3), markPhase: "print" }))).toBe("print");
    const old = markOp({ marks: marks(3) });
    expect(etkMarkPhase(old)).toBe("install"); // «Установка…» в названии — как читались выданные листы
    expect(etkShortSteps(old, {}).steps.map((s) => s.text)[0]).toBe("Надеть метку «X1» на Разъём X1 (Штекер), на корпусе штекера");
  });

  it("лист правил 5 сворачивает одинаковые метки подряд в один шаг", () => {
    const steps = (phase: string, n: number) => etkShortSteps(markOp({ marks: [...marks(n), { text: "ДН.1", target: "Изделие", material: "Номер", place: "на трубке", qty: "1" }], markPhase: phase }), {}).steps.map((s) => s.text);
    expect(steps("print", 78)).toEqual(["Напечатать метки X1…X78 (78 шт) — по 1 шт на изделие, Метки", "Напечатать «ДН.1» — 1 шт на изделие, Номер"]);
    expect(steps("install", 78)[0]).toBe("Надеть метки X1…X78 (78 шт) на корпусе штекера");
    expect(steps("install", 2)).toEqual(["Надеть метки X1, X2 (2 шт) на корпусе штекера", "Надеть метку «ДН.1» на Изделие, на трубке"]);
  });
});

describe("бандаж", () => {
  it("расстояния нет в карте — рисунок говорит так; без поля — «по чертежу», как было", () => {
    const op = (lace: Row) => ({ type: "lace", code: "INS_LACE", fields: { lace } });
    expect(etkFigLace(op({ places: 1, end: "конец трубки на стволе со стороны В", distanceMm: "", distanceText: "нет в карте", material: "Нитки" }))).toContain("расстояние — нет в карте");
    expect(etkFigLace(op({ places: 1, end: "оба конца трубки X на стволе", distanceMm: "", material: "Нитки" }))).toContain("расстояние — по чертежу");
  });
});
