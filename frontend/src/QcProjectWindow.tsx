import { useEffect, useRef, useState, type KeyboardEvent } from "react";
import { formatDayMonth, formatMoment, formatNumber } from "./format";
import { PageWindow } from "./PageWindow";
import { projectLabel } from "./QcBoard";
import { QcBatchAcceptWindow } from "./QcBatchAcceptWindow";
import { qualityApi, type QcBoard, type QcBoardGroup, type QcProject, type QcProjectKb, type QcTaskCard } from "./qualityApi";

type SerialRow = QcTaskCard["items"][number];

const STATE_TAG: Record<string, { cls: string; label: string }> = {
  waiting: { cls: "wait", label: "ждёт ОТК" },
  open: { cls: "prog", label: "проверяется" },
  accepted: { cls: "ok", label: "годен" },
  rework: { cls: "rw", label: "на доработке" },
  rejected: { cls: "bad", label: "брак" },
  scrapped: { cls: "bad", label: "списан" },
  idle: { cls: "idle", label: "не сдано в ОТК" },
};

const num = (value: number) => formatNumber(value, { digits: 2, minDigits: 2 });

/** Состояние изделия словами: «принят по образцу FRX.831К.КБ4.2» — для изделий партии, принятых по выборке. */
function stateTag(item: SerialRow): { cls: string; label: string } {
  if (item.accepted_by_sample && item.state === "accepted") return { cls: "ok", label: `принят по образцу${item.sample_of ? ` ${item.sample_of}` : ""}` };
  return STATE_TAG[item.state] ?? STATE_TAG.idle;
}

/** Кнопка строки: что делает инспектор с этим изделием. Без права «ОТК» — только «Открыть». */
function rowAction(item: SerialRow, control: QcTaskCard["otk_control"], canQuality: boolean): { label: string; primary: boolean } {
  if (!canQuality) return { label: "Открыть", primary: false };
  if (item.state === "open") return { label: "Продолжить", primary: true };
  if (item.state === "waiting") {
    // «Контроль ОТК» с выборкой: изделия вне образцов ОТК и КСВН принимаются «по выборке» на карточке задания, не по одному;
    // сплошной контроль (выборка не прошла) и «каждое изделие» проверяют все.
    const sampled = control != null && control.mode !== "all" && !control.escalated;
    if (sampled && item.otk_sample !== true && item.in_sample !== true) return { label: "Открыть", primary: false };
    return { label: item.attempt > 1 ? "Проверить повторно" : "Проверить", primary: true };
  }
  return { label: "Открыть", primary: false };
}

const rowProps = (open: () => void) => ({
  tabIndex: 0, onClick: open,
  onKeyDown: (event: KeyboardEvent<HTMLElement>) => { if (event.key === "Enter" && event.target === event.currentTarget) open(); },
});

function KbHead({ kb, suffix, onAccept }: { kb: QcProjectKb; suffix: boolean; onAccept?: () => void }) {
  const counts = kb.counts;
  const norm = kb.vswr_mode !== "none" && kb.vswr_norm != null ? ` · норма КСВН ≤ ${num(kb.vswr_norm)}` : "";
  const waiting = counts.waiting;
  return <div className="qcp-kb-head">
    <b className="kb">{kb.kb}</b>{suffix && <span className="muted tabular"> ({kb.task_number})</span>}
    <span className="nm" title={kb.name}>{kb.name}</span>
    {(kb.control || norm || kb.batch) && <span className={`ctl${kb.escalated ? " esc" : kb.vswr_mode !== "none" ? " vswr" : ""}`}>
      Контроль: {kb.control || (kb.batch ? "партией" : "")}{kb.control || kb.batch ? norm : norm.replace(/^ · /, "")}</span>}
    {kb.escalated && <span className="ctl esc">сплошной — выборка не прошла</span>}
    <span className="sp" />
    <span className="cnts tabular">{counts.items} шт
      {counts.idle > 0 && <> · не сдано <b>{counts.idle}</b></>}
      {waiting > 0 && <> · ждут <b>{waiting}</b></>}
      {counts.accepted > 0 && <> · годны <b className="tone-ok">{counts.accepted}</b></>}
      {counts.rework > 0 && <> · доработка <b className="tone-warn">{counts.rework}</b></>}
      {counts.rejected > 0 && <> · брак <b className="tone-danger">{counts.rejected}</b></>}
      {counts.scrapped > 0 && <> · списано <b>{counts.scrapped}</b></>}</span>
    {onAccept && <button type="button" className="primary small qca-open" onClick={onAccept}>Принять партию ({waiting} шт.)</button>}
  </div>;
}

