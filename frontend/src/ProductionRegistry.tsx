// «Производство» → «Реестр изделий» (владелец 02.12.2026: «где хранилище всех сборок с их заводскими номерами — не вижу»;
// v2 после просмотра на сервере). Группы «заказ → КБ», свежие первыми: строка на КБ — наименование, количество,
// изделия по статусам, проверено и принято, паспорта, чем контролировали, период.
// v3 (21.12.2026, REG-LIST): один уровень — строка не раскрывается во вторую таблицу (владелец 17.11: «без раскрытия
// строк»): щелчок по строке открывает «Карточку КБ» (`RegistryKbCard.tsx`), точный заводской номер в поиске — окно
// изделия, вид «По изделиям» — плоский список изделий для поиска по части номера. Колонки, пустые на загруженной
// странице, места не занимают. Изделия отменённых заданий скрыты, пока не включить «Отменённые задания». Только чтение.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { api, failureText } from "./api";
import { DataTable, tableText, type DataColumn } from "./DataTable";
import { formatDay, formatDayMonth, formatNumber } from "./format";
import { LoadMore } from "./LoadMore";
import { setUrlParam, urlParam } from "./navigation";
import { QcItemWindow } from "./QcItemWindow";
import type { Tone } from "./statusTone";
import {
  CANCELLED_STATUS, CHECK_NAMES, EXPORT_CAP, EXPORT_PAGE, KB_PAGE, REGISTRY_STATUSES, counter, mergeRows, registryApi, registryQuery, utf16,
  type KbCard, type RegistryFilters, type RegistryGroup, type RegistryItem, type RegistryPage, type RegistryStatus,
} from "./productionRegistryApi";
import { KbCardWindow, dateColumn, itemHead, passportColumn, type KbLoader, type OpenItem } from "./RegistryKbCard";
import type { KbQuery } from "./productionRegistryApi";
import "./productionRegistry.css";

const empty = <span className="muted">—</span>;

/** Счётчики экрана — общие с карточкой КБ (`productionRegistryApi.ts`). */
export { counter };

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

function isoDay(date: Date): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

const count = (value: number, tone?: Tone) => value ? <span className={tone ? `tone-${tone === "success" ? "ok" : tone}` : undefined}>{formatNumber(value)}</span> : <span className="muted">0</span>;
/** Изделий заданий группы без архивных номеров (ОТК не проходили) и без изделий отменённых заданий: «Проверено N из …». */
const taskItems = (row: RegistryGroup) => row.items - row.archive - (row.counts[CANCELLED_STATUS] ?? 0);
/** «Проверено» и «Паспорта» имеют смысл только у изделий живых заданий: у КБ без номеров, одного архива и отменённой — «—». */
const noTaskItems = (row: RegistryGroup) => row.no_serials || row.cancelled || taskItems(row) <= 0;

/** Редкие колонки списка КБ: есть только когда на загруженной странице есть что показать (пустые места не занимают). */
export interface ShownColumns {
  work: boolean; accepted: boolean; goods: boolean; shipped: boolean; scrap: boolean; rework: boolean; cancelled: boolean;
  unaccounted: boolean; noQc: boolean; measured: boolean; passports: boolean;
}
const ALL_COLUMNS: ShownColumns = { work: true, accepted: true, goods: true, shipped: true, scrap: true, rework: true, cancelled: true,
  unaccounted: true, noQc: true, measured: true, passports: true };

export function sparseColumns(groups: RegistryGroup[], cancelledShown = false): ShownColumns {
  const any = (test: (row: RegistryGroup) => boolean) => groups.some(test);
  const counted = (status: RegistryStatus) => any((row) => (row.counts[status] ?? 0) > 0);
  return {
    work: counted("В работе"), accepted: counted("Принято ОТК"), goods: counted("Сдано на ГП"), shipped: counted("Отгружено"),
    scrap: counted("Брак"), rework: counted("На доработке"), cancelled: cancelledShown && counted(CANCELLED_STATUS),
    unaccounted: any((row) => (row.unaccounted ?? 0) > 0), noQc: any((row) => row.no_qc > 0),
    measured: any((row) => !noTaskItems(row) && row.measured > 0), passports: any((row) => !noTaskItems(row) && row.passports > 0),
  };
}

/** Обозначение в наименовании («ЛКФТ.301.07.02500.18.201.00», «ЖДТ.413.00.00»): слово с цифрами через точки. */
const DESIGNATION = /(^|\s)([A-Za-zА-ЯЁа-яё]{2,}[\w-]*(?:\.[\w-]*\d[\w-]*){2,})(?=\s|,|$)/u;

/** «Кабельная сборка ЛКФТ.301…» → обозначение и остальное наименование; без обозначения — null. */
export function splitDesignation(name: string): { designation: string; rest: string } | null {
  const found = DESIGNATION.exec(name);
  if (!found) return null;
  const start = found.index + found[1].length;
  const rest = `${name.slice(0, start)}${name.slice(start + found[2].length)}`.replace(/\s+/g, " ").replace(/^[\s,]+|[\s,]+$/g, "");
  return { designation: found[2], rest };
}

