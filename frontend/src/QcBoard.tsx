import { useEffect, useMemo, useRef, useState } from "react";
import { productionApi, type VswrTaskListItem } from "./api";
import { formatMoment, formatNumber } from "./format";
import { qualityApi, type QcBoard, type QcBoardGroup, type QcBoardItem, type QcItemState, type QcTaskRef, type QcVswrProgress } from "./qualityApi";

export type QcTypeFilter = "all" | "items" | "batch" | "vswr" | "vswr_all";

/** Значок состояния изделия на доске и в карточке задания; та же легенда под доской. */
export const STATE_MARKS: Record<QcItemState, { mark: string; tone: string; label: string }> = {
  waiting: { mark: "•", tone: "", label: "ждёт" },
  open: { mark: "•", tone: "tone-info", label: "проверяется" },
  rework: { mark: "↺", tone: "tone-warn", label: "на доработке" },
  rejected: { mark: "✗", tone: "tone-danger", label: "брак" },
  accepted: { mark: "✓", tone: "tone-ok", label: "годен" },
  scrapped: { mark: "✗", tone: "tone-danger", label: "списан" },
  idle: { mark: "", tone: "muted", label: "не сдано" },
};

const TYPE_OPTIONS: Array<{ id: QcTypeFilter; label: string }> = [
  { id: "all", label: "все" }, { id: "items", label: "по изделиям" }, { id: "batch", label: "партией" }, { id: "vswr", label: "с КСВН" },
  // Все коаксиальные задания, и ещё не сданные в ОТК (бывшая вкладка «Замеры КСВН»): мерить выборку можно раньше.
  { id: "vswr_all", label: "все задания КСВН" },
];

/** «КСВН ≤ 1,99 · 1 из 50 · померено 2 из 4 · брак 1» — ход замеров задания на карточке доски. */
export function vswrProgressText(progress: QcVswrProgress): string {
  if (progress.mode === "none") return "КСВН не проверять";
  const norm = progress.norm_vswr_max != null ? ` ≤ ${formatNumber(progress.norm_vswr_max, { digits: 2 })}` : "";
  const sample = progress.mode === "sample" ? ` · 1 из ${progress.every}` : "";
  return `КСВН${norm}${sample} · померено ${progress.measured} из ${progress.total}${progress.failed ? ` · брак ${progress.failed}` : ""}`;
}

function VswrLine({ progress }: { progress: QcVswrProgress | null }) {
  if (!progress) return null;
  const tone = progress.mode === "none" ? "muted" : progress.failed ? "tone-danger" : progress.measured >= progress.total ? "tone-ok" : "tone-warn";
  return <span className={`qcb-vswr ${tone}`}>{vswrProgressText(progress)}</span>;
}

/** Задание на доске: все его группы (колонки сервера и коробки партией) — одной карточкой. */
export interface QcTaskCardView {
  task: QcTaskRef;
  groups: QcBoardGroup[];
  items: QcBoardItem[];
  batches: QcBoardGroup[];
  control: string;
  vswr: QcVswrProgress | null;
  handed_at: string | null;
}

const PRIORITY: QcItemState[] = ["rejected", "waiting", "open", "rework", "accepted", "scrapped", "idle"];

/** Карточки заданий из групп доски, по срочности: брак на решение, ждут ОТК, доработка, только принятые. */
export function taskCards(groups: QcBoardGroup[]): QcTaskCardView[] {
  const cards = new Map<string, QcTaskCardView>();
  for (const group of groups) {
    if ((group.kind !== "items" && group.kind !== "batch") || !group.task) continue;
    const card = cards.get(group.task.id) ?? { task: group.task, groups: [], items: [], batches: [], control: group.control, vswr: group.vswr, handed_at: group.handed_at };
    card.groups.push(group);
    card.items.push(...group.items);
    if (group.kind === "batch") card.batches.push(group);
    if (group.handed_at && (!card.handed_at || group.handed_at > card.handed_at)) card.handed_at = group.handed_at;
    cards.set(group.task.id, card);
  }
  const rank = (card: QcTaskCardView) => Math.min(...card.items.map((item) => PRIORITY.indexOf(item.state)), card.batches.length ? 1 : 99);
  return [...cards.values()].map((card) => ({ ...card, items: [...card.items].sort((left, right) => left.position - right.position) }))
    .sort((left, right) => rank(left) - rank(right) || (left.handed_at ?? "").localeCompare(right.handed_at ?? ""));
}

