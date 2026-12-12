import type { EtkRoute, ProductionOperation, ProductionTask } from "./api";
import type { PfBlockProgress } from "./PfScheme";
import { pfSchemeGraph } from "./pfSchemeLayout";
import "./PfWorkerStrip.css";

/* Строка под схемой в задании монтажника (TC-E T5, макет TC-MOCK 06): «Получить: … — готово · Сдать: ПФ N «имя»».
   Данные — только то, что окно задания уже имеет: операция монтажника из «Моих заданий» (входы с «штук на изделие»,
   коробки готовых входов, «ждёт этап N: сдано X из Y», сколько сдать) и схема карточки (кому идёт выход). Кто делает
   источник и кто получает выход, «Мои задания» не отдают — этих имён строка не пишет. */

export interface PfStripSource {
  key: string;
  number: number;
  name: string;
  kit: boolean;
  /** Сколько штук источника нужно на всю работу: «штук на изделие» входа × сдать; нет «на изделие» — null. */
  need: number | null;
  /** Сколько уже лежит в подтверждённых коробках, шт. */
  ready: number;
  /** Коробок. */
  boxes: number;
  /** Источник ещё делается: сдано X из Y (ответ «ждёт этап N»). */
  waiting: { handed: number; need: number } | null;
  state: "ready" | "partial" | "waiting" | "none";
}

export interface PfStripTarget { key: string; number: number; name: string }

export interface PfStripModel {
  /** Операция монтажника выполнена: брать нечего. */
  finished: boolean;
  /** Блок без входов (начало ветки): берёт материалы со склада по комплектации, а не готовые ПФ. */
  first: boolean;
  sources: PfStripSource[];
  /** Сколько сдать по заданию, шт (null — не известно). */
  handOver: number | null;
  /** Сколько уже сдано, шт (из хода блока). */
  handed: number | null;
  /** Куда уходит выход: блоки-потребители; изделие — в ОТК. */
  targets: PfStripTarget[];
  final: boolean;
}

const toNumber = (value: unknown): number => {
  const parsed = Number(String(value ?? "").replace(",", "."));
  return Number.isFinite(parsed) ? parsed : 0;
};

/** «40», «5,7»: до десятых, запятая. */
export const pfQty = (value: number): string => String(Math.round(value * 10) / 10).replace(".", ",");

/** Операция монтажника в задании: та, что стоит на его блоке (`stage_key`); иначе первая. */
function ownOperation(task: Pick<ProductionTask, "operations"> | undefined, key: string): ProductionOperation | undefined {
  const operations = task?.operations ?? [];
  return operations.find((operation) => operation.stage_key === key) ?? operations[0];
}

export function pfWorkerStrip(route: Pick<EtkRoute, "blocks" | "edges"> & { final?: string }, key: string,
  task: Pick<ProductionTask, "operations" | "quantity"> | undefined, progress?: PfBlockProgress): PfStripModel | null {
  const graph = pfSchemeGraph(route);
  const node = graph.nodes.find((item) => item.key === key);
  if (!node) return null;
  const byKey = new Map(graph.nodes.map((item) => [item.key, item]));
  const operation = ownOperation(task, key);
  const required = operation ? (toNumber(operation.required_quantity) || toNumber(task?.quantity)) : 0;
  const readiness = operation?.readiness;
  const inputs = operation?.inputs ?? [];
  const sources = graph.links.filter((link) => link.to === key).flatMap((link) => {
    const source = byKey.get(link.from);
    if (!source) return [];
    const input = inputs.find((item) => item.position === source.number);
    const perUnit = input ? toNumber(input.per_unit) : 0;
    const boxes = (readiness?.boxes ?? []).filter((box) => box.operation_position === source.number);
    const ready = boxes.reduce((sum, box) => sum + toNumber(box.quantity), 0);
    const need = perUnit > 0 && required > 0 ? perUnit * required : null;
    const waiting = readiness?.state === "waiting_stage" && readiness.source_position === source.number
      ? { handed: toNumber(readiness.handed), need: toNumber(readiness.need) } : null;
    // Ждёт: источник ещё делается (сдано X из Y). Готово — коробки есть; меньше нужного — частично.
    const state: PfStripSource["state"] = waiting ? "waiting"
      : ready > 0 ? (need !== null && ready < need - 0.05 ? "partial" : "ready") : "none";
    return [{ key: source.key, number: source.number, name: source.name, kit: source.kit, need, ready, boxes: boxes.length, waiting, state }];
  }).sort((a, b) => a.number - b.number);
  const targets = [...new Set(graph.links.filter((link) => link.from === key).map((link) => link.to))]
    .flatMap((to) => { const item = byKey.get(to); return item ? [{ key: item.key, number: item.number, name: item.name }] : []; })
    .sort((a, b) => a.number - b.number);
  const finished = operation?.state === "выполнена" || readiness?.state === "done";
  return {
    finished, first: sources.length === 0, sources, targets, final: node.final,
    handOver: required > 0 ? required : null,
    handed: progress && progress.total ? progress.done ?? 0 : null,
  };
}

