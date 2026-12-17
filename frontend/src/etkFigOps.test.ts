import { describe, expect, it } from "vitest";
import { etkFigure } from "./etkDraw";
import { textWidth } from "./etkFigKit";
import { etkFigOps, etkFigOpsKind, etkGroupColumns, etkGroupEnds, etkHousing2rmParts, etkIsGroupOp } from "./etkFigOps";
import {
  OPS_CASES, opsGroup78, opsGroupGap, opsHousing, opsHousingGap, opsLace, opsLaceGap, opsPot, opsPotGap, opsSdrKnown, opsSdrUnknown, opsSeal, opsSealGap, opsTubeLong, opsTubeLongGap,
} from "./etkFigOpsFixtures";

const count = (svg: string, part: string) => svg.split(`data-part="${part}"`).length - 1;
const xOf = (svg: string, part: string) => Number(new RegExp(`data-part="${part}"[^>]*?(?:\\bx="|d="M)([\\d.]+)`).exec(svg)?.[1] ?? NaN);
const FORBIDDEN = /\b(?:null|undefined|NaN)\b|\[object Object\]/;

describe("рисунки операций 389К.3: вид по коду карты", () => {
  it.each([
    [{ type: "lace" }, "lace"], [{ code: "INS_LACE" }, "lace"], [{ type: "pot" }, "pot"], [{ code: "POT_COMPOUND" }, "pot"],
    [{ type: "solderConn", code: "SDR_2RM" }, "sdr2rm"], [{ type: "insHousing", code: "INS_housing_2RM" }, "housing2rm"], [{ code: "INS_SEAL_TUBE" }, "sealTube"], [{ code: "INS_TUT_long" }, "tubeLong"], [{ type: "insTut", code: "INS_TUT" }, null],
    [{ type: "solderConn", code: "SDR_GX16" }, null], [{ type: "insHousing", code: "INS_housing_GX" }, null], [{ type: "solderConn", code: "SDR_BANANA" }, null],
  ])("%j → %s", (operation, kind) => {
    expect(etkFigOpsKind(operation)).toBe(kind);
  });

  it("чужие операции рисунок не берут (null — выбирает прежняя цепочка)", () => {
    expect(etkFigOps({ type: "solderConn", code: "SDR_GX16" })).toBeNull();
  });

  it.each(Object.entries(OPS_CASES))("%s: без служебных слов и с кодом вида", (_name, make) => {
    const svg = etkFigure(make(), 40, {});
    expect(svg).not.toMatch(FORBIDDEN);
  });
});

describe("нитяной бандаж", () => {
  it("оба конца трубки: два бандажа, расстояние из карты у каждого, нитки и ТУТ поверх бандажа", () => {
    const svg = etkFigure(opsLace());
    expect(svg).toContain('data-fig="lace"');
    expect(count(svg, "lace")).toBe(2);
    expect(count(svg, "tube")).toBe(1);
    expect(count(svg, "shrink-over")).toBe(2);
    expect(svg.split("20 мм").length - 1).toBe(2);
    expect(svg).toContain("× 2 места");
    expect(svg).toContain("нитки: Нитки капроновые 93,5 текс");
    expect(svg).toContain("ТУТ 20/10 чёрная L 40 мм: надеть до бандажа, надвинуть на каждый бандаж и усадить");
  });

  it("нет расстояния, ниток и трубки: одно место на рисунке и словами — сколько всего; пробелы плашками, ТУТ не рисуется", () => {
    const svg = etkFigure(opsLaceGap());
    expect(count(svg, "lace")).toBe(1);
    expect(count(svg, "tube")).toBe(0);
    expect(count(svg, "shrink-over")).toBe(0);
    expect(svg).toContain("расстояние — по чертежу");
    expect(svg).toContain("нитки — нет в карте");
    expect(svg).toContain("× 3 места");
    expect(svg).toContain("всего 3 места: у разветвления на X3");
    expect(svg).not.toMatch(/\d+ мм/);
  });

  it("ТУТ — только по полю `cover`: трубка во входе без поля не рисуется и не называется", () => {
    const op = opsLace();
    op.components = [{ art: "Нитки капроновые 93,5 текс", unit: "М." }, { art: "ТУТ 20/10 чёрная", unit: "Шт." }];
    op.fields = { lace: { ...((op.fields as { lace: Record<string, unknown> }).lace), cover: undefined } };
    const svg = etkFigure(op);
    expect(count(svg, "shrink-over")).toBe(0);
    expect(svg).not.toContain("ТУТ");
  });
});

