import { describe, expect, it } from "vitest";
import { etkDrawPinout, etkFigure, type EtkHousing } from "./etkDraw";
import { pinCoreColor, withCoreColors } from "./etkCoreColors";

// Карта выданной ТК (КБ1): кабель UL2527 28AWG на 4 жилы, цвета заданы в генераторе, разъём 5 позиций, 4 использованы.
// Номер проекта и артикулы обезличены, как в прежних фикстурах.
const housing: EtkHousing = { title: "Connfly DS1071", art: "I-DS1071-SCB01X5", rows: 1, cols: 5, n: 5, kind: "grid", color: "#efe6cf", latch: "ramp",
  cavity: "square", labels: null, grid: [[1, 2, 3, 4, 5]], round: null, conf: "high", note: "", pitch: 2.54 };
const wire = { art: "UL2527 28AWG", name: "UL2527 28AWG", qty: 1, length: 420, pins: [1, 2, 3, 4] };
const links = [1, 2, 3, 4].map((pin) => ({ pin, wire: "UL2527 28AWG", dir: "to", peer: { end: "В1", pin, conn: "I-DS1071-SCB01X5", label: "" } }));
const document = (config: Record<string, unknown> = {}) => ({
  build_config: {
    wires: [{ art: "UL2527 28AWG", name: "UL2527 28AWG", qty: 1, cores: 4, length: 420, coreColors: ["красный", "белый", "зелёный", "чёрный"] }],
    ...config,
  },
  operations: [{ type: "insTerm", housing, fields: { wires: [wire], links, pinout: true } }],
});
const fills = (svg: string) => [...svg.matchAll(/fill="(#[0-9a-f]{6})"/gi)].map((m) => m[1].toLowerCase());

describe("цвета жил многожильного кабеля в монтаже (545К.9)", () => {
  it("без цветов в карточке эскиз серый — как было", () => {
    const svg = etkFigure(document().operations[0] as never);
    expect(svg).toContain("UL2527 28AWG");
    expect(svg).toContain("→ 1");
    expect(svg).toContain('stroke="#6b7c86"');
  });

  it("жилы красят гнёзда на торце и квадраты легенды, в легенде есть название цвета", () => {
    const [op] = withCoreColors(document().operations, document());
    const svg = etkFigure(op as never);
    ["#d93a32", "#ffffff", "#2e9e4f", "#222222"].forEach((hex) => expect(fills(svg)).toContain(hex));
    expect(svg).toContain("UL2527 28AWG, красный");
    expect(svg).toContain("UL2527 28AWG, чёрный");
    expect(svg).not.toContain("#6b7c86");
    // Список «провод → гнездо»: по строке на контакт, образец провода — цветом своей жилы.
    const list = [...svg.matchAll(/stroke="(#[0-9a-f]{6})" stroke-width="10"/gi)].map((m) => m[1].toLowerCase());
    expect(list).toEqual(["#d93a32", "#ffffff", "#2e9e4f", "#222222"]);
  });

  it("свои цвета (colorHex) красят по hex", () => {
    const doc = document({ wires: [{ art: "UL2527 28AWG", name: "UL2527 28AWG", qty: 1, cores: 4, coreColors: ["болотный", "белый", "", "чёрный"] }], colorHex: { болотный: "#6b7a3a" } });
    const [op] = withCoreColors(doc.operations, doc);
    const wires = (op.fields as { wires: Array<Record<string, unknown>> }).wires;
    expect(pinCoreColor(wires[0], 1)).toBe("#6b7a3a");
    expect(pinCoreColor(wires[0], 3)).toBe("");
    expect(fills(etkDrawPinout(op as never))).toContain("#6b7a3a");
  });

  it("цвета по распиновке (pinout.cores), если у кабеля нет coreColors", () => {
    const doc = document({ wires: [{ art: "UL2527 28AWG", name: "UL2527 28AWG", qty: 1, cores: 4 }],
      pinout: { cores: [{ pos: 0, unit: 0, color: "красный" }, { pos: 0, unit: 1, color: "белый" }] } });
    const [op] = withCoreColors(doc.operations, doc);
    const wires = (op.fields as { wires: Array<Record<string, unknown>> }).wires;
    expect([1, 2, 3, 4].map((pin) => pinCoreColor(wires[0], pin))).toEqual(["#d93a32", "#ffffff", "", ""]);
  });

  it("одиночные провода без цветов жил остаются как были, операция — тем же объектом", () => {
    const doc = { build_config: { wires: [{ art: "красный", qty: 1, cores: 1 }] }, operations: [{ type: "insTerm", housing, fields: { wires: [{ art: "красный", pins: [1] }] } }] };
    expect(withCoreColors(doc.operations, doc)[0]).toBe(doc.operations[0]);
    expect(etkDrawPinout(doc.operations[0] as never)).toContain("конт. 1 — красный");
  });
});

