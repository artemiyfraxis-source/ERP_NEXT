import { useEffect, useState } from "react";
import { failureText } from "./api";
import { EMPTY, formatNumber } from "./format";
import { vnaBenchApi, type VnaHistoryRow } from "./vnaBenchApi";
import { LEGACY_BORDER, legacyBorderState } from "./vswrLegacyBorder";
import "./VnaJournal.css";

/* «Журнал замеров» карточки ВАЦ (ОТК-4): все замеры КСВН изделий этим прибором, новые сверху. Только чтение:
   изделие — заводской номер с этикетки (до печати — номер задания и позиция), КБ и проект — из задания,
   итог — вердикт и наибольший КСВН в полосе, контролёр — тот, кто снял замер. */

const VERDICT: Record<Exclude<VnaHistoryRow["verdict"], "border">, { text: string; tone: string }> = {
  pass: { text: "годен", tone: "tone-ok" }, fail: { text: "не годен", tone: "tone-danger" },
  held: { text: "ждёт подтверждения контролёра", tone: "tone-warn" },
};

/** Итог строки. Старый «на границе» (до 04.12.2026) — слова `vswrLegacyBorder` по состоянию серии, как на пульте и
 *  плитках. Строка журнала не несёт `repeat_of`, состояние — по строкам того же изделия в журнале: есть более поздняя
 *  попытка — история; перед ней уже был «на границе» — это перемер, ждёт решения контролёра; иначе — нужен новый замер. */
function rowVerdict(row: VnaHistoryRow, rows: VnaHistoryRow[]): { text: string; tone: string } {
  if (row.verdict !== "border") return VERDICT[row.verdict];
  const same = rows.filter((other) => other.serial_number === row.serial_number && other.id !== row.id);
  const repeat = same.some((other) => other.attempt < row.attempt && other.verdict === "border");
  const state = legacyBorderState({ verdict: "border", repeat_of: repeat ? "перемер" : null },
    !same.some((other) => other.attempt > row.attempt)) ?? "open";
  return { text: LEGACY_BORDER[state].word, tone: state === "closed" ? "muted-text" : "tone-warn" };
}

/** Момент замера по Москве (сервер отдаёт UTC): «27.11 12:10». */
export function moscowMoment(value: string): string {
  const moment = new Date(value);
  if (Number.isNaN(moment.getTime())) return value;
  const parts = Object.fromEntries(new Intl.DateTimeFormat("ru-RU", { timeZone: "Europe/Moscow", day: "2-digit", month: "2-digit",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).formatToParts(moment).map((part) => [part.type, part.value]));
  return `${parts.day}.${parts.month} ${parts.hour}:${parts.minute}`;
}

export function VnaJournal() {
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [data, setData] = useState<{ rows: VnaHistoryRow[]; truncated: boolean } | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (from && to && from > to) { setError("Дата «с» позже даты «по»"); return; }
    let live = true;
    setError("");
    vnaBenchApi.history({ from, to }).then((answer) => { if (live) setData(answer); })
      .catch((reason) => { if (live) setError(failureText(reason, "Не удалось загрузить журнал замеров")); });
    return () => { live = false; };
  }, [from, to]);

  return <section className="vna-journal" aria-label="Журнал замеров">
    <div className="vna-journal-filter">
      <label>с<input type="date" aria-label="Замеры с даты" value={from} max={to || undefined} onChange={(event) => setFrom(event.target.value)} /></label>
      <label>по<input type="date" aria-label="Замеры по дату" value={to} min={from || undefined} onChange={(event) => setTo(event.target.value)} /></label>
      {(from || to) && <button type="button" className="secondary small" onClick={() => { setFrom(""); setTo(""); }}>Все даты</button>}
      {data && <span className="machine-muted">{data.rows.length} {data.truncated ? "последних замеров" : "замеров"}</span>}
    </div>
    {error && <p className="error-banner" role="alert">{error}</p>}
    {!data && !error && <p className="empty" role="status">Загрузка…</p>}
    {data && !data.rows.length && <p className="empty">{from || to ? "За этот период замеров нет" : "Этим прибором замеров изделий ещё не снято"}</p>}
    {data && data.rows.length > 0 && <div className="table-wrap"><table className="grid vna-journal-table" aria-label="Замеры прибора">
      <thead><tr><th scope="col">Дата</th><th scope="col">Изделие / заводской номер</th><th scope="col">КБ / проект</th>
        <th scope="col">Результат</th><th scope="col" className="num">КСВН макс.</th><th scope="col">Контролёр</th></tr></thead>
      <tbody>{data.rows.map((row) => {
        const verdict = rowVerdict(row, data.rows);
        return <tr key={row.id}>
          <td className="num">{moscowMoment(row.measured_at)}</td>
          <td><span className="vna-journal-number">{row.factory_number ?? `${row.task_number} · № ${row.position}`}</span>
            {row.attempt > 1 && <span className="machine-muted"> · попытка {row.attempt}</span>}
            {/* Причина повторного измерения (СТО ФРАК-002 п. 12.4.1, 0258) — с записью замера. */}
            {row.remeasure_reason?.trim() && <span className="machine-muted vna-journal-reason" title={row.remeasure_reason}>
              {" "}· повторно: {row.remeasure_reason}</span>}</td>
          <td>{[row.item, row.project].filter(Boolean).join(" · ") || EMPTY}<span className="machine-muted"> · {row.product}</span></td>
          <td className={verdict.tone}>{verdict.text}</td>
          <td className="num">{formatNumber(row.max_vswr, { digits: 2, minDigits: 2 })}<span className="machine-muted"> на {formatNumber(row.max_vswr_mhz, { digits: 0 })} МГц</span></td>
          <td>{row.operator || EMPTY}</td>
        </tr>;
      })}</tbody>
    </table></div>}
  </section>;
}
