// @ts-ignore — типы node в проекте не подключены, снимок артикулов читается напрямую из backend/tests
import { readFileSync } from "node:fs";
import { expect, it, vi } from "vitest";
import {
  applyHints, applyLearning, articleLooksLikeName, deactivateLearning, lineProblem, listedType, withTrailingBlank, applyReceiptPaste, applyScan, buildAccept, canAccept, editCell, emptyHeader, emptyLine, colorRefusal, confirmColor, doubtColor, nameIsHis, fillEmpty, fillFromLot,
  headerChanged, headerFields, headerFromReceipt, isBlankLine, lineFromLot, lineSummary, lineTitle, mergeHeader, normalizeMaker, receiptLine,
  splitArticleCell, splitArticleMaker, refreshDoubts, markAsRead, rereadRule, takeOffer, type ReceiptLine, copyPlaceDown, deliveryProblem, duplicateOf, joinHeader, placeCode, labelCount, ruleWords, placeProblem, refusalCells, rowState, withGrn, oldProblem,
} from "./warehouseReceiptLogic";
import type { WarehouseReceipt, WarehouseReceiptScan, WarehouseReceiptRule } from "./api";

declare const process: { cwd(): string };
const filled = (patch: Partial<ReceiptLine>): ReceiptLine => ({ ...emptyLine(), ...patch });

const learned: WarehouseReceiptRule = { rule_id: "r", rule_version: 1, supplier_key: "inn:7707083893", active: true,
  article: "CORRECT", manufacturer: "Maker", stock_unit: "шт", pack_size: "100", quantity_basis: "packs",
  convert_quantity: true, quantity: "200", warning: "" };
const sourceScan: WarehouseReceiptScan = {
  scan_file: "/api/stock/receipts/files/00000000-0000-0000-0000-000000000001", note: "",
  recognised: { supplier: "Поставщик", inn: "7707083893", upd_number: "1", upd_date: "", invoice_number: "", invoice_date: "" },
  lines: [{ article: "RAW", name: "Контакт", quantity: "200", unit: "шт", file_id: "00000000-0000-0000-0000-000000000001",
    source_line_key: "line:1", supplier_code: "S-1", invoice_quantity: "2", invoice_unit: "упак",
    original: { article: "RAW", name: "Контакт", quantity: "200", unit: "шт", invoice_quantity: "2", invoice_unit: "упак" },
    learning: learned }],
};
const packScan: WarehouseReceiptScan = { ...sourceScan, lines: [{ ...sourceScan.lines[0], quantity: "2", unit: "упак",
  original: { ...sourceScan.lines[0].original!, quantity: "2", unit: "упак" } }] };

it("keeps source evidence and retry UUID, applies a reviewed conversion only once, never opts into learning", () => {
  const result = applyScan(emptyHeader(), [emptyLine()], sourceScan);
  const line = result.lines[0];
  expect(result.header.supplier_inn).toBe("7707083893");
  expect(line).toMatchObject({ article: "CORRECT", quantity: "200", ruleApplied: true, learning: { action: "none" } });
  expect(line.original?.invoice_quantity).toBe("2");
  const twice = applyLearning(line, learned);
  expect(twice.quantity).toBe("200");
  expect(twice.acceptance_id).toBe(line.acceptance_id);
  const request = buildAccept(twice, result.header, "1A1", 1, false);
  expect(request).toMatchObject({ acceptance_id: line.acceptance_id, learning: { file_id: sourceScan.lines[0].file_id, source_line_key: "line:1", action: "none" } });
  expect(headerFields(result.header, sourceScan.scan_file).supplier_inn).toBe("7707083893");
  expect(applyHints(line, { info: { manufacturer: "catalog", source: "catalog", series: "", name: "", item_type: "" }, places: [] }).manufacturer).toBe("Maker");
});

it("clears a deactivated suggestion while preserving operator edits and original partial quantities", () => {
  const line = applyScan(emptyHeader(), [emptyLine()], sourceScan).lines[0];
  const changed = editCell(line, "quantity", "50");
  const stale = applyLearning(changed, { ...learned, active: false, rule_version: 2 });
  expect(stale).toMatchObject({ article: "RAW", quantity: "50", ruleApplied: false });
  const deactivated = deactivateLearning(line);
  expect(deactivated).toMatchObject({ article: "RAW", learning: { action: "deactivate" } });
  expect(applyLearning(changed, null)).toMatchObject({ article: "RAW", quantity: "50", ruleApplied: false });
});

it.each([
  ["quantity", "50", { quantity: "50", unit: "шт" }],
  ["unit", "м", { quantity: "200", unit: "м" }],
] as const)("preserves the whole edited pair when %s changes and the rule is removed", (key, value, pair) => {
  const line = applyScan(emptyHeader(), [], packScan).lines[0];
  const changed = editCell(line, key, value);
  for (const cleared of [deactivateLearning(changed), applyLearning(changed, null),
    applyLearning(changed, { ...learned, active: false, rule_version: 2 })]) {
    expect(cleared).toMatchObject({ ...pair, article: "RAW", manufacturer: "", ruleApplied: false });
    expect(buildAccept(cleared, emptyHeader(), "1A1", 0, false)).toMatchObject(pair);
  }
});

it("restores an untouched quantity and unit together while retaining independent text edits", () => {
  const line = applyScan(emptyHeader(), [], packScan).lines[0];
  const changed = editCell(editCell(line, "article", "MANUAL"), "manufacturer", "Ручной");
  for (const cleared of [deactivateLearning(changed), applyLearning(changed, null),
    applyLearning(changed, { ...learned, active: false, rule_version: 2 })]) {
    expect(cleared).toMatchObject({ quantity: "2", unit: "упак", article: "MANUAL", manufacturer: "Ручной", ruleApplied: false });
  }
});

it.each([
  ["quantity", "50", { quantity: "50", unit: "шт" }],
  ["unit", "м", { quantity: "200", unit: "м" }],
] as const)("keeps the storekeeper's pair through active rule replacement after editing %s", (key, value, pair) => {
  const line = editCell(applyScan(emptyHeader(), [], packScan).lines[0], key, value);
  const replaced = applyLearning(line, { ...learned, rule_version: 2, article: "NEW", stock_unit: "компл", quantity: "20" });
  expect(replaced).toMatchObject({ ...pair, article: "NEW", ruleApplied: true });
  expect(deactivateLearning(replaced)).toMatchObject({ ...pair, article: "RAW", ruleApplied: false });
});

it("replaces an untouched rule's whole pair and restores the original pair on deactivation", () => {
  const line = applyScan(emptyHeader(), [], packScan).lines[0];
  const replaced = applyLearning(line, { ...learned, rule_version: 2, stock_unit: "компл", quantity: "20" });
  expect(replaced).toMatchObject({ quantity: "20", unit: "компл", ruleApplied: true });
  expect(deactivateLearning(replaced)).toMatchObject({ quantity: "2", unit: "упак", ruleApplied: false });
});

