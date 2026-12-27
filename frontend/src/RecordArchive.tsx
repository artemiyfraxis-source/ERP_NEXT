import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { failureText, referencesApi, type BroughtCell, type RecordReissue, type RecordUsage, type TechOperationRecord, type TechOperationTab } from "./api";
import { DataTable, type DataColumn } from "./DataTable";
import { PageWindow } from "./PageWindow";
import { rememberRows } from "./referencePreload";
import { countLabel, plural } from "./format";
import { existingOf, useExistingRecord, type ExistingRow } from "./RecordWindow";
import { fieldTitle } from "./referenceLabels";
import { formatServerDateTime } from "./serverTime";
import { WindowHead } from "./WindowHead";
import "./OperationArchive.css";

/* Окна правки записей «Базы данных» (владелец 14.10: карточки и формы — только модальные окна) и «В архив» ошибочной записи
   (L15b, 22.12.2026): запись не удаляется — остаётся в базе со всеми данными и пропадает из списков и выбора; всё, что её уже
   называет (ЭТК, склад, наборы КБ), находит её как раньше. «Где используется» — только сведения, не запрет. */

/** Тот, кто правит запись в окне: пометить правку несохранённой, показать отказ в самом окне, закрыть окно. */
export type EditWindowControl = { setDirty: (dirty: boolean) => void; fail: (message: string) => void; cancel: () => void };

/** Окно формы записи. Закрытие с несохранённой правкой спрашивает, щелчок мимо окна его не закрывает. */
export function EditWindow({ label, title, size = "m", close, children }: {
  label: string;
  title: string;
  size?: "s" | "m";
  close: () => void;
  children: (control: EditWindowControl) => ReactNode;
}) {
  const [dirty, setDirty] = useState(false);
  const [asking, setAsking] = useState(false);
  const [error, setError] = useState("");
  const guardedClose = () => (dirty ? setAsking(true) : close());
  const control: EditWindowControl = { setDirty, fail: setError, cancel: guardedClose };
  return <>
    <PageWindow label={label} size={size} close={guardedClose}>
      <div className="panel db-edit">
        <div className="manual-stock-head"><h2>{title}</h2>
          <button type="button" className="rw-x" aria-label="Закрыть окно" title="Закрыть (Esc)" onClick={guardedClose}>×</button></div>
        {error && <div className="error-banner" role="alert">{error}</div>}
        {children(control)}
      </div>
    </PageWindow>
    {asking && <PageWindow label="Несохранённые изменения" size="confirm" close={() => setAsking(false)}><div className="panel">
      <h2>Закрыть без сохранения?</h2><p>Изменения в записи будут потеряны.</p>
      <div className="form-actions">
        <button type="button" className="primary" onClick={() => { setAsking(false); close(); }}>Закрыть без сохранения</button>
        <button type="button" className="secondary" onClick={() => setAsking(false)}>Продолжить правку</button>
      </div>
    </div></PageWindow>}
  </>;
}

/** Запись для окна «В архив» / «Вернуть из архива»: `archived` — она уже в архиве (тогда окно возвращает её); `mayRefuse` — терминал или
    наконечник: пока та же деталь есть у другой строки, сервер откажет при любой причине, поэтому окно сначала спрашивает его. */
export type ArchiveTarget = { id: string; name: string; mayRefuse?: boolean; archived?: { reason?: string; by?: string; at?: string } };

export const archiveTargetOf = (record: TechOperationRecord, name = recordName(record)): ArchiveTarget => ({
  id: record.id, name: name.replace(/^[\s/|]+|[\s/|]+$/g, "") || "запись",
  ...(record.tab === "ter" || record.tab === "lug" ? { mayRefuse: true } : {}),
  ...(record.archived ? { archived: { reason: record.archive_reason, by: record.archive_by, at: record.archive_at } } : {}),
});

