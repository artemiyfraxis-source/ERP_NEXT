import { useEffect, useState } from "react";
import type { Principal } from "./api";
import { DataTable, type DataColumn, type DataPreset } from "./DataTable";
import { NextSteps } from "./ProjectNextStep";
import { formatDay, formatNumber, toNumber } from "./format";
import { ProjectStatus } from "./ProjectStatus";
import { StatusChip } from "./StatusChip";
import { nextSteps, type ProjectList, type ProjectRow } from "./projectsApi";
import "./projectsList.css";

/* «Проекты» плотной таблицей (UX-проход 09.12.2026, макет manager 01; erp-dense-ui): одна строка — один проект, щелчок
   по строке открывает карточку. Фильтры названы утвердительно и считают свои строки; «Колонки» и «Excel» — таблицы. */

/** «Горит» и «Дальше» считает сервер (`workflows/project_deadlines.burning`, `workflows/project_now.next_step` по лестнице этапов) —
    одно правило со строкой фактов карточки и главной менеджера; здесь только пороги цвета «Осталось». */
const BURNING_DAYS = 5;
const SOON_DAYS = 12;

/** 16" ноутбук (1536 px) и уже: колонки «Комплект» и «Отгружено» прячем по умолчанию (они остаются в «Колонках»), чтобы «Дальше»
    была видна без прокрутки вбок. */
const NARROW_BELOW = 1600;
/** Ширина «Дальше»: «Отправить на комплектацию ·» одной строкой, второй шаг — второй. */
const NEXT_WIDTH = 190;
const narrowScreen = () => typeof window !== "undefined" && window.innerWidth < NARROW_BELOW;

/** Ширина экрана → раскладка таблицы (владелец, 10.12: на 27" таблица занимала левую половину). До 1500 px — прежняя, выверенная
    под 1366: тексты в узких колонках с переносом. От 1500 px три текстовые колонки («Блокер», «Заказчик», «Дальше») делят весь
    остаток ширины; от 1900 px «Блокер» и его причина идут одной строкой; от 2200 px «Заказчик» не растягивается дальше 420 px,
    остаток уходит «Блокеру». */
export type ProjectsLayout = "narrow" | "wide" | "wider" | "huge";
export function projectsLayout(width: number): ProjectsLayout {
  return width < 1500 ? "narrow" : width < 1900 ? "wide" : width < 2200 ? "wider" : "huge";
}

