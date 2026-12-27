import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { ApiError, DELIVERY_FIELDS, failureText, shippingApi, type DeliveryValues, type ItemAddressee, type Shipment } from "./api";
import { termsText } from "./carriers";
import { blankDelivery, commonRecords, useDirectory, usualDelivery, withRecords, type RecordIds } from "./CustomerPicker";
import { deliveryConflicts } from "./deliveryConflicts";
import { DeliveryFields, deliveryProblems, problemSummary, type DeliveryDraft } from "./deliveryFields";
import { actShares } from "./dispatchPositionRows";
import { parseDecimal } from "./decimalInput";
import { canPack, kbKey, num, ofProject, packAllowed, packable, permittedPack, round2 } from "./intakeStages";
import { BoxTable, LaidLine } from "./BoxTable";
import { addBox, blankBox, boxesBody, boxesState, changeBox, filled, fmt, heldBy, MAX_BOXES, removeBox, spread, type BoxDraft, type PackItem } from "./boxLayout";
import { PageWindow } from "./PageWindow";
import { compareShipments } from "./shipmentOrder";
import { deliveryGroups, intakeApi, type DispatchShipment, type IntakeRow } from "./productionIntakeApi";
import { covered, nextPress, OutcomeLines, useOutcomes, type About, type Outcomes } from "./actionOutcomes";
import { canonicalTrack, TRACK_PROBLEM } from "./phone";
import { ACTIVE, BoxesEditor, printShipment, readyForTrack, readyToShip, type CardRights, type Mutate } from "./ShipmentCard";
import { useCanPrint } from "./rights";
import { RowActionMenu } from "./RowActionMenu";
import { DASH, filledText, gapCodes } from "./ShipmentData";
import { shipmentStageLabel } from "./dispatchStage";
import { GapCell } from "./ShipmentDataTable";
import { saveShipment } from "./shipmentSaves";
import { serverWords } from "./ServerSaid";
import { leaveButton } from "./scanHandoff";
import { SCAN_TAIL_MS, ScanReader } from "./scanKeys";
import { shipmentTitle } from "./shipmentTitle";
import { StatusChip } from "./StatusChip";
import { formatNumber, plural } from "./format";
import { checkQuantity, isQuantityError } from "./shipQuantity";
import { BeyondOrderWindow, beyondOrder, type BeyondOrder } from "./BeyondOrderWindow";
import { kbCompact } from "./intakeBoard";
import { PackingPermissionWindow } from "./PackingPermissionWindow";
import { useConfirm } from "./useConfirm";
import "./packWindow.css";

/* Окно «Упаковка» (владелец 02.12.2026): четыре шага сверху вниз — что упаковать, короба, данные отправки, упаковано и ждёт
   отгрузки. Одна кнопка «Упаковать»: отправка → короба → данные отправки → PL → DN. «—» в данных значит «данных нет,
   отправляем без них» и считается внесённым; менеджер может дописать позже.
   Обход 26.12.2026 (INT-03, 19, 20): окно открывается с отмеченными КБ, которые можно упаковать, шапка и главная кнопка стоят
   на месте при прокрутке, количество в месте — целые штуки.
   Чем кончилось действие — в хранилище итогов страницы (`actionOutcomes.tsx`), ключ «действие + отправка»: отказ назван, переживает
   перечитывание и закрытое окно, чужой ответ его не стирает. Своего места для итогов у окна и его строк нет. Проверки набранного
   (пустое поле, лишние штуки, не прочитанная доставка) — не итоги: они стоят у полей и в нижней строке. */

type DataKey = "receiver" | "contact" | "phone" | "shipping_point" | "terms" | "carrier" | "upd_type";
const placesText = (count: number) => `${count} ${plural(count, ["место", "места", "мест"])}`;

const OPEN = ["Новая", "Собрана", "Упакована"];
const cmp = (value: unknown) => String(value ?? "").split(/\s+/).filter(Boolean).join(" ").toLowerCase();
const projectsOf = (shipment: DispatchShipment) => [...new Set(shipment.lines.map((line) => line.project.trim().toUpperCase()))].sort().join("|");
const docName = (shipment: DispatchShipment) => shipment.pl_number || shipmentTitle(shipment);
const aboutOf = (shipment: Shipment): About => ({ id: shipment.id, title: shipmentTitle(shipment), pl: shipment.pl_number || undefined });
/** Действие со строкой отправки: ключ — «ship:<id>», итог — в хранилище. `false` — не сделано. */
type Act = (action: string, shipment: Shipment, operation: () => Promise<unknown>, message: Parameters<Mutate>[2]) => Promise<boolean>;
/** Рядом с остальным: печать и трек. Вернёт слова отказа, пусто — сделано. */
type Beside = (action: string, shipment: Shipment, operation: () => Promise<string[]>) => Promise<string>;
interface Packed { shipment: Shipment; done: string; said: string[] }
/** Упаковка набора КБ: `where` — в какую отправку, null — в новую. Работа вернёт null, если окно ещё спрашивает. */
type Packing = (kbs: string[], where: Shipment | null, work: () => Promise<Packed | null>) => Promise<boolean>;
/** Отправка заведена, а шаг после неё не прошёл: отказ — уже о ней. */
class StepFailure extends Error { constructor(message: string, readonly shipment: Shipment, readonly said: string[]) { super(message); } }
/** «PL503К.7-1 · упаковано · КБ2» — строка выбора «Куда упаковать». */
export function shipmentOption(shipment: DispatchShipment): string {
  const taken = shipment.lines.filter((line) => num(line.picked) > 0);
  const kbs = [...new Set((taken.length ? taken : shipment.lines).map((line) => line.item_index))];
  return [docName(shipment), shipmentStageLabel(shipment).toLowerCase(), kbs.join(", ")].filter(Boolean).join(" · ");
}
type BoxBody = { kind: string; dims: string; net: string; gross: string; seal: string; items: Array<{ item_index: string; quantity: string }> };
const boxBodyOf = (box: Shipment["boxes"][number]): BoxBody => ({ kind: box.kind, dims: box.dims, net: box.net, gross: box.gross, seal: box.seal,
  items: box.items.map((item) => ({ item_index: item.item_index, quantity: String(item.quantity) })) });

/** «5 шт», «4 м + 5 шт»: разные единицы не складываются. */
const totalText = (items: PackItem[]) => {
  const sums = new Map<string, number>();
  for (const item of items) sums.set(item.unit || "шт", round2((sums.get(item.unit || "шт") ?? 0) + item.qty));
  return [...sums].map(([unit, sum]) => `${formatNumber(sum)} ${unit}`).join(" + ");
};
/** КБ, которые можно упаковать сейчас, и сколько: с этим окно открывается. */
const permitted = (rows: IntakeRow[]) => Object.fromEntries(rows.filter(canPack).map((row) => [kbKey(row), fmt(permittedPack(row))]));

