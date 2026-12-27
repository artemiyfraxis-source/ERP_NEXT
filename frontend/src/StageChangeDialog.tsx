import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, kitsetsApi, productionPlanApi } from "./api";
import type { KbProgressChanges, KbProgressField, KbProgressState, StageCloseItem, StageKeepItem, StageNotReadyItem, StagePreview, StageWorkedConflict } from "./api";
import { AutoTextarea } from "./AutoTextarea";
import { ProjectWindow } from "./ProjectWindow";

export const STAGE_AUTO = "авто";

/** Подпись выбранного этапа: «авто» — «Авто (по фактам)». */
export function stageValueLabel(value: string) {
  return value === STAGE_AUTO ? "Авто (по фактам)" : value;
}

function failure(reason: unknown, fallback: string) {
  return reason instanceof Error && reason.message ? reason.message : fallback;
}

const CLOSE_GROUPS: Array<{ kind: string; title: string }> = [
  { kind: "kit_request", title: "Заявки на комплектацию" },
  { kind: "task", title: "Задания цеха" },
  { kind: "reserve", title: "Резервы техкарты" },
];
const RESERVE_POSITIONS = /\s*·\s*снимается резерв с (\d+) поз\./;
const OPEN_LIMIT = 4;

/** Подпись закрываемой заявки приходит с хвостом «· снимается резерв с N поз.» — хвост уходит в итог группы. */
function closeGroup(items: StageCloseItem[], kind: string) {
  const rows = items.filter((item) => item.kind === kind).map((item) => {
    const match = RESERVE_POSITIONS.exec(item.label);
    return { id: item.id, label: item.label.replace(RESERVE_POSITIONS, ""), positions: match ? Number(match[1]) : 0 };
  });
  return { rows, positions: rows.reduce((sum, row) => sum + row.positions, 0) };
}

function ClosePart({ items }: { items: StageCloseItem[] }) {
  return <ul className="stage-cascade-list" aria-label="Будет закрыто">
    {CLOSE_GROUPS.map(({ kind, title }) => {
      const { rows, positions } = closeGroup(items, kind);
      if (rows.length === 0) return null;
      const head = <><b>{title}: {rows.length}</b>{positions > 0 && <span className="muted"> (вернётся резерв {positions} поз.)</span>}</>;
      return <li key={kind}>
        <details open={rows.length <= OPEN_LIMIT}>
          <summary>{head}</summary>
          <ul>{rows.map((row) => <li key={row.id}>{row.label}</li>)}</ul>
        </details>
      </li>;
    })}
  </ul>;
}

/** 409 смены этапа со списком: задания с выполненной работой (сервер ждёт `confirm_cancel`) и/или КБ, не готовые к «ОТК»
 *  (`confirm_not_ready`). */
function workedConflict(reason: unknown): StageWorkedConflict | null {
  const detail = reason instanceof ApiError && reason.status === 409 ? reason.detail as Partial<StageWorkedConflict> | undefined : undefined;
  if (detail?.code !== "worked_tasks" && detail?.code !== "not_ready") return null;
  return Array.isArray(detail.tasks) ? detail as StageWorkedConflict : null;
}

/** КБ, не готовые к «ОТК»: из предпросмотра, а если он их не показал — из 409. */
function notReadyRows(preview: StagePreview | null, conflict: StageWorkedConflict | null): StageNotReadyItem[] {
  const shown = preview?.not_ready ?? [];
  return shown.length > 0 ? shown : conflict?.not_ready ?? [];
}

function NotReadyPart({ rows }: { rows: StageNotReadyItem[] }) {
  return <table className="stage-dialog-kbs stage-dialog-ready" aria-label="КБ, не готовые к ОТК">
    <thead><tr><th>КБ</th><th>Изделие</th><th className="num" title="Годные последней операции">Сделано (посл. операция)</th><th className="num">Тираж</th><th className="num">В коробках</th></tr></thead>
    <tbody>{rows.map((row) => <tr key={row.item_index}>
      <th scope="row">{row.label || row.item_index}</th><td>{row.name || "—"}</td>
      <td className="num">{row.made}</td><td className="num">{row.planned}</td><td className="num">{row.boxed}</td>
    </tr>)}</tbody>
  </table>;
}