function useProjectsLayout(): ProjectsLayout {
  const read = () => projectsLayout(typeof window === "undefined" ? 1366 : window.innerWidth);
  const [layout, setLayout] = useState<ProjectsLayout>(read);
  useEffect(() => {
    const onResize = () => setLayout(read());
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  return layout;
}

const num = (value: string | undefined) => toNumber(value ?? "") ?? 0;

/** Закрыт: отменён или всё отгружено — в рабочем списке не нужен. */
export function isClosed(row: ProjectRow): boolean {
  return Boolean(row.terminal) || row.status === "Отгружено" || row.status === "Отменён";
}

/** Работы больше нет (`project_now.work_over`): закрыт или весь тираж уехал. Отгруженный остаётся в «Открытых», пока его не закрыли, но
 *  срок ему не горит, а дедлайн, ТК и комплект не нужны — как на главной. */
export function workOver(row: ProjectRow): boolean {
  return row.work_over ?? (isClosed(row) || (num(row.ordered) > 0 && num(row.shipped) >= num(row.ordered)));
}

/** «снята КБ4» / «сняты КБ3, КБ4» — КБ проекта, снятые с заказа; пусто — таких нет. */
export function excludedText(row: ProjectRow): string {
  const kbs = row.excluded_kbs ?? [];
  return kbs.length ? `${kbs.length > 1 ? "сняты" : "снята"} ${kbs.join(", ")}` : "";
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

/** ТК выданы на все КБ — тот же сигнал, что в колонке «ТК»; ручная отметка «да» его не меняет (фильтр «Без техкарты»). */
export function tcIssued(row: ProjectRow): boolean {
  const { total, done } = share(row, "tc");
  return total > 0 && done === total;
}

export function kitPicked(row: ProjectRow): boolean {
  if (row.kit_picked !== undefined) return Boolean(row.kit_picked);
  const { total, done } = share(row, "kit");
  return total > 0 && done === total;
}

export function burning(row: ProjectRow): boolean {
  return !workOver(row) && Boolean(row.burning);
}

/** Проверка выданных ТК одной строкой: КБ с погрешностями, затем не проверенные; пока ТК выданы не на все КБ — сколько
 *  выдано (прежние «не проверена N» / «с погрешностями N» плитки, ревью #1330). */
export function tcState(row: ProjectRow): { text: string; tone: "success" | "info" | "warning" | "danger"; title?: string } {
  const { total, done } = share(row, "tc");
  // Ручная отметка «ТК готова» без выданных ТК — не «проверена»: показываем, что выдано на самом деле.
  const manual = row.tc_manual ? `отмечено вручную: ТК ${row.tc_manual === "да" ? "готова" : "не готова"}` : undefined;
  if (!done) return { text: row.tc_manual === "да" ? "нет · вручную «готова»" : "нет", tone: "warning", title: manual ? `${manual}; выданных ТК нет` : undefined };
  if (done < total) return { text: `${done} из ${total}`, tone: "info", title: manual ?? `ТК выдана на ${done} КБ из ${total}` };
  const issued = row.kb_stages.filter((kb) => kb.tc);
  const defects = issued.filter((kb) => kb.review?.value === "с погрешностями").map((kb) => kb.index);
  const unchecked = issued.filter((kb) => !kb.review?.value || kb.review.value === "не проверена").map((kb) => kb.index);
  if (defects.length) return { text: `с погрешностями ${defects.length}`, tone: "danger", title: `ТК с погрешностями: ${defects.join(", ")}` };
  if (unchecked.length) return { text: `не проверена ${unchecked.length}`, tone: "warning", title: `ТК не проверена: ${unchecked.join(", ")}` };
  return { text: "проверена", tone: "success", title: manual };
}

/** Выданная ТК ждёт проверки или с погрешностями (обратное прежнему «Скрыть с проверенными ТК» — только среди проектов,
 *  где ТК уже выдана; проекты без ТК — чип «Без техкарты»). */
export function tcNotChecked(row: ProjectRow): boolean {
  return row.kb_stages.some((kb) => kb.tc && (!kb.review?.value || kb.review.value === "не проверена" || kb.review.value === "с погрешностями"));
}

function leftText(row: ProjectRow): string {
  const left = row.work_days_left;
  if (left === null || left === undefined || isClosed(row)) return "";
  return left < 0 ? `просрочен ${-left}` : String(left);
}

function leftTone(row: ProjectRow): string {
  const left = row.work_days_left;
  if (left === null || left === undefined || isClosed(row)) return "";
  return burning(row) ? "danger" : left <= SOON_DAYS ? "warn" : "";
}

function kitChip(row: ProjectRow) {
  const ready = kitPicked(row);
  const { total, done } = share(row, "kit");
  const text = ready ? "набран" : done > 0 && total > 1 ? `${done} из ${total}` : "не набран";
  const title = row.kit_manual ? `отмечено вручную: ${row.kit_manual}` : total > 1 ? `Комплект набран: ${done} из ${total} КБ` : undefined;
  return <StatusChip status={text} tone={ready ? "success" : done > 0 ? "info" : "warning"} title={title} />;
}

function ofText(part: string | undefined, whole: string | undefined): string {
  return num(whole) > 0 ? `${formatNumber(part ?? "0")} из ${formatNumber(whole ?? "0")}` : "";
}

export function ProjectsTable({ list, canEdit, open, changed, principal }: {
  list: ProjectList; canEdit: boolean; open: (project: string) => void; changed: () => void; principal: Principal;
}) {
  const wideLayout = useProjectsLayout();
  // До 1600 px (16″) — раскладка «narrow»: тексты в узких колонках, «Дальше» без прокрутки вбок (PRJ-19).
  const layout: ProjectsLayout = narrowScreen() ? "narrow" : wideLayout;
  const roomy = layout !== "narrow";
  const lists = { stages: list.stages, terminals: list.terminals, blockers: list.blockers };
  const columns: DataColumn<ProjectRow>[] = [
    // КБ, снятые с заказа, — коротко рядом с номером, без своей колонки: «снята КБ4».
    { key: "project", title: "Проект", value: (row) => row.project, render: (row) => <span className="projects-number"><strong className="tabular">{row.project}</strong>{excludedText(row) && <span className="projects-excluded" title={`Сняты с заказа: ${row.excluded_kbs!.join(", ")}`}>{excludedText(row)}</span>}</span> },
    { key: "customer", title: "Заказчик", value: (row) => row.customer,
      render: (row) => <span className="projects-customer" title={row.customer}>{row.customer}</span>,
      ...(roomy ? (layout === "huge" ? { wrap: true, maxWidth: 420, minWidth: 160 } : { wrap: true, grow: true, maxWidth: "none", minWidth: layout === "wide" ? 100 : 160 }) : { wrap: true, maxWidth: 96 }) },
    {
      key: "status", title: "Этап", value: (row) => row.status, filter: true,
      // Меню этапа в строке: щелчок по нему не открывает карточку.
      render: (row) => <span className="projects-stage" onClick={(event) => event.stopPropagation()} onKeyDown={(event) => event.stopPropagation()}>
        {/* Отметки ТК / КБ — своими колонками; ручная правка отметок — в шапке карточки. */}
        <ProjectStatus project={row.project} status={row.status} blocker={row.blocker} showBlocker={false} canEdit={canEdit} floating {...lists} onChanged={changed} />
      </span>,
    },
    // «Дальше» — главная колонка списка: сразу за этапом и целиком на любом экране, не больше двух строк; тесно — уступают
    // «Заказчик» и «Блокер» (полный текст — в подсказке). Свой сохранённый порядок и ширины колонок остаются у человека.
    { key: "next", title: "Дальше", value: (row) => row.next_step ?? "", wrap: true, minWidth: NEXT_WIDTH, ...(roomy ? { grow: true, maxWidth: "none" } : { maxWidth: NEXT_WIDTH }),
      render: (row) => <span className="projects-next-cell"><NextSteps project={row.project} steps={nextSteps(row)} principal={principal} className="projects-next" /></span>,
      hint: "Что держит завершение проекта; два шага — их делают разные люди сразу" },
    {
      key: "tc", title: "ТК", value: (row) => tcState(row).text, filter: true,
      render: (row) => { const state = tcState(row); return <StatusChip status={state.text} tone={state.tone} title={state.title} />; },
      hint: "ТК: нет / выдана на часть КБ / не проверена N / с погрешностями N / проверена",
    },
    // На узком экране (до 1600 px) по умолчанию выключена в «Колонках» — «Дальше» говорит «Набрать комплект», чип «Ждут
    // комплект» работает; включённая руками — видна.
    { key: "kit", title: "Комплект", value: (row) => (kitPicked(row) ? "набран" : "не набран"), render: kitChip, filter: true, hidden: narrowScreen() },
    { key: "deadline", title: "Дедлайн", value: (row) => row.deadline ?? "", render: (row) => (row.deadline ? formatDay(row.deadline) : <span className="tone-warn">не задан</span>), align: "right" },
    {
      key: "left", title: layout === "wider" || layout === "huge" ? "Осталось, раб. дн." : "Осталось", value: (row) => (isClosed(row) ? null : row.work_days_left ?? null), numeric: true,
      render: (row) => (leftText(row) ? <span className={`projects-left ${leftTone(row) ? `tone-${leftTone(row)}` : ""}`}>{leftText(row)}</span> : <span className="muted">—</span>),
      hint: `Осталось рабочих дней до дедлайна по графику цеха; красным — ${BURNING_DAYS} и меньше («Горят»), жёлтым — до ${SOON_DAYS}`,
    },
    { key: "made", title: "Сделано, шт", value: (row) => ofText(row.made, row.ordered), align: "right", hint: "Изготовлено и принято на склад готовой продукции — по КБ набора, не больше их тиража" },
    { key: "shipped", title: "Отгружено, шт", value: (row) => ofText(row.shipped, row.ordered), align: "right", hidden: narrowScreen(), hint: "Уехало заказчику — по КБ набора, не больше их тиража" },
    {
      key: "blocker", title: "Блокер", value: (row) => row.blocker, filter: true, wrap: true, ...(roomy ? { grow: true, maxWidth: "none", minWidth: layout === "wide" ? 104 : layout === "wider" ? 220 : 320 } : { maxWidth: 104 }),
      render: (row) => (row.blocker ? <span className="projects-blocker" title={row.blocker_text || undefined}><StatusChip status={row.blocker} />{row.blocker_text && <span className="muted">{row.blocker_text}</span>}</span> : <span className="muted">—</span>),
      hint: "Активный блокер; причина — рядом и в подсказке",
    },
    { key: "blocker_text", title: "Причина блокера", value: (row) => row.blocker_text ?? "", hidden: true },
    { key: "updated", title: "Обновлён", value: (row) => row.updated_at, render: (row) => formatDay(row.updated_at), hidden: true, align: "right" },
  ];
  const presets: DataPreset<ProjectRow>[] = [
    { label: "Открытые", test: (row) => !isClosed(row) },
    { label: "Горят", test: burning },
    { label: "Без техкарты", test: (row) => !workOver(row) && !tcIssued(row) },
    { label: "ТК не проверены", test: (row) => !workOver(row) && tcNotChecked(row) },
    { label: "Ждут комплект", test: (row) => !workOver(row) && !kitPicked(row) },
    { label: "С блокером", test: (row) => !isClosed(row) && Boolean(row.blocker) },
    { label: "В работе", test: (row) => row.status === "В работе" },
    { label: "Без срока", test: (row) => !workOver(row) && !row.deadline },
    { label: "Закрытые", test: isClosed },
  ];
  // Ближайший срок сверху, без срока — в конце: так сразу видно, что горит.
  const sorted = [...list.items].sort((a, b) => (a.deadline ?? "9999").localeCompare(b.deadline ?? "9999") || a.project.localeCompare(b.project, "ru", { numeric: true }));
  return <div className={`projects-table projects-${layout}`}><DataTable<ProjectRow>
    rows={sorted} columns={columns} rowKey={(row) => row.project} label="Проекты" storageKey="projects-table"
    presets={presets} defaultPreset="Открытые" presetCountsFollowSearch
    searchPlaceholder="№ проекта или заказчик" searchLabel="Поиск проекта"
    searchText={(row) => [row.project, row.customer]}
    onRowClick={(row) => open(row.project)} rowLabel={(row) => row.project}
    rowClassName={(row) => (isClosed(row) ? "projects-row-closed" : "")}
    exportName="Проекты" emptyText="Нет проектов под выбранный отбор." /></div>;
}
