import { formatText, LabelTemplatesWindow, templatesApi, type LabelFormat, type LabelKind, type LabelSettings } from "./LabelDesigner";
import { GRN_CATEGORIES, type GrnCategory } from "./grn";
import { PrintSetupWindow } from "./PrintSetupWindow";
import { useCanAct } from "./rights";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { failureText } from "./api";
import { EMPTY, formatMoment } from "./format";
import { usePolled, type MachineRow, type Tone } from "./machinesApi";
import { PageWindow } from "./PageWindow";
import { filePageCount } from "./printPages";
import { RepeatConfirm, repeatAsk, type RepeatAsk } from "./LabelRepeat";
import {
  warehouseDevicesApi, type DocumentPrint, type LabelJob, type LabelPrinterView, type MfpView, type PlainScan, type ScanColor,
  type WarehouseStation,
} from "./warehouseDevicesApi";

/* Карточки «Принтеры склада» (владелец 20.11.2026: «по принтерам тоже функционала нет никакого»; про МФУ: «это не только
   сканер, я хочу и печатать на нём»). Оболочка карточки станка: строка состояния → главное действие → последние
   задания → свёрнутое «Подключение». */

type Note = { text: string; tone: Tone } | null;

/** Сетевой МФУ цеха (владелец 08.12.2026: «кнопка установить в винду», «для идиотов»): файл ставит этот МФУ на любой ПК сети
 *  цеха — порт 192.168.1.75:9100, драйвер Canon, если он есть, иначе встроенный в Windows PCL6; повторный запуск чинит адрес. */
const NETWORK_MFP = { model: /C3326/i, url: "/mfp/install-canon-ir-c3326.cmd", file: "Подключить МФУ Canon.cmd" };

const LABEL_STATUS: Record<string, [string, Tone]> = {
  pending: ["В очереди", "neutral"], taken: ["Печатает", "neutral"], printed: ["Напечатано", "ok"], spooled: ["Отправлено", "ok"],
  failed: ["Ошибка", "danger"], unknown: ["Не подтверждено", "warn"], cancelled: ["Отменено", "neutral"],
};
const SCAN_STATUS: Record<PlainScan["status"], [string, Tone]> = {
  pending: ["Ждёт ПК", "neutral"], claimed: ["Сканирует", "neutral"], done: ["Готово", "ok"], failed: ["Ошибка", "danger"],
};
const PRINT_STATUS: Record<DocumentPrint["status"], [string, Tone]> = {
  pending: ["В очереди", "neutral"], taken: ["Печатает", "neutral"], spooled: ["Отправлено на МФУ", "ok"], failed: ["Ошибка", "danger"],
  unknown: ["Не подтверждено", "warn"], cancelled: ["Отменено", "neutral"],
};
/** Отдано Windows, но лежит в очереди ПК (агент 2.15.1): МФУ ещё не взяло задание. */
const WAITING_IN_PC: [string, Tone] = ["Ждёт в очереди ПК", "warn"];
// Печать (02.12.2026): цветная или ч/б, всегда в наибольшем качестве; выбор помнится для каждого ПК в этом браузере.
const PRINT_MODES: [boolean, string][] = [[true, "Цветная"], [false, "Ч/б"]];

function usePrintColor(machineId: string): [boolean, (color: boolean) => void] {
  const key = `mfp-print-color:${machineId}`;
  const [color, setColor] = useState<boolean>(() => {
    try { return window.localStorage.getItem(key) !== "mono"; } catch { return true; }
  });
  const choose = (next: boolean) => {
    setColor(next);
    try { window.localStorage.setItem(key, next ? "color" : "mono"); } catch { /* приватный режим — только на этот раз */ }
  };
  return [color, choose];
}
const COPIES_MAX = 50;
/** Агент, который печатает документы на МФУ (tools/print-agent, 2.12.0). */
export const DOCUMENT_AGENT = "2.12.0";

const toneText = (tone: Tone) => (tone === "neutral" ? "" : `tone-${tone}`);
const moment = (value: string | null | undefined) => (value ? formatMoment(value) : EMPTY);

function olderThan(version: string, wanted: string): boolean {
  const parts = (text: string) => (text.match(/\d+/g) ?? []).map(Number);
  const have = parts(version), need = parts(wanted);
  for (let i = 0; i < need.length; i++) {
    if ((have[i] ?? 0) !== need[i]) return (have[i] ?? 0) < need[i];
  }
  return false;
}

