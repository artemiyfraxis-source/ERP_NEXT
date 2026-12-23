// «Реестр изделий» → «Карточка КБ» (вынесена из ProductionRegistry.tsx 21.12.2026; REG-CARD 21.12.2026 — карточка служит
// изделиям): шапка одной полосой — факты КБ и склад готовой продукции; вкладки «Изделия» (сразу) и «План ОТК»; одна
// прокрутка — окна; поиск и статус карточки ищет сервер по всем изделиям КБ, следующие изделия подгружаются при прокрутке.
// Колонки изделия (номер, задание, статус, паспорт, дата) берёт и плоский список «По изделиям» реестра.
import { useEffect, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { failureText } from "./api";
import { DataTable, tableText, type DataColumn } from "./DataTable";
import { formatDay, formatNumber } from "./format";
import { LoadMore } from "./LoadMore";
import { PageWindow } from "./PageWindow";
import { StatusChip } from "./StatusChip";
import type { Tone } from "./statusTone";
import {
  CANCELLED_STATUS, CHECK_NAMES, EXPORT_CAP, EXPORT_PAGE, REGISTRY_STATUSES, counter, mergeRows, utf16,
  type CheckKind, type KbCard, type KbPlan, type KbPlanCheck, type KbQuery, type RegistryGoods, type RegistryGroup, type RegistryItem, type RegistryStatus,
} from "./productionRegistryApi";
import "./productionRegistry.css";

export const STATUS_TONE: Record<RegistryStatus, Tone> = {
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
/** КСВН — всегда два знака: «1,20» рядом с «1,16», а не «1,2». */
const vswrNum = (value: number | null | undefined) => (value == null ? "" : formatNumber(value, { digits: 2, minDigits: 2 }));
/** Дробное число для Excel — с запятой, без разрядов (Excel читает «1,22» как число). */
const excelNumber = (value: number | null | undefined) => (value == null ? "" : String(value).replace(".", ","));
const stop = (event: MouseEvent) => event.stopPropagation();
const empty = <span className="muted">—</span>;

/** «каждое изделие» / «1 из 10» / «не проверять» — режим КСВН ЭТК. */
export function vswrModeText(plan: KbPlan["vswr"]): string {
  if (!plan) return "";
  return plan.mode === "sample" ? `1 из ${plan.every ?? 50}` : VSWR_MODE[plan.mode];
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

/** «Сдано на ГП · без ОТК» / «Отгружено · без ОТК»: склад взял изделие без решения ОТК — принятым оно не считается. */
const statusText = (row: RegistryItem) => row.no_qc ? `${row.status} · без ОТК` : row.status;
/** ЭТК задания не прочитана: паспорт не выпускается (сервер, `passport_reason`), полный текст — в подсказке и окне изделия. */
const ETK_UNREAD_SHORT = "ждёт: ЭТК не прочитана";
/** Паспорт изделия словами — по состоянию с сервера (одно правило с окном изделия ОТК, здесь не выводится заново). */
export function passportText(row: RegistryItem): string {
  if (row.passport) return `выдан ${formatDay(row.passport.issued_local || row.passport.issued_at)}${row.passport.version > 1 ? ` · вер. ${row.passport.version}` : ""}`;
  if (row.passport_state === "waiting") return row.passport_reason === "ETK_UNREAD" ? ETK_UNREAD_SHORT : "ждёт замера КСВН";
  if (row.passport_state === "ready") return "можно выпустить";
  return "";
}

const taskColumn: DataColumn<RegistryItem> = { key: "task", title: "Задание", value: (row) => row.archive ? "присвоен в ERP" : row.task_number,
  render: (row) => row.archive ? <span className="muted" title="Номер присвоен в ERP после отгрузки, на изделии не нанесён">присвоен в ERP</span> : <span className="reg-task">{row.task_number}</span> };

/** Общие колонки изделия: номер, задание, статус — у карточки КБ и плоского списка «По изделиям». */
export function itemHead(): DataColumn<RegistryItem>[] {
  return [
    { key: "factory_number", title: "Заводской №", value: (row) => row.factory_number ?? "",
      exportValue: (row) => row.factory_number ?? `№ ${row.position} · номер не выдан`,
      render: (row) => row.factory_number ? <b className="reg-fn">{row.factory_number}</b> : <span className="muted">№ {row.position} · номер не выдан</span> },
    taskColumn,
    { key: "status", title: "Статус", value: (row) => row.status, exportValue: statusText, render: (row) => row.no_qc
        ? <span title="Склад ГП взял изделие, решения ОТК по нему в реестре нет — принятым ОТК оно не считается"><StatusChip status={statusText(row)} tone="warning" /></span>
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
      render: (row) => row.vswr?.max_vswr != null ? <span title={row.vswr.max_vswr_mhz != null ? `при ${num(row.vswr.max_vswr_mhz, 0)} МГц, норма замера ≤ ${num(row.vswr.norm)}` : undefined}>{vswrNum(row.vswr.max_vswr)}</span> : empty },
    { key: "verdict", title: "Вердикт КСВН", value: (row) => row.vswr?.verdict_name ?? "",
      render: (row) => row.vswr ? <StatusChip status={row.vswr.verdict_name} tone={VERDICT_TONE[row.vswr.verdict] ?? "neutral"} /> : empty },
    ...(withLoss ? [{ key: "loss", title: loss != null ? `Затухание ≤ ${num(loss, 1)} дБ` : "Затухание, дБ", hint: "Наибольшее затухание последнего замера",
      value: (row: RegistryItem) => row.vswr?.loss_db ?? "", numeric: true, exportValue: (row: RegistryItem) => excelNumber(row.vswr?.loss_db),
      render: (row: RegistryItem) => row.vswr?.loss_db != null
        ? <span className={row.vswr.loss_verdict === "fail" ? "tone-danger" : undefined}>{num(row.vswr.loss_db)}</span> : empty }] : []),
  ];
}

export const passportColumn: DataColumn<RegistryItem> = { key: "passport", title: "Паспорт", hint: "Паспорт выдаётся только по годному замеру КСВН, которого требует ЭТК",
  value: (row) => row.passport ? row.passport.version : passportText(row), exportValue: passportText,
  render: (row) => row.passport
    ? <span className="reg-passport">
      <a className="link-button" href={row.passport.pdf_url} target="_blank" rel="noopener" onClick={stop}>PDF</a>
      {row.passport.public_url && <a className="link-button" href={row.passport.public_url} target="_blank" rel="noopener noreferrer" onClick={stop}>Открыть</a>}
      {row.passport.version > 1 && <span className="muted">вер. {row.passport.version}</span>}
    </span>
    : row.passport_state === "waiting" ? <span className="tone-warn" title={row.vswr_gap || undefined}>{passportText(row)}</span>
      : row.passport_state === "ready" ? <span className="muted" title="ОТК приняло изделие; паспорт печатается из окна изделия">можно выпустить</span>
        : empty };
export const dateColumn: DataColumn<RegistryItem> = { key: "date", title: "Дата", hint: "Решение ОТК, без него — последний замер, без него — запуск задания",
  value: (row) => row.date, exportValue: (row) => formatDay(row.date), render: (row) => <span className="tnum">{formatDay(row.date)}</span> };
const inspectorColumn: DataColumn<RegistryItem> = { key: "inspector", title: "Контролёр", value: (row) => row.qc?.inspector ?? "", render: (row) => row.qc?.inspector || empty };

/** Колонки изделий КБ: общие + проверки плана ОТК её ЭТК (`columns`), КСВН и затухание — только если КСВН в плане. Ревизия
 *  ЭТК — колонкой, только когда у изделий КБ она разная (одна на всех — в шапке, `withEtk`). */
export function itemColumns(kinds: CheckKind[], plan: KbPlan | null, withEtk = true): DataColumn<RegistryItem>[] {
  const [number, task, status] = itemHead();
  const etk: DataColumn<RegistryItem> = { key: "etk", title: "ЭТК", hint: "Ревизия ЭТК, по которой ОТК судит изделие", value: (row) => row.etk_revision ?? "", numeric: true,
    exportValue: (row) => row.etk_revision != null ? `ред. ${row.etk_revision}` : "", render: (row) => row.etk_revision != null ? `ред. ${row.etk_revision}` : empty };
  const checks: DataColumn<RegistryItem>[] = kinds.filter((kind) => kind !== "passport").flatMap((kind): DataColumn<RegistryItem>[] => kind === "vswr"
    ? vswrColumns(plan, true)
    : [{ key: `check-${kind}`, title: CHECK_NAMES[kind], value: (row) => row.checks[kind]?.result ?? "", exportValue: (row) => resultText(row.checks[kind]), render: (row) => resultCell(row.checks[kind]) }]);
  // Склад ГП — у КБ целиком (штуки, не изделия): он один раз в шапке карточки, не колонкой у каждого изделия.
  const tail: DataColumn<RegistryItem>[] = [
    { key: "qc_date", title: "Дата ОТК", value: (row) => row.qc?.decided_at ?? "", exportValue: (row) => formatDay(row.qc?.decided_at),
      render: (row) => row.qc?.decided_at ? <span className="tnum">{formatDay(row.qc.decided_at)}</span> : empty },
    inspectorColumn,
    passportColumn,
    { key: "box", title: "Коробка", value: (row) => row.box?.code || row.box?.number || "", render: (row) => row.box ? (row.box.code || row.box.number || "без номера") : empty },
    dateColumn,
  ];
  return [number, task, ...(withEtk ? [etk] : []), status, ...checks, ...tail];
}

/** Номера, присвоенные в ERP после отгрузки: «Заводской №», «Статус», «Дата» — задание («присвоен в ERP») общее для
 *  всех строк и сказано один раз над таблицей. */
export function archiveColumns(): DataColumn<RegistryItem>[] {
  const [number, , status] = itemHead();
  return [number, status, dateColumn];
}

/** Критерий строки плана: пункты ЭТК (`points`, сервер). Коротко — первый пункт одной строкой (все — в подсказке), полный
 *  текст — списком. Текст по «; » не режется: «; » бывает внутри пункта («…по утверждённым критериям; типовую глубину не
 *  применять»). Один и тот же шаг «Контроль» стоит в нескольких операциях ЭТК — в плане он один раз. */
export function criterionPoints(check: KbPlanCheck): string[] {
  const parts = [...new Set((check.points ?? []).map((part) => part.trim()).filter(Boolean))];
  return parts.length ? parts : [check.criterion];
}

function Criterion({ check, full }: { check: KbPlanCheck; full: boolean }) {
  const parts = criterionPoints(check);
  if (full && parts.length > 1) return <ul className="reg-criteria">{parts.map((part, index) => <li key={index}>{part}</li>)}</ul>;
  return <span className={full ? undefined : "reg-cut"} title={full ? undefined : parts.join("\n")}>{parts[0]}</span>;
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

export const NO_SERIALS_TEXT = "Изделия этой КБ сделаны без заводских номеров";

/** Загрузка страницы карточки КБ: один запрос на КБ, отбор карточки (поиск, статус), смещение и размер страницы
 *  (по умолчанию `KB_PAGE`; выгрузка Excel всей выборки читает по `EXPORT_PAGE`). */
export type KbLoader = (group: RegistryGroup, query: KbQuery, offset?: number, limit?: number) => Promise<KbCard>;

export interface KbMore { busy: boolean; error: string; load: () => void }

/** Карточка КБ страницами: первая страница по отбору карточки, следующие дописываются к строкам (подгрузка при прокрутке);
 *  новый отбор — снова с первой, шапка КБ (вся КБ, без отбора) остаётся на месте, пока идёт ответ. */
export function useKb(group: RegistryGroup, loadKb: KbLoader, initial: KbQuery, stamp = 0) {
  const [query, setQuery] = useState<KbQuery>(initial);
  const [card, setCard] = useState<KbCard | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [moreError, setMoreError] = useState("");
  const ticket = useRef(0);
  useEffect(() => {
    const mine = ++ticket.current;
    setError(""); setLoading(true); setBusy(false); setMoreError("");
    loadKb(group, query, 0)
      .then((loaded) => { if (mine === ticket.current) setCard(loaded); })
      .catch((reason) => { if (mine === ticket.current) setError(failureText(reason, "Изделия КБ не загрузились")); })
      .finally(() => { if (mine === ticket.current) setLoading(false); });
    return () => { ticket.current++; };
  }, [group.project, group.item, loadKb, query.q, query.status, stamp]); // eslint-disable-line react-hooks/exhaustive-deps
  function load() {
    if (!card || busy || loading) return;
    const mine = ticket.current;
    setBusy(true); setMoreError("");
    loadKb(group, query, card.rows.length)
      .then((loaded) => { if (mine === ticket.current) setCard((current) => current && ({ ...loaded, rows: [...current.rows, ...loaded.rows] })); })
      .catch((reason) => { if (mine === ticket.current) setMoreError(failureText(reason, "Следующие изделия не загрузились")); })
      .finally(() => { if (mine === ticket.current) setBusy(false); });
  }
  return { card, error, loading, query, setQuery, more: { busy, error: moreError, load } satisfies KbMore };
}

/** «01.11.2026 — 30.11.2026» / «с 01.11.2026» / «по 30.11.2026» / "" — период отбора карточки словами. */
export function scopePeriod(query: Pick<KbQuery, "date_from" | "date_to">): string {
  const from = query.date_from ? formatDay(query.date_from) : "";
  const to = query.date_to ? formatDay(query.date_to) : "";
  if (from && to) return `${from} — ${to}`;
  return from ? `с ${from}` : to ? `по ${to}` : "";
}

/** КБ знает только архивные номера (заданий нет): ОТК по ним не проводился — плана и «Проверено» нет. */
export const archiveOnly = (card: Pick<KbCard, "tasks" | "archive" | "no_serials">) => !card.no_serials && !card.tasks.length && card.archive > 0;
export const ARCHIVE_TEXT = "Номера присвоены в ERP после отгрузки, на изделиях не нанесены; ОТК по ним не проводился";

/** «Показано 200 из 1 150» / «Найдено 3 из 1 150» — один счётчик под изделиями карточки: строки на экране из строк по
 *  отбору сервера (`shown`), отбор — из всей КБ (`items`). */
export function itemsCountText(card: Pick<KbCard, "rows" | "shown" | "items">, filtered: boolean): string {
  const found = filtered ? `Найдено ${counter(card.shown)} из ${counter(card.items)}` : `Изделий ${counter(card.shown)}`;
  return card.rows.length < card.shown ? `${found} · показано ${counter(card.rows.length)}` : found;
}

function Fact({ term, children, title }: { term: string; children: ReactNode; title?: string }) {
  return <div className="reg-fact" title={title}><dt>{term}</dt><dd>{children}</dd></div>;
}

/** Шапка карточки одной полосой: факты КБ (задания, ЭТК, изделия, решение ОТК, паспорта) и склад готовой продукции. «Принято
 *  ОТК» — только решением ОТК (сервер, `accepted_qc`); то, что склад взял без решения ОТК, — отдельно, «Сдано без ОТК». */
export function KbFacts({ card, query = { q: "", status: "" } }: { card: KbCard; query?: KbQuery }) {
  const archived = archiveOnly(card);
  const goods = card.goods;
  const tasks = card.tasks.map((task) => `${task.number}${task.cancelled ? " (отменено)" : ""}`).join(", ");
  const taskTitle = card.tasks.map((task) => `${task.number} · ${formatNumber(task.quantity)} шт${task.cancelled ? " · отменено" : ""}`).join("\n");
  const plan = card.plan;
  const etk = plan ? `ред. ${plan.etk.revision ?? "—"}${plan.etk.current_revision && plan.etk.current_revision !== plan.etk.revision ? ` (выдана ред. ${plan.etk.current_revision})` : ""}` : "";
  const accepted = card.accepted_qc ?? card.passed;
  const withoutQc = card.handed_without_qc ?? card.no_qc;
  return <dl className="reg-facts">
    <div className="reg-facts-group" aria-label="КБ">
      <Fact term="Задания" title={taskTitle || undefined}><span className="reg-facts-tasks">{tasks || empty}</span></Fact>
      {(scopePeriod(query) || query.cancelled) && <Fact term="Отбор списка" title="Период и «Отменённые задания» — отбор списка в момент открытия карточки">
        {[scopePeriod(query) && `Период: ${scopePeriod(query)}`, query.cancelled && "с отменёнными"].filter(Boolean).join(" · ")}</Fact>}
      {card.tasks.length > 0 && <Fact term="Штук по заданиям"><span className="tnum">{counter(card.quantity)}</span></Fact>}
      {!card.no_serials && !archived && <Fact term="ЭТК">{etk || noPlanText(card)}</Fact>}
      {card.no_serials ? <Fact term="Изделий">без номеров</Fact> : <Fact term="Изделий"><span className="tnum">{counter(card.items)}</span></Fact>}
      {card.archive > 0 && <Fact term="Архивных №" title={ARCHIVE_TEXT}><span className="tnum">{counter(card.archive)}</span></Fact>}
      {!card.no_serials && !archived && <>
        <Fact term="Принято ОТК" title="Решением ОТК: попытка «Годен» или приёмка коробкой ОТК"><span className="tnum">{counter(accepted)}</span></Fact>
        <Fact term="Сдано без ОТК" title="Склад ГП взял изделия без решения ОТК — принятыми ОТК они не считаются">
          <span className={withoutQc ? "tnum tone-warn" : "tnum"}>{counter(withoutQc)}</span></Fact>
        {(card.awaiting_vswr ?? 0) > 0 && <Fact term="Ждут замера КСВН" title="ОТК приняло, но годного замера КСВН, которого требует ЭТК, нет: паспорта нет">
          <span className="tnum tone-warn">{counter(card.awaiting_vswr ?? 0)}</span></Fact>}
        {(card.etk_unread ?? 0) > 0 && <Fact term="ЭТК не прочитана" title="ЭТК заданий не прочитана: новых паспортов нет, ОТК не принимает (брак записывается); откройте техкарту задания">
          <span className="tnum tone-warn">{counter(card.etk_unread ?? 0)}</span>
          {card.etk_unread_kinds?.length ? <small className="muted"> {card.etk_unread_kinds.join(", ")}</small> : null}</Fact>}
        <Fact term="Паспортов"><span className="tnum">{counter(card.passports)}</span></Fact>
      </>}
    </div>
    <GoodsFacts goods={goods} />
  </dl>;
}

/** Склад ГП по КБ в той же полосе: ГРН, заказано, принято, упаковано, отгружено (штуки КБ), последняя отгрузка, состояние. */
export function GoodsFacts({ goods }: { goods: RegistryGoods | null }) {
  return <div className="reg-facts-group" aria-label="Склад готовой продукции">
    <span className="reg-facts-title">Склад ГП</span>
    {goods ? <>
      <Fact term="ГРН"><span className="tnum">{goods.grn || "—"}</span></Fact>
      <Fact term="Заказано"><span className="tnum">{counter(goods.ordered)}</span></Fact>
      <Fact term="Принято складом"><span className="tnum">{counter(goods.accepted)}</span></Fact>
      <Fact term="Упаковано"><span className="tnum">{counter(goods.packed)}</span></Fact>
      <Fact term="Отгружено"><span className="tnum">{counter(goods.sent)}</span></Fact>
      {goods.sent > 0 && <Fact term="Последняя отгрузка" title={goods.shipped_at ? undefined : "Даты отгрузки в журнале склада нет"}>
        {goods.shipped_at ? <span className="tnum">{formatDay(goods.shipped_at)}</span> : empty}</Fact>}
      <Fact term="Состояние">{goods.state}</Fact>
    </> : <span className="muted">эту КБ не вёл</span>}
  </div>;
}

/** Вкладки статуса изделий карточки: штуки — по всей КБ (шапка), пустые статусы не показываются. */
function StatusTabs({ card, value, pick }: { card: KbCard; value: KbQuery["status"]; pick: (status: KbQuery["status"]) => void }) {
  const names = ([...REGISTRY_STATUSES, CANCELLED_STATUS] as RegistryStatus[]).filter((status) => (card.counts[status] ?? 0) > 0 || status === value);
  const all = Object.values(card.counts).reduce((sum, value) => sum + value, 0);
  return <div className="seg-tabs reg-card-statuses" role="tablist" aria-label="Статус изделия КБ">
    <button type="button" role="tab" aria-selected={!value} className={!value ? "on" : undefined} onClick={() => pick("")}>
      Все <span className="ship-tab-count">{counter(all)}</span></button>
    {names.map((status) => <button key={status} type="button" role="tab" aria-selected={value === status}
      className={value === status ? "on" : undefined} onClick={() => pick(status)}>
      {status} <span className="ship-tab-count">{counter(card.counts[status] ?? 0)}</span></button>)}
  </div>;
}

/** Колонки изделий карточки: архивная КБ — номер, статус, дата; иначе — по плану ОТК (ЭТК — только при разных ревизиях). */
function cardColumns(card: KbCard, rows: RegistryItem[] = card.rows): DataColumn<RegistryItem>[] {
  if (archiveOnly(card)) return archiveColumns();
  const revisions = new Set(rows.map((row) => row.etk_revision).filter((value) => value != null));
  return itemColumns(card.columns, card.plan, revisions.size > 1);
}

/** Имя файла Excel карточки: КБ, период отбора, «(отбор)» — когда поиск или статус сузили КБ. */
export function excelName(card: Pick<KbCard, "project" | "item">, query: KbQuery): string {
  const period = scopePeriod(query);
  return `Реестр изделий ${card.project} ${card.item}${period ? ` ${period.replace(/ — /, "–")}` : ""}${query.q || query.status ? " (отбор)" : ""}.xls`;
}

/** Excel карточки — вся текущая выборка КБ (поиск, статус, период), а не загруженные 200: страницами того же запроса по
 *  `EXPORT_PAGE`, ход на кнопке, отмена; больше `EXPORT_CAP` строк не выгружается — сказать, а не выгрузить часть. */
export function useKbExport(group: RegistryGroup, loadKb: KbLoader, query: KbQuery) {
  const [exporting, setExporting] = useState<{ done: number; total: number } | null>(null);
  const [note, setNote] = useState("");
  const ticket = useRef(0);
  async function run(card: KbCard) {
    const mine = ++ticket.current;
    setNote("");
    if (card.shown > EXPORT_CAP) {
      setNote(`В выборке ${counter(card.shown)} изделий — Excel выгружает не больше ${counter(EXPORT_CAP)}: сузьте отбор (поиск, статус)`);
      return;
    }
    setExporting({ done: 0, total: card.shown });
    try {
      let rows: RegistryItem[] = [];
      let total = card.shown;
      let first: number | null = null;
      while (rows.length < total) {
        const page = await loadKb(group, query, rows.length, EXPORT_PAGE);
        if (mine !== ticket.current) return;
        first ??= page.shown;
        if (page.shown !== first) {   // изделия КБ менялись между страницами — неполный файл не отдаём
          setNote("Данные менялись во время выгрузки — повторите");
          return;
        }
        total = page.shown;
        if (total > EXPORT_CAP) {
          setNote(`В выборке ${counter(total)} изделий — Excel выгружает не больше ${counter(EXPORT_CAP)}: сузьте отбор (поиск, статус)`);
          return;
        }
        const before = rows.length;
        rows = mergeRows(rows, page.rows);
        setExporting({ done: rows.length, total });
        if (rows.length === before) break;   // сервер больше не отдаёт — выгружаем то, что есть
      }
      const blob = new Blob([utf16(tableText(rows, cardColumns(card, rows)))], { type: "text/tab-separated-values" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = excelName(card, query);
      link.click();
      URL.revokeObjectURL(url);
    } catch (reason) {
      if (mine === ticket.current) setNote(failureText(reason, "Excel не выгрузился"));
    } finally {
      if (mine === ticket.current) setExporting(null);
    }
  }
  function cancel() {
    ticket.current++;
    setExporting(null);
  }
  return { exporting, note, run, cancel };
}

/** Вкладка «Изделия»: поиск и статус — запросом к серверу по всем изделиям КБ; следующие изделия — при прокрутке окна. */
function KbItems({ card, loading, query, setQuery, more, openItem, excel }: {
  card: KbCard; loading: boolean; query: KbQuery; setQuery: (query: KbQuery) => void; more: KbMore; openItem: OpenItem;
  excel: ReturnType<typeof useKbExport>;
}) {
  const archived = archiveOnly(card);
  const rows = loading ? [] : card.rows;
  const filtered = Boolean(query.q || query.status || query.date_from || query.date_to);
  const excelButton = excel.exporting
    ? <button type="button" className="secondary small" onClick={excel.cancel} title="Остановить выгрузку">
      Excel: {counter(excel.exporting.done)} из {counter(excel.exporting.total)} · Отменить</button>
    : <button type="button" className="secondary small" disabled={loading || !card.shown} onClick={() => void excel.run(card)}
      title="Вся выборка КБ (поиск, статус), не только показанные строки">Excel</button>;
  return <>
    {excel.note && <div className="warning-inline" role="status">{excel.note}</div>}
    <DataTable label={`Изделия КБ ${card.item}`} rows={rows}
      columns={cardColumns(card)}
      rowKey={(row) => row.serial_id}
      storageKey={`production-registry-items-${archived ? "archive" : card.columns.join("-")}`}
      compactBelow={0} renderAll loading={loading}
      onSearch={(q) => setQuery({ ...query, q })} searchedQuery={query.q} initialQuery={query.q} searchMaxLength={200}
      searchLabel="Поиск изделий КБ" searchPlaceholder="Заводской № или его часть, задание"
      toolbar={<>{!archived && <StatusTabs card={card} value={query.status} pick={(status) => setQuery({ ...query, status })} />}{excelButton}</>}
      countText={() => itemsCountText(loading ? { ...card, rows: [] } : card, filtered)}
      onRowClick={(row) => { if (!row.archive) openItem(row.serial_id, row, row.goods?.grn || card.goods?.grn || ""); }}
      rowClassName={(row) => row.archive ? "reg-archive" : ""}
      rowTitle={(row) => row.archive ? "" : `Карточка ОТК изделия ${row.factory_number ?? `№ ${row.position}`}`}
      phoneCards={false} emptyText={filtered ? "По отбору изделий КБ нет — сбросьте поиск или статус" : "У КБ нет изделий"} />
    {more.error && <div className="error-banner" role="alert">{more.error}</div>}
    {!loading && card.rows.length < card.shown && !more.error && <LoadMore busy={more.busy} token={card.rows.length} onMore={more.load} />}
  </>;
}

/** Вкладка «План ОТК»: строка на вид проверки — критерий коротко (первый пункт ЭТК, все пункты — по «Полный текст ЭТК»),
 *  основание, чем, методика; режим и норма КСВН, затухание; средства измерений. */
function KbPlanTab({ card }: { card: KbCard }) {
  const [full, setFull] = useState(false);
  const plan = card.plan;
  return <div className="reg-plan-tab">
    {card.plan_error && <div className="warning-inline" role="status">{card.plan_error}</div>}
    {!plan ? <p className="empty">{noPlanText(card)}</p> : <>
      <div className="reg-plan-bar">
        <span className="muted">План ОТК задания {plan.task_number} · ЭТК ред. {plan.etk.revision ?? "—"}</span>
        <div className="seg-tabs reg-plan-mode" role="group" aria-label="Текст критериев">
          <button type="button" aria-pressed={!full} className={!full ? "on" : undefined} onClick={() => setFull(false)}>Коротко</button>
          <button type="button" aria-pressed={full} className={full ? "on" : undefined} onClick={() => setFull(true)}>Полный текст ЭТК</button>
        </div>
      </div>
      <div className="table-wrap"><table className={full ? "grid reg-plan full" : "grid reg-plan"}>
        <thead><tr><th scope="col">Проверка</th><th scope="col" className="num">Пунктов</th><th scope="col">Критерий ЭТК</th><th scope="col">Основание</th><th scope="col">Чем</th><th scope="col">Методика</th></tr></thead>
        <tbody>{plan.checks.map((check) => <tr key={check.kind} className={check.required ? undefined : "muted"}>
          <td><b>{check.title}</b>{!check.required && <span className="muted"> · не обязательно</span>}</td>
          <td className="num tnum">{criterionPoints(check).length}</td>
          <td className="reg-plan-text"><Criterion check={check} full={full} /></td>
          <td className="reg-plan-text"><span className={full ? undefined : "reg-cut"} title={full ? undefined : check.source}>{check.source || empty}</span></td>
          <td className="reg-plan-text"><span className={full ? undefined : "reg-cut"} title={full ? undefined : check.tools}>{check.tools || empty}</span></td>
          <td className="reg-plan-docs">{methodDocs(check).map((doc, index) => <span key={doc}>{index > 0 && ", "}<a className="link-button" href={`?section=quality&tab=methods&doc=${doc}`} target="_blank" rel="noopener">{DOC_NAME[doc]}</a></span>)}</td>
        </tr>)}</tbody>
      </table></div>
      {plan.vswr && <dl className="reg-facts reg-plan-vswr">
        <div className="reg-facts-group">
          <Fact term="КСВН"><span className="reg-nowrap">{vswrPlanText(plan.vswr)}</span></Fact>
          {plan.vswr.norm != null && <Fact term="Основание нормы">{normSource(plan.vswr)}</Fact>}
          <Fact term="Затухание">{plan.vswr.loss_norm_db != null ? `≤ ${num(plan.vswr.loss_norm_db, 1)} дБ` : `норма не задана${plan.vswr.loss_reason ? ` (${plan.vswr.loss_reason})` : ""}`}</Fact>
        </div>
      </dl>}
      {(plan.instruments.length > 0 || plan.missing_instruments.length > 0) && <p className="reg-card-tools">
        <b>Средства измерений:</b> {plan.instruments.map((entry) => `${entry.number} ${entry.name} (${entry.purpose})`).join("; ") || "—"}
        {plan.missing_instruments.length > 0 && <span className="tone-warn"> · нет действующих: {plan.missing_instruments.map((entry) => `${entry.tool} (${entry.purpose})`).join("; ")}</span>}
      </p>}
    </>}
  </div>;
}

type Tab = "items" | "plan";

/** Карточка КБ: шапка (факты КБ и склад ГП), вкладки «Изделия» и «План ОТК»; одна прокрутка — окна (шапка таблицы
 *  изделий липнет к верху окна). */
export function KbCardWindow({ group, loadKb, close, openItem, initial = { q: "", status: "" }, stamp = 0 }: {
  group: RegistryGroup; loadKb: KbLoader; close: () => void; openItem: OpenItem;
  /** Снимок отбора списка в момент открытия: поиск и статус — в поле и вкладках карточки (их можно сбросить), период и
   *  «Отменённые задания» — в шапке; без них (открыли не из отобранного списка) — вся КБ без отменённых. */
  initial?: KbQuery;
  /** Меняется — карточка перечитывается с первой страницы (закрыли окно изделия). */
  stamp?: number;
}) {
  const { card, error, loading, query, setQuery, more } = useKb(group, loadKb, initial, stamp);
  const excel = useKbExport(group, loadKb, query);
  const [tab, setTab] = useState<Tab>("items");
  const archived = card ? archiveOnly(card) : false;
  return <PageWindow label={`КБ ${group.item} · ${group.project}`} size="table" dismissable close={close}>
    <section className="panel reg-card">
      <div className="reg-card-head">
        <h2 title={group.name || undefined}>{group.project} · {group.item}{group.name && <span className="muted"> · {group.name}</span>}</h2>
        <button type="button" className="secondary" onClick={close}>Закрыть</button>
      </div>
      {error && <div className="error-banner" role="alert">{error}</div>}
      {!error && !card && <p className="empty">Загрузка…</p>}
      {card && <>
        <KbFacts card={card} query={query} />
        {card.no_serials ? <p className="empty">{NO_SERIALS_TEXT}: склад принял и отгрузил её по штукам, заданий и ОТК по номерам в ERP нет.</p> : <>
          {archived ? <p className="reg-card-note">{ARCHIVE_TEXT}.</p> : <div className="reg-card-tabs">
            <div className="seg-tabs" role="tablist" aria-label="Карточка КБ">
              <button type="button" role="tab" aria-selected={tab === "items"} className={tab === "items" ? "on" : undefined} onClick={() => setTab("items")}>
                Изделия <span className="ship-tab-count">{counter(card.items)}</span></button>
              <button type="button" role="tab" aria-selected={tab === "plan"} className={tab === "plan" ? "on" : undefined} onClick={() => setTab("plan")}>
                План ОТК {card.plan ? <span className="ship-tab-count">{card.plan.checks.length}</span> : <span className="ship-tab-count is-zero">нет</span>}</button>
            </div>
          </div>}
          {tab === "plan" && !archived ? <KbPlanTab card={card} />
            : <KbItems card={card} loading={loading} query={query} setQuery={setQuery} more={more} openItem={openItem} excel={excel} />}
        </>}
      </>}
    </section>
  </PageWindow>;
}
