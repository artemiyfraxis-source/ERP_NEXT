import { useState } from "react";
import { EMPTY, formatNumber } from "./format";
import type { TransferChoice } from "./machineControlApi";
import { Ob019CountFix } from "./Ob019CountFix";

/** «1 Что режем» → «Очередь станка» (макет владельца 08.12.2026): строки групп резки из ЭТК на площадке станка —
 *  группа · проект, провод, длина, зачистка начала / конца, маркировка словами, «сделано X из N шт» с полосой.
 *  Выбор строки только показывает её значения ниже; на станок ничего не уходит до «Записать в станок». Выполненное задание
 *  («12 из 12») не выбирается — «сделано»; сервер такое задание тоже не записывает. */

const mm = (value: number) => formatNumber(value, { digits: 2, minDigits: 0 });
const whole = (text: string) => {
  const value = Number(String(text).replace(",", ".").replace(/\s/g, ""));
  return Number.isFinite(value) ? value : null;
};

/** «5 / 6,5 мм»; неизвестный размер — тире. Сервер отдаёт размер строкой («5», «6.5»), запятая тоже принимается. */
export function stripText(item: Pick<TransferChoice, "strip_front_mm" | "strip_back_mm">): string {
  const part = (value: string | number | null | undefined) => {
    if (value === null || value === undefined || String(value).trim() === "") return EMPTY;
    const size = whole(String(value));
    return size === null ? EMPTY : mm(size);
  };
  if (item.strip_front_mm === undefined && item.strip_back_mm === undefined) return EMPTY;
  return `${part(item.strip_front_mm)} / ${part(item.strip_back_mm)} мм`;
}

/** Маркировка из ЭТК словами: «без маркировки», «по краям «663K2 W…»», «по всей длине». */
export function markingText(item: Pick<TransferChoice, "marking_mode" | "marking_text">): string {
  const text = item.marking_text ? ` «${item.marking_text.length > 12 ? `${item.marking_text.slice(0, 11)}…` : item.marking_text}»` : "";
  if (item.marking_mode === "none") return "без маркировки";
  if (item.marking_mode === "edges") return `по краям${text}`;
  if (item.marking_mode === "full") return `по всей длине${text}`;
  return EMPTY;
}

/** «сделано N + ?» / «?» — в задании есть прогон с неизвестным счётом. */
function doneText(done: number | null, unknown: boolean | undefined): string {
  if (!unknown) return done === null ? EMPTY : formatNumber(done);
  return done ? `${formatNumber(done)} + ?` : "?";
}

export function lengthText(length: string): string {
  const value = whole(length);
  return value === null ? length : `${formatNumber(value, { digits: 2, minDigits: 0 })} мм`;
}

export function Ob019Queue({ choices, choice, onPick, disabled, only, inventory, canFix = false, onFixed }: {
  choices: TransferChoice[] | null; choice: string; onPick: (key: string) => void; disabled: boolean;
  /** «Исправить счёт» в ячейке «Сделано»: нужны станок, право записи и перечитывание очереди после исправления. */
  inventory?: string; canFix?: boolean; onFixed?: () => void;
  /** Идёт задание: показать только его строку (ключ выбора). */
  only?: string;
}) {
  const [fixing, setFixing] = useState("");
  if (choices === null) return <p className="machine-muted">Загрузка…</p>;
  const rows = only ? choices.filter((item) => item.key === only) : choices;
  if (!rows.length) return <p className="machine-muted">Нет открытых групп резки провода для этого станка</p>;
  const fixRow = fixing ? choices.find((item) => item.key === fixing) : undefined;
  return <div className="ob019-queue" role="radiogroup" aria-label="Очередь станка">
    <div className="qr h" aria-hidden="true">
      <span /><span>Группа резки · проект</span><span>Провод</span><span className="num">Длина</span><span className="num">Зачистка</span>
      <span>Маркировка</span><span className="num">Сделано</span>
    </div>
    {rows.map((item) => {
      const total = whole(item.quantity);
      const done = typeof item.done === "number" ? item.done : null;
      const share = done !== null && total ? Math.min(100, Math.round((done / total) * 100)) : 0;
      const on = item.key === choice;
      const finished = done !== null && total !== null && total > 0 && done >= total;
      const off = disabled || finished;
      return <label key={item.key} className={`qr${on ? " on" : ""}${off ? " is-disabled" : ""}`}>
        <input type="radio" name="ob019-queue" className="qr-radio" checked={on} disabled={off} onChange={() => { if (!off) onPick(item.key); }}
          // A checked radio fires no change: a click on the picked row is the way to retry its plan.
          onClick={() => { if (on && !off) onPick(item.key); }}
          aria-label={`${item.number} · ${item.project} · ${item.wire} · ${lengthText(item.length_mm)}${finished ? " · сделано" : ""}`} />
        <span className="t">{item.number} · {item.project}</span>
        <span>{item.wire}</span>
        <span className="num tnum">{lengthText(item.length_mm)}</span>
        <span className="num tnum">{stripText(item)}</span>
        <span className="machine-muted">{markingText(item)}</span>
        <span className="done">
          <span><b className="tnum">{doneText(done, item.done_unknown)}</b> <span className="machine-muted">из {item.quantity} шт</span>
            {finished && <span className="tone-ok"> · сделано</span>}</span>
          {!!item.done_unknown && <span className="machine-muted next">введите тираж вручную</span>}
          {!!item.frozen && item.frozen > 0 && <span className="machine-muted frozen"
            title={`Часть прогона без счёта станка — ${formatNumber(item.frozen)} шт зафиксировано`}>без счёта: {formatNumber(item.frozen)} шт</span>}
          {canFix && inventory && !only && !!item.operator_counts?.length && <button type="button" className="secondary small countfix-open"
            onClick={(event) => { event.preventDefault(); event.stopPropagation(); setFixing(item.key); }}>Исправить счёт</button>}
          <span className="qbar" role="progressbar" aria-label="Сделано по группе" aria-valuemin={0} aria-valuemax={total ?? 0} aria-valuenow={done ?? 0}>
            <i style={{ width: `${share}%` }} /></span>
        </span>
      </label>;
    })}
    {fixRow && inventory && <Ob019CountFix inventory={inventory} row={fixRow} close={() => setFixing("")} changed={() => onFixed?.()} />}
  </div>;
}