let measureCanvas: HTMLCanvasElement | null = null;
/** Ширина текста шрифтом ячейки (canvas, без перерисовки строки); без canvas (тесты) — «входит». */
function textWidth(text: string, element: HTMLElement): number {
  measureCanvas ??= document.createElement("canvas");
  const context = measureCanvas.getContext?.("2d");
  if (!context) return 0;
  context.font = window.getComputedStyle(element).font;
  return context.measureText(text).width;
}

/** «Изделие» одной строкой: входит — как записано; не входит — сначала обозначение (оно отличает строки), за ним
 *  наименование с многоточием; полный текст — в подсказке. */
export function NameCell({ name }: { name: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  const parts = useMemo(() => splitDesignation(name), [name]);
  const [swap, setSwap] = useState(false);
  useLayoutEffect(() => {
    const element = ref.current;
    if (!element || !parts) return;
    const check = () => setSwap(textWidth(name, element) > element.clientWidth + 0.5);
    check();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(check);
    observer.observe(element);
    return () => observer.disconnect();
  }, [name, parts]);
  if (!name) return empty;
  return <span ref={ref} className="reg-name" title={name}>
    {swap && parts ? <><span className="reg-designation">{parts.designation}</span> {parts.rest}</> : name}</span>;
}

/** Редкая колонка, раз показанная, до конца сеанса экрана не пропадает (следующие страницы и отборы колонки только
 *  добавляют — таблица не «прыгает»); «Отменено» — пока включены «Отменённые задания». */
export function stickyColumns(before: ShownColumns | null, now: ShownColumns, cancelledShown: boolean): ShownColumns {
  if (!before) return now;
  const merged = Object.fromEntries(Object.entries(now).map(([key, on]) => [key, on || before[key as keyof ShownColumns]])) as unknown as ShownColumns;
  return { ...merged, cancelled: cancelledShown && merged.cancelled };
}

type Column = DataColumn<RegistryGroup>;
const statusColumn = (key: string, title: string, status: RegistryStatus, tone?: Tone, hint?: string): Column =>
  ({ key, title, hint, value: (row) => row.counts[status] ?? 0, numeric: true, render: (row) => count(row.counts[status] ?? 0, tone) });

/** Колонки списка КБ — одно значение в ячейке; `exact` — поиск нашёл точный заводской номер: «Кол-во» — «1 из 1200». */
export function groupColumns(show: ShownColumns = ALL_COLUMNS, exact = false): Column[] {
  const when = (on: boolean, column: Column) => (on ? [column] : []);
  return [
    // Заказ — заголовок группы на экране; в Excel — своя колонка, иначе выгрузка теряет, чья это КБ.
    { key: "project", title: "Заказ", value: (row) => row.project, hidden: true, export: true },
    { key: "item", title: "КБ", value: (row) => row.item, render: (row) => <><b className="reg-fn">{row.item}</b>
      {row.no_serials && <span className="reg-tag" title="Склад принял и отгрузил КБ по штукам, заводских номеров нет">без номеров</span>}
      {/* Архив — признак КБ (число — в подсказке и в Excel): отдельная колонка не вмещала список в 16". */}
      {row.archive > 0 && <span className="reg-tag" title={`Архивные номера (${formatNumber(row.archive)}): присвоены в ERP после отгрузки, на изделиях не нанесены`}>архив</span>}</> },
    { key: "name", title: "Изделие", value: (row) => row.name, grow: true, minWidth: 180, maxWidth: 520, render: (row) => <NameCell name={row.name} /> },
    // Задания — в карточке КБ; колонкой — по «Колонки» (в Excel всегда): иначе список не входит в 16".
    { key: "tasks", title: "Задания", hidden: true, export: true, value: (row) => row.tasks.map((task) => task.number).join(", "),
      render: (row) => row.tasks.length ? <span className="reg-task">{row.tasks.map((task) => task.number).join(", ")}</span> : empty },
    // Сколько изделий и штук КБ под отбором (точный номер — одно) — в Excel своей колонкой, «Кол-во» остаётся числом.
    { key: "found", title: "Найдено", hint: "Изделий и штук КБ под отбором", value: (row) => row.no_serials ? Object.values(row.counts).reduce((sum, value) => sum + value, 0) : row.items + row.unnumbered,
      numeric: true, hidden: true, export: true },
    { key: "quantity", title: "Кол-во", hint: exact ? "Найдено изделий из штук по заданиям КБ" : "Штук по заданиям КБ (без отменённых)",
      value: (row) => row.quantity, numeric: true,
      render: (row) => exact ? <span className="tnum">{formatNumber(row.items + row.unnumbered)} <span className="muted">из {formatNumber(row.quantity)}</span></span> : formatNumber(row.quantity) },
    ...when(show.work, statusColumn("work", "В работе", "В работе")),
    ...when(show.accepted, statusColumn("accepted", "Принято ОТК", "Принято ОТК", "success")),
    ...when(show.goods, statusColumn("goods", "Сдано на ГП", "Сдано на ГП", "info", "Штук принято складом готовой продукции и ещё не отгружено")),
    ...when(show.shipped, statusColumn("shipped", "Отгружено", "Отгружено", "success", "Штук отгружено со склада готовой продукции")),
    ...when(show.scrap, statusColumn("scrap", "Брак", "Брак", "danger")),
    ...when(show.rework, statusColumn("rework", "Доработка", "На доработке", "warning")),
    ...when(show.cancelled, statusColumn("cancelled", "Отменено", CANCELLED_STATUS, undefined, "Изделий отменённых заданий")),
    ...when(show.unaccounted, { key: "unaccounted", title: "Не учтено", hint: "Заказано, но нет ни в одном статусе: не сделано, не сдано и не отгружено",
      value: (row) => row.unaccounted ?? "", numeric: true, render: (row) => row.unaccounted == null ? empty : count(row.unaccounted, "warning") }),
    // Штуки склада ГП сверх изделий КБ (приняты сверх тиража или сделаны до номеров): они в статусах, номеров у них нет. Редкость
    // — по «Колонки», в Excel всегда: на 16" список с ней не входил без прокрутки вбок.
    { key: "unnumbered", title: "Без №", hint: "Штук склада ГП сверх изделий КБ, без заводских номеров (они в статусах)",
      value: (row) => row.no_serials ? 0 : row.unnumbered, numeric: true, hidden: true, export: true, render: (row) => count(row.no_serials ? 0 : row.unnumbered) },
    // Ключ новый: прежняя скрытая колонка Excel «no_qc» лежит в сохранённых «скрытых» у пользователей — под ней колонка
    // осталась бы скрытой навсегда; новая колонка показывается по своему умолчанию (DataTable `known`).
    ...when(show.noQc, { key: "without_qc", title: "Без ОТК", hint: "Сдано или отгружено без решения ОТК в реестре", value: (row) => row.no_qc, numeric: true,
      render: (row) => count(row.no_qc, "warning") }),
    { key: "archive", title: "Архив", hint: "Архивные номера: присвоены в ERP после отгрузки, на изделиях не нанесены",
      value: (row) => row.archive, numeric: true, hidden: true, export: true, render: (row) => count(row.archive) },
    ...when(show.measured, { key: "measured", title: "Проверено", hint: "Изделий заданий с замером КСВН или записанной проверкой ОТК — из изделий живых заданий группы (архивные номера ОТК не проходили)",
      value: (row) => noTaskItems(row) ? -1 : row.measured, numeric: true,
      exportValue: (row) => noTaskItems(row) ? "" : `${row.measured} из ${taskItems(row)}`,
      render: (row) => noTaskItems(row) ? empty : <span>{formatNumber(row.measured)} <span className="muted">из {formatNumber(taskItems(row))}</span></span> }),
    ...when(show.passports, { key: "passports", title: "Паспорта", value: (row) => noTaskItems(row) ? -1 : row.passports, numeric: true,
      exportValue: (row) => noTaskItems(row) ? "" : row.passports, render: (row) => noTaskItems(row) ? empty : count(row.passports) }),
    // Чем проверяли — по «Колонки» и в Excel: план и результаты по видам — в карточке КБ; колонкой список не входил в 16".
    // Колонка есть всегда (скрыта): появись она позже первой отрисовки, таблица показала бы её как новую.
    { key: "controls", title: "Контроль", hint: "Чем изделия уже проверяли; план — в карточке КБ", value: (row) => row.controls.map((kind) => CHECK_NAMES[kind]).join(" · "),
      hidden: true, export: true, wrap: true, minWidth: 88, maxWidth: 120, render: (row) => row.controls.length ? row.controls.map((kind) => CHECK_NAMES[kind]).join(" · ") : empty },
    { key: "period", title: "Период", value: (row) => row.date_to, exportValue: (row) => row.date_to ? span(row.date_from, row.date_to) : "",
      render: (row) => row.date_to ? <span className="tnum reg-period-cell">{span(row.date_from, row.date_to)}</span> : empty },
  ];
}

/** Шапка заказа — что она считает. Для каждой КБ без отбора (статус, период, поиск) сервер держит тождество
 *    заказано = в статусах (без отменённых) − сверх заказа + не учтено,
 *  где «в статусах» — штуки всех статусов, кроме «Задание отменено» (отменённые — не заказ: `quantity` их не считает),
 *  «не учтено» = max(заказано − в статусах, 0) (`unaccounted`), «сверх заказа» = max(в статусах − заказано, 0) — его
 *  сервер обрезает нулём, экран показывает. Отменённые — отдельно («отменено N»), когда включены. Под отбором статуса
 *  «не учтено» не считается: шапка говорит «отбор по статусу». */
export function orderNote(rows: RegistryGroup[], { cancelledShown = false, status = "" }: { cancelledShown?: boolean; status?: string } = {}): string {
  const sum = (value: (row: RegistryGroup) => number) => rows.reduce((total, row) => total + value(row), 0);
  const inStatuses = (row: RegistryGroup) => Object.entries(row.counts)
    .reduce((total, [name, value]) => total + (name === CANCELLED_STATUS ? 0 : value), 0);
  const pieces = sum(inStatuses);
  const shipped = sum((row) => row.counts["Отгружено"]);
  const cancelled = sum((row) => row.counts[CANCELLED_STATUS] ?? 0);
  // «Не учтено» и «сверх заказа» — только у КБ с полными счётчиками (сервер дал `unaccounted`, не null).
  const complete = rows.filter((row) => row.unaccounted != null);
  const lost = complete.reduce((total, row) => total + (row.unaccounted ?? 0), 0);
  const excess = complete.reduce((total, row) => total + Math.max(inStatuses(row) - row.quantity, 0), 0);
  return ` КБ · заказано ${formatNumber(sum((row) => row.quantity))} шт · в статусах ${formatNumber(pieces)}${cancelledShown ? " (без отменённых)" : ""}`
    + (shipped ? ` · отгружено ${formatNumber(shipped)}` : "")
    + (status ? " · отбор по статусу" : (lost ? ` · не учтено ${formatNumber(lost)}` : "") + (excess ? ` · сверх заказа +${formatNumber(excess)}` : ""))
    + (cancelledShown && cancelled ? ` · отменено ${formatNumber(cancelled)}` : "");
}

/** Плоский список «По изделиям»: номер, заказ, КБ, изделие, задание, статус, решение ОТК, паспорт, дата. */
export function flatColumns(): DataColumn<RegistryItem>[] {
  const [number, task, status] = itemHead();
  return [
    number,
    { key: "project", title: "Заказ", value: (row) => row.project },
    { key: "item", title: "КБ", value: (row) => row.item },
    { key: "name", title: "Изделие", value: (row) => row.name, grow: true, minWidth: 180, maxWidth: 520, render: (row) => <NameCell name={row.name} /> },
    task,
    status,
    { key: "qc", title: "ОТК", hint: "Решение ОТК по изделию", value: (row) => row.qc?.state_name ?? "", render: (row) => row.qc?.state_name || empty },
    passportColumn,
    dateColumn,
  ];
}

/** Страница плоского списка «По изделиям» (`/api/production/registry/items`): строки, всего под отбором, штуки по статусам. */
export interface RegistryItemsPage { rows: RegistryItem[]; total: number; counts: Record<RegistryStatus, number>; offset: number; limit: number; exact?: boolean }
/** Изделий за одну страницу плоского списка. */
export const FLAT_PAGE = 100;
export const registryItems = (filters: RegistryFilters, offset = 0, limit = FLAT_PAGE) =>
  api<RegistryItemsPage>(`/api/production/registry/items?${registryQuery(filters, offset, limit)}`);
/** Excel — вся выборка страницами сервера (общие с карточкой КБ: `productionRegistryApi.ts`). */
export { EXPORT_CAP, EXPORT_PAGE, mergeRows };

interface Flat { rows: RegistryItem[]; total: number; counts?: Record<RegistryStatus, number>; busy: boolean; error: string; loaded: boolean }
const FLAT_START: Flat = { rows: [], total: 0, busy: false, error: "", loaded: false };

const EMPTY_FILTERS: RegistryFilters = { q: "", project: "", status: "", date_from: "", date_to: "", cancelled: false };
/** Отбор в адресе: поиск, проект, период, отменённые и вкладка статуса — F5 и ссылка открывают тот же отбор (SHELL-21). */
const URL_KEYS = { q: "q", project: "project", date_from: "from", date_to: "to", cancelled: "cancelled", status: "status" } as const;
/** Вид списка в адресе: `view=items` — «По изделиям», без него — «По КБ». */
const VIEW_KEY = "view";
type View = "kb" | "items";
/** Последний отбор вкладки браузера: вернулся в реестр из другого раздела (адрес без отбора) — отбор тот же. */
const SAVED_FILTERS = "production-registry-filters";
/** ISO-день, который бывает в календаре («2026-13-45», «2026-02-30» — нет): иначе пусто, запрос с ним не уходит. */
export const isDay = (value: string) => {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return "";
  const [year, month, day] = value.split("-").map(Number);
  const date = new Date(Date.UTC(2000, month - 1, day));
  date.setUTCFullYear(year);
  return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day ? value : "";
};
/** Полная дата, которую можно отбирать: год из четырёх цифр не раньше 2000 (пока год набирается — «0002», «0020» — нет). */
export const fullDay = (value: string) => Boolean(isDay(value)) && Number(value.slice(0, 4)) >= 2000;
const SEARCH_MAX = 200;

/** Период «с» позже «по» — даты меняются местами (ссылка или набор вручную не дают пустого списка молча). */
export function orderedPeriod<T extends Pick<RegistryFilters, "date_from" | "date_to">>(filters: T): T {
  return filters.date_from && filters.date_to && filters.date_from > filters.date_to
    ? { ...filters, date_from: filters.date_to, date_to: filters.date_from } : filters;
}

function filtersFromUrl(): RegistryFilters {
  const cancelled = urlParam(URL_KEYS.cancelled) === "1";
  const status = urlParam(URL_KEYS.status);
  const known = (REGISTRY_STATUSES as readonly string[]).includes(status) || (cancelled && status === CANCELLED_STATUS);
  return orderedPeriod({ q: urlParam(URL_KEYS.q).slice(0, SEARCH_MAX), project: urlParam(URL_KEYS.project), date_from: isDay(urlParam(URL_KEYS.date_from)),
    date_to: isDay(urlParam(URL_KEYS.date_to)), cancelled, status: known ? status as RegistryStatus : "" });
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
  if (Object.values(URL_KEYS).some((key) => urlParam(key))) {
    const fromUrl = filtersFromUrl();
    // Перевёрнутый период из ссылки — в адрес уже исправленным: F5 и «Назад» видят тот же отбор, что на экране.
    if (urlParam(URL_KEYS.date_from) !== fromUrl.date_from) saveFilters(fromUrl);
    return fromUrl;
  }
  try {
    const saved = JSON.parse(window.sessionStorage.getItem(SAVED_FILTERS) ?? "null") as Partial<RegistryFilters> | null;
    if (!saved) return EMPTY_FILTERS;
    const restored: RegistryFilters = orderedPeriod({ ...EMPTY_FILTERS, ...saved, q: String(saved.q ?? "").slice(0, SEARCH_MAX),
      date_from: isDay(String(saved.date_from ?? "")), date_to: isDay(String(saved.date_to ?? "")) });
    if (restored.status === CANCELLED_STATUS && !restored.cancelled) restored.status = "";
    if (restored.status && !(REGISTRY_STATUSES as readonly string[]).includes(restored.status) && restored.status !== CANCELLED_STATUS) restored.status = "";
    saveFilters(restored);
    return restored;
  } catch {
    return EMPTY_FILTERS;
  }
}

/** «Показано 100 КБ из 123»: список приходит с сервера страницами по 100 КБ, догружается прокруткой до низа. */
export const shownGroupsText = (shown: number, total: number) => `Показано ${counter(shown)} КБ из ${counter(total)}`;

/** Дата отбора: запрос — когда дата набрана целиком (год ≥ 2000) и рука остановилась на 400 мс, по Enter или уходу из
 *  поля; очищенное поле — сразу. Набор года по цифре («0002», «0020», «0202») запросов не шлёт (REG-1217-07). */
function DayFilter({ label, text, value, min, max, apply }: { label: string; text: string; value: string; min?: string; max?: string; apply: (day: string) => void }) {
  const [typed, setTyped] = useState(value);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => { setTyped(value); }, [value]);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const commit = (day: string) => {
    window.clearTimeout(timer.current);
    if (day !== value && (day === "" || fullDay(day))) apply(day);
  };
  return <label className="reg-date">{text} <input type="date" aria-label={label} value={typed} min={min} max={max}
    onChange={(event) => {
      const day = event.target.value;
      setTyped(day);
      window.clearTimeout(timer.current);
      if (day === "") commit(day);
      else if (fullDay(day)) timer.current = window.setTimeout(() => commit(day), 400);
    }}
    onBlur={() => commit(typed)}
    onKeyDown={(event: KeyboardEvent<HTMLInputElement>) => { if (event.key === "Enter") commit(typed); }} /></label>;
}

