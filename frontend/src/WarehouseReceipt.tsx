import "./warehouseReceipt.css";
import { GrnFields } from "./GrnFields";
import { RECEIPT_CATEGORIES, categoryName, type GrnCategory, type GrnInput } from "./grn";
import { Fragment, useEffect, useMemo, useRef, useState, type ClipboardEvent, type KeyboardEvent, type ReactNode } from "react";
import { api, ApiError, failureText, receivingApi, warehouseApi, type WarehouseLot, type WarehouseRackLayout, type WarehouseReceiptAccept, type WarehouseReceipt as ReceiptDoc, type WarehouseReceiptScan, type WarehouseScanJob, type WarehouseReceiptRule } from "./api";
import { knownUnit, plural, UNIT_CHOICES } from "./format";
import { formatServerClock, formatServerMoment, shopNow } from "./serverTime";
import { CloseDeliveryWindow, closeDeliveryApi } from "./CloseDeliveryWindow";
import { ConfirmQuantity } from "./ConfirmQuantity";
import { labelsApi } from "./LabelPrint";
import { PageWindow } from "./PageWindow";
import { UpdDeliveryWindow, pluralLines, type UpdDelivery } from "./ReceivingDelivery";
import { expectedBanner } from "./receivingByUpdLogic";
import { ScanDeviceLine, useScanAgent } from "./ScanAgent";
import { useCanAct, useCanScan } from "./rights";
import { NewReading, ReplaceQuestion, ScanReadingLines, keepUnanswered, fromSheet, offerOf, readingPrint, rereadResult, rowsPrint, rowsWord, scanTrouble, useScanReread, wholeReading, type ReadScan } from "./scanReread";
import { sheetsRefusal, unglued, type LostScan } from "./useUpdScan";
import { HandKey } from "./VnaHandKey";
import { SuggestInput } from "./SuggestInput";
import { hasColorWord } from "./wireColors";
import { BUSY_TITLE, PlaceHint, usePlaceHint } from "./WarehousePlaceHint";

