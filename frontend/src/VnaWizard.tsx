import { useEffect, useState, type ReactNode } from "react";
import { failureText, productionApi, type VswrSerialRow, type VswrTaskOverview } from "./api";
import { printCoaxPassport } from "./coaxPassportPrint";
import { formatNumber } from "./format";
import { VswrChart } from "./VswrChart";
import { type VnaBenchItem, type VnaBenchPlan, type VnaBenchTarget, type VnaInstrumentCheck } from "./vnaBenchApi";
import "./VnaWizard.css";

/* Рабочее место ВАЦ (владелец 02.12.2026): шагов нет — сверху «Что меряем» (VnaConfigurator.tsx), под ним одна главная
   кнопка по состоянию и результат с графиком. Здесь — общие куски: плитки изделий КБ, поле вердикта, ход калибровки. */

const vswrText = (value: number | null | undefined, digits = 2) =>
  value === null || value === undefined ? "—" : formatNumber(value, { digits: 3, minDigits: digits });
const mhzText = (value: number | null | undefined) => value === null || value === undefined ? "—" : formatNumber(value, { digits: 0 });

const VERDICT_WORDS: Record<string, string> = { pass: "Годен", fail: "Не годен", border: "На границе" };
const VERDICT_TONES: Record<string, string> = { pass: "success", fail: "danger", border: "warning" };
const serialName = (serial: VswrSerialRow) => serial.factory_number || `№ ${serial.position}`;

/** КБ задания по его обозначению «КБn»; номер задания «ПЗ-…» КБ не называет (владелец 01.12.2026). */
const kbName = (task: { item?: string | null }) => task.item?.trim() || "КБ";

/** Изделие задания ОТК как объект замера рабочего места. */
export function otkTarget(task: VswrTaskOverview["task"], serial: VswrSerialRow): Extract<VnaBenchTarget, { kind: "assembly" }> {
  return { kind: "assembly", task_id: task.id, task_number: task.number, position: serial.position,
    serial: serial.factory_number ?? null, name: task.name, item: task.item ?? "" };
}

