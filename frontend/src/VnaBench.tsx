import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { ApiError, failureText, productionApi, rfInterfacesApi, vnaCaptureApi, type ProductionInstrument, type VnaAgent, type VswrTaskOverview } from "./api";
import { formatDay, formatMoment, formatNumber, glueUnits, toNumber } from "./format";
import { formatServerClock, viewerDay } from "./serverTime";
import { VswrChart } from "./VswrChart";
import { ArinstPartialChart } from "./vnaCapture";
import { CalibrationProgress, InstrumentCheckLine, TaskTiles, nextSerial, otkTarget } from "./VnaWizard";
import { VnaConfigurator, modeOf, type ConfigMode } from "./VnaConfigurator";
import { VnaMethodWindow } from "./VnaMethod";
import { printCoaxPassport } from "./coaxPassportPrint";
import { ViewSwitch, VnaScreensEditor, lossTitle, screenFor, useActiveScreens } from "./VnaScreensEditor";
import { PageWindow } from "./PageWindow";
import { vnaControlApi, type VnaBenchControl } from "./vnaControlApi";
import { RecentMeasures, ReplaceMenu, ReplaceTable, VnaStandChain } from "./VnaStand";
import { VnaStatusStrip } from "./VnaStatusStrip";
import { BenchFailure, STOP_LABEL, StopWindow } from "./VnaBenchFailure";
import { buildStandChain, deriveStandStatus } from "./vnaStandModel";
import { qualityApi, type PassportQueue } from "./qualityApi";
import { latestVerdict, verdictBig } from "./vswrLegacyBorder";
import { RemeasureReasonForm, isRemeasureRefusal } from "./RemeasureReason";
import { MonthlyCheck, WeeklyCheck } from "./VnaCheckWork";
import { benchItem, benchMainAction, benchSteps, benchTargetKey, calibrationDone, isCurveRun, kitDefaultFixtures, kitMainAction, linksKey, linksNamed, openCheck, sameObject, withLinks, workingCheck, type BenchChosen, type KitFixtures, type KitReversed } from "./vnaBenchWorkflow";
import {
  CALIBRATION_REFUSALS,
  arinstBenchApi,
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
  vnaBenchApi,
  type VnaBenchCheck,
  type VnaBenchCheckKind,
  type VnaBenchCheckPhase,
  type VnaBenchDue,
  type VnaBenchDevice,
  type VnaBenchFixture,
  type VnaBenchFixtureChoice,
  fixtureChain,
  MAX_FIXTURES_PER_SIDE,
  type VnaBenchIdent,
  type VnaBenchItem,
  type VnaBenchAdapter,
  type VnaBenchPlan,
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
  type VnaSameNumber,
} from "./vnaBenchApi";

/* «ОТК → ВАЦ — рабочее место» (план «ВАЦ только через ERP», S5; СТО ФРАК-002-2026 разд. 10–14). ВАЦ Planar S50180
   (СИ.002) управляется только отсюда, S2VNA — для просмотра графиков. Порядок сеанса: калибровка АКМ → сразу объект
   (СИ или КБ); доверительный тест и нагрузку после АКМ владелец отменил 26.11.2026 (их шаги — только у старого сеанса). Сеанс для СИ и проверок — на сетке
   «ОТК — переход»; для КБ — отдельный сеанс на полосе ЭТК задания. Каждый шаг говорит словами, что куда подключить. */

const POLL_MS = 2000;

const num = (value: number | null | undefined, digits = 2) =>
  value === null || value === undefined ? "—" : formatNumber(value, { digits, minDigits: digits });
/** КСВН: две-три цифры после запятой — 1,06 и 1,065 различимы у нормы 1,06. */
const vswr = (value: number | null | undefined) =>
  value === null || value === undefined ? "—" : formatNumber(value, { digits: 3, minDigits: 2 });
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
const CHECK_TITLES = { flex: "Шевеление кабелей", ...Object.fromEntries(CHECKS.map((check) => [check.kind, check.title])) } as Record<VnaBenchCheckKind, string>;

