import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from "react";
import { kitsetsApi, productionPlanApi, type KitsetCard, type ProjectMarkerField, type ProjectMarkerManual, type ProjectMarkers, type ProjectMarkerValue, type ProjectStatusAction, type StagePreview } from "./api";
import { AutoTextarea } from "./AutoTextarea";
import { ProjectCloseDialog, STAGE_AUTO, StageChangeDialog } from "./StageChangeDialog";
import { UNSAVED_QUESTION } from "./ProjectWindow";
import { StatusChip } from "./StatusChip";
import { statusTone } from "./statusTone";

const MENU_ITEMS = "button:not(:disabled)[role^='menuitem'], a[role='menuitem']";

/** Пункты меню, на которые встаёт фокус стрелками: доступные кнопки и ссылки `menuitem*`. */
function menuItems(menu: HTMLElement | null): HTMLElement[] {
  return menu ? Array.from(menu.querySelectorAll<HTMLElement>(MENU_ITEMS)) : [];
}

/** Фокус на первый пункт открытого меню (мышью и с клавиатуры одинаково): без этого стрелки идут мимо меню (PRJ-25). */
export function focusFirstMenuItem(menu: HTMLElement | null) {
  if (!menu || menu.contains(document.activeElement)) return;
  menuItems(menu)[0]?.focus({ preventScroll: true });
}

/** ↑ ↓ Home End по пунктам меню по кругу; в поле ввода внутри меню (причина блокера) клавиши остаются полю. */
export function menuArrowKeys(menu: HTMLElement | null, event: { key: string; target: EventTarget; preventDefault: () => void }) {
  const keys = ["ArrowDown", "ArrowUp", "Home", "End"];
  if (!keys.includes(event.key) || !(event.target instanceof HTMLElement) || !event.target.matches(MENU_ITEMS)) return;
  const items = menuItems(menu);
  if (!items.length) return;
  const at = items.indexOf(event.target);
  const next = event.key === "Home" ? 0 : event.key === "End" ? items.length - 1
    : event.key === "ArrowDown" ? (at + 1) % items.length : (at - 1 + items.length) % items.length;
  event.preventDefault();
  items[next].focus();
}

/** Запасной список этапов — только когда экран не передал свой (порядок этапов ведёт сервер: `stages` плана и карточки). */
const FALLBACK_STAGES = ["Новый", "В работе", "Готово", "ОТК", "ОТК пройден", "Принято складом", "Упаковано", "Отгружено"];
export const PROJECT_TERMINALS = ["Отменён"];
export const PROJECT_BLOCKERS = ["СТОП", "ОЖИД ИНФ", "ОЖИД КОМПЛ"];

/** Откуда меню берёт предпросмотр этапа и куда пишет смену: экран «Проекты» — карточка набора, «Загрузка цеха» — журнал
 *  плана (проекту без карточки тоже можно). Вернул карточку — её получает `onChanged`; null — менять нечего, кроме списка. */
export interface ProjectStatusApi {
  stagePreview: (project: string, value: string) => Promise<StagePreview>;
  setStatus: (project: string, payload: ProjectStatusAction) => Promise<KitsetCard | null>;
}

export const kitsetStatusApi: ProjectStatusApi = {
  stagePreview: (project, value) => kitsetsApi.stagePreview(project, value),
  setStatus: async (project, payload) => (payload.action === "marker"
    ? await kitsetsApi.setMarker(project, payload.field, payload.value)
    : await kitsetsApi.setStatus(project, payload)).card,
};

/** Журнал плана: этап — запись «Этап КБ» на весь проект, блокер и закрытие — записи тех же видов, что в карточке. */
export const planStatusApi: ProjectStatusApi = {
  stagePreview: (project, value) => productionPlanApi.stagePreview(project, value),
  setStatus: async (project, payload) => {
    // Отметка — запись плана «Отметка», как колонки «Техкарта выдана» / «Комплект набран»: карточка набора нужна не всякому проекту.
    if (payload.action === "marker") await productionPlanApi.addEvent({ project, kind: "mark", blocker: "", text: "", deadline: null, field: payload.field, value: payload.value });
    else if (payload.action === "block") await productionPlanApi.addEvent({ project, kind: "block", blocker: payload.value, text: payload.text });
    else if (payload.action === "unblock") await productionPlanApi.addEvent({ project, kind: "unblock", text: payload.text ?? "" });
    // Закрытие — с причиной из окна подтверждения (сервер без неё отвечает 422).
    else if (PROJECT_TERMINALS.includes(payload.value)) await productionPlanApi.addEvent({ project, kind: "status", value: payload.value, text: payload.text ?? "" });
    else await productionPlanApi.addEvent({ project, kind: "stage", item_index: "", value: payload.value, reason: payload.reason ?? "", preview_token: payload.preview_token ?? "", ...(payload.confirm_cancel ? { confirm_cancel: true } : {}), ...(payload.confirm_not_ready ? { confirm_not_ready: true } : {}) });
    return null;
  },
};

