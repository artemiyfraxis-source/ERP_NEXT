import { useEffect, useMemo, useState } from "react";
import { failureText, productionApi, type ShopWorkload, type WorkloadKb, type WorkloadProject, type WorkloadWeekSite } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { LoadFailure, LoadSkeleton } from "./PlanLoadStates";
import { StatusChip } from "./StatusChip";
import type { Tone } from "./statusTone";
import { formatDay, formatDayMonth, formatNumber, plural } from "./format";
import { setUrlParam, urlParam } from "./navigation";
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

export function ShopWorkloadView({ openProject }: {
  /** Открывает карточку проекта; без доступа — нет, номера остаются текстом. */
  openProject?: (project: string) => void;
}) {
  const [data, setData] = useState<ShopWorkload | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [noEtkShown, setNoEtkShown] = useState(false);
  // Участок в адресе (`?site=ЖУК`): F5 и «Назад» возвращают тот же отбор (SHELL-21); неизвестный — «Все участки».
  const [picked, setPicked] = useState(() => urlParam("site"));
  const site = data && ![...data.sites, data.unassigned].includes(picked) ? ALL : picked;
  const setSite = (next: string) => { setPicked(next); setUrlParam("site", next, ALL); };

  useEffect(() => {
    let live = true;
    setError("");
    productionApi.workload()
      .then((result) => { if (live) setData(result); })
      .catch((reason) => { if (live) setError(failureText(reason, "Загрузка цеха не посчитана")); });
    return () => { live = false; };
  }, [attempt]);

  const rows = useMemo(() => (data?.projects ?? []).filter((row) => site === ALL || (row.by_site[site] ?? 0) > 0
    || row.kbs.some((kb) => kb.site === site && kb.unknown_operations && kb.remaining > 0)), [data, site]);

  if (error) return <LoadFailure text={error} onRetry={() => setAttempt((count) => count + 1)} />;
  if (!data) return <LoadSkeleton />;

  const unassigned = data.unassigned;
  const noEtk = data.no_etk ?? [];
  const columns: DataColumn<WorkloadProject>[] = [
    { key: "project", title: "Проект", value: (row) => row.project, render: (row) => <><b>{row.project}</b>
      {row.outside_registry && <small className="wl-off" title="Проекта нет в реестре «Проекты» и в листе «Загрузка цеха»; часы по выданной ЭТК в расчёте"> нет в реестре</small>}</> },
    { key: "customer", title: "Заказчик", value: (row) => row.customer, render: (row) => row.customer || <span className="muted">—</span>, filter: true },
    { key: "deadline", title: "Срок", value: (row) => row.deadline ?? "", render: (row) => row.deadline ? <span className="num">{formatDay(row.deadline)}</span> : <span className="muted">—</span> },
    { key: "hours", title: "Осталось, ч", numeric: true, value: (row) => row.hours, render: (row) => <b className="num">{hours(row.hours, row.unknown_operations)}</b>,
      hint: "Нормочасы ЭТК × (тираж КБ − сделано)" },
    ...data.sites.map((name): DataColumn<WorkloadProject> => ({
      key: `site:${name}`, title: `${name}, ч`, numeric: true, value: (row) => row.by_site[name] ?? 0,
      render: (row) => <span className="num">{hours(row.by_site[name], row.kbs.filter((kb) => kb.site === name).reduce((sum, kb) => sum + (kb.unknown_operations ?? 0), 0))}</span>,
    })),
    { key: "unassigned", title: "Не распр., ч", numeric: true, value: (row) => row.by_site[unassigned] ?? 0,
      render: (row) => <span className="num">{hours(row.by_site[unassigned], row.kbs.filter((kb) => kb.site === unassigned).reduce((sum, kb) => sum + (kb.unknown_operations ?? 0), 0))}</span>,
      hint: "Нет заданий с исполнителями — площадка не определена; в прогнозе берёт свободную мощность любой площадки" },
    { key: "ready", title: "Расчётная готовность", value: (row) => row.ready ?? "9999",
      render: (row) => row.unknown_operations ? <span className="warning-text">не задана норма</span>
        : row.ready ? <span className="num">{formatDay(row.ready)}</span> : <span className="danger-text">позже {formatDay(data.horizon_to)}</span> },
    { key: "status", title: "Статус", value: (row) => row.status, filter: true,
      render: (row) => <><StatusChip tone={STATUS_TONE[row.status] ?? "neutral"} title={statusTitle(row, data.horizon_to)}>{row.status}</StatusChip>
        {row.unknown_operations && row.status !== "неполные нормы" ? <small className="wl-off" title={statusTitle(row, data.horizon_to)}> нормы неполные</small> : null}</> },
    // Последней и с потолком ширины: на 1366 «Статус» не уходит за край (F13); полный текст — в подсказке.
    { key: "kinds", title: "Виды операций, ч", value: (row) => kindsText(row.by_kind, data.kinds), wrap: true, maxWidth: 260,
      render: (row) => <span className="wl-kinds" title={kindsText(row.by_kind, data.kinds, 10) || undefined}>{kindsText(row.by_kind, data.kinds) || "—"}</span> },
  ];
  // Сводка и полосы — по выбранному участку (F12): часы участка, его проекты, его люди.
  const lateRows = rows.filter((row) => row.status === "не успевает");
  const late = lateRows.length;
  const pastDeadline = lateRows.filter((row) => row.deadline && row.deadline < data.today).length;
  const risk = rows.filter((row) => row.status === "риск").length;
  const total = rows.reduce((sum, row) => sum + (site === ALL ? row.hours : row.by_site[site] ?? 0), 0);
  const unknown = rows.reduce((sum, row) => sum + (site === ALL ? row.unknown_operations ?? 0
    : row.kbs.filter((kb) => kb.site === site).reduce((count, kb) => count + (kb.unknown_operations ?? 0), 0)), 0);
  const people = (data.sites.includes(site) ? [site] : data.sites).map((name) => `${name} ${data.people[name] ?? 0} чел.`).join(", ");
  const stripSites = site === ALL ? [data.shop, ...data.sites, data.unassigned] : [site];
  const siteName = site === ALL ? "" : site === unassigned ? "Не распределено" : site;

  return <div className="wl">
    <div className="wl-head">
      <div className="seg-tabs wl-sites" role="radiogroup" aria-label="Участок">
        {[ALL, ...data.sites, unassigned].map((name) => <button type="button" role="radio" key={name || "all"} aria-checked={site === name}
          className={site === name ? "on" : undefined} onClick={() => setSite(name)}>{name === ALL ? "Все участки" : name === unassigned ? "Не распределено" : name}</button>)}
      </div>
      <span className="wl-summary">
        {siteName && <>{siteName}: </>}на {formatDay(data.today)} · осталось <b className="num">{unknown ? "≥ " : ""}{formatNumber(total, { digits: 0 })} ч</b> в {rows.length} {plural(rows.length, ["проекте", "проектах", "проектах"])}
        {late > 0 && <> · <span className="danger-text">не успевают: {late}</span></>}
        {risk > 0 && <> · <span className="warning-text">риск: {risk}</span></>}
        {" "}· смена {formatNumber(data.shift_hours, { digits: 1 })} ч чистого времени · {people}
      </span>
    </div>

    {unknown > 0 && <div className="warning-inline wl-note">Норма времени не задана: {unknown} оп. Часы и прогноз рассчитаны только по известным нормам.</div>}
    <WeekStrip data={data} sites={stripSites} late={late} pastDeadline={pastDeadline} />

    {data.no_run.length > 0 && <div className="warning-inline wl-note">Без тиража КБ — часы не посчитаны: {data.no_run.join(", ")}. Задайте тираж в наборе проекта.</div>}
    {noEtk.length > 0 && <div className="wl-noetk">
      <button type="button" className={`calendar-chip${noEtkShown ? " active" : ""}`} aria-expanded={noEtkShown}
        title="Проекты листа без выданной ЭТК — часов у них нет" onClick={() => setNoEtkShown((shown) => !shown)}>
        Без ЭТК: {noEtk.length} {plural(noEtk.length, ["проект", "проекта", "проектов"])} → {noEtkShown ? "скрыть" : "показать"}
      </button>
      {noEtkShown && <ul aria-label="Проекты без выданной ЭТК">{noEtk.map((project) => <li key={project}>
        {openProject ? <button type="button" className="secondary small" title={`Открыть проект ${project}`} onClick={() => openProject(project)}>{project}</button> : <span>{project}</span>}
      </li>)}</ul>}
    </div>}
    {(data.outside?.length ?? 0) > 0 && <div className="warning-inline wl-note">
      Нет в реестре «Проекты» — в листе «Загрузка цеха» их нет, часы по выданной ЭТК в расчёте: {data.outside!.map((item) => `${item.project} (${item.hours > 0 ? `${hours(item.hours, item.unknown_operations)} ч` : "норма не задана"})`).join(", ")}.
    </div>}

    <DataTable
      label="Загрузка по проектам"
      rows={rows}
      columns={columns}
      rowKey={(row) => row.project}
      storageKey="production-workload"
      presets={[
        { label: "Не успевают", test: (row) => row.status === "не успевает" },
        { label: "Риск", test: (row) => row.status === "риск" },
        { label: "В срок", test: (row) => row.status === "в срок" },
        { label: "Без срока", test: (row) => row.status === "без срока" },
      ]}
      searchPlaceholder="№ проекта или заказчик"
      emptyText={rows.length > 0 ? "В этом отборе проектов нет — нажмите «Все» над таблицей, чтобы показать все."
        : site === ALL ? "Работы по выданным ЭТК не осталось — всё сделано или ЭТК ещё не выданы." : "На этом участке работы нет."}
      exportName={siteName ? `Загрузка в нормочасах — ${siteName}` : "Загрузка в нормочасах"}
      renderDetail={(row) => <KbTable row={row} kinds={data.kinds} />}
      rowTitle={() => "КБ проекта — по щелчку"}
    />

    <details className="wl-how">
      <summary>Как считается</summary>
      <ul>
        <li>Осталось часов по КБ = нормочасы выданной ЭТК на изделие (как у операций задания, без подготовки) × (тираж КБ − сделано).</li>
        <li>Сделано — наибольший из фактов: сдано цехом по заданиям, принято складом, отгружено; источник — в подсказке.</li>
        <li>Участок КБ — по заданию: отдано в ЖУК или назначено монтажникам площадки; иначе «не распределено».</li>
        <li>Мощность недели = монтажники участка без отсутствующих × чистое время смены × рабочие дни (праздники и отпуска — из «Календаря цеха»).</li>
        <li>Прогноз: проекты по сроку, затем по дате открытия, занимают свободные часы с сегодняшнего дня; «не распределено» — часы любого участка. Готовность позже срока — «не успевает», ближе 3 дней — «риск».</li>
        <li>Полоса недели — «нужно к срокам» (часы проектов со сроком поровну по рабочим дням до срока) против мощности; больше мощности — перегруз.</li>
      </ul>
    </details>
  </div>;
}

