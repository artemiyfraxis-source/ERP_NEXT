import { useEffect, useState } from "react";
import {
  ApiError,
  kitsetsApi,
  requestsApi,
  type KitsetLoadResult,
  type Principal,
} from "./api";
import { canAct } from "./navigation";
import { AutoTextarea } from "./AutoTextarea";
import { InternalProjectsTab } from "./InternalProjectsTab";
import { message, projectsPlace, openProjectInUrl, setProjectsListTab, takeFlash, type Flash, type ProjectsPlace } from "./projectsShared";
import { KitsetCardView } from "./ProjectCardView";
import { ProjectsTable } from "./ProjectsTable";
import { ProjectWindow } from "./ProjectWindow";
import { purposeLabel } from "./purposeLabels";
import { serverDay } from "./serverTime";
import { projectsListApi, type ProjectList } from "./projectsApi";

/* «Проекты» — SUPPLYMAP erptechmap (PortalApp.html openKitsetHub / openKitsetCard). Проект заводится из расчёта:
   номер, заказчик, сборки с тиражом и состав каждой. Список — плотная таблица (UX-проход 09.12.2026, макет manager 01);
   открытая карточка и её вкладка — в адресе (`?section=projects&project=…&tab=…`): F5 и «Назад» браузера ведут туда же. */

/** Итог «Создать проект из расчёта»: что заведено и какие строки не взяты. Вне компонента — оболочка при переходе к
 *  карточке монтирует раздел заново. */
interface CreatedSummary { project: string; note: string; bad: boolean }
let createdSummary: CreatedSummary | null = null;

export function ProjectsPage({ principal }: { principal: Principal }) {
  const canEdit = principal.permissions.projects === "edit";
  const canRequest = principal.permissions.newrequest === "edit";
  const [place, setPlace] = useState<ProjectsPlace>(projectsPlace);
  // «Назад» браузера и переходы внутри раздела меняют адрес — раздел читает его заново (оболочка тоже перерисует раздел).
  useEffect(() => {
    const listener = () => setPlace(projectsPlace());
    window.addEventListener("popstate", listener);
    return () => window.removeEventListener("popstate", listener);
  }, []);
  const [created, setCreated] = useState(createdSummary);
  const keepCreated = (next: CreatedSummary | null) => { createdSummary = next; setCreated(next); };
  // Ушли с карточки — итог больше не нужен.
  useEffect(() => { if (createdSummary && createdSummary.project !== place.project) { createdSummary = null; setCreated(null); } }, [place.project]);
  if (place.project) return <>
    {created?.project === place.project && <div className={created.bad ? "warning-banner" : "success-banner"} role={created.bad ? "alert" : "status"}>
      {created.note}{" "}<button type="button" className="secondary small" onClick={() => keepCreated(null)}>Скрыть</button>
    </div>}
    <KitsetCardView key={place.project} project={place.project} principal={principal} canEdit={canEdit} canRequest={canRequest} />
  </>;
  const tab = place.list;
  // «Коммерческие» — проекты заказчиков; «Внутренние» — собственные проекты компании.
  return <>
    <div className="seg-tabs" role="tablist" aria-label="Виды проектов">
      {([["commercial", "Коммерческие"], ["internal", "Внутренние"]] as const).map(([key, label]) =>
        <button key={key} role="tab" aria-selected={tab === key} className={tab === key ? "on" : ""} onClick={() => { setProjectsListTab(key); setPlace(projectsPlace()); }}>{label}</button>)}
    </div>
    {tab === "internal" ? <InternalProjectsTab canEdit={canAct(principal, "procurement")} />
      : <ProjectsHub canEdit={canEdit} canRequest={canRequest} principal={principal} created={keepCreated} />}
  </>;
}

function ProjectsHub({ canEdit, canRequest, principal, created }: {
  canEdit: boolean; canRequest: boolean; principal: Principal; created: (result: CreatedSummary) => void;
}) {
  const [list, setList] = useState<ProjectList | null>(null);
  const [error, setError] = useState("");
  const [flash] = useState<Flash | null>(takeFlash);
  const [notice] = useState(flash?.tone === "ok" ? flash.text : "");
  const [warning] = useState(flash?.tone === "warn" ? flash.text : "");
  const [creating, setCreating] = useState(false);

  async function load() {
    try { setList(await projectsListApi.list()); setError(""); }
    catch (reason) { setError(message(reason, "Не удалось загрузить проекты")); }
  }
  useEffect(() => { void load(); }, []);

  return <section className="page projects-page">
    <header className="page-head"><h1>Проекты</h1>{list && <span className="page-count">{list.items.length}</span>}
      {canEdit && <div className="page-actions"><button className="primary" onClick={() => setCreating(true)}>Создать проект из расчёта</button></div>}</header>
    {creating && <CreateFromCalc canRequest={canRequest} close={() => setCreating(false)} done={(project, note, bad) => {
      setCreating(false);
      created({ project, note, bad });
      openProjectInUrl(project);
    }} />}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {notice && <div className="success-banner" role="status">{notice}</div>}
    {warning && <div className="warning-banner" role="alert">{warning}</div>}
    {list === null && !error && <div className="empty">Загрузка…</div>}
    {list && !list.items.length && <div className="empty">Проектов пока нет — создайте первый из расчёта.</div>}
    {list && list.items.length > 0 && <ProjectsTable list={list} canEdit={canEdit} principal={principal} open={(project) => openProjectInUrl(project)} changed={() => void load()} />}
  </section>;
}

