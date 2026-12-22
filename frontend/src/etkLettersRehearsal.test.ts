/* Репетиция «буквы концов ЭТК — один источник» (план T6, 22.12.2026): ни одна выданная карта не должна выглядеть иначе.
 *
 * Тест не меняет ничего и ничего не проверяет «по смыслу»: он берёт выданные документы выгрузки, отрисовывает каждый в
 * строки теми же чистыми функциями, что лист ЭТК, и пишет по документу отпечаток (sha256 каждой части) в `ETK_RENDER_OUT`
 * (новый файл: существующий не перезаписывается). Выгрузка — строки JSON, два вида:
 *   • ОТДАННЫЕ документы (`etk_letters_probe --dump-served`, {id, project, item, served, …}) — то, что API отдаёт экрану
 *     после слоя чтения `etk_read` (маршрут, части, цепочка генератора, концы проводов). Это основной режим
 *     (`ETK_RENDER_FROM=served`, по умолчанию): рисуется `served.document`, карточка — как её отдал API;
 *   • ХРАНИМЫЕ документы (`--dump-docs`, {id, project, item, document}) — `ETK_RENDER_FROM=stored`.
 * В отпечатке записан источник; два файла разных источников не сравниваются. Репетиция гоняет его ДВАЖДЫ — на
 * main и на кандидате — и сравнивает два файла: ждём «N/N без изменений, diff 0».
 *
 * Что отрисовывается (файлы frontend/src):
 *   на операцию — название (etkOpHead.etkOperationTitle, etkSheetModel.etkOpLabel), краткие шаги и проверки, «Сдать»
 *     (etkSheetModel.etkShortSteps / etkCheckRows / etkHandoff), таблица чисел «Числа этого изделия» (etkStationData.
 *     etkStationNumbers, в т.ч. «Сторона А/В»), чипы шапки (etkHeadChips), присоединения (etkStationPins + etkPinLinks),
 *     время, ПФ, пайка, артикул контакта, строка «Взять», оборудование, концы группы (etkFigOps.etkGroupEnds), разъём
 *     (etkEndpoint.etkConnectorName), РИСУНОК операции (etkDraw.etkFigure с etkFigContext: фигура резки «А/Б», коаксиал,
 *     обжим, колодка), шаги карточки как записаны, и вся карточка «У станка» как разметка (EtkOperationStation через
 *     renderToStaticMarkup);
 *   на документ — печать листов «У станка» (etkPrintStation.etkStationDocumentHtml) и печатные страницы комплекта
 *     (etkPrint.etkPrintPages).
 * Дата печати подменена (2026-12-22), каждая часть считается дважды: часть, которая сама меняется между двумя
 * отрисовками одного процесса, помечена `unstable`: это видно в отчёте, а сравнение ПАДАЕТ, пока на любой из сторон есть
 * нестабильная часть, — скрытое изменение не должно пройти как «diff 0».
 *
 * Использование (выгрузка лежит вне репозитория, на сервере репетиции):
 *   cd frontend
 *   ETK_DOCS_DUMP=/out/served-main.jsonl ETK_RENDER_OUT=/out/render-main.jsonl      npx vitest run src/etkLettersRehearsal.test.ts   # на main
 *   ETK_DOCS_DUMP=/out/served-cand.jsonl ETK_RENDER_OUT=/out/render-cand.jsonl      npx vitest run src/etkLettersRehearsal.test.ts   # на кандидате
 *   ETK_RENDER_COMPARE=/out/render-main.jsonl,/out/render-cand.jsonl  npx vitest run src/etkLettersRehearsal.test.ts --disable-console-intercept
 * (Каждая сторона рисует СВОЮ выгрузку отданных документов: main — из образа main, кандидат — из образа кандидата.)
 * Режим сравнения печатает «N/N без изменений, diff 0» и падает при diff > 0 с перечнем документов и частей (до 20); то же
 * пишет в файл `<второй файл>.compare.txt` (vitest прячет console.log; увидеть сразу — ключ `--disable-console-intercept`).
 * Без ETK_DOCS_DUMP отрисовка пропускается; без ETK_RENDER_COMPARE режим сравнения пропускается. */
