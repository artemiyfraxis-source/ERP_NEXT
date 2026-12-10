import { useEffect, useMemo, useRef, useState } from "react";
import { api, failureText } from "./api";
import { plural } from "./format";
import { PageWindow } from "./PageWindow";
import type { DocumentPrint } from "./warehouseDevicesApi";

/* «Печать чертежей…» карточки проекта (владелец 09.12.2026: «надо внедрять кнопку что бы можно было печать сразу из
   проекта»): PDF, вложенные в КБ, уходят на МФУ цеха через очередь печати документов склада. Сервер сам читает файлы,
   ставит их по порядку КБ1 → КБn, делит по пределам очереди и уменьшает листы на А4 (workflows/project_drawings_print.py). */

export interface DrawingFile { id: string; name: string; pages: number; sizes: string; printable: boolean; reason: string }
export interface DrawingPrinter { machine_id: string; pc: string; printer: string }
export interface DrawingsView {
  project: string;
  assemblies: { index: string; name: string; files: DrawingFile[] }[];
  printers: DrawingPrinter[];
  default: { machine_id: string; printer: string } | null;
  /** Потолок одного запроса: листов (× копии) и заданий очереди; `per_job` — листов × копий в одном задании. */
  limits: { sheets: number; jobs: number; per_job: number };
}
export interface DrawingsPrinted { jobs: DocumentPrint[]; files: number; sheets: number }
type Paper = "a4" | "original";

const path = (project: string) => `/api/techcards/kitsets/${encodeURIComponent(project)}/print-drawings`;
export const drawingsPrintApi = {
  view: (project: string) => api<DrawingsView>(path(project)),
  print: (project: string, body: { document_ids: string[]; machine_id: string; printer: string; paper: Paper; copies: number;
    color: boolean; idempotency_key: string }) =>
    api<DrawingsPrinted>(path(project), { method: "POST", body: JSON.stringify(body), timeoutMs: 120_000 }),
  // Состояние и отмена — через маршрут проекта: только свои задания из этого окна, без права карточки МФУ.
  job: (project: string, id: string) => api<DocumentPrint>(`${path(project)}/jobs/${encodeURIComponent(id)}`),
  cancel: (project: string, id: string) => api<DocumentPrint>(`${path(project)}/jobs/${encodeURIComponent(id)}`, { method: "DELETE" }),
};

const COPIES_MAX = 50;
const POLL_MS = 3000;
const PAPERS: [Paper, string][] = [["a4", "А4 (уменьшить по листу)"], ["original", "Как в файле"]];
const COLORS: [boolean, string][] = [[false, "Ч/б"], [true, "Цветная"]];
const FINISHED: DocumentPrint["status"][] = ["spooled", "failed", "unknown", "cancelled"];
// Как карточка МФУ: «Отправлено на МФУ» — Windows приняла все листы; бумагу из лотка ERP не видит.
const STATE: Record<DocumentPrint["status"], [string, string]> = {
  pending: ["В очереди", "neutral"], taken: ["Печатается", "neutral"], spooled: ["Отправлено на МФУ", "ok"],
  failed: ["Ошибка принтера", "danger"], unknown: ["Не подтверждено", "warn"], cancelled: ["Отменено", "neutral"],
};
const sheetsWord = (count: number) => plural(count, ["лист", "листа", "листов"]);
const filesWord = (count: number) => plural(count, ["файл", "файла", "файлов"]);
const printerKey = (item: { machine_id: string; printer: string }) => `${item.machine_id}\n${item.printer}`;

