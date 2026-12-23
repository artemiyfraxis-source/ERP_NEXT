import { MaterialOwners } from "./MaterialOwners";
import { Fragment, useContext, useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { LoadMore } from "./LoadMore";
import { urlParam } from "./navigation";
import { labelsApi } from "./LabelPrint";
import { PrintSetupButton } from "./PrintSetupWindow";
import { UpdRecognitionWindow } from "./UpdRecognitionWindow";
import { usePurposeLabel } from "./purposeLabels";
import { VIA_LABELS, purchasingItemsApi, type ItemBrief } from "./purchasingItemsApi";
import { useLatestSearch } from "./useLatestSearch";
import {
  ApiError,
  receivingApi,
  warehouseApi,
  type WarehouseLot,
  type WarehouseRackLayout,
  type WarehouseTotals,
} from "./api";
import { openPrintSheet } from "./print";
import { useCanPrint } from "./rights";
import { countLabel, formatNumber, formatQty } from "./format";
import "./warehouseTable.css";
import { stockUnitTotalsText } from "./stockUnitTotals";
import { BUSY_TITLE } from "./WarehousePlaceHint";
import { WarehouseScanResults, type ScanRequest } from "./WarehouseScan";
import { WarehouseReceipt } from "./WarehouseReceipt";
import { shortDate } from "./warehouseReceiptLogic";
import { FinishedGoodsPanel } from "./FinishedGoodsPanel";
import { EquipmentPage } from "./EquipmentPage";
import { WorkJournal } from "./ManualJobsPage";
import { downloadStockTable, ItemTypesPanel, RackLayoutPanel, StockImportPanel, StockJournalPanel } from "./WarehouseReferences";
import {
  agreeing, chooserColumns, ColumnChooser, columnTitle, COLUMN_HINTS, COLUMN_TITLES, defaultLayout, documentsLayout, filledEnough, moveColumn,
  readLayout, readLayouts, readLocalLayouts, REQUIRED_STOCK_COLUMNS, shownColumns as visibleColumns, STOCK_VIEWS, TABLE_KINDS, wideOrder,
  writeLayouts,
  type ColumnKey, type ColumnLayout, type TableKind,
} from "./WarehouseColumns";
import { loadPersonalViews, migrateLocalView, resetPersonalView, savePersonalView } from "./personalViews";
import { LotItems, LotWindow, lotLine, MoreMenu } from "./WarehouseLotWindow";

/** `admin` — the administrator sees «Журнал склада» (SK-16, SUPPLYMAP portalStock05Log is admin only).
 *  `readOnly` — «режим просмотра» (ID-6): the stock is read, every entry/move/writeoff/edit control is gone
 *  (SUPPLYMAP portalApplyAccess_ 'view' drops b.edit, portalStock05Guard_ refuses writes).
 *  `finishedGoods` — the viewer reads «Отгрузка»: the «Готовая продукция» tab (read-only, owner 12.10.2026). */
export function WarehousePage({ admin = false, readOnly = false, finishedGoods = false, canEditReferences = false, equipment = false, canFinish = false }: { admin?: boolean; readOnly?: boolean; finishedGoods?: boolean; canEditReferences?: boolean; equipment?: boolean; /** «Склад» и «Отгрузка — склад» на правку: «В готовую продукцию…» у партии. */ canFinish?: boolean } = {}) {
  // `?section=stock&view=goods` opens «Готовая продукция», `view=equipment` — «Оборудование» (a link, a screenshot;
  // the old `?section=equipment` lands on the second one). A sub-tab the viewer has no access to falls back to «Материалы».
  const [view, setView] = useState<StockView>(() => {
    const wanted = new URLSearchParams(window.location.search).get("view");
    return wanted === "owners" ? "owners" : wanted === "work-materials" ? "work-materials" : wanted === "goods" && finishedGoods ? "goods" : wanted === "equipment" && equipment ? "equipment" : "stock";
  });
  const changeView = (next: StockView) => {
    const url = new URL(window.location.href);
    url.searchParams.set("view", next);
    window.history.replaceState(window.history.state, "", url);
    setView(next);
  };
  const views = <StockViews view={view} onChange={changeView} goods={finishedGoods} equipment={equipment} />;
  if (view === "owners") return <section className="page stock-page">
    <header className="page-head"><h1>Склад</h1></header>
    {views}
    <MaterialOwners readOnly={readOnly} />
  </section>;
  if (view === "work-materials") return <section className="page stock-page">
    <header className="page-head"><h1>Склад</h1></header>
    {views}
    <WorkJournal mode="materials" />
  </section>;
  if (equipment && view === "equipment") return <section className="page stock-page">
    <header className="page-head"><h1>Склад</h1></header>
    {views}
    <EquipmentPage />
  </section>;
  if (finishedGoods && view === "goods") return <section className="page stock-page">
    <header className="page-head"><h1>Склад</h1></header>
    {views}
    <FinishedGoodsPanel />
  </section>;
  return <StockPage admin={admin} readOnly={readOnly} canEditReferences={canEditReferences} canFinish={canFinish} views={views} />;
}

type StockView = "stock" | "goods" | "equipment" | "owners" | "work-materials";

/** Stock sub-views; each preserves its existing permission gate. Work material is readable with warehouse access. */
function StockViews({ view, onChange, goods, equipment }: { view: StockView; onChange: (view: StockView) => void; goods: boolean; equipment: boolean }) {
  const tabs: [StockView, string][] = [["stock", "Материалы и комплектующие"]];
  if (goods) tabs.push(["goods", "Готовая продукция"]);
  if (equipment) tabs.push(["equipment", "Оборудование"]);
  tabs.push(["owners", "Владельцы материалов"]);
  tabs.push(["work-materials", "Материал работ"]);
  return <div className="seg-tabs stock-views" role="tablist" aria-label="Разделы склада">
    {tabs.map(([key, label]) =>
      <button key={key} type="button" role="tab" aria-selected={view === key} className={view === key ? "on" : undefined} onClick={() => onChange(key)}>{label}</button>)}
  </div>;
}

function StockPage({ admin, readOnly, canEditReferences, canFinish, views }: { admin: boolean; readOnly: boolean; canEditReferences: boolean; canFinish: boolean; views: ReactNode }) {
  const purposeText = usePurposeLabel();
  const [lots, setLots] = useState<WarehouseLot[]>([]);
  // Keep the latest version of every lot loaded during this visit. Server search/pagination changes the rows,
  // but must not remove columns whose values are merely outside the current search or page. No extra requests.
  const [columnLots, setColumnLots] = useState<WarehouseLot[]>([]);
  const [busy, setBusy] = useState("");
  const [loading, setLoading] = useState(false);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [totalsStamp, setTotalsStamp] = useState(0);
  const [error, setError] = useState("");
  const [query, setQuery] = useState(() => urlParam("q"));
  const searchRef = useRef<HTMLInputElement>(null);
  const [scanRequest, setScanRequest] = useState<ScanRequest | null>(null);
  const [lotItems, setLotItems] = useState<Record<string, ItemBrief>>({});
  const [itemsTick, setItemsTick] = useState(0);
  const [warehouse, setWarehouse] = useState("");
  const [includeZero, setIncludeZero] = useState(false);
  const [total, setTotal] = useState(0);
  const [adding, setAdding] = useState(false);
  const [moveOpen, setMoveOpen] = useState(false);
  const [moveLot, setMoveLot] = useState<WarehouseLot | null>(null);
  const [groupBy, setGroupBy] = useState<"" | "type" | "place" | "name" | "series" | "grn">("series");
  const [flat, setFlat] = useState(false);
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean }>({ key: "article", desc: false });
  // «Таблица склада» has its own order, by ГРН at first (the server sorts the whole filter, not the page that was read).
  const [flatSort, setFlatSort] = useState<{ key: SortKey; desc: boolean }>({ key: "grn", desc: false });
  const activeSort = flat ? flatSort : sort;
  // The lot open in its window (by id: the window shows the lot as the table has it now, after every operation).
  const [openLot, setOpenLot] = useState<WarehouseLot | null>(null);
  const openRef = useRef<WarehouseLot | null>(null);
  openRef.current = openLot;
  // The lot whose row button opened the window: after the window (and an action window on it) is gone, focus goes back to
  // that button, found again in the table as it is drawn now — the node the window remembered may have been replaced.
  const focusBack = useRef("");
  const closeLot = () => { focusBack.current = openRef.current?.id ?? ""; setOpenLot(null); };
  useEffect(() => {
    const id = focusBack.current;
    if (openLot || !id) return;
    focusBack.current = "";
    const active = document.activeElement;
    if (active && active !== document.body) return;
    document.querySelector<HTMLElement>(`button[data-lot-open="${id}"]`)?.focus();
  }, [openLot, lots]);
  // Why the lot window closed by itself (the lot left the stock while it was open).
  const [openNotice, setOpenNotice] = useState("");
  // Columns filled in under 5 % of the lots: decided once per read of the stock (a reload), not on every «Показать ещё»,
  // so a column does not vanish in the middle of the work.
  const [sparse, setSparse] = useState<ReadonlySet<ColumnKey>>(new Set());
  const [panel, setPanel] = useState<"" | "types" | "import" | "journal" | "racks">("");
  const [updSetup, setUpdSetup] = useState(false);
  // Type suggestions (SK-14): the dictionary + the canonical types already on the stock.
  const [typeChoices, setTypeChoices] = useState<string[]>([]);
  // WH-6: печатный «Лист перемещения на склад» для принятых партий без места — тот же механизм,
  // что и FF-8 (frontend/src/print.ts): backend строит PrintSheet, окно печати открывает print.ts.
  const [putawayBusy, setPutawayBusy] = useState(false);
  // Своё сообщение: загрузка склада (через 250 мс после открытия) сбрасывает общую ошибку и стёрла бы его.
  const [putawayError, setPutawayError] = useState("");
  const requestVersion = useRef(0);
  // Lots «Внести позиции» has just put on the stock: a reload may not return them on its first page (the flat table is
  // in id order), so they stay in the table until the window is closed and the list is read once more.
  const receivedLots = useRef<WarehouseLot[]>([]);
  // Group and article totals come from the server for the whole filter, so they do not depend on how many lots are
  // loaded. The request follows the grouping and every (re)load/change (the stamp); filter changes bump the stamp
  // through reload(), which already waits for the typing to stop.
  const totalsState = useLatestSearch<WarehouseTotals | null>(
    () => flat ? Promise.resolve(null) : warehouseApi.totals({ group: groupBy, query, includeZero, warehouse }),
    [flat, groupBy, totalsStamp],
    { delay: 0, fallback: "Итоги не получены" },
  );
  const totals = totalsState.data?.group === groupBy ? totalsState.data : null;
  // «В резерве N шт · свободно M шт» for the whole filter: the server sums of the groups (grouped table) or the lots when all are loaded.
  // Per unit (walk 09.12): metres, pieces and packs are never summed under one «шт».
  const reserveTotal = useMemo(() => {
    const rows = flat ? (cursor ? null : lots) : totals?.groups.flatMap((group) => group.by_unit ?? []) ?? null;
    return rows ? stockUnitTotalsText(rows) : "";
  }, [flat, cursor, lots, totals]);
  const groupedLots = useMemo(() => warehouseGroups(lots, groupBy, sort, totals, !cursor), [lots, groupBy, sort, totals, cursor]);
  // «Колонки»: each table has its own order and set of columns, the viewer changes both. The layout is the person's own,
  // kept on the server (it follows them to another PC); this browser's copy opens the screen at once and stands in
  // while the server is out of reach. The name is always there; the column the rows are grouped by is the group header
  // already, not repeated in every row.
  const [layouts, setLayouts] = useState(readLayouts);
  // What this browser kept before this page wrote its own copy (a table never changed here is absent).
  const [localAtStart] = useState(readLocalLayouts);
  // Tables the viewer changed before the server answered keep that change.
  const touchedKinds = useRef(new Set<TableKind>());
  useEffect(() => {
    let live = true;
    void loadPersonalViews().then((views) => {
      if (!live || !views) return;
      const local = localAtStart;
      const fromServer: Partial<Record<TableKind, ColumnLayout>> = {};
      for (const tableKind of TABLE_KINDS) {
        if (touchedKinds.current.has(tableKind)) continue;
        const saved = views[STOCK_VIEWS[tableKind]];
        if (saved && typeof saved === "object") fromServer[tableKind] = readLayout(tableKind, saved);
        else migrateLocalView(STOCK_VIEWS[tableKind], ownLayout(tableKind, local[tableKind]));
      }
      if (Object.keys(fromServer).length) setLayouts((current) => ({ ...current, ...fromServer }));
    });
    return () => { live = false; };
  }, []);
  const kind: TableKind = flat ? "flat" : "grouped";
  const layout = layouts[kind];
  const groupColumn = !flat && (groupBy === "series" || groupBy === "type") ? groupBy : null;
  // A column shows when a lot seen during this visit fills it, and not when it is filled in under 5 % of them (owner 23.10:
  // «если что-то заполняется на 3 % — это мусор») — unless the person switched that column on in «Колонки» themselves.
  const switchedOn = (key: ColumnKey) => defaultLayout(kind).hidden.includes(key) && !layout.hidden.includes(key);
  const populatedColumns = useMemo(() => new Set(layout.order.filter((key) =>
    REQUIRED_STOCK_COLUMNS.includes(key)
    || (columnLots.some((lot) => hasColumnValue(key, lot)) && (!sparse.has(key) || switchedOn(key))),
  )), [layout, columnLots, sparse, kind]);
  const shownColumns = wideOrder(visibleColumns(layout, groupColumn).filter((key) => populatedColumns.has(key)));
  // Document columns switched on widen the table (it scrolls in its frame) instead of squeezing the name.
  const docsLayout = documentsLayout(shownColumns);
  // «Колонки» lists them in the order of the table.
  const chooserBase = chooserColumns(layout, groupColumn).filter((key) => populatedColumns.has(key));
  const chooserKeys = docsLayout ? wideOrder(chooserBase) : chooserBase;
  // A sort column that left the table (switched off, grouped by, or empty on every lot) hands the order back to the
  // article, so rows are never ordered by something the table does not show.
  const sortShown = sort.key === "article" || shownColumns.includes(sort.key as ColumnKey);
  useEffect(() => { if (!flat && !sortShown) setSort({ key: "article", desc: false }); }, [flat, sortShown]);
  const flatSortShown = flatSort.key === "grn" || shownColumns.includes(flatSort.key as ColumnKey);
  useEffect(() => { if (flat && !flatSortShown) setFlatSort({ key: "grn", desc: false }); }, [flat, flatSortShown]);
  // The leftmost column stays in view when the table is scrolled sideways.
  const pinned = shownColumns[0];
  const changeLayout = (change: (current: ColumnLayout) => ColumnLayout) => {
    const next = change(layouts[kind]);
    touchedKinds.current.add(kind);
    setLayouts((current) => ({ ...current, [kind]: next }));
    savePersonalView(STOCK_VIEWS[kind], next);
  };
  const resetLayout = () => {
    touchedKinds.current.add(kind);
    setLayouts((current) => ({ ...current, [kind]: defaultLayout(kind) }));
    resetPersonalView(STOCK_VIEWS[kind]);
  };
  useEffect(() => writeLayouts(layouts), [layouts]);

  /** Both tables are ordered by the server over the whole filter (a page holds the top of the whole warehouse, not of what
   *  happened to be loaded); the flat one has no grouping. */
  const serverOrder = () => ({ sort: activeSort.key, desc: activeSort.desc, group: flat ? "" as const : groupBy });

  /** The first server page only: the table is on screen after one request; the rest comes on demand. */
  async function reload(received: WarehouseLot[] = receivedLots.current) {
    const version = ++requestVersion.current;
    setTotalsStamp((value) => value + 1);
    setLoading(true);
    setError("");
    try {
      const page = await warehouseApi.list({ query, includeZero, warehouse, ...serverOrder() });
      if (version !== requestVersion.current) return;
      const read = mergeLots([], [...page.lots, ...received]);
      setLots(read);
      setColumnLots((current) => mergeLots(current, read));
      // The 5 % rule looks at this read only: what earlier reads and «Показать ещё» brought does not move it.
      setSparse(sparseColumns(read));
      setTotal(page.total);
      setCursor(page.next_cursor);
    } catch (reason) {
      if (version !== requestVersion.current) return;
      setError(reason instanceof Error ? reason.message : "Не удалось загрузить склад");
    } finally {
      if (version === requestVersion.current) setLoading(false);
    }
  }

  /** «Показать ещё» — the next server page; «Загрузить всё» — every remaining page (group totals need them). */
  async function loadMore(all: boolean) {
    if (!cursor || loadingMore) return;
    const version = requestVersion.current;
    setLoadingMore(true);
    setError("");
    try {
      let next: string | null = cursor;
      let loaded = lots;
      do {
        const page = await warehouseApi.list({ after: next, query, includeZero, warehouse, ...serverOrder() });
        if (version !== requestVersion.current) return;
        loaded = mergeLots(loaded, page.lots);
        setLots(loaded);
        setColumnLots((current) => mergeLots(current, page.lots));
        setTotal(page.total);
        next = page.next_cursor;
        setCursor(next);
      } while (all && next);
    } catch (reason) {
      if (version === requestVersion.current) setError(reason instanceof Error ? reason.message : "Не удалось загрузить склад");
    } finally {
      setLoadingMore(false);
    }
  }

  useEffect(() => {
    // Suggestions only: a failed load leaves the type field free, as before. The dictionary is an edit tool.
    if (readOnly) return;
    warehouseApi.itemTypes().then((types) => setTypeChoices(Array.isArray(types?.choices) ? types.choices : []), () => undefined);
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => void reload(), 250);
    return () => window.clearTimeout(timer);
  }, [query, warehouse, includeZero, flat, activeSort.key, activeSort.desc, groupBy]);

  useEffect(() => {
    if (lots.length === 0) { setLotItems({}); return; }
    let live = true;
    const ids = lots.map((lot) => lot.id);
    const parts: string[][] = [];
    for (let start = 0; start < ids.length; start += 500) parts.push(ids.slice(start, start + 500));
    // One batch per 500 visible lots; a failed read just leaves the lots without a chip.
    Promise.all(parts.map((part) => purchasingItemsApi.forLots(part)))
      .then((answers) => { if (live) setLotItems(Object.assign({}, ...answers)); })
      .catch(() => { if (live) setLotItems({}); });
    return () => { live = false; };
  }, [lots, itemsTick]);

  /** Closing «Внести позиции» reads the stock once more, so the table behind shows what was accepted. */
  function closeReceipt() {
    const received = receivedLots.current;
    receivedLots.current = [];
    setAdding(false);
    if (received.length > 0) void reload([]);
  }

  // The open lot as the table has it now (an operation replaced it), or as it was read by itself (`refreshOpenLot`) when the
  // table does not hold it: the newer of the two.
  const listed = openLot ? lots.find((lot) => lot.id === openLot.id) : undefined;
  const shownLot = !openLot ? null : !listed ? openLot : openLot.version > listed.version ? { ...listed, ...openLot } : listed;

  // After every read of the table: an open lot the table does not hold is read by itself.
  useEffect(() => {
    const open = openRef.current;
    if (!loading && open && !lots.some((lot) => lot.id === open.id)) void refreshOpenLot();
  }, [lots, loading]);

  /** Reads the open lot by itself after the table was read again: a lot the table no longer holds (written off to zero, on
   *  a page not loaded) stays current in its window; a lot gone from the stock closes the window and says so. */
  async function refreshOpenLot() {
    const open = openRef.current;
    if (!open) return;
    try {
      const page = await warehouseApi.list({ query: open.grn, includeZero: true });
      const found = page.lots.find((lot) => lot.id === open.id);
      if (openRef.current?.id !== open.id) return;
      if (found) setOpenLot(found);
      else { setOpenLot(null); setOpenNotice(`Партии ${open.grn}${open.package ? ` / ${open.package}` : ""} больше нет на складе — окно закрыто.`); }
    } catch {
      // Unreadable now: the window keeps what it has; the next read refreshes it.
    }
  }

  const canPrint = useCanPrint();
  async function openPutawaySheet() {
    setPutawayError("");
    setPutawayBusy(true);
    try {
      const { sheet } = await receivingApi.putawaySheet();
      openPrintSheet(sheet);
    } catch (reason) {
      setPutawayError(reason instanceof Error ? reason.message : "Не удалось сформировать лист перемещения");
    } finally {
      setPutawayBusy(false);
    }
  }

  async function mutate(key: string, operation: () => Promise<unknown>) {
    if (busy || loading) return;
    requestVersion.current += 1;
    setBusy(key);
    setError("");
    try {
      const result = await operation();
      // The server answers with the touched lot(s): only those rows change, nothing is re-read.
      const touched = touchedLots(result);
      if (touched) {
        setLots((current) => replaceLots(current, touched));
        setColumnLots((current) => {
          // Operation replies omit delivery metadata; preserve it just as the displayed rows do.
          const known = new Set(current.map((lot) => lot.id));
          return [...replaceLots(current, touched), ...touched.filter((lot) => !known.has(lot.id))];
        });
        setTotalsStamp((value) => value + 1);
        // The open lot takes the server's answer at once, also when the table does not hold it (a «Показать ещё» page
        // read again, a lot at zero): no moment of old numbers with live buttons.
        const open = openRef.current && touched.find((lot) => lot.id === openRef.current!.id);
        if (open) setOpenLot((current) => current && current.id === open.id ? { ...current, ...open } : current);
      }
      else await reload();
    } catch (reason) {
      // A lot changed by someone else (409): the stock (and with it the open lot) is read again, so the window and the form
      // show the lot as it is now instead of refusing the same stale version again and again.
      if (reason instanceof ApiError && reason.status === 409) await reload();
      setError(reason instanceof Error ? reason.message : "Складская операция не выполнена");
      throw reason;
    } finally {
      setBusy("");
    }
  }

  return (
    <LotItems.Provider value={{ items: lotItems, reload: () => setItemsTick((n) => n + 1) }}>
    <section className="page stock-page">
      <header className="page-head">
        <h1>Склад</h1>
        {/* A failed first load is an error, not an empty stock (SHELL-05): no «0 партий». */}
        {(lots.length > 0 || !error) && <span className="page-count">{countLabel(total, ["партия", "партии", "партий"])}</span>}
        {reserveTotal && <span className="page-sub" role="status">{reserveTotal}</span>}
        {/* The daily actions stay in sight; the reference tools sit behind «Ещё» (every one still one click away). */}
        <div className="page-actions">
          <button className="secondary" disabled={loading || Boolean(busy)} onClick={() => void reload()}>{loading ? "Обновляем…" : "Обновить"}</button>
          {!readOnly && canPrint && <button className="secondary" disabled={putawayBusy} onClick={() => void openPutawaySheet()}>Лист перемещения</button>}
          {!readOnly && <button className="secondary" disabled={loading || Boolean(busy)} onClick={() => { setMoveLot(null); setMoveOpen(true); }}>↔ Переместить</button>}
          <MoreMenu items={[
            ...(readOnly ? [] : [
              { label: "Стеллажи", run: () => setPanel((value) => value === "racks" ? "" : "racks") },
              { label: "Типы", run: () => setPanel((value) => value === "types" ? "" : "types") },
              { label: "Выгрузить", disabled: Boolean(busy), run: () => {
                setError("");
                downloadStockTable().catch((reason) => setError(reason instanceof Error ? reason.message : "Не удалось выгрузить."));
              } },
            ]),
            // The import is the administrator's (the server answers 403 to a storekeeper): nobody sees a tool they cannot use.
            ...(admin ? [
              { label: "Загрузить правки", run: () => setPanel((value) => value === "import" ? "" : "import") },
              { label: "Журнал склада", run: () => setPanel((value) => value === "journal" ? "" : "journal") },
              { label: "Распознавание УПД", run: () => setUpdSetup(true) },
            ] : []),
          ]} />
          {updSetup && <UpdRecognitionWindow close={() => setUpdSetup(false)} />}
          <PrintSetupButton kind="lot" readOnly={readOnly} />
          {!readOnly && <button className="primary" disabled={loading || Boolean(busy)} onClick={() => { if (adding) closeReceipt(); else setAdding(true); }}>+ Внести позиции</button>}
        </div>
      </header>
      {views}
      {error && <div className="error-banner" role="alert">{error}</div>}
      {putawayError && <div className="error-banner" role="alert">{putawayError}</div>}
      {openNotice && <p className="warning-inline" role="status">{openNotice}</p>}
      {/* Wording from SUPPLYMAP «Склад 0.5» (PortalApp.html wh-hint). */}
      {readOnly && <p className="page-sub">Склад открыт вам только на просмотр.</p>}
      <div className="filters table-toolbar stock-toolbar">
        {/* One field for both (owner 22.10): typing filters the table; with warehouse.scan Enter opens the ГРН / place. */}
        <form className="stock-search-form" role="search"
          onSubmit={(event) => { event.preventDefault(); setScanRequest({ code: query, at: Date.now() }); }}>
          <input ref={searchRef} className="search stock-search" aria-label="Поиск по складу" autoComplete="off" spellCheck={false}
            placeholder="Скан, ГРН, место или слова: артикул, название…"
            title="Enter по ГРН или месту открывает карточку"
            value={query} onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => { if (event.key === "Escape") { setQuery(""); setScanRequest(null); } }} />
        </form>
        <label className="check-inline"><input type="checkbox" checked={includeZero} onChange={(event) => setIncludeZero(event.target.checked)} />показывать нулевые</label>
        <label className="inline-select">группировать<select aria-label="Группировка склада" value={groupBy} onChange={(event) => setGroupBy(event.target.value as typeof groupBy)}>
          <option value="">нет</option><option value="type">по типу</option><option value="place">по месту (полка)</option><option value="name">по наименованию</option><option value="series">по партии поставщика</option><option value="grn">по ГРН</option>
        </select></label>
        <select aria-label="Склад" value={warehouse} onChange={(event) => setWarehouse(event.target.value)}>
          <option value="">Все склады</option><option value="ЦАР">ЦАР</option><option value="ЖУК">ЖУК</option>
        </select>
        <div className="toolbar-end">
          <button className="secondary" aria-pressed={flat} onClick={() => setFlat((value) => !value)}>{flat ? "Остатки по позициям" : "Таблица склада"}</button>
          <ColumnChooser
            keys={chooserKeys}
            hidden={layout.hidden}
            onToggle={(key, shown) => changeLayout((current) => ({ ...current, hidden: shown ? current.hidden.filter((item) => item !== key) : [...current.hidden, key] }))}
            onMove={(key, step) => changeLayout((current) => ({ ...current, order: moveColumn(current.order, key, step, chooserKeys) }))}
            onReset={resetLayout}
          />
        </div>
      </div>
      <WarehouseScanResults request={scanRequest} inputRef={searchRef} readOnly={readOnly}
        disabled={Boolean(busy) || loading} mutate={mutate} onClose={() => setScanRequest(null)} />
      {panel === "types" && <ItemTypesPanel
        onClose={() => setPanel("")}
        onChanged={async (types, renamed) => {
          setTypeChoices(types.choices);
          if (renamed) await reload();
        }}
      />}
      {admin && panel === "import" && <StockImportPanel onClose={() => setPanel("")} onApplied={() => reload()} />}
      {panel === "racks" && <RackLayoutPanel onClose={() => setPanel("")} />}
      {panel === "journal" && <StockJournalPanel onClose={() => setPanel("")} />}
      {adding && <WarehouseReceipt
        knownLots={lots}
        typeChoices={typeChoices}
        onClose={() => closeReceipt()}
        onAccepted={(accepted) => {
          receivedLots.current = mergeLots(receivedLots.current, [accepted]);
          requestVersion.current += 1;
          setLots((current) => mergeLots(current, [accepted]));
          setColumnLots((current) => mergeLots(current, [accepted]));
          void reload();
        }}
      />}
      {moveOpen && <MoveStockDialog
        preset={moveLot}
        lots={lots}
        busy={Boolean(busy) || loading}
        mutate={mutate}
        onClose={() => setMoveOpen(false)}
      />}
      {/* The lot window steps aside while «Переместить…» it opened is up, and comes back after it. */}
      {shownLot && !moveOpen && <LotWindow key={shownLot.id} lot={shownLot} busy={busy === shownLot.id} disabled={Boolean(busy) || loading}
        mutate={mutate} onMove={(item) => { setMoveLot(item); setMoveOpen(true); }} history={admin || !readOnly} readOnly={readOnly}
        canLink={canEditReferences} canFinish={canFinish} typeChoices={typeChoices} close={closeLot} />}
      {flat ? <div className="table-wrap">
        <table className="grid wide compact stock-table" aria-label="Таблица склада"
          style={docsLayout ? { minWidth: docsLayout.minWidth } : undefined}>
          <colgroup>{shownColumns.map((key) => <col key={key} className={`stock-col-${key}`}
            style={docsLayout?.widths[key] ? { width: docsLayout.widths[key] } : undefined} />)}</colgroup>
          <thead><tr>{shownColumns.map((key) => <th key={key} className={classes(columnClass(key), key === pinned && "stock-pin")} aria-sort={flatSort.key === key ? (flatSort.desc ? "descending" : "ascending") : undefined}>
            {isSortKey(key)
              ? <button type="button" className="th-sort" title={COLUMN_HINTS[key]} onClick={() => setFlatSort((current) => ({ key, desc: current.key === key ? !current.desc : false }))}>{columnTitle(key)}{flatSort.key === key ? (flatSort.desc ? " ▼" : " ▲") : ""}</button>
              : <span title={COLUMN_HINTS[key]}>{columnTitle(key)}</span>}
          </th>)}</tr></thead>
          {/* A row opens the same lot window as in the grouped table: write-off, move, edit and history from here too. */}
          <tbody>{lots.map((lot) => {
            const open = () => { setOpenNotice(""); setOpenLot(lot); };
            return <tr key={lot.id} className={openLot?.id === lot.id ? "stock-article-row open" : "stock-article-row"} title="Открыть партию" onClick={open}>
              {shownColumns.map((column) => flatCell(column, lot, column === pinned, lotItems[lot.id], purposeText, open))}
            </tr>;
          })}</tbody>
        </table>
      </div> : <div className="table-wrap">
        <table className="grid wide compact stock-table" style={docsLayout ? { minWidth: docsLayout.minWidth } : undefined}>
          <colgroup>{shownColumns.map((key) => <col key={key} className={`stock-col-${key}`}
            style={docsLayout?.widths[key] ? { width: docsLayout.widths[key] } : undefined} />)}</colgroup>
          {/* The server orders the whole filter by every sortable column (`SORT_KEYS`), lot by lot, before cutting the page. */}
          <thead><tr>{shownColumns.map((key) => <th key={key} className={classes(columnClass(key), key === pinned && "stock-pin")} aria-sort={sort.key === key ? (sort.desc ? "descending" : "ascending") : undefined}>
            {isSortKey(key)
              ? <button type="button" className="th-sort" title={COLUMN_HINTS[key]} onClick={() => setSort((current) => ({ key, desc: current.key === key ? !current.desc : false }))}>{columnTitle(key)}{sort.key === key ? (sort.desc ? " ▼" : " ▲") : ""}</button>
              : <span title={COLUMN_HINTS[key]}>{columnTitle(key)}</span>}
          </th>)}</tr></thead>
          <tbody>{groupedLots.map((group) => <ArticleGroup
            key={group.key}
            group={group}
            columns={shownColumns}
            pinned={pinned}
            openId={openLot?.id ?? ""}
            open={(lot) => { setOpenNotice(""); setOpenLot(lot); }}
            purposeText={purposeText}
          />)}</tbody>
        </table>
      </div>}
      {cursor && <div className="table-more">
        <span className="page-sub" role="status">Показано {lots.length} из {total}.{totalsState.error ? ` ${totalsState.error}.` : ""}</span>
        <LoadMore busy={loadingMore || loading} token={lots.length} onMore={() => void loadMore(false)} />
        <button className="secondary small" disabled={loadingMore || loading} onClick={() => void loadMore(true)}>Загрузить всё</button>
      </div>}
      {!lots.length && !loading && !error && (query.trim()
        ? <div className="empty">По «{query.trim()}» ничего не найдено. <button type="button" className="link-button" onClick={() => { setQuery(""); setScanRequest(null); }}>Сбросить поиск</button></div>
        : <div className="empty">{includeZero ? "Склад пуст." : "Позиций с остатком нет. Включите «показывать нулевые», чтобы увидеть израсходованные партии."}</div>)}
    </section>
    </LotItems.Provider>
  );
}

