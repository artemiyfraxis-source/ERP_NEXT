import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { failureText, productionApi, type VswrSerialRow, type VswrTaskListItem, type VswrTaskOverview } from "./api";
import { printCoaxPassport } from "./coaxPassportPrint";
import { formatNumber, toNumber } from "./format";
import { VswrChart } from "./VswrChart";
import { vnaBenchApi, type AdhocChoices, type AdhocNorm, type VnaBenchItem, type VnaBenchPlan, type VnaBenchTarget } from "./vnaBenchApi";
import "./VnaWizard.css";

/* Рабочее место ВАЦ «для тупых по этапам» (владелец 01.12.2026): 1 Сеанс → 2 Калибровка АКМ → 3 Что меряем → 4 Замер →
   5 Паспорт. Пока шаг не сделан, следующие не показываются; панель замера — по макету «Пульт стенда» (вариант А). */

export type WizardStep = 1 | 2 | 3 | 4 | 5;
export const WIZARD_STEPS = ["Сеанс", "Калибровка АКМ", "Что меряем", "Замер", "Паспорт"] as const;

/** Текущий шаг: без сеанса — 1; без действующей калибровки — 2; не выбрано, что мерить, — 3; окончательный вердикт — 5. */
export function wizardStep({ session, calibrated, chosen, final }: {
  session: boolean; calibrated: boolean; chosen: boolean; final: boolean;
}): WizardStep {
  if (!session) return 1;
  if (!calibrated) return 2;
  if (!chosen) return 3;
  return final ? 5 : 4;
}

const vswrText = (value: number | null | undefined, digits = 2) =>
  value === null || value === undefined ? "—" : formatNumber(value, { digits: 3, minDigits: digits });
const mhzText = (value: number | null | undefined) => value === null || value === undefined ? "—" : formatNumber(value, { digits: 0 });

export function StepBar({ step, notes }: { step: WizardStep; notes: Partial<Record<WizardStep, ReactNode>> }) {
  return <ol className="vna-stepbar" aria-label="Шаги работы на ВАЦ">
    {WIZARD_STEPS.map((title, index) => {
      const no = (index + 1) as WizardStep;
      const state = no < step ? "done" : no === step ? "current" : "next";
      return <li key={title} className={`vna-stepbar-${state}`} aria-current={state === "current" ? "step" : undefined}>
        <span className="vna-stepbar-no" aria-hidden="true">{state === "done" ? "✓" : no}</span>
        <span className="vna-stepbar-text"><span className="vna-stepbar-title">{no}. {title}</span>
          {notes[no] && <span className="vna-stepbar-note">{notes[no]}</span>}</span>
      </li>;
    })}
  </ol>;
}

export type Choice = "otk" | "adhoc" | "si";
const CHOICES: { id: Choice; title: string; text: string }[] = [
  { id: "otk", title: "Изделие по заданию (ОТК)", text: "Проект → КБ → изделие по заводскому номеру. Норма — из ЭТК." },
  { id: "adhoc", title: "Собрать сборку из базы", text: "Разъём А, разъём Б, кабель и длина. Норма — по комплектующим." },
  { id: "si", title: "СИ / переходник из реестра", text: "Переходы, кабели и меры из реестра средств измерений." },
];

export function ChoiceTiles({ choice, onChoose }: { choice: Choice | null; onChoose: (choice: Choice) => void }) {
  return <div className="vna-choices" role="group" aria-label="Что меряем">
    {CHOICES.map((item) => <button key={item.id} type="button" className={`vna-choice${choice === item.id ? " on" : ""}`}
      aria-pressed={choice === item.id} onClick={() => onChoose(item.id)}>
      <strong>{item.title}</strong><span>{item.text}</span>
    </button>)}
  </div>;
}

const VERDICT_WORDS: Record<string, string> = { pass: "Годен", fail: "Не годен", border: "На границе" };
const VERDICT_TONES: Record<string, string> = { pass: "success", fail: "danger", border: "warning" };
const serialName = (serial: VswrSerialRow) => serial.factory_number || `№ ${serial.position}`;

