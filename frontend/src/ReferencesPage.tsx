import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { DataTable, SearchSeedContext, TableFrameContext, type DataColumn, type DataPreset, type FrameMenuItem } from "./DataTable";
import { hasAccess, urlParam } from "./navigation";
import { EquipmentCards } from "./EquipmentCards";
import { EquipmentForm } from "./EquipmentForm";
import { ReferenceInstrumentRegistry } from "./ReferenceInstrumentRegistry";
import { INV_KEY, applicatorTokens, groupModels } from "./equipmentModel";
import { TechcardsPage } from "./TechcardsPage";
import { ConnectorGallery } from "./ConnectorGallery";
import { CableTable, kindSelect } from "./CableTables";
import { ColumnViewsProvider } from "./ColumnViews";
import { AddColumnButton, cellFailure, fieldCellEdit, filledIn, useColumnRemoval } from "./CustomColumn";
import { GaugeTable, HookupWireTable } from "./CableStructure";
import { CoveringsTable } from "./Coverings";
import { PageWindow } from "./PageWindow";
import { TerminalCard, type TerminalRow } from "./TerminalCard";
import { firstNumber } from "./refSort";
import { changedValues, useLeaveAsk, useUnsavedGuard } from "./EditSection";
import "./referenceChecks.css";
import "./referenceTerminals.css";
import { NO_SERIES, listedGroups, seriesCaption, seriesNote, sortBySeries } from "./terminalSeries";
import { TER_RARE, adoptArticleFirst, terminalColumns } from "./terminalColumns";
import { COAX_CARD_ONLY, CoaxConnectors } from "./CoaxConnectors";
import { StockLinksJournal } from "./StockLinksJournal";
import { useReferenceRoundtrip } from "./ReferenceRoundtrip";
import { RecordWindow, type RecordEdit } from "./RecordWindow";
import { ArchiveChip, ArchivedRecords, LoadFailed, RecordArchiveWindow, type ArchiveTarget } from "./RecordArchive";
import { clearedInCopy, groupRecordFields } from "./recordFields";
import { countLabel } from "./format";
import { ReferenceTabsHeader } from "./ReferenceFrame";
import { EQUIPMENT_TYPES, isEquipmentTab, isIdentityField, REFERENCE_TAB_GROUPS, referenceRights, referenceTabKey, type CableTab, type DbTab, type MapTab, type TabDef } from "./referenceTabs";
import {
  isMaterialTab, materialCounts, materialRows, type MaterialTab,
} from "./materialSections";
import { operationCardCount } from "./TechcardsPage";
import { fieldTitle, headerKey, headerLabel, terFieldHint, valueLabel } from "./referenceLabels";
import {
  ApiError,
  cableTab,
  failureText,
  openReadVisit,
  referencesApi,
  techcardsApi,
  type BasesResult,
  type CableKind,
  type CablesResult,
  type CoveringTab,
  type Principal,
  type ReferenceMaps,
  type ReferencePair,
  type TechOperationRecord,
  type TechOperationResult,
  type TechOperationTab,
} from "./api";
import { withAnswer } from "./recordAnswer";
import { MAP_TABS, halfFilled, halfFilledWords, mapChanges, mapKey, mergeMaps, repeatedMapKeys, savedMapsOf, type MapClash } from "./referenceMaps";
import { CABLES, startReferencePreload, techPath, type ReferencePreload } from "./referencePreload";
import { editNeeds, rowsRead } from "./editedRows";
import { dropJunkColumns } from "./junkColumns";
import { LUG_SORT_HINT, lugFamily, lugRows, mergeLugColumns } from "./lugList";

/* «База данных» (owner, 29.09.2026): one section with sheet-like tabs instead of «Справочник» + «Шаблоны техкарт».
   Every tab is the shared DataTable — search, column filters, sort, column chooser, Excel — so the shop's
   references read like one database. Project techcards (ЭТК) stay with the projects. */

export type { DbTab } from "./referenceTabs";
export { mapKey, repeatedMapKeys } from "./referenceMaps";

const EMPTY_MAPS: ReferenceMaps = { suppliers: [], countries: [], gost_awg: [] };
const GROUPS = REFERENCE_TAB_GROUPS;
const CABLE_TABS: Record<CableTab, CableKind> = { cab_coax: "coax", cab_wire: "wire", cab_multi: "multi", cab_lan: "lan" };
// Keys of the tabs these replaced (saved tab, `initialTab`): «Провода и кабели» → монтажные, «Коаксиальные кабели:
// D1 · D2 · D3» → коаксиальные кабели; «Материалы» (15.10.2026) → «Оболочки», куда ушла бóльшая часть строк.
// «Прочие кабели» закрыты 20.10.2026: сохранённая вкладка ведёт в многожильные.
const TAB_ALIASES: Partial<Record<string, DbTab>> = { cab_other: "cab_multi", prov: "cab_wire", kab_coax: "cab_coax", kab_awg: "cab_wire", mat: "cov", mat_fix: "mat_use", mat_seal: "mat_use", mat_sleeve: "mat_use" };
// СПР.КАБ — только просмотр (как в портале SUPPLYMAP): таблица как на листе, без правки и «+ Запись».
const VIEW_ONLY_TABS: DbTab[] = ["kab_coax"];
const TAB_STORAGE = "erp-db-tab";
/** After a saved cell the list is read again once the burst of saves is over. */
const REFRESH_MS = 400;
/** The list a technology tab is known fresh by: the equipment tabs draw from the family. */
const freshPath = (tab: TechOperationTab) => (isEquipmentTab(tab) ? techPath("ob", true) : techPath(tab));
/** Saved rows are read by their articles while they are few; more of them — the list once. */
const ROWS_READ_APART = 3;
const ROWS_READ_LIMIT = 200;
const NOT_REREAD = "Список не перечитан, на экране прежний";
// Record fields are SUPPLYMAP DB_SCHEMA keys (TcOpsDb.gs, backend technology._TECH_SCHEMA); the sheet's own header
// is what people know, so the column shows that. Unknown keys (БД.ПРОВ, БД.МАТ, СПР.КАБ) are headers already.


// Заголовки листа, которых нет в карте: без переносов строк, русские слова вместо английских (referenceLabels.ts).
// Длинные списки серий («I-DS1071-01-SCB01, I-DS1071-01-SCB02») и наименования — узкой колонкой с «…», целиком в подсказке.
const TER_NARROW = new Set(["наименование", "серия"]);
// «Наконечники»: материал («Медь / гальваническое лужение») — узкой колонкой с «…»; семейство — заголовок блока.
const LUG_NARROW = new Set(["материал контакта", "termaterial"]);
const LUG_FAMILY_KEYS = new Set(["product name", "tercomponent"]);

const EMPTY_CELL = <span className="cell-empty">—</span>;
const LINK_COLUMN = /^(ссылка|datasheet|даташит)/;
/** Ссылка в ячейке — «открыть» (как у кабелей); не ссылка — текст как есть, пусто — «—». */
function LinkCell({ href, title, name }: { href: string; title: string; name: string }) {
  const link = href.trim();
  if (!link) return EMPTY_CELL;
  return /^https?:\/\//i.test(link)
    ? <a href={link} target="_blank" rel="noreferrer" title={link} aria-label={`Открыть ${/даташит|datasheet/i.test(title) ? "даташит" : "ссылку"} ${name}`} onClick={(event) => event.stopPropagation()}>открыть</a>
    : <span className="db-clip" title={link}>{link}</span>;
}
// БД.КОАКС (owner 29.09.2026): Ø belong to the cable (СПР.КАБ · коаксиал), the connector row keeps only lengths;
// D1–D3 come from СПР.КАБ by «Провод», as the sheet's D1 formula does. Same key as the generator's coaxCableDiaLookup_.
const CABLE_DIAMETERS = ["D1", "D2", "D3"];
const cableKey = (value: string) => String(value || "").toLowerCase().replace(/[\s-]/g, "");
type CableDia = Record<string, Record<string, string>>;
// Таблицы записей с правкой прямо в ячейках (владелец 14.10: «как у коаксиальных кабелей, по всей базе»). Ячейка не
// правится, когда это ключ записи (по нему строка называется и ищется), выбор из списка или то, что пишет сама ERP:
// такие поля — в окне записи / карточке контакта.
const TER_NOT_IN_CELL = new Set(["тип разъема", "производитель", "series", "серия", "артикул контакта (reel)", "тип контакта",
    "termanufacturer", "terseries", "terarticle", "tertype", "tergender"]);
const NOT_IN_CELL: Partial<Record<TechOperationTab, Set<string>>> = {
  ter: TER_NOT_IN_CELL,
  lug: TER_NOT_IN_CELL,
  mat: new Set(["наименование", "группа", "закупок", "цена посл., ₽ без ндс"]),
};
// Таблицы, куда владелец добавляет свои столбцы («+ Столбец»; бэкенд CUSTOM_COLUMN_TABS): «Коаксиальные разъёмы» — своим экраном.
const OWN_COLUMN_TABS: TechOperationTab[] = ["ter", "lug", "mat"];
const BOOLEAN = /^(true|false)$/i;
const natural = (a: string, b: string) => a.localeCompare(b, "ru", { numeric: true, sensitivity: "base" });
const NO_GROUP = "Без группы";
// Поиск таблиц записей — и по тому, что не колонка: полное имя записи, все поля, карточка контакта (артикул BAG).
const recordSearchText = (record: TechOperationRecord) => [record.display_text, ...Object.values(record.fields),
  ...Object.values((record as TerminalRow).card ?? {})];

function isMapTab(tab: DbTab): tab is MapTab {
  return tab in MAP_TABS;
}

function isCableTab(tab: DbTab): tab is CableTab {
  return tab in CABLE_TABS;
}

function savedTab(): string {
  try { return window.localStorage.getItem(TAB_STORAGE) ?? ""; } catch { return ""; }
}

/** Базы, где ошибочная запись уходит «В архив» (L15b): не удаляется, пропадает из списков и выбора; кабели — тоже. */
const ARCHIVE_TABS = new Set<string>(["ter", "lug", "coax", "mat"]);

export function ReferencesPage(props: { principal: Principal; initialTab?: DbTab }) {
  // One download of each list per visit (api.ts `visitRead`): the tab counts, the tab and the screens inside it share
  // the reads; a write forgets them. A layout effect: it runs before the tabs' own effects ask for their lists.
  useLayoutEffect(() => openReadVisit(), []);
  return <ColumnViewsProvider enabled={hasAccess(props.principal.permissions, "erpref")}><ReferencesPageBody {...props} /></ColumnViewsProvider>;
}