/** A layout this browser kept that differs from the table's default (every visit used to write the default too). */
function ownLayout(kind: TableKind, stored: unknown): ColumnLayout | null {
  if (!stored || typeof stored !== "object") return null;
  const layout = readLayout(kind, stored);
  const fallback = defaultLayout(kind);
  // «Партий» left the default on 09.12: the old default (with it shown) is not the person's own either.
  const hiddenOf = (keys: ColumnKey[]) => keys.filter((key) => key !== "lots").sort().join();
  const same = layout.order.join() === fallback.order.join() && hiddenOf(layout.hidden) === hiddenOf(fallback.hidden);
  return same ? null : layout;
}

/** Lots with the same id once, in the order they came. */
function mergeLots(current: WarehouseLot[], more: WarehouseLot[]) {
  return [...new Map([...current, ...more].map((lot) => [lot.id, lot])).values()];
}

/** The lots an operation returned (`lot` or `lots`), or null when its answer names none. */
function touchedLots(result: unknown): WarehouseLot[] | null {
  const answer = result as { lot?: WarehouseLot; lots?: WarehouseLot[] } | null | undefined;
  if (answer?.lot?.id) return [answer.lot];
  if (Array.isArray(answer?.lots) && answer.lots.every((lot) => lot?.id)) return answer.lots;
  return null;
}

