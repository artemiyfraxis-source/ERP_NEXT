import { GrnFields } from "./GrnFields";
import { grnError, type GrnInput } from "./grn";
import { useEffect, useId, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { AutoTextarea } from "./AutoTextarea";
import { failureText, receivingApi, type ReceivingLine, type ReceivingQuery } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { formatDate, formatNumber } from "./format";
import { useUnsavedGuard } from "./EditSection";
import { setUrlParam, urlParam, useUrlChoice } from "./navigation";
import { shopToday } from "./serverTime";
import { StatusChip } from "./StatusChip";
import { openPrintSheet } from "./print";
import { useCanPrint } from "./rights";
import { ReceiptLabels } from "./LabelPrint";
import { projectLabel, useInternalProjects } from "./internalProjects";
import { usePurposeLabel } from "./purposeLabels";
import { VIA_LABELS, purchasingItemsApi, type ItemBrief } from "./purchasingItemsApi";
import { SupplierReturnPanel } from "./SupplierReturnPanel";
import { BUSY_TITLE, PlaceHint, usePlaceHint } from "./WarehousePlaceHint";
import { LoadMore } from "./LoadMore";
import { PageWindow } from "./PageWindow";
import { useConfirm } from "./useConfirm";
import { LineQuality, PrefilledQuantity, QuantityField, ReceivingFrame, isQuantity, lineIssues, quantityDiff, updTitle } from "./ReceivingDeliveryFields";
import { sumQuantities } from "./receivingByUpdLogic";
import {
  CheckParts, DeliveryPanel, DocumentField, UpdDeliveryWindow, deliveryCheck, deliveryDoneText, expectedGroups, expectedText, itemTitle, pluralLines,
  receiptLots, type ExpectedGroup,
} from "./ReceivingDelivery";

export { deliveryDoneText, expectedGroups } from "./ReceivingDelivery";

const BRAK = "Механическое повреждение / брак";
const MANUAL_CHECKS = [
  BRAK,
  "Не тот товар (несоответствие счету)",
];

/** «Механическое повреждение / брак: 3 шт»; брак, принятый до учёта количества, — «кол-во не указано». */
function natureText(line: ReceivingLine, item: string) {
  return item === BRAK ? `${item}: ${line.defect_quantity ? `${line.defect_quantity} ${line.unit}` : "кол-во не указано"}` : item;
}

const COLUMNS: DataColumn<ReceivingLine>[] = [
  { key: "legacy_id", title: "ID", value: (line) => line.legacy_id, hidden: true },
  { key: "name", title: "Наименование", value: (line) => itemTitle(line), wrap: true, grow: true, minWidth: 200 },
  { key: "supplier", title: "Поставщик", value: (line) => line.supplier, filter: true },
  { key: "order", title: "№ заказа", value: (line) => line.order_number ?? "" },
  { key: "expected", title: "Ожид. дата", value: (line) => line.expected_arrival ?? "" },
  { key: "purpose", title: "Назначение", value: (line) => line.purpose, filter: true, wrap: true, width: 140, hidden: true },
  { key: "goal", title: "Проект", value: (line) => projectLabel(line.goal), filter: true, wrap: true, width: 140, hidden: true },
  { key: "ordered", title: "Заказано", value: (line) => line.ordered_quantity, numeric: true, render: (line) => `${line.ordered_quantity} ${line.unit}` },
  { key: "status", title: "Статус", value: (line) => line.status, filter: true, render: (line) => <StatusChip status={line.status} /> },
  { key: "document", title: "УПД", value: (line) => [line.document_number, formatDate(line.document_date)].filter(Boolean).join(" от ") || (line.shipping_document_note ? "ждём по ЭДО" : ""), wrap: true, width: 100 },
  { key: "grn", title: "ГРН", value: (line) => line.grn ? `${line.grn}${line.package ? ` / ${line.package}` : ""}` : "" },
  { key: "quality_state", title: "Качество", value: (line) => line.quality_state ?? "", render: (line) => <LineQuality line={line} quietLegacy /> },
  { key: "location", title: "Место", value: (line) => line.storage_location ?? "", hidden: true },
  { key: "warehouse", title: "Склад", value: (line) => line.warehouse, filter: true, hidden: true },
  { key: "series", title: "Партия поставщика", value: (line) => line.series, hidden: true },
  { key: "fact", title: "Факт", value: (line) => line.fact_quantity ?? "", numeric: true, hidden: true },
  { key: "defect", title: "Брак", value: (line) => line.defect_quantity ?? "", numeric: true, hidden: true },
  { key: "verdict", title: "Вердикт", value: (line) => line.verdict ?? "", filter: true, hidden: true },
];

/** Быстрый отбор очереди — на сервере (`preset` / `status`), чтобы отбор работал дальше первой страницы. */
const QUEUE_CHIPS: { label: string; query: ReceivingQuery }[] = [
  { label: "В пути", query: { status: ["В пути"] } },
  { label: "Ожидание", query: { status: ["Ожидание"] } },
  { label: "Карантин", query: { status: ["Карантин"] } },
  { label: "Принято, не разложено", query: { preset: "to_stock" } },
  { label: "На складе", query: { preset: "done" } },
  { label: "Возврат", query: { status: ["Возврат"] } },
  { label: "Архив ВК", query: { preset: "archive" } },
];

/** Эти очереди целиком входят в «открытое» (`waiting`), по ним счётчик на чипе известен без лишнего запроса. */
const COUNTED_CHIPS = new Set(["В пути", "Ожидание", "Карантин"]);

/** «Внести УПД»: all but «Архив ВК» and «Возврат» — УПД по ЭДО приходит и после приёмки. */
const UPD_STATUSES = new Set(["В пути", "Ожидание", "Карантин", "Принято"]);

/** Сколько строк рабочей очереди листает ссылка на строку, прежде чем сказать «не найдена». */
const LINK_SEARCH_ROWS = 2000;

/** Чип, где у строки своё место: раскладывают прямо в очереди, не открывая окно на каждую позицию. */
const TO_STOCK = "Принято, не разложено";
const CHIP_NAMES = ["", ...QUEUE_CHIPS.map((item) => item.label)];
const EMPTY_TEXT: Record<string, string> = {
  "": "Поставок для приёмки пока нет.", "В пути": "В пути ничего нет.", "Ожидание": "Ничего не ждёт решения.",
  "Карантин": "В карантине ничего нет.", [TO_STOCK]: "Всё принятое разложено.",
};
/* Вид очереди зависит от группировки и чипа, а таблица одна (поиск, выбор строк и отбор целы): колонка, которая в этом виде
   спрятана или показана иначе, встаёт под своим ключом, и настройка человека у каждого вида своя.
   По заказу — поставщик и № заказа уже в заголовке группы: спрятаны, есть в «Колонках» и в Excel.
   «Принято, не разложено» — вместо срока, заказанного и статуса факт, склад и место с кнопкой. */
const IN_GROUP_LINE = ["supplier", "order"];
const PLACE_HIDDEN = ["expected", "ordered", "status"];
const PLACE_SHOWN = ["grn", "fact", "warehouse", "location"];
const hiddenVariant = (column: DataColumn<ReceivingLine>, view: string): DataColumn<ReceivingLine> => ({ ...column, key: `${column.key}@${view}`, hidden: true, export: true });
const shownVariant = (column: DataColumn<ReceivingLine>, view: string): DataColumn<ReceivingLine> => ({ ...column, key: `${column.key}@${view}`, hidden: undefined });

function viewColumns(byOrder: boolean, toStock: boolean): DataColumn<ReceivingLine>[] {
  const columns = COLUMNS.map((column) => byOrder && IN_GROUP_LINE.includes(column.key) ? hiddenVariant(column, "group")
    : toStock && PLACE_HIDDEN.includes(column.key) ? hiddenVariant(column, "place") : column);
  if (!toStock) return columns;
  const placing = PLACE_SHOWN.map((key) => shownVariant(COLUMNS.find((column) => column.key === key)!, "place"));
  const rest = columns.filter((column) => !PLACE_SHOWN.includes(column.key));
  const name = rest.findIndex((column) => column.key === "name") + 1;
  return [...rest.slice(0, name), ...placing, ...rest.slice(name)];
}

const QUEUE_KEY = "receiving-v3";
/** Таблица решает, что спрятано, один раз при открытии: колонки других видов записываем в сохранённый вид заранее,
 *  каждую — по её умолчанию; выбор человека остаётся. */
function seedQueueLayout() {
  try {
    const saved = JSON.parse(window.localStorage.getItem(`erp-table:${QUEUE_KEY}`) ?? "{}") as { hidden?: string[]; known?: string[] };
    const known = new Set(saved.known ?? (saved.hidden ? COLUMNS.map((column) => column.key) : []));
    const all = [COLUMNS, viewColumns(true, true), viewColumns(true, false), viewColumns(false, true)].flat();
    const fresh = all.filter((column) => !known.has(column.key));
    if (!fresh.length) return;
    window.localStorage.setItem(`erp-table:${QUEUE_KEY}`, JSON.stringify({ ...saved,
      hidden: [...new Set([...(saved.hidden ?? []), ...fresh.filter((column) => column.hidden).map((column) => column.key)])],
      known: [...new Set([...known, ...all.map((column) => column.key)])] }));
  } catch { /* без хранилища браузера — вид по умолчанию */ }
}

const GROUPS: Record<string, ((line: ReceivingLine) => string) | undefined> = {
  "": undefined,
  supplier: (line) => line.supplier || "Без поставщика",
  order: (line) => line.order_number ? `Заказ ${line.order_number}` : "Без номера заказа",
};

/** Заголовок группы «по заказу»: заказ · поставщик первой строки. */
function orderGroupLabel(name: string, rows: ReceivingLine[]) {
  const supplier = rows[0]?.supplier;
  return supplier ? `${name} · ${supplier}` : name;
}

/** «УПД № 771 от 04.10.2026 внесён: 6 позиций»; без номера и даты — «Файл УПД внесён…». */
export function updDoneText(payload: { url: string; number: string; date: string }, count: number) {
  const number = payload.number.trim();
  const named = number || payload.date;
  const head = named
    ? `УПД${number ? ` № ${number}` : ""}${payload.date ? ` от ${formatDate(payload.date)}` : ""}`
    : "Файл УПД";
  return `${head} внесён: ${pluralLines(count)}`;
}

/** «Внести УПД»: один документ на выбранные позиции заказа (остальные можно отметить другим УПД). */
function UpdPanel({ rows, busy, error, onSubmit, onClose }: {
  rows: ReceivingLine[];
  busy: boolean;
  error: string;
  onSubmit: (payload: { url: string; number: string; date: string }) => void;
  onClose: () => void;
}) {
  const [url, setUrl] = useState("");
  const [number, setNumber] = useState("");
  const [date, setDate] = useState("");
  const ids = rows.slice(0, 8).map((line) => line.legacy_id).join(", ");
  const filled = Boolean(url.trim() || number.trim() || date);
  useUnsavedGuard(filled, "Внести УПД");
  return (
    <PageWindow label="Внести УПД" size="m" dirty={filled} close={onClose}>
      <form className="panel rcv-win" onSubmit={(event) => { event.preventDefault(); onSubmit({ url, number, date }); }}>
        <ReceivingFrame title={`УПД для ${rows.length} позиций`} sub={`${ids}${rows.length > 8 ? ` и ещё ${rows.length - 8}` : ""}`} close={onClose} error={error} foot={<>
          <p className="rcv-foot-note" />
          <button type="button" className="secondary" data-window-close="" disabled={busy} onClick={onClose}>Отмена</button>
          <button type="submit" className="primary" disabled={busy || !filled}>{busy ? "Вносим…" : `Внести УПД в ${pluralLines(rows.length)}`}</button>
        </>}>
          <div className="rcv-common upd-only">
            <DocumentField lineId={rows[0].id} kind="upd" label="Документ УПД/М-15" value={url} disabled={busy} onChange={setUrl} />
            <label>№ УПД/М-15<input value={number} disabled={busy} onChange={(event) => setNumber(event.target.value)} /></label>
            <label>Дата УПД/М-15<input type="date" value={date} disabled={busy} onChange={(event) => setDate(event.target.value)} /></label>
          </div>
        </ReceivingFrame>
      </form>
    </PageWindow>
  );
}

const NEAREST = 4;

/** «Ожидаются»: ближайшие четыре поставщика, остальные — по ссылке; очередь остаётся на первом экране. */
function ExpectedBlock({ groups, readOnly, loading, onAccept, onUpd }: {
  groups: ExpectedGroup[];
  readOnly: boolean;
  loading: boolean;
  onAccept: (group: ExpectedGroup) => void;
  onUpd: (group: ExpectedGroup) => void;
}) {
  const [all, setAll] = useState(false);
  if (!groups.length) return null;
  const rest = groups.length - NEAREST;
  return (
    <section className="panel rcv-expected" aria-label="Ожидаются">
      <div className="rcv-expected-head">
        <h2>Ожидаются</h2><span className="rcv-sub">{groups.length} {pluralLines(groups.length).endsWith("я") ? "поставщик" : pluralLines(groups.length).endsWith("и") ? "поставщика" : "поставщиков"}</span>
        {rest > 0 && <button type="button" className="link-button" aria-expanded={all} onClick={() => setAll(!all)}>{all ? "Только ближайшие" : `Показать ещё ${rest}`}</button>}
      </div>
      <ul>
        {(all ? groups : groups.slice(0, NEAREST)).map((group) => {
          const text = `${group.supplier}${group.showWarehouse ? ` (${group.warehouse})` : ""}`;
          return (
            <li key={group.key}>
              <span className="rcv-expected-text" title={group.orders.join(", ") || undefined}>
                <strong>{text}</strong> · {group.lines.length} поз.{group.orders.length > 0 && <> · {group.orders.join(", ")}</>}
              </span>
              <span className="rcv-expected-when">{expectedText(group)}</span>
              {!readOnly && <span className="rcv-expected-acts">
                <button type="button" className="secondary small" disabled={loading} aria-label={`По УПД: ${group.supplier}`} title="Отсканировать УПД этого поставщика — строки отметятся сами" onClick={() => onUpd(group)}>По УПД</button>
                <button type="button" className="secondary small" disabled={loading} onClick={() => onAccept(group)}>Принять поставку</button>
              </span>}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/** Место строки «Принято, не разложено» прямо в очереди: Enter или «Разложить», дальше — следующее поле. Ошибка — под полем,
 *  набранное остаётся. `drafts` держит набранное, пока строка на экране не была (другой чип, поиск). */
function PlaceCell({ line, drafts, onPlace }: {
  line: ReceivingLine; drafts: Map<string, string>; onPlace: (line: ReceivingLine, location: string) => Promise<void>;
}) {
  const [text, setText] = useState(drafts.get(line.id) ?? line.storage_location ?? "");
  const [state, setState] = useState<"" | "busy" | "done">("");
  const [error, setError] = useState("");
  const hint = usePlaceHint(line.warehouse, text);
  const free = hint.hint?.next ? `${hint.hint.shelf}${hint.hint.next}` : "";
  const type = (value: string) => { setText(value); setError(""); drafts.set(line.id, value); };
  async function run(field: HTMLInputElement | null) {
    const place = text.trim();
    if (!place || state) return;
    const fields = [...(field?.closest("table")?.querySelectorAll<HTMLInputElement>("[data-place]") ?? [])];
    const next = field ? fields.slice(fields.indexOf(field) + 1).find((item) => !item.disabled) : undefined;
    setState("busy");
    setError("");
    next?.focus();
    try { await onPlace(line, place); drafts.delete(line.id); setState("done"); }
    catch (reason) { setState(""); setError(failureText(reason, "Не разложено")); }
  }
  const title = itemTitle(line);
  return <div onClick={(event) => event.stopPropagation()}>
    <div className="rcv-row-place">
      <input data-place={line.id} autoComplete="off" spellCheck={false} placeholder="1F4" aria-label={`Место: ${title}, ${line.legacy_id}`} aria-invalid={error ? true : undefined} title={hint.busy ? BUSY_TITLE : undefined}
        value={text} disabled={state !== ""} onChange={(event) => type(event.target.value)}
        onKeyDown={(event) => { if (event.key === "Enter" && !event.nativeEvent.isComposing) { event.preventDefault(); void run(event.currentTarget); } }} />
      <button type="button" className={text.trim() ? "primary small" : "secondary small"} disabled={!text.trim() || state !== ""} aria-label={`Разложить: ${title}, ${line.legacy_id}`}
        onClick={(event) => void run(event.currentTarget.parentElement?.querySelector("input") ?? null)}>{state === "busy" ? "Кладём…" : state === "done" ? "На месте" : "Разложить"}</button>
    </div>
    {error ? <div className="rcv-row-hint rcv-bad" role="alert">{error}</div>
      : !state && text.trim() && (hint.missing ? <div className="rcv-row-hint rcv-warn" role="status">{hint.missing}</div>
        : hint.hint && <div className="rcv-row-hint" role="status">
          {hint.busy && <span className="rcv-warn" title={BUSY_TITLE}>место занято · </span>}
          {free && free !== text.trim().toUpperCase() ? <>свободно <button type="button" className="link-button" title={`Подставить ${free}`} onClick={() => type(free)}>{free}</button></> : !hint.busy && "место свободно"}
        </div>)}
  </div>;
}

/** `readOnly` — «режим просмотра» (ID-6): the queue is read; no inspection, placement or new ВК
 *  (SUPPLYMAP: «Приёмка — просмотр» has no canReceive). */
export function ReceivingPage({ readOnly = false }: { readOnly?: boolean } = {}) {
  const [lines, setLines] = useState<ReceivingLine[]>([]);
  const [busy, setBusy] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [returning, setReturning] = useState(false);
  const [lineItems, setLineItems] = useState<Record<string, ItemBrief>>({});
  const [group, setGroup] = useState("order");
  const [updRows, setUpdRows] = useState<ReceivingLine[] | null>(null);
  const [notice, setNotice] = useState("");
  // Отбор — в адресе (`?chip=`): F5 и ссылка с главной открывают ту же очередь.
  const [chip, setChip] = useUrlChoice<string>("chip", CHIP_NAMES, "");
  const [waiting, setWaiting] = useState<ReceivingLine[]>([]);
  const [waitingState, setWaitingState] = useState<"loading" | "ready" | "failed">("loading");
  // Отбор, чьи строки сейчас в `lines`: сразу после смены чипа там ещё прежние.
  const [loadedChip, setLoadedChip] = useState<string | null>(null);
  const loaded = loadedChip === chip;
  const [loadError, setLoadError] = useState("");
  // `?line=` — строка, которую назвала ссылка: открывается один раз и уходит из адреса.
  const [linked, setLinked] = useState(() => urlParam("line"));
  const [highlight, setHighlight] = useState("");
  const [placed, setPlaced] = useState<{ count: number; last: string } | null>(null);
  const [confirm, confirmWindow] = useConfirm();
  const [delivery, setDelivery] = useState<ExpectedGroup | null>(null);
  const [deliveryDirty, setDeliveryDirty] = useState(false);
  // «Принять по УПД»: окно скана; `group` — группа «Ожидаются», с которой начали (null — кнопка в шапке).
  const [byUpd, setByUpd] = useState<{ group: ExpectedGroup | null } | null>(null);
  // Карточка строки (ВК, размещение, акты) — окном поверх очереди (владелец 14.10: «всё, что править, — окнами»).
  const [openId, setOpenId] = useState("");
  const openLine = openId ? lines.find((line) => line.id === openId) : undefined;
  const chipRef = useRef("");
  chipRef.current = chip;

  useEffect(() => {
    const listener = () => { const line = urlParam("line"); if (line) setLinked(line); };
    window.addEventListener("popstate", listener);
    return () => window.removeEventListener("popstate", listener);
  }, []);

  // Строка ушла из очереди после действия (другой отбор, ревизия ВК) — окно закрывается, итог — на странице.
  useEffect(() => { if (openId && !openLine) setOpenId(""); }, [openId, openLine]);

  useEffect(() => {
    // A failed read just leaves the lines without the item name.
    if (lines.length === 0) { setLineItems({}); return; }
    let live = true;
    const ids = lines.map((line) => line.id);
    const parts: string[][] = [];
    for (let start = 0; start < ids.length; start += 500) parts.push(ids.slice(start, start + 500));
    Promise.all(parts.map((part) => purchasingItemsApi.forReceiving(part)))
      .then((answers) => { if (live) setLineItems(Object.assign({}, ...answers)); })
      .catch(() => { if (live) setLineItems({}); });
    return () => { live = false; };
  }, [lines]);
  const purposeText = usePurposeLabel();
  useInternalProjects(); // the «Проект» column shows «ВП-001 · Название»
  // Колонки меняются вместе со строками, а не раньше них.
  const toStock = (loadedChip ?? chip) === TO_STOCK;
  const byOrder = group === "order";
  const placeDrafts = useRef(new Map<string, string>()).current;
  const placeRowRef = useRef<(line: ReceivingLine, location: string) => Promise<void>>(async () => undefined);
  useState(seedQueueLayout); // до первой отрисовки таблицы
  const columns = useMemo(() => viewColumns(byOrder, toStock).map((column): DataColumn<ReceivingLine> => {
    if (column.key === "fact@place") return { ...column, render: (line) => line.fact_quantity ? `${formatNumber(line.fact_quantity)} ${line.unit}` : "" };
    if (column.key === "location@place" && !readOnly) return { ...column, width: 190, render: (line) => cardActions(line, false).placeable
      ? <PlaceCell key={line.id} line={line} drafts={placeDrafts} onPlace={(...args) => placeRowRef.current(...args)} /> : line.storage_location ?? "" };
    return column;
  }).map((column) => column.key === "purpose" ? { ...column, value: (line: ReceivingLine) => purposeText(line.purpose) } : column).map((column) => column.key !== "name" ? column : {
    ...column,
    render: (line: ReceivingLine) => {
      const brief = lineItems[line.id];
      return <>{itemTitle(line)}{brief && <small className="muted lot-item-chip" title={`Позиция номенклатуры, связь: ${VIA_LABELS[brief.via]}`}>{brief.name}</small>}</>;
    },
  }), [lineItems, purposeText, toStock, byOrder, readOnly, placeDrafts]);
  const requestSeq = useRef(0);

  function queueQuery(after?: string): ReceivingQuery {
    const chosen = QUEUE_CHIPS.find((item) => item.label === chipRef.current);
    return { ...(chosen?.query ?? {}), ...(after ? { after } : {}) };
  }

  /** «Ожидаются» не зависит от отбора очереди: всё открытое, до 10 страниц по 200. */
  async function loadWaiting() {
    try {
      const collected: ReceivingLine[] = [];
      let cursor: string | undefined;
      for (let page = 0; page < 10; page += 1) {
        const result = await receivingApi.list({ preset: "open", limit: 200, after: cursor });
        collected.push(...result.lines);
        if (!result.next_cursor) break;
        cursor = result.next_cursor;
      }
      setWaiting(collected);
      setWaitingState("ready");
    } catch {
      // Прежний список остаётся; его не было — экран так и говорит, а не «0 в пути».
      setWaitingState((current) => current === "ready" ? current : "failed");
    }
  }

  /** Очередь и «Ожидаются» заново — после любого действия. */
  async function refreshAll() {
    const result = await receivingApi.list(queueQuery());
    setLines(result.lines);
    setNextCursor(result.next_cursor);
    void loadWaiting();
  }

  async function reload(after?: string) {
    if (after && (loading || busy)) return;
    const seq = ++requestSeq.current;
    setLoading(true);
    setError("");
    setLoadError("");
    try {
      const result = await receivingApi.list(queueQuery(after));
      if (seq !== requestSeq.current) return;
      setLines((current) => after
        ? [...new Map([...current, ...result.lines].map((line) => [line.id, line])).values()]
        : result.lines);
      setNextCursor(result.next_cursor);
      setLoadedChip(chipRef.current);
      if (!after) void loadWaiting();
    } catch (reason) {
      if (seq === requestSeq.current) setLoadError(failureText(reason, "Не удалось загрузить приёмку"));
    } finally {
      if (seq === requestSeq.current) setLoading(false);
    }
  }

  // Пока новый отбор едет, на экране прежние строки, приглушённо: выбор и поиск целы. Не приехал — их не показываем.
  useEffect(() => { setPlaced(null); setOpenId(""); void reload(); }, [chip]); // eslint-disable-line react-hooks/exhaustive-deps

  function openDelivery(group: ExpectedGroup, line = "") {
    setNotice(""); setUpdRows(null); setDeliveryDirty(false); setHighlight(line); setDelivery(group);
  }

  // Ссылка на строку: «В пути» / «Ожидание» — «Принять поставку» её поставщика, остальное — окно строки.
  useEffect(() => {
    if (!linked) return;
    const finish = (text = "") => { setLinked(""); setUrlParam("line", null); if (text) setNotice(text); };
    const gone = "Строка из ссылки не найдена: в этой очереди её уже нет — приняли или разложили.";
    if (!readOnly && (chip === "В пути" || chip === "Ожидание")) {
      if (waitingState === "failed") { finish("Ожидаемые поставки не загрузились — обновите страницу."); return; }
      if (waitingState !== "ready") return;
      const target = expectedGroups(waiting).find((item) => item.lines.some((line) => line.id === linked));
      if (target) openDelivery(target, linked);
      finish(target ? "" : gone);
      return;
    }
    if (!loaded || loading) return;
    // Следующая страница не пришла — ссылка на этом кончается: повтор остаётся за человеком, а не за циклом запросов.
    if (loadError) { finish("Строка из ссылки не найдена: очередь загрузилась не целиком."); return; }
    if (lines.some((line) => line.id === linked)) { setOpenId(linked); finish(); return; }
    // Дальше первой страницы ищем только в рабочих очередях: «Все», «На складе» и архив — это вся история приёмки.
    const working = COUNTED_CHIPS.has(chip) || chip === TO_STOCK;
    if (working && nextCursor && lines.length < LINK_SEARCH_ROWS) void reload(nextCursor); else finish(gone);
  }, [linked, chip, waitingState, waiting, loaded, loading, loadError, lines, nextCursor]); // eslint-disable-line react-hooks/exhaustive-deps

  /** «Разложить» в строке: места пишутся по очереди, список перечитывается, когда очередь записи пуста. */
  const placing = useRef<{ chain: Promise<unknown>; pending: number }>({ chain: Promise.resolve(), pending: 0 }).current;
  placeRowRef.current = async (line, location) => {
    const job = placing.chain.then(() => receivingApi.place(line.id, line.version, location));
    placing.chain = job.catch(() => undefined);
    placing.pending += 1;
    try {
      await job;
      setPlaced((current) => ({ count: (current?.count ?? 0) + 1, last: `${itemTitle(line)} → ${location.toUpperCase()}` }));
    } finally {
      placing.pending -= 1;
      if (!placing.pending) void refreshAll().catch(() => undefined);
    }
  };

  async function inspect(line: ReceivingLine, payload: Record<string, unknown>) {
    if (busy || loading) return;
    setBusy(line.id);
    setError("");
    try {
      const done = await receivingApi.inspect(line.id, { version: line.version, ...payload });
      const assigned = (done.lines ?? [done.line]).filter((item) => item.grn);
      if (assigned.length) setNotice(`Присвоены ГРН: ${assigned.map((item) => `${item.legacy_id} — ${item.grn}`).join("; ")}`);
      await refreshAll();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Входной контроль не выполнен");
      throw reason;
    } finally {
      setBusy("");
    }
  }

  async function place(line: ReceivingLine, location: string) {
    if (busy || loading) return;
    setBusy(line.id);
    setError("");
    try {
      await receivingApi.place(line.id, line.version, location);
      await refreshAll();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Размещение не выполнено");
      throw reason;
    } finally {
      setBusy("");
    }
  }

  async function unpack(line: ReceivingLine, quantities: string[]) {
    if (busy || loading) return;
    setBusy(line.id);
    setError("");
    try {
      const result = await receivingApi.unpack(line.id, line.version, quantities);
      setNotice(`Разукомплектовано: ${result.lines.map((item) => `${item.legacy_id} — пакет ${item.package}, ${item.fact_quantity} ${item.unit}`).join("; ")}`);
      await refreshAll();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Разукомплектовка не выполнена");
      throw reason;
    } finally {
      setBusy("");
    }
  }

  /** «Скопировать ГРН»: список присвоенных ГРН — как SUPPLYMAP показывает их после «Внести» для маркировки. */
  async function copyGrns(selected: ReceivingLine[]) {
    const text = selected.filter((line) => line.grn).map((line) => `${line.legacy_id}\t${line.grn}${line.package ? ` / ${line.package}` : ""}`).join("\n");
    if (!text) { setNotice("У выбранных строк ещё нет ГРН"); return; }
    try {
      await navigator.clipboard.writeText(text);
      setNotice(`ГРН скопированы (${text.split("\n").length})`);
    } catch {
      setNotice(text);
    }
  }

  async function attachDocuments(selected: ReceivingLine[], payload: { url: string; number: string; date: string }) {
    setBusy("upd");
    setError("");
    try {
      await receivingApi.attachDocuments(
        selected.map((line) => ({ id: line.id, version: line.version })),
        { shipping_document_url: payload.url.trim() || null, document_number: payload.number.trim(), document_date: payload.date || null },
      );
      setBusy("");
      setNotice(updDoneText(payload, selected.length));
      setUpdRows(null);
      await refreshAll();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "УПД не внесён");
    } finally {
      setBusy("");
    }
  }

  async function openVkRevision(line: ReceivingLine) {
    if (busy || loading) return;
    if (!await confirm({ title: `Провести новый контроль ${line.legacy_id}?`, action: "Провести новый ВК",
      text: "Строка уйдёт в «Архив ВК», её акты останутся как история. Появится ревизия с тем же заказом и УПД — по ней проведёте приёмку заново." })) return;
    setBusy(line.id);
    setError("");
    try {
      await receivingApi.openVkRevision(line.id, line.version);
      await refreshAll();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Новый ВК не открыт");
    } finally {
      setBusy("");
    }
  }

  return (
    <section className="page">
      <header className="page-head">
        <h1>Приёмка</h1>{loaded && <span className="page-count">{lines.length}</span>}
        <div className="page-actions">
          {!readOnly && <button className="primary" disabled={Boolean(busy)} onClick={() => { setNotice(""); setUpdRows(null); setDelivery(null); setByUpd({ group: null }); }}>Принять по УПД</button>}
          {!readOnly && <button className="secondary" disabled={Boolean(busy)} onClick={() => setReturning(true)}>Возврат поставщику</button>}
          <button className="secondary" disabled={loading || Boolean(busy)} onClick={() => void reload()}>{loading ? "Обновляем…" : "Обновить"}</button>
        </div>
      </header>
      {readOnly && <p className="page-sub">Приёмка открыта вам только на просмотр.</p>}
      {/* При открытом окне ошибка и итог действия — в окне, иначе их закрывает окно. */}
      {error && !openLine && !updRows && <div className="error-banner" role="alert">{error}</div>}
      {loadError && <div className="error-banner" role="alert">{loadError} <button type="button" className="secondary small" disabled={loading} onClick={() => void reload()}>Повторить</button></div>}
      {!loadError && waitingState === "failed" && <div className="error-banner" role="alert">Ожидаемые поставки не загрузились. <button type="button" className="secondary small" onClick={() => void loadWaiting()}>Повторить</button></div>}
      {returning && <SupplierReturnPanel onDone={() => void reload()} onClose={() => setReturning(false)} />}
      <ExpectedBlock groups={expectedGroups(waiting)} readOnly={readOnly} loading={loading || Boolean(busy)}
        onAccept={(group) => openDelivery(group)}
        onUpd={(group) => { setNotice(""); setUpdRows(null); setDelivery(null); setByUpd({ group }); }} />
      {/* Поставка — окном поверх очереди (владелец 14.10: «всё, что править, — окнами»); итог — на странице. */}
      {delivery && !readOnly && <PageWindow label={`Поставка: ${delivery.supplier}`} size="table" dirty={deliveryDirty} close={() => setDelivery(null)}>
        <DeliveryPanel key={delivery.key} group={delivery} highlight={highlight} onDirty={setDeliveryDirty} onClose={() => setDelivery(null)} onDone={(done) => { setNotice(deliveryDoneText(done)); void refreshAll().catch(() => undefined); }} />
      </PageWindow>}
      {byUpd && !readOnly && <UpdDeliveryWindow group={byUpd.group ?? undefined} onClose={() => setByUpd(null)} onDone={(done) => { setNotice(deliveryDoneText(done)); void refreshAll().catch(() => undefined); }} />}
      {updRows && <UpdPanel rows={updRows} busy={Boolean(busy)} error={error} onSubmit={(payload) => void attachDocuments(updRows, payload)} onClose={() => setUpdRows(null)} />}
      {notice && !openLine && <div className="success-banner" role="status">{notice}</div>}
      <div className="calendar-chips queue-chips" role="group" aria-label="Быстрый отбор">
        <button type="button" className={`calendar-chip${chip ? "" : " active"}`} aria-pressed={!chip} onClick={() => setChip("")}>Все</button>
        {QUEUE_CHIPS.map((item) => (
          <button type="button" key={item.label} className={`calendar-chip${chip === item.label ? " active" : ""}`} aria-pressed={chip === item.label} onClick={() => setChip(chip === item.label ? "" : item.label)}>{item.label}{COUNTED_CHIPS.has(item.label) && waitingState === "ready" ? ` · ${waiting.filter((line) => line.status === item.label).length}` : ""}</button>
        ))}
      </div>
      {/* Не загрузилось — только отказ и «Повторить»: «поставок нет» было бы неправдой. */}
      {(loaded || !loadError) && <div className={loaded || !lines.length ? undefined : "rcv-stale"} aria-busy={!loaded}><DataTable
        loading={!loaded && !lines.length}
        rows={lines}
        columns={columns}
        rowKey={(line) => line.id}
        storageKey={QUEUE_KEY}
        rowLabel={(line) => `${itemTitle(line)}, ${line.legacy_id}`}
        label="Очередь приёмки"
        groupBy={GROUPS[group]}
        groupLabel={group === "order" ? orderGroupLabel : undefined}
        exportName="Приёмка"
        emptyText={EMPTY_TEXT[chip] ?? "Здесь пока пусто."}
        bulkActions={[
          ...(readOnly ? [] : [{
            label: "Внести УПД",
            run: async (rows: ReceivingLine[]) => { setNotice(""); setError(""); setUpdRows(rows); },
            disabled: (rows: ReceivingLine[]) => rows.some((line) => !UPD_STATUSES.has(line.status)),
          }]),
          { label: "Скопировать ГРН", run: copyGrns, hidden: (rows) => !rows.some((line) => line.grn) },
        ]}
        toolbar={(
          <label className="inline-select">Группировать<select value={group} onChange={(event) => setGroup(event.target.value)}><option value="">нет</option><option value="supplier">по поставщику</option><option value="order">по заказу</option></select></label>
        )}
        // Приглушённые строки — прежнего отбора: окно такой строки закрылось бы вместе с набранным, когда придёт новый.
        onRowClick={(line) => { if (!loaded) return; setError(""); setNotice(""); setOpenId(line.id); }}
        rowTitle={(line) => cardActions(line, readOnly).inspectable ? "Открыть входной контроль" : "Открыть карточку строки"}
      /></div>}
      {placed && <p className="rcv-placed" role="status">Разложено: {placed.count} · последняя — {placed.last}</p>}
      {loaded && nextCursor && <LoadMore busy={loading || Boolean(busy)} token={lines.length} onMore={() => void reload(nextCursor)} />}
      {openLine && (
        <ReceivingWindow
          line={openLine}
          readOnly={readOnly}
          error={error}
          notice={notice}
          close={() => setOpenId("")}
          busy={busy === openLine.id}
          disabled={Boolean(busy) || loading}
          onInspect={inspect}
          onPlace={place}
          onUnpack={unpack}
          onOpenVkRevision={openVkRevision}
        />
      )}
      {confirmWindow}
    </section>
  );
}

/** Что можно сделать со строкой: ВК, размещение, разукомплектовка, новый ВК. «Режим просмотра» (ID-6) — ничего. */
function cardActions(line: ReceivingLine, readOnly: boolean) {
  const inspectable = !readOnly && ["В пути", "Ожидание", "Карантин"].includes(line.status);
  const placeable = !readOnly && line.status === "Принято" && !line.warehouse_event_emitted;
  const unpackable = placeable && Boolean(line.grn) && !line.package && !line.storage_location;
  const revisable = !readOnly && Boolean(line.verdict) && line.status !== "Архив ВК" && !line.warehouse_event_emitted;
  return { inspectable, placeable, unpackable, revisable };
}

interface CardProps {
  line: ReceivingLine;
  busy: boolean;
  disabled: boolean;
  onInspect: (line: ReceivingLine, payload: Record<string, unknown>) => Promise<void>;
  onPlace: (line: ReceivingLine, location: string) => Promise<void>;
  onUnpack: (line: ReceivingLine, quantities: string[]) => Promise<void>;
  onOpenVkRevision: (line: ReceivingLine) => Promise<void>;
  readOnly: boolean;
}

/** Окно строки приёмки. Есть что вводить (ВК, место, пакеты) — щелчок мимо окна не закрывает его, а закрытие
 *  с набранным спрашивает само окно (`dirty`); карточка без полей (просмотр, «На складе», архив) закрывается и щелчком мимо. */
function ReceivingWindow({ error, notice, close, ...card }: CardProps & { error: string; notice: string; close: () => void }) {
  // Набранное принадлежит версии строки: ВК прошёл — версия новая, и окно чистое в тот же рендер. Сброс эффектом
  // новой карточки опаздывал на кадр, и Esc в этот миг спрашивал «Закрыть без сохранения?» после проведённого ВК.
  const version = `${card.line.id}:${card.line.version}`;
  const [dirtyVersion, setDirtyVersion] = useState("");
  const dirty = dirtyVersion === version;
  const { inspectable, placeable, unpackable } = cardActions(card.line, card.readOnly);
  useUnsavedGuard(dirty, `Приёмка ${card.line.legacy_id}`);
  return (
    <PageWindow label={`${inspectable ? "Входной контроль" : "Строка приёмки"} ${card.line.legacy_id}`} size="table" dirty={dirty} dismissable={!(inspectable || placeable || unpackable)} close={close}>
      <ReceivingCard key={version} {...card} onClose={close} onDirty={(typed) => setDirtyVersion(typed ? version : "")} error={error} notice={notice} />
    </PageWindow>
  );
}

/** Решение и номера актов, которые называет строка итога. */
function Verdict({ line }: { line: ReceivingLine }) {
  const { amounts, rest } = lineIssues(line);
  const claim = line.acts?.find((act) => act.kind === "complaint");
  const chip = line.grn_contract_version === 1 || line.quality_state;
  const issues = [...(line.quality_state === "RELEASED" ? [] : amounts), ...rest.map((item) => natureText(line, item))];
  if (!chip && !issues.length && !claim && !line.nonconformity_description) return null;
  return <div className="rcv-verdict">
    {chip && <LineQuality line={line} />}
    {issues.map((item) => <span key={item} className="rcv-warn">{item}</span>)}
    {line.nonconformity_description && <span>{line.nonconformity_description}</span>}
    {claim && <span>рекламация № {claim.number}</span>}
  </div>;
}

function ReceivingCard({
  line,
  busy,
  disabled,
  onInspect,
  onPlace,
  onUnpack,
  onOpenVkRevision,
  readOnly,
  onClose,
  onDirty,
  error,
  notice,
}: CardProps & { onClose: () => void; onDirty: (dirty: boolean) => void; error: string; notice: string }) {
  const canPrint = useCanPrint();
  const touch = () => onDirty(true);
  // Количества, как ввёл приёмщик; "" — не трогал: действует число прошлого контроля, УПД или заказа, и оно на экране.
  const [factText, setFact] = useState("");
  const [documentText, setDocumentQty] = useState("");
  const documentQty = documentText.trim() || line.document_quantity || line.ordered_quantity;
  const fact = factText.trim() || line.fact_quantity || documentQty;
  const [shippingDocument, setShippingDocument] = useState(line.shipping_document_url ?? "");
  const [qualityDocument, setQualityDocument] = useState(line.quality_document_url ?? "");
  const [expiry, setExpiry] = useState(line.expiry_date ?? "");
  const [disposition, setDisposition] = useState(line.disposition ?? "");
  const [manual, setManual] = useState<string[]>(
    line.nonconformities.filter((item) => MANUAL_CHECKS.includes(item)),
  );
  const [grnInput, setGrnInput] = useState<GrnInput>({grn_category: line.grn_category, grn_context: line.grn_context, expiry_required: line.expiry_required});
  const [grnIssue, setGrnIssue] = useState("");
  const [historical, setHistorical] = useState(false);
  const [documentDate, setDocumentDate] = useState(line.document_date ?? "");
  const [documentNumber, setDocumentNumber] = useState(line.document_number ?? "");
  const [documentName, setDocumentName] = useState(line.document_name ?? "");
  const [manufactureDate, setManufactureDate] = useState(line.manufacture_date ?? "");
  // Изготовитель, страна и документ качества для акта ВК; из заказа, приёмщик уточняет.
  const [quality, setQuality] = useState({
    manufacturer: line.manufacturer ?? "",
    country: line.country ?? "",
    quality_document_type: line.quality_document_type ?? "",
    quality_document_number: line.quality_document_number ?? "",
    quality_document_date: line.quality_document_date ?? "",
    standard: line.standard ?? "",
  });
  const [note, setNote] = useState(line.inspection_note ?? "");
  const [description, setDescription] = useState("");
  // КОЛ-ВО БРАКА: строка, уже отмеченная браком без количества, ждёт ввода — без подстановки факта.
  const [defect, setDefect] = useState(line.defect_quantity ?? "");
  // RC-13: партии изготовителя одной поставки; пусто — обычная приёмка одной строкой.
  const [batches, setBatches] = useState<Batch[]>([]);
  const [packages, setPackages] = useState<string[]>([]);
  const [series, setSeries] = useState(line.series);
  // МАССА 1 ШТ: any one of 1/10/100 pieces; the server prefills the one it was likely weighed with.
  const [mass, setMass] = useState(line.mass_fields ?? { mass_1: "", mass_10: "", mass_100: "" });
  const [location, setLocation] = useState(line.storage_location ?? "");
  const placeHint = usePlaceHint(line.warehouse, location);
  const [labels, setLabels] = useState(false);
  const formId = useId();

  /** Сколько количеств стёрто или не число: пока такие есть, провести нельзя. */
  const unknown = batches.length >= 2
    ? batches.filter((batch) => !isQuantity(batch.document_quantity || batch.fact_quantity) || !isQuantity(batch.fact_quantity || batch.document_quantity)).length
    : Number(!isQuantity(documentQty) || !isQuantity(fact));

  function submitInspection(event: FormEvent) {
    event.preventDefault();
    if (unknown) return;
    const invalid = batches.length >= 2 ? batches.map(grnError).find(Boolean) : !line.grn ? grnError(grnInput) : '';
    if (invalid) { setGrnIssue(invalid); return; }
    setGrnIssue('');
    void onInspect(line, {
      fact_quantity: fact,
      document_quantity: documentQty,
      shipping_document_url: shippingDocument.trim() || null,
      quality_document_url: qualityDocument.trim() || null,
      expiry_date: expiry || null,
      manual_nonconformities: manual,
      disposition: disposition || null,
      ...grnInput,
      series: series.trim(),
      ...mass,
      historical,
      document_date: documentDate || null,
      document_number: documentNumber.trim(),
      document_name: documentName.trim(),
      manufacture_date: manufactureDate || null,
      manufacturer: quality.manufacturer.trim(),
      country: quality.country.trim(),
      quality_document_type: quality.quality_document_type.trim(),
      quality_document_number: quality.quality_document_number.trim(),
      quality_document_date: quality.quality_document_date || null,
      standard: quality.standard.trim(),
      note: note.trim(),
      nonconformity_description: description.trim(),
      ...(brak && batches.length < 2 ? { defect_quantity: defect.trim() || null } : {}),
      ...(batches.length >= 2 ? { batches: batches.map((batch) => ({
        grn_category: batch.grn_category, grn_context: batch.grn_context ?? {}, expiry_required: batch.expiry_required ?? false, quality_state: batch.quality_state, quality_basis: batch.quality_basis,
        document_quantity: batch.document_quantity || batch.fact_quantity || null,
        fact_quantity: batch.fact_quantity || batch.document_quantity || null,
        series: batch.series.trim(),
        expiry_date: batch.expiry_date || null,
        manufacture_date: batch.manufacture_date || null,
        ...(brak ? { defect_quantity: batch.defect_quantity.trim() || null } : {}),
      })) } : {}),
    }).catch(() => undefined);
  }

  const { inspectable, placeable, unpackable, revisable } = cardActions(line, readOnly);
  const batchMode = batches.length >= 2;
  const brak = manual.includes(BRAK);
  const check = deliveryCheck({ line, document: documentText || line.document_quantity || "", fact: factText || line.fact_quantity || "" });
  const counted = check.parts.find((part) => part.tone === "bad");
  const documentDiffers = Boolean(quantityDiff(documentQty, line.ordered_quantity));
  // Число, которое приёмщик не трогал: откуда оно взялось.
  const wrong = "укажите количество больше нуля";
  const documentNote = !isQuantity(documentQty) ? wrong : documentText.trim() ? "" : line.document_quantity ? "как при прошлом контроле" : "как в заказе";
  const factNote = !isQuantity(fact) ? wrong : factText.trim() ? "" : line.fact_quantity ? "как при прошлом контроле" : check.source === "document" ? "как в УПД" : "как в заказе";

  /** Отметка брака: количество по умолчанию — весь факт (строки или каждой партии), приёмщик его уменьшает. */
  function toggleManual(item: string, checked: boolean) {
    setManual((current) => checked ? [...current, item] : current.filter((value) => value !== item));
    if (item !== BRAK || !checked) return;
    if (!defect.trim() && isQuantity(fact)) setDefect(fact);
    setBatches((current) => current.map((batch) => batch.defect_quantity.trim() ? batch : { ...batch, defect_quantity: [batch.fact_quantity, batch.document_quantity].find(isQuantity) ?? "" }));
  }

  function startBatches() {
    touch();
    setBatches((current) => current.length
      ? [...current, emptyBatch()]
      : [{ ...emptyBatch(), document_quantity: documentQty, fact_quantity: factText.trim() || line.fact_quantity || "", series, expiry_date: expiry, manufacture_date: manufactureDate, defect_quantity: brak ? defect : "" }, emptyBatch()]);
  }

  function editBatch(index: number, patch: Partial<Batch>) {
    touch();
    setBatches((current) => current.map((batch, position) => position === index ? { ...batch, ...patch } : batch));
  }

  // Строка с несоответствием или решением в «Принято» не попадёт — кнопка этого не обещает.
  // Истёкший срок сервер отдаёт в «Возврат»; историческую приёмку сверяет с датой УПД.
  const expiryLimit = (historical && documentDate) || shopToday();
  const expired = (batchMode ? batches.map((batch) => batch.expiry_date) : [expiry]).some((day) => Boolean(day) && day < expiryLimit);
  const held = manual.length > 0 || Boolean(disposition) || expired || (batchMode ? batches : [grnInput]).some((item) => ["IQH", "QTN", "REJECTED"].includes(item.quality_state ?? ""));
  const total = batchMode ? sumQuantities(batches.map((batch) => batch.fact_quantity || batch.document_quantity)) : fact;
  const amountText = `${batchMode ? `${batches.length} партии · ` : ""}${isQuantity(total) ? formatNumber(total) : "?"} ${line.unit}`;
  const passport = [documentName, manufactureDate, ...Object.values(quality), mass.mass_1, mass.mass_10, mass.mass_100, historical ? "1" : ""].filter((value) => String(value ?? "").trim()).length;
  const acts = canPrint ? line.acts ?? [] : [];
  const revision = revisable && <button type="button" className="secondary" disabled={disabled} onClick={() => void onOpenVkRevision(line)}>Провести новый ВК</button>;
  const cancel = <button type="button" className="secondary" data-window-close="" disabled={busy} onClick={onClose}>Отмена</button>;

  const foot = inspectable ? <>
    {!line.grn && <button type="button" className="secondary" disabled={disabled} onClick={startBatches}>+ партия</button>}
    {revision}
    <p className="rcv-foot-note" id={`${formId}-note`}>
      {unknown > 0 ? <span className="rcv-bad">не указано количество{batchMode ? <> у <b>{unknown}</b></> : ""}</span> : !batchMode && (check.parts.length ? <CheckParts parts={check.parts} /> : `факт ${factNote || "сосчитан"}`)}
      {brak && !batchMode && defect.trim() && <span> · брак <b>{formatNumber(defect)} {line.unit}</b></span>}
      {expired && <span className="rcv-bad"> · истёк срок годности — строка уйдёт в «Возврат»</span>}
    </p>
    {cancel}
    <button type="submit" form={formId} className="primary" aria-describedby={`${formId}-note`} disabled={disabled || unknown > 0}>{busy ? "Проводим…" : held ? `Провести контроль · ${amountText}` : `Принять ${amountText}`}</button>
  </> : placeable || unpackable ? <>
    {unpackable && !packages.length && <button type="button" className="secondary" disabled={disabled} onClick={() => { touch(); setPackages([line.fact_quantity ?? "", ""]); }}>Разукомплектовать на пакеты</button>}
    {unpackable && packages.length > 0 && <button type="button" className="secondary" disabled={disabled} onClick={() => setPackages([])}>Не делить на пакеты</button>}
    {revision}
    <p className="rcv-foot-note" />
    {cancel}
    {packages.length > 0
      ? <button type="submit" form={formId} className="primary" disabled={disabled}>{busy ? "Делим…" : `Разукомплектовать (сумма = ${line.fact_quantity})`}</button>
      : <button type="submit" form={formId} className="primary" disabled={disabled}>{busy ? "Передаём…" : "Передать на склад"}</button>}
  </> : revision ? <>{revision}<p className="rcv-foot-note" /></> : undefined;

  return (
    <article className="panel rcv-win">
      <ReceivingFrame title={itemTitle(line)} sub={`${line.legacy_id} · ${line.supplier} · заказано ${formatNumber(line.ordered_quantity)} ${line.unit} · ${line.warehouse}`}
        chip={<StatusChip status={line.status} />} close={onClose} foot={foot} error={grnIssue || error}>
        {notice && <div className="success-banner" role="status">{notice}</div>}
        <Verdict line={line} />
        {line.shipping_document_note && <p className="hint">{line.shipping_document_note}</p>}
        {Number(line.backorder_quantity) > 0 && <p className="warning-inline">Недовоз {line.backorder_quantity} {line.unit} — оплаченный остаток ушёл в закупку дозавозом</p>}
        {line.status === "Архив ВК" && <p className="hint">Архив ВК: акты этой строки — история, приёмка идёт по ревизии.</p>}
        {!inspectable && <dl className="rcv-facts">
          {[
            ["ГРН", line.grn && `${line.grn}${line.package ? ` / ${line.package}` : ""}`],
            ["По УПД", line.document_quantity && `${formatNumber(line.document_quantity)} ${line.unit}`],
            ["Факт", line.fact_quantity && `${formatNumber(line.fact_quantity)} ${line.unit}`],
            ["УПД", updTitle(line)],
            ["Место", line.warehouse_event_emitted && line.storage_location],
            ["Примечание", line.inspection_note],
          ].filter(([, value]) => value).map(([name, value]) => <div key={String(name)}><dt>{name}</dt><dd>{value}</dd></div>)}
        </dl>}
        {inspectable && (
          <form id={formId} onSubmit={submitInspection} onChange={touch}>
            <h3 className="rcv-sec">Что пришло</h3>
            <div className="rcv-fields">
              {!batchMode && <>
                <QuantityField caption={`Количество по УПД, ${line.unit}`} value={documentText} fallback={line.document_quantity || line.ordered_quantity} disabled={disabled} note={documentNote || (documentDiffers ? `в заказе ${formatNumber(line.ordered_quantity)} ${line.unit}` : "совпадает с заказом")} warn={!documentNote && documentDiffers} bad={documentNote === wrong} onChange={setDocumentQty} />
                <QuantityField caption={`Факт, ${line.unit}`} value={factText} fallback={line.fact_quantity || documentQty} disabled={disabled} note={factNote || (counted ? `${counted.word} ${counted.amount}` : "сосчитано")} bad={factNote === wrong || (!factNote && Boolean(counted))} onChange={setFact} />
                <GrnFields value={grnInput} locked={Boolean(line.grn)} disabled={disabled} quality onChange={(value) => { touch(); setGrnInput(value); }} />
                <label>Срок годности<input type="date" value={expiry} onChange={(event) => setExpiry(event.target.value)} /></label>
                <label>Партия поставщика<input value={series} onChange={(event) => setSeries(event.target.value)} /></label>
              </>}
            </div>
            {batchMode && batches.map((batch, index) => <section key={index} aria-label={`Партия ${index + 1}`}>
              <h3 className="rcv-sec">Партия {index + 1}</h3>
              <div className="rcv-fields"><GrnFields value={batch} disabled={disabled} quality onChange={(next) => editBatch(index, next)} /></div>
            </section>)}
            {batchMode && (
              <div className="table-wrap"><table className="rcv-batches">
                <thead><tr><th>Партия</th><th>По УПД</th><th>Факт</th>{brak && <th>Кол-во брака, {line.unit}</th>}<th>Партия поставщика</th><th>Срок годности</th><th>Дата изготовления</th><th /></tr></thead>
                <tbody>
                  {batches.map((batch, index) => (
                    <tr key={index}>
                      <td>{index + 1}</td>
                      <td><PrefilledQuantity label={`Партия ${index + 1}: по УПД`} value={batch.document_quantity} fallback={batch.fact_quantity} disabled={disabled} onChange={(value) => editBatch(index, { document_quantity: value })} /></td>
                      <td><PrefilledQuantity label={`Партия ${index + 1}: факт`} value={batch.fact_quantity} fallback={batch.document_quantity} disabled={disabled} onChange={(value) => editBatch(index, { fact_quantity: value })} /></td>
                      {brak && <td><input aria-label={`Партия ${index + 1}: кол-во брака`} type="number" min="0.000001" max={[batch.fact_quantity, batch.document_quantity].find(isQuantity)} step="any" required value={batch.defect_quantity} onChange={(event) => editBatch(index, { defect_quantity: event.target.value })} /></td>}
                      <td><input aria-label={`Партия ${index + 1}: партия поставщика`} value={batch.series} onChange={(event) => editBatch(index, { series: event.target.value })} /></td>
                      <td><input aria-label={`Партия ${index + 1}: срок годности`} type="date" value={batch.expiry_date} onChange={(event) => editBatch(index, { expiry_date: event.target.value })} /></td>
                      <td><input aria-label={`Партия ${index + 1}: дата изготовления`} type="date" value={batch.manufacture_date} onChange={(event) => editBatch(index, { manufacture_date: event.target.value })} /></td>
                      <td><button type="button" className="secondary small" aria-label={`Убрать партию ${index + 1}`} title="Убрать партию" onClick={() => setBatches((current) => current.length > 2 ? current.filter((_, position) => position !== index) : [])}>✕</button></td>
                    </tr>
                  ))}
                </tbody>
              </table></div>
            )}
            <h3 className="rcv-sec">Документы</h3>
            <div className="rcv-fields">
              <DocumentField lineId={line.id} kind="upd" label="Документ УПД/М-15" value={shippingDocument} disabled={disabled} onChange={(value) => { touch(); setShippingDocument(value); }} />
              <label>№ УПД/М-15<input placeholder="можно позже, по ЭДО" value={documentNumber} onChange={(event) => setDocumentNumber(event.target.value)} /></label>
              <label>Дата УПД/М-15<input type="date" required={historical} value={documentDate} onChange={(event) => setDocumentDate(event.target.value)} /></label>
              <DocumentField lineId={line.id} kind="quality" label="Документ качества" value={qualityDocument} required={line.quality_document_required} disabled={disabled} onChange={(value) => { touch(); setQualityDocument(value); }} />
            </div>
            <h3 className="rcv-sec">Несоответствия и решение</h3>
            <div className="rcv-fields">
              <fieldset className="rcv-checks w2" aria-label="Несоответствия ручной проверки">{MANUAL_CHECKS.map((item) => <label key={item}><input type="checkbox" checked={manual.includes(item)} onChange={(event) => toggleManual(item, event.target.checked)} />{item}</label>)}</fieldset>
              {brak && !batchMode && <label title={`Сколько из фактического количества брак — не больше ${fact} ${line.unit}. Принятое количество и склад не меняются.`}>Кол-во брака, {line.unit}<input type="number" min="0.000001" max={isQuantity(fact) ? fact : undefined} step="any" required value={defect} onChange={(event) => setDefect(event.target.value)} /></label>}
              <label>Решение<select value={disposition} onChange={(event) => setDisposition(event.target.value)}><option value="">Ещё не принято</option><option>Изолятор</option><option>Использование по разрешению</option><option>Возврат поставщику</option></select></label>
              <label className={brak && !batchMode ? "w2" : undefined}>Описание несоответствия<AutoTextarea value={description} onChange={setDescription} /></label>
              <label className="w2">Примечание<AutoTextarea value={note} onChange={setNote} /></label>
            </div>
            <details className="rcv-fold">
              <summary>Паспорт и масса <span>изготовитель, страна, № документа качества, масса, историческая приёмка{passport > 0 ? ` · заполнено ${passport}` : ""}</span></summary>
              <div className="rcv-fields">
                <label className="w2">Наименование по УПД<input value={documentName} onChange={(event) => setDocumentName(event.target.value)} /></label>
                <label>Изготовитель<input value={quality.manufacturer} onChange={(event) => setQuality({ ...quality, manufacturer: event.target.value })} /></label>
                <label>Страна<input value={quality.country} onChange={(event) => setQuality({ ...quality, country: event.target.value })} /></label>
                <label>Тип док. качества<input value={quality.quality_document_type} onChange={(event) => setQuality({ ...quality, quality_document_type: event.target.value })} /></label>
                <label>№ док. качества<input value={quality.quality_document_number} onChange={(event) => setQuality({ ...quality, quality_document_number: event.target.value })} /></label>
                <label>Дата док. качества<input type="date" value={quality.quality_document_date} onChange={(event) => setQuality({ ...quality, quality_document_date: event.target.value })} /></label>
                <label>Стандарт<input value={quality.standard} onChange={(event) => setQuality({ ...quality, standard: event.target.value })} /></label>
                <label title="Вес ОДНОЙ штуки. Для крупного: разъём, катушка, корпус.">Масса 1 шт, г<input inputMode="decimal" value={mass.mass_1} onChange={(event) => setMass((current) => ({ ...current, mass_1: event.target.value }))} /></label>
                <label title="Вес ДЕСЯТИ штук — система поделит на 10. Клеммы, наконечники, крепёж.">Масса 10 шт, г<input inputMode="decimal" value={mass.mass_10} onChange={(event) => setMass((current) => ({ ...current, mass_10: event.target.value }))} /></label>
                <label title="Вес СТА штук — самый точный способ для мелочи. Хватит любого ОДНОГО из трёх полей.">Масса 100 шт, г<input inputMode="decimal" value={mass.mass_100} onChange={(event) => setMass((current) => ({ ...current, mass_100: event.target.value }))} /></label>
                {!batchMode && <label>Дата изготовления<input type="date" value={manufactureDate} onChange={(event) => setManufactureDate(event.target.value)} /></label>}
                <div className="rcv-checks w4"><label><input type="checkbox" checked={historical} onChange={(event) => setHistorical(event.target.checked)} />Историческая приёмка: срок годности сверяется с датой УПД</label></div>
              </div>
            </details>
          </form>
        )}
        {placeable && !packages.length && (
          <form id={formId} onChange={touch} onSubmit={(event) => { event.preventDefault(); void onPlace(line, location).catch(() => undefined); }}>
            <h3 className="rcv-sec">Место на складе {line.warehouse}</h3>
            <div className="rcv-place">
              <input required autoComplete="off" spellCheck={false} placeholder="1F4" aria-label="Место на складе" title={placeHint.busy ? BUSY_TITLE : undefined} value={location} onChange={(event) => setLocation(event.target.value)} />
              <PlaceHint {...placeHint} place={location} onPick={(value) => { touch(); setLocation(value); }} />
            </div>
          </form>
        )}
        {unpackable && packages.length > 0 && (
          <form id={formId} onChange={touch} onSubmit={(event) => { event.preventDefault(); void onUnpack(line, packages).then(() => setPackages([])).catch(() => undefined); }}>
            <h3 className="rcv-sec">Разукомплектовать {formatNumber(line.fact_quantity)} {line.unit} на пакеты</h3>
            <div className="rcv-packages">
              {packages.map((value, index) => (
                <label key={index}>Пакет {index + 1}<input aria-label={`Пакет ${index + 1}`} type="number" min="0.000001" step="any" required value={value} onChange={(event) => setPackages((current) => current.map((item, position) => position === index ? event.target.value : item))} /></label>
              ))}
              <button type="button" className="secondary" onClick={() => setPackages((current) => [...current, ""])}>+ пакет</button>
            </div>
          </form>
        )}
        {acts.length > 0 && <>
          <h3 className="rcv-sec">Акты</h3>
          <div className="header-actions acts">
            {acts.map((act) => (
              <button key={act.kind} type="button" className="secondary small" onClick={() => void receivingApi.actSheet(line.id, act.kind).then(({ sheet }) => openPrintSheet(sheet)).catch(() => undefined)}>
                {act.title} № {act.number}
              </button>
            ))}
          </div>
        </>}
        {!readOnly && line.warehouse_event_emitted && line.grn && <>
          <h3 className="rcv-sec">Этикетка</h3>
          {labels
            ? <ReceiptLabels lots={receiptLots([line])} onClose={() => setLabels(false)} />
            : <button type="button" className="secondary small" onClick={() => setLabels(true)}>Печать этикетки…</button>}
        </>}
      </ReceivingFrame>
    </article>
  );
}

interface Batch extends GrnInput {
  document_quantity: string;
  fact_quantity: string;
  series: string;
  expiry_date: string;
  manufacture_date: string;
  defect_quantity: string;
}

function emptyBatch(): Batch {
  return { document_quantity: "", fact_quantity: "", series: "", expiry_date: "", manufacture_date: "", defect_quantity: "" };
}
