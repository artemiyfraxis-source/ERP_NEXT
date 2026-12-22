// Буква конца на листе ЭТК — одна функция (`etkEndLetter`, план ETK end letters, 22.12.2026): документ с `endLetters: "АБ"`
// пишет концы «А» и «Б» во всех местах листа; документ без ключа — выданный, контролируемый — выглядит байт в байт как на main.
// @ts-ignore — типы node в проекте не подключены: хеш снимка и выгрузка для сравнения
import { createHash } from "node:crypto";
// @ts-ignore — см. выше
import { writeFileSync } from "node:fs";
import { cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Principal, ProjectTechcard } from "./api";
import { EtkOperationStation } from "./EtkOperationStation";
import { wireMapModel } from "./EtkHarnessE4";
import { EtkSheet } from "./ProjectEtk";
import { etkContactSpecs, etkDrawHarness, etkParams, type EtkTopologyData } from "./etkDraw";
import { etkBothEnds, etkEndLetter, etkEndLettersAB, etkEndSide } from "./etkEndLetter";
import { etkPfArt } from "./etkPfArt";
import { etkPrintPages } from "./etkPrint";
import { etkPfGroups, etkRouteOf, type EtkPfOperation } from "./etkRoute";
import { etkStationDocumentHtml } from "./etkPrintStation";
import { etkSheetModeKey } from "./etkSheetMode";
import { etkHeadChips, etkMergeEnds, etkNumbersEnd, etkStationNumbers } from "./etkStationData";
import { buildPrintDocumentHtml } from "./print";
import { buildTdKitHtml } from "./tdPrintSheets";
import type { TdPrintModel } from "./tdTypes";
import coaxFixture from "./__fixtures__/coaxSerialEtk.json";
import smaFixture from "./fixtures/coaxSmaRg316Rev1.json";
import wireFixture from "./fixtures/ds1071OpenEndKb2.json";
import harnessFixture from "./test/etk713k4Built.json";

type Row = Record<string, unknown>;

afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); });

const docOf = (fixture: unknown) => (((fixture as Row).document ?? fixture) as Row);
const ops = (doc: Row) => doc.operations as Row[];
const card = (document: Row) => ({ id: "c1", version: 3, project: "999К.9", item_index: "КБ1", product_name: "Демо", status: "Выдана", revision: 2,
  issued_at: "2026-12-01T10:00:00", updated_at: "2026-12-01T10:00:00", document }) as unknown as ProjectTechcard;
