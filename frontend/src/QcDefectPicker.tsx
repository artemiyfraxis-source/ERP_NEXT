import { useState } from "react";
import type { QcBatchAcceptDefect } from "./qualityApi";

export const MAX_DEFECTS = 10;
export type DefectDecision = "rework" | "reject";
/** Дефект изделия в окне ОТК: код СТО (null — свой текст), название, класс, где и что именно. */
export interface DefectRow { code: string | null; name: string; cls: string; location: string }

export const defectLabel = (defect: Pick<DefectRow, "code" | "name">) => (defect.code ? `${defect.code} ${defect.name}` : defect.name);
export const fromCatalogue = (defect: QcBatchAcceptDefect): DefectRow => ({ code: defect.code, name: defect.name, cls: defect.class, location: "" });
export const clsTone = (cls: string) => (/критич/i.test(cls) ? "tone-danger" : "tone-warn");

/** Выбор дефектов изделия (общий для «Принять партию» и «Брак» изделия): быстрые кнопки вида изделия, «Все дефекты СТО…»
 *  с поиском, «Другая причина…», «+ ещё дефект» и список выбранных (до 10) с местом дефекта. Сброс состояния — сменой `key`. */
export function QcDefectPicker({ catalogue, value, onChange, subject, title, listId, firstLocation = true, showClass = false }: {
  catalogue: QcBatchAcceptDefect[];
  value: DefectRow[];
  /** Новый список дефектов и решение по умолчанию выбранного дефекта СТО (null — своя причина). */
  onChange: (next: DefectRow[], decision: DefectDecision | null) => void;
  /** Изделие — в подписях полей. */
  subject: string;
  title: string;
  listId: string;
  /** Поле «где и что именно» первого дефекта: в «Принять партию» оно в таблице, в «Брак» — здесь. */
  firstLocation?: boolean;
  showClass?: boolean;
}) {
  const [adding, setAdding] = useState(false);
  const [custom, setCustom] = useState<string | null>(null);
  const [stoText, setStoText] = useState("");
  const quick = catalogue.filter((defect) => defect.quick);

  /** «+ ещё дефект» добавляет, иначе дефект заменяет первый (место дефекта остаётся). */
  function pick(defect: DefectRow, decision: DefectDecision | null) {
    if (adding && value.length < MAX_DEFECTS) onChange([...value, defect], null);
    else if (!value.length) onChange([defect], decision);
    else onChange([{ ...defect, location: value[0].location }, ...value.slice(1)], decision);
    setAdding(false); setCustom(null);
  }
  function pickCatalogue(defect: QcBatchAcceptDefect) { pick(fromCatalogue(defect), defect.decision); }
  function pickFromSelect(text: string) {
    const found = catalogue.find((defect) => `${defect.code} ${defect.name}` === text);
    if (found) { pickCatalogue(found); setStoText(""); } else setStoText(text);
  }
  function addCustom() {
    const name = (custom ?? "").trim();
    if (!name) return;
    pick({ code: null, name: name.slice(0, 255), cls: "", location: "" }, null);
  }

  return <div className="qcd" aria-label={`Дефекты ${subject}`}>
    <b>{title}</b>
    <div className="chips">
      {quick.map((defect) => <button key={defect.code} type="button" className={`chip${value.some((d) => d.code === defect.code) ? " on" : ""}`}
        aria-pressed={value.some((d) => d.code === defect.code)} onClick={() => pickCatalogue(defect)}>
        <i>{defect.code}</i>{defect.name}</button>)}
      <label className="chip more">
        <span className="visually-hidden-text">Все дефекты СТО по операциям задания</span>
        <input list={listId} placeholder="Все дефекты СТО по операциям задания…" value={stoText} onChange={(event) => pickFromSelect(event.target.value)} />
        <datalist id={listId}>{catalogue.map((defect) => <option key={defect.code} value={`${defect.code} ${defect.name}`} />)}</datalist>
      </label>
      <button type="button" className="chip more" onClick={() => setCustom(custom == null ? "" : null)}>Другая причина…</button>
      <button type="button" className={`chip more${adding ? " on" : ""}`} aria-pressed={adding} disabled={value.length === 0 || value.length >= MAX_DEFECTS}
        onClick={() => setAdding(!adding)}>+ ещё дефект</button>
    </div>
    {custom != null && <div className="qcd-custom">
      <label><span className="visually-hidden-text">Своя причина дефекта</span>
        <input value={custom} maxLength={255} placeholder="Что не так — своими словами" autoFocus onChange={(event) => setCustom(event.target.value)}
          onKeyDown={(event) => { if (event.key === "Enter") { event.preventDefault(); addCustom(); } }} /></label>
      <button type="button" className="secondary small" disabled={!custom.trim()} onClick={addCustom}>Добавить</button>
    </div>}
    {value.length > 0 && <ul className="qcd-dlist">
      {value.map((defect, index) => <li key={index}>
        <span className="qcd-dname" title={defectLabel(defect)}>{defectLabel(defect)}</span>
        {showClass && <span className={defect.cls ? `qca-cls ${clsTone(defect.cls)}` : "qca-cls"}>{defect.cls || "—"}</span>}
        {(index > 0 || firstLocation) && <label><span className="visually-hidden-text">{`Где дефект ${index + 1}: ${subject}`}</span>
          <input className={defect.location.trim() ? "" : "bad"} value={defect.location} maxLength={500} placeholder="где и что именно"
            onChange={(event) => onChange(value.map((row, at) => (at === index ? { ...row, location: event.target.value } : row)), null)} /></label>}
        <button type="button" className="secondary small" aria-label={`Убрать дефект ${defectLabel(defect)}`}
          onClick={() => onChange(value.filter((_, at) => at !== index), null)}>✕</button>
      </li>)}
    </ul>}
  </div>;
}
