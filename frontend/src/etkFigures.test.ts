import { describe, expect, it } from "vitest";
import { etkFigure } from "./etkDraw";
import { etkFigBatch } from "./etkFigContext";
import { figSolder, figSolderGap, DOC_CASES, FIG_CTX, figSplice, figSpliceCtx, figSpliceGap, figSpliceStrip, FIG_BATCH, figHousing, figHousing20, figHousing20Gap, figHousingGap, figTubeCut, figTubeCutGap, figCrimp, figCrimpCalc, figCrimpGap, figCut, figCutGap, figLug, figLugGap } from "./etkFigFixtures";

const dom = (svg: string) => new DOMParser().parseFromString(svg, "image/svg+xml");
const chips = (svg: string, kind = "gap") => [...dom(svg).querySelectorAll(`[data-chip="${kind}"] text`)].map((node) => node.textContent);
const words = (svg: string) => [...dom(svg).querySelectorAll("text")].map((node) => node.textContent);

describe("рисунок резки (рендер 01)", () => {
  it("рисует провод каждой строкой своим цветом, с именем из карты, длиной, допуском и зачисткой концов", () => {
    const svg = etkFigure(figCut(), FIG_BATCH);
    expect(dom(svg).querySelector("parsererror")).toBeNull();
    expect(svg).toContain('data-fig="cut"');
    expect(words(svg)).toEqual(expect.arrayContaining(["W1 красный 0,5", "W2 чёрный 0,5", "420 ±3 мм", "380 ±3 мм", "260 ±3 мм", "140 ±3 мм", "3,2", "5,0", "40 шт на партию"]));
    expect(svg).toContain('stroke="#d7322d"');
    expect(svg.match(/data-end="A:strip"/g)).toHaveLength(4);
    expect(chips(svg)).toEqual([]);
  });

  it("штук на партию = штук на изделие × тираж; тираж неизвестен — «на изделие»", () => {
    const op = (qty: number) => ({ type: "cutWireStrip", fields: { wires: [{ name: "W1 красный 0,5", art: "W1 красный 0,5", length: "420", qty }], cutTolerance: "±3", strip: { a: true, lenA: "3" } } });
    expect(words(etkFigure(op(1), 60))).toContain("60 шт на партию");
    expect(words(etkFigure(op(2), 60))).toContain("120 шт на партию");
    expect(words(etkFigure(op(1), 0))).toContain("1 шт на изделие");
    expect(words(etkFigure(op(2), 0))).toContain("2 шт на изделие");
    expect(words(etkFigure(op(2), 0)).join("|")).not.toContain("на партию");
  });

  it("тираж берётся как у сборщика: partQty конфигурации, иначе kit.part_quantity", () => {
    expect(etkFigBatch({ build_config: { partQty: 60 }, kit: { part_quantity: "" } })).toBe(60);
    expect(etkFigBatch({ kit: { part_quantity: "60 шт" } })).toBe(60);
    expect(etkFigBatch({ kit: { part_quantity: "12,5" }, build_config: {} })).toBe(12.5);
    expect(etkFigBatch({})).toBe(0);
  });

  it("длина провода в масштабе: короткий короче длинного", () => {
    const svg = etkFigure(figCut());
    const dims = [...dom(svg).querySelectorAll('[data-role="dimension"] line:nth-of-type(3)')].map((line) => Number(line.getAttribute("x2")) - Number(line.getAttribute("x1")));
    expect(dims[0]).toBeGreaterThan(dims[3]);
    expect(dims[0] / dims[3]).toBeCloseTo(420 / 140, 1);
  });

  it("нет числа — плашка «нет в карте» на своём месте, числа не выдумываются", () => {
    const svg = etkFigure(figCutGap());
    expect(chips(svg)).toEqual(expect.arrayContaining(["зачистка Б — нет в карте", "длина — нет в карте"]));
    expect(words(svg)).not.toContain("5,0");
    expect(words(svg).join("|")).not.toMatch(/undefined|NaN/);
  });

  it("нет проводов или ни у одного нет длины — прежний эскиз, не пустая рамка", () => {
    const noLength = etkFigure({ type: "cutWire", fields: { wires: [{ name: "ПВАМ 0,5 черный", art: "ПВАМ 0,5 черный", qty: 2 }] } });
    expect(noLength).not.toContain('data-fig="cut"');
    expect(noLength).toContain("L: нет в карте");
  });

  it("много проводов — компактные строки, проводов больше 40 — «и ещё N»", () => {
    const wires = Array.from({ length: 45 }, (_, i) => ({ name: `ПВ3 ${i + 1} красный`, art: `ПВ3 ${i + 1} красный`, length: "100", qty: 1 }));
    const svg = etkFigure({ type: "cutWire", fields: { wires, cutTolerance: "±3" } });
    expect(svg).toContain('data-fig="cut"');
    expect(words(svg)).toContain("и ещё 5 проводов");
  });

  it("лужёный и обжатый концы — своими рисунками, терминал называется по карте", () => {
    const op = { type: "cutWireCrimp", code: "CUT_WIRE+1crimp", components: [{ art: "T-X1", unit: "Шт." }], fields: { wires: [{ name: "W1 красный 0,5", art: "W1 красный 0,5", length: "200", qty: 2 }], cutTolerance: "±2", strip: { b: true, lenB: "4" } } };
    const svg = etkFigure(op);
    expect(svg).toContain('data-end="A:crimp"');
    expect(svg).toContain('data-end="B:strip"');
    expect(words(svg)).toContain("T-X1");
  });
});

