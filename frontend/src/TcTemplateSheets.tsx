import { useEffect, useMemo, useRef, useState } from "react";
import { api, ApiError, failureText, techcardsApi, type OperationCardDetail, type OperationCardSummary, type TemplateSheet, type TemplateSheetDraft } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { useUnsavedGuard } from "./EditSection";
import { recordCategory } from "./etkOperation";
import { formatDate } from "./format";
import { operationCardApi, type TemplateSheetUsage } from "./operationCardApi";
import { PageWindow } from "./PageWindow";
import { ProjectWindow } from "./ProjectWindow";
import "./projectWindow.css";
import { formatServerDateTime } from "./serverTime";
import { StatusChip } from "./StatusChip";
import { SuggestInput } from "./SuggestInput";
import "./TcTemplateSheets.css";

/* «Шаблоны-листы» (обход 21.12.2026, полоса L06): каталог листов БД.ТК таблицей ERP; лист открывается окном для чтения —
   так, как его прочтёт ЭТК; правят операцию в её карточке («Править в карточке»). Сетка листа правится только в окне
   «Правка листа» — для того, что карточка не выражает (строки бланка, полуфабрикат, места рисунков), и для нового шаблона;
   закрытие с набранным спрашивает, устаревший черновик говорит об этом при первой записи. */

const DRAFT_PREFIX = "Черновик — ";
const MIN_COLUMNS = 7;
const NEW_ROWS = 12;

/** Сетка черновика — прямоугольник: ширина по самой длинной строке, не уже шаблона ТК (7 колонок). */
function rectangle(rows: string[][]): string[][] {
  const width = Math.max(MIN_COLUMNS, ...rows.map((row) => row.length));
  const source = rows.length ? rows : Array.from({ length: NEW_ROWS }, () => []);
  return source.map((row) => Array.from({ length: width }, (_, index) => row[index] ?? ""));
}

/** Сетка без пустых хвостов строк и пустых строк в конце — так её сохраняет сервер (`captured_block`): разница только в
 *  хвостах правкой не считается. */
function filled(rows: string[][]): string {
  const trimmed = rows.map((row) => {
    const copy = [...row];
    while (copy.length && !copy[copy.length - 1].trim()) copy.pop();
    return copy;
  });
  while (trimmed.length && !trimmed[trimmed.length - 1].length) trimmed.pop();
  return JSON.stringify(trimmed);
}

/** Новый шаблон: заголовок «КОД | Название» в первой ячейке и строки шага и контроля — сетка сразу показывает, как
 *  читается лист, вместо пустых 12×7. */
function newSheet(title: string): string[][] {
  return rectangle([[title], [], ["Операция", "1", ""], ["Контроль", "2", ""], ...Array.from({ length: NEW_ROWS - 4 }, () => [])]);
}

/** Черновик, как его отдаёт сервер: `reopened` — открыт уже открытый черновик; `stale` — шаблон изменили после его
 *  открытия, сохранить его нельзя. */
type OpenedDraft = TemplateSheetDraft & { reopened?: boolean; stale?: boolean };

const CLOSED_TEXT = "Черновик закрыли из другого окна (шаблон сохранили или черновик удалили). Ваш ввод не записан — он остаётся здесь.";
const STALE_TEXT = "Черновик открыт до изменения шаблона и не может быть сохранён. Откройте лист заново; этот черновик остаётся для сверки.";

/** Строка каталога: лист БД.ТК и его операция из библиотеки (название, код, архив). */
interface SheetRow {
  id: string;
  sheet: TemplateSheet;
  name: string;
  code: string;
  category: string;
  archived: boolean;
  steps: number | "";
  tooling: number | "";
}

function sheetRow(sheet: TemplateSheet, card: OperationCardSummary | undefined): SheetRow {
  const [head, ...rest] = sheet.title.split(" | ");
  const code = card?.code ?? (rest.length ? head.trim() : "");
  const name = card?.name || (rest.length ? rest.join(" | ").trim() : sheet.title);
  return { id: sheet.id, sheet, name, code, category: recordCategory(code, card?.category ?? sheet.category), archived: Boolean(card?.archived),
    steps: card?.steps ?? "", tooling: card?.tooling ?? "" };
}

