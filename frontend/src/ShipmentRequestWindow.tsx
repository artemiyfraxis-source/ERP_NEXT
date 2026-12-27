import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { nextPress } from "./actionOutcomes";
import { failureText, shippingApi, type FinishedGood, type Shipment, type StockLot } from "./api";
import { useDirectory, withRecords, type RecordIds } from "./CustomerPicker";
import { DELIVERY_ORDER, DeliveryFields, deliveryProblems, problemSummary, type DeliveryDraft } from "./deliveryFields";
import { parseDecimal } from "./decimalInput";
import { formatDayMonth, unitKey } from "./format";
import { PageWindow } from "./PageWindow";
import { BeyondOrderWindow, beyondOrder, type BeyondOrder } from "./BeyondOrderWindow";
import { Banners, useMutate } from "./ShipmentCard";
import { checkQuantity, isQuantityError } from "./shipQuantity";
import { updLabel } from "./ShipmentData";
import { shipmentStageLabel } from "./dispatchStage";
import { openSection } from "./navigation";
import { ServerSaid, serverWords, type Result } from "./ServerSaid";
import { shipmentTitle } from "./shipmentTitle";

/* «+ Заявка на отгрузку» (владелец 03.12.2026): один проект на заявку, КБ этого проекта, а то, чего не хватает на складе, —
   из запаса без заказа (тот же артикул). Штуки запаса входят в количество строки: строка = со склада КБ + из партий. */

const num = (value: string | number | null | undefined) => {
  const parsed = Number(String(value ?? "").replace(",", "."));
  return Number.isFinite(parsed) ? parsed : 0;
};
/** Набранное руками количество: «2,5» — два с половиной; не число — 0, а отказ показывает `rowProblem` под полем. */
const typed = (value: string | null | undefined) => parseDecimal(value) ?? 0;
const r6 = (value: number) => Math.round(value * 1e6) / 1e6;
const show = (value: number) => String(r6(value)).replace(".", ",");
const newKey = () => (typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `req-${Date.now()}-${Math.random().toString(36).slice(2)}`);
const wholeOnly = (unit: string | null | undefined) => unitKey(unit) === "шт";
const freeOf = (lot: StockLot) => num(lot.free ?? lot.quantity);
/** Артикул партий КБ: как `kb_lot_article` на сервере — артикул КД, а без него «проект КБ». */
const lotArticle = (good: FinishedGood) => good.article.trim() || `${good.project.trim()} ${good.item_index.trim()}`.trim();
/** «В отправках» с сервера (`in_shipments`); старый ответ без поля — 0, не пустота и не NaN. */
const inShipments = (good: FinishedGood) => show(num(good.in_shipments));
const pickKey = (goodId: string, lotId: string) => `${goodId}:${lotId}`;

const blank = { receiver: "", contact: "", phone: "", shipping_point: "", terms: "", carrier: "", upd_type: "", deadline: "" };
type Pick = { on?: boolean; qty?: string };

interface Taken { lot: StockLot; key: string; free: number; avail: number; qty: number; on: boolean; defaultQty: number; over: boolean; hint: string }
interface RowPlan {
  good: FinishedGood; qty: number; remaining: number; shortage: number; lots: Taken[]; taken: number; freeTotal: number; covered: number;
}

/** «614к.1 » и «614К.1» — один проект. */
const sameName = (value: string) => value.trim().toLowerCase();

/** Итог заявки: какая отправка завелась, на каком она этапе и что об этом сказал сервер. Прежний ответ без строк — без номера. */
function outcome(answer: unknown): Result & { shipment: Shipment | null } {
  const made = (answer as { shipment?: Partial<Shipment> } | undefined)?.shipment;
  const shipment = made?.lines?.length && made.status ? made as Shipment : null;
  return { done: shipment ? `Заявка создана: ${shipmentTitle(shipment)}, этап «${shipmentStageLabel(shipment)}»` : "Заявка на отгрузку создана", said: serverWords(answer), shipment };
}