describe("рисунок обжима открытого контакта (рендер 02)", () => {
  it("норма изготовителя: высота, отрыв, зачистка, аппликатор и артикул — из карты, без «расч.»", () => {
    const svg = etkFigure(figCrimp());
    expect(words(svg)).toEqual(expect.arrayContaining(["W1 красный 0,5", "T-DS1071-SC600", "0,68–0,73", "не менее 29,4 Н", "зачистка 3,2 мм", "аппликатор A14"]));
    expect(chips(svg, "calc")).toEqual([]);
    expect(chips(svg, "warn")).toEqual([]);
  });

  it("расчётная норма — серая плашка «расч.»", () => {
    expect(chips(etkFigure(figCrimpCalc()), "calc")).toEqual(["расч."]);
  });

  it("нет нормы там, где замер, — «⚠ нет нормы»; нет зачистки и отрыва — плашки «нет в карте»", () => {
    const svg = etkFigure(figCrimpGap());
    expect(chips(svg, "warn")).toEqual(["⚠ нет нормы"]);
    expect(chips(svg)).toEqual(expect.arrayContaining(["зачистка — нет в карте", "не менее — нет в карте"]));
  });

  it("величину, которую карта не меряет и числа нет, не рисует", () => {
    const op = figCrimpGap() as { card: unknown };
    op.card = { steps: [{ kind: "Контроль", text: "Осмотр." }] };
    const svg = etkFigure(op as never);
    expect(words(svg)).not.toContain("Отрыв");
    expect(words(svg)).not.toContain("Сечение обжима по жиле");
  });

  it("записей обжима несколько — остальные сечения строками под нормой", () => {
    const op = figCrimp() as { fields: { crimpEnds: unknown[] } };
    op.fields.crimpEnds.push({ ends: ["A"], art: "T-DS1071-SC600", wire: "W9", section: "0,2", crimpHeight: "0,6", pullForce: "20", strip: "3,2" });
    expect(words(etkFigure(op as never))).toContain("0,2 мм² · 0,6 мм · не менее 20 Н");
  });
});

describe("рисунок изолированного наконечника (рендер 03)", () => {
  it("манжета по сечению провода, «← у вас», отрыв; высоты обжима нет", () => {
    const svg = etkFigure(figLug());
    expect(svg).toContain('data-part="cuff"');
    expect(svg).toContain('fill="#d9473f"');
    expect(words(svg)).toEqual(expect.arrayContaining(["НКИ 1,0-5", "манжета красная", "← у вас", "не менее 49 Н", "зачистка 6,0 мм"]));
    expect(svg).not.toContain("data-crimp-height");
  });

  it("нет сечения — серая манжета, «сечение — нет в карте», цвет не угадывается", () => {
    const svg = etkFigure(figLugGap());
    expect(svg).not.toContain('fill="#d9473f" stroke="#333" stroke-width="1.8"');
    expect(words(svg)).toContain("цвет манжеты не определён");
    expect(words(svg)).not.toContain("← у вас");
    expect(chips(svg)).toEqual(expect.arrayContaining(["сечение — нет в карте", "зачистка — нет в карте", "не менее — нет в карте"]));
  });
});

