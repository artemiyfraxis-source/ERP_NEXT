import { useEffect, useState } from "react";
import { failureText } from "./api";
import { EMPTY, formatNumber } from "./format";
import { formatServerMoment } from "./serverTime";
import { vnaBenchApi, type VnaHistoryRow } from "./vnaBenchApi";
import { LEGACY_BORDER, legacyBorderState } from "./vswrLegacyBorder";
import { isIncomplete } from "./vswrIncomplete";
import "./VnaJournal.css";

/* «Журнал замеров» карточки ВАЦ (ОТК-4): все замеры КСВН изделий этим прибором, новые сверху. Только чтение:
   изделие — заводской номер с этикетки (до печати — номер задания и позиция), КБ и проект — из задания,
   итог — вердикт и наибольший КСВН в полосе, контролёр — тот, кто снял замер. Своя сборка (без задания, 17.12.2026) —
   её заводской № по выбору человека (может не быть) и «Своя сборка» вместо КБ и проекта. */

const VERDICT: Record<Exclude<VnaHistoryRow["verdict"], "border">, { text: string; tone: string }> = {
  pass: { text: "годен", tone: "tone-ok" }, fail: { text: "не годен", tone: "tone-danger" },
  held: { text: "ждёт подтверждения контролёра", tone: "tone-warn" },
  not_assessed: { text: "норма не определена — решает контролёр", tone: "tone-warn" },
};
/** Строки одного изделия: КБ — по номеру изделия задания, своя сборка — по её замеру (прогону). */
const unitKey = (row: VnaHistoryRow) => row.kind === "adhoc" ? `adhoc:${row.run_id ?? row.id}` : row.serial_number;

/** Итог строки. Старый «на границе» (до 04.12.2026) — слова `vswrLegacyBorder` по состоянию серии, как на пульте и
 *  плитках. Строка журнала не несёт `repeat_of`, состояние — по строкам того же изделия в журнале: есть более поздняя
 *  попытка — история; перед ней уже был «на границе» — это перемер, ждёт решения контролёра; иначе — нужен новый замер. */
function rowVerdict(row: VnaHistoryRow, rows: VnaHistoryRow[]): { text: string; tone: string } {
  if (isIncomplete(row)) return { text: "неполный замер", tone: "tone-warn" };   // полоса не покрыта: не брак, нужен новый
  if (row.verdict !== "border") return VERDICT[row.verdict];
  const same = rows.filter((other) => unitKey(other) === unitKey(row) && other.id !== row.id);
  const repeat = same.some((other) => other.attempt < row.attempt && other.verdict === "border");
  const state = legacyBorderState({ verdict: "border", repeat_of: repeat ? "перемер" : null },
    !same.some((other) => other.attempt > row.attempt)) ?? "open";
  return { text: LEGACY_BORDER[state].word, tone: state === "closed" ? "muted-text" : "tone-warn" };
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
        <th scope="col">Результат</th><th scope="col" className="num">КСВН макс.</th><th scope="col" className="num">Норма</th><th scope="col">Контролёр</th></tr></thead>
      <tbody>{data.rows.map((row) => {
        const verdict = rowVerdict(row, data.rows);
        return <tr key={row.id}>
          <td className="num">{formatServerMoment(row.measured_at)}</td>
          <td>{row.kind === "adhoc" && !row.factory_number ? <span className="machine-muted">без номера</span>
            : <span className="vna-journal-number">{row.factory_number ?? `${row.task_number} · № ${row.position}`}</span>}
            {row.attempt > 1 && <span className="machine-muted"> · попытка {row.attempt}</span>}
            {/* Причина повторного измерения (СТО ФРАК-002 п. 12.4.1, 0258) — с записью замера. */}
            {row.remeasure_reason?.trim() && <span className="machine-muted vna-journal-reason" title={row.remeasure_reason}>
              {" "}· повторно: {row.remeasure_reason}</span>}</td>
          <td>{row.kind === "adhoc" ? "Своя сборка" : [row.item, row.project].filter(Boolean).join(" · ") || EMPTY}<span className="machine-muted"> · {row.product}</span>
            {row.adapter_note && <span className="tone-warn"> · {row.adapter_note}</span>}</td>
          <td className={verdict.tone}>{verdict.text}</td>
          <td className="num">{formatNumber(row.max_vswr, { digits: 3, minDigits: 3 })}<span className="machine-muted"> на {formatNumber(row.max_vswr_mhz, { digits: 0 })} МГц</span></td>
          {/* По какой норме судили: у одного изделия рядом «1,597 годен» и «1,564 не годен» — нормы были разные. */}
          <td className="num">{row.norm_vswr_max == null ? EMPTY : `≤ ${formatNumber(row.norm_vswr_max, { digits: 3, minDigits: 2 })}`}</td>
          <td>{row.operator || EMPTY}</td>
        </tr>;
      })}</tbody>
    </table></div>}
  </section>;
}
