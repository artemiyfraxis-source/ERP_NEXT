import { describe, expect, it } from "vitest";
import type { EtkRoute } from "./api";
import { PF_FIXTURES, PF_FIXTURE_17, PF_FIXTURE_6 } from "./pfSchemeFixtures";
import { fitScale, PF_READABLE_SCALE, pfEdgePath, pfLinkLabel, pfSchemeGraph, pfSchemeLayout, pfSchemeView, type PfLayout, type PfOrientation } from "./pfSchemeLayout";

/** Холст схемы в окне ЭТК (окно 96 % ширины без шапки, вкладок, панели и низа) при экранах макета. */
const VIEW_1366 = { width: 1300, height: 500 };
const VIEW_2560 = { width: 2440, height: 1000 };
const VIEW_PHONE = { width: 390, height: 640 };

const CASES = [3, 6, 17] as const;

function manualRoute(): EtkRoute {
  // Ручная схема: технолог переставил операции — у «Ветвь 2» первая 02 при порядке работы 07, 02; блоки в ответе
  // могут прийти в любом порядке, номер всё равно по первой операции.
  const block = (key: string, name: string, ops: number[], extra: Partial<EtkRoute["blocks"][number]> = {}) => ({
    key, name, ops, final: false, components: [], outputs: 1, inputs: 0, minutes: 0, unit_minutes: 1, rolled_minutes: 0, rolled_ops: 0, ...extra,
  });
  return {
    source: "manual", final: "end",
    blocks: [
      block("end", "Изделие", [9], { final: true }),
      block("b3", "Ветвь 3", [5, 6]),
      block("b1", "Ветвь 1", [8, 1]),
      block("b2", "Ветвь 2", [7, 2]),
      block("join", "Сросток", [3, 4]),
    ],
    edges: [
      { from: "b3", to: "join", per_unit: 1 }, { from: "b1", to: "join", per_unit: 1 }, { from: "b2", to: "join", per_unit: 2 },
      { from: "join", to: "end", per_unit: 1 },
    ],
  };
}

/** Отрезок ломаной заходит внутрь прямоугольника (касание границы — не заход). */
function segmentEnters(a: [number, number], b: [number, number], rect: { x: number; y: number; width: number; height: number }): boolean {
  const e = 0.5;
  const [x1, x2] = [Math.min(a[0], b[0]), Math.max(a[0], b[0])], [y1, y2] = [Math.min(a[1], b[1]), Math.max(a[1], b[1])];
  return x2 > rect.x + e && x1 < rect.x + rect.width - e && y2 > rect.y + e && y1 < rect.y + rect.height - e;
}

function crossings(layout: PfLayout): string[] {
  const found: string[] = [];
  layout.edges.forEach((edge) => edge.points.slice(1).forEach((point, index) => {
    const from = edge.points[index];
    layout.blocks.forEach((rect) => { if (segmentEnters(from, point, rect)) found.push(`${edge.from}→${edge.to} через ${rect.key}`); });
  }));
  return found;
}

function overlaps(layout: PfLayout): string[] {
  const found: string[] = [];
  layout.channels.forEach((channel, index) => channel.lanes.forEach((a, i) => channel.lanes.slice(i + 1).forEach((b) => {
    const share = a.lo <= b.hi + 10 && b.lo <= a.hi + 10;
    if (share && Math.abs(a.at - b.at) < 4) found.push(`промежуток ${index}: ${a.key} и ${b.key}`);
  })));
  return found;
}

