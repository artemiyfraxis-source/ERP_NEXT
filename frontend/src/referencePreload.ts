import { onVisitCleared, referencesApi, techcardsApi, visitPeek, visitRead, type CoveringTab, type TechOperationTab } from "./api";
import { isMaterialTab } from "./materialSections";
import { EQUIPMENT_TABS, isEquipmentTab, type DbTab } from "./referenceTabs";

/* «База данных» opens with the whole base loaded (owner 08.12.2026: «когда я открыл окно, вся база прогрузилась, чтобы
   не ловить подгрузки по ходу»). Every request goes through the same `referencesApi` / `techcardsApi` calls the tabs use
   (they are visit reads, api.ts `visitRead`), so a tab's own request is the same promise, not a second download.

   The lists of the open tab come first and alone: thirty others beside them made the tab wait (18 requests before the
   first row of «Монтажные провода»).

   A write makes api.ts forget every read of the visit. The lists it did not touch are put back as they were. The ones it
   touched — the written table, the tab counts, what the server derives from the table — are out of date: the open tab takes
   the change from the server's answer or reads its own list, the rest is read when another tab is opened. A write this file
   does not know (operations, a file, an own column) touches the whole base: all of it is read again in the background. */

export type ReferenceAccess = { refs: boolean; templates: boolean; measuring: boolean };

interface BaseList {
  /** The path `visitRead` keeps the list under (api.ts); the test proves each one through the real requests. */
  path: string;
  read: () => Promise<unknown>;
}

// БД.ОБ tabs except the instrument registry (its own endpoint), the contact bases, mat (all the material tabs), the
// coax cables the connectors' D1–D3 come from, and БД.ОП (the equipment cards' operations).
const TECH_LISTS: TechOperationTab[] = [
  ...(Object.keys(EQUIPMENT_TABS) as TechOperationTab[]).filter((tab) => tab !== "ob_measuring"),
  "op", "ter", "lug", "coax", "kab_coax", "mat", "cov", "heat_shrink",
];

export const techPath = (tab: TechOperationTab, family = false) => `/api/references/tech-operations?tab=${tab}&limit=5000${family ? "&family=true" : ""}`;
const coveringPath = (tab: CoveringTab) => `/api/references/coverings?tab=${tab}`;
const MAPS = "/api/references/maps";
const BASES = "/api/references/bases";
export const CABLES = "/api/references/cables";
const CRIMP_CODES = "/api/references/tech-operations/crimp-codes";
const CRIMP_TARGETS = "/api/references/tech-operations/crimp-targets";
const CONNECTOR_SERIES = "/api/techcards/connector-series";
const CONNECTOR_FAMILIES = "/api/techcards/connector-families";
const OPERATIONS_ALL = "/api/references/tech-operations?tab=op&include_archived=true&limit=5000";
const EQUIPMENT_MODELS = "/api/references/equipment-models";
const EQUIPMENT_LINKS = "/api/references/equipment-links/report";
const EQUIPMENT_SHOWN = "/api/references/equipment-shown";
const EQUIPMENT_SETUP = "/api/references/equipment-setup-by";
const INSTRUMENTS = "/api/references/instruments";
const TEMPLATES = "/api/techcards/templates";
const TEMPLATES_ALL = "/api/techcards/templates?include_archived=true";