it("does not apply another supplier's cached rule or change a raw receiving proposal", () => {
  const before = JSON.stringify(sourceScan);
  const result = applyScan({ ...emptyHeader(), supplier: "Другой", supplier_inn: "7736050003" }, [], sourceScan);
  expect(result.lines[0].article).toBe("RAW");
  expect(result.lines[0].ruleApplied).toBeFalsy();
  expect(JSON.stringify(sourceScan)).toBe(before);
});

it("keeps ambiguous packs unchanged when the supplier rule requests manual review", () => {
  const scan = { ...sourceScan, lines: [{ ...sourceScan.lines[0], quantity: "2", unit: "упак",
    learning: { ...learned, quantity: null, warning: "Единица УПД отличается от складской — укажите пересчёт количества" } }] };
  const line = applyScan(emptyHeader(), [], scan).lines[0];
  expect(line).toMatchObject({ article: "RAW", quantity: "2", unit: "упак", ruleApplied: false });
  expect(line.rule?.warning).toBeTruthy();
});

it("keeps scan acceptance available on warehouse browsers without crypto.randomUUID", () => {
  vi.stubGlobal("crypto", { getRandomValues: crypto.getRandomValues.bind(crypto) });
  try {
    const first = applyScan(emptyHeader(), [], sourceScan).lines[0];
    const second = applyScan(emptyHeader(), [], sourceScan).lines[0];
    expect(first.acceptance_id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    expect(second.acceptance_id).not.toBe(first.acceptance_id);
    expect(buildAccept(first, emptyHeader(), "1F4", 1, false).acceptance_id).toBe(first.acceptance_id);
  } finally {
    vi.unstubAllGlobals();
  }
});

const LEGACY = [
  "Контрагент\t№ УПД\tДата УПД\tНомер счета\tДата счета\tарт ПОСТАВЩИКА\tСЕРИЯ\tприход\tЕд. изм",
  "ООО Рога\tУПД-5\t01.10.2026\tС-7\t02.10.2026\tA-1\t13\t1 500,5\tшт",
  "\t\t\t\t\tA-2\t\t3\tм",
].join("\n");

it("reads a legacy block with a header row: lines and the header fields", () => {
  const result = applyReceiptPaste([emptyLine(), emptyLine()], 0, "article", LEGACY);
  if ("error" in result) throw new Error(result.error);
  expect(result.lines).toHaveLength(2);
  expect(result.lines[0]).toMatchObject({ article: "A-1", series: "13", quantity: "1500.5", unit: "шт" });
  expect(result.lines[1]).toMatchObject({ article: "A-2", quantity: "3", unit: "м" });
  expect(result.header).toEqual({ supplier: "ООО Рога", upd_number: "УПД-5", upd_date: "2026-10-01", invoice_number: "С-7", invoice_date: "2026-10-02" });
});

it("header columns of a block fill only EMPTY header fields", () => {
  const merged = mergeHeader({ ...emptyHeader(), supplier: "Свой" }, { supplier: "ООО Рога", upd_number: "5" });
  expect(merged.supplier).toBe("Свой");
  expect(merged.upd_number).toBe("5");
});

it("a plain block fills from the focused cell and never overwrites an accepted row", () => {
  const accepted = filled({ article: "OLD", quantity: "1", accepted: { lotId: "l", grn: "G", place: "1A1", labels: 0, labelError: "" } });
  const result = applyReceiptPaste([accepted, emptyLine()], 0, "article", "X\t2\nY\t3");
  if ("error" in result) throw new Error(result.error);
  expect(result.lines[0]).toBe(accepted);
  expect(result.lines[1]).toMatchObject({ article: "Y", quantity: "3" });
});

it("lookup fills only empty cells and marks them as automatic until edited", () => {
  const line = filled({ article: "N-C58P", name: "Моё имя" });
  const next = applyHints(line, {
    info: { name: "N-male", series: "N", item_type: "Коакс", source: "разбор кода", manufacturer: "Amphenol" },
    places: ["1F4"], expected: { order_number: "12", supplier: "ООО" },
  });
  expect(next.name).toBe("Моё имя");
  expect(next).toMatchObject({ series: "N", item_type: "Коакс", manufacturer: "Amphenol", source: "разбор кода", places: ["1F4"], expected: "заказ № 12" });
  expect([...next.auto].sort()).toEqual(["item_type", "manufacturer", "series"]);
  const edited = editCell(next, "series", "M");
  expect(edited.auto).not.toContain("series");
  expect(fillEmpty(edited, { series: "again" }, "x")).toMatchObject({ series: "M" });
});

it("a row can be accepted with an article and a quantity above zero", () => {
  expect(canAccept(filled({ article: "A", quantity: "2,5" }))).toBe(true);
  expect(canAccept(filled({ article: "A", quantity: "0" }))).toBe(false);
  expect(canAccept(filled({ quantity: "2" }))).toBe(false);
});

it("builds the accept body: purpose falls back, an empty unit stays empty (#1297), labels and confirmation travel along", () => {
  const body = buildAccept(filled({ article: " A ", quantity: "1 500,5", expiry_date: "" }), emptyHeader(), " 1F4 ", 3, true);
  expect(body).toEqual({
    acceptance_id: undefined, grn_category: undefined, grn_context: {}, expiry_required: false,
    article: "A", quantity: "1500.5", unit: "", item_type: "", manufacturer: "", series: "", name: "", purpose: "Склад",
    expiry_date: null, datasheet: "", certificate: "", storage_location: "1F4", labels: 3, confirm_expected: true, confirm_color: false, upd_name: "",
    maker_article: "", supplier_article: "",
  });
});

it("a scanned УПД line keeps the maker's article and the supplier's code beside ours, also after the article is edited", () => {
  const result = applyScan(emptyHeader(), [emptyLine()], {
    scan_file: "s.pdf", note: "",
    recognised: { supplier: "", inn: "", upd_number: "", upd_date: "", invoice_number: "", invoice_date: "" },
    lines: [
      { article: "VLnhv-6.0-12(100)", name: "Наконечник штыревой втулочный, НШВ 6,0-12, 100 шт", quantity: "1", unit: "упак",
        supplier_code: "1396474", manufacturer: "Vell" },
      { article: "", name: "Провод МГТФ 0,12", quantity: "10", unit: "м" },
    ],
  });
  const [nshv, wire] = result.lines;
  expect([nshv.maker_article, nshv.supplier_article]).toEqual(["VLnhv-6.0-12(100)", "1396474"]);
  expect([wire.maker_article, wire.supplier_article]).toEqual(["", ""]);
  const ours = editCell(nshv, "article", "НШВ 6,0-12");
  expect(buildAccept(ours, emptyHeader(), "1F4", 1, false)).toMatchObject({
    article: "НШВ 6,0-12", maker_article: "VLnhv-6.0-12(100)", supplier_article: "1396474",
  });
});

it("tells whether the header changed since the saved supply", () => {
  const header = { ...emptyHeader(), supplier: "ООО", invoice_date: "2026-10-02" };
  const saved = { ...headerFields(header, ""), id: "r", version: 1, scan_file: "", created_at: "", created_by: "", lots_count: 0 } as unknown as WarehouseReceipt;
  expect(headerChanged(saved, header, "")).toBe(false);
  expect(headerChanged(saved, { ...header, upd_number: "9" }, "")).toBe(true);
});

it("a scan fills empty header fields and appends its lines", () => {
  const result = applyScan({ ...emptyHeader(), supplier: "Свой" }, [emptyLine()], {
    scan_file: "s.pdf", note: "",
    recognised: { supplier: "ООО Другой", inn: "", upd_number: "17", upd_date: "03.10.2026", invoice_number: "", invoice_date: "" },
    lines: [{ article: "Z-1", name: "Зет", quantity: "4", unit: "шт" }],
  });
  expect(result.header).toMatchObject({ supplier: "Свой", upd_number: "17", upd_date: "2026-10-03" });
  expect(result.lines[0]).toMatchObject({ article: "Z-1", name: "Зет", quantity: "4" });
  expect(result.added).toBe(1);
  expect(lineTitle(result.lines[0])).toBeUndefined(); // a registry line has no pack, no source
});

it("a scanned line read off the paper keeps its rolls × length as the row's title", () => {
  const filledRow = filled({ article: "A-1", quantity: "1" });
  const result = applyScan(emptyHeader(), [filledRow, emptyLine()], {
    scan_file: "s.pdf", note: "",
    recognised: { supplier: "", inn: "", upd_number: "", upd_date: "", invoice_number: "", invoice_date: "" },
    lines: [
      { article: "МТ-2К 6,4/3,2 белая", name: "Маркировочная трубка", quantity: "300", unit: "м", packs: "3", pack: "100 м",
        pack_kind: "рул.", supplier_code: "00-00042353", source: "скан УПД" },
      { article: "TP-I120EW", name: "Лента", quantity: "32", unit: "м", packs: "2", pack: "16 м", pack_kind: null,
        supplier_code: "", source: "скан УПД, артикул из номенклатуры закупок" },
      { article: "XHP-4", name: "Корпус", quantity: "25", unit: "шт", packs: "", pack: "", source: null },
      { article: "K-1", name: "Кабель", quantity: "305", unit: "м", pack: "305 м", pack_kind: "бух." },
    ],
  });
  expect(result.added).toBe(4);
  expect(result.lines[0]).toBe(filledRow);
  expect(result.lines[1]).toMatchObject({ article: "МТ-2К 6,4/3,2 белая", quantity: "300", unit: "м",
    scan: "3 рул. × 100 м · скан УПД · код поставщика 00-00042353" });
  expect(lineTitle(result.lines[2])).toBe("2 уп. × 16 м · скан УПД, артикул из номенклатуры закупок");
  expect(result.lines[3].scan).toBe("");
  expect(lineTitle(result.lines[3])).toBeUndefined();
  expect(result.lines[4].scan).toBe("бух. 305 м");
  expect(lineTitle({ ...result.lines[1], auto: ["name"], source: "партия OLD.1" }))
    .toBe("3 рул. × 100 м · скан УПД · код поставщика 00-00042353 · Подставлено: партия OLD.1");
});

it("splits the maker off like the server does, on every real article of the warehouse", () => {
  const snapshot = JSON.parse(readFileSync(`${process.cwd()}/../backend/tests/warehouse/fixtures/prod-maker-articles-1023.json`, "utf8") as string) as
    Record<string, [string, string, number | null, string]>;
  expect(Object.keys(snapshot)).toHaveLength(209);
  for (const [text, [article, maker, packQty, note]] of Object.entries(snapshot)) {
    expect(splitArticleMaker(text), text).toEqual({ article, maker, packQty, note });
  }
  expect(splitArticleMaker("0430250400 @ TE Connectivity")).toEqual({ article: "0430250400", maker: "TE CONNECTIVITY", packQty: null, note: "" });
  expect(splitArticleMaker("SHF-001T-0.8BS упаковка 5 000 шт.")).toEqual({ article: "SHF-001T-0.8BS", maker: "", packQty: 5000, note: "" });
  for (const kept of ["info@mail.ru", "XHP-4@J", "ABC@123", "@JST", "A@B@JST", "XHP-4@.JST", "51021-0300"]) {
    expect(splitArticleMaker(kept).article, kept).toBe(kept);
  }
  expect(normalizeMaker("RUICHI,")).toBe("RUICHI");
  expect(normalizeMaker("china")).toBe("Китай");
});

it("Артикул «XHP-4@JST» becomes «XHP-4» and fills an empty Производитель only", () => {
  expect(splitArticleCell(filled({ article: "XHP-4@JST" }))).toMatchObject({ article: "XHP-4", manufacturer: "JST" });
  expect(splitArticleCell(filled({ article: "0039012085@Molex", manufacturer: "Molex Inc." })))
    .toMatchObject({ article: "0039012085", manufacturer: "Molex Inc." });
  const plain = filled({ article: "GHR-04V-S" });
  expect(splitArticleCell(plain)).toBe(plain);
  const packed = filled({ article: "SXH-001T-P0.6##6000@JST" }); // the pack has no cell: the server keeps it in «Описание»
  expect(splitArticleCell(packed)).toBe(packed);
  const accepted = filled({ article: "XHP-4@JST", accepted: { lotId: "l", grn: "OLD.26.1", place: "1F4", labels: 0, labelError: "" } });
  expect(splitArticleCell(accepted)).toBe(accepted);
});

it("the cell splits by the server's rule, on the same table of cases", () => {
  const cells = JSON.parse(readFileSync(`${process.cwd()}/../backend/tests/warehouse/fixtures/article-maker-cell.json`, "utf8") as string) as
    { split: Array<[string, string, string]>; whole: string[]; on_accept: Array<[string, string, string]> };
  for (const [cell, article, manufacturer] of cells.split) {
    expect(splitArticleCell(filled({ article: cell })), cell).toMatchObject({ article, manufacturer });
  }
  for (const cell of [...cells.whole, ...cells.on_accept.map(([typed]) => typed)]) {
    const line = filled({ article: cell });
    expect(splitArticleCell(line), cell).toBe(line);
  }
});

it("a maker the server read after «@» is not replaced by the reference DB; an old answer behaves as before", () => {
  const scan = (line: Record<string, unknown>) => applyScan(emptyHeader(), [emptyLine()], {
    scan_file: "s.pdf", note: "",
    recognised: { supplier: "", inn: "", upd_number: "", upd_date: "", invoice_number: "", invoice_date: "" },
    lines: [{ article: "XHP-4", name: "Колодка", quantity: "4", unit: "шт", manufacturer: "CONNFLY", ...line }],
  }).lines[0];
  const printed = scan({ maker_printed: true });
  expect(printed.model).not.toContain("manufacturer");
  expect(fillEmpty(printed, { manufacturer: "JST" }, "склад").manufacturer).toBe("CONNFLY");
  const guessed = scan({});
  expect(guessed.model).toContain("manufacturer");
  expect(fillEmpty(guessed, { manufacturer: "JST" }, "склад").manufacturer).toBe("JST");
  // an answer made before the server split: the screen still does, and the maker it takes is not replaceable
  expect(scan({ article: "XHP-4@CONNFLY", manufacturer: "" })).toMatchObject({ article: "XHP-4", manufacturer: "CONNFLY", model: ["name"] });
});

it("pasted and scanned articles are split", () => {
  const cells = applyReceiptPaste([emptyLine()], 0, "article", "XHP-4@JST\t5\nPHR-2@JST\t3");
  if ("error" in cells) throw new Error(cells.error);
  expect(cells.lines.slice(0, 2).map((line) => [line.article, line.manufacturer, line.quantity])).toEqual([["XHP-4", "JST", "5"], ["PHR-2", "JST", "3"]]);
  const headed = applyReceiptPaste([emptyLine()], 0, "article", "Артикул\tПроизводитель\tКол-во\nXHP-4@JST\tJ.S.T.\t2");
  if ("error" in headed) throw new Error(headed.error);
  expect(headed.lines[0]).toMatchObject({ article: "XHP-4", manufacturer: "J.S.T.", quantity: "2" });
  const scanned = applyScan(emptyHeader(), [emptyLine()], {
    scan_file: "s.pdf", note: "",
    recognised: { supplier: "", inn: "", upd_number: "", upd_date: "", invoice_number: "", invoice_date: "" },
    lines: [{ article: "0500588001 @MOLEX", name: "Контакт", quantity: "4", unit: "шт" }],
  });
  expect(scanned.lines[0]).toMatchObject({ article: "0500588001", manufacturer: "MOLEX" });
});

it("formats the lot card line", () => {
  expect(receiptLine(null)).toBe("");
  expect(receiptLine({ id: "r", supplier: "ООО", invoice_number: "", invoice_date: null, upd_number: "5", upd_date: "2026-10-01" }))
    .toBe("Приход: ООО · УПД 5 от 01.10.2026");
});

it("keeps exactly one empty row at the bottom", () => {
  expect(withTrailingBlank([filled({ article: "A" })])).toHaveLength(2);
  expect(withTrailingBlank([filled({ article: "A" }), emptyLine(), emptyLine(), emptyLine()])).toHaveLength(2);
  const ready = [filled({ article: "A" }), emptyLine()];
  expect(withTrailingBlank(ready)).toBe(ready);
  expect(withTrailingBlank([])).toHaveLength(1);
});

it("server nulls and numbers never reach .trim() (owner 23.10: «trim» error in «Поставка»)", () => {
  const scan = {
    scan_file: "/api/stock/receipts/files/1",
    recognised: { supplier: null, inn: null, upd_number: "1788", upd_date: "2026-10-20", invoice_number: null, invoice_date: null },
    lines: [{ article: null, name: "Трубка МТ-2К", quantity: 3, unit: null }],
    note: "",
  } as unknown as Parameters<typeof applyScan>[2];
  const { header, lines } = applyScan(emptyHeader(), [emptyLine()], scan);
  expect(header.upd_number).toBe("1788");
  expect(lines[0]).toMatchObject({ article: "", name: "Трубка МТ-2К", quantity: "3", unit: "" });
  expect(lineSummary(lines[0])).toContain("Трубка МТ-2К");

  const lot = { id: "l1", grn: "FRX.26.1", article: "XHP-4", inbound: 1000, unit: "шт", item_type: null, manufacturer: null, series: null,
    name: "XH 4pin", purpose: null, expiry_date: null, datasheet: null, certificate: null, storage_location: "1F4" };
  const line = lineFromLot(lot as never);
  expect(line).toMatchObject({ quantity: "1000", item_type: "", purpose: "", manufacturer: "" });
  expect(isBlankLine(line)).toBe(false);
  const fromReceipt = headerFromReceipt({ warehouse: "ЦАР", supplier: null, invoice_number: null, upd_number: null, purpose: null,
    invoice_date: null, upd_date: null } as unknown as WarehouseReceipt);
  expect(headerFields(fromReceipt, "")).toMatchObject({ supplier: "", purpose: "Склад" });
});

it("a line needs «Тип» from the list, «Наименование», «Ед.», «Место», a quantity and 1..50 labels", () => {
  const choices = ["Соединитель", "Кабель"];
  const problemText = (...args: Parameters<typeof lineProblem>) => lineProblem(...args)?.text ?? "";
  const ok = filled({ article: "A", quantity: "1", unit: "м", item_type: "соединитель ", name: "Разъём", place: "2B5" });
  expect(problemText(ok, choices)).toBe("");
  expect(problemText({ ...ok, article: " " }, choices)).toBe("Укажите артикул");
  expect(problemText({ ...ok, item_type: "", name: "" }, choices)).toBe("Укажите тип и наименование");
  expect(problemText({ ...ok, name: "" }, choices)).toBe("Укажите наименование");
  expect(problemText({ ...ok, unit: " " }, choices)).toBe("Укажите единицу");  // no silent «шт» (walk 09.12)
  expect(problemText({ ...ok, name: "", unit: "", place: "" }, choices)).toBe("Укажите наименование, единицу и место");
  expect(lineProblem({ ...ok, unit: "", place: "" }, choices)?.cells).toEqual(["unit", "place"]);
  expect(problemText({ ...ok, item_type: "Разьемчик" }, choices)).toBe("Тип «Разьемчик» не из списка: выберите тип из списка");
  expect(problemText({ ...ok, item_type: "Разьемчик" }, [])).toBe("");  // no list loaded: the server checks
  expect(lineProblem({ ...ok, name: "" }, choices)?.cells).toEqual(["name"]);
  expect(lineProblem({ ...ok, quantity: "0" }, choices)?.cells).toEqual(["quantity"]);
  expect(problemText({ ...ok, quantity: "12 5" }, choices)).toBe("Кол-во — число больше нуля");
  expect(problemText({ ...ok, quantity: "2,5", unit: "Шт." }, choices)).toBe("2,5 шт — штуки только целые: проверьте кол-во или единицу");
  expect(problemText({ ...ok, quantity: "2,5", unit: "м" }, choices)).toBe("");
  expect(lineProblem({ ...ok, labels: "51" }, choices)?.cells).toEqual(["labels"]);
  expect(problemText({ ...ok, labels: "1,5" }, choices)).toBe("Этикеток — от 1 до 50");
  expect(listedType("  кабель ", choices)).toBe("Кабель");
  expect(listedType("", choices)).toBeNull();
});

it("a bought material (PPM) needs the delivery's № УПД or «—» and, with a number, the scan", () => {
  const header = { ...emptyHeader(), upd_number: "123" };
  expect(deliveryProblem(header, "/scan")).toBeNull();
  expect(deliveryProblem(header, "")).toEqual({ text: "Приложите скан или файл УПД поставки", field: "scan" });
  expect(deliveryProblem({ ...header, upd_number: " " }, "/scan")).toEqual({ text: "Укажите № УПД поставки или «—», если УПД нет", field: "upd_number" });
  expect(deliveryProblem({ ...header, upd_number: "—" }, "")).toBeNull();
});

it("a row's state: the delivery's category unless its own, the УПД wait, a server refusal, done and blank", () => {
  const ppm = { grn_category: "PPM" as const, grn_context: {}, expiry_required: false };
  const ok = filled({ article: "A", quantity: "1", unit: "м", item_type: "Кабель", name: "Провод", place: "2B5" });
  const header = { ...emptyHeader(), upd_number: "123" };
  expect(withGrn(ok, ppm).grn_category).toBe("PPM");
  expect(withGrn({ ...ok, grn_category: "GOS" }, ppm).grn_category).toBe("GOS");
  expect(rowState(ok, [], header, "/scan", ppm)).toEqual({ kind: "ready" });
  expect(rowState(ok, [], header, "", ppm)).toMatchObject({ kind: "problem", header: true, problem: { text: "Приложите скан или файл УПД поставки" } });
  expect(rowState({ ...ok, grn_category: "GOS" }, [], header, "", ppm)).toMatchObject({ kind: "problem", problem: { text: "Заполните обязательные поля категории ГРН" } });
  expect(rowState({ ...ok, grn_category: "GOS", grn_context: { purpose: "Цех" } }, [], header, "", ppm)).toEqual({ kind: "ready" });
  expect(rowState({ ...ok, error: "Места 9Z9 нет" }, [], header, "/scan", ppm)).toMatchObject({ kind: "problem", server: true, problem: { text: "Места 9Z9 нет", cells: [] } });
  expect(rowState(emptyLine(), [], header, "", ppm)).toEqual({ kind: "blank" });
  expect(rowState({ ...ok, accepted: { lotId: "l", grn: "G", place: "2B5", labels: 1, labelError: "" } }, [], header, "", ppm)).toEqual({ kind: "done" });
});

it("OLD — старый остаток без документов: no УПД wait; a delivery with a УПД or an invoice is a purchase", () => {
  const old = { grn_category: "OLD" as const, grn_context: {}, expiry_required: false };
  const ok = filled({ article: "A", quantity: "1", unit: "шт", item_type: "Соединитель", name: "Разъём", place: "2B5" });
  expect(rowState(ok, [], emptyHeader(), "", old)).toEqual({ kind: "ready" });
  expect(rowState(ok, [], { ...emptyHeader(), upd_number: "—" }, "", old)).toEqual({ kind: "ready" });
  expect(oldProblem({ ...emptyHeader(), upd_number: "123" })).toMatch(/^У поставки есть УПД № 123: это покупка/);
  expect(oldProblem({ ...emptyHeader(), invoice_number: "СЧ-45" })).toMatch(/^У поставки есть счёт № СЧ-45/);
  expect(rowState(ok, [], { ...emptyHeader(), upd_number: "123" }, "/scan", old)).toMatchObject({ kind: "problem", header: true });
});

it("Enter in «Место» copies it to the following filled rows without a place, never to blank or accepted rows", () => {
  const row = (patch: Partial<ReceiptLine>) => filled({ article: "A", quantity: "1", ...patch });
  const lines = [row({ place: "2B5" }), row({}), row({ place: "1F6" }), row({ accepted: { lotId: "l", grn: "G", place: "", labels: 1, labelError: "" } }), row({}), emptyLine()];
  const next = copyPlaceDown(lines, 0);
  expect(next.map((line) => line.place)).toEqual(["2B5", "2B5", "1F6", "", "2B5", ""]);
  expect(copyPlaceDown(next, 0)).toBe(next);
  expect(copyPlaceDown([row({}), row({})], 0)).toHaveLength(2);
});

it("warns when the article cell holds a name, not a code", () => {
  expect(articleLooksLikeName(filled({ article: "Разъём SMA", name: "" }))).toBe(true);
  expect(articleLooksLikeName(filled({ article: "SMA-KY", name: "sma-ky" }))).toBe(true);
  expect(articleLooksLikeName(filled({ article: "SMA-KY", name: "Разъём SMA" }))).toBe(false);
  expect(articleLooksLikeName(filled({ article: "МГТФ 0,12", name: "Провод МГТФ" }))).toBe(false);
  expect(articleLooksLikeName(filled({ article: "", name: "" }))).toBe(false);
});

it("a place is checked as the server does: the form, the rack, the shelf of that rack, № up to 999", () => {
  const layout = { racks: 5, shelves: 6, perRack: { "2": 3 } };
  expect(placeCode(" 02b05 ")).toBe("2B5");
  expect(placeCode("2с1")).toBe("2C1"); // Cyrillic twin
  expect(placeCode("на полу")).toBeNull();
  expect(placeProblem("2B5", layout)).toBe("");
  expect(placeProblem("6A1", layout)).toBe("Места 6A1 нет в раскладке склада");
  expect(placeProblem("2D1", layout)).toBe("Места 2D1 нет в раскладке склада");
  expect(placeProblem("1A1000", layout)).toBe("Места 1A1000 нет в раскладке склада");
  expect(placeProblem("99Z9", null)).toBe(""); // no layout loaded: only the form
  expect(placeProblem("x", null)).toBe("Место — вида 1F4, 17C120 или 12C7B");
  expect(refusalCells("Места 99Z9 нет: проверь номер стеллажа и полку.")).toEqual(["place"]);
  expect(refusalCells("Укажите тип и место")).toEqual(["place"]);
  expect(refusalCells("«НВ4»: укажите единицу измерения (шт, м, упак…)")).toEqual(["unit"]);
  expect(refusalCells("Правило поставщика изменено")).toEqual([]);
});

it("an unknown unit is a cell error; a row whose answer was lost stays ready with its sent request", () => {
  const ok = filled({ article: "A", quantity: "1", unit: "Шт.", item_type: "Кабель", name: "Провод", place: "2B5" });
  expect(lineProblem(ok, [])).toBeNull();
  expect(lineProblem({ ...ok, unit: "штт" }, [])).toEqual({ text: "Незнакомая единица «штт»: выберите из списка", cells: ["unit"] });
  expect(buildAccept(ok, emptyHeader(), "2B5", 1, false).unit).toBe("шт");
  const ppm = { grn_category: "PPM" as const };
  const sent = buildAccept(ok, emptyHeader(), "2B5", 1, false);
  expect(rowState({ ...ok, unit: "", unknown: true, sent }, [], emptyHeader(), "", ppm)).toEqual({ kind: "ready", resend: true });
  expect(rowState({ ...ok, stuck: true, error: "занято" }, [], emptyHeader(), "", ppm)).toMatchObject({ kind: "problem", server: true });
});

it("labels to print are a whole number 1..50; a supplier rule reads in words", () => {
  expect(labelCount({ labels: " 8 " })).toBe(8);
  expect([labelCount({ labels: "0" }), labelCount({ labels: "51" }), labelCount({ labels: "1,5" })]).toEqual([null, null, null]);
  const rule = { rule_id: "r", rule_version: 1, supplier_key: "inn:1", active: true, article: "ТУТ 2:1", manufacturer: "", stock_unit: "м",
    pack_size: "5", quantity_basis: "packs" as const, quantity: null, warning: "" };
  expect(ruleWords(rule)).toBe("правило: ТУТ 2:1, 1 уп = 5 м");
  expect(ruleWords({ ...rule, pack_size: "" })).toBe("правило: ТУТ 2:1");
});

it("a typed row equal to an accepted one (article, quantity, unit — spelling aside) is its twin; another quantity or unit is not", () => {
  const accepted = filled({ article: "XHP-4", quantity: "50.000", unit: "шт", accepted: { lotId: "l", grn: "PPM.26.000050", place: "2B5", labels: 0, labelError: "" } });
  const typed = filled({ article: " xhp-4 ", quantity: "50", unit: "Шт." });
  expect(duplicateOf(typed, [accepted, typed])).toBe(accepted);
  expect(duplicateOf(filled({ article: "XHP-4", quantity: "40", unit: "шт" }), [accepted])).toBeUndefined();
  expect(duplicateOf(filled({ article: "XHP-4", quantity: "50", unit: "м" }), [accepted])).toBeUndefined();
  expect(duplicateOf(accepted, [accepted])).toBeUndefined();
  // two typed rows alike are no twins until one of them is on stock
  expect(duplicateOf(typed, [typed, filled({ article: "XHP-4", quantity: "50", unit: "шт" })])).toBeUndefined();
});

it("joining an open delivery keeps its header, names each differing field and fills only its empty ones", () => {
  const saved = { id: "r1", version: 2, warehouse: "ЦАР", supplier: "ООО «Ромашка»", supplier_inn: "", invoice_number: "15", invoice_date: "2026-12-01",
    upd_number: "7", upd_date: "2026-12-09", purpose: "", scan_file: "/api/stock/receipts/files/a", created_at: "2026-12-08T10:00:00", created_by: "М.", lots_count: 1,
    prd_number: "", prd_date: null } as WarehouseReceipt;
  const typed = { ...emptyHeader(), supplier: "ооо \"Ромашка\"", supplier_inn: "7707083893", invoice_number: "16", invoice_date: "2026-12-02",
    upd_number: "7", upd_date: "2026-12-09", purpose: "591К.3" };
  const joined = joinHeader(saved, typed, "/api/stock/receipts/files/b");
  expect(joined.header).toMatchObject({ supplier: "ООО «Ромашка»", supplier_inn: "7707083893", invoice_number: "15", invoice_date: "2026-12-01", purpose: "591К.3" });
  expect(joined.scan).toBe("/api/stock/receipts/files/a");
  expect(joined.differences).toEqual([
    "счёт №: в начатой поставке 15, вы ввели 16 — оставлено 15",
    "дата счёта: в начатой поставке 01.12.2026, вы ввели 02.12.2026 — оставлено 01.12.2026",
    "скан УПД: оставлен скан начатой поставки",
  ]);
});

it("the datasheet column is «Техническое описание»; a pasted «Datasheet» header still fills it", () => {
  for (const title of ["Техническое описание", "Datasheet"]) {
    const result = applyReceiptPaste([emptyLine()], 0, "article", `Артикул\tКол-во\t${title}\nA-1\t2\thttps://example.org/a.pdf`);
    if ("error" in result) throw new Error(result.error);
    expect(result.lines[0].datasheet).toBe("https://example.org/a.pdf");
  }
});

it("a supplier rule does not fill a doubtful quantity: what it makes of the УПД's number waits beside", () => {
  const rule = { rule_id: "r", rule_version: 1, supplier_key: "inn:7707083893", active: true, article: "A-1", manufacturer: "", stock_unit: "шт",
    pack_size: "100", quantity_basis: "packs", quantity: "200", warning: "" } as unknown as WarehouseReceiptRule;
  const original = { article: "RAW", name: "Контакт", quantity: "2", unit: "упак", invoice_quantity: "2", invoice_unit: "упак" };
  const scanned = { article: "RAW", name: "Контакт", quantity: "2", unit: "упак", file_id: "f", source_line_key: "line:1", original, check: "проверьте количество по документу" };
  const scan = (learning: WarehouseReceiptRule | null) => applyScan(emptyHeader(), [emptyLine()], {
    scan_file: "f", note: "", recognised: { supplier: "П", inn: "7707083893" }, lines: [{ ...scanned, learning }],
  } as unknown as WarehouseReceiptScan).lines[0];

  const withRule = scan(rule);
  expect([withRule.quantity, withRule.read_quantity]).toEqual(["", "200"]);
  const asked = applyLearning(scan(null), rule); // «Проверить правило» pressed on the row later
  expect([asked.quantity, asked.read_quantity]).toEqual(["", "200"]);
  const confirmed = applyLearning({ ...scan(null), quantity: "2" }, rule); // «Верно: 2»: the rule counts from it
  expect([confirmed.quantity, confirmed.unit, confirmed.read_quantity, confirmed.ruleOffer]).toEqual(["200", "шт", "200", undefined]);
  // he typed 3: the rule still counts from the 2 that was read — his number stays, the rule's is only offered
  const his = applyLearning({ ...scan(null), quantity: "3" }, rule);
  expect([his.quantity, his.unit, his.read_quantity, his.ruleOffer]).toEqual(["3", "упак", "2", { quantity: "200", unit: "шт" }]);
  expect(buildAccept(his, emptyHeader(), "", 1, false)).toMatchObject({ quantity: "3", read_quantity: "2" });
  const taken = takeOffer(his);
  expect([taken.quantity, taken.unit, taken.read_quantity, taken.ruleOffer]).toEqual(["200", "шт", "200", undefined]);
  const back = deactivateLearning(taken);
  expect([back.quantity, back.unit, back.read_quantity]).toEqual(["3", "упак", "2"]);
  expect(editCell(his, "quantity", "4").ruleOffer).toBeUndefined();
  expect(deactivateLearning(his)).toMatchObject({ quantity: "3", unit: "упак", ruleOffer: undefined });
});

it("an empty doubtful cell is no edit: a rule switched off gives back the number that was read", () => {
  const rule = { rule_id: "r", rule_version: 1, supplier_key: "inn:7707083893", active: true, article: "A-1", manufacturer: "", stock_unit: "м",
    pack_size: "100", quantity_basis: "packs", quantity: "300", warning: "" } as unknown as WarehouseReceiptRule;
  const original = { article: "RAW", name: "Провод", quantity: "3", unit: "рул", invoice_quantity: "3", invoice_unit: "рул" };
  const scanned = { article: "RAW", name: "Провод", quantity: "3", unit: "рул", file_id: "f", source_line_key: "line:1", original, check: "проверьте количество по документу" };
  const scan = (learning: WarehouseReceiptRule | null) => applyScan(emptyHeader(), [emptyLine()], {
    scan_file: "f", note: "", recognised: { supplier: "П", inn: "7707083893" }, lines: [{ ...scanned, learning }],
  } as unknown as WarehouseReceiptScan).lines[0];
  const shown = (line: ReceiptLine) => [line.quantity, line.unit, line.read_quantity];
  for (const withRule of [scan(rule), applyLearning(scan(null), rule)]) {
    expect(shown(withRule)).toEqual(["", "м", "300"]);
    expect(shown(deactivateLearning(withRule))).toEqual(["", "рул", "3"]);
    expect(shown(applyLearning(withRule, null))).toEqual(["", "рул", "3"]); // another supplier
    expect(shown(applyLearning(withRule, rule))).toEqual(["", "м", "300"]);
    expect(shown(deactivateLearning({ ...withRule, quantity: "250" }))).toEqual(["250", "м", "300"]); // typed: his
  }
});

it("«+ Страница» clears a mark the whole document clears — not one the registry's rows know nothing of, nor a typed number", () => {
  const row = (extra: Record<string, unknown>) => ({ article: "A", name: "Разъём", upd_name: "Разъём", quantity: "20", unit: "шт", ...extra });
  const [marked] = applyScan(emptyHeader(), [emptyLine()], {
    scan_file: "f", note: "", recognised: { supplier: "П" }, lines: [row({ source: "скан УПД", check: "проверьте количество по документу" })],
  } as unknown as WarehouseReceiptScan).lines;
  const after = (line: ReceiptLine, extra: Record<string, unknown>) => refreshDoubts([line], [row(extra)] as unknown as WarehouseReceiptScan["lines"])[0];
  expect(after(marked, { source: "скан УПД" })).toMatchObject({ quantity: "20", read_quantity: undefined });
  expect(after(marked, {})).toBe(marked); // served from the registry
  const typed = { ...marked, quantity: "7" };
  expect(after(typed, { source: "скан УПД" })).toBe(typed);
});

it("another reading: an empty table takes it, untouched rows are asked about, anything else keeps the table", () => {
  const scan = { ...sourceScan, lines: [{ article: "A", name: "Контакт", quantity: "200", unit: "шт" }, { article: "B", name: "Корпус", quantity: "5", unit: "шт", check: "сумма" }] };
  const before = [emptyLine()];
  const { lines, laid } = markAsRead(before, applyScan(emptyHeader(), before, scan).lines);
  expect(laid).toBe(2);
  const table = withTrailingBlank(lines);
  const [a, b, blank] = table;
  const rule = (rows: ReceiptLine[], taken = false) => rereadRule(rows, laid, taken);
  expect(rereadRule([emptyLine()], 0, false)).toBe("lay");
  expect(rereadRule([emptyLine()], 0, true)).toBe("keep");
  expect(rule(table)).toBe("ask");
  expect(rule(table, true)).toBe("keep");
  // what the catalog fills by itself is not a person's
  expect(rule([applyHints(a, { info: { source: "каталог", manufacturer: "JST", series: "", name: "Контакт SXH", item_type: "Контакт" }, places: ["1F4"] }), b, blank])).toBe("ask");
  const touched: Record<string, ReceiptLine[]> = {
    "typed and typed back": [editCell(editCell(a, "quantity", "7"), "quantity", "200"), b, blank],
    "the doubtful quantity confirmed": [a, editCell(b, "quantity", "5"), blank],
    placed: copyPlaceDown([editCell(a, "place", "1F4"), b, blank], 0),
    labels: [{ ...a, labels: "3" }, b, blank],
    "own ГРН": [{ ...a, grn_category: "GOS" }, b, blank],
    refused: [{ ...a, error: "нет места" }, b, blank],
    "answer lost": [{ ...a, unknown: true }, b, blank],
    accepted: [{ ...a, accepted: { lotId: "l", grn: "PPM.1", place: "1F4", labels: 0, labelError: "" } }, b, blank],
    "added by hand": [a, b, editCell(blank, "article", "C")],
    "only a place on the blank row": [a, b, editCell(blank, "place", "1F4")],
    removed: [a, blank],
    "all removed": [blank],
    pasted: (applyReceiptPaste(table, 0, "quantity", "7\n8") as { lines: ReceiptLine[] }).lines,
  };
  for (const [name, rows] of Object.entries(touched)) expect(`${name}: ${rule(rows)}`).toBe(`${name}: keep`);
});

it("«+ Страница» puts a read quantity in doubt: the document did it, the row is still as it was read", () => {
  const before = [emptyLine()];
  const scan = { ...sourceScan, lines: [{ article: "A", name: "Контакт", quantity: "200", unit: "шт", file_id: "f", source_line_key: "line:1",
    original: { ...sourceScan.lines[0].original!, quantity: "200" } }] };
  const { lines, laid } = markAsRead(before, applyScan(emptyHeader(), before, scan).lines);
  const doubt = [{ ...scan.lines[0], check: "сумма" }];
  const doubted = refreshDoubts(lines, doubt);
  expect(doubted[0]).toMatchObject({ quantity: "", read_quantity: "200" });
  expect(rereadRule(doubted, laid, false)).toBe("ask");
  expect(rereadRule(refreshDoubts([{ ...lines[0], labels: "2" }], doubt), laid, false)).toBe("keep");
});

it("a lot already on the screen gives its name unless a colour stands in it: that one waits for the server", () => {
  const lot = { series: "", item_type: "Провод Монтажный", unit: "м", manufacturer: "", name: "Провод НВ-4 600, 0,20, зеленый" };
  expect(fillFromLot({ ...emptyLine(), article: "НВ-4 600 0,20" }, lot)).toMatchObject({ name: "", item_type: "Провод Монтажный", unit: "м" });
  for (const name of ["Наконечник для провода", "M12 вилка 5pin, панельная, провода 0,5 м", "Провод НВ-4 0,20", "XH розетка (мама) 4pin (однорядный)", "Кабель SR-PVC 1 кор."]) {
    expect(fillFromLot(emptyLine(), { ...lot, name }).name).toBe(name);
  }
  for (const name of ["ПВ-3 0,5 зеленый", "Кабель ПВС 3х1,5 белая", "МГТФ 0,12 бел.", "ПуГВ 1,0 ж/з", "Провод светло-зелёный", "UL1007 22AWG BK"]) {
    expect(fillFromLot(emptyLine(), { ...lot, item_type: "Кабель", name })).toMatchObject({ name: "", item_type: "Кабель" });
  }
});

it("the lot's name without a colour comes first, the server's name of the right colour replaces it — never a typed one", () => {
  const lot = { series: "", item_type: "Провод Монтажный", unit: "м", manufacturer: "", name: "Провод НВ-4 600, 0,20" };
  const read = { ...emptyLine(), article: "НВ-4 600 0,20", name: "Провод 0,20", upd_name: "Провод НВ-4 600 0,20 черный", model: ["name" as const] };
  const right = "Провод НВ-4 600 0,20 мм² чёрный";
  const info = { name: right, series: "", item_type: "Провод Монтажный", unit: "м", source: "партия" };
  // `wire: null` — the last lot of the server is of this colour, though the list on the screen had another one first
  for (const wire of [{ name: right, source: "ref", doubt: "" }, { name: right, source: "stock", doubt: "" }, null] as const) {
    const first = fillFromLot(read, lot);
    expect(first).toMatchObject({ name: lot.name, auto: expect.arrayContaining(["name"]) });
    const answered = applyHints(first, { info, wire });
    expect(answered).toMatchObject({ name: right, auto: expect.arrayContaining(["name"]) });
    expect(answered.model).not.toContain("name");
    expect(applyHints(answered, { info, wire })).toMatchObject({ name: right, auto: expect.arrayContaining(["name"]) });
    expect(fillFromLot(answered, lot).name).toBe(right); // the other order
    const typed = editCell(first, "name", "Провод НВ-4 синий");
    expect(applyHints(typed, { info, wire }).name).toBe("Провод НВ-4 синий");
  }
  // the document's own name, when nothing of its colour is known, replaces the lot's too
  expect(applyHints(fillFromLot(read, lot), { info: { ...info, name: "" }, wire: { name: read.upd_name, source: "document", doubt: "" } }))
    .toMatchObject({ name: read.upd_name });
  // another item: the name the lot gave at once stays, as before
  const plain = fillFromLot({ ...emptyLine(), article: "XHP-4" }, { ...lot, item_type: "Соединитель", name: "Корпус XH" });
  expect(applyHints(plain, { info: { ...info, name: "Корпус XH 4 конт." }, wire: null }).name).toBe("Корпус XH");
});

it("a wire without a type, a double space in the УПД, a refusal of an old request", () => {
  const lot = { series: "", item_type: "", unit: "м", manufacturer: "", name: "МГТФ 0,12 белый" };
  expect(fillFromLot({ ...emptyLine(), article: "МГТФ 0,12" }, lot).name).toBe("");
  const line = { ...emptyLine(), article: "НВ-4 0,20", name: "Провод НВ-4 0,20 черный", upd_name: "Провод НВ-4  0,20 черный" };
  expect(nameIsHis(line)).toBe(false);
  expect(buildAccept(line, emptyHeader(), "1F4", 0, false).confirm_color).toBe(false);
  expect(colorRefusal("В УПД цвет не указан — проверьте. Подтвердите цвет в строке или впишите другой. Обновите страницу (вышла новая версия): в строке появится подтверждение цвета")).toBe(true);
  expect(doubtColor(line, "В УПД цвет не указан — проверьте. Подтвердите цвет в строке или впишите другой").color_doubt).toBe("В УПД цвет не указан — проверьте");
  expect(colorRefusal("Укажите тип")).toBe(false);
});

it("the document's name put into the row is no edit of a person: the row is still as it was read", () => {
  const scan = { ...sourceScan, lines: [{ article: "НВ-4 600 0,20", name: "Провод 0,20", upd_name: "Провод НВ-4 600 0,20", quantity: "5", unit: "м" }] } as typeof sourceScan;
  const { lines, laid } = markAsRead([], applyScan(emptyHeader(), [], scan).lines);
  const hinted = applyHints(lines[0], { info: null, wire: { name: "Провод НВ-4 600 0,20", source: "document", doubt: "в УПД цвет не указан — проверьте" } });
  expect(hinted).toMatchObject({ name: "Провод НВ-4 600 0,20", color_doubt: "в УПД цвет не указан — проверьте" });
  expect(rereadRule([hinted], laid, false)).toBe("ask");
  expect(rereadRule([confirmColor(hinted)], laid, false)).toBe("keep");
  // another article, no wire: the document's name gives way to the catalog's, the mark goes
  const other = applyHints(hinted, { info: { name: "Корпус XH", series: "", item_type: "", source: "справочник" }, wire: null });
  expect(other).toMatchObject({ name: "Корпус XH", color_doubt: undefined, auto: ["name"] });
});

it("a tube of another colour than the last lot keeps the document's name; the row is ready, nothing is asked", () => {
  const read = { ...emptyLine(), article: "ТУТ 3/1,5", name: "Трубка 3/1,5", upd_name: "Трубка ТУТ 3/1,5 белая", model: ["name" as const] };
  const lot = { series: "", item_type: "Термоусадка", unit: "м", manufacturer: "", name: "Трубка ТУТ 3/1,5 черная" };
  const first = fillFromLot(read, lot);
  expect(first.name).toBe("Трубка 3/1,5"); // a name with a colour waits for the server
  const answered = applyHints(first, { info: { name: "", series: "", item_type: "Термоусадка", unit: "м", source: "партия" },
    wire: { name: read.upd_name, source: "document", doubt: "", said: "Цвет по УПД: белый" } });
  expect(answered).toMatchObject({ name: read.upd_name, color_doubt: undefined });
  expect(answered.auto).not.toContain("name");
});
