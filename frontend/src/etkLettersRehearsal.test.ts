/* Репетиция «буквы концов ЭТК — один источник» (план T6, 22.12.2026): ни одна выданная карта не должна выглядеть иначе.
 *
 * Тест не меняет ничего и ничего не проверяет «по смыслу»: он берёт выданные документы выгрузки (`etk_letters_probe
 * --dump-docs`, строки JSON {id, project, item, document}), отрисовывает каждый в строки теми же чистыми функциями, что
 * лист ЭТК, и пишет по документу отпечаток (sha256 каждой части) в `ETK_RENDER_OUT`. Репетиция гоняет его ДВАЖДЫ — на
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
 * отрисовками одного процесса, помечена `unstable` и в сравнении не участвует (но видна в отчёте).
 *
 * Использование (выгрузка лежит вне репозитория, на сервере репетиции):
 *   cd frontend
 *   ETK_DOCS_DUMP=/work/docs.jsonl ETK_RENDER_OUT=/work/render-main.jsonl      npx vitest run src/etkLettersRehearsal.test.ts   # на main
 *   ETK_DOCS_DUMP=/work/docs.jsonl ETK_RENDER_OUT=/work/render-candidate.jsonl npx vitest run src/etkLettersRehearsal.test.ts   # на кандидате
 *   ETK_RENDER_COMPARE=/work/render-main.jsonl,/work/render-candidate.jsonl     npx vitest run src/etkLettersRehearsal.test.ts   # сравнение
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
const PRINT_DAY = "2026-12-22T09:00:00+01:00";

export type Digest = { id: string; project: string; item: string; ops: number; parts: Record<string, string>; unstable: string[] };

const obj = (value: unknown): Row => (value && typeof value === "object" && !Array.isArray(value) ? value as Row : {});
const rows = (value: unknown): Row[] => (Array.isArray(value) ? value.filter((item) => item && typeof item === "object") as Row[] : []);
const sha = (value: unknown) => createHash("sha256").update(typeof value === "string" ? value : JSON.stringify(value) ?? "undefined").digest("hex").slice(0, 16);

/** Часть отрисовки: значение или текст ошибки (две ошибки одинаковы — часть не изменилась). */
function attempt(make: () => unknown): string {
  try { return JSON.stringify(make()) ?? "undefined"; } catch (error) { return `ERROR ${error instanceof Error ? error.message : String(error)}`; }
}

