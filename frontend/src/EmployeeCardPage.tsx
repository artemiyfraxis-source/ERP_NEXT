import { useEffect, useMemo, useState, type ReactNode } from "react";
import {
  employeeCardApi,
  failureText,
  documentsApi,
  leaveApi,
  type Employee,
  type EmployeeCard,
  type EmployeeCardAbsence,
  type EmployeeCardSkill,
  type Principal,
} from "./api";
import { formatDate, formatDayMonth } from "./format";
import { hasFullAccess, useUrlChoice } from "./navigation";
import { LeaveRequests } from "./LeaveRequests";
import { EmployeeDocuments } from "./EmployeeDocuments";
import { EmployeeSkills } from "./EmployeeSkills";
import { StatusChip } from "./StatusChip";
import { WorkTime } from "./WorkTime";
import { ViewAsPicker } from "./ViewAs";
import { ApprovalPin, ApprovalPinAdmin, ChangePassword } from "./ProfilePanel";
import { EmployeeTasksWindow } from "./EmployeeTasksWindow";
import { taskKind } from "./employeeCardApi";
import "./employeeCard.css";

/** «Личная карточка» сотрудника (концепт владельца, 04.10): одна страница про человека из данных всех модулей, только
 *  чтение. Обзор (SH-CARD, 18.12.2026: «пустое место должно оправдывать себя»): заполненные кадровые факты — полосой в
 *  шапке; всё пустое — одной строкой «Нет данных: …»; задачи — таблицей в основной колонке, все — окном «Все задачи» с
 *  «Закрыть отмеченные»; разделы с данными (Подчинённость · Проекты · Отпуска · Рабочее время · Компетенции · Заявки) —
 *  карточками под задачами; вход и разрешительный ПИН — сбоку. Своя карточка — ещё вкладка «Отпуска и заявления»
 *  (заявления, входящие на согласование, журнал кадров) со счётчиком ждущих решения. */

type Tab = "overview" | "leave" | "documents" | "skills" | "worktime";
const OWN_TABS: Tab[] = ["leave", "documents", "skills", "worktime"];
const OWN_ONLY: Tab[] = ["leave", "documents"];
const NO_DATA = "нет данных";
const SKILLS_SHOWN = 8;
/** Сколько задач видно на обзоре; остальные — в окне «Все задачи». */
const TASKS_SHOWN = 8;

type Props = {
  principal: Principal;
  /** Чужая карточка (раздел «Сотрудники»); пусто — своя. */
  userId?: string | null;
  /** Карточка проекта в «Проектах»; без доступа к разделу номер проекта — просто текст. */
  openProject?: (project: string) => void;
  /** Раздел «Мои заявки» (только у своей карточки). */
  openMyRequests?: () => void;
  /** Форма правки в «Сотрудниках» (только с правкой справочника). */
  openStaffEdit?: (id: string) => void;
  /** Карточка другого сотрудника (подчинённого). */
  openCard?: (id: string) => void;
  /** Назад в список сотрудников (с чужой карточки). */
  openStaff?: () => void;
  /** «Смотреть как сотрудник»: весь ERP глазами выбранного, только просмотр (кнопка — на своей карточке администратора). */
  startViewAs?: (employee: Employee) => Promise<void>;
};

