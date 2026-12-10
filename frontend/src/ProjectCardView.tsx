import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import {
  failureText,
  kitsetsApi,
  type KitsetAssembly,
  type KitsetCard,
  type KitsetDeleteResult,
  type KitsetJournalEvent,
  type KdPullResult,
  type Principal,
} from "./api";
import { canSee } from "./navigation";
import { PendingLesson } from "./AssemblyDrafts";
import { EtkSheet, GeneratorPane, useCardSetupUnits, useTechcard } from "./ProjectEtk";
import { AutoTextarea } from "./AutoTextarea";
import { formatDay, formatMoment } from "./format";
import { StatusChip } from "./StatusChip";
import { ProjectStatus } from "./ProjectStatus";
import { ProjectTrack } from "./ProjectTrack";
import { backToProjects, message, gone, openSection, projectsPlace, setCardTabInUrl, type Flash } from "./projectsShared";
import { SostavTab } from "./ProjectSostavTab";
import { SupplyTab } from "./ProjectSupplyTab";
import { SpecTab } from "./ProjectSpecTab";
import { ProjectPrintWindow } from "./ProjectPrintWindow";

// Редактор чертежа жгута — отдельным куском, вкладкой карточки проекта («Чертёж КБn»).
const HarnessPage = lazy(() => import("./HarnessPage").then((module) => ({ default: module.HarnessPage })));
// «Маршрут КБn» — холст маршрута позиции с чертежом, тоже отдельным куском (ядро поля жгута рисует карточки).
const HarnessRouteView = lazy(() => import("./HarnessRouteView"));

/** «Генератор» карточки проекта (SUPPLYMAP renderGen_ / mountGen_): сверху сборки проекта, ниже генератор выбранной.
    Карточку ТК сборки заводит открытие генератора (kitsetsApi.openTechcard). */
function GenTab({ card, principal, index, pick, done, builtId, onBuiltChange, openDrawing }: {
  card: KitsetCard; openDrawing: (index: string) => void; principal: Principal; index: string; pick: (index: string) => void; done: (index: string) => void;
  builtId: string; onBuiltChange: (draftId: string) => void;
}) {
  const [cardId, setCardId] = useState("");
  const [error, setError] = useState("");
  const { card: techcard, setCard: setTechcard, error: loadError } = useTechcard(cardId);
  const assembly = card.assemblies.find((item) => item.index === index);
  const known = assembly?.techcard?.card_id || "";
  // Одна-две сборки — генератор первой открывается сразу, без лишнего клика (аудит 10.10, ПР-10).
  const first = !index && card.assemblies.length > 0 && card.assemblies.length <= 2 ? card.assemblies[0].index : "";
  useEffect(() => { if (first) pick(first); }, [first]);  // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    let live = true;
    setError("");
    // Карточка ТК уже есть — открываем сразу; нет — «Генератор» заводит её первым открытием.
    setCardId(known);
    if (!index || known) return;
    kitsetsApi.openTechcard(card.project, index)
      .then((result) => { if (live) setCardId(result.card_id); })
      .catch((reason) => { if (live) setError(failureText(reason, "Генератор не открылся")); });
    return () => { live = false; };
  }, [card.project, index, known]);
  return <div className="kit-pane">
    <div className="seg-tabs sub" role="tablist" aria-label="Сборка">{card.assemblies.map((item) =>
      <button key={item.index} role="tab" aria-selected={item.index === index} className={item.index === index ? "on" : ""} onClick={() => pick(item.index)}>{item.index}</button>)}</div>
    {!index && !first && <div className="empty">{card.assemblies.length ? "Выберите сборку — генератор откроется здесь." : "В проекте нет сборок."}</div>}
    {assembly && <p className="kit-meta"><strong>{assembly.index}</strong> {assembly.name} · кол-во {assembly.run} · ТК: {assembly.techcard?.issued ? `готова, ревизия ${assembly.techcard.revision}` : assembly.techcard?.stages ? "черновик" : assembly.techcard ? "не собрана" : "нет"}{assembly.kd.some((document) => document.kind === "harness") && <> · <button className="link-button" onClick={() => openDrawing(assembly.index)}>Чертёж жгута</button></>}</p>}
    {(error || loadError) && <div className="error-banner" role="alert">{error || loadError}</div>}
    {index && !error && !loadError && !techcard && <div className="empty">Читаю состав {index}…</div>}
    {techcard && <GeneratorPane key={techcard.id} card={techcard} principal={principal} onChange={setTechcard} builtId={builtId} onBuiltChange={onBuiltChange} onOpenDrawing={() => openDrawing(index)}
      onDone={(updated) => { if (updated.status === "Выдана") done(index); }} />}
  </div>;
}

