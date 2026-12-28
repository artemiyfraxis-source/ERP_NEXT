// Эталон «выданный документ рисуется как на main» для букв концов ЭТК (#1570, план ETK end letters, 22.12.2026).
// Всё, что лист ЭТК и его печати показывают по документу без `endLetters`, — строками; etkMainReference.test.ts сверяет их
// sha256 с test/etkMainReference.json.
// Файл импортирует ТОЛЬКО модули, что есть на main, и зовёт их с сигнатурами main (лишние аргументы ветки — через
// приведение к `(...args: unknown[])`): он и etkMainReference.test.ts работают без правок и на main, и на ветке.
// Переснять эталон: скопировать этот файл и frontend/src/etkMainReference.test.ts в чистую копию origin/main <sha>
// (`git worktree add <папка> origin/main`), там `cd frontend && ETK_REF_WRITE=src/test/etkMainReference.json npx vitest run
// src/etkMainReference.test.ts`, перенести получившийся json сюда и закоммитить. Эталон с ветки не снимать.
// Документы — фикстуры, которые уже читают тесты ЭТК, и данные существующих тестов (источник — у каждого).
import { createElement } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { vi } from "vitest";
import type { EtkRoute, Principal, ProjectTechcard } from "../api";
import { EtkOperationStation } from "../EtkOperationStation";
import { wireMapModel } from "../EtkHarnessE4";
import { EtkSheet } from "../ProjectEtk";
import { etkTocGroups } from "../EtkSheetShell";
import { etkContactSpecs, etkDocumentConnectionRows, etkDrawHarness, etkFigure, etkParams, etkTubePlacementRows, type EtkTopologyData } from "../etkDraw";
import { etkPfArt } from "../etkPfArt";
import { etkPrintPages } from "../etkPrint";
import { etkStationDocumentHtml } from "../etkPrintStation";
import { etkPfGroups, etkRouteOf, type EtkPfOperation } from "../etkRoute";
import { etkSheetModeKey } from "../etkSheetMode";
import { etkShortSteps } from "../etkSheetModel";
import { etkHeadChips, etkStationNumbers } from "../etkStationData";
import { opsTubeLong } from "../etkFigOpsFixtures";
import { buildPrintDocumentHtml } from "../print";
import { buildTdKitHtml } from "../tdPrintSheets";
import type { TdPrintModel } from "../tdTypes";
import coaxFixture from "../__fixtures__/coaxSerialEtk.json";
import stripPrograms from "../__fixtures__/coaxStripPrograms.json";
import smaFixture from "../fixtures/coaxSmaRg316Rev1.json";
import wireFixture from "../fixtures/ds1071OpenEndKb2.json";
import harnessFixture from "./etk713k4Built.json";

export type Row = Record<string, unknown>;

/** Час, на который заморожены часы: «напечатано …» печати листов операций и прочие даты печати. Полдень UTC — тот же день
 *  в любом часовом поясе машины. */
export const ETK_REF_NOW = "2026-12-01T12:00:00Z";

export function freezeClock(): void {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(new Date(ETK_REF_NOW));
}

export function thawClock(): void {
  vi.useRealTimers();
}

const docOf = (fixture: unknown) => (((fixture as Row).document ?? fixture) as Row);
const ops = (doc: Row) => (Array.isArray(doc.operations) ? doc.operations as Row[] : []);
// Вызовы с аргументом, которого у main нет: на main он не читается, на ветке — документ (буква конца).
const contactSpecs = etkContactSpecs as unknown as (...args: unknown[]) => string[];
const drawHarness = etkDrawHarness as unknown as (...args: unknown[]) => string;
const wireMap = wireMapModel as unknown as (...args: unknown[]) => unknown;

export const etkRefCard = (document: Row) => ({ id: "c1", version: 3, project: "999К.9", item_index: "КБ1", product_name: "Демо", status: "Выдана", revision: 2,
  issued_at: "2026-12-01T10:00:00", updated_at: "2026-12-01T10:00:00", document }) as unknown as ProjectTechcard;
const viewer: Principal = { user: { id: "u-view", email: "t@x.ru", name: "Сотрудник", department: "" }, roles: [], permissions: { techcards: "view" } } as Principal;
// Как технолог в ProjectEtkEdit.test.tsx: право правки — окно «Править операцию».
const technologist: Principal = { user: { id: "u-edit", email: "e@x.ru", name: "Орлова", department: "ТО" }, roles: ["tech_lead"], access_level: "tech_lead",
  permissions: { techcards: "edit", erptctpl: "edit" } } as unknown as Principal;

