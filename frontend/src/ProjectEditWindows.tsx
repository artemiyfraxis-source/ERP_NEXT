import { useEffect, useState } from "react";
import { kitsetsApi, type KitsetAssembly } from "./api";
import { AutoTextarea } from "./AutoTextarea";
import { formatDay, formatNumber, toNumber } from "./format";
import { kitBatch } from "./ProjectSpecTab";
import { ProjectWindow } from "./ProjectWindow";
import { message } from "./projectsShared";
import type { ProjectNowKb } from "./projectsApi";

/* Правки карточки проекта маленькими окнами (UX-проход 09.12.2026, макет manager 06 «Изменить тираж»): было → станет,
   что изменится, причина; каждая правка — записью «было → стало» в журнал проекта («История»). */

const num = (value: string | null | undefined) => toNumber(value ?? "") ?? 0;

type SupplyRow = { art: string; unit: string; need: string; short?: string };

/** «Изменить тираж КБ»: было / станет / причина и что пересчитается — на партию по каждой строке спецификации, нехватка,
 *  задания цеха, заявка на комплектацию, ожидаемая отгрузка. `save` — та же команда, что вела поле «Кол-во». */
export function RunChangeWindow({ project, assembly, kb, close, save }: {
  project: string; assembly: KitsetAssembly; kb?: ProjectNowKb;
  close: () => void;
  /** Сохраняет тираж с причиной; `false` — не сохранено (ошибка показана в окне). */
  save: (run: number, reason: string) => Promise<string | null>;
}) {
  const [draft, setDraft] = useState(assembly.run);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [supply, setSupply] = useState<SupplyRow[] | null>(null);
  useEffect(() => {
    let live = true;
    kitsetsApi.supply(project).then((result) => { if (live) setSupply((result.lines ?? []) as unknown as SupplyRow[]); }).catch(() => { if (live) setSupply([]); });
    return () => { live = false; };
  }, [project]);
  const text = draft.trim();
  const valid = /^\d+$/.test(text) && Number(text) >= 1;
  const changed = valid && text !== assembly.run;
  const dirty = text !== assembly.run || Boolean(reason.trim());
  const fieldError = text && !valid ? "Тираж — целое число от 1." : "";
  const next = valid ? text : assembly.run;
  const rows = assembly.components.map((component) => {
    const before = kitBatch(component.per, assembly.run, component.scrap, component.unit);
    const after = kitBatch(component.per, next, component.scrap, component.unit);
    const line = supply?.find((item) => item.art === component.art && (!item.unit || item.unit === component.unit));
    // Покрыто сейчас = нужно по проекту − не хватает; после правки нужно больше (меньше) на разницу партии.
    const covered = line ? num(line.need) - num(line.short) : null;
    const short = line && covered !== null ? Math.max(num(line.need) + (after - before) - covered, 0) : null;
    return { component, before, after, short };
  });
  async function submit() {
    if (busy) return;
    if (!changed) { setError(valid ? "Тираж не изменился." : "Тираж — целое число от 1."); return; }
    if (!reason.trim()) { setError("Напишите причину — она попадёт в «Историю» проекта."); return; }
    setBusy(true); setError("");
    try {
      const failed = await save(Number(text), reason.trim());
      if (failed) setError(failed); else close();
    } finally { setBusy(false); }
  }
  return <ProjectWindow title={`Изменить тираж · ${project} · ${assembly.index}`} label={`Изменить тираж ${assembly.index}`} width="wide"
    dirty={dirty} busy={busy} close={close} onSubmit={() => void submit()}
    primary={{ label: busy ? "Сохраняю…" : changed ? `Изменить тираж ${assembly.run} → ${text}` : "Изменить тираж", disabled: !changed || !reason.trim(),
      hint: !changed ? "введите новый тираж" : !reason.trim() ? "нужна причина" : undefined }}>
    <div className="pw-row">
      <label className="pw-narrow">Было<input value={assembly.run} readOnly aria-label="Было" /></label>
      <label className="pw-narrow">Станет<input autoFocus inputMode="numeric" aria-label="Станет" aria-invalid={Boolean(fieldError)} value={draft}
        onChange={(event) => { setDraft(event.target.value); setError(""); }} />
        {fieldError && <span className="pw-field-error" role="alert">{fieldError}</span>}</label>
      <label className="pw-grow">Причина<input aria-label="Причина" maxLength={500} placeholder="например: заказчик добавил 5 шт по письму от 09.12" value={reason}
        onChange={(event) => { setReason(event.target.value); setError(""); }} /></label>
    </div>
    <section aria-label="Что пересчитается">
      <h3 className="pw-subhead">Что пересчитается</h3>
      {assembly.components.length ? <table className="pw-table">
        <thead><tr><th>Артикул КД</th><th>Наименование</th><th className="num">На партию было</th><th className="num">Станет</th><th>Ед.</th><th>Склад</th></tr></thead>
        <tbody>{rows.map(({ component, before, after, short }) => <tr key={`${component.art}:${component.unit}`}>
          <td><strong>{component.art}</strong></td>
          <td>{component.name || "—"}</td>
          <td className="num">{formatNumber(before)}</td>
          <td className="num"><strong>{formatNumber(after)}</strong></td>
          <td>{component.unit}</td>
          <td>{short === null ? <span className="muted">{supply === null ? "…" : "—"}</span>
            : short > 0 ? <span className="tone-warn">не хватает {formatNumber(short)}</span> : <span className="tone-ok">хватает</span>}</td>
        </tr>)}</tbody>
      </table> : <p className="muted">В КБ нет строк спецификации.</p>}
      <ul className="pw-list">
        <li>{kb && kb.tasks > 0 ? `Заданий в цехе по ${assembly.index}: ${kb.tasks} — их тираж сам не меняется, поправьте задания в «Ресурсном планировании».` : `Заданий в цехе по ${assembly.index} нет — менять нечего.`}</li>
        <li>{kb?.kit_request ? `Заявка на комплектацию ${kb.kit_request} пересчитается следом, резерв ГРН — тоже.` : "Заявки на комплектацию по этой КБ нет."}</li>
        <li>Ожидаемая отгрузка {assembly.index}: {assembly.run} → {next} шт.</li>
        <li>В «Историю» проекта: «Тираж {assembly.index}: {assembly.run} → {next} · причина: {reason.trim() || "…"}».</li>
      </ul>
    </section>
    {error && <div className="error-banner" role="alert">{error}</div>}
  </ProjectWindow>;
}