/** «ПЗ-0083 · Жгут (операции: 12 шт сдано, коробки: 2)» — задание с выполненной работой в подтверждении. */
function workedLines(preview: StagePreview | null, conflict: StageWorkedConflict | null) {
  const flagged = (preview?.close ?? []).filter((item) => item.kind === "task" && item.worked);
  if (flagged.length > 0) return flagged.map((item) => ({ id: item.id, text: `${item.label.replace(/^Задание\s+/, "")} (${item.work ?? ""})` }));
  return (conflict?.tasks ?? []).map((task) => ({ id: task.id, text: `${[task.number, task.name].filter(Boolean).join(" · ")} (${task.work})` }));
}

function KeepPart({ items }: { items: StageKeepItem[] }) {
  return <details className="stage-cascade-keep" open={items.length <= OPEN_LIMIT}>
    <summary>Остаётся как есть (переносу не мешает): {items.length}</summary>
    <ul>{items.map((item, index) => <li key={`${item.label}-${index}`}>{item.label}<span className="muted"> — {item.reason}</span></li>)}</ul>
  </details>;
}

/** Подтверждение ручной смены этапа — одно окно для карточки проекта, строки КБ и «Производственного плана».
 *  Сначала предпросмотр с сервера (по каждой КБ «было → станет», пропущенные этапы, что смена не трогает),
 *  потом запись; назад — только с причиной. */
type StageDialogProps = {
  project: string;
  /** Пусто — весь проект, иначе одна КБ. */
  kb?: string;
  /** Этап, с которого меняем (то, что видно на экране сейчас). */
  current: string;
  value: string;
  loadPreview: () => Promise<StagePreview>;
  /** `previewToken` — из предпросмотра: изменилось закрываемое с тех пор → сервер ответит 409. `confirmCancel` —
   *  человек подтвердил отмену заданий с выполненной работой (без него сервер отвечает 409 со списком).
   *  `confirmNotReady` — перевод в «ОТК», хотя не всё сделано / не всё в коробках (иначе 409 `not_ready`). */
  apply: (reason: string, previewToken: string, confirmCancel: boolean, confirmNotReady: boolean) => Promise<void>;
  onClose: () => void;
  progressOnly?: false;
};

type KbProgressDialogProps = {
  project: string;
  kb: string;
  progressOnly: true;
  loadProgress: () => Promise<KbProgressState>;
  applyProgress: (changes: KbProgressChanges, sequence: number, run: number) => Promise<KbProgressState>;
  onClose: () => void;
};

export function StageChangeDialog(props: StageDialogProps | KbProgressDialogProps) {
  return props.progressOnly ? <KbProgressDialog {...props} /> : <StageDialog {...props} />;
}

