import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ApiError, failureText, productionApi, rfInterfacesApi, vnaCaptureApi, type ProductionInstrument, type VnaAgent, type VswrTaskOverview } from "./api";
import { formatDay, formatMoment, formatNumber, glueUnits, toNumber } from "./format";
import { formatServerClock, viewerDay } from "./serverTime";
import { ArinstPartialChart } from "./vnaCapture";
import { CalibrationProgress, InstrumentCheckLine, otkTarget } from "./VnaWizard";
import { awaitsMeasure, nextSerial } from "./vnaNext";
import { scanText } from "./vnaScan";
import { VnaConfigurator, modeOf, type ConfigMode } from "./VnaConfigurator";
import { CalibrationFacts, JoinTable, RecentMeasures, TodoTable, VnaBatch, VnaCheckNotice, VnaConsole, VnaSteps } from "./VnaConsole";
import { VnaPlot } from "./VnaPlot";
import VnaQueue from "./VnaQueue";
import { loadVnaQueue } from "./vnaQueueApi";
import { VnaMethodWindow } from "./VnaMethod";
import { printCoaxPassport } from "./coaxPassportPrint";
import { parseFaces, type Face } from "./vnaStandDraw";
import { ViewSwitch, VnaScreensEditor, lossTitle, screenFor, useActiveScreens } from "./VnaScreensEditor";
import { PageWindow } from "./PageWindow";
import { vnaControlApi, type VnaBenchControl } from "./vnaControlApi";
import { useConfirm, type ConfirmQuestion } from "./useConfirm";
import { ReplaceMenu, VnaStand } from "./VnaStand";
import { BenchFailure, lostElsewhere, STOP_LABEL, StopWindow } from "./VnaBenchFailure";
import { REGISTRY_HREF, aheadDrawn, aheadStand, buildStandChain, calibrationLeft, deriveStandStatus, asStands, followStand, portChoice, sidesDiffer, standSide, withAnswered, correctionWords, settledPlan, standPorts, standTodo, withoutAdapter, withoutPorts, type StandPortChoice, type StandStatus, type StandTodo } from "./vnaStandModel";
import { qualityApi, type PassportQueue } from "./qualityApi";
import { countedMeasure, latestVerdict, verdictBig } from "./vswrLegacyBorder";
import { RemeasureReasonForm, isRemeasureRefusal } from "./RemeasureReason";
import { canLeave, leaveWords, MonthlyCheck, WeeklyCheck } from "./VnaCheckWork";
import { VnaPlanAhead } from "./VnaPlanAhead";
import { cablesInput, cablesSource, PortCablesWindow } from "./VnaPortCables";
import { HandKey } from "./VnaHandKey";
import { afterWrite, dropped, pendingPicks, pickPort, withPicks, withShown, type Picks, type Port } from "./vnaPicks";
import { AGAIN, bareTarget, benchKey, needAhead, portsWords, usePlanBefore, withChosen } from "./vnaPlanBefore";
import { TYPED_TEXT, Typed, useByHand, useTyped } from "./vnaTyped";
import { begunCheck, benchItem, benchMainAction, benchSteps, benchTargetKey, calibrationDone, checkStep, checkWhere, isCurveRun, isUnderway, kitDefaultFixtures, kitMainAction, linksKey, linksNamed, lostSweep, onCables, saidLinks, sideMark, openCheck, sameObject, withLinks, workingCheck, type BenchChosen, type KitFixtures, type KitReversed } from "./vnaBenchWorkflow";
import {
  CALIBRATION_REFUSALS,
  arinstBenchApi,
  chainChanged, sideDiffers, standRefused, STAND_SIDE,
  type ArinstBenchState,
  type ArinstKit,
  type ArinstOptions,
  type ArinstProfile,
  type KitBand,
  type KitGender,
  type KitPiece,
  type KitView,
  REFUSAL_FALLBACK,
  refusalText,
  standRefusal,
  vnaBenchApi,
  type StandRefusal,
  type VnaStandLinkInput,
  type VnaBenchCheck,
  type VnaBenchCheckKind,
  type VnaBenchCheckPhase,
  type VnaBenchDue,
  type VnaBenchDevice,
  type VnaBenchFixtureChoice,
  fixtureChain,
  type VnaBenchIdent,
  type VnaBenchItem,
  type VnaBenchAdapter,
  seenCables, type VnaBenchPlan, type VnaPlanParts, type VnaPortCablesInput,
  type VnaBenchSession,
  type VnaBenchSessionInput,
  type VnaBenchState,
  type VnaBenchStatus,
  type VnaBenchStep,
  type VnaBenchStepKey,
  type VnaBenchTarget,
  type VnaBenchVerdict,
  type VnaChain,
  type AdhocPrintJob,
  type VnaChainOption,
  type VnaSameNumber, type VnaRetrySaid,
} from "./vnaBenchApi";

/* «ОТК → ВАЦ — рабочее место» (план «ВАЦ только через ERP», S5; СТО ФРАК-002-2026 разд. 10–14). ВАЦ Planar S50180
   (СИ.002) управляется только отсюда, S2VNA — для просмотра графиков. Порядок сеанса: калибровка АКМ → сразу объект
   (СИ или КБ); доверительный тест и нагрузку после АКМ владелец отменил 26.11.2026 (их шаги — только у старого сеанса). Сеанс для СИ и проверок — на сетке
   «ОТК — переход»; для КБ — отдельный сеанс на полосе ЭТК задания. Каждый шаг говорит словами, что куда подключить. */

const POLL_MS = 2000;

const num = (value: number | null | undefined, digits = 2) =>
  value === null || value === undefined ? "—" : formatNumber(value, { digits, minDigits: digits });
/** КСВН замера — всегда три знака: «1,410» рядом с «1,382»; норма — как задана: «1,35». */
const vswr = (value: number | null | undefined) =>
  value === null || value === undefined ? "—" : formatNumber(value, { digits: 3, minDigits: 3 });
const clock = (value: string | null) => formatServerClock(value);

export const STEP_TITLES: Record<VnaBenchStepKey, string> = {
  calibration: "Калибровка АКМ",
  confidence: "Доверительный тест",
  load_port1: "Нагрузка: порт 1",
  load_port2: "Нагрузка: порт 2",
};
const STEP_HINTS: Record<VnaBenchStepKey, string> = {
  calibration: "Подключите АКМ к концам обоих кабелей: порт 1 и порт 2. Кабели закрепите — после калибровки их не двигать. Калибровка идёт около 30 секунд — после неё можно сразу измерять.",
  confidence: "Тест идёт сам сразу после калибровки — АКМ с кабелей не снимайте. Норма: передача ±0,1 дБ, отражение ±0,4 дБ до 10 ГГц и ±0,5 дБ выше.",
  load_port1: "Отключите АКМ, не сдвигая кабели. Наверните нагрузку LOAD 6650F27 на кабель порта 1 и затяните тарированным ключом. Норма — КСВН не больше 1,06 во всей полосе.",
  load_port2: "Перенесите нагрузку LOAD на кабель порта 2 и затяните ключом. Норма та же — КСВН не больше 1,06.",
};

const STATUS: Record<VnaBenchStatus, { label: string; tone: string }> = {
  pending: { label: "Ждёт", tone: "" },
  running: { label: "Выполняется", tone: "info" },
  passed: { label: "Годен", tone: "success" },
  failed: { label: "Не годен", tone: "danger" },
  refused: { label: "Отказ", tone: "warning" },
};

/** Вердикт половин пары СИ словами пульта: у СИ старый «на границе» лежит в пределах нормы ± U — «Годен», как в карточке
 *  СИ (#1198). Старые серии КБ — слова `vswrLegacyBorder` по состоянию серии. */
const HALF_WORDS: Record<VnaBenchVerdict["code"], string> = { pass: "Годен", fail: "Не годен", border: "Годен", not_assessed: "Не оценивается" };

/** Мощность стенда — та же, что в профиле сеанса на сервере (vna_bench.adapter_profile; СТО ред. 2 п. 4.2). */
export const BENCH_POWER_DBM = -5;
const dbm = (value: number) => `${value < 0 ? "−" : ""}${formatNumber(Math.abs(value))} дБм`;
/** Что такое «Проверки ВАЦ» — одной строкой для оператора (владелец 01.12.2026). */
// Номера мер — из данных (метка фазы с сервера, карточки реестра): после перенумерации СИ → ВО (04.12.2026) их в тексте нет.
export const CHECKS_WHAT = "Проверка самого прибора между поверками: раз в неделю — контрольным переходом, раз в месяц — мерами 6650F27.";

/* Шевеление кабелей отменено владельцем 26.11.2026: его больше не запускают, название — для уже сделанных. */
const CHECKS: { kind: VnaBenchCheckKind; title: string; what: string }[] = [
  { kind: "weekly", title: "Еженедельная — контрольный переход", what: "Одно подключение: КСВН и S21 перехода отличаются от его эталонной кривой не больше погрешности ВАЦ." },
  { kind: "monthly", title: "Ежемесячная — меры 6650F27", what: `ХХ, КЗ и СН на каждом порту и перемычка: ${dbm(BENCH_POWER_DBM)}, ПЧ 1 кГц, три подключения с поворотом на 120°.` },
];
const CHECK_TITLES = { flex: "Шевеление кабелей", reference: "Съёмка эталонной кривой", ...Object.fromEntries(CHECKS.map((check) => [check.kind, check.title])) } as Record<VnaBenchCheck["kind"], string>;

/** Что сделать руками на фазе проверки — словами владельца; ключи фаз задаёт сервер, незнакомая — его название. */
export function phaseHint(kind: VnaBenchCheck["kind"], phase: VnaBenchCheckPhase): string {
  const turn = phase.connection_no && phase.connections_total && phase.connections_total > 1
    ? ` Подключение ${phase.connection_no} из ${phase.connections_total}${phase.connection_no > 1 ? " — отключите, поверните меру на 120° и подключите снова" : ""}.` : "";
  if (kind === "flex") {
    return {
      load_p1: "Наверните LOAD на кабель порта 1 и изогните кабель в рабочих пределах — КСВН должен остаться не больше 1,06.",
      load_p2: "Перенесите LOAD на кабель порта 2 и изогните кабель в рабочих пределах — КСВН должен остаться не больше 1,06.",
      thru_memory: "Соедините концы кабелей перемычкой и держите кабели в рабочем положении — прибор запомнит графики.",
      thru_flex: "Изогните кабели в рабочих пределах — S21 должен меняться не больше чем на ±0,05 дБ.",
    }[phase.key] ?? phase.label;
  }
  if (kind === "weekly") {
    // Метка фазы с сервера несёт номер меры из реестра («Контрольная мера ВО.009»).
    return `Подключите контрольный переход${phase.label ? ` (${phase.label})` : ""}: сторона 1 — к кабелю порта 1, сторона 2 — к кабелю порта 2. Кабели не двигайте.`;
  }
  const port = /^(open|short|load)_p([12])$/.exec(phase.key);
  if (port) return `Наверните меру ${port[1].toUpperCase()} из набора 6650F27 на кабель порта ${port[2]} и затяните ключом.${turn}`;
  if (phase.key === "thru") return `Соедините концы кабелей перемычкой из набора (${phase.label}).${turn}`;
  return `${phase.label}.${turn}`;
}

function Chip({ status }: { status: VnaBenchStatus }) {
  const item = STATUS[status];
  return <span className="status-chip" data-tone={item.tone || undefined}>{item.label}</span>;
}

function sessionBusy(state: VnaBenchState | null): boolean {
  const session = state?.session;
  if (!session) return false;
  return Boolean(session.command) || session.steps.some((step) => step.status === "running")
    || session.items.some((item) => item.connections.some((connection) => connection.status === "running"))
    || session.checks.some((check) => check.phases.some((phase) => phase.status === "running"));
}

const targetKey = benchTargetKey;
/** Как изделие названо в «Что меряем» и на схеме стенда. */
export const standItemTitle = (target: VnaBenchTarget): string => target.kind === "instrument" ? `${target.number} · ${target.name}`
  : target.kind === "adhoc" ? adhocName(target) : `${unitName(target)} · ${target.name}`;
/** Изделие — по заводскому номеру; без него «КБ1 № 3». Номер задания «ПЗ-…» изделие не называет (владелец 01.12.2026). */
export const unitName = (target: Extract<VnaBenchTarget, { kind: "assembly" }>) =>
  target.serial !== null && target.serial !== undefined && String(target.serial) ? String(target.serial)
    : `${target.item ? `${target.item} ` : ""}№ ${target.position}`;
const adhocName = (target: Extract<VnaBenchTarget, { kind: "adhoc" }>) =>
  target.name || `Сборка ${target.connector_a} – ${target.connector_b}, ${target.cable}, ${formatNumber(target.length_mm)} мм`;
export const targetTitle = (target: VnaBenchTarget) => target.kind === "instrument"
  ? `${target.number} · ${target.name}${target.serial_number ? `, зав. № ${target.serial_number}` : ""}`
  : target.kind === "adhoc" ? adhocName(target) : `${unitName(target)} · ${target.name}`;

/** false — занято другим действием: это не отправлено. */
/** «Кабели на портах»: null — записано, иначе почему нет; `code` пустой — сервер не ответил. */
type StateCables = (input: VnaPortCablesInput) => Promise<{ text: string; code: string } | null>;
type Act = (key: string, operation: () => Promise<VnaBenchState>) => Promise<boolean>;
/** Окна поверх рабочего места: экраны прибора, проверки ВАЦ, методика и справка — из «···», не на главном пути. */
type Panel = "screens" | "checks" | "method" | "info" | null;

type ArinstAct = (key: string, operation: () => Promise<ArinstBenchState>) => Promise<void>;
const ARINST_SAVE_REASON = "Сохранение в КБ/СИ — после стендового сравнения Arinst";
const ARINST_STANDARDS = { OPEN: "открытый конец", SHORT: "короткое замыкание (КЗ)", LOAD: "согласованная нагрузка", THRU: "перемычка для S21" };
const arinstProfileText = (profile: ArinstProfile | null) => profile
  ? `${num(profile.start_hz / 1e6, 3)}–${num(profile.stop_hz / 1e6, 3)} МГц · ${formatNumber(profile.points)} точек · ПЧ ${formatNumber(profile.if_bandwidth_hz)} Гц`
  : "Профиль сеанса не задан";