// @ts-ignore — типы node в проекте не подключены (как в routeRules.test.ts)
import { createHash } from "node:crypto";
// @ts-ignore
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
// @ts-ignore
import { tmpdir } from "node:os";
// @ts-ignore
import { join } from "node:path";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import type { ProjectTechcard } from "./api";
import { EtkOperationStation } from "./EtkOperationStation";
import { etkFigure } from "./etkDraw";
import { etkConnectorName } from "./etkEndpoint";
import { etkFigBatch, etkFigContext } from "./etkFigContext";
import { etkGroupEnds } from "./etkFigOps";
import { etkOperationTitle } from "./etkOpHead";
import { etkConfigOp } from "./etkPfArt";
import { etkPrintPages } from "./etkPrint";
import { etkStationDocumentHtml } from "./etkPrintStation";
import { etkCheckRows, etkHandoff, etkOpLabel, etkShortSteps } from "./etkSheetModel";
import {
  equipmentLine, etkContactArticle, etkHeadChips, etkOperationPf, etkPinLinks, etkSolderLayoutNote, etkSolderParts,
  etkStationNumbers, etkStationPins, etkStationTime, takeLine, type Row,
} from "./etkStationData";

declare const process: { env: Record<string, string | undefined> };
const DUMP = process.env.ETK_DOCS_DUMP ?? "";
const OUT = process.env.ETK_RENDER_OUT ?? "";
const COMPARE = process.env.ETK_RENDER_COMPARE ?? "";
const FROM = (process.env.ETK_RENDER_FROM ?? "served") === "stored" ? "stored" : "served";
const PRINT_DAY = "2026-12-22T09:00:00+01:00";

export type Digest = { id: string; project: string; item: string; source?: string; ops: number; parts: Record<string, string>; unstable: string[] };
export type DumpRecord = { id: string; project: string; item: string; document?: unknown; served?: Row };

const obj = (value: unknown): Row => (value && typeof value === "object" && !Array.isArray(value) ? value as Row : {});
const rows = (value: unknown): Row[] => (Array.isArray(value) ? value.filter((item) => item && typeof item === "object") as Row[] : []);
const sha = (value: unknown) => createHash("sha256").update(typeof value === "string" ? value : JSON.stringify(value) ?? "undefined").digest("hex").slice(0, 16);

/** Часть отрисовки: значение или текст ошибки (две ошибки одинаковы — часть не изменилась). */
function attempt(make: () => unknown): string {
  try { return JSON.stringify(make()) ?? "undefined"; } catch (error) { return `ERROR ${error instanceof Error ? error.message : String(error)}`; }
}

/** Документ и карточка выгрузки в выбранном виде: отданный (как его получает экран) или хранимый. */
function subject(record: DumpRecord, from: "served" | "stored"): { document: Row; card: ProjectTechcard } {
  if (from === "served") {
    if (!record.served) throw new Error(`в выгрузке у ${record.project} / ${record.item} нет «served»: снимите её --dump-served или задайте ETK_RENDER_FROM=stored`);
    const document = obj(record.served.document);
    return { document, card: { ...record.served, id: record.id, document } as unknown as ProjectTechcard };
  }
  if (!record.document) throw new Error(`в выгрузке у ${record.project} / ${record.item} нет «document»: снимите её --dump-docs или задайте ETK_RENDER_FROM=served`);
  const document = obj(record.document);
  return { document, card: { id: record.id, version: 1, project: record.project, item_index: record.item, product_name: String(obj(document.kit).name ?? ""),
    revision: 1, status: "Выдана", document } as unknown as ProjectTechcard };
}