export function ProductionRegistry() {
  const [filters, setFilters] = useState<RegistryFilters>(initialFilters);
  const [view, setViewState] = useState<View>(() => (urlParam(VIEW_KEY) === "items" ? "items" : "kb"));
  const [page, setPage] = useState<RegistryPage | null>(null);
  const [groups, setGroups] = useState<RegistryGroup[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [item, setItemId] = useState("");
  const [itemRow, setItemRow] = useState<{ row?: RegistryItem; grn: string }>({ grn: "" });
  const setItem: OpenItem = (id, row, grn = "") => { setItemId(id); setItemRow({ row, grn: row?.goods?.grn || grn }); };
  const [card, setCard] = useState<RegistryGroup | null>(null);
  // Снимок отбора списка для карточки (поиск, статус, период, отменённые) — в момент открытия.
  const [cardQuery, setCardQuery] = useState<KbQuery>({ q: "", status: "" });
  // Перечитать открытую карточку (закрыли окно изделия: замер или паспорт могли смениться).
  const [cardStamp, setCardStamp] = useState(0);
  const request = useRef(0);
  // Один запрос страницы карточки КБ на КБ и отбор: окно «Карточка» и список «По изделиям» берут его отсюда; новый отбор — заново.
  const kbCache = useRef(new Map<string, Promise<KbCard>>());
  const applied = useRef<RegistryFilters>(EMPTY_FILTERS);
  /** Страницы карточки этой КБ — из кэша вон: состояние паспорта и замера в них могло устареть. */
  function dropKb(group: RegistryGroup) {
    const prefix = JSON.stringify([group.project, group.item]).slice(0, -1) + ",";
    for (const key of [...kbCache.current.keys()]) if (key.startsWith(prefix)) kbCache.current.delete(key);
  }
  /** Карточка КБ открывается всегда свежей (кэш её страниц сброшен) и с отбором списка на этот момент. */
  function openCard(group: RegistryGroup) {
    const now = applied.current;
    dropKb(group);
    setCardQuery({ q: now.q, status: now.status, date_from: now.date_from, date_to: now.date_to, cancelled: now.cancelled });
    setCard(group);
  }
  /** Окно изделия закрыли — открытая карточка КБ перечитывается (замер, решение ОТК или паспорт могли смениться). */
  function closeItem() {
    setItem("");
    if (card) { dropKb(card); setCardStamp((value) => value + 1); }
  }
  // Точный номер открывает окно изделия один раз на набранный номер: смена вкладки статуса с тем же номером окно не повторяет.
  const exactOpened = useRef("");
  const [archiveHit, setArchiveHit] = useState("");
  // Новый отбор списка — новая загрузчик-функция: открытые карточки КБ начинают с первой страницы.
  const [epoch, setEpoch] = useState(0);
  // Отбор карточки — весь в `query` (поиск и статус карточки, период и «Отменённые задания» — снимок списка при открытии):
  // отбор списка в момент запроса не подмешивается. Страницы другого размера (выгрузка Excel всей КБ по 500) в кэш не
  // идут: это разовое чтение.
  const loadKb = useCallback<KbLoader>((group, query, offset = 0, limit = KB_PAGE) => {
    const filters: RegistryFilters = { ...EMPTY_FILTERS, ...query, cancelled: Boolean(query.cancelled) };
    if (limit !== KB_PAGE) return registryApi.kb(group.project, group.item, filters, offset, limit);
    const key = JSON.stringify([group.project, group.item, filters.cancelled, filters.q, filters.status, filters.date_from, filters.date_to, offset]);
    let found = kbCache.current.get(key);
    if (!found) {
      found = registryApi.kb(group.project, group.item, filters, offset);
      found.catch(() => kbCache.current.delete(key));
      kbCache.current.set(key, found);
    }
    return found;
  }, [epoch]);

  // Загруженные КБ без ожидания рендера: «показать ещё» дописывает к ним следующую страницу.
  const groupsRef = useRef<RegistryGroup[]>([]);

  /** Страница списка КБ; вернёт все загруженные КБ (или null — отбор сменился, ответ уже не нужен). */
  async function load(next: RegistryFilters, offset = 0): Promise<RegistryGroup[] | null> {
    const ticket = ++request.current;
    applied.current = next;
    if (!offset) kbCache.current.clear();
    setLoading(true);
    setError("");
    try {
      const result = await registryApi.page(next, offset);
      if (ticket !== request.current) return null;
      setPage(result);
      const merged = offset ? [...groupsRef.current, ...result.groups] : result.groups;
      groupsRef.current = merged;
      setGroups(merged);
      if (!offset && result.exact && result.groups.length === 1 && exactOpened.current !== next.q) void openExact(next, result.groups[0]);
      return merged;
    } catch (reason) {
      if (ticket === request.current) setError(failureText(reason, "Реестр изделий не загрузился"));
      return null;
    } finally {
      // Окно КБ и плоский список перечитываются вместе с новым списком, не раньше: КБ, которой под новым отбором нет (КБ
      // отменённого задания после «Отменённые задания» = нет), уходит, не спросив сервер (иначе 404 в консоли).
      if (ticket === request.current) { setLoading(false); if (!offset) setEpoch((value) => value + 1); }
    }
  }

  /** Точный заводской номер: окно изделия сразу (номер — одно изделие, его КБ в списке со счётчиками по нему). */
  async function openExact(next: RegistryFilters, group: RegistryGroup) {
    exactOpened.current = next.q;
    try {
      const found = await registryApi.kb(group.project, group.item, next, 0, 1);
      const row = found.rows[0];
      if (!row || applied.current !== next) return;
      // Архивный номер (присвоен в ERP после отгрузки): изделия в ОТК нет — сказать, а не молча показать строку КБ.
      if (row.archive) setArchiveHit(row.factory_number ?? next.q);
      else setItem(row.serial_id, row, row.goods?.grn || found.goods?.grn || "");
    } catch { /* окно не открылось — КБ найденного номера и так в списке */ }
  }

  useEffect(() => {
    void load(filters);
    // «Назад» / «Вперёд» внутри раздела: отбор — из адреса.
    const listener = () => {
      if (urlParam("section") !== "registry") return;  // ушли в другой раздел — экран закрывается
      setViewState(urlParam(VIEW_KEY) === "items" ? "items" : "kb");
      const next = filtersFromUrl();
      if (sameFilters(next, applied.current)) return;   // тот же отбор (повторный щелчок по разделу) — список не трогаем
      // Отбор из адреса — и в память вкладки: иначе снятый отбор (раздел из меню = адрес без отбора) вернётся по F5.
      saveFilters(next);
      latest.current = next;
      setFilters(next); void load(next);
    };
    window.addEventListener("popstate", listener);
    return () => window.removeEventListener("popstate", listener);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Последний отбор без ожидания рендера: дата уходит из поля (blur) и «Найти» в одном щелчке — второй отбор не теряет первый.
  const latest = useRef(filters);
  function apply(patch: Partial<RegistryFilters>) {
    const current = latest.current;
    const next = orderedPeriod({ ...current, ...patch, q: (patch.q ?? current.q).slice(0, SEARCH_MAX) });
    if (patch.cancelled === false && next.status === CANCELLED_STATUS) next.status = "";
    if (next.q !== current.q) setArchiveHit("");
    latest.current = next;
    saveFilters(next);
    setFilters(next);
    void load(next);
  }

  function setView(next: View) {
    setUrlParam(VIEW_KEY, next === "items" ? "items" : null);
    setViewState(next);
  }

  // «По изделиям»: страницы плоского списка с сервера (`/registry/items`: один SQL — строки, один — штуки по статусам);
  // отбор сменился — с первой страницы, «показать ещё» (прокрутка до низа) — следующая страница.
  const [flat, setFlat] = useState<Flat>(FLAT_START);
  const flatTicket = useRef(0);
  const filterKey = JSON.stringify(filters);
  async function loadFlat(offset: number) {
    const mine = offset ? flatTicket.current : ++flatTicket.current;
    const asked = latest.current;
    setFlat((current) => ({ ...(offset ? current : FLAT_START), busy: true, error: "" }));
    try {
      const result = await registryItems(asked, offset);
      if (mine !== flatTicket.current) return;
      setFlat((current) => ({ rows: offset ? mergeRows(current.rows, result.rows) : result.rows, total: result.total, counts: result.counts,
        busy: false, error: "", loaded: true }));
    } catch (reason) {
      if (mine === flatTicket.current) setFlat((current) => ({ ...current, busy: false, loaded: true, error: failureText(reason, "Изделия не загрузились") }));
    }
  }
  useEffect(() => { if (view === "items") void loadFlat(0); }, [view, filterKey]); // eslint-disable-line react-hooks/exhaustive-deps

  // Excel «По изделиям» — вся текущая выборка (не только загруженные 100): страницами сервера, с ходом на кнопке и отменой.
  const [exporting, setExporting] = useState<{ done: number; total: number } | null>(null);
  const [exportNote, setExportNote] = useState("");
  const exportTicket = useRef(0);
  async function exportFlat() {
    const mine = ++exportTicket.current;
    const asked = latest.current;
    setExportNote("");
    setExporting({ done: 0, total: flat.total });
    try {
      let rows: RegistryItem[] = [];
      let total = Infinity;
      while (rows.length < total) {
        const result = await registryItems(asked, rows.length, EXPORT_PAGE);
        if (mine !== exportTicket.current) return;
        total = result.total;
        if (total > EXPORT_CAP) {
          setExportNote(`В выборке ${counter(total)} изделий — Excel выгружает не больше ${counter(EXPORT_CAP)}: сузьте отбор (статус, проект, период)`);
          return;
        }
        const before = rows.length;
        rows = mergeRows(rows, result.rows);
        setExporting({ done: rows.length, total });
        if (rows.length === before) break;   // сервер больше не отдаёт — выгружаем то, что есть
      }
      const blob = new Blob([utf16(tableText(rows, flatColumns()))], { type: "text/tab-separated-values" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "Реестр изделий по изделиям.xls";
      link.click();
      URL.revokeObjectURL(url);
    } catch (reason) {
      if (mine === exportTicket.current) setExportNote(failureText(reason, "Excel не выгрузился"));
    } finally {
      if (mine === exportTicket.current) setExporting(null);
    }
  }
  function cancelExport() {
    exportTicket.current++;
    setExporting(null);
  }

  const sticky = useRef<ShownColumns | null>(null);
  const shownColumns = stickyColumns(sticky.current, sparseColumns(groups, filters.cancelled), filters.cancelled);
  sticky.current = shownColumns;

  // Вкладки и счётчик в шапке — по виду: «По изделиям» считает изделия (без штук склада без номеров), «По КБ» — штуки.
  const counts = view === "items" && flat.counts ? flat.counts : page?.counts;
  const statuses: RegistryStatus[] = filters.cancelled ? [...REGISTRY_STATUSES, CANCELLED_STATUS] : [...REGISTRY_STATUSES];
  const all = counts ? statuses.reduce((sum, status) => sum + (counts[status] ?? 0), 0) : 0;
  const today = new Date();
  const monthAgo = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 30);
  const filtered = Boolean(filters.q || filters.project || filters.status || filters.date_from || filters.date_to);
  const period = Boolean(filters.date_from || filters.date_to);
  // Проект из ссылки, которого в реестре нет: выбран в списке с пометкой, а не молча «Проект: все» над пустым списком.
  const unknownProject = Boolean(filters.project && page && !page.projects.includes(filters.project));
  const emptyText = loading ? "Загрузка…" : unknownProject ? `Заказа ${filters.project} в реестре нет — выберите другой проект или «Проект: все»`
    : page && !page.total && !filtered ? "Изделий пока нет — они появляются при запуске задания" : "По отбору изделий нет — измените поиск, проект, статус или период";

  const toolbar = <div className="reg-toolbar">
    <select aria-label="Проект" className="reg-project" value={filters.project} disabled={loading}
      title={unknownProject ? `${filters.project} — изделий нет` : filters.project || "Проект: все"} onChange={(event) => apply({ project: event.target.value })}>
      <option value="">Проект: все</option>
      {unknownProject && <option value={filters.project}>{filters.project} — изделий нет</option>}
      {(page?.projects ?? []).map((project) => <option key={project} value={project}>{project}</option>)}
    </select>
    <DayFilter label="Период с" text="с" value={filters.date_from} max={filters.date_to || undefined} apply={(day) => apply({ date_from: day })} />
    <DayFilter label="Период по" text="по" value={filters.date_to} min={filters.date_from || undefined} apply={(day) => apply({ date_to: day })} />
    <button type="button" className="secondary small" onClick={() => apply({ date_from: isoDay(monthAgo), date_to: isoDay(today) })}>30 дней</button>
    {/* Кнопка стоит всегда (без периода — неактивна): панель не перескакивает на вторую строку после «30 дней». */}
    <button type="button" className="secondary small" disabled={!period} onClick={() => apply({ date_from: "", date_to: "" })}>Всё время</button>
    <label className="reg-check"><input type="checkbox" checked={filters.cancelled} onChange={(event) => apply({ cancelled: event.target.checked })} /> Отменённые задания</label>
    {view === "items" && (exporting
      ? <button type="button" className="secondary small" onClick={cancelExport} title="Остановить выгрузку">
        Excel: {counter(exporting.done)} из {counter(exporting.total)} · Отменить</button>
      : <button type="button" className="secondary small" disabled={!flat.total} onClick={() => void exportFlat()}
        title="Вся выборка, не только показанные строки">Excel</button>)}
  </div>;
  const search = {
    // Набранный поиск («Найти», Enter) — точный номер снова открывает окно изделия, даже тот же номер.
    onSearch: (q: string) => { exactOpened.current = ""; apply({ q: q.trim() }); },
    searchedQuery: filters.q,
    initialQuery: filters.q,
    searchLabel: "Поиск",
    searchPlaceholder: "№, заказ, КБ, задание",
    searchMaxLength: SEARCH_MAX,
    phoneCards: false,
    toolbar,
    emptyText,
  };

  return <section className="page registry-page">
    <header className="page-head">
      <h1>Реестр изделий</h1>
      {view === "items" ? flat.loaded && <span className="page-count" title="Изделий с заводскими номерами по отбору">{counter(flat.total)}</span>
        : page && <span className="page-count" title="Изделий и штук склада ГП по отбору">{counter(page.items)}</span>}
      <div className="seg-tabs reg-view" role="group" aria-label="Вид списка">
        <button type="button" aria-pressed={view === "kb"} className={view === "kb" ? "on" : undefined} onClick={() => setView("kb")}>По КБ</button>
        <button type="button" aria-pressed={view === "items"} className={view === "items" ? "on" : undefined} onClick={() => setView("items")}>По изделиям</button>
      </div>
      <span className="reg-period">Период: <b>{periodText(filters.date_from, filters.date_to)}</b></span>
    </header>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {archiveHit && <div className="warning-inline" role="status">{archiveHit} — архивный номер: карточки изделия нет (номер присвоен в ERP после отгрузки)</div>}
    {exportNote && <div className="warning-inline" role="status">{exportNote}</div>}
    <div className="seg-tabs reg-statuses" role="tablist" aria-label="Статус изделия">
      <button type="button" role="tab" aria-selected={!filters.status} className={!filters.status ? "on" : undefined} onClick={() => apply({ status: "" })}>
        Все <span className="ship-tab-count">{counter(all)}</span></button>
      {statuses.map((status) => <button key={status} type="button" role="tab" aria-selected={filters.status === status}
        className={filters.status === status ? "on" : undefined} onClick={() => apply({ status })}>
        {status} <span className="ship-tab-count">{counter(counts?.[status] ?? 0)}</span></button>)}
    </div>
    <section className="panel table-panel">
      {view === "kb" ? <>
        <DataTable
          label="Реестр изделий по КБ"
          rows={groups}
          columns={groupColumns(shownColumns, Boolean(page?.exact))}
          rowKey={(row) => row.key}
          groupBy={(row) => row.project}
          groupLabel={(name) => `Заказ ${name}`}
          groupNote={(_name, rows) => <span className="muted">{orderNote(rows, { cancelledShown: filters.cancelled, status: filters.status })}</span>}
          collapsibleGroups
          onRowClick={openCard}
          rowTitle={(row) => `Карточка КБ ${row.project} · ${row.item}`}
          rowClassName={(row) => row.cancelled ? "reg-cancelled" : ""}
          storageKey="production-registry-groups"
          exportName="Реестр изделий по КБ"
          countText={(shown) => page ? shownGroupsText(shown, page.total) : ""}
          {...search}
        />
        {page && groups.length < page.total && <LoadMore busy={loading} token={groups.length} onMore={() => void load(filters, groups.length)} />}
      </> : <>
        <DataTable
          label="Реестр изделий по изделиям"
          rows={flat.rows}
          columns={flatColumns()}
          rowKey={(row) => row.serial_id}
          onRowClick={(row) => { if (!row.archive) setItem(row.serial_id, row, row.goods?.grn || ""); }}
          rowClassName={(row) => row.archive ? "reg-archive" : ""}
          rowTitle={(row) => row.archive ? "" : `Карточка ОТК изделия ${row.factory_number ?? `№ ${row.position}`}`}
          storageKey="production-registry-flat"
          loading={!flat.loaded || (!flat.rows.length && flat.busy)}
          countText={(shown) => `Показано ${counter(shown)} из ${counter(flat.total)} изделий`}
          {...search}
        />
        {flat.error && <div className="error-banner" role="alert">{flat.error}</div>}
        {flat.rows.length > 0 && flat.rows.length < flat.total && !flat.error && <LoadMore busy={flat.busy} token={flat.rows.length} onMore={() => void loadFlat(flat.rows.length)} />}
      </>}
    </section>
    {card && <KbCardWindow group={card} loadKb={loadKb} close={() => setCard(null)} openItem={setItem} initial={cardQuery} stamp={cardStamp} />}
    {item && <QcItemWindow serialId={item} regRow={itemRow.row ? { status: itemRow.row.status, date: itemRow.row.date, grn: itemRow.grn, noQc: itemRow.row.no_qc } : undefined} canQuality={false} instruments={[]} close={closeItem} onChanged={() => void load(filters)} />}
  </section>;
}
