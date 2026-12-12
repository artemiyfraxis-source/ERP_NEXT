/* Схема полуфабрикатов (ARCH-TRACK-1): блок = один полуфабрикат из одной и более операций, стрелка = «сколько штук
   полуфабриката берёт следующий блок». Модель и проверки повторяют backend `techcards/domain/route.py`; сервер всё
   равно проверяет схему при сборке (422 «Схема полуфабрикатов: …»). Операции — по номерам (1 = первая в ЭТК). */

import type { EtkRouteBlock, EtkRouteEdge } from "./api";
import { etkRouteOf, operationTimeSummary } from "./etkRoute";

/** Правимая часть `document.route` — то, что уходит в `build_config.route` (итоги считаются заново). */
export type RouteBlock = Pick<EtkRouteBlock, "key" | "name" | "ops" | "final" | "components" | "kit">;
export type RouteEdge = EtkRouteEdge;
export type Route = { blocks: RouteBlock[]; edges: RouteEdge[] };

/** Операция, которая попадёт в сборку: position — номер в ЭТК, key — устойчивый ключ формы, minutes — норма на партию,
    number — номер в списке операций формы (отличается от position, когда у операции выше нет шаблона), code — код карты
    БД.ОП, codeNote — чем выбранная карта отличается от той, что просило правило («вместо CUT_WIRE+2crimp — нет карты»),
    side — сторона жгута, на которой идёт операция (карточки «Сторона А/В собрана» на схеме, routeCards.ts). */
export type RouteOp = {
  position: number; key: string; type: string; code: string; label: string; minutes: number | null; number?: number; codeNote?: string;
  side?: "A" | "B";
  unknownTime?: boolean;
};

export type BlockTotals = {
  minutes: number | null;   // Σ норм операций блока на партию
  unit: number | null;      // на одну штуку полуфабриката блока
  rolled: number | null;    // на штуку, со всеми входами: unit + Σ per_unit × rolled входа
  inputs: number;           // входящих полуфабрикатов на один: Σ per_unit входящих стрелок
  opCount: number;          // операций в блоке и во всех блоках до него
  unknownOperations?: number;
  rolledUnknownOperations?: number;
};

/** Отрезки трубок ждут операцию, которая их надевает: «Надеть ТУТ», заделку свободного конца, «Монтаж ТУТ» коаксиала
    (796К.2 КБ1, 15.10: трубки коакса уходили в «Пайку центрального контакта А»). Зеркало backend `domain/route.py`. */
const TUT_CUTS = new Set(["cutTut", "coaxCutTut"]);
const TUT_TAKERS = new Set(["insTut", "endCap", "coaxInsTut"]);
const SOURCE_TYPES = new Set(["cutWire", "cutWireStrip", "cutWireCrimp", "coaxCut"]);

/** «0,3333» — штук на стрелке: запятая, до четырёх знаков, без хвостовых нулей (минуты — `formatMinutes` из etkRoute). */
export function formatPerUnit(value: number): string {
  return String(Math.round(value * 10000) / 10000).replace(".", ",");
}

export function parsePositive(text: string): number | null {
  const number = Number(text.trim().replace(",", "."));
  return text.trim() !== "" && Number.isFinite(number) && number > 0 ? number : null;
}

/** Блоки — по первому номеру операции, стрелки — по блокам. `keep` — порядок операций внутри блока ручной (ПФ ЭТК,
    13.10: порядок `block.ops` и есть порядок работы, «05, 03» в одном ПФ можно); без него операции идут по возрастанию. */
function ordered(route: Route, keep = false): Route {
  const first = (block: RouteBlock) => (block.ops.length ? Math.min(...block.ops) : 0);
  const blocks = route.blocks
    .map((block) => ({ ...block, ops: keep ? [...block.ops] : [...block.ops].sort((a, b) => a - b) }))
    .sort((a, b) => first(a) - first(b) || a.key.localeCompare(b.key));
  const order = new Map(blocks.map((block, index) => [block.key, index]));
  const edges = [...route.edges].sort((a, b) => (order.get(a.from) ?? -1) - (order.get(b.from) ?? -1)
    || (order.get(a.to) ?? -1) - (order.get(b.to) ?? -1));
  return { blocks, edges };
}

/** Схема без правок: по блоку на операцию, цепочка по тем же правилам, что у ЭТК (резка начинает ветку, кусочки ТУТ
    ждут «Надеть ТУТ» / заделку, остальные операции забирают все открытые ветки). */
