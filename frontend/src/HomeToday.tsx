import { useEffect, useMemo, useRef, useState } from "react";
import { api, failureText, operationsApi, productionApi, type Principal, type ProductionTask } from "./api";
import { canAct, hasFullAccess, openPlace, worksByDepartment, type NavCapabilities, type NavItem } from "./navigation";
import { countLabel, formatDayMonth } from "./format";
import { formatServerClock, formatServerMoment, parseServerTime } from "./serverTime";
import { PageWindow } from "./PageWindow";
import { OperationEtk } from "./ProductionWorkForms";
import { notificationKind } from "./notificationLabels";
import { notificationsApi, openNotificationPlace, type LinkedNotification } from "./notificationLinks";
import { NOTIFICATIONS_CHANGED } from "./NotificationBell";
import "./homeToday.css";

/* Главная «Сегодня» (RD5a, макеты 01-home-today, 01b-…-operator-tablet, 05-home-proposal прохода 09.12.2026): вместо
   плиток блоков — «Мои дела»: строка на то, что ждёт этого человека (сколько, ближайшая дата, что именно, действие),
   строки — от `GET /api/today` по правам; у монтажника сверху его операции на сегодня (`GET /api/production/my`).
   Справа — последние уведомления; «Быстрый переход» убран (09.12/21.12: повторял меню «Моя работа»). */

export interface TodayRow {
  key: string;
  group: string;
  label: string;
  count: number;
  forms: [string, string, string];
  date: string | null;
  date_label: string;
  overdue: boolean;
  hint: string;
  extra: string;
  section: string;
  params: Record<string, string>;
  action: string;
}

export const todayApi = {
  /** Быстрая часть; `later: ["projects"]` — строки «Проекты» и «Техкарты» придут отдельным запросом. */
  rows: () => api<{ today: string; rows: TodayRow[]; later?: string[] }>("/api/today"),
  /** Строки «Проекты» и «Техкарты» — набор фактов списка «Проекты» (до секунды): после остальной главной. */
  projectRows: () => api<{ today: string; rows: TodayRow[] }>("/api/today/projects"),
};

const WEEKDAYS = ["воскресенье", "понедельник", "вторник", "среда", "четверг", "пятница", "суббота"];

/** «четверг, 10.12.2026» — день цеха рядом с приветствием (макет 05-home-proposal); день присылает сервер (`today`),
 *  часы браузера (другой пояс, сбитые часы планшета) его не решают. */
export function todayLine(serverDay: string): string {
  const day = parseServerTime(serverDay);
  if (!day) return "";
  return `${WEEKDAYS[day.getDay()]}, ${String(day.getDate()).padStart(2, "0")}.${String(day.getMonth() + 1).padStart(2, "0")}.${day.getFullYear()}`;
}

/** `count` — сколько дел (строк) в группе: заявки, ЭТК и проекты — разные единицы, их числа не складываются. */
export interface DeedGroup { title: string; count: number; rows: TodayRow[] }

export const DEEDS = (count: number) => countLabel(count, ["дело", "дела", "дел"]);

/** Дела с работой — по группам, группы по ближайшей дате (без даты — в конце, порядок сервера); пустые — отдельно. */
export function deedGroups(rows: TodayRow[]): { groups: DeedGroup[]; empty: string[] } {
  const groups = new Map<string, DeedGroup>();
  for (const row of rows) {
    if (row.count <= 0) continue;
    const group = groups.get(row.group) ?? { title: row.group, count: 0, rows: [] };
    group.count += 1;
    group.rows.push(row);
    groups.set(row.group, group);
  }
  const first = (group: DeedGroup) => group.rows.map((row) => row.date ?? "9999").sort()[0];
  const ordered = [...groups.values()].map((group, index) => ({ group, index }))
    .sort((a, b) => first(a.group).localeCompare(first(b.group)) || a.index - b.index).map(({ group }) => group);
  // «Выпустить ЭТК» → «выпустить ЭТК»: строчная только первая буква, сокращения остаются.
  const empty = rows.filter((row) => row.count <= 0).map((row) => row.label.charAt(0).toLowerCase() + row.label.slice(1));
  return { groups: ordered, empty: [...new Set(empty)] };
}