/** `deletable` — база, где неиспользуемую запись ещё и удаляют: сказано, что можно именно с этой. */
export function UsageBlock({ usage, failed, deletable = false }: { usage: RecordUsage | null; failed: boolean; deletable?: boolean }) {
  if (failed) return <p className="oa-summary is-used" role="status">{deletable
    ? "Не удалось проверить, где используется. В архив перенести можно; удалить — только если её никто не называет, это проверит сервер."
    : "Не удалось проверить, где используется. В архив перенести можно: запись не удаляется."}</p>;
  if (!usage) return <p className="empty" role="status">Проверяю, где используется…</p>;
  if (!usage.total && usage.complete) return <p className="oa-summary" role="status">{deletable
    ? "Нигде не используется: можно перенести в архив или удалить." : "Нигде не используется."}</p>;
  const more = usage.total - usage.places.length;
  return <div className="ra-usage" role="status">
    {usage.total > 0 && <p className="oa-summary is-used">Используется: {countLabel(usage.total, ["место", "места", "мест"])}</p>}
    {usage.total > 0 && <ul className="ra-places">{usage.places.map((place) => <li key={place}>{place}</li>)}
      {more > 0 && <li className="muted">и ещё {more}</li>}</ul>}
    {!usage.complete && <p className="muted">Проверка не успела пройти все места — показано найденное.</p>}
    {deletable && usage.total > 0 && <p className="oa-summary">Удалить её нельзя, только перенести в архив.</p>}
  </div>;
}

const REISSUE_SHOWN = 10;

const cardNames = (cards: RecordReissue["cards"]) => cards.slice(0, REISSUE_SHOWN).map((card) => `${card.project} ${card.item}`.trim()).join(", ")
  + (cards.length > REISSUE_SHOWN ? ` и ещё ${cards.length - REISSUE_SHOWN}` : "");

/** Ячейки, которые возврат перепишет, — под заголовками таблицы; столбец и его ключ схемы — одна строка. */
function BroughtBlock({ brought }: { brought: BroughtCell[] }) {
  if (!brought.length) return null;
  const lines = [...new Set(brought.map((cell) => `${fieldTitle(cell.field)}: ${cell.old || "—"} → ${cell.new || "—"}`))];
  return <div className="ra-usage" role="status">
    <p className="oa-summary is-used">Возврат перепишет общие ячейки записи по действующей строке той же марки или артикула:</p>
    <ul className="ra-places">{lines.map((line) => <li key={line}>{line}</li>)}</ul>
  </div>;
}

/** Что действие меняет в выданных ЭТК — по проверке сервера (`/reissue`), до подтверждения. */
function ReissueBlock({ reissue, failed, back, name }: { reissue: RecordReissue | null; failed: boolean; back: boolean; name: string }) {
  if (failed || reissue?.failed) return <p className="oa-summary is-used" role="status">Не удалось проверить, получат ли выданные ЭТК новую редакцию.</p>;
  if (!reissue) return <p className="empty" role="status">Проверяю выданные ЭТК…</p>;
  const { cards } = reissue;
  const review = reissue.review ?? [];
  const n = cards.length;
  const gets = plural(n, ["получит", "получат", "получат"]);
  const when = reissue.auto ? "автоматически" : "при обновлении ЭТК вручную (автоматическое обновление выключено)";
  const what = back ? `${gets} новую редакцию по возвращаемой записи ${name} ${when}`
    : !reissue.twin ? `${gets} новую редакцию ${when} — действующей записи ${name} не останется, ЭТК возьмут данные всех архивных записей`
    : `${plural(n, ["перейдёт", "перейдут", "перейдут"])} на действующую запись ${reissue.twin} и ${gets} новую редакцию ${when}`;
  const checked = countLabel(reissue.total, ["выданной ЭТК", "выданных ЭТК", "выданных ЭТК"]);
  return <div className="ra-usage" role="status">
    {n > 0 && <p className="oa-summary is-used">{countLabel(n, ["выданная ЭТК", "выданные ЭТК", "выданных ЭТК"])} {what}: {cardNames(cards)}.</p>}
    {review.length > 0 && <p className="oa-summary is-used">Нужна проверка технолога, редакция сама не выйдет: {cardNames(review)}.</p>}
    {reissue.more > 0 ? <p className="oa-summary is-used">Проверено {reissue.checked} из {checked}, где запись названа так же; остальные могут получить новую редакцию.</p>
      : !n && !review.length && <p className="oa-summary">{reissue.total ? `Проверено ${checked}, где запись названа так же: они не изменятся.` : "Ни одна выданная ЭТК не называет запись так же."}</p>}
    <p className="muted">ЭТК, которые находят её по похожему названию, не проверялись — они тоже могут измениться.
      {reissue.pull && " Не проверялись и ЭТК других контактов, где усилие отрыва взято как самое частое: оно считается и по этой записи."}</p>
  </div>;
}

