import { Fragment, useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { failureText, productionApi, type ProductionPlanRow, type ShopWorkload, type WorkloadKb, type WorkloadProject, type WorkloadWeekSite } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { LoadFailure, LoadSkeleton } from "./PlanLoadStates";
import { PageWindow } from "./PageWindow";
import { sheetCustomers } from "./PlanLoadSheet";
import { StatusChip } from "./StatusChip";
import type { Tone } from "./statusTone";
import { formatDay, formatDayMonth, formatNumber, plural } from "./format";
import { setUrlParam, urlParam } from "./navigation";
import "./TdIssuesPanel.css";
import "./workload.css";

/* «Загрузка» (владелец 29.10.2026, идея №1): загрузка цеха и прогноз готовности без заданий — по выданным ЭТК, фактам
   «сделано», календарю цеха и монтажникам площадок. Только чтение: расчёт целиком на сервере (production/workload.py). */

const ALL = "";
const STATUS_TONE: Record<string, Tone> = { "в срок": "success", "риск": "warning", "не успевает": "danger", "без срока": "neutral", "неполные нормы": "warning" };
const SOURCE_TEXT: Record<string, string> = {
  "сдано цехом": "сдано цехом по заданиям",
  "принято складом": "принято складом готовой продукции",
  "отгружено": "отгружено с завода",
};

function hours(value: number | undefined, unknown = 0): string {
  return unknown ? `≥ ${formatNumber(value ?? 0, { digits: 1 })}` : value == null ? "—" : formatNumber(value, { digits: 1 });
}

function kindsText(kinds: Record<string, number>, order: string[], top = 3): string {
  return order.filter((kind) => kinds[kind] > 0).sort((a, b) => kinds[b] - kinds[a]).slice(0, top)
    .map((kind) => `${kind} ${formatNumber(kinds[kind], { digits: 1 })}`).join(" · ");
}

function weekText(start: string, end: string): string {
  return `${formatDayMonth(start)}–${formatDayMonth(end)}`;
}

function statusTitle(row: WorkloadProject, horizon: string): string {
  if (row.status === SHIPPED) return "Проект отгружен, а часы по ЭТК остались: сделанное не отмечено полностью";
  if (row.unknown_operations && row.status === "не успевает") return `Срок прошёл. Не задана норма времени: ${row.unknown_operations} оп. — часы по известным нормам.`;
  if (row.unknown_operations) return `Не задана норма времени: ${row.unknown_operations} оп. Часы посчитаны по известным нормам.`;
  if (row.status === "без срока") return row.ready ? "Срока нет — в прогнозе после проектов со сроком" : `Срока нет, не помещается до ${formatDay(horizon)}`;
  if (!row.ready) return `Не помещается до ${formatDay(horizon)}: не хватает мощности площадки`;
  const slack = row.slack_days ?? 0;
  if (slack < 0) return `Опоздание ${-slack} ${plural(-slack, ["день", "дня", "дней"])} к сроку`;
  return `Запас ${slack} ${plural(slack, ["день", "дня", "дней"])} до срока`;
}

function doneTitle(kb: WorkloadKb): string {
  if (!kb.done_source) return "Сделанного нет: нет сдач цеха, приёмки склада и отгрузки";
  return `Сделано ${formatNumber(kb.done)} шт — ${SOURCE_TEXT[kb.done_source] ?? kb.done_source}. Берётся наибольший факт: сдано цехом, принято складом, отгружено`;
}

/** Расчёт загрузки цеха: экран плана читает его один раз — для полосы над листом и для вкладки «Загрузка». */
export interface WorkloadSource { data: ShopWorkload | null; error: string; retry: () => void }
export function useWorkload(enabled = true): WorkloadSource {
  const [data, setData] = useState<ShopWorkload | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (!enabled) return;
    let live = true;
    setError("");
    productionApi.workload()
      // Ответ без проектов и недель (заглушка, старый сервер) — не расчёт: экран не падает и нулей не рисует.
      .then((result) => { if (live) { if (Array.isArray(result?.projects) && Array.isArray(result.weeks)) setData(result); else setError("Загрузка цеха не посчитана"); } })
      .catch((reason) => { if (live) setError(failureText(reason, "Загрузка цеха не посчитана")); });
    return () => { live = false; };
  }, [attempt, enabled]);
  const retry = useCallback(() => setAttempt((count) => count + 1), []);
  return { data, error, retry };
}

