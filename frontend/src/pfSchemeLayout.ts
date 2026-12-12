// Раскладка схемы ПФ (TC-E, макет TC-MOCK route.html): чистый расчёт без React. Вход — блоки с размерами и стрелки,
// выход — прямоугольники блоков, ломаные стрелок (точки и SVG `d`) и места подписей в координатах «мира». Один расчёт
// годится и для экрана (React кладёт блоки по `x/y`), и для строки SVG печати.
//
// Правила (макет 10.12): колонки — уровни схемы (самый длинный путь от начального блока), блоки колонки — по номеру ПФ;
// стрелки ортогональные, идут по промежуткам между колонками на своих дорожках (дорожки одного промежутка не
// накладываются), стрелка через несколько колонок ищет свободный «коридор» мимо блоков; углы скруглены. Ориентация LR
// (слева направо) или TB (сверху вниз, телефон): расчёт идёт в осях «главная / поперечная» и в конце переводится в x/y.
import type { EtkRoute } from "./api";
import { pfLevels, pfNumbers, pfOrdered } from "./pfNumbering";

export type PfOrientation = "LR" | "TB";

/* ── Граф схемы из `document.route` ── */

export interface PfSchemeNode {
  key: string;
  /** Номер ПФ (pfNumbering). */
  number: number;
  name: string;
  /** Уровень схемы — колонка (1 — начальные блоки). */
  level: number;
  kit: boolean;
  final: boolean;
  /** Позиции операций ЭТК в порядке работы. */
  ops: number[];
  /** Минуты на изделие (`unit_minutes` блока). */
  unitMinutes: number;
  unknownOperations: number;
  /** Множитель блока — `per_unit` его стрелок (сервер, `domain/route.py`: сколько штук ЭТОГО ПФ берёт следующий блок на
   *  ОДНУ свою штуку; технолог задаёт его setPerUnit), когда у всех его стрелок оно одно и больше 1; иначе 1. Не сумма по
   *  путям и не произведение по цепочке (ревью #1431): комплект — один набор, сросток на две ветви — один сросток. */
  perProduct: number;
  /** Подпись множителя блока: «×3 на изделие» (все потребители — изделие), «×2 на ПФ 4» (потребитель — другой ПФ),
   *  «× разное — см. стрелки» (у стрелок разные множители), пусто — 1 или множителя нет (старые карточки). */
  perText: string;
}

export interface PfSchemeLink {
  from: string;
  to: string;
  /** Источник — комплект: стрелка пунктиром, из одной точки («шина»). */
  kit: boolean;
  /** Подпись у стрелки: что передаётся (`edge.item`) и множитель, когда он больше 1 («метка A6 ×2»); без `item` — «×N». */
  label: string;
  perUnit: number;
}

export interface PfSchemeGraph {
  /** По номеру ПФ. */
  nodes: PfSchemeNode[];
  links: PfSchemeLink[];
}

type GraphRoute = Pick<EtkRoute, "blocks" | "edges"> & { final?: string };

const times = (value: number) => `×${String(Math.round(value * 1000) / 1000).replace(".", ",")}`;

/** Подпись стрелки: `edge.item` («6 проводов») и множитель стрелки, когда он больше 1 — он не пропадает и при `item`
 *  («метка A6 ×2»; в `item` уже есть свои «×» — через точку: «НВ4 ×2, ТТК 8/2 · ×3»). Множитель — штук на одну штуку
 *  следующего блока. Ничего нет — пусто. */
export function pfLinkLabel(edge: { item?: string; per_unit: number }): string {
  const item = (edge.item ?? "").replace(/\s*×\s*1(?![\d,.])/g, "").replace(/;\s*/g, ", ").replace(/\s{2,}/g, " ").trim();
  const many = edge.per_unit > 0 && edge.per_unit !== 1 ? times(edge.per_unit) : "";
  if (!item) return many;
  if (!many) return item;
  return item.includes("×") ? `${item} · ${many}` : `${item} ${many}`;
}