/** The lists that make the base ready, for what this user may see. */
export function referenceBaseReads(access: ReferenceAccess): BaseList[] {
  const lists: BaseList[] = [];
  if (access.refs) {
    lists.push(
      { path: MAPS, read: () => referencesApi.maps() },
      { path: BASES, read: () => referencesApi.bases() },
      { path: CABLES, read: () => referencesApi.cables() },
      { path: coveringPath("cov"), read: () => referencesApi.coverings("cov") },
      { path: coveringPath("heat_shrink"), read: () => referencesApi.coverings("heat_shrink") },
      { path: techPath("ob", true), read: () => referencesApi.techOperations("ob", "", 5000, true) },
      // the operations of the equipment cards, the archived ones too
      { path: OPERATIONS_ALL, read: () => referencesApi.techOperations("op", "", 5000, false, true) },
      { path: CRIMP_CODES, read: () => referencesApi.crimpCodes() },
      { path: CRIMP_TARGETS, read: () => referencesApi.crimpTargets() },
      { path: EQUIPMENT_MODELS, read: () => referencesApi.equipmentModels() },
      { path: EQUIPMENT_LINKS, read: () => referencesApi.equipmentLinksReport() },
      { path: EQUIPMENT_SHOWN, read: () => referencesApi.equipmentShown() },
      { path: EQUIPMENT_SETUP, read: () => referencesApi.equipmentSetupBy() },
      // the connector series are read below, with the templates' right only (REF-22: without it — 403 on every open)
      ...TECH_LISTS.map((tab) => ({ path: techPath(tab), read: () => referencesApi.techOperations(tab, "", 5000) })),
    );
  }
  if (access.refs || access.measuring) lists.push({ path: INSTRUMENTS, read: () => referencesApi.instruments() });
  // The list the tab shows (no archive) and the whole library the generator and the route view read (with the archive).
  if (access.templates) lists.push(
    { path: TEMPLATES, read: () => techcardsApi.templates() },
    { path: TEMPLATES_ALL, read: () => techcardsApi.templates(true) },
    { path: CONNECTOR_FAMILIES, read: () => techcardsApi.connectorFamilies() },
    { path: CONNECTOR_SERIES, read: () => techcardsApi.connectorSeries() },
  );
  return lists;
}

// What a row of each table leaves out of date: its own list, the tab counts and the lists the server builds over it
// (crimps.py, connector_series.py, terminal_groups.py, «Кабели и провода» with the connectors of each cable, the material
// catalogs of one sheet, the links of the equipment).
const CONTACTS = [CRIMP_CODES, CRIMP_TARGETS, CONNECTOR_SERIES];
const MATERIALS = [techPath("mat"), techPath("cov"), techPath("heat_shrink"), coveringPath("cov"), coveringPath("heat_shrink"), BASES];
const EQUIPMENT = [techPath("ob", true), ...TECH_LISTS.filter(isEquipmentTab).map((tab) => techPath(tab)), techPath("op"), OPERATIONS_ALL, CRIMP_CODES,
  EQUIPMENT_MODELS, EQUIPMENT_LINKS, EQUIPMENT_SHOWN, EQUIPMENT_SETUP, INSTRUMENTS, TEMPLATES, TEMPLATES_ALL, BASES];
const TOUCHED = {
  ter: [techPath("ter"), BASES, ...CONTACTS],
  // the groups of «Терминалы» are built over the lugs too
  lug: [techPath("lug"), BASES, ...CONTACTS, techPath("ter")],
  coax: [techPath("coax"), BASES, CABLES, CONNECTOR_SERIES],
  mat: MATERIALS,
  cov: MATERIALS,
  heat_shrink: MATERIALS,
  // a cable's mark takes its D1–D3 along, a size — the «сечение → AWG» map (application.py `_edit_in`, `save_gauge`)
  cables: [CABLES, BASES, techPath("kab_coax"), techPath("coax"), MAPS],
  equipment: EQUIPMENT,
} satisfies Record<string, string[]>;
export type EditedTable = keyof typeof TOUCHED;
/** The list each table is read by. */
const LIST_OF: Record<EditedTable, string> = {
  ter: techPath("ter"), lug: techPath("lug"), coax: techPath("coax"), mat: techPath("mat"), cov: techPath("cov"),
  heat_shrink: techPath("heat_shrink"), cables: CABLES, equipment: techPath("ob", true),
};
const TABLE_OF_LIST = new Map((Object.keys(LIST_OF) as EditedTable[]).map((table) => [LIST_OF[table], table]));

/** The table the rows of a tab live in; null — the tab writes none of them (operations, series, instruments, maps). */
export function tableOfTab(tab: DbTab | TechOperationTab): EditedTable | null {
  if (tab === "ter" || tab === "lug" || tab === "coax" || tab === "cov" || tab === "heat_shrink" || tab === "mat") return tab;
  if (isMaterialTab(tab as DbTab)) return "mat";
  if (tab === "gauges" || tab === "prov" || tab.startsWith("cab_")) return "cables";
  return isEquipmentTab(tab) && tab !== "ob_measuring" ? "equipment" : null;
}

