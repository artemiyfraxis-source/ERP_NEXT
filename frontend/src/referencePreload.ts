import { referencesApi, techcardsApi, type TechOperationTab } from "./api";
import { EQUIPMENT_TABS } from "./referenceTabs";

/* «База данных» opens with the whole base loaded (owner 08.12.2026: «когда я открыл окно, вся база прогрузилась, чтобы
   не ловить подгрузки по ходу»). Every request goes through the same `referencesApi` / `techcardsApi` calls the tabs use
   (they are visit reads, api.ts `visitRead`), so a tab's own request is the same promise, not a second download. */

export type ReferenceAccess = { refs: boolean; templates: boolean; measuring: boolean };

// БД.ОБ tabs except the instrument registry (its own endpoint), the contact bases, mat (all the material tabs), the
// coax cables the connectors' D1–D3 come from, and БД.ОП (the equipment cards' operations).
const TECH_LISTS: TechOperationTab[] = [
  ...(Object.keys(EQUIPMENT_TABS) as TechOperationTab[]).filter((tab) => tab !== "ob_measuring"),
  "op", "ter", "lug", "coax", "kab_coax", "mat", "cov", "heat_shrink",
];

/** The reads that make the base ready, for what this user may see. */
export function referenceBaseReads(access: ReferenceAccess): Array<() => Promise<unknown>> {
  const reads: Array<() => Promise<unknown>> = [];
  if (access.refs) {
    reads.push(
      () => referencesApi.maps(),
      () => referencesApi.bases(),
      () => referencesApi.cables(),
      () => referencesApi.coverings("cov"),
      () => referencesApi.coverings("heat_shrink"),
      () => referencesApi.techOperations("ob", "", 5000, true),
      () => referencesApi.crimpCodes(),
      () => referencesApi.crimpTargets(),
      () => referencesApi.equipmentModels(),
      () => referencesApi.equipmentLinksReport(),
      () => referencesApi.equipmentShown(),
      () => referencesApi.equipmentSetupBy(),
      // the connector series are read below, with the templates' right only (REF-22: without it — 403 on every open)
      ...TECH_LISTS.map((tab) => () => referencesApi.techOperations(tab, "", 5000)),
      () => referencesApi.techOperations("op", "", 5000, false, true),
    );
  }
  if (access.refs || access.measuring) reads.push(() => referencesApi.instruments());
  // The list the tab shows (no archive) and the whole library the generator and the route view read (with the archive).
  if (access.templates) reads.push(() => techcardsApi.templates(), () => techcardsApi.templates(true), () => techcardsApi.connectorFamilies(), () => techcardsApi.connectorSeries());
  return reads;
}

// At most this many reads at a time: ~35 lists at once made the open tab's own list wait ~10 s on prod (08.12.2026).
const PRELOAD_PARALLEL = 3;

/** Reads the base a few lists at a time, so the open tab's own list is not stuck behind the rest; resolves when every
 *  read has settled (a failed list is asked again by its tab). */
export async function preloadReferenceBase(access: ReferenceAccess): Promise<void> {
  const queue = referenceBaseReads(access);
  const worker = async () => {
    for (let read = queue.shift(); read; read = queue.shift()) await read().catch(() => undefined);
  };
  await Promise.all(Array.from({ length: PRELOAD_PARALLEL }, worker));
}