function KbTable({ row, kinds }: { row: WorkloadProject; kinds: string[] }) {
  return <table className="grid wl-kbs" aria-label={`КБ проекта ${row.project}`}>
    <thead><tr><th>КБ</th><th>Наименование</th><th className="num">Тираж</th><th className="num">Сделано</th><th className="num">Осталось, шт</th><th className="num">Норма на изд., ч</th><th className="num">Часов</th><th>Участок</th><th>Виды операций, ч</th></tr></thead>
    <tbody>{row.kbs.map((kb) => <tr key={kb.index}>
      <td><b>{kb.index}</b></td>
      <td>{kb.name || <span className="muted">—</span>}</td>
      <td className="num">{kb.run ?? <span className="danger-text">нет тиража</span>}</td>
      <td className="num" title={doneTitle(kb)}>{kb.done ? formatNumber(kb.done) : "—"}{kb.done_source && <small className="wl-source"> {kb.done_source}</small>}</td>
      <td className="num">{formatNumber(kb.remaining)}</td>
      <td className="num">{kb.unknown_operations ? "≥ " : ""}{formatNumber(kb.unit_hours, { digits: 3 })}</td>
      <td className="num" title={kb.unknown_operations ? `Не задана норма: ${kb.unknown_operations} оп.` : undefined}><b>{hours(kb.hours, kb.unknown_operations)}</b></td>
      <td title={kb.site_note}>{kb.site}</td>
      <td className="wl-kinds">{kindsText(kb.by_kind, kinds, 4) || "—"}</td>
    </tr>)}</tbody>
  </table>;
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
function weekCell(data: ShopWorkload, week: ShopWorkload["weeks"][number], name: string): WorkloadWeekSite {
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

function WeekStrip({ data, sites, late, pastDeadline }: { data: ShopWorkload; sites: string[]; late: number; pastDeadline: number }) {
  const overloads = data.bottlenecks.filter((item) => sites.includes(item.site) || (sites.includes(data.unassigned) && item.site === data.shop));
  return <section className="panel wl-strip-panel" aria-label="Загрузка по неделям">
    <div className="wl-strip-head">
      <h2>Нужно к срокам и мощность по неделям</h2>
      <span className="wl-legend" aria-hidden="true"><i className="wl-key need" />нужно к срокам <i className="wl-key cap" />мощность <i className="wl-key over" />перегруз</span>
    </div>
    <div className="wl-strip-wrap">
      <table className="wl-strip">
        <thead><tr><th scope="col">Участок</th>{data.weeks.map((week) => <th scope="col" key={week.start} className="num">{weekText(week.start, week.end)}</th>)}</tr></thead>
        <tbody>{sites.map((name) => <tr key={name}>
          <th scope="row">{name === data.unassigned ? <>Не распределено<small> · свободная мощность цеха</small></> : name}
            {name !== data.shop && name !== data.unassigned && <small> · {data.people[name] ?? 0} чел.</small>}</th>
          {data.weeks.map((week) => {
            const cell = weekCell(data, week, name);
            const over = cell.demand > cell.capacity;
            const share = cell.capacity > 0 ? Math.min(cell.demand / cell.capacity, 1) : cell.demand > 0 ? 1 : 0;
            const percent = cell.capacity > 0 ? Math.round((cell.demand / cell.capacity) * 100) : null;
            const title = cellTitle(name, week, cell, data.kinds, name === data.unassigned);
            return <td key={week.start} title={title} aria-label={title} className={over ? "over" : undefined}>
              <span className="wl-track"><i style={{ width: `${share * 100}%` }} /></span>
              <span className="wl-pct num">{cell.capacity <= 0 && cell.demand <= 0 ? "—" : `${formatNumber(cell.demand, { digits: Number.isInteger(cell.demand) ? 0 : 1 })}/${formatNumber(cell.capacity, { digits: 0 })} ч · ${percent === null ? "нет мощности" : `${percent} %`}`}</span>
            </td>;
          })}
        </tr>)}</tbody>
      </table>
    </div>
    {overloads.length > 0
      ? <div className="wl-bottlenecks"><b>Узкие места:</b> {overloads.slice(0, 4).map((item) => <span key={`${item.site}:${item.start}`}>
          {item.site}, {formatDayMonth(item.start)} — {item.kinds.map(([kind, value]) => `${kind} ${formatNumber(value, { digits: 0 })} ч`).join(", ")}
          {" "}(нужно {formatNumber(item.demand, { digits: 0 })} ч при мощности {formatNumber(item.capacity, { digits: 0 })} ч)</span>)}</div>
      : <div className="wl-bottlenecks muted">Перегруза к срокам на {data.weeks.length} {plural(data.weeks.length, ["неделю", "недели", "недель"])} нет{late ? <>; <span className="danger-text">{lateText(late, pastDeadline)}</span></> : ""}.</div>}
  </section>;
}
