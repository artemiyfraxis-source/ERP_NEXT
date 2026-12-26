import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, DELIVERY_FIELDS, failureText, shippingApi, type DeliveryValues, type ItemAddressee, type Shipment } from "./api";
import { termsText } from "./carriers";
import { blankDelivery, commonRecords, useDirectory, usualDelivery, withRecords, type RecordIds } from "./CustomerPicker";
import { DeliveryFields, deliveryProblems, problemSummary, type DeliveryDraft } from "./deliveryFields";
import { actShares } from "./dispatchPositionRows";
import { canPack, kbKey, num, ofProject, packAllowed, packable, permittedPack, round2 } from "./intakeStages";
import { PageWindow } from "./PageWindow";
import { compareShipments } from "./shipmentOrder";
import { deliveryGroups, intakeApi, type DispatchShipment, type IntakeRow } from "./productionIntakeApi";
import { Banners, BoxesEditor, readyForTrack, readyToShip, useMutate, useShipmentPrint, type CardRights, type Mutate } from "./ShipmentCard";
import { DASH, filledText, gapCodes } from "./ShipmentData";
import { ShipmentDataWindow } from "./ShipmentData";
import { GapCell } from "./ShipmentDataTable";
import { saveShipment } from "./shipmentSaves";
import { shipmentTitle } from "./shipmentTitle";
import { StatusChip } from "./StatusChip";
import { formatNumber, plural } from "./format";
import { checkQuantity, isQuantityError } from "./shipQuantity";
import { BeyondOrderWindow, beyondOrder, type BeyondOrder } from "./BeyondOrderWindow";
import { kbCompact } from "./intakeBoard";
import { PackingPermissionWindow } from "./PackingPermissionWindow";
import { useConfirm } from "./useConfirm";

/* Окно «Упаковка» (владелец 02.12.2026): четыре шага сверху вниз — что упаковать, короба, данные отправки, упаковано и ждёт
   отгрузки. Одна кнопка «Упаковать»: отправка → короба → данные отправки → PL → DN. «—» в данных значит «данных нет,
   отправляем без них» и считается внесённым; менеджер может дописать позже. */

type DataKey = "receiver" | "contact" | "phone" | "shipping_point" | "terms" | "carrier" | "upd_type";
interface BoxDraft { kind: string; dims: string; net: string; gross: string; seal: string; q: Record<string, string> }
const blankBox = (): BoxDraft => ({ kind: "Короб", dims: "", net: "", gross: "", seal: "", q: {} });
const WEIGHT = /^\d+([.,]\d+)?$/;
const fmt = (value: number) => String(round2(value)).replace(".", ",");
const placesText = (count: number) => `${count} ${plural(count, ["место", "места", "мест"])}`;

const OPEN = ["Новая", "Собрана", "Упакована"];
const cmp = (value: unknown) => String(value ?? "").split(/\s+/).filter(Boolean).join(" ").toLowerCase();
/** Как `delivery_conflicts` сервера (владелец 03.12.2026): поле расходится, только когда внесено с обеих сторон и
 *  по-разному (регистр и лишние пробелы не важны); пустое с одной стороны — не расхождение. */
export function deliveryConflicts(a: object, b: object, keys: readonly string[] = DELIVERY_FIELDS): string[] {
  const left = a as Record<string, unknown>, right = b as Record<string, unknown>;
  return keys.filter((key) => cmp(left[key]) && cmp(right[key]) && cmp(left[key]) !== cmp(right[key]));
}
const projectsOf = (shipment: DispatchShipment) => [...new Set(shipment.lines.map((line) => line.project.trim().toUpperCase()))].sort().join("|");
const docName = (shipment: DispatchShipment) => shipment.pl_number || shipmentTitle(shipment);
/** «PL503К.7-1 · упакована · КБ2» — строка выбора «Куда упаковать». */
export function shipmentOption(shipment: DispatchShipment): string {
  const taken = shipment.lines.filter((line) => num(line.picked) > 0);
  const kbs = [...new Set((taken.length ? taken : shipment.lines).map((line) => line.item_index))];
  return [docName(shipment), shipment.status.toLowerCase(), kbs.join(", ")].filter(Boolean).join(" · ");
}
type BoxBody = { kind: string; dims: string; net: string; gross: string; seal: string; items: Array<{ item_index: string; quantity: string }> };
const boxBodyOf = (box: Shipment["boxes"][number]): BoxBody => ({ kind: box.kind, dims: box.dims, net: box.net, gross: box.gross, seal: box.seal,
  items: box.items.map((item) => ({ item_index: item.item_index, quantity: String(item.quantity) })) });

