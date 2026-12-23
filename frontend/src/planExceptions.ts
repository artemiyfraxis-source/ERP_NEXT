import type { ProductionPlanRow, ShopWorkload, WorkloadProject } from "./api";
import { formatDate, formatDayMonth, plural } from "./format";
import { daysBetween } from "./serverTime";
import { statusLabel, statusTone } from "./statusTone";

/* «Сначала исключения» производственного плана (критика 22.12, P3 и P5): какие проекты требуют решения, почему и что
   нажать. Одни и те же правила — для чисел полосы над листом, для отбора строк и для колонки «Что решить». */

export type ExceptionKind = "overdue" | "late" | "blocked" | "nodate";
export const EXCEPTIONS: ReadonlyArray<{ kind: ExceptionKind; label: string; hint: string }> = [
  { kind: "overdue", label: "Просрочено", hint: "Срок проекта прошёл, а он не отгружен" },
  { kind: "late", label: "Не успевают", hint: "По прогнозу загрузки готовность позже срока. Считаются проекты с выданной ЭТК, у которых осталась работа: просроченный без ЭТК сюда не попадает" },
  { kind: "blocked", label: "Стоят", hint: "На проекте блокер: СТОП, ожидание информации или комплектующих" },
  { kind: "nodate", label: "Без срока", hint: "У проекта нет дедлайна — в прогнозе он после проектов со сроком" },
];

/** Открытый проект листа: не закрыт и не на последнем этапе («Отгружено»). */
export function isOpenRow(row: ProductionPlanRow, lastStage: string | undefined): boolean {
  return !row.terminal && row.group !== "closed" && (!lastStage || row.stage !== lastStage);
}

export type Forecast = ReadonlyMap<string, WorkloadProject>;
export const forecastOf = (workload: ShopWorkload | null): Forecast =>
  new Map((workload?.projects ?? []).map((project) => [project.project, project]));

/** Проекты с выданной ЭТК вне реестра «Проекты»: в листе их нет (решение 10.12), их часы — в загрузке. Под листом о них одна
 *  строка — с числом тех, кто не успевает, чтобы числа листа и «Загрузки» сходились на глазах (P5). */
export function outsideProjects(workload: ShopWorkload | null): { count: number; late: number } {
  const outside = (workload?.projects ?? []).filter((project) => project.outside_registry);
  return { count: outside.length, late: outside.filter((project) => project.status === "не успевает").length };
}

export function matchesException(row: ProductionPlanRow, kind: ExceptionKind, today: string, forecast: Forecast): boolean {
  if (kind === "overdue") return Boolean(row.deadline && row.deadline < today);
  if (kind === "late") return forecast.get(row.project)?.status === "не успевает";
  if (kind === "blocked") return Boolean(row.blocker);
  return !row.deadline;
}

/** Что сделать со строкой: сменить срок, снять блокер, посмотреть часы проекта. */
export type IssueAction = "deadline" | "status" | "hours";
export interface RowIssue { kind: ExceptionKind; text: string; tone: "danger" | "warning"; /** Нет — решать кнопкой нечего: изделие сделано, дальше отгрузка. */
  action?: IssueAction; label?: string }

/** Этапы, на которых производство закончено («Готово» лестницы и всё после него), а отгрузки ещё нет. */
const MADE_STAGES: ReadonlySet<string> = new Set(["Готово", "ОТК", "ОТК пройден", "Принято складом", "Готово к отгрузке", "Упаковано", "На отгрузке"]);
export const isMade = (row: Pick<ProductionPlanRow, "stage">): boolean => MADE_STAGES.has(row.stage);

function overdueText(row: ProductionPlanRow): string {
  const days = Math.abs(Math.min(row.work_days_left ?? row.days_left ?? 0, 0));
  if (!days) return `Срок прошёл ${formatDayMonth(row.deadline)}`;
  return row.work_days_left == null ? `Срок прошёл: ${days} дн. назад` : `Срок прошёл: ${days} раб. ${plural(days, ["день", "дня", "дней"])}`;
}

function lateText(row: ProductionPlanRow, forecast: WorkloadProject | undefined, horizon: string): string {
  if (!forecast?.ready || !row.deadline) return horizon ? `Не хватает мощности до ${formatDate(horizon)}` : "По прогнозу не успевает к сроку";
  const days = daysBetween(row.deadline, forecast.ready);
  return days > 0 ? `Готовность ${formatDayMonth(forecast.ready)} — на ${days} дн. позже срока` : `Готовность ${formatDayMonth(forecast.ready)}`;
}

/** Причины строки по важности: блокер, прошедший срок, прогноз позже срока, нет срока. */
export function rowIssues(row: ProductionPlanRow, today: string, forecast: Forecast, horizon = ""): RowIssue[] {
  const issues: RowIssue[] = [];
  const project = forecast.get(row.project);
  if (row.blocker) issues.push({ kind: "blocked", tone: statusTone(row.blocker.type) === "danger" ? "danger" : "warning", action: "status", label: "Снять блокер…",
    text: `${statusLabel(row.blocker.type)}${row.blocker.text ? `: ${row.blocker.text}` : ""}` });
  const overdue = matchesException(row, "overdue", today, forecast);
  // Изделие готово, срок прошёл: переносить его незачем — осталось отгрузить. В «Просрочено» проект остаётся, как и в «Сроки горят».
  if (overdue && isMade(row)) issues.push({ kind: "overdue", tone: "warning", text: `Готово, не отгружено · ${overdueText(row).replace("Срок прошёл:", "срок прошёл").replace("Срок", "срок")}` });
  else if (overdue) issues.push({ kind: "overdue", tone: "danger", text: overdueText(row), action: "deadline", label: "Перенести срок" });
  // Срок уже прошёл — «позже срока» ничего не добавляет.
  if (!overdue && project?.status === "не успевает") issues.push({ kind: "late", tone: "danger", text: lateText(row, project, horizon), action: "hours", label: "Часы проекта" });
  if (!row.deadline) issues.push({ kind: "nodate", tone: "warning", text: "Срока нет", action: "deadline", label: "Задать срок" });
  return issues;
}

/** Причина, которую показывает строка: по отбору — причина отбора, иначе самая важная. */
export function mainIssue(issues: RowIssue[], picked: ExceptionKind | null | undefined): RowIssue | undefined {
  // «Не успевают» с прошедшим сроком: причина строки — прошедший срок.
  return issues.find((issue) => issue.kind === picked) ?? (picked === "late" ? issues.find((issue) => issue.kind === "overdue") : undefined) ?? issues[0];
}

/** Загрузка текущей недели цеха: нужно к срокам против мощности. `percent` null — мощности на неделе нет. */
export function weekLoad(workload: ShopWorkload | null): { percent: number | null; demand: number; capacity: number; start: string; end: string } | null {
  const week = workload?.weeks[0];
  const cell = week && workload ? week.sites[workload.shop] : undefined;
  if (!week || !cell) return null;
  return { percent: cell.capacity > 0 ? Math.round((cell.demand / cell.capacity) * 100) : null, demand: cell.demand, capacity: cell.capacity, start: week.start, end: week.end };
}