/** «ТК КБn»: электронная ТК сборки (SUPPLYMAP renderTc_). «Пересобрать» ведёт в генератор этой сборки. */
function TcTab({ assembly, principal, rebuild, changed, builtId }: { assembly: KitsetAssembly; principal: Principal; rebuild: () => void; changed: () => void; builtId?: string }) {
  const { card, setCard, error } = useTechcard(assembly.techcard?.card_id || "");
  const setupUnits = useCardSetupUnits(assembly.techcard?.card_id || "");
  if (error) return <div className="error-banner" role="alert">{error}</div>;
  if (!card) return <div className="empty">Загрузка техкарты…</div>;
  return <>
    {builtId && <PendingLesson draftId={builtId} />}
    <EtkSheet card={card} principal={principal} onRebuild={rebuild} setupUnits={setupUnits}
    title={<><strong>{assembly.index}</strong> <span>{assembly.name}</span> <span className="muted">кол-во {assembly.run}</span></>}
    onChange={(updated) => { setCard(updated); changed(); }} />
  </>;
}

export function deleteSummary(res: KitsetDeleteResult) {
  const parts = [`спецификация ${res.deleted}`];
  for (const [name, count] of Object.entries(res.erp || {})) parts.push(`${name.toLowerCase()} ${count}`);
  if (res.cards?.cards) parts.push(`техкарты ${res.cards.cards}`);
  if (res.gp?.deleted) parts.push(`склад ГП ${res.gp.deleted}`);
  const card = `Снесено строк: ${parts.join(", ")}` + (res.gp?.kept ? `. На складе ГП осталось с движением: ${res.gp.kept}` : "")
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
  if (result.files_unmatched.length) parts.push(`не к чему привязать: ${result.files_unmatched.join(", ")}`);
  if (result.failed.length) parts.push(`не загружены: ${result.failed.join(", ")}`);
  if (result.changed?.length) parts.push(`изменены на Диске (не заменены): ${result.changed.join(", ")}`);
  return parts.join("; ");
}

const DELETE_TEXT = "Проект уйдёт целиком: состав и спецификация, сам проект в реестре ERP, его журнал в плане "
  + "(блокеры, дедлайны, отметки), выданные техкарты с их ревизиями, КД и строки склада готовой продукции. С ним уйдёт всё, по чему ещё не было движения: запросы на "
  + "комплектацию без выдачи (резерв вернётся на склад), производственные задания без отмеченной работы, заявки, "
  + "ещё не взятые в закупку. Восстановить можно повторной загрузкой из расчёта — кроме правок количеств, брака, "
  + "наименований и привязок ГРН: они пропадут. Останется то, по чему движение уже было: выдача со склада, собранный "
  + "комплект, работа в цеху или задание, отданное в ЖУК, заявка в закупке, приход или отгрузка готовой продукции. "
  + "После удаления будет видно, что осталось и почему.";

type Tab = "sostav" | "supply" | "spec" | "gen" | "journal" | "track" | `tc:${string}` | `hn:${string}` | `rt:${string}`;