describe("рисунок монтажа в колодку (рендер 04)", () => {
  it("колодка серии с цветами проводов в занятых гнёздах и список «провод → гнездо»", () => {
    const svg = etkFigure(figHousing());
    expect(svg).toContain('data-fig="housing"');
    expect(words(svg)).toEqual(expect.arrayContaining(["W1 красный 0,5", "→ 1", "→ 4", "Провод → гнездо"]));
    expect(chips(svg)).toEqual([]);
    // размера до метки нет: в карте операции монтажа этого положения нет
    expect(svg).not.toContain('data-role="dimension"');
  });

  it("у провода нет гнезда — плашка «гнездо — нет в карте», номер не выдумывается", () => {
    const svg = etkFigure(figHousingGap());
    expect(chips(svg)).toContain("гнездо — нет в карте");
    expect(words(svg).filter((word) => /^→ \d$/.test(word ?? ""))).toHaveLength(3);
  });

  it("колодка на 20 гнёзд: остальные гнёзда — одной плашкой, не стеной «пусто»", () => {
    const svg = etkFigure(figHousing20());
    expect(chips(svg, "calc")).toEqual(["остальные 12 гнёзд пусты"]);
    expect(svg).not.toContain("конт. 2 — пусто");
  });

  it("20 гнёзд, у W7 нет гнезда: пустых на одно меньше и сказано, кто занят", () => {
    const svg = etkFigure(figHousing20Gap());
    expect(chips(svg, "calc")).toEqual(["12 гнёзд пусты, одно занято W7"]);
    expect(chips(svg)).toContain("гнездо — нет в карте");
  });

  it("проводов больше десяти — список идёт вторым столбцом", () => {
    const op = figHousing20() as { fields: { wires: Array<Record<string, unknown>> } };
    op.fields.wires = Array.from({ length: 12 }, (_, i) => ({ name: `W${i + 1} красный 0,5`, art: `W${i + 1} красный 0,5`, pins: [i + 1] }));
    const xs = new Set([...dom(etkFigure(op as never)).querySelectorAll("path")].map((p) => p.getAttribute("d")?.match(/^M(\d+),/)?.[1]).filter((x) => Number(x) >= 500));
    expect(xs.size).toBeGreaterThanOrEqual(2);
  });

  it("распиновки нет ни у одного провода — прежний эскиз", () => {
    const op = figHousing() as { fields: { wires: Array<Record<string, unknown>> } };
    op.fields.wires = op.fields.wires.map((wire) => ({ ...wire, pins: [] }));
    expect(etkFigure(op as never)).not.toContain('data-fig="housing"');
  });
});

describe("рисунок резки трубок и оплётки (рендер 09)", () => {
  it("кусок в масштабе длины, допуск, число на партию = на изделие × тираж", () => {
    const svg = etkFigure(figTubeCut(), FIG_BATCH);
    expect(words(svg)).toEqual(expect.arrayContaining(["12 ±1 мм", "150 ±1 мм", "× 80 шт", "× 40 шт"]));
    expect(svg).toContain('data-part="braid"');
    const widths = [...dom(svg).querySelectorAll("rect[data-part]")].map((rect) => Number(rect.getAttribute("width")));
    expect(widths[3] / widths[0]).toBeCloseTo(150 / 12, 0);
  });

  it("название материала — полное, с цветом, как в карте", () => {
    const svg = etkFigure(figTubeCut(), FIG_BATCH);
    expect(words(svg)).toEqual(expect.arrayContaining(["ТУТ 3/1,5 белая", "ТУТ 6/2 прозрачная"]));
  });

  it("тираж неизвестен — число на изделие, без умножения", () => {
    const svg = etkFigure(figTubeCut());
    expect(words(svg)).toContain("× 2 шт на изделие");
  });

  it("нет длины — кусок с рваным краем и плашка, длина не выдумывается", () => {
    const svg = etkFigure(figTubeCutGap(), FIG_BATCH);
    expect(chips(svg)).toEqual(["длина — нет в карте"]);
  });

  it("печать маркировочной трубки остаётся прежним эскизом", () => {
    const svg = etkFigure({ type: "cutTut", code: "PRINT_MARK_TUBE", fields: { tutParts: [{ art: "ТУТ 3/1,5", count: 2, len: "12", text: "А6" }] } });
    expect(svg).not.toContain('data-fig="tubecut"');
  });
});

describe("тот же рисунок — в печати листа операции", () => {
  it("печать листа операции и окно увеличения получают тот же SVG, что экран", async () => {
    const { etkStationDocumentHtml } = await import("./etkPrintStation");
    const card = { id: "t", project: "P-1", item_index: "КБ1", product_name: "Жгут", revision: 1, status: "Выдана",
      document: { kit: { part_quantity: "40" }, operations: [{ position: 1, ...figCut(), card: { name: "Резка", steps: [], tooling: [] } }, { position: 2, ...figTubeCut(), card: { name: "Резка трубок", steps: [], tooling: [] } }] } };
    const html = etkStationDocumentHtml("ТК", card as never);
    expect(html).toContain('data-fig="cut"');
    expect(html).toContain("× 80 шт");
  });
});

describe("рисунок сростка (рендер 06)", () => {
  it("слева и справа провода своими цветами с именами из карты, гильза, зачистка и ТУТ из карты", () => {
    const svg = etkFigure(figSplice(), 0, figSpliceCtx({ strip: figSpliceStrip }));
    expect(svg).toContain('data-fig="splice"');
    expect(words(svg)).toEqual(expect.arrayContaining(["W1 красный 0,5", "W12 белый 0,5", "Гильза ГСИ 2,5–6 · зачистка 6,0 мм", "ТУТ 6/2 · 30 мм"]));
    expect(words(svg).some((word) => /^Сторона А · 3 провода/.test(word ?? ""))).toBe(true);
    expect(words(svg).some((word) => /^Сторона Б · 4 провода/.test(word ?? ""))).toBe(true);
    expect(chips(svg)).toEqual([]);
  });

  it("нет гильзы и зачистки в карте — плашки, ничего не выдумывается", () => {
    const svg = etkFigure(figSpliceGap(), 0, figSpliceCtx());
    expect(chips(svg)).toEqual(["гильза: артикул — нет в карте", "зачистка — нет в карте"]);
  });

  it("нет снимка формы генератора — прежний эскиз", () => {
    expect(etkFigure(figSplice(), 0, { config: {} })).toBe("");
    expect(etkFigure(figSplice())).toBe("");
  });
});