/** Separate protocol-3 workplace: no ACM, automatic verdict or full two-port claims. */
export function ArinstBench({ instrumentId, pc, agentOnline, lastSeen, connection }: {
  instrumentId: string; pc: string; agentOnline: boolean; lastSeen: string | null; connection?: ReactNode;
}) {
  const [state, setState] = useState<ArinstBenchState | null>(null);
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState("");
  const [feedback, setFeedback] = useState<{ key: string; text: string; failed: boolean } | null>(null);
  const [orientation, setOrientation] = useState<"forward" | "reverse">("forward");
  const [retry, setRetry] = useState(0);
  const pending = useRef(false);
  const generation = useRef(0);
  const mounted = useRef(false);
  const calibrationPanel = useRef<HTMLDetailsElement>(null);
  const accept = (next: ArinstBenchState) => {
    if (next.source !== "arinst" || next.device.instrument_id !== instrumentId) throw new Error("Ответ относится к другому прибору — обновите карточку");
    return next;
  };
  useEffect(() => {
    mounted.current = true;
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    let controller: AbortController;
    async function poll() {
      if (pending.current) { if (active) timer = setTimeout(poll, POLL_MS); return; }
      controller = new AbortController();
      const stamp = generation.current;
      try {
        const next = accept(await arinstBenchApi.state(instrumentId, controller.signal));
        if (active && stamp === generation.current) { setState(next); setLoadError(""); }
      } catch (reason) {
        if (active && stamp === generation.current) setLoadError(failureText(reason, "Не удалось прочитать состояние Arinst — проверьте связь"));
      } finally {
        if (active) timer = setTimeout(poll, POLL_MS);
      }
    }
    void poll();
    return () => { active = false; mounted.current = false; clearTimeout(timer); controller?.abort(); };
    // The instrument is keyed by its registry UUID in AnalyserCard.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [instrumentId, retry]);
  useEffect(() => {
    if (feedback?.text === "Отправлено агенту — ожидается результат" && state && !state.session?.command) {
      setFeedback({ ...feedback, text: state.session?.error ? `Отказ: ${state.session.error}` : !state.session
        ? "Сеанс завершён; состояние обновлено" : "Команда завершена", failed: Boolean(state.session?.error) });
    }
  }, [state, feedback]);

  const act: ArinstAct = async (key, operation) => {
    if (pending.current) return;
    pending.current = true; generation.current += 1;
    setBusy(key); setFeedback({ key, text: "Отправлено…", failed: false });
    try {
      const next = accept(await operation());
      if (mounted.current) { setState(next); setLoadError(""); setFeedback({ key, text: next.session?.command ? "Отправлено агенту — ожидается результат" : "Принято сервером", failed: false }); }
    } catch (reason) {
      if (mounted.current) {
        setFeedback({ key, text: `Отказ: ${failureText(reason, "Команда Arinst не выполнена")}`, failed: true });
        setLoadError("Обновляем состояние после отказа — дождитесь связи с сервером");
      }
    } finally { pending.current = false; if (mounted.current) { setBusy(""); setRetry((value) => value + 1); } }
  };
  const result = (key: string) => feedback?.key === key
    ? <span role="status" className={feedback.failed ? "tone-danger" : "machine-muted"}>{feedback.text}</span> : null;
  if (!state) return <div className="vna-bench">{loadError
    ? <p className="error-banner" role="alert">{loadError} <button type="button" className="secondary" onClick={() => setRetry((value) => value + 1)}>Повторить</button></p>
    : <p className="empty" role="status">Загрузка состояния Arinst…</p>}</div>;

  const { device, session, profile, calibration } = state;
  const open = session?.status === "open";
  const owned = open && session.owned === true;
  const ready = owned && session.state === "ready" && !session.command;
  const connectionReason = loadError || (!device.connection_ready ? "Проверьте привязку прибора и связь с агентом закреплённого ПК" : "");
  const sessionConnectionReason = connectionReason || (!ready ? "Завершите текущий шаг или прервите сеанс" : busy ? "Дождитесь ответа сервера" : "");
  const reconnect = ready && !device.control_ready && device.connection_ready;
  const refreshHint = !device.control_ready && device.connection_ready ? "Подключите прибор через ERP — обновите данные о нём" : "";
  const unavailable = loadError ? "Нет свежего состояния — проверьте связь" : !device.control_ready ? device.reason || "Прибор не готов к управлению через ERP"
    : !open ? "Сначала откройте сеанс" : !owned ? `Сеанс ведёт ${session.operator || "другой сотрудник"}`
      : !ready ? "Завершите текущий шаг или прервите сеанс" : busy ? "Дождитесь ответа сервера" : "";
  const operationReason = (op: string) => unavailable || (!device.supported_ops.includes(op) ? "Операция не подтверждена агентом для этого прибора" : "");
  const current = session?.steps[session.step];
  const awaiting = owned && (session.state === "awaiting_standard" || session.state === "awaiting_dut");
  const standard = current?.args.standard;
  const prompt = standard ? `Подключите ${ARINST_STANDARDS[standard]} в плоскости измерения и подтвердите.`
    : current?.label || "Подключите изделие в выбранной ориентации и подтвердите.";
  const appOpen = Boolean(device.reason?.includes("Закройте ArinstVL"));
  const nextStep = loadError ? "Восстановите связь с ERP" : appOpen ? "Закройте ArinstVL на ПК прибора"
    : refreshHint || (!device.control_ready ? device.reason || "Проверьте подключение прибора" : !open ? "Откройте сеанс через ERP"
      : awaiting ? `Подключите ${standard ? ARINST_STANDARDS[standard] : "изделие"} по инструкции ниже` : session.command ? "Дождитесь выполнения команды" : !profile ? "Задайте профиль сеанса"
        : "Выберите калибровку или снимите диагностические S11/S21");
  const primaryLabel = !open ? "Открыть сеанс через ERP" : reconnect ? "Переподключить через ERP" : awaiting ? "Подключено — измерить"
    : session.command || !ready ? "Выполняется…" : !calibration.valid ? "Калибровать" : "Замерить";
  const primaryReason = !open ? connectionReason : reconnect ? sessionConnectionReason
    : awaiting ? loadError || (!device.control_ready || !current?.human
      || !device.supported_ops.includes(current?.op === "measure_standard" ? "measure_standard" : "capture") ? nextStep : "")
      : operationReason(!calibration.valid ? "measure_standard" : "capture") || (!profile ? "Сначала задайте профиль сеанса" : "");
  function primaryAction() {
    if (busy || primaryReason) return;
    if (!open) void act("session", () => arinstBenchApi.start(instrumentId));
    else if (reconnect) void act("session", () => arinstBenchApi.connect(session.id, session.version));
    else if (awaiting) void act("confirm", () => arinstBenchApi.confirm(session.id, session.version));
    else if (!calibration.valid && calibrationPanel.current) {
      calibrationPanel.current.open = true;
      calibrationPanel.current.querySelector("summary")?.focus();
      calibrationPanel.current.scrollIntoView?.({ block: "nearest" });
    } else void act("capture", () => arinstBenchApi.capture(session.id, session.version, orientation));
  }
  return <div className="vna-bench" style={{ fontVariantNumeric: "tabular-nums" }}>
    <section className="panel vna-bench-head" aria-label="Состояние Arinst">
      <div className="vna-bench-status-row">
        <div className="vna-bench-status-strip" role="status">
          <strong className={loadError || !device.control_ready ? "tone-warn" : ""}>{loadError ? "Нет свежего состояния" : appOpen ? "Закройте ArinstVL на ПК прибора" : refreshHint || (device.control_ready ? "ВАЦ готов" : "ВАЦ не готов")}</strong>
          <span>{calibration.valid ? "Калибровка подтверждена" : "Нужна калибровка"}</span>
          <span>{open ? `Сеанс: ${session.operator || "оператор не указан"}` : "Сеанс не открыт"}</span>
        </div>
        <div className="vna-bench-main-action"><button type="button" className="primary" disabled={Boolean(busy || primaryReason)}
          aria-describedby={primaryReason ? "arinst-action-reason" : undefined} onClick={primaryAction}>{primaryLabel}</button>
          {primaryReason && <span className="machine-muted" id="arinst-action-reason">{primaryReason}</span>}
        </div>
      </div>
      <details className="vna-bench-connection"><summary>Подключение · {pc || "ПК не подтверждён"}{lastSeen ? ` · ${formatMoment(lastSeen)}` : ""}</summary>
      <p className={`analyser-status ${loadError || !device.control_ready ? "tone-warn" : ""}`}>{nextStep}</p>
      <p className="machine-muted">ПК последнего обнаружения: {pc || "не подтверждён"} · Агент этого ПК: {agentOnline ? "на связи" : "связь не подтверждена"}
        {lastSeen ? ` · сигнал ${formatMoment(lastSeen)}` : ""} · Прибор: {loadError ? "данные устарели" : device.control_ready ? "готов к управлению" : "не готов"}
        {` · ArinstVL ${device.control_ready && !loadError ? "закрыт" : appOpen ? "открыт" : "— состояние не подтверждено"}`}</p>
      <p>Для управления через ERP программа ArinstVL должна быть закрыта.</p>
      {connection}
      </details>
      <p className="machine-muted">Связь: протокол ArinstVL</p>
      {loadError && <p role="alert" className="error-banner">{loadError}</p>}
      <div className="analyser-command" aria-label="Сеанс Arinst">
        {open && <>
            {!reconnect && <button type="button" className="secondary" disabled={Boolean(sessionConnectionReason)}
              onClick={() => void act("session", () => arinstBenchApi.connect(session.id, session.version))}>Переподключить через ERP</button>}
            <button type="button" className="secondary" disabled={Boolean(sessionConnectionReason)}
              onClick={() => void act("session", () => arinstBenchApi.close(session.id, session.version))}>Закрыть сеанс</button>
            <button type="button" className="secondary" disabled={Boolean(!owned || busy || loadError || session.state === "releasing")}
              onClick={() => void act("session", () => arinstBenchApi.abort(session.id, session.version))}>Прервать сеанс</button>
          </>}
        {result("session")}
      </div>
      {unavailable && <p className="machine-muted">{unavailable}</p>}
      {session?.error && <p role="alert" className="error-banner">{session.error}</p>}
      {session?.command && <p role="status">Команда выполняется агентом — дождитесь результата. Повторно отправлять её не нужно.</p>}
      {awaiting && <div className="vna-bench-active-check">
        <h3>Подключение: {standard ? ARINST_STANDARDS[standard] : "изделие"}</h3><p>{prompt}</p>
        <div className="analyser-command">{result("confirm")}</div>
      </div>}
    </section>
    <ArinstProfileEditor profile={profile} options={device.options ?? null} reason={operationReason("apply_profile")} act={act} session={session} result={result("profile")} />
    <ArinstCalibration panelRef={calibrationPanel} reason={operationReason("measure_standard") || (!profile ? "Сначала задайте профиль сеанса" : "")} session={session} act={act} result={result("calibration")}
      kits={state.kits ?? []} pinned={state.calibration_kit ?? null} />
    <section className="machine-facts" aria-label="Диагностический замер">
      <h3>Диагностический замер S11 / S21</h3>
      <p className={calibration.valid ? "" : "warning-inline"}>{calibration.valid ? "Калибровка подтверждена" : calibration.status === "blocked"
        ? `Калибровка не подтверждена: ${calibration.reason || "нужна независимая проверка"}`
        : calibration.status === "acquiring" ? "Снимаются меры — следуйте инструкции подключения выше" : calibration.reason || "Калибровка не выполнена"}</p>
      <div className="analyser-command">
        <label>Ориентация <select name="arinst-orientation" value={orientation} onChange={(event) => setOrientation(event.target.value as "forward" | "reverse")}>
          <option value="forward">Прямая</option><option value="reverse">Обратная</option>
        </select></label>
        <button type="button" className="secondary" disabled={Boolean(operationReason("capture") || !profile)}
          onClick={() => session && void act("capture", () => arinstBenchApi.capture(session.id, session.version, orientation))}>Снять S11 / S21</button>{result("capture")}
      </div>
      {(operationReason("capture") || !profile) && <p className="machine-muted">{operationReason("capture") || "Сначала задайте профиль сеанса"}</p>}
      <div className="analyser-command"><button type="button" className="secondary" disabled>Сохранить в КБ/СИ</button>
        <span>{state.acceptance.eligible ? "Диагностическая трасса не предназначена для записи в КБ/СИ" : ARINST_SAVE_REASON}</span></div>
      {!state.acceptance.eligible && <p className="machine-muted">{state.acceptance.message}</p>}
      {state.latest_trace ? <ArinstPartialChart trace={state.latest_trace} /> : <p className="machine-muted">Трасс ещё нет — подключите изделие и снимите S11/S21.</p>}
    </section>
    {session && session.artifacts.length > 0 && <details className="machine-facts"><summary>Квитанции прибора · {session.artifacts.length}</summary>
      <ul>{session.artifacts.map((artifact, index) => <li key={artifact.id}><a href={arinstBenchApi.artifactUrl(session.id, artifact.id)} download>
        Скачать квитанцию {index + 1}</a> <span className="machine-muted" style={{ overflowWrap: "anywhere" }}>SHA-256: {artifact.sha256}</span></li>)}</ul>
    </details>}
  </div>;
}

function ArinstProfileEditor({ profile, options, reason, act, session, result }: {
  profile: ArinstProfile | null; options: ArinstOptions | null; reason: string; act: ArinstAct; session: ArinstBenchState["session"]; result: ReactNode;
}) {
  const unavailable = reason || (!options ? "Переподключите прибор, чтобы получить доступные диапазон и полосу ПЧ" : "");
  const [draft, setDraft] = useState(() => profile
    ? { start: String(profile.start_hz / 1e6), stop: String(profile.stop_hz / 1e6), points: String(profile.points), ifbw: String(profile.if_bandwidth_hz) }
    : { start: "", stop: "", points: "", ifbw: "" });
  const [review, setReview] = useState<ArinstProfile | null>(null);
  const [error, setError] = useState("");
  const signature = JSON.stringify(profile);
  const readback = useRef(signature);
  useEffect(() => {
    if (readback.current === signature) return;
    readback.current = signature;
    setDraft(profile ? { start: String(profile.start_hz / 1e6), stop: String(profile.stop_hz / 1e6), points: String(profile.points), ifbw: String(profile.if_bandwidth_hz) }
      : { start: "", stop: "", points: "", ifbw: "" });
    setReview(null);
    setError("");
    // Reset only on actual readback changes, not on each state poll.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature]);
  function submit(event: FormEvent) {
    event.preventDefault();
    const frequencyHz = (text: string) => {
      const normalized = text.trim().replace(",", ".");
      if (!/^\d+(?:\.\d{1,6})?$/.test(normalized)) return NaN;
      const [whole, fraction = ""] = normalized.split(".");
      return Number(whole) * 1e6 + Number(fraction.padEnd(6, "0"));
    };
    const next = { start_hz: frequencyHz(draft.start), stop_hz: frequencyHz(draft.stop), points: Number(draft.points), if_bandwidth_hz: Number(draft.ifbw) };
    if (!options || ![next.start_hz, next.stop_hz].every(Number.isSafeInteger) || next.start_hz < options.scan_range_hz[0] || next.stop_hz > options.scan_range_hz[1] || next.stop_hz <= next.start_hz
      || !Number.isInteger(next.points) || next.points < 2 || next.points > 1000 || next.stop_hz - next.start_hz < next.points - 1 || !options.bandwidths_hz.includes(next.if_bandwidth_hz)) {
      setError("Укажите возрастающий диапазон прибора с целыми частотами в Гц, 2–1000 разных точек и полосу ПЧ из списка"); return;
    }
    setError(""); setReview(next);
  }
  return <details className="machine-facts"><summary>Профиль · {arinstProfileText(profile)}</summary>
    <form onSubmit={submit}>
      <p>В сеансе: {arinstProfileText(profile)}</p>
      {options && <p className="machine-muted">Диапазон прибора: {num(options.scan_range_hz[0] / 1e6, 3)}–{num(options.scan_range_hz[1] / 1e6, 3)} МГц</p>}
      <div className="form-grid">
        {([['start', 'Начало, МГц'], ['stop', 'Конец, МГц'], ['points', 'Число точек']] as const).map(([key, label]) => <label key={key}>{label}
          <input name={`arinst-${key}`} autoComplete="off" inputMode={key === "points" ? "numeric" : "decimal"} required value={draft[key]}
            onChange={(event) => { setDraft({ ...draft, [key]: event.target.value }); setReview(null); }} /></label>)}
        <label>Полоса ПЧ, Гц<select name="arinst-ifbw" required value={draft.ifbw} onChange={(event) => { setDraft({ ...draft, ifbw: event.target.value }); setReview(null); }}>
          <option value="">Выберите полосу</option>{(options?.bandwidths_hz ?? []).map((value) => <option key={value} value={value}>{formatNumber(value)}</option>)}
        </select></label>
      </div>
      {error && <p role="alert" className="error-banner">{error}</p>}
      <div className="analyser-command"><button type="submit" className="secondary" disabled={Boolean(unavailable)}>Проверить изменения</button>{result}</div>
      {unavailable && <p className="machine-muted">{unavailable}</p>}
      {review && <div className="vna-bench-active-check"><p>В сеансе: {arinstProfileText(profile)} → Применить: {arinstProfileText(review)}. Калибровка станет недействительной.</p>
        <div className="analyser-command"><button type="button" className="primary" disabled={Boolean(unavailable)} onClick={() => {
          if (session) { void act("profile", () => arinstBenchApi.profile(session.id, session.version, review)); setReview(null); }
        }}>Применить профиль сеанса</button><button type="button" className="secondary" onClick={() => setReview(null)}>Отменить изменения</button></div>
      </div>}
    </form>
  </details>;
}

const KIT_GENDERS: Record<KitGender, string> = { female: "меры «розетка» — к вилкам кабелей", male: "меры «вилка» — к розеткам кабелей" };
const KIT_KINDS: Record<string, string> = { OPEN: "ХХ", SHORT: "КЗ", LOAD: "нагрузка", THRU: "проход" };
const mhzRange = (range: [number, number]) => `${formatNumber(range[0], { digits: 0 })}–${formatNumber(range[1], { digits: 0 })} МГц`;

/** Полосы охарактеризованных мер выбранного пола — что ERP подставит в калибровку Arinst. */
export function arinstKitText(kit: ArinstKit, gender: KitGender): string {
  const set = kit.sets.find((item) => item.gender === gender);
  if (!set) return `Меры этого пола в поколении ${kit.generation} не опубликованы`;
  return `ХХ, КЗ, нагрузка: ${mhzRange(set.sol_mhz)}${set.thru_mhz ? `; проход: ${mhzRange(set.thru_mhz)}` : ""} · поколение ${kit.generation} · `
    + set.pieces.map((piece) => `${piece.label} р${piece.revision}`).join(", ");
}

function ArinstCalibration({ reason, session, act, result, panelRef, kits, pinned }: { reason: string; session: ArinstBenchState["session"]; act: ArinstAct; result: ReactNode;
  panelRef: React.RefObject<HTMLDetailsElement | null>; kits: ArinstKit[]; pinned: ArinstBenchState["calibration_kit"] }) {
  const [instruments, setInstruments] = useState<ProductionInstrument[] | null>(null);
  const [opened, setOpened] = useState(false);
  const [kit, setKit] = useState("");
  const [kitReady, setKitReady] = useState(false);
  const [kitReason, setKitReason] = useState("");
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [plane, setPlane] = useState("");
  const [transmission, setTransmission] = useState(true);
  const [gender, setGender] = useState<KitGender>("female");
  useEffect(() => {
    if (!opened || instruments) return;
    let active = true;
    productionApi.instruments().then(({ instruments: rows }) => { if (active) { setInstruments(rows.filter((row) => row.status === "Действует")); setError(""); } })
      .catch((reason) => { if (active) setError(failureText(reason, "Не удалось загрузить реестр мер")); });
    return () => { active = false; };
  }, [opened, attempt, instruments]);
  useEffect(() => {
    setKitReady(false);
    if (!kit) { setKitReason("Выберите зарегистрированный калибровочный набор"); return; }
    let active = true;
    setKitReason("Проверяем роль набора…");
    rfInterfacesApi.get(kit).then(({ rf }) => { if (active) { setKitReady(rf.role === "solt_kit"); setKitReason(rf.role === "solt_kit" ? "" : "Это не набор SOL: набор нагрузок SMA-MF06 не заменяет открытый конец и КЗ"); } })
      .catch((reason) => { if (active) setKitReason(failureText(reason, "Не удалось проверить роль набора")); });
    return () => { active = false; };
  }, [kit]);
  const characterized = kits.find((item) => item.id === kit) ?? null;
  const kitSet = characterized?.sets.find((item) => item.gender === gender) ?? null;
  const disabledReason = reason || (characterized
    ? (!characterized.active ? "Набор SMA-MF06 не охарактеризован — снимите меры на Planar («Характеристика мер») и активируйте набор"
      : !kitSet ? "Меры этого пола не опубликованы в действующем поколении" : "")
    : kitReason || (!kitReady ? "Выберите набор SOL" : "")) || (!plane.trim() ? "Укажите плоскость измерения" : "");
  return <details ref={panelRef} className="machine-facts" onToggle={(event) => setOpened(event.currentTarget.open)}><summary>Калибровка по мерам · открытый конец → КЗ → нагрузка → перемычка</summary>
    <p>Открытый конец, КЗ и нагрузка; для S21 — перемычка. Для набора SMA-MF06 ERP подставляет измеренные на Planar меры действующего поколения на точной сетке сеанса — без идеальных мер.</p>
    <p className="warning-inline">Снятие мер сохраняет исходные данные. Сохранение результата в КБ/СИ — только после стендового сравнения.</p>
    {pinned && <p className="machine-muted">Калибровка идёт по поколению {pinned.generation}: {pinned.pieces.map((piece) =>
      `${KIT_KINDS[piece.kind] ?? piece.kind} ${piece.label} р${piece.revision}`).join(", ")}.</p>}
    {error && <p role="alert" className="error-banner">{error} <button type="button" className="secondary" onClick={() => setAttempt((value) => value + 1)}>Повторить загрузку мер</button></p>}
    {!instruments && !error && <p role="status">Загрузка реестра мер…</p>}
    {instruments?.length === 0 && <p className="machine-muted">В реестре нет действующих мер — добавьте калибровочный набор.</p>}
    <div className="form-grid"><label>Калибровочный набор<select name="arinst-kit" value={kit} onChange={(event) => { setKitReady(false); setKit(event.target.value); }}>
      <option value="">Выберите набор из реестра</option>
      {kits.map((item) => <option key={item.id} value={item.id}>{item.number} · {item.name} — {item.active ? `охарактеризован, поколение ${item.generation}` : "не охарактеризован"}</option>)}
      {instruments?.filter((row) => !kits.some((item) => item.id === row.id)).map((row) => <option key={row.id} value={row.id}>{row.inventory_number} · {row.name}</option>)}
    </select></label>
      {characterized?.active && <label>Меры в плоскости измерения<select name="arinst-kit-gender" value={gender} onChange={(event) => setGender(event.target.value as KitGender)}>
        {characterized.sets.map((item) => <option key={item.gender} value={item.gender}>{KIT_GENDERS[item.gender]}</option>)}
      </select></label>}
      <label>Плоскость измерения<input name="arinst-plane" autoComplete="off" maxLength={300} value={plane} onChange={(event) => setPlane(event.target.value)} /></label>
      <label><span>Передача S21</span><span style={{ display: "flex", alignItems: "center", gap: 8 }}><input type="checkbox" style={{ width: "auto" }} name="arinst-transmission" checked={transmission} onChange={(event) => setTransmission(event.target.checked)} /> С перемычкой</span></label>
    </div>
    {characterized?.active && <p className="num">{arinstKitText(characterized, gender)}</p>}
    <div className="analyser-command"><button type="button" className="secondary" disabled={Boolean(disabledReason)}
      onClick={() => session && void act("calibration", () => (characterized
        ? arinstBenchApi.calibration(session.id, session.version, kit, plane.trim(), transmission, gender)
        : arinstBenchApi.calibration(session.id, session.version, kit, plane.trim(), transmission)))}>Начать калибровку по мерам</button>{result}</div>
    {disabledReason && <p className="machine-muted">{disabledReason}</p>}
  </details>;
}

/** `otkSerial` — заводской номер изделия из карточки ОТК (ссылка `otk_serial`): рабочее место находит его само, как при скане. */
export function VnaBench({ canEdit, connection, otkSerial, close, onJournal, onClassic, fresh = "", onChosen }: {
  canEdit: boolean; connection?: (device: VnaBenchDevice) => ReactNode; otkSerial?: string;
  /** Карточка прибора отдаёт шапку рабочему месту (владелец 04.12.2026): «Журнал замеров» и «Закрыть» — в одной строке. */
  close?: () => void; onJournal?: () => void;
  /** Временно, до проверки этого окна на приборе: открыть старое (`vnaClassic`). */
  onClassic?: () => void;
  /** Окно сменили или открыли заново после сбоя: изделие выбирают заново — на кабелях могло быть не последнее измеренное. Какими словами попросить. */
  fresh?: string;
  /** Изделие выбрано: скан, список, очередь, ссылка ОТК. */
  onChosen?: () => void;
}) {
  const [state, setState] = useState<VnaBenchState | null>(null);
  const [error, setError] = useState("");
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState("");
  const [panel, setPanel] = useState<Panel>(null);
  const [attempt, setAttempt] = useState(0);
  const [notice, setNotice] = useState("");
  const [menuError, setMenuError] = useState("");
  const [bareWanted, setBareWanted] = useState<(1 | 2)[]>([]);
  const [stopping, setStopping] = useState(false);
  // Вопросы — окном ERP: системное окно «ОК» нажимает Enter сканера. Пока отвечали, сеанс мог сменить версию — берём текущий.
  const [ask, askWindow] = useConfirm();
  const stateNow = useRef<VnaBenchState | null>(null);
  /** Последний ответ сервера — сразу и в `stateNow`: кто ждал другой запрос, не должен взять стенд прошлого рендера. */
  const accept = (next: VnaBenchState) => { stateNow.current = next; setState(next); };
  /** Сеанс не открылся: слова сервера стоят на пульте, над «Открыть сеанс», рядом с выбором перехода. */
  const [openError, setOpenError] = useState("");
  // Сколько раз начинали фазу проверки: на кабелях теперь её мера — выбранное изделие с экрана снимается.
  const [checkSteps, setCheckSteps] = useState(0);
  const screens = useActiveScreens(state?.session?.status === "open" && state.session.owned !== false && canEdit);
  const stateRequest = useRef<Promise<VnaBenchState> | null>(null);
  const operationPending = useRef(false);
  const stateGeneration = useRef(0);
  // Последний показанный план каждого изделия сеанса: «Повторить» потерянную развёртку уходит с его отпечатком цепочки.
  const seenPlans = useRef(new Map<string, VnaBenchPlan>());

  useEffect(() => {
    let active = true;
    if (operationPending.current) return;
    const stamp = stateGeneration.current;
    const request = stateRequest.current ?? vnaBenchApi.state();
    stateRequest.current = request;
    request.then((next) => { if (active && stamp === stateGeneration.current) { accept(next); setLoadError(""); } })
      .catch((reason) => { if (active && stamp === stateGeneration.current) setLoadError(failureText(reason, "Не удалось прочитать состояние ВАЦ")); })
      .finally(() => { if (stateRequest.current === request) stateRequest.current = null; });
    return () => { active = false; };
  }, [attempt]);

  const commandBusy = sessionBusy(state);
  useEffect(() => {
    let timer: number | undefined;
    let active = true;
    const schedule = () => {
      if (active) timer = window.setTimeout(() => setAttempt((value) => value + 1), commandBusy ? POLL_MS : 10_000);
    };
    const request = stateRequest.current;
    if (request) void request.then(schedule, schedule);
    else schedule();
    return () => { active = false; window.clearTimeout(timer); };
  }, [commandBusy, attempt]);

  /** Прочитать состояние сейчас, не занимая окно; null — не вышло или идёт действие: его ответ новее. */
  const reload = async (): Promise<VnaBenchState | null> => {
    if (operationPending.current) return null;
    const stamp = stateGeneration.current;
    try {
      const next = await vnaBenchApi.state();
      if (stamp !== stateGeneration.current) return null;
      accept(next);
      return next;
    } catch { return null; }
  };
  const refusalOf = (reason: unknown): string => {
    if (reason instanceof ApiError && reason.status === 409) setAttempt((value) => value + 1);
    const detail = reason instanceof ApiError ? reason.detail as { code?: unknown; message?: unknown } | undefined : undefined;
    return (detail && typeof detail.code === "string"
      ? refusalText({ code: detail.code, message: typeof detail.message === "string" ? detail.message : "" })
      : failureText(reason, "")) || REFUSAL_FALLBACK;
  };
  /** «Повторить» потерянный шаг: сервер сверяет, что на экране то же изделие, и по отметке показанного плана — что переходы на стенде те же. */
  const retryLost = async (open: VnaBenchSession, said: VnaRetrySaid, turned?: BenchChosen["turned"]) => {
    // Сервер постарше потерянное не называет: отметку переходов берём у последнего показанного плана этого изделия.
    const last = said.target || said.capture || said.check_id ? undefined : open.items.at(-1)?.target;
    let text = "", after: VnaBenchState | null = null;
    await act("retry", async () => {
      try { return await vnaBenchApi.retry(open.id, open.version, said, last ? seenPlans.current.get(seenKey(open.id, last)) ?? null : null); }
      catch (reason) { text = turned ? sideDiffers(reason) : ""; if (!text) throw reason; after = await vnaBenchApi.state(); return after; }
    });
    if (text && after) turned?.(text, after);
  };
  // Окно закрыли или сменили, пока ждали ответ: дальше отсюда ничего не уходит — на экране уже другое, и прибор показал бы не то изделие.
  const typed = useRef(new Set<object>());
  const gone = useRef(false);
  useEffect(() => { gone.current = false; return () => { gone.current = true; }; }, []);
  // В проверках кнопки списка — внизу, слова об отказе — вверху: на телефоне нажатие осталось бы без ответа.
  const refusal = useRef<HTMLDivElement>(null);
  useEffect(() => { if (panel === "checks" && error) refusal.current?.scrollIntoView?.({ block: "nearest" }); }, [error]);
  const act: Act = async (key, operation) => {
    if (operationPending.current || gone.current) return false;
    operationPending.current = true;
    stateGeneration.current += 1;
    stateRequest.current = null;
    setBusy(key); setError(""); setOpenError("");
    try {
      accept(await operation());
      setLoadError("");
    } catch (reason) {
      (key.startsWith("open") ? setOpenError : setError)(refusalOf(reason));
      setAttempt((value) => value + 1);
    } finally {
      operationPending.current = false;
      setBusy("");
    }
    return true;
  };
  /** «Показать на ВАЦ»: отказ возвращается строкой — его показывает тот, кто вызвал (окно экрана, строка вида). */
  const showScreen = async (screenId: string): Promise<string> => {
    if (gone.current) return "Окно закрыто — экран на ВАЦ не отправлен";
    const open = state?.session?.status === "open" ? state.session : null;
    if (!open) return "Сеанс не открыт — сначала откройте сеанс";
    if (operationPending.current) return "Дождитесь окончания предыдущего действия и нажмите ещё раз";
    operationPending.current = true;
    stateGeneration.current += 1;
    stateRequest.current = null;
    setBusy("show-screen");
    try {
      accept(await vnaBenchApi.showScreen(open.id, open.version, screenId));
      return "";
    } catch (reason) {
      return refusalOf(reason);
    } finally {
      operationPending.current = false;
      setBusy("");
    }
  };

  /** «Поменять кабели местами»: null — записано; `code` — отказал сервер, без него — ответа не было. Прибору ничего не отправляется. */
  const stateCables: StateCables = async (input) => {
    if (gone.current || operationPending.current) return { text: "Дождитесь окончания предыдущего действия и нажмите ещё раз", code: "" };
    operationPending.current = true;
    stateGeneration.current += 1;
    stateRequest.current = null;
    setBusy("port-cables"); setOpenError("");
    try {
      accept(await vnaBenchApi.portCables(input));
      return null;
    } catch (reason) {
      setAttempt((value) => value + 1);   // стенд уже другой — покажем его
      const refused = reason instanceof ApiError && reason.status >= 400 && reason.status < 500;
      return { text: refusalOf(reason), code: refused ? String((reason.detail as { code?: unknown } | undefined)?.code ?? "refused") : "" };
    } finally {
      operationPending.current = false;
      setBusy("");
    }
  };

  if (!state) {
    return <section className="vna-bench" aria-label="ВАЦ — рабочее место">
      {(close || onJournal) && <div className="vna-head"><div className="vna-head-title"><h2>ВАЦ</h2></div>
        <div className="vna-head-actions">{close && <button type="button" className="secondary" onClick={close}>Закрыть</button>}</div></div>}
      {loadError ? <>
        <div className="error-banner" role="alert">{loadError}</div>
        <button type="button" className="secondary small" onClick={() => setAttempt((value) => value + 1)}>Повторить</button>
      </> : <p className="empty" role="status">Загрузка…</p>}
    </section>;
  }
  const session = state.session?.status === "open" ? state.session : null;
  // Чужой сеанс виден, но управлять им может только тот, кто его открыл.
  const canAct = canEdit && (!session || session.owned !== false);
  // Остановить и восстановить чужой сеанс может администратор: открывший мог уйти, а прибор нужен.
  const canRecover = canEdit && Boolean(session) && (session?.owned !== false || Boolean(session?.can_recover));
  const notReady = !state.device.agent_online || state.device.vna_online === false
    || state.device.s2vna_ready !== true || Boolean(state.device.refusal) || Boolean(loadError) || Boolean(state.restore_fence);
  // Остановка или закрытие сеанса ждёт выключенный ВАЦ (03.12, 07.12): текст — по отчёту агента с ПК сеанса.
  const waitsForVna = Boolean(session?.vna_wait) && session?.command?.state === "queued";
  const fence = state.restore_fence ?? null;
  // Переход на кабеле при калибровке: выбор до сеанса; новый сеанс вместо открытого — с тем же, что стоит.
  const adapterChoice = portChoice(state, session, bareWanted, standPorts(state, session).ports);
  /** Открыть сеанс (для КБ — на полосе ЭТК задания); открытый сеанс сначала закрывается. */
  const open = (input?: VnaBenchSessionInput) => act(input?.assembly ? "open-kb" : input?.characterization ? "open-kit" : "open", async () => {
    if (session) await vnaBenchApi.close(session.id, session.version);
    return vnaBenchApi.startSession({ ...input, ...withoutAdapter(adapterChoice), ...(session ? {} : seenCables(state)) });
  });
  const transfer = (target: VnaAgent) => act("transfer", async () => {
    const offer = state.device.transfer;
    if (!offer || !state.device.instrument_id) return state;
    setNotice("");
    await vnaCaptureApi.transfer(state.device.instrument_id, offer.serial, offer.owner_id, target.id);
    setNotice(`ВАЦ перенесён на ${target.pc}`);
    return vnaBenchApi.state();
  });
  const closePanel = () => setPanel(null);
  /** Отказ и потеря связи — в том окне, которое открыто: под ним их не видно. */
  const messages = <>
    {(error || session && openError) && <div ref={refusal} className="error-banner" role="alert">{error || openError}</div>}
    {loadError && <div className="warning-inline" role="status">{loadError} Показано последнее известное состояние.</div>}
  </>;
  // Остановка закрывает сеанс, а с ним и калибровку — подтверждение одно на все кнопки (22.12.2026).
  const abortCommand = () => setStopping(true);
  const stopSession = () => {
    setStopping(false);
    if (session) void act("abort", () => vnaBenchApi.abort(session.id, session.version, session.failure !== undefined && state.calibration.valid));
  };
  /** Спросить и сделать с тем же сеансом, что открыт сейчас; за время ответа его закрыли — ничего. */
  const onOpen = async (question: ConfirmQuestion, then: (now: VnaBenchSession) => unknown) => {
    const id = session?.id;
    if (!id || !await ask(question)) return;
    const now = stateNow.current?.session;
    if (now?.id === id && now.status === "open") void then(now);
  };
  const releaseUnrestored = () => {
    void onOpen({ title: "Закрыть сеанс без восстановления?", action: "Закрыть без восстановления", danger: true, text: "Настройки оператора на S2VNA не вернутся — проверьте их на приборе вручную. "
      + `Если агент ответит, что прежняя операция могла продолжиться, — перезапустите S2VNA, нажмите «${STOP_LABEL}», `
      + "и только если возврат настроек снова не пройдёт — «Закрыть без восстановления». Действие записывается в журнал." },
      (now) => act("release-unrestored", () => vnaBenchApi.releaseUnrestored(now.id, now.version)));
  };
  const stuck = session?.state === "recovery_required" && !session.command;
  // Идёт замер изделия: строка действия держит «Прервать», полоса «Выполняется…» не дублирует строку состояния (VNA-T1b).
  const measuring = Boolean(session?.items.some((entry) => entry.connections.some((connection) => connection.status === "running")));
  const closeSession = () => {
    if (session) void onOpen({ title: "Закрыть сеанс?", action: "Закрыть сеанс", danger: true, text: `${lossText(state, session)} Шаги сеанса будут сброшены.` },
      (now) => act("close", () => vnaBenchApi.close(now.id, now.version)));
  };
  /** Редкая проверка из «···»: её сохранённый экран — на ВАЦ (нагрузка на портах, шевеление кабелей). */
  const rare = (purpose: "load" | "flex") => {
    const screen = screenFor(screens, purpose);
    if (!screen) return;
    void showScreen(screen.id).then(setMenuError);
  };
  /** Старое окно стенда не ведёт: переходы, поставленные на этой схеме, оно не сменит — об этом до перехода. Стенд сеанса записан
   *  здесь — сервер не примет выбор старого окна и тогда, когда со схемы всё снято: только новый сеанс начинается без него. */
  const toClassic = async () => {
    const put = Boolean(state.stand?.stored) || (state.stand?.links ?? []).some((entry) => entry.links.length > 0);
    const lost = typed.current.size > 0;
    if ((put || lost) && !await ask({ title: "Перейти в старое окно?", action: "Перейти в старое окно", text: <>
      {lost && <p>{TYPED_TEXT}</p>}
      {put && <>
      <p>Старое окно не умеет менять переходы, поставленные здесь. Перед переходом снимите переходы на обоих портах («Снять»), закройте сеанс и откройте новый.</p>
      <p>Иначе заменить там переход у КБ не получится: сервер откажет до конца сеанса. Отказ из-за стороны перехода оно только покажет словами, план заново не прочитает.</p>
      </>}
    </> })) return;
    onClassic?.();
  };
  const head = (scan: ReactNode) => <BenchHead state={state} scan={scan} session={session} close={close} onJournal={onJournal}
    menu={<>
      <button type="button" onClick={() => setPanel("method")}>Методика проверки</button>
      {session && canAct && <button type="button" onClick={() => setPanel("screens")}>Настроить экраны ВАЦ</button>}
      {session && canAct && <button type="button" onClick={() => setPanel("checks")}>Проверки ВАЦ (неделя, месяц)</button>}
      {session && canAct && screenFor(screens, "load") && <button type="button" disabled={Boolean(busy) || Boolean(session.command) || !state.calibration.valid}
        onClick={() => rare("load")}>Проверка калибровки (нагрузка)</button>}
      {session && canAct && screenFor(screens, "flex") && <button type="button" disabled={Boolean(busy) || Boolean(session.command) || !state.calibration.valid}
        onClick={() => rare("flex")}>Проверка кабелей (шевеление)</button>}
      <button type="button" onClick={() => setPanel("info")}>Справка: подключение и прибор</button>
      {onClassic && <button type="button" onClick={() => void toClassic()}>Старое окно</button>}
      {session && canRecover && (session.command ? session.state !== "aborting" : stuck && session.can_retry) && <button type="button" className="danger-text"
        disabled={Boolean(busy)} onClick={abortCommand}>{STOP_LABEL}</button>}
      {stuck && session?.can_retry && canEdit && session.can_release_unrestored && <button type="button" className="danger-text" disabled={Boolean(busy)}
        onClick={releaseUnrestored}>Закрыть без восстановления</button>}
      {session && canAct && <><hr /><button type="button" className="danger-text" disabled={Boolean(busy) || Boolean(session.command)} onClick={closeSession}>Закрыть сеанс</button></>}
    </>} />;
  return <Typed.Provider value={typed.current}><section className="vna-bench vb" aria-label="ВАЦ — рабочее место">
    <ObjectPanel fresh={fresh} onChosen={onChosen} latest={stateNow} reload={reload} linkedNumber={otkSerial} state={state} session={session} calibrationValid={state.calibration.valid} canEdit={canAct}
      busy={Boolean(busy) || commandBusy} blockedStart={notReady} act={act} open={open}
      freshReadings={!loadError && state.device.agent_online && state.device.vna_online !== false}
      view={session && canAct && state.calibration.valid ? (assembly: boolean) => <ViewSwitch session={session} screens={screens} assembly={assembly}
        disabled={Boolean(busy) || Boolean(session.command)} show={showScreen} /> : undefined}
      loadError={loadError} openError={session ? "" : openError} forgetOpenError={() => setOpenError("")} stateCables={stateCables} adapterChoice={adapterChoice} onAdapter={(port, off) => { setOpenError(""); setBareWanted((now) => [...now.filter((one) => one !== port), ...(off ? [port] : [])]); }}
      openChecks={session && canAct ? () => setPanel("checks") : undefined} checkSteps={checkSteps}
      abort={session?.command && canRecover && session.state !== "aborting" ? abortCommand : undefined} abortBusy={Boolean(busy)}
      onPlan={(target, plan) => { if (session) seenPlans.current.set(seenKey(session.id, target), plan); }}
      visible header={(scan, chosen, restoreLinks) => <>
    {head(scan)}
    <div className="vb-alerts">
    {menuError && <div className="error-banner" role="alert">{menuError}</div>}
    {state.device.transfer && canEdit && <div className="form-actions">
      {state.device.transfer.agents.map((target) => <button type="button" className="secondary" key={target.id}
        disabled={Boolean(busy)} onClick={() => void transfer(target)}>
        {busy === "transfer" ? "Переносим ВАЦ…" : `Перенести ВАЦ на ${target.pc}`}
      </button>)}
    </div>}
    {notice && <p role="status" className="success-banner">{notice}</p>}
    {state.device.transfer_blocked_reason && <p className="warning-inline">{state.device.transfer_blocked_reason}</p>}
    {panel !== "checks" && messages}
    {session && session.owned === false && <div className="warning-inline" role="status">
      Сеанс открыл {session.operator ?? "другой сотрудник"} — управлять им может только он.</div>}
    {session?.command && !(measuring && !waitsForVna) && <div className="vna-bench-command" role="status">
      <span>{waitsForVna
        // Владелец 03.12: «всё ещё висит». Остановка вернёт настройки оператора — без включённого ВАЦ её не выполнить.
        ? `${session.vna_wait}, с ${clock(session.command.since)}. Включите ВАЦ и S2VNA — агент `
          + `${session.state === "aborting" ? "вернёт настройки прибора и закроет сеанс" : "закроет сеанс"} сам.`
        : `Выполняется: ${session.command.label}${session.command.state === "queued" ? " — ждёт агента" : ""}, с ${clock(session.command.since)}`}</span>
      {/* 04.12.2026: ВАЦ так и не подключили — администратор закрывает сеанс без него; настройки вернёт агент позже. */}
      {waitsForVna && canEdit && session.can_close_without_vna && <button type="button" className="secondary small" disabled={Boolean(busy)}
        onClick={() => {
          void onOpen({ title: "Закрыть сеанс без ВАЦ?", action: "Закрыть без ВАЦ", danger: true, text: "Сеанс будет закрыт без возврата настроек прибора. Настройки вернутся автоматически, когда ВАЦ снова "
            + "подключат; до этого новый сеанс на этом приборе не откроется." },
            (now) => act("close-without-vna", () => vnaBenchApi.closeWithoutVna(now.id, now.version)));
        }}>{busy === "close-without-vna" ? "Закрываем…" : "Закрыть без ВАЦ"}</button>}
      {waitsForVna && canEdit && !session.can_close_without_vna && session.close_without_vna_reason
        && <span className="machine-muted">{session.close_without_vna_reason}</span>}
      {canRecover && session.state !== "aborting" && <button type="button" className="secondary small" disabled={Boolean(busy)} onClick={abortCommand}>Прервать</button>}
    </div>}
    {fence && <div className="vna-bench-command" role="status">
      <span>{`ВАЦ ${fence.note}: сеанс закрыт без ВАЦ${fence.closed_at ? ` ${formatMoment(fence.closed_at)}` : ""}`
        + `${fence.closed_by ? ` (${fence.closed_by})` : ""}. Настройки вернутся автоматически, когда ВАЦ подключат к ПК ${fence.pc}; `
        + `до этого новый сеанс на этом приборе не откроется, а ПК ${fence.pc} занят управлением ВАЦ — сканы на нём ждут.`}</span>
      {canEdit && fence.can_waive_restore && <button type="button" className="secondary small" disabled={Boolean(busy)}
        onClick={() => {
          void ask({ title: "Снять блокировку без возврата настроек?", action: "Снять блокировку", danger: true, text: "Настройки оператора на S2VNA не вернутся — проверьте их на "
            + "приборе вручную. Действие записывается в журнал." }).then((yes) => { if (yes)
            void act("waive-restore", () => vnaBenchApi.waiveRestore(fence.session_id, fence.version)); });
        }}>{busy === "waive-restore"
          ? "Снимаем блокировку…" : "Резервная копия настроек утеряна — снять блокировку (проверьте настройки ВАЦ вручную)"}</button>}
    </div>}
    {session && <BenchFailure session={session} chosen={chosen} canRecover={canRecover} busy={Boolean(busy)} busyKey={busy} onStop={abortCommand}
      onRetry={(said) => void retryLost(session, said, chosen.turned)} onRestoreLinks={restoreLinks}
      onReleaseUnrestored={canEdit && session.can_release_unrestored ? releaseUnrestored : null} />}
    {session?.screen_note && <p className="machine-muted">{session.screen_note}</p>}
    </div></>} />
    {askWindow}
    {stopping && session && <StopWindow session={session} calibration={state.calibration} busy={Boolean(busy)} onConfirm={stopSession} close={() => setStopping(false)} />}
    {panel === "checks" && session && <PageWindow label="Проверки ВАЦ" close={closePanel} size="table" scanRefusal="Скан не принят: закройте окно проверок и отсканируйте ещё раз.">
      <div className="panel vna-window vna-bench vna-checks-window">
        <div className="vna-window-head"><h2>Проверки ВАЦ</h2>
          <button type="button" className="secondary" aria-label="Закрыть" title="Закрыть (Esc)" onClick={closePanel}>×</button></div>
        <p className="machine-muted">{CHECKS_WHAT}</p>
        {messages}
        <ChecksPanel state={state} session={session} canEdit={canAct} busy={Boolean(busy)}
          act={(key, operation) => { setCheckSteps((steps) => steps + 1); return act(key, operation); }} />
      </div>
    </PageWindow>}
    {panel === "screens" && session && <PageWindow label="Экраны ВАЦ" close={closePanel} size="table">
      <div className="panel vna-window vna-bench">
        <div className="vna-window-head"><h2>Экраны ВАЦ</h2>
          <button type="button" className="secondary small" onClick={closePanel}>Закрыть</button></div>
        <VnaScreensEditor session={session} calibrationValid={state.calibration.valid} canEdit={canEdit} show={showScreen} />
      </div>
    </PageWindow>}
    {panel === "info" && <PageWindow label="Подключение ВАЦ" close={closePanel} size="m">
      <div className="panel vna-window">
        <div className="vna-window-head"><h2>Подключение ВАЦ</h2>
          <button type="button" className="secondary small" onClick={closePanel}>Закрыть</button></div>
        <BenchInfo state={state} connection={connection?.(state.device)} />
        <p className="machine-muted">{CHECKS_WHAT}</p>
      </div>
    </PageWindow>}
    {panel === "method" && <VnaMethodWindow close={closePanel} />}
  </section></Typed.Provider>;
}

const seenKey = (sessionId: string, target: VnaBenchTarget) => `${sessionId}:${benchTargetKey(target)}`;

function temperatureText(state: VnaBenchState): string {
  const t = state.device.temperatures;
  if (!t) return "нет данных";
  const vna = t.vna_c.map((value) => value === null ? "—" : `${num(value, 1)} °C`).join(" / ");
  return `ВАЦ ${vna} · АКМ ${t.acm_c === null ? "—" : `${num(t.acm_c, 1)} °C`}`;
}

export function dueText(due: VnaBenchDue | undefined): { text: string; tone: string } {
  if (!due) return { text: "нет данных", tone: "tone-neutral" };
  const day = due.due_at ? formatMoment(due.due_at).slice(0, 5) : "";
  const annulled = due.annulled ? "последняя аннулирована" : "";
  const said = (text: string, tone: string) => ({ text: [text, annulled].filter(Boolean).join(", "), tone });
  if (due.status === "ok") return said(`до ${day}`, "tone-ok");
  if (due.status === "failed") return said("не пройдена — замеры остановлены", "tone-danger");
  if (due.status === "due") return said(day ? `сегодня, ${day}` : annulled ? "" : "ещё не выполнялась", "tone-warn");
  return said(day ? `просрочена с ${day}` : "просрочена", "tone-danger");
}

/** Шапка: прибор, связь, чей сеанс, до какого часа калибровка; поле скана, «Журнал замеров», «···» (всё редкое) и ×. */
function BenchHead({ state, session, scan, close, onJournal, menu }: {
  state: VnaBenchState; session: VnaBenchSession | null; scan: ReactNode; close?: () => void; onJournal?: () => void; menu: ReactNode;
}) {
  const { device, calibration } = state;
  const online = device.agent_online && device.vna_online !== false, left = calibrationLeft(calibration, Date.now());
  const fact = (name: string, value: ReactNode) => <div><dt>{name}</dt><dd>{value}</dd></div>;
  const closeMenu = (event: React.MouseEvent<HTMLDivElement>) => {
    if ((event.target as HTMLElement).closest("button")) (event.currentTarget.closest("details") as HTMLDetailsElement | null)?.removeAttribute("open");
  };
  return <header className="vb-top">
    <h2>ВАЦ {device.instrument_number} <span>{device.model}</span></h2>
    <dl className="vb-facts">{fact("Связь", online ? "есть" : <span className="tone-danger">нет</span>)}
      {session && fact("Сеанс", session.operator ?? "—")}
      {device.warmup_min !== null && (device.warmup_min < 40 ? fact("Прогрев", <span className="tone-warn">{formatNumber(device.warmup_min)} из 40 мин</span>) : !session && fact("Прогрев", `${formatNumber(device.warmup_min)} мин`))}
      {fact("Калибровка", session && calibration.valid && calibration.valid_until ? <>до {clock(calibration.valid_until)}
        {left !== null && <span className="vb-meter" aria-hidden="true"><i style={{ width: `${Math.round(left * 100)}%` }} /></span>}</> : "нет")}</dl>
    <div className="vb-top-actions">{scan}
      {onJournal && <button type="button" className="secondary" onClick={onJournal}>Журнал замеров</button>}
      <details className="vna-more">
        <summary aria-label="Ещё" title="Ещё">⋯</summary>
        <div className="vna-more-menu" role="group" aria-label="Ещё" onClick={closeMenu}>{menu}</div>
      </details>
      {close && <button type="button" className="secondary vb-icon" onClick={close} aria-label="Закрыть">×</button>}</div>
  </header>;
}

/** «Справка»: ПК, связь, прибор, прогрев, температура, калибровка и сроки проверок; ниже — подключение агента. */
function BenchInfo({ state, connection }: { state: VnaBenchState; connection?: ReactNode }) {
  const { device, calibration } = state;
  const ready = device.s2vna_ready === true;
  const weekly = dueText(state.due.find((due) => due.kind === "weekly"));
  const monthly = dueText(state.due.find((due) => due.kind === "monthly"));
  return <>
    <dl className="vna-bench-facts">
      <div><dt>ПК</dt><dd>{device.bound_pc ?? device.pc_name ?? "—"} <span className={device.agent_online ? "tone-ok" : "tone-danger"}>{device.agent_online ? "Агент на связи" : "Агент не на связи"}</span></dd></div>
      <div><dt>ВАЦ</dt><dd>{device.instrument_number} {device.model}{device.serial ? `, зав. № ${device.serial}` : ""}
        {device.vna_online !== undefined && <span className={device.vna_online ? "tone-ok" : "tone-warn"}> · {device.vna_online ? "ВАЦ на связи" : "ВАЦ не подключён"}</span>}</dd></div>
      <div><dt>S2VNA</dt><dd className={ready ? "tone-ok" : "tone-warn"}>{ready ? "Готов" : device.s2vna_ready === false
        ? `Не готов${device.warmup_min !== null ? ` — прогрев ${device.warmup_min} из 40 мин` : ""}` : "нет данных"}</dd></div>
      <div><dt>Прогрев</dt><dd>{device.warmup_min === null ? "не подтверждён (нужно 40 мин)" : `${formatNumber(device.warmup_min)} мин`}</dd></div>
      <div><dt>Температура</dt><dd className="num">{temperatureText(state)}</dd></div>
      <div><dt>Калибровка</dt><dd className={calibration.valid ? "tone-ok" : ""}>{calibration.valid
        ? `действует до ${clock(calibration.valid_until)}` : calibration.reason ?? "нет"}</dd></div>
      <div><dt>Еженедельная проверка</dt><dd className={weekly.tone}>{weekly.text}</dd></div>
      <div><dt>Ежемесячная проверка</dt><dd className={monthly.tone}>{monthly.text}</dd></div>
    </dl>
    {!connection && device.last_seen_pc && device.last_seen_pc !== (device.bound_pc ?? device.pc_name) && <p className="machine-muted">
      Последний раз ВАЦ виден {formatMoment(device.last_seen_at)} на {device.last_seen_pc}.</p>}
    {connection}
  </>;
}

function StepList({ session, calibrationValid, calibrationReason }: {
  session: VnaBenchSession; calibrationValid: boolean; calibrationReason: string | null;
}) {
  const byKey = new Map(session.steps.map((step) => [step.key, step]));
  const order = benchSteps(session);
  const current = order.find((key) => byKey.get(key)?.status !== "passed");
  const currentStep = current ? byKey.get(current) : undefined;
  // «Не годен» или отказ из-за калибровки (К?, температура, 4 ч) — только новая калибровка (СТО 11.4, 11.5).
  // Отказ по другой причине (прибор занят, агент не на связи) — причина и «Повторить» того же шага.
  const failed = currentStep?.status === "failed"
    || (currentStep?.status === "refused" && CALIBRATION_REFUSALS.has(currentStep.refusal?.code ?? ""));
  const refused = currentStep?.status === "refused" && !failed;
  const expired = !current && !calibrationValid;
  return <div className="panel vna-bench-steps-panel">
    <ol className="vna-bench-steps" aria-label="Шаги сеанса">
      {order.map((key, index) => {
        const step: VnaBenchStep = byKey.get(key) ?? { key, status: "pending", result_text: null, refusal: null, finished_at: null };
        const isCurrent = key === current;
        return <li key={key} className={isCurrent ? "current" : ""} aria-current={isCurrent ? "step" : undefined}>
          <div className="vna-bench-step-title"><span className="vna-bench-step-no">{index + 1}</span><strong>{STEP_TITLES[key]}</strong>
            <Chip status={step.status} />{step.finished_at && <span className="muted-text num">{formatMoment(step.finished_at)}</span>}</div>
          {step.result_text && <div className="num">{step.result_text}</div>}
          {step.refusal && <div className="tone-danger">{refusalText(step.refusal)}</div>}
        </li>;
      })}
    </ol>
    {(current || expired) && <div className="vna-bench-prompt" role="status">
      <span>{expired ? <><strong>Калибровка недействительна.</strong> {calibrationReason ?? ""} {STEP_HINTS.calibration}</>
        : failed ? <><strong>{STEP_TITLES[current as VnaBenchStepKey]}: не пройдено.</strong> Проверьте соединения и затяжку, затем
          откалибруйте заново. {STEP_HINTS.calibration}</>
          : refused ? <><strong>{STEP_TITLES[current as VnaBenchStepKey]}: команда не выполнена.</strong>{" "}
            {refusalText(currentStep?.refusal ?? { code: "refused", message: "" })} Устраните причину и повторите.</>
          : <><strong>{STEP_TITLES[current as VnaBenchStepKey]}.</strong> {STEP_HINTS[current as VnaBenchStepKey]}</>}</span>
    </div>}
  </div>;
}

/** Подпись графика плана: сервер шлёт «Модуль S21» — на экране «Передача (S21), дБ» (только показ). */
const planTraceTitle = (label: string) => {
  const match = /^Модуль (S11|S21|S12|S22)$/.exec(label);
  return match ? lossTitle(match[1] as "S11" | "S21" | "S12" | "S22") : label;
};
const freqText = (mhz: number) => mhz >= 1000 ? `${formatNumber(mhz / 1000, { digits: 2 })} ГГц` : `${formatNumber(mhz, { digits: 0 })} МГц`;
const ifbwText = (hz: number) => `${formatNumber(hz >= 1000 ? hz / 1000 : hz, { digits: 1 })} ${hz >= 1000 ? "кГц" : "Гц"}`;

/** «Настройки замера» одной строкой (владелец 04.12.2026): верхняя частота, точки, ПЧ, мощность, графики. */
export function planSummary(plan: VnaBenchPlan): string {
  return [`верхняя частота ${freqText(plan.band_mhz[1])}`, `${formatNumber(plan.points, { digits: 0 })} точек`, `ПЧ ${ifbwText(plan.ifbw_hz)}`,
    dbm(plan.power_dbm), plan.traces.length ? `графики: ${plan.traces.map((trace) => glueUnits(planTraceTitle(trace.label))).join(", ")}` : ""]
    .filter(Boolean).join(" · ");
}

function PlanDetails({ plan, more = [] }: { plan: VnaBenchPlan; more?: string[][] }) {
  return <dl className="vna-bench-plan">
    <div><dt>Экран</dt><dd>{plan.screen_name || "—"}</dd></div>
    {more.filter(([, value]) => value).map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}
    <div><dt>Полоса</dt><dd className="num">{bandMhz(plan.band_mhz[0], plan.band_mhz[1])}</dd></div>
    <div><dt>Точек</dt><dd className="num">{formatNumber(plan.points, { digits: 0 })}</dd></div>
    <div><dt>ПЧ</dt><dd className="num">{ifbwText(plan.ifbw_hz)}</dd></div>
    <div><dt>Мощность</dt><dd className="num">{formatNumber(plan.power_dbm, { digits: 1 })} дБм</dd></div>
    <div className="wide"><dt>Графики</dt><dd>{plan.traces.map((trace) => glueUnits(`${planTraceTitle(trace.label)} (${trace.scale})`)).join(" · ") || "—"}</dd></div>
  </dl>;
}

/** Через что меряют СИ — номерами: «через ВО.914, ВО.915», «парный переход: ВО.974». `wantsPair` — без пары сервер его не меряет. */
export const fixtureSummary = (target: Extract<VnaBenchTarget, { kind: "instrument" }>, numberOf: (id: string) => string, wantsPair: boolean) => {
  const ids = [...fixtureChain(target.left), ...fixtureChain(target.right)].map((one) => one.instrument_id), numbers = ids.map(numberOf);
  const chain = !ids.length ? wantsPair && !target.pair_with ? "" : "напрямую" : numbers.every(Boolean) ? `через ${numbers.join(", ")}` : `переходов в цепочке: ${ids.length}`;
  const pair = target.pair_with ? `парный переход: ${numberOf(target.pair_with) || target.pair_number || "выбран"}` : wantsPair ? "парный переход: не выбран" : "";
  return [chain, pair].filter(Boolean).join(" · ");
};
/** Норма объекта одной строкой (один раз на экране): «норма КСВН ≤ 1,298, 1–4 000 МГц (IEC 61169-8)». */
function ObjectPanel({ fresh = "", onChosen, linkedNumber, state, session, calibrationValid, canEdit, busy, blockedStart, act, open, header, visible, freshReadings, view, loadError,
  openChecks, checkSteps = 0, abort, abortBusy = false, onPlan, openError = "", forgetOpenError, stateCables, latest, reload, adapterChoice, onAdapter }: {
  /** Слова сервера «сеанс не открылся» — о том изделии и о том состоянии стенда, при которых нажали. */
  openError?: string; forgetOpenError: () => void;
  /** Записать, какой кабель на каком порту; "" — записано, иначе — почему нет. */
  stateCables: StateCables;
  /** Последний ответ сервера: может быть новее `state` этого рендера. */
  latest: { current: VnaBenchState | null };
  reload: () => Promise<VnaBenchState | null>;
  adapterChoice: StandPortChoice | null; onAdapter: (port: 1 | 2, off: boolean) => void;
  fresh?: string; onChosen?: () => void; linkedNumber?: string; state: VnaBenchState; visible: boolean; loadError?: string;
  /** Шапка и полосы над рабочим местом: поле скана и что выбрано на экране — полоса неудачи сверяет с потерянным и может вернуть его
   *  переходы на схему. */
  header: (scan: ReactNode, chosen: BenchChosen, restoreLinks: () => void) => ReactNode;
  /** «Пора проверить ВАЦ — проверить» в строке состояния. */
  openChecks?: () => void; checkSteps?: number;
  /** «Прервать» идущий замер — в строке действия (VNA-T1b), без второй серой полосы; abortBusy — идёт другое действие окна. */
  abort?: () => void; abortBusy?: boolean;
  /** Каждый показанный план: для «Повторить» потерянную развёртку. */
  onPlan?: (target: VnaBenchTarget, plan: VnaBenchPlan) => void;
  freshReadings: boolean;
  session: VnaBenchSession | null; calibrationValid: boolean; canEdit: boolean; busy: boolean; blockedStart: boolean; act: Act;
  open: (input?: VnaBenchSessionInput) => Promise<unknown>;
  /** «Вид на ВАЦ» в строке действия: три кнопки; assembly — экран сборки вместо экрана перехода. */
  view?: (assembly: boolean) => ReactNode;
}) {
  const [query, setQuery] = useState("");
  const [candidates, setCandidates] = useState<VnaBenchTarget[] | null>(null);
  // Страницу открыли заново: на неудачном шаге на экране потерянное, с его переходами; на фазе проверки на кабелях её мера.
  const [target, showTarget] = useState<VnaBenchTarget | null>(() => { if (fresh) return null; const last = session?.failure?.target ? withLinks(session.failure.target, session.failure.target)
    : (session?.failure?.check_id || openCheck(session)?.status === "running" ? null : session?.items.at(-1)?.target ?? null); return last ? pairLinks(withoutPorts(last), state) : null; });
  // Что на схеме СЕЙЧАС: пока сервер отвечает, оператор уже мог отсканировать другое изделие — поздний ответ его не возвращает.
  const failedStep = session?.state === "recovery_required" && !session.command;
  const [ask, askWindow] = useConfirm();
  /** Что оператор поставил или подтвердил для этой пары, по портам: порт, который он не трогал, остаётся чужим. */
  const [pairStand, setPairStand] = useState<{ key: string; ports: Record<number, string> }>({ key: "", ports: {} });
  const confirmPorts = (one: VnaBenchTarget, ports: Record<number, string>) => setPairStand((was) => ({ key: benchTargetKey(one), ports: { ...(was.key === benchTargetKey(one) ? was.ports : {}), ...ports } }));
  const targetNow = useRef(target);
  const setTarget = (next: VnaBenchTarget | null) => { targetNow.current = next; showTarget(next); };
  const [plan, setPlan] = useState<VnaBenchPlan | null>(null);
  // Прочитанный план, экран которого на ВАЦ ещё не отправлен: прибор был занят.
  const [planned, setPlanned] = useState<{ target: VnaBenchTarget; request: number } | null>(null);
  // The session the plan was made for: right after a reopen the old plan still says «another calibration».
  const [planSession, setPlanSession] = useState<string | null>(null);
  // Набор убрали со схемы, а его сеанс открыт: окно снова ждёт изделие, сеанс и калибровка на месте.
  const [awayIn, setAwayIn] = useState<string | null>(null);   // в каком сеансе убрали: новый сеанс начинается с набора
  const kitAway = awayIn !== null && awayIn === (session?.id ?? null);
  const setKitAway = (away: boolean) => setAwayIn(away ? session?.id ?? null : null);
  const [error, setError] = useState("");
  /** План не прочитан — почему; отдельно от остальных отказов окна: у него своя клавиша «Повторить чтение плана». */
  const [planError, setPlanError] = useState("");
  const [looking, setLooking] = useState(false);
  const [missing, setMissing] = useState("");
  const [fixtures, setFixtures] = useState<ProductionInstrument[] | null>(null);
  const [fixtureError, setFixtureError] = useState("");
  const [fixtureAttempt, setFixtureAttempt] = useState(0);
  const [fmaxText, setFmaxText] = useState("");
  const [fmaxError, setFmaxError] = useState("");
  const [cleaned, setCleaned] = useState(false);
  const [kitSelected, setKitSelected] = useState<string | null>(null);
  const [kitFixtures, setKitFixtures] = useState<KitFixtures>([null, null]);
  const [kitReversed, setKitReversed] = useState<KitReversed>([null, null]);   // null — сторону здесь не называли: её говорит стенд
  const [choice, setChoice] = useState<ConfigMode | null>(() => linkedNumber ? "otk"
    : !fresh && session?.items.at(-1) ? modeOf(session.items.at(-1)!.target) : null);
  const [passportError, setPassportError] = useState("");
  // Замер не начат: сервер назвал, что в цепочке изменилось с тех пор, как план показан.
  const [chainNotice, setChainNotice] = useState(fresh);
  // «Заводской №» своей сборки для следующего замера (владелец 17.12.2026): как набран; после перезагрузки — номер последней.
  const [adhocNumber, setAdhocNumber] = useState(() => {
    const last = fresh ? null : session?.failure?.target ?? session?.items.at(-1)?.target;
    return last?.kind === "adhoc" ? last.factory_number ?? "" : "";
  });
  // Причина подтверждения «Годно» через переход без подтверждённых данных (СТО ФРАК-002) — пишется в замер и журнал.
  const [confirmReason, setConfirmReason] = useState("");
  // «Измерить заново» (СТО ФРАК-002 п. 12.4.1, 0258): причина контролёра — до развёртки; форма открыта ссылкой «Перемерить».
  const [remeasureReason, setRemeasureReason] = useState("");
  const [remeasureAsked, setRemeasureAsked] = useState(false);
  const [overview, setOverview] = useState<VswrTaskOverview | null>(null);
  // Набрано и не записано — об этом спросят до смены окна.
  const measured = benchItem(session, target);
  const [hand, byHand] = useByHand(target ? benchTargetKey(target) : "", measured?.recorded_at ?? null);
  useTyped(target?.kind === "adhoc" && !measured?.recorded_at || Boolean(target) && hand.choice || hand.number && adhocNumber.trim() !== "");
  const typeNumber = (text: string) => { byHand({ number: true }); setAdhocNumber(text); };
  useTyped(Boolean(remeasureReason.trim() || confirmReason.trim() || kitSelected || kitFixtures.some(Boolean) || kitReversed.some((side) => side !== null)));
  const [overviewError, setOverviewError] = useState("");
  const [overviewTick, setOverviewTick] = useState(0);
  /** «Выбрать» у поля скана: выбор изделия открыт поверх графика, хотя изделие уже выбрано. */
  const [choosing, setChoosing] = useState(false);
  /** Отказ записи стенда по клавише пульта. */
  const [standError, setStandError] = useState("");
  const [pairOpen, setPairOpen] = useState(false);
  const [adding, setAdding] = useState<1 | 2 | null>(null);
  // Концы измеряемого СИ — по его карточке: какой из них чужой серии и куда он смотрит.
  const measuredId = target?.kind === "instrument" && !target.kit ? target.instrument_id : "";
  const [ownFaces, setOwnFaces] = useState<{ id: string; faces: [Face, Face] | null } | null>(null);
  useEffect(() => {
    if (!measuredId) return;
    let live = true;
    Promise.resolve().then(() => rfInterfacesApi.get(measuredId)).then(({ rf }) => { if (live) setOwnFaces({ id: measuredId, faces: rf.interfaces.length === 2 ? parseFaces("", rf.interfaces.map((one) => `${one.series} ${one.body}`)) : null }); })
      .catch(() => { if (live) setOwnFaces(null); });   // без карточки схема говорит «сторона 1», «сторона 2»
    return () => { live = false; };
  }, [measuredId]);
  // Подбор переходов СИ по разъёмам: что подставлено само и что ещё подходит (для «заменить ▾»), по СИ.
  const [suggested, setSuggested] = useState<{ instrumentId: string; ids: Set<string>; choices: Record<"left" | "right", VnaBenchFixtureChoice[]> } | null>(null);
  const scanRef = useRef<HTMLInputElement>(null);
  // Переходы, которые человек поставил на схеме после потери шага, — по изделиям: повторный скан того же номера их не меняет.
  const ownLinks = useRef(new Map<string, VnaBenchTarget>());
  // Изделие выбирают сканом, из списка, из очереди: ответ на прежний выбор, пришедший после нового, изделие на стенде не меняет.
  const choiceMade = useRef(0);
  const show = (next: VnaBenchTarget) => { setTarget(next); return loadPlan(next); };
  /** «Вернуть переходы потерянного шага». */
  function restoreLinks() {
    const lost = session?.failure?.target;
    if (!lost || !target) return;
    ownLinks.current.delete(benchTargetKey(lost)); setChainNotice(""); dropPicks("вернули переходы потерянного замера");
    void show(withLinks(target, lost));
  }
  // План до сеанса. Подобранное сервером — только показ; выбранное человеком для СИ или пары (`picks`) едет в сеанс предложением для стенда: пока стоит не
  // оно, окно просит переставить, а не подтвердить (`vnaPicks`).
  const [picks, showPicks] = useState<Picks | null>(null), picksNow = useRef(picks), [pickNote, setPickNote] = useState("");
  const setPicks = (next: Picks | null) => { picksNow.current = next; showPicks(next); };
  const picksOf = (one: VnaBenchTarget | null) => one && picksNow.current?.key === benchTargetKey(one) ? picksNow.current : null;
  const dropPicks = (why: string) => { const said = dropped(pendingPicks(picksNow.current, latest.current ?? state), why); setPicks(null); if (said) setPickNote(said); };
  /** Цель следует стенду, но не теряет выбранного до сеанса. Одиночному СИ его возвращает `loadPlan`, вместе с подбором для другого порта. */
  const follow = (one: VnaBenchTarget, now: VnaBenchState) => { const own = picksOf(one), next = followStand(one, now); return own && one.kind === "instrument" && one.pair_with ? withPicks(next, own, now) : next; };
  const early = usePlanBefore(!session && target && !(target.kind === "instrument" && target.kit) ? target : null, Boolean(picksOf(target)), { ...sessionInput(target), ...withoutAdapter(adapterChoice) }, adapterChoice, state, openError, forgetOpenError);
  const shownEarly = useRef<VnaBenchTarget | null>(null);   // что схема замера показывала последним: с этим и открывают сеанс
  if (early.found) shownEarly.current = early.found.target;
  const benchNow = benchKey(state), benchWas = useRef(benchNow);
  useEffect(() => { if (benchWas.current !== benchNow) { benchWas.current = benchNow; if (!session) forgetOpenError(); } }, [benchNow]);
  // Только последний запрос плана: ответ на устаревший (сменили оснастку, объект, сеанс) отбрасывается.
  const planRequest = useRef(0);
  /** Стенд, по которому составлен план СИ: сменился (переход развернули, сняли, поставили — здесь или в другой вкладке) — план заново. */
  const planStand = useRef<string | null>(null);
  const sessionId = session?.id ?? null;
  const stepsDone = session ? calibrationDone(session) : false;
  const ready = stepsDone && calibrationValid;

  /** Потерянное изделие на экране, а переходы ещё не его (страницу открыли, пока шла развёртка): такой экран сказал бы серверу, что изделие
   *  с кабелей сняли. Запрос ждёт, пока переходы потерянного шага встанут на схему, — если другие не поставил на схеме человек. */
  const unlikeLost = (next: VnaBenchTarget, live: VnaBenchSession) => { const lost = live.failure?.target;
    return Boolean(lost && sameObject(numbered(next), lost) && linksKey(next) !== linksKey(lost) && (next.kind === "instrument" || !linksNamed(next)) && !ownLinks.current.has(benchTargetKey(next))); };
  // Занятость — на момент ответа плана, а не его вопроса: пока он считался, прибор могли занять или отпустить.
  const occupied = useRef(busy);
  occupied.current = busy;
  const shownSession = useRef(session);
  shownSession.current = session;
  const gone = useRef(false);
  useEffect(() => { gone.current = false; return () => { gone.current = true; }; }, []);
  /** `after` — состояние сразу после записи стенда: план идёт по нему, а не по прежнему сеансу этого рендера. */
  async function loadPlan(asked: VnaBenchTarget, after?: VnaBenchState): Promise<VnaBenchPlan | null> {
    if (gone.current) return null;   // окно уже сменили
    const newest = after ?? latest.current ?? state, live = newest.session?.status === "open" ? newest.session : session;
    setPlanError(""); setPlanned(null);
    const request = ++planRequest.current;   // и для набора: поздний план прежнего изделия ему не достанется
    if (asked.kind === "instrument" && asked.kit) { setPlan(null); return null; }   // a kit has no adapter plan
    // Сеанс мог открыться, пока сервер искал изделие: берём его из последнего ответа, а не из этого рендера.
    const sid = newest.session?.status === "open" ? newest.session.id : sessionId;
    if (!sid) return null;
    const stand = standSign(newest), failure = live?.state === "recovery_required" ? live.failure?.target : null;
    // Стороны одиночного СИ назвал прежний стенд — новому они не указ: спрашиваем план без них, сервер возьмёт те, что стоят сейчас.
    const single = asked.kind === "instrument" && !asked.pair_with && !(failure && sameObject(numbered(asked), failure));
    const next = single && linksNamed(asked) && planStand.current !== null && planStand.current !== stand ? follow(asked, newest) : asked;
    if (next !== asked) { setSuggested(null); setTarget(next); }
    planStand.current = stand;
    setPlan(null); setError("");
    const paired = next.kind === "instrument" && Boolean(next.pair_with);
    if (paired) setSuggested(null);   // подбор до выбора пары к ней не относится
    try {
      const result = settledPlan(await vnaBenchApi.plan(sid, next));
      if (gone.current || request !== planRequest.current) return null;
      // Пока план считался, стенд сменился: его ответ — о прежних сторонах. Не берём, читаем заново.
      if (single && latest.current && standSign(latest.current) !== stand) { const again = follow(next, latest.current); setSuggested(null); setTarget(again); return await loadPlan(again); }
      // Сторона в запросе — не та, что на стенде: чертёж ещё прежний. Берём стенд и сторону из ответа и спрашиваем заново.
      if (result.refusal?.code === STAND_SIDE) {
        const answered = withAnswered(next, result), fresh = linksKey(answered) !== linksKey(next) ? await reload() : null;
        if (request !== planRequest.current) return null;
        if (fresh) { setChainNotice(refusalText(result.refusal)); setTarget(answered); return await loadPlan(answered, fresh); }
      }
      const suggestion = result.fixture_suggestion;
      if (next.kind === "instrument" && suggestion && !paired) {
        setSuggested((current) => ({ instrumentId: next.instrument_id, choices: suggestion.choices,
          ids: current?.instrumentId === next.instrument_id ? current.ids : new Set() }));
        // Оператор цепочку не выбирал (поля нет вовсе) и замера этого СИ в сеансе нет: план сам подставляет переходы
        // по разъёмам (владелец 04.12.2026) — оператор видит их в цепочке и может заменить.
        const own = Object.keys(pendingPicks(picksOf(next), newest)).length ? picksOf(next) : null;   // выбранное до сеанса — выше подбора
        if (next.left === undefined && next.right === undefined && !next.pair_with
          && (own || newest.stand?.stored || !benchItem(live, next))
          && (own || suggestion.left.length || suggestion.right.length)) {
          const offered = { ...next, left: saidLinks(suggestion.left), right: saidLinks(suggestion.right) }, picked = own ? withPicks(offered, own, newest, suggestion.choices) : offered;
          setSuggested({ instrumentId: next.instrument_id, choices: suggestion.choices,
            ids: new Set([...suggestion.left, ...suggestion.right].map((fixture) => fixture.instrument_id)) });
          setTarget(picked);
          return await loadPlan(picked, after);
        }
      }
      setPlan(result); setPlanSession(sid); onPlan?.(next, result);
      // Экран объекта — сразу на ВАЦ, до «Измерить»: при подключении на непрерывной развёртке видны его линии нормы. Сервер узнаёт из
      // этого и что теперь на кабелях (прежнее изделие с них снято), поэтому запрос уходит и с отказом плана; прибор занят — когда
      // освободится. По одному на прочитанный план: ответ план не перечитывает (#1626).
      const later = () => { if (request === planRequest.current) setPlanned({ target: next, request }); };
      // Версия — нынешняя: пока план считался, сеанс ушёл вперёд, и по прежней сервер ответил бы 409.
      const now = [after, latest.current].map((one) => one?.session).filter((one) => one?.id === sid).sort((a, b) => b!.version - a!.version)[0] ?? live;
      if (ready && canEdit && !occupied.current && now && now.owned !== false && !unlikeLost(next, now)
        // Потеря, которой экран ещё не показал: сначала на схему встают её переходы — решит отложенный экран.
        && (!now.failure?.target || shownSession.current?.version === now.version)) void sendPreview(now, next).then((sent) => { if (!sent) later(); });
      else later();
      return result;
    } catch (reason) {
      if (request === planRequest.current) setPlanError(failureText(reason, "Не удалось составить план замера"));
      return null;
    }
  }

  const takeEarly = (next: VnaBenchTarget, own: Picks | null) => { byHand({ choice: true }); setPicks(own); setTarget(next); };
  async function chooseEarly(port: Port, links: VnaStandLinkInput[], open: () => boolean): Promise<StandRefusal | null> {
    if (session || !canEdit) return null;
    if (early.found?.target.kind !== "instrument") return { text: AGAIN, problems: [], stale: false };   // план перечитывается
    const { plan: now, target: shown } = early.found, next = withChosen(shown, port, links), stood = new Set((now.adapters ?? []).map((one) => one.instrument_id));
    const refused = await early.choose(next, links.map((link) => link.instrument_id).filter((id) => !stood.has(id)), open,
      (found) => { setPickNote(""); takeEarly(next, pickPort(picksNow.current, next, found.plan, port, links, stood)); });
    return refused ? { text: refused, problems: [], stale: false } : null;
  }
  /** Пара до сеанса: переходы для неё сервер назовёт заново. */
  function pairEarly(id: string | null) {
    if (session || target?.kind !== "instrument") return;
    const next = { ...bareTarget(target) } as Extract<VnaBenchTarget, { kind: "instrument" }>;
    delete next.pair_with; delete next.pair_number;
    if (id) next.pair_with = id;
    setPickNote(dropped(picksOf(target)?.ports, id ? "взята другая пара" : "пара убрана"));
    takeEarly(next, null);
  }
  const portCables = session ? undefined : state.stand?.port_cables, [cablesOpen, setCablesOpen] = useState(false);
  // Отказ сервера говорит схема, а не окно: сеанс уже открыт или расстановка другая — окну показывать нечего.
  const [cablesSaid, setCablesSaid] = useState<{ text: string; code: string } | null>(null);
  async function writeCables(input: VnaPortCablesInput): Promise<string> {
    const said = await stateCables(input);
    setCablesSaid(said?.code ? said : null);
    return said && !said.code ? said.text : "";
  }
  // Сеанс открылся — окно закрыто и само после него не всплывёт; «Закройте сеанс…» стоит, пока он открыт.
  useEffect(() => { if (sessionId) setCablesOpen(false); setCablesSaid((now) => (now?.code === "session_open") === Boolean(sessionId) ? now : null); }, [sessionId]);
  // Расстановка стала другой — неважно, кто её указал: выбранное до сеанса подбиралось к прежним портам.
  const cablesVersion = portCables?.version ?? null, cablesSeen = useRef(cablesVersion);
  useEffect(() => {
    const before = cablesSeen.current, chosen = targetNow.current, own = picksOf(chosen);
    if (cablesVersion === null) return;
    cablesSeen.current = cablesVersion;
    if (before === null || before === cablesVersion || !own || !chosen) return;
    setPickNote(dropped(own.ports, "кабели на портах другие, переходы подобраны заново")); takeEarly(bareTarget(chosen), null);
  }, [cablesVersion]);
  /** «На кабеле / снят»: конец порта другой — переходы подбираются заново. */
  function changePort(port: 1 | 2, off: boolean) {
    const own = session ? null : picksOf(target);
    if (own && target) { setPickNote(dropped(own.ports, `конец порта ${port} стал другим, переходы подобраны заново`)); takeEarly(bareTarget(target), null); }
    onAdapter(port, off);
  }

  /** План и стороны устарели: `after` — стенд, прочитанный после отказа, `asked` — о каком изделии он был. Замер сам не начинается — повторяет оператор. */
  async function reread(text: string, after: VnaBenchState | null, side: boolean, asked = target) {
    const current = targetNow.current;
    if (!current) { if (!asked) setChainNotice(text); return; }
    // Подбор переходов СИ живёт в цели — его тоже спрашиваем заново; ручную цепочку своей сборки оператор выбирал сам. У потерянного шага
    // переходы свои: меняется только сторона.
    const lost = after?.session?.failure?.target;
    const next = current.kind !== "instrument" || !after ? current : side && lost && sameObject(current, lost) ? asStands(current, after) : follow(current, after);
    if (next !== current) { setSuggested(null); setTarget(next); }
    // Новый план отказывает сам — его слова уже на пульте; иначе причину говорит полоса над схемой.
    // Отказ был про прежнее изделие, а на схеме уже другое — чужую причину к нему не пишем.
    const same = () => Boolean(asked && targetNow.current && benchTargetKey(targetNow.current) === benchTargetKey(asked));
    if (!(await loadPlan(next, after ?? undefined))?.refusal && same()) setChainNotice(text);
  }
  const previewTurned = useRef("");
  /** Экран выбранного — на ВАЦ. Сторона на странице не та, что на стенде, — план читается заново, и экран уйдёт с ним; по разу на стенд. */
  async function sendPreview(now: VnaBenchSession, next: VnaBenchTarget): Promise<boolean> {
    let text = "", after: VnaBenchState | null = null;
    const sent = await act("preview", async () => {
      try { return await vnaBenchApi.preview(now.id, now.version, next); }
      catch (reason) { text = sideDiffers(reason); if (!text) throw reason; after = await vnaBenchApi.state(); return after; }
    });
    const seen = after as VnaBenchState | null;
    if (!text || !seen || !targetNow.current || benchTargetKey(targetNow.current) !== benchTargetKey(next)) return sent;
    const mark = `${standSign(seen)}/${benchTargetKey(next)}`;
    if (previewTurned.current === mark) setChainNotice(text);
    else { previewTurned.current = mark; void reread(text, seen, true, next); }
    return sent;
  }

  async function pick(chosen: VnaBenchTarget | null, autoOpen = false) {
    choiceMade.current += 1;
    let next = chosen && withoutPorts(chosen);
    // Изделие выбрали здесь — просить скан больше не о чем. Поздний ответ поиска закрытого окна — не выбор.
    if (next && !gone.current) onChosen?.();
    if (next && !session) forgetOpenError();
    byHand({ choice: false });
    setFmaxText(""); setFmaxError(""); setChainNotice("");
    // Скан и список знают только номер. Вернулись к потерянному — с переходами, которые человек поставил для него на схеме, а не
    // ставил — с теми, через которые его снимали: «Повторить» поправит развёртку их файлами.
    const lost = session?.failure?.target;
    const back = next && lost && !linksNamed(next) && sameObject(numbered(next), lost);
    if (next && lost && back) { dropPicks("вернулись к потерянному замеру"); next = withLinks(next, ownLinks.current.get(benchTargetKey(lost)) ?? lost); }
    if (next) next = pairLinks(next, latest.current ?? state);
    // Скан и список знают только номер: то же изделие — с тем, что для него выбрали до сеанса.
    const own = next && picksNow.current;
    if (next && own && own.key === benchTargetKey(next)) { const open = latest.current ?? state; next = open.session?.status === "open" ? follow(next, open) : withPicks(next, own, null); }
    else if (next && own && next.kind === "instrument" && own.key.startsWith(`si:${next.instrument_id}`)) dropPicks("отсканировали СИ, а не пару");
    else if (next && !back) { setPicks(null); setPickNote(""); }
    // Причина «Измерить заново» живёт, пока объект тот же (обновление состояния, отказ сервера); другой объект — с чистого листа.
    if (!next || !target || benchTargetKey(next) !== benchTargetKey(target)) { setRemeasureAsked(false); setRemeasureReason(""); }
    if (!next) { setPicks(null); setPickNote(""); planRequest.current += 1; setTarget(null); setPlan(null); setPlanned(null); setPlanError(""); return; }
    if (next.kind !== "adhoc") setChoosing(false);
    setTarget(next); setChoice(next.kind === "instrument" && next.kit ? "si" : modeOf(next));
    if (autoOpen && !session && latest.current?.session?.status !== "open" && canEdit && !busy && !blockedStart) await open(sessionInput(next));
    else await loadPlan(next);
  }

  // Новый сеанс — новые замеры: форма и причина повторного замера остались в прежнем.
  const reasonSession = useRef(sessionId);
  useEffect(() => { if (reasonSession.current !== sessionId) { reasonSession.current = sessionId; setRemeasureAsked(false); setRemeasureReason(""); } }, [sessionId]);
  // Сеанс сменился (открыт заново на нужной сетке) — план пересчитывается по новой калибровке.
  // Паре сервер переходы не подбирает: после смены сеанса она меряется через то, что стоит сейчас.
  useEffect(() => {
    if (sessionId) setPickNote("");   // сказано о выборе до сеанса
    if (!target) return;
    const lost = failedStep ? session?.failure?.target : null;
    const isLost = lost && sameObject(numbered(target), lost), chosen = isLost ? null : picksOf(target);
    if (sessionId && chosen) setPicks(withShown(chosen, shownEarly.current));
    const own = chosen && picksOf(target);
    const next = own ? sessionId ? follow(target, state) : withPicks(bareTarget(target), own, null)
      : target.kind === "instrument" && target.pair_with && !isLost ? followStand(target, state) : target;
    if (linksKey(next) !== linksKey(target)) setTarget(next);
    void loadPlan(next);
  }, [sessionId]);
  useEffect(() => { if (checkSteps) void pick(null); }, [checkSteps]);
  // Развёртка потерялась, а на экране её изделие без переходов: страницу открыли, пока она шла, и список замеров их не назвал.
  const lostStep = session?.failure?.target ? `${session.id}:${session.version}` : "";
  useEffect(() => {
    const lost = session?.failure?.target;
    // Переходы СИ руками на схеме не ставят (стенд сам закрывает шаг): названы они планом или стендом — уступают потерянным.
    if (!lost || !target || target.kind !== "instrument" && linksNamed(target) || !sameObject(numbered(target), lost) || linksKey(target) === linksKey(lost)) return;
    dropPicks("вернулись к потерянному замеру");   // шаг шёл через свои переходы
    void show(withLinks(target, lost));
  }, [lostStep]);
  // Отложенный экран выбранного — прибор был занят. После `lostStep`: он мог только что начать план заново, с переходами потерянного.
  useEffect(() => {
    if (!planned || planned.request !== planRequest.current || !session || planSession !== session.id || !ready || !canEdit || busy || session.owned === false || unlikeLost(planned.target, session) || planOld) return;   // стенд сменился — экран уйдёт с новым планом
    setPlanned(null);
    void sendPreview(session, planned.target);
  }, [planned, planSession, ready, canEdit, busy, session]);
  // Поставленное до потери о портах уже ничего не говорит: шаг мог идти через другие переходы — их назвал он сам.
  useEffect(() => ownLinks.current.clear(), [lostStep]);
  const instrumentSelected = target?.kind === "instrument";
  useEffect(() => {
    if (!instrumentSelected || fixtures !== null) return;
    let active = true;
    productionApi.instruments().then((result) => { if (active) { setFixtures(result.instruments); setFixtureError(""); } })
      .catch((reason) => { if (active) setFixtureError(failureText(reason, "Не удалось загрузить оснастку")); });
    return () => { active = false; };
  }, [instrumentSelected, fixtures, fixtureAttempt]);

  async function find(event: FormEvent) {
    event.preventDefault();
    await lookup(query.trim());
  }

  async function lookup(text: string, linked = false) {
    if (!text || looking) return;
    const mine = ++choiceMade.current;
    planRequest.current += 1; setPlanError("");
    setLooking(true); setError(""); setCandidates(null); setTarget(null); setPlan(null); setPlanned(null); setMissing(linked ? text : "");
    try {
      const result = await resolveTyped(text);
      if (mine !== choiceMade.current || gone.current) return;   // пока искали, выбрали другое
      setCandidates(result.candidates);
      // Ссылка из ОТК только выбирает изделие: сеанс (F5, закладка) открывает «Открыть сеанс» оператора.
      if (result.candidates.length === 1) { await pick(result.candidates[0]); setQuery(""); }
    } catch (reason) {
      if (mine === choiceMade.current) setError(failureText(reason, "Объект не найден"));
    } finally {
      setLooking(false);
    }
  }

  // Изделие из карточки ОТК: номер ищется один раз, как скан; режим «Из ОТК», профиль — по ЭТК задания.
  const linkedDone = useRef("");
  useEffect(() => {
    const text = linkedNumber?.trim();
    if (!text || linkedDone.current === text) return;
    linkedDone.current = text;
    setQuery(text);
    void lookup(text, true);
  }, [linkedNumber]);

  /** Верхняя частота или пара изменились — тот же объект, новый план. */
  function retarget(change: Partial<{ fmax_ghz: number | null }>) {
    if (!target) return;
    const next = { ...target, ...change } as VnaBenchTarget;
    if (next.kind === "instrument") for (const side of ["left", "right"] as const) {
      if (next[side] !== undefined) next[side] = fixtureChain(next[side]).length ? fixtureChain(next[side]) : null;  // сервер получает список или null
    }
    byHand({ choice: true });
    void show(next);
  }

  /** Парный переход СИ: паре сервер цепочку не подбирает — она меряется через то, что стоит; без пары план снова подбирает сам. */
  function choosePair(id: string | null) {
    if (target?.kind !== "instrument") return;
    const next = { ...target };
    byHand({ choice: true });
    delete next.pair_with; delete next.pair_number;
    if (id) next.pair_with = id;
    dropPicks(id ? "взята другая пара" : "пара убрана");
    // Вернулись к потерянной паре — с переходами, через которые её меряли.
    const lost = failedStep ? session?.failure?.target : null, stood = followStand(next, latest.current ?? state);
    const planned = lost && sameObject(stood, lost) ? withLinks(stood, lost) : stood;
    // Другая пара — другой замер: причина, набранная для прежней, к нему не относится.
    if (benchTargetKey(planned) !== benchTargetKey(target)) { setRemeasureAsked(false); setRemeasureReason(""); }
    setSuggested(null); setTarget(planned); confirmPorts(planned, pairStand.key === benchTargetKey(target) ? pairStand.ports : {});   // за пару отвечает только то, что он сам поставил для этого СИ
    void loadPlan(planned);
  }

  /** Что стоит на портах: по каждому порту одна запись `POST …/stand` со всем списком его звеньев. Обе — подряд, вторая уже с
   *  новой версией сеанса; первый же отказ останавливает и перечитывает стенд. После записи план изделия составляется заново.
   *  Прибору ничего не отправляется. */
  async function writeStand(writes: [1 | 2, VnaStandLinkInput[]][]): Promise<StandRefusal | null> {
    if (!session || !canEdit) return null;
    let refused: StandRefusal | null = null;
    let after: VnaBenchState | null = null;
    let sent = false;
    const wrote = new Map<Port, VnaStandLinkInput[]>(), written: Record<number, string> = {}, askedFor = targetNow.current ? benchTargetKey(targetNow.current) : "";
    setChainNotice(""); setStandError("");
    await act("stand", async () => {
      sent = true;
      let version = session.version, answer: VnaBenchState | null = null;
      try {
        for (const [port, links] of writes) { answer = await vnaBenchApi.stand(session.id, version, port, links); latest.current = answer; version = answer.session?.version ?? version; wrote.set(port, links); written[port] = signWritten(links, answer.stand?.links?.find((entry) => entry.port === port)?.links); }
      } catch (reason) {
        refused = standRefusal(reason);
        if (!refused) throw reason;
        answer = await vnaBenchApi.state();
      }
      after = answer;
      return answer ?? vnaBenchApi.state();
    });
    if (!sent) return { text: "Дождитесь окончания предыдущего действия и повторите", problems: [], stale: false };
    const shown = after as VnaBenchState | null, refusal = refused as StandRefusal | null;
    const current = targetNow.current;   // не `target` этого рендера: план считаем для того, что на схеме
    if (shown && current && (!refusal || refusal.stale || writes.length > 1)) {
      // Записано не всё — цепочка от руки (и «без поправки» в ней) остаётся: оператор её не отменял.
      const own = picksOf(current), done = own && afterWrite(own, current, wrote);
      if (done) { setPicks(done.picks); if (done.said) setPickNote(done.said); }
      const next = refusal && current.kind === "adhoc" ? current : follow(current, shown);
      if (benchTargetKey(next) === askedFor) confirmPorts(next, written);   // пока сервер отвечал, могли отсканировать другую пару — ей чужая запись не в счёт; только записанное им самим: отказ и чужая правка ничего не подтверждают
      setSuggested(null); setTarget(next);
      await loadPlan(next, shown);
    }
    return refusal;
  }
  const declareStand = (port: 1 | 2, links: VnaStandLinkInput[]) => writeStand([[port, links]]);
  /** Замер по плану, который видит оператор. Цепочка с тех пор изменилась — замера нет: план и стенд читаются заново, а
   *  повторяет оператор, когда посмотрит, что теперь стоит. */
  async function capture(key: string, operation: () => Promise<VnaBenchState>) {
    let changed = "", side = false;
    let after: VnaBenchState | null = null;
    setChainNotice("");
    await act(key, async () => {
      try { return await operation(); }
      catch (reason) {
        side = Boolean(sideDiffers(reason));
        changed = chainChanged(reason) || standRefused(reason);
        if (!changed) throw reason;
        after = await vnaBenchApi.state();
        return after;
      }
    });
    if (changed) await reread(changed, after, side);
  }
  /** Переход по номеру или скану: ищет сервер; годится ли он порту — тоже решает сервер при записи стенда. */
  async function findAdapter(text: string): Promise<{ id: string } | string> {
    try {
      const found = (await resolveTyped(text)).candidates.filter((one): one is Extract<VnaBenchTarget, { kind: "instrument" }> => one.kind === "instrument");
      if (found.length === 1) return { id: found[0].instrument_id };
      return found.length ? `Подходит несколько: ${found.map((one) => one.number).join(", ")} — введите номер СИ`
        : `Переход «${text}» в реестре СИ не найден`;
    } catch (reason) { return failureText(reason, "Переход не найден"); }
  }

  function applyFmax() {
    if (!target || target.kind !== "instrument") return;
    const text = fmaxText.trim();
    const value = text ? toNumber(text) : null;
    if (text && (value === null || value <= 0)) {
      // В плане остаётся прежнее значение; поле говорит, что не так.
      setFmaxError("Введите число гигагерц больше нуля, например 6 или 12,4");
      return;
    }
    setFmaxError("");
    if ((value ?? null) !== (target.fmax_ghz ?? null)) retarget({ fmax_ghz: value });
  }

  const item = benchItem(session, target), itemId = item?.id ?? "";
  useEffect(() => { if (itemId) setPickNote(""); }, [itemId]);   // измерено — прежний выбор ни при чём
  /** Своя сборка уходит на замер с заводским № из строки «Что меряем» (пусто — без номера). */
  const numbered = (next: VnaBenchTarget): VnaBenchTarget => next.kind === "adhoc"
    ? { ...next, factory_number: adhocNumber.trim() || null } : next;
  /** Ручная цепочка (владелец 17.12.2026): предупреждения — износ прецизионного перехода, переход без поправки —
   *  человек подтверждает перед замером; отказ — null. */
  async function confirmed(next: VnaBenchTarget): Promise<VnaBenchTarget | null> {
    // Ручная цепочка без её плана (план ещё считается): ждём — иначе предупреждения не спросить (ревью #1480).
    if (next.kind === "adhoc" && (next.chain1 != null || next.chain2 != null) && !plan?.chain?.manual) return null;
    const warnings = next.kind === "adhoc" && plan?.chain?.manual ? plan.chain.warnings : [];
    if (!warnings.length) return next;
    const yes = await ask({ title: "Подключить всё равно?", action: "Подключить и измерить", text: `${warnings.join(". ")}.` });
    // Пока отвечали, на схеме могло оказаться другое — меряем только то, о чём спросили.
    return yes && targetNow.current === target ? { ...next, chain_confirmed: true } as VnaBenchTarget : null;
  }
  /** «Сменить» / «Исключить» / «Добавить переход» / «Вернуть автоподбор»: новая цепочка — новый план сразу. */
  function setChain(lists: [string[], string[]] | null) {
    if (target?.kind !== "adhoc") return;
    const next = { ...target };
    delete next.chain_confirmed;
    if (lists) { next.chain1 = lists[0]; next.chain2 = lists[1]; } else { delete next.chain1; delete next.chain2; }
    byHand({ choice: true });
    ownLinks.current.set(benchTargetKey(next), next); setChainNotice("");
    void show(next);
  }
  // Замер объекта идёт (не окончательный и не отказ) — выбор, цепочку и частоту не меняют.
  const inProgress = item !== null && !itemDone(item);
  const wrongCalibration = plan?.refusal?.code === "other_calibration" && planSession === sessionId;
  const kitView = session?.characterization ?? null;
  const kitTarget = target?.kind === "instrument" && target.kit ? target : null;
  // «Характеристика мер»: отсканирован набор SMA-MF06 или открыт его сеанс (другой объект ведёт в обычный замер).
  const kitMode = Boolean(kitTarget) || (Boolean(kitView) && !target && !kitAway);
  const kitSession = Boolean(kitView) && (!kitTarget || kitView?.kit.id === kitTarget.instrument_id);
  // Набор отсканировали в открытом сеансе изделий — чаще всего случайно: главное тогда убрать его, а не закрыть сеанс.
  const kitOver = kitMode && Boolean(session) && !kitSession;
  const fixturesInUse = kitDefaultFixtures(kitView, kitFixtures);
  /** Отметку на странице стенд не подтвердил: сторону снова говорит он, снимает — оператор. Прав оператор — стенд правят на схеме, а
   *  она открыта без набора. */
  const kitTurned = (text: string) => { setKitReversed([null, null]); setChainNotice(`${text}. Если на кабеле оснастка стоит не так, как на стенде, — нажмите «Убрать набор» и разверните её на схеме`); };
  // Сторона оснастки: как отметил оператор, иначе как она стоит на стенде; никто не сказал — в запросе её нет.
  const kitSides = fixturesInUse.map((id, slot) => id ? kitReversed[slot] ?? standSide(state, slot + 1, id) : null) as KitReversed;
  const suggestedGhz = plan && !plan.refusal ? plan.band_mhz[1] / 1000 : null;
  const action = !kitMode ? benchMainAction(state, target, plan) : kitSession ? kitMainAction(state, kitSelected, fixturesInUse, kitSides)
    : { kind: "open" as const, label: "Открыть сеанс «Характеристика мер»" };
  const calibrationAction = action.kind === "step" && action.step === "calibration";
  const chainPending = target?.kind === "adhoc" && (target.chain1 != null || target.chain2 != null) && !plan?.chain?.manual;
  const chosen: BenchChosen = { target: !kitMode && target ? numbered(target) : null, capture: kitMode ? action.capture ?? null : null,
    checkId: kitMode || target ? null : openCheck(session)?.id ?? null, chainToken: target && plan?.chain_token || null, clear: () => void pick(null),
    turned: (text, after) => { if (kitMode) kitTurned(text); else void reread(text, after, true); },
    // Второе касание кнопки «Вернуть переходы…» не должно попасть по «Повторить», пока на схеме ещё прежние.
    planning: Boolean(sessionId && target && !kitMode && !plan && !planError && !error) };
  // Потеряно одно, на схеме другое: «Повторить» не главная — главное снова то, что делают с выбранным. Не главная и пока на кабелях, может
  // быть, мера проверки: её повтор снял бы вместо изделия.
  const lostOther = failedStep && session.can_retry ? lostElsewhere(session, chosen) : "", retryFirst = failedStep && !lostOther && !(action.kind === "removed" && lostSweep(session));
  // Потерян шаг проверки — повторяют его, клавишей полосы: «Продолжить проверку» и строка о проверках рядом были бы о том же.
  const lostCheck = Boolean(failedStep && session.failure?.check_id), begun = begunCheck(session);
  // Следующее дело — не замер: проверка или то, что после неё осталось на кабелях. План, стенд и причина перемера подождут.
  const aside = action.kind === "check" || action.kind === "removed";
  // Шаг нельзя оставить позади (`go_on: false`): любое другое действие сервер отклонит.
  const mustRetry = failedStep && session.can_retry && session.failure && !session.failure.go_on
    ? lostOther ? `Сначала вернитесь к ${lostOther} и нажмите «Повторить»` : "Сначала нажмите «Повторить» — кнопка вверху окна" : "";
  // Осталась только остановка (полоса вверху): сервер откажет любому действию — кнопка говорит это сама.
  const stopOnly = session?.state === "recovery_required" && !session.command && !session.can_retry;
  const gateReason = stopOnly ? "Сначала прервите сеанс — кнопка вверху окна" : mustRetry ? mustRetry : blockedStart ? state.device.refusal ? refusalText(state.device.refusal)
    : state.device.agent_online && state.device.vna_online !== false && state.device.warmup_min !== null && state.device.warmup_min < 40
    ? `Дождитесь прогрева: ещё ${formatNumber(40 - state.device.warmup_min)} мин` : "Проверьте связь с ВАЦ и готовность прибора" : busy ? "Дождитесь завершения текущего действия"
    : calibrationAction && !cleaned ? "Подтвердите очистку разъёмов"
    : "";
  // Ручная цепочка без её плана: «Измерить» ждёт — иначе нажатие молча ничего не делает (ревью #1485).
  const actionReason = gateReason || (action.kind === "measure" && chainPending ? "считаю цепочку…" : action.reason);
  /** Новый сеанс под объект: на частой сетке (шаг прил. А.2 выбранной КБ) или на полосе ЭТК КБ / сетке «ОТК — переход». */
  const reopenInput = (): VnaBenchSessionInput | undefined => plan?.grid_step_mhz ? { step_mhz: plan.grid_step_mhz } : sessionInput(target);
  async function execute() {
    if (action.kind === "check") { openChecks?.(); return; }
    if (action.kind === "removed") {
      const left = onCables(session);
      if (!session || !left || !canEdit || busy || !await act("check-piece", () => vnaBenchApi.pieceRemoved(session.id, session.version, left.press))) return;
      if (!target) scanNext();   // «к изделиям»: дальше — скан
      return;
    }
    if (!canEdit || busy || actionReason || action.kind === "measure" && standWaits) return;
    if (action.kind === "open" && session && (kitOver || session.characterization || state.calibration.valid) && !await ask({ title: kitOver ? "Открыть сеанс «Характеристика мер»?" : `${action.label}?`,
      action: "Закрыть сеанс и открыть новый", danger: true, text: lossText(state, session) })) return;
    if (action.kind === "open") { await open(session ? reopenInput() : sessionInput(target)); return; }
    if (!session) return;
    if (action.kind === "kit-capture" && action.capture) {
      const capture = action.capture;
      let turned = "";
      setChainNotice("");
      await act("kit-capture", async () => {
        try { return await vnaBenchApi.kitCapture(session.id, session.version, capture); }
        catch (reason) { turned = sideDiffers(reason); if (!turned) throw reason; return vnaBenchApi.state(); }
      });
      if (turned) { kitTurned(turned); return; }
      if (action.pieceId && action.pieceId === kitSelected) setKitSelected(null);
      return;
    }
    if (action.kind === "kit-band" && action.band) { const band: KitBand = action.band; await act("kit-band", () => vnaBenchApi.kitBand(session.id, session.version, band)); return; }
    if (action.kind === "kit-save" && action.pieceId) { const piece = action.pieceId; await act("kit-save", () => vnaBenchApi.kitSave(session.id, piece, session.version)); return; }
    if (action.kind === "kit-activate" && kitView?.activation) {
      const { kit, activation } = kitView;
      await act("kit-activate", async () => { await vnaBenchApi.kitActivate(kit.id, activation as NonNullable<KitView["activation"]>); return vnaBenchApi.state(); });
      return;
    }
    if (action.kind === "step" && action.step) await act(`step:${action.step}`, () => vnaBenchApi.runStep(session.id, session.version, action.step!));
    else if (action.kind === "measure" && target) {
      const sent = await confirmed(numbered(target));
      if (!sent) return;
      await capture("measure", async () => {
      try { return await vnaBenchApi.measure(session.id, session.version, sent, plan); }
      catch (reason) { if (isRemeasureRefusal(reason) && targetNow.current && benchTargetKey(targetNow.current) === benchTargetKey(target)) setRemeasureAsked(true); throw reason; }
      });
    }
    else if (action.kind === "connection" && item) await capture("connection", () => vnaBenchApi.nextConnection(session.id, item.id, item.version, plan));
    else if (action.kind === "record" && item) await act("record", () => vnaBenchApi.record(session.id, item.id, item.version));
  }

  // Сеанс ещё не откалиброван, а выбранному объекту нужна другая сетка: сеанс сам переоткрывается под объект — терять
  // нечего (владелец 02.12.2026: «калибровка — под то, что меряем»). После калибровки — только по кнопке.
  const reopened = useRef("");
  const chosenKey = target ? targetKey(target) : "";
  useEffect(() => { if (reopened.current && reopened.current !== chosenKey) reopened.current = ""; }, [chosenKey]);
  useEffect(() => {
    // В сеансе набора мер терять есть что (снятые меры прохода): сам он не переоткрывается никогда.
    if (!wrongCalibration || !session || session.characterization || !target || stepsDone || session.items.length || session.command || !canEdit || busy
      || blockedStart || session.owned === false) return;
    // Once per object: the effect may still see the old plan right after the new session arrived.
    const key = targetKey(target);
    if (reopened.current === key) return;
    reopened.current = key;
    void open(reopenInput());
    // Runs when the plan for the chosen object says «another calibration».
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wrongCalibration, sessionId, plan]);

  // Изделия КБ читаются с выбором изделия и после каждого замера.
  const taskOfTarget = target?.kind === "assembly" ? target.task_id : "", measuredKey = `${item?.id ?? ""}:${item?.verdict?.code ?? ""}:${item?.verdict?.final ?? ""}`;
  useEffect(() => {
    if (!taskOfTarget) return;
    let live = true;
    setOverviewError("");
    productionApi.vswrTask(taskOfTarget).then((result) => { if (live) setOverview(result); })
      .catch((reason) => { if (live) setOverviewError(failureText(reason, "Не удалось загрузить изделия КБ")); });
    return () => { live = false; };
  }, [taskOfTarget, measuredKey, overviewTick]);

  const verdict = item?.verdict ?? null;
  const running = Boolean(item?.connections.some((connection) => connection.status === "running"));
  const calibrationStep = session?.steps.find((entry) => entry.key === "calibration") ?? null;
  // Прерванный сеанс (`aborting`) не калибрует: шаг остаётся «running» до ответа агента, а таймер рос бы часами.
  const calibrating = calibrationStep?.status === "running" && session?.state !== "aborting" && session?.state !== "releasing";
  const calibrationProblem = !session || ready ? "" : calibrationStep?.status === "failed"
    ? "Калибровка не прошла. Проверьте соединения и затяжку и откалибруйте заново."
    : calibrationStep?.status === "refused" ? `Калибровка не выполнена: ${refusalText(calibrationStep.refusal ?? { code: "refused", message: "" })}`
      : stepsDone && !calibrationValid ? (state.calibration.reason ? `Калибровка недействительна: ${state.calibration.reason}` : "Калибровка недействительна. Откалибруйте заново.") : "";
  const decisionNeeded = Boolean(verdict?.decision_needed) && !running;
  const confirmationNeeded = Boolean(verdict?.confirmation_needed) && !running;
  useEffect(() => setConfirmReason(""), [item?.id]);
  const next = overview && target?.kind === "assembly" && overview.task.id === target.task_id
    ? nextSerial(overview.serials, target.position) : null;
  // Окончательный итог: следующее действие — в поле итога (владелец 04.12.2026), кнопку «Измерить» строка действия не показывает.
  const finalShown = Boolean(verdict?.final) && !running && !decisionNeeded && !confirmationNeeded && target !== null && !kitMode
    && (action.kind === "measure" || action.kind === "record");
  const passportReady = Boolean(verdict?.final) && target !== null && target.kind !== "instrument"
    && (target.kind === "assembly" ? overview?.task.id === target.task_id && overview.serials.some((serial) => serial.position === target.position && serial.passport_available)
      : verdict?.code !== "border") && !verdict?.confirmation_needed
    // Своя сборка: паспорт только годной (замер или решение контролёра «годно»), владелец 17.12.2026.
    && (target.kind !== "adhoc" || (verdict?.code === "pass" && !verdict.loss_fail));
  async function decide(decision: "accept" | "reject") {
    if (!session || !item || busy) return;
    const word = decision === "accept" ? "Принять изделие как годное" : "Отметить изделие браком";
    if (!await ask({ title: `${word}?`, action: decision === "accept" ? "Принять" : "Брак", danger: decision === "reject",
      text: `${verdict?.code === "not_assessed" ? "Норма КСВН не определена" : "Перемер тоже на границе допуска"} — решение запишется в замеры изделия от вашего имени.` })) return;
    await act(`decide-${decision}`, () => vnaBenchApi.decide(session.id, item.id, session.version, decision));
  }
  async function confirmPass() {
    const reason = confirmReason.trim();
    if (!session || !item || busy || !reason) return;
    await act("confirm-pass", () => vnaBenchApi.confirmPass(session.id, item.id, session.version, reason));
  }
  const [passportOpen, setPassportOpen] = useState(false);
  async function passport() {
    if (!target || target.kind === "instrument") return;
    setPassportError("");
    // Своя сборка: окно «Посмотреть» / «Выдать и напечатать» — выдача закрепляет заводской №, просмотр — нет.
    if (target.kind === "adhoc") { setPassportOpen(true); return; }
    try {
      printCoaxPassport(await productionApi.vswrPassport((target as Extract<VnaBenchTarget, { kind: "assembly" }>).task_id,
          (target as Extract<VnaBenchTarget, { kind: "assembly" }>).position));
    }
    catch (reason) { setPassportError(failureText(reason, "Паспорт не открыт")); }
  }
  function changeMode(mode: ConfigMode) {
    setChoice(mode);
    if (target && modeOf(target) !== mode) {
      planRequest.current += 1;
      setTarget(null); setPlan(null); setPlanned(null); setCandidates(null); setError(""); setMissing("");
    }
  }
  /** «Следующая сборка — выберите»: прежняя сборка больше не объект замера (иначе следующая запишется её перемером), поля
   *  своей сборки открыты чистыми, курсор — в первом поле; заводской № — пустой. */
  const [adhocFocus, setAdhocFocus] = useState(0);
  function nextAdhoc() {
    void pick(null);
    setChoice("adhoc"); setAdhocNumber(""); setAdhocFocus((value) => value + 1);
  }
  /** «Следующее СИ — сканируйте»: поле скана пустое и в фокусе. */
  function scanNext() {
    setQuery(""); setCandidates(null); setMissing("");
    scanRef.current?.focus();
  }
  const hint = running ? "Не трогайте изделие и кабели до конца развёртки."
    : confirmationNeeded ? "Паспорт и приёмка — после подтверждения с причиной."
    : decisionNeeded ? (verdict?.code === "not_assessed" ? "Норма КСВН не определена — решите: годен или брак." : "Перемер тоже на границе допуска — решите: принять или брак.")
      : item && verdict?.code === "border" && !verdict.final ? (connectionPrompt(item) ?? "Перемерьте: отключите изделие, поверните разъём на 120° и подключите снова.")
        : null;
  const profile = session?.profile ?? null;
  const gridText = profile ? `${bandMhz(profile.start_mhz, profile.stop_mhz)} · ${formatNumber(profile.points)} точек · ${dbm(profile.power_dbm)}` : "";

  const allMeasured = overview && target?.kind === "assembly" && overview.task.id === target.task_id && !overview.serials.some((serial) =>
    awaitsMeasure(serial) && !(serial.position === target.position && serial.latest) || serial.in_sample !== false && Boolean(serial.vswr_gap) && serial.status !== "Брак");   // ещё у монтажника — мерить придётся
  function primary(): ReactNode {
    if (!canEdit) return null;   // почему — говорит пульт
    if (confirmationNeeded) return <form className="vna-confirm" onSubmit={(event) => { event.preventDefault(); void confirmPass(); }}>
      <label>Причина подтверждения
        <input name="confirm-reason" value={confirmReason} maxLength={500} autoComplete="off" required
          placeholder="Например: переход проверен по паспорту поставщика" onChange={(event) => setConfirmReason(event.target.value)} />
      </label>
      <button type="submit" className={`${rank("action")} vna-big`} disabled={busy || !confirmReason.trim()}>Подтвердить годность</button>
    </form>;
    if (decisionNeeded) return <>
      <button type="button" className={`${rank("action")} vna-big`} disabled={busy} onClick={() => void decide("accept")}>{verdict?.code === "not_assessed" ? "Годен" : "Принять"}</button>
      <button type="button" className="secondary vna-big" disabled={busy} onClick={() => void decide("reject")}>Брак</button>
    </>;
    // Повторный замер КБ, у изделия которой замер уже записан (СТО ФРАК-002 п. 12.4.1): сначала причина.
    // Повторный замер (СТО ФРАК-002 п. 12.4.1): КБ с записанным замером — сразу форма причины; после отказа сервера
    // `remeasure_reason` (объект уже измерен в сеансе, замер из другого сеанса) — тоже, с сохранённым текстом.
    // Калибровки нет — причину повторного замера окно помнит, форма вернётся после калибровки. Проверка ждёт подключения — то же:
    // на кабелях её мера или контрольный переход, и форма записала бы их изделием.
    if (!calibrationAction && !aside && (redo || !finalShown && (remeasureAsked || kbOnRecord()))) return remeasureForm();
    if (finalShown) return null;
    // Пока не выбрано, что меряем, кнопки «Измерить» нет: причина — строкой рядом (рендер владельца 21.12.2026).
    if (!target && action.kind === "measure") return null;
    if (aside && (lostCheck || stopOnly)) return null;   // сначала то, что в полосе вверху
    // Прибор для этого слова не нужен: клавиша ждёт только своего же ответа и шага, без которого сервер не примет ничего.
    if (action.kind === "removed") return <HandKey key="removed" className={`${rank("action")} vna-big wide`} disabled={busy || Boolean(mustRetry)} onPress={() => void execute()}>{action.label}</HandKey>;
    return <button type="button" className={`${rank("action")} vna-big wide`} disabled={action.kind !== "check" && (Boolean(actionReason) || action.kind === "wait" || action.kind === "measure" && standWaits)}
      aria-describedby={calibrationWaits ? "vna-calibration-why" : buttonReason ? "vna-action-reason" : undefined} onClick={() => void execute()}>{action.label}</button>;
  }
  const remeasure = canEdit && session && plan && !plan.refusal && target ? () => setRemeasureAsked(true) : null;
  /** «Измерить заново» с причиной контролёра (СТО ФРАК-002 п. 12.4.1, 0258): из поля итога («Перемерить») или вместо
   *  «Измерить», если у изделия КБ замер уже записан. */
  /** КБ, у изделия которой замер уже записан: «Измерить» — это повторное измерение. */
  const kbOnRecord = () => action.kind === "measure" && target?.kind === "assembly" && Boolean(serialLatest) && !item;
  function remeasureForm(): ReactNode {
    return <RemeasureReasonForm reason={remeasureReason} onReason={setRemeasureReason} busy={Boolean(busy)} disabled={blockedStart || !plan || standWaits || Boolean(actionReason)} second={leader !== "action"}
      onSubmit={() => void remeasureWithReason()} onCancel={() => {
        const keep = remeasureAsked;
        setRemeasureAsked(false); setRemeasureReason("");
        if (!keep && kbOnRecord()) void pick(null);   // КБ с записанным замером: отмена — выбрать другое изделие
      }} />;
  }
  async function remeasureWithReason() {
    if (!session || !target || !plan || standWaits || !remeasureReason.trim()) return;   // без плана нет и его отпечатка цепочки
    const reason = remeasureReason.trim();
    const sent = await confirmed(numbered(target));
    if (!sent) return;
    // A refusal keeps the form and the reason (act shows the error); only an accepted re-measure clears them.
    await capture("measure", async () => {
      const next = await vnaBenchApi.measure(session.id, session.version, sent, plan, reason);
      setRemeasureAsked(false); setRemeasureReason("");
      return next;
    });
  }
  /** Следующее действие в поле итога (VNA-T1b): годен — дальше по заданию, «Перемерить» вторым; не годен — «Перемерить»
   *  первым. «Записать в карточку» (запись СИ не удалась) — всегда главная: без неё замер потерян. */
  function nextActions(): ReactNode {
    if (!finalShown || !canEdit || !target) return null;
    if (remeasureAsked) return <div className="vna-outcome-next">{remeasureForm()}</div>;
    const failed = verdict?.code === "fail" || Boolean(verdict?.loss_fail);
    const lead = `${rank("action")} vna-big`;   // после невыполненного шага главная — «Повторить»
    const canAgain = !unready && (!barred || Boolean(remedy("")));   // не годен, а перемерить нечем помочь: главной становится «Следующее…»
    const hasMain = target.kind !== "assembly" || Boolean(next || allMeasured || overview?.task.id === target.task_id);
    const againFirst = action.kind !== "record" && (failed && canAgain || !hasMain);
    const tone = againFirst ? "secondary vna-big" : lead;
    const again = remedy(againFirst ? rank("action") : "secondary") || <button key="again" type="button" className={againFirst ? lead : "secondary vna-big"}
      disabled={busy || blockedStart || !remeasure} onClick={remeasure ?? undefined}>Перемерить</button>;
    const links: ReactNode[] = [];
    let main: ReactNode = null;
    let record = false;
    if (target.kind === "instrument") {
      record = action.kind === "record";
      main = record
        ? <button type="button" className={lead} disabled={Boolean(actionReason)} onClick={() => void execute()}>{action.label}</button>
        : <button type="button" className={tone} onClick={scanNext}>Следующее СИ — сканируйте</button>;
    } else if (target.kind === "assembly") {
      main = next ? <button type="button" className={tone} disabled={busy}
        onClick={() => overview && void pick(otkTarget(overview.task, next))} aria-label={`Измерить следующее: ${next.factory_number || `№ ${next.position}`}`}>Измерить следующее<span>{next.factory_number || `№ ${next.position}`}</span></button>
        : allMeasured ? <button type="button" className={tone}
          onClick={() => window.location.assign(`?section=quality&task=${encodeURIComponent(target.task_id)}`)}>К карточке ОТК</button>
          // Задание ещё не прочитано — «Готово» не предлагаем раньше времени: следующее может найтись.
          : overview?.task.id === target.task_id ? <button type="button" className={tone} onClick={() => { void pick(null); setChoice("otk"); }}>Готово — выбрать другое</button> : null;
      if (passportReady) links.push(<button key="passport" type="button" className="secondary vna-big" aria-label="Открыть паспорт" onClick={() => void passport()}>Паспорт</button>);
    } else {
      main = passportReady ? <button type="button" className={tone} onClick={() => void passport()}>Паспорт</button>
        : <button type="button" className={tone} onClick={nextAdhoc}>Следующая сборка — выберите</button>;
    }
    const buttons = againFirst ? [again, main] : [main, again];
    return <div className="vna-outcome-next" data-single={buttons.filter(Boolean).length + links.length === 2 || undefined}>{buttons.map((node, index) => node ? <span key={index} className="vna-outcome-slot">{node}</span> : null)}
      {links}</div>;
  }
  const ownSerial = overview && target?.kind === "assembly" && overview.task.id === target.task_id
    ? overview.serials.find((serial) => serial.position === target.position) : undefined;
  const serialLatest = ownSerial?.latest ?? null;
  const big = verdict?.confirmation_needed ? { word: "Ждёт контролёра", tone: "warn" } : verdict && item ? verdictBig(verdict, item.target.kind === "instrument") : null;
  /** Отсчёт: худший КСВН крупно, частота и погрешность; ниже — что ещё сказать об этом замере. */
  function outcome(item: VnaBenchItem): ReactNode {
    return <>
      {verdict?.worst_vswr != null && <div className="vna-outcome-numbers"><span className="cap">КСВН</span><output>{vswr(verdict.worst_vswr)}</output>
        <dl>{verdict.worst_mhz != null && <div><dt>на частоте</dt><dd>{formatNumber(verdict.worst_mhz, { digits: 0 })} МГц</dd></div>}
          {verdict.uncertainty !== null && <div><dt>погрешность</dt><dd>{formatNumber(verdict.uncertainty, { digits: 3, minDigits: 2 })}</dd></div>}</dl></div>}
      {verdict?.reason && <span className="vna-verdict-reason">{verdict.reason}</span>}
      {verdict?.loss_fail && <span className="vna-verdict-reason tone-danger" role="status">Паспорт не выдаётся: {verdict.loss_fail}</span>}
      {item.remeasure_reason && <span className="vna-verdict-reason">Измерено повторно: {item.remeasure_reason}</span>}
      {uncorrectedNote(item.plan) && <span className="vna-verdict-reason tone-warn">Измерено {uncorrectedNote(item.plan)}: его отражение вошло в результат</span>}
      {verdict?.confirmation_needed && verdict.confirmation_text
        && <span className="vna-verdict-reason tone-warn">Годен по замеру, но {verdict.confirmation_text}</span>}
      {verdict?.confirmed_by && <span className="vna-verdict-reason">{verdict.confirmed_by.reason} — {verdict.confirmed_by.name}</span>}
      {hint && <span className="vna-verdict-hint">{hint}</span>}
      {item.target.kind === "adhoc" && <AdhocNumber item={item} editable={canEdit && Boolean(session) && !running && !busy}
        save={async (value) => {
          if (!session) return;
          await act("factory-number", () => vnaBenchApi.setFactoryNumber(session.id, item.id, session.version, value));
          setAdhocNumber(value ?? "");
        }} />}
      <ItemResult item={item} busy={busy || blockedStart} retryLabel={session && canEdit
        ? () => act("label", () => vnaBenchApi.printLabel(session.id, item.id, item.version)) : undefined} />
    </>;
  }
  /** «Настройки замера» — под графиком, свёрнуты. */
  const extras = () => !target ? null : <>
      {plan && !wrongCalibration && <details className="vna-settings-row">
        <summary><b>Настройки замера</b> <span className="machine-muted">{planSummary(plan)}{target.kind === "instrument" ? ` · ${fixtureSummary(target, numberOfCard, Boolean(pair) || Boolean(plan?.pair_choices?.length))}` : ""}</span></summary>
        <div className="vna-settings-body">
          <PlanDetails plan={plan} more={[["Норма по", plan.refusal ? "" : plan.norm_source ?? ""], ...(batch ? [["ЭТК", batch.etk?.item_index ? `${batch.etk.item_index}${batch.etk.revision != null ? `, ред. ${batch.etk.revision}` : ""}` : ""],
            ["Кабель", [batch.norm.cable, batch.norm.length_m ? `${formatNumber(batch.norm.length_m, { digits: 2, minDigits: 1 })} м` : ""].filter(Boolean).join(", ")],
            ["Затухание", batch.norm.loss?.status === "ok" && batch.norm.loss.loss_max_db != null ? `≤ ${formatNumber(batch.norm.loss.loss_max_db, { digits: 1, minDigits: 1 })} дБ` : ""]] : [])]} />
          {target.kind === "instrument" && <div className="vna-bench-chain">
            {fixtureError && <p className="error-banner" role="alert">{fixtureError} <button type="button" className="secondary" onClick={() => setFixtureAttempt((value) => value + 1)}>Повторить загрузку оснастки</button></p>}
            <label className="vna-bench-fmax">Верхняя частота, ГГц
              <input name="vna-fmax" autoComplete="off" spellCheck={false} inputMode="decimal" value={fmaxText} disabled={busy || inProgress} aria-invalid={Boolean(fmaxError)}
                aria-describedby={fmaxError ? "vna-bench-fmax-error" : undefined}
                placeholder={suggestedGhz !== null ? formatNumber(suggestedGhz, { digits: 2 }) : "12,4…"}
                onChange={(event) => setFmaxText(event.target.value)} onBlur={applyFmax}
                onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); applyFmax(); } }} />
              {fmaxError ? <span id="vna-bench-fmax-error" className="tone-danger" role="alert">{fmaxError}</span>
                : <span className="muted-text">{suggestedGhz !== null ? `по серии и норме: до ${formatNumber(suggestedGhz, { digits: 2 })} ГГц` : ""}</span>}
            </label>
          </div>}
        </div>
      </details>}
    </>;
  const norm = verdict?.norm_vswr ?? plan?.norm_vswr ?? null;
  const shownPlan = wrongCalibration ? null : plan;
  const standTitle = target ? standItemTitle(target) : "";
  const kbEnds = target?.kind === "assembly" && overview?.task.id === target.task_id ? overview.norm.ends ?? [] : [];
  const articleOf = (side: string) => kbEnds.find((end) => end.side === side)?.article ?? "";
  const chainLocked = Boolean(busy) || inProgress;
  const standChain = buildStandChain({ chosen: pendingPicks(picksOf(target), state), state, session, target, itemTitle: standTitle, ends: [articleOf("A"), articleOf("B")], targetCard: item?.target_card, itemFaces: ownFaces?.id === measuredId ? ownFaces.faces : null, plan: shownPlan, fixtures,
    suggested: suggested?.instrumentId === (target?.kind === "instrument" ? target.instrument_id : "") ? suggested : null });
  const numberOfCard = (id: string): string => [...(suggested?.choices.left ?? []), ...(suggested?.choices.right ?? []), ...(plan?.pair_choices ?? []), ...(state.stand?.links ?? []).flatMap((entry) => entry.links)]
    .find((one) => one.instrument_id === id)?.number ?? fixtures?.find((one) => one.id === id)?.inventory_number ?? "";
  const pair = kitMode ? null : standChain.pair, pairWanted = Boolean(pair?.gap);
  // Выбранная пара не годится, или её стык с портом закрыть нечем: выход один — другая пара.
  const closing = plan?.stand?.ports?.find((one) => one.port === 2)?.adapters;
  const pairAgain = Boolean(pair?.partner && pair.choices.some((one) => one.id !== pair.partner!.id) && (pair.fault || pair.open && closing && !closing.length));
  // Стороне СИ не хватает перехода: клавиша ведёт прямо к выбору на этот порт.
  const portWanted = !kitMode && standChain.views && (plan?.refusal?.code === "no_adapter" || pair?.open) ? standChain.wanted.find((port) => standChain.views![port - 1].links.length < 3) ?? null : null;
  // Пара пришла сканом или с открытием страницы, а переходы ставили не для неё: молча их не берём — сначала «Подтвердить стенд».
  const itemAt = itemTime(item);
  // Стенд с тех пор другой (ответ на запись, другая вкладка) или тот же переход развёрнут: пара меряется через то, что стоит сейчас.
  const followed = target?.kind === "instrument" && target.pair_with && sessionId && state.stand?.links ? follow(target, state) : null;
  const isLost = Boolean(target && failedStep && session?.failure?.target && sameObject(numbered(target), session.failure.target));
  const foreign = new Set(target?.kind !== "instrument" || !target.pair_with || isLost ? []
    : (state.stand?.links ?? []).filter((entry) => pairStand.key !== benchTargetKey(target) || pairStand.ports[entry.port] !== linksSign(entry.links)).flatMap((entry) => entry.links.filter((link) => !item || link.set_at !== null && Date.parse(link.set_at) > itemAt).map((link) => link.instrument_id)));
  const ownTodo = kitMode || pairWanted ? null : standTodo(standChain);
  const others = (standChain.views ?? []).map((view) => ({ port: view.port, rows: view.rows.filter((row) => row.index !== null && foreign.has(row.id)) })).filter((one) => one.rows.length);
  // Выбранное до сеанса ещё не стоит — подтверждать рано, даже если план отказан из-за другого порта.
  const contested = Boolean(standChain.views?.some((view) => view.contested));
  const todo: StandTodo | null = ownTodo?.kind !== "confirm" && !contested && !kitMode && !pairWanted && others.length ? { kind: "confirm", other: true, ports: others } : ownTodo;
  const block = kitMode ? null : standChain.block;
  // На столе не то, через что пойдёт замер (снять, поставить, подтвердить, собрать пару): одно нажатие не должно взять поправку другого перехода.
  // Своя цепочка — не исключение: переход, который мерят без поправки, она называет сама («Мерить без поправки на …»), и он в плане.
  // План СИ составлен по прежнему стенду: сторона того же перехода могла смениться, а сервер этого не поймает — у СИ он сверяет план с самой целью.
  // Стороны стоящих переходов в ответе плана — настоящие: разошлись со стендом — переход развернули после плана (у КБ и своей сборки — тоже).
  // По разу на стенд: план прочитан заново и всё равно другой — решает сервер.
  const turnedRead = useRef(""), turnedMark = `${standSign(state)}/${target ? benchTargetKey(target) : ""}`;
  const turned = Boolean(target && sessionId && !kitMode && !(target.kind === "instrument" && isLost) && turnedRead.current !== turnedMark && sidesDiffer(plan, state));
  const planOld = turned || Boolean(target?.kind === "instrument" && !target.kit && sessionId && !isLost && (followed ? linksKey(followed) !== linksKey(target) : planStand.current !== null && planStand.current !== standSign(state)));
  useEffect(() => { if (planOld && target && !busy) { if (turned) turnedRead.current = turnedMark; void show(target.kind === "instrument" ? follow(target, state) : target); } }, [planOld, busy, standSign(state)]);
  const standDiffers = Boolean(planOld || todo || pairWanted || pairAgain || portWanted), standWaits = standDiffers || Boolean(plan?.refusal);
  // «Перемерить», а стенд уже не тот: сначала стенд, итог прошлого замера уступает место.
  const redo = remeasureAsked && !calibrationAction && (standDiffers || Boolean(planError || plan?.refusal));
  // Шаг не выполнен: пока его можно оставить позади (`go_on`), стенд меняют как обычно — сервер это принимает.
  // Крупно — итог только этой, действующей калибровки. Калибровки больше нет — лампа говорит, что делать сейчас, итог стоит строкой ниже.
  const past = Boolean(session && target && item && (verdict || item.recorded_at)) && (!calibrationValid || itemTime(item) > 0 && itemTime(item) < Date.parse(state.calibration.calibrated_at ?? "")) && !running && !kitMode && !decisionNeeded && !confirmationNeeded && action.kind !== "record";
  const kitWaits = kitMode && action.kind === "wait" && !session?.command;   // не внесены меры: это про набор, а не про прибор
  const derived: StandStatus = kitWaits ? { tone: "warn", text: "Набор мер", detail: action.reason || undefined }
    : deriveStandStatus({ state, session, target, plan: shownPlan, item: redo || past ? null : item, action, reason: actionReason || undefined, gate: gateReason || undefined, canEdit, loadError, running, block, todo, pair, adapters: adapterChoice, lost: lostOther, planError });
  const standStatus: StandStatus = kitMode && ["Стенд готов", "Проверьте стенд", "Готов к замеру", "Считаю план…", "Нужна другая калибровка"].includes(derived.text) ? { tone: "neutral", text: "Набор мер", detail: action.reason || undefined } : derived;
  // Причина недоступной клавиши, если её не сказало состояние.
  /** Что держит калибровку сейчас — одно, рядом с клавишей: связь, невыполненный шаг, готовность прибора, чистые разъёмы. Про АКМ окно не знает
   *  (`device.acm` — последний опрос, а не сейчас): оно лишь просит проверить. Сказанное здесь выше не повторяется. */
  const deciding = decisionNeeded || confirmationNeeded, heldByStep = Boolean(stopOnly || mustRetry);
  const calibrationWaits = !calibrationAction || calibrating || !session || !canEdit || running || deciding || stopOnly ? "" : loadError ? "Сейчас мешает: нет связи с ERP" : mustRetry ? mustRetry
    : !freshReadings || blockedStart ? standStatus.tone === "danger" && standStatus.detail || gateReason || "Сейчас мешает: нет связи с ВАЦ" : busy ? "" : !cleaned ? "Отметьте, что разъёмы почищены" : "";
  const buttonReason = calibrationWaits || !canEdit || !actionReason || calibrationAction && !cleaned && !blockedStart && !busy || actionReason === standStatus.detail || standStatus.tone === "danger" || block || (!target && action.kind === "measure") ? "" : actionReason;
  const standLocked = !session ? "" : inProgress || running ? "Идёт замер"
    : failedStep ? session.failure?.go_on ? "" : session.can_retry ? mustRetry || "Сначала нажмите «Повторить» — кнопка вверху окна" : "Сначала прервите сеанс — кнопка вверху окна"
    : session.command || (session.state && session.state !== "ready") ? "Прибор выполняет команду — переходы можно будет менять, когда она закончится" : "";
  const recentKey = `${item?.id ?? ""}:${verdict?.code ?? ""}:${verdict?.final ?? ""}:${session?.id ?? ""}`;
  // Итог (окончательный или ждущий решения) стоит на пульте, пока не начат следующий замер. Замер, который прибор не выполнил, итога
  // не даёт: пульт говорит, что делать сейчас, а отказ — строкой под этим.
  const resultUp = Boolean(session && target && item && !running && !kitMode && !redo && !past && (verdict || item.recorded_at));
  const failedSweep = item && !running && !kitMode && !verdict && item.refusal ? item : null;
  /** Изделие берут сканом или по «Выбрать»; без сеанса тоже: сеанс откроется сразу под него. */
  const picking = choosing || (!kitMode && !target);
  /** Замер впереди: сеанса нет — на месте графика стоит, что понадобится. Старый сервер до сеанса плана не даёт. */
  const earlyPlan = early.found?.plan ?? null;
  const aheadChain = target && !session && !kitMode && !picking && early.known ? aheadStand({ state, target: early.found?.target ?? target, itemTitle: standTitle, ends: [articleOf("A"), articleOf("B")], itemFaces: ownFaces?.id === measuredId ? ownFaces.faces : null,
    plan: earlyPlan, fixtures, suggested: early.found?.suggested ?? null }, adapterChoice) : null;
  const need = aheadChain && earlyPlan ? needAhead(earlyPlan, aheadChain) : null, cannot = Boolean(aheadChain && (earlyPlan?.refusal || aheadChain.pair?.gap) && !need);
  const earlyPorts = aheadChain && early.ports && adapterChoice ? early.ports : null;
  /** Что решить до сеанса — первый шаг и главная клавиша об одном и том же. */
  const canPick = canEdit && target?.kind === "instrument";   // КБ и своей сборке переходы выбирают в сеансе
  const earlyFirst = !canPick ? "" : need ? need.pair ? "Выбрать парный переход" : `Выбрать переход на порт ${need.port}` : cannot && earlyPorts ? portsWords(adapterChoice!, earlyPorts, true) : "";
  const scanForm = <form className="vb-scan" onSubmit={(event) => void find(event)}>
    <input ref={scanRef} name="vna-object" aria-label="Скан этикетки или номер" value={query} onChange={(event) => setQuery(event.target.value)}
      placeholder="Скан или номер" autoComplete="off" spellCheck={false} />
    <button type="submit" className="visually-hidden-text" tabIndex={-1} disabled={looking || !query.trim()}>Найти</button>
    <button type="button" className="secondary" aria-pressed={choosing} disabled={inProgress || busy && running} onClick={() => setChoosing((value) => !value)}>{looking ? "Ищу…" : choosing && target ? kitMode ? "К набору" : "К графику" : "Выбрать"}</button>
  </form>;
  const configurator = <VnaConfigurator mode={choice} onMode={(mode) => { if (!choosing) changeMode(mode); else setChoice(mode); }} target={target}
    locked={inProgress || busy && running} sessionId={sessionId} query={query} looking={looking}
    onPick={(picked) => void pick(picked)} adhocNumber={adhocNumber} onAdhocNumber={typeNumber} focusKey={adhocFocus} />;
  const since = session?.command?.since ? clock(session.command.since) : "";
  // Замер в сеансе идёт, даже если оператор уже отсканировал следующее (поле скана не заперто): «Прервать» остаётся здесь.
  const measuringItem = session?.items.find((entry) => entry.connections.some((connection) => connection.status === "running")) ?? null;
  const measuringOther = measuringItem && !running ? measuringItem.target : null;
  const measuringName = measuringOther ? (measuringOther.kind === "assembly" ? String(measuringOther.serial || measuringOther.name)
    : measuringOther.kind === "instrument" ? measuringOther.number : measuringOther.factory_number || "своей сборки") : "";
  // Изделия КБ и их последние замеры — из задания ОТК; перечитываются после каждого замера.
  const batchTask = target?.kind === "assembly" ? target.task_id : "";
  const batch = overview && overview.task.id === batchTask ? overview : null;

  /** Клавиша пульта «Подтвердить»: стенд на обоих портах такой, как сказано в таблице над ней. */
  async function applyTodo() {
    if (!todo || !standChain.views) return;
    if (todo.kind === "confirm" && todo.other) { if (target) confirmPorts(target, standPortsOf(state)); return; }   // на сервере стенд уже подтверждён — писать нечего
    const views = standChain.views;
    const writes = todo.ports.map(({ port }): [1 | 2, VnaStandLinkInput[]] => { const view = views[port - 1];
      return [port, todo.kind === "confirm" ? view.links : view.proposal ?? view.links.filter((_, index) => !view.rows.find((row) => row.index === index)?.extra)]; });
    // Переход уходит с одного порта на другой: сначала порт, с которого его сняли, — сервер не примет его на обоих.
    const waits = ([port, links]: [1 | 2, VnaStandLinkInput[]]) => Number(links.some((link) => views[2 - port].links.some((other) => other.instrument_id === link.instrument_id)));
    writes.sort((a, b) => waits(a) - waits(b));
    // Меняются местами: каждый ждёт, пока освободится другой порт. Один сначала освобождают — записью «на порту пусто».
    if (writes.length > 1 && writes.every(waits)) writes.unshift([writes[1][0], []]);
    const refused = await writeStand(writes);
    if (refused) setStandError(refused.problems.length ? [...new Set(refused.problems.map((one) => one.text))].join("; ") : refused.text);
  }
  /** Куда подключить АКМ: к постоянным переходам на кабелях; снимаемые переходы перед этим снять. */
  function calibrationSteps(): string {
    const off = (standChain.views ?? []).flatMap((view) => view.links.length ? [`${view.rows.filter((row) => row.index !== null).map((row) => row.number).join(", ")} с порта ${view.port}`] : []);
    const ends = standChain.ports.map((port) => (port.permanent.at(-1) ?? port.cables.at(-1))?.number ?? "");
    return `${off.length ? `Снимите ${off.join(" и ")}. ` : ""}${ends.every(Boolean) ? `Подключите АКМ к ${ends.join(" и ")}. Кабели закрепите: после калибровки их не двигать.` : STEP_HINTS.calibration}`;
  }
  const unbound = !session && canEdit && state.device.bound_agent_id === null && state.device.refusal?.code === "station_setup" && Boolean(state.device.instrument_id);
  // На портах не два кабеля — схемы нет: почему, говорит сервер (`stand.cables_problem`), и сеанс он не откроет с теми же словами.
  const cablesProblem = !session && (state.stand as { cables_problem?: string | null } | undefined)?.cables_problem || "";
  /** Середина пульта: отсчёт после замера, иначе — что сделать руками. */
  function readout(): ReactNode {
    if (stopOnly) return <p className="vb-hint" id="vna-action-reason">{gateReason}</p>;   // шаги и калибровка здесь ни при чём
    if (measuringOther) return <p className="vb-hint">{measuringName}. Не трогайте изделие и кабели до конца развёртки.</p>;
    if (unbound) return <p className="vb-hint tone-danger" id="vna-action-reason">{UNBOUND}</p>;
    const detail = standStatus.detail && <p className={`vb-hint${standStatus.tone === "danger" ? " tone-danger" : ""}`} id="vna-action-reason">{standStatus.detail}</p>;
    const tail = <>{failedSweep && <ItemResult item={failedSweep} busy={busy || blockedStart} />}{plan?.no_norm_reason && !plan.refusal && !verdict && <p className="vb-hint tone-warn">{plan.no_norm_reason}</p>}{buttonReason && <p className="vb-hint" id={detail ? undefined : "vna-action-reason"}>{buttonReason}</p>}{standError && <p className="error-banner" role="alert">{standError}</p>}
      {past && item && <LastResult item={item} big={big}><ItemResult item={item} busy={busy || blockedStart} retryLabel={session && canEdit ? () => act("label", () => vnaBenchApi.printLabel(session.id, item.id, item.version)) : undefined} /></LastResult>}
      {planError && target && !aside && (!finalShown || redo) && standStatus.detail !== planError && <p className="vb-hint tone-warn">План замера не прочитан: {planError}</p>}
      {redo && failedStep && !planError && plan?.refusal && <p className="vb-hint tone-warn">Перемерить пока нельзя. {barred}</p>}</>;
    const takeOff = action.kind === "removed" && <p className="vb-do" role="status">{onCables(session)?.text}</p>;
    if (resultUp && item) return <>{outcome(item)}{unready && <p className="vb-hint tone-warn">{dot(unready)}</p>}{finalShown && barred && <p className="vb-hint tone-warn">Перемерить пока нельзя. {barred}</p>}{calibrationAction && calibrationProblem && <p className="vb-hint tone-warn">{calibrationProblem}</p>}{tail}{takeOff}</>;
    if (running) return <><p className="vb-big">{standTitle.split(" · ")[0]}</p>{detail}{session?.command && <p className="cap">{session.command.label}{session.command.state === "queued" ? ", ждёт агента" : ""}{since ? `, с ${since}` : ""}</p>}</>;
    if (calibrating && session?.command) return <CalibrationProgress since={session.command.since} />;
    const kitLine = kitMode && <p className="vb-hint">{kitTarget?.number ?? kitView?.kit.number} SMA-MF06, характеристика мер</p>;
    if (!session && openError) return <>{kitLine}<p className="error-banner" role="alert">{openError}</p>{tail}</>;
    if (!session && adapterChoice?.problem) return <>{kitLine}{detail}{tail}</>;   // сначала выбор порта: шаги начнутся после него
    if (kitMode && !calibrationAction) return <>{kitLine}{action.kind === "open" && <><p className="vb-hint">{session ? "Открытый сеанс закроется, калибровку АКМ сделают заново. " : ""}{opensWith(adapterChoice)}</p></>}{calibrationProblem && <p className="vb-hint tone-warn">{calibrationProblem}</p>}{detail}{tail}</>;
    if (!session) {
      const parts = aheadChain && earlyPlan && !cannot ? [...aheadChain.drawn[1], ...aheadChain.drawn[2]].map((row) => row.number).concat(aheadChain.pair?.partner?.number ?? []) : [], take = [...parts, ...(need ? [need.take] : [])].join(", ");
      const opens = `ткрыть сеанс${target?.kind === "assembly" ? " на полосе ЭТК этого КБ" : ""}`, stand = [...parts, ...(need && !need.pair ? [need.put] : [])].join(", "), last = [stand && `Поставить ${stand}`, need?.pair && need.put].filter(Boolean).join(". ");
      return <>{detail}{cannot && <p className="vb-hint tone-warn">{aheadDrawn(earlyPlan, aheadChain) ? "Изделие сейчас не измерить: причина под схемой." : dot(refusalText(earlyPlan!.refusal!))}</p>}
        {early.found?.closed && early.found.closed !== standStatus.detail && standStatus.tone !== "danger" && <p className="vb-hint tone-warn">{dot(early.found.closed)}</p>}{tail}
        {earlyFirst ? <VnaSteps at={0} items={[earlyFirst, "Открыть сеанс, подключить АКМ к обоим портам и откалибровать", "Измерить"]} /> : !cannot && <VnaSteps at={0} items={[target ? take ? `Приготовить ${take} и о${opens}` : `О${opens}` : "Открыть сеанс: ВАЦ закрепится за вами", "Подключить АКМ к обоим портам и откалибровать", !target ? "Отсканировать изделие" : last ? `${last} и измерить` : "Измерить"]} />}</>;
    }
    if (calibrationAction) return <>{kitLine}{calibrationProblem && <p className="vb-hint tone-warn">{calibrationProblem}</p>}{freshReadings && <p className="vb-hint">{calibrationSteps()}</p>}
      {freshReadings && gridText && <p className="cap">Сетка {gridText}</p>}{freshReadings && <p className="cap">{state.device.acm ? "АКМ был на связи при последнем опросе" : "Проверьте, что АКМ подключён по USB"}</p>}{calibrationWaits === standStatus.detail ? null : detail}{tail}</>;
    if (action.kind === "open") return <>{plan?.refusal && <p className="vb-hint">{refusalText(plan.refusal)}</p>}<p className="vb-hint">Сеанс откроется заново {plan?.grid_step_mhz ? `на сетке с шагом не крупнее ${formatNumber(plan.grid_step_mhz, { digits: 2 })} МГц` : "под этот объект"}, затем калибровка АКМ.</p>{tail}</>;
    if (action.kind === "check") return <>{lostCheck && begun ? <p className="vb-hint">Проверка ВАЦ: {checkWhere(begun)}.</p> : detail}{tail}</>;
    if (takeOff) return <>{detail}{tail}{takeOff}</>;
    if (planError && target) return <>{detail}{tail}</>;
    if (todo && canEdit) {
      return <><TodoTable todo={todo} />{detail}{tail}</>; }
    if (!target) return <>{detail ?? <p className="vb-hint">Отсканируйте изделие или СИ либо выберите его под схемой.</p>}{tail}</>;
    if (plan && !plan.refusal && !detail) return <><JoinTable chain={standChain} /><p className="vb-hint">{pair?.partner ? `Свинтите ${standChain.item?.number} и ${pair.partner.number} по ${pair.series}. ` : ""}Сверьте схему со столом.</p>{uncorrectedNote(plan) && <p className="vb-hint tone-warn">Замер пойдёт {uncorrectedNote(plan)}: его отражение войдёт в результат.</p>}{plan.connection_hint && target.kind !== "assembly" && !pair?.partner && <p className="cap">{plan.connection_hint}</p>}
      {serialLatest && <p className="cap">Прошлый замер: {latestVerdict(serialLatest).word}{serialLatest.max_vswr != null ? `, КСВН ${vswr(serialLatest.max_vswr)}` : ""}{serialLatest.measured_at ? `, ${formatMoment(serialLatest.measured_at)}` : ""}{ownSerial?.vswr_gap && <span className="tone-warn">, {ownSerial.vswr_gap}</span>}</p>}{tail}</>;
    // Выбранный до сеанса перестал годиться (подняли частоту), а на порту стоит другой: на схеме выбранного нет — говорим, где его заменить.
    const instead = (block?.faults ?? []).flatMap((fault) => { const port = fault.side === "left" ? 1 : 2, view = standChain.views?.[port - 1], stands = view?.rows.filter((row) => row.index !== null) ?? [];
      return view?.contested && stands.length && !stands.some((row) => row.key === fault.key) ? [`Выбранный до сеанса ${fault.number} не годится: на порт ${port} поставьте другой вместо ${stands.map((row) => row.number).join(", ")}.`] : []; }).join(" ");
    return <>{detail}{pair?.other && <p className="vb-hint">{pair.other}.</p>}{canEdit && block?.faults?.length ? <p className="vb-hint">{instead || `Замените ${block.faults.map((fault) => fault.number).join(" и ")} на схеме.`} Если нечем, проверьте <a href={REGISTRY_HREF} target="_blank" rel="noreferrer">реестр СИ</a>.</p> : null}{tail}</>;
  }
  const doing = todo?.kind === "confirm" ? "Подтвердить стенд" : todo?.ports.every((one) => !one.put.length) ? "Подтвердить снятие" : todo?.ports.some((one) => one.remove.length) ? "Подтвердить замену" : "Подтвердить установку";
  /** Главная клавиша на экране одна: полоса невыполненного шага, затем план, стенд, пара, порт — и только потом сам замер. */
  // Проверка ждёт своё подключение: план и переходы изделия ей не нужны, их клавиши подождут её конца.
  const standKeys = canEdit && !calibrationAction && !aside && !deciding && !calibrating, canLeaveKit = kitMode && !session?.command;
  const pairKey = standKeys && (pairWanted || pairAgain) && action.kind === "measure" && Boolean(pair?.choices.length);
  const portKey = standKeys && !pairWanted && !pairAgain && portWanted && action.kind === "measure";
  const kitBack = Boolean(kitView) && !kitMode;
  const leader = retryFirst ? "strip" : finalShown && !redo || deciding ? "action" : planError && target && canEdit && !calibrationAction && !aside ? "plan" : kitOver && canLeaveKit ? "kit" : todo && standKeys && action.kind !== "open" ? "stand"
    : pairKey ? "pair" : portKey ? "port" : kitBack && target && action.kind === "open" ? "back" : need && canPick ? need.pair ? "pair" : "port" : cannot ? "ahead" : "action";
  const rank = (key: typeof leader) => leader === key ? "primary" : "secondary";
  /** Клавиша, которая снимает помеху: прочитать план, привести стенд, выбрать пару, поставить переход. */
  const planNode = (tone: string) => planError && target && canEdit && !aside && <button type="button" className={`${tone} vna-big wide`} disabled={busy} onClick={() => void loadPlan(target)}>Повторить чтение плана</button>;
  const standNode = (tone: string) => todo && standKeys && action.kind !== "open" && <button type="button" className={`${tone} vna-big wide`} disabled={Boolean(standLocked) || busy} onClick={() => void applyTodo()}>{doing}</button>;
  const pairNode = (tone: string) => pairKey && <button type="button" className={`${tone} vna-big wide`} disabled={Boolean(standLocked) || busy} onClick={() => setPairOpen(true)}>{pairAgain ? "Выбрать другой парный переход" : "Выбрать парный переход"}</button>;
  const portNode = (tone: string) => portKey && portWanted && <button type="button" className={`${tone} vna-big wide`} disabled={Boolean(standLocked) || busy} onClick={() => setAdding(portWanted)}>Поставить переход на порт {portWanted}</button>;
  /** До сеанса: выбрать пару или переход, от которых зависит замер. */
  const earlyNode = need && canPick && <button type="button" className={`${rank(need.pair ? "pair" : "port")} vna-big wide`} disabled={busy} onClick={() => need.pair ? setPairOpen(true) : setAdding(need.port)}>{need.pair ? "Выбрать парный переход" : `Поставить переход на порт ${need.port}`}</button>;
  /** Перемерить нельзя, пока план не прочитан или отказан: чем это исправить. */
  const barred = planError ? `План замера не прочитан: ${planError}` : plan?.refusal ? refusalText(plan.refusal) : "";
  // Прибор не готов: план тут ни при чём, перемерить всё равно нельзя.
  const unready = !blockedStart ? "" : state.device.agent_online && state.device.vna_online !== false ? gateReason || "ВАЦ не готов" : "ВАЦ не на связи — перемерить можно, когда связь вернётся";
  const remedy = (tone: string) => !barred ? null : planError ? planNode(tone) : todo ? standNode(tone) : pairKey ? pairNode(tone) : portKey ? portNode(tone) : null;
  const backToKit = kitView && kitBack && <button type="button" className={`${rank("back")} vna-big wide`} disabled={busy} onClick={() => { if (target) void pick(null); setKitAway(false); }}>Вернуться к набору {kitView.kit.number}</button>;
  const leaveKit = canLeaveKit && !session?.command && <button type="button" className={`${rank("kit")} vna-big wide`} disabled={busy}
    onClick={() => { setKitAway(true); setChoosing(false); void pick(null); }}>Убрать набор — вернуться к изделиям</button>;
  const keys = running || measuringOther ? abort && <button type="button" className="secondary vna-big wide" disabled={abortBusy} onClick={abort}>Прервать</button>
    : finalShown && !redo ? nextActions() : <>
      {calibrationAction && !calibrating && session && canEdit && !deciding && !heldByStep && <label className="vb-clean"><input type="checkbox" name="vna-cleaned" checked={cleaned} disabled={busy}
        onChange={(event) => setCleaned(event.target.checked)} /> Разъёмы осмотрены и почищены</label>}
      {calibrationWaits && <p className="vb-hint tone-warn vb-why" id="vna-calibration-why">{calibrationWaits}</p>}
      {planNode(rank("plan"))}{standNode(rank("stand"))}{pairNode(rank("pair"))}{portNode(rank("port"))}{earlyNode}
      {kitOver && leaveKit}{leader === "back" && backToKit}{primary()}{!kitOver && leaveKit}{leader !== "back" && backToKit}</>;
  const lamp: StandStatus = measuringOther ? { tone: "neutral", text: "Идёт замер" }
    : resultUp && item ? big ? { tone: big.tone === "ok" ? "ok" : big.tone === "danger" ? "danger" : "warn", text: `${big.word.charAt(0)}${big.word.slice(1).toLowerCase()}` } : standStatus
      : failedSweep && standStatus.tone === "neutral" ? { tone: "danger", text: "Замер не выполнен" } : standStatus;

  /** Изделие полями над схемой: у каждого значения своя подпись. */
  function itemFields(): ReactNode {
    if (!target || kitMode) return null;
    const field = (name: string, value: ReactNode, kind = "") => value ? <div key={name} className={kind || undefined}><dt>{name}</dt><dd>{value}</dd></div> : null;
    const told = earlyPlan ?? plan, limit = (earlyPlan ? earlyPlan.norm_vswr : norm) ?? batch?.norm.vswr_max ?? null, band = told && !told.refusal ? told.band_mhz : batch?.norm.band_mhz ?? null;
    const common = [field("Норма КСВН", limit !== null ? `≤ ${formatNumber(limit, { digits: 3, minDigits: 2 })}` : told && !told.refusal ? "не определена" : aheadChain && earlyPlan ? "—" : "", "limit"), field("Полоса", band && band[0] != null && band[1] != null ? bandMhz(band[0], band[1]) : "")];
    if (target.kind === "assembly") { const serials = batch?.serials.filter((serial) => serial.in_sample !== false || serial.latest) ?? [], done = serials.filter(countedMeasure).length;
      return <dl className="vb-item">{field("Изделие", target.serial || `изделие № ${target.position}`, "no")}{field("Наименование", target.name, "name")}{field("Проект", batch?.task.project)}{field("КБ", batch?.task.item?.trim() || target.item)}
        {common}{serials.length > 0 && field("Измерено", <>{done} из {serials.length}{serials.length <= 12 && <span className="vb-count" aria-hidden="true">{serials.map((serial, index) => <i key={serial.position} className={index < done ? "on" : ""} />)}</span>}</>)}</dl>; }
    if (target.kind === "instrument") return <dl className="vb-item">{field("СИ", target.number, "no")}{field("Наименование", target.name, "name")}{field("Пара", (pair ?? aheadChain?.pair)?.partner?.number)}{field("Зав. №", target.serial_number)}{common}</dl>;
    return <dl className="vb-item">{field("Своя сборка", item?.target.kind === "adhoc" && item.target.factory_number || adhocNumber || "без номера", "no")}{field("Наименование", target.name || `${target.connector_a} – ${target.connector_b}`, "name")}{field("Кабель", target.cable)}
      {field("Длина", `${formatNumber(target.length_mm, { digits: 0 })} мм`)}{common}
      {!item?.verdict && <div><dt><label htmlFor="vna-adhoc-number">Заводской №</label></dt><dd><input id="vna-adhoc-number" name="vna-adhoc-number" autoComplete="off" spellCheck={false} maxLength={64} placeholder="не обязательно" value={adhocNumber} disabled={inProgress} onChange={(event) => typeNumber(event.target.value)} /></dd></div>}</dl>;
  }
  /** Поправка на переходы: что померить сначала — у схемы; «учтена» — спокойно, под графиком. */
  const correction = () => session && target && !kitMode && plan && !wrongCalibration && !todo && (!plan.refusal || plan.adapter_to_measure || noteOf(plan)) ? <AdapterChips target={target} plan={plan} fixtures={fixtures} names={suggested?.choices} standing={(state.stand?.links ?? []).flatMap((entry) => entry.links)} measureFirst={(adapter) => {
    void pick({ kind: "instrument", instrument_id: adapter.instrument_id, number: adapter.number, name: adapter.name, serial_number: null });
  }} onChain={canEdit && !busy && !inProgress ? setChain : undefined} /> : null;
  // Раньше измеренные изделия того же КБ в этом сеансе — серым на графике: видно, выбивается ли текущее.
  const earlier = target?.kind === "assembly" && session ? session.items.filter((entry) => entry.id !== item?.id && entry.trace.length > 0 && entry.target.kind === "assembly" && entry.target.task_id === target.task_id && entry.verdict?.code === "pass")
    .slice(-2).map((entry) => ({ label: (entry.target as Extract<VnaBenchTarget, { kind: "assembly" }>).serial?.toString().split(".").slice(-2).join(".") || `№ ${(entry.target as Extract<VnaBenchTarget, { kind: "assembly" }>).position}`, trace: entry.trace })) : [];
  const [bandLow, bandHigh] = item?.plan.band_mhz ?? plan?.band_mhz ?? batch?.norm.band_mhz ?? [null, null];
  const chartBand: [number, number] | null = bandLow != null && bandHigh != null && bandHigh > bandLow ? [bandLow, bandHigh] : null;
  const curve = resultUp && item ? item.trace : [];
  async function takeFromQueue(taskId: string, serialId: string) {
    const mine = ++choiceMade.current;
    try { const task = await productionApi.vswrTask(taskId), serial = task.serials.find((row) => row.serial_id === serialId); if (serial && mine === choiceMade.current && !gone.current) await pick(otkTarget(task.task, serial)); }
    catch (reason) { if (mine === choiceMade.current) setError(failureText(reason, "Изделие из очереди не открылось")); }
  }
  async function takeInstrument(instrumentId: string) {
    const mine = ++choiceMade.current;
    const row = (await loadVnaQueue().catch(() => null))?.instruments.find((one) => one.instrument_id === instrumentId);
    if (row && mine === choiceMade.current && !gone.current) await lookup(row.inventory_number);
  }
  return <>{askWindow}{portCables && cablesOpen && <PortCablesWindow cables={portCables} save={writeCables} close={() => setCablesOpen(false)} />}{header(scanForm, chosen, restoreLinks)}
    <VnaConsole status={lamp} side={resultUp && item?.recorded_at && item.target.kind === "assembly" ? `записано в ${clock(item.recorded_at)}` : ""} read={readout()} keys={keys} label={resultUp ? "Замер" : "Действие"} kind={target?.kind} step={calibrationAction && !resultUp ? "calibration" : undefined}>
      {batchTask && <VnaBatch overview={batch} error={overviewError} onRetry={() => setOverviewTick((value) => value + 1)} current={target?.kind === "assembly" ? target.position : 0} next={next?.position ?? null} locked={Boolean(inProgress || busy && running)} onPick={(picked) => void pick(picked)} />}
      {!kitMode && <RecentMeasures refresh={recentKey} without={batch ? new Set(batch.serials.map((serial) => serial.factory_number ?? "")) : undefined} />}
    </VnaConsole>
    <div className="vb-display" hidden={!visible}>
      {!kitMode && !lostCheck && action.kind !== "removed" && <VnaCheckNotice state={state} onChecks={openChecks} led={action.kind === "check"} />}
      {error && <div className="error-banner" role="alert">{error}</div>}
      {passportError && <div className="error-banner" role="alert">{passportError}</div>}
      {candidates && candidates.length === 0 && (missing
        ? <p className="warning-inline" role="alert">Изделие с заводским номером «{missing}» не найдено — проверьте номер в карточке ОТК или выберите изделие без скана.</p>
        : <p className="muted-text">Ничего не найдено — проверьте номер СИ, заводской номер или задание и позицию.</p>)}
      {candidates && candidates.length > 1 && <ul className="vna-bench-candidates" aria-label="Найденные объекты">
        {candidates.map((candidate) => <li key={targetKey(candidate)}>
          <button type="button" className="secondary" onClick={() => void pick(candidate)}>{targetTitle(candidate)}</button>
        </li>)}
      </ul>}
      {itemFields()}
      {!(kitMode && ready && kitSession) && <VnaStand chain={kitOver ? { ...standChain, stage: "uncalibrated", item: null, pair: null, drawn: { 1: [], 2: [] }, views: null, warnings: [], wanted: [] } : standChain} editable={canEdit && session?.owned !== false && !(kitMode && session)} locked={standLocked} declare={declareStand} find={findAdapter} acm={state.device.acm?.model} notice={[stepsDone ? "" : cablesSaid?.text, chainNotice].filter(Boolean).join(". ")} note={pickNote} problem={cablesProblem} cables={portCables && !kitOver ? { source: cablesSource(portCables), notice: portCables.notice ?? "", open: canEdit ? () => { setCablesSaid(null); setCablesOpen(true); } : null, confirm: () => void writeCables(cablesInput(portCables, false, false)).then((text) => { if (text) setCablesSaid({ text, code: "" }); }) } : null} adapters={kitOver && adapterChoice ? { ...adapterChoice, note: "С этим откроется и сеанс набора" } : adapterChoice} onAdapter={changePort} adding={aheadChain ? null : adding} onAdding={setAdding} pairOpen={pairOpen && !aheadChain} onPairOpen={setPairOpen} onPair={canEdit ? choosePair : undefined} />}
      {plan && (plan.adapter_to_measure || noteOf(plan)) && correction()}
      {picking ? <div className="vb-choose">{(session || choosing) && configurator}{!choosing && <VnaQueue onTake={(task, serial) => void takeFromQueue(task, serial)} onTakeInstrument={(id) => void takeInstrument(id)} measuredStamp={recentKey} />}{!choosing && !session && <CalibrationFacts state={state} />}</div>
        : aheadChain ? <VnaPlanAhead found={early.found} chain={aheadChain} error={early.error} note={earlyPlan ? noteOf(earlyPlan) : ""} numberOf={(id) => [...aheadChain.drawn[1], ...aheadChain.drawn[2]].find((row) => row.id === id)?.number ?? numberOfCard(id)} retry={early.retry} 
          advice={earlyPorts ? portsWords(adapterChoice!, earlyPorts) : ""} apply={earlyPorts && canEdit && <button type="button" className={rank("ahead")} disabled={busy} onClick={() => ([1, 2] as const).forEach((port) => { const off = earlyPorts.includes(port); if (adapterChoice?.options[port] && adapterChoice.off[port] !== off) changePort(port, off); })}>Сделать так</button>}
          scheme={<VnaStand chain={aheadChain} onClosed={() => scanRef.current?.focus()} editable={canPick} locked={busy ? "Дождитесь завершения текущего действия" : ""} declare={chooseEarly} find={findAdapter} adding={adding} onAdding={setAdding} pairOpen={pairOpen} onPairOpen={setPairOpen} onPair={canPick ? pairEarly : undefined} />} />
        : !kitMode && !wrongCalibration && chartBand ? <VnaPlot title="КСВН" band={chartBand} norm={norm ?? batch?.norm.vswr_max ?? null} uncertainty={verdict?.uncertainty ?? plan?.uncertainty ?? null} curve={curve} earlier={earlier}
          worst={curve.length && verdict?.worst_vswr != null && verdict.worst_mhz != null ? { vswr: verdict.worst_vswr, mhz: verdict.worst_mhz } : null}
          empty={curve.length ? "" : running ? "Идёт развёртка" : session && !calibrationValid ? "замер — после калибровки" : past ? "после калибровки не измерено" : "ещё не измерено"} /> : null}
      {session && target && !kitMode && <div className="vb-more">
        {/* Обычный путь — схема стенда; своя цепочка нужна, чтобы мерить без поправки на переход: пока её нет, она свёрнута. */}
        {target.kind === "adhoc" && plan?.chain && !wrongCalibration && (standChain.views && !plan.chain.manual && !plan.refusal
          ? <details className="vna-settings-row"><summary><b>Своя цепочка этого замера</b> <span className="machine-muted">без поправки на переход</span></summary>
            <ManualChain chain={plan.chain} locked={!canEdit || Boolean(busy) || inProgress} onChain={setChain} /></details>
          : <ManualChain chain={plan.chain} locked={!canEdit || Boolean(busy) || inProgress} onChain={setChain} />)}
        {plan && !plan.adapter_to_measure && !noteOf(plan) && correction()}{view && !running && !measuringOther && view(target.kind !== "instrument")}{extras()}</div>}
      {session && session.steps.length > 1 && !ready && <StepList session={session} calibrationValid={calibrationValid} calibrationReason={state.calibration.reason} />}
      {passportOpen && session && item && item.target.kind === "adhoc" && <AdhocPassportWindow sessionId={session.id} item={item}
        close={() => setPassportOpen(false)} refresh={() => act("passport", () => vnaBenchApi.state())} />}
      {kitMode && !picking && <section className="vna-step vb-kit" aria-label="Набор мер">
        {session && kitView && kitSession && <KitPanel view={kitView} session={session} canEdit={canEdit} busy={busy} act={act}
          selected={kitSelected} select={setKitSelected} fixtures={fixturesInUse} setFixtures={setKitFixtures}
          reversed={kitSides} setReversed={setKitReversed} own={kitReversed} notice={chainNotice} />}
        {!kitSession && kitTarget && <p className="vna-bench-hint">{kitTarget.number} — набор мер SMA-MF06. Сеанс откроется на сетке 1 МГц: проход «до 3 ГГц»
          (2–3000 МГц), затем «3–6 ГГц», каждый со своей калибровкой АКМ.{session ? " Текущий сеанс закроется." : ""}</p>}
      </section>}
    </div>
  </>;
}

