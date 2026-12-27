import { useEffect, useState } from "react";
import { ApiError, kitsetsApi, type KitsetAssembly } from "./api";
import { AutoTextarea } from "./AutoTextarea";
import { formatDay, formatNumber, toNumber } from "./format";
import { ProjectWindow } from "./ProjectWindow";
import { message } from "./projectsShared";
import { shopToday } from "./serverTime";
import { projectEditApi, type RunPreview, type RunSaved } from "./projectsApi";

/* Правки карточки проекта маленькими окнами (UX-проход 09.12.2026, макет manager 06 «Изменить тираж»): было → станет,
   что изменится, причина; каждая правка — записью «было → стало» в журнал проекта («История»). */

/** Ответ сервера с ошибкой: `detail` — объект (`field`, `already`, `warnings`) или текст. */
function detailOf(reason: unknown): Record<string, unknown> | null {
  return reason instanceof ApiError && reason.detail && typeof reason.detail === "object" ? reason.detail as Record<string, unknown> : null;
}

/** 409 без разбора (`already`, `changed`): карточку сохранили после того, как экран её прочитал. */
function cardChanged(reason: unknown) {
  return reason instanceof ApiError && reason.status === 409 && !detailOf(reason);
}

/** Что не пошло следом за сохранённым тиражом — тот же тираж ещё раз пересчитывает это (повтор, без записи журнала). */
function followUpErrors(res: RunSaved): string[] {
  return [
    res.ship_error && `«Заказано» не изменено: ${res.ship_error}`,
    res.kit_error && `Заявка на комплектацию не пересчитана: ${res.kit_error}`,
    res.reserve_error && `Резерв ГРН пересчитан не полностью: ${res.reserve_error}`,
  ].filter(Boolean) as string[];
}

/** «Изменить тираж КБ» (макет manager 06): было → станет, причина и «Что пересчитается» — ровно то, что сделает
 *  сервер: окно показывает его предпросмотр (`POST …/run/preview`, тот же `change_kitset_run`, откатанный) и своих
 *  расчётов не ведёт. Отказ сервера (меньше принятого на склад ГП) — под полем «Станет», предупреждения — с
 *  подтверждением. Если после сохранения «Заказано», заявка или резерв не пошли следом (или ответ потерялся, а тираж
 *  уже стоит), главная кнопка — «Повторить пересчёт заявки/заказа» с тем же тиражом. */
