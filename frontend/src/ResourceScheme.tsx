/** Схема ПФ выбранной КБ под Гантом: блоки со стрелками входов, кто/когда назначен, пунктир автоплана. */
import type { DragEvent, KeyboardEvent } from "react";
import { kbLabel } from "./format";
import { momentText } from "./pfGraph";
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

const W = 196;
const H = 96;
const GX = 52;
const GY = 12;

const surname = (name: string) => name.trim().split(/\s+/)[0] || name;
const hours = (seconds: number) => `${(seconds / 3600).toLocaleString("ru-RU", { maximumFractionDigits: 1 })} ч`;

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
  const { kb, nodes, ghosts, selected, onSelect, onDragStart, candidates, onPickCandidate, onShowOnGantt, onAutoplan, autoplanBusy, canEdit } = props;
  const title = kb ? `Схема ПФ · ${kbLabel(kb.task.project, kb.task.item)} · ${kb.task.run ?? kb.task.quantity} шт` : "Схема ПФ";
  if (!kb) return <section className="rs panel" aria-label="Схема ПФ"><div className="rs-head"><h2>{title}</h2></div><p className="rs-empty">Выберите КБ справа</p></section>;
  if (!nodes.length) return <section className="rs panel" aria-label="Схема ПФ"><div className="rs-head"><h2>{title}</h2></div><p className="rs-empty">Нет ЭТК — схему не построить</p></section>;

  const columns = new Map<number, PfNode[]>();
  for (const node of nodes) columns.set(node.level, [...(columns.get(node.level) ?? []), node]);
  const levels = [...columns.keys()].sort((left, right) => left - right);
  const rows = Math.max(...[...columns.values()].map((list) => list.length));
  const pos = new Map<PfKey, { x: number; y: number }>();
  levels.forEach((level, column) => (columns.get(level) ?? []).forEach((node, row, list) => {
    const offset = ((rows - list.length) * (H + GY)) / 2;
    pos.set(node.key, { x: column * (W + GX), y: offset + row * (H + GY) });
  }));
  const width = levels.length * (W + GX) - GX;
  const height = rows * (H + GY) - GY;
  const ghostOf = new Map(ghosts.map((item) => [item.key, item]));
  const free = nodes.filter((node) => node.state === "free" && !node.slots.length);
  const chosen = selected ? nodes.find((node) => node.key === selected) : undefined;

  const arrows = nodes.flatMap((node) => node.inputs.map((input) => {
    const from = pos.get(input);
    const to = pos.get(node.key);
    if (!from || !to) return null;
    const x1 = from.x + W;
    const y1 = from.y + H / 2;
    const x2 = to.x;
    const y2 = to.y + H / 2;
    const mx = (x1 + x2) / 2;
    return <path key={`${input}>${node.key}`} className="rs-arrow" d={`M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2 - 6},${y2}`} markerEnd="url(#rs-head)" />;
  }));

  function keys(event: KeyboardEvent) {
    if (event.key === "Escape" && selected) { event.stopPropagation(); onSelect(null); }
  }

  return <section className="rs panel" aria-label="Схема ПФ" onKeyDown={keys}>
    <div className="rs-head">
      <h2>{title}</h2>
      <span className="rs-count">{nodes.length} ПФ · не назначено {free.length}</span>
      <span className="rs-sp" />
      {canEdit && <button type="button" className="secondary small" disabled={autoplanBusy || !free.length} onClick={onAutoplan}>{autoplanBusy ? "Считаю…" : "Автораспределить КБ"}</button>}
    </div>
    <div className="rs-sug" aria-live="polite">
      {chosen && canEdit
        ? <>
          <span>ПФ {chosen.position} · {hours(chosen.seconds)}. Кому быстрее всего:</span>
          {candidates.map((item) => item.blocked
            ? <button key={item.operatorId} type="button" className="rs-cand off" disabled title={item.blocked}>{surname(item.operatorName)} · {item.blocked}</button>
            : <button key={item.operatorId} type="button" className="rs-cand" onClick={() => onPickCandidate(chosen.key, item)}>
              <b>{surname(item.operatorName)}</b> старт {momentText(item.start)} · готово {momentText(item.finish)}
            </button>)}
          <button type="button" className="secondary small" onClick={() => onSelect(null)}>Сбросить</button>
        </>
        : <span className={free.length ? "" : "rs-ok"}>{free.length ? (canEdit ? "Нажмите свободный ПФ — подскажем, кому быстрее всего, или перетащите блок на человека в Ганте." : "") : "Все ПФ этой КБ назначены"}</span>}
    </div>
    <div className="rs-scroll">
      <div className="rs-canvas" style={{ width, height }}>
        <svg width={width} height={height} aria-hidden="true">
          <defs><marker id="rs-head" markerWidth="8" markerHeight="8" refX="6" refY="4" orient="auto"><path className="rs-tip" d="M0,0 L8,4 L0,8 z" /></marker></defs>
          {arrows}
        </svg>
        {nodes.map((node) => {
          const at = pos.get(node.key)!;
          const ghost = ghostOf.get(node.key);
          const status = statusOf(node, ghost);
          const isFree = node.state === "free" && !node.slots.length;
          const picked = node.key === selected;
          return <div key={node.key} className={`rs-block ${status.kind}${picked ? " sel" : ""}`} style={{ left: at.x, top: at.y, width: W, height: H }}
            role="button" tabIndex={0} aria-pressed={isFree ? picked : undefined} data-key={node.key}
            aria-label={`ПФ ${node.position} ${node.title}: ${status.text}`}
            draggable={isFree && canEdit}
            onDragStart={isFree && canEdit ? (event) => { event.dataTransfer?.setData(DRAG_PF, node.key); onDragStart(node.key, event); } : undefined}
            onClick={() => { if (isFree) onSelect(node.key); }}
            onKeyDown={(event) => { if (event.key === "Enter" && event.target === event.currentTarget && isFree) { event.preventDefault(); onSelect(node.key); } }}>
            <div className="rs-top"><span className="rs-no">ПФ {node.position}</span>{node.final && <span className="rs-final">итог</span>}<span className="rs-h">{hours(node.seconds)}</span></div>
            <div className="rs-name" title={node.title}>{node.title}</div>
            <div className="rs-ops" title={node.ops}>{node.ops || "\u00a0"}</div>
            <div className="rs-status" title={status.text}><span>{status.text}</span>
              {node.slots.length > 0 && <button type="button" className="rs-show" onClick={(event) => { event.stopPropagation(); onShowOnGantt(node.key); }}>На Ганте</button>}
            </div>
          </div>;
        })}
      </div>
    </div>
  </section>;
}