/* ── Документы ───────────────────────────────────────────────────────────────────────────────────────────────────── */

// Физическая схема (topologyVersion 1): данные etkComplexTopology.test.tsx `complex()` — участки, сростки, наконечники, трубки.
const end = (idx: number, side: "A" | "B", unit = 0) => ({ idx, unit, side });
const pin = (idx: number, side: "A" | "B", contact: number, epId = "connector-uuid") => ({ end: end(idx, side), kind: "pin", epId, pin: contact, conn: "XHP-4", label: "Х1" });
const splice = (idx: number, side: "A" | "B", id = "splice-uuid", label = "С1") => ({ end: end(idx, side), kind: "splice", spliceId: id, label });
const lug = (idx: number, side: "A" | "B", art: string) => ({ end: end(idx, side), kind: "lug", material: { art, name: `Наконечник ${art}` }, crimp: "lug" });
const segment = (idx: number, from: object, to: object, unit = 0) => ({ idx, unit, wire: "НВ4 красный", from, to });
const physical = (): Row => ({
  connections: [{ wire: "ПВ3", from: { end: "А1", conn: "XHP-2", label: "Вход", pin: 1 }, to: { end: "В1", conn: "PHR-2", label: "", pin: 2 } }],
  operations: [],
  build_config: {
    tab: "complex", topologyVersion: 1,
    wires: [{ idx: 7, art: "НВ4 красный", length: 200 }],
    pinout: { ends: [{ end: "А9", conn: "СТАРЫЙ", wires: [{ pos: 0, pins: "8" }] }] },
    physicalConnections: [
      segment(7, pin(7, "A", 1), splice(7, "B")),
      segment(11, splice(11, "A"), splice(11, "B", "splice-2", "С2")),
      segment(12, splice(12, "A", "splice-2", "С2"), pin(12, "B", 2)),
      segment(14, pin(14, "A", 3), pin(14, "B", 4)),
      segment(21, splice(21, "A"), lug(21, "B", "НК-1")),
      segment(22, lug(22, "A", "НК-2"), lug(22, "B", "НК-3")),
      { ...segment(23, { end: end(23, "A"), kind: "free" }, lug(23, "B", "НК-4")), shield: true },
    ],
    tubePlacements: [
      { id: "t1", material: { art: "ТТК 3/1", name: "Трубка" }, lengthMm: 15, count: 2, target: { kind: "branch", end: end(7, "B") }, phase: "preload" },
      { id: "t2", material: { art: "ТТК 6/2", name: "Трубка" }, lengthMm: 25, count: 1, target: { kind: "splice", spliceId: "splice-uuid" }, phase: "preload", preloadEnd: end(21, "A") },
      { id: "t3", material: { art: "ТТК 2/1", name: "Трубка" }, lengthMm: 8.5, count: 1, target: { kind: "cup", end: end(12, "B") }, phase: "afterJoin" },
    ],
  },
});

// Одна колодка на обеих сторонах без обозначений («Ф-4 (сторона В):4»): etkPinLinksEndpoint.test.tsx.
const twins = (): Row => {
  const wires = (pins: number[], name = "МГТФ 0,5") => [{ name, art: name, pins }];
  const connections = [1, 2, 3, 4].map((pinNo) => ({ wire: "МГТФ 0,5", from: { end: "А1", conn: "Ф-4", label: "", pin: pinNo }, to: { end: "В1", conn: "Ф-4", label: "", pin: 5 - pinNo } }));
  const a = { position: 1, type: "insTerm", side: "A", connector_article: "Ф-4", opKey: "insTermA1", fields: { wires: wires([1, 2, 3, 4]) } };
  return { connections, operations: [a, { ...a, position: 2, side: "B", opKey: "insTermB1" }] };
};

// Резка коаксиала с программой разделки и без неё (XYZ, HFM, Amphenol): __fixtures__/coaxStripPrograms.json.
const programs = (): Row => ({
  operations: (stripPrograms as Row[]).map((item, index) => ({ ...(item.operation as Row), position: index + 1 })),
  build_config: (stripPrograms as Row[])[0].config,
});