function ReferencesPageBody({ principal, initialTab }: { principal: Principal; initialTab?: DbTab }) {
  // Tabs by their own keys (ID-3): templates — erptctpl, the rest — erpref, as the two sections were.
  const canTemplates = hasAccess(principal.permissions, "erptctpl");
  const canRefs = hasAccess(principal.permissions, "erpref");
  // ОТК (`quality`) видит здесь одну вкладку — «Средства измерений» (ОТК-1): реестр СИ ушёл из раздела «ОТК».
  const canMeasuring = canRefs || hasAccess(principal.permissions, "quality");
  const groups = useMemo(() => GROUPS
    .map((group) => ({ ...group, tabs: group.tabs.filter((tab) => referenceTabKey(tab.id) === "erptctpl" ? canTemplates : canRefs || (tab.id === "ob_measuring" && canMeasuring)) }))
    .filter((group) => group.tabs.length > 0), [canTemplates, canRefs, canMeasuring]);
  const allowed = groups.flatMap((group) => group.tabs.map((tab) => tab.id));
  const [tab, setTab] = useState<DbTab>(() => {
    const raw = initialTab ?? (urlParam("section") === "references" ? urlParam("tab") : "");
    const wanted0 = raw || savedTab();
    const wanted = TAB_ALIASES[wanted0] ?? wanted0;
    return (allowed.find((id) => id === wanted) ?? allowed[0] ?? "ter") as DbTab;
  });
  // `&q=` from the global search fills the search of the tab it opened; another tab starts clean.
  const [seed, setSeed] = useState(() => urlParam("q"));
  const openedTab = useRef(tab);
  useEffect(() => {
    if (openedTab.current === tab) return;
    setSeed("");
    const url = new URL(window.location.href);
    if (url.searchParams.has("q")) { url.searchParams.delete("q"); window.history.replaceState(window.history.state, "", url); }
  }, [tab]);
  const [maps, setMaps] = useState<ReferenceMaps>(EMPTY_MAPS);
  const [savedMaps, setSavedMaps] = useState("");
  const [mapsFailed, setMapsFailed] = useState(false);
  // «Соответствия»: the save was refused because somebody changed the rows since they were loaded (MISS-1) — what changed;
  // the rows both changed, named after the fresh ones were taken; the save was pressed with a half-filled row (REF-W16).
  const [mapsRefused, setMapsRefused] = useState<{ text: string; changed: MapChanged[] } | null>(null);
  const [mapClashes, setMapClashes] = useState<MapClash[]>([]);
  const [halfAsked, setHalfAsked] = useState(false);
  const [tech, setTech] = useState<TechOperationResult>({ metadata: null, records: [] });
  const [cableDia, setCableDia] = useState<CableDia>({});
  const [equipmentFamily, setEquipmentFamily] = useState<TechOperationRecord[]>([]);
  const [equipmentReady, setEquipmentReady] = useState(false);
  const [instrumentCount, setInstrumentCount] = useState<{ count: number; quantity: number } | null>(null);
  const [instrumentRevision, setInstrumentRevision] = useState(0);
  const techRequest = useRef(0);
  const preload = useRef<ReferencePreload | null>(null);
  const refreshTimer = useRef<number | undefined>(undefined);
  const cablesRequest = useRef(0);
  const cablesShown = useRef(false);
  const cellRefused = useRef(false);
  // the rows saved since the list was read whose answer does not say all the list shows: article → read by it; "" — the whole list
  const toRead = useRef(new Set<string>());
  // The list on the screen is FRESH while it knows of every write of its table: `listStamp` — the writes it knows of
  // (`ReferencePreload.stamp`). Only a fresh list takes a row from an answer and is kept for the next visit; in every other
  // case — a list still on its way, a refused write, an answer of another visit — the whole list is read again.
  const listStamp = useRef(0);
  const cablesStamp = useRef(0);
  const readingCables = useRef(-1);
  const reading = useRef(-1); // the stamp of the whole list on its way; -1 — none
  const visit = useRef(0); // a tab opened — another visit
  const techNow = useRef<TechOperationResult>({ metadata: null, records: [] }); // the list on the screen, for the answers that come between renders
  const shownTech = useRef(""); // the table whose list is on the screen
  const [obOps, setObOps] = useState<TechOperationRecord[]>([]);
  // БД.ТЕР «Аппликатор»: code → the БД.ОБ record that owns it (a link to its card); the card to open after the jump.
  const [toolOwners, setToolOwners] = useState<Record<string, string>>({});
  const [focusTool, setFocusTool] = useState("");
  // «Терминалы»: the contact card open beside the list; the pick lives in `?terminal=` (a reload reopens it).
  const [terminalId, setTerminalId] = useState(() => {
    try { return new URLSearchParams(window.location.search).get("terminal") ?? ""; } catch { return ""; }
  });
  const [bases, setBases] = useState<BasesResult>({ bases: [] });
  const [cables, setCables] = useState<CablesResult | null>(null);
  // Вкладка, чьи записи уже пришли: таблица строится по готовым колонкам (иначе «скрыты по умолчанию» не сработает).
  const [techReady, setTechReady] = useState("");
  // REF-08: the base whose list did not come — its tab shows no number and an error block with «Повторить», not «Записей нет».
  const [techFailed, setTechFailed] = useState<{ tab: string; reason: string } | null>(null);
  const [opCount, setOpCount] = useState<number | null>(null);
  const [connectorCount, setConnectorCount] = useState<number | null>(null);
  const [coveringCounts, setCoveringCounts] = useState<Partial<Record<CoveringTab, number>>>({});
  const [coveringRevision, setCoveringRevision] = useState(0);
  const [matCounts, setMatCounts] = useState<Record<MaterialTab, number> | null>(null);
  const [busy, setBusy] = useState(false);
  // The whole base is asked for when the screen opens (referencePreload.ts), so a tab switch finds its lists already read.
  const [preloading, setPreloading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [stockLog, setStockLog] = useState(false);
  // `moveTo` — база строки в окне правки («Перенести в …»: «Терминалы» ↔ «Наконечники»): смена переносит строку.
  // «В архив» / «Вернуть из архива» (окно), «Архив · N» включён (вместо таблицы — архивные записи), перечитать архив.
  const [archiving, setArchiving] = useState<ArchiveTarget | null>(null);
  const [showArchive, setShowArchive] = useState(false);
  const [archiveRevision, setArchiveRevision] = useState(0);
  const [editing, setEditing] = useState<{ id: string | null; values: Record<string, string>; moveTo?: TechOperationTab; copy?: number; start?: Record<string, string> } | null>(null);
  // The equipment form: the refusal is said in its window (REF-W12), a changed form asks before it closes (REF-W04).
  const [formError, setFormError] = useState("");
  const [leaveForm, leaveFormWindow] = useLeaveAsk();
  const matTab = isMaterialTab(tab) ? tab : null;
  const techTab: TechOperationTab | null = matTab ? "mat"
    : !isMapTab(tab) && !isCableTab(tab) && !isMaterialTab(tab) && tab !== "templates" && tab !== "connectors" && tab !== "gauges" && tab !== "cov" && tab !== "heat_shrink" && tab !== "ob_measuring" ? tab : null;
  // «Терминалы» и «Наконечники» — каждая своя база (миграция 0165): ter и lug.
  const lugTab = tab === "lug";
  const contactTab = tab === "ter";
  const terLike = lugTab || contactTab;
  // Ключ загруженной базы.
  const techKey = techTab ?? "";
  const activeTechTab = useRef(techTab);
  activeTechTab.current = techTab;
  const cableKind = isCableTab(tab) ? CABLE_TABS[tab] : null;
  const cablesOpen = useRef(false);
  cablesOpen.current = Boolean(cableKind) || tab === "gauges";
  const viewOnly = VIEW_ONLY_TABS.includes(tab);
  // ID-3: the `erpref` section decides (PortalRef.gs portalSectionEditGuard_), not the role. «Справочник: добавление»
  // (`erprefadd`, наладчик, 20.11.2026) adds rows and edits their cells, but never renames, deletes, adds or removes
  // columns, loads files or moves a row to another base («Перенести в …») — and the special tables (кабели, сечения,
  // оболочки, коаксиал, оборудование) stay as for a reader (backend references/add_rights.py).
  const rights = referenceRights(principal.permissions);
  const canEdit = rights.edit && !viewOnly;
  const canRemove = rights.full && !viewOnly;
  const addOnly = canEdit && !canRemove;
  const cellEditable = (field: string) => canEdit && !(addOnly && isIdentityField(field));
  // Maps (Portal.gs portalSaveReferences): supplier/country — the buyer's (portalCanWork_).
  const canEditSuppliers = Boolean(maps.can_edit?.suppliers);
  const canSaveMaps = canEditSuppliers;
  const mapsNow = useRef(maps); // what is typed while the fresh rows are on their way is kept too
  mapsNow.current = maps;
  const mapsPayload = JSON.stringify({ suppliers: maps.suppliers, countries: maps.countries, gost_awg: maps.gost_awg });
  const mapsDirty = savedMaps !== "" && mapsPayload !== savedMaps;
  const mapHalves = halfAsked ? halfFilledWords(maps) : [];
  // REF-02: unsaved map rows ask «Уйти без сохранения?» on leaving the section and on closing the browser tab.
  useUnsavedGuard(mapsDirty, "Соответствия", "references-maps");

  function applyMaps(next: ReferenceMaps) {
    setMaps(next);
    setSavedMaps(JSON.stringify({ suppliers: next.suppliers, countries: next.countries, gost_awg: next.gost_awg }));
    setMapsRefused(null);
    setMapClashes([]);
    setHalfAsked(false);
  }

  function showTech(next: TechOperationTab, records: TechOperationResult) {
    if (next === "ter") adoptArticleFirst("db:ter", records.columns ?? [], records.records, records.custom_columns, canRemove ? records.custom_columns : []);
    techNow.current = records;
    setTech(records);
    shownTech.current = next;
  }

  /** The tab's lists the screen's open already read (`visitPeek`): set at once, so a switch paints rows, not «Загрузка…». */
  function showPeeked(next: TechOperationTab) {
    const records = referencesApi.peekTechOperations(next, "", 5000);
    if (!records) return;
    const family = isEquipmentTab(next) ? referencesApi.peekTechOperations("ob", "", 5000, true) : null;
    const coax = next === "coax" ? referencesApi.peekTechOperations("kab_coax", "", 5000) : null;
    if ((isEquipmentTab(next) && !family) || (next === "coax" && !coax)) return;
    showTech(next, records);
    listStamp.current = preload.current?.stamp(freshPath(next)) ?? 0; // a list kept is a fresh one
    if (family) { setEquipmentFamily(family.records); setEquipmentReady(true); }
    if (coax) setCableDia(Object.fromEntries(coax.records.map((record) => [cableKey(Object.values(record.fields)[0] ?? ""), record.fields])));
    setTechReady(next);
  }

  /** `quiet` — the list read again after a save the screen already shows: nothing blinks. */
  async function loadTech(next: TechOperationTab, quiet = false) {
    if (activeTechTab.current !== next) return;
    if (!quiet) { showPeeked(next); setError(""); }
    const request = ++techRequest.current;
    const stamp = preload.current?.stamp(freshPath(next)) ?? 0;
    const missed = () => stamp !== (preload.current?.stamp(freshPath(next)) ?? 0);
    reading.current = stamp;
    try {
      // БД.КОАКС: the cables' D1–D3 are asked at once with the rows, not after them.
      const coaxCables = next === "coax"
        ? referencesApi.techOperations("kab_coax", "", 5000).catch(() => ({ records: [] as TechOperationRecord[] })) : null;
      const records = await referencesApi.techOperations(next, "", 5000);
      if (request !== techRequest.current || activeTechTab.current !== next) return;
      // a write has finished since the list was asked for: over the list on the screen it could take a saved row back
      if (missed() && shownTech.current === next) { await loadTech(next, true); return; }
      showTech(next, records);
      listStamp.current = stamp;
      if (missed()) checkSoon(); // the first rows of the tab are better than none; the list is read again
      else { toRead.current.clear(); preload.current?.keep(techPath(next), records, preload.current.stamp(techPath(next))); }
      setTechFailed(null);
      if (quiet) setError((said) => (said.startsWith(NOT_REREAD) ? "" : said)); // it came after all
      if (!quiet && (next === "ter" || next === "lug")) {
        void referencesApi.crimpCodes().then((result) => setToolOwners(result.owners)).catch(() => setToolOwners({}));
      }
      if (isEquipmentTab(next)) {
        const family = await referencesApi.techOperations("ob", "", 5000, true);
        if (request !== techRequest.current || activeTechTab.current !== next) return;
        setEquipmentFamily(family.records);
        setEquipmentReady(true);
        preload.current?.keep(techPath("ob", true), family, stamp);
        const focus = focusTool || urlParam("equipment");
        const target = family.records.find((record) => record.id === focus);
        if (target && isEquipmentTab(target.tab) && target.tab !== next) setTab(target.tab);
        void referencesApi.techOperations("op", "", 5000, false, true).then((ops) => setObOps(ops.records)).catch(() => setObOps([]));
      }
      if (next === "mat") void loadMaterialIndex();
      if (coaxCables) {
        const cables = await coaxCables;
        setCableDia(Object.fromEntries(cables.records.map((record) => [cableKey(Object.values(record.fields)[0] ?? ""), record.fields])));
      }
    } catch (reason) {
      if (request !== techRequest.current || activeTechTab.current !== next) return;
      // the list of this tab is on the screen already (read again after a save or a refusal): it stays, an open window keeps its fields
      if (shownTech.current === next) { setError(`${NOT_REREAD}: ${failureText(reason, "нет ответа")}`); return; }
      techNow.current = { metadata: null, records: [] };
      setTech(techNow.current);
      setTechFailed({ tab: next, reason: failureText(reason, "") });
    } finally {
      if (request === techRequest.current) {
        reading.current = -1;
        if (activeTechTab.current === next) setTechReady(next);
      }
    }
  }

  /** The saved record from the server's answer, on the screen before anything is read (REF-W10). The list takes it for good
   *  only while it is fresh: the one write it does not know of yet is this very one. `at` — the visit the save began in. */
  function takeAnswer(answer: TechOperationRecord, edited: string[], at: number) {
    if (!techTab || activeTechTab.current !== techTab || at !== visit.current) { checkSoon(); return; }
    const stamp = preload.current?.stamp(freshPath(techTab)) ?? 0;
    const fresh = shownTech.current === techTab && stamp === listStamp.current + 1;
    const row = techNow.current.records.find((record) => record.id === answer?.id);
    for (const article of fresh ? editNeeds(techTab, row, answer, edited) : [""]) toRead.current.add(article);
    if (fresh) listStamp.current = stamp;
    const put = (records: TechOperationRecord[]) => records.map((record) => (record.id === answer?.id ? withAnswer(record, answer, edited) : record));
    showRows(techTab, put);
    setEquipmentFamily(put);
    if (answer?.tab && answer.tab !== techTab) loadBases(); // the edit moved the row to another table
    checkSoon();
  }

  /** The rows of the open list changed by an answer; kept for the next visit of the tab when it is fresh and whole. */
  function showRows(next: TechOperationTab, change: (records: TechOperationRecord[]) => TechOperationRecord[]) {
    techNow.current = { ...techNow.current, records: change(techNow.current.records) };
    setTech(techNow.current);
    if (!toRead.current.size && !isEquipmentTab(next)) preload.current?.keep(techPath(next), techNow.current, listStamp.current);
  }

  /** After every write of the base, once per burst: what the open tab still has to read. */
  function checkSoon() {
    window.clearTimeout(refreshTimer.current);
    refreshTimer.current = window.setTimeout(() => {
      const next = activeTechTab.current;
      if (next) void readSaved(next);
      else {
        const stamp = preload.current?.stamp(CABLES) ?? 0;
        if (cablesOpen.current && cablesStamp.current !== stamp && readingCables.current !== stamp) void loadCables();
      }
    }, REFRESH_MS);
  }

  const checkLatest = useRef(checkSoon); // called from the preload, which outlives the render it was started in
  checkLatest.current = checkSoon;

  /** Nothing, the rows of the saved articles, or — when the list misses a write — the whole list. */
  async function readSaved(next: TechOperationTab) {
    const stamp = preload.current?.stamp(freshPath(next)) ?? 0;
    if (reading.current === stamp) return; // the whole list is on its way and will know of everything written
    const articles = [...toRead.current];
    if (stamp !== listStamp.current || articles.includes("") || articles.length > ROWS_READ_APART) { await loadTech(next, true); return; }
    if (!articles.length) return;
    const request = ++techRequest.current;
    let found: TechOperationRecord[][];
    try {
      found = (await Promise.all(articles.map((article) => referencesApi.techOperations(next, article, ROWS_READ_LIMIT)))).map((result) => result.records);
    } catch (reason) {
      if (request === techRequest.current && activeTechTab.current === next) setError(`${NOT_REREAD}: ${failureText(reason, "нет ответа")}`);
      return;
    }
    if (request !== techRequest.current || activeTechTab.current !== next) return;
    // a write meanwhile, or an answer cut at the limit (it may lack a row the server wrote together with the saved one)
    const rows = stamp !== listStamp.current || stamp !== (preload.current?.stamp(freshPath(next)) ?? 0) || found.some((records) => records.length >= ROWS_READ_LIMIT)
      ? null : rowsRead(techNow.current.records, found.flat(), articles);
    if (!rows) { await loadTech(next, true); return; }
    toRead.current.clear();
    showRows(next, () => rows);
    setError((said) => (said.startsWith(NOT_REREAD) ? "" : said));
  }

  /** A cell of the open table: the record window's own path, one field with its old value. */
  const cellEdit = (field: string, anyRow = false) => ({
    ...fieldCellEdit<TechOperationRecord>(field, (record) => record, anyRow),
    save: async (record: TechOperationRecord, value: string) => {
      const at = visit.current;
      try {
        takeAnswer(await referencesApi.editRecord(record.id, [{ field, old: record.fields[field] ?? "", value }]), [field], at);
      } catch (reason) { cellRefused.current = true; throw cellFailure(reason); }
    },
  });
  /** After the cells are written: a refused one shows the fresh value at once, else the list follows in a moment. */
  async function cellsWritten(next: TechOperationTab) {
    if (cellRefused.current) { cellRefused.current = false; await loadTech(next); } else checkSoon();
  }

  /** Remaining purpose-tab counts; material catalog counts come from their storage tables. */
  async function loadMaterialIndex() {
    try {
      const mat = await referencesApi.techOperations("mat", "", 5000);
      setMatCounts(materialCounts(mat.records));
    } catch {
      setMatCounts(null);
    }
  }

  function loadBases() {
    // Counts on the tabs are a summary; a failed call leaves the tabs without numbers.
    referencesApi.bases().then(setBases).catch(() => setBases({ bases: [] }));
  }

  async function loadCables() {
    const request = ++cablesRequest.current;
    const stamp = preload.current?.stamp(CABLES) ?? 0;
    readingCables.current = stamp;
    try {
      const list = await referencesApi.cables();
      if (request !== cablesRequest.current) return; // a newer reading is on its way
      if (stamp !== (preload.current?.stamp(CABLES) ?? 0) && cablesShown.current) { await loadCables(); return; } // a write has finished meanwhile
      setCables(list);
      cablesShown.current = true;
      cablesStamp.current = stamp;
      preload.current?.keep(CABLES, list, stamp);
    } catch (reason) {
      if (request !== cablesRequest.current) return;
      // a list already on the screen stays with its columns: an open window draws its fields by them, and what is typed
      // in a field nobody sees would still be sent
      setCables((shown) => shown ?? { columns: [], counts: { coax: 0, wire: 0, multi: 0, lan: 0 }, rows: [], gauges: [] });
      setError(`Кабели и провода не прочитаны: ${failureText(reason, "нет ответа")}`);
    } finally {
      if (request === cablesRequest.current) readingCables.current = -1;
    }
  }

  async function cablesSaved(message: string) {
    if (message) { setError(""); setNotice(message); }
    await loadCables(); // its answer carries the counts of the cable tabs and of the sizes
  }

  useEffect(() => {
    let live = true;
    // What a write leaves out of date is read again in the background, so the other tabs stay instant (referencePreload.ts).
    const base = startReferencePreload({ refs: canRefs, templates: canTemplates, measuring: canMeasuring }, tab, () => checkLatest.current());
    preload.current = base;
    void base.ready.then(async () => {
      if (!live) return;
      // Every tab chip gets its final text at once (as a visited tab shows it), so a switch reflows nothing.
      if (canRefs) {
        const [family, shrink, shell] = await Promise.all([
          referencesApi.techOperations("ob", "", 5000, true).catch(() => null),
          referencesApi.coverings("heat_shrink").catch(() => null), referencesApi.coverings("cov").catch(() => null)]);
        if (!live) return;
        if (Array.isArray(family?.records)) { setEquipmentFamily((current) => current.length ? current : family.records); setEquipmentReady(true); }
        // A list that did not come whole (a failed or partial answer) leaves its chip to the tab's own count.
        setCoveringCounts((current) => ({ ...(Array.isArray(shrink?.rows) ? { heat_shrink: shrink.rows.length } : {}), ...(Array.isArray(shell?.rows) ? { cov: shell.rows.length } : {}), ...current }));
      }
      if (canRefs || canMeasuring) {
        const result = await referencesApi.instruments().catch(() => null);
        if (live && result && typeof result.count === "number") setInstrumentCount((current) => current ?? { count: result.count, quantity: Number(result.quantity) });
      }
    }).finally(() => { if (live) setPreloading(false); });
    return () => { live = false; base.stop(); preload.current = null; window.clearTimeout(refreshTimer.current); };
  }, [canRefs, canTemplates, canMeasuring]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    let live = true;
    if (canRefs) loadBases();
    // the lists of the other tabs' numbers wait for the rows of the open one
    void preload.current?.opened.then(() => { if (live) loadChips(); });
    return () => { live = false; };
  }, [canRefs, canTemplates]); // eslint-disable-line react-hooks/exhaustive-deps

  /** What the tab row counts besides «bases», and the maps. */
  function loadChips() {
    if (canRefs) {
      referencesApi.maps().then(applyMaps).catch((reason) => { setMapsFailed(true); setError(reason instanceof Error ? reason.message : "Не удалось загрузить справочники"); });
      if (!isMaterialTab(tab)) void loadMaterialIndex();
    }
    if (canTemplates) {
      // «Операции»: one card per operation code — templates plus БД.ОП codes without one (as the tab builds them).
      Promise.all([
        techcardsApi.templates(),
        canRefs ? referencesApi.techOperations("op", "", 5000) : Promise.resolve({ records: [] as TechOperationRecord[] }),
      ]).then(([library, ops]) => setOpCount(operationCardCount(library.items, ops.records))).catch(() => setOpCount(null));
      techcardsApi.connectorFamilies().then((result) => setConnectorCount(result.series_count ?? result.items.length)).catch(() => setConnectorCount(null));
    }
  }

  useEffect(() => {
    try { window.localStorage.setItem(TAB_STORAGE, tab); } catch { /* per-viewer convenience only */ }
    // The address keeps the open tab (REFA-08): a reload or a copied link opens the same tab.
    try {
      const url = new URL(window.location.href);
      if (url.searchParams.get("section") === "references" && url.searchParams.get("tab") !== tab) {
        url.searchParams.set("tab", tab);
        window.history.replaceState(window.history.state, "", url);
      }
    } catch { /* address is not writable */ }
    closeForm();
    setNotice("");
    setShowArchive(false);
    visit.current += 1;
    toRead.current.clear();
    if (techTab) void loadTech(techTab);
    if ((cableKind || tab === "gauges" || tab === "coax") && cables === null) {
      const peeked = referencesApi.peekCables();
      if (peeked) { setCables(peeked); cablesShown.current = true; cablesStamp.current = preload.current?.stamp(CABLES) ?? 0; } else void loadCables();
    }
    preload.current?.open(tab); // after the tab's own list: what other tabs' edits left out of date
  }, [tab]); // eslint-disable-line react-hooks/exhaustive-deps

  function count(def: TabDef): number | string | null {
    // A tab shows the number of rows of its list (RD8): records of the registry, models of an equipment tab; the units
    // («130 шт.») are said under the list.
    if (def.id === "ob_measuring") return instrumentCount ? instrumentCount.count : bases.tabs?.ob_measuring ?? null;
    if (isEquipmentTab(def.id)) {
      const rows = equipmentFamily.filter((record) => record.tab === def.id);
      // REF-06: no number until the family came — the summary counts units (130), the tab counts models (91)
      return equipmentReady ? groupModels(rows).length : null;
    }
    // no number until the maps came: «0» while loading read as an empty map
    if (isMapTab(def.id)) return canRefs && savedMaps !== "" ? maps[def.id].length : null;
    if (def.id === "templates") return opCount;
    if (def.id === "connectors") return connectorCount;
    if (def.id === "cov" || def.id === "heat_shrink") return coveringCounts[def.id] ?? bases.tabs?.[def.id] ?? null;
    if (isMaterialTab(def.id)) return matCounts?.[def.id] ?? null;
    // REF-07: a cable tab counts its list's rows — «Коаксиальные кабели» also lists the cables only the D-table has, so
    // the records of the base (`tabs.cab_coax`) are fewer than «Все · N»; the base's records only while the list is unknown
    if (isCableTab(def.id)) return (cables?.counts ?? bases.cables)?.[CABLE_TABS[def.id]] ?? bases.tabs?.[cableTab(CABLE_TABS[def.id])] ?? null;
    if (def.id === "gauges") return cables?.gauges?.length ?? bases.gauges ?? null;
    // a list that did not come has no number (REF-08: «0» read as an empty base)
    if (techFailed?.tab === def.id) return null;
    // the open tab counts its rows once they came (before — the summary's number, not «0»)
    if (def.id === tab && techTab && techReady === techKey) return tech.records.length;
    return bases.tabs?.[def.id as TechOperationTab] ?? bases.bases.find((base) => base.id === def.base)?.count ?? null;
  }

  async function saveMaps() {
    if (busy) return;
    if (halfFilledWords(maps).length) { setHalfAsked(true); return; }
    setBusy(true); setError(""); setNotice("");
    try {
      applyMaps(await referencesApi.saveMaps({ suppliers: maps.suppliers, countries: maps.countries, gost_awg: maps.gost_awg,
        // what the screen loaded: the server refuses (409) when somebody changed the rows since, instead of erasing theirs
        ...(savedMaps ? { loaded: JSON.parse(savedMaps) as ReferenceMaps } : {}) }));
      setNotice("Справочники сохранены целиком");
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 409) {
        const changed = (reason.body as { changed?: MapChanged[] } | undefined)?.changed;
        setMapsRefused({ text: reason.message, changed: Array.isArray(changed) ? changed : [] });
      } else setError(failureText(reason, "Справочники не сохранены"));
    } finally {
      setBusy(false);
    }
  }

  /** The rows as they are stored now: `keep` — the edits made here laid over them, else without them. */
  async function takeFreshMaps(keep: boolean) {
    if (busy) return;
    setBusy(true); setError("");
    try {
      const fresh = await referencesApi.maps();
      const merged = keep ? mergeMaps(savedMapsOf(savedMaps), mapsNow.current, fresh) : null;
      applyMaps(fresh);
      if (merged) { setMaps({ ...merged.maps, can_edit: fresh.can_edit ?? maps.can_edit }); setMapClashes(merged.clashes); }
    } catch (reason) {
      setError(failureText(reason, "Не удалось загрузить справочники"));
    } finally {
      setBusy(false);
    }
  }

  /** Окно записи (RecordWindow): новая запись — целиком, правка — те же поля со старыми значениями, что и прежде, и
   *  перенос в другую базу. Отказ — исключение: окно ставит его под поля и, если запись уже поменяли, перечитывает её. */
  async function saveRecord(edits: RecordEdit[], values: Record<string, string>) {
    if (!editing || !techTab) return;
    const at = visit.current;
    let moved: TechOperationTab | null = null;
    let answer: TechOperationRecord | null = null;
    if (editing.id === null) {
      await referencesApi.createRecord(techTab, values);
    } else {
      if (edits.length) answer = await referencesApi.editRecord(editing.id, edits);
      if (editing.moveTo && editing.moveTo !== techTab) {
        await referencesApi.moveRecord(editing.id, editing.moveTo);
        moved = editing.moveTo;
      }
    }
    // the list has the saved values before the window closes: the row opened again at once shows them
    if (answer) takeAnswer(answer, edits.map((edit) => edit.field), at);
    setEditing(null);
    setError("");
    setNotice(moved ? `Запись перенесена в «${MOVE_LABELS[moved] ?? moved}»` : editing.id === null ? "Запись сохранена" : `Сохранено: ${countLabel(edits.length, ["правка", "правки", "правок"])}`);
    if (moved) openTerminal("");
    if (answer && !moved) return;
    loadBases();
    await loadTech(techTab, true);
  }

  /** The equipment form is left: its window closes, the refusal goes with it. */
  function closeForm() { setEditing(null); setFormError(""); }
  // An inventory number of a new record may be the server's proposal, not the person's word.
  const formChanged = editing?.start ? Object.keys(changedValues(editing.values, editing.start)).filter((field) => editing.id !== null || field !== INV_KEY) : [];
  useUnsavedGuard(formChanged.length > 0 && !busy, "Оборудование", FORM_SCOPE);

  async function saveRow() {
    if (!editing || busy || !techTab) return;
    setBusy(true); setError(""); setNotice(""); setFormError("");
    try {
      if (editing.id === null) {
        await referencesApi.createRecord(techTab, editing.values);
      } else {
        const original = equipmentFamily.find((record) => record.id === editing.id);
        if (!original) throw new Error("Запись не найдена — обновите каталог");
        const edits = Object.entries(editing.values)
          // Empty form defaults (including a missing name alias) are not user edits.
          .filter(([field, value]) => (original.fields[field] ?? "") !== value)
          .map(([field, value]) => ({ field, old: original.fields[field] ?? "", value }));
        if (edits.length) { const at = visit.current; takeAnswer(await referencesApi.editRecord(editing.id, edits), edits.map((edit) => edit.field), at); }
      }
      closeForm();
      setNotice("Запись сохранена");
      await loadTech(techTab);
    } catch (reason) {
      setFormError(failureText(reason, "Запись не сохранена"));
    } finally {
      setBusy(false);
    }
  }

  const fieldColumns = tech.columns?.length ? tech.columns : Object.keys(tech.records[0]?.fields ?? {});
  const ownColumns = tech.custom_columns ?? [];
  // «Удалить столбец» своих столбцов: окно подтверждения, после удаления таблица перечитывается.
  // Свои столбцы у каждой базы — «Терминалы» и «Наконечники» отдельные таблицы (владелец 28.10.2026).
  const techRemoval = useColumnRemoval(techTab ?? "mat", canRemove, (name) => filledIn(tech.records, name), async (name) => {
    if (techTab) await loadTech(techTab);
    setError(""); setNotice(`Столбец «${name}» удалён`);
  });
  // Столбцы БД.ПРОВ у каждого списка свои: «+ Столбец» и «Удалить столбец» работают с тем списком, что открыт.
  const cableRemoval = useColumnRemoval(cableKind ? cableTab(cableKind) : "prov", principal.permissions.erpref === "edit",
    (name) => filledIn((cables?.rows ?? []).filter((row) => row.kind === cableKind).map((row) => row.record), name),
    (name) => cablesSaved(`Столбец «${name}» удалён`));
  const columnButton = principal.permissions.erpref === "edit" && cableKind
    ? <AddColumnButton tab={cableTab(cableKind)} onAdded={(name) => cablesSaved(`Столбец «${name}» добавлен`)} /> : undefined;
  const coaxTab = techTab === "coax";
  // «Архив · N» (L15b): база с архивом — терминалы, наконечники, разъёмы, расходники и кабели; N — с сервера вместе со списком.
  const archiveTab: TechOperationTab | null = techTab && ARCHIVE_TABS.has(techTab) ? techTab : cableKind ? cableTab(cableKind) : null;
  const archivedCount = techTab && ARCHIVE_TABS.has(techTab) ? tech.archived_count ?? 0 : cableKind ? cables?.archived_counts?.[cableKind] ?? 0 : 0;
  const archiveChip = archiveTab ? <ArchiveChip count={archivedCount} active={showArchive} onToggle={() => setShowArchive(!showArchive)} /> : null;

  /** «В архив» / «Вернуть из архива» сделано: окна закрыты, список, архив и счётчики вкладок — заново. */
  async function archiveDone(message: string) {
    setArchiving(null);
    setEditing(null);
    setError("");
    setNotice(message);
    setArchiveRevision((value) => value + 1);
    if (cableKind) { await loadCables(); return; }
    loadBases();
    if (techTab) await loadTech(techTab, true);
  }
  // The connector's cable Ø (its row in «Коаксиальные кабели») — the connectors' default order is by it.
  const wireDiameter = useMemo(() => {
    const byKey = new Map((cables?.rows ?? []).filter((row) => row.kind === "coax")
      .map((row) => [cableKey(row.cable), firstNumber(row.record?.fields["Наружный диаметр, мм"])] as const));
    return (wire: string) => byKey.get(cableKey(wire)) ?? null;
  }, [cables]);
  const cableOf = (record: TechOperationRecord) => cableDia[cableKey(record.fields["Провод"] ?? record.fields.coaxWire ?? "")];
  // Edit form: the sheet's columns only (the server moves the schema values derived from them); on БД.КОАКС without
  // the cable's Ø — they are edited in «Коаксиальные кабели» — but with the cells removed from the table 25.10.2026
  // the row has (пол, исполнение, примечание, источник…: no column, still the row's own and editable).
  const editValues = (record: TechOperationRecord) => isEquipmentTab(record.tab)
    ? { ...Object.fromEntries(fieldColumns.map((field) => [field, ""])), ...record.fields, Тип: record.fields["Тип"] || record.fields.obType || EQUIPMENT_TYPES[record.tab] }
    : Object.fromEntries([...fieldColumns, ...(coaxTab ? COAX_CARD_ONLY : [])]
    .filter((key, index, all) => all.indexOf(key) === index && key in record.fields && !(coaxTab && CABLE_DIAMETERS.includes(key)))
    .map((key) => [key, record.fields[key]]));
  // «Материалы» по назначению: столбцы, пустые во всей вкладке (у стяжек — «Размер до», «Коэф. усадки»…), скрыты по
  // умолчанию — они остаются в «Колонках».
  const filledInTab = useMemo(() => new Set(matTab ? materialRows(tech.records, matTab)
    .flatMap((record) => Object.entries(record.fields).filter(([, value]) => String(value ?? "").trim()).map(([key]) => key)) : []),
  [tech.records, matTab]);
  const sheetColumns: DataColumn<TechOperationRecord>[] = [
    // Short cells (Ø, AWG, мм) stay narrow so a wide sheet like СПР.КАБ fits; long text wraps; numbers sort as numbers.
    ...fieldColumns.map((field, index): DataColumn<TechOperationRecord> => {
      if (coaxTab && CABLE_DIAMETERS.includes(field)) return {
        key: field, title: `${field} кабеля`, numeric: true,
        value: (record) => cableOf(record)?.[field] ?? "",
        render: (record) => cableOf(record)
          ? <span title={`Из «Коаксиальные кабели» по кабелю «${record.fields["Провод"] ?? ""}»`}>{cableOf(record)?.[field] || "—"}</span>
          : (record.fields["Провод"] ?? record.fields.coaxWire ?? "").trim()
            ? <span className="muted" title={`У кабеля «${record.fields["Провод"] ?? record.fields.coaxWire ?? ""}» нет D1–D3 — задайте их во вкладке «Коаксиальные кабели»`}>нет у кабеля</span>
            : <span className="muted" title="У разъёма не указан кабель («Провод»)">—</span>,
      };
      if (terLike && headerKey(fieldTitle(field)) === "аппликатор") return {
        key: field, title: fieldTitle(field), value: (record) => record.fields[field] ?? "",
        edit: cellEditable(field) ? cellEdit(field) : undefined,
        // A tool code with a БД.ОБ record is a link to its card («что обжимает» lives there).
        render: (record) => {
          const text = record.fields[field] ?? "";
          const owned = applicatorTokens(text).filter((token) => toolOwners[token.code]);
          if (!owned.length) return text.trim() ? text : EMPTY_CELL;
          return <span className="db-clip" title={text} onClick={(event) => event.stopPropagation()}>{text.split(/([/,;\s]+)/).map((part, index) => {
            const owner = toolOwners[part.toUpperCase()];
            return owner ? <button key={index} type="button" className="eq-link tnum" title={`Открыть инструмент ${part.toUpperCase()}`}
              onClick={() => { setFocusTool(owner); setTab("ob"); }}>{part}</button> : part;
          })}</span>;
        },
      };
      const shown = (record: TechOperationRecord) => valueLabel(field, record.fields[field] ?? "");
      const values = tech.records.map((record) => record.fields[field] ?? "").filter((value) => value && value !== "—");
      const long = values.some((value) => value.length > 40);
      const narrow = (contactTab && TER_NARROW.has(headerKey(fieldTitle(field)))) || (lugTab && LUG_NARROW.has(headerKey(field)));
      // Ссылка — «открыть», как у кабелей (длинный адрес не растягивает таблицу на 16").
      if (!ownColumns.includes(field) && LINK_COLUMN.test(headerKey(field))) return {
        key: field, title: fieldTitle(field), value: (record) => record.fields[field] ?? "",
        hidden: contactTab && TER_RARE.has(headerKey(field)) || Boolean(matTab) && index > 0 && !filledInTab.has(field),
        edit: cellEditable(field) ? cellEdit(field) : undefined,
        render: (record) => <LinkCell href={record.fields[field] ?? ""} title={fieldTitle(field)} name={record.display_text} />,
      };
      const own = ownColumns.includes(field);
      // Да/нет листа (TRUE/FALSE) — выбор, а не текст: правится в окне записи. Первая колонка — ручка строки: щелчок по ней
      // открывает запись (карточку контакта), поэтому она не правится в ячейке.
      const fixed = techTab ? NOT_IN_CELL[techTab] : undefined;
      const inCell = own || (Boolean(fixed) && index > 0 && !fixed?.has(headerKey(field))
        && !(values.length > 0 && values.every((value) => BOOLEAN.test(value.trim()))));
      return {
        key: field, title: fieldTitle(field), value: shown, hint: terLike ? terFieldHint(field) : undefined,
        // Long text (datasheet links, sources) is one line cut with «…», full text on hover: a row stays 30 px, not 66.
        render: long || narrow
          ? (record) => !(record.fields[field] ?? "").trim() ? EMPTY_CELL : <span className={narrow ? "db-clip db-clip-narrow" : "db-clip"} title={record.fields[field] ?? ""}>{shown(record)}</span> : undefined,
        edit: cellEditable(field) && inCell ? cellEdit(field, own) : undefined,
        remove: own ? techRemoval.removeOf(field) : undefined,
        // «Группа» материалов — заголовок группы строк, колонкой не повторяется (она в «Колонках»).
        // «Наконечники»: сервер присылает только заполненные у наконечников столбцы — скрытых по умолчанию нет.
        // «Наименование» наконечника (НКИ, НШВИ…) — заголовок блока, колонкой не повторяется (как «Группа» материалов).
        hidden: !own && ((contactTab && TER_RARE.has(headerKey(field))) || (lugTab && LUG_FAMILY_KEYS.has(headerKey(field))) || (techTab === "mat" && field === "Группа")
          || (Boolean(matTab) && index > 0 && !filledInTab.has(field))),
        // An article of digits (Molex 39000038) is a code, not a number: no «39 000 038», as the warehouse writes it.
        numeric: !/артикул/i.test(fieldTitle(field)) && values.length > 0 && values.every((value) => /^-?\d[\d\s]*([.,]\d+)?$/.test(value)),
      };
    }),
    { key: "__source", title: "Источник", value: (record) => record.source_sheet || "", hidden: true },
  ];
  // БД.ТЕР: обжим одной колонкой «по сечениям» и «От AWG / До AWG» одной колонкой «AWG» (владелец 12.10); исходные
  // колонки остаются в «Колонках» и в выгрузке, но скрыты.
  // «Наконечники»: «Сечение, мм²» и «AWG» от–до одной колонкой за артикулами (lugList.ts).
  const techColumns = contactTab ? terminalColumns(sheetColumns, fieldColumns)
    : lugTab ? dropJunkColumns(mergeLugColumns(sheetColumns, fieldColumns), tech.records, { storageKey: "db:lug:article-v2",
      keep: fieldColumns.filter((field) => ["производитель", "termanufacturer"].includes(headerKey(field))) }) : sheetColumns;
  // Быстрые отборы «Без …» — по полям, без которых запись не годится генератору или закупке (как «Без D1–D3» у кабелей).
  const fieldOf = (...keys: string[]) => fieldColumns.find((field) => keys.some((key) => headerKey(field).startsWith(key)));
  const emptyIn = (field: string) => (record: TechOperationRecord) => !String(record.fields[field] ?? "").trim();
  const presetFields: Array<[string, string | undefined]> = contactTab
    ? [["Без высоты обжима", fieldOf("высота обжима проводника", "tercrimpheight")], ["Без аппликатора", fieldOf("аппликатор", "terapplicator")]]
    : lugTab ? [["Без сечения", fieldOf("от мм2", "mm2from")], ["Без аппликатора", fieldOf("аппликатор", "terapplicator")]]
    : techTab === "mat" ? [["Без производителя", fieldOf("производитель")], ["Без поставщика", fieldOf("поставщик")]] : [];
  // «Расходники» take every row whose «Группа» names no tab — «Без группы» finds the empty ones to sort out.
  // Порядок по умолчанию: материалы — по группам листа (ТУТ, лента, стяжка…), внутри — по названию с числами как числа;
  // терминалы — по серии разъёмов (владелец 16.10.2026: «группировку по серии, а не по производителю»; terminalSeries.ts),
  // группы по имени (производитель, серия), «Без серии» в конце, внутри — по артикулу.
  const terGroups = useMemo(() => contactTab ? listedGroups(tech.records as TerminalRow[]) : null, [contactTab, tech.records]);
  // «Наконечники» — блоками по семейству (НКИ, НШВИ, РПИ-М…), как «Оболочки» по группам.
  const techGroup = techTab === "mat" ? (record: TechOperationRecord) => String(record.fields["Группа"] ?? "").trim() || NO_GROUP
    : terGroups ? (record: TechOperationRecord) => terGroups.get(record.id)?.name ?? NO_SERIES
    : lugTab ? lugFamily : undefined;
  const techGroupLabel = lugTab ? (name: string, rows: TechOperationRecord[]) => seriesCaption(name, rows as TerminalRow[])
    // the series and the pitch the contacts of a block share are said once, beside its name (REF-W13)
    : terGroups ? (name: string, rows: TechOperationRecord[]) => {
      const note = seriesNote(name, rows as TerminalRow[]);
      return <>{seriesCaption(name, rows as TerminalRow[])}{note && <>{" "}<small className="ter-note">{note}</small></>}</>;
    } : undefined;
  const techRows = useMemo(() => techTab !== "mat" ? (terGroups ? sortBySeries(tech.records as TerminalRow[], terGroups) : lugTab ? lugRows(tech.records) : tech.records) : (matTab ? materialRows(tech.records, matTab) : []).sort((a, b) => {
    const ga = String(a.fields["Группа"] ?? "").trim();
    const gb = String(b.fields["Группа"] ?? "").trim();
    return Number(!ga) - Number(!gb) || natural(ga, gb) || natural(String(a.fields["Наименование"] ?? a.display_text), String(b.fields["Наименование"] ?? b.display_text));
  }), [tech.records, techTab, lugTab, matTab, terGroups]);
  // The default order of the list over its table (owner 25.10.2026: «размер, затем наименование» везде).
  const sortHint = contactTab ? "серия, затем сечение провода и артикул" : lugTab ? LUG_SORT_HINT : techTab === "mat" ? "группа, затем наименование" : "";
  const techPresets: DataPreset<TechOperationRecord>[] = presetFields
    .filter((item): item is [string, string] => Boolean(item[1]))
    .map(([label, field]) => ({ label, test: emptyIn(field) }))
    .filter((preset) => techRows.some(preset.test)); // пустой отбор — шум
  useEffect(() => {
    if (techTab === "mat" && techReady === "mat") setMatCounts(materialCounts(tech.records));
  }, [tech.records]); // eslint-disable-line react-hooks/exhaustive-deps
  function openTerminal(id: string) {
    setTerminalId(id);
    try {
      const url = new URL(window.location.href);
      if (id) url.searchParams.set("terminal", id); else url.searchParams.delete("terminal");
      window.history.replaceState(window.history.state, "", url);
    } catch { /* address is not writable */ }
  }
  const terminal = contactTab && terminalId ? tech.records.find((record) => record.id === terminalId) as TerminalRow | undefined : undefined;
  function startCreate(preset: Record<string, string> = {}) {
    const blank = Object.fromEntries(fieldColumns.map((key) => [key, ""]));
    // «Расходники»: a new row takes the group of the list (without it the row is in no tab, REFA-03); the person sees it
    const group = matTab && "Группа" in blank ? mostCommon(techRows.map((record) => String(record.fields["Группа"] ?? "").trim()).filter(Boolean)) : "";
    const values = isEquipmentTab(techTab) ? { ...blank, Тип: EQUIPMENT_TYPES[techTab], ...preset } : { ...blank, ...(group ? { Группа: group } : {}), ...preset };
    setFormError("");
    setEditing({ id: null, values, ...(isEquipmentTab(techTab) ? { start: values } : {}) });
    window.scrollTo?.({ top: 0, behavior: "smooth" });
  }
  function startEdit(record: TechOperationRecord) {
    const values = editValues(record);
    setFormError("");
    setEditing({ id: record.id, values, moveTo: techTab ?? undefined, ...(isEquipmentTab(record.tab) ? { start: values } : {}) });
    window.scrollTo?.({ top: 0, behavior: "smooth" });
  }
  const current = groups.flatMap((group) => group.tabs).find((def) => def.id === tab);
  function pickTab(next: DbTab) {
    setFocusTool("");
    const url = new URL(window.location.href);
    url.searchParams.delete("equipment");
    url.searchParams.delete("series");
    window.history.replaceState(window.history.state, "", url);
    setTab(next);
    setStockLog(false);
  }
  const roundtrip = useReferenceRoundtrip({ tab, principal, onApplied: () => {
    if (techTab) void loadTech(techTab);
    if (tab === "ob_measuring") setInstrumentRevision((value) => value + 1);
    if (tab === "cov" || tab === "heat_shrink") { setCoveringRevision((value) => value + 1); setCoveringCounts({}); }
    if (cables !== null) void loadCables();
    referencesApi.maps().then(applyMaps).catch(() => undefined);
    loadBases();
  } });
  const editingRecord = editing?.id ? (isEquipmentTab(techTab) ? equipmentFamily : tech.records).find((record) => record.id === editing.id) : null;

  const frameItems: FrameMenuItem[] = [...roundtrip.items,
    ...(canRefs ? [{ label: "Журнал «Склад → база»", onSelect: () => setStockLog(true) }] : [])];
  // «Операции» keep their own screen (owner 25.10; TechcardsPage) — its list has no «Excel ▾»: the file actions stay as buttons.
  const ownToolbar = tab === "templates";
  return <SearchSeedContext.Provider value={seed}><TableFrameContext.Provider value={{ exportItems: frameItems }}><section className="page references-page">
    <ReferenceTabsHeader groups={groups} tab={stockLog ? null : tab} groupOf={tab} count={count} onPick={pickTab}
      aside={<>{preloading && <span className="page-count" role="status">Загрузка базы…</span>}
        {ownToolbar && !stockLog && <span className="page-actions">{frameItems.map((item) => <button key={item.label} type="button" className="secondary small"
          disabled={item.disabled} onClick={item.onSelect}>{item.label}</button>)}</span>}</>} />
    {roundtrip.element}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {notice && <div className="success-banner">{notice}</div>}

    {stockLog && <div className="rf-journal-head"><h2>Журнал «Склад → база»</h2>
      <button type="button" className="secondary small" onClick={() => setStockLog(false)}>Вернуться к «{current?.label ?? "вкладке"}»</button></div>}
    {stockLog && <StockLinksJournal fieldTitle={fieldTitle} />}
    <div hidden={stockLog}>

    {tab === "templates" && <TechcardsPage principal={principal} view="templates" embedded onCount={setOpCount} />}
    {tab === "connectors" && <ConnectorGallery canEdit={canRemove} />}
    {tab === "ob_measuring" && <ReferenceInstrumentRegistry key={instrumentRevision} onCount={(count, quantity) => setInstrumentCount({ count, quantity })} />}
    {(tab === "cov" || tab === "heat_shrink") && <CoveringsTable key={tab} tab={tab} revision={coveringRevision} canEdit={canRemove}
      onCount={(value) => {
        setCoveringCounts((current) => ({ ...current, [tab]: value }));
        const list = referencesApi.peekTechOperations(tab, "", 5000);
        if (list) preload.current?.keep(techPath(tab), list, preload.current.stamp(techPath(tab)));
      }}
      onChanged={() => { setCoveringCounts({}); loadBases(); void loadMaterialIndex(); }} />}

    {isMapTab(tab) && savedMaps === "" && !mapsFailed && <div className="empty">Загрузка…</div>}
    {isMapTab(tab) && (savedMaps !== "" || mapsFailed) && (() => {
      const disabled = !canEditSuppliers;
      const repeated = repeatedMapKeys(tab, maps[tab]);
      return <>
        {mapsRefused && <div className="warning-inline rf-map-refused" role="alert">
          <p><b>Не сохранено: пока вы правили, таблицу изменили.</b></p>
          {mapsRefused.changed.length ? <ul>{mapsRefused.changed.map((change) => <li key={`${change.map}:${change.key}`}>{mapChangeWords(change)}</li>)}</ul> : <p>{mapsRefused.text}</p>}
          <p>Ваши правки на месте. Возьмите свежие строки — правки лягут поверх них, затем сохраните.</p>
          <div className="form-actions">
            <button type="button" className="primary small" disabled={busy} onClick={() => void takeFreshMaps(true)}>Взять свежие строки, мои правки оставить</button>
            <button type="button" className="secondary small" disabled={busy} onClick={() => void takeFreshMaps(false)}>Отбросить мои правки</button>
          </div>
        </div>}
        {mapClashes.length > 0 && mapsDirty && <div className="warning-inline rf-map-refused" role="alert">
          <p><b>Эти строки изменили и вы, и коллега — в таблице стоит ваше. «Сохранить» запишет его.</b></p>
          <ul>{mapClashes.map((clash) => <li key={`${clash.tab}:${clash.key}`}>«{clash.key}»: у коллеги {clash.theirs === null ? "строка убрана" : `«${clash.theirs}»`}, у вас {clash.mine === null ? "строка убрана" : `«${clash.mine}»`}</li>)}</ul>
        </div>}
        {mapHalves.length > 0 && <p className="warning-inline" role="alert">Не сохранено — строка заполнена наполовину: {mapHalves.join("; ")}. Заполните или уберите её.</p>}
        <MapTable
          key={tab}
          tab={tab}
          rows={maps[tab]}
          repeated={repeated}
          markHalf={halfAsked}
          disabled={disabled}
          // Функциональное обновление: вставка столбца и Ctrl+D пишут ячейки одну за другой — каждая видит предыдущую.
          onChange={(update) => setMaps((current) => ({ ...current, [tab]: update(current[tab]) }))}
          addClass={mapsDirty ? "secondary small" : "primary small"}
          save={canSaveMaps && mapsDirty && <button type="button" className="primary small" disabled={busy || repeated.size > 0 || mapsRefused !== null}
            title={repeated.size > 0 ? "Ключ повторяется — оставьте одну строку с каждым ключом" : mapsRefused ? "Сначала возьмите свежие строки" : undefined} onClick={() => void saveMaps()}>{busy ? "Сохраняем…" : `Сохранить ${countLabel(mapChanges(savedMapsOf(savedMaps), maps), ["правку", "правки", "правок"])}`}</button>}
        />
      </>;
    })()}

    {archiving && <RecordArchiveWindow target={archiving} close={() => setArchiving(null)} onDone={archiveDone} />}
    {showArchive && archiveTab && <ArchivedRecords tab={archiveTab} label={current?.label ?? "База"} canEdit={canRemove}
      revision={archiveRevision} onReturn={setArchiving} chips={archiveChip} />}
    {techTab && <>
      {canEdit && editing && !isEquipmentTab(techTab) && (() => {
        // The record as the server has it now (read again after a refusal — the window merges it); a new one — blank.
        const values = editing.id === null ? editing.values : editingRecord ? editValues(editingRecord) : editing.values;
        const keys = Object.keys(values);
        const tabLabel = current?.label ?? "запись";
        const where = editingRecord ? techGroup?.(editingRecord) : undefined;
        // The window is named by the record's key (the article — «SCZH-003T-P0.5», the name of a consumable), else its full name.
        const keyField = NATURAL_KEY[techTab] ? keys.find((field) => NATURAL_KEY[techTab]!.test(fieldTitle(field)) || NATURAL_KEY[techTab]!.test(field)) : undefined;
        const name = (keyField && values[keyField]?.trim()) || (editingRecord?.display_text ?? "").replace(/^[\s/|]+|[\s/|]+$/g, "");
        return <RecordWindow key={`${editing.id ?? "new"}:${editing.copy ?? 0}`}
          label={editing.id === null ? `Новая запись: ${tabLabel}` : `Запись: ${name}`}
          title={editing.id === null ? `Новая запись · ${tabLabel}` : name || "Запись"}
          crumb={["База данных", tabLabel, where && where !== NO_GROUP && where !== NO_SERIES ? (techTab === "ter" ? `серия ${where}` : where) : ""].filter(Boolean).join(" · ")}
          values={values} isNew={editing.id === null}
          groups={groupRecordFields(keys, fieldTitle, new Set(ownColumns))}
          fieldTitle={fieldTitle} hint={terLike ? terFieldHint : undefined}
          locked={addOnly && editing.id !== null ? isIdentityField : undefined}
          required={REQUIRED[techTab] ? (field) => REQUIRED[techTab]!.test(fieldTitle(field)) || REQUIRED[techTab]!.test(field) : undefined}
          requiredOneOf={ONE_OF[techTab]}
          note={terLike || coaxTab ? "выданные ЭТК с этой записью получат новую ревизию сами" : undefined}
          pending={editing.id !== null && editing.moveTo && editing.moveTo !== techTab ? 1 : 0}
          pendingLabel={editing.moveTo && editing.moveTo !== techTab ? `Перенести в «${MOVE_LABELS[editing.moveTo] ?? editing.moveTo}»` : undefined}
          onSave={saveRecord}
          onStale={() => loadTech(techTab)}
          danger={editing.id !== null && canRemove && ARCHIVE_TABS.has(techTab) ? { label: "В архив…", run: () => setArchiving({ id: editing.id!, name: name || "запись", ...(terLike ? { mayRefuse: true } : {}) }) } : undefined}
          onCopy={(copied) => setEditing({ id: null, copy: (editing.copy ?? 0) + 1,
            values: Object.fromEntries(Object.entries(copied).map(([field, value]) => [field, clearedInCopy(techTab, field, fieldTitle(field)) ? "" : value])) })}
          options={(field) => headerKey(fieldTitle(field)) === "тип контакта" ? CONTACT_TYPES : terLike && YES_NO_FIELDS.has(headerKey(fieldTitle(field))) ? yesNoChoices(values[field] ?? "") : undefined}
          close={() => setEditing(null)}
          extra={editing.id !== null ? <div className="rw-extra">
            {!addOnly && terLike && editing.moveTo && <MoveSelect current={techTab} value={editing.moveTo} onChange={(moveTo) => setEditing({ ...editing, moveTo })} />}
            <details className="db-edit-stock"><summary>Со склада — что склад дописал в эту запись</summary>
              <StockLinksJournal recordId={editing.id} fieldTitle={fieldTitle} />
            </details>
          </div> : undefined} />;
      })()}
      {showArchive && archiveTab ? null : techFailed?.tab === techKey ? <LoadFailed what={current?.label ?? "базу"} reason={techFailed.reason} retry={() => void loadTech(techTab)} />
        : techReady !== techKey ? <div className="empty" role="status">Загрузка…</div> : isEquipmentTab(techTab) ? <EquipmentCards
        key={techTab}
        tab={techTab}
        ownColumns={ownColumns}
        fieldColumns={fieldColumns}
        familyRecords={equipmentFamily}
        records={tech.records}
        operations={obOps}
        canEdit={canRemove}
        onEdit={startEdit}
        onCreate={startCreate}
        onChanged={() => { void loadTech(techTab); loadBases(); }}
        onNotice={(message) => { setError(""); setNotice(message); }}
        onError={(message) => { setNotice(""); setError(message); }}
        focusId={focusTool}
        onSelect={closeForm}
        onCancelEdit={() => { if (!busy) leaveForm(closeForm, FORM_SCOPE); }}
        editor={canEdit && editing ? <>
          <div className="manual-stock-head"><h2>{editing.id === null ? "Новая запись" : `Правка: ${(editingRecord?.display_text ?? "").replace(/^[\s/]+|[\s/]+$/g, "")}`}</h2></div>
          <EquipmentForm values={editing.values} isNew={editing.id === null} instrumentPassport={editingRecord?.instrument_passport} instrumentBound={Boolean(editingRecord?.instrument_id)} records={equipmentFamily} onChange={(values) => setEditing({ ...editing, values })} />
          {formError && <p className="error-banner" role="alert">Не сохранено: {formError}</p>}
          <div className="form-actions"><button type="button" className="secondary" disabled={busy} onClick={() => leaveForm(closeForm, FORM_SCOPE)}>Отмена</button> <button type="button" className="primary" disabled={busy} onClick={() => void saveRow()}>{busy ? "Сохраняем…" : "Сохранить запись"}</button></div>
        </> : undefined}
        primary={canEdit ? <button type="button" className="primary small" onClick={() => startCreate()}>+ Запись</button> : undefined}
        columnTools={canEdit && canRemove ? <AddColumnButton tab={techTab} onAdded={() => loadTech(techTab)} /> : undefined}
      // БД.КОАКС is ordered by its cable's Ø from «Кабели и провода»: it waits for them, the rows do not jump a second later
      /> : techReady !== techKey || (coaxTab && cables === null) ? <div className="empty">Загрузка…</div> : coaxTab ? <CoaxConnectors
        records={tech.records}
        wireDiameter={wireDiameter}
        canEdit={canRemove}
        onEdit={startEdit}
        editOnClick={canRemove}
        ownColumns={tech.custom_columns}
        removeColumn={techRemoval.removeOf}
        onEdited={() => loadTech("coax")}
        primary={canEdit ? <button type="button" className="primary small" disabled={!fieldColumns.length} onClick={() => startCreate()}>+ Запись</button> : undefined}
        columnTools={canRemove ? <AddColumnButton tab="coax" onAdded={async (name) => { await loadTech("coax"); setError(""); setNotice(`Столбец «${name}» добавлен`); }} /> : undefined}
        chips={archiveChip}
      /> : <div className="eq-split"><div className="eq-list"><DataTable
        key={tab}
        label={current?.label ?? "База"}
        rows={techRows}
        columns={techColumns}
        presets={techPresets}
        groupBy={techGroup}
        groupLabel={techGroupLabel}
        // Группа — свой блок с заголовком и таблицей (владелец 25.10.2026: «визуал БД один», как «Оболочки»).
        blocks
        searchText={recordSearchText}
        onEdited={() => cellsWritten(techTab)}
        rowKey={(record) => record.id}
        // The lug article replaces the old packaging columns; old layouts must not re-enable them.
        storageKey={lugTab ? "db:lug:article-v2" : `db:${tab}`}
        sharedKey={lugTab ? "lug:article-v2" : tab}
        exportName={current?.label}
        emptyText={viewOnly ? "Таблица не загружена из зеркала SUPPLYMAP." : "Записей нет."}
        // Правка — по строке целиком (столбец одинаковых «Править» делал строки выше и шумел); «Терминалы» — строка
        // открывает карточку контакта, правка из неё.
        onRowClick={canEdit ? startEdit : contactTab ? (record) => openTerminal(record.id) : undefined}
        rowTitle={canEdit ? (record) => `Открыть запись: ${record.display_text}` : contactTab ? (record) => `Открыть карточку: ${record.display_text}` : undefined}
        rowClassName={contactTab ? (record) => (record.id === terminal?.id ? "eq-selected" : "") : undefined}
        frame
        sortHint={sortHint || undefined}
        primary={canEdit ? <button type="button" className="primary small" disabled={!fieldColumns.length} onClick={() => startCreate()}>+ Запись</button> : undefined}
        chips={archiveChip}
        columnTools={canRemove && OWN_COLUMN_TABS.includes(techTab) ? <AddColumnButton tab={techTab} onAdded={async (name) => { await loadTech(techTab); setError(""); setNotice(`Столбец «${name}» добавлен`); }} /> : undefined}
      /></div>{terminal && <TerminalCard record={terminal} canEdit={canEdit} onEdit={(record) => { openTerminal(""); startEdit(record); }} onClose={() => openTerminal("")} />}</div>}
      {techRemoval.dialog}
      {leaveFormWindow}
      {coaxTab && <p className="page-sub">У разъёма — подходящий кабель, разделка L1–L3 и HEX обжима; D1–D3 и Ø — у кабеля, во вкладке «Коаксиальные кабели».</p>}
    </>}

    {(cableKind || tab === "gauges") && cables === null && <div className="empty">Загрузка…</div>}
    {tab === "gauges" && cables !== null && <GaugeTable
      gauges={cables.gauges ?? []}
      canEdit={principal.permissions.erpref === "edit"}
      onSaved={cablesSaved}
      onError={(message) => { setNotice(""); setError(message); }}
    />}
    {cableKind === "wire" && cables !== null && !showArchive && <HookupWireTable
      data={cables}
      canEdit={principal.permissions.erpref === "edit"}
      onSaved={cablesSaved}
      onError={(message) => { setNotice(""); setError(message); }}
      kindSelect={kindSelect}
      toolbar={columnButton}
      removeColumn={cableRemoval.removeOf}
      onArchive={canRemove ? setArchiving : undefined}
      chips={archiveChip}
    />}
    {cableKind && cableKind !== "wire" && cables !== null && !showArchive && <CableTable
      kind={cableKind}
      data={cables}
      canEdit={principal.permissions.erpref === "edit"}
      onSaved={cablesSaved}
      onError={(message) => { setNotice(""); setError(message); }}
      toolbar={columnButton}
      removeColumn={cableRemoval.removeOf}
      onArchive={canRemove ? setArchiving : undefined}
      chips={archiveChip}
    />}
    {cableRemoval.dialog}
    </div>
  </section></TableFrameContext.Provider></SearchSeedContext.Provider>;
}