function StageDialog({ project, kb = "", current, value, loadPreview, apply, onClose }: StageDialogProps) {
  const [preview, setPreview] = useState<StagePreview | null>(null);
  const [loadError, setLoadError] = useState("");
  const [error, setError] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  // Отмена заданий с выполненной работой — только с отметкой человека; 409 со списком — та же отметка.
  const [confirmed, setConfirmed] = useState(false);
  const [readyConfirmed, setReadyConfirmed] = useState(false);
  const [conflict, setConflict] = useState<StageWorkedConflict | null>(null);
  const loader = useRef(loadPreview);
  loader.current = loadPreview;

  const load = useCallback(async () => {
    setPreview(null); setLoadError(""); setConfirmed(false); setReadyConfirmed(false);
    try { setPreview(await loader.current()); }
    catch (cause) { setLoadError(failure(cause, "Предпросмотр не получен")); }
  }, []);
  useEffect(() => { setConflict(null); void load(); }, [load, project, kb, value]);

  const worked = workedLines(preview, conflict);
  const notReady = notReadyRows(preview, conflict);
  const needReason = Boolean(preview?.reason_required);
  // Закрытый («Отменён») проект: смена этапа прежде всего возвращает его в работу — применять есть что, даже когда
  // этапы КБ остаются прежними (сервер пишет «Отменён → в работе»).
  const reopening = Boolean(preview?.terminal);
  const blocked = !preview || Boolean(preview.error) || (preview.direction === "none" && !reopening) || (needReason && !reason.trim())
    || (worked.length > 0 && !confirmed) || (notReady.length > 0 && !readyConfirmed);

  async function submit() {
    if (busy || blocked) return;
    setBusy(true); setError("");
    const flagged = (preview?.close ?? []).some((item) => item.worked) || (preview?.not_ready ?? []).length > 0;
    // Токен 409 — когда список пришёл только с отказом (предпросмотр его не показал).
    const token = !flagged && conflict ? conflict.preview_token : preview?.preview_token ?? "";
    try { await apply(reason.trim(), token, worked.length > 0 && confirmed, notReady.length > 0 && readyConfirmed); }
    catch (cause) {
      const refused = workedConflict(cause);
      // Задания с выполненной работой — то же подтверждение со списком; иначе этапы могли измениться (409):
      // показываем ответ сервера. Предпросмотр перечитываем в обоих случаях.
      setConflict(refused);
      if (!refused) setError(failure(cause, "Этап не изменён"));
      void load();
    } finally { setBusy(false); }
  }

  // Закрываемое и остающееся показывают свои разделы; построчные тексты КБ — только от сервера без них.
  const note = preview?.cascade_note ?? "";
  const warnings = preview ? [...new Set([
    ...preview.warnings.filter((text) => text !== note),
    ...preview.kbs.filter((item) => item.close === undefined && item.keep === undefined).flatMap((item) => item.warnings),
  ])] : [];
  const closing = preview?.close ?? [];
  const keeping = preview?.keep ?? [];
  const closeCount = preview?.totals?.close ?? closing.length;
  const forward = preview?.direction === "forward";
  // Возврат закрытого проекта — одно действие одним словом: «Вернуть проект в работу»; этап — строкой пояснения.
  const title = reopening ? `Этап после возврата: ${stageValueLabel(value)}` : `${current || "—"} → ${stageValueLabel(value)}`;
  const heading = reopening ? "Вернуть проект в работу" : "Смена этапа";

  const hint = needReason && !reason.trim() ? "нужна причина" : worked.length > 0 && !confirmed ? "подтвердите отмену заданий"
    : notReady.length > 0 && !readyConfirmed ? "подтвердите перевод в ОТК" : !preview ? "считаю, что изменится" : preview.direction === "none" && !reopening ? "этап не меняется" : undefined;
  const verb = forward && closeCount > 0 ? `Сменить этап и закрыть ${closeCount}` : reopening ? "Вернуть в работу" : "Сменить этап";
  return <ProjectWindow title={`${heading} · ${project}${kb ? ` · ${kb}` : ""}`} label={heading} size="m" busy={busy} close={onClose}
    dirty={Boolean(reason.trim()) || confirmed || readyConfirmed} onSubmit={() => void submit()} primary={{ label: verb, disabled: blocked, hint }}>
      <div className="stage-dialog-change" aria-label="Что меняется">{title}</div>
      {!preview && !loadError && <div className="empty">Загрузка…</div>}
      {loadError && <div className="error-banner" role="alert">{loadError}</div>}
      {preview?.error && <div className="error-banner" role="alert">{preview.error}</div>}
      {preview && <div className="stage-dialog-body">
        {preview.kbs.length > 0 && <table className="stage-dialog-kbs" aria-label="Что станет с КБ"><thead><tr><th>КБ</th><th>Было</th><th>Станет</th><th>Примечание</th></tr></thead>
          <tbody>{preview.kbs.map((item) => <tr key={item.kb} className={item.change ? "" : "stage-keep"}>
            <th scope="row">{item.label || item.kb}</th>
            <td>{item.from || "—"}</td>
            <td>{item.change ? <b>{item.to}</b> : <span className="muted">{item.to || "—"}</span>}</td>
            <td>{item.skipped.length > 0 && <span className="stage-skipped">пропущены: {item.skipped.join(", ")}</span>}
              {item.note && <span className="muted">{item.note}</span>}</td>
          </tr>)}</tbody></table>}
        {/* У закрытого проекта «Без изменений» неправда: что он вернётся в работу, говорит предупреждение сервера. */}
        {preview.direction === "none" && !preview.error && !reopening && <div className="page-sub">{preview.message || "Без изменений."}</div>}
        {warnings.length > 0 && <div className="warning-inline stage-dialog-warn" role="status"><ul>{warnings.map((text) => <li key={text}>{text}</li>)}</ul></div>}
        {worked.length > 0 && <div className="warning-inline stage-dialog-warn" role="alert" aria-label="Задания с выполненной работой">
          <b>Будут отменены задания с выполненной работой:</b>
          <ul>{worked.map((item) => <li key={item.id}>{item.text}</li>)}</ul>
          <div>Чтобы задания остались, выберите «ОТК» — изделия пойдут в ОТК по коробкам.</div>
          <label className="inline-check"><input type="checkbox" checked={confirmed} disabled={busy}
            onChange={(event) => setConfirmed(event.target.checked)} /> Отменить задания с выполненной работой</label>
        </div>}
        {notReady.length > 0 && <div className="warning-inline stage-dialog-warn" role="alert" aria-label="КБ, не готовые к ОТК">
          <b>Не всё сделано для ОТК:</b>
          <NotReadyPart rows={notReady} />
          <label className="inline-check"><input type="checkbox" checked={readyConfirmed} disabled={busy}
            onChange={(event) => setReadyConfirmed(event.target.checked)} /> Перевести в ОТК, хотя не всё сделано</label>
        </div>}
        {(closing.length > 0 || keeping.length > 0 || note || (forward && closing.length === 0)) && <div className="stage-cascade">
          {closing.length > 0 && <section><h3>Будет закрыто</h3><ClosePart items={closing} /></section>}
          {forward && closing.length === 0 && <div className="page-sub">Меняется только этап, остальное не трогаем.</div>}
          {note && <div className="page-sub">{note}</div>}
          {keeping.length > 0 && <section className="muted"><KeepPart items={keeping} /></section>}
        </div>}
        <label className="wide">{needReason ? "Причина (обязательно: этап назад)" : "Причина (необязательно)"}
          <AutoTextarea aria-label="Причина смены этапа" autoFocus value={reason} onChange={setReason} maxRows={4}
            placeholder={needReason ? "почему возвращаем этап" : "например: сделали вживую, пропустили набор"} />
        </label>
      </div>}
      {error && <div className="error-banner" role="alert">{error}</div>}
  </ProjectWindow>;
}

