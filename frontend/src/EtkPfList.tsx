import { useState, type DragEvent } from "react";
import { techcardsApi, failureText, type ProjectTechcard } from "./api";
import { etkPfGroups, etkPfOutput, etkRouteOf, formatTimeTotal, opNumber, type EtkPfGroup, type EtkPfOperation, type EtkPfRow } from "./etkRoute";
import { formatQty } from "./format";
import { proposePf } from "./pfPropose";
import { mergeBlocks, placeOp, routePayload, type Route } from "./routeLogic";
import { ROUTE_PREFIX, routeRuleProblem, ruleContext } from "./routeRules";
import "./EtkPfList.css";

/* Правка ПФ ЭТК (владелец + Василий 13.10; с 17.10 — по кнопке «Править ПФ» в шапке схемы ПФ, список ПФ слева убран):
   ЭТК режется на полуфабрикаты, ПФ — блок схемы `document.route`. Технолог переносит операции между ПФ и внутри ПФ
   (перетаскиванием или кнопками), выделяет новый ПФ, объединяет ПФ и сохраняет — выданная ЭТК получает новую ревизию.
   Порядок операций внутри ПФ — порядок работы; номера операций ЭТК не меняются. «Предложить разбивку на ПФ» кладёт в
   редактор разбивку по правилу генератора (сервер, pfPropose.ts) — без сохранения. С TC-E T4 (12.12) основная правка —
   на самой схеме (PfSchemeEdit.tsx); этот список — запасной путь для планшета («Списком»), правка переходит между ними
   без потерь (`PfEditState`). */

export type EtkPfListOperation = EtkPfOperation & { position?: number; type?: string; code?: string };

/** Сколько комплектующих показать в ПФ до «ещё N». */
const SHOWN_PARTS = 4;

/** Правка ПФ, общая для схемы и списка: черновик, схема, от которой пошла правка (её названия ПФ живут, пока состав тот
 *  же), и ключи ПФ, переименованных руками (их название уходит на сервер и при новом составе). */
export interface PfEditState { draft: Route; base: Route | null; renamed: string[] }

export function pfEditable(document: ProjectTechcard["document"]): Route | null {
  const route = etkRouteOf(document);
  if (!route) return null;
  return {
    blocks: route.blocks.map(({ key, name, ops, final, components, kit }) => ({
      key, name, ops, final, components, ...(kit ? { kit } : {}),
    })),
    edges: route.edges.map((edge) => ({ ...edge })),
  };
}

function rowQty(row: EtkPfRow): string {
  return row.norm ? formatQty(row.norm, row.unit) || row.norm : "";
}

function rowName(row: EtkPfRow): string {
  return row.art || row.name || "—";
}

function samePositions(a: number[], b: number[]): boolean {
  return a.length === b.length && [...a].sort((x, y) => x - y).join(",") === [...b].sort((x, y) => x - y).join(",");
}

/** Схема, как она уйдёт на сервер: блок, чей состав поменялся, теряет старое название — сервер назовёт его по результату
 *  последней операции (название по продукту иначе осталось бы от прежнего состава); переименованный руками — своё. */
export function pfSaveRoute(route: Route, original: Route | null, renamed: readonly string[] = []): Route {
  const before = new Map((original?.blocks ?? []).map((block) => [block.key, block.ops]));
  const own = new Set(renamed);
  return {
    ...route,
    blocks: route.blocks.map((block) => (own.has(block.key) || (before.has(block.key) && samePositions(before.get(block.key)!, block.ops)) ? block : { ...block, name: "" })),
  };
}

/** Тело сохранения (`PUT …/route`). */
export function pfPayload(route: Route, original: Route | null, renamed: readonly string[] = []): Record<string, unknown> {
  return routePayload(pfSaveRoute(route, original, renamed), true);
}

/** В правке есть что сохранять: схема на сервер ушла бы не та, что сохранена. */
export function pfDirty(state: PfEditState, document: ProjectTechcard["document"]): boolean {
  const saved = pfEditable(document);
  return JSON.stringify(pfPayload(state.draft, state.base ?? saved, state.renamed)) !== JSON.stringify(saved ? routePayload(saved, true) : null);
}