// Отдельные операции: трубка на ствол с отступами от разъёмов (opsTubeLong из etkFigOpsFixtures; отступы — как в
// tcGenSheets.test.ts, «trunkGap» { A: "400", B: "200" }), резка коаксиала под пайку со ступенями L1–L3 (etkCoaxBraid.test.ts),
// корпус и надевание деталей с прижимным экраном (etkDraw.test.ts: конец SMA RG316 с «прижим»), резка коакса HFM и Amphenol
// без программы разделки (etkDraw.test.ts «keeps … drawing bases explicit»; тот же конец и на стороне B — строка обеих сторон).
const single = (): Row => {
  const sma = ops(docOf(smaFixture));
  const housing = sma.find((operation) => operation.type === "coaxHousing" && operation.side === "B") as Row;
  const coaxEnd = (obj(housing.fields).coaxEnd ?? {}) as Row;
  const wire = { name: "РК 50-2-11", art: "РК 50-2-11", qty: 6, length: 500 };
  const operations: Row[] = [
    { ...opsTubeLong(), fields: { ...obj(opsTubeLong().fields), trunkGap: { A: "400", B: "200" } } },
    { type: "cutWireStrip", code: "CUT_COAX+2strip", fields: { wires: [wire], cutTolerance: "±5", strip: { a: true, lenA: "", b: true, lenB: "", braidA: "", coreA: "3", braidB: "", coreB: "3" } } },
    { ...housing, fields: { ...obj(housing.fields), coaxEnd: { ...coaxEnd, shield: "прижим" } } },
    { type: "coaxInsSleeve", fields: { coaxParts: { kind: "sleeve", name: "Втулка", count: 2, cable: "RG316", length: "", clampSides: ["А"],
      ends: [{ ...coaxEnd, side: "А", shield: "прижим" }, { ...coaxEnd, side: "В", shield: "обжим" }] } } },
    ...["HFM", "Amphenol"].map((dimensionOrder) => {
      const end = { connector: "test", l1: "2,7", l2: "1,0", l3: "8,5", dimensionOrder };
      return { type: "coaxCut", fields: { coax: end, coaxB: end } };
    }),
  ];
  return { operations: operations.map((operation, index) => ({ ...operation, position: index + 1 })) };
};

// Карта, которая о длине зачистки молчит: два провода, конец А обжимают следующей операцией, В свободный. У первого контакта в БД.ТЕР
// свой диапазон, у второго — одно число. На ней держатся допуски по умолчанию листа операции (etkStripTolerance.ts); данные выдуманы.
const silent = (): Row => {
  const wire = (name: string, length: number) => ({ name, art: name, length, qty: 1 });
  const red = wire("НВ4 0,5 красный", 216), blue = wire("НВ4 0,35 синий", 180);
  const cut = (own: Row, lenA: string, lenB: string): Row => ({ type: "cutWireStrip", code: "CUT_WIRE+2strip", title: "Резка с разделкой", components: [{ art: own.art, name: own.name, qty: 1, unit: "шт." }], semis: [],
    fields: { cutTolerance: "±3 мм", lengthKd: `${own.length} мм`, wires: [own], strip: { a: true, b: true, lenA, lenB } },
    card: { name: "Резка с разделкой", defects: "Надрез жилы", tooling: [{ name: "Штангенциркуль ШЦ-I ГОСТ 166-89" }], steps: [
      { kind: "Операция", text: "Отрезать и зачистить 2–3 пробных образца (тестовый рез).", tolerance: "±3 мм" },
      { kind: "Контроль", text: "Измерить длину зачистки сторон А и В штангенциркулем.", tolerance: "по КД" },
      { kind: "Контроль", text: "Контролировать исполнителем длину, зачистку через каждые 50 шт., после замены бухты и после регулировки ножей.", tolerance: "по КД" }] } });
  const press = (own: Row, art: string): Row => ({ type: "prsTerm", code: "PRS_TERMINAL_auto", side: "A", title: "Опрессовка контакта", components: [{ art, name: `Контакт ${art}`, qty: 1, unit: "шт." }], semis: [],
    fields: { wires: [own], crimpEnds: [{ ends: ["A"], art, wire: own.name, pullForce: "40", strip: "" }] },
    card: { name: "Опрессовка контакта", defects: "", tooling: [], steps: [{ kind: "Контроль", text: "Осмотреть обжим: проволоки не повреждены зачисткой.", tolerance: "Вылет жилы — по ДИ, не более 1,5 мм" }] } });
  const contact = (own: Row, strip: string) => ({ bySection: [{ section: "22 AWG", strip, wires: [own.name] }] });
  const operations = [cut(red, "3,2", "4"), press(red, "ДК-1"), cut(blue, "2,5", "6"), press(blue, "ДК-2")].map((operation, index) => ({ ...operation, position: index + 1 }) as Row);
  const norms = [null, contact(red, "3,00 - 3,50"), null, contact(blue, "2,5")];
  return { operations, build_config: { tab: "inter", ops: operations.map((operation, index) => ({ type: operation.type, side: operation.side, terminalNorm: norms[index] })) } };
};