describe("граф схемы ПФ", () => {
  it("даёт блоки по номеру ПФ, уровни колонками и подписи стрелок: что передаётся, иначе «×N на изделие»", () => {
    const graph = pfSchemeGraph(manualRoute());
    expect(graph.nodes.map((node) => `${node.number} ${node.key} L${node.level}`)).toEqual(["1 b1 L1", "2 b2 L1", "3 join L2", "4 b3 L1", "5 end L3"]);
    expect(graph.links.find((link) => link.from === "b2")?.label).toBe("×2");
    expect(graph.nodes.find((node) => node.key === "b2")?.perProduct).toBe(2);
    expect(pfSchemeGraph(PF_FIXTURE_6.route).links.find((link) => link.from === "wires")).toMatchObject({ kit: true, label: "6 проводов ×6" });
    expect(pfLinkLabel({ item: "НВ4 0,5 красный ×1; ТТК 8/2 ×2", per_unit: 1 })).toBe("НВ4 0,5 красный, ТТК 8/2 ×2");
    expect(pfLinkLabel({ per_unit: 1 })).toBe("");
    // Множитель стрелки не пропадает и при подписи.
    expect(pfLinkLabel({ item: "метка A6", per_unit: 2 })).toBe("метка A6 ×2");
    expect(pfLinkLabel({ item: "НВ4 ×2; ТТК 8/2", per_unit: 3 })).toBe("НВ4 ×2, ТТК 8/2 · ×3");
  });

  it("пишет множитель блока как его понимает сервер — штук на одну штуку следующего блока, без умножения по цепочке", () => {
    const block = (key: string, ops: number[], extra: Record<string, unknown> = {}) =>
      ({ key, name: key, ops, final: false, components: [], outputs: 1, inputs: 0, minutes: 0, unit_minutes: 0, rolled_minutes: 0, rolled_ops: 0, ...extra });
    const text = (route: unknown) => Object.fromEntries(pfSchemeGraph(route as EtkRoute).nodes.map((node) => [node.key, node.perText]));
    // A → B (×2) → изделие (×3): A — «×2 на ПФ 2», B — «×3 на изделие» (не ×6).
    const chain = { final: "end", blocks: [block("a", [1]), block("b", [2]), block("end", [3], { final: true })],
      edges: [{ from: "a", to: "b", per_unit: 2 }, { from: "b", to: "end", per_unit: 3 }] };
    expect(text(chain)).toEqual({ a: "×2 на ПФ 2", b: "×3 на изделие", end: "" });
    // Разные множители на стрелках — у блока «разное», числа — у стрелок.
    const mixed = { final: "end", blocks: [block("a", [1]), block("b", [2]), block("end", [3], { final: true })],
      edges: [{ from: "a", to: "b", per_unit: 2 }, { from: "a", to: "end", per_unit: 4 }, { from: "b", to: "end", per_unit: 1 }] };
    expect(text(mixed).a).toBe("× разное — см. стрелки");
    expect(pfSchemeGraph(mixed as unknown as EtkRoute).links.filter((link) => link.from === "a").map((link) => link.label)).toEqual(["×2", "×4"]);
    // Множителя нет (старая карточка) или 1 — ничего.
    expect(text({ ...chain, edges: [{ from: "a", to: "b", per_unit: 0 }, { from: "b", to: "end", per_unit: 1 }] })).toEqual({ a: "", b: "", end: "" });
  });

  it("берёт «×N на изделие» блока из самой схемы, а не суммой по путям: ромб комплект → сросток → две ветви → изделие", () => {
    const block = (key: string, ops: number[], extra: Record<string, unknown> = {}) =>
      ({ key, name: key, ops, final: false, components: [], outputs: 1, inputs: 0, minutes: 0, unit_minutes: 0, rolled_minutes: 0, rolled_ops: 0, ...extra });
    const diamond = { blocks: [block("kit", [1], { kit: true }), block("splice", [2]), block("a", [3]), block("b", [4]), block("end", [5], { final: true })],
      edges: [{ from: "kit", to: "splice", per_unit: 1 }, { from: "splice", to: "a", per_unit: 1 }, { from: "splice", to: "b", per_unit: 1 },
        { from: "a", to: "end", per_unit: 1 }, { from: "b", to: "end", per_unit: 1 }] } as unknown as EtkRoute;
    const per = (route: EtkRoute) => Object.fromEntries(pfSchemeGraph(route).nodes.map((node) => [node.key, node.perProduct]));
    // Сросток питает две ветви — он всё равно один; комплект — один набор.
    expect(per(diamond)).toEqual({ kit: 1, splice: 1, a: 1, b: 1, end: 1 });
    // Демо 708К.2 КБ1: два комплекта (провода, трубки) → сросток → две ветви → изделие — нигде не «×2».
    const shape708 = { ...diamond, blocks: [block("cut", [1], { kit: true }), block("tubes", [2], { kit: true }), block("s1", [3, 4, 5]),
      block("x1", [6, 7]), block("x2", [8, 9]), block("end", [10], { final: true })],
    edges: [{ from: "cut", to: "s1", per_unit: 1 }, { from: "tubes", to: "s1", per_unit: 1 }, { from: "s1", to: "x1", per_unit: 1 },
      { from: "s1", to: "x2", per_unit: 1 }, { from: "x1", to: "end", per_unit: 1 }, { from: "x2", to: "end", per_unit: 1 }] } as unknown as EtkRoute;
    expect(Object.values(per(shape708)).every((value) => value === 1)).toBe(true);
    // Технолог задал «на изделие ×6» на стрелке комплекта — «×6» у блока (макет 02).
    expect(per(PF_FIXTURE_6.route)).toMatchObject({ wires: 6, parts: 1, s1: 1, a6: 1, b3: 1 });
    // Разные значения на стрелках — у блока не пишется, число — у стрелок.
    expect(per({ ...diamond, edges: diamond.edges.map((edge) => (edge.from === "splice" && edge.to === "b" ? { ...edge, per_unit: 2 } : edge)) }).splice).toBe(1);
  });
});