const viewer: Principal = { user: { id: "u-view", email: "t@x.ru", name: "Сотрудник", department: "" }, roles: [], permissions: { techcards: "view" } } as Principal;
const quietFetch = () => vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
  new Response(JSON.stringify({ items: [], tasks: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));

/** Документ правил 7: сборщик пишет `endLetters` в `build_config` и копирует в каждую операцию. */
function withLetters(doc: Row): Row {
  const copy = structuredClone(doc);
  copy.build_config = { ...(copy.build_config as Row ?? {}), endLetters: "АБ" };
  copy.operations = ops(copy).map((operation) => ({ ...operation, endLetters: "АБ" }));
  return copy;
}

/* ── Выданные документы: снимок main ─────────────────────────────────────────────────────────────────────────────── */

/** Идентификаторы React (`useId`) зависят от порядка отрисовки в процессе — не часть вида листа. */
const plain = (html: string) => html.replace(/«r[0-9a-z]+»|:r[0-9a-z]+:/g, "«r»");

/** Всё, что лист показывает по документу: числа шапки и таблицы, карточка операции у станка, экран «У станка» и «Полный по СТО»
 *  каждой операции, печать листов операций и печать комплекта. */
function renders(doc: Row): Record<string, string> {
  const out: Record<string, string> = {};
  const own = ops(doc);
  own.forEach((operation, index) => {
    out[`chips ${index + 1}`] = JSON.stringify(etkHeadChips(operation));
    out[`numbers ${index + 1}`] = JSON.stringify(etkStationNumbers(operation));
    out[`params ${index + 1}`] = JSON.stringify(etkParams(operation));
    const { container, unmount } = render(<EtkOperationStation operation={operation} allOps={own} document={doc} number={index + 1} total={own.length} />);
    out[`station ${index + 1}`] = plain(container.innerHTML);
    unmount();
  });
  quietFetch();
  (["station", "full"] as const).forEach((mode) => {
    if (mode === "full") window.localStorage.setItem(etkSheetModeKey(viewer.user.id), "full");
    own.forEach((_operation, index) => {
      const { container, unmount } = render(<EtkSheet card={card(doc)} principal={viewer} focus={{ position: index + 1 }} onChange={() => undefined} />);
      out[`sheet ${mode} ${index + 1}`] = plain(container.innerHTML);
      unmount();
    });
  });
  window.localStorage.clear();
  out["print station"] = plain(etkStationDocumentHtml("Листы", card(doc)));
  out["print kit"] = plain(buildPrintDocumentHtml("ТК", etkPrintPages(card(doc), [])));
  return out;
}

/** Виды, которые кормят вызывающие вне файлов листа (ProjectEtk, etkPrint, etkPfArt, tdPrintSheets): строки
 *  «Комплектующих», схема жгута и плоская схема Э4, рисунки ПФ, лист в окне задания монтажника, комплект ТД (ЕСТД). */
function callerRenders(doc: Row): Record<string, string> {
  const out: Record<string, string> = {};
  const own = ops(doc);
  own.forEach((operation, index) => {
    const arts = [...new Set((operation.components as Row[] | undefined ?? []).map((row) => String(row.art ?? "")))];
    out[`specs ${index + 1}`] = JSON.stringify(arts.map((art) => etkContactSpecs((operation.fields ?? {}) as Row, art, operation)));
  });
  out["harness"] = etkDrawHarness(doc.topology as EtkTopologyData | undefined, {}, doc);
  out["wire map"] = JSON.stringify(wireMapModel(doc.connections, (doc.topology ?? null) as EtkTopologyData | null, {}, doc));
  etkPfGroups(etkRouteOf(doc), own as unknown as EtkPfOperation[]).forEach((group, index) => {
    out[`pf art ${index + 1}`] = JSON.stringify(etkPfArt({ group, document: doc, operations: group.ops.map((position) => own[position - 1]).filter(Boolean) }));
  });
  quietFetch();
  own.forEach((_operation, index) => {
    const { container, unmount } = render(<EtkSheet card={card(doc)} principal={viewer} task taskId="t1" focus={{ position: index + 1 }} onChange={() => undefined} />);
    out[`sheet task ${index + 1}`] = plain(container.innerHTML);
    unmount();
  });
  out["td kit"] = plain(buildTdKitHtml(tdModel(doc)));
  return out;
}

function tdModel(doc: Row): TdPrintModel {
  const person = (name: string, title = "") => ({ name, title });
  return {
    issue: {
      id: "i1", version: 1, project_card_id: "p", change_no: 0, status: "active", status_label: "действует", etk_revision: 2, current_etk_revision: 2,
      has_changes: false, sequence_no: 1, org_code: "ФРАК", method_code: "85", litera: "О1",
      designations: { vtd: "ФРАК.10185.00007", mk: "ФРАК.10185.00007 МК", ke: "ФРАК.10185.00007 КЭ", ok: "ФРАК.10185.00007 ОК", ok_tk: "ФРАК.60102.00007", vm: "ФРАК.10185.00007 ВМ", vo: "ФРАК.10185.00007 ВО" },
      signatories: { developer: person("Иванов И.И."), checker: person("Петров П.П."), normcontrol: person("Сидоров С.С."), approver: person("Козлов К.К.", "Главный инженер"), agreed_vp: person("", "") },
      notice_no: "", reason: "", workshop: "Цех электромонтажа", site: "ЦАР",
      created_at: "2026-10-20T10:00:00", created_by: "x", approved_at: null, annulled_at: null,
    },
    card: { ...card(doc), td_ops: {} },
    sto_sections: {}, changes: [], sto: { designation: "СТО ФРАК-001-2026", revision: "2", title: "Типовые дефекты и критерии приёмки" },
  } as unknown as TdPrintModel;
}

const sha = (text: string): string => createHash("sha256").update(text).digest("hex").slice(0, 16);

/** Отпечаток каждого вида: все операции вида подряд («station 1», «station 2», …) — одна строка, её sha256 (16 знаков). */
function prints(shown: Record<string, string>): Record<string, string> {
  const kinds = new Map<string, string[]>();
  Object.entries(shown).forEach(([key, value]) => {
    const kind = key.replace(/ \d+$/, "");
    kinds.set(kind, [...(kinds.get(kind) ?? []), `${key}\n${value}`]);
  });
  return Object.fromEntries([...kinds].map(([kind, parts]) => [kind, sha(parts.join("\n\n"))]));
}

const FIXTURES: Record<string, Row> = { "713К.4": docOf(harnessFixture), "SMA RG316": docOf(smaFixture), "716К коаксиал": docOf(coaxFixture), "ds1071": docOf(wireFixture) };

/* Снимок origin/main a77a806f0 ДО правки (функциями этого файла): разметка 10,7 МБ на четыре документа, поэтому в тесте — её
   sha256 по видам. Расхождение ищут выгрузкой: ETK_LETTERS_DUMP=<папка> npx vitest run src/etkEndLetters.test.tsx на main и на
   ветке, затем diff файлов <документ>.raw.json. */
const MAIN: Record<string, Record<string, string>> = {
  "713К.4": {
    chips: "23b1835d9b0d0d04", numbers: "05ae0fce1f3f6413", params: "47c5e060b3f58183", station: "1c4e96bb6d438558",
    "sheet station": "ff897ac450a40e8b", "sheet full": "e46c0e779bc6f621", "print station": "ff0a770bc3dbb7c4", "print kit": "ffc4ffbc449a5d55",
  },
  "SMA RG316": {
    chips: "695d90d6e23973dd", numbers: "f81f0fab99189438", params: "f0f7d9ff9b6734e3", station: "a18ad92d5bb2bee9",
    "sheet station": "4301a761903cc71d", "sheet full": "add0eacf0ff27388", "print station": "c965f16142c44291", "print kit": "f61b64ba67dbed0e",
  },
  "716К коаксиал": {
    chips: "f2e7396349cd0cf8", numbers: "b7b0991958b14356", params: "027ac479317e44a8", station: "c71989539c1f91d0",
    "sheet station": "60572cf2a05cbd45", "sheet full": "58245299352be1f3", "print station": "39fcd4ae4dc017bc", "print kit": "e428904475486d3f",
  },
  "ds1071": {
    chips: "0c068aac88a45448", numbers: "6b08a1ad6340054b", params: "98033784f276d07d", station: "3623d1859a4fd48e",
    "sheet station": "758bc1084bf9ac6c", "sheet full": "122337f2e7bd383a", "print station": "4da1fb591ba3132f", "print kit": "8a14dea89aeabed0",
  },
};

/* Те же документы через виды вызывающих (снимок origin/main 3cd73f151 до их правки, тем же способом). */
const MAIN_CALLERS: Record<string, Record<string, string>> = {
  "713К.4": { specs: "8ee36956eaa602be", harness: "8e720a6bcf941190", "wire map": "d35c539472bfb51d", "pf art": "fa5f51fabfb19b41", "sheet task": "1516aac1c02a299f", "td kit": "afcd59a941a197a9" },
  "SMA RG316": { specs: "ef54e407bf6904bb", harness: "c7eacb8ccadb7a65", "wire map": "6e4d25822a602869", "pf art": "df674f047ab3e63c", "sheet task": "a24293a7b0023f87", "td kit": "4481426fabb7e50a" },
  "716К коаксиал": { specs: "12a9e8ce2e1742a7", harness: "c7eacb8ccadb7a65", "wire map": "6e4d25822a602869", "pf art": "6d73914ce27c5d4f", "sheet task": "bf87e45702cb7c81", "td kit": "96bd6351c63228b1" },
  "ds1071": { specs: "9d72653381f81193", harness: "c7eacb8ccadb7a65", "wire map": "6e4d25822a602869", "pf art": "38aa129addb4c241", "sheet task": "9dd928e1c6c93ee5", "td kit": "285449b9fa36e2e1" },
};

describe("документ без endLetters — как на main, байт в байт", () => {
  it.each(Object.keys(FIXTURES))("%s: экран, оба режима листа, обе печати и числа", (name) => {
    const shown = renders(FIXTURES[name]);
    const dump = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env.ETK_LETTERS_DUMP;
    if (dump) {
      writeFileSync(`${dump}/${name}.json`, JSON.stringify(prints(shown), null, 1));
      writeFileSync(`${dump}/${name}.raw.json`, JSON.stringify(shown, null, 1));
    }
    expect(prints(shown)).toEqual(MAIN[name]);
  }, 120_000);

  it.each(Object.keys(FIXTURES))("%s: «Комплектующие», схема жгута и Э4, рисунки ПФ, окно задания, комплект ТД", (name) => {
    const shown = callerRenders(FIXTURES[name]);
    const dump = (globalThis as { process?: { env: Record<string, string | undefined> } }).process?.env.ETK_LETTERS_DUMP;
    if (dump) {
      writeFileSync(`${dump}/${name}.callers.json`, JSON.stringify(prints(shown), null, 1));
      writeFileSync(`${dump}/${name}.callers.raw.json`, JSON.stringify(shown, null, 1));
    }
    expect(prints(shown)).toEqual(MAIN_CALLERS[name]);
  }, 120_000);
});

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

  it("печать «У станка» и полный лист: буква конца — только «А»/«Б»", () => {
    quietFetch();
    window.localStorage.setItem(etkSheetModeKey(viewer.user.id), "full");
    [harness, sma].forEach((doc) => {
      const html = etkStationDocumentHtml("Листы", card(doc)).replace(/<style[\s\S]*?<\/style>/g, "");
      const { container, unmount } = render(<EtkSheet card={card(doc)} principal={viewer} focus={{ position: 1 }} onChange={() => undefined} />);
      const sheet = container.innerHTML;
      unmount();
      [html, sheet].forEach((text) => {
        // Числа и шаги, которые лист пишет сам; тексты карт из шаблонов БД — дело сборщика (T1), они здесь не проверяются.
        const letters = set(endLetters(text.replace(/<[^>]+>/g, " ")).filter((letter) => /[АБВAB]/.test(letter)));
        expect(letters).toContain("Б");
      });
      expect(set([...html.matchAll(/<td>([АБВ])(?:, [^<]*)?<\/td>/g)].map((match) => match[1]))).not.toContain("В");
    });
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