describe("заливка компаундом", () => {
  it("разрез: заглушка на контактах, компаунд из карты, уровень — по чертежу, число мест", () => {
    const svg = etkFigure(opsPot());
    expect(svg).toContain('data-fig="pot"');
    expect(count(svg, "cap")).toBe(1);
    expect(svg).toContain("контакты закрыты");
    expect(svg).toContain("Компаунд Виксинт ПК-68");
    expect(svg).toContain("уровень — по чертежу");
    expect(svg).toContain("× 1 место");
    expect(svg).toContain("X2");
  });

  it("нет компаунда и мест — плашки «нет в карте», число не выдумано", () => {
    const svg = etkFigure(opsPotGap());
    expect(svg).toContain("марка — по чертежу, не задана");
    expect(svg).toContain("число мест — нет в карте");
    expect(svg).not.toContain("× ");
  });
});

describe("пайка разъёма 2РМ / 2РМТ", () => {
  it("раскладка в справочнике есть: торец с контактами и ключом, вид со стороны пайки, трубка на контакт и зачистка из карты", () => {
    const svg = etkFigure(opsSdrKnown());
    expect(svg).toContain('data-fig="sdr2rm"');
    expect(svg).toContain('data-layout="known"');
    expect(svg).toContain("ключ");
    expect(svg).toContain("вид со стороны пайки (чашки к вам)");
    expect(svg).not.toContain("расположение контактов");
    expect(svg).toContain("ТУТ 4/2 белая");
    expect(svg).toContain("зачистка 6,0 мм");
  });

  it("раскладки нет: ни одного контакта на торце, «расположение контактов — по чертежу»; трубки нет — плашка; рисунок есть и у 10 проводов", () => {
    const svg = etkFigure(opsSdrUnknown());
    expect(svg).toContain('data-layout="unknown"');
    expect(svg).toContain("расположение контактов");
    expect(svg).toContain("— по чертежу");
    expect(svg).not.toMatch(/<circle[^>]*data-part="contact"/);
    expect(svg).toContain("трубка на контакт — нет в карте");
    expect(svg).not.toContain("зачистка");
  });
});

describe("монтаж патрубка 2РМ / 2РМТ", () => {
  it("детали по ролям из комплектующих; порядок на жгуте: зажим, уплотнение, патрубок, разъём; стрелки к разъёму", () => {
    expect(etkHousing2rmParts(opsHousing()).parts).toEqual({ clamp: ["Зажим 2РМ22"], seal: ["Трубка ТВ-40 Ø6"], backshell: ["Патрубок 2РМ22 прямой"] });
    const svg = etkFigure(opsHousing());
    expect(svg).toContain('data-fig="housing2rm"');
    const [clamp, seal, shell, conn] = ["clamp", "seal", "backshell", "connector"].map((part) => xOf(svg, part));
    expect(clamp).toBeLessThan(seal);
    expect(seal).toBeLessThan(shell);
    expect(shell).toBeLessThan(conn);
    expect(svg.split('data-role="move"').length - 1).toBe(3);
    expect(svg).not.toContain("нет в карте");
  });

  it("деталей нет в комплектующих: патрубок и зажим — «из комплекта разъёма» обычным видом (не красным «нет в карте»); уплотнение не рисуется", () => {
    const svg = etkFigure(opsHousingGap());
    expect(count(svg, "seal")).toBe(0);
    expect(svg).not.toContain("нет в карте");
    expect(svg.split("из комплекта разъёма").length - 1).toBe(2);
    expect(svg).not.toContain('stroke-dasharray="6 4"');
  });

  it("пайка 2РМ: ТУТ на чашки и длина — своя трубка разъёма из сборки (`cupTube` операции пайки), не отрезок ветви", async () => {
    const { etkFigOps } = await import("./etkFigOps");
    const config = { ops: [
      { type: "cutTut", opKey: "cutTubes", tutParts: [{ art: "ТУТ 2/1мм, черная", count: 8, len: "300" }, { art: "ТУТ 2/1мм, черная", count: 48, len: "10" }] },
      { type: "solderConn", opKey: "solderConnA1", cupTube: { art: "ТУТ 2/1мм, черная", name: "ТУТ 2/1мм, черная", len: "10" } },
    ] };
    const op = { position: 1, type: "solderConn", opKey: "solderConnA1", code: "SDR_2RM", card: { name: "Пайка", steps: [] }, components: [], fields: { wires: [] } };
    const svg = etkFigOps(op, config)!;
    expect(svg).toContain("ТУТ 2/1мм, черная, 10 мм");
    expect(svg).not.toContain("300 мм");
    expect(svg).not.toContain("трубка на контакт — нет в карте");
    expect(etkFigOps({ ...op, opKey: "solderConnB1" }, config)!).toContain("трубка на контакт — нет в карте");
  });

  it("незнакомая деталь — списком, без места на жгуте", () => {
    const op = opsHousing();
    op.components = [...(op.components as unknown[]), { art: "Шайба 22", unit: "Шт." }];
    expect(etkFigure(op)).toContain("ещё в комплекте: Шайба 22 — место по чертежу");
  });
});