const TABS = /^(sostav|supply|spec|gen|journal|track|(tc|hn|rt):.+)$/;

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
    const wanted = projectsPlace().tab;
    return (TABS.test(wanted) ? wanted : "sostav") as Tab;
  });
  const setTab = (next: Tab) => { setTabState(next); setCardTabInUrl(project, next === "sostav" ? "" : next); };
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [warning, setWarning] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const [deleting, setDeleting] = useState(false);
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
      if (res.reserve_error) setWarning(`Резерв ГРН пересчитан не полностью: ${res.reserve_error}`);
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

  /** Удаление после подтверждения в окне: итог уходит баннером в список проектов. */
  async function remove() {
    try {
      const result = await kitsetsApi.remove(project);
      back({ text: `Проект «${project}» удалён. ${deleteSummary(result.res)}`, tone: result.res.reserve_error ? "warn" : "ok" });
    } catch (reason) {
      if (!gone(reason)) throw reason;
      back({ text: `Проекта «${project}» в ERP уже нет — список обновлён.`, tone: "ok" });
    }
  }

  function openGen(index: string) { setGenIndex(index); setTab("gen"); }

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

  const tcTabs = card.assemblies.filter((assembly) => assembly.techcard && assembly.techcard.stages > 0);
  const tabs: Array<[Tab, string]> = [
    ["sostav", "Состав"], ["supply", "Снабжение"], ["spec", "Спецификация"], ["gen", "Генератор"],
    ...tcTabs.map((assembly) => [`tc:${assembly.index}` as Tab, `ТК ${assembly.index}`] as [Tab, string]),
    // «Чертёж КБn» — редактор жгута в карточке: вкладка есть у позиции с привязанным чертежом и пока она открыта.
    // «Маршрут КБn» — рядом с чертежом: карточки полуфабрикатов, построенные по нему.
    ...card.assemblies.filter((assembly) => assembly.kd.some((document) => document.kind === "harness") || tab === `hn:${assembly.index}` || tab === `rt:${assembly.index}`)
      .flatMap((assembly) => [[`hn:${assembly.index}` as Tab, `Чертёж ${assembly.index}`], [`rt:${assembly.index}` as Tab, `Маршрут ${assembly.index}`]] as Array<[Tab, string]>),
    ["journal", `Журнал${card.journal?.length ? ` · ${card.journal.length}` : ""}`],
    ["track", "Трек"],
  ];
  const blockerInfo = card.blocker_info;

  /* Шапка и вкладки — как карточка проекта SUPPLYMAP (kitCardRender_): строка «заказчик · расчёт · обновлено»,
     небольшие кнопки действий и сегментные вкладки Состав / Снабжение / Спецификация / Генератор / ТК КБn. */
  return <section className="page projects-page kit-card">
    <header className="page-head kit-head">{toList}<h1>{card.project}</h1>
      <ProjectStatus project={card.project} status={card.status} blocker={card.blocker} canEdit={canEdit}
        tcReady={card.tc_ready} kitPicked={card.kit_picked} tcManual={card.tc_manual} kitManual={card.kit_manual}
        stages={card.stages} terminals={card.terminals} blockers={card.blockers} onChanged={setCard} onError={setError} />
      {/* Рабочие действия — в «Ещё» рядом с этапом (владелец 12.10: «много кнопок рудиментов»); «Отгрузить» убрана:
          отгрузка идёт через приёмку кладовщика на экране «Отгрузка». Без прав на правку и заявку меню нет. */}
      {/* «Печать чертежей…» (владелец 09.12.2026): PDF КБ на МФУ цеха; право — «Печать документов» на правку. */}
      {canSee(principal, "print", "edit") && card.assemblies.some((assembly) => assembly.kd.some((document) => document.kind !== "harness" && document.kind !== "harness_unlinked"))
        && <button type="button" className="secondary small" onClick={() => setPrinting(true)}>Печать чертежей…</button>}
      {(canEdit || (canRequest && card.calc_source)) && <CardMoreMenu project={card.project}
        refreshing={refreshing} onRefresh={canEdit ? () => void refresh() : undefined}
        onRequest={canRequest && card.calc_source ? () => openSection("newrequest", { calc_url: card.calc_source, calc_project: card.project }) : undefined}
        onFolder={canEdit ? () => setFolderOpen(true) : undefined}
        onDelete={canEdit ? () => setDeleting(true) : undefined} />}
    </header>
    <p className="kit-meta kit-links">
      {card.calc_source && <a className="kit-calc-link" href={card.calc_source} target="_blank" rel="noopener">Расчёт</a>}
      {card.folder_url
        ? <a className="kit-calc-link" href={card.folder_url} target="_blank" rel="noopener">Папка</a>
        : canEdit && card.calc_source && <button type="button" className="link-button" disabled={folderFinding}
            title="Найти папку проекта по ссылке на расчёт" onClick={() => void findFolder()}>Папка?</button>}
      {canEdit && (card.calc_source || card.folder_url) && <button type="button" className="link-button" disabled={pullingKd}
        title="Вложить чертежи из папки проекта на Диске по децимальному номеру КБ" onClick={() => void pullKd()}>
        {pullingKd ? "Подтягиваю…" : "Подтянуть КД"}
      </button>}
      <KdLinks card={card} />
    </p>
    {blockerInfo && <p className="kit-blocker"><StatusChip status={blockerInfo.type} /> <span>с {formatDay(blockerInfo.since)} · {blockerInfo.text} — {blockerInfo.who}</span></p>}
    {note && <div className="kit-actions"><span className="muted" role="status">{note}</span></div>}
    {folderOpen && <FolderDialog project={card.project} current={card.folder_url || ""} onClose={() => setFolderOpen(false)}
      onSaved={(next) => { setCard(next); setFolderOpen(false); }} />}
    {printing && <ProjectPrintWindow project={card.project} close={() => setPrinting(false)} />}
    {deleting && <DeleteProjectDialog project={card.project} remove={remove} onClose={() => setDeleting(false)} />}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {warning && <div className="warning-banner" role="alert">{warning}</div>}
    <div className="seg-tabs" role="tablist">
      {tabs.map(([key, label]) => <button key={key} role="tab" aria-selected={tab === key} className={tab === key ? "on" : ""} onClick={() => setTab(key)}>{label}</button>)}
    </div>
    {tab === "sostav" && <SostavTab card={card} canEdit={canEdit} reload={load} setNote={setNote} setError={setError} setWarning={setWarning} openGen={openGen} openTc={(index) => setTab(`tc:${index}`)} openDrawing={(index) => setTab(`hn:${index}`)} />}
    {tab === "supply" && <SupplyTab project={card.project} canOrder={canEdit && canRequest} deadline={card.deadline}
      canSeeStock={canSee(principal, "warehouse") || canSee(principal, "fulfillment", "edit")} />}
    {tab === "spec" && <SpecTab card={card} canEdit={canEdit} setNote={setNote} setWarning={setWarning} reload={load} />}
    {tab === "gen" && <GenTab card={card} principal={principal} openDrawing={(index) => setTab(`hn:${index}`)} index={genIndex} pick={setGenIndex} builtId={builtDrafts[genIndex] || ""}
      onBuiltChange={(id) => setBuiltDrafts((current) => ({ ...current, [genIndex]: id }))}
      done={(index) => { void load(); setTab(`tc:${index}`); setNote(`Техкарта ${index} готова — открыта вкладка «ТК ${index}».`); }} />}
    {tab === "journal" && <JournalTab card={card} canEdit={canEdit} changed={setCard} />}
    {tab === "track" && <ProjectTrack project={card.project} />}
    {tab.startsWith("hn:") && <div className="kit-pane kit-pane-harness">
      <Suspense fallback={<div className="empty">Загрузка редактора…</div>}>
        <HarnessPage key={tab} project={card.project} index={tab.slice(3)} canEdit={canEdit}
          onBack={() => { setTab("sostav"); void load(); }} />
      </Suspense>
    </div>}
    {tab.startsWith("rt:") && <div className="kit-pane kit-pane-route">
      <Suspense fallback={<div className="empty">Загрузка маршрута…</div>}>
        <HarnessRouteView key={tab} project={card.project} index={tab.slice(3)} canEdit={canEdit} onOpenDrawing={() => setTab(`hn:${tab.slice(3)}`)} />
      </Suspense>
    </div>}
    {tab.startsWith("tc:") && (() => {
      const assembly = card.assemblies.find((item) => `tc:${item.index}` === tab);
      if (!assembly?.techcard) return <div className="empty">Сборка не найдена.</div>;
      return <div className="kit-pane"><TcTab key={assembly.techcard.card_id} assembly={assembly} principal={principal} rebuild={() => openGen(assembly.index)} changed={() => void load()} builtId={builtDrafts[assembly.index]} /></div>;
    })()}
  </section>;
}

