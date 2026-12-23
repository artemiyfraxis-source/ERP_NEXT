import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { TcGenerator } from "./TcGenerator";
import { resetPinoutHousings } from "./PinoutDiagram";
import { buildMark, draftKey } from "./useGeneratorDraft";
import { emptyManual } from "./manualLogic";
import { COMPONENTS_663, COMPONENTS_708K5, COMPONENTS_KB14, harness663Wrap, harness708k5, harnessKb14 } from "./tcGenComplex663.fixture";
import { wrapFixText, wrapSegsTotal } from "./tcGenLogic";
import { WrapTable } from "./WrapTable";
import type { Comp, GenState } from "./tcGenLogic";
import type { KitsetBom, ProjectTechcard } from "./api";

/* «Лента, оплётка, рукава» в «Сложной сборке»: 663К.1 КБ2 (ТСП-200 на трёх ветвях), КБ14 (флис, изолента точками, ТСП),
   708К.5 КБ1 (лента тканевая спиралью по участкам) — владелец 25.10. */
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
const USER = "u-wrap";

const cardOf = (project: string, index: string): ProjectTechcard => ({
  id: "40000000-0000-0000-0000-000000000014", version: 1, project, item_index: index, product_name: "Жгут", source_calculation: "", deadline: null,
  status: "Черновик", revision: 0, document: null, manual_operation_keys: [], created_at: "2026-10-25T10:00:00+01:00", updated_at: "2026-10-25T10:00:00+01:00", issued_at: null,
});
const kitOf = (project: string, index: string, comps: Comp[]): KitsetBom => ({
  project, index, name: "Жгут", run: "50", part_qty: "50", calc_source: "", calc_ops: [],
  components: comps.map((c) => ({ id: c.id, kd: "", type: c.type, name: c.name, art: c.art, qty: c.qty })),
});

beforeEach(() => {
  resetPinoutHousings();
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const path = String(input);
    if (path.split("?")[0] === "/api/techcards/templates") return json({ metadata: null, items: [] });
    if (path.startsWith("/api/techcards/connector-families")) return json({ items: [], match: null });
    if (path.includes("draft")) return json({ draft: null });
    return json({ items: [], metadata: null, records: [], columns: [], by_section: [], applicator: "", crimp_height: "", pull_force: "" });
  });
});
afterEach(() => { cleanup(); window.localStorage.clear(); vi.restoreAllMocks(); });

function mount(project: string, index: string, comps: Comp[], S: GenState) {
  window.localStorage.setItem(draftKey(USER, project, index), JSON.stringify({
    v: 1, rev: 1, savedAt: "2026-10-25T10:00:00.000Z", built: buildMark(null), server: 0, synced: true,
    value: { S, manual: emptyManual(), terEdits: {}, coaxAdd: {} },
  }));
  render(<TcGenerator card={cardOf(project, index)} busy={false} onBuild={vi.fn()} onDiscard={vi.fn()} kit={kitOf(project, index, comps)} userId={USER} />);
}
const layers = async () => within(await screen.findByRole("group", { name: "Слои ленты и оплётки" }));

it("logic: fixing text and the sum of segments", () => {
  expect(wrapSegsTotal("40, 40, 140, 40, 40")).toBe(300);
  expect(wrapSegsTotal("40;70.5 ")).toBe(110.5);
  expect(wrapSegsTotal("40,40,140")).toBe(220);
  expect(wrapSegsTotal("")).toBe(0);
  expect(wrapFixText({ fix: "spots", points: "8", step: "50" })).toBe("фиксация 8 точек с шагом 50 мм");
  expect(wrapFixText({ fix: "spots", points: "1", step: "" })).toBe("фиксация 1 точка");
  expect(wrapFixText({ fix: "spots", points: "", step: "50" })).toBe("фиксация точками с шагом 50 мм");
  expect(wrapFixText({ fix: "spiral", segs: "40, 40, 140" })).toBe("спиралью по участкам 40 + 40 + 140 мм");
  expect(wrapFixText({})).toBe("");
});