/** Блоки и стрелки схемы с номерами, уровнями и подписями — вход раскладки и содержимое блоков. */
export function pfSchemeGraph(route: GraphRoute): PfSchemeGraph {
  const numbers = pfNumbers(route);
  const levels = pfLevels(route);
  const known = new Set(route.blocks.map((block) => block.key));
  const edges = route.edges.filter((edge) => known.has(edge.from) && known.has(edge.to) && edge.from !== edge.to);
  const kit = new Set(route.blocks.filter((block) => block.kit === true).map((block) => block.key));
  const finals = new Set(route.blocks.filter((block) => block.final || block.key === route.final).map((block) => block.key));
  // Множитель блока — со стрелок самой схемы; без умножения по цепочке и без суммы по путям.
  const multiplier = (key: string): { perProduct: number; perText: string } => {
    const out = edges.filter((edge) => edge.from === key);
    const values = new Set(out.map((edge) => (edge.per_unit > 0 ? edge.per_unit : 1)));
    if (values.size > 1) return { perProduct: 1, perText: "× разное — см. стрелки" };
    const value = values.size ? Math.round([...values][0] * 1000) / 1000 : 1;
    if (value === 1) return { perProduct: 1, perText: "" };
    const to = [...new Set(out.map((edge) => edge.to))];
    const where = to.every((target) => finals.has(target)) ? "изделие"
      : to.map((target) => (finals.has(target) ? "изделие" : `ПФ ${numbers.get(target)}`)).join(", ");
    return { perProduct: value, perText: `${times(value)} на ${where}` };
  };
  const nodes = pfOrdered(route.blocks).map((block): PfSchemeNode => ({
    key: block.key,
    number: numbers.get(block.key) ?? 0,
    name: block.name.trim() || `ПФ ${numbers.get(block.key)}`,
    level: levels.get(block.key)?.level ?? 1,
    kit: block.kit === true,
    final: block.final || block.key === route.final,
    ops: [...block.ops],
    unitMinutes: block.unit_minutes,
    unknownOperations: block.unknown_operations ?? 0,
    ...multiplier(block.key),
  }));
  const links = edges.map((edge): PfSchemeLink => ({
    from: edge.from, to: edge.to, kit: kit.has(edge.from), label: pfLinkLabel(edge), perUnit: edge.per_unit,
  }));
  return { nodes, links };
}

/* ── Размеры блока ── */

export interface PfBlockMetrics {
  width: number;
  /** Строка заголовка «ПФ N Название    2,4 мин». */
  head: number;
  /** Строка «комплект · изделие · ×N на изделие». */
  sub: number;
  /** Строка операции. */
  op: number;
  /** Низ блока под списком операций. */
  foot: number;
  /** Свёрнутый блок — одна строка «ПФ 11 Сросток С2». */
  compact: number;
}

/** Размеры блока макета (tc.css/route.html): 252 на широком окне, 204 на узком, 168 на телефоне, 172 свёрнутый. */
export const PF_BLOCK: Record<"wide" | "narrow" | "phone" | "compact", PfBlockMetrics> = {
  wide: { width: 252, head: 29, sub: 18, op: 21, foot: 9, compact: 32 },
  narrow: { width: 204, head: 29, sub: 18, op: 21, foot: 9, compact: 32 },
  phone: { width: 168, head: 27, sub: 17, op: 20, foot: 8, compact: 30 },
  compact: { width: 172, head: 29, sub: 18, op: 21, foot: 9, compact: 32 },
};

/** Оценка размера блока без DOM (печать, тесты, первый кадр): заголовок, строка «комплект / ×N», операции списком.
 *  Экран может измерить блоки сам и передать свои размеры. */
export function pfBlockSize(node: Pick<PfSchemeNode, "ops" | "kit" | "final" | "perProduct"> & { perText?: string }, metrics: PfBlockMetrics = PF_BLOCK.wide,
  compact = false): { width: number; height: number } {
  if (compact) return { width: metrics.width, height: metrics.compact };
  const sub = node.kit || node.final || node.perProduct !== 1 || Boolean(node.perText);
  return { width: metrics.width, height: metrics.head + (sub ? metrics.sub : 0) + node.ops.length * metrics.op + metrics.foot };
}

/* ── Раскладка ── */

export interface PfLayoutNode {
  key: string;
  /** Порядок в колонке — номер ПФ. */
  order: number;
  width: number;
  height: number;
  kit?: boolean;
}

export interface PfLayoutLink {
  from: string;
  to: string;
  kit?: boolean;
  label?: string;
}