/** КБ, проверяемые по изделиям: таблица зав. номеров из карточки задания, своя загрузка и своя ошибка. */
function SerialTable({ kb, refresh, canQuality, highlight, onOpenTask }: {
  kb: QcProjectKb; refresh: number; canQuality: boolean; highlight: string; onOpenTask: (taskId: string, serialId?: string) => void;
}) {
  const [card, setCard] = useState<QcTaskCard | null>(null);
  const [error, setError] = useState("");
  const selected = useRef<HTMLTableRowElement>(null);
  // КБ перечитывается, только когда изменились её данные на доске (счётчики, сдача, приёмка) или в её карточке задания
  // что-то сделали (`refresh`); старая карточка остаётся на экране до ответа. Перечитанная доска без изменений КБ — без запроса.
  const signature = `${JSON.stringify(kb.counts)}|${kb.handed_at ?? ""}|${kb.last_accepted_at ?? ""}`;
  useEffect(() => {
    let live = true;
    qualityApi.task(kb.task_id).then((result) => { if (live) { setCard(result); setError(""); } })
      .catch((reason) => { if (live) setError(reason instanceof Error ? reason.message : "Изделия КБ не загрузились"); });
    return () => { live = false; };
  }, [kb.task_id, signature, refresh]);
  useEffect(() => { if (card && highlight) selected.current?.scrollIntoView?.({ block: "center" }); }, [card, highlight]);
  if (error && !card) return <p className="error-banner" role="alert">{error}</p>;
  if (!card) return <p className="empty qcp-load">Загрузка…</p>;
  const showVswr = kb.vswr_mode !== "none";
  const rows = [...card.items].sort((left, right) => left.position - right.position);
  return <>
    {error && <p className="error-banner" role="alert">{error}</p>}
    <div className="qcp-table"><table className="qcp-serials" aria-label={`Изделия ${kb.kb}`}>
      <colgroup><col className="c-serial" /><col className="c-state" />{showVswr && <col className="c-vswr" />}<col className="c-time" /><col className="c-who" /><col className="c-time" /><col /><col className="c-act" /></colgroup>
      <thead><tr><th>Зав. номер</th><th>Состояние</th>{showVswr && <th className="num">КСВН</th>}<th>Сдано</th><th>Проверил</th><th>Когда</th><th>Замечание</th><th /></tr></thead>
      <tbody>{rows.map((item) => {
        const tag = stateTag(item);
        const action = rowAction(item, card.otk_control, canQuality);
        const open = () => onOpenTask(kb.task_id, item.serial_id);
        const norm = item.vswr?.norm_vswr_max ?? kb.vswr_norm;
        const over = item.vswr != null && norm != null && item.vswr.max_vswr > norm;
        const note = item.reason || item.defect_description;
        const isSelected = highlight === item.serial_id;
        return <tr key={item.serial_id} ref={isSelected ? selected : undefined} aria-current={isSelected ? "true" : undefined}
          className={[item.state === "rejected" ? "hot" : "", isSelected ? "sel" : ""].filter(Boolean).join(" ") || undefined} {...rowProps(open)}>
          <td className="serial">{item.factory_number || item.short}</td>
          <td><span className={`qcb-tag ${tag.cls}`}>{tag.label}</span></td>
          {showVswr && <td className={`num tabular${over ? " tone-danger" : ""}`}>{item.vswr ? (over ? <b>{num(item.vswr.max_vswr)}</b> : num(item.vswr.max_vswr)) : <span className="qcb-zero">—</span>}</td>}
          <td className="tabular">{formatMoment(card.handed_at ?? kb.handed_at) || "—"}</td>
          <td>{item.inspector}</td>
          <td className="tabular">{formatMoment(item.decided_at)}</td>
          <td className={`note${item.state === "rejected" ? " tone-danger" : item.state === "rework" ? " tone-warn" : ""}`} title={note}>{note}</td>
          <td className="act"><button type="button" className={action.primary ? "primary small" : "secondary small"}
            onClick={(event) => { event.stopPropagation(); open(); }}>{action.label}</button></td>
        </tr>;
      })}</tbody>
    </table></div>
  </>;
}