it("КБ14: three layers in one table, each with place and length; spot fixing lands in the operation name", async () => {
  const { D, S } = harnessKb14();
  mount("663К.1", "КБ14", COMPONENTS_KB14, S);
  const table = await layers();
  expect(table.getByLabelText("Материал 1")).toHaveValue("kit-4");
  expect(table.getByLabelText("Материал 2")).toHaveValue("kit-5");
  expect(table.getByLabelText("Материал 3")).toHaveValue("kit-6");
  expect(table.getByLabelText("Материал 4")).toHaveValue("");
  expect(table.getAllByText("весь ствол")).toHaveLength(2);
  // Правила 17.12 (G1): «Где» рукава — выбор «на ветви / на ствол».
  expect(table.getByLabelText("Где слой 3")).toHaveDisplayValue("на ветви: 1");
  fireEvent.change(table.getByLabelText("Закрепление слоя 2"), { target: { value: "spots" } });
  fireEvent.change(table.getByLabelText("Точек фиксации слоя 2"), { target: { value: "8" } });
  fireEvent.change(table.getByLabelText("Шаг точек слоя 2"), { target: { value: "50" } });
  expect(table.getByText("фиксация 8 точек с шагом 50 мм")).toBeInTheDocument();
  expect(await screen.findByText(/Монтаж ленты — Изолента ПВХ 19 мм, 300 мм, фиксация 8 точек с шагом 50 мм/)).toBeInTheDocument();
  expect(D.components).toBeTruthy();
});

it("708К.5: spiral by segments, the total fills an empty length", async () => {
  const { S } = harness708k5();
  mount("708К.5", "КБ1", COMPONENTS_708K5, S);
  const table = await layers();
  fireEvent.change(table.getByLabelText("Длина на изделие"), { target: { value: "" } });
  fireEvent.change(table.getByLabelText("Закрепление слоя 1"), { target: { value: "spiral" } });
  fireEvent.change(table.getByLabelText("Участки спирали слоя 1, мм"), { target: { value: "40, 40, 140, 40, 40" } });
  expect(table.getByText("всего 300 мм")).toBeInTheDocument();
  expect(await screen.findByText(/Монтаж ленты — Лента тканевая 19 мм, 300 мм, спиралью по участкам 40 \+ 40 \+ 140 \+ 40 \+ 40 мм/)).toBeInTheDocument();
  // «Сплошная намотка» снимает закрепление.
  fireEvent.change(table.getByLabelText("Закрепление слоя 1"), { target: { value: "" } });
  expect(table.queryByLabelText("Участки спирали слоя 1, мм")).toBeNull();
});

it("КБ2: the sleeve length per branch is set under the layer, not in the connector cards", async () => {
  mount("663К.1", "КБ2", COMPONENTS_663, harness663Wrap());
  const table = await layers();
  expect(table.getByLabelText("Оплётка ветви А1, отрезок")).toHaveValue("440");
  expect(table.getByText("Отрезки по ветвям: XS1 440 · XS2 340 · XS3 340 мм, всего 1120 мм.")).toBeInTheDocument();
  expect(table.getByText("по ветвям")).toBeInTheDocument();
  fireEvent.change(table.getByLabelText("Оплётка ветви А2, отрезок"), { target: { value: "325" } });
  expect(table.getByText("Отрезки по ветвям: XS1 440 · XS2 325 · XS3 340 мм, всего 1105 мм.")).toBeInTheDocument();
  fireEvent.change(table.getByLabelText("Оплётка ветви А3, отрезок"), { target: { value: "0" } });
  expect(screen.getAllByLabelText("Оплётка ветви А3, отрезок")).toHaveLength(1);
  const sideA = screen.getByRole("region", { name: "Сторона А" });
  expect(within(sideA).queryByLabelText("Оплётка ветви А1, отрезок")).toBeNull();
});

it("the technologist's note stays in the form", async () => {
  mount("663К.1", "КБ2", COMPONENTS_663, harness663Wrap());
  const note = await screen.findByRole("textbox", { name: /Примечание технолога/ });
  fireEvent.change(note, { target: { value: "провод 89 не вошёл — нет в составе" } });
  expect(note).toHaveValue("провод 89 не вошёл — нет в составе");
});

