import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  ApiError,
  failureText,
  kitsetsApi,
  type KitsetAssembly,
  type KitsetCard,
  type KitsetDeleteResult,
  type KitsetJournalEvent,
  type ItemAddressee,
  type KdPullResult,
  type Principal,
  type ProjectTechcard,
  shippingApi,
  techcardsApi,
} from "./api";
import { canAct, canSee } from "./navigation";
import { ProjectFactsStrip } from "./ProjectFactsStrip";
import "./projectCard.css";
import { ProjectNowTab } from "./ProjectNowTab";
import { projectNowApi, type ProjectNow } from "./projectsApi";
import { PackingPermissionWindow } from "./PackingPermissionWindow";
import { ShipmentRequestWindow } from "./ShipmentRequestWindow";
import { DeadlineWindow } from "./ProjectEditWindows";
import { ItemDeliveryWindow } from "./ProjectData";
import { PendingLesson } from "./AssemblyDrafts";
import { PageWindow } from "./PageWindow";
import { EtkWindowHead } from "./EtkSheetShell";
import { EtkSheet, GeneratorPane, pendingTechcard, useCardSetupUnits, useTechcard } from "./ProjectEtk";
import { AutoTextarea } from "./AutoTextarea";
import { formatDay, formatMoment } from "./format";
import { StatusChip } from "./StatusChip";
import { focusFirstMenuItem, menuArrowKeys, ProjectStatus } from "./ProjectStatus";
import { ProjectTrack } from "./ProjectTrack";
import { backToProjects, message, gone, openSection, projectsPlace, setCardTabInUrl, type Flash } from "./projectsShared";
import { exclusionText, SostavTab } from "./ProjectSostavTab";
import { SupplyTab } from "./ProjectSupplyTab";
import { IssueKitWindow, SpecTab } from "./ProjectSpecTab";
import { specSaves } from "./projectSpecApi";
import { ProjectPrintWindow } from "./ProjectPrintWindow";
import { NoticeLines } from "./NoticeLines";
import { ProjectWindow } from "./ProjectWindow";

// Редактор чертежа жгута — отдельным куском, вкладкой карточки проекта («Чертёж КБn»).
const HarnessPage = lazy(() => import("./HarnessPage").then((module) => ({ default: module.HarnessPage })));
// «Маршрут КБn» — холст маршрута позиции с чертежом, тоже отдельным куском (ядро поля жгута рисует карточки).
const HarnessRouteView = lazy(() => import("./HarnessRouteView"));

/** «Генератор» карточки проекта (SUPPLYMAP renderGen_ / mountGen_): сверху сборки проекта, ниже генератор выбранной.
    Открытие генератора ничего не пишет (PRJ-04): карточку ТК сборки заводит первое настоящее действие — ввод в форме
    (схема ПФ), «Сохранить черновик», «Выпустить» (`ensureCard` в панели генератора). */
function GenTab({ card, principal, index, pick, done, builtId, onBuiltChange, openDrawing }: {
  card: KitsetCard; openDrawing: (index: string) => void; principal: Principal; index: string; pick: (index: string) => void; done: (index: string) => void;
  builtId: string; onBuiltChange: (draftId: string) => void;
}) {
  const assembly = card.assemblies.find((item) => item.index === index);
  const known = assembly?.techcard?.card_id || "";
  // Заведённая из панели карточка: держится, пока открыта эта сборка, и не даёт панели пересоздаться, когда карточка проекта перечитается.
  const [made, setMade] = useState<ProjectTechcard | null>(null);
  const madeFor = made && made.project === card.project && made.item_index === index ? made : null;
  const { card: loaded, setCard: setLoaded, error: loadError } = useTechcard(madeFor ? "" : known);
  const blank = useMemo(() => (assembly && !known && !assembly.excluded
    ? pendingTechcard(card.project, assembly.index, assembly.name, card.calc_source) : null), [card.project, assembly?.index, assembly?.name, known, assembly?.excluded, card.calc_source]);  // eslint-disable-line react-hooks/exhaustive-deps
  const techcard = madeFor ?? (known ? loaded : blank);
  const onChange = useCallback((next: ProjectTechcard) => { setMade(next); setLoaded(next); }, [setLoaded]);
  const ensureCard = useCallback(async () => {
    const { card_id } = await kitsetsApi.openTechcard(card.project, index);
    return techcardsApi.get(card_id);
  }, [card.project, index]);
  // Одна-две сборки — генератор первой открывается сразу, без лишнего клика (аудит 10.10, ПР-10). Снятые с заказа не в счёт.
  const live = card.assemblies.filter((item) => !item.excluded);
  const first = !index && live.length > 0 && live.length <= 2 ? live[0].index : "";
  useEffect(() => { if (first) pick(first); }, [first]);  // eslint-disable-line react-hooks/exhaustive-deps
  return <div className="kit-pane">
    {card.assemblies.length > GEN_BUTTONS_MAX
      // Много КБ: выбор списком (как на вкладке «ТК»); тот же `pick`, что у кнопок, — форма генератора ведёт себя так же.
      ? <KbPicker assemblies={card.assemblies} value={index} pick={pick} what="Генератор" />
      : <div className="seg-tabs sub" role="tablist" aria-label="Сборка">{card.assemblies.map((item) =>
      // Снятая с заказа КБ — зачёркнута и не выбирается: генератор завёл бы ей техкарту.
      item.excluded
        ? <button key={item.index} role="tab" aria-selected={false} className="kb-off-tab" disabled title={`${item.index} снята с заказа: ${exclusionText(item.excluded)}`}>{item.index}</button>
        : <button key={item.index} role="tab" aria-selected={item.index === index} className={item.index === index ? "on" : ""} onClick={() => pick(item.index)}>{item.index}</button>)}</div>}
    {!index && !first && <div className="empty">{card.assemblies.length ? "Выберите сборку — генератор откроется здесь." : "В проекте нет сборок."}</div>}
    {assembly && <p className="kit-meta"><strong>{assembly.index}</strong> {assembly.name} · кол-во {assembly.run} · ТК: {assembly.techcard?.issued ? `готова, ревизия ${assembly.techcard.revision}` : assembly.techcard?.stages ? "черновик" : assembly.techcard ? "не собрана" : "нет"}{assembly.kd.some((document) => document.kind === "harness") && <> · <button className="link-button" onClick={() => openDrawing(assembly.index)}>Чертёж жгута</button></>}</p>}
    {loadError && <div className="error-banner" role="alert">{loadError}</div>}
    {index && !loadError && !techcard && !assembly?.excluded && <div className="empty">Читаю состав {index}…</div>}
    {assembly?.excluded && <div className="empty">{assembly.index} снята с заказа — генератор для неё не открывается.</div>}
    {techcard && !assembly?.excluded && <GeneratorPane key={`${card.project}:${index}`} card={techcard} principal={principal} onChange={onChange} ensureCard={ensureCard} builtId={builtId} onBuiltChange={onBuiltChange} onOpenDrawing={() => openDrawing(index)}
      onDone={(updated) => { if (updated.status === "Выдана") done(index); }} />}
  </div>;
}

