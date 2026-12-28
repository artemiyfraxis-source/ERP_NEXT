import { covered, nextPress, OutcomeLines, useOutcomes, type About } from "./actionOutcomes";
import { serverWords } from "./ServerSaid";
import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, failureText, shippingApi, type ItemAddressee, type Principal, type ProjectAddressee, type ProjectForecast, type Shipment } from "./api";
import { DispatchCard } from "./DispatchCard";
import { shipmentStageLabel, type DispatchStage } from "./dispatchStage";
import { useLeaveAsk } from "./EditSection";
import { IntakePositions } from "./IntakePositionsWindow";
import { ItemDeliveryWindow } from "./ProjectData";
import { formatNumber, NBSP, plural } from "./format";
import { actShares, type DataRow } from "./dispatchPositionRows";
import { dispatchBoard, kbKey, num, packable, permittedPack, round2 } from "./intakeStages";
import { acceptable, acceptPlan, buildBoard, refindCard, type BoardCard, type CardAction, type ColumnId } from "./intakeBoard";
import { IntakeBoard, type MenuItem } from "./IntakeBoardView";
import { focusOf, IntakeCardWindow, type FocusField } from "./IntakeCardWindow";
import { canAct, canSee, hasFullAccess, openSection, setUrlParam, urlParam } from "./navigation";
import { deliveryGroups, intakeApi, type DispatchShipment, type IntakeAct, type IntakeRow as ApiIntakeRow } from "./productionIntakeApi";
import { IntakeWindow, RollbackActWindow } from "./IntakeWindow";
import { printResultText, useAgentStatus, type PrintResult } from "./LabelPrint";
import { PackWindow } from "./PackWindow";
import { BeyondOrderWindow, beyondOrder, type BeyondOrder } from "./BeyondOrderWindow";
import { PrintSetupWindow } from "./PrintSetupWindow";
import { NoUpdWindow, onlyUpdBlocks, ShipWithoutDataWindow, type CardRights, type Mutate, type Report } from "./ShipmentCard";
import { FinishedStockIntakeWindow } from "./FinishedStockIntakeWindow";
import { JournalView, useDocLink } from "./ShipmentJournal";
import { ShipmentRequestWindow } from "./ShipmentRequestWindow";
import { PackingPermissionWindow } from "./PackingPermissionWindow";
import { offBoardCard } from "./offBoardCard";
import { ShipmentDataTable } from "./ShipmentDataTable";
import { shipmentTitle } from "./shipmentTitle";
import "./productionIntake.css";
import "./shipping.css";
import { parseServerTime } from "./serverTime";
import { KeptUpds, landedWords, UpdReadingsProvider, usePageUpdReadings } from "./updReadings";

/* «Приёмка с производства» — доска по стадиям (владелец 27.11, вариант «В»): Производство → Принято → Упаковано →
   На отгрузку → Отгружено. Карточка — проект или отправка; главная кнопка двигает её дальше теми же запросами и
   проверками, что раньше, строка «⚠» говорит, чего не хватает и кто вносит. Клик по карточке — окно со строками по КБ
   и правкой данных на месте. Принимает, упаковывает и отгружает кладовщик («Отгрузка — склад»); менеджер («Отгрузка») —
   данные отправки, заявки, разрешение упаковки. Отгрузка уезжает целиком, по одной тем же `/ship` со своей версией. */

const LOST_LINK = "Отправка из ссылки не найдена — возможно, ссылка неполная. Найдите её в «Журнале».";

/** Старые ссылки `?tab=…` и вкладки бывшей «Отгрузки» подсвечивают свою колонку. */
const TAB_COLUMN: Record<string, ColumnId> = { waiting: "production", production: "production", ready: "production", accepted: "accepted", stock: "accepted", pack: "accepted",
  packed: "packed", shipments: "packed", to_ship: "to_ship", ship: "to_ship", shipped: "shipped", done: "shipped" };
type IntakeRow = ApiIntakeRow & { pack_auto_allowed?: boolean };
type Opened = { kind: "pack"; project: string; /** Из меню или с карточки этой отправки: добавляют в неё; `aimed` растёт, когда открытое окно позвали снова. */ shipmentId?: string; aimed?: number } | { kind: "noupd" | "bare"; shipment: DispatchShipment };
type RollingBack = { row: IntakeRow; act: IntakeAct; onStock: number };

const TOAST_MS = 6000;

/** Итог «Отгрузить все готовые»: глагол согласован с числом — «Отгружена 1 отправка», «Отгружены 3 отправки»,
 *  «Отгружено 5 отправок». */
export function shippedText(count: number): string {
  return `${plural(count, ["Отгружена", "Отгружены", "Отгружено"])} ${count} ${plural(count, ["отправка", "отправки", "отправок"])}`;
}
/* Виды страницы (23.12.2026): «Доска · Отправки · Журнал»; у «Журнала» два вида таблицы — по отправкам и по позициям.
   Открытый вид — в адресе (`?view=`: F5 и ссылка открывают его же) и в памяти этого сотрудника на этом компьютере, как
   свёрнутые группы доски: меню открывает страницу там, где он её оставил. */
