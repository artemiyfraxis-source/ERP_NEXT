import { useEffect, useRef, useState, type DragEvent } from "react";
import { productionApi, type ProductionInstrument, type VswrPreview, type VswrSerialRow, type VswrTaskOverview } from "./api";
import { formatNumber, formatRecordedDay, plural } from "./format";
import { isUsable, isVectorAnalyser } from "./instrumentKind";
import { PageWindow } from "./PageWindow";
import { qualityApi } from "./qualityApi";
import { RemeasurePresets } from "./RemeasureReason";
import { FILE_ACCEPT, readBase64 } from "./VswrSection";
import { incompleteText, isIncomplete } from "./vswrIncomplete";
import "./QcBatchFilesWindow.css";

/* «Замеры КСВН партии» (макет 03 обхода ОТК 09.12.2026): несколько файлов ВАЦ разом. Изделие берётся из имени файла
   (заводской номер или «КБ1.5»), ничего не угадывается: файл без номера, с номером двух изделий или второй файл на то же
   изделие ждёт выбора в строке и не пишется. Вердикт каждой строки — с сервера ДО записи (`/vswr/preview`: тот же путь,
   что запись, без фиксации); запись — тем же «Загрузить замер» по файлу. Прибор выбирается один раз и запоминается.
   Решения (годен / брак) окно не принимает — замер записывается, решение — в карточке изделия.
   Повторный обход 10.12.2026: КБ без нормы или без её полосы файлы не грузит (окно было тупиком: «Укажите полосу», а поля
   нет) — причина и ссылка на ЭТК; файл с номером другого изделия, изделие которому выбрано руками, пишется только отмеченным
   галочкой; после записи — итог (записано, принято ОТК по замеру, ждут «Годно») и «Готово».
   Обход 26.12.2026: файл, имя которого называет другое изделие, не записывает сервер (`vswr_file_name.py`) — окно показывает отказ;
   номера в имени нет — галочка идёт на сервер подтверждением; замер, не покрывший полосу, — «неполный», а не «не годно». */

const LOOKALIKE: Record<string, string> = { A: "А", B: "В", C: "С", E: "Е", H: "Н", K: "К", M: "М", O: "О", P: "Р", T: "Т", X: "Х", Y: "У" };
const VNA_KEY = "erp-quality-batch-vna";

/** Ключ сравнения номеров: без регистра, латиница-двойник — кириллицей («KB1» → «КБ1», как ключ кода коробки), пробелы и
 *  подчёркивания — один разделитель (граница номера). */
export function numberKey(text: string): string {
  return text.toUpperCase().replace(/[A-Z]/g, (char) => LOOKALIKE[char] ?? char).replaceAll("Ё", "Е").replace(/[\s_]+/g, " ")
    .replace(/КВ(?=\d)/g, "КБ");
}

/** Номер стоит в имени целиком: перед ним не буква и не цифра, после — не цифра («КБ1.5» не находится в «КБ1.50»). */
function contains(stem: string, needle: string): boolean {
  for (let at = stem.indexOf(needle); at >= 0; at = stem.indexOf(needle, at + 1)) {
    const before = stem[at - 1] ?? "", after = stem[at + needle.length] ?? "";
    if (!/[0-9A-ZА-Я]/.test(before) && !/[0-9]/.test(after)) return true;
  }
  return false;
}

/** В имени есть номер проекта («FRX.…», «830К.…»): тогда изделие узнаётся только по полному номеру. */
const PROJECT_PREFIX = /FRХ|\d+К(?:[^А-Я]|$)/;

/** Номер проекта в имени файла или в заводском номере: «FRX.716К.1.КБ1.3.s2p» → «716К.1»; нет — "". */
export function projectOf(text: string): string {
  return /(?:^|[^\dА-Я])(\d+К(?:\.\d+)?)(?![\dА-Я])/.exec(numberKey(text.replace(/\.[^.]+$/, "")))?.[1] ?? "";
}

/** ЭТК проекта — «Техкарты проектов» с фильтром по проекту (там норма КСВН КБ: норма заказчика и «Контроль КСВН»). */
export const etkHref = (project: string) => `?section=techcards&project=${encodeURIComponent(project)}`;