/** «ТК КБn»: электронная ТК сборки (SUPPLYMAP renderTc_). «Пересобрать» ведёт в генератор этой сборки. */
function TcTab({ assembly, principal, rebuild, changed, builtId }: { assembly: KitsetAssembly; principal: Principal; rebuild: () => void; changed: () => void; builtId?: string }) {
  const { card, setCard, error } = useTechcard(assembly.techcard?.card_id || "");
  const setupUnits = useCardSetupUnits(assembly.techcard?.card_id || "");
  // «Открыть лист ТК»: тот же лист окном на всю ширину (карточки открываются окнами); вкладка остаётся рабочей.
  const [windowed, setWindowed] = useState(false);
  const [editing, setEditing] = useState(false);
  const [askClose, setAskClose] = useState(false);
  const dirty = useRef(false);
  if (error) return <div className="error-banner" role="alert">{error}</div>;
  if (!card) return <div className="empty">Загрузка техкарты…</div>;
  const onChange = (updated: ProjectTechcard) => { setCard(updated); changed(); };
  const close = () => { if (dirty.current) setAskClose(true); else setWindowed(false); };
  return <>
    {builtId && <PendingLesson draftId={builtId} />}
    <div hidden={windowed}><EtkSheet card={card} principal={principal} onRebuild={rebuild} setupUnits={setupUnits}
      headActions={card.document ? <button type="button" className="secondary small" aria-haspopup="dialog" onClick={() => setWindowed(true)}>Открыть лист ТК</button> : null}
      title={<><strong>{assembly.index}</strong> <span>{assembly.name}</span> <span className="muted">кол-во {assembly.run}</span></>}
      onChange={onChange} /></div>
    {windowed && <PageWindow label={`Лист ТК ${card.project} · ${card.item_index}`} size="table" close={close}>
      <div className="panel tc-window">
        {!editing && <EtkWindowHead card={card} close={close} />}
        <article className="project-etk tc-etk">
          <EtkSheet card={card} principal={principal} compactHead onRebuild={() => { dirty.current = false; setWindowed(false); rebuild(); }} setupUnits={setupUnits} onChange={onChange}
            onDirtyChange={(value) => { dirty.current = value; }} onEditingChange={setEditing} />
        </article>
      </div>
      {askClose && <PageWindow label="Несохранённые правки" size="confirm" close={() => setAskClose(false)}><div className="panel">
        <h2>Закрыть без сохранения?</h2>
        <p>В окне есть несохранённый ввод: если закрыть окно сейчас, он пропадёт.</p>
        <div className="form-actions">
          <button type="button" className="secondary danger-text" onClick={() => { dirty.current = false; setAskClose(false); setWindowed(false); }}>Закрыть без сохранения</button>
          <button type="button" className="primary" onClick={() => setAskClose(false)}>Вернуться к правке</button>
        </div>
      </div></PageWindow>}
    </PageWindow>}
  </>;
}

export function deleteSummary(res: KitsetDeleteResult) {
  const parts = [`спецификация ${res.deleted}`];
  for (const [name, count] of Object.entries(res.erp || {})) parts.push(`${name.toLowerCase()} ${count}`);
  if (res.cards?.cards) parts.push(`техкарты ${res.cards.cards}`);
  if (res.gp?.deleted) parts.push(`склад ГП ${res.gp.deleted}`);
  const card = `Удалено строк: ${parts.join(", ")}` + (res.gp?.kept ? `. На складе ГП осталось с движением: ${res.gp.kept}` : "")
    + (res.reserve_error ? `. Резерв ГРН вернулся не полностью: ${res.reserve_error}` : "");
  // Журнал проекта и хвосты без движения: итог по-русски собирает сервер («Удалено: 4 записи журнала проекта, …») —
  // тот же текст печатает команда purge_project_tails.
  const tails = [res.tails?.message, res.tails_error].filter(Boolean).join(" ");
  return tails ? `${card}. ${tails}` : card;
}

