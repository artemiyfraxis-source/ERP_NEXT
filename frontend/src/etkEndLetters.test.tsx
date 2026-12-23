// Буква конца на листе ЭТК — одна функция (`etkEndLetter`, план ETK end letters, 22.12.2026): документ с `endLetters: "АБ"`
// пишет концы «А» и «Б» во всех местах листа и его печатей. Что документ без ключа рисуется как на main — etkMainReference.test.ts.
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Principal } from "./api";
import { EtkOperationStation } from "./EtkOperationStation";
import { wireMapModel } from "./EtkHarnessE4";
import { EtkSheet, operationName } from "./ProjectEtk";
import { etkTocGroups } from "./EtkSheetShell";
import { etkConnectionRows, etkContactSpecs, etkDocumentConnectionRows, etkDrawCoax, etkDrawHarness, etkDrawHousingOn, etkFigure, etkTubePlacementRows, type EtkTopologyData } from "./etkDraw";
import { etkBothEnds, etkConnectorShown, etkEndKeyName, etkEndLetter, etkEndLettersAB, etkEndSide, etkEndSideIn, etkSideShown } from "./etkEndLetter";
import { etkEndName, etkTwinArticles } from "./etkEndpoint";
import { etkPfPinRows, navSub, type EtkDocOperation } from "./etkDocOps";
import { etkOpLabel } from "./etkSheetModel";
import { etkLinkScheme, etkLinkSchemeMarkup } from "./etkLinkScheme";
import { coaxPfArt } from "./etkPfCoaxArt";
import { etkPrintPages, operationKeyOf } from "./etkPrint";
import { etkStationDocumentHtml } from "./etkPrintStation";
import { etkSheetModeKey } from "./etkSheetMode";
import { etkHeadChips, etkMergeEnds, etkNumbersEnd, etkPinLinks, etkStationNumbers, etkStationPins } from "./etkStationData";
import { buildPrintDocumentHtml } from "./print";
import { buildTdKitHtml } from "./tdPrintSheets";
import { ETK_REF_TOC_ROUTE, ETK_REF_TOPOLOGY, etkMainRenders, etkRefCard as card, etkRefMarkedSma, etkRefDocs, etkRefTdModel as tdModel, etkRefTocItems, etkRefTocTitle, freezeClock, thawClock } from "./test/etkMainRenders";
import smaFixture from "./fixtures/coaxSmaRg316Rev1.json";
import wireFixture from "./fixtures/ds1071OpenEndKb2.json";
import harnessFixture from "./test/etk713k4Built.json";

type Row = Record<string, unknown>;

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); });

