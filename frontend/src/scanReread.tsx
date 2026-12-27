/* «Прочитать заново»: a stored УПД scan that was not read, or read badly, is read once more — nobody uploads the same
   file again. Shared by «Склад → Поставка» and «Принять по УПД». */
import "./scanReread.css";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api, ApiError, failureText, type WarehouseReceiptScan, type WarehouseScanJob } from "./api";
import { formatDate, plural } from "./format";
import { PageWindow } from "./PageWindow";
import { HandKey } from "./VnaHandKey";

/** A reading with what the server may add to it; an older answer has none of the three. */
export type ReadScan = WarehouseReceiptScan & {
  /** the reading is not whole: what stopped it, in Russian */
  failure?: { reason?: string; causes?: Array<{ reason?: string }> } | null;
  /** the delivery of the scan is being accepted or is closed: the reading was not stored in it */
  settled?: boolean;
  /** «Прочитать заново»: which of the two readings stayed, and their row counts */
  reread?: { shown: "old" | "new"; rows: number; rows_before: number } | null;
  /** a sheet of the document is no УПД: the reading is what it would be, but it is not laid by itself. `marks` — [the row in
   *  `lines`, the sheet it stands on] */
  foreign?: { words: string; marks: Array<[number, string]> } | null;
};

/** «1 строка»; `whom` — «заменить 1 строку». */
export const rowsWord = (count: number, whom = false) => `${count} ${plural(count, [whom ? "строку" : "строка", "строки", "строк"])}`;

type MarkedLine = WarehouseReceiptScan["lines"][number] & { sheet?: string };
export const markedLines = (answer: ReadScan): MarkedLine[] => answer.lines ?? [];
/** «с листа 2 «счёт.pdf», не УПД» */
export const fromSheet = (sheet: string) => `${sheet.replace(/^лист /, "с листа ")}, не УПД`;

/** The whole of such a reading, as a person agreed to lay it: every row that would have been laid, the ones of the sheet that is
 *  no УПД marked — he takes them out before «Принять» — and the words stay with the delivery. */
export function wholeReading(answer: ReadScan): ReadScan {
  if (!answer.foreign) return answer;
  const { words, marks } = answer.foreign;
  const lines = markedLines(answer);
  const some = marks.length > 0 && marks.length < lines.length; // all of them — the words say it once
  const sheets = new Map(some ? marks : []);
  return { ...answer, foreign: null, lines: lines.map((line, index) => (sheets.has(index) ? { ...line, sheet: sheets.get(index) } : line)),
    remark: [answer.remark, `${words}: ${some ? "чужие строки помечены, лишние уберите; " : ""}проверьте № и поставщика`].filter(Boolean).join(". ") };
}

/** What «Внести всё» would lay: rows, or at least a header; "" — nothing. */
export function offerOf(answer: ReadScan): string {
  const rows = answer.lines?.length ?? 0;
  if (rows) return `Внести всё (${rowsWord(rows)})`;
  return Object.values(answer.recognised ?? {}).some(Boolean) ? "Внести шапку" : "";
}

const POLL_MS = 1500;
/** As the wait for a first reading: a model reads a page in 8–100 s, its fallback longer. */
const WAIT_MS = 240_000;

/** Jobs nobody has answered yet, by scan link: the server may be finishing one, and it is asked before a new paid
 *  reading. Kept outside the windows, so a closed and reopened one still knows. */
const unanswered = new Map<string, string>();
export function keepUnanswered(job: Pick<WarehouseScanJob, "id" | "status" | "result" | "scan_file">) {
  if (job.scan_file && !job.result && job.status !== "failed") unanswered.set(job.scan_file, job.id);
}
export const forgetUnanswered = () => unanswered.clear();