export function RunChangeWindow({ project, assembly, version, close, saved }: {
  project: string; assembly: KitsetAssembly; version: number;
  close: () => void;
  /** Сохранено (тираж или пересчёт следом): карточка перечитывается и пишет итог. */
  saved: (res: RunSaved) => Promise<void> | void;
}) {
  const [draft, setDraft] = useState(assembly.run);
  const [reason, setReason] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState<RunPreview | null>(null);
  const [previewError, setPreviewError] = useState("");
  const [reasonError, setReasonError] = useState("");
  const [error, setError] = useState("");
  // Тираж уже сохранён, а следом что-то не пошло (или ответ потерялся): окно предлагает пересчёт тем же тиражом.
  // Предупреждения изменились с предпросмотра (409 `changed`): предпросмотр перечитывается.
  const [refresh, setRefresh] = useState(0);
  const [retry, setRetry] = useState<{ run: string; from: string; version: number; problems: string[] } | null>(null);
  // Карточку изменили после открытия окна (409): «Обновить карточку» берёт свежий тираж и версию, введённое остаётся.
  const [stale, setStale] = useState(false);
  const [fresh, setFresh] = useState<{ run: string; version: number } | null>(null);
  const was = fresh?.run ?? assembly.run;
  const seen = fresh?.version ?? version;
  const text = draft.trim();
  const valid = /^\d+$/.test(text) && Number(text) >= 1;
  const changed = valid && text !== was;
  const fieldError = text && !valid ? "Тираж — целое число от 1." : "";
  const why = reason.trim();
  useEffect(() => {
    if (retry || stale || !changed) { setPreview(null); setPreviewError(""); return; }
    let live = true;
    const timer = window.setTimeout(() => {
      projectEditApi.previewRun(project, assembly.index, text, seen)
        .then((result) => { if (live) { setPreview(result); setPreviewError(""); } })
        .catch((reason) => {
          if (!live) return;
          const detail = detailOf(reason);
          if (detail?.already) setRetry({ run: String(detail.run), from: was, version: Number(detail.version), problems: [String(detail.message)] });
          else if (cardChanged(reason)) setStale(true);
          else setPreviewError(message(reason, "Предпросмотр не загружен"));
        });
    }, 300);
    return () => { live = false; window.clearTimeout(timer); };
    // Причина в предпросмотр не входит: пробный прогон (запись в сессию, блокировки, чтение склада) — только на смену
    // тиража, а не на каждую паузу набора причины; запись «Истории» окно собирает из шаблона сервера.
  }, [project, assembly.index, was, text, seen, changed, retry, stale, refresh]);
  useEffect(() => { setConfirmed(false); }, [text]);

  const current = preview && preview.run_to === text ? preview : null;
  const refusal = current?.refusals[0] ?? "";
  const warnings = current?.warnings ?? [];
  async function reloadCard() {
    if (busy) return;
    setBusy(true); setError("");
    try {
      const card = await kitsetsApi.get(project);
      const now = card.assemblies.find((item) => item.index === assembly.index);
      if (!now || now.excluded) { setError(`${assembly.index} ${now ? "снята с заказа" : "в карточке больше нет"} — тираж ей не меняют. Закройте окно и обновите страницу.`); return; }
      setFresh({ run: now.run, version: card.version }); setStale(false); setConfirmed(false);
    } catch (reason) { setError(message(reason, "Карточка не обновлена")); }
    finally { setBusy(false); }
  }
  async function submit() {
    if (busy) return;
    if (retry) {
      setBusy(true); setError("");
      try {
        const { res } = await projectEditApi.setRun(project, assembly.index, retry.run, retry.version, "");
        await saved(res);
        const problems = followUpErrors(res);
        if (problems.length) setRetry({ ...retry, version: res.version, problems }); else close();
      } catch (reason) { setError(message(reason, "Пересчёт не выполнен")); }
      finally { setBusy(false); }
      return;
    }
    if (!why) { setReasonError("Напишите причину — она попадёт в «Историю» проекта."); return; }
    if (stale || !current || refusal || (warnings.length && !confirmed)) return;
    setBusy(true); setError(""); setReasonError("");
    try {
      // Подтверждены ровно показанные предупреждения: появилось новое — сервер ответит 409 и окно покажет его.
      const { res } = await projectEditApi.setRun(project, assembly.index, text, seen, why, warnings.map((warning) => warning.code));
      await saved(res);
      const problems = followUpErrors(res);
      if (problems.length) setRetry({ run: res.run, from: res.run_from, version: res.version, problems }); else close();
    } catch (reason) {
      const detail = detailOf(reason);
      if (detail?.field === "reason") setReasonError(String(detail.message));
      else if (detail?.already) setRetry({ run: String(detail.run), from: was, version: Number(detail.version), problems: [String(detail.message)] });
      else if (cardChanged(reason)) setStale(true);
      else if (detail?.changed) { setError("Предупреждения изменились — посмотрите ещё раз."); setConfirmed(false); setPreview(null); setRefresh((value) => value + 1); }
      else setError(message(reason, "Тираж не сохранён"));
    } finally { setBusy(false); }
  }

  const title = `Изменить тираж · ${project} · ${assembly.index}`;
  if (retry) {
    return <ProjectWindow title={title} label={`Изменить тираж ${assembly.index}`} size="l" busy={busy} close={close} onSubmit={() => void submit()}
      primary={{ label: busy ? "Пересчитываю…" : "Повторить пересчёт заявки/заказа" }}>
      <p role="status"><strong>Тираж {assembly.index} уже {retry.from !== retry.run ? `изменён: ${retry.from} → ${retry.run}` : retry.run} шт.</strong> Следом пошло не всё:</p>
      <ul className="pw-list tone-warn">{retry.problems.map((problem) => <li key={problem}>{problem}</li>)}</ul>
      <p className="muted">Пересчёт отправит тот же тираж ещё раз: «Заказано», заявка на комплектацию и резерв ГРН подтянутся к {retry.run} шт. Новой записи в «Историю» не будет.</p>
      {error && <div className="error-banner" role="alert">{error}</div>}
    </ProjectWindow>;
  }

  const blocked = !changed ? "введите новый тираж" : stale ? "карточка изменилась" : previewError ? "предпросмотр не загружен" : !current ? "считаю, что пересчитается" : refusal ? "такой тираж не принимается"
    : !why ? "нужна причина" : warnings.length && !confirmed ? "подтвердите предупреждения" : undefined;
  return <ProjectWindow title={title} label={`Изменить тираж ${assembly.index}`} size="l"
    dirty={text !== was || Boolean(why)} busy={busy} close={close} onSubmit={() => void submit()}
    primary={{ label: busy ? "Сохраняю…" : changed ? `Изменить тираж ${was} → ${text}` : "Изменить тираж",
      disabled: Boolean(blocked) && blocked !== "нужна причина", hint: blocked }}>
    <div className="pw-row">
      <div className="pw-narrow pw-was"><span className="pw-label">Было</span><strong>{was}</strong></div>
      <label className="pw-narrow">Станет<input data-autofocus="" inputMode="numeric" aria-label="Станет" aria-invalid={Boolean(fieldError || refusal)}
        aria-describedby="run-change-run-error" value={draft} onChange={(event) => { setDraft(event.target.value); setError(""); }} />
        {fieldError && <span id="run-change-run-error" className="pw-field-error" role="alert">{fieldError}</span>}</label>
      <label className="pw-grow">Причина<input aria-label="Причина" aria-invalid={Boolean(reasonError)} aria-describedby="run-change-reason-error" maxLength={500}
        placeholder="например: заказчик добавил 5 шт по письму от 09.12" value={reason}
        onChange={(event) => { setReason(event.target.value); setReasonError(""); setError(""); }} />
        {reasonError && <span id="run-change-reason-error" className="pw-field-error" role="alert">{reasonError}</span>}</label>
    </div>
    {/* Отказ сервера относится к полю «Станет» (aria-describedby), но длинный — строкой под рядом полей. */}
    {!fieldError && refusal && <p id="run-change-run-error" className="pw-field-error pw-refusal" role="alert">{refusal}</p>}
    <section aria-label="Что пересчитается">
      <h3 className="pw-subhead">Что пересчитается</h3>
      {stale ? <div className="warning-inline" role="alert">Карточку проекта изменили после того, как вы открыли окно: пересчёт по ней уже неверен.
        Введённые тираж и причина останутся. <button type="button" className="secondary small" disabled={busy} onClick={() => void reloadCard()}>Обновить карточку</button></div>
        : !changed ? <p className="muted">{fresh && fresh.run !== assembly.run ? `Карточка обновлена: тираж ${assembly.index} сейчас ${fresh.run} шт. ` : ""}Введите новый тираж — здесь появится, что пересчитает сервер.</p>
        : previewError ? <div className="error-banner" role="alert">{previewError} <button type="button" className="secondary small" onClick={() => { setPreviewError(""); setRefresh((value) => value + 1); }}>Повторить</button></div>
        : !current ? <p className="muted">Считаю…</p>
        : refusal ? <p className="muted">Такой тираж сервер не примет — пересчитывать нечего.</p>
        : <RunEffects preview={current} index={assembly.index} reason={why} />}
    </section>
    {warnings.length > 0 && <div className="warning-inline" role="alert">
      <ul className="pw-list">{warnings.map((warning) => <li key={warning.code}>{warning.text}</li>)}</ul>
      <label className="pw-check"><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} /> Понимаю — изменить тираж</label>
    </div>}
    {error && <div className="error-banner" role="alert">{error}</div>}
  </ProjectWindow>;
}

