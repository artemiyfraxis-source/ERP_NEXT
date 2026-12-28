import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { EtkRoute, EtkRouteBlock, Principal, ProductionTask, ProjectTechcard } from "./api";
import { EtkSheet } from "./ProjectEtk";
import { COLUMN_MAX, COLUMN_MIN, GAP, OPEN_MIN, ZOOM_MIN, etkDiagramFit, etkDiagramWidths } from "./EtkRouteDiagram";
import { buildPrintDocumentHtml } from "./print";
import { etkPrintPages } from "./etkPrint";
import { etkDiagramCrossings, etkOpRuns, etkPartSource, etkPfNeed, etkSourceLines, etkPfGroups, etkRouteBranches, etkRouteChips, etkRouteDiagram, etkRouteLevels, etkRouteOf, etkRouteSummary, etkSemiSource, pluralBlocks } from "./etkRoute";
import { etkSheetFullMode } from "./test/etkFullMode";

// Эти тесты проверяют карточку операции «Полного по СТО»; «У станка» — EtkOperationStation.test.tsx.
etkSheetFullMode();

function block(key: string, name: string, ops: number[], extra: Partial<EtkRouteBlock> = {}): EtkRouteBlock {
  return { key, name, ops, final: false, components: [], outputs: 1, inputs: 0, minutes: 0, unit_minutes: 0, rolled_minutes: 0, rolled_ops: ops.length, ...extra };
}

/** Резка провода → опрессовка (2 операции) ─┐
 *  Резка ТУТ (×2 на изделие) ───────────────┴→ Изделие. */
const branched: EtkRoute = {
  source: "derived",
  final: "b5",
  blocks: [
    block("b1", "Резка провода", [1], { unit_minutes: 0.5, minutes: 50 }),
    block("b2", "Резка ТУТ", [2], { unit_minutes: 0.2, minutes: 20 }),
    block("b3", "Опрессовка", [3, 4], { unit_minutes: 1.2, minutes: 120, inputs: 1, rolled_minutes: 1.7, rolled_ops: 3 }),
    block("b5", "Изделие", [5], { final: true, unit_minutes: 2, minutes: 200, inputs: 3, rolled_minutes: 4.1, rolled_ops: 5 }),
  ],
  edges: [
    { from: "b1", to: "b3", per_unit: 1 },
    { from: "b3", to: "b5", per_unit: 1 },
    { from: "b2", to: "b5", per_unit: 2 },
  ],
};

const linear: EtkRoute = {
  source: "derived",
  final: "b3",
  blocks: [block("b1", "Резка", [1]), block("b2", "Опрессовка", [2]), block("b3", "Изделие", [3], { final: true })],
  edges: [{ from: "b1", to: "b2", per_unit: 1 }, { from: "b2", to: "b3", per_unit: 1 }],
};

describe("etkRouteOf", () => {
  it("is null for an ETK without a scheme and drops edges to unknown blocks", () => {
    expect(etkRouteOf(null)).toBeNull();
    expect(etkRouteOf({ operations: [] })).toBeNull();
    expect(etkRouteOf({ route: { blocks: [] } })).toBeNull();
    const route = etkRouteOf({ route: { source: "manual", final: "a", blocks: [{ key: "a", name: "Сборка", ops: [1], final: true }],
      edges: [{ from: "zz", to: "a", per_unit: 1 }] } });
    expect(route).toMatchObject({ source: "manual", final: "a", edges: [] });
    expect(route?.blocks[0]).toMatchObject({ key: "a", ops: [1], unit_minutes: 0, rolled_ops: 0 });
  });

  it("puts the ПФ number in place of the server's level label, reads the kit mark and the arrow items, leaves them out when not set", () => {
    const route = etkRouteOf({ route: { source: "generated", final: "b", blocks: [
      { key: "a", name: "Резка", ops: [1], final: false, kit: true, label: "1" },
      { key: "c", name: "Трубки", ops: [2], final: false, kit: "yes", label: "" },
      { key: "b", name: "Сборка", ops: [3], final: true, label: "2" },
    ], edges: [{ from: "a", to: "b", per_unit: 1, item: " НВ4 0,12 белый ×2; ТТК 8/2 ×1 " }, { from: "c", to: "b", per_unit: 1, item: 3 }] } });

    expect(route?.source).toBe("generated");
    // Сервер пишет уровень («2»); экран — номер ПФ по первой операции, тот же, что в задании (TC-E).
    expect(route?.blocks.map((block) => [block.key, block.kit, block.label])).toEqual([["a", true, "1"], ["c", undefined, "2"], ["b", undefined, "3"]]);
    expect(route?.blocks[1]).not.toHaveProperty("kit");
    expect(route?.edges).toEqual([{ from: "a", to: "b", per_unit: 1, item: "НВ4 0,12 белый ×2; ТТК 8/2 ×1" }, { from: "c", to: "b", per_unit: 1 }]);
  });
});

describe("etkRouteBranches", () => {
  it("is false for a chain, a single block and no scheme", () => {
    expect(etkRouteBranches(null)).toBe(false);
    expect(etkRouteBranches(linear)).toBe(false);
    expect(etkRouteBranches({ ...linear, blocks: [block("a", "Сборка", [1], { final: true })], edges: [] })).toBe(false);
  });

  it("is true when a block has several inputs, several outputs or the graph has several starts", () => {
    expect(etkRouteBranches(branched)).toBe(true);
    const fanOut: EtkRoute = { ...linear, edges: [...linear.edges, { from: "b1", to: "b3", per_unit: 1 }] };
    expect(etkRouteBranches(fanOut)).toBe(true);
    const twoStarts: EtkRoute = { ...linear, edges: [{ from: "b2", to: "b3", per_unit: 1 }] };
    expect(etkRouteBranches(twoStarts)).toBe(true);
  });
});