export function renderParts(record: DumpRecord, from: "served" | "stored" = FROM): { ops: number; parts: Record<string, () => unknown> } {
  const { document, card } = subject(record, from);
  const config = obj(document.build_config), operations = rows(document.operations);
  const parts: Record<string, () => unknown> = {};
  const batch = etkFigBatch(document), generator = etkConfigOp(document);
  operations.forEach((operation, index) => {
    const number = index + 1, key = `op${String(number).padStart(3, "0")}`, own = generator(operation);
    const part = (name: string, make: () => unknown) => { parts[`${key}.${name}`] = make; };
    part("title", () => [etkOperationTitle(operation, document), etkOpLabel(operation, operations, config), operation.title, operation.connector, operation.side]);
    part("steps", () => obj(operation.card).steps);
    part("short", () => etkShortSteps(operation, own));
    part("checks", () => etkCheckRows(operation, undefined, own));
    part("handoff", () => etkHandoff(operation, document));
    part("numbers", () => etkStationNumbers(operation));
    part("chips", () => etkHeadChips(operation));
    part("pins", () => { const link = etkPinLinks(document, operation, { topology: true }); return etkStationPins(operation).map((row) => [row, link(row)]); });
    part("time", () => [etkStationTime(operation), etkStationTime(operation, { exact: true })]);
    part("pf", () => etkOperationPf(document, operation, number));
    part("solder", () => [etkSolderParts(operation), etkSolderLayoutNote(operation), etkContactArticle(document, operation)]);
    part("lines", () => [equipmentLine(operation), takeLine(operation), etkGroupEnds(operation), etkConnectorName(document, operation)]);
    part("figure", () => etkFigure(operation, batch, etkFigContext(document, operation, batch)));
    part("station", () => renderToStaticMarkup(createElement(EtkOperationStation, { operation, allOps: operations, document, number, total: operations.length })));
  });
  parts["doc.station-print"] = () => etkStationDocumentHtml("ЭТК", card);
  parts["doc.print-pages"] = () => etkPrintPages(card, []);
  return { ops: operations.length, parts };
}

/** Отпечаток документа: каждая часть — дважды; расходящиеся между двумя проходами — в `unstable`. */
export function digestOf(record: DumpRecord, from: "served" | "stored" = FROM): Digest {
  const { ops, parts } = renderParts(record, from);
  const digest: Digest = { id: record.id, project: record.project, item: record.item, source: from, ops, parts: {}, unstable: [] };
  for (const [name, make] of Object.entries(parts)) {
    const first = attempt(make), second = attempt(make);
    if (first === second) digest.parts[name] = sha(first); else digest.unstable.push(name);
  }
  return digest;
}

export type Comparison = {
  total: number; same: number; different: Array<{ id: string; project: string; item: string; parts: string[] }>; missing: string[];
  /** «проект / КБ: часть (сторона)» — нестабильные части на любой из сторон; пока они есть, сравнение не пройдено. */
  unstable: string[]; sources: string[];
};

/** Два файла отпечатков (строки JSON) → итог: сколько документов без изменений и какие части разошлись. */
export function compareDigests(first: Digest[], second: Digest[]): Comparison {
  const right = new Map(second.map((digest) => [digest.id, digest]));
  const result: Comparison = { total: first.length, same: 0, different: [], missing: [], unstable: [],
    sources: [...new Set([...first, ...second].map((digest) => digest.source ?? "—"))] };
  for (const left of first) {
    const other = right.get(left.id);
    if (!other) { result.missing.push(`${left.project} / ${left.item}`); continue; }
    const names = new Set([...Object.keys(left.parts), ...Object.keys(other.parts)]);
    const skipped = new Set([...left.unstable, ...other.unstable]);
    result.unstable.push(...left.unstable.map((name) => `${left.project} / ${left.item}: ${name} (первый файл)`),
      ...other.unstable.map((name) => `${left.project} / ${left.item}: ${name} (второй файл)`));
    const changed = [...names].filter((name) => !skipped.has(name) && left.parts[name] !== other.parts[name]);
    if (changed.length || left.ops !== other.ops) result.different.push({ id: left.id, project: left.project, item: left.item, parts: changed });
    else result.same += 1;
  }
  result.missing.push(...second.filter((digest) => !new Map(first.map((item) => [item.id, item])).has(digest.id)).map((digest) => `только во втором: ${digest.project} / ${digest.item}`));
  return result;
}

export function summary(comparison: Comparison): string {
  const diff = comparison.different.length + comparison.missing.length;
  return `${comparison.same}/${comparison.total} без изменений, diff ${diff}`
    + (comparison.unstable.length ? `; НЕ ПРОЙДЕНО: нестабильных частей ${comparison.unstable.length}` : "")
    + (comparison.sources.length > 1 ? `; НЕ ПРОЙДЕНО: разные источники ${comparison.sources.join(" и ")}` : "");
}

/** Новый файл: существующий не перезаписывается (false — файл уже был). */
export function writeNew(path: string, content: string): boolean {
  try { writeFileSync(path, content, { encoding: "utf-8", flag: "wx", mode: 0o600 }); return true; } catch (error) {
    if ((error as { code?: string }).code === "EEXIST") return false;
    throw error;
  }
}

const readLines = (path: string): Array<Record<string, unknown>> =>
  (readFileSync(path, "utf-8") as string).split("\n").filter((line: string) => line.trim()).map((line: string) => JSON.parse(line));