/** «В архив…» с местами, где запись используется, и обязательной причиной; для архивной — «Вернуть из архива». */
export function RecordArchiveWindow({ target, onDone, onDelete, close, replace = false }: {
  target: ArchiveTarget;
  onDone: (message: string) => Promise<void> | void;
  /** База, где запись ещё и удаляют («Термоусадка», «Оболочки»): кнопка есть, пока мест, где запись используется, не нашлось;
      последнее слово — у сервера. */
  onDelete?: () => void;
  close: () => void;
  /** Окно открыто из окна записи и встаёт на его место (`PageWindow replace`). */
  replace?: boolean;
}) {
  const back = Boolean(target.archived);
  const [usage, setUsage] = useState<RecordUsage | null>(null);
  const [usageFailed, setUsageFailed] = useState(false);
  const [reissue, setReissue] = useState<RecordReissue | null>(null);
  const [reissueFailed, setReissueFailed] = useState(false);
  const [brought, setBrought] = useState<BroughtCell[] | null>(null);
  const [broughtFailed, setBroughtFailed] = useState("");
  const [refused, setRefused] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // The other row a refusal names (the return plan's «why not», or the command's own refusal): opened from here (REF-W17).
  const [existing, setExisting] = useState<ExistingRow | null>(null);
  const other = useExistingRecord(existing, {}, () => setAttempt((value) => value + 1));
  const mayRefuse = Boolean(target.mayRefuse);
  useEffect(() => { // a quick answer of its own: the cells «Вернуть» rewrites, shown before the button opens, and why the server would refuse either command
    if (!back && !mayRefuse) return undefined;
    let live = true;
    setBroughtFailed("");
    referencesApi.recordReturnPlan(target.id).then((found) => {
      if (live) { setRefused(found.refused ?? ""); setBrought(found.brought); setExisting(existingOf({ body: found })); }
    },
      (reason_) => { if (live) setBroughtFailed(failureText(reason_, "Не удалось прочитать запись")); });
    return () => { live = false; };
  }, [back, mayRefuse, target.id, attempt]);
  // «В архив» without the answer (no connection, an older server) goes on: the server refuses by itself. «Вернуть» waits — it sends the cells it has shown.
  const asked = !mayRefuse || brought !== null || (!back && Boolean(broughtFailed));
  const goes = asked && !refused;
  const reasonField = useRef<HTMLTextAreaElement>(null);
  useEffect(() => { // the field comes after the answer: the window has taken the focus without it (PageWindow, `initialFocus`)
    if (mayRefuse && goes && typeof window.matchMedia === "function" && window.matchMedia("(pointer: fine)").matches) reasonField.current?.focus();
  }, [mayRefuse, goes]);
  useEffect(() => {
    if (!goes) return undefined;
    let live = true;
    if (!back) referencesApi.recordUsage(target.id).then((found) => {
      if (!live) return;
      setUsage(found);
      setUsageFailed(!found.complete && !found.total);
    }, () => { if (live) setUsageFailed(true); });
    // separately: the places (the cells of a return) come first and never wait for the check of the issued ETKs
    referencesApi.recordReissue(target.id).then((found) => { if (live) setReissue(found); },
      () => { if (live) setReissueFailed(true); });
    return () => { live = false; };
  }, [back, target.id, goes]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || !reason.trim()) return;
    setBusy(true); setError(""); setExisting(null);
    try {
      await (back ? referencesApi.unarchiveRecord(target.id, reason.trim(), brought ?? []) : referencesApi.archiveRecord(target.id, reason.trim()));
    } catch (failure) {
      setError(failureText(failure, back ? "Запись не возвращена из архива" : "Запись не перенесена в архив"));
      setExisting(existingOf(failure));
      setBusy(false);
      return;
    }
    setBusy(false);
    await onDone(back ? `Запись «${target.name}» возвращена из архива` : `Запись «${target.name}» перенесена в архив`);
  }

  const title = back ? "Вернуть из архива" : "В архив";
  const facts = target.archived;
  const waiting = back && brought === null;  // what the return rewrites is shown before it can be confirmed
  const quiet = reissue !== null && !reissue.touches;  // nothing an ETK reads changes, however it finds the record
  return <PageWindow label={`${title}: ${target.name}`} size="m" close={() => { if (!busy) close(); }} initialFocus="textarea" replace={replace}>
    <form className="panel oa-window" onSubmit={(event) => void submit(event)} aria-label={`${title}: ${target.name}`}>
      <WindowHead title={`${title}: ${target.name}`} close={() => { if (!busy) close(); }} />
      {back
        ? <dl className="oa-facts">
          <div><dt>В архиве с</dt><dd>{facts?.at ? formatServerDateTime(facts.at) : "—"}</dd></div>
          <div><dt>Кто перенёс</dt><dd>{facts?.by || "—"}</dd></div>
          <div className="ra-wide"><dt>Причина</dt><dd>{facts?.reason || "—"}</dd></div>
        </dl>
        : goes && <UsageBlock usage={usage} failed={usageFailed} deletable={Boolean(onDelete)} />}
      {refused && <div className="error-banner ra-refused" role="alert">{refused.split("\n").map((line) => <p key={line}>{line}</p>)}{other.button}</div>}
      {back && !refused && (broughtFailed
        ? <div className="error-banner" role="alert">{broughtFailed} <button type="button" className="secondary small" onClick={() => setAttempt((value) => value + 1)}>Повторить</button></div>
        : brought === null ? <p className="empty" role="status">Читаю запись…</p> : <BroughtBlock brought={brought} />)}
      {!back && !asked && <p className="empty" role="status">Читаю запись…</p>}
      {goes && <>
        {!quiet && <ReissueBlock reissue={reissue} failed={reissueFailed} back={back} name={target.name} />}
        {quiet && <p className="oa-summary">Выданные ЭТК не меняются.</p>}
        <p className="muted">{back
          ? "Запись вернётся в списки и в выбор: генератор, склад, привязки."
          : quiet
            ? "В архиве запись хранится со всеми данными, но пропадает из списков и выбора. ЭТК, склад и наборы КБ, которые её уже называют, находят её как раньше. Вернуть — «Архив» над таблицей."
            : "В архиве запись хранится со всеми данными, но пропадает из списков и выбора. Вернуть — «Архив» над таблицей."}</p>
        <label className="oa-reason">Причина<textarea ref={reasonField} aria-label="Причина" required maxLength={500} value={reason}
          placeholder={back ? "Почему запись снова нужна" : "Например: дубль 43030-0001, ошибка в артикуле"}
          onChange={(event) => setReason(event.target.value)} /></label>
      </>}
      {error && <div className="error-banner" role="alert">{error}{!refused && other.button}</div>}
      <div className="oa-actions">
        {onDelete && !back && (usage !== null || usageFailed) && !usage?.total
          && <button type="button" className="link-button danger-link" disabled={busy} onClick={onDelete}>Удалить запись…</button>}
        <button type="button" className="secondary" disabled={busy} onClick={close}>Отмена</button>
        {!refused && <button type="submit" className="primary" disabled={busy || waiting || !goes || !reason.trim()}>{busy ? "Записываю…" : title}</button>}
      </div>
    </form>
    {other.view}
  </PageWindow>;
}

