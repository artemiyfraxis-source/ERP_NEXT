import { useEffect, useRef, useState } from "react";
import {
  ApiError,
  productionApi,
  type ProductionInstrument,
  type VswrMeasurement,
  type VswrControl,
  type VswrNorm,
  type VswrSerialRow,
  type VswrTaskListItem,
  type VswrTaskOverview,
  type VnaCaptureSettings,
} from "./api";
import { isExpired, isUsable, isVectorAnalyser } from "./instrumentKind";
import { RemeasurePresets } from "./RemeasureReason";
import { DataTable, type DataColumn } from "./DataTable";
import { formatNumber, formatRecordedDay } from "./format";
import { PageWindow } from "./PageWindow";
import { StatusChip } from "./StatusChip";
import type { Tone } from "./statusTone";
import { VswrChart } from "./VswrChart";
import { VnaCapture, VnaSettings, captureRefusals } from "./vnaCapture";
import "./VswrUpload.css";

/* Замер КСВН изделия (окно «Загрузить файл замера» карточки изделия ОТК, план ОТК v2 §3): файл замера Arinst или чужого
   прибора, норма — из ЭТК задания на сервере. Общего журнала замеров в ОТК больше нет: он — в карточке ВАЦ «Оборудования».
   Здесь же — общие подписи нормы, контроля и вердикта КСВН для экранов ОТК.  */

export const FILE_ACCEPT = ".s1p,.s2p,.csv,.txt";
const num = (value: number | null | undefined, digits = 2) => (value === null || value === undefined ? "" : formatNumber(value, { digits }));
/** КСВН замера — всегда два знака и запятая, как в паспорте и на приборе: «1,30», а не «1,3». */
export const vswr2 = (value: number | null | undefined) => (value === null || value === undefined ? "" : formatNumber(value, { digits: 2, minDigits: 2 }));

/** Справочная норма по комплектующим при норме заказчика: «по комплектующим ≤ 2,06 — справочно». */
export function componentsText(norm: VswrNorm): string {
  const components = norm.components;
  if (!components) return "";
  return components.status === "ok" && components.vswr_max !== null
    ? `по комплектующим ≤ ${num(components.vswr_max)} — справочно`
    : `по комплектующим не определена${components.reason ? ` (${components.reason})` : ""} — справочно`;
}

export function normLine(norm: VswrNorm): string {
  if (norm.status === "ok" && norm.source === "customer") {
    // Норма заказчика (технолог, ЭТК): вердикт — по её полосе; основание — ТУ / КД / заказ (и ревизия ЭТК, если новее).
    const band = norm.band_mhz ? ` в полосе ${num(norm.band_mhz[0], 1)} … ${num(norm.band_mhz[1], 1)} МГц` : "";
    const reference = componentsText(norm);
    return `Норма заказчика ≤ ${num(norm.vswr_max)}${band}${norm.basis ? ` (${norm.basis})` : ""}${reference ? `; ${reference}` : ""}`;
  }
  if (norm.status === "ok") {
    const band = norm.band_mhz && norm.band_mhz[0] !== null && norm.band_mhz[1] !== null ? `, полоса ${num(norm.band_mhz[0], 1)} … ${num(norm.band_mhz[1], 1)} МГц` : "";
    // source = "computed": норма рассчитана на лету для ЭТК до нормы — вместо служебного слова показываем основание.
    const computed = norm.source === "computed";
    const source = computed ? (norm.basis ? ` (${norm.basis})` : "") : norm.source ? `: ${norm.source}` : "";
    return `Норма ≤ ${num(norm.vswr_max)} по комплектующим${source}${band}`;
  }
  return `Норма не определена — ${norm.reason || "причина не указана"}`;
}

/** Режим контроля для строки нормы: «контроль: каждое изделие» / «выборочно 1 из 50» / «контроль не проводится». */
export function controlText(control: VswrControl | undefined): string {
  if (control?.mode === "sample") return `выборочно 1 из ${control.every}`;
  if (control?.mode === "none") return "контроль не проводится";
  return "контроль: каждое изделие";
}

