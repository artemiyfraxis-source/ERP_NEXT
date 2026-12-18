// «Производство» → «Реестр изделий» (владелец 02.12.2026: «где хранилище всех сборок с их заводскими номерами — не вижу»;
// v2 после просмотра на сервере). Группы «заказ → КБ», свежие первыми: строка на КБ — наименование, количество,
// изделия по статусам, проверено и принято, паспорта, чем контролировали, период. Строка раскрывается в изделия КБ с
// колонками тех проверок, что есть в плане ОТК её ЭТК (коаксиальная сборка — КСВН и затухание с нормами, жгут — прозвонка,
// изоляция, размеры). «Карточка» — что и как мерится. Изделия отменённых заданий скрыты, пока не включить «Отменённые
// задания». Только чтение; клик по изделию — карточка изделия ОТК.
import { useCallback, useEffect, useMemo, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { failureText } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { formatDay, formatDayMonth, formatNumber } from "./format";
import { LoadMore } from "./LoadMore";
import { setUrlParam, urlParam } from "./navigation";
import { PageWindow } from "./PageWindow";
import { QcItemWindow } from "./QcItemWindow";
import { StatusChip } from "./StatusChip";
import type { Tone } from "./statusTone";
import {
  CANCELLED_STATUS, CHECK_NAMES, KB_PAGE, REGISTRY_STATUSES, registryApi,
  type CheckKind, type KbCard, type KbPlan, type KbPlanCheck, type RegistryFilters, type RegistryGoods, type RegistryGroup, type RegistryItem, type RegistryPage, type RegistryStatus,
} from "./productionRegistryApi";
import "./productionRegistry.css";

const STATUS_TONE: Record<RegistryStatus, Tone> = {
  "В работе": "neutral", "Принято ОТК": "success", "Сдано на ГП": "info", "Отгружено": "success", "Брак": "danger", "На доработке": "warning",
  [CANCELLED_STATUS]: "neutral",
};
const VERDICT_TONE: Record<string, Tone> = { pass: "success", border: "warning", fail: "danger", held: "warning" };
/** Методики строки плана («ОТК → Методики»): СТО, названные в «Основании» строки (так коаксиальный осмотр сам приводит к
 *  СТО ФРАК-003-2026); КСВН и паспорт — всегда метод СТО ФРАК-002 и критерии СТО ФРАК-003; прочее без названия — СТО ФРАК-001. */
const DOC_BY_NUMBER = { "001": "sto-001", "002": "sto-002", "003": "sto-003" } as const;
const ALWAYS_DOCS: Partial<Record<CheckKind, readonly ("sto-001" | "sto-002" | "sto-003")[]>> = { vswr: ["sto-002", "sto-003"], passport: ["sto-002", "sto-003"] };
function methodDocs(check: { kind: CheckKind; source?: string | null }): ("sto-001" | "sto-002" | "sto-003")[] {
  const named = [...(check.source ?? "").matchAll(/СТО ФРАК-(00[123])-2026/g)].map((match) => DOC_BY_NUMBER[match[1] as keyof typeof DOC_BY_NUMBER]);
  const docs = [...new Set([...named, ...(ALWAYS_DOCS[check.kind] ?? [])])];
  return docs.length ? docs.sort() : ["sto-001"];
}
const DOC_NAME = { "sto-001": "СТО ФРАК-001-2026", "sto-002": "СТО ФРАК-002-2026", "sto-003": "СТО ФРАК-003-2026" } as const;
const VSWR_MODE = { all: "каждое изделие", sample: "выборка", none: "не проверять" } as const;

const num = (value: number | null | undefined, digits = 2) => (value == null ? "" : formatNumber(value, { digits }));
/** Дробное число для Excel — с запятой, без разрядов (Excel читает «1,22» как число). */
const excelNumber = (value: number | null | undefined) => (value == null ? "" : String(value).replace(".", ","));
const stop = (event: MouseEvent) => event.stopPropagation();
const empty = <span className="muted">—</span>;

/** «за всё время» / «с 01.11.2026» / «01.11.2026 — 30.11.2026» — период отбора словами. */
export function periodText(from: string, to: string): string {
  if (from && to) return `${formatDay(from)} — ${formatDay(to)}`;
  if (from) return `с ${formatDay(from)}`;
  if (to) return `по ${formatDay(to)}`;
  return "за всё время";
}

/** Период группы: один день — одна дата; один год — год только у второй даты («08.12 — 10.12.2026»). */
export const span = (from: string, to: string) => (from === to ? formatDay(from)
  : `${from.slice(0, 4) === to.slice(0, 4) ? formatDayMonth(from) : formatDay(from)} — ${formatDay(to)}`);

/** «каждое изделие» / «1 из 10» / «не проверять» — режим КСВН ЭТК. */
export function vswrModeText(plan: KbPlan["vswr"]): string {
  if (!plan) return "";
  return plan.mode === "sample" ? `1 из ${plan.every ?? 50}` : VSWR_MODE[plan.mode];
}

function isoDay(date: Date): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

const count = (value: number, tone?: Tone) => value ? <span className={tone ? `tone-${tone === "success" ? "ok" : tone}` : undefined}>{formatNumber(value)}</span> : <span className="muted">0</span>;
/** Изделий заданий группы (архивные номера ОТК не проходили): «Проверено N из …». */
const taskItems = (row: RegistryGroup) => row.items - row.archive;
/** «Проверено» и «Паспорта» имеют смысл только у изделий заданий: у КБ без номеров и у одного архива — «—». */
const noTaskItems = (row: RegistryGroup) => row.no_serials || taskItems(row) <= 0;
const piecesWord = (value: number) => (value % 10 === 1 && value % 100 !== 11 ? "без номера" : "без номеров");

/** «Брак» и «Доработка» — колонки только когда на загруженной странице есть что показать (редкие колонки не занимают место). */
export function sparseColumns(groups: RegistryGroup[]) {
  return { scrap: groups.some((row) => row.counts["Брак"] > 0), rework: groups.some((row) => row.counts["На доработке"] > 0) };
}

/** Колонки списка КБ; `exact` — поиск нашёл точный заводской номер: «Кол-во» — «1 из 1200» (найдено из КБ). */
export function groupColumns(openCard: (group: RegistryGroup) => void, show = { scrap: true, rework: true }, exact = false): DataColumn<RegistryGroup>[] {
  const columns: DataColumn<RegistryGroup>[] = [
    // Заказ — заголовок группы на экране; в Excel — своя колонка, иначе выгрузка теряет, чья это КБ.
    { key: "project", title: "Заказ", value: (row) => row.project, hidden: true, export: true },
    // КБ — сама ссылка на карточку КБ (отдельная колонка «Карточка» отнимала ширину у «Периода» на 16").
    { key: "item", title: "КБ", value: (row) => row.item, render: (row) => <><button type="button" className="link-button reg-fn"
      aria-label={`Карточка КБ ${row.project} · ${row.item}`} title="Карточка КБ" onClick={(event) => { stop(event); openCard(row); }}>{row.item}</button>
      {row.no_serials && <span className="reg-tag" title="Склад принял и отгрузил КБ по штукам, заводских номеров нет">без номеров</span>}
      {row.archive > 0 && <span className="reg-tag" title="Архивные номера: присвоены в ERP после отгрузки, на изделиях не нанесены">архив {formatNumber(row.archive)}</span>}</> },
    { key: "name", title: "Изделие", value: (row) => row.name, wrap: true, grow: true, minWidth: 150, maxWidth: 320,
      render: (row) => <>{row.name || empty}{row.cancelled && <span className="muted"> · задание отменено</span>}</> },
    // Задания — в раскрытой строке и карточке КБ; колонкой — по «Колонки» (в Excel всегда): иначе список не входит в 16".
    { key: "tasks", title: "Задания", hidden: true, export: true, value: (row) => row.tasks.map((task) => task.number).join(", "),
      render: (row) => row.tasks.length ? <span className="reg-task">{row.tasks.map((task) => task.number).join(", ")}</span> : empty },
    // Сколько изделий и штук КБ под отбором (точный номер — одно) — в Excel своей колонкой, «Кол-во» остаётся числом.
    // Колонка есть всегда (скрыта): появись она только при точном поиске, таблица показала бы её как новую.
    { key: "found", title: "Найдено", hint: "Изделий и штук КБ под отбором", value: (row) => row.no_serials ? Object.values(row.counts).reduce((sum, value) => sum + value, 0) : row.items + row.unnumbered,
      numeric: true, hidden: true, export: true },
    // Штуки склада сверх изделий — здесь же, «+1 без №»: сумма статусов строки = количество + они (в Excel — «Без №»).
    { key: "quantity", title: "Кол-во", hint: exact ? "Найдено изделий из штук по заданиям КБ" : "Штук по заданиям КБ (без отменённых); «+N без №» — штуки склада ГП сверх изделий КБ, они в статусах",
      value: (row) => row.quantity, numeric: true,
      render: (row) => exact ? <span className="tnum">{formatNumber(row.items + row.unnumbered)} <span className="muted">из {formatNumber(row.quantity)}</span></span>
        : <>{formatNumber(row.quantity)}{!row.no_serials && row.unnumbered > 0 && <span className="reg-hint muted"
        title={`${formatNumber(row.unnumbered)} шт склада ГП ${piecesWord(row.unnumbered)} сверх изделий КБ: в статусах, заводских номеров у них нет`}>+{formatNumber(row.unnumbered)} без №</span>}</> },
    // Excel: числа — только числами (СУММ работает), пояснения — своими колонками.
    { key: "unnumbered", title: "Без №", hint: "Штук склада ГП сверх изделий КБ, без заводских номеров", value: (row) => row.no_serials ? 0 : row.unnumbered,
      numeric: true, hidden: true, export: true },
    { key: "work", title: "В работе", value: (row) => row.counts["В работе"], numeric: true, render: (row) => count(row.counts["В работе"]) },
    { key: "accepted", title: "Принято ОТК", value: (row) => row.counts["Принято ОТК"], numeric: true, render: (row) => count(row.counts["Принято ОТК"], "success") },
    { key: "goods", title: "Сдано на ГП", hint: "Штук принято складом готовой продукции и ещё не отгружено", value: (row) => row.counts["Сдано на ГП"], numeric: true, render: (row) => count(row.counts["Сдано на ГП"], "info") },
    { key: "shipped", title: "Отгружено", hint: "Штук отгружено со склада готовой продукции", value: (row) => row.counts["Отгружено"], numeric: true,
      render: (row) => <>{count(row.counts["Отгружено"], "success")}{row.no_qc > 0 && <span className="reg-hint tone-warn" title="Отгружено без решения ОТК в реестре">без ОТК {formatNumber(row.no_qc)}</span>}</> },
    { key: "no_qc", title: "Без ОТК", hint: "Отгружено без решения ОТК в реестре", value: (row) => row.no_qc, numeric: true, hidden: true, export: true },
    ...(show.scrap ? [{ key: "scrap", title: "Брак", value: (row: RegistryGroup) => row.counts["Брак"], numeric: true, render: (row: RegistryGroup) => count(row.counts["Брак"], "danger") }] : []),
    ...(show.rework ? [{ key: "rework", title: "Доработка", value: (row: RegistryGroup) => row.counts["На доработке"], numeric: true, render: (row: RegistryGroup) => count(row.counts["На доработке"], "warning") }] : []),
    { key: "measured", title: "Проверено", hint: "Изделий заданий с замером КСВН или записанной проверкой ОТК — из изделий заданий группы (архивные номера ОТК не проходили)",
      value: (row) => noTaskItems(row) ? -1 : row.measured, numeric: true,
      exportValue: (row) => noTaskItems(row) ? "" : `${row.measured} из ${taskItems(row)}`,
      render: (row) => noTaskItems(row) ? empty : <span>{formatNumber(row.measured)} <span className="muted">из {formatNumber(taskItems(row))}</span></span> },
    { key: "passports", title: "Паспорта", value: (row) => noTaskItems(row) ? -1 : row.passports, numeric: true,
      exportValue: (row) => noTaskItems(row) ? "" : row.passports, render: (row) => noTaskItems(row) ? empty : count(row.passports) },
    { key: "controls", title: "Контроль", hint: "Чем изделия уже проверяли; план — в карточке КБ", value: (row) => row.controls.map((kind) => CHECK_NAMES[kind]).join(" · "),
      wrap: true, minWidth: 88, maxWidth: 120, render: (row) => row.controls.length ? row.controls.map((kind) => CHECK_NAMES[kind]).join(" · ") : empty },
    { key: "period", title: "Период", value: (row) => row.date_to, exportValue: (row) => row.date_to ? span(row.date_from, row.date_to) : "",
      render: (row) => row.date_to ? <span className="tnum reg-period-cell">{span(row.date_from, row.date_to)}</span> : empty },
  ];
  return columns;
}

/** «годно · 4855 мм» / «не годно · обрыв цепи 3» — результат строки ОТК словами (и в Excel). */
export function resultText(check: RegistryItem["checks"][CheckKind]): string {
  if (!check?.result) return "";
  return `${check.result === "ok" ? "годно" : "не годно"}${check.value ? ` · ${check.value}` : ""}`;
}

function resultCell(check: RegistryItem["checks"][CheckKind]): ReactNode {
  if (!check?.result) return empty;
  return <span className={check.result === "ok" ? "tone-ok" : "tone-danger"} title={check.checked_by ? `${check.checked_by}${check.checked_at ? `, ${formatDay(check.checked_at)}` : ""}` : undefined}>
    {resultText(check)}</span>;
}

const statusText = (row: RegistryItem) => row.no_qc ? "Отгружено · без ОТК" : row.status;
const passportText = (row: RegistryItem) => row.passport
  ? `выдан ${formatDay(row.passport.issued_at)}${row.passport.version > 1 ? ` · вер. ${row.passport.version}` : ""}` : "";

/** Общие колонки изделия: номер, задание, статус — у раскрытой строки и у карточки КБ. */
function itemHead(): DataColumn<RegistryItem>[] {
  return [
    { key: "factory_number", title: "Заводской №", value: (row) => row.factory_number ?? "",
      exportValue: (row) => row.factory_number ?? `№ ${row.position} · номер не выдан`,
      render: (row) => row.factory_number ? <b className="reg-fn">{row.factory_number}</b> : <span className="muted">№ {row.position} · номер не выдан</span> },
    { key: "task", title: "Задание", value: (row) => row.archive ? "присвоен в ERP" : row.task_number,
      render: (row) => row.archive ? <span className="muted" title="Номер присвоен в ERP после отгрузки, на изделии не нанесён">присвоен в ERP</span> : <span className="reg-task">{row.task_number}</span> },
    { key: "status", title: "Статус", value: (row) => row.status, exportValue: statusText, render: (row) => row.no_qc
        ? <span title="Склад ГП отгрузил КБ, решения ОТК по этому изделию в реестре нет"><StatusChip status="Отгружено · без ОТК" tone="warning" /></span>
        : <span title={row.derived ? `Выведено из склада ГП; записано: ${row.stored_status}` : undefined}><StatusChip status={row.status} tone={STATUS_TONE[row.status]} /></span> },
  ];
}

/** КСВН, вердикт и затухание — когда КСВН в плане ОТК КБ. */
function vswrColumns(plan: KbPlan | null, withLoss: boolean): DataColumn<RegistryItem>[] {
  const norm = plan?.vswr?.norm;
  const loss = plan?.vswr?.loss_norm_db;
  return [
    { key: "vswr", title: norm != null ? `КСВН ≤ ${num(norm)}` : "КСВН", hint: "Наибольший КСВН последнего замера", value: (row) => row.vswr?.max_vswr ?? "", numeric: true,
      exportValue: (row) => excelNumber(row.vswr?.max_vswr),
      render: (row) => row.vswr?.max_vswr != null ? <span title={row.vswr.max_vswr_mhz != null ? `при ${num(row.vswr.max_vswr_mhz, 0)} МГц, норма замера ≤ ${num(row.vswr.norm)}` : undefined}>{num(row.vswr.max_vswr)}</span> : empty },
    { key: "verdict", title: "Вердикт КСВН", value: (row) => row.vswr?.verdict_name ?? "",
      render: (row) => row.vswr ? <StatusChip status={row.vswr.verdict_name} tone={VERDICT_TONE[row.vswr.verdict] ?? "neutral"} /> : empty },
    ...(withLoss ? [{ key: "loss", title: loss != null ? `Затухание ≤ ${num(loss, 1)} дБ` : "Затухание, дБ", hint: "Наибольшее затухание последнего замера",
      value: (row: RegistryItem) => row.vswr?.loss_db ?? "", numeric: true, exportValue: (row: RegistryItem) => excelNumber(row.vswr?.loss_db),
      render: (row: RegistryItem) => row.vswr?.loss_db != null
        ? <span className={row.vswr.loss_verdict === "fail" ? "tone-danger" : undefined}>{num(row.vswr.loss_db)}</span> : empty }] : []),
  ];
}

const passportColumn: DataColumn<RegistryItem> = { key: "passport", title: "Паспорт", value: (row) => row.passport ? row.passport.version : "", exportValue: passportText,
  render: (row) => row.passport
    ? <span className="reg-passport">
      <a className="link-button" href={row.passport.pdf_url} target="_blank" rel="noopener" onClick={stop}>PDF</a>
      {row.passport.public_url && <a className="link-button" href={row.passport.public_url} target="_blank" rel="noopener noreferrer" onClick={stop}>Открыть</a>}
      {row.passport.version > 1 && <span className="muted">вер. {row.passport.version}</span>}
    </span>
    : empty };
const dateColumn: DataColumn<RegistryItem> = { key: "date", title: "Дата", hint: "Решение ОТК, без него — последний замер, без него — запуск задания",
  value: (row) => row.date, exportValue: (row) => formatDay(row.date), render: (row) => <span className="tnum">{formatDay(row.date)}</span> };
const inspectorColumn: DataColumn<RegistryItem> = { key: "inspector", title: "Контролёр", value: (row) => row.qc?.inspector ?? "", render: (row) => row.qc?.inspector || empty };

/** Раскрытая строка списка — коротко: номер, задание, статус, КСВН (если в плане), контролёр, паспорт, дата. Остальное
 *  (проверки по видам, ЭТК, коробка) — в карточке КБ. */
export function compactItemColumns(kinds: CheckKind[], plan: KbPlan | null): DataColumn<RegistryItem>[] {
  return [...itemHead(), ...(kinds.includes("vswr") ? vswrColumns(plan, false) : []), inspectorColumn, passportColumn, dateColumn];
}

/** Колонки изделий КБ: общие + проверки плана ОТК её ЭТК (`columns`), КСВН и затухание — только если КСВН в плане. */
export function itemColumns(kinds: CheckKind[], plan: KbPlan | null): DataColumn<RegistryItem>[] {
  const [number, task, status] = itemHead();
  const etk: DataColumn<RegistryItem> = { key: "etk", title: "ЭТК", hint: "Ревизия ЭТК, по которой ОТК судит изделие", value: (row) => row.etk_revision ?? "", numeric: true,
    exportValue: (row) => row.etk_revision != null ? `ред. ${row.etk_revision}` : "", render: (row) => row.etk_revision != null ? `ред. ${row.etk_revision}` : empty };
  const checks: DataColumn<RegistryItem>[] = kinds.filter((kind) => kind !== "passport").flatMap((kind): DataColumn<RegistryItem>[] => kind === "vswr"
    ? vswrColumns(plan, true)
    : [{ key: `check-${kind}`, title: CHECK_NAMES[kind], value: (row) => row.checks[kind]?.result ?? "", exportValue: (row) => resultText(row.checks[kind]), render: (row) => resultCell(row.checks[kind]) }]);
  // Склад ГП — у КБ целиком (штуки, не изделия): он один раз в «Склад готовой продукции» карточки, не колонкой у каждого изделия.
  const tail: DataColumn<RegistryItem>[] = [
    { key: "qc_date", title: "Дата ОТК", value: (row) => row.qc?.decided_at ?? "", exportValue: (row) => formatDay(row.qc?.decided_at),
      render: (row) => row.qc?.decided_at ? <span className="tnum">{formatDay(row.qc.decided_at)}</span> : empty },
    inspectorColumn,
    passportColumn,
    { key: "box", title: "Коробка", value: (row) => row.box?.code || row.box?.number || "", render: (row) => row.box ? (row.box.code || row.box.number || "без номера") : empty },
    dateColumn,
  ];
  return [number, task, etk, status, ...checks, ...tail];
}

/** Критерий строки плана: пункты ЭТК (`points`, сервер) — списком, один — строкой. Текст по «; » не режется: «; » бывает
 *  внутри пункта («…по утверждённым критериям; типовую глубину не применять»). */
function Criterion({ check }: { check: KbPlanCheck }) {
  // Один и тот же шаг «Контроль» стоит в нескольких операциях ЭТК — в плане он один раз.
  const parts = [...new Set((check.points ?? []).map((part) => part.trim()).filter(Boolean))];
  return parts.length > 1 ? <ul className="reg-criteria">{parts.map((part, index) => <li key={index}>{part}</li>)}</ul> : <>{parts[0] ?? check.criterion}</>;
}

/** «каждое изделие · норма ≤ 1,30 · 1 000–3 000 МГц» / «… · норма не задана (причина)» — полоса только с обеими границами. */
export function vswrPlanText(vswr: NonNullable<KbPlan["vswr"]>): string {
  const band = vswr.band_mhz;
  const bandText = band && band.length === 2 && band[0] != null && band[1] != null ? ` · ${num(band[0], 0)}–${num(band[1], 0)} МГц` : "";
  const norm = vswr.norm != null ? ` · норма ≤ ${num(vswr.norm)}` : ` · норма не задана${vswr.norm_reason ? ` (${vswr.norm_reason})` : ""}`;
  return `${vswrModeText(vswr)}${norm}${bandText}`;
}

/** Откуда норма КСВН: заказчик (КД), генератор ЭТК по разъёмам и кабелю или запись в ЭТК. */
export function normSource(vswr: NonNullable<KbPlan["vswr"]>): string {
  const basis = vswr.basis ? ` · ${vswr.basis}` : "";
  if (vswr.source === "customer") return `норма заказчика из КД${basis}`;
  if (!vswr.source || vswr.source === "computed") return `по разъёмам и кабелю (генератор ЭТК)${basis}`;
  return `${vswr.source}${basis}`;
}

/** Открыть изделие в окне ОТК: строка реестра и ГРН склада ГП (у изделия своего ГРН нет, когда статус выведен из КБ). */
export type OpenItem = (serialId: string, row?: RegistryItem, grn?: string) => void;

/** Изделия КБ с колонками её плана ОТК; `compact` — раскрытая строка списка: короткие колонки, без своей панели. */
function KbItemsTable({ card, openItem, compact = false }: { card: KbCard; openItem: OpenItem; compact?: boolean }) {
  // У архивного номера нет изделия в ОТК: клик ничего не открывает (CSS `.reg-archive` снимает курсор и подсветку).
  return <DataTable label={`Изделия КБ ${card.item}`} rows={card.rows}
    // Только архивные номера: проверок, ЭТК, паспортов и коробок у них нет — номер, «присвоен в ERP», статус и дата.
    columns={archiveOnly(card) ? [...itemHead(), dateColumn] : compact ? compactItemColumns(card.columns, card.plan) : itemColumns(card.columns, card.plan)}
    rowKey={(row) => row.serial_id}
    storageKey={compact ? undefined : `production-registry-items-${card.columns.join("-")}`}
    exportName={compact ? undefined : `Реестр изделий ${card.project} ${card.item} (текущая страница)`}
    compactBelow={compact ? Number.MAX_SAFE_INTEGER : 0}
    onRowClick={(row) => { if (!row.archive) openItem(row.serial_id, row, row.goods?.grn || card.goods?.grn || ""); }}
    rowClassName={(row) => row.archive ? "reg-archive" : ""}
    rowTitle={(row) => row.archive ? "" : `Карточка ОТК изделия ${row.factory_number ?? `№ ${row.position}`}`}
    phoneCards={false} emptyText="По отбору списка изделий КБ нет" />;
}

/** «Показано 200 из 350 000» и «Показать ещё 200»: карточка КБ грузится страницами, Excel выгружает показанное. */
function KbPager({ card, more }: { card: KbCard; more: KbMore }) {
  const left = card.shown - card.rows.length;
  if (left <= 0) return null;
  return <div className="reg-pager" role="group" aria-label="Страницы изделий КБ">
    <span className="tnum" role="status">Показано {formatNumber(card.rows.length)} из {formatNumber(card.shown)}</span>
    <button type="button" className="secondary small" disabled={more.busy} onClick={more.load}>{more.busy ? "Загружаем…" : `Показать ещё ${formatNumber(Math.min(KB_PAGE, left))}`}</button>
    <span className="muted">Excel выгружает только показанные строки (текущую страницу)</span>
    {more.error && <span className="tone-danger" role="alert">{more.error}</span>}
  </div>;
}

/** Почему у КБ нет плана ОТК: заданий нет (только номера из архива склада), план не собрался или ЭТК не выпущена. */
export function noPlanText(card: Pick<KbCard, "tasks" | "plan_error">): string {
  if (!card.tasks.length) return "Задание не запущено";
  return card.plan_error ? "План ОТК не собран" : "ЭТК не выпущена";
}

/** Одна строка о плане: «ЭТК ред. 4 · Осмотр · Размеры · КСВН ≤ 1,30 (каждое изделие) · Паспорт». */
export function planLine(card: Pick<KbCard, "plan" | "tasks" | "plan_error">): string {
  const plan = card.plan;
  if (!plan) return noPlanText(card);
  const checks = plan.checks.filter((check) => check.required || check.kind === "passport").map((check) =>
    check.kind === "vswr" && plan.vswr ? `КСВН${plan.vswr.norm != null ? ` ≤ ${num(plan.vswr.norm)}` : ""} (${vswrModeText(plan.vswr)})` : CHECK_NAMES[check.kind]);
  return [`ЭТК ред. ${plan.etk.revision ?? "—"}`, ...checks].join(" · ");
}

/** Склад ГП по КБ: принято, упаковано, отгружено (штуки КБ), дата отгрузки и ГРН. */
function GoodsFacts({ goods }: { goods: RegistryGoods | null }) {
  if (!goods) return <p className="empty">Склад готовой продукции эту КБ не вёл.</p>;
  return <dl className="reg-card-facts reg-goods">
    <div><dt>Заказано</dt><dd className="tnum">{formatNumber(goods.ordered)} шт</dd></div>
    <div><dt>Принято складом</dt><dd className="tnum">{formatNumber(goods.accepted)} шт</dd></div>
    <div><dt>Упаковано</dt><dd className="tnum">{formatNumber(goods.packed)} шт</dd></div>
    <div><dt>Отгружено</dt><dd className="tnum">{formatNumber(goods.sent)} шт{goods.sent ? ` · ${goods.shipped_at ? formatDay(goods.shipped_at) : "даты отгрузки нет"}` : ""}</dd></div>
    <div><dt>ГРН</dt><dd className="tnum">{goods.grn || "—"}</dd></div>
    <div><dt>Состояние</dt><dd>{goods.state}</dd></div>
  </dl>;
}

const NO_SERIALS_TEXT = "Изделия этой КБ сделаны без заводских номеров";

/** Загрузка страницы карточки КБ: один запрос на КБ, отбор и смещение — его делят раскрытая строка и окно «Карточка». */
export type KbLoader = (group: RegistryGroup, offset?: number) => Promise<KbCard>;

interface KbMore { busy: boolean; error: string; load: () => void }

/** Первая страница карточки и «Показать ещё»: следующие страницы дописываются к строкам; смена отбора — снова с первой. */
function useKb(group: RegistryGroup, loadKb: KbLoader) {
  const [card, setCard] = useState<KbCard | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [moreError, setMoreError] = useState("");
  const ticket = useRef(0);
  useEffect(() => {
    const mine = ++ticket.current;
    setCard(null); setError(""); setBusy(false); setMoreError("");
    loadKb(group, 0)
      .then((loaded) => { if (mine === ticket.current) setCard(loaded); })
      .catch((reason) => { if (mine === ticket.current) setError(failureText(reason, "Изделия КБ не загрузились")); });
    return () => { ticket.current++; };
  }, [group.project, group.item, loadKb]);
  function load() {
    if (!card || busy) return;
    const mine = ticket.current;
    setBusy(true); setMoreError("");
    loadKb(group, card.rows.length)
      .then((loaded) => { if (mine === ticket.current) setCard((current) => current && ({ ...loaded, rows: [...current.rows, ...loaded.rows] })); })
      .catch((reason) => { if (mine === ticket.current) setMoreError(failureText(reason, "Следующие изделия не загрузились")); })
      .finally(() => { if (mine === ticket.current) setBusy(false); });
  }
  return { card, error, more: { busy, error: moreError, load } satisfies KbMore };
}

/** «Изделия по отбору: 3 из 8» — когда раскрытая КБ показывает не все свои изделия. */
const shownText = (card: KbCard) => card.shown < card.items ? `Изделия по отбору: ${formatNumber(card.shown)} из ${formatNumber(card.items)}` : `Все изделия КБ: ${formatNumber(card.items)}`;

/** КБ знает только архивные номера (заданий нет): ОТК по ним не проводился — плана и «Проверено» нет. */
export const archiveOnly = (card: Pick<KbCard, "tasks" | "archive" | "no_serials">) => !card.no_serials && !card.tasks.length && card.archive > 0;
const ARCHIVE_TEXT = "Номера присвоены в ERP после отгрузки, на изделиях не нанесены; ОТК по ним не проводился";

/** Раскрытая группа: план одной строкой и изделия КБ коротким списком (полный — в карточке КБ). */
function KbItems({ group, loadKb, openItem, openCard }: { group: RegistryGroup; loadKb: KbLoader; openItem: OpenItem; openCard: () => void }) {
  const { card, error, more } = useKb(group, loadKb);
  if (error) return <div className="error-banner" role="alert">{error}</div>;
  if (!card) return <p className="empty">Загрузка…</p>;
  if (card.no_serials) return <div className="reg-kb"><p className="reg-kb-plan"><span>{NO_SERIALS_TEXT}: склад вёл её штуками.</span>
    <button type="button" className="secondary small" onClick={openCard}>Карточка КБ</button></p><GoodsFacts goods={card.goods} /></div>;
  return <div className="reg-kb">
    <div className="reg-kb-plan"><span>{archiveOnly(card) ? ARCHIVE_TEXT : planLine(card)} · {shownText(card)}</span>
      <button type="button" className="secondary small" onClick={openCard}>{archiveOnly(card) ? "Карточка КБ" : "Что и как мерится"}</button></div>
    {card.plan_error && <div className="warning-inline" role="status">{card.plan_error}</div>}
    <KbItemsTable card={card} openItem={openItem} compact />
    <KbPager card={card} more={more} />
  </div>;
}

/** Карточка КБ: что и как мерится (чек-лист ОТК из ЭТК) и изделия с результатами. */
export function KbCardWindow({ group, loadKb, close, openItem }: { group: RegistryGroup; loadKb: KbLoader; close: () => void; openItem: OpenItem }) {
  const { card, error, more } = useKb(group, loadKb);
  const plan = card?.plan ?? null;
  return <PageWindow label={`КБ ${group.item} · ${group.project}`} size="table" dismissable close={close}>
    <section className="panel reg-card">
      <div className="reg-card-head">
        <h2>{group.project} · {group.item}{group.name && <span className="muted"> · {group.name}</span>}</h2>
        <button type="button" className="secondary" onClick={close}>Закрыть</button>
      </div>
      {error && <div className="error-banner" role="alert">{error}</div>}
      {!error && !card && <p className="empty">Загрузка…</p>}
      {card && <>
        {card.no_serials ? <>
          <p className="empty">{NO_SERIALS_TEXT}: склад принял и отгрузил её по штукам, заданий и ОТК по номерам в ERP нет.</p>
          <h3>Склад готовой продукции</h3>
          <GoodsFacts goods={card.goods} />
        </> : archiveOnly(card) ? <>
        <dl className="reg-card-facts">
          <div><dt>Задания</dt><dd>{empty}</dd></div>
          <div><dt>Изделий</dt><dd className="tnum">{formatNumber(card.items)} · номера в ERP</dd></div>
        </dl>
        <p className="reg-card-note">{ARCHIVE_TEXT}.</p>
        <h3>Изделия <span className="muted">· {shownText(card)}</span></h3>
        <KbItemsTable card={card} openItem={openItem} />
        <KbPager card={card} more={more} />
        <h3>Склад готовой продукции</h3>
        <GoodsFacts goods={card.goods} />
        </> : <>
        <dl className="reg-card-facts">
          <div><dt>Задания</dt><dd>{card.tasks.map((task) => `${task.number} · ${formatNumber(task.quantity)} шт${task.cancelled ? " (отменено)" : ""}`).join("; ")}</dd></div>
          <div><dt>ЭТК</dt><dd>{plan ? `ред. ${plan.etk.revision ?? "—"}${plan.etk.current_revision && plan.etk.current_revision !== plan.etk.revision ? ` (выдана ред. ${plan.etk.current_revision})` : ""} · задание ${plan.task_number}` : noPlanText(card)}</dd></div>
          {plan?.vswr && <div><dt>КСВН</dt><dd>{vswrPlanText(plan.vswr)}</dd></div>}
          {plan?.vswr && plan.vswr.norm != null && <div><dt>Основание нормы</dt><dd>{normSource(plan.vswr)}</dd></div>}
          {plan?.vswr && <div><dt>Затухание</dt><dd>{plan.vswr.loss_norm_db != null ? `≤ ${num(plan.vswr.loss_norm_db, 1)} дБ` : `норма не задана${plan.vswr.loss_reason ? ` (${plan.vswr.loss_reason})` : ""}`}</dd></div>}
          <div><dt>Изделий</dt><dd className="tnum">{formatNumber(card.items)} · принято {formatNumber(card.passed)} · паспортов {formatNumber(card.passports)}{card.archive > 0 ? ` · номера в ERP ${formatNumber(card.archive)}` : ""}</dd></div>
        </dl>
        <h3>Что и как мерится</h3>
        {card.plan_error && <div className="warning-inline" role="status">{card.plan_error}</div>}
        {plan ? <div className="table-wrap"><table className="grid reg-plan">
          <thead><tr><th scope="col">Проверка</th><th scope="col">Что и норма</th><th scope="col">Основание</th><th scope="col">Чем</th><th scope="col">Методика</th></tr></thead>
          <tbody>{plan.checks.map((check) => <tr key={check.kind} className={check.required ? undefined : "muted"}>
            <td><b>{check.title}</b>{!check.required && <span className="muted"> · не обязательно</span>}</td>
            <td><Criterion check={check} /></td>
            <td>{check.source || empty}</td>
            <td>{check.tools || empty}</td>
            <td>{methodDocs(check).length ? methodDocs(check).map((doc, index) => <span key={doc}>{index > 0 && ", "}<a className="link-button" href={`?section=quality&tab=methods&doc=${doc}`} target="_blank" rel="noopener">{DOC_NAME[doc]}</a></span>) : empty}</td>
          </tr>)}</tbody>
        </table></div> : <p className="empty">{card ? noPlanText(card) : ""}</p>}
        {plan && (plan.instruments.length > 0 || plan.missing_instruments.length > 0) && <p className="reg-card-tools">
          <b>Средства измерений:</b> {plan.instruments.map((entry) => `${entry.number} ${entry.name} (${entry.purpose})`).join("; ") || "—"}
          {plan.missing_instruments.length > 0 && <span className="tone-warn"> · нет действующих: {plan.missing_instruments.map((entry) => `${entry.tool} (${entry.purpose})`).join("; ")}</span>}
        </p>}
        <h3>Изделия <span className="muted">· {shownText(card)}</span></h3>
        <KbItemsTable card={card} openItem={openItem} />
        <KbPager card={card} more={more} />
        <h3>Склад готовой продукции</h3>
        <GoodsFacts goods={card.goods} />
        </>}
      </>}
    </section>
  </PageWindow>;
}

const EMPTY_FILTERS: RegistryFilters = { q: "", project: "", status: "", date_from: "", date_to: "", cancelled: false };
/** Отбор в адресе: поиск, проект, период, отменённые и вкладка статуса — F5 и ссылка открывают тот же отбор (SHELL-21). */
const URL_KEYS = { q: "q", project: "project", date_from: "from", date_to: "to", cancelled: "cancelled", status: "status" } as const;
/** Последний отбор вкладки браузера: вернулся в реестр из другого раздела (адрес без отбора) — отбор тот же. */
const SAVED_FILTERS = "production-registry-filters";
const isDay = (value: string) => /^\d{4}-\d{2}-\d{2}$/.test(value) ? value : "";

function filtersFromUrl(): RegistryFilters {
  const cancelled = urlParam(URL_KEYS.cancelled) === "1";
  const status = urlParam(URL_KEYS.status);
  const known = (REGISTRY_STATUSES as readonly string[]).includes(status) || (cancelled && status === CANCELLED_STATUS);
  return { q: urlParam(URL_KEYS.q).slice(0, 200), project: urlParam(URL_KEYS.project), date_from: isDay(urlParam(URL_KEYS.date_from)),
    date_to: isDay(urlParam(URL_KEYS.date_to)), cancelled, status: known ? status as RegistryStatus : "" };
}

/** Один и тот же отбор — по полям адреса (`URL_KEYS`), а не по тексту объектов с разным порядком полей. */
export const sameFilters = (a: RegistryFilters, b: RegistryFilters) =>
  (Object.keys(URL_KEYS) as (keyof typeof URL_KEYS)[]).every((key) => a[key] === b[key]);

function saveFilters(filters: RegistryFilters) {
  setUrlParam(URL_KEYS.q, filters.q || null);
  setUrlParam(URL_KEYS.project, filters.project || null);
  setUrlParam(URL_KEYS.date_from, filters.date_from || null);
  setUrlParam(URL_KEYS.date_to, filters.date_to || null);
  setUrlParam(URL_KEYS.cancelled, filters.cancelled ? "1" : null);
  setUrlParam(URL_KEYS.status, filters.status || null);
  try { window.sessionStorage.setItem(SAVED_FILTERS, JSON.stringify(filters)); } catch { /* без хранилища — только адрес */ }
}

/** Отбор при открытии: из адреса; адрес без отбора (пришли из другого раздела) — последний отбор этой вкладки. */
export function initialFilters(): RegistryFilters {
  if (Object.values(URL_KEYS).some((key) => urlParam(key))) return filtersFromUrl();
  try {
    const saved = JSON.parse(window.sessionStorage.getItem(SAVED_FILTERS) ?? "null") as Partial<RegistryFilters> | null;
    if (!saved) return EMPTY_FILTERS;
    const restored: RegistryFilters = { ...EMPTY_FILTERS, ...saved, date_from: isDay(String(saved.date_from ?? "")), date_to: isDay(String(saved.date_to ?? "")) };
    if (restored.status === CANCELLED_STATUS && !restored.cancelled) restored.status = "";
    if (restored.status && !(REGISTRY_STATUSES as readonly string[]).includes(restored.status) && restored.status !== CANCELLED_STATUS) restored.status = "";
    saveFilters(restored);
    return restored;
  } catch {
    return EMPTY_FILTERS;
  }
}

/** «Показано 100 КБ из 123»: список приходит с сервера страницами по 100 КБ, догружается прокруткой до низа. */
export const shownGroupsText = (shown: number, total: number) => `Показано ${formatNumber(shown)} КБ из ${formatNumber(total)}`;

export function ProductionRegistry() {
  const [filters, setFilters] = useState<RegistryFilters>(initialFilters);
  const [page, setPage] = useState<RegistryPage | null>(null);
  const [groups, setGroups] = useState<RegistryGroup[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [item, setItemId] = useState("");
  const [itemRow, setItemRow] = useState<{ row?: RegistryItem; grn: string }>({ grn: "" });
  const setItem: OpenItem = (id, row, grn = "") => { setItemId(id); setItemRow({ row, grn: row?.goods?.grn || grn }); };
  const [card, setCard] = useState<RegistryGroup | null>(null);
  const request = useRef(0);
  // Один запрос карточки КБ на КБ и отбор: раскрытая строка и окно «Карточка» берут его отсюда; новый отбор — заново.
  const kbCache = useRef(new Map<string, Promise<KbCard>>());
  const applied = useRef<RegistryFilters>(EMPTY_FILTERS);
  // Новый отбор списка — новая загрузчик-функция: открытые карточки КБ начинают с первой страницы.
  const [epoch, setEpoch] = useState(0);
  const loadKb = useCallback<KbLoader>((group, offset = 0) => {
    const filters = applied.current;
    const key = JSON.stringify([group.project, group.item, filters.cancelled, filters.q, filters.status, filters.date_from, filters.date_to, offset]);
    let found = kbCache.current.get(key);
    if (!found) {
      found = registryApi.kb(group.project, group.item, filters, offset);
      found.catch(() => kbCache.current.delete(key));
      kbCache.current.set(key, found);
    }
    return found;
  }, [epoch]);

  async function load(next: RegistryFilters, offset = 0) {
    const ticket = ++request.current;
    applied.current = next;
    if (!offset) kbCache.current.clear();
    setLoading(true);
    setError("");
    try {
      const result = await registryApi.page(next, offset);
      if (ticket !== request.current) return;
      setPage(result);
      setGroups((current) => (offset ? [...current, ...result.groups] : result.groups));
    } catch (reason) {
      if (ticket === request.current) setError(failureText(reason, "Реестр изделий не загрузился"));
    } finally {
      // Раскрытые КБ перечитываются вместе с новым списком, не раньше: строка, которой под новым отбором нет (КБ
      // отменённого задания после «Отменённые задания» = нет), уходит, не спросив сервер (иначе 404 в консоли).
      if (ticket === request.current) { setLoading(false); if (!offset) setEpoch((value) => value + 1); }
    }
  }

  useEffect(() => {
    void load(filters);
    // «Назад» / «Вперёд» внутри раздела: отбор — из адреса.
    const listener = () => {
      if (urlParam("section") !== "registry") return;  // ушли в другой раздел — экран закрывается
      const next = filtersFromUrl();
      if (sameFilters(next, applied.current)) return;   // тот же отбор (повторный щелчок по разделу) — список не трогаем
      // Отбор из адреса — и в память вкладки: иначе снятый отбор (раздел из меню = адрес без отбора) вернётся по F5.
      saveFilters(next);
      setFilters(next); void load(next);
    };
    window.addEventListener("popstate", listener);
    return () => window.removeEventListener("popstate", listener);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  function apply(patch: Partial<RegistryFilters>) {
    const next = { ...filters, ...patch };
    if (patch.cancelled === false && next.status === CANCELLED_STATUS) next.status = "";
    saveFilters(next);
    setFilters(next);
    void load(next);
  }

  const counts = page?.counts;
  const statuses: RegistryStatus[] = filters.cancelled ? [...REGISTRY_STATUSES, CANCELLED_STATUS] : [...REGISTRY_STATUSES];
  const all = counts ? statuses.reduce((sum, status) => sum + (counts[status] ?? 0), 0) : 0;
  const today = new Date();
  const monthAgo = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 30);
  const filtered = Boolean(filters.q || filters.project || filters.status || filters.date_from || filters.date_to);
  const period = Boolean(filters.date_from || filters.date_to);
  // Новый ответ точного поиска — новый объект: найденная КБ раскрывается снова, даже если её свернули.
  const found = useMemo(() => (page?.exact && page.groups.length === 1 ? { key: page.groups[0].key } : undefined), [page]);

  return <section className="page registry-page">
    <header className="page-head">
      <h1>Реестр изделий</h1>
      {page && <span className="page-count" title="Изделий и штук склада ГП по отбору">{formatNumber(page.items)}</span>}
      <span className="reg-period">Период: <b>{periodText(filters.date_from, filters.date_to)}</b></span>
    </header>
    {error && <div className="error-banner" role="alert">{error}</div>}
    <div className="seg-tabs reg-statuses" role="tablist" aria-label="Статус изделия">
      <button type="button" role="tab" aria-selected={!filters.status} className={!filters.status ? "on" : undefined} onClick={() => apply({ status: "" })}>
        Все <span className="ship-tab-count">{formatNumber(all)}</span></button>
      {statuses.map((status) => <button key={status} type="button" role="tab" aria-selected={filters.status === status}
        className={filters.status === status ? "on" : undefined} onClick={() => apply({ status })}>
        {status} <span className="ship-tab-count">{formatNumber(counts?.[status] ?? 0)}</span></button>)}
    </div>
    <section className="panel table-panel">
      <DataTable
        label="Реестр изделий по КБ"
        rows={groups}
        columns={groupColumns(setCard, sparseColumns(groups), Boolean(page?.exact))}
        rowKey={(row) => row.key}
        groupBy={(row) => row.project}
        groupLabel={(name) => `Заказ ${name}`}
        groupNote={(_name, rows) => {
          const shipped = rows.reduce((sum, row) => sum + row.counts["Отгружено"], 0);
          // Штуки — те же, что в статусах строк (изделия, архивные номера и штуки склада без номеров).
          const pieces = rows.reduce((sum, row) => sum + Object.values(row.counts).reduce((total, value) => total + value, 0), 0);
          return <span className="muted"> КБ · {formatNumber(pieces)} шт{shipped > 0 && ` · отгружено ${formatNumber(shipped)}`}</span>;
        }}
        collapsibleGroups
        renderDetail={(row) => <KbItems group={row} loadKb={loadKb} openItem={setItem} openCard={() => setCard(row)} />}
        // Точный заводской номер — единственная КБ раскрыта сразу: статус найденного изделия виден без клика.
        openRow={found}
        storageKey="production-registry-groups"
        exportName="Реестр изделий по КБ"
        emptyText={loading ? "Загрузка…" : page && !page.total && !filtered
          ? "Изделий пока нет — они появляются при запуске задания" : "По отбору изделий нет — измените поиск, проект, статус или период"}
        onSearch={(q) => apply({ q: q.trim() })}
        searchedQuery={filters.q}
        initialQuery={filters.q}
        searchLabel="Поиск"
        searchPlaceholder="Заводской №, заказ, КБ, задание"
        countText={(shown) => page ? shownGroupsText(shown, page.total) : ""}
        phoneCards={false}
        toolbar={<div className="reg-toolbar">
          <select aria-label="Проект" value={filters.project} disabled={loading} onChange={(event) => apply({ project: event.target.value })}>
            <option value="">Проект: все</option>
            {(page?.projects ?? []).map((project) => <option key={project} value={project}>{project}</option>)}
          </select>
          <label className="reg-date">с <input type="date" aria-label="Период с" value={filters.date_from} max={filters.date_to || undefined}
            onChange={(event) => apply({ date_from: event.target.value })} /></label>
          <label className="reg-date">по <input type="date" aria-label="Период по" value={filters.date_to} min={filters.date_from || undefined}
            onChange={(event) => apply({ date_to: event.target.value })} /></label>
          <button type="button" className="secondary small" onClick={() => apply({ date_from: isoDay(monthAgo), date_to: isoDay(today) })}>30 дней</button>
          {/* Кнопка стоит всегда (без периода — неактивна): панель не перескакивает на вторую строку после «30 дней». */}
          <button type="button" className="secondary small" disabled={!period} onClick={() => apply({ date_from: "", date_to: "" })}>Всё время</button>
          <label className="reg-check"><input type="checkbox" checked={filters.cancelled} onChange={(event) => apply({ cancelled: event.target.checked })} /> Отменённые задания</label>
        </div>}
      />
      {page && groups.length < page.total && <LoadMore busy={loading} token={groups.length} onMore={() => void load(filters, groups.length)} />}
    </section>
    {card && <KbCardWindow group={card} loadKb={loadKb} close={() => setCard(null)} openItem={setItem} />}
    {item && <QcItemWindow serialId={item} regRow={itemRow.row ? { status: itemRow.row.status, date: itemRow.row.date, grn: itemRow.grn, noQc: itemRow.row.no_qc } : undefined} canQuality={false} instruments={[]} close={() => setItem("")} onChanged={() => void load(filters)} />}
  </section>;
}