describe("etkRouteChips", () => {
  it("orders sources before consumers and says what feeds each block, with ×N only when it is not 1", () => {
    const chips = etkRouteChips(branched);
    expect(chips.map((chip) => `${chip.number} ${chip.name}`)).toEqual(["1 Резка провода", "2 Резка ТУТ", "3 Опрессовка", "4 Изделие"]);
    expect(chips.map((chip) => chip.first)).toEqual([1, 2, 3, 5]);
    expect(chips.map((chip) => chip.ops)).toEqual([1, 1, 2, 1]);
    expect(chips.map((chip) => chip.perUnit)).toEqual(["0,5 мин/шт", "0,2 мин/шт", "1,2 мин/шт", "2 мин/шт"]);
    expect(chips[2].feeds).toEqual([{ number: 1, label: "1", name: "Резка провода", times: "" }]);
    expect(chips[3].feeds).toEqual([{ number: 2, label: "2", name: "Резка ТУТ", times: "×2" }, { number: 3, label: "3", name: "Опрессовка", times: "" }]);
    expect(chips.map((chip) => chip.final)).toEqual([false, false, false, true]);
  });

  it("puts a consumer after its sources even when the scheme lists it first, and keeps blocks of a broken cycle", () => {
    const reversed: EtkRoute = { ...branched, blocks: [...branched.blocks].reverse() };
    const numbers = etkRouteChips(reversed).map((chip) => chip.key);
    expect(numbers.indexOf("b5")).toBe(3);
    expect(numbers.indexOf("b3")).toBeGreaterThan(numbers.indexOf("b1"));
    // Номер ПФ — по первой операции, не по месту в полосе и не по порядку блоков в ответе.
    expect(etkRouteChips(reversed).map((chip) => `${chip.key}:${chip.number}`).sort()).toEqual(["b1:1", "b2:2", "b3:3", "b5:4"]);
    const cycle: EtkRoute = { ...linear, edges: [...linear.edges, { from: "b3", to: "b1", per_unit: 1 }] };
    expect(etkRouteChips(cycle)).toHaveLength(3);
  });

  it("shows no time when the scheme has none and never an empty name", () => {
    const [chip] = etkRouteChips({ ...linear, blocks: [block("b1", " ", [1]), ...linear.blocks.slice(1)] });
    expect(chip).toMatchObject({ name: "Блок 1", perUnit: "0 мин/шт" });
  });
});

describe("etkRouteSummary", () => {
  it("counts blocks and gives the final block's time and operations per piece", () => {
    expect(etkRouteSummary(etkRouteChips(branched))).toBe("4 блока · на изделие 4 мин 6 с · 5 оп.");
    expect([1, 2, 5, 11, 21, 24].map(pluralBlocks)).toEqual(["1 блок", "2 блока", "5 блоков", "11 блоков", "21 блок", "24 блока"]);
  });
});

function techcard(route?: EtkRoute): ProjectTechcard {
  return { id: "t", project: "P-1", item_index: "КБ1", product_name: "Жгут", revision: 1, document: {
    operations: [1, 2, 3, 4, 5].map((position) => ({ position, code: "CUT_WIRE_auto", type: "cutWire", title: `Операция ${position}` })),
    ...(route ? { route } : {}),
  } } as unknown as ProjectTechcard;
}

describe("etkPrintPages with the ПФ scheme", () => {
  it("prints the ПФ as a compact table «ПФ · операции · вход · выход» under the header of the cover", () => {
    const html = buildPrintDocumentHtml("ТК", etkPrintPages(techcard(branched), []));
    expect(html).toContain("<h2>Полуфабрикаты — количества и время на партию ЭТК ");
    expect(html.indexOf("<h2>Полуфабрикаты — количества и время на партию ЭТК ")).toBeGreaterThan(html.indexOf("НОМЕР ПРОЕКТА"));
    expect(html.indexOf("<h2>Полуфабрикаты — количества и время на партию ЭТК ")).toBeLessThan(html.indexOf("<h2>Маршрут</h2>"));
    const pages = etkPrintPages(techcard(branched), []);
    const table = pages[0].blocks.find((block) => "table" in block && block.table.columns[0] === "ПФ") as { table: { columns: string[]; rows: string[][] } };
    expect(table.table.columns).toEqual(["ПФ", "Операции", "Вход", "Выход"]);
    expect(table.table.rows.map((row) => row[0].split("\n")[0])).toEqual(["ПФ 1", "ПФ 2", "ПФ 3", "ПФ 4 · изделие"]);
    expect(table.table.rows[2][1]).toBe("03 Операция 3\n04 Операция 4");
    expect(table.table.rows[3][2]).toBe("ПФ 2: Резка ТУТ ×2 на изделие\nПФ 3: Опрессовка");
    expect(html).not.toContain("Маршрут полуфабрикатов");
  });

  it("prints no ПФ table without a scheme or with a single ПФ; a linear scheme gets the table too", () => {
    const single: EtkRoute = { ...linear, final: "b1", blocks: [block("b1", "Изделие", [1, 2, 3], { final: true })], edges: [] };
    expect(etkPrintPages(techcard(single), [])).toEqual(etkPrintPages(techcard(), []));
    expect(buildPrintDocumentHtml("ТК", etkPrintPages(techcard(), []))).not.toContain("Полуфабрикаты");
    expect(buildPrintDocumentHtml("ТК", etkPrintPages(techcard(linear), []))).toContain("<h2>Полуфабрикаты — количества и время на партию ЭТК ");
  });
});

/** ПФ «Ветвь X3 «C»»: монтаж контактов в разъём (с распиновкой), свивка с шагом, оплётка; отдельный ПФ — разъём X9. */
function pfCard(): ProjectTechcard {
  const route: EtkRoute = { source: "generated", final: "b3", blocks: [
    block("b1", "Ветвь X3 «C», сторона A", [1, 2, 3], { label: "2.3" }),
    block("b2", "Ветвь X9", [4], { label: "2.4" }),
    block("b3", "Изделие", [5], { final: true, label: "3" }),
  ], edges: [{ from: "b1", to: "b3", per_unit: 1 }, { from: "b2", to: "b3", per_unit: 1 }] };
  const wire = { name: "НВ4 0,12 белый, синий", art: "", pins: [1, 2] };
  return { id: "t", project: "P-1", item_index: "КБ1", product_name: "Жгут", revision: 1, document: { route, operations: [
    { position: 1, code: "INS_terminal_2,54-6,3", type: "insTerminal", title: "Монтаж контактов в разъём X3 «C»", connector: "X3 «C»", side: "A", fields: { wires: [wire] } },
    { position: 2, code: "TWIST", type: "twist", title: "Свивка X3 «C»", connector: "X3 «C»", fields: { twist: { pitch: "20" } } },
    { position: 3, code: "INS_BRAID", type: "insBraid", title: "Надеть оплётку X3 «C»", connector: "X3 «C»" },
    { position: 4, code: "INS_terminal_2,54-6,3", type: "insTerminal", title: "Монтаж контактов в разъём X9", connector: "X9", side: "A", fields: { wires: [{ name: "МГТФ 0,35 красный", pins: [1] }] } },
    { position: 5, code: "HEAT_TTK_short", type: "heatTtk", title: "Усадка", connector: "X3 «C»" },
  ] } } as unknown as ProjectTechcard;
}

