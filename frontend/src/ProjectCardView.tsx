import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError,
  failureText,
  kitsetsApi,
  type KitsetAssembly,
  type KitsetCard,
  type KitsetDeleteResult,
  type KitsetLoadResult,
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
import { CloseProjectWindow, ProjectNowTab } from "./ProjectNowTab";
import { nextSteps, projectNowApi, type ProjectNow } from "./projectsApi";
import { PackingPermissionWindow } from "./PackingPermissionWindow";
import { ShipmentRequestWindow } from "./ShipmentRequestWindow";
import { DeadlineWindow } from "./ProjectEditWindows";
import { ItemDeliveryWindow } from "./ProjectData";
import { PendingLesson } from "./AssemblyDrafts";
import { PageWindow } from "./PageWindow";
import { EtkWindowHead } from "./EtkSheetShell";
import { EtkSheet, GeneratorPane, pendingTechcard, useCardSetupUnits, useTechcard } from "./ProjectEtk";
import { AutoTextarea } from "./AutoTextarea";
import { formatDay } from "./format";
import { StatusChip } from "./StatusChip";
import { focusFirstMenuItem, menuArrowKeys, ProjectStatus } from "./ProjectStatus";
import { ProjectTrack } from "./ProjectTrack";
export { journalText } from "./ProjectTrack";
import { backToProjects, message, gone, openSection, projectsPlace, setCardTabInUrl, type Flash } from "./projectsShared";
import { exclusionText } from "./ProjectSostavTab";
import { SupplyTab } from "./ProjectSupplyTab";
import { IssueKitWindow, SpecTab } from "./ProjectSpecTab";
import { canSendKb, specSaves } from "./projectSpecApi";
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
    {index && !assembly && <div className="empty">{index} в проекте нет — выберите сборку из списка.</div>}
    {assembly && <p className="kit-meta"><strong>{assembly.index}</strong> {assembly.name} · кол-во {assembly.run} · ТК: {assembly.techcard?.issued ? `готова, ревизия ${assembly.techcard.revision}` : assembly.techcard?.stages ? "черновик" : assembly.techcard ? "не собрана" : "нет"}{assembly.kd.some((document) => document.kind === "harness") && <> · <button className="link-button" onClick={() => openDrawing(assembly.index)}>Чертёж жгута</button></>}</p>}
    {loadError && <div className="error-banner" role="alert">{loadError}</div>}
    {assembly && !loadError && !techcard && !assembly.excluded && <div className="empty">Читаю состав {index}…</div>}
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
  // «Удалять нечего: …» — про хвосты; после «Удалено строк» оно противоречит сказанному, остаётся только то, что за ним.
  const message = (res.tails?.message ?? "").replace(/^Удалять нечего: [^.;]*[.;]?\s*/, "").replace(/^./, (letter) => letter.toUpperCase());
  const tails = [message, res.tails_error].filter(Boolean).join(" ");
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

/** «Обновить из расчёта» одной строкой. Пустой список замечаний — расчёт прочитан, а менять было нечего; ответа без
 *  списка (прежний сервер) это не значит. */
function refreshSummary(res: KitsetLoadResult): string {
  const counts = res.assemblies === undefined || res.lines === undefined ? "" : `: КБ в заказе ${res.assemblies}, строк состава ${res.lines}`;
  return `${res.notes && !res.notes.length ? "Расчёт прочитан, менять нечего" : "Обновлено из расчёта"}${counts}`;
}

type Tab = "now" | "supply" | "spec" | "gen" | "history" | `gen:${string}` | `tc:${string}` | `hn:${string}` | `rt:${string}`;

/** Действия карточки, у каждого — свой итог: КД из папки, расчёт, папка, этап, отправка на комплектацию, вкладки. */
type OutcomeKey = "kd" | "calc" | "folder" | "status" | "issue" | "now" | "spec" | "gen";
type OutcomeTexts = Partial<Record<OutcomeKey, string>>;
/** Чей это итог: имя действия стоит первым в ошибке и замечаниях, чтобы их не приняли за итог соседнего. */
const OUTCOME_NAMES: Record<OutcomeKey, string> = {
  status: "Этап проекта", issue: "Отправить на комплектацию", calc: "Обновить из расчёта", kd: "Подтянуть КД", folder: "Папка проекта",
  now: "Где сейчас", spec: "Спецификация", gen: "Генератор",
};
const OUTCOME_KEYS = Object.keys(OUTCOME_NAMES) as OutcomeKey[];