const PROGRESS_FIELDS: Array<[KbProgressField, string]> = [["started", "Начато"], ["done", "Готово"], ["qc", "На ОТК"], ["passed", "ОТК прошло"]];

function KbProgressDialog({ project, kb, loadProgress, applyProgress, onClose }: KbProgressDialogProps) {
  const [state, setState] = useState<KbProgressState | null>(null);
  const [inputs, setInputs] = useState<Record<KbProgressField, string>>({ started: "", done: "", qc: "", passed: "" });
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  // Итог последней записи: «Сохранено: Начато 10» — до следующей правки полей.
  const [saved, setSaved] = useState("");
  const loader = useRef(loadProgress);
  loader.current = loadProgress;
  function show(result: KbProgressState) {
    setState(result);
    setInputs({ started: String(result.counts.started ?? ""), done: String(result.counts.done ?? ""), qc: String(result.counts.qc ?? ""), passed: String(result.counts.passed ?? "") });
  }
  useEffect(() => {
    let active = true;
    setState(null); setError("");
    loader.current().then((result) => { if (active) show(result); }).catch((reason) => {
      if (active) setError(failure(reason, "Количества не получены"));
    });
    return () => { active = false; };
  }, [project, kb]);

  const changes: KbProgressChanges = {};
  let validation = "";
  for (const [field, label] of PROGRESS_FIELDS) {
    const text = inputs[field].trim();
    if (!text && state?.counts[field] == null) continue;
    if (!/^\d+$/.test(text) || !Number.isSafeInteger(Number(text)) || state?.run == null || Number(text) > state.run) {
      validation = `${label} — целое число от 0 до тиража КБ (${state?.run ?? "—"}).`;
      break;
    }
    if (state && Number(text) !== state.counts[field]) changes[field] = Number(text);
  }
  const predicted = { ...state?.counts, ...changes };
  const notices: string[] = [];
  if (state && !validation) {
    for (let index = PROGRESS_FIELDS.length - 1; index >= 0; index--) {
      const [field] = PROGRESS_FIELDS[index], value = changes[field];
      if (value == null || value <= (state.counts[field] ?? 0)) continue;
      for (const [earlier, label] of PROGRESS_FIELDS.slice(0, index)) {
        if (predicted[earlier] == null || predicted[earlier]! < value) {
          notices.push(`${label}: ${predicted[earlier] ?? "—"} → ${value} (поднято автоматически).`);
          predicted[earlier] = value;
        }
      }
    }
  }
  const warnings: string[] = [];
  const known = PROGRESS_FIELDS.filter(([field]) => predicted[field] != null);
  for (let index = 1; index < known.length; index++) {
    const [earlier, firstLabel] = known[index - 1], [later, secondLabel] = known[index];
    if (predicted[later]! > predicted[earlier]!) warnings.push(`${secondLabel}: ${predicted[later]} больше «${firstLabel}»: ${predicted[earlier]}.`);
  }
  const changed = Object.keys(changes).length > 0;
  const disabled = busy || !state || state.run == null || Boolean(state.unavailable || validation) || !changed;
  async function submit() {
    if (disabled || !state || state.run == null) return;
    setBusy(true); setError(""); setSaved("");
    try {
      const result = await applyProgress(changes, state.sequence, state.run);
      show(result);
      setSaved(`Сохранено: ${PROGRESS_FIELDS.filter(([field]) => field in changes).map(([field, label]) => `${label} ${result.counts[field] ?? changes[field]}`).join(", ")}.`);
    } catch (cause) {
      setError(failure(cause, "Количества не сохранены"));
      try { show(await loader.current()); }
      catch (reloadError) { setError(`${failure(cause, "Количества не сохранены")} · ${failure(reloadError, "Не удалось обновить количества")}`); }
    } finally { setBusy(false); }
  }
  const messages = [...new Set([...(state?.warnings ?? []), ...(changed ? notices : state?.notices ?? []), ...warnings])];
  return <ProjectWindow title={`Количества · ${project} · ${kb}`} label="Количества КБ" busy={busy} close={onClose} dirty={changed}
    onSubmit={() => void submit()} primary={{ label: busy ? "Сохраняю…" : "Сохранить количества", disabled, hint: validation && !state?.unavailable ? "поправьте числа" : !changed && state ? "ничего не изменено" : undefined }}>
      {!state && !error && <div className="empty">Загрузка…</div>}
      {state && <div className="stage-dialog-body">
        <div className="page-sub">Тираж КБ: {state.run ?? "—"}</div>
        {state.unavailable && <div className="warning-inline">{state.unavailable}</div>}
        <div className="form-grid">
          {PROGRESS_FIELDS.map(([field, label]) => <label key={field}>{label}
            {/* На время записи — только чтение, не disabled: фокус остаётся в окне, Esc его закрывает. */}
            <input aria-label={label} inputMode="numeric" value={inputs[field]} readOnly={busy} disabled={Boolean(state.unavailable)}
              onChange={(event) => { setSaved(""); setInputs({ ...inputs, [field]: event.target.value }); }} />
          </label>)}
        </div>
        {saved && !changed && <div className="success-banner" role="status">{saved}</div>}
        {messages.length > 0 && <div className="warning-inline" role="status"><ul>{messages.map((message) => <li key={message}>{message}</li>)}</ul></div>}
        {validation && !state.unavailable && <div className="error-banner" role="alert">{validation}</div>}
      </div>}
      {error && <div className="error-banner" role="alert">{error}</div>}
  </ProjectWindow>;
}

