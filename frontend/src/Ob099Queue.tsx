import { Fragment, type ReactNode } from "react";
import { sectionWithUnit, wiresTogether } from "./crimpContact";
import { EMPTY, formatDayMonth, formatNumber } from "./format";
import type { MachineQueueCrimp, MachineQueueRow } from "./machineQueueApi";
import type { Ob099Live, UnitSetup } from "./machinesApi";

/** «Что обжимаем» карточки пресса ОБ.099.1 (макет владельца 08.12.2026): очередь пресса — шаги опрессовки из ЭТК
 *  запущенных заданий (`GET /api/production/machine-queue`), задания наладки без такой строки, операция из инструкции и
 *  «Без задания». Выбор строки только говорит, под какую операцию подтверждается наладка; в пресс ничего не уходит. */

export type OpenTask = UnitSetup["open_tasks"][number];

export interface PressOption {
  /** `task:<id>` — задание наладки (с строкой очереди или без) · `row:<key>` — строка очереди без задания наладки ·
   *  `instruction` — операция из инструкции · `manual` — без задания. */
  value: string;
  kind: "task" | "row" | "instruction" | "manual";
  title: string;
  plan: string;
  detail: ReactNode;
  /** Сделано по ERP / план; null — не считается. */
  done: number | null;
  total: number | null;
  row?: MachineQueueRow;
  task?: OpenTask;
}

const distinct = (values: (string | null | undefined)[]) => [...new Set(values.map((value) => (value ?? "").trim()).filter(Boolean))];

const count = (text: string | undefined) => {
  const value = Number(String(text ?? "").replace(/\s/g, "").replace(",", "."));
  return Number.isFinite(value) && String(text ?? "").trim() !== "" ? value : null;
};

/** «ПуГВ 0,5 мм²»: провод и сечение записи обжима; сечение, уже стоящее в названии, не повторяется. */
function wireOf(item: MachineQueueCrimp): string {
  const wire = (item.wire ?? "").trim(), section = (item.section ?? "").trim();
  if (!section) return wire;
  return wiresTogether(wire, section) || (wire.includes(section) ? wire : `${wire ? `${wire} ` : ""}${sectionWithUnit(section)}`);
}

export function crimpFacts(crimp: MachineQueueCrimp[] | undefined) {
  const items = crimp ?? [];
  return {
    terminal: distinct(items.map((item) => item.terminal)).join(", "),
    wire: distinct(items.map(wireOf)).join(", "),
    applicator: distinct(items.map((item) => item.applicator)).join(", "),
  };
}

/** Имя для сравнения: без пробелов и разделителей, кириллическая «А» = латинская «A» (коды аппликаторов БД.ТЕР). */
export const plainKey = (text: string) => [...text.toUpperCase()].map((char) => LATIN[char] ?? char).join("").replace(/[\s_\-–.]/g, "");

/** Кириллица, похожая на латиницу (А В Е К М Н О Р С Т Х), — одна таблица с сервером (`press_setup_check._LATIN`). */
const LATIN: Record<string, string> = Object.fromEntries([..."АВЕКМНОРСТХ"].map((char, index) => [char, "ABEKMHOPCTX"[index]]));

/** Код аппликатора: виды БД.ТЕР — M / A / S, вида C нет, поэтому набранная кириллицей «С» — это S (как на сервере). */
export const applicatorKey = (text: string) => plainKey(text).replace(/C/g, "S");
export const applicatorCodes = (text: string) => new Set(text.split(/[/,;]/).map(applicatorKey).filter(Boolean));

/** Коды из списка ЭТК: «S5/M5/A2», «A1, A2», «A1; A2» → ключи; подходит ЛЮБОЙ (у контакта серии — все аппликаторы
 *  серии, правило владельца). Тот же разбор, что у сервера (`press_setup_check._codes`). */
export const nameCodes = (text: string) => new Set(text.split(/[/,;]/).map(plainKey).filter(Boolean));

/** Ключ строки очереди = источник задания наладки: задание · операция · позиция ЭТК. */
export const rowKeyOf = (source: { task_id: string; operation_id: string; etk_position: number }) =>
  `${source.task_id}:${source.operation_id}:${source.etk_position}`;

