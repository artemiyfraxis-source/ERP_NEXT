import { onVisitCleared, referencesApi, techcardsApi, visitRead, type CoveringTab, type TechOperationTab } from "./api";
import { EQUIPMENT_TABS } from "./referenceTabs";

/* «База данных» opens with the whole base loaded (owner 08.12.2026: «когда я открыл окно, вся база прогрузилась, чтобы
   не ловить подгрузки по ходу»). Every request goes through the same `referencesApi` / `techcardsApi` calls the tabs use
   (they are visit reads, api.ts `visitRead`), so a tab's own request is the same promise, not a second download.

   A write makes api.ts forget every read of the visit. The lists it did not touch are put back as they were (REF-W11: one
   edited cell read 32 lists, 7 MB, again); the written table and the tab counts are read again, the lists only derived from
   that table (the connector series of a contact, the codes of a tool) — when the person opens another tab. A write this
   file does not know touches the whole base, as before. */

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

const techPath = (tab: TechOperationTab, family = false) => `/api/references/tech-operations?tab=${tab}&limit=5000${family ? "&family=true" : ""}`;
const coveringPath = (tab: CoveringTab) => `/api/references/coverings?tab=${tab}`;
const MAPS = "/api/references/maps";
const BASES = "/api/references/bases";
const CABLES = "/api/references/cables";
const CRIMP_CODES = "/api/references/tech-operations/crimp-codes";
const CRIMP_TARGETS = "/api/references/tech-operations/crimp-targets";
const CONNECTOR_SERIES = "/api/techcards/connector-series";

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
      { path: "/api/references/tech-operations?tab=op&include_archived=true&limit=5000", read: () => referencesApi.techOperations("op", "", 5000, false, true) },
      { path: CRIMP_CODES, read: () => referencesApi.crimpCodes() },
      { path: CRIMP_TARGETS, read: () => referencesApi.crimpTargets() },
      { path: "/api/references/equipment-models", read: () => referencesApi.equipmentModels() },
      { path: "/api/references/equipment-links/report", read: () => referencesApi.equipmentLinksReport() },
      { path: "/api/references/equipment-shown", read: () => referencesApi.equipmentShown() },
      { path: "/api/references/equipment-setup-by", read: () => referencesApi.equipmentSetupBy() },
      // the connector series are read below, with the templates' right only (REF-22: without it — 403 on every open)
      ...TECH_LISTS.map((tab) => ({ path: techPath(tab), read: () => referencesApi.techOperations(tab, "", 5000) })),
    );
  }
  if (access.refs || access.measuring) lists.push({ path: "/api/references/instruments", read: () => referencesApi.instruments() });
  // The list the tab shows (no archive) and the whole library the generator and the route view read (with the archive).
  if (access.templates) lists.push(
    { path: "/api/techcards/templates", read: () => techcardsApi.templates() },
    { path: "/api/techcards/templates?include_archived=true", read: () => techcardsApi.templates(true) },
    { path: "/api/techcards/connector-families", read: () => techcardsApi.connectorFamilies() },
    { path: CONNECTOR_SERIES, read: () => techcardsApi.connectorSeries() },
  );
  return lists;
}

/** What a write leaves out of date: `now` — read again at once, `later` — derived lists, read when a tab is opened. */
interface Touched { now: string[]; later: string[] }

// The tables whose rows are edited one at a time: the written list and what the server derives from it (crimps.py,
// connector_series.py, «Кабели и провода» with the connectors of each cable, the material catalogs of one sheet).
const CONTACTS = [CRIMP_CODES, CRIMP_TARGETS, CONNECTOR_SERIES];
const MATERIALS = [techPath("mat"), techPath("cov"), techPath("heat_shrink"), coveringPath("cov"), coveringPath("heat_shrink")];
const TOUCHED = {
  ter: { now: [techPath("ter"), BASES], later: CONTACTS },
  // the groups of «Терминалы» are built over the lugs too (terminal_groups.py)
  lug: { now: [techPath("lug"), BASES], later: [...CONTACTS, techPath("ter")] },
  coax: { now: [techPath("coax"), BASES], later: [CABLES, CONNECTOR_SERIES] },
  mat: { now: [techPath("mat"), BASES], later: MATERIALS },
  cov: { now: [techPath("cov"), coveringPath("cov"), BASES], later: MATERIALS },
  heat_shrink: { now: [techPath("heat_shrink"), coveringPath("heat_shrink"), BASES], later: MATERIALS },
  // a cable's mark takes its D1–D3 along, a size — the «сечение → AWG» map (application.py `_edit_in`, `save_gauge`)
  cables: { now: [CABLES, BASES], later: [techPath("kab_coax"), techPath("coax"), MAPS] },
} satisfies Record<string, Touched>;
export type EditedTable = keyof typeof TOUCHED;
const TABLE_OF_LIST = new Map<string, EditedTable>((Object.keys(TOUCHED) as EditedTable[])
  .map((table) => [table === "cables" ? CABLES : techPath(table), table]));