type MapRow = ReferencePair & { index: number };

const FORM_SCOPE = "references-equipment-form";

/** A row of «Соответствия» changed since it was loaded, as the server names it (409 `maps_changed`): `was` null — added,
 *  `now` null — removed. */
interface MapChanged { map: string; key: string; was: string | null; now: string | null }
const mapChangeWords = ({ key, was, now }: MapChanged) => was === null ? `добавлено «${key}» → «${now ?? ""}»`
  : now === null ? `удалено «${key}» (было «${was}»)` : was === now ? `переписан ключ «${key}»` : `«${key}»: было «${was}», стало «${now}»`;

/** Карта соответствий как лист: ячейки правятся по месту (Enter, Tab, Ctrl+V столбцом, Ctrl+D), правки копятся на экране и
    уходят разом кнопкой «Сохранить N правок» (замена целиком). Порядок — по ключу (домен, изготовитель), новые пустые
    строки внизу. */
function MapTable({ tab, rows, repeated, markHalf, disabled, onChange, addClass, save }: {
  tab: MapTab;
  rows: ReferencePair[];
  /** Строки (по индексу в карте), чей ключ уже есть в другой строке: помечены, «Сохранить» ждёт, пока их не сведут. */
  repeated: Map<number, string>;
  /** Строки, заполненные наполовину, помечены (их назвал отказ «Сохранить»). */
  markHalf: boolean;
  disabled: boolean;
  onChange: (update: (rows: ReferencePair[]) => ReferencePair[]) => void;
  addClass: string;
  /** «Сохранить N правок» — есть, пока есть несохранённое. */
  save: ReactNode;
}) {
  // «+ Запись» (REF-W16): the new row is brought into view with the cursor in its first cell. A search or a filter that hides
  // it starts over (the table is drawn anew): the row the person asked for is never out of sight.
  const box = useRef<HTMLDivElement>(null);
  const [added, setAdded] = useState(0);
  const [drawn, setDrawn] = useState(0);
  const wanted = useRef(-1);
  useEffect(() => {
    if (wanted.current < 0) return;
    const cell = box.current?.querySelector<HTMLElement>(`td[data-row="${wanted.current}"][data-col="key"]`);
    if (!cell) { if (drawn < added) setDrawn(added); else wanted.current = -1; return; }
    wanted.current = -1;
    cell.scrollIntoView?.({ block: "center" });
    cell.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }));
  }, [added, drawn]);
  const { title, keyLabel, valueLabel } = MAP_TABS[tab];
  const indexed = useMemo(() => rows.map((row, index): MapRow => ({ ...row, index }))
    .sort((a, b) => Number(!a.key.trim()) - Number(!b.key.trim()) || natural(a.key, b.key) || a.index - b.index), [rows]);
  const cell = (field: keyof ReferencePair) => disabled ? undefined : {
    save: async (row: MapRow, value: string) => onChange((current) => current.map((item, index) => index === row.index ? { ...item, [field]: value } : item)),
  };
  const columns: DataColumn<MapRow>[] = [
    { key: "key", title: keyLabel, value: (row) => row.key, edit: cell("key") },
    { key: "value", title: valueLabel, value: (row) => row.value, edit: cell("value") },
    // Removing a row is the row's own action, in its last cell (seen on hover, always on a tablet) — not a column of
    // identical «Удалить» buttons. The map is saved as a whole by «Сохранить N правок», so nothing is gone until then.
    ...(disabled ? [] : [{
      key: "__delete", title: "", value: () => "", export: false, width: 60,
      render: (row: MapRow) => <button type="button" className="rf-row-x" aria-label={`Убрать строку ${row.index + 1}: ${row.key || "пустая"}`} title="Убрать строку (запишется кнопкой «Сохранить»)"
        onClick={() => onChange((current) => current.filter((_, index) => index !== row.index))}>×</button>,
    }]),
  ];
  const repeatedKeys = [...new Set(repeated.values())];
  return <div ref={box}>
    {repeatedKeys.length > 0 && <p className="warning-inline" role="alert">Ключ повторяется: {repeatedKeys.map((key) => `«${key}»`).join(", ")} — оставьте одну строку с каждым ключом, затем сохраните.</p>}
    <DataTable
      key={drawn}
      renderAll
      label={title}
      rowClassName={(row) => (repeated.has(row.index) ? "rf-row-repeated" : markHalf && halfFilled(row) ? "rf-row-half" : "")}
      rows={indexed}
      columns={columns}
      rowKey={(row) => String(row.index)}
      rowLabel={(row) => `строка ${row.index + 1}`}
      phoneCards={disabled}
      storageKey={`db:${tab}`}
      // Один блок с названием карты, как у остальных списков «Базы данных» (владелец 25.10.2026).
      blocks
      exportName={`${keyLabel} - ${valueLabel}`}
      emptyText="Нет записей"
      frame
      sortHint={keyLabel.toLocaleLowerCase("ru-RU")}
      primary={<>
        {!disabled && <button type="button" className={addClass} onClick={() => { wanted.current = rows.length; onChange((current) => [...current, { key: "", value: "" }]); setAdded((count) => count + 1); }}>+ Запись</button>}
        {save}
      </>}
    />
    {!disabled && <p className="page-sub">Сохраняются все карты соответствий разом; пустые строки отбрасываются.</p>}
  </div>;
}

