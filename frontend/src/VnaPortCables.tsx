import { useState } from "react";
import { formatDayMonth } from "./format";
import { PageWindow } from "./PageWindow";
import { serverDay } from "./serverTime";
import type { VnaPortCables, VnaPortCablesInput, VnaPortCard } from "./vnaBenchApi";

/* «Кабели на портах» (владелец 25.12.2026: «провода наоборот стоят»). Какие кабели и переходы стоят, ERP берёт из карточки ВАЦ, а на каком
   порту — по номеру, пока никто не сказал иначе. Прибору ничего не отправляется — меняется запись о том, что стоит. */

/** Откуда расстановка на схеме: по номерам или со слов — чьих и когда. */
export const cablesSource = (cables: VnaPortCables): string => cables.stated_by ? `Кабели указал ${cables.stated_by}${cables.stated_at ? `, ${formatDayMonth(serverDay(cables.stated_at))}` : ""}` : "Порты взяты по номерам кабелей";
/** Что записать: кабели и переходы как стоят на схеме или наоборот. */
export const cablesInput = (cables: VnaPortCables, swapCables: boolean, swapAdapters: boolean): VnaPortCablesInput => {
  const ids = (cards: VnaPortCard[], swap: boolean): [string, string] => swap ? [cards[1].instrument_id, cards[0].instrument_id] : [cards[0].instrument_id, cards[1].instrument_id];
  return { version: cables.version, cables: ids(cables.cables, swapCables), adapters: cables.adapters && ids(cables.adapters, swapAdapters) };
};

export function PortCablesWindow({ cables, save, close }: {
  cables: VnaPortCables;
  /** "" — ответ получен (записано или отказ, о нём говорит схема), иначе — почему ответа нет: окно остаётся. */
  save: (input: VnaPortCablesInput) => Promise<string>; close: () => void;
}) {
  // Что стояло и чья это версия — какими были при открытии: опрос стенда открытое окно не пересчитывает. Записывается «что на каком порту»,
  // а не «поменять»: успел другой — сервер откажет по версии, и его расстановку второе нажатие не перевернёт.
  const [held] = useState(cables), was = held.adapters;
  const [swapAdapters, setSwapAdapters] = useState(true);
  const [refusal, setRefusal] = useState(""), [saving, setSaving] = useState(false);
  const rows = [0, 1].flatMap((index) => [{ port: index + 1, what: "Кабель", now: held.cables[index], next: held.cables[1 - index] },
    ...(was ? [{ port: index + 1, what: "Постоянный переход", now: was[index], next: was[swapAdapters ? 1 - index : index] }] : [])]);
  async function write() {
    if (saving) return;
    setSaving(true); setRefusal("");
    const said = await save(cablesInput(held, true, swapAdapters));
    setSaving(false);
    if (said) setRefusal(said); else close();
  }
  const radio = (text: string, value: boolean) => <label><input type="radio" name="vna-adapters" checked={swapAdapters === value} disabled={saving} onChange={() => setSwapAdapters(value)} /> {text}</label>;
  const card = (one: VnaPortCard, strong = false) => <span>{strong ? <b>{one.number}</b> : one.number}{one.serial_number && <>, <span className="vb-cables-serial">зав. № {one.serial_number}</span></>}</span>;
  return <PageWindow label="Кабели на портах ВАЦ" size="m" close={close}><div className="panel vna-window vb-cables">
    <div className="vna-window-head"><h2>Поменять кабели на портах ВАЦ местами</h2><button type="button" className="secondary" onClick={close} aria-label="Закрыть">×</button></div>
    {was && <fieldset><legend>Постоянные переходы {was.map((one) => one.number).join(" и ")}</legend>{radio("переехали вместе с кабелями", true)}{radio("остались на своих портах", false)}</fieldset>}
    <table><thead><tr><th scope="col">Порт</th><th scope="col">Что стоит</th><th scope="col">Сейчас в ERP</th><th scope="col">Станет</th></tr></thead>
      <tbody>{rows.map((row) => <tr key={`${row.port}${row.what}`}><td>{row.port}</td><td>{row.what}</td><td>{card(row.now)}</td><td>{card(row.next, true)}</td></tr>)}</tbody></table>
    <p>Сверьте номера с кабелями. Следующие замеры запишутся с этой расстановкой, прежние записи останутся как есть.</p>
    {refusal && <p className="error-banner" role="alert">{refusal}</p>}
    <div className="vb-cables-acts"><button type="button" className="secondary" onClick={close}>Отмена</button>
      <button type="button" className="primary" disabled={saving} onClick={() => void write()}>{saving ? "Записываю…" : `Поменять: ${held.cables[1].number} на порту 1, ${held.cables[0].number} на порту 2`}</button></div>
  </div></PageWindow>;
}