const draftBase = (draft: TemplateSheetDraft) => draft.draftSheet.replace(DRAFT_PREFIX, "");

/** Параметр адреса без новой записи в истории: перезагрузка открывает то же окно. */
function setUrlParam(name: string, value: string) {
  const url = new URL(window.location.href);
  if (value) url.searchParams.set(name, value); else url.searchParams.delete(name);
  window.history.replaceState(window.history.state, "", url);
}
const urlParam = (name: string) => new URLSearchParams(window.location.search).get(name) ?? "";

/** «Править в карточке»: в таблицу операций с открытой карточкой — переход по ссылке `?op=<код>` (страница операций
 *  открывает карточку по адресу при загрузке; «Назад» браузера вернёт в каталог листов). */
function openOperationCard(code: string) {
  const url = new URL(window.location.href);
  for (const name of ["sheets", "sheet", "draft"]) url.searchParams.delete(name);
  url.searchParams.set("op", code);
  window.location.assign(url.toString());
}

/** Лист шаблона для чтения: то, что получит ЭТК, — оснастка, ход операции, требование безопасности, дефекты. */
function SheetWindow({ row, canEdit, onClose, onEditGrid, onDelete }: {
  row: SheetRow; canEdit: boolean; onClose: () => void; onEditGrid: () => void; onDelete: () => void;
}) {
  const [card, setCard] = useState<OperationCardDetail | null>(null);
  const [error, setError] = useState("");
  const read = () => {
    setError("");
    operationCardApi.card(row.id).then(setCard, (reason) => setError(failureText(reason, "Не удалось открыть лист")));
  };
  useEffect(read, [row.id]);
  const editable = canEdit && !row.archived;
  const doc = card?.document;
  const changed = row.sheet.updatedAt ? `${formatServerDateTime(row.sheet.updatedAt)}${row.sheet.savedBy ? `, ${row.sheet.savedBy}` : ""}` : "";
  return <PageWindow label={`Лист ${row.name}`} size="table" close={onClose}>
    <div className="pw-form tps-view">
      <header className="pw-head">
        <h2>{row.name}{row.code && <span className="tps-code">{row.code}</span>}{row.archived && <StatusChip status="в архиве" tone="neutral" />}</h2>
        <button type="button" className="pw-close" aria-label="Закрыть окно" onClick={onClose}>×</button>
      </header>
      <div className="pw-body">
        <dl className="tps-meta">
          <div><dt>Категория</dt><dd>{row.category}</dd></div>
          {doc?.revision ? <div><dt>Ревизия</dt><dd>{doc.revision}</dd></div> : null}
          {changed && <div><dt>Изменено</dt><dd>{changed}</dd></div>}
        </dl>
        {row.archived && <p className="warning-inline">Операция в архиве: лист только для просмотра.</p>}
        {error && <div className="error-banner tps-retry" role="alert"><span>{error}</span><button type="button" className="secondary small" onClick={read}>Повторить</button></div>}
        {!card && !error && <div className="empty">Загрузка…</div>}
        {doc && <>
          {doc.tooling.length > 0 && <section aria-label="Оснастка">
            <h3 className="pw-subhead">Оснастка</h3>
            <table className="pw-table tps-table">
              <thead><tr><th>Раздел</th><th className="num">№</th><th>Наименование</th><th>Инв. №</th><th>Программа / параметры</th><th className="num">Норма</th><th>Ед.</th></tr></thead>
              <tbody>{doc.tooling.map((tool, index) => <tr key={index}>
                <td className="tps-kind">{tool.section}</td><td className="num">{tool.number}</td><td>{tool.name}</td>
                <td>{tool.inventory_number || <span className="cell-empty">—</span>}</td>
                <td>{tool.program || tool.parameters || <span className="cell-empty">—</span>}</td>
                <td className="num">{tool.norm || <span className="cell-empty">—</span>}</td><td>{tool.unit}</td>
              </tr>)}</tbody>
            </table>
          </section>}
          <section aria-label="Ход операции">
            <h3 className="pw-subhead">Ход операции</h3>
            {doc.steps.length ? <table className="pw-table tps-table">
              <thead><tr><th className="num">№</th><th>Вид</th><th>Содержание</th><th>Допуск</th></tr></thead>
              <tbody>{doc.steps.map((step, index) => <tr key={index} className={step.kind === "Контроль" ? "tps-control" : undefined}>
                <td className="num">{step.number}</td><td className="tps-kind">{step.kind}</td>
                <td className="tps-text">{step.text}</td>
                <td className="tps-tol">{step.tolerance && step.tolerance !== "-" ? step.tolerance : <span className="cell-empty">—</span>}</td>
              </tr>)}</tbody>
            </table> : <p className="empty">Шагов нет.</p>}
          </section>
          {(doc.safety || doc.defects) && <div className="tps-notes">
            <section aria-label="Требование безопасности"><h3 className="pw-subhead">Требование безопасности</h3><p className="tps-prose">{doc.safety || "—"}</p></section>
            <section aria-label="Типовые дефекты"><h3 className="pw-subhead">Типовые дефекты</h3><p className="tps-prose">{doc.defects || "—"}</p></section>
          </div>}
        </>}
      </div>
      <footer className="pw-foot">
        {editable && <span className="pw-foot-start"><button type="button" className="secondary tps-danger" onClick={onDelete}>Удалить шаблон</button></span>}
        <span className="pw-foot-end">
          <button type="button" className="secondary" onClick={onClose}>Закрыть</button>
          {editable && <button type="button" className="secondary" onClick={onEditGrid}>Править лист</button>}
          {!row.archived && row.code && <button type="button" className="primary" onClick={() => openOperationCard(row.code)}>{canEdit ? "Править в карточке" : "Открыть карточку"}</button>}
        </span>
      </footer>
    </div>
  </PageWindow>;
}

