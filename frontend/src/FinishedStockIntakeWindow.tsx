import { useEffect, useMemo, useRef, useState } from "react";
import { failureText, shippingApi, type FinishedGood, type StockItemSuggestion } from "./api";
import { PageWindow } from "./PageWindow";
import { checkQuantity, isQuantityError } from "./shipQuantity";

/* «+ Приход ГП на склад» (владелец 02.12): партия готовой продукции без заказа. Два случая — остаток старого заказа
   (КБ, которую ERP уже не держит на складе) и «сделано на склад». ГРН появляется только после сохранения. */

type Mode = "leftover" | "stock";
const LABELS = { leftover: "Откуда взялось", stock: "Зачем сделали" } as const;
const count = (value: string | number) => String(Number(value) || 0).replace(".", ",");

export function FinishedStockIntakeWindow({ close, onPrintLabel, onSaved }: {
  close: () => void; onPrintLabel: (grn: string) => Promise<void> | void; onSaved?: () => Promise<void> | void;
}) {
  const [mode, setMode] = useState<Mode>("leftover");
  const [goods, setGoods] = useState<FinishedGood[]>([]);
  const [project, setProject] = useState("");
  const [goodId, setGoodId] = useState("");
  const [query, setQuery] = useState("");
  const [suggestions, setSuggestions] = useState<StockItemSuggestion[]>([]);
  const [picked, setPicked] = useState<StockItemSuggestion | null>(null);
  const [article, setArticle] = useState("");
  const [name, setName] = useState("");
  const [unit, setUnit] = useState("шт");
  const [quantity, setQuantity] = useState("");
  const [location, setLocation] = useState("");
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState<{ grn: string; printError: string } | null>(null);
  // Ключ живёт, пока тело то же: повтор после обрыва даёт ту же партию; поправили поле — новый ключ (иначе 409).
  const attempt = useRef<{ body: string; key: string } | null>(null);

  useEffect(() => {
    let live = true;
    shippingApi.goods().then((result) => { if (live) setGoods(result.goods ?? []); }, (reason) => { if (live) setError(failureText(reason, "Не удалось загрузить список КБ")); });
    return () => { live = false; };
  }, []);
  useEffect(() => {
    if (mode !== "stock" || picked) return;
    let live = true;
    const timer = window.setTimeout(() => {
      shippingApi.stockItems(query.trim()).then((items) => { if (live) setSuggestions(items); }, () => { if (live) setSuggestions([]); });
    }, 200);
    return () => { live = false; window.clearTimeout(timer); };
  }, [mode, query, picked]);

  const projects = useMemo(() => [...new Set(goods.map((good) => good.project))], [goods]);
  const kbs = useMemo(() => goods.filter((good) => good.project.trim().toLowerCase() === project.trim().toLowerCase() && project.trim()), [goods, project]);
  const good = goods.find((item) => item.id === goodId && kbs.includes(item));

  function pick(item: StockItemSuggestion) {
    setPicked(item); setQuery(item.article ? `${item.article} · ${item.name}` : item.name);
    setArticle(item.article); setName(item.name); setUnit(item.unit || "шт"); setSuggestions([]);
  }

  function problem(): string {
    if (mode === "leftover" && !good) return "Выберите проект и КБ";
    if (mode === "stock" && !name.trim()) return "Укажите наименование изделия";
    if (mode === "stock" && !unit.trim()) return "Укажите единицу измерения";
    // Только обычное число: «1e2» и «0x10» Number() пропускает, а сервер прочтёт иначе или откажет; знаков после запятой ≤ 6.
    if (!/^\d+([.,]\d{1,6})?$/.test(quantity.trim())) return "Количество — число, не больше 6 знаков после запятой";
    if (!(Number(quantity.trim().replace(",", ".")) > 0)) return "Количество должно быть больше нуля";
    const checked = checkQuantity(quantity, { unit: mode === "leftover" ? good?.unit : unit });  // штуки — только целые, как в других окнах
    if (isQuantityError(checked)) return `Количество: ${checked.error}`;
    if (!location.trim()) return "Укажите место хранения";
    if (!reason.trim()) return `Заполните «${LABELS[mode]}»`;
    return "";
  }

  async function print(grn: string) {
    try { await onPrintLabel(grn); setSaved({ grn, printError: "" }); }
    catch (reasonError) { setSaved({ grn, printError: failureText(reasonError, "Этикетка не напечатана") }); }
  }

  async function submit() {
    if (busy) return;
    const message = problem();
    if (message) { setError(message); return; }
    const amount = quantity.replace(",", ".").trim();
    const fields = mode === "leftover" ? { origin: "leftover" as const, good_id: good!.id }
      : { origin: "stock" as const, article: article.trim(), name: name.trim(), unit: unit.trim() };
    const body = { ...fields, quantity: amount, location: location.trim(), reason: reason.trim() };
    const text = JSON.stringify(body);
    if (attempt.current?.body !== text) attempt.current = { body: text, key: crypto.randomUUID() };
    setBusy(true); setError("");
    try {
      const { lot } = await shippingApi.receiveStockLot({ ...body, idempotency_key: attempt.current.key });
      attempt.current = null;
      setSaved({ grn: lot.grn, printError: "" });
      void onSaved?.();
      await print(lot.grn);
    } catch (reasonError) { setError(failureText(reasonError, "Не удалось оприходовать")); }
    finally { setBusy(false); }
  }

  const locked = busy || Boolean(saved);
  return <PageWindow label="Приход готовой продукции" close={close} size="m">
    <form className="panel ship-request" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <header className="page-head"><h2>Приход готовой продукции</h2><button type="button" className="secondary small" onClick={close}>Закрыть</button></header>
      {error && <div className="error-banner" role="alert">{error}</div>}
      {saved && <div className="success-banner" role="status">Оприходовано: <strong>{saved.grn}</strong></div>}
      {saved?.printError && <div className="warning-inline" role="alert">Этикетка не напечатана: {saved.printError}{" "}
        <button type="button" className="link-button" onClick={() => void print(saved.grn)}>Печать</button></div>}
      <div className="seg-tabs" role="tablist" aria-label="Что приходуем">
        <button type="button" role="tab" aria-selected={mode === "leftover"} className={mode === "leftover" ? "on" : undefined} disabled={locked} onClick={() => { setMode("leftover"); setError(""); }}>Остаток старого заказа</button>
        <button type="button" role="tab" aria-selected={mode === "stock"} className={mode === "stock" ? "on" : undefined} disabled={locked} onClick={() => { setMode("stock"); setError(""); }}>Сделано на склад, без заказа</button>
      </div>
      <fieldset className="ship-form stock-intake-form" disabled={locked}>
        {mode === "leftover" ? <>
          <label>Проект<input list="stock-intake-projects" value={project} placeholder="Номер проекта" autoComplete="off"
            onChange={(event) => { setProject(event.target.value); setGoodId(""); }} /></label>
          <datalist id="stock-intake-projects">{projects.map((item) => <option key={item} value={item} />)}</datalist>
          <label>КБ<select value={good?.id ?? ""} onChange={(event) => setGoodId(event.target.value)} disabled={!kbs.length}>
            <option value="">{kbs.length ? "Выберите КБ" : "Сначала проект"}</option>
            {kbs.map((item) => <option key={item.id} value={item.id}>{item.item_index} — {item.name}</option>)}</select></label>
          {good && <div className="stock-intake-info ship-span2"><strong>{good.project} · {good.item_index}{good.customer ? ` · ${good.customer}` : ""}</strong>
            <span>{good.name}</span><span>в заказе было {count(good.ordered)} {good.unit}, отгружено {count(good.sent)} {good.unit}</span></div>}
        </> : <>
          <label className="ship-span2">Изделие — поиск по КД или наименованию
            <input value={query} autoComplete="off" placeholder="Артикул КД или наименование" onChange={(event) => { setQuery(event.target.value); setPicked(null); }} /></label>
          {!picked && suggestions.length > 0 && <ul className="stock-intake-suggest ship-span2" aria-label="Подсказки">
            {suggestions.map((item) => <li key={`${item.article}|${item.name}`}><button type="button" onClick={() => pick(item)}>
              <strong>{item.article || "без артикула"}</strong> {item.name}{item.last_text ? <span className="muted"> · {item.last_text}</span> : null}</button></li>)}</ul>}
          <label>Артикул КД<input value={article} onChange={(event) => setArticle(event.target.value)} /></label>
          <label>Ед. изм.<input value={unit} onChange={(event) => setUnit(event.target.value)} /></label>
          <label className="ship-span2">Наименование<input value={name} onChange={(event) => setName(event.target.value)} /></label>
          {picked?.last_text && <div className="stock-intake-info ship-span2"><strong>{picked.article || picked.name}</strong><span>{picked.last_text}</span></div>}
        </>}
        <label>Количество, {mode === "leftover" ? good?.unit || "шт" : unit || "шт"}<input inputMode="decimal" value={quantity} onChange={(event) => setQuantity(event.target.value)} /></label>
        <label>Место хранения<input value={location} placeholder="Стеллаж, ячейка" onChange={(event) => setLocation(event.target.value)} /></label>
        <label className="ship-span2">{LABELS[mode]}<input value={reason} placeholder={mode === "leftover" ? "Например: нашли на полке после отгрузки" : "Например: запас под повторные заказы"} onChange={(event) => setReason(event.target.value)} /></label>
      </fieldset>
      <div className="ship-actions"><span className="ship-actions-end">
        {saved ? <button type="button" className="primary" onClick={close}>Закрыть</button>
          : <button className="primary" disabled={busy}>{busy ? "Оприходуем…" : "Оприходовать и напечатать этикетку"}</button>}
      </span></div>
    </form>
  </PageWindow>;
}
