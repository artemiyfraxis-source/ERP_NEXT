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
  /** Что передаётся — `edge.item` как есть. */
  item: string;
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
    from: edge.from, to: edge.to, item: edge.item ?? "", kit: kit.has(edge.from), label: pfLinkLabel(edge), perUnit: edge.per_unit,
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

/* ── Подписи стрелок: ширина и сокращение ── */

/** Ширина подписи стрелки без DOM, px (шрифт подписи 11,5 px, поля 4 + 4): оценка по классам знаков. Экран меряет
 *  шрифтом сам (`measure`), оценка — для печати, тестов и первого кадра. */
export function pfTextWidth(text: string, font = 11.5): number {
  let em = 0;
  for (const char of text) {
    if (char === " ") em += 0.27;
    else if (/[0-9]/.test(char)) em += 0.56;
    else if (/[.,:;'|!]/.test(char)) em += 0.27;
    else if (/[()[\]/\\-]/.test(char)) em += 0.36;
    else if (/[—→…]/.test(char)) em += 0.92;
    else if (/[«»×·]/.test(char)) em += 0.5;
    else if (/[ЖШЩМЮЫФWM]/.test(char)) em += 0.86;
    else if (/[A-ZА-ЯЁ]/.test(char)) em += 0.66;
    else if (/[жшщмюыф]/.test(char)) em += 0.74;
    else em += 0.55;
  }
  return Math.ceil(em * font + 8);
}

/** «Название — 2 шт» — пункт перечня: название, число и единица (шт, м, мм, см, пар, компл.); не «— 8 разъёмов» из
 *  названия. */
const COUNT = /^(.*?)\s*—\s*(\d+(?:[.,]\d+)?)\s*(шт|м|мм|см|пары?|пар|компл\.?)\s*$/;

/** Варианты подписи стрелки от полной к короткой. Схема берёт первый, что влез в свой промежуток; не влез ни один —
 *  подписи нет (полная — в подсказке стрелки и во входах карточки блока). `item` — что передаётся (`edge.item`),
 *  `perUnit` — множитель стрелки (`edge.per_unit`): «×N» в коротких берётся только из него, никогда из текста пункта
 *  («НВ4 ×1, ТТК 8/2 ×3» — не «×3»).
 *  - полная (pfLinkLabel);
 *  - перечень разного — первый пункт и «…», затем «N поз.» (число позиций, без суммы штук: провод + трубка — не «4 шт»);
 *  - одно и то же (одно название, одна единица) — сколько: «2 шт», у нескольких пунктов одного названия — сумма;
 *  - без числа — первая часть и «…»;
 *  к короткой форме добавляется множитель стрелки («2 шт ×3»), без пункта — один множитель («×3»). */
export function pfLabelCandidates(item: string, perUnit = 1): string[] {
  const full = pfLinkLabel({ item, per_unit: perUnit });
  if (!full) return [];
  const body = (item ?? "").replace(/\s*×\s*1(?![\d,.])/g, "").replace(/;\s*/g, ", ").replace(/\s{2,}/g, " ").trim();
  const many = perUnit > 0 && perUnit !== 1 ? times(perUnit) : "";
  const out = [full];
  const tail = (text: string) => (many ? `${text} ${many}` : text);
  if (!body) return out;
  const items = body.split(/(?<=—\s*\d+(?:[.,]\d+)?\s*(?:шт|м|мм|см|пары?|пар|компл\.?)),\s+/).filter(Boolean);
  const parts = items.map((part) => part.match(COUNT));
  if (items.length > 1) {
    out.push(`${items[0]}, …`);
    const same = parts.every(Boolean) && new Set(parts.map((match) => `${match![1]}|${match![3]}`)).size === 1;
    if (same) {
      const sum = parts.reduce((total, match) => total + Number(match![2].replace(",", ".")), 0);
      out.push(tail(`${String(Math.round(sum * 1000) / 1000).replace(".", ",")} ${parts[0]![3]}`));
    } else out.push(tail(`${items.length} поз.`));
  } else if (parts[0]) out.push(tail(`${parts[0][2]} ${parts[0][3]}`));
  else {
    const head = body.split(/,\s+|\s+—\s+/)[0];
    if (head && head !== body) out.push(tail(`${head}…`));
    else if (many) out.push(many);
  }
  return [...new Set(out)];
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
  /** Что передаётся (`edge.item`) и множитель стрелки (`edge.per_unit`) — для коротких подписей; нет `item` — подпись
   *  `label` не сокращается, только прячется. */
  item?: string;
  perUnit?: number;
}

export interface PfLayoutOptions {
  orientation?: PfOrientation;
  /** Промежуток между колонками по главной оси (без дорожек больше нужного). */
  gapMain?: number;
  /** Промежуток между блоками колонки. */
  gapCross?: number;
  /** Первая колонка — одни комплекты (4 и больше): разложить их в две подколонки «ёлочкой». Входов у комплектов нет,
   *  стрелки левой подколонки идут в промежутки между блоками правой — колонка вдвое ниже. */
  kitSplit?: boolean;
  /** Все стрелки комплекта в один блок — одним стволом (свёрнутые блоки: входы блока стоят теснее 18 px). Стрелки
   *  комплекта через колонку идут стволом всегда. */
  kitTrunk?: boolean;
  /** Подписи стрелок: все (по умолчанию), без стрелок комплекта (свёрнутые блоки, телефон) или никаких. */
  labels?: "all" | "main" | "none";
  /** На сколько можно расширить промежуток ради подписей, px мира (0 — не расширять). */
  labelGap?: number;
  /** Ширина подписи, px мира; по умолчанию pfTextWidth. */
  measure?: (text: string) => number;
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
  /** Полная подпись — подсказка стрелки. */
  label: string;
  /** Подпись на схеме: полная, сокращённая до главного или пусто — не влезла в свой промежуток или ствол подписан
   *  у другой стрелки. */
  text: string;
  /** Стрелка идёт общим стволом с другими стрелками комплекта в тот же блок. */
  trunk: boolean;
  /** Место подписи `text`: точка у входа в потребитель; `align` — подпись кончается в ней (end) или начинается
   *  (start), низ подписи — на `y`. Подписи нет — null. */
  labelAt: { x: number; y: number; align: "start" | "end" } | null;
}

export interface PfLayout {
  orientation: PfOrientation;
  /** Мир схемы — только блоки и стрелки (подписи в него не входят), от 0. */
  width: number;
  height: number;
  blocks: PfRect[];
  edges: PfEdgeRoute[];
  /** Дорожки каждого промежутка (поперечная координата вертикалей стрелок) — для проверки и подсветки. */
  channels: Array<{ from: number; to: number; lanes: Array<{ key: string; at: number; lo: number; hi: number }> }>;
  /** Комплекты первой колонки разложены в две подколонки. */
  split: boolean;
  /** Стрелки комплектов идут общей шиной (больше трёх комплектов): по линии не видно, какой комплект куда идёт — связи
   *  блока видны по щелчку (подсветка), подсказки на общих отрезках нет. */
  bus: boolean;
}

const MARGIN = 8; // зазор дорожек от блоков
const CORRIDOR_MARGIN = 6; // зазор коридора через промежуток колонки от блоков над и под ним
const LANE_STEP = 12, LANE_MIN = 6, LANE_PAD = 16;
const SUB_GAP = 24; // между подколонками комплектов
const LABEL_HIGH = 15;

type Box = { key: string; column: number; sub: 0 | 1; m: number; c: number; M: number; C: number; kit: boolean; order: number };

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

/** Комплекты в две подколонки «ёлочкой» по номеру ПФ (1 — слева, 2 — справа ниже, 3 — слева…): центр каждого левого
 *  блока — его стрелка — проходит в промежутке правой подколонки не ближе `margin` к её блокам. */
function placeKitPairs(list: Box[], gap: number, margin: number): void {
  const left = list.filter((_, index) => index % 2 === 0), right = list.filter((_, index) => index % 2 === 1);
  right.forEach((box) => { box.sub = 1; });
  let last: Box | null = null;
  left.forEach((box, index) => {
    const above = right[index - 1];
    let top = last ? last.c + last.C + gap : 0;
    if (above) top = Math.max(top, above.c + above.C + margin - box.C / 2);
    box.c = top;
    const below = right[index];
    if (below) below.c = Math.max(box.c + box.C / 2 + margin, above ? above.c + above.C + gap : -Infinity);
    last = box;
  });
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

const kitsWord = (count: number) => (count % 10 === 1 && count % 100 !== 11 ? "комплекта" : "комплектов");

/** Раскладка схемы: блоки по колонкам и стрелки по дорожкам, подписи — в своих промежутках. Размеры блоков — от
 *  вызывающего (измерены или `pfBlockSize`). */
export function pfSchemeLayout(nodes: PfLayoutNode[], links: PfLayoutLink[], options: PfLayoutOptions = {}): PfLayout {
  const orientation = options.orientation ?? "LR";
  const gapMain = options.gapMain ?? 84, gapCross = options.gapCross ?? 20;
  const measure = options.measure ?? ((text: string) => pfTextWidth(text));
  const labelMode = options.labels ?? "all";
  const known = new Set(nodes.map((node) => node.key));
  const edges = links.filter((link) => known.has(link.from) && known.has(link.to) && link.from !== link.to);
  const column = columnsOf(nodes, edges);
  const kit = new Set([...nodes.filter((node) => node.kit).map((node) => node.key), ...edges.filter((link) => link.kit).map((link) => link.from)]);
  const boxes = new Map(nodes.map((node): [string, Box] => {
    const [M, C] = orientation === "LR" ? [node.width, node.height] : [node.height, node.width];
    return [node.key, { key: node.key, column: column.get(node.key) ?? 0, sub: 0, m: 0, c: 0, M, C, kit: kit.has(node.key), order: node.order }];
  }));
  const count = Math.max(0, ...[...boxes.values()].map((box) => box.column + 1));
  const cols: Box[][] = Array.from({ length: count }, () => []);
  [...boxes.values()].sort((a, b) => a.order - b.order || (a.key < b.key ? -1 : 1)).forEach((box) => cols[box.column].push(box));
  // Сверху вниз (телефон, 12.12): уже три комплекта рядом шире экрана — в два ряда.
  const splitMin = orientation === "TB" ? 3 : 4;
  const split = Boolean(options.kitSplit) && count > 1 && cols[0].length >= splitMin && cols[0].every((box) => box.kit);

  // Поперёк: колонки стопкой, затем блок тянется к центру своих соседей (вперёд — к источникам, назад — к
  // потребителям); порядок в колонке не меняется. Комплект (шина на многие блоки) не тянет к себе блоки с другими входами.
  const sources = new Map<string, string[]>(), targets = new Map<string, string[]>();
  edges.forEach((link) => {
    sources.set(link.to, [...(sources.get(link.to) ?? []), link.from]);
    targets.set(link.from, [...(targets.get(link.from) ?? []), link.to]);
  });
  cols.forEach((list) => { let at = 0; list.forEach((box) => { box.c = at; at += box.C + gapCross; }); });
  if (split) placeKitPairs(cols[0], gapCross, CORRIDOR_MARGIN + 4);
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
  const first = split ? 1 : 0;
  for (let round = 0; round < 3; round += 1) {
    for (let k = 1; k < count; k += 1) pull(cols[k], (box) => sources.get(box.key) ?? []);
    for (let k = count - 2; k >= first; k -= 1) pull(cols[k], (box) => targets.get(box.key) ?? []);
  }
  for (let k = 1; k < count; k += 1) pull(cols[k], (box) => sources.get(box.key) ?? []);
  if (split) {
    // Подколонки комплектов — серединой против середины остальной схемы.
    const rest = cols.slice(1).flat();
    const lo = Math.min(...rest.map((box) => box.c)), hi = Math.max(...rest.map((box) => box.c + box.C));
    const own = { lo: Math.min(...cols[0].map((box) => box.c)), hi: Math.max(...cols[0].map((box) => box.c + box.C)) };
    const shift = (lo + hi) / 2 - (own.lo + own.hi) / 2;
    cols[0].forEach((box) => { box.c += shift; });
  }
  const totalC = Math.max(0, ...[...boxes.values()].map((box) => box.c + box.C)) - Math.min(0, ...[...boxes.values()].map((box) => box.c));

  // Стволы: стрелки комплекта в блок через колонку (а при kitTrunk — все стрелки комплекта в блок) входят одной точкой,
  // идут одним коридором и одной дорожкой. Шина комплектов: больше трёх комплектов — одна общая вертикаль.
  const trunkOf = (link: PfLayoutLink) => kit.has(link.from) && (options.kitTrunk || (boxes.get(link.to)!.column - boxes.get(link.from)!.column > 1));
  const kitSources = new Set(edges.filter((link) => kit.has(link.from)).map((link) => link.from));
  const sharedBus = kitSources.size > 3;
  const busOf = (from: string) => (sharedBus ? "kit:bus" : `kit:${from}`);

  // Точки выхода и входа: несколько стрелок одного блока расходятся по 18, комплект выходит одной шиной из центра,
  // ствол входит одной точкой.
  const slot = (link: PfLayoutLink) => (trunkOf(link) ? `trunk:${link.to}` : `${link.from}>${link.to}`);
  const outs = new Map<string, PfLayoutLink[]>(), ins = new Map<string, string[]>();
  const slotSources = new Map<string, string[]>();
  edges.forEach((link) => {
    outs.set(link.from, [...(outs.get(link.from) ?? []), link]);
    const id = slot(link);
    if (!slotSources.has(id)) ins.set(link.to, [...(ins.get(link.to) ?? []), id]);
    slotSources.set(id, [...(slotSources.get(id) ?? []), link.from]);
  });
  const spread = (key: string, at: number, n: number) => {
    const box = boxes.get(key)!;
    const span = Math.max(0, Math.min(box.C - 16, 18 * (n - 1)));
    return center(key) - span / 2 + (n > 1 ? (span * at) / (n - 1) : 0);
  };
  const portOut = (link: PfLayoutLink) => {
    if (boxes.get(link.from)!.kit) return center(link.from);
    const list = [...(outs.get(link.from) ?? [])].sort((a, b) => center(a.to) - center(b.to) || boxes.get(a.to)!.order - boxes.get(b.to)!.order);
    return spread(link.from, list.indexOf(link), list.length);
  };
  const portIn = (link: PfLayoutLink) => {
    const order = (id: string) => mean(slotSources.get(id)!);
    const first = (id: string) => Math.min(...slotSources.get(id)!.map((key) => boxes.get(key)!.order));
    const list = [...(ins.get(link.to) ?? [])].sort((a, b) => order(a) - order(b) || first(a) - first(b));
    return spread(link.to, list.indexOf(slot(link)), list.length);
  };
  // Коридор стрелки через несколько колонок: ближайшая к входу поперечная линия, свободная от блоков промежуточных
  // колонок — в промежутке между блоками, если он есть, иначе в обход колонки.
  const blocked = (c: number, from: number, to: number, skip: string[]) => [...boxes.values()].some((box) =>
    box.column > from && box.column < to && !skip.includes(box.key) && c > box.c - CORRIDOR_MARGIN && c < box.c + box.C + CORRIDOR_MARGIN);
  type Plan = { link: PfLayoutLink; index: number; ks: number; kt: number; sc: number; tc: number; corridor: number | null; kit: boolean; trunk: boolean };
  // Занятые коридоры: две стрелки не идут по одной линии там, где их колонки перекрываются (ствол — одна стрелка).
  const taken: Array<{ c: number; from: number; to: number; owner: string }> = [];
  const busy = (c: number, from: number, to: number, owner: string) => taken.some((item) => item.owner !== owner && item.from < to && from < item.to && Math.abs(item.c - c) < 6);
  const corridors = new Map<string, number | null>();
  const plans = edges.map((link, index): Plan => {
    const s = boxes.get(link.from)!, t = boxes.get(link.to)!;
    const sc = portOut(link), tc = portIn(link);
    const trunk = trunkOf(link);
    let corridor: number | null = null;
    if (t.column - s.column > 1) {
      const owner = trunk ? slot(link) : `e${index}`;
      if (corridors.has(owner)) corridor = corridors.get(owner)!;
      else {
        for (let d = 0; corridor === null && d <= totalC + 400; d += 2) {
          for (const c of d ? [tc + d, tc - d] : [tc]) {
            if (!blocked(c, s.column, t.column, [s.key, t.key]) && !busy(c, s.column, t.column, owner)) { corridor = c; break; }
          }
        }
        corridors.set(owner, corridor);
        if (corridor !== null) taken.push({ c: corridor, from: s.column, to: t.column, owner });
      }
    }
    return { link, index, ks: s.column, kt: t.column, sc, tc, corridor, kit: s.kit, trunk };
  });
  // Дорожки промежутка: интервалы стрелок по поперечной оси, перекрывающиеся — на разных дорожках (жадная раскраска);
  // стрелки одного комплекта — одна дорожка (шина), ствол — одна дорожка.
  type Use = { key: string; lo: number; hi: number };
  const uses = new Map<number, Use[]>();
  const use = (channel: number, key: string, a: number, b: number) =>
    uses.set(channel, [...(uses.get(channel) ?? []), { key, lo: Math.min(a, b), hi: Math.max(a, b) }]);
  const keyOf = (plan: Plan, part: "a" | "b") => (part === "a" && plan.kit ? busOf(plan.link.from) : part === "b" && plan.trunk ? slot(plan.link) : `${part}${plan.index}`);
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

  // Подписи, которые будут видны: стрелки комплекта — только в режиме «all»; ствол подписан один раз.
  const labelled = (plan: Plan) => Boolean(plan.link.label) && labelMode !== "none" && !(labelMode === "main" && plan.kit);
  const trunkLabel = new Map<string, string>();
  plans.forEach((plan) => {
    if (!plan.trunk || !labelled(plan)) return;
    const id = slot(plan.link);
    trunkLabel.set(id, [trunkLabel.get(id), plan.link.label].filter(Boolean).join(", "));
  });
  const fullLabel = (plan: Plan) => (plan.trunk ? trunkLabel.get(slot(plan.link)) ?? "" : plan.link.label ?? "");

  // Вдоль: колонки подряд; промежуток шире, когда дорожек больше, чем помещается, и — до labelGap — когда подписи
  // его входов длиннее (LR: подпись стоит в промежутке перед потребителем).
  const subOf = (list: Box[], sub: 0 | 1) => Math.max(0, ...list.filter((box) => box.sub === sub).map((box) => box.M));
  const colMain = cols.map((list, k) => (k === 0 && split ? subOf(list, 0) + SUB_GAP + subOf(list, 1) : Math.max(0, ...list.map((box) => box.M))));
  const labelNeed = new Map<number, number>();
  if (orientation === "LR" && (options.labelGap ?? 0) > 0) plans.forEach((plan) => {
    if (!labelled(plan)) return;
    const need = measure(fullLabel(plan)) + 14;
    labelNeed.set(plan.kt - 1, Math.max(labelNeed.get(plan.kt - 1) ?? 0, need));
  });
  const gaps = Array.from({ length: Math.max(0, count - 1) }, (_, k) => Math.max(gapMain, LANE_PAD + (laneCount.get(k) ?? 0) * LANE_MIN,
    Math.min(gapMain + (options.labelGap ?? 0), labelNeed.get(k) ?? 0)));
  const colStart: number[] = [];
  let acc = 0;
  for (let k = 0; k < count; k += 1) { colStart.push(acc); acc += colMain[k] + (k < count - 1 ? gaps[k] : 0); }
  boxes.forEach((box) => {
    if (box.column === 0 && split) box.m = colStart[0] + (box.sub === 1 ? subOf(cols[0], 0) + SUB_GAP : 0);
    else box.m = colStart[box.column] + (orientation === "LR" ? 0 : (colMain[box.column] - box.M) / 2);
  });
  const laneAt = (channel: number, key: string) => {
    const info = laneIndex.get(`${channel}|${key}`)!;
    const a = colStart[channel] + colMain[channel], b = colStart[channel + 1];
    const step = Math.min(LANE_STEP, (b - a - LANE_PAD) / Math.max(1, info.count));
    return (a + b) / 2 + (info.lane - (info.count - 1) / 2) * step;
  };

  const lines = plans.map((plan) => {
    const s = boxes.get(plan.link.from)!, t = boxes.get(plan.link.to)!;
    const sm = s.m + s.M, tm = t.m;
    if (plan.corridor === null) {
      const lane = laneAt(plan.ks, keyOf(plan, "a"));
      return [[sm, plan.sc], [lane, plan.sc], [lane, plan.tc], [tm, plan.tc]] as Array<[number, number]>;
    }
    const one = laneAt(plan.ks, keyOf(plan, "a")), two = laneAt(plan.kt - 1, keyOf(plan, "b"));
    return [[sm, plan.sc], [one, plan.sc], [one, plan.corridor], [two, plan.corridor], [two, plan.tc], [tm, plan.tc]] as Array<[number, number]>;
  });

  // Мир — блоки и стрелки (коридор в обход колонки может выйти за блоки), от 0: пустых полей нет, подписи не в счёт.
  const all = [...boxes.values()];
  const lowM = Math.min(...all.map((box) => box.m), ...lines.flat().map(([m]) => m));
  const lowC = Math.min(...all.map((box) => box.c), ...lines.flat().map(([, c]) => c));
  const highM = Math.max(...all.map((box) => box.m + box.M), ...lines.flat().map(([m]) => m));
  const highC = Math.max(...all.map((box) => box.c + box.C), ...lines.flat().map(([, c]) => c));
  const shiftM = all.length ? -lowM : 0, shiftC = all.length ? -lowC : 0;
  const xy = (m: number, c: number): [number, number] => (orientation === "LR" ? [m + shiftM, c + shiftC] : [c + shiftC, m + shiftM]);

  const blocks = all.sort((a, b) => a.order - b.order).map((box): PfRect => {
    const [x, y] = xy(box.m, box.c);
    const [width, height] = orientation === "LR" ? [box.M, box.C] : [box.C, box.M];
    return { key: box.key, x, y, width, height, column: box.column };
  });

  // Подписи: каждая — в своём промежутке перед потребителем, не на блоке и не на другой подписи; не влезла полностью —
  // короче (pfLabelCandidates), не влезла и так — нет. Сначала подписи основных стрелок, затем комплекта.
  type Area = { x0: number; y0: number; x1: number; y1: number };
  const hit = (a: Area, b: Area) => a.x0 < b.x1 && b.x0 < a.x1 && a.y0 < b.y1 && b.y0 < a.y1;
  const placed: Area[] = [];
  const blockAreas = blocks.map((rect): Area => ({ x0: rect.x, y0: rect.y, x1: rect.x + rect.width, y1: rect.y + rect.height }));
  const texts = new Map<number, { text: string; at: PfEdgeRoute["labelAt"] }>();
  const signed = new Set<string>();
  [...plans].sort((a, b) => Number(a.kit) - Number(b.kit) || a.kt - b.kt || a.tc - b.tc).forEach((plan) => {
    if (!labelled(plan)) return;
    if (plan.trunk) { if (signed.has(slot(plan.link))) return; signed.add(slot(plan.link)); }
    const line = lines[plan.index];
    const [ex, ey] = xy(...line[line.length - 1]);
    const t = boxes.get(plan.link.to)!;
    const sources = plan.trunk ? new Set(slotSources.get(slot(plan.link))!).size : 1;
    const full = fullLabel(plan);
    const variants = sources > 1 ? [full, `из ${sources} ${kitsWord(sources)}`]
      : plan.link.item !== undefined ? pfLabelCandidates(plan.link.item, plan.link.perUnit ?? 1) : [full];
    let room: number, at: NonNullable<PfEdgeRoute["labelAt"]>;
    if (orientation === "LR") {
      at = { x: ex - 6, y: ey - 2, align: "end" };
      room = at.x - (colStart[plan.kt - 1] + colMain[plan.kt - 1] + shiftM) - 4;
    } else {
      at = { x: ex + 4, y: ey - 4, align: "start" };
      room = t.c + shiftC + t.C - at.x - 2;
    }
    for (const text of variants) {
      const width = measure(text);
      if (width > room) continue;
      const area: Area = at.align === "end" ? { x0: at.x - width, y0: at.y - LABEL_HIGH, x1: at.x, y1: at.y } : { x0: at.x, y0: at.y - LABEL_HIGH, x1: at.x + width, y1: at.y };
      if (placed.some((other) => hit(area, other)) || blockAreas.some((other) => hit(area, other))) continue;
      placed.push(area);
      texts.set(plan.index, { text, at });
      break;
    }
  });

  const routes = plans.map((plan): PfEdgeRoute => {
    const points = simplify(lines[plan.index].map(([m, c]) => xy(m, c)));
    const label = plan.link.label ?? "";
    const shown = texts.get(plan.index);
    return {
      from: plan.link.from, to: plan.link.to, kit: plan.kit, trunk: plan.trunk, points, path: pfEdgePath(points), label,
      text: shown?.text ?? "", labelAt: shown?.at ?? null,
    };
  });
  const channels = Array.from({ length: Math.max(0, count - 1) }, (_, k) => ({
    from: colStart[k] + colMain[k] + shiftM, to: colStart[k + 1] + shiftM,
    lanes: [...laneIndex].filter(([id]) => id.startsWith(`${k}|`)).map(([id, info]) => {
      const key = id.slice(id.indexOf("|") + 1);
      return { key, at: laneAt(k, key) + shiftM, lo: info.lo + shiftC, hi: info.hi + shiftC };
    }),
  }));
  const totalM = all.length ? highM - lowM : 0, spanC = all.length ? highC - lowC : 0;
  const [width, height] = orientation === "LR" ? [totalM, spanC] : [spanC, totalM];
  return { orientation, width, height, blocks, edges: routes, channels, split, bus: sharedBus };
}

/* ── Вписать в окно ── */

export interface PfFitOptions {
  padX?: number;
  padTop?: number;
  padBottom?: number;
  /** Границы масштаба: 0,3…1,4 (макет: на широком экране до 1,4). */
  min?: number;
  max?: number;
  /** Масштаб только по ширине окна: высота схемы окном не ограничена (задание монтажника — окно листается). */
  byWidthOnly?: boolean;
}

export interface PfFit {
  scale: number;
  /** Сдвиг мира в окне (translate) при этом масштабе: схема по центру. */
  x: number;
  y: number;
  /** Схема целиком помещается при этом масштабе (не упёрлась в нижнюю границу). */
  fits: boolean;
  /** Масштаб только по ширине окна (границы 0,3…1,4): запас, если по высоте приходится держать нижнюю границу читаемости. */
  byWidth: number;
}

/** Поля окна вокруг схемы по умолчанию: легенда и подсказка — под окном, не поверх схемы. */
export const PF_FIT_PADS = { padX: 32, padTop: 24, padBottom: 24 } as const;

/** Масштаб, при котором весь мир помещается в окно с полями, в границах `min…max`, и сдвиг для центровки. */
export function fitScale(world: { width: number; height: number }, view: { width: number; height: number }, options: PfFitOptions = {}): PfFit {
  const padX = options.padX ?? PF_FIT_PADS.padX, padTop = options.padTop ?? PF_FIT_PADS.padTop, padBottom = options.padBottom ?? PF_FIT_PADS.padBottom;
  const min = options.min ?? 0.3, max = options.max ?? 1.4;
  const room = { width: Math.max(1, view.width - 2 * padX), height: Math.max(1, view.height - padTop - padBottom) };
  const raw = world.width > 0 && world.height > 0 ? (options.byWidthOnly ? room.width / world.width : Math.min(room.width / world.width, room.height / world.height)) : max;
  const scale = Math.min(max, Math.max(min, raw));
  return {
    scale,
    x: (view.width - world.width * scale) / 2,
    y: padTop + (room.height - world.height * scale) / 2,
    fits: raw >= min,
    byWidth: Math.min(max, Math.max(min, world.width > 0 ? room.width / world.width : max)),
  };
}

/* ── Схема целиком: граф → размеры → раскладка, свёрнутые блоки, когда полные не читаются ── */

/** Ниже этого масштаба полные блоки не читаются (операции 13 px при 0,72 — 9,4 px на экране; вид держится до 0,70 —
 *  9,1 px) — схема сворачивает блоки в строку. Порог был 0,6 (7,8 px) — настоящие карточки при 1366 были мелкими. */
export const PF_READABLE_SCALE = 0.72;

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
  /** Свои размеры блоков (измерены на экране); иначе `pfBlockSize`. Функция — размеры для полных или свёрнутых блоков. */
  sizes?: ReadonlyMap<string, { width: number; height: number }> | ((compact: boolean) => ReadonlyMap<string, { width: number; height: number }> | undefined);
  /** Ширина подписи стрелки (экран меряет шрифтом); иначе pfTextWidth. */
  measure?: (text: string) => number;
  /** Вид, выбранный в прошлый раз: держится, пока масштаб не ушёл от порога дальше PF_MODE_HYSTERESIS — окно, дрогнувшее
   *  на 1–2 px, не переключает полные / свёрнутые блоки и подколонки туда-обратно. */
  previous?: { compact: boolean; split: boolean };
  /** Окно схемы стоит в листе, где видимая высота меньше самой схемы: по высоте масштаб не падает ниже PF_READABLE_SCALE
   *  (вид выбирается по честному масштабу, нижняя граница — только на готовую схему; не влезла — вкладка листается). */
  heightFloor?: boolean;
  /** Порог «читается» вместо PF_READABLE_SCALE: планшет и телефон (задание монтажника) держат подписи блоков не мельче 11 / 12 px. */
  readable?: number;
  /** Полные блоки с эскизами (`compact: false`): комплекты в две подколонки, если так заметно крупнее, — а не только когда
   *  одна колонка не читается. */
  bigger?: boolean;
}

/** Запас вокруг порогов выбора вида: прежний вид держится до порога − запас, новый берётся от порога + запас (масштаб),
 *  подколонки — от «крупнее на 10 %» ± 3 %. */
export const PF_MODE_HYSTERESIS = 0.02;

/** На сколько расширять промежутки ради подписей — пробуем от большего: берём, пока схема мельчает не больше чем на
 *  LABEL_GAP_LOSS (подпись «6 проводов» целиком важнее 2 % масштаба). */
const LABEL_GAPS = [150, 90, 40, 20];
const LABEL_GAP_LOSS = 0.97;

/** Готовая раскладка схемы для окна `view` (мир — блоки и стрелки; масштаб заполняет окно по тесной стороне):
 *  1) полные блоки, если читаются (масштаб от PF_READABLE_SCALE);
 *  2) полные, комплекты первой колонки — в две подколонки, если колонка комплектов выше остальных и так читается;
 *  3) иначе свёрнутые («ПФ 11 Сросток С2», операции во всплывающей карточке) — в две подколонки, если так заметно крупнее.
 *  Лишнее место по ширине уходит в промежутки под подписи стрелок (до 150 px). */
export function pfSchemeView(route: GraphRoute, view: { width: number; height: number }, options: PfSchemeViewOptions = {}): PfSchemeView {
  return pfSchemeChoose(pfSchemeGraph(route), view, options);
}

/** То же для готового графа (экран показывает часть блоков — `only`). */
export function pfSchemeChoose(graph: PfSchemeGraph, view: { width: number; height: number }, options: PfSchemeViewOptions = {}): PfSchemeView {
  const readableAt = options.readable ?? PF_READABLE_SCALE;
  const chosen = pfSchemeMode(graph, view, options);
  const { fit } = chosen;
  if (!options.heightFloor || view.width <= 0 || fit.scale >= readableAt || fit.byWidth <= fit.scale) return chosen;
  // Выше окна по высоте, но по ширине место есть: не мельче читаемого — схема выше окна, вкладка листается.
  const max = options.fit?.max ?? 1.4;
  const scale = Math.min(readableAt, fit.byWidth, max);
  const padTop = options.fit?.padTop ?? PF_FIT_PADS.padTop;
  return { ...chosen, fit: { ...fit, scale, x: (view.width - chosen.layout.width * scale) / 2, y: padTop, fits: false } };
}

function pfSchemeMode(graph: PfSchemeGraph, view: { width: number; height: number }, options: PfSchemeViewOptions): PfSchemeView {
  const orientation = options.orientation ?? "LR";
  const size = options.size ?? "wide";
  const floor = options.readable ?? PF_READABLE_SCALE;
  const sizesFor = (compact: boolean) => (typeof options.sizes === "function" ? options.sizes(compact) : compact ? undefined : options.sizes);
  const build = (compact: boolean, split: boolean, labelGap: number) => {
    const metrics = compact && size !== "phone" ? PF_BLOCK.compact : PF_BLOCK[size];
    const own = sizesFor(compact);
    const nodes = graph.nodes.map((node): PfLayoutNode => ({
      key: node.key, order: node.number, kit: node.kit,
      ...(own?.get(node.key) ?? pfBlockSize(node, metrics, compact)),
    }));
    const gapMain = size === "phone" ? 34 : compact || size === "narrow" ? 52 : 84;
    const gapCross = size === "phone" ? 14 : compact ? 12 : 20;
    const layout = pfSchemeLayout(nodes, graph.links, {
      orientation, gapMain, gapCross, kitSplit: split, kitTrunk: compact, labels: compact || orientation === "TB" ? "main" : "all", labelGap, measure: options.measure,
    });
    const fit = fitScale(layout, view.width > 0 ? view : { width: layout.width + 64, height: layout.height + 48 }, options.fit);
    return { graph, layout, fit, compact, metrics };
  };
  const best = (compact: boolean, split: boolean) => {
    // Окна ещё нет (первый кадр, печать) — подписям места сколько нужно: вписывать не во что.
    if (view.width <= 0 && orientation === "LR") return build(compact, split, LABEL_GAPS[0]);
    const base = build(compact, split, 0);
    if (orientation === "TB" || !graph.links.some((link) => link.label)) return base;
    for (const extra of LABEL_GAPS) {
      const wide = build(compact, split, extra);
      if (wide.fit.scale >= base.fit.scale * LABEL_GAP_LOSS - 0.001 && (compact || wide.fit.scale >= floor || base.fit.scale < floor)) return wide;
    }
    return base;
  };
  const previous = options.previous;
  const was = (compact: boolean, split: boolean) => Boolean(previous) && previous!.compact === compact && previous!.split === split;
  // Порог «читается» для вида: свой прежний — ниже на запас, чужой — выше на запас.
  const readable = (one: PfSchemeView) => one.fit.scale >= floor
    + (!previous ? 0 : was(one.compact, one.layout.split) ? -PF_MODE_HYSTERESIS : PF_MODE_HYSTERESIS);
  const better = (one: PfSchemeView, two: PfSchemeView) => {
    if (!two.layout.split) return one;
    const ratio = !previous ? 1.1 : was(two.compact, true) ? 1.07 : was(one.compact, false) ? 1.13 : 1.1;
    // Одна колонка не влезает в видимую высоту на читаемом масштабе, а две подколонки крупнее — берём их.
    if (!(one.fit.scale >= floor) && two.fit.scale > one.fit.scale * 1.02) return two;
    return two.fit.scale > one.fit.scale * ratio ? two : one;
  };
  if (options.compact === true) return better(best(true, false), best(true, true));
  const full = best(false, false);
  if (view.width <= 0) return full;
  const fullSplit = best(false, true);
  if (options.bigger && options.compact === false) return better(full, fullSplit);
  // Прежний вид — полные в подколонках и он всё ещё читается: держим его, пока полные без подколонок не стали заметно
  // читаемее.
  if (was(false, true) && fullSplit.layout.split && readable(fullSplit) && !(full.fit.scale >= floor + PF_MODE_HYSTERESIS)) return fullSplit;
  if (readable(full)) return full;
  if (options.compact === false) return better(full, fullSplit);
  if (fullSplit.layout.split && readable(fullSplit)) return fullSplit;
  return better(best(true, false), best(true, true));
}