/** Что сделать руками на фазе проверки — словами владельца; ключи фаз задаёт сервер, незнакомая — его название. */
export function phaseHint(kind: VnaBenchCheckKind, phase: VnaBenchCheckPhase): string {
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
export function VnaBench({ canEdit, connection, otkSerial, close, onJournal }: {
  canEdit: boolean; connection?: (device: VnaBenchDevice) => ReactNode; otkSerial?: string;
  /** Карточка прибора отдаёт шапку рабочему месту (владелец 04.12.2026): «Журнал замеров» и «Закрыть» — в одной строке. */
  close?: () => void; onJournal?: () => void;
}) {
  const [state, setState] = useState<VnaBenchState | null>(null);
  const [error, setError] = useState("");
  const [loadError, setLoadError] = useState("");
  const [busy, setBusy] = useState("");
  const [panel, setPanel] = useState<Panel>(null);
  const [attempt, setAttempt] = useState(0);
  const [notice, setNotice] = useState("");
  const [menuError, setMenuError] = useState("");
  const [stopping, setStopping] = useState(false);
  // Сколько раз начинали фазу проверки: на кабелях теперь её мера — выбранное изделие с экрана снимается.
  const [checkSteps, setCheckSteps] = useState(0);
  const screens = useActiveScreens(state?.session?.status === "open" && state.session.owned !== false && canEdit);
  const stateRequest = useRef<Promise<VnaBenchState> | null>(null);
  const operationPending = useRef(false);
  const stateGeneration = useRef(0);

  useEffect(() => {
    let active = true;
    if (operationPending.current) return;
    const stamp = stateGeneration.current;
    const request = stateRequest.current ?? vnaBenchApi.state();
    stateRequest.current = request;
    request.then((next) => { if (active && stamp === stateGeneration.current) { setState(next); setLoadError(""); } })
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

  const refusalOf = (reason: unknown): string => {
    if (reason instanceof ApiError && reason.status === 409) setAttempt((value) => value + 1);
    const detail = reason instanceof ApiError ? reason.detail as { code?: unknown; message?: unknown } | undefined : undefined;
    return (detail && typeof detail.code === "string"
      ? refusalText({ code: detail.code, message: typeof detail.message === "string" ? detail.message : "" })
      : failureText(reason, "")) || REFUSAL_FALLBACK;
  };
  const act: Act = async (key, operation) => {
    if (operationPending.current) return false;
    operationPending.current = true;
    stateGeneration.current += 1;
    stateRequest.current = null;
    setBusy(key); setError("");
    try {
      setState(await operation());
      setLoadError("");
    } catch (reason) {
      setError(refusalOf(reason));
      setAttempt((value) => value + 1);
    } finally {
      operationPending.current = false;
      setBusy("");
    }
    return true;
  };
  /** «Показать на ВАЦ»: отказ возвращается строкой — его показывает тот, кто вызвал (окно экрана, строка вида). */
  const showScreen = async (screenId: string): Promise<string> => {
    const open = state?.session?.status === "open" ? state.session : null;
    if (!open) return "Сеанс не открыт — сначала откройте сеанс";
    if (operationPending.current) return "Дождитесь окончания предыдущего действия и нажмите ещё раз";
    operationPending.current = true;
    stateGeneration.current += 1;
    stateRequest.current = null;
    setBusy("show-screen");
    try {
      setState(await vnaBenchApi.showScreen(open.id, open.version, screenId));
      return "";
    } catch (reason) {
      return refusalOf(reason);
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
  /** Открыть сеанс (для КБ — на полосе ЭТК задания); открытый сеанс сначала закрывается. */
  const open = (input?: VnaBenchSessionInput) => act(input?.assembly ? "open-kb" : input?.characterization ? "open-kit" : "open", async () => {
    if (session) await vnaBenchApi.close(session.id, session.version);
    return vnaBenchApi.startSession(input ?? {});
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
    {error && <div className="error-banner" role="alert">{error}</div>}
    {loadError && <div className="warning-inline" role="status">{loadError} Показано последнее известное состояние.</div>}
  </>;
  // Остановка закрывает сеанс, а с ним и калибровку — подтверждение одно на все кнопки (22.12.2026).
  const abortCommand = () => setStopping(true);
  const stopSession = () => {
    setStopping(false);
    if (session) void act("abort", () => vnaBenchApi.abort(session.id, session.version, session.failure !== undefined && state.calibration.valid));
  };
  const releaseUnrestored = () => {
    if (session && window.confirm("Закрыть сеанс без восстановления? Настройки оператора на S2VNA не вернутся — проверьте их на приборе вручную. "
      + `Если агент ответит, что прежняя операция могла продолжиться, — перезапустите S2VNA, нажмите «${STOP_LABEL}», `
      + "и только если возврат настроек снова не пройдёт — «Закрыть без восстановления». Действие записывается в журнал."))
      void act("release-unrestored", () => vnaBenchApi.releaseUnrestored(session.id, session.version));
  };
  const stuck = session?.state === "recovery_required" && !session.command;
  // Идёт замер изделия: строка действия держит «Прервать», полоса «Выполняется…» не дублирует строку состояния (VNA-T1b).
  const measuring = Boolean(session?.items.some((entry) => entry.connections.some((connection) => connection.status === "running")));
  const closeSession = () => {
    if (session && window.confirm("Закрыть сеанс? Калибровка и шаги текущего сеанса будут сброшены."))
      void act("close", () => vnaBenchApi.close(session.id, session.version));
  };
  /** Редкая проверка из «···»: её сохранённый экран — на ВАЦ (нагрузка на портах, шевеление кабелей). */
  const rare = (purpose: "load" | "flex") => {
    const screen = screenFor(screens, purpose);
    if (!screen) return;
    void showScreen(screen.id).then(setMenuError);
  };
  const head = <BenchHead state={state} session={session} close={close} onJournal={onJournal}
    menu={<>
      <button type="button" onClick={() => setPanel("method")}>Методика проверки</button>
      {session && canAct && <button type="button" onClick={() => setPanel("screens")}>Настроить экраны ВАЦ</button>}
      {session && canAct && <button type="button" onClick={() => setPanel("checks")}>Проверки ВАЦ (неделя, месяц)</button>}
      {session && canAct && screenFor(screens, "load") && <button type="button" disabled={Boolean(busy) || Boolean(session.command) || !state.calibration.valid}
        onClick={() => rare("load")}>Проверка калибровки (нагрузка)</button>}
      {session && canAct && screenFor(screens, "flex") && <button type="button" disabled={Boolean(busy) || Boolean(session.command) || !state.calibration.valid}
        onClick={() => rare("flex")}>Проверка кабелей (шевеление)</button>}
      <button type="button" onClick={() => setPanel("info")}>Справка: подключение и прибор</button>
      {session && canRecover && (session.command ? session.state !== "aborting" : stuck && session.can_retry) && <button type="button" className="danger-text"
        disabled={Boolean(busy)} onClick={abortCommand}>{STOP_LABEL}</button>}
      {stuck && session?.can_retry && canEdit && session.can_release_unrestored && <button type="button" className="danger-text" disabled={Boolean(busy)}
        onClick={releaseUnrestored}>Закрыть без восстановления</button>}
      {session && canAct && <><hr /><button type="button" className="danger-text" disabled={Boolean(busy) || Boolean(session.command)} onClick={closeSession}>Закрыть сеанс</button></>}
    </>} />;
  return <section className="vna-bench" aria-label="ВАЦ — рабочее место">
    <ObjectPanel linkedNumber={otkSerial} state={state} session={session} calibrationValid={state.calibration.valid} canEdit={canAct}
      busy={Boolean(busy) || commandBusy} blockedStart={notReady} act={act} open={open}
      freshReadings={!loadError && state.device.agent_online && state.device.vna_online !== false}
      view={session && canAct && state.calibration.valid ? (assembly: boolean) => <ViewSwitch session={session} screens={screens} assembly={assembly}
        disabled={Boolean(busy) || Boolean(session.command)} show={showScreen} /> : undefined}
      loadError={loadError}
      openChecks={session && canAct ? () => setPanel("checks") : undefined} checkSteps={checkSteps}
      abort={session?.command && canRecover && session.state !== "aborting" ? abortCommand : undefined} abortBusy={Boolean(busy)}
      visible header={(strip, chosen, restoreLinks) => <>
    {head}
    {strip}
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
          if (window.confirm("Сеанс будет закрыт без возврата настроек прибора. Настройки вернутся автоматически, когда ВАЦ снова "
            + "подключат; до этого новый сеанс на этом приборе не откроется."))
            void act("close-without-vna", () => vnaBenchApi.closeWithoutVna(session.id, session.version));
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
          if (window.confirm("Снять блокировку без возврата настроек? Настройки оператора на S2VNA не вернутся — проверьте их на "
            + "приборе вручную. Действие записывается в журнал."))
            void act("waive-restore", () => vnaBenchApi.waiveRestore(fence.session_id, fence.version));
        }}>{busy === "waive-restore"
          ? "Снимаем блокировку…" : "Резервная копия настроек утеряна — снять блокировку (проверьте настройки ВАЦ вручную)"}</button>}
    </div>}
    {session && <BenchFailure session={session} chosen={chosen} canRecover={canRecover} busy={Boolean(busy)} busyKey={busy} onStop={abortCommand}
      onRetry={(said) => void act("retry", () => vnaBenchApi.retry(session.id, session.version, said))} onRestoreLinks={restoreLinks}
      onReleaseUnrestored={canEdit && session.can_release_unrestored ? releaseUnrestored : null} />}
    {session?.screen_note && <p className="machine-muted">{session.screen_note}</p>}
    </>} />
    {stopping && session && <StopWindow session={session} calibration={state.calibration} busy={Boolean(busy)} onConfirm={stopSession} close={() => setStopping(false)} />}
    {panel === "checks" && session && <PageWindow label="Проверки ВАЦ" close={closePanel} size="table">
      <div className="panel vna-window vna-bench vna-checks-window">
        <div className="vna-window-head"><h2>Проверки ВАЦ</h2>
          <button type="button" className="secondary small" onClick={closePanel}>Закрыть</button></div>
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
  </section>;
}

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

/** Шапка рабочего места одной строкой (владелец 04.12.2026): прибор и сеанс слева, справа «Журнал замеров», «···» (всё
 *  редкое) и «Закрыть». «Пора проверить ВАЦ» и прогрев — в строке состояния под шапкой (VNA-T1b). */
function BenchHead({ state, session, close, onJournal, menu }: {
  state: VnaBenchState; session: VnaBenchSession | null; close?: () => void; onJournal?: () => void; menu: ReactNode;
}) {
  const { device, calibration } = state;
  const line = ["рабочее место ОТК", session ? `сеанс ${session.operator ?? "—"}, с ${clock(session.started_at)}` : "сеанс не открыт",
    session && calibration.valid && calibration.valid_until ? `калибровка до ${clock(calibration.valid_until)}` : ""].filter(Boolean).join(" · ");
  const closeMenu = (event: React.MouseEvent<HTMLDivElement>) => {
    if ((event.target as HTMLElement).closest("button")) (event.currentTarget.closest("details") as HTMLDetailsElement | null)?.removeAttribute("open");
  };
  return <div className="vna-head">
    <div className="vna-head-title">
      <h2>ВАЦ {device.instrument_number} · {device.model}</h2>
      <span className="machine-muted">{line}</span>
    </div>
    <div className="vna-head-actions">
      {onJournal && <button type="button" className="secondary" onClick={onJournal}>Журнал замеров</button>}
      <details className="vna-more">
        <summary aria-label="Ещё" title="Ещё">···</summary>
        <div className="vna-more-menu" role="group" aria-label="Ещё" onClick={closeMenu}>{menu}</div>
      </details>
      {close && <button type="button" className="secondary" onClick={close}>Закрыть</button>}
    </div>
  </div>;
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

function PlanDetails({ plan }: { plan: VnaBenchPlan }) {
  return <dl className="vna-bench-plan">
    <div><dt>Экран</dt><dd>{plan.screen_name || "—"}</dd></div>
    <div><dt>Полоса</dt><dd className="num">{bandMhz(plan.band_mhz[0], plan.band_mhz[1])}</dd></div>
    <div><dt>Точек</dt><dd className="num">{formatNumber(plan.points, { digits: 0 })}</dd></div>
    <div><dt>ПЧ</dt><dd className="num">{ifbwText(plan.ifbw_hz)}</dd></div>
    <div><dt>Мощность</dt><dd className="num">{formatNumber(plan.power_dbm, { digits: 1 })} дБм</dd></div>
    <div className="wide"><dt>Графики</dt><dd>{plan.traces.map((trace) => glueUnits(`${planTraceTitle(trace.label)} (${trace.scale})`)).join(" · ") || "—"}</dd></div>
  </dl>;
}

/** Оснастка — карточки СИ со своим файлом .s2p (СТО 12.2: без своего файла замер с оснасткой не выполняют). */
const fixtureSummary = (target: Extract<VnaBenchTarget, { kind: "instrument" }>) => {
  const count = fixtureChain(target.left).length + fixtureChain(target.right).length;
  const chain = count ? `оснастка: ${count}` : "напрямую";
  return target.pair_with ? `${chain}, парный переход` : chain;
};
const isFixture = (instrument: ProductionInstrument, exclude: string) => instrument.id !== exclude
  && instrument.files.some((file) => /\.s2p$/i.test(file.file_name));

function FixtureChain({ side, options, value, onChange, disabled }: {
  side: "left" | "right"; options: ProductionInstrument[]; value: VnaBenchFixture[];
  onChange: (value: VnaBenchFixture[] | null) => void; disabled: boolean;
}) {
  // «+ переход» открывает пустую строку; в план она попадает, только когда в ней выбран переход.
  const [adding, setAdding] = useState(false);
  const heading = side === "left" ? "Порт 1 → изделие" : "Порт 2 → изделие";
  const label = `Оснастка ${side === "left" ? "слева" : "справа"}`;
  // Как при замере перехода: сторона 1 — к порту 1, сторона 2 — к порту 2. Отметка разворачивает его и называет сторону,
  // которая тогда у ВАЦ: на порту 2 это сторона 1.
  const turned = `сторона ${cableSide(side === "left" ? 1 : 2, true)} к ВАЦ`;
  const taken = new Set(value.map((fixture) => fixture.instrument_id));
  const commit = (next: VnaBenchFixture[]) => onChange(next.length ? next : null);
  const change = (index: number, patch: Partial<VnaBenchFixture>) => commit(value.map((fixture, at) => at === index ? { ...fixture, ...patch } : fixture));
  const optionsFor = (own: string) => options.filter((fixture) => fixture.id === own || !taken.has(fixture.id));
  const showEmpty = value.length === 0 || adding;
  const optionList = (own: string) => optionsFor(own).map((item) => <option key={item.id} value={item.id}>{item.inventory_number} · {item.name}</option>);
  return <div className="vna-bench-fixture-chain" role="group" aria-label={heading}>
    <span className="vna-bench-side-title">{heading}</span>
    {value.map((fixture, index) => <div className="vna-bench-fixture" key={fixture.instrument_id}>
      <label>{index + 1}) {label}
        <select name={`vna-fixture-${side}-${index + 1}`} value={fixture.instrument_id} disabled={disabled}
          onChange={(event) => change(index, { instrument_id: event.target.value })}>
          {optionList(fixture.instrument_id)}
        </select>
      </label>
      <label className="vna-bench-check"><input type="checkbox" name={`vna-fixture-${side}-${index + 1}-reversed`} checked={fixture.reversed} disabled={disabled}
        onChange={(event) => change(index, { reversed: event.target.checked })} /> {turned}</label>
      <button type="button" className="secondary small" disabled={disabled} aria-label={`Убрать оснастку ${index + 1} ${side === "left" ? "слева" : "справа"}`}
        onClick={() => commit(value.filter((_, at) => at !== index))}>×</button>
    </div>)}
    {showEmpty && <div className="vna-bench-fixture">
      <label>{value.length > 0 ? `${value.length + 1}) ` : ""}{label} (к {value.length > 0 ? "изделию" : `порту ${side === "left" ? 1 : 2}`})
        <select name={`vna-fixture-${side}-new`} value="" disabled={disabled}
          onChange={(event) => { if (!event.target.value) return; setAdding(false); commit([...value, { instrument_id: event.target.value, reversed: false }]); }}>
          <option value="">{value.length > 0 ? "выберите переход" : "нет — напрямую"}</option>
          {optionList("")}
        </select>
      </label>
      {adding && value.length > 0 && <button type="button" className="secondary small" aria-label="Не добавлять переход" disabled={disabled} onClick={() => setAdding(false)}>×</button>}
    </div>}
    {!showEmpty && value.length < MAX_FIXTURES_PER_SIDE && <button type="button" className="link-button" disabled={disabled} onClick={() => setAdding(true)}>+ переход</button>}
  </div>;
}


/** Норма объекта одной строкой (один раз на экране): «норма КСВН ≤ 1,298, 1–4 000 МГц (IEC 61169-8)». */
function ObjectPanel({ linkedNumber, state, session, calibrationValid, canEdit, busy, blockedStart, act, open, header, visible, freshReadings, view, loadError,
  openChecks, checkSteps = 0, abort, abortBusy = false }: {
  linkedNumber?: string; state: VnaBenchState; visible: boolean; loadError?: string;
  /** Шапка над рабочим местом: полоса состояния и что выбрано на экране — полоса неудачи сверяет с потерянным и может вернуть его
   *  переходы на схему. */
  header: (strip: ReactNode, chosen: BenchChosen, restoreLinks: () => void) => ReactNode;
  /** «Пора проверить ВАЦ — проверить» в строке состояния. */
  openChecks?: () => void; checkSteps?: number;
  /** «Прервать» идущий замер — в строке действия (VNA-T1b), без второй серой полосы; abortBusy — идёт другое действие окна. */
  abort?: () => void; abortBusy?: boolean;
  freshReadings: boolean;
  session: VnaBenchSession | null; calibrationValid: boolean; canEdit: boolean; busy: boolean; blockedStart: boolean; act: Act;
  open: (input?: VnaBenchSessionInput) => Promise<unknown>;
  /** «Вид на ВАЦ» в строке действия: три кнопки; assembly — экран сборки вместо экрана перехода. */
  view?: (assembly: boolean) => ReactNode;
}) {
  const [query, setQuery] = useState("");
  const [candidates, setCandidates] = useState<VnaBenchTarget[] | null>(null);
  // Страницу открыли заново: на неудачном шаге на экране потерянное, с его переходами; на фазе проверки на кабелях её мера.
  const [target, setTarget] = useState<VnaBenchTarget | null>(() => session?.failure?.target
    ?? (session?.failure?.check_id || openCheck(session)?.status === "running" ? null : session?.items.at(-1)?.target ?? null));
  const [plan, setPlan] = useState<VnaBenchPlan | null>(null);
  // The session the plan was made for: right after a reopen the old plan still says «another calibration».
  const [planSession, setPlanSession] = useState<string | null>(null);
  // Прочитанный план, экран которого на ВАЦ ещё не отправлен: прибор был занят.
  const [planned, setPlanned] = useState<{ target: VnaBenchTarget; request: number } | null>(null);
  const [error, setError] = useState("");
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
  const [kitReversed, setKitReversed] = useState<KitReversed>([false, false]);
  const [choice, setChoice] = useState<ConfigMode | null>(() => linkedNumber ? "otk"
    : session?.items.at(-1) ? modeOf(session.items.at(-1)!.target) : null);
  const [passportError, setPassportError] = useState("");
  // «Заводской №» своей сборки для следующего замера (владелец 17.12.2026): как набран; после перезагрузки — номер последней.
  const [adhocNumber, setAdhocNumber] = useState(() => {
    const last = session?.failure?.target ?? session?.items.at(-1)?.target;
    return last?.kind === "adhoc" ? last.factory_number ?? "" : "";
  });
  // Причина подтверждения «Годно» через переход без подтверждённых данных (СТО ФРАК-002) — пишется в замер и журнал.
  const [confirmReason, setConfirmReason] = useState("");
  // «Измерить заново» (СТО ФРАК-002 п. 12.4.1, 0258): причина контролёра — до развёртки; форма открыта ссылкой «Перемерить».
  const [remeasureReason, setRemeasureReason] = useState("");
  const [remeasureAsked, setRemeasureAsked] = useState(false);
  const [overview, setOverview] = useState<VswrTaskOverview | null>(null);
  // Подбор переходов СИ по разъёмам: что подставлено само и что ещё подходит (для «заменить ▾»), по СИ.
  const [suggested, setSuggested] = useState<{ instrumentId: string; ids: Set<string>; choices: Record<"left" | "right", VnaBenchFixtureChoice[]> } | null>(null);
  const scanRef = useRef<HTMLInputElement>(null);
  // Переходы, которые человек поставил на схеме после потери шага, — по изделиям: повторный скан того же номера их не меняет.
  const ownLinks = useRef(new Map<string, VnaBenchTarget>());
  const show = (next: VnaBenchTarget) => { setTarget(next); return loadPlan(next); };
  /** «Вернуть переходы потерянного шага». */
  function restoreLinks() {
    const lost = session?.failure?.target;
    if (!lost || !target) return;
    ownLinks.current.delete(benchTargetKey(lost));
    void show(withLinks(target, lost));
  }
  // Только последний запрос плана: ответ на устаревший (сменили оснастку, объект, сеанс) отбрасывается.
  const planRequest = useRef(0);
  const sessionId = session?.id ?? null;
  const stepsDone = session ? calibrationDone(session) : false;
  const ready = stepsDone && calibrationValid;

  /** Экран выбранного говорит серверу и что на кабелях. Потерянное изделие без его переходов (список замеров их не знает) — не другое
   *  подключение: такой запрос не уходит. Другое — если так решил человек на схеме («Вернуть автоподбор»). */
  const previewable = (now: VnaBenchSession, next: VnaBenchTarget) => {
    const lost = now.failure?.target;
    const unknown = lost && sameObject(numbered(next), lost) && !linksNamed(next) && linksKey(next) !== linksKey(lost);
    return now.owned !== false && (!unknown || ownLinks.current.has(benchTargetKey(next)));
  };
  const live = useRef({ session, busy });
  live.current = { session, busy };

  async function loadPlan(next: VnaBenchTarget) {
    if (!sessionId || (next.kind === "instrument" && next.kit)) return;   // a kit has no adapter plan
    const request = ++planRequest.current;
    setPlan(null); setPlanned(null); setError("");
    try {
      const result = await vnaBenchApi.plan(sessionId, next);
      if (request !== planRequest.current) return;
      const suggestion = result.fixture_suggestion;
      if (next.kind === "instrument" && suggestion) {
        setSuggested((current) => ({ instrumentId: next.instrument_id, choices: suggestion.choices,
          ids: current?.instrumentId === next.instrument_id ? current.ids : new Set() }));
        // Оператор цепочку не выбирал (поля нет вовсе) и замера этого СИ в сеансе нет: план сам подставляет переходы
        // по разъёмам (владелец 04.12.2026) — оператор видит их в цепочке и может заменить.
        if (next.left === undefined && next.right === undefined && !next.pair_with && !benchItem(session, next)
          && (suggestion.left.length || suggestion.right.length)) {
          const picked = { ...next, left: suggestion.left.length ? suggestion.left : null, right: suggestion.right.length ? suggestion.right : null };
          setSuggested({ instrumentId: next.instrument_id, choices: suggestion.choices,
            ids: new Set([...suggestion.left, ...suggestion.right].map((fixture) => fixture.instrument_id)) });
          setTarget(picked);
          await loadPlan(picked);
          return;
        }
      }
      setPlan(result); setPlanSession(sessionId);
      // Экран объекта — сразу на ВАЦ, до «Измерить»: при подключении на непрерывной развёртке видны его линии нормы. Сервер узнаёт из
      // этого и что теперь на кабелях (потерянное изделие с них снято), поэтому запрос уходит и с отказом плана; прибор занят — когда
      // освободится (проверка #1623).
      const { session: now, busy: occupied } = live.current;   // план считался, а сеанс за это время ушёл вперёд
      const later = () => { if (request === planRequest.current) setPlanned({ target: next, request }); };
      if (ready && canEdit && !occupied && now?.id === sessionId && previewable(now, next)) {
        void act("preview", () => vnaBenchApi.preview(now.id, now.version, next)).then((sent) => { if (!sent) later(); });
      } else later();
    } catch (reason) {
      if (request === planRequest.current) setError(failureText(reason, "Не удалось составить план замера"));
    }
  }

  async function pick(next: VnaBenchTarget | null, autoOpen = false) {
    setFmaxText(""); setFmaxError("");
    // Скан и список знают только номер. Вернулись к потерянному — с переходами, которые человек поставил для него на схеме, а не
    // ставил — с теми, через которые его снимали: «Повторить» поправит развёртку их файлами.
    const lost = session?.failure?.target;
    if (next && lost && !linksNamed(next) && sameObject(numbered(next), lost)) next = withLinks(next, ownLinks.current.get(benchTargetKey(lost)) ?? lost);
    // Причина «Измерить заново» живёт, пока объект тот же (обновление состояния, отказ сервера); другой объект — с чистого листа.
    if (!next || !target || benchTargetKey(next) !== benchTargetKey(target)) { setRemeasureAsked(false); setRemeasureReason(""); }
    if (!next) { planRequest.current += 1; setTarget(null); setPlan(null); setPlanned(null); return; }
    setTarget(next); setChoice(next.kind === "instrument" && next.kit ? "si" : modeOf(next));
    if (autoOpen && !session && canEdit && !busy && !blockedStart) await open(sessionInput(next));
    else await loadPlan(next);
  }

  // Сеанс сменился (открыт заново на нужной сетке) — план пересчитывается по новой калибровке.
  useEffect(() => { if (target) void loadPlan(target); }, [sessionId]);
  useEffect(() => { if (checkSteps) void pick(null); }, [checkSteps]);
  // Развёртка потерялась, а на экране её изделие без переходов: страницу открыли, пока она шла, и список замеров их не назвал.
  const lostStep = session?.failure?.target ? `${session.id}:${session.version}` : "";
  useEffect(() => {
    const lost = session?.failure?.target;
    if (!lost || !target || linksNamed(target) || !sameObject(numbered(target), lost) || linksKey(target) === linksKey(lost)) return;
    void show(withLinks(target, lost));
  }, [lostStep]);
  // Отложенный экран выбранного — прибор был занят. После `lostStep`: он мог только что начать план заново, с переходами потерянного.
  useEffect(() => {
    if (!planned || planned.request !== planRequest.current || !session || planSession !== session.id || !ready || !canEdit || busy
      || !previewable(session, planned.target)) return;
    setPlanned(null);
    void act("preview", () => vnaBenchApi.preview(session.id, session.version, planned.target));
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
    planRequest.current += 1;
    setLooking(true); setError(""); setCandidates(null); setTarget(null); setPlan(null); setPlanned(null); setMissing(linked ? text : "");
    try {
      const result = await vnaBenchApi.resolve(text);
      setCandidates(result.candidates);
      // Ссылка из ОТК только выбирает изделие: сеанс (F5, закладка) открывает «Открыть сеанс» оператора.
      if (result.candidates.length === 1) await pick(result.candidates[0]);
    } catch (reason) {
      setError(failureText(reason, "Объект не найден"));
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

  /** Оснастка или верхняя частота изменились — тот же объект, новый план. */
  function retarget(change: Partial<{ left: VnaBenchFixture[] | null; right: VnaBenchFixture[] | null; fmax_ghz: number | null; pair_with: string | null }>) {
    if (!target) return;
    const next = { ...target, ...change } as VnaBenchTarget;
    if (next.kind === "instrument" && !next.pair_with) delete next.pair_with;  // без пары поля нет — обычный замер
    if (next.kind === "instrument") for (const side of ["left", "right"] as const) {
      if (next[side] !== undefined) next[side] = fixtureChain(next[side]).length ? fixtureChain(next[side]) : null;  // сервер получает список или null
    }
    if (change.left !== undefined || change.right !== undefined) ownLinks.current.set(benchTargetKey(next), next);
    void show(next);
  }

  /** «заменить ▾» в цепочке СИ: переход этой стороны — выбранный оператором (подбор с этой стороны снимается). */
  function replaceSide(side: "left" | "right", value: VnaBenchFixture[] | null) {
    if (target?.kind !== "instrument") return;
    const other = side === "left" ? "right" : "left";
    setSuggested((current) => current && { ...current, ids: new Set([...current.ids].filter((id) =>
      fixtureChain(target[other]).some((fixture) => fixture.instrument_id === id))) });
    retarget({ [side]: value });
  }

  /** Переходы на кабелях портов — на весь сеанс; план объекта пересчитывается с ними. */
  async function setPorts(ports: { port1?: string | null; port2?: string | null }) {
    if (!session || !canEdit) return;
    await act("ports", () => vnaBenchApi.ports(session.id, session.version, ports));
    if (target) await loadPlan(target);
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

  const item = benchItem(session, target);
  /** Своя сборка уходит на замер с заводским № из строки «Что меряем» (пусто — без номера). */
  const numbered = (next: VnaBenchTarget): VnaBenchTarget => next.kind === "adhoc"
    ? { ...next, factory_number: adhocNumber.trim() || null } : next;
  /** Ручная цепочка (владелец 17.12.2026): предупреждения — износ прецизионного перехода, переход без поправки —
   *  человек подтверждает перед замером; отказ — null. */
  function confirmed(next: VnaBenchTarget): VnaBenchTarget | null {
    // Ручная цепочка без её плана (план ещё считается): ждём — иначе предупреждения не спросить (ревью #1480).
    if (next.kind === "adhoc" && (next.chain1 != null || next.chain2 != null) && !plan?.chain?.manual) return null;
    const warnings = next.kind === "adhoc" && plan?.chain?.manual ? plan.chain.warnings : [];
    if (!warnings.length) return next;
    return window.confirm(`${warnings.join(". ")}. Подключить всё равно?`) ? { ...next, chain_confirmed: true } as VnaBenchTarget : null;
  }
  /** «Сменить» / «Исключить» / «Добавить переход» / «Вернуть автоподбор»: новая цепочка — новый план сразу. */
  function setChain(lists: [string[], string[]] | null) {
    if (target?.kind !== "adhoc") return;
    const next = { ...target };
    delete next.chain_confirmed;
    if (lists) { next.chain1 = lists[0]; next.chain2 = lists[1]; } else { delete next.chain1; delete next.chain2; }
    ownLinks.current.set(benchTargetKey(next), next);
    void show(next);
  }
  // Замер объекта идёт (не окончательный и не отказ) — выбор, цепочку и частоту не меняют.
  const inProgress = item !== null && !itemDone(item);
  const wrongCalibration = plan?.refusal?.code === "other_calibration" && planSession === sessionId;
  const kitView = session?.characterization ?? null;
  const kitTarget = target?.kind === "instrument" && target.kit ? target : null;
  // «Характеристика мер»: отсканирован набор SMA-MF06 или открыт его сеанс (другой объект ведёт в обычный замер).
  const kitMode = Boolean(kitTarget) || (Boolean(kitView) && !target);
  const kitSession = Boolean(kitView) && (!kitTarget || kitView?.kit.id === kitTarget.instrument_id);
  const fixturesInUse = kitDefaultFixtures(kitView, kitFixtures);
  const suggestedGhz = plan && !plan.refusal ? plan.band_mhz[1] / 1000 : null;
  const action = !kitMode ? benchMainAction(state, target, plan) : kitSession ? kitMainAction(state, kitSelected, fixturesInUse, kitReversed)
    : { kind: "open" as const, label: "Открыть сеанс «Характеристика мер»" };
  const calibrationAction = action.kind === "step" && action.step === "calibration";
  const chainPending = target?.kind === "adhoc" && (target.chain1 != null || target.chain2 != null) && !plan?.chain?.manual;
  // Осталась только остановка (полоса вверху): сервер откажет любому действию — кнопка говорит это сама.
  const stopOnly = session?.state === "recovery_required" && !session.command && !session.can_retry;
  const gateReason = stopOnly ? "Сначала прервите сеанс — кнопка вверху окна" : blockedStart ? state.device.refusal ? refusalText(state.device.refusal)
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
    if (!canEdit || busy || actionReason) return;
    if (action.kind === "open") { await open(session ? reopenInput() : sessionInput(target)); return; }
    if (!session) return;
    if (action.kind === "kit-capture" && action.capture) {
      const capture = action.capture;
      await act("kit-capture", () => vnaBenchApi.kitCapture(session.id, session.version, capture));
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
      const sent = confirmed(numbered(target));
      if (!sent) return;
      await act("measure", async () => {
      try { return await vnaBenchApi.measure(session.id, session.version, sent); }
      catch (reason) { if (isRemeasureRefusal(reason)) setRemeasureAsked(true); throw reason; }
      });
    }
    else if (action.kind === "connection" && item) await act("connection", () => vnaBenchApi.nextConnection(session.id, item.id, item.version));
    else if (action.kind === "record" && item) await act("record", () => vnaBenchApi.record(session.id, item.id, item.version));
  }

  // Сеанс ещё не откалиброван, а выбранному объекту нужна другая сетка: сеанс сам переоткрывается под объект — терять
  // нечего (владелец 02.12.2026: «калибровка — под то, что меряем»). После калибровки — только по кнопке.
  const reopened = useRef("");
  const chosenKey = target ? targetKey(target) : "";
  useEffect(() => { if (reopened.current && reopened.current !== chosenKey) reopened.current = ""; }, [chosenKey]);
  useEffect(() => {
    if (!wrongCalibration || !session || !target || stepsDone || session.items.length || session.command || !canEdit || busy
      || blockedStart || session.owned === false) return;
    // Once per object: the effect may still see the old plan right after the new session arrived.
    const key = targetKey(target);
    if (reopened.current === key) return;
    reopened.current = key;
    void open(reopenInput());
    // Runs when the plan for the chosen object says «another calibration».
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wrongCalibration, sessionId, plan]);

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
    if (!window.confirm(`${word}? ${verdict?.code === "not_assessed" ? "Норма КСВН не определена" : "Перемер тоже на границе допуска"} — решение запишется в замеры изделия от вашего имени.`)) return;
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
    : confirmationNeeded ? "Требует подтверждения контролёра: паспорт и приёмка — после подтверждения с причиной."
    : decisionNeeded ? (verdict?.code === "not_assessed" ? "Норма КСВН не определена — решите: годен или брак." : "Перемер тоже на границе допуска — решите: принять или брак.")
      : item && verdict?.code === "border" && !verdict.final ? (connectionPrompt(item) ?? "Перемерьте: отключите изделие, поверните разъём на 120° и подключите снова.")
        : null;
  const profile = session?.profile ?? null;
  const gridText = profile ? `${bandMhz(profile.start_mhz, profile.stop_mhz)} · ${formatNumber(profile.points)} точек · ${dbm(profile.power_dbm)}` : "";

  /** Почему главная кнопка такая — одной строкой рядом с ней (владелец 02.12.2026). */
  function why(): ReactNode {
    if (!session) {
      return <><span>{target ? (target.kind === "assembly" ? "Калибровка пойдёт на полосе ЭТК этого КБ." : "Изделие выбрано.")
        : "Сеанс закрепит ВАЦ за вами."}</span>
        <span className="machine-muted">Потом — что меряем и калибровка АКМ.</span></>;
    }
    if (action.kind === "open") {
      return <><strong>{refusalText(plan?.refusal)}</strong>
        <span className="machine-muted">Сеанс откроется заново {plan?.grid_step_mhz ? `на сетке с шагом не крупнее ${formatNumber(plan.grid_step_mhz, { digits: 2 })} МГц`
          : "под этот объект"} — затем калибровка АКМ.</span></>;
    }
    if (calibrationAction || calibrating) {
      return <><strong>{calibrating ? "Идёт калибровка АКМ." : calibrationProblem || `Калибровки ещё нет — сеанс открыт в ${clock(session.started_at)}.`}</strong>
        <span className="machine-muted">{gridText ? `Сетка ${gridText}. ` : ""}{STEP_HINTS.calibration}</span></>;
    }
    if (running) return <strong>{hint}</strong>;
    if (target && plan && !plan.refusal && !verdict?.final) {
      return <>{plan.connection_hint && <strong>{plan.connection_hint}</strong>}
        <span className="machine-muted">Калибровка {clock(state.calibration.calibrated_at)} покрывает {bandMhz(plan.band_mhz[0], plan.band_mhz[1])}
          {state.calibration.valid_until ? ` · действует до ${clock(state.calibration.valid_until)}` : ""}.</span></>;
    }
    return null;
  }
  const allMeasured = overview && target?.kind === "assembly" && overview.task.id === target.task_id
    && overview.serials.filter((serial) => serial.in_sample !== false).every((serial) => serial.latest && !serial.vswr_gap);
  function primary(): ReactNode {
    if (!canEdit) return <p className="muted-text">Управлять ВАЦ может сотрудник ОТК с правом правки.</p>;
    if (confirmationNeeded) return <form className="vna-confirm" onSubmit={(event) => { event.preventDefault(); void confirmPass(); }}>
      <label>Причина подтверждения
        <input name="confirm-reason" value={confirmReason} maxLength={500} autoComplete="off" required
          placeholder="Например: переход проверен по паспорту поставщика" onChange={(event) => setConfirmReason(event.target.value)} />
      </label>
      <button type="submit" className="primary vna-big" disabled={busy || !confirmReason.trim()}>Подтвердить годность</button>
    </form>;
    if (decisionNeeded) return <>
      <button type="button" className="primary vna-big" disabled={busy} onClick={() => void decide("accept")}>{verdict?.code === "not_assessed" ? "Годен" : "Принять"}</button>
      <button type="button" className="secondary vna-big" disabled={busy} onClick={() => void decide("reject")}>Брак</button>
    </>;
    // Повторный замер КБ, у изделия которой замер уже записан (СТО ФРАК-002 п. 12.4.1): сначала причина.
    // Повторный замер (СТО ФРАК-002 п. 12.4.1): КБ с записанным замером — сразу форма причины; после отказа сервера
    // `remeasure_reason` (объект уже измерен в сеансе, замер из другого сеанса) — тоже, с сохранённым текстом.
    if (!finalShown && (remeasureAsked || kbOnRecord())) return remeasureForm();
    if (finalShown) return null;
    // Пока не выбрано, что меряем, кнопки «Измерить» нет: причина — строкой рядом (рендер владельца 21.12.2026).
    if (!target && action.kind === "measure") return null;
    return <button type="button" className="primary vna-big" disabled={action.kind !== "check" && (Boolean(actionReason) || action.kind === "wait")}
      aria-describedby={actionReason ? "vna-action-reason" : undefined} onClick={() => void execute()}>{action.label}</button>;
  }
  const remeasure = canEdit && session && plan && !plan.refusal && target ? () => setRemeasureAsked(true) : null;
  /** «Измерить заново» с причиной контролёра (СТО ФРАК-002 п. 12.4.1, 0258): из поля итога («Перемерить») или вместо
   *  «Измерить», если у изделия КБ замер уже записан. */
  /** КБ, у изделия которой замер уже записан: «Измерить» — это повторное измерение. */
  const kbOnRecord = () => action.kind === "measure" && target?.kind === "assembly" && Boolean(serialLatest) && !item;
  function remeasureForm(): ReactNode {
    return <RemeasureReasonForm reason={remeasureReason} onReason={setRemeasureReason} busy={Boolean(busy)} disabled={blockedStart}
      onSubmit={() => void remeasureWithReason()} onCancel={() => {
        const keep = remeasureAsked;
        setRemeasureAsked(false); setRemeasureReason("");
        if (!keep && kbOnRecord()) void pick(null);   // КБ с записанным замером: отмена — выбрать другое изделие
      }} />;
  }
  async function remeasureWithReason() {
    if (!session || !target || !remeasureReason.trim()) return;
    const reason = remeasureReason.trim();
    const sent = confirmed(numbered(target));
    if (!sent) return;
    // A refusal keeps the form and the reason (act shows the error); only an accepted re-measure clears them.
    await act("measure", async () => {
      const next = await vnaBenchApi.measure(session.id, session.version, sent, reason);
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
    const tone = failed ? "secondary vna-big" : "primary vna-big";
    const again = remeasure ? <button key="again" type="button" className={failed ? "primary vna-big" : "secondary vna-big"}
      disabled={busy || blockedStart} onClick={remeasure}>Перемерить</button> : null;
    const links: ReactNode[] = [];
    let main: ReactNode = null;
    let record = false;
    if (target.kind === "instrument") {
      record = action.kind === "record";
      main = record
        ? <button type="button" className="primary vna-big" disabled={Boolean(actionReason)} onClick={() => void execute()}>{action.label}</button>
        : <button type="button" className={tone} onClick={scanNext}>Следующее СИ — сканируйте</button>;
    } else if (target.kind === "assembly") {
      main = next ? <button type="button" className={tone} disabled={busy}
        onClick={() => overview && void pick(otkTarget(overview.task, next))}>Измерить следующее: {next.factory_number || `№ ${next.position}`}</button>
        : allMeasured ? <button type="button" className={tone}
          onClick={() => window.location.assign(`?section=quality&task=${encodeURIComponent(target.task_id)}`)}>К карточке ОТК</button>
          // Задание ещё не прочитано — «Готово» не предлагаем раньше времени: следующее может найтись.
          : overview?.task.id === target.task_id ? <button type="button" className={tone} onClick={() => { void pick(null); setChoice("otk"); }}>Готово — выбрать другое</button> : null;
      if (passportReady) links.push(<button key="passport" type="button" className="link-button" onClick={() => void passport()}>Открыть паспорт</button>);
    } else {
      main = passportReady ? <button type="button" className={tone} onClick={() => void passport()}>Паспорт</button>
        : <button type="button" className={tone} onClick={nextAdhoc}>Следующая сборка — выберите</button>;
    }
    const buttons = failed && !record ? [again, main] : [main, again];
    return <div className="vna-outcome-next">{buttons.map((node, index) => node ? <span key={index} className="vna-outcome-slot">{node}</span> : null)}
      {links.length > 0 && <div className="vna-outcome-links">{links}</div>}</div>;
  }
  const ownSerial = overview && target?.kind === "assembly" && overview.task.id === target.task_id
    ? overview.serials.find((serial) => serial.position === target.position) : undefined;
  const serialLatest = ownSerial?.latest ?? null;
  /** Поле итога: ждёт замера / замер / ГОДЕН · НЕ ГОДЕН крупно, с худшим КСВН, частотой, нормой и погрешностью. */
  function outcome(): ReactNode {
    if (running) return <div className="vna-outcome-card" role="status"><strong className="vna-outcome-wait">Замер…</strong>
      <span className="machine-muted">{plan ? `${plan.traces.length ? `${plan.traces.map((trace) => trace.label.replace(/^(КСВН|Модуль) /, "")).join(", ")} · ` : ""}${formatNumber(plan.points, { digits: 0 })} точек` : ""}</span></div>;
    if (!item) return <div className="vna-outcome-card" role="status"><strong className="vna-outcome-wait">Ждёт замера</strong>
      <span className="machine-muted">Итог и график — после замера.</span>
      {serialLatest && <p className="num">Прошлый замер: <b>{latestVerdict(serialLatest).word}</b>
        {serialLatest.max_vswr != null ? `, КСВН ${vswr(serialLatest.max_vswr)}` : ""}
        {serialLatest.max_vswr_mhz != null ? ` на ${formatNumber(serialLatest.max_vswr_mhz, { digits: 0 })} МГц` : ""}
        {serialLatest.measured_at ? ` · ${formatMoment(serialLatest.measured_at)}` : ""}
        {ownSerial?.vswr_gap && <span className="tone-warn"> · {ownSerial.vswr_gap}</span>}</p>}</div>;
    const big = verdict?.confirmation_needed ? { word: "ЖДЁТ КОНТРОЛЁРА", tone: "warn" }
      : verdict ? verdictBig(verdict, item.target.kind === "instrument") : null;
    return <div className="vna-outcome-card" data-tone={big?.tone ?? (item.refusal ? "danger" : undefined)}>
      <strong className="vna-verdict-word" role="status">{big?.word ?? (item.refusal ? "ЗАМЕР НЕ ВЫПОЛНЕН" : "Ждёт результата")}</strong>
      {verdict?.worst_vswr != null && <p className="vna-outcome-numbers num"><b>КСВН {vswr(verdict.worst_vswr)}</b>
        {verdict.worst_mhz != null ? ` на ${formatNumber(verdict.worst_mhz, { digits: 0 })} МГц` : ""}
        {verdict.norm_vswr !== null ? ` · норма ≤ ${vswr(verdict.norm_vswr)}` : ""}
        {verdict.uncertainty !== null ? ` · погрешность ${formatNumber(verdict.uncertainty, { digits: 3, minDigits: 2 })}` : ""}</p>}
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
      {nextActions()}
    </div>;
  }
  /** «Замер»: поле итога и график рядом. С итогом — сразу под схемой, на месте строки действия (VNA-T1b); до итога — внизу. */
  const resultSection = (up: boolean) => !target ? null : <section className="vna-result" data-up={up || undefined} aria-label="Замер">
      {!plan && !error && !up && <p className="empty" role="status">Составляю план замера…</p>}
      {!wrongCalibration && <div className="vna-outcome">
        {outcome()}
        <div className="vna-outcome-chart" aria-label="График КСВН">
          <div className="vna-chart-title"><b>КСВН{plan ? `, ${bandMhz(plan.band_mhz[0], plan.band_mhz[1])}` : ""}</b>
            <span className="machine-muted">затухание — на экране ВАЦ</span>
            {/* После итога строки действия нет: «Вид на ВАЦ» — над графиком. */}
            {finalShown && view && <div className="vna-act-view">{view(target.kind !== "instrument")}</div>}</div>
          {item && item.trace.length > 0 ? <VswrChart trace={item.trace} normMax={norm} rejectZone fineScale={norm !== null && norm < 1.2}
            maxVswr={verdict?.worst_vswr ?? null} maxMhz={verdict?.worst_mhz ?? null} uncertainty={item.plan?.uncertainty ?? null} {...(up ? { width: 900, height: 220 } : { height: 300 })} />
            : <p className="vna-chart-empty machine-muted">{running ? "Идёт развёртка — график появится по её окончании" : "График появится после замера"}</p>}
        </div>
      </div>}
    </section>;
  /** Плитки изделий КБ и «Настройки замера» — под итогом, в нижней части окна. */
  const extras = () => !target ? null : <>
      {target.kind === "assembly" && <TaskTiles taskId={target.task_id} current={target.position}
        refresh={`${item?.id ?? ""}:${verdict?.code ?? ""}:${item?.connections.length ?? 0}:${verdict?.final ?? ""}`}
        onPick={(picked) => void pick(picked)} onOverview={setOverview} />}
      {plan && !wrongCalibration && <details className="vna-settings-row">
        <summary><b>Настройки замера</b> <span className="machine-muted">{planSummary(plan)}{target.kind === "instrument" ? ` · ${fixtureSummary(target)}` : ""}</span></summary>
        <div className="vna-settings-body">
          <PlanDetails plan={plan} />
          {target.kind === "instrument" && <div className="vna-bench-chain">
            {fixtureError && <p className="error-banner" role="alert">{fixtureError} <button type="button" className="secondary" onClick={() => setFixtureAttempt((value) => value + 1)}>Повторить загрузку оснастки</button></p>}
            <FixtureChain side="left" options={(fixtures ?? []).filter((f) => isFixture(f, target.instrument_id) && !fixtureChain(target.right).some((x) => x.instrument_id === f.id))}
              value={fixtureChain(target.left)} disabled={busy || inProgress} onChange={(left) => replaceSide("left", left)} />
            <FixtureChain side="right" options={(fixtures ?? []).filter((f) => isFixture(f, target.instrument_id) && !fixtureChain(target.left).some((x) => x.instrument_id === f.id))}
              value={fixtureChain(target.right)} disabled={busy || inProgress} onChange={(right) => replaceSide("right", right)} />
            {(plan.pair_choices?.length || target.pair_with) && <label className="vna-bench-pair">Парный переход (деление пары)
              <select name="vna-pair-with" value={target.pair_with ?? ""} disabled={busy || inProgress}
                onChange={(event) => retarget({ pair_with: event.target.value || null })}>
                <option value="">нет</option>
                {(plan.pair_choices ?? []).map((pair) => <option key={pair.instrument_id} value={pair.instrument_id}>{pair.number} · {pair.name}</option>)}
              </select>
            </label>}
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
  const whyText = why();
  const norm = verdict?.norm_vswr ?? plan?.norm_vswr ?? null;
  const shownPlan = wrongCalibration ? null : plan;
  const standTitle = target ? standItemTitle(target) : "";
  const chainLocked = Boolean(busy) || inProgress;
  const standChain = buildStandChain({ state, session, target, itemTitle: standTitle, targetCard: item?.target_card, plan: shownPlan, fixtures,
    suggested: suggested?.instrumentId === (target?.kind === "instrument" ? target.instrument_id : "") ? suggested : null,
    locked: chainLocked, onSide: replaceSide, onPorts: (ports) => void setPorts(ports) });
  const block = kitMode ? null : standChain.block;
  // Причина у кнопки — одна: звенья схемы уже говорят, чем они плохи; здесь — что сделать (VNA-T1b). Звеньев может быть несколько
  // («; » в отказе `adapter_uncharacterized`), у каждого — своя замена.
  const faultyLinks = (block?.faults ?? []).map((fault) => [...standChain.left, ...standChain.right].find((link) => link.key === fault.key))
    .filter((link): link is NonNullable<typeof link> => Boolean(link));
  const swappable = faultyLinks.filter((link) => link.replace);
  const stuck = faultyLinks.filter((link) => !link.replace).map((link) => link.number);
  const numbersOf = (links: { number: string }[]) => links.map((link) => link.number).join(", ");
  const faultReason = !faultyLinks.length ? "" : !canEdit ? ""   // смотрящему не на что указывать: таблицы замены у него нет
    : chainLocked ? "Замена недоступна, пока идёт замер или команда"
      : [swappable.length ? `Сначала замените ${numbersOf(swappable)} — подходящие ниже` : "",
        stuck.length ? `Заменить ${stuck.join(", ")} нечем — проверьте реестр СИ` : "", block?.rest ?? ""].filter(Boolean).join(". ");
  const buttonReason = block?.kind === "incomplete" ? (canEdit ? `Сначала поставьте переход на порт ${block.side === "left" ? 1 : block.side === "right" ? 2 : ""}`.trim() : "")
    : faultyLinks.length ? faultReason : actionReason;
  const standStatus = kitMode ? { tone: "neutral" as const, text: action.reason || action.label }
    : deriveStandStatus({ state, session, target, plan: shownPlan, item, action, reason: actionReason || undefined, gate: gateReason || undefined, canEdit, loadError, running,
      targetTitle: target ? (target.kind === "assembly" ? String(target.serial || standTitle) : target.kind === "instrument" ? target.number
        : target.factory_number || "своей сборки") : "", block });
  const recentKey = `${item?.id ?? ""}:${verdict?.code ?? ""}:${verdict?.final ?? ""}:${session?.id ?? ""}`;
  // Итог (окончательный или ждущий решения) — сразу под схемой; идёт замер — внизу «Замер…», а строка действия держит «Прервать».
  const resultUp = Boolean(session && target && item && !running && !kitMode && (verdict || item.refusal));
  const scanForm = session ? <form className="vna-bench-find" onSubmit={(event) => void find(event)}>
    <input ref={scanRef} name="vna-object" aria-label="Скан этикетки или номер" value={query} onChange={(event) => setQuery(event.target.value)}
      placeholder="Скан: СИ.035, FRX.831К.КБ2.3, N8B140…" autoComplete="off" spellCheck={false} />
    <button type="submit" className="secondary" disabled={looking || !query.trim()}>{looking ? "Ищу…" : "Найти"}</button>
  </form> : null;
  // «Что меряем» с вкладками «Из ОТК / Своя сборка / СИ» — на одном месте во всех состояниях (VNA-T1b); поле скана — в его шапке.
  const configurator = session ? <VnaConfigurator mode={choice} onMode={changeMode} target={kitMode && !target ? null : target} plan={plan}
    locked={inProgress || busy && running} sessionId={sessionId} query={query} looking={looking}
    kitLabel={kitMode ? `Набор мер ${kitView?.kit.number ?? kitTarget?.number ?? ""} SMA-MF06 — характеристика мер` : undefined}
    refresh={`${item?.id ?? ""}:${verdict?.code ?? ""}:${item?.connections.length ?? 0}:${verdict?.final ?? ""}`}
    onPick={(picked) => void pick(picked)} onPorts={(ports) => void setPorts(ports)} onOverview={setOverview} scan={scanForm}
    adhocNumber={adhocNumber} onAdhocNumber={setAdhocNumber} focusKey={adhocFocus} /> : null;
  const since = session?.command?.since ? clock(session.command.since) : "";
  // Замер в сеансе идёт, даже если оператор уже отсканировал следующее (поле скана не заперто): «Прервать» остаётся здесь.
  const measuringItem = session?.items.find((entry) => entry.connections.some((connection) => connection.status === "running")) ?? null;
  const measuringOther = measuringItem && !running ? measuringItem.target : null;
  const measuringName = measuringOther ? (measuringOther.kind === "assembly" ? String(measuringOther.serial || measuringOther.name)
    : measuringOther.kind === "instrument" ? measuringOther.number : measuringOther.factory_number || "своей сборки") : "";
  /** Строка действия под схемой: кнопка и её причина; идёт замер — «Прервать» (≥ 44 px) здесь же, без второй серой полосы. */
  const actionRow = <section className="vna-act" aria-label="Действие">
      {running || measuringOther ? <>
        {abort && <button type="button" className="secondary vna-big" disabled={abortBusy} onClick={abort}>Прервать</button>}
        <div className="vna-act-why"><strong>{measuringOther ? `Идёт замер ${measuringName} — не трогайте изделие и кабели до конца развёртки.` : hint}</strong>
          <span className="machine-muted">{session?.command ? `${session.command.label}${session.command.state === "queued" ? " — ждёт агента" : ""}${since ? `, с ${since}` : ""}` : ""}</span></div>
      </> : <>
        {primary()}
        {(whyText || buttonReason) && <div className="vna-act-why">
          {whyText}
          {buttonReason && buttonReason !== refusalText(plan?.refusal) && <span className={block ? "vna-act-reason" : "machine-muted"} data-tone={block?.kind === "incomplete" ? "warn" : undefined} id="vna-action-reason">{buttonReason}</span>}
          {buttonReason && buttonReason === refusalText(plan?.refusal) && <strong id="vna-action-reason" className="tone-danger">{buttonReason}</strong>}
        </div>}
      </>}
      {session && !running && !measuringOther && (calibrationAction || calibrating) && (calibrating && session.command
        ? <CalibrationProgress since={session.command.since} />
        : <div className={`vna-act-checks${!freshReadings ? " machine-muted" : ""}`} role="group" aria-label="Готовность к калибровке">
          <span>{!freshReadings ? "○ АКМ: нет свежих данных" : state.device.acm ? "✓ АКМ подключён" : "○ Подключите АКМ по USB"}</span>
          <label><input type="checkbox" name="vna-cleaned" checked={cleaned} disabled={!canEdit || busy}
            onChange={(event) => setCleaned(event.target.checked)} /> Разъёмы осмотрены и почищены</label>
        </div>)}
      {view && target && !kitMode && !running && !measuringOther && <div className="vna-act-view">{view(target.kind !== "instrument")}</div>}
    </section>;
  /** Отказ со звеном, у которого есть замена: подходящие — строками с «поставить» прямо под схемой (одно значение в колонке). */
  const swapRows = canEdit && !chainLocked ? swappable.map((link) => <section key={link.key} className="vna-swap" aria-label={`Замена ${link.number}`}>
      <h3>Замена {link.number}: подходят по разъёмам</h3>
      <ReplaceTable items={link.replace!.items} label={link.replace!.label} />
    </section>) : null;
  const chosen: BenchChosen = { target: !kitMode && target ? numbered(target) : null, capture: kitMode ? action.capture ?? null : null,
    checkId: kitMode || target ? null : openCheck(session)?.id ?? null, chainToken: target && plan?.chain_token || null,
    // Второе касание кнопки «Вернуть переходы…» не должно попасть по «Повторить», пока на схеме ещё прежние.
    planning: Boolean(sessionId && target && !kitMode && !plan && !error) };
  return <>{header(<VnaStatusStrip status={standStatus} state={state} onChecks={openChecks} />, chosen, restoreLinks)}
  <div className="vna-bench-body" hidden={!visible}>
    {configurator}
    {candidates && candidates.length === 0 && (missing
      ? <p className="warning-inline" role="alert">Изделие с заводским номером «{missing}» не найдено — проверьте номер в карточке ОТК или выберите изделие без скана.</p>
      : <p className="muted-text">Ничего не найдено — проверьте номер СИ, заводской номер или задание и позицию.</p>)}
    {candidates && candidates.length > 1 && <ul className="vna-bench-candidates" aria-label="Найденные объекты">
      {candidates.map((candidate) => <li key={targetKey(candidate)}>
        <button type="button" className="secondary small" onClick={() => void pick(candidate)}>{targetTitle(candidate)}</button>
      </li>)}
    </ul>}
    {!kitMode && <VnaStandChain chain={standChain} />}
    {/* Ничего не выбрано — кнопки нет и причины у неё нет: вкладки «Что меряем» уже выше, середина схемы просит скан. */}
    {(!finalShown || measuringOther) && !(session && !target && !kitMode && action.kind === "measure" && !measuringOther) && actionRow}
    {swapRows}
    {resultUp && resultSection(true)}
    {session && target && !kitMode && plan && !wrongCalibration && <>
      <AdapterChips target={target} plan={plan} fixtures={fixtures} names={suggested?.choices} measureFirst={(adapter) => {
        void pick({ kind: "instrument", instrument_id: adapter.instrument_id, number: adapter.number, name: adapter.name,
          serial_number: null });
      }} onChain={canEdit && !busy && !inProgress ? setChain : undefined} />
      {target.kind === "adhoc" && plan.chain && <ManualChain chain={plan.chain} locked={!canEdit || Boolean(busy) || inProgress} onChain={setChain} />}
    </>}
    {session && session.steps.length > 1 && !ready && <StepList session={session} calibrationValid={calibrationValid} calibrationReason={state.calibration.reason} />}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {passportError && <div className="error-banner" role="alert">{passportError}</div>}
    {passportOpen && session && item && item.target.kind === "adhoc" && <AdhocPassportWindow sessionId={session.id} item={item}
      close={() => setPassportOpen(false)} refresh={() => act("passport", () => vnaBenchApi.state())} />}
    {session && kitMode && <section className="vna-step" aria-label="Набор мер">
      {kitView && kitSession && <KitPanel view={kitView} session={session} canEdit={canEdit} busy={busy} act={act}
        selected={kitSelected} select={setKitSelected} fixtures={fixturesInUse} setFixtures={setKitFixtures}
        reversed={kitReversed} setReversed={setKitReversed} />}
      {!kitSession && kitTarget && <p className="vna-bench-hint">{kitTarget.number} — набор мер SMA-MF06. Сеанс откроется на сетке 1 МГц: проход «до 3 ГГц»
        (2–3000 МГц), затем «3–6 ГГц», каждый со своей калибровкой АКМ. Текущий сеанс закроется.</p>}
    </section>}
    {!kitMode && <div className="vna-stand-lower">
      <RecentMeasures refresh={recentKey} />
      <div className="vna-stand-lower-main">
        {session && target ? <>{!resultUp && resultSection(false)}{extras()}</> : <section className="vna-result-idle" aria-label="Замер">
          <div className="vna-chart-title"><b>КСВН</b><span className="machine-muted">итог и график — после замера</span></div>
          <p className="vna-chart-empty machine-muted">{session ? "Отсканируйте изделие или СИ — итог и график появятся после замера" : "Откройте сеанс — итог и график появятся после замера"}</p>
        </section>}
      </div>
    </div>}
  </div>
  </>;
}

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
function AdapterChips({ target, plan, fixtures, names, measureFirst, onChain }: {
  target: VnaBenchTarget; plan: VnaBenchPlan; fixtures: ProductionInstrument[] | null;
  names?: Record<"left" | "right", VnaBenchFixtureChoice[]>; measureFirst: (adapter: VnaBenchAdapter) => void;
  /** Своя сборка: у отказа «Сначала померьте переход …» — сменить, исключить или мерить без поправки (17.12.2026). */
  onChain?: (lists: [string[], string[]] | null) => void;
}) {
  if (target.kind === "instrument") {
    const ids = [...fixtureChain(target.left), ...fixtureChain(target.right)].map((fixture) => fixture.instrument_id);
    const numbers = ids.map((id) => [...(names?.left ?? []), ...(names?.right ?? [])].find((item) => item.instrument_id === id)?.number
      ?? fixtures?.find((item) => item.id === id)?.inventory_number ?? "").filter(Boolean);
    if (!ids.length && !plan.adapter_note) return null;
    return <div className="vna-adapters">
      {ids.length > 0 && !plan.refusal && <span className="vna-chip">✓ Поправка на оснастку {numbers.join(", ")} учтена</span>}
      {plan.adapter_note && <span className="machine-muted">{plan.adapter_note}</span>}
    </div>;
  }
  const adapters = plan.adapters ?? [];
  const first = plan.adapter_to_measure ?? null;
  if (!adapters.length && !first && !plan.adapter_note) return <p className="muted-text vna-adapters">Напрямую к кабелям стенда — без переходов.</p>;
  const all = adapters.length > 0 && adapters.every((adapter) => adapter.characterized);
  return <div className="vna-adapters">
    {first ? <button type="button" className="secondary" onClick={() => measureFirst(first)}>Померить переход {first.number}</button>
      : all ? <span className="vna-chip">✓ Поправка на переходы {adapters.map((adapter) => adapter.number).join(", ")} учтена</span> : null}
    {first && target.kind === "adhoc" && plan.chain && onChain && <StuckAdapter chain={plan.chain} id={first.instrument_id} onChain={onChain} />}
    {plan.adapter_note && <span className="machine-muted">{plan.adapter_note}</span>}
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

/** Контрольный переход ВАЦ и почему проверку им не начать: читается, когда окно открыли, и с каждым состоянием прибора, пока команды нет.
 *  null — ещё не прочитан или прежний сервер его не знает: проверку тогда решает сам сервер. */
function useVnaControl(state: VnaBenchState, waits: boolean): VnaBenchControl | null {
  const [control, setControl] = useState<VnaBenchControl | null>(null);
  const asked = useRef(false);
  useEffect(() => {
    if (waits && asked.current) return;
    asked.current = true;
    let active = true;
    // Обрыв связи не мешает: на экране — последнее известное, а об обрыве говорит само состояние прибора.
    vnaControlApi.bench().then((next) => { if (active) setControl(next); }, () => undefined);
    return () => { active = false; };
  }, [state, waits]);
  return control;
}

interface CheckRow {
  key: string; title: string; what: string; due: { text: string; tone: string }; dueLabel: string; last?: VnaBenchCheck;
  action: string; start: () => void; problem?: string;
}

function ChecksPanel({ state, session, canEdit, busy, act }: {
  state: VnaBenchState; session: VnaBenchSession; canEdit: boolean; busy: boolean; act: Act;
}) {
  const control = useVnaControl(state, Boolean(session.command)), adapter = control?.adapter, curve = control?.curve;
  const dueOf = (kind: VnaBenchCheckKind) => state.due.find((entry) => entry.kind === kind);
  const working = workingCheck(session, dueOf("weekly"));
  const goesOn = working?.status === "pending" || working?.status === "running";
  const byPiece = working?.kind === "monthly" && working.phases.every((phase) => phase.piece);
  // Неоконченная — в блоке выше: «прервано» в этой строке спорило бы с её кнопкой.
  const inBlock = (check: VnaBenchCheck) => check === working && !check.finished_at && (byPiece || goesOn || Boolean(check.mode));
  const lastOf = (kind: VnaBenchCheckKind, curveRun = false) => [...session.checks].reverse()
    .find((check) => check.kind === kind && isCurveRun(check) === curveRun && !inBlock(check));
  const stepsDone = calibrationDone(session);
  const canStart = stepsDone && state.calibration.valid && !goesOn;
  const start = (kind: VnaBenchCheckKind, mode?: "reference") => void act(mode ? "check:curve" : `check:${kind}`,
    () => vnaBenchApi.startCheck(session.id, session.version, { kind, ...(mode && { mode }) }));
  const shared = { session, calibration: state.calibration, canEdit, busy, act };
  const rows: CheckRow[] = CHECKS.map(({ kind, title, what }) => ({ key: kind, title, what, due: dueText(dueOf(kind)), dueLabel: "Срок", last: lastOf(kind),
    action: "Начать", start: () => start(kind), ...(kind === "weekly" && control && {
      title: adapter ? `${title} ${adapter.number}` : title, what: `${what}${control.limits_note && ` ${control.limits_note}.`}`, problem: control.compare_problem }) }));
  if (control && adapter) rows.push({ key: "curve", title: `Эталонная кривая — переход ${adapter.number}`, action: "Снять кривую",
    what: "Три подключения; с ней сравнивает еженедельная проверка. Действует после утверждения в карточке ВАЦ.", dueLabel: "Действует",
    due: control.waiting ? { text: "ждёт утверждения", tone: "tone-warn" } : curve ? { text: `от ${formatDay(viewerDay(curve.measured_at ?? curve.approved_at))}`, tone: "tone-ok" }
      : { text: "ещё не снята", tone: "tone-warn" },
    last: lastOf("weekly", true), start: () => start("weekly", "reference"), problem: control.reference_problem });
  return <div className="vna-bench-checks">
    {working && (byPiece ? <MonthlyCheck key={working.id} check={working} due={dueOf("monthly")} startAnew={() => start("monthly")} {...shared} />
      : working.mode ? <WeeklyCheck key={working.id} check={working} due={dueOf("weekly")} control={control} vna={state.device.instrument_number}
        start={(mode) => start("weekly", mode)} {...shared} />
        : goesOn && <ActiveCheck check={working} session={session} canEdit={canEdit} busy={busy} act={act} />)}
    {!stepsDone && <p className="tone-warn">Сначала выполните калибровку АКМ.</p>}
    <table className="vna-bench-check-list" aria-label="Проверки ВАЦ">
      <thead><tr><th scope="col">Проверка</th><th scope="col">Что и критерий</th><th scope="col">Срок</th><th scope="col">В этом сеансе</th><th scope="col" aria-label="Действие" /></tr></thead>
      <tbody>{rows.map(({ key, title, what, due, dueLabel, last, action, start: begin, problem }) => <tr key={key}>
        <td><strong>{title}</strong></td>
        <td className="wrap">{what}{canEdit && !goesOn && problem && <span className="tone-warn vna-check-problem">{problem}.</span>}</td>
        <td className={due.tone} data-label={dueLabel}>{due.text}</td>
        <td className="result" data-label="В этом сеансе" data-empty={last ? undefined : ""}>{last ? <>
          {/* «Годен» — о приборе; снятая кривая ещё ждёт решения, о ней говорят слова. */}
          {!(isCurveRun(last) && last.finished_at) && <><Chip status={last.status} />{" "}</>}{last.result_text && <span className="num">{last.result_text}</span>}
          {last.refusal && <span className="tone-danger"> {refusalText(last.refusal)}</span>}</> : <span className="muted-text">—</span>}</td>
        <td>{canEdit && <button type="button" className="secondary small" disabled={busy || !canStart || Boolean(problem)} onClick={begin}>{action}</button>}</td>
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
        onClick={() => void act("check-next", () => vnaBenchApi.checkNext(session.id, check.id, check.version))}>Измерить</button>}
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
const cableSide = (port: 1 | 2, reversed: boolean): 1 | 2 => (reversed ? 3 - port : port) as 1 | 2;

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

function KitPanel({ view, session, canEdit, busy, act, selected, select, fixtures, setFixtures, reversed, setReversed }: {
  view: KitView; session: VnaBenchSession; canEdit: boolean; busy: boolean; act: Act;
  selected: string | null; select: (id: string | null) => void; fixtures: KitFixtures; setFixtures: (value: KitFixtures) => void;
  reversed: KitReversed; setReversed: (value: KitReversed) => void;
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
              onChange={(event) => { const next = [...fixtures] as KitFixtures; next[slot] = event.target.value || null; setFixtures(next); }}>
              <option value="">{slot === 0 ? "для мер «вилка»" : "для прохода М–М"}</option>
              {view.fixture_choices.map((choice) => <option key={choice.instrument_id} value={choice.instrument_id}>{choice.number} · {choice.name}</option>)}
            </select>
          </label>
          {value && <label className="vna-bench-check"><input type="checkbox" name={`kit-fixture-reversed-${slot + 1}`}
            checked={reversed[slot]} disabled={!canEdit || busy}
            onChange={(event) => { const next = [...reversed] as KitReversed; next[slot] = event.target.checked; setReversed(next); }} />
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
