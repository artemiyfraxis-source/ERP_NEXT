import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ApiError, failureText, type FulfillmentRequest } from "./api";
import { FulfillmentErrorText } from "./fulfillmentErrorText";
import { qty } from "./FulfillmentPick";
import { countLabel, formatDay, formatDayMonth } from "./format";
import { readShortage, type ShortageLine } from "./fulfillmentShortageApi";
import { restOf, shortageFit, shortageText, type ShortageRow, type ShortageTable } from "./fulfillmentShortageModel";

/* Таблица «чего не хватает» в колонке «Ждёт поставки»: деталь и «Всего» закреплены, проекты прокручиваются внутри блока.
   Телефон — список: деталь, «Всего» и проекты плашками. */

export interface ShortageState {
  /** null — ещё не знаем: идёт ответ, отказ или сервер списка не считает. */
  lines: ShortageLine[] | null;
  loading: boolean; error: string; retry: () => void;
}

/** Недостающее по набираемым заявкам; перечитывается с их версиями (`stamp`). Ответ на прежний вопрос отменяется, прежний
    список стоит до нового. Сервер без этого списка (404) — колонка как раньше. */
export function useShortage(enabled: boolean, stamp: string): ShortageState {
  const [lines, setLines] = useState<ShortageLine[] | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [uncounted, setUncounted] = useState(false);
  useEffect(() => {
    setError(""); setUncounted(false);
    if (!enabled) { setLines(null); return; }
    const controller = new AbortController();
    readShortage(controller.signal)
      .then((answer) => {
        if (controller.signal.aborted) return;
        if (Array.isArray(answer?.lines)) setLines(answer.lines);
        else { setLines(null); setError("Чего не хватает, не посчитано — обновите."); } // пустой ответ — не «всё есть на складе»
      })
      .catch((reason) => {
        if (controller.signal.aborted) return;
        setLines(null);
        if (reason instanceof ApiError && reason.status === 404) setUncounted(true);
        else setError(failureText(reason, "Не удалось посчитать, чего не хватает"));
      });
    return () => controller.abort();
  }, [enabled, stamp, attempt]);
  return { lines, loading: enabled && lines === null && !error && !uncounted, error, retry: () => setAttempt((value) => value + 1) };
}

/** «SMA-male Разъём SMA вилка под RG-316» одной строкой, полностью — в подсказке. В узкой таблице наименование обрезается, а
    цвет стоит в нём последним — поэтому там он сразу за артикулом. */
const Item = ({ row }: { row: ShortageRow }) => <span className="sh-item">
  {row.article && <><b>{row.article}</b>{row.colour && <span className="sh-colour"> {row.colour}</span>} </>}<span className="sh-name">{row.name}</span></span>;
const itemText = (row: ShortageRow) => [row.article, row.name].filter(Boolean).join(" · ");

