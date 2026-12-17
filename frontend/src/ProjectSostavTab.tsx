import { useRef, useState } from "react";
import {
  ApiError,
  harnessApi,
  kitsetsApi,
  type KitsetAssembly,
  type KitsetDocument,
  type KitsetCard,
  type KitsetExclusion,
} from "./api";
import { formatDate, formatMoment } from "./format";
import { ReviewDefectsWindow, RunChangeWindow } from "./ProjectEditWindows";
import type { RunSaved } from "./projectsApi";
import { StageChangeDialog, STAGE_AUTO } from "./StageChangeDialog";
import { message, readFileBase64 } from "./projectsShared";
import { ProjectWindow } from "./ProjectWindow";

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
          <textarea autoFocus rows={2} maxLength={1000} value={reason} aria-required="true" placeholder="почему КБ больше не нужна"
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

const REVIEW_TONE: Record<string, string> = { "проверена": "ok", "с погрешностями": "danger", "не проверена": "neutral" };

export function SostavTab({ card, canEdit, reload, setNote, setError, setWarning, openGen, openTc, openDrawing }: {
  card: KitsetCard; canEdit: boolean; reload: () => Promise<void>; setNote: (text: string) => void;
  setError: (text: string) => void; setWarning: (text: string) => void;
  openGen: (index: string) => void; openTc: (index: string) => void; openDrawing: (index: string) => void;
}) {
  const [runPick, setRunPick] = useState<KitsetAssembly | null>(null);
  const [defectsPick, setDefectsPick] = useState<KitsetAssembly | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const [kdIndex, setKdIndex] = useState("");
  const [stagePick, setStagePick] = useState<{ assembly: KitsetAssembly; value: string } | null>(null);
  const [progressPick, setProgressPick] = useState<string | null>(null);
  const [orderPick, setOrderPick] = useState<string | null>(null);
  // Подтверждение необратимого в окне ERP (не браузерное): что произойдёт и красная кнопка с глаголом.
  const [ask, setAsk] = useState<{ title: string; text: string; verb: string; run: () => Promise<void> } | null>(null);
  const liveCount = card.assemblies.filter((item) => !item.excluded).length;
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

  async function markKb(assembly: KitsetAssembly, kind: "stage" | "tcReview", value: string) {
    if (kind === "tcReview" && value === "с погрешностями") { setDefectsPick(assembly); return; }
    await writeMark(assembly, kind, value, "");
  }

  async function writeMark(assembly: KitsetAssembly, kind: "stage" | "tcReview", value: string, text: string) {
    try {
      await kitsetsApi.mark(card.project, { kb: assembly.index, kind, value, text });
      setNote(`${assembly.index}: ${kind === "stage" ? `этап — ${value === "авто" ? "по фактам" : value}` : `ТК ${value}`}`);
      await reload();
    } catch (reason) { setError(message(reason, "Отметка не записана")); }
  }

  async function upload(file: File | undefined) {
    if (!file || !kdIndex) return;
    setNote(`Загружаю ${file.name}…`);
    try {
      const { res } = await kitsetsApi.addDocument(card.project, {
        index: kdIndex, file_name: file.name, content_type: file.type || "application/octet-stream",
        content_b64: await readFileBase64(file),
      });
      setNote(`КД приложена: ${res.name}`);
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

  const kdCell = (assembly: KitsetAssembly) => {
    const canEdit = editable(assembly);
    const harness = assembly.kd.find((document) => document.kind === "harness");
    const unlinked = assembly.kd.filter((document) => document.kind === "harness_unlinked");
    return <>
    {harness && <div className="kit-kd">
      <button className="link-button" onClick={() => openDrawing(assembly.index)}>Чертёж жгута</button>
      {canEdit && <button className="link-button kit-kd-action" onClick={() => setAsk({ title: `Отвязать чертёж жгута от ${assembly.index}`, text: "Чертёж останется в КД отвязанным — вернуть его можно кнопкой «Вернуть».", verb: "Отвязать", run: () => unlinkHarness(assembly.index) })}>Отвязать</button>}
    </div>}
    {unlinked.map((document) => <div key={document.id} className="kit-kd kit-kd-unlinked">
      <span className="muted">Отвязанный чертёж жгута · сохранён {formatDate(document.uploaded_at)}</span>
      {canEdit && <button className="link-button kit-kd-action" disabled={Boolean(harness)}
        title={harness ? "У позиции уже есть чертёж — сначала отвяжите его" : undefined}
        onClick={() => void restoreHarness(assembly.index, document.id)}>Вернуть</button>}
      {canEdit && <button className="link-button kit-kd-action kit-kd-delete" onClick={() => setAsk({ title: `Удалить отвязанный чертёж ${assembly.index}`, text: `Отвязанный чертёж жгута (сохранён ${formatDate(document.uploaded_at)}) удалится вместе с историей версий. Вернуть его будет нельзя.`, verb: "Удалить чертёж", run: () => removeUnlinked(assembly.index, document) })}>Удалить</button>}
    </div>)}
    {assembly.kd.filter((document) => document.kind !== "harness" && document.kind !== "harness_unlinked").map((document) => <div key={document.id} className="kit-kd">
      {document.stored || !document.url
        ? <a href={kitsetsApi.documentUrl(card.project, document.id)} target="_blank" rel="noopener">{document.name.replace(/^\S+\s+—\s+/, "")}</a>
        : <><a href={document.url} target="_blank" rel="noopener">{document.name.replace(/^\S+\s+—\s+/, "")}</a> <span className="muted">на Диске (архив)</span></>}
      {canEdit && <button className="link-button" title="Отвязать" aria-label={`Отвязать КД ${document.name}`} onClick={() => setAsk({ title: `Отвязать КД от ${assembly.index}`, text: "Файл и строка вложения удалятся из ERP.", verb: "Отвязать КД", run: () => detach(document.id) })}>✕</button>}
    </div>)}
    {canEdit && !harness && <button className="kit-file" onClick={() => openDrawing(assembly.index)}>Создать в редакторе</button>}
    {canEdit && <button className="kit-file" onClick={() => { setKdIndex(assembly.index); fileRef.current?.click(); }}>＋ файл</button>}
  </>;
  };

  /** Этап КБ перескочили ручной сменой («сделали вживую»): метка с перечнем пропущенных. */
  const skippedMark = (assembly: KitsetAssembly) => assembly.stage?.skipped?.length
    ? <span className="stage-skipped-mark" title={`Пропущены: ${assembly.stage.skipped.join(", ")}`}>пропущен</span> : null;

  const stageCell = (assembly: KitsetAssembly) => editable(assembly)
    ? <><select aria-label={`Этап ${assembly.index}`} value={assembly.stage?.manual ? assembly.stage.status : "авто"} onChange={(event) => setStagePick({ assembly, value: event.target.value })}>
      <option value="авто">авто: {assembly.stage?.manual ? "по фактам" : assembly.stage?.status || "—"}</option>
      {card.stages.map((stage) => <option key={stage} value={stage}>{stage}</option>)}
    </select>{skippedMark(assembly)}</>
    : <>{assembly.stage?.status || "—"}{assembly.stage?.manual && <span className="muted"> · вручную</span>}{skippedMark(assembly)}</>;

  const reviewCell = (assembly: KitsetAssembly) => {
    const review = assembly.stage?.review || { value: "не проверена", text: "" };
    return !assembly.techcard?.issued ? <span className="muted">—</span> : <>
      {editable(assembly)
        ? <select aria-label={`Проверка ТК ${assembly.index}`} className={`tone-${REVIEW_TONE[review.value] || "neutral"}`} value={review.value} onChange={(event) => void markKb(assembly, "tcReview", event.target.value)}>
          {card.review_values.map((value) => <option key={value} value={value}>{value}</option>)}
        </select>
        : <span className={`tone-${REVIEW_TONE[review.value] || "neutral"}`}>{review.value}</span>}
      {review.text && review.value === "с погрешностями" && <div className="t-sub">{review.text}</div>}
    </>;
  };

  /** Снятая с заказа КБ — только на чтение: ни тиража, ни КД, ни этапа; в строке остаётся «Вернуть в заказ…». */
  const editable = (assembly: KitsetAssembly) => canEdit && !assembly.excluded;

  /* SUPPLYMAP renderSostav_: простая таблица без поиска и колонок — сборок в проекте единицы. Клик по строке
     открывает генератор этой сборки; «готова · N эт.» ведёт на вкладку её ТК. */
  return <div className="kit-pane">
    <input ref={fileRef} type="file" hidden data-testid="kd-file" onChange={(event) => { void upload(event.target.files?.[0]); event.target.value = ""; }} />
    {!card.assemblies.length ? <div className="empty">В проекте нет сборок.</div> : <div className="table-wrap kit-sostav"><table className="grid" aria-label="Состав проекта">
      <thead><tr><th>КБ</th><th>Наименование</th><th className="num">Кол-во</th><th className="num">Позиций</th><th>КД</th><th>Техкарта</th><th>Этап</th><th>Проверка ТК</th>{canEdit && <th className="kb-act">Заказ</th>}</tr></thead>
      <tbody>{card.assemblies.map((assembly) => { const off = assembly.excluded; return <tr key={assembly.index} className={off ? "kb-off" : undefined}
        title={off ? `${assembly.index} снята с заказа: ${exclusionText(off)}` : `Открыть генератор ${assembly.index}`} onClick={(event) => {
        // Внутри строки свои кликабельные вещи — ссылка на КД, «＋ файл», выпадающие списки. Снятая КБ генератор не открывает.
        if (off || (event.target as HTMLElement).closest("a, button, input, select, label")) return;
        openGen(assembly.index);
      }}>
        <td data-label="КБ"><strong className={off ? "kb-off-name" : undefined}>{assembly.index}</strong></td>
        <td className="wrap" data-label="Наименование">{off ? <><span className="kb-off-name">{assembly.name}</span> <ExcludedMark index={assembly.index} excluded={off} /></> : assembly.name}</td>
        <td className="num" data-label="Кол-во">{editable(assembly)
          ? <button type="button" className="link-button kit-run-edit" aria-label={`Изменить тираж ${assembly.index}: ${assembly.run}`} title="Изменить тираж…"
            onClick={() => setRunPick(assembly)}>{assembly.run} ✎</button>
          : assembly.run}
          {assembly.run_manual && <span className="muted kit-run-manual" title="Тираж введён вручную — «Обновить из расчёта» его не меняет"> вручную</span>}</td>
        <td className="num" data-label="Позиций">{assembly.components.length}</td>
        <td data-label="КД">{off && !assembly.kd.length ? <span className="muted">—</span> : kdCell(assembly)}</td>
        <td data-label="Техкарта">{assembly.techcard && assembly.techcard.stages > 0
          ? off ? <span>{assembly.techcard.issued ? "готова" : "черновик"} · {assembly.techcard.stages} эт.</span> : <button className="link-button" onClick={() => (assembly.techcard!.issued ? openTc : openGen)(assembly.index)}>{assembly.techcard.issued ? "готова" : "черновик"} · {assembly.techcard.stages} эт.</button>
          : <span className="muted">{assembly.techcard ? "не собрана" : "нет"}</span>}</td>
        <td data-label="Этап">{stageCell(assembly)}
          {assembly.stage?.progress && <div className="t-sub" style={{ fontVariantNumeric: "tabular-nums" }} aria-label={`Количества ${assembly.index}`}>
            Начато: {assembly.stage.progress.counts.started ?? "—"} · Готово: {assembly.stage.progress.counts.done ?? "—"}<br />
            На ОТК: {assembly.stage.progress.counts.qc ?? "—"} · ОТК прошло: {assembly.stage.progress.counts.passed ?? "—"}
          </div>}
          {editable(assembly) && <button className="link-button" aria-label={`Количества ${assembly.index}`} onClick={() => setProgressPick(assembly.index)}>Количества</button>}
        </td>
        <td data-label="Проверка ТК">{reviewCell(assembly)}</td>
        {canEdit && <td className="kb-act" data-label="Заказ"><button type="button" className="link-button kb-act-button" aria-haspopup="dialog"
          aria-label={off ? `Вернуть ${assembly.index} в заказ` : `Снять ${assembly.index} с заказа`}
          disabled={!off && liveCount <= 1} title={!off && liveCount <= 1 ? LAST_KB_HINT : undefined}
          onClick={() => setOrderPick(assembly.index)}>{off ? "Вернуть в заказ…" : "Снять с заказа…"}</button></td>}
      </tr>; })}</tbody>
    </table></div>}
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
  </div>;
}