/** Поиск набранного в поле: как набрано, а не нашлось — как набрал бы сканер при латинской раскладке («АКЧю591Лю3юЛИ1ю3»). */
async function resolveTyped(text: string) {
  const found = await vnaBenchApi.resolve(text), latin = scanText(text);
  return found.candidates.length || latin === text ? found : vnaBenchApi.resolve(latin);
}
/** ВАЦ, который ни один ПК ещё не видел: «Открыть сеанс» недоступна, и шаги о сеансе были бы тупиком. ПК закрепляется сам. */
const UNBOUND = "ВАЦ ещё не подключали к ERP. Включите его, подключите по USB к ПК с агентом ERP и запустите S2VNA: ПК закрепится сам, и сеанс можно будет открыть.";
/** Когда изделие измерено, мс; не измерено — 0. */
const itemTime = (item: VnaBenchItem | null) => Math.max(0, ...(item?.connections ?? []).map((one) => one.measured_at ? Date.parse(one.measured_at) : 0)) || (item?.recorded_at ? Date.parse(item.recorded_at) : 0);
/** Точка в конце — одна, даже если её уже поставил сервер. */
const dot = (text: string) => `${text.replace(/[.\s]+$/u, "")}.`;
/** Итог прежней калибровки: строкой, а не лампой. */
function LastResult({ item, big, children }: { item: VnaBenchItem; big: { word: string; tone?: string } | null; children: ReactNode }) {
  const at = itemTime(item), when = at ? new Date(at).toISOString() : "", today = Boolean(at) && new Date(at).toDateString() === new Date().toDateString(), worst = item.verdict?.worst_vswr;
  const word = big ? `${big.word.charAt(0)}${big.word.slice(1).toLowerCase()}` : "";
  return <section className="vb-past" aria-label="Последний результат"><p>Последний результат{at ? ` ${today ? clock(when) : formatMoment(when)}` : ""} · <b>{standItemTitle(item.target).split(" · ")[0]}</b> · <span className={big?.tone === "danger" ? "tone-danger" : big?.tone === "warn" || big?.tone === "warning" ? "tone-warn" : undefined}>{[word, worst != null ? vswr(worst) : ""].filter(Boolean).join(" ")}</span></p>{children}</section>;
}
/** Что пропадёт вместе с сеансом: калибровка и снятые, но не сохранённые меры набора. */
function lossText(state: VnaBenchState, session: VnaBenchSession): string {
  const kit = session.characterization, unsaved = new Set((kit?.pieces ?? []).flatMap((piece) => (Object.keys(piece.captures) as KitBand[]).filter((band) => { const taken = piece.captures[band]?.captured_at, saved = piece.latest_revision?.created_at;
    return taken && !(saved && Date.parse(saved) >= Date.parse(taken)); })));
  const passes = (kit?.bands ?? []).filter((band) => unsaved.has(band.key)).map((band) => `«${band.label}»`);
  return `Сеанс${session.operator ? ` (${session.operator})` : ""} закроется${state.calibration.valid ? `, калибровка до ${clock(state.calibration.valid_until ?? "")} пропадёт` : ""}.`
    + (passes.length ? ` Снятые меры ${passes.length > 1 ? "проходов" : "прохода"} ${passes.join(" и ")} не сохранены и пропадут.` : "");
}
/** С чем откроется сеанс на каждом порту — словами: на открытом сеансе переключателя уже нет. */
const opensWith = (choice: StandPortChoice | null) => choice ? `Сеанс откроется: ${([1, 2] as const).map((port) => { const one = choice.options[port];
  return `порт ${port} — ${one && !choice.off[port] ? `с переходом ${one.number}` : "без перехода"}`; }).join(", ")}.` : "";
