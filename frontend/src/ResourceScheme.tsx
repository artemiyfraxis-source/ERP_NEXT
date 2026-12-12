/** Схема ПФ выбранной КБ под Гантом: общая схема `PfScheme` (те же номера, раскладка и стрелки, что в ЭТК и задании);
 *  планированию принадлежит содержимое блока — кто/когда назначен, пунктир автоплана, «На Ганте», перетаскивание на человека. */
import { useLayoutEffect, useMemo, useRef, type DragEvent } from "react";
import { kbLabel } from "./format";
import { momentText, pfSchemeInput, type PfPlanOperation } from "./pfGraph";
import { PfScheme, type PfBlockContext, type PfSchemeGeometry } from "./PfScheme";
import type { GhostSlot, KbRef, PfCandidate, PfKey, PfNode } from "./resourceBoardTypes";
import { DRAG_PF } from "./resourceBoardTypes";
import "./resourceScheme.css";

export interface ResourceSchemeProps {
  kb: KbRef | null;
  nodes: PfNode[];
  ghosts: GhostSlot[];
  selected: PfKey | null;
  onSelect: (key: PfKey | null) => void;
  /** Начало перетаскивания свободного блока на строку человека (DRAG_PF). */
  onDragStart: (key: PfKey, event: DragEvent) => void;
  /** «Кому быстрее всего» для выбранного блока. */
  candidates: PfCandidate[];
  onPickCandidate: (key: PfKey, candidate: PfCandidate) => void;
  /** Подсветить полосу этого ПФ на Ганте. */
  onShowOnGantt: (key: PfKey) => void;
  onAutoplan: () => void;
  autoplanBusy: boolean;
  canEdit: boolean;
}

const OPS_SHOWN = 4;

const surname = (name: string) => name.trim().split(/\s+/)[0] || name;
const hours = (seconds: number) => seconds > 0 && seconds < 3600
  ? `${Math.max(1, Math.round(seconds / 60))} мин`
  : `${(seconds / 3600).toLocaleString("ru-RU", { maximumFractionDigits: 1 })} ч`;

/** «08.12 09:00–12:30»; окно на несколько дней — с датой конца. */
function windowText(start: number, finish: number) {
  const from = momentText(start);
  const to = momentText(finish);
  return `${from}–${to.slice(0, 5) === from.slice(0, 5) ? to.slice(6) : to}`;
}

function statusOf(node: PfNode, ghost: GhostSlot | undefined): { text: string; kind: string } {
  if (node.slots.length) {
    const first = node.slots[0];
    const more = node.slots.length > 1 ? ` +${node.slots.length - 1}` : "";
    const suffix = node.state === "done" ? " · сделано" : node.state === "progress" ? " · в работе" : "";
    return { text: `${surname(first.operatorName)}${more} · ${windowText(first.start, first.finish)}${suffix}`, kind: node.state };
  }
  if (node.state === "done") return { text: "сделано", kind: "done" };
  if (node.state === "progress") return { text: "в работе", kind: "progress" };
  if (node.state === "assigned") return { text: "назначен без окна", kind: "assigned" };
  if (ghost) return { text: `→ ${surname(ghost.operatorName)} ${momentText(ghost.start).slice(0, 5)}`, kind: "ghost" };
  return { text: "не назначен", kind: "free" };
}

export function ResourceScheme(props: ResourceSchemeProps) {
  const { kb, nodes, ghosts, selected, onAutoplan, autoplanBusy, canEdit } = props;
  const title = kb ? `Схема ПФ · ${kbLabel(kb.task.project, kb.task.item)} · ${kb.task.run ?? kb.task.quantity} шт` : "Схема ПФ";
  if (!kb) return <section className="rs panel" aria-label="Схема ПФ"><div className="rs-head"><h2>{title}</h2></div><p className="rs-empty">Выберите КБ справа</p></section>;
  if (!nodes.length) return <section className="rs panel" aria-label="Схема ПФ"><div className="rs-head"><h2>{title}</h2></div><p className="rs-empty">Нет ЭТК — схему не построить</p></section>;

  const ghostOf = new Map(ghosts.map((item) => [item.key, item]));
  const free = nodes.filter((node) => node.state === "free" && !node.slots.length);
  const chosen = selected ? nodes.find((node) => node.key === selected) : undefined;

  return <section className="rs panel" aria-label="Схема ПФ">
    <div className="rs-head">
      <h2>{title}</h2>
      <span className="rs-count">{nodes.length} ПФ · не назначено {free.length}</span>
      <span className="rs-sp" />
      {canEdit && <button type="button" className="secondary small" disabled={autoplanBusy || !free.length} onClick={onAutoplan}>{autoplanBusy ? "Считаю…" : "Автораспределить КБ"}</button>}
    </div>
    <PfSchemeBody {...props} ghostOf={ghostOf} free={free} chosen={chosen} />
  </section>;
}

type BodyProps = ResourceSchemeProps & { ghostOf: Map<PfKey, GhostSlot>; free: PfNode[]; chosen: PfNode | undefined };