function StatusStrip({ title, tone, link, hint, label }: { title: string; tone: Tone; link: string; hint?: string; label: string }) {
  return <div className={`machine-status${tone === "warn" || tone === "danger" ? ` is-${tone}` : ""}`} role="status" aria-label={label}>
    <strong className={`machine-status-title ${toneText(tone)}`}>{title}</strong>
    <span className="machine-status-link">{link}</span>
    {hint && <span className="machine-status-hint">{hint}</span>}
  </div>;
}

function Connection({ facts }: { facts: [string, string][] }) {
  return <details className="machine-fold machine-connection">
    <summary>Подключение</summary>
    <dl className="machine-summary">
      {facts.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value || EMPTY}</dd></div>)}
    </dl>
  </details>;
}

function NoteLine({ note }: { note: Note }) {
  return <p className={`machine-cmd-note device-note ${note ? toneText(note.tone) : ""}`} role="status">{note?.text ?? ""}</p>;
}

function Shell({ title, sub = "", close, children }: { title: string; sub?: string; close: () => void; children: ReactNode }) {
  return <PageWindow label={title} close={close} size="table" dismissable>
    <section className="panel machine-card device-card">
      <header className="machine-card-head">
        <div><h2>{title}</h2>{sub && <div className="lp-head-sub">{sub}</div>}</div>
        <button type="button" className="secondary small" onClick={close}>Закрыть</button>
      </header>
      {children}
    </section>
  </PageWindow>;
}

/** Ключ повтора печати: тот же запрос после потерянного ответа идёт с тем же ключом (сервер вернёт уже поставленное
    задание), другой запрос или повтор после успеха — с новым. */
function useRetryKey() {
  const last = useRef<{ request: string; key: string } | null>(null);
  return useRef({
    key(request: string) {
      if (last.current?.request !== request) last.current = { request, key: crypto.randomUUID() };
      return last.current.key;
    },
    done() { last.current = null; },
  }).current;
}

/** Действие с итогом рядом с кнопкой: «Отправлено 10:05» или причина отказа. */
function useAction(reload: () => void) {
  const [busy, setBusy] = useState("");
  const run = useCallback(async (key: string, action: () => Promise<unknown>, done: string, setNote: (note: Note) => void) => {
    setBusy(key);
    try {
      await action();
      setNote({ text: `${done} ${formatMoment(new Date().toISOString())}`, tone: "ok" });
      reload();
    } catch (reason) {
      setNote({ text: failureText(reason, "Не получилось — попробуйте ещё раз"), tone: "danger" });
    } finally {
      setBusy("");
    }
  }, [reload]);
  return { busy, run };
}

// --- принтер этикеток ------------------------------------------------------------------------------------------
// Макет 04.12.2026 (docs/design/label-editor-2026-12-04/4-printer-card.png): состояние с «Пробная этикетка» и «Шаблоны
// этикеток…», что принтер печатает (три шаблона с миниатюрами — щелчок открывает редактор на нужном), последние этикетки,
// подключение — одна строка внизу.

function labelStatus(view: LabelPrinterView): { title: string; tone: Tone | "ready"; text: string } {
  const queue = view.agent.queue;
  const seen = view.agent.last_seen ? `последний сигнал ${formatMoment(view.agent.last_seen)}` : "агент ещё не выходил на связь";
  if (!view.online) {
    return { title: "Нет связи с ПК склада", tone: "danger",
      text: `Включите ПК склада и проверьте, что агент ERP запущен${queue ? ` — в очереди ${queue}` : ""} · ${seen}` };
  }
  if (view.agent.last_error) return { title: "Ошибка печати", tone: "danger", text: `${view.agent.last_error} · ${seen}` };
  if (queue) return { title: "Печатает", tone: "neutral", text: `агент на связи · в очереди ${queue} · ${seen}` };
  return { title: "Готов", tone: "ready", text: `агент на связи · очередь пуста · ${seen}` };
}

const thumbnail = (url: string, edited: number) => edited ? `${url}${url.includes("?") ? "&" : "?"}v=${edited}` : url;

type Tile = { kind: LabelKind; category: GrnCategory | ""; title: string; sub: string };
const TILES: Tile[] = [
  { kind: "lot", category: "PPM", title: "Партия склада (ГРН)", sub: `${GRN_CATEGORIES.length} категорий ГРН` },
  { kind: "intake", category: "FRX", title: "Собственная продукция (FRX)", sub: "этикетка ГП, акт приёмки" },
  { kind: "instrument", category: "", title: "СИ и принадлежности", sub: "после «Годен» на ВАЦ" },
];

