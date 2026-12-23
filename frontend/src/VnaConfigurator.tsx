import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { failureText, productionApi, type VswrSerialRow, type VswrTaskListItem, type VswrTaskOverview } from "./api";
import { formatNumber, toNumber } from "./format";
import { VnaTargetList } from "./VnaTargetList";
import { CablePicker, ConnectorPicker, connectorNote } from "./VnaPickers";
import { otkTarget } from "./VnaWizard";
import { benchTargetKey } from "./vnaBenchWorkflow";
import { useTyped } from "./vnaTyped";
import { latestVerdict } from "./vswrLegacyBorder";
import { vnaBenchApi, type AdhocChoices, type AdhocNorm, type VnaBenchAdapterChoice, type VnaBenchPlan, type VnaBenchTarget } from "./vnaBenchApi";

/* «Что меряем» — выбор изделия под схемой стенда (владелец 02.12.2026, как «Что режем» у ОБ.019): вкладки «Из ОТК / Своя сборка / СИ».
   Открыт, пока изделие не выбрано или по «Выбрать» у поля скана; выбранное изделие показано полями над схемой. */

export type ConfigMode = "otk" | "adhoc" | "si";
const MODES: { id: ConfigMode; title: string }[] = [
  { id: "otk", title: "Из ОТК" }, { id: "adhoc", title: "Своя сборка" }, { id: "si", title: "СИ (переход)" },
];
export const modeOf = (target: VnaBenchTarget): ConfigMode => target.kind === "assembly" ? "otk" : target.kind === "adhoc" ? "adhoc" : "si";

const vswrText = (value: number) => formatNumber(value, { digits: 3, minDigits: 2 });
const freqText = (mhz: number) => mhz >= 1000 ? `${formatNumber(mhz / 1000, { digits: 2 })} ГГц` : `${formatNumber(mhz, { digits: 0 })} МГц`;
/** Полоса словами пульта: «10 МГц–6 ГГц». */
export const bandText = (low: number | null | undefined, high: number | null | undefined) =>
  low === null || low === undefined || high === null || high === undefined ? "" : `${freqText(low)}–${freqText(high)}`;
const kbName = (task: { item?: string | null }) => task.item?.trim() || "КБ";
const serialName = (serial: VswrSerialRow) => serial.factory_number || `№ ${serial.position}`;
// Последняя запись изделия — те же слова, что на плитках и пульте (`vswrLegacyBorder`): старый «на границе» по состоянию серии.
const serialState = (serial: VswrSerialRow) => serial.vswr_gap ? serial.vswr_gap : serial.latest
  ? `${latestVerdict(serial.latest).word.toLowerCase()}${serial.latest.max_vswr != null ? `, КСВН ${vswrText(serial.latest.max_vswr)}` : ""}`
  : "ждёт замера";

export function VnaConfigurator({ mode, onMode, target, locked, sessionId, query, looking, onPick, adhocNumber = "", onAdhocNumber, focusKey = 0 }: {
  mode: ConfigMode | null; onMode: (mode: ConfigMode) => void;
  /** Выбранная своя сборка — её поля остаются заполненными. */
  target: VnaBenchTarget | null; locked: boolean; sessionId: string | null; query: string; looking: boolean;
  onPick: (target: VnaBenchTarget | null) => void;
  /** Своя сборка: заводской № следующего замера (как набран; пусто — без номера). */
  adhocNumber?: string; onAdhocNumber?: (text: string) => void;
  /** Растёт при «Следующая сборка — выберите»: поля своей сборки получают курсор в первом поле. */
  focusKey?: number;
}) {
  const shown = mode ?? (target ? modeOf(target) : null);
  return <section className="vna-config" aria-label="Что меряем">
    <div className="vna-config-head">
      <h3>Что меряем</h3>
      <div className="seg-tabs" role="group" aria-label="Что меряем: откуда">
        {MODES.map((item) => <button key={item.id} type="button" className={shown === item.id ? "on" : ""} aria-pressed={shown === item.id}
          disabled={locked} onClick={() => onMode(item.id)}>{item.title}</button>)}
      </div>
    </div>
    {!shown ? <p className="machine-muted">Выберите, откуда изделие, или отсканируйте этикетку.</p>
      : shown === "otk" ? <OtkPicker onPick={onPick} />
        : shown === "adhoc" ? <AdhocRow key={focusKey} target={target?.kind === "adhoc" ? target : null} locked={locked} onPick={onPick}
          number={adhocNumber} onNumber={onAdhocNumber} focus={focusKey > 0} />
          : <VnaTargetList sessionId={sessionId} query={query} visible={!looking} onPick={(next) => onPick(next)} />}
  </section>;
}

