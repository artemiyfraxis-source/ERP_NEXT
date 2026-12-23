import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { failureText, productionApi, type VswrSerialRow, type VswrTaskListItem, type VswrTaskOverview } from "../api";
import { formatNumber, toNumber } from "../format";
import { VnaTargetList } from "./VnaTargetList";
import { CablePicker, ConnectorPicker, connectorNote } from "./VnaPickers";
import { otkTarget } from "./VnaWizard";
import { benchTargetKey } from "./vnaBenchWorkflow";
import { useTyped } from "../vnaTyped";
import { countedMeasure, latestVerdict } from "../vswrLegacyBorder";
import { vnaBenchApi, type AdhocChoices, type AdhocNorm, type VnaBenchAdapterChoice, type VnaBenchPlan, type VnaBenchTarget } from "./vnaBenchApi";

/* «Что меряем» — строка-конфигуратор над схемой стенда (владелец 02.12.2026, как «Что режем» у ОБ.019): вкладки
   «Из ОТК / Своя сборка / СИ» и поле скана — на одном месте во всех состояниях (VNA-T1b); выбранное — одной строкой
   (из ОТК — профиль по ЭТК, изделие по заводскому номеру и «N из M измерено»; СИ — номер, зав. № и норма); своя сборка —
   кабель, разъёмы, длина и норма по комплектующим. Пока идёт замер, строку не меняют. */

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

/** Профиль КБ по ЭТК одной строкой: «831К. · КБ2 · RG-58 C/U · SMA-C58P / SMA-C58P · 1,0 м · КСВН ≤ 1,45 · 10 МГц–6 ГГц · затухание ≤ 2,3 дБ». */
export function otkProfileLine(overview: VswrTaskOverview, plan: VnaBenchPlan | null): string {
  const { task, norm } = overview;
  const ends = (norm.ends ?? []).map((end) => end.article).filter(Boolean);
  const vswrMax = norm.vswr_max ?? plan?.norm_vswr ?? null;
  const band = norm.band_mhz ?? plan?.band_mhz ?? null;
  const loss = norm.loss?.status === "ok" ? norm.loss.loss_max_db : null;
  return [task.project, kbName(task), norm.cable, ends.length ? ends.join(" / ") : "",
    norm.length_m ? `${formatNumber(norm.length_m, { digits: 2, minDigits: 1 })} м` : "",
    vswrMax !== null ? `КСВН ≤ ${vswrText(vswrMax)}` : "норма КСВН не задана", band ? bandText(band[0], band[1]) : "",
    loss !== null && loss !== undefined ? `затухание ≤ ${formatNumber(loss, { digits: 1, minDigits: 1 })} дБ` : ""]
    .filter(Boolean).join(" · ");
}

/** Строка выбранного не из ОТК: своя сборка или СИ — с нормой и полосой плана. */
export function targetLine(target: VnaBenchTarget, plan: VnaBenchPlan | null): string {
  const norm = plan && !plan.refusal ? [plan.norm_vswr !== null ? `КСВН ≤ ${vswrText(plan.norm_vswr)}` : "без нормы",
    bandText(plan.band_mhz[0], plan.band_mhz[1])] : [];
  if (target.kind === "adhoc") {
    return [target.cable, `${target.connector_a} / ${target.connector_b}`,
      `${formatNumber(target.length_mm / 1000, { digits: 3, minDigits: 1 })} м`, ...norm].filter(Boolean).join(" · ");
  }
  if (target.kind === "instrument") {
    return [target.number, `${target.name}${target.serial_number ? `, зав. № ${target.serial_number}` : ""}`, ...norm].filter(Boolean).join(" · ");
  }
  return [target.item, target.name, ...norm].filter(Boolean).join(" · ");
}