export function ProjectPrintWindow({ project, close }: { project: string; close: () => void }) {
  const [view, setView] = useState<DrawingsView | null>(null);
  const [loadError, setLoadError] = useState("");
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const [printer, setPrinter] = useState("");
  const [paper, setPaper] = useState<Paper>("a4");
  const [copiesText, setCopiesText] = useState("1");
  const [color, setColor] = useState(false);
  const [sending, setSending] = useState(false);
  const [printerError, setPrinterError] = useState("");
  const [error, setError] = useState("");
  const [sent, setSent] = useState<DrawingsPrinted | null>(null);
  const retry = useRef<{ request: string; key: string } | null>(null);

  useEffect(() => {
    let live = true;
    drawingsPrintApi.view(project).then((data) => {
      if (!live) return;
      setView(data);
      setChosen(new Set(data.assemblies.flatMap((assembly) => assembly.files.filter((file) => file.printable).map((file) => file.id))));
      setPrinter(data.default ? printerKey(data.default) : "");
    }).catch((reason) => { if (live) setLoadError(failureText(reason, "Чертежи проекта не прочитаны")); });
    return () => { live = false; };
  }, [project]);

  const copies = /^\d+$/.test(copiesText.trim()) ? Number(copiesText) : NaN;
  const copiesError = Number.isInteger(copies) && copies >= 1 && copies <= COPIES_MAX ? "" : `Копий — от 1 до ${COPIES_MAX}`;
  const files = useMemo(() => view?.assemblies.flatMap((assembly) => assembly.files).filter((file) => chosen.has(file.id)) ?? [], [view, chosen]);
  const sheets = files.reduce((sum, file) => sum + file.pages, 0);
  const paperSheets = sheets * (copiesError ? 1 : copies);
  const jobs = copiesError || !sheets || !view ? 0 : Math.ceil(sheets / Math.min(100, Math.floor(view.limits.per_job / copies)));
  const tooMany = view && (paperSheets > view.limits.sheets || jobs > view.limits.jobs)
    ? `Слишком много за один раз: ${paperSheets} листов. Печатайте частями до ${view.limits.sheets} листов (например, по КБ)` : "";
  const target = view?.printers.find((item) => printerKey(item) === printer) ?? null;
  const noPrinters = view && !view.printers.length ? "Ни один принтер документов сейчас не на связи — включите ПК с МФУ" : "";

  function toggle(ids: string[], on: boolean) {
    setChosen((current) => {
      const next = new Set(current);
      ids.forEach((id) => (on ? next.add(id) : next.delete(id)));
      return next;
    });
  }

  async function send() {
    if (!view || !target || !files.length || copiesError || tooMany || sending) return;
    const body = { document_ids: files.map((file) => file.id), machine_id: target.machine_id, printer: target.printer, paper,
      copies, color };
    const request = JSON.stringify(body);
    // Тот же запрос после потерянного ответа идёт с тем же ключом: сервер вернёт уже поставленные задания.
    if (retry.current?.request !== request) retry.current = { request, key: crypto.randomUUID() };
    setSending(true); setError(""); setPrinterError("");
    try {
      setSent(await drawingsPrintApi.print(view.project, { ...body, idempotency_key: retry.current.key }));
    } catch (reason) {
      const text = failureText(reason, "Печать не поставлена в очередь");
      if (/МФУ|принтер/i.test(text)) setPrinterError(text); else setError(text);
    } finally { setSending(false); }
  }

  const title = `Печать чертежей ${view?.project ?? project}`;
  // Пока запрос печати в пути, окно не закрывается (Esc и «×» тоже): человек должен увидеть ответ.
  const closeIfIdle = () => { if (!sending) close(); };
  return <PageWindow label={title} close={closeIfIdle} size="table">
    <section className="panel pp-window">
      <header className="pp-head"><h2>{title}</h2>
        {view && <span className="muted">{view.assemblies.length} КБ</span>}
        <button type="button" className="pp-close" aria-label="Закрыть" disabled={sending} onClick={closeIfIdle}>×</button>
      </header>
      {sent ? <SentJobs project={view?.project ?? project} sent={sent} where={target ? `${target.pc} · ${target.printer}` : ""} close={close} />
        : <>
          <div className="pp-body">
            {loadError && <div className="error-banner" role="alert">{loadError}</div>}
            {!view && !loadError && <div className="empty">Загрузка…</div>}
            {view && <>
              <div className="pp-settings">
                <div className="pp-field">
                  <label htmlFor="pp-printer">Принтер</label>
                  <select id="pp-printer" name="pp-printer" value={printer} disabled={!view.printers.length}
                    aria-invalid={Boolean(noPrinters || printerError)} aria-describedby="pp-printer-error"
                    onChange={(event) => { setPrinter(event.target.value); setPrinterError(""); }}>
                    {!view.printers.length && <option value="">Нет принтеров на связи</option>}
                    {view.printers.map((item) => <option key={printerKey(item)} value={printerKey(item)}>{item.pc} · {item.printer}</option>)}
                  </select>
                  {(noPrinters || printerError) && <span id="pp-printer-error" className="pp-field-error" role="alert">{noPrinters || printerError}</span>}
                </div>
                <div className="pp-field">Бумага
                  <div className="seg-tabs sub" role="radiogroup" aria-label="Бумага">
                    {PAPERS.map(([id, label]) => <button key={id} type="button" role="radio" aria-checked={paper === id}
                      className={paper === id ? "on" : ""} onClick={() => setPaper(id)}>{label}</button>)}
                  </div>
                </div>
                <div className="pp-field">
                  <label htmlFor="pp-copies">Копий</label>
                  <input id="pp-copies" name="pp-copies" type="number" inputMode="numeric" min={1} max={COPIES_MAX} value={copiesText}
                    aria-invalid={Boolean(copiesError)} aria-describedby="pp-copies-error" onChange={(event) => setCopiesText(event.target.value)} />
                  {copiesError && <span id="pp-copies-error" className="pp-field-error" role="alert">{copiesError}</span>}
                </div>
                <div className="pp-field">Цвет
                  <div className="seg-tabs sub" role="radiogroup" aria-label="Цвет печати">
                    {COLORS.map(([id, label]) => <button key={label} type="button" role="radio" aria-checked={color === id}
                      className={color === id ? "on" : ""} onClick={() => setColor(id)}>{label}</button>)}
                  </div>
                </div>
              </div>
              <DrawingsTable view={view} chosen={chosen} toggle={toggle} />
            </>}
          </div>
          <footer className="pp-foot">
            {error ? <div className="error-banner" role="alert">{error}</div>
              : tooMany ? <span className="pp-field-error" role="alert">{tooMany}</span>
              : <span className="pp-total" aria-live="polite"><strong>{files.length} {filesWord(files.length)} · {sheets} {sheetsWord(sheets)}</strong>
                {!copiesError && copies > 1 && <> × {copies} {plural(copies, ["копия", "копии", "копий"])}</>}
                {jobs > 1 && <span className="muted"> · {jobs} {plural(jobs, ["задание", "задания", "заданий"])} в очереди</span>}</span>}
            <span className="pp-spacer" />
            <button type="button" className="secondary" disabled={sending} onClick={close}>Отмена</button>
            <button type="button" className="primary" disabled={!target || !files.length || Boolean(copiesError) || Boolean(tooMany) || sending}
              onClick={() => void send()}>{sending ? "Ставлю в очередь…" : `Печатать ${paperSheets} ${sheetsWord(paperSheets)}`}</button>
          </footer>
        </>}
    </section>
  </PageWindow>;
}