function kdPullSummary(result: KdPullResult): string {
  const parts: string[] = [];
  if (!result.attached.length && result.already_present) parts.push(`Новых файлов нет, уже были ${result.already_present}`);
  else {
    parts.push(`Вложено файлов: ${result.attached.length}`);
    if (result.already_present) parts.push(`уже были ${result.already_present}`);
  }
  if (result.assemblies_without_files.length) parts.push(`без файлов: ${result.assemblies_without_files.join(", ")}`);
  if (result.assemblies_without_designation?.length) parts.push(`нет децимального номера в названии: ${result.assemblies_without_designation.join(", ")}`);
  if (result.files_unmatched.length) parts.push(`не к чему привязать: ${result.files_unmatched.join(", ")}`);
  if (result.failed.length) parts.push(`не загружены: ${result.failed.join(", ")}`);
  if (result.changed?.length) parts.push(`изменены на Диске (не заменены): ${result.changed.join(", ")}`);
  return parts.join("; ");
}

const DELETE_TEXT = "Проект уйдёт целиком: состав и спецификация, сам проект в реестре ERP, его журнал в плане "
  + "(блокеры, дедлайны, отметки), черновики техкарт и строки склада готовой продукции. С ним уйдёт всё, по чему ещё не было движения: запросы на "
  + "комплектацию без выдачи (резерв вернётся на склад), производственные задания без отмеченной работы, заявки, "
  + "ещё не взятые в закупку. Восстановить можно повторной загрузкой из расчёта — кроме черновиков техкарт, правок количеств, "
  + "брака, наименований и привязок ГРН: они пропадут. Останутся файлы КД (вернутся, если завести проект снова) и то, по "
  + "чему движение уже было: выдача со склада, собранный комплект, работа в цеху или задание, отданное в ЖУК, заявка в "
  + "закупке, приход или отгрузка готовой продукции. После удаления будет видно, что осталось и почему.";

type Tab = "now" | "sostav" | "supply" | "spec" | "gen" | "history" | `tc:${string}` | `hn:${string}` | `rt:${string}`;

const TABS = /^(now|sostav|supply|spec|gen|history|(tc|hn|rt):.+)$/;

/** Одна вкладка на все КБ (PRJ-18): «ТК», «Чертёж», «Маршрут»; какая КБ открыта — в адресе (`tab=tc:5`) и в выборе КБ над содержимым. */
const KB_TABS = [["tc", "ТК"], ["hn", "Чертёж"], ["rt", "Маршрут"]] as const;

/** До стольких КБ в «Генераторе» остаются кнопки, больше — список. */
const GEN_BUTTONS_MAX = 8;

/** Выбор КБ над вкладкой «ТК» / «Чертёж» / «Маршрут»: при одной КБ молчит (выбирать нечего), при многих — список «КБ5 · название». */
function KbPicker({ assemblies, value, pick, what }: { assemblies: KitsetAssembly[]; value: string; pick: (index: string) => void; what: string }) {
  if (assemblies.length < 2) return null;
  const at = assemblies.findIndex((item) => item.index === value);
  return <div className="kb-picker">
    <label>КБ <select aria-label={`КБ для вкладки «${what}»`} value={value} onChange={(event) => pick(event.target.value)}>
      {at < 0 && <option value={value}>{value || "Выберите КБ"}</option>}
      {assemblies.map((item) => item.excluded
        ? <option key={item.index} value={item.index} disabled title={`${item.index} снята с заказа: ${exclusionText(item.excluded)}`}>{item.index} · {item.name} — снята с заказа</option>
        : <option key={item.index} value={item.index}>{item.index} · {item.name}</option>)}
    </select></label>
    <span className="muted">{at >= 0 ? `${at + 1} из ${assemblies.length}` : `${assemblies.length} КБ`}</span>
  </div>;
}