export function VnaConfigurator({ mode, onMode, target, plan, locked, sessionId, query, looking, scan, kitLabel, refresh,
  onPick, onPorts, onOverview, adhocNumber = "", onAdhocNumber, focusKey = 0 }: {
  mode: ConfigMode | null; onMode: (mode: ConfigMode) => void; target: VnaBenchTarget | null; plan: VnaBenchPlan | null;
  /** Идёт замер выбранного: строку не меняют. */
  locked: boolean; sessionId: string | null; query: string; looking: boolean;
  /** Поле скана (форма поиска рабочего места) — справа в заголовке. */
  scan: ReactNode; kitLabel?: string; refresh: string;
  onPick: (target: VnaBenchTarget | null) => void;
  /** Переходы на портах — на весь сеанс (сервер, `/ports`); план показывает, какие стоят для этого объекта. */
  onPorts: (ports: { port1?: string | null; port2?: string | null }) => void;
  onOverview: (overview: VswrTaskOverview | null) => void;
  /** Своя сборка: заводской № следующего замера (как набран; пусто — без номера). */
  adhocNumber?: string; onAdhocNumber?: (text: string) => void;
  /** Растёт при «Следующая сборка — выберите»: поля своей сборки получают курсор в первом поле. */
  focusKey?: number;
}) {
  const [editing, setEditing] = useState(false);
  const key = target ? benchTargetKey(target) : "";
  useEffect(() => { setEditing(false); }, [key]);
  const shown = mode ?? (target ? modeOf(target) : null);
  const otkChosen = shown === "otk" && target?.kind === "assembly" && !editing;
  const siChosen = shown === "si" && target?.kind === "instrument" && !editing;
  const adhocChosen = shown === "adhoc" && target?.kind === "adhoc" && !editing;
  return <section className="machine-block machine-what vnac-config" aria-label="Что меряем" data-chosen={otkChosen || siChosen || adhocChosen || undefined}>
    <div className="vnac-config-head">
      <h3>Что меряем</h3>
      <div className="seg-tabs" role="group" aria-label="Что меряем: откуда">
        {MODES.map((item) => <button key={item.id} type="button" className={shown === item.id ? "on" : ""} aria-pressed={shown === item.id}
          disabled={locked} onClick={() => { setEditing(false); onMode(item.id); }}>{item.title}</button>)}
      </div>
      {locked && <span className="machine-muted">идёт замер — выбор не меняется</span>}
      <div className="vnac-config-scan">{scan}</div>
    </div>
    {kitLabel ? <p className="vnac-config-line">{kitLabel}</p>
      : !shown ? <p className="machine-muted">Выберите: изделие из задания ОТК, свою сборку из базы или СИ — или отсканируйте этикетку.</p>
        : shown === "otk" ? (otkChosen && target?.kind === "assembly"
          ? <OtkProfile target={target} plan={plan} locked={locked} refresh={refresh} onPick={onPick} onOverview={onOverview}
            onOther={() => setEditing(true)} />
          : <OtkPicker onPick={onPick} />)
          : shown === "adhoc" ? (adhocChosen && target?.kind === "adhoc"
            // Сборка выбрана — одной строкой (VNA-T1b); поля кабеля и разъёмов — по «Изменить сборку».
            ? <div className="vnac-config-profile">
              <span className="vnac-config-line">{targetLine(target, plan)}</span>
              {plan?.norm_source && !plan.refusal && <span className="vnac-config-src">норма: {plan.norm_source}</span>}
              {plan && !plan.refusal && plan.norm_vswr === null && plan.no_norm_reason && <span className="vnac-config-src tone-warn">{plan.no_norm_reason}</span>}
              {onAdhocNumber && <label className="vnac-config-number">Заводской №
                <input name="vna-adhoc-number" autoComplete="off" spellCheck={false} maxLength={64} placeholder="не обязательно"
                  value={adhocNumber} disabled={locked} onChange={(event) => onAdhocNumber(event.target.value)} />
              </label>}
              {!locked && <button type="button" className="secondary small vnac-config-change" onClick={() => setEditing(true)}>Изменить сборку</button>}
            </div>
            : <AdhocRow key={focusKey} target={target?.kind === "adhoc" ? target : null} locked={locked} onPick={onPick}
              number={adhocNumber} onNumber={onAdhocNumber} focus={focusKey > 0} />)
            : siChosen && target?.kind === "instrument" ? <div className="vnac-config-profile">
              <span className="vnac-config-line">{targetLine(target, plan)}</span>
              {plan?.norm_source && !plan.refusal && <span className="vnac-config-src">норма: {plan.norm_source}</span>}
              {!locked && <button type="button" className="secondary small vnac-config-change" onClick={() => setEditing(true)}>Другое СИ</button>}
            </div> : null}
    {shown === "si" && !siChosen && !kitLabel && <VnaTargetList sessionId={sessionId} query={query} visible={!looking}
      onPick={(next) => onPick(next)} />}
  </section>;
}

