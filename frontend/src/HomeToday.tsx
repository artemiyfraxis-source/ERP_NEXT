import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { api, failureText, operationsApi, productionApi, type Principal, type ProductionTask, type ProductionWorkSession } from "./api";
import { cuttingRows, type CuttingGroup } from "./cuttingGroups";
import { canAct, hasFullAccess, openPlace, worksByDepartment, type NavCapabilities, type NavItem } from "./navigation";
import { countLabel, formatDayMonth } from "./format";
import { addDays, formatServerClock, formatServerMoment, parseServerTime, shopMidnight, shopNow, weekdayOf } from "./serverTime";
import { PageWindow } from "./PageWindow";
import { cuttingTitle, isDoneCard } from "./productionCard";
import { lazySection } from "./lazySection";
import { SectionErrorBoundary } from "./ErrorBoundary";
import { notificationKind } from "./notificationLabels";
import { notificationsApi, openNotificationPlace, type LinkedNotification } from "./notificationLinks";
import { NOTIFICATIONS_CHANGED } from "./NotificationBell";
import "./homeToday.css";

// ЭТК тянет за собой генератор и чертежи — качается по кнопке «ЭТК», не вместе с главной.
const OperationEtk = lazySection(() => import("./ProductionWorkForms"), (module) => module.OperationEtk);

/* Главная «Сегодня» (RD5a, макеты 01-home-today, 01b-…-operator-tablet, 05-home-proposal прохода 09.12.2026): вместо
   плиток блоков — «Мои дела»: строка на предмет, который ждёт этого человека (что сделать, что именно, срок, действие —
   кнопка открывает сам предмет), строки — от `GET /api/today` по правам; у монтажника сверху его операции на сегодня (`GET /api/production/my`).
   Справа — последние уведомления; «Быстрый переход» убран (09.12/21.12: повторял меню «Моя работа»). */

/** Предмет дела: проект, заказ, задание, заявка — со своим адресом (`section` + `params`). */
export interface TodayItem {
  title: string;
  detail: string;
  date: string | null;
  overdue: boolean;
  section: string;
  params: Record<string, string>;
  /** Своя подпись кнопки («К запросу»), когда предмет открывается не там, где у соседних строк. */
  action?: string;
}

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
  /** Пустая — делать нечего, только ждать («Ждём поставку»). */
  action: string;
  /** Первые предметы дела и сколько ещё. Нет — прежний ответ сервера или дело без предметов: одна строка в раздел. */
  items?: TodayItem[];
  more?: number;
  /** Раздел ссылки «все N», когда он не тот, по которому дело относят к человеку. */
  all_section?: string;
  /** Строка второго запроса (ставит экран). */
  late?: boolean;
}

/** Группа, которую сервер не посчитал (её модуль ответил ошибкой): остальные строки пришли. `sections` — разделы работы,
 *  по которым группа относится к человеку. */
export interface TodayFailed { group: string; sections: string[]; late?: boolean; /** Не посчитана одна эта строка группы. */ label?: string }

export const todayApi = {
  /** Быстрая часть; `later: ["projects"]` — строки «Снабжение», «Цех», «Проекты» и «Техкарты» придут отдельным запросом. */
  rows: () => api<{ today: string; rows: TodayRow[]; failed?: TodayFailed[]; later?: string[] }>("/api/today"),
  /** Строки «Снабжение», «Цех», «Проекты» и «Техкарты» — долгие чтения (до секунды): после остальной главной. */
  projectRows: () => api<{ today: string; rows: TodayRow[]; failed?: TodayFailed[] }>("/api/today/projects"),
};

const WEEKDAYS = ["воскресенье", "понедельник", "вторник", "среда", "четверг", "пятница", "суббота"];

/** «четверг, 10.12.2026» — день цеха рядом с приветствием (макет 05-home-proposal); день присылает сервер (`today`),
 *  часы браузера (другой пояс, сбитые часы планшета) его не решают. */
export function todayLine(serverDay: string): string {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(serverDay) || !parseServerTime(serverDay)) return "";
  return `${WEEKDAYS[weekdayOf(serverDay)]}, ${serverDay.slice(8, 10)}.${serverDay.slice(5, 7)}.${serverDay.slice(0, 4)}`;
}

/** `count` — сколько дел в группе: предметов (проект, заказ, заявка), а не штук и позиций внутри них, и без строк, где
 *  остаётся ждать. `failed` — группа (или часть её строк) не посчитана. */
export interface DeedGroup { title: string; count: number; rows: TodayRow[]; failed?: TodayFailed }

