import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { failureText } from "./api";
import { formatDay, formatMoment } from "./format";
import { loadVnaQueue, type VnaQueue as Queue, type VnaQueueInstrument, type VnaQueueTask, type VnaQueueUnit } from "./vnaQueueApi";
import "./VnaQueue.css";

/* Блок «Ждут ВАЦ» рабочего экрана стенда (концепция A, под схемой слева): что ждёт замера и какие СИ пора проверить.
   Действие — в самой строке: «Взять» берёт первое неизмеренное изделие КБ и только вызывает `onTake` — сам блок ничего не
   запускает и прибору не приказывает. Очередь читается при открытии, при возврате в окно и после замера
   (`measuredStamp`), без таймера; кэш — минута (`vnaQueueApi`). */

const plural = (count: number, one: string, few: string, many: string) => {
  const tail = count % 100;
  if (tail >= 11 && tail <= 14) return many;
  const last = count % 10;
  return last === 1 ? one : last >= 2 && last <= 4 ? few : many;
};

export const EMPTY_QUEUE_TEXT = "Очередь пуста: заданий с замером КСВН в работе нет";

export interface VnaQueueProps {
  /** «Взять»: взять изделие `serialId` задания `taskId` на стенд. */
  onTake: (taskId: string, serialId: string) => void;
  /** Номер СИ в строке — кнопка «Проверить»; без обработчика строки СИ — только справка. */
  onTakeInstrument?: (instrumentId: string) => void;
  /** Меняется после замера (`onMeasured` экрана): очередь читается заново, мимо кэша. */
  measuredStamp?: number | string | null;
}

export default function VnaQueue({ onTake, onTakeInstrument, measuredStamp = null }: VnaQueueProps) {
  const [queue, setQueue] = useState<Queue | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState<Set<string>>(new Set());
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => { alive.current = false; };
  }, []);

  const refresh = useCallback((force: boolean) => {
    setLoading(true);
    loadVnaQueue(force).then(
      (value) => { if (alive.current) { setQueue({ ...value, tasks: value?.tasks ?? [], instruments: value?.instruments ?? [] }); setError(""); setLoading(false); } },
      (reason) => { if (alive.current) { setError(failureText(reason, "Не удалось загрузить очередь ВАЦ")); setLoading(false); } },
    );
  }, []);

  useEffect(() => { refresh(false); }, [refresh]);
  useEffect(() => {
    const onFocus = () => refresh(false);
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [refresh]);
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    refresh(true);
  }, [measuredStamp, refresh]);

  const toggle = (id: string) => setOpen((current) => {
    const next = new Set(current);
    if (!next.delete(id)) next.add(id);
    return next;
  });

  const waiting = queue?.waiting_total ?? 0;
  const nothing = queue !== null && queue.tasks.length === 0 && queue.instruments.length === 0;
  return (
    <section className="vna-queue" aria-label="Очередь ВАЦ" aria-busy={loading}>
      <h3 className="vna-queue-title">
        Ждут замера{queue ? `: ${waiting} ${plural(waiting, "изделие", "изделия", "изделий")}` : ""}
      </h3>
      {error ? (
        <div className="error-banner vna-queue-error" role="alert">
          <span>{error}</span>
          <button type="button" className="secondary small" onClick={() => refresh(true)}>Повторить</button>
        </div>
      ) : null}
      {!queue && loading && !error ? <p className="empty">Загрузка…</p> : null}
      {nothing ? <p className="empty vna-queue-empty">{EMPTY_QUEUE_TEXT}</p> : null}
      {queue && queue.tasks.length > 0 ? (
        <table className="vna-queue-table">
          <thead>
            <tr><th className="vna-queue-toggle" aria-label="Изделия КБ" /><th>КБ</th><th className="vna-queue-name">Изделие</th><th className="num">Ждут</th><th className="num">Норма КСВН</th><th>Полоса</th><th aria-label="Действие" /></tr>
          </thead>
          <tbody>
            {queue.tasks.map((task) => (
              <TaskRows key={task.task_id} task={task} open={open.has(task.task_id)} onToggle={() => toggle(task.task_id)} onTake={onTake} />
            ))}
          </tbody>
        </table>
      ) : null}
      {queue && queue.tasks.length === 0 && queue.instruments.length > 0 ? (
        <p className="empty vna-queue-empty">{EMPTY_QUEUE_TEXT}</p>
      ) : null}
      {queue && queue.instruments.length > 0 ? (
        <>
          <h4 className="vna-queue-subtitle">СИ на контроль: {queue.instruments.length}</h4>
          <table className="vna-queue-table vna-queue-si">
            <thead>
              <tr><th>Номер</th><th>Артикул</th><th>Зав. №</th><th>Контроль до</th><th aria-label="Состояние" /></tr>
            </thead>
            <tbody>
              {queue.instruments.map((item) => <InstrumentRow key={item.instrument_id} item={item} onTake={onTakeInstrument} />)}
            </tbody>
          </table>
        </>
      ) : null}
    </section>
  );
}