/** Дела этого человека: строки, что ведут в экраны его «Моей работы». Сервер считает по правам, а у бригадира права
 *  и склада, и цеха — кладовщику и контролёру ОТК на этом уровне чужие строки не нужны. Полный доступ видит всё. */
export function myDeeds(rows: TodayRow[], principal: Principal, workItems: NavItem[]): TodayRow[] {
  if (hasFullAccess(principal)) return rows;
  const sections = new Set<string>(workItems.map((item) => item.id));
  return rows.filter((row) => sections.has(row.section));
}

/** «Могу помочь»: дела по правам вне своей работы. Только когда «Моя работа» выбрана по отделу сотрудника — мастер всё ещё
 *  может принять поставку, но это не его первая строка. Права те же: сервер уже отдал только то, что человеку открыто. */
export function helpDeeds(rows: TodayRow[], principal: Principal, workItems: NavItem[], capabilities: NavCapabilities = {}): TodayRow[] {
  if (hasFullAccess(principal) || !worksByDepartment(principal, capabilities)) return [];
  const sections = new Set<string>(workItems.map((item) => item.id));
  return rows.filter((row) => !sections.has(row.section));
}

/** Сколько дел ведёт в каждый раздел: цифры меню «Моя работа». */
export function sectionCounts(rows: TodayRow[]): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const row of rows) counts[row.section] = (counts[row.section] ?? 0) + Math.max(0, row.count);
  return counts;
}

export function openRow(row: Pick<TodayRow, "section" | "params">) {
  openPlace(row.section, row.params);
}

/** `later` — строки «Проекты»/«Техкарты»: не нужны (none), считаются (loading), не посчитаны (error, `laterError`). */
export type TodayData = { today: string; rows: TodayRow[]; later: "none" | "loading" | "error"; laterError?: string };
/** Строки второго запроса (`/api/today/projects`). */
const PROJECT_ROW_KEYS = new Set(["deadlines_hot", "no_deadline", "etk_draft", "no_techcard"]);
export type Load<T> = { state: "loading" } | { state: "error"; error: string } | { state: "ready"; data: T };

/** «Мои дела» — для главной и цифр меню «Моя работа», двумя запросами. `quickKey` — перечитать быструю часть
 *  (`/api/today`, цифры меню; прежние цифры видны, пока идёт запрос). `projectsKey` — строки «Проекты»/«Техкарты»
 *  (`/api/today/projects`, полный набор фактов списка «Проекты», до секунды): только пока открыта главная (не `null`) и
 *  только когда быстрая часть их обещала; меню их не перечитывает — до следующего захода на главную видны прежние.
 *  Без входа (`null`) ничего не спрашивает. */
export function useToday(principal: Principal | null, quickKey: unknown = 0, projectsKey: number | null = null): Load<TodayData> {
  const [load, setLoad] = useState<Load<TodayData>>({ state: "loading" });
  const [wantsProjects, setWantsProjects] = useState(false);
  const userId = principal?.user.id, level = principal?.access_level;
  const onHome = useRef(projectsKey !== null);
  onHome.current = projectsKey !== null;
  useEffect(() => {
    if (!userId) return;
    let live = true;
    todayApi.rows()
      .then((result) => {
        if (!live) return;
        const later = (result.later ?? []).includes("projects");
        setWantsProjects(later);
        // Строки проектов остаются прежними до своего запроса; на главной до него — «считаю…».
        setLoad((current) => {
          const kept = later && current.state === "ready" ? current.data.rows.filter((row) => PROJECT_ROW_KEYS.has(row.key)) : [];
          const stage = !later ? "none" : current.state === "ready" && current.data.later !== "none" ? current.data.later
            : onHome.current && !kept.length ? "loading" : "none";
          return { state: "ready", data: { today: result.today ?? "", later: stage, rows: [...(result.rows ?? []), ...kept],
            laterError: current.state === "ready" ? current.data.laterError : undefined } };
        });
      })
      .catch((reason) => { if (live) setLoad({ state: "error", error: failureText(reason, "Дела не загрузились") }); });
    return () => { live = false; };
  }, [userId, level, quickKey]);
  useEffect(() => {
    if (!userId || projectsKey === null || !wantsProjects) return;
    let live = true;
    setLoad((current) => current.state !== "ready" ? current : { state: "ready", data: { ...current.data, later: "loading" } });
    todayApi.projectRows()
      .then((more) => { if (live) setLoad((current) => current.state !== "ready" ? current : { state: "ready", data: {
        ...current.data, later: "none", laterError: undefined,
        rows: [...current.data.rows.filter((row) => !PROJECT_ROW_KEYS.has(row.key)), ...(more.rows ?? [])],
      } }); })
      .catch((reason) => { if (live) setLoad((current) => current.state !== "ready" ? current : { state: "ready", data: {
        ...current.data, later: "error", laterError: failureText(reason, "не посчитаны"),
      } }); });
    return () => { live = false; };
  }, [userId, level, projectsKey, wantsProjects]);
  return load;
}

