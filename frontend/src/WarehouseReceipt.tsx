import { GrnFields } from "./GrnFields";
import { grnError } from "./grn";
import { Fragment, useEffect, useMemo, useRef, useState, type ClipboardEvent, type KeyboardEvent } from "react";
import { api, ApiError, receivingApi, warehouseApi, type WarehouseLot, type WarehouseReceipt as ReceiptDoc, type WarehouseReceiptScan, type WarehouseScanJob, type WarehouseReceiptRule } from "./api";
import { labelsApi } from "./LabelPrint";
import { PageWindow } from "./PageWindow";
import { UpdDeliveryWindow, pluralLines, type UpdDelivery } from "./ReceivingDelivery";
import { expectedBanner } from "./receivingByUpdLogic";
import { ScanDeviceLine, useScanAgent } from "./ScanAgent";
import { useCanScan } from "./rights";
import { SuggestInput } from "./SuggestInput";
import { BUSY_TITLE, PlaceHint, usePlaceHint } from "./WarehousePlaceHint";
import {
  GRID_COLUMNS, LABELS_MAX, RECEIPT_LIMIT, applyHints, articleLooksLikeName, cellBad, lineProblem, listedType, applyLearning, deactivateLearning, applyReceiptPaste, applyScan, buildAccept, canAccept, editCell,
  DEFAULT_PURPOSE, emptyHeader, emptyLine, fillEmpty, headerChanged, headerFields, headerFromReceipt, isBlankLine, lineFromLot, lineSummary,
  lineTitle, mergeHeader, shortDate, splitArticleCell, withTrailingBlank,
  type HeaderKey, type LineKey, type ReceiptHeader, type ReceiptLine,
} from "./warehouseReceiptLogic";

const norm = (value: string) => value.trim().replace(/\s+/g, " ").toLocaleLowerCase("ru");

type Props = {
  knownLots: WarehouseLot[];
  typeChoices: string[];
  onClose: () => void;
  /** a lot was accepted: the warehouse list reloads */
  onAccepted: (lot: WarehouseLot) => void;
};

/** «Принять позицию»: the place and the number of labels; a 409 (the article is awaited in «Приёмка») asks to confirm. */
function AcceptDialog({ line, warehouse, onClose, onAccept }: {
  line: ReceiptLine;
  warehouse: string;
  onClose: () => void;
  onAccept: (place: string, labels: number, confirmExpected: boolean) => Promise<void>;
}) {
  const [place, setPlace] = useState("");
  const [labels, setLabels] = useState("1");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [conflict, setConflict] = useState("");
  const placeInput = useRef<HTMLInputElement>(null);
  const hint = usePlaceHint(warehouse, place);
  // PageWindow focuses its own box after the children mount: «Место» takes the focus back
  useEffect(() => { const timer = window.setTimeout(() => placeInput.current?.focus(), 0); return () => window.clearTimeout(timer); }, []);
  const count = Math.floor(Number(labels));
  const labelsOk = Number.isFinite(count) && count >= 1 && count <= LABELS_MAX;
  const placeMissing = error === PLACE_MISSING && !place.trim();

  async function send(confirm: boolean) {
    if (!place.trim()) { setError(PLACE_MISSING); placeInput.current?.focus(); return; }
    if (!labelsOk) { setError(`Этикеток от 1 до ${LABELS_MAX}`); return; }
    setBusy(true);
    setError("");
    try {
      await onAccept(place.trim(), count, confirm);
      onClose();
    } catch (reason) {
      const text = reason instanceof Error ? reason.message : "Не удалось принять позицию";
      if (reason instanceof ApiError && reason.status === 409 && text.startsWith("Позиция ожидается в Приёмке:")) { setConflict(text); setError(""); } else { setConflict(""); setError(text); }
    } finally {
      setBusy(false);
    }
  }

  return <PageWindow label="Принять позицию" width={520} close={() => { if (!busy) onClose(); }}>
    <form className="panel wr-accept" noValidate onSubmit={(event) => { event.preventDefault(); void send(false); }}>
      <div className="manual-stock-head"><h2>Принять позицию</h2></div>
      <p className="wr-summary">{lineSummary(line)}</p>
      <label>Место *
        <input ref={placeInput} autoFocus aria-label="Место хранения" placeholder="1F4" className={hint.busy ? "place-busy" : undefined}
          aria-invalid={placeMissing ? true : undefined} aria-describedby={placeMissing ? "wr-place-error" : undefined}
          style={placeMissing ? { borderColor: "var(--tone-danger)", background: "var(--bg-red-6)" } : undefined}
          title={hint.busy ? BUSY_TITLE : undefined} value={place} onChange={(event) => { setPlace(event.target.value); setConflict(""); if (error === PLACE_MISSING) setError(""); }}
          onKeyDown={(event) => { if (event.key === "Enter" && !conflict && !busy) { event.preventDefault(); void send(false); } }} />
      </label>
      {line.places.length > 0 && <p className="wr-places">уже лежит:{" "}
        {line.places.map((code) => <button key={code} type="button" className="link-button wr-chip" onClick={() => setPlace(code)}>{code}</button>)}
      </p>}
      <PlaceHint {...hint} place={place} onPick={setPlace} />
      <label>Этикеток
        <input aria-label="Этикеток" type="number" min={1} max={LABELS_MAX} step={1} value={labels} onChange={(event) => setLabels(event.target.value)} />
      </label>
      <p className="page-sub">сколько пакетиков — столько этикеток</p>
      {error && <p className="error-banner" role="alert" id={placeMissing ? "wr-place-error" : undefined}>{error}</p>}
      {conflict && <p className="warning-inline" role="alert">{conflict}</p>}
      <div className="manual-stock-actions">
        {conflict
          ? <button type="button" className="primary" disabled={busy} onClick={() => void send(true)}>Всё равно принять</button>
          : <button type="submit" className="primary" disabled={busy}>{busy ? "Принимаем…" : "Принять"}</button>}
        <button type="button" className="secondary" disabled={busy} onClick={onClose}>Отмена</button>
      </div>
    </form>
  </PageWindow>;
}