function DrawingsTable({ view, chosen, toggle }: { view: DrawingsView; chosen: Set<string>; toggle: (ids: string[], on: boolean) => void }) {
  const printable = view.assemblies.flatMap((assembly) => assembly.files.filter((file) => file.printable).map((file) => file.id));
  if (!view.assemblies.some((assembly) => assembly.files.length)) {
    return <div className="empty">К КБ проекта не приложено ни одного файла — приложите чертежи кнопкой «Подтянуть КД».</div>;
  }
  const all = printable.length > 0 && printable.every((id) => chosen.has(id));
  return <table className="pp-files">
    <thead><tr>
      <th className="pp-check"><label><input type="checkbox" checked={all} disabled={!printable.length} aria-label="Все файлы"
        onChange={(event) => toggle(printable, event.target.checked)} /></label></th>
      <th>КБ / файл</th><th className="pp-size">Формат</th><th className="pp-num">Листов</th>
    </tr></thead>
    <tbody>{view.assemblies.filter((assembly) => assembly.files.length).map((assembly) => {
      const ids = assembly.files.filter((file) => file.printable).map((file) => file.id);
      const on = ids.length > 0 && ids.every((id) => chosen.has(id));
      const pages = assembly.files.filter((file) => chosen.has(file.id)).reduce((sum, file) => sum + file.pages, 0);
      return [
        <tr key={assembly.index} className="pp-kb">
          <td className="pp-check"><label><input type="checkbox" checked={on} disabled={!ids.length} aria-label={`${assembly.index} целиком`}
            onChange={(event) => toggle(ids, event.target.checked)} /></label></td>
          <td>{assembly.index}{assembly.name && <span className="pp-kb-name"> · {assembly.name}</span>}</td>
          <td className="pp-size" /><td className="pp-num">{pages}</td>
        </tr>,
        ...assembly.files.map((file) => <tr key={file.id} className={chosen.has(file.id) ? "" : "pp-off"}>
          <td className="pp-check"><label><input type="checkbox" checked={chosen.has(file.id)} disabled={!file.printable}
            aria-label={`${assembly.index} ${file.name}`} onChange={(event) => toggle([file.id], event.target.checked)} /></label></td>
          <td>{file.name}</td>
          <td className={file.printable ? "pp-size" : "pp-size pp-reason"}>{file.printable ? file.sizes : file.reason}</td>
          <td className="pp-num">{file.printable ? file.pages : ""}</td>
        </tr>),
      ];
    })}</tbody>
  </table>;
}