// «Тип контакта»: the list shows the shop's words (referenceLabels valueLabel), the window offers the same ones and stores the
// sheet's value as before.
const CONTACT_TYPES = [{ value: "", label: "—" }, { value: "Female", label: valueLabel("Тип контакта", "Female") }, { value: "Male", label: valueLabel("Тип контакта", "Male") },
  { value: "Male (tab)", label: valueLabel("Тип контакта", "Male (tab)") }];
const MOVE_LABELS: Partial<Record<TechOperationTab, string>> = { ter: "Терминалы", lug: "Наконечники" };
// The field a new record is found and told apart by (the server's natural key, #1290): without it the window does not save.
const NATURAL_KEY: Partial<Record<TechOperationTab, RegExp>> = {
  ter: /^артикул контакта \(катушка\)|^terarticle$/i, lug: /^артикул контакта \(катушка\)|^terarticle$/i,
  coax: /^артикул$|^coaxarticle$/i, mat: /^наименование$/i,
};
// What the window demands of a new record — as the server refuses it (`_check_terminal_identity`): a contact needs
// «Серия» and an article of the reel OR of the bag (REF-05); a lug — its article; the rest — the natural key.
const REQUIRED: Partial<Record<TechOperationTab, RegExp>> = { ...NATURAL_KEY, ter: /^серия$|^terseries$/i };
const ONE_OF: Partial<Record<TechOperationTab, { test: (field: string) => boolean; message: string }>> = {
  ter: { test: (field) => /^артикул контакта \((катушка|пакет)\)$|^terarticle(bag)?$/i.test(fieldTitle(field)) || /^terarticle(bag)?$/i.test(field),
    message: "Нужен артикул катушки или пакета — хватит одного" },
};
// Да/нет листа БД.ТЕР (REF-15): выбор, значение хранится, как на листе, — TRUE / FALSE.
const YES_NO_FIELDS = new Set(["пневма автомат", "отр", "с зачисткой"]);
const YES_NO = [{ value: "", label: "—" }, { value: "TRUE", label: "да" }, { value: "FALSE", label: "нет" }];
/** The choices for a stored yes/no cell: a legacy spelling («да», «true») IS the «да» option, so opening the window shows
 *  one «да» and writes nothing; choosing the other answer stores TRUE / FALSE. */
