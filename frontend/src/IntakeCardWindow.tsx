import { Fragment, useEffect, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from "react";
import { shippingApi, type ShipmentLine } from "./api";
import { ActState, OtkFactsText } from "./IntakeOtk";
import { GrnLink, type MenuItem } from "./IntakeBoardView";
import { Banners, BoxesEditor, NoUpdWindow, onlyUpdBlocks, readyToShip, ShipWithoutDataWindow, useMutate, useShipmentPrint, type Mutate, type Report } from "./ShipmentCard";
import { checkQuantity, isQuantityError } from "./shipQuantity";
import "./intakeCardWindow.css";
import { IntakeProjectBlocks, type DeliveryGroup } from "./IntakeProjectBlocks";
import { IntakeShipmentInfo } from "./IntakeShipmentInfo";
import { correctionsOfActs, ItemCorrections, ItemCorrectionWindow, UndoCorrectionWindow, type FixAct } from "./ItemCorrection";
import { FieldScope } from "./InlineField";
import { NOTHING, type Result } from "./ServerSaid";
import { refreshed, ShipmentHistoryForm, updLabel } from "./ShipmentData";
import { ShipmentStageChip } from "./ShipmentStageChip";
import { ShipmentUpdScan } from "./ShipmentUpdScan";
import { editableKeys } from "./shipmentSaves";
import { useCanScan } from "./rights";
import { serverDay, shopNow } from "./serverTime";
import "./deliveryFields.css";
import type { ItemAddressee, ProjectAddressee } from "./api";
import { ItemDeliveryWindow, ProjectDataWindow } from "./ProjectData";
import { PageWindow } from "./PageWindow";
import { needsTrack } from "./carriers";
import { formatDate, formatDay, formatNumber, NBSP } from "./format";
import { acceptRowText, closingGaps, EARLY_PILL, firstGapField, updGapAction, type ActionId, type BoardCard, type CardAction } from "./intakeBoard";
import { handedOf, leftOf } from "./IntakeWindow";
import { num, packable, permittedPack, recentShipment, SHIPPED_DAYS } from "./intakeStages";
import { lineGrns, type ActShare } from "./dispatchPositionRows";
import type { DispatchShipment, IntakeAct, IntakeRow } from "./productionIntakeApi";
import { shipmentGaps } from "./intakeBoard";
import { shipmentTitle } from "./shipmentTitle";
import { useLeaveAsk, useUnsavedGuard } from "./EditSection";
import { useNotClosed } from "./useNotClosed";
import { useConfirm } from "./useConfirm";

/* Окно карточки доски (владелец 27.11: «как сейчас — удобно»): сверху — что это, главная кнопка и «почему нельзя дальше»,
   у отправки — шаги документов по порядку (PL → DN → УПД → трек), ниже — строки по КБ и правка данных на месте
   (`IntakeShipmentInfo`: карандаш у поля или «Редактировать» блока). */

const dash = <span className="muted">—</span>;
const UPD_WORDS = ["тип УПД", "№ УПД", "файл УПД", "разрешение на отгрузку без УПД"];
/** Что в окне открыть сразу: подпись поля, у которого стоит карандаш, или «file» — выбор файла УПД. */
export type FocusField = string;
export const FOCUS_OF: Partial<Record<ActionId, FocusField>> = { "enter-upd": "УПД", "enter-upd-number": "№ УПД", "enter-upd-file": "file", "enter-track": "Трек" };
/** Куда ведёт главная кнопка карточки в окне: «Заполнить данные…» — на первое пустое поле. */
export function focusOf(action: CardAction, shipment: DispatchShipment | undefined): FocusField | null {
  return FOCUS_OF[action.id] ?? (action.id === "fill" && shipment ? firstGapField(shipment) : null);
}

/** `canRollback` — руководитель: откат приёмки, откат отгрузки и «Отметить отгруженной без данных» (один гейт).
 *  `canManage` — менеджер отгрузки: «Отменить заявку…». */
export interface WindowRights { canEdit: boolean; canHistory: boolean; canWarehouse: boolean; canRollback: boolean; canManage?: boolean;
  /** «Смотреть как сотрудник»: окно только для просмотра — печать этикеток и перевыпуск скрыты. */
  viewing?: boolean }

/** Редкие действия отправки: перевыпуск и исправление истории — на месте тела окна, откат — строкой над ним, остальные — своим
 *  окном. */
type Rare = "reissue" | "rollback" | "bare" | "noupd" | "history" | "scan";
const SHIPPABLE = ["Собрана", "Упакована"];
const SHIPPED = ["Отгружена", "Закрыта"];
const ACTIVE = ["Новая", "Собрана", "Упакована"];
const DONE = ["Закрыта", "Отменена"];
/** Чего ждёт отгруженная, чтобы закрыться (`closingGaps`), — словами после «нет». */
const NO_WORDS: Record<string, string> = { "файл УПД": "файла УПД", "трек-номер": "трек-номера", "дата отгрузки": "даты отгрузки" };
/** Набор со склада сервер делает у новой и набранной (`Shipment.pick`); упакованную не добирают. */
const PICKABLE = ["Новая", "Собрана"];
const pieces = (quantity: number, unit: string) => `${formatNumber(Math.round(quantity * 100) / 100)}${NBSP}${unit}`;
/** Акты приёмки, из которых набраны строки: их штуки можно исправить на другую КБ. Отгруженное до актов и ответ старого
 *  сервера (без `lots`) акта не называют — исправлять нечего. `named` — КБ с проектом: в отправке их несколько. */
function actsOf(lines: ShipmentLine[], named: boolean): FixAct[] {
  const acts = new Map<string, FixAct>();
  for (const line of lines) for (const lot of line.lots ?? []) {
    if (!lot.act_id || num(lot.quantity) <= 0) continue;
    acts.set(lot.grn, { grn: lot.grn, unit: line.unit, item: named ? `${line.project} ${line.item_index}` : line.item_index,
      quantity: String(num(lot.quantity) + num(acts.get(lot.grn)?.quantity)) });
  }
  return [...acts.values()];
}

/** «Набрать со склада» (прежняя кнопка «Действия…»): тот же `/pick`, без вопроса, как было. Сколько добрать —
 *  подсказка по свободному остатку КБ (`freeOf`); набирает сервер из того, что есть. */
export interface PickState { show: boolean; reason: string; free: number | null; unit: string }
export function pickState(shipment: DispatchShipment, canWarehouse: boolean, freeOf?: (line: ShipmentLine) => number | null): PickState {
  const short = shipment.lines.filter((line) => num(line.shortage) > 0);
  const unit = short[0]?.unit ?? "шт";
  if (!canWarehouse || !short.length || !ACTIVE.includes(shipment.status)) return { show: false, reason: "", free: null, unit };
  if (!PICKABLE.includes(shipment.status)) return { show: true, reason: "упакованную не добрать — сначала «Изменить упаковку…»", free: null, unit };
  // Свободный остаток одной КБ делят все её строки: две строки одной КБ не считают его дважды.
  const left = new Map<string, number>();
  let free: number | null = 0;
  for (const line of short) {
    const key = `${(line.project ?? "").trim().toUpperCase()}|${line.item_index}`;
    if (!left.has(key)) { const known = freeOf?.(line) ?? null; if (known === null) { free = null; break; } left.set(key, Math.max(0, known)); }
    const take = Math.min(num(line.shortage), left.get(key)!);
    left.set(key, left.get(key)! - take);
    free += take;
  }
  return { show: true, reason: free === 0 ? "на складе нет свободных штук этих КБ" : "", free, unit };
}

/** Набор: сервер берёт из того, что есть; после ответа окно говорит, сколько набрано на самом деле, из скольких ждали. */
function pickNow(shipment: DispatchShipment, title: string, mutate: Mutate, pick: PickState) {
  const before = shipment.lines.reduce((sum, line) => sum + num(line.picked), 0);
  return mutate(`pick:${shipment.id}`, () => shippingApi.action(shipment.id, "pick", shipment.version), (result) => {
    const next = (result as { shipment?: DispatchShipment }).shipment;
    const added = next ? Math.round((next.lines.reduce((sum, line) => sum + num(line.picked), 0) - before) * 100) / 100 : null;
    if (added === 0) return { partial: "Набирать нечего: на складе нет свободных штук этих КБ" };
    if (added === null) return `Заявка набрана из доступного остатка: ${title}`;
    if (pick.free !== null && added < pick.free) return { partial: `Набрано ${pieces(added, pick.unit)} из ${pieces(pick.free, pick.unit)}: больше свободных штук на складе не нашлось` };
    return `Набрано ${pieces(added, pick.unit)}${pick.free !== null ? ` из ${pieces(pick.free, pick.unit)}` : ""}: ${title}`;
  });
}

/** «⋯» окна с разделителями (INT-12): обычная печать · то, что печатает этикетки или перевыпускает документы ·
 *  набор и отгрузка без данных · отмена и откат. Поведение клавиш — как у «⋯» карточек доски. */
function WindowMenu({ groups, label }: { groups: MenuItem[][]; label: string }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLSpanElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const close = (back: boolean) => { setOpen(false); if (back) trigger.current?.focus(); };
  const entries = () => [...(box.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not(:disabled)') ?? [])];
  useEffect(() => {
    if (!open) return;
    entries()[0]?.focus();
    const away = (event: MouseEvent) => { if (!box.current?.contains(event.target as Node)) setOpen(false); };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") { event.stopPropagation(); close(true); } };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", escape, true);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", escape, true); };
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
  const shown = groups.filter((group) => group.length);
  if (!shown.length) return null;
  const move = (event: ReactKeyboardEvent) => {
    const list = entries(); const at = list.indexOf(document.activeElement as HTMLButtonElement);
    const step = event.key === "ArrowDown" ? 1 : event.key === "ArrowUp" ? -1 : event.key === "Home" ? -at : event.key === "End" ? list.length - 1 - at : 0;
    if (!step && event.key !== "Home") { if (event.key === "Tab") close(false); return; }
    event.preventDefault();
    list[(at + step + list.length) % list.length]?.focus();
  };
  return <span className="board-menu" ref={box}>
    <button type="button" ref={trigger} className="secondary small board-menu-btn" aria-haspopup="menu" aria-expanded={open} aria-label={`Ещё действия: ${label}`}
      onClick={() => setOpen(!open)} onKeyDown={(event) => { if (event.key === "ArrowDown" && !open) { event.preventDefault(); setOpen(true); } }}>⋯</button>
    {open && <span className="board-menu-list" role="menu" onKeyDown={move}>{shown.map((group, index) => <Fragment key={index}>
      {index > 0 && <span role="separator" className="icw-menu-sep" />}
      {group.map((item) => <button key={item.label} type="button" role="menuitem" disabled={item.disabled} onClick={() => { close(true); item.run(); }}>{item.label}</button>)}
    </Fragment>)}</span>}
  </span>;
}

function ShipmentMenu({ shipment, past, rights, title, open, mutate, pick, onPrintError, fix, confirm }: {
  shipment: DispatchShipment;
  /** Уехала больше месяца назад: печать и недостающие документы — да, перевыпуск и откат — нет. */
  past: boolean;
  rights: WindowRights; title: string; open: (rare: Rare) => void; mutate: Mutate; pick: PickState; onPrintError: (text: string) => void;
  confirm: ReturnType<typeof useConfirm>[0];
  /** «Исправить позицию…»: нет — исправлять нечего или некому. */
  fix?: () => void;
}) {
  const { print, printLabels, printError, canPrintDocs, dnGaps } = useShipmentPrint(shipment);
  const canScan = useCanScan();
  useEffect(() => { if (printError) onPrintError(printError); }, [printError]); // eslint-disable-line react-hooks/exhaustive-deps
  const got = shipment.lines.some((line) => num(line.picked) > 0);
  const shipped = SHIPPED.includes(shipment.status);
  // Старые отправки и неполные ответы приходят без `boxes` / `places` (как null в релизе 92): окно не должно падать.
  const places = shipment.places || (shipment.boxes ?? []).length;
  const prints: MenuItem[] = [], reprints: MenuItem[] = [], moves: MenuItem[] = [], undo: MenuItem[] = [];
  if (got && canPrintDocs && shipment.pl_number) prints.push({ label: "Печать PL", run: () => void print("pl") });
  if (got && canPrintDocs && shipment.dn_number) prints.push({ label: dnGaps.length ? `Печать DN — не хватает: ${dnGaps.join(", ")}` : "Печать DN", disabled: dnGaps.length > 0, run: () => void print("dn") });
  // Этикетки коробов и перевыпуск — отдельной группой и только через вопрос: один клик по пункту ничего не печатает.
  // Как на main («Действия…» открывались только с правом отгрузки): этикетки — тому, кто правит отгрузку и печатает;
  // в «Смотреть как сотрудник» группы нет вовсе.
  const reprinting = rights.canEdit && !rights.viewing && !past;
  if (reprinting && canPrintDocs && got && shipment.pl_number) reprints.push({ label: "Печать этикеток коробов…", run: async () => {
    if (await confirm({ title: `Напечатать этикетки коробов ${shipment.pl_number}?`, text: `${places ? `Мест: ${places}. ` : ""}Откроется окно печати.`, action: "Напечатать" })) void printLabels();
  } });
  if (reprinting && got && shipment.pl_number && (ACTIVE.includes(shipment.status) || shipment.status === "Отгружена")) reprints.push({ label: "Перевыпустить PL/DN…", run: () => open("reissue") });
  if (pick.show) moves.push({ label: pick.reason ? `Набрать со склада — ${pick.reason}` : pick.free ? `Набрать со склада · до ${pieces(pick.free, pick.unit)}` : "Набрать со склада",
    disabled: Boolean(pick.reason), run: () => void pickNow(shipment, title, mutate, pick) });
  // «Взять данные КБ» (прежняя кнопка в «Организация, получатель и адрес»): снимок доставки заново из КБ, без вопроса, как было.
  if (rights.canEdit && !rights.viewing && ACTIVE.includes(shipment.status) && shipment.delivery_snapshot_at) moves.push({ label: "Взять данные КБ", run: () => void mutate(
    `head:${shipment.id}:refresh`, () => shippingApi.head(shipment.id, { version: shipment.version, refresh_delivery: true }), refreshed) });
  // Бумажная УПД со сканера ПК склада; ЭДО — файлом, «Загрузить» в «Документах».
  if (canScan && !rights.viewing && shipment.upd_type !== "ЭДО" && shipment.upd_type !== "БЕЗ УПД" && shipment.status !== "Новая" && editableKeys(shipment, rights.canEdit).has("upd_url")) moves.push({ label: "Сканировать УПД…", run: () => open("scan") });
  if (rights.canWarehouse && onlyUpdBlocks(shipment)) moves.push({ label: "Разрешить отгрузку без УПД…", run: () => open("noupd") });
  if (rights.canRollback && got && SHIPPABLE.includes(shipment.status) && !readyToShip(shipment) && (shipment.missing_ship ?? []).length > 0) moves.push({ label: "Отметить отгруженной без данных…", run: () => open("bare") });
  if (rights.canManage && ACTIVE.includes(shipment.status)) undo.push({ label: "Отменить заявку…", run: async () => {
    if (await confirm({ title: `Отменить заявку ${title}?`, text: "Набранное вернётся на склад.", action: "Отменить заявку", danger: true })) void mutate(`cancel:${shipment.id}`, () => shippingApi.action(shipment.id, "cancel", shipment.version), `Заявка отменена: ${title} — набранное вернулось на склад`);
  } });
  if (fix) undo.push({ label: "Исправить позицию…", run: fix });
  if (rights.canRollback && shipped) undo.push({ label: "Откатить отгрузку…", run: () => open("rollback") });
  return <WindowMenu groups={[prints, reprints, moves, undo]} label={title} />;
}

/** «Заказано» до отгрузки (прежнее поле «Действия…»): карандаш → поле, Enter или уход сохраняет, Esc отменяет. Штуки —
 *  целым числом, не меньше набранного (те же проверки, что у сервера `set_requested`); отказ — под полем, запрос не уходит. */
function RequestedCell({ line, shipment, mutate, busy }: { line: ShipmentLine; shipment: DispatchShipment; mutate: Mutate; busy: boolean }) {
  const [draft, setDraft] = useState<string | null>(null);
  const [problem, setProblem] = useState("");
  // Enter и уход из поля оба зовут сохранение: второй вызов при уже идущем запросе молча пропускается (не второй PUT с той же версией).
  const saving = useRef(false);
  // Открытое поле с другим числом или с отказом под ним — несохранённая правка: закрытие окна и переходы спрашивают.
  useUnsavedGuard(draft !== null && (Boolean(problem) || draft.trim() !== String(line.requested ?? "").trim()), `Заказано ${line.item_index}`, shipment.id);
  const shown = num(line.requested) > 0 ? pieces(num(line.requested), line.unit) : "—";
  const save = async () => {
    if (draft === null || saving.current) return;
    const checked = checkQuantity(draft, { unit: line.unit });
    if (isQuantityError(checked)) { setProblem(checked.error); return; }
    if (checked.value < num(line.picked)) { setProblem(`уже набрано ${formatNumber(num(line.picked))} — сначала верните на склад`); return; }
    if (checked.value === num(line.requested)) { setDraft(null); setProblem(""); return; }
    saving.current = true;
    try {
      const saved = await mutate(`qty:${line.id}`, () => shippingApi.setRequested(shipment.id, shipment.version, line.id, checked.text), `Заказанное количество сохранено: ${line.item_index}`);
      if (saved) { setDraft(null); setProblem(""); }
    } finally { saving.current = false; }
  };
  const keys = (event: ReactKeyboardEvent<HTMLInputElement>) => {
    if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); setDraft(null); setProblem(""); }
    if (event.key === "Enter") { event.preventDefault(); void save(); }
  };
  if (draft === null) return <span className="icw-qty">{shown}<button type="button" className="inline-field-pencil" disabled={busy} aria-label={`Изменить: Заказано ${line.item_index}`}
    title="Изменить заказанное количество" onClick={() => setDraft(String(line.requested ?? ""))} /></span>;
  return <span className="icw-qty-edit"><input className={problem ? "ship-qty invalid" : "ship-qty"} aria-label={`Заказано ${line.item_index}`} aria-invalid={problem ? true : undefined}
    type="text" inputMode="decimal" autoComplete="off" autoFocus value={draft} disabled={busy} onKeyDown={keys}
    onChange={(event) => { setDraft(event.target.value); setProblem(""); }} onBlur={() => void save()} />
    {problem && <small className="tone-danger ship-row-error" role="alert">{problem}</small>}</span>;
}

/** Откат отгрузки: причина обязательна, без неё кнопка недоступна (как было в «Действия…»). */
function RollbackForm({ shipment, title, busy, mutate, done }: { shipment: DispatchShipment; title: string; busy: boolean; mutate: Mutate; done: () => void }) {
  const [reason, setReason] = useState("");
  useUnsavedGuard(Boolean(reason.trim()), "Откат отгрузки", shipment.id);
  const send = () => {
    if (!reason.trim()) return;
    void mutate(`unship:${shipment.id}`, () => shippingApi.unship(shipment.id, shipment.version, reason.trim()), `Отгрузка откатена: ${title} снова на складе, этап «Упаковано»`)
      .then((saved) => { if (saved) done(); });
  };
  return <div className="ship-rollback" role="group" aria-label={`Откат отгрузки ${title}`}>
    <label>Причина отката<input autoFocus aria-label={`Причина отката ${title}`} maxLength={2000} placeholder="например: нажали «Отгрузить» по ошибке, груз на складе" value={reason} onChange={(event) => setReason(event.target.value)} /></label>
    <button type="button" className="primary danger" disabled={busy || !reason.trim()} onClick={send}>Откатить в «Упаковано»</button>
    <button type="button" className="secondary" onClick={done}>Не откатывать</button>
  </div>;
}

/** `warn` — документа не хватает или он не годится: ни галочки, ни зелёного; кнопка, если есть, остаётся. */
function Step({ index, title, done, value, button, warn = "" }: { index: number; title: string; done: boolean; value?: ReactNode; button?: ReactNode; warn?: string }) {
  return <li className={`board-step${warn ? " is-warn" : done ? " is-done" : ""}`} data-step={title}>
    <span className="board-step-title">{index} {title}</span>
    <span className="board-step-value">{warn ? <><span className="tone-warn">{warn}</span>{button && <span className="icw-step-act">{button}</span>}</> : done ? <><span className="tone-ok" aria-hidden="true">✓</span> {value}</> : button ?? <span className="muted">нет</span>}</span>
  </li>;
}

export function IntakeCardWindow({ card, rights: given, focus, busy, docLink, shares, piecesReady, onAccept, onAction, onShipment, onConflict, onDelivery, page, onOwnAction, onReport, stageOf, groups = [], projectCard, deliveryItems = [], onReload, onRollback, onPrintLabel, freeOf, close }: {
  card: BoardCard; rights: WindowRights; focus: FocusField | null; busy: boolean;
  docLink: (shipment: DispatchShipment, document: "pl" | "dn") => ReactNode;
  /** Сколько сдал цех по КБ и ещё не принято. */
  piecesReady: (kb: IntakeRow) => number;
  /** «Принять выбранные»: только отмеченные КБ. */
  onAccept: (kbs: IntakeRow[]) => void;
  /** Остаток КБ на складе по актам приёмки. */
  shares: (kb: IntakeRow) => ActShare[];
  onAction: (card: BoardCard, action: CardAction) => void;
  onShipment: (next: DispatchShipment) => void;
  /** Итог действия, которое выполнил экран по кнопке этой карточки («Отгрузить», «Сформировать PL»…): окно лежит поверх экрана,
   *  его сообщений под ним не видно. */
  page?: { error: string; result: Result };
  /** Начато действие самой карточки: прежний итог экрана больше не о том. */
  onOwnAction?: () => void;
  /** Карточку закрыли раньше ответа: чем кончилось действие её маленького окна, говорит экран. */
  onReport?: Report;
  /** Слово этапа любой отправки экрана — для мест в «Исправить позицию…». */
  stageOf?: (shipmentId: string) => string | undefined;
  onConflict: () => Promise<void> | void;
  /** «Доставка КБ»: окно доставки; `only` — только КБ одной группы. */
  onDelivery: (card: BoardCard, only?: string[]) => void;
  /** Доставка КБ карточки без отправки: группы одинаковой доставки и карточка проекта. */
  groups?: DeliveryGroup[];
  projectCard?: ProjectAddressee | null;
  /** Доставка КБ проекта: форма правки открывается на месте тела окна, а не поверх него. */
  deliveryItems?: ItemAddressee[];
  onReload?: () => Promise<void> | void;
  onRollback: (kb: IntakeRow, act: IntakeAct, onStock: number) => void;
  onPrintLabel: (grn: string) => void;
  /** Свободный остаток КБ строки отправки на складе (принято минус взятое в отправки); `null` — неизвестно. */
  freeOf?: (line: ShipmentLine) => number | null;
  close: () => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const shipment = card.shipment;
  // Уехавшая больше месяца назад открывается той же карточкой, но её уже не перевыпускают, не откатывают и не исправляют позиции;
  // недостающие документы и история — да. Дата отгрузки не записана или ещё впереди — о возрасте сказать нечего.
  const past = Boolean(shipment?.shipped_at && SHIPPED.includes(shipment.status) && !recentShipment(shipment, shopNow()) && String(shipment.shipped_at).slice(0, 10) < serverDay(shopNow()));
  const rights = past ? { ...given, canRollback: false } : given;
  const [confirm, confirmWindow] = useConfirm();
  const [editing, setEditing] = useState<{ kind: "delivery"; items: string[] } | { kind: "plan" } | null>(null);
  const startDelivery = (items: string[]) => setEditing(deliveryItems.some((item) => items.includes(item.item_index)) ? { kind: "delivery", items } : { kind: "plan" });
  const [positionsOpen, setPositionsOpen] = useState(true);
  const [rare, setRare] = useState<Rare | null>(null);
  // «Исправить позицию…»: чьи штуки исправляют и какое исправление отменяют (по id — после перечитывания версия новая).
  const [fixing, setFixing] = useState<{ title: string; acts: FixAct[] } | null>(null);
  const [undoingId, setUndoingId] = useState("");
  // Свои баннеры: окно лежит поверх страницы, её сообщений не видно.
  const { busy: rareBusy, error: rareError, notice: rareNotice, said: rareSaid, mutate: plainMutate, report: plainReport, setError: setRareError } = useMutate(onReload ?? (() => undefined));
  // Один запрос окна за раз: `busy` из замыкания старого рендера его не держит (уход из «Заказано» и клик по «Вернуть…»
  // в одном движении). Действие во время сохранения получает понятный отказ, а не 409 с прежней версией.
  const inFlight = useRef(false);
  /** Правка на месте сохранена — прежний итог уже не о том, что на экране; следующий итог карточки его снова покажет. */
  const [quiet, setQuiet] = useState(false);
  const own = () => { onOwnAction?.(); setQuiet(false); };
  /** Итог маленького окна поверх карточки: оно уже закрылось, говорит карточка — и когда идёт другая правка, тоже. */
  const shown = useRef(true);
  useEffect(() => { shown.current = true; return () => { shown.current = false; }; }, []);
  const report: Report = async (outcome) => {
    if (!shown.current) { await onReport?.(outcome); return; }
    own(); await plainReport(outcome); setQuiet(false);
  };
  const refuse = (text: string) => { own(); setRareError(text); };
  const edited = (next: DispatchShipment) => { onOwnAction?.(); setQuiet(true); onShipment(next); };
  const mutate: Mutate = async (key, operation, message) => {
    own();
    if (inFlight.current) { refuse("Подождите: сохраняется предыдущая правка — повторите действие после неё"); return false; }
    inFlight.current = true;
    try { return await plainMutate(key, operation, message); } finally { inFlight.current = false; setQuiet(false); }
  };
  /** Перевыпуск и откат уводят от полей: несохранённую правку сначала спрашиваем. */
  const openRare = (next: Rare) => (next === "reissue" || next === "rollback" || next === "history" || rare === "history" ? leave(() => setRare(next), shipment?.id) : setRare(next));
  const [history, setHistory] = useState({ dirty: false, busy: false });
  useUnsavedGuard(rare === "history" && history.dirty, "Исправление истории", shipment?.id);
  const takeable = card.column === "production" && card.group !== "waiting" && rights.canWarehouse ? card.started.filter((kb) => piecesReady(kb) > 0 || num(kb.remaining) > 0) : [];
  const [chosen, setChosen] = useState<ReadonlySet<string>>(() => new Set(takeable.filter((kb) => piecesReady(kb) > 0).map((kb) => kb.item_index)));
  const toggle = (index: string) => setChosen((current) => { const next = new Set(current); if (!next.delete(index)) next.add(index); return next; });
  const title = shipment ? shipmentTitle(shipment) : `${card.project}${card.customer ? ` · ${card.customer}` : ""}`;
  const pencilOf = (label: string) => box.current?.querySelector<HTMLElement>(`[data-label="${label}"] .inline-field-pencil`);
  const focusField = (field: FocusField) => {
    if (field === "file") box.current?.querySelector<HTMLElement>('button[aria-label^="Загрузить файл УПД"], button[aria-label^="Заменить файл УПД"]')?.click();
    else pencilOf(field)?.click();
  };
  useEffect(() => { if (focus) focusField(focus); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const notUpd = useNotClosed(shipment);  // уехала со всеми данными, но файл — не УПД: причина стоит, пока его не заменят
  const [leave, leaveWindow] = useLeaveAsk();
  const guardedClose = () => { if (!(rare === "history" && history.busy)) leave(close, shipment?.id); };
  const said = page ?? { error: "", result: NOTHING };
  const pageSaid = Boolean(said.error || said.result.done || said.result.said.length);
  /** Последний итог — один: действие экрана или самой карточки. */
  const banners = (more: string[] = []) => pageSaid ? <Banners error={said.error} notice={said.result.done} said={[...new Set([...said.result.said, ...more])]} />
    : <Banners error={quiet ? "" : rareError} notice={quiet ? "" : rareNotice} said={[...new Set([...(quiet ? [] : rareSaid), ...more])]} />;

  const bulk = takeable.filter((kb) => chosen.has(kb.item_index));
  // Досрочно — цех ещё ничего не сдал и КБ не дошла до «Готово»: те же слова, что в «⋯» карточки.
  const isEarly = (kb: IntakeRow) => piecesReady(kb) <= 0 && acceptRowText(kb, 0).pill === EARLY_PILL;
  // Главное действие — одно, внизу справа, глаголом с числом. «Принять» в окне производства — в строках КБ и одной
  // кнопкой «Принять выбранные» (2+ КБ), поэтому шапочной кнопки там нет.
  const rowAccept = card.action?.id === "accept" && takeable.length > 0;
  const waitingKbs = card.kbs.filter((kb) => packable(kb) > 0 && permittedPack(kb) <= 0 && !(kb as IntakeRow & { pack_auto_allowed?: boolean }).pack_auto_allowed);
  // «Разрешить…» — в строке КБ (ячейка «Разрешение»); общая кнопка внизу — только когда ждут две КБ и больше.
  const rowPermit = card.action?.id === "permit" && waitingKbs.length > 0;
  const primary = card.action && !rowAccept && !(rowPermit && waitingKbs.length < 2) ? card.action : null;
  const primaryLabel = (action: CardAction): string => {
    if (action.id === "ship" && shipment) {
      const totals = new Map<string, number>();
      for (const line of shipment.lines) if (num(line.picked) > 0) totals.set(line.unit, (totals.get(line.unit) ?? 0) + num(line.picked));
      const text = [...totals].map(([unit, quantity]) => `${formatNumber(Math.round(quantity * 100) / 100)}${NBSP}${unit}`).join(" · ");
      return text ? `Отгрузить ${text}` : action.label;
    }
    if (action.id === "permit") return waitingKbs.length > 1 ? `Разрешить упаковку · ${waitingKbs.length} КБ…` : action.label;
    return action.label;
  };
  const canFix = rights.canRollback && !rights.viewing;
  const joined = card.project.includes("+");
  const fixActs = shipment && canFix && shipment.status !== "Отменена" ? actsOf(shipment.lines, joined) : [];
  const head = <header className="page-head board-window-head">
    <div><h2>{title}</h2></div>
    <div className="board-window-actions">
      {shipment && <ShipmentStageChip shipment={shipment} />}
      {shipment && <ShipmentMenu shipment={shipment} past={past} rights={rights} title={title} open={openRare} mutate={mutate} pick={pickState(shipment, rights.canWarehouse, freeOf)} onPrintError={refuse} confirm={confirm}
        fix={shipment && fixActs.length ? () => openFix(shipment.pl_number || shipment.number, fixActs) : undefined} />}
      <button type="button" className="win-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={guardedClose}>×</button>
    </div>
  </header>;
  const foot = (primary || (bulk.length > 1)) ? <footer className="board-window-foot">
    {primary?.note && <small className="muted">{primary.note}</small>}
    {primary && <button type="button" className={primary.disabled ? "secondary" : "primary"} disabled={primary.disabled || busy}
      title={primary.note} onClick={() => { const field = focusOf(primary, shipment); if (field && shipment) focusField(field); else onAction(card, primary); }}>{primaryLabel(primary)}</button>}
    {!primary && bulk.length > 1 && <button type="button" className="primary" disabled={busy} onClick={() => onAccept(bulk)}>Принять выбранные · {bulk.length} КБ</button>}
  </footer> : null;
  const print = (grn: string) => <GrnLink grn={grn} canPrint={rights.canWarehouse} onPrint={onPrintLabel} />;
  const corrections = shipment ? shipment.corrections : correctionsOfActs(card.kbs);
  const undoing = canFix ? corrections?.find((note) => note.id === undoingId) : undefined;
  const fixed = (message: string) => { setFixing(null); setUndoingId(""); void mutate("item-fix", async () => null, message); };
  const openFix = (title: string, acts: FixAct[]) => leave(() => setFixing({ title, acts }), shipment?.id);
  const fixWindows = <>
    {confirmWindow}
    {fixing && <ItemCorrectionWindow {...fixing} shipmentId={shipment?.id} stageOf={stageOf} close={() => setFixing(null)} onDone={fixed} />}
    {undoing && <UndoCorrectionWindow note={undoing} close={() => setUndoingId("")} onDone={fixed} onStale={onReload} />}
  </>;
  const correctionList = <ItemCorrections notes={corrections} grn={print} onUndo={canFix ? (note) => leave(() => setUndoingId(note.id), shipment?.id) : undefined}
    hint={past ? `Отправка старше ${SHIPPED_DAYS} дней: позицию в ней исправляет руководитель командной строкой на сервере.` : undefined} />;

  if (!shipment) {
    const production = card.column === "production";
    return <PageWindow label={`Карточка ${title}`} close={guardedClose} size="table"><div ref={box}><section className="panel intake-window board-window">
      {head}
      {leaveWindow}
      {banners()}
      {fixWindows}
      {editing ? (editing.kind === "delivery"
        ? <ItemDeliveryWindow embedded project={card.project} items={deliveryItems.filter((item) => editing.items.includes(item.item_index))} close={() => setEditing(null)} onSaved={async () => { await onReload?.(); }} />
        : <ProjectDataWindow embedded project={card.project} customer={card.customer ?? ""} stored={projectCard as ProjectAddressee | undefined} canManage={rights.canEdit} close={() => setEditing(null)} onSaved={async () => { await onReload?.(); }} />)
      : <>
      <div className="board-table-wrap"><table className="board-table">
        <thead><tr>{takeable.length > 0 && <th aria-label="Принять"></th>}<th>КБ</th><th>Наименование</th>{production
          ? <><th className="num">Заказано</th><th className="num">Запущено</th><th className="num">Сдано цехом</th><th className="num">Принято</th><th className="num">Остаток</th><th>Задания</th></>
          : <><th>ГРН</th><th>Состояние</th><th>ОТК</th><th>Принято</th><th className="num">На складе</th><th className="num">Можно упаковать</th><th>Разрешение</th></>}</tr></thead>
        <tbody>{card.kbs.map((kb) => production
          ? <tr key={kb.item_index}>{takeable.length > 0 && <td className="bt-check">{takeable.includes(kb) ? <input type="checkbox" aria-label={`Отметить ${kb.item_index}`} checked={chosen.has(kb.item_index)} onChange={() => toggle(kb.item_index)} /> : null}</td>}<td className="bt-kb">{kb.item_index}</td><td className="bt-name">{kb.name}</td><td className="num" data-label="Заказано">{formatNumber(num(kb.needed))}</td><td className="num" data-label="Запущено">{num(kb.launched) > 0 ? formatNumber(num(kb.launched)) : dash}{num(kb.needed) > 0 && num(kb.launched) > num(kb.needed) && <span className="muted"> · сверх заказа {formatNumber(Math.round((num(kb.launched) - num(kb.needed)) * 100) / 100)}</span>}</td>
            <td className="num" data-label="Сдано цехом">{handedOf(kb) > 0 ? formatNumber(handedOf(kb)) : dash}</td><td className="num" data-label="Принято">{num(kb.accepted) > 0 ? formatNumber(num(kb.accepted)) : dash}</td>
            <td className="num" data-label="Остаток">{leftOf(kb) > 0 ? formatNumber(leftOf(kb)) : dash}
              {takeable.includes(kb) && rights.canWarehouse && <button type="button" className="secondary small icw-take" disabled={busy}
                aria-label={`${isEarly(kb) ? "Принять досрочно" : "Принять"} ${kb.item_index}`} onClick={() => onAccept([kb])}>{piecesReady(kb) > 0 ? `Принять ${formatNumber(piecesReady(kb))}${NBSP}${kb.unit}…` : isEarly(kb) ? "Принять досрочно…" : "Принять…"}</button>}</td>
            <td className="muted" data-label="Задания" title={kb.tasks.map((task) => `${task.number} · сдано ${task.delivered} из ${task.quantity}`).join("\n")}>{kb.tasks.map((task) => task.number).join(", ") || "—"}</td></tr>
          : (shares(kb).length ? shares(kb) : [null]).map((share, index) => <tr key={`${kb.item_index}:${share?.grn ?? index}`}>
            <td className="bt-kb">{kb.item_index}</td><td className="bt-name">{kb.name}</td>
            <td data-label="ГРН">{share?.grn ? print(share.grn) : dash}
              {share?.act && rights.canRollback && <> <button type="button" className="link-button" title="Карточка акта приёмки: откат" aria-label={`Откатить акт приёмки ${share.act.grn}`}
                onClick={() => onRollback(kb, share.act!, share.quantity)}>Откатить…</button></>}
              {share?.act && canFix && <> <button type="button" className="link-button item-fix-open" title="Приняли не ту КБ: штуки акта перейдут на верную" aria-label={`Исправить позицию ${kb.item_index}, акт ${share.act.grn}`}
                onClick={() => openFix(`${card.project} ${kb.item_index}`, [{ grn: share.act!.grn, quantity: share.act!.quantity, unit: kb.unit, item: kb.item_index }])}>Исправить позицию…</button></>}</td>
            <td data-label="Состояние">{share?.act?.grn_contract_version === 1 || share?.act?.quality_state ? <ActState act={share.act} /> : dash}</td>
            <td data-label="ОТК">{index === 0 ? <OtkFactsText row={kb} /> : ""}</td>
            <td data-label="Принято">{share?.act ? formatDay(share.act.received_at) : dash}</td>
            <td className="num" data-label="На складе">{share ? `${formatNumber(share.quantity)}${NBSP}${kb.unit}` : `${formatNumber(packable(kb))}${NBSP}${kb.unit}`}</td>
            <td className="num" data-label="Можно упаковать">{index === 0 ? formatNumber(permittedPack(kb)) : ""}</td>
            <td className={index === 0 && permittedPack(kb) <= 0 && !(kb as IntakeRow & { pack_auto_allowed?: boolean }).pack_auto_allowed && card.action?.id === "permit" && rights.canEdit ? "bt-act" : undefined} data-label="Разрешение">{index === 0 ? (permittedPack(kb) > 0 || (kb as IntakeRow & { pack_auto_allowed?: boolean }).pack_auto_allowed
              ? <span className="tone-ok">{(kb as IntakeRow & { pack_auto_allowed?: boolean }).pack_auto_allowed ? "не нужно: весь заказ принят" : "разрешено"}</span> : (card.action?.id === "permit" && rights.canEdit
                ? <button type="button" className="secondary small" disabled={busy} aria-label={`Разрешить упаковку ${kb.item_index}`} onClick={() => onAction(card, { ...card.action!, items: [kb.item_index] })}>Разрешить…</button>
                : <span className="tone-warn">нужно разрешение</span>)) : ""}</td></tr>))}</tbody>
      </table></div>
      {correctionList}
      <IntakeProjectBlocks projectDeadline={card.deadline} groups={groups.length ? groups : [{ items: card.kbs.map((kb) => kb.item_index), delivery: {
          receiver: projectCard?.receiver ?? "", contact: projectCard?.contact ?? "", phone: projectCard?.phone ?? "", shipping_point: projectCard?.shipping_point ?? "",
          terms: projectCard?.terms ?? null, carrier: projectCard?.carrier ?? "", upd_type: projectCard?.upd_type ?? null } }]} projectCard={projectCard} canEdit={rights.canEdit}
        onEditDelivery={startDelivery} onEditPlan={() => setEditing({ kind: "plan" })} />
      {foot}
      </>}
    </section></div></PageWindow>;
  }

  const gaps = shipmentGaps(shipment);
  const picked = shipment.lines.filter((line) => num(line.picked) > 0);
  // Строка без набранного, но с недобором — тоже позиция: заказали, а не набрали ни штуки.
  const lines = shipment.lines.filter((line) => num(line.picked) > 0 || num(line.shortage) > 0);
  const active = ["Собрана", "Упакована"].includes(shipment.status) && rights.canEdit;
  const canFill = rights.canEdit && !DONE.includes(shipment.status);
  // До отгрузки шаг «УПД» ведут правила отгрузки, у отгруженной — правила закрытия, как главная кнопка: ЭДО уезжает без файла,
  // но закрывается только с ним.
  const closing = shipment.status === "Отгружена" ? closingGaps(shipment).filter((gap) => !(gap === "файл УПД" && notUpd.length)) : [];
  const waits = closing.filter((gap) => gap === "№ УПД" || gap === "файл УПД");
  const updAction: CardAction | null = shipment.status !== "Отгружена" ? updGapAction(shipment)
    : waits[0] === "файл УПД" ? { id: "enter-upd-file", label: "Загрузить УПД…" }
      : waits.length && shipment.upd_type && shipment.upd_type !== "БЕЗ УПД" ? { id: "enter-upd-number", label: "Вписать № УПД…" } : null;
  // У отгруженной то же самое делает главная кнопка внизу: вторая такая в шаге лишняя.
  const updInFoot = shipment.status === "Отгружена" && primary?.id === (updAction?.id ?? "enter-upd");
  const updMissing = shipment.status === "Отгружена" ? waits.length > 0 : Boolean(updAction) || gaps.some((gap) => UPD_WORDS.includes(gap));
  const updValue = shipment.no_upd_approved_by ? `без УПД — разрешил ${shipment.no_upd_approved_by}${shipment.no_upd_approved_at ? `, ${formatDate(shipment.no_upd_approved_at)}` : ""}`
    : shipment.upd_type === "БЕЗ УПД" ? "без УПД, разрешено" : [updLabel(shipment.upd_type), shipment.upd_number && `№ ${shipment.upd_number}`].filter(Boolean).join(" ");
  const updWaits = waits.length ? [updValue, `ждём ${waits.map((gap) => gap === "№ УПД" ? "№" : "файл").join(" и ")}`].filter(Boolean).join(" · ") : "";
  const items = [...new Map(picked.map((line) => [line.item_index, line])).values()];
  const track = (shipment.track_number ?? "").trim();
  const trackNeeded = needsTrack(shipment);
  // INT-07: недобор виден в окне — «заказано · набрано · недобор» по строкам и итог в заголовке позиций.
  const shortage = [...shipment.lines.reduce((totals, line) => num(line.shortage) > 0 ? totals.set(line.unit, (totals.get(line.unit) ?? 0) + num(line.shortage)) : totals, new Map<string, number>())]
    .map(([unit, quantity]) => `${formatNumber(Math.round(quantity * 100) / 100)}${NBSP}${unit}`).join(" · ");
  const closeRare = () => setRare(null);
  const pick = pickState(shipment, rights.canWarehouse, freeOf);
  const editRequested = rights.canEdit && ACTIVE.includes(shipment.status);
  const canUnpick = rights.canWarehouse && PICKABLE.includes(shipment.status) && picked.length > 0;
  // Редкое действие живёт в «⋯»; в строке — только у КБ, которые уже исправляли: отсюда исправляют обратно или ещё раз.
  const corrected = new Set((corrections ?? []).flatMap((note) => [note.from, note.to]));
  const rowActs = (line: ShipmentLine) => fixActs.length && corrected.has(line.item_index) ? actsOf([line], joined) : [];
  const fixable = lines.some((line) => rowActs(line).length > 0);
  const unpick = async (line: ShipmentLine) => {
    if (inFlight.current) { refuse("Подождите: сохраняется «Заказано» — повторите «Вернуть на склад» после сохранения"); return; }
    if (await confirm({ title: `Вернуть на склад ${line.item_index}?`, text: `Набранное снимется с отправки: ${pieces(num(line.picked), line.unit)}.`, action: `Вернуть ${pieces(num(line.picked), line.unit)}` }))
      void mutate(`unpick:${line.id}`, () => shippingApi.unpick(shipment.id, shipment.version, line.id), `Позиция возвращена на склад: ${line.item_index}`);
  };
  const allBusy = busy || Boolean(rareBusy);
  // Исправление истории — форма на месте тела окна: одна отправка — одна карточка, второго окна для неё нет.
  if (rare === "history") return <PageWindow label={`Карточка ${title}`} close={guardedClose} size="table"><div ref={box}><section className="panel intake-window board-window icw-history">
    {head}
    {leaveWindow}
    {banners()}
    <ShipmentHistoryForm shipment={shipment} close={() => leave(closeRare, shipment.id)} onSaved={async () => { own(); await onReload?.(); }} onState={setHistory} />
  </section></div></PageWindow>;
  // Перевыпуск — большая сетка коробов: она встаёт на место тела окна. Откат — строка причины над карточкой, отправка видна под ней.
  if (rare === "reissue") return <PageWindow label={`Карточка ${title}`} close={guardedClose} size="table"><div ref={box}><section className="panel intake-window board-window">
    {head}
    {leaveWindow}
    {banners()}
    {fixWindows}
    <BoxesEditor shipment={shipment} busy={rareBusy || (busy ? "page" : "")} mutate={mutate} onDone={closeRare} />
  </section></div></PageWindow>;
  return <FieldScope.Provider value={shipment.id}><PageWindow label={`Карточка ${title}`} close={guardedClose} size="table"><div ref={box}><section className="panel intake-window board-window">
    {head}
    {leaveWindow}
    {banners(notUpd)}
    {closing.length > 0 && <p className="warning-inline icw-not-closed">Не закрыта: нет {closing.map((gap) => NO_WORDS[gap] ?? gap).join(", ")}</p>}
    {fixWindows}
    {rare === "bare" && <ShipWithoutDataWindow shipment={shipment} gaps={shipment.missing_ship ?? []} report={report} close={closeRare} onStale={onReload} />}
    {rare === "noupd" && <NoUpdWindow shipment={shipment} report={report} close={closeRare} onStale={onReload} />}
    {rare === "scan" && <ShipmentUpdScan shipment={shipment} close={() => { closeRare(); void onReload?.(); }} onApplied={(next) => edited(next as DispatchShipment)}
      onStale={async () => { await onReload?.(); }} onLate={(outcome) => void report(outcome)} />}
    {rare === "rollback" && <RollbackForm shipment={shipment} title={title} busy={allBusy} mutate={mutate} done={closeRare} />}
    <ol className="board-steps" aria-label="Документы по порядку">
      <Step index={1} title="PL" done={Boolean(shipment.pl_number)} value={docLink(shipment, "pl")}
        button={active ? <button type="button" className="secondary small" disabled={busy} onClick={() => onAction(card, { id: "make-pl", label: "Сформировать PL" })}>Сформировать PL</button> : undefined} />
      <Step index={2} title="DN" done={Boolean(shipment.dn_number)} value={docLink(shipment, "dn")}
        button={active && shipment.pl_number ? <button type="button" className="secondary small" disabled={busy} onClick={() => onAction(card, { id: "make-dn", label: "Сформировать DN" })}>Сформировать DN</button>
          : <span className="muted">{shipment.pl_number ? "не сформирован" : "после PL"}</span>} />
      <Step index={3} title="УПД" done={!updMissing} warn={notUpd.length ? "файл — не УПД" : updWaits} value={updValue || "внесён"}
        button={canFill && updMissing && !updInFoot ? <button type="button" className="secondary small" onClick={() => focusField(updAction?.id === "enter-upd-number" ? "№ УПД" : updAction?.id === "enter-upd-file" ? "file" : "УПД")}>{updAction?.label ?? "Внести УПД…"}</button> : undefined} />
      <Step index={4} title="Трек" done={!trackNeeded || Boolean(track)} value={trackNeeded ? track : "не нужен"}
        button={canFill && (shipment.ready_for_track || shipment.status === "Отгружена") ? <button type="button" className="secondary small" onClick={() => focusField("Трек")}>Вписать трек…</button>
          : <span className="muted">{["Отгружена", "Закрыта"].includes(shipment.status) ? "не внесён" : "после УПД и ТК"}</span>} />
    </ol>
    <div className="board-positions">
      <div className="icw-fold-row"><button type="button" className="intake-fold" aria-expanded={positionsOpen} onClick={() => setPositionsOpen(!positionsOpen)}>
        <span aria-hidden="true">{positionsOpen ? "▾" : "▸"}</span> Позиции ({lines.length}){shortage && <span className="tone-warn"> · недобор {shortage}</span>}</button>
      {/* Недобор и есть свободные штуки — набор кнопкой прямо здесь: в этот момент он и нужен. */}
      {pick.show && !pick.reason && Boolean(pick.free) && <button type="button" className="secondary small icw-pick" disabled={allBusy}
        onClick={() => void pickNow(shipment, title, mutate, pick)}>Набрать до {pieces(pick.free ?? 0, pick.unit)}</button>}</div>
      {positionsOpen && <div className="board-table-wrap"><table className="board-table">
        <thead><tr><th>КБ</th><th>Наименование</th><th>ГРН</th><th className="num">Заказано</th><th className="num">Набрано</th><th className="num">Недобор</th>{(canUnpick || fixable) && <th aria-label="Действия" />}</tr></thead>
        <tbody>{lines.map((line) => <tr key={line.id}><td className="bt-kb">{card.project.includes("+") ? `${line.project} ` : ""}{line.item_index}</td><td className="bt-name">{line.name}</td>
          <td data-label="ГРН">{lineGrns(line).length ? lineGrns(line).map((grn, index) => <Fragment key={grn}>{index > 0 && ", "}{print(grn)}</Fragment>) : dash}</td>
          <td className="num" data-label="Заказано">{editRequested ? <RequestedCell line={line} shipment={shipment} mutate={mutate} busy={allBusy} /> : num(line.requested) > 0 ? pieces(num(line.requested), line.unit) : dash}</td>
          <td className="num" data-label="Набрано">{num(line.picked) > 0 ? `${formatNumber(num(line.picked))}${NBSP}${line.unit}` : dash}</td>
          <td className={num(line.shortage) > 0 ? "num tone-warn" : "num"} data-label="Недобор">{num(line.shortage) > 0 ? `${formatNumber(num(line.shortage))}${NBSP}${line.unit}` : dash}</td>
          {(canUnpick || fixable) && <td className="bt-act">{canUnpick && num(line.picked) > 0 && <button type="button" className="link-button" aria-label={`Вернуть на склад ${line.item_index}`} onClick={() => void unpick(line)}>Вернуть на склад…</button>}
            {rowActs(line).length > 0 && <button type="button" className="link-button item-fix-open" title="Отгрузили не ту КБ: штуки перейдут на верную" aria-label={`Исправить позицию ${line.item_index}`}
              onClick={() => openFix(`${line.project} ${line.item_index}`, rowActs(line))}>Исправить позицию…</button>}</td>}</tr>)}</tbody>
      </table></div>}
    </div>
    {correctionList}
    <IntakeShipmentInfo shipment={shipment} gaps={gaps} rights={{ canEdit: rights.canEdit, canHistory: rights.canHistory }}
      pl={docLink(shipment, "pl")} dn={docLink(shipment, "dn")} onShipment={edited} onHistory={() => openRare("history")} onConflict={onConflict}
      deliveryButton={canFill && !past && items.length ? <button type="button" className="link-button" aria-label={`Доставка КБ ${title}`} onClick={() => onDelivery(card)}>Доставка КБ…</button> : null} />
    {foot}
  </section></div></PageWindow></FieldScope.Provider>;
}