/** The ids of a list's rows: the records of a table, the records of the cable rows. */
function idsOf(value: unknown): string[] {
  const { records, rows } = (value ?? {}) as { records?: Array<{ id?: string }>; rows?: Array<{ record?: { id?: string } | null }> };
  const found = Array.isArray(records) ? records.map((record) => record.id) : Array.isArray(rows) ? rows.map((row) => row.record?.id) : [];
  return found.filter((id): id is string => Boolean(id));
}
export const isEditedTable = (tab: string | null | undefined): tab is EditedTable => Boolean(tab && tab in TOUCHED);

// At most this many reads at a time: ~35 lists at once made the open tab's own list wait ~10 s on prod (08.12.2026).
const PRELOAD_PARALLEL = 3;
/** A burst of writes reads the written table again once. */
const REREAD_MS = 400;

export interface ReferencePreload {
  /** The first reading of the whole base has settled (a failed list is asked again by its tab). */
  ready: Promise<void>;
  /** A new row goes into `table` (its request does not name the table; null — finished). */
  creating: (table: EditedTable | null) => void;
  /** Another tab was opened: the lists a write left for later are read now. */
  warm: () => void;
  /** The section was left: nothing more is asked for. */
  stop: () => void;
}

/** Reads the base a few lists at a time, so the open tab's own list is not stuck behind the rest, and keeps it read
 *  after every write (see above). `open` — the open tab's table, read first. */
export function startReferencePreload(access: ReferenceAccess, open?: string | null): ReferencePreload {
  const lists = new Map(referenceBaseReads(access).map((list) => [list.path, list]));
  const queue = [...lists.keys()];
  const first = [...TABLE_OF_LIST].find(([, table]) => table === open)?.[0];
  if (first && queue.includes(first)) queue.unshift(...queue.splice(queue.indexOf(first), 1));
  const kept = new Map<string, Promise<unknown>>();
  // the row's id → its table, as the lists said; null — two lists have it, so a write to it touches nobody knows which
  const tableOf = new Map<string, EditedTable | null>();
  const later = new Set<string>();
  const wanted = new Set<string>(); // to read again after the burst of writes
  let creatingIn: EditedTable | null = null;
  let running = 0;
  let stopped = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let settle: () => void = () => undefined;
  const ready = new Promise<void>((resolve) => { settle = resolve; });

  function pump() {
    while (!stopped && running < PRELOAD_PARALLEL && queue.length) {
      const path = queue.shift()!;
      const promise = lists.get(path)!.read();
      running += 1;
      kept.set(path, promise);
      later.delete(path);
      promise.then((value) => {
        const table = TABLE_OF_LIST.get(path);
        if (table) for (const id of idsOf(value)) tableOf.set(id, (tableOf.get(id) ?? table) === table && tableOf.get(id) !== null ? table : null);
      }, () => { if (kept.get(path) === promise) kept.delete(path); }).finally(() => { running -= 1; pump(); });
    }
    if (!queue.length && !running) settle();
  }
  function ask(paths: Iterable<string>) {
    for (const path of paths) if (lists.has(path) && !queue.includes(path)) queue.push(path);
    pump();
  }

  /** What a finished write touched; null — the whole base. */
  function touched(path: string): Touched | null {
    if (path.startsWith("/api/references/column-views/")) return { now: [], later: [] };
    if (path === "/api/references/maps") return { now: [MAPS], later: [] };
    if (/^\/api\/references\/(cables|wire-gauges)(\/|$)/.test(path)) return TOUCHED.cables;
    if (path === "/api/references/tech-operations") return creatingIn && TOUCHED[creatingIn];
    const [, id] = /^\/api\/references\/tech-operations\/([^/?]+)(?:\/(?:archive|unarchive))?$/.exec(path) ?? [];
    const table = id ? tableOf.get(id) : undefined;
    return table ? TOUCHED[table] : null;
  }
  const stopWatching = onVisitCleared((path) => {
    // Only the base's own writes (references, techcards) — a write on another screen's API does not re-read the base; the
    // tabs ask again for themselves.
    if (!/^\/api\/(references|techcards)\//.test(path)) { kept.clear(); return; }
    const change = touched(path);
    const stale = change ? new Set([...change.now, ...change.later]) : new Set(lists.keys());
    for (const key of stale) kept.delete(key);
    if (!change) tableOf.clear(); // a row may have moved to another table
    for (const key of change?.later ?? []) if (!change?.now.includes(key)) later.add(key);
    for (const key of change?.now ?? lists.keys()) wanted.add(key);
    // api.ts forgot every read: the untouched ones are put back
    for (const [key, promise] of kept) void visitRead(key, () => promise).catch(() => undefined);
    clearTimeout(timer);
    if (wanted.size) timer = setTimeout(() => { const paths = [...wanted]; wanted.clear(); ask(paths); }, REREAD_MS);
  });

  pump();
  return {
    ready,
    creating: (table) => { creatingIn = table; },
    warm: () => ask([...later]),
    stop: () => { stopped = true; queue.length = 0; clearTimeout(timer); stopWatching(); settle(); },
  };
}