function replaceLots(current: WarehouseLot[], touched: WarehouseLot[]) {
  const byId = new Map(touched.map((lot) => [lot.id, lot]));
  return current.map((lot) => byId.has(lot.id) ? { ...lot, ...byId.get(lot.id)! } : lot);
}

/** Sums of an article or a group over every lot of the filter; null while the server has not answered and not all lots are loaded. */
type RowTotals = { balance: string; reserved?: string; available?: string; lots: number; units: string[] };

type WarehouseArticle = {
  key: string;
  article: string;
  lots: WarehouseLot[];
  totals: RowTotals | null;
};

type WarehouseGroup = {
  key: string;
  label: string;
  articles: WarehouseArticle[];
  totals: (RowTotals & { articles: number }) | null;
};

const warehouseCollator = new Intl.Collator("ru", { numeric: true, sensitivity: "base" });

function articleKey(lot: WarehouseLot) {
  const identity = (lot.article || lot.name).trim().replace(/\s+/g, " ").toLocaleLowerCase("ru");
  return identity || `\u0001грн ${lot.grn}/${lot.package}`;
}

function shelf(location: string) {
  return location.replace(/\s+/g, "").toUpperCase().match(/^(\d+[A-ZА-Я])/)?.[1] ?? location;
}

/** The columns the grouped table is ordered by (the server's `sort`): every column but «Назначение» and «Файл УПД». */
const SORT_KEYS = [
  "type", "grn", "balance", "reserved", "available", "lots", "place", "received_on", "series", "article", "name", "warehouse",
  "maker", "maker_article", "supplier_article", "upd_name", "invoice_name", "invoice_number", "invoice_date", "upd_number", "upd_date", "prd_number", "prd_date",
] as const;
type SortKey = typeof SORT_KEYS[number];
const isSortKey = (key: ColumnKey): key is SortKey => (SORT_KEYS as readonly string[]).includes(key);