/** Поровну: целые штуки — остаток по одной в первые места; дробные — по сотым. */
function distribute(boxes: BoxDraft[], totals: Array<{ index: string; qty: number }>): BoxDraft[] {
  const count = boxes.length;
  return boxes.map((box, at) => ({ ...box, q: Object.fromEntries(totals.map(({ index, qty }) => {
    const unit = Number.isInteger(qty) ? 1 : 0.01;
    const steps = Math.round(qty / unit);
    const share = Math.floor(steps / count) + (at < steps % count ? 1 : 0);
    return [index, fmt(share * unit)];
  })) }));
}

export function PackWindow({ project, rows, shipments, rights, reload, close, onPrintLabel }: {
  project: string; rows: IntakeRow[]; shipments: DispatchShipment[]; rights: CardRights;
  reload: () => Promise<void> | void; close: () => void;
  /** ГРН в таблице — ссылка на печать этикетки; без неё — просто текст. */
  onPrintLabel?: (grn: string) => void;
}) {
  const { busy, error, notice, mutate } = useMutate(reload);
  // Новая попытка упаковки убирает зелёное «Упаковано…» прошлой, даже если её отказал сам экран, а не сервер.
  const [dismissed, setDismissed] = useState("");
  const [dataFor, setDataFor] = useState<string | null>(null);
  const candidates = rows.filter((row) => packable(row) > 0 && row.good_id);
  const open = shipments.filter((shipment) => ["Новая", "Собрана", "Упакована"].includes(shipment.status)).sort(compareShipments);
  const dataShipment = shipments.find((shipment) => shipment.id === dataFor) ?? null;
  // Набранное в форме упаковки: Esc и × спрашивают, прежде чем его выбросить.
  const [dirty, setDirty] = useState(false);
  // Паковать нечего — считает форма (она знает про начатую упаковку); окно только прячет подсказку и нумерует шаги.
  const [nothing, setNothing] = useState(false);
  // Отправка заведена, а шаги не закончены: форма с «Повторить» остаётся, даже если упаковывать больше нечего.
  const [started, setStarted] = useState(false);
  // Слова сервера об упаковке («перепечатайте PL, DN…»): просьба что-то сделать, поэтому отдельно от зелёного «Упаковано…».
  // Стоят до следующей упаковки — и при сбое шага, и после «Не повторять» (форма может уже закрыться).
  const [said, setSaid] = useState<string[]>([]);

  return <PageWindow label={`Упаковка ${project}`} close={close} size="table" dirty={dirty}>
    <section className="panel intake-window intake-pack">
      <header className="page-head"><div><h2>Упаковка · {project}</h2>
        {!nothing && <p className="muted pw-sub">Отметьте КБ → разложите по коробам → проверьте данные отправки → «Упаковать». PL, DN и этикетки коробов сформируются сами.</p>}</div>
        <button type="button" className="win-x" data-window-close="" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={close}>×</button></header>
      <Banners error={error} notice={notice === dismissed ? "" : notice} />
      {said.length > 0 && <div className="warning-inline" role="status">{said.map((text) => <div key={text}>{text}</div>)}</div>}
      {dataShipment && <ShipmentDataWindow key={dataShipment.id} shipment={dataShipment} canEdit={rights.canManage || rights.canWarehouse} close={() => setDataFor(null)} onSaved={reload} />}
      {candidates.length > 0 || started
        ? <PackForm project={project} candidates={candidates} shipments={shipments} rights={rights} busy={busy} mutate={mutate} reload={reload} onPrintLabel={onPrintLabel} onAttempt={() => setDismissed(notice)} onDirty={setDirty} onNothing={setNothing} onStarted={setStarted} onSaid={setSaid} />
        : <div className="empty">Принятого и не упакованного по проекту нет.</div>}
      {open.length > 0 && <PackedTable no={nothing ? 2 : 4} shipments={open} rights={rights} busy={busy} mutate={mutate} reload={reload} openData={setDataFor} />}
    </section>
  </PageWindow>;
}

function Step({ no, title, children }: { no: number; title: string; children?: React.ReactNode }) {
  return <h3 className="pw-step"><span className="pw-no">{no}</span>{title}{children}</h3>;
}

type PackStep = "Короба" | "Данные отправки" | "PL" | "DN";
/** Доставка, с которой нажали «Упаковать»: что дали КБ или отправка, чьи записи справочника, что подставлено от заказчика. */
interface Collected { given: Partial<DeliveryValues> | undefined; stored: RecordIds; usual: Partial<DeliveryDraft> }