/** Что стоит на порту: какие переходы, в каком порядке и какой стороной. */
const linksSign = (links: readonly { instrument_id: string; reversed?: boolean | null }[]) => links.map((link) => `${link.instrument_id}${sideMark(link.reversed)}`).join("+");
/** Весь стенд одной строкой: сменилась хоть одна сторона — строка другая. */
const standSign = (state: VnaBenchState) => (state.stand?.links ?? []).map((entry) => `${entry.port}=${linksSign(entry.links)}`).join("|");
const standPortsOf = (state: VnaBenchState): Record<number, string> => Object.fromEntries((state.stand?.links ?? []).map((entry) => [entry.port, linksSign(entry.links)]));
/** Что записано на порт: не названную сторону сервер назвал в ответе; ответ о других переходах — остаётся то, что отправляли. */
const signWritten = (sent: readonly { instrument_id: string; reversed?: boolean | null }[], answered: readonly { instrument_id: string; reversed?: boolean | null }[] | undefined) =>
  answered && answered.map((one) => one.instrument_id).join() === sent.map((one) => one.instrument_id).join() && sent.every((one, index) => one.reversed == null || answered[index].reversed == null || one.reversed === answered[index].reversed) ? linksSign(answered) : linksSign(sent);
/** Паре сервер переходы не подбирает, а в списке замеров их нет: берём те, что стоят. */
const pairLinks = (target: VnaBenchTarget, state: VnaBenchState) => target.kind === "instrument" && target.pair_with && !linksNamed(target) ? followStand(target, state) : target;