function columnClass(key: ColumnKey) {
  return key === "name" ? "stock-name" : key === "balance" || key === "lots" || key === "available" || key === "reserved" ? "num" : undefined;
}

function classes(...names: Array<string | false | undefined>) {
  return names.filter(Boolean).join(" ") || undefined;
}

/** Repeating our article adds no identifying information to a lot. */
function makerArticle(lot: WarehouseLot): string {
  const value = lot.maker_article?.trim() ?? "";
  return value.toLocaleLowerCase("ru") === lot.article.trim().toLocaleLowerCase("ru") ? "" : value;
}

/** The columns some lots fill, but fewer than 5 % of them (`filledEnough`). */
function sparseColumns(lots: WarehouseLot[]): ReadonlySet<ColumnKey> {
  return new Set((Object.keys(COLUMN_TITLES) as ColumnKey[]).filter((key) => {
    const filled = lots.filter((lot) => hasColumnValue(key, lot)).length;
    return filled > 0 && !filledEnough(key, filled, lots.length);
  }));
}

/** Values as displayed, including delivery fields. Numeric zero is data; whitespace and duplicate articles are not. */
function hasColumnValue(key: ColumnKey, lot: WarehouseLot): boolean {
  let value: string | null | undefined;
  switch (key) {
    case "lots": return true;
    case "type": value = lot.item_type; break;
    case "place": value = lot.storage_location; break;
    case "received_on": return true; // a column of its own right: the empty cells say «до переноса» or nothing
    case "maker": value = lot.manufacturer; break;
    case "maker_article": value = makerArticle(lot); break;
    case "grn": value = `${lot.grn}${lot.package}`; break;
    case "invoice_number": case "invoice_date": case "upd_number": case "upd_date": case "prd_number": case "prd_date":
      value = lot.receipt?.[key]; break;
    case "upd_file": value = lot.receipt?.scan_file; break;
    default: value = lot[key];
  }
  return Boolean(value?.trim());
}

