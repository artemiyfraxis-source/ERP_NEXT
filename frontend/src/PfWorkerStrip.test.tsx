import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { ProductionNeighbour, ProductionOperation, ProductionReadiness, ProductionTask } from "./api";
import { PfWorkerStrip, pfPeople, pfQty, pfWorkerStrip } from "./PfWorkerStrip";
import { PF_FIXTURE_6, PF_REAL_16 } from "./pfSchemeFixtures";

/* Строка «Получить / Сдать» под схемой в задании монтажника (TC-E T5): данные только из «Моих заданий» и схемы карточки. */

/** Операция монтажника на блоке `key` (пайка С5, С6 демо-карточки 999К.4): входы по номерам ПФ и ответ о готовности. */
function task(inputs: Array<[number, string, string]>, readiness: Partial<ProductionReadiness> & Pick<ProductionReadiness, "state" | "boxes">,
  extra: Partial<ProductionOperation> = {}, key = "s1"): Pick<ProductionTask, "operations" | "quantity"> {
  return {
    quantity: 40,
    operations: [{
      id: "op", position: 13, code: "", stage: "Пайка С5, С6", description: "", seconds_per_unit: "0", setup_seconds: "0", norm_seconds: 0, operator_ids: [],
      planned_start: null, planned_finish: null, assigned_by: null, stage_key: key, required_quantity: "40", final: false, state: "не начата",
      inputs: inputs.map(([position, stage, per]) => ({ operation_id: `o${position}`, position, stage, per_unit: per, transfer_batch: null })),
      readiness: { text: "", ...readiness }, ...extra,
    } as ProductionOperation],
  };
}
const box = (position: number, quantity: string) => ({ id: `b${position}`, number: `00000${position}-1`, quantity, operation_position: position, stage: "" });

describe("pfWorkerStrip — what to take and whom to hand over to", () => {
  const route = PF_REAL_16.route;
  const inputs: Array<[number, string, string]> = [[4, "Резка хвостов + лужение", "0.5"], [5, "Резка + обжим T-QX5510", "1"], [6, "Резка трубок", "0.142857"], [9, "Ветвь X5", "1"]];

  it("lists each source block with how many are ready in the confirmed boxes and how many the work needs", () => {
    const model = pfWorkerStrip(route, "s1", task(inputs, { state: "assembly", boxes: [box(4, "40"), box(5, "40"), box(6, "34.28568"), box(9, "30")], available: "30" }))!;
    expect(model.sources.map((source) => [source.number, source.ready, source.need === null ? null : Math.round(source.need * 100) / 100, source.state])).toEqual([
      [4, 40, 20, "ready"], [5, 40, 40, "ready"], [6, 34.28568, 5.71, "ready"], [9, 30, 40, "partial"],
    ]);
    expect(model.targets.map((target) => [target.number, target.name])).toEqual([[15, "ТУТ на месте В"]]);
    expect(model.handOver).toBe(40);
    expect(model.final).toBe(false);
  });

  it("says «ждёт: сдано X из Y» for the source the answer waits for, and «пока нет» for one with no box", () => {
    const model = pfWorkerStrip(route, "s1", task(inputs, { state: "waiting_stage", boxes: [box(4, "40")], source_position: 9, handed: "12", need: "40" }))!;
    const byNumber = Object.fromEntries(model.sources.map((source) => [source.number, source]));
    expect(byNumber[9]).toMatchObject({ state: "waiting", waiting: { handed: 12, need: 40 } });
    expect(byNumber[5]).toMatchObject({ state: "none", ready: 0 });
    expect(byNumber[4]).toMatchObject({ state: "ready" });
  });

  it("has no sources for the start of a branch; a finished operation takes nothing; the product goes to ОТК", () => {
    const first = pfWorkerStrip(route, "k4", task([], { state: "ready", boxes: [] }, {}, "k4"))!;
    expect(first.first).toBe(true);
    expect(first.targets.map((target) => target.number)).toEqual([13, 14]);
    const done = pfWorkerStrip(route, "s1", task(inputs, { state: "done", boxes: [] }, { state: "выполнена" }))!;
    expect(done.finished).toBe(true);
    const last = pfWorkerStrip(route, "end", task([[15, "ТУТ на месте В", "1"]], { state: "ready", boxes: [box(15, "40")] }, { final: true }, "end"))!;
    expect(last.final).toBe(true);
    expect(last.targets).toEqual([]);
  });

  it("knows nothing about a block that is not in the scheme, and does not invent what the payload lacks (no task → no counts)", () => {
    expect(pfWorkerStrip(route, "nope", undefined)).toBeNull();
    const bare = pfWorkerStrip(PF_FIXTURE_6.route, "a6", undefined)!;
    expect(bare.sources.map((source) => [source.number, source.state, source.need])).toEqual([[2, "none", null], [3, "none", null]]);
    expect(bare.handOver).toBeNull();
  });
});