const docFig = (name: string) => { const made = DOC_CASES[name](); return etkFigure(made.op, FIG_BATCH, FIG_CTX[name]()); };

describe("цвет манжеты по сечению карты (рендер 03)", () => {
  const lug = (section: string, wire = "ПВАМ 1,0 красный 1 мм² (18 AWG)") => etkFigure({ type: "prsTerm", code: "PRS_НКИ", components: [{ art: "НКИ 1,0-5", unit: "Шт." }],
    fields: { wires: [{ name: wire, art: wire, length: "300", qty: 1 }], pullForce: "49", crimpEnds: [{ ends: ["A"], art: "НКИ 1,0-5", name: "кольцевой", wire, section, pullForce: "49", strip: "6,0" }], strip: { a: true, lenA: "6,0" } } });
  const cuff = (svg: string) => (/data-part="cuff"[^>]*fill="([^"]+)"/.exec(svg) ?? [])[1];
  it("«1 мм² (18 AWG)» читается как 1 мм² — красная манжета, а не «не определён»", () => {
    const svg = lug("1 мм² (18 AWG)");
    expect(cuff(svg)).toBe("#d9473f");
    expect(words(svg)).toContain("манжета красная");
    expect(words(svg).join("|")).not.toContain("не определён");
  });
  it("0.75 (точка) — красная, 2,5 мм² — синяя, 6 мм² — жёлтая", () => {
    expect(cuff(lug("0.75"))).toBe("#d9473f");
    expect(cuff(lug("2,5 мм²", "ПВАМ 2,5 синий"))).toBe("#3a6fc4");
    expect(cuff(lug("6 мм²", "ПВАМ 6,0 жёлтый"))).toBe("#e6c12e");
  });
  it("сечения в записи нет — берётся из имени провода («… 1,0 …»)", () => {
    expect(cuff(lug("", "ПВАМ 1,0 красный"))).toBe("#d9473f");
  });
  it("сечение не прочитать — манжета серая и сказано «не определён»", () => {
    const svg = lug("", "ПВАМ красный");
    expect(words(svg).join("|")).toContain("цвет манжеты не определён");
    expect(cuff(svg)).toBe("#e4e7e9");
  });
});

describe("рисунок защитного рукава на жгут (рендер 08)", () => {
  it("трубка ПВХ: провода ветви своими цветами с именами, уже надетая метка, рукав своего вида с названием и длиной из карты", () => {
    const svg = docFig("08-zashchita-normal");
    expect(dom(svg).querySelector("parsererror")).toBeNull();
    expect(svg).toContain('data-fig="wrap"');
    expect(svg).toContain('data-part="pvc-tube"');
    expect(words(svg)).toEqual(expect.arrayContaining(["W1 красный 0,5", "W2 чёрный 0,5", "W4 жёлтый 0,2", "W5 зелёный 0,2", "120 мм", "X1", "А6"]));
    expect(words(svg).join("|")).toContain("Надеть: Трубка ПВХ Ø 8 прозрачная");
    expect(words(svg).join("|")).toContain("уже на жгуте: колодка X1, метка А6");
    expect(svg).toContain('stroke="#d7322d"');
    expect(chips(svg)).toEqual([]);
  });

  it("расстояния до метки в карте нет — размерная линия одна (длина рукава), числа 10 мм нет", () => {
    const svg = docFig("08-zashchita-normal");
    expect(dom(svg).querySelectorAll('[data-role="dimension"]')).toHaveLength(1);
    expect(words(svg).join("|")).not.toMatch(/10 мм|undefined|NaN/);
  });

  it("оплётка — сеткой, гофра — рёбрами, у каждой своя часть рисунка", () => {
    expect(docFig("08-zashchita-opletka")).toContain('data-part="braid"');
    expect(docFig("08-zashchita-opletka")).toContain("150 мм");
    expect(docFig("08-zashchita-gofra")).toContain('data-part="corrugated"');
    expect(docFig("08-zashchita-gofra")).toContain('fill="url(#figRib)"');
  });

  it("нет длины и материала — плашки на своём месте, контур рукава пунктиром", () => {
    const svg = docFig("08-zashchita-gap");
    expect(chips(svg)).toEqual(expect.arrayContaining(["материал — нет в карте", "длина — нет в карте"]));
    expect(svg).toMatch(/data-part="pvc-tube"[^>]*stroke-dasharray="6 4"/);
  });

  it("нет ветви с проводами — прежний эскиз", () => {
    const made = DOC_CASES["08-zashchita-normal"]();
    expect(etkFigure(made.op, FIG_BATCH, { generator: FIG_CTX["08-zashchita-normal"]().generator })).not.toContain('data-fig="wrap"');
  });
});