const principal: Principal = { user: { id: "u", email: "t@x.ru", name: "Технолог", department: "" }, roles: [], permissions: { techcards: "view" } };

async function renderSheet(route?: EtkRoute) {
  vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
    new Response(JSON.stringify({ items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
  const view = render(<EtkSheet card={techcard(route)} principal={principal} onChange={() => undefined} />);
  // Ровно три запроса листа: журнал ревизий, эскизы и выпуски комплекта ТД. «Стандартные фигуры» и архив операций не в
  // счёт: они читаются один раз на модуль (кэш), поэтому их видит только первый тест файла.
  await waitFor(() => {
    const asked = vi.mocked(fetch).mock.calls.map(([input]) => String(input))
      .filter((url) => url !== "/api/techcards/std-figures" && url !== "/api/techcards/operations/archived");
    expect(asked.sort()).toEqual(["revisions", "sketches", "td-kit"].map((name) => `/api/techcards/projects/t/${name}`));
  });
  // Схема — на вкладке «Схема ПФ», операция — на «Операции»: лист остаётся на операциях, схему берёт diagramOf().
  if (route) {
    fireEvent.click(await screen.findByRole("tab", { name: /^Схема ПФ/ }));
    await screen.findByRole("region", { name: "Схема полуфабрикатов" });
    fireEvent.click(screen.getByRole("tab", { name: /^Операции/ }));
  } else await screen.findByRole("navigation", { name: "Операции листа" });
  return view;
}

// Масштаб схемы («pf-scheme-zoom:…») и режим листа помнятся в localStorage — не переносим в следующий тест.
afterEach(() => { cleanup(); vi.restoreAllMocks(); window.localStorage.clear(); });

/** Название открытой операции: оно на вкладке «Операции» (у задания монтажника вкладок нет). */
const headingOf = () => {
  const tab = screen.queryByRole("tab", { name: /^Операции/ });
  if (tab) fireEvent.click(tab);
  return screen.getByRole("heading", { level: 3 });
};
const diagramOf = () => {
  const tab = screen.queryByRole("tab", { name: /^Схема ПФ/ }); // у задания монтажника вкладок нет
  if (tab) fireEvent.click(tab);
  return screen.getByRole("region", { name: "Схема полуфабрикатов" });
};
const boxOf = (name: RegExp) => within(diagramOf()).getByRole("region", { name });
/** Операция по номеру в схеме: первый щелчок выбирает её ПФ, второй открывает (владелец 19.10). */
const openOp = (name: RegExp) => {
  fireEvent.click(within(diagramOf()).getByRole("button", { name }));
  fireEvent.click(within(diagramOf()).getByRole("button", { name }));
};

describe("ETK scheme of ПФ in the fitter's task", () => {
  async function renderTask(focus: { position: number; positions?: number[] }) {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
    const view = render(<EtkSheet card={techcard(branched)} principal={principal} onChange={() => undefined} task focus={focus} />);
    await screen.findByRole("region", { name: "Схема полуфабрикатов" });
    return view;
  }

  it("shows the scheme with the fitter's ПФ marked and his operations lit; operations do not open from it", async () => {
    const { container } = await renderTask({ position: 3, positions: [3, 4] });
    const mine = boxOf(/ПФ 3 · Опрессовка/);
    expect(mine).toHaveClass("mine");
    expect(mine).toHaveAttribute("aria-current", "step");
    expect(within(mine).getByText("ваше задание")).toBeInTheDocument();
    expect([...container.querySelectorAll(".pfs-op.on")].map((line) => line.querySelector(".pfs-ono")?.textContent)).toEqual(["03", "04"]);
    expect(within(diagramOf()).queryByRole("button", { name: /Операция/ })).toBeNull();
    expect(container.querySelector(".pfs-scheme")?.closest("details")).toBeNull();
    // Щелчок по чужому ПФ только подсвечивает его связи.
    fireEvent.click(boxOf(/ПФ 1 · Резка провода/));
    expect(boxOf(/ПФ 1 · Резка провода/)).toHaveClass("picked");
    expect(screen.getByLabelText("Операции задания")).toBeInTheDocument();
  });

  it("shows the fitter's path by default — his inputs, his ПФ and on to the product — and the whole scheme in a layer one click away", async () => {
    await renderTask({ position: 3, positions: [3, 4] });
    const shown = (root: HTMLElement) => within(root).getAllByRole("region", { name: /^ПФ / }).map((box) => box.getAttribute("aria-label"));
    // «Резка ТУТ» идёт сразу в изделие, мимо опрессовки: её нет; номера ПФ — как во всей схеме.
    expect(shown(diagramOf())).toEqual(["ПФ 1 · Резка провода", "ПФ 3 · Опрессовка", "ПФ 4 · Изделие"]);
    fireEvent.click(screen.getByRole("button", { name: "Вся схема · ещё 1" }));
    const layer = screen.getByRole("dialog", { name: "Вся схема" });
    expect(shown(layer)).toHaveLength(4);
    expect(shown(layer)).toContain("ПФ 2 · Резка ТУТ");
    expect(within(layer).getByText("ваше задание")).toBeInTheDocument();
    // В слое схему двигает любой палец и масштабирует щипок; закрывается × и «← Назад», путь монтажника под ним цел.
    expect(layer.querySelector(".pfs-scheme.free")).not.toBeNull();
    fireEvent.click(within(layer).getByRole("button", { name: "← Назад" }));
    expect(screen.queryByRole("dialog", { name: "Вся схема" })).toBeNull();
    expect(shown(diagramOf())).toHaveLength(3);
    fireEvent.click(screen.getByRole("button", { name: "Вся схема · ещё 1" }));
    fireEvent.click(within(screen.getByRole("dialog", { name: "Вся схема" })).getByRole("button", { name: "Закрыть схему" }));
    expect(screen.queryByRole("dialog", { name: "Вся схема" })).toBeNull();
  });

  it("writes the «Получить / Сдать» strip under the scheme from the task of «Мои задания»: ready boxes of the source, the target block", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
    const operation = { id: "o3", position: 3, code: "", stage: "Опрессовка", description: "", seconds_per_unit: "0", setup_seconds: "0", norm_seconds: 0, operator_ids: [],
      planned_start: null, planned_finish: null, assigned_by: null, stage_key: "b3", required_quantity: "40", final: false, state: "не начата",
      inputs: [{ operation_id: "o1", position: 1, stage: "Резка провода", per_unit: "1", transfer_batch: null }],
      readiness: { state: "assembly", text: "готово к сборке", boxes: [{ id: "x", number: "000001-1", quantity: "40", operation_position: 1, stage: "Резка провода" }], available: "40" } };
    render(<EtkSheet card={techcard(branched)} principal={principal} onChange={() => undefined} task focus={{ position: 3, positions: [3, 4] }}
      progressTask={{ id: "t1", number: "ПЗ-1", quantity: 40, status: "Запущено", operations: [operation] } as unknown as ProductionTask} />);
    const strip = await screen.findByRole("group", { name: "Что взять и кому сдать" });
    expect(strip).toHaveTextContent("ПФ 1 Резка проводаготово 40 шт");
    expect(strip).toHaveTextContent("40 шт");
    expect(strip).toHaveTextContent("→ ПФ 4 «Изделие»");
    // Без задания из «Моих заданий» строки нет: данных, из которых её писать, у окна нет.
  });

  it("keeps every block one size — name, time and its operations; the sketch only in the card of the selected block", async () => {
    await renderTask({ position: 3, positions: [3, 4] });
    const other = boxOf(/ПФ 1 · Резка провода/);
    expect(within(other).getByRole("list", { name: "Операции ПФ 1" })).toHaveTextContent("01Операция 1");
    expect(within(other).queryByRole("img")).toBeNull();
    expect(within(boxOf(/ПФ 3 · Опрессовка/)).getByRole("list", { name: "Операции ПФ 3" })).toBeInTheDocument();
  });

  it("scales the scheme with «− N % +», remembers it, and «Вписать» goes back to the whole scheme", async () => {
    window.localStorage.clear();
    const { container } = await renderTask({ position: 3, positions: [3, 4] });
    const world = () => container.querySelector(".pfs-world") as HTMLElement;
    const percent = () => container.querySelector(".pfs-zoom-now")?.textContent;
    expect(percent()).toBe("100 %");
    fireEvent.click(screen.getByRole("button", { name: "Схема мельче" }));
    fireEvent.click(screen.getByRole("button", { name: "Схема мельче" }));
    expect(percent()).toBe("80 %");
    expect(world().style.transform).toContain("scale(0.8)");
    // Масштаб помнится для этой карточки и вида (id + задание) — после конца жеста.
    await waitFor(() => expect(window.localStorage.getItem("pf-scheme-zoom:t:task")).toBe("0.8"));
    fireEvent.click(screen.getByRole("button", { name: "Вписать" }));
    expect(percent()).toBe("100 %");
    expect(window.localStorage.getItem("pf-scheme-zoom:t:task")).toBeNull();
  });

  it("fits the height in 5 % steps, never smaller than the readable minimum and never enlarges", () => {
    expect(etkDiagramFit(1000, 660)).toBe(0.65);
    expect(etkDiagramFit(5000, 600)).toBe(ZOOM_MIN);
    expect(etkDiagramFit(300, 900)).toBe(1);
    expect(etkDiagramFit(0, 900)).toBe(1);
    expect(etkOpRuns([6, 7, 8, 9, 14, 15, 20], (n) => String(n).padStart(2, "0"))).toBe("06–09·14·15·20");
  });

  it("lights the one operation of a single-operation task", async () => {
    const { container } = await renderTask({ position: 5 });
    expect(boxOf(/ПФ 4 · Изделие/)).toHaveClass("mine");
    expect([...container.querySelectorAll(".pfs-op.on")].map((line) => line.querySelector(".pfs-ono")?.textContent)).toEqual(["05"]);
  });
});

describe("ETK scheme of ПФ — the navigation", () => {
  it("shows a linear route as the same boxes in a chain; an ETK without a scheme keeps the flat list", async () => {
    const withLinear = await renderSheet(linear);
    expect(within(diagramOf()).getAllByRole("region").map((box) => box.getAttribute("aria-label"))).toEqual([
      "ПФ 1 · Резка", "ПФ 2 · Опрессовка", "ПФ 3 · Изделие",
    ]);
    expect(withLinear.container.querySelectorAll(".pfs-edge")).toHaveLength(2);
    expect(withLinear.container.querySelector(".etk-pf, .etk-nav-route")).toBeNull();
    withLinear.unmount();
    vi.restoreAllMocks();
    const without = await renderSheet();
    expect(without.container.querySelector(".pfs-scheme")).toBeNull();
    expect(without.container.querySelector("nav.etk-toc")).not.toBeNull(); // плоское оглавление операций слева
    expect(screen.queryByRole("tab", { name: /^Схема ПФ/ })).toBeNull(); // схемы ПФ нет — вкладка зовётся «Схема связей»
  });

  it("draws a block per ПФ: number, name, time per product, numbered operations; the product marked; inputs in the card of the selected ПФ", async () => {
    const { container } = await renderSheet(branched);
    const diagram = diagramOf();
    expect(diagram.querySelector(".pfs-sum")).toHaveTextContent("4 ПФ · 5 операций · 4,1 мин на изделие");
    const boxes = within(diagram).getAllByRole("region");
    expect(boxes.map((box) => box.querySelector(".pfs-bno")?.textContent)).toEqual(["ПФ 1", "ПФ 2", "ПФ 3", "ПФ 4"]);
    expect(boxes[2].querySelector(".pfs-bname")).toHaveTextContent("Опрессовка");
    expect(boxes[2].querySelector(".pfs-btime")).toHaveTextContent("1,2 мин");
    expect(within(within(boxes[2]).getByRole("list", { name: "Операции ПФ 3" })).getAllByRole("button").map((button) => button.textContent)).toEqual(["03Операция 3", "04Операция 4"]);
    expect(boxes[3]).toHaveClass("final");
    expect(boxes[3].querySelector(".pfs-bsub")).toHaveTextContent("изделие");
    // Что приходит в ПФ — в карточке выбранного блока.
    fireEvent.click(boxes[3]);
    expect(within(within(diagram).getByRole("group", { name: "Карточка ПФ 4" })).getByLabelText("Вход")).toHaveTextContent("ПФ 2 Резка ТУТ ×2 на изделиеПФ 3 Опрессовка");
    // Подпись у стрелки: «×N на изделие», где на штуку нужно больше одной.
    expect([...container.querySelectorAll(".pfs-label")].map((item) => item.textContent)).toEqual(["×2"]);
    // Схема ПФ — на своей вкладке, не над операцией.
    expect(diagram.closest("[role=tabpanel]")?.getAttribute("aria-labelledby")).toMatch(/-tab-scheme$/);
  });

  it("draws kit arrows dashed with what they carry, kit blocks dashed; the consumer's card lists what comes in", async () => {
    const withItems: EtkRoute = { ...branched,
      blocks: branched.blocks.map((item) => (item.key === "b2" || item.key === "b1" ? { ...item, kit: true } : item)),
      edges: branched.edges.map((edge) => (edge.from === "b1" ? { ...edge, item: "НВ4 0,12 белый ×2; ТТК 8/2 ×1" } : edge)) };
    const { container } = await renderSheet(withItems);
    expect(container.querySelectorAll(".pfs-edge.kit")).toHaveLength(2);
    expect(container.querySelectorAll(".pfs-edge:not(.kit)")).toHaveLength(1);
    expect(container.querySelectorAll(".pfs-block.kit")).toHaveLength(2);
    expect([...container.querySelectorAll(".pfs-label")].map((item) => item.textContent)).toContain("НВ4 0,12 белый ×2, ТТК 8/2");
    fireEvent.click(boxOf(/Опрессовка/));
    expect(within(screen.getByRole("group", { name: "Карточка ПФ 3" })).getByLabelText("Вход")).toHaveTextContent("ПФ 1 НВ4 0,12 белый ×2, ТТК 8/2");
  });

  it("labels a non-kit arrow by count, and highlights a hovered box's arrows while dimming the rest", async () => {
    const { container } = await renderSheet(branched);
    expect([...container.querySelectorAll(".pfs-label")].map((item) => item.textContent)).toEqual(["×2"]);
    fireEvent.mouseEnter(boxOf(/Резка провода/));
    // b1 → b3 горит; остальные стрелки и чужие блоки притушены.
    expect(container.querySelectorAll(".pfs-edge.on")).toHaveLength(1);
    expect(container.querySelectorAll(".pfs-edge.dim")).toHaveLength(2);
    expect(boxOf(/Опрессовка/)).toHaveClass("near");
    expect(boxOf(/Резка ТУТ/)).toHaveClass("dim");
    fireEvent.mouseLeave(boxOf(/Резка провода/));
    expect(container.querySelectorAll(".pfs-edge.on, .pfs-edge.dim")).toHaveLength(0);
    fireEvent.focus(within(boxOf(/Изделие/)).getByRole("button", { name: /^05/ }));
    expect(container.querySelectorAll(".pfs-edge.on")).toHaveLength(2);
  });

  it("lists the input of an operation a row per incoming ПФ with its own source, names on one line with the full text in the title", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
    const card = techcard(branched);
    const operations = (card.document as { operations: Array<Record<string, unknown>> }).operations;
    operations[4] = { ...operations[4], semis: [
      { name: "Резка ТУТ: ТТК 8/2мм, черная — 3 шт по 15 мм; ТТК 12/4мм — 2 шт по 25 мм", norm: "3", unit: "шт." },
      { name: "Провод с терминалом", norm: "10", unit: "шт." },
    ] };
    render(<EtkSheet card={card} principal={principal} onChange={() => undefined} />);
    fireEvent.click(await screen.findByRole("tab", { name: /^Схема ПФ/ })); // схема — на своей вкладке
    await screen.findByRole("region", { name: "Схема полуфабрикатов" });
    openOp(/^05/);
    const table = await screen.findByRole("table", { name: "Что взять" });
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(2);
    expect(rows[0].querySelector(".etk-pick-name")).toHaveAttribute("title", expect.stringContaining("ТТК 12/4мм — 2 шт по 25 мм"));
    expect(rows[0].querySelector(".etk-pick-from")).toHaveTextContent("ПФ 2 · коробка оп. 02");
    expect(rows[1].querySelector(".etk-pick-from")).toHaveTextContent("ПФ 3 · коробка оп. 04");
    expect(table).not.toHaveTextContent(";  ");
    // Сервер дал `source` строке — он главнее общей строки схемы. Его «ПФ 1.2» — старая метка уровня: экран
    // показывает номер ПФ (1.2 → ПФ 2), как в остальных строках «Откуда».
    cleanup();
    operations[4] = { ...operations[4], semis: [
      { name: "ТТК 8/2 — 1 шт", norm: "500", unit: "шт.", source: "ПФ 1.2" }, { name: "Провод с терминалом", norm: "10", unit: "шт.", source: "операция 09" },
    ] };
    render(<EtkSheet card={card} principal={principal} onChange={() => undefined} />);
    fireEvent.click(await screen.findByRole("tab", { name: /^Схема ПФ/ })); // схема — на своей вкладке
    await screen.findByRole("region", { name: "Схема полуфабрикатов" });
    openOp(/^05/);
    const given = within(await screen.findByRole("table", { name: "Что взять" })).getAllByRole("row").slice(1);
    expect(given.map((row) => row.querySelector(".etk-pick-from")?.textContent)).toEqual(["ПФ 2", "операция 09"]);
  });

  it("draws the cut tubes in the result of the operation and in the sketch of the ПФ", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
    const card = techcard(branched);
    const operations = (card.document as { operations: Array<Record<string, unknown>> }).operations;
    operations[1] = { ...operations[1], type: "cutTut", code: "CUT_TUT_short",
      result: [{ name: "Трубки нарезаны: ТТК 8/2мм, черная — 3 шт по 15 мм; ТТК 12/4мм — 2 шт по 25 мм", norm: "3", unit: "шт." }] };
    render(<EtkSheet card={card} principal={principal} onChange={() => undefined} />);
    fireEvent.click(await screen.findByRole("tab", { name: /^Схема ПФ/ })); // схема — на своей вкладке
    await screen.findByRole("region", { name: "Схема полуфабрикатов" });
    openOp(/^02/);
    const result = await screen.findByRole("region", { name: "Результат" });
    expect(result.querySelector(".etk-result-art svg")?.innerHTML).toContain("ТТК 8/2мм ×3 · 15 мм");
    // Эскиз ПФ — в карточке выбранного блока по кнопке «Эскиз».
    fireEvent.click(within(diagramOf()).getByRole("button", { name: "Эскиз" }));
    expect(within(diagramOf()).getByRole("img", { name: "Эскиз ПФ 2" }).innerHTML).toContain("ТТК 12/4мм ×2 · 25 мм");
  });

  it("selects a block on the first click (its links stay lit), opens an operation on the next; the open block's operations open at once; a click on the empty field drops the choice", async () => {
    const { container } = await renderSheet(branched);
    expect(headingOf()).toHaveTextContent("Операция 1");
    expect(within(diagramOf()).getAllByRole("region")[0]).toHaveAttribute("aria-current", "step");
    // Первый щелчок — где угодно по карточке: выбор, связи горят и без наведения; операция не меняется.
    fireEvent.click(boxOf(/Опрессовка/).querySelector(".pfs-bname")!);
    expect(boxOf(/Опрессовка/)).toHaveClass("picked");
    expect(container.querySelectorAll(".pfs-edge.on")).toHaveLength(2);
    expect(boxOf(/Резка ТУТ/)).toHaveClass("dim");
    fireEvent.mouseEnter(boxOf(/Резка ТУТ/));
    expect(boxOf(/Опрессовка/)).toHaveClass("picked");
    expect(container.querySelectorAll(".pfs-edge.on")).toHaveLength(2);
    expect(headingOf()).toHaveTextContent("Операция 1");
    // Щелчок по пустому месту схемы снимает выбор; снова выбор — и щелчок по заголовку открывает первую операцию.
    diagramOf();
    const canvas = container.querySelector(".pfs-canvas")!;
    fireEvent.pointerDown(canvas, { button: 0, pointerId: 1 });
    fireEvent.pointerUp(canvas, { button: 0, pointerId: 1 });
    expect(container.querySelector(".pfs-block.picked")).toBeNull();
    fireEvent.click(boxOf(/Опрессовка/).querySelector(".pfs-btitle")!);
    expect(headingOf()).toHaveTextContent("Операция 1");
    fireEvent.click(boxOf(/Опрессовка/).querySelector(".pfs-btitle")!);
    expect(headingOf()).toHaveTextContent("Операция 3");
    expect(boxOf(/Опрессовка/)).toHaveAttribute("aria-current", "step");
    expect(boxOf(/Резка провода/)).not.toHaveAttribute("aria-current");
    fireEvent.click(within(boxOf(/Опрессовка/)).getByRole("button", { name: /^04/ }));
    expect(headingOf()).toHaveTextContent("Операция 4");
    fireEvent.click(boxOf(/Изделие/).querySelector(".pfs-btitle")!);
    fireEvent.click(boxOf(/Изделие/).querySelector(".pfs-btitle")!);
    expect(headingOf()).toHaveTextContent("Операция 5");
  });

  it("fits the whole scheme in its window: blocks by level in columns, no sideways scroll and no «‹ ›»", async () => {
    // Прежние ширины колонок (до TC-E) — чистая функция, оставлена для совместимости.
    expect(etkDiagramWidths([false, true], 0)).toEqual([COLUMN_MIN, OPEN_MIN]);
    expect(Math.max(...etkDiagramWidths([false, false], 4000))).toBe(COLUMN_MAX);
    expect(etkDiagramWidths([false, false, true], 3600).reduce((sum, width) => sum + width, 0) + 2 * GAP).toBeLessThanOrEqual(3600);
    const { container } = await renderSheet(branched);
    diagramOf();
    // Уровни — колонки: 1 (Резка провода, Резка ТУТ), 2 (Опрессовка), 3 (Изделие).
    const left = (name: RegExp) => parseFloat(boxOf(name).style.left);
    expect(left(/Резка провода/)).toBe(left(/Резка ТУТ/));
    expect(left(/Опрессовка/)).toBeGreaterThan(left(/Резка провода/));
    expect(left(/Изделие/)).toBeGreaterThan(left(/Опрессовка/));
    expect(container.querySelector(".etk-dag-scroll, .etk-dag-pager")).toBeNull();
    expect(screen.queryByRole("button", { name: /Схема (влево|вправо)/ })).toBeNull();
  });

  it("shows each operation in its box by its own generator label, no card code under it, not even in the open box", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
    const card = techcard(branched);
    const labels = ["Резка проводов", "Резка ТУТ", "Надеть ТТК X4 «A6» — ТТК 12/4", "Усадка маркировки X4 «A6» — «A6»", ""];
    card.document = { ...card.document, build_config: { ops: labels.map((label) => ({ type: "insTut", label })) } };
    render(<EtkSheet card={card} principal={principal} onChange={() => undefined} />);
    fireEvent.click(await screen.findByRole("tab", { name: /^Схема ПФ/ })); // схема — на своей вкладке
    await screen.findByRole("region", { name: "Схема полуфабрикатов" });
    const ops = (name: RegExp) => within(within(boxOf(name)).getByRole("list")).getAllByRole("button").map((button) => button.textContent);
    expect(ops(/Опрессовка/)).toEqual(["03Надеть ТТК X4 «A6» — ТТК 12/4", "04Усадка маркировки X4 «A6» — «A6»"]);
    // Пустая строка генератора — название карты.
    expect(ops(/Изделие/)).toEqual(["05Операция 5"]);
    fireEvent.click(boxOf(/Опрессовка/).querySelector(".pfs-btitle")!);
    fireEvent.click(boxOf(/Опрессовка/).querySelector(".pfs-btitle")!);
    expect(within(boxOf(/Опрессовка/)).getByRole("button", { name: /^03/ }).querySelector("small")).toBeNull();
    expect(within(boxOf(/Резка провода/)).getByRole("button", { name: /^01/ }).querySelector("small")).toBeNull();
    expect(diagramOf().textContent).not.toMatch(/CUT_|INS_|HEAT_/);
  });

  it("shows the twist pitch as a short muted note on the row, with no type code or repeated target", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
    const card = pfCard();
    render(<EtkSheet card={card} principal={principal} onChange={() => undefined} />);
    fireEvent.click(await screen.findByRole("tab", { name: /^Схема ПФ/ })); // схема — на своей вкладке
    await screen.findByRole("region", { name: "Схема полуфабрикатов" });
    const row = within(boxOf(/Ветвь X3/)).getByRole("button", { name: /^02/ });
    expect(row.querySelector(".pfs-onote")).toHaveTextContent("шаг 20 мм");
    expect(row).toHaveTextContent("02Свивка X3 «C»");
    expect(diagramOf().textContent).not.toMatch(/INS_|HEAT_|TWIST/);
  });

  it("puts «Открыть ЭТК этого ПФ» in the card of the selected ПФ and «Открыть задание» only for a ПФ with a task", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => new Response(JSON.stringify(String(input).includes("/api/production/tasks")
      ? { tasks: [{ id: "task-7", project: "P-1", item: "КБ1", created_at: "2026-12-01", operations: [{ id: "o1", stage_key: "b1" }] }], next_cursor: null }
      : { items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
    render(<EtkSheet card={pfCard()} principal={{ ...principal, permissions: { production: "view" } }} onChange={() => undefined} />);
    fireEvent.click(await screen.findByRole("tab", { name: /^Схема ПФ/ })); // схема — на своей вкладке
    await screen.findByRole("region", { name: "Схема полуфабрикатов" });
    fireEvent.click(boxOf(/Ветвь X3/));
    const card = () => screen.getByRole("group", { name: /^Карточка ПФ/ });
    expect(within(card()).getByRole("button", { name: "Открыть ЭТК этого ПФ" })).toHaveAttribute("title", "Открыть ЭТК этого ПФ");
    await waitFor(() => expect(within(card()).getByRole("link", { name: "Открыть задание" })).toHaveAttribute("href", "?section=production&task=task-7"));
    fireEvent.click(boxOf(/Изделие/));
    expect(within(card()).queryByRole("link", { name: "Открыть задание" })).toBeNull();
  });

  it("opens the ПФ document with the pin table for the connectors of that ПФ only", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () =>
      new Response(JSON.stringify({ items: [] }), { status: 200, headers: { "Content-Type": "application/json" } }));
    render(<EtkSheet card={pfCard()} principal={principal} onChange={() => undefined} />);
    fireEvent.click(await screen.findByRole("tab", { name: /^Схема ПФ/ })); // схема — на своей вкладке
    await screen.findByRole("region", { name: "Схема полуфабрикатов" });
    fireEvent.click(boxOf(/Ветвь X3/));
    fireEvent.click(within(screen.getByRole("group", { name: /^Карточка ПФ/ })).getByRole("button", { name: "Открыть ЭТК этого ПФ" }));
    // Номер ПФ в заголовке окна — тот же, что на схеме (не метка уровня «2.3»).
    const doc = await screen.findByRole("dialog", { name: "ЭТК ПФ 1 Ветвь X3 «C», сторона A" });
    const table = await within(doc).findByRole("table", { name: "Провод и контакт разъёма" });
    const rows = within(table).getAllByRole("row").slice(1).map((row) => within(row).getAllByRole("cell").map((cell) => cell.textContent));
    expect(rows).toEqual([["НВ4 0,12 белый, синий", "белый", "0,12", "X3 «C» · A", "1"], ["НВ4 0,12 белый, синий", "синий", "0,12", "X3 «C» · A", "2"]]);
    expect(doc.textContent).not.toContain("X9");
    expect(doc.textContent).not.toMatch(/INS_|HEAT_/);
  });
});