export function EmployeeCardPage({ principal, userId, openProject, openMyRequests, openStaffEdit, openCard, openStaff, startViewAs }: Props) {
  const own = !userId || userId === principal.user.id;
  const [card, setCard] = useState<EmployeeCard | null>(null);
  const [error, setError] = useState("");
  // `?section=card&tab=leave|documents|skills|worktime` opens that tab at once (a link from a notification or a bookmark);
  // the open tab is written back, so F5 and Back keep it (SHELL-21).
  const [tab, setTab] = useUrlChoice<Tab>("tab", own ? ["overview", ...OWN_TABS] : ["overview", ...OWN_TABS.filter((item) => !OWN_ONLY.includes(item))], "overview");
  const [waiting, setWaiting] = useState(0);
  const [unread, setUnread] = useState(0);
  const [picking, setPicking] = useState(false);
  const [allTasks, setAllTasks] = useState(false);

  useEffect(() => {
    let live = true;
    setCard(null);
    setError("");
    (own ? employeeCardApi.me() : employeeCardApi.byId(userId as string))
      .then((loaded) => { if (live) setCard(loaded); })
      .catch((reason) => { if (live) setError(failureText(reason, "Карточка не загружена")); });
    return () => { live = false; };
  }, [own, userId]);

  useEffect(() => {
    if (!own) return;
    let live = true;
    leaveApi.waiting().then((result) => { if (live) setWaiting(result.count); }).catch(() => undefined);
    return () => { live = false; };
  }, [own]);

  useEffect(() => {
    if (!own) return;
    let live = true;
    documentsApi.pending().then((result) => { if (live) setUnread(result.count); }).catch(() => undefined);
    return () => { live = false; };
  }, [own]);

  // «Сотрудники» — только superadmin / admin (backend staffdir_principal): правка карточки и чужие карточки.
  const canEdit = Boolean(openStaffEdit) && hasFullAccess(principal);
  const canOpenOthers = hasFullAccess(principal);
  // Только со своей карточки и не изнутри чужого вида (сервер всё равно пустит лишь администратора).
  const canViewAs = own && Boolean(startViewAs) && hasFullAccess(principal) && !principal.viewing;
  // «Закрыть» задачу (SHELL-14): в своей карточке — задачи разделов, которые человек правит (это и есть право закрытия на
  // сервере), в чужой — у администратора; в режиме «Смотреть как сотрудник» — только просмотр.
  const canCloseTasks = !principal.viewing && (own || hasFullAccess(principal));

  async function reload() {
    const loaded = await (own ? employeeCardApi.me() : employeeCardApi.byId(userId as string));
    setCard(loaded);
  }

  if (error) return <section className="page ec-page"><div className="error-banner" role="alert">{error}</div></section>;
  if (!card) return <section className="page ec-page"><div className="empty">Загрузка…</div></section>;

  const { header, personnel } = card;
  const roleLabels = header.roles.map((role) => role.label).join(", ");
  // The position is a personnel fact; the access role is a different thing and never stands in for it.
  const position = personnel?.position?.trim() ?? "";
  const site = header.site ? `${header.site} · ${header.site_label ?? ""}`.replace(/ · $/, "") : "все площадки";

  // Кадровые факты полосой в шапке: заполненные — «подпись значение», пустые — в строку «Нет данных».
  const facts: { label: string; empty: string; value: string | null }[] = [
    ...(personnel ? [{ label: "Таб. №", empty: "табельный номер", value: personnel.tab_number?.trim() || null }] : []),
    { label: "Площадка", empty: "площадка", value: site },
    ...(personnel ? [{ label: "Руководитель", empty: "руководитель", value: personnel.manager_name?.trim() || null }] : []),
    { label: "Доступ", empty: "доступ", value: roleLabels || null },
    ...(personnel ? [
      { label: "Категория", empty: "категория", value: personnel.category?.trim() || null },
      { label: "В должности с", empty: "в должности с", value: personnel.since ? formatDate(personnel.since) : null },
    ] : []),
  ];
  const hours = card.hours_this_month;
  const hasHours = hours.hours !== null;
  const hasVacations = Boolean(card.absences.next_vacation) || card.absences.upcoming.length > 0;
  const blocks = {
    subordinates: card.subordinates.length > 0,
    projects: card.projects.length > 0,
    vacations: hasVacations,
    hours: hasHours,
    skills: card.skills.length > 0,
    requests: (card.requests.count ?? 0) > 0,
  };
  const empty = [
    ...facts.filter((fact) => !fact.value).map((fact) => fact.empty),
    ...(blocks.subordinates ? [] : ["подчинённость"]),
    ...(blocks.projects ? [] : ["проекты"]),
    ...(blocks.vacations ? [] : ["отпуска"]),
    ...(blocks.hours ? [] : [`рабочее время за ${hours.label}`]),
    ...(blocks.skills ? [] : ["компетенции"]),
    ...(card.requests.count === null ? ["заявки на покупку"] : []),
    ...(card.tasks.count === null ? ["задачи"] : []),
  ];
  const requestsTitle = own ? "Мои заявки на покупку" : "Заявки на покупку";
  const tasksCount = card.tasks.count ?? 0;
  const side = [
    own && !principal.viewing && <Card key="password" title="Вход и пароль"><ChangePassword /></Card>,
    own && !principal.viewing && <Card key="pin" title="Разрешительный ПИН"><ApprovalPin /></Card>,
    !own && hasFullAccess(principal) && userId && card.approval_pin_set !== undefined
      && <Card key="pin-admin" title="Разрешительный ПИН">
        <ApprovalPinAdmin userId={userId} name={card.header.name} isSet={card.approval_pin_set} setAt={card.approval_pin_set_at ?? null}
          onReset={() => setCard((current) => current && { ...current, approval_pin_set: false, approval_pin_set_at: null })} />
      </Card>,
  ].filter(Boolean);
  const hasMain = tasksCount > 0 || Object.values(blocks).some(Boolean);

  return <section className="page ec-page ecx">
    {!own && openStaff && <button className="link-button back-link" onClick={openStaff}>← Сотрудники</button>}
    <header className="panel ec-head">
      <span className="ec-avatar" aria-hidden="true">{initials(header.name)}</span>
      <div className="ec-id">
        <h1>{header.name}</h1>
        <p className="ec-sub">
          {position || <span className="ec-nodata">должность не указана</span>}
          {header.department ? ` · ${header.department}` : ""}
        </p>
        {facts.some((fact) => fact.value) && <dl className="ecx-strip" aria-label="Кадровые данные">
          {facts.filter((fact) => fact.value).map((fact) => <div key={fact.label}><dt>{fact.label}</dt><dd>{fact.value}</dd></div>)}
        </dl>}
      </div>
      <div className="ecx-head-actions">
        <span className={header.active ? "ec-badge on" : "ec-badge"}>{header.active ? "Карточка активна" : "Не работает"}</span>
        {canEdit && <button className="secondary" onClick={() => openStaffEdit?.(header.id)}>Редактировать</button>}
        {canViewAs && <button className="secondary" onClick={() => setPicking(true)}>Смотреть как сотрудник</button>}
      </div>
    </header>
    {picking && startViewAs && <ViewAsPicker selfId={principal.user.id} onPick={startViewAs} onClose={() => setPicking(false)} />}
    <div className="ec-tabs">
      <div className="seg-tabs" role="tablist" aria-label="Разделы карточки">
        <button role="tab" aria-selected={tab === "overview"} className={tab === "overview" ? "on" : undefined} onClick={() => setTab("overview")}>Обзор</button>
        {own && <button role="tab" aria-selected={tab === "leave"} className={tab === "leave" ? "on" : undefined} onClick={() => setTab("leave")}>
          Отпуска и заявления{waiting > 0 && <span className="ec-tab-count" aria-label={`ждут решения: ${waiting}`}>{waiting}</span>}
        </button>}
        {own && <button role="tab" aria-selected={tab === "documents"} className={tab === "documents" ? "on" : undefined} onClick={() => setTab("documents")}>
          Документы{unread > 0 && <span className="ec-tab-count" aria-label={`ждут ознакомления: ${unread}`}>{unread}</span>}
        </button>}
        <button role="tab" aria-selected={tab === "skills"} className={tab === "skills" ? "on" : undefined} onClick={() => setTab("skills")}>Компетенции</button>
        <button role="tab" aria-selected={tab === "worktime"} className={tab === "worktime" ? "on" : undefined} onClick={() => setTab("worktime")}>Рабочее время</button>
      </div>
      <span className="ec-asof">Сведения на {formatDate(card.as_of)}</span>
    </div>

    {tab === "leave" && own ? <LeaveRequests onWaiting={setWaiting} />
      : tab === "documents" && own ? <EmployeeDocuments onPending={setUnread} />
      : tab === "skills" ? <EmployeeSkills skills={card.skills} personnel={personnel} />
      : tab === "worktime" ? <WorkTime userId={own ? undefined : userId ?? undefined} />
      : <>
        {(empty.length > 0 || card.tasks.count === 0 || card.requests.count === 0) && <p className="ecx-empty">
          {empty.length > 0 && <>Нет данных: {empty.join(", ")}. </>}
          {card.tasks.count === 0 && <strong>Открытых задач нет. </strong>}
          {card.requests.count === 0 && <>Открытых заявок на покупку нет{own && openMyRequests ? <> — <button className="link-button" onClick={openMyRequests}>Мои заявки</button></> : "."}</>}
        </p>}
        <div className={hasMain ? "ecx-layout" : "ecx-layout only-side"}>
          {hasMain && <div className="ecx-main">
            {tasksCount > 0 && <section className="panel ec-card" aria-label="Задачи">
              <div className="ecx-head-row">
                <h2>Задачи <span className="page-count">{tasksCount}</span></h2>
                <button type="button" className="secondary small" onClick={() => setAllTasks(true)}>Все задачи ({tasksCount})</button>
              </div>
              <table className="ecx-tasks">
                <colgroup><col className="c-date" /><col className="c-project" /><col className="c-kb" /><col /><col className="c-module" /></colgroup>
                <thead><tr><th>Дата</th><th>Проект</th><th>КБ</th><th>Задача</th><th>Раздел</th></tr></thead>
                <tbody>
                  {card.tasks.items.slice(0, TASKS_SHOWN).map((item) => <tr key={item.id}>
                    <td className="num">{formatDayMonth(item.created_at)}</td>
                    <td className="key">{openProject
                      ? <button className="link-button" aria-label={`Карточка проекта ${item.project}`} onClick={() => openProject(item.project)}>{item.project}</button>
                      : item.project}</td>
                    <td>{item.item_index ?? "—"}</td>
                    <td title={item.title}>{taskKind(item)}</td>
                    <td>{item.module_label}</td>
                  </tr>)}
                </tbody>
              </table>
              <p className="ecx-more">
                Новые сверху{tasksCount > TASKS_SHOWN ? ` · ещё ${tasksCount - TASKS_SHOWN} — в окне «Все задачи»` : ""}
                {canCloseTasks ? " · там же «Закрыть отмеченные»" : ""}
              </p>
            </section>}
            {Object.values(blocks).some(Boolean) && <div className="ecx-cards">
              {blocks.subordinates && <Card title="Подчинённость" count={card.subordinates.length}>
                <ul className="ec-list">
                  {card.subordinates.map((item) => <li key={item.id} className="ec-row">
                    <span className="ec-main">
                      {canOpenOthers && openCard
                        ? <button className="link-button" onClick={() => openCard(item.id)}>{item.name}</button>
                        : <strong>{item.name}</strong>}
                    </span>
                    <span className="ec-note">{[item.site, item.department].filter(Boolean).join(" · ") || "—"}</span>
                  </li>)}
                </ul>
              </Card>}
              {blocks.projects && <Card title="Проекты" count={card.projects.length}>
                <table className="ecx-skills">
                  <tbody>
                    {card.projects.map((item) => <tr key={item.project}>
                      <td>{openProject
                        ? <button className="link-button" aria-label={`Карточка проекта ${item.project}`} onClick={() => openProject(item.project)}>{item.project}</button>
                        : <strong>{item.project}</strong>}</td>
                      <td className="ec-note">{item.roles.join(", ")}</td>
                      <td className={item.deadline && item.deadline < card.as_of ? "tone-danger" : undefined}>
                        {item.deadline ? `срок ${formatDate(item.deadline)}` : <span className="ec-nodata">срок не задан</span>}
                      </td>
                    </tr>)}
                  </tbody>
                </table>
              </Card>}
              {blocks.vacations && <Card title="Отпуска">
                <Vacations absences={card.absences} asOf={card.as_of} />
              </Card>}
              {blocks.hours && <Card title="Рабочее время">
                {hours.hours === 0 && (hours.sessions ?? 0) > 0
                  ? <p className="ec-note">за {hours.label} · рабочих сессий: {hours.sessions}, учтённых часов нет</p>
                  : <>
                    <p className="ec-big">{hoursText(hours.hours ?? 0)} <span>ч</span></p>
                    <p className="ec-note">за {hours.label} · рабочих сессий: {hours.sessions ?? 0}</p>
                  </>}
              </Card>}
              {blocks.skills && <Card title="Компетенции" count={card.skills.length}>
                <Skills skills={card.skills} />
              </Card>}
              {blocks.requests && <Card title={requestsTitle} count={card.requests.count ?? undefined}>
                <ul className="ec-list">
                  {card.requests.items.map((item) => <li key={item.id} className="ec-row">
                    <span className="ec-main"><strong>{item.number}</strong> {item.name}</span>
                    <StatusChip status={item.status} />
                  </li>)}
                </ul>
                {(card.requests.count ?? 0) > card.requests.items.length && <p className="ec-note">Показаны первые {card.requests.items.length} из {card.requests.count}</p>}
                {own && openMyRequests && <button className="link-button" onClick={openMyRequests}>Открыть «Мои заявки»</button>}
              </Card>}
            </div>}
          </div>}
          {side.length > 0 && <aside className="ecx-side">{side}</aside>}
        </div>
        {allTasks && <EmployeeTasksWindow tasks={card.tasks.items} canClose={canCloseTasks} openProject={openProject}
          onClosed={reload} close={() => setAllTasks(false)} />}
      </>}
  </section>;
}