/** «Ещё ▾» карточки проекта: «Обновить из расчёта», «Оформить заявку из расчёта» и — последним, красным — «Удалить
 *  проект…». Заявка — отдельный шаг, как в SUPPLYMAP: «Оформить заявку → Из расчёта» открывается с этой ссылкой и
 *  номером, оператор проверяет строки. Пункт показан только если действие доступно. */
function CardMoreMenu({ project, refreshing, onRefresh, onRequest, onFolder, onDelete }: {
  project: string; refreshing: boolean; onRefresh?: () => void; onRequest?: () => void; onFolder?: () => void; onDelete?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const outside = (event: MouseEvent) => { if (root.current && !root.current.contains(event.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", outside);
    return () => document.removeEventListener("mousedown", outside);
  }, [open]);
  return <div className="more-menu kit-more" ref={root} onKeyDown={(event) => {
    if (event.key !== "Escape" || !open) return;
    setOpen(false);
    root.current?.querySelector<HTMLButtonElement>(".more-menu-trigger")?.focus();
  }}>
    <button type="button" className="secondary small more-menu-trigger" aria-haspopup="menu" aria-expanded={open}
      aria-label={`Ещё действия с проектом ${project}`} onClick={() => setOpen((value) => !value)}>Ещё ▾</button>
    {open && <div className="more-menu-list" role="menu">
      {onRefresh && <button type="button" role="menuitem" autoFocus disabled={refreshing} onClick={() => { setOpen(false); onRefresh(); }}>{refreshing ? "Читаю расчёт…" : "Обновить из расчёта"}</button>}
      {onRequest && <button type="button" role="menuitem" autoFocus={!onRefresh} onClick={() => { setOpen(false); onRequest(); }}>Оформить заявку из расчёта</button>}
      {onFolder && <button type="button" role="menuitem" autoFocus={!onRefresh && !onRequest} onClick={() => { setOpen(false); onFolder(); }}>Папка проекта…</button>}
      {onDelete && <button type="button" role="menuitem" className="kit-more-danger" autoFocus={!onRefresh && !onRequest && !onFolder} onClick={() => { setOpen(false); onDelete(); }}>Удалить проект…</button>}
    </div>}
  </div>;
}

/** Ссылка на папку проекта: поле адреса, «Сохранить» (пусто — то же, что убрать) и «Убрать ссылку», если она задана. */
/** КД, приложенный к КБ проекта: один файл — прямая ссылка, несколько — список «КБ1 · имя файла»; чертёж жгута — не файл. */
function KdLinks({ card }: { card: KitsetCard }) {
  const files = card.assemblies.flatMap((assembly) => assembly.kd
    .filter((document) => document.kind !== "harness" && document.kind !== "harness_unlinked")
    .map((document) => ({
      id: document.id, label: `${assembly.index} · ${document.name.replace(/^\S+\s+—\s+/, "")}`,
      href: document.stored || !document.url ? kitsetsApi.documentUrl(card.project, document.id) : document.url,
    })));
  if (!files.length) return null;
  if (files.length === 1) return <a className="kit-calc-link" href={files[0].href} target="_blank" rel="noopener" title={files[0].label}>КД</a>;
  return <details className="kit-kd-list">
    <summary>КД · {files.length}</summary>
    <ul>{files.map((file) => <li key={file.id}><a href={file.href} target="_blank" rel="noopener">{file.label}</a></li>)}</ul>
  </details>;
}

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

function FolderDialog({ project, current, onSaved, onClose }: {
  project: string; current: string; onSaved: (card: KitsetCard) => void; onClose: () => void;
}) {
  const [value, setValue] = useState(current);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(url: string) {
    if (busy) return;
    const invalid = folderUrlError(url);
    if (invalid) { setError(invalid); return; }
    setBusy(true); setError("");
    try { onSaved((await kitsetsApi.setFolder(project, url.trim())).card); }
    catch (reason) { setError(message(reason, "Не удалось сохранить ссылку")); setBusy(false); }
  }
  return createPortal(<div className="dialog-overlay" onKeyDown={(event) => { if (event.key === "Escape" && !busy) { event.stopPropagation(); onClose(); } }}
    onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onClose(); }}>
    <form className="move-dialog panel" noValidate role="dialog" aria-modal="true" aria-label={`Папка проекта ${project}`}
      onSubmit={(event) => { event.preventDefault(); void submit(value); }}>
      <h2>Папка проекта {project}</h2>
      <label>Ссылка на папку
        <input type="url" autoFocus value={value} placeholder="https://…" onChange={(event) => { setValue(event.target.value); setError(""); }} />
      </label>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <div className="move-actions page-actions">
        <button type="submit" className="primary" disabled={busy}>{busy ? "Сохраняю…" : "Сохранить"}</button>
        {current && <button type="button" className="secondary" disabled={busy} onClick={() => void submit("")}>Убрать ссылку</button>}
        <button type="button" className="secondary" disabled={busy} onClick={onClose}>Отмена</button>
      </div>
    </form>
  </div>, document.body);
}