describe("рисунок трубки и метки на жгуте (рендер 07)", () => {
  it("метка: надпись, материал, длина и место — из карты; расстояния от колодки нет — размера нет", () => {
    const svg = docFig("07-trubka-metka-normal");
    expect(svg).toContain('data-fig="tube"');
    expect(words(svg)).toEqual(expect.arrayContaining(["W1 красный 0,5", "Надпись на трубке", "12 мм"]));
    const all = words(svg).join("|");
    expect(all).toContain("«А6» · ТУТ 4,8/2,4 белая · место: 30 мм от колодки");
    expect(all).not.toMatch(/30 ±5|undefined|NaN/);
    expect(dom(svg).querySelectorAll('[data-role="dimension"]')).toHaveLength(1);
    expect(chips(svg)).toEqual([]);
  });

  it("нет надписи, трубки, длины и места — четыре плашки, на метке «?»", () => {
    const svg = docFig("07-trubka-metka-gap");
    expect(chips(svg)).toEqual(expect.arrayContaining(["надпись — нет в карте", "трубка — нет в карте", "где надеть — нет в карте", "длина — нет в карте"]));
    expect(words(svg)).toContain("?");
  });

  it("ТТК на разъёме — названием из карты, усадка рисуется плотной, длины не выдумывает", () => {
    const svg = docFig("07-trubka-ttk");
    expect(words(svg).join("|")).toContain("Усадить ТТК 12/4 чёрная");
    expect(svg).toContain('data-part="tube-new"');
    expect(words(svg).join("|")).not.toMatch(/ мм$/m);
  });
});

describe("рисунок пайки на разъём (рендер 05)", () => {
  it("контакты со знаком из карточки колодки, провода цветом, лужение и трубка, что ждёт, и список «куда паять»", () => {
    const svg = etkFigure(figSolder());
    expect(dom(svg).querySelector("parsererror")).toBeNull();
    expect(svg).toContain('data-fig="solder"');
    expect(words(svg)).toEqual(expect.arrayContaining(["+", "−", "плюс (+)", "минус (−)", "→ X3:1", "→ X3:2", "лужение 4,0", "ТУТ 3/1,5 белая", "Куда паять"]));
    expect(words(svg).filter((w) => w === "W1 красный 0,5")).toHaveLength(2);
    expect(svg).toContain('stroke="#d7322d"');
    expect(svg).toContain('data-part="tube-wait"');
    expect(chips(svg)).toEqual([]);
  });

  it("нет знаков, контакта, лужения и трубки — плашки на своих местах, номера не выдумываются", () => {
    const svg = etkFigure(figSolderGap());
    expect(chips(svg)).toEqual(expect.arrayContaining(["контакт — нет в карте", "полярность — нет в карте", "лужение — нет в карте"]));
    expect(chips(svg).filter((c) => c === "полярность — нет в карте")).toHaveLength(1);
    expect(svg).not.toContain('data-part="tube-wait"');
    expect(words(svg).join("|")).not.toMatch(/плюс|минус|undefined|NaN/);
  });

  it("разъём без полярности (много контактов, знаков нет) — столбца полярности нет", () => {
    const op = { ...figSolder(), housing: { ...(figSolder().housing as object), n: 4, labels: null } };
    expect(chips(etkFigure(op))).toEqual([]);
    expect(words(etkFigure(op))).not.toContain("плюс (+)");
  });

  it("нет проводов — прежний эскиз", () => {
    expect(etkFigure({ ...figSolder(), fields: { wires: [] } })).not.toContain('data-fig="solder"');
  });
});

describe("вид колодки сверху рядом с видом со стороны монтажа (рендер 04)", () => {
  it("один ряд до 8 гнёзд: сверху — колодка с номерами и провода каждого гнезда своим цветом, пучок вправо; вид со стороны монтажа и список остаются", () => {
    const svg = etkFigure(figHousing());
    expect(svg).toContain('data-part="top-view"');
    expect(svg).toContain('data-part="top-block"');
    expect(svg).toContain('data-part="face"');
    expect(words(svg).filter((w) => w === "W1 красный 0,5")).toHaveLength(2);
    expect(words(svg)).toContain("Провод → гнездо");
    // Метки и расстояния «от колодки до метки» в операции монтажа нет — не рисуются.
    expect(words(svg).join("|")).not.toMatch(/до метки|30 ±5|undefined|NaN/);
    expect(chips(svg)).toEqual([]);
  });

  it("провод без гнезда: на виде сверху его нет, в списке — плашка «гнездо — нет в карте»; колодка на 20 гнёзд вида сверху не получает", () => {
    const gap = etkFigure(figHousingGap());
    expect(chips(gap)).toContain("гнездо — нет в карте");
    expect(words(gap).filter((w) => w === "W4 жёлтый 0,2")).toHaveLength(1);
    expect(etkFigure(figHousing20())).not.toContain('data-part="top-view"');
  });
});