describe("раскладка схемы ПФ", () => {
  it("ставит блоки колонки по номеру ПФ — и у ручной схемы с переставленными операциями", () => {
    const view = pfSchemeView(manualRoute(), VIEW_1366);
    const first = view.layout.blocks.filter((rect) => rect.column === 0).sort((a, b) => a.y - b.y).map((rect) => rect.key);
    expect(first).toEqual(["b1", "b2", "b3"]);
    const big = pfSchemeView(PF_FIXTURE_17.route, VIEW_2560);
    const branches = big.layout.blocks.filter((rect) => rect.column === 1).sort((a, b) => a.y - b.y).map((rect) => rect.key);
    expect(branches).toEqual(["brA1", "brA2", "brA3", "brA4", "brB1", "brB2", "brB3", "brB4"]);
  });

  it("колонки — уровни: каждая стрелка идёт вперёд, блоки колонки не налезают друг на друга", () => {
    for (const orientation of ["LR", "TB"] as PfOrientation[]) for (const size of CASES) {
      const { layout } = pfSchemeView(PF_FIXTURES[size].route, VIEW_2560, { orientation });
      const rect = new Map(layout.blocks.map((item) => [item.key, item]));
      layout.edges.forEach((edge) => {
        const s = rect.get(edge.from)!, t = rect.get(edge.to)!;
        if (orientation === "LR") expect(s.x + s.width).toBeLessThan(t.x);
        else expect(s.y + s.height).toBeLessThan(t.y);
      });
      layout.blocks.forEach((a, i) => layout.blocks.slice(i + 1).forEach((b) => {
        expect(segmentEnters([a.x, a.y], [a.x + a.width, a.y + a.height], b) && segmentEnters([b.x, b.y], [b.x + b.width, b.y + b.height], a)).toBe(false);
      }));
    }
  });

  it("стрелки ортогональные, начинаются на источнике, кончаются на потребителе и не заходят в блоки", () => {
    for (const orientation of ["LR", "TB"] as PfOrientation[]) for (const size of CASES) for (const compact of [false, true]) {
      const { layout } = pfSchemeView(PF_FIXTURES[size].route, VIEW_2560, { orientation, compact });
      expect(crossings(layout), `${size} ${orientation} ${compact}`).toEqual([]);
      const rect = new Map(layout.blocks.map((item) => [item.key, item]));
      layout.edges.forEach((edge) => {
        edge.points.slice(1).forEach((point, index) => {
          const from = edge.points[index];
          expect(point[0] === from[0] || point[1] === from[1]).toBe(true);
        });
        const s = rect.get(edge.from)!, t = rect.get(edge.to)!, [start, end] = [edge.points[0], edge.points[edge.points.length - 1]];
        if (orientation === "LR") { expect(start[0]).toBeCloseTo(s.x + s.width); expect(end[0]).toBeCloseTo(t.x); }
        else { expect(start[1]).toBeCloseTo(s.y + s.height); expect(end[1]).toBeCloseTo(t.y); }
      });
    }
  });

  it("стрелки через несколько колонок обходят блоки по коридору (комплект 6-блочной схемы идёт до изделия)", () => {
    const { layout } = pfSchemeView(PF_FIXTURE_6.route, VIEW_2560);
    const long = layout.edges.find((edge) => edge.from === "parts" && edge.to === "end")!;
    expect(long.points.length).toBeGreaterThanOrEqual(4);
    expect(crossings({ ...layout, edges: [long] })).toEqual([]);
  });

  it("дорожки одного промежутка не накладываются; стрелки комплекта идут одной шиной", () => {
    for (const orientation of ["LR", "TB"] as PfOrientation[]) for (const size of CASES) {
      const { layout } = pfSchemeView(PF_FIXTURES[size].route, VIEW_1366, { orientation });
      expect(overlaps(layout), `${size} ${orientation}`).toEqual([]);
    }
    const { layout } = pfSchemeView(PF_FIXTURE_17.route, VIEW_2560);
    expect(layout.channels[0].lanes.map((lane) => lane.key)).toEqual(["kit:kit"]);
  });

  it("стрелки разных источников не идут по одной линии (коридоры не совпадают)", () => {
    // Три длинных входа в «d» мимо высокого «m»: два уходят на одну сторону: коридоры обязаны разойтись.
    const nodes = [
      { key: "a", order: 1, width: 100, height: 40, kit: true }, { key: "b", order: 2, width: 100, height: 40, kit: true },
      { key: "c", order: 5, width: 100, height: 40, kit: true }, { key: "m", order: 3, width: 100, height: 120 }, { key: "d", order: 4, width: 100, height: 40 },
    ];
    const links = [{ from: "a", to: "m", kit: true }, { from: "m", to: "d" }, { from: "a", to: "d", kit: true }, { from: "b", to: "d", kit: true }, { from: "c", to: "d", kit: true }];
    for (const layout of [pfSchemeLayout(nodes, links), ...CASES.map((size) => pfSchemeView(PF_FIXTURES[size].route, VIEW_2560).layout)]) {
      const segments = layout.edges.flatMap((edge) => edge.points.slice(1).map((point, index) => ({ from: edge.from, a: edge.points[index], b: point })));
      const shared = segments.flatMap((one, i) => segments.slice(i + 1).filter((two) => two.from !== one.from).filter((two) => {
        const flat = (s: typeof one, axis: 0 | 1) => Math.abs(s.a[axis] - s.b[axis]) < 0.01;
        for (const axis of [0, 1] as const) {
          const other = axis === 0 ? 1 : 0;
          if (flat(one, axis) && flat(two, axis) && Math.abs(one.a[axis] - two.a[axis]) < 0.01) {
            const [l1, h1] = [Math.min(one.a[other], one.b[other]), Math.max(one.a[other], one.b[other])];
            const [l2, h2] = [Math.min(two.a[other], two.b[other]), Math.max(two.a[other], two.b[other])];
            if (Math.min(h1, h2) - Math.max(l1, l2) > 1) return true;
          }
        }
        return false;
      }).map((two) => `${one.from} и ${two.from}`));
      expect(shared).toEqual([]);
    }
  });

  it("много стрелок в одном промежутке — промежуток шире, дорожки всё равно раздельные", () => {
    const keys = Array.from({ length: 30 }, (_, index) => `s${index}`);
    const nodes = [...keys.map((key, index) => ({ key, order: index + 1, width: 100, height: 20 })), { key: "t", order: 99, width: 100, height: 20 }];
    const layout = pfSchemeLayout(nodes, keys.map((key) => ({ from: key, to: "t" })), { gapMain: 40, gapCross: 4 });
    expect(overlaps(layout)).toEqual([]);
    expect(layout.channels[0].to - layout.channels[0].from).toBeGreaterThan(40);
  });

  it("подпись стрелки — у входа в потребитель: слева от него в LR, справа от точки в TB", () => {
    const lr = pfSchemeView(PF_FIXTURE_6.route, VIEW_2560).layout.edges.find((edge) => edge.label === "6 проводов ×6")!;
    const end = lr.points[lr.points.length - 1];
    expect(lr.labelAt).toEqual({ x: end[0] - 6, y: end[1] - 2, align: "end" });
    const tb = pfSchemeView(PF_FIXTURE_6.route, VIEW_PHONE, { orientation: "TB", size: "phone" }).layout.edges.find((edge) => edge.label === "6 проводов ×6")!;
    expect(tb.labelAt?.align).toBe("start");
    expect(pfSchemeView(PF_FIXTURE_6.route, VIEW_2560).layout.edges.find((edge) => edge.from === "s1")?.labelAt).toBeNull();
  });

  it("путь SVG скругляет углы и годится для строки SVG", () => {
    expect(pfEdgePath([[0, 0], [20, 0], [20, 30], [40, 30]])).toBe("M0,0 L13,0 Q20,0 20,7 L20,23 Q20,30 27,30 L40,30");
    expect(pfEdgePath([[0, 0], [40, 0]])).toBe("M0,0 L40,0");
  });

  it("TB — та же схема сверху вниз: колонки становятся рядами", () => {
    const lr = pfSchemeView(PF_FIXTURE_6.route, VIEW_2560).layout;
    const tb = pfSchemeView(PF_FIXTURE_6.route, VIEW_2560, { orientation: "TB" }).layout;
    expect(tb.orientation).toBe("TB");
    const column = (layout: PfLayout) => new Map(layout.blocks.map((rect) => [rect.key, rect.column]));
    expect(column(tb)).toEqual(column(lr));
    expect(tb.height).toBeGreaterThan(tb.width);
    expect(lr.width).toBeGreaterThan(lr.height);
  });
});