/** Подтверждение удаления проекта: что уйдёт и что останется (DELETE_TEXT), красная кнопка с номером проекта; фокус —
 *  на «Отмена», Enter по ошибке ничего не удаляет. */
function DeleteProjectDialog({ project, remove, onClose }: { project: string; remove: () => Promise<void>; onClose: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit() {
    if (busy) return;
    setBusy(true); setError("");
    try { await remove(); }
    catch (reason) { setError(message(reason, "Не удалось удалить проект")); setBusy(false); }
  }
  return createPortal(<div className="dialog-overlay" onKeyDown={(event) => { if (event.key === "Escape" && !busy) { event.stopPropagation(); onClose(); } }}
    onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onClose(); }}>
    <div className="move-dialog panel kit-delete-dialog" role="dialog" aria-modal="true" aria-label={`Удалить проект ${project}`}>
      <h2>Удалить проект {project}?</h2>
      <p className="page-sub">{DELETE_TEXT}</p>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <div className="move-actions page-actions">
        <button type="button" className="danger" disabled={busy} onClick={() => void submit()}>{busy ? "Удаляю…" : `Удалить проект ${project}`}</button>
        <button type="button" className="secondary" autoFocus disabled={busy} onClick={onClose}>Отмена</button>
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
  const [kind, setKind] = useState<"note" | "deadline">("note");
  const [text, setText] = useState("");
  const [deadline, setDeadline] = useState(card.deadline || "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const valid = kind === "deadline" ? Boolean(deadline) : Boolean(text.trim());

  async function submit() {
    if (busy || !valid) return;
    setBusy(true); setError("");
    try {
      const result = await kitsetsApi.journal(card.project, { kind, text, deadline: kind === "deadline" ? deadline : null });
      setText(""); changed(result.card);
    } catch (reason) { setError(message(reason, "Запись не добавлена")); }
    finally { setBusy(false); }
  }

  const events = card.journal || [];
  return <div className="kit-pane kit-journal">
    {/* Одна строка: [вид][дедлайн][текст][Записать] (аудит 10.10, ПР-5); Enter в тексте записывает. */}
    {canEdit && <form className="kit-journal-form" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <select aria-label="Вид записи" value={kind} onChange={(event) => setKind(event.target.value as typeof kind)}>
        <option value="note">Комментарий</option><option value="deadline">Дедлайн</option>
      </select>
      {kind === "deadline" && <input type="date" aria-label="Дедлайн" value={deadline} onChange={(event) => setDeadline(event.target.value)} />}
      <AutoTextarea aria-label="Текст записи" maxRows={4} placeholder={kind === "deadline" ? "почему сдвинули (необязательно)" : "что происходит с проектом"} value={text} onChange={setText}
        onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); void submit(); } }} />
      <button type="submit" className="primary small" disabled={busy || !valid}>Записать</button>
    </form>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    <ul className="kit-journal-list">
      {events.map((event) => <li key={event.id}>
        <time>{formatMoment(event.occurred_at)}</time>
        <b>{event.kind}{event.blocker ? ` · ${event.blocker}` : ""}{event.item_index ? ` · ${event.item_index}` : ""}{event.kind === "stage" ? "" : event.value ? ` · ${event.value}` : ""}</b>
        <span>{journalText(event)}</span><small>{event.who}</small>
      </li>)}
      {!events.length && <li className="empty">Записей пока нет.</li>}
    </ul>
  </div>;
}