/** Выйти из правки с изменениями — только спросив. */
export function confirmDrop(): boolean {
  return typeof window === "undefined" || typeof window.confirm !== "function"
    || window.confirm("Выйти из правки схемы? Несохранённые изменения пропадут.");
}

export function EtkPfList<T extends EtkPfListOperation>({ card, list, selected, onPick, onSaved, onClose, title, sub, initial, onScheme, onDraft, baseVersion, blocked = null }: {
  card: ProjectTechcard;
  list: T[];
  /** Индекс открытой операции в `list`. */
  selected: number;
  onPick: (index: number) => void;
  onSaved: (updated: ProjectTechcard) => void;
  /** «Отмена» и после сохранения — назад к схеме ПФ. */
  onClose: () => void;
  /** Русское название операции и вторая строка (код карты, разъём, «правлена»). */
  title: (operation: T) => string;
  sub: (operation: T) => string;
  /** Правка, начатая на схеме. */
  initial?: PfEditState;
  /** «На схеме» — правка уходит обратно на схему. */
  onScheme?: (state: PfEditState) => void;
  /** Каждая правка — наверх (хост помнит несохранённое). */
  onDraft?: (state: PfEditState) => void;
  /** Версия карточки, с которой начата правка (сохраняется против неё: сервер не даст записать поверх новой). */
  baseVersion?: number;
  /** Сохранять нельзя (правка устарела) — почему. */
  blocked?: string | null;
}) {
  // Правка одним состоянием: черновик, схема, от которой она пошла (сохранённая или предложенная «Предложить разбивку
  // на ПФ» — названия ПФ берутся из неё, пока состав ПФ тот же), переименованные руками ПФ. Наверх уходит новое
  // состояние целиком, а не старые значения из замыкания.
  const [edited, setEdited] = useState<PfEditState | null>(() => {
    const start = initial?.draft ?? pfEditable(card.document);
    return start ? { draft: start, base: initial?.base ?? null, renamed: initial?.renamed ?? [] } : null;
  });
  const draft = edited?.draft ?? null;
  const base = edited?.base ?? null;
  const renamed = edited?.renamed ?? [];
  const commit = (next: PfEditState) => { setEdited(next); onDraft?.(next); };
  const setDraft = (next: Route) => commit({ draft: next, base, renamed });
  const setBase = (next: Route) => commit({ draft: next, base: next, renamed: [] });
  const [dragging, setDragging] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const saved = pfEditable(card.document);
  const route = draft ?? saved;
  if (!route) return null;
  const kit = (card.document?.kit && typeof card.document.kit === "object" ? card.document.kit : {}) as Record<string, unknown>;
  const batch = Number(String(kit.part_quantity ?? "").replace(",", ".")) || 1;
  const groups = etkPfGroups(route, list, batch);
  // Те же правила, что у сервера при «Сохранить ПФ» (routeRules.ts), — над тем, что уйдёт на сервер.
  const problem = routeRuleProblem(pfSaveRoute(route, base ?? saved, renamed), ruleContext(card.document));
  const state = (): PfEditState => ({ draft: route, base, renamed });
  const numberOf = (position: number) => opNumber(list[position - 1]?.position || position);

  function edit(next: Route) { setDraft(next); setError(""); setInfo(""); }

  function stop() { setError(""); setInfo(""); onClose(); }

  function cancel() {
    if (pfDirty(state(), card.document) && !confirmDrop()) return;
    stop();
  }

  async function propose() {
    if (busy) return;
    setBusy(true); setError(""); setInfo("");
    try {
      const proposal = await proposePf(card.id);
      if (proposal.same || !proposal.route.blocks.length) {
        setInfo("Разбивка уже по ПФ");
      } else {
        setBase(proposal.route);
        setInfo("Предложена разбивка по этапам генератора — проверьте и сохраните");
      }
    } catch (reason) {
      setError(failureText(reason, "Разбивка на ПФ не предложена"));
    } finally { setBusy(false); }
  }

  function drop(event: DragEvent, to: string | null, at: number) {
    event.preventDefault();
    event.stopPropagation();
    const position = dragging ?? Number(event.dataTransfer.getData("text/plain"));
    setDragging(null);
    if (!(position > 0) || !draft) return;
    // Бросили на операцию своего же ПФ ниже себя — встаёт перед ней (место считается без перенесённой).
    const own = draft.blocks.find((block) => block.ops.includes(position));
    const place = own && own.key === to && own.ops.indexOf(position) < at ? at - 1 : at;
    edit(placeOp(draft, position, to, place));
  }

  async function save() {
    if (!draft || busy || problem || blocked) return;
    setBusy(true); setError("");
    try {
      const updated = await techcardsApi.saveRoute(card.id, baseVersion ?? card.version, pfPayload(draft, base ?? saved, renamed));
      onSaved(updated);
      stop();
    } catch (reason) {
      setError(failureText(reason, "ПФ не сохранены"));
    } finally { setBusy(false); }
  }

  const allowDrop = (event: DragEvent) => { event.preventDefault(); };

  return <nav className="etk-pf editing" aria-label="Правка ПФ">
    <div className="etk-pf-bar">
      <strong>Правка ПФ · {groups.length} ПФ</strong>
      <small>количества и время — на партию ЭТК {batch} шт</small>
      <small>перетащите операцию в другой ПФ или на её место</small>
      <button type="button" className="secondary small" disabled={busy} onClick={() => void propose()}>Предложить разбивку на ПФ</button>
      {onScheme && <button type="button" className="secondary small" disabled={busy} onClick={() => onScheme(state())}>На схеме</button>}
      {info && <span role="status">{info}</span>}
    </div>
    <div className="etk-pf-groups">
      {groups.map((group) => <PfGroup key={group.key} group={group} list={list} selected={selected} onPick={onPick}
        groups={groups} title={title} sub={sub} numberOf={numberOf}
        mergeTarget={mergeTarget(route, group.key)}
        onMerge={(target) => edit(mergeBlocks(route, group.key, target, true))}
        onPlace={(position, to, at) => edit(placeOp(route, position, to, at))}
        onDragStart={(position) => setDragging(position)} onDragEnd={() => setDragging(null)}
        onDrop={drop} allowDrop={allowDrop} dragging={dragging} />)}
      <div className={`etk-pf-new${dragging ? " armed" : ""}`} onDragOver={allowDrop} onDrop={(event) => drop(event, null, 0)}>
        Перетащите сюда операцию — новый ПФ
      </div>
    </div>
    {problem && <div className="warning-inline" role="status">{ROUTE_PREFIX}: {problem}</div>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    <div className="etk-pf-actions">
      <button type="button" className="primary small" disabled={busy || Boolean(problem) || Boolean(blocked)} title={blocked ?? undefined} onClick={() => void save()}>
        {card.status === "Выдана" ? `Сохранить ПФ · ревизия ${card.revision + 1}` : "Сохранить ПФ"}
      </button>
      <button type="button" className="secondary small" disabled={busy} onClick={cancel}>Отмена</button>
    </div>
  </nav>;
}

/** С кем объединить ПФ: с тем единственным ПФ, который берёт его полуфабрикат. */
function mergeTarget(route: Route, key: string): string | null {
  const out = route.edges.filter((edge) => edge.from === key);
  return out.length === 1 ? out[0].to : null;
}

function PfGroup<T extends EtkPfListOperation>({ group, list, selected, onPick, groups, title, sub, numberOf, mergeTarget: target, onMerge, onPlace,
  onDragStart, onDragEnd, onDrop, allowDrop, dragging }: {
  group: EtkPfGroup; list: T[]; selected: number; onPick: (index: number) => void; groups: EtkPfGroup[];
  title: (operation: T) => string; sub: (operation: T) => string; numberOf: (position: number) => string;
  mergeTarget: string | null; onMerge: (target: string) => void;
  onPlace: (position: number, to: string | null, at: number) => void;
  onDragStart: (position: number) => void; onDragEnd: () => void;
  onDrop: (event: DragEvent, to: string | null, at: number) => void; allowDrop: (event: DragEvent) => void; dragging: number | null;
}) {
  const first = list[group.ops[0] - 1];
  const label = `ПФ ${group.label}`;
  const parts = group.components.slice(0, SHOWN_PARTS);
  const more = group.components.length - parts.length;
  const output = group.output.length ? etkPfOutput(group) : null;
  // Заголовок — название ПФ схемы; без него — первая операция. Результат — название выхода, но не накопленная строка.
  const heading = group.name || (first ? title(first) : "");
  const into = target ? groups.find((item) => item.key === target) : undefined;
  return <section className={`etk-pf-group${group.ops.includes(selected + 1) ? " on" : ""}`} aria-label={`${label} · ${heading}`}
    onDragOver={allowDrop} onDrop={(event) => onDrop(event, group.key, group.ops.length)}>
    <header className="etk-pf-head">
      <span className="etk-pf-name" title={heading}><b>{label}</b>{heading ? ` · ${heading}` : ""}</span>
      {group.final && <em className="etk-pf-final">изделие</em>}
      <span className="etk-pf-norm" title="Норма ПФ на партию">{formatTimeTotal(group.minutes, group.unknownOperations)}</span>
    </header>
    {group.inputs.length > 0 && <div className="etk-pf-feed" aria-label={`Вход ${label}`}
      title={group.inputs.map((input) => `ПФ ${input.label}${input.name ? ` ${input.name}` : ""}${input.times ? ` ${input.times}` : ""}`).join("\n")}>
      <span>Вход:</span> {group.inputs.map((input) => `${input.label}${input.times ? ` ${input.times}` : ""}`).join(", ")}
    </div>}
    {parts.length > 0 && <ul className="etk-pf-in" aria-label={`Комплектующие ${label}`}>
      {parts.map((row, index) => <li key={`${rowName(row)}:${index}`}><span title={row.name && row.art ? row.name : undefined}>{rowName(row)}</span><span className="num">{rowQty(row)}</span></li>)}
      {more > 0 && <li className="muted"><span>ещё {more}</span></li>}
    </ul>}
    <ol className="etk-pf-ops">{group.ops.map((position, at) => {
      const index = position - 1;
      const operation = list[index];
      if (!operation) return null;
      const name = title(operation);
      const second = sub(operation);
      return <li key={position} draggable className={dragging === position ? "drag" : undefined}
        onDragStart={(event) => { event.dataTransfer.setData("text/plain", String(position)); event.dataTransfer.effectAllowed = "move"; onDragStart(position); }}
        onDragEnd={onDragEnd} onDragOver={allowDrop} onDrop={(event) => onDrop(event, group.key, at)}>
        <button type="button" className={index === selected ? "on" : ""} aria-current={index === selected ? "step" : undefined} onClick={() => onPick(index)}>
          <span className="etk-no">{numberOf(position)}</span>
          <span>{name}{second && <small>{second}</small>}</span>
        </button>
        <span className="etk-pf-move">
          <button type="button" className="secondary small" aria-label={`Выше в ПФ: ${numberOf(position)} ${name}`} title="Выше в ПФ" disabled={at === 0}
            onClick={() => onPlace(position, group.key, at - 1)}>↑</button>
          <button type="button" className="secondary small" aria-label={`Ниже в ПФ: ${numberOf(position)} ${name}`} title="Ниже в ПФ" disabled={at === group.ops.length - 1}
            onClick={() => onPlace(position, group.key, at + 1)}>↓</button>
          <select aria-label={`Перенести операцию ${numberOf(position)} в ПФ`} value="" onChange={(event) => {
            const value = event.target.value;
            if (!value) return;
            const to = value === "new" ? null : value;
            onPlace(position, to, to ? (groups.find((item) => item.key === to)?.ops.length ?? 0) : 0);
          }}>
            <option value="">в ПФ…</option>
            {groups.filter((item) => item.key !== group.key).map((item) => <option key={item.key} value={item.key}>ПФ {item.label}</option>)}
            {group.ops.length > 1 && <option value="new">Новый ПФ</option>}
          </select>
        </span>
      </li>;
    })}</ol>
    {output && <div className="etk-pf-out" aria-label={`Выход ${label}`}>
      <span title={output.title || undefined}>→ {output.name || "—"}</span><span className="num">{output.qty}</span>
    </div>}
    {into && <button type="button" className="secondary small etk-pf-merge" onClick={() => onMerge(into.key)}>Объединить с ПФ {into.label}</button>}
  </section>;
}