// --- Операции монтажника на сегодня -----------------------------------------------------------------------------------

export interface MyOperation { task: ProductionTask; operation: ProductionTask["operations"][number] }

const planStart = ({ operation }: MyOperation) => operation.my_share?.planned_start ?? operation.planned_start;
const planFinish = ({ operation }: MyOperation) => operation.my_share?.planned_finish ?? operation.planned_finish;
const isDone = ({ operation }: MyOperation) => operation.state === "выполнена" || operation.readiness?.state === "done"
  || Boolean(operation.my_share?.finished_at);

/** На сегодня: начатые и всё, что запланировано на сегодня и раньше; без плана — тоже (мастер ещё не назначил время).
 *  «Сегодня» — день цеха от сервера (`serverDay`, «2026-12-10»). */
export function todayOperations(tasks: ProductionTask[], serverDay: string): { open: MyOperation[]; done: number } {
  const end = moscowDayEnd(serverDay);
  const all = tasks.flatMap((task) => task.operations.map((operation) => ({ task, operation })));
  const open = all.filter((item) => !isDone(item)).filter((item) => {
    if (item.operation.state === "в работе") return true;
    const start = parseServerTime(planStart(item));
    return !start || start < end;
  });
  return { open, done: all.length - all.filter((item) => !isDone(item)).length };
}

/** Конец дня цеха: полночь по Москве после `serverDay` («2026-12-10» → 11.12 00:00 MSK), в какой бы зоне ни был браузер. */
export function moscowDayEnd(serverDay: string): Date {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(serverDay);
  if (!match) return new Date(Date.now() + 86_400_000);
  const next = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]) + 1));
  return parseServerTime(`${next.toISOString().slice(0, 10)}T00:00:00`) ?? next;
}

/** «09.12 09:07–10:03»; через полночь — обе даты: «08.12 17:19 – 09.12 09:06». */
export function planWindow(start: string, finish: string | null | undefined): string {
  if (!finish) return formatServerMoment(start);
  const from = formatServerMoment(start), to = formatServerMoment(finish);
  return from.slice(0, 5) === to.slice(0, 5) ? `${from}–${formatServerClock(finish)}` : `${from} – ${to}`;
}

/** На сколько дней просрочен план: конец плана раньше начала дня цеха (`serverDay`); 0 — не просрочен. */
export function overdueDays(finish: string | null | undefined, serverDay: string): number {
  const end = parseServerTime(finish);
  if (!end) return 0;
  const dayStart = moscowDayEnd(serverDay).getTime() - 86_400_000;
  return end.getTime() >= dayStart ? 0 : Math.ceil((dayStart - end.getTime()) / 86_400_000);
}

