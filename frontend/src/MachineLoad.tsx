import { useEffect, useLayoutEffect, useMemo, useState } from "react";
import { ApiError, failureText, type ProductionShift } from "./api";
import { formatDayMonth } from "./format";
import { addDays, parseServerTime, shopMidnight, shopNow, shopToday, shortWeekday, toServerWall } from "./serverTime";
import { machineLoadApi, type MachineConflict, type MachineLoad, type MachineLoadDay, type MachineLoadItem, type MachineLoadRow } from "./machineLoadApi";
import { DEFAULT_SHIFT, workingDay } from "./masterBoardModel";
import { LOAD_DAYS, LOAD_DAYS_WIDE, LOAD_THRESHOLDS, loadDays } from "./PeopleLoad";
import { periodWords } from "./PlanLoadSheet";
import { openPlace } from "./navigation";
import { PageWindow } from "./PageWindow";
import { windowText } from "./productionGraph";
import { LoadFailure } from "./PlanLoadStates";

/* «Загрузка станков» (владелец, 17.10: «в планировании надо учитывать загрузку станка»): станок × день, процент
   занятости всех его единиц из БД.ОБ. Занятость — операции ЭТК со станком в «Оборудовании» у запланированных долей
   (сервер, `production/machine_load.py`). Та же шкала, что у людей: частично — до 85 %, занят — 85–105 %, перегруз —
   больше 105 % или одновременно больше работ, чем единиц станка. */

/** Ширина блока, с которой сетка показывает четыре недели (как «Загрузка по людям»). */
const WIDE_FROM = 1600;
const WARNINGS_SHOWN = 3;

const oneDecimal = (value: number) => value.toLocaleString("ru-RU", { maximumFractionDigits: 1 });
/** Часы: занятый станок не показывает «0 ч» — меньше 0,05 ч названо «< 0,1». */
const hoursOf = (seconds: number) => seconds > 0 && seconds < 180 ? "< 0,1" : oneDecimal(seconds / 3600);
const weekdayOf = (day: string) => shortWeekday(day);

export type MachineLevel = "off" | "free" | "low" | "full" | "over";

/** Уровень дня станка: выходной, свободен, частично, занят, перегруз. */
export function machineLevel(day: MachineLoadDay): MachineLevel {
  if (day.capacity_seconds <= 0) return day.busy_seconds > 0 ? "over" : "off";
  if (day.over) return "over";
  if (day.busy_seconds <= 0) return "free";
  return day.busy_seconds / day.capacity_seconds < LOAD_THRESHOLDS.full ? "low" : "full";
}

/** Процент дня: занятый станок не показывает «0 %» — меньше процента названо меньше процента. */
const percentText = (day: MachineLoadDay) => day.percent == null ? "—" : day.percent <= 0 && day.busy_seconds > 0 ? "< 1 %" : `${day.percent} %`;

/** «ОБ.027 Пресс, 22.09: занято 3,5 из 14 ч (25 %) · одновременно 2 работы из 1 ед.» */
function dayTitle(row: MachineLoadRow, day: MachineLoadDay) {
  const head = `${row.label}, ${formatDayMonth(day.day)}: `;
  if (row.units <= 0) return `${head}занято ${hoursOf(day.busy_seconds)} ч · Количество станков не указано`;
  if (day.capacity_seconds <= 0 && !day.busy_seconds) return `${head}нерабочий день`;
  const peak = day.peak > row.units ? ` · одновременно ${day.peak} из ${row.units} ед.` : "";
  return `${head}занято ${hoursOf(day.busy_seconds)} из ${hoursOf(day.capacity_seconds)} ч${day.percent != null ? ` (${day.percent} %)` : ""}${peak}`;
}

/** «ОБ.005 SR-W01 | Машина крутки» → «ОБ.005 Машина крутки» и модель «SR-W01» второй строкой: в узкой колонке
 *  видно, что за станок, а не только модель. Без «|» — название как есть. */