/** Скан, пришедший в окно, кнопку не нажимает: ни Enter после кода, ни Enter следом за Tab (поля печатают как всегда). */
function useNoScanPress() {
  const keys = useRef(new ScanReader());
  return useCallback((event: KeyboardEvent) => {
    const key = keys.current.read(event.nativeEvent);
    if (!key) return;
    const inside = key.sign && key.code.length > 1;
    const ends = key.end && (key.scanned || key.sinceEnd <= SCAN_TAIL_MS);
    if (key.end && key.scanned) keys.current.take(event.nativeEvent);
    if (event.key !== "Tab" && (inside || ends) && (event.target as Element).closest("button, summary, input[type=checkbox]")) { event.preventDefault(); event.stopPropagation(); }
  }, []);
}

/** Все итоги окна пишутся только здесь (`PackWindowOutcomes.test.tsx` следит): ключ — действие и отправка, у упаковки ещё набор КБ;
 *  прав ответ, чьё нажатие позже. Одно действие за раз: `busy` из старого рендера второе нажатие не удержит. */
function useWindowActs(project: string, outcomes: Outcomes, reload: () => Promise<void> | void) {
  const inFlight = useRef(false);
  const [busy, setBusy] = useState("");
  const single = async (key: string, job: () => Promise<boolean>) => {
    if (inFlight.current) return false;
    inFlight.current = true; setBusy(key);
    try { return await job(); } finally { inFlight.current = false; setBusy(""); }
  };
  const act: Act = (action, shipment, operation, message) => {
    const key = `${action}:${shipment.id}`;
    return single(key, () => outcomes.run(key, aboutOf(shipment), operation, message, reload));
  };
  /** Прочитанных слов («перепечатайте PL, DN…») не убирает; напечатали — просьба перепечатать снята. */
  const beside: Beside = async (action, shipment, operation) => {
    const key = `${action}:${shipment.id}`, press = nextPress();
    const printed = action.startsWith("print-") ? outcomes.printing(shipment.id) : undefined;
    try {
      const said = await operation();
      if (said.length) outcomes.tell(key, aboutOf(shipment), { said }, press); else outcomes.drop(key, press);
      printed?.();
      return "";
    } catch (reason) {
      const error = failureText(reason, "не выполнено");
      outcomes.tell(key, aboutOf(shipment), { error }, press);
      return error;
    }
  };
  /** До отправки отказ — о проекте и КБ; отправка заведена — и отказ шага, и удача уже о ней. */
  const packing: Packing = (kbs, where, work) => single(`pack:${project}`, async () => {
    const set = [...kbs].sort().join(", "), press = nextPress();
    const keyOf = (shipment: Shipment | null) => `pack:${shipment?.id ?? `new-${project}`}:${set}`;
    const told = (shipment: Shipment, result: Parameters<Outcomes["tell"]>[2]) => { if (keyOf(where) !== keyOf(shipment)) outcomes.drop(keyOf(where), press); outcomes.tell(keyOf(shipment), aboutOf(shipment), result, press); };
    try {
      const made = await work();
      if (!made) return false;  // сверх заказа: окно спрашивает, ещё ничего не случилось
      told(made.shipment, made);
      await reload();
      return true;
    } catch (reason) {
      if (reason instanceof StepFailure) told(reason.shipment, { error: reason.message, said: reason.said });
      else outcomes.tell(keyOf(where), where ? aboutOf(where) : { id: `p:${project}`, title: `${project} · ${kbs.slice(0, 3).join(", ")}${kbs.length > 3 ? ` и ещё ${kbs.length - 3}` : ""}` }, { error: failureText(reason, "не упаковано") }, press);
      return false;
    }
  });
  return { busy, act, beside, packing };
}

export function PackWindow({ project, rows, shipments, rights, reload, close, onPrintLabel, onOpenShipment, forShipment, aimed, outcomes: shared }: {
  project: string; rows: IntakeRow[]; shipments: DispatchShipment[]; rights: CardRights;
  reload: () => Promise<void> | void; close: () => void;
  /** ГРН в таблице — ссылка на печать этикетки; без неё — просто текст. */
  onPrintLabel?: (grn: string) => void;
  /** PL в «Упаковано, ждёт отгрузки» открывает карточку отправки у страницы. */
  onOpenShipment: (shipment: DispatchShipment) => void;
  /** id отправки, из меню которой открыли окно: добавляют в неё и ни в какую другую, а что добавить — отмечает человек. */
  forShipment?: string;
  /** Окно уже открыто, а его снова позвали с карточки отправки: число растёт — «Куда упаковать» встаёт на `forShipment`. */
  aimed?: number;
  /** Итоги страницы: живут дольше окна. Без них (окно само по себе) — свои. */
  outcomes?: Outcomes;
}) {
  const alone = useOutcomes();
  const outcomes = shared ?? alone;
  const { busy, act, beside, packing } = useWindowActs(project, outcomes, reload);
  const candidates = rows.filter((row) => packable(row) > 0 && row.good_id);
  const open = shipments.filter((shipment) => ["Новая", "Собрана", "Упакована"].includes(shipment.status)).sort(compareShipments);
  // Набранное в форме упаковки: Esc и × спрашивают, прежде чем его выбросить.
  const [dirty, setDirty] = useState(false);
  // Паковать нечего — считает форма (она знает про начатую упаковку); окно только прячет подсказку и нумерует шаги.
  const [nothing, setNothing] = useState(false);
  // Отправка заведена, а шаги не закончены: форма с «Повторить» остаётся, даже если упаковывать больше нечего.
  const [started, setStarted] = useState(false);
  const noScanPress = useNoScanPress();
  // «Документы X» стоят поверх окна упаковки: пока открыты, итоги — в них.
  const [layout, setLayout] = useState<string | null>(null);
  const layoutShipment = open.find((shipment) => shipment.id === layout) ?? null;

  const packed = open.length > 0 && <PackedTable layoutShipment={layoutShipment} setLayout={setLayout} no={!candidates.length && !started ? null : nothing ? 2 : 4} shipments={open} rights={rights} busy={busy} outcomes={outcomes} act={act} beside={beside} reload={reload} openData={onOpenShipment} />;
  return <PageWindow label={`Упаковка ${project}`} close={close} size="table" dirty={dirty}>
    <section className="panel intake-window intake-pack pack-window" onKeyDownCapture={noScanPress}>
      <header className="page-head"><h2>Упаковка · {project}</h2>
        <button type="button" className="win-x" data-window-close="" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={close}>×</button></header>
      <div className="pack-outcomes"><OutcomeLines outcomes={layoutShipment ? covered(outcomes) : outcomes} /></div>
      {candidates.length > 0 || started
        ? <PackForm project={project} candidates={candidates} shipments={shipments} rights={rights} busy={busy} begin={outcomes.begin} packing={packing} reload={reload} onPrintLabel={onPrintLabel} onDirty={setDirty} onNothing={setNothing} onStarted={setStarted} forShipment={forShipment} aimed={aimed}>{packed}</PackForm>
        : <div className="pack-body"><div className="empty">Принятого и не упакованного по проекту нет.</div>{packed}</div>}
    </section>
  </PageWindow>;
}