/** The lists a tab draws its rows from: read first when the section opens on it. */
function listsOfTab(tab: DbTab): string[] {
  if (tab === "coax") return [techPath("coax"), techPath("kab_coax"), CABLES];
  if (tab === "cov" || tab === "heat_shrink") return [coveringPath(tab), techPath(tab)];
  if (tab === "ob_measuring") return [INSTRUMENTS];
  if (isEquipmentTab(tab)) return [techPath(tab), techPath("ob", true)];
  if (tab === "templates") return [TEMPLATES, techPath("op")];
  if (tab === "connectors") return [CONNECTOR_SERIES];
  if (tab === "suppliers" || tab === "countries") return [MAPS];
  const table = tableOfTab(tab);
  return table ? [LIST_OF[table]] : [];
}

/** The ids of a list's rows: the records of a table, the records of the cable rows. */
function idsOf(value: unknown): string[] {
  const { records, rows } = (value ?? {}) as { records?: Array<{ id?: string }>; rows?: Array<{ record?: { id?: string } | null }> };
  const found = Array.isArray(records) ? records.map((record) => record.id) : Array.isArray(rows) ? rows.map((row) => row.record?.id) : [];
  return found.filter((id): id is string => Boolean(id));
}

// At most this many reads at a time: ~35 lists at once made the open tab's own list wait ~10 s on prod (08.12.2026).
const PRELOAD_PARALLEL = 3;
/** A burst of unknown writes reads the base again once. */
const REREAD_MS = 400;

export interface ReferencePreload {
  /** The open tab's own lists have settled: the rest of the base may be asked for. */
  opened: Promise<void>;
  /** The first reading of the whole base has settled (a failed list is asked again by its tab). */
  ready: Promise<void>;
  /** A tab is open: a new row goes into its table (the request does not name it), the lists out of date are read now. */
  open: (tab: DbTab) => void;
  /** How many writes have left the list out of date so far, refused ones among them. Taken before the list is asked for:
   *  the same number when it comes — it knows of every write; another — somebody wrote meanwhile, and it may not. */
  stamp: (path: string) => number;
  /** The list the open tab shows now (`techPath`, `CABLES`): read by the tab itself or put together from the server's
   *  answer to a write — it is not read again, and its rows are known by their ids. `stamp` — the writes it knows of;
   *  a list that misses one is not kept. */
  keep: (path: string, list: unknown, stamp: number) => void;
  /** The section was left: nothing more is asked for. */
  stop: () => void;
}

/** Rows no list of the base names — the archived ones — learnt from their own list, so «Вернуть из архива» is known too. */
let learn: ((table: EditedTable, ids: string[]) => void) | null = null;
export function rememberRows(tab: TechOperationTab, records: Array<{ id: string }>): void {
  const table = tableOfTab(tab);
  if (table) learn?.(table, records.map((record) => record.id));
}

/** Reads the base a few lists at a time after the lists of `tab` and keeps it read after every write (see above).
 *  `written` — a write of the base has finished, taken or refused, and the stamps of its lists have moved. */