/** Ширина колонки сетки по её самому длинному тексту: шаг в 300 знаков читается, а не режется на 10. */
function columnWidths(rows: string[][]): number[] {
  const width = rows[0]?.length ?? 0;
  return Array.from({ length: width }, (_, column) => {
    const longest = Math.max(0, ...rows.map((row) => (row[column] ?? "").length));
    const floor = column === 2 ? 280 : column === 1 ? 56 : 96;
    return Math.min(440, Math.max(floor, Math.round(longest * 3.2)));
  });
}

/** Окно правки сетки листа (черновик): правка в окне ERP; × / Esc / «Отмена» с набранным спрашивают; запись черновика
 *  несёт «Изменён» черновика (`base_updated_at`); устаревший черновик (шаблон поменяли в карточке) — только для сверки. */
function GridWindow({ draft, catalog, onClose, onSaved, onReplaced }: {
  draft: OpenedDraft; catalog: SheetRow[]; onClose: () => void; onSaved: (text: string) => void; onReplaced: (fresh: OpenedDraft) => void;
}) {
  const fresh = !draft.existingTemplateId && !(draft.rows ?? []).length;
  const base = draftBase(draft);
  const [opened] = useState(() => (fresh ? newSheet(base) : rectangle(draft.rows ?? [])));
  const [rows, setRows] = useState(opened);
  const [stored, setStored] = useState(() => filled(opened));
  const [baseUpdatedAt, setBaseUpdatedAt] = useState(draft.updatedAt);
  const existing = catalog.find((item) => item.id === draft.existingTemplateId);
  const [initialForm] = useState(() => ({ title: base, category: existing?.sheet.category ?? draft.category, description: existing?.sheet.description ?? draft.description }));
  const [form, setForm] = useState(initialForm);
  const [savedForm, setSavedForm] = useState(initialForm);
  const [stale, setStale] = useState(Boolean(draft.stale));
  // The draft is gone (404): another window saved it — e.g. unchanged — or dropped it. The input stays on screen.
  const [closed, setClosed] = useState(false);
  const locked = stale || closed;
  const [reopen, setReopen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const categories = useMemo(() => [...new Set(catalog.map((item) => item.sheet.category).filter(Boolean))], [catalog]);
  const gridDirty = filled(rows) !== stored;
  // Stale or closed drafts keep what was typed for reference: closing the window still asks before it is lost.
  const dirty = gridDirty || JSON.stringify(form) !== JSON.stringify(savedForm);
  useUnsavedGuard(dirty, "Правка листа");
  const widths = useMemo(() => columnWidths(rows), [rows]);

  function setCell(row: number, column: number, value: string) {
    setRows((current) => current.map((cells, index) => index === row ? cells.map((cell, at) => at === column ? value : cell) : cells));
  }

  /** Сетка уходит в черновик, только если в ней что-то поменяли с последней записи. 409 — шаблон изменили или черновик
   *  записали из другого окна: черновик становится «для сверки»; 404 — черновик закрыли из другого окна. Набранное
   *  в обоих случаях остаётся на экране. */
  async function storeRows(): Promise<boolean> {
    if (!gridDirty) return true;
    try {
      const saved = await techcardsApi.editTemplateDraft(draft.id, rows, baseUpdatedAt);
      setBaseUpdatedAt(saved.updatedAt);
      setStored(filled(rows));
      return true;
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 404) { setClosed(true); return false; }
      if (reason instanceof ApiError && reason.status === 409) setStale(true);
      setError(failureText(reason, "Не удалось сохранить черновик"));
      return false;
    }
  }

  async function saveDraft() {
    setBusy(true); setError(""); setNotice("");
    if (await storeRows()) { setSavedForm(form); setNotice("Черновик сохранён"); }
    setBusy(false);
  }

  async function saveTemplate() {
    setBusy(true); setError(""); setNotice("");
    try {
      if (!(await storeRows())) return;
      const result = await techcardsApi.saveTemplateDraft(draft.id, form);
      const action = result.action as string;
      onSaved(action === "unchanged" ? `Шаблон без изменений: ${result.title}` : `${action === "updated" ? "Шаблон обновлён" : "Шаблон создан"}: ${result.title}`);
    } catch (reason) {
      if (reason instanceof ApiError && reason.status === 404) { setClosed(true); return; }
      if (reason instanceof ApiError && reason.status === 409) setStale(true);
      setError(failureText(reason, "Не удалось сохранить шаблон"));
    } finally { setBusy(false); }
  }

  /** «Сохранить ввод в новый черновик»: черновик закрыли из другого окна — лист открывается заново, и набранное здесь
   *  записывается в новый черновик. Лист уже открыт в чужом черновике — туда не пишем, ввод остаётся на экране. */
  async function keepInput() {
    setBusy(true); setError("");
    try {
      const fresh: OpenedDraft = await techcardsApi.openTemplateDraft(draft.existingTemplateId, draft.existingTemplateId ? "" : base);
      if (fresh.reopened || fresh.stale) {
        setError("Лист уже открыт в другом черновике — ваш ввод туда не записан. Перенесите нужное вручную.");
        setBusy(false);
        return;
      }
      const saved = await techcardsApi.editTemplateDraft(fresh.id, rows, fresh.updatedAt);
      onReplaced({ ...saved, reopened: false, stale: false });
    } catch (reason) {
      setError(failureText(reason, "Не удалось сохранить ввод в новый черновик")); setBusy(false);
    }
  }

  /** «Открыть лист заново»: устаревший черновик удаляется, лист открывается из шаблона, каким он действует. */
  async function openAgain() {
    setBusy(true); setError("");
    try {
      await techcardsApi.dropTemplateDraft(draft.id);
      onReplaced(await techcardsApi.openTemplateDraft(draft.existingTemplateId, ""));
    } catch (reason) {
      setError(failureText(reason, "Не удалось открыть лист заново")); setBusy(false); setReopen(false);
    }
  }

  const title = existing ? `Правка листа «${existing.name}»` : `Новый шаблон «${base}»`;
  return <ProjectWindow title={<>{title}{existing?.code && <span className="tps-code">{existing.code}</span>}</>} label="Правка листа" size="table"
    dirty={dirty} busy={busy} close={onClose} onSubmit={() => void saveTemplate()}
    primary={locked ? undefined : { label: "Сохранить шаблон", disabled: !form.title.trim(), hint: "Укажите название" }}
    danger={locked ? undefined : <button type="button" className="secondary" disabled={busy} onClick={() => void saveDraft()}>Сохранить черновик</button>}
    confirming={reopen ? { text: "Черновик будет удалён, лист откроется из шаблона, каким он действует сейчас. Набранное в черновике пропадёт.",
      verb: busy ? "Открываю…" : "Удалить черновик и открыть лист", run: () => void openAgain(), back: () => setReopen(false) } : null}>
    {draft.reopened && !stale && <p className="warning-inline" role="status">Открыт ваш черновик от {formatServerDateTime(draft.createdAt)}{draft.createdBy ? ` (${draft.createdBy})` : ""} — правки в нём сохранены.</p>}
    {stale && <div className="warning-inline tps-stale" role="alert">
      <p>{STALE_TEXT}</p>
      <button type="button" className="primary small" disabled={busy || !draft.existingTemplateId} onClick={() => setReopen(true)}>Открыть лист заново</button>
    </div>}
    {closed && <div className="warning-inline tps-stale" role="alert">
      <p>{CLOSED_TEXT}</p>
      <button type="button" className="primary small" disabled={busy} onClick={() => void keepInput()}>Сохранить ввод в новый черновик</button>
    </div>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {notice && <div className="success-banner" role="status">{notice}</div>}
    <div className="tps-fields">
      <label>Название<input aria-label="Название шаблона" value={form.title} readOnly={locked} onChange={(event) => setForm({ ...form, title: event.target.value })} /></label>
      <label>Категория<SuggestInput aria-label="Категория шаблона" options={categories} value={form.category} onChange={(category) => { if (!locked) setForm({ ...form, category }); }} /></label>
      <label>Описание<input aria-label="Описание шаблона" value={form.description} readOnly={locked} onChange={(event) => setForm({ ...form, description: event.target.value })} /></label>
    </div>
    {!locked && <div className="tps-grid-actions">
      <button type="button" className="secondary small" onClick={() => setRows((current) => [...current, current[0].map(() => "")])}>+ Строка</button>
      <button type="button" className="secondary small" onClick={() => setRows((current) => current.map((cells) => [...cells, ""]))}>+ Столбец</button>
    </div>}
    <div className="tps-grid-wrap">
      <table className="tps-grid">
        <colgroup><col className="tps-rn" />{widths.map((width, column) => <col key={column} style={{ width }} />)}</colgroup>
        <thead><tr><th className="tps-rn" />{widths.map((_, column) => <th key={column} scope="col">{column + 1}</th>)}</tr></thead>
        <tbody>{rows.map((cells, row) => <tr key={row}>
          <th scope="row" className="tps-rn">{row + 1}</th>
          {cells.map((cell, column) => <td key={column}>
            <textarea aria-label={`Ячейка ${row + 1}:${column + 1}`} rows={1} value={cell} readOnly={locked}
              onChange={(event) => setCell(row, column, event.target.value)} />
          </td>)}
        </tr>)}</tbody>
      </table>
    </div>
  </ProjectWindow>;
}

/** Новый шаблон: код и название операции — заголовок листа «КОД | Название» собирается из них. */
function NewSheetWindow({ busy, error, onClose, onCreate }: { busy: boolean; error: string; onClose: () => void; onCreate: (title: string) => void }) {
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const ready = code.trim() && name.trim();
  return <ProjectWindow title="Новый шаблон" label="Новый шаблон" size="s" busy={busy} dirty={Boolean(code.trim() || name.trim())} close={onClose}
    primary={{ label: busy ? "Создаю…" : "Создать черновик", disabled: !ready, hint: "Укажите код и название операции" }}
    onSubmit={() => onCreate(`${code.trim()} | ${name.trim()}`)}>
    {error && <div className="error-banner" role="alert">{error}</div>}
    <label>Код операции<input aria-label="Код операции" maxLength={60} value={code} onChange={(event) => setCode(event.target.value)} /></label>
    <label>Название операции<input aria-label="Название операции" maxLength={200} value={name} onChange={(event) => setName(event.target.value)} /></label>
  </ProjectWindow>;
}

/** Окно удаления шаблона-листа: сначала — какие ЭТК по нему собраны. Используемый шаблон удалить нельзя (сервер тоже
 *  отказывает, 409): карточки потеряли бы шаги, требование безопасности и дефекты операции. */
function DeleteSheetWindow({ item, onClose, onDeleted }: { item: TemplateSheet; onClose: () => void; onDeleted: (title: string) => void }) {
  const [usage, setUsage] = useState<TemplateSheetUsage | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    operationCardApi.sheetUsage(item.id).then(setUsage, (reason) => setError(failureText(reason, "Не удалось проверить, где стоит шаблон")));
  }, [item.id]);
  async function remove() {
    setBusy(true); setError("");
    try { const result = await techcardsApi.deleteTemplateSheet(item.id); onDeleted(result.title); }
    catch (reason) { setError(failureText(reason, "Не удалось удалить шаблон")); setBusy(false); }
  }
  const used = usage?.cards ?? [];
  const close = () => { if (!busy) onClose(); };
  return <PageWindow label="Удалить шаблон" size="confirm" close={close}><div className="panel">
    <h2>Удалить шаблон «{item.title}»?</h2>
    {error && <div className="error-banner" role="alert">{error}</div>}
    {!usage && !error && <div className="empty">Загрузка…</div>}
    {usage && used.length > 0 && <>
      <p className="warning-inline">Шаблон используют ЭТК ({used.length}) — удалять его нельзя: карточки потеряют шаги, требование безопасности и дефекты этой операции. Отредактируйте шаблон или выпустите ЭТК без этой операции.</p>
      <ul aria-label="ЭТК с этим шаблоном">{used.map((card) => <li key={card.id || `${card.project} ${card.item}`}>
        <a href={`?section=techcards&card=${encodeURIComponent(card.id)}`} target="_blank" rel="noreferrer">{card.project} {card.item}</a> — {card.status.toLowerCase()}
      </li>)}</ul>
    </>}
    {usage && used.length === 0 && <p>ЭТК этот шаблон не используют. Он уйдёт из базы, вернуть его нельзя.</p>}
    <div className="form-actions">
      {usage && used.length === 0 && <button type="button" className="primary danger" disabled={busy} onClick={() => void remove()}>{busy ? "Удаляю…" : "Удалить шаблон"}</button>}
      <button type="button" className="secondary" disabled={busy} onClick={close}>{used.length ? "Закрыть" : "Отмена"}</button>
    </div>
  </div></PageWindow>;
}

