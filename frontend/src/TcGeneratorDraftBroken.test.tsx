import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { TcGenerator } from "./TcGenerator";
import type { KitsetBom, ProjectTechcard } from "./api";
import { buildMark, draftKey } from "./useGeneratorDraft";
import { pressBuild } from "./test/pressBuild";

/* Владелец 10.10: «ввёл данные и переключился — всё слетело». Переход на другую вкладку карточки размонтирует генератор;
   введённое возвращается при следующем открытии, «Создать» черновик убирает. */

const card: ProjectTechcard = {
  id: "40000000-0000-0000-0000-000000000021", version: 1, project: "P-21", item_index: "КБ3", product_name: "Жгут XHP 150мм",
  source_calculation: "", deadline: null, status: "Черновик", revision: 0, document: null, manual_operation_keys: [],
  created_at: "2026-10-10T10:00:00+03:00", updated_at: "2026-10-10T10:00:00+03:00", issued_at: null,
};
const kit: KitsetBom = {
  project: "P-21", index: "КБ3", name: "Жгут XHP 150мм", run: "1", part_qty: "1", calc_source: "", calc_ops: [],
  components: [
    { id: "kit-0", kd: "", type: "Провод", name: "МГТФ 0,12", art: "МГТФ 0,12", qty: 0.3 },
    { id: "kit-1", kd: "", type: "Терминал", name: "Контакт XH", art: "SXH-001T-P0.6", qty: 4 },
    { id: "kit-2", kd: "", type: "Соед", name: "Колодка XH 2", art: "XHP-2", qty: 2 },
  ],
};
const KEY = draftKey("user-1", "P-21", "КБ3");

function json(body: unknown) {
  return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
}

// Черновик на сервере (владелец 11.10): один на позицию, версия +1 на запись.
let serverDraft: Record<string, unknown> | null = null;

function generatorDraft(init?: RequestInit) {
  const method = init?.method ?? "GET";
  if (method === "PUT") {
    const body = JSON.parse(String(init?.body));
    const version = Number(serverDraft?.version ?? 0);
    if (serverDraft && version !== body.base_version) return new Response(JSON.stringify({ detail: { message: "Черновик изменён в другом месте" } }), { status: 409 });
    const now = new Date().toISOString();
    serverDraft = { project: "P-21", item_index: "КБ3", payload: body.payload, build_fingerprint: body.build_fingerprint, version: version + 1, created_at: now, updated_at: now };
    return json(serverDraft);
  }
  if (method === "DELETE") { const deleted = !!serverDraft; serverDraft = null; return json({ deleted }); }
  return json({ draft: serverDraft });
}

beforeEach(() => {
  window.localStorage.clear();
  serverDraft = null;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input);
    if (path.startsWith("/api/techcards/generator-draft?project=P-21&item_index=")) return generatorDraft(init);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: [
      { id: "cut", code: "CUT_WIRE_auto", side: "", title: "CUT_WIRE_auto | Резка", name: "Резка", category: "Резка", steps: 1, tooling: 1 },
      { id: "prsA", code: "PRS", side: "A", title: "PRS_TERMINAL | Опрессовка терминалов (А)", name: "", category: "Опрессовка терминалов", steps: 1, tooling: 1 },
    ] });
    if (path.includes("/assembly/drafts")) return json({ items: [] });
    if (path === "/api/references/technology/resolve-terminal") return json({ applicator: "", crimp_height: "", pull_force: "", by_section: [] });
    return json({ metadata: null, columns: [], records: [] });
  });
});
afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });


/* e4 (17.12, 389К.3): черновик формы старого или битого формата в браузере ронял весь раздел «Генератор»
   («ERP: раздел не открылся — TypeError … reading 'map'»). Черновик проверяется и отбрасывается с короткой строкой,
   форма открывается по составу. */
const stored = (value: unknown) => window.localStorage.setItem(KEY, JSON.stringify({ v: 1, rev: 3, savedAt: "2026-12-17T10:00:00Z", built: buildMark(null), value, synced: true, server: 0 }));
const open = () => render(<TcGenerator card={card} kit={kit} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} userId="user-1" />);

it.each([
  ["снимок сборки вместо черновика (без manual)", { v: 1, kit: [], S: { tab: "inter", wires: [{ idx: 0 }], endpoints: [{ id: "a1" }] }, terEdits: {}, coaxAdd: {} }],
  ["manual: null", { S: { tab: "inter" }, manual: null }],
  ["провода не списком", { S: { tab: "inter", wires: "x", endpoints: [] } }],
  ["разъём без полей", { S: { tab: "complex", endpoints: [{}], wires: [] } }],
  ["ручная сборка без списков", { S: { tab: "manual" }, manual: { ops: null } }],
])("opens the form and drops a broken local draft: %s", async (_name, value) => {
  stored(value);
  open();
  await screen.findByRole("tab", { name: "Межплатная", selected: true });
  expect(await screen.findByText(/Черновик формы .*отброшен/)).toBeInTheDocument();
  expect(window.localStorage.getItem(KEY)).toBeNull();
});

it("drops a broken draft that comes from the server and keeps the opened form", async () => {
  serverDraft = { project: "P-21", item_index: "КБ3", payload: { S: { tab: "inter", wires: "x" } }, build_fingerprint: buildMark(null), version: 4,
    created_at: "2026-12-17T10:00:00Z", updated_at: "2026-12-17T10:00:00Z" };
  open();
  await screen.findByRole("tab", { name: "Межплатная", selected: true });
  expect(await screen.findByText(/Черновик формы .*отброшен/)).toBeInTheDocument();
  await waitFor(() => expect(serverDraft).toBeNull());
});