const bandMhz = (low: number, high: number) => `${formatNumber(low, { digits: 0 })}–${formatNumber(high, { digits: 0 })} МГц`;

/** «зав. № N8B139 · ГРН FRX.26.000123»: пустое поле не показываем (ни прочерка, ни «нет»). */
export const identLine = (ident: VnaBenchIdent | null | undefined): string => [
  ident?.serial_number ? `зав. № ${ident.serial_number}` : "", ident?.grn ? `ГРН ${ident.grn}` : ""].filter(Boolean).join(" · ");

/** Переходы без поправки по плану замера: «без поправки на переход ВО.047»; прямое подключение и полная поправка — "". */
function uncorrectedNote(plan: VnaBenchPlan | null | undefined): string {
  const numbers = (plan?.adapters ?? []).filter((adapter) => adapter.corrected === false).map((adapter) => adapter.number);
  return numbers.length ? `без поправки на ${numbers.length === 1 ? "переход" : "переходы"} ${numbers.join(", ")}` : "";
}

const chainLists = (chain: VnaChain): [string[], string[]] => [
  chain.ports.find((port) => port.port === 1)?.adapters.map((adapter) => adapter.instrument_id) ?? [],
  chain.ports.find((port) => port.port === 2)?.adapters.map((adapter) => adapter.instrument_id) ?? [],
];
/** Ручная цепочка из автоподбора должна быть допустимой (ревью #1480): переход, стоящий на обоих портах, на втором
 *  порту меняется на свободный того же места (с файлом, стыкуется дальше); такого нет — исключается (напрямую). */
