// «Производство» → «Реестр изделий» (владелец 02.12.2026: «где хранилище всех сборок с их заводскими номерами — не вижу»).
// Строка на изделие задания: заводской номер, проект, КБ, задание, ревизия ЭТК, статус, последний КСВН и затухание,
// решение ОТК, паспорт из архива, коробка, готовая продукция КБ. Поиск, проект, статус и период — на сервере. Только
// чтение: клик по строке — карточка изделия ОТК.
import { useEffect, useRef, useState, type MouseEvent } from "react";
import { failureText } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { formatDay, formatNumber } from "./format";
import { LoadMore } from "./LoadMore";
import { QcItemWindow } from "./QcItemWindow";
import { StatusChip } from "./StatusChip";
import type { Tone } from "./statusTone";
import { REGISTRY_STATUSES, registryApi, type RegistryFilters, type RegistryPage, type RegistryRow, type RegistryStatus } from "./productionRegistryApi";
import "./productionRegistry.css";

const STATUS_TONE: Record<RegistryStatus, Tone> = {
  "В работе": "neutral", "Принято ОТК": "success", "Сдано на ГП": "info", "Брак": "danger", "На доработке": "warning",
};
const VERDICT_TONE: Record<string, Tone> = { pass: "success", border: "warning", fail: "danger" };

const num = (value: number | null | undefined, digits = 2) => (value == null ? "" : formatNumber(value, { digits }));
const stop = (event: MouseEvent) => event.stopPropagation();
const empty = <span className="muted">—</span>;

/** «за всё время» / «с 01.11.2026» / «01.11.2026 — 30.11.2026» — период отбора словами. */
export function periodText(from: string, to: string): string {
  if (from && to) return `${formatDay(from)} — ${formatDay(to)}`;
  if (from) return `с ${formatDay(from)}`;
  if (to) return `по ${formatDay(to)}`;
  return "за всё время";
}

function isoDay(date: Date): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

export const registryColumns: DataColumn<RegistryRow>[] = [
  { key: "factory_number", title: "Заводской №", value: (row) => row.factory_number ?? "",
    render: (row) => row.factory_number ? <b className="reg-fn">{row.factory_number}</b> : <span className="muted">№ {row.position} · не выдан</span> },
  { key: "project", title: "Проект", value: (row) => row.project, filter: true },
  { key: "item", title: "КБ", value: (row) => row.item },
  { key: "name", title: "Наименование", value: (row) => row.name, wrap: true, grow: true, minWidth: 160, hidden: true },
  { key: "task", title: "Задание", value: (row) => row.task_number, render: (row) => <span className="reg-task">{row.task_number}</span> },
  { key: "etk", title: "ЭТК", hint: "Ревизия ЭТК, по которой ОТК судит изделие", value: (row) => row.etk_revision ?? "", numeric: true,
    render: (row) => row.etk_revision != null ? `ред. ${row.etk_revision}` : empty },
  { key: "status", title: "Статус", value: (row) => row.status, render: (row) => <StatusChip status={row.status} tone={STATUS_TONE[row.status]} /> },
  { key: "vswr", title: "КСВН", hint: "Наибольший КСВН последнего замера", value: (row) => row.vswr?.max_vswr ?? "", numeric: true,
    render: (row) => row.vswr?.max_vswr != null ? num(row.vswr.max_vswr) : empty },
  { key: "vswr_norm", title: "Норма", hint: "Норма КСВН замера", value: (row) => row.vswr?.norm ?? "", numeric: true,
    render: (row) => row.vswr?.norm != null ? `≤ ${num(row.vswr.norm)}` : empty },
  { key: "vswr_mhz", title: "При, МГц", hint: "Частота наибольшего КСВН", value: (row) => row.vswr?.max_vswr_mhz ?? "", numeric: true, hidden: true,
    render: (row) => row.vswr?.max_vswr_mhz != null ? num(row.vswr.max_vswr_mhz, 0) : empty },
  { key: "verdict", title: "Вердикт КСВН", value: (row) => row.vswr?.verdict_name ?? "",
    render: (row) => row.vswr ? <StatusChip status={row.vswr.verdict_name} tone={VERDICT_TONE[row.vswr.verdict] ?? "neutral"} /> : empty },
  { key: "loss", title: "Затухание, дБ", hint: "Наибольшее затухание последнего замера", value: (row) => row.vswr?.loss_db ?? "", numeric: true,
    render: (row) => row.vswr?.loss_db != null
      ? <span className={row.vswr.loss_verdict === "fail" ? "tone-danger" : undefined} title={row.vswr.loss_norm_db != null ? `Норма ≤ ${num(row.vswr.loss_norm_db, 1)} дБ` : "Норма не задана"}>{num(row.vswr.loss_db)}</span>
      : empty },
  { key: "qc", title: "Решение ОТК", hint: "Последняя попытка ОТК изделия", hidden: true, value: (row) => row.qc?.state_name ?? "", render: (row) => row.qc ? row.qc.state_name : empty },
  { key: "qc_date", title: "Дата ОТК", value: (row) => row.qc?.decided_at ?? "", render: (row) => row.qc?.decided_at ? <span className="tnum">{formatDay(row.qc.decided_at)}</span> : empty },
  { key: "inspector", title: "Контролёр", value: (row) => row.qc?.inspector ?? "", render: (row) => row.qc?.inspector || empty },
  { key: "passport", title: "Паспорт", value: (row) => row.passport ? `версия ${row.passport.version}` : "",
    render: (row) => row.passport
      ? <span className="reg-passport">
        <a className="link-button" href={row.passport.pdf_url} target="_blank" rel="noopener" onClick={stop}>PDF</a>
        {row.passport.public_url && <a className="link-button" href={row.passport.public_url} target="_blank" rel="noopener noreferrer" onClick={stop}>Открыть</a>}
        {row.passport.version > 1 && <span className="muted">вер. {row.passport.version}</span>}
      </span>
      : empty },
  { key: "box", title: "Коробка", value: (row) => row.box?.code || row.box?.number || "", render: (row) => row.box ? (row.box.code || row.box.number || "без номера") : empty },
  { key: "goods", title: "Готовая продукция", hint: "Состояние КБ на складе готовой продукции", value: (row) => row.goods?.state ?? "",
    render: (row) => row.goods ? <span title={row.goods.accepted != null ? `ГРН ${row.goods.grn}: принято ${num(row.goods.accepted, 0)}, отгружено ${num(row.goods.sent ?? 0, 0)}` : `ГРН ${row.goods.grn}`}>{row.goods.state || row.goods.grn}</span> : empty },
  { key: "grn", title: "ГРН ГП", value: (row) => row.goods?.grn ?? "", hidden: true },
  { key: "date", title: "Дата", hint: "Решение ОТК, без него — последний замер, без него — запуск задания", value: (row) => row.date,
    render: (row) => <span className="tnum">{formatDay(row.date)}</span> },
];