describe("трубка и метка по данным самой карты: без снимка генератора и без ветви (рендер 07, состояния doc-*)", () => {
  it("надеть ТУТ на провода: провода из «принимает» цветом, кусок с длиной из резки, число на изделие", () => {
    const svg = docFig("07-trubka-doc-provoda");
    expect(dom(svg).querySelector("parsererror")).toBeNull();
    expect(svg).toContain('data-fig="tube"');
    expect(svg).toContain('data-part="tube-new"');
    expect(svg).toMatch(/data-part="tube-new"[^>]*stroke-dasharray="6 4"/);
    const all = words(svg).join("|");
    expect(all).toContain("Надеть ТУТ 3/1,5 белая — 4 шт на провода");
    expect(words(svg)).toEqual(expect.arrayContaining(["ПВС 0,5 красный", "ПВС 0,5 чёрный", "8 мм", "× 4"]));
    expect(all).toContain("ТУТ 3/1,5 белая · 8 мм · 4 шт на изделие");
    expect(svg).toContain('stroke="#d7322d"');
    expect(chips(svg)).toEqual([]);
  });

  it("длина куска берётся по числу на изделие: нет куска с таким числом и разные длины — плашка «длина — нет в карте», не выдуманное число", () => {
    const made = DOC_CASES["07-trubka-doc-provoda"](), op = made.op;
    const ctx = FIG_CTX["07-trubka-doc-provoda"]() as { facts?: unknown };
    const facts = ctx.facts as unknown as { tube: { tubes: Array<{ len: string; count: number }> } };
    expect(facts.tube.tubes).toEqual([expect.objectContaining({ count: 4, len: "8" })]);
    const other = { ...ctx, facts: { tube: { ...facts.tube, tubes: [{ ...facts.tube.tubes[0], len: "" }] } } };
    const svg = etkFigure(op, FIG_BATCH, other as never);
    expect(chips(svg)).toContain("длина — нет в карте");
    expect(words(svg).join("|")).not.toMatch(/\d+ мм/);
  });

  it("усадка на пайке: тот же кусок, сплошной; разъём — по пайке своего ПФ, провода — из надевающей операции", () => {
    const svg = docFig("07-trubka-doc-usadka-razem");
    expect(words(svg).join("|")).toContain("Усадить ТУТ 3/1,5 белая — 4 шт на разъём XT-02M");
    expect(svg).toContain('data-part="connector"');
    expect(svg).not.toMatch(/data-part="tube-new"[^>]*stroke-dasharray/);
    expect(words(svg)).toEqual(expect.arrayContaining(["ПВС 0,5 красный", "ПВС 0,5 чёрный", "8 мм"]));
  });

  it("трубка на сросток: гильза на пучке, кусок ждёт рядом (штрих), состав — провода сростка", () => {
    const svg = docFig("07-trubka-doc-srostok");
    expect(svg).toContain('data-part="sleeve"');
    expect(words(svg).join("|")).toContain("Надеть ТУТ 6/2 прозрачная — 1 шт на сросток С1");
    expect(words(svg)).toEqual(expect.arrayContaining(["ПВС 0,5 красный", "ПВС 0,35 жёлтый", "ПВС 0,35 зелёный", "30 мм"]));
    expect(chips(svg)).toEqual([]);
  });

  it("метки: надписи из «принимает», материал, место и длина — из строки печати метки; место, которого нет, — плашка", () => {
    const svg = docFig("07-trubka-doc-metki");
    expect(words(svg).join("|")).toContain("Надеть метки на пучок");
    expect(words(svg)).toEqual(expect.arrayContaining(["А6", "В3", "ЖД-1", "15 мм", "30 мм"]));
    expect(words(svg).join("|")).toContain("«А6» · ТУТ 4,8/2,4 белая · место: 25 мм от конца");
    expect(chips(svg)).toEqual(["где надеть — нет в карте"]);
  });

  it("карта не называет проводов — нейтральный пучок «жгут»; нет длины и числа — плашки, чисел не выдумано", () => {
    const svg = docFig("07-trubka-doc-gap");
    expect(svg).toContain('data-part="bundle-stub"');
    expect(words(svg)).toContain("жгут");
    expect(chips(svg)).toEqual(expect.arrayContaining(["длина — нет в карте", "число — нет в карте"]));
    expect(words(svg).join("|")).not.toMatch(/undefined|NaN/);
  });

  it("документ без метки и трубки — прежний эскиз; операция не трубочная — фактов нет", () => {
    const op = { position: 1, type: "insTut", code: "INS_TUT", semis: [], fields: {} };
    expect(etkFigure(op, 0, { facts: { tube: { on: true, target: "", targetName: "", wires: [], tubes: [], marks: [] } } })).not.toContain('data-fig="tube"');
    expect((FIG_CTX["07-trubka-doc-provoda"]() as { facts?: unknown }).facts).toBeDefined();
    expect(etkFigure(op, 0, {})).not.toContain('data-fig="tube"');
  });
});