const sourceText = (source: PfStripSource): string => {
  const need = source.need !== null ? ` из ${pfQty(source.need)}` : "";
  if (source.state === "waiting" && source.waiting) return `ждёт: сдано ${pfQty(source.waiting.handed)} из ${pfQty(source.waiting.need)} шт`;
  if (source.state === "partial") return `готово ${pfQty(source.ready)}${need} шт`;
  if (source.state === "ready") return `готово ${pfQty(source.ready)} шт`;
  return "пока нет";
};

const tone = (state: PfStripSource["state"]) => ({ ready: "ok", partial: "warn", waiting: "warn", none: "danger" })[state];

export function PfWorkerStrip({ route, blockKey, task, progress }: {
  route: Pick<EtkRoute, "blocks" | "edges"> & { final?: string };
  blockKey: string;
  /** Задание из «Моих заданий» с операцией монтажника. */
  task: Pick<ProductionTask, "operations" | "quantity"> | undefined;
  progress?: PfBlockProgress;
}) {
  const model = pfWorkerStrip(route, blockKey, task, progress);
  if (!model) return null;
  const { sources, targets } = model;
  const hasGive = targets.length > 0 || model.final;
  if (model.finished && !hasGive) return null;
  return <div className="pfws" role="group" aria-label="Что взять и кому сдать">
    {!model.finished && sources.length > 0 && <div className="pfws-row">
      <b className="pfws-k">Получить</b>
      <ul className="pfws-list">
        {sources.map((source) => <li key={source.key} className="pfws-item">
          <span className="pfws-src"><b className="pfws-no">ПФ {source.number}</b> {source.name}</span>
          <span className={`pfws-st tone-${tone(source.state)}`}>{sourceText(source)}</span>
          {source.need !== null && source.state !== "partial" && source.state !== "waiting" && <small className="pfws-need">нужно {pfQty(source.need)} шт</small>}
        </li>)}
      </ul>
    </div>}
    {!model.finished && model.first && <div className="pfws-row">
      <b className="pfws-k">Получить</b>
      <span className="pfws-plain">комплектующие по комплектации — готовых ПФ на входе нет</span>
    </div>}
    {hasGive && <div className="pfws-row">
      <b className="pfws-k">Сдать</b>
      <div className="pfws-plain">
        {model.handOver !== null && <div>
          <b className="num">{pfQty(model.handOver)} шт</b>
          {model.handed !== null && <small className="pfws-need"> · сдано {pfQty(model.handed)} из {pfQty(model.handOver)}</small>}
        </div>}
        {targets.length > 0
          ? targets.map((target) => <div key={target.key}>→ <b className="pfws-no">ПФ {target.number}</b> «{target.name}»</div>)
          : <div>→ в ОТК и на склад готовой продукции</div>}
      </div>
    </div>}
  </div>;
}
