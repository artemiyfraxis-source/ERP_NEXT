import type { ReferenceMaps, ReferencePair } from "./api";
import type { MapTab } from "./referenceTabs";

/* «Соответствия» on the screen: the rows of two people put together, the rows that cannot be saved, the count of edits.
   The maps are saved whole; the server refuses (409) a save over rows somebody changed since they were loaded. */

export const MAP_TABS: Record<MapTab, { title: string; keyLabel: string; valueLabel: string }> = {
  suppliers: { title: "Домен → поставщик", keyLabel: "Домен или ссылка", valueLabel: "Поставщик" },
  countries: { title: "Изготовитель → страна", keyLabel: "Изготовитель", valueLabel: "Страна" },
};
const MAPS: MapTab[] = ["suppliers", "countries"];

/** Ключ карты, как его сравнивает сервер (`normalized_supplier_key` / `normalized_manufacturer_key`): домен без www и пути,
 *  иначе слово как есть — без регистра и лишних пробелов. */
export function mapKey(tab: MapTab, key: string): string {
  const text = key.trim().toLowerCase();
  if (tab !== "suppliers") return text.split(/\s+/).filter(Boolean).join(" ");
  const host = (text.match(/^[a-z][a-z0-9+.-]*:\/\/([^/?#]+)/)?.[1] ?? text.split("/")[0]);
  return !host.includes(" ") && host.includes(".") ? host.replace(/^www\./, "") : text;
}

/** REF-16: строки карты, чей ключ повторяет ключ другой строки → ключ, как его ввели в первой. */
export function repeatedMapKeys(tab: MapTab, rows: ReferencePair[]): Map<number, string> {
  const first = new Map<string, number>();
  const repeated = new Map<number, string>();
  rows.forEach((row, index) => {
    const key = mapKey(tab, row.key);
    if (!key) return;
    const at = first.get(key);
    if (at === undefined) { first.set(key, index); return; }
    repeated.set(at, rows[at].key.trim());
    repeated.set(index, rows[at].key.trim());
  });
  return repeated;
}

/** REF-W16: a row with one of its two cells empty — the server refuses it by name, so does the screen. */
export const halfFilled = (row: ReferencePair) => Boolean(row.key.trim()) !== Boolean(row.value.trim());

/** The half-filled rows of every map in words: «Домен → поставщик», строка «nokey.ru»: не заполнено «Поставщик». */
export function halfFilledWords(maps: ReferenceMaps): string[] {
  return MAPS.flatMap((tab) => maps[tab].filter(halfFilled).map((row) => {
    const { title, keyLabel, valueLabel } = MAP_TABS[tab];
    return `«${title}», строка «${(row.key || row.value).trim()}»: не заполнено «${row.key.trim() ? valueLabel : keyLabel}»`;
  }));
}

export function savedMapsOf(saved: string): ReferenceMaps {
  try { return { suppliers: [], countries: [], gost_awg: [], ...(JSON.parse(saved) as Partial<ReferenceMaps>) }; } catch { return { suppliers: [], countries: [], gost_awg: [] }; }
}

const same = (a: ReferencePair | undefined, b: ReferencePair | undefined) => a?.key === b?.key && a?.value === b?.value;
const byKey = (tab: MapTab, rows: ReferencePair[]) => new Map(rows.filter((row) => mapKey(tab, row.key)).map((row) => [mapKey(tab, row.key), row]));

/** Rows of the maps that differ from the saved ones (a changed, added or removed row is one edit; a renamed key too). */
export function mapChanges(before: ReferenceMaps, now: ReferenceMaps): number {
  return MAPS.reduce((sum, tab) => {
    const was = byKey(tab, before[tab]);
    const is = byKey(tab, now[tab]);
    const changed = [...is].filter(([key, row]) => was.has(key) && !same(was.get(key), row)).length;
    const added = [...is.keys()].filter((key) => !was.has(key)).length;
    const removed = [...was.keys()].filter((key) => !is.has(key)).length;
    const unnamed = Math.abs(now[tab].filter((row) => !mapKey(tab, row.key)).length - before[tab].filter((row) => !mapKey(tab, row.key)).length);
    return sum + changed + Math.max(added, removed) + unnamed;
  }, 0);
}

export interface MapClash { tab: MapTab; key: string; theirs: string | null; mine: string | null }

/** The edits made here (`base` → `mine`) laid over the rows stored now (`fresh`): nobody's row is lost. `clashes` — the
 *  rows both changed, each to something else: here stands the edit made here, the other value is named beside. */
export function mergeMaps(base: ReferenceMaps, mine: ReferenceMaps, fresh: ReferenceMaps): { maps: ReferenceMaps; clashes: MapClash[] } {
  const clashes: MapClash[] = [];
  const maps = { ...fresh };
  for (const tab of MAPS) {
    const was = byKey(tab, base[tab]);
    const own = byKey(tab, mine[tab]);
    const now = byKey(tab, fresh[tab]);
    const clash = (key: string) => {
      const theirs = now.get(key);
      const ours = own.get(key);
      if (same(was.get(key), theirs) || theirs?.value.trim() === ours?.value.trim()) return;
      clashes.push({ tab, key: (ours ?? theirs ?? was.get(key))?.key ?? key, theirs: theirs?.value ?? null, mine: ours?.value ?? null });
    };
    const rows = fresh[tab].flatMap((row) => {
      const key = mapKey(tab, row.key);
      if (!was.has(key) && !own.has(key)) return [row]; // added by somebody else
      const ours = own.get(key);
      if (same(was.get(key), ours)) return [row]; // not edited here
      clash(key);
      return ours ? [ours] : []; // edited, or removed here
    });
    for (const row of mine[tab]) {
      const key = mapKey(tab, row.key);
      if (key && now.has(key)) continue;
      if (key && was.has(key)) { // removed by somebody else: comes back only if it was edited here
        if (same(was.get(key), row)) continue;
        clash(key);
      }
      rows.push(row); // added here, or not filled in yet
    }
    // a key typed twice here stays twice: the repeated row is marked and waits for the person
    const twice = [...repeatedMapKeys(tab, mine[tab]).keys()].map((index) => mine[tab][index]).filter((row) => !rows.includes(row));
    maps[tab] = [...rows, ...twice.filter((row) => !rows.some((item) => same(item, row)))];
  }
  return { maps, clashes };
}
