import { GrnFields } from "./GrnFields";
import { GRN_CATEGORIES, grnError, type GrnInput } from "./grn";
import { Fragment, useEffect, useLayoutEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import {
  ApiError, failureText, receivingApi,
  type DeliveryDeviation, type ReceivingLine, type UpdDeliveryLinePayload, type UpdProposal, type WarehouseReceiptScan,
} from "./api";
import { NBSP, formatDate, formatNumber } from "./format";
import { useUnsavedGuard } from "./EditSection";
import { LineQuality, NO_QUANTITY, PrefilledQuantity, ReceivingFrame, isQuantity, isZero, quantityDiff } from "./ReceivingDeliveryFields";
import { StatusChip } from "./StatusChip";
import { ReceiptLabels, type ReceiptLot } from "./LabelPrint";
import { BUSY_TITLE, PlaceHint, usePlaceHint } from "./WarehousePlaceHint";
import { PageWindow } from "./PageWindow";
import { ScanDeviceLine, useScanDevice } from "./ScanAgent";
import { useCanAct, useCanScan } from "./rights";
import { NewReading, ReplaceQuestion, ScanReadingLines, fromSheet, markedLines, offerOf, readingPrint, rereadResult, rowsPrint, scanTrouble, useScanReread, wholeReading, type ReadScan } from "./scanReread";
import { HandKey } from "./VnaHandKey";
import { ConfirmQuantity } from "./ConfirmQuantity";
import { useConfirm } from "./useConfirm";
import { useUpdScan } from "./useUpdScan";
import {
  CONFIDENCE, colorQuestion, sizeQuestion, wireQuestion, doubtful, initialRows, reassignRow, rowTargets, rowTitle, type UpdShare,
} from "./receivingByUpdLogic";

/** Артикул · наименование; without a design article the order carries the name in both — show it once. */
export function itemTitle(line: ReceivingLine) {
  return [...new Set([line.article, line.name].map((value) => (value ?? "").trim()).filter(Boolean))].join(" · ");
}

/** The GRN lots a receipt has put on stock — for «Печать этикеток». */
export function receiptLots(lines: (ReceivingLine | undefined)[]): ReceiptLot[] {
  return lines.filter((line): line is ReceivingLine => Boolean(line?.grn && line.warehouse_event_emitted)).map((line) => ({
    key: line.id, warehouse: line.warehouse, grn: line.grn!, package: line.package, title: itemTitle(line),
    quantity: `${line.fact_quantity ?? line.ordered_quantity} ${line.unit}`.trim(),
  }));
}

function readBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1] ?? "");
    reader.onerror = () => reject(new Error("Не удалось прочитать файл"));
    reader.readAsDataURL(file);
  });
}

/** SUPPLYMAP «Документ УПД/М-15 (файл)»: the scan goes to the ERP storage, its link fills the field.
 *  A link to a document kept elsewhere can still be typed by hand. */
