import type { EtkRoute, ProductionNeighbour, ProductionOperation, ProductionTask } from "./api";
import type { PfBlockProgress } from "./PfScheme";
import { pfSchemeGraph } from "./pfSchemeLayout";
import "./PfWorkerStrip.css";

/* Строка под схемой в задании монтажника (TC-E T5, макет TC-MOCK 06): «Получить: … — готово · Сдать: ПФ N «имя»».
   Данные — только то, что окно задания уже имеет: операция монтажника из «Моих заданий» (входы с «штук на изделие»,
   коробки готовых входов, «ждёт этап N: сдано X из Y», сколько сдать, соседние ПФ — кто их делает и ход: «Смирнова Е.,
   в работе 18 / 40») и схема карточки (кому идёт выход). Соседа в ответе нет (старый ответ) — имён строка не пишет. */

/** Кто делает соседний ПФ и сколько сделано (из `neighbours` «Моих заданий»). */
export interface PfStripWho {
  people: string[];
  state: ProductionNeighbour["state"];
  done: number;
  required: number;
}

export interface PfStripSource {
  key: string;
  number: number;
  name: string;
  kit: boolean;
  /** Сколько штук источника ещё нужно: «штук на изделие» входа × сколько монтажнику осталось сдать (`remaining`
   *  «Моих заданий» — сервер уже вычел сданное, брак и потери выше по графу); без `remaining` — на всю работу.
   *  Нет «на изделие» — null. */
  need: number | null;
  /** Сколько уже лежит в подтверждённых коробках, шт. */
  ready: number;
  /** Коробок. */
  boxes: number;
  /** Источник ещё делается: сдано X из Y (ответ «ждёт этап N»). */
  waiting: { handed: number; need: number } | null;
  state: "ready" | "partial" | "waiting" | "none";
  who?: PfStripWho;
}

export interface PfStripTarget { key: string; number: number; name: string; who?: PfStripWho }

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

/** Сосед по ключу блока, иначе по номеру ПФ (номер — место блока в route.blocks, как позиция операции задания по ПФ). */
function whoOf(list: readonly ProductionNeighbour[] | undefined, key: string, number: number): PfStripWho | undefined {
  const found = (list ?? []).find((item) => item.key === key) ?? (list ?? []).find((item) => !item.key && item.number === number);
  return found ? { people: found.people ?? [], state: found.state, done: toNumber(found.done), required: toNumber(found.required) } : undefined;
}

export function pfWorkerStrip(route: Pick<EtkRoute, "blocks" | "edges"> & { final?: string }, key: string,
  task: Pick<ProductionTask, "operations" | "quantity"> | undefined, progress?: PfBlockProgress): PfStripModel | null {
  const graph = pfSchemeGraph(route);
  const node = graph.nodes.find((item) => item.key === key);
  if (!node) return null;
  const byKey = new Map(graph.nodes.map((item) => [item.key, item]));
  const operation = ownOperation(task, key);
  const required = operation ? (toNumber(operation.required_quantity) || toNumber(task?.quantity)) : 0;
  // Остаток монтажника — число сервера (`_remaining`: достижимое − сданное, своя доля), не пересчитываем его здесь.
  const left = operation?.remaining !== undefined && operation.remaining !== null && String(operation.remaining) !== ""
    ? Math.max(0, toNumber(operation.remaining)) : required;
  const readiness = operation?.readiness;
  const inputs = operation?.inputs ?? [];
  const sources = graph.links.filter((link) => link.to === key).flatMap((link) => {
    const source = byKey.get(link.from);
    if (!source) return [];
    const input = inputs.find((item) => item.position === source.number);
    const perUnit = input ? toNumber(input.per_unit) : 0;
    const boxes = (readiness?.boxes ?? []).filter((box) => box.operation_position === source.number);
    const ready = boxes.reduce((sum, box) => sum + toNumber(box.quantity), 0);
    const need = perUnit > 0 && required > 0 ? perUnit * left : null;
    const waiting = readiness?.state === "waiting_stage" && readiness.source_position === source.number
      ? { handed: toNumber(readiness.handed), need: toNumber(readiness.need) } : null;
    // Ждёт: источник ещё делается (сдано X из Y). Готово — коробок хватает на остаток; меньше остатка — частично.
    // Остатка нет (всё своё сдано) — брать нечего, и пустые коробки не тревога.
    const state: PfStripSource["state"] = waiting ? "waiting"
      : need !== null && need <= 0.05 ? "ready"
      : ready > 0 ? (need !== null && ready < need - 0.05 ? "partial" : "ready") : "none";
    const who = whoOf(operation?.neighbours?.sources, source.key, source.number);
    return [{ key: source.key, number: source.number, name: source.name, kit: source.kit, need, ready, boxes: boxes.length, waiting, state, ...(who ? { who } : {}) }];
  }).sort((a, b) => a.number - b.number);
  const targets = [...new Set(graph.links.filter((link) => link.from === key).map((link) => link.to))]
    .flatMap((to) => {
      const item = byKey.get(to);
      if (!item) return [];
      const who = whoOf(operation?.neighbours?.consumers, item.key, item.number);
      return [{ key: item.key, number: item.number, name: item.name, ...(who ? { who } : {}) }];
    })
    .sort((a, b) => a.number - b.number);
  const finished = operation?.state === "выполнена" || readiness?.state === "done";
  return {
    finished, first: sources.length === 0, sources, targets, final: node.final,
    handOver: required > 0 ? required : null,
    handed: progress && progress.total ? progress.done ?? 0 : null,
  };
}