function SentJobs({ project, sent, where, close }: { project: string; sent: DrawingsPrinted; where: string; close: () => void }) {
  const [jobs, setJobs] = useState(sent.jobs);
  const [error, setError] = useState("");
  const [cancelling, setCancelling] = useState("");
  const open = jobs.filter((job) => !FINISHED.includes(job.status)).map((job) => job.id).join(",");
  useEffect(() => {
    if (!open) return;
    let live = true;
    const timer = window.setInterval(() => {
      Promise.all(open.split(",").map((id) => drawingsPrintApi.job(project, id)))
        .then((fresh) => {
          if (!live) return;
          setJobs((current) => current.map((job) => fresh.find((item) => item.id === job.id) ?? job));
          setError("");
        })
        .catch((reason) => { if (live) setError(failureText(reason, "Состояние печати не обновилось")); });
    }, POLL_MS);
    return () => { live = false; window.clearInterval(timer); };
  }, [open, project]);

  async function cancel(id: string) {
    setCancelling(id); setError("");
    try {
      const done = await drawingsPrintApi.cancel(project, id);
      setJobs((current) => current.map((job) => (job.id === id ? done : job)));
    } catch (reason) { setError(failureText(reason, "Задание не отменено")); }
    finally { setCancelling(""); }
  }

  return <>
    <div className="pp-body">
      <table className="pp-files pp-jobs">
        <thead><tr><th>Задание</th><th className="pp-num">Листов</th><th className="pp-state">Состояние</th><th className="pp-num" aria-label="Действие" /></tr></thead>
        <tbody>{jobs.map((job) => {
          const [text, tone] = STATE[job.status];
          return <tr key={job.id}>
            <td>{job.title}</td>
            <td className="pp-num">{job.pages}{job.copies > 1 ? ` × ${job.copies}` : ""}</td>
            <td className="pp-state"><span className={`tone-${tone}`}>{text}</span>
              {(job.status === "failed" || job.status === "unknown") && job.error && <small className="device-error">{job.error}</small>}</td>
            <td className="pp-num">{job.status === "pending" && <button type="button" className="secondary small" disabled={cancelling === job.id}
              onClick={() => void cancel(job.id)}>Отменить</button>}</td>
          </tr>;
        })}</tbody>
      </table>
    </div>
    <footer className="pp-foot">
      {error ? <div className="error-banner" role="alert">{error}</div>
        : <span className="pp-total" aria-live="polite"><strong>{sent.files} {filesWord(sent.files)} · {sent.sheets} {sheetsWord(sent.sheets)}</strong>
          {where && <> — {where}</>}</span>}
      <span className="pp-spacer" />
      <button type="button" className="primary" onClick={close}>Закрыть</button>
    </footer>
  </>;
}