export function LabelPrinterCardView({ view, reload, settings = null, openTemplates, edited = 0 }: {
  view: LabelPrinterView; reload: () => void; settings?: LabelSettings | null; openTemplates?: (kind: LabelKind) => void;
  /** Bumped when the editor closes: the thumbnails are drawn again from the saved templates. */
  edited?: number;
}) {
  const [note, setNote] = useState<Note>(null);
  const [chosen, setChosen] = useState<LabelJob | null>(null);
  const [copies, setCopies] = useState(1);
  const { busy, run } = useAction(reload);
  const retry = useRetryKey();
  const [ask, setAsk] = useState<RepeatAsk | null>(null);
  const status = labelStatus(view);
  const printer = view.template_printer || settings?.printer_name || "";
  const format = (settings ? `${settings.width_mm}x${settings.height_mm}` : "58x30") as LabelFormat;
  const choose = (job: LabelJob) => {
    if (!job.lot_id) return;
    setChosen(job);
    setCopies(job.copies);
  };
  /** «Ещё раз…»: the server's print count, then the ERP confirmation naming the count and the ordinal; the print itself
   *  carries a retry key kept until a definite answer. */
  async function askReprint(job: LabelJob) {
    const lotId = job.lot_id;
    if (!lotId) return;
    let prints = 1;
    try { prints = Math.max(1, (await warehouseDevicesApi.lotPrints(lotId)).prints); } catch { /* the server counts anyway */ }
    const request = `${lotId}:${copies}`;
    setAsk(repeatAsk(prints, copies, job.what.replace(/^ГРН\s+/, ""), () => void run("reprint",
      async () => { await warehouseDevicesApi.reprintLot(lotId, copies, retry.key(request)); retry.done(); },
      `${job.what}: этикетка отправлена`, setNote)));
  }
  return <>
    <div className={`lp-strip is-${status.tone}`} role="status" aria-label="Состояние принтера">
      <strong className="lp-word">{status.title}</strong>
      <span className="lp-detail">{status.text}</span>
      <span className="lp-sp" />
      <button type="button" className="secondary" disabled={!!busy}
        onClick={() => void run("test", () => warehouseDevicesApi.testLabel(), "Пробная этикетка отправлена", setNote)}>Пробная этикетка</button>
      {openTemplates && <button type="button" className="secondary" onClick={() => openTemplates("lot")}>Шаблоны этикеток…</button>}
    </div>
    <NoteLine note={note} />
    <section aria-label="Печатает по шаблонам">
      <h3 className="device-h3">Печатает по шаблонам</h3>
      <div className="lp-tiles">
        {TILES.map((tile) => <button key={tile.kind} type="button" className="lp-tile" disabled={!openTemplates} onClick={() => openTemplates?.(tile.kind)}
          aria-label={`${tile.title} — открыть в редакторе`}>
          <img className="lp-thumb" alt="" loading="lazy"
            src={thumbnail(templatesApi.thumbnail(tile.kind, format, { category: tile.category, printer_name: tile.category ? printer : "" }), edited)} />
          <span><span className="lp-t">{tile.title}</span><span className="lp-s">{formatText(format)} · {tile.sub}</span></span>
        </button>)}
        {openTemplates && <button type="button" className="link-button lp-open" onClick={() => openTemplates("lot")}>Открыть редактор</button>}
      </div>
    </section>
    <section aria-label="Последние этикетки">
      <h3 className="device-h3">Последние этикетки <span className="lp-h3-hint">· щелчок по строке — перепечатать эту партию</span></h3>
      {chosen?.lot_id && <div className="device-reprint" aria-label="Перепечатать">
        <span className="device-reprint-what"><strong>{chosen.what}</strong>{chosen.article && <span className="machine-mono"> · {chosen.article}</span>}</span>
        <label className="device-copies">Копий
          <input type="number" inputMode="numeric" min={1} max={COPIES_MAX} value={copies} name="label-copies"
            onChange={(event) => setCopies(Math.min(COPIES_MAX, Math.max(1, Number(event.target.value) || 1)))} /></label>
        <button type="button" className="primary" disabled={!!busy} onClick={() => void askReprint(chosen)}>Ещё раз…</button>
        <button type="button" className="secondary small" onClick={() => setChosen(null)}>Снять выбор</button>
      </div>}
      {view.jobs.length === 0
        ? <p className="empty">Этикеток ещё не печатали — нажмите «Пробная этикетка»</p>
        : <div className="device-table-wrap"><table className="machine-table device-table">
          <thead><tr><th>Когда</th><th>Что</th><th>Склад</th><th>Артикул</th><th>Наименование</th><th className="num">Копий</th><th>Кто</th><th>Состояние</th></tr></thead>
          <tbody>{view.jobs.map((job) => {
            const [text, tone] = LABEL_STATUS[job.status] ?? [job.status, "neutral"];
            const pickable = Boolean(job.lot_id);
            return <tr key={job.id} className={`${pickable ? "is-pickable" : ""}${chosen?.id === job.id ? " is-chosen" : ""}`}
              tabIndex={pickable ? 0 : undefined} aria-selected={pickable ? chosen?.id === job.id : undefined}
              onClick={() => choose(job)} onKeyDown={(event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); choose(job); } }}>
              <td className="machine-mono nowrap">{moment(job.at)}</td>
              <td className="nowrap"><strong>{job.what}</strong></td>
              <td>{job.warehouse || EMPTY}</td>
              <td className="machine-mono">{job.article || EMPTY}</td>
              <td className="device-name" title={job.name}>{job.name || EMPTY}</td>
              <td className="num">{job.copies}</td>
              <td>{job.by || EMPTY}</td>
              <td className={toneText(tone)} title={job.error || undefined}>{text}{job.error && <small className="device-error">{job.error}</small>}</td>
            </tr>;
          })}</tbody>
        </table></div>}
    </section>
    <RepeatConfirm ask={ask} close={() => setAsk(null)} />
    <p className="lp-conn" aria-label="Подключение">Подключение: ПК <b>{view.agent.host || EMPTY}</b> · очередь Windows «<b>{view.agent.printer || EMPTY}</b>»
      {" · "}{view.agent.last_seen ? `последний сигнал ${formatMoment(view.agent.last_seen)}` : "агент ещё не выходил на связь"}</p>
  </>;
}