describe("уплотнение входа скрученной трубкой", () => {
  it("вход патрубка в разрезе, трубка из комплектующих, положение — по чертежу", () => {
    const svg = etkFigure(opsSeal());
    expect(svg).toContain('data-fig="sealTube"');
    expect(svg).toContain("Трубка ТВ-40 Ø6");
    expect(svg).toContain("положение от торца — по чертежу");
  });
  it("трубки нет — плашка", () => {
    expect(etkFigure(opsSealGap())).toContain("трубка — нет в карте");
  });
});

describe("монтаж длинной трубки", () => {
  it("концы защищены, трубка со свободного конца, расстояние от разъёма — по чертежу, длина и материал — из операции", () => {
    const svg = etkFigure(opsTubeLong());
    expect(svg).toContain('data-fig="tubeLong"');
    expect(svg).toContain("концы защищены");
    expect(svg).toContain("по чертежу");
    expect(svg).toContain("L 1400 мм");
    expect(svg).toContain("Трубка ПВХ ТВ-40 Ø12");
    expect(svg).not.toContain("нет в карте");
  });
  it("подпись «по чертежу» стоит между выносными линиями, не на пунктире конца трубки; при любой длине и без неё", () => {
    for (const op of [opsTubeLong(), { ...opsTubeLong(), fields: { wrapLen: "4000" } }, opsTubeLongGap()]) {
      const svg = etkFigure(op);
      const tubeEnd = xOf(svg, "tube") + Number(/data-part="tube"[^>]*?width="([\d.]+)"/.exec(svg)![1]);
      const label = /data-role="gap-label"/.exec(svg) && /<text x="([\d.]+)"[^>]*data-role="gap-label"/.exec(svg)!;
      const x = Number(label![1]), half = textWidth("по чертежу", 15) / 2;
      expect(x - half).toBeGreaterThan(tubeEnd + 6);   // правее выносной линии конца трубки
      expect(x + half).toBeLessThan(xOf(svg, "reference") - 6); // левее разъёма
    }
  });
  it("лист ЭТК: длина и материал — из `fields.tubeLen` / `fields.tubeName` сборщика", () => {
    const svg = etkFigure({ ...opsTubeLongGap(), fields: { tubeLen: "1400", tubeName: "Трубка ТВ-40 12мм" } });
    expect(svg).toContain("L 1400 мм");
    expect(svg).toContain("Трубка ТВ-40 12мм");
  });
  it("слой ТУТ: длина слоя (`tubeLen`) и материал слоя; не из карты — плашки «нет в карте»", () => {
    const layer = { ...opsTubeLongGap(), fields: { tubeLen: "300", shrinkMaterials: [{ art: "ТУТ 16/8мм, черная", name: "ТУТ 16/8мм, черная" }] } };
    const svg = etkFigure(layer);
    expect(svg).toContain("L 300 мм");
    expect(svg).toContain("ТУТ 16/8мм, черная");
    const gap = etkFigure(opsTubeLongGap());
    expect(gap).toContain("длина — нет в карте");
    expect(gap).toContain("трубка — нет в карте");
  });
});

