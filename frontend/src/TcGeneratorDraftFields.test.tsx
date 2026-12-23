import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { TcGenerator } from "./TcGenerator";
import type { KitsetBom, ProjectTechcard } from "./api";
import { genSnapshot } from "./genBuildState";
import { formConfig } from "./genConfigRestore";
import { emptyManual } from "./manualLogic";
import { addEndpoint, complexByHand, initState, switchGenTab, updateEndpoint, type GenData, type GenState } from "./tcGenLogic";
import { buildMark, draftKey } from "./useGeneratorDraft";

/*
 * «Сам» форма пишет тем, что убирает поле. Черновик поверх выданной карты дополнялся засевом — и «Ветви — на стороне: сам» с другого компьютера открывались
 * стороной карты: рукав молча переезжал. Карта выдуманная: оплётка на ветви, сторона ветвей выбрана технологом (Б), сам генератор взял бы А.
 */
const kit: KitsetBom = { project: "P-1", index: "КБ1", name: "Жгут опытный", run: "10", part_qty: "10", calc_source: "", calc_ops: [], components: [
  { id: "red", type: "Провод", name: "МГТФ 0,2 красный", art: "МГТФ 0,2 красный", kd: "", qty: 0.3 }, { id: "black", type: "Провод", name: "МГТФ 0,2 черный", art: "МГТФ 0,2 черный", kd: "", qty: 0.3 },
  { id: "hub", type: "Соед", name: "Колодка К-2", art: "Колодка К-2", kd: "", qty: 1 }, { id: "plug", type: "Соед", name: "Вилка В-4", art: "Вилка В-4", kd: "", qty: 1 },
  { id: "pin", type: "Терминал", name: "КТ-01", art: "КТ-01", kd: "", qty: 4 }, { id: "net", type: "Др", name: "Оплётка ОП-3", art: "Оплётка ОП-3", kd: "", qty: 0.3 },
] };
const D: GenData = { components: kit.components.map((c) => ({ id: c.id, type: c.type || "", name: c.name || "", art: c.art || "", kd: "", qty: c.qty })),
  assemblyInfo: { "Индекс": "КБ1", "Наименование": kit.name, "Кол-во": "10" }, projectNo: "P-1", itemIndex: "КБ1", partQty: 10, templates: [], ops: [], terRecords: [], coaxRecords: [], wireDia: null, coaxCableDia: null, calcOps: [] };
function harness(patch: Partial<GenState> = {}): GenState {
  let S = addEndpoint(addEndpoint({ ...complexByHand(switchGenTab(initState(D), "complex")), endpoints: [], nextEndpointId: 1 }, "A"), "B");
  S = { ...S, genRules: 7, endLetters: "АБ", advancedLength: true, wires: ["red", "black"].map((compId, idx) => ({ idx, compId, length: 300, qty: 1 })), nextWireIdx: 2, mark: false, markRows: [],
    wrap: { enabled: true, slots: S.wrap.slots.map((slot, i) => (i ? { ...slot, mat: "" } : { mat: "net", kind: "braid" as const, len: "120" })) } };
  S = updateEndpoint(D, updateEndpoint(D, S, S.endpoints[0].id, { connId: "hub", termId: "pin", termAuto: false, label: "X1" }), S.endpoints[1].id, { connId: "plug", termId: "pin", termAuto: false, label: "X5" });
  return { ...S, ...patch };
}
const issued = (build_config: Record<string, unknown>): ProjectTechcard => ({ id: "40000000-0000-0000-0000-000000000061", version: 3, project: "P-1", item_index: "КБ1", product_name: kit.name, source_calculation: "", deadline: null,
  status: "Выдана", revision: 2, manual_operation_keys: [], document: { kit: {}, operations: [], warnings: [], build_config: JSON.parse(JSON.stringify(build_config)) },
  created_at: "2026-10-05T10:00:00+03:00", updated_at: "2026-10-05T10:00:00+03:00", issued_at: "2026-10-05T10:00:00+03:00" } as unknown as ProjectTechcard);
/** Карта выдана без снимка формы; со снимком — `saved`. */
const CARD = issued(formConfig(D, harness({ branchSide: "B" }))!), SAVED = issued({ ...formConfig(D, harness({ branchSide: "B" }))!, gen_state: genSnapshot(D.components, harness({ branchSide: "B" }), {}, {}) });
const KEY = draftKey("u1", "P-1", "КБ1");

