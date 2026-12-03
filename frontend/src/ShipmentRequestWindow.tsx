import { useEffect, useMemo, useRef, useState } from "react";
import { failureText, shippingApi, type FinishedGood, type StockLot } from "./api";
import { CarrierSelect, termsFor, termsText } from "./carriers";
import { formatDayMonth } from "./format";
import { PageWindow } from "./PageWindow";
import { Banners, useMutate } from "./ShipmentCard";
import { UPD_TYPES, updLabel } from "./ShipmentData";

/* «+ Заявка на отгрузку» (владелец 03.12.2026): один проект на заявку, КБ этого проекта, а то, чего не хватает на складе, —
   из запаса без заказа (тот же артикул). Штуки запаса входят в количество строки: строка = со склада КБ + из партий. */

const num = (value: string | number | null | undefined) => {
  const parsed = Number(String(value ?? "").replace(",", "."));
  return Number.isFinite(parsed) ? parsed : 0;
};
const r6 = (value: number) => Math.round(value * 1e6) / 1e6;
const show = (value: number) => String(r6(value)).replace(".", ",");
const newKey = () => (typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `req-${Date.now()}-${Math.random().toString(36).slice(2)}`);
const freeOf = (lot: StockLot) => num(lot.free ?? lot.quantity);
const pickKey = (goodId: string, lotId: string) => `${goodId}:${lotId}`;

const blank = { receiver: "", contact: "", phone: "", shipping_point: "", terms: "", carrier: "", upd_type: "", deadline: "" };
type Pick = { on?: boolean; qty?: string };

interface Taken { lot: StockLot; key: string; free: number; qty: number; on: boolean; defaultQty: number; over: boolean }
interface RowPlan {
  good: FinishedGood; qty: number; remaining: number; shortage: number; lots: Taken[]; taken: number; freeTotal: number; covered: number;
}