function dateAfter(days: number) {
  const date = new Date();
  date.setDate(date.getDate() + days);
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

const PRINTER_CONSUMABLE = " — расходник маркиратора";

/** Итог «Сразу создать заявки на закупку» для строки после заведения проекта. */
function requestsNote(res: KitsetLoadResult): string {
  const made = res.requests;
  if (!made) return "";
  if (made.existing) return `заявки по проекту уже есть (${made.existing}) — новые не созданы`;
  // Причина в самой строке — только у расходника маркиратора («Маркировка кабеля — расходник маркиратора, …»).
  const printer = made.skipped.filter((text) => text.includes(PRINTER_CONSUMABLE));
  const noQuantity = made.skipped.filter((text) => !text.includes(PRINTER_CONSUMABLE));
  return `заявок на закупку ${made.created}`
    + (noQuantity.length ? `, без количества пропущены: ${noQuantity.join(", ")}` : "")
    + (printer.length ? `, расходник маркиратора не закупаем: ${printer.map((text) => text.split(PRINTER_CONSUMABLE)[0]).join(", ")}` : "");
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

  const today = serverDay(new Date());
  const pastDeadline = Boolean(form.deadline) && form.deadline < today;
  // Прошедший срок проекта принимаем только вторым нажатием: проект сразу станет просроченным.
  const [pastAsked, setPastAsked] = useState(false);

  async function submit() {
    if (busy) return;
    if (!url.trim()) { setError("Вставьте ссылку на расчёт"); return; }
    if (withRequests && purchase.procurement_deadline && purchase.procurement_deadline < today) {
      setError("Дедлайн закупки уже прошёл — укажите сегодняшнюю или более позднюю дату"); return;
    }
    if (pastDeadline && !pastAsked) { setPastAsked(true); return; }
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
      // Сервер пишет текст для «Оформить заявку → Из расчёта» («вставьте диапазон … ниже») — здесь такого поля нет.
      setError(reason instanceof ApiError && reason.status === 503
        ? "Расчёт по ссылке сейчас не читается: чтение Google Таблиц на сервере не настроено. Сообщите администратору."
        : message(reason, "Проект не заведён"));
    } finally { setBusy(false); }
  }

  const dirty = Boolean(url.trim() || form.number || form.deadline || form.shipping_point || form.contact || form.phone || withRequests);
  return <ProjectWindow title="Создать проект из расчёта" label="Создать проект из расчёта" size="m" dirty={dirty} busy={busy} close={close}
    onSubmit={() => void submit()} primary={{ label: busy ? "Читаю расчёт…" : withRequests ? "Создать проект и заявки" : "Создать проект" }}>
    <fieldset className="pw-group"><legend>Заказ</legend>
      <div className="form-grid">
        <label className="wide">Ссылка на расчёт<input aria-label="Ссылка на расчёт" autoFocus value={url} placeholder="https://docs.google.com/spreadsheets/…" onChange={(event) => setUrl(event.target.value)} /></label>
        <label>№ проекта<input value={form.number} placeholder="пусто — из расчёта" onChange={(event) => setForm({ ...form, number: event.target.value })} /></label>
        <label>Дедлайн<input type="date" min={today} value={form.deadline} onChange={(event) => { setForm({ ...form, deadline: event.target.value }); setPastAsked(false); }} /></label>
      </div>
    </fieldset>
    <fieldset className="pw-group"><legend>Доставка</legend>
      <div className="form-grid">
        <label>Получатель<input value={form.contact} placeholder="ФИО, кому передать груз" onChange={(event) => setForm({ ...form, contact: event.target.value })} /></label>
        <label>Телефон<input type="tel" value={form.phone} placeholder="для связи" onChange={(event) => setForm({ ...form, phone: event.target.value })} /></label>
        <label className="wide">Адрес отгрузки<AutoTextarea value={form.shipping_point} maxRows={4} placeholder="можно позже — в карточке проекта" onChange={(value) => setForm({ ...form, shipping_point: value })} /></label>
      </div>
    </fieldset>
    {canRequest && <label className="check-inline"><input type="checkbox" checked={withRequests} onChange={(event) => setWithRequests(event.target.checked)} />Сразу создать заявки на закупку по листу ЗКП</label>}
    {withRequests && <div className="form-grid">
      <label>Назначение заявок<select aria-label="Назначение заявок" value={purchase.purpose} onChange={(event) => setPurchase({ ...purchase, purpose: event.target.value })}>
        {lists.purposes.map((item) => <option key={item} value={item}>{purposeLabel(item)}</option>)}
      </select></label>
      <label>Дедлайн закупки<input type="date" aria-label="Дедлайн закупки" min={today} value={purchase.procurement_deadline} onChange={(event) => setPurchase({ ...purchase, procurement_deadline: event.target.value })} /></label>
      <label className="wide half">Точка отгрузки заявок<select aria-label="Точка отгрузки заявок" value={purchase.delivery_point} onChange={(event) => setPurchase({ ...purchase, delivery_point: event.target.value })}>
        {lists.points.map((item) => <option key={item} value={item}>{item}</option>)}
      </select></label>
    </div>}
    {pastDeadline && <div className="error-banner" role="alert">Дата уже прошла — проект сразу станет просроченным.{pastAsked ? " Нажмите «Создать» ещё раз, чтобы создать всё равно." : ""}</div>}
    {error && <div className="error-banner" role="alert">{error}</div>}
  </ProjectWindow>;
}

export { readFileBase64 } from "./projectsShared";
export { deleteSummary, folderUrlError, journalText } from "./ProjectCardView";
export { KIT_SCRAP_APPLIED, kitBatch, lotLabel } from "./ProjectSpecTab";
