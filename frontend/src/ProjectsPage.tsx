import { useEffect, useState } from "react";
import {
  kitsetsApi,
  requestsApi,
  type KitsetLoadResult,
  type KitsetTile,
  type Principal,
} from "./api";
import { canAct } from "./navigation";
import { KitTile } from "./ProjectCard";
import { AutoTextarea } from "./AutoTextarea";
import { InternalProjectsTab } from "./InternalProjectsTab";
import { stored, type HideKey, hidden, message, type Flash } from "./projectsShared";
import { KitsetCardView } from "./ProjectCardView";

/* «Проекты» — SUPPLYMAP erptechmap (PortalApp.html openKitsetHub / openKitsetCard). Проект заводится из расчёта:
   номер, заказчик, сборки с тиражом и состав каждой. Внутри — состав, снабжение, спецификация, генератор и
   готовые техкарты по сборкам. Правки «на 1 шт», «% брака», наименования и ГРН переживают обновление из расчёта. */

type SortKey = "upd" | "upd_asc" | "status" | "no" | "customer";

const SORTS: Array<[SortKey, string]> = [
  ["upd", "сначала свежие"], ["upd_asc", "сначала старые"], ["status", "по статусу"],
  ["no", "по номеру"], ["customer", "по заказчику"],
];

function remember(key: string, value: string) {
  try { localStorage.setItem(key, value); } catch { /* private window */ }
}

const HIDES: Array<[HideKey, string, boolean]> = [
  ["shipped", "Скрыть отгруженные", true], ["working", "Скрыть в работе", false], ["tcReady", "Скрыть с готовыми ТК", false],
  ["tcChecked", "Скрыть с проверенными ТК", false], ["blocked", "Скрыть с блокерами", false],
];

export function ProjectsPage({ principal }: { principal: Principal }) {
  const canEdit = principal.permissions.projects === "edit";
  const [open, setOpen] = useState(() => new URLSearchParams(window.location.search).get("project") || "");
  const [flash, setFlash] = useState<Flash | null>(null);
  const canRequest = principal.permissions.newrequest === "edit";
  const [tab, setTab] = useState<"commercial" | "internal">(() => new URLSearchParams(window.location.search).get("tab") === "internal" ? "internal" : "commercial");
  if (open) return <KitsetCardView project={open} principal={principal} canEdit={canEdit} canRequest={canRequest}
    back={(result) => { setFlash(result ?? null); setOpen(""); }} />;
  const hub = <KitsetHub canEdit={canEdit} canRequest={canRequest} user={principal.user.id} flash={flash}
    openProject={(project) => { setFlash(null); setOpen(project); }} />;
  // «Коммерческие» is the page as it was; «Внутренние» are the company's own projects.
  return <>
    <div className="seg-tabs" role="tablist" aria-label="Виды проектов">
      {([["commercial", "Коммерческие"], ["internal", "Внутренние"]] as const).map(([key, label]) =>
        <button key={key} role="tab" aria-selected={tab === key} className={tab === key ? "on" : ""} onClick={() => setTab(key)}>{label}</button>)}
    </div>
    {tab === "internal" ? <InternalProjectsTab canEdit={canAct(principal, "procurement")} /> : hub}
  </>;
}