const NO_ETK = "без ЭТК";
const NO_WORK = "работы нет";
const SHIPPED = "отгружен";
const OUTSIDE_PRESET = "Нет в реестре";

/** Все проекты «Загрузки» одним набором (P5): проекты с часами и открытые проекты листа без них (`rows`) — без выданной ЭТК или
 *  с уже сделанной работой. Проект реестра, которого в открытых строках листа нет, отгружен: его остаток часов показан, но
 *  «не успевает» он не считается — как и в полосе над листом. План не пришёл (`rows` нет) — номера без ЭТК из ответа. */
export function workloadProjects(data: ShopWorkload, rows?: ProductionPlanRow[]): WorkloadProject[] {
  const known = new Map((rows ?? []).map((row) => [row.project, row]));
  const counted = data.projects.map((item) => rows && !item.outside_registry && !known.has(item.project) ? { ...item, status: SHIPPED } : item);
  const names = new Set(data.projects.map((item) => item.project));
  const noEtk = new Set(data.no_etk ?? []);
  // По сроку, как и проекты с часами: порядок строк понятен без объяснений; без срока — последними.
  const dated = (project: string) => known.get(project)?.deadline ?? "9999";
  const bare = [...(rows ? known.keys() : noEtk)].filter((project) => !names.has(project)).sort((a, b) => dated(a).localeCompare(dated(b)) || a.localeCompare(b, "ru", { numeric: true })).map((project, index) => ({
    project, customer: known.get(project)?.customer ?? "", deadline: known.get(project)?.deadline ?? null, hours: 0, by_site: {}, by_kind: {},
    ready: null, status: noEtk.has(project) ? NO_ETK : NO_WORK, slack_days: null, order: data.projects.length + index, kbs: [],
  }));
  return [...counted, ...bare];
}
const hoursless = (row: WorkloadProject) => row.status === NO_ETK || row.status === NO_WORK;

/** Участок в адресе (`?site=ЖУК`): F5 и «Назад» возвращают тот же отбор (SHELL-21); неизвестный — «Все участки». */
export function ShopWorkloadView(props: WorkloadViewProps) {
  return props.source ? <WorkloadPanels {...props} source={props.source} /> : <OwnWorkload {...props} />;
}

function OwnWorkload(props: WorkloadViewProps) {
  return <WorkloadPanels {...props} source={useWorkload()} />;
}

interface WorkloadViewProps {
  /** Открывает карточку проекта; без доступа — нет, номера остаются текстом. */
  openProject?: (project: string) => void;
  /** Уже прочитанный расчёт (экран плана); без него блок читает сам. */
  source?: WorkloadSource;
  /** Открытые проекты листа: те, у кого часов нет, встают строками в ту же таблицу. */
  planRows?: ProductionPlanRow[];
  /** Проект, чьи часы открыть сразу («Часы проекта» в листе). */
  focus?: string;
  onFocusClose?: () => void;
  /** Открыть таблицу проектов с отбором «Нет в реестре» (строка под листом плана). */
  onlyOutside?: boolean;
  /** Люди и станки между неделями и проектами: тот же участок, та же мощность. */
  children?: (site: string, data: ShopWorkload | null) => ReactNode;
}