export interface PfLayoutOptions {
  orientation?: PfOrientation;
  /** Промежуток между колонками по главной оси (без дорожек больше нужного). */
  gapMain?: number;
  /** Промежуток между блоками колонки. */
  gapCross?: number;
}

export interface PfRect {
  key: string;
  x: number;
  y: number;
  width: number;
  height: number;
  /** Колонка (0 — начальные блоки). */
  column: number;
}

export interface PfEdgeRoute {
  from: string;
  to: string;
  kit: boolean;
  /** Точки ломаной (без лишних изломов): первая — на границе источника, последняя — на границе потребителя. */
  points: Array<[number, number]>;
  /** SVG `d` со скруглёнными углами. */
  path: string;
  label: string;
  /** Место подписи: точка у входа в потребитель; `align` — подпись кончается в ней (end) или начинается (start),
   *  низ подписи — на `y`. */
  labelAt: { x: number; y: number; align: "start" | "end" } | null;
}

export interface PfLayout {
  orientation: PfOrientation;
  width: number;
  height: number;
  blocks: PfRect[];
  edges: PfEdgeRoute[];
  /** Дорожки каждого промежутка (поперечная координата вертикалей стрелок) — для проверки и подсветки. */
  channels: Array<{ from: number; to: number; lanes: Array<{ key: string; at: number; lo: number; hi: number }> }>;
}

const MARGIN = 8; // зазор коридора и концов дорожек от блоков
const LANE_STEP = 12, LANE_MIN = 6, LANE_PAD = 16;

type Box = { key: string; column: number; m: number; c: number; M: number; C: number; kit: boolean; order: number };

/** Колонка каждого блока: самый длинный путь от блока без входов. Цикл (сервер такую схему не отдаёт) не зацикливает. */
function columnsOf(nodes: PfLayoutNode[], links: PfLayoutLink[]): Map<string, number> {
  const level = new Map(nodes.map((node) => [node.key, 0]));
  for (let pass = 0; pass < nodes.length; pass += 1) {
    let changed = false;
    links.forEach((link) => {
      const from = level.get(link.from), to = level.get(link.to);
      if (from != null && to != null && from + 1 > to) { level.set(link.to, from + 1); changed = true; }
    });
    if (!changed) break;
  }
  return level;
}

/** Поставить блоки колонки как можно ближе к желаемым центрам, не меняя порядок и не сдвигая ближе `gap` (слияние
 *  соседних нарушителей: группа встаёт на среднее своих желаний). */
function placeColumn(boxes: Box[], desired: number[], gap: number): void {
  type Cluster = { items: number[]; offsets: number[]; size: number; start: number };
  const clusters: Cluster[] = [];
  const startOf = (cluster: Cluster) => cluster.items.reduce((sum, index, at) => sum + desired[index] - boxes[index].C / 2 - cluster.offsets[at], 0) / cluster.items.length;
  boxes.forEach((box, index) => {
    let cluster: Cluster = { items: [index], offsets: [0], size: box.C, start: desired[index] - box.C / 2 };
    while (clusters.length) {
      const last = clusters[clusters.length - 1];
      if (last.start + last.size + gap <= cluster.start) break;
      clusters.pop();
      const shift = last.size + gap;
      cluster = {
        items: [...last.items, ...cluster.items],
        offsets: [...last.offsets, ...cluster.offsets.map((offset) => offset + shift)],
        size: shift + cluster.size,
        start: 0,
      };
      cluster.start = startOf(cluster);
    }
    clusters.push(cluster);
  });
  clusters.forEach((cluster) => cluster.items.forEach((index, at) => { boxes[index].c = cluster.start + cluster.offsets[at]; }));
}

/** Скруглённые углы ломаной: радиус 7, не больше половины соседних отрезков. */
export function pfEdgePath(points: Array<[number, number]>, radius = 7): string {
  const fmt = (value: number) => String(Math.round(value * 10) / 10);
  if (!points.length) return "";
  let d = `M${fmt(points[0][0])},${fmt(points[0][1])}`;
  for (let i = 1; i < points.length - 1; i += 1) {
    const [x0, y0] = points[i - 1], [x1, y1] = points[i], [x2, y2] = points[i + 1];
    const r = Math.min(radius, Math.hypot(x1 - x0, y1 - y0) / 2, Math.hypot(x2 - x1, y2 - y1) / 2);
    const ax = x1 - Math.sign(x1 - x0) * r, ay = y1 - Math.sign(y1 - y0) * r;
    const bx = x1 + Math.sign(x2 - x1) * r, by = y1 + Math.sign(y2 - y1) * r;
    d += ` L${fmt(ax)},${fmt(ay)} Q${fmt(x1)},${fmt(y1)} ${fmt(bx)},${fmt(by)}`;
  }
  const last = points[points.length - 1];
  return `${d} L${fmt(last[0])},${fmt(last[1])}`;
}