describe("операция «× N»: таблица концов", () => {
  it("78 строк — три столбца, обозначение не разрывается между столбцами", () => {
    const rows = etkGroupEnds(opsGroup78());
    expect(rows).toHaveLength(78);
    const columns = etkGroupColumns(rows);
    expect(columns).toHaveLength(3);
    const labels = columns.map((column) => column.map((block) => block.label));
    expect(new Set(labels.flat()).size).toBe(26);
    expect(labels.flat()).toHaveLength(26);
    columns.forEach((column) => expect(column.reduce((sum, block) => sum + block.rows.length, 0)).toBeLessThanOrEqual(27));
  });

  it("мало строк — один столбец, до 40 — два", () => {
    expect(etkGroupColumns(etkGroupEnds(opsGroupGap()))).toHaveLength(1);
    expect(etkGroupColumns(etkGroupEnds(opsGroup78()).slice(0, 30))).toHaveLength(2);
  });

  it("пайка «× N» разъёмов на несколько контактов: рисунок разъёма один раз — по контактам первого конца, «× 26 концов»", () => {
    expect(etkIsGroupOp(opsGroup78())).toBe(true);
    const svg = etkFigure(opsGroup78());
    expect(svg).toContain('data-fig="solder"');
    expect(count(svg, "contact")).toBe(3);
    expect(svg).toContain("× 26 концов");
    expect(svg).toContain("X11");
    expect(svg).not.toMatch(FORBIDDEN);
    expect(etkIsGroupOp({ ...opsGroup78(), type: "prsTerm" })).toBe(false);
    expect(etkGroupEnds({ type: "lace", fields: { groupEnds: [{ label: "X1" }] } })).toEqual([]);
  });
});

/** «× 78» одноконтактных концов (выдуманный жгут): штекер на каждом проводе. */
const banana78 = (extra: Record<string, unknown> = {}) => ({
  position: 13, type: "solderConn", code: "SDR_BANANA", opKey: "solderConnB1G", connector: "X1…X78", connector_article: "Штекер Ш-4 banana",
  card: { steps: [] }, components: [{ art: "Штекер Ш-4 banana", name: "", norm: "156", unit: "Шт." }],
  fields: { wires: [{ art: "МГТФ 0,2", name: "МГТФ 0,2", qty: 78, length: 2000 }],
    groupEnds: Array.from({ length: 78 }, (_x, i) => ({ label: `X${i + 1}`, wire: "МГТФ 0,2", pin: "1" })) }, ...extra,
});
const groupConfig = { ops: [{ opKey: "solderConnB1G", type: "solderConn", stripMm: "5", cupTube: { art: "ТУТ 2/1", name: "ТУТ 2/1", len: "10" } }] };

describe("«× N» одноконтактных концов (G3): работа на одном конце, не жгут", () => {
  it("один контакт с чашкой, жила с длиной зачистки, корпус штекера и ТУТ ждут на проводе, «× 78 концов»", () => {
    const svg = etkFigure(banana78(), 2, { config: groupConfig });
    expect(svg).toContain('data-fig="group-solder"');
    expect(count(svg, "contact")).toBe(1);
    expect(count(svg, "cup")).toBe(1);
    expect(svg).toContain("× 78 концов");
    expect(svg).toContain("зачистка 5 мм");
    expect(count(svg, "sleeve-wait")).toBe(1);
    expect(svg).toContain("ТУТ 2/1, 10 мм");
    expect(svg).not.toMatch(/X7\d/);
    expect(svg).not.toMatch(FORBIDDEN);
  });

  it("без длины зачистки — «нет в карте»; без трубки — трубки нет; не банан — без корпуса штекера", () => {
    const svg = etkFigure({ ...banana78(), code: "SDR_НК", connector_article: "Наконечник НК-2" }, 2, {});
    expect(svg).toContain("зачистка — нет в карте");
    expect(count(svg, "tube-wait")).toBe(0);
    expect(count(svg, "sleeve-wait")).toBe(0);
  });

  it("заливка одноконтактных концов: один контакт в своём корпусе, концы — таблицей операции", () => {
    const op = { ...opsPot(), fields: { pot: { places: 78, material: "Компаунд К-1" }, groupEnds: banana78().fields.groupEnds } };
    expect(etkGroupEnds(op)).toHaveLength(78);
    const svg = etkFigure(op);
    expect(svg).toContain('data-fig="pot"');
    expect(count(svg, "contact")).toBe(1);
    expect(svg).toContain("× 78 мест");
    expect(svg).toContain("Компаунд К-1");
    expect(svg).not.toContain("заглушка");
    // Без таблицы концов — прежний разрез разъёма.
    expect(count(etkFigure(opsPot()), "contact")).toBe(3);
  });
});