function cardMatches(card: QcTaskCardView, project: string, type: QcTypeFilter): boolean {
  if (project && card.task.project !== project) return false;
  if (type === "items") return card.items.length > 0;
  if (type === "batch") return card.batches.length > 0;
  if (type === "vswr" || type === "vswr_all") return Boolean(card.vswr && card.vswr.mode !== "none");
  return true;
}

const SUMMARY: Array<{ states: QcItemState[]; label: string; tone: string }> = [
  { states: ["waiting", "open"], label: "ждут ОТК", tone: "" },
  { states: ["rework"], label: "на доработке", tone: "tone-warn" },
  { states: ["rejected"], label: "брак — решение", tone: "tone-danger" },
  { states: ["accepted"], label: "годны", tone: "tone-ok" },
  { states: ["scrapped"], label: "списаны", tone: "tone-danger" },
];

/** «831К. · КБ1» — проект и КБ; номер задания ПЗ на экранах ОТК не нужен (владелец 01.12). */
const title = (task: Pick<QcTaskRef, "project" | "item">) => [task.project, task.item.split(".").pop()].filter(Boolean).join(" · ");

function TaskCard({ card, onOpenTask }: { card: QcTaskCardView; onOpenTask: (taskId: string, serialId?: string) => void }) {
  const summary = SUMMARY.map((entry) => ({ ...entry, count: card.items.filter((item) => entry.states.includes(item.state)).length }))
    .filter((entry) => entry.count > 0);
  return <article className="qcb-card qcb-task" aria-label={title(card.task)}>
    <button type="button" className="qcb-task-open" title={`Задание ${card.task.number}`} onClick={() => onOpenTask(card.task.id)}>
      <b>{title(card.task)}</b>
      <span className="qcb-name">{card.task.name}</span>
    </button>
    <span className="qcb-meta">{card.handed_at ? `сдано ${formatMoment(card.handed_at)}` : card.groups.length ? "" : "в ОТК ещё не сдано"}{card.control ? `${card.handed_at ? " · " : ""}${card.control}` : ""}</span>
    <VswrLine progress={card.vswr} />
    {summary.length > 0 && <span className="qcb-summary">{summary.map((entry) =>
      <span key={entry.label} className={entry.tone}>{entry.label} <b className="tabular">{entry.count}</b></span>)}</span>}
    {card.batches.map((group) => <span key={group.key} className="qcb-meta">партия {group.box?.available} шт · коробка {group.box?.code ?? group.box?.number}</span>)}
    {card.items.length > 0 && <div className="qcb-chips">{card.items.map((item) => {
      const state = STATE_MARKS[item.state];
      const number = item.factory_number || item.short;
      return <button key={item.serial_id} type="button" className={`qcb-chip ${state.tone}`} aria-label={`${number} — ${state.label}`}
        title={`${number} · ${item.state_name}`} onClick={() => onOpenTask(card.task.id, item.serial_id)}>
        {item.short} <span aria-hidden="true">{state.mark}</span></button>;
    })}</div>}
    <div className="qcb-actions"><button type="button" className="secondary small" onClick={() => onOpenTask(card.task.id)}>Открыть</button></div>
  </article>;
}

/** Карточка коаксиального задания из списка замеров КСВН, которого нет на доске (ещё не сдано в ОТК). */
export function coaxCard(task: VswrTaskListItem): QcTaskCardView {
  const vswr: QcVswrProgress = { mode: task.control.mode as QcVswrProgress["mode"], every: task.control.every ?? null,
    total: task.required.total, measured: task.required.measured, failed: task.required.failed ?? 0,
    norm_vswr_max: task.norm.status === "ok" ? task.norm.vswr_max : null };
  return { task: { id: task.id, number: task.number, project: task.project ?? "", item: task.item, name: task.name, quantity: task.quantity },
    groups: [], items: [], batches: [], control: "", vswr, handed_at: null };
}