/** A row is one lot (27.10), so the value is that lot's own, as the server's `sort_stock_lots` reads it. */
function sortValue(item: WarehouseArticle, key: SortKey): string | number {
  const lot = item.lots[0];
  switch (key) {
    case "type": return distinct(item.lots, "item_type");
    case "grn": return distinct(item.lots, "grn");
    case "balance": return Number(item.totals?.balance ?? quantity(item.lots, "balance"));
    case "reserved": return Number(item.totals?.reserved ?? quantity(item.lots, "reserved"));
    case "available": return Number(item.totals?.available ?? quantity(item.lots, "available"));
    case "lots": return item.totals?.lots ?? item.lots.length;
    case "place": return distinct(item.lots, "storage_location");
    case "received_on": return lot?.received_on ?? "";
    case "series": return distinct(item.lots, "series");
    case "name": return distinct(item.lots, "name");
    case "warehouse": return distinct(item.lots, "warehouse");
    case "maker": return lot?.manufacturer ?? "";
    case "maker_article": return lot?.maker_article ?? "";
    case "supplier_article": return lot?.supplier_article ?? "";
    case "upd_name": return lot?.upd_name ?? "";
    case "invoice_name": return lot?.invoice_name ?? "";
    case "invoice_number": case "invoice_date": case "upd_number": case "upd_date": case "prd_number": case "prd_date":
      return lot?.receipt?.[key] ?? "";
    default: return item.article;
  }
}

function compareArticles(left: WarehouseArticle, right: WarehouseArticle, sort: { key: SortKey; desc: boolean }) {
  const a = sortValue(left, sort.key);
  const b = sortValue(right, sort.key);
  const order = typeof a === "number" && typeof b === "number" ? a - b : warehouseCollator.compare(String(a), String(b));
  if (order) return sort.desc ? -order : order;
  // Ties as on the server: the article key, then the lot id — the loaded page continues the server's order.
  const [leftLot, rightLot] = [left.lots[0], right.lots[0]];
  const byArticle = leftLot && rightLot ? warehouseCollator.compare(articleKey(leftLot), articleKey(rightLot)) : 0;
  return byArticle || (leftLot && rightLot ? (leftLot.id < rightLot.id ? -1 : leftLot.id > rightLot.id ? 1 : 0) : warehouseCollator.compare(left.key, right.key));
}

function loadedTotals(lots: WarehouseLot[]): RowTotals {
  return { balance: quantity(lots, "balance"), reserved: quantity(lots, "reserved"), available: quantity(lots, "available"), lots: lots.length, units: [...new Set(lots.map((lot) => lot.unit).filter(Boolean))] };
}

function warehouseGroups(
  lots: WarehouseLot[],
  groupBy: "" | "type" | "place" | "name" | "series" | "grn",
  sort: { key: SortKey; desc: boolean },
  totals: WarehouseTotals | null = null,
  complete = false,
): WarehouseGroup[] {
  const byGroup = new Map<string, WarehouseTotals["groups"][number]>((totals?.groups ?? []).map((item) => [item.group, item]));
  const groupMap = new Map<string, WarehouseLot[]>();
  for (const lot of lots) {
    const value = groupBy === "type" ? lot.item_type
      : groupBy === "place" ? shelf(lot.storage_location)
      : groupBy === "name" ? lot.name
      : groupBy === "series" ? lot.series
      : groupBy === "grn" ? lot.grn
      : "";
    const key = value.trim();
    groupMap.set(key, [...(groupMap.get(key) ?? []), lot]);
  }
  const groups = [...groupMap.entries()]
    .sort(([left], [right]) => !left ? 1 : !right ? -1 : warehouseCollator.compare(left, right))
    .map(([groupKey, groupLots]) => {
      const articleMap = new Map<string, WarehouseLot[]>();
      for (const lot of groupLots) {
        const key = articleKey(lot);
        articleMap.set(key, [...(articleMap.get(key) ?? []), lot]);
      }
      const groupTotal = byGroup.get(groupKey);
      return {
        totals: groupTotal ? { ...groupTotal } : complete ? { ...loadedTotals(groupLots), articles: articleMap.size } : null,
        key: `${groupBy}:${groupKey}`,
        label: !groupBy ? "" : groupKey || ({ type: "Без типа", place: "Без места", name: "Без наименования", series: "Без партии поставщика", grn: "Без ГРН" })[groupBy],
        // A row is one lot (owner 27.10.2026: lots of one article differ in ГРН, place and documents — «объединять
        // одинаковый артикул неправильно»); the group heading still counts the articles.
        articles: groupLots
          .map((lot) => ({
            key: `${groupBy}:${groupKey}:${articleKey(lot)}:${lot.id}`,
            article: lot.article || lot.name,
            lots: [lot],
            totals: loadedTotals([lot]),
          }))
          .sort((left, right) => compareArticles(left, right, sort)),
      };
    });
  // A column sort orders the groups too, by their first row (product walk 08.12: with one lot per group a sort that
  // only works inside a group looks dead). The default — by article — keeps the groups by name. The list holds the whole
  // filter (the server sends it in one answer), so this is the order of the whole warehouse, not of one page.
  if (sort.key === "article") return groups;
  return groups.sort((left, right) => {
    const [a, b] = [left.articles[0], right.articles[0]];
    return a && b ? compareArticles(a, b, sort) : a ? -1 : b ? 1 : 0;
  });
}

function distinct(lots: WarehouseLot[], field: keyof WarehouseLot) {
  return [...new Set(lots.map((lot) => String(lot[field] ?? "")).filter(Boolean))].join(" · ");
}

/** Places as in SUPPLYMAP: the first three, then «+N». */
function places(lots: WarehouseLot[]) {
  const all = [...new Set(lots.map((lot) => lot.storage_location).filter(Boolean))];
  return all.slice(0, 3).join(" · ") + (all.length > 3 ? ` +${all.length - 3}` : "");
}

function quantity(lots: WarehouseLot[], field: "balance" | "available" | "reserved") {
  return String(Math.round(lots.reduce((sum, lot) => sum + Number(lot[field]), 0) * 1_000_000) / 1_000_000);
}

/** «Под какие заявки»: one line per holder of the reserve — «REQ.26.0000012 · 719К.2 КБ12 — 100 шт». */
function holdersTitle(lots: WarehouseLot[]) {
  return lots.flatMap((lot) => lot.reserve_holders ?? [])
    .map((holder) => `${holder.label} — ${formatQty(holder.quantity, holder.unit)}`.trim()).join("\n") || undefined;
}

/** Group header: free stock first when something is reserved — «свободно 21 шт (остаток 101, резерв 80)»; otherwise «остаток 101 шт». */
function groupStockText(totals: RowTotals, unit: string) {
  if (!(Number(totals.reserved) > 0)) return ` · остаток ${formatQty(totals.balance, unit)}`;
  const free = totals.available ?? String(Math.round((Number(totals.balance) - Number(totals.reserved)) * 1_000_000) / 1_000_000);
  return ` · свободно ${formatQty(free, unit)} (остаток ${formatNumber(totals.balance)}, резерв ${formatNumber(totals.reserved)})`;
}

