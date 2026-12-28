import { useEffect, useRef, useState } from "react";
import { productionApi, type ProductionInstrument, type VswrTaskOverview } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { formatMoment, formatNumber } from "./format";
import { PageWindow } from "./PageWindow";
import { vswrProgressText, STATE_MARKS } from "./QcBoard";
import { QcItemWindow, itemNumber } from "./QcItemWindow";
import { QcDecisionWindow } from "./QcRejectWindow";
import { QcVnaPanel } from "./QcVnaPanel";
import { printCoaxPassport } from "./coaxPassportPrint";
import { qualityApi, type QcBoardGroup, type QcDisposition, type QcTaskCard } from "./qualityApi";
import { useCanPrint } from "./rights";
import { VswrUploadWindow, vswr2 } from "./VswrSection";

type TaskItem = QcTaskCard["items"][number];
type Measurement = QcTaskCard["measurements"][number];

const num = (value: number | null | undefined, digits = 2) => (value == null ? "" : formatNumber(value, { digits }));

/** «831К. · КБ1» — задание на экранах ОТК называется проектом и КБ (номер ПЗ — только в подсказке). */
export function taskTitle(task: { project: string; item: string }): string {
  return [task.project, task.item.split(".").pop()].filter(Boolean).join(" · ");
}

/** «КСВН ≤ 1,99 в полосе 1–12 400 МГц · по комплектующим: …» — норма карточки задания. */
export function normText(norm: QcTaskCard["norm"]): string {
  if (!norm) return "";
  if (norm.status !== "ok" || norm.vswr_max == null) return `КСВН: норма не установлена${norm.reason ? ` (${norm.reason})` : ""}`;
  const band = norm.band_mhz && norm.band_mhz[0] != null && norm.band_mhz[1] != null
    ? ` в полосе ${num(norm.band_mhz[0], 0)}–${num(norm.band_mhz[1], 0)} МГц` : "";
  const basis = norm.source === "customer" ? "норма заказчика из КД" : norm.basis ?? "";
  return `КСВН ≤ ${num(norm.vswr_max)}${band}${basis ? ` · ${basis}` : ""}`;
}

/** Что мерить следующим: выбранное изделие, если его ещё надо мерить, иначе первое по номеру. */
export function nextToMeasure(card: QcTaskCard, selected: string): TaskItem | null {
  // По изделиям — сданное и ещё не решённое без годного замера (после доработки — снова); партией — не мерянное из выборки.
  // Запишет ли сервер замер, говорит он сам (`can_measure`) — и штуке в коробке после доработки, хотя она не в очереди изделий.
  const needs = (item: TaskItem) => item.in_sample && (card.items_mode
    ? (item.can_measure ?? item.in_qc) && (item.state === "waiting" || item.state === "open") && (Boolean(item.vswr_gap) || item.vswr?.verdict !== "pass")
    : (!item.vswr || Boolean(item.vswr_gap)) && item.state !== "scrapped" && item.state !== "rework");
  const chosen = card.items.find((item) => item.serial_id === selected);
  if (chosen && needs(chosen)) return chosen;
  return [...card.items].sort((left, right) => left.position - right.position).find(needs) ?? null;
}

/** Почему мерить нечего (`nextToMeasure` пуст) — только то, что говорят данные: «померены» — когда замер есть у каждого
 *  сданного изделия, которое ЭТК велит мерить; не сдано ни одного — так и сказано. */
export function nothingToMeasure(card: QcTaskCard): string {
  const progress = card.vswr ? ` · померено ${card.vswr.measured} из ${card.vswr.total}` : "";
  const handed = card.items.filter((item) => item.state !== "idle");
  if (!handed.length) return `Изделия ещё не сданы в ОТК${progress}`;
  if (handed.every((item) => !item.in_sample || (item.vswr && !item.vswr_gap))) return "Все сданные изделия задания померены.";
  return `Ждущих замера изделий нет${progress}`;
}

/** Тон числа КСВН — по самому замеру, а не по состоянию изделия: годное 1,20 у забракованного изделия — зелёное. */
export const vswrTone = (vswr: { verdict: string }): string =>
  vswr.verdict === "fail" ? "tone-danger" : vswr.verdict === "pass" ? "tone-ok" : "tone-warn";