/** Убрать совпадающие точки и точки посреди прямого отрезка. */
function simplify(points: Array<[number, number]>): Array<[number, number]> {
  const same = (a: [number, number], b: [number, number]) => Math.abs(a[0] - b[0]) < 0.01 && Math.abs(a[1] - b[1]) < 0.01;
  const unique = points.filter((point, index) => index === 0 || !same(point, points[index - 1]));
  return unique.filter((point, index) => {
    if (index === 0 || index === unique.length - 1) return true;
    const [a, b] = [unique[index - 1], unique[index + 1]];
    return !((Math.abs(a[0] - point[0]) < 0.01 && Math.abs(b[0] - point[0]) < 0.01) || (Math.abs(a[1] - point[1]) < 0.01 && Math.abs(b[1] - point[1]) < 0.01));
  });
}

/** Раскладка схемы: блоки по колонкам и стрелки по дорожкам. Размеры блоков — от вызывающего (измерены или
 *  `pfBlockSize`). */
export function pfSchemeLayout(nodes: PfLayoutNode[], links: PfLayoutLink[], options: PfLayoutOptions = {}): PfLayout {
  const orientation = options.orientation ?? "LR";
  const gapMain = options.gapMain ?? 84, gapCross = options.gapCross ?? 20;
  const known = new Set(nodes.map((node) => node.key));
  const edges = links.filter((link) => known.has(link.from) && known.has(link.to) && link.from !== link.to);
  const column = columnsOf(nodes, edges);
  const kit = new Set([...nodes.filter((node) => node.kit).map((node) => node.key), ...edges.filter((link) => link.kit).map((link) => link.from)]);
  const boxes = new Map(nodes.map((node): [string, Box] => {
    const [M, C] = orientation === "LR" ? [node.width, node.height] : [node.height, node.width];
    return [node.key, { key: node.key, column: column.get(node.key) ?? 0, m: 0, c: 0, M, C, kit: kit.has(node.key), order: node.order }];
  }));
  const count = Math.max(0, ...[...boxes.values()].map((box) => box.column + 1));
  const cols: Box[][] = Array.from({ length: count }, () => []);
  [...boxes.values()].sort((a, b) => a.order - b.order || (a.key < b.key ? -1 : 1)).forEach((box) => cols[box.column].push(box));

  // Поперёк: колонки стопкой, затем блок тянется к центру своих соседей (вперёд — к источникам, назад — к
  // потребителям); порядок в колонке не меняется. Комплект (шина на многие блоки) не тянет к себе блоки с другими входами.
  const sources = new Map<string, string[]>(), targets = new Map<string, string[]>();
  edges.forEach((link) => {
    sources.set(link.to, [...(sources.get(link.to) ?? []), link.from]);
    targets.set(link.from, [...(targets.get(link.from) ?? []), link.to]);
  });
  cols.forEach((list) => { let at = 0; list.forEach((box) => { box.c = at; at += box.C + gapCross; }); });
  const center = (key: string) => { const box = boxes.get(key)!; return box.c + box.C / 2; };
  const mean = (keys: string[]) => keys.reduce((sum, key) => sum + center(key), 0) / keys.length;
  const pull = (list: Box[], neighbours: (box: Box) => string[]) => {
    const desired = list.map((box) => {
      const all = neighbours(box);
      const main = all.filter((key) => !kit.has(key));
      const used = main.length ? main : all;
      return used.length ? mean(used) : box.c + box.C / 2;
    });
    placeColumn(list, desired, gapCross);
  };
  for (let round = 0; round < 3; round += 1) {
    for (let k = 1; k < count; k += 1) pull(cols[k], (box) => sources.get(box.key) ?? []);
    for (let k = count - 2; k >= 0; k -= 1) pull(cols[k], (box) => targets.get(box.key) ?? []);
  }
  for (let k = 1; k < count; k += 1) pull(cols[k], (box) => sources.get(box.key) ?? []);
  const minC = Math.min(0, ...[...boxes.values()].map((box) => box.c));
  boxes.forEach((box) => { box.c -= minC; });
  const totalC = Math.max(0, ...[...boxes.values()].map((box) => box.c + box.C));

  // Точки выхода и входа: несколько стрелок одного блока расходятся по 18, комплект выходит одной шиной из центра.
  const outs = new Map<string, PfLayoutLink[]>(), ins = new Map<string, PfLayoutLink[]>();
  edges.forEach((link) => {
    outs.set(link.from, [...(outs.get(link.from) ?? []), link]);
    ins.set(link.to, [...(ins.get(link.to) ?? []), link]);
  });
  const port = (key: string, link: PfLayoutLink, side: "in" | "out") => {
    const box = boxes.get(key)!;
    if (side === "out" && box.kit) return center(key);
    const list = [...((side === "in" ? ins : outs).get(key) ?? [])]
      .sort((a, b) => center(side === "in" ? a.from : a.to) - center(side === "in" ? b.from : b.to) || boxes.get(side === "in" ? a.from : a.to)!.order - boxes.get(side === "in" ? b.from : b.to)!.order);
    const at = list.indexOf(link), n = list.length;
    const span = Math.max(0, Math.min(box.C - 16, 18 * (n - 1)));
    return center(key) - span / 2 + (n > 1 ? (span * at) / (n - 1) : 0);
  };
  // Коридор стрелки через несколько колонок: ближайшая к входу поперечная линия, свободная от блоков промежуточных колонок.
  const blocked = (c: number, from: number, to: number, skip: string[]) => [...boxes.values()].some((box) =>
    box.column > from && box.column < to && !skip.includes(box.key) && c > box.c - MARGIN && c < box.c + box.C + MARGIN);
  type Plan = { link: PfLayoutLink; index: number; ks: number; kt: number; sc: number; tc: number; corridor: number | null; kit: boolean };
  // Занятые коридоры: две стрелки не идут по одной линии там, где их колонки перекрываются.
  const taken: Array<{ c: number; from: number; to: number }> = [];
  const busy = (c: number, from: number, to: number) => taken.some((item) => item.from < to && from < item.to && Math.abs(item.c - c) < 6);
  const plans = edges.map((link, index): Plan => {
    const s = boxes.get(link.from)!, t = boxes.get(link.to)!;
    const sc = port(link.from, link, "out"), tc = port(link.to, link, "in");
    let corridor: number | null = null;
    if (t.column - s.column > 1) {
      for (let d = 0; corridor === null && d <= totalC + 400; d += 4) {
        for (const c of d ? [tc + d, tc - d] : [tc]) {
          if (!blocked(c, s.column, t.column, [s.key, t.key]) && !busy(c, s.column, t.column)) { corridor = c; break; }
        }
      }
      if (corridor !== null) taken.push({ c: corridor, from: s.column, to: t.column });
    }
    return { link, index, ks: s.column, kt: t.column, sc, tc, corridor, kit: s.kit };
  });
  // Дорожки промежутка: интервалы стрелок по поперечной оси, перекрывающиеся — на разных дорожках (жадная раскраска);
  // стрелки одного комплекта — одна дорожка (шина).
  type Use = { key: string; lo: number; hi: number };
  const uses = new Map<number, Use[]>();
  const use = (channel: number, key: string, a: number, b: number) =>
    uses.set(channel, [...(uses.get(channel) ?? []), { key, lo: Math.min(a, b), hi: Math.max(a, b) }]);
  const keyOf = (plan: Plan, part: "a" | "b") => (part === "a" && plan.kit ? `kit:${plan.link.from}` : `${part}${plan.index}`);
  plans.forEach((plan) => {
    if (plan.corridor === null) use(plan.ks, keyOf(plan, "a"), plan.sc, plan.tc);
    else { use(plan.ks, keyOf(plan, "a"), plan.sc, plan.corridor); use(plan.kt - 1, keyOf(plan, "b"), plan.corridor, plan.tc); }
  });
  const laneIndex = new Map<string, { lane: number; count: number; lo: number; hi: number }>();
  const laneCount = new Map<number, number>();
  uses.forEach((list, channel) => {
    const groups = new Map<string, Use>();
    list.forEach((item) => {
      const group = groups.get(item.key);
      if (group) { group.lo = Math.min(group.lo, item.lo); group.hi = Math.max(group.hi, item.hi); } else groups.set(item.key, { ...item });
    });
    const sorted = [...groups.values()].sort((a, b) => a.lo - b.lo || a.hi - b.hi);
    const ends: number[] = [];
    const lanes = sorted.map((group) => {
      let lane = ends.findIndex((end) => end < group.lo - 10);
      if (lane < 0) { lane = ends.length; ends.push(0); }
      ends[lane] = group.hi;
      return { group, lane };
    });
    laneCount.set(channel, ends.length);
    lanes.forEach(({ group, lane }) => laneIndex.set(`${channel}|${group.key}`, { lane, count: ends.length, lo: group.lo, hi: group.hi }));
  });

  // Вдоль: колонки подряд; промежуток шире, когда дорожек больше, чем помещается.
  const colMain = cols.map((list) => Math.max(0, ...list.map((box) => box.M)));
  const gaps = Array.from({ length: Math.max(0, count - 1) }, (_, k) => Math.max(gapMain, LANE_PAD + (laneCount.get(k) ?? 0) * LANE_MIN));
  const colStart: number[] = [];
  let acc = 0;
  for (let k = 0; k < count; k += 1) { colStart.push(acc); acc += colMain[k] + (k < count - 1 ? gaps[k] : 0); }
  const totalM = acc;
  boxes.forEach((box) => { box.m = colStart[box.column] + (orientation === "LR" ? 0 : (colMain[box.column] - box.M) / 2); });
  const laneAt = (channel: number, key: string) => {
    const info = laneIndex.get(`${channel}|${key}`)!;
    const a = colStart[channel] + colMain[channel], b = colStart[channel + 1];
    const step = Math.min(LANE_STEP, (b - a - LANE_PAD) / Math.max(1, info.count));
    return (a + b) / 2 + (info.lane - (info.count - 1) / 2) * step;
  };
  const xy = (m: number, c: number): [number, number] => (orientation === "LR" ? [m, c] : [c, m]);

  const routes = plans.map((plan): PfEdgeRoute => {
    const s = boxes.get(plan.link.from)!, t = boxes.get(plan.link.to)!;
    const sm = s.m + s.M, tm = t.m;
    let main: Array<[number, number]>;
    if (plan.corridor === null) {
      const lane = laneAt(plan.ks, keyOf(plan, "a"));
      main = [[sm, plan.sc], [lane, plan.sc], [lane, plan.tc], [tm, plan.tc]];
    } else {
      const first = laneAt(plan.ks, keyOf(plan, "a")), second = laneAt(plan.kt - 1, keyOf(plan, "b"));
      main = [[sm, plan.sc], [first, plan.sc], [first, plan.corridor], [second, plan.corridor], [second, plan.tc], [tm, plan.tc]];
    }
    const points = simplify(main.map(([m, c]) => xy(m, c)));
    const end = points[points.length - 1];
    const label = plan.link.label ?? "";
    return {
      from: plan.link.from, to: plan.link.to, kit: plan.kit, points, path: pfEdgePath(points), label,
      labelAt: label ? (orientation === "LR" ? { x: end[0] - 6, y: end[1] - 2, align: "end" } : { x: end[0] + 4, y: end[1] - 4, align: "start" }) : null,
    };
  });

  const blocks = [...boxes.values()].sort((a, b) => a.order - b.order).map((box): PfRect => {
    const [x, y] = xy(box.m, box.c);
    const [width, height] = orientation === "LR" ? [box.M, box.C] : [box.C, box.M];
    return { key: box.key, x, y, width, height, column: box.column };
  });
  const channels = Array.from({ length: Math.max(0, count - 1) }, (_, k) => ({
    from: colStart[k] + colMain[k], to: colStart[k + 1],
    lanes: [...laneIndex].filter(([id]) => id.startsWith(`${k}|`)).map(([id, info]) => ({ key: id.slice(id.indexOf("|") + 1), at: laneAt(k, id.slice(id.indexOf("|") + 1)), lo: info.lo, hi: info.hi })),
  }));
  const [width, height] = orientation === "LR" ? [totalM, totalC] : [totalC, totalM];
  return { orientation, width, height, blocks, edges: routes, channels };
}