function Step({ no, title, children }: { no: number | null; title: string; children?: ReactNode }) {
  return <h3 className="pack-step">{no !== null && <span className="pw-no">{no}</span>}{title}{children}</h3>;
}

type PackStep = "Короба" | "Данные отправки" | "PL" | "DN";
/** Доставка, с которой нажали «Упаковать»: что дали КБ или отправка, чьи записи справочника, что подставлено от заказчика. */
interface Collected { given: Partial<DeliveryValues> | undefined; stored: RecordIds; usual: Partial<DeliveryDraft> }

function PackForm({ project, candidates, shipments, rights, busy, begin, packing, reload, onPrintLabel, onDirty, onNothing, onStarted, forShipment, aimed, children }: {
  project: string; candidates: IntakeRow[]; shipments: DispatchShipment[]; rights: CardRights; busy: string;
  /** Человек нажал: прочитанное уходит, даже если откажет сам экран. */
  begin: () => void; packing: Packing;
  reload: () => Promise<void> | void; onPrintLabel?: (grn: string) => void; onDirty: (dirty: boolean) => void; onNothing: (nothing: boolean) => void;
  onStarted: (started: boolean) => void; forShipment?: string; aimed?: number;
  /** Шаг 4 — под полями, над закреплённой строкой действий. */
  children?: ReactNode;
}) {
  // Окно открыли упаковать разрешённое: оно уже отмечено с разрешённым количеством — слоем под набранным, закрыть окно с ним
  // можно без вопроса. После упаковки слой пуст: готовая кнопка следом упаковала бы лишнее.
  const [preset, setPreset] = useState<Record<string, string>>(() => rights.canEdit && !forShipment ? permitted(candidates) : {});
  const [refill, setRefill] = useState(false);
  const [qty, setQty] = useState<Record<string, string>>({});
  const [marked, setMarked] = useState<Record<string, boolean>>({});
  const [boxesDraft, setBoxesDraft] = useState<BoxDraft[] | null>(null);
  const [edits, setEdits] = useState<Partial<Record<DataKey, string>>>({});
  const [problem, setProblem] = useState("");
  const [addresseeVersion, setAddresseeVersion] = useState<number | null>(null);
  const [destinations, setDestinations] = useState<ItemAddressee[]>([]);
  const [deliveryReload, setDeliveryReload] = useState(0);
  const [refreshFailed, setRefreshFailed] = useState(false);
  // «Куда упаковать»: null — по умолчанию (последняя открытая отправка проекта с той же доставкой), "new" — новая.
  const [choice, setChoice] = useState<string | null>(forShipment ?? null);
  // Позвали с карточки другой отправки: набранное остаётся, адрес — её, а не прежний выбор.
  useEffect(() => { if (forShipment) setChoice(forShipment); }, [forShipment, aimed]);
  // Ключ повтора живёт до успеха: повтор после обрыва связи вернёт уже заведённую отправку, а не заведёт вторую.
  const packKey = useRef(crypto.randomUUID());
  const packSignature = useRef("");
  const [pending, setPending] = useState<{ shipment: Shipment; step: PackStep; boxBody: unknown[]; docs: boolean; data: Collected } | null>(null);
  /** КБ начатой упаковки: «Повторить» — о них же, хотя в перечитанном списке их уже нет. */
  const packedKbs = useRef<string[]>([]);
  /** Форма ещё на экране: в закрытой спрашивать «больше заказа?» некого. */
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  // Слова сервера обо всех шагах упаковки («перепечатайте PL…», «прежняя доставка осталась в…»), и до сбоя, и после повтора.
  const headWarnings = useRef<string[]>([]);
  const say = (said: string[]) => { headWarnings.current = [...new Set([...headWarnings.current, ...said])]; };
  // Доставка КБ обновляется сама при открытии окна (кнопки «Обновить доставку КБ» больше нет).
  useEffect(() => {
    let live = true;
    setAddresseeVersion(null); setProblem(""); setRefreshFailed(false);
    Promise.all([intakeApi.dispatch(project), shippingApi.itemAddressees(project)]).then(([result, delivery]) => {
      if (live) { setAddresseeVersion(result.addressee?.version ?? 0); setDestinations(delivery.items ?? []); }
    }).catch((reason) => { if (live) { setRefreshFailed(true); setProblem(failureText(reason, "Не удалось обновить доставку КБ.")); } });
    return () => { live = false; };
  }, [project, deliveryReload]);

  // Разрешили упаковку отсюда же — форма открывается так же готовой; один раз, по уже перечитанным строкам.
  useEffect(() => { if (refill) { setRefill(false); setPreset(permitted(candidates)); } }, [refill, candidates]);
  // У разрешённых КБ разная доставка — сразу отмечена одна группа: вместе их не упаковать.
  const ready = deliveryGroups(destinations.filter((item) => candidates.some((row) => canPack(row) && row.item_index === item.item_index)));
  const offered = (row: IntakeRow) => ready.length > 1 && !ready[0].items.includes(row.item_index) ? undefined : preset[kbKey(row)];
  const textOf = (row: IntakeRow) => qty[kbKey(row)] ?? offered(row) ?? "";
  const isMarked = (row: IntakeRow) => rights.canEdit && canPack(row) && (marked[kbKey(row)] ?? offered(row) !== undefined);
  /** Отказ под количеством отмеченной КБ. Весь остаток старой записи проходит и дробным — так же решает сервер. */
  const problemOf = (row: IntakeRow): string => {
    if (!isMarked(row)) return "";
    const number = checkQuantity(textOf(row));
    if (isQuantityError(number)) return number.error;
    const checked = checkQuantity(textOf(row), { unit: row.unit });
    if (isQuantityError(checked) && number.value !== packable(row)) return checked.error;
    return number.value > permittedPack(row) ? `Можно не больше ${formatNumber(permittedPack(row))}` : "";
  };
  const rowErrors = candidates.filter((row) => problemOf(row) !== "");
  const amountOf = (row: IntakeRow) => parseDecimal(textOf(row)) ?? 0;
  const chosen = candidates.filter((row) => isMarked(row) && amountOf(row) > 0);
  const totals: PackItem[] = chosen.map((row) => ({ index: row.item_index, name: row.name, qty: amountOf(row), unit: row.unit }));
  const groups = deliveryGroups(destinations.filter((item) => candidates.some((row) => row.item_index === item.item_index)));
  const chosenGroups = deliveryGroups(destinations.filter((item) => chosen.some((row) => row.item_index === item.item_index)));
  const canEdit = rights.canEdit;
  // Паковать нечего (нет разрешения или разрешённое уже упаковано): коробов и данных отправки заполнять не из чего.
  // Начатую упаковку («Повторить: шаг») это не прячет.
  const nothing = !pending && !candidates.some(canPack);
  useEffect(() => { onNothing(nothing); return () => onNothing(false); }, [nothing, onNothing]);
  const waiting = candidates.filter((row) => !packAllowed(row));
  const used = candidates.filter((row) => packAllowed(row) && !canPack(row));
  const [permit, setPermit] = useState(false);

  const previous = useMemo(() => shipments.filter((shipment) => shipment.boxes.length > 0 && ofProject(shipment, project)).sort(compareShipments)[0], [shipments, project]);

  // Куда упаковать (владелец 03.12.2026: «одним лотом отправляем»): открытые отправки проекта, чья доставка не
  // расходится с доставкой КБ; по умолчанию — самая свежая из них.
  const kbDelivery = (chosenGroups[0] ?? groups[0])?.delivery;
  const targets = shipments.filter((shipment) => OPEN.includes(shipment.status) && ofProject(shipment, project)
    // Своя отправка меню, пока ничего не отмечено, стоит: расходиться ещё не с чем.
    && ((shipment.id === forShipment && !chosen.length) || deliveryConflicts(shipment, kbDelivery ?? {}).length === 0))
    .sort((a, b) => (a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : 0));
  // Окно открыли ради одной отправки: не подходит она — новая, а не соседняя.
  const own = forShipment !== undefined && choice === forShipment;
  const target = choice === "new" ? null : targets.find((shipment) => shipment.id === choice) ?? (own ? null : targets[0]) ?? null;
  const misfit = own && !target ? shipments.find((shipment) => shipment.id === forShipment && OPEN.includes(shipment.status)) : undefined;
  const held = heldBy(target);
  const targetPlaces = held.boxes.length;

  // Короба: пока человек не трогал раскладку, это один короб со всем отмеченным.
  const boxes = filled(boxesDraft ?? [blankBox()], totals);
  const layout = boxesState(boxes, totals, [], held);
  const change = (at: number, patch: Partial<BoxDraft>) => setBoxesDraft(changeBox(boxesDraft ?? [blankBox()], at, patch));

  // Данные отправки: то, что даёт доставка выбранных КБ (в существующую — её данные), поверх — набранное здесь.
  // Пока шаг можно повторить, доставка — та, с которой нажали «Упаковать»: перечитанный список уже без упакованных КБ.
  const given: Partial<DeliveryValues> | undefined = pending ? pending.data.given : target ? target as unknown as DeliveryValues : kbDelivery;
  const group = chosenGroups[0] ?? groups[0];
  const stored: RecordIds = pending ? pending.data.stored : target ?? commonRecords(destinations.filter((item) => group?.items.includes(item.item_index)));
  const directory = useDirectory({ project, stored, enabled: canEdit && !nothing, prefill: false });
  // Доставку этих КБ никто не вносил — способ и ТК заказчика: слоем под набранным, а не набранным, — отметили КБ со своей
  // доставкой, и осталась её доставка; закрыть окно с ними можно без вопроса.
  const usual = pending ? pending.data.usual : addresseeVersion !== null && directory.owner?.customer && blankDelivery(given ?? {}, directory.owner) ? usualDelivery(directory.owner.customer) ?? {} : {};
  const base: Partial<DeliveryValues> = { ...given, ...usual as Partial<DeliveryValues> };
  const records = directory.changes((edits.terms ?? String(base.terms ?? "")) === "САМОВЫВОЗ");
  const typed = Object.values(qty).some((text) => text.trim()) || Object.keys(marked).length > 0 || boxesDraft !== null || Object.keys(records).length > 0 || Object.keys(edits).length > 0;
  useEffect(() => { onDirty(typed); return () => onDirty(false); }, [typed, onDirty]);
  const value = (key: DataKey): string => edits[key] ?? String(base[key] ?? "");
  const set = (key: DataKey, next: string) => setEdits((current) => ({ ...current, [key]: next }));
  const pickup = value("terms") === "САМОВЫВОЗ";
  const carrierTrip = value("terms") === "ДОСТАВКА ТК";
  const need: Record<DataKey, boolean> = {
    receiver: !filledText(value("receiver")), contact: false, phone: !filledText(value("phone")),
    shipping_point: !pickup && !filledText(value("shipping_point")), terms: !value("terms"),
    carrier: carrierTrip && !filledText(value("carrier")), upd_type: !value("upd_type"),
  };
  const noUpd = value("upd_type") === "БЕЗ УПД";
  const names: Record<DataKey, string> = { receiver: "организация", contact: "получатель", phone: "телефон", shipping_point: "адрес", terms: "способ доставки", carrier: "перевозчик", upd_type: "тип УПД" };
  const open = (Object.keys(need) as DataKey[]).filter((key) => need[key]).map((key) => names[key]);

  const useLast = () => {
    if (!previous) return;
    setBoxesDraft(spread(previous.boxes.map((box) => ({ ...blankBox(), kind: box.kind, dims: box.dims, net: box.net, gross: box.gross })), totals));
  };

  const clear = () => { setPreset({}); setMarked({}); setQty({}); setBoxesDraft(null); };
  /** Цепочка после создания отправки. Сбой не сбрасывает форму: короба и данные остаются, шаг можно повторить.
   *  `docs` — выдать недостающие PL/DN; в существующую отправку — нет: сервер перевыпустил только то, что у неё было. */
  const finish = async (created: Shipment, from: PackStep, boxBody: unknown[], draft: Record<string, string | undefined>, chosenRecords: RecordIds, docs = true): Promise<Shipment> => {
    let shipment = created;
    let step: PackStep = from;
    try {
      if (step === "Короба") {
        const laid = await shippingApi.boxes(shipment.id, { version: shipment.version, tk_note: shipment.tk_note ?? "", boxes: boxBody as never });
        shipment = laid.shipment; say(serverWords(laid));
        step = "Данные отправки";
      }
      if (step === "Данные отправки") {
        if (Object.keys(draft).length || Object.keys(chosenRecords).length) shipment = await saveShipment(shipment as DispatchShipment, draft, chosenRecords, say) as Shipment;
        step = "PL";
      }
      if (step === "PL" && docs) {
        if (!shipment.pl_number) shipment = (await shippingApi.issueDocument(shipment.id, shipment.version, "pl")).shipment;
        step = "DN";
      }
      if (docs && !shipment.dn_number) shipment = (await shippingApi.issueDocument(shipment.id, shipment.version, "dn")).shipment;
    } catch (reason) {
      const cause = (reason as { cause?: unknown }).cause ?? reason;
      await Promise.resolve(reload()).catch(() => undefined);
      directory.refused(cause);
      setPending({ shipment, step, boxBody, docs, data: { given, stored: { address_id: stored.address_id, contact_id: stored.contact_id }, usual } });
      throw new StepFailure(`Шаг «${step}» не выполнен: ${failureText(cause, "ошибка")}. Отправка ${shipmentTitle(shipment)} уже создана — нажмите «Повторить: ${step}» или продолжите в блоке «Упаковано, ждёт отгрузки».`, shipment, headWarnings.current);
    }
    packKey.current = crypto.randomUUID(); packSignature.current = "";
    setPending(null); onStarted(false);
    clear(); setEdits({}); directory.reset();
    return shipment;
  };
  /** Собранное для отправки. Повтор шага шлёт то же самое; другим оно станет, только если человек сам поправил форму или
   *  сервер отказал в записи справочника. */
  const typedData = () => {
    const { address_id: _address, contact_id: _contact, ...draft } = withRecords(Object.fromEntries(Object.entries({ ...usual, ...edits }).filter(([, text]) => text !== undefined)), records);
    return draft as Record<string, string | undefined>;
  };
  const packedText = (shipment: Shipment) => `Упаковано: ${[project, shipment.pl_number].filter(Boolean).join(" · ")}`;
  const retry = () => {
    if (!pending) return;
    const latest = shipments.find((item) => item.id === pending.shipment.id);
    const base = latest && latest.version > pending.shipment.version ? latest as Shipment : pending.shipment;
    begin();
    void packing(packedKbs.current, base, async () => { const shipment = await finish(base, pending.step, pending.boxBody, typedData(), records, pending.docs); return { shipment, done: packedText(shipment), said: headWarnings.current }; });
  };

  const total = totalText(totals);
  const wrong = [...rowErrors.map((row) => row.item_index), ...layout.wrong];
  const canSend = chosen.length > 0 && !rowErrors.length && layout.ok;
  const [beyond, setBeyond] = useState<BeyondOrder | null>(null);
  const pack = (confirmBeyond = false) => {
    setProblem(""); begin();
    if (busy || pending || !canSend) return;
    if (chosenGroups.length > 1) { setProblem("У выбранных КБ разные данные доставки. Упакуйте каждую группу отдельной отправкой; введённые количества сохранены."); return; }
    const summary = records.contact_id ? "" : problemSummary(deliveryProblems({ phone: value("phone") }, { phone: String(base.phone ?? "") }));
    if (summary) { setProblem(summary); return; }
    const lines = chosen.map((row) => ({ good_id: String(row.good_id), version: row.good_version ?? 0, quantity: String(amountOf(row)) }));
    const boxBody = boxesBody(boxes, totals);
    headWarnings.current = [];
    const draft = typedData();
    // Ключ повтора привязан к телу запроса: тот же набор КБ и количеств — тот же ключ (повтор), иной — новый (иначе 409).
    const signature = JSON.stringify([project, addresseeVersion ?? 0, lines, target?.id ?? "", target?.version ?? 0, confirmBeyond]);
    if (packSignature.current !== signature) { packKey.current = crypto.randomUUID(); packSignature.current = signature; }
    const into = target ? { shipment_id: target.id, shipment_version: target.version } : {};
    const typedBoxes = boxesDraft !== null;
    packedKbs.current = totals.map((item) => item.index);
    void packing(packedKbs.current, target, async () => {
      let shipment: Shipment;
      try {
        // The server resolves all selected KBs and freezes the destination for this consignment.
        const result = await shippingApi.projectShip({ project, addressee_version: addresseeVersion ?? 0, lines, ship: false, ...into, ...(confirmBeyond ? { confirm_beyond_order: true } : {}) }, packKey.current);
        shipment = result.shipment; onStarted(true);
        say([...(result.reissued ? ["Состав PL/DN изменился — перепечатайте PL, DN и этикетки коробов"] : []), ...serverWords(result)]);
      } catch (reason) {
        // Сверх остатка заказа — не отказ: окно спрашивает, подтверждение повторяет упаковку. Окно закрыли — отказ: ничего не упаковано.
        const info = beyondOrder(reason);
        if (info && !alive.current) throw reason;
        if (info) { setBeyond(info); return null; }
        if (reason instanceof ApiError && [409, 422].includes(reason.status)) {
          setProblem("Проверьте обновлённые остатки, разрешения и доставку; ваш ввод сохранён.");
          setAddresseeVersion(null);
          try {
            const [, refreshed, delivery] = await Promise.all([reload(), intakeApi.dispatch(project), shippingApi.itemAddressees(project)]);
            setAddresseeVersion(refreshed.addressee?.version ?? 0);
            setDestinations(delivery.items ?? []);
          } catch (refreshReason) {
            setRefreshFailed(true); setProblem(failureText(refreshReason, "Не удалось обновить доставку КБ."));
          }
        }
        throw reason;
      }
      if (!target) { shipment = await finish(shipment, "Короба", boxBody, draft, records); return { shipment, done: packedText(shipment), said: headWarnings.current }; }
      // В существующую: сервер положил добавленное новым местом в конец; своя раскладка — прежние места + набранные здесь.
      const placed = [...shipment.boxes.slice(0, -1).map(boxBodyOf), ...boxBody];
      shipment = await finish(shipment, typedBoxes ? "Короба" : "Данные отправки", placed, draft, records, false);
      return { shipment, done: `Добавлено в ${shipment.pl_number || shipmentTitle(shipment)}: ${totals.map((item) => item.index).join(", ")} · ${total}`, said: headWarnings.current };
    });
  };

  const gross = layout.gross;
  const working = canEdit && !nothing;
  return <>
    <div className="pack-body">
      {beyond && <BeyondOrderWindow info={beyond} busy={Boolean(busy)} back={() => setBeyond(null)} confirm={() => { setBeyond(null); pack(true); }} />}
      {groups.length > 1 && <div className="item-delivery-groups" aria-label="Группы доставки">
        {groups.map((group, index) => <div key={index}>
          <strong>{`Доставка ${index + 1} · `}{group.items.join(", ")}</strong>
          <span>{[group.delivery.receiver, group.delivery.contact, group.delivery.phone, group.delivery.shipping_point,
            termsText(group.delivery.terms), group.delivery.carrier, group.delivery.upd_type].filter(Boolean).join(" · ") || "Не задана"}</span>
        </div>)}
      </div>}
      <Step no={1} title="Что упаковать" />
      <div className="table-scroll pack-scroll"><table className="pack-table pack-kbs">
        <thead><tr><th aria-label="Отметка" /><th>КБ</th><th>Наименование</th><th>ГРН</th><th className="num">Заказано</th><th className="num">Упаковано</th><th className="num">На складе</th><th className="num">Разрешено</th><th className="num">Упаковать</th></tr></thead>
        <tbody>{candidates.map((row) => {
          const key = kbKey(row);
          const allowed = canPack(row) && canEdit;
          const limit = permittedPack(row);
          const reason = problemOf(row);
          // Только партии, что ещё лежат на складе ГП (из них «На складе»); упакованные раньше сюда не попадают.
          const grns = [...new Set(actShares(row, shipments).map((share) => share.grn).filter(Boolean))];
          return <tr key={key} className={allowed ? undefined : "pack-off"}>
            <td className="pack-tick"><input type="checkbox" aria-label={`Упаковать ${row.item_index}`} disabled={!allowed} checked={isMarked(row)} onChange={(event) => {
              setMarked({ ...marked, [key]: event.target.checked });
              // Отметка сразу ставит разрешённое количество; набранное остаётся как есть.
              if (event.target.checked && !textOf(row).trim()) setQty({ ...qty, [key]: fmt(limit) });
            }} /></td>
            <td className="pack-kb"><strong>{row.project !== project ? `${row.project} · ` : ""}{row.item_index}</strong></td>
            <td className="pack-name">{row.name}</td>
            <td data-label="ГРН" className="pack-grns">{grns.length ? grns.map((grn, at) => <span key={grn}>{at > 0 && ", "}{onPrintLabel
              ? <button type="button" className="pw-grn" title="Печать этикетки ГРН" onClick={() => onPrintLabel(grn)}>{grn}</button> : grn}</span>) : <span className="muted">—</span>}</td>
            <td className="num" data-label="Заказано">{row.needed} {row.unit}</td>
            <td className="num" data-label="Упаковано">{formatNumber(num(row.packed))}</td>
            <td className="num" data-label="На складе">{formatNumber(packable(row))}</td>
            <td className="num" data-label="Разрешено">{formatNumber(limit)}</td>
            <td className="num pack-qty">{allowed ? <>
              <input className={`pack-input pack-number${reason ? " invalid" : ""}`} aria-label={`Сколько упаковать ${row.item_index}`} aria-invalid={reason !== ""} aria-describedby={reason ? `pack-hint-${key}` : undefined}
                type="text" inputMode="decimal" autoComplete="off" data-max={limit} value={textOf(row)} placeholder={`до ${fmt(limit)}`}
                onChange={(event) => { setQty({ ...qty, [key]: event.target.value }); setMarked({ ...marked, [key]: event.target.value.trim() !== "" }); }} />
              {reason && <small className="tone-danger pack-note" id={`pack-hint-${key}`}>{reason}</small>}
            </> : canPack(row) ? <span className="muted">—</span>
              : <StatusChip tone="warning" title="Упаковать можно после решения менеджера «упаковывать»">{packAllowed(row) ? "разрешённое упаковано" : "ждёт разрешения менеджера"}</StatusChip>}</td>
          </tr>;
        })}</tbody>
      </table></div>
      {permit && <PackingPermissionWindow project={project} items={candidates.filter((row) => !canPack(row)).map((row) => row.item_index)} editable={canEdit} replace close={() => setPermit(false)}
        saved={async () => { await reload(); setRefill(true); }} />}

      {working && <>
        <Step no={2} title="Короба">{target && targetPlaces > 0
          && <span className="pack-hint">{`— в ${docName(target)} уже ${placesText(targetPlaces)}, новые добавятся следом`}</span>}
          <span className="pack-step-acts">
            {previous && <button type="button" className="secondary small" disabled={!chosen.length} onClick={useLast}>Как в прошлый раз ({previous.pl_number || shipmentTitle(previous)})</button>}
            <button type="button" className="secondary small" disabled={!chosen.length || boxes.length < 2} onClick={() => setBoxesDraft(spread(boxes, totals))}>Разложить поровну</button>
            <button type="button" className="secondary small" disabled={targetPlaces + boxes.length >= MAX_BOXES} onClick={() => setBoxesDraft(addBox(boxes, totals))}>+ Короб</button></span></Step>
        <BoxTable boxes={boxes} items={totals} state={layout} first={targetPlaces} onChange={change} onRemove={(at) => setBoxesDraft(removeBox(boxes, at, totals))} />
        <LaidLine state={layout} />

        <Step no={3} title="Данные отправки"><span className="pack-hint">— пустое может дописать менеджер позже</span></Step>
        <DeliveryFields className="wide-grid" values={{ receiver: value("receiver"), contact: value("contact"), phone: value("phone"), shipping_point: value("shipping_point"),
          terms: value("terms"), carrier: value("carrier"), upd_type: value("upd_type") }} stored={{ phone: String(base.phone ?? "") }}
          disabled={!canEdit} showDash={canEdit} noUpd={noUpd} required={need} directory={directory}
          onChange={(patch) => { for (const [key, text] of Object.entries(patch)) set(key as DataKey, text); }} />
      </>}
      {children}
    </div>
    {nothing && <div className="pack-foot">
      <span className="pack-sum tone-warn" role="status">Упаковать сейчас нечего: {[
        waiting.length ? `${kbCompact(waiting)} — нет разрешения менеджера` : "",
        used.length ? `${kbCompact(used)} — разрешённое уже упаковано` : "",
      ].filter(Boolean).join("; ")}.</span>
      {canEdit && <button type="button" className="primary" onClick={() => setPermit(true)}>Разрешить упаковку…</button>}
    </div>}
    {working && <div className="pack-foot">
      <span className="pack-sum">
        {chosen.length || wrong.length ? <>
          {chosen.length > 0 && <strong>{totals.map((item) => item.index).join(", ")} · {total} · {placesText(boxes.length)}{gross.sum > 0 && !gross.missing.length ? ` · брутто ${fmt(gross.sum)} кг` : ""}</strong>}
          {wrong.length > 0 ? <span className="tone-danger">Исправьте: {wrong.join(", ")}</span>
            : !layout.ok && <span className="tone-warn">Разложите по коробам: {[...layout.laid.filter((item) => Math.abs(item.got - item.qty) >= 0.005).map((item) => `${item.index} ${fmt(item.got)} из ${fmt(item.qty)}`),
              ...(layout.empty.length ? [`пустое место ${layout.empty.join(", ")}`] : [])].join(" · ")}</span>}
          {gross.sum > 0 && gross.missing.length > 0 && <span className="tone-warn">брутто не внесён: место {gross.missing.join(", ")}</span>}
          {misfit && <span className="tone-warn">у {docName(misfit)} другая доставка — будет новая отправка</span>}
          {noUpd && <span className="tone-warn">без УПД</span>}
          {open.length > 0 && <span className="tone-warn">не внесено: {open.join(", ")}</span>}</>
          : <span className="muted">Отметьте КБ и укажите, сколько упаковать</span>}
        {own && target && !pending && <span role="status">добавится в {docName(target)}</span>}
        {problem && <span className="tone-danger" role="alert">{problem}</span>}</span>
      {targets.length > 0 && <label className="pack-into">Куда упаковать
        <select className="pack-input" aria-label="Куда упаковать" value={target?.id ?? "new"} disabled={Boolean(busy) || Boolean(pending)}
          onChange={(event) => setChoice(event.target.value)}>
          {targets.map((shipment) => <option key={shipment.id} value={shipment.id}>{shipmentOption(shipment)}</option>)}
          <option value="new">Новая отправка</option></select></label>}
      {refreshFailed && <button type="button" className="secondary" onClick={() => setDeliveryReload((count) => count + 1)}>Повторить загрузку доставки</button>}
      {pending && <button type="button" className="secondary" disabled={Boolean(busy)} onClick={() => { setPending(null); onStarted(false); clear(); }}>Не повторять</button>}
      {pending ? <button type="button" className="primary" disabled={Boolean(busy)} onClick={() => { leaveButton(); retry(); }}>{`Повторить: ${pending.step}`}</button>
        : <button type="button" className="primary" disabled={!canSend || Boolean(busy) || addresseeVersion === null} onClick={() => { leaveButton(); pack(); }}>
          {busy === `pack:${project}` ? "Упаковываем…" : !chosen.length ? "Упаковать" : target ? `Добавить в ${docName(target)} · ${total}`
            : `Упаковать ${total} · ${placesText(boxes.length)}`}</button>}
    </div>}
  </>;
}