function OperationCard({ item, openEtk, serverDay }: { item: MyOperation; openEtk: () => void; serverDay: string }) {
  const { task, operation } = item;
  const running = operation.state === "в работе";
  const readiness = operation.readiness;
  const ready = running || readiness?.state === "ready" || readiness?.state === "assembly" || (!readiness && operation.first);
  const start = planStart(item), finish = planFinish(item);
  const plan = start ? `план ${planWindow(start, finish)}` : "без плана";
  const late = overdueDays(finish ?? start, serverDay);
  const where = [task.project, task.item ? `КБ${task.item.replace(/^КБ/i, "")}` : "", task.name, task.number, plan].filter(Boolean).join(" · ");
  const waits = readiness?.state === "waiting_stage" ? `Ждёт этап ${readiness.source_position ?? ""}`.trim()
    : readiness?.state === "waiting_master" ? "Ждёт мастера" : "Ждёт входа";
  return <article className={ready ? "home-op" : "home-op waiting"}>
    <div className="home-op-text">
      <h3>{operation.stage}</h3>
      <p className="home-op-where">{where}{late > 0 && <> · <span className="tone-danger">просрочено на {countLabel(late, ["день", "дня", "дней"])}</span></>}</p>
      {/* Ожидание названо кнопкой, работа уже идёт — подсказки «можно начинать» там не нужно. */}
      {readiness?.text && !running && readiness.state !== "waiting_stage" && <p className="home-op-state">{readiness.text}</p>}
    </div>
    <div className="home-op-actions">
      <button type="button" className="secondary" onClick={openEtk}>ЭТК</button>
      {ready
        ? <button type="button" className="primary" onClick={() => openPlace("myops", { operation: operation.id })}>{running ? "Продолжить" : "Начать"}</button>
        : <button type="button" className="secondary" disabled>{waits}</button>}
    </div>
  </article>;
}

/** `own` — «Задания» среди своих экранов (монтажник): пустой список и ошибка видны. Иначе (бригадир, админ) блок
 *  появляется, только когда на человека правда назначены операции. */
function MyOperations({ principal, own, serverDay }: { principal: Principal; own: boolean; serverDay: string }) {
  const [load, setLoad] = useState<Load<ProductionTask[]>>({ state: "loading" });
  const [etk, setEtk] = useState<MyOperation | null>(null);
  useEffect(() => {
    let live = true;
    productionApi.mine()
      .then((result) => { if (live) setLoad({ state: "ready", data: result.tasks ?? [] }); })
      .catch((reason) => { if (live) setLoad({ state: "error", error: failureText(reason, "Операции не загрузились") }); });
    return () => { live = false; };
  }, []);
  const today = useMemo(() => load.state === "ready" && serverDay ? todayOperations(load.data, serverDay) : null, [load, serverDay]);
  if (!own && !today?.open.length) return null;
  return <section className="home-ops" aria-label="Мои операции на сегодня">
    {load.state === "loading" && <div className="empty">Загрузка операций…</div>}
    {load.state === "error" && <div className="error-banner" role="status">{load.error}</div>}
    {today && !today.open.length && <div className="panel home-ops-empty">На сегодня операций нет — следующие назначит мастер.</div>}
    {today?.open.map((item) => <OperationCard key={`${item.task.id}:${item.operation.id}`} item={item} openEtk={() => setEtk(item)} serverDay={serverDay} />)}
    {today && <p className="home-ops-foot">
      {today.done ? `Выполнено: ${today.done} · ` : ""}
      <button type="button" className="link-button" onClick={() => openPlace("myops")}>все мои операции — в «Задания» →</button>
    </p>}
    {etk && <PageWindow label={`ЭТК: ${etk.operation.stage}`} size="table" dismissable close={() => setEtk(null)}>
      <OperationEtk principal={principal} allowMachineLoad={false} task={etk.task} operation={etk.operation}
        title={`${etk.task.project} · ${etk.operation.stage}`} close={() => setEtk(null)} />
    </PageWindow>}
  </section>;
}

// --- Мои дела ---------------------------------------------------------------------------------------------------------

function DeedDate({ row }: { row: TodayRow }) {
  if (!row.date) return <span className="muted">—</span>;
  return <span className={row.overdue ? "tone-danger" : undefined}>{row.date_label} {formatDayMonth(row.date)}</span>;
}