export function startReferencePreload(access: ReferenceAccess, tab: DbTab, written: () => void = () => undefined): ReferencePreload {
  const lists = new Map(referenceBaseReads(access).map((list) => [list.path, list]));
  const first = new Set(listsOfTab(tab).filter((path) => lists.has(path)));
  const queue = [...first, ...[...lists.keys()].filter((path) => !first.has(path))];
  const kept = new Map<string, Promise<unknown>>();
  // the row's id → its table, as the lists said; null — two lists have it, so a write to it touches nobody knows which
  const tableOf = new Map<string, EditedTable | null>();
  const later = new Set<string>(); // out of date: read when a tab is opened
  const stamps = new Map<string, number>();
  let openTable = tableOfTab(tab);
  let running = 0;
  let stopped = false;
  let reread = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let settle: () => void = () => undefined;
  let letGo: () => void = () => undefined;
  const ready = new Promise<void>((resolve) => { settle = resolve; });
  const opened = new Promise<void>((resolve) => { letGo = resolve; });

  const claim = (table: EditedTable, ids: string[]) => {
    for (const id of ids) tableOf.set(id, (tableOf.get(id) ?? table) === table && tableOf.get(id) !== null ? table : null);
  };
  const readRows = (path: string, list: unknown) => {
    const table = TABLE_OF_LIST.get(path);
    if (!table) return;
    for (const [id, owner] of tableOf) if (owner === table) tableOf.delete(id); // a row may have left this table
    claim(table, idsOf(list));
  };
  function pump() {
    // the open tab's lists come alone: the rest waits for them
    while (!stopped && running < PRELOAD_PARALLEL && queue.length && (first.size === 0 || first.has(queue[0]))) {
      const path = queue.shift()!;
      const promise = lists.get(path)!.read();
      running += 1;
      kept.set(path, promise);
      later.delete(path);
      promise.then((value) => { if (kept.get(path) === promise) readRows(path, value); }, () => { if (kept.get(path) === promise) kept.delete(path); }).finally(() => {
        running -= 1;
        if (first.delete(path) && !first.size) letGo();
        pump();
      });
    }
    if (!queue.length && !running) settle();
  }
  function ask(paths: Iterable<string>) {
    for (const path of paths) if (lists.has(path) && !queue.includes(path)) queue.push(path);
    pump();
  }

  /** The lists a finished write left out of date; null — the whole base. */
  function touched(path: string): string[] | null {
    if (path.startsWith("/api/references/column-views/") || /[?&]dry_run=1(&|$)/.test(path)) return [];
    if (path === MAPS) return [MAPS];
    if (/^\/api\/references\/(cables|wire-gauges)(\/|$)/.test(path)) return TOUCHED.cables;
    if (/^\/api\/references\/coverings\//.test(path)) return TOUCHED.cov;
    if (/^\/api\/references\/(equipment|equipment-models)\//.test(path)) return TOUCHED.equipment;
    // a new row goes into the table of the open tab: its window stays open until the answer comes
    if (path === "/api/references/tech-operations") return openTable && TOUCHED[openTable];
    const [, id, action = ""] = /^\/api\/references\/tech-operations\/([^/?]+)(?:\/([^?]+))?$/.exec(path) ?? [];
    const table = id ? tableOf.get(id) : undefined;
    if (!table) return null;
    if (table === "equipment") {
      // «Коды обжима» write the applicator of the contacts
      return action.startsWith("crimps/") ? [...TOUCHED.lug, ...TOUCHED.equipment] : TOUCHED.equipment;
    }
    if (action === "tab") {
      tableOf.delete(id);
      return table === "ter" || table === "lug" ? TOUCHED.lug : TOUCHED[table];
    }
    return ["", "archive", "unarchive"].includes(action) ? TOUCHED[table] : null;
  }
  const stopWatching = onVisitCleared((path) => {
    // Only the base's own writes (references, techcards) — a write on another screen's API does not re-read the base; the
    // tabs ask again for themselves.
    if (!/^\/api\/(references|techcards)\//.test(path)) { kept.clear(); return; }
    const stale = touched(path);
    for (const key of stale ?? lists.keys()) { kept.delete(key); stamps.set(key, (stamps.get(key) ?? 0) + 1); }
    // api.ts forgot every read: the untouched ones are put back
    for (const [key, promise] of kept) void visitRead(key, () => promise).catch(() => undefined);
    if (stale) for (const key of stale) later.add(key);
    else {
      tableOf.clear();
      reread = true;
      clearTimeout(timer);
      timer = setTimeout(() => { reread = false; ask(lists.keys()); }, REREAD_MS);
    }
    written();
  });
  learn = claim;

  pump();
  if (!first.size) letGo();
  return {
    opened,
    ready,
    open: (next) => {
      openTable = tableOfTab(next);
      if (next !== tab) { first.clear(); letGo(); } // the person did not wait for the first tab: nothing else does
      if (!reread) ask([...later]); else pump();
    },
    stamp: (path) => stamps.get(path) ?? 0,
    keep: (path, list, stamp) => {
      if (stamp !== (stamps.get(path) ?? 0)) return;
      const answer = Promise.resolve(list);
      kept.set(path, answer);
      later.delete(path);
      readRows(path, list);
      if (visitPeek(path) !== list) void visitRead(path, () => answer);
    },
    stop: () => {
      stopped = true; queue.length = 0; clearTimeout(timer); stopWatching(); settle(); letGo();
      if (learn === claim) learn = null;
    },
  };
}