export const DEEDS = (count: number) => countLabel(count, ["дело", "дела", "дел"]);

/** Предметы строки. Без них (старый ответ, сбои фоновых заданий) — одно дело: что именно и сколько, адрес — раздел. */
export function rowItems(row: TodayRow): TodayItem[] {
  if (row.items?.length) return row.items;
  const count = countLabel(row.count, row.forms);
  return [{ title: row.hint || count, detail: [row.hint ? count : "", row.extra].filter(Boolean).join(" · "), date: row.date,
    overdue: row.overdue, section: row.section, params: row.params }];
}

/** Сколько предметов у дела всего. */
export const rowTotal = (row: TodayRow) => rowItems(row).length + (row.items?.length ? row.more ?? 0 : 0);

/** Сколько в строке дел: «Ждём поставку» — не дело, нажать там нечего. */
export const rowDeeds = (row: TodayRow) => (row.action && row.count > 0 ? rowTotal(row) : 0);

const NO_DATE = "9999";
/** Ближайший срок дела; у того, где делать нечего, срока нет — оно не поднимает группу. */
const rowDate = (row: TodayRow) => row.action ? rowItems(row).map((item) => item.date ?? NO_DATE).sort()[0] : NO_DATE;

/** Дела с работой — по группам, группы и дела внутри них по ближайшему сроку (без срока — в конце, порядок сервера),
 *  «ждём» — последним; пустые — отдельно. */
export function deedGroups(rows: TodayRow[], failed: TodayFailed[] = []): { groups: DeedGroup[]; empty: string[] } {
  const groups = new Map<string, DeedGroup>();
  for (const row of rows) {
    if (row.count <= 0) continue;
    const group = groups.get(row.group) ?? { title: row.group, count: 0, rows: [] };
    group.count += rowDeeds(row);
    group.rows.push(row);
    groups.set(row.group, group);
  }
  for (const item of failed) groups.set(item.group, { title: item.group, count: 0, rows: [], ...groups.get(item.group), failed: item });
  for (const group of groups.values()) group.rows.sort((a, b) => Number(!a.action) - Number(!b.action) || rowDate(a).localeCompare(rowDate(b)));
  const first = (group: DeedGroup) => group.rows.length ? rowDate(group.rows[0]) : NO_DATE;
  const ordered = [...groups.values()].sort((a, b) => first(a).localeCompare(first(b)));
  // «Выпустить ЭТК» → «выпустить ЭТК»: строчная только первая буква, сокращения остаются. «Ждём…» пустым не бывает делом.
  const empty = rows.filter((row) => row.count <= 0 && row.action).map((row) => row.label.charAt(0).toLowerCase() + row.label.slice(1));
  return { groups: ordered, empty: [...new Set(empty)] };
}