describe("одноимённые кабели разной длины (КБ16)", () => {
  const cable = (length: string, coreColors: string[]) => ({ art: "UL2527 28AWG", name: "UL2527 28AWG", qty: 1, cores: 2, length, coreColors });
  const op = (length: string | number | undefined, pins: number[]) => ({ type: "insTerm", fields: { wires: [{ art: "UL2527 28AWG", name: "UL2527 28AWG", ...(length === undefined ? {} : { length }), pins }] } });
  const colors = (operation: unknown) => (operation as { fields: { wires: Array<{ coreColors: string[] }> } }).fields.wires[0].coreColors;

  it("строка кабеля выбирается по названию и длине, а не по порядку операций", () => {
    const doc = { build_config: { wires: [cable("420", ["красный", "белый"]), cable("1 250", ["зелёный", "синий"])] } };
    // Операции идут в обратном порядке: порядок подсказал бы первую строку обеим.
    const [long, short] = withCoreColors([op("1250", [1, 2]), op(420, [1, 2])], doc);
    expect(colors(long)).toEqual(["зелёный", "синий"]);
    expect(colors(short)).toEqual(["красный", "белый"]);
  });

  it("длина с запятой сравнивается как число; одинаковая длина и неизвестная — по порядку внутри операции, как раньше", () => {
    const two = (...lengths: Array<string | undefined>) => ({ type: "insTerm", fields: { wires: lengths.map((length, k) => ({ art: "UL2527 28AWG", name: "UL2527 28AWG", ...(length ? { length } : {}), pins: [k * 2 + 1, k * 2 + 2] })) } });
    const wiresOf = (operation: unknown) => (operation as { fields: { wires: Array<{ coreColors: string[] }> } }).fields.wires.map((item) => item.coreColors);
    const same = { build_config: { wires: [cable("420,0", ["красный", "белый"]), cable("420", ["зелёный", "синий"])] } };
    expect(wiresOf(withCoreColors([two("420", "420")], same)[0])).toEqual([["красный", "белый"], ["зелёный", "синий"]]);
    const mixed = { build_config: { wires: [cable("420", ["красный", "белый"]), cable("1250", ["зелёный", "синий"])] } };
    expect(wiresOf(withCoreColors([two(undefined, undefined), two("999", "999")], mixed)[0])).toEqual([["красный", "белый"], ["зелёный", "синий"]]);
    expect(wiresOf(withCoreColors([two(undefined, undefined), two("999", "999")], mixed)[1])).toEqual([["красный", "белый"], ["зелёный", "синий"]]);
  });
});

describe("одноимённые строки одной длины с разным количеством (663К.2 КБ18)", () => {
  const row = (qty: number) => ({ art: "Жгут с розеткой", name: "Жгут с розеткой", qty, length: 160 });
  const op = (qty: number | undefined, pins: number[]) => ({ type: "insTerm", fields: { wires: [{ art: "Жгут с розеткой", name: "Жгут с розеткой", ...(qty === undefined ? {} : { qty }), length: 160, pins }] } });
  const netsOf = (operation: unknown) => (operation as { fields: { wires: Array<{ coreNets?: string[] }> } }).fields.wires[0].coreNets;
  const nets = [["RX+", "RX-", "TX+", "TX-"], ["U0V", "URX", "UTX"]].flatMap((names, pos) => names.map((net, unit) => ({ pos, unit, net })));
  const doc = { build_config: { wires: [row(4), row(3)], pinout: { nets } } };

  it("строка выбирается по количеству: у каждой колодки свои цепи", () => {
    const [eth, uart] = withCoreColors([op(4, [1, 2, 3, 4]), op(3.0, [2, 3, 4])], doc);
    expect(netsOf(eth)).toEqual(["RX+", "RX-", "TX+", "TX-"]);
    expect(netsOf(uart)).toEqual(["U0V", "URX", "UTX"]);
  });

  it("количество не совпало ни с одной строкой или не записано — первая подходящая строка, как раньше", () => {
    expect(netsOf(withCoreColors([op(7, [1, 2, 3, 4])], doc)[0])).toEqual(["RX+", "RX-", "TX+", "TX-"]);
    expect(netsOf(withCoreColors([op(undefined, [1, 2, 3, 4])], doc)[0])).toEqual(["RX+", "RX-", "TX+", "TX-"]);
  });
});