/** Карточка задания ОТК (владелец 01.12.2026): норма и полоса, изделия плиткой по заводскому номеру, ВАЦ под это
 *  задание (сеанс на полосе ЭТК, калибровка АКМ, «Следующее: …»), все замеры задания (файлы, Excel); плитка
 *  открывает окно изделия (чек-лист и решение). Партия — коробки задания открываются прежним окном ОТК коробки. */
export function QcTaskWindow({ taskId, initialSerial = "", canQuality, canDecide, instruments, instrumentsError = false, batches = [], close, deadlineOf, onOpenProject, onChanged, onOpenBatch }: {
  taskId: string;
  initialSerial?: string;
  canQuality: boolean;
  canDecide: boolean;
  instruments: ProductionInstrument[];
  /** Реестр приборов не загрузился (окно замера говорит об этом). */
  instrumentsError?: boolean;
  /** Коробки задания партией на доске — «Принять коробку…» открывает окно ОТК коробки. */
  batches?: QcBoardGroup[];
  close: () => void;
  /** Для окна изделия: срок отгрузки проекта и переход в окно проекта. */
  deadlineOf?: (project: string) => string | null;
  onOpenProject?: (project: string, taskId: string, serialId: string) => void;
  onChanged: () => Promise<void> | void;
  onOpenBatch: (group: QcBoardGroup) => void;
}) {
  const [card, setCard] = useState<QcTaskCard | null>(null);
  const [loadError, setLoadError] = useState("");
  const [error, setError] = useState("");
  const [selected, setSelected] = useState(initialSerial);
  // Изделие открывается своим окном на месте карточки (`QcItemWindow`) — тем же, что с доски; ссылка с изделием — сразу им.
  const [itemOpen, setItemOpen] = useState(Boolean(initialSerial));
  // Замер с панели ВАЦ записан, пока окно изделия открыто, — оно перечитывается вместе с карточкой.
  const [refresh, setRefresh] = useState(0);
  // «Измерить» / «Перемерить» в окне изделия: ВАЦ целится в него и стоит на нём, что бы ни записалось и ни перечиталось, — на
  // кабелях может быть именно оно. Уводит цель только человек: открыл другое изделие или нажал «Дальше по очереди».
  const [aim, setAim] = useState("");
  const keepAim = (serialId: string) => setAim((current) => (current === serialId ? current : ""));
  const [deciding, setDeciding] = useState<TaskItem | null>(null);
  const [upload, setUpload] = useState<{ overview: VswrTaskOverview; serialId: string; capture: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const [issuing, setIssuing] = useState(false);
  const [issued, setIssued] = useState("");
  const [printing, setPrinting] = useState(false);
  const [accepting, setAccepting] = useState(false);
  const canPrint = useCanPrint();
  const root = useRef<HTMLDivElement>(null);
  // «Измерить КСВН на ВАЦ» в окне изделия: окно закрылось — карточка показывает панель ВАЦ, нацеленную на это изделие.
  const toVna = useRef(false);
  useEffect(() => {
    if (itemOpen || !toVna.current) return;
    toVna.current = false;
    root.current?.querySelector(".qc-vna")?.scrollIntoView?.({ block: "nearest" });
  }, [itemOpen]);

  async function load() {
    try {
      const next = await qualityApi.task(taskId);
      setCard(next);
      if (!next.items_mode) setItemOpen(false);
      setLoadError("");
      setSelected((current) => current || nextToMeasure(next, "")?.serial_id
        || next.items.find((item) => item.in_qc)?.serial_id || "");
    } catch (reason) {
      setLoadError(reason instanceof Error ? reason.message : "Карточка задания не загрузилась");
    }
  }
  useEffect(() => { void load(); }, [taskId]);

  const changed = async () => { await load(); setRefresh((value) => value + 1); await onChanged(); };

  async function passport(item: TaskItem) {
    if (!card) return;
    setError("");
    // По изделиям — паспорт принятого изделия на принтер ОТК через ERP; партия — печать браузера, как раньше.
    if (card.items_mode && item.state === "accepted") return printPassports([item]);
    // Изделие без замера КСВН (жгут, провод, сборка «КСВН не проверять») — PDF паспорта из архива ERP.
    if (!measures) { window.open(productionApi.vswrPassportPdfUrl(card.task.id, item.position), "_blank", "noopener"); return; }
    try { printCoaxPassport(await productionApi.vswrPassport(card.task.id, item.position)); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Паспорт не получен"); }
  }
  /** «Печать паспортов задания» (все принятые) или паспорт одного изделия — на принтер ОТК, двусторонним листом. */
  async function printPassports(items: TaskItem[] | null) {
    if (!card || printing) return;
    setPrinting(true); setError(""); setIssued("");
    try {
      if (items && items.length === 1) {
        const { job } = await qualityApi.printPassport(card.task.id, items[0].position, crypto.randomUUID());
        setIssued(`Паспорт ${itemNumber(items[0])} отправлен на принтер «${job.printer}»`);
      } else {
        const result = await qualityApi.printTaskPassports(card.task.id, crypto.randomUUID());
        setIssued(`Паспорта отправлены на принтер «${result.jobs[0]?.printer ?? ""}»: ${result.items.length} шт`);
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Паспорта не отправлены на печать");
    } finally {
      setPrinting(false);
    }
  }
  /** «Принять по выборке · N шт» / «Принять партию без проверки · N шт»: одно действие на задание, версия — с экрана. */
  async function acceptBatch() {
    if (!card || accepting) return;
    setAccepting(true); setError(""); setIssued("");
    try {
      const result = await qualityApi.acceptBatch(card.task.id, card.task.version);
      const none = card.otk_control?.mode === "none";
      setIssued(`${none ? "Партия принята без проверки" : "Принято по выборке"}: ${result.accepted} шт${result.passport === "printed" ? " · паспорт на партию отправлен на принтер ОТК" : ""}`);
      await changed();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Партия не принята");
    } finally {
      setAccepting(false);
    }
  }
  /** «Паспорт на партию» — на принтер паспортов ОТК тем же путём, что паспорт изделия. */
  async function printBatchPassport() {
    if (!card?.batch_passport || printing) return;
    setPrinting(true); setError(""); setIssued("");
    try {
      const { job } = await qualityApi.printBatchPassport(card.task.id, crypto.randomUUID());
      setIssued(`Паспорт ${card.batch_passport.number} отправлен на принтер «${job.printer}»${acceptedOf ? ` — ${acceptedOf}` : ""}`);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Паспорт на партию не отправлен на печать");
    } finally {
      setPrinting(false);
    }
  }
  /** «Выдать заводские номера» (#1073): номера FRX.<проект>.<изделие>.<k> изделиям задания без них — до печати этикеток. */
  async function issueNumbers() {
    if (!card || card.task.version === undefined) return;
    setIssuing(true); setError(""); setIssued("");
    try {
      const result = await productionApi.issueFactoryNumbers(card.task.id, card.task.version);
      const numbers = result.serials.map((row) => row.factory_number);
      setIssued(result.issued ? `Заводские номера выданы: ${numbers[0]} … ${numbers[numbers.length - 1]}` : "Заводские номера уже были выданы");
      await changed();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Заводские номера не выданы");
    } finally {
      setIssuing(false);
    }
  }
  async function decide(disposition: QcDisposition, act: string) {
    if (!deciding) return;
    setBusy(true);
    setError("");
    try {
      await qualityApi.dispose(deciding.serial_id, deciding.review_version, disposition, act);
      setDeciding(null);
      await changed();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Решение не записано");
    } finally {
      setBusy(false);
    }
  }

  /** Плитка: КБ по изделиям — окно изделия; партия по изделиям не решается — плитка только выбирает, что мерить. */
  function openItem(serialId: string) { keepAim(serialId); setSelected(serialId); setItemOpen(Boolean(card?.items_mode)); }

  const title = card ? taskTitle(card.task) : "задание";
  const aimed = aim ? card?.items.find((item) => item.serial_id === aim) ?? null : null;
  const queued = !card ? null : aim ? nextToMeasure({ ...card, items: card.items.filter((item) => item.serial_id !== aim) }, "") : nextToMeasure(card, selected);
  const next = aim ? aimed : queued;
  const recorded = aim ? card?.measurements.filter((entry) => entry.serial_id === aim).sort((left, right) => right.measured_at.localeCompare(left.measured_at))[0] : undefined;
  const measures = Boolean(card?.vswr && card.vswr.mode !== "none");
  // Выборка «1 из N»: паспорт изделия вне выборки — по записанному замеру выборки партии (как в прежних «Замерах КСВН»).
  const sampleMeasured = Boolean(card?.items.some((item) => item.in_sample && item.vswr));
  // Паспорт — только принятому ОТК изделию, во всех режимах (владелец 03.12.2026): ни годный замер, ни замер образца его не дают.
  // Сервер (#1289) отдаёт `passport_available` только принятым; нет признака — нет паспорта, как на стенде и в окне коробки.
  const passportReady = (item: TaskItem) => (item.state === "accepted" || Boolean(item.accepted_by_sample)) && item.passport_available === true && !item.vswr_gap;
  const otk = card?.otk_control;
  const otkMode = otk && otk.mode !== "all" ? otk : null;
  const batchPassport = card?.batch_passport ?? null;
  const acceptCount = card?.accept_batch_count ?? 0;
  const accepted = card?.items_mode ? card.items.filter((item) => item.state === "accepted").length : 0;
  /** Паспорт партии, пока кто-то ждёт ОТК, — не на всю партию: «принято 4 из 8». */
  const acceptedOf = card && accepted > 0 && card.items.some((item) => item.state === "waiting" || item.state === "open") ? `принято ${accepted} из ${card.items.length}` : "";
  async function openUpload(item: TaskItem, capture: boolean) {
    if (!card) return;
    setError("");
    try { setUpload({ overview: await productionApi.vswrTask(card.task.id), serialId: item.serial_id, capture }); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Задание на замер не загрузилось"); }
  }
  const uploadRow = upload?.overview.serials.find((row) => row.serial_id === upload.serialId);
  const uploadItem = card?.items.find((item) => item.serial_id === upload?.serialId);
  const columns: DataColumn<Measurement>[] = [
    { key: "number", title: "Изделие", value: (row) => row.number },
    { key: "date", title: "Дата", value: (row) => row.measured_at, render: (row) => formatMoment(row.measured_at) },
    { key: "max", title: "Макс. КСВН", numeric: true, value: (row) => row.max_vswr, render: (row) => vswr2(row.max_vswr) },
    { key: "mhz", title: "Частота, МГц", numeric: true, value: (row) => row.max_vswr_mhz, render: (row) => num(row.max_vswr_mhz, 0) },
    { key: "verdict", title: "Вердикт", value: (row) => row.verdict_name, filter: true },
    { key: "instrument", title: "СИ", value: (row) => row.instrument },
    { key: "inspector", title: "Контролёр", value: (row) => row.inspector },
    { key: "file", title: "Файл", value: () => "", render: (row) => <a className="link-button" href={productionApi.vswrFileUrl(row.id)} download
      aria-label={`Файл замера ${row.number} ${formatMoment(row.measured_at)}`}>Файл</a> },
  ];

  return <PageWindow label={`ОТК · ${title}`} size="table" close={close}>
    <div ref={root} className="panel qc-task">
      {!card && !loadError && <div className="empty">Загрузка карточки задания…</div>}
      {loadError && <div className="error-banner" role="alert">{loadError}</div>}
      {card && <>
        <div className="manual-stock-head qc-task-head">
          <h2 title={`Задание ${card.task.number}`}>{title}</h2>
          <span className="qc-task-name">{card.task.name}</span>
          {canQuality && card.without_numbers > 0 && <button type="button" className="secondary small" disabled={issuing}
            onClick={() => void issueNumbers()}>{issuing ? "Выдаю номера…" : "Выдать заводские номера"}</button>}
          {accepted > 0 && canPrint && measures && !batchPassport && <span className="qc-print-all">
            <button type="button" className="secondary small" disabled={printing} onClick={() => void printPassports(null)}>
              {printing ? "Отправляю…" : `Печать паспортов задания · ${accepted} шт`}</button>
            <small className="muted">двусторонняя печать</small>
          </span>}
          <button type="button" className="secondary small qcw-x" aria-label="Закрыть" onClick={close}>×</button>
        </div>
        <p className="qc-task-sub">{[otkMode && !otkMode.escalated ? `ОТК: ${otkMode.text}` : "", normText(card.norm), card.vswr ? vswrProgressText({ ...card.vswr, norm_vswr_max: null }).replace(/^КСВН · /, "") : "", card.control,
          card.etk.revision != null ? `ЭТК ред. ${card.etk.revision}` : "", card.handed_at ? `сдано ${formatMoment(card.handed_at)}` : ""]
          .filter(Boolean).join(" · ")}</p>
        {otkMode?.escalated && <div className="warning-inline" role="alert">
          Выборка не прошла — сплошной контроль{otkMode.escalation_reason ? `: ${otkMode.escalation_reason.replace(/^Сплошной контроль: /, "")}` : ""}</div>}
        {(card.can_accept_batch || batchPassport?.available) && <div className="qc-task-batches qc-otk-actions">
          {card.can_accept_batch && canQuality && <button type="button" className="primary small" disabled={accepting} onClick={() => void acceptBatch()}>
            {accepting ? "Принимаю…" : otkMode?.mode === "none" ? `Принять партию без проверки · ${acceptCount} шт` : `Принять по выборке · ${acceptCount} шт`}</button>}
          {batchPassport?.available && <span className="qc-print-all">
            <b className="tabular">Паспорт на партию {batchPassport.number}</b>
            <span className="muted">{batchPassport.quantity} шт{acceptedOf && ` · ${acceptedOf}`}</span>
            {batchPassport.pdf_url && <a className="link-button" href={batchPassport.pdf_url} target="_blank" rel="noopener">Открыть PDF</a>}
            {canPrint && <button type="button" className="secondary small" disabled={printing} onClick={() => void printBatchPassport()}>
              {printing ? "Отправляю…" : "Печать на принтер ОТК"}</button>}
          </span>}
        </div>}
        {error && <div className="error-banner" role="alert">{error}</div>}
        {issued && <div className="success-banner" role="status">{issued}</div>}
        {batches.length > 0 && <div className="qc-task-batches">
          {batches.map((group) => group.box && <button key={group.key} type="button" className="secondary small" disabled={!canQuality}
            onClick={() => onOpenBatch(group)}>Принять коробку {group.box.code ?? group.box.number} · {group.box.available} шт</button>)}
        </div>}
        <div className="qc-tiles" role="list" aria-label="Изделия задания">
          {card.items.map((item) => {
            const mark = STATE_MARKS[item.state];
            const number = itemNumber(item);
            return <div key={item.serial_id} role="listitem" className={`qc-tile ${mark.tone}${item.serial_id === selected ? " selected" : ""}`}>
              <button type="button" className="qc-tile-open" aria-pressed={item.serial_id === selected} aria-label={`${number} — ${mark.label}`}
                aria-haspopup={card.items_mode ? "dialog" : undefined} onClick={() => openItem(item.serial_id)}>
                <b className="tabular">{number}</b>
                {item.factory_number && <small className="muted">позиция {item.position}</small>}
                <span>{item.state_name}{item.attempt > 1 ? ` · попытка ${item.attempt}` : ""}</span>
                {item.auto_accept_note && <small className="tone-warn" title={item.auto_accept_note}>автоприёмки нет — примите вручную</small>}
                {otkMode && !otkMode.escalated && item.otk_sample && <span className="qc-tile-sample">образец</span>}
                {otkMode && !item.otk_sample && item.sample_of && <small className="muted">{item.accepted_by_sample ? "Принято по выборке" : `по образцу ${item.sample_of}`}</small>}
                {item.vswr_gap && item.state !== "accepted" ? <span className="tone-warn">{item.vswr_gap}</span> : null}
                <span className={`tabular ${item.vswr ? vswrTone(item.vswr) : "muted"}`}>{item.vswr_gap && item.state !== "accepted" ? "" : item.vswr ? `КСВН ${vswr2(item.vswr.max_vswr)}` : measures && item.in_sample ? "КСВН —" : ""}</span>
                {/* 03.12.2026: замер до предела стенда — оговорка рядом с КСВН (ревью #1261). */}
                {item.vswr?.stand_note && <small className="muted">{item.vswr.stand_note}</small>}
              </button>
              {/* Партия: замер изделия из выборки — с ВАЦ или из файла, прямо из плитки (решения по изделию нет). */}
              {!card.items_mode && measures && canQuality && item.in_sample && item.state !== "rework" && <span className="qc-tile-actions">
                <button type="button" className="secondary small" aria-label={`Снять с ВАЦ ${number}`} onClick={() => void openUpload(item, true)}>Снять с ВАЦ</button>
                <button type="button" className="link-button" aria-label={`Замер из файла ${number}`} onClick={() => void openUpload(item, false)}>Из файла…</button>
              </span>}
              {!batchPassport && (measures ? passportReady(item) : Boolean(item.passport_available) && !item.vswr_gap) && canPrint && <button type="button" className="secondary small"
                aria-label={`Паспорт ${number}`} onClick={() => void passport(item)}>Паспорт</button>}
              {item.state === "rejected" && canDecide && <button type="button" className="secondary small"
                aria-label={`Решение по браку ${number}`} onClick={() => setDeciding(item)}>Решение…</button>}
            </div>;
          })}
        </div>
        {measures && canQuality && <div className="qc-task-next">
          {aimed ? <>
            <span>ВАЦ запишет замер изделию: <button type="button" className="link-button tabular" onClick={() => openItem(aimed.serial_id)}>{itemNumber(aimed)}</button>
              {aimed.state !== "waiting" && aimed.state !== "open" && <span className="muted"> · {aimed.state_name}</span>}
              {recorded && <span className="muted" role="status"> · последний замер: {formatMoment(recorded.measured_at)}, КСВН {vswr2(recorded.max_vswr)}</span>}</span>
            {queued && <button type="button" className="secondary small" onClick={() => { setAim(""); setSelected(queued.serial_id); }}>Дальше по очереди: {itemNumber(queued)}</button>}
          </> : next ? <span>Следующее: <button type="button" className="link-button tabular" onClick={() => openItem(next.serial_id)}>{itemNumber(next)}</button></span>
            : <span className="muted">{nothingToMeasure(card)}</span>}
        </div>}
        {measures && <QcVnaPanel taskId={card.task.id} canEdit={canQuality} onMeasured={() => void changed()}
          target={next ? { serialId: next.serial_id, number: next.factory_number || next.serial_number, label: itemNumber(next) } : null} />}
        {card.measurements.length > 0 && <details className="qc-history" open={!card.items_mode}>
          <summary>Замеры КСВН задания: {card.measurements.length}</summary>
          <DataTable label="Замеры КСВН задания" storageKey="quality-task-measurements" rows={card.measurements} columns={columns}
            rowKey={(row) => row.id} exportName={`Замеры КСВН ${title}`} emptyText="Замеров нет." />
        </details>}
      </>}
    </div>
    {itemOpen && selected && card?.items_mode && <QcItemWindow replace serialId={selected} canQuality={canQuality} instruments={instruments} instrumentsError={instrumentsError}
      sampleOf={card.items.find((item) => item.serial_id === selected)?.sample_of ?? ""} deadlineOf={deadlineOf} onOpenProject={onOpenProject} onSerial={(serialId, byHand) => { setSelected(serialId); if (byHand) keepAim(serialId); }} refreshKey={refresh}
      close={() => setItemOpen(false)} onChanged={changed} onMeasure={measures ? () => { setAim(selected); setItemOpen(false); toVna.current = true; } : undefined} />}
    {deciding && card && <QcDecisionWindow group={{ key: `task:${card.task.id}`, column: "rejected", kind: "items", task: card.task, control: "",
      handed_at: null, vswr: null, items: [deciding] }} item={deciding} busy={busy} error={error}
      close={() => { if (!busy) setDeciding(null); }} submit={decide} />}
    {upload && uploadRow && uploadItem && <VswrUploadWindow task={upload.overview.task} norm={upload.overview.norm} row={uploadRow}
      label={itemNumber(uploadItem)} instruments={instruments} capture={upload.capture} flow={false} registryNote={instrumentsError ? "Список приборов не загрузился — замер можно загрузить только прибором, который назван в задании" : undefined} close={() => setUpload(null)}
      onSaved={changed} nextLabel="" canReject={false} onReject={() => undefined} />}
  </PageWindow>;
}