/** Самое срочное: предмет с ближайшим сроком среди показанных, без сроков — первый, где есть что нажать. */
export function urgentKey(groups: DeedGroup[], shown: number): string {
  const found = groups.flatMap((group) => group.rows).filter((row) => row.action)
    .flatMap((row) => rowItems(row).slice(0, shown).map((item, index) => ({ key: `${row.key}:${index}`, date: item.date ?? NO_DATE })));
  return found.reduce((best, item) => !best || item.date < best.date ? item : best, found[0])?.key ?? "";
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

/** Чужие дела без своей кнопки в меню — «Могу помочь», свои — «Мои дела»: непосчитанные группы делятся так же, как строки. */
export function failedGroups(failed: TodayFailed[], principal: Principal, workItems: NavItem[], capabilities: NavCapabilities = {}): { own: TodayFailed[]; help: TodayFailed[] } {
  if (hasFullAccess(principal)) return { own: failed, help: [] };
  const sections = new Set<string>(workItems.map((item) => item.id));
  const mine = (item: TodayFailed) => item.sections.some((section) => sections.has(section));
  return { own: failed.filter(mine), help: worksByDepartment(principal, capabilities) ? failed.filter((item) => !mine(item)) : [] };
}

/** Сколько дел ведёт в каждый раздел: цифры меню «Моя работа». «Снабжение» — три пункта меню одного раздела: одно
 *  число у всех трёх врало бы, его там нет. */
export function sectionCounts(rows: TodayRow[]): Record<string, number> {
  const counts: Record<string, number> = {};
  // Число пункта — те же дела, что на главной: предметы; у ответа без предметов — его счёт, как прежде.
  for (const row of rows) if (row.section !== "procurement") counts[row.section] = (counts[row.section] ?? 0) + (!row.action ? 0 : row.items?.length ? rowDeeds(row) : Math.max(0, row.count));
  return counts;
}

export function openRow(row: Pick<TodayItem, "section" | "params">) {
  openPlace(row.section, row.params);
}

/** `later` — строки второго запроса («Снабжение», «Цех», «Проекты», «Техкарты»): не нужны (none), считаются (loading), не
 *  посчитаны (error, `laterError`). `failed` — группы, которых сервер не посчитал; `retry` / `retryLater` — повторить
 *  быструю часть / второй запрос. */
export type TodayData = { today: string; rows: TodayRow[]; failed?: TodayFailed[]; later: "none" | "loading" | "error"; laterError?: string;
  retry?: () => void; retryLater?: () => void };
export type Load<T> = { state: "loading" } | { state: "error"; error: string; retry?: () => void } | { state: "ready"; data: T };

/** «Мои дела» — для главной и цифр меню «Моя работа», двумя запросами. `quickKey` — перечитать быструю часть
 *  (`/api/today`, цифры меню; прежние цифры видны, пока идёт запрос). `projectsKey` — строки «Проекты»/«Техкарты»
 *  (`/api/today/projects`, полный набор фактов списка «Проекты», до секунды): только пока открыта главная (не `null`) и
 *  только когда быстрая часть их обещала; меню их не перечитывает — до следующего захода на главную видны прежние.
 *  Без входа (`null`) ничего не спрашивает. */
export function useToday(principal: Principal | null, quickKey: unknown = 0, projectsKey: number | null = null): Load<TodayData> {
  const [load, setLoad] = useState<Load<TodayData>>({ state: "loading" });
  const [wantsProjects, setWantsProjects] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [laterAttempt, setLaterAttempt] = useState(0);
  const userId = principal?.user.id, level = principal?.access_level;
  const onHome = useRef(projectsKey !== null);
  onHome.current = projectsKey !== null;
  useEffect(() => {
    if (!userId) return;
    let live = true;
    todayApi.rows()
      .then((result) => {
        if (!live) return;
        const again = () => setAttempt((count) => count + 1);
        const later = (result.later ?? []).includes("projects");
        setWantsProjects(later);
        // Строки проектов остаются прежними до своего запроса; на главной до него — «считаю…».
        setLoad((current) => {
          const kept = later && current.state === "ready" ? current.data.rows.filter((row) => row.late) : [];
          const stage = !later ? "none" : current.state === "ready" && current.data.later !== "none" ? current.data.later
            : onHome.current && !kept.length ? "loading" : "none";
          const failed = [...(result.failed ?? []), ...(later && current.state === "ready" ? (current.data.failed ?? []).filter((item) => item.late) : [])];
          return { state: "ready", data: { today: result.today ?? "", later: stage, rows: [...(result.rows ?? []), ...kept], failed, retry: again,
            laterError: current.state === "ready" ? current.data.laterError : undefined,
            retryLater: current.state === "ready" ? current.data.retryLater : undefined } };
        });
      })
      .catch((reason) => { if (live) setLoad({ state: "error", error: failureText(reason, "Дела не загрузились"),
        retry: () => { setLoad({ state: "loading" }); setAttempt((count) => count + 1); } }); });
    return () => { live = false; };
  }, [userId, level, quickKey, attempt]);
  // Второй запрос — только когда быстрая часть уже на экране: пришедший раньше неё ответ было бы некуда положить.
  const ready = load.state === "ready";
  useEffect(() => {
    if (!userId || projectsKey === null || !wantsProjects || !ready) return;
    let live = true;
    setLoad((current) => current.state !== "ready" ? current : { state: "ready", data: { ...current.data, later: "loading" } });
    todayApi.projectRows()
      .then((more) => { if (live) setLoad((current) => current.state !== "ready" ? current : { state: "ready", data: {
        ...current.data, later: "none", laterError: undefined, retryLater: () => setLaterAttempt((count) => count + 1),
        failed: [...(current.data.failed ?? []).filter((item) => !item.late), ...(more.failed ?? []).map((item) => ({ ...item, late: true }))],
        rows: [...current.data.rows.filter((row) => !row.late), ...(more.rows ?? []).map((row) => ({ ...row, late: true }))],
      } }); })
      .catch((reason) => { if (live) setLoad((current) => current.state !== "ready" ? current : { state: "ready", data: {
        ...current.data, later: "error", laterError: failureText(reason, "не посчитаны"), retryLater: () => setLaterAttempt((count) => count + 1),
      } }); });
    return () => { live = false; };
  }, [userId, level, projectsKey, wantsProjects, laterAttempt, ready]);
  return load;
}

// --- Операции монтажника на сегодня -----------------------------------------------------------------------------------

export interface MyOperation { task: ProductionTask; operation: ProductionTask["operations"][number] }

const planStart = ({ operation }: MyOperation) => operation.my_share?.planned_start ?? operation.planned_start;
const planFinish = ({ operation }: MyOperation) => operation.my_share?.planned_finish ?? operation.planned_finish;
const isDone = ({ task, operation }: MyOperation) => isDoneCard({ ...task, operations: [operation] });

/** На сегодня: начатые и всё, что запланировано на сегодня и раньше; без плана — тоже (мастер ещё не назначил время).
 *  «Сегодня» — день цеха от сервера (`serverDay`, «2026-12-10»). */
export function todayOperations(tasks: ProductionTask[], serverDay: string, groups: CuttingGroup[] = []): { open: MyOperation[]; done: number } {
  const end = shopDayEnd(serverDay);
  const all = tasks.flatMap((task) => task.operations.map((operation) => ({ task, operation })));
  const open = all.filter((item) => !isDone(item)).filter((item) => {
    if (item.operation.state === "в работе") return true;
    const start = parseServerTime(planStart(item));
    return !start || start < end;
  });
  // «Выполнено» — как в «Заданиях»: группа резки — одна работа, её операции отдельно не считаются.
  const grouped = new Set(groups.flatMap((group) => cuttingRows(group).map((row) => row.operation_id)));
  const done = all.filter((item) => isDone(item) && !grouped.has(item.operation.id)).length
    + groups.filter((group) => cuttingRows(group).every((row) => row.state === "done")).length;
  return { open, done };
}

/** Конец дня цеха: полночь цеха после `serverDay` («2026-12-10» → 11.12 00:00 по часам цеха), в какой бы зоне ни был
 *  браузер; сутки перевода часов — 23 или 25 часов. */
export function shopDayEnd(serverDay: string): Date {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(serverDay) || !parseServerTime(serverDay)) return new Date(shopNow().getTime() + 86_400_000);
  return new Date(shopMidnight(addDays(serverDay, 1)));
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
  if (!parseServerTime(serverDay)) return 0;
  const dayStart = shopMidnight(serverDay);
  return end.getTime() >= dayStart ? 0 : Math.ceil((dayStart - end.getTime()) / 86_400_000);
}