/** Из ОТК, ещё не выбрано: проект → КБ → изделие тремя списками в одну строку (только задания с контролем КСВН). */
export function OtkPicker({ onPick }: { onPick: (target: VnaBenchTarget) => void }) {
  const [tasks, setTasks] = useState<VswrTaskListItem[] | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [project, setProject] = useState("");
  const [taskId, setTaskId] = useState("");
  const [overview, setOverview] = useState<VswrTaskOverview | null>(null);
  useEffect(() => {
    let live = true;
    setError("");
    productionApi.vswrTasks().then(({ tasks: rows }) => { if (live) setTasks(rows.filter((row) => row.control?.mode !== "none")); })
      .catch((reason) => { if (live) setError(failureText(reason, "Не удалось загрузить задания ОТК")); });
    return () => { live = false; };
  }, [attempt]);
  useEffect(() => {
    let live = true;
    setOverview(null);
    if (taskId) productionApi.vswrTask(taskId).then((result) => { if (live) setOverview(result); })
      .catch((reason) => { if (live) setError(failureText(reason, "Не удалось загрузить изделия КБ")); });
    return () => { live = false; };
  }, [taskId]);
  const projects = useMemo(() => [...new Set((tasks ?? []).map((task) => task.project || "Без проекта"))]
    .sort((a, b) => a.localeCompare(b, "ru", { numeric: true })), [tasks]);
  const shown = (tasks ?? []).filter((task) => (task.project || "Без проекта") === project);
  if (error) return <div className="error-banner" role="alert">{error}{" "}
    <button type="button" className="secondary small" onClick={() => setAttempt((value) => value + 1)}>Повторить</button></div>;
  if (!tasks) return <p className="empty" role="status">Загрузка заданий ОТК…</p>;
  if (!tasks.length) return <p className="empty">Нет заданий с контролем КСВН — изделия появятся после запуска КБ с коаксиальной ЭТК.</p>;
  return <div className="vna-config-row vna-config-otk">
    <label>Проект
      <select name="vna-otk-project" value={project} onChange={(event) => { setProject(event.target.value); setTaskId(""); }}>
        <option value="">Выберите проект</option>
        {projects.map((name) => <option key={name} value={name}>{name}</option>)}
      </select>
    </label>
    <label>КБ
      <select name="vna-otk-task" value={taskId} disabled={!project} onChange={(event) => setTaskId(event.target.value)}>
        <option value="">{project ? "Выберите КБ" : "сначала проект"}</option>
        {shown.map((task) => <option key={task.id} value={task.id}>{kbName(task)} — {task.name} · измерено {task.required.measured} из {task.required.total}
          {task.norm.status === "ok" && task.norm.vswr_max !== null ? ` · КСВН ≤ ${vswrText(task.norm.vswr_max)}` : " · норма не задана"}</option>)}
      </select>
    </label>
    <label>Изделие
      <select name="vna-otk-serial" value="" disabled={!overview} onChange={(event) => {
        const serial = overview?.serials.find((row) => String(row.position) === event.target.value);
        if (overview && serial) onPick(otkTarget(overview.task, serial));
      }}>
        <option value="">{!taskId ? "сначала КБ" : overview ? "Выберите изделие" : "Загрузка…"}</option>
        {overview?.serials.map((serial) => <option key={serial.position} value={serial.position}>{serialName(serial)} — {serialState(serial)}</option>)}
      </select>
    </label>
  </div>;
}

const normLine = (norm: AdhocNorm) => norm.status === "ok" && norm.vswrMax !== null
  ? `КСВН ≤ ${vswrText(norm.vswrMax)} · ${norm.bandMhz[1] === null ? `от ${freqText(norm.bandMhz[0])}` : bandText(norm.bandMhz[0], norm.bandMhz[1])}`
  : "";

/** Тип кабеля выбранного кабеля: группа, в которой он — общий стандарт, карточка изготовителя или сам тип. */
const cableTypeOf = (choices: AdhocChoices, cable: string) => (choices.cable_types ?? []).find((group) => group.generic === cable
  || group.type === cable || group.cards.some((card) => card.name === cable))?.type ?? "";

/** «Своя сборка»: кабель (тип → изготовитель), разъёмы А и Б (серия → артикул), длина — и норма по комплектующим ниже.
 *  Сборка выбрана, как только норма посчитана: отдельной кнопки нет. */