/* ── Вписать в окно ── */

export interface PfFitOptions {
  padX?: number;
  padTop?: number;
  padBottom?: number;
  /** Границы масштаба: 0,3…1,4 (макет: на широком экране до 1,4). */
  min?: number;
  max?: number;
}

export interface PfFit {
  scale: number;
  /** Сдвиг мира в окне (translate) при этом масштабе: схема по центру. */
  x: number;
  y: number;
  /** Схема целиком помещается при этом масштабе (не упёрлась в нижнюю границу). */
  fits: boolean;
}

/** Масштаб, при котором весь мир помещается в окно с полями, в границах `min…max`, и сдвиг для центровки. */
export function fitScale(world: { width: number; height: number }, view: { width: number; height: number }, options: PfFitOptions = {}): PfFit {
  const padX = options.padX ?? 32, padTop = options.padTop ?? 24, padBottom = options.padBottom ?? 48;
  const min = options.min ?? 0.3, max = options.max ?? 1.4;
  const room = { width: Math.max(1, view.width - 2 * padX), height: Math.max(1, view.height - padTop - padBottom) };
  const raw = world.width > 0 && world.height > 0 ? Math.min(room.width / world.width, room.height / world.height) : max;
  const scale = Math.min(max, Math.max(min, raw));
  return {
    scale,
    x: (view.width - world.width * scale) / 2,
    y: padTop + (room.height - world.height * scale) / 2,
    fits: raw >= min,
  };
}

