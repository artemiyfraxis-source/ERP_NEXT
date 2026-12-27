import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { ReferencesPage } from "./ReferencesPage";
import type { Principal } from "./api";
import type { DbTab } from "./referenceTabs";
import { openDbTab } from "./test/dbTabs";

/* «База данных» opens on its tab (28.12.2026): the lists the tab draws from are asked for first and alone, the other thirty
   after them. Beside the tab's own list: the tab counts («bases») and the shared column sets, a few hundred bytes each. */

const admin: Principal = {
  user: { id: "10000000-0000-0000-0000-000000000001", email: "admin@example.test", name: "Администратор", department: "ERP" },
  roles: ["admin"], access_level: "admin", permissions: { erpref: "edit", erptctpl: "edit", procurement: "edit" },
};
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });

/** Every list of the base; the answers to the paths of `hold` wait for `letGo`. */
function serve(hold: string[]) {
  const db = { asked: [] as string[], hold, held: [] as Array<() => void> };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input).replace("/api/", "");
    db.asked.push(path);
    const answer = () => {
      if (path === "references/cables") return json({ columns: ["Марка"], counts: { coax: 0, wire: 0, multi: 0, lan: 0 }, rows: [], gauges: [] });
      if (path.startsWith("references/coverings?")) return json({ rows: [], titles: {}, kinds: {} });
      if (path === "references/maps") return json({ suppliers: [{ key: "a.ru", value: "А" }], countries: [], gost_awg: [], can_edit: { suppliers: true } });
      if (path === "references/instruments") return json({ instruments: [], count: 0, quantity: 0, custom_columns: [] });
      if (/tab=ter&/.test(path)) return json({ metadata: null, columns: ["Series"], records: [{ id: "t1", tab: "ter", display_text: "t1", source_sheet: "", fields: { Series: "EHR" } }] });
      return json({ metadata: null, bases: [], views: {}, records: [], items: [], series: [], match: null, series_count: 0, owners: {}, by_code: {}, models: [], screen_groups: [], ids: [], technician_ids: [] });
    };
    if (db.hold.includes(path)) return new Promise<Response>((resolve) => { db.held.push(() => resolve(answer())); });
    return answer();
  });
  return db;
}
const letGo = (db: ReturnType<typeof serve>) => act(async () => { db.hold = []; db.held.splice(0).forEach((answer) => answer()); });
const pause = (ms: number) => act(() => new Promise<void>((resolve) => { setTimeout(resolve, ms); }));
const loaded = () => waitFor(() => expect(screen.queryByText("Загрузка базы…")).toBeNull());
afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); window.history.replaceState({}, "", "/"); });

const LIST = (tab: string) => `references/tech-operations?tab=${tab}&limit=5000`;
const FAMILY = `${LIST("ob")}&family=true`;
const CABLES = "references/cables";
const SHARED = ["references/bases", "references/column-views"];

it.each([
  ["cab_wire", [CABLES]], ["cab_multi", [CABLES]], ["gauges", [CABLES]],
  ["ter", [LIST("ter")]], ["lug", [LIST("lug")]], ["mat_use", [LIST("mat")]],
  ["coax", [LIST("coax"), LIST("kab_coax"), CABLES]],
  ["ob", [LIST("ob"), FAMILY]], ["ob_dies", [LIST("ob_dies"), FAMILY]],
  ["cov", ["references/coverings?tab=cov", LIST("cov")]], ["heat_shrink", ["references/coverings?tab=heat_shrink", LIST("heat_shrink")]],
  ["ob_measuring", ["references/instruments"]], ["suppliers", ["references/maps"]],
] as Array<[DbTab, string[]]>)("«%s»: before its own lists answer nothing else of the base is asked for; then all of it, once", async (tab, own) => {
  const db = serve(own);
  render(<ReferencesPage principal={admin} initialTab={tab} />);
  await pause(80);
  expect([...db.asked].sort()).toEqual([...SHARED, ...own].sort());
  await letGo(db);
  await loaded();
  await pause(30);
  for (const path of [LIST("ter"), LIST("lug"), LIST("mat"), CABLES, FAMILY, "references/maps", "references/instruments", "techcards/connector-series"]) expect(db.asked, path).toContain(path);
  const counts = new Map<string, number>();
  for (const path of db.asked) counts.set(path, (counts.get(path) ?? 0) + 1);
  expect([...counts].filter(([, count]) => count > 1)).toEqual([]);
});

it("a tab opened while the first one is still being read does not wait for it", async () => {
  const db = serve([CABLES]);
  render(<ReferencesPage principal={admin} initialTab="cab_wire" />);
  await pause(50);
  openDbTab(/^Терминалы/);
  expect(await screen.findByRole("button", { name: /EHR/ })).toBeInTheDocument();
  await waitFor(() => expect(db.asked).toContain(LIST("lug"))); // the rest of the base goes on beside it
  await letGo(db);
  await loaded();
});

it("a first list that fails lets the rest of the base go", async () => {
  const db = serve([]);
  const answer = vi.mocked(globalThis.fetch).getMockImplementation()!;
  vi.mocked(globalThis.fetch).mockImplementation(async (input, init) => String(input).endsWith(LIST("ter"))
    ? new Response(JSON.stringify({ detail: "База занята" }), { status: 503, headers: { "Content-Type": "application/json" } }) : answer(input, init));
  render(<ReferencesPage principal={admin} initialTab="ter" />);
  expect(await screen.findByRole("button", { name: "Повторить" })).toBeInTheDocument();
  await loaded();
  expect(db.asked).toContain(CABLES);
});

it("the section left before its first list came asks for nothing more", async () => {
  const db = serve([CABLES]);
  const view = render(<ReferencesPage principal={admin} initialTab="cab_wire" />);
  await pause(50);
  view.unmount();
  const asked = db.asked.length;
  await letGo(db);
  await pause(50);
  expect(db.asked).toHaveLength(asked);
});