/** Чип «Архив · N» в строке отборов таблицы базы: включён — вместо таблицы список архивных записей. */
export function ArchiveChip({ count, active, onToggle }: { count: number; active: boolean; onToggle: () => void }) {
  if (!count && !active) return null;
  return <button type="button" className={`calendar-chip ra-chip${active ? " active" : ""}`} aria-pressed={active} onClick={onToggle}
    title={active ? "Вернуться к действующим записям" : "Показать записи в архиве"}>
    Архив · {count}{active && <span aria-hidden="true"> ×</span>}
  </button>;
}

/** Чем базы называют запись: ключ и столбцы, по которым её узнают в самом списке (заголовок листа или ключ схемы). */
const COLUMNS_OF: Partial<Record<TechOperationTab, Array<[title: string, ...fields: string[]]>>> = {
  ter: [["Артикул", "terArticle"], ["Производитель", "terManufacturer", "Производитель"], ["Наименование", "terComponent", "Product Name"], ["Серия", "terSeries", "Series"]],
  coax: [["Артикул", "coaxArticle", "Артикул"], ["Тип", "coaxType", "Тип/Серия"], ["Кабель", "coaxWire", "Провод"]],
  mat: [["Наименование", "Наименование"], ["Артикул", "Артикул"], ["Производитель", "Производитель"]],
  prov: [["Марка", "Марка"], ["Цвет", "Цвет"]],
};
COLUMNS_OF.lug = COLUMNS_OF.ter;
COLUMNS_OF.heat_shrink = COLUMNS_OF.cov = [...COLUMNS_OF.mat!, ["Цвет", "Цвет"]];
const columnsOf = (tab: TechOperationTab) => COLUMNS_OF[tab] ?? [["Марка", "Марка"], ["Тип", "Тип провода"]];
const cellOf = (record: TechOperationRecord, fields: string[]) => fields.map((name) => (record.fields[name] ?? "").trim()).find(Boolean) ?? "";
/** Имя записи в заголовке окна: ключ и то, что отличает строки одного ключа (кабель разъёма, цвет провода). */
function recordName(record: TechOperationRecord): string {
  const [key, ...rest] = columnsOf(record.tab).map(([, ...fields]) => cellOf(record, fields));
  const differs = record.tab === "coax" ? rest[1] : record.tab === "prov" ? rest[0] : "";
  return [key, differs].filter(Boolean).join(" · ") || record.display_text;
}

