// @vitest-environment node
import { describe, expect, it } from "vitest";
import { etkGroupColumns, etkGroupEnds, etkFigLace } from "./etkFigOps";
import { etkShortSteps } from "./etkSheetModel";
import { etkMarkPhase } from "./etkOperation";
import { etkStationTime } from "./etkStationData";
import { harnessOverview } from "./etkPfScheme";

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

describe("обзор изделия: длинный ряд одинаковых разъёмов", () => {
  type Model = Parameters<typeof harnessOverview>[0];
  const conn = (n: number, side: "A" | "B", extra: Partial<Model["conns"][number]> = {}) => ({ label: `X${n}`, side, wires: [n], braidLen: "", tube: "", tubeLen: "", pins: {}, byPin: {}, housing: null, ...extra });
  const model = (count: number, rules: number, odd = 0): Model => ({
    wires: [], endA: {}, endB: {}, splices: [], braidKind: "braid", braid: "", spliceTube: "", spliceTubeLen: "", harnessTube: "", harnessTubeLen: "", rules,
    conns: [conn(100, "A"), ...Array.from({ length: count }, (_, i) => conn(i + 1, "B", i + 1 === odd ? { tube: "ТУТ 8/2" } : {}))],
  });
  const labels = (body: string) => [...body.matchAll(/>X(\d+)</g)].map((m) => Number(m[1])).filter((n) => n < 100);

  it("правила 5: два первых, последний, середина названа диапазоном", () => {
    const body = harnessOverview(model(20, 5)).body;
    expect(labels(body)).toEqual([1, 2, 20]);
    expect(body).toContain("… ещё 17 (X3…X19)");
  });
  it("прежние правила и короткие ряды рисуются целиком, как были", () => {
    expect(labels(harnessOverview(model(20, 4)).body)).toHaveLength(20);
    expect(labels(harnessOverview(model(12, 5)).body)).toHaveLength(12);
    expect(harnessOverview(model(20, 4)).body).not.toContain("ещё");
  });
  it("не такой разъём внутри ряда не прячется", () => {
    const body = harnessOverview(model(20, 5, 7)).body;
    expect(labels(body)).toContain(7);
    expect(body).toContain("… ещё ");
  });
});

describe("метки: свёртка не прячет, куда надевать", () => {
  it("метка, чья надпись не названа в её месте, — отдельным шагом с местом", () => {
    const list = [...marks(3), { text: "X5", target: "Разъём X3 (Штекер)", material: "Метки", place: "на корпусе штекера", qty: "1" }, { text: "НСАМ.1", target: "Изделие", material: "Номер", place: "на трубке", qty: "1" }];
    const steps = etkShortSteps(markOp({ marks: list, markPhase: "install" }), {}).steps.map((s) => s.text);
    expect(steps).toEqual(["Надеть метки X1…X3 (3 шт) на корпусе штекера", "Надеть метку «X5» на Разъём X3 (Штекер), на корпусе штекера", "Надеть метку «НСАМ.1» на Изделие, на трубке"]);
  });
  it("печать называет надписи — там свёртка по надписям", () => {
    const list = [...marks(3), { text: "X5", target: "Разъём X3 (Штекер)", material: "Метки", place: "на корпусе штекера", qty: "1" }];
    expect(etkShortSteps(markOp({ marks: list, markPhase: "print" }), {}).steps.map((s) => s.text)).toEqual(["Напечатать метки X1…X3, X5 (4 шт) — по 1 шт на изделие, Метки"]);
  });
});

describe("время в шапке резки", () => {
  const op = (times: Record<string, string>) => ({ type: "cutWire", times: { operation_seconds: "6.5", setup_seconds: "600", ...times }, time: [{ name: "Провод", norm: "1,39" }] });
  it("правила 5: «на отрез» и «на партию (по скорости станка)»; прежний лист — как был", () => {
    expect(etkStationTime(op({ each_label: "на отрез", batch_label: "на партию (по скорости станка)" })).text.replace(/\s/g, " ")).toBe("7 с на отрез · подготовка 10 мин · на партию (по скорости станка) 1 мин 23 с");
    expect(etkStationTime(op({})).text.replace(/\s/g, " ")).toBe("7 с на шт. · подготовка 10 мин · на партию 1 мин 23 с");
  });
  it("экран (exact): 6,5 с с десятой, у прежней резки подписи «на отрез» / «на партию (по скорости станка)»; печать без exact не меняется", () => {
    expect(etkStationTime(op({}), { exact: true }).text.replace(/\s/g, " ")).toBe("6,5 с на отрез · подготовка 10 мин · на партию (по скорости станка) 1 мин 23 с");
    expect(etkStationTime(op({ each_label: "на отрез" }), { exact: true }).text).toContain("6,5");
    const other = { type: "crimp", times: { operation_seconds: "6.5" }, time: [] };
    expect(etkStationTime(other, { exact: true }).text.replace(/\s/g, " ")).toBe("6,5 с на шт.");
    expect(etkStationTime(other).text.replace(/\s/g, " ")).toBe("7 с на шт.");
  });
});