function LabelPrinterCard({ title, close }: { title: string; close: () => void }) {
  const canEdit = useCanAct("warehouse");
  const [templates, setTemplates] = useState<LabelKind | null>(null);
  const [edited, setEdited] = useState(0);
  // A link «…&templates=1&label_kind=…» (from «Настройка печати») opens the editor over the card — after the card, so its
  // window lies on top.
  useEffect(() => {
    const params = new URLSearchParams(location.search);
    if (params.get("templates") !== "1") return;
    const wanted = params.get("label_kind");
    setTemplates(wanted === "intake" || wanted === "instrument" ? wanted : "lot");
  }, []);
  const [settings, setSettings] = useState<LabelSettings | null>(null);
  const load = useCallback((signal: AbortSignal) => warehouseDevicesApi.labels(signal), []);
  const { data, error, reload } = usePolled(load, 5000, "Не удалось загрузить принтер этикеток");
  useEffect(() => { templatesApi.settings().then((answer) => setSettings(answer.settings), () => undefined); }, [templates]);
  const sub = settings ? `${settings.dpi} dpi · лента ${settings.width_mm} мм${data?.agent.host ? ` · ПК ${data.agent.host}` : ""}` : "";
  return <Shell title={title} sub={sub} close={close}>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {!data && !error && <p className="empty">Загрузка…</p>}
    {data && <LabelPrinterCardView view={data} reload={reload} settings={settings} openTemplates={setTemplates} edited={edited} />}
    {templates && <LabelTemplatesWindow initialKind={templates} printerName={data?.template_printer ?? ""} host={data?.agent.host ?? ""}
      readOnly={!canEdit} close={() => { setTemplates(null); setEdited((n) => n + 1); }}
      settingsWindow={(closeSettings) => <PrintSetupWindow kind={templates} readOnly={!canEdit} close={closeSettings} templatesLink={false} />} />}
  </Shell>;
}

// --- МФУ -------------------------------------------------------------------------------------------------------

/** Аппарат, что печатает: очередь с драйвером производителя (не другая очередь того же МФУ), найденная в Windows. */
const mfpPrinter = (view: MfpView) => view.printers.find((item) => item.present && !item.alias);