it("G1: layer «на ствол» — one piece by its own length, put on in the product; the bandage row opens with its defaults", async () => {
  mount("663К.1", "КБ2", COMPONENTS_663, harness663Wrap());
  const table = await layers();
  fireEvent.change(table.getByLabelText("Где слой 1"), { target: { value: "trunk" } });
  expect(table.queryByLabelText("Оплётка ветви А1, отрезок")).toBeNull();
  expect(table.getByLabelText("Длина на изделие")).toBeInTheDocument();
  expect(table.getByText(/на ствол одним отрезком, в изделии после ветвей, до разъёмов второй стороны/)).toBeInTheDocument();
  expect(await screen.findByText(/на ствол — /)).toBeInTheDocument();
  // Норма карты — на короткий отрезок: время трубки на ствол ставит технолог.
  expect(screen.getByText("норма не задана — поставьте")).toBeInTheDocument();
  fireEvent.click(screen.getByRole("switch", { name: /Нитяной бандаж/ }));
  expect(screen.getByLabelText("Где бандаж")).toHaveDisplayValue("Оба конца трубки ствола");
  expect(screen.getByLabelText("Мест бандажа")).toHaveAttribute("placeholder", "2");
  expect(screen.getByLabelText("ТУТ поверх бандажа")).toHaveDisplayValue("— без трубки —");
  expect(screen.getByLabelText("Длина ТУТ поверх бандажа")).toBeDisabled();
  // Числа бандажа — полями генератора: «5О» с буквой подсвечивается под полем (сборку не пустит NumGuard).
  const places = screen.getByLabelText("Мест бандажа");
  fireEvent.change(places, { target: { value: "5О" } });
  fireEvent.blur(places);
  expect(places).toHaveAttribute("aria-invalid", "true");
});

it("G1: without onWhere (form under the old rules) «Где» stays the plain text", () => {
  render(<WrapTable slots={[{ mat: "a", kind: "braid", len: "", where: "trunk" }, { mat: "b", kind: "tape", len: "" }]} visible={2}
    materials={[{ id: "a", label: "XP-3" }, { id: "b", label: "Лента" }]} branches={[]} allOwn={false} summary="" plan={[]}
    onMat={vi.fn()} onKind={vi.fn()} onLen={vi.fn()} onFix={vi.fn()} onBranchLen={vi.fn()} />);
  expect(screen.getByText("ветви")).toBeInTheDocument();
  expect(screen.getByText("весь ствол")).toBeInTheDocument();
  expect(screen.queryByLabelText("Где слой 1")).toBeNull();
});

it("рукав на ствол: два поля отступа торцов от разъёмов сторон А и В пишутся в слой", () => {
  const onFix = vi.fn();
  const slot = { mat: "k1", kind: "braid" as const, len: "1400", where: "trunk" as const };
  const props = {
    slots: [slot, { mat: "", kind: "tape" as const, len: "" }], visible: 1, materials: [{ id: "k1", label: "ТВ-40 12мм" }], plan: [], branches: [], allOwn: false, summary: "",
    onMat: vi.fn(), onKind: vi.fn(), onLen: vi.fn(), onFix, onBranchLen: vi.fn(), onWhere: vi.fn(),
  };
  const { rerender } = render(<WrapTable {...props} />);
  fireEvent.change(screen.getByLabelText("Отступ трубки от разъёмов стороны А, слой 1"), { target: { value: "400" } });
  expect(onFix).toHaveBeenLastCalledWith(0, { gapA: "400" });
  fireEvent.change(screen.getByLabelText("Отступ трубки от разъёмов стороны В, слой 1"), { target: { value: "200" } });
  expect(onFix).toHaveBeenLastCalledWith(0, { gapB: "200" });
  // На ветви поля нет: отступ — только у рукава на ствол.
  rerender(<WrapTable {...props} slots={[{ ...slot, where: undefined }, props.slots[1]]} />);
  expect(screen.queryByLabelText("Отступ трубки от разъёмов стороны А, слой 1")).toBeNull();
});