export function deriveRoute(ops: RouteOp[]): Route {
  if (!ops.length) return { blocks: [], edges: [] };
  const lastPosition = ops[ops.length - 1].position;
  const blocks: RouteBlock[] = [];
  const edges: RouteEdge[] = [];
  let heads: string[] = [];
  let tut: string[] = [];
  let labels: string[] = [];
  for (const op of ops) {
    const key = `b${op.position}`;
    blocks.push({ key, name: "", ops: [op.position], final: op.position === lastPosition, components: [] });
    if (op.key === "coaxPrintLabel") { labels.push(key); continue; }
    if (TUT_CUTS.has(op.type)) { tut.push(key); continue; }
    if (SOURCE_TYPES.has(op.type) || op.code.toUpperCase().startsWith("CUT_")) { heads.push(key); continue; }
    const takesLabels = op.key === "coaxInsLabel";
    const takesTubes = TUT_TAKERS.has(op.type) && !takesLabels;
    const inputs = heads.concat(takesTubes ? tut : [], takesLabels ? labels : []);
    if (takesTubes) tut = [];
    if (takesLabels) labels = [];
    inputs.forEach((from) => edges.push({ from, to: key, per_unit: 1 }));
    heads = [key];
  }
  const finalKey = `b${lastPosition}`;
  heads.concat(tut, labels).filter((key) => key !== finalKey).forEach((from) => edges.push({ from, to: finalKey, per_unit: 1 }));
  return ordered({ blocks, edges });
}

/** Схема из `build_config.route` (то, что ушло на сервер): разбор общий с полосой «Маршрут» в ЭТК; не схема — null. */
export function parseRoute(raw: unknown): Route | null {
  const parsed = etkRouteOf({ route: raw });
  if (!parsed) return null;
  return ordered({
    blocks: parsed.blocks.map(({ key, name, ops, final, components, kit }) => ({
      key, name: name.trim(), ops, final, components, ...(kit ? { kit } : {}),
    })),
    edges: parsed.edges,
  });
}

/** Тело `build_config.route`: имя только если его правили руками (пустое сервер берёт из результата последней операции).
    Отметка ПФ-комплекта (`kit`) и подпись стрелки (`item`) — только если есть: «Сохранить ПФ» их не теряет. */
export function routePayload(route: Route, keep = false): Record<string, unknown> {
  const sorted = ordered(route, keep);
  return {
    blocks: sorted.blocks.map((block) => ({
      key: block.key,
      ...(block.name.trim() ? { name: block.name.trim() } : {}),
      ops: block.ops, final: block.final,
      ...(block.kit ? { kit: true } : {}),
      ...(block.components.length ? { components: block.components } : {}),
    })),
    edges: sorted.edges.map((edge) => ({
      from: edge.from, to: edge.to, per_unit: edge.per_unit, ...(edge.item?.trim() ? { item: edge.item.trim() } : {}),
    })),
  };
}

/** Название блока на экране: своё, иначе — название последней операции блока. Итоговый блок без операций — изделие.
    `productOnFinal` — итоговый блок называется изделием и тогда, когда у него есть операции (ручная сборка); схема
    генератора показывает у итога его операции, а изделие — отдельной строкой «итог: …». */
export function blockTitle(block: RouteBlock, ops: RouteOp[], finalName = "", productOnFinal = true): string {
  if (block.name.trim()) return block.name.trim();
  if (block.final && finalName.trim() && (productOnFinal || !block.ops.length)) return finalName.trim();
  const last = block.ops.length ? Math.max(...block.ops) : 0;
  return ops.find((op) => op.position === last)?.label || `Блок ${block.key.replace(/^b/, "")}`;
}

/** Коды карт БД.ОП операций блока по порядку («CUT_WIRE+2crimp · INS_terminal_2.50») и пометки о замене карты. */
export function blockCodes(block: RouteBlock, ops: RouteOp[]): { codes: string; note: string } {
  const own = [...block.ops].sort((a, b) => a - b).map((position) => ops.find((op) => op.position === position)).filter((op): op is RouteOp => !!op);
  const unique = (items: string[]) => [...new Set(items.filter(Boolean))];
  return { codes: unique(own.map((op) => op.code.trim())).join(" · "), note: unique(own.map((op) => op.codeNote?.trim() || "")).join("; ") };
}

/** Блоки по порядку в ЭТК — по первой операции. */
export function blockSequence(route: Route): RouteBlock[] {
  return ordered(route).blocks;
}