export function ShipmentRequestWindow({ close, reload, onPrintLabel, initialProject = "", onDone }: {
  close: () => void; reload: () => Promise<void> | void; onPrintLabel?: (grn: string) => Promise<void> | void;
  /** Проект уже выбран — заявка открыта из карточки проекта. */
  initialProject?: string;
  /** Заявка создана: окно закрылось, итог показывает экран. Без этого (карточка проекта) итог остаётся в самом окне. */
  onDone?: (result: Result, shipment: Shipment | null, press: number) => void;
}) {
  const [goods, setGoods] = useState<FinishedGood[] | null>(null);
  const [goodsFailed, setGoodsFailed] = useState(false);
  const [project, setProject] = useState(initialProject);
  const [draft, setDraft] = useState(blank);
  const [quantities, setQuantities] = useState<Record<string, string>>({});
  const [lotsByGood, setLotsByGood] = useState<Record<string, StockLot[]>>({});
  const [picks, setPicks] = useState<Record<string, Pick>>({});
  const [noDocs, setNoDocs] = useState(false);
  const dirty = useRef(new Set<string>());
  const [lotsFailed, setLotsFailed] = useState(false);
  const [cardError, setCardError] = useState("");
  const [tried, setTried] = useState(false);
  const [edited, setEdited] = useState(false);
  // Карточка проекта: её записи справочника и телефон, каким он пришёл; null — ещё не ответила.
  const [card, setCard] = useState<RecordIds & { phone: string } | null>(null);
  const attempt = useRef<{ body: string; key: string } | null>(null);
  const { busy, error, notice, said, mutate, setError } = useMutate(reload);

  useEffect(() => {
    let live = true;
    shippingApi.goods().then((result) => { if (live) setGoods(result.goods ?? []); })
      .catch((reason) => { if (live) { setGoods([]); setGoodsFailed(true); setError(failureText(reason, "Не удалось загрузить готовую продукцию")); } });
    return () => { live = false; };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const list = goods ?? [];
  const open = useMemo(() => list.filter((good) => num(good.sent) < num(good.ordered)), [list]);
  const projects = useMemo(() => {
    const seen = new Map<string, string>();
    for (const good of open) if (!seen.has(good.project)) seen.set(good.project, good.customer);
    return [...seen.entries()].sort(([left], [right]) => left.localeCompare(right, "ru", { numeric: true }));
  }, [open]);
  const wanted = sameName(project);
  const chosen = projects.find(([name]) => sameName(name) === wanted)?.[0] ?? "";
  /** Почему КБ не показаны: номер ещё не набран, всё отгружено или такого проекта нет — слова разные. */
  const noRows = goodsFailed ? "Список проектов не загружен — закройте окно и откройте его заново."
    : !wanted || projects.some(([name]) => sameName(name).startsWith(wanted)) ? "Выберите проект — покажем его КБ."
      : list.some((good) => sameName(good.project) === wanted) ? `Проект ${project.trim()} отгружен полностью — заявка не нужна.`
        : `Проекта «${project.trim()}» нет среди неотгруженных.`;
  const rows = useMemo(() => open.filter((good) => good.project === chosen), [open, chosen]);
  const customer = list.find((good) => good.project === chosen && good.customer)?.customer ?? "";

  // Сменился проект — прежний ввод сбрасывается. До отрисовки (layout-эффект): обычный эффект шёл уже после появления строк
  // и стирал набранное в них в первый же миг, и Esc после этого закрывал окно без вопроса.
  useLayoutEffect(() => {
    setQuantities({}); setPicks({}); setLotsByGood({}); setLotsFailed(false); setCardError(""); setTried(false); setCard(null); setPlain(false);
    dirty.current = new Set();
    setDraft((current) => ({ ...blank, deadline: current.deadline }));
  }, [chosen]);

  // Способ и ТК заказчика подставляются, только если своей доставки нет и у КБ: вписанное в заявке её бы перекрыло.
  const [plain, setPlain] = useState(false);
  const directory = useDirectory({ project: chosen, name: customer, stored: card, prefill: card !== null && plain });

  // Выбрали проект — реквизиты доставки из его карточки (только поля, которые руками ещё не правили) и запас без заказа по артикулам КБ.
  useEffect(() => {
    if (!chosen) return;
    let live = true;
    shippingApi.addressees([chosen]).then((result) => {
      if (!live) return;
      const found = result.addressees?.find((item) => item.project === chosen) ?? result.addressees?.[0];
      const typed = (...keys: string[]) => keys.some((key) => dirty.current.has(key));
      setCard({ phone: found?.phone ?? "", address_id: typed("shipping_point") ? null : found?.address_id ?? null, contact_id: typed("contact", "phone") ? null : found?.contact_id ?? null });
      if (!found) return;
      const fromCard: Record<string, string> = {
        receiver: found.receiver ?? "", contact: found.contact ?? "", phone: found.phone ?? "", shipping_point: found.shipping_point ?? "",
        terms: found.terms ?? "", carrier: found.carrier ?? "", upd_type: found.upd_type === "ЭДО" || found.upd_type === "БУМАГА" ? found.upd_type : "",
      };
      setDraft((current) => {
        const next: Record<string, string> = { ...current };
        for (const [key, value] of Object.entries(fromCard)) if (!dirty.current.has(key)) next[key] = value;
        return next as typeof blank;
      });
    }).catch((reason) => { if (live) setCardError(failureText(reason, "Не удалось загрузить карточку доставки проекта")); });
    shippingApi.itemAddressees(chosen).then((result) => { if (live) setPlain((result.items ?? []).every((item) => !Object.keys(item.overrides ?? {}).length)); }).catch(() => undefined);  // не узнали — не подставляем
    const articles = [...new Set(rows.map(lotArticle))];
    void Promise.all(articles.map((article) => shippingApi.stockLots(article, true).then((lots) => [article, lots, true] as const, () => [article, [] as StockLot[], false] as const))).then((found) => {
      if (!live) return;
      const byArticle = new Map(found.map(([article, lots]) => [article, lots]));
      setLotsFailed(found.some(([, , ok]) => !ok));
      setLotsByGood(Object.fromEntries(rows.map((good) => [good.id, byArticle.get(lotArticle(good)) ?? []])));
    });
    return () => { live = false; };
  }, [chosen]); // eslint-disable-line react-hooks/exhaustive-deps

  const plans: RowPlan[] = useMemo(() => {
    const used = new Map<string, number>(); // сколько штук каждой партии уже взято строками выше
    return rows.map((good) => {
      const qty = r6(Math.max(0, typed(quantities[good.id])));
      const remaining = num(good.remaining);
      const shortage = qty > 0 ? r6(Math.max(0, qty - remaining)) : 0;
      const lots = lotsByGood[good.id] ?? [];
      let left = shortage;
      const taken: Taken[] = lots.map((lot) => {
        const key = pickKey(good.id, lot.id);
        const free = freeOf(lot);
        const avail = r6(Math.max(0, free - (used.get(lot.id) ?? 0)));
        const defaultQty = r6(Math.max(0, Math.min(avail, left)));
        const pick = picks[key] ?? {};
        const on = shortage > 0 && (pick.on ?? defaultQty > 0);
        const amount = on ? r6(typed(pick.qty ?? show(defaultQty).replace(",", "."))) : 0;
        left = r6(Math.max(0, left - amount));
        used.set(lot.id, r6((used.get(lot.id) ?? 0) + amount));
        const hint = !on ? "" : pick.qty?.trim() && parseDecimal(pick.qty) === null ? "введите число, например 12 или 12,5" : wholeOnly(lot.unit) && !Number.isInteger(amount) ? "штуки — только целым числом" : amount <= 0 ? "впишите количество или снимите галочку" : amount > avail ? `свободно только ${show(avail)}` : "";
        return { lot, key, free, avail, qty: amount, on, defaultQty, over: hint !== "", hint };
      });
      const sum = r6(taken.reduce((total, item) => total + item.qty, 0));
      return { good, qty, remaining, shortage, lots: taken, taken: sum, freeTotal: r6(lots.reduce((total, lot) => total + freeOf(lot), 0)), covered: r6(Math.min(qty, remaining) + Math.min(sum, shortage)) };
    });
  }, [rows, quantities, lotsByGood, picks]);

  const selected = plans.filter((plan) => plan.qty > 0);
  /** Отказ по строке КБ: введено, но не число / не больше 0 / не целые штуки — показывается под полем. */
  const rowProblem = (good: FinishedGood): string => {
    const text = quantities[good.id];
    if (text === undefined || text.trim() === "") return "";
    const checked = checkQuantity(text, { unit: good.unit });
    return isQuantityError(checked) ? checked.error : "";
  };
  const counted = selected.filter((plan) => !rowProblem(plan.good)).length;
  const invalid = rows.some((good) => rowProblem(good) !== "") || selected.some((plan) => plan.lots.some((item) => item.over) || plan.taken > plan.qty);
  const pickup = draft.terms === "САМОВЫВОЗ";
  // Заявка — новый документ: записи, которые она показывает, уходят ссылками, и пришедшие из карточки проекта тоже.
  const records = directory.shown(pickup);
  const body = () => {
    const out: Record<string, unknown> = { ...withRecords(draft, records), ...(pickup ? { carrier: "", shipping_point: "" } : {}), customer, no_docs: noDocs,
      lines: selected.map((plan) => ({ good_id: plan.good.id, quantity: show(plan.qty).replace(",", ".") })),
      stock_lots: selected.flatMap((plan) => plan.lots.filter((item) => item.qty > 0).map((item) => ({ lot_id: item.lot.id, good_id: plan.good.id, quantity: String(item.qty) }))) };
    for (const key of ["terms", "upd_type", "deadline"]) if (!out[key]) out[key] = null;
    return out;
  };
  const needCarrier = draft.terms === "ДОСТАВКА ТК" && !draft.carrier.trim();
  const [beyond, setBeyond] = useState<BeyondOrder | null>(null);
  const [made, setMade] = useState<ReturnType<typeof outcome> | null>(null);
  const submit = (confirmBeyond = false) => {
    if (needCarrier) { setTried(true); return; }
    const summary = records.contact_id ? "" : problemSummary(deliveryProblems({ phone: draft.phone }, { phone: card?.phone }));
    if (summary) { setError(summary); return; }
    const payload = { ...body(), ...(confirmBeyond ? { confirm_beyond_order: true } : {}) };
    const text = JSON.stringify(payload);
    // Ключ один на тело: повтор после обрыва — тот же ключ; правка или успех — новый.
    if (attempt.current?.body !== text) attempt.current = { body: text, key: newKey() };
    const { key } = attempt.current;
    // Сверх остатка заказа — не ошибка: окно спрашивает, «Отгрузить больше заказа» повторяет заявку с подтверждением.
    let answer: unknown;
    const press = nextPress();
    void mutate("shipment:new", async () => {
      try { return answer = await shippingApi.create(payload, key); }
      catch (reason) { const info = beyondOrder(reason); if (info) { setBeyond(info); return { beyond: info }; } directory.refused(reason); throw reason; }
    }, (result) => (result as { beyond?: BeyondOrder }).beyond ? { partial: "" } : "Заявка на отгрузку создана").then((saved) => {
      if (!saved) return;
      attempt.current = null;
      const result = outcome(answer);
      if (onDone) { close(); onDone({ done: result.done, said: result.said }, result.shipment, press); } else setMade(result);
    });
  };

  const summary = [
    ...selected.filter((plan) => !rowProblem(plan.good)).map((plan) => {
      const unit = plan.good.unit || "шт";
      const lots = plan.taken;
      const short = r6(plan.qty - plan.covered);
      if (short > 0 && lots > 0) return `${plan.good.item_index} ${show(plan.covered)} из ${show(plan.qty)} ${unit} (со склада без заказа; ${show(short)} ${unit} не хватает)`;
      if (short > 0) return `${plan.good.item_index} ${show(plan.qty)} ${unit} (на складе не хватает ${show(short)} ${unit})`;
      if (lots > 0) return `${plan.good.item_index} ${show(plan.qty)} ${unit} (из них ${show(lots)} со склада без заказа)`;
      return `${plan.good.item_index} ${show(plan.qty)} ${unit}`;
    }),
    ...(selected.length && draft.deadline ? [`срок ${formatDayMonth(draft.deadline)}`] : []),
    ...(selected.length && draft.carrier ? [draft.carrier] : []),
    ...(selected.length && draft.upd_type ? [updLabel(draft.upd_type)] : []),
  ].join(" · ");

  // Заявка набирает отправку со склада сразу, без разрешения упаковки по КБ: так и сказано, а не «упакует склад».
  const stockPill = noDocs ? "есть на складе — наберём без документов" : "есть на складе — наберём и выпустим PL и DN";
  const pill = (plan: RowPlan) => {
    if (plan.qty > 0 && plan.shortage === 0) return <span className="pill ok">{stockPill}</span>;
    if (plan.shortage > 0 && lotsFailed) return <span className="pill warn">не удалось проверить склад без заказа</span>;
    if (plan.shortage > 0 && plan.freeTotal > 0) return <span className="pill warn">{plan.remaining > 0 ? `на складе ${show(plan.remaining)}` : "на складе нет"} — ниже есть {show(plan.freeTotal)} без заказа, наберём {show(plan.covered)}{plan.qty > plan.covered && `, не хватает ${show(r6(plan.qty - plan.covered))}`}</span>;
    if (plan.shortage > 0 && plan.remaining > 0) return <span className="pill warn">на складе {show(plan.remaining)} — наберём {show(plan.remaining)}, не хватает {show(plan.shortage)}</span>;
    if (plan.shortage > 0) return <span className="pill warn">нет нигде</span>;
    return plan.remaining > 0 ? <span className="pill ok">{stockPill}</span> : <span className="pill wait">на складе нет</span>;  // где КБ сейчас, список готовой продукции не знает
  };
  const edit = (patch: Partial<DeliveryDraft>, prefilled = false) => {
    for (const key of Object.keys(patch)) dirty.current.add(key);
    // Способ и ТК заказчика форма подставляет сама — это не ввод: закрыть её можно без вопроса.
    if (!prefilled) setEdited(true);
    setDraft((current) => ({ ...current, ...patch }));
  };
  const withLots = plans.filter((plan) => plan.shortage > 0 && plan.lots.length > 0);

  // Что-то введено (другой проект, строки, ручная правка полей; выбранный при открытии проект и поля из его карточки — не ввод) — закрытие спрашивает, как «Календарь цеха» (#1296).
  const [asking, setAsking] = useState(false);
  const filled = project.trim() !== initialProject.trim() || selected.length > 0 || noDocs || edited;
  const leave = () => { if (filled) setAsking(true); else close(); };
  if (made) return <PageWindow label="Заявка на отгрузку" close={close} size="s"><section className="panel ship-request">
    <header className="page-head"><h2>Заявка на отгрузку</h2><button type="button" className="win-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={close}>×</button></header>
    <ServerSaid done={made.done} said={made.said} />
    {made.shipment && <div className="ship-actions"><span className="ship-actions-end">
      <button type="button" className="secondary" onClick={() => openSection("intake", { shipment: made.shipment!.id })}>Открыть отправку</button></span></div>}
  </section></PageWindow>;
  return <PageWindow label="Заявка на отгрузку" close={leave} size="table">
    <form className="panel ship-request" onSubmit={(event) => { event.preventDefault(); submit(); }}>
      <header className="page-head"><h2>Заявка на отгрузку</h2><button type="button" className="win-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={leave}>×</button></header>
      <p className="muted">Менеджер: что отгрузить, кому и к какому сроку. Склад увидит её на доске в «Принято» или «Упаковано». Разрешение упаковки по КБ для заявки не нужно: что есть на складе, набирается сразу.</p>
      <Banners error={error || cardError} notice={notice} said={said} />
      <div className="ship-form">
        <label className="ship-span2">Проект / заказчик
          <input list="ship-request-projects" value={project} placeholder="Номер проекта" autoComplete="off" onChange={(event) => setProject(event.target.value)} />
          <datalist id="ship-request-projects">{projects.map(([name, who]) => <option key={name} value={name}>{who}</option>)}</datalist>
        </label>
        <label>Срок отгрузки<input type="date" value={draft.deadline} onChange={(event) => setDraft({ ...draft, deadline: event.target.value })} /></label>
      </div>
      <DeliveryFields key={chosen} className="wide-grid" values={Object.fromEntries(DELIVERY_ORDER.map((key) => [key, draft[key]])) as DeliveryDraft} stored={{ phone: card?.phone }} directory={directory}
        unset="из карточки проекта" placeholders={{ phone: "из карточки проекта", shipping_point: "из карточки проекта" }} errors={tried && needCarrier ? { carrier: "выберите ТК" } : undefined} onChange={edit} />
      <h3 className="ship-req-title">Позиции заказа</h3>
      {!goods ? <div className="empty">Загрузка…</div> : !chosen ? <div className="empty" role="status">{noRows}</div> : <div className="table-scroll"><table className="ship-lines">
        <thead><tr><th>КБ</th><th>Наименование</th><th className="num">В заказе</th><th className="num">Уже отгружено</th><th className="num">В отправках</th><th className="num">На складе</th><th className="num">Отгрузить</th><th>Что будет</th></tr></thead>
        <tbody>{plans.map((plan) => <tr key={plan.good.id}>
          <td><strong>{plan.good.item_index}</strong></td><td className="ship-name">{plan.good.name}</td>
          <td className="num">{plan.good.ordered}</td><td className="num">{plan.good.sent}</td><td className="num">{inShipments(plan.good)}</td><td className="num">{plan.good.remaining}</td>
          <td className="num"><input className={rowProblem(plan.good) ? "ship-qty invalid" : "ship-qty"} aria-label={`Отгрузить ${plan.good.item_index}`} aria-invalid={rowProblem(plan.good) ? true : undefined} type="text" inputMode="decimal" autoComplete="off" value={quantities[plan.good.id] ?? ""}
            onChange={(event) => setQuantities({ ...quantities, [plan.good.id]: event.target.value })} />
            {rowProblem(plan.good) && <small className="tone-danger ship-row-error" role="alert">{rowProblem(plan.good)}</small>}</td>
          <td>{pill(plan)}</td></tr>)}</tbody>
      </table></div>}
      {withLots.map((plan) => <section key={plan.good.id} className="ship-req-lots" aria-label={`Запас без заказа для ${plan.good.item_index}`}>
        <h3 className="ship-req-title">Есть на складе без заказа <span className="muted">— то же изделие, что {plan.good.item_index}; можно взять в эту заявку</span></h3>
        <div className="table-scroll"><table className="ship-lines">
          <thead><tr><th></th><th>ГРН</th><th>Изделие</th><th>Откуда</th><th className="num">На складе</th><th className="num">Взять в {plan.good.item_index}</th></tr></thead>
          <tbody>{plan.lots.map((item) => <tr key={item.key}>
            <td><input type="checkbox" aria-label={`Взять ${item.lot.grn}`} checked={item.on} onChange={(event) => setPicks({ ...picks, [item.key]: { ...picks[item.key], on: event.target.checked } })} /></td>
            <td>{onPrintLabel ? <button type="button" className="grn-link" title="Печать этикетки" onClick={() => void onPrintLabel(item.lot.grn)}>{item.lot.grn}</button> : item.lot.grn}</td>
            <td className="ship-name">{[item.lot.article, item.lot.name].filter(Boolean).join(" · ")}</td>
            <td>{item.lot.origin_text}</td><td className="num">{show(item.free)}</td>
            <td className="num"><input className={`ship-qty${item.over ? " invalid" : ""}`} aria-label={`Взять в ${plan.good.item_index} из ${item.lot.grn}`} type="text" inputMode="decimal" autoComplete="off" disabled={!item.on}
              value={item.on ? picks[item.key]?.qty ?? show(item.defaultQty) : ""} onChange={(event) => setPicks({ ...picks, [item.key]: { ...picks[item.key], qty: event.target.value } })} />{item.hint && <small className="ship-req-hint" role="alert">{item.hint}</small>}</td>
          </tr>)}</tbody>
        </table></div>
        {plan.taken > plan.qty && !plan.lots.some((item) => item.over) && <div className="error-banner" role="alert">Из запаса взято больше, чем в строке {plan.good.item_index}: {show(plan.taken)} из {show(plan.qty)}</div>}
      </section>)}
      <div className="ship-req-info">
        <span className="ship-req-summary" aria-live="polite">{summary || "Укажите, сколько отгрузить"}</span>
        <label className="check-inline"><input type="checkbox" checked={noDocs} onChange={(event) => setNoDocs(event.target.checked)} />Без отгрузочных документов (только набрать)</label>
      </div>
      {/* Строка действий закреплена внизу окна (стандарт 09.12.2026): главная кнопка видна без прокрутки и на телефоне. */}
      <div className="ship-actions ship-req-bar">
        <span className="ship-actions-end">
          <button type="button" className="secondary" onClick={leave}>Отмена</button>
          <button className="primary" disabled={!selected.length || invalid || Boolean(busy)}>{counted ? `Создать заявку на ${counted} поз.` : "Создать заявку"}</button>
        </span>
      </div>
    </form>
    {beyond && <BeyondOrderWindow info={beyond} busy={Boolean(busy)} back={() => setBeyond(null)} confirm={() => { setBeyond(null); submit(true); }} />}
    {asking && <PageWindow label="Несохранённая заявка на отгрузку" size="confirm" close={() => setAsking(false)}><div className="panel">
      <h2>Закрыть без сохранения?</h2><p>Введённое в заявке будет потеряно.</p>
      <div className="form-actions"><button type="button" className="primary" onClick={() => setAsking(false)}>Вернуться к заявке</button>
        <button type="button" className="secondary danger-text" onClick={() => { setAsking(false); close(); }}>Закрыть без сохранения</button></div>
    </div></PageWindow>}
  </PageWindow>;
}