export function machineName(row: Pick<MachineLoadRow, "machine" | "label">) {
  const rest = row.label.startsWith(row.machine) ? row.label.slice(row.machine.length).trim() : row.label;
  const cut = rest.indexOf(" | ");
  if (cut < 0) return { title: row.label, model: "" };
  return { title: `${row.machine} ${rest.slice(cut + 3).trim()}`.trim(), model: rest.slice(0, cut).trim() };
}

function itemText(item: MachineLoadItem) {
  const etk = item.etk_stage && item.etk_stage !== item.stage ? ` · оп. ЭТК ${item.etk_position} «${item.etk_stage}»` : "";
  return `этап ${item.position} «${item.stage}»${etk}`;
}

/** Ширина блока: по ней сетка решает, две недели показывать или четыре. */
function useBlockWidth() {
  const [node, ref] = useState<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    if (!node) return;
    setWidth(node.clientWidth);
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => setWidth(node.clientWidth));
    observer.observe(node);
    return () => observer.disconnect();
  }, [node]);
  return { ref, width };
}

export function MachineLoadGrid({ holidays, shift, days: given, week = 0, onWeekChange, refreshKey = "", site = "" }: {
  holidays: string[];
  shift?: ProductionShift | null;
  /** Дни доски, если их задаёт экран (доска мастера); без них — неделя `week` по ширине блока. */
  days?: string[];
  week?: number;
  /** Листать по неделе (без `days`). */
  onWeekChange?: (week: number) => void;
  /** Меняется, когда план перезагружен: сетка запрашивает занятость заново. */
  refreshKey?: string;
  site?: string;
}) {
  const { ref, width } = useBlockWidth();
  const workShift = shift && shift.weekdays ? shift : DEFAULT_SHIFT;
  const count = width >= WIDE_FROM ? LOAD_DAYS_WIDE : LOAD_DAYS;
  const own = useMemo(() => loadDays(week, shopNow(), count), [week, count]);
  const days = given?.length ? given : own;
  const from = days[0];
  const to = days[days.length - 1];
  const [data, setData] = useState<MachineLoad | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [open, setOpen] = useState<{ site: string; machine: string; day: string } | null>(null);
  const today = shopToday();

  useEffect(() => {
    let live = true;
    setError("");
    machineLoadApi.load(from, to)
      .then((result) => { if (live) setData(result); })
      .catch((reason) => { if (live) { setData(null); setError(failureText(reason, "Загрузка станков не получена")); } });
    return () => { live = false; };
  }, [from, to, refreshKey, attempt]);

  const period = `${formatDayMonth(from)}–${formatDayMonth(to)}`;
  const current = data && data.date_from === from && data.date_to === to ? data : null;
  const groups = current ? (current.sites ?? [
    { site: "ЦАР", machines: [] }, { site: "ЖУК", machines: [] }, { site: "", machines: current.machines ?? [] },
  ]).filter((group) => !site || group.site === site)
    .map((group) => ({ ...group, machines: group.machines.filter((row) => row.days.some((day) => days.includes(day.day) && day.busy_seconds > 0)) }))
    .filter((group) => group.machines.length > 0) : [];
  const rows = groups.flatMap((group) => group.machines);
  const weeks = Math.max(1, Math.round(days.length / 7));
  const detail = open ? groups.find((group) => group.site === open.site)?.machines.find((row) => row.machine === open.machine) : undefined;
  const warnings = (current?.warnings ?? []).map((warning) => current?.sites ? warning.replace(" — считаю, что он один", "") : warning);

  return <div className="pl" ref={ref}>
    {!given?.length && <div className="pl-head">
      <span className="pl-period" title={`Период загрузки станков ${period}`}><b>{periodWords(from, to)}</b> · {weeks} нед.</span>
      {onWeekChange && <div className="mb-week-nav">
        <button className="secondary small" onClick={() => onWeekChange(week - 1)}>← неделя</button>
        <button className="secondary small" onClick={() => onWeekChange(0)} disabled={week === 0}>Сегодня</button>
        <button className="secondary small" onClick={() => onWeekChange(week + 1)}>неделя →</button>
      </div>}
    </div>}
    {error ? <LoadFailure text={error} onRetry={() => setAttempt((count) => count + 1)} />
      : !current ? <div className="empty">Загрузка…</div>
      : <>
        {!rows.length && <div className="empty">За {period} станки не заняты.</div>}
        {groups.map((group) => <section key={group.site} aria-label={`Станки · ${group.site || "Площадка не указана"}`}>
          <div className="mb-head"><h3 style={{ margin: 0 }}>{group.site || "Площадка не указана"}</h3><span className="mb-count">{group.machines.length}</span></div>
          <table className={given?.length ? "mb-week machine-load" : "mb-week pl-table machine-load"}>
        <thead><tr>
          <th scope="col">Станок</th>
          {days.map((day) => {
            const working = workingDay(day, workShift, holidays);
            return <th key={day} scope="col" className={`${working ? "" : "off"}${day === today ? " today" : ""}`}
              title={`${weekdayOf(day)} ${formatDayMonth(day)}${day === today ? " · сегодня" : working ? "" : " · выходной"}`}><b>{formatDayMonth(day)}</b><span>{weekdayOf(day)}</span></th>;
          })}
        </tr></thead>
        <tbody>{group.machines.map((row) => {
          const total = row.days.reduce((sum, day) => sum + day.busy_seconds, 0);
          return <tr key={row.model_id ?? row.machine}>
            <th scope="row" title={row.label}><b>{machineName(row).title}</b>
              <small>{machineName(row).model ? `${machineName(row).model} · ` : ""}{row.units > 0 ? `${row.units} ед.${row.known ? "" : " · нет в БД.ОБ"}` : "Количество станков не указано"} · {total > 0 ? `${hoursOf(total)} ч за ${weeks} нед.` : "свободен"}</small></th>
            {days.map((day) => {
              const value = row.days.find((item) => item.day === day);
              if (!value) return <td key={day} className="mb-cell off"><span /></td>;
              const level = row.units > 0 ? machineLevel(value) : value.busy_seconds > 0 ? "unknown" : workingDay(day, workShift, holidays) ? "free" : "off";
              const picked = open?.site === group.site && open.machine === row.machine && open.day === day;
              const text = level === "off" || level === "free" ? "" : row.units > 0 ? percentText(value) : `${hoursOf(value.busy_seconds)} ч`;
              const title = dayTitle(row, value);
              return <td key={day} className={`mb-cell ${level}${day === today ? " today" : ""}${picked ? " picked" : ""}`}>
                {value.busy_seconds > 0
                  ? <button title={title} aria-label={`Загрузка ${row.machine} ${formatDayMonth(day)}`} aria-expanded={picked}
                    onClick={() => setOpen(picked ? null : { site: group.site, machine: row.machine, day })}>{text}</button>
                  : <span title={title}>{text}</span>}
              </td>;
            })}
          </tr>;
        })}</tbody>
      </table>
        </section>)}
      </>}
    {open && detail && <MachineDay row={detail} day={open.day} onClose={() => setOpen(null)} />}
    {rows.length > 0 && <MachineLegend />}
    {warnings.length > 0 && <div className="warning-inline machine-load-warnings" role="note">
      {warnings.slice(0, WARNINGS_SHOWN).join("\n")}{warnings.length > WARNINGS_SHOWN ? `\nи ещё ${warnings.length - WARNINGS_SHOWN}` : ""}
    </div>}
  </div>;
}