/** «Выше» (−1) / «Ниже» (+1): операции блока меняются местами в ЭТК с операциями соседнего по порядку блока (на местах,
    которые занимают оба). Ответ: `order[n − 1]` — старый номер операции, что встаёт на место n, и схема с новыми номерами
    (состав блоков и стрелки те же). Двигать некуда — null. */
export function moveBlock(route: Route, key: string, dir: -1 | 1, count: number): { order: number[]; route: Route } | null {
  const sequence = blockSequence(route);
  const index = sequence.findIndex((block) => block.key === key);
  const other = sequence[index + dir];
  if (index < 0 || !other) return null;
  const [upper, lower] = dir < 0 ? [sequence[index], other] : [other, sequence[index]];
  const slots = [...upper.ops, ...lower.ops].sort((a, b) => a - b);
  const moved = [...upper.ops].sort((a, b) => a - b).concat([...lower.ops].sort((a, b) => a - b));
  const order = Array.from({ length: Math.max(count, ...slots) }, (_, at) => at + 1);
  slots.forEach((slot, at) => { order[slot - 1] = moved[at]; });
  const place = new Map(order.map((old, at) => [old, at + 1]));
  return { order, route: ordered({ ...route, blocks: route.blocks.map((block) => ({ ...block, ops: block.ops.map((position) => place.get(position) ?? position) })) }) };
}

/** Порядок Кана: блоки, у которых все входы уже стоят. Короче числа блоков — в схеме есть цикл. */
function kahn(route: Route): string[] {
  const incoming = new Map(route.blocks.map((block) => [block.key, 0]));
  route.edges.forEach((edge) => incoming.set(edge.to, (incoming.get(edge.to) ?? 0) + 1));
  const ready = route.blocks.filter((block) => !incoming.get(block.key)).map((block) => block.key);
  const order: string[] = [];
  while (ready.length) {
    const key = ready.shift()!;
    order.push(key);
    route.edges.filter((edge) => edge.from === key).forEach((edge) => {
      incoming.set(edge.to, (incoming.get(edge.to) ?? 0) - 1);
      if (!incoming.get(edge.to)) ready.push(edge.to);
    });
  }
  return order;
}

function topoOrder(route: Route): string[] | null {
  const order = kahn(route);
  return order.length === route.blocks.length ? order : null;
}

/** Что не так со схемой, словами для технолога; null — схема годится. Те же правила, что у сервера. */
export function routeProblem(route: Route, ops: RouteOp[], finalName = ""): string | null {
  if (!route.blocks.length) return "нет ни одного блока";
  const byKey = new Map<string, RouteBlock>();
  const title = (block: RouteBlock) => `«${blockTitle(block, ops, finalName)}»`;
  for (const block of route.blocks) {
    if (byKey.has(block.key)) return `ключ блока «${block.key}» повторяется`;
    byKey.set(block.key, block);
    if (!block.ops.length) return `в блоке ${title(block)} нет операций`;
  }
  const known = new Set(ops.map((op) => op.position));
  const owner = new Map<number, RouteBlock>();
  for (const block of route.blocks) {
    for (const position of block.ops) {
      if (!known.has(position)) return `операции ${position} нет в техкарте (операций ${known.size})`;
      const other = owner.get(position);
      if (other) return `операция ${position} входит в несколько блоков — ${title(other)} и ${title(block)}`;
      owner.set(position, block);
    }
  }
  const missing = ops.map((op) => op.position).filter((position) => !owner.has(position));
  if (missing.length) return `${missing.length === 1 ? "операция" : "операции"} ${missing.join(", ")} не ${missing.length === 1 ? "входит" : "входят"} ни в один блок`;
  const finals = route.blocks.filter((block) => block.final);
  if (!finals.length) return "не отмечен итоговый блок (изделие)";
  if (finals.length > 1) return `итоговый блок должен быть один, отмечено: ${finals.map(title).join(", ")}`;
  const pairs = new Set<string>();
  for (const edge of route.edges) {
    const source = byKey.get(edge.from), target = byKey.get(edge.to);
    if (!source) return `стрелка ведёт из неизвестного блока «${edge.from}»`;
    if (!target) return `стрелка ведёт в неизвестный блок «${edge.to}»`;
    if (source === target) return `стрелка из блока ${title(source)} в него же`;
    if (pairs.has(`${edge.from}>${edge.to}`)) return `стрелка ${title(source)} → ${title(target)} повторяется`;
    pairs.add(`${edge.from}>${edge.to}`);
    if (!(edge.per_unit > 0)) return `количество на стрелке ${title(source)} → ${title(target)} должно быть числом больше нуля`;
    if (source.final) return `из итогового блока ${title(source)} не может выходить стрелка`;
  }
  const order = kahn(route);
  if (order.length < route.blocks.length) {
    // Каждый оставшийся блок имеет оставшийся вход: идём по входам назад, пока не вернёмся в уже пройденный блок.
    const stuck = new Set(route.blocks.map((block) => block.key).filter((key) => !order.includes(key)));
    const path = [[...stuck][0]];
    while (path.indexOf(path[path.length - 1]) === path.length - 1) {
      path.push(route.edges.find((edge) => edge.to === path[path.length - 1] && stuck.has(edge.from))!.from);
    }
    const cycle = path.slice(path.indexOf(path[path.length - 1])).reverse();
    return "схема зациклена — " + cycle.map((key) => title(byKey.get(key)!)).join(" → ");
  }
  const reached = new Set([finals[0].key]);
  const queue = [finals[0].key];
  while (queue.length) {
    const key = queue.shift()!;
    route.edges.filter((edge) => edge.to === key && !reached.has(edge.from)).forEach((edge) => { reached.add(edge.from); queue.push(edge.from); });
  }
  const lost = route.blocks.filter((block) => !reached.has(block.key));
  if (lost.length) return `${lost.length === 1 ? "блок" : "блоки"} ${lost.map(title).join(", ")} не ${lost.length === 1 ? "доходит" : "доходят"} до итогового блока`;
  return null;
}