/** Полоса нормы одной строкой: «1 000 … 3 000»; не задана — пусто. */
export function bandText(band: [number | null, number | null] | null | undefined): string {
  if (!band || band[0] == null || band[1] == null) return "";
  return `${num(band[0], 1)} … ${num(band[1], 1)}`;
}

/** «Померено 2 из 8 · брак 1»; контроль не проводится — так и сказано. */
export function progressText(control: VswrControl, required: { total: number; measured: number; failed?: number }): string {
  if (control.mode === "none") return "контроль не проводится";
  return `померено ${required.measured} из ${required.total}${required.failed ? ` · брак ${required.failed}` : ""}`;
}

/* Решение сервера по СТО ФРАК-002-2026 п. 13.3 (владелец 04.12.2026: «убрать понятие на границе»): решает один замер —
   наибольший КСВН ≤ норма + U ВАЦ — годен, выше — брак. «На границе» — только у замеров, записанных до 04.12.2026: их
   экран показывает как записаны (перемер, решение контролёра). Экран вердикт не вычисляет. */
export type VswrTone = "pass" | "held" | "edge" | "fail" | "none";
export const VSWR_TONES: Record<VswrTone, { label: string; tone: Tone; hint: string }> = {
  pass: { label: "Годен", tone: "success", hint: "в норме" },
  held: { label: "Ждёт подтверждения ОТК", tone: "warning", hint: "годен по стенду, но измерен через переход без подтверждённых данных — решает контролёр ОТК" },
  edge: { label: "На границе", tone: "warning", hint: "в пределах погрешности ВАЦ от нормы — перемер: поверните разъём на 120° и подключите снова" },
  fail: { label: "Брак", tone: "danger", hint: "не соответствует норме" },
  none: { label: "Не измерено", tone: "neutral", hint: "замера нет" },
};

/** Файл не покрыл полосу нормы или конец сборки: по нему изделие не годно и не брак — нужен новый замер. Поля нет (старый сервер) — по его причине. */
export const isIncomplete = (measurement: { verdict: string; verdict_reason?: string; incomplete?: boolean } | null | undefined): boolean =>
  measurement?.verdict === "fail" && (measurement.incomplete ?? (/не покрывает полосу|Не измерен конец|нет точек в требуемой полосе/.test(measurement.verdict_reason ?? "")
    && !/КСВН выше нормы/.test(measurement.verdict_reason ?? "")));

/** Чего не хватает неполному замеру: «файл не покрывает полосу 1 000–3 000 МГц»; оба конца одинаково — одной фразой. */
export function incompleteText(reason: string | undefined, band: [number | null, number | null] | null | undefined): string {
  const range = band?.[0] != null && band[1] != null ? ` ${num(band[0], 0)}–${num(band[1], 0)} МГц` : " нормы";
  const parts = (reason ?? "").split("; ").filter(Boolean).map((part) => part.replace(/файл не покрывает полосу нормы целиком/, `файл не покрывает полосу${range}`));
  const bare = parts.map((part) => part.replace(/^Конец [АБ]: /, ""));
  const text = parts.length === 2 && bare[0] === bare[1] ? bare[0] : parts.join("; ") || `файл не покрывает полосу${range}`;
  return text.replace(/^(Конец|Не)/, (word) => word.toLowerCase());
}

/** Коды отказа `workflows/vswr_file_name.py`: в имени файла нет номера изделия — запишется, когда человек подтвердит, чей это замер. */
const UNCONFIRMED = "file_item_unconfirmed";

const INCOMPLETE_TONE: { label: string; tone: Tone; hint: string } = { label: "Неполный", tone: "warning", hint: "файл не покрывает полосу нормы — нужен новый замер" };