/** Что отмена проекта не закрывает (`open` предпросмотра этапа «Отменён»): строка — номер, КБ, состояние, резерв. */
interface LeftOpenItem { kind: string; id: string; label: string }

const OPEN_GROUPS: Array<{ kind: string; title: string; where: string }> = [
  { kind: "kit_request", title: "Заявки на комплектацию", where: "отменить — «Комплектация и выдача»" },
  { kind: "reserve", title: "Резерв ГРН по спецификации", where: "снять — «Спецификация» проекта" },
  { kind: "task", title: "Задания цеха", where: "отменить — «Ресурсное планирование»" },
  { kind: "shipment", title: "Отправки, которые не уехали", where: "отменить — «Приёмка с производства»" },
];

/** null — сервер списка не дал (старый ответ). Карточка проекта открыта не всем, кому открыт план: им отвечает план. */
async function loadLeftOpen(project: string, value: string): Promise<LeftOpenItem[] | null> {
  const preview = await kitsetsApi.stagePreview(project, value).catch((reason: unknown) => {
    if (reason instanceof ApiError && (reason.status === 403 || reason.status === 404)) return productionPlanApi.stagePreview(project, value);
    throw reason;
  }) as StagePreview & { open?: LeftOpenItem[] };
  return Array.isArray(preview?.open) ? preview.open : null;
}