/** Невыполненные группы резки на сегодня: идущие, запланированные до конца дня и без плана — то же правило, что у операций. */
export function todayCuttingGroups(groups: CuttingGroup[], serverDay: string): CuttingGroup[] {
  const end = shopDayEnd(serverDay);
  return groups.filter((group) => !cuttingRows(group).every((row) => row.state === "done")).filter((group) => {
    const start = group.session ? null : parseServerTime(group.planned_start);
    return !start || start < end;
  });
}

/** Слово кнопки группы резки — как в её карточке: идёт у меня — «Сдать…» / «Продолжить», иначе «Начать»; идёт у другого,
 *  открыта другая работа или группа видна не вся — пусто. */
export function groupVerb(group: CuttingGroup, session: ProductionWorkSession | null, userId: string): string {
  const running = group.session;
  if (running && (session?.cutting_group_id === group.id || running.operator_id === userId)) return running.status === "Пауза" ? "Продолжить" : "Сдать…";
  return running || session || group.partial_view ? "" : "Начать";
}

function CuttingCard({ group, session, userId, serverDay }: { group: CuttingGroup; session: ProductionWorkSession | null; userId: string; serverDay: string }) {
  const verb = groupVerb(group, session, userId);
  const late = overdueDays(group.planned_finish ?? group.planned_start, serverDay);
  const plan = group.planned_start ? `план ${planWindow(group.planned_start, group.planned_finish)}` : "без плана";
  return <article className={verb ? "home-op" : "home-op waiting"}>
    <div className="home-op-text">
      <h3>{cuttingTitle(group)}</h3>
      <p className="home-op-where">{[group.project, plan].filter(Boolean).join(" · ")}{late > 0 && <> · <span className="tone-danger">просрочено на {countLabel(late, ["день", "дня", "дней"])}</span></>}</p>
    </div>
    <div className="home-op-actions">
      {verb
        ? <button type="button" className="primary" onClick={() => openPlace("myops", { operation: cuttingRows(group)[0]?.operation_id ?? "" })}>{verb}</button>
        : <button type="button" className="secondary" disabled>{group.session ? "Идёт у другого" : session ? "Идёт другая работа" : "Начнёт мастер"}</button>}
    </div>
  </article>;
}