export function vswrTone(measurement: Pick<VswrMeasurement, "verdict" | "decision"> | null): VswrTone {
  if (!measurement) return "none";
  if (measurement.verdict === "held" || measurement.decision?.status === "held") return "held";
  if (measurement.verdict === "border" || measurement.decision?.status === "border") return "edge";
  return measurement.verdict === "fail" ? "fail" : "pass";
}

const verdictChip = (measurement: VswrMeasurement | null) => {
  const tone = VSWR_TONES[vswrTone(measurement)];
  return <StatusChip status={tone.label} tone={tone.tone} title={measurement?.decision?.text || measurement?.verdict_reason || tone.hint} />;
};

const LOOKALIKE: Record<string, string> = { A: "А", B: "В", C: "С", E: "Е", H: "Н", K: "К", M: "М", O: "О", P: "Р", T: "Т", X: "Х", Y: "У" };
export const scanKey = (text: string) => text.trim().toUpperCase().replace(/[A-Z]/g, (char) => LOOKALIKE[char] ?? char).replace(/\s+/g, "");

/** Скан серийного номера → задание и позиция. Понимает номер ERP «ПЗ-0003-0004», заводской «FRX.<проект>.<PN>.<n>»
    (n — позиция в задании этого проекта; выбранное задание первым) и просто номер позиции в выбранном задании. */
export function resolveScan(text: string, tasks: VswrTaskListItem[], selected: string): { taskId: string; position: number } | null {
  const key = scanKey(text);
  if (!key) return null;
  const own = /^(.+)-(\d{1,6})$/.exec(key);
  if (own) {
    const task = tasks.find((item) => scanKey(item.number) === own[1]);
    const position = Number(own[2]);
    if (task && position >= 1 && position <= task.quantity) return { taskId: task.id, position };
  }
  // «X» латиницей в ключе уже кириллическая «Х» (двойники выше).
  const factory = /^FR[XХ]\.(.+)\.(\d{1,6})$/.exec(key);
  if (factory) {
    const position = Number(factory[2]);
    const fits = (task: VswrTaskListItem) => Boolean(task.project) && factory[1].startsWith(`${scanKey(task.project ?? "")}.`)
      && position >= 1 && position <= task.quantity;
    const current = tasks.find((task) => task.id === selected && fits(task));
    const candidates = tasks.filter(fits);
    const task = current ?? (candidates.length === 1 ? candidates[0] : undefined);
    if (task) return { taskId: task.id, position };
  }
  if (/^\d{1,6}$/.test(key)) {
    const task = tasks.find((item) => item.id === selected);
    const position = Number(key);
    if (task && position >= 1 && position <= task.quantity) return { taskId: task.id, position };
  }
  return null;
}

export function readBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("Файл замера не прочитан"));
    reader.onload = () => resolve(String(reader.result ?? "").split(",")[1] ?? "");
    reader.readAsDataURL(file);
  });
}

/** Номер изделия для людей: заводской FRX…, пока не выдан — внутренняя позиция задания (#1073). */
export const unitNumber = (row: Pick<VswrSerialRow, "factory_number" | "serial_number">) => row.factory_number || row.serial_number;

export interface VswrRejectRequest { taskId: string; serialNumber: string; description: string }

const rejectDescription = (serial: string, measurement: VswrMeasurement) =>
  `Изделие ${serial}: макс. КСВН ${vswr2(measurement.max_vswr)} на ${num(measurement.max_vswr_mhz, 1)} МГц при норме ${num(measurement.norm_vswr_max) || "не определена"}`;

/** Модель без пояснения: «Planar S50180 — анализатор цепей векторный» → «Planar S50180» (подпись в списке короткая). */
const modelOf = (name: string) => name.split(/\s+[—–]\s+/)[0];

const parseMhz = (text: string) => (text.trim() === "" ? null : Number(text.replace(",", ".")));