/** Время и входы каждого блока: минуты операций берутся на партию, на штуку — делением на партию. */
export function routeTotals(route: Route, ops: RouteOp[], quantity: number): Map<string, BlockTotals> {
  const batch = quantity > 0 ? quantity : 1;
  const timed = ops.some((op) => op.minutes != null);
  const minutes = new Map(ops.map((op) => [op.position, op.minutes ?? 0]));
  const unknown = new Set(ops.filter((op) => op.minutes == null || op.unknownTime).map((op) => op.position));
  const byKey = new Map(route.blocks.map((block) => [block.key, block]));
  const totals = new Map<string, BlockTotals>();
  const upstream = new Map<string, Set<number>>();
  for (const key of topoOrder(route) ?? []) {
    const block = byKey.get(key)!;
    const incoming = route.edges.filter((edge) => edge.to === key && totals.has(edge.from));
    const own = block.ops.reduce((sum, position) => sum + (minutes.get(position) ?? 0), 0);
    const unit = own / batch;
    upstream.set(key, new Set([...block.ops, ...incoming.flatMap((edge) => [...(upstream.get(edge.from) ?? [])])]));
    const unknownOperations = block.ops.filter((position) => unknown.has(position)).length;
    const rolledUnknownOperations = [...upstream.get(key)!].filter((position) => unknown.has(position)).length;
    totals.set(key, {
      minutes: timed ? own : null,
      unit: timed ? unit : null,
      rolled: timed ? unit + incoming.reduce((sum, edge) => sum + edge.per_unit * (totals.get(edge.from)!.rolled ?? 0), 0) : null,
      inputs: incoming.reduce((sum, edge) => sum + edge.per_unit, 0),
      opCount: upstream.get(key)!.size,
      ...(unknownOperations ? { unknownOperations } : {}),
      ...(rolledUnknownOperations ? { rolledUnknownOperations } : {}),
    });
  }
  return totals;
}

/** Уровень блока для схемы — как `route_levels` на сервере: самый длинный путь от источника (источники — 1, изделие —
    последний); «N», когда на уровне один блок, «N.k», когда несколько (k — по порядку блоков). Схема с циклом — пусто. */
export function routeLevels(route: Route): Map<string, string> {
  const order = topoOrder(route);
  if (!order) return new Map();
  const level = new Map<string, number>();
  order.forEach((key) => level.set(key, 1 + Math.max(0, ...route.edges.filter((edge) => edge.to === key).map((edge) => level.get(edge.from) ?? 0))));
  const sequence = ordered(route).blocks.map((block) => block.key);
  const members = new Map<number, string[]>();
  sequence.forEach((key) => members.set(level.get(key)!, [...(members.get(level.get(key)!) || []), key]));
  const labels = new Map<string, string>();
  members.forEach((keys, number) => keys.forEach((key, index) => labels.set(key, keys.length === 1 ? String(number) : `${number}.${index + 1}`)));
  return labels;
}

