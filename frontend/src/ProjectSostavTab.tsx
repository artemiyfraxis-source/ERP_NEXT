import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { createPortal } from "react-dom";
import {
  ApiError,
  harnessApi,
  kitsetsApi,
  type KitsetAssembly,
  type KitsetDocument,
  type KitsetCard,
  type KitsetExclusion,
} from "./api";
import { formatDate, formatMoment, formatNumber, NBSP, toNumber } from "./format";
import { KD_ACCEPT } from "./kdFiles";
import { KdFilesWindow, kdCount, kdCountLabel, kdFileName, kdHasDrawingToo, kdOpens, KD_WORD, OpenKdButton } from "./KdFilesWindow";
import { ReviewDefectsWindow, RunChangeWindow } from "./ProjectEditWindows";
import type { ProjectNow, ProjectNowKb, RunSaved } from "./projectsApi";
import { focusFirstMenuItem, menuArrowKeys } from "./ProjectStatus";
import { StageChangeDialog, STAGE_AUTO } from "./StageChangeDialog";
import { goToSection, message, readFileBase64 } from "./projectsShared";
import { ProjectWindow } from "./ProjectWindow";
import { StatusChip } from "./StatusChip";
import { statusTone, type Tone } from "./statusTone";

/** Кто, когда и почему снял КБ с заказа — одной строкой: «Петрова А., 10.12.2026 14:30 — заказчик убрал позицию». */
export function exclusionText(excluded: KitsetExclusion) {
  return [excluded.who, formatMoment(excluded.at)].filter(Boolean).join(", ") + (excluded.reason ? ` — ${excluded.reason}` : "");
}

/** Метка «снята с заказа» рядом с зачёркнутым названием КБ: кто, когда и почему — в подсказке и по фокусу (читалка). */
export function ExcludedMark({ index, excluded }: { index: string; excluded: KitsetExclusion }) {
  const text = `${index} снята с заказа: ${exclusionText(excluded)}`;
  return <span className="kb-off-mark" tabIndex={0} title={text} aria-label={text}>снята с заказа</span>;
}

/** «Снять с заказа…» / «Вернуть в заказ…» одной КБ (владелец 10.12.2026, 663К.3 КБ4). Отказ сервера (что отменить
 *  сначала) — в окне как есть, окно остаётся; 409 — «обновите карточку» с кнопкой обновления. */
export function KbOrderWindow({ project, assembly, version, close, reload, done }: {
  project: string; assembly: KitsetAssembly; version: number; close: () => void; reload: () => Promise<void>;
  done: (text: string, reserveError: string) => void;
}) {
  const excluded = assembly.excluded ?? null;
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [stale, setStale] = useState(false);
  const verb = excluded ? "Вернуть в заказ" : "Снять с заказа";
  async function submit() {
    if (busy || (!excluded && !reason.trim())) return;
    setBusy(true); setError(""); setStale(false);
    try {
      const result = excluded
        ? await kitsetsApi.restoreKb(project, assembly.index, version)
        : await kitsetsApi.excludeKb(project, assembly.index, reason.trim(), version);
      done(excluded ? `${assembly.index} возвращена в заказ.` : `${assembly.index} снята с заказа.`, result.reserve_error || "");
    } catch (failure) {
      setStale(failure instanceof ApiError && failure.status === 409);
      setError(message(failure, excluded ? "КБ не возвращена" : "КБ не снята"));
      setBusy(false);
    }
  }
  async function refresh() {
    setBusy(true);
    try { await reload(); setStale(false); setError(""); }
    finally { setBusy(false); }
  }
  const what = `${assembly.index} «${assembly.name}»${assembly.run ? `, ${assembly.run} шт` : ""}`;
  return <ProjectWindow title={`${verb} ${assembly.index} · ${project}`} label={`${verb} ${assembly.index}`} busy={busy} close={close}
    dirty={!excluded && Boolean(reason.trim())} onSubmit={() => void submit()}
    primary={{ label: busy ? (excluded ? "Возвращаю…" : "Снимаю…") : verb, disabled: !excluded && !reason.trim(), hint: "укажите причину" }}>
    {excluded
      ? <>
        <p className="page-sub">{what} — снята с заказа: {exclusionText(excluded)}.</p>
        <p className="page-sub">КБ вернётся в заказ: её снова можно отправить на комплектацию, планировать и запускать.</p>
      </>
      : <>
        <p className="page-sub">{what}. КБ не будет отправляться на комплектацию, планироваться и запускаться; её можно вернуть.</p>
        <label>Причина
          <textarea data-autofocus="" rows={2} maxLength={1000} value={reason} aria-required="true" placeholder="почему КБ больше не нужна"
            onChange={(event) => { setReason(event.target.value); setError(""); setStale(false); }} />
        </label>
      </>}
    {error && <div className="error-banner" role="alert">{error}
      {stale && <> <button type="button" className="secondary small" disabled={busy} onClick={() => void refresh()}>Обновить карточку</button></>}
    </div>}
  </ProjectWindow>;
}

