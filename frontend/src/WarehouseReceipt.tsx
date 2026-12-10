import "./warehouseReceipt.css";
import { GrnFields } from "./GrnFields";
import { GRN_CATEGORIES, categoryName, type GrnCategory, type GrnInput } from "./grn";
import { Fragment, useEffect, useMemo, useRef, useState, type ClipboardEvent, type KeyboardEvent } from "react";
import { api, ApiError, failureText, receivingApi, warehouseApi, type WarehouseLot, type WarehouseRackLayout, type WarehouseReceiptAccept, type WarehouseReceipt as ReceiptDoc, type WarehouseReceiptScan, type WarehouseScanJob, type WarehouseReceiptRule } from "./api";
import { knownUnit, plural, UNIT_CHOICES } from "./format";
import { labelsApi } from "./LabelPrint";
import { PageWindow } from "./PageWindow";
import { UpdDeliveryWindow, pluralLines, type UpdDelivery } from "./ReceivingDelivery";
import { expectedBanner } from "./receivingByUpdLogic";
import { ScanDeviceLine, useScanAgent } from "./ScanAgent";
import { useCanScan } from "./rights";
import { SuggestInput } from "./SuggestInput";
import { BUSY_TITLE, PlaceHint, usePlaceHint } from "./WarehousePlaceHint";
import {
  GRID_COLUMNS, MAIN_KEYS, placeCode, MORE_KEYS, RECEIPT_LIMIT, acceptanceId, placesSummary, applyHints, articleLooksLikeName, cellBad, copyPlaceDown, deliveryProblem,
  listedType, applyLearning, deactivateLearning, applyReceiptPaste, applyScan, buildAccept, editCell, rowState, withGrn,
  DEFAULT_PURPOSE, emptyHeader, emptyLine, fillEmpty, headerChanged, headerFields, headerFromReceipt, isBlankLine, lineFromLot,
  lineFromLot as lotLine, lineTitle, loadUnresolved, mergeHeader, refusalCells, saveUnresolved, unresolvedReceipts, unresolvedRows, shortDate, splitArticleCell, withTrailingBlank,
  type AcceptOutcome, type HeaderKey, type LineKey, type ReceiptHeader, type ReceiptLine, type RowState,
} from "./warehouseReceiptLogic";

const norm = (value: string) => value.trim().replace(/\s+/g, " ").toLocaleLowerCase("ru");

type Props = {
  knownLots: WarehouseLot[];
  typeChoices: string[];
  onClose: () => void;
  /** a lot was accepted: the warehouse list reloads */
  onAccepted: (lot: WarehouseLot) => void;
};

const SCAN_POLL_MS = 1500;
const isEdoFile = (file: File) => /\.(xml|zip)$/i.test(file.name) || /^(application|text)\/(xml|zip)$/.test(file.type);
const SCAN_WAIT_MS = 130_000;
/** A model reads a УПД page in 8–100 s, its fallback longer: the answer is waited for up to 4 minutes. */
const RECOGNISE_WAIT_MS = 240_000;
/** Almost every delivery is bought production material (walk 09.12): the category every row takes unless it has its own. */
const DEFAULT_GRN: GrnInput = { grn_category: "PPM", grn_context: {}, expiry_required: false };
const EXPECTED_409 = "Позиция ожидается в Приёмке:";
const POSITIONS = ["позицию", "позиции", "позиций"] as const;
const LABELS = ["этикетку", "этикетки", "этикеток"] as const;
const POSITIONS_NOM = ["позиция", "позиции", "позиций"] as const;
const LABEL_OF: Record<LineKey, string> = Object.fromEntries(GRID_COLUMNS.map((column) => [column.key, column.label])) as Record<LineKey, string>;

/** The scan stopped before its answer: the storekeeper cancelled, or it did not come in time. */
class ScanStopped extends Error {}

type Ask = { title: string; text: string; yes: string; run: () => void };

/** «Поставка» (mockup 03, walk 09.12): the delivery header, a table of lines with their place and labels, checked while
 *  typed, and ONE «Принять N позиций и напечатать N этикеток» that accepts every ready line — one server operation per
 *  line, each with its own result; a refused line stays in the table with the reason. */