export function validLists(chain: VnaChain, lists: [string[], string[]]): [string[], string[]] {
  const [first, second] = lists;
  const port2 = chain.ports.find((entry) => entry.port === 2);
  const used = new Set(first);
  const fixed: string[] = [];
  second.forEach((id, index) => {
    if (!used.has(id)) { fixed.push(id); used.add(id); return; }
    const options = port2?.adapters.find((adapter) => adapter.instrument_id === id)?.options
      ?? port2?.adapters[index]?.options ?? [];
    const free = options.find((option) => option.fits !== false && option.characterized && !used.has(option.instrument_id)
      && !second.includes(option.instrument_id));
    if (free) { fixed.push(free.instrument_id); used.add(free.instrument_id); }
  });
  return [first, fixed];
}

const optionNote = (option: VnaChainOption) => `${option.usable
  ? "измерен" : option.characterized ? "файл не годен" : "без файла"}${option.fits === false ? " · дальше не стыкуется" : ""}`;

/** Цепочка переходов своей сборки по портам (владелец 17.12.2026, «нужна функция ручной смены и исключения»): у каждого
 *  перехода «Сменить…» и «Исключить», «Добавить переход» к изделию, «Вернуть автоподбор». Пустой порт — «напрямую к …». */
function ManualChain({ chain, locked, onChain }: { chain: VnaChain; locked: boolean; onChain: (lists: [string[], string[]] | null) => void }) {
  const lists = chainLists(chain);
  const change = (port: 1 | 2, ids: string[]) => onChain(port === 1 ? [ids, lists[1]] : [lists[0], ids]);
  return <section className="vna-manual-chain" aria-label="Переходы по портам">
    <div className="vna-manual-chain-head"><b>Переходы</b>
      <span className="machine-muted">от порта к изделию · {chain.manual ? "ручная цепочка" : "автоподбор"}</span>
      {chain.manual && <button type="button" className="link-button" disabled={locked} onClick={() => onChain(null)}>Вернуть автоподбор</button>}</div>
    {chain.ports.map((port) => {
      const ids = lists[port.port - 1];
      return <div className="vna-manual-port" key={port.port} role="group" aria-label={`Порт ${port.port}`}>
        <b>Порт {port.port}</b>
        <div className="vna-manual-row">
          <span className="vna-manual-plane">{port.plane}</span>
          {port.adapters.length === 0 && <><span aria-hidden="true">→</span>{port.unresolved
            ? <span className="tone-warn">не подобрано — добавьте переход</span>
            : <span className="machine-muted">напрямую к {port.plane}</span>}</>}
          {port.adapters.map((adapter, index) => <span className="vna-manual-step" key={`${adapter.instrument_id}-${index}`}>
            <span aria-hidden="true">→</span>
            <span className="vna-manual-adapter" data-tone={adapter.corrected ? undefined : "warn"}>
              <b>{adapter.number}</b>
              <span className="vna-manual-text">{[adapter.article, adapter.text, identLine(adapter)].filter(Boolean).join(" · ")}</span>
              <span className="vna-chip" data-tone={adapter.corrected ? "ok" : "warn"}>{adapter.corrected ? "поправка учтена"
                : adapter.usable ? "без поправки — ближе к порту переход без поправки" : adapter.characterized ? "файл не годен — без поправки" : "без файла — без поправки"}</span>
              {!locked && <span className="vna-manual-actions">
                <ReplaceMenu label={`Сменить ${adapter.number}`} summary="Сменить…" items={adapter.options.map((option) => ({
                  key: option.instrument_id, number: option.number, text: option.text, ident: option, note: optionNote(option),
                  on: option.instrument_id === adapter.instrument_id,
                  pick: () => change(port.port, ids.map((id, at) => at === index ? option.instrument_id : id)) }))} />
                <button type="button" className="link-button" onClick={() => change(port.port, adapter.exclude ?? ids.filter((_, at) => at !== index))}>Исключить</button>
              </span>}
            </span>
          </span>)}
          <span aria-hidden="true">→</span><span className="vna-manual-item">{port.item}</span>
        </div>
        {!locked && port.add_options.length > 0 ? <ReplaceMenu label={`Добавить переход на порт ${port.port}`} summary="Добавить переход"
          items={port.add_options.map((option) => ({ key: option.instrument_id, number: option.number, text: option.text, ident: option,
            note: optionNote(option), on: false, pick: () => change(port.port, [...ids, option.instrument_id]) }))} /> : <span />}
      </div>;
    })}
    {chain.warnings.length > 0 && <ul className="warning-inline vna-manual-warnings" aria-label="Предупреждения цепочки">
      {chain.warnings.map((warning) => <li key={warning}>{warning}</li>)}
      {chain.manual && <li>Перед замером спросим подтверждение.</li>}
    </ul>}
  </section>;
}