export function AdhocRow({ target, locked, onPick, number = "", onNumber, focus = false }: {
  target: Extract<VnaBenchTarget, { kind: "adhoc" }> | null; locked: boolean; onPick: (target: VnaBenchTarget | null) => void;
  /** «Заводской №» по выбору человека (владелец 17.12.2026): необязательный, текст как набран; уходит с «Измерить». */
  number?: string; onNumber?: (text: string) => void;
  /** Новая сборка («Следующая сборка — выберите»): курсор — в первом поле, как только поля готовы. */
  focus?: boolean;
}) {
  const row = useRef<HTMLDivElement>(null);
  const [choices, setChoices] = useState<AdhocChoices | null>(null);
  const [error, setError] = useState("");
  const [draft, setDraft] = useState(() => ({ a: target?.connector_a ?? "", b: target?.connector_b ?? "", cable: target?.cable ?? "",
    length: target ? formatNumber(target.length_mm, { digits: 1 }) : "" }));
  const [norm, setNorm] = useState<AdhocNorm | null>(null);
  const [normError, setNormError] = useState("");
  const request = useRef(0);
  const picked = useRef(target ? benchTargetKey(target) : "");
  // Only the operator's edits pick or drop the assembly — a restored one stays while the base loads.
  const dirty = useRef(false);
  useTyped(!target && Boolean(draft.a || draft.b || draft.length.trim()));   // кабель подставляется и сам
  const edit = (change: Partial<typeof draft>) => { dirty.current = true; setDraft({ ...draft, ...change }); };
  useEffect(() => {
    let live = true;
    vnaBenchApi.adhocChoices().then((result) => { if (live) setChoices(result); })
      .catch((reason) => { if (live) setError(failureText(reason, "Не удалось загрузить разъёмы и кабели")); });
    return () => { live = false; };
  }, []);
  const known = (article: string) => choices?.connectors.find((item) => item.article.toLowerCase() === article.trim().toLowerCase()) ?? null;
  const a = known(draft.a), b = known(draft.b);
  const length = toNumber(draft.length.replace(/\s/g, "").replace(",", "."));
  const cableType = choices ? cableTypeOf(choices, draft.cable) : "";
  const missing = !draft.cable.trim() ? "Выберите тип кабеля и изготовителя" : !a ? "Выберите серию и артикул разъёма А (порт 1)"
    : !b ? "Выберите серию и артикул разъёма Б (порт 2)" : length === null || length <= 0 ? "Укажите длину сборки, мм" : "";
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
  // Норма посчитана — сборка выбрана (без кнопки); поля стали неполными — выбор снимается. Нормы по базе нет — мерить всё
  // равно можно: сервер снимает КСВН без оценки, а годность решает контролёр (`NO_NORM_REASON` в vna_bench_api.py).
  useEffect(() => {
    if (locked || !dirty.current) return;
    const next: VnaBenchTarget | null = !missing && a && b && length !== null && norm
      ? { kind: "adhoc", connector_a: a.article, connector_b: b.article, cable: draft.cable.trim(), length_mm: length } : null;
    const nextKey = next ? benchTargetKey(next) : "";
    if (nextKey === picked.current || (!next && norm === null && !missing)) return;
    picked.current = nextKey;
    onPick(next);
    // onPick is the parent's handler; the norm decides.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [norm, missing, locked]);
  useEffect(() => { if (focus && choices) row.current?.querySelector<HTMLElement>("button, input, select")?.focus(); }, [focus, choices]);
  if (error) return <div className="error-banner" role="alert">{error}</div>;
  if (!choices) return <p className="empty" role="status">Загрузка разъёмов и кабелей…</p>;
  return <>
    <div ref={row} className="vna-config-row vna-config-adhoc">
      <div className="vna-config-field" role="group" aria-label="Кабель"><span className="vna-config-label">Кабель</span>
        <CablePicker choices={choices} cable={draft.cable} disabled={locked} onCable={(cable) => edit({ cable })} />
      </div>
      <div className="vna-config-field" role="group" aria-label="Разъём А (порт 1)"><span className="vna-config-label">Разъём А (порт 1)</span>
        <ConnectorPicker side="А" choices={choices} article={draft.a} cableType={cableType} disabled={locked}
          onArticle={(article) => edit({ a: article })} />
        <span className="machine-muted">{connectorNote(a)}</span>
      </div>
      <div className="vna-config-field" role="group" aria-label="Разъём Б (порт 2)"><span className="vna-config-label">Разъём Б (порт 2)</span>
        <ConnectorPicker side="Б" choices={choices} article={draft.b} cableType={cableType} disabled={locked}
          onArticle={(article) => edit({ b: article })} same={{ article: draft.a, onSame: () => edit({ b: draft.a }) }} />
        <span className="machine-muted">{connectorNote(b)}</span>
      </div>
      <label>Длина, мм
        <input name="vna-adhoc-length" inputMode="decimal" autoComplete="off" value={draft.length} disabled={locked}
          onChange={(event) => edit({ length: event.target.value })} />
      </label>
      {onNumber && <label>Заводской №
        <input name="vna-adhoc-number" autoComplete="off" spellCheck={false} maxLength={64} placeholder="не обязательно"
          value={number} disabled={locked} onChange={(event) => onNumber(event.target.value)} />
      </label>}
    </div>
    {missing ? <p className="machine-muted" id="vna-adhoc-missing">{missing}</p>
      : normError ? <div className="error-banner" role="alert">{normError}</div>
        : !norm ? <p className="machine-muted" role="status">Считаю норму…</p>
          : norm.status === "ok" ? <p className="vna-config-norm">Норма по комплектующим: <b className="num">{normLine(norm)}</b>
            {norm.s21Db !== null ? <span className="num"> · затухание S21 ≈ {formatNumber(norm.s21Db, { digits: 2 })} дБ (справочно)</span> : null}</p>
            : <p className="warning-inline" role="status">Норма не определена — {norm.reason || "нет данных разъёмов"}. Измерить можно: ERP снимет КСВН без оценки, а годность решит контролёр.</p>}
  </>;
}