// Жгут без распиновки и таблицы соединений: комплект ЭТК и «Карта эскизов» ТД печатают саму «Схему жгута» (etkDrawHarness), а не
// «Схему связей». Пучок А → Б идёт мимо сростков — середина его подписи приходится на их блок. Данные выдуманы.
const unpinned = (): Row => {
  const housing = { title: "Демо 2,5", art: "ДР-2", rows: 1, cols: 2, n: 2, kind: "grid", color: "#efe6cf", latch: "ramp", roof: { kind: "latch", at: "center", src: "демо" },
    cavity: "square", labels: null, grid: [[1, 2]], round: null, conf: "medium", note: "", pitch: 2.5 };
  const wires = ["НВ4 0,5 красный", "НВ4 0,5 черный"].map((name) => ({ name, art: name, qty: 1, length: 440 }));
  const operations: Row[] = [
    { type: "splice", code: "SPLICE_us", title: "Сросток С1", fields: { wires } },
    { type: "insTerm", side: "B", opKey: "insTermB1", connector_article: "ДР-2Б", title: "Монтаж в разъём Б", fields: { wires } },
  ].map((operation, index) => ({ ...operation, position: index + 1 }));
  return {
    kit: { project: "999К.9", index: "КБ1", name: "Жгут без распиновки", part_quantity: "10" }, operations,
    topology: {
      nodes: [{ id: "a", conn: "ДР-2А", side: "A", depth: 0, housing }, { id: "s", conn: "Сростки ×1", kind: "splice", side: "", depth: 1 }, { id: "b", conn: "ДР-2Б", side: "B", depth: 2, housing }],
      edges: [
        { from: "a", to: "s", wires: ["НВ4 0,5 красный", "НВ4 0,5 черный"], count: 10, length: 0 },
        { from: "a", to: "b", wires: ["НВ4 0,5 синий", "НВ4 0,5 белый"], count: 7, length: 440 },
        { from: "s", to: "b", wires: ["НВ4 0,5 красный"], count: 3, length: 150 },
      ],
    },
    route: { source: "derived", final: "f", edges: [{ from: "c", to: "f", per_unit: 1 }], blocks: [tocBlock("c", "Сросток С1", [1]), tocBlock("f", "Жгут без распиновки", [2], true)] },
  };
};

function obj(value: unknown): Row {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Row : {};
}

/** Документы эталона по именам (ключи etkMainReference.json). */
export function etkRefDocs(): Record<string, Row> {
  return {
    "713К.4": docOf(harnessFixture), "SMA RG316": docOf(smaFixture), "716К коаксиал": docOf(coaxFixture), "ds1071": docOf(wireFixture),
    "физическая схема": physical(), "одинаковые колодки": twins(), "программы разделки коакса": programs(), "отдельные операции": single(),
    "допуск зачистки": silent(), "жгут без распиновки": unpinned(),
  };
}

// Оглавление: одноимённые операции со стороной (EtkSheetShell.test.tsx); схема Э4 по топологии без распиновки (EtkHarnessE4.test.tsx).
const tocBlock = (key: string, name: string, list: number[], final = false) => ({ key, name, ops: list, final, components: [], outputs: 1, inputs: 0, minutes: 0, unit_minutes: 0, rolled_minutes: 0, rolled_ops: list.length });
export const ETK_REF_TOC_ROUTE: EtkRoute = { source: "derived", final: "b1", blocks: [tocBlock("b1", "Жгут", [1, 2], true)], edges: [] } as unknown as EtkRoute;
export const etkRefTocItems = (): Row[] => [{ position: 1, side: "A" }, { position: 2, side: "B" }, { position: 3, side: "A" }];
export const etkRefTocTitle = (item: Row) => (item.position === 3 ? "Резка" : "Пайка разъёма X1…X10 — TS-1");
export const ETK_REF_TOPOLOGY = {
  nodes: [
    { id: "a", conn: "Molex 39012140", side: "A", depth: 0, housing: { title: "Molex Mini-Fit Jr.", n: 14 } },
    { id: "b", conn: "Molex 39012141", side: "B", depth: 1, housing: { title: "Molex Mini-Fit Jr.", n: 14 } },
  ],
  edges: [{ from: "a", to: "b", wires: ["ПВАМ 1,5 белый", "ПВАМ 1,5 черный", "ПВАМ 1,5 белый"], count: 3, length: 264 }],
};