export function ShipmentRequestWindow({ close, reload, onPrintLabel }: {
  close: () => void; reload: () => Promise<void> | void; onPrintLabel?: (grn: string) => Promise<void> | void;
}) {
  const [goods, setGoods] = useState<FinishedGood[] | null>(null);
  const [project, setProject] = useState("");
  const [draft, setDraft] = useState(blank);
  const [quantities, setQuantities] = useState<Record<string, string>>({});
  const [lotsByGood, setLotsByGood] = useState<Record<string, StockLot[]>>({});
  const [picks, setPicks] = useState<Record<string, Pick>>({});
  const [noDocs, setNoDocs] = useState(false);
  const attempt = useRef<{ body: string; key: string } | null>(null);
  const { busy, error, notice, mutate, setError } = useMutate(reload);

  useEffect(() => {
    let live = true;
    shippingApi.goods().then((result) => { if (live) setGoods(result.goods ?? []); })
      .catch((reason) => { if (live) { setGoods([]); setError(failureText(reason, "Не удалось загрузить готовую продукцию")); } });
    return () => { live = false; };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const list = goods ?? [];
  const open = useMemo(() => list.filter((good) => num(good.sent) < num(good.ordered)), [list]);
  const projects = useMemo(() => {
    const seen = new Map<string, string>();
    for (const good of open) if (!seen.has(good.project)) seen.set(good.project, good.customer);
    return [...seen.entries()].sort(([left], [right]) => left.localeCompare(right, "ru", { numeric: true }));
  }, [open]);
  const chosen = projects.some(([name]) => name === project.trim()) ? project.trim() : "";
  const rows = useMemo(() => open.filter((good) => good.project === chosen), [open, chosen]);
  const customer = rows.find((good) => good.customer)?.customer ?? "";

  // Выбрали проект — реквизиты доставки из его карточки (правятся руками) и запас без заказа по артикулам его КБ.
  useEffect(() => {
    setQuantities({}); setPicks({}); setLotsByGood({}); setDraft((current) => ({ ...blank, deadline: current.deadline }));
    if (!chosen) return;
    let live = true;
    shippingApi.addressees([chosen]).then((result) => {
      const card = result.addressees?.find((item) => item.project === chosen) ?? result.addressees?.[0];
      if (!live || !card) return;
      setDraft((current) => ({
        ...current, receiver: card.receiver ?? "", contact: card.contact ?? "", phone: card.phone ?? "", shipping_point: card.shipping_point ?? "",
        terms: card.terms ?? "", carrier: card.carrier ?? "", upd_type: card.upd_type === "ЭДО" || card.upd_type === "БУМАГА" ? card.upd_type : "",
      }));
    }).catch(() => undefined);
    const articles = [...new Set(rows.map((good) => good.article.trim()).filter(Boolean))];
    void Promise.all(articles.map((article) => shippingApi.stockLots(article, true).then((lots) => [article, lots] as const, (reason) => {
      if (live) setError(failureText(reason, "Не удалось загрузить запас без заказа"));
      return [article, [] as StockLot[]] as const;
    }))).then((found) => {
      if (!live) return;
      const byArticle = new Map(found);
      setLotsByGood(Object.fromEntries(rows.map((good) => [good.id, byArticle.get(good.article.trim()) ?? []])));
    });
    return () => { live = false; };
  }, [chosen]); // eslint-disable-line react-hooks/exhaustive-deps

  const plans: RowPlan[] = useMemo(() => rows.map((good) => {
    const qty = r6(Math.max(0, num(quantities[good.id])));
    const remaining = num(good.remaining);
    const shortage = qty > 0 ? r6(Math.max(0, qty - remaining)) : 0;
    const lots = lotsByGood[good.id] ?? [];
    let left = shortage;
    const taken: Taken[] = lots.map((lot) => {
      const key = pickKey(good.id, lot.id);
      const free = freeOf(lot);
      const defaultQty = r6(Math.max(0, Math.min(free, left)));
      const pick = picks[key] ?? {};
      const on = shortage > 0 && (pick.on ?? defaultQty > 0);
      const amount = on ? r6(num(pick.qty ?? show(defaultQty))) : 0;
      left = r6(Math.max(0, left - amount));
      return { lot, key, free, qty: amount, on, defaultQty, over: on && (amount > free || amount <= 0) };
    });
    const sum = r6(taken.reduce((total, item) => total + item.qty, 0));
    return { good, qty, remaining, shortage, lots: taken, taken: sum, freeTotal: r6(lots.reduce((total, lot) => total + freeOf(lot), 0)), covered: r6(Math.min(qty, remaining) + Math.min(sum, shortage)) };
  }), [rows, quantities, lotsByGood, picks]);

  const selected = plans.filter((plan) => plan.qty > 0);
  const invalid = selected.some((plan) => plan.lots.some((item) => item.over) || plan.taken > plan.qty);
  const body = () => {
    const out: Record<string, unknown> = { ...draft, customer, no_docs: noDocs,
      lines: selected.map((plan) => ({ good_id: plan.good.id, quantity: show(plan.qty).replace(",", ".") })),
      stock_lots: selected.flatMap((plan) => plan.lots.filter((item) => item.qty > 0).map((item) => ({ lot_id: item.lot.id, good_id: plan.good.id, quantity: String(item.qty) }))) };
    for (const key of ["terms", "upd_type", "deadline"]) if (!out[key]) out[key] = null;
    return out;
  };
  const submit = () => {
    const payload = body();
    const text = JSON.stringify(payload);
    // Ключ один на тело: повтор после обрыва — тот же ключ; правка или успех — новый.
    if (attempt.current?.body !== text) attempt.current = { body: text, key: newKey() };
    const { key } = attempt.current;
    void mutate("shipment:new", () => shippingApi.create(payload, key), "Заявка на отгрузку создана").then((saved) => {
      if (saved) { attempt.current = null; close(); }
    });
  };

  const summary = [
    ...selected.map((plan) => {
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

  const pill = (plan: RowPlan) => {
    if (plan.qty > 0 && plan.shortage === 0) return <span className="pill ok">есть на складе — упакует склад</span>;
    if (plan.shortage > 0 && plan.freeTotal > 0) return <span className="pill warn">на складе нет — ниже есть {show(plan.freeTotal)} без заказа</span>;
    if (plan.shortage > 0) return <span className="pill warn">нет нигде</span>;
    return plan.remaining > 0 ? <span className="pill ok">есть на складе — упакует склад</span> : <span className="pill wait">в работе в цехе</span>;
  };
  const field = (key: keyof typeof blank, label: string, placeholder: string, className?: string) => <label className={className}>{label}
    <input placeholder={placeholder} value={draft[key]} onChange={(event) => setDraft({ ...draft, [key]: event.target.value })} /></label>;
  const withLots = plans.filter((plan) => plan.shortage > 0 && plan.lots.length > 0);

  return <PageWindow label="Заявка на отгрузку" close={close} width={1200}>
    <form className="panel ship-request" onSubmit={(event) => { event.preventDefault(); submit(); }}>
      <header className="page-head"><h2>Заявка на отгрузку</h2><button type="button" className="secondary small" onClick={close}>Закрыть</button></header>
      <p className="muted">Менеджер: что отгрузить, кому и к какому сроку. Склад увидит её на доске в «Принято» или «Упаковано».</p>
      <Banners error={error} notice={notice} />
      <div className="ship-form">
        <label className="ship-span2">Проект / заказчик
          <input list="ship-request-projects" value={project} placeholder="Номер проекта" autoComplete="off" onChange={(event) => setProject(event.target.value)} />
          <datalist id="ship-request-projects">{projects.map(([name, who]) => <option key={name} value={name}>{who}</option>)}</datalist>
        </label>
        <label>Срок отгрузки<input type="date" value={draft.deadline} onChange={(event) => setDraft({ ...draft, deadline: event.target.value })} /></label>
        <label>Способ доставки<select value={draft.terms} onChange={(event) => setDraft({ ...draft, terms: event.target.value, carrier: event.target.value === "САМОВЫВОЗ" ? "" : draft.carrier })}>
          <option value="">из карточки проекта</option>{["САМОВЫВОЗ", "ДОСТАВКА ТК"].map((value) => <option key={value} value={value}>{termsText(value)}</option>)}</select></label>
        <label>ТК<CarrierSelect label="ТК заявки" empty="из карточки проекта" value={draft.carrier} onChange={(carrier) => setDraft({ ...draft, carrier, terms: carrier ? termsFor(carrier) ?? draft.terms : draft.terms })} /></label>
        {field("shipping_point", "Адрес доставки", "из карточки проекта", "ship-span2")}
        {field("contact", "Получатель", "ФИО, кому передать груз")}
        {field("phone", "Телефон", "из карточки проекта")}
        <label>Тип УПД<select aria-label="Тип УПД" value={draft.upd_type} onChange={(event) => setDraft({ ...draft, upd_type: event.target.value })}>
          <option value="">из карточки проекта</option>{UPD_TYPES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></label>
      </div>
      <h3 className="ship-req-title">Позиции заказа</h3>
      {!goods ? <div className="empty">Загрузка…</div> : !chosen ? <div className="empty">Выберите проект — покажем его КБ.</div> : <div className="table-scroll"><table className="ship-lines">
        <thead><tr><th>КБ</th><th>Наименование</th><th className="num">В заказе</th><th className="num">Уже отгружено</th><th className="num">На складе</th><th className="num">Отгрузить</th><th>Что будет</th></tr></thead>
        <tbody>{plans.map((plan) => <tr key={plan.good.id}>
          <td><strong>{plan.good.item_index}</strong></td><td className="ship-name">{plan.good.name}</td>
          <td className="num">{plan.good.ordered}</td><td className="num">{plan.good.sent}</td><td className="num">{plan.good.remaining}</td>
          <td className="num"><input className="ship-qty" aria-label={`Отгрузить ${plan.good.item_index}`} type="number" min="0" step="any" value={quantities[plan.good.id] ?? ""}
            onChange={(event) => setQuantities({ ...quantities, [plan.good.id]: event.target.value })} /></td>
          <td>{pill(plan)}</td></tr>)}</tbody>
      </table></div>}
      {withLots.map((plan) => <section key={plan.good.id} className="ship-req-lots" aria-label={`Запас без заказа для ${plan.good.item_index}`}>
        <h3 className="ship-req-title">Есть на складе без заказа <span className="muted">— то же изделие, что {plan.good.item_index}; можно взять в эту заявку</span></h3>
        <div className="table-scroll"><table className="ship-lines">
          <thead><tr><th></th><th>ГРН</th><th>Изделие</th><th>Откуда</th><th className="num">На складе</th><th className="num">Взять в {plan.good.item_index}</th></tr></thead>
          <tbody>{plan.lots.map((item) => <tr key={item.key}>
            <td><input type="checkbox" aria-label={`Взять ${item.lot.grn}`} checked={item.on} onChange={(event) => setPicks({ ...picks, [item.key]: { ...picks[item.key], on: event.target.checked } })} /></td>
            <td>{onPrintLabel ? <button type="button" className="link ship-doc-link" title="Печать этикетки" onClick={() => void onPrintLabel(item.lot.grn)}>{item.lot.grn}</button> : item.lot.grn}</td>
            <td className="ship-name">{[item.lot.article, item.lot.name].filter(Boolean).join(" · ")}</td>
            <td>{item.lot.origin_text}</td><td className="num">{show(item.free)}</td>
            <td className="num"><input className={`ship-qty${item.over ? " invalid" : ""}`} aria-label={`Взять в ${plan.good.item_index} из ${item.lot.grn}`} type="number" min="0" step="any" disabled={!item.on}
              value={item.on ? picks[item.key]?.qty ?? show(item.defaultQty).replace(",", ".") : ""} onChange={(event) => setPicks({ ...picks, [item.key]: { ...picks[item.key], qty: event.target.value } })} /></td>
          </tr>)}</tbody>
        </table></div>
        {plan.taken > plan.qty && <div className="error-banner" role="alert">Из запаса взято больше, чем в строке {plan.good.item_index}: {show(plan.taken)} из {show(plan.qty)}</div>}
      </section>)}
      <div className="ship-actions ship-req-bar">
        <span className="ship-req-summary" aria-live="polite">{summary || "Укажите, сколько отгрузить"}</span>
        <label className="check-inline"><input type="checkbox" checked={noDocs} onChange={(event) => setNoDocs(event.target.checked)} />Без отгрузочных документов (только набрать)</label>
        <span className="ship-actions-end">
          <button type="button" className="secondary" onClick={close}>Отмена</button>
          <button className="primary" disabled={!selected.length || invalid || Boolean(busy)}>Создать заявку</button>
        </span>
      </div>
    </form>
  </PageWindow>;
}
