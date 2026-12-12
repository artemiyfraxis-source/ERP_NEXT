import { describe, expect, it } from "vitest";
import type { EtkRoute } from "./api";
import { PF_FIXTURES, PF_FIXTURE_17, PF_FIXTURE_6, PF_REAL, PF_REAL_10, PF_REAL_10B, PF_REAL_12, PF_REAL_16, type PfFixture } from "./pfSchemeFixtures";
import { fitScale, PF_READABLE_SCALE, pfEdgePath, pfLabelCandidates, pfLinkLabel, pfSchemeGraph, pfSchemeLayout, pfSchemeView, pfTextWidth, type PfLayout,
  type PfOrientation } from "./pfSchemeLayout";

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

  it("стрелки разных источников не идут по одной линии (коридоры не совпадают) — кроме ствола комплектов", () => {
    // Три длинных входа в «d» мимо высокого «m»: два уходят на одну сторону: коридоры обязаны разойтись. Стрелки
    // комплектов в один блок через колонку — один ствол (T2R): им по одной линии можно.
    const nodes = [
      { key: "a", order: 1, width: 100, height: 40, kit: true }, { key: "b", order: 2, width: 100, height: 40, kit: true },
      { key: "c", order: 5, width: 100, height: 40, kit: true }, { key: "m", order: 3, width: 100, height: 120 }, { key: "d", order: 4, width: 100, height: 40 },
    ];
    const links = [{ from: "a", to: "m", kit: true }, { from: "m", to: "d" }, { from: "a", to: "d", kit: true }, { from: "b", to: "d", kit: true }, { from: "c", to: "d", kit: true }];
    for (const layout of [pfSchemeLayout(nodes, links), ...CASES.map((size) => pfSchemeView(PF_FIXTURES[size].route, VIEW_2560).layout)]) {
      const segments = layout.edges.flatMap((edge) => edge.points.slice(1).map((point, index) => ({ from: edge.from, kit: edge.kit, a: edge.points[index], b: point })));
      const shared = segments.flatMap((one, i) => segments.slice(i + 1).filter((two) => two.from !== one.from && !(one.kit && two.kit)).filter((two) => {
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
    // Телефон (TB): подписей у стрелок комплекта нет; у остальных — справа от точки входа.
    expect(pfSchemeView(PF_FIXTURE_6.route, VIEW_PHONE, { orientation: "TB", size: "phone" }).layout.edges.find((edge) => edge.label === "6 проводов ×6")!.labelAt).toBeNull();
    const nodes = [{ key: "a", order: 1, width: 168, height: 60 }, { key: "b", order: 2, width: 168, height: 60 }];
    const tb = pfSchemeLayout(nodes, [{ from: "a", to: "b", label: "ветвь" }], { orientation: "TB", gapMain: 34 }).edges[0];
    expect(tb.labelAt?.align).toBe("start");
    expect(tb.text).toBe("ветвь");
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
    // Поля ровные (24 сверху и снизу): легенда — строкой под окном, не поверх схемы.
    expect(fit.y).toBeCloseTo(24 + (524 - 200) / 2);
  });

  it("вписывает схемы на 3, 6 и 17 блоков в окно при 1366 и 2560 читаемым масштабом", () => {
    for (const [name, view] of [["1366", VIEW_1366], ["2560", VIEW_2560]] as const) for (const size of CASES) {
      const scheme = pfSchemeView(PF_FIXTURES[size].route, view);
      expect(scheme.fit.fits, `${size} при ${name}`).toBe(true);
      expect(scheme.fit.scale, `${size} при ${name}`).toBeGreaterThanOrEqual(PF_READABLE_SCALE);
      expect(scheme.layout.width * scheme.fit.scale).toBeLessThanOrEqual(view.width - 64 + 0.01);
      expect(scheme.layout.height * scheme.fit.scale).toBeLessThanOrEqual(view.height - 48 + 0.01);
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

/* ── T2R: формы настоящих карточек (тексты выдуманы, длины — как у настоящих) ── */

/** Холст схемы в листе ТК: 2560×1300 и 1366×768 (холст не ниже 460 при 768 по высоте, легенда — под холстом). */
const REAL_2560 = { width: 2420, height: 800 };
const REAL_1366 = { width: 1272, height: 460 };
const REAL_1600 = { width: 1500, height: 560 };
const REAL_1700 = { width: 1700, height: 640 };
const REAL_VIEWS = [REAL_2560, REAL_1600, REAL_1366];
const fitFor = (view: { width: number }) => ({ size: view.width > 1060 ? "wide" as const : "narrow" as const, fit: { max: view.width >= 1800 ? 1.4 : 1.15 } });
const REAL_ALL = Object.values(PF_REAL);

/** Подписи на схеме — прямоугольники (низ — `labelAt.y`, высота 15, ширина — оценка pfTextWidth). */
function labelAreas(layout: PfLayout) {
  return layout.edges.filter((edge) => edge.text && edge.labelAt).map((edge) => {
    const width = pfTextWidth(edge.text), at = edge.labelAt!;
    const x0 = at.align === "end" ? at.x - width : at.x;
    return { edge, x0, x1: x0 + width, y0: at.y - 15, y1: at.y };
  });
}

describe("схема на формах настоящих карточек (T2R)", () => {
  it("анонимные формы держат число блоков, операций в блоке и длины названий и подписей настоящих карточек", () => {
    const names = (fixture: PfFixture) => fixture.route.blocks.map((block) => block.name.length);
    const items = (fixture: PfFixture) => fixture.route.edges.map((edge) => (edge.item ?? "").length);
    const near = (got: number[], want: number[]) => got.length === want.length && got.every((value, index) => Math.abs(value - want[index]) <= 6);
    expect(PF_REAL_16.route.blocks.map((block) => block.ops.length)).toEqual([1, 1, 1, 1, 1, 1, 1, 1, 6, 7, 7, 6, 3, 3, 2, 2]);
    expect(near(names(PF_REAL_16), [27, 36, 32, 23, 41, 12, 13, 10, 23, 24, 23, 24, 12, 12, 14, 25])).toBe(true);
    expect(near(items(PF_REAL_16), [37, 30, 28, 28, 30, 28, 36, 14, 14, 14, 15, 14, 14, 15, 26, 26, 26, 26, 21, 22, 21, 22, 23, 24, 23, 24, 12, 12, 14])).toBe(true);
    expect(PF_REAL_10.route.blocks.map((block) => block.ops.length)).toEqual([1, 1, 1, 1, 1, 1, 5, 3, 2, 7]);
    expect(near(items(PF_REAL_10), [31, 37, 23, 32, 14, 14, 14, 27, 121, 29, 18, 14])).toBe(true);
    expect(PF_REAL_12.route.blocks.map((block) => block.ops.length)).toEqual([1, 1, 1, 1, 1, 1, 2, 3, 3, 3, 3, 2]);
    expect(near(items(PF_REAL_12), [86, 38, 32, 14, 23, 23, 24, 74, 27, 152, 49, 49, 22, 22, 22, 23, 17])).toBe(true);
    expect(Math.max(...items(PF_REAL_10B))).toBeGreaterThanOrEqual(200);
  });

  it("мир — только блоки и стрелки, от нуля: без пустых полей и без подписей; коридор в обход колонки — внутри мира", () => {
    for (const fixture of [...REAL_ALL, ...CASES.map((size) => PF_FIXTURES[size])]) for (const view of REAL_VIEWS) {
      const { layout } = pfSchemeView(fixture.route, view, fitFor(view));
      const xs = [...layout.blocks.flatMap((rect) => [rect.x, rect.x + rect.width]), ...layout.edges.flatMap((edge) => edge.points.map(([x]) => x))];
      const ys = [...layout.blocks.flatMap((rect) => [rect.y, rect.y + rect.height]), ...layout.edges.flatMap((edge) => edge.points.map(([, y]) => y))];
      const name = `${fixture.project} ${view.width}`;
      expect(Math.min(...xs), name).toBeCloseTo(0);
      expect(Math.min(...ys), name).toBeCloseTo(0);
      expect(Math.max(...xs), name).toBeCloseTo(layout.width);
      expect(Math.max(...ys), name).toBeCloseTo(layout.height);
    }
  });

  it("16 блоков: при 2560 — полные блоки читаемо, при 1366 — свёрнутые не мельче 0,7; масштаб заполняет окно по тесной стороне", () => {
    const big = pfSchemeView(PF_REAL_16.route, REAL_2560, fitFor(REAL_2560));
    expect(big.compact).toBe(false);
    expect(big.fit.scale).toBeGreaterThanOrEqual(0.8);
    const small = pfSchemeView(PF_REAL_16.route, REAL_1366, fitFor(REAL_1366));
    expect(small.compact).toBe(true);
    expect(small.fit.scale).toBeGreaterThanOrEqual(0.7);
    for (const [scheme, view] of [[big, REAL_2560], [small, REAL_1366], ...REAL_ALL.map((fixture) => [pfSchemeView(fixture.route, REAL_1600, fitFor(REAL_1600)), REAL_1600] as const)] as const) {
      const room = { width: view.width - 64, height: view.height - 48 };
      const used = Math.max(scheme.layout.width * scheme.fit.scale / room.width, scheme.layout.height * scheme.fit.scale / room.height);
      const max = view.width >= 1800 ? 1.4 : 1.15;
      if (scheme.fit.scale < max - 0.001) expect(used).toBeCloseTo(1, 2);
    }
  });

  it("10 блоков при 1366: вся схема в окне — блоки и стрелки внутри полей, ничего под легендой (она под окном)", () => {
    const scheme = pfSchemeView(PF_REAL_10.route, REAL_1366, fitFor(REAL_1366));
    const { scale, x, y } = scheme.fit;
    const points = [...scheme.layout.blocks.flatMap((rect) => [[rect.x, rect.y], [rect.x + rect.width, rect.y + rect.height]]), ...scheme.layout.edges.flatMap((edge) => edge.points)];
    points.forEach(([px, py]) => {
      expect(x + px * scale).toBeGreaterThanOrEqual(31.9);
      expect(x + px * scale).toBeLessThanOrEqual(REAL_1366.width - 31.9);
      expect(y + py * scale).toBeGreaterThanOrEqual(23.9);
      expect(y + py * scale).toBeLessThanOrEqual(REAL_1366.height - 23.9);
    });
  });

  it("высокая колонка комплектов — в две подколонки «ёлочкой», пока полные блоки так читаются; стрелки левой идут между блоками правой", () => {
    const scheme = pfSchemeView(PF_REAL_16.route, REAL_1700, fitFor(REAL_1700));
    expect(scheme.compact).toBe(false);
    expect(scheme.layout.split).toBe(true);
    expect(scheme.fit.scale).toBeGreaterThanOrEqual(PF_READABLE_SCALE);
    const kits = scheme.layout.blocks.filter((rect) => rect.column === 0);
    expect(new Set(kits.map((rect) => rect.x)).size).toBe(2);
    // По номеру ПФ: 1 слева, 2 справа ниже, 3 слева…
    const order = (key: string) => PF_REAL_16.route.blocks.findIndex((block) => block.key === key);
    kits.forEach((rect) => expect(rect.x === Math.min(...kits.map((item) => item.x))).toBe(order(rect.key) % 2 === 0));
    expect(crossings(scheme.layout)).toEqual([]);
    const plain = pfSchemeView(PF_REAL_16.route, REAL_1700, { ...fitFor(REAL_1700), compact: false });
    const tall = (layout: PfLayout) => Math.max(...layout.blocks.filter((rect) => rect.column === 0).map((rect) => rect.y + rect.height)) - Math.min(...layout.blocks.filter((rect) => rect.column === 0).map((rect) => rect.y));
    expect(tall(scheme.layout)).toBeLessThan(tall(pfSchemeLayout(PF_REAL_16.route.blocks.map((block, index) => ({ key: block.key, order: index + 1, width: 252, height: 77, kit: block.kit })), [])) * 0.7);
    expect(plain.layout.split).toBe(true); // и при «не сворачивать» — лучший из полных
  });

  it("порог читаемости 0,72: операции 13 px на экране — не мельче 9 px; ниже — блоки сворачиваются и берут масштаб крупнее", () => {
    expect(PF_READABLE_SCALE).toBe(0.72);
    expect(13 * (PF_READABLE_SCALE - 0.02)).toBeGreaterThanOrEqual(9);
    for (const fixture of REAL_ALL) for (const view of REAL_VIEWS) {
      const scheme = pfSchemeView(fixture.route, view, fitFor(view));
      if (!scheme.compact) expect(scheme.fit.scale, `${fixture.project} ${view.width}`).toBeGreaterThanOrEqual(PF_READABLE_SCALE);
    }
    // 16 блоков при 1366 раньше были полными на 61 % (операции 7,9 px) — теперь свёрнуты и крупнее.
    const small = pfSchemeView(PF_REAL_16.route, REAL_1366, fitFor(REAL_1366));
    expect(small.compact).toBe(true);
    expect(small.fit.scale).toBeGreaterThanOrEqual(PF_READABLE_SCALE);
  });

  it("видимая высота: свёрнутые комплекты в две подколонки, когда одна колонка не влезает на читаемом масштабе; ниже читаемого по высоте не мельчает", () => {
    const tall = { width: 1272, height: 460 }, low = { width: 1272, height: 310 };
    const one = pfSchemeView(PF_REAL_16.route, tall, { ...fitFor(tall), compact: true });
    const split = pfSchemeView(PF_REAL_16.route, low, fitFor(low));
    expect(one.layout.split).toBe(false);
    expect(split.compact).toBe(true);
    expect(split.layout.split).toBe(true);
    expect(split.fit.scale).toBeGreaterThanOrEqual(PF_READABLE_SCALE);
    // Совсем низкое окно: масштаб по высоте падает ниже читаемого — с heightFloor держится читаемый, схема выше окна.
    const squat = { width: 1272, height: 150 };
    const plain = pfSchemeView(PF_REAL_16.route, squat, fitFor(squat));
    expect(plain.fit.scale).toBeLessThan(PF_READABLE_SCALE);
    const floored = pfSchemeView(PF_REAL_16.route, squat, { ...fitFor(squat), heightFloor: true });
    expect(floored.fit.scale).toBeCloseTo(Math.min(PF_READABLE_SCALE, floored.fit.byWidth));
    expect(floored.fit.fits).toBe(false);
    expect(floored.layout.height * floored.fit.scale).toBeGreaterThan(squat.height - 48);
    // Хватает места — нижняя граница ничего не меняет.
    expect(pfSchemeView(PF_REAL_16.route, tall, { ...fitFor(tall), heightFloor: true }).fit.scale).toBe(pfSchemeView(PF_REAL_16.route, tall, fitFor(tall)).fit.scale);
  });

  it("подпись — только в своём промежутке перед потребителем: не на блоке, не на другой подписи, не шире промежутка", () => {
    for (const fixture of [...REAL_ALL, PF_FIXTURE_6]) for (const view of REAL_VIEWS) {
      const { layout } = pfSchemeView(fixture.route, view, fitFor(view));
      const areas = labelAreas(layout);
      const name = `${fixture.project} ${view.width}`;
      const rect = new Map(layout.blocks.map((item) => [item.key, item]));
      areas.forEach((area, index) => {
        layout.blocks.forEach((block) => {
          const over = area.x0 < block.x + block.width && block.x < area.x1 && area.y0 < block.y + block.height && block.y < area.y1;
          expect(over, `${name}: «${area.edge.text}» на ${block.key}`).toBe(false);
        });
        areas.slice(index + 1).forEach((other) => {
          const over = area.x0 < other.x1 && other.x0 < area.x1 && area.y0 < other.y1 && other.y0 < area.y1;
          expect(over, `${name}: «${area.edge.text}» на «${other.edge.text}»`).toBe(false);
        });
        const target = rect.get(area.edge.to)!;
        const channel = layout.channels[target.column - 1];
        expect(area.x0, `${name}: «${area.edge.text}» левее промежутка`).toBeGreaterThanOrEqual(channel.from);
        expect(area.x1).toBeLessThanOrEqual(target.x);
      });
    }
  });

  it("длинная подпись сокращается до главного или прячется; полная остаётся в `label`", () => {
    const { layout } = pfSchemeView(PF_REAL_12.route, REAL_1366, fitFor(REAL_1366));
    const long = layout.edges.find((edge) => edge.label.length > 140)!;
    expect(long.text === "" || long.text.length < 20).toBe(true);
    expect(long.label.length).toBeGreaterThan(140);
    const item = new Map(PF_REAL_12.route.edges.map((edge) => [`${edge.from}>${edge.to}`, edge]));
    layout.edges.filter((edge) => edge.text).forEach((edge) => {
      const source = item.get(`${edge.from}>${edge.to}`)!;
      expect(pfLabelCandidates(source.item ?? "", source.per_unit).includes(edge.text) || edge.trunk).toBe(true);
    });
  });

  it("подписи макета 02 («6 проводов», «метка A6», «оплётка», «трубки ТУТ») видны целиком при 1366 и 2560", () => {
    for (const view of [VIEW_1366, VIEW_2560, REAL_1366]) {
      const { layout } = pfSchemeView(PF_FIXTURE_6.route, view, fitFor(view));
      const shown = layout.edges.filter((edge) => edge.label).map((edge) => edge.text);
      expect(shown, `${view.width}`).toEqual(expect.arrayContaining(["6 проводов ×6", "трубки ТУТ", "метка A6", "метка B3", "оплётка"]));
    }
  });

  it("у свёрнутых блоков стрелки комплекта без подписей; стрелки комплекта в блок через колонку — одним стволом через ближайший промежуток", () => {
    const small = pfSchemeView(PF_REAL_16.route, REAL_1366, fitFor(REAL_1366)).layout;
    expect(small.edges.filter((edge) => edge.kit).every((edge) => !edge.text)).toBe(true);
    const { layout } = pfSchemeView(PF_REAL_16.route, REAL_2560, fitFor(REAL_2560));
    const far = layout.edges.filter((edge) => edge.trunk);
    expect(far.map((edge) => `${edge.from}>${edge.to}`).sort()).toEqual(["k4>s1", "k4>s2", "k5>s1", "tubes>hs", "tubes>s1", "tubes>s2"]);
    const ends = new Map<string, string>();
    far.forEach((edge) => {
      const end = edge.points[edge.points.length - 1].join(",");
      expect(ends.get(edge.to) ?? end, `ствол в ${edge.to}`).toBe(end);
      ends.set(edge.to, end);
    });
    // Ствол подписан один раз: «из N комплектов» или полный перечень.
    expect(far.filter((edge) => edge.to === "s1" && edge.text).length).toBeLessThanOrEqual(1);
    // Ни один ствол не обходит схему: точки — в пределах блоков по высоте.
    const top = Math.min(...layout.blocks.map((rect) => rect.y)), bottom = Math.max(...layout.blocks.map((rect) => rect.y + rect.height));
    far.forEach((edge) => edge.points.forEach(([, y]) => { expect(y).toBeGreaterThanOrEqual(top); expect(y).toBeLessThanOrEqual(bottom); }));
    expect(crossings(layout)).toEqual([]);
    // Больше трёх комплектов — одна общая шина в первом промежутке.
    expect(layout.channels[0].lanes.filter((lane) => lane.key.startsWith("kit:")).map((lane) => lane.key)).toEqual(["kit:bus"]);
  });
});

describe("вид схемы не дрожит у порога", () => {
  it("окно, дрогнувшее на 1 px у порога «полные / свёрнутые», вид не переключает", () => {
    // Высота окна, при которой схема переходит в полные блоки, — порог.
    const sizes = (height: number) => ({ width: 4000, height });
    let edge = 0;
    for (let height = 300; height < 2000; height += 1) {
      if (pfSchemeView(PF_REAL_16.route, sizes(height), { fit: { max: 1.4 } }).compact === false) { edge = height; break; }
    }
    expect(edge).toBeGreaterThan(0);
    // Без прошлого вида переход — ровно на пороге; с прошлым видом колебание ±1 px его не меняет.
    let mode = pfSchemeView(PF_REAL_16.route, sizes(edge), { fit: { max: 1.4 } });
    const seen = new Set<string>();
    for (let step = 0; step < 12; step += 1) {
      const height = edge + (step % 2 ? -1 : 0);
      mode = pfSchemeView(PF_REAL_16.route, sizes(height), { fit: { max: 1.4 }, previous: { compact: mode.compact, split: mode.layout.split } });
      seen.add(`${mode.compact}|${mode.layout.split}`);
    }
    expect(seen.size).toBe(1);
    let folded = pfSchemeView(PF_REAL_16.route, sizes(edge - 1), { fit: { max: 1.4 } });
    const seenFolded = new Set<string>();
    for (let step = 0; step < 12; step += 1) {
      folded = pfSchemeView(PF_REAL_16.route, sizes(edge - 1 + (step % 2)), { fit: { max: 1.4 }, previous: { compact: folded.compact, split: folded.layout.split } });
      seenFolded.add(`${folded.compact}|${folded.layout.split}`);
    }
    expect(seenFolded.size).toBe(1);
  });
});

describe("сокращение подписи стрелки", () => {
  it("полная → первый пункт перечня и «…» → сколько (сумма одной единицы, ×N) → первая часть и «…»", () => {
    expect(pfLabelCandidates("МС 0,5 синий, оранжевый — 2 шт")).toEqual(["МС 0,5 синий, оранжевый — 2 шт", "2 шт"]);
    // Множитель — только из per_unit стрелки, никогда из текста пункта: здесь ×3 только у ТТК.
    expect(pfLabelCandidates("НВ4 ×1, ТТК 8/2 ×3")).toEqual(["НВ4 ×1, ТТК 8/2 ×3", "НВ4 ×1…"]);
    expect(pfLabelCandidates("НВ4 ×1, ТТК 8/2 ×3").some((text) => text === "×3")).toBe(false);
    expect(pfLabelCandidates("метка A6", 2)).toEqual(["метка A6 ×2", "×2"]);
    expect(pfLabelCandidates("Маркировка «A» — 1 шт", 3)).toEqual(["Маркировка «A» — 1 шт ×3", "1 шт ×3"]);
    expect(pfLabelCandidates("", 3)).toEqual(["×3"]);
    // Сумма — только одного и того же (одно название, одна единица); разное — «N поз.», единицы не смешиваются.
    expect(pfLabelCandidates("МС 0,35 синий — 1 шт, МС 0,35 синий — 2 шт")).toEqual(["МС 0,35 синий — 1 шт, МС 0,35 синий — 2 шт", "МС 0,35 синий — 1 шт, …", "3 шт"]);
    expect(pfLabelCandidates("МС 0,35 синий — 2 шт, ТТК 3/1 — 2 шт")).toEqual(["МС 0,35 синий — 2 шт, ТТК 3/1 — 2 шт", "МС 0,35 синий — 2 шт, …", "2 поз."]);
    expect(pfLabelCandidates("МС 0,35 синий — 1 шт, МС 0,35 оранжевый — 1 шт")).toEqual(["МС 0,35 синий — 1 шт, МС 0,35 оранжевый — 1 шт", "МС 0,35 синий — 1 шт, …", "2 поз."]);
    expect(pfLabelCandidates("Провод — 2 м, Провод — 1 шт")).toEqual(["Провод — 2 м, Провод — 1 шт", "Провод — 2 м, …", "2 поз."]);
    expect(pfLabelCandidates("Ветвь X5 «D», сторона А")).toEqual(["Ветвь X5 «D», сторона А", "Ветвь X5 «D»…"]);
    expect(pfLabelCandidates("оплётка")).toEqual(["оплётка"]);
    // Число в названии («— 8 разъёмов») — не количество.
    expect(pfLabelCandidates("Ветвь X1 «ПИТ», сторона А — 8 разъёмов")).toEqual(["Ветвь X1 «ПИТ», сторона А — 8 разъёмов", "Ветвь X1 «ПИТ»…"]);
    expect(pfLabelCandidates("")).toEqual([]);
  });

  it("ширина подписи без DOM растёт с текстом и учитывает поля", () => {
    expect(pfTextWidth("")).toBe(8);
    expect(pfTextWidth("2 шт")).toBeLessThan(pfTextWidth("Маркировка «D» — 1 шт"));
    expect(pfTextWidth("6 проводов ×6")).toBeGreaterThan(70);
  });
});
