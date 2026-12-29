import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, failureText, type FulfillmentRequest } from "./api";
import { FulfillmentErrorText } from "./fulfillmentErrorText";
import { qty } from "./FulfillmentPick";
import { countLabel, formatDay, formatDayMonth } from "./format";
import { readShortage, type ShortageLine } from "./fulfillmentShortageApi";
import { PROJECTS_SHOWN, shortageText, type ShortageRow, type ShortageTable } from "./fulfillmentShortageModel";

/* Таблица «чего не хватает» в колонке «Ждёт поставки»: деталь и «Всего» закреплены, проекты прокручиваются внутри блока.
   Телефон — список: деталь, «Всего» и проекты плашками. */

/** Столбец проекта не у́же номера «813К.4». */
const COLUMN = 54;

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
      .then((answer) => { if (!controller.signal.aborted) setLines(answer?.lines ?? []); })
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

/** «НВ-4 0,5 красный» — узкая таблица; шире — артикул и наименование (цвет в нём). Полностью — в подсказке. */
const Item = ({ row }: { row: ShortageRow }) => <span className="sh-item">
  {row.article && <b>{row.article}</b>}{row.article && row.colour && <span className="sh-colour"> {row.colour}</span>} <span className="sh-name">{row.name}</span></span>;
const itemText = (row: ShortageRow) => [row.article, row.name].filter(Boolean).join(" · ");

export function Shortage({ table, phone, busy, open }: {
  table: ShortageTable; phone: boolean; busy: boolean;
  /** Окно набора заявки на этой строке. */
  open: (request: FulfillmentRequest, line: ShortageLine) => void;
}) {
  const [all, setAll] = useState(false);
  const [copied, setCopied] = useState<"" | "ok" | "no">("");
  const wrap = useRef<HTMLDivElement>(null);
  const [more, setMore] = useState(false);
  const { rows } = table;
  const projects = useMemo(() => (all ? table.projects : table.projects.slice(0, PROJECTS_SHOWN)), [table, all]);
  const rest = table.projects.length - PROJECTS_SHOWN;
  // Проекты прокручиваются целыми столбцами: число прижато вправо, и край блока отрезал бы ему хвост — «260» читалось бы
  // как «26». Тень справа — пока за краем есть проекты.
  useEffect(() => {
    const box = wrap.current;
    if (!box) return;
    const fit = () => {
      const heads = box.querySelectorAll<HTMLElement>("thead th");
      const room = box.clientWidth - parseFloat(getComputedStyle(heads[0]).minWidth) - (heads[1]?.offsetWidth ?? 0);
      const count = Math.floor(room / COLUMN);
      box.style.setProperty("--sh-col", `${count > 0 && count < projects.length ? Math.floor((room / count) * 100) / 100 : COLUMN}px`);
    };
    const sync = () => setMore(box.scrollLeft + box.clientWidth < box.scrollWidth - 2);
    const measure = () => { fit(); sync(); };
    measure();
    box.addEventListener("scroll", sync, { passive: true });
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    observer?.observe(box);
    return () => { box.removeEventListener("scroll", sync); observer?.disconnect(); };
  }, [projects, rows, phone]);
  useEffect(() => setCopied(""), [table]);
  async function copy() {
    try { await navigator.clipboard.writeText(shortageText(table)); setCopied("ok"); } catch { setCopied("no"); }
  }
  const go = (row: ShortageRow, key: string, title: string) => {
    const cell = row.cells.get(key);
    if (!cell) return null;
    return { quantity: qty(cell.quantity), run: () => open(cell.request, cell.line), label: `${title}: не хватает ${qty(cell.quantity)} ${row.unit}, ${itemText(row)} — открыть набор` };
  };
  return <div className="sh">
    <div className="sh-head">
      <span><b>Не хватает: {countLabel(rows.length, ["позиция", "позиции", "позиций"])}</b><small>склад делится между проектами по сроку</small></span>
      <button type="button" className="secondary small" onClick={() => void copy()}>Копировать</button>
    </div>
    <div className="sh-copied" role="status">{copied === "ok" ? "Скопировано — вставьте в сообщение или таблицу" : copied === "no" ? "Браузер не дал скопировать" : ""}</div>
    {phone
      ? <ul className="sh-list">{rows.map((row) => <li key={row.item}>
        <Item row={row} /><span className="sh-total">{qty(row.total)} {row.unit}</span>
        <div>{table.projects.map((project) => {
          const cell = go(row, project.key, project.title);
          return cell && <button key={project.key} type="button" className="sh-chip" disabled={busy} aria-label={cell.label} onClick={cell.run}><span>{project.title}</span> <b>{cell.quantity}</b></button>;
        })}</div></li>)}</ul>
      : <>
        <div className={`sh-frame${more ? " is-more" : ""}`}><div className="sh-wrap" ref={wrap} role="group" aria-label="Таблица прокручивается" tabIndex={0}>
          <table className="sh-table" aria-label="Чего не хватает набираемым КБ">
            <thead><tr><th scope="col" className="it">Позиция</th><th scope="col" className="all">Всего</th>
              {projects.map((project) => <th key={project.key} scope="col" title={project.day ? `Срок ${formatDay(project.day)}` : "Срока нет"}>{project.title}
                {project.day && <small className={project.tone === "late" ? "late" : undefined}>{formatDayMonth(project.day)}</small>}</th>)}</tr></thead>
            <tbody>{rows.map((row) => <tr key={row.item} data-item={row.item}>
              <th scope="row" className={row.article ? "it" : "it is-name"} title={itemText(row)}><Item row={row} /></th>
              <td className="all">{qty(row.total)} <span className="sh-unit">{row.unit}</span></td>
              {projects.map((project) => {
                const cell = go(row, project.key, project.title);
                return cell ? <td key={project.key} className="p"><button type="button" className="sh-go" disabled={busy} aria-label={cell.label} title="Открыть набор на этой позиции" onClick={cell.run}>{cell.quantity}</button></td>
                  : <td key={project.key} className="none">—</td>;
              })}</tr>)}</tbody>
          </table></div></div>
        {rest > 0 && <button type="button" className="link-button sh-more" aria-expanded={all} onClick={() => setAll(!all)}>{all ? `Показать первые ${PROJECTS_SHOWN}` : `ещё ${countLabel(rest, ["проект", "проекта", "проектов"])}`}</button>}
      </>}
  </div>;
}
