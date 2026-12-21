// «Производство» → «Реестр изделий» (владелец 02.12.2026: «где хранилище всех сборок с их заводскими номерами — не вижу»;
// v2 после просмотра на сервере). Группы «заказ → КБ», свежие первыми: строка на КБ — наименование, количество,
// изделия по статусам, проверено и принято, паспорта, чем контролировали, период. Строка раскрывается в изделия КБ с
// колонками тех проверок, что есть в плане ОТК её ЭТК (коаксиальная сборка — КСВН и затухание с нормами, жгут — прозвонка,
// изоляция, размеры). «Карточка» — что и как мерится (`RegistryKbCard.tsx`). Изделия отменённых заданий скрыты, пока не
// включить «Отменённые задания». Только чтение; клик по изделию — карточка изделия ОТК.
import { useCallback, useEffect, useMemo, useRef, useState, type MouseEvent } from "react";
import { failureText } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { formatDay, formatDayMonth, formatNumber } from "./format";
import { LoadMore } from "./LoadMore";
import { setUrlParam, urlParam } from "./navigation";
import { QcItemWindow } from "./QcItemWindow";
import type { Tone } from "./statusTone";
import {
  CANCELLED_STATUS, CHECK_NAMES, REGISTRY_STATUSES, registryApi,
  type KbCard, type RegistryFilters, type RegistryGroup, type RegistryItem, type RegistryPage, type RegistryStatus,
} from "./productionRegistryApi";
import { ARCHIVE_TEXT, GoodsFacts, KbCardWindow, KbItemsTable, KbPager, NO_SERIALS_TEXT, archiveOnly, planLine, shownText, useKb, type KbLoader, type OpenItem } from "./RegistryKbCard";
import "./productionRegistry.css";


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