export function yesNoChoices(stored: string): Array<{ value: string; label: string }> {
  const text = stored.trim();
  const folded = text.toLowerCase();
  if (text && ["да", "true", "yes"].includes(folded)) return YES_NO.map((choice) => (choice.value === "TRUE" ? { value: stored, label: "да" } : choice));
  if (text && ["нет", "false", "no"].includes(folded)) return YES_NO.map((choice) => (choice.value === "FALSE" ? { value: stored, label: "нет" } : choice));
  return YES_NO;
}

const mostCommon = (values: string[]) => {
  const counts = new Map<string, number>();
  for (const value of values) counts.set(value, (counts.get(value) ?? 0) + 1);
  return [...counts].sort((a, b) => b[1] - a[1])[0]?.[0] ?? "";
};

/** «Перенести в …» в окне правки строки «Терминалов» / «Наконечников»: каждая — своя база, строка переезжает целиком,
 *  id и значения сохраняются (PUT …/tech-operations/{id}/tab). */
function MoveSelect({ current, value, onChange }: { current: TechOperationTab; value: TechOperationTab; onChange: (tab: TechOperationTab) => void }) {
  return <label className="cable-kind"><small>Перенести в …</small>
    <select aria-label="Перенести в" value={value} onChange={(event) => onChange(event.target.value as TechOperationTab)}>
      {(["ter", "lug"] as const).map((tab) => <option key={tab} value={tab}>{MOVE_LABELS[tab]}{tab === current ? " (здесь)" : ""}</option>)}
    </select>
    {value !== current && <span className="muted">Строка перейдёт в «{MOVE_LABELS[value]}», её значения сохранятся; у базы свои столбцы.</span>}
  </label>;
}