const EMPTY_FILTERS: RegistryFilters = { q: "", project: "", status: "", date_from: "", date_to: "" };

export function ProductionRegistry() {
  const [filters, setFilters] = useState<RegistryFilters>(EMPTY_FILTERS);
  const [page, setPage] = useState<RegistryPage | null>(null);
  const [rows, setRows] = useState<RegistryRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [open, setOpen] = useState("");
  const request = useRef(0);

  async function load(next: RegistryFilters, offset = 0) {
    const ticket = ++request.current;
    setLoading(true);
    setError("");
    try {
      const result = await registryApi.page(next, offset);
      if (ticket !== request.current) return;
      setPage(result);
      setRows((current) => (offset ? [...current, ...result.rows] : result.rows));
    } catch (reason) {
      if (ticket === request.current) setError(failureText(reason, "Реестр изделий не загрузился"));
    } finally {
      if (ticket === request.current) setLoading(false);
    }
  }

  useEffect(() => { void load(EMPTY_FILTERS); }, []);

  function apply(patch: Partial<RegistryFilters>) {
    const next = { ...filters, ...patch };
    setFilters(next);
    void load(next);
  }

  const counts = page?.counts;
  const all = counts ? REGISTRY_STATUSES.reduce((sum, status) => sum + (counts[status] ?? 0), 0) : 0;
  const today = new Date();
  const monthAgo = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 30);

  return <section className="page registry-page">
    <header className="page-head">
      <h1>Реестр изделий</h1>
      {page && <span className="page-count" title="Изделий по отбору">{page.total}</span>}
      <span className="reg-period">Период: <b>{periodText(filters.date_from, filters.date_to)}</b></span>
    </header>
    {error && <div className="error-banner" role="alert">{error}</div>}
    <div className="seg-tabs reg-statuses" role="tablist" aria-label="Статус изделия">
      <button type="button" role="tab" aria-selected={!filters.status} className={!filters.status ? "on" : undefined} onClick={() => apply({ status: "" })}>
        Все <span className="ship-tab-count">{all}</span></button>
      {REGISTRY_STATUSES.map((status) => <button key={status} type="button" role="tab" aria-selected={filters.status === status}
        className={filters.status === status ? "on" : undefined} onClick={() => apply({ status })}>
        {status} <span className="ship-tab-count">{counts?.[status] ?? 0}</span></button>)}
    </div>
    <section className="panel table-panel">
      <DataTable
        label="Реестр изделий"
        rows={rows}
        columns={registryColumns}
        rowKey={(row) => row.serial_id}
        storageKey="production-registry"
        exportName="Реестр изделий"
        emptyText={loading ? "Загрузка…" : page && !page.total && !filters.q && !filters.project && !filters.status && !filters.date_from && !filters.date_to
          ? "Изделий пока нет — они появляются при запуске задания" : "По отбору изделий нет — измените поиск, проект, статус или период"}
        onSearch={(q) => apply({ q })}
        searchLabel="Поиск"
        searchPlaceholder="Заводской № FRX…, проект, КБ или задание"
        onRowClick={(row) => setOpen(row.serial_id)}
        rowTitle={(row) => `Карточка ОТК изделия ${row.factory_number ?? `№ ${row.position}`}`}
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
          {(filters.date_from || filters.date_to) && <button type="button" className="secondary small" onClick={() => apply({ date_from: "", date_to: "" })}>Всё время</button>}
        </div>}
      />
      {page && rows.length < page.total && <LoadMore busy={loading} token={rows.length} onMore={() => void load(filters, rows.length)} />}
    </section>
    {open && <QcItemWindow serialId={open} canQuality={false} instruments={[]} close={() => setOpen("")} onChanged={() => void load(filters)} />}
  </section>;
}