export function renderParts(record: { id: string; project: string; item: string; document: unknown }): { ops: number; parts: Record<string, () => unknown> } {
  const document = obj(record.document), config = obj(document.build_config), operations = rows(document.operations);
  const card = { id: record.id, version: 1, project: record.project, item_index: record.item, product_name: String(obj(document.kit).name ?? ""),
    revision: 1, status: "Выдана", document } as unknown as ProjectTechcard;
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
export function digestOf(record: { id: string; project: string; item: string; document: unknown }): Digest {
  const { ops, parts } = renderParts(record);
  const digest: Digest = { id: record.id, project: record.project, item: record.item, ops, parts: {}, unstable: [] };
  for (const [name, make] of Object.entries(parts)) {
    const first = attempt(make), second = attempt(make);
    if (first === second) digest.parts[name] = sha(first); else digest.unstable.push(name);
  }
  return digest;
}

export type Comparison = { total: number; same: number; different: Array<{ id: string; project: string; item: string; parts: string[] }>; missing: string[]; unstable: number };

/** Два файла отпечатков (строки JSON) → итог: сколько документов без изменений и какие части разошлись. */
export function compareDigests(first: Digest[], second: Digest[]): Comparison {
  const right = new Map(second.map((digest) => [digest.id, digest]));
  const result: Comparison = { total: first.length, same: 0, different: [], missing: [], unstable: 0 };
  for (const left of first) {
    const other = right.get(left.id);
    if (!other) { result.missing.push(`${left.project} / ${left.item}`); continue; }
    const names = new Set([...Object.keys(left.parts), ...Object.keys(other.parts)]);
    const skipped = new Set([...left.unstable, ...other.unstable]);
    result.unstable += skipped.size;
    const changed = [...names].filter((name) => !skipped.has(name) && left.parts[name] !== other.parts[name]);
    if (changed.length || left.ops !== other.ops) result.different.push({ id: left.id, project: left.project, item: left.item, parts: changed });
    else result.same += 1;
  }
  result.missing.push(...second.filter((digest) => !new Map(first.map((item) => [item.id, item])).has(digest.id)).map((digest) => `только во втором: ${digest.project} / ${digest.item}`));
  return result;
}

export function summary(comparison: Comparison): string {
  const diff = comparison.different.length + comparison.missing.length;
  return `${comparison.same}/${comparison.total} без изменений, diff ${diff}` + (comparison.unstable ? ` (частей вне сравнения как нестабильных: ${comparison.unstable})` : "");
}

const readLines = (path: string): Array<Record<string, unknown>> =>
  (readFileSync(path, "utf-8") as string).split("\n").filter((line: string) => line.trim()).map((line: string) => JSON.parse(line));

beforeAll(() => { vi.useFakeTimers({ toFake: ["Date"] }); vi.setSystemTime(new Date(PRINT_DAY)); });
afterAll(() => { vi.useRealTimers(); });

describe("репетиция букв концов: отпечатки выданных ЭТК", () => {
  it.skipIf(!DUMP)("отрисовывает каждый выданный документ выгрузки и пишет отпечатки", () => {
    expect(existsSync(DUMP), `нет файла выгрузки ${DUMP}`).toBe(true);
    const records = readLines(DUMP) as Array<{ id: string; project: string; item: string; document: unknown }>;
    expect(records.length).toBeGreaterThan(0);
    const digests = records.map((record) => digestOf(record));
    expect(digests.every((digest) => Object.keys(digest.parts).length > 0)).toBe(true);
    const unstable = digests.reduce((sum, digest) => sum + digest.unstable.length, 0);
    const errors = digests.reduce((sum, digest) => sum + Object.values(digest.parts).length, 0);
    console.log(`отпечатков: ${digests.length} документов, ${errors} частей, нестабильных частей: ${unstable}`);
    if (OUT) writeFileSync(OUT, digests.map((digest) => JSON.stringify(digest)).join("\n") + "\n", "utf-8");
  }, 600_000);

  it.skipIf(!COMPARE)("сравнивает два файла отпечатков: N/N без изменений, diff 0", () => {
    const [firstPath, secondPath] = COMPARE.split(",").map((path: string) => path.trim());
    const comparison = compareDigests(readLines(firstPath) as unknown as Digest[], readLines(secondPath) as unknown as Digest[]);
    const report = [summary(comparison),
      ...comparison.different.slice(0, 20).map((item) => `РАЗЛИЧИЕ ${item.project} / ${item.item}: ${item.parts.slice(0, 12).join(", ") || "число операций"}`),
      ...comparison.missing.slice(0, 20).map((item) => `НЕТ ПАРЫ ${item}`)];
    console.log(report.join("\n"));
    writeFileSync(`${secondPath}.compare.txt`, report.join("\n") + "\n", "utf-8");  // vitest прячет console.log без --disable-console-intercept
    expect(comparison.different, summary(comparison)).toEqual([]);
    expect(comparison.missing).toEqual([]);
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

  it("один и тот же документ даёт одни и те же отпечатки, изменённая буква — различие в шагах, в разметке карточки и в печати", () => {
    const before = digestOf(record), again = digestOf(record);
    expect(Object.keys(before.parts).length).toBeGreaterThan(10);
    expect(before.unstable).toEqual([]);
    expect(compareDigests([before], [again])).toMatchObject({ total: 1, same: 1, different: [], missing: [] });
    const changed = structuredClone(record);
    (changed.document.operations[0].card.steps[0] as { text: string }).text = "Ввести длину зачистки стороны А и стороны Б.";
    const after = compareDigests([before], [digestOf(changed)]);
    expect(after.different).toHaveLength(1);
    expect(after.different[0].parts).toEqual(expect.arrayContaining(["op001.steps", "op001.station", "doc.print-pages"]));
    expect(summary(after)).toBe("0/1 без изменений, diff 1");
    expect(summary(compareDigests([before], [again]))).toBe("1/1 без изменений, diff 0");
  });

  it("документ без пары и лишний документ — это diff", () => {
    const one = digestOf(record), other = digestOf({ ...record, id: "x2", item: "КБ2" });
    const result = compareDigests([one], [other]);
    expect(result.missing).toHaveLength(2);
    expect(summary(result)).toBe("0/1 без изменений, diff 2");
  });

  it("документ без операций и без build_config не ломает отрисовку (старая форма)", () => {
    const digest = digestOf({ id: "x3", project: "p", item: "i", document: {} });
    expect(digest.ops).toBe(0);
    expect(Object.keys(digest.parts)).toEqual(expect.arrayContaining(["doc.station-print", "doc.print-pages"]));
  });

  it("сравнение двух файлов читает строки JSON", () => {
    const folder = mkdtempSync(join(tmpdir(), "etk-render-"));
    try {
      const a = digestOf(record);
      writeFileSync(join(folder, "a.jsonl"), JSON.stringify(a) + "\n", "utf-8");
      expect(readLines(join(folder, "a.jsonl"))).toHaveLength(1);
      expect(summary(compareDigests(readLines(join(folder, "a.jsonl")) as unknown as Digest[], [a]))).toBe("1/1 без изменений, diff 0");
    } finally { rmSync(folder, { recursive: true, force: true }); }
  });
});