/** Две отметки проекта рядом с этапом: «ТК готова / не готова», «КБ набрана / не набрана». Да — зелёная, нет — серая;
 *  поставленная вручную помечена точкой и подсказкой «вручную». Без значений (экран их не передал) — ничего. */
export function ProjectMarks({ tcReady, kitPicked, tcManual = null, kitManual = null }: {
  tcReady?: boolean; kitPicked?: boolean; tcManual?: ProjectMarkerManual; kitManual?: ProjectMarkerManual;
}) {
  const mark = (value: boolean | undefined, manual: ProjectMarkerManual, yes: string, no: string) => value === undefined ? null
    : <StatusChip key={yes} status={value ? yes : no} tone={value ? "success" : "neutral"} className={`proj-mark${manual ? " manual" : ""}`}
      title={manual ? `${value ? yes : no} — вручную` : undefined} />;
  return <>{mark(tcReady, tcManual, "ТК готова", "ТК не готова")}{mark(kitPicked, kitManual, "КБ набрана", "КБ не набрана")}</>;
}

const MARKER_ROWS: Array<[ProjectMarkerField, string]> = [["tc_ready", "ТК"], ["kit_picked", "КБ"]];
const MARKER_VALUES: ProjectMarkerValue[] = ["да", "нет", "авто"];

/** Статус проекта с меню смены в один клик — в плитке списка и в шапке карточки.
 *  Этап (Новый → Отгружено) ставится на все КБ разом, «Авто» возвращает этапы по фактам (ТК выдана, набрано,
 *  задания, ГП на складе, отгрузка). Блокер (ХОЛД, СТОП…) — с причиной, как «Поставить блокер» плана SUPPLYMAP.
 *  Отметки «ТК готова» и «КБ набрана» — отдельно от этапа: по фактам или вручную (да / нет / авто).
 *  «Отменён» закрывает проект — через окно с обязательной причиной; этап или «Вернуть в работу» возвращают его в работу.
 *  Закрыть и вернуть может только тот, кому «Проекты» открыты на правку (`canClose`). «Отгружено» по факту
 *  отгрузки ставится само. */