export function Shortage({ table, phone, busy, filter, open }: {
  table: ShortageTable; phone: boolean; busy: boolean;
  /** Чем отобрана доска, словами: уходит в скопированный текст; «» — отбора нет. */
  filter: string;
  /** Окно набора заявки на этой строке. */
  open: (request: FulfillmentRequest, line: ShortageLine) => void;
}) {
  const [all, setAll] = useState(false);
  const [copied, setCopied] = useState<"" | "ok" | "no">("");
  const wrap = useRef<HTMLDivElement>(null);
  const [box, setBox] = useState(0);
  const [more, setMore] = useState(false);
  const { rows } = table;
  const folded = useMemo(() => shortageFit(box, table, false), [box, table]);
  const fit = useMemo(() => (all ? shortageFit(box, table, true) : folded), [box, table, all, folded]);
  const projects = table.projects.slice(0, fit.shown);
  const hidden = table.projects.slice(fit.shown);
  const foldable = folded.shown < table.projects.length;
  useLayoutEffect(() => {
    const element = wrap.current;
    if (!element) return;
    const measure = () => setBox(element.clientWidth);
    measure();
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    observer?.observe(element);
    return () => observer?.disconnect();
  }, [phone]);
  // Тень справа — пока за краем раскрытой таблицы есть проекты.
  useEffect(() => {
    const element = wrap.current;
    if (!element) return;
    const sync = () => setMore(element.scrollLeft + element.clientWidth < element.scrollWidth - 2);
    sync();
    element.addEventListener("scroll", sync, { passive: true });
    return () => element.removeEventListener("scroll", sync);
  }, [fit, table, phone]);
  useEffect(() => setCopied(""), [table]);
  async function copy() {
    try { await navigator.clipboard.writeText(shortageText(table, filter)); setCopied("ok"); } catch { setCopied("no"); }
  }
  // Кнопка, которую нажали («прочие»), уходит со столбцом — фокус остаётся на таблице.
  const expand = () => { setAll(true); wrap.current?.focus({ preventScroll: true }); };
  const go = (row: ShortageRow, key: string, title: string) => {
    const cell = row.cells.get(key);
    if (!cell) return null;
    return { quantity: qty(cell.quantity), run: () => open(cell.request, cell.line), label: `${title}: не хватает ${qty(cell.quantity)} ${row.unit}, ${itemText(row)} — открыть набор` };
  };
  const others = countLabel(hidden.length, ["проект", "проекта", "проектов"]);
  return <div className="sh">
    <div className="sh-head">
      <span><b>Не хватает: {countLabel(rows.length, ["позиция", "позиции", "позиций"])}</b><small>склад делится между проектами по сроку</small></span>
      <button type="button" className="secondary small" onClick={() => void copy()}>Копировать</button>
    </div>
    <div className="sh-copied" role="status">{copied === "ok" ? `Скопировано${filter ? " по отбору" : ""} — вставьте в сообщение или таблицу` : copied === "no" ? "Браузер не дал скопировать" : ""}</div>
    {phone
      ? <ul className="sh-list">{rows.map((row) => <li key={row.item}>
        <Item row={row} /><span className="sh-total">{qty(row.total)} {row.unit}</span>
        <div>{table.projects.map((project) => {
          const cell = go(row, project.key, project.title);
          return cell && <button key={project.key} type="button" className="sh-chip" disabled={busy} aria-label={cell.label} onClick={cell.run}><span>{project.title}</span> <b>{cell.quantity}</b></button>;
        })}</div></li>)}</ul>
      : <>
        <div className={`sh-frame${more ? " is-more" : ""}`}><div className={`sh-wrap${box > 0 && box <= 640 ? " is-narrow" : ""}`} ref={wrap} role="group" aria-label="Список недостающего" tabIndex={0}
          style={{ "--sh-item": `${fit.item}px`, "--sh-total": `${fit.total}px`, "--sh-col": `${fit.column}px` } as React.CSSProperties}>
          <table className="sh-table" aria-label="Чего не хватает набираемым КБ" style={all && box > 0 ? { width: Math.max(box, fit.item + fit.total + fit.column * projects.length) } : undefined}>
            <thead><tr><th scope="col" className="it">Позиция</th><th scope="col" className="all">Всего</th>
              {projects.map((project) => <th key={project.key} scope="col" title={`${project.title} · ${project.day ? `срок ${formatDay(project.day)}` : "срока нет"}`}><span className="sh-project">{project.title}</span>
                {project.day && <small className={project.tone === "late" ? "late" : undefined}>{formatDayMonth(project.day)}</small>}</th>)}
              {hidden.length > 0 && <th scope="col" className="rest" title={hidden.map((project) => project.title).join(", ")}><button type="button" className="sh-go" aria-label={`Прочие: ещё ${others} — показать столбцами`} onClick={expand}>прочие</button></th>}</tr></thead>
            <tbody>{rows.map((row) => <tr key={row.item} data-item={row.item}>
              <th scope="row" className={row.article ? "it" : "it is-name"} title={itemText(row)}><Item row={row} /></th>
              <td className="all">{qty(row.total)} <span className="sh-unit">{row.unit}</span></td>
              {projects.map((project) => {
                const cell = go(row, project.key, project.title);
                return cell ? <td key={project.key} className="p"><button type="button" className="sh-go" disabled={busy} aria-label={cell.label} title="Открыть набор на этой позиции" onClick={cell.run}>{cell.quantity}</button></td>
                  : <td key={project.key} className="none">—</td>;
              })}
              {hidden.length > 0 && (restOf(row, hidden) > 0
                ? <td className="p rest"><button type="button" className="sh-go" aria-label={`Прочие проекты: ${qty(restOf(row, hidden))} ${row.unit}, ${itemText(row)} — показать столбцами`} title="Показать остальные проекты столбцами" onClick={expand}>{qty(restOf(row, hidden))}</button></td>
                : <td className="none rest">—</td>)}</tr>)}</tbody>
          </table></div></div>
        {foldable && <button type="button" className="link-button sh-more" aria-expanded={all} onClick={() => setAll(!all)}>{all ? "Свернуть проекты" : `ещё ${others}`}</button>}
      </>}
  </div>;
}