/** Слово главной кнопки — то же, что у этой работы в «Заданиях» (`MyQueue`): идёт у меня — «Сдать…» или «Продолжить»
 *  после паузы, иначе «Начать»; пока идёт другая работа или этап ждёт входа, начинать нечего — пусто. */
export function operationVerb({ task, operation }: MyOperation, session: ProductionWorkSession | null): string {
  if (session && session.task_id === task.id && session.operation_id === operation.id) return session.status === "Пауза" ? "Продолжить" : "Сдать…";
  if (session) return "";
  return !operation.first && (operation.readiness?.state === "waiting_stage" || operation.readiness?.state === "waiting_master") ? "" : "Начать";
}

function OperationCard({ item, session, openEtk, serverDay }: { item: MyOperation; session: ProductionWorkSession | null; openEtk: () => void; serverDay: string }) {
  const { task, operation } = item;
  const readiness = operation.readiness;
  const verb = operationVerb(item, session);
  const running = Boolean(verb) && Boolean(session);
  const start = planStart(item), finish = planFinish(item);
  const plan = start ? `план ${planWindow(start, finish)}` : "без плана";
  const late = overdueDays(finish ?? start, serverDay);
  const where = [task.project, task.item ? `КБ${task.item.replace(/^КБ/i, "")}` : "", task.name, task.number, plan].filter(Boolean).join(" · ");
  const waits = readiness?.state === "waiting_stage" ? `Ждёт этап ${readiness.source_position ?? ""}`.trim()
    : readiness?.state === "waiting_master" ? "Ждёт мастера" : "Идёт другая работа";
  return <article className={verb ? "home-op" : "home-op waiting"}>
    <div className="home-op-text">
      <h3>{operation.stage}</h3>
      <p className="home-op-where">{where}{late > 0 && <> · <span className="tone-danger">просрочено на {countLabel(late, ["день", "дня", "дней"])}</span></>}</p>
      {/* Ожидание названо кнопкой, работа уже идёт — подсказки «можно начинать» там не нужно. */}
      {readiness?.text && !running && readiness.state !== "waiting_stage" && <p className="home-op-state">{readiness.text}</p>}
    </div>
    <div className="home-op-actions">
      <button type="button" className="secondary" onClick={openEtk}>ЭТК</button>
      {/* Окно этой работы в «Заданиях»: там начинают, сдают и продолжают. */}
      {verb
        ? <button type="button" className="primary" onClick={() => openPlace("myops", { operation: operation.id })}>{verb}</button>
        : <button type="button" className="secondary" disabled>{waits}</button>}
    </div>
  </article>;
}

type MyWork = { tasks: ProductionTask[]; groups: CuttingGroup[]; session: ProductionWorkSession | null };

/** `own` — работа человека и есть «Задания» (монтажник): пустой список и ошибка видны. Иначе (мастер, админ) блок
 *  появляется, только когда на человека правда назначены операции. */