function WorkloadPanels({ openProject, source, planRows, focus = "", onFocusClose, onlyOutside = false, children }: WorkloadViewProps & { source: WorkloadSource }) {
  const { data, error, retry } = source;
  const [picked, setPicked] = useState(() => urlParam("site"));
  const [opened, setOpened] = useState(focus);
  const site = data && ![...data.sites, data.unassigned].includes(picked) ? ALL : picked;
  const setSite = (next: string) => { setPicked(next); setUrlParam("site", next, ALL); };

  const all = useMemo(() => data ? workloadProjects(data, planRows) : [], [data, planRows]);
  const rows = useMemo(() => all.filter((row) => site === ALL || (row.by_site[site] ?? 0) > 0
    || row.kbs.some((kb) => kb.site === site && kb.unknown_operations && kb.remaining > 0)), [all, site]);

  const customers = useMemo(() => sheetCustomers(all.map((row) => row.customer)), [all]);
  // На широком экране место есть — имя заказчика в одну строку; на ноутбуке уступает часам.
  const roomy = window.innerWidth >= 1700;

  if (!data) return <div className="wl">
    <section className="panel wl-panel" aria-label="Нужно к срокам и мощность по неделям">
      <h2>Нужно к срокам и мощность по неделям</h2>
      {error ? <LoadFailure text={error} onRetry={retry} /> : <LoadSkeleton />}
    </section>
    {/* Ключ: пришёл расчёт — люди и станки остаются на месте (отметки, открытое окно), а не рисуются заново. */}
    <Fragment key="shop">{children?.(ALL, null)}</Fragment>
  </div>;

  const unassigned = data.unassigned;
  const stray = data.projects.some((row) => row.outside_registry);
  const columns: DataColumn<WorkloadProject>[] = [
    { key: "project", title: "Проект", value: (row) => row.project, render: (row) => <b>{row.project}</b> },
    { key: "customer", title: "Заказчик", value: (row) => row.customer, filter: true, wrap: true, minWidth: 160, maxWidth: roomy ? 420 : 190,
      // Имя — как в листе плана: без формы, полное — в подсказке, поиске и Excel.
      render: (row) => row.customer ? <span title={row.customer}>{customers.get(row.customer) ?? row.customer}</span> : <span className="muted">—</span> },
    { key: "deadline", title: "Срок", value: (row) => row.deadline ?? "", render: (row) => row.deadline ? <span className="num">{formatDay(row.deadline)}</span> : <span className="muted">—</span> },
    // Готовность и статус — сразу за сроком: на 1366 решение видно без прокрутки вбок, часы по участкам — дальше.
    { key: "ready", title: "Расчётная готовность", wrap: true, width: 104, value: (row) => row.ready ?? "9999",
      render: (row) => hoursless(row) ? <span className="muted">—</span> : row.unknown_operations ? <span className="warning-text">не задана норма</span>
        : row.ready ? <span className="num">{formatDay(row.ready)}</span> : <span className="danger-text">позже {formatDay(data.horizon_to)}</span> },
    { key: "status", title: "Статус", value: (row) => row.status, filter: true,
      render: (row) => <><StatusChip tone={STATUS_TONE[row.status] ?? "neutral"} title={statusTitle(row, data.horizon_to)}>{row.status}</StatusChip>
        {row.unknown_operations && row.status !== "неполные нормы" ? <small className="wl-off" title={statusTitle(row, data.horizon_to)}> нормы неполные</small> : null}</> },
    // Вне реестра — своей колонкой и только когда такие есть (P5): отдельная жёлтая плашка со списком номеров не нужна.
    ...(stray ? [{ key: "registry", title: "Реестр", filter: true, hint: "Есть ли проект в реестре «Проекты»: «нет» — часы по выданной ЭТК в расчёте, в листе плана его нет",
      value: (row: WorkloadProject) => row.outside_registry ? "нет" : "есть",
      render: (row: WorkloadProject) => row.outside_registry ? <span className="wl-off">нет</span> : <span className="muted">есть</span> } satisfies DataColumn<WorkloadProject>] : []),
    { key: "hours", title: "Осталось, ч", numeric: true, value: (row) => row.hours, render: (row) => hoursless(row) ? <span className="muted">—</span> : <b className="num">{hours(row.hours, row.unknown_operations)}</b>,
      hint: "Нормочасы ЭТК × (тираж КБ − сделано)" },
    ...data.sites.map((name): DataColumn<WorkloadProject> => ({
      key: `site:${name}`, title: `${name}, ч`, numeric: true, value: (row) => row.by_site[name] ?? 0,
      render: (row) => <span className="num">{hours(row.by_site[name], row.kbs.filter((kb) => kb.site === name).reduce((sum, kb) => sum + (kb.unknown_operations ?? 0), 0))}</span>,
    })),
    { key: "unassigned", title: "Не распр., ч", numeric: true, value: (row) => row.by_site[unassigned] ?? 0,
      render: (row) => <span className="num">{hours(row.by_site[unassigned], row.kbs.filter((kb) => kb.site === unassigned).reduce((sum, kb) => sum + (kb.unknown_operations ?? 0), 0))}</span>,
      hint: "Нет заданий с исполнителями — площадка не определена; в прогнозе берёт свободную мощность любой площадки" },
    { key: "kinds", title: "Виды операций, ч", value: (row) => kindsText(row.by_kind, data.kinds), wrap: true, maxWidth: 260,
      render: (row) => <span className="wl-kinds" title={kindsText(row.by_kind, data.kinds, 10) || undefined}>{kindsText(row.by_kind, data.kinds) || "—"}</span> },
  ];
  // Сводка и полосы — по выбранному участку (F12): часы участка, его проекты, его люди.
  const lateRows = rows.filter((row) => row.status === "не успевает");
  const late = lateRows.length;
  const pastDeadline = lateRows.filter((row) => row.deadline && row.deadline < data.today).length;
  const risk = rows.filter((row) => row.status === "риск").length;
  const bare = rows.filter(hoursless).length;
  // Почему здесь проектов больше, чем в листе: вне реестра и отгруженные с остатком часов — отдельными слагаемыми.
  const strays = rows.filter((row) => row.outside_registry).length;
  const left = rows.filter((row) => row.status === SHIPPED).length;
  const parts = [`${rows.length - strays - left} в листе плана`, strays > 0 && `${strays} вне реестра`, left > 0 && `${left} уже ${plural(left, ["отгружен", "отгружены", "отгружены"])}, часы остались`].filter(Boolean);
  const total = rows.reduce((sum, row) => sum + (site === ALL ? row.hours : row.by_site[site] ?? 0), 0);
  const unknown = rows.reduce((sum, row) => sum + (site === ALL ? row.unknown_operations ?? 0
    : row.kbs.filter((kb) => kb.site === site).reduce((count, kb) => count + (kb.unknown_operations ?? 0), 0)), 0);
  const people = (data.sites.includes(site) ? [site] : data.sites).map((name) => `${name} ${data.people[name] ?? 0} чел.`).join(", ");
  const stripSites = site === ALL ? [data.shop, ...data.sites, data.unassigned] : [site];
  const siteName = site === ALL ? "" : site === unassigned ? "Не распределено" : site;
  const current = opened ? all.find((row) => row.project === opened) : undefined;
  const closeProject = () => { setOpened(""); onFocusClose?.(); };

  // Пришли за проектами вне реестра — их таблица стоит первой, а не под людьми и станками.
  const projects = <section key="projects" className="panel wl-panel" aria-label="Проекты: часы и прогноз">
      <h2>Проекты: часы и прогноз</h2>
      <DataTable
        label="Загрузка по проектам"
        rows={rows}
        columns={columns}
        rowKey={(row) => row.project}
        // Отбор по ссылке — не личный выбор: он нигде не запоминается, и ссылка всегда открывает «Нет в реестре», даже если в
        // прошлый раз здесь нажали другой отбор.
        key={onlyOutside ? "outside" : "all"}
        storageKey={onlyOutside ? undefined : "production-workload"}
        defaultPreset={onlyOutside ? OUTSIDE_PRESET : ""}
        presets={[
          { label: "Не успевают", test: (row) => row.status === "не успевает" },
          { label: "Риск", test: (row) => row.status === "риск" },
          { label: "В срок", test: (row) => row.status === "в срок" },
          { label: "Без срока", test: (row) => row.status === "без срока" },
          ...(rows.some((row) => row.status === NO_ETK) ? [{ label: "Без ЭТК", test: (row: WorkloadProject) => row.status === NO_ETK }] : []),
          ...(stray ? [{ label: OUTSIDE_PRESET, test: (row: WorkloadProject) => Boolean(row.outside_registry) }] : []),
        ]}
        searchPlaceholder="№ проекта или заказчик"
        emptyText={rows.length > 0 ? "В этом отборе проектов нет — нажмите «Все» над таблицей, чтобы показать все."
          : site === ALL ? "Работы по выданным ЭТК не осталось — всё сделано или ЭТК ещё не выданы." : "На этом участке работы нет."}
        exportName={siteName ? `Загрузка в нормочасах — ${siteName}` : "Загрузка в нормочасах"}
        onRowClick={(row) => setOpened(row.project)}
        rowTitle={(row) => `Часы проекта ${row.project}`}
      />

      <details className="wl-how">
        <summary>Как считается</summary>
        <ul>
          <li>Осталось часов по КБ = нормочасы выданной ЭТК на изделие (как у операций задания, без подготовки) × (тираж КБ − сделано).</li>
          <li>Сделано — наибольший из фактов: сдано цехом по заданиям, принято складом, отгружено; источник — в окне проекта.</li>
          <li>Участок КБ — по заданию: отдано в ЖУК или назначено монтажникам площадки; иначе «не распределено».</li>
          <li>Мощность недели = монтажники участка без отсутствующих × чистое время смены × рабочие дни (праздники и отпуска — из «Календаря цеха»).</li>
          <li>Прогноз: проекты по сроку, затем по дате открытия, занимают свободные часы с сегодняшнего дня; «не распределено» — часы любого участка. Готовность позже срока — «не успевает», ближе 3 дней — «риск».</li>
          <li>Неделя — «нужно к срокам» (часы проектов со сроком поровну по рабочим дням до срока) против мощности; больше мощности — перегруз.</li>
        </ul>
      </details>
    </section>;

  return <div className="wl">
    <div className="wl-head">
      <div className="seg-tabs wl-sites" role="radiogroup" aria-label="Участок">
        {[ALL, ...data.sites, unassigned].map((name) => <button type="button" role="radio" key={name || "all"} aria-checked={site === name}
          className={site === name ? "on" : undefined} onClick={() => setSite(name)}>{name === ALL ? "Все участки" : name === unassigned ? "Не распределено" : name}</button>)}
      </div>
      <span className="wl-summary">
        {siteName && <>{siteName}: </>}на {formatDay(data.today)} · осталось <b className="num">{unknown ? "≥ " : ""}{formatNumber(total, { digits: 0 })} ч</b> · проектов: {rows.length}{parts.length > 1 && <> = {parts.join(" + ")}</>}
        {bare > 0 && <> · без часов: {bare}</>}
        {late > 0 && <> · <span className="danger-text">не успевают: {late}</span></>}
        {risk > 0 && <> · <span className="warning-text">риск: {risk}</span></>}
        {" "}· смена {formatNumber(data.shift_hours, { digits: 1 })} ч чистого времени · {people}
      </span>
    </div>
    {error && <LoadFailure text={`${error}. Показан прежний расчёт.`} onRetry={retry} />}

    {onlyOutside && projects}
    <WeekStrip data={data} sites={stripSites} late={late} pastDeadline={pastDeadline} notes={<>
    {unknown > 0 && <div className="warning-inline wl-note">Норма времени не задана: {unknown} оп. Часы и прогноз рассчитаны только по известным нормам.</div>}
    {data.no_run.length > 0 && <div className="warning-inline wl-note">Без тиража КБ — часы не посчитаны: {data.no_run.join(", ")}. Задайте тираж в наборе проекта.</div>}</>} />

    <Fragment key="shop">{children?.(site === unassigned ? ALL : site, data)}</Fragment>

    {!onlyOutside && projects}
    {current && <ProjectHoursWindow row={current} kinds={data.kinds} horizon={data.horizon_to} openProject={openProject} close={closeProject} />}
  </div>;
}