describe("PfWorkerStrip — the strip under the scheme", () => {
  it("writes «Получить» with the counts and «Сдать» with the amount and the target, and no names of people", () => {
    const sources: Array<[number, string, string]> = [[4, "Резка хвостов + лужение", "0.5"], [9, "Ветвь X5", "1"]];
    render(<PfWorkerStrip route={PF_REAL_16.route} blockKey="s1" progress={{ state: "wait", done: 0, total: 40 }}
      task={task(sources, { state: "waiting_stage", boxes: [box(4, "40")], source_position: 9, handed: "12", need: "40" })} />);
    const strip = screen.getByRole("group", { name: "Что взять и кому сдать" });
    expect(within(strip).getByText("Получить")).toBeInTheDocument();
    expect(strip).toHaveTextContent("ПФ 4 Резка хвостов + лужениеготово 40 штнужно 20 шт");
    expect(strip).toHaveTextContent("ПФ 5 Резка + обжим T-QX5510, зачистка — X7, X9пока нет");
    expect(strip).toHaveTextContent("ПФ 9 Ветвь X5 «D», сторона Аждёт: сдано 12 из 40 шт");
    expect(strip).toHaveTextContent("Сдать40 шт · сдано 0 из 40→ ПФ 15 «ТУТ на месте В»");
  });

  it("writes the product's handover as «в ОТК и на склад готовой продукции»", () => {
    render(<PfWorkerStrip route={PF_REAL_16.route} blockKey="end" task={task([[15, "ТУТ на месте В", "1"]], { state: "ready", boxes: [box(15, "40")] }, { final: true }, "end")} />);
    expect(screen.getByRole("group", { name: "Что взять и кому сдать" })).toHaveTextContent("→ в ОТК и на склад готовой продукции");
  });

  it("shows nothing for an unknown block and for a finished operation that hands nothing over", () => {
    const { container, rerender } = render(<PfWorkerStrip route={PF_REAL_16.route} blockKey="nope" task={undefined} />);
    expect(container).toBeEmptyDOMElement();
    rerender(<PfWorkerStrip route={PF_REAL_16.route} blockKey="s1" task={task([], { state: "done", boxes: [] }, { state: "выполнена" })} />);
    expect(screen.getByRole("group", { name: "Что взять и кому сдать" })).not.toHaveTextContent("Получить");
  });

  it("names who makes each source and who receives the output, with the neighbour's progress (макет 06)", () => {
    const near = (number: number, key: string, name: string, state: ProductionNeighbour["state"], done: string, people: string[]): ProductionNeighbour =>
      ({ number, key, name, state, done, required: "40", people });
    const neighbours = {
      sources: [near(2, "parts", "Трубки, оплётка, метки", "done", "40", ["Иванова А."]), near(3, "s1", "Сросток С1", "in_work", "18", ["Смирнова Е."])],
      consumers: [near(6, "end", "Жгут ЖД-1", "waiting", "0", ["Волков Д."])],
    };
    render(<PfWorkerStrip route={PF_FIXTURE_6.route} blockKey="a6"
      task={task([[2, "Трубки, оплётка, метки", "1"], [3, "Сросток С1", "1"]], { state: "waiting_stage", boxes: [box(2, "40")], source_position: 3, handed: "18", need: "40" }, { neighbours }, "a6")} />);
    const strip = screen.getByRole("group", { name: "Что взять и кому сдать" });
    expect(strip).toHaveTextContent("ПФ 3 Сросток С1— Смирнова Е., в работе 18 / 40в коробках пока нет");
    expect(strip).toHaveTextContent("ПФ 2 Трубки, оплётка, метки— Иванова А., сделано 40 / 40в коробках 40 шт");
    expect(strip).toHaveTextContent("→ ПФ 6 «Жгут ЖД-1»— Волков Д.");
    expect(within(strip).getByText("— Смирнова Е., в работе 18 / 40").getAttribute("title")?.replace(/\u00a0/g, " ")).toBe("Смирнова Е., в работе 18 / 40");
  });

  it("says «не назначен» in words when nobody is assigned, and folds a crowd into «+N»", () => {
    const neighbours = {
      sources: [{ number: 3, key: "s1", name: "Сросток С1", state: "unassigned" as const, done: "0", required: "40", people: [] }],
      consumers: [{ number: 6, key: "end", name: "Жгут ЖД-1", state: "unassigned" as const, done: "0", required: "40", people: [] }],
    };
    render(<PfWorkerStrip route={PF_FIXTURE_6.route} blockKey="a6" task={task([[3, "Сросток С1", "1"]], { state: "waiting_stage", boxes: [] }, { neighbours }, "a6")} />);
    const strip = screen.getByRole("group", { name: "Что взять и кому сдать" });
    expect(strip).toHaveTextContent("ПФ 3 Сросток С1— не назначен");
    expect(strip).toHaveTextContent("→ ПФ 6 «Жгут ЖД-1»— не назначен");
    expect([pfPeople([]), pfPeople(["А Б."]), pfPeople(["А Б.", "В Г."]), pfPeople(["А Б.", "В Г.", "Д Е."])])
      .toEqual(["не назначен", "А Б.", "А Б., В Г.", "А Б. +2"]);
  });

  it("formats quantities to a tenth with a comma", () => {
    expect([pfQty(40), pfQty(5.71428), pfQty(34.28568)]).toEqual(["40", "5,7", "34,3"]);
  });
});

