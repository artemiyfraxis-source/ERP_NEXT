/** Схема ПФ выбранной КБ под Гантом: общая схема `PfScheme` (те же номера, раскладка и стрелки, что в ЭТК и задании);
 *  планированию принадлежит содержимое блока — кто/когда назначен, пунктир автоплана, «На Ганте», перетаскивание на человека. */
import { useMemo, type DragEvent } from "react";
import { kbLabel } from "./format";
import { momentText, pfKey, pfKits, pfPrecedence, pfSchemeInput, pfSources, type PfCalendar, type PfOrderNote, type PfPlanOperation } from "./pfGraph";
import { PfScheme, type PfBlockContext } from "./PfScheme";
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
  /** Смена и праздники доски — для передаточных партий («раньше входа» по правилу планировщика). Без них метка ставится только
   *  по партии «целиком» (после конца входа) и по входу без плана; с партией меньше входа решить нельзя — метки нет. */
  calendar?: PfCalendar;
  /** Закрыть схему: Гант снова на всю доску. */
  onClose?: () => void;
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
  // Новое задание — тираж, который набрал мастер (он в quantity); запущенное — тираж КБ, как раньше.
  const shown = kb ? (kb.isFuture ? kb.task.quantity : kb.task.run ?? kb.task.quantity) : 0;
  const title = kb ? `Схема ПФ · ${kbLabel(kb.task.project, kb.task.item)} · ${shown} шт` : "Схема ПФ";
  if (!kb) return <section className="rs panel" aria-label="Схема ПФ"><div className="rs-head"><h2>{title}</h2></div><p className="rs-empty">Выберите КБ справа</p></section>;
  if (!nodes.length) return <section className="rs panel" aria-label="Схема ПФ"><div className="rs-head"><h2>{title}</h2><span className="rs-sp" />{props.onClose && <button type="button" className="rs-close" aria-label="Закрыть схему" title="Закрыть схему" onClick={props.onClose}>×</button>}</div><p className="rs-empty">Нет ЭТК — схему не построить</p></section>;

  const ghostOf = new Map(ghosts.map((item) => [item.key, item]));
  const free = nodes.filter((node) => node.state === "free" && !node.slots.length);
  const chosen = selected ? nodes.find((node) => node.key === selected) : undefined;

  return <section className="rs panel" aria-label="Схема ПФ">
    <PfSchemeBody {...props} title={title} ghostOf={ghostOf} free={free} chosen={chosen} />
  </section>;
}

type BodyProps = ResourceSchemeProps & { title: string; ghostOf: Map<PfKey, GhostSlot>; free: PfNode[]; chosen: PfNode | undefined };