/** Окно проекта (P11: не раскрывающаяся строка): сначала КБ, где работа осталась, сделанные — ниже. */
function ProjectHoursWindow({ row, kinds, horizon, openProject, close }: { row: WorkloadProject; kinds: string[]; horizon: string; openProject?: (project: string) => void; close: () => void }) {
  return <PageWindow size="table" label={`Часы проекта ${row.project}`} dismissable close={close}>
    <section className="panel wl-window">
      <div className="wl-window-head">
        <h2>{row.project}{row.customer ? ` · ${row.customer}` : ""}</h2>
        <StatusChip tone={STATUS_TONE[row.status] ?? "neutral"}>{row.status}</StatusChip>
        <span className="muted">{[row.deadline ? `срок ${formatDay(row.deadline)}` : "срока нет", hoursless(row) ? "" : `осталось ${hours(row.hours, row.unknown_operations)} ч`, hoursless(row) ? "" : statusTitle(row, horizon)].filter(Boolean).join(" · ")}</span>
        <button type="button" className="td-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={close}>×</button>
      </div>
      {row.kbs.length ? <KbTable row={row} kinds={kinds} />
        : <div className="empty">{row.status === NO_ETK ? "Выданной ЭТК у проекта нет — часы появятся, когда её выдадут в карточке проекта." : "По выданным ЭТК работы не осталось."}</div>}
      {openProject && !row.outside_registry && <div className="wl-window-acts"><button type="button" className="primary" onClick={() => openProject(row.project)}>Открыть проект {row.project}</button></div>}
    </section>
  </PageWindow>;
}