/** Записи базы в архиве: когда, кто, почему; «Вернуть из архива» — в строке. `revision` — перечитать после действия. */
export function ArchivedRecords({ tab, label, canEdit, revision, onReturn, chips }: {
  tab: TechOperationTab;
  /** «Архив · N» включённый: щелчок — назад к действующим записям. */
  chips?: ReactNode;
  label: string;
  canEdit: boolean;
  revision: number;
  onReturn: (target: ArchiveTarget) => void;
}) {
  const [rows, setRows] = useState<TechOperationRecord[] | null>(null);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    setError("");
    referencesApi.techOperations(tab, "", 5000, false, true).then(
      (result) => {
        const archived = result.records.filter((record) => record.archived && record.tab === tab);
        rememberRows(tab, archived); // «Вернуть из архива» then leaves only this table out of date, not the whole base
        if (live) setRows(archived);
      },
      (reason) => { if (live) { setRows([]); setError(failureText(reason, "")); } });
    return () => { live = false; };
  }, [tab, revision, attempt]);
  const columns: DataColumn<TechOperationRecord>[] = [
    ...columnsOf(tab).map(([title, ...fields]): DataColumn<TechOperationRecord> => ({
      key: title, title, value: (row) => cellOf(row, fields), render: (row) => cellOf(row, fields) || <span className="muted">—</span> })),
    { key: "at", title: "В архиве с", value: (row) => row.archive_at ?? "", exportValue: (row) => (row.archive_at ? formatServerDateTime(row.archive_at) : ""),
      render: (row) => (row.archive_at ? <span className="ra-num">{formatServerDateTime(row.archive_at)}</span> : <span className="muted">—</span>) },
    { key: "by", title: "Кто", value: (row) => row.archive_by ?? "", render: (row) => row.archive_by || <span className="muted">—</span> },
    { key: "reason", title: "Причина", value: (row) => row.archive_reason ?? "", wrap: true, maxWidth: 480 },
    ...(canEdit ? [{ key: "actions", title: "", value: () => "", export: false, width: 170,
      render: (row: TechOperationRecord) => <button type="button" className="secondary small" onClick={() => onReturn(archiveTargetOf(row))}>Вернуть из архива</button> }] : []),
  ];
  if (rows === null) return <div className="empty" role="status">Загрузка…</div>;
  if (error) return <LoadFailed what={`${label} — архив`} reason={error} retry={() => { setRows(null); setAttempt((value) => value + 1); }} />;
  return <div className="ra-list">
    <DataTable
      label={`${label} — архив`}
      rows={rows}
      columns={columns}
      rowKey={(row) => row.id}
      storageKey={`db:archive:${tab}`}
      exportName={`${label} — архив`}
      emptyText="В архиве записей нет."
      frame
      chips={chips}
    />
  </div>;
}

/** Список базы не пришёл: честное состояние с «Повторить», а не пустая таблица (erp-screens §4). */
export function LoadFailed({ what, reason, retry }: { what: string; reason: string; retry: () => void }) {
  return <div className="rf-load-failed" role="alert">
    <p><strong>Не удалось загрузить «{what}»</strong> — записи не показаны, в базе они целы.{reason ? <span className="muted"> Ответ сервера: {reason}</span> : null}</p>
    <button type="button" className="secondary small" onClick={retry}>Повторить</button>
  </div>;
}
