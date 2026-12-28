import { describe, expect, it } from "vitest";
import { etkDrawHarness, type EtkHousing, type EtkTopologyData } from "./etkDraw";

/* Подписи пучков схемы жгута («10 пров. · 440 мм») не закрыты чужим пучком или разъёмом — на экране и в печати один рисунок.
   Проверка читает готовый SVG и не знает, как место выбрано: пучок — точки его кривой с толщиной линии, подпись — подложка. */

type Rect = { x: number; y: number; w: number; h: number };
type Path = { dots: Array<{ x: number; y: number }>; half: number };
const HOUSING: EtkHousing = { title: "JST XH", art: "XHP-2", rows: 1, cols: 2, n: 2, kind: "grid", color: "#efe6cf", latch: "ramp", roof: { kind: "latch", at: "center", src: "JST eXH, Housing" },
  cavity: "square", labels: null, grid: [[1, 2]], round: null, conf: "medium", note: "", pitch: 2.5 };
const COLORS = ["красный", "черный", "белый", "синий", "зелёный", "жёлтый"];

/** Одинаковые жгуты при каждом прогоне. */
function random(seed: number) {
  let state = seed;
  return (count: number) => { state = (state * 1103515245 + 12345) % 2147483648; return Math.floor((state / 2147483648) * count); };
}

/** Жгут, как его раскладывает сервер: сторона А → сростки → сторона Б, часть пучков — мимо сростков. */
function harness(seed: number): EtkTopologyData {
  const next = random(seed), connectors = 2 + next(7), splices = next(4), left = 1 + next(connectors - 1);
  const housing = next(4) ? HOUSING : undefined;
  const nodes = [
    ...Array.from({ length: left }, (_, at) => ({ id: `A${at}`, conn: `1740${at}-2`, side: "A", depth: 0, housing })),
    ...Array.from({ length: splices }, (_, at) => ({ id: `S${at}`, conn: `Сростки ×${at + 1}`, kind: "splice", depth: 1 })),
    ...Array.from({ length: connectors - left }, (_, at) => ({ id: `B${at}`, conn: `1741${at}-2`, side: "B", depth: splices ? 2 : 1, housing })),
  ];
  const edges: Array<Record<string, unknown>> = [], seen = new Set<string>();
  const edge = (from: string, to: string) => {
    if (seen.has(from + to)) return;
    seen.add(from + to);
    const count = 1 + next(20);
    edges.push({ from, to, count, wires: Array.from({ length: Math.min(count, 1 + next(8)) }, (_, at) => COLORS[at % COLORS.length]), length: next(3) ? 10 + next(9990) : 0 });
  };
  const of = (side: string) => nodes.filter((node) => node.id.startsWith(side)).map((node) => node.id);
  const a = of("A"), s = of("S"), b = of("B");
  if (s.length) { a.forEach((id) => edge(id, s[next(s.length)])); b.forEach((id) => edge(s[next(s.length)], id)); }
  if (!s.length || next(2)) b.forEach((id) => edge(a[next(a.length)], id));
  return { nodes, edges } as unknown as EtkTopologyData;
}

function read(svg: string) {
  const num = (text: string, name: string) => Number(new RegExp(` ${name}="([-\\d.]+)"`).exec(text)![1]);
  const rect = (text: string): Rect => ({ x: num(text, "x"), y: num(text, "y"), w: num(text, "width"), h: num(text, "height") });
  const bundles = [...svg.matchAll(/<path d="M([-\d.]+),([-\d.]+) C([-\d.]+),[-\d.]+ [-\d.]+,[-\d.]+ ([-\d.]+),([-\d.]+)" fill="none" stroke="#17272b" stroke-width="([\d.]+)" stroke-linecap="round"\/>/g)].map((found): Path => {
    const [x1, y1, mx, x2, y2, width] = found.slice(1).map(Number);
    return { half: width / 2, dots: Array.from({ length: 401 }, (_, at) => {
      const t = at / 400, u = 1 - t, middle = 3 * u * u * t + 3 * u * t * t;
      return { x: u ** 3 * x1 + middle * mx + t ** 3 * x2, y: u ** 3 * y1 + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t ** 3 * y2 };
    }) };
  });
  const labels = [...svg.matchAll(/(<rect [^>]*rx="8" fill="#fff"[^>]*>)<text[^>]*>([^<]*)<\/text>/g)].map((found) => ({ rect: rect(found[1]), text: found[2] }));
  const boxes = [...svg.matchAll(/<rect [^>]*rx="7"[^>]*>/g)].map((found) => rect(found[0]));
  return { bundles, labels, boxes, afterAll: svg.indexOf('rx="8" fill="#fff"') > Math.max(svg.lastIndexOf('rx="7"'), svg.lastIndexOf('stroke-linecap="round"')) };
}
const meet = (a: Rect, b: Rect) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
const crosses = (rect: Rect, path: Path, gap = 0) => path.dots.some(({ x, y }) =>
  Math.hypot(Math.max(rect.x - x, 0, x - rect.x - rect.w), Math.max(rect.y - y, 0, y - rect.y - rect.h)) < path.half + gap);

const SEEDS = Array.from({ length: 400 }, (_, at) => at + 1);

describe("labels of the harness bundles", () => {
  it("no label lies on a connector box, on another bundle or on another label while its own bundle has a free place", () => {
    let total = 0, forced = 0;
    const bad: string[] = [];
    SEEDS.forEach((seed) => {
      const { bundles, labels, boxes, afterAll } = read(etkDrawHarness(harness(seed)));
      expect(labels).toHaveLength(bundles.length);
      if (!afterAll) bad.push(`${seed}: подпись нарисована раньше пучка или разъёма`);
      labels.forEach(({ rect, text }, index) => {
        total += 1;
        if (boxes.some((box) => meet(rect, box))) bad.push(`${seed}: «${text}» на разъёме`);
        const others = bundles.filter((_, at) => at !== index), rest = labels.filter((_, at) => at !== index);
        if (!others.some((path) => crosses(rect, path)) && !rest.some((other) => meet(rect, other.rect))) return;
        // Место занято — значит, свободного на своём пучке не было нигде (проверка идёт вдвое чаще, чем выбор: одна точка — между ними).
        const free = bundles[index].dots.filter(({ x, y }) => {
          const place = { ...rect, x: x - rect.w / 2, y: y - rect.h / 2 }, wide = { x: place.x - 3, y: place.y - 3, w: place.w + 6, h: place.h + 6 };
          return !boxes.some((box) => meet(wide, box)) && !others.some((path) => crosses(place, path, 6)) && !rest.some((other) => meet(wide, other.rect));
        });
        if (free.length > 1) bad.push(`${seed}: «${text}» закрыта, хотя свободных мест ${free.length}`);
        forced += 1;
      });
    });
    expect(bad).toEqual([]);
    expect(total).toBeGreaterThan(1500);
    console.info(`подписей ${total}, без свободного места ${forced}`);
    expect(forced / total).toBeLessThan(0.45);
  });

  it("the same harness is always drawn the same way; the text of the labels is the count and the length", () => {
    const topology = harness(7);
    expect(etkDrawHarness(topology)).toBe(etkDrawHarness(JSON.parse(JSON.stringify(topology)) as EtkTopologyData));
    const texts = read(etkDrawHarness(topology)).labels.map((label) => label.text);
    expect(texts).toEqual((topology.edges ?? []).map((edge) => `${edge.count} пров.${edge.length ? ` · ${edge.length} мм` : ""}`));
  });
});