function rowOption(row: MachineQueueRow, task: OpenTask | undefined, pressApplicator: string): PressOption {
  const facts = crimpFacts(row.crimp);
  const swap = Boolean(facts.applicator && pressApplicator
    && !applicatorCodes(facts.applicator).has(applicatorKey(pressApplicator)));
  const parts: ReactNode[] = [];
  if (facts.terminal) parts.push(<Fragment key="t">клемма <b>{facts.terminal}</b></Fragment>);
  if (facts.wire) parts.push(<Fragment key="w">провод <b>{facts.wire}</b></Fragment>);
  if (facts.applicator) parts.push(<Fragment key="a">аппликатор <b>{facts.applicator}</b></Fragment>);
  if (swap) parts.push(<span key="s" className="ob099-warn">другой аппликатор — смена</span>);
  if (task && !task.can_confirm) parts.push(<span key="o" className="ob099-warn">наладка назначена другому наладчику</span>);
  parts.push(<Fragment key="e">ЭТК {row.etk_position ?? EMPTY}</Fragment>);
  return {
    value: task ? `task:${task.id}` : `row:${row.key}`, kind: task ? "task" : "row",
    title: [row.task_number, row.project, row.item].filter(Boolean).join(" · "),
    plan: row.planned_start ? `план ${formatDayMonth(row.planned_start)}` : "",
    detail: parts.map((part, index) => <Fragment key={index}>{index > 0 && " · "}{part}</Fragment>),
    done: count(row.done), total: count(row.planned), row, task,
  };
}

/** Варианты «Что обжимаем»: строки очереди (с заданием наладки, если оно есть), задания наладки без строки,
 *  операция из инструкции, «Без задания». */
export function pressOptions({ rows, tasks, live, fresh, instruction }: {
  rows: MachineQueueRow[]; tasks: OpenTask[]; live: Ob099Live | null; fresh: boolean; instruction?: { position: number } | null;
}): PressOption[] {
  const pressApplicator = fresh ? live?.job.applicator ?? "" : "";
  const byKey = new Map(tasks.filter((item) => item.source).map((item) => [rowKeyOf(item.source!), item]));
  const options = rows.map((row) => rowOption(row, byKey.get(row.key), pressApplicator));
  const used = new Set(options.map((option) => option.task?.id));
  for (const task of tasks) {
    if (used.has(task.id)) continue;
    options.push({
      value: `task:${task.id}`, kind: "task", title: task.operation, plan: task.planned_start ? `план ${formatDayMonth(task.planned_start)}` : "",
      detail: `${task.status} · ${task.can_confirm ? "ждёт наладки" : "назначено другому наладчику"}`, done: null, total: null, task,
    });
  }
  if (instruction) {
    options.push({ value: "instruction", kind: "instruction", title: `Операция ЭТК ${instruction.position} · из инструкции`, plan: "",
      detail: "без задания наладки, нужна причина", done: null, total: null });
  }
  options.push({ value: "manual", kind: "manual", title: "Без задания", plan: "",
    detail: "наладка не по ЭТК, нужна причина — клемма, провод и аппликатор вручную", done: null, total: null });
  return options;
}

export function Ob099Queue({ options, choice, onPick, disabled, plc, reasonField, empty = "" }: {
  options: PressOption[]; choice: string; onPick: (value: string) => void; disabled: boolean;
  /** Счётчик партии самого пресса: показывается у выбранной строки, когда его «задано» равно плану строки. */
  plc?: { set: number | null; done: number | null } | null;
  /** Поле «Причина» — под выбранной строкой «Без задания» / операцией без задания наладки. */
  reasonField?: ReactNode;
  /** Строка очереди пуста: что сказать над «Без задания». */
  empty?: string;
}) {
  return <div className="ob099-jobs" role="radiogroup" aria-label="Что обжимаем">
    {empty && <div className="ob099-empty">{empty}</div>}
    {options.map((option) => {
      const on = option.value === choice;
      const share = option.done !== null && option.total ? Math.min(100, Math.round((option.done / option.total) * 100)) : 0;
      const byPlc = on && option.total !== null && plc && plc.set !== null && plc.set === option.total && plc.done !== null;
      return <Fragment key={option.value}>
        <label className={`ob099-job${on ? " on" : ""}${option.kind === "manual" ? " manual" : ""}`}>
          <input type="radio" name="ob099-queue" className="qr-radio" checked={on} disabled={disabled} onChange={() => onPick(option.value)} />
          <span className="ob099-job-text">
            <span className="t">{option.title}{option.plan && <span className="plan">{option.plan}</span>}</span>
            <span className="d">{option.detail}</span>
          </span>
          {option.total !== null && <span className="ob099-job-left">
            <span><b className="tnum">{formatNumber(option.done ?? 0)} из {formatNumber(option.total)}</b> <span className="machine-muted">шт</span></span>
            <span className="qbar" role="progressbar" aria-label="Сделано по строке" aria-valuemin={0} aria-valuemax={option.total} aria-valuenow={option.done ?? 0}>
              <i style={{ width: `${share}%` }} /></span>
            {byPlc && <span className="plc machine-muted">по счётчику пресса {formatNumber(plc!.done!)} из {formatNumber(plc!.set!)}</span>}
          </span>}
        </label>
        {on && reasonField}
      </Fragment>;
    })}
  </div>;
}
