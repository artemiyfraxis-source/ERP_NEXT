import { useState } from "react";
import { PageWindow } from "./PageWindow";
import type { QcBoardGroup, QcBoardItem, QcDisposition, QcItemCard } from "./qualityApi";

const OTHER = "other";
const DISPOSITIONS: QcDisposition[] = ["Доработка", "Списание", "Использовать как есть"];
const DISPOSITION_HINTS: Record<QcDisposition, string> = {
  "Доработка": "изделие — монтажнику, после доработки снова в ОТК, все проверки заново",
  "Списание": "номер закрыт навсегда, изделие уходит из тиража КБ",
  "Использовать как есть": "изделие принято, в паспорте — «допущено решением», норма не меняется",
};

/** «Брак…» изделия (план ОТК v2 §2.4): причина — типовой дефект СТО ФРАК-001, описание обязательно. */
export function QcRejectWindow({ number, defects, sto, prefill, busy, error, close, submit }: {
  number: string;
  defects: QcItemCard["defects"];
  sto: QcItemCard["sto"];
  /** Подставлено из замера «не годно»: код дефекта и описание. */
  prefill?: { code: string; description: string };
  busy: boolean;
  error: string;
  close: () => void;
  submit: (character: string, description: string) => void;
}) {
  const known = prefill && defects.some((row) => row.code === prefill.code) ? prefill.code : prefill ? OTHER : "";
  const [reason, setReason] = useState(known);
  const [other, setOther] = useState(prefill && known === OTHER ? "КСВН выше нормы" : "");
  const [description, setDescription] = useState(prefill?.description ?? "");
  const sections = [...new Set(defects.map((row) => row.section))];
  const picked = defects.find((row) => row.code === reason);
  const character = reason === OTHER ? other.trim() : picked ? `${picked.code} ${picked.defect}` : "";
  const ready = Boolean(character && description.trim());
  return <PageWindow label={`Брак · ${number}`} width={760} close={close}>
    <form className="panel qc-reject" onSubmit={(event) => { event.preventDefault(); if (ready && !busy) submit(character, description.trim()); }}>
      <div className="manual-stock-head"><h2>Брак · {number}</h2></div>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <label>Причина ({sto.designation})
        <select name="reason" value={reason} disabled={busy} onChange={(event) => {
          const row = defects.find((item) => item.code === event.target.value);
          setReason(event.target.value);
          if (row && !description.trim()) setDescription(row.criterion);
        }}>
          <option value="">— выберите типовой дефект —</option>
          {sections.map((section) => <optgroup key={section} label={`Раздел ${section}`}>
            {defects.filter((row) => row.section === section).map((row) =>
              <option key={row.code} value={row.code}>{row.code} {row.defect} · {row.class.toLocaleLowerCase("ru")}</option>)}
          </optgroup>)}
          <option value={OTHER}>Другая причина…</option>
        </select>
      </label>
      {reason === OTHER && <label>Характер брака<input name="character" autoComplete="off" disabled={busy} value={other} onChange={(event) => setOther(event.target.value)} /></label>}
      <label>Описание<textarea name="description" disabled={busy} value={description} onChange={(event) => setDescription(event.target.value)} /></label>
      <div className="form-actions">
        <button type="button" className="secondary small" disabled={busy} onClick={close}>Отмена</button>
        <button type="submit" className="primary small" disabled={busy || !ready}>{busy ? "Сохраняю…" : "Записать брак"}</button>
      </div>
    </form>
  </PageWindow>;
}

/** Решение по браку («Ресурсное планирование»): изделия ОТК, брака цеха или брака ОТК коробки — одно окно. */
export function QcDecisionWindow({ group, item, busy, error, close, submit }: {
  group: QcBoardGroup;
  item?: QcBoardItem;
  busy: boolean;
  error: string;
  close: () => void;
  submit: (disposition: QcDisposition, act: string) => void;
}) {
  const [disposition, setDisposition] = useState<QcDisposition | "">("");
  const [act, setAct] = useState("");
  const number = item?.defect_number ?? group.defect?.number ?? group.rejection?.defect_number ?? "";
  const subject = item ? (item.factory_number || `№ ${item.position}`) : [group.task?.project, group.task?.item?.split(".").pop()].filter(Boolean).join(" · ");
  const what = item ? `${item.defect_character} — ${item.defect_description}`
    : group.defect ? `${group.defect.quantity} шт · ${group.defect.character} — ${group.defect.description}`
      : `${group.rejection?.rejected ?? 0} шт · ${group.rejection?.character ?? ""} — ${group.rejection?.description ?? ""}`;
  const ready = Boolean(disposition && act.trim());
  return <PageWindow label={`Решение по браку ${number}`} width={760} close={close}>
    <form className="panel qc-reject" onSubmit={(event) => { event.preventDefault(); if (ready && !busy) submit(disposition as QcDisposition, act.trim()); }}>
      <div className="manual-stock-head"><h2>Решение по браку · <span className="tabular">{number}</span></h2><span className="qc-window-head">{subject}</span></div>
      {error && <div className="error-banner" role="alert">{error}</div>}
      <p className="qc-reject-what">{what}</p>
      <fieldset className="qc-dispositions">
        <legend>Решение</legend>
        {DISPOSITIONS.map((value) => <label key={value}>
          <input type="radio" name="disposition" value={value} checked={disposition === value} disabled={busy} onChange={() => setDisposition(value)} />
          <span><b>{value}</b> <small className="muted">{item ? DISPOSITION_HINTS[value] : ""}</small></span>
        </label>)}
      </fieldset>
      <label>Акт / основание<input name="act" autoComplete="off" aria-label={`Акт для ${number}`} disabled={busy} value={act} onChange={(event) => setAct(event.target.value)} /></label>
      <div className="form-actions">
        <button type="button" className="secondary small" disabled={busy} onClick={close}>Отмена</button>
        <button type="submit" className="primary small" disabled={busy || !ready}>{busy ? "Сохраняю…" : "Принять решение"}</button>
      </div>
    </form>
  </PageWindow>;
}