/** «Дедлайн проекта»: было / станет / причина. Пишется той же записью журнала «Дедлайн», что и раньше из вкладки
 *  «Журнал» и из плана, — план, список проектов и главная берут срок оттуда. */
export function DeadlineWindow({ project, current, close, saved }: {
  project: string; current: string | null | undefined; close: () => void; saved: () => Promise<void> | void;
}) {
  const [deadline, setDeadline] = useState(current ?? "");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const changed = Boolean(deadline) && deadline !== (current ?? "");
  async function submit() {
    if (busy || !changed) return;
    setBusy(true); setError("");
    try {
      await kitsetsApi.journal(project, { kind: "deadline", text: reason.trim(), deadline });
      await saved();
      close();
    } catch (reason) { setError(message(reason, "Дедлайн не записан")); }
    finally { setBusy(false); }
  }
  const was = current ? formatDay(current) : "не задан";
  return <ProjectWindow title={`Дедлайн · ${project}`} label="Дедлайн проекта" dirty={deadline !== (current ?? "") || Boolean(reason.trim())} busy={busy}
    close={close} onSubmit={() => void submit()}
    primary={{ label: busy ? "Сохраняю…" : changed ? `Поставить ${formatDay(deadline)}` : "Поставить дедлайн", disabled: !changed, hint: !changed ? "выберите новую дату" : undefined }}>
    <div className="pw-row">
      <label className="pw-narrow">Было<input value={was} readOnly aria-label="Было" /></label>
      <label>Станет<input type="date" autoFocus aria-label="Станет" value={deadline} onChange={(event) => { setDeadline(event.target.value); setError(""); }} /></label>
    </div>
    <label>Почему сдвинули<AutoTextarea aria-label="Почему сдвинули" maxRows={3} placeholder="необязательно — попадёт в «Историю»" value={reason} onChange={setReason} /></label>
    <ul className="pw-list">
      <li>«Осталось» в карточке, список проектов, производственный план и главная пересчитают срок.</li>
      <li>В «Историю» проекта: «Дедлайн {was} → {deadline ? formatDay(deadline) : "…"}{reason.trim() ? ` · ${reason.trim()}` : ""}».</li>
    </ul>
    {error && <div className="error-banner" role="alert">{error}</div>}
  </ProjectWindow>;
}

/** «Проверка ТК: с погрешностями» — что не так, окном ERP вместо системного `prompt` (PJ-CARD PRJ-18 / F-25). */
export function ReviewDefectsWindow({ index, close, save }: { index: string; close: () => void; save: (text: string) => Promise<void> }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit() {
    if (busy || !text.trim()) return;
    setBusy(true); setError("");
    try { await save(text.trim()); close(); }
    catch (reason) { setError(message(reason, "Отметка не записана")); }
    finally { setBusy(false); }
  }
  return <ProjectWindow title={`ТК ${index}: с погрешностями`} label={`ТК ${index}: с погрешностями`} dirty={Boolean(text.trim())} busy={busy}
    close={close} onSubmit={() => void submit()}
    primary={{ label: busy ? "Записываю…" : "Записать погрешности", disabled: !text.trim(), hint: !text.trim() ? "опишите погрешности" : undefined }}>
    <label>Какие погрешности<AutoTextarea autoFocus aria-label="Какие погрешности" maxRows={8} placeholder="Агент прочитает этот текст и исправит карту" value={text} onChange={setText} /></label>
    {error && <div className="error-banner" role="alert">{error}</div>}
  </ProjectWindow>;
}