/* ── Виды ────────────────────────────────────────────────────────────────────────────────────────────────────────── */

/** Идентификаторы React (`useId`; у React 19.3 — `_r_1_`) зависят от порядка отрисовки в процессе — не часть вида листа. */
const plain = (html: string) => html.replace(/«r[0-9a-z]+»|:r[0-9a-z]+:|_r_[0-9a-z]+_/g, "«r»");

function tdModel(doc: Row): TdPrintModel {
  const person = (name: string, title = "") => ({ name, title });
  return {
    issue: {
      id: "i1", version: 1, project_card_id: "p", change_no: 0, status: "active", status_label: "действует", etk_revision: 2, current_etk_revision: 2,
      has_changes: false, sequence_no: 1, org_code: "ФРАК", method_code: "85", litera: "О1",
      designations: { vtd: "ФРАК.10185.00007", mk: "ФРАК.10185.00007 МК", ke: "ФРАК.10185.00007 КЭ", ok: "ФРАК.10185.00007 ОК", ok_tk: "ФРАК.60102.00007", vm: "ФРАК.10185.00007 ВМ", vo: "ФРАК.10185.00007 ВО" },
      signatories: { developer: person("Иванов И.И."), checker: person("Петров П.П."), normcontrol: person("Сидоров С.С."), approver: person("Козлов К.К.", "Главный инженер"), agreed_vp: person("", "") },
      notice_no: "", reason: "", workshop: "Цех электромонтажа", site: "ЦАР", created_at: "2026-10-20T10:00:00", created_by: "x", approved_at: null, annulled_at: null,
    },
    card: { ...etkRefCard(doc), td_ops: {} },
    sto_sections: {}, changes: [], sto: { designation: "СТО ФРАК-001-2026", revision: "2", title: "Типовые дефекты и критерии приёмки" },
  } as unknown as TdPrintModel;
}
export { tdModel as etkRefTdModel };