/** Пока файла нет, это подсказка, а не ошибка: красным показываем только настоящие замечания к заполненному. */
const FILE_HINT = "Приложите файл замера";

/** В норме ЭТК полосы нет (или задана не полностью): контролёр указывает её сам, сервер без неё замер не принимает. */
const BAND_HINT = "Укажите полосу замера: в норме ЭТК её нет";
const bandRequired = (norm: VswrNorm) => norm.band_mhz !== undefined && (!norm.band_mhz || norm.band_mhz.some((bound) => bound === null));

/** Ошибки заполнения формы замера; пустой список — форму можно отправлять. */
export function uploadProblems(input: { instrumentId: string; file: File | null; bandFrom: string; bandTo: string; norm: VswrNorm; verdict: string; reason: string;
  /** Изделие уже измерено: повторный замер — только с причиной (СТО ФРАК-002 п. 12.4.1, 0258). */
  remeasure?: boolean; remeasureReason?: string }): string[] {
  const problems: string[] = [];
  if (!input.instrumentId) problems.push("Выберите прибор");
  if (!input.file) problems.push(FILE_HINT);
  const from = parseMhz(input.bandFrom);
  const to = parseMhz(input.bandTo);
  if ((from !== null && !Number.isFinite(from)) || (to !== null && !Number.isFinite(to))) problems.push("Полоса — числа в МГц");
  else if (from !== null && to !== null && from >= to) problems.push("Полоса «от» должна быть меньше «до»");
  if (bandRequired(input.norm) && (from === null || to === null)) problems.push(BAND_HINT);
  if (input.norm.status !== "ok") {
    if (!input.verdict) problems.push("Норма не определена — выберите вердикт");
    if (!input.reason.trim()) problems.push("Норма не определена — укажите причину вердикта");
  }
  if (input.remeasure && !(input.remeasureReason ?? "").trim()) problems.push("Изделие уже измерено — укажите причину повторного измерения");
  return problems;
}

