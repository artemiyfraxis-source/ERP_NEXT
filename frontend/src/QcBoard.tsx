import { useEffect, useMemo, useRef, useState } from "react";
import { formatMoment, formatNumber } from "./format";
import { qualityApi, type QcBoard, type QcBoardGroup, type QcBoardItem, type QcColumn, type QcItemState, type QcVswrProgress } from "./qualityApi";

export type QcTypeFilter = "all" | "items" | "batch" | "vswr";

const COLUMNS: Array<{ id: QcColumn; title: string }> = [
  { id: "waiting", title: "Ждут ОТК" },
  { id: "rework", title: "На доработке" },
  { id: "rejected", title: "Брак — решение" },
  { id: "accepted", title: "Принято" },
];

/** Значок состояния изделия на доске; та же легенда под доской. */
export const STATE_MARKS: Record<QcItemState, { mark: string; tone: string; label: string }> = {
  waiting: { mark: "•", tone: "", label: "ждёт" },
  open: { mark: "•", tone: "tone-info", label: "проверяется" },
  rework: { mark: "↺", tone: "tone-warn", label: "на доработке" },
  rejected: { mark: "✗", tone: "tone-danger", label: "брак" },
  accepted: { mark: "✓", tone: "tone-ok", label: "годен" },
  scrapped: { mark: "✗", tone: "tone-danger", label: "списан" },
};

const TYPE_OPTIONS: Array<{ id: QcTypeFilter; label: string }> = [
  { id: "all", label: "все" }, { id: "items", label: "по изделиям" }, { id: "batch", label: "партией" }, { id: "vswr", label: "с КСВН" },
];

function groupMatches(group: QcBoardGroup, project: string, type: QcTypeFilter): boolean {
  if (project && group.task?.project !== project) return false;
  if (type === "items") return group.kind === "items";
  if (type === "batch") return group.kind === "batch";
  if (type === "vswr") return group.control.startsWith("КСВН") && !group.control.startsWith("КСВН не");
  return true;
}

/** Сколько штук в колонке: изделия по номерам, коробки партией — их количеством, брак цеха и коробок — карточкой. */
export function columnCount(groups: QcBoardGroup[]): number {
  return groups.reduce((total, group) => total + (group.kind === "items" ? group.items.length
    : group.kind === "batch" ? Number(group.box?.available ?? 0) : 1), 0);
}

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

function GroupHead({ group, count }: { group: QcBoardGroup; count: string }) {
  const task = group.task;
  return <div className="qcb-head">
    <b>{[task?.project, task?.item?.split(".").pop(), count].filter(Boolean).join(" · ")}</b>
    {task?.name && <span className="qcb-name" title={task.name}>{task.name}</span>}
  </div>;
}

function ItemChip({ item, onOpen }: { item: QcBoardItem; onOpen: (serialId: string) => void }) {
  const state = STATE_MARKS[item.state];
  const number = item.factory_number || item.serial_number;
  return <button type="button" className={`qcb-chip ${state.tone}`} aria-label={`${number} — ${state.label}`} title={`${number} · ${item.state_name}`}
    onClick={() => onOpen(item.serial_id)}>{item.short} <span aria-hidden="true">{state.mark}</span></button>;
}

function GroupCard({ group, canDecide, onOpenItem, onOpenBatch, onDecide }: {
  group: QcBoardGroup;
  canDecide: boolean;
  onOpenItem: (serialId: string) => void;
  onOpenBatch: (group: QcBoardGroup) => void;
  onDecide: (group: QcBoardGroup, item?: QcBoardItem) => void;
}) {
  if (group.kind === "batch" && group.box) {
    return <article className="qcb-card" aria-label={`${group.task?.project ?? ""} ${group.task?.item ?? ""} партией`}>
      <GroupHead group={group} count={`партия ${group.box.available} шт`} />
      <span className="qcb-meta">сдано {formatMoment(group.handed_at)} · коробка {group.box.code ?? group.box.number}</span>
      <VswrLine progress={group.vswr} />
      <div className="qcb-actions"><button type="button" className="secondary small" onClick={() => onOpenBatch(group)}>Открыть</button></div>
    </article>;
  }
  if (group.kind === "defect" && group.defect) {
    const defect = group.defect;
    return <article className="qcb-card" aria-label={`Брак цеха ${defect.number}`}>
      <GroupHead group={group} count={`брак цеха ${defect.quantity} шт`} />
      <span className="qcb-line"><b className="tabular">{defect.number}</b> {defect.character} — {defect.description}</span>
      <span className="qcb-meta">{defect.operator} · {formatMoment(group.handed_at)}</span>
      {canDecide && <div className="qcb-actions"><button type="button" className="secondary small" onClick={() => onDecide(group)}>Решение…</button></div>}
    </article>;
  }
  if (group.kind === "box_reject" && group.rejection) {
    const rejection = group.rejection;
    return <article className="qcb-card" aria-label={`Брак ОТК ${rejection.defect_number ?? ""}`}>
      <GroupHead group={group} count={`брак ОТК ${rejection.rejected} шт`} />
      <span className="qcb-line"><b className="tabular">{rejection.defect_number}</b> {rejection.character} — {rejection.description}</span>
      <span className="qcb-meta">коробка {rejection.box} · {formatMoment(group.handed_at)}</span>
      {canDecide && <div className="qcb-actions"><button type="button" className="secondary small" onClick={() => onDecide(group)}>Решение…</button></div>}
    </article>;
  }
  const items = group.items;
  return <article className="qcb-card" aria-label={`${group.task?.project ?? ""} ${group.task?.item ?? ""}`}>
    <GroupHead group={group} count={`${items.length} шт`} />
    {group.column === "waiting" && <>
      <span className="qcb-meta">сдано {formatMoment(group.handed_at)}{group.control ? ` · ${group.control}` : ""}</span>
      <VswrLine progress={group.vswr} />
      <div className="qcb-chips">{items.map((item) => <ItemChip key={item.serial_id} item={item} onOpen={onOpenItem} />)}</div>
    </>}
    {group.column === "rework" && items.map((item) => <div key={item.serial_id} className="qcb-row">
      <ItemChip item={item} onOpen={onOpenItem} /><span className="qcb-line">{item.reason || item.defect_description}</span>
      <span className="qcb-meta">вернул {formatMoment(item.disposed_at ?? item.decided_at)}{item.inspector ? ` · ${item.inspector}` : ""}</span>
    </div>)}
    {group.column === "rejected" && items.map((item) => <div key={item.serial_id} className="qcb-row">
      <ItemChip item={item} onOpen={onOpenItem} />
      <span className="qcb-line"><b className="tabular">{item.defect_number}</b> {item.defect_character} — {item.defect_description}</span>
      <span className="qcb-meta">брак ОТК {formatMoment(item.decided_at)}</span>
      {canDecide && <div className="qcb-actions"><button type="button" className="secondary small" aria-label={`Решение по браку ${item.factory_number || item.serial_number}`}
        onClick={() => onDecide(group, item)}>Решение…</button></div>}
    </div>)}
    {group.column === "accepted" && <div className="qcb-chips">{items.map((item) => <ItemChip key={item.serial_id} item={item} onOpen={onOpenItem} />)}</div>}
  </article>;
}