/** Tooltip of «Свободно»: the raw balance and the reserve it is made of, «остаток 101 шт · резерв 80 шт». */
function balanceTitle(balance: string, reserved: string, unit: string) {
  return `остаток ${formatQty(balance, unit)}${Number(reserved) > 0 ? ` · резерв ${formatQty(reserved, unit)}` : ""}`;
}

/** «Резерв»: the quantity with the unit, a dim «—» when nothing is reserved; the tooltip says by whom. */
function reserveCell(key: ColumnKey, amount: string, unit: string, lots: WarehouseLot[], pinned: boolean) {
  const held = Number(amount) > 0;
  return <td key={key} className={classes("num", pinned && "stock-pin", !held && "stock-dim")} title={held ? holdersTitle(lots) : undefined}>{held ? formatQty(amount, unit) : "—"}</td>;
}

/** A cell cut to its column with «…»; the full text is the tooltip. */
function cutCell(key: ColumnKey, text: string, pinned: boolean, className = "") {
  return <td key={key} className={classes("cut", className, pinned && "stock-pin")} title={text || undefined}>{text}</td>;
}

/** One lot of «Таблица склада», cell by cell in the order of the visible columns. */
function flatCell(key: ColumnKey, lot: WarehouseLot, pinned: boolean, brief?: ItemBrief, purposeText: (value: string) => string = (value) => value,
  open?: () => void) {
  switch (key) {
    case "name": return <td key={key} className={classes("stock-name", pinned && "stock-pin")} title={lot.name || undefined}>
      {/* The name is the keyboard way into the row's lot window (the row itself takes the mouse). */}
      {open ? <button type="button" className="link-button table-link" data-lot-open={lot.id} title={lot.name || undefined} aria-haspopup="dialog"
        aria-label={`Открыть партию ${lot.grn}${lot.package ? ` / ${lot.package}` : ""}`}
        onClick={(event) => { event.stopPropagation(); open(); }}>{lot.name || lot.article || "—"}</button> : lot.name || "—"}
      {brief && itemMark(lot.name || "", brief.name, `Позиция номенклатуры (связь: ${VIA_LABELS[brief.via]})`)}</td>;
    case "article": return cutCell(key, lot.article || "—", pinned);
    case "grn": return cutCell(key, `${lot.grn}${lot.package ? ` · ${lot.package}` : ""}`, pinned, "stock-grn");
    case "balance": return <td key={key} className={classes("num", pinned && "stock-pin")}><strong>{formatQty(lot.balance, lot.unit)}</strong></td>;
    case "available": return <td key={key} className={classes("num", pinned && "stock-pin")} title={balanceTitle(lot.balance, lot.reserved, lot.unit)}><strong>{formatQty(lot.available, lot.unit)}</strong></td>;
    case "reserved": return reserveCell(key, lot.reserved, lot.unit, [lot], pinned);
    case "place": return cutCell(key, lot.storage_location || "—", pinned);
    case "received_on": return receivedCell(key, [lot], pinned);
    case "warehouse": return cutCell(key, lot.warehouse, pinned);
    case "purpose": return cutCell(key, purposeText(lot.purpose) || "—", pinned);
    case "series": return cutCell(key, lot.series || "—", pinned);
    case "type": return typeCell(key, lot.item_type, pinned);
    case "maker": return dimCell(key, lot.manufacturer ?? "", pinned);
    case "maker_article": return dimCell(key, makerArticle(lot), pinned);
    case "supplier_article": return cutCell(key, lot.supplier_article || "", pinned);
    case "upd_name": return cutCell(key, lot.upd_name || "", pinned);
    case "invoice_name": return cutCell(key, lot.invoice_name || "", pinned);
    case "invoice_number": return cutCell(key, lot.receipt?.invoice_number || "", pinned);
    case "invoice_date": return cutCell(key, shortDate(lot.receipt?.invoice_date), pinned, "num");
    case "upd_number": return cutCell(key, lot.receipt?.upd_number || "", pinned);
    case "upd_date": return cutCell(key, shortDate(lot.receipt?.upd_date), pinned, "num");
    case "prd_number": return cutCell(key, lot.receipt?.prd_number || "", pinned);
    case "prd_date": return cutCell(key, shortDate(lot.receipt?.prd_date), pinned, "num");
    case "upd_file": return <td key={key} className={classes(pinned && "stock-pin")} onClick={(event) => event.stopPropagation()}>
      {lot.receipt?.scan_file ? <a href={lot.receipt.scan_file} target="_blank" rel="noreferrer" aria-label={`Файл УПД партии ${lot.grn}`}>открыть</a> : null}
    </td>;
    default: return null;
  }
}

/** The nomenclature item next to a lot or article name: a full second line only when it is named differently,
 *  otherwise a quiet ◆ — the same words twice is noise. */
function itemMark(name: string, itemName: string | undefined, title: string) {
  if (!itemName) return null;
  const same = itemName.trim().toLocaleLowerCase("ru") === name.trim().toLocaleLowerCase("ru");
  return same
    ? <span className="lot-item-mark" title={`${title}: ${itemName}`} aria-label={`${title}: ${itemName}`}>◆</span>
    : <small className="muted lot-item-chip" title={title}>{itemName}</small>;
}

/** One article (all its lots) of the grouped table, cell by cell in the order of the visible columns. */
function articleCell(key: ColumnKey, item: WarehouseArticle, open: () => void, pinned: boolean, briefs: Record<string, ItemBrief>, purposeText: (value: string) => string) {
  switch (key) {
    case "name": {
      const name = distinct(item.lots, "name") || item.article || "Без наименования";
      // Nomenclature item(s) of the article's lots («Номенклатура»): one name, or «N позиций» when they differ.
      const items = [...new Set(item.lots.map((lot) => briefs[lot.id]?.name).filter(Boolean))];
      const chip = items.length === 1 ? items[0] : items.length > 1 ? `${items.length} позиции номенклатуры` : "";
      return <td key={key} className={classes("stock-name", pinned && "stock-pin")}><button type="button" className="link-button table-link" data-lot-open={item.lots.length === 1 ? item.lots[0].id : undefined} title={name} aria-haspopup="dialog" aria-label={`Открыть партию ${item.lots.map((lot) => lot.grn + (lot.package ? ` / ${lot.package}` : "")).join(", ")}`} onClick={(event) => { event.stopPropagation(); open(); }}>{name}</button>{chip && itemMark(name, chip, "Позиция номенклатуры")}</td>;
    }
    case "article": return cutCell(key, item.article || "—", pinned);
    case "grn": return grnCell(key, item.lots, pinned);
    case "balance": {
      if (!item.totals) return <td key={key} className={classes("num", pinned && "stock-pin")} title="Итог считается">…</td>;
      const unit = item.totals.units.join(" · ");
      return <td key={key} className={classes("num", pinned && "stock-pin")}><strong>{formatQty(item.totals.balance, unit)}</strong></td>;
    }
    case "reserved": {
      if (!item.totals) return <td key={key} className={classes("num", pinned && "stock-pin")} title="Итог считается">…</td>;
      return reserveCell(key, item.totals.reserved ?? quantity(item.lots, "reserved"), item.totals.units.join(" · "), item.lots, pinned);
    }
    case "available": {
      if (!item.totals) return <td key={key} className={classes("num", pinned && "stock-pin")} title="Итог считается">…</td>;
      const unit = item.totals.units.join(" · ");
      const free = item.totals.available ?? quantity(item.lots, "available");
      return <td key={key} className={classes("num", pinned && "stock-pin")} title={balanceTitle(item.totals.balance, item.totals.reserved ?? quantity(item.lots, "reserved"), unit)}><strong>{formatQty(free, unit)}</strong></td>;
    }
    case "lots": return <td key={key} className={classes("num", pinned && "stock-pin")}>{item.totals ? item.totals.lots : "…"}</td>;
    case "place": return <td key={key} className={classes("cut", pinned && "stock-pin")} title={distinct(item.lots, "storage_location") || undefined}>{places(item.lots)}</td>;
    case "received_on": return receivedCell(key, item.lots, pinned);
    case "warehouse": return dimCell(key, distinct(item.lots, "warehouse"), pinned);
    case "series": return dimCell(key, distinct(item.lots, "series"), pinned);
    case "type": return typeCell(key, distinct(item.lots, "item_type"), pinned);
    case "maker": return agreeCell(key, item.lots.map((lot) => lot.manufacturer ?? ""), pinned);
    case "maker_article": return agreeCell(key, item.lots.map(makerArticle), pinned);
    case "supplier_article": return agreeCell(key, item.lots.map((lot) => lot.supplier_article ?? ""), pinned);
    case "purpose": return agreeCell(key, item.lots.map((lot) => purposeText(lot.purpose)), pinned);
    case "upd_name": return agreeCell(key, item.lots.map((lot) => lot.upd_name ?? ""), pinned);
    case "invoice_name": return agreeCell(key, item.lots.map((lot) => lot.invoice_name ?? ""), pinned);
    case "invoice_number": return agreeCell(key, item.lots.map((lot) => lot.receipt?.invoice_number ?? ""), pinned);
    case "invoice_date": return agreeCell(key, item.lots.map((lot) => shortDate(lot.receipt?.invoice_date)), pinned, "num");
    case "upd_number": return agreeCell(key, item.lots.map((lot) => lot.receipt?.upd_number ?? ""), pinned);
    case "upd_date": return agreeCell(key, item.lots.map((lot) => shortDate(lot.receipt?.upd_date)), pinned, "num");
    case "prd_number": return agreeCell(key, item.lots.map((lot) => lot.receipt?.prd_number ?? ""), pinned);
    case "prd_date": return agreeCell(key, item.lots.map((lot) => shortDate(lot.receipt?.prd_date)), pinned, "num");
    case "upd_file": {
      // One file — «открыть»; the lots of several deliveries — a numbered link per file.
      const files = [...new Map(item.lots.filter((lot) => lot.receipt?.scan_file).map((lot) => [lot.receipt!.scan_file!, lot.grn])).entries()];
      return <td key={key} className={classes(pinned && "stock-pin", !files.length && "stock-dim")} onClick={(event) => event.stopPropagation()}>
        {!files.length ? "—" : files.length === 1
          ? <a href={files[0][0]} target="_blank" rel="noreferrer" aria-label={`Файл УПД партии ${files[0][1]}`}>открыть</a>
          : files.map(([file, grn], index) => <Fragment key={file}>{index > 0 && " "}<a href={file} target="_blank" rel="noreferrer" title={`Файл УПД партии ${grn}`} aria-label={`Файл УПД партии ${grn}`}>{index + 1}</a></Fragment>)}
      </td>;
    }
    default: return null;
  }
}