export function KitsetCardView({ project, principal, canEdit, canRequest, back = backToProjects }: {
  project: string; principal: Principal; canEdit: boolean; canRequest: boolean; back?: (result?: Flash) => void;
}) {
  const [genIndex, setGenIndex] = useState("");
  // Собрано по черновику с чертежа, урок не записан: по индексу сборки, переживает переход «Генератор» → «ТК КБn».
  const [builtDrafts, setBuiltDrafts] = useState<Record<string, string>>({});
  const [card, setCard] = useState<KitsetCard | null>(null);
  const [missing, setMissing] = useState(false);
  // Вкладка — в адресе (`&tab=spec`): F5 и ссылка открывают ту же вкладку.
  const [tab, setTabState] = useState<Tab>(() => {
    // Старые ссылки на «Журнал» и «Трек» ведут в «Историю».
    const wanted = ["journal", "track"].includes(projectsPlace().tab) ? "history" : projectsPlace().tab;
    return (TABS.test(wanted) ? wanted : "now") as Tab;
  });
  // Какая КБ открыта на вкладках «ТК», «Чертёж», «Маршрут»: при возврате на вкладку — та же КБ.
  const lastKb = useRef<Record<string, string>>({});
  const showTab = (next: Tab) => { const [kind, index] = next.split(/:(.*)/); if (index) lastKb.current[kind] = index; setTabState(next); setCardTabInUrl(project, next === "now" ? "" : next); };
  // «Снабжение» сразу после правки «Спецификации» читается после её очереди сохранений (ревью #1463).
  const setTab = (next: Tab) => {
    if (next === "supply") void specSaves.idle(card?.project ?? project).then(() => showTab(next)); else showTab(next);
  };
  // «Спецификация», раз открытая, остаётся смонтированной (скрытой): её очередь и несохранённые строки переживают смену вкладки.
  const specOpened = useRef(false);
  if (tab === "spec") specOpened.current = true;
  // «Где сейчас» и строка фактов (UX 09.12.2026): срок, осталось, изготовлено / отгружено, строка на каждую КБ.
  const [now, setNow] = useState<ProjectNow | null>(null);
  // Доставка по КБ — только тому, кому открыта отгрузка (как на доске приёмки).
  const seesShipping = canSee(principal, "shipping") || canSee(principal, "shipping_goods");
  const managesShipping = canAct(principal, "shipping") || canAct(principal, "shipping_goods");
  const [delivery, setDelivery] = useState<ItemAddressee[] | null>(null);
  const [kitLeft, setKitLeft] = useState<number | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [requesting, setRequesting] = useState(false);
  const [permitting, setPermitting] = useState(false);
  const [issuing, setIssuing] = useState(false);
  const [deadlineOpen, setDeadlineOpen] = useState(false);
  const [deliveryOpen, setDeliveryOpen] = useState(false);
  // «Генератор» — редактор техкарты технолога: только с правом на него (PJ-CARD PRJ-03 / F-02 / M4).
  const canGen = canSee(principal, "tcgen");
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [warning, setWarning] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  // Окно «удалить нельзя»: причина — в окне, а не в подсказке (на планшете наведения нет).
  const [heldOpen, setHeldOpen] = useState(false);
  const [folderOpen, setFolderOpen] = useState(false);
  const [folderFinding, setFolderFinding] = useState(false);
  const [pullingKd, setPullingKd] = useState(false);
  const [printing, setPrinting] = useState(false);

  /** «Папка?»: сервер находит папку проекта по ссылке на расчёт (файл расчёта лежит в ней) и сохраняет ссылку. */
  async function findFolder() {
    if (folderFinding) return;
    setFolderFinding(true); setError("");
    try { setCard((await kitsetsApi.folderFromCalc(project)).card); }
    catch (reason) { setError(message(reason, "Папка не найдена")); }
    finally { setFolderFinding(false); }
  }

  async function pullKd() {
    if (!card || pullingKd) return;
    setPullingKd(true); setError(""); setNote("");
    try {
      const result = await kitsetsApi.pullKd(card.project);
      setCard(result.card);
      setNote(kdPullSummary(result.res));
    } catch (reason) { setError(message(reason, "Не удалось подтянуть КД")); }
    finally { setPullingKd(false); }
  }

  /* kitRefresh: перечитать расчёт по сохранённой ссылке. Номер карточки передаётся явно: в ячейке расчёта он бывает
     короче («720К.»), и обновление завело бы рядом вторую карточку. */
  async function refresh() {
    if (!card || refreshing) return;
    setRefreshing(true); setError(""); setWarning("");
    try {
      const { res } = await kitsetsApi.load({ url: card.calc_source, number: card.project });
      setWarning([...(res.notes ?? []), res.reserve_error && `Резерв ГРН пересчитан не полностью: ${res.reserve_error}`].filter(Boolean).join("\n"));
      await load();
    } catch (reason) { setError(message(reason, "Расчёт не прочитан")); }
    finally { setRefreshing(false); }
  }

  async function load() {
    try { setCard(await kitsetsApi.get(project)); setMissing(false); }
    catch (reason) {
      // 404 «gone»: проекта с таким номером в ERP нет — удалён или номер в ссылке не тот. Без автоперехода: человек
      // читает, что случилось, и сам идёт к списку (аудит 10.10).
      if (gone(reason)) { setCard(null); setMissing(true); }
      else setError(message(reason, "Не удалось открыть проект"));
    }
  }
  useEffect(() => { void load(); }, [project]);

  /** Факты «Где сейчас», доставка КБ и сколько КБ ещё не ушло на комплектацию — после каждой правки карточки. */
  async function loadNow() {
    try { setNow(await projectNowApi.now(project)); }
    catch (reason) { if (!gone(reason)) setError(message(reason, "Не удалось прочитать, где сейчас проект")); }
    if (seesShipping) shippingApi.itemAddressees(project).then((result) => setDelivery(result.items ?? [])).catch(() => setDelivery(null));
    if (canEdit) kitsetsApi.issueState(project)
      .then((result) => setKitLeft((result.assemblies ?? []).filter((item) => !item.request && item.has_items && !item.nothing_to_pick).length))
      .catch(() => setKitLeft(null));
    setRefreshKey((key) => key + 1);
  }
  /** Карточка и «Где сейчас» вместе: отправка на комплектацию версию карточки не меняет, без этого «не отправлена» держится до F5 (PRJ-05). */
  async function reloadAll() { await load(); await loadNow(); }
  useEffect(() => { if (card) void loadNow(); }, [card?.version, card?.status, card?.blocker, card?.deadline]);  // eslint-disable-line react-hooks/exhaustive-deps

  /** Удаление после подтверждения в окне: итог уходит баннером в список проектов. */
  async function remove() {
    try {
      const result = await kitsetsApi.remove(project);
      back({ text: `Проект «${project}» удалён. ${deleteSummary(result.res)}`, tone: result.res.reserve_error ? "warn" : "ok" });
    } catch (reason) {
      // Отказ (ЭТК выдали, пока карточка была открыта): текст сервера показывает окно, карточка перечитывается — в меню уже причина.
      if (reason instanceof ApiError && reason.status === 409) void load();
      if (!gone(reason)) throw reason;
      back({ text: `Проекта «${project}» в ERP уже нет — список обновлён.`, tone: "ok" });
    }
  }

  function openGen(index: string) {
    // Снятая с заказа КБ ничего не открывает. Без генератора щелчок по КБ открывает её выданную ТК, если она есть.
    const assembly = card?.assemblies.find((item) => item.index === index);
    if (assembly?.excluded) return;
    if (canGen) { setGenIndex(index); setTab("gen"); return; }
    if (assembly?.techcard && assembly.techcard.stages > 0) setTab(`tc:${index}`);
  }

  const toList = <button className="secondary small" onClick={() => back()}>← Проекты</button>;
  if (missing) return <section className="page projects-page">
    <header className="page-head">{toList}<h1>{project}</h1></header>
    <div className="warning-inline kit-missing" role="alert">
      <p>Проекта «{project}» в ERP нет: его удалили или в ссылке другой номер.</p>
      <div className="page-actions">
        <button className="primary small" onClick={() => back()}>К списку проектов</button>
        <button className="secondary small" onClick={() => { setMissing(false); void load(); }}>Проверить ещё раз</button>
      </div>
    </div>
  </section>;
  if (!card) return <section className="page projects-page">
    <header className="page-head">{toList}<h1>{project}</h1></header>
    {error ? <div className="error-banner" role="alert">{error}</div> : <div className="empty">Загрузка…</div>}
  </section>;

  // КБ, снятые с заказа, остаются в карточке зачёркнутыми, но вкладок ТК / чертежа / маршрута у них нет: работы по ним не будет.
  const liveAssemblies = card.assemblies.filter((assembly) => !assembly.excluded);
  const offIndex = (index: string) => Boolean(card.assemblies.find((assembly) => assembly.index === index)?.excluded);
  const tcTabs = liveAssemblies.filter((assembly) => assembly.techcard && assembly.techcard.stages > 0);
  const hnAssemblies = liveAssemblies.filter((assembly) => assembly.kd.some((document) => document.kind === "harness"));
  const tabs: Array<[Tab, string]> = [
    ["now", "Где сейчас"], ["sostav", "Состав"], ["spec", "Спецификация"], ["supply", "Снабжение"],
    ...(canGen ? [["gen", "Генератор"] as [Tab, string]] : []),
    ...(tcTabs.length || tab.startsWith("tc:") ? [[`tc:${tab.startsWith("tc:") ? tab.slice(3) : lastKb.current.tc || tcTabs[0]?.index || ""}` as Tab, "ТК"] as [Tab, string]] : []),
    // «Чертёж КБn» — редактор жгута в карточке: вкладка есть у позиции с привязанным чертежом и пока она открыта.
    // «Маршрут КБn» — рядом с чертежом: карточки полуфабрикатов, построенные по нему.
    ...(hnAssemblies.length || tab.startsWith("hn:") || tab.startsWith("rt:")
      ? [[`hn:${tab.startsWith("hn:") ? tab.slice(3) : lastKb.current.hn || hnAssemblies[0]?.index || ""}` as Tab, "Чертёж"], [`rt:${tab.startsWith("rt:") ? tab.slice(3) : lastKb.current.rt || hnAssemblies[0]?.index || ""}` as Tab, "Маршрут"]] as Array<[Tab, string]> : []),
    // «Журнал» и «Трек» — одна «История» (UX 09.12.2026): записи проекта и события разделов.
    ["history", `История${card.journal?.length ? ` · ${card.journal.length}` : ""}`],
  ];
  const blockerInfo = card.blocker_info;

  const closed = Boolean(now?.terminal) || (card.terminals ?? []).includes(card.status);
  const waitingPack = (now?.kbs ?? []).reduce((sum, kb) => sum + (Number(kb.waiting_pack) || 0), 0);
  const printable = canSee(principal, "print", "edit") && liveAssemblies.some((assembly) => assembly.kd.some((document) => document.kind !== "harness" && document.kind !== "harness_unlinked"));
  /* Одна главная кнопка следующего шага (макет manager 02): готовое лежит на складе ГП — «Заявка на отгрузку»; КБ ещё не
     ушли на комплектацию — «Отправить на комплектацию»; иначе главной кнопки нет — всё остальное в «Ещё ▾». */
  // Все живые КБ уже «набрана» или дальше (по этапам из карточки): отправлять на комплектацию нечего — кнопка не главная, остаётся в «Ещё ▾».
  const pickedRank = card.stages.indexOf("КБ набрана");
  const allPicked = pickedRank >= 0 && liveAssemblies.length > 0
    && liveAssemblies.every((assembly) => card.stages.indexOf(assembly.stage?.status ?? "") >= pickedRank);
  const primary = closed ? null
    : managesShipping && waitingPack > 0 ? { label: "Заявка на отгрузку", run: () => setRequesting(true) }
    : canEdit && !allPicked && kitLeft !== null && kitLeft > 0 ? { label: "Отправить на комплектацию", run: () => setIssuing(true) }
    : null;
  const more: MoreItem[] = [
    ...(printable ? [{ label: "Печать чертежей…", run: () => setPrinting(true) }] : []),
    ...(card.calc_source ? [{ label: "Открыть расчёт", href: card.calc_source }] : []),
    ...(card.folder_url ? [{ label: "Открыть папку проекта", href: card.folder_url }]
      : canEdit && card.calc_source ? [{ label: folderFinding ? "Ищу папку…" : "Найти папку по расчёту", run: () => void findFolder(), disabled: folderFinding }] : []),
    ...(canEdit && (card.calc_source || card.folder_url) ? [{ label: pullingKd ? "Подтягиваю КД…" : "Подтянуть КД из папки", run: () => void pullKd(), disabled: pullingKd }] : []),
    ...(canEdit && card.calc_source ? [{ label: refreshing ? "Читаю расчёт…" : "Обновить из расчёта", run: () => void refresh(), disabled: refreshing }] : []),
    ...(canRequest && card.calc_source ? [{ label: "Оформить заявку из расчёта", run: () => openSection("newrequest", { calc_url: card.calc_source, calc_project: card.project }) }] : []),
    ...(canEdit && primary?.label !== "Отправить на комплектацию" && kitLeft ? [{ label: "Отправить на комплектацию…", run: () => setIssuing(true) }] : []),
    ...(managesShipping && primary?.label !== "Заявка на отгрузку" && !closed ? [{ label: "Заявка на отгрузку…", run: () => setRequesting(true) }] : []),
    ...(canEdit ? [{ label: "Ссылка на папку проекта…", run: () => setFolderOpen(true) }] : []),
    // Удаление — только там, где пройдёт: сервер заранее говорит, что держит проект. Старый ответ без этих полей — как раньше, решает сервер.
    ...(!canEdit ? [] : card.delete_holds?.length
      ? [{ label: `Удалить нельзя — держит: ${card.delete_holds.join(", ")}`, run: () => setHeldOpen(true), muted: true }]
      : [{ label: "Удалить проект…", run: () => setDeleting(true), danger: true }]),
  ];

  /* Шапка (макет manager 02): «← Проекты», номер, этап с отметками, справа «Ещё ▾» и одна главная кнопка; под ней строка
     фактов, первая вкладка — «Где сейчас». Всё, что раньше было кнопками и ссылками шапки, — в «Ещё ▾». */
  return <section className="page projects-page kit-card">
    <header className="page-head kit-head">{toList}<h1>{card.project}</h1>
      <ProjectStatus project={card.project} status={card.status} blocker={card.blocker} canEdit={canEdit}
        tcReady={card.tc_ready} kitPicked={card.kit_picked} tcManual={card.tc_manual} kitManual={card.kit_manual}
        stages={card.stages} terminals={card.terminals} blockers={card.blockers} onChanged={setCard} onError={setError} />
      <span className="kit-head-end">
        {more.length > 0 && <CardMoreMenu project={card.project} items={more} />}
        {primary && <button type="button" className="primary" onClick={primary.run}>{primary.label}</button>}
      </span>
    </header>
    <ProjectFactsStrip now={now} customer={card.customer} delivery={seesShipping ? delivery : null} principal={principal}
      openGenerator={canGen ? () => setTab("gen") : undefined}
      editDeadline={canEdit ? () => setDeadlineOpen(true) : undefined}
      editDelivery={managesShipping && delivery?.length ? () => setDeliveryOpen(true) : undefined} />
    {blockerInfo && <p className="kit-blocker"><StatusChip status={blockerInfo.type} /> <span>с {formatDay(blockerInfo.since)} · {blockerInfo.text} — {blockerInfo.who}</span></p>}
    {note && <div className="kit-actions"><span className="muted" role="status">{note}</span></div>}
    {folderOpen && <FolderDialog project={card.project} current={card.folder_url || ""} onClose={() => setFolderOpen(false)}
      onSaved={(next) => { setCard(next); setFolderOpen(false); }} />}
    {printing && <ProjectPrintWindow project={card.project} close={() => setPrinting(false)} />}
    {deadlineOpen && <DeadlineWindow project={card.project} current={now?.deadline ?? card.deadline} close={() => setDeadlineOpen(false)} saved={load} />}
    {deliveryOpen && delivery && <ItemDeliveryWindow project={card.project} items={delivery} close={() => setDeliveryOpen(false)} onSaved={loadNow} />}
    {requesting && <ShipmentRequestWindow initialProject={card.project} close={() => setRequesting(false)} reload={() => void loadNow()} />}
    {permitting && <PackingPermissionWindow project={card.project} editable={managesShipping} close={() => setPermitting(false)} saved={loadNow} />}
    {issuing && <IssueKitWindow project={card.project} deadline={now?.deadline ?? card.deadline} close={() => setIssuing(false)} done={(text, reserveError) => {
      setIssuing(false); setNote(text);
      setWarning(reserveError ? `Резерв ГРН пересчитан не полностью: ${reserveError}` : "");
      void reloadAll();
    }} />}
    {deleting && <DeleteProjectDialog project={card.project} remove={remove} onClose={() => setDeleting(false)} />}
    {heldOpen && <ProjectWindow title={`Проект ${card.project} удалить нельзя`} label={`Проект ${card.project} удалить нельзя`}
      close={() => setHeldOpen(false)} onSubmit={() => setHeldOpen(false)}>
      <p className="pw-refusal">{card.delete_refusal}</p>
    </ProjectWindow>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {warning && <div className="warning-banner" role="alert"><NoticeLines text={warning} /></div>}
    <div className="seg-tabs" role="tablist">
      {tabs.map(([key, label]) => { const on = KB_TABS.some(([kind]) => key.startsWith(`${kind}:`) && tab.startsWith(`${kind}:`)) || tab === key;
        return <button key={label} role="tab" aria-selected={on} className={on ? "on" : ""} onClick={() => setTab(key)}>{label}</button>; })}
    </div>
    {tab === "now" && (now ? <ProjectNowTab now={now} canManage={managesShipping} permitPacking={() => setPermitting(true)} refreshKey={refreshKey} />
      : <div className="empty">Загрузка…</div>)}
    {tab === "sostav" && <SostavTab card={card} canEdit={canEdit} reload={load} setNote={setNote} setError={setError} setWarning={setWarning} openGen={openGen} openTc={(index) => setTab(`tc:${index}`)} openDrawing={(index) => setTab(`hn:${index}`)} />}
    {tab === "supply" && <SupplyTab project={card.project} canOrder={canEdit && canRequest} deadline={card.deadline}
      canSeeStock={canSee(principal, "warehouse") || canSee(principal, "fulfillment", "edit")} />}
    {specOpened.current && <div hidden={tab !== "spec"}>
      <SpecTab card={card} canEdit={canEdit} setNote={setNote} setWarning={setWarning} reload={reloadAll} />
    </div>}
    {tab === "gen" && canGen && <GenTab card={card} principal={principal} openDrawing={(index) => setTab(`hn:${index}`)} index={genIndex} pick={setGenIndex} builtId={builtDrafts[genIndex] || ""}
      onBuiltChange={(id) => setBuiltDrafts((current) => ({ ...current, [genIndex]: id }))}
      done={(index) => { void load(); setTab(`tc:${index}`); setNote(`Техкарта ${index} готова — открыта вкладка «ТК ${index}».`); }} />}
    {tab === "history" && <>
      <JournalTab card={card} canEdit={canEdit} changed={setCard} />
      <h2 className="kit-history-head">События разделов</h2>
      <ProjectTrack project={card.project} />
    </>}
    {/* Чертёж и маршрут снятой КБ (старая ссылка) не открываются: редактор завёл бы по ней работу. */}
    {(tab.startsWith("hn:") || tab.startsWith("rt:")) && offIndex(tab.slice(3)) && <div className="empty">{tab.slice(3)} снята с заказа — чертёж и маршрут здесь не открываются.</div>}
    {tab.startsWith("hn:") && <KbPicker assemblies={hnAssemblies} value={tab.slice(3)} what="Чертёж" pick={(index) => setTab(`hn:${index}`)} />}
    {tab.startsWith("rt:") && <KbPicker assemblies={hnAssemblies} value={tab.slice(3)} what="Маршрут" pick={(index) => setTab(`rt:${index}`)} />}
    {tab.startsWith("hn:") && !offIndex(tab.slice(3)) && <div className="kit-pane kit-pane-harness">
      <Suspense fallback={<div className="empty">Загрузка редактора…</div>}>
        <HarnessPage key={tab} project={card.project} index={tab.slice(3)} canEdit={canEdit}
          onBack={() => { setTab("sostav"); void load(); }} />
      </Suspense>
    </div>}
    {tab.startsWith("rt:") && !offIndex(tab.slice(3)) && <div className="kit-pane kit-pane-route">
      <Suspense fallback={<div className="empty">Загрузка маршрута…</div>}>
        <HarnessRouteView key={tab} project={card.project} index={tab.slice(3)} canEdit={canEdit} onOpenDrawing={() => setTab(`hn:${tab.slice(3)}`)} />
      </Suspense>
    </div>}
    {tab.startsWith("tc:") && (() => {
      const assembly = card.assemblies.find((item) => `tc:${item.index}` === tab);
      const picker = <KbPicker assemblies={tcTabs} value={tab.slice(3)} what="ТК" pick={(index) => setTab(`tc:${index}`)} />;
      if (assembly?.excluded) return <>{picker}<div className="empty">{assembly.index} снята с заказа — её техкарта здесь не открывается.</div></>;
      if (!assembly?.techcard) return <>{picker}<div className="empty">Сборка не найдена.</div></>;
      return <>{picker}<div className="kit-pane"><TcTab key={assembly.techcard.card_id} assembly={assembly} principal={principal} rebuild={() => openGen(assembly.index)} changed={() => void load()} builtId={builtDrafts[assembly.index]} /></div></>;
    })()}
  </section>;
}

/** Пункт «Ещё ▾»: действие или ссылка (открывается в новой вкладке); `danger` — последним, красным; `muted` — не действие, а
 *  причина, почему его нет: серым, по щелчку — окно с полным текстом. */
type MoreItem = { label: string; run?: () => void; href?: string; disabled?: boolean; danger?: boolean; muted?: boolean };

/** «Ещё ▾» карточки проекта: всё, что не главная кнопка, — печать, расчёт, папка, КД, заявки и последним, красным,
 *  «Удалить проект…». Пункт показан только если действие доступно; у проекта с выданными ЭТК на месте удаления — что его держит. */
function CardMoreMenu({ project, items }: { project: string; items: MoreItem[] }) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    focusFirstMenuItem(list.current);
    const outside = (event: MouseEvent) => { if (root.current && !root.current.contains(event.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", outside);
    return () => document.removeEventListener("mousedown", outside);
  }, [open]);
  return <div className="more-menu kit-more" ref={root} onKeyDown={(event) => {
    if (event.key !== "Escape" || !open) return;
    setOpen(false);
    root.current?.querySelector<HTMLButtonElement>(".more-menu-trigger")?.focus();
  }}>
    <button type="button" className="secondary more-menu-trigger" aria-haspopup="menu" aria-expanded={open}
      aria-label={`Ещё действия с проектом ${project}`} onClick={() => setOpen((value) => !value)}>Ещё ▾</button>
    {open && <div className="more-menu-list" role="menu" ref={list} onKeyDown={(event) => menuArrowKeys(list.current, event)}>
      {items.map((item) => item.href
        ? <a key={item.label} role="menuitem" href={item.href} target="_blank" rel="noopener" onClick={() => setOpen(false)}>{item.label}</a>
        : <button key={item.label} type="button" role="menuitem" className={item.danger ? "kit-more-danger" : undefined} disabled={item.disabled}
          onClick={() => { setOpen(false); item.run?.(); }}>{item.muted ? <span className="muted">{item.label}</span> : item.label}</button>)}
    </div>}
  </div>;
}

/** Ссылка на папку проекта: поле адреса, «Сохранить» (пусто — то же, что убрать) и «Убрать ссылку», если она задана. */
export function folderUrlError(value: string) {
  const url = value.trim();
  if (!url) return "";
  if (url.length > 1024) return "Ссылка длиннее 1024 символов.";
  try {
    const parsed = new URL(url);
    if ((parsed.protocol === "http:" || parsed.protocol === "https:") && !/\s/.test(url)) return "";
  } catch { /* не адрес */ }
  return "Введите ссылку, начинающуюся с http:// или https://";
}

export function FolderDialog({ project, current, onSaved, onClose }: {
  project: string; current: string; onSaved: (card: KitsetCard) => void; onClose: () => void;
}) {
  const [value, setValue] = useState(current);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [removing, setRemoving] = useState(false);
  async function submit(url: string) {
    if (busy) return;
    const invalid = folderUrlError(url);
    if (invalid) { setError(invalid); setRemoving(false); return; }
    setBusy(true); setError("");
    try { onSaved((await kitsetsApi.setFolder(project, url.trim())).card); }
    catch (reason) { setError(message(reason, "Не удалось сохранить ссылку")); setBusy(false); setRemoving(false); }
  }
  return <ProjectWindow title={`Папка проекта ${project}`} label={`Папка проекта ${project}`} busy={busy} close={onClose}
    dirty={value.trim() !== current.trim()} onSubmit={() => void submit(value)}
    primary={{ label: busy ? "Сохраняю…" : "Сохранить ссылку", disabled: value.trim() === current.trim() }}
    danger={current ? <button type="button" className="danger" disabled={busy} onClick={() => setRemoving(true)}>Убрать ссылку</button> : undefined}
    confirming={removing ? { text: "Ссылка на папку уйдёт из карточки проекта. Саму папку это не удалит.", verb: "Убрать ссылку", run: () => void submit(""), back: () => setRemoving(false) } : null}>
    <label>Ссылка на папку
      <input type="url" autoFocus value={value} placeholder="https://…" aria-invalid={Boolean(error)} onChange={(event) => { setValue(event.target.value); setError(""); }} />
      {error && <span className="pw-field-error" role="alert">{error}</span>}
    </label>
  </ProjectWindow>;
}

/** Подтверждение удаления проекта: что уйдёт и что останется (DELETE_TEXT), красная кнопка с номером проекта; фокус —
 *  на «Отмена», Enter по ошибке ничего не удаляет. Отказ сервера (409) — его текстом как есть, кнопки удаления больше нет. */
function DeleteProjectDialog({ project, remove, onClose }: { project: string; remove: () => Promise<void>; onClose: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [refused, setRefused] = useState(false);
  async function submit() {
    if (busy) return;
    setBusy(true); setError("");
    try { await remove(); }
    catch (reason) {
      setRefused(reason instanceof ApiError && reason.status === 409);
      setError(message(reason, "Не удалось удалить проект")); setBusy(false);
    }
  }
  const label = refused ? `Проект ${project} не удалён` : `Удалить проект ${project}`;
  return createPortal(<div className="dialog-overlay" onKeyDown={(event) => { if (event.key === "Escape" && !busy) { event.stopPropagation(); onClose(); } }}
    onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onClose(); }}>
    <div className="move-dialog panel kit-delete-dialog" role="dialog" aria-modal="true" aria-label={label}>
      <h2>{refused ? label : `${label}?`}</h2>
      {!refused && <p className="page-sub">{DELETE_TEXT}</p>}
      {error && <div className="error-banner" role="alert">{error}</div>}
      <div className="move-actions page-actions">
        {!refused && <button type="button" className="danger" disabled={busy} onClick={() => void submit()}>{busy ? "Удаляю…" : `Удалить проект ${project}`}</button>}
        {/* key: после отказа красной кнопки нет — фокус встаёт на новую «Закрыть», Esc продолжает работать. */}
        <button key={refused ? "close" : "cancel"} type="button" className="secondary" autoFocus disabled={busy} onClick={onClose}>{refused ? "Закрыть" : "Отмена"}</button>
      </div>
    </div>
  </div>, document.body);
}