describe("boxes against what is still to hand over (`remaining` of «Мои задания»)", () => {
  /** ПФ 4 «Ветвь A6» берёт ПФ 3 «Сросток С1» (`per` штук на одну); сдать `required`, осталось `remaining`, в коробках `inBox`. */
  function strip(per: string, required: string, remaining: string | undefined, inBox: string | null) {
    const neighbours = { sources: [{ number: 3, key: "s1", name: "Сросток С1", state: "done" as const, done: "80", required: "80", people: ["Смирнова Е."] }], consumers: [] };
    const extra: Partial<ProductionOperation> = { neighbours, required_quantity: required, ...(remaining === undefined ? {} : { remaining }) };
    const view = render(<PfWorkerStrip route={PF_FIXTURE_6.route} blockKey="a6"
      task={task([[3, "Сросток С1", per]], { state: "assembly", boxes: inBox === null ? [] : [box(3, inBox)] }, extra, "a6")} />);
    const item = screen.getByText("Сросток С1").closest("li") as HTMLElement;
    const status = item.querySelector(".pfws-st");
    const result = { text: (item.textContent ?? "").replace(/\u00a0/g, " "), tone: status?.className.replace("pfws-st ", "") ?? "" };
    view.unmount();
    return result;
  }

  it("nothing consumed yet: the whole need is in the boxes — enough, one number", () => {
    expect(strip("1", "40", "40", "40")).toEqual({ text: "ПФ 3 Сросток С1— Смирнова Е., сделано 80 / 80в коробках 40 шт", tone: "tone-ok" });
  });

  it("partly consumed and enough: 18 of 80 handed over, 31 left in the boxes for the remaining 62 × 0,5 — no warning", () => {
    expect(strip("0.5", "80", "62", "31")).toEqual({ text: "ПФ 3 Сросток С1— Смирнова Е., сделано 80 / 80в коробках 31 шт", tone: "tone-ok" });
  });

  it("partly consumed and short: amber «в коробках 12 из 31 шт»", () => {
    expect(strip("0.5", "80", "62", "12")).toEqual({ text: "ПФ 3 Сросток С1— Смирнова Е., сделано 80 / 80в коробках 12 из 31 шт", tone: "tone-warn" });
  });

  it("two per product: 10 left to hand over needs 20 — 16 in the boxes is short, 20 is enough", () => {
    expect(strip("2", "40", "10", "16").text).toContain("в коробках 16 из 20 шт");
    expect(strip("2", "40", "10", "20")).toMatchObject({ tone: "tone-ok" });
  });

  it("after defects the server's remainder already counts them (reachable 37, processed 30 → 7): 7 is enough, 5 is short", () => {
    expect(strip("1", "40", "7", "7")).toMatchObject({ tone: "tone-ok" });
    expect(strip("1", "40", "7", "5").text).toContain("в коробках 5 из 7 шт");
  });

  it("nothing left to hand over: empty boxes are no alarm; no box yet with work left — «в коробках пока нет»", () => {
    expect(strip("1", "40", "0", null)).toEqual({ text: "ПФ 3 Сросток С1— Смирнова Е., сделано 80 / 80", tone: "" });
    expect(strip("1", "40", "12", null)).toMatchObject({ text: expect.stringContaining("в коробках пока нет"), tone: "tone-danger" });
  });

  it("without `remaining` (not «Мои задания») the need is the whole work, as before", () => {
    const model = pfWorkerStrip(PF_FIXTURE_6.route, "a6", task([[3, "Сросток С1", "0.5"]], { state: "assembly", boxes: [box(3, "31")] }, { required_quantity: "80" }, "a6"))!;
    expect(model.sources.find((source) => source.number === 3)).toMatchObject({ need: 40, state: "partial" });
  });
});