/** Окно дня станка (P11): работы дня строками. Сервер присылает только запланированную работу — выполненной здесь нет. */
function MachineDay({ row, day, onClose }: { row: MachineLoadRow; day: string; onClose: () => void }) {
  const value = row.days.find((item) => item.day === day);
  // Сутки цеха: от его полуночи до следующей (в день перевода часов — 23 или 25 часов).
  const lower = shopMidnight(day);
  const upper = shopMidnight(addDays(day, 1));
  const items = row.items.filter((item) => (parseServerTime(item.start)?.getTime() ?? NaN) < upper && (parseServerTime(item.finish)?.getTime() ?? NaN) > lower)
    .sort((a, b) => a.start.localeCompare(b.start));
  return <PageWindow size="table" label={`Что на станке: ${row.machine}, ${formatDayMonth(day)}`} dismissable close={onClose}>
    <section className="panel wl-window">
      <div className="wl-window-head">
        <h2>{row.label} · {weekdayOf(day)} {formatDayMonth(day)}</h2>
        {value && <span className={value.over ? "danger-text" : "muted"}>{row.units > 0 ? `${hoursOf(value.busy_seconds)} из ${hoursOf(value.capacity_seconds)} ч · ${row.units} ед.${value.peak > row.units ? ` · одновременно ${value.peak} работ` : ""}` : `${hoursOf(value.busy_seconds)} ч · Количество станков не указано`}</span>}
        <button type="button" className="td-x" aria-label="Закрыть день" title="Закрыть (Esc)" onClick={onClose}>×</button>
      </div>
      <div className="wl-window-scroll"><table className="grid pl-day">
        <thead><tr><th>Задание</th><th>Проект</th><th>КБ</th><th>Работа</th><th className="num">Время</th><th>Исполнители</th></tr></thead>
        <tbody>{items.map((item) => <tr key={`${item.operation_id}-${item.etk_position}-${item.start}`}>
          <td>{item.task_number}</td><td><b>{item.project}</b></td><td>{item.item.startsWith(item.project) ? item.item.slice(item.project.length) || item.item : item.item}</td>
          <td className="pl-day-op">{itemText(item)}</td><td className="num">{windowText(item.start, item.finish)}</td>
          <td>{item.operator_names.join(", ") || "—"}</td>
        </tr>)}</tbody>
      </table></div>
      <div className="wl-window-acts"><button type="button" className="primary" onClick={() => openPlace("production", items[0] ? { project: items[0].project } : {})}>Открыть «Ресурсное планирование»</button></div>
    </section>
  </PageWindow>;
}