/** Линейная схема — одна цепочка блоков (у каждого не больше одного входа и выхода): её рисуем строкой. */
export function routeChain(route: Route): string[] | null {
  if (route.blocks.length < 2 || route.edges.length !== route.blocks.length - 1) return null;
  const ins = new Map<string, number>(), outs = new Map<string, number>();
  for (const edge of route.edges) {
    ins.set(edge.to, (ins.get(edge.to) ?? 0) + 1);
    outs.set(edge.from, (outs.get(edge.from) ?? 0) + 1);
  }
  if ([...ins.values(), ...outs.values()].some((count) => count > 1)) return null;
  const order = topoOrder(route);
  return order && order.length === route.blocks.length ? order : null;
}

export type RouteCell = { level: number; layer: number; row: number; x: number };
/** `layer` — строка рисунка сверху вниз (итог — последняя), `row` — место в строке, `x` — положение центра в «колонках»
    (0 … cols − 1, бывает дробным: блок стоит над своей целью), `level` — расстояние до итога. */
export type RouteLayout = { cells: Map<string, RouteCell>; layers: number; rows: number; cols: number };

/** Схема сверху вниз: уровень блока — самый длинный путь от него до итога, итог внизу. Блоки одного уровня стоят в одной
    строке и центрируются над своими целями; уровень шире `maxPerRow` переносится на следующую строку, а не прокручивается. */
export function routeLayout(route: Route, maxPerRow = 4): RouteLayout {
  const order = topoOrder(route) ?? route.blocks.map((block) => block.key);
  const level = new Map<string, number>();
  [...order].reverse().forEach((key) => level.set(key, route.edges.filter((edge) => edge.from === key && level.has(edge.to))
    .reduce((deep, edge) => Math.max(deep, level.get(edge.to)! + 1), 0)));
  const first = new Map(route.blocks.map((block) => [block.key, block.ops.length ? Math.min(...block.ops) : 0]));
  const top = Math.max(0, ...level.values());
  const limit = Math.max(1, Math.floor(maxPerRow));
  const chunkSizes = (count: number) => {
    const parts = Math.ceil(count / limit), base = Math.floor(count / parts), extra = count % parts;
    return Array.from({ length: parts }, (_, index) => base + (index < extra ? 1 : 0));
  };
  const members = (at: number) => route.blocks.map((block) => block.key).filter((key) => level.get(key) === at);
  let cols = 1;
  for (let at = 0; at <= top; at += 1) if (members(at).length) cols = Math.max(cols, ...chunkSizes(members(at).length));
  const placed = new Map<string, number>();
  const wanted = (key: string) => {
    const to = route.edges.filter((edge) => edge.from === key && placed.has(edge.to)).map((edge) => placed.get(edge.to)!);
    return to.length ? to.reduce((sum, x) => sum + x, 0) / to.length : (cols - 1) / 2;
  };
  // Считаем от итога вверх (цель стоит раньше своих входов), рисуем сверху вниз.
  const chunks: Array<{ at: number; keys: string[] }> = [];
  for (let at = 0; at <= top; at += 1) {
    const keys = members(at);
    if (!keys.length) continue;
    keys.sort((a, b) => (wanted(a) - wanted(b)) || (first.get(a) ?? 0) - (first.get(b) ?? 0));
    let start = 0;
    const parts = chunkSizes(keys.length).map((size) => { const part = keys.slice(start, start + size); start += size; return part; });
    parts.forEach((part) => {
      const x = part.map((key) => Math.min(Math.max(wanted(key), 0), cols - 1));
      for (let index = 1; index < x.length; index += 1) x[index] = Math.max(x[index], x[index - 1] + 1);
      if (x[x.length - 1] > cols - 1) {
        x[x.length - 1] = cols - 1;
        for (let index = x.length - 2; index >= 0; index -= 1) x[index] = Math.min(x[index], x[index + 1] - 1);
      }
      part.forEach((key, index) => placed.set(key, x[index]));
    });
    chunks.push(...parts.map((part) => ({ at, keys: part })));
  }
  const cells = new Map<string, RouteCell>();
  const drawn = chunks.map((chunk, index) => ({ chunk, index })).sort((a, b) => (b.chunk.at - a.chunk.at) || (a.index - b.index)).map((item) => item.chunk);
  drawn.forEach((chunk, layer) => chunk.keys.forEach((key, row) => cells.set(key, { level: chunk.at, layer, row, x: placed.get(key)! })));
  return { cells, layers: drawn.length, rows: Math.max(1, ...drawn.map((chunk) => chunk.keys.length)), cols };
}