function mfpStatus(view: MfpView): { title: string; tone: Tone; hint?: string } {
  const pc = view.pc.name;
  if (!view.online) return { title: "Нет связи с ПК", tone: "danger", hint: `Включите ПК ${pc} — МФУ подключено к нему, и проверьте, что агент ERP запущен` };
  const scanning = view.scans.find((scan) => scan.status === "pending" || scan.status === "claimed");
  if (scanning) return { title: "Сканирует", tone: "neutral", hint: "Лист на стекле МФУ, крышка закрыта — скан появится ниже" };
  const printing = view.prints.find((job) => job.status === "pending" || job.status === "taken");
  if (printing) return { title: `Печатает «${printing.title}»`, tone: "neutral", hint: `${printing.pages} стр. × ${printing.copies}` };
  // ПК ОТК, 04.12.2026: очередь Windows осталась, а МФУ хаб потерял — задания копились в очереди ПК.
  if (mfpPrinter(view)?.connected === false) {
    const waiting = view.prints.filter((job) => job.in_pc_queue).length;
    return { title: "МФУ не подключено к ПК", tone: "danger",
      hint: "Windows не видит МФУ по USB — проверьте питание МФУ и кабель (лучше прямо в ПК, без хаба). Задания ждут в очереди ПК"
        + ` и напечатаются после подключения${waiting ? ` · в очереди: ${waiting}` : ""}` };
  }
  const scanner = view.scanners.some((item) => item.present);
  const printer = view.printers.some((item) => item.present);
  if (!scanner && view.scanners.length) return { title: "Сканер МФУ не найден", tone: "warn", hint: "Проверьте, что МФУ включено и подключено к ПК кабелем USB" };
  if (!printer) {
    return { title: "Готово к скану · печать не настроена", tone: "warn",
      hint: olderThan(view.pc.version, DOCUMENT_AGENT)
        ? `Обновите агент ERP на ПК ${pc} до ${DOCUMENT_AGENT} — тогда ERP увидит принтер МФУ`
        : "Агент не нашёл очередь МФУ в Windows — проверьте, что принтер МФУ установлен на ПК" };
  }
  return { title: "Готово", tone: "neutral" };
}