function DecisionCard({ group, canDecide, onDecide }: { group: QcBoardGroup; canDecide: boolean; onDecide: (group: QcBoardGroup) => void }) {
  const head = group.task ? title(group.task) : "";
  if (group.defect) {
    const defect = group.defect;
    return <article className="qcb-card" aria-label={`Брак цеха ${defect.number}`}>
      <b>{[head, `брак цеха ${defect.quantity} шт`].filter(Boolean).join(" · ")}</b>
      {group.task?.name && <span className="qcb-name">{group.task.name}</span>}
      <span className="qcb-line"><b className="tabular">{defect.number}</b> {defect.character} — {defect.description}</span>
      <span className="qcb-meta">{defect.operator} · {formatMoment(group.handed_at)}</span>
      {canDecide && <div className="qcb-actions"><button type="button" className="secondary small" onClick={() => onDecide(group)}>Решение…</button></div>}
    </article>;
  }
  const rejection = group.rejection!;
  return <article className="qcb-card" aria-label={`Брак ОТК ${rejection.defect_number ?? ""}`}>
    <b>{[head, `брак ОТК ${rejection.rejected} шт`].filter(Boolean).join(" · ")}</b>
    {group.task?.name && <span className="qcb-name">{group.task.name}</span>}
    <span className="qcb-line"><b className="tabular">{rejection.defect_number}</b> {rejection.character} — {rejection.description}</span>
    <span className="qcb-meta">коробка {rejection.box} · {formatMoment(group.handed_at)}</span>
    {canDecide && <div className="qcb-actions"><button type="button" className="secondary small" onClick={() => onDecide(group)}>Решение…</button></div>}
  </article>;
}

/** Доска ОТК (владелец 01.12.2026): карточка на каждое задание — «831К. · КБ1», изделие, ход КСВН, состояния изделий;
 *  открывается карточкой задания. Ниже — брак цеха и брак ОТК коробок на решение «Ресурсного планирования». */