export function DocumentField({ lineId, kind, label, value, required, disabled, onChange }: {
  lineId: string;
  kind: "upd" | "quality";
  label: string;
  value: string;
  required?: boolean;
  disabled: boolean;
  onChange: (value: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const picker = useRef<HTMLInputElement>(null);

  async function upload(file: File) {
    setBusy(true);
    setNote("");
    setError("");
    try {
      const result = await receivingApi.uploadFile(lineId, kind, {
        name: file.name, type: file.type || "application/octet-stream", base64: await readBase64(file),
      });
      onChange(result.url);
      setNote(result.file_name);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Файл не загружен");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="document-field">
      <label>{label}{required ? " *" : ""}
        <input type="text" inputMode="url" placeholder="Файл или ссылка" required={required} disabled={disabled} value={value} onChange={(event) => { setNote(""); onChange(event.target.value); }} />
      </label>
      <div className="document-actions">
        <button type="button" className="secondary" title="PDF или фото" disabled={disabled || busy} onClick={() => picker.current?.click()}>{busy ? "Загружаем…" : "Файл…"}</button>
        <input ref={picker} type="file" accept=".pdf,.jpg,.jpeg,.png" hidden aria-label={`Файл: ${label}`} disabled={disabled || busy} onChange={(event) => { const file = event.target.files?.[0]; event.target.value = ""; if (file) void upload(file); }} />
        {value.trim() && <a href={value.trim()} target="_blank" rel="noreferrer">открыть</a>}
        {note && <small className="hint">{note}</small>}
      </div>
      {error && <small className="danger-text" role="alert">{error}</small>}
    </div>
  );
}

export const pluralLines = (count: number) => `${count} ${count % 10 === 1 && count % 100 !== 11 ? "позиция" : count % 10 >= 2 && count % 10 <= 4 && (count % 100 < 12 || count % 100 > 14) ? "позиции" : "позиций"}`;

export interface ExpectedGroup {
  key: string;
  supplier: string;
  warehouse: string;
  orders: string[];
  lines: ReceivingLine[];
  from: string | null;
  to: string | null;
  /** Склад показывается, только когда у поставщика позиции на двух складах. */
  showWarehouse: boolean;
}

/** «Ожидаются»: открытые «В пути» / «Ожидание», по поставщику (и складу — одна поставка идёт на один склад),
 *  ближайшая дата ожидания первой. */
export function expectedGroups(lines: ReceivingLine[]): ExpectedGroup[] {
  const groups = new Map<string, ExpectedGroup>();
  for (const line of lines) {
    if (line.status !== "В пути" && line.status !== "Ожидание") continue;
    const supplier = line.supplier || "Без поставщика";
    const key = `${supplier}\u0000${line.warehouse}`;
    const group = groups.get(key) ?? { key, supplier, warehouse: line.warehouse, orders: [], lines: [], from: null, to: null, showWarehouse: false };
    group.lines.push(line);
    if (line.order_number && !group.orders.includes(line.order_number)) group.orders.push(line.order_number);
    if (line.expected_arrival) {
      if (!group.from || line.expected_arrival < group.from) group.from = line.expected_arrival;
      if (!group.to || line.expected_arrival > group.to) group.to = line.expected_arrival;
    }
    groups.set(key, group);
  }
  const result = [...groups.values()];
  for (const group of result) {
    group.orders.sort();
    group.showWarehouse = result.filter((other) => other.supplier === group.supplier).length > 1;
  }
  return result.sort((a, b) => (a.from ?? "9999").localeCompare(b.from ?? "9999") || a.supplier.localeCompare(b.supplier, "ru"));
}

export function expectedText(group: ExpectedGroup) {
  if (!group.from) return "срок не указан";
  return group.to && group.to !== group.from ? `ждём ${formatDate(group.from)} – ${formatDate(group.to)}` : `ждём ${formatDate(group.from)}`;
}

/** The delivery a recognised УПД is: its lines (matched first) as one group of its supplier and warehouse. */
export function proposalGroup(proposal: UpdProposal): ExpectedGroup {
  const lines = proposal.lines.map((item) => item.line);
  const days = lines.map((line) => line.expected_arrival).filter((day): day is string => Boolean(day)).sort();
  const supplier = proposal.supplier || lines[0]?.supplier || "Без поставщика";
  return {
    key: `upd\u0000${supplier}\u0000${proposal.warehouse}`, supplier, warehouse: proposal.warehouse, lines, showWarehouse: false,
    orders: [...new Set(lines.map((line) => line.order_number).filter((order): order is string => Boolean(order)))].sort(),
    from: days[0] ?? null, to: days[days.length - 1] ?? null,
  };
}

interface DeliveryRow extends GrnInput {
  line: ReceivingLine;
  ticked: boolean;
  /** «По УПД» и «Факт», как ввёл кладовщик; "" — не трогал: действует подставленное число (`documentOf`,
   *  `factOf`); `NO_QUANTITY` — стёр или ввёл не число: строку не провести. */
  document: string;
  fact: string;
  place: string;
  deviation: DeliveryDeviation;
  deviationQuantity: string;
  expiry: string;
  /** «Принять по УПД»: the УПД rows this line takes, how it was found, what to check */
  shares?: UpdShare[];
  confidence?: string;
  warnings?: string[];
  /** a hookup wire: its colours and the answer about them — `receivingByUpdLogic` */
  wire?: boolean;
  colors?: string[];
  says?: Array<[string, string[]]>;
  ticks?: boolean;
  mark?: string;
  another_wire?: Record<string, string>;
  color_checked?: boolean;
}

/** Количества строки, как их примет сервер (владелец 05.10.2026): по УПД — введённое, иначе заказанное; факт — введённый,
 *  иначе по УПД. На экране они всегда числами и числами же уходят. */
const documentOf = (row: DeliveryRow) => row.document.trim() || row.line.ordered_quantity;
const factOf = (row: DeliveryRow) => row.fact.trim() || documentOf(row);
/** Прочитанное из УПД количество под сомнением и ещё не введено: число (или "" — не прочитано), которое надо подтвердить. */
const toCheck = (row: Pick<DeliveryRow, "document" | "shares">) => row.document === NO_QUANTITY ? doubtful(row.shares) : null;
const noQuantity = (row: Pick<DeliveryRow, "line" | "document" | "fact">) => !isQuantity(documentOf(row as DeliveryRow)) || !isQuantity(factOf(row as DeliveryRow));

/** Расхождение словом, знаком и цветом. УПД против заказа («недовоз», «сверх заказа») — жёлтым, пересчитанное против УПД
 *  («недостача», «излишек») — красным; знак — в какую сторону. Те же слова — в строке под таблицей и во входном контроле. */
export interface CheckPart { word: string; amount: string; tone: "warn" | "bad"; after?: string }
/** Ноль в количестве — позиции нет в поставке: её не принимают нулём, а снимают с неё галочку. */
const NOT_ARRIVED = "не пришло — снимите галочку у строки";
export const CHECK_LEGEND = "Жёлтым — УПД против заказа: недовоз (−), сверх заказа (+). Красным — факт против УПД: недостача (−), излишек (+). "
  + "Серым — расхождения нет: число подставлено («как в заказе», «как в УПД») или введено («сосчитано»). Брак — в «Отклонении».";

/** «Сверка» строки: чем количества расходятся с заказом и УПД, а без расхождения — откуда взялся факт. */
export function deliveryCheck(row: Pick<DeliveryRow, "line" | "document" | "fact">) {
  const [document, fact] = [documentOf(row as DeliveryRow), factOf(row as DeliveryRow)];
  const ordered = quantityDiff(document, row.line.ordered_quantity) ?? 0;
  const counted = quantityDiff(fact, document) ?? 0;
  const amount = (value: number) => `${value < 0 ? "−" : "+"}${formatNumber(Math.abs(value))}${NBSP}${row.line.unit}`;
  const parts: CheckPart[] = [];
  if (noQuantity(row)) return { parts, source: "none" as const, note: [document, fact].some(isZero) ? NOT_ARRIVED : "укажите количество" };
  if (ordered) parts.push({ word: ordered < 0 ? "недовоз" : "сверх заказа", amount: amount(ordered), tone: "warn", ...(ordered < 0 ? { after: "→ дозавоз" } : {}) });
  if (counted) parts.push({ word: counted < 0 ? "недостача" : "излишек", amount: amount(counted), tone: "bad" });
  const source = row.fact.trim() ? "counted" as const : row.document.trim() ? "document" as const : "order" as const;
  return { parts, source, note: { counted: "сосчитано", document: "как в УПД", order: "как в заказе" }[source] };
}

/** Расхождения строки: каждое своим цветом. */
export function CheckParts({ parts }: { parts: CheckPart[] }) {
  return <>{parts.map((part, index) => <Fragment key={part.word}>{index > 0 && " · "}
    <span className={part.tone === "bad" ? "rcv-bad" : "rcv-warn"}>{[part.word, part.amount, part.after].filter(Boolean).join(" ")}</span></Fragment>)}</>;
}

/** Слова итога под таблицей: «недовоз у 1 · недостача у 1» — ровно те, что стоят в строках. */
const CHECK_WORDS = [["недовоз", "warn"], ["сверх заказа", "warn"], ["недостача", "bad"], ["излишек", "bad"]] as const;

const DEVIATIONS: { value: DeliveryDeviation; label: string }[] = [
  { value: "none", label: "—" },
  { value: "brak", label: "Брак" },
  { value: "peresort", label: "Пересорт" },
  { value: "no_quality_doc", label: "Нет документа качества" },
  { value: "expired", label: "Истёк срок" },
];

/** A recognised УПД the delivery is pre-filled from. */
export interface UpdDelivery {
  scan: WarehouseReceiptScan;
  proposal: UpdProposal;
  pages: number;
  edo: boolean;
}

const blankRow = (line: ReceivingLine): DeliveryRow => ({
  line, ticked: true, document: "", fact: "", place: line.storage_location ?? "", deviation: "none", deviationQuantity: "", expiry: "",
  grn_category: line.grn_category, grn_context: line.grn_context, expiry_required: line.expiry_required,
});

/** Категория строки: своя, иначе «Категория для всех» вместе с её полями. */
const grnOf = (row: DeliveryRow, common: GrnInput): GrnInput => row.grn_category
  ? { grn_category: row.grn_category, grn_context: row.grn_context, expiry_required: row.expiry_required } : common;
/** У закупных (PPM) полей категории нет обязательных — они за кнопкой «⋯»; у остальных видны сразу. */
const needsFields = (category: GrnInput["grn_category"]) => Boolean(category) && category !== "PPM";

function CategoryOptions() {
  return <>{GRN_CATEGORIES.map(([code, name]) => <option key={code} value={code}>{code} · {name}</option>)}</>;
}

/** «Принять поставку»: все позиции поставщика отмечены, количества подставлены из заказа и видны числами, УПД — по желанию.
 *  По УПД (`upd`): отмечены найденные строки с «По УПД» по раскладке, скан — документ поставки, строки УПД без пары
 *  — отдельно, любую строку УПД можно перенести на другую позицию. */
export function DeliveryPanel({ group, upd, onClose, onDone, onWarehouse, onDirty, onSending, highlight, scanAction, scanReading }: {
  group: ExpectedGroup;
  upd?: UpdDelivery;
  onClose: () => void;
  onDone: (lines: ReceivingLine[]) => void;
  /** «Принять по УПД»: строки этого УПД ждут и на другом складе — открыть ту поставку */
  onWarehouse?: (warehouse: string) => void;
  /** Есть введённое и не проведённое — окно спросит перед закрытием (`PageWindow` `dirty`). */
  onDirty?: (dirty: boolean) => void;
  /** «Принять» ушло и ждёт ответа: поставку под ним не заменяют. `perhaps` — ответа нет или строки уже изменил кто-то:
   *  позиции могли быть приняты. */
  onSending?: (sending: boolean, perhaps?: boolean) => void;
  /** «Прочитать заново» у ссылки на скан и что из этого вышло — строками под ней */
  scanAction?: ReactNode;
  scanReading?: ReactNode;
  /** Строка, ради которой открыли поставку (ссылка с главной): подсвечена и видна. */
  highlight?: string;
}) {
  const [rows, setRows] = useState<DeliveryRow[]>(() => upd
    ? initialRows(upd.proposal).map((item) => ({ ...blankRow(item.line), ...item }))
    : group.lines.map(blankRow));
  const [url, setUrl] = useState("");
  const [number, setNumber] = useState(upd?.scan.recognised.upd_number ?? "");
  const [date, setDate] = useState((upd?.scan.recognised.upd_date ?? "").slice(0, 10));
  const [commonPlace, setCommonPlace] = useState("");
  const [common, setCommon] = useState<GrnInput>({});
  // Строки, у которых поля категории открыли кнопкой «⋯».
  const [opened, setOpened] = useState<ReadonlySet<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [badLine, setBadLine] = useState("");
  const [tried, setTried] = useState(false);
  const [edited, setEdited] = useState(false);
  const [results, setResults] = useState<Map<string, ReceivingLine> | null>(null);
  const form = useRef<HTMLFormElement>(null);
  const placeHint = usePlaceHint(group.warehouse, commonPlace, rows.map((row) => row.place).filter(Boolean));
  const chosen = rows.filter((row) => row.ticked);
  const done = results !== null;
  const dirty = edited && !done;
  const updRows = upd?.proposal.rows ?? [];
  const foreign = upd ? markedLines(upd.scan).map((line) => line.sheet) : [];
  const unmatched = updRows.filter((row) => rowTargets(rows, row.index).length === 0);
  const lockedForm = busy || done;

  useUnsavedGuard(dirty, `Поставка: ${group.supplier}`);
  // До отрисовки: проведённая поставка закрывается без вопроса сразу.
  useLayoutEffect(() => { onDirty?.(dirty); }, [dirty]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (highlight) form.current?.querySelector("tr.hit")?.scrollIntoView?.({ block: "center" }); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  function edit(id: string, patch: Partial<DeliveryRow>) {
    setEdited(true);
    if (id === badLine) setBadLine("");
    setRows((current) => current.map((row) => row.line.id === id ? { ...row, ...patch } : row));
  }
  function editCommon(next: GrnInput) { setEdited(true); setCommon(next); }
  function toggleFields(key: string) {
    setOpened((current) => { const next = new Set(current); if (!next.delete(key)) next.add(key); return next; });
  }

  const unknown = chosen.filter(noQuantity);
  const unchecked = unknown.filter((row) => toCheck(row) !== null);
  // a question on an unticked line does not hold the others back, but the foot names it: without an answer it stays awaited
  const asked = done ? [] : rows.filter((row) => wireQuestion(row));
  const uncolored = asked.filter((row) => row.ticked);
  const uncategorised = chosen.filter((row) => !grnOf(row, common).grn_category);
  const show = (selector: string) => {
    const field = form.current?.querySelector<HTMLElement>(selector);
    field?.focus();
    field?.scrollIntoView?.({ block: "center" });
  };

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || done || !chosen.length || unknown.length || uncolored.length) return;
    setTried(true);
    setBadLine("");
    if (uncategorised.length) {
      setError(`Не проведено: выберите категорию ГРН у ${uncategorised.length} поз.${uncategorised.length > 1 ? " — или одну «Категорию для всех»" : ""}`);
      show(uncategorised.length > 1 && !common.grn_category ? "[data-common-category]" : `[data-category="${uncategorised[0].line.id}"]`);
      return;
    }
    const invalid = chosen.find((row) => grnError(grnOf(row, common)));
    if (invalid) {
      setError(`Не проведено. ${invalid.grn_category ? itemTitle(invalid.line) : "Категория для всех"}: ${grnError(grnOf(invalid, common))}`);
      if (invalid.grn_category) setBadLine(invalid.line.id);
      return;
    }
    setBusy(true);
    onSending?.(true);
    let perhaps = false;
    setError("");
    try {
      const lines: UpdDeliveryLinePayload[] = chosen.map((row) => {
        // The field of a doubtful row starts empty, so whatever stands in it is the storekeeper's own word.
        const read = doubtful(row.shares);
        const place = row.place.trim() || commonPlace.trim();
        const grn = grnOf(row, common);
        return {
          grn_category: grn.grn_category, grn_context: grn.grn_context ?? {}, expiry_required: grn.expiry_required ?? false,
          id: row.line.id,
          version: row.line.version,
          document_quantity: documentOf(row),
          fact_quantity: factOf(row),
          ...(upd ? { upd_rows: (row.shares ?? []).flatMap((share) => share.printed ? [share.printed] : []) } : {}),
          // each answer only to what the screen asked
          ...(row.color_checked && colorQuestion({ ...row, color_checked: false }) ? { confirm_color: true } : {}),
          ...(row.wire || row.shares?.some((share) => share.wire) ? { confirm_size: Boolean(row.color_checked && sizeQuestion({ ...row, color_checked: false })) } : {}),
          ...(read !== null ? { read_quantity: read } : {}), // for the journal: what was read beside what is accepted
          ...(place ? { storage_location: place } : {}),
          ...(row.deviation !== "none" ? { deviation: row.deviation } : {}),
          ...(row.deviation === "brak" && row.deviationQuantity.trim() ? { deviation_quantity: row.deviationQuantity.trim() } : {}),
          ...(row.deviation === "expired" && row.expiry ? { expiry_date: row.expiry } : {}),
        };
      });
      const payload = {
        lines,
        shipping_document_url: url.trim() || null,
        document_number: number.trim(),
        document_date: date || null,
        warehouse: group.warehouse,
      };
      const result = upd
        ? await receivingApi.acceptByUpd({ ...payload, scan_file: upd.scan.scan_file, recognised: upd.scan.recognised })
        : await receivingApi.acceptDelivery(payload);
      setResults(new Map(result.lines.map((line) => [line.id, line])));
      onDone(result.lines);
    } catch (reason) {
      perhaps = !(reason instanceof ApiError) || reason.status === 409 || reason.status >= 500;
      const text = reason instanceof ApiError && reason.status === 409
        ? "Строки изменились — обновите список"
        : failureText(reason, "Поставка не проведена");
      // Сервер называет строку её ID («SM-…: Место …») — на экране называем позицию и подсвечиваем её.
      const named = chosen.filter((row) => text.startsWith(row.line.legacy_id))
        .sort((a, b) => b.line.legacy_id.length - a.line.legacy_id.length)[0];
      setError(named ? `${itemTitle(named.line)}${text.slice(named.line.legacy_id.length)}` : text);
      setBadLine(named?.line.id ?? "");
    } finally {
      setBusy(false);
      onSending?.(false, perhaps);
    }
  }
  useEffect(() => { if (badLine) form.current?.querySelector("tr.bad")?.scrollIntoView?.({ block: "center" }); }, [badLine]);

  const recognised = upd?.scan.recognised;
  const invoice = recognised?.invoice_number ? `счёт ${recognised.invoice_number}${recognised.invoice_date ? ` от ${formatDate(recognised.invoice_date)}` : ""}` : "";
  const checks = chosen.map(deliveryCheck);
  const count = (test: (check: ReturnType<typeof deliveryCheck>) => boolean) => checks.filter(test).length;
  const [asOrdered, asDocument] = [count((item) => item.source === "order"), count((item) => item.source === "document")];
  const foot = !done && <>
    <p className="rcv-foot-note" id="rcv-delivery-note">
      {[
        unknown.length > unchecked.length && <span key="quantity" className="rcv-bad">не указано количество у <b>{unknown.length - unchecked.length}</b></span>,
        unchecked.length > 0 && <span key="check" className="rcv-warn">проверьте количество по документу у <b>{unchecked.length}</b></span>,
        asked.length > 0 && <span key="color" className="rcv-warn">проверьте {asked.some(sizeQuestion) ? "провод" : "цвет провода"} у <b>{asked.length}</b></span>,
        uncategorised.length > 0 && <span key="category" className="rcv-warn">не задана категория у <b>{uncategorised.length}</b></span>,
        asOrdered > 0 && <span key="order">факт как в заказе у <b>{asOrdered}</b></span>,
        asDocument > 0 && <span key="document">факт как в УПД у <b>{asDocument}</b></span>,
        ...CHECK_WORDS.map(([word, tone]) => {
          const lines = count((item) => item.parts.some((part) => part.word === word));
          return lines > 0 && <span key={word} className={tone === "bad" ? "rcv-bad" : "rcv-warn"}>{word} у <b>{lines}</b></span>;
        }),
        ...DEVIATIONS.filter((item) => item.value !== "none").map((item) => {
          const lines = chosen.filter((row) => row.deviation === item.value).length;
          return lines > 0 && <span key={item.value}>{item.label.toLocaleLowerCase("ru")} у <b>{lines}</b></span>;
        }),
      ].filter(Boolean).flatMap((part, index) => index ? [" · ", part] : [part])}
    </p>
    <button type="button" className="secondary" data-window-close="" disabled={busy} onClick={onClose}>Отмена</button>
    <button type="submit" className="primary" aria-describedby="rcv-delivery-note" disabled={busy || !chosen.length || unknown.length > 0 || uncolored.length > 0}>{busy ? "Проводим…" : `Принять ${chosen.length} поз.`}</button>
  </>;
  const columns = 11 + (upd ? 1 : 0) + (done ? 1 : 0);
  return (
    <form ref={form} className="panel rcv-win" onSubmit={(event) => void submit(event)}>
      <ReceivingFrame title={`Поставка: ${group.supplier}${group.showWarehouse ? ` (${group.warehouse})` : ""}`} close={onClose} foot={foot || undefined} error={error}
        sub={<>{group.warehouse} · {upd ? [invoice, upd.proposal.orders.length ? `заказы ${upd.proposal.orders.join(", ")}` : ""].filter(Boolean).join(" · ") || "по поставщику" : expectedText(group)}</>}
        chip={done ? <StatusChip tone="success">Проведена</StatusChip> : undefined}>
        {upd && <p className="upd-match-note">
          {upd.edo ? "Файл ЭДО" : `Скан УПД${upd.pages > 1 ? ` · ${upd.pages} стр.` : ""}`}: <a href={upd.scan.scan_file} target="_blank" rel="noreferrer">открыть</a>
          {!done && scanAction}
          {" · "}найдено в ожидании: <b>{rows.filter((row) => row.shares?.length).length}</b> из {updRows.length} строк УПД
          {unmatched.length > 0 && <> · <span className="tone-warn">без пары: {unmatched.length}</span></>}
        </p>}
        {!done && scanReading}
        {upd?.scan.missing && !done && <p className="warning-inline" role="status">{upd.scan.missing}</p>}
        {upd?.scan.remark && !done && <p className="warning-inline" role="status">{upd.scan.remark}</p>}
        {upd && upd.proposal.other_warehouses.map((other) => (
          <p key={other.warehouse} className="warning-inline">
            Ещё {other.matched} поз. этого УПД ждут на складе {other.warehouse}.{" "}
            {onWarehouse && <button type="button" className="link-button" disabled={busy} onClick={() => onWarehouse(other.warehouse)}>Открыть поставку на {other.warehouse}</button>}
          </p>
        ))}
        {done && rows.length > chosen.length && <p className="page-sub">Не пришло: {pluralLines(rows.length - chosen.length)} — в «Ожидаются» до следующей поставки.</p>}
        {!done && <div className="rcv-common">
          {upd ? <label>Поставщик по УПД<input value={recognised?.supplier || "не распознан"} readOnly /></label>
            : <DocumentField lineId={group.lines[0].id} kind="upd" label="Документ УПД" value={url} disabled={lockedForm} onChange={(value) => { setEdited(true); setUrl(value); }} />}
          <label>УПД №<input value={number} placeholder={upd ? undefined : "можно позже, по ЭДО"} disabled={lockedForm} onChange={(event) => { setEdited(true); setNumber(event.target.value); }} /></label>
          <label>Дата УПД<input type="date" value={date} disabled={lockedForm} onChange={(event) => { setEdited(true); setDate(event.target.value); }} /></label>
          <label>Категория для всех<select data-common-category="" className={!tried && !common.grn_category && uncategorised.length > 0 ? "start" : undefined} aria-label="Категория для всех" value={common.grn_category ?? ""} disabled={lockedForm} aria-invalid={tried && uncategorised.length > 1 && !common.grn_category ? true : undefined}
            onChange={(event) => editCommon({ grn_category: (event.target.value || null) as GrnInput["grn_category"], grn_context: {}, expiry_required: common.expiry_required })}>
            <option value="">Выберите категорию ГРН</option><CategoryOptions />
          </select></label>
          <label>Место для всех<input placeholder="1F4" autoComplete="off" spellCheck={false} title={placeHint.busy ? BUSY_TITLE : undefined} value={commonPlace} disabled={lockedForm} onChange={(event) => { setEdited(true); setCommonPlace(event.target.value); }} /></label>
        </div>}
        {/* После проведения место уже занято этой же поставкой — подсказка «здесь лежит другая позиция» ложная. */}
        {!done && <PlaceHint {...placeHint} place={commonPlace} onPick={(value) => { setEdited(true); setCommonPlace(value); }} />}
        {!done && needsFields(common.grn_category) && <div className="rcv-common-grn" role="group" aria-label="Поля категории для всех"><GrnFields hideCategory value={common} disabled={busy} onChange={editCommon} /></div>}
        <table className={upd ? "rcv-table with-upd" : "rcv-table"}>
          <thead><tr><th /><th>Наименование</th><th>Заказ</th><th className="num">Ждём</th>{upd && <th>Нашли</th>}<th className="num">По УПД</th><th className="num">Факт</th><th title={CHECK_LEGEND} className="rcv-legend">Сверка</th><th>Категория</th><th>Место</th><th>Отклонение</th>{done && <th>ГРН</th>}<th className="fill" aria-hidden="true" /></tr></thead>
          <tbody>
            {(done ? chosen : rows).map((row) => {
              const title = itemTitle(row.line);
              const id = row.line.id;
              const result = results?.get(id);
              const locked = lockedForm || !row.ticked;
              const confidence = row.confidence ? CONFIDENCE[row.confidence as keyof typeof CONFIDENCE] : undefined;
              const check = deliveryCheck(row);
              const doubt = row.ticked && !done ? toCheck(row) : null;
              const colour = done ? "" : wireQuestion(row);
              const grn = grnOf(row, common);
              const fields = row.ticked && !done && (needsFields(row.grn_category) || (opened.has(id) && Boolean(grn.grn_category)));
              const place = row.place.trim() || commonPlace.trim();
              return (
                <Fragment key={id}>
                  <tr className={[row.ticked || colour ? "" : "off", id === highlight ? "hit" : "", id === badLine ? "bad" : ""].filter(Boolean).join(" ") || undefined}>
                    <td className="pick"><input type="checkbox" aria-label={`Пришло: ${title}`} checked={row.ticked} disabled={lockedForm} onChange={(event) => edit(id, { ticked: event.target.checked })} /></td>
                    <td className="name"><span>{title}</span></td>
                    <td className="nowrap" data-label="Заказ">{row.line.order_number ?? ""}</td>
                    <td className="num" data-label="Ждём">{formatNumber(row.line.ordered_quantity)} {row.line.unit}</td>
                    {upd && <td className="upd-found" data-label="Нашли">
                      {confidence ? <StatusChip tone={confidence.tone} title={confidence.title}>{confidence.label}</StatusChip> : <span className="muted">нет в УПД</span>}
                      {(row.shares ?? []).length > 0 && <small className="muted">строка УПД {(row.shares ?? []).map((share) => share.index + 1).join(", ")}</small>}
                      {(row.shares ?? []).flatMap((share) => foreign[share.index] ?? []).slice(0, 1).map((sheet) => <small key={sheet} className="tone-warn">{fromSheet(sheet)}</small>)}
                      {(row.warnings ?? []).map((text) => <small key={text} className="tone-warn">{text}</small>)}
                    </td>}
                    {done ? <>
                      <td className="num" data-label="По УПД">{row.ticked ? formatNumber(documentOf(row)) : ""}</td>
                      <td className="num" data-label="Факт">{row.ticked ? formatNumber(factOf(row)) : ""}</td>
                    </> : <>
                      <td className="num" data-label="По УПД">{row.ticked
                        ? <PrefilledQuantity label={`По УПД: ${title}`} zeroHint={NOT_ARRIVED} value={row.document} fallback={row.line.ordered_quantity} check={doubt ?? undefined} disabled={locked} onChange={(document) => edit(id, { document })} />
                        : <input type="number" className="qty" aria-label={`По УПД: ${title}`} value="" readOnly disabled />}</td>
                      <td className="num" data-label="Факт">{row.ticked
                        ? <PrefilledQuantity label={`Факт: ${title}`} describedBy={`check-${id}`} zeroHint={NOT_ARRIVED} value={row.fact} fallback={documentOf(row)} check={doubt === null ? undefined : ""} disabled={locked} onChange={(fact) => edit(id, { fact })} />
                        : <input type="number" className="qty" aria-label={`Факт: ${title}`} value="" readOnly disabled />}</td>
                    </>}
                    <td id={`check-${id}`} data-label="Сверка" className={doubt !== null || colour ? "mark rcv-check" : row.ticked && check.source === "none" ? "mark rcv-bad" : "mark"}>
                      {colour ? <WireQuestion row={row} title={title} question={colour} disabled={lockedForm}
                        onConfirm={() => edit(id, { color_checked: true, ...(row.ticks ? { ticked: true } : {}) })} />
                        : row.color_checked && row.deviation !== "peresort" && !done && <><span className="muted">провод — как в заказе</span>{" "}
                          <button type="button" className="link-button" disabled={lockedForm} onClick={() => edit(id, { color_checked: false })}>изменить{" "}<span className="visually-hidden-text">провод: {title}</span></button>{" "}</>}
                      {doubt !== null ? <>
                      <span>проверьте количество по документу</span>
                      {doubt && <ConfirmQuantity text={`${formatNumber(doubt)} ${row.line.unit}`} label={`Верно, ${doubt} ${row.line.unit}: ${title}`} disabled={locked} onConfirm={() => edit(id, { document: doubt })} />}
                    </> : !row.ticked ? colour ? null : (toCheck(row) === "" ? "кол-во не прочитано" : "не пришло") : check.parts.length ? <CheckParts parts={check.parts} /> : check.note}</td>
                    {done ? <><td data-label="Категория">{row.ticked ? grn.grn_category : ""}</td><td data-label="Место">{row.ticked ? result?.storage_location || (result?.status === "Принято" ? "не разложено" : "") : ""}</td></> : <>
                      <td className="cat" data-label="Категория">
                        <select data-category={id} className={grn.grn_category ? undefined : "unset"} aria-label={`Категория ГРН: ${title}`} title={grn.grn_category ? undefined : "Задайте «Категорию для всех» выше или свою — здесь"} aria-invalid={tried && row.ticked && !grn.grn_category ? true : undefined} value={row.grn_category ?? ""} disabled={locked}
                          onChange={(event) => edit(id, { grn_category: (event.target.value || null) as GrnInput["grn_category"], grn_context: {}, expiry_required: row.expiry_required ?? false })}>
                          <option value="">{common.grn_category ? `${common.grn_category} · как для всех` : "— задайте выше или здесь"}</option><CategoryOptions />
                        </select>
                        {!needsFields(row.grn_category) && <button type="button" className="secondary small rcv-more" aria-label={`Проект и срок годности: ${title}`} title={grn.grn_category ? "Проект, срок годности" : "Сначала выберите категорию"} aria-expanded={fields} disabled={locked || !grn.grn_category} onClick={() => toggleFields(id)}>⋯</button>}
                      </td>
                      <td data-label="Место"><input className="place" autoComplete="off" spellCheck={false} placeholder={commonPlace || "1F4"} aria-label={`Место: ${title}`} value={row.place} disabled={locked} onChange={(event) => edit(id, { place: event.target.value })} /></td>
                    </>}
                    <td className="deviation" data-label="Отклонение">{done ? DEVIATIONS.find((item) => item.value === row.deviation)?.label : <>
                      <select aria-label={`Отклонение: ${title}`} value={row.deviation} disabled={locked && (lockedForm || !colour)} onChange={(event) => {
                        const deviation = event.target.value as DeliveryDeviation;
                        // Брак — по умолчанию вся строка (факт); приёмщик уменьшает до числа бракованных.
                        // the way out of the question about the colour: the reel came, it is another one and goes back
                        if (deviation === "peresort" && (colour || row.color_checked)) edit(id, { deviation, ticked: true, color_checked: false });
                        else edit(id, deviation === "brak" && !row.deviationQuantity.trim() ? { deviation, deviationQuantity: isQuantity(factOf(row)) ? factOf(row) : "" } : { deviation });
                      }}>
                        {DEVIATIONS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
                      </select>
                      {row.deviation === "brak" && <label className="rcv-defect">брак<input type="number" min="0.000001" max={isQuantity(factOf(row)) ? factOf(row) : undefined} step="any" required title={`Не больше факта: ${factOf(row)} ${row.line.unit}`} aria-label={`Кол-во брака, ${row.line.unit}: ${title}`} value={row.deviationQuantity} disabled={locked} onChange={(event) => edit(id, { deviationQuantity: event.target.value })} />{row.line.unit}</label>}
                      {row.deviation === "expired" && <input type="date" required aria-label={`Срок годности: ${title}`} title="Истёкший срок годности" value={row.expiry} disabled={locked} onChange={(event) => edit(id, { expiry: event.target.value })} />}
                      {(row.deviation === "brak" || row.deviation === "peresort" || row.deviation === "expired") && place && row.ticked && <small className="rcv-short">на полку не пойдёт</small>}
                    </>}</td>
                    {done && <td className="nowrap" data-label="ГРН">{row.ticked ? (result?.grn ? <><strong>{result.grn}</strong> <LineQuality line={result} /></> : <StatusChip status={result?.status} />) : ""}{result && Number(result.backorder_quantity) > 0 && <span className="rcv-short">недовоз −{formatNumber(result.backorder_quantity)} {result.unit} → дозавоз</span>}</td>}
                    <td className="fill" aria-hidden="true" />
                  </tr>
                  {fields && <tr className="sub"><td colSpan={columns}><div role="group" aria-label={`Поля категории: ${title}`}><GrnFields hideCategory value={grn} disabled={busy} onChange={(next) => edit(id, next)} /></div></td></tr>}
                </Fragment>
              );
            })}
          </tbody>
        </table>
        {upd && updRows.length > 0 && <UpdRowsTable foreign={foreign} rows={updRows} lines={rows} disabled={lockedForm}
          onAssign={(row, target) => { setEdited(true); setRows((current) => reassignRow(current, row, target)); }} />}
        {done && <ReceiptLabels lots={receiptLots(chosen.map((row) => results.get(row.line.id)))} />}
      </ReceivingFrame>
    </form>
  );
}

/** «Строки УПД»: где каждая строка документа — без пары первыми; «Принять как…» переносит строку на позицию. */
function UpdRowsTable({ rows, lines, disabled, foreign, onAssign }: {
  /** С какого листа строка, если он не УПД. */
  foreign: Array<string | undefined>;
  rows: UpdProposal["rows"];
  lines: DeliveryRow[];
  disabled: boolean;
  onAssign: (row: UpdProposal["rows"][number], target: string) => void;
}) {
  const ordered = [...rows].sort((a, b) => Number(rowTargets(lines, a.index).length > 0) - Number(rowTargets(lines, b.index).length > 0) || a.index - b.index);
  return (
    <section className="upd-rows" aria-label="Строки УПД">
      <h3>Строки УПД</h3>
      <div className="table-wrap">
        <table className="rcv-table plain">
          <thead><tr><th>№</th><th>Наименование в УПД</th><th>Кол-во</th><th>Позиция приёмки</th></tr></thead>
          <tbody>
            {ordered.map((row) => {
              const targets = rowTargets(lines, row.index);
              const value = targets.length === 1 ? targets[0] : targets.length > 1 ? "shared" : "";
              return (
                <tr key={row.index} className={targets.length ? "" : "upd-row-free"}>
                  <td className="num">{row.index + 1}</td>
                  <td className="name">{rowTitle(row) || "—"}{foreign[row.index] && <span className="rcv-warn"> · {fromSheet(foreign[row.index]!)}</span>}</td>
                  <td className="num">{row.quantity ? `${row.quantity} ${row.unit}` : "не прочитано"}{row.check && row.quantity && <span className="rcv-warn"> · проверьте</span>}</td>
                  <td>
                    <select aria-label={`Позиция приёмки для строки УПД ${row.index + 1}`} value={value} disabled={disabled}
                      onChange={(event) => onAssign(row, event.target.value)}>
                      <option value="">{targets.length ? "— не принимать —" : "нет в ожидании — «Склад → Поставка»"}</option>
                      {targets.length > 1 && <option value="shared" disabled>делится на {targets.length} поз.</option>}
                      {lines.map((item) => <option key={item.line.id} value={item.line.id}>{[item.line.order_number, itemTitle(item.line)].filter(Boolean).join(" · ")}</option>)}
                    </select>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

/** The question about a wire — its colour, its series and size: one press says the ordered one came, the lot is called as the
 *  order calls it. Another one came — the line goes back by «Пересорт», or its УПД row is taken off it. Only a hand presses the button, not
 *  the end of a scan (HandKey). An unticked line is asked too: the answer ticks it, unless something else holds the tick back. */
function WireQuestion({ row, title, question, disabled, onConfirm }: {
  row: DeliveryRow; title: string; question: string; disabled: boolean; onConfirm: () => void;
}) {
  const lot = (row.line.document_name ?? "").trim(); // the lot is called by the invoice's name, the row above shows the order's
  const [size, colour] = [sizeQuestion(row), colorQuestion(row)];
  const nameless = colour && !row.colors?.length;
  const came = size && !colour && row.mark ? `Пришёл ${row.mark} — верно` : !size && row.colors?.length === 1 ? `Пришёл ${row.colors[0]} — верно`
    : nameless ? "Принять без цвета в названии" : "Верно: как в заказе";
  return <>
    <span>{question}</span>{" "}
    {lot && lot !== row.line.name.trim() && <small className="muted">партия: {lot}</small>}
    <HandKey className="secondary small" disabled={disabled} onPress={onConfirm}>
      {came}<span className="visually-hidden-text">: {title}</span></HandKey>
    <small className="muted">{!nameless ? `Пришёл ${size ? "другой провод" : "другой цвет"} — отметьте «Пересорт» или примите через «Склад → Поставка»`
      : "Чтобы цвет остался в названии, примите строку во «Входном контроле»: «Паспорт и масса» → «Наименование по УПД»"}</small>
  </>;
}

/** «Принято N позиций, ГРН присвоены; недовоз → дозавоз: …»; не принятые (брак, возврат) называются отдельно;
 *  без УПД — пометка «УПД не приложен — придёт по ЭДО». */
export function deliveryDoneText(lines: ReceivingLine[]) {
  const accepted = lines.filter((line) => line.status === "Принято");
  const rest = lines.filter((line) => line.status !== "Принято");
  const backorders = lines.filter((line) => Number(line.backorder_quantity) > 0);
  const parts = [`Принято ${pluralLines(accepted.length)}, ГРН присвоены`];
  if (backorders.length) parts.push(`недовоз → дозавоз: ${backorders.map((line) => `${itemTitle(line)} ${line.backorder_quantity} ${line.unit}`).join(", ")}`);
  if (rest.length) parts.push(`не приняты: ${rest.map((line) => `${itemTitle(line)} — ${line.status}`).join(", ")}`);
  // Тот же вычисляемый `shipping_document_note`, что у одиночного ВК без УПД.
  const pending = lines.find((line) => line.shipping_document_note)?.shipping_document_note;
  if (pending) parts.push(`${pending} (внесите кнопкой «Внести УПД»)`);
  return parts.join("; ");
}

/** «Принять по УПД»: скан (сканер ПК склада, файл, «+ Страница») → распознанный УПД поверх листа ожидания → поставка
 *  этого поставщика открывается сама, с отмеченными строками. `start` — уже распознанный УПД («Склад → Поставка»),
 *  `group` — группа «Ожидаются», с которой начали (её поставщик, если в УПД он не распознан). `taken` — строки этой
 *  поставки уже приняты: новое чтение её не заполняет; `onSent` — «Принять» ушло; `onDone` — и поставка, по которой
 *  приняли (после повторного чтения — не `start`). */
export function UpdDeliveryWindow({ group, start, taken = false, onClose, onSent, onDone }: {
  group?: ExpectedGroup;
  start?: UpdDelivery;
  taken?: boolean;
  onClose: () => void;
  onSent?: () => void;
  onDone: (lines: ReceivingLine[], delivery?: UpdDelivery) => void;
}) {
  const [delivery, setDelivery] = useState<UpdDelivery | null>(start ?? null);
  const [matching, setMatching] = useState(false);
  const [error, setError] = useState("");
  const [empty, setEmpty] = useState("");
  const accepted = useRef(false);
  const [dirty, setDirty] = useState(false);
  const [confirm, confirmWindow] = useConfirm();
  const fileInput = useRef<HTMLInputElement>(null);

  // the latest reading of the document; `fresh` — a new one the delivery is not filled from: `offer` — it may be, after a
  // yes (untouched rows — one question, typed values — a button), else it stands beside
  const [reading, setReading] = useState<ReadScan | null>(null);
  const [fresh, setFresh] = useState<{ answer: ReadScan; text: string; offer: boolean } | null>(null);
  // positions of this УПД are, or may be, accepted: a new reading only stands beside, it never fills the delivery
  const [sentOnce, setSentOnce] = useState(false);
  const takenRef = useRef(false);
  takenRef.current = takenRef.current || taken || sentOnce;
  const [version, setVersion] = useState(0);
  const sending = useRef(false);
  const gone = useRef(false);
  useEffect(() => { gone.current = false; return () => { gone.current = true; }; }, []);
  const dirtyRef = useRef(dirty);
  dirtyRef.current = dirty;
  const deliveryRef = useRef(delivery);
  deliveryRef.current = delivery;
  const reread = useScanReread(receivingApi.updScan.scanJob, "/api/receiving/upd/scan-reread");

  async function propose(scan: WarehouseReceiptScan, pages: number, edo: boolean, warehouse?: string) {
    setMatching(true);
    setError("");
    setEmpty("");
    try {
      const proposal = await receivingApi.updProposal(scan, { warehouse: warehouse ?? group?.warehouse, supplier: group?.supplier });
      if (gone.current || sending.current) return;
      if (!proposal.lines.length) {
        setDelivery(null);
        setEmpty(`${scan.remark ? `${scan.remark}. ` : ""}В листе ожидания нет позиций ${scan.recognised.supplier ? `поставщика «${scan.recognised.supplier}»` : "этого УПД"}${scan.recognised.invoice_number ? ` и счёта ${scan.recognised.invoice_number}` : ""} — оформите поставку в «Склад → Поставка».`);
        return;
      }
      setDelivery({ scan, proposal, pages, edo });
    } catch (reason) {
      setError(failureText(reason, "УПД не сопоставлен с листом ожидания"));
    } finally {
      setMatching(false);
    }
  }

  const canScan = useCanScan();
  const device = useScanDevice();
  const scan = useUpdScan(receivingApi.updScan, (answer: ReadScan, pages) => {
    setReading(answer);
    setFresh(null);
    if (answer.settled) reread.say({ file: answer.scan_file, ...rereadResult(answer, false) });
    else if (answer.foreign) { setEmpty(""); setFresh({ answer, text: "", offer: false }); }
    else void propose(answer, pages, false);
  });
  // whoever accepts the delivery by hand may have its scan read again
  const canReread = useCanAct("receiving");
  const scanned = reading ?? delivery?.scan ?? null;
  const rereadable = scan.lost?.file ?? scanned?.scan_file ?? "";
  /** An ЭДО file is read whole by the server: there is no scan to read again. */
  const edo = !scan.lost && !scan.pages.length && Boolean(scan.edo || delivery?.edo || start?.edo);

  /** The new reading fills the delivery again (asked before: `rereadScan`, `applyOffer`) — never over typed values (`force`: the person agreed), never
   *  when its positions are or may be accepted. A late proposal for a delivery that is no longer on the screen is dropped. */
  async function refill(answer: ReadScan, text: string, force = false) {
    const open = deliveryRef.current;
    const waits = () => takenRef.current || sending.current || (!force && dirtyRef.current);
    if (waits()) { setFresh({ answer, text, offer: true }); return; }
    if (!open) { await propose(answer, Math.max(1, scan.pages.length), false); return; }
    setMatching(true);
    try {
      const proposal = await receivingApi.updProposal(answer, { warehouse: open.proposal.warehouse, supplier: group?.supplier });
      if (gone.current || deliveryRef.current !== open) return;
      if (waits()) { setFresh({ answer, text, offer: true }); return; }
      setFresh(null);
      if (!proposal.lines.length) {
        reread.say({ file: answer.scan_file, tone: "warn", text: "По новому чтению в листе ожидания нет позиций — поставка оставлена как была" });
        return;
      }
      setDelivery({ scan: answer, proposal, pages: open.pages, edo: false });
      setVersion((current) => current + 1);
      setDirty(false);
    } catch (reason) {
      if (deliveryRef.current === open) reread.say({ file: answer.scan_file, tone: "bad", text: failureText(reason, "УПД не сопоставлен с листом ожидания") });
    } finally {
      setMatching(false);
    }
  }

  async function rereadScan() {
    const target = scan.lost;
    const open = deliveryRef.current;
    let answer: ReadScan | undefined = target?.read;
    let earlier = false;
    if (!answer) {
      const done = await reread.read(rereadable);
      if (!done || deliveryRef.current !== open) return;
      ({ answer, earlier } = done);
    }
    const said = { file: rereadable, ...rereadResult(answer, earlier) };
    if (answer.settled) { reread.say(said); return; }
    if (target && !target.pages) {
      const joined = await scan.resume([...target.before, answer]);
      if (joined) reread.say({ ...said, file: joined.scan_file });
      return;
    }
    scan.found();
    setFresh(null);
    reread.say(said);
    setReading(answer);
    if (answer.foreign) { setFresh({ answer, text: "", offer: false }); return; } // a sheet is no УПД: a question, nothing is filled
    if (open && readingPrint(answer) === readingPrint(open.scan)) return;
    // the warehouse window's rule: nothing was laid yet — filled at once; laid rows give way only after a yes
    if (!open || (!open.scan.lines.length && !dirtyRef.current)) await refill(answer, said.text);
    else setFresh({ answer, text: said.text, offer: answer.lines.length > 0 });
  }

  /** «Внести всё»: the delivery that would have opened without the question — at once when none is filled yet, else by the same yes. */
  async function placeWhole(answer: ReadScan) {
    const open = deliveryRef.current;
    if (open && (open.scan.lines.length || dirtyRef.current)) { setFresh({ answer, text: answer.foreign?.words ?? "", offer: true }); return; }
    setFresh(null);
    await refill(wholeReading(answer), "");
  }

  async function applyOffer(answer: ReadScan, text: string) {
    const open = deliveryRef.current;
    if (await confirm({ title: "Заполнить по новому чтению?", text: "Введённое в этой поставке не проведено — оно пропадёт.", action: "Заполнить заново", danger: true })
      && deliveryRef.current === open) await refill(wholeReading(answer), text, true);
  }

  const phone = typeof window.matchMedia === "function" && window.matchMedia("(pointer: coarse)").matches;
  const busy = scan.scanning || matching;
  const rereadKey = canReread && rereadable && !edo ? <>{" · "}<HandKey className="link-button" disabled={busy || Boolean(reread.running)}
    onPress={() => void rereadScan()}>Прочитать заново</HandKey></> : null;
  const trouble = scanned ? scanTrouble(scanned) : "";
  const besideShown = Boolean(fresh && (takenRef.current || !fresh.offer));
  const asking = fresh?.offer && delivery && !takenRef.current && !dirty && !sending.current && !matching && !confirmWindow ? fresh : null;
  const asked = fresh?.answer.foreign && offerOf(fresh.answer) ? fresh.answer : null;
  const askedLaid = Boolean(asked && delivery && rowsPrint(asked.lines) === rowsPrint(delivery.scan.lines));
  const askedFree = Boolean(asked) && !askedLaid && !takenRef.current && !matching && !reread.running;
  const readingLines = <>
    <ScanReadingLines reread={reread} file={rereadable} trouble={trouble} others={!canReread && !edo && Boolean(scan.lost || trouble)} said={!besideShown} />
    {fresh && (besideShown ? <NewReading answer={fresh.answer} text={fresh.text} ending={askedLaid ? "Эти строки уже в поставке" : undefined}
      onPlace={askedFree ? () => void placeWhole(fresh.answer) : undefined} />
      : dirty && !reread.running && <p className="upd-match-note">Введённое вами не заменено.{" "}
        <button type="button" className="secondary small" disabled={matching} onClick={() => void applyOffer(fresh.answer, fresh.text)}>Заполнить по новому чтению…</button></p>)}
  </>;
  // На связи ровно один сканер — «Сканировать» возьмёт его без лишнего шага. Их несколько и ни один не выбран, или нет ни
  // одного — отключена и говорит почему, а главная кнопка ведёт к тому, что можно сделать сейчас.
  const noScanner = !canScan || device.chosen || device.only ? ""
    : device.checking ? "Проверяем сканеры…"
    : device.available === null ? "Сканировать нельзя: список сканеров недоступен — проверьте связь с ERP"
    : device.available > 1 ? "Сканировать нельзя: сканер не выбран"
    : "Сканировать нельзя: сканеров в сети нет";
  const canChoose = Boolean(noScanner) && !device.checking && (device.available ?? 0) > 1;
  const fileFirst = !canScan || (Boolean(noScanner) && !device.checking && !canChoose);
  const taking = busy || Boolean(reread.running);
  const scanKey = canScan && <button type="button" className={noScanner && !device.checking ? "secondary" : "primary"} disabled={taking || Boolean(noScanner)}
    aria-describedby={noScanner ? "rcv-no-scanner" : undefined} onClick={() => void scan.fromScanner(scan.pages.length === 0)}>{scan.pages.length > 0 ? "+ Страница" : "Сканировать"}</button>;
  const fileKey = <button type="button" className={fileFirst ? "primary" : "secondary"} disabled={taking} onClick={() => fileInput.current?.click()}>{scan.scanning && !scan.status ? "Разбираем УПД…" : "Файл…"}</button>;

  return (
    <PageWindow label="Принять по УПД" size="table" dirty={Boolean(delivery) && dirty} close={() => { if (!busy || accepted.current) onClose(); }}>
      {scan.agentDialogs()}
      {delivery ? (
        <DeliveryPanel key={`${delivery.scan.scan_file}:${delivery.proposal.warehouse}:${version}`} group={proposalGroup(delivery.proposal)} upd={delivery}
          onClose={onClose} onDone={(lines) => { accepted.current = true; setSentOnce(true); setFresh(null); reread.stop(); onDone(lines, delivery); }}
          onDirty={setDirty} onSending={(value, perhaps) => { sending.current = value; if (value) onSent?.(); if (perhaps) setSentOnce(true); }} scanAction={rereadKey} scanReading={readingLines}
          onWarehouse={(warehouse) => void (async () => {
            if (dirty && !await confirm({ title: `Открыть поставку на ${warehouse}?`, text: `Введённое по складу ${delivery.proposal.warehouse} не проведено — оно пропадёт.`, action: `Открыть ${warehouse}`, danger: true })) return;
            reread.stop();
            setFresh(null);
            void propose(delivery.scan, delivery.pages, delivery.edo, warehouse);
          })()} />
      ) : (
        <section className="panel rcv-win">
          <ReceivingFrame title="Принять по УПД" sub={group && `${group.supplier} · ${group.warehouse}`} close={() => { if (!busy) onClose(); }} error={error} foot={<>
            <p className="rcv-foot-note" id="rcv-no-scanner" role="status">{noScanner}
              {canScan && fileFirst && <> · <button type="button" className="link-button" disabled={busy} onClick={device.openGuide}>Как подключить сканер</button></>}
            </p>
            <button type="button" className="secondary" disabled={scan.scanning} onClick={onClose}>Отмена</button>
            {noScanner && !device.checking ? <>{scanKey}{fileKey}</> : <>{fileKey}{scanKey}</>}
            {canChoose && <button type="button" className="primary" disabled={busy} onClick={device.openPicker}>Выбрать сканер…</button>}
          </>}>
            <p className="page-sub">Отсканируйте УПД или выберите файл (PDF, фото, ЭДО XML/ZIP) — поставка из листа ожидания откроется сама.</p>
            <ScanDeviceLine state={device} />
            <input ref={fileInput} type="file" hidden multiple aria-label="Файл УПД" accept=".pdf,.xml,.zip,image/*,application/xml,text/xml,application/zip" {...(phone ? { capture: "environment" as const } : {})}
              onChange={(event) => { const files = Array.from(event.target.files ?? []); event.target.value = ""; if (files.length) void scan.fromFiles(files); }} />
            {(scan.statusText || matching) && <p className={`wr-scan-status${scan.error ? " error" : ""}`} role="status">
              {matching ? "Ищу позиции в листе ожидания…" : scan.statusText}
              {scan.status ? <> <a href="#" onClick={(event) => { event.preventDefault(); scan.cancel(); }}>Отменить</a></> : null}
            </p>}
            {rereadable && !edo && <p className="upd-match-note">Скан УПД: <a href={rereadable} target="_blank" rel="noreferrer">открыть</a>{rereadKey}</p>}
            {!scan.scanning && readingLines}
            {empty && <div className="warning-inline" role="status">{empty}</div>}
          </ReceivingFrame>
        </section>
      )}
      {asking && delivery && <ReplaceQuestion count={delivery.scan.lines.length} answer={asking.answer} text={asking.text}
        also="Отметки и количества поставки заполнятся по ним."
        onKeep={() => setFresh({ ...asking, offer: false })}
        onReplace={() => { setFresh({ ...asking, offer: false }); void refill(wholeReading(asking.answer), asking.text); }} />}
      {confirmWindow}
    </PageWindow>
  );
}
