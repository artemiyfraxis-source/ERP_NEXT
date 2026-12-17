// Контекст рисунков операций «У станка»: снимок генератора, строка генератора операции и ветвь — провода и то, что на них уже
// надето к этой операции (операции той же ветви раньше неё, как `etkPfOpsShown` у эскиза ПФ). Один сборщик для экрана, окна
// увеличения, печати листа операции и печати комплекта — рисунок везде одинаков.
import { etkConfigOp, pfBranch, type PfBranch } from "./etkPfArt";
import { withCoreColors } from "./etkCoreColors";
import { etkFigFacts } from "./etkFigFacts";
import type { FigContext } from "./etkFigSplice";
import { etkOperationEndpoint } from "./etkEndpoint";

type Row = Record<string, unknown>;
const obj = (value: unknown): Row => (value && typeof value === "object" && !Array.isArray(value) ? value as Row : {});
const list = (value: unknown): Row[] => (Array.isArray(value) ? value.filter((item) => item && typeof item === "object") as Row[] : []);
const str = (value: unknown) => (value == null ? "" : String(value));
const SLEEVE_TYPES = new Set(["insWrap", "insTut", "heatTut"]);

/** Ветвь операции: монтаж контактов в разъём и всё, что надето раньше неё в той же ветви (`branch` строки генератора);
 *  нет строки генератора, ветви или разъёма — null (рисунок берёт прежний эскиз). */
export function etkFigBranch(document: Row | null | undefined, operation: Row, batch = 1): PfBranch | null {
  const source = etkConfigOp(document), own = source(operation), name = str(own.branch).trim();
  if (!name || !SLEEVE_TYPES.has(str(operation.type))) return null;
  const position = Math.round(Number(operation.position) || 0);
  const before = withCoreColors(list(document?.operations), document).filter((item) => {
    const at = Math.round(Number(item.position) || 0);
    return at > 0 && at < position && str(source(item).branch).trim() === name;
  });
  return before.length ? pfBranch(before, source, obj(document?.build_config), batch > 0 ? batch : 1, true) : null;
}

export function etkFigContext(document: Row | null | undefined, operation: Row, batch = 0): FigContext {
  const designation = str(operation.connector_article).trim() ? etkOperationEndpoint(document, operation).label : "";
  return { config: obj(document?.build_config), generator: etkConfigOp(document)(operation), branch: etkFigBranch(document, operation, batch), facts: etkFigFacts(document, operation, batch),
    ...(designation ? { designation } : {}) };
}

/** Тираж для рисунков: как у сборщика карты (`_document_batch`) — `partQty` конфигурации, иначе `kit.part_quantity`; нет обоих — 0. */
export function etkFigBatch(document: Row | null | undefined): number {
  const own = (value: unknown) => Number(str(value).replace(",", ".").match(/\d+(?:\.\d+)?/)?.[0]) || 0;
  return own(obj(document?.build_config).partQty) || own(obj(document?.kit).part_quantity);
}