const quiet = () => vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
  new Response(JSON.stringify({ items: [], tasks: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));

function sheet(doc: Row, principal: Principal, extra: Row = {}): string {
  const { container, unmount } = render(createElement(EtkSheet, { card: etkRefCard(doc), principal, onChange: () => undefined, ...extra }));
  const html = plain(container.innerHTML);
  unmount();
  return html;
}

/** Все виды документа строками («вид номер-операции»): числа шапки и таблицы, параметры, шаги, рисунок, карточка операции у
 *  станка, лист «У станка» и «Полный по СТО», окно задания, окно «Править операцию» (операции с контактом), «Комплектующие»,
 *  схема жгута и Э4, таблицы физической схемы, рисунки ПФ, печать листов операций, печать комплекта, комплект ТД. */
export async function etkMainRenders(doc: Row): Promise<Record<string, string>> {
  const out: Record<string, string> = {};
  const own = ops(doc);
  own.forEach((operation, index) => {
    const at = index + 1;
    out[`chips ${at}`] = JSON.stringify(etkHeadChips(operation));
    out[`numbers ${at}`] = JSON.stringify(etkStationNumbers(operation));
    out[`params ${at}`] = JSON.stringify(etkParams(operation));
    out[`steps ${at}`] = JSON.stringify(etkShortSteps(operation));
    out[`figure ${at}`] = etkFigure(operation);
    const arts = [...new Set(((operation.components as Row[] | undefined) ?? []).map((row) => String(row.art ?? "")))];
    out[`specs ${at}`] = JSON.stringify(arts.map((art) => contactSpecs(obj(operation.fields), art, operation)));
    const { container, unmount } = render(createElement(EtkOperationStation, { operation, allOps: own, document: doc, number: at, total: own.length }));
    out[`station ${at}`] = plain(container.innerHTML);
    unmount();
  });
  const fetchSpy = quiet();
  try {
    window.localStorage.clear();
    out["sheet"] = sheet(doc, viewer);
    own.forEach((_operation, index) => { out[`sheet station ${index + 1}`] = sheet(doc, viewer, { focus: { position: index + 1 } }); });
    window.localStorage.setItem(etkSheetModeKey(viewer.user.id), "full");
    own.forEach((_operation, index) => { out[`sheet full ${index + 1}`] = sheet(doc, viewer, { focus: { position: index + 1 } }); });
    window.localStorage.clear();
    own.forEach((_operation, index) => { out[`sheet task ${index + 1}`] = sheet(doc, viewer, { task: true, taskId: "t1", focus: { position: index + 1 } }); });
    // Окно «Править операцию» — у операций, где «Комплектующие» несут строку контакта.
    for (const [index, operation] of own.entries()) {
      const arts = ((operation.components as Row[] | undefined) ?? []).map((row) => row.art);
      if (!arts.some((art) => contactSpecs(obj(operation.fields), art).length)) continue;
      const { container, unmount } = render(createElement(EtkSheet, { card: etkRefCard(doc), principal: technologist, focus: { position: index + 1 }, onChange: () => undefined }));
      fireEvent.click(screen.queryByRole("button", { name: "Править операцию" }) ?? await screen.findByRole("button", { name: "Править операцию" }));
      out[`edit ${index + 1}`] = plain(container.innerHTML);
      unmount();
    }
  } finally {
    window.localStorage.clear();
    fetchSpy.mockRestore();
  }
  out["harness"] = drawHarness(doc.topology as EtkTopologyData | undefined, {}, doc);
  out["wire map"] = JSON.stringify(wireMap(doc.connections, (doc.topology ?? null) as EtkTopologyData | null, {}, doc));
  out["connections"] = JSON.stringify(etkDocumentConnectionRows(doc));
  out["tubes"] = JSON.stringify(etkTubePlacementRows(doc));
  etkPfGroups(etkRouteOf(doc), own as unknown as EtkPfOperation[]).forEach((group, index) => {
    out[`pf art ${index + 1}`] = JSON.stringify(etkPfArt({ group, document: doc, operations: group.ops.map((position) => own[position - 1]).filter(Boolean) }));
  });
  out["print station"] = plain(etkStationDocumentHtml("Листы", etkRefCard(doc)));
  out["print kit"] = plain(buildPrintDocumentHtml("ТК", etkPrintPages(etkRefCard(doc), [])));
  out["td kit"] = plain(buildTdKitHtml(tdModel(doc)));
  return out;
}

/** Метки на коаксиальной сборке SMA RG316 с местами, как их пишут генератор и ручная правка, — и с пробелом («␣A»): рисунок
 *  изделия ПФ читает место метки без обрезки пробелов (как на main). */
// Рисунок показывает первые шесть меток.
export const ETK_REF_MARK_PLACES = [" A", "А", "В", "Б", "b", "middle"];
export function etkRefMarkedSma(): Row {
  const doc = structuredClone(docOf(smaFixture));
  const config = obj(doc.build_config), coax = obj(config.coax);
  doc.build_config = { ...config, coax: { ...coax, marks: ETK_REF_MARK_PLACES.map((place, index) => ({ text: `M-${index + 1}`, place })) } };
  return doc;
}

/** Виды без документа: оглавление с одноимёнными операциями разных сторон, схема Э4 по топологии, рисунок изделия ПФ с метками. */
export function etkMainPlainRenders(): Record<string, string> {
  const groups = etkTocGroups(ETK_REF_TOC_ROUTE as Parameters<typeof etkTocGroups>[0], etkRefTocItems() as Array<{ position?: number; side?: unknown }>, etkRefTocTitle);
  const marked = etkRefMarkedSma(), own = ops(marked);
  const art = etkPfGroups(etkRouteOf(marked), own as unknown as EtkPfOperation[]).filter((group) => group.final)
    .map((group) => etkPfArt({ group, document: marked, operations: group.ops.map((position) => own[position - 1]).filter(Boolean) }));
  return { toc: JSON.stringify(groups), "wire map topology": JSON.stringify(wireMap([], ETK_REF_TOPOLOGY, {}, {})), "pf art marks": JSON.stringify(art) };
}