beforeAll(() => { vi.useFakeTimers({ toFake: ["Date"] }); vi.setSystemTime(new Date(PRINT_DAY)); });
afterAll(() => { vi.useRealTimers(); });

describe("репетиция букв концов: отпечатки выданных ЭТК", () => {
  it.skipIf(!DUMP)("отрисовывает каждый выданный документ выгрузки и пишет отпечатки", () => {
    expect(existsSync(DUMP), `нет файла выгрузки ${DUMP}`).toBe(true);
    const records = readLines(DUMP) as DumpRecord[];
    expect(records.length).toBeGreaterThan(0);
    const digests = records.map((record) => digestOf(record));
    expect(digests.every((digest) => Object.keys(digest.parts).length > 0)).toBe(true);
    const unstable = digests.reduce((sum, digest) => sum + digest.unstable.length, 0);
    const partCount = digests.reduce((sum, digest) => sum + Object.values(digest.parts).length, 0);
    console.log(`отпечатков (${FROM}): ${digests.length} документов, ${partCount} частей, нестабильных частей: ${unstable}`);
    if (OUT) expect(writeNew(OUT, digests.map((digest) => JSON.stringify(digest)).join("\n") + "\n"), `файл ${OUT} уже есть — перезаписывать не буду`).toBe(true);
  }, 600_000);

  it.skipIf(!COMPARE)("сравнивает два файла отпечатков: N/N без изменений, diff 0", () => {
    const [firstPath, secondPath] = COMPARE.split(",").map((path: string) => path.trim());
    const comparison = compareDigests(readLines(firstPath) as unknown as Digest[], readLines(secondPath) as unknown as Digest[]);
    const report = [summary(comparison),
      ...comparison.different.slice(0, 20).map((item) => `РАЗЛИЧИЕ ${item.project} / ${item.item}: ${item.parts.slice(0, 12).join(", ") || "число операций"}`),
      ...comparison.missing.slice(0, 20).map((item) => `НЕТ ПАРЫ ${item}`)];
    console.log(report.join("\n"));
    if (comparison.unstable.length) report.push(...comparison.unstable.slice(0, 20).map((item) => `НЕСТАБИЛЬНО ${item}`));
    writeNew(`${secondPath}.compare.txt`, report.join("\n") + "\n");  // vitest прячет console.log без --disable-console-intercept
    expect(comparison.different, summary(comparison)).toEqual([]);
    expect(comparison.missing).toEqual([]);
    expect(comparison.unstable, "нестабильные части не сравниваются — это не «diff 0»").toEqual([]);
    expect(comparison.sources, "файлы сняты с разных источников").toHaveLength(1);
  });
});