/* ── Схема целиком: граф → размеры → раскладка, свёрнутые блоки, когда полные не читаются ── */

/** Ниже этого масштаба полные блоки (операции 13 px) не читаются — схема сворачивает блоки в строку. */
export const PF_READABLE_SCALE = 0.6;

export interface PfSchemeView {
  graph: PfSchemeGraph;
  layout: PfLayout;
  fit: PfFit;
  compact: boolean;
  metrics: PfBlockMetrics;
}

export interface PfSchemeViewOptions {
  orientation?: PfOrientation;
  /** Размер блока: широкий (по умолчанию), узкий (окно ≤ 1100) или телефон. */
  size?: "wide" | "narrow" | "phone";
  /** Свернуть всегда (true), никогда (false) или когда полные не читаются (по умолчанию). */
  compact?: boolean;
  fit?: PfFitOptions;
  /** Свои размеры блоков (измерены на экране); иначе `pfBlockSize`. */
  sizes?: Map<string, { width: number; height: number }>;
}

/** Готовая раскладка схемы для окна `view`: полные блоки, а если они не читаются (масштаб ниже PF_READABLE_SCALE) —
 *  свёрнутые («ПФ 11 Сросток С2», операции во всплывающей карточке). Промежутки — как в макете. */
export function pfSchemeView(route: GraphRoute, view: { width: number; height: number }, options: PfSchemeViewOptions = {}): PfSchemeView {
  const graph = pfSchemeGraph(route);
  const orientation = options.orientation ?? "LR";
  const size = options.size ?? "wide";
  const build = (compact: boolean) => {
    const metrics = compact && size !== "phone" ? PF_BLOCK.compact : PF_BLOCK[size];
    const nodes = graph.nodes.map((node): PfLayoutNode => ({
      key: node.key, order: node.number, kit: node.kit,
      ...(options.sizes?.get(node.key) && !compact ? options.sizes.get(node.key)! : pfBlockSize(node, metrics, compact)),
    }));
    const gapMain = size === "phone" ? 34 : compact || size === "narrow" ? 52 : 84;
    const gapCross = size === "phone" ? 14 : compact ? 12 : 20;
    const layout = pfSchemeLayout(nodes, graph.links, { orientation, gapMain, gapCross });
    return { graph, layout, fit: fitScale(layout, view, options.fit), compact, metrics };
  };
  if (options.compact === true) return build(true);
  const full = build(false);
  if (options.compact === false || full.fit.scale >= PF_READABLE_SCALE) return full;
  return build(true);
}