function MachineLegend() {
  return <div className="mb-legend pl-legend" title="Процент — занятое время смены всех единиц станка из БД.ОБ">
    <span className="mb-cell free">&nbsp;</span> свободен
    <span className="mb-cell low">40</span> частично, до 85 %
    <span className="mb-cell full">95</span> занят
    <span className="mb-cell over">120</span> перегруз: больше 105 % или работ одновременно больше единиц
    <span className="mb-cell off">&nbsp;</span> выходной
  </div>;
}

/** Момент для сервера: часы цеха с поясом цеха «2026-10-17T10:00:00+02:00», какой бы пояс ни стоял на ПК. */
export const wallTime = (value: number) => toServerWall(value);

/** Предупреждение для ручной постановки: станки операции в этом окне уже заняты всеми единицами. Не запрещает. */
export function MachineWarning({ taskId, operationId, operatorId, quantity, start, finish }: {
  taskId: string;
  operationId: string;
  operatorId: string | null;
  quantity: number | null;
  start: number | null;
  finish: number | null;
}) {
  const [conflicts, setConflicts] = useState<MachineConflict[]>([]);
  const [refusal, setRefusal] = useState("");
  useEffect(() => {
    setRefusal("");
    if (start == null || finish == null || finish <= start) { setConflicts([]); return; }
    let live = true;
    machineLoadApi.check({ task_id: taskId, operation_id: operationId, operator_id: operatorId, quantity, start: wallTime(start), finish: wallTime(finish) })
      .then((result) => { if (live) setConflicts(Array.isArray(result?.conflicts) ? result.conflicts : []); })
      // Подсказка, не запрет: не получили ответ — назначение работает как раньше. Отказ 422 сервер объясняет сам
      // («Обновите страницу»): его слова — как есть, та же причина остановит и назначение.
      .catch((reason) => {
        if (!live) return;
        setConflicts([]);
        if (reason instanceof ApiError && reason.status === 422) setRefusal(reason.message);
      });
    return () => { live = false; };
  }, [taskId, operationId, operatorId, quantity, start, finish]);
  if (refusal) return <div className="warning-inline machine-warning" role="status">{refusal}</div>;
  if (!conflicts.length) return null;
  return <div className="warning-inline machine-warning" role="status">
    {conflicts.map((item) => <div key={`${item.machine}-${item.start}`}>{item.text}</div>)}
  </div>;
}