/** Блоки, с которыми блок соединён стрелкой: до него и после него. */
export function neighbours(route: Route, key: string) {
  const byKey = new Map(route.blocks.map((block) => [block.key, block]));
  return {
    before: route.edges.filter((edge) => edge.to === key).map((edge) => byKey.get(edge.from)).filter((block): block is RouteBlock => !!block),
    after: route.edges.filter((edge) => edge.from === key).map((edge) => byKey.get(edge.to)).filter((block): block is RouteBlock => !!block),
  };
}

/** Блоки, от которых можно вести новый вход в `key`: не итоговые, ещё не соединённые и не идущие после него. */
export function inputCandidates(route: Route, key: string): RouteBlock[] {
  const downstream = new Set<string>([key]);
  const queue = [key];
  while (queue.length) {
    const next = queue.shift()!;
    route.edges.filter((edge) => edge.from === next && !downstream.has(edge.to)).forEach((edge) => { downstream.add(edge.to); queue.push(edge.to); });
  }
  return route.blocks.filter((block) => !block.final && !downstream.has(block.key) && !route.edges.some((edge) => edge.from === block.key && edge.to === key));
}

function sumEdges(edges: RouteEdge[]): RouteEdge[] {
  const result: RouteEdge[] = [];
  for (const edge of edges) {
    const same = result.find((item) => item.from === edge.from && item.to === edge.to);
    if (!same) { result.push({ ...edge }); continue; }
    same.per_unit += edge.per_unit;
    // Одна стрелка на пару блоков: подписи двух стрелок — через «; ».
    const items = [same.item, edge.item].map((item) => item?.trim()).filter(Boolean);
    if (items.length) same.item = [...new Set(items)].join("; ");
  }
  return result;
}

/** Склеить соседние блоки: операции вместе, остаётся ключ, название и «итоговость» нижнего (того, что берёт полуфабрикат);
    стрелки обоих переходят к склеенному, общие складываются. */
export function mergeBlocks(route: Route, upstream: string, downstream: string, keep = false): Route {
  const up = route.blocks.find((block) => block.key === upstream);
  const down = route.blocks.find((block) => block.key === downstream);
  if (!up || !down || up === down) return route;
  const ops = [...up.ops, ...down.ops];
  const merged: RouteBlock = {
    key: down.key, name: down.name, ops: keep ? ops : ops.sort((a, b) => a - b), final: down.final || (keep && up.final),
    components: [...up.components, ...down.components], ...(down.kit ? { kit: true } : {}),
  };
  const edges = route.edges
    .filter((edge) => !(edge.from === upstream && edge.to === downstream))
    .map((edge) => ({ ...edge, from: edge.from === upstream ? downstream : edge.from, to: edge.to === upstream ? downstream : edge.to }))
    .filter((edge) => edge.from !== edge.to);
  return ordered({ blocks: route.blocks.filter((block) => block.key !== upstream && block.key !== down.key).concat(merged), edges: sumEdges(edges) }, keep);
}

function freeKey(route: Route): string {
  const used = route.blocks.map((block) => Number(/^b(\d+)$/.exec(block.key)?.[1] ?? 0));
  return `b${Math.max(0, ...used) + 1}`;
}

/** Разделить блок после операции `after`: новый блок — операции до неё (получает входы блока), старый — остальные
    (сохраняет ключ, название, выходы); между ними стрелка «1 шт». */
export function splitBlock(route: Route, key: string, after: number, keep = false): Route {
  const block = route.blocks.find((item) => item.key === key);
  if (!block) return route;
  // `keep`: делим по месту операции в ручном порядке блока, а не по номеру.
  const cut = block.ops.indexOf(after) + 1;
  const head = keep ? block.ops.slice(0, cut) : block.ops.filter((position) => position <= after);
  const tail = keep ? block.ops.slice(cut) : block.ops.filter((position) => position > after);
  if (!head.length || !tail.length) return route;
  const created: RouteBlock = { key: freeKey(route), name: "", ops: head, final: false, components: block.components };
  const blocks = route.blocks.map((item) => (item.key === key ? { ...item, ops: tail, components: [] } : item)).concat(created);
  const edges = route.edges.map((edge) => (edge.to === key ? { ...edge, to: created.key } : edge)).concat({ from: created.key, to: key, per_unit: 1 });
  return ordered({ blocks, edges }, keep);
}