/** КБ задания по его обозначению «КБn»; номер задания «ПЗ-…» КБ не называет (владелец 01.12.2026). */
const kbName = (task: { item?: string | null }) => task.item?.trim() || "КБ";

/** Изделие задания ОТК как объект замера рабочего места. */
export function otkTarget(task: VswrTaskOverview["task"], serial: VswrSerialRow): VnaBenchTarget {
  return { kind: "assembly", task_id: task.id, task_number: task.number, position: serial.position,
    serial: serial.factory_number ?? null, name: task.name, item: task.item ?? "" };
}

/** «Изделие по заданию (ОТК)»: проект → КБ (задание) → изделие; только задания, где ЭТК требует контроль КСВН. */
export function OtkPicker({ onPick }: { onPick: (target: VnaBenchTarget) => void }) {
  const [tasks, setTasks] = useState<VswrTaskListItem[] | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [project, setProject] = useState("");
  const [taskId, setTaskId] = useState("");
  useEffect(() => {
    let live = true;
    setError("");
    productionApi.vswrTasks().then(({ tasks: rows }) => { if (live) setTasks(rows.filter((row) => row.control?.mode !== "none")); })
      .catch((reason) => { if (live) setError(failureText(reason, "Не удалось загрузить задания ОТК")); });
    return () => { live = false; };
  }, [attempt]);
  const projects = useMemo(() => [...new Set((tasks ?? []).map((task) => task.project || "Без проекта"))]
    .sort((a, b) => a.localeCompare(b, "ru", { numeric: true })), [tasks]);
  const shown = (tasks ?? []).filter((task) => (task.project || "Без проекта") === project);
  if (error) return <div className="error-banner" role="alert">{error}{" "}
    <button type="button" className="secondary small" onClick={() => setAttempt((value) => value + 1)}>Повторить</button></div>;
  if (!tasks) return <p className="empty" role="status">Загрузка заданий ОТК…</p>;
  if (!tasks.length) return <p className="empty">Нет заданий с контролем КСВН — изделия появятся после запуска КБ с коаксиальной ЭТК.</p>;
  return <div className="vna-otk">
    <label className="vna-otk-project">Проект
      <select name="vna-otk-project" value={project} onChange={(event) => { setProject(event.target.value); setTaskId(""); }}>
        <option value="">Выберите проект</option>
        {projects.map((name) => <option key={name} value={name}>{name}</option>)}
      </select>
    </label>
    {project && <div className="vna-otk-tasks" role="group" aria-label="КБ проекта">
      {shown.map((task) => <button key={task.id} type="button" className={`vna-tile${task.id === taskId ? " on" : ""}`}
        aria-pressed={task.id === taskId} onClick={() => setTaskId(task.id)}>
        <strong>{kbName(task)}</strong>
        <span>{task.name}</span>
        <span className="num muted-text">измерено {task.required.measured} из {task.required.total}
          {task.norm.status === "ok" && task.norm.vswr_max !== null ? ` · норма ≤ ${vswrText(task.norm.vswr_max)}` : " · норма не задана"}</span>
      </button>)}
    </div>}
    {taskId && <TaskTiles taskId={taskId} onPick={onPick} />}
  </div>;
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
  const { task, serials, required } = overview;
  const measured = serials.filter((serial) => serial.latest).length;
  return <section className="vna-kb" aria-label={`Изделия ${kbName(task)}`}>
    <div className="vna-kb-head">
      <strong>{kbName(task)}: {measured} из {serials.length} измерено</strong>
      <span className="vna-kb-bar" aria-hidden="true">{serials.map((serial) => <i key={serial.position}
        data-tone={serial.latest ? VERDICT_TONES[serial.latest.verdict] : undefined} />)}</span>
      {required.total < serials.length && <span className="muted-text">выборка: обязательно {required.total}</span>}
    </div>
    <div className="vna-kb-tiles">
      {serials.map((serial) => {
        const latest = serial.latest;
        return <div key={serial.position} className={`vna-kb-tile${serial.position === current ? " on" : ""}`}>
          <button type="button" className="vna-kb-pick" aria-pressed={serial.position === current}
            onClick={() => onPick(otkTarget(task, serial))}>
            <strong>{serialName(serial)}</strong>
            <span>{latest ? <><span className="status-chip" data-tone={VERDICT_TONES[latest.verdict]}>{VERDICT_WORDS[latest.verdict]}</span>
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
  const open = serials.filter((serial) => !serial.latest && serial.position !== current);
  return open.find((serial) => serial.position > current) ?? open[0] ?? null;
}

const normText = (norm: AdhocNorm) => norm.status === "ok" && norm.vswrMax !== null
  ? `КСВН ≤ ${vswrText(norm.vswrMax)} в ${mhzText(norm.bandMhz[0])}–${norm.bandMhz[1] === null ? "?" : mhzText(norm.bandMhz[1])} МГц`
  : `не определена — ${norm.reason || "нет данных разъёмов"}`;

/** «Собрать сборку из базы»: разъёмы А и Б, кабель и длина из справочников; норма — правило генератора ЭТК. */
export function AdhocBuilder({ onPick }: { onPick: (target: VnaBenchTarget) => void }) {
  const [choices, setChoices] = useState<AdhocChoices | null>(null);
  const [error, setError] = useState("");
  const [draft, setDraft] = useState({ a: "", b: "", cable: "", length: "" });
  const [norm, setNorm] = useState<AdhocNorm | null>(null);
  const [normError, setNormError] = useState("");
  const request = useRef(0);
  useEffect(() => {
    let live = true;
    vnaBenchApi.adhocChoices().then((result) => { if (live) setChoices(result); })
      .catch((reason) => { if (live) setError(failureText(reason, "Не удалось загрузить разъёмы и кабели")); });
    return () => { live = false; };
  }, []);
  const known = (article: string) => choices?.connectors.find((item) => item.article.toLowerCase() === article.trim().toLowerCase()) ?? null;
  const a = known(draft.a), b = known(draft.b);
  const length = toNumber(draft.length.replace(",", "."));
  const cableSuggestions = useMemo(() => {
    const wires = [...(a?.wires ?? []), ...(b?.wires ?? [])];
    const first = [...new Set(wires)];
    return [...first, ...(choices?.cables ?? []).filter((name) => !first.includes(name))];
  }, [a, b, choices]);
  const missing = !a ? "Выберите разъём стороны А из базы" : !b ? "Выберите разъём стороны Б из базы"
    : !draft.cable.trim() ? "Выберите кабель" : length === null || length <= 0 ? "Укажите длину сборки, мм" : "";
  useEffect(() => {
    if (missing || !a || !b || length === null) { setNorm(null); setNormError(""); return; }
    const stamp = ++request.current;
    const timer = window.setTimeout(() => {
      vnaBenchApi.adhocNorm({ connector_a: a.article, connector_b: b.article, cable: draft.cable.trim(), length_mm: length })
        .then((result) => { if (stamp === request.current) { setNorm(result); setNormError(""); } })
        .catch((reason) => { if (stamp === request.current) { setNorm(null); setNormError(failureText(reason, "Норма не рассчитана")); } });
    }, 300);
    return () => window.clearTimeout(timer);
  }, [missing, a, b, draft.cable, length]);
  if (error) return <div className="error-banner" role="alert">{error}</div>;
  if (!choices) return <p className="empty" role="status">Загрузка разъёмов и кабелей…</p>;
  const field = (key: "a" | "b", label: string) => {
    const found = key === "a" ? a : b;
    return <label>{label}
      <input name={`vna-adhoc-${key}`} list="vna-adhoc-connectors" autoComplete="off" spellCheck={false} value={draft[key]}
        placeholder="артикул разъёма" onChange={(event) => setDraft({ ...draft, [key]: event.target.value })} />
      <span className="muted-text">{found ? `${found.name || found.series || "разъём"} · КСВ ${found.vswr_text || "нет в базе"}`
        + (found.max_ghz !== null ? ` · до ${formatNumber(found.max_ghz, { digits: 1 })} ГГц` : "") : draft[key].trim() ? "нет в БД.КОАКС" : ""}</span>
    </label>;
  };
  return <div className="vna-adhoc">
    <datalist id="vna-adhoc-connectors">{choices.connectors.map((item) =>
      <option key={item.article} value={item.article}>{item.name}</option>)}</datalist>
    <datalist id="vna-adhoc-cables">{cableSuggestions.map((name) => <option key={name} value={name} />)}</datalist>
    <div className="vna-adhoc-grid">
      {field("a", "Разъём А (к порту 1)")}
      {field("b", "Разъём Б (к порту 2)")}
      <label>Кабель
        <input name="vna-adhoc-cable" list="vna-adhoc-cables" autoComplete="off" spellCheck={false} value={draft.cable}
          placeholder="марка кабеля" onChange={(event) => setDraft({ ...draft, cable: event.target.value })} />
      </label>
      <label>Длина, мм
        <input name="vna-adhoc-length" inputMode="decimal" autoComplete="off" value={draft.length}
          onChange={(event) => setDraft({ ...draft, length: event.target.value })} />
      </label>
    </div>
    {missing ? <p className="muted-text" id="vna-adhoc-missing">{missing}</p>
      : normError ? <div className="error-banner" role="alert">{normError}</div>
      : norm ? <dl className="vna-adhoc-norm">
        <div><dt>Норма по комплектующим</dt><dd className={norm.status === "ok" ? "num" : "tone-warn"}>{normText(norm)}</dd></div>
        <div><dt>Разъёмы</dt><dd className="num">{norm.ends.map((end) => `${end.side === "A" ? "А" : "Б"}: КСВ ${end.vswrText || "—"}`).join(" · ")}</dd></div>
        <div><dt>Кабель</dt><dd className="num">{norm.cable.name}{norm.cable.lossDbM !== null ? `, затухание ${formatNumber(norm.cable.lossDbM, { digits: 2 })} дБ/м` : ""}
          {norm.s21Db !== null ? ` · S21 ≈ ${formatNumber(norm.s21Db, { digits: 2 })} дБ (справочно)` : ""}</dd></div>
      </dl> : <p className="empty" role="status">Считаю норму…</p>}
    <div className="vna-adhoc-action">
      <button type="button" className="primary vna-big" disabled={Boolean(missing) || norm?.status !== "ok"}
        aria-describedby={missing ? "vna-adhoc-missing" : norm?.status !== "ok" ? "vna-adhoc-reason" : undefined}
        onClick={() => a && b && length !== null && onPick({ kind: "adhoc", connector_a: a.article, connector_b: b.article,
          cable: draft.cable.trim(), length_mm: length })}>К замеру</button>
      {!missing && norm?.status !== "ok" && <span id="vna-adhoc-reason" className="machine-muted">{norm
        ? "Норма не определена — замер без нормы не оценивается" : "Считаю норму…"}</span>}
    </div>
  </div>;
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
  const big = running ? { word: "ИДЁТ ЗАМЕР", tone: "neutral" } : verdict ? VERDICT_BIG[verdict.code] : { word: "ЖДЁТ ЗАМЕРА", tone: "neutral" };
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
        {hint && <span className="vna-verdict-hint">{hint}</span>}
      </div>
    </div>
    {item && item.trace.length > 0 && <VswrChart trace={item.trace} normMax={norm} rejectZone fineScale={norm !== null && norm < 1.2}
      maxVswr={verdict?.worst_vswr ?? null} maxMhz={verdict?.worst_mhz ?? null} uncertainty={item.plan?.uncertainty ?? null} height={320} />}
  </section>;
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