/** Последняя КБ заказа не снимается: проект закрывают этапом «Отменён» (как пишет и сервер). */
export const LAST_KB_HINT = "Это последняя КБ — отмените проект: этап ▾ → «Отменён»";

const REVIEW_TONE: Record<string, string> = { "проверена": "ok", "с погрешностями": "danger", "не проверена": "warn" };

const count = (value: string | number | null | undefined) => toNumber(String(value ?? "")) ?? 0;
const dash = <span className="muted">—</span>;

/** Число-ссылка туда, откуда оно взялось; ноль и пусто — «—» без перехода. */
function NumberLink({ value, go, title }: { value: string | number | null | undefined; go?: () => void; title?: string }) {
  if (!count(value)) return dash;
  const text = formatNumber(value!);
  return go ? <button type="button" className="link-button now-link" title={title} onClick={go}>{text}</button> : <>{text}</>;
}

/** Слово колонки «Комплектация» — от сервера (`project_now.kit_word`, слово лестницы этапов); здесь только цвет. */
const KIT_TONE: Record<string, Tone> = {
  "набрана": "success", "набрана · отмечено вручную": "success", "не отправлена": "warning", "остаток закрыт": "danger",
};

/** Количества, внесённые вручную, под этапом: только известные — «начато 30 · готово 12 · на ОТК 5»; правит их «Количества». */
function progressText(assembly: KitsetAssembly) {
  const counts = assembly.stage?.progress?.counts;
  return counts ? ([["начато", counts.started], ["готово", counts.done], ["на ОТК", counts.qc], ["ОТК прошло", counts.passed]] as const)
    .filter(([, value]) => value !== null && value !== undefined).map(([name, value]) => `${name} ${formatNumber(value)}`.replace(/ /g, NBSP)).join(" · ") : "";
}

type RowAction = { label: string; run: () => void; danger?: boolean; muted?: boolean; line?: boolean };

/** «⋯» строки КБ: всё, что делают с одной КБ. Список — порталом поверх таблицы с прокруткой: она бы его обрезала. */
function RowMenu({ index, items }: { index: string; items: RowAction[] }) {
  const [place, setPlace] = useState<CSSProperties | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const close = (back = false) => { setPlace(null); if (back) button.current?.focus(); };
  function open() {
    const at = button.current!.getBoundingClientRect();
    setPlace({ position: "fixed", visibility: "hidden", left: "auto", right: Math.max(8, window.innerWidth - at.right), top: at.bottom + 4 });
  }
  useLayoutEffect(() => {
    if (!place || place.visibility !== "hidden" || !button.current || !list.current) return;
    const at = button.current.getBoundingClientRect();
    const height = list.current.offsetHeight;
    // У нижнего края окна список встаёт над кнопкой, а если и там не помещается — прижимается к краю.
    const below = at.bottom + 4 + height <= window.innerHeight - 8;
    setPlace({ ...place, visibility: undefined, top: below ? at.bottom + 4 : Math.max(8, Math.min(at.top - 4 - height, window.innerHeight - 8 - height)) });
  }, [place]);
  const shown = Boolean(place) && place?.visibility !== "hidden";
  useEffect(() => {
    if (!shown) return;
    focusFirstMenuItem(list.current);
    const outside = (event: Event) => { const at = event.target as Node; if (!list.current?.contains(at) && !button.current?.contains(at)) setPlace(null); };
    const moved = (event: Event) => { if (!list.current?.contains(event.target as Node)) setPlace(null); };
    document.addEventListener("mousedown", outside);
    window.addEventListener("scroll", moved, true);
    window.addEventListener("resize", moved);
    return () => { document.removeEventListener("mousedown", outside); window.removeEventListener("scroll", moved, true); window.removeEventListener("resize", moved); };
  }, [shown]);
  if (!items.length) return null;
  return <>
    <button type="button" ref={button} className="secondary small kb-menu-button" aria-haspopup="menu" aria-expanded={Boolean(place)}
      aria-label={`Действия с ${index}`} title={`Действия с ${index}`} onClick={() => (place ? close() : open())}>⋯</button>
    {place && createPortal(<div className="more-menu-list kb-menu" role="menu" aria-label={`Действия с ${index}`} ref={list} style={place}
      onKeyDown={(event) => {
        if (event.key === "Escape" || event.key === "Tab") { event.preventDefault(); event.stopPropagation(); close(true); return; }
        menuArrowKeys(list.current, event);
      }}>
      {items.map((item) => <button key={item.label} type="button" role="menuitem" className={[item.danger && "kb-menu-danger", item.line && "kb-menu-line"].filter(Boolean).join(" ") || undefined}
        onClick={() => { close(true); item.run(); }}>{item.muted ? <span className="muted">{item.label}</span> : item.label}</button>)}
    </div>, document.body)}
  </>;
}