const PLACE_MISSING = "Укажите место";
const SCAN_POLL_MS = 1500;
const isEdoFile = (file: File) => /\.(xml|zip)$/i.test(file.name) || /^(application|text)\/(xml|zip)$/.test(file.type);
const SCAN_WAIT_MS = 130_000;
/** A model reads a УПД page in 8–100 s, its fallback longer: the answer is waited for up to 4 minutes. */
const RECOGNISE_WAIT_MS = 240_000;

/** The scan stopped before its answer: the storekeeper cancelled, or it did not come in time. */
class ScanStopped extends Error {}

/** «Внести позиции»: the supply header and a paste grid; every row is accepted on its own with «Принять». */
export function WarehouseReceipt({ knownLots, typeChoices, onClose, onAccepted }: Props) {
  const [header, setHeader] = useState<ReceiptHeader>(emptyHeader);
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
  const scanPagesRef = useRef<string[]>([]);
  // How many lines of the merged answer the form already has: «+ Страница» adds only the next sheet's lines, the
  // merged answer repeats the earlier ones (26.10: the second sheet came back as 7 doubles + 1 new line).
  const scanLinesRef = useRef(0);
  const scanJobId = useRef<string | null>(null);
  const scanAborted = useRef(false);
  const scanAgent = useScanAgent(warehouseApi.startScanJob);
  const canScan = useCanScan();
  const [accepting, setAccepting] = useState<number | null>(null);
  const [checkingRules, setCheckingRules] = useState<Set<string>>(() => new Set());
  // The scanned УПД matches lines awaited in «Приёмка»: they are accepted there (ВК, ГРН, закрытие заказа), not here.
  const [expected, setExpected] = useState<{ delivery: UpdDelivery; text: string } | null>(null);
  const [inReceiving, setInReceiving] = useState<UpdDelivery | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const pendingFocus = useRef<{ row: number; key: LineKey } | null>(null);
  const timers = useRef(new Map<number, number>());
  const headerRef = useRef(header);
  headerRef.current = header;
  const acceptedCount = lines.filter((line) => line.accepted).length;
  const pendingCount = lines.filter((line) => !line.accepted && !isBlankLine(line)).length;
  const phone = typeof window.matchMedia === "function" && window.matchMedia("(pointer: coarse)").matches;

  useEffect(() => {
    let cancelled = false;
    void warehouseApi.receipts(20).then(({ receipts }) => { if (!cancelled) setRecent(receipts); }).catch(() => undefined);
    return () => { cancelled = true; };
  }, []);
  useEffect(() => () => timers.current.forEach((timer) => window.clearTimeout(timer)), []);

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

  function cell(row: number, key: LineKey) {
    return root.current?.querySelector<HTMLElement>(`[data-cell="${row}:${key}"]`) ?? null;
  }

  const setHead = (key: HeaderKey, value: string) => {
    setHeader((current) => ({ ...current, [key]: value, ...(key === "supplier" ? { supplier_inn: "" } : {}) }));
    // the № УПД a refused line waited for is being typed: its error and the red field go
    if (key === "upd_number") {
      setLines((current) => current.map((line) => (line.error && line.problem?.text === line.error && !line.problem.cells.length
        ? { ...line, error: "", problem: undefined } : line)));
    }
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

  async function checkRule(row: number) {
    const line = lines[row];
    if (!line.learning || !line.acceptance_id || checkingRules.has(line.acceptance_id)) return;
    const id = line.acceptance_id;
    setCheckingRules((current) => new Set(current).add(id));
    const currentHeader = headerRef.current;
    patchLine(row, (current) => ({ ...current, error: "" }));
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
        ? { ...applyLearning(current, result.learning), error: result.learning ? "" : "Правило поставщика не найдено" }
        : current);
    } catch (reason) {
      patchLine(row, (current) => current.acceptance_id === id
        ? { ...current, error: reason instanceof Error ? reason.message : "Не удалось проверить правило" } : current);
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
    patchLine(row, (line) => editCell(line, key, value));
    if (key === "article") {
      patchLine(row, (line) => ({ ...line, places: [], expected: "" }));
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

  function move(row: number, key: LineKey, delta: number) {
    const next = row + delta;
    if (next < 0) return;
    if (next >= lines.length) return;
    const element = cell(next, key);
    element?.focus();
    if (element instanceof HTMLInputElement) element.select();
  }

  function onKeyDown(event: KeyboardEvent, row: number, key: LineKey) {
    const target = event.target as HTMLElement;
    const open = target.getAttribute("aria-expanded") === "true";
    if (open && (event.key === "Enter" || event.key === "Escape")) return; // the open suggestion list takes it
    const isDate = target instanceof HTMLInputElement && target.type === "date";
    if (event.key === "Enter") {
      event.preventDefault();
      move(row, key, event.shiftKey ? -1 : 1);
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
    setLines((current) => withTrailingBlank(current.filter((line) => line.accepted || !names.has(norm(line.upd_name || line.name)))));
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
    if (!id) return;
    if (pendingCount > 0 && !window.confirm("Несохранённые строки таблицы будут заменены. Продолжить?")) return;
    setError("");
    try {
      const { receipt: saved, lots } = await warehouseApi.receipt(id);
      setReceipt(saved);
      setHeader(headerFromReceipt(saved));
      setScanFile(saved.scan_file ?? "");
      setScanPages([]);
      setScanEdo(false);
      setLines(withTrailingBlank(lots.map(lineFromLot).slice(0, RECEIPT_LIMIT)));
      setNote(`Поставка продолжена: принято позиций — ${lots.length}`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Не удалось открыть поставку");
    }
  }

  /** The supply is created on the first acceptance; later header edits go up with the version. */
  async function ensureReceipt(): Promise<ReceiptDoc> {
    const fields = headerFields(headerRef.current, scanFile);
    try {
      if (!receipt) {
        const created = await warehouseApi.createReceipt(fields);
        setReceipt(created);
        return created;
      }
      if (!headerChanged(receipt, headerRef.current, scanFile)) return receipt;
      const updated = await warehouseApi.updateReceipt(receipt.id, { ...fields, version: receipt.version });
      setReceipt(updated);
      return updated;
    } catch (reason) {
      // not the dialog's «ожидается в Приёмке» conflict: a plain failure of the header
      throw reason instanceof ApiError ? new Error(reason.message) : reason;
    }
  }

  async function accept(row: number, place: string, labels: number, confirmExpected: boolean) {
    const line = lines[row];
    const selectedError = grnError(line);
    if (selectedError) throw new Error(selectedError);
    if (!line.acceptance_id) {
      line.acceptance_id = crypto.randomUUID();
      patchLine(row, current => ({...current, acceptance_id: line.acceptance_id}));
    }
    const saved = await ensureReceipt();
    const result = await warehouseApi.acceptReceiptLot(saved.id, buildAccept(line, headerRef.current, place, labels, confirmExpected));
    patchLine(row, (current) => ({
      ...current,
      error: "",
      // what went to the server stays on the row
      unit: current.unit.trim() || "шт",
      purpose: current.purpose.trim() || headerRef.current.purpose.trim() || DEFAULT_PURPOSE,
      accepted: {
        lotId: result.lot.id,
        grn: result.lot.grn,
        place: result.lot.storage_location || place,
        labels: !result.label_error ? labels : 0,
        labelError: result.label_error,
      },
    }));
    if (scroller.current) scroller.current.scrollLeft = 0;
    onAccepted(result.lot);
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

  function control(row: number, key: LineKey, line: ReceiptLine) {
    const label = GRID_COLUMNS.find((column) => column.key === key)!.label;
    const muted = line.auto.includes(key) || line.model.includes(key);
    const common = {
      "data-cell": `${row}:${key}`,
      "aria-label": `${label}, строка ${row + 1}`,
      // The printed УПД line stays on the lot («Наим. по УПД»); the storekeeper sees it on the name cell only.
      title: key === "name" && line.upd_name ? `По УПД: ${line.upd_name}` : undefined,
      "aria-invalid": cellBad(line, key) ? true : undefined,
      className: [cellBad(line, key) ? "rg-bad" : "", muted ? "wr-auto" : ""].filter(Boolean).join(" ") || undefined,
      onKeyDown: (event: KeyboardEvent) => onKeyDown(event, row, key),
      onPaste: (event: ClipboardEvent) => onPaste(event, row, key),
    };
    const value = line[key];
    const set = (next: string) => setCell(row, key, next);
    if (key === "article") {
      return <SuggestInput {...common} options={[...knownArticles.keys()]} describe={(option) => knownArticles.get(option) ?? ""} minLength={2} value={value} onChange={set} onBlur={() => splitArticle(row)} />;
    }
    if (key === "item_type") {
      const unlisted = typeChoices.length > 0 && Boolean(value.trim()) && !listedType(value, typeChoices);
      return <SuggestInput {...common} {...(unlisted ? { "aria-invalid": true, className: "rg-bad", title: `Тип «${value.trim()}» не из списка: выберите из подсказки` } : {})}
        options={typeChoices} value={value} onChange={set} onBlur={() => { const listed = listedType(value, typeChoices); if (listed && listed !== value) set(listed); }} />;
    }
    if (key === "expiry_date") return !line.article.trim() ? null : <input {...common} type="date" value={value} onChange={(event) => set(event.target.value)} />;
    return <input
      {...common}
      inputMode={key === "quantity" ? "decimal" : undefined}
      placeholder={isBlankLine(line) ? undefined : key === "purpose" ? header.purpose.trim() || DEFAULT_PURPOSE : key === "unit" ? "шт" : undefined}
      value={value}
      onChange={(event) => set(event.target.value)}
    />;
  }

  // a line refused on «Принять» for the delivery's УПД: the field it waits for is marked
  const updWanted = lines.some((line) => Boolean(line.error) && line.problem?.text === line.error && line.problem.cells.length === 0);
  const headerField = (key: HeaderKey, label: string, type = "text") => (
    <label>{label}
      <input type={type} value={header[key]} {...(key === "upd_number" && updWanted ? { "aria-invalid": true, className: "rg-bad" } : {})} placeholder={key === "purpose" ? DEFAULT_PURPOSE : key === "upd_number" ? "или «—», если нет" : undefined} onChange={(event) => setHead(key, event.target.value)} />
    </label>
  );
  const colSpan = GRID_COLUMNS.length + 2;

  return (
    <PageWindow label="Внести позиции" width="min(2200px, calc(100vw - 32px))" close={onClose}>
      <div className="panel wr-form" ref={root}>
        <div className="manual-stock-head">
          <h2>Поставка</h2>
          {recent.length > 0 && <label className="inline-select wr-resume">Продолжить поставку
            <select aria-label="Продолжить поставку" value="" onChange={(event) => void resume(event.target.value)}>
              <option value="">— выбрать —</option>
              {recent.map((item) => <option key={item.id} value={item.id}>
                {[item.supplier || "без поставщика", item.upd_number ? `УПД ${item.upd_number}` : "", item.invoice_number ? `счёт ${item.invoice_number}` : "", shortDate(item.created_at)].filter(Boolean).join(" · ")}
              </option>)}
            </select>
          </label>}
        </div>
        <div className="wr-head">
          <label>Склад
            <select aria-label="Склад поставки" value={header.warehouse} onChange={(event) => setHead("warehouse", event.target.value)}>
              <option value="ЦАР">ЦАР</option><option value="ЖУК">ЖУК</option>
            </select>
          </label>
          <label className="wr-supplier">Поставщик
            <SuggestInput aria-label="Поставщик" options={suppliers} value={header.supplier} onChange={(value) => setHead("supplier", value)} />
          </label>
          {headerField("invoice_number", "№ счёта")}
          {headerField("invoice_date", "Дата счёта", "date")}
          {headerField("prd_number", "№ ПРД")}
          {headerField("prd_date", "Дата ПРД", "date")}
          {headerField("upd_number", "№ УПД *")}
          {headerField("upd_date", "Дата УПД", "date")}
          {headerField("purpose", "Назначение")}
          <div className="wr-scan" style={{ flexWrap: "wrap", minWidth: 0 }}>
            {canScan && (scanPages.length > 0 ? (
              <>
                <button type="button" className="secondary" disabled={scanning} onClick={() => void scanFromScanner()}>+ Страница</button>
                <button type="button" className="secondary" disabled={scanning} onClick={() => void scanFromScanner(true)}>Сканировать заново</button>
              </>
            ) : (
              <button type="button" className="secondary" disabled={scanning} onClick={() => void scanFromScanner()}>Сканировать</button>
            ))}
            <button type="button" className="secondary" disabled={scanning} onClick={() => fileInput.current?.click()}>{scanning && !scanStatus ? "Разбираем УПД…" : "Файл…"}</button>
            <input ref={fileInput} type="file" hidden multiple aria-label="Файл УПД" accept=".pdf,.xml,.zip,image/*,application/xml,text/xml,application/zip" {...(phone ? { capture: "environment" as const } : {})}
              onChange={(event) => { const files = Array.from(event.target.files ?? []); if (files.length) void scan(files); }} />
          </div>
        </div>
        <div className="wr-scan-status">
          <label className="inline-select" style={{ flexDirection: "row" }}>ИНН поставщика
            <input name="supplier_inn" aria-label="ИНН поставщика" inputMode="numeric" autoComplete="off" spellCheck={false}
              maxLength={12} style={{ width: 150 }} value={header.supplier_inn} onChange={(event) => setHead("supplier_inn", event.target.value)} />
          </label>
        </div>
        <ScanDeviceLine />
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
            <button type="button" className="primary small" onClick={() => setInReceiving(expected.delivery)}>Принять в Приёмке</button>
          </p>
        )}
        {scanFile ? (
          <p className="wr-scan-status">
            {scanEdo ? "Файл ЭДО" : "Скан"}: {scanPages.length > 0 ? `${scanPages.length} стр. · ` : ""}<a href={scanFile} target="_blank" rel="noreferrer">открыть</a>
          </p>
        ) : null}
        <p className="rg-hint">
          Ctrl+V — вставка блока из Excel · Enter — вниз, Tab — вправо · пустое назначение — из шапки · до {RECEIPT_LIMIT} строк
        </p>
        <div className="rg">
          <div className="rg-scroll wr-scroll" ref={scroller}>
            <table className="rg-table wr-table" aria-label="Позиции поставки">
              <thead>
                <tr>
                  <th className="rg-no wr-stick wr-stick-no">№</th>
                  {GRID_COLUMNS.map((column) => <th key={column.key} className={`wr-col-${column.key}${column.key === "article" ? " wr-stick wr-stick-article" : ""}`}>{column.label}{column.required ? " *" : ""}</th>)}
                  <th className="wr-col-act wr-stick wr-stick-act" />
                </tr>
              </thead>
              <tbody>
                {lines.map((line, row) => {
                  const done = line.accepted;
                  return <Fragment key={row}>
                    <tr className={[line.error ? "rg-row-bad" : "", done ? "wr-done" : ""].filter(Boolean).join(" ") || undefined}
                      title={lineTitle(line)}>
                      <td className="rg-no wr-stick wr-stick-no">{row + 1}</td>
                      {GRID_COLUMNS.map((column) => <td key={column.key} className={`wr-col-${column.key}${column.key === "article" ? " wr-stick wr-stick-article" : ""}`}>
                        {done ? <span className="wr-ro" title={column.key === "name" && line.upd_name ? `${line.name}\nПо УПД: ${line.upd_name}` : line[column.key]}>{column.key === "expiry_date" ? shortDate(line[column.key]) : line[column.key]}</span> : control(row, column.key, line)}
                      </td>)}
                      <td className="wr-col-act wr-stick wr-stick-act">
                        {done
                          ? <span className="wr-accepted">✓ Принято</span>
                          : !isBlankLine(line) && <>
                            <button type="button" className="rg-link wr-accept-btn" disabled={!canAccept(line) || accepting !== null || checkingRules.has(line.acceptance_id ?? "")} aria-label={`Принять строку ${row + 1}`}
                              onClick={() => {
                                const message = grnError(line);
                                const problem = message ? null : lineProblem(line, typeChoices, header, scanFile);
                                if (message || problem) patchLine(row, (current) => ({ ...current, error: message || problem!.text, problem: problem ?? undefined }));
                                else setAccepting(row);
                              }}>Принять</button>
                            <button type="button" className="rg-link" aria-label={`Убрать строку ${row + 1}`}
                              onClick={() => setLines((current) => withTrailingBlank(current.filter((_, index) => index !== row)))}>Убрать</button>
                          </>}
                      </td>
                    </tr>
                    {!done && articleLooksLikeName(line) && <tr className="wr-note-row"><td colSpan={colSpan}>
                      <span className="warning-inline">Артикул похож на наименование: в «Артикул» — код изготовителя, название — в «Наименование»</span>
                    </td></tr>}
                    {!done && !isBlankLine(line) && <tr className="wr-grn-row"><td colSpan={colSpan}>
                      <GrnFields value={line} disabled={accepting !== null} onChange={next => patchLine(row, current => ({...current, ...next, error:""}))}/>
                      {line.error && !line.learning && <p className="error-banner" role="alert">{line.error}</p>}
                    </td></tr>}
                    {!done && line.learning && <tr className="wr-note-row"><td colSpan={colSpan}>
                      <div className="wr-sub" aria-live="polite" style={{ whiteSpace: "normal" }}>
                        <span style={{ fontVariantNumeric: "tabular-nums" }}>По УПД: {line.original?.invoice_quantity || "не прочитано"} {line.original?.invoice_unit}</span>
                        {line.ruleApplied && <span className="tone-info">Применено правило поставщика</span>}
                        {line.rule?.warning && <span className="warning-inline">{line.rule.warning}</span>}
                        {line.learning.action === "deactivate" && <span>Правило будет отключено при приёмке</span>}
                        <button type="button" className="rg-link" style={{ minHeight: 40 }} disabled={accepting !== null || checkingRules.has(line.acceptance_id ?? "") || (!header.supplier_inn && !line.learning.confirm_supplier_name)}
                          onClick={() => void checkRule(row)}>{checkingRules.has(line.acceptance_id ?? "") ? "Проверяем…" : "Проверить правило"}</button>
                        {line.rule?.active && line.learning.action !== "deactivate" && <button type="button" className="rg-link" style={{ minHeight: 40 }} disabled={accepting !== null}
                          onClick={() => patchLine(row, deactivateLearning)}>Отключить правило</button>}
                        <label className="inline-select" style={{ flexDirection: "row", minHeight: 40 }}><input type="checkbox" name={`remember_${row}`} style={{ width: 20, height: 20, margin: 0, padding: 0 }} aria-label={`Запомнить для этого поставщика, строка ${row + 1}`} disabled={accepting !== null || line.original?.learning_eligible === false}
                          checked={line.learning.action === "remember"} onChange={(event) => patchLine(row, (current) => ({ ...current,
                            learning: { ...current.learning!, action: event.target.checked ? "remember" : "none" } }))} />
                          Запомнить для этого поставщика{line.rule ? " (заменить правило)" : ""}</label>
                        {!header.supplier_inn && <label className="inline-select" style={{ flexDirection: "row", minHeight: 40, overflowWrap: "anywhere" }}><input type="checkbox" name={`confirm_supplier_${row}`} style={{ width: 20, height: 20, margin: 0, padding: 0 }} aria-label={`Подтвердить поставщика по названию, строка ${row + 1}`} disabled={accepting !== null}
                          checked={line.learning.confirm_supplier_name} onChange={(event) => {
                            const confirmed = event.target.checked;
                            patchLine(row, (current) => {
                              const restored = confirmed ? current : applyLearning(current, null);
                              return { ...restored, learning: { ...restored.learning!, confirm_supplier_name: confirmed } };
                            });
                          }} />
                          Подтверждаю поставщика по названию «{header.supplier || "не указан"}»</label>}
                        {line.learning.action === "remember" && <>
                          <label className="inline-select" style={{ flexDirection: "row" }}>Количество в УПД<select name={`quantity_basis_${row}`} aria-label={`Основа количества, строка ${row + 1}`} disabled={accepting !== null}
                            style={{ width: 180, background: "var(--card)", color: "var(--foreground)", border: "1px solid var(--border)" }}
                            value={line.learning.convert_quantity ? line.learning.quantity_basis : "unchanged"}
                            onChange={(event) => patchLine(row, (current) => ({ ...current, learning: { ...current.learning!,
                              quantity_basis: event.target.value === "packs" ? "packs" : "base",
                              convert_quantity: event.target.value !== "unchanged",
                              pack_size: event.target.value === "unchanged" ? "" : current.learning!.pack_size,
                            } }))}>
                            <option value="unchanged">Не менять количество</option><option value="packs">Упаковки</option><option value="base">Единицы склада</option>
                          </select></label>
                          {line.learning.convert_quantity && <label className="inline-select" style={{ flexDirection: "row" }}>В упаковке, {line.unit || "шт"}
                            <input aria-label={`Размер упаковки, строка ${row + 1}`} inputMode="decimal" disabled={accepting !== null}
                              name={`pack_size_${row}`} autoComplete="off" style={{ width: 100, background: "var(--card)", border: "1px solid var(--border)", textAlign: "right", fontVariantNumeric: "tabular-nums" }}
                              placeholder={line.learning.quantity_basis === "packs" ? "Обязательно" : "Необязательно"} value={line.learning.pack_size} onChange={(event) => patchLine(row, (current) => ({ ...current,
                                learning: { ...current.learning!, pack_size: event.target.value } }))} />
                          </label>}
                        </>}
                      </div>
                      {line.error && <p className="error-banner" role="alert">{line.error}</p>}
                    </td></tr>}
                    {done && <tr className="wr-done-row"><td colSpan={colSpan}>
                      <span className="wr-sub">
                        <span className="wr-accepted">Принято · ГРН {done.grn} · место {done.place || "не указано"}{done.labels ? ` · этикеток ${done.labels}` : ""}</span>
                        <button type="button" className="rg-link" onClick={() => void reprint(row)}>Этикетка ещё раз</button>
                        {done.labelError && <small className="danger-text" role="alert">{done.labelError}</small>}
                      </span>
                    </td></tr>}
                    {!done && line.expected && <tr className="wr-note-row"><td colSpan={colSpan}>
                      <span className="warning-inline">ожидается в Приёмке: {line.expected}</span>
                    </td></tr>}
                  </Fragment>;
                })}
              </tbody>
            </table>
          </div>
          {error && <p className="error-banner" role="alert">{error}</p>}
          {note && <p className="page-sub" role="status">{note}</p>}
          <div className="rg-bar">
            <span className="rg-count">Строк: <b>{lines.length}</b> из {RECEIPT_LIMIT} · принято <b>{acceptedCount}</b> · к приёмке <b>{pendingCount}</b></span>
            <span className="rg-spacer" />
            <button type="button" className="secondary" onClick={onClose}>Закрыть</button>
          </div>
        </div>
      </div>
      {accepting !== null && lines[accepting] && <AcceptDialog
        line={lines[accepting]}
        warehouse={header.warehouse}
        onClose={() => setAccepting(null)}
        onAccept={(place, labels, confirm) => accept(accepting, place, labels, confirm)}
      />}
      {inReceiving && <UpdDeliveryWindow start={inReceiving} onClose={() => setInReceiving(null)}
        onDone={(done) => acceptedInReceiving(done.map((line) => line.id), inReceiving)} />}
    </PageWindow>
  );
}
