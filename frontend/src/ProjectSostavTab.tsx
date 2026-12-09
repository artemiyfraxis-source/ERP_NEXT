import { useRef, useState } from "react";
import {
  harnessApi,
  kitsetsApi,
  type KitsetAssembly,
  type KitsetDocument,
  type KitsetCard,
} from "./api";
import { formatDate } from "./format";
import { ProjectMarks } from "./ProjectStatus";
import { StageChangeDialog, STAGE_AUTO } from "./StageChangeDialog";
import { stored, hidden, message, readFileBase64 } from "./projectsShared";

const REVIEW_TONE: Record<string, string> = { "проверена": "ok", "с погрешностями": "danger", "не проверена": "neutral" };

export function SostavTab({ card, canEdit, reload, setNote, setError, setWarning, openGen, openTc, openDrawing }: {
  card: KitsetCard; canEdit: boolean; reload: () => Promise<void>; setNote: (text: string) => void;
  setError: (text: string) => void; setWarning: (text: string) => void;
  openGen: (index: string) => void; openTc: (index: string) => void; openDrawing: (index: string) => void;
}) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [kdIndex, setKdIndex] = useState("");
  const [stagePick, setStagePick] = useState<{ assembly: KitsetAssembly; value: string } | null>(null);
  const [progressPick, setProgressPick] = useState<string | null>(null);
  async function applyKbStage(assembly: KitsetAssembly, value: string, reason: string, previewToken: string, confirmCancel: boolean, confirmNotReady: boolean) {
    const result = await kitsetsApi.mark(card.project, { kb: assembly.index, kind: "stage", value, text: "", reason, preview_token: previewToken, ...(confirmCancel ? { confirm_cancel: true } : {}), ...(confirmNotReady ? { confirm_not_ready: true } : {}) });
    setStagePick(null);
    setNote(result.msg || `${assembly.index}: этап — ${value === STAGE_AUTO ? "по фактам" : value}`);
    await reload();
  }

  /** Тираж КБ вручную (владелец 02.12.2026, 115К.5): следом идут «Заказано», заявка на комплектацию и резерв ГРН —
      что не пошло, показывается предупреждением, тираж при этом сохранён. */
  // КБ, у которых после сохранения тиража что-то не пошло следом: то же число можно отправить ещё раз.
  const [runRetry, setRunRetry] = useState<Record<string, boolean>>({});
  async function saveRun(assembly: KitsetAssembly, run: number): Promise<boolean> {
    setError(""); setWarning(""); setNote("");
    let saved = false;
    try {
      const { res } = await kitsetsApi.setRun(card.project, assembly.index, run, card.version);
      const kit = res.kit?.changed ? `; заявка на комплектацию ${res.kit.no} — ${res.kit.status}` : "";
      setNote(`${assembly.index}: тираж ${res.run_from} → ${res.run}${kit}`);
      setWarning([
        res.ship_error && `«Заказано» не обновлено: ${res.ship_error}`,
        res.kit_error && `Заявка на комплектацию не изменена: ${res.kit_error}`,
        res.kit?.note && `Заявка на комплектацию ${res.kit.no}: ${res.kit.note}`,
        res.reserve_error && `Резерв ГРН пересчитан не полностью: ${res.reserve_error}`,
      ].filter(Boolean).join(" "));
      setRunRetry((current) => ({ ...current, [assembly.index]: Boolean(res.ship_error || res.kit_error || res.reserve_error) }));
      saved = true;
    } catch (reason) { setError(message(reason, "Тираж не сохранён")); }
    await reload();
    return saved;
  }

  async function markKb(assembly: KitsetAssembly, kind: "stage" | "tcReview", value: string) {
    let text = "";
    if (kind === "tcReview" && value === "с погрешностями") {
      text = window.prompt(`ТК ${assembly.index}: какие погрешности? Агент прочитает этот текст и исправит карту.`) || "";
      if (!text.trim()) return;
    }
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
    if (!window.confirm(`Отвязать чертёж жгута от ${index}? Он останется в КД отвязанным — вернуть можно кнопкой «Вернуть».`)) return;
    try { await harnessApi.unlink(card.project, index); setNote(`${index}: чертёж жгута отвязан.`); await reload(); }
    catch (reason) { setError(message(reason, "Чертёж не отвязан")); }
  }

  async function restoreHarness(index: string, documentId: string) {
    try { await harnessApi.relink(card.project, index, documentId); setNote(`${index}: чертёж жгута возвращён.`); await reload(); }
    catch (reason) { setError(message(reason, "Чертёж не возвращён")); }
  }

  /** «Удалить» отвязанный чертёж насовсем (вместе с историей версий): только отвязанный, привязанный — сначала «Отвязать». */
  async function removeUnlinked(index: string, document: KitsetDocument) {
    if (!window.confirm(`Удалить отвязанный чертёж жгута (сохранён ${formatDate(document.uploaded_at)})? Вернуть его будет нельзя.`)) return;
    try { await harnessApi.removeUnlinked(card.project, index, document.id); setNote(`${index}: отвязанный чертёж жгута удалён.`); await reload(); }
    catch (reason) { setError(message(reason, "Чертёж не удалён")); }
  }

  async function detach(documentId: string) {
    if (!window.confirm("Отвязать КД? Файл и строка вложения удалятся из ERP.")) return;
    try { await kitsetsApi.removeDocument(card.project, documentId); setNote("Отвязано."); await reload(); }
    catch (reason) { setError(message(reason, "КД не отвязана")); }
  }

  const kdCell = (assembly: KitsetAssembly) => {
    const harness = assembly.kd.find((document) => document.kind === "harness");
    const unlinked = assembly.kd.filter((document) => document.kind === "harness_unlinked");
    return <>
    {harness && <div className="kit-kd">
      <button className="link-button" onClick={() => openDrawing(assembly.index)}>Чертёж жгута</button>
      {canEdit && <button className="link-button kit-kd-action" onClick={() => void unlinkHarness(assembly.index)}>Отвязать</button>}
    </div>}
    {unlinked.map((document) => <div key={document.id} className="kit-kd kit-kd-unlinked">
      <span className="muted">Отвязанный чертёж жгута · сохранён {formatDate(document.uploaded_at)}</span>
      {canEdit && <button className="link-button kit-kd-action" disabled={Boolean(harness)}
        title={harness ? "У позиции уже есть чертёж — сначала отвяжите его" : undefined}
        onClick={() => void restoreHarness(assembly.index, document.id)}>Вернуть</button>}
      {canEdit && <button className="link-button kit-kd-action kit-kd-delete" onClick={() => void removeUnlinked(assembly.index, document)}>Удалить</button>}
    </div>)}
    {assembly.kd.filter((document) => document.kind !== "harness" && document.kind !== "harness_unlinked").map((document) => <div key={document.id} className="kit-kd">
      {document.stored || !document.url
        ? <a href={kitsetsApi.documentUrl(card.project, document.id)} target="_blank" rel="noopener">{document.name.replace(/^\S+\s+—\s+/, "")}</a>
        : <><a href={document.url} target="_blank" rel="noopener">{document.name.replace(/^\S+\s+—\s+/, "")}</a> <span className="muted">на Диске (архив)</span></>}
      {canEdit && <button className="link-button" title="Отвязать" onClick={() => void detach(document.id)}>✕</button>}
    </div>)}
    {canEdit && !harness && <button className="kit-file" onClick={() => openDrawing(assembly.index)}>Создать в редакторе</button>}
    {canEdit && <button className="kit-file" onClick={() => { setKdIndex(assembly.index); fileRef.current?.click(); }}>＋ файл</button>}
  </>;
  };

  /** Этап КБ перескочили ручной сменой («сделали вживую»): метка с перечнем пропущенных. */
  const skippedMark = (assembly: KitsetAssembly) => assembly.stage?.skipped?.length
    ? <span className="stage-skipped-mark" title={`Пропущены: ${assembly.stage.skipped.join(", ")}`}>пропущен</span> : null;

  const stageCell = (assembly: KitsetAssembly) => canEdit
    ? <><select aria-label={`Этап ${assembly.index}`} value={assembly.stage?.manual ? assembly.stage.status : "авто"} onChange={(event) => setStagePick({ assembly, value: event.target.value })}>
      <option value="авто">авто: {assembly.stage?.manual ? "по фактам" : assembly.stage?.status || "—"}</option>
      {card.stages.map((stage) => <option key={stage} value={stage}>{stage}</option>)}
    </select>{skippedMark(assembly)}</>
    : <>{assembly.stage?.status || "—"}{assembly.stage?.manual && <span className="muted"> · вручную</span>}{skippedMark(assembly)}</>;

  const reviewCell = (assembly: KitsetAssembly) => {
    const review = assembly.stage?.review || { value: "не проверена", text: "" };
    return !assembly.techcard?.issued ? <span className="muted">—</span> : <>
      {canEdit
        ? <select aria-label={`Проверка ТК ${assembly.index}`} className={`tone-${REVIEW_TONE[review.value] || "neutral"}`} value={review.value} onChange={(event) => void markKb(assembly, "tcReview", event.target.value)}>
          {card.review_values.map((value) => <option key={value} value={value}>{value}</option>)}
        </select>
        : <span className={`tone-${REVIEW_TONE[review.value] || "neutral"}`}>{review.value}</span>}
      {review.text && review.value === "с погрешностями" && <div className="t-sub">{review.text}</div>}
    </>;
  };

  /* SUPPLYMAP renderSostav_: простая таблица без поиска и колонок — сборок в проекте единицы. Клик по строке
     открывает генератор этой сборки; «готова · N эт.» ведёт на вкладку её ТК. */
  return <div className="kit-pane">
    <input ref={fileRef} type="file" hidden data-testid="kd-file" onChange={(event) => { void upload(event.target.files?.[0]); event.target.value = ""; }} />
    {!card.assemblies.length ? <div className="empty">В проекте нет сборок.</div> : <div className="table-wrap kit-sostav"><table className="grid" aria-label="Состав проекта">
      <thead><tr><th>КБ</th><th>Наименование</th><th className="num">Кол-во</th><th className="num">Позиций</th><th>КД</th><th>Техкарта</th><th>Этап</th><th>Отметки</th><th>Проверка ТК</th></tr></thead>
      <tbody>{card.assemblies.map((assembly) => <tr key={assembly.index} title={`Открыть генератор ${assembly.index}`} onClick={(event) => {
        // Внутри строки свои кликабельные вещи — ссылка на КД, «＋ файл», выпадающие списки.
        if ((event.target as HTMLElement).closest("a, button, input, select, label")) return;
        openGen(assembly.index);
      }}>
        <td data-label="КБ"><strong>{assembly.index}</strong></td>
        <td className="wrap" data-label="Наименование">{assembly.name}</td>
        <td className="num" data-label="Кол-во">{canEdit
          ? <RunInput key={`${assembly.index}:${assembly.run}`} assembly={assembly} retry={!!runRetry[assembly.index]} save={(run) => saveRun(assembly, run)} invalid={() => setError("Тираж — целое число от 1.")} />
          : assembly.run}
          {assembly.run_manual && <span className="muted kit-run-manual" title="Тираж введён вручную — «Обновить из расчёта» его не меняет"> вручную</span>}</td>
        <td className="num" data-label="Позиций">{assembly.components.length}</td>
        <td data-label="КД">{kdCell(assembly)}</td>
        <td data-label="Техкарта">{assembly.techcard && assembly.techcard.stages > 0
          ? <button className="link-button" onClick={() => (assembly.techcard!.issued ? openTc : openGen)(assembly.index)}>{assembly.techcard.issued ? "готова" : "черновик"} · {assembly.techcard.stages} эт.</button>
          : <span className="muted">{assembly.techcard ? "не собрана" : "нет"}</span>}</td>
        <td data-label="Этап">{stageCell(assembly)}
          {assembly.stage?.progress && <div className="t-sub" style={{ fontVariantNumeric: "tabular-nums" }} aria-label={`Количества ${assembly.index}`}>
            Начато: {assembly.stage.progress.counts.started ?? "—"} · Готово: {assembly.stage.progress.counts.done ?? "—"}<br />
            На ОТК: {assembly.stage.progress.counts.qc ?? "—"} · ОТК прошло: {assembly.stage.progress.counts.passed ?? "—"}
          </div>}
          {canEdit && <button className="link-button" aria-label={`Количества ${assembly.index}`} onClick={() => setProgressPick(assembly.index)}>Количества</button>}
        </td>
        <td data-label="Отметки"><span className="kb-marks"><ProjectMarks tcReady={!!assembly.stage?.tc} kitPicked={!!assembly.stage?.kit} /></span></td>
        <td data-label="Проверка ТК">{reviewCell(assembly)}</td>
      </tr>)}</tbody>
    </table></div>}
    {stagePick && <StageChangeDialog project={card.project} kb={stagePick.assembly.index}
      current={stagePick.assembly.stage?.status || "—"} value={stagePick.value}
      loadPreview={() => kitsetsApi.stagePreview(card.project, stagePick.value, stagePick.assembly.index)}
      apply={(reason, token, confirmCancel, confirmNotReady) => applyKbStage(stagePick.assembly, stagePick.value, reason, token, confirmCancel, confirmNotReady)} onClose={() => setStagePick(null)} />}
    {progressPick && <StageChangeDialog progressOnly project={card.project} kb={progressPick}
      loadProgress={() => kitsetsApi.kbProgress(card.project, progressPick)}
      applyProgress={async (changes, sequence, run) => {
        const result = await kitsetsApi.saveKbProgress(card.project, progressPick, changes, sequence, run);
        await reload();
        return result;
      }} onClose={() => setProgressPick(null)} />}
  </div>;
}

/** «Кол-во» КБ — тираж: целое от 1, сохраняется по уходу из поля или Enter; Esc возвращает прежнее. То же число
    уходит снова только после сохранения, за которым что-то не пошло (`retry`). */
function RunInput({ assembly, retry, save, invalid }: {
  assembly: KitsetAssembly; retry: boolean; save: (run: number) => Promise<boolean>; invalid: () => void;
}) {
  const [draft, setDraft] = useState(assembly.run);
  const [busy, setBusy] = useState(false);
  async function commit() {
    const text = draft.trim();
    if (busy || (text === assembly.run && !retry)) return;
    if (!/^\d+$/.test(text) || Number(text) < 1) { invalid(); setDraft(assembly.run); return; }
    setBusy(true);
    try { if (!await save(Number(text))) setDraft(assembly.run); } finally { setBusy(false); }
  }
  return <input className="kit-run-input" aria-label={`Кол-во ${assembly.index}`} inputMode="numeric" value={draft} disabled={busy}
    onChange={(event) => setDraft(event.target.value)} onBlur={() => void commit()}
    onKeyDown={(event) => {
      if (event.key === "Enter") event.currentTarget.blur();
      if (event.key === "Escape") setDraft(assembly.run);
    }} />;
}