/** Почему замеры КБ файлами не загружаются; "" — загружаются. Окно судит файл по норме ЭТК и её полосе: ЭТК «КСВН не
 *  проверять» (708К., владелец 19.11: нет переходников к ВАЦ) — мерить нечего; норма не установлена или без полосы — судить
 *  не по чему, а полосу окно не спрашивает (её задаёт ЭТК). Приёмки и паспорта отсюда нет. */
export function vswrFilesRefusal(norm: { status: string; reason?: string; band_mhz?: [number | null, number | null] | null } | null | undefined,
  control?: string): string {
  if (control === "none") return "по ЭТК КСВН не проверяется";
  if (!norm) return "";
  if (norm.status !== "ok") return `норма КСВН в ЭТК не установлена${norm.reason ? ` (${norm.reason})` : ""}`;
  if (norm.band_mhz?.[0] == null || norm.band_mhz?.[1] == null) return "в норме КСВН ЭТК нет полосы замера";
  return "";
}

/** Изделие по имени файла (ревью #1326: годный файл чужого изделия принял бы его и напечатал паспорт без замера):
 *  - в имени есть номер проекта — только полный заводской номер изделия ТОЧНО («FRX.831К.1.КБ1.5» в окне 830К.1 — нет);
 *  - номер ERP «ПЗ-0004-0003» — тоже полный;
 *  - хвост «КБ1.5» — только если в имени нет номера проекта вовсе.
 *  `null` — не сопоставлено (строка ждёт явного выбора изделия), `"ambiguous"` — подходит к нескольким. */
export function matchFile(fileName: string, rows: Array<Pick<VswrSerialRow, "position" | "factory_number" | "serial_number">>): number | null | "ambiguous" {
  const stem = numberKey(fileName.replace(/\.[^.]+$/, ""));
  const prefixed = PROJECT_PREFIX.test(stem);
  const found = new Set<number>();
  for (const row of rows) {
    const full = [row.factory_number ?? "", row.serial_number].filter(Boolean).map(numberKey);
    const tail = /(?:^|\.)(КБ\d+\.\d+)$/i.exec(row.factory_number ?? "")?.[1];
    if (full.some((needle) => contains(stem, needle)) || (!prefixed && tail && contains(stem, numberKey(tail)))) found.add(row.position);
  }
  if (found.size > 1) return "ambiguous";
  return found.size ? [...found][0] : null;
}

/** `question` — сервер не узнал изделие в имени файла: запишет только с подтверждением, галочкой строки. */
type Check = { state: "idle" } | { state: "checking" } | { state: "ok" | "recorded"; preview: VswrPreview; question?: string } | { state: "refused"; error: string };
/** `ticked` — галочка «записать»: по умолчанию стоит у строки, изделие которой узнано по имени файла. Изделие, выбранное руками
 *  (`matched: "picked"` — файл без номера, с номером двух изделий, другого изделия или второй на то же), пишется только с
 *  галочкой, поставленной самим (ревью #1351: одна строгость для всех ручных). `foreign` — в имени номер другого изделия. */
type Row = { key: string; file: File; position: number | null; matched: "file" | "none" | "foreign" | "ambiguous" | "picked"; check: Check; ticked?: boolean;
  foreign?: boolean; written?: string; failed?: string };
/** Записанный замер для итога: изделие и вердикт сервера по записи (не предпросмотра). */
type Written = { serialId: string; verdict: string; incomplete: boolean };
/** Записывать ли строку: как отметил контролёр; сама отмечена только та, чьё изделие узнано по имени файла и чей замер полный. */
const isTicked = (row: Row) => row.ticked ?? (row.matched !== "picked" && row.check.state === "ok" && !row.check.question && !isIncomplete(row.check.preview));
/** Не больше двух проверок разом: файл до 6 МБ разбирается на сервере. */
const IN_FLIGHT = 2;

const vswr2 = (value: number) => formatNumber(value, { digits: 2, minDigits: 2 });
const mhz = (value: number | null | undefined) => (value == null ? "" : formatNumber(value, { digits: 0 }));
const savedVna = () => { try { return localStorage.getItem(VNA_KEY) ?? ""; } catch { return ""; } };