describe("ПФ numbers and levels (ПФ 3; колонки — уровни 1.1, 2)", () => {
  it("give every block the ПФ number as its label and keep the level and the old «N.k» level label for columns", () => {
    const levels = etkRouteLevels(branched);
    expect([...levels].map(([key, value]) => `${key}:${value.label}`)).toEqual(["b1:1", "b2:2", "b3:3", "b5:4"]);
    expect([...levels].map(([key, value]) => `${key}:${value.levelLabel}`)).toEqual(["b1:1.1", "b2:1.2", "b3:2", "b5:3"]);
    // b2 → b5 напрямую, но b5 стоит ещё и после b3: уровень по самому длинному пути.
    expect(levels.get("b5")?.level).toBe(3);
    expect(etkRouteLevels(linear).get("b2")).toEqual({ level: 2, label: "2", number: 2, levelLabel: "2" });
  });

  it("number the ПФ list, the «из ПФ …» sources and the diagram the same way", () => {
    const operations = [1, 2, 3, 4, 5].map((position) => ({ position, result: [{ name: `Рез ${position}` }] }));
    expect(etkPfGroups(branched, operations).map((group) => group.label)).toEqual(["1", "2", "3", "4"]);
    expect(etkSemiSource(branched, 5)).toBe("из ПФ 2, коробка с операции 02; ПФ 3, коробка с операции 04");
    expect(etkSemiSource(branched, 3)).toBe("из ПФ 1, коробка с операции 01");
    expect(etkSemiSource(branched, 4)).toBe("с операции 03");
  });

  it("lay out the diagram by level with the arrow text, falling back to ×N", () => {
    const diagram = etkRouteDiagram(branched);
    expect(diagram.columns.map((column) => column.boxes.map((box) => box.label))).toEqual([["1", "2"], ["3"], ["4"]]);
    expect(diagram.edges.map((edge) => `${edge.from}>${edge.to}:${edge.text}`)).toEqual(["b1>b3:", "b3>b5:", "b2>b5:×2 на изделие"]);
  });

  it("keep the boxes of a column in ПФ number order, whatever the arrows do", () => {
    // Метки по первой операции: a1 (в x2), a2 (в x1) — пересечение стрелок не повод менять порядок номеров.
    const crossed: EtkRoute = { source: "generated", final: "z", blocks: [
      block("a3", "Резка 3", [3]), block("a2", "Резка 2", [2]), block("a1", "Резка 1", [1]),
      block("x2", "Сборка 2", [5]), block("x1", "Сборка 1", [4]), block("z", "Изделие", [6], { final: true }),
    ], edges: [
      { from: "a1", to: "x2", per_unit: 1 }, { from: "a2", to: "x1", per_unit: 1 }, { from: "a3", to: "x2", per_unit: 1 },
      { from: "x1", to: "z", per_unit: 1 }, { from: "x2", to: "z", per_unit: 1 },
    ] };
    const diagram = etkRouteDiagram(crossed);
    expect(diagram.columns[0].boxes.map((box) => box.label)).toEqual(["1", "2", "3"]);
    expect(diagram.columns[0].boxes.map((box) => box.key)).toEqual(["a1", "a2", "a3"]);
    expect(diagram.columns[1].boxes.map((box) => box.label)).toEqual(["4", "5"]);
    expect(etkDiagramCrossings(diagram)).toBeGreaterThan(0);
  });

  it("sort ten and more boxes of a column by number (2 before 10)", () => {
    const ids = Array.from({ length: 11 }, (_, index) => `s${index + 1}`);
    const wide: EtkRoute = { source: "generated", final: "z", blocks: [
      ...[...ids].reverse().map((id, at) => block(id, `Блок ${id}`, [ids.length - at])), block("z", "Изделие", [12], { final: true }),
    ], edges: ids.map((id) => ({ from: id, to: "z", per_unit: 1 })) };
    expect(etkRouteDiagram(wide).columns[0].boxes.map((box) => box.label)).toEqual(ids.map((_, index) => String(index + 1)));
  });

  it("give a box its inputs: source label, the item text without «×1», the count when there is no item", () => {
    const withItems: EtkRoute = { ...branched, blocks: branched.blocks.map((item) => (item.key === "b1" ? { ...item, kit: true } : item)),
      edges: branched.edges.map((edge) => (edge.from === "b1" ? { ...edge, item: "НВ4 0,5 красный ×1; НВ4 0,5 черный ×1" } : edge)) };
    const boxes = new Map(etkRouteDiagram(withItems).columns.flatMap((column) => column.boxes).map((box) => [box.key, box]));
    expect(boxes.get("b3")?.inputs).toEqual([{ label: "1", text: "НВ4 0,5 красный, НВ4 0,5 черный", times: "", kit: true }]);
    expect(boxes.get("b5")?.inputs).toEqual([{ label: "2", text: "Резка ТУТ", times: "×2 на изделие", kit: false }, { label: "3", text: "Опрессовка", times: "", kit: false }]);
    expect(boxes.get("b1")?.inputs).toEqual([]);
  });

  it("split a combined source string into a line per source", () => {
    expect(etkSourceLines("из ПФ 1.2, коробка с операции 02; ПФ 1.6, коробка с операции 03; ПФ 1.7, коробка с операции 04"))
      .toEqual(["ПФ 1.2 · коробка оп. 02", "ПФ 1.6 · коробка оп. 03", "ПФ 1.7 · коробка оп. 04"]);
    expect(etkSourceLines("с операции 03")).toEqual(["с операции 03"]);
    expect(etkSourceLines("")).toEqual([]);
    // Текст сервера со старыми метками уровней — со схемой: номера ПФ.
    expect(etkSourceLines("из ПФ 1.2, коробка с операции 02; ПФ 2, коробка с операции 04", branched))
      .toEqual(["ПФ 2 · коробка оп. 02", "ПФ 3 · коробка оп. 04"]);
  });

  it("keep the boxes of a column by ПФ number in a manual route whose operations were reordered", () => {
    // Технолог переставил операции: «Ветвь 2» работает 07, 02 — номер по первой операции (02), не по метке или ключу.
    const manual: EtkRoute = { source: "manual", final: "z", blocks: [
      block("z", "Изделие", [9], { final: true }), block("v3", "Ветвь 3", [5, 6]), block("v1", "Ветвь 1", [8, 1]), block("v2", "Ветвь 2", [7, 2]),
      block("j", "Сросток", [3, 4]),
    ], edges: [
      { from: "v3", to: "j", per_unit: 1 }, { from: "v1", to: "j", per_unit: 1 }, { from: "v2", to: "j", per_unit: 1 }, { from: "j", to: "z", per_unit: 1 },
    ] };
    const diagram = etkRouteDiagram(manual);
    expect(diagram.columns.map((column) => column.boxes.map((box) => `${box.key}:${box.label}`))).toEqual([["v1:1", "v2:2", "v3:4"], ["j:3"], ["z:5"]]);
    expect(etkSemiSource(manual, 3)).toBe("из ПФ 1, коробка с операции 01; ПФ 2, коробка с операции 02; ПФ 4, коробка с операции 06");
  });
});