type IntakeView = "board" | "data" | "journal" | "positions";
type JournalMode = "journal" | "positions";
const VIEW_TABS: ReadonlyArray<[Exclude<IntakeView, "positions">, string]> = [["board", "Доска"], ["data", "Отправки"], ["journal", "Журнал"]];
const JOURNAL_MODES: ReadonlyArray<[JournalMode, string]> = [["journal", "По отправкам"], ["positions", "По позициям"]];
const isView = (value: unknown): value is IntakeView => ["board", "data", "journal", "positions"].includes(value as string);
const viewKey = (userId: string) => `erp-intake-view:${userId}`;
function savedView(userId: string): { view: IntakeView; journal: JournalMode } {
  let saved: { view?: unknown; journal?: unknown } | null = null;
  try { saved = JSON.parse(window.localStorage.getItem(viewKey(userId)) ?? "null"); } catch { /* память браузера недоступна */ }
  return { view: isView(saved?.view) ? saved.view : "board", journal: saved?.journal === "positions" ? "positions" : "journal" };
}
/** Вид, который называет адрес: `?view=`, старая `?tab=journal`; ссылка на проект, отправку, колонку или пробелы ведёт на
 *  доску, что бы сотрудник ни открывал в прошлый раз. `null` — адрес без параметров: решает память. */
function linkedView(params: URLSearchParams): IntakeView | null {
  const view = params.get("view");
  if (isView(view)) return view;
  if (params.get("tab") === "journal") return "journal";
  return [...params.keys()].some((name) => name !== "section") ? "board" : null;
}
type Label = { grn: string; result: PrintResult | null; error: string; busy: boolean };

/** Итог печати этикетки ГРН — тост внизу (владелец 02.12): «Этикетка … отправлена на принтер «…»» и «Ещё раз»; через 6 с гаснет, ошибка остаётся до «Закрыть». */
function PrintToast({ label, onAgain, close }: { label: Label; onAgain: (grn: string) => void; close: () => void }) {
  const [queuedAt, setQueuedAt] = useState(0);
  useEffect(() => { setQueuedAt(label.result?.status === "queued" ? Date.now() - 5000 : 0); }, [label.result]);
  const { status } = useAgentStatus(!label.busy && !label.error && Boolean(label.result));
  const job = queuedAt > 0 ? status?.last_job : null;
  const jobFailed = Boolean(job?.finished_at && (parseServerTime(job.finished_at)?.getTime() ?? 0) >= queuedAt && job.status !== "printed");
  const failed = label.error || (label.result && (label.result.status === "failed" || label.result.status === "saved") ? printResultText(label.result) : "") || (jobFailed ? job?.error || "Не напечатано" : "");
  useEffect(() => {
    if (label.busy || failed) return;
    const timer = window.setTimeout(close, TOAST_MS);
    return () => window.clearTimeout(timer);
  }, [label, failed]); // eslint-disable-line react-hooks/exhaustive-deps
  const printer = status?.printer;
  return <div className={`intake-toast${failed ? " is-error" : ""}`} role={failed ? "alert" : "status"}>
    {label.busy ? <span>Печатаем этикетку <b>{label.grn}</b>…</span>
      : failed ? <span>Этикетка <b>{label.grn}</b> не напечатана: {failed}</span>
        : <span>Этикетка <b>{label.grn}</b> отправлена на принтер{printer ? <> «{printer}»</> : null}</span>}
    {!label.busy && <button type="button" className="link-button" onClick={() => onAgain(label.grn)}>Ещё раз</button>}
    {failed && <button type="button" className="link-button" onClick={close}>Закрыть</button>}
  </div>;
}

const sumByUnit = (entries: Array<{ unit: string; quantity: number }>) => {
  const totals = new Map<string, number>();
  for (const entry of entries) totals.set(entry.unit, round2((totals.get(entry.unit) ?? 0) + entry.quantity));
  return [...totals].map(([unit, quantity]) => `${formatNumber(quantity)}${NBSP}${unit}`).join(", ");
};