import {
  GRID_COLUMNS, LABELS_MAX, colorRefusal, confirmColor, doubtColor, MAIN_KEYS, placeCode, MORE_KEYS, RECEIPT_LIMIT, acceptanceId, applyHints, articleLooksLikeName, cellBad, copyPlaceDown, deliveryProblem, duplicateOf, earlierLines, twinWhere, joinHeader,
  isEmptyLine, markAsRead, rereadRule, listedType, applyLearning, deactivateLearning, applyReceiptPaste, applyScan, buildAccept, editCell, rowState, withGrn,
  DEFAULT_PURPOSE, emptyHeader, emptyLine, fillFromLot, headerChanged, headerFields, headerFromReceipt, isBlankLine, lineFromLot,
  labelCount, lineFromLot as lotLine, lineTitle, ruleWords, takeOffer, loadUnresolved, mergeHeader, refreshDoubts, refusalCells, saveUnresolved, unresolvedReceipts, unresolvedRows, shortDate, splitArticleCell, withTrailingBlank,
  type HeaderKey, type LineKey, type ReceiptHeader, type ReceiptLine, type RowState,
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
/** The document fields of the header: an old-balance (OLD) delivery goes up without them. */
const DOC_KEYS = ["upd_number", "upd_date", "invoice_number", "invoice_date", "prd_number", "prd_date"] as const;

/** A model reads a УПД page in 8–100 s, its fallback longer: the answer is waited for up to 4 minutes. */
const RECOGNISE_WAIT_MS = 240_000;
/** Almost every delivery is bought production material (walk 09.12): the category every row takes unless it has its own. */
const DEFAULT_GRN: GrnInput = { grn_category: "PPM", grn_context: {}, expiry_required: false };
const NOTHING_LAID = { print: "", rows: rowsPrint([]) };
const EXPECTED_409 = "Позиция ожидается в Приёмке:";
const POSITIONS = ["позицию", "позиции", "позиций"] as const;
const LABELS = ["этикетку", "этикетки", "этикеток"] as const;
const NOT_FOUND_RULE = "правило не найдено";
const LABEL_OF: Record<LineKey, string> = Object.fromEntries(GRID_COLUMNS.map((column) => [column.key, column.label])) as Record<LineKey, string>;

/** A printer drawn in the text colour (no emoji on buttons). */
function PrinterIcon() {
  return <svg className="wr-icon" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" focusable="false">
    <path d="M4 2h8v3H4zM2 6h12a1 1 0 0 1 1 1v5h-3v2H4v-2H1V7a1 1 0 0 1 1-1zm3 5v2h6v-2z" fill="currentColor" />
  </svg>;
}

/** The scan stopped before its answer: the storekeeper cancelled, or it did not come in time. */
class ScanStopped extends Error {}

/** What «Прочитать заново» brought and did not lay by itself. */
type Fresh = { answer: ReadScan; text: string; tone: "ok" | "warn"; offer: boolean; ending?: string };
/** An ERP confirmation; `tone` «primary» — a conscious repeat (print again, accept again), not a dangerous act. */
type Ask = { title: string; text: string; yes: string; run: () => void; tone?: "primary" };

/** «14:32» — when this window sent a row's labels to print. */
const clock = () => formatServerClock(shopNow());
/** The row's labels went to print (from this window, or queued with the accept). */
const printedOf = (accepted: NonNullable<ReceiptLine["accepted"]>) => Boolean(accepted.printedAt) || accepted.labels > 0;
const lineWords = (line: ReceiptLine) => [line.quantity.trim(), line.unit.trim(), line.article.trim()].filter(Boolean).join(" ");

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
  const [resumeOpen, setResumeOpen] = useState(false);
  const resumeBox = useRef<HTMLDivElement>(null);
  const [closing, setClosing] = useState<{ id: string; title: string; warning: string } | null>(null);
  // the lots of the other (closed) deliveries of this УПД: a typed row equal to one of them is asked about, not accepted twice
  const earlierRef = useRef<ReceiptLine[]>([]);
  // does the server say the shown delivery still has scan lines not on stock (only then it can be closed)
  const [unfinished, setUnfinished] = useState(false);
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
  // the layout did not load: places are checked by their form only here (the server still checks them) — said once
  const [layoutFailed, setLayoutFailed] = useState(false);
  // asking the server about rows with an unknown outcome (before closing / switching the delivery)
  const [checking, setChecking] = useState(false);
  // rows whose «Принять» is queued or on its way (by acceptance id): locked until the answer; and rows printing labels
  const [inFlight, setInFlight] = useState<ReadonlySet<string>>(() => new Set());
  const [printing, setPrinting] = useState<ReadonlySet<string>>(() => new Set());
  // the delivery-wide line under «Категория ГРН для всех строк» (owner 10.12): what the scan said about the lines
  const [scanNote, setScanNote] = useState("");
  const [scanWarnings, setScanWarnings] = useState<string[]>([]); // над таблицей, каждое своей строкой
  /** One «Принять» at a time: the delivery is created by the first one, every next row joins it (never a second one). */
  const chain = useRef<Promise<void>>(Promise.resolve());
  /** The delivery as the queue sees it NOW: a queued «Принять» reads it when it runs, not from the render it was clicked
   *  in (a second click before the create answered made a second delivery for one УПД). */
  const receiptRef = useRef<ReceiptDoc | null>(null);
  /** Bumped when the window switches delivery under a queue (an open one of this УПД found, «Продолжить», «Принять ещё
   *  поставку»): «Принять» clicks queued before it do not run — the storekeeper sees the rows first. */
  const epoch = useRef(0);
  const scanPagesRef = useRef<string[]>([]);
  // How many lines of the merged answer the form already has: «+ Страница» adds only the next sheet's lines, the
  // merged answer repeats the earlier ones (26.10: the second sheet came back as 7 doubles + 1 new line).
  const scanLinesRef = useRef(0);
  const scanJobId = useRef<string | null>(null);
  /** One reading at a time: a new one, another delivery and the closed window make the answers of the earlier one nobody's
   *  (taken at the START of a read, asked before every apply); «Отменить» stops the run but its file stays known. */
  const scanRun = useRef(0);
  const scanStopped = useRef(0);
  const scanAlive = (run: number) => scanRun.current === run && scanStopped.current !== run;
  const beginScan = () => { scanRun.current += 1; return scanRun.current; };
  useEffect(() => () => { scanRun.current += 1; deliveryRun.current += 1; }, []);
  const scanAgent = useScanAgent(warehouseApi.startScanJob);
  const canScan = useCanScan();
  // whoever enters the delivery by hand may have its scan read again
  const canReread = useCanAct("warehouse");
  const reread = useScanReread(warehouseApi.scanJob);
  // why the reading of the attached scan is not whole; a stored file whose reading did not arrive
  const [trouble, setTrouble] = useState({ file: "", text: "" });
  const [lost, setLost] = useState<LostScan | null>(null);
  /** How many rows the readings of the attached document laid, and what they put in the header: `rereadRule`. */
  const laidRef = useRef(0);
  /** The reading that lies in the table (`readingPrint`), and its rows; null — the table holds no one reading: the stored
   *  one may be another (it was read again and left beside, or read in «Приёмка»). */
  const tableReading = useRef<{ print: string; rows: string } | null>(NOTHING_LAID);
  const scanHeaderRef = useRef<Partial<ReceiptHeader>>({});
  /** The last «Прочитать заново» that did not go into the table: shown beside it. `offer` — it may take the place of the
   *  rows after a yes, for as long as nobody touches them. */
  const [fresh, setFresh] = useState<Fresh | null>(null);
  /** Bumped when the window goes to another delivery; the deliveries (and scans) of which something went to «Принять» in
   *  «Приёмка» — remembered while the window lives: a new reading never lays them again. */
  const deliveryRun = useRef(0);
  const receivedRef = useRef(new Set<number | string>());
  const expectedRun = useRef(0);
  const [checkingRules, setCheckingRules] = useState<Set<string>>(() => new Set());
  // The scanned УПД matches lines awaited in «Приёмка»: they are accepted there (ВК, ГРН, закрытие заказа), not here.
  const [expected, setExpected] = useState<{ delivery: UpdDelivery; text: string } | null>(null);
  const [inReceiving, setInReceiving] = useState<UpdDelivery | null>(null);
  const inReceivingRef = useRef(inReceiving);
  inReceivingRef.current = inReceiving;
  const root = useRef<HTMLDivElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const pendingFocus = useRef<{ row: number; key: LineKey } | null>(null);
  const timers = useRef(new Map<number, number>());
  const headerRef = useRef(header);
  headerRef.current = header;
  const linesRef = useRef(lines);
  linesRef.current = lines;
  const scanFileRef = useRef(scanFile);
  scanFileRef.current = scanFile;
  const busy = accepting !== null;
  const phone = typeof window.matchMedia === "function" && window.matchMedia("(pointer: coarse)").matches;

  useEffect(() => {
    let cancelled = false;
    void warehouseApi.receipts(20).then(({ receipts }) => { if (!cancelled) setRecent(receipts); }).catch(() => undefined);
    return () => { cancelled = true; };
  }, []);
  // the server says whether the shown delivery still has scan lines not on stock (the window never knows lines it did not load)
  const acceptedHere = lines.filter((line) => line.accepted).length;
  useEffect(() => {
    if (!receipt) { setUnfinished(false); return; }
    let live = true;
    closeDeliveryApi.unaccepted(receipt.id).then((state) => { if (live) setUnfinished(state.finished !== true); }, () => { if (live) setUnfinished(false); });
    return () => { live = false; };
  }, [receipt?.id, acceptedHere]);
  // the list of deliveries to continue closes on Esc and on a click outside it
  useEffect(() => {
    if (!resumeOpen) return;
    const close = (event: Event) => {
      if (event instanceof KeyboardEvent) { if (event.key === "Escape") { event.stopPropagation(); setResumeOpen(false); } return; }
      if (resumeBox.current && event.target instanceof Node && !resumeBox.current.contains(event.target)) setResumeOpen(false);
    };
    document.addEventListener("keydown", close, true);
    document.addEventListener("mousedown", close);
    return () => { document.removeEventListener("keydown", close, true); document.removeEventListener("mousedown", close); };
  }, [resumeOpen]);
  useEffect(() => () => timers.current.forEach((timer) => window.clearTimeout(timer)), []);
  // rows whose lot may be on stock outlive the window (close, F5) until the server says what happened to them
  useEffect(() => { if (receipt) saveUnresolved(receipt.id, lines); }, [receipt, lines]);
  // F5 / closing the tab asks while a typed row is not on stock (nothing of it is saved) or its outcome is unknown
  const leaveGuard = lines.some((line) => !line.accepted && !isBlankLine(line));
  useEffect(() => {
    if (!leaveGuard) return undefined;
    const guard = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", guard);
    return () => window.removeEventListener("beforeunload", guard);
  }, [leaveGuard]);
  // the window opens on a delivery that still has such rows: it is continued and the rows are asked about first
  useEffect(() => {
    const [left] = unresolvedReceipts();
    if (left) void resume(left);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    let cancelled = false;
    void warehouseApi.rackLayout().then(({ layout: loaded }) => { if (!cancelled) setLayout(loaded); })
      .catch(() => { if (!cancelled) setLayoutFailed(true); });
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
  const knownArticles = useMemo(() => new Map([...knownByArticle.values()].map((lot) => [lot.article.trim(), hasColorWord(lot.name) ? "" : lot.name])), [knownByArticle]);
  const suppliers = useMemo(() => {
    const names = [...recent.map((item) => item.supplier), ...knownLots.map((lot) => lot.receipt?.supplier ?? "")];
    return [...new Set(names.map((name) => name.trim()).filter(Boolean))];
  }, [recent, knownLots]);

  // a delivery that already holds a document (saved УПД № / scan) cannot take old balances: the server refuses, the hint says why
  const savedDoc = receipt ? (receipt.scan_file ? "скан" : ["—", "–", "-"].includes((receipt.upd_number ?? "").trim()) ? "" : (receipt.upd_number ?? "").trim()) : "";
  const oldOnly = !savedDoc && grn.grn_category === "OLD" && lines.every((line) => isBlankLine(line) || line.accepted || withGrn(line, grn).grn_category === "OLD");
  // the rows are judged without the document fields of an old-balance delivery (typed values stay in `header` for a switch back)
  const judged = oldOnly ? { ...header, ...Object.fromEntries(DOC_KEYS.map((key) => [key, ""])) } as ReceiptHeader : header;
  const judgedScan = oldOnly ? "" : scanFile;
  const states: RowState[] = lines.map((line) => rowState(line, typeChoices, judged, judgedScan, grn, layout));
  const ready = lines.filter((_, row) => states[row].kind === "ready");
  // accepted rows whose labels were not printed yet (the accept no longer prints, owner 10.12)
  const unprinted = lines.filter((line) => line.accepted && !printedOf(line.accepted) && !printing.has(line.accepted.lotId));
  const unprintedLabels = unprinted.reduce((sum, line) => sum + (labelCount(line) ?? 0), 0);
  // the УПД header is the delivery's: fixed once a row of it is on stock (later edits — «Продолжить поставку»)
  const headerLocked = lines.some((line) => line.accepted) || Boolean(receipt?.lots_count);
  const colours = states.filter((state) => state.kind === "problem" && state.problem.color).length; // questions, not errors
  const faulty = states.filter((state) => state.kind === "problem" && !state.header && !state.problem.color).length;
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
  // every typed row is an old balance (OLD): such stock has no document — the УПД fields wait, typed values stay in the form
  const docOff = headerLocked || oldOnly;
  const NO_DOCS = "у старых остатков документов нет";
  const oldRef = useRef(false);
  oldRef.current = oldOnly;
  const ownGrnRows = lines.filter((line) => !line.accepted && line.grn_category).length;
  const moreFilled = (["invoice_number", "invoice_date", "prd_number", "prd_date", "supplier_inn", "purpose"] as const).filter((key) => header[key].trim()).length;

  useEffect(() => {
    const target = pendingFocus.current;
    if (!target) return;
    const element = cell(target.row, target.key);
    if (element) {
      pendingFocus.current = null;
      element.focus();
      if (element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement) element.select();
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
  /** A row that may be on stock or is being sent: its cells wait. */
  const rowLocked = (line: ReceiptLine) => Boolean(line.unknown || line.stuck || inFlight.has(line.acceptance_id ?? ""));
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
    patchLine(row, (current) => ({ ...current, ruleNote: "" }));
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
        ? { ...applyLearning(current, result.learning), ruleNote: result.learning ? "" : NOT_FOUND_RULE }
        : current);
    } catch (reason) {
      patchLine(row, (current) => current.acceptance_id === id
        ? { ...current, ruleNote: reason instanceof Error ? reason.message : "Не удалось проверить правило" } : current);
    } finally {
      setCheckingRules((current) => { const next = new Set(current); next.delete(id); return next; });
    }
  }

  /** Article lookup: a known lot at once, the catalog after 250 ms. Fills EMPTY cells only. `document` — the row's УПД name:
   *  two colours of a wire are two rows of one article, an answer goes only to the row it was asked for. */
  function lookup(row: number, article: string, document: string) {
    const text = article.trim();
    window.clearTimeout(timers.current.get(row));
    timers.current.delete(row);
    if (!text) return;
    const same = (line: ReceiptLine) => !line.accepted && norm(line.article) === norm(text) && line.upd_name === document;
    const known = knownByArticle.get(norm(text));
    if (known) {
      patchLine(row, (line) => same(line)
        ? fillFromLot(line, known)
        : line);
    }
    timers.current.set(row, window.setTimeout(() => {
      const { supplier, invoice_number, warehouse } = headerRef.current;
      void warehouseApi.articleInfo(text, { supplier, invoice_number, warehouse, document }).then((hints) => {
        patchLine(row, (line) => same(line) ? applyHints(line, hints) : line);
      }).catch(() => undefined);
    }, 250));
  }

  function setCell(row: number, key: LineKey, value: string) {
    patchLine(row, (line) => ({ ...editCell(line, key, value), expected_conflict: false, confirm_duplicate: false }));
    if (key === "article") {
      patchLine(row, (line) => ({ ...line, places: [], expected: "", confirm_expected: false }));
      lookup(row, value, lines[row]?.upd_name ?? "");
    }
  }

  /** «XHP-4@JST» typed into Артикул: on leaving the cell it becomes «XHP-4», «JST» goes into an empty Производитель. */
  function splitArticle(row: number) {
    const line = lines[row];
    if (!line) return;
    const next = splitArticleCell(line);
    if (next === line) return;
    patchLine(row, splitArticleCell);
    lookup(row, next.article, next.upd_name);
  }

  function move(row: number, key: LineKey | "labels", delta: number) {
    const next = row + delta;
    if (next < 0 || next >= lines.length) return;
    const element = cell(next, key);
    element?.focus();
    if (element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement) element.select();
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
      lookup(row, next.article, next.upd_name);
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
      if (line !== lines[index] && !line.accepted && line.article.trim()) lookup(index, line.article, line.upd_name);
    });
  }

  function setScanPages(pages: string[]) {
    scanPagesRef.current = pages;
    if (!pages.length) scanLinesRef.current = 0;
    setScanPagesState(pages);
  }

  /** A sheet (or several) came: the first one is the scan itself, the next ones are glued to the earlier pages into
   *  ONE PDF by the server, and the merged document's answer is what fills the form. */
  async function takePages(results: ReadScan[], run: number) {
    setScanEdo(false);
    const pages = [...scanPagesRef.current, ...results.map((result) => result.scan_file)];
    if (pages.length < 2) {
      setScanPages(pages);
      if (results[0].foreign && !results[0].settled) { putAside(results[0]); return; }
      applyScanResult(results[0]);
      scanLinesRef.current = (results[0].lines ?? []).length;
      if (!results[0].settled) checkExpected(results[0], pages.length, false);
      return;
    }
    const merged = await glue(pages, results, run);
    setScanPages(pages);
    if (merged.foreign && !merged.settled) { putAside(merged); return; }
    const all = merged.lines ?? [];
    const known = Math.min(scanLinesRef.current, all.length);
    linesRef.current = refreshDoubts(linesRef.current, all.slice(0, known));
    applyScanResult({ ...merged, lines: all.slice(known) }, merged);
    scanLinesRef.current = all.length;
    if (merged.settled) return;
    // an earlier reading stands beside the table: now it is the whole document's; the question about a sheet is answered
    setFresh((shown) => shown && !shown.answer.foreign ? { answer: merged, text: `Прочитаны все листы: ${rowsWord(all.length)}`, tone: "ok", offer: false,
      ending: "В таблицу добавлены только строки нового листа — остальные сверьте с чтением" } : null);
    checkExpected(merged, pages.length, false);
  }

  /** A sheet of the document is no УПД: the file is attached, nothing of the reading goes into the header or the rows — it
   *  stands beside as a question, whatever way the document came in. */
  function putAside(answer: ReadScan) {
    scanFileRef.current = answer.scan_file;
    setScanFile(answer.scan_file);
    setTrouble({ file: answer.scan_file, text: scanTrouble(answer) });
    setScanNote("");
    setFresh({ answer, text: "", tone: "warn", offer: false });
  }

  /** «Внести всё»: what would have been laid without the question, by the rule of any reading: into an empty table at once, in
   *  place of untouched rows after a yes. */
  function placeWhole(answer: ReadScan) {
    const rule = ruleNow();
    if (scanFileRef.current !== answer.scan_file || rule === "keep") return;
    if (rule === "ask") { setFresh((shown) => shown && { ...shown, offer: true }); return; }
    setFresh(null);
    layReading(wholeReading(answer));
  }

  /** The sheets as one document, read. It failing, the last sheet stays known with its reading: «Прочитать заново» glues
   *  it once more. */
  async function glue(pages: string[], results: ReadScan[], run: number): Promise<ReadScan> {
    try {
      return await answerOf(await warehouseApi.mergeScans(pages), run, { before: [], pages });
    } catch (reason) {
      if (scanRun.current === run) setLost((known) => (known?.pages ? known : unglued(results)));
      throw reason;
    }
  }

  /** Something of this delivery is, or may be, on stock: accepted here, sent from «Приёмка», or it was started earlier
   *  and what became of it there is not known. */
  const delivered = () => Boolean(receiptRef.current || inReceivingRef.current)
    || receivedRef.current.has(deliveryRun.current) || receivedRef.current.has(scanFileRef.current);
  const ruleNow = () => rereadRule(linesRef.current, laidRef.current, delivered());

  /** «Прочитать заново»: the lost file, else the attached scan. The new reading never changes the rows by itself: an
   *  empty table takes it as a first reading, untouched rows are replaced whole after a yes, else it is shown beside. */
  async function rereadScan() {
    const target = lost;
    const file = target?.file ?? scanFileRef.current;
    const delivery = deliveryRun.current;
    const scanAtPress = scanFileRef.current;
    let whole: ReadScan | undefined = target?.read;
    let earlier = false;
    if (!whole) {
      const done = await reread.read(file);
      if (!done || deliveryRun.current !== delivery || scanFileRef.current !== scanAtPress) return;
      whole = done.answer;
      earlier = done.earlier;
      if (whole.settled) { reread.say({ file, ...rereadResult(whole, earlier) }); return; }
    }
    setScanError("");
    let pages = target?.pages ?? scanPagesRef.current;
    if (target && !target.pages) {
      const sheets = [...target.before, whole];
      pages = [...pages, ...sheets.map((sheet) => sheet.scan_file)];
      if (pages.length > 1) {
        const run = beginScan();
        setScanning(true);
        try {
          whole = await glue(pages, sheets, run);
        } catch (reason) {
          scanFailed(reason, "Не удалось разобрать УПД", run);
          return;
        } finally {
          scanEnded(run);
        }
      }
    }
    const answer = whole;
    setLost(null);
    if (target) { setScanEdo(false); setScanPages(pages); }
    scanFileRef.current = answer.scan_file;
    setScanFile(answer.scan_file);
    const said = rereadResult(answer, earlier, linesRef.current.filter((line) => !isEmptyLine(line)).length);
    if (answer.settled) { reread.say({ file: answer.scan_file, ...said }); return; }
    if (answer.foreign) { putAside(answer); return; }
    const rule = ruleNow();
    const rows = (answer.lines ?? []).length;
    setFresh(null);
    if (rule === "lay") { layReading(answer); reread.say({ file: answer.scan_file, ...said }); return; }
    setTrouble({ file: answer.scan_file, text: scanTrouble(answer) });
    scanLinesRef.current = rows; // «+ Страница» adds the next sheet's rows only
    // the stored reading stayed, and the untouched table is filled from that very one: there is nothing to show
    if (rule === "ask" && answer.reread?.shown === "old" && readingPrint(answer) === tableReading.current?.print) reread.say({ file: answer.scan_file, ...said });
    else setFresh({ answer, ...said, offer: rows > 0 });
  }

  /** The reading goes into a table without rows, exactly as a first one; what an earlier reading put in the header and
   *  nobody changed gives way to it. */
  function layReading(answer: ReadScan) {
    const found = applyScan(emptyHeader(), [], { ...answer, lines: [] }).header;
    const header = { ...headerRef.current };
    for (const [key, value] of Object.entries(scanHeaderRef.current) as Array<[HeaderKey, string]>) {
      // the ИНН belongs to the supplier: it goes with him
      if (header[key] === value && (found[key].trim() || (key === "supplier_inn" && found.supplier.trim()))) header[key] = "";
    }
    headerRef.current = header;
    applyScanResult(answer);
    scanLinesRef.current = (answer.lines ?? []).length;
    checkExpected(answer, Math.max(1, scanPagesRef.current.length), false);
  }

  /** «Заменить»: ALL rows go, the new reading is laid. A row touched since the question — nothing is replaced. */
  function replaceRows({ answer, text, tone }: Fresh) {
    if (ruleNow() !== "ask" || scanFileRef.current !== answer.scan_file) { setFresh((shown) => shown && { ...shown, offer: false }); return; }
    timers.current.forEach((timer) => window.clearTimeout(timer));
    timers.current.clear();
    linesRef.current = [emptyLine()];
    noneLaid();
    setPlaceRow(null);
    setFresh(null);
    layReading(wholeReading(answer));
    if (text) reread.say({ file: answer.scan_file, text, tone });
  }

  /** «Эти позиции ожидаются в Приёмке»: the whole document laid over the waiting list (a storekeeper without the
   *  «Приёмка» right gets 403 — no banner; the double-count guard of «Принять» still holds). */
  function checkExpected(answer: WarehouseReceiptScan, pages: number, edo: boolean) {
    setExpected(null);
    expectedRun.current += 1;
    const run = expectedRun.current;
    void receivingApi.updProposal(answer, { warehouse: headerRef.current.warehouse }).then((proposal) => {
      const text = expectedBanner(proposal);
      if (text && expectedRun.current === run) setExpected({ delivery: { scan: answer, proposal, pages, edo }, text });
    }).catch(() => undefined);
  }

  /** «Принять» of the «Приёмка» window went out: from now on something of this delivery may be on stock there. */
  function sentInReceiving(delivery: UpdDelivery) {
    for (const key of [deliveryRun.current, scanFileRef.current, delivery.scan.scan_file]) if (key !== "") receivedRef.current.add(key);
  }

  /** Accepted in «Приёмка»: the grid rows of those УПД rows leave the form, so nothing is counted twice. `current` — what
   *  that window accepted by: it may have read the scan again since it was opened from `start`. */
  function acceptedInReceiving(accepted: string[], start: UpdDelivery, current: UpdDelivery) {
    const taken = new Set(accepted);
    const names = new Set([start, current].flatMap((delivery) => delivery.proposal.rows).filter((row) => row.lines.some((id) => taken.has(id)))
      .map((row) => norm(row.upd_name || row.name)).filter(Boolean));
    // a row whose answer did not arrive may be on stock here already: it stays to be resent
    const stays = (line: ReceiptLine) => Boolean(line.accepted || line.unknown) || !names.has(norm(line.upd_name || line.name));
    const removed = linesRef.current.filter((line) => !stays(line)).length;
    setLines((shown) => withTrailingBlank(shown.filter(stays)));
    setExpected(null);
    setNote(`Принято в Приёмке: ${pluralLines(accepted.length)} — ${removed >= accepted.length ? "их строки убраны из таблицы"
      : `строк убрано из таблицы: ${removed}. Сверьте оставшиеся, чтобы не принять второй раз`}`);
  }

  /** The answer of a done job: the server reads the УПД after the scan is in, «Распознаю УПД…» meanwhile. A stored file
   *  whose answer did not come is remembered — «Прочитать заново» reads it (`ahead` — what it was part of; null — an ЭДО file, no scan). */
  async function answerOf(first: WarehouseScanJob, run: number, ahead: Omit<LostScan, "file"> | null = { before: [] }): Promise<WarehouseReceiptScan> {
    let current = first;
    const deadline = Date.now() + RECOGNISE_WAIT_MS;
    try {
      for (;;) {
        if (!scanAlive(run)) throw new ScanStopped("");
        if (current.result) return current.result;
        if (current.status === "failed") throw new Error(current.error || "Не удалось распознать УПД");
        setScanStatus("recognising");
        if (Date.now() >= deadline) {
          if (current.scan_file) { setScanFile(current.scan_file); if (!ahead) setScanEdo(true); }
          throw new ScanStopped("УПД не распознан за 4 мин — заполните вручную, скан прикреплён");
        }
        await new Promise((resolve) => window.setTimeout(resolve, SCAN_POLL_MS));
        if (!scanAlive(run)) throw new ScanStopped("");
        current = await warehouseApi.scanJob(current.id);
      }
    } catch (reason) {
      if (ahead) keepUnanswered(current);
      if (ahead && current.scan_file && scanRun.current === run) setLost({ file: current.scan_file, ...ahead });
      throw reason;
    }
  }

  function scanFailed(reason: unknown, fallback: string, run: number) {
    if (scanAlive(run)) setScanError(reason instanceof Error && reason.message ? reason.message : fallback);
  }

  function scanEnded(run: number) {
    if (scanRun.current !== run) return;
    setScanStatus("");
    setScanning(false);
  }

  /** The answer comes seconds after the upload: it is laid over the table AS IT IS NOW (refs), never over the one of the
   *  upload's render — rows typed meanwhile stay, the recognised rows go into untouched rows and below (re-walk 10.12:
   *  rows typed in the first seconds were erased). */
  function applyScanResult(result: ReadScan, whole: ReadScan = result) {
    scanFileRef.current = result.scan_file;
    setScanFile(result.scan_file);
    // the delivery of this scan is being accepted or is closed: nothing of the reading goes into the form
    if (whole.settled) { reread.say({ file: result.scan_file, ...rereadResult(whole, false) }); return; }
    const before = linesRef.current;
    const next = applyScan(headerRef.current, before, result);
    for (const key of Object.keys(next.header) as HeaderKey[]) {
      if (!headerRef.current[key].trim() && next.header[key].trim()) scanHeaderRef.current[key] = next.header[key];
    }
    headerRef.current = next.header;
    const marked = markAsRead(before, next.lines);
    const laying = result.lines ?? [];
    const earlier = (whole.lines ?? []).slice(0, (whole.lines ?? []).length - laying.length);
    tableReading.current = marked.laid === laying.length && tableReading.current?.rows === rowsPrint(earlier)
      ? { print: readingPrint(whole), rows: rowsPrint(whole.lines) } : null;
    laidRef.current += marked.laid;
    linesRef.current = withTrailingBlank(marked.lines);
    setHeader(next.header);
    setLines(linesRef.current);
    const why = scanTrouble(whole);
    setTrouble({ file: result.scan_file, text: why });
    setScanNote(why ? "" : result.note || `Распознано строк: ${next.added}`);
    setScanWarnings([result.missing, result.remark].flatMap((text) => text ? [text] : []));
    next.lines.forEach((line, index) => { if (line !== before[index] && line.article.trim()) lookup(index, line.article, line.upd_name); });
  }

  function noneLaid() {
    laidRef.current = 0;
    tableReading.current = NOTHING_LAID;
  }

  /** A new scan is taken: what was said of the earlier one leaves the screen. With no pages it starts another document:
   *  rows of the earlier one are not its own, so a reading of it never takes their place. The next sheet of the same
   *  document leaves the reading beside the table where it is — to compare with, no more to replace rows by. */
  function forgetReading() {
    const next = scanPagesRef.current.length > 0;
    if (!next) noneLaid();
    reread.stop();
    setFresh((shown) => (next && shown ? { ...shown, offer: false } : null));
    setLost(null);
    setTrouble({ file: "", text: "" });
  }

  async function scan(files: File[]) {
    const refusal = files.some(isEdoFile) ? "" : sheetsRefusal(scanPagesRef.current.length, files.length);
    if (refusal) { setScanError(refusal); if (fileInput.current) fileInput.current.value = ""; return; }
    const run = beginScan();
    forgetReading();
    setScanning(true);
    setError("");
    setScanError("");
    try {
      if (files.some(isEdoFile)) {
        // ЭДО-файл (XML / ZIP из Диадока) — целый документ: он заменяет страницы скана, а не склеивается с ними.
        if (files.length > 1) throw new Error("Файл ЭДО — целый документ: выберите один файл");
        const result = await answerOf(await warehouseApi.scanReceipt(files[0]), run, null);
        setScanPages([]);
        noneLaid();
        setFresh(null);
        setScanEdo(true);
        applyScanResult(result);
        checkExpected(result, 1, true);
        return;
      }
      const results: WarehouseReceiptScan[] = [];
      for (const file of files) results.push(await answerOf(await warehouseApi.scanReceipt(file), run, { before: [...results] }));
      await takePages(results, run);
    } catch (reason) {
      scanFailed(reason, "Не удалось разобрать УПД", run);
    } finally {
      scanEnded(run);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  /** «Сканировать»: задание уходит на ПК склада, ответ опрашиваем каждые 1,5 с, не дольше 130 с. */
  async function scanFromScanner(again = false) {
    const refusal = again ? "" : sheetsRefusal(scanPagesRef.current.length, 1);
    if (refusal) { setScanError(refusal); return; }
    const run = beginScan();
    if (again) { setScanPages([]); setScanWarnings([]); setScanFile(""); setScanEdo(false); expectedRun.current += 1; setExpected(null); scanHeaderRef.current = {}; }
    forgetReading();
    setScanning(true);
    setError("");
    setScanError("");
    setScanStatus("pending");
    scanJobId.current = null;
    try {
      const job = await scanAgent.begin();
      if (!job) return; // нет агента / нужно выбрать ПК: открыто окно
      if (!scanAlive(run)) { void warehouseApi.cancelScanJob(job.id).catch(() => undefined); return; }
      scanJobId.current = job.id;
      const deadline = Date.now() + SCAN_WAIT_MS;
      let current = job;
      for (;;) {
        if (!scanAlive(run)) return;
        if (current.status === "done") { await takePages([await answerOf(current, run)], run); return; }
        if (current.status === "failed") { setScanError(current.error || "Сканер не ответил"); return; }
        setScanStatus(current.status === "claimed" ? "claimed" : "pending");
        if (Date.now() >= deadline) {
          setScanError("ПК склада не ответил за 130 с. Проверьте, что он включён и агент запущен");
          void warehouseApi.cancelScanJob(job.id).catch(() => undefined);
          return;
        }
        await new Promise((resolve) => window.setTimeout(resolve, SCAN_POLL_MS));
        if (!scanAlive(run)) return;
        current = await warehouseApi.scanJob(job.id);
      }
    } catch (reason) {
      scanFailed(reason, "Не удалось отсканировать УПД", run);
    } finally {
      if (scanRun.current === run) scanJobId.current = null;
      scanEnded(run);
    }
  }

  function cancelScan() {
    scanStopped.current = scanRun.current;
    const id = scanJobId.current;
    if (id) void warehouseApi.cancelScanJob(id).catch(() => undefined);
    setScanStatus("");
    setScanning(false);
  }

  /** The window goes to another delivery: a scan or a reading on its way, and what they said, stay with the earlier one. */
  function leaveScan() {
    if (scanJobId.current) cancelScan();
    scanRun.current += 1;
    deliveryRun.current += 1;
    expectedRun.current += 1;
    forgetReading();
    setFresh(null);
    noneLaid();
    scanHeaderRef.current = {};
    setScanStatus("");
    setScanning(false);
    setScanError("");
    setExpected(null);
  }

  function setReceiptDoc(doc: ReceiptDoc | null) {
    receiptRef.current = doc;
    setReceipt(doc);
  }

  async function resume(id: string) {
    setError("");
    try {
      const loaded = await warehouseApi.receipt(id);
      const { receipt: saved, lots } = loaded;
      earlierRef.current = earlierLines((loaded as { earlier?: unknown }).earlier);
      // rows of this delivery whose lot may be on stock come back locked, as they went, and are asked about at once
      const restored = loadUnresolved(id);
      epoch.current += 1;
      leaveScan();
      setReceiptDoc(saved);
      setHeader(headerFromReceipt(saved));
      scanFileRef.current = saved.scan_file ?? "";
      setScanFile(saved.scan_file ?? "");
      setScanNote(""); // of the scan taken before, not of this delivery
      setScanWarnings(saved.scan_remark ? [saved.scan_remark] : []);
      setScanPages([]);
      setScanEdo(Boolean(saved.scan_edo)); // an ЭДО file: there is no scan to read again
      const next = withTrailingBlank([...lots.map(lineFromLot), ...restored].slice(0, RECEIPT_LIMIT));
      linesRef.current = next;
      setLines(next);
      setNote(`Поставка продолжена: принято позиций — ${lots.length}`
        + (restored.length ? `; строк с неизвестным исходом: ${restored.length} — проверяем` : ""));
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

  /** «Закрыть поставку…»: rows with an unknown outcome are settled first (the identical request is asked again) and one still
   *  unknown blocks the close; the typed rows that would be dropped with the shown delivery are named in the question. */
  async function askClose(id: string, title: string) {
    if (busy || checking || inFlight.size > 0) return;
    const { left, found } = await settleUnknown();
    if (found) return; // the found rows are shown accepted first
    const shown = id === receipt?.id;
    if (left.length && shown) {
      setError(`${unknownText(left)} Пока исход неизвестен, поставку закрыть нельзя: проверьте склад и откройте окно снова.`);
      return;
    }
    const plain = shown ? linesRef.current.filter((line) => !line.accepted && !isBlankLine(line) && !line.unknown && !line.stuck).length : 0;
    setClosing({ id, title, warning: plain
      ? `В окне ${plain} ${plural(plain, ["непринятая строка", "непринятые строки", "непринятых строк"])} — ${plural(plain, ["она будет сброшена", "они будут сброшены", "они будут сброшены"])}.` : "" });
  }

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
    onAccepted(result.lot);
  }

  /** The supply is created on the first acceptance; later header edits go up with the version. Everything is read from
   *  refs at the time the queued «Принять» runs. null — the server returned an open delivery of this УПД (another tab /
   *  PC / a reload): the window took it over and nothing is accepted until the storekeeper looks at its rows. */
  async function ensureReceipt(): Promise<ReceiptDoc | null> {
    const current = receiptRef.current;
    // old balances only: the saved delivery goes WITHOUT the document fields; the form keeps them in memory (switch back → they are there)
    const base = current ? headerFromReceipt(current) : null;
    const docless = oldRef.current;
    const sentHeader = docless ? { ...headerRef.current, ...Object.fromEntries(DOC_KEYS.map((key) => [key, base ? base[key] : ""])) } as ReceiptHeader : headerRef.current;
    const sentScan = docless ? (current?.scan_file ?? "") : scanFileRef.current;
    const fields = headerFields(sentHeader, sentScan);
    if (!current) {
      const created = await warehouseApi.createReceipt(fields);
      earlierRef.current = earlierLines((created as { earlier?: unknown }).earlier);
      setReceiptDoc(created);
      if (!created.found) return created;
      await joinOpen(created);
      return null;
    }
    if (!headerChanged(current, sentHeader, sentScan)) return current;
    const updated = await warehouseApi.updateReceipt(current.id, { ...fields, version: current.version });
    setReceiptDoc(updated);
    return updated;
  }

  /** «Поставка по этому УПД уже начата <кем, когда> — продолжаем её»: its accepted rows come in above the typed ones
   *  (as «Продолжить поставку» brings them), the typed rows stay; one typed again is then flagged as already accepted. */
  async function joinOpen(saved: ReceiptDoc) {
    epoch.current += 1; // «Принять» clicks queued for the delivery this window was about to create wait
    const started = `Поставка по этому УПД уже начата ${saved.created_by || "другим пользователем"}, ${formatServerMoment(saved.created_at)} — продолжаем её`;
    let lots: WarehouseLot[];
    let edo = false;
    try {
      const loaded = await warehouseApi.receipt(saved.id);
      lots = loaded.lots;
      edo = Boolean(loaded.receipt.scan_edo);
      earlierRef.current = earlierLines((loaded as { earlier?: unknown }).earlier);
    } catch (reason) {
      setError(`${started}, но её принятые строки не загрузились: ${failureText(reason, "ошибка сервера")}. Откройте её через «Продолжить поставку»`);
      return;
    }
    const joined = joinHeader(saved, headerRef.current, scanFileRef.current);
    headerRef.current = joined.header;
    setHeader(joined.header);
    if (joined.scan !== scanFileRef.current) { leaveScan(); scanFileRef.current = joined.scan; setScanFile(joined.scan); setScanPages([]); setScanEdo(edo); }
    const restored = loadUnresolved(saved.id);
    const current = linesRef.current;
    const shown = new Set(current.flatMap((line) => (line.accepted ? [line.accepted.lotId] : [])));
    const ids = new Set(current.map((line) => line.acceptance_id).filter(Boolean));
    const next = withTrailingBlank([...lots.filter((lot) => !shown.has(lot.id)).map(lineFromLot), ...current,
      ...restored.filter((line) => !ids.has(line.acceptance_id))].slice(0, RECEIPT_LIMIT));
    linesRef.current = next;
    setLines(next);
    setNote(`${started}: принято позиций — ${lots.length}. `
      + (joined.differences.length ? `Шапка — начатой поставки: ${joined.differences.join("; ")}. ` : "")
      + "Сверьте строки и нажмите «Принять» ещё раз");
    if (restored.length) await recheck(saved.id, restored);
  }

  /** «Принять» of one row (in its «Место» cell) or «Принять все N» (`row` null): the ready rows go to the existing
   *  per-line acceptance (its own transaction under the rack-layout lock), one after another through one queue, so the
   *  first creates the delivery and the next join it. No label is printed here: «Печать» in the row does (owner 10.12).
   *  A row whose answer did not arrive is sent again exactly as it went (`sent`): the server answers a repeat of the
   *  same id and data with the same lot, never a second one. «Принять все» stops at the first refusal.
   *  A row equal to one already accepted in this delivery (article + quantity + unit) asks first («Принять ещё раз?»);
   *  «Принять все» stops at it. `again` — the storekeeper confirmed that row. */
  async function acceptRows(row: number | null, again = false) {
    const snapshot = linesRef.current;
    const rows = (row === null ? snapshot.map((_, index) => index) : [row]).filter((index) => {
      const line = snapshot[index];
      return line && !inFlight.has(line.acceptance_id ?? "")
        && rowState(line, typeChoices, oldRef.current ? { ...headerRef.current, ...Object.fromEntries(DOC_KEYS.map((key) => [key, ""])) } as ReceiptHeader : headerRef.current, oldRef.current ? "" : scanFile, grn, layout).kind === "ready";
    });
    if (!rows.length || busy) return;
    if (row !== null && !again) {
      const line = snapshot[row];
      const twin = !line.unknown && !line.confirm_duplicate ? duplicateOf(line, [...snapshot, ...earlierRef.current]) : undefined;
      if (twin) {
        setAsk({
          title: "Принять ещё раз?", yes: "Принять ещё раз", tone: "primary",
          text: `${twinWhere(twin)[0].toUpperCase()}${twinWhere(twin).slice(1)} уже есть ${lineWords(twin)}, ГРН ${twin.accepted!.grn}. Принять строку ${row + 1} ещё одной партией?`,
          run: () => void acceptRows(row, true),
        });
        return;
      }
    }
    const ids = new Map(rows.map((index) => [index, snapshot[index].acceptance_id ?? acceptanceId()]));
    const taken = [...ids.values()];
    const confirmed = new Set(again && row !== null ? [ids.get(row)!] : []);
    setLines((current) => current.map((line, index) => (ids.has(index)
      ? { ...line, acceptance_id: line.acceptance_id ?? ids.get(index), confirm_duplicate: line.confirm_duplicate || confirmed.has(ids.get(index)!) }
      : line)));
    setInFlight((current) => new Set([...current, ...taken]));
    setError("");
    setNote("");
    const queuedAt = epoch.current;
    const run = async () => {
      let accepted = 0;
      // the wires whose colour needs a look: they never stop the others, the note names them
      const look = row === null ? snapshot.flatMap((line, index) => (line.color_doubt && !line.accepted ? [index] : [])) : [];
      const lookNote = () => (look.length ? `Проверьте цвет провода: ${look.length > 1 ? "строки" : "строка"} ${[...look].sort((a, b) => a - b).map((at) => at + 1).join(", ")}` : "");
      try {
        // the window took over another delivery since the click: the storekeeper presses «Принять» again
        if (epoch.current !== queuedAt) return;
        if (row === null) setAccepting({ done: 0, total: rows.length });
        let saved: ReceiptDoc | null;
        try {
          saved = await ensureReceipt();
        } catch (reason) {
          setError(`Поставка не сохранена: ${failureText(reason, "ошибка сервера")}`);
          return;
        }
        if (!saved || epoch.current !== queuedAt) return;
        // rows accepted by this run: a later identical row of the same run is a twin too
        const done: ReceiptLine[] = [];
        for (const [index, at] of rows.entries()) {
          const id = ids.get(at)!;
          const line = { ...snapshot[at], acceptance_id: id };
          const twin = !line.unknown && !line.confirm_duplicate && !confirmed.has(id) ? duplicateOf(line, [...linesRef.current, ...done, ...earlierRef.current]) : undefined;
          if (twin) {
            setNote(`${accepted ? `Принято: ${accepted} ${plural(accepted, POSITIONS)}; ` : ""}строка ${at + 1} повторяет принятую ${twinWhere(twin)} (ГРН ${twin.accepted!.grn}) — `
              + "примите её своей кнопкой «Принять», если это вторая партия; остальные ждут");
            return;
          }
          const body: WarehouseReceiptAccept = line.unknown && line.sent ? line.sent
            : buildAccept(withGrn(line, grn), headerRef.current, line.place, 0, Boolean(line.confirm_expected));
          let refused = false;
          let unclear = false;
          try {
            const result = await warehouseApi.acceptReceiptLot(saved.id, body);
            markAccepted(id, result, 0);
            done.push({ ...line, accepted: { lotId: result.lot.id, grn: result.lot.grn, place: result.lot.storage_location, labels: 0, labelError: "" } });
            accepted += 1;
          } catch (reason) {
            refused = true;
            if (!(reason instanceof ApiError)) {
              // the request went, its answer did not come: the lot may be on stock — lock the row, resend it as it went
              patchById(id, (current) => ({ ...current, unknown: true, sent: body, error: "", problem: undefined, notice: "" }));
            } else if (reason.status === 409 && reason.message.includes("другие данные")) {
              // the first attempt did land (with the data of that time): show that lot, never offer the row as new
              try {
                markAccepted(id, await warehouseApi.receiptAcceptance(saved.id, id), 0, true);
                refused = false;
                accepted += 1;
              } catch {
                patchById(id, (current) => ({ ...current, unknown: false, sent: undefined, stuck: true, problem: undefined,
                  error: `${reason.message}. Строка могла быть принята ранее — проверьте склад по артикулу, повторно не отправляется` }));
              }
            } else {
              const text = failureText(reason, "Не удалось принять строку");
              unclear = reason.status === 422 && colorRefusal(text);
              if (unclear) look.push(at);
              const awaited = reason.status === 409 && text.startsWith(EXPECTED_409);
              patchById(id, (current) => ({
                // the colour of a wire: the document's name comes back and the row asks for a look, not for a correction
                ...(unclear ? doubtColor(current, text)
                  : { ...current, error: text, problem: { text, cells: refusalCells(text) }, expected_conflict: awaited }), unknown: false, sent: undefined }));
            }
          }
          if (row === null) setAccepting({ done: index + 1, total: rows.length });
          if (refused && !unclear && row === null) {
            // «Принять все» stops at the first refusal: it is shown in its row, the rows after it wait
            setNote(`Принято: ${accepted} ${plural(accepted, POSITIONS)}; строка ${at + 1} не принята — причина в строке, остальные ждут${look.length ? `. ${lookNote()}` : ""}`);
            return;
          }
        }
        if (row === null) setNote([accepted || !look.length ? `Принято: ${accepted} ${plural(accepted, POSITIONS)} — напечатайте этикетки` : "", lookNote()].filter(Boolean).join(". "));
      } finally {
        setAccepting(null);
        setInFlight((current) => new Set([...current].filter((id) => !taken.includes(id))));
      }
    };
    chain.current = chain.current.then(run, run);
    await chain.current;
  }

  /** «Печать» in the «Этикеток» cell of an accepted row: its labels through the lot's label print (the job carries the
   *  ГРН), an ordinary job. The request carries a retry key kept on the row until an answer comes: a lost answer and a
   *  retry get the same job from the server, never a second print. A new key — only for a new print («Ещё раз…»). */
  async function printRow(lotId: string, repeat = false): Promise<boolean> {
    const line = linesRef.current.find((item) => item.accepted?.lotId === lotId);
    const count = line ? labelCount(line) : null;
    if (!line?.accepted || count === null || printing.has(lotId)) return false;
    const key = line.accepted.printKey ?? acceptanceId();
    setPrinting((current) => new Set(current).add(lotId));
    const patch = (change: (accepted: NonNullable<ReceiptLine["accepted"]>) => NonNullable<ReceiptLine["accepted"]>) =>
      setLines((current) => current.map((item) => (item.accepted?.lotId === lotId ? { ...item, accepted: change(item.accepted) } : item)));
    patch((accepted) => ({ ...accepted, printKey: key }));
    try {
      const result = await labelsApi.printLot(lotId, count, key, repeat, "delivery");
      const failed = result.status === "failed";
      patch((accepted) => ({ ...accepted, printKey: undefined, labels: failed ? accepted.labels : count, printedAt: failed ? accepted.printedAt : clock(),
        labelError: failed ? result.reason || "Этикетки не ушли в очередь" : "" }));
      return !failed;
    } catch (reason) {
      // a refusal is an answer (no job): the next press is a new request; no answer — the same key goes again
      patch((accepted) => ({ ...accepted, printKey: reason instanceof ApiError ? undefined : key,
        labelError: failureText(reason, "Не удалось отправить этикетки") + (reason instanceof ApiError ? "" : " — «Печать» повторит тот же запрос") }));
      return false;
    } finally {
      setPrinting((current) => { const next = new Set(current); next.delete(lotId); return next; });
    }
  }

  /** The row's «Печать»: the first print at once; «Ещё раз…» names the count in an ERP confirmation first. */
  function askPrint(row: number, line: ReceiptLine) {
    const done = line.accepted;
    const count = labelCount(line);
    if (!done || count === null) return;
    if (!done.printedAt) { void printRow(done.lotId); return; }
    setAsk({
      title: "Напечатать ещё раз?", yes: `Напечатать ${count} ${plural(count, LABELS)}`, tone: "primary",
      text: `Этикетки строки ${row + 1} уже напечатаны в ${done.printedAt}. Напечатать ещё ${count} ${plural(count, LABELS)} для ГРН ${done.grn}?`,
      run: () => void printRow(done.lotId, true),
    });
  }

  /** «Напечатать все этикетки (N)»: every accepted row whose labels were not printed yet, one after another. */
  async function printAll() {
    let sent = 0;
    for (const line of unprinted) if (await printRow(line.accepted!.lotId)) sent += labelCount(line) ?? 0;
    setNote(sent ? `В очередь печати: ${sent} ${plural(sent, ["этикетка", "этикетки", "этикеток"])}` : "Этикетки не ушли в очередь — причина в строках");
  }

  /** «Принять ещё поставку»: the same window, empty, for the next delivery (the warehouse stays). */
  function startNext() {
    setHeader({ ...emptyHeader(), warehouse: header.warehouse });
    setGrn(DEFAULT_GRN);
    setLines([emptyLine()]);
    epoch.current += 1;
    leaveScan();
    setReceiptDoc(null);
    earlierRef.current = [];
    scanFileRef.current = "";
    setScanFile("");
    setScanPages([]);
    setScanEdo(false);
    setExpected(null);
    setScanNote("");
    setScanWarnings([]);
    setNote("");
    setError("");
    setPlaceRow(null);
    setMoreFields(false);
    void warehouseApi.receipts(20).then(({ receipts }) => setRecent(receipts)).catch(() => undefined);
    window.setTimeout(() => root.current?.querySelector<HTMLInputElement>('input[aria-label="Поставщик"]')?.focus(), 0);
  }

  function control(row: number, key: LineKey, line: ReceiptLine, state: RowState) {
    const label = LABEL_OF[key];
    const muted = line.auto.includes(key) || line.model.includes(key);
    const check = cellBad(state, key) && state.kind === "problem" && Boolean(state.problem.check);
    const bad = !check && cellBad(state, key);
    const common = {
      "data-cell": `${row}:${key}`,
      "aria-label": `${label}, строка ${row + 1}`,
      // The printed УПД line stays on the lot («Наим. по УПД»); the storekeeper sees it on the name cell only.
      title: key === "name" ? [line.name.length > 24 ? line.name : "", line.upd_name ? `По УПД: ${line.upd_name}` : ""].filter(Boolean).join("\n") || undefined : undefined,
      "aria-invalid": bad ? true : undefined,
      // the lot may already be on stock (the answer did not arrive): the row goes again exactly as it went
      disabled: rowLocked(line) || undefined,
      className: [bad ? "rg-bad" : "", check ? "wr-check" : "", muted ? "wr-auto" : ""].filter(Boolean).join(" ") || undefined,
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
      // the place and the row's own «Принять» in one cell (owner 10.12): the button waits for a complete row
      const sending = inFlight.has(line.acceptance_id ?? "");
      return <div className="wr-cell-pair">
        <input {...common} autoComplete="off" spellCheck={false} placeholder={isBlankLine(line) ? undefined : "2B5"}
          className={[common.className, placeRow === row && hint.busy ? "place-busy" : ""].filter(Boolean).join(" ") || undefined}
          title={placeRow === row && hint.busy ? BUSY_TITLE : undefined}
          onFocus={() => setPlaceRow(row)} value={value} onChange={(event) => set(event.target.value)} />
        {!isBlankLine(line) && !line.stuck && <button type="button" className={`${state.kind === "ready" && !sending ? "primary" : "secondary"} small wr-row-btn wr-row-accept`}
          aria-label={`Принять строку ${row + 1}`} disabled={state.kind !== "ready" || sending || busy}
          title={sending ? "Строка принимается" : state.kind === "ready" ? (line.unknown ? "Повторит запрос с теми же данными — второй партии не будет" : "Принять эту строку на склад")
            : state.kind === "problem" ? `Не готова: ${state.problem.text}` : undefined}
          onClick={() => void acceptRows(row)}>{sending ? "Принимаем…" : "Принять"}</button>}
      </div>;
    }
    if (key === "name") {
      // the colour of a wire stands at the end of its name: the name wraps, it is never cut. The hidden copy (data-value)
      // gives the height — Chrome 70 of the warehouse has no `field-sizing`; Enter moves down the grid as in any cell
      return <div className="wr-grow" data-value={value}><textarea {...common} rows={1} value={value} onChange={(event) => set(event.target.value.replace(/\s*\n\s*/g, " "))} /></div>;
    }
    return <input
      {...common}
      inputMode={key === "quantity" ? "decimal" : undefined}
      placeholder={check && line.read_quantity ? `${line.read_quantity}?` : isBlankLine(line) ? undefined : key === "purpose" ? header.purpose.trim() || DEFAULT_PURPOSE : undefined}
      value={value}
      onChange={(event) => set(event.target.value)}
    />;
  }

  /** The count and the row's own «Печать» in one cell (owner 10.12): printing waits for the accepted lot (its ГРН). */
  function labelsCell(row: number, line: ReceiptLine, state: RowState) {
    const bad = cellBad(state, "labels") || (Boolean(line.accepted) && labelCount(line) === null);
    const lotId = line.accepted?.lotId ?? "";
    const count = labelCount(line);
    return <div className="wr-cell-pair">
      <input data-cell={`${row}:labels`} aria-label={`Этикеток, строка ${row + 1}`} inputMode="numeric" autoComplete="off"
        disabled={rowLocked(line) || undefined} className={bad ? "rg-bad" : undefined} aria-invalid={bad ? true : undefined} value={line.labels}
        onKeyDown={(event) => onKeyDown(event, row, "labels")}
        onChange={(event) => patchLine(row, (current) => ({ ...current, labels: event.target.value, error: current.accepted ? current.error : "" }))} />
      {/* secondary until the row is on stock; then the row's next step (filled) until its labels went to print */}
      <button type="button" className={`${line.accepted && !printedOf(line.accepted) ? "primary" : "secondary"} small wr-row-btn wr-row-print`}
        aria-label={`Печать этикеток, строка ${row + 1}`}
        disabled={!line.accepted || count === null || printing.has(lotId)}
        title={line.accepted ? (count === null ? `Этикеток — от 1 до ${LABELS_MAX}`
          : line.accepted.printedAt ? `Напечатать ещё ${count} ${plural(count, LABELS)} — спросит подтверждение` : `Напечатать ${count} ${plural(count, LABELS)}`)
          : "Печать — после «Принять»: на этикетке ГРН"}
        onClick={() => askPrint(row, line)}><PrinterIcon />{printing.has(lotId) ? "Печать…" : line.accepted?.printedAt ? "Ещё раз…" : "Печать"}</button>
    </div>;
  }

  /** A scanned row's supplier rule, in the row's «Проверка» cell (owner 10.12: no sub-row), in ONE layout for every row
   *  (fix round of #1346): line 1 — [✓] «По УПД: 8 шт · <правило словами | правило не найдено>»; line 2 — «Проверить
   *  правило» · ☐ запомнить (· «Отключить правило» when there is one); line 3 only when remembered — how the УПД counts. */
  function ruleControls(row: number, line: ReceiptLine, mark: ReactNode) {
    const learning = line.learning!;
    const id = line.acceptance_id ?? "";
    const ruleText = learning.action === "deactivate" ? "правило будет отключено"
      : line.ruleApplied && line.rule ? ruleWords(line.rule) : line.ruleNote || "правило не проверено";
    const ruleBad = Boolean(line.ruleNote) && line.ruleNote !== NOT_FOUND_RULE;
    const ruleIdle = ruleText === "правило не проверено";
    const noInn = !header.supplier_inn && !learning.confirm_supplier_name;
    return <>
      <span className="wr-rule-line">
        {mark}
        <span className="tabular">По УПД: {line.original?.invoice_quantity ? `${line.original.invoice_quantity} ${line.original.invoice_unit ?? ""}` : "не прочитано"}</span>
        <span className={`wr-rule-sep${ruleIdle ? " wr-rule-idle" : ""}`} aria-hidden="true">·</span>
        <span className={`${ruleBad ? "wr-status-bad" : "wr-status-muted"}${ruleIdle ? " wr-rule-idle" : ""}`}>{ruleText}</span>
        {line.rule?.warning && <span className="wr-status-warn">{line.rule.warning}</span>}
      </span>
      <span className={`wr-rule-line${mark ? " wr-rule-indent" : ""}`}>
        <button type="button" className="rg-link" disabled={checkingRules.has(id) || rowLocked(line) || noInn}
          title={noInn ? "Нет ИНН поставщика: подтвердите поставщика по названию в шапке" : undefined}
          onClick={() => void checkRule(row)}>{checkingRules.has(id) ? "Проверяем…" : "Проверить правило"}</button>
        <label className="wr-remember" title={`Запомнить для этого поставщика${line.rule ? " (заменить правило)" : ""}`}>
          <input type="checkbox" name={`remember_${row}`} aria-label={`Запомнить для этого поставщика, строка ${row + 1}`}
            disabled={line.original?.learning_eligible === false || rowLocked(line)} checked={learning.action === "remember"}
            onChange={(event) => patchLine(row, (current) => ({ ...current, learning: { ...current.learning!, action: event.target.checked ? "remember" : "none" } }))} />
          запомнить
        </label>
        {line.rule?.active && learning.action !== "deactivate" && <button type="button" className="rg-link" disabled={rowLocked(line)}
          onClick={() => patchLine(row, deactivateLearning)}>Отключить правило</button>}
      </span>
      {learning.action === "remember" && <span className={`wr-rule-line${mark ? " wr-rule-indent" : ""}`}>
        <select name={`quantity_basis_${row}`} aria-label={`Основа количества, строка ${row + 1}`} disabled={rowLocked(line)}
          value={learning.convert_quantity ? learning.quantity_basis : "unchanged"}
          onChange={(event) => patchLine(row, (current) => ({ ...current, learning: { ...current.learning!,
            quantity_basis: event.target.value === "packs" ? "packs" : "base",
            convert_quantity: event.target.value !== "unchanged",
            pack_size: event.target.value === "unchanged" ? "" : current.learning!.pack_size,
          } }))}>
          <option value="unchanged">кол-во как в УПД</option><option value="packs">в УПД упаковки</option><option value="base">в УПД единицы склада</option>
        </select>
        {learning.convert_quantity && <input aria-label={`Размер упаковки, строка ${row + 1}`} inputMode="decimal" disabled={rowLocked(line)}
          name={`pack_size_${row}`} autoComplete="off" className="tabular" title={`В упаковке, ${line.unit || "ед."}`}
          placeholder={learning.quantity_basis === "packs" ? `в уп., ${line.unit || "ед."}` : "необязательно"} value={learning.pack_size}
          onChange={(event) => patchLine(row, (current) => ({ ...current, learning: { ...current.learning!, pack_size: event.target.value } }))} />}
      </span>}
    </>;
  }

  /** The «Проверка» cell: the row's state first (✓, its problem, a remark), then — for a scanned row — its supplier rule
   *  in the fixed two-line layout; an accepted row says how its labels stand. */
  function status(row: number, line: ReceiptLine, state: RowState) {
    if (state.kind === "blank") return null;
    if (state.kind === "done" && line.accepted) {
      const done = line.accepted;
      return <span className="wr-status">
        {done.printedAt ? <span className="wr-status-muted">этикетки: {done.labels}, напечатано {done.printedAt}</span>
          : done.labels > 0 ? <span className="wr-status-muted">этикеток в очереди печати: {done.labels}</span>
            : !done.labelError && <span className="wr-status-warn">этикетки не напечатаны — «Печать»</span>}
        {line.notice && <span className="wr-status-warn">{line.notice}</span>}
        {done.labelError && <span className="wr-status-bad" role="alert">{done.labelError}</span>}
      </span>;
    }
    let head: ReactNode = null;
    if (state.kind === "problem" && state.header) {
      head = <span className="wr-status-wait">{state.problem.text.startsWith("Приложите") ? "ждёт скан УПД" : "ждёт № УПД"}</span>;
    } else if (state.kind === "problem" && state.problem.check) {
      head = <>
        <span className="wr-status-warn">{state.problem.text}</span>
        {state.problem.color && <>
          {/* one press answers it; only a hand presses: the end of a scan does not (HandKey) */}
          {line.name.trim() && <HandKey className="secondary small" disabled={rowLocked(line)} onPress={() => patchLine(row, confirmColor)}>
            {line.color_said ? `${line.color_said} — верно` : "Верно: как в УПД"}<span className="visually-hidden-text">, строка {row + 1}</span></HandKey>}
          <button type="button" className="rg-link" disabled={rowLocked(line)} onClick={() => cell(row, "name")?.focus()}>
            {line.name.trim() ? "Другой цвет" : "Вписать"}<span className="visually-hidden-text">, строка {row + 1}</span></button>
        </>}
        {!state.problem.color && line.read_quantity && <ConfirmQuantity text={`${line.read_quantity} ${line.unit}`} label={`Верно, ${line.read_quantity} ${line.unit}, строка ${row + 1}`}
          disabled={rowLocked(line)} onConfirm={() => setCell(row, "quantity", line.read_quantity ?? "")} />}
      </>;
    } else if (state.kind === "problem") {
      head = <>
        <span className="wr-status-bad">{state.problem.text}</span>
        {line.stuck && <>
          <button type="button" className="rg-link" disabled={busy || checking} onClick={() => void recheckRow(line)}>Проверить ещё раз</button>
          <button type="button" className="rg-link danger-link" disabled={busy || checking} onClick={() => askDrop(line)}>Снять строку — я проверил склад</button>
        </>}
        {line.expected_conflict && <button type="button" className="rg-link" disabled={busy}
          onClick={() => patchLine(row, (current) => ({ ...current, error: "", expected_conflict: false, confirm_expected: true }))}>
          {/* OLD (0266): the article is also on order — the storekeeper confirms it is an old balance, not that delivery */}
          {state.problem.text.includes("старый остаток") ? "Это старый остаток — принять" : "Принять здесь"}</button>}
      </>;
    } else if (line.unknown) {
      head = <span className="wr-status-warn">Ответ не дошёл — строка могла быть принята. «Принять» повторит её с теми же данными, второй партии не будет</span>;
    }
    if (line.foreign) head = <>{head}<span className="wr-status-warn">{fromSheet(line.foreign)}</span></>;
    const ready = state.kind === "ready" && !line.unknown;
    const twin = ready && !line.confirm_duplicate ? duplicateOf(line, [...lines, ...earlierRef.current]) : undefined;
    const warning = !ready ? "" : twin ? `уже принято ${twinWhere(twin)}: ГРН ${twin.accepted!.grn}`
      : line.notice || (articleLooksLikeName(line) ? "артикул похож на наименование" : line.expected && !line.confirm_expected ? `ожидается в Приёмке: ${line.expected}` : "");
    const ok = ready ? <span className="wr-status-ok" aria-label="готова">✓</span> : null;
    const remark = warning ? <span className="wr-status-warn">{warning}</span> : null;
    // the question about the colour first: the row cannot go before it is answered, then its supplier rule is back
    if (!line.learning || state.kind === "problem" && state.problem.color) return <span className="wr-status">{head}{ok}{remark}</span>;
    const offer = line.ruleOffer && !line.accepted ? <>
      <span className="wr-status-warn">по правилу из прочитанного: {line.ruleOffer.quantity} {line.ruleOffer.unit}</span>
      <ConfirmQuantity text={`${line.ruleOffer.quantity} ${line.ruleOffer.unit}`} label={`Верно, ${line.ruleOffer.quantity} ${line.ruleOffer.unit}, строка ${row + 1}`}
        disabled={rowLocked(line)} onConfirm={() => patchLine(row, takeOffer)} />
    </> : null;
    return <span className="wr-status wr-status-rule">
      {(head || remark || offer) && <span className="wr-rule-line">{head}{remark}{offer}</span>}
      {ruleControls(row, line, ok)}
    </span>;
  }

  // every typed row is on stock and something was accepted here: the window offers the next delivery (closing is ×)
  const finished = acceptedCount > 0 && pendingRows === 0 && !busy && !inFlight.size;

  const activeLine = placeRow !== null ? lines[placeRow] : undefined;
  // places other rows of this delivery take: the next free number skips them; the same place as this row is no warning
  const activePlace = (activeLine?.place ?? "").trim().toUpperCase();
  const otherPlaces = lines.filter((line, row) => row !== placeRow && !line.accepted && line.place.trim() && line.place.trim().toUpperCase() !== activePlace).map((line) => line.place.trim());
  const hint = usePlaceHint(header.warehouse, activeLine?.place ?? "", otherPlaces);
  const shownKeys = moreColumns ? [...MAIN_KEYS.slice(0, 5), ...MORE_KEYS, "place" as const] : MAIN_KEYS;
  const colSpan = shownKeys.length + (moreColumns ? 1 : 0) + 5;
  const headerField = (key: HeaderKey, label: string, type = "text", off = headerLocked) => (
    <label>{label}
      <input type={type} value={header[key]} disabled={off} title={off && !headerLocked ? NO_DOCS : undefined} placeholder={key === "purpose" ? DEFAULT_PURPOSE : undefined} onChange={(event) => setHead(key, event.target.value)} />
    </label>
  );
  // only deliveries that can be continued: open and not finished (the server says), never the one shown now
  const continuable = recent.filter((item) => item.continuable !== false && item.id !== receipt?.id);
  const learningRows = lines.filter((line) => line.learning && !line.accepted);
  const nameConfirmed = learningRows.length > 0 && learningRows.every((line) => line.learning!.confirm_supplier_name);
  /** The delivery-wide line under «Категория ГРН для всех строк» (where the owner's arrow points): what the scan said,
   *  the supplier confirmation the rules of a supplier without ИНН need, and that the header is fixed. */
  function headNote() {
    const parts = [scanNote, headerLocked ? "шапка закреплена: строки поставки уже на складе" : "",
      layoutFailed ? "раскладка стеллажей не загрузилась: место проверяется по виду, по раскладке — при «Принять»" : ""].filter(Boolean);
    const confirm = learningRows.length > 0 && !header.supplier_inn;
    if (!parts.length && !confirm) return null;
    return <div className="wr-head-note" role="status">
      {parts.length > 0 && <span>{parts.join(" · ")}</span>}
      {confirm && <label className="wr-remember" title="Нужно правилам поставщика без ИНН">
        <input type="checkbox" aria-label="Подтвердить поставщика по названию" checked={nameConfirmed}
          onChange={(event) => {
            const confirmed = event.target.checked;
            setLines((current) => current.map((line) => {
              if (!line.learning || line.accepted) return line;
              const restored = confirmed ? line : applyLearning(line, null);
              return { ...restored, learning: { ...restored.learning!, confirm_supplier_name: confirmed } };
            }));
          }} />
        поставщик «{header.supplier || "не указан"}» — подтверждаю по названию
      </label>}
    </div>;
  }
  const pick = (code: string) => { if (placeRow !== null) patchLine(placeRow, (line) => editCell(line, "place", code)); };
  // a document with a sheet that is no УПД: may its reading go into this table, and what to say when it may not
  const asked = fresh?.answer.foreign && offerOf(fresh.answer) ? fresh.answer : null;
  const askedRule = asked ? rereadRule(lines, laidRef.current, delivered()) : "keep";
  const askedLaid = Boolean(asked) && askedRule === "ask" && (!asked?.lines.length || rowsPrint(asked.lines) === tableReading.current?.rows);
  const askedEnding = !asked ? undefined : askedLaid ? "Эти строки уже в таблице" : askedRule === "keep" ? "Таблица уже начата: недостающее внесите вручную" : undefined;
  const offering = fresh?.offer && rereadRule(lines, laidRef.current, delivered()) === "ask" ? fresh : null;
  const subtitle = [oldOnly ? "старые остатки, без документов" : scanEdo ? "ЭДО" : scanFile ? "скан УПД" : "бумажный УПД", filledCount ? `${filledCount} ${plural(filledCount, ["строка", "строки", "строк"])}` : ""].filter(Boolean).join(" · ");

  return (
    // the wide table window (owner 10.12: «и пошире») — the exception to 560/960/1280: up to 96vw / 1760 px
    <PageWindow label="Поставка" size="table" close={() => void requestClose()}>
      <div className="panel wr-window" ref={root}>
        <header className="wr-top">
          <h2>Поставка</h2>
          <span className="wr-top-sub">{subtitle}</span>
          <span className="rg-spacer" />
          {continuable.length > 0 && <div className="wr-resume-box" ref={resumeBox}>
            <button type="button" className="secondary small" aria-expanded={resumeOpen}
              disabled={busy || inFlight.size > 0} onClick={() => setResumeOpen((open) => !open)}>Продолжить поставку ({continuable.length})</button>
            {resumeOpen && <div className="wr-resume-list" data-esc-layer role="list" aria-label="Незаконченные поставки">
              {continuable.map((item) => {
                const what = [item.supplier || "без поставщика", item.upd_number ? `УПД ${item.upd_number}` : "", item.invoice_number ? `счёт ${item.invoice_number}` : "", shortDate(item.created_at)].filter(Boolean).join(" · ");
                return <div key={item.id} role="listitem" className="wr-resume-row">
                  <span className="wr-resume-what" title={what}>{what}</span>
                  <button type="button" className="secondary small" aria-label={`Продолжить: ${what}`} onClick={() => { setResumeOpen(false); void askResume(item.id); }}>Продолжить</button>
                  <button type="button" className="danger small" aria-label={`Закрыть поставку: ${what}`} onClick={() => { setResumeOpen(false); void askClose(item.id, what); }}>Закрыть поставку…</button>
                </div>;
              })}
            </div>}
          </div>}
          {receipt && unfinished && <button type="button" className="danger small" disabled={busy || checking || inFlight.size > 0}
            onClick={() => void askClose(receipt.id, [header.supplier || "без поставщика", header.upd_number ? `УПД ${header.upd_number}` : ""].filter(Boolean).join(" · "))}>Закрыть поставку…</button>}
          <button type="button" className="icon-button" aria-label="Закрыть" disabled={busy} onClick={() => void requestClose()}>×</button>
        </header>
        <div className="wr-body">
          <fieldset className="wr-fields" disabled={busy}>
            <div className="wr-head">
              <label>Склад
                <select aria-label="Склад поставки" value={header.warehouse} disabled={headerLocked} onChange={(event) => setHead("warehouse", event.target.value)}>
                  <option value="ЦАР">ЦАР</option><option value="ЖУК">ЖУК</option>
                </select>
              </label>
              <label className="wr-supplier">Поставщик
                <SuggestInput aria-label="Поставщик" options={suppliers} value={header.supplier} disabled={headerLocked} onChange={(value) => setHead("supplier", value)} />
              </label>
              <div className="wr-field">
                <label>№ УПД{oldOnly ? "" : " *"}
                  <input value={header.upd_number} placeholder={oldOnly ? "" : "или «—», если нет"} disabled={docOff} title={oldOnly && !headerLocked ? NO_DOCS : undefined}
                    {...(delivery?.field === "upd_number" ? { "aria-invalid": true, "aria-describedby": "wr-upd-error", className: "rg-bad" } : {})}
                    onChange={(event) => setHead("upd_number", event.target.value)} />
                </label>
                {delivery?.field === "upd_number" && <small className="wr-field-error" id="wr-upd-error">{delivery.text}</small>}
                {oldOnly && !headerLocked && <small className="muted">{NO_DOCS}</small>}
              </div>
              {headerField("upd_date", "Дата УПД", "date", docOff)}
              <div className="wr-field wr-scan-field" role="group" aria-label="Скан или файл УПД">
                <span className="wr-field-label">Скан или файл УПД{wantsUpd && !oldOnly && !["—", "–", "-"].includes(header.upd_number.trim()) ? " *" : ""}</span>
                <div className={`wr-scan${delivery?.field === "scan" ? " is-bad" : ""}`}>
                  {scanFile
                    ? <span className="wr-scan-file">✓ {scanEdo ? "Файл ЭДО" : "Скан"}: {scanPages.length > 0 ? `${scanPages.length} стр. · ` : ""}<a href={scanFile} target="_blank" rel="noreferrer">открыть</a></span>
                    : <span className="wr-scan-none">не приложен</span>}
                  {lost && lost.file !== scanFile && <span className="wr-scan-file">не прочитан: <a href={lost.file} target="_blank" rel="noreferrer">открыть</a></span>}
                  {canReread && (lost || (scanFile && !scanEdo)) && <HandKey className="rg-link" disabled={scanning || docOff || busy || inFlight.size > 0 || Boolean(reread.running)}
                    onPress={() => void rereadScan()}>Прочитать заново</HandKey>}
                  {canScan && (scanPages.length > 0 ? (
                    <>
                      <button type="button" className="rg-link" disabled={scanning || docOff || Boolean(reread.running)} onClick={() => void scanFromScanner()}>+ Страница</button>
                      <button type="button" className="rg-link" disabled={scanning || docOff || Boolean(reread.running)} onClick={() => void scanFromScanner(true)}>Сканировать заново</button>
                    </>
                  ) : (
                    <button type="button" className="rg-link" disabled={scanning || docOff || Boolean(reread.running)} onClick={() => void scanFromScanner()}>Сканировать</button>
                  ))}
                  <button type="button" className="rg-link" disabled={scanning || docOff || Boolean(reread.running)} onClick={() => fileInput.current?.click()}>{scanning && !scanStatus ? "Разбираем УПД…" : "Файл…"}</button>
                  <input ref={fileInput} type="file" hidden multiple disabled={docOff} aria-label="Файл УПД" accept=".pdf,.xml,.zip,image/*,application/xml,text/xml,application/zip" {...(phone ? { capture: "environment" as const } : {})}
                    onChange={(event) => { const files = Array.from(event.target.files ?? []); if (files.length) void scan(files); }} />
                </div>
                {delivery?.field === "scan" && <small className="wr-field-error">{delivery.text}</small>}
              </div>
              <label>Категория ГРН для всех строк
                <select aria-label="Категория ГРН для всех строк" value={grn.grn_category ?? "PPM"}
                  onChange={(event) => { setGrn({ grn_category: event.target.value as GrnCategory, grn_context: {}, expiry_required: grn.expiry_required }); }}>
                  {RECEIPT_CATEGORIES.map(([code, name]) => <option key={code} value={code}>{code} · {name.toLocaleLowerCase("ru")}</option>)}
                </select>
              </label>
              {grn.grn_category === "OLD" && savedDoc && <small className="wr-field-error">в этой поставке есть УПД{savedDoc === "скан" ? " (скан)" : ` № ${savedDoc}`} — старые остатки внесите отдельной поставкой</small>}
              {headNote()}
            </div>
            <details className="wr-more" open={moreFields} onToggle={(event) => setMoreFields((event.target as HTMLDetailsElement).open)}>
              <summary>Ещё поля: счёт, ПРД, ИНН, назначение, проект{moreFilled ? ` · заполнено ${moreFilled}` : ""}</summary>
              <div className="wr-more-grid">
                {headerField("invoice_number", "№ счёта", "text", docOff)}
                {headerField("invoice_date", "Дата счёта", "date", docOff)}
                {headerField("prd_number", "№ ПРД", "text", docOff)}
                {headerField("prd_date", "Дата ПРД", "date", docOff)}
                <label>ИНН поставщика
                  <input name="supplier_inn" aria-label="ИНН поставщика" inputMode="numeric" autoComplete="off" spellCheck={false}
                    maxLength={12} value={header.supplier_inn} disabled={headerLocked} onChange={(event) => setHead("supplier_inn", event.target.value)} />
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
          <ScanReadingLines reread={reread} file={lost?.file ?? scanFile} trouble={trouble.file === scanFile ? trouble.text : ""}
            others={!canReread && !scanEdo && Boolean(lost || (scanFile && trouble.file === scanFile && trouble.text))} />
          {expected && (
            <p className="warning-inline wr-expected" role="status">
              {expected.text}{" "}
              <button type="button" className="primary small" disabled={busy || inFlight.size > 0} onClick={() => setInReceiving(expected.delivery)}>Принять в Приёмке</button>
            </p>
          )}
          {scanWarnings.map((text) => <p key={text} className="warning-inline wr-expected" role="status">{text}</p>)}
          {fresh && !offering && <NewReading answer={fresh.answer} text={fresh.text} ending={asked ? askedEnding : fresh.ending}
            onPlace={asked && askedRule !== "keep" && !askedLaid ? () => placeWhole(asked) : undefined} />}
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
                      <tr className={[state.kind === "problem" && !state.header && !state.problem.check ? "rg-row-bad" : "", done ? "wr-done" : ""].filter(Boolean).join(" ") || undefined}
                        title={lineTitle(line)}>
                        <td className="rg-no wr-stick wr-stick-no">{row + 1}</td>
                        {shownKeys.map((key) => <td key={key} className={`wr-col-${key}${key === "article" ? " wr-stick wr-stick-article" : ""}`}>
                          {done ? (key === "place"
                            ? <span className="wr-place-done"><span className="wr-place-code">{done.place}</span><span className="wr-accepted">✓ принято</span><span className="wr-grn">{done.grn}</span></span>
                            : <span className="wr-ro" title={key === "name" && line.upd_name ? `${line.name}\nПо УПД: ${line.upd_name}` : line[key]}>{line[key]}</span>) : control(row, key, line, state)}
                        </td>)}
                        {moreColumns && <td className="wr-col-grn">
                          {done ? <span className="wr-ro">{line.grn_category ?? grn.grn_category}</span>
                            : !isBlankLine(line) && <select aria-label={`Категория ГРН, строка ${row + 1}`} disabled={Boolean(line.unknown || line.stuck)} value={line.grn_category ?? ""}
                              onChange={(event) => patchLine(row, (current) => ({ ...current, grn_category: (event.target.value || null) as GrnCategory | null, grn_context: {}, error: "" }))}>
                              <option value="">как для всех · {grn.grn_category}</option>
                              {RECEIPT_CATEGORIES.map(([code, name]) => <option key={code} value={code}>{code} · {name.toLocaleLowerCase("ru")}</option>)}
                            </select>}
                        </td>}
                        <td className="wr-col-labels">{!isBlankLine(line) && labelsCell(row, line, state)}</td>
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
                    </Fragment>;
                  })}
                </tbody>
              </table>
            </fieldset>
          </div>
          {placeRow !== null && activeLine && !activeLine.accepted && (activeLine.places.length > 0 || hint.hint || hint.missing) && <div className="wr-place-hint">
            <span className="wr-field-label">Строка {placeRow + 1}, {activeLine.article.trim() || "без артикула"}:</span>
            {activeLine.places.length > 0 && <span>уже лежит:{" "}
              {activeLine.places.map((code) => <button key={code} type="button" className="rg-link" disabled={busy || inFlight.size > 0} onMouseDown={(event) => event.preventDefault()} onClick={() => pick(code)}>{code}</button>)}
            </span>}
            <PlaceHint {...hint} place={activeLine.place} onPick={(code) => { if (!busy && !inFlight.size) pick(code); }} />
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
            {colours > 0 && <> · проверить цвет <b className="wr-count-ask">{colours}</b></>}
            {waiting > 0 && <> · ждут {delivery?.field === "scan" ? "скан" : "№"} УПД <b>{waiting}</b></>}
            {places.length > 0 && <> · места: {places.slice(0, 6).join(", ")}{places.length > 6 ? ` и ещё ${places.length - 6}` : ""}</>}
          </span>
          <span className="rg-spacer" />
          {/* the row's «Принять» and «Печать» are the actions (owner 10.12); the bulk pair only spares a long УПД its clicks */}
          {!finished && <button type="button" className="secondary" disabled={busy} onClick={() => void requestClose()}>Отмена</button>}
          {unprinted.length >= 2 && <button type="button" className="secondary" disabled={busy || printing.size > 0}
            onClick={() => void printAll()}>Напечатать все этикетки ({unprintedLabels})</button>}
          {finished ? <button type="button" className="primary" onClick={startNext}>Принять ещё поставку</button>
            : ready.length >= 2 && <button type="button" className="primary" disabled={busy || inFlight.size > 0} onClick={() => void acceptRows(null)}>
              {accepting ? `Принимаем ${accepting.done} из ${accepting.total}…` : `Принять все ${ready.length}`}
            </button>}
        </footer>
      </div>
      {ask && <PageWindow label={ask.title} size="confirm" close={() => setAsk(null)}>
        <div className="panel wr-ask">
          <h2>{ask.title}</h2>
          <p>{ask.text}</p>
          <div className="wr-ask-actions">
            <button type="button" className="secondary" autoFocus onClick={() => setAsk(null)}>Вернуться</button>
            <button type="button" className={ask.tone ?? "danger"} onClick={() => { const run = ask.run; setAsk(null); run(); }}>{ask.yes}</button>
          </div>
        </div>
      </PageWindow>}
      {/* another question or window is open — this one waits for its turn */}
      {offering && !ask && !closing && !inReceiving && <ReplaceQuestion count={laidRef.current} answer={offering.answer} text={offering.text || offering.answer.foreign?.words || ""}
        also="Поля шапки, взятые из прежнего чтения, тоже обновятся." onKeep={() => setFresh({ ...offering, offer: false })} onReplace={() => replaceRows(offering)} />}
      {closing && <CloseDeliveryWindow id={closing.id} title={closing.title} warning={closing.warning} onClose={() => setClosing(null)}
        onDone={() => {
          const wasShown = closing.id === receipt?.id;
          setClosing(null);
          if (wasShown) startNext();
          else void warehouseApi.receipts(20).then(({ receipts }) => setRecent(receipts)).catch(() => undefined);
          setNote("Поставка закрыта");
        }} />}
      {inReceiving && <UpdDeliveryWindow start={inReceiving} onClose={() => setInReceiving(null)}
        taken={lines.some((line) => line.accepted) || receivedRef.current.has(deliveryRun.current)}
        onSent={() => sentInReceiving(inReceiving)}
        onDone={(done, current) => acceptedInReceiving(done.map((line) => line.id), inReceiving, current ?? inReceiving)} />}
    </PageWindow>
  );
}