function PackedTable({ layoutShipment, setLayout, no, shipments, rights, busy, outcomes, act, beside, reload, openData }: {
  layoutShipment: DispatchShipment | null; setLayout: (id: string | null) => void;
  no: number | null; shipments: DispatchShipment[]; rights: CardRights; busy: string; outcomes: Outcomes; act: Act; beside: Beside; reload: () => Promise<void> | void; openData: (shipment: DispatchShipment) => void;
}) {
  const [layoutDirty, setLayoutDirty] = useState(false);
  const [confirm, confirmWindow] = useConfirm();
  return <>
    <Step no={no} title="Упаковано, ждёт отгрузки" />
    <div className="table-scroll pack-scroll"><table className="pack-table pack-packed">
      <thead><tr><th>PL</th><th>DN</th><th>КБ</th><th className="num">Кол-во</th><th className="num">Мест</th><th>Не хватает</th><th>Печать</th><th aria-label="Действия" /></tr></thead>
      <tbody>{shipments.map((shipment) => <PackedRow key={`${shipment.id}:${shipment.version}`} shipment={shipment} rights={rights} busy={busy} act={act} beside={beside} reload={reload}
        openData={() => openData(shipment)} reissue={() => setLayout(shipment.id)} mergeInto={mergeTargets(shipment, shipments)} confirm={confirm} />)}</tbody>
    </table></div>
    {confirmWindow}
    {/* Перевыпуск — на месте окна упаковки: набранное в нём цело, большая сетка мест не теснится под шагами. */}
    {layoutShipment && <PageWindow label={`Документы ${shipmentTitle(layoutShipment)}`} close={() => setLayout(null)} size="table" replace dirty={layoutDirty}>
      <section className="panel intake-window pack-window">
        <header className="page-head"><h2>Упаковка · {[...new Set(layoutShipment.lines.map((line) => line.project))].join(", ")}</h2>
          <button type="button" className="win-x" data-window-close="" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={() => setLayout(null)}>×</button></header>
        <div className="pack-outcomes"><OutcomeLines outcomes={outcomes} only={layoutShipment.id} /></div>
        <div className="pack-body"><BoxesEditor key={`${layoutShipment.id}:${layoutShipment.version}`} shipment={layoutShipment} busy={busy} mutate={(_key, operation, message) => act("boxes", layoutShipment, operation, message)} onDone={() => setLayout(null)} onDirty={setLayoutDirty} /></div>
      </section>
    </PageWindow>}
  </>;
}

