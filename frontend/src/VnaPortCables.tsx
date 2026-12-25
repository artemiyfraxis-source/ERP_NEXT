import { useState, type ReactNode } from "react";
import { formatDayMonth } from "./format";
import { PageWindow } from "./PageWindow";
import { serverDay } from "./serverTime";
import type { VnaPortCables, VnaPortCablesInput, VnaPortCard } from "./vnaBenchApi";

/* «Кабели на портах» (владелец 25.12.2026: «провода наоборот стоят»). Порт кабеля ERP знает только со слов: по номеру, пока никто не сказал
   иначе. Прибору ничего не отправляется — меняется запись о том, что стоит. */

/** Откуда расстановка на схеме: по номерам или со слов — чьих и когда. */
export const cablesSource = (cables: VnaPortCables): string => cables.stated_by ? `Кабели указал ${cables.stated_by}${cables.stated_at ? `, ${formatDayMonth(serverDay(cables.stated_at))}` : ""}` : "Порты взяты по номерам кабелей";

const turned = <T,>(pair: readonly T[], swap: boolean): T[] => swap ? [pair[1], pair[0]] : [...pair];

export function PortCablesWindow({ cables, save, close }: {
  cables: VnaPortCables;
  /** "" — записано, иначе — почему нет. */
  save: (input: VnaPortCablesInput) => Promise<string>; close: () => void;
}) {
  // Окно открывают, когда кабели стоят не так, как на схеме; карточку убрали — как они стоят, неизвестно, и об этом спрашивают.
  const anew = Boolean(cables.problem), was = cables.adapters;
  const [swapCables, setSwapCables] = useState(!anew), [swapAdapters, setSwapAdapters] = useState(!anew);
  const [refusal, setRefusal] = useState(""), [saving, setSaving] = useState(false);
  const next = turned(cables.cables, swapCables), adapters = was && turned(was, swapAdapters);
  const rows = [0, 1].flatMap((index) => [{ port: index + 1, what: "Кабель", now: cables.cables[index], next: next[index] },
    ...(was && adapters ? [{ port: index + 1, what: "Постоянный переход", now: was[index], next: adapters[index] }] : [])]);
  const same = !anew && next.every((one, index) => one.instrument_id === cables.cables[index].instrument_id) && (!adapters || adapters.every((one, index) => one.instrument_id === was![index].instrument_id));
  async function write() {
    if (saving) return;
    setSaving(true); setRefusal("");
    const ids = (cards: VnaPortCard[]) => cards.map((one) => one.instrument_id) as [string, string];
    const said = await save({ version: cables.version, cables: ids(next), adapters: adapters && ids(adapters) });
    setSaving(false);
    if (said) setRefusal(said); else close();
  }
  const radio = (name: string, key: string, text: ReactNode, checked: boolean, choose: () => void) => <label key={key}><input type="radio" name={name} checked={checked} disabled={saving} onChange={choose} /> {text}</label>;
  const card = (one: VnaPortCard, strong = false) => <span>{strong ? <b>{one.number}</b> : one.number}{one.serial_number && <>, <span className="vb-cables-serial">зав. № {one.serial_number}</span></>}</span>;
  return <PageWindow label="Кабели на портах ВАЦ" size="m" close={close}><div className="panel vna-window vb-cables">
    <div className="vna-window-head"><h2>{anew ? "Какой кабель на каком порту ВАЦ" : "Поменять кабели на портах ВАЦ местами"}</h2><button type="button" className="secondary" onClick={close} aria-label="Закрыть">×</button></div>
    {anew && <p className="tone-warn">{cables.problem}</p>}
    {anew && <fieldset><legend>На порту 1 стоит кабель</legend>{cables.cables.map((one, index) => radio("vna-cable-1", one.instrument_id, card(one), swapCables === Boolean(index), () => setSwapCables(Boolean(index))))}</fieldset>}
    {was && (anew ? <fieldset><legend>На порту 1 стоит постоянный переход</legend>{was.map((one, index) => radio("vna-adapter-1", one.instrument_id, card(one), swapAdapters === Boolean(index), () => setSwapAdapters(Boolean(index))))}</fieldset>
      : <fieldset><legend>Постоянные переходы {was.map((one) => one.number).join(" и ")}</legend>
        {radio("vna-adapters", "moved", "переехали вместе с кабелями", swapAdapters, () => setSwapAdapters(true))}{radio("vna-adapters", "stayed", "остались на своих портах", !swapAdapters, () => setSwapAdapters(false))}</fieldset>)}
    <table><thead><tr><th scope="col">Порт</th><th scope="col">Что стоит</th>{!anew && <th scope="col">Сейчас в ERP</th>}<th scope="col">{anew ? "Номер" : "Станет"}</th></tr></thead>
      <tbody>{rows.map((row) => <tr key={`${row.port}${row.what}`}><td>{row.port}</td><td>{row.what}</td>{!anew && <td>{card(row.now)}</td>}<td>{card(row.next, true)}</td></tr>)}</tbody></table>
    <p>Сверьте номера с кабелями. Следующие замеры запишутся с этой расстановкой, прежние записи останутся как есть.</p>
    {refusal && <p className="error-banner" role="alert">{refusal}</p>}
    <div className="vb-cables-acts"><button type="button" className="secondary" onClick={close}>Отмена</button>
      <button type="button" className="primary" disabled={saving || same} onClick={() => void write()}>{saving ? "Записываю…" : `${anew ? "Записать" : "Поменять"}: ${next[0].number} на порту 1, ${next[1].number} на порту 2`}</button></div>
  </div></PageWindow>;
}
