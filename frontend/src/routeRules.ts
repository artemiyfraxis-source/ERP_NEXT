/* Правила схемы ПФ в момент правки (TC-E T4, макет 03): сказать, что нельзя, пока операцию ещё тащат, а не ответом 422
   после «Сохранить». Сервер остаётся единственным источником правды: здесь только зеркало тех правил, что он проверяет
   при «Сохранить ПФ» (`application._hand_route`), теми же словами и в том же порядке:
   1. разбор стрелок `domain/route.py` `_per_unit` — «количество на стрелке … должно быть числом больше нуля»;
   2. структура `validate_route` — `routeLogic.routeProblem` над схемой, названной и упорядоченной как на сервере
      (`parse_route`: пустое имя — продукт последней операции блока, у изделия — название сборки; `_ordered`);
   3. только у коаксиала (`build_config.mode == "coax"`) — `domain/pf_split.py` `validate_coax_finishing`.
   Ответ — текст после «Схема полуфабрикатов: » (префикс `RouteError`), null — сервер схему примет по этим правилам. */

import { routeProblem, type Route, type RouteBlock, type RouteOp } from "./routeLogic";

/** Префикс сообщений сервера о схеме (`domain/route.py` `PREFIX`). */
export const ROUTE_PREFIX = "Схема полуфабрикатов";

/** Правила коаксиала (`pf_split.validate_coax_finishing`) — слово в слово. */
export const COAX_RULE = {
  color: "Цветовая маркировка разъёмов должна завершать итоговый ПФ",
  labelBeforeHeat: "Наклейка этикеток должна быть в итоговом ПФ непосредственно перед усадкой прозрачной ТУТ",
  afterAssembly: "Наклейку этикеток и усадку прозрачной ТУТ выполняют после сборки разъёмов",
  printedIntoFinal: "Напечатанные этикетки должны поступать в итоговый ПФ",
} as const;

/** Операция, как её видит проверка сервера (`etk_builder._route_ops`): тип и opKey генератора, название продукта. */
export interface RuleOp { position: number; type: string; key: string; name: string }

export interface RuleContext {
  ops: RuleOp[];
  /** Название изделия: `build_config.assemblyName` или `kit.name`. */
  finalName: string;
  /** ЭТК с вкладки «КОАКС»: действуют правила коаксиала. */
  coax: boolean;
}

type Rec = Record<string, unknown>;
const rec = (value: unknown): Rec => (value && typeof value === "object" && !Array.isArray(value) ? value as Rec : {});
const records = (value: unknown): Rec[] => (Array.isArray(value) ? value.filter((item) => item && typeof item === "object" && !Array.isArray(item)) as Rec[] : []);
const text = (value: unknown): string => (value == null || value === false ? "" : String(value));

/** Операции, название изделия и вид сборки — из документа ЭТК, как у сервера. Название операции — строки её результата
 *  через «; », иначе заголовок, код, «Операция N» (сервер у «Сложной сборки» берёт его из цепочки генератора — см.
 *  README сверки: тогда имя блока в тексте может отличаться, само правило — нет). */
export function ruleContext(document: Rec | null | undefined): RuleContext {
  const operations = records(document?.operations);
  const config = rec(document?.build_config);
  const kit = rec(document?.kit);
  const configOps = records(config.ops);
  const aligned = configOps.length === operations.length;
  const ops = operations.map((operation, index): RuleOp => {
    const source = aligned ? configOps[index] : operation;
    const rows = [...new Set(records(operation.result).map((row) => text(row.name)).filter(Boolean))].join("; ");
    const name = rows || text(operation.title || operation.code);
    return {
      position: index + 1,
      type: text(source.type || operation.type),
      key: text(source.opKey),
      name: name || `Операция ${index + 1}`,
    };
  });
  return { ops, finalName: text(config.assemblyName || kit.name), coax: config.mode === "coax" };
}

/** Схема с именами, которые даст ей сервер (`parse_route`): своё имя, иначе у изделия — название сборки, иначе —
 *  продукт последней операции блока (по ручному порядку). */
export function serverNamed(route: Route, context: RuleContext): Route {
  const names = new Map(context.ops.map((op) => [op.position, op.name]));
  return {
    ...route,
    blocks: route.blocks.map((block) => {
      const own = block.name.trim();
      if (own || !block.ops.length) return own === block.name ? block : { ...block, name: own };
      return { ...block, name: (block.final ? context.finalName : "") || names.get(block.ops[block.ops.length - 1]) || "" };
    }),
  };
}