/** С кем можно объединить (владелец 03.12.2026): другая открытая отправка тех же проектов, доставка, УПД и трек не
 *  расходятся — те же правила, что у сервера. */
export function mergeTargets(shipment: DispatchShipment, all: DispatchShipment[]): DispatchShipment[] {
  if (!OPEN.includes(shipment.status)) return [];
  return all.filter((other) => other.id !== shipment.id && OPEN.includes(other.status) && projectsOf(other) === projectsOf(shipment)
    && updKey(shipment) === updKey(other) && deliveryConflicts(shipment, other, [...DELIVERY_FIELDS, "track_number"]).length === 0);
}
/** Тот же УПД, что считает сервер (`upd_identity`): с № — № и дата (файл, загруженный в обе отправки дважды, не в счёт),
 *  без № — файл; плюс разрешение «без УПД». Объединять можно только при одном и том же УПД или без УПД у обеих. */
function updKey(shipment: DispatchShipment): string {
  const number = cmp(shipment.upd_number);
  const approved = Boolean((shipment as DispatchShipment & { no_upd_approved_at?: string | null }).no_upd_approved_at);
  return number ? `${number}|${shipment.upd_date ?? ""}|${approved}` : `|${cmp(shipment.upd_url)}|${approved}`;
}

function PackedRow({ shipment, rights, busy, act, beside, reload, openData, reissue, mergeInto, confirm }: {
  shipment: DispatchShipment; rights: CardRights; busy: string; act: Act; beside: Beside; reload: () => Promise<void> | void; openData: () => void; reissue: () => void;
  mergeInto: DispatchShipment[]; confirm: ReturnType<typeof useConfirm>[0];
}) {
  const canPrintDocs = useCanPrint();
  const dnGaps = ACTIVE.includes(shipment.status) ? shipment.missing_data ?? [] : [];
  const printed = (document: "pl" | "dn" | "labels") => async () => { await printShipment(shipment.id, document); return []; };
  const picked = shipment.lines.filter((line) => num(line.picked) > 0);
  const kbs = [...new Set(picked.map((line) => line.item_index))];
  const pieces = round2(picked.reduce((sum, line) => sum + num(line.picked), 0));
  const places = shipment.places || shipment.boxes.length;
  const manager = shipment.missing_data;
  const trackMissing = gapCodes(shipment).includes("track_number");
  const title = shipmentTitle(shipment);
  const canShip = rights.canWarehouse && picked.length > 0 && ["Собрана", "Упакована"].includes(shipment.status);
  const canReturn = (rights.canWarehouse && ["Новая", "Собрана"].includes(shipment.status) && picked.length > 0) || rights.canManage;
  const saveTrack = async (track: string) => {
    if (canonicalTrack(track) === null) throw new Error(TRACK_PROBLEM);  // опечатка — под полем, запроса не было
    const refused = await beside("track", shipment, async () => {
      let said: string[] = [];
      try { await saveShipment(shipment, { track_number: track }, {}, (words) => { said = words; }); }
      catch (reason) { throw new Error(failureText((reason as { cause?: unknown }).cause ?? reason, "Не удалось сохранить трек-номер")); }
      return said;
    });
    if (refused) throw new Error(refused);  // и под полем: набранное в нём цело
    await reload();
  };
  const ship = async () => {
    if (!await confirm({ title: `Отгрузить ${title}?`, text: `Позиций: ${picked.length}, штук: ${formatNumber(pieces)}. Откатить отгрузку может только руководитель.`, action: `Отгрузить ${formatNumber(pieces)} шт` })) return;
    void act("ship", shipment, () => shippingApi.action(shipment.id, "ship", shipment.version), `Отгружено: ${title}`);
  };
  const giveBack = async () => {
    if (rights.canWarehouse && ["Новая", "Собрана"].includes(shipment.status)) {
      if (!await confirm({ title: `Вернуть набранное по ${title} на склад?`, action: "Вернуть на склад" })) return;
      void act("unpick", shipment, async () => {
        let version = shipment.version;
        for (const line of picked) version = (await shippingApi.unpick(shipment.id, version, line.id)).shipment.version;
      }, `Возвращено на склад: ${title}`);
    } else if (await confirm({ title: `Отменить заявку ${title}?`, text: "Набранное вернётся на склад.", action: "Вернуть и отменить", danger: true })) {
      void act("cancel", shipment, () => shippingApi.action(shipment.id, "cancel", shipment.version), `Возвращено на склад: ${title}`);
    }
  };
  const merge = async (into: DispatchShipment) => {
    const other = docName(into);
    if (!await confirm({ title: `Объединить ${title} с ${other}?`, action: "Объединить",
      text: `Всё из ${title} (КБ, ГРН, места) перейдёт в ${other}, ${title} будет отменена. PL/DN и этикетки ${other} нужно будет перепечатать.` })) return;
    void act("merge", shipment, () => shippingApi.merge(shipment.id, shipment.version, into.id, into.version),
      (answer) => ({ done: `Объединено в ${other}.`, said: ["Перепечатайте PL, DN и этикетки коробов", ...serverWords(answer)], docs: aboutOf(into) }));
  };
  const actions = [
    ...(rights.canEdit && picked.length > 0 ? [{ label: shipment.pl_number ? "Перевыпустить PL/DN" : "Сформировать PL/DN", run: reissue }] : []),
    ...(rights.canEdit ? mergeInto.map((into) => ({ label: `Объединить с ${docName(into)}`, run: () => void merge(into) })) : []),
    ...(canReturn ? [{ label: "Вернуть на склад", run: () => void giveBack() }] : []),
  ].map((item) => ({ ...item, disabled: Boolean(busy) }));
  return <tr>
    <td data-label="PL"><button type="button" className="link-button pw-pl" aria-label={`Открыть ${title}`} onClick={openData}>{shipment.pl_number || "без PL"}</button></td>
    <td data-label="DN">{shipment.dn_number || <span className="muted">—</span>}</td>
    <td data-label="КБ">{kbs.join(", ") || "—"}</td>
    <td className="num" data-label="Кол-во">{formatNumber(pieces)} шт</td>
    <td className="num" data-label="Мест">{places || "—"}</td>
    <td data-label="Не хватает" className="pack-gaps"><span className="pw-cell">
      {!manager.length && !trackMissing && <StatusChip tone="success">всё есть</StatusChip>}
      {manager.length > 0 && <StatusChip tone="warning" title={`Не хватает: ${manager.join(", ")}`}>менеджер: {manager.join(", ")}</StatusChip>}
      {trackMissing && <StatusChip tone="warning">трек-номер</StatusChip>}
      {trackMissing && readyForTrack(shipment) && (rights.canWarehouse || rights.canEdit)
        && <GapCell label={`Трек-номер ${title}`} value="" empty="вписать" dash={DASH} onSave={saveTrack} />}
    </span></td>
    <td data-label="Печать" className="pack-print"><span className="pack-acts">
      {canPrintDocs && shipment.pl_number && <button type="button" className="secondary small" onClick={() => void beside("print-pl", shipment, printed("pl"))}>PL</button>}
      {canPrintDocs && shipment.dn_number && <button type="button" className="secondary small" disabled={dnGaps.length > 0}
        title={dnGaps.length ? `DN печатается, когда внесены данные. Не хватает: ${dnGaps.join(", ")}` : undefined} onClick={() => void beside("print-dn", shipment, printed("dn"))}>DN</button>}
      {shipment.pl_number && <button type="button" className="secondary small" onClick={() => void beside("print-labels", shipment, printed("labels"))}>Этикетки коробов</button>}
    </span></td>
    <td className="pack-ship"><span className="pack-acts">
      {canShip && <button type="button" className="primary small" disabled={Boolean(busy) || !readyToShip(shipment)}
        title={readyToShip(shipment) ? undefined : `Отгрузить можно, когда есть всё. Не хватает: ${shipment.missing_ship.join(", ") || "данных"}`} onClick={() => void ship()}>Отгрузить</button>}
      {/* Список поверх окна: внутри таблицы его обрезала бы её прокрутка. */}
      {actions.length > 0 && <RowActionMenu label={`Действия ${title}`} caption="⋯ ▾" buttonClass="secondary small" items={actions} />}
    </span></td>
  </tr>;
}
