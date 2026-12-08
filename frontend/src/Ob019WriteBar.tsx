import type { ReactNode } from "react";

/** Полоса записи под параметрами (макет владельца 08.12.2026): что запишется в станок «было → станет», одна кнопка
 *  «Записать в станок…» (подтверждение со списком — в Ob019SettingsPanel.tsx), итог записи со временем и «Нечего
 *  записывать», когда всё уже на станке. */

export interface WriteChange { key: string; label: string; before: string; after: string; unit: string }

export type WriteOutcome =
  | { kind: "writing" }
  | { kind: "done"; at: string; verified: boolean }
  | { kind: "failed"; text: string };

export function changesWord(count: number): string {
  const tail = count % 100;
  const last = count % 10;
  const word = tail >= 11 && tail <= 14 ? "изменений" : last === 1 ? "изменение" : last >= 2 && last <= 4 ? "изменения" : "изменений";
  return `${count} ${word}`;
}

export function Ob019WriteBar({ changes, outcome, why, canWrite, onWrite, jobText = "", children }: {
  changes: WriteChange[]; outcome: WriteOutcome | null;
  /** Почему записать нельзя сейчас («Нет связи со станком»); пусто — можно. */
  why: string; canWrite: boolean; onWrite: () => void;
  /** Задание выбрано, но ещё не передано на станок: тексты в полосе, даже когда значения совпадают. */
  jobText?: string;
  children?: ReactNode;
}) {
  const pending = changes.length > 0 || !!jobText;
  const writing = outcome?.kind === "writing";
  return <div className={`writebar${pending ? " pending" : ""}`} aria-label="Запись в станок">
    <div className="what">
      {writing && <span className="tone-info" role="status">записывается…</span>}
      {!writing && pending && <>
        <b>{changes.length ? `Запишется в станок ${changesWord(changes.length)}:` : "Задание будет передано на станок:"}</b>
        <br />
        {jobText && <>{jobText}{changes.length > 0 && <span className="sep">·</span>}</>}
        {changes.map((item, index) => <span key={item.key}>
          {index > 0 && <span className="sep">·</span>}
          {item.label} <s className="tnum">{item.before}</s> → <b className="tnum">{item.after}</b>{item.unit ? ` ${item.unit}` : ""}
        </span>)}
      </>}
      {!writing && !pending && outcome?.kind === "done" && <span className="ok" role="status">
        ✓ Записано {outcome.at}{outcome.verified ? " и прочитано обратно" : ""}</span>}
      {!writing && !pending && outcome?.kind === "done" && outcome.verified && " — на станке всё как на чертеже"}
      {!writing && !pending && outcome?.kind === "done" && !outcome.verified && " — станок ещё не показал новые значения"}
      {outcome?.kind === "failed" && <p className="tone-danger" role="alert">отказ: {outcome.text}</p>}
      {!writing && !pending && outcome?.kind !== "done" && outcome?.kind !== "failed" && <span className="machine-muted">
        Значения на чертеже совпадают со станком</span>}
    </div>
    <span className="sp" />
    {pending && !why && !writing && <span className="then">затем «Пуск» вверху</span>}
    {pending && why && !writing && <span className="then why">{why}</span>}
    {children}
    {pending
      ? <button type="button" className="primary big" disabled={!canWrite || writing} onClick={onWrite}>Записать в станок…</button>
      : <button type="button" className="secondary big" disabled>Нечего записывать</button>}
  </div>;
}

/** «Запомнить для провода»: явная кнопка, значения станка → настройка провода на этом станке. */
export function Ob019Remember({ wire, version, enabled, why, busy, note, onRemember }: {
  wire: string; version: string; enabled: boolean; why: string; busy: boolean;
  note: { tone: string; text: string } | null; onRemember: () => void;
}) {
  return <div className="remember" aria-label="Запомнить для провода">
    <span><b>Запомнить для провода</b> — значения станка станут настройкой {wire || "провода"} на ОБ.019; в следующий раз начнём с них</span>
    <span className="sp" />
    {version && <span className="machine-muted">сейчас: {version}</span>}
    {why && <span className="machine-muted">{why}</span>}
    <button type="button" className="secondary big" disabled={!enabled || busy} onClick={onRemember}>
      {busy ? "Сохранение…" : wire ? `Запомнить для ${wire}` : "Запомнить для провода"}</button>
    {note && <span className={`tone-${note.tone}`} role="status">{note.text}</span>}
  </div>;
}