function MyOperations({ principal, own, serverDay }: { principal: Principal; own: boolean; serverDay: string }) {
  const [load, setLoad] = useState<Load<MyWork>>({ state: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [etk, setEtk] = useState<MyOperation | null>(null);
  useEffect(() => {
    let live = true;
    Promise.all([productionApi.mine(), productionApi.execution()])
      .then(([mine, execution]) => { if (live) setLoad({ state: "ready", data: { tasks: mine.tasks ?? [], groups: mine.cutting_groups ?? [], session: execution.session ?? null } }); })
      .catch((reason) => { if (live) setLoad({ state: "error", error: failureText(reason, "Операции не загрузились") }); });
    return () => { live = false; };
  }, [attempt]);
  const today = useMemo(() => load.state === "ready" && serverDay ? todayOperations(load.data.tasks, serverDay, load.data.groups) : null, [load, serverDay]);
  const session = load.state === "ready" ? load.data.session : null;
  const groups = useMemo(() => load.state === "ready" && serverDay ? todayCuttingGroups(load.data.groups, serverDay) : [], [load, serverDay]);
  if (!own && !today?.open.length && !groups.length) return null;
  return <section className="home-ops" aria-label="Мои операции на сегодня">
    {load.state === "loading" && <div className="empty">Загрузка операций…</div>}
    {load.state === "error" && <LoadError text={load.error} retry={() => { setLoad({ state: "loading" }); setAttempt((count) => count + 1); }} />}
    {today && !today.open.length && !groups.length && <div className="panel home-ops-empty">На сегодня операций нет — следующие назначит мастер.</div>}
    {today?.open.map((item) => <OperationCard key={`${item.task.id}:${item.operation.id}`} item={item} session={session} openEtk={() => setEtk(item)} serverDay={serverDay} />)}
    {groups.map((group) => <CuttingCard key={group.id} group={group} session={session} userId={principal.user.id} serverDay={serverDay} />)}
    {today && <p className="home-ops-foot">
      {today.done ? `Выполнено: ${today.done} · ` : ""}
      <button type="button" className="link-button" onClick={() => openPlace("myops")}>все мои операции — в «Задания» →</button>
    </p>}
    {etk && <PageWindow label={`ЭТК: ${etk.operation.stage}`} size="table" dismissable close={() => setEtk(null)}>
      <SectionErrorBoundary><Suspense fallback={<p className="empty">Загрузка…</p>}>
        <OperationEtk principal={principal} allowMachineLoad={false} task={etk.task} operation={etk.operation}
          title={`${etk.task.project} · ${etk.operation.stage}`} close={() => setEtk(null)} />
      </Suspense></SectionErrorBoundary>
    </PageWindow>}
  </section>;
}

/** Не загрузилось — это не «дел нет»: что случилось и «Повторить». */
function LoadError({ text, retry }: { text: string; retry?: () => void }) {
  return <div className="error-banner load-error" role="status"><span>{text}</span>
    {retry && <button type="button" className="secondary" onClick={retry}>Повторить</button>}</div>;
}

// --- Мои дела ---------------------------------------------------------------------------------------------------------

function DeedDate({ item }: { item: TodayItem }) {
  if (!item.date) return <span className="muted" aria-label="срока нет">—</span>;
  return <span className={item.overdue ? "tone-danger" : undefined} title={item.overdue ? "Срок прошёл" : undefined}>{formatDayMonth(item.date)}
    {item.overdue && <span className="visually-hidden-text"> — срок прошёл</span>}</span>;
}

/** Дело: по строке на предмет, первые `shown`; остальные — ссылкой «все N» под ними. */
function DeedLines({ row, shown, urgent }: { row: TodayRow; shown: number; urgent?: string }) {
  const items = rowItems(row).slice(0, shown);
  const total = rowTotal(row);
  return <>
    {items.map((item, index) => {
      const action = row.action && (item.action || row.action);
      const cells = <>
        <td className="home-deed-label"><span>{row.label}</span></td>
        {/* Без кнопки действия строку с клавиатуры открывает сам предмет. */}
        <td className="home-deed-object">{action ? item.title
          : <button type="button" className="link-button" onClick={(event) => { event.stopPropagation(); openRow(item); }}>{item.title}</button>}</td>
        <td className="home-deed-detail" title={item.detail || undefined}><span>{item.detail}</span></td>
      </>;
      const className = `home-deed${index ? " again" : ""}${action ? "" : " waits"}`;
      return <tr key={`${row.key}:${index}`} className={className} onClick={() => openRow(item)}>
        {cells}
        {action
          ? <><td className="home-deed-date"><DeedDate item={item} /></td>
            <td className="home-deed-action"><button type="button" className={`${row.key}:${index}` === urgent ? "primary small" : "secondary small"}
              aria-label={`${action}: ${item.title}`} onClick={(event) => { event.stopPropagation(); openRow(item); }}>{action}</button></td></>
          : <td className="home-deed-date" colSpan={2}><DeedDate item={item} /></td>}
      </tr>;
    })}
    {total > items.length && <tr className="home-deed-all"><td /><td colSpan={4}>
      <button type="button" className="link-button" aria-label={`${row.label}: все ${total}`}
        onClick={() => openRow({ section: row.all_section ?? row.section, params: row.params })}>все {total} →</button></td></tr>}
  </>;
}

type Retries = { retry?: () => void; retryLater?: () => void };

function DeedRows({ groups, shown, urgent, retries }: { groups: DeedGroup[]; shown: number; urgent?: string; retries: Retries }) {
  return <table className="home-deeds-table">
    <thead><tr><th scope="col">Что сделать</th><th scope="col">Что именно</th><th scope="col">Подробности</th><th scope="col">Срок</th><th scope="col"><span className="visually-hidden-text">Действие</span></th></tr></thead>
    {groups.map((group) => <tbody key={group.title}>
      {/* Одна группа — заголовок ничего не добавляет: «Что сделать» уже сказано строкой. */}
      {(groups.length > 1 || group.failed) && <tr className="home-group"><th scope="rowgroup" colSpan={5}>{group.title}{group.count > 0 && ` · ${DEEDS(group.count)}`}</th></tr>}
      {group.rows.map((row) => <DeedLines key={row.key} row={row} shown={shown} urgent={urgent} />)}
      {group.failed && <tr className="home-group-failed"><td colSpan={5}><LoadError text={group.failed.label ? `«${group.failed.label}» — не посчитано` : `«${group.title}»: дела не посчитаны`}
        retry={group.failed.late ? retries.retryLater : retries.retry} /></td></tr>}
    </tbody>)}
  </table>;
}

/** Предметов на дело: своих — до трёх, раньше нужные сверху; у того, кто видит дела всех, и в «Могу помочь» — по одному. */
const OWN_ITEMS = 3;

function Deeds({ load, help, failed, everyone, pending, laterError, retries }: { load: Load<TodayRow[]>; help: TodayRow[]; failed: { own: TodayFailed[]; help: TodayFailed[] };
  everyone: boolean; pending: string[]; laterError: string; retries: Retries }) {
  const view = load.state === "ready" ? deedGroups(load.data, failed.own) : null;
  const helpView = deedGroups(help, failed.help).groups;
  const total = view?.groups.reduce((sum, group) => sum + group.count, 0) ?? 0;
  const shown = everyone ? 1 : OWN_ITEMS;
  // «Дел нет» — только когда посчитано всё: пока что-то считается или не ответило, об этом и сказано.
  const counted = !pending.length && !laterError && !failed.own.length;
  return <section className="panel home-deeds" aria-labelledby="home-deeds-title">
    <header className="home-panel-head">
      <h2 id="home-deeds-title">Мои дела {view && total > 0 && <span className="home-count">{DEEDS(total)}</span>}</h2>
      {view && total > 1 && <span className="muted">сначала то, что нужно раньше</span>}
    </header>
    {load.state === "loading" && <div className="empty">Загрузка…</div>}
    {load.state === "error" && <LoadError text={load.error} retry={load.retry} />}
    {view && total === 0 && counted && <div className="empty home-empty">{view.groups.length ? "Делать пока нечего — ниже то, чего ждём." : helpView.length ? "Своих дел на сегодня нет." : "На сегодня дел нет."}</div>}
    {/* Одна главная кнопка на экране — у дела, которое нужно раньше всех. */}
    {view && view.groups.length > 0 && <DeedRows groups={view.groups} shown={shown} urgent={urgentKey(view.groups, shown)} retries={retries} />}
    {pending.length > 0 && <p className="home-deeds-pending" role="status">{pending.join(" · ")} — считаю…</p>}
    {laterError && <LoadError text={laterError} retry={retries.retryLater} />}
    {view && view.groups.length > 0 && view.empty.length > 0 && <p className="home-deeds-foot">Пусто: {view.empty.join(", ")}.</p>}
    {helpView.length > 0 && <>
      <p className="home-deeds-help muted">Могу помочь</p>
      <DeedRows groups={helpView} shown={1} retries={retries} />
    </>}
  </section>;
}

// --- Правая колонка ---------------------------------------------------------------------------------------------------

const NOTES = 5;

/** Одинаковые события об одном и том же (вид, заголовок, предмет и место) — одной строкой: последнее и сколько таких
 *  новых. Разные задания с одним заголовком («Можно начинать») остаются разными строками. */
export function noteGroups(items: LinkedNotification[]): { item: LinkedNotification; ids: string[]; unread: boolean }[] {
  const groups = new Map<string, { item: LinkedNotification; ids: string[]; unread: boolean }>();
  for (const item of [...items].sort((a, b) => b.created_at.localeCompare(a.created_at))) {
    const key = JSON.stringify([item.type, item.title, item.reference, item.link?.section, item.link?.params]);
    const group = groups.get(key) ?? { item, ids: [], unread: false };
    if (!item.read) group.ids.push(item.id);
    group.unread ||= !item.read;
    groups.set(key, group);
  }
  return [...groups.values()].sort((a, b) => Number(b.unread) - Number(a.unread));
}

function Notifications() {
  const [load, setLoad] = useState<Load<{ items: LinkedNotification[]; unread: number }>>({ state: "loading" });
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    notificationsApi.inbox()
      .then((result) => { if (live) setLoad({ state: "ready", data: { items: result.notifications ?? [], unread: result.unread ?? 0 } }); })
      .catch((reason) => { if (live) setLoad({ state: "error", error: failureText(reason, "Уведомления не загрузились") }); });
    return () => { live = false; };
  }, [attempt]);
  const items = load.state === "ready" ? noteGroups(load.data.items).slice(0, NOTES) : [];
  // Как в колокольчике (#1316): строка прочитана и ведёт к делу; без места — на страницу уведомлений.
  const open = (item: LinkedNotification, ids: string[]) => {
    // Новое число непрочитанных — колокольчику, как это делает его список (#1316).
    if (ids.length) operationsApi.markRead(ids)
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
    {load.state === "error" && <LoadError text={load.error} retry={() => { setLoad({ state: "loading" }); setAttempt((count) => count + 1); }} />}
    {load.state === "ready" && !items.length && <div className="empty">Новых событий нет.</div>}
    {items.length > 0 && <ul className="home-notes-list">
      {items.map(({ item, ids, unread }) => <li key={item.id} className={unread ? undefined : "read"}>
        <button type="button" onClick={() => open(item, ids)}>
          <span className="home-note-title">{item.title || notificationKind(item.type).label}</span>
          <time className="home-note-time">{formatServerMoment(item.created_at)}</time>
          {item.body && <span className="home-note-body">{item.body}</span>}
          {ids.length > 1 && <span className="home-note-more">таких новых: {ids.length}</span>}
          {item.link && <span className="home-note-link">{item.link.label} →</span>}
        </button>
      </li>)}
    </ul>}
  </section>;
}

export function HomeToday({ principal, workItems, capabilities, showNotifications, today }: {
  principal: Principal;
  /** Экраны своей работы («Моя работа» меню): по ним отбираются дела. */
  workItems: NavItem[];
  /** Те же возможности, что у меню: «Могу помочь» и меню не расходятся. */
  capabilities?: NavCapabilities;
  showNotifications: boolean;
  today: Load<TodayData>;
}) {
  const operator = canAct(principal, "myops");
  const deeds = useMemo<Load<TodayRow[]>>(() => today.state === "ready" ? { state: "ready", data: myDeeds(today.data.rows, principal, workItems) } : today,
    [today, principal, workItems]);
  const help = useMemo(() => today.state === "ready" ? helpDeeds(today.data.rows, principal, workItems, capabilities) : [], [today, principal, workItems, capabilities]);
  const serverDay = today.state === "ready" ? today.data.today : "";
  const failed = useMemo(() => failedGroups(today.state === "ready" ? today.data.failed ?? [] : [], principal, workItems, capabilities), [today, principal, workItems, capabilities]);
  // Группы, что считаются вторым запросом, — те же, что покажет `myDeeds`: «Снабжение» и «Цех» — у своего «Ресурсного планирования»,
  // «Проекты» ведут в «Проекты»/план, «Техкарты» — в «Техкарты проектов»/«Проекты».
  const sees = (...ids: string[]) => hasFullAccess(principal) || workItems.some((item) => ids.includes(item.id));
  const later = today.state === "ready" ? today.data.later : "none";
  const waited = [
    ...(canAct(principal, "procurement") && sees("procurement") ? ["Снабжение"] : []),
    ...(canAct(principal, "production") && sees("production") ? ["Цех"] : []),
    ...(canAct(principal, "projects") && sees("projects", "prodplan") ? ["Проекты"] : []),
    ...(canAct(principal, "techcards") && sees("techcards", "projects") ? ["Техкарты"] : []),
  ];
  // Считаются только чужие дела («Могу помочь») — тоже сказано: до ответа «дел нет» не пишем.
  const pending = later === "loading" ? (waited.length ? waited : ["Остальное"]) : [];
  const laterError = later === "error" && today.state === "ready" ? `${waited.join(", ") || "Остальные дела"} — не посчитано: ${today.data.laterError ?? ""}` : "";
  return <section className="page home-today">
    <header className="home-head">
      <h1>Добрый день, {principal.user.name}</h1>
      <span className="muted">{[todayLine(serverDay), principal.user.department].filter(Boolean).join(" · ")}</span>
    </header>
    <div className="home-grid">
      <div className="home-main">
        {operator && <MyOperations principal={principal} own={workItems.some((item) => item.id === "myops") && !canAct(principal, "production")} serverDay={serverDay} />}
        {/* У монтажника без других дел (строк нет вовсе) — только его операции. */}
        {!(operator && deeds.state === "ready" && !deeds.data.length && !help.length && !pending.length && !laterError && !failed.own.length && !failed.help.length) && <Deeds load={deeds} help={help} failed={failed} everyone={hasFullAccess(principal)} pending={pending} laterError={laterError}
          retries={today.state === "ready" ? { retry: today.data.retry, retryLater: today.data.retryLater } : {}} />}
      </div>
      <aside className="home-side">
        {showNotifications && <Notifications />}
      </aside>
    </div>
  </section>;
}