describe("etkPartSource", () => {
  it("names the kit request, joins several, and stays plain without one", () => {
    expect(etkPartSource({ kit_request: "REQ.26.0000123" })).toBe("со склада по комплектации REQ.26.0000123");
    expect(etkPartSource({ kit_request: "REQ.26.0000123, REQ.26.0000130" })).toBe("со склада по комплектации REQ.26.0000123, REQ.26.0000130");
    expect(etkPartSource({})).toBe("со склада по комплектации");
    expect(etkPartSource({ kit_request: " " })).toBe("со склада по комплектации");
  });
});


// PF-QTY 12.12: «→ N шт» в списке ПФ — по тому же правилу, что запуск задания (сервер отдаёт per_product блока).
describe("etkPfNeed — штук ПФ на партию", () => {
  const served = (blocks: Array<[string, number | undefined, boolean?]>, edges: Array<[string, string, number?]>) => etkRouteOf({
    route: {
      source: "manual", final: blocks.find((item) => item[2])![0],
      blocks: blocks.map(([key, per_product, final]) => ({
        key, name: key, ops: [1], final: !!final, components: [], outputs: 1, inputs: 0, minutes: 0, unit_minutes: 0,
        rolled_minutes: 0, rolled_ops: 1, ...(per_product != null ? { per_product } : {}),
      })),
      edges: edges.map(([from, to, per_unit]) => ({ from, to, per_unit: per_unit ?? 1 })),
    },
  })!;
  const need = (route: ReturnType<typeof served>, batch: number) => Object.fromEntries(etkPfNeed(route, batch));

  it("carried arrow (663К.2): the branch is 10 for a run of 10, not 20", () => {
    const edges: Array<[string, string]> = [["cut", "x"], ["x", "spl"], ["x", "final"], ["spl", "final"]];
    const withServer = served([["cut", 1], ["x", 1], ["spl", 1], ["final", 1, true]], edges);
    expect(need(withServer, 10)).toEqual({ cut: 10, x: 10, spl: 10, final: 10 });
    // Without the served number (old document, scheme on screen) the arrows are summed as before.
    const old = served([["cut", undefined], ["x", undefined], ["spl", undefined], ["final", undefined, true]], edges);
    expect(need(old, 10)).toEqual({ cut: 20, x: 20, spl: 10, final: 10 });
  });

  it("diamond without a carried arrow still sums", () => {
    const edges: Array<[string, string]> = [["s", "a"], ["s", "b"], ["a", "final"], ["b", "final"]];
    expect(need(served([["s", 2], ["a", 1], ["b", 1], ["final", 1, true]], edges), 10)).toEqual({ s: 20, a: 10, b: 10, final: 10 });
    expect(need(served([["s", undefined], ["a", undefined], ["b", undefined], ["final", undefined, true]], edges), 10)).toEqual({ s: 20, a: 10, b: 10, final: 10 });
  });

  it("kit is one set per product; explicit ×2 multiplies", () => {
    const kit = served([["k", 1], ["a", 1], ["b", 1], ["final", 1, true]], [["k", "a"], ["k", "b"], ["a", "final"], ["b", "final"]]);
    expect(need(kit, 10).k).toBe(10);
    const doubled = served([["a", 6], ["b", 3], ["final", 1, true]], [["a", "b", 2], ["b", "final", 3]]);
    expect(need(doubled, 10)).toEqual({ a: 60, b: 30, final: 10 });
  });

  it("a snapped kit gives a whole «→ N шт» for a run of 500", () => {
    const kit = served([["k", 1], ["a", 3], ["f", 1, true]], [["k", "a"], ["a", "f", 3]]);
    expect(need(kit, 500)).toEqual({ k: 500, a: 1500, f: 500 });
  });

  it("reads per_product from the served document and drops a non-number", () => {
    const route = served([["a", 2.5], ["final", 1, true]], [["a", "final"]]);
    expect(route.blocks.map((block) => block.per_product)).toEqual([2.5, 1]);
    expect(etkRouteOf({ route: { blocks: [{ key: "a", name: "a", ops: [1], final: true, per_product: "x" }], edges: [] } })!.blocks[0].per_product).toBeUndefined();
  });
});