/** WHY a reading is not whole, for the storekeeper; "" — it is (or nothing says otherwise). */
export function scanTrouble(answer: ReadScan): string {
  if (answer.settled) return "";
  const reason = answer.failure?.reason || [...new Set((answer.failure?.causes ?? []).map((cause) => cause.reason).filter(Boolean))].join("; ");
  const rows = answer.lines?.length ?? 0;
  if (!reason && rows && answer.reread?.shown !== "old") return "";
  const note = (answer.note ?? "").trim().replace(/\.$/, "");
  if (answer.reread?.shown === "old" && note) return note; // the server starts it with why the new one is not better
  if (!note) return reason ? `${rows ? "Прочитано не всё" : "Скан не прочитан"}: ${reason}` : "";
  return reason && !note.toLocaleLowerCase("ru").includes(reason.toLocaleLowerCase("ru")) ? `${note}. Причина: ${reason}` : note;
}

/** What came of «Прочитать заново»; `earlier` — the answer of the reading that was still unanswered; `before` — how many
 *  rows the table has, for an answer that does not say (a document glued with the sheet read again). */
export function rereadResult(answer: ReadScan, earlier: boolean, before?: number): { text: string; tone: "ok" | "warn" } {
  if (answer.settled) return { text: "Поставка уже принимается — чтение в неё не записано", tone: "warn" };
  const read = answer.reread;
  if (read?.shown === "old") return { text: `Новое чтение не лучше прежнего — оставлено прежнее: ${rowsWord(read.rows_before)}`, tone: "warn" };
  if (read) return { text: `Прочитано заново: ${rowsWord(read.rows)} (было ${read.rows_before})`, tone: "ok" };
  return { text: `${earlier ? "Дочитано прежнее чтение" : "Прочитано заново"}: ${rowsWord(answer.lines?.length ?? 0)}${earlier || before === undefined ? "" : ` (было ${before})`}`, tone: "ok" };
}

const kept = (answer: ReadScan) => answer.reread?.shown === "old";

/** The one question before a reading takes the place of rows nobody touched; the focus is on leaving them. */
export function ReplaceQuestion({ count, answer, text, also, onKeep, onReplace }: {
  count: number; answer: ReadScan; text: string; also: string; onKeep: () => void; onReplace: () => void;
}) {
  return <PageWindow label="Заменить строки?" size="confirm" close={onKeep} initialFocus="[data-keep]">
    <div className="panel wr-ask">
      <h2>Заменить {rowsWord(count, true)} {kept(answer) ? "сохранённым" : "новым"} чтением ({rowsWord(answer.lines?.length ?? 0)})?</h2>
      <p>{text}. Строки на экране никто не менял: все они уйдут, вместо них лягут прочитанные. {also}</p>
      <div className="wr-ask-actions">
        <button type="button" className="secondary" data-keep="" onClick={onKeep}>Оставить как есть</button>
        <button type="button" className="primary" onClick={onReplace}>Заменить {rowsWord(count, true)}</button>
      </div>
    </div>
  </PageWindow>;
}

/** The new reading beside a table it did not change: the person compares and types by hand. `ending` — what became of
 *  the rows, when it is not «Строки не изменены». A document with a sheet that is no УПД — a question instead: nothing of it
 *  is laid; `onPlace` — it may be, by a press (absent — here it may not). */