/** «Что пересчитается» — строки ответа предпросмотра сервера, как есть. */
function RunEffects({ preview, index, reason }: { preview: RunPreview; index: string; reason: string }) {
  // Шаблон записи «Истории» с сервера: «…» на месте причины — подставляем набранную.
  const placeholder = preview.reason_placeholder ?? "…";
  const journal = preview.journal && reason && preview.journal.endsWith(placeholder)
    ? preview.journal.slice(0, -placeholder.length) + reason : preview.journal;
  const kitItems = Object.entries(preview.kit?.items ?? {}).map(([name, change]) => `${name} ${change}`).join("; ");
  return <>
    {preview.lines.length ? <div className="pw-table-scroll"><table className="pw-table">
      <thead><tr><th>Артикул КД</th><th>Наименование</th><th className="num">На партию было</th><th className="num">Станет</th><th>Ед.</th><th>Склад по проекту</th></tr></thead>
      <tbody>{preview.lines.map((line) => <tr key={`${line.art}:${line.unit}`}>
        <td><strong>{line.art}</strong></td>
        <td>{line.name || "—"}</td>
        <td className="num">{formatNumber(line.before)}</td>
        <td className="num"><strong>{formatNumber(line.after)}</strong></td>
        <td>{line.unit}</td>
        <td>{line.short === null ? <span className="muted">—</span>
          : (toNumber(line.short) ?? 0) > 0 ? <span className="tone-warn">не хватает {formatNumber(line.short)}</span> : <span className="tone-ok">хватает</span>}</td>
      </tr>)}</tbody>
    </table></div> : <p className="muted">В КБ нет строк спецификации.</p>}
    <ul className="pw-list">
      <li>{preview.tasks ? `Заданий в цехе по ${index}: ${preview.tasks} — их количество само не меняется, поправьте задания в «Ресурсном планировании».` : `Заданий в цехе по ${index} нет.`}</li>
      <li>{preview.kit ? (preview.kit.changed ? `Заявка на комплектацию ${preview.kit.no} пересчитается${kitItems ? `: ${kitItems}` : ""}.` : `Заявка на комплектацию ${preview.kit.no}: менять нечего.`)
        : preview.kit_error ? <span className="tone-warn">Заявка на комплектацию не пересчитается: {preview.kit_error}</span>
        : `Заявки на комплектацию по ${index} нет.`}</li>
      {preview.kit?.note && <li className="tone-warn">{preview.kit.note}</li>}
      <li>{preview.ship_error ? <span className="tone-warn">Не пойдёт следом: {preview.ship_error}</span>
        : preview.ordered ? `«Заказано» в готовой продукции: ${preview.ordered.from} → ${preview.ordered.to} шт.` : `Строки готовой продукции по ${index} нет.`}</li>
      {preview.reserve && <li>Резерв ГРН строк {index} пересчитается следом.</li>}
      {journal && <li>В «Историю» проекта: «{journal}».</li>}
    </ul>
  </>;
}