/** КБ, где работа ещё есть (или её тираж неизвестен), — первыми. */
const kbOpen = (kb: WorkloadKb) => kb.remaining > 0 || kb.run == null;

function KbTable({ row, kinds }: { row: WorkloadProject; kinds: string[] }) {
  const open = row.kbs.filter(kbOpen);
  const done = row.kbs.filter((kb) => !kbOpen(kb));
  return <div className="wl-window-scroll"><table className="grid wl-kbs" aria-label={`КБ проекта ${row.project}`}>
    <thead><tr><th>КБ</th><th>Наименование</th><th className="num">Тираж, шт</th><th className="num">Сделано, шт</th><th>Откуда</th><th className="num">Осталось, шт</th><th className="num">Норма на изд., ч</th><th className="num">Часов</th><th>Участок</th><th>Виды операций, ч</th></tr></thead>
    <tbody>{[...open, ...done].map((kb) => <tr key={kb.index} className={kbOpen(kb) ? undefined : "is-done"}>
      <td><b>{kb.index}</b></td>
      <td>{kb.name || <span className="muted">—</span>}</td>
      <td className="num">{kb.run ?? <span className="danger-text">нет тиража</span>}</td>
      <td className="num" title={doneTitle(kb)}>{kb.done ? formatNumber(kb.done) : "—"}</td>
      <td>{kb.done_source || <span className="muted">—</span>}</td>
      <td className="num">{formatNumber(kb.remaining)}</td>
      <td className="num">{kb.unknown_operations ? "≥ " : ""}{formatNumber(kb.unit_hours, { digits: 3 })}</td>
      <td className="num" title={kb.unknown_operations ? `Не задана норма: ${kb.unknown_operations} оп.` : undefined}><b>{hours(kb.hours, kb.unknown_operations)}</b></td>
      <td title={kb.site_note}>{kb.site}</td>
      <td className="wl-kinds">{kindsText(kb.by_kind, kinds, 4) || "—"}</td>
    </tr>)}</tbody>
  </table></div>;
}