/** У отказа «Сначала померьте переход ВО.047»: сменить его, исключить или мерить без поправки на него. */
function StuckAdapter({ chain, id, onChain }: { chain: VnaChain; id: string; onChain: (lists: [string[], string[]] | null) => void }) {
  const lists = chainLists(chain);
  const port = chain.ports.find((entry) => entry.adapters.some((adapter) => adapter.instrument_id === id));
  if (!port) return null;
  const index = port.adapters.findIndex((adapter) => adapter.instrument_id === id);
  const adapter = port.adapters[index];
  const set = (ids: string[]) => onChain(validLists(chain, port.port === 1 ? [ids, lists[1]] : [lists[0], ids]));
  const ids = lists[port.port - 1];
  return <span className="vna-stuck-actions">
    <ReplaceMenu label={`Сменить ${adapter.number}`} summary={`Сменить ${adapter.number}…`} items={adapter.options.map((option) => ({
      key: option.instrument_id, number: option.number, text: option.text, ident: option, note: optionNote(option), on: option.instrument_id === id,
      pick: () => set(ids.map((one, at) => at === index ? option.instrument_id : one)) }))} />
    <button type="button" className="secondary" onClick={() => set(adapter.exclude ?? ids.filter((_, at) => at !== index))}>Исключить {adapter.number}</button>
    <button type="button" className="secondary" onClick={() => onChain(validLists(chain, lists))}>Мерить без поправки на {adapter.number}</button>
  </span>;
}

/** «заменить ▾»: короткий список под кнопкой, выбранный отмечен; клик выбирает и закрывает. */
/** Под цепочкой: учтена ли поправка на переходы, какой переход померить первым, почему поправки нет. */
/** Примечание плана без того, что уже сказано под схемой (разъём не указан). */
const noteOf = (plan: VnaPlanParts): string => { const said = new Set((plan.stand?.ports ?? []).map((one) => one.reason).filter(Boolean));
  return (plan.adapter_note ?? "").split("; ").filter((one) => !said.has(one)).join("; "); };
function AdapterChips({ target, plan, fixtures, names, standing, measureFirst, onChain }: {
  target: VnaBenchTarget; plan: VnaBenchPlan; fixtures: ProductionInstrument[] | null;
  /** Номера тех, что стоят: паре переходы подбирает не сервер. */
  standing: readonly { instrument_id: string; number: string }[];
  names?: Record<"left" | "right", VnaBenchFixtureChoice[]>; measureFirst: (adapter: VnaBenchAdapter) => void;
  /** Своя сборка: у отказа «Сначала померьте переход …» — сменить, исключить или мерить без поправки (17.12.2026). */
  onChain?: (lists: [string[], string[]] | null) => void;
}) {
  const note = noteOf(plan);
  const applied = correctionWords(target, plan, (id) => [...(names?.left ?? []), ...(names?.right ?? []), ...standing].find((item) => item.instrument_id === id)?.number
    ?? fixtures?.find((item) => item.id === id)?.inventory_number ?? "");
  const chip = applied && <span className="vna-chip" data-tone={applied.bare ? "warn" : undefined}>{applied.text}</span>;
  if (target.kind === "instrument") {
    if (!applied && !note) return null;
    return <div className="vna-adapters">
      {chip}
      {note && <span className="machine-muted">{note}</span>}
    </div>;
  }
  const adapters = plan.adapters ?? [];
  const first = plan.adapter_to_measure ?? null;
  if (!adapters.length && !first && !note) return <p className="muted-text vna-adapters">Напрямую к кабелям стенда — без переходов.</p>;
  return <div className="vna-adapters">
    {first ? <button type="button" className="secondary" onClick={() => measureFirst(first)}>Померить переход {first.number}</button>
      : chip}
    {first && target.kind === "adhoc" && plan.chain && onChain && <StuckAdapter chain={plan.chain} id={first.instrument_id} onChain={onChain} />}
    {note && <span className="machine-muted">{note}</span>}
  </div>;
}

/** Сеанс под объект: КБ — на полосе ЭТК задания, набор SMA-MF06 — «Характеристика мер», СИ — «ОТК — переход». */
function sessionInput(target: VnaBenchTarget | null): VnaBenchSessionInput | undefined {
  if (!target) return undefined;
  if (target.kind === "assembly") return { assembly: { task_id: target.task_id, operation_id: target.operation_id ?? null } };
  return target.kind === "instrument" && target.kit ? { characterization: { kit_id: target.instrument_id } } : undefined;
}

/** Замер объекта закончен: решение окончательное или отказ без идущей команды — можно мерить заново. */
const itemDone = (item: VnaBenchItem) => Boolean(item.verdict?.final)
  || (Boolean(item.refusal) && !item.connections.some((connection) => connection.status === "running"));

/** Подпись подключения: решает одно подключение; «2 из 3» / «перемер» — только у старых серий «на границе». */
const connectionName = (item: VnaBenchItem, no: number) => item.target.kind !== "instrument"
  ? (no === 1 ? "первое" : no === 2 ? "перемер" : `повтор ${no - 1}`) : `${no} из ${item.connections_total}`;

export function connectionPrompt(item: VnaBenchItem): string | null {
  if (item.verdict?.final || item.connections.some((connection) => connection.status === "running")) return null;
  // Первое подключение описывает план («сторона 1 — к порту 1»); здесь — только повторы «на границе».
  const next = item.connections.find((connection) => connection.status === "pending");
  if (!next || next.no === 1) return null;
  if (item.target.kind !== "instrument") return "Перемерьте: отключите изделие, поверните разъём на 120° и подключите снова. Кабели не двигайте.";
  return `Подключение ${next.no} из ${item.connections_total} — отключите объект, поверните разъём на 120° и подключите снова. Кабели не двигайте.`;
}

/** Разброс повторных подключений: наибольший минус наименьший из худших КСВН; только при двух и более измеренных. */
export function vswrSpread(item: VnaBenchItem): number | null {
  const values = item.connections.filter((connection) => (connection.status === "passed" || connection.status === "failed") && connection.max_vswr !== null)
    .map((connection) => connection.max_vswr as number);
  return values.length > 1 ? Math.max(...values) - Math.min(...values) : null;
}

/** Под итогом — только то, чего нет в крупной строке: сколько подключений и их разброс (норма и U — уже в ней). */
function verdictNumbers(item: VnaBenchItem): string {
  const parts: string[] = [];
  const measured = item.connections.filter((connection) => connection.status === "passed" || connection.status === "failed").length;
  if (measured > 1) parts.push(`худшее из ${measured} подключений`);
  const spread = vswrSpread(item);
  if (spread !== null) parts.push(`разброс ${formatNumber(spread, { digits: 4, minDigits: 4 })}`);
  return parts.join(" · ");
}

/** Парный переход: по строке на половину пары (номер, вердикт, худший КСВН) и одна приглушённая про расширенную U. */
function PairHalves({ item }: { item: VnaBenchItem }) {
  const halves = item.verdict?.halves;
  if (!item.target || item.target.kind !== "instrument" || !item.target.pair_with || !halves?.length) return null;
  const series = item.verdict?.pair_series ?? item.plan?.pair_series;
  return <div className="vna-bench-halves" role="group" aria-label="Половины пары">
    {halves.map((half) => {
      const tone = { pass: "tone-ok", border: "tone-ok", fail: "tone-danger", not_assessed: "muted-text" }[half.verdict];
      return <p key={half.number} className="num">
        <strong>{half.number}</strong>{" "}
        <span className={tone}>{HALF_WORDS[half.verdict]}</span>
        {half.worst_vswr !== null && <> · КСВН {vswr(half.worst_vswr)}{half.worst_mhz !== null ? ` · ${formatNumber(half.worst_mhz, { digits: 0 })} МГц` : ""}</>}
      </p>;
    })}
    <p className="muted-text">оценка: U расширена — меры серии {series ?? "этой серии"} ещё не закуплены</p>
  </div>;
}

/** Под кнопками замера: отказ, подключения серии, запись в карточку СИ и этикетка; вердикт и график — в VerdictBoard. */
/** Где выбирают принтер паспортов ОТК: карточка МФУ ПК в «Оборудовании» («Печатать паспорта ОТК»). */
const PASSPORT_PRINTER_SETUP = "?section=machines";

const PASSPORT_JOB: Record<AdhocPrintJob["status"], string> = {
  pending: "в очереди", taken: "печатает", spooled: "отправлено на МФУ", failed: "ошибка", unknown: "не подтверждено", cancelled: "отменено",
};

/** «Паспорт» своей сборки (владелец 17.12.2026): «Посмотреть» — лист «ПРОСМОТР», ничего не закрепляет; «Выдать и
 *  напечатать» — выдача, после неё заводской № не изменить; выданный — «Напечатать ещё раз». */
