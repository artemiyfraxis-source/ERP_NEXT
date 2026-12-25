import { useState, type ReactNode } from "react";
import { formatDayMonth } from "./format";
import { PageWindow } from "./PageWindow";
import { serverDay } from "./serverTime";
import type { VnaPortCables, VnaPortCablesInput, VnaPortCard } from "./vnaBenchApi";

/* «Кабели на портах» (владелец 25.12.2026: «провода наоборот стоят»). Порт кабеля ERP знает только со слов: по номеру, пока никто не сказал
   иначе. Прибору ничего не отправляется — меняется запись о том, что стоит. */

/** Откуда расстановка на схеме: по номерам или со слов — чьих и когда. */
export const cablesSource = (cables: VnaPortCables): string => cables.stated_by ? `Кабели указал ${cables.stated_by}${cables.stated_at ? `, ${formatDayMonth(serverDay(cables.stated_at))}` : ""}` : "Порты взяты по номерам кабелей";
/** Карточку убрали, она не используется или появилась новая: поменять местами мало — спрашивают, что на каком порту. */
export const cablesAsked = (cables: VnaPortCables): boolean => cables.choose ?? Boolean(cables.problem);

type Pair = [string | null, string | null];
const idsOf = (cards: (VnaPortCard | null)[]): Pair => [cards[0]?.instrument_id ?? null, cards[1]?.instrument_id ?? null];
const turned = ([one, two]: Pair): Pair => [two, one];
const known = (cards: (VnaPortCard | null)[] | null): VnaPortCard[] => (cards ?? []).filter((one): one is VnaPortCard => one !== null);
/** Карточка встала на порт: стояла на другом — порты меняются; осталась одна свободная — она на другом порту. */
function placed(pair: Pair, index: 0 | 1, id: string, all: VnaPortCard[]): Pair {
  const other = pair[1 - index] === id ? pair[index] : pair[1 - index], rest = all.filter((one) => one.instrument_id !== id);
  const second = other ?? (rest.length === 1 ? rest[0].instrument_id : null);
  return index === 0 ? [id, second] : [second, id];
}

export function PortCablesWindow({ cables, save, close }: {
  cables: VnaPortCables;
  /** "" — ответ получен (записано или отказ, о нём говорит схема), иначе — почему ответа нет: окно остаётся. */
  save: (input: VnaPortCablesInput) => Promise<string>; close: () => void;
}) {
  // Что стояло и чья это версия — какими были при открытии: опрос стенда открытое окно не пересчитывает. Записывается «что на каком порту»,
  // а не «поменять»: успел другой — сервер откажет по версии, и его расстановку второе нажатие не перевернёт.
  const [held] = useState(cables), asked = cablesAsked(held), was = { cables: idsOf(held.cables), adapters: held.adapters && idsOf(held.adapters) };
  const eligible = held.eligible ?? { cables: known(held.cables), adapters: known(held.adapters) };
  // Окно открывают, когда кабели стоят не так, как на схеме. Карточки другие — как они стоят, неизвестно, и об этом спрашивают.
  const [onCables, setCables] = useState<Pair>(asked ? was.cables : turned(was.cables)), [onAdapters, setAdapters] = useState<Pair | null>(asked || !was.adapters ? was.adapters : turned(was.adapters));
  const [refusal, setRefusal] = useState(""), [saving, setSaving] = useState(false);
  const cardOf = (id: string | null) => [...eligible.cables, ...eligible.adapters].find((one) => one.instrument_id === id);
  const whole = !onCables.includes(null) && !onAdapters?.includes(null);
  const same = held.version > 0 && String([was.cables, was.adapters]) === String([onCables, onAdapters]);
  async function write() {
    if (saving || !whole) return;
    setSaving(true); setRefusal("");
    const said = await save({ version: held.version, cables: onCables as [string, string], adapters: onAdapters as [string, string] | null });
    setSaving(false);
    if (said) setRefusal(said); else close();
  }
  const radio = (name: string, key: string, text: ReactNode, checked: boolean, choose: () => void) => <label key={key}><input type="radio" name={name} checked={checked} disabled={saving} onChange={choose} /> {text}</label>;
  const card = (one: VnaPortCard | undefined, strong = false) => one && <span>{strong ? <b>{one.number}</b> : one.number}{one.serial_number && <>, <span className="vb-cables-serial">зав. № {one.serial_number}</span></>}</span>;
  const group = (index: 0 | 1, what: string, all: VnaPortCard[], pair: Pair, set: (pair: Pair) => void) => <fieldset key={what}><legend>Порт {index + 1}: {what}</legend>
    {all.map((one) => radio(`vna-${what}-${index}`, one.instrument_id, card(one), pair[index] === one.instrument_id, () => set(placed(pair, index, one.instrument_id, all))))}</fieldset>;
  const rows = ([0, 1] as const).flatMap((index) => [{ port: index + 1, what: "Кабель", now: was.cables[index], next: onCables[index] },
    ...(was.adapters && onAdapters ? [{ port: index + 1, what: "Постоянный переход", now: was.adapters[index], next: onAdapters[index] }] : [])]);
  return <PageWindow label="Кабели на портах ВАЦ" size="m" close={close}><div className="panel vna-window vb-cables">
    <div className="vna-window-head"><h2>{asked ? "Какой кабель на каком порту ВАЦ" : "Поменять кабели на портах ВАЦ местами"}</h2><button type="button" className="secondary" onClick={close} aria-label="Закрыть">×</button></div>
    {held.problem && <p className="tone-warn">{held.problem}</p>}
    {asked ? <div className="vb-cables-ports">{([0, 1] as const).map((index) => <div key={index}>{group(index, "кабель", eligible.cables, onCables, setCables)}
      {onAdapters && group(index, "постоянный переход", eligible.adapters, onAdapters, setAdapters)}</div>)}</div> : <>
      {was.adapters && <fieldset><legend>Постоянные переходы {known(held.adapters).map((one) => one.number).join(" и ")}</legend>
        {radio("vna-adapters", "moved", "переехали вместе с кабелями", onAdapters?.[0] !== was.adapters[0], () => setAdapters(turned(was.adapters!)))}{radio("vna-adapters", "stayed", "остались на своих портах", onAdapters?.[0] === was.adapters[0], () => setAdapters(was.adapters))}</fieldset>}
      <table><thead><tr><th scope="col">Порт</th><th scope="col">Что стоит</th><th scope="col">Сейчас в ERP</th><th scope="col">Станет</th></tr></thead>
        <tbody>{rows.map((row) => <tr key={`${row.port}${row.what}`}><td>{row.port}</td><td>{row.what}</td><td>{card(cardOf(row.now))}</td><td>{card(cardOf(row.next), true)}</td></tr>)}</tbody></table></>}
    {!held.adapters && eligible.adapters.length === 1 && <p>Постоянный переход в работе один — {eligible.adapters[0].number}. На каком он порту, отметьте на схеме: на другом порту — «снят».</p>}
    <p>Сверьте номера с кабелями. Следующие замеры запишутся с этой расстановкой, прежние записи останутся как есть.</p>
    {refusal && <p className="error-banner" role="alert">{refusal}</p>}
    <div className="vb-cables-acts"><button type="button" className="secondary" onClick={close}>Отмена</button>
      <button type="button" className="primary" disabled={saving || same || !whole} onClick={() => void write()}>{saving ? "Записываю…" : !whole ? "Выберите, что на каждом порту"
        : `${asked ? "Записать" : "Поменять"}: ${cardOf(onCables[0])?.number} на порту 1, ${cardOf(onCables[1])?.number} на порту 2`}</button></div>
  </div></PageWindow>;
}