describe("сравнение отпечатков (проверка самого инструмента, без выгрузки)", () => {
  const document = {
    kit: { project: "999К.1", index: "КБ1", name: "Жгут", part_quantity: "4" }, build_config: { partQty: 4 },
    operations: [{ position: 1, type: "cutWire", code: "CUT_WIRE+2strip", side: "", title: "Резка", connector: "разделка", connector_article: "",
      fields: { strip: { a: true, b: true, lenA: "5", lenB: "7" }, cutKd: "100" },
      card: { name: "Резка", steps: [{ number: "1", kind: "Операция", text: "Ввести длину зачистки стороны А и стороны В.", tolerance: "" }], tooling: [] } }],
  };
  const record = { id: "x1", project: "999К.1", item: "КБ1", document };
  /** Выгрузка «отданных» документов: конверт ответа API с документом внутри (как `GET /api/techcards/projects/{id}`). */
  const served = (doc: unknown, extra: Row = {}): DumpRecord => ({ id: "x1", project: "999К.1", item: "КБ1",
    served: { id: "x1", version: 3, project: "999К.1", item_index: "КБ1", product_name: "Жгут", revision: 2, status: "Выдана", document: doc, ...extra } });

  it("один и тот же документ даёт одни и те же отпечатки, изменённая буква — различие в шагах, в разметке карточки и в печати", () => {
    const before = digestOf(record, "stored"), again = digestOf(record, "stored");
    expect(Object.keys(before.parts).length).toBeGreaterThan(10);
    expect(before.unstable).toEqual([]);
    expect(compareDigests([before], [again])).toMatchObject({ total: 1, same: 1, different: [], missing: [] });
    const changed = structuredClone(record);
    (changed.document.operations[0].card.steps[0] as { text: string }).text = "Ввести длину зачистки стороны А и стороны Б.";
    const after = compareDigests([before], [digestOf(changed, "stored")]);
    expect(after.different).toHaveLength(1);
    expect(after.different[0].parts).toEqual(expect.arrayContaining(["op001.steps", "op001.station", "doc.print-pages"]));
    expect(summary(after)).toBe("0/1 без изменений, diff 1");
    expect(summary(compareDigests([before], [again]))).toBe("1/1 без изменений, diff 0");
  });

  it("документ без пары и лишний документ — это diff", () => {
    const one = digestOf(record, "stored"), other = digestOf({ ...record, id: "x2", item: "КБ2" }, "stored");
    const result = compareDigests([one], [other]);
    expect(result.missing).toHaveLength(2);
    expect(summary(result)).toBe("0/1 без изменений, diff 2");
  });

  it("документ без операций и без build_config не ломает отрисовку (старая форма)", () => {
    const digest = digestOf({ id: "x3", project: "p", item: "i", document: {} }, "stored");
    expect(digest.ops).toBe(0);
    expect(Object.keys(digest.parts)).toEqual(expect.arrayContaining(["doc.station-print", "doc.print-pages"]));
  });

  it("сравнение двух файлов читает строки JSON", () => {
    const folder = mkdtempSync(join(tmpdir(), "etk-render-"));
    try {
      const a = digestOf(record, "stored");
      writeFileSync(join(folder, "a.jsonl"), JSON.stringify(a) + "\n", "utf-8");
      expect(readLines(join(folder, "a.jsonl"))).toHaveLength(1);
      expect(summary(compareDigests(readLines(join(folder, "a.jsonl")) as unknown as Digest[], [a]))).toBe("1/1 без изменений, diff 0");
    } finally { rmSync(folder, { recursive: true, force: true }); }
  });

  it("отданный документ рисуется из `served.document`, а не из хранимого; без `served` или `document` — понятная ошибка", () => {
    const base = digestOf(served(document), "served");
    expect(base.source).toBe("served");
    expect(base.parts["op001.station"]).toBeTruthy();
    // слой чтения добавил то, чего в хранимом нет (маршрут, части): отпечаток отданного это видит, хранимого — нет
    const overlaid = structuredClone(document) as Row;
    (overlaid.operations as Row[])[0].connector = "разделка (В)";
    const result = compareDigests([base], [digestOf(served(overlaid), "served")]);
    expect(result.different).toHaveLength(1);
    expect(result.different[0].parts).toEqual(expect.arrayContaining(["op001.title", "op001.lines"]));
    expect(() => digestOf(record, "served")).toThrow(/нет «served»/);
    expect(() => digestOf(served(document), "stored")).toThrow(/нет «document»/);
  });

  it("нестабильная часть на любой стороне — это НЕ «diff 0»; разные источники — тоже", () => {
    const stable = digestOf(record, "stored");
    const wobbling: Digest = { ...stable, parts: Object.fromEntries(Object.entries(stable.parts).filter(([name]) => name !== "op001.figure")), unstable: ["op001.figure"] };
    for (const [left, right] of [[stable, wobbling], [wobbling, stable]]) {
      const result = compareDigests([left], [right]);
      expect(result.different).toEqual([]);
      expect(result.unstable).toHaveLength(1);
      expect(result.unstable[0]).toContain("op001.figure");
      expect(summary(result)).toContain("НЕ ПРОЙДЕНО: нестабильных частей 1");
    }
    expect(compareDigests([stable], [{ ...stable, source: "served" }]).sources).toEqual(["stored", "served"]);
    expect(summary(compareDigests([stable], [{ ...stable, source: "served" }]))).toContain("разные источники");
    expect(compareDigests([stable], [stable]).unstable).toEqual([]);
  });

  it("файл отпечатков не перезаписывается", () => {
    const folder = mkdtempSync(join(tmpdir(), "etk-render-"));
    try {
      const target = join(folder, "render.jsonl");
      expect(writeNew(target, "первый\n")).toBe(true);
      expect(writeNew(target, "второй\n")).toBe(false);
      expect(readFileSync(target, "utf-8")).toBe("первый\n");
    } finally { rmSync(folder, { recursive: true, force: true }); }
  });
});