/** Доска ОТК (план ОТК v2 §2.1): четыре колонки, КБ — карточкой в каждой колонке, где у неё есть изделия. */
export function QcBoardView({ board, canQuality, canDecide, initialFilter = "all", flow = false, onFlow, itemOpen = false,
  onOpenItem, onOpenBatch, onDecide }: {
  board: QcBoard;
  canQuality: boolean;
  canDecide: boolean;
  initialFilter?: QcTypeFilter;
  /** «Поток» (бывший режим «Замеров КСВН»): скан → карточка изделия с замером на ВАЦ → после замера снова скан. */
  flow?: boolean;
  onFlow?: (on: boolean) => void;
  /** Открыта карточка изделия: в «Потоке» поле скана берёт фокус, когда она закрылась. */
  itemOpen?: boolean;
  onOpenItem: (serialId: string) => void;
  onOpenBatch: (group: QcBoardGroup) => void;
  onDecide: (group: QcBoardGroup, item?: QcBoardItem) => void;
}) {
  const [project, setProject] = useState("");
  const [type, setType] = useState<QcTypeFilter>(initialFilter);
  const [scan, setScan] = useState("");
  const [scanError, setScanError] = useState("");
  const [scanning, setScanning] = useState(false);
  const scanInput = useRef<HTMLInputElement>(null);
  useEffect(() => { if (flow && !itemOpen) scanInput.current?.focus(); }, [flow, itemOpen]);
  const projects = useMemo(() => [...new Set(board.groups.map((group) => group.task?.project).filter((value): value is string => Boolean(value)))]
    .sort((left, right) => left.localeCompare(right, "ru")), [board]);
  const shown = board.groups.filter((group) => groupMatches(group, project, type));

  async function submitScan() {
    const text = scan.trim();
    if (!text || scanning) return;
    setScanning(true);
    setScanError("");
    try {
      const found = (await qualityApi.scan(text)).items;
      if (found.length === 1) { setScan(""); onOpenItem(found[0].serial_id); }
      else setScanError(found.length ? `«${text}» — несколько изделий: ${found.map((item) => item.task_number).join(", ")}` : `«${text}» — изделие не найдено`);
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
        <button type="submit" className="primary small" disabled={!scan.trim() || scanning}>Открыть</button>
        {onFlow && <button type="button" className={`secondary small qcb-flow${flow ? " on" : ""}`} aria-pressed={flow}
          title="Скан изделия открывает его замер на ВАЦ; после замера — снова скан" onClick={() => onFlow(!flow)}>Поток: скан → замер → следующий</button>}
      </form>}
    </div>
    {scanError && <p className="danger-text qcb-scan-error" role="alert">{scanError}</p>}
    <div className="qcb-columns">
      {COLUMNS.map((column) => {
        const groups = shown.filter((group) => group.column === column.id);
        const title = column.id === "accepted" ? `${column.title} · ${board.accepted_days} дней` : column.title;
        return <section key={column.id} className={`qcb-column qcb-${column.id}`} aria-label={column.title}>
          <h2>{title} · <span className="tabular">{columnCount(groups)}</span></h2>
          {groups.length ? groups.map((group) => <GroupCard key={group.key} group={group} canDecide={canDecide}
            onOpenItem={onOpenItem} onOpenBatch={onOpenBatch} onDecide={onDecide} />)
            : <p className="empty qcb-empty">{column.id === "waiting" ? "Изделий на проверку нет — они появятся, когда монтажник сдаст коробку с последней операции."
              : column.id === "rework" ? "Ничего не на доработке." : column.id === "rejected" ? "Брака на решение нет." : "Пока ничего не принято."}</p>}
        </section>;
      })}
    </div>
    <p className="qcb-legend" aria-label="Обозначения">
      {(["accepted", "waiting", "rework", "rejected"] as QcItemState[]).map((state) =>
        <span key={state} className={STATE_MARKS[state].tone}><span aria-hidden="true">{STATE_MARKS[state].mark}</span> {STATE_MARKS[state].label}</span>)}
      <span className="muted">Номер — карточка изделия; партия — окно коробки.</span>
    </p>
  </div>;
}