function DeedRows({ groups, urgent }: { groups: DeedGroup[]; urgent?: string }) {
  return <table className="home-deeds-table">
    <thead><tr><th scope="col">Что сделать</th><th scope="col" className="num">Сколько</th><th scope="col">Срок</th><th scope="col">Что именно</th><th scope="col"><span className="visually-hidden-text">Действие</span></th></tr></thead>
    {groups.map((group) => <tbody key={group.title}>
      <tr className="home-group"><th scope="rowgroup" colSpan={5}>{group.title} · {DEEDS(group.count)}</th></tr>
      {group.rows.map((row) => <tr key={row.key} className="home-deed" onClick={() => openRow(row)}>
        <td className="home-deed-label">{row.label}</td>
        <td className="num">{countLabel(row.count, row.forms)}</td>
        <td className="home-deed-date"><DeedDate row={row} /></td>
        <td className="home-deed-hint" title={[row.hint, row.extra].filter(Boolean).join(" · ")}><span className="home-deed-hint-text">{[row.hint, row.extra].filter(Boolean).join(" · ") || <span className="muted">—</span>}</span></td>
        <td className="home-deed-action"><button type="button" className={row.key === urgent ? "primary small" : "secondary small"} onClick={(event) => { event.stopPropagation(); openRow(row); }}>{row.action}</button></td>
      </tr>)}
    </tbody>)}
  </table>;
}

function Deeds({ load, help, pending, laterError }: { load: Load<TodayRow[]>; help: TodayRow[]; pending: string[]; laterError: string }) {
  const view = load.state === "ready" ? deedGroups(load.data) : null;
  const helpView = deedGroups(help).groups;
  const total = view?.groups.reduce((sum, group) => sum + group.count, 0) ?? 0;
  // Одна главная кнопка на экране — у дела, которое нужно раньше всех (первая строка первой группы).
  const urgent = view?.groups[0]?.rows[0]?.key;
  return <section className="panel home-deeds" aria-labelledby="home-deeds-title">
    <header className="home-panel-head">
      <h2 id="home-deeds-title">Мои дела {view && total > 0 && <span className="home-count">{DEEDS(total)}</span>}</h2>
      {view && view.groups.length > 1 && <span className="muted">сначала то, что нужно раньше</span>}
    </header>
    {load.state === "loading" && <div className="empty">Загрузка…</div>}
    {load.state === "error" && <div className="error-banner" role="status">{load.error}</div>}
    {view && !view.groups.length && !helpView.length && !pending.length && !laterError && <div className="empty home-empty">На сегодня дел нет.</div>}
    {view && view.groups.length > 0 && <DeedRows groups={view.groups} urgent={urgent} />}
    {view && !view.groups.length && helpView.length > 0 && <div className="empty home-empty">Своих дел на сегодня нет.</div>}
    {view && view.empty.length > 0 && <p className="home-deeds-foot">Пусто: {view.empty.join(", ")}.</p>}
    {helpView.length > 0 && <>
      <p className="home-deeds-help muted">Могу помочь</p>
      <DeedRows groups={helpView} />
    </>}
    {pending.length > 0 && <p className="home-deeds-pending" role="status">{pending.join(" · ")} — считаю…</p>}
    {laterError && <p className="home-deeds-pending">Проекты и техкарты не посчитаны: {laterError}</p>}
  </section>;
}

// --- Правая колонка ---------------------------------------------------------------------------------------------------