export function WarehouseReceipt({ knownLots, typeChoices, onClose, onAccepted }: Props) {
  const [header, setHeader] = useState<ReceiptHeader>(emptyHeader);
  const [grn, setGrn] = useState<GrnInput>(DEFAULT_GRN);
  const [lines, setLines] = useState<ReceiptLine[]>(() => [emptyLine()]);
  const [receipt, setReceipt] = useState<ReceiptDoc | null>(null);
  const [scanFile, setScanFile] = useState("");
  const [recent, setRecent] = useState<ReceiptDoc[]>([]);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [scanning, setScanning] = useState(false);
  const [scanStatus, setScanStatus] = useState<"" | "pending" | "claimed" | "recognising">("");
  const [scanError, setScanError] = useState("");
  const [scanPages, setScanPagesState] = useState<string[]>([]);
  const [scanEdo, setScanEdo] = useState(false);
  const [moreFields, setMoreFields] = useState(false);
  const [moreColumns, setMoreColumns] = useState(false);
  const [placeRow, setPlaceRow] = useState<number | null>(null);
  const [accepting, setAccepting] = useState<{ done: number; total: number } | null>(null);
  const [ask, setAsk] = useState<Ask | null>(null);
  // the rack layout: a place that is not in it is said while typing, not after «Принять» (null — not loaded: form only)
  const [layout, setLayout] = useState<WarehouseRackLayout | null>(null);
  // asking the server about rows with an unknown outcome (before closing / switching the delivery)
  const [checking, setChecking] = useState(false);
  const [outcome, setOutcome] = useState<AcceptOutcome | null>(null);
  const bodyBox = useRef<HTMLDivElement>(null);
  const scanPagesRef = useRef<string[]>([]);
  // How many lines of the merged answer the form already has: «+ Страница» adds only the next sheet's lines, the
  // merged answer repeats the earlier ones (26.10: the second sheet came back as 7 doubles + 1 new line).
  const scanLinesRef = useRef(0);
  const scanJobId = useRef<string | null>(null);
  const scanAborted = useRef(false);
  const scanAgent = useScanAgent(warehouseApi.startScanJob);
  const canScan = useCanScan();
  const [checkingRules, setCheckingRules] = useState<Set<string>>(() => new Set());
  // The scanned УПД matches lines awaited in «Приёмка»: they are accepted there (ВК, ГРН, закрытие заказа), not here.
  const [expected, setExpected] = useState<{ delivery: UpdDelivery; text: string } | null>(null);
  const [inReceiving, setInReceiving] = useState<UpdDelivery | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const pendingFocus = useRef<{ row: number; key: LineKey } | null>(null);
  const timers = useRef(new Map<number, number>());
  const headerRef = useRef(header);
  headerRef.current = header;
  const linesRef = useRef(lines);
  linesRef.current = lines;
  const busy = accepting !== null;
  const phone = typeof window.matchMedia === "function" && window.matchMedia("(pointer: coarse)").matches;

  useEffect(() => {
    let cancelled = false;
    void warehouseApi.receipts(20).then(({ receipts }) => { if (!cancelled) setRecent(receipts); }).catch(() => undefined);
    return () => { cancelled = true; };
  }, []);
  useEffect(() => () => timers.current.forEach((timer) => window.clearTimeout(timer)), []);
  // rows whose lot may be on stock outlive the window (close, F5) until the server says what happened to them
  useEffect(() => { if (receipt) saveUnresolved(receipt.id, lines); }, [receipt, lines]);
  const unresolvedCount = unresolvedRows(lines).length;
  useEffect(() => {
    if (!unresolvedCount) return undefined;
    const guard = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", guard);
    return () => window.removeEventListener("beforeunload", guard);
  }, [unresolvedCount]);
  // the window opens on a delivery that still has such rows: it is continued and the rows are asked about first
  useEffect(() => {
    const [left] = unresolvedReceipts();
    if (left) void resume(left);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    let cancelled = false;
    void warehouseApi.rackLayout().then(({ layout: loaded }) => { if (!cancelled) setLayout(loaded); }).catch(() => undefined);
    return () => { cancelled = true; };
  }, []);

  const knownByArticle = useMemo(() => {
    const byKey = new Map<string, WarehouseLot>();
    for (const lot of knownLots) {
      const key = norm(lot.article);
      if (key && !byKey.has(key)) byKey.set(key, lot);
    }
    return byKey;
  }, [knownLots]);
  const knownArticles = useMemo(() => new Map([...knownByArticle.values()].map((lot) => [lot.article.trim(), lot.name])), [knownByArticle]);
  const suppliers = useMemo(() => {
    const names = [...recent.map((item) => item.supplier), ...knownLots.map((lot) => lot.receipt?.supplier ?? "")];
    return [...new Set(names.map((name) => name.trim()).filter(Boolean))];
  }, [recent, knownLots]);

  const states: RowState[] = lines.map((line) => rowState(line, typeChoices, header, scanFile, grn, layout));
  const ready = lines.filter((_, row) => states[row].kind === "ready");
  const readyLabels = ready.reduce((sum, line) => sum + Number(line.labels), 0);
  const faulty = states.filter((state) => state.kind === "problem" && !state.header).length;
  const waiting = states.filter((state) => state.kind === "problem" && state.header).length;
  const acceptedCount = states.filter((state) => state.kind === "done").length;
  const filledCount = states.filter((state) => state.kind !== "blank").length;
  // the places the button sends to (ready rows) and the ones already taken (accepted rows); a refused place is not listed
  const places = [...new Set(lines.flatMap((line, row) => (states[row].kind === "ready" && line.place.trim() ? [placeCode(line.place) ?? line.place.trim().toUpperCase()]
    : line.accepted?.place ? [line.accepted.place] : [])))];
  const pendingRows = lines.filter((line) => !line.accepted && !isBlankLine(line)).length;
  // the delivery's № УПД / scan is asked for only when a bought material (PPM) row is there
  const wantsUpd = lines.some((line, row) => states[row].kind !== "blank" && !line.accepted && withGrn(line, grn).grn_category === "PPM");
  const delivery = wantsUpd ? deliveryProblem(header, scanFile) : null;
  const ownGrnRows = lines.filter((line) => !line.accepted && line.grn_category).length;
  const moreFilled = (["invoice_number", "invoice_date", "prd_number", "prd_date", "supplier_inn", "purpose"] as const).filter((key) => header[key].trim()).length;

  useEffect(() => {
    const target = pendingFocus.current;
    if (!target) return;
    const element = cell(target.row, target.key);
    if (element) {
      pendingFocus.current = null;
      element.focus();
      if (element instanceof HTMLInputElement) element.select();
    }
  });

  function cell(row: number, key: LineKey | "labels") {
    return root.current?.querySelector<HTMLElement>(`[data-cell="${row}:${key}"]`) ?? null;
  }

  const setHead = (key: HeaderKey, value: string) => {
    setHeader((current) => ({ ...current, [key]: value, ...(key === "supplier" ? { supplier_inn: "" } : {}) }));
    if (key === "supplier" || key === "supplier_inn") {
      setLines((current) => current.map((line) => {
        if (!line.learning || line.accepted) return line;
        const restored = applyLearning(line, null);
        return { ...restored, learning: {
          ...restored.learning!, confirm_supplier_name: false,
        } };
      }));
    }
  };
  const patchLine = (row: number, change: (line: ReceiptLine) => ReceiptLine) =>
    setLines((current) => withTrailingBlank(current.map((line, index) => (index === row ? change(line) : line))));
  /** A server answer goes to the row of its acceptance id — never by index: rows may leave the table meanwhile
   *  («Принять в Приёмке», «Убрать»). */
  const patchById = (id: string, change: (line: ReceiptLine) => ReceiptLine) =>
    setLines((current) => withTrailingBlank(current.map((line) => (line.acceptance_id === id ? change(line) : line))));

  async function checkRule(row: number) {
    const line = lines[row];
    if (!line.learning || !line.acceptance_id || checkingRules.has(line.acceptance_id)) return;
    const id = line.acceptance_id;
    setCheckingRules((current) => new Set(current).add(id));
    const currentHeader = headerRef.current;
    patchLine(row, (current) => ({ ...current, notice: "" }));
    try {
      const result = await api<{ learning: WarehouseReceiptRule | null }>("/api/stock/receipts/learning-preview", {
        method: "POST", body: JSON.stringify({
          file_id: line.learning.file_id, source_line_key: line.learning.source_line_key,
          supplier: currentHeader.supplier, supplier_inn: currentHeader.supplier_inn,
          confirm_supplier_name: line.learning.confirm_supplier_name,
        }),
      });
      // A late response must not replace edits or apply a rule after the supplier changed.
      if (headerRef.current !== currentHeader) return;
      patchLine(row, (current) => current.acceptance_id === line.acceptance_id
        && current.article === line.article && current.quantity === line.quantity
        && current.unit === line.unit && current.manufacturer === line.manufacturer
        && current.learning === line.learning
        // no rule is a remark, not a refusal: the row stays ready
        ? { ...applyLearning(current, result.learning), notice: result.learning ? "" : "Правило поставщика не найдено" }
        : current);
    } catch (reason) {
      patchLine(row, (current) => current.acceptance_id === id
        ? { ...current, notice: reason instanceof Error ? reason.message : "Не удалось проверить правило" } : current);
    } finally {
      setCheckingRules((current) => { const next = new Set(current); next.delete(id); return next; });
    }
  }

  /** Article lookup: a known lot at once, the catalog after 250 ms. Fills EMPTY cells only. */
  function lookup(row: number, article: string) {
    const text = article.trim();
    window.clearTimeout(timers.current.get(row));
    timers.current.delete(row);
    if (!text) return;
    const same = (line: ReceiptLine) => !line.accepted && norm(line.article) === norm(text);
    const known = knownByArticle.get(norm(text));
    if (known) {
      patchLine(row, (line) => same(line)
        ? fillEmpty(line, { name: known.name, series: known.series, item_type: known.item_type, unit: known.unit, manufacturer: known.manufacturer }, "по уже внесённой партии")
        : line);
    }
    timers.current.set(row, window.setTimeout(() => {
      const { supplier, invoice_number, warehouse } = headerRef.current;
      void warehouseApi.articleInfo(text, { supplier, invoice_number, warehouse }).then((hints) => {
        patchLine(row, (line) => same(line) ? applyHints(line, hints) : line);
      }).catch(() => undefined);
    }, 250));
  }

  function setCell(row: number, key: LineKey, value: string) {
    patchLine(row, (line) => ({ ...editCell(line, key, value), expected_conflict: false }));
    if (key === "article") {
      patchLine(row, (line) => ({ ...line, places: [], expected: "", confirm_expected: false }));
      lookup(row, value);
    }
  }

  /** «XHP-4@JST» typed into Артикул: on leaving the cell it becomes «XHP-4», «JST» goes into an empty Производитель. */
  function splitArticle(row: number) {
    const line = lines[row];
    if (!line) return;
    const next = splitArticleCell(line);
    if (next === line) return;
    patchLine(row, splitArticleCell);
    lookup(row, next.article);
  }

  function move(row: number, key: LineKey | "labels", delta: number) {
    const next = row + delta;
    if (next < 0 || next >= lines.length) return;
    const element = cell(next, key);
    element?.focus();
    if (element instanceof HTMLInputElement) element.select();
  }

  /** Enter in «Место» (typed, or a scanned place label — the scanner ends with Enter): every following filled row without
   *  a place takes the same one, the cursor goes one row down with its place selected — a whole shelf costs one typing,
   *  a different place is typed or scanned over it. */
  function placeDown(row: number) {
    const next = copyPlaceDown(lines, row);
    if (next !== lines) setLines(next);
    if (row + 1 < lines.length) pendingFocus.current = { row: row + 1, key: "place" };
  }

  function onKeyDown(event: KeyboardEvent, row: number, key: LineKey | "labels") {
    const target = event.target as HTMLElement;
    const open = target.getAttribute("aria-expanded") === "true";
    if (open && (event.key === "Enter" || event.key === "Escape")) return; // the open suggestion list takes it
    const isDate = target instanceof HTMLInputElement && target.type === "date";
    if (event.key === "Enter") {
      event.preventDefault();
      if (key === "place" && !event.shiftKey) placeDown(row);
      else move(row, key, event.shiftKey ? -1 : 1);
    } else if ((event.key === "ArrowDown" || event.key === "ArrowUp") && !isDate && !event.altKey && !open) {
      event.preventDefault();
      move(row, key, event.key === "ArrowDown" ? 1 : -1);
    }
  }

  function onPaste(event: ClipboardEvent, row: number, key: LineKey) {
    const text = event.clipboardData.getData("text/plain");
    if (!/[\t\n]/.test(text.replace(/\r?\n$/, ""))) {
      // One «XHP-4@JST» pasted over the whole Артикул cell is split at once; anything else pastes as usual.
      const target = event.target as HTMLInputElement;
      const whole = target.selectionStart === 0 && target.selectionEnd === target.value.length;
      const line = lines[row];
      if (key !== "article" || !whole || !line || line.accepted) return;
      const next = splitArticleCell(editCell(line, "article", text.trim()));
      if (next.article === text.trim()) return;
      event.preventDefault();
      patchLine(row, () => ({ ...next, places: [], expected: "" }));
      lookup(row, next.article);
      return;
    }
    event.preventDefault();
    const result = applyReceiptPaste(lines, row, key, text);
    if ("error" in result) { setNote(result.error); return; }
    setLines(withTrailingBlank(result.lines));
    const merged = mergeHeader(header, result.header);
    const headerFilled = (Object.keys(result.header) as HeaderKey[]).filter((name) => merged[name] !== header[name]).length;
    setHeader(merged);
    setError("");
    setNote(
      `Вставлено строк: ${result.filled}`
      + (headerFilled ? `, из таблицы заполнена шапка (${headerFilled})` : "")
      + (result.dropped ? `. Не поместилось: ${result.dropped} (в поставке до ${RECEIPT_LIMIT} строк)` : "")
      + (result.unknown.length ? `. Не распознаны колонки: ${result.unknown.join(", ")}` : ""),
    );
    result.lines.forEach((line, index) => {
      if (line !== lines[index] && !line.accepted && line.article.trim()) lookup(index, line.article);
    });
  }

  function setScanPages(pages: string[]) {
    scanPagesRef.current = pages;
    if (!pages.length) scanLinesRef.current = 0;
    setScanPagesState(pages);
  }

  /** A sheet (or several) came: the first one is the scan itself, the next ones are glued to the earlier pages into
   *  ONE PDF by the server, and the merged document's answer is what fills the form. */
  async function takePages(results: WarehouseReceiptScan[]) {
    setScanEdo(false);
    const pages = [...scanPagesRef.current, ...results.map((result) => result.scan_file)];
    if (pages.length < 2) {
      setScanPages(pages);
      applyScanResult(results[0]);
      scanLinesRef.current = (results[0].lines ?? []).length;
      checkExpected(results[0], pages.length, false);
      return;
    }
    const merged = await answerOf(await warehouseApi.mergeScans(pages));
    setScanPages(pages);
    const all = merged.lines ?? [];
    applyScanResult({ ...merged, lines: all.slice(Math.min(scanLinesRef.current, all.length)) });
    scanLinesRef.current = all.length;
    checkExpected(merged, pages.length, false);
  }

  /** «Эти позиции ожидаются в Приёмке»: the whole document laid over the waiting list (a storekeeper without the
   *  «Приёмка» right gets 403 — no banner; the double-count guard of «Принять» still holds). */
  function checkExpected(answer: WarehouseReceiptScan, pages: number, edo: boolean) {
    setExpected(null);
    void receivingApi.updProposal(answer, { warehouse: headerRef.current.warehouse }).then((proposal) => {
      const text = expectedBanner(proposal);
      if (text) setExpected({ delivery: { scan: answer, proposal, pages, edo }, text });
    }).catch(() => undefined);
  }

  /** Accepted in «Приёмка»: the grid rows of those УПД rows leave the form, so nothing is counted twice. */
  function acceptedInReceiving(accepted: string[], delivery: UpdDelivery) {
    const taken = new Set(accepted);
    const names = new Set(delivery.proposal.rows.filter((row) => row.lines.some((id) => taken.has(id)))
      .map((row) => norm(row.upd_name || row.name)).filter(Boolean));
    // a row whose answer did not arrive may be on stock here already: it stays to be resent
    setLines((current) => withTrailingBlank(current.filter((line) => line.accepted || line.unknown || !names.has(norm(line.upd_name || line.name)))));
    setExpected(null);
    setNote(`Принято в Приёмке: ${pluralLines(accepted.length)} — их строки убраны из таблицы`);
  }

  /** The answer of a done job: the server reads the УПД after the scan is in, «Распознаю УПД…» meanwhile. */
  async function answerOf(first: WarehouseScanJob): Promise<WarehouseReceiptScan> {
    let current = first;
    const deadline = Date.now() + RECOGNISE_WAIT_MS;
    for (;;) {
      if (scanAborted.current) throw new ScanStopped("");
      if (current.result) return current.result;
      if (current.status === "failed") throw new Error(current.error || "Не удалось распознать УПД");
      setScanStatus("recognising");
      if (Date.now() >= deadline) {
        if (current.scan_file) setScanFile(current.scan_file);
        throw new ScanStopped("УПД не распознан за 4 мин — заполните вручную, скан прикреплён");
      }
      await new Promise((resolve) => window.setTimeout(resolve, SCAN_POLL_MS));
      if (scanAborted.current) throw new ScanStopped("");
      current = await warehouseApi.scanJob(current.id);
    }
  }

  function scanFailed(reason: unknown, fallback: string) {
    if (scanAborted.current) return;
    setScanError(reason instanceof Error && reason.message ? reason.message : fallback);
  }

  function applyScanResult(result: WarehouseReceiptScan) {
    const next = applyScan(header, lines, result);
    setHeader(next.header);
    setLines(withTrailingBlank(next.lines));
    setScanFile(result.scan_file);
    setNote(result.note || `Распознано строк: ${next.added}`);
    next.lines.forEach((line, index) => { if (line !== lines[index] && line.article.trim()) lookup(index, line.article); });
  }

  async function scan(files: File[]) {
    setScanning(true);
    setError("");
    setScanError("");
    scanAborted.current = false;
    try {
      if (files.some(isEdoFile)) {
        // ЭДО-файл (XML / ZIP из Диадока) — целый документ: он заменяет страницы скана, а не склеивается с ними.
        if (files.length > 1) throw new Error("Файл ЭДО — целый документ: выберите один файл");
        const result = await answerOf(await warehouseApi.scanReceipt(files[0]));
        setScanPages([]);
        setScanEdo(true);
        applyScanResult(result);
        checkExpected(result, 1, true);
        return;
      }
      const results: WarehouseReceiptScan[] = [];
      for (const file of files) results.push(await answerOf(await warehouseApi.scanReceipt(file)));
      await takePages(results);
    } catch (reason) {
      scanFailed(reason, "Не удалось разобрать УПД");
    } finally {
      setScanStatus("");
      setScanning(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  /** «Сканировать»: задание уходит на ПК склада, ответ опрашиваем каждые 1,5 с, не дольше 130 с. */
  async function scanFromScanner(fresh = false) {
    if (fresh) { setScanPages([]); setScanFile(""); setScanEdo(false); setExpected(null); }
    setScanning(true);
    setError("");
    setScanError("");
    setScanStatus("pending");
    scanAborted.current = false;
    scanJobId.current = null;
    try {
      const job = await scanAgent.begin();
      if (!job) return; // нет агента / нужно выбрать ПК: открыто окно
      scanJobId.current = job.id;
      const deadline = Date.now() + SCAN_WAIT_MS;
      let current = job;
      for (;;) {
        if (scanAborted.current) return;
        if (current.status === "done") { await takePages([await answerOf(current)]); return; }
        if (current.status === "failed") { setScanError(current.error || "Сканер не ответил"); return; }
        setScanStatus(current.status === "claimed" ? "claimed" : "pending");
        if (Date.now() >= deadline) {
          setScanError("ПК склада не ответил за 130 с. Проверьте, что он включён и агент запущен");
          void warehouseApi.cancelScanJob(job.id).catch(() => undefined);
          return;
        }
        await new Promise((resolve) => window.setTimeout(resolve, SCAN_POLL_MS));
        if (scanAborted.current) return;
        current = await warehouseApi.scanJob(job.id);
      }
    } catch (reason) {
      scanFailed(reason, "Не удалось отсканировать УПД");
    } finally {
      scanJobId.current = null;
      setScanStatus("");
      setScanning(false);
    }
  }

  function cancelScan() {
    scanAborted.current = true;
    const id = scanJobId.current;
    if (id) void warehouseApi.cancelScanJob(id).catch(() => undefined);
    setScanStatus("");
    setScanning(false);
  }

  async function resume(id: string) {
    setError("");
    try {
      const { receipt: saved, lots } = await warehouseApi.receipt(id);
      // rows of this delivery whose lot may be on stock come back locked, as they went, and are asked about at once
      const restored = loadUnresolved(id);
      setReceipt(saved);
      setHeader(headerFromReceipt(saved));
      setScanFile(saved.scan_file ?? "");
      setScanPages([]);
      setScanEdo(false);
      const next = withTrailingBlank([...lots.map(lineFromLot), ...restored].slice(0, RECEIPT_LIMIT));
      linesRef.current = next;
      setLines(next);
      setNote(`Поставка продолжена: принято позиций — ${lots.length}`
        + (restored.length ? `; строк с неизвестным исходом: ${restored.length} — проверяем` : ""));
      setOutcome(null); // the result was of the other delivery
      if (restored.length) await recheck(id, restored);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Не удалось открыть поставку");
    }
  }

  /** Asks the server (by the stable acceptance id) what happened to rows with an unknown outcome: a found lot marks its
   *  row accepted (or drops it when the lot is already a row of the table), the rest stays locked. Returns those left. */
  async function recheck(receiptId: string, rows: ReceiptLine[]): Promise<ReceiptLine[]> {
    const left: ReceiptLine[] = [];
    let found = 0;
    for (const row of rows) {
      const id = row.acceptance_id!;
      try {
        const result = await warehouseApi.receiptAcceptance(receiptId, id);
        found += 1;
        if (linesRef.current.some((line) => line.accepted?.lotId === result.lot.id)) {
          setLines((current) => withTrailingBlank(current.filter((line) => line.acceptance_id !== id)));
        } else {
          markAccepted(id, result, row.sent?.labels ?? 0, Boolean(row.stuck), "Ответ нашёлся: строка принята");
        }
      } catch {
        left.push(row); // 404 — no lot under this id (yet); no connection — still unknown
      }
    }
    if (found) setNote(`Ответ нашёлся: строк принято — ${found}${left.length ? `; исход неизвестен — ${left.length}` : ""}`);
    return left;
  }

  /** «Проверить ещё раз» of one locked row. */
  async function recheckRow(line: ReceiptLine) {
    if (!receipt || checking) return;
    setChecking(true);
    try {
      const left = await recheck(receipt.id, [line]);
      if (left.length) setNote(`«${line.article.trim()}»: партии с этим номером операции на складе нет — проверьте склад по артикулу`);
    } finally {
      setChecking(false);
    }
  }

  /** «Снять строку — я проверил склад»: the only way out of a stuck row, behind an ERP confirmation naming the article. */
  function askDrop(line: ReceiptLine) {
    const article = line.article.trim() || "без артикула";
    setAsk({
      title: "Снять строку?", yes: "Снять строку",
      text: `Строка «${article}» могла быть принята на склад. Снимите её, только если проверили склад по артикулу «${article}» и этой партии там нет.`,
      run: () => setLines((current) => withTrailingBlank(current.filter((item) => item.acceptance_id !== line.acceptance_id))),
    });
  }

  /** Before leaving this delivery: the rows with an unknown outcome are asked about; what is still unknown is named. */
  async function settleUnknown(): Promise<{ left: ReceiptLine[]; found: boolean }> {
    const open = unresolvedRows(linesRef.current);
    if (!open.length || !receipt) return { left: open, found: false };
    setChecking(true);
    try {
      const left = await recheck(receipt.id, open);
      return { left, found: left.length < open.length };
    } finally {
      setChecking(false);
    }
  }

  const unknownText = (left: ReceiptLine[]) => `По ${left.length} ${plural(left.length, ["строке", "строкам", "строкам"])} исход неизвестен — партия могла быть принята. `
    + `Проверьте склад по артикулу: ${left.map((line) => line.article.trim() || "без артикула").join(", ")}.`;

  async function askResume(id: string) {
    if (!id || busy || checking) return;
    const { left, found } = await settleUnknown();
    if (found) return; // the found rows are shown accepted first
    const plain = linesRef.current.filter((line) => !line.accepted && !isBlankLine(line) && !line.unknown && !line.stuck).length;
    if (!plain && !left.length) { void resume(id); return; }
    setAsk({
      title: "Продолжить другую поставку?", yes: left.length ? "Продолжить всё равно" : "Заменить строки",
      text: [
        left.length ? `${unknownText(left)} Они вернутся, когда вы снова откроете эту поставку.` : "",
        plain ? `Непринятые строки этой поставки (${plain}) будут заменены строками выбранной.` : "",
      ].filter(Boolean).join(" "),
      run: () => void resume(id),
    });
  }

  /** × / Esc / «Отмена»: rows with an unknown outcome are asked about first; typed rows that were not accepted are
   *  asked about (nothing of them is saved); rows whose lot may be on stock are named apart — never «не сохранятся». */
  async function requestClose() {
    if (busy || checking) return;
    const { left, found } = await settleUnknown();
    if (found) return; // the found rows are shown accepted: one more × closes
    const plain = linesRef.current.filter((line) => !line.accepted && !isBlankLine(line) && !line.unknown && !line.stuck).length;
    if (!plain && !left.length) { onClose(); return; }
    setAsk({
      title: "Закрыть поставку?", yes: left.length ? "Закрыть всё равно" : "Закрыть без приёмки",
      text: [left.length ? unknownText(left) : "", plain ? `Не принято строк: ${plain}. Они не сохранятся.` : ""].filter(Boolean).join(" "),
      run: onClose,
    });
  }

  /** A row's lot is on stock: the row turns read-only with its ГРН (`earlier` — accepted before with other data: the row
   *  shows the lot's data). */
  function markAccepted(id: string, result: { lot: WarehouseLot; label_error: string }, count: number, earlier = false, notice = "") {
    patchById(id, (current) => ({
      // a lot accepted earlier with other data: the row shows what is on stock, not what was typed after
      ...(earlier ? { ...lotLine(result.lot), acceptance_id: id } : current),
      error: "", problem: undefined, expected_conflict: false, unknown: false, stuck: false, sent: undefined,
      notice: earlier ? `Строка уже принята ранее с прежними данными: ГРН ${result.lot.grn}` : notice,
      // what went to the server stays on the row
      purpose: earlier ? result.lot.purpose : current.purpose.trim() || headerRef.current.purpose.trim() || DEFAULT_PURPOSE,
      accepted: {
        lotId: result.lot.id,
        grn: result.lot.grn,
        place: result.lot.storage_location,
        labels: !result.label_error && !earlier ? count : 0,
        labelError: result.label_error,
      },
    }));
    // the result block of the window counts every lot that went on stock here
    const taken = { acceptanceId: id, lotId: result.lot.id, article: result.lot.article, grn: result.lot.grn, place: result.lot.storage_location,
      labels: !result.label_error && !earlier ? count : 0, labelError: earlier ? "" : result.label_error };
    setOutcome((before) => ({ taken: [...(before?.taken ?? []).filter((lot) => lot.acceptanceId !== id), taken] }));
    onAccepted(result.lot);
  }

  /** The supply is created on the first acceptance; later header edits go up with the version. */
  async function ensureReceipt(): Promise<ReceiptDoc> {
    const fields = headerFields(headerRef.current, scanFile);
    if (!receipt) {
      const created = await warehouseApi.createReceipt(fields);
      setReceipt(created);
      return created;
    }
    if (!headerChanged(receipt, headerRef.current, scanFile)) return receipt;
    const updated = await warehouseApi.updateReceipt(receipt.id, { ...fields, version: receipt.version });
    setReceipt(updated);
    return updated;
  }

  /** «Принять N позиций»: every ready row goes to the existing per-line acceptance (its own transaction under the
   *  rack-layout lock, its own label job), one after another; each answer goes to the row of its acceptance id.
   *  A row whose answer did not arrive is sent again exactly as it went (`sent`): the server answers a repeat of the
   *  same id and data with the same lot, never a second one. */
  async function acceptReady() {
    if (busy) return;
    const snapshot = linesRef.current;
    const rows = snapshot.flatMap((line, row) => (rowState(line, typeChoices, headerRef.current, scanFile, grn, layout).kind === "ready" ? [row] : []));
    if (!rows.length) return;
    const ids = new Map(rows.map((row) => [row, snapshot[row].acceptance_id ?? acceptanceId()]));
    setLines((current) => current.map((line, row) => (ids.has(row) && !line.acceptance_id ? { ...line, acceptance_id: ids.get(row) } : line)));
    setAccepting({ done: 0, total: rows.length });
    setError("");
    setNote("");
    let saved: ReceiptDoc;
    try {
      saved = await ensureReceipt();
    } catch (reason) {
      setError(`Поставка не сохранена: ${failureText(reason, "ошибка сервера")}`);
      setAccepting(null);
      return;
    }
    let offline = false;
    const accepted = (id: string, result: { lot: WarehouseLot; label_error: string }, count: number, earlier = false) => markAccepted(id, result, count, earlier);
    for (const [index, row] of rows.entries()) {
      const id = ids.get(row)!;
      const line = { ...snapshot[row], acceptance_id: id };
      if (offline) {
        // never sent: nothing to lock, the row stays ready for the next «Принять»
        patchById(id, (current) => ({ ...current, notice: "Не отправлено: нет связи с ERP — «Принять» отправит её снова" }));
        continue;
      }
      const body: WarehouseReceiptAccept = line.unknown && line.sent ? line.sent
        : buildAccept(withGrn(line, grn), headerRef.current, line.place, Number(line.labels), Boolean(line.confirm_expected));
      const count = body.labels;
      try {
        const result = await warehouseApi.acceptReceiptLot(saved.id, body);
        accepted(id, result, count);
      } catch (reason) {
        if (!(reason instanceof ApiError)) {
          // the request went, its answer did not come: the lot may be on stock — lock the row, resend it as it went
          offline = true;
          patchById(id, (current) => ({ ...current, unknown: true, sent: body, error: "", problem: undefined, notice: "" }));
        } else if (reason.status === 409 && reason.message.includes("другие данные")) {
          // the first attempt did land (with the data of that time): show that lot, never offer the row as new
          try {
            accepted(id, await warehouseApi.receiptAcceptance(saved.id, id), count, true);
          } catch {
            patchById(id, (current) => ({ ...current, unknown: false, sent: undefined, stuck: true, problem: undefined,
              error: `${reason.message}. Строка могла быть принята ранее — проверьте склад по артикулу, повторно не отправляется` }));
          }
        } else {
          const text = failureText(reason, "Не удалось принять строку");
          const awaited = reason.status === 409 && text.startsWith(EXPECTED_409);
          patchById(id, (current) => ({ ...current, error: text, problem: { text, cells: refusalCells(text) }, expected_conflict: awaited, unknown: false, sent: undefined }));
        }
      }
      setAccepting({ done: index + 1, total: rows.length });
    }
    setAccepting(null);
    // the result of the whole window: lots accepted by the earlier runs stay counted; what is refused is read from the
    // rows themselves (a corrected row leaves the list, a row still refused stays in it)
    setOutcome((before) => before ?? { taken: [] });
    if (bodyBox.current) bodyBox.current.scrollTop = 0;
  }

  /** «Принять ещё поставку»: the same window, empty, for the next delivery (the warehouse stays). */
  function startNext() {
    setHeader({ ...emptyHeader(), warehouse: header.warehouse });
    setGrn(DEFAULT_GRN);
    setLines([emptyLine()]);
    setReceipt(null);
    setScanFile("");
    setScanPages([]);
    setScanEdo(false);
    setExpected(null);
    setOutcome(null);
    setNote("");
    setError("");
    setPlaceRow(null);
    setMoreFields(false);
    void warehouseApi.receipts(20).then(({ receipts }) => setRecent(receipts)).catch(() => undefined);
    window.setTimeout(() => root.current?.querySelector<HTMLInputElement>('input[aria-label="Поставщик"]')?.focus(), 0);
  }

  /** «К строке»: the cell the refusal is about (a place → «Место»), else the row's first cell, gets the cursor. */
  function goToRow(row: number) {
    const state = states[row];
    if (!state) return;
    const key = state.kind === "problem" && state.problem.cells.length ? state.problem.cells[0] : "article";
    const element = cell(row, key);
    element?.focus();
    if (element instanceof HTMLInputElement) element.select();
  }

  async function reprint(row: number) {
    const accepted = lines[row].accepted;
    if (!accepted) return;
    try {
      await labelsApi.printLot(accepted.lotId, 1);
      patchLine(row, (line) => (line.accepted ? { ...line, accepted: { ...line.accepted, labels: 1, labelError: "" } } : line));
    } catch (reason) {
      const text = reason instanceof Error ? reason.message : "Не удалось отправить этикетку";
      patchLine(row, (line) => (line.accepted ? { ...line, accepted: { ...line.accepted, labels: 0, labelError: text } } : line));
    }
  }

  function control(row: number, key: LineKey, line: ReceiptLine, state: RowState) {
    const label = LABEL_OF[key];
    const muted = line.auto.includes(key) || line.model.includes(key);
    const bad = cellBad(state, key);
    const common = {
      "data-cell": `${row}:${key}`,
      "aria-label": `${label}, строка ${row + 1}`,
      // The printed УПД line stays on the lot («Наим. по УПД»); the storekeeper sees it on the name cell only. A long
      // name cut by a narrow screen is read in full from the title.
      title: key === "name" ? [line.name.length > 24 ? line.name : "", line.upd_name ? `По УПД: ${line.upd_name}` : ""].filter(Boolean).join("\n") || undefined : undefined,
      "aria-invalid": bad ? true : undefined,
      // the lot may already be on stock (the answer did not arrive): the row goes again exactly as it went
      disabled: Boolean(line.unknown || line.stuck) || undefined,
      className: [bad ? "rg-bad" : "", muted ? "wr-auto" : ""].filter(Boolean).join(" ") || undefined,
      onKeyDown: (event: KeyboardEvent) => onKeyDown(event, row, key),
      onPaste: (event: ClipboardEvent) => onPaste(event, row, key),
    };
    const value = line[key];
    const set = (next: string) => setCell(row, key, next);
    if (key === "article") {
      return <SuggestInput {...common} options={[...knownArticles.keys()]} describe={(option) => knownArticles.get(option) ?? ""} minLength={2} value={value} onChange={set} onBlur={() => splitArticle(row)} />;
    }
    if (key === "unit") {
      // a pick from the shared units table; typing filters it, a known spelling becomes its one form on leaving
      return <SuggestInput {...common} options={[...UNIT_CHOICES]} value={value} onChange={set}
        onBlur={() => { const unit = knownUnit(value); if (unit && unit !== value) set(unit); }} />;
    }
    if (key === "item_type") {
      return <SuggestInput {...common} options={typeChoices} value={value} onChange={set}
        onBlur={() => { const listed = listedType(value, typeChoices); if (listed && listed !== value) set(listed); }} />;
    }
    if (key === "expiry_date") {
      return !line.article.trim() ? null : <input {...common} type="date" className={[common.className, value ? "" : "wr-date-empty"].filter(Boolean).join(" ") || undefined}
        value={value} onChange={(event) => set(event.target.value)} />;
    }
    if (key === "place") {
      return <input {...common} autoComplete="off" spellCheck={false} placeholder={isBlankLine(line) ? undefined : "2B5"}
        className={[common.className, placeRow === row && hint.busy ? "place-busy" : ""].filter(Boolean).join(" ") || undefined}
        title={placeRow === row && hint.busy ? BUSY_TITLE : undefined}
        onFocus={() => setPlaceRow(row)} value={value} onChange={(event) => set(event.target.value)} />;
    }
    return <input
      {...common}
      inputMode={key === "quantity" ? "decimal" : undefined}
      placeholder={isBlankLine(line) ? undefined : key === "purpose" ? header.purpose.trim() || DEFAULT_PURPOSE : undefined}
      value={value}
      onChange={(event) => set(event.target.value)}
    />;
  }

  function labelsCell(row: number, line: ReceiptLine, state: RowState) {
    const bad = cellBad(state, "labels");
    return <input data-cell={`${row}:labels`} aria-label={`Этикеток, строка ${row + 1}`} inputMode="numeric" autoComplete="off"
      disabled={Boolean(line.unknown || line.stuck) || undefined} className={bad ? "rg-bad" : undefined} aria-invalid={bad ? true : undefined} value={line.labels}
      onKeyDown={(event) => onKeyDown(event, row, "labels")}
      onChange={(event) => patchLine(row, (current) => ({ ...current, labels: event.target.value, error: "" }))} />;
  }

  function status(row: number, line: ReceiptLine, state: RowState) {
    if (state.kind === "blank") return null;
    if (state.kind === "done" && line.accepted) {
      const done = line.accepted;
      return <span className="wr-status">
        <span className="wr-accepted">✓ {done.grn}</span>
        <button type="button" className="rg-link" onClick={() => void reprint(row)}>Этикетка ещё раз</button>
        {line.notice && <span className="wr-status-warn">{line.notice}</span>}
        {done.labelError && <span className="wr-status-bad" role="alert">{done.labelError}</span>}
      </span>;
    }
    if (state.kind === "problem" && state.header) {
      return <span className="wr-status"><span className="wr-status-wait">{state.problem.text.startsWith("Приложите") ? "ждёт скан УПД" : "ждёт № УПД"}</span></span>;
    }
    if (state.kind === "problem") {
      return <span className="wr-status">
        <span className="wr-status-bad">{state.problem.text}</span>
        {line.stuck && <>
          <button type="button" className="rg-link" disabled={busy || checking} onClick={() => void recheckRow(line)}>Проверить ещё раз</button>
          <button type="button" className="rg-link danger-link" disabled={busy || checking} onClick={() => askDrop(line)}>Снять строку — я проверил склад</button>
        </>}
        {line.expected_conflict && <button type="button" className="rg-link" disabled={busy}
          onClick={() => patchLine(row, (current) => ({ ...current, error: "", expected_conflict: false, confirm_expected: true }))}>Принять здесь</button>}
      </span>;
    }
    if (line.unknown) {
      return <span className="wr-status">
        <span className="wr-status-warn">Ответ не дошёл — строка могла быть принята. «Принять» повторит её с теми же данными, второй партии не будет</span>
      </span>;
    }
    const warning = line.notice || (articleLooksLikeName(line) ? "артикул похож на наименование" : line.expected && !line.confirm_expected ? `ожидается в Приёмке: ${line.expected}` : "");
    return <span className="wr-status">
      <span className="wr-status-ok" aria-label="готова">✓</span>
      {warning && <span className="wr-status-warn">{warning}</span>}
    </span>;
  }

  // every typed row is on stock and something was accepted here: the window offers the next delivery or closing
  const finished = Boolean(outcome?.taken.length) && pendingRows === 0 && !busy;

  function result() {
    const { taken } = outcome!;
    const labels = taken.reduce((sum, lot) => sum + lot.labels, 0);
    const noLabel = taken.filter((lot) => lot.labelError);
    // refused = the rows that carry a server refusal NOW: a corrected row leaves the list at once, one still refused stays
    const refused = lines.flatMap((line, row) => { const state = states[row]; return state.kind === "problem" && state.server ? [{ line, row, text: state.problem.text }] : []; });
    const lost = lines.filter((line) => !line.accepted && line.unknown).length;
    return <section className={`wr-result${refused.length || lost ? " has-refused" : ""}`} aria-label="Итог приёмки">
      <p className="wr-result-main" role="status">
        {taken.length ? <>✓ Принято: <b>{taken.length} {plural(taken.length, POSITIONS_NOM)}</b> · места: {placesSummary(taken)}</> : "Ничего не принято"}
        {labels > 0 && <> · этикеток в очередь печати: <b>{labels}</b></>}
      </p>
      {noLabel.length > 0 && <p className="wr-result-bad">
        Этикетки не ушли в очередь: {noLabel.map((lot) => lot.grn).join(", ")} — {noLabel[0].labelError}. В строке — «Этикетка ещё раз».
      </p>}
      {lost > 0 && <p className="wr-result-warn">Ответ не дошёл: <b>{lost}</b> — строки заперты, «Принять» повторит их с теми же данными</p>}
      {refused.length > 0 && <>
        <p className="wr-result-bad">Не принято: <b>{refused.length}</b> — строки остались в таблице, исправьте и нажмите «Принять» ещё раз</p>
        <ul className="wr-result-list">
          {refused.map(({ line, row, text }) => <li key={line.acceptance_id ?? row}>
            <span className="wr-result-row">строка {row + 1} · {line.article.trim() || "без артикула"}</span> — {text}{" "}
            <button type="button" className="rg-link" onClick={() => goToRow(row)}>К строке</button>
          </li>)}
        </ul>
      </>}
    </section>;
  }

  const activeLine = placeRow !== null ? lines[placeRow] : undefined;
  // places other rows of this delivery take: the next free number skips them; the same place as this row is no warning
  const activePlace = (activeLine?.place ?? "").trim().toUpperCase();
  const otherPlaces = lines.filter((line, row) => row !== placeRow && !line.accepted && line.place.trim() && line.place.trim().toUpperCase() !== activePlace).map((line) => line.place.trim());
  const hint = usePlaceHint(header.warehouse, activeLine?.place ?? "", otherPlaces);
  const shownKeys = moreColumns ? [...MAIN_KEYS.slice(0, 5), ...MORE_KEYS, "place" as const] : MAIN_KEYS;
  const colSpan = shownKeys.length + (moreColumns ? 1 : 0) + 5;
  const headerField = (key: HeaderKey, label: string, type = "text") => (
    <label>{label}
      <input type={type} value={header[key]} placeholder={key === "purpose" ? DEFAULT_PURPOSE : undefined} onChange={(event) => setHead(key, event.target.value)} />
    </label>
  );
  const pick = (code: string) => { if (placeRow !== null) patchLine(placeRow, (line) => editCell(line, "place", code)); };
  const subtitle = [scanEdo ? "ЭДО" : scanFile ? "скан УПД" : "бумажный УПД", filledCount ? `${filledCount} ${plural(filledCount, ["строка", "строки", "строк"])}` : ""].filter(Boolean).join(" · ");

  return (
    <PageWindow label="Поставка" width={1280} close={() => void requestClose()}>
      <div className="panel wr-window" ref={root}>
        <header className="wr-top">
          <h2>Поставка</h2>
          <span className="wr-top-sub">{subtitle}</span>
          <span className="rg-spacer" />
          {recent.length > 0 && <label className="wr-resume">Продолжить поставку
            <select aria-label="Продолжить поставку" value="" disabled={busy} onChange={(event) => void askResume(event.target.value)}>
              <option value="">— выбрать —</option>
              {recent.map((item) => <option key={item.id} value={item.id}>
                {[item.supplier || "без поставщика", item.upd_number ? `УПД ${item.upd_number}` : "", item.invoice_number ? `счёт ${item.invoice_number}` : "", shortDate(item.created_at)].filter(Boolean).join(" · ")}
              </option>)}
            </select>
          </label>}
          <button type="button" className="icon-button" aria-label="Закрыть" disabled={busy} onClick={() => void requestClose()}>×</button>
        </header>
        <div className="wr-body" ref={bodyBox}>
          {outcome && result()}
          <fieldset className="wr-fields" disabled={busy}>
            <div className="wr-head">
              <label>Склад
                <select aria-label="Склад поставки" value={header.warehouse} onChange={(event) => setHead("warehouse", event.target.value)}>
                  <option value="ЦАР">ЦАР</option><option value="ЖУК">ЖУК</option>
                </select>
              </label>
              <label className="wr-supplier">Поставщик
                <SuggestInput aria-label="Поставщик" options={suppliers} value={header.supplier} onChange={(value) => setHead("supplier", value)} />
              </label>
              <div className="wr-field">
                <label>№ УПД *
                  <input value={header.upd_number} placeholder="или «—», если нет"
                    {...(delivery?.field === "upd_number" ? { "aria-invalid": true, "aria-describedby": "wr-upd-error", className: "rg-bad" } : {})}
                    onChange={(event) => setHead("upd_number", event.target.value)} />
                </label>
                {delivery?.field === "upd_number" && <small className="wr-field-error" id="wr-upd-error">{delivery.text}</small>}
              </div>
              {headerField("upd_date", "Дата УПД", "date")}
              <div className="wr-field wr-scan-field" role="group" aria-label="Скан или файл УПД">
                <span className="wr-field-label">Скан или файл УПД{wantsUpd && !["—", "–", "-"].includes(header.upd_number.trim()) ? " *" : ""}</span>
                <div className={`wr-scan${delivery?.field === "scan" ? " is-bad" : ""}`}>
                  {scanFile
                    ? <span className="wr-scan-file">✓ {scanEdo ? "Файл ЭДО" : "Скан"}: {scanPages.length > 0 ? `${scanPages.length} стр. · ` : ""}<a href={scanFile} target="_blank" rel="noreferrer">открыть</a></span>
                    : <span className="wr-scan-none">не приложен</span>}
                  {canScan && (scanPages.length > 0 ? (
                    <>
                      <button type="button" className="rg-link" disabled={scanning} onClick={() => void scanFromScanner()}>+ Страница</button>
                      <button type="button" className="rg-link" disabled={scanning} onClick={() => void scanFromScanner(true)}>Сканировать заново</button>
                    </>
                  ) : (
                    <button type="button" className="rg-link" disabled={scanning} onClick={() => void scanFromScanner()}>Сканировать</button>
                  ))}
                  <button type="button" className="rg-link" disabled={scanning} onClick={() => fileInput.current?.click()}>{scanning && !scanStatus ? "Разбираем УПД…" : "Файл…"}</button>
                  <input ref={fileInput} type="file" hidden multiple aria-label="Файл УПД" accept=".pdf,.xml,.zip,image/*,application/xml,text/xml,application/zip" {...(phone ? { capture: "environment" as const } : {})}
                    onChange={(event) => { const files = Array.from(event.target.files ?? []); if (files.length) void scan(files); }} />
                </div>
                {delivery?.field === "scan" && <small className="wr-field-error">{delivery.text}</small>}
              </div>
              <label>Категория ГРН для всех строк
                <select aria-label="Категория ГРН для всех строк" value={grn.grn_category ?? "PPM"}
                  onChange={(event) => { setGrn({ grn_category: event.target.value as GrnCategory, grn_context: {}, expiry_required: grn.expiry_required }); }}>
                  {GRN_CATEGORIES.map(([code, name]) => <option key={code} value={code}>{code} · {name.toLocaleLowerCase("ru")}</option>)}
                </select>
              </label>
            </div>
            <details className="wr-more" open={moreFields} onToggle={(event) => setMoreFields((event.target as HTMLDetailsElement).open)}>
              <summary>Ещё поля: счёт, ПРД, ИНН, назначение, проект{moreFilled ? ` · заполнено ${moreFilled}` : ""}</summary>
              <div className="wr-more-grid">
                {headerField("invoice_number", "№ счёта")}
                {headerField("invoice_date", "Дата счёта", "date")}
                {headerField("prd_number", "№ ПРД")}
                {headerField("prd_date", "Дата ПРД", "date")}
                <label>ИНН поставщика
                  <input name="supplier_inn" aria-label="ИНН поставщика" inputMode="numeric" autoComplete="off" spellCheck={false}
                    maxLength={12} value={header.supplier_inn} onChange={(event) => setHead("supplier_inn", event.target.value)} />
                </label>
                {headerField("purpose", "Назначение")}
              </div>
              <div className="wr-more-grn">
                <span className="wr-field-label">{categoryName(grn.grn_category)} · для всех строк</span>
                <GrnFields hideCategory value={grn} onChange={setGrn} />
              </div>
              {canScan && <ScanDeviceLine />}
            </details>
          </fieldset>
          {scanAgent.dialogs(() => void scanFromScanner())}
          {scanStatus || scanError ? (
            <p className={`wr-scan-status${scanError ? " error" : ""}`} role="status">
              {scanError || (scanStatus === "recognising" ? "Распознаю УПД…" : scanStatus === "claimed" ? "Сканирует…" : "Положите УПД на стекло сканера — ждём ПК склада…")}
              {scanStatus ? <> <a href="#" onClick={(event) => { event.preventDefault(); cancelScan(); }}>Отменить</a></> : null}
            </p>
          ) : null}
          {expected && (
            <p className="warning-inline wr-expected" role="status">
              {expected.text}{" "}
              <button type="button" className="primary small" disabled={busy} onClick={() => setInReceiving(expected.delivery)}>Принять в Приёмке</button>
            </p>
          )}
          <div className="wr-table-tools">
            <span className="rg-hint">Место — в первой строке (можно сканером), Enter копирует вниз · серым — по артикулу · Ctrl+V — блок из Excel</span>
            <span className="rg-spacer" />
            <button type="button" className="rg-link" aria-pressed={moreColumns} onClick={() => setMoreColumns((open) => !open)}>
              {moreColumns ? "Меньше колонок" : `Ещё колонки: производитель, партия, назначение, паспорт, ГРН${ownGrnRows ? ` (своя ГРН у ${ownGrnRows})` : ""}`}
            </button>
          </div>
          <div className="rg-scroll wr-scroll">
            <fieldset className="wr-fields" disabled={busy}>
              <table className={`rg-table wr-table${moreColumns ? " is-wide" : ""}`} aria-label="Позиции поставки">
                <thead>
                  <tr>
                    <th className="rg-no wr-stick wr-stick-no">№</th>
                    {shownKeys.map((key) => <th key={key} className={`wr-col-${key}${key === "article" ? " wr-stick wr-stick-article" : ""}`}>{LABEL_OF[key]}</th>)}
                    {moreColumns && <th className="wr-col-grn">Категория ГРН</th>}
                    <th className="wr-col-labels">Этикеток</th>
                    <th className="wr-col-expiry_date">Срок годности</th>
                    <th className="wr-col-status wr-stick wr-stick-status">Проверка</th>
                    <th className="wr-col-del wr-stick wr-stick-del"><span className="visually-hidden-text">Убрать</span></th>
                  </tr>
                </thead>
                <tbody>
                  {lines.map((line, row) => {
                    const state = states[row];
                    const done = line.accepted;
                    return <Fragment key={row}>
                      <tr className={[state.kind === "problem" && !state.header ? "rg-row-bad" : "", done ? "wr-done" : ""].filter(Boolean).join(" ") || undefined}
                        title={lineTitle(line)}>
                        <td className="rg-no wr-stick wr-stick-no">{row + 1}</td>
                        {shownKeys.map((key) => <td key={key} className={`wr-col-${key}${key === "article" ? " wr-stick wr-stick-article" : ""}`}>
                          {done ? <span className="wr-ro" title={key === "name" && line.upd_name ? `${line.name}\nПо УПД: ${line.upd_name}` : line[key]}>{key === "place" ? done.place : line[key]}</span> : control(row, key, line, state)}
                        </td>)}
                        {moreColumns && <td className="wr-col-grn">
                          {done ? <span className="wr-ro">{line.grn_category ?? grn.grn_category}</span>
                            : !isBlankLine(line) && <select aria-label={`Категория ГРН, строка ${row + 1}`} disabled={Boolean(line.unknown || line.stuck)} value={line.grn_category ?? ""}
                              onChange={(event) => patchLine(row, (current) => ({ ...current, grn_category: (event.target.value || null) as GrnCategory | null, grn_context: {}, error: "" }))}>
                              <option value="">как для всех · {grn.grn_category}</option>
                              {GRN_CATEGORIES.map(([code, name]) => <option key={code} value={code}>{code} · {name.toLocaleLowerCase("ru")}</option>)}
                            </select>}
                        </td>}
                        <td className="wr-col-labels">{done ? <span className="wr-ro">{done.labels || "—"}</span> : !isBlankLine(line) && labelsCell(row, line, state)}</td>
                        <td className="wr-col-expiry_date">{done ? <span className="wr-ro">{shortDate(line.expiry_date) || "—"}</span> : control(row, "expiry_date", line, state)}</td>
                        <td className="wr-col-status wr-stick wr-stick-status">{status(row, line, state)}</td>
                        <td className="wr-col-del wr-stick wr-stick-del">
                          {!done && !isBlankLine(line) && !line.unknown && !line.stuck && <button type="button" className="rg-link wr-del" aria-label={`Убрать строку ${row + 1}`} title="Убрать строку"
                            onClick={() => setLines((current) => withTrailingBlank(current.filter((_, index) => index !== row)))}>×</button>}
                        </td>
                      </tr>
                      {!done && line.grn_category && <tr className="wr-sub-row"><td colSpan={colSpan}>
                        <div className="wr-sub">
                          <span className="wr-field-label">Строка {row + 1}: {categoryName(line.grn_category)}</span>
                          <GrnFields hideCategory value={line} onChange={(next) => patchLine(row, (current) => ({ ...current, ...next, error: "" }))} />
                        </div>
                      </td></tr>}
                      {!done && line.learning && <tr className="wr-sub-row"><td colSpan={colSpan}>
                        <div className="wr-sub" aria-live="polite">
                          <span className="tabular">По УПД: {line.original?.invoice_quantity || "не прочитано"} {line.original?.invoice_unit}</span>
                          {line.ruleApplied && <span className="tone-info">Применено правило поставщика</span>}
                          {line.rule?.warning && <span className="warning-inline">{line.rule.warning}</span>}
                          {line.learning.action === "deactivate" && <span>Правило будет отключено при приёмке</span>}
                          <button type="button" className="rg-link wr-tall" disabled={checkingRules.has(line.acceptance_id ?? "") || (!header.supplier_inn && !line.learning.confirm_supplier_name)}
                            onClick={() => void checkRule(row)}>{checkingRules.has(line.acceptance_id ?? "") ? "Проверяем…" : "Проверить правило"}</button>
                          {line.rule?.active && line.learning.action !== "deactivate" && <button type="button" className="rg-link wr-tall"
                            onClick={() => patchLine(row, deactivateLearning)}>Отключить правило</button>}
                          <label className="wr-check"><input type="checkbox" name={`remember_${row}`} aria-label={`Запомнить для этого поставщика, строка ${row + 1}`} disabled={line.original?.learning_eligible === false}
                            checked={line.learning.action === "remember"} onChange={(event) => patchLine(row, (current) => ({ ...current,
                              learning: { ...current.learning!, action: event.target.checked ? "remember" : "none" } }))} />
                            Запомнить для этого поставщика{line.rule ? " (заменить правило)" : ""}</label>
                          {!header.supplier_inn && <label className="wr-check"><input type="checkbox" name={`confirm_supplier_${row}`} aria-label={`Подтвердить поставщика по названию, строка ${row + 1}`}
                            checked={line.learning.confirm_supplier_name} onChange={(event) => {
                              const confirmed = event.target.checked;
                              patchLine(row, (current) => {
                                const restored = confirmed ? current : applyLearning(current, null);
                                return { ...restored, learning: { ...restored.learning!, confirm_supplier_name: confirmed } };
                              });
                            }} />
                            Подтверждаю поставщика по названию «{header.supplier || "не указан"}»</label>}
                          {line.learning.action === "remember" && <>
                            <label className="wr-inline">Количество в УПД<select name={`quantity_basis_${row}`} aria-label={`Основа количества, строка ${row + 1}`}
                              value={line.learning.convert_quantity ? line.learning.quantity_basis : "unchanged"}
                              onChange={(event) => patchLine(row, (current) => ({ ...current, learning: { ...current.learning!,
                                quantity_basis: event.target.value === "packs" ? "packs" : "base",
                                convert_quantity: event.target.value !== "unchanged",
                                pack_size: event.target.value === "unchanged" ? "" : current.learning!.pack_size,
                              } }))}>
                              <option value="unchanged">Не менять количество</option><option value="packs">Упаковки</option><option value="base">Единицы склада</option>
                            </select></label>
                            {line.learning.convert_quantity && <label className="wr-inline">В упаковке, {line.unit || "ед."}
                              <input aria-label={`Размер упаковки, строка ${row + 1}`} inputMode="decimal"
                                name={`pack_size_${row}`} autoComplete="off" className="tabular"
                                placeholder={line.learning.quantity_basis === "packs" ? "Обязательно" : "Необязательно"} value={line.learning.pack_size} onChange={(event) => patchLine(row, (current) => ({ ...current,
                                  learning: { ...current.learning!, pack_size: event.target.value } }))} />
                            </label>}
                          </>}
                        </div>
                      </td></tr>}
                    </Fragment>;
                  })}
                </tbody>
              </table>
            </fieldset>
          </div>
          {placeRow !== null && activeLine && !activeLine.accepted && (activeLine.places.length > 0 || hint.hint || hint.missing) && <div className="wr-place-hint">
            <span className="wr-field-label">Строка {placeRow + 1}, {activeLine.article.trim() || "без артикула"}:</span>
            {activeLine.places.length > 0 && <span>уже лежит:{" "}
              {activeLine.places.map((code) => <button key={code} type="button" className="rg-link" disabled={busy} onMouseDown={(event) => event.preventDefault()} onClick={() => pick(code)}>{code}</button>)}
            </span>}
            <PlaceHint {...hint} place={activeLine.place} onPick={(code) => { if (!busy) pick(code); }} />
          </div>}
          {error && <p className="error-banner" role="alert">{error}</p>}
          {note && <p className="page-sub wr-note" role="status">{note}</p>}
        </div>
        <footer className="wr-foot">
          <span className="wr-count">
            Строк <b>{filledCount}</b>
            {acceptedCount > 0 && <> · принято <b>{acceptedCount}</b></>}
            {" "}· готовы <b>{ready.length}</b>
            {faulty > 0 && <> · с ошибкой <b className="wr-count-bad">{faulty}</b></>}
            {waiting > 0 && <> · ждут {delivery?.field === "scan" ? "скан" : "№"} УПД <b>{waiting}</b></>}
            {places.length > 0 && <> · мест: {places.slice(0, 6).join(", ")}{places.length > 6 ? ` и ещё ${places.length - 6}` : ""}</>}
          </span>
          <span className="rg-spacer" />
          {/* all on stock: the next delivery is the one action; closing is × / Esc (PRINCIPLES §3: no «Закрыть» button) */}
          {finished ? <button type="button" className="primary" onClick={startNext}>Принять ещё поставку</button> : <>
          <button type="button" className="secondary" disabled={busy} onClick={() => void requestClose()}>Отмена</button>
          <button type="button" className="primary" disabled={busy || !ready.length} onClick={() => void acceptReady()}>
            {accepting ? `Принимаем ${accepting.done} из ${accepting.total}…`
              : ready.length ? `Принять ${ready.length} ${plural(ready.length, POSITIONS)} и напечатать ${readyLabels} ${plural(readyLabels, LABELS)}` : "Принять позиции"}
          </button>
          </>}
        </footer>
      </div>
      {ask && <PageWindow label={ask.title} width={560} close={() => setAsk(null)}>
        <div className="panel wr-ask">
          <h2>{ask.title}</h2>
          <p>{ask.text}</p>
          <div className="wr-ask-actions">
            <button type="button" className="secondary" autoFocus onClick={() => setAsk(null)}>Вернуться</button>
            <button type="button" className="danger" onClick={() => { const run = ask.run; setAsk(null); run(); }}>{ask.yes}</button>
          </div>
        </div>
      </PageWindow>}
      {inReceiving && <UpdDeliveryWindow start={inReceiving} onClose={() => setInReceiving(null)}
        onDone={(done) => acceptedInReceiving(done.map((line) => line.id), inReceiving)} />}
    </PageWindow>
  );
}