/** «Дедлайн проекта»: было / станет / причина (обязательна: каждая правка срока — запись журнала с причиной). Пишется той
 *  же записью журнала «Дедлайн», что и раньше из вкладки «Журнал» и из плана, — план, список проектов и главная берут
 *  срок оттуда. */
export function DeadlineWindow({ project, current, close, saved }: {
  project: string; current: string | null | undefined; close: () => void; saved: () => Promise<void> | void;
}) {
  const [deadline, setDeadline] = useState(current ?? "");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [reasonError, setReasonError] = useState("");
  // Дата раньше сегодняшней (дата цеха): проект сразу «просрочен» — просим подтвердить вторым нажатием.
  const [pastAsked, setPastAsked] = useState(false);
  const today = shopToday();
  const past = Boolean(deadline) && deadline < today;
  const first = !current;  // срока ещё не было: «почему сдвинули» нечего спрашивать
  const changed = Boolean(deadline) && deadline !== (current ?? "");
  const why = reason.trim();
  async function submit() {
    if (busy || !changed) return;
    if (!first && !why) { setReasonError("Напишите, почему сдвинули срок — это попадёт в «Историю» проекта."); return; }
    if (past && !pastAsked) { setPastAsked(true); return; }
    setBusy(true); setError("");
    try {
      await kitsetsApi.journal(project, { kind: "deadline", text: why, deadline });
      await saved();
      close();
    } catch (reason) { setError(message(reason, "Дедлайн не записан")); }
    finally { setBusy(false); }
  }
  const was = current ? formatDay(current) : "не задан";
  return <ProjectWindow title={`Дедлайн · ${project}`} label="Дедлайн проекта" dirty={deadline !== (current ?? "") || Boolean(why)} busy={busy}
    close={close} onSubmit={() => void submit()}
    primary={{ label: busy ? "Сохраняю…" : changed ? `${pastAsked ? "Всё равно поставить" : "Поставить"} ${formatDay(deadline)}` : "Поставить дедлайн", disabled: !changed,
      hint: !changed ? "выберите новую дату" : undefined }}>
    <div className="pw-row">
      <div className="pw-narrow pw-was"><span className="pw-label">Было</span><strong>{was}</strong></div>
      <label>Станет<input type="date" data-autofocus="" aria-label="Станет" min={today} value={deadline} onChange={(event) => { setDeadline(event.target.value); setPastAsked(false); setError(""); }} /></label>
    </div>
    {past && <div className="error-banner" role="alert">Дата уже прошла — проект сразу станет просроченным.{pastAsked ? " Нажмите ещё раз, чтобы поставить всё равно." : ""}</div>}
    <label>{first ? "Откуда срок (необязательно)" : "Почему сдвинули"}<AutoTextarea aria-label={first ? "Откуда срок" : "Почему сдвинули"} aria-invalid={Boolean(reasonError)} aria-describedby="deadline-reason-error" maxRows={3}
      placeholder={first ? "например: по договору, из письма заказчика" : "например: заказчик перенёс приёмку"} value={reason} onChange={(value) => { setReason(value); setReasonError(""); }} />
      {reasonError && <span id="deadline-reason-error" className="pw-field-error" role="alert">{reasonError}</span>}</label>
    <ul className="pw-list">
      <li>«Осталось» в карточке, список проектов, производственный план и главная пересчитают срок.</li>
      <li>В «Историю» проекта: «Дедлайн {was} → {deadline ? formatDay(deadline) : "…"}{first ? (why ? ` · ${why}` : "") : ` · ${why || "…"}`}».</li>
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
    <label>Какие погрешности<AutoTextarea data-autofocus="" aria-label="Какие погрешности" maxRows={8} placeholder="Агент прочитает этот текст и исправит карту" value={text} onChange={setText} /></label>
    {error && <div className="error-banner" role="alert">{error}</div>}
  </ProjectWindow>;
}
