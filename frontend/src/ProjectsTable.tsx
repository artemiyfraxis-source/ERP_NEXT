import { DataTable, type DataColumn, type DataPreset } from "./DataTable";
import { formatDay, formatNumber, toNumber } from "./format";
import { ProjectStatus } from "./ProjectStatus";
import { StatusChip } from "./StatusChip";
import type { ProjectList, ProjectRow } from "./projectsApi";
import "./projectsList.css";

/* «Проекты» плотной таблицей (UX-проход 09.12.2026, макет manager 01; erp-dense-ui): одна строка — один проект, щелчок
   по строке открывает карточку. Фильтры названы утвердительно и считают свои строки; «Колонки» и «Excel» — таблицы. */

/** Горит: до дедлайна 5 рабочих дней и меньше (или просрочен) — то же правило, что у главной менеджера. */
export const BURNING_DAYS = 5;
const SOON_DAYS = 12;

const num = (value: string | undefined) => toNumber(value ?? "") ?? 0;

/** Закрыт: отменён или всё отгружено — в рабочем списке не нужен. */
export function isClosed(row: ProjectRow): boolean {
  return Boolean(row.terminal) || row.status === "Отгружено" || row.status === "Отменён";
}

/** КБ с выданной ТК / с набранным комплектом из всех КБ проекта. */
function share(row: ProjectRow, field: "tc" | "kit") {
  const total = row.kb_stages.length;
  return { total, done: row.kb_stages.filter((kb) => kb[field]).length };
}

export function tcReady(row: ProjectRow): boolean {
  if (row.tc_ready !== undefined) return Boolean(row.tc_ready);
  const { total, done } = share(row, "tc");
  return total > 0 && done === total;
}

export function kitPicked(row: ProjectRow): boolean {
  if (row.kit_picked !== undefined) return Boolean(row.kit_picked);
  const { total, done } = share(row, "kit");
  return total > 0 && done === total;
}

export function burning(row: ProjectRow): boolean {
  return !isClosed(row) && row.work_days_left !== null && row.work_days_left !== undefined && row.work_days_left <= BURNING_DAYS;
}

/** Что ждёт проект дальше — одно короткое действие по фактам строки (пусто — ждать нечего). */
export function nextStep(row: ProjectRow): string {
  if (isClosed(row)) return "";
  const ordered = num(row.ordered), made = num(row.made), shipped = num(row.shipped);
  // Всё изготовлено — дальше только отгрузка, какие бы отметки ни стояли.
  if (ordered > 0 && made >= ordered) return made > shipped ? `Отгрузить ${formatNumber(made - shipped)} шт` : "";
  if (!tcReady(row)) return "Выпустить ТК";
  if (!kitPicked(row)) return "Набрать комплект";
  if (made < ordered) return `Изготовить ${formatNumber(ordered - made)} шт`;
  return made > shipped ? `Отгрузить ${formatNumber(made - shipped)} шт` : "";
}

function leftText(row: ProjectRow): string {
  const left = row.work_days_left;
  if (left === null || left === undefined || isClosed(row)) return "";
  return left < 0 ? `просрочен ${-left}` : String(left);
}

function leftTone(row: ProjectRow): string {
  const left = row.work_days_left;
  if (left === null || left === undefined || isClosed(row)) return "";
  return left <= BURNING_DAYS ? "danger" : left <= SOON_DAYS ? "warn" : "";
}

function shareChip(row: ProjectRow, field: "tc" | "kit") {
  const ready = field === "tc" ? tcReady(row) : kitPicked(row);
  const manual = field === "tc" ? row.tc_manual : row.kit_manual;
  const { total, done } = share(row, field);
  const words = field === "tc" ? ["выдана", "нет"] : ["набран", "не набран"];
  const text = ready ? words[0] : done > 0 && total > 1 ? `${done} из ${total}` : words[1];
  const title = manual ? `отмечено вручную: ${manual}` : total > 1 ? `${field === "tc" ? "ТК выдана" : "Комплект набран"}: ${done} из ${total} КБ` : undefined;
  return <StatusChip status={text} tone={ready ? "success" : done > 0 ? "info" : "warning"} title={title} />;
}

function ofText(part: string | undefined, whole: string | undefined): string {
  return num(whole) > 0 ? `${formatNumber(part ?? "0")} из ${formatNumber(whole ?? "0")}` : "";
}