/** КБ «партией»: коробки задания — ждущие приёмки с доски и принятые из `batch_history`. */
function BatchTable({ kb, board, canQuality, onOpenTask, onOpenBatch }: {
  kb: QcProjectKb; board: QcBoard; canQuality: boolean; onOpenTask: (taskId: string) => void; onOpenBatch: (group: QcBoardGroup) => void;
}) {
  const waiting = board.groups.filter((group) => group.kind === "batch" && group.task?.id === kb.task_id);
  const history = (board.batch_history ?? []).filter((entry) => entry.task_id === kb.task_id)
    .sort((left, right) => right.inspected_at.localeCompare(left.inspected_at));
  return <div className="qcp-table"><table className="qcp-boxes" aria-label={`Коробки ${kb.kb}`}>
    <colgroup><col className="c-serial" /><col className="c-qty" /><col className="c-state" /><col className="c-time" /><col className="c-time" /><col className="c-who" /><col /><col className="c-act" /></colgroup>
    <thead><tr><th>Коробка</th><th className="num">Шт</th><th>Состояние</th><th>Сдано</th><th>Принято</th><th>Проверил</th><th>Замечание</th><th /></tr></thead>
    <tbody>
      {waiting.map((group) => <tr key={group.key} {...rowProps(() => (canQuality ? onOpenBatch(group) : onOpenTask(kb.task_id)))}>
        <td className="serial">{group.box?.code ?? group.box?.number}</td>
        <td className="num tabular">{group.box?.available}</td>
        <td><span className="qcb-tag wait">ждёт ОТК</span></td>
        <td className="tabular">{formatMoment(group.handed_at)}</td><td /><td /><td className="note" />
        <td className="act">{canQuality
          ? <button type="button" className="primary small" onClick={(event) => { event.stopPropagation(); onOpenBatch(group); }}>Принять партию</button>
          : <button type="button" className="secondary small" onClick={(event) => { event.stopPropagation(); onOpenTask(kb.task_id); }}>Открыть</button>}</td>
      </tr>)}
      {history.map((entry) => {
        const note = entry.rejected ? `брак ${entry.rejected} шт` : "";
        return <tr key={`${entry.box}:${entry.inspected_at}`} className={entry.rejected ? "hot" : undefined} {...rowProps(() => onOpenTask(kb.task_id))}>
          <td className="serial">{entry.box}</td><td className="num tabular">{entry.quantity}</td>
          <td><span className={`qcb-tag ${entry.accepted ? "ok" : "bad"}`}>{entry.accepted ? "принята" : "брак"}</span></td>
          <td className="tabular">{formatMoment(entry.handed_at ?? null)}</td><td className="tabular">{formatMoment(entry.inspected_at)}</td><td>{entry.inspector}</td>
          <td className={`note${entry.rejected ? " tone-danger" : ""}`} title={note}>{note}</td>
          <td className="act"><button type="button" className="secondary small" onClick={(event) => { event.stopPropagation(); onOpenTask(kb.task_id); }}>Открыть</button></td>
        </tr>;
      })}
      {!waiting.length && !history.length && <tr className="qcb-empty"><td colSpan={8}>Коробок нет</td></tr>}
    </tbody>
  </table></div>;
}

