// «Реестр изделий» → «Карточка КБ» (вынесена из ProductionRegistry.tsx без изменения поведения, 21.12.2026): что и как
// мерится (чек-лист ОТК из ЭТК), изделия КБ с колонками её плана, склад готовой продукции. Колонки изделия (номер,
// задание, статус, паспорт, дата) берёт и плоский список «По изделиям» реестра.
import { useEffect, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { failureText } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { formatDay, formatNumber } from "./format";
import { PageWindow } from "./PageWindow";
import { StatusChip } from "./StatusChip";
import type { Tone } from "./statusTone";
import {
  CANCELLED_STATUS, CHECK_NAMES, KB_PAGE,
  type CheckKind, type KbCard, type KbPlan, type KbPlanCheck, type RegistryGoods, type RegistryGroup, type RegistryItem, type RegistryStatus,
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

const statusText = (row: RegistryItem) => row.no_qc ? "Отгружено · без ОТК" : row.status;
const passportText = (row: RegistryItem) => row.passport
  ? `выдан ${formatDay(row.passport.issued_at)}${row.passport.version > 1 ? ` · вер. ${row.passport.version}` : ""}` : "";

/** Общие колонки изделия: номер, задание, статус — у раскрытой строки и у карточки КБ. */
export function itemHead(): DataColumn<RegistryItem>[] {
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

export const passportColumn: DataColumn<RegistryItem> = { key: "passport", title: "Паспорт", value: (row) => row.passport ? row.passport.version : "", exportValue: passportText,
  render: (row) => row.passport
    ? <span className="reg-passport">
      <a className="link-button" href={row.passport.pdf_url} target="_blank" rel="noopener" onClick={stop}>PDF</a>
      {row.passport.public_url && <a className="link-button" href={row.passport.public_url} target="_blank" rel="noopener noreferrer" onClick={stop}>Открыть</a>}
      {row.passport.version > 1 && <span className="muted">вер. {row.passport.version}</span>}
    </span>
    : empty };
export const dateColumn: DataColumn<RegistryItem> = { key: "date", title: "Дата", hint: "Решение ОТК, без него — последний замер, без него — запуск задания",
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
export function KbItemsTable({ card, openItem, compact = false }: { card: KbCard; openItem: OpenItem; compact?: boolean }) {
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
export function KbPager({ card, more }: { card: KbCard; more: KbMore }) {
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
export function GoodsFacts({ goods }: { goods: RegistryGoods | null }) {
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

export const NO_SERIALS_TEXT = "Изделия этой КБ сделаны без заводских номеров";

/** Загрузка страницы карточки КБ: один запрос на КБ, отбор и смещение — его делят раскрытая строка и окно «Карточка». */
export type KbLoader = (group: RegistryGroup, offset?: number) => Promise<KbCard>;

export interface KbMore { busy: boolean; error: string; load: () => void }

/** Первая страница карточки и «Показать ещё»: следующие страницы дописываются к строкам; смена отбора — снова с первой. */
export function useKb(group: RegistryGroup, loadKb: KbLoader) {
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
export const shownText = (card: KbCard) => card.shown < card.items ? `Изделия по отбору: ${formatNumber(card.shown)} из ${formatNumber(card.items)}` : `Все изделия КБ: ${formatNumber(card.items)}`;

/** КБ знает только архивные номера (заданий нет): ОТК по ним не проводился — плана и «Проверено» нет. */
export const archiveOnly = (card: Pick<KbCard, "tasks" | "archive" | "no_serials">) => !card.no_serials && !card.tasks.length && card.archive > 0;
export const ARCHIVE_TEXT = "Номера присвоены в ERP после отгрузки, на изделиях не нанесены; ОТК по ним не проводился";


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