/** Порядок сервера (`_ordered`): блоки по первой операции, при равенстве — по ключу (сравнение строк Python), стрелки —
 *  по порядку их блоков; операции внутри блока — ручной порядок. */
function serverOrdered(route: Route): Route {
  const first = (block: RouteBlock) => (block.ops.length ? Math.min(...block.ops) : 0);
  const blocks = [...route.blocks].sort((a, b) => first(a) - first(b) || (a.key < b.key ? -1 : a.key > b.key ? 1 : 0));
  const order = new Map(blocks.map((block, index) => [block.key, index]));
  const edges = [...route.edges].sort((a, b) => (order.get(a.from) ?? -1) - (order.get(b.from) ?? -1) || (order.get(a.to) ?? -1) - (order.get(b.to) ?? -1));
  return { blocks, edges };
}

const sameList = (a: readonly number[], b: readonly number[]) => a.length === b.length && a.every((value, index) => value === b[index]);

/** Зеркало `pf_split.validate_coax_finishing`: схема уже прошла проверку структуры (итоговый блок один). */
export function coaxFinishingProblem(route: Route, ops: readonly RuleOp[]): string | null {
  const final = route.blocks.find((block) => block.final);
  if (!final) return null;
  const byKey = new Map<string, RuleOp>();
  ops.forEach((op) => byKey.set(op.key, op));
  const colors = ops.filter((op) => op.type === "coaxConnColor").map((op) => op.position);
  if (colors.length && !sameList(final.ops.slice(-colors.length), colors)) return COAX_RULE.color;
  if (!["coaxProtectIns", "coaxInsLabel", "coaxHeat"].every((key) => byKey.has(key))) return null;
  const label = byKey.get("coaxInsLabel")!.position, heat = byKey.get("coaxHeat")!.position;
  if (!final.ops.includes(label) || !final.ops.includes(heat) || final.ops.indexOf(heat) !== final.ops.indexOf(label) + 1) return COAX_RULE.labelBeforeHeat;
  const later = new Set(final.ops.slice(final.ops.indexOf(heat) + 1));
  if (ops.some((op) => later.has(op.position) && op.type !== "coaxVswr" && op.type !== "coaxConnColor")) return COAX_RULE.afterAssembly;
  const printed = byKey.get("coaxPrintLabel");
  if (printed) {
    const source = route.blocks.find((block) => block.ops.includes(printed.position));
    if (source && source.key !== final.key && !route.edges.some((edge) => edge.from === source.key && edge.to === final.key)) return COAX_RULE.printedIntoFinal;
  }
  return null;
}

/** Что сервер скажет о схеме при «Сохранить ПФ» (текст после «Схема полуфабрикатов: »); null — примет. `route` — схема
 *  в том виде, в каком уйдёт на сервер (имена изменённых блоков уже сброшены — `EtkPfList.pfSaveRoute`). */
export function routeRuleProblem(route: Route, context: RuleContext): string | null {
  const named = serverNamed(route, context);
  const label = new Map(named.blocks.map((block) => [block.key, `«${block.name || block.key}»`]));
  for (const edge of named.edges) {
    if (!(Number.isFinite(edge.per_unit) && edge.per_unit > 0)) {
      return `количество на стрелке ${label.get(edge.from) ?? `«${edge.from}»`} → ${label.get(edge.to) ?? `«${edge.to}»`} должно быть числом больше нуля`;
    }
  }
  const ops: RouteOp[] = context.ops.map((op) => ({ position: op.position, key: String(op.position), type: op.type, code: "", label: op.name, minutes: null }));
  const structure = routeProblem(serverOrdered(named), ops, context.finalName);
  if (structure) return structure;
  return context.coax ? coaxFinishingProblem(named, context.ops) : null;
}

/** Нарушение, которое вносит правка: у новой схемы есть замечание, и оно не то, что было до правки (схема, сохранённая
 *  ещё по старым правилам, не запирает все переносы). */
export function moveProblem(before: Route, after: Route, context: RuleContext): string | null {
  const next = routeRuleProblem(after, context);
  return next && next !== routeRuleProblem(before, context) ? next : null;
}