export function QcBatchFilesWindow({ taskId, label, instruments, close, onSaved }: {
  taskId: string;
  /** «830К.1 · КБ1» — заголовок окна. */
  label: string;
  instruments: ProductionInstrument[];
  close: () => void;
  /** Записано: строка итога для рабочего места и перечитать КБ. */
  onSaved: (message: string) => Promise<void> | void;
}) {
  const analysers = instruments.filter((item) => item.kind === "Средство измерений" && isVectorAnalyser(item) && isUsable(item));
  const [overview, setOverview] = useState<VswrTaskOverview | null>(null);
  const [loadError, setLoadError] = useState("");
  // Прибор — только явный выбор контролёра (запомненный с прошлой партии); «первый в списке» не подставляется (QUALITY-01).
  const [instrumentId, setInstrumentId] = useState(() => { const id = savedVna(); return analysers.some((item) => item.id === id) ? id : ""; });
  const [rows, setRows] = useState<Row[]>([]);
  const [reason, setReason] = useState("");
  // Причина уходит на проверку по уходу из поля или после паузы в наборе — не на каждую букву.
  const [reasonCommitted, setReasonCommitted] = useState("");
  useEffect(() => { const timer = setTimeout(() => setReasonCommitted(reason.trim()), 700); return () => clearTimeout(timer); }, [reason]);
  const [writing, setWriting] = useState(false);
  const [written, setWritten] = useState<Written[]>([]);
  // Сколько годных записанных изделий ОТК уже принял по замеру (воркер очереди, `otk_passport_print`): null — ещё смотрю.
  const [acceptedNow, setAcceptedNow] = useState<number | null>(null);
  const [confirmClose, setConfirmClose] = useState(false);
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const seq = useRef(0);
  const checkSeq = useRef<Record<string, number>>({});
  const checkedWith = useRef<Record<string, string>>({});
  const queue = useRef<string[]>([]);
  const inFlight = useRef(0);
  // Окно закрыли — ответ, пришедший после, ничего нового не начинает: ни проверки, ни записи.
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const live = useRef({ rows: [] as Row[], instrumentId: "", reason: "" });

  useEffect(() => {
    let live = true;
    productionApi.vswrTask(taskId).then((value) => { if (live) setOverview(value); })
      .catch((reason) => { if (live) setLoadError(reason instanceof Error ? reason.message : "Изделия задания не загрузились"); });
    return () => { live = false; };
  }, [taskId]);

  const serials = overview?.serials ?? [];
  const serialAt = (position: number | null) => serials.find((row) => row.position === position);
  const taken = new Map<number, number>();
  for (const row of rows) if (row.position != null && !row.written) taken.set(row.position, (taken.get(row.position) ?? 0) + 1);
  const duplicate = (row: Row) => row.position != null && (taken.get(row.position) ?? 0) > 1;
  const needsReason = (row: Row) => (serialAt(row.position)?.attempts ?? 0) > 0;
  const reasonNeeded = rows.some((row) => row.position != null && !row.written && needsReason(row));
  live.current = { rows, instrumentId, reason: reasonCommitted };
  /** Что проверка строки учитывает: изделие, прибор и — только у изделий с прежним замером — причину. */
  const inputsOf = (row: Row) => `${row.position}|${instrumentId}|${needsReason(row) ? reasonCommitted : ""}`;

  const patch = (key: string, change: Partial<Row>) => setRows((current) => current.map((row) => (row.key === key ? { ...row, ...change } : row)));

  async function check(key: string) {
    const row = live.current.rows.find((entry) => entry.key === key);
    const serial = row ? serialAt(row.position) : undefined;
    if (!row || !serial || row.written) return;
    const mine = (checkSeq.current[row.key] ?? 0) + 1;
    checkSeq.current[row.key] = mine;
    patch(row.key, { check: { state: "checking" }, failed: undefined });
    try {
      const answer = await productionApi.previewVswr(await payloadOf(row, serial, live.current.instrumentId, live.current.reason));
      if (checkSeq.current[row.key] !== mine) return;
      const question = (answer as { file_question?: string }).file_question;
      patch(row.key, { check: { state: answer.recorded ? "recorded" : "ok", preview: answer.measurement, ...(question ? { question } : {}) } });
    } catch (reasonError) {
      if (checkSeq.current[row.key] !== mine) return;
      patch(row.key, { check: { state: "refused", error: reasonError instanceof Error ? reasonError.message : "Файл не проверен" } });
    }
  }
  async function payloadOf(row: Row, serial: VswrSerialRow, instrument: string, remeasure: string, confirmed = false) {
    const band = overview?.norm.band_mhz;
    return {
      task_id: taskId, position: serial.position, instrument_id: instrument, file_name: row.file.name, file_base64: await readBase64(row.file),
      band_from_mhz: band?.[0] ?? null, band_to_mhz: band?.[1] ?? null,
      ...(serial.attempts > 0 && remeasure ? { remeasure_reason: remeasure } : {}),
      ...(confirmed ? { file_confirmed: true } : {}),
    };
  }
  function pump() {
    while (alive.current && inFlight.current < IN_FLIGHT && queue.current.length) {
      const key = queue.current.shift()!;
      inFlight.current += 1;
      void check(key).finally(() => { inFlight.current -= 1; pump(); });
    }
  }

  // Проверяется только строка, у которой изменилось то, от чего зависит её вердикт (изделие, прибор, причина — у изделий с
  // прежним замером); очередь — не больше двух запросов разом. Во время записи не перепроверяем.
  const signature = rows.map((row) => `${row.key}:${row.written ? "w" : inputsOf(row)}:${duplicate(row) ? "d" : ""}`).join("|");
  useEffect(() => {
    if (!overview || writing) return;
    for (const row of rows) {
      if (row.written) continue;
      if (!serialAt(row.position) || !instrumentId || duplicate(row)) {
        delete checkedWith.current[row.key];
        if (row.check.state !== "idle") patch(row.key, { check: { state: "idle" } });
        continue;
      }
      const inputs = inputsOf(row);
      if (checkedWith.current[row.key] === inputs) continue;
      checkedWith.current[row.key] = inputs;
      checkSeq.current[row.key] = (checkSeq.current[row.key] ?? 0) + 1;   // ответ прежней проверки больше не нужен
      if (!queue.current.includes(row.key)) queue.current.push(row.key);
      if (row.check.state !== "checking") patch(row.key, { check: { state: "checking" } });
    }
    pump();
  }, [overview, signature, writing]);

  function addFiles(list: FileList | File[] | null) {
    if (!list || refusal) return;
    const added: Row[] = Array.from(list).map((file) => {
      const found = matchFile(file.name, serials);
      const foreign = found == null && PROJECT_PREFIX.test(numberKey(file.name.replace(/\.[^.]+$/, "")));
      return { key: `f${++seq.current}`, file, position: typeof found === "number" ? found : null,
        matched: found === "ambiguous" ? "ambiguous" : found != null ? "file" : foreign ? "foreign" : "none", foreign, check: { state: "idle" } };
    });
    setRows((current) => [...current, ...added]);
  }
  function drop(event: DragEvent) {
    event.preventDefault(); setDragging(false);
    addFiles(event.dataTransfer?.files ?? null);
  }
  function pickInstrument(id: string) {
    setInstrumentId(id);
    if (id) { try { localStorage.setItem(VNA_KEY, id); } catch { /* the choice still works without storage */ } }
  }

  const ready = rows.filter((row) => !row.written && row.check.state === "ok" && !duplicate(row) && isTicked(row));
  const checking = rows.some((row) => row.check.state === "checking");
  const pending = rows.filter((row) => !row.written);
  const matchedCount = pending.filter((row) => row.position != null && !duplicate(row)).length;
  const good = ready.filter((row) => row.check.state === "ok" && row.check.preview.verdict === "pass").length;
  const partial = ready.filter((row) => row.check.state === "ok" && isIncomplete(row.check.preview)).length;
  const bad = ready.length - good - partial;
  const skipped = pending.length - ready.length;

  async function writeAll() {
    if (writing || checking || !ready.length) return;
    setWriting(true);
    const done: Written[] = [];
    for (const row of ready) {
      const serial = serialAt(row.position);
      if (!serial) continue;
      if (!alive.current) return;
      try {
        // Итог — по ответу записи: что сервер записал и как судил, а не что показал предпросмотр.
        const answer = await productionApi.uploadVswr(await payloadOf(row, serial, instrumentId, reasonCommitted,
          row.check.state === "ok" && Boolean(row.check.question)));
        done.push({ serialId: serial.serial_id, verdict: answer.measurement?.verdict ?? "", incomplete: isIncomplete(answer.measurement) });
        patch(row.key, { written: "записан" });
      } catch (reasonError) {
        patch(row.key, { failed: reasonError instanceof Error ? reasonError.message : "Замер не записан" });
      }
    }
    setWriting(false);
    if (!done.length) return;
    const all = [...written, ...done];
    setWritten(all);
    await onSaved(`Записано ${done.length} ${plural(done.length, ["замер", "замера", "замеров"])} КСВН · ${label}`);
    void countAccepted(all);
  }
  /** Годный замер принимает изделие в ОТК сам — после записи, воркером очереди, если чек-лист больше ничего не ждёт.
   *  Итог смотрит карточку задания несколько раз за ~3 с; кто не принят — ждёт «Годно» в карточке изделия. */
  async function countAccepted(all: Written[]) {
    const passed = new Set(all.filter((entry) => entry.verdict === "pass").map((entry) => entry.serialId));
    setAcceptedNow(null);
    if (!passed.size) { setAcceptedNow(0); return; }
    let count = 0;
    for (const wait of [0, 1500, 1500]) {
      if (wait) await new Promise((resolve) => setTimeout(resolve, wait));
      if (!alive.current) return;
      try {
        const card = await qualityApi.task(taskId);
        count = card.items.filter((item) => passed.has(item.serial_id) && item.state === "accepted").length;
      } catch { break; }
      if (count === passed.size) break;
    }
    setAcceptedNow(count);
  }
  /** «Загрузить ещё файлы»: записанные строки уходят из таблицы (итог остаётся), выбор файлов — сразу. */
  function loadMore() {
    setRows((current) => current.filter((row) => !row.written));
    fileInput.current?.click();
  }

  const tryClose = () => { if (writing) return; if (pending.length) setConfirmClose(true); else close(); };
  const norm = overview?.norm;
  const normText = norm && norm.status === "ok" && norm.vswr_max != null
    ? `норма ≤ ${vswr2(norm.vswr_max)}${norm.band_mhz?.[0] != null && norm.band_mhz[1] != null ? ` в полосе ${mhz(norm.band_mhz[0])}–${mhz(norm.band_mhz[1])} МГц` : ""}`
    : norm ? `норма не установлена${norm.reason ? ` (${norm.reason})` : ""}` : "";
  const chosen = analysers.find((item) => item.id === instrumentId);
  const refusal = overview ? vswrFilesRefusal(overview.norm, overview.control?.mode) : "";
  const project = overview?.task.project ?? "";
  /** Файл с номером другого изделия, изделие выбрано руками: что в имени и что выбрано — словами в строке. */
  function foreignText(row: Row): string {
    const serial = serialAt(row.position);
    const number = serial?.factory_number || serial?.serial_number || "";
    const inFile = projectOf(row.file.name);
    const chosenProject = projectOf(serial?.factory_number ?? "") || project;
    return inFile && chosenProject && inFile !== chosenProject
      ? `в имени файла проект ${inFile}, вы выбрали изделие ${number} — проверьте и отметьте галочку`
      : `в имени файла номер другого изделия, вы выбрали ${number} — проверьте и отметьте галочку`;
  }
  const passedTotal = written.filter((entry) => entry.verdict === "pass").length;
  const incompleteTotal = written.filter((entry) => entry.incomplete).length;
  const failedTotal = written.filter((entry) => entry.verdict === "fail" && !entry.incomplete).length;
  // «На границе» / ждёт подтверждения контролёра: решение — в карточке изделия.
  const heldTotal = written.length - passedTotal - failedTotal - incompleteTotal;

  return <PageWindow label={`Замеры КСВН партии · ${label}`} size="table" close={tryClose} replace>
    <div className="panel qcbf" onDragOver={(event) => { event.preventDefault(); setDragging(true); }} onDragLeave={() => setDragging(false)} onDrop={drop}>
      <header className="qcw-head">
        <h2>Замеры КСВН партии · {label}</h2>
        <span className="qcw-sub">{normText}</span>
        <button type="button" className="secondary qcw-x" aria-label="Закрыть" disabled={writing} onClick={tryClose}>×</button>
      </header>
      <div className="qcw-body">
        {loadError && <p className="error-banner" role="alert">{loadError}</p>}
        {refusal ? <div className="warning-inline qcbf-refusal" role="status">
          <p><b>Замеры файлами не загружаются:</b> {refusal}.</p>
          <p>Окно судит замер по норме ЭТК и её полосе; принять изделие или выдать паспорт отсюда нельзя.
            {project && <> <a className="link-button" href={etkHref(project)} target="_blank" rel="noopener">Открыть ЭТК {project}</a></>}</p>
        </div> : <>
        {written.length > 0 && <div className="qcbf-result" role="status" aria-label="Итог записи">
          <p><b>Записано {written.length} {plural(written.length, ["замер", "замера", "замеров"])} КСВН.</b></p>
          {passedTotal > 0 && <p>Годных {passedTotal}: {acceptedNow == null ? "смотрю, кого ОТК принял по замеру…"
            : <>принято в ОТК по замеру — <b className="tone-ok tabular">{acceptedNow}</b>{passedTotal - acceptedNow > 0
              && <>; ждут «Годно» в карточке изделия — <b className="tone-warn tabular">{passedTotal - acceptedNow}</b> (в чек-листе есть другие проверки)</>}</>}</p>}
          {failedTotal > 0 && <p>Не годных <b className="tone-danger tabular">{failedTotal}</b>: решение «Брак…» — в карточке изделия.</p>}
          {incompleteTotal > 0 && <p>Неполных <b className="tone-warn tabular">{incompleteTotal}</b>: файл не покрыл полосу нормы — снимите замер заново.</p>}
          {heldTotal > 0 && <p>Ждут решения контролёра <b className="tone-warn tabular">{heldTotal}</b>: в карточке изделия.</p>}
        </div>}
        <div className="qcbf-bar">
          <label className="qcbf-instrument">Прибор
            <select value={instrumentId} disabled={writing} onChange={(event) => pickInstrument(event.target.value)}>
              <option value="">— выберите ВАЦ —</option>
              {analysers.map((item) => <option key={item.id} value={item.id}>{item.inventory_number} · {item.name.split(/\s+[—–]\s+/)[0]}</option>)}
            </select>
          </label>
          {chosen && <span className="muted qcbf-due">поверка до {formatRecordedDay(chosen.verification_due) || "—"}</span>}
          {!analysers.length && <span className="tone-warn">Нет действующего ВАЦ в реестре СИ</span>}
          <span className="sp" />
          <div className={`qcbf-drop${dragging ? " on" : ""}`}>
            Перетащите файлы замеров сюда или <button type="button" className="link-button" disabled={writing || !overview} onClick={() => fileInput.current?.click()}>выберите</button>
            <input ref={fileInput} type="file" multiple hidden accept={FILE_ACCEPT} aria-label="Файлы замеров партии"
              onChange={(event) => { addFiles(event.target.files); event.target.value = ""; }} />
          </div>
        </div>
        {reasonNeeded && <div className="qcbf-reason">
          <label>Причина повторного измерения (изделия, у которых замер уже есть)
            <input value={reason} maxLength={500} autoComplete="off" disabled={writing} onChange={(event) => setReason(event.target.value)}
              onBlur={() => setReasonCommitted(reason.trim())} /></label>
          <RemeasurePresets reason={reason} onPick={(text) => { setReason(text); setReasonCommitted(text.trim()); }} />
        </div>}
        {!rows.length ? <p className="empty qcbf-empty">Файлы ещё не выбраны. Изделие берётся из имени файла: «FRX.830К.1.КБ1.5.s1p» или «КБ1.5.csv».</p>
          : <div className="qcp-table qcbf-table"><table aria-label="Файлы замеров партии">
            <colgroup><col className="c-cb" /><col className="c-file" /><col className="c-item" /><col className="c-num" /><col className="c-num" /><col className="c-verdict" /><col /><col className="c-x" /></colgroup>
            <thead><tr><th scope="col" aria-label="Записать" /><th scope="col">Файл</th><th scope="col">Изделие</th><th scope="col" className="num">Макс. КСВН</th><th scope="col" className="num">на частоте, МГц</th>
              <th scope="col">Вердикт</th><th scope="col">Что будет записано</th><th scope="col" aria-label="Убрать" /></tr></thead>
            <tbody>{rows.map((row) => {
              const preview = row.check.state === "ok" || row.check.state === "recorded" ? row.check.preview : null;
              const twice = duplicate(row);
              const asked = row.check.state === "ok" ? row.check.question : undefined;
              const partialRow = isIncomplete(preview) ? incompleteText(preview?.verdict_reason, preview?.band_mhz) : "";
              let what: string;
              let tone = "";
              if (row.written) { what = "записан"; tone = "tone-ok"; }
              else if (row.failed) { what = `не записан: ${row.failed}`; tone = "tone-danger"; }
              else if (row.position == null) { what = row.matched === "ambiguous" ? "номер подходит к нескольким изделиям — выберите изделие"
                : row.matched === "foreign" ? "в имени номер изделия не из этой КБ — не записывается, пока не выбрано изделие"
                : "номера изделия в имени файла нет — выберите изделие"; tone = "tone-warn"; }
              else if (twice) { what = "второй файл на это изделие — выберите другое или уберите строку"; tone = "tone-warn"; }
              else if (!instrumentId) { what = "выберите прибор"; tone = "tone-warn"; }
              else if (row.check.state === "checking" || row.check.state === "idle") what = "проверяю…";
              else if (row.check.state === "refused") { what = `не запишется: ${row.check.error}`; tone = "tone-danger"; }
              else if (row.check.state === "recorded") { what = "этот файл уже записан — повторно не пишется"; tone = "muted"; }
              else if (partialRow && !isTicked(row)) { what = `замер неполный: ${partialRow} — снимите заново`; tone = "tone-warn"; }
              else if (asked && !isTicked(row) && row.matched !== "picked") { what = `${asked} и отметьте галочку`; tone = "tone-warn"; }
              else if (row.matched === "picked" && row.ticked !== true) {
                what = row.foreign ? foreignText(row) : "изделие выбрано вручную — проверьте и отметьте галочку"; tone = "tone-warn"; }
              else what = `замер, попытка ${preview!.attempt}${partialRow ? ` · неполный (${partialRow}): изделию нужен новый замер`
                : preview!.verdict === "fail" ? `${preview!.verdict_reason ? ` · ${preview!.verdict_reason}` : ""} · решение «Брак…» — в карточке изделия` : ""}${row.matched !== "picked" ? ""
                : row.foreign ? " · файл другого изделия — отмечен вами" : " · изделие выбрано вручную — отмечено вами"}`;
              const verdictTone = partialRow ? "wait" : preview?.verdict === "pass" ? "ok" : preview?.verdict === "fail" ? "bad" : "wait";
              return <tr key={row.key} className={row.written ? "qcbf-done" : partialRow ? "qcbf-incomplete" : asked && !isTicked(row) || row.matched === "picked" && row.position != null && row.ticked !== true ? "qcbf-foreign" : undefined}>
                <td className="cb">{!row.written && <input type="checkbox" aria-label={`Записать ${row.file.name}`} disabled={writing || row.check.state !== "ok" || twice}
                  checked={row.check.state === "ok" && !twice && isTicked(row)} onChange={(event) => patch(row.key, { ticked: event.target.checked })} />}</td>
                <td className="file" title={row.file.name}>{row.file.name}</td>
                <td className="item">{row.written ? <b>{serialAt(row.position)?.factory_number ?? serialAt(row.position)?.serial_number}</b>
                  : <select aria-label={`Изделие для файла ${row.file.name}`} value={row.position ?? ""} disabled={writing}
                    className={row.position == null || twice ? "bad" : undefined}
                    onChange={(event) => patch(row.key, { position: event.target.value ? Number(event.target.value) : null, matched: "picked", check: { state: "idle" },
                      // Изделие выбрано руками — запишется, только если контролёр сам отметит строку.
                      ticked: false })}>
                    <option value="">— выберите —</option>
                    {serials.map((serial) => <option key={serial.serial_id} value={serial.position}>{serial.factory_number || serial.serial_number}</option>)}
                  </select>}</td>
                <td className="num tabular max">{preview ? vswr2(preview.max_vswr) : ""}</td>
                <td className="num tabular at">{preview ? mhz(preview.max_vswr_mhz) : ""}</td>
                <td className="verdict">{preview && <span className={`qcb-tag ${verdictTone}`}>{partialRow ? "неполный" : preview.verdict_name.toLocaleLowerCase("ru")}</span>}</td>
                <td className={`note ${tone}`} title={what}>{what}</td>
                <td className="act">{!row.written && <button type="button" className="secondary small" aria-label={`Убрать ${row.file.name}`} disabled={writing}
                  onClick={() => setRows((current) => current.filter((entry) => entry.key !== row.key))}>×</button>}</td>
              </tr>;
            })}</tbody>
          </table></div>}
        {good > 0 && <p className="muted qcbf-after">Годных замеров к записи: {good}. По годному замеру ERP сама примет изделие в ОТК и отправит паспорт на принтер ОТК,
          если чек-лист изделия больше ничего не ждёт; иначе изделие ждёт «Годно» в карточке.</p>}
        </>}
      </div>
      {/* Пока ничего не записано — «Отмена» и «Записать N»; после записи — итог выше, «Загрузить ещё файлы» и главная «Готово»
          («Отмена» после записи читалась как отмена записанного — повторный обход 10.12.2026). */}
      <footer className="qcw-foot">
        <span className="muted qcbf-sum" role="status">{!refusal && rows.length ? !pending.length ? `все файлы записаны: ${written.length} ${plural(written.length, ["замер", "замера", "замеров"])}` : [`${pending.length} ${plural(pending.length, ["файл", "файла", "файлов"])}`, `сопоставлено ${matchedCount}`,
          ready.length ? `годных ${good}` : "", bad ? `не годных ${bad}` : "", partial ? `неполных ${partial}` : "", skipped ? `не запишется ${skipped}` : ""].filter(Boolean).join(" · ") : ""}</span>
        <span className="sp" />
        {written.length > 0
          ? <button type="button" className="secondary" disabled={writing} onClick={loadMore}>Загрузить ещё файлы</button>
          : <button type="button" className="secondary" disabled={writing} onClick={tryClose}>{refusal ? "Вернуться" : "Отмена"}</button>}
        {written.length > 0 && <button type="button" className={ready.length ? "secondary" : "primary"} disabled={writing} onClick={tryClose}>Готово</button>}
        {!refusal && (!written.length || ready.length > 0) && <button type="button" className="primary" disabled={writing || checking || !ready.length} onClick={() => void writeAll()}>
          {writing ? "Записываю…" : ready.length ? `Записать ${ready.length} ${plural(ready.length, ["замер", "замера", "замеров"])}` : "Записать"}</button>}
      </footer>
    </div>
    {confirmClose && <PageWindow label="Закрыть без записи?" size="confirm" close={() => setConfirmClose(false)}>
      <section className="panel qcbf-confirm"><h2>Закрыть без записи?</h2>
        <p>{pending.length} {plural(pending.length, ["файл", "файла", "файлов"])} ещё не {pending.length === 1 ? "записан" : "записаны"}: замеры не сохранятся.</p>
        {/* Опасное — слева и красным, «Вернуться» справа (стандарт окон §3). */}
        <div className="qcw-foot">
          <button type="button" className="secondary danger" onClick={close}>Закрыть без записи</button>
          <span className="sp" />
          <button type="button" className="secondary" autoFocus onClick={() => setConfirmClose(false)}>Вернуться</button></div>
      </section>
    </PageWindow>}
  </PageWindow>;
}