/** Удалить черновик без сохранения — окном ERP, а не окном браузера. */
function DropDraftWindow({ draft, busy, onClose, onDrop }: { draft: TemplateSheetDraft; busy: boolean; onClose: () => void; onDrop: () => void }) {
  const close = () => { if (!busy) onClose(); };
  return <PageWindow label="Удалить черновик" size="confirm" close={close}><div className="panel">
    <h2>Удалить черновик «{draftBase(draft)}»?</h2>
    <p>Набранное в черновике пропадёт, шаблон останется как есть.</p>
    <div className="form-actions">
      <button type="button" className="primary danger" disabled={busy} onClick={onDrop}>{busy ? "Удаляю…" : "Удалить черновик"}</button>
      <button type="button" className="secondary" disabled={busy} onClick={close}>Отмена</button>
    </div>
  </div></PageWindow>;
}

type Load = { state: "loading" } | { state: "ready" } | { state: "error"; text: string };

/** «Шаблоны-листы»: каталог БД.ТК и открытые черновики. */
export function TcTemplateSheets({ canEdit, onBack, onChanged }: { canEdit: boolean; onBack: () => void; onChanged: () => void }) {
  const [sheets, setSheets] = useState<TemplateSheet[]>([]);
  const [cards, setCards] = useState<Map<string, OperationCardSummary>>(new Map());
  const [drafts, setDrafts] = useState<TemplateSheetDraft[]>([]);
  const [load, setLoad] = useState<Load>({ state: "loading" });
  const [viewing, setViewing] = useState<string>(() => urlParam("sheet"));
  const [open, setOpen] = useState<OpenedDraft | null>(null);
  const [creating, setCreating] = useState(false);
  const [dropping, setDropping] = useState<TemplateSheetDraft | null>(null);
  const [deleting, setDeleting] = useState<TemplateSheet | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const wantedDraft = useRef(urlParam("draft"));

  async function read() {
    try {
      const [catalog, library] = await Promise.all([
        techcardsApi.templateSheets(),
        api<{ items: OperationCardSummary[] }>("/api/techcards/templates?include_archived=true"),
      ]);
      setSheets(catalog.list); setDrafts(catalog.drafts);
      setCards(new Map(library.items.map((item) => [item.id, item])));
      setLoad({ state: "ready" });
    } catch (reason) {
      setLoad({ state: "error", text: failureText(reason, "Не удалось загрузить шаблоны-листы") });
    }
  }
  useEffect(() => { void read(); }, []);
  // ?draft=<id>: окно правки листа после перезагрузки — черновик читается, ничего не записывается.
  useEffect(() => {
    const id = wantedDraft.current;
    if (!id || !canEdit) return;
    wantedDraft.current = "";
    techcardsApi.templateDraft(id).then((draft) => setOpen(draft), () => setUrlParam("draft", ""));
  }, [canEdit]);

  const rows = useMemo(() => sheets.map((sheet) => sheetRow(sheet, cards.get(sheet.id))), [sheets, cards]);
  const viewed = viewing ? rows.find((row) => row.id === viewing) : undefined;
  const anyArchived = rows.some((row) => row.archived);

  function view(id: string) { setViewing(id); setUrlParam("sheet", id); }
  function closeView() { setViewing(""); setUrlParam("sheet", ""); }
  function showDraft(draft: OpenedDraft | null) { setOpen(draft); setUrlParam("draft", draft?.id ?? ""); }

  async function act(run: () => Promise<void>, fallback: string) {
    setBusy(true); setError(""); setNotice("");
    try { await run(); } catch (reason) { setError(failureText(reason, fallback)); } finally { setBusy(false); }
  }
  const editSheet = (row: SheetRow) => act(async () => {
    const draft = await techcardsApi.openTemplateDraft(row.id, "");
    closeView(); showDraft(draft); await read();
  }, "Не удалось открыть лист");
  const createSheet = (title: string) => act(async () => {
    const draft = await techcardsApi.openTemplateDraft("", title);
    setCreating(false); showDraft(draft); await read();
  }, "Не удалось создать черновик");
  const resumeDraft = (id: string) => act(async () => { showDraft(await techcardsApi.templateDraft(id)); }, "Не удалось открыть черновик");
  const dropDraft = (draft: TemplateSheetDraft) => act(async () => {
    await techcardsApi.dropTemplateDraft(draft.id); setDropping(null); setNotice(`Черновик удалён: ${draftBase(draft)}`); await read();
  }, "Не удалось удалить черновик");

  const columns: DataColumn<SheetRow>[] = [
    // Ширины двух колонок с переносом: на 1366 «Удалить» в «Действиях» не уезжает за край окна (REF-W23).
    { key: "name", title: "Операция", value: (row) => row.name, wrap: true, maxWidth: 240 },
    { key: "code", title: "Код", value: (row) => row.code, render: (row) => row.code ? <span className="tps-code">{row.code}</span> : <span className="cell-empty">—</span> },
    { key: "category", title: "Категория", value: (row) => row.category, filter: true },
    ...(anyArchived ? [{ key: "archive", title: "Архив", filter: true, value: (row: SheetRow) => (row.archived ? "в архиве" : ""),
      render: (row: SheetRow) => row.archived ? <StatusChip status="в архиве" tone="neutral" /> : <span className="cell-empty">—</span> } satisfies DataColumn<SheetRow>] : []),
    { key: "steps", title: "Шагов", numeric: true, value: (row) => row.steps },
    { key: "tooling", title: "Оснастки", numeric: true, hidden: true, value: (row) => row.tooling },
    { key: "changed", title: "Изменено", value: (row) => row.sheet.updatedAt.slice(0, 10),
      render: (row) => <span className="tps-num">{formatDate(row.sheet.updatedAt.slice(0, 10))}</span> },
    { key: "who", title: "Кто изменил", wrap: true, maxWidth: 96, value: (row) => row.sheet.savedBy, render: (row) => row.sheet.savedBy || <span className="cell-empty">—</span> },
    ...(canEdit ? [{ key: "actions", title: "Действия", export: false, value: () => "",
      render: (row: SheetRow) => row.archived ? <span className="cell-empty">—</span> : <span className="tps-row-actions">
        {row.code && <button type="button" className="secondary small" disabled={busy} aria-label={`Править ${row.name} (${row.code})`}
          onClick={(event) => { event.stopPropagation(); openOperationCard(row.code); }}>Править</button>}
        <button type="button" className="secondary small tps-danger" disabled={busy} aria-label={`Удалить ${row.name} (${row.code || row.sheet.title})`}
          onClick={(event) => { event.stopPropagation(); setError(""); setNotice(""); setDeleting(row.sheet); }}>Удалить</button>
      </span> } satisfies DataColumn<SheetRow>] : []),
  ];

  return <article className="panel tps">
    <div className="tps-head">
      <button type="button" className="secondary small" onClick={onBack}>← Назад</button>
      <h2>Шаблоны-листы</h2>
      {load.state === "ready" && <span className="page-count">{rows.length}</span>}
    </div>
    {load.state === "error" && <div className="error-banner tps-retry" role="alert"><span>{load.text}</span>
      <button type="button" className="secondary small" onClick={() => { setLoad({ state: "loading" }); void read(); }}>Повторить</button></div>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {notice && <div className="success-banner" role="status">{notice}</div>}
    {drafts.length > 0 && <section className="tps-drafts" aria-label="Открытые черновики">
      <h3>Открытые черновики</h3>
      <table><tbody>{drafts.map((draft) => {
        const stale = (draft as OpenedDraft).stale;
        return <tr key={draft.id}>
          <td className="tps-draft-name">{draftBase(draft)}</td>
          <td className="tps-num">{draft.createdAt ? `открыт ${formatServerDateTime(draft.createdAt)}` : ""}</td>
          <td>{draft.createdBy}</td>
          <td>{stale ? <StatusChip status="устарел" tone="warning" /> : null}</td>
          <td className="tps-row-actions">{canEdit && <>
            <button type="button" className="secondary small" disabled={busy} onClick={() => void resumeDraft(draft.id)}>Открыть</button>
            <button type="button" className="secondary small tps-danger" disabled={busy} aria-label={`Удалить черновик ${draft.title}`} onClick={() => setDropping(draft)}>Удалить</button>
          </>}</td>
        </tr>;
      })}</tbody></table>
    </section>}
    <DataTable rows={load.state === "ready" ? rows : []} columns={columns} rowKey={(row) => row.id} storageKey="db:template-sheets" label="Шаблоны-листы"
      exportName="Шаблоны-листы" loading={load.state === "loading"} searchPlaceholder="Операция, код или категория"
      emptyText={load.state === "error" ? "Список не загрузился — нажмите «Повторить»." : "Ничего не найдено."}
      rowClassName={(row) => (row.archived ? "is-archived" : "")} onRowClick={(row) => view(row.id)} rowTitle={(row) => `Открыть лист: ${row.name}`}
      rowLabel={(row) => row.code || row.name}
      toolbar={canEdit ? <button type="button" className="primary small" disabled={busy || load.state !== "ready"} onClick={() => { setError(""); setCreating(true); }}>Новый шаблон</button> : undefined} />
    {viewed && <SheetWindow row={viewed} canEdit={canEdit} onClose={closeView} onEditGrid={() => void editSheet(viewed)}
      onDelete={() => { setDeleting(viewed.sheet); }} />}
    {open && <GridWindow key={open.id} draft={open} catalog={rows} onClose={() => { showDraft(null); void read(); }}
      onSaved={(text) => { showDraft(null); setNotice(text); void read(); onChanged(); }}
      onReplaced={(fresh) => { showDraft(fresh); void read(); }} />}
    {creating && <NewSheetWindow busy={busy} error={error} onClose={() => { setCreating(false); setError(""); }} onCreate={(title) => void createSheet(title)} />}
    {dropping && <DropDraftWindow draft={dropping} busy={busy} onClose={() => setDropping(null)} onDrop={() => void dropDraft(dropping)} />}
    {deleting && <DeleteSheetWindow item={deleting} onClose={() => setDeleting(null)} onDeleted={(title) => {
      setDeleting(null); closeView(); setNotice(`Шаблон удалён: ${title}`); void read(); onChanged();
    }} />}
  </article>;
}