function AdhocPassportWindow({ sessionId, item, close, refresh }: {
  sessionId: string; item: VnaBenchItem; close: () => void; refresh: () => Promise<unknown>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [job, setJob] = useState<AdhocPrintJob | null>(null);
  const number = item.target.kind === "adhoc" ? item.target.factory_number ?? null : null;
  const name = item.target.kind === "adhoc" ? item.target.name ?? "" : "";
  const issued = item.passport_issued ?? null;
  const printedJob = issued?.printed?.job_id ?? "";
  // Окно показывает принтер и состояние последнего задания печати (как у «Печать паспорта» ОТК).
  useEffect(() => {
    if (!printedJob) return;
    let live = true;
    vnaBenchApi.adhocPrintState(sessionId, item.id).then((answer) => { if (live && answer.job) setJob(answer.job); }).catch(() => undefined);
    return () => { live = false; };
  }, [sessionId, item.id, printedJob]);
  const pdf = vnaBenchApi.adhocPassportPdfUrl(sessionId, item.id);
  // Принтер паспортов ОТК: не выбран — печать ответит 422, поэтому окно сразу ведёт к настройке (координатор 17.12.2026).
  const [queue, setQueue] = useState<PassportQueue | null>(null);
  useEffect(() => {
    let live = true;
    qualityApi.passportQueue().then((answer) => { if (live) setQueue(answer); }).catch(() => undefined);
    return () => { live = false; };
  }, []);
  const noPrinter = queue !== null && !queue.printer;
  /** «Выдать и напечатать» / «Напечатать» / «Напечатать ещё раз»: одно задание на принтер паспортов ОТК. Сбой печати
   *  выдачу не отменяет — состояние сеанса обновляется в любом случае. */
  async function print(issue: boolean) {
    setBusy(true); setError("");
    try { setJob((await vnaBenchApi.printAdhocPassport(sessionId, item.id, crypto.randomUUID(), issue)).job); }
    catch (reason) { setError(failureText(reason, "Паспорт не отправлен на печать")); }
    finally { setBusy(false); await refresh(); }
  }
  const state = job ? `${PASSPORT_JOB[job.status] ?? job.status}${job.status === "failed" && job.error ? `: ${job.error}` : ""}` : "";
  return <PageWindow label="Паспорт сборки" close={close} size="s">
    <section className="panel machine-card vna-adhoc-number-form">
      <header className="machine-card-head"><h2>Паспорт {number ? `№ ${number}` : "без заводского №"}</h2>
        <button type="button" className="secondary small" onClick={close}>Закрыть</button></header>
      <p className="machine-muted">{name}</p>
      {error && <p className="error-banner" role="alert">{error}</p>}
      {job ? <p role="status">Принтер «{job.printer}» · <b>{state}</b></p>
        : queue?.printer ? <p className="machine-muted">Печать на «{queue.printer}»{queue.online ? "" : " — принтер не на связи, задание подождёт его в очереди"}</p> : null}
      {noPrinter && <p className="warning-inline" role="status">Принтер паспортов ОТК не выбран — <a href={PASSPORT_PRINTER_SETUP}>выбрать в «Оборудование» → МФУ ПК ОТК</a>. PDF можно открыть и сейчас.</p>}
      {issued ? <>
        <p>Выдан {formatMoment(issued.at)} — {issued.by}.</p>
        <div className="vna-adhoc-number-actions">
          <button type="button" className="primary" disabled={busy} onClick={() => void print(false)}>{issued.printed || job ? "Напечатать ещё раз" : "Напечатать"}</button>
          <a className="secondary button-link" href={pdf} target="_blank" rel="noreferrer">Открыть PDF</a>
        </div>
      </> : <>
        <p className="machine-muted">После выдачи номер не изменить.</p>
        <div className="vna-adhoc-number-actions">
          <a className="secondary button-link" href={pdf} target="_blank" rel="noreferrer">Посмотреть</a>
          <button type="button" className="primary" disabled={busy} onClick={() => void print(true)}>Выдать и напечатать</button>
        </div>
      </>}
    </section>
  </PageWindow>;
}

/** «Заводской №» своей сборки в поле итога (владелец 17.12.2026): указать или исправить в окне — до выдачи паспорта;
 *  тот же номер у другого замера — предупреждение с тем замером (перемер той же сборки — обычное дело). */
function AdhocNumber({ item, editable, save }: { item: VnaBenchItem; editable: boolean; save: (value: string | null) => Promise<unknown> }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState("");
  const number = item.target.kind === "adhoc" ? item.target.factory_number ?? null : null;
  const issued = item.passport_issued ?? null;
  const measured = item.connections.some((connection) => connection.status === "passed" || connection.status === "failed");
  const others = item.same_number ?? [];
  useTyped(editing && text.trim() !== (number ?? ""));
  function open() { setText(number ?? ""); setEditing(true); }
  async function submit(event: FormEvent) {
    event.preventDefault();
    await save(text.trim() || null);
    setEditing(false);
  }
  const other = (entry: VnaSameNumber) => entry.kind === "assembly"
    ? `изделие КБ ${entry.name}${entry.task_number ? `, задание ${entry.task_number}` : ""}${entry.position ? `, позиция ${entry.position}` : ""}`
    : `замер ${entry.measured_at ? formatMoment(entry.measured_at) : ""} — ${entry.name}`;
  return <div className="vna-adhoc-number">
    <p className="vna-adhoc-number-line">Заводской № {number ? <b>{number}</b> : <span className="machine-muted">не указан</span>}
      {!issued && measured && editable && <button type="button" className="link-button" onClick={open}>{number ? "изменить" : "указать"}</button>}</p>
    {issued && <span className="machine-muted">паспорт выдан {formatMoment(issued.at)} — номер не меняется</span>}
    {number && others.length > 0 && <p className="warning-inline" role="status">Этот номер уже есть: {others.map(other).join("; ")}</p>}
    {editing && <PageWindow label="Заводской № сборки" close={() => setEditing(false)} size="s">
      <form className="panel machine-card vna-adhoc-number-form" onSubmit={(event) => void submit(event)}>
        <header className="machine-card-head"><h2>Заводской № сборки</h2>
          <button type="button" className="secondary small" onClick={() => setEditing(false)}>Закрыть</button></header>
        <p className="machine-muted">{item.target.kind === "adhoc" ? item.target.name : ""}</p>
        <label>Заводской №
          <input name="vna-adhoc-number-edit" autoComplete="off" spellCheck={false} maxLength={64} autoFocus value={text}
            placeholder="пусто — без номера" onChange={(event) => setText(event.target.value)} />
        </label>
        <p className="machine-muted">После выдачи паспорта номер не меняется.</p>
        <div className="vna-adhoc-number-actions"><button type="submit" className="primary">Сохранить</button></div>
      </form>
    </PageWindow>}
  </div>;
}

/** Когда снят последний замер объекта: «, 21.12 12:34» (нет времени — пусто). */
const savedAt = (item: VnaBenchItem): string => {
  const moment = [...item.connections].reverse().find((connection) => connection.measured_at)?.measured_at;
  return moment ? `, ${formatMoment(moment)}` : "";
};

function ItemResult({ item, busy, retryLabel }: { item: VnaBenchItem; busy: boolean; retryLabel?: () => Promise<unknown> }) {
  const [printing, setPrinting] = useState(false);
  const [printed, setPrinted] = useState("");
  const [printError, setPrintError] = useState("");
  const verdict = item.verdict;

  // Этикетка: одна кнопка на карточке — в красной строке, если не напечаталась, иначе рядом с «Записано» (владелец 22.12.2026).
  const labelIds = item.label_instrument_ids?.length ? item.label_instrument_ids : item.label_instrument_id ? [item.label_instrument_id] : [];
  const labelQueued = item.label_status === "queued";
  const labelError = printError || (item.label_status === "offline" || item.label_status === "failed"
    ? item.label_message || "Этикетка не напечатана" : "");
  const labelButton = (text: string) => <button type="button" className="secondary" disabled={printing || busy}
    onClick={() => void printLabel(labelIds)}>{printing ? "Печать…" : text}</button>;

  async function printLabel(ids: string[]) {
    setPrinting(true); setPrinted(""); setPrintError("");
    try {
      // Замер записан и этикетка поставлена в очередь сервером (владелец 04.12.2026): повтор — через сеанс, чтобы
      // строка «не напечатана» сменилась ответом сервера; без сеанса — напрямую по карточке.
      if (retryLabel && item.label_status) { await retryLabel(); return; }
      for (const id of ids) await productionApi.printInstrumentLabel(id, 1);
      setPrinted("Этикетка отправлена на принтер.");
    } catch (reason) {
      setPrintError(failureText(reason, "Этикетка не напечатана"));
    } finally {
      setPrinting(false);
    }
  }

  // Repeats that print alike at 3 decimals («1,061» ×3) get a 4th: the operator sees they are real, distinct sweeps.
  const spread = vswrSpread(item);
  const fine = spread !== null && spread < 0.001;
  return <div className="vna-bench-result">
    {item.refusal && <div className="error-banner" role="alert">{refusalText(item.refusal)}</div>}
    {verdict && verdictNumbers(item) && <p className="muted-text num">{verdictNumbers(item)}</p>}
    <PairHalves item={item} />
    {verdict?.instrument_check && <p><InstrumentCheckLine check={verdict.instrument_check} /></p>}
    {item.target.kind === "instrument" && item.target.ports && <p className="muted-text">Порты ВАЦ: {item.target.ports}</p>}
    {item.connections.length > 1 && <table className="vna-bench-connections" aria-label="Подключения">
      <thead><tr><th scope="col">№</th><th scope="col" className="num">КСВН</th><th scope="col" className="num">МГц</th><th scope="col">Итог</th></tr></thead>
      <tbody>{item.connections.filter((connection) => !verdict?.decision_needed || connection.status !== "pending").map((connection) => <tr key={connection.no}>
        <td>{connectionName(item, connection.no)}</td><td className="num">{fine
          ? (connection.max_vswr == null ? "—" : formatNumber(connection.max_vswr, { digits: 4, minDigits: 4 }))
          : vswr(connection.max_vswr)}</td>
        <td className="num">{connection.max_mhz != null ? formatNumber(connection.max_mhz, { digits: 0 }) : "—"}</td>
        <td>{connection.status === "pending" ? <span className="muted-text">не измерено</span> : <Chip status={connection.status} />}</td>
      </tr>)}</tbody>
    </table>}
    {item.recorded_at
      ? <div className="vna-bench-recorded">
        <span className="tone-ok">✓ Записано{item.recorded_to ? `: ${item.recorded_to}` : ""}, {formatMoment(item.recorded_at)}{
          labelQueued ? ` · ${labelIds.length > 1 ? "этикетки напечатаны" : "этикетка напечатана"}` : ""}</span>
        {item.label_status === "waiting" && !labelError && item.label_message && <span role="status">{item.label_message}</span>}
        {labelIds.length > 0 && !labelError && labelButton(labelQueued || printed ? "Напечатать ещё раз"
          : labelIds.length > 1 ? "Печать этикеток" : "Печать этикетки")}
      </div> : item.verdict?.final && item.target.kind === "instrument" && item.label_status !== "record_failed"
        ? <p className="machine-muted">— Ещё не записано в карточку: нажмите «Записать в карточку»</p>
        // Своя сборка не пишется ни в КБ, ни в карточку: её замер — строка журнала замеров ВАЦ (сервер `_adhoc` → журнал сеанса).
        : item.target.kind === "adhoc" && item.verdict?.final ? <p className="machine-muted">✓ Сохранено в журнале замеров ВАЦ{savedAt(item)}</p> : null}
    {item.label_status === "record_failed" && item.label_message && <div className="error-banner" role="alert">{item.label_message}</div>}
    {labelError && <div className="error-banner vna-label-failed" role="alert"><span>{labelError}</span>
      {labelIds.length > 0 && labelButton(labelIds.length > 1 ? "Напечатать этикетки" : "Напечатать этикетку")}</div>}
    {printed && <div className="success-banner" role="status">{printed}</div>}
  </div>;
}

/** От чего в состоянии прибора зависит ответ о контрольном переходе: сеанс, калибровка, сроки и итоги проверок. */
const controlBasis = ({ session, calibration, due }: VnaBenchState) => JSON.stringify([session?.id, calibration.valid, calibration.calibrated_at,
  due.map(({ kind, status, last_at }) => [kind, status, last_at]), session?.checks.map(({ id, finished_at, approved }) => [id, finished_at, approved])]);

/** Контрольный переход ВАЦ и почему проверку им не начать: читается, когда окно открыли, и с каждым состоянием прибора, пока команды нет.
 *  `control` — последнее известное; null — ещё не прочитан или прежний сервер его не знает: проверку тогда решает сам сервер. `fresh` — оно о
 *  нынешнем состоянии: с тех пор проверка не кончилась и калибровку не сменили. `error` — почему прочитать не вышло: опрос идёт чаще, чем
 *  истекает срок ответа, поэтому считается и ответ на прошлый вопрос, если на новый ещё не ответили. */
function useVnaControl(state: VnaBenchState, waits: boolean): { control: VnaBenchControl | null; fresh: boolean; error: string } {
  const [read, setRead] = useState<{ control: VnaBenchControl; basis: string } | null>(null);
  const [error, setError] = useState("");
  const asked = useRef(0), answered = useRef(0), open = useRef(true), basis = controlBasis(state);
  useEffect(() => { open.current = true; return () => { open.current = false; }; }, []);
  useEffect(() => {
    if (waits && asked.current) return;
    const turn = asked.current += 1;
    const settle = (apply: () => void) => { if (open.current && turn > answered.current) { answered.current = turn; apply(); } };
    vnaControlApi.bench().then((control) => settle(() => { setRead({ control, basis }); setError(""); }),
      (reason) => settle(() => setError(reason instanceof ApiError && reason.status === 404 ? "" : failureText(reason, "сервер не ответил"))));
  }, [state, waits]);
  return { control: read?.control ?? null, fresh: read?.basis === basis, error };
}

interface CheckRow {
  key: string; title: string; what: string; due: { text: string; tone: string }; dueLabel: string; last?: VnaBenchCheck;
  /** "" — клавиши нет: идёт развёртка этой проверки. */
  action: string; start: () => void; problem?: string;
  /** Эта проверка идёт, и где она сейчас: вторую такую не начинают — только эту заново. */
  now?: string;
  /** Можно и пока проверка идёт: начать её заново. */
  open?: boolean;
}

function ChecksPanel({ state, session, canEdit, busy, act }: {
  state: VnaBenchState; session: VnaBenchSession; canEdit: boolean; busy: boolean; act: Act;
}) {
  const { control, fresh, error } = useVnaControl(state, Boolean(session.command)), adapter = control?.adapter, curve = control?.curve;
  const dueOf = (kind: VnaBenchCheckKind) => state.due.find((entry) => entry.kind === kind);
  const working = workingCheck(session, dueOf("weekly"));
  const goesOn = Boolean(working && isUnderway(working));
  // Еженедельная и съёмка кривой, пока ждут подключения, остальных проверок не держат: их начинают и случайно, а сменились разъёмы стенда —
  // подключения не дождаться, и сервер советует снять новую кривую. Ежемесячную бросает только новая ежемесячная: остальные ждут её конца.
  const locks = Boolean(goesOn && working && (working.kind === "monthly" || working.status === "running"));
  const byPiece = working?.kind === "monthly" && working.phases.every((phase) => phase.piece);
  // Неоконченная — в блоке выше: «прервано» в этой строке спорило бы с её кнопкой.
  const inBlock = (check: VnaBenchCheck) => check === working && !check.finished_at && (byPiece || goesOn || Boolean(check.mode));
  const latest = (kind: VnaBenchCheck["kind"]) => [...session.checks].reverse().find((check) => check.kind === kind) ?? null;
  // Брошенная ради новой — уже не итог: «прервано» стояло бы рядом с идущей.
  const lastOf = (kind: VnaBenchCheck["kind"]) => [...session.checks].reverse().find((check) => check.kind === kind && !inBlock(check) && (check.finished_at || check === latest(kind)));
  const stepsDone = calibrationDone(session);
  const [ask, askWindow] = useConfirm();
  const start = (kind: VnaBenchCheckKind, mode?: "reference") => void act(mode ? "check:curve" : `check:${kind}`,
    () => vnaBenchApi.startCheck(session.id, session.version, { kind, ...(mode && { mode }) }));
  const monthly = latest("monthly"), last = session.checks.at(-1), tail = last && !last.finished_at && (last.kind === "weekly" || isCurveRun(last)) ? last : null;
  /** Идущая проверка этого вида: и когда на кабелях ещё ничего нет, начать её можно только заново. */
  const underway = (kind: VnaBenchCheck["kind"]) => { const check = latest(kind); return check && isUnderway(check) ? check : null; };
  /** Что бросит новая: ежемесячную — только новая ежемесячная, съёмку кривой и еженедельную — любая; к ним потом не возвращаются. И ту, в которой
   *  ещё ничего не снято, если строка говорит о ней «идёт»: переход уже могли подключить. */
  const ends = (kind: VnaBenchCheckKind) => [kind === "monthly" ? monthly : null, tail].filter((check): check is VnaBenchCheck => canLeave(check) || Boolean(check && isUnderway(check)));
  /** Начать — и вместо незаконченной, на экране она или нет: сначала сказать, что с ней станет. Согласие — о том, о чём спросили: уходит версия
   *  сеанса, что была на экране при вопросе. Пока отвечали, проверку продолжили в другом окне — сервер откажет, и новый вопрос назовёт уже новое. */
  const begin = async (kind: VnaBenchCheckKind, mode?: "reference") => {
    const left = ends(kind), again = left.some((check) => check.kind === (mode ?? kind));
    if (!left.length || await ask({ title: mode ? again ? "Снять кривую заново?" : "Снять эталонную кривую?" : again ? "Провести проверку заново?" : `Начать ${kind === "monthly" ? "ежемесячную" : "еженедельную"} проверку?`,
      action: again ? "Начать заново" : mode ? "Снять кривую" : "Начать проверку", danger: true,
      text: again && left.length === 1 && !canLeave(left[0]) ? `${mode ? "Съёмка" : "Проверка"} начнётся с первого подключения. Калибровка останется.` : leaveWords(...left) })) start(kind, mode);
  };
  const anew = canLeave(monthly) && monthly.status !== "running" && (!locks || monthly === working);
  /** Многоточие: сначала спросит. Во время развёртки не начинают ничего — спрашивать не о чем. */
  const asks = (kind: VnaBenchCheckKind) => tail?.status !== "running" && ends(kind).length ? "…" : "";
  const shared = { session, calibration: state.calibration, canEdit, busy, act };
  const going = (kind: VnaBenchCheck["kind"]) => { const check = underway(kind); return check && { now: ["идёт", checkStep(check)].filter(Boolean).join(": "),
    action: check.status === "running" ? "" : "Начать заново…", open: check === working }; };
  const note = control?.limits_note ? ` ${control.limits_note}.` : "";
  const rows: CheckRow[] = CHECKS.map(({ kind, title, what }) => ({ key: kind, title, what: `${what}${note}`, due: dueText(dueOf(kind)), dueLabel: "Срок", last: lastOf(kind),
    action: `Начать${asks(kind)}`, start: () => void begin(kind), ...(kind === "monthly" && anew && { action: "Начать заново…", open: true }), ...going(kind), ...(kind === "weekly" && control && {
      title: adapter ? `${title} ${adapter.number}` : title, problem: control.compare_problem }) }));
  if (control && adapter) rows.push({ key: "curve", title: `Эталонная кривая — переход ${adapter.number}`, action: tail && isCurveRun(tail) && canLeave(tail) && tail.status !== "running" ? "Начать заново…" : `Снять кривую${asks("weekly")}`, ...going("reference"),
    what: "Три подключения; с ней сравнивает еженедельная проверка. Действует после утверждения в карточке ВАЦ.", dueLabel: "Действует",
    due: control.waiting ? { text: "ждёт утверждения", tone: "tone-warn" } : curve ? { text: `от ${formatDay(viewerDay(curve.measured_at ?? curve.approved_at))}`, tone: "tone-ok" }
      : { text: "ещё не снята", tone: "tone-warn" },
    last: lastOf("reference"), start: () => void begin("weekly", "reference"), problem: control.reference_problem });
  return <div className="vna-bench-checks">
    {askWindow}
    {working && (byPiece ? <MonthlyCheck key={working.id} check={working} due={dueOf("monthly")} startAnew={() => void begin("monthly")} {...shared} />
      : working.mode ? <WeeklyCheck key={working.id} check={working} due={dueOf("weekly")} control={control} fresh={fresh} vna={state.device.instrument_number}
        start={(mode) => void begin("weekly", mode)} {...shared} />
        : goesOn && <ActiveCheck check={working} session={session} canEdit={canEdit} busy={busy} act={act} />)}
    {!stepsDone && <p className="tone-warn">Сначала выполните калибровку АКМ.</p>}
    {error && <div className="error-banner" role="alert">Контрольный переход не прочитан: {error}</div>}
    <table className="vna-bench-check-list" aria-label="Проверки ВАЦ">
      <thead><tr><th scope="col">Проверка</th><th scope="col">Что и критерий</th><th scope="col">Срок</th><th scope="col">В этом сеансе</th><th scope="col" aria-label="Действие" /></tr></thead>
      <tbody>{rows.map(({ key, title, what, due, dueLabel, last, now, action, start: press, problem, open }) => <tr key={key}>
        <td><strong>{title}</strong></td>
        <td className="wrap">{what}{canEdit && (!locks && problem ? <span className="tone-warn vna-check-problem">{problem}.</span>
          : locks && !now && working?.kind === "monthly" && key !== "monthly" && <span className="muted-text vna-check-problem">Сначала закончите ежемесячную проверку.</span>)}</td>
        <td className={due.tone} data-label={dueLabel}>{due.text}</td>
        <td className="result" data-label={now ? undefined : "В этом сеансе"} data-empty={last || now ? undefined : ""}>{now ? <span className="num nowrap">{now}</span> : last ? <>
          {/* «Годен» — о приборе; снятая кривая ещё ждёт решения, о ней говорят слова. */}
          {!(isCurveRun(last) && last.finished_at) && <><Chip status={last.status} />{" "}</>}{last.result_text && <span className="num">{last.result_text}</span>}
          {last.refusal && <span className="tone-danger"> {refusalText(last.refusal)}</span>}</> : <span className="muted-text">—</span>}</td>
        <td>{canEdit && action && <button type="button" className="secondary small" disabled={busy || !stepsDone || !state.calibration.valid || locks && !open || Boolean(problem)} onClick={press}>{action}</button>}</td>
      </tr>)}</tbody>
    </table>
  </div>;
}

/** Проверка списком фаз: изгиб прежнего сеанса и проверки прежнего сервера, который не называет ни мер по местам, ни чисел сравнения. */
function ActiveCheck({ check, session, canEdit, busy, act }: {
  check: VnaBenchCheck; session: VnaBenchSession; canEdit: boolean; busy: boolean; act: Act;
}) {
  const current = check.phases.find((phase) => phase.status === "pending" || phase.status === "running");
  return <div className="vna-bench-active-check">
    <h3>{CHECK_TITLES[check.kind]}</h3>
    {check.refusal && <div className="error-banner" role="alert">{refusalText(check.refusal)}</div>}
    {current && <div className="vna-bench-prompt" role="status">
      <strong>{phaseHint(check.kind, current)}</strong>
      {canEdit && current.status === "pending" && <button type="button" className="primary small" disabled={busy || Boolean(session.command)}
        onClick={(event) => { event.currentTarget.blur(); void act("check-next", () => vnaBenchApi.checkNext(session.id, check.id, check.version)); }}>Измерить</button>}
    </div>}
    {check.phases.length === 0 && <p className="muted-text">Агент читает описания мер из S2VNA…</p>}
    {check.phases.length > 0 && <table className="vna-bench-phases" aria-label="Ход проверки">
      <thead><tr><th scope="col">№</th><th scope="col">Что подключено</th><th scope="col">Подключение</th><th scope="col">Состояние</th><th scope="col">Итог</th></tr></thead>
      <tbody>{check.phases.map((phase, index) => <tr key={`${phase.key}:${phase.connection_no ?? 0}:${index}`} className={phase === current ? "current" : ""}>
        <td className="num">{index + 1}</td><td>{phase.label}</td>
        <td className="num">{phase.connection_no && phase.connections_total ? `${phase.connection_no} из ${phase.connections_total}` : "—"}</td>
        <td><Chip status={phase.status} /></td><td className="num result">{phase.result_text ?? "—"}</td>
      </tr>)}</tbody>
    </table>}
  </div>;
}

/* «Характеристика мер» SMA-MF06: восемь физических мер набора, каждая — по своей маркировке. Проход «до 3 ГГц» и
   «3–6 ГГц» калибруются АКМ отдельно; меры «вилка» снимают через оснастку розетка–розетка, снятую на той же
   калибровке. Одно главное действие — в шапке (kitMainAction); здесь — что куда подключить, список мер и итог. */

export const KIT_STATES: Record<KitPiece["state"], { label: string; tone: string }> = {
  none: { label: "нет данных", tone: "" },
  captured: { label: "снято", tone: "info" },
  validated: { label: "проверено", tone: "warning" },
  active: { label: "действует", tone: "success" },
};

const mhz = (hz: number) => formatNumber(hz / 1e6, { digits: 0 });

const SIDE = { 1: "сторона 1 (маркировка)", 2: "сторона 2" } as const;
const SIDE_ACCUSATIVE = { 1: "сторону 1 (маркировка)", 2: "сторону 2" } as const;
/** Сторона оснастки к кабелю: как при её съёмке — сторона 1 к порту 1, сторона 2 к порту 2; развёрнута — другая. */
const cableSide = (port: 1 | 2, reversed: boolean | null): 1 | 2 => (reversed ? 3 - port : port) as 1 | 2;

/** Что куда подключить — словами оператора, с названной стороной оснастки; плоскость отсчёта следует из подключения. */
export function kitHint(piece: KitPiece, fixtures: string[], torque: string, reversed: KitReversed = [false, false]): string {
  const tighten = `SMA затягивайте ключом ${torque}.`;
  if (piece.kind === "THRU" && piece.gender === "female") return `${piece.label} — между концами кабелей портов 1 и 2 (сторона 1 меры — к порту 1). ${tighten}`;
  if (piece.kind === "THRU") return `Оснастка ${fixtures[0] ?? "?"}: ${SIDE[cableSide(1, reversed[0])]} — к кабелю порта 1; `
    + `оснастка ${fixtures[1] ?? "?"}: ${SIDE[cableSide(2, reversed[1])]} — к кабелю порта 2; ${piece.label} между ними (сторона 1 меры — к порту 1). ${tighten}`;
  if (piece.gender === "female") return `${piece.label} — прямо на конец кабеля порта 1 (вилка SMA); порт 2 свободен. ${tighten}`;
  const facing = cableSide(1, reversed[0]);
  return `Оснастка ${fixtures[0] ?? "?"}: ${SIDE[facing]} — к кабелю порта 1, ${piece.label} — на её ${SIDE_ACCUSATIVE[(3 - facing) as 1 | 2]}; порт 2 свободен. ${tighten}`;
}

export function kitPlane(piece: KitPiece, fixtures: string[]): string {
  if (piece.gender === "female") return piece.plane;
  const [left = "?", right = "?"] = fixtures;
  return piece.kind === "THRU" ? `внешние розетки оснастки ${left} (порт 1) и ${right} (порт 2), оснастка исключена`
    : `внешняя розетка оснастки ${left} на кабеле порта 1, оснастка исключена`;
}

function KitPreview({ piece }: { piece: KitPiece }) {
  const points = piece.preview?.points ?? [];
  if (points.length < 2) return <p className="muted-text">Графика нет — мера ещё не снята.</p>;
  const thru = piece.kind === "THRU";
  const width = 640, height = 150, pad = 34;
  const x = (f: number) => pad + (f - points[0][0]) / (points.at(-1)![0] - points[0][0]) * (width - 2 * pad);
  const values = points.map((p) => p[1]);
  const low = Math.min(...values), high = Math.max(...values);
  const span = high - low || Math.max(Math.abs(high) * 0.01, 1e-3);
  const y = (v: number) => height - pad + 10 - (v - low) / span * (height - pad - 10);
  const phase = (v: number) => height - pad + 10 - (v + 180) / 360 * (height - pad - 10);
  const line = (pick: (p: [number, number, number]) => number) => points.map((p, i) => `${i ? "L" : "M"}${x(p[0]).toFixed(1)},${pick(p).toFixed(1)}`).join(" ");
  const title = thru ? "|S21|, дБ" : "|Γ|";
  const band = piece.preview?.band === "high" ? "3–6 ГГц" : "до 3 ГГц";
  return <figure className="vna-kit-preview" style={{ margin: 0 }}>
    <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${piece.label}: ${title} и фаза, проход «${band}»`} style={{ width: "100%", maxWidth: 760, height: "auto" }}>
      <rect x={pad} y={10} width={width - 2 * pad} height={height - pad} fill="none" stroke="var(--border)" />
      <path d={line((p) => phase(p[2]))} fill="none" stroke="var(--muted-foreground)" strokeWidth={1} strokeDasharray="3 3" />
      <path d={line((p) => y(p[1]))} fill="none" stroke="var(--primary)" strokeWidth={1.6} />
      <text x={pad} y={height - 6} fontSize={11} fill="currentColor">{formatNumber(points[0][0], { digits: 0 })} МГц</text>
      <text x={width - pad} y={height - 6} fontSize={11} fill="currentColor" textAnchor="end">{formatNumber(points.at(-1)![0], { digits: 0 })} МГц</text>
      <text x={pad + 4} y={22} fontSize={11} fill="var(--primary)">{title}: {num(low, thru ? 3 : 4)}…{num(high, thru ? 3 : 4)}</text>
      <text x={width - pad - 4} y={22} fontSize={11} fill="var(--muted-foreground)" textAnchor="end">фаза −180…180°, пунктир</text>
    </svg>
  </figure>;
}

function KitRegister({ view, canEdit, busy, act }: { view: KitView; canEdit: boolean; busy: boolean; act: Act }) {
  const [labels, setLabels] = useState<Record<string, string>>({});
  const key = (kind: string, gender: string) => `${kind}:${gender}`;
  return <div className="vna-bench-active-check">
    <h4>Внесите меры набора по маркировке</h4>
    <p className="muted-text">Комплект поставщика — восемь мер: ХХ, КЗ, нагрузка «розетка» и «вилка», проходы Р–Р и М–М.
      Розетки ХХ/КЗ — до 3 ГГц, остальные — до 6 ГГц.</p>
    <div className="form-grid">
      {view.missing.map((piece) => {
        const value = labels[key(piece.kind, piece.gender)] ?? "";
        return <label key={key(piece.kind, piece.gender)}>{piece.name}, до {formatNumber(piece.f_max_hz / 1e9, { digits: 0 })} ГГц
          <span style={{ display: "flex", gap: 8 }}>
            <input name={`kit-label-${piece.kind}-${piece.gender}`} autoComplete="off" spellCheck={false} maxLength={100} value={value}
              placeholder="маркировка на мере" disabled={!canEdit || busy}
              onChange={(event) => setLabels({ ...labels, [key(piece.kind, piece.gender)]: event.target.value })} />
            <button type="button" className="secondary small" style={{ flex: "none", whiteSpace: "nowrap" }} disabled={!canEdit || busy || !value.trim() || view.kit.version === null}
              onClick={() => void act("kit-register", async () => {
                await vnaBenchApi.kitRegister(view.kit.id, {
                  expected_kit_version: view.kit.version as number, piece_label: value.trim(), kind: piece.kind, gender: piece.gender,
                  gender2: piece.kind === "THRU" ? piece.gender : null, f_min_hz: 0, f_max_hz: piece.f_max_hz,
                });
                return vnaBenchApi.state();
              })}>Внести</button>
          </span>
        </label>;
      })}
    </div>
  </div>;
}

function KitPanel({ view, session, canEdit, busy, act, selected, select, fixtures, setFixtures, reversed, setReversed, own, notice }: {
  view: KitView; session: VnaBenchSession; canEdit: boolean; busy: boolean; act: Act;
  selected: string | null; select: (id: string | null) => void; fixtures: KitFixtures; setFixtures: (value: KitFixtures) => void;
  /** `reversed` — как оснастка стоит; `own` — что из этого отметил здесь оператор. */
  reversed: KitReversed; setReversed: (value: KitReversed) => void; own: KitReversed; notice: string;
}) {
  const band = view.bands.find((item) => item.key === view.band) ?? view.bands[0];
  const piece = view.pieces.find((item) => item.id === selected) ?? view.pieces.find((item) => item.in_band && !item.captures[view.band])
    ?? view.pieces[0];
  const numberOf = (instrumentId: string | null) => view.fixture_choices.find((choice) => choice.instrument_id === instrumentId)?.number;
  const chosenNumbers = fixtures.map(numberOf).filter(Boolean) as string[];
  const done = (key: KitBand) => {
    const needed = view.pieces.filter((item) => item.bands.includes(key));
    return `${needed.filter((item) => item.captures[key]).length} из ${needed.length}`;
  };
  return <section className="panel vna-bench-target" aria-label="Характеристика мер">
    {notice && <p className="error-banner" role="alert">{notice}</p>}
    <h3>Характеристика мер · {view.kit.number} {view.kit.name}{view.kit.generation
      ? <span className="status-chip" data-tone="success" style={{ marginLeft: 8 }}>поколение {view.kit.generation}</span> : null}</h3>
    <dl className="vna-bench-plan">
      {view.bands.map((item) => <div key={item.key}><dt>{item.key === view.band ? "Идёт проход" : "Проход"}</dt>
        <dd className="num"><b>{item.label}</b> · {formatNumber(item.start_mhz, { digits: 0 })}–{formatNumber(item.stop_mhz, { digits: 0 })} МГц,
          {" "}{formatNumber(item.points, { digits: 0 })} т., шаг {formatNumber(item.step_mhz, { digits: 0 })} МГц · снято {done(item.key)}</dd></div>)}
    </dl>
    {view.missing.length > 0 && <KitRegister view={view} canEdit={canEdit} busy={busy} act={act} />}
    <div className="vna-bench-chain">
      {[0, 1].map((slot) => {
        const value = fixtures[slot];
        const captured = view.fixtures.find((item) => item.instrument_id === value)?.bands[view.band];
        return <div className="vna-bench-fixture" key={slot}>
          <label>Оснастка розетка–розетка, порт {slot + 1}
            <select name={`kit-fixture-${slot + 1}`} value={value ?? ""} disabled={!canEdit || busy}
              onChange={(event) => { const next = [...fixtures] as KitFixtures; next[slot] = event.target.value || null; setFixtures(next); setReversed(own.map((one, at) => at === slot ? null : one) as KitReversed); }}>
              <option value="">{slot === 0 ? "для мер «вилка»" : "для прохода М–М"}</option>
              {view.fixture_choices.map((choice) => <option key={choice.instrument_id} value={choice.instrument_id}>{choice.number} · {choice.name}</option>)}
            </select>
          </label>
          {value && <label className="vna-bench-check"><input type="checkbox" name={`kit-fixture-reversed-${slot + 1}`}
            checked={reversed[slot] ?? false} disabled={!canEdit || busy}
            onChange={(event) => { const next = [...own] as KitReversed; next[slot] = event.target.checked; setReversed(next); }} />
            {" "}Оснастка развёрнута: к кабелю порта {slot + 1} — {SIDE[cableSide(slot === 0 ? 1 : 2, true)]}</label>}
          {value && <small className={captured?.current ? "tone-ok" : "muted-text"}>{captured
            ? `${captured.current ? "снята на текущей калибровке" : "снята на прошлой калибровке"}, ${clock(captured.captured_at)} · ${captured.summary}`
            : `в проходе «${band.label}» не снята`}</small>}
          {value && captured?.current && canEdit && <button type="button" className="secondary small" disabled={busy || Boolean(session.command)}
            onClick={() => void act("kit-capture", () => vnaBenchApi.kitCapture(session.id, session.version, { fixture_id: value }))}>Переснять оснастку</button>}
        </div>;
      })}
      {view.fixture_choices.length === 0 && <p className="warning-inline">В реестре нет переходов розетка–розетка — внесите
        в реестр переходы с ролью «Переход» и обоими разъёмами «розетка».</p>}
    </div>
    {view.pieces.length > 0 && <div className="table-wrap"><table className="inwork-table" style={{ width: "100%" }} aria-label="Меры набора">
      <thead><tr><th scope="col">Мера</th><th scope="col">Маркировка</th><th scope="col">Полоса, МГц</th>
        {view.bands.map((item) => <th scope="col" key={item.key}>{item.label}</th>)}<th scope="col">Ревизия</th><th scope="col">Состояние</th></tr></thead>
      <tbody>{view.pieces.map((item) => {
        const state = KIT_STATES[item.state];
        const failed = item.latest_revision && !item.latest_revision.valid;
        return <tr key={item.id} aria-selected={item.id === piece?.id} onClick={() => select(item.id === selected ? null : item.id)}
          style={{ cursor: "pointer", background: item.id === piece?.id ? "var(--accent)" : undefined }}>
          <td><button type="button" className="link-button table-link" style={{ padding: 0, fontWeight: 600 }} aria-pressed={item.id === selected}
            onClick={(event) => { event.stopPropagation(); select(item.id === selected ? null : item.id); }}>{item.name}</button></td>
          <td><b>{item.label}</b></td>
          <td className="num">{mhz(item.f_min_hz)}–{mhz(item.f_max_hz)}</td>
          {view.bands.map((column) => {
            const capture = item.captures[column.key];
            return <td key={column.key} className="num">{!item.bands.includes(column.key) ? <span className="machine-muted">не снимают</span>
              : capture ? <span title={capture.summary}>{clock(capture.captured_at)} · {capture.summary}</span> : <span className="machine-muted">—</span>}</td>;
          })}
          <td className="num">{item.latest_revision ? <a href={item.latest_revision.download} download onClick={(event) => event.stopPropagation()}>
            р{item.latest_revision.revision}</a> : "—"}</td>
          <td><span className="status-chip" data-tone={failed ? "danger" : state.tone || undefined}>{failed ? "не прошла проверку" : state.label}</span></td>
        </tr>;
      })}</tbody>
    </table></div>}
    {piece && <div className="vna-bench-active-check">
      <h4>{piece.name} · {piece.label}</h4>
      <p className="vna-bench-hint">{kitHint(piece, chosenNumbers, view.torque, reversed)}</p>
      <p className="muted-text">Плоскость отсчёта: {kitPlane(piece, chosenNumbers)}</p>
      <KitPreview piece={piece} />
      {piece.latest_revision && <p className={piece.latest_revision.valid ? "num" : "tone-danger"}>
        Ревизия {piece.latest_revision.revision} от {clock(piece.latest_revision.created_at)} · {mhz(piece.latest_revision.f_min_hz)}–{mhz(piece.latest_revision.f_max_hz)} МГц,
        {" "}{formatNumber(piece.latest_revision.points, { digits: 0 })} т.{piece.latest_revision.max_residual !== null && piece.latest_revision.limit !== null
          ? ` · невязка середин ${num(piece.latest_revision.max_residual, 6)} ≤ ${num(piece.latest_revision.limit, 3)}` : ""}
        {piece.latest_revision.join_step != null && piece.latest_revision.join_limit != null
          ? ` · скачок на стыке 3000 МГц ${num(piece.latest_revision.join_step, 4)} ${piece.latest_revision.join_step <= piece.latest_revision.join_limit ? "≤" : ">"} ${num(piece.latest_revision.join_limit, 3)}` : ""}
        {piece.latest_revision.reason ? ` · ${piece.latest_revision.reason}` : ""}</p>}
      {canEdit && piece.can_save && <button type="button" className="secondary" disabled={busy || Boolean(session.command)}
        onClick={() => void act("kit-save", () => vnaBenchApi.kitSave(session.id, piece.id, session.version))}>Сохранить {piece.label}</button>}
    </div>}
    {view.kit.manifest && <p><a href={view.kit.manifest} download>Скачать манифест набора (поколение {view.kit.generation})</a></p>}
  </section>;
}