describe("сросток по данным самой карты: без снимка генератора (рендер 06, состояния doc-*)", () => {
  it("один сросток: названные провода цветом из «принимает», гильза и зачистка", () => {
    const svg = docFig("06-srostok-doc-odin");
    expect(dom(svg).querySelector("parsererror")).toBeNull();
    expect(svg).toContain('data-fig="splice"');
    expect(svg).toContain('data-part="sleeve"');
    expect(words(svg)).toEqual(expect.arrayContaining(["Сросток С1", "ПВС 0,5 красный", "ПВС 0,5 чёрный", "ПВС 0,35 жёлтый", "Гильза ГС-2.5 · зачистка 6 мм"]));
    expect(svg).toContain('stroke="#f2c200"');
    expect(chips(svg)).toEqual([]);
  });

  it("несколько сростков: по сростку строка с числом проводов из метки; провода — перечнем, без выдуманного распределения", () => {
    const svg = docFig("06-srostok-doc-neskolko");
    expect(svg.match(/data-part="sleeve"/g)).toHaveLength(2);
    expect(words(svg)).toEqual(expect.arrayContaining(["Сростки С1, С2 — 2 шт", "С1 · 3 провода", "С2 · 4 провода"]));
    expect(words(svg).join("|")).toContain("Провода операции: ПВС 0,5 красный, ПВС 0,5 чёрный ×2, ПВС 0,35 жёлтый, ПВС 0,35 зелёный");
    expect(words(svg).join("|")).toContain("только их число");
    expect(svg.match(/stroke="#9aa3aa"/g)?.length).toBeGreaterThan(0);
    expect(svg).not.toContain('stroke="#d7322d"');
  });

  it("нет числа проводов, гильзы и зачистки — плашки на местах", () => {
    const svg = docFig("06-srostok-doc-gap");
    expect(chips(svg)).toEqual(expect.arrayContaining(["проводов — нет в карте", "гильза: артикул — нет в карте", "зачистка — нет в карте"]));
    expect(words(svg).join("|")).not.toMatch(/undefined|NaN/);
  });

  it("в карте нет ни числа проводов, ни проводов — прежний эскиз; снимок генератора по-прежнему главнее", () => {
    const op = { position: 1, type: "splice", semis: [], components: [] };
    expect(etkFigure(op, 0, { facts: { splice: { names: ["С1"], counts: [], wires: [], others: [], sleeve: "", method: "" } } })).not.toContain('data-fig="splice"');
    const made = figSplice(), gen = etkFigure(made, 0, figSpliceCtx({ strip: figSpliceStrip }));
    expect(words(gen).join("|")).toContain("Сторона А · 3 провода");
  });
});

describe("рукав на жгут по данным самой карты: без ветви и без строки генератора (рендер 08, состояния doc-*)", () => {
  it("трубка ПВХ: провода ветви из операций ПФ, разъём из строки операции, название и длина — из «принимает»", () => {
    const svg = docFig("08-zashchita-doc-trubka");
    expect(dom(svg).querySelector("parsererror")).toBeNull();
    expect(svg).toContain('data-fig="wrap"');
    expect(svg).toContain('data-part="pvc-tube"');
    expect(words(svg)).toEqual(expect.arrayContaining(["ПВС 0,5 красный", "ПВС 0,5 чёрный", "120 мм", "X1"]));
    expect(words(svg).join("|")).toContain("Надеть: Трубка ПВХ Ø 8 прозрачная, со свободного конца");
    expect(chips(svg)).toEqual([]);
  });

  it("оплётка без проводов в карте: нейтральный пучок «жгут», рукав сеткой, длина из резки ПФ", () => {
    const svg = docFig("08-zashchita-doc-opletka");
    expect(svg).toContain('data-part="braid"');
    expect(svg).toContain('data-part="bundle-stub"');
    expect(words(svg)).toEqual(expect.arrayContaining(["жгут", "150 мм"]));
    expect(words(svg).join("|")).toContain("Надеть: Оплётка 8 мм");
  });

  it("нет материала и длины — плашки, контур пунктиром, вид не угадывается", () => {
    const svg = docFig("08-zashchita-doc-gap");
    expect(chips(svg)).toEqual(expect.arrayContaining(["материал — нет в карте", "длина — нет в карте"]));
    expect(svg).toMatch(/data-part="sleeve-new"[^>]*stroke-dasharray="6 4"/);
  });

  it("нет ни материала, ни проводов — прежний эскиз", () => {
    const op = { position: 1, type: "insWrap", semis: [], fields: {} };
    expect(etkFigure(op, 0, { facts: { wrap: { kind: "", material: "", length: "", wires: [], connector: "" } } })).not.toContain('data-fig="wrap"');
  });
});