export function ProjectStatus({ project, status, blocker, canEdit, canClose = true, tcReady, kitPicked, tcManual, kitManual, stages = FALLBACK_STAGES, terminals = PROJECT_TERMINALS, blockers = PROJECT_BLOCKERS, api = kitsetStatusApi, floating = false, showBlocker = true, onChanged, onError }: {
  project: string;
  status: string;
  blocker: string;
  canEdit: boolean;
  /** Отмена проекта и возврат в работу — право «Проекты: правка»; без него меню без «Закрыть проект», а закрытый
   *  проект — только чип. По умолчанию — как `canEdit` (экран «Проекты» и так требует это право). */
  canClose?: boolean;
  /** Отметки проекта (сервер: `tc_ready`, `kit_picked`, `tc_manual`, `kit_manual`); не переданы — отметок нет. */
  tcReady?: boolean;
  kitPicked?: boolean;
  tcManual?: ProjectMarkerManual;
  kitManual?: ProjectMarkerManual;
  stages?: string[];
  terminals?: string[];
  blockers?: string[];
  /** Адаптер записи; по умолчанию — «Проекты». */
  api?: ProjectStatusApi;
  /** Меню поверх таблицы с прокруткой (лист «Загрузка цеха»): позиция по кнопке, а не внутри ячейки, чтобы не обрезалось. */
  floating?: boolean;
  /** Чип блокера рядом с этапом; `false` — блокер показан своей колонкой (таблица «Проекты»), меню его всё равно снимает. */
  showBlocker?: boolean;
  /** Получает карточку проекта, если адаптер её вернул; без неё (план) список перечитывает сам экран. */
  onChanged: (card: KitsetCard | null) => void;
  onError?: (text: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [holdKind, setHoldKind] = useState("");
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [pendingStage, setPendingStage] = useState<string | null>(null);
  const [pendingClose, setPendingClose] = useState<string | null>(null);
  // Набрана причина блокера, а меню закрывают (Esc, щелчок мимо): сначала вопрос, введённое не теряется молча.
  const [discarding, setDiscarding] = useState(false);
  const typed = useRef(false);
  typed.current = Boolean(holdKind && reason.trim());
  const box = useRef<HTMLSpanElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState<CSSProperties | undefined>(undefined);
  const closed = terminals.includes(status);

  useEffect(() => {
    if (!open) return;
    const outside = (event: MouseEvent) => { if (box.current && !box.current.contains(event.target as Node)) leave(); };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") leave(); };
    document.addEventListener("mousedown", outside);
    document.addEventListener("keydown", escape);
    return () => { document.removeEventListener("mousedown", outside); document.removeEventListener("keydown", escape); };
  }, [open]);

  /** Закрыть меню; с набранной причиной — спросить. */
  function leave() {
    if (typed.current) { setDiscarding(true); return; }
    setOpen(false);
  }
  useEffect(() => { if (!open) setDiscarding(false); }, [open]);
  // Первый пункт — в фокус при открытии; плавающее меню до расстановки скрыто (visibility), поэтому ждём `place`.
  useEffect(() => { if (open && (!floating || place)) focusFirstMenuItem(menu.current); }, [open, floating, place]);
  // Плавающее меню: под кнопкой, у нижнего края окна — над ней; прокрутка и смена размера закрывают его.
  useLayoutEffect(() => {
    if (!floating || !open || !box.current || !menu.current) { setPlace(undefined); return; }
    const anchor = box.current.getBoundingClientRect();
    const height = menu.current.offsetHeight;
    const width = menu.current.offsetWidth;
    const below = anchor.bottom + 6;
    const top = below + height > window.innerHeight - 8 ? Math.max(8, anchor.top - 6 - height) : below;
    setPlace({ position: "fixed", top, left: Math.max(8, Math.min(anchor.left, window.innerWidth - width - 8)) });
  }, [floating, open, holdKind, error]);
  useEffect(() => {
    if (!floating || !open) return;
    const resize = () => setOpen(false);
    const scroll = (event: Event) => { if (!menu.current?.contains(event.target as Node)) setOpen(false); };
    window.addEventListener("resize", resize);
    window.addEventListener("scroll", scroll, true);
    return () => { window.removeEventListener("resize", resize); window.removeEventListener("scroll", scroll, true); };
  }, [floating, open]);

  const running = useRef(false);
  async function run(payload: ProjectStatusAction) {
    // Ссылка: второй щелчок в том же такте ещё видит `busy` = false.
    if (busy || running.current) return;
    running.current = true;
    setBusy(true); setError("");
    try {
      const card = await api.setStatus(project, payload);
      setOpen(false); setHoldKind(""); setReason("");
      onChanged(card);
    } catch (reason) {
      const text = reason instanceof Error ? reason.message : "Статус не изменён";
      setError(text); onError?.(text);
    } finally { running.current = false; setBusy(false); }
  }

  /** Этап проекта — через окно подтверждения с предпросмотром (пропущенные этапы, предупреждения, причина назад). */
  async function applyStage(value: string, reason: string, previewToken: string, confirmCancel: boolean, confirmNotReady: boolean) {
    const card = await api.setStatus(project, { action: "status", value, reason, preview_token: previewToken, ...(confirmCancel ? { confirm_cancel: true } : {}), ...(confirmNotReady ? { confirm_not_ready: true } : {}) });
    setPendingStage(null);
    onChanged(card);
  }
  function pickStage(value: string) { setOpen(false); setError(""); setPendingStage(value); }
  /** Закрытие проекта — через окно с причиной (`ProjectCloseDialog`). */
  async function applyClose(value: string, reason: string) {
    const card = await api.setStatus(project, { action: "status", value, text: reason });
    setPendingClose(null);
    onChanged(card);
  }

  const marks = <ProjectMarks tcReady={tcReady} kitPicked={kitPicked} tcManual={tcManual} kitManual={kitManual} />;
  const manualOf = (field: ProjectMarkerField) => (field === "tc_ready" ? tcManual : kitManual) ?? "авто";
  const blockChip = blocker && showBlocker ? <StatusChip status={blocker} title="Активный блокер из журнала проекта" /> : null;
  if (!canEdit) return <span className="proj-status"><StatusChip status={status} />{marks}{blockChip}</span>;
  // Закрытый проект без права его вернуть: смена этапа вернула бы его в работу — показываем только чип.
  if (closed && !canClose) return <span className="proj-status"><StatusChip status={status} title="Вернуть в работу может тот, кому «Проекты» открыты на правку" />{marks}{blockChip}</span>;
  // Кнопка, меню и окна не пускают щелчок к плитке (она открыла бы карточку); щелчок по отметкам и блокеру —
  // открывает карточку, как по любому месту плитки. Окна — порталы, но события React идут по дереву компонентов.
  const keep = (event: { stopPropagation: () => void }) => event.stopPropagation();

  return <span className="proj-status" ref={box} onKeyDown={(event) => {
    // Плитка открывает карточку по Enter — клавиши меню до неё не доходят; Escape закрывает меню.
    event.stopPropagation();
    if (event.key === "Escape") leave();
  }}>
    <button type="button" className="proj-status-btn" aria-haspopup="menu" aria-expanded={open}
      aria-label={`Статус проекта ${project}: ${status}${blocker ? `, блокер ${blocker}` : ""}`} onClick={(event) => { keep(event); setOpen(!open); }}>
      <StatusChip status={status}>{status || "—"}<span className="proj-status-caret" aria-hidden="true">▾</span></StatusChip>
    </button>
    {marks}
    {blockChip}
    {open && <div className="proj-status-menu" ref={menu} style={floating ? place ?? { visibility: "hidden" } : undefined} role="menu" aria-label={`Статус проекта ${project}`} onClick={keep}
      onKeyDown={(event) => menuArrowKeys(menu.current, event)}>
      <div className="psm-head">Этап</div>
      <div className="psm-row">
        {stages.map((stage) => <button type="button" key={stage} role="menuitemradio" aria-checked={stage === status} disabled={busy}
          className={`psm-item${stage === status ? " on" : ""}`} data-tone={statusTone(stage)} onClick={() => pickStage(stage)}>{stage}</button>)}
        <button type="button" role="menuitem" className="psm-item" disabled={busy} title="Снять ручные этапы: статус по фактам (задания, склад, отгрузка)"
          onClick={() => pickStage(STAGE_AUTO)}>{closed ? "Вернуть в работу" : "Авто"}</button>
      </div>
      {status === "Отгружено" && <div className="psm-note">Отгрузка по факту ставит «Отгружено» и сильнее ручного этапа.</div>}
      <div className="psm-head">Отметки</div>
      {MARKER_ROWS.map(([field, label]) => <div className="psm-row psm-marks" key={field} role="group" aria-label={`Отметка ${label}`}>
        <span className="psm-mark-name">{label === "ТК" ? "ТК готова" : "КБ набрана"}</span>
        {MARKER_VALUES.map((value) => <button type="button" key={value} role="menuitemradio" aria-checked={manualOf(field) === value} disabled={busy}
          aria-label={`${label}: ${value}`} className={`psm-item${manualOf(field) === value ? " on" : ""}`}
          title={value === "авто" ? "По фактам" : `Поставить вручную: ${value}`} onClick={() => void run({ action: "marker", field, value })}>{value}</button>)}
      </div>)}
      <div className="psm-head">Блокер</div>
      <div className="psm-row">
        {blocker
          ? <button type="button" role="menuitem" className="psm-item" disabled={busy} onClick={() => void run({ action: "unblock" })}>Снять {blocker}</button>
          : blockers.map((kind) => <button type="button" key={kind} role="menuitem" disabled={busy}
            className={`psm-item${holdKind === kind ? " on" : ""}`} data-tone={statusTone(kind)} onClick={() => { setHoldKind(kind); setError(""); }}>{kind}</button>)}
      </div>
      {!blocker && holdKind && <form className="psm-reason" onSubmit={(event) => { event.preventDefault(); void run({ action: "block", value: holdKind, text: reason }); }}>
        <AutoTextarea autoFocus aria-label={`Причина ${holdKind}`} placeholder={`Причина ${holdKind}`} value={reason} onChange={setReason} />
        <button type="submit" className="primary small" disabled={busy || !reason.trim()}>Поставить</button>
      </form>}
      {discarding && <div className="psm-ask" role="alert">
        <span>{UNSAVED_QUESTION}</span>
        <span className="psm-ask-end">
          <button type="button" className="secondary small" autoFocus onClick={() => setDiscarding(false)}>Вернуться</button>
          <button type="button" className="danger small" onClick={() => { setReason(""); setHoldKind(""); setDiscarding(false); setOpen(false); }}>Закрыть без сохранения</button>
        </span>
      </div>}
      {canClose && <>
        <div className="psm-head">Закрыть проект</div>
        <div className="psm-row">
          {terminals.map((terminal) => <button type="button" key={terminal} role="menuitemradio" aria-checked={terminal === status} disabled={busy || terminal === status}
            aria-haspopup="dialog" className={`psm-item${terminal === status ? " on" : ""}`} data-tone={statusTone(terminal)}
            onClick={() => { setOpen(false); setError(""); setPendingClose(terminal); }}>{terminal}</button>)}
        </div>
      </>}
      {error && <div className="psm-error" role="alert">{error}</div>}
    </div>}
    {(pendingStage !== null || pendingClose !== null) && <span className="proj-status-dialogs" onClick={keep}>
      {pendingStage !== null && <StageChangeDialog project={project} current={status} value={pendingStage}
        loadPreview={() => api.stagePreview(project, pendingStage)}
        apply={(why, token, confirmCancel, confirmNotReady) => applyStage(pendingStage, why, token, confirmCancel, confirmNotReady)} onClose={() => setPendingStage(null)} />}
      {pendingClose !== null && <ProjectCloseDialog project={project} value={pendingClose}
        apply={(why) => applyClose(pendingClose, why)} onClose={() => setPendingClose(null)} />}
    </span>}
  </span>;
}