function TaskRows({ task, open, onToggle, onTake }: { task: VnaQueueTask; open: boolean; onToggle: () => void; onTake: VnaQueueProps["onTake"] }) {
  const unread = task.state === "etk_unread";
  const first = task.units[0];
  const label = `${task.project}, ${task.kb}`;
  // Сервер присылает норму одной строкой («≤ 1,35 до 6 ГГц»); без «до» она остаётся целиком в первой колонке.
  const [, limit = task.norm_text ?? "", band = ""] = /^(.+?)\s+(до\s.+)$/u.exec(task.norm_text ?? "") ?? [];
  return (
    <Fragment>
      <tr className={`vna-queue-row${unread ? " is-unread" : ""}${task.waiting === 0 ? " is-done" : ""}`}>
        <td className="vna-queue-toggle">
          {task.units.length > 0 ? (
            <button type="button" className="vna-queue-chevron" aria-expanded={open} aria-label={`Изделия ${label}`} onClick={onToggle}>{open ? "▾" : "▸"}</button>
          ) : null}
        </td>
        <td className="vna-queue-kb" title={`${label} · ${task.name} · ${task.number}`}>{label}</td>
        <td className="vna-queue-name" title={task.name}>{task.name}</td>
        <td className="num">{unread ? "—" : `${task.waiting} из ${task.total}`}</td>
        <td className={`num${unread ? " vna-queue-warn" : ""}`} colSpan={unread || !band ? 2 : undefined} title={task.control_text ? `Контроль КСВН: ${task.control_text}` : undefined}>
          {unread ? "ЭТК не прочитана" : limit}
        </td>
        {!unread && band && <td>{band}</td>}
        <td className="vna-queue-action">
          {first ? (
            <button type="button" className="secondary small" aria-label={`Взять первое изделие ${label}`} onClick={() => onTake(task.task_id, first.serial_id)}>Взять</button>
          ) : null}
        </td>
      </tr>
      {open ? task.units.map((unit) => <UnitRow key={unit.serial_id} unit={unit} task={task} onTake={onTake} />) : null}
      {open && task.units_more > 0 ? (
        <tr className="vna-queue-unit"><td /><td colSpan={5} className="vna-queue-more">и ещё {task.units_more}</td><td /></tr>
      ) : null}
    </Fragment>
  );
}

function UnitRow({ unit, task, onTake }: { unit: VnaQueueUnit; task: VnaQueueTask; onTake: VnaQueueProps["onTake"] }) {
  const number = unit.factory_number ?? `№ ${unit.position}`;
  return (
    <tr className="vna-queue-unit">
      <td />
      <td className="vna-queue-serial">{number}</td>
      <td className="vna-queue-name" />
      <td className={`num vna-queue-verdict is-${unit.verdict}`}>{unit.verdict_name}</td>
      <td className="vna-queue-time" colSpan={2}>{unit.measured_at ? formatMoment(unit.measured_at) : "—"}</td>
      <td className="vna-queue-action">
        <button type="button" className="secondary small" aria-label={`Взять ${number}`} onClick={() => onTake(task.task_id, unit.serial_id)}>Взять</button>
      </td>
    </tr>
  );
}

function InstrumentRow({ item, onTake }: { item: VnaQueueInstrument; onTake?: (instrumentId: string) => void }) {
  return (
    <tr className="vna-queue-row" title={item.line}>
      <td className="vna-queue-kb">
        {onTake ? (
          <button type="button" className="vna-queue-link" aria-label={`Проверить ${item.inventory_number}`} onClick={() => onTake(item.instrument_id)}>{item.inventory_number}</button>
        ) : item.inventory_number}
      </td>
      <td title={item.name}>{item.article ?? "—"}</td>
      <td>{item.serial_number ?? "—"}</td>
      <td className="vna-queue-time">{item.due_on ? formatDay(item.due_on) : "—"}</td>
      <td className={item.state === "overdue" ? "vna-queue-bad" : "vna-queue-warn"}>{item.state === "overdue" ? "просрочен" : "скоро"}</td>
    </tr>
  );
}