/** Перенести операцию в другой блок (из блока, где она не единственная). `at` — место в целевом блоке (ручной порядок
    ПФ: порядок операций сохраняется, в том же блоке — перестановка); без него — в конец и по возрастанию. */
export function moveOp(route: Route, position: number, to: string, at?: number): Route {
  const from = route.blocks.find((block) => block.ops.includes(position));
  const keep = at !== undefined;
  if (!from || !route.blocks.some((block) => block.key === to)) return route;
  const insert = (ops: number[]) => {
    const next = [...ops];
    next.splice(keep ? Math.max(0, Math.min(at, next.length)) : next.length, 0, position);
    return next;
  };
  if (from.key === to) {
    if (!keep) return route;
    const ops = insert(from.ops.filter((item) => item !== position));
    return { ...route, blocks: route.blocks.map((block) => (block.key === to ? { ...block, ops } : block)) };
  }
  if (from.ops.length < 2) return route;
  return ordered({
    blocks: route.blocks.map((block) => (block.key === from.key ? { ...block, ops: block.ops.filter((item) => item !== position) }
      : block.key === to ? { ...block, ops: insert(block.ops) } : block)),
    edges: route.edges,
  }, keep);
}

/** ПФ ЭТК: перенести операцию в ПФ `to` на место `at` (ручной порядок). Единственная операция своего ПФ уносит его с
    собой: ПФ сливается с целевым (его входы и выходы переходят к целевому). `to` = null — операция уходит в новый ПФ,
    который питает прежний (1 шт на штуку). */
export function placeOp(route: Route, position: number, to: string | null, at = 0): Route {
  const from = route.blocks.find((block) => block.ops.includes(position));
  if (!from) return route;
  if (to === null) {
    if (from.ops.length < 2) return route;
    const created: RouteBlock = { key: freeKey(route), name: "", ops: [position], final: false, components: [] };
    return ordered({
      blocks: route.blocks.map((block) => (block.key === from.key ? { ...block, ops: block.ops.filter((item) => item !== position) } : block))
        .concat(created),
      edges: route.edges.concat({ from: created.key, to: from.key, per_unit: 1 }),
    }, true);
  }
  if (from.key !== to && from.ops.length === 1) return moveOp(mergeBlocks(route, from.key, to, true), position, to, at);
  return moveOp(route, position, to, at);
}

export function renameBlock(route: Route, key: string, name: string): Route {
  return { ...route, blocks: route.blocks.map((block) => (block.key === key ? { ...block, name } : block)) };
}

/** Отметка «комплект» (ПФ-комплект «Сложной сборки»: набор деталей на всё изделие). Итоговый блок комплектом не бывает. */
export function setKit(route: Route, key: string, kit: boolean): Route {
  return { ...route, blocks: route.blocks.map((block) => {
    if (block.key !== key) return block;
    const next: RouteBlock = { ...block };
    delete next.kit;
    if (kit && !block.final) next.kit = true;
    return next;
  }) };
}

export function setPerUnit(route: Route, from: string, to: string, perUnit: number): Route {
  return { ...route, edges: route.edges.map((edge) => (edge.from === from && edge.to === to ? { ...edge, per_unit: perUnit } : edge)) };
}

export function addEdge(route: Route, from: string, to: string): Route {
  return ordered({ ...route, edges: route.edges.concat({ from, to, per_unit: 1 }) });
}

export function removeEdge(route: Route, from: string, to: string): Route {
  return { ...route, edges: route.edges.filter((edge) => !(edge.from === from && edge.to === to)) };
}

/* ── Управление мышью (владелец 22.10): операции и блоки схемы перетаскиваются ──────────────────────────────────── */

/** Куда бросили операцию: в блок `block` на место `at` (номер места среди операций блока без самой операции; без `at` —
    в конец), либо `block` = null — на пустое место: операция выходит в новый блок, который питает прежний. Единственная
    операция блока уносит блок с собой: он сливается с целевым. */
export function dropOp(route: Route, position: number, block: string | null, at?: number): Route {
  return placeOp(route, position, block, at ?? Number.MAX_SAFE_INTEGER);
}

/** Склеить перетащенный блок с тем, на который его бросили: остаются ключ и название целевого (перетащили итоговый блок —
    его: изделие не теряется), операции идут по номерам ЭТК. */