function PfSchemeBody(props: BodyProps) {
  const { kb, nodes, ghostOf, selected, onSelect, onDragStart, candidates, onPickCandidate, onShowOnGantt, canEdit, free, chosen, title, autoplanBusy, onAutoplan } = props;
  // Узлы посчитаны на штуки задания (у нового — на набранный тираж): норму на штуку делим на них же.
  const quantity = Number(kb?.task.quantity) || 0;
  const shareKits = useMemo(() => (kb ? pfKits(kb.task) : new Set<PfKey>()), [kb]);
  const kits = useMemo(() => new Set([...shareKits, ...pfSources(nodes)]), [shareKits, nodes]);
  const setups = useMemo(() => new Map((kb?.task.operations ?? []).map((operation) => [pfKey(kb!.task, operation.position, operation.id), Number(operation.setup_seconds) || 0] as const)), [kb]);
  const input = useMemo(() => pfSchemeInput(nodes, quantity, kits, setups), [nodes, quantity, kits, setups]);
  const shift = props.calendar?.shift, holidays = props.calendar?.holidays;
  const early = useMemo(() => (kb ? pfPrecedence(nodes, kb.task, shift && holidays ? { shift, holidays } : undefined) : new Map<PfKey, PfOrderNote[]>()), [nodes, kb, shift, holidays]);
  const earlyText = (key: PfKey) => (early.get(key) ?? []).map((note) => note.text).join("; ");
  const earlyMark = (key: PfKey) => {
    const notes = early.get(key) ?? [];
    if (!notes.length) return null;
    return <div className="rs-early-mark" role="note" title={earlyText(key)}>⚠ раньше входа ПФ {notes[0].input}{notes.length > 1 ? ` +${notes.length - 1}` : ""}</div>;
  };
  // Строка схемы: кто раньше входа — первые две заметки, остальные «ещё N» (все — во всплывающей подсказке), чтобы кнопки не уехали.
  const orderNotes = [...early.values()].flat();
  const orderLine = orderNotes.slice(0, 2).map((note) => note.text).join("; ") + (orderNotes.length > 2 ? `; ещё ${orderNotes.length - 2}` : "");

  const byKey = useMemo(() => new Map(nodes.map((node) => [node.key, node])), [nodes]);
  const freeKeys = useMemo(() => new Set(free.map((node) => node.key)), [free]);
  const statusKind = (node: PfNode) => statusOf(node, ghostOf.get(node.key)).kind;

  const dragProps = (key: PfKey) => {
    if (!canEdit || !freeKeys.has(key)) return { draggable: false };
    return {
      draggable: true,
      onDragStart: (event: DragEvent<HTMLElement>) => { event.dataTransfer?.setData(DRAG_PF, key); onDragStart(key, event); },
    };
  };

  // «Кому быстрее всего» — список под строкой инструментов поверх схемы (в правом верхнем углу, где блоков нет), а не в самой строке:
  // иначе выбор блока (он случается на dragstart) менял бы высоту строки и размер окна схемы, схема перестраивалась, и браузер
  // отменял начатое перетаскивание.
  const suggestion = chosen && canEdit
    ? <>
      <span className="rs-pick">ПФ {input.route.blocks.findIndex((block) => block.key === chosen.key) + 1} · {hours(chosen.seconds)}</span>
      <div className="rs-cands" role="group" aria-label="Кому быстрее всего">
        <div className="rs-cands-h">Кому быстрее всего <button type="button" className="secondary small" onClick={() => onSelect(null)}>Сбросить</button></div>
        {candidates.map((item) => item.blocked
          ? <button key={item.operatorId} type="button" className="rs-cand off" disabled title={item.blocked}>{surname(item.operatorName)} · {item.blocked}</button>
          : <button key={item.operatorId} type="button" className="rs-cand" onClick={() => onPickCandidate(chosen.key, item)}>
            <b>{surname(item.operatorName)}</b> старт {momentText(item.start)} · готово {momentText(item.finish)}
          </button>)}
      </div>
    </>
    : <span className={free.length ? "rs-hint" : "rs-ok"}>{free.length ? (canEdit ? "Нажмите свободный ПФ — подскажем, кому быстрее всего, или перетащите блок на человека в Ганте." : "") : "Все ПФ этой КБ назначены"}</span>;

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
      {earlyMark(key)}
      <div className="rs-status" title={status.text}><span>{status.text}</span>{node.slots.length === 0 && norm}</div>
      {node.slots.length > 0 && <div className="rs-status rs-second">{norm}<button type="button" className="rs-show" onClick={(event) => { event.stopPropagation(); onShowOnGantt(key); }}>На Ганте</button></div>}
    </div>;
  };

  // Свёрнутый блок: одна строка — состояние (кто, «в работе», «сделано») и норма на задание; кому назначен — кнопка «На Ганте».
  const compactFooter = ({ key }: PfBlockContext<PfPlanOperation>) => {
    const node = byKey.get(key);
    if (!node) return null;
    const status = statusOf(node, ghostOf.get(key));
    const names = [...new Set(node.slots.map((slot) => slot.operatorName))];
    const who = names.length > 1 ? `${names.length} чел.` : names.length ? surname(names[0]) : "";
    const text = who ? (node.state === "done" ? `сделано · ${who}` : node.state === "progress" ? `в работе · ${who}` : who) : status.text;
    return <div className={`rs-cfoot rs-${status.kind}${early.has(key) ? " rs-early" : ""}`} title={earlyText(key) || undefined}>
      {node.slots.length > 0
        ? <button type="button" className="rs-cshow" title={`${status.text} — показать на Ганте`} onClick={(event) => { event.stopPropagation(); onShowOnGantt(key); }}>{text}</button>
        : <span className="rs-cstatus" title={status.text}>{text}</span>}
      <b className="rs-h" title="Норма на задание">{node.seconds ? hours(node.seconds) : "—"}</b>
    </div>;
  };

  return <div className="rs-body">
    <PfScheme<PfPlanOperation>
      route={input.route} list={input.list} batch={quantity} title={(operation) => operation.title} summary={false}
      lead={<>
        <span className="rs-id"><h2>{title}</h2><span className="rs-count"><span className="rs-n">{nodes.length} ПФ · </span>не назначено {free.length}</span>{early.size > 0 && <span className="rs-order" role="note" title={orderNotes.map((note) => note.text).join("; ")}>⚠ {orderLine}</span>}</span>
        <div className="rs-sug" aria-live="polite">{suggestion}</div>
      </>}
      actions={<>
        {canEdit && <button type="button" className="secondary small" disabled={autoplanBusy || !free.length} onClick={onAutoplan}>{autoplanBusy ? "Считаю…" : "Автораспределить КБ"}</button>}
        {props.onClose && <button type="button" className="rs-close" aria-label="Закрыть схему" title="Закрыть схему" onClick={props.onClose}>×</button>}
      </>}
      zoomKey={`plan:${kb?.task.techcard_id ?? kb?.task.id ?? ""}`}
      selected={selected} onSelect={(key) => { if (key === null || freeKeys.has(key)) onSelect(key); }}
      renderOps={ops} blockFooter={footer} compactFooter={compactFooter} card={false} kitLegend={shareKits.size > 0 ? undefined : false} blockProps={({ key }) => dragProps(key)}
      blockClassName={({ key }) => { const node = byKey.get(key); return node ? `rs-${statusKind(node)}${freeKeys.has(key) ? " rs-pick" : ""}${early.has(key) ? " rs-early" : ""}` : undefined; }} />
  </div>;
}