function Card({ title, count, children }: { title: string; count?: number; children: ReactNode }) {
  return <section className="panel ec-card" aria-label={title}>
    <h2>{title}{count !== undefined && <span className="page-count">{count}</span>}</h2>
    <div className="ec-body">{children}</div>
  </section>;
}

function NoData() {
  return <span className="ec-nodata">{NO_DATA}</span>;
}

function Vacations({ absences, asOf }: { absences: EmployeeCard["absences"]; asOf: string }) {
  const { next_vacation: next, upcoming } = absences;
  if (!next && upcoming.length === 0) return <NoData />;
  const others = upcoming.filter((item) => item !== next && !(next && sameAbsence(item, next)));
  return <>
    <dl className="ec-facts">
      <div className="ec-fact"><dt>Ближайший отпуск</dt><dd>{next ? <>{period(next)} <span className="ec-note">· {daysText(next)}</span></> : <NoData />}</dd></div>
    </dl>
    {others.length > 0 && <>
      <h3 className="ec-sub-title">Отсутствия</h3>
      <ul className="ec-list">
        {others.map((item) => <li key={`${item.kind}${item.from_date}${item.to_date}`} className="ec-row">
          <span className="ec-main">{capitalize(item.kind) || "Отсутствие"}{item.from_date <= asOf && asOf <= item.to_date && <span className="ec-now">сейчас</span>}</span>
          <span className="ec-date">{period(item)} · {daysText(item)}</span>
        </li>)}
      </ul>
    </>}
  </>;
}