type Draft = { project: string; item_index: string; payload: Record<string, unknown>; build_fingerprint: string; version: number; created_at: string; updated_at: string };
let server: Draft | null = null;
/** Ответ сервера о черновике ждёт, пока тест его не отпустит; null — приходит сразу. */
let hold: Promise<void> | null = null;
/** Черновик, который лежит на сервере: `S` — форма, набранная на другом компьютере. */
const put = (S: GenState, version: number, extra: Record<string, unknown> = {}, card = CARD): Draft => ({ project: "P-1", item_index: "КБ1", payload: JSON.parse(JSON.stringify({ S, manual: emptyManual(), terEdits: {}, coaxAdd: {}, accepted: {}, ...extra })),
  build_fingerprint: buildMark(card.document as Record<string, unknown>), version, created_at: "2099-01-01T10:00:00Z", updated_at: "2099-01-01T10:00:00Z" });

beforeEach(() => {
  server = null; hold = null;
  const now = Date.now();
  vi.spyOn(Date, "now").mockReturnValue(now); // подгонка формы ограничена и временем: часы стоят
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const path = String(input), method = init?.method ?? "GET";
    let body: unknown = { metadata: null, columns: [], records: [], items: [], cards: [] };
    if (path.startsWith("/api/references/technology/resolve-terminal")) body = { applicator: "", crimp_height: "", pull_force: "", by_section: [] };
    if (path.includes("/generator-draft")) {
      if (method === "PUT") { const sent = JSON.parse(String(init!.body)); server = { ...put(harness(), 0), ...sent, version: (server?.version ?? 0) + 1 }; body = server; }
      else if (method === "DELETE") { server = null; body = { deleted: true }; } else { await hold; body = { draft: server }; }
    }
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  });
});
afterEach(() => { vi.restoreAllMocks(); window.localStorage.clear(); });

const openCard = (card = CARD) => render(<TcGenerator card={card} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kit} userId="u1" />);
const side = () => screen.findByLabelText("Ветви — на стороне");
/** Куда генератор надевает оплётку: обозначение разъёма в названии операции. */
const sleeve = () => waitFor(() => screen.getAllByText(/^Надеть оплётку X\d/)[0].textContent!.slice(0, 17));

it("the card itself opens with the side the technologist chose, and the sleeve is there", async () => {
  openCard();
  expect(await side()).toHaveValue("B");
  expect(await sleeve()).toBe("Надеть оплётку X5");
});

it.each([["saved before the draft named its missing fields", {}], ["saved now", { unset: ["S.branchSide"] }]])(
  "a draft from the server without the side (%s) stays «сам»: the sleeve does not move", async (_name, extra) => {
    server = put(harness(), 3, extra);
    openCard();
    await waitFor(async () => expect(await side()).toHaveValue(""));
    expect(await sleeve()).toBe("Надеть оплётку X1");
    // «Отбросить» возвращает форму карты — со стороной карты.
    fireEvent.click(await screen.findByRole("button", { name: "Отбросить" }));
    await waitFor(async () => expect(await side()).toHaveValue("B"));
  });

it("«сам» chosen here opens as «сам» on another computer", async () => {
  const first = openCard();
  fireEvent.change(await side(), { target: { value: "" } });
  expect(await sleeve()).toBe("Надеть оплётку X1");
  first.unmount();
  await waitFor(() => expect(server?.version).toBe(1));
  expect(server!.payload.S).not.toHaveProperty("branchSide");
  expect(server!.payload.unset).toContain("S.branchSide");
  window.localStorage.clear();
  openCard();
  await waitFor(async () => expect(await side()).toHaveValue(""));
  expect(await sleeve()).toBe("Надеть оплётку X1");
});

it("a draft of this computer, then a newer one from the server: neither takes the side of the card", async () => {
  // Свой черновик — сторона А; пока форма карты подбиралась под ним, пришёл более новый, уже без стороны.
  const built = buildMark(CARD.document as Record<string, unknown>);
  window.localStorage.setItem(KEY, JSON.stringify({ v: 1, rev: 1, savedAt: "2026-12-20T10:00:00Z", built, server: 1, synced: true, value: put(harness({ branchSide: "A" }), 1).payload }));
  server = put(harness(), 2);
  let answer = () => { /* отпустит ответ сервера */ };
  hold = new Promise<void>((resolve) => { answer = resolve; });
  openCard();
  expect(await side()).toHaveValue("A");
  answer();
  await waitFor(async () => expect(await side()).toHaveValue(""));
  expect(await sleeve()).toBe("Надеть оплётку X1");
});

it("a card with a saved form: neither does a draft made before the fields were named take the side of the card", async () => {
  server = put(harness(), 3, {}, SAVED);
  openCard(SAVED);
  await waitFor(async () => expect(await side()).toHaveValue(""));
  expect(await sleeve()).toBe("Надеть оплётку X1");
});

it("a card with a saved form: «сам» survives leaving and coming back", async () => {
  const first = openCard(SAVED);
  expect(await side()).toHaveValue("B");
  fireEvent.change(await side(), { target: { value: "" } });
  first.unmount();
  openCard(SAVED);
  expect(await side()).toHaveValue("");
  expect(await sleeve()).toBe("Надеть оплётку X1");
});