export function joinBlocks(route: Route, dragged: string, target: string): Route {
  const from = route.blocks.find((block) => block.key === dragged);
  const to = route.blocks.find((block) => block.key === target);
  if (!from || !to || from === to) return route;
  return from.final ? mergeBlocks(route, target, dragged) : mergeBlocks(route, dragged, target);
}

/** Блок `key` теперь питает блок `target`: его прежние выходы заменяются одной стрелкой (штуки и подпись — те же, если
    такая стрелка уже была). Итоговый блок никого не питает — вернёт ту же схему. */
export function feedBlock(route: Route, key: string, target: string): Route {
  const from = route.blocks.find((block) => block.key === key);
  if (!from || from.final || key === target || !route.blocks.some((block) => block.key === target)) return route;
  const kept = route.edges.find((edge) => edge.from === key && edge.to === target);
  return ordered({
    blocks: route.blocks,
    edges: route.edges.filter((edge) => edge.from !== key).concat(kept ?? { from: key, to: target, per_unit: 1 }),
  });
}

/** Порядок операций ЭТК по порядку блоков: блок — подряд идущие операции, источник раньше блока, который он питает
    (порядок Кана, при равенстве — как стояли). Ответ: `order[n − 1]` — старый номер операции, что встаёт на место n, и
    схема с новыми номерами; `changed` — порядок отличается от текущего. Цикл — null. */
export function settleOrder(route: Route, count: number): { order: number[]; route: Route; changed: boolean } | null {
  const first = (block: RouteBlock) => (block.ops.length ? Math.min(...block.ops) : Infinity);
  const incoming = new Map(route.blocks.map((block) => [block.key, 0]));
  route.edges.forEach((edge) => incoming.set(edge.to, (incoming.get(edge.to) ?? 0) + 1));
  const done: RouteBlock[] = [];
  let rest = [...route.blocks].sort((a, b) => first(a) - first(b) || a.key.localeCompare(b.key));
  while (rest.length) {
    const next = rest.find((block) => !incoming.get(block.key));
    if (!next) return null;
    done.push(next);
    rest = rest.filter((block) => block !== next);
    route.edges.filter((edge) => edge.from === next.key).forEach((edge) => incoming.set(edge.to, (incoming.get(edge.to) ?? 0) - 1));
  }
  const order: number[] = [];
  const place = new Map<number, number>();
  done.forEach((block) => block.ops.forEach((position) => { order.push(position); place.set(position, order.length); }));
  const changed = order.some((old, at) => old !== at + 1) || order.length < count;
  for (let at = 1; at <= count; at += 1) if (!place.has(at)) { order.push(at); place.set(at, order.length); }
  return { order, changed, route: ordered({ ...route, blocks: route.blocks.map((block) => ({ ...block, ops: block.ops.map((position) => place.get(position) ?? position) })) }) };
}

/** Обратная перестановка к `order`: возвращает операции на прежние места. */
export function inverseOrder(order: number[]): number[] {
  const inverse = new Array<number>(order.length);
  order.forEach((old, at) => { inverse[old - 1] = at + 1; });
  return inverse;
}

/** Блоки по порядку ЭТК, операции блоков по возрастанию (без перенумерации операций). */
export function sortedRoute(route: Route): Route {
  return ordered(route);
}

/** Нормы операций ЭТК, минут на партию (как `_operation_minutes` на сервере); документ не от этих же операций — null. */
export function documentMinutes(document: Record<string, unknown> | null | undefined, types: string[]): { minutes: number[]; quantity: number; unknown?: boolean[] } | null {
  const list = document && Array.isArray(document.operations) ? document.operations as Array<Record<string, unknown>> : null;
  if (!list || list.length !== types.length || list.some((item, index) => !item || String(item.type ?? "") !== types[index])) return null;
  const num = (value: unknown) => { const n = Number(String(value ?? "").replace(",", ".")); return Number.isFinite(n) ? n : 0; };
  const config = (document!.build_config && typeof document!.build_config === "object" ? document!.build_config : {}) as Record<string, unknown>;
  const kit = (document!.kit && typeof document!.kit === "object" ? document!.kit : {}) as Record<string, unknown>;
  const quantity = num(config.partQty) || num(kit.part_quantity);
  const batch = quantity > 0 ? quantity : 1;
  const timing = list.map((item) => operationTimeSummary(item, batch));
  return { minutes: timing.map((item) => item.minutes), quantity: batch,
    ...(timing.some((item) => item.unknown) ? { unknown: timing.map((item) => item.unknown) } : {}) };
}