describe("вписать в окно", () => {
  it("масштаб в границах 0,3…1,4 и схема по центру", () => {
    expect(fitScale({ width: 100, height: 50 }, { width: 2000, height: 1000 }).scale).toBe(1.4);
    const tiny = fitScale({ width: 10000, height: 100 }, { width: 1000, height: 500 });
    expect(tiny).toMatchObject({ scale: 0.3, fits: false });
    const fit = fitScale({ width: 1000, height: 200 }, { width: 1064, height: 572 });
    expect(fit.scale).toBeCloseTo(1);
    expect(fit.x).toBeCloseTo(32);
    expect(fit.y).toBeCloseTo(24 + (500 - 200) / 2);
  });

  it("вписывает схемы на 3, 6 и 17 блоков в окно при 1366 и 2560 читаемым масштабом", () => {
    for (const [name, view] of [["1366", VIEW_1366], ["2560", VIEW_2560]] as const) for (const size of CASES) {
      const scheme = pfSchemeView(PF_FIXTURES[size].route, view);
      expect(scheme.fit.fits, `${size} при ${name}`).toBe(true);
      expect(scheme.fit.scale, `${size} при ${name}`).toBeGreaterThanOrEqual(PF_READABLE_SCALE);
      expect(scheme.layout.width * scheme.fit.scale).toBeLessThanOrEqual(view.width - 64 + 0.01);
      expect(scheme.layout.height * scheme.fit.scale).toBeLessThanOrEqual(view.height - 72 + 0.01);
    }
  });

  it("сворачивает блоки только когда полные не читаются: 17 блоков при 1366 — да, при 2560 и 3/6 блоков — нет", () => {
    expect(pfSchemeView(PF_FIXTURE_17.route, VIEW_1366).compact).toBe(true);
    expect(pfSchemeView(PF_FIXTURE_17.route, VIEW_2560).compact).toBe(false);
    for (const size of [3, 6] as const) for (const view of [VIEW_1366, VIEW_2560]) expect(pfSchemeView(PF_FIXTURES[size].route, view).compact).toBe(false);
    expect(pfSchemeView(PF_FIXTURE_17.route, VIEW_1366, { compact: false }).compact).toBe(false);
    expect(pfSchemeView(PF_FIXTURE_6.route, VIEW_2560, { compact: true }).layout.blocks.every((rect) => rect.height === 32)).toBe(true);
  });

  it("берёт размеры блоков, измеренные экраном", () => {
    const sizes = new Map(PF_FIXTURE_6.route.blocks.map((block) => [block.key, { width: 300, height: 140 }]));
    const { layout } = pfSchemeView(PF_FIXTURE_6.route, VIEW_2560, { sizes });
    expect(layout.blocks.every((rect) => rect.width === 300 && rect.height === 140)).toBe(true);
    expect(crossings(layout)).toEqual([]);
  });
});