/** «Смирнова Е.», двое — через запятую, больше — «Смирнова Е. +2»; никого — «не назначен». */
export const pfPeople = (people: readonly string[]): string =>
  people.length === 0 ? "не назначен" : people.length <= 2 ? people.join(", ") : `${people[0]} +${people.length - 1}`;

const WHO_STATE: Record<ProductionNeighbour["state"], string> = { done: "сделано", in_work: "в работе", waiting: "не начато", unassigned: "" };

/** «Смирнова Е., в работе 18 / 40» (макет 06); у неназначенного — только «не назначен». */
export function pfWhoText(who: PfStripWho, progress = true): string {
  const people = pfPeople(who.people);
  if (!progress || who.state === "unassigned") return people;
  // Неразрывные пробелы: «18 / 40» не переносится по частям на узкой строке телефона.
  const count = who.required > 0 ? `\u00a0${pfQty(who.done)}\u00a0/\u00a0${pfQty(who.required)}` : "";
  return `${people}, ${WHO_STATE[who.state]}${count}`;
}

const sourceText = (source: PfStripSource): string => {
  const need = source.need !== null ? ` из ${pfQty(source.need)}` : "";
  // Ход соседа уже назван («в работе 18 / 40») — здесь только то, что лежит в коробках, против остатка.
  if (source.who) {
    if (source.ready <= 0) return source.state === "ready" ? "" : "в коробках пока нет";
    return source.state === "partial" ? `в коробках ${pfQty(source.ready)}${need} шт` : `в коробках ${pfQty(source.ready)} шт`;
  }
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
          {source.who && <span className={`pfws-who${source.who.state === "unassigned" ? " tone-warn" : ""}`} title={pfWhoText(source.who)}>— {pfWhoText(source.who)}</span>}
          {sourceText(source) && <span className={`pfws-st tone-${tone(source.state)}`}>{sourceText(source)}</span>}
          {!source.who && source.need !== null && source.need > 0.05 && source.state !== "partial" && source.state !== "waiting" && <small className="pfws-need">нужно {pfQty(source.need)} шт</small>}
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
          ? targets.map((target) => <div key={target.key} className="pfws-item">
            <span className="pfws-src">→ <b className="pfws-no">ПФ {target.number}</b> «{target.name}»</span>
            {target.who && <span className={`pfws-who${target.who.state === "unassigned" ? " tone-warn" : ""}`} title={pfWhoText(target.who, false)}>— {pfWhoText(target.who, false)}</span>}
          </div>)
          : <div>→ в ОТК и на склад готовой продукции</div>}
      </div>
    </div>}
  </div>;
}