const docOf = (fixture: unknown) => (((fixture as Row).document ?? fixture) as Row);
const ops = (doc: Row) => doc.operations as Row[];
const viewer: Principal = { user: { id: "u-view", email: "t@x.ru", name: "Сотрудник", department: "" }, roles: [], permissions: { techcards: "view" } } as Principal;
const quietFetch = () => vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
  new Response(JSON.stringify({ items: [], tasks: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));

/** Документ правил 7: сборщик пишет `endLetters` в `build_config` и копирует в каждую операцию. */
function withLetters(doc: Row): Row {
  const copy = structuredClone(doc);
  copy.build_config = { ...(copy.build_config as Row ?? {}), endLetters: "АБ" };
  copy.operations = (ops(copy) ?? []).map((operation) => ({ ...operation, endLetters: "АБ" }));
  return copy;
}

/* ── Документ с endLetters: «А» и «Б» во всех местах ─────────────────────────────────────────────────────────────── */

/** Буквы концов в тексте: после «конец/конца/концы/концов», «сторона», «зачистка» — одна буква или «X и Y». */
const END_WORDS = /(?<![\p{L}])(?:[Кк]он(?:ец|ца|цу|це|цы|цов)|[Сс]торон[аыеу]?|зачистка)\s+([\p{Lu}])(?:\s+и\s+([\p{Lu}]))?(?![\p{L}\d])/gu;
function endLetters(text: string): string[] {
  return [...text.matchAll(END_WORDS)].flatMap((match) => [match[1], match[2]].filter(Boolean) as string[]);
}
/** Буквы концов на рисунке: подпись-буква («А» у торца), «А — разъём», «А: L1 …». */
function figureLetters(svg: string): string[] {
  const own = [...svg.matchAll(/>\s*([АБВAB])\s*(?:<\/text>|—|:)/g)].map((match) => match[1]);
  return [...own, ...endLetters(svg.replace(/<[^>]+>/g, " "))];
}
const textOf = (node: Element | null) => node?.textContent ?? "";

/** Буквы концов операции по местам листа «У станка»: рисунок, чипы шапки, таблица чисел, шаги. */
function places(operation: Row, doc: Row) {
  const own = ops(doc);
  const { container, unmount } = render(<EtkOperationStation operation={operation} allOps={own} document={doc} number={1} total={own.length} />);
  const head = container.querySelector(".etk-st-head");
  const out = {
    figure: figureLetters(container.querySelector(".etk-st-figure")?.innerHTML ?? ""),
    chips: [...(head?.querySelectorAll(".etk-st-chip-end") ?? [])].flatMap((node) => textOf(node).split(" и ")),
    numbers: [...container.querySelectorAll(".etk-st-numbers tbody td:not(.etk-st-value)")].flatMap((cell) => {
      const where = textOf(cell).split(", ")[0];
      return /^[\p{Lu}](?: и [\p{Lu}])?$/u.test(where) ? where.split(" и ") : [];
    }),
    steps: endLetters(textOf(container.querySelector(".etk-st-steps"))),
  };
  unmount();
  return out;
}
const set = (letters: string[]) => [...new Set(letters)].sort();

describe("документ с endLetters «АБ»: одна буква во всех местах", () => {
  const harness = withLetters(docOf(harnessFixture)), sma = withLetters(docOf(smaFixture));

  it("резка с зачисткой и лужением двух концов (713К.4, оп. 3): рисунок, чипы, таблица и шаги — только «А» и «Б», те же две", () => {
    const shown = places(ops(harness)[2], harness);
    Object.entries(shown).forEach(([place, letters]) => expect(set(letters), place).toEqual(["А", "Б"]));
  });

  it("резка с обжимом двух концов (713К.4, оп. 5): ни одной «В» и латиницы, концы с одинаковой зачисткой — «А и Б»", () => {
    const operation = ops(harness)[4];
    const shown = places(operation, harness);
    Object.entries(shown).forEach(([place, letters]) => expect(letters.filter((letter) => !["А", "Б"].includes(letter)), place).toEqual([]));
    expect(set([...shown.figure, ...shown.steps]), "рисунок и шаги").toEqual(["А", "Б"]);
    expect(etkStationNumbers(operation).rows.find((row) => row.what === "Зачистка")?.where).toBe("А и Б");
  });

  it("резка коаксиала с разделкой двух сторон (SMA RG316, оп. 1): рисунок, таблица и шаги — «А» и «Б»", () => {
    const shown = places(ops(sma)[0], sma);
    expect(set(shown.figure), "рисунок").toEqual(["А", "Б"]);
    expect(set(shown.numbers), "таблица").toEqual(["А", "Б"]);
    [...shown.chips, ...shown.steps].forEach((letter) => expect(["А", "Б"]).toContain(letter));
  });

  it("операции коаксиала стороны B (SMA RG316, оп. 4 и 8): «Б» в заголовке рисунка и чипах, «В» нет", () => {
    [3, 7].forEach((index) => {
      const shown = places(ops(sma)[index], sma);
      const all = Object.values(shown).flat();
      expect(all, `операция ${index + 1}`).toContain("Б");
      expect(all.filter((letter) => !["А", "Б"].includes(letter)), `операция ${index + 1}`).toEqual([]);
    });
  });

  it("надеть ТУТ / гильзу на оба конца (SMA RG316, оп. 5): подпись стороны «Б», хотя в данных конца стоит «В»", () => {
    const shown = places(ops(sma)[4], sma);
    expect(set(shown.figure)).toEqual(["А", "Б"]);
  });

  it("печать «У станка»: рисунки, таблицы чисел и шаги, что пишет лист, — ни одной «В» и латиницы как буквы конца", () => {
    freezeClock();
    try {
      // 713К.4 — шаги листа (резка, обжим, лужение) пишет модель листа; у коаксиала шаги — текст сборщика (его задача), здесь
      // проверяются рисунок и таблица чисел.
      ([[harness, true], [sma, false]] as const).forEach(([doc, steps]) => {
        const html = etkStationDocumentHtml("Листы", card(doc)).replace(/<style[\s\S]*?<\/style>/g, "");
        const host = document.createElement("div");
        host.innerHTML = html;
        const figures = [...host.querySelectorAll(".fig")].flatMap((node) => figureLetters(node.innerHTML));
        const numbers = [...host.querySelectorAll("td")].map((cell) => (cell.textContent ?? "").split(", ")[0])
          .filter((where) => /^[\p{Lu}](?: и [\p{Lu}])?$/u.test(where)).flatMap((where) => where.split(" и "));
        const shortSteps = steps ? [...host.querySelectorAll("ol li, .steps li")].flatMap((node) => endLetters(node.textContent ?? "")) : [];
        const all = [...figures, ...numbers, ...shortSteps].filter((letter) => /^[АБВAB]$/.test(letter));
        expect(all.filter((letter) => letter !== "А" && letter !== "Б")).toEqual([]);
        expect(all).toContain("Б");
      });
    } finally { thawClock(); }
  });

  it("лист «Полный по СТО»: рисунок и заголовки сторон в числах — «Б», не «В» (шаги и их допуски здесь — текст карты из шаблона, его пишет сборщик)", () => {
    quietFetch();
    window.localStorage.setItem(etkSheetModeKey(viewer.user.id), "full");
    const { container, unmount } = render(<EtkSheet card={card(harness)} principal={viewer} focus={{ position: 3 }} onChange={() => undefined} />);
    const figure = [...container.querySelectorAll(".etk-fig, .etk-st-figure")].flatMap((node) => figureLetters(node.innerHTML));
    // Допуск шага («Сторона В: 2–3 мм») — текст карты из шаблона, как и шаги; не проверяется.
    const titles = [...container.querySelectorAll("*")].filter((node) => !node.children.length && !node.closest(".etk-step-tol") && /^Сторона [\p{Lu}]$/u.test((node.textContent ?? "").trim()))
      .map((node) => (node.textContent ?? "").trim().slice(-1));
    unmount();
    expect([...figure, ...titles].filter((letter) => letter !== "А" && letter !== "Б")).toEqual([]);
    expect(figure).toContain("Б");
    expect(titles).toContain("Б");
  });
});

describe("документ с endLetters «АБ»: виды вызывающих", () => {
  const harness = withLetters(docOf(harnessFixture)), wire = withLetters(docOf(wireFixture));
  const sides = (text: string) => set([...text.matchAll(/сторона ([\p{Lu}])/gu)].map((match) => match[1]));

  it("схема жгута (экран, печать комплекта, комплект ТД): «сторона А / Б»; без ключа — «А / В»", () => {
    expect(sides(etkDrawHarness(harness.topology as EtkTopologyData, {}, harness))).toEqual(["А", "Б"]);
    expect(sides(etkDrawHarness(docOf(harnessFixture).topology as EtkTopologyData, {}, docOf(harnessFixture)))).toEqual(["А", "В"]);
    // Схема связей (распиновка, таблица соединений) печатается вместо схемы жгута — без них печати рисуют схему жгута.
    const bare = { ...harness, connections: [], build_config: { ...(harness.build_config as Row), pinout: undefined } };
    expect(sides(buildTdKitHtml(tdModel(bare)))).toEqual(["А", "Б"]);
    expect(sides(buildPrintDocumentHtml("ТК", etkPrintPages(card(bare), [])))).toEqual(["А", "Б"]);
  });

  it("«Комплектующие»: строка контакта «Конец А» кириллицей; без ключа — прежняя латиница «Конец A»", () => {
    const specs = (doc: Row) => ops(doc).flatMap((operation) => ((operation.components as Row[] | undefined) ?? [])
      .flatMap((row) => etkContactSpecs((operation.fields ?? {}) as Row, row.art, operation)));
    expect(specs(wire).join("\n")).toMatch(/^Конец А · /m);
    expect(specs(docOf(wireFixture)).join("\n")).toMatch(/^Конец A · /m);
    expect(buildPrintDocumentHtml("ТК", etkPrintPages(card(wire), []))).toContain("Конец А · ");
  });
});

describe("документ с endLetters «АБ»: редкие места (те же документы, что в эталоне main)", () => {
  const docs = etkRefDocs();

  it("физическая схема: ссылка на участок «конец Б» в таблице трубок", () => {
    const keyed = { ...docs["физическая схема"], build_config: { ...(docs["физическая схема"].build_config as Row), endLetters: "АБ" } };
    const text = (doc: Row) => JSON.stringify([etkTubePlacementRows(doc), etkDocumentConnectionRows(doc)]);
    expect(text(docs["физическая схема"])).toMatch(/конец В/);
    expect(text(keyed)).toMatch(/конец Б/);
    expect(text(keyed)).not.toMatch(/конец В/);
  });

  it("одинаковые колодки: дальний конец «Ф-4 (сторона Б):4»", () => {
    const shown = (doc: Row) => {
      const { container, unmount } = render(<EtkOperationStation operation={ops(doc)[0]} allOps={ops(doc)} document={doc} number={1} total={2} />);
      const text = container.textContent ?? "";
      unmount();
      return text;
    };
    expect(shown(docs["одинаковые колодки"])).toContain("Ф-4 (сторона В):4");
    const keyed = withLetters(docs["одинаковые колодки"]);
    expect(shown(keyed)).toContain("Ф-4 (сторона Б):4");
    expect(shown(keyed)).not.toContain("(сторона В)");
  });

  it("резка коакса без программы разделки (HFM, Amphenol) и с размерами на проверку: строки «Сторона А/Б: размеры от торца …»", () => {
    const lines = (operation: Row) => [...etkDrawCoax(operation).matchAll(/Сторона ([\p{Lu}]): размеры от торца/gu)].map((match) => match[1]);
    const cuts = [...ops(docs["отдельные операции"]).filter((operation) => operation.type === "coaxCut"), ops(docs["716К коаксиал"])[0]];
    expect(cuts.length).toBe(3);
    cuts.forEach((operation) => {
      expect(set(lines(operation))).toEqual(["А", "В"]);
      expect(set(lines({ ...operation, endLetters: "АБ" }))).toEqual(["А", "Б"]);
    });
  });

  it("отдельные операции: трубка на ствол «Б: 200 мм», резка коакса под пайку «Б» у торца и «Б: L1», корпус с прижимом «Сторона Б»", () => {
    const [tube, braid, clamp, sleeve] = ops(docs["отдельные операции"]);
    const keyed = (operation: Row) => etkFigure({ ...operation, endLetters: "АБ" });
    expect(etkFigure(tube)).toContain("В: 200 мм");
    expect(keyed(tube)).toContain("Б: 200 мм");
    expect(etkFigure(braid)).toMatch(/>В<\/text>/);
    expect(keyed(braid)).toMatch(/>Б<\/text>/);
    expect(keyed(braid)).toMatch(/Б: L1/);
    expect(keyed(braid)).not.toMatch(/>В<\/text>|В: L1/);
    expect(etkFigure(clamp)).toContain("Сторона В");
    expect(keyed(clamp)).toContain("Сторона Б");
    expect(keyed(sleeve)).toContain("Сторона Б — ");
    expect(keyed(sleeve)).not.toContain("Сторона В");
  });

  it("оглавление: одноимённые операции «(сторона Б)»", () => {
    const titles = (items: Row[]) => etkTocGroups(ETK_REF_TOC_ROUTE as Parameters<typeof etkTocGroups>[0], items as Array<{ position?: number; side?: unknown }>, etkRefTocTitle)
      .flatMap((group) => group.items.map((item) => item.title));
    expect(titles(etkRefTocItems())).toContain("Пайка разъёма X1…X10 — TS-1 (сторона В)");
    expect(titles(etkRefTocItems().map((item) => ({ ...item, endLetters: "АБ" })))).toEqual(["Пайка разъёма X1…X10 — TS-1 (сторона А)", "Пайка разъёма X1…X10 — TS-1 (сторона Б)", "Резка"]);
  });

  it("схема Э4 по топологии: «сторона Б» у разъёма документа с ключом", () => {
    const subs = (source: unknown) => JSON.stringify(wireMapModel([], ETK_REF_TOPOLOGY as unknown as EtkTopologyData, {}, source));
    expect(subs({})).toContain("сторона В");
    expect(subs({ build_config: { endLetters: "АБ" } })).toContain("сторона Б");
    expect(subs({ build_config: { endLetters: "АБ" } })).not.toContain("сторона В");
  });

  it("окно «Править операцию»: строка контакта в «Комплектующих» — «Конец А» кириллицей", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify({ items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
    const technologist = { user: { id: "u-edit", email: "e@x.ru", name: "Орлова", department: "ТО" }, roles: ["tech_lead"], permissions: { techcards: "edit", erptctpl: "edit" } } as unknown as Principal;
    const doc = withLetters(docOf(wireFixture));
    const at = ops(doc).findIndex((operation) => ((operation.components as Row[] | undefined) ?? []).some((row) => etkContactSpecs((operation.fields ?? {}) as Row, row.art).length));
    expect(at).toBeGreaterThanOrEqual(0);
    render(<EtkSheet card={card(doc)} principal={technologist} focus={{ position: at + 1 }} onChange={() => undefined} />);
    fireEvent.click(await screen.findByRole("button", { name: "Править операцию" }));
    const specs = [...document.querySelectorAll(".etk-spec")].map((node) => node.textContent ?? "");
    expect(specs.some((text) => text.startsWith("Конец А · "))).toBe(true);
    expect(specs.some((text) => /^Конец [AB] /.test(text))).toBe(false);
  });
});

describe("документ с endLetters «АБ»: ключ конца «В<n>», показанный как имя, — «Б<n>»; сам ключ не меняется", () => {
  const keyed = { endLetters: "АБ" };
  const KEY_NAME = /(?<![\p{L}\d])В\d+(?!\d)/u;

  it("имя по ключу: «В12» → «Б12», латиница тоже; обозначения и сростки — как есть; без ключа — как было", () => {
    expect(["А1", "В12", "B3", "a2", "X1", "XS2", "С1", "В", ""].map((value) => etkEndKeyName(keyed, value))).toEqual(["А1", "Б12", "Б3", "А2", "X1", "XS2", "С1", "В", ""]);
    expect(["В12", "B3", "X1"].map((value) => etkEndKeyName({}, value))).toEqual(["В12", "B3", "X1"]);
  });

  it("одинаковые колодки на одной стороне «(Б2)», имя конца без обозначения «Б1», таблица соединений, детали корпуса «на Б1»", () => {
    // Колодки Ф-6 — данные etkPinLinksEndpoint.test.tsx; детали корпуса — etkCoaxBraid.test.ts с ключом вместо обозначения.
    const connections = [{ from: { end: "А1", conn: "Ф-6" }, to: { end: "В1", conn: "Ф-6" } }, { from: { end: "В2", conn: "Ф-6" }, to: { end: "А2", conn: "Ф-2" } }];
    const names = (source: Row) => [...(etkTwinArticles({ ...source, connections }).get("Ф-6")?.values() ?? [])];
    expect(names({})).toEqual(["сторона А", "В1", "В2"]);
    expect(names({ build_config: keyed })).toEqual(["сторона А", "Б1", "Б2"]);
    expect([etkEndName({ end: "В1", pin: 3 }), etkEndName({ end: "В1", pin: 3 }, undefined, keyed)]).toEqual(["В1:3", "Б1:3"]);
    expect(etkConnectionRows(connections, keyed).flat().join(" ")).not.toMatch(KEY_NAME);
    expect(etkConnectionRows(connections).flat().join(" ")).toMatch(KEY_NAME);
    const op = { type: "insTut", opKey: "insSleeves", position: 2 };
    const config = { ops: [{ opKey: "insSleeves", housingOn: [{ art: "DS1045-26PA1", end: "А1", side: "A" }, { art: "DS1045-26PA1", end: "В1", side: "B" }] }] };
    expect(etkDrawHousingOn(op, { config })).toContain("на В1");
    expect(etkDrawHousingOn({ ...op, endLetters: "АБ" }, { config })).toContain("концы А1, Б1 ещё не распаяны");
    // Ключ в данных — тот же.
    expect(connections.map((item) => [item.from.end, item.to.end])).toEqual([["А1", "В1"], ["В2", "А2"]]);
  });

  it("плоская схема Э4 по таблице соединений: заголовок разъёма «Б1», id — ключ «В1»", () => {
    const connections = [{ wire: "МГТФ 0,5", from: { end: "А1", conn: "Ф-4", label: "", pin: 1 }, to: { end: "В1", conn: "Ф-4", label: "", pin: 2 } }];
    const model = wireMapModel(connections, null, {}, keyed);
    const connectors = (model?.columns ?? []).flat();
    expect(connectors.map((item) => item.id)).toEqual(["А1", "В1"]);
    expect(connectors.map((item) => item.title)).toEqual(["А1", "Б1"]);
    expect((wireMapModel(connections, null, {}, {})?.columns ?? []).flat().map((item) => item.title)).toEqual(["А1", "В1"]);
  });

  it("схема связей: людям — «Б<n>» (заголовок, подсказка провода), связи и `data-*` — по ключу «В<n>»; без ключа — «В<n>»", () => {
    const draw = (doc: Row) => {
      const host = document.createElement("div");
      host.innerHTML = etkLinkSchemeMarkup(etkLinkScheme(doc)!);
      const texts = (selector: string) => [...host.querySelectorAll(selector)].map((node) => node.textContent ?? "");
      const data = (name: string) => [...host.querySelectorAll(`[${name}]`)].map((node) => node.getAttribute(name));
      return { names: texts(".pin-links-key"), tips: texts(".pin-links-line > title").join("\n"), structure: ["data-end", "data-a", "data-b", "data-wire", "data-pin", "data-wires"].map(data),
        lines: [...host.querySelectorAll(".pin-links-line path")].map((node) => node.getAttribute("d")) };
    };
    const old = etkRefDocs()["713К.4"], was = draw(old), now = draw(withLetters(old));
    expect(was.names).toEqual(["А4", "В2"]);
    expect(now.names).toEqual(["А4", "Б2"]);
    expect(was.tips).toMatch(/→ В2·\d/);
    expect(now.tips).toBe(was.tips.replace(/В(?=\d+·)/g, "Б"));
    // Разъёмы, провода, контакты и раскладка линий — те же: по ключу связывают, а не по имени.
    expect(now.structure).toEqual(was.structure);
    expect(now.lines).toEqual(was.lines);
    expect(now.structure[0]).toContain("В2");
  });

  it("рисунок пайки и подпись контактов: дальний конец без обозначения и артикула — «от Б1:3»; без ключа — «от В1:3»", () => {
    // Операция — как в etkPinLinksEndpoint.test.tsx («мало контактов»), дальний конец назван только ключом генератора.
    const solder: Row = { position: 1, type: "solderConn", side: "A", connector: "X10", connector_article: "РМ-18", opKey: "solderConnA1",
      fields: { wires: [{ name: "МГТФ 0,5", art: "МГТФ 0,5", pins: [6, 5] }], links: [{ pin: 6, dir: "to", peer: { end: "В1", pin: 3 } }, { pin: 5, dir: "to", peer: { end: "А2", pin: 1 } }] } };
    const figure = (operation: Row) => etkFigure(operation);
    expect(figure(solder)).toContain('data-fig="solder"');
    expect(figure(solder)).toContain("от В1:3");
    expect(figure({ ...solder, endLetters: "АБ" })).toContain("от Б1:3");
    expect(figure({ ...solder, endLetters: "АБ" })).toContain("от А2:1");
    expect(figure({ ...solder, endLetters: "АБ" })).not.toMatch(KEY_NAME);
  });

  it("физическая схема: разъём без обозначения назван ключом операции — «Б1»; связи — по `epId`", () => {
    const doc = structuredClone(etkRefDocs()["физическая схема"]), config = doc.build_config as Row;
    (config.physicalConnections as Row[]).forEach((link) => [link.from, link.to].forEach((end) => { if ((end as Row).kind === "pin") (end as Row).label = ""; }));
    config.ops = [{ opKey: "insTermB1", epId: "connector-uuid", epKey: "В1", side: "B", type: "insTerm" }];
    const keyedDoc = { ...doc, build_config: { ...config, endLetters: "АБ" } };
    const text = (source: Row) => `${JSON.stringify(etkDocumentConnectionRows(source))} ${etkLinkSchemeMarkup(etkLinkScheme(source)!)}`;
    expect(text(doc)).toContain("Контакт разъёма · В1 · XHP-4");
    expect(text(keyedDoc)).toContain("Контакт разъёма · Б1 · XHP-4");
    expect(text(keyedDoc)).not.toMatch(KEY_NAME);
    expect(etkLinkScheme(keyedDoc)?.connectors.map((item) => [item.id, item.key, item.name, item.designation])).toEqual([["connector-uuid", "В1", "Б1", "Б1"]]);
  });

  /** Копии с ключом, где есть чему ошибиться: в 713К.4 — усадка гильзы на стороне B (в фикстуре гильзы только на А1–А3), в физической
   *  схеме — разъём стороны B без обозначения. В документы эталона main это не добавляют. */
  function keyedDoc(name: string, doc: Row): Row {
    const own = withLetters(doc);
    if (name === "713К.4") {
      const sleeve = ops(own).find((operation) => operation.opKey === "heatShrA1") as Row;
      own.operations = [...ops(own), { ...structuredClone(sleeve), position: ops(own).length + 1, side: "B", opKey: "heatShrB1", connector: "поверх разъёма В1",
        operation_key: String(sleeve.operation_key).replaceAll("А1", "В1").replaceAll("ShrA1", "ShrB1").replace(/::A$/, "::B") }];
    }
    if (name === "физическая схема") {
      const config = own.build_config as Row;
      (config.physicalConnections as Row[]).flatMap((link) => [link.from as Row, link.to as Row]).filter((end) => end.kind === "pin").forEach((end) => { end.label = ""; });
      config.ops = [{ opKey: "insTermB1", epId: "connector-uuid", epKey: "В1", side: "B", type: "insTerm" }];
    }
    return own;
  }

  it("весь лист, печати, схема связей, схема жгута и Э4 документа с ключом: ни одного имени «В<n>», «Б<n>» — на месте; структура документа не меняется", async () => {
    freezeClock();
    try {
      for (const [name, doc] of Object.entries(etkRefDocs())) {
        const own = keyedDoc(name, doc);
        const before = JSON.stringify(own);
        const shown = await etkMainRenders(own);
        expect(JSON.stringify(own), name).toBe(before);
        // Обозначение разъёма, которое генератор записал в снимок операции (`ep.label`), — данные: лист показывает его как есть. У
        // партии обжима без обозначений генератор сам пишет туда ключи («В1, В2», tcGenLogic) — буква там его; вычитается
        // только эта строка целиком, одиночное «В2» рядом тест ловит.
        const named = new Set<string>();
        const labels = [...new Set((((own.build_config as Row).ops as Row[] | undefined) ?? []).map((op) => String((op.ep as Row | undefined)?.label ?? "")).filter((label) => KEY_NAME.test(label)))];
        const found = Object.entries(shown).flatMap(([view, text]) => {
          // В JSON видов — структурные ключи (`id`, `from`, `to` схемы Э4): они и должны остаться «В<n>».
          const host = document.createElement("div");
          // Соседние элементы — через пробел: «сторона В» и «4» в соседних ячейках не склеиваются в «В4».
          host.innerHTML = text.replace(/"(?:id|from|to)":(?:\["[^"]*"|"[^"]*")/g, "").replace(/></g, "> <");
          // Шаги карты и их допуски — текст шаблона (сборщик): «Сторона В» + «2–3 мм» склеиваются в «В2».
          host.querySelectorAll(".etk-step-text, .etk-step-tol, style").forEach((node) => node.remove());
          // Подсказки и `aria-label` люди тоже читают (слышат).
          const spoken = [...host.querySelectorAll("[aria-label], [title]")].flatMap((node) => [node.getAttribute("aria-label"), node.getAttribute("title")]).filter(Boolean).join(" | ");
          const plainText = `${host.textContent ?? ""} | ${spoken}`.replace(/<[^>]+>/g, " ");
          if (/(?<![\p{L}\d])Б\d+(?!\d)/u.test(plainText)) named.add(view.replace(/ \d+$/, ""));
          return [...labels.reduce((rest, label) => rest.replaceAll(label, ""), plainText).matchAll(/.{0,40}(?<![\p{L}\d])В\d+(?!\d).{0,20}/gu)].map((match) => `${view}: ${match[0]}`);
        });
        expect(found, name).toEqual([]);
        // Проверка не пустая: имена концов на этих листах есть, и они — «Б<n>».
        const expected = { "713К.4": ["connections", "print kit", "sheet", "station", "td kit", "wire map"], "одинаковые колодки": ["connections", "print kit", "sheet", "wire map"],
          "физическая схема": ["connections", "print kit", "sheet", "td kit"] }[name] ?? [];
        expect([...named], name).toEqual(expect.arrayContaining(expected));
        if (name === "713К.4") {
          expect(shown["print kit"]).toContain("поверх разъёма Б1");
          const sleeve = ops(own).at(-1) as Row;
          expect(operationKeyOf(sleeve)).toBe("HEAT_TTK_short::op:heatShrB1::B");
          expect(operationKeyOf({ ...sleeve, operation_key: "" })).toBe("HEAT_TTK_short::поверх разъёма В1::B");
        }
      }
    } finally { thawClock(); }
  }, 300_000);
});

describe("поле `connector` операции: ключ со старой «В», людям — буква документа", () => {
  const keyed = (connector: string, more: Row = {}): Row => ({ connector, side: "B", ...more, endLetters: "АБ" });

  it.each([
    ["поверх разъёма В1", "поверх разъёма Б1"], ["поверх разъёма В", "поверх разъёма Б"], ["на месте разделки В (2)", "на месте разделки Б (2)"],
    ["обжим А и В", "обжим А и Б"], ["обжим А и В SYM-001T (А) / T-DS1071 (В)", "обжим А и Б SYM-001T (А) / T-DS1071 (Б)"],
    ["провод 1, жила 2, конец В; провод 3, жила 1, конец А", "провод 1, жила 2, конец Б; провод 3, жила 1, конец А"], ["B", "Б"],
    // Названия, артикулы, обозначения по чертежу и сторона А — как есть.
    ["поверх разъёма А1", "поверх разъёма А1"], ["Корпус (В)", "Корпус (В)"], ["В1", "В1"], ["X1 «В2»", "X1 «В2»"], ["под пайку С1, С2", "под пайку С1, С2"],
    ["поверх разъёма Вилка", "поверх разъёма Вилка"], ["SYM (А) / T-DS (В)", "SYM (А) / T-DS (В)"],
    ["поверх разъёма В-2", "поверх разъёма В-2"], ["на месте разделки В/2", "на месте разделки В/2"], ["поверх разъёма В1 · № 5ca1677c461f9490", "поверх разъёма Б1 · № 5ca1677c461f9490"], ["", ""],
  ])("«%s» → «%s»; без ключа — как записано", (stored, shown) => {
    expect(etkConnectorShown(keyed(stored), stored)).toBe(shown);
    expect(etkConnectorShown({ connector: stored, side: "B" }, stored)).toBe(stored);
  });

  it("пусто — пусто: ни «null», ни кусков замены", () => {
    [null, undefined, ""].forEach((value) => expect(etkConnectorShown({ endLetters: "АБ" }, value)).toBe(""));
    [undefined, null, "", "B"].forEach((side) => expect(etkSideShown({ endLetters: "АБ", side })).toBe(side ? "Б" : ""));
    expect([etkSideShown({ side: "B" }), etkSideShown({})]).toEqual(["B", ""]);
    // Операции без разъёма и стороны во всех местах, что показывают поле.
    const bare = { position: 1, type: "insTerm", side: "", fields: { pinout: true, wires: [{ name: "МГТФ 0,5", pins: [1] }] }, endLetters: "АБ" } as Row;
    expect(etkPfPinRows([bare as unknown as EtkDocOperation])[0].connector).toBe("");
    expect(etkPfPinRows([{ ...bare, connector_article: "Ф-6" } as unknown as EtkDocOperation])[0].connector).toBe("Ф-6");
    expect(etkStationPins({ ...bare, connector_article: "Ф-6", housing: { n: 2 } }).map((item) => item.connector)).toEqual(["Ф-6", "Ф-6"]);
    expect(etkStationNumbers(bare).rows.map((item) => `${item.what}: ${item.value}`)).toEqual(["Колодка: нет в карте", "Контактов: 1"]);
    const twins = [bare, { ...bare, position: 2 }];
    const { container } = render(<EtkOperationStation operation={bare} allOps={twins} number={1} total={2} />);
    expect(`${etkOpLabel(bare, twins)} ${etkFigure(bare)} ${navSub(bare as EtkDocOperation)} ${operationName(bare as unknown as Parameters<typeof operationName>[0])} ${container.innerHTML}`).not.toMatch(/\$1|\(А\) \/|undefined|null/);
  });

  it("обжим, монтаж и пайка разъёма, который на чертеже назван «B»: с артикулом — имя, без него — сторона", () => {
    ["prsTerm", "insTerm", "solderConn"].forEach((type) => {
      expect(etkConnectorShown(keyed("B", { type, connector_article: "XHP-2" }), "B"), type).toBe("B");
      expect(etkConnectorShown(keyed("B", { type, connector_article: "" }), "B"), type).toBe("Б");
    });
    expect(etkConnectorShown(keyed("B", { type: "coaxHousing", connector_article: "SMA-C316F" }), "B")).toBe("Б");
  });

  it("разъём, названный «B», на операции стороны А — имя, а не сторона", () => {
    expect(etkConnectorShown(keyed("B", { side: "A" }), "B")).toBe("B");
  });

  it("строка маршрута, название среди одноимённых и таблица присоединений", () => {
    const heat = (connector: string, side: string, position: number): Row => ({ position, type: "heatTut", code: "HEAT_TTK_short", connector, side, card: { name: "Усадка" }, fields: {}, endLetters: "АБ" });
    expect(navSub(heat("поверх разъёма В1", "B", 1) as EtkDocOperation, false)).toBe("поверх разъёма Б1");
    const heats = [heat("поверх разъёма А1", "A", 1), heat("поверх разъёма В1", "B", 2)];
    expect(etkOpLabel(heats[1], heats)).toContain("поверх разъёма Б1");
    expect(etkOpLabel(heats[1], heats)).not.toMatch(/В1/);
    const pins = { type: "insTerm", side: "B", connector: "", connector_article: "Ф-6", fields: { wires: [{ name: "МГТФ 0,5", pins: [1] }] } };
    expect(etkPfPinRows([pins as unknown as EtkDocOperation])[0].connector).toBe("Ф-6 · B");
    expect(etkPfPinRows([{ ...pins, endLetters: "АБ" } as unknown as EtkDocOperation])[0].connector).toBe("Ф-6 · Б");
  });

  it("«Откуда → куда» по рёбрам схемы: второй узел того же артикула — «XHP-2 (Б)»; рёбра идут по прежнему `id`", () => {
    const operation = { type: "insTerm", side: "A", connector_article: "XHP-2", fields: { wires: [{ name: "МГТФ 0,5", pins: [1] }] } };
    const document = { operations: [operation], topology: { nodes: [{ id: "XHP-2", conn: "XHP-2", side: "A" }, { id: "XHP-2 (В)", conn: "XHP-2", side: "B" }], edges: [{ from: "XHP-2", to: "XHP-2 (В)", wires: ["МГТФ 0,5"] }] } };
    const link = (doc: Row) => etkPinLinks(doc, operation, { topology: true })({ connector: "", pin: 1, wire: "МГТФ 0,5", color: "", section: "" });
    expect(link(document)).toBe("XHP-2:1 → XHP-2 (В)");
    expect(link({ ...document, endLetters: "АБ" })).toBe("XHP-2:1 → XHP-2 (Б)");
  });
});

describe("имя по ключу и обозначение чертежа не путаются", () => {
  const pin = (epId: string, side: string, idx: number, label: string) => ({ end: { idx, unit: 0, side }, kind: "pin", epId, pin: 1, conn: "XHP-4", label });
  const doc = (label: string, letters: boolean): Row => ({ operations: [], build_config: { ...(letters ? { endLetters: "АБ" } : {}), tab: "complex", topologyVersion: 1, wires: [],
    physicalConnections: [{ idx: 1, unit: 0, wire: "НВ4", from: pin("a", "A", 1, label), to: pin("b", "B", 1, "") }], ops: [{ epId: "b", epKey: "В1", side: "B", type: "insTerm" }] } });
  const cells = (source: Row) => etkDocumentConnectionRows(source).flat().join(" | ");

  it("разъём чертежа «Б1» и разъём без обозначения с ключом «В1»: второй — «Б1 (сторона Б)»", () => {
    expect(cells(doc("Б1", true))).toContain("Контакт разъёма · Б1 · XHP-4");
    expect(cells(doc("Б1", true))).toContain("Контакт разъёма · Б1 (сторона Б) · XHP-4");
    expect(cells(doc("X1", true))).toContain("Контакт разъёма · Б1 · XHP-4");
    expect(cells(doc("X1", true))).not.toContain("(сторона");
    expect(cells(doc("Б1", false))).toContain("Контакт разъёма · В1 · XHP-4");
    expect(cells(doc("В1", false))).not.toContain("(сторона");
  });

  it("обозначение «В1» без ключа операции остаётся «В1» и на схеме связей", () => {
    const source = doc("В1", true);
    ((source.build_config as Row).ops as Row[]).length = 0;
    const connector = etkLinkScheme(source)?.connectors.find((item) => item.id === "a");
    expect([connector?.key, connector?.name, connector?.designation]).toEqual(["В1", undefined, "В1"]);
  });

  it("сросток, названный на чертеже «В1», — «В1» в таблице соединений и на плоской схеме Э4", () => {
    const connections = [{ wire: "НВ4", from: { end: "А1", conn: "XHP-2", pin: 1 }, to: { end: "В1", kind: "splice" } }, { wire: "НВ4", from: { end: "А1", conn: "XHP-2", pin: 2 }, to: { end: "В2", conn: "PHR-2", pin: 1 } }];
    const source = { endLetters: "АБ" };
    expect(etkConnectionRows(connections, source).map((row) => row[4])).toEqual(["В1", "Б2 · PHR-2"]);
    expect((wireMapModel(connections, null, {}, source)?.columns ?? []).flat().map((item) => item.title).sort()).toEqual(["А1", "Б2", "В1"]);
  });
});

describe("документ с endLetters «АБ» целиком: «программы разделки коакса» и «716К коаксиал»", () => {
  it.each(["программы разделки коакса", "716К коаксиал"])("%s: рисунки, чипы и таблицы чисел каждой операции — только «А»/«Б»", (name) => {
    const doc = withLetters(etkRefDocs()[name]);
    let seen = 0;
    ops(doc).forEach((operation, index) => {
      const shown = places(operation, doc);
      const letters = [...shown.figure, ...shown.chips, ...shown.numbers];
      seen += letters.length;
      expect(letters.filter((letter) => letter !== "А" && letter !== "Б"), `${name}, операция ${index + 1}`).toEqual([]);
    });
    expect(seen).toBeGreaterThan(0);
  });

  it("рисунок изделия ПФ с метками: с ключом «у конца Б» и для «Б», и для «В»", () => {
    const marked = etkRefMarkedSma();
    const config = { ...(marked.build_config as Row), endLetters: "АБ" };
    const finalGroup = { key: "f", name: "Изделие", ops: [1], final: true } as unknown as Parameters<typeof coaxPfArt>[0];
    const art = coaxPfArt(finalGroup, [ops(marked)[0]], config) ?? "";
    expect([...art.matchAll(/M-\d · [^<]+/g)].map((match) => match[0])).toEqual(["M-1 · у конца А", "M-2 · у конца А", "M-3 · у конца Б", "M-4 · у конца Б", "M-5 · у конца Б", "M-6 · середина"]);
  });
});

describe("документ без ключа: подпись стороны в данных читается, как на main", () => {
  const smaOps = ops(docOf(smaFixture));
  const parts = smaOps.find((operation) => operation.type === "coaxInsTut" && (((operation.fields as Row).coaxParts as Row | undefined)?.ends)) as Row;
  const withSide = (operation: Row, side: string): Row => {
    const own = (operation.fields as Row).coaxParts as Row;
    return { ...operation, fields: { ...(operation.fields as Row), coaxParts: { ...own, ends: (own.ends as Row[]).map((item, index) => (index ? { ...item, side } : item)) } } };
  };

  it("надеть детали: конец с подписью «Б», «б», «в», «b» — на main это «Сторона А»; так и остаётся. С ключом «Б» — конец Б", () => {
    ["Б", "б", "в", "b"].forEach((side) => {
      const old = etkFigure(withSide(parts, side));
      expect(old, side).not.toMatch(/Сторона [БВ] — /);
    });
    expect(etkFigure({ ...withSide(parts, "Б"), endLetters: "АБ" })).toContain("Сторона Б — ");
  });

  it("рисунок ПФ коакса: метка «у конца Б» в старом документе — «середина», как на main; с ключом — у конца Б", () => {
    expect([etkEndSideIn({}, "Б"), etkEndSideIn({}, "в"), etkEndSideIn({ endLetters: "АБ" }, "Б"), etkEndSideIn({ build_config: { endLetters: "АБ" } }, "б")]).toEqual(["", "B", "B", "B"]);
    const config = docOf(smaFixture).build_config as Row, coax = (config.coax ?? {}) as Row;
    const marked = (letters: boolean) => ({ ...config, ...(letters ? { endLetters: "АБ" } : {}), coax: { ...coax, marks: [{ text: "M-1", place: "Б" }] } });
    const finalGroup = { key: "f", name: "Изделие", ops: [1], final: true } as unknown as Parameters<typeof coaxPfArt>[0];
    const art = (letters: boolean) => coaxPfArt(finalGroup, [smaOps[0]], marked(letters)) ?? "";
    expect(art(false)).toContain("M-1 · середина");
    expect(art(true)).toContain("M-1 · у конца Б");
  });
});

describe("чипы шапки: группы по ключам A/B, буква — на выходе", () => {
  const crimp = (ends: Row[], strip: Row, letters = true): Row => ({
    position: 1, type: "cutWireCrimp", code: "CUT_WIRE+2crimp", side: "A", ...(letters ? { endLetters: "АБ" } : {}),
    fields: { lengthKd: "320", crimpEnds: ends, strip }, card: { name: "Резка с обжимом", steps: [] }, result: [],
  });
  const end = (ends: string[], applicator: string, strip: string): Row => ({ ends, art: `T-${applicator}`, applicator, crimpHeight: "0,9", pullForce: "20", strip });

  it("обжим одного конца: группа «А»; только второго — «Б»", () => {
    const one = (ends: string[], side: string): Row => ({ ...crimp([end(ends, "A7", "2,5")], {}), type: "prsTerm", code: "PRS_TERM", side });
    expect(etkHeadChips(one(["A"], "A")).map((group) => group.end)).toEqual(["А"]);
    expect(etkHeadChips(one(["B"], "B")).map((group) => group.end)).toEqual(["Б"]);
  });

  it("два конца с разными числами: «А», «Б»; во всём одинаковые — одна группа «А и Б»", () => {
    const two = crimp([end(["A"], "A7", "2,5"), end(["B"], "A14", "3,2")], { a: true, b: true, lenA: "2,5", lenB: "3,2" });
    expect(etkHeadChips(two).map((group) => group.end)).toEqual(["А", "Б", ""]);
    const same = crimp([end(["A", "B"], "A9", "3")], { a: true, b: true, lenA: "3", lenB: "3" });
    expect(etkHeadChips(same).map((group) => group.end)).toEqual(["А и Б", ""]);
  });

  it("тот же документ без ключа — прежние «А», «В», «А и В»", () => {
    const two = crimp([end(["A"], "A7", "2,5"), end(["B"], "A14", "3,2")], { a: true, b: true, lenA: "2,5", lenB: "3,2" }, false);
    expect(etkHeadChips(two).map((group) => group.end)).toEqual(["А", "В", ""]);
    const same = crimp([end(["A", "B"], "A9", "3")], { a: true, b: true, lenA: "3", lenB: "3" }, false);
    expect(etkHeadChips(same).map((group) => group.end)).toEqual(["А и В", ""]);
  });

  it("чип и строка таблицы называют конец одной функцией", () => {
    const two = crimp([end(["A"], "A7", "2,5"), end(["B"], "A14", "3,2")], { a: true, b: true, lenA: "2,5", lenB: "3,2" });
    expect(etkStationNumbers(two).rows.find((row) => row.what === "Аппликатор" && row.value === "A14")?.where).toBe(etkNumbersEnd("B", two));
    expect(etkMergeEnds([{ what: "Зачистка", where: "А", value: "3 мм", kind: "ok", calc: false }], [{ what: "Зачистка", where: "Б", value: "3 мм", kind: "ok", calc: false }], two)
      .map((row) => row.where)).toEqual(["А и Б"]);
  });
});

describe("etkEndLetter", () => {
  it("ключ «АБ» в операции или в build_config документа — «А»/«Б»; без ключа — прежняя буква места", () => {
    expect([etkEndLetter({ endLetters: "АБ" }, "A"), etkEndLetter({ endLetters: "АБ" }, "B", "B", "A")]).toEqual(["А", "Б"]);
    expect(etkEndLettersAB({ build_config: { endLetters: "АБ" } })).toBe(true);
    expect([etkEndLetter({}, "B"), etkEndLetter(undefined, "B", "Б"), etkEndLetter(null, "A", "B", "A"), etkEndLetter({ endLetters: "АВ" }, "B")]).toEqual(["В", "Б", "A", "В"]);
    expect([etkBothEnds({ endLetters: "АБ" }), etkBothEnds({})]).toEqual(["А и Б", "А и В"]);
  });

  it("сторона из подписи данных: «Б», «В» и латиница — конец B; «А»/«A» — A; иное — нет", () => {
    expect(["Б", "В", "B", "b", "б", "А", "A", "а", "", "середина", "AB"].map(etkEndSide)).toEqual(["B", "B", "B", "B", "B", "A", "A", "A", "", "", ""]);
  });
});