/** «Сканировать» одной кнопкой (владелец 02.12.2026): всегда цветной в наибольшем разрешении сканера (до 600 dpi). */
function ScanBlock({ view, reload, machineId, printColor }: { view: MfpView; reload: () => void; machineId: string; printColor: boolean }) {
  const [scanner, setScanner] = useState("");
  const [note, setNote] = useState<Note>(null);
  const [copies, setCopies] = useState(1);
  const [duplexChoice, setDuplexChoice] = useState<boolean | null>(null);
  const { busy, run } = useAction(reload);
  const retry = useRetryKey();
  const live = view.scanners.filter((item) => item.present);
  const chosen = live.find((item) => item.id === scanner)?.id ?? live[0]?.id ?? "";
  const open = view.scans.find((scan) => scan.status === "pending" || scan.status === "claimed");
  const last = view.scans.find((scan) => scan.status === "done" && scan.file);
  const failed = !open && view.scans[0]?.status === "failed" ? view.scans[0] : null;
  const printer = view.printers.find((item) => item.present && !item.alias)?.name ?? "";
  const why = !view.online ? "нет связи с ПК" : !chosen ? "сканер не найден" : open ? "идёт скан" : "";
  const start = (append?: string) => void run("scan", () => warehouseDevicesApi.scan(machineId, {
    scanner: chosen, ...(append ? { append_to: append } : {}) }), append ? "Следующая страница — сканирую" : "Сканирую", setNote);
  return <section className="device-block" aria-label="Сканирование">
    <h3 className="device-h3">Сканировать</h3>
    <p className="machine-cmd-note machine-muted device-mode">Цветной, наибольшее разрешение сканера (до 600 dpi)</p>
    {live.length > 1 && <div className="device-options">
      <label className="device-field">Сканер
        <select value={chosen} onChange={(event) => setScanner(event.target.value)} name="mfp-scanner">
          {live.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select></label>
    </div>}
    <div className="device-actions">
      <button type="button" className="primary device-main" disabled={!!busy || !!why} onClick={() => start()}>Сканировать</button>
      {last && <button type="button" className="secondary device-main" disabled={!!busy || !!why} onClick={() => start(last.id)}
        title={`Новая страница попадёт в конец скана от ${moment(last.at)}`}>Добавить страницу к скану {moment(last.at)}</button>}
      {open && <button type="button" className="secondary device-main" disabled={!!busy}
        onClick={() => void run("cancel", () => warehouseDevicesApi.cancelScan(open.id), "Скан отменён", setNote)}>Отменить скан</button>}
    </div>
    {why && !open && <p className="machine-cmd-note machine-muted">Сканировать нельзя: {why}</p>}
    <NoteLine note={failed ? { text: `Скан не получился: ${failed.error}`, tone: "danger" } : note} />
    {last && <div className="device-last" aria-label="Последний скан">
      <span>Скан {moment(last.at)} · {last.pages ?? 1} стр. · {last.by}</span>
      <a className="device-link" href={last.file} target="_blank" rel="noreferrer">Открыть</a>
      <a className="device-link" href={`${last.file}?download=1`}>Скачать PDF</a>
      {printer && <span className="device-inline">
        <label className="device-copies">Копий<input type="number" inputMode="numeric" min={1} max={COPIES_MAX} value={copies} name="scan-copies"
          onChange={(event) => setCopies(Math.min(COPIES_MAX, Math.max(1, Number(event.target.value) || 1)))} /></label>
        <DuplexToggle pages={last.pages ?? 1} choice={duplexChoice} setChoice={setDuplexChoice} name="scan-duplex" />
        <button type="button" className="secondary small" disabled={!!busy}
          onClick={() => void run("copy", async () => {
            await warehouseDevicesApi.printScan(last.id, printer, copies, retry.key(JSON.stringify(["copy", last.id, printer, copies, printColor, duplexChoice])), printColor, duplexChoice ?? undefined);
            retry.done();
          }, "Копия скана отправлена на МФУ", setNote)}>
          Напечатать копию</button>
      </span>}
    </div>}
  </section>;
}

/** «С двух сторон» (0267): включена от 2 страниц, у одной страницы флажка нет. Не трогали — сервер решает по числу страниц сам. */
function DuplexToggle({ pages, choice, setChoice, name }: {
  pages: number | null; choice: boolean | null; setChoice: (value: boolean | null) => void; name: string;
}) {
  if (pages === 1) return null;
  return <label className="device-copies device-duplex">
    <input type="checkbox" name={name} checked={choice ?? true} onChange={(event) => setChoice(event.target.checked)} />
    С двух сторон</label>;
}

function PrintBlock({ view, reload, machineId, color, setColor }: {
  view: MfpView; reload: () => void; machineId: string; color: boolean; setColor: (color: boolean) => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [copies, setCopies] = useState(1);
  const [pages, setPages] = useState<number | null>(null);
  const [duplexChoice, setDuplexChoice] = useState<boolean | null>(null);
  const [printer, setPrinter] = useState("");
  const [note, setNote] = useState<Note>(null);
  const picker = useRef<HTMLInputElement>(null);
  const { busy, run } = useAction(reload);
  const retry = useRetryKey();
  const testRetry = useRetryKey();
  const live = view.printers.filter((item) => item.present && !item.alias);
  const chosen = live.find((item) => item.name === printer)?.name ?? live[0]?.name ?? "";
  const why = !view.online ? "нет связи с ПК" : !chosen ? "принтер МФУ не найден" : "";
  const choose = (next: File | null) => {
    setFile(next);
    setDuplexChoice(null);
    setPages(null);
    if (next) void filePageCount(next).then((count) => setPages(count));
  };
  const send = () => {
    if (!file) return;
    void run("print", async () => {
      const request = JSON.stringify(["print", chosen, copies, file.name, file.size, file.lastModified, color, duplexChoice]);
      await warehouseDevicesApi.print(machineId, chosen, copies, file, retry.key(request), color, duplexChoice ?? undefined);
      retry.done();
      choose(null);
      if (picker.current) picker.current.value = "";
    }, `«${file.name}» отправлен на МФУ`, setNote);
  };
  return <section className="device-block" aria-label="Печать">
    <h3 className="device-h3">Печать</h3>
    <div className="device-options">
      <div className="device-field device-file">
        <span>Файл — PDF, JPG или PNG, до 20 МБ</span>
        <span className="device-file-pick">
          <button type="button" className="secondary" onClick={() => picker.current?.click()} disabled={!!busy}>Выбрать файл</button>
          <span className={file ? "device-file-name" : "device-file-name machine-muted"} title={file?.name}>{file ? file.name : "Файл не выбран"}</span>
        </span>
        <input ref={picker} type="file" hidden name="mfp-file" aria-label="Файл для печати"
          accept=".pdf,.jpg,.jpeg,.png,application/pdf,image/jpeg,image/png" onChange={(event) => choose(event.target.files?.[0] ?? null)} />
      </div>
      <div className="seg-tabs sub" role="radiogroup" aria-label="Цвет печати">
        {PRINT_MODES.map(([id, label]) => <button key={label} type="button" role="radio" aria-checked={color === id} className={color === id ? "on" : ""}
          onClick={() => setColor(id)}>{label}</button>)}
      </div>
      <label className="device-copies">Копий
        <input type="number" inputMode="numeric" min={1} max={COPIES_MAX} value={copies} name="mfp-copies"
          onChange={(event) => setCopies(Math.min(COPIES_MAX, Math.max(1, Number(event.target.value) || 1)))} /></label>
      {file && <DuplexToggle pages={pages} choice={duplexChoice} setChoice={setDuplexChoice} name="mfp-duplex" />}
      {live.length > 1 && <label className="device-field">Принтер
        <select value={chosen} onChange={(event) => setPrinter(event.target.value)} name="mfp-printer">
          {live.map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}
        </select></label>}
    </div>
    <div className="device-actions">
      <button type="button" className="primary device-main" disabled={!!busy || !!why || !file} onClick={send}>
        {file ? `Печатать${copies > 1 ? ` · ${copies} коп.` : ""}` : "Печатать — выберите файл"}</button>
      <button type="button" className="secondary device-main" disabled={!!busy || !!why}
        onClick={() => void run("test", async () => {
          await warehouseDevicesApi.testPage(machineId, chosen, testRetry.key(JSON.stringify(["test", chosen, color])), color);
          testRetry.done();
        }, "Пробная страница отправлена", setNote)}>
        Пробная страница</button>
      {view.printers.some((item) => NETWORK_MFP.model.test(`${item.name} ${item.driver}`)) &&
        <a className="secondary device-main device-link" href={NETWORK_MFP.url} download={NETWORK_MFP.file}
          title="Для других компьютеров сети цеха: скачать, запустить, нажать «Да» — МФУ появится в принтерах и напечатает пробную страницу">
          Подключить МФУ к Windows</a>}
    </div>
    {why && <p className="machine-cmd-note machine-muted">Печатать нельзя: {why}</p>}
    <NoteLine note={note} />
    {chosen && <PassportChoice view={view} reload={reload} machineId={machineId} printer={chosen} />}
  </section>;
}

/** «Паспорта ОТК» (владелец 02.12.2026): эта очередь печатает паспорта изделий двусторонним цветным листом — и сразу
 *  после годного замера, если отмечено. Выбор один на ERP: отметка здесь снимает его с другого ПК. */
function PassportChoice({ view, reload, machineId, printer }: { view: MfpView; reload: () => void; machineId: string; printer: string }) {
  const [note, setNote] = useState<Note>(null);
  const { busy, run } = useAction(reload);
  const current = view.passport_printer ?? null;
  const here = current?.machine_id === machineId && current.printer === printer;
  const save = (on: boolean, auto: boolean) => void run("passport", () => warehouseDevicesApi.passportPrinter(machineId, on ? printer : null, auto),
    on ? (auto ? "Паспорта ОТК печатаются здесь сразу после замера" : "Паспорта ОТК печатаются здесь по кнопке") : "Паспорта ОТК здесь не печатаются", setNote);
  return <div className="device-passport" aria-label="Паспорта ОТК">
    <label className="device-check"><input type="checkbox" name="passport-printer" checked={here} disabled={!!busy}
      onChange={(event) => save(event.target.checked, current?.auto_print ?? true)} />Печатать паспорта ОТК на «{printer}» — двусторонний цветной лист</label>
    <label className="device-check"><input type="checkbox" name="passport-auto" checked={here && current.auto_print} disabled={!!busy || !here}
      onChange={(event) => save(true, event.target.checked)} />Печатать паспорт сразу после замера</label>
    {current && !here && <p className="machine-cmd-note machine-muted">Сейчас паспорта печатает «{current.printer}» на ПК {current.pc}</p>}
    <NoteLine note={note} />
  </div>;
}

function ScanList({ scans }: { scans: PlainScan[] }) {
  return <section aria-label="Последние сканы">
    <h3 className="device-h3">Последние сканы</h3>
    {scans.length === 0 ? <p className="empty">Сканов ещё нет — положите лист на стекло и нажмите «Сканировать»</p>
      : <div className="device-table-wrap"><table className="machine-table device-table">
        <thead><tr><th>Когда</th><th>Кто</th><th className="num">Стр.</th><th>Режим</th><th>Состояние</th><th>PDF</th></tr></thead>
        <tbody>{scans.map((scan) => {
          const [text, tone] = SCAN_STATUS[scan.status] ?? [scan.status, "neutral"];
          return <tr key={scan.id}>
            <td className="machine-mono nowrap">{moment(scan.at)}</td>
            <td>{scan.by || EMPTY}</td>
            <td className="num">{scan.pages ?? EMPTY}</td>
            <td className="nowrap">{scan.color === "color" ? "Цветной" : "Ч/б"}{scan.dpi ? ` · ${scan.dpi} dpi` : ""}</td>
            <td className={toneText(tone)}>{text}{scan.status === "failed" && scan.error && <small className="device-error">{scan.error}</small>}</td>
            <td className="nowrap">{scan.file ? <><a className="device-link" href={scan.file} target="_blank" rel="noreferrer">Открыть</a>{" · "}
              <a className="device-link" href={`${scan.file}?download=1`}>Скачать</a></> : EMPTY}</td>
          </tr>;
        })}</tbody>
      </table></div>}
  </section>;
}

function PrintList({ prints, reload }: { prints: DocumentPrint[]; reload: () => void }) {
  const [error, setError] = useState("");
  const cancel = async (id: string) => {
    try { await warehouseDevicesApi.cancelPrint(id); setError(""); reload(); }
    catch (reason) { setError(failureText(reason, "Не удалось отменить")); }
  };
  return <section aria-label="Последние задания печати">
    <h3 className="device-h3">Последние задания печати</h3>
    {error && <p className="error-banner" role="alert">{error}</p>}
    {prints.length === 0 ? <p className="empty">Ничего не печатали — выберите файл и нажмите «Печатать»</p>
      : <div className="device-table-wrap"><table className="machine-table device-table">
        <thead><tr><th>Когда</th><th>Документ</th><th className="num">Стр. × коп.</th><th>Кто</th><th>Состояние</th></tr></thead>
        <tbody>{prints.map((job) => {
          const [text, tone] = job.status === "spooled" && job.in_pc_queue ? WAITING_IN_PC
            : PRINT_STATUS[job.status] ?? [job.status, "neutral"];
          return <tr key={job.id}>
            <td className="machine-mono nowrap">{moment(job.at)}</td>
            <td className="device-name" title={job.title}>{job.title}{job.source === "scan" && <span className="machine-muted"> · копия скана</span>}
              {job.source === "passport" && <span className="machine-muted"> · паспорт ОТК, двусторонний</span>}
              {job.color === false && <span className="machine-muted"> · ч/б</span>}
              {job.duplex && job.source !== "passport" && <span className="machine-muted"> · двусторонняя</span>}</td>
            <td className="num nowrap">{job.pages} × {job.copies}</td>
            <td>{job.by || EMPTY}</td>
            <td className={toneText(tone)}>{text}
              {job.status === "pending" && <button type="button" className="secondary small device-cancel" onClick={() => void cancel(job.id)}>Отменить</button>}
              {(job.status === "failed" || job.status === "unknown") && job.error && <small className="device-error">{job.error}</small>}
            </td>
          </tr>;
        })}</tbody>
      </table></div>}
  </section>;
}

export function MfpCardView({ view, reload, machineId }: { view: MfpView; reload: () => void; machineId: string }) {
  const status = mfpStatus(view);
  const usb = mfpPrinter(view)?.connected;
  const [printColor, setPrintColor] = usePrintColor(machineId);
  const link = [`ПК ${view.pc.name}`, view.pc.last_seen ? `связь ${formatMoment(view.pc.last_seen)}` : "агент ещё не выходил на связь"].join(" · ");
  return <>
    <StatusStrip title={status.title} tone={status.tone} link={link} hint={status.hint} label="Состояние МФУ" />
    <div className="device-columns">
      <ScanBlock view={view} reload={reload} machineId={machineId} printColor={printColor} />
      <PrintBlock view={view} reload={reload} machineId={machineId} color={printColor} setColor={setPrintColor} />
    </div>
    <ScanList scans={view.scans} />
    <PrintList prints={view.prints} reload={reload} />
    <Connection facts={[["ПК", view.pc.name], ["Версия агента", view.pc.version],
      ["Последний сигнал", view.pc.last_seen ? formatMoment(view.pc.last_seen) : ""],
      ["Сканер", view.scanners.map((item) => `${item.name}${item.present ? "" : " (не найден)"}`).join("; ")],
      ["Принтер", view.printers.map((item) => `${item.name}${item.driver && item.driver !== item.name ? ` · ${item.driver}` : ""}${item.alias ? " (та же очередь другого драйвера)" : ""}${item.present ? "" : " (не найден)"}`).join("; ")
        || (olderThan(view.pc.version, DOCUMENT_AGENT) ? `агент до ${DOCUMENT_AGENT} принтер МФУ не сообщает` : "")],
      ...(typeof usb === "boolean" ? [["МФУ по USB", usb ? "подключено" : "не подключено"] as [string, string]] : [])]} />
  </>;
}

function MfpCard({ title, machineId, close }: { title: string; machineId: string; close: () => void }) {
  const load = useCallback((signal: AbortSignal) => warehouseDevicesApi.mfp(machineId, signal), [machineId]);
  const { data, error, reload } = usePolled(load, 3000, "Не удалось загрузить МФУ");
  return <Shell title={title} close={close}>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {!data && !error && <p className="empty">Загрузка…</p>}
    {data && <MfpCardView view={data} reload={reload} machineId={machineId} />}
  </Shell>;
}

/** Карточка плитки «Принтеры склада»: принтер этикеток или МФУ (`row.station` от сервера). */
export function WarehouseDeviceCard({ row, station, close }: { row: MachineRow; station: WarehouseStation; close: () => void }) {
  const title = [row.inventory, row.name].filter(Boolean).join(" · ");
  return station.kind === "labels"
    ? <LabelPrinterCard title={title} close={close} />
    : <MfpCard title={title} machineId={station.machine_id} close={close} />;
}