const TABS = /^(now|supply|spec|gen|history|(gen|tc|hn|rt):.+)$/;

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
  // Собрано по черновику с чертежа, урок не записан: по индексу сборки, переживает переход «Генератор» → «ТК КБn».
  const [builtDrafts, setBuiltDrafts] = useState<Record<string, string>>({});
  const [card, setCard] = useState<KitsetCard | null>(null);
  const [missing, setMissing] = useState(false);
  // Вкладка — в адресе (`&tab=spec`): F5 и ссылка открывают ту же вкладку.
  const [tab, setTabState] = useState<Tab>(() => {
    // Старые ссылки на «Журнал» и «Трек» ведут в «Историю», на «Состав» — в «Где сейчас» (одна таблица КБ).
    const wanted = ["journal", "track"].includes(projectsPlace().tab) ? "history" : projectsPlace().tab;
    return (TABS.test(wanted) ? wanted : "now") as Tab;
  });
  // Какая КБ открыта на вкладках «Генератор», «ТК», «Чертёж», «Маршрут»: при возврате на вкладку — та же КБ.
  const lastKb = useRef<Record<string, string>>({});
  const showTab = (next: Tab) => { const [kind, index] = next.split(/:(.*)/); if (index) lastKb.current[kind] = index; setTabState(next); setCardTabInUrl(project, next === "now" ? "" : next); };
  // «Снабжение» сразу после правки «Спецификации» читается после её очереди сохранений (ревью #1463).
  const setTab = (next: Tab) => {
    if (next === "supply") void specSaves.idle(card?.project ?? project).then(() => showTab(next)); else showTab(next);
  };
  // «Спецификация», раз открытая, остаётся смонтированной (скрытой): её очередь и несохранённые строки переживают смену вкладки.
  // КБ генератора — тоже в адресе (`tab=gen:КБ4`): F5 и ссылка открывают ту же; прежняя ссылка `tab=gen` — выбор КБ (PRJ-27).
  const genIndex = tab.startsWith("gen:") ? tab.slice(4) : "";
  const specOpened = useRef(false);
  if (tab === "spec") specOpened.current = true;
  // «Где сейчас» и строка фактов (UX 09.12.2026): срок, осталось, изготовлено / отгружено, строка на каждую КБ.
  const [now, setNow] = useState<ProjectNow | null>(null);
  // Доставка по КБ — только тому, кому открыта отгрузка (как на доске приёмки).
  const seesShipping = canSee(principal, "shipping") || canSee(principal, "shipping_goods");
  const managesShipping = canAct(principal, "shipping") || canAct(principal, "shipping_goods");
  const [delivery, setDelivery] = useState<ItemAddressee[] | null>(null);
  // КБ, которые покажет к отправке окно «Отправить на комплектацию» (`canSendKb`), и сколько их всего; null — ещё читается, не
  // прочиталось — пусто.
  const [unsent, setUnsent] = useState<{ kbs: string[]; total: number } | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);
  const [requesting, setRequesting] = useState(false);
  const [permitting, setPermitting] = useState(false);
  const [issuing, setIssuing] = useState(false);
  const [closing, setClosing] = useState(false);
  const [deadlineOpen, setDeadlineOpen] = useState(false);
  const [deliveryOpen, setDeliveryOpen] = useState(false);
  // «Генератор» — редактор техкарты технолога: только с правом на него (PJ-CARD PRJ-03 / F-02 / M4).
  const canGen = canSee(principal, "tcgen");
  // Итог действий: ошибка и замечания — у каждого действия свои, последняя удача — одна. Чтение карточки — отдельно: его ошибку
  // снимает удачное чтение.
  const [errors, setErrors] = useState<OutcomeTexts>({});
  const [warnings, setWarnings] = useState<OutcomeTexts>({});
  const [note, setNote] = useState<{ key: OutcomeKey; text: string } | null>(null);
  const [readErrors, setReadErrors] = useState({ card: "", now: "" });
  const readError = (key: "card" | "now", text: string) => setReadErrors((current) => (current[key] === text ? current : { ...current, [key]: text }));
  /** Итог одного действия (PRJ-18): его удача снимает только его прежние ошибку и замечания — свежая ошибка другого остаётся,
   *  пока то не удастся или её не закроют крестиком. */
  const outcome = (key: OutcomeKey) => {
    const put = (text: string) => (current: OutcomeTexts) => ((current[key] ?? "") === text ? current : { ...current, [key]: text });
    const warn = (text: string) => setWarnings(put(text));
    return {
      warn,
      done: (text = "", warning = "") => {
        setErrors(put("")); warn(warning);
        setNote((current) => (text ? { key, text } : current?.key === key ? null : current));
      },
      fail: (text: string) => { setErrors(put(text)); if (text) setNote((current) => (current?.key === key ? null : current)); },
    };
  };
  // Карточку закрыли — поздний ответ ничего не открывает и не уводит; порядковые номера чтений: старый ответ не ложится поверх нового.
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const cardRead = useRef(0);
  const nowRead = useRef(0);
  /** Карточка из ответа действия: чтение, начатое раньше, её уже не перепишет. */
  const putCard = (next: KitsetCard) => { cardRead.current += 1; setCard(next); };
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
    const said = outcome("folder");
    setFolderFinding(true); said.done();
    try { putCard((await kitsetsApi.folderFromCalc(project)).card); said.done("Папка проекта найдена — ссылка в «Ещё ▾»."); }
    catch (reason) { said.fail(message(reason, "Папка не найдена")); }
    finally { setFolderFinding(false); }
  }

  async function pullKd() {
    if (!card || pullingKd) return;
    const said = outcome("kd");
    setPullingKd(true); said.done();
    try {
      const result = await kitsetsApi.pullKd(card.project);
      putCard(result.card);
      said.done(kdPullSummary(result.res));
    } catch (reason) { said.fail(message(reason, "Не удалось подтянуть КД")); }
    finally { setPullingKd(false); }
  }

  /* kitRefresh: перечитать расчёт по сохранённой ссылке. Номер карточки передаётся явно: в ячейке расчёта он бывает
     короче («720К.»), и обновление завело бы рядом вторую карточку. */
  async function refresh() {
    if (!card || refreshing) return;
    const said = outcome("calc");
    setRefreshing(true); said.done();
    try {
      const { res } = await kitsetsApi.load({ url: card.calc_source, number: card.project });
      if (!alive.current) return;
      said.done(refreshSummary(res), [
        ...(res.notes ?? []),
        res.erp_error && `Проект не записан в реестр ERP: ${res.erp_error}`,
        res.ship_error && `«Заказано» готовой продукции не обновлено: ${res.ship_error}`,
        res.reserve_error && `Резерв ГРН пересчитан не полностью: ${res.reserve_error}`,
      ].filter(Boolean).join("\n"));
      await load();
    } catch (reason) { said.fail(message(reason, "Расчёт не прочитан")); }
    finally { setRefreshing(false); }
  }

  async function load() {
    const turn = cardRead.current += 1;
    try {
      const next = await kitsetsApi.get(project);
      if (turn === cardRead.current) { setCard(next); setMissing(false); readError("card", ""); }
    } catch (reason) {
      if (turn !== cardRead.current) return;
      // 404 «gone»: проекта с таким номером в ERP нет — удалён или номер в ссылке не тот. Без автоперехода: человек
      // читает, что случилось, и сам идёт к списку (аудит 10.10).
      if (gone(reason)) { setCard(null); setMissing(true); }
      else readError("card", message(reason, "Не удалось открыть проект"));
    }
  }
  useEffect(() => { void load(); }, [project]);

  /** Факты «Где сейчас», доставка КБ и сколько КБ ещё не ушло на комплектацию — после каждой правки карточки. */
  async function loadNow() {
    const turn = nowRead.current += 1;
    const latest = () => alive.current && turn === nowRead.current;
    try {
      const next = await projectNowApi.now(project);
      if (latest()) { setNow(next); readError("now", ""); }
    } catch (reason) { if (latest() && !gone(reason)) readError("now", message(reason, "Не удалось прочитать, где сейчас проект")); }
    if (!latest()) return;
    if (seesShipping) shippingApi.itemAddressees(project).then((result) => { if (latest()) setDelivery(result.items ?? []); }).catch(() => { if (latest()) setDelivery(null); });
    if (canEdit) kitsetsApi.issueState(project)
      .then((result) => { const all = result.assemblies ?? []; if (latest()) setUnsent({ kbs: all.filter(canSendKb).map((item) => item.index), total: all.length }); })
      .catch(() => { if (latest()) setUnsent({ kbs: [], total: 0 }); });
    setRefreshKey((key) => key + 1);
  }
  /** Карточка и «Где сейчас» вместе: отправка на комплектацию версию карточки не меняет, без этого «не отправлена» держится до F5 (PRJ-05). */
  async function reloadAll() { await load(); await loadNow(); }
  useEffect(() => { if (card) void loadNow(); }, [card?.version, card?.status, card?.blocker, card?.deadline]);  // eslint-disable-line react-hooks/exhaustive-deps

  /** Удаление после подтверждения в окне: итог уходит баннером в список проектов. */
  async function remove() {
    try {
      const result = await kitsetsApi.remove(project);
      if (!alive.current) return;
      back({ text: `Проект «${project}» удалён. ${deleteSummary(result.res)}`, tone: result.res.reserve_error ? "warn" : "ok" });
    } catch (reason) {
      if (!alive.current) return;
      // Отказ (ЭТК выдали, пока карточка была открыта): текст сервера показывает окно, карточка перечитывается — в меню уже причина.
      if (reason instanceof ApiError && reason.status === 409) void load();
      if (!gone(reason)) throw reason;
      back({ text: `Проекта «${project}» в ERP уже нет — список обновлён.`, tone: "ok" });
    }
  }

  /** «Дальше» и «Выпустить ТК»: генератор с той КБ, что была в нём открыта. */
  const lastGen = (): Tab => (lastKb.current.gen ? `gen:${lastKb.current.gen}` : "gen");

  function openGen(index: string) {
    // Снятая с заказа КБ ничего не открывает. Без генератора щелчок по КБ открывает её выданную ТК, если она есть.
    const assembly = card?.assemblies.find((item) => item.index === index);
    if (assembly?.excluded) return;
    if (canGen) { setTab(`gen:${index}`); return; }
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
    {readErrors.card ? <div className="error-banner" role="alert">{readErrors.card}</div> : <div className="empty">Загрузка…</div>}
  </section>;

  // КБ, снятые с заказа, остаются в карточке зачёркнутыми, но вкладок ТК / чертежа / маршрута у них нет: работы по ним не будет.
  const liveAssemblies = card.assemblies.filter((assembly) => !assembly.excluded);
  const offIndex = (index: string) => Boolean(card.assemblies.find((assembly) => assembly.index === index)?.excluded);
  const tcTabs = liveAssemblies.filter((assembly) => assembly.techcard && assembly.techcard.stages > 0);
  const hnAssemblies = liveAssemblies.filter((assembly) => assembly.kd.some((document) => document.kind === "harness"));
  const tabs: Array<[Tab, string]> = [
    ["now", "Где сейчас"], ["spec", "Спецификация"], ["supply", "Снабжение"],
    ...(canGen ? [[tab.startsWith("gen") ? tab : lastGen(), "Генератор"] as [Tab, string]] : []),
    ...(tcTabs.length || tab.startsWith("tc:") ? [[`tc:${tab.startsWith("tc:") ? tab.slice(3) : lastKb.current.tc || tcTabs[0]?.index || ""}` as Tab, "ТК"] as [Tab, string]] : []),
    // «Чертёж КБn» — редактор жгута в карточке: вкладка есть у позиции с привязанным чертежом и пока она открыта.
    // «Маршрут КБn» — рядом с чертежом: карточки полуфабрикатов, построенные по нему.
    ...(hnAssemblies.length || tab.startsWith("hn:") || tab.startsWith("rt:")
      ? [[`hn:${tab.startsWith("hn:") ? tab.slice(3) : lastKb.current.hn || hnAssemblies[0]?.index || ""}` as Tab, "Чертёж"], [`rt:${tab.startsWith("rt:") ? tab.slice(3) : lastKb.current.rt || hnAssemblies[0]?.index || ""}` as Tab, "Маршрут"]] as Array<[Tab, string]> : []),
    // «Журнал» и «Трек» — одна «История» (UX 09.12.2026): записи проекта и события разделов.
    // Без числа: карточка знает только последние 30 записей журнала.
    ["history", "История"],
  ];
  const blockerInfo = card.blocker_info;

  const closed = Boolean(now?.terminal) || (card.terminals ?? []).includes(card.status);
  const waitingPack = (now?.kbs ?? []).reduce((sum, kb) => sum + (Number(kb.waiting_pack) || 0), 0);
  const printable = canSee(principal, "print", "edit") && liveAssemblies.some((assembly) => assembly.kd.some((document) => document.kind !== "harness" && document.kind !== "harness_unlinked"));
  /* Кнопки следующего шага — те же слова, что «Дальше» (`project_now.next_actions`; случаи — `projectNextStep.cases.json`). Главная —
     первый шаг, который человек может сделать здесь: весь тираж уехал — «Закрыть проект»; весь тираж на складе ГП — «Заявка на
     отгрузку»; есть КБ, не отправленные на комплектацию и не набранные, — «Отправить на комплектацию»; ТК ещё нет — «Выпустить ТК»
     (генератор этой же карточки). Остальные его шаги — простыми кнопками рядом: ТК выпускают, не дожидаясь комплектации, а часть
     тиража отгружают, пока цех делает остальное. Иначе кнопок нет: шаг делают в другом разделе — ссылка «Дальше». */
  // Набрана ли КБ, решает сервер: отметка проекта или КБ (`stage.kit` — заявка набрана, отметка вручную или этап дальше «В работе»).
  const allMade = Number(now?.ordered) > 0 && Number(now?.made) >= Number(now?.ordered);
  const mustSend = !card.kit_picked && !allMade && (unsent?.kbs ?? []).some((index) => {
    const assembly = card.assemblies.find((item) => item.index === index);
    return !assembly?.excluded && !assembly?.stage?.kit;  // КБ, которой карточка ещё не знает, тоже ждёт отправки
  });
  // Число — всё, что перечислит окно, вместе с КБ, набранными без заявки.
  const sendCount = unsent && unsent.kbs.length < unsent.total ? ` · ${unsent.kbs.length} КБ` : "";
  // Пока неизвестно, есть ли что отправлять, «Выпустить ТК» не показывается: иначе кнопка сменилась бы под курсором.
  const sendKnown = !canEdit || unsent !== null;
  const step = (place: string) => nextSteps(now).find((item) => item.place === place)?.step;
  const allShipped = Number(now?.ordered) > 0 && Number(now?.shipped) >= Number(now?.ordered);
  const ship = managesShipping && waitingPack > 0 ? { kind: "ship", label: "Заявка на отгрузку", run: () => setRequesting(true) } : null;
  const nothingToMake = Number(now?.made) >= Number(now?.ordered);
  const steps: StepButton[] = closed ? [] : [
    canEdit && allShipped && step("close") ? { kind: "close", label: step("close")!, run: () => setClosing(true) } : null,
    nothingToMake ? ship : null,
    canEdit && mustSend ? { kind: "send", label: `Отправить на комплектацию${sendCount}`, run: () => setIssuing(true) } : null,
    sendKnown && step("tc") && canAct(principal, "tcgen") && !tab.startsWith("gen") ? { kind: "tc", label: step("tc")!, run: () => setTab(lastGen()) } : null,
  ].filter((item) => item !== null);
  const primary = steps[0] ?? null;
  // Часть тиража на складе ГП — отгрузка рядом с главной кнопкой, главной она станет, когда делать будет нечего.
  const second = closed ? [] : [...steps.slice(1), ...(ship && !nothingToMake ? [ship] : [])];
  const shown = new Set([...steps, ...second].map((item) => item.kind));
  const more: MoreItem[] = [
    ...(printable ? [{ label: "Печать чертежей…", run: () => setPrinting(true) }] : []),
    ...(card.calc_source ? [{ label: "Открыть расчёт", href: card.calc_source }] : []),
    ...(card.folder_url ? [{ label: "Открыть папку проекта", href: card.folder_url }]
      : canEdit && card.calc_source ? [{ label: folderFinding ? "Ищу папку…" : "Найти папку по расчёту", run: () => void findFolder(), disabled: folderFinding }] : []),
    ...(canEdit && (card.calc_source || card.folder_url) ? [{ label: pullingKd ? "Подтягиваю КД…" : "Подтянуть КД из папки", run: () => void pullKd(), disabled: pullingKd }] : []),
    ...(canEdit && card.calc_source ? [{ label: refreshing ? "Читаю расчёт…" : "Обновить из расчёта", run: () => void refresh(), disabled: refreshing }] : []),
    ...(canRequest && card.calc_source ? [{ label: "Оформить заявку из расчёта", run: () => openSection("newrequest", { calc_url: card.calc_source, calc_project: card.project }) }] : []),
    ...(canEdit && !shown.has("send") ? [{ label: "Отправить на комплектацию…", run: () => setIssuing(true) }] : []),
    ...(managesShipping && !shown.has("ship") && !closed ? [{ label: "Заявка на отгрузку…", run: () => setRequesting(true) }] : []),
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
        stages={card.stages} terminals={card.terminals} blockers={card.blockers} onChanged={(next) => { outcome("status").done(); if (next) putCard(next); }} onError={outcome("status").fail} />
      <span className="kit-head-end">
        {more.length > 0 && <CardMoreMenu project={card.project} items={more} />}
        {second.map((item) => <button key={item.kind} type="button" className="secondary" onClick={item.run}>{item.label}</button>)}
        {primary && <button type="button" className="primary" onClick={primary.run}>{primary.label}</button>}
      </span>
    </header>
    <ProjectFactsStrip project={card.project} now={now} customer={card.customer} delivery={seesShipping ? delivery : null} principal={principal}
      openGenerator={canGen ? () => setTab(lastGen()) : undefined}
      editDeadline={canEdit ? () => setDeadlineOpen(true) : undefined}
      editDelivery={managesShipping && delivery?.length ? () => setDeliveryOpen(true) : undefined} />
    {blockerInfo && <p className="kit-blocker"><StatusChip status={blockerInfo.type} /> <span>с {formatDay(blockerInfo.since)} · {blockerInfo.text} — {blockerInfo.who}</span></p>}
    {folderOpen && <FolderDialog project={card.project} current={card.folder_url || ""} onClose={() => setFolderOpen(false)}
      onSaved={(next) => { putCard(next); outcome("folder").done(next.folder_url ? "Ссылка на папку проекта сохранена." : "Ссылка на папку проекта убрана."); setFolderOpen(false); }} />}
    {printing && <ProjectPrintWindow project={card.project} close={() => setPrinting(false)} />}
    {deadlineOpen && <DeadlineWindow project={card.project} current={now?.deadline ?? card.deadline} close={() => setDeadlineOpen(false)} saved={load} />}
    {deliveryOpen && delivery && <ItemDeliveryWindow project={card.project} items={delivery} close={() => setDeliveryOpen(false)} onSaved={loadNow} />}
    {requesting && <ShipmentRequestWindow initialProject={card.project} close={() => setRequesting(false)} reload={() => void loadNow()} />}
    {permitting && <PackingPermissionWindow project={card.project} editable={managesShipping} close={() => setPermitting(false)} saved={loadNow} />}
    {issuing && <IssueKitWindow project={card.project} deadline={now?.deadline ?? card.deadline} close={() => setIssuing(false)} done={(text, reserveError) => {
      setIssuing(false); outcome("issue").done(text, reserveError ? `Резерв ГРН пересчитан не полностью: ${reserveError}` : "");
      void reloadAll();
    }} />}
    {closing && <CloseProjectWindow project={card.project} status={card.status} close={() => setClosing(false)} done={(text) => { setClosing(false); outcome("status").done(text); void reloadAll(); }} />}
    {deleting && <DeleteProjectDialog project={card.project} remove={remove} onClose={() => setDeleting(false)} />}
    {heldOpen && <ProjectWindow title={`Проект ${card.project} удалить нельзя`} label={`Проект ${card.project} удалить нельзя`}
      close={() => setHeldOpen(false)} onSubmit={() => setHeldOpen(false)}>
      <p className="pw-refusal">{card.delete_refusal}</p>
    </ProjectWindow>}
    {(["card", "now"] as const).map((key) => readErrors[key] && <Outcome key={key} tone="error" text={readErrors[key]} close={() => readError(key, "")} />)}
    {OUTCOME_KEYS.map((key) => errors[key] && <Outcome key={key} tone="error" name={OUTCOME_NAMES[key]} text={errors[key]} close={() => outcome(key).fail("")} />)}
    {note && <Outcome tone="success" text={note.text} close={() => setNote(null)} />}
    {OUTCOME_KEYS.map((key) => warnings[key] && <Outcome key={key} tone="warning" name={OUTCOME_NAMES[key]} text={warnings[key]} close={() => outcome(key).warn("")} />)}
    <div className="seg-tabs" role="tablist">
      {tabs.map(([key, label]) => { const on = KB_TABS.some(([kind]) => key.startsWith(`${kind}:`) && tab.startsWith(`${kind}:`)) || tab === key;
        return <button key={label} role="tab" aria-selected={on} className={on ? "on" : ""} onClick={() => setTab(key)}>{label}</button>; })}
    </div>
    {tab === "now" && <ProjectNowTab card={card} now={now} canEdit={canEdit} canGen={canGen} canManage={managesShipping} permitPacking={() => setPermitting(true)} closeProject={() => setClosing(true)} refreshKey={refreshKey}
      reload={reloadAll} setNote={outcome("now").done} setError={outcome("now").fail} setWarning={outcome("now").warn}
      openGen={openGen} openTc={(index) => setTab(`tc:${index}`)} openDrawing={(index) => setTab(`hn:${index}`)} />}
    {tab === "supply" && <SupplyTab project={card.project} canOrder={canEdit && canRequest} deadline={card.deadline}
      canSeeStock={canSee(principal, "warehouse") || canSee(principal, "fulfillment", "edit")} />}
    {specOpened.current && <div hidden={tab !== "spec"}>
      <SpecTab card={card} canEdit={canEdit} setNote={outcome("spec").done} setWarning={outcome("spec").warn} reload={reloadAll} />
    </div>}
    {tab.startsWith("gen") && !canGen && <div className="empty">«Генератор» открыт технологу — у вас нет этого раздела.</div>}
    {tab.startsWith("gen") && canGen && <GenTab card={card} principal={principal} openDrawing={(index) => setTab(`hn:${index}`)} index={genIndex} pick={(index) => setTab(`gen:${index}`)} builtId={builtDrafts[genIndex] || ""}
      onBuiltChange={(id) => setBuiltDrafts((current) => ({ ...current, [genIndex]: id }))}
      done={(index) => { void load(); setTab(`tc:${index}`); outcome("gen").done(`Техкарта ${index} готова — открыта вкладка «ТК ${index}».`); }} />}
    {tab === "history" && <>
      {canEdit && <CommentForm project={card.project} changed={putCard} />}
      {/* Первое чтение «Где сейчас» (0 → 1) — не изменение: по прямой ссылке список читается один раз. */}
      <ProjectTrack project={card.project} journal={card.journal} version={`${card.version}:${card.journal?.[0]?.id ?? ""}:${Math.max(refreshKey, 1)}`} />
    </>}
    {/* Чертёж и маршрут снятой КБ (старая ссылка) не открываются: редактор завёл бы по ней работу. */}
    {(tab.startsWith("hn:") || tab.startsWith("rt:")) && offIndex(tab.slice(3)) && <div className="empty">{tab.slice(3)} снята с заказа — чертёж и маршрут здесь не открываются.</div>}
    {tab.startsWith("hn:") && <KbPicker assemblies={hnAssemblies} value={tab.slice(3)} what="Чертёж" pick={(index) => setTab(`hn:${index}`)} />}
    {tab.startsWith("rt:") && <KbPicker assemblies={hnAssemblies} value={tab.slice(3)} what="Маршрут" pick={(index) => setTab(`rt:${index}`)} />}
    {tab.startsWith("hn:") && !offIndex(tab.slice(3)) && <div className="kit-pane kit-pane-harness">
      <Suspense fallback={<div className="empty">Загрузка редактора…</div>}>
        <HarnessPage key={tab} project={card.project} index={tab.slice(3)} canEdit={canEdit}
          onBack={() => { setTab("now"); void load(); }} />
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

/** Кнопка шага в шапке карточки. */
type StepButton = { kind: string; label: string; run: () => void };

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
      <input type="url" data-autofocus="" value={value} placeholder="https://…" aria-invalid={Boolean(error)} onChange={(event) => { setValue(event.target.value); setError(""); }} />
      {error && <span className="pw-field-error" role="alert">{error}</span>}
    </label>
  </ProjectWindow>;
}

/** Итог действия плашкой под строкой фактов; × убирает её, следующая удача того же действия — тоже. */
function Outcome({ tone, name, text, close }: { tone: "error" | "success" | "warning"; name?: string; text: string; close: () => void }) {
  return <div className="kit-outcome">
    <div className={`${tone}-banner`} role={tone === "success" ? "status" : "alert"}>{name && <><strong>{name}:</strong>{" "}</>}<NoticeLines text={text} /></div>
    <button type="button" className="kit-outcome-close" aria-label="Закрыть сообщение" onClick={close}>×</button>
  </div>;
}

/** Подтверждение удаления проекта: что уйдёт и что останется, красная кнопка с номером проекта справа. Кнопка фокуса не
 *  получает: Enter по ошибке ничего не удаляет. Отказ сервера (409) — его текстом как есть, кнопки удаления больше нет. */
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
  return <ProjectWindow title={refused ? label : `${label}?`} label={label} busy={busy} close={onClose} onSubmit={() => void submit()}
    primary={refused ? undefined : { label: busy ? "Удаляю…" : label, danger: true }}>
    {!refused && <div className="kit-delete-lists">
      <h3>Уйдёт</h3>
      <ul>
        <li>состав, спецификация и сам проект в реестре ERP</li>
        <li>история проекта: комментарии, дедлайны, отметки, блокеры</li>
        <li>черновики техкарт и строки склада готовой продукции без движения</li>
        <li>заявки, запросы на комплектацию и задания цеха, по которым движения ещё не было; резерв вернётся на склад</li>
      </ul>
      <h3>Останется</h3>
      <ul>
        <li>файлы КД — вернутся, если завести проект снова</li>
        <li>всё, по чему движение уже было: выдача со склада, работа в цехе, задание в ЖУК, закупка, приход и отгрузка готовой продукции</li>
      </ul>
      <p className="muted">Завести проект из расчёта можно снова, но черновики техкарт, правки количеств, брака и наименований и привязки ГРН пропадут.</p>
    </div>}
    {error && <div className="error-banner" role="alert">{error}</div>}
  </ProjectWindow>;
}

/** Комментарий в журнал проекта: Enter записывает, Shift+Enter — новая строка; запись появляется первой в «Истории». */
function CommentForm({ project, changed }: { project: string; changed: (card: KitsetCard) => void }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const valid = Boolean(text.trim());

  async function submit() {
    if (busy || !valid) return;
    setBusy(true); setError("");
    try {
      const result = await kitsetsApi.journal(project, { kind: "note", text, deadline: null });
      setText(""); changed(result.card);
    } catch (reason) { setError(message(reason, "Запись не добавлена")); }
    finally { setBusy(false); }
  }

  return <>
    <form className="kit-journal-form" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <AutoTextarea aria-label="Комментарий" maxRows={4} multiline placeholder="Комментарий к проекту, Enter — записать" value={text} onChange={setText}
        onKeyDown={(event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); void submit(); } }} />
      <button type="submit" className="secondary small" disabled={busy || !valid}>Записать комментарий</button>
    </form>
    {error && <div className="error-banner" role="alert">{error}</div>}
  </>;
}