export function QcBoardView({ board, canQuality, canDecide, initialFilter = "all", flow = false, onFlow, itemOpen = false,
  onOpenTask, onDecide }: {
  board: QcBoard;
  canQuality: boolean;
  canDecide: boolean;
  initialFilter?: QcTypeFilter;
  /** «Поток»: скан → карточка задания на этом изделии с замером на ВАЦ → закрыли — снова скан. */
  flow?: boolean;
  onFlow?: (on: boolean) => void;
  /** Открыта карточка: в «Потоке» поле скана берёт фокус, когда она закрылась. */
  itemOpen?: boolean;
  onOpenTask: (taskId: string, serialId?: string) => void;
  onDecide: (group: QcBoardGroup, item?: QcBoardItem) => void;
}) {
  const [project, setProject] = useState("");
  const [type, setType] = useState<QcTypeFilter>(initialFilter);
  const [scan, setScan] = useState("");
  const [scanError, setScanError] = useState("");
  const [scanning, setScanning] = useState(false);
  const scanInput = useRef<HTMLInputElement>(null);
  useEffect(() => { if (flow && !itemOpen) scanInput.current?.focus(); }, [flow, itemOpen]);
  const cards = useMemo(() => taskCards(board.groups), [board]);
  const decisions = board.groups.filter((group) => group.kind === "defect" || group.kind === "box_reject");
  const projects = useMemo(() => [...new Set(cards.map((card) => card.task.project).filter(Boolean))]
    .sort((left, right) => left.localeCompare(right, "ru")), [cards]);
  const [coax, setCoax] = useState<VswrTaskListItem[] | null>(null);
  const [coaxError, setCoaxError] = useState("");
  useEffect(() => {
    if (type !== "vswr_all" || coax) return;
    productionApi.vswrTasks().then((result) => setCoax(result.tasks))
      .catch((reason) => setCoaxError(reason instanceof Error ? reason.message : "Задания КСВН не загрузились"));
  }, [type]);
  const onBoard = new Set(cards.map((card) => card.task.id));
  const extra = type === "vswr_all" ? (coax ?? []).filter((task) => !onBoard.has(task.id) && task.control.mode !== "none").map(coaxCard) : [];
  const shown = [...cards, ...extra].filter((card) => cardMatches(card, project, type));

  async function submitScan() {
    const text = scan.trim();
    if (!text || scanning) return;
    setScanning(true);
    setScanError("");
    try {
      const found = (await qualityApi.scan(text)).items;
      if (found.length === 1) { setScan(""); onOpenTask(found[0].task_id, found[0].serial_id); }
      else setScanError(found.length ? `«${text}» — несколько изделий: ${found.map((item) => title(item)).join(", ")}` : `«${text}» — изделие не найдено`);
    } catch (reason) {
      setScanError(reason instanceof Error ? reason.message : "Поиск изделия не выполнен");
    } finally {
      setScanning(false);
    }
  }

  return <div className="qc-board">
    <div className="qcb-toolbar">
      <label className="qcb-filter">Проект<select value={project} onChange={(event) => setProject(event.target.value)}>
        <option value="">все</option>{projects.map((value) => <option key={value} value={value}>{value}</option>)}
      </select></label>
      <label className="qcb-filter">Тип<select value={type} onChange={(event) => setType(event.target.value as QcTypeFilter)}>
        {TYPE_OPTIONS.map((option) => <option key={option.id} value={option.id}>{option.label}</option>)}
      </select></label>
      <span className="qcb-counts">
        <span>Брак цеха: <b className="tabular">{board.workshop_defects}</b></span>
        <span className={board.expired_instruments ? "tone-warn" : undefined}>СИ не действуют: <b className="tabular">{board.expired_instruments}</b></span>
      </span>
      {canQuality && <form className="qcb-scan" role="search" onSubmit={(event) => { event.preventDefault(); void submitScan(); }}>
        <input ref={scanInput} name="qc-scan" autoComplete="off" aria-label="Скан или номер изделия" placeholder="Скан или номер изделия: FRX.831К.КБ1.3"
          value={scan} onChange={(event) => { setScan(event.target.value); setScanError(""); }} />
        <button type="submit" className="primary small" disabled={!scan.trim() || scanning}>Найти</button>
        {onFlow && <button type="button" className={`secondary small qcb-flow${flow ? " on" : ""}`} aria-pressed={flow}
          title="Скан изделия открывает его задание с замером на ВАЦ; закрыли — снова скан" onClick={() => onFlow(!flow)}>Поток: скан → замер → следующий</button>}
      </form>}
    </div>
    {scanError && <p className="danger-text qcb-scan-error" role="alert">{scanError}</p>}
    {coaxError && type === "vswr_all" && <p className="warning-inline" role="status">{coaxError}</p>}
    <section className="qcb-tasks" aria-label="Задания ОТК">
      <h2>Задания · <span className="tabular">{shown.length}</span></h2>
      {shown.length ? <div className="qcb-grid">{shown.map((card) => <TaskCard key={card.task.id} card={card} onOpenTask={onOpenTask} />)}</div>
        : <p className="empty qcb-empty">Изделий на проверку нет — они появятся, когда монтажник сдаст коробку с последней операции.</p>}
    </section>
    {decisions.length > 0 && <section className="qcb-decisions" aria-label="Брак цеха и коробок — решение">
      <h2>Брак цеха и коробок — решение · <span className="tabular">{decisions.length}</span></h2>
      <div className="qcb-grid">{decisions.map((group) => <DecisionCard key={group.key} group={group} canDecide={canDecide} onDecide={onDecide} />)}</div>
    </section>}
    <p className="qcb-legend" aria-label="Обозначения">
      {(["accepted", "waiting", "rework", "rejected"] as QcItemState[]).map((state) =>
        <span key={state} className={STATE_MARKS[state].tone}><span aria-hidden="true">{STATE_MARKS[state].mark}</span> {STATE_MARKS[state].label}</span>)}
      <span className="muted">Карточка — задание: изделия, замер на ВАЦ, решение; номер — сразу на этом изделии.</span>
    </p>
  </div>;
}