/** A text cell with a dim «—» when empty. */
function dimCell(key: ColumnKey, text: string, pinned: boolean) {
  return text ? cutCell(key, text, pinned) : <td key={key} className={classes("cut stock-dim", pinned && "stock-pin")}>—</td>;
}

/** Short text stays on one line, with the full type available in its title. */
function typeCell(key: ColumnKey, text: string, pinned: boolean) {
  return dimCell(key, text, pinned);
}

/** A position's value from its lots: the one they agree on, else «N разн.» with every value in the tooltip. */
/** «Принято»: the day the lot was accepted, as the server reads it (the shop's day — never the browser's zone). A lot carried over
 *  from the old system has no such day: an empty cell that says why; a lot without a record — an empty cell. */
function receivedCell(key: ColumnKey, lots: WarehouseLot[], pinned: boolean) {
  const shown = agreeing(lots.map((lot) => shortDate(lot.received_on)));
  if (shown.text) return agreeCell(key, lots.map((lot) => shortDate(lot.received_on)), pinned);
  const before = lots.length > 0 && lots.every((lot) => lot.received_legacy);
  return <td key={key} className={classes("cut stock-dim", pinned && "stock-pin")} title={before ? "принято до переноса в ERP" : undefined}>—</td>;
}

function agreeCell(key: ColumnKey, values: string[], pinned: boolean, className = "") {
  const shown = agreeing(values);
  if (!shown.text) return <td key={key} className={classes("cut stock-dim", className, pinned && "stock-pin")}>—</td>;
  return <td key={key} className={classes("cut", className, shown.many && "stock-dim", pinned && "stock-pin")} title={shown.title}>{shown.text}</td>;
}

/** ГРН of a position: the first one in full, «+N» for the rest; every ГРН in the tooltip. */
function grnCell(key: ColumnKey, lots: WarehouseLot[], pinned: boolean) {
  const grns = [...new Set(lots.map((lot) => lot.grn).filter(Boolean))];
  if (!grns.length) return <td key={key} className={classes("cut stock-dim", pinned && "stock-pin")}>—</td>;
  return <td key={key} className={classes("cut stock-grn", pinned && "stock-pin")} title={grns.join("\n")}>
    {grns[0]}{grns.length > 1 && <span className="stock-more"> +{grns.length - 1}</span>}
  </td>;
}

/** The rows of one group of «Остатки по позициям»; a row is one lot and opens its window. */
function ArticleGroup({ group, columns, pinned, openId, open, purposeText }: {
  group: WarehouseGroup;
  columns: ColumnKey[];
  pinned: ColumnKey;
  /** The lot whose window is open: its row stays marked. */
  openId: string;
  open: (lot: WarehouseLot) => void;
  purposeText: (value: string) => string;
}) {
  const lotItems = useContext(LotItems);
  return <>
    {group.label && <tr className="stock-group-row"><td colSpan={columns.length}><span className="stock-group-label">{group.label} · {countLabel(group.totals?.articles ?? group.articles.length, ["артикул", "артикула", "артикулов"])}</span>{group.totals && <span className="stock-group-sum"> · {countLabel(group.totals.lots, ["партия", "партии", "партий"])}{group.totals.units.length === 1 ? groupStockText(group.totals, group.totals.units[0]) : ""}</span>}</td></tr>}
    {group.articles.map((item) => {
      const lot = item.lots[0];
      const openRow = () => { if (lot) open(lot); };
      return <tr key={item.key} className={item.lots.some((each) => each.id === openId) ? "stock-article-row open" : "stock-article-row"} title="Открыть партию" onClick={openRow}>
        {columns.map((key) => articleCell(key, item, openRow, key === pinned, lotItems.items, purposeText))}
      </tr>;
    })}
  </>;
}

const WAREHOUSES = ["ЦАР", "ЖУК"];
const LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ";
const RACK_CODE = /^(\d{1,2})([A-Z])(\d{1,4})([A-Z])?$/;
const LATIN_TWINS: Record<string, string> = { А: "A", В: "B", С: "C", Е: "E", Н: "H", К: "K", М: "M", О: "O", Р: "P", Т: "T", Х: "X" };

/** «18С3» is typed with a Russian С: the same twins as placeShelfNorm_ / wh05Move norm in SUPPLYMAP. */
function rackCode(value: string) {
  const code = value.replace(/\s+/g, "").toUpperCase().replace(/[АВСЕНКМОРТХ]/g, (letter) => LATIN_TWINS[letter]);
  const match = RACK_CODE.exec(code);
  return match ? { rack: Number(match[1]), shelf: match[2], num: Number(match[3]), slot: match[4] ?? "", code } : null;
}

/** SUPPLYMAP wh05Move (PortalApp.html): one window, two modes. «Одну партию» — the whole lot to a new place and/or
    the other warehouse; «Всё место целиком» — everything on a place, within the warehouse (18C3 takes its cells along,
    18C3B only that cell). The target is picked from the rack layout; № defaults to the first free one on the shelf. */