/** Изделия КБ плитками: «КБ1: N из M измерено», у измеренного — вердикт, КСВН и «Паспорт». */
export function TaskTiles({ taskId, current, refresh = "", onPick, onOverview }: {
  taskId: string; current?: number | null; refresh?: string; onPick: (target: VnaBenchTarget) => void;
  /** Изделия задания наверх — для «Следующее изделие». */
  onOverview?: (overview: VswrTaskOverview) => void;
}) {
  const [overview, setOverview] = useState<VswrTaskOverview | null>(null);
  const [error, setError] = useState("");
  const [printError, setPrintError] = useState("");
  useEffect(() => {
    let live = true;
    setError("");
    productionApi.vswrTask(taskId).then((result) => { if (live) { setOverview(result); onOverview?.(result); } })
      .catch((reason) => { if (live) setError(failureText(reason, "Не удалось загрузить изделия КБ")); });
    return () => { live = false; };
    // onOverview is a state setter of the parent.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [taskId, refresh]);
  async function passport(position: number) {
    setPrintError("");
    try { printCoaxPassport(await productionApi.vswrPassport(taskId, position)); }
    catch (reason) { setPrintError(failureText(reason, "Паспорт не открыт")); }
  }
  if (error) return <div className="error-banner" role="alert">{error}</div>;
  if (!overview) return <p className="empty" role="status">Загрузка изделий…</p>;
  const { task, required, otk_control: otk } = overview;
  // Выборочный контроль ОТК: на стенд идут только изделия выборки (и уже измеренные).
  const serials = overview.serials.filter((serial) => serial.in_sample !== false || serial.latest);
  const measured = serials.filter((serial) => serial.latest).length;
  return <section className="vna-kb" aria-label={`Изделия ${kbName(task)}`}>
    <div className="vna-kb-head">
      <strong>{kbName(task)}: {measured} из {serials.length} измерено</strong>
      <span className="vna-kb-bar" aria-hidden="true">{serials.map((serial) => <i key={serial.position}
        data-tone={serial.latest ? VERDICT_TONES[serial.latest.verdict] : undefined} />)}</span>
      {otk && otk.mode !== "all" ? <span className="muted-text">контроль ОТК: {otk.text}</span>
        : required.total < serials.length && <span className="muted-text">выборка: обязательно {required.total}</span>}
    </div>
    <div className="vna-kb-tiles">
      {serials.map((serial) => {
        const latest = serial.latest;
        return <div key={serial.position} className={`vna-kb-tile${serial.position === current ? " on" : ""}`}>
          <button type="button" className="vna-kb-pick" aria-pressed={serial.position === current}
            onClick={() => onPick(otkTarget(task, serial))}>
            <strong>{serialName(serial)}</strong>
            <span>{latest ? <><span className="status-chip" data-tone={VERDICT_TONES[latest.verdict]}>{latest.awaits_confirmation ? "Ждёт подтверждения" : VERDICT_WORDS[latest.verdict]}</span>
              {" "}<span className="num">{vswrText(latest.max_vswr)}</span></> : <span className="muted-text">ждёт замера</span>}</span>
          </button>
          {latest && <button type="button" className="secondary small" onClick={() => void passport(serial.position)}
            aria-label={`Паспорт ${serialName(serial)}`}>Паспорт</button>}
        </div>;
      })}
    </div>
    {printError && <div className="error-banner" role="alert">{printError}</div>}
  </section>;
}

/** Следующее изделие задания без замера после текущего (по кругу); null — все измерены. */
export function nextSerial(serials: VswrSerialRow[], current: number): VswrSerialRow | null {
  const open = serials.filter((serial) => serial.in_sample !== false && !serial.latest && serial.position !== current);
  return open.find((serial) => serial.position > current) ?? open[0] ?? null;
}

const VERDICT_BIG: Record<string, { word: string; tone: string }> = {
  pass: { word: "ГОДЕН", tone: "ok" }, fail: { word: "НЕ ГОДЕН", tone: "danger" }, border: { word: "НА ГРАНИЦЕ", tone: "warn" },
  not_assessed: { word: "НЕ ОЦЕНИВАЕТСЯ", tone: "neutral" },
};

/** Поле вердикта (макет А): крупное слово, худший КСВН с частотой, запас до нормы; ниже — график с нормой и зоной брака. */
export function VerdictBoard({ item, plan, running, hint }: {
  item: VnaBenchItem | null; plan: VnaBenchPlan | null; running: boolean; hint?: ReactNode;
}) {
  const verdict = item?.verdict ?? null;
  const norm = verdict?.norm_vswr ?? plan?.norm_vswr ?? null;
  // «Годно» через переход без подтверждённых данных (СТО ФРАК-002) — совещательное: решает контролёр ОТК.
  const big = running ? { word: "ИДЁТ ЗАМЕР", tone: "neutral" }
    : verdict?.confirmation_needed ? { word: "ЖДЁТ КОНТРОЛЁРА", tone: "warn" }
      : verdict ? VERDICT_BIG[verdict.code] : { word: "ЖДЁТ ЗАМЕРА", tone: "neutral" };
  const margin = verdict?.worst_vswr != null && norm !== null ? norm - verdict.worst_vswr : null;
  return <section className="vna-verdict" data-tone={big.tone} aria-label="Результат замера">
    <div className="vna-verdict-head" role="status">
      <strong className="vna-verdict-word">{big.word}</strong>
      <div className="vna-verdict-numbers">
        {verdict?.worst_vswr != null ? <>
          <span className="vna-verdict-vswr num">КСВН {vswrText(verdict.worst_vswr)}
            {verdict.worst_mhz != null && <small> на {mhzText(verdict.worst_mhz)} МГц</small>}</span>
          <span className="num">Худшая точка{norm !== null ? `, норма ≤ ${vswrText(norm)}` : ""}
            {margin !== null ? (margin >= 0 ? ` · запас до нормы ${vswrText(margin)}` : ` · выше нормы на ${vswrText(-margin)}`) : ""}
            {verdict.uncertainty != null ? ` · U ${formatNumber(verdict.uncertainty, { digits: 3 })}` : ""}</span>
        </> : <span className="num">{norm !== null ? `Норма КСВН ≤ ${vswrText(norm)}` : "Норма не задана — вердикт не ставится"}
          {plan ? ` · ${mhzText(plan.band_mhz[0])}–${mhzText(plan.band_mhz[1])} МГц` : ""}</span>}
        {verdict?.reason && <span className="vna-verdict-reason">{verdict.reason}</span>}
        {verdict?.confirmation_needed && verdict.confirmation_text
          && <span className="vna-verdict-reason tone-warn">Годен по замеру, но {verdict.confirmation_text}</span>}
        {verdict?.confirmed_by && <span className="vna-verdict-reason">{verdict.confirmed_by.reason} — {verdict.confirmed_by.name}</span>}
        {verdict?.instrument_check && <InstrumentCheckLine check={verdict.instrument_check} />}
        {hint && <span className="vna-verdict-hint">{hint}</span>}
      </div>
    </div>
    {item && item.trace.length > 0 && <VswrChart trace={item.trace} normMax={norm} rejectZone fineScale={norm !== null && norm < 1.2}
      maxVswr={verdict?.worst_vswr ?? null} maxMhz={verdict?.worst_mhz ?? null} uncertainty={item.plan?.uncertainty ?? null} height={320} />}
  </section>;
}

/** Сверка поправки S2VNA с расчётом ERP: спокойно, когда сходится; жёлтым — когда нет (вердикт от неё не зависит). */
export function InstrumentCheckLine({ check }: { check: VnaInstrumentCheck }) {
  return <span className={check.status === "ok" ? "vna-verdict-reason" : "vna-verdict-reason tone-warn"}
    data-check={check.status}>{check.line}</span>;
}

/** Ход калибровки АКМ: секунды с начала команды и полоса до обычной длительности. */
export function CalibrationProgress({ since }: { since: string }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const started = Date.parse(since);
  const seconds = Number.isFinite(started) ? Math.max(0, Math.round((now - started) / 1000)) : 0;
  return <div className="vna-progress" role="status">
    <strong>Калибровка АКМ: {seconds} с</strong>
    <span>Обычно 20–60 с. Не трогайте кабели стенда и АКМ до конца.</span>
    <progress max={60} value={Math.min(seconds, 60)} aria-label="Ход калибровки" />
  </div>;
}