function cellTitle(name: string, week: { start: string; end: string }, cell: WorkloadWeekSite, kinds: string[], free = false): string {
  const top = kindsText(cell.kinds, kinds);
  return [
    `${name}, неделя ${formatDay(week.start)}–${formatDay(week.end)}`,
    `Нужно к срокам: ${formatNumber(cell.demand, { digits: 1 })} ч`,
    `${free ? "Свободная мощность участков" : "Мощность"}: ${formatNumber(cell.capacity, { digits: 1 })} ч`,
    `По прогнозу занято: ${formatNumber(cell.planned, { digits: 1 })} ч`,
    ...(top ? [`Больше всего: ${top}`] : []),
  ].join("\n");
}

/** Ячейка недели: «не распределено» берёт свободную мощность любого участка — его спрос против того, что осталось у
 *  участков после их собственного спроса (перегруженный участок свободной мощности не даёт). */
export function weekCell(data: ShopWorkload, week: ShopWorkload["weeks"][number], name: string): WorkloadWeekSite {
  const empty = { capacity: 0, demand: 0, planned: 0, kinds: {} };
  const cell = week.sites[name] ?? empty;
  if (name !== data.unassigned) return cell;
  const free = data.sites.reduce((sum, site) => sum + Math.max((week.sites[site]?.capacity ?? 0) - (week.sites[site]?.demand ?? 0), 0), 0);
  return { ...cell, capacity: Math.round(free * 10) / 10 };
}