function PackForm({ project, candidates, shipments, rights, busy, mutate, reload, onPrintLabel, onAttempt, onDirty, onNothing, onStarted, onSaid }: {
  project: string; candidates: IntakeRow[]; shipments: DispatchShipment[]; rights: CardRights; busy: string; mutate: Mutate;
  reload: () => Promise<void> | void; onPrintLabel?: (grn: string) => void; onAttempt: () => void; onDirty: (dirty: boolean) => void; onNothing: (nothing: boolean) => void;
  onStarted: (started: boolean) => void; onSaid: (said: string[]) => void;
}) {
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
  const [choice, setChoice] = useState<string | null>(null);
  // Ключ повтора живёт до успеха: повтор после обрыва связи вернёт уже заведённую отправку, а не заведёт вторую.
  const packKey = useRef(crypto.randomUUID());
  const packSignature = useRef("");
  const [pending, setPending] = useState<{ shipment: Shipment; step: PackStep; boxBody: unknown[]; docs: boolean; data: Collected } | null>(null);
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

  const chosen = candidates.filter((row) => canPack(row) && marked[kbKey(row)] && num(qty[kbKey(row)]) > 0);
  const totals = chosen.map((row) => ({ index: row.item_index, qty: num(qty[kbKey(row)]) }));
  const total = round2(totals.reduce((sum, item) => sum + item.qty, 0));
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

  // Короба: пока человек не трогал раскладку, это один короб со всем отмеченным.
  const boxes: BoxDraft[] = boxesDraft ?? [{ ...blankBox(), q: Object.fromEntries(totals.map((item) => [item.index, fmt(item.qty)])) }];
  const edit = (next: BoxDraft[]) => setBoxesDraft(next);
  const change = (at: number, patch: Partial<BoxDraft>) => edit(boxes.map((box, position) => position === at ? { ...box, ...patch } : box));
  const laid = totals.map((item) => ({ ...item, got: round2(boxes.reduce((sum, box) => sum + num(box.q[item.index]), 0)) }));
  const emptyBoxes = boxes.flatMap((box, at) => totals.every((item) => !(num(box.q[item.index]) > 0)) ? [at + 1] : []);
  const layoutOk = chosen.length > 0 && laid.every((item) => Math.abs(item.got - item.qty) < 0.005) && emptyBoxes.length === 0;
  const badWeight = boxes.findIndex((box) => (box.net.trim() && !WEIGHT.test(box.net.trim())) || (box.gross.trim() && !WEIGHT.test(box.gross.trim())));
  const gross = round2(boxes.reduce((sum, box) => sum + num(box.gross), 0));
  const previous = useMemo(() => shipments.filter((shipment) => shipment.boxes.length > 0 && ofProject(shipment, project)).sort(compareShipments)[0], [shipments, project]);

  // Куда упаковать (владелец 03.12.2026: «одним лотом отправляем»): открытые отправки проекта, чья доставка не
  // расходится с доставкой КБ; по умолчанию — самая свежая из них.
  const kbDelivery = (chosenGroups[0] ?? groups[0])?.delivery;
  const targets = shipments.filter((shipment) => OPEN.includes(shipment.status) && ofProject(shipment, project)
    && deliveryConflicts(shipment, kbDelivery ?? {}).length === 0)
    .sort((a, b) => (a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : 0));
  const target = choice === "new" ? null : targets.find((shipment) => shipment.id === choice) ?? targets[0] ?? null;
  const targetPlaces = target ? target.boxes.length || (target.lines.some((line) => num(line.picked) > 0) ? 1 : 0) : 0;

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
  const typed = Object.values(qty).some((text) => text.trim()) || boxesDraft !== null || Object.keys(records).length > 0 || Object.keys(edits).length > 0;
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
    edit(distribute(previous.boxes.map((box) => ({ ...blankBox(), kind: box.kind, dims: box.dims, net: box.net, gross: box.gross })), totals));
  };

  /** Цепочка после создания отправки. Сбой не сбрасывает форму: короба и данные остаются, шаг можно повторить.
   *  `docs` — выдать недостающие PL/DN; в существующую отправку — нет: сервер перевыпустил только то, что у неё было. */
  const finish = async (created: Shipment, from: PackStep, boxBody: unknown[], draft: Record<string, string | undefined>, chosenRecords: RecordIds, docs = true): Promise<Shipment> => {
    let shipment = created;
    let step: PackStep = from;
    try {
      if (step === "Короба") {
        shipment = (await shippingApi.boxes(shipment.id, { version: shipment.version, tk_note: "", boxes: boxBody as never })).shipment;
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
      onSaid(headWarnings.current);
      throw new Error(`Шаг «${step}» не выполнен: ${failureText(cause, "ошибка")}. Отправка ${shipmentTitle(shipment)} уже создана — нажмите «Повторить: ${step}» или продолжите в блоке «Упаковано, ждёт отгрузки».`);
    }
    packKey.current = crypto.randomUUID(); packSignature.current = "";
    setPending(null); onStarted(false); onSaid(headWarnings.current);
    setMarked({}); setQty({}); setBoxesDraft(null); setEdits({}); directory.reset();
    return shipment;
  };
  /** Собранное для отправки. Повтор шага шлёт то же самое; другим оно станет, только если человек сам поправил форму или
   *  сервер отказал в записи справочника. */
  const typedData = () => {
    const { address_id: _address, contact_id: _contact, ...draft } = withRecords(Object.fromEntries(Object.entries({ ...usual, ...edits }).filter(([, text]) => text !== undefined)), records);
    return draft as Record<string, string | undefined>;
  };
  const retry = () => {
    if (!pending) return;
    const latest = shipments.find((item) => item.id === pending.shipment.id);
    const base = latest && latest.version > pending.shipment.version ? latest as Shipment : pending.shipment;
    void mutate(`pack:${project}`, async () => ({ shipment: await finish(base, pending.step, pending.boxBody, typedData(), records, pending.docs) }),
      (outcome) => `Упаковано: ${[project, (outcome as { shipment: Shipment }).shipment.pl_number].filter(Boolean).join(" · ")}`);
  };

  const [beyond, setBeyond] = useState<BeyondOrder | null>(null);
  const pack = (confirmBeyond = false) => {
    setProblem(""); onAttempt();
    // Те же правила количества, что в остальных окнах: число, больше нуля, штуки — только целые.
    for (const row of candidates) {
      if (!(canPack(row) && qty[kbKey(row)]?.trim())) continue;
      const checked = checkQuantity(qty[kbKey(row)], { unit: row.unit });
      if (isQuantityError(checked)) { setProblem(`${row.item_index}: ${checked.error}`); return; }
    }
    if (!chosen.length) { setProblem("Отметьте КБ и укажите количество"); return; }
    if (chosenGroups.length > 1) { setProblem("У выбранных КБ разные данные доставки. Упакуйте каждую группу отдельной отправкой; введённые количества сохранены."); return; }
    const over = chosen.find((row) => num(qty[kbKey(row)]) > permittedPack(row));
    if (over) { setProblem(`${over.item_index}: можно упаковать не больше ${formatNumber(permittedPack(over))}`); return; }
    if (!layoutOk) { setProblem("Разложите всё упакованное по коробам: у каждой КБ сумма по местам должна совпасть, пустых мест быть не должно."); return; }
    if (badWeight >= 0) { setProblem(`Место ${badWeight + 1}: вес — число в кг, например 12,5`); return; }
    const summary = records.contact_id ? "" : problemSummary(deliveryProblems({ phone: value("phone") }, { phone: String(base.phone ?? "") }));
    if (summary) { setProblem(summary); return; }
    const lines = chosen.map((row) => ({ good_id: String(row.good_id), version: row.good_version ?? 0, quantity: String(qty[kbKey(row)]).replace(",", ".") }));
    const boxBody = boxes.map((box) => ({ kind: box.kind, dims: box.dims.trim(), net: box.net.trim(), gross: box.gross.trim(), seal: box.seal.trim(),
      items: totals.map((item) => ({ item_index: item.index, quantity: String(num(box.q[item.index])) })).filter((item) => num(item.quantity) > 0) }));
    headWarnings.current = []; onSaid([]);
    const draft = typedData();
    // Ключ повтора привязан к телу запроса: тот же набор КБ и количеств — тот же ключ (повтор), иной — новый (иначе 409).
    const signature = JSON.stringify([project, addresseeVersion ?? 0, lines, target?.id ?? "", target?.version ?? 0, confirmBeyond]);
    if (packSignature.current !== signature) { packKey.current = crypto.randomUUID(); packSignature.current = signature; }
    const into = target ? { shipment_id: target.id, shipment_version: target.version } : {};
    const typedBoxes = boxesDraft !== null;
    void mutate(`pack:${project}`, async () => {
      let shipment: Shipment;
      try {
        // The server resolves all selected KBs and freezes the destination for this consignment.
        const result = await shippingApi.projectShip({ project, addressee_version: addresseeVersion ?? 0, lines, ship: false, ...into, ...(confirmBeyond ? { confirm_beyond_order: true } : {}) }, packKey.current);
        shipment = result.shipment; onStarted(true);
        say([...(result.reissued ? ["Состав PL/DN изменился — перепечатайте PL, DN и этикетки коробов"] : []), ...(result.warning ? [result.warning] : [])]);
      } catch (reason) {
        // Сверх остатка заказа — не отказ: окно спрашивает, подтверждение повторяет упаковку.
        const info = beyondOrder(reason);
        if (info) { setBeyond(info); return { beyond: info }; }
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
      if (!target) return { shipment: await finish(shipment, "Короба", boxBody, draft, records) };
      // В существующую: сервер положил добавленное новым местом в конец; своя раскладка — прежние места + набранные здесь.
      const placed = [...shipment.boxes.slice(0, -1).map(boxBodyOf), ...boxBody];
      return { shipment: await finish(shipment, typedBoxes ? "Короба" : "Данные отправки", placed, draft, records, false), into: true };
    }, (outcome) => {
      if ((outcome as { beyond?: BeyondOrder }).beyond) return { warning: "" };
      const { shipment, into: added } = outcome as { shipment: Shipment; into?: boolean };
      if (!added) return `Упаковано: ${[project, shipment.pl_number].filter(Boolean).join(" · ")}`;
      return `Добавлено в ${shipment.pl_number || shipmentTitle(shipment)}: ${totals.map((item) => item.index).join(", ")} · ${formatNumber(total)} шт`;
    });
  };

  return <>
    {beyond && <BeyondOrderWindow info={beyond} busy={Boolean(busy)} back={() => setBeyond(null)} confirm={() => { setBeyond(null); pack(true); }} />}
    {groups.length > 1 && <div className="item-delivery-groups" aria-label="Группы доставки">
      {groups.map((group, index) => <div key={index}>
        <strong>{`Доставка ${index + 1} · `}{group.items.join(", ")}</strong>
        <span>{[group.delivery.receiver, group.delivery.contact, group.delivery.phone, group.delivery.shipping_point,
          termsText(group.delivery.terms), group.delivery.carrier, group.delivery.upd_type].filter(Boolean).join(" · ") || "Не задана"}</span>
      </div>)}
    </div>}
    <Step no={1} title="Что упаковать" />
    <div className="table-scroll"><table className="pw-table intake-pack-table">
      <thead><tr><th aria-label="Отметка" /><th>КБ</th><th className="grow">Наименование</th><th>ГРН</th><th className="num">Заказано</th><th className="num">Уже упаковано</th><th className="num">На складе</th><th className="num">Упаковать</th><th>Статус</th></tr></thead>
      <tbody>{candidates.map((row) => {
        const key = kbKey(row);
        const allowed = canPack(row) && canEdit;
        const typed = qty[key] ?? "";
        const amount = num(typed);
        const limit = permittedPack(row);
        const checked = typed.trim() === "" ? null : checkQuantity(typed, { unit: row.unit });
        const reason = checked === null ? "" : isQuantityError(checked) ? checked.error : amount > limit ? `Можно не больше ${formatNumber(limit)}` : "";
        const invalid = reason !== "";
        // Только партии, что ещё лежат на складе ГП (из них «На складе»); упакованные раньше сюда не попадают.
        const grns = [...new Set(actShares(row, shipments).map((share) => share.grn).filter(Boolean))];
        return <tr key={key} className={allowed ? undefined : "pw-off"}>
          <td><input type="checkbox" aria-label={`Упаковать ${row.item_index}`} disabled={!allowed} checked={allowed && Boolean(marked[key])} onChange={(event) => setMarked({ ...marked, [key]: event.target.checked })} /></td>
          <td><strong>{row.project !== project ? `${row.project} · ` : ""}{row.item_index}</strong></td>
          <td className="grow">{row.name}</td>
          <td>{grns.length ? grns.map((grn, at) => <span key={grn}>{at > 0 && ", "}{onPrintLabel
            ? <button type="button" className="pw-grn" title="Печать этикетки ГРН" onClick={() => onPrintLabel(grn)}>{grn}</button> : grn}</span>) : <span className="muted">—</span>}</td>
          <td className="num">{row.needed} {row.unit}</td>
          <td className="num">{formatNumber(num(row.packed))}</td>
          <td className="num">{formatNumber(packable(row))}</td>
          <td className="num">{allowed
            ? <span className="intake-pack-cell">
              <input className={invalid ? "ship-qty invalid" : "ship-qty"} aria-label={`Сколько упаковать ${row.item_index}`} aria-invalid={invalid} aria-describedby={`pack-hint-${key}`} type="text" inputMode="decimal" data-max={limit} value={typed}
                placeholder={`до ${limit}`}
                onChange={(event) => { setQty({ ...qty, [key]: event.target.value }); setMarked({ ...marked, [key]: num(event.target.value) > 0 }); }} />
              <small className={invalid ? "tone-danger" : "muted"} id={`pack-hint-${key}`}>{invalid ? reason : `можно ещё ${formatNumber(limit)}`}</small>
            </span> : <span className="muted">—</span>}</td>
          <td>{canPack(row) ? <StatusChip tone="success">можно упаковать</StatusChip>
            : <StatusChip tone="warning" title="Упаковать можно после решения менеджера «упаковывать»">{packAllowed(row) ? "нечего упаковывать" : "ждёт разрешения менеджера"}</StatusChip>}</td>
        </tr>;
      })}</tbody>
    </table></div>

    {nothing && <div className="pw-nothing">
      <span className="tone-warn" role="status">Упаковать сейчас нечего: {[
        waiting.length ? `${kbCompact(waiting)} — нет разрешения менеджера` : "",
        used.length ? `${kbCompact(used)} — разрешённое уже упаковано` : "",
      ].filter(Boolean).join("; ")}.</span>
      {canEdit && <button type="button" className="primary" onClick={() => setPermit(true)}>Разрешить упаковку…</button>}
    </div>}
    {permit && <PackingPermissionWindow project={project} items={candidates.filter((row) => !canPack(row)).map((row) => row.item_index)} editable={canEdit} replace close={() => setPermit(false)} saved={async () => { await reload(); }} />}

    {canEdit && !nothing && <>
      <Step no={2} title="Короба">{target && targetPlaces > 0
        && <span className="pw-hint">{`— в ${docName(target)} уже ${placesText(targetPlaces)}, новые добавятся следом`}</span>}</Step>
      <div className="table-scroll"><table className="pw-table">
        <thead><tr><th>Место</th><th>Вид упаковки</th><th>Габариты ШхДхВ, см</th><th className="num">Нетто, кг</th><th className="num">Брутто, кг</th><th>Пломба №</th>
          {totals.map((item) => <th key={item.index} className="num">{item.index}, шт</th>)}<th /></tr></thead>
        <tbody>{boxes.map((box, at) => <tr key={at}>
          <td><strong>{at + 1}</strong></td>
          <td><select className="pw-t" aria-label={`Вид упаковки, место ${at + 1}`} value={box.kind} onChange={(event) => change(at, { kind: event.target.value })}>
            {["Короб", "Пакет"].map((kind) => <option key={kind} value={kind}>{kind}</option>)}
            {!["Короб", "Пакет"].includes(box.kind) && <option value={box.kind}>{box.kind}</option>}</select></td>
          <td><input className="pw-t pw-w" aria-label={`Габариты, место ${at + 1}`} placeholder="30х30х30" value={box.dims} onChange={(event) => change(at, { dims: event.target.value })} /></td>
          <td className="num"><input className="pw-t pw-s" aria-label={`Нетто, место ${at + 1}`} value={box.net} onChange={(event) => change(at, { net: event.target.value })} /></td>
          <td className="num"><input className="pw-t pw-s" aria-label={`Брутто, место ${at + 1}`} value={box.gross} onChange={(event) => change(at, { gross: event.target.value })} /></td>
          <td><input className="pw-t pw-w" aria-label={`Пломба, место ${at + 1}`} placeholder="—" value={box.seal} onChange={(event) => change(at, { seal: event.target.value })} /></td>
          {totals.map((item) => <td key={item.index} className="num"><input className="pw-t pw-s" aria-label={`${item.index} в месте ${at + 1}`} inputMode="decimal"
            value={box.q[item.index] ?? ""} onChange={(event) => change(at, { q: { ...box.q, [item.index]: event.target.value } })} /></td>)}
          <td><button type="button" className="secondary small" aria-label={`Убрать место ${at + 1}`} disabled={boxes.length < 2}
            onClick={() => edit(boxes.filter((_, position) => position !== at))}>Убрать</button></td>
        </tr>)}</tbody>
      </table></div>
      <div className="pw-subbar">
        <button type="button" className="secondary" onClick={() => edit([...boxes, blankBox()])}>+ Короб</button>
        {previous && <button type="button" className="secondary" onClick={useLast}>Как в прошлый раз ({previous.pl_number || shipmentTitle(previous)})</button>}
        <button type="button" className="secondary" disabled={!chosen.length} onClick={() => edit(distribute(boxes, totals))}>Разложить поровну</button>
        <span className="pw-grow" />
        {chosen.length > 0 && <span className={layoutOk ? "pw-sum-ok" : "tone-warn"} role="status">{layoutOk ? "✓ " : ""}Разложено: {laid.map((item) => `${item.index} ${fmt(item.got)} из ${fmt(item.qty)}`).join(" · ")}
          {emptyBoxes.length > 0 && ` · пустое место: ${emptyBoxes.join(", ")}`}</span>}
      </div>

      <Step no={3} title="Данные отправки"><span className="pw-hint">— заполните сейчас или отметьте «нет данных»; менеджер может дописать позже</span></Step>
      <DeliveryFields className="wide-grid" values={{ receiver: value("receiver"), contact: value("contact"), phone: value("phone"), shipping_point: value("shipping_point"),
        terms: value("terms"), carrier: value("carrier"), upd_type: value("upd_type") }} stored={{ phone: String(base.phone ?? "") }}
        disabled={!canEdit} showDash={canEdit} noUpd={noUpd} required={need} directory={directory}
        onChange={(patch) => { for (const [key, text] of Object.entries(patch)) set(key as DataKey, text); }} />

      <div className="pw-bar">
        <span className="pw-grow">{chosen.length
          ? <>{totals.map((item) => item.index).join(", ")} · {formatNumber(total)} шт · {placesText(boxes.length)}{gross > 0 ? ` · брутто ${fmt(gross)} кг` : ""}
            {noUpd && <> · <span className="tone-warn">без УПД</span></>}
            {open.length > 0 && <> · <span className="tone-warn">не внесено: {open.join(", ")}</span></>}</>
          : <span className="muted">Отметьте КБ и укажите, сколько упаковать</span>}</span>
        {targets.length > 0 && <label className="pw-into">Куда упаковать
          <select className="pw-t" aria-label="Куда упаковать" value={target?.id ?? "new"} disabled={Boolean(busy) || Boolean(pending)}
            onChange={(event) => setChoice(event.target.value)}>
            {targets.map((shipment) => <option key={shipment.id} value={shipment.id}>{shipmentOption(shipment)}</option>)}
            <option value="new">Новая отправка</option></select></label>}
        {problem && <span className="tone-danger" role="alert">{problem}</span>}
        {refreshFailed && <button type="button" className="secondary" onClick={() => setDeliveryReload((count) => count + 1)}>Повторить загрузку доставки</button>}
        {pending && <button type="button" className="secondary" disabled={Boolean(busy)} onClick={retry}>{`Повторить: ${pending.step}`}</button>}
        {pending && <button type="button" className="secondary" disabled={Boolean(busy)} onClick={() => { setPending(null); onStarted(false); }}>Не повторять</button>}
        <button type="button" className="primary" disabled={!chosen.length || !layoutOk || Boolean(busy) || addresseeVersion === null || Boolean(pending)} onClick={() => pack()}
          title={chosen.length && !layoutOk ? "Сначала разложите всё по коробам" : undefined}>
          {busy === `pack:${project}` ? "Упаковываем…" : target ? `Добавить в ${docName(target)} · ${formatNumber(total)} шт`
            : chosen.length ? `Упаковать ${formatNumber(total)} шт · ${placesText(boxes.length)}` : "Упаковать 0 шт"}</button>
      </div>
    </>}
  </>;
}

function PackedTable({ no, shipments, rights, busy, mutate, reload, openData }: {
  no: number; shipments: DispatchShipment[]; rights: CardRights; busy: string; mutate: Mutate; reload: () => Promise<void> | void; openData: (id: string) => void;
}) {
  const [layout, setLayout] = useState<string | null>(null);
  const [confirm, confirmWindow] = useConfirm();
  const layoutShipment = shipments.find((shipment) => shipment.id === layout) ?? null;
  return <>
    <Step no={no} title="Упаковано, ждёт отгрузки" />
    <div className="table-scroll"><table className="pw-table">
      <thead><tr><th>PL</th><th>DN</th><th>КБ</th><th className="num">Кол-во</th><th className="num">Мест</th><th>Не хватает</th><th>Печать</th><th /></tr></thead>
      <tbody>{shipments.map((shipment) => <PackedRow key={`${shipment.id}:${shipment.version}`} shipment={shipment} rights={rights} busy={busy} mutate={mutate} reload={reload}
        openData={() => openData(shipment.id)} reissue={() => setLayout(shipment.id)} mergeInto={mergeTargets(shipment, shipments)} confirm={confirm} />)}</tbody>
    </table></div>
    {confirmWindow}
    {layoutShipment && <BoxesEditor key={`${layoutShipment.id}:${layoutShipment.version}`} shipment={layoutShipment} busy={busy} mutate={mutate} onDone={() => setLayout(null)} />}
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

function PackedRow({ shipment, rights, busy, mutate, reload, openData, reissue, mergeInto, confirm }: {
  shipment: DispatchShipment; rights: CardRights; busy: string; mutate: Mutate; reload: () => Promise<void> | void; openData: () => void; reissue: () => void;
  mergeInto: DispatchShipment[]; confirm: ReturnType<typeof useConfirm>[0];
}) {
  const { print, printLabels, printError, canPrintDocs, dnGaps } = useShipmentPrint(shipment);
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
    try { await saveShipment(shipment, { track_number: track }); await reload(); }
    catch (reason) { throw new Error(failureText((reason as { cause?: unknown }).cause ?? reason, "Не удалось сохранить трек-номер")); }
  };
  const ship = async () => {
    if (!await confirm({ title: `Отгрузить ${title}?`, text: `Позиций: ${picked.length}, штук: ${formatNumber(pieces)}. Откатить отгрузку может только руководитель.`, action: `Отгрузить ${formatNumber(pieces)} шт` })) return;
    void mutate(`ship:${shipment.id}`, () => shippingApi.action(shipment.id, "ship", shipment.version), `Отгружено: ${title}`);
  };
  const giveBack = async () => {
    if (rights.canWarehouse && ["Новая", "Собрана"].includes(shipment.status)) {
      if (!await confirm({ title: `Вернуть набранное по ${title} на склад?`, action: "Вернуть на склад" })) return;
      void mutate(`unpick:${shipment.id}`, async () => {
        let version = shipment.version;
        for (const line of picked) version = (await shippingApi.unpick(shipment.id, version, line.id)).shipment.version;
      }, `Возвращено на склад: ${title}`);
    } else if (await confirm({ title: `Отменить заявку ${title}?`, text: "Набранное вернётся на склад.", action: "Вернуть и отменить", danger: true })) {
      void mutate(`cancel:${shipment.id}`, () => shippingApi.action(shipment.id, "cancel", shipment.version), `Возвращено на склад: ${title}`);
    }
  };
  const merge = async (into: DispatchShipment) => {
    const other = docName(into);
    if (!await confirm({ title: `Объединить ${title} с ${other}?`, action: "Объединить",
      text: `Всё из ${title} (КБ, ГРН, места) перейдёт в ${other}, ${title} будет отменена. PL/DN и этикетки ${other} нужно будет перепечатать.` })) return;
    void mutate(`merge:${shipment.id}`, () => shippingApi.merge(shipment.id, shipment.version, into.id, into.version),
      `Объединено в ${other}. Перепечатайте PL, DN и этикетки коробов.`);
  };
  return <tr className={printError ? "pw-err" : undefined}>
    <td><button type="button" className="link-button pw-pl" aria-label={`Данные отправки ${title}`} onClick={openData}>{shipment.pl_number || "без PL"}</button></td>
    <td>{shipment.dn_number || <span className="muted">—</span>}</td>
    <td>{kbs.join(", ") || "—"}</td>
    <td className="num">{formatNumber(pieces)} шт</td>
    <td className="num">{places || "—"}</td>
    <td className={manager.length || trackMissing ? "pw-need" : undefined}><span className="pw-cell">
      {!manager.length && !trackMissing && <StatusChip tone="success">всё есть</StatusChip>}
      {manager.length > 0 && <StatusChip tone="warning" title={`Не хватает: ${manager.join(", ")}`}>менеджер: {manager.join(", ")}</StatusChip>}
      {trackMissing && <StatusChip tone="warning">трек-номер</StatusChip>}
      {trackMissing && readyForTrack(shipment) && (rights.canWarehouse || rights.canEdit)
        && <GapCell label={`Трек-номер ${title}`} value="" empty="вписать" dash={DASH} onSave={saveTrack} />}
    </span>{printError && <span className="inline-field-error" role="alert">{printError}</span>}</td>
    <td><span className="pw-acts">
      {canPrintDocs && shipment.pl_number && <button type="button" className="secondary small" onClick={() => void print("pl")}>PL</button>}
      {canPrintDocs && shipment.dn_number && <button type="button" className="secondary small" disabled={dnGaps.length > 0}
        title={dnGaps.length ? `DN печатается, когда внесены данные. Не хватает: ${dnGaps.join(", ")}` : undefined} onClick={() => void print("dn")}>DN</button>}
      {shipment.pl_number && <button type="button" className="secondary small" onClick={() => void printLabels()}>Этикетки коробов</button>}
    </span></td>
    <td><span className="pw-acts">
      {canShip && <button type="button" className="primary small" disabled={Boolean(busy) || !readyToShip(shipment)}
        title={readyToShip(shipment) ? undefined : `Отгрузить можно, когда есть всё. Не хватает: ${shipment.missing_ship.join(", ") || "данных"}`} onClick={() => void ship()}>Отгрузить</button>}
      {(rights.canEdit || canReturn) && <details className="ship-menu"><summary className="secondary small" aria-label={`Действия ${title}`}>⋯</summary>
        <div className="ship-menu-list">
          {rights.canEdit && picked.length > 0 && <button type="button" className="secondary" disabled={Boolean(busy)} onClick={reissue}>{shipment.pl_number ? "Перевыпустить PL/DN" : "Сформировать PL/DN"}</button>}
          {rights.canEdit && mergeInto.map((into) => <button key={into.id} type="button" className="secondary" disabled={Boolean(busy)} onClick={() => void merge(into)}>{`Объединить с ${docName(into)}`}</button>)}
          {canReturn && <button type="button" className="secondary" disabled={Boolean(busy)} onClick={() => void giveBack()}>Вернуть на склад</button>}
        </div></details>}
    </span></td>
  </tr>;
}