/** Из ОТК, изделие выбрано: профиль по ЭТК одной строкой (не меняется) и изделие КБ по заводскому номеру. */
function OtkProfile({ target, plan, locked, refresh, onPick, onOverview, onOther }: {
  target: Extract<VnaBenchTarget, { kind: "assembly" }>; plan: VnaBenchPlan | null; locked: boolean; refresh: string;
  onPick: (target: VnaBenchTarget) => void; onOverview: (overview: VswrTaskOverview | null) => void; onOther: () => void;
}) {
  const [overview, setOverview] = useState<VswrTaskOverview | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    setError("");
    productionApi.vswrTask(target.task_id).then((result) => { if (live) { setOverview(result); onOverview(result); } })
      .catch((reason) => { if (live) setError(failureText(reason, "Не удалось загрузить профиль КБ")); });
    return () => { live = false; };
    // onOverview is a state setter of the parent.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target.task_id, refresh]);
  if (error) return <div className="error-banner" role="alert">{error}</div>;
  if (!overview) return <p className="empty" role="status">Загрузка профиля КБ…</p>;
  const measured = overview.serials.filter(countedMeasure).length;
  const source = overview.etk?.item_index ? `по ЭТК ${overview.etk.item_index}${overview.etk.revision != null
    ? `, ред. ${overview.etk.revision}` : ""}` : "по ЭТК задания";
  // Одна строка (VNA-T1b): профиль с нормой и одним источником, изделие, счётчик и «Другое КБ».
  return <>
    <div className="vnac-config-profile">
      <span className="vnac-config-line">{otkProfileLine(overview, plan)}</span>
      <span className="vnac-config-src">{source}</span>
      <label className="vnac-config-inline">Изделие
        <select name="vna-otk-serial" value={String(target.position)} disabled={locked}
          onChange={(event) => {
            const serial = overview.serials.find((row) => String(row.position) === event.target.value);
            if (serial) onPick(otkTarget(overview.task, serial));
          }}>
          {overview.serials.map((serial) => <option key={serial.position} value={serial.position}>
            {serialName(serial)} — {serialState(serial)}</option>)}
        </select>
      </label>
      <span className="vnac-config-note num">{measured} из {overview.serials.length} измерено</span>
      {!locked && <button type="button" className="secondary small vnac-config-change" onClick={onOther}>Другое КБ</button>}
    </div>
  </>;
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
  return <div className="vnac-config-row vnac-config-otk">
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
    <div ref={row} className="vnac-config-row vnac-config-adhoc">
      <div className="vnac-config-field" role="group" aria-label="Кабель"><span className="vnac-config-label">Кабель</span>
        <CablePicker choices={choices} cable={draft.cable} disabled={locked} onCable={(cable) => edit({ cable })} />
      </div>
      <div className="vnac-config-field" role="group" aria-label="Разъём А (порт 1)"><span className="vnac-config-label">Разъём А (порт 1)</span>
        <ConnectorPicker side="А" choices={choices} article={draft.a} cableType={cableType} disabled={locked}
          onArticle={(article) => edit({ a: article })} />
        <span className="machine-muted">{connectorNote(a)}</span>
      </div>
      <div className="vnac-config-field" role="group" aria-label="Разъём Б (порт 2)"><span className="vnac-config-label">Разъём Б (порт 2)</span>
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
          : norm.status === "ok" ? <p className="vnac-config-norm">Норма по комплектующим: <b className="num">{normLine(norm)}</b>
            {norm.s21Db !== null ? <span className="num"> · затухание S21 ≈ {formatNumber(norm.s21Db, { digits: 2 })} дБ (справочно)</span> : null}</p>
            : <p className="warning-inline" role="status">Норма не определена — {norm.reason || "нет данных разъёмов"}. Измерить можно: ERP снимет КСВН без оценки, а годность решит контролёр.</p>}
  </>;
}