function Notifications() {
  const [load, setLoad] = useState<Load<{ items: LinkedNotification[]; unread: number }>>({ state: "loading" });
  useEffect(() => {
    let live = true;
    notificationsApi.inbox()
      .then((result) => { if (live) setLoad({ state: "ready", data: { items: result.notifications ?? [], unread: result.unread ?? 0 } }); })
      .catch((reason) => { if (live) setLoad({ state: "error", error: failureText(reason, "Уведомления не загрузились") }); });
    return () => { live = false; };
  }, []);
  const items = load.state === "ready" ? [...load.data.items].sort((a, b) => Number(a.read) - Number(b.read)).slice(0, 3) : [];
  // Как в колокольчике (#1316): строка прочитана и ведёт к делу; без места — на страницу уведомлений.
  const open = (item: LinkedNotification) => {
    // Новое число непрочитанных — колокольчику, как это делает его список (#1316).
    if (!item.read) operationsApi.markRead([item.id])
      .then((result) => window.dispatchEvent(new CustomEvent(NOTIFICATIONS_CHANGED, { detail: result.unread })))
      .catch(() => undefined);
    if (item.link) openNotificationPlace(item.link); else openPlace("notifications");
  };
  return <section className="panel home-notes" aria-labelledby="home-notes-title">
    <header className="home-panel-head">
      <h2 id="home-notes-title">Уведомления {load.state === "ready" && load.data.unread > 0 && <span className="home-count">{countLabel(load.data.unread, ["новое", "новых", "новых"])}</span>}</h2>
      <button type="button" className="link-button" onClick={() => openPlace("notifications")}>все →</button>
    </header>
    {load.state === "loading" && <div className="empty">Загрузка…</div>}
    {load.state === "error" && <div className="error-banner" role="status">{load.error}</div>}
    {load.state === "ready" && !items.length && <div className="empty">Новых событий нет.</div>}
    {items.length > 0 && <ul className="home-notes-list">
      {items.map((item) => <li key={item.id} className={item.read ? "read" : undefined}>
        <button type="button" onClick={() => open(item)}>
          <span className="home-note-title">{item.title || notificationKind(item.type).label}</span>
          <time className="home-note-time">{formatServerMoment(item.created_at)}</time>
          {item.body && <span className="home-note-body">{item.body}</span>}
          {item.link && <span className="home-note-link">{item.link.label} →</span>}
        </button>
      </li>)}
    </ul>}
  </section>;
}

export function HomeToday({ principal, workItems, capabilities, open, showNotifications, today }: {
  principal: Principal;
  /** Экраны своей работы («Моя работа» меню): по ним отбираются дела. */
  workItems: NavItem[];
  /** Те же возможности, что у меню: «Могу помочь» и меню не расходятся. */
  capabilities?: NavCapabilities;
  open: (item: NavItem) => void;
  showNotifications: boolean;
  today: Load<TodayData>;
}) {
  const operator = canAct(principal, "myops");
  const deeds = useMemo<Load<TodayRow[]>>(() => today.state === "ready" ? { state: "ready", data: myDeeds(today.data.rows, principal, workItems) } : today,
    [today, principal, workItems]);
  const help = useMemo(() => today.state === "ready" ? helpDeeds(today.data.rows, principal, workItems, capabilities) : [], [today, principal, workItems, capabilities]);
  const serverDay = today.state === "ready" ? today.data.today : "";
  // Группы, что считаются вторым запросом, — те же, что покажет `myDeeds`: «Проекты» ведут в «Проекты»/план, «Техкарты» —
  // в «Техкарты проектов»/«Проекты».
  const sees = (...ids: string[]) => hasFullAccess(principal) || workItems.some((item) => ids.includes(item.id));
  const later = today.state === "ready" ? today.data.later : "none";
  const pending = later !== "loading" ? [] : [
    ...(canAct(principal, "projects") && sees("projects", "prodplan") ? ["Проекты"] : []),
    ...(canAct(principal, "techcards") && sees("techcards", "projects") ? ["Техкарты"] : []),
  ];
  const laterError = later === "error" && today.state === "ready" ? today.data.laterError ?? "" : "";
  return <section className="page home-today">
    <header className="home-head">
      <h1>Добрый день, {principal.user.name}</h1>
      <span className="muted">{[todayLine(serverDay), principal.user.department].filter(Boolean).join(" · ")}</span>
    </header>
    <div className="home-grid">
      <div className="home-main">
        {operator && <MyOperations principal={principal} own={workItems.some((item) => item.id === "myops")} serverDay={serverDay} />}
        {/* У монтажника без других дел (строк нет вовсе) — только его операции. */}
        {!(operator && deeds.state === "ready" && !deeds.data.length && !help.length && !pending.length) && <Deeds load={deeds} help={help} pending={pending} laterError={laterError} />}
      </div>
      <aside className="home-side">
        {showNotifications && <Notifications />}
      </aside>
    </div>
  </section>;
}