/** Одна таблица КБ проекта — «Где сейчас» (обход 26.12.2026): этап, комплектация, ТК и количества в одной строке, действия над КБ —
 *  в ячейках и в «⋯». `now` ещё не прочитан или не прочитался — колонок с числами разделов нет, состав и действия на месте. */
export function KbTable({ card, now, canEdit, canGen, reload, setNote, setError, setWarning, openGen, openTc, openDrawing, toShipment }: {
  card: KitsetCard; now: ProjectNow | null; canEdit: boolean; canGen: boolean; reload: () => Promise<void>; setNote: (text: string) => void;
  setError: (text: string) => void; setWarning: (text: string) => void;
  openGen: (index: string) => void; openTc: (index: string) => void; openDrawing: (index: string) => void;
  toShipment: (index: string, sent: boolean) => () => void;
}) {
  const [runPick, setRunPick] = useState<KitsetAssembly | null>(null);
  const [defectsPick, setDefectsPick] = useState<KitsetAssembly | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const kdIndex = useRef("");
  // Окно списка КД одной КБ и окно «эту КБ снять нельзя» (причина — в окне, а не в подсказке: на планшете наведения нет).
  const [kdPick, setKdPick] = useState<string | null>(null);
  const [lastKbInfo, setLastKbInfo] = useState(false);
  const [stagePick, setStagePick] = useState<{ assembly: KitsetAssembly; value: string } | null>(null);
  const [progressPick, setProgressPick] = useState<string | null>(null);
  const [orderPick, setOrderPick] = useState<string | null>(null);
  // Подтверждение необратимого в окне ERP (не браузерное): что произойдёт и красная кнопка с глаголом.
  const [ask, setAsk] = useState<{ title: string; text: string; verb: string; run: () => Promise<void> } | null>(null);
  const liveCount = card.assemblies.filter((item) => !item.excluded).length;
  const kdAssembly = kdPick ? card.assemblies.find((item) => item.index === kdPick) ?? null : null;
  const orderAssembly = orderPick ? card.assemblies.find((item) => item.index === orderPick) ?? null : null;
  async function applyKbStage(assembly: KitsetAssembly, value: string, reason: string, previewToken: string, confirmCancel: boolean, confirmNotReady: boolean) {
    const result = await kitsetsApi.mark(card.project, { kb: assembly.index, kind: "stage", value, text: "", reason, preview_token: previewToken, ...(confirmCancel ? { confirm_cancel: true } : {}), ...(confirmNotReady ? { confirm_not_ready: true } : {}) });
    setStagePick(null);
    setNote(result.msg || `${assembly.index}: этап — ${value === STAGE_AUTO ? "по фактам" : value}`);
    await reload();
  }

  /** Тираж КБ вручную (владелец 02.12.2026, 115К.5) — окном «Изменить тираж» (ревью #1343): окно показывает
      предпросмотр сервера, сохраняет и при сбое «следом» предлагает пересчёт тем же тиражом; карточка пишет итог. */
  async function runSaved(res: RunSaved) {
    setError(""); setWarning("");
    const kit = res.kit?.changed ? `; заявка на комплектацию ${res.kit.no} — ${res.kit.status}` : "";
    setNote(res.run_from === res.run ? `${res.index}: пересчёт по тиражу ${res.run}${kit}` : `${res.index}: тираж ${res.run_from} → ${res.run}${kit}`);
    setWarning([
      res.ship_error && `«Заказано» не обновлено: ${res.ship_error}`,
      res.kit_error && `Заявка на комплектацию не изменена: ${res.kit_error}`,
      res.kit?.note && `Заявка на комплектацию ${res.kit.no}: ${res.kit.note}`,
      res.reserve_error && `Резерв ГРН пересчитан не полностью: ${res.reserve_error}`,
    ].filter(Boolean).join(" "));
    await reload();
  }

  /** Проверка ТК; погрешности описывают в окне. */
  async function markKb(assembly: KitsetAssembly, value: string) {
    if (value === "с погрешностями") { setDefectsPick(assembly); return; }
    try {
      await kitsetsApi.mark(card.project, { kb: assembly.index, kind: "tcReview", value, text: "" });
      setNote(`${assembly.index}: ТК ${value}`);
      await reload();
    } catch (reason) { setError(message(reason, "Отметка не записана")); }
  }

  const pickFile = (index: string) => { kdIndex.current = index; fileRef.current?.click(); };

  async function upload(file: File | undefined) {
    const index = kdIndex.current;
    if (!file || !index) return;
    setNote(`Загружаю ${file.name}…`);
    try {
      const { res } = await kitsetsApi.addDocument(card.project, {
        index, file_name: file.name, content_type: file.type || "application/octet-stream",
        content_b64: await readFileBase64(file),
      });
      setNote(`${index}: КД приложена — ${res.name}`);
      await reload();
    } catch (reason) { setError(message(reason, "КД не приложена")); }
  }

  // Привязанный чертёж жгута не удаляется: «Отвязать» оставляет его в КД позиции отвязанным, «Вернуть» привязывает обратно,
  // «Удалить» стирает только отвязанный.
  async function unlinkHarness(index: string) {
    try { await harnessApi.unlink(card.project, index); setNote(`${index}: чертёж жгута отвязан.`); await reload(); }
    catch (reason) { setError(message(reason, "Чертёж не отвязан")); }
  }

  async function restoreHarness(index: string, documentId: string) {
    try { await harnessApi.relink(card.project, index, documentId); setNote(`${index}: чертёж жгута возвращён.`); await reload(); }
    catch (reason) { setError(message(reason, "Чертёж не возвращён")); }
  }

  /** «Удалить» отвязанный чертёж насовсем (вместе с историей версий): только отвязанный, привязанный — сначала «Отвязать». */
  async function removeUnlinked(index: string, document: KitsetDocument) {
    try { await harnessApi.removeUnlinked(card.project, index, document.id); setNote(`${index}: отвязанный чертёж жгута удалён.`); await reload(); }
    catch (reason) { setError(message(reason, "Чертёж не удалён")); }
  }

  async function detach(documentId: string) {
    try { await kitsetsApi.removeDocument(card.project, documentId); setNote("Отвязано."); await reload(); }
    catch (reason) { setError(message(reason, "КД не отвязана")); }
  }

  /** Снятая с заказа КБ — только на чтение: ни тиража, ни КД, ни этапа; в строке остаётся «Вернуть в заказ…». */
  const editable = (assembly: KitsetAssembly) => canEdit && !assembly.excluded;
  const rights = now?.rights ?? { work: false, quality: false, shipping: false, kitting: false };
  const numbers = new Map((now?.kbs ?? []).map((kb) => [kb.index, kb]));
  const hasSheet = (assembly: KitsetAssembly) => Boolean(assembly.techcard && assembly.techcard.stages > 0);
  const toIntake = () => goToSection("intake", { q: card.project });

  /** КД в строке: «Открыть КД» — всё одним PDF (владелец 28.12.2026), «Чертёж» — чертёж жгута, если он есть кроме файлов; рядом число
   *  файлов — окно, где их смотрят по одному и отвязывают (PRJ-18), и «＋» — сразу выбор файла. */
  const kdCell = (assembly: KitsetAssembly) => {
    const files = kdCount(assembly);
    if (!files) return editable(assembly)
      ? <button type="button" className="secondary small kd-open" aria-label={`Добавить КД ${assembly.index}`} title="Выбрать файл КД" onClick={() => pickFile(assembly.index)}>Добавить{KD_WORD}</button>
      : <span className="muted">нет</span>;
    const words = kdCountLabel(assembly);
    return <span className="now-cell-act now-kd-cell">
      <OpenKdButton project={card.project} assembly={assembly} openDrawing={() => openDrawing(assembly.index)} />
      {kdHasDrawingToo(assembly) && <button type="button" className="secondary small kd-open" aria-label={`Чертёж жгута ${assembly.index}`} title="Открыть чертёж жгута" onClick={() => openDrawing(assembly.index)}>Чертёж</button>}
      <button type="button" className="link-button kd-count" aria-haspopup="dialog" aria-label={`КД ${assembly.index}: ${words}`} title="Файлы КД по одному"
        onClick={() => setKdPick(assembly.index)}>{words}</button>
      {editable(assembly) && <button type="button" className="link-button now-pen" aria-label={`Добавить файл КД ${assembly.index}`} title="Добавить файл КД" onClick={() => pickFile(assembly.index)}>＋</button>}
    </span>;
  };

  /** Этап КБ перескочили ручной сменой («сделали вживую»): метка с перечнем пропущенных. */
  const skippedMark = (assembly: KitsetAssembly) => assembly.stage?.skipped?.length
    ? <span className="stage-skipped-mark" title={`Пропущены: ${assembly.stage.skipped.join(", ")}`}>пропущен</span> : null;

  const stageCell = (assembly: KitsetAssembly) => {
    const stage = assembly.stage;
    const counts = progressText(assembly);
    const notes = <>{(stage?.manual || skippedMark(assembly)) && <div className="muted now-manual">{stage?.manual && "вручную"} {skippedMark(assembly)}</div>}
      {counts && <div className="now-manual" role="group" aria-label={`Количества ${assembly.index}`}>{counts}</div>}</>;
    if (!editable(assembly)) return stage ? <><StatusChip status={stage.status} />{notes}</> : dash;
    return <><select aria-label={`Этап ${assembly.index}`} className="now-stage" data-tone={statusTone(stage?.status ?? "")} title={stage ? `${stage.status} — ${stage.manual ? "поставлен вручную" : "по фактам"}` : undefined}
      value={stage?.manual ? stage.status : STAGE_AUTO} onChange={(event) => setStagePick({ assembly, value: event.target.value })}>
      <optgroup label={stage?.manual ? "По фактам" : "Сейчас, по фактам"}><option value={STAGE_AUTO}>{stage?.manual ? "авто: по фактам" : stage?.status || "—"}</option></optgroup>
      <optgroup label="Поставить вручную">{card.stages.map((name) => <option key={name} value={name}>{name}</option>)}</optgroup>
    </select>{notes}</>;
  };

  const kitCell = (kb: ProjectNowKb | undefined) => !kb?.kit ? dash
    // Закрытый остаток — в подсказке и тогда, когда ручная отметка «КБ набрана» победила в слове строки.
    : <StatusChip status={kb.kit} tone={KIT_TONE[kb.kit] ?? "info"} title={[kb.kit_note, kb.kit_request ? `Заявка ${kb.kit_request}` : ""].filter(Boolean).join(" · ") || undefined} />;

  /** ТК одним словом, как в списке проектов: нет → черновик → не проверена / с погрешностями / проверена; слово открывает её. */
  const tcCell = (assembly: KitsetAssembly) => {
    const sheet = assembly.techcard;
    if (!sheet || !hasSheet(assembly)) return <span className="muted">{sheet ? "не собрана" : "нет"}</span>;
    const review = assembly.stage?.review;
    const word = sheet.issued ? review?.value || "не проверена" : "черновик";
    const title = [`${sheet.issued ? `ТК готова, ревизия ${sheet.revision}` : "Черновик ТК"} · ${sheet.stages} эт.`, review?.text].filter(Boolean).join(" · ");
    if (assembly.excluded) return <span title={title}>{word}</span>;
    return <><button type="button" className={`link-button now-link tone-${sheet.issued ? REVIEW_TONE[word] || "neutral" : "neutral"}`} aria-label={`ТК ${assembly.index}: ${word}`} title={title}
      onClick={() => (sheet.issued ? openTc : openGen)(assembly.index)}>{word}</button>
      {review?.text && word === "с погрешностями" && <div className="t-sub now-defects" title={review.text}>{review.text}</div>}</>;
  };

  /** «В работе» — запущено или отмечено «Начато» и ещё не на складе; ✎ — «Количества». Число ведёт в задание цеха, а если его
   *  нет и число внесли вручную — в те же «Количества». */
  const workCell = (assembly: KitsetAssembly, kb: ProjectNowKb | undefined) => {
    const value = kb && kb.in_work !== null ? kb.in_work : assembly.stage?.progress?.counts.started;
    const task = kb?.task_id;
    const go = task ? () => goToSection("production", { task }) : editable(assembly) ? () => setProgressPick(assembly.index) : undefined;
    const title = task ? (kb!.tasks > 1 ? `Заданий: ${kb!.tasks} — откроется первое` : "Открыть задание цеха") : go && "Отмечено вручную — открыть «Количества»";
    return <span className="now-cell-act"><NumberLink value={value} title={title} go={go} />
      {editable(assembly) && <button type="button" className="link-button now-pen" aria-haspopup="dialog" aria-label={`Количества ${assembly.index}`} title="Количества: начато, готово, на ОТК, ОТК прошло" onClick={() => setProgressPick(assembly.index)}>✎</button>}
    </span>;
  };

  /** Уехало больше тиража — предупреждение у числа: тираж не тот или отправили лишнее, запрета нет. */
  const sentCell = (assembly: KitsetAssembly, kb: ProjectNowKb) => {
    const over = count(assembly.run) > 0 ? count(kb.sent) - count(assembly.run) : 0;
    return <><NumberLink value={kb.sent} title="Открыть отправку" go={toShipment(kb.index, true)} />
      {over > 0 && <span className="now-over" title={`Отгружено больше тиража на ${formatNumber(over)} шт`}>+{formatNumber(over)}</span>}</>;
  };

  const rowActions = (assembly: KitsetAssembly): RowAction[] => {
    const index = assembly.index;
    const opens = kdOpens(assembly);
    const openKd: RowAction[] = [
      ...(opens ? [{ label: "Открыть КД", run: () => { if (opens === "drawing") openDrawing(index); else window.open(kitsetsApi.kdUrl(card.project, index), "_blank", "noopener"); } }] : []),
      ...(kdHasDrawingToo(assembly) ? [{ label: "Открыть чертёж жгута", run: () => openDrawing(index) }] : []),
    ];
    const files = kdCount(assembly);
    const kdFiles: RowAction[] = canEdit && !assembly.excluded || files ? [{ label: files ? `Файлы КД: ${kdCountLabel(assembly)}…` : "Файлы и чертёж КД…", run: () => setKdPick(index) }] : [];
    if (assembly.excluded) return [...openKd, ...kdFiles, ...(canEdit ? [{ label: "Вернуть в заказ…", run: () => setOrderPick(index), line: files > 0 }] : [])];
    const issued = Boolean(assembly.techcard?.issued);
    const review = assembly.stage?.review?.value || "не проверена";
    const last = liveCount <= 1;
    return [
      ...openKd, ...(files ? kdFiles : []),
      ...(issued && hasSheet(assembly) ? [{ label: "Открыть ТК", run: () => openTc(index), line: files > 0 }] : []),
      ...(canGen ? [{ label: "Открыть генератор", run: () => openGen(index), line: files > 0 && !(issued && hasSheet(assembly)) }] : []),
      ...(canEdit && issued ? card.review_values.filter((value) => value !== review)
        .map((value, at) => ({ label: `Проверка ТК: ${value}${value === "с погрешностями" ? "…" : ""}`, run: () => void markKb(assembly, value), line: at === 0 })) : []),
      ...(canEdit ? [{ label: "Количества…", run: () => setProgressPick(index), line: true }, { label: "Изменить тираж…", run: () => setRunPick(assembly) }] : []),
      ...(files ? [] : kdFiles),
      ...(canEdit ? [{ label: "Снять с заказа…", run: () => (last ? setLastKbInfo(true) : setOrderPick(index)), danger: !last, muted: last, line: true }] : []),
    ];
  };

  type Column = { key: string; title: string; show?: boolean; numeric?: boolean; hint?: string; className?: string; cell: (assembly: KitsetAssembly, kb: ProjectNowKb | undefined) => ReactNode };
  const manualWork = card.assemblies.some((assembly) => assembly.stage?.progress);
  // Заголовки короткие (полное имя — в подсказке): на 1366 строка помещается без прокрутки вбок. `now-roomy` — с 1500 px, `now-widest` — с 1700 px
  // (строки состава показывает «Спецификация»), `now-kd` — не на планшете: там КД — в «⋯».
  const columns: Column[] = [
    { key: "stage", title: "Этап", className: "now-group now-stage-cell", cell: (assembly) => stageCell(assembly) },
    { key: "kit", title: "Комплектация", show: rights.kitting, hint: "Набрана ли КБ — то же слово, что у этапа проекта «КБ набрана»", cell: (_assembly, kb) => kitCell(kb) },
    { key: "tc", title: "ТК", className: "now-tc", hint: "Техкарта: нет, черновик или выдана и как проверена; проверку ставит «⋯»", cell: (assembly) => tcCell(assembly) },
    { key: "kd", title: "КД", className: "now-kd", hint: "Вся КД одним PDF, файлы по одному и чертёж жгута", cell: (assembly) => assembly.excluded && !assembly.kd.length ? dash : kdCell(assembly) },
    { key: "positions", title: "Позиций", numeric: true, className: "now-widest", hint: "Строк в спецификации КБ", cell: (assembly) => assembly.components.length || dash },
    { key: "left", title: "Осталось", show: rights.shipping, numeric: true, className: "now-roomy now-group", hint: "Тираж минус сданное на склад готовой продукции",
      cell: (assembly, kb) => kb ? <NumberLink value={Math.max(count(assembly.run) - count(kb.accepted), 0)} /> : dash },
    { key: "in_work", title: "В работе", show: rights.work || canEdit || manualWork, numeric: true, hint: "Запущено в цех или отмечено «Начато» и ещё не принято на склад ГП (в цеху, в ОТК, ждёт приёмки)",
      cell: (assembly, kb) => assembly.excluded ? dash : workCell(assembly, kb) },
    { key: "accepted", title: "На ГП", show: rights.shipping, numeric: true, hint: "Сдано на склад готовой продукции всего — открывает доску приёмки",
      cell: (_assembly, kb) => <NumberLink value={kb?.accepted} title="Открыть доску приёмки с производства" go={toIntake} /> },
    { key: "defects", title: "Брак", show: rights.quality, numeric: true, hint: "Забраковано ОТК — открывает проект в ОТК",
      cell: (_assembly, kb) => <NumberLink value={kb?.defects} title="Открыть проект в ОТК" go={() => goToSection("quality", { project: card.project })} /> },
    { key: "waiting_pack", title: "Ждёт упаковки", show: rights.shipping, numeric: true, className: "now-two-lines", hint: "Принято на склад ГП и ещё не упаковано",
      cell: (_assembly, kb) => <NumberLink value={kb?.waiting_pack} title="Открыть доску приёмки с производства" go={toIntake} /> },
    { key: "packed", title: "Упаковано", show: rights.shipping, numeric: true, hint: "В отправках, ещё не уехало",
      cell: (_assembly, kb) => <NumberLink value={kb?.packed} title="Открыть отправку" go={kb && toShipment(kb.index, false)} /> },
    { key: "sent", title: "Отгружено", show: rights.shipping, numeric: true, cell: (assembly, kb) => kb ? sentCell(assembly, kb) : dash },
  ];
  const shown = columns.filter((column) => column.show !== false);
  const classes = (column: Column) => [column.numeric && "num", column.className].filter(Boolean).join(" ") || undefined;

  return <>
    <input ref={fileRef} type="file" hidden data-testid="kd-file" accept={KD_ACCEPT} onChange={(event) => { void upload(event.target.files?.[0]); event.target.value = ""; }} />
    {!card.assemblies.length ? <div className="empty">В проекте нет КБ — обновите проект из расчёта.</div> : <div className="table-wrap kit-sostav now-kbs"><table className="grid" aria-label="Где сейчас по КБ">
      <thead><tr><th className="now-first">КБ</th><th>Наименование</th><th className="num">Тираж</th>
        {shown.map((column) => <th key={column.key} className={classes(column)} title={column.hint}>{column.title}</th>)}
        <th className="now-last"><span className="visually-hidden-text">Действия</span></th></tr></thead>
      <tbody>{card.assemblies.map((assembly) => { const off = assembly.excluded; const kb = numbers.get(assembly.index); return <tr key={assembly.index} className={off ? "kb-off" : undefined}
        title={off ? `${assembly.index} снята с заказа: ${exclusionText(off)}` : undefined} onClick={(event) => {
        // Внутри строки свои кликабельные вещи — числа, КД, «⋯», выбор этапа. Снятая КБ генератор не открывает.
        if (off || (event.target as HTMLElement).closest("a, button, input, select, label, [role=menu], [role=dialog]")) return;
        openGen(assembly.index);
      }}>
        <td className="now-first" data-label="КБ"><strong className={off ? "kb-off-name" : undefined}>{assembly.index}</strong></td>
        <td className="now-name" data-label="Наименование">{off ? <><span className="kb-off-name">{assembly.name}</span> <ExcludedMark index={assembly.index} excluded={off} /></> : assembly.name}</td>
        <td className="num" data-label="Тираж">{editable(assembly)
          ? <button type="button" className="link-button kit-run-edit" aria-label={`Изменить тираж ${assembly.index}: ${assembly.run}`} title="Изменить тираж…"
            onClick={() => setRunPick(assembly)}>{formatNumber(assembly.run)} <span className="now-pen">✎</span></button>
          : formatNumber(assembly.run)}
          {assembly.run_manual && <span className="muted kit-run-manual" title="Тираж введён вручную — «Обновить из расчёта» его не меняет"> вручную</span>}</td>
        {shown.map((column) => <td key={column.key} className={classes(column)} data-label={column.title}>{column.cell(assembly, kb)}</td>)}
        <td className="now-last"><RowMenu index={assembly.index} items={rowActions(assembly)} /></td>
      </tr>; })}</tbody>
    </table></div>}
    {kdAssembly && <KdFilesWindow project={card.project} assembly={kdAssembly} canEdit={editable(kdAssembly)} close={() => setKdPick(null)}
      openDrawing={() => { setKdPick(null); openDrawing(kdAssembly.index); }}
      addFile={() => pickFile(kdAssembly.index)}
      unlinkHarness={() => setAsk({ title: `Отвязать чертёж жгута от ${kdAssembly.index}`, text: "Чертёж останется в КД отвязанным — вернуть его можно кнопкой «Вернуть».", verb: "Отвязать", run: () => unlinkHarness(kdAssembly.index) })}
      restoreHarness={(document) => void restoreHarness(kdAssembly.index, document.id)}
      removeUnlinked={(document) => setAsk({ title: `Удалить отвязанный чертёж ${kdAssembly.index}`, text: `Отвязанный чертёж жгута (сохранён ${formatDate(document.uploaded_at)}) удалится вместе с историей версий. Вернуть его будет нельзя.`, verb: "Удалить чертёж", run: () => removeUnlinked(kdAssembly.index, document) })}
      detach={(document) => setAsk({ title: `Отвязать «${kdFileName(document)}» от ${kdAssembly.index}`, text: `Файл «${kdFileName(document)}» и строка вложения удалятся из ERP.`, verb: "Отвязать КД", run: () => detach(document.id) })} />}
    {lastKbInfo && <ProjectWindow title="Эту КБ снять нельзя" label="Эту КБ снять нельзя" close={() => setLastKbInfo(false)} onSubmit={() => setLastKbInfo(false)}>
      <p className="page-sub">{LAST_KB_HINT}</p>
    </ProjectWindow>}
    {ask && <ProjectWindow title={ask.title} label={ask.title} close={() => setAsk(null)} primary={{ label: ask.verb, danger: true }}
      onSubmit={() => { const run = ask.run; setAsk(null); void run(); }}>
      <p className="page-sub">{ask.text}</p>
    </ProjectWindow>}
    {stagePick && <StageChangeDialog project={card.project} kb={stagePick.assembly.index}
      current={stagePick.assembly.stage?.status || "—"} value={stagePick.value}
      loadPreview={() => kitsetsApi.stagePreview(card.project, stagePick.value, stagePick.assembly.index)}
      apply={(reason, token, confirmCancel, confirmNotReady) => applyKbStage(stagePick.assembly, stagePick.value, reason, token, confirmCancel, confirmNotReady)} onClose={() => setStagePick(null)} />}
    {orderAssembly && <KbOrderWindow project={card.project} assembly={orderAssembly} version={card.version} reload={reload}
      close={() => setOrderPick(null)} done={(text, reserveError) => {
        setOrderPick(null); setError(""); setNote(text);
        setWarning(reserveError ? `Резерв ГРН пересчитан не полностью: ${reserveError}` : "");
        void reload();
      }} />}
    {runPick && <RunChangeWindow project={card.project} assembly={runPick} version={card.version}
      close={() => setRunPick(null)} saved={runSaved} />}
    {defectsPick && <ReviewDefectsWindow index={defectsPick.index} close={() => setDefectsPick(null)}
      save={async (text) => {
        await kitsetsApi.mark(card.project, { kb: defectsPick.index, kind: "tcReview", value: "с погрешностями", text });
        setNote(`${defectsPick.index}: ТК с погрешностями`);
        await reload();
      }} />}
    {progressPick && <StageChangeDialog progressOnly project={card.project} kb={progressPick}
      loadProgress={() => kitsetsApi.kbProgress(card.project, progressPick)}
      applyProgress={async (changes, sequence, run) => {
        const result = await kitsetsApi.saveKbProgress(card.project, progressPick, changes, sequence, run);
        await reload();
        return result;
      }} onClose={() => setProgressPick(null)} />}
  </>;
}