function MoveStockDialog({ preset, lots, busy, mutate, onClose }: {
  preset: WarehouseLot | null;
  lots: WarehouseLot[];
  busy: boolean;
  mutate: (key: string, operation: () => Promise<unknown>) => Promise<void>;
  onClose: () => void;
}) {
  const presetPlace = preset ? rackCode(preset.storage_location) : null;
  const [mode, setMode] = useState<"lot" | "location">(preset ? "lot" : "location");
  const [warehouse, setWarehouse] = useState(preset?.warehouse ?? "ЦАР");
  const [grn, setGrn] = useState(preset?.grn ?? "");
  const [lotId, setLotId] = useState(preset?.id ?? "");
  const [source, setSource] = useState(presetPlace ? `${presetPlace.rack}${presetPlace.shelf}${presetPlace.num}` : "");
  const [layout, setLayout] = useState<WarehouseRackLayout | null>(null);
  const [rack, setRack] = useState("");
  const [shelf, setShelf] = useState("");
  const [num, setNum] = useState("");
  const [slot, setSlot] = useState("");
  const [targetWarehouse, setTargetWarehouse] = useState("");
  const [occupied, setOccupied] = useState<string[]>([]);
  const [nextNumber, setNextNumber] = useState<number | null>(null);
  const [error, setError] = useState("");
  // A transfer to the other warehouse lands on a place of THAT warehouse; «Без места» is the explicit way to leave it empty.
  const [noPlace, setNoPlace] = useState(false);

  useEffect(() => {
    warehouseApi.rackLayout().then((result) => setLayout(result.layout), () => setError("Не удалось загрузить раскладку стеллажей"));
  }, []);
  useEffect(() => {
    const close = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    window.addEventListener("keydown", close);
    return () => window.removeEventListener("keydown", close);
  }, [onClose]);

  // «Одну партию»: the lot opened from its card, or the one the typed ГРН finds in the loaded list. Several packages
  // under one ГРН — the storekeeper picks the package; otherwise the package never shows.
  const matches = mode === "lot" && !(preset && lotId === preset.id && grn === preset.grn)
    ? lots.filter((item) => item.warehouse === warehouse && item.grn.toUpperCase() === grn.replace(/\s+/g, "").toUpperCase())
    : [];
  const selected = mode !== "lot" ? null
    : preset && lotId === preset.id && grn === preset.grn ? preset
    : matches.find((item) => item.id === lotId) ?? (matches.length === 1 ? matches[0] : null);
  const destination = mode === "lot" ? targetWarehouse || selected?.warehouse || warehouse : warehouse;
  const transfer = mode === "lot" && Boolean(targetWarehouse) && targetWarehouse !== (selected?.warehouse ?? warehouse);

  const from = mode === "location" ? rackCode(source) : null;
  const onPlace = from ? lots.filter((item) => {
    const place = rackCode(item.storage_location);
    return item.warehouse === warehouse && Number(item.balance) > 0 && place !== null && place.rack === from.rack
      && place.shelf === from.shelf && place.num === from.num && (!from.slot || place.slot === from.slot);
  }) : [];

  const shelvesIn = rack && layout ? layout.perRack[rack] ?? layout.shelves : 0;
  const target = rack && shelf && Number(num) >= 1 ? `${rack}${shelf}${Number(num)}${slot}` : "";
  const targetBusy = Boolean(target) && occupied.includes(target);
  const showNoPlace = mode === "lot" && transfer && !target;

  // SK-15 placeNextNum_: the first № where nothing lies, on the shelf of the warehouse the lot ends up in.
  useEffect(() => {
    setOccupied([]);
    setNextNumber(null);
    if (!rack || !shelf) { setNum(""); return; }
    let cancelled = false;
    warehouseApi.shelfPlaces(destination, `${rack}${shelf}`).then((result) => {
      if (cancelled) return;
      setOccupied(result.occupied);
      setNextNumber(result.next_number);
      setNum(result.next_number === null ? "" : String(result.next_number));
    }, () => undefined);
    return () => { cancelled = true; };
  }, [destination, rack, shelf]);

  function switchMode(next: "lot" | "location") {
    setMode(next);
    setError("");
    if (next === "location") setTargetWarehouse("");
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError("");
    if (rack && !target) return setError("Выберите полку и № на полке.");
    try {
      if (mode === "lot") {
        let lot = selected;
        const typed = grn.replace(/\s+/g, "");
        if (!typed) return setError("Укажите ГРН партии.");
        if (!target && !transfer) return setError("Укажите новое место или склад.");
        if (transfer && !target && !noPlace) return setError(`Укажите место на складе ${targetWarehouse} или отметьте «Без места».`);
        if (!lot && matches.length > 1) return setError("Под этим ГРН несколько пакетов — выберите пакет.");
        if (!lot) {
          const found = (await warehouseApi.list({ query: typed, includeZero: false, warehouse })).lots
            .filter((item) => item.grn.toUpperCase() === typed.toUpperCase());
          if (found.length > 1) return setError("Под этим ГРН несколько пакетов — найдите партию в списке и нажмите «Переместить» на её карточке.");
          lot = found[0] ?? null;
        }
        if (!lot) return setError(`Партии ${typed} на складе ${warehouse} нет.`);
        const chosen = lot;
        await mutate(chosen.id, () => warehouseApi.move(chosen.id, chosen.version, target, transfer ? targetWarehouse : ""));
      } else {
        if (!from) return setError("Укажите, откуда: например 18C3.");
        if (!target) return setError("Укажите, куда: стеллаж, полку и № на полке.");
        if (slot && !from.slot) return setError("Место целиком переносится без ячейки — ячейки едут со своими буквами.");
        await mutate("move-location", () => warehouseApi.moveLocation(warehouse, from.code, target));
      }
      onClose();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Перемещение не выполнено");
    }
  }

  const fromPreset = mode === "lot" && preset !== null && selected === preset;
  return <div className="dialog-overlay" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <form className="panel move-dialog" role="dialog" aria-label="Переместить" onSubmit={(event) => void submit(event)}>
      <h2>Переместить</h2>
      {mode === "location" && <p className="page-sub">18C3 уезжает вместе с ячейками (18C3B → 20B5B), 18C3B — только эта ячейка.</p>}
      <div className="seg-tabs move-modes">
        <button type="button" className={mode === "lot" ? "on" : ""} aria-pressed={mode === "lot"} onClick={() => switchMode("lot")}>Одну партию (ГРН)</button>
        <button type="button" className={mode === "location" ? "on" : ""} aria-pressed={mode === "location"} onClick={() => switchMode("location")}>Всё место целиком</button>
      </div>
      {fromPreset && preset ? <div className="move-lot" aria-label="Партия">
        <strong>ГРН {preset.grn}{preset.package ? ` / пакет ${preset.package}` : ""}</strong>
        <span>{lotLine(preset)}</span>
      </div> : <>
        <div className="move-grid two">
          <label>Склад<select aria-label="Склад перемещения" value={warehouse} onChange={(event) => { setWarehouse(event.target.value); setTargetWarehouse(""); setLotId(""); }}>{WAREHOUSES.map((item) => <option key={item}>{item}</option>)}</select></label>
          {mode === "lot"
            ? <label>ГРН партии<input aria-label="ГРН партии" placeholder="OLD.26.0000001" value={grn} onChange={(event) => { setGrn(event.target.value); setLotId(""); }} /></label>
            : <label>Откуда (место)<input aria-label="Исходное место" placeholder="18C3" value={source} onChange={(event) => setSource(event.target.value)} /></label>}
        </div>
        {mode === "lot" && matches.length > 1 && <label>Пакет<select aria-label="Пакет" value={selected?.id ?? ""} onChange={(event) => setLotId(event.target.value)}>
          <option value="">—</option>
          {matches.map((item) => <option key={item.id} value={item.id}>{item.package || "без пакета"} · {formatQty(item.balance, item.unit)}{item.storage_location ? ` · ${item.storage_location}` : ""}</option>)}
        </select></label>}
        <p className="page-sub move-preview" role="status">{mode === "lot"
          ? selected ? lotLine(selected) : grn.trim() && !matches.length ? "В загруженном списке такой партии нет — проверим на сервере." : ""
          : !source.trim() ? "" : !from ? "Место пишется так: 18C3 или 18C3B."
          : onPlace.length ? `Уедет партий: ${onPlace.length} — ${onPlace.map((item) => `${item.storage_location} · ${item.name || item.article} · ${formatQty(item.balance, item.unit)}`).join("; ")}`
          : "В загруженном списке на этом месте ничего нет — проверим на сервере."}</p>
      </>}
      <h3>Куда</h3>
      <div className="move-grid">
        <label>Стеллаж<select aria-label="Стеллаж" value={rack} disabled={!layout} onChange={(event) => { setRack(event.target.value); setShelf(""); }}>
          <option value="">—</option>
          {Array.from({ length: layout?.racks ?? 0 }, (_, index) => String(index + 1)).map((value) => <option key={value}>{value}</option>)}
        </select></label>
        <label>Полка<select aria-label="Полка" value={shelf} disabled={!rack} onChange={(event) => setShelf(event.target.value)}>
          <option value="">—</option>
          {LETTERS.slice(0, shelvesIn).split("").map((value) => <option key={value}>{value}</option>)}
        </select></label>
        <label>№ на полке<input aria-label="№ на полке" type="number" min="1" max="999" step="1" disabled={!shelf} className={targetBusy ? "place-busy" : undefined} title={targetBusy ? BUSY_TITLE : undefined} value={num} onChange={(event) => setNum(event.target.value)} /></label>
        <label>Ячейка<select aria-label="Ячейка" value={slot} disabled={!shelf} className={targetBusy ? "place-busy" : undefined} onChange={(event) => setSlot(event.target.value)}>
          <option value="">—</option>
          {LETTERS.split("").map((value) => <option key={value}>{value}</option>)}
        </select></label>
      </div>
      {target && <p className={targetBusy ? "warning-inline" : "page-sub"} role="status">Новое место: <b>{target}</b>{targetBusy ? ` — ${BUSY_TITLE}` : Number(num) === nextNumber ? ` — первый свободный № на полке ${rack}${shelf}` : ""}</p>}
      {mode === "lot" && <label>Другой склад<select aria-label="Другой склад" value={targetWarehouse} onChange={(event) => setTargetWarehouse(event.target.value)}>
        <option value="">остаётся тот же</option>
        {WAREHOUSES.filter((item) => item !== (selected?.warehouse ?? warehouse)).map((item) => <option key={item} value={item}>{item}</option>)}
      </select></label>}
      {showNoPlace && <label className="check-inline"><input type="checkbox" checked={noPlace} onChange={(event) => setNoPlace(event.target.checked)} />Без места</label>}
      {transfer && <p className="page-sub">Партия уедет на {targetWarehouse} целиком: с остатком и историей списаний{target ? "" : noPlace ? ", без места — назначьте его на новом складе позже" : ""}.</p>}
      {error && <div className="error-banner" role="alert">{error}</div>}
      <div className="move-actions">
        <button type="button" className="secondary" onClick={onClose}>Отмена</button>
        <button className="primary" disabled={busy}>{busy ? "Перемещаем…" : "Переместить"}</button>
      </div>
    </form>
  </div>;
}