function LeftOpenPart({ items }: { items: LeftOpenItem[] | null | undefined }) {
  if (items === undefined) return <div className="page-sub" role="status">Смотрю, что останется открытым…</div>;
  if (items === null) return <div className="page-sub" role="status">Что останется открытым, прочитать не удалось — после отмены проверьте «Комплектация и выдача», «Ресурсное планирование» и «Приёмка с производства».</div>;
  if (!items.length) return <div className="page-sub" role="status">Открытых заявок на комплектацию, резерва, заданий цеха и не уехавших отправок у проекта нет.</div>;
  return <div className="warning-inline" role="status" aria-label="Останется открытым"><div className="stage-cascade"><section>
    <h3>Отмена это не закроет — закройте сами:</h3>
    <ul className="stage-cascade-list">{OPEN_GROUPS.map(({ kind, title, where }) => {
      const rows = items.filter((item) => item.kind === kind);
      return rows.length > 0 && <li key={kind}><details open={rows.length <= OPEN_LIMIT}>
        <summary><b>{title}: {rows.length}</b> <span className="muted">({where})</span></summary>
        <ul>{rows.map((row) => <li key={row.id}>{row.label}</li>)}</ul>
      </details></li>;
    })}</ul>
  </section></div></div>;
}

/** Закрытие проекта («Отменён») — только через это окно: подтверждение и обязательная причина, она уходит в журнал
 *  проекта («Статус проекта · Отменён — причина»). Вернуть проект — «Вернуть в работу» в меню статуса. */
export function ProjectCloseDialog({ project, value, apply, onClose }: {
  project: string;
  /** Конечный статус: «Отменён». */
  value: string;
  apply: (reason: string) => Promise<void>;
  onClose: () => void;
}) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [leftOpen, setLeftOpen] = useState<LeftOpenItem[] | null | undefined>(undefined);
  useEffect(() => {
    let live = true;
    setLeftOpen(undefined);
    loadLeftOpen(project, value).catch(() => null).then((items) => { if (live) setLeftOpen(items); });
    return () => { live = false; };
  }, [project, value]);
  const action = value === "Отменён" ? "Отменить проект" : `Закрыть проект: ${value}`;

  async function submit() {
    if (busy || !reason.trim()) return;
    setBusy(true); setError("");
    try { await apply(reason.trim()); }
    catch (cause) { setError(failure(cause, "Проект не закрыт")); }
    finally { setBusy(false); }
  }

  const verb = value === "Отменён" ? `Отменить проект ${project}` : `Закрыть проект ${project}: ${value}`;
  return <ProjectWindow title={`${action} ${project}?`} label={`${action} ${project}`} busy={busy} close={onClose} dirty={Boolean(reason.trim())}
    onSubmit={() => void submit()} primary={{ label: busy ? "Закрываю…" : verb, disabled: !reason.trim(), hint: "нужна причина", danger: true }}>
      <div className="page-sub">Проект уйдёт в «Закрытые». Вернуть его можно в меню статуса: «Вернуть в работу».</div>
      <LeftOpenPart items={leftOpen} />
      <div className="stage-dialog-body">
        <label className="wide">Причина (обязательно)
          <AutoTextarea aria-label="Причина отмены проекта" data-autofocus="" value={reason} onChange={setReason} maxRows={4} readOnly={busy}
            placeholder="например: заказчик отказался от заказа" />
        </label>
      </div>
      {error && <div className="error-banner" role="alert">{error}</div>}
  </ProjectWindow>;
}