function Skills({ skills }: { skills: EmployeeCardSkill[] }) {
  const [all, setAll] = useState(false);
  // Сначала допущенные, лучшие сверху; без допуска — в конце.
  const sorted = useMemo(
    () => [...skills].sort((a, b) => Number(b.allowed) - Number(a.allowed) || b.stars - a.stars || a.operation.localeCompare(b.operation, "ru")),
    [skills],
  );
  if (skills.length === 0) return <NoData />;
  const shown = all ? sorted : sorted.slice(0, SKILLS_SHOWN);
  return <>
    <table className="ecx-skills">
      <tbody>
        {shown.map((item) => {
          const name = item.name?.trim();
          const coefficient = Number(item.coefficient);
          // SH-11: код операции — только подсказкой; название уже может его содержать (справочник операций).
          return <tr key={item.operation} title={item.operation}>
            <td>{name || "операция без названия"}</td>
            {item.allowed
              ? <>
                <td><span className="ec-stars" aria-label={`${item.stars} из 5`}>{"★".repeat(item.stars) || "—"}</span></td>
                <td>{Number.isFinite(coefficient) ? `×${item.coefficient.replace(".", ",")}` : "—"}</td>
              </>
              : <td colSpan={2} className="tone-danger">нет допуска</td>}
          </tr>;
        })}
      </tbody>
    </table>
    <p className="ec-note ec-legend"><span className="ec-stars" aria-hidden="true">★</span> — уровень владения операцией, от 1 до 5</p>
    {sorted.length > SKILLS_SHOWN && <button className="link-button" onClick={() => setAll((open) => !open)}>
      {all ? "Свернуть" : `Показать все (${sorted.length})`}
    </button>}
  </>;
}

function initials(name: string) {
  return name.trim().split(/\s+/).filter(Boolean).slice(0, 2).map((part) => part[0]).join("").toUpperCase() || "·";
}

function capitalize(text: string) {
  const value = text.trim();
  return value.charAt(0).toUpperCase() + value.slice(1);
}

function hoursText(hours: number) {
  return String(Math.round(hours * 100) / 100).replace(".", ",");
}

function sameAbsence(a: EmployeeCardAbsence, b: EmployeeCardAbsence) {
  return a.kind === b.kind && a.from_date === b.from_date && a.to_date === b.to_date;
}

function period(item: EmployeeCardAbsence) {
  return item.from_date === item.to_date ? formatDate(item.from_date) : `${formatDate(item.from_date)} – ${formatDate(item.to_date)}`;
}

function daysText(item: EmployeeCardAbsence) {
  const from = Date.parse(`${item.from_date}T00:00:00Z`);
  const to = Date.parse(`${item.to_date}T00:00:00Z`);
  if (Number.isNaN(from) || Number.isNaN(to) || to < from) return "";
  return `${Math.round((to - from) / 86_400_000) + 1} дн.`;
}