export function VswrUploadWindow({ task, norm, row, instruments, standInstrumentId, registryNote, capture, flow, close, onSaved, onRepeat, next, nextLabel, canReject, onReject, label }: {
  task: VswrTaskOverview["task"];
  /** Подпись изделия на экранах ОТК (заводской номер, без номера задания); нет — серийный номер ERP. */
  label?: string;
  norm: VswrNorm;
  row: VswrSerialRow;
  instruments: ProductionInstrument[];
  /** ВАЦ стенда, если окно открыто из контекста, который его называет (карточка изделия: `machine.analyser_id`): он и выбран.
   *  Иначе прибор не выбран — контролёр выбирает сам, «первый в списке» не подставляется. */
  standInstrumentId?: string | null;
  /** Реестр приборов не загрузился — окно работает по приборам задания; строка об этом над формой. */
  registryNote?: string;
  /** Окно открыто кнопкой «Снять с ВАЦ»: съём трассы открывается сразу. */
  capture: boolean;
  /** Поток: трасса снимается сразу и замер загружается без лишнего щелчка, если ВАЦ и форма в порядке. */
  flow: boolean;
  close: () => void;
  onSaved: () => Promise<void>;
  /** «На границе допуска»: то же изделие ещё раз — подключение с поворотом 120° (СТО ФРАК-002-2026 п. 13.3). */
  onRepeat?: () => void;
  next?: () => void;
  nextLabel: string;
  canReject: boolean;
  onReject: (request: VswrRejectRequest) => void;
}) {
  // Замер КСВН — только анализатором цепей; ВАЦ стенда предлагается всегда, если он действует.
  const analysers = instruments.filter((item) => item.kind === "Средство измерений" && (isVectorAnalyser(item) || item.id === standInstrumentId));
  // Просроченный ВАЦ показан, но не выбирается («поверка просрочена»): сервер всё равно откажет после выбора.
  const active = analysers.filter(isUsable);
  const expired = analysers.filter((item) => isExpired(item) && item.status === "Действует");
  const [instrumentId, setInstrumentId] = useState(() => active.find((item) => item.id === standInstrumentId)?.id ?? "");
  const chosen = active.find((item) => item.id === instrumentId);
  const [file, setFile] = useState<File | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const [capturing, setCapturing] = useState(false);
  const [capturedInstrument, setCapturedInstrument] = useState(false);
  const [captureSettings, setCaptureSettings] = useState<VnaCaptureSettings | null>(null);
  const [captureJobId, setCaptureJobId] = useState("");
  const [bandFrom, setBandFrom] = useState(norm.band_mhz?.[0] != null ? String(norm.band_mhz[0]) : "");
  const [bandTo, setBandTo] = useState(norm.band_mhz?.[1] != null ? String(norm.band_mhz[1]) : "");
  const [verdict, setVerdict] = useState("");
  const [reason, setReason] = useState("");
  // Изделие уже измерено (попытки есть): повторный замер — по решению контролёра и с причиной (12.4.1).
  // Попытки известны на момент открытия окна; замер на стенде мог появиться позже — тогда сервер отказывает «только с
  // причиной», и поле включается по этому отказу (введённое остаётся).
  const [remeasureLater, setRemeasureLater] = useState(false);
  const remeasure = (row.attempts ?? 0) > 0 || remeasureLater;
  const [remeasureReason, setRemeasureReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // В имени файла нет номера изделия: вопрос сервера и ответ человека; другой файл — вопрос заново.
  const [question, setQuestion] = useState("");
  const [fileConfirmed, setFileConfirmed] = useState(false);
  const [result, setResult] = useState<VswrMeasurement | null>(null);
  const nextButton = useRef<HTMLButtonElement>(null);
  const savedCaptureSettings = result?.file_meta?.capture_settings ?? captureSettings;
  const savedCaptureWarnings = result?.file_meta?.capture_warnings ?? [];
  const refusals = captureSettings ? captureRefusals(captureSettings) : [];
  const problems = uploadProblems({ instrumentId, file, bandFrom, bandTo, norm, verdict, reason, remeasure, remeasureReason });
  const undefinedNorm = norm.status !== "ok";
  const customer = norm.status === "ok" && norm.source === "customer";
  const bandNeeded = bandRequired(norm);

  async function submit() {
    if (!file || busy || capturing || problems.length || refusals.length || question && !fileConfirmed) return;
    setBusy(true);
    setError("");
    try {
      const saved = await productionApi.uploadVswr({
        task_id: task.id, position: row.position, instrument_id: instrumentId, file_name: file.name, file_base64: await readBase64(file),
        ...(captureSettings ? { capture_settings: captureSettings } : {}),
        ...(captureJobId ? { capture_job_id: captureJobId } : {}),
        band_from_mhz: parseMhz(bandFrom), band_to_mhz: parseMhz(bandTo),
        ...(undefinedNorm ? { verdict: verdict as "pass" | "fail", reason: reason.trim() } : {}),
        ...(remeasure ? { remeasure_reason: remeasureReason.trim() } : {}),
        ...(question ? { file_confirmed: true } : {}),
      });
      setResult(saved.measurement);
      await onSaved();
      // Паспорт после замера не печатается: его выдаёт приёмка ОТК («Годен»), а не замер.
    } catch (reasonError) {
      const message = reasonError instanceof Error ? reasonError.message : "Замер не загружен";
      if (reasonError instanceof ApiError && (reasonError.detail as { code?: unknown } | null | undefined)?.code === UNCONFIRMED) { setQuestion(message); return; }
      setError(message);
      if (message.includes("только с причиной")) setRemeasureLater(true);
    } finally {
      setBusy(false);
    }
  }

  // Поток: снятая с ВАЦ трасса без отказов загружается сама — контролёр только сканирует и смотрит вердикт.
  useEffect(() => {
    if (flow && captureJobId && file && !result && !busy && !problems.length && !refusals.length) void submit();
  }, [flow, captureJobId, file]);
  useEffect(() => { if (result) nextButton.current?.focus(); }, [result]);

  const incomplete = isIncomplete(result);
  const tone = !result ? null : incomplete ? INCOMPLETE_TONE : VSWR_TONES[vswrTone(result)];
  return <PageWindow label={`Замер КСВН ${label ?? unitNumber(row)}`} size="m" close={close} replace><div className="panel vswr-upload">
    <div className="manual-stock-head"><h2>Замер КСВН · {label ?? unitNumber(row)}</h2>{!label && <span className="page-count">{task.number}</span>}</div>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {registryNote && !result && <p className="warning-inline" role="status">{registryNote}</p>}
    {!result && <>
      <p className={`vswr-norm${undefinedNorm ? " is-undefined" : ""}`}>{normLine(norm)}</p>
      <div className="form-grid">
        <div className="half">
        <label>Прибор (средство измерения)
          <select value={instrumentId} disabled={busy || capturing || capturedInstrument} onChange={(event) => setInstrumentId(event.target.value)}>
            <option value="">{active.length || expired.length ? "— выберите прибор —" : "Нет действующих ВАЦ"}</option>
            {active.map((item) => <option key={item.id} value={item.id}>{item.inventory_number} · {modelOf(item.name)}</option>)}
            {expired.map((item) => <option key={item.id} value={item.id} disabled>{item.inventory_number} · {item.name} · поверка просрочена{item.verification_due ? ` (${formatRecordedDay(item.verification_due)})` : ""}</option>)}
          </select>
        </label>
        {chosen?.verification_due && <small className="muted">поверка до {formatRecordedDay(chosen.verification_due)}</small>}
        </div>
        <div className="half">
          <label htmlFor="vswr-measurement-file">Файл замера</label>
          <input ref={fileInput} id="vswr-measurement-file" type="file" hidden accept={FILE_ACCEPT} aria-label="Файл замера"
            disabled={busy || capturing} onChange={(event) => {
              setFile(event.target.files?.[0] ?? null); setError(""); setQuestion(""); setFileConfirmed(false); setCapturedInstrument(false); setCaptureSettings(null); setCaptureJobId("");
            }} />
          <VnaCapture instruments={active} disabled={busy} onBusy={setCapturing} autoOpen={capture} autoStart={capture && flow} onFile={(captured, selectedId, settings, jobId) => {
            if (fileInput.current) fileInput.current.value = "";
            setFile(captured); setInstrumentId(selectedId); setCapturedInstrument(true); setCaptureSettings(settings); setCaptureJobId(jobId); setError(""); setQuestion(""); setFileConfirmed(false);
          }}>
            <button type="button" className="secondary small" disabled={busy || capturing} onClick={() => fileInput.current?.click()}>Выбрать файл…</button>
          </VnaCapture>
          {file && <small role="status">Выбран файл: {file.name}</small>}
        </div>
        {/* Норма заказчика: полоса — её, вердикт сервер выносит только по её точкам. */}
        <label>Полоса от, МГц<input inputMode="decimal" required={bandNeeded} value={bandFrom} readOnly={customer} title={customer ? "Полоса нормы заказчика" : undefined} onChange={(event) => setBandFrom(event.target.value)} /></label>
        <label>Полоса до, МГц<input inputMode="decimal" required={bandNeeded} value={bandTo} readOnly={customer} title={customer ? "Полоса нормы заказчика" : undefined} onChange={(event) => setBandTo(event.target.value)} /></label>
        {undefinedNorm && <>
          <label>Вердикт
            <select value={verdict} onChange={(event) => setVerdict(event.target.value)}>
              <option value="">— выберите —</option><option value="pass">Годно</option><option value="fail">Не годно</option>
            </select>
          </label>
          <label className="wide">Причина вердикта<textarea value={reason} onChange={(event) => setReason(event.target.value)} /></label>
        </>}
        {remeasure && <label className="wide">Причина повторного измерения
          <input value={remeasureReason} maxLength={500} autoComplete="off" required
            placeholder="Своими словами" onChange={(event) => setRemeasureReason(event.target.value)} />
        </label>}
        {remeasure && <div className="wide"><RemeasurePresets reason={remeasureReason} onPick={setRemeasureReason} /></div>}
      </div>
      {captureSettings && <VnaSettings settings={captureSettings} norm={norm} />}
      {question && <div className="warning-inline vswr-file-question" role="alert"><p>{question}.</p>
        <label><input type="checkbox" checked={fileConfirmed} disabled={busy} onChange={(event) => setFileConfirmed(event.target.checked)} /> Это замер изделия {label ?? unitNumber(row)}</label></div>}
      {problems.length > 0 && <small className={problems.every((text) => text === FILE_HINT) ? "muted vswr-problems" : "danger-text vswr-problems"}
        role={problems.every((text) => text === FILE_HINT) ? "status" : undefined}>{problems.join(". ")}.</small>}
      <div className="form-actions">
        <button className="secondary small" onClick={close}>Отмена</button>
        <button className="primary small" disabled={busy || capturing || problems.length > 0 || refusals.length > 0 || Boolean(question) && !fileConfirmed} onClick={() => void submit()}>{busy ? "Загрузка…" : "Загрузить замер"}</button>
      </div>
    </>}
    {result && tone && <>
      {savedCaptureSettings ? <VnaSettings settings={savedCaptureSettings} norm={norm} warnings={savedCaptureWarnings} />
        : savedCaptureWarnings.map((warning) => <p key={warning} className="warning-inline" role="status">{warning}</p>)}
      <p className="vswr-result">
        <StatusChip status={tone.label} tone={tone.tone} title={tone.hint} /> Макс. КСВН <b>{vswr2(result.max_vswr)}</b> на {num(result.max_vswr_mhz, 1)} МГц · попытка {result.attempt}
        {result.norm_vswr_max !== null && <> · норма ≤ {num(result.norm_vswr_max)}</>}
      </p>
      {result.remeasure_reason && <p className="vswr-norm">Измерено повторно: {result.remeasure_reason}</p>}
      {result.verdict_manual && <p className="vswr-norm is-undefined">Вердикт назначен контролёром: {result.verdict_reason}</p>}
      {result.decision?.status === "border" && <p className="warning-inline" role="status">{result.decision.text}{result.decision.uncertainty != null ? ` (погрешность ВАЦ ±${num(result.decision.uncertainty, 3)})` : ""}.</p>}
      {!result.verdict_manual && result.verdict === "fail" && result.verdict_reason && result.decision?.status !== "border" && <p className={incomplete ? "warning-inline" : "danger-text"}>{incomplete ? `Замер неполный: ${incompleteText(result.verdict_reason, result.band_mhz)} — снимите заново. Это не брак изделия.` : result.verdict_reason}</p>}
      <VswrChart trace={result.trace ?? []} normMax={result.norm_vswr_max} band={result.band_mhz} maxVswr={result.max_vswr} maxMhz={result.max_vswr_mhz} />
      <div className="form-actions">
        {result.verdict === "fail" && !incomplete && canReject && <button className="secondary small" onClick={() => onReject({
          taskId: task.id, serialNumber: unitNumber(row), description: rejectDescription(unitNumber(row), result),
        })}>В брак ОТК</button>}
        <button className="secondary small" onClick={close}>Закрыть</button>
        {result.verdict === "border" && onRepeat
          ? <button ref={nextButton} className="primary small" onClick={onRepeat}>Повторный замер (поворот 120°)</button>
          : next && nextLabel && <button ref={nextButton} className="primary small" onClick={next}>{nextLabel}</button>}
      </div>
    </>}
  </div></PageWindow>;
}