function PfSchemeBody(props: BodyProps) {
  const { kb, nodes, ghostOf, selected, onSelect, onDragStart, candidates, onPickCandidate, onShowOnGantt, canEdit, free, chosen } = props;
  const wrap = useRef<HTMLDivElement>(null);
  const quantity = Number(kb?.task.run ?? kb?.task.quantity) || 0;
  const input = useMemo(() => pfSchemeInput(nodes, quantity), [nodes, quantity]);
  const byKey = useMemo(() => new Map(nodes.map((node) => [node.key, node])), [nodes]);
  const freeKeys = useMemo(() => new Set(free.map((node) => node.key)), [free]);
  const statusKind = (node: PfNode) => statusOf(node, ghostOf.get(node.key)).kind;

  // Блок рисует общая схема, поэтому «тянуть можно» ставится на её блок (`data-pf`) здесь: перед нажатием и после перерисовки.
  const markDraggable = () => wrap.current?.querySelectorAll<HTMLElement>("[data-pf]").forEach((element) => {
    element.setAttribute("draggable", canEdit && freeKeys.has(element.dataset.pf ?? "") ? "true" : "false");
  });
  useLayoutEffect(markDraggable);

  const dragStart = (event: DragEvent<HTMLDivElement>) => {
    const key = (event.target as HTMLElement).closest?.("[data-pf]")?.getAttribute("data-pf") ?? "";
    if (!canEdit || !freeKeys.has(key)) { event.preventDefault(); return; }
    event.dataTransfer?.setData(DRAG_PF, key);
    onDragStart(key, event);
  };

  const suggestion = chosen && canEdit
    ? <>
      <span>ПФ {input.route.blocks.findIndex((block) => block.key === chosen.key) + 1} · {hours(chosen.seconds)}. Кому быстрее всего:</span>
      {candidates.map((item) => item.blocked
        ? <button key={item.operatorId} type="button" className="rs-cand off" disabled title={item.blocked}>{surname(item.operatorName)} · {item.blocked}</button>
        : <button key={item.operatorId} type="button" className="rs-cand" onClick={() => onPickCandidate(chosen.key, item)}>
          <b>{surname(item.operatorName)}</b> старт {momentText(item.start)} · готово {momentText(item.finish)}
        </button>)}
      <button type="button" className="secondary small" onClick={() => onSelect(null)}>Сбросить</button>
    </>
    : <span className={free.length ? "" : "rs-ok"}>{free.length ? (canEdit ? "Нажмите свободный ПФ — подскажем, кому быстрее всего, или перетащите блок на человека в Ганте." : "") : "Все ПФ этой КБ назначены"}</span>;

  const ops = ({ key }: PfBlockContext<PfPlanOperation>) => {
    const lines = (byKey.get(key)?.ops ?? "").split(" · ").filter(Boolean);
    if (!lines.length) return null;
    const shown = lines.slice(0, OPS_SHOWN);
    return <ol className="pfs-bops rs-ops" aria-label="Операции ПФ">
      {shown.map((line, index) => <li key={index}><span className="pfs-op"><span className="pfs-oname" title={line}>{line}</span></span></li>)}
      {lines.length > shown.length && <li><span className="pfs-op"><span className="pfs-oname" title={lines.slice(OPS_SHOWN).join(" · ")}>ещё {lines.length - shown.length}</span></span></li>}
    </ol>;
  };

  const footer = ({ key }: PfBlockContext<PfPlanOperation>) => {
    const node = byKey.get(key);
    if (!node) return null;
    const status = statusOf(node, ghostOf.get(key));
    const norm = <b className="rs-h" title="Норма на задание">{node.seconds ? hours(node.seconds) : "—"}</b>;
    // Окно человека длинное — норма уходит во вторую строку к «На Ганте»; у блока без окна она в статусной строке.
    return <div className="rs-foot">
      <div className="rs-status" title={status.text}><span>{status.text}</span>{node.slots.length === 0 && norm}</div>
      {node.slots.length > 0 && <div className="rs-status rs-second">{norm}<button type="button" className="rs-show" onClick={(event) => { event.stopPropagation(); onShowOnGantt(key); }}>На Ганте</button></div>}
    </div>;
  };

  // Свёрнутые блоки без статусной строки: кто назначен — кружком с первой буквой фамилии у правого края блока
  // (над схемой, в координатах окна); полный текст — в подсказке кружка.
  const chips = (geometry: PfSchemeGeometry) => geometry.compact ? nodes.map((node) => {
    const rect = geometry.rect(node.key);
    const status = statusOf(node, ghostOf.get(node.key));
    if (!rect || status.kind === "free") return null;
    const person = node.slots[0]?.operatorName ?? ghostOf.get(node.key)?.operatorName ?? "";
    const mark = status.kind === "done" ? "✓" : person ? surname(person).charAt(0).toUpperCase() : "•";
    return <span key={node.key} className={`rs-chip rs-chip-${status.kind}`} title={status.text}
      style={{ left: rect.x + rect.width - 6, top: rect.y + rect.height / 2 }}>{mark}</span>;
  }) : null;

  return <div className="rs-body" ref={wrap} onDragStart={dragStart} onPointerDownCapture={markDraggable}>
    <PfScheme<PfPlanOperation>
      route={input.route} list={input.list} batch={quantity} title={(operation) => operation.title} summary={false}
      lead={<div className="rs-sug" aria-live="polite">{suggestion}</div>}
      zoomKey={`plan:${kb?.task.techcard_id ?? kb?.task.id ?? ""}`}
      selected={selected} onSelect={(key) => { if (key === null || freeKeys.has(key)) onSelect(key); }}
      renderOps={ops} blockFooter={footer} overlay={chips}
      blockClassName={({ key }) => { const node = byKey.get(key); return node ? `rs-${statusKind(node)}${freeKeys.has(key) ? " rs-pick" : ""}` : undefined; }} />
  </div>;
}