/** Запись смены этапа: сервер уже пишет «В работе → Отгружено · пропущены: КБ на складе · причина: …». Старая запись без
 *  «→» (этап поставили до истории) собирается из значения и причины. */
export function journalText(event: KitsetJournalEvent) {
  if (event.kind !== "stage" || event.text.includes("→")) return event.text;
  const parts = [`${event.from_value ? `${event.from_value} → ` : ""}${event.value === "авто" ? "Авто" : event.value}`];
  const reason = event.reason || event.text;
  if (reason) parts.push(`причина: ${reason}`);
  return parts.join(" · ");
}

/** Журнал проекта в карточке — то, что раньше было только в нижней панели «Производственного плана»:
 *  комментарий, дедлайн и история (блокеры, этапы, проверка ТК, статус). Блокер и статус — меню статуса в шапке. */
function JournalTab({ card, canEdit, changed }: { card: KitsetCard; canEdit: boolean; changed: (card: KitsetCard) => void }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const valid = Boolean(text.trim());

  async function submit() {
    if (busy || !valid) return;
    setBusy(true); setError("");
    try {
      const result = await kitsetsApi.journal(card.project, { kind: "note", text, deadline: null });
      setText(""); changed(result.card);
    } catch (reason) { setError(message(reason, "Запись не добавлена")); }
    finally { setBusy(false); }
  }

  const events = card.journal || [];
  return <div className="kit-pane kit-journal">
    {/* Комментарий сверху, Enter записывает; дедлайн правится из строки фактов (окно «Дедлайн»). */}
    {canEdit && <form className="kit-journal-form" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <AutoTextarea aria-label="Комментарий" maxRows={4} multiline placeholder="что происходит с проектом" value={text} onChange={setText}
        onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); void submit(); } }} />
      <button type="submit" className="secondary small" disabled={busy || !valid}>Записать комментарий</button>
    </form>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    <ul className="kit-journal-list">
      {events.map((event) => <li key={event.id}>
        <time>{formatMoment(event.occurred_at)}</time>
        {/* Смена тиража — запись «Комментарий» с `field = "run"` (сервер `run_journal`): заголовок «Тираж · КБ1». */}
        <b>{event.field === "run" ? `Тираж · ${event.item_index}` : <>{event.kind}{event.blocker ? ` · ${event.blocker}` : ""}{event.item_index ? ` · ${event.item_index}` : ""}{event.kind === "stage" ? "" : event.value ? ` · ${event.value}` : ""}</>}</b>
        <span>{journalText(event)}</span><small>{event.who}</small>
      </li>)}
      {!events.length && <li className="empty">Записей пока нет.</li>}
    </ul>
  </div>;
}