export function NewReading({ answer, text, ending, onPlace }: { answer: ReadScan; text: string; ending?: string; onPlace?: () => void }) {
  const { foreign } = answer;
  // the rows of the sheet in question first: they are what is asked about
  const rows = [...markedLines(wholeReading(answer))].sort((one, other) => Number(Boolean(other.sheet)) - Number(Boolean(one.sheet)));
  const marked = rows.filter((row) => row.sheet).length;
  // the box shows only the first rows of a long reading: how many are below is said in words
  const box = useRef<HTMLDivElement>(null);
  const [scroll, setScroll] = useState({ needed: false, below: 0 });
  function measure() {
    const list = box.current;
    if (!list) return;
    const bottom = list.scrollTop + list.clientHeight;
    const below = [...list.querySelectorAll<HTMLElement>("tbody tr")].filter((row) => row.offsetTop + row.offsetHeight / 2 > bottom).length;
    setScroll({ needed: list.scrollHeight > list.clientHeight + 1, below });
  }
  useLayoutEffect(() => {
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [answer]);
  const { supplier, upd_number, upd_date, invoice_number, invoice_date } = answer.recognised ?? {};
  const dated = (what: string, number?: string, date?: string) => (number ? `${what} № ${number}${date ? ` от ${formatDate(date)}` : ""}` : "");
  const head = [supplier, dated("УПД", upd_number, upd_date), dated("счёт", invoice_number, invoice_date)].filter(Boolean).join(" · ");
  return <div className="wr-reading">
    {foreign ? <>
      <p className="warning-inline wr-expected" role="status">{foreign.words}. Из этого чтения ничего не внесено{ending ? `. ${ending}` : ""}</p>
      {onPlace && <p className="wr-scan-status wr-reading-place"><HandKey className="secondary small" disabled={false} onPress={onPlace}>{offerOf(answer)}</HandKey>
        {marked > 0 && " чужие строки будут помечены — лишние уберите до «Принять»"}</p>}
    </> : <p className="wr-scan-status" role="status">{text}. {ending ?? `Строки не изменены${rows.length ? ` — сверьте с ${kept(answer) ? "сохранённым" : "новым"} чтением` : ""}`}</p>}
    {rows.length > 0 && <details open onToggle={measure}>
      <summary>{foreign ? "Прочитано" : kept(answer) ? "Сохранённое чтение" : "Новое чтение"} · {rowsWord(rows.length)}{marked > 0 && `, из них не УПД — ${marked}`}{head && <span className="wr-reading-head"> · {head}</span>}</summary>
      <div ref={box} className="wr-reading-scroll" role="region" aria-label="Новое чтение" tabIndex={0} onScroll={measure}>
        <table>
          <thead><tr><th>Наименование</th><th>Артикул</th><th className="num">Кол-во</th><th>Ед.</th></tr></thead>
          <tbody>{rows.map((row, index) => <tr key={index}>
            <td title={row.upd_name && row.upd_name !== row.name ? `По УПД: ${row.upd_name}` : undefined}>{row.name || row.upd_name || "—"}{row.sheet && <span className="wr-status-warn"> · {fromSheet(row.sheet)}</span>}</td>
            <td className="code">{row.article || "—"}</td>
            <td className="num">{row.quantity || "не прочитано"}{row.check && row.quantity ? <span className="wr-status-warn"> · проверьте</span> : null}</td>
            <td>{row.unit}</td>
          </tr>)}</tbody>
        </table>
      </div>
      {scroll.needed && <p className="wr-scan-status wr-reading-more">{scroll.below ? `Ниже ещё ${rowsWord(scroll.below)} — прокрутите список` : "Показаны последние строки"}</p>}
    </details>}
  </div>;
}

const rowPrints = (lines: WarehouseReceiptScan["lines"] | undefined) =>
  (lines ?? []).map((line) => [line.upd_name || line.name, line.article, line.quantity, line.unit, line.check ?? ""]);
export const rowsPrint = (lines: WarehouseReceiptScan["lines"] | undefined) => JSON.stringify(rowPrints(lines));
/** Two answers with the same print fill a form the same way. */
export const readingPrint = (answer: WarehouseReceiptScan) => JSON.stringify([answer.recognised, rowPrints(answer.lines)]);

export interface RereadNotice { file: string; text: string; tone: "ok" | "warn" | "bad" }

/** One «Прочитать заново» at a time. `read` answers with the reading, or null: refused, timed out (the notice says
 *  why), or no longer waited for — `stop`, a closed window: then nothing more is asked and nothing is applied. `route` —
 *  under the right the person enters the delivery with. */
export function useScanReread(scanJob: (id: string) => Promise<WarehouseScanJob>, route = "/api/stock/receipts/scan-reread") {
  const [running, setRunning] = useState<{ file: string; since: number } | null>(null);
  const [notice, setNotice] = useState<RereadNotice | null>(null);
  const run = useRef(0);
  const busy = useRef(false);
  useEffect(() => () => { run.current += 1; }, []);

  function stop() {
    run.current += 1;
    busy.current = false;
    setRunning(null);
    setNotice(null);
  }

  async function read(file: string): Promise<{ answer: ReadScan; earlier: boolean } | null> {
    if (busy.current) return null;
    busy.current = true;
    const mine = ++run.current;
    const alive = () => run.current === mine;
    setRunning({ file, since: Date.now() });
    setNotice(null);
    try {
      let job: WarehouseScanJob | null = null;
      const before = unanswered.get(file);
      if (before) {
        try {
          job = await scanJob(before);
        } catch (reason) {
          if (!(reason instanceof ApiError && reason.status === 404)) throw reason; // 404 — gone or another person's
        }
        if (!alive()) return null;
        if (!job || job.status === "failed") { unanswered.delete(file); job = null; }
      }
      const earlier = job !== null;
      if (!job) {
        job = await api<WarehouseScanJob>(route, { method: "POST", body: JSON.stringify({ file }) });
        keepUnanswered({ ...job, scan_file: file });
        if (!alive()) return null;
      }
      const deadline = Date.now() + WAIT_MS;
      for (;;) {
        if (job.result) { unanswered.delete(file); return { answer: job.result as ReadScan, earlier }; }
        if (job.status === "failed") { unanswered.delete(file); throw new Error(job.error || "Не удалось прочитать скан заново"); }
        if (Date.now() >= deadline) throw new Error("Ответа нет 4 минуты. «Прочитать заново» сначала проверит, не дочитал ли сервер");
        await new Promise((resolve) => window.setTimeout(resolve, POLL_MS));
        if (!alive()) return null;
        job = await scanJob(job.id);
        if (!alive()) return null;
      }
    } catch (reason) {
      if (alive()) {
        setNotice({ file, tone: "bad", text: reason instanceof ApiError && reason.status === 409
          ? "Этот скан уже читается — подождите минуту и нажмите «Прочитать заново»"
          : failureText(reason, "Не удалось прочитать скан заново") });
      }
      return null;
    } finally {
      if (alive()) { busy.current = false; setRunning(null); }
    }
  }

  return { running, notice, say: setNotice, read, stop };
}

function Elapsed({ since }: { since: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const seconds = Math.max(0, Math.floor((now - since) / 1000));
  return <span className="tabular" aria-hidden="true"> · прошло {Math.floor(seconds / 60)}:{String(seconds % 60).padStart(2, "0")}</span>;
}

/** Under the scan it belongs to: why it is not whole, the wait, what came of it. `others` — this person has no button:
 *  who reads again. `said` false — what came of it stands with the new reading (`NewReading`). */
export function ScanReadingLines({ reread, file, trouble, others, said = true }: {
  reread: ReturnType<typeof useScanReread>; file: string; trouble: string; others: boolean; said?: boolean;
}) {
  const { running, notice, stop } = reread;
  const shown = said && notice && notice.file === file ? notice : null;
  return <>
    {running && <p className="wr-scan-status" role="status">Читаю… до 4 минут<Elapsed since={running.since} />{" "}
      <button type="button" className="rg-link" onClick={stop}>Не ждать</button></p>}
    {shown && <p className={shown.tone === "ok" ? "wr-scan-status" : shown.tone === "warn" ? "warning-inline wr-expected" : "wr-scan-status error"} role="status">{shown.text}</p>}
    {!running && trouble && <p className="warning-inline wr-expected" role="status">{trouble}</p>}
    {others && <p className="wr-scan-status">Повторное чтение запускает кладовщик</p>}
  </>;
}