/** «Не успевают» при спокойной полосе — почему (F12): срок уже прошёл или готовность по прогнозу позже срока. */
export function lateText(late: number, pastDeadline: number): string {
  if (!late) return "";
  const why = pastDeadline === late ? "срок уже прошёл" : pastDeadline
    ? `у ${pastDeadline} срок уже прошёл, у остальных готовность по прогнозу позже срока` : "готовность по прогнозу позже срока";
  return `не успевают ${late} ${plural(late, ["проект", "проекта", "проектов"])} — ${why}`;
}

/** Одна картина мощности (P5): в строке «Весь цех» видно, сколько из нужного уже на участках, а сколько не распределено. */
function WeekStrip({ data, sites, late, pastDeadline, notes }: { data: ShopWorkload; sites: string[]; late: number; pastDeadline: number; notes: ReactNode }) {
  const overloads = data.bottlenecks.filter((item) => sites.includes(item.site) || (sites.includes(data.unassigned) && item.site === data.shop));
  return <section className="panel wl-panel" aria-label="Загрузка по неделям">
    <div className="wl-strip-head">
      <h2>Нужно к срокам и мощность по неделям</h2>
      <span className="wl-legend" aria-hidden="true"><span><i className="wl-key need" />на участках</span><span><i className="wl-key free" />не распределено</span><span><i className="wl-key cap" />свободная мощность</span><span><i className="wl-key edge" />предел мощности</span></span>
    </div>
    <div className="wl-strip-wrap">
      <table className="wl-strip">
        <thead><tr><th scope="col">Участок</th>{data.weeks.map((week) => <th scope="col" key={week.start} className="num">{weekText(week.start, week.end)}</th>)}</tr></thead>
        <tbody>{sites.map((name) => <tr key={name}>
          <th scope="row">{name === data.unassigned ? <>Не распределено<small> · на свободную мощность</small></> : name}
            {name !== data.shop && name !== data.unassigned && <small> · {data.people[name] ?? 0} чел.</small>}</th>
          {data.weeks.map((week) => {
            const cell = weekCell(data, week, name);
            const over = cell.demand > cell.capacity;
            const percent = cell.capacity > 0 ? Math.round((cell.demand / cell.capacity) * 100) : null;
            const title = cellTitle(name, week, cell, data.kinds, name === data.unassigned);
            // Шкала ячейки — большее из нужного и мощности: перегруз выходит за черту предела, а не упирается в край.
            const scale = Math.max(cell.demand, cell.capacity);
            const loose = name === data.unassigned ? cell.demand : name === data.shop ? Math.min(week.sites[data.unassigned]?.demand ?? 0, cell.demand) : 0;
            const part = (value: number) => ({ width: `${scale > 0 ? (value / scale) * 100 : 0}%` });
            const none = cell.capacity <= 0 && cell.demand <= 0;
            return <td key={week.start} title={title} aria-label={title} className={over ? "over" : cell.demand <= 0 ? "idle" : undefined}>
              {none ? <span className="wl-pct muted">—</span> : <>
                <span className="wl-track"><i style={part(cell.demand - loose)} /><i className="free" style={part(loose)} />{over && cell.capacity > 0 && <u style={{ left: `${(cell.capacity / scale) * 100}%` }} />}</span>
                <span className="wl-pct num"><b>{percent === null ? "нет мощности" : `${percent} %`}</b> <small>{formatNumber(cell.demand, { digits: Number.isInteger(cell.demand) ? 0 : 1 })}/{formatNumber(cell.capacity, { digits: 0 })} ч</small></span></>}
            </td>;
          })}
        </tr>)}</tbody>
      </table>
    </div>
    {overloads.length > 0
      ? <div className="wl-bottlenecks"><b>Узкие места:</b> {overloads.slice(0, 4).map((item) => <span key={`${item.site}:${item.start}`}>
          {item.site}, {formatDayMonth(item.start)} — {item.kinds.map(([kind, value]) => `${kind} ${formatNumber(value, { digits: 0 })} ч`).join(", ")}</span>)}</div>
      : <div className="wl-bottlenecks muted">Перегруза к срокам на {data.weeks.length} {plural(data.weeks.length, ["неделю", "недели", "недель"])} нет{late ? <>; <span className="danger-text">{lateText(late, pastDeadline)}</span></> : ""}.</div>}
    {notes}
  </section>;
}