export function ProjectsTable({ list, canEdit, open, changed }: {
  list: ProjectList; canEdit: boolean; open: (project: string) => void; changed: () => void;
}) {
  const lists = { stages: list.stages, terminals: list.terminals, blockers: list.blockers };
  const columns: DataColumn<ProjectRow>[] = [
    { key: "project", title: "Проект", value: (row) => row.project, render: (row) => <strong className="tabular">{row.project}</strong> },
    { key: "customer", title: "Заказчик", value: (row) => row.customer, maxWidth: 180 },
    {
      key: "status", title: "Этап", value: (row) => row.status, filter: true,
      // Меню этапа в строке: щелчок по нему не открывает карточку.
      render: (row) => <span className="projects-stage" onClick={(event) => event.stopPropagation()} onKeyDown={(event) => event.stopPropagation()}>
        {/* Отметки ТК / КБ — своими колонками; ручная правка отметок — в шапке карточки. */}
        <ProjectStatus project={row.project} status={row.status} blocker={row.blocker} showBlocker={false} canEdit={canEdit} floating {...lists} onChanged={changed} />
      </span>,
    },
    { key: "tc", title: "ТК", value: (row) => (tcReady(row) ? "выдана" : "нет"), render: (row) => shareChip(row, "tc"), filter: true },
    { key: "kit", title: "Комплект", value: (row) => (kitPicked(row) ? "набран" : "не набран"), render: (row) => shareChip(row, "kit"), filter: true },
    {
      key: "kit_eta", title: "Приход", hidden: true, value: (row) => row.kit_eta ?? "", render: (row) => (row.kit_eta ? formatDay(row.kit_eta) : <span className="muted">—</span>),
      align: "right", hint: "Когда придут комплектующие, пока не всё на складе (как в производственном плане)",
    },
    { key: "deadline", title: "Дедлайн", value: (row) => row.deadline ?? "", render: (row) => (row.deadline ? formatDay(row.deadline) : <span className="tone-warn">не задан</span>), align: "right" },
    {
      key: "left", title: "Осталось", value: (row) => (isClosed(row) ? null : row.work_days_left ?? null), numeric: true,
      render: (row) => (leftText(row) ? <span className={`projects-left ${leftTone(row) ? `tone-${leftTone(row)}` : ""}`}>{leftText(row)}</span> : <span className="muted">—</span>),
      hint: `Осталось рабочих дней до дедлайна по графику цеха; красным — ${BURNING_DAYS} и меньше («Горят»), жёлтым — до ${SOON_DAYS}`,
    },
    { key: "made", title: "Сделано", value: (row) => ofText(row.made, row.ordered), align: "right", hint: "Изготовлено и принято на склад готовой продукции из тиража, шт" },
    { key: "shipped", title: "Отгружено", value: (row) => ofText(row.shipped, row.ordered), align: "right", hint: "Уехало заказчику из тиража, шт" },
    {
      key: "blocker", title: "Блокер", value: (row) => row.blocker, filter: true,
      render: (row) => (row.blocker ? <span className="projects-blocker" title={row.blocker_text || undefined}><StatusChip status={row.blocker} />{row.blocker_text && <span className="muted">{row.blocker_text}</span>}</span> : <span className="muted">—</span>),
      hint: "Активный блокер; причина — рядом и в подсказке",
    },
    { key: "blocker_text", title: "Причина блокера", value: (row) => row.blocker_text ?? "", hidden: true },
    { key: "next", title: "Дальше", value: (row) => nextStep(row), render: (row) => nextStep(row) || <span className="muted">—</span>, hint: "Чего проект ждёт следующим шагом" },
    { key: "updated", title: "Обновлён", value: (row) => row.updated_at, render: (row) => formatDay(row.updated_at), hidden: true, align: "right" },
  ];
  const presets: DataPreset<ProjectRow>[] = [
    { label: "Открытые", test: (row) => !isClosed(row) },
    { label: "Горят", test: burning },
    { label: "Без техкарты", test: (row) => !isClosed(row) && !tcReady(row) },
    { label: "Ждут комплект", test: (row) => !isClosed(row) && !kitPicked(row) },
    { label: "С блокером", test: (row) => !isClosed(row) && Boolean(row.blocker) },
    { label: "В работе", test: (row) => row.status === "В работе" },
    { label: "Без срока", test: (row) => !isClosed(row) && !row.deadline },
    { label: "Закрытые", test: isClosed },
  ];
  // Ближайший срок сверху, без срока — в конце: так сразу видно, что горит.
  const sorted = [...list.items].sort((a, b) => (a.deadline ?? "9999").localeCompare(b.deadline ?? "9999") || a.project.localeCompare(b.project, "ru", { numeric: true }));
  return <DataTable<ProjectRow>
    rows={sorted} columns={columns} rowKey={(row) => row.project} label="Проекты" storageKey="projects-table"
    presets={presets} defaultPreset="Открытые" presetCountsFollowSearch
    searchPlaceholder="№ проекта или заказчик" searchLabel="Поиск проекта"
    searchText={(row) => [row.project, row.customer]}
    onRowClick={(row) => open(row.project)} rowLabel={(row) => row.project}
    rowClassName={(row) => (isClosed(row) ? "projects-row-closed" : "")}
    exportName="Проекты" emptyText="Нет проектов под выбранный отбор." />;
}