export function ProductionIntakePage({ principal }: { principal: Principal }) {
  // Принимает, упаковывает и отгружает кладовщик («Отгрузка — склад»); менеджер («Отгрузка») — данные отправки, заявки.
  const canWarehouse = canAct(principal, "shipping_goods");
  const canManage = canAct(principal, "shipping");
  const canDispatch = canManage || canWarehouse;
  const rights: CardRights = { canManage, canWarehouse, canEdit: canDispatch, canUnship: hasFullAccess(principal) };
  // «Откатить приёмку» — тот же гейт, что у «Откатить отгрузку»: руководитель (администратор).
  const canRollback = hasFullAccess(principal);
  const linked = useRef(new URLSearchParams(window.location.search));
  const [rows, setRows] = useState<IntakeRow[]>([]);
  const [shipments, setShipments] = useState<DispatchShipment[]>([]);
  const [addressees, setAddressees] = useState<ProjectAddressee[]>([]);
  const [itemAddressees, setItemAddressees] = useState<Record<string, ItemAddressee[]>>({});
  const [deliveryEdit, setDeliveryEdit] = useState<{ project: string; items: ItemAddressee[] } | null>(null);
  const [loaded, setLoaded] = useState(false);
  /** Список не прочитан: снимает его удачное чтение, а не чьё-то действие. */
  const [loadError, setLoadError] = useState("");
  /** Чем кончились действия экрана и карточки: у каждого — своя строка (`actionOutcomes.tsx`). */
  const outcomes = useOutcomes();
  /** Отправки из ссылки нет: говорим об этом, а доска работает. */
  const [lostLink, setLostLink] = useState("");
  const [busy, setBusy] = useState("");
  // «Больше заказа» при пакетной упаковке: окно ERP, ответ — «Отгрузить больше заказа» (true) или «Вернуться» (false).
  const [beyondAsk, setBeyondAsk] = useState<{ info: BeyondOrder; answer: (ok: boolean) => void } | null>(null);
  const askBeyond = (info: BeyondOrder) => new Promise<boolean>((answer) => setBeyondAsk({ info, answer }));
  const [accepting, setAccepting] = useState<ReturnType<typeof acceptPlan> | null>(null);
  const [rollingBack, setRollingBack] = useState<RollingBack | null>(null);
  const [opened, setOpened] = useState<Opened | null>(null);
  // `?shipment=` — карточка отправки, какой бы старой она ни была; `?tab=journal&shipment=` — «Журнал» с ней одной.
  const linkedShipment = useRef(linked.current.get("tab") === "journal" ? null : linked.current.get("shipment"));
  // `&focus=` — поле окна отправки, к которому ведёт действие менеджера из карточки проекта («Вписать № УПД…»).
  const [card, setCard] = useState<{ id: string; focus: FocusField | null } | null>(linkedShipment.current ? { id: `s:${linkedShipment.current}`, focus: linked.current.get("focus") } : null);
  const [header, setHeader] = useState<"good" | "request" | "printer" | null>(null);
  const [label, setLabel] = useState<Label | null>(null);
  const [projectData, setProjectData] = useState<{ project: string; stage: DispatchStage } | null>(null);
  const [forecasts, setForecasts] = useState<Record<string, ProjectForecast>>({});
  const [raised, setRaised] = useState(0);
  /** Карточка открыта поверх окна упаковки, а не под ним: итоги показывает верхнее. */
  const [cardOver, setCardOver] = useState(false);
  const [leaveCard, leaveCardWindow] = useLeaveAsk();
  const [permissionProject, setPermissionProject] = useState<{ project: string; items?: string[] } | null>(null);
  const pageRef = useRef<HTMLElement>(null);
  const userId = principal.user.id;
  const [view, setView] = useState<IntakeView>(() => linkedView(linked.current) ?? savedView(userId).view);
  const [journalMode, setJournalMode] = useState<JournalMode>(() => view === "positions" ? "positions" : view === "journal" ? "journal" : savedView(userId).journal);
  /** Отправка из ссылки `?shipment=`: «Журнал» показывает её одну, пока сотрудник сам не выберет вид. */
  const [linkedOnly, setLinkedOnly] = useState(() => urlParam("shipment"));
  const inJournal = view === "journal" || view === "positions";
  // Доска остаётся в странице под другим видом: поиск, чипы и раскрытое на ней ждут возвращения, как было под окном журнала.
  const boardSeen = useRef(false);
  if (view === "board") boardSeen.current = true;
  /** Сотрудник выбрал вид: он — в адресе и в памяти, а отправка, вкладка и поле из ссылки, по которой пришли, — нет. */
  function choose(next: IntakeView) {
    const journal = next === "journal" || next === "positions" ? next : journalMode;
    setView(next); setJournalMode(journal); setLinkedOnly(""); setLostLink("");
    for (const name of ["tab", "shipment", "focus"]) setUrlParam(name, null);
    setUrlParam("view", next, "board");
    try { window.localStorage.setItem(viewKey(userId), JSON.stringify({ view: next, journal })); } catch { /* память браузера недоступна */ }
  }
  useEffect(() => { if (!linkedView(linked.current)) setUrlParam("view", view, "board"); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const [shipProgress, setShipProgress] = useState<{ done: number; total: number } | null>(null);
  const { error: docError, link: docLink, clear: clearDocError } = useDocLink(outcomes.printing);
  /** Правка на месте вернула отправку: она заменяет прежнюю без перезагрузки всего списка. */
  const replaceShipment = (next: DispatchShipment) => setShipments((current) => current.map((item) => item.id === next.id ? { ...item, ...next } : item));

  // Два перечитывания подряд: ответ первого, пришедший позже, не возвращает на экран прежние данные.
  const reloads = useRef(0);
  async function reload() {
    const turn = ++reloads.current, press = nextPress();
    try {
      const [intakeResult, shipmentResult, addresseeResult] = await Promise.all([intakeApi.rows(), intakeApi.shipments(), shippingApi.addressees()]);
      const loadedRows = intakeResult.rows ?? [];
      const projects = [...new Set(loadedRows.map((row) => row.project))];
      const deliveries: Record<string, ItemAddressee[]> = {};
      await Promise.all(Array.from({ length: Math.min(4, projects.length) }, async () => {
        for (let project = projects.pop(); project !== undefined; project = projects.pop()) {
          deliveries[project] = (await shippingApi.itemAddressees(project)).items ?? [];
        }
      }));
      const loadedShipments = shipmentResult.shipments ?? [];
      const wanted = urlParam("shipment");
      if (wanted && !loadedShipments.some((shipment) => shipment.id === wanted)) {
        // Отказ об одной отправке из ссылки не отнимает доску: остальное загружено.
        try {
          const found = (await intakeApi.shipments(wanted)).shipments ?? [];
          loadedShipments.push(...found);
          if (!found.length) forgetLink(LOST_LINK);
        } catch (reason) {
          if (reason instanceof ApiError && [400, 404, 422].includes(reason.status)) forgetLink(LOST_LINK);
          else setLostLink(failureText(reason, "Отправка из ссылки не загружена"));
        }
      }
      if (turn !== reloads.current) return;
      setRows(loadedRows); setShipments(loadedShipments); setLoadError(""); outcomes.board(press, loadedShipments);
      setAddressees(addresseeResult.addressees ?? []);
      setItemAddressees(deliveries);
    } catch (reason) {
      if (turn === reloads.current) setLoadError(failureText(reason, "Не удалось загрузить список КБ в работе"));
    } finally { if (turn === reloads.current) setLoaded(true); }
  }
  function forgetLink(words: string) {
    setLostLink(words);
    for (const name of ["shipment", "focus"]) setUrlParam(name, null);
  }
  useEffect(() => { void reload(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  // Прогноз цеха нужен только виду «По позициям»; на доске прогнозов нет.
  useEffect(() => { void shippingApi.forecast().then((answer) => setForecasts(answer?.projects ?? {}), () => undefined); }, []);

  const board = useMemo(() => dispatchBoard(rows, shipments), [rows, shipments]);
  const cards = useMemo(() => buildBoard({ rows, shipments, addressees, rights: { canManage, canWarehouse, canDispatch } }),
    [rows, shipments, addressees, canManage, canWarehouse, canDispatch]);
  const head = useMemo(() => Object.fromEntries(board.rows.map((row) => [row.project, row] as const).reverse()), [board]);
  // Открытая карточка проекта живёт под id «p:<проект>:<этап>»: КБ сменила этап после перезагрузки — ищем ту же карточку заново.
  const lastOpen = useRef<BoardCard | null>(null);
  // Отправки нет на доске (отгружена больше месяца назад, отменена) — карточка та же, собрана для неё одной.
  const beyond = useMemo(() => {
    const found = card?.id.startsWith("s:") ? shipments.find((shipment) => `s:${shipment.id}` === card.id) : undefined;
    return found && !cards.some((item) => item.id === card!.id) ? offBoardCard(found, addressees, { canManage, canWarehouse, canDispatch }) : null;
  }, [card?.id, cards, shipments, addressees, canManage, canWarehouse, canDispatch]);
  const open = card ? cards.find((item) => item.id === card.id) ?? beyond ?? (lastOpen.current ? refindCard(cards, lastOpen.current) : null) : null;
  useEffect(() => { lastOpen.current = open; if (open && card && open.id !== card.id) setCard({ id: open.id, focus: card.focus }); }, [open, card]);
  useEffect(() => {
    if (!loaded || !linkedShipment.current) return;
    linkedShipment.current = null;
    if (!open) setCard(null);
  }, [loaded]); // eslint-disable-line react-hooks/exhaustive-deps
  const projectRows = (project: string) => rows.filter((row) => row.project === project);
  const projectShips = (project: string) => shipments.filter((shipment) => shipment.lines.some((line) => line.project.trim().toUpperCase() === project.trim().toUpperCase()));
  /** Свободный остаток КБ строки отправки: принято минус взятое в отправки по строкам приёмки; строки нет — неизвестно. */
  const freeOf = (line: { project: string; item_index: string }) => {
    const found = rows.filter((row) => row.project.trim().toUpperCase() === line.project.trim().toUpperCase() && row.item_index === line.item_index);
    return found.length ? round2(found.reduce((sum, row) => sum + packable(row), 0)) : null;
  };
  const piecesReady = (kb: ApiIntakeRow) => board.pieces.get(kbKey(kb))?.ready ?? 0;

  /** Клик по ГРН — печать этикетки: та же очередь печати, что у приёмки закупки; итог — тост внизу. */
  const printChain = useRef<Promise<unknown>>(Promise.resolve());
  function printLabel(grn: string): Promise<void> {
    // Клик по другому ГРН во время печати не теряется: встаёт в очередь и печатается после текущей.
    const run = async () => {
      setLabel({ grn, result: null, error: "", busy: true });
      try { setLabel({ grn, result: await intakeApi.printLabel(grn), error: "", busy: false }); }
      catch (reason) { setLabel({ grn, result: null, error: failureText(reason, "Этикетка не напечатана"), busy: false }); }
    };
    const next = printChain.current.then(run);
    printChain.current = next;
    return next;
  }
  const aboutOf = (shipment: Shipment): About => ({ id: shipment.id, title: shipmentTitle(shipment) });
  async function mutateFor(shipment: Shipment, ...[key, operation, message]: Parameters<Mutate>): Promise<void> {
    if (busy) return;
    setBusy(key);
    try { await outcomes.run(key, aboutOf(shipment), operation, message, reload); } finally { setBusy(""); }
  }
  /** Итог маленького окна доски, которое уже закрылось. */
  const reportOf = (key: string, shipment: Shipment): Report => async (told, press) => { outcomes.tell(`${key}:${shipment.id}`, aboutOf(shipment), told, press); await reload(); };
  /** Файлы УПД читает страница: карточку или таблицу закрыли — прочитанное всё равно ложится в отправку, итог — строкой. */
  const [updReadings, updQuestion] = usePageUpdReadings({ onShipment: replaceShipment, report: (shipment, { result, error }, press) =>
    reportOf("upd-file", shipment)(result ? { done: landedWords(result), said: [...serverWords(result), ...(result.remark ? [result.remark] : [])] } : { error }, press) });
  async function rolledBack(message: string, press: number) { setRollingBack(null); outcomes.begin(); outcomes.tell("rollback", undefined, { done: message }, press); await reload(); }
  async function accepted(pieceCount: number, press: number) { setAccepting(null); outcomes.begin(); outcomes.tell("accept", undefined, { done: `Принято на склад: ${pieceCount} шт` }, press); await reload(); }

  /** «Упаковать все разрешённые КБ» проекта: каждая КБ — на своё разрешение; по одной отправке на группу доставки, как в окне упаковки. */
  async function packAll(project: string, list: Array<{ kb: IntakeRow; quantity: number }>, skipped: number) {
    if (busy) return;
    const total = round2(list.reduce((sum, entry) => sum + entry.quantity, 0));
    const buckets = new Map<number, typeof list>();
    const groups = deliveryGroups((itemAddressees[project] ?? []).filter((item) => list.some((entry) => entry.kb.item_index === item.item_index)));
    for (const entry of list) {
      const index = groups.findIndex((group) => group.items.includes(entry.kb.item_index));
      buckets.set(index, [...(buckets.get(index) ?? []), entry]);
    }
    const question = `Упаковать ${list.length} КБ · ${formatNumber(total)} шт проекта ${project}?`
      + (buckets.size > 1 ? ` У КБ разные данные доставки — будет ${buckets.size} отправки, по одной на группу.` : "")
      + (skipped ? ` Без разрешения пропущено: ${skipped} КБ.` : "");
    if (!window.confirm(question)) return;
    setBusy(`bulk-pack:${project}`); outcomes.begin();
    const press = nextPress();
    const failed: string[] = []; const said = new Set<string>();
    let packedKb = 0; let packedPieces = 0;
    for (const entries of buckets.values()) {
      try {
        const addressee = await intakeApi.dispatch(project);
        const send = (confirm: boolean) => shippingApi.projectShip({
          project, addressee_version: addressee.addressee?.version ?? 0, ship: false,
          lines: entries.map((entry) => ({ good_id: String(entry.kb.good_id), version: entry.kb.good_version ?? 0, quantity: String(entry.quantity) })),
          ...(canManage ? { documents: { upd_number: "", upd_date: null, deadline: null } } : {}),
          ...(confirm ? { confirm_beyond_order: true } : {}),
        }, crypto.randomUUID());
        const pack = async (confirm: boolean) => { for (const text of serverWords(await send(confirm))) said.add(text); };
        try { await pack(false); }
        catch (reason) {
          // Сверх остатка заказа: окно спрашивает; «Вернуться» пропускает эту группу, «Отгрузить больше заказа» повторяет с подтверждением.
          const info = beyondOrder(reason);
          if (!info) throw reason;
          if (!(await askBeyond(info))) throw new Error("не упаковано — вы вернулись из окна «больше заказа»");
          await pack(true);
        }
        packedKb += entries.length; packedPieces += entries.reduce((sum, entry) => sum + entry.quantity, 0);
      } catch (reason) {
        failed.push(`${entries.map((entry) => entry.kb.item_index).join(", ")}: ${failureText(reason, "не упаковано")}`);
      }
    }
    outcomes.tell(`pack:${project}`, { id: `p:${project}`, title: project }, { said: [...said],
      ...(packedKb ? { done: `Упаковано ${packedKb} КБ · ${formatNumber(round2(packedPieces))} шт` } : {}),
      ...(failed.length ? { error: `Не упаковано ${list.length - packedKb} КБ — ${failed.join("; ")}` } : {}) }, press);
    await reload();
    setBusy("");
  }

  /** Позиции и штуки отправки целиком (с КБ других проектов, если отправка общая). */
  const shipmentSize = (shipment: DispatchShipment) => {
    const positions = shipment.lines.filter((line) => num(line.picked) > 0);
    return `${positions.length}${NBSP}поз. · ${sumByUnit(positions.map((line) => ({ unit: line.unit, quantity: num(line.picked) })))}`;
  };
  /** «Отгрузить» / «Отгрузить все готовые»: отправки уезжают целиком, по одной тем же `/ship` со своей версией; ход —
   *  «Отгружаем 1 из 3…», отказ одной не держит остальные и называет её проект. */
  async function shipShipments(ready: DispatchShipment[], scope = ""): Promise<boolean> {
    if (busy || !ready.length) return false;
    const count = `${ready.length} ${plural(ready.length, ["отправку", "отправки", "отправок"])}`;
    const others = ready.flatMap((shipment) => {
      const projects = [...new Set(shipment.lines.map((line) => line.project))];
      return projects.length > 1 ? [`${shipmentTitle(shipment)} уедет вместе с КБ проектов ${projects.join(", ")}`] : [];
    });
    const question = `Отгрузить ${count}${scope}: ${ready.map((shipment) => `${shipmentTitle(shipment)} (${shipmentSize(shipment)})`).join("; ")}?`
      + (others.length ? ` Отправка уезжает целиком: ${others.join("; ")}.` : "");
    if (!window.confirm(question)) return false;
    setBusy("bulk-ship"); outcomes.begin();
    const all = nextPress();
    const gone: Array<{ shipment: DispatchShipment; press: number }> = []; const said: string[] = [];
    for (const [index, shipment] of ready.entries()) {
      setShipProgress({ done: index, total: ready.length });
      const press = nextPress();
      try {
        const answer = await shippingApi.action(shipment.id, "ship", shipment.version);
        gone.push({ shipment, press }); outcomes.drop(`ship:${shipment.id}`, press, `${shippedText(1)}: ${shipmentTitle(shipment)}`);  // уехала — её прежний отказ снят
        said.push(...serverWords(answer).map((text) => `${shipmentTitle(shipment)}: ${text}`));  // уехала, но не закрылась — почему
      }
      catch (reason) { outcomes.tell(`ship:${shipment.id}`, aboutOf(shipment), { error: failureText(reason, "не отгружена") }, press); }
    }
    setShipProgress(null);
    if (gone.length === 1) outcomes.tell(`ship:${gone[0].shipment.id}`, aboutOf(gone[0].shipment), { done: `${shippedText(1)}: ${shipmentTitle(gone[0].shipment)}`, said }, gone[0].press);
    else if (gone.length) outcomes.tell("ship", undefined, { done: shippedText(gone.length), said }, all);
    await reload();
    setBusy("");
    return gone.length > 0;
  }

  /** Окно приёмки только для переданных КБ: у сданных цехом — их штуки, у остальных поле пустое. */
  function acceptKbs(kbs: ApiIntakeRow[]) {
    const plan = acceptPlan(kbs, piecesReady);
    if (plan.rows.length) setAccepting(plan as typeof plan & { rows: IntakeRow[] });
  }
  /** Прочитанная удача в другую карточку не переходит; отказы стоят, пока своё действие не удастся или их не закроют, и названы. */
  const clearSaid = () => { outcomes.begin(); setLostLink(""); };
  const openCardOf = (id: string, focus: FocusField | null = null) => { clearSaid(); setCard({ id, focus }); };
  const openCard = (target: BoardCard, focus: FocusField | null = null) => openCardOf(target.id, focus);
  function closeCard() {
    setCard(null); setCardOver(false); clearSaid();
    // Закрытая карточка не открывается снова по F5; журнал по старой ссылке остаётся при своей отправке.
    if (view !== "journal") for (const name of ["shipment", "focus"]) setUrlParam(name, null);
  }
  /** Главная кнопка карточки: те же запросы и проверки, что у прежних кнопок строк и отправок. */
  function act(target: BoardCard, action: CardAction) {
    const shipment = target.shipment;
    const title = shipment ? shipmentTitle(shipment) : target.project;
    switch (action.id) {
      case "accept": {
        acceptKbs(acceptable(target, piecesReady));
        return;
      }
      // Окно упаковки уже открыто под карточкой — возвращаемся к нему: набранное в нём цело, а адрес — отправка этой карточки.
      case "pack": if (opened?.kind === "pack") leaveCard(() => { closeCard(); if (shipment) setOpened({ ...opened, shipmentId: shipment.id, aimed: (opened.aimed ?? 0) + 1 }); }, target.shipment?.id ?? ""); else setOpened({ kind: "pack", project: target.project.split(" + ")[0], shipmentId: shipment?.id }); return;
      case "permit": setPermissionProject({ project: target.project, items: action.items }); return;
      case "make-pl": if (shipment) void mutateFor(shipment, `pl:${shipment.id}`, () => shippingApi.issueDocument(shipment.id, shipment.version, "pl"), `PL сформирован: ${title}`); return;
      case "make-dn": if (shipment) void mutateFor(shipment, `dn:${shipment.id}`, () => shippingApi.issueDocument(shipment.id, shipment.version, "dn"), `DN сформирован: ${title}`); return;
      case "ship": if (shipment) void shipShipments([shipment]); return;
      default: openCard(target, focusOf(action, shipment));
    }
  }
  const menuOf = (target: BoardCard): MenuItem[] => {
    const items: MenuItem[] = target.extra.map((action) => ({ label: action.label, run: () => act(target, action) }));
    const shipment = target.shipment;
    const firstProject = target.project.split(" + ")[0];
    if (shipment) {
      if (canDispatch && ["Новая", "Собрана", "Упакована"].includes(shipment.status)) items.push({ label: shipment.status === "Упакована" ? "Изменить упаковку…" : "Открыть упаковку…", run: () => setOpened({ kind: "pack", project: firstProject, shipmentId: shipment.id }) });
      if (target.column === "packed" || target.column === "accepted") {
        if (canWarehouse && onlyUpdBlocks(shipment) && (shipment.status === "Упакована" || Boolean(shipment.dn_number))) items.push({ label: "Отгрузить без УПД…", run: () => setOpened({ kind: "noupd", shipment }) });
        if (rights.canUnship && shipment.lines.some((line) => num(line.picked) > 0) && shipment.missing_ship.length > 0) items.push({ label: "Отметить отгруженной без данных…", run: () => setOpened({ kind: "bare", shipment }) });
      }
      return items;
    }
    // Данные проекта видят и те, кто их не правит: окно только для чтения.
    items.push({ label: "Данные доставки проекта…", run: () => setProjectData({ project: target.project, stage: target.column === "accepted" ? "accepted" : target.column === "production" && target.started.length === 0 ? "waiting" : "production" }) });
    if (canDispatch) {
      if (itemAddressees[target.project]?.length) items.push({ label: "Всем КБ проекта…", run: () => setDeliveryEdit({ project: target.project, items: itemAddressees[target.project] }) });
    }
    if (target.column === "accepted" && canDispatch) {
      const list = target.kbs.filter((kb) => permittedPack(kb) > 0 && kb.good_id).map((kb) => ({ kb: kb as IntakeRow, quantity: permittedPack(kb) }));
      if (list.length > 1) items.push({ label: `Упаковать все разрешённые КБ (${list.length})…`, run: () => void packAll(target.project, list, target.kbs.length - list.length) });
    }
    return items;
  };
  const columnTools = (column: ColumnId, shown: BoardCard[]) => {
    if (column !== "to_ship" || !canWarehouse) return null;
    const ready = shown.flatMap((item) => item.shipment ? [item.shipment] : []);
    return ready.length > 1 ? <div className="board-column-tools"><button type="button" className="secondary small" disabled={Boolean(busy)}
      onClick={() => void shipShipments(ready)}>Отгрузить все готовые · {ready.length}</button></div> : null;
  };
  const deliveryFor = (target: BoardCard, only?: string[]) => {
    const project = target.shipment ? target.shipment.lines[0]?.project ?? target.project : target.project;
    const wanted = only ? new Set(only) : target.shipment ? new Set(target.shipment.lines.filter((line) => num(line.picked) > 0).map((line) => line.item_index)) : new Set(target.kbs.map((kb) => kb.item_index));
    const items = (itemAddressees[project] ?? []).filter((item) => wanted.has(item.item_index));
    if (items.length) setDeliveryEdit({ project, items });
  };
  /** Строка «По позициям»: отправка открывается своей карточкой, проект — данными доставки. */
  const openPosition = (row: DataRow) => {
    if (row.shipment) openShipment(row.shipment);
    else setProjectData({ project: row.project, stage: row.stage ?? "production" });
  };
  const initialFilter = { query: linked.current.get("q") ?? "", gaps: linked.current.get("filter") === "gaps" };

  const openShipment = (shipment: Shipment) => openCardOf(`s:${shipment.id}`);
  /** Из окна упаковки: под ним может лежать карточка — этой отправки или другой. Она уступает место, поэтому спрашивает о своей
   *  несохранённой правке. */
  const openOverPack = (shipment: Shipment) => {
    const show = () => { setRaised((turn) => turn + 1); setCardOver(true); openShipment(shipment); };
    if (open) leaveCard(show, open.shipment?.id ?? ""); else show();
  };
  /** Свежая отправка для маленького окна доски: после отказа «изменилась» повторяют поверх неё. */
  const latestOf = (shipment: DispatchShipment) => shipments.find((item) => item.id === shipment.id) ?? shipment;
  const packing = opened?.kind === "pack";
  const reads = [{ text: loadError }, { name: "Печать", text: docError, close: clearDocError }];
  const selectedShipment = linkedOnly ? shipments.find((shipment) => shipment.id === linkedOnly) : undefined;
  const journalTools = <div className="seg-tabs sub" role="tablist" aria-label="Вид журнала">
    {JOURNAL_MODES.map(([mode, title]) => <button key={mode} type="button" role="tab" aria-selected={view === mode} className={view === mode ? "on" : undefined} onClick={() => choose(mode)}>{title}</button>)}
  </div>;

  return <UpdReadingsProvider value={updReadings}><section ref={pageRef} className="page intake-page shipping-page ship-positions-page">
    <header className="page-head intake-head"><h1>Приёмка с производства</h1>
      <div className="seg-tabs" role="tablist" aria-label="Вид">
        {VIEW_TABS.map(([key, title]) => { const on = key === "journal" ? inJournal : view === key;
          return <button key={key} type="button" role="tab" aria-selected={on} className={on ? "on" : undefined} onClick={() => { if (!on) choose(key === "journal" ? journalMode : key); }}>{title}</button>; })}
      </div>
      {/* Справочник уехал в «Справочники» (23.12.2026); вход отсюда остался ссылкой. */}
      <a className="intake-customers" href="?section=customers" title="Справочники → Заказчики" onClick={(event) => {
        if (event.ctrlKey || event.metaKey || event.shiftKey) return;
        event.preventDefault(); openSection("customers");
      }}>Заказчики</a>
      <div className="page-actions">
        {canManage && <button type="button" className="secondary small" aria-label="Заявка на отгрузку" title="Заявка на отгрузку" onClick={() => setHeader("request")}>+ Заявка</button>}
        {canWarehouse && <button type="button" className="secondary small" aria-label="Приход ГП на склад" title="Приход ГП на склад" onClick={() => setHeader("good")}>+ Приход</button>}
        {/* Принтер и шаблон этикеток — складские настройки: видит тот, кому открыт склад, правит — кто его правит. */}
        {canSee(principal, "warehouse") && <button type="button" className="secondary small intake-gear" aria-label="Настройка печати" title="Настройка печати" onClick={() => setHeader("printer")}>⚙</button>}
      </div></header>
    {/* Пока открыта карточка, итог действия говорит она: под окном его не видно. */}
    {lostLink && <div className="error-banner" role="alert">{lostLink}</div>}
    {!open && <OutcomeLines outcomes={packing ? covered(outcomes) : outcomes} reads={reads} onOpen={(id) => { const made = shipments.find((shipment) => shipment.id === id); if (made) openShipment(made); }} />}
    {/* Прочитанная и не внесённая УПД: открыта карточка этой отправки — строка в ней. */}
    <KeptUpds readings={updReadings} except={open?.shipment?.id} />
    {shipProgress && <div className="warning-inline" role="status">Отгружаем {shipProgress.done + 1} из {shipProgress.total}…</div>}
    {!loaded ? <div className="empty">Загрузка…</div> : <>
      {view === "data" && <ShipmentDataTable shipments={shipments} rights={{ canManage, canWarehouse }} reload={reload} onOpen={openShipment} />}
      {view === "journal" && <JournalView key={selectedShipment?.id ?? "all"} shipments={shipments} selectedShipment={selectedShipment} initialQuery={urlParam("q")} tools={journalTools} onOpen={openShipment} printing={outcomes.printing}
        onShowAll={() => { setUrlParam("q", null); choose("journal"); }} />}
      {view === "positions" && <IntakePositions shipments={shipments} intake={rows} addressees={addressees} itemAddressees={itemAddressees} forecasts={forecasts} tools={journalTools} printing={outcomes.printing}
        room={pageRef.current?.clientWidth || undefined} canEdit={canDispatch} onOpen={openPosition} onEditDelivery={(project, items) => setDeliveryEdit({ project, items })} />}
      {boardSeen.current && <div hidden={view !== "board"}><IntakeBoard cards={cards} busy={Boolean(busy)} rights={{ canManage, canWarehouse, canPrint: canWarehouse }} onPrint={(grn) => void printLabel(grn)} initial={initialFilter} picked={TAB_COLUMN[linked.current.get("tab") ?? ""] ?? null}
        onOpen={(target) => openCard(target)} onAction={act} menuOf={menuOf} columnTools={columnTools} onJournal={() => choose("journal")} /></div>}
      {label && <PrintToast label={label} onAgain={(grn) => void printLabel(grn)} close={() => setLabel(null)} />}
    </>}
    {open && <IntakeCardWindow key={`${open.id}:${raised}`} card={open} focus={card?.focus ?? null} busy={Boolean(busy)} docLink={docLink}
      rights={{ canEdit: canDispatch, canHistory: rights.canUnship, canWarehouse, canRollback, canManage, viewing: Boolean(principal.viewing) }} freeOf={freeOf}
      shares={(kb) => actShares(kb, shipments)} piecesReady={piecesReady} onAccept={acceptKbs} onAction={act} onShipment={replaceShipment} onConflict={reload} outcomes={packing && !cardOver ? covered(outcomes) : outcomes} reads={reads}
      stageOf={(id) => { const found = shipments.find((shipment) => shipment.id === id); return found && shipmentStageLabel(found); }}
      onDelivery={deliveryFor} deliveryItems={open.shipment ? undefined : itemAddressees[open.project]} onReload={reload}
      groups={open.shipment ? undefined : deliveryGroups((itemAddressees[open.project] ?? []).filter((item) => open.kbs.some((kb) => kb.item_index === item.item_index)))}
      projectCard={addressees.find((item) => item.project === open.project)} onRollback={(row, rolledAct, onStock) => setRollingBack({ row, act: rolledAct, onStock })} onPrintLabel={(grn) => void printLabel(grn)} close={closeCard} />}
    {accepting && <IntakeWindow rows={accepting.rows} quantities={accepting.quantities} blank={accepting.blank} close={() => setAccepting(null)} onDone={accepted} />}
    {rollingBack && <RollbackActWindow row={rollingBack.row} act={rollingBack.act} onStock={rollingBack.onStock} close={() => setRollingBack(null)} onDone={rolledBack} />}
    {beyondAsk && <BeyondOrderWindow info={beyondAsk.info} back={() => { beyondAsk.answer(false); setBeyondAsk(null); }}
      confirm={() => { beyondAsk.answer(true); setBeyondAsk(null); }} />}
    {leaveCardWindow}
    {updQuestion}
    {opened?.kind === "pack" && <PackWindow outcomes={open && cardOver ? covered(outcomes) : outcomes} forShipment={opened.shipmentId} aimed={opened.aimed} onOpenShipment={openOverPack} project={opened.project} rows={projectRows(opened.project)} shipments={projectShips(opened.project)} rights={rights} reload={reload} onPrintLabel={canWarehouse ? (grn) => void printLabel(grn) : undefined} close={() => setOpened(null)} />}
    {opened?.kind === "noupd" && <NoUpdWindow shipment={latestOf(opened.shipment)} onStale={reload} report={reportOf("noupd", opened.shipment)} close={() => setOpened(null)} />}
    {opened?.kind === "bare" && <ShipWithoutDataWindow shipment={latestOf(opened.shipment)} gaps={latestOf(opened.shipment).missing_ship} onStale={reload} report={reportOf("bare", opened.shipment)} close={() => setOpened(null)} />}
    {header === "printer" && <PrintSetupWindow kind="intake" readOnly={!canAct(principal, "warehouse")} close={() => setHeader(null)} />}
    {header === "good" && <FinishedStockIntakeWindow onPrintLabel={printLabel} onSaved={reload} close={() => setHeader(null)} />}
    {header === "request" && <ShipmentRequestWindow reload={reload} close={() => setHeader(null)} onDone={(done, shipment, press) => { outcomes.begin(); outcomes.tell(`request:${shipment?.id ?? ""}`, shipment ? aboutOf(shipment) : undefined, { ...done, open: shipment?.id }, press); }} onPrintLabel={canWarehouse ? (grn) => void printLabel(grn) : undefined} />}
    {permissionProject && <PackingPermissionWindow project={permissionProject.project} items={permissionProject.items} editable={canDispatch} close={() => setPermissionProject(null)} saved={reload} />}
    {projectData && <DispatchCard project={projectData.project} stage={projectData.stage} customer={head[projectData.project]?.customer} canEdit={canDispatch} onSaved={() => void reload()} close={() => setProjectData(null)} />}
    {deliveryEdit && <ItemDeliveryWindow project={deliveryEdit.project} items={deliveryEdit.items} close={() => setDeliveryEdit(null)} onSaved={reload} />}
  </section></UpdReadingsProvider>;
}