function KitsetHub({ canEdit, canRequest, user, flash, openProject }: {
  canEdit: boolean; canRequest: boolean; user: string; flash: Flash | null; openProject: (project: string) => void;
}) {
  const [all, setAll] = useState<KitsetTile[] | null>(null);
  const [statuses, setStatuses] = useState<string[]>([]);
  const [lists, setLists] = useState<{ stages?: string[]; terminals?: string[]; blockers?: string[] }>({});
  const [sort, setSort] = useState<SortKey>(() => stored("kitSort", "upd") as SortKey);
  const [filter, setFilter] = useState(() => stored("kitFilt", ""));
  const [hide, setHide] = useState(() => Object.fromEntries(HIDES.map(([key, , on]) =>
    [key, stored(`kitHide.${key}.${user}`, on ? "1" : "0") === "1"])) as Record<HideKey, boolean>);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState(flash?.tone === "ok" ? flash.text : "");
  const [warning, setWarning] = useState(flash?.tone === "warn" ? flash.text : "");
  const [creating, setCreating] = useState(false);

  async function load() {
    try {
      const result = await kitsetsApi.list(sort);
      setAll(result.items); setStatuses(result.statuses);
      setLists({ stages: result.stages, terminals: result.terminals, blockers: result.blockers });
    } catch (reason) { setError(message(reason, "Не удалось загрузить проекты")); }
  }
  useEffect(() => { void load(); }, [sort]);

  // Запомненный фильтр, под который больше нет ни одного проекта, спрятал бы весь список.
  const activeFilter = all && filter && !all.some((item) => item.status === filter) ? "" : filter;
  const list = (all || []).filter((item) => (!activeFilter || item.status === activeFilter) && !hidden(item, hide, activeFilter));

  return <section className="page projects-page">
    <header className="page-head"><h1>Проекты</h1>{all && <span className="page-count">{all.length}</span>}
      {canEdit && <div className="page-actions"><button className="primary" onClick={() => setCreating(true)}>Создать проект из расчёта</button></div>}</header>
    {creating && <CreateFromCalc canRequest={canRequest} close={() => setCreating(false)} done={(project, note, bad) => {
      setCreating(false);
      if (bad) setError(note); else setNotice(note);
      openProject(project);
    }} />}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {notice && <div className="success-banner">{notice}</div>}
    {warning && <div className="warning-banner" role="alert">{warning}</div>}
    {all === null && !error && <div className="empty">Загрузка…</div>}
    {all && !all.length && <div className="empty">Проектов пока нет — создайте первый из расчёта.</div>}
    {all && all.length > 0 && <>
      <div className="kit-filters">
        <label>Сортировка <select aria-label="Сортировка" value={sort} onChange={(event) => { setSort(event.target.value as SortKey); remember("kitSort", event.target.value); }}>
          {SORTS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></label>
        <label>Статус <select aria-label="Статус" value={activeFilter} onChange={(event) => { setFilter(event.target.value); remember("kitFilt", event.target.value); }}>
          <option value="">все</option>
          {statuses.map((status) => {
            const count = all.filter((item) => item.status === status).length;
            return count ? <option key={status} value={status}>{`${status} · ${count}`}</option> : null;
          })}
        </select></label>
        {HIDES.map(([key, label]) => <label key={key}><input type="checkbox" checked={hide[key]} onChange={(event) => {
          setHide({ ...hide, [key]: event.target.checked }); remember(`kitHide.${key}.${user}`, event.target.checked ? "1" : "0");
        }} />{label}</label>)}
        <span className="muted">показано {list.length} из {all.length}</span>
      </div>
      {list.length ? <div className="tiles kit-tiles">
        {list.map((item) => <KitTile key={item.project} item={item} statuses={statuses} canEdit={canEdit} open={() => openProject(item.project)}
          lists={lists} statusChanged={() => void load()} />)}
      </div> : <div className="empty">Нет проектов под выбранные фильтры.</div>}
    </>}
  </section>;
}

function dateAfter(days: number) {
  const date = new Date();
  date.setDate(date.getDate() + days);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

/** Итог «Сразу создать заявки на закупку» для строки после заведения проекта. */
function requestsNote(res: KitsetLoadResult): string {
  const made = res.requests;
  if (!made) return "";
  if (made.existing) return `заявки по проекту уже есть (${made.existing}) — новые не созданы`;
  return `заявок на закупку ${made.created}` + (made.skipped.length ? `, без количества пропущены: ${made.skipped.join(", ")}` : "");
}

function CreateFromCalc({ canRequest, close, done }: {
  canRequest: boolean; close: () => void; done: (project: string, note: string, bad: boolean) => void;
}) {
  const [url, setUrl] = useState("");
  const [form, setForm] = useState({ number: "", deadline: "", shipping_point: "", contact: "", phone: "" });
  const [withRequests, setWithRequests] = useState(false);
  const [purchase, setPurchase] = useState({ purpose: "", delivery_point: "", procurement_deadline: dateAfter(7) });
  const [lists, setLists] = useState<{ purposes: string[]; points: string[] }>({ purposes: [], points: [] });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  // Справочники пачки — те же, что у «Оформить заявку → Из расчёта»; назначение по умолчанию «Обеспечение производства».
  useEffect(() => {
    if (!withRequests || lists.purposes.length) return;
    requestsApi.schema().then((schema) => {
      setLists({ purposes: schema.purposes, points: schema.delivery_points });
      setPurchase((current) => ({
        ...current,
        purpose: current.purpose || schema.purposes.find((item) => item === "Обеспечение производства") || schema.purposes[0] || "",
        delivery_point: current.delivery_point || schema.delivery_points[0] || "",
      }));
    }).catch((reason) => setError(message(reason, "Справочники заявок не загружены")));
  }, [withRequests]);

  async function submit() {
    if (busy) return;
    if (!url.trim()) { setError("Вставьте ссылку на расчёт"); return; }
    if (withRequests && !(purchase.purpose && purchase.delivery_point && purchase.procurement_deadline)) {
      setError("Для заявок нужны назначение, точка отгрузки и дедлайн закупки"); return;
    }
    setBusy(true); setError("");
    try {
      const { res } = await kitsetsApi.load({
        url: url.trim(), number: form.number,
        deadline: form.deadline || null,
        ship: { shipping_point: form.shipping_point, contact: form.contact, phone: form.phone },
        requests: withRequests ? purchase : null,
      });
      const problems = [
        res.erp_error && `реестр ERP: ${res.erp_error}`,
        res.deadline_error && `дедлайн не записан: ${res.deadline_error}`,
        res.ship_to_error && `адресат не сохранён: ${res.ship_to_error}`,
        res.ship_error && `очередь отгрузки: ${res.ship_error}`,
        res.requests_error && `заявки не созданы: ${res.requests_error}`,
        res.reserve_error && `резерв ГРН: ${res.reserve_error}`,
      ].filter(Boolean);
      const made = requestsNote(res);
      done(res.project, `Проект «${res.project}»: сборок ${res.assemblies}, позиций ${res.lines}` + (made ? `, ${made}` : "")
        + (problems.length ? ` · ${problems.join(" · ")}` : ""), problems.length > 0);
    } catch (reason) {
      setError(message(reason, "Проект не заведён"));
    } finally { setBusy(false); }
  }

  const title = "Создать проект из расчёта";
  return <div className="panel kit-modal" role="dialog" aria-label={title}>
    <h3>{title}</h3>
    <p className="page-sub">Номер, заказчик, сборки и состав читаются из листов ЗКЗ и СПЯ расчёта.</p>
    <div className="form-grid">
      <label className="wide">Ссылка на расчёт<input aria-label="Ссылка на расчёт" value={url} placeholder="https://docs.google.com/spreadsheets/…" onChange={(event) => setUrl(event.target.value)} /></label>
      <label>№ проекта<input value={form.number} placeholder="пусто — возьмём из расчёта" onChange={(event) => setForm({ ...form, number: event.target.value })} /></label>
      <label>Дедлайн<input type="date" value={form.deadline} onChange={(event) => setForm({ ...form, deadline: event.target.value })} /></label>
      <label>Получатель<input value={form.contact} placeholder="ФИО, кому передать груз" onChange={(event) => setForm({ ...form, contact: event.target.value })} /></label>
      <label>Телефон<input value={form.phone} placeholder="для связи" onChange={(event) => setForm({ ...form, phone: event.target.value })} /></label>
      <label className="wide">Адрес отгрузки<AutoTextarea value={form.shipping_point} maxRows={4} placeholder="можно позже — в окне «Отгрузить»" onChange={(value) => setForm({ ...form, shipping_point: value })} /></label>
      {canRequest && <label className="wide check-inline"><input type="checkbox" checked={withRequests} onChange={(event) => setWithRequests(event.target.checked)} />Сразу создать заявки на закупку по листу ЗКП</label>}
      {withRequests && <>
        <label>Назначение заявок<select aria-label="Назначение заявок" value={purchase.purpose} onChange={(event) => setPurchase({ ...purchase, purpose: event.target.value })}>
          {lists.purposes.map((item) => <option key={item}>{item}</option>)}
        </select></label>
        <label>Дедлайн закупки<input type="date" aria-label="Дедлайн закупки" value={purchase.procurement_deadline} onChange={(event) => setPurchase({ ...purchase, procurement_deadline: event.target.value })} /></label>
        <label className="wide half">Точка отгрузки заявок<select aria-label="Точка отгрузки заявок" value={purchase.delivery_point} onChange={(event) => setPurchase({ ...purchase, delivery_point: event.target.value })}>
          {lists.points.map((item) => <option key={item}>{item}</option>)}
        </select></label>
      </>}
    </div>
    {error && <div className="error-banner" role="alert">{error}</div>}
    <div className="page-actions">
      <button className="primary" disabled={busy} onClick={() => void submit()}>{busy ? "Читаю расчёт…" : withRequests ? "Создать проект и заявки" : "Создать"}</button>
      <button className="secondary" onClick={close}>Отмена</button>
    </div>
  </div>;
}

export { readFileBase64 } from "./projectsShared";
export { deleteSummary, folderUrlError, journalText } from "./ProjectCardView";
export { KIT_SCRAP_APPLIED, kitBatch, lotLabel } from "./ProjectSpecTab";