describe("подпись колодки на рисунке монтажа", () => {
  const caption = (svg: string) => words(svg).find((w) => /со стороны монтажа/.test(w ?? "")) ?? "";
  it("название разъёма, равное артикулу колодки, пишется один раз", () => {
    const op = { ...figHousing(), connector: "DS1071-04F" };
    const text = caption(etkFigure(op));
    expect(text.startsWith("DS1071-04F · ")).toBe(true);
    expect(text.match(/DS1071-04F/g)).toHaveLength(1);
  });
  it("название и артикул разные — оба, число-позиция вместо названия — только артикул", () => {
    expect(caption(etkFigure(figHousing()))).toMatch(/^X1 · DS1071-04F · /);
    expect(caption(etkFigure({ ...figHousing(), connector: "3" }))).toMatch(/^DS1071-04F · /);
  });
});

describe("рисунок сростка с настоящим составом (рендер 06-srostok-sets-*)", () => {
  const build = (name: string) => { const doc = DOC_CASES[name](); return etkFigure(doc.op, FIG_BATCH, doc.ctx() as never); };

  it("одна гильза: провода сторон своими цветами с названиями, «→ куда», гильза и зачистка из карты", () => {
    const svg = build("06-srostok-sets-odin");
    expect(svg).toContain('data-fig="splice"');
    expect(words(svg)).toEqual(expect.arrayContaining(["Сросток X10", "ПВАМ 0,5 красный", "→ X1:2", "→ X2:1", "→ С2", "→ свободный конец", "Гильза ГС-2.5 · зачистка 6 мм"]));
    expect(svg).toContain('stroke="#d7322d"');
    expect(svg.match(/data-part="sleeve"/g)).toHaveLength(1);
    expect(words(svg).join("|")).not.toContain("по чертежу");
    expect(chips(svg)).toEqual([]);
  });

  it("несколько гильз: блок на каждую, не больше трёх, остальные — строкой «Ещё сростки»", () => {
    const svg = build("06-srostok-sets-neskolko");
    expect(svg.match(/data-part="sleeve"/g)).toHaveLength(3);
    expect(words(svg)).toEqual(expect.arrayContaining(["Сросток X10 · 3 + 2 провода", "Сросток X9 · 2 + 3 провода", "Сросток X8 · 1 + 2 провода", "Ещё сростки: 1 (X7)"]));
    expect(words(svg)).toContain("→ X3:2");
  });

  it("«куда» не записано — провод без стрелки, без догадки", () => {
    const words8 = words(build("06-srostok-sets-neskolko"));
    expect(words8).toContain("ПВАМ 0,5 синий");
    expect(words8.filter((word) => /^→ /.test(word ?? "")).length).toBe(12);
  });

  it("старый документ без spliceSets рисуется как раньше — по числу проводов, с пометкой «по чертежу»", () => {
    const doc = DOC_CASES["06-srostok-doc-neskolko"]();
    const svg = etkFigure(doc.op, FIG_BATCH, doc.ctx() as never);
    expect(words(svg)).toEqual(expect.arrayContaining(["Сростки С1, С2 — 2 шт", "Какие провода в каком сростке — по чертежу: в карте записано только их число."]));
    const empty = { ...doc.op, fields: { spliceSets: [] } };
    expect(etkFigure(empty, FIG_BATCH, doc.ctx() as never)).toBe(svg);
  });

  it("«⚠ НЕТ ДАННЫХ» вместо длины зачистки — плашка пробела, как без длины: ни «нет данных мм», ни длины другого конца", () => {
    const strip = { a: true, b: true, lenA: "⚠ НЕТ ДАННЫХ", lenB: "3,5" };
    const doc = (name: string) => { const made = DOC_CASES[name](), ctx = made.ctx() as { config?: object }; return etkFigure(made.op, FIG_BATCH, { ...ctx, config: { ...ctx.config, strip } } as never); };
    for (const svg of [etkFigure(figSplice(), 0, figSpliceCtx({ strip })), doc("06-srostok-doc-odin"), doc("06-srostok-sets-odin")]) {
      expect(svg).toContain('data-fig="splice"');
      expect([chips(svg), words(svg).filter((word) => /НЕТ ДАННЫХ|3,5/i.test(word ?? ""))]).toEqual([["зачистка — нет в карте"], []]);
    }
  });
});