/** Карточка проекта в ОТК (владелец 07.12.2026): шапка и сводка, затем блок на каждую КБ проекта — изделия таблицей, без
 *  сворачивания принятых. Действия строки открывают карточку задания на этом изделии. */
export function QcProjectWindow({ project, board, canQuality, highlight = "", refreshed = null, notice = "", close, onOpenTask, onOpenBatch, onChanged }: {
  project: QcProject;
  board: QcBoard;
  canQuality: boolean;
  /** Изделие, найденное сканом: строка выделена и прокручена в видимую часть. */
  highlight?: string;
  /** Задание, в карточке которого только что что-то изменили: его КБ перечитывается. */
  refreshed?: { taskId: string; n: number } | null;
  close: () => void;
  onOpenTask: (taskId: string, serialId?: string) => void;
  onOpenBatch: (group: QcBoardGroup) => void;
  /** Партия принята: доску стоит перечитать (счётчики КБ). */
  onChanged?: () => void;
  /** Итог последнего действия («Коробка … принята: 50 шт») — зелёной строкой под шапкой. */
  notice?: string;
}) {
  const counts = project.counts;
  const [acceptTask, setAcceptTask] = useState("");
  const [accepted, setAccepted] = useState<{ taskId: string; n: number } | null>(null);
  const perKb = new Map<string, number>();
  for (const kb of project.kbs) perKb.set(kb.kb, (perKb.get(kb.kb) ?? 0) + 1);
  return <PageWindow label={`ОТК · проект ${projectLabel(project.project)}`} close={close} width="min(1440px, 100%)">
    <div className="panel qcp">
      <header className="qcp-head">
        <h2>{projectLabel(project.project)}</h2>
        <span className="pname" title={project.customer}>{project.customer}</span>
        <span className="sp" />
        <button type="button" className="secondary" onClick={close}>Закрыть</button>
      </header>
      <div className="qcp-facts">
        <span>Срок отгрузки <b className="tabular">{project.deadline ? formatDayMonth(project.deadline) : "—"}</b></span>
        <span>КБ <b className="tabular">{project.kbs.length}</b></span>
        <span>Изделий <b className="tabular">{counts.items}</b></span>
        <span>Ждут ОТК <b className="tabular">{counts.waiting}</b></span>
        <span className="tone-warn">На доработке <b className="tabular">{counts.rework}</b></span>
        <span className="tone-danger">Брак <b className="tabular">{counts.rejected}</b></span>
        <span className="tone-ok">Годны <b className="tabular">{counts.accepted}</b></span>
      </div>
      {notice && <div className="success-banner qcp-notice" role="status">{notice}</div>}
      <div className="qcp-body">
        {project.kbs.map((kb) => <section key={kb.task_id} className="qcp-kb" aria-label={`${kb.kb} ${kb.name}`}>
          <KbHead kb={kb} suffix={(perKb.get(kb.kb) ?? 0) > 1}
            onAccept={canQuality && !kb.batch && kb.counts.waiting > 0 ? () => setAcceptTask(kb.task_id) : undefined} />
          {kb.counts.idle === kb.counts.items ? <p className="muted qcp-idle">В ОТК ещё не сдано</p>
            : kb.batch ? <BatchTable kb={kb} board={board} canQuality={canQuality} onOpenTask={onOpenTask} onOpenBatch={onOpenBatch} />
            : <SerialTable kb={kb} refresh={(refreshed?.taskId === kb.task_id ? refreshed.n : 0) + (accepted?.taskId === kb.task_id ? accepted.n : 0)} canQuality={canQuality} highlight={highlight} onOpenTask={onOpenTask} />}
        </section>)}
      </div>
    </div>
    {acceptTask && <QcBatchAcceptWindow taskId={acceptTask} close={() => setAcceptTask("")}
      onAccepted={() => { setAccepted((prev) => ({ taskId: acceptTask, n: prev?.taskId === acceptTask ? prev.n + 1 : 1 })); onChanged?.(); }} />}
  </PageWindow>;
}
