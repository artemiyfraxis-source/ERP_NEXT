import { useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode, type RefObject, type SyntheticEvent } from "react";
import { DataTable, type DataCellEdit, type DataCellOption, type DataColumn } from "./DataTable";
import { formatDay, formatDayMonth } from "./format";
import { EtkSheet, GeneratorPane, useCardSetupUnits } from "./ProjectEtk";
import { EtkWindowHead } from "./EtkSheetShell";
import { usePendingGeneratorDraft } from "./useGeneratorDraft";
import { formatServerMoment } from "./serverTime";
import { OperationCard } from "./OperationCard";
import { NewOperationDialog, type NewOperationResult } from "./NewOperationDialog";
import { OperationArchiveDialog } from "./OperationArchiveDialog";
import { WindowHead } from "./WindowHead";
import { StatusChip } from "./StatusChip";
import { pfPending } from "./pfPropose";
import { categoryOrder, recordCategory } from "./etkOperation";
import { operationCardApi, type CardOpEdits, type VersionedOperationCard } from "./operationCardApi";
import {
  ApiError,
  failureText,
  referencesApi,
  techcardsApi,
  type OperationCardSummary,
  type OperationRecordEdit,
  type Principal,
  type ProjectTechcard,
  type TechOperationRecord,
} from "./api";
import { PageWindow } from "./PageWindow";
import { hasUnsaved } from "./EditSection";
import { deadlineText, NOT_BUILT, statusOf, techcardOrder, techcardsListApi, type TechcardRow } from "./techcardsListApi";
import "./techcards.css";
import { TcTemplateSheets } from "./TcTemplateSheets";
import { AddColumnButton, filledIn, ownCellEdit, useColumnRemoval } from "./CustomColumn";
import { baseLabel, groupModels, operationField } from "./equipmentModel";
import { CYCLE_COLUMNS, changedFields, cycleTimes, OP_TYPES, opFieldKey, timeByLength, withCycleTimes } from "./opFields";

/** Раздел строки операций: «Раздел» её шаблона, без него — по префиксу кода. */
const entryCategory = (entry: { code: string; template?: { category?: string } }) => recordCategory(entry.code, entry.template?.category ?? "");

/** Порядок строк по умолчанию: разделы как в чипах (`categoryOrder`), внутри — по названию (walk 21.12, TCT-14). */
export function sortOperationEntries<T extends { code: string; name: string; template?: { category?: string } }>(entries: T[]): T[] {
  const order = categoryOrder(entries.map(entryCategory));
  const rank = new Map(order.map((name, index) => [name, index]));
  const title = (entry: T) => entry.name || entry.code;
  return [...entries].sort((a, b) => (rank.get(entryCategory(a)) ?? order.length) - (rank.get(entryCategory(b)) ?? order.length)
    || title(a).localeCompare(title(b), "ru", { numeric: true, sensitivity: "base" }) || a.code.localeCompare(b.code, "ru"));
}


function opCode(fields: Record<string, string>) { return (fields.opNumber || fields["Номер"] || "").trim(); }

/** Cards of «Операции»: one per operation code — the templates' codes plus БД.ОП codes without a template (as
    `operationEntries` builds them), for the tab's count in «База данных». */
export function operationCardCount(templates: Array<{ code: string }>, opRows: Array<{ fields: Record<string, string> }>): number {
  const codes = new Set(templates.map((item) => item.code));
  opRows.forEach((row) => { const code = opCode(row.fields); if (code) codes.add(code); });
  return codes.size;
}

type OperationEntry = { key: string; code: string; name: string; template?: OperationCardSummary; op?: Record<string, string>; record?: TechOperationRecord };

/** Операция в архиве («В архив»): отмечена на шаблоне и на строке БД.ОП; видна только с «Показать архив». */
const entryArchived = (entry: OperationEntry) => Boolean(entry.template?.archived || entry.record?.archived);
const entryArchiveReason = (entry: OperationEntry) => entry.template?.archive_reason || entry.record?.archive_reason || "";
/** «Имя · 18.12.2026»: кто и когда перенёс в архив (из журнала). */
const entryArchiveWho = (entry: OperationEntry) => {
  const by = entry.template?.archive_by || entry.record?.archive_by || "";
  const at = entry.template?.archive_at || entry.record?.archive_at || "";
  return [by, at ? formatDay(at) : ""].filter(Boolean).join(" · ");
};

/** Свои столбцы БД.ОП («+ Столбец», владелец 14.10): видны в таблице операций сразу за кодом и правятся в ячейках у строк
    с записью БД.ОП (у шаблона без строки БД.ОП ячейка не правится). */
type OwnColumns = { names: string[]; canEdit: boolean; onEdited: () => Promise<unknown> | void; removeOf: (name: string) => (() => void) | undefined };

/** Правка строки БД.ОП прямо в таблице операций (владелец 17.10.2026: «все правки как в Экселе»): у кого право на базу.
    Машина / инструмент / аппликатор выбираются из БД.ОБ — там привязка операции к оборудованию (карточка оборудования
    её только показывает). */
type OpEditing = { canEdit: boolean; equipment: TechOperationRecord[] };

/** Разряд исполнителя комплекта ТД (opGrade): 1–6, пусто — по ЕТКС для семейства операции. */
const GRADE_OPTIONS: DataCellOption[] = [{ value: "", label: "по ЕТКС" }, ...["1", "2", "3", "4", "5", "6"].map((value) => ({ value, label: value }))];
const BY_ETKS = "Пусто — по умолчанию по ЕТКС для семейства операции (комплект ТД)";
// Поля комплекта ТД хранятся под ключами схемы: у строки их может ещё не быть — ячейка всё равно правится.
const tdKey = (key: string) => () => key;

const findKey = (pattern: RegExp) => (fields: Record<string, string>) => Object.keys(fields).find((key) => pattern.test(key.trim()));
const TIME_KEY = findKey(/^время операции/i);

/** Ячейка поля строки БД.ОП: старое значение сверяется, как в окне записи; поля нет у строки — не правится. */
function opCell(keyOf: (fields: Record<string, string>) => string | undefined, options?: (entry: OperationEntry) => DataCellOption[]): DataCellEdit<OperationEntry> {
  return {
    enabled: (entry) => Boolean(entry.record && keyOf(entry.record.fields)),
    value: (entry) => (entry.record ? entry.record.fields[keyOf(entry.record.fields) ?? ""] ?? "" : ""),
    save: async (entry, value) => {
      const key = entry.record && keyOf(entry.record.fields);
      if (!entry.record || !key) throw new Error("Нет строки БД.ОП");
      await referencesApi.editRecord(entry.record.id, [{ field: key, old: entry.record.fields[key] ?? "", value }]);
    },
    options,
  };
}

/** Ячейка циклограммы: вместе с ней пишутся пересчитанные «Время Чел» / «Время машины» / «Время операции» (как
    формулы листа). */
function cycleCell(label: string): DataCellEdit<OperationEntry> {
  const keyOf = (fields: Record<string, string>) => opFieldKey(fields, label);
  return {
    enabled: (entry) => Boolean(entry.record && keyOf(entry.record.fields)),
    value: (entry) => (entry.record ? entry.record.fields[keyOf(entry.record.fields) ?? ""] ?? "" : ""),
    save: async (entry, value) => {
      const key = entry.record && keyOf(entry.record.fields);
      if (!entry.record || !key) throw new Error("Нет строки БД.ОП");
      const edits = changedFields(entry.record.fields, withCycleTimes({ ...entry.record.fields, [key]: value }));
      if (edits.length) await referencesApi.editRecord(entry.record.id, edits);
    },
  };
}

const cycleSeconds = (value: number) => value.toLocaleString("ru-RU", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** Варианты оборудования для колонки БД.ОП: модели БД.ОБ того типа, что идёт в эту колонку, плюс стоящее значение. */
function equipmentChoices(equipment: TechOperationRecord[], column: string) {
  const bases = [...new Map(groupModels(equipment).filter((model) => model.base && model.role !== "supporting" && operationField(model.type) === column)
    .map((model) => [model.base, model])).values()].sort((a, b) => a.base.localeCompare(b.base, "ru"));
  return (entry: OperationEntry): DataCellOption[] => {
    const current = (entry.record?.fields[column] ?? "").trim();
    const options: DataCellOption[] = [{ value: "", label: "не задано" },
      ...bases.map((model) => ({ value: model.base, label: model.base, aliases: [model.name] }))];
    if (current && !bases.some((model) => model.base === current)) options.push({ value: current, label: `${current} (нет в БД.ОБ)` });
    return options;
  };
}

/** Варианты «Машина» таблицы: значение — хранимое «артикул/наименование» (ключ связи с БД.ОБ), подпись — «Наименование
    (артикул)» без пустой части, по алфавиту подписи. */
function machineOptions(choices: (entry: OperationEntry) => DataCellOption[]) {
  return (entry: OperationEntry): DataCellOption[] => {
    const [none, ...rest] = choices(entry);
    const missing = (option: DataCellOption) => option.label.endsWith(" (нет в БД.ОБ)");
    const known = rest.filter((option) => !missing(option)).map((option) => ({ ...option, label: baseLabel(option.value) }))
      .sort((a, b) => a.label.localeCompare(b.label, "ru"));
    // Стоящее значение, которого нет в БД.ОБ, — последним, как было.
    return [none, ...known, ...rest.filter(missing).map((option) => ({ ...option, label: `${baseLabel(option.value)} (нет в БД.ОБ)` }))];
  };
}

/** Операции таблицей (аудит БД-2: 139 карточек — это 6 500 px прокрутки, справочник читается строками): шаблоны ТК +
    операции БД.ОП без шаблона; категории — чипы с числом, строка целиком открывает карточку операции. */
function OperationsTable({ entries, onOpen, toolbar, own, editing, loading = false, loadError = false, showArchive = false, onArchive }: { entries: OperationEntry[]; onOpen: (entry: OperationEntry) => void; toolbar?: ReactNode; own?: OwnColumns; editing?: OpEditing; loading?: boolean; /** Список не пришёл — таблица пуста, текст ведёт к «Повторить». */ loadError?: boolean; showArchive?: boolean; onArchive?: (entry: OperationEntry) => void }) {
  // Время — из строки БД.ОП (её правят в ячейке), у шаблона без строки — из его норм.
  const seconds = (entry: OperationEntry) => entry.op?.tOp || entry.template?.norms?.operation_seconds || "";
  // Время пусто и не «по длине» — нормы нет (у строки БД.ОП с пустым временем тоже); справочник не загружен — не знаем.
  const noNorms = (entry: OperationEntry) => !String(seconds(entry)).trim() && !(entry.op && timeByLength(entry.op))
    && !(!entry.op && entry.template?.norms_known === false);
  const can = Boolean(editing?.canEdit);
  const equipment = editing?.equipment ?? [];
  // «Инструмент» и «Апликаторы / модули» в таблице не показываем (владелец, 18.10: пустые) — привязка в карточке операции.
  const machineChoices = useMemo(() => machineOptions(equipmentChoices(equipment, "Машина")), [equipment]);
  const machineColumn: DataColumn<OperationEntry> = {
    key: "machine", title: "Машина", value: (entry) => baseLabel(entry.op?.["Машина"] ?? ""),
    render: (entry) => entry.op?.["Машина"]?.trim() ? <span className="db-clip" title={baseLabel(entry.op["Машина"])}>{baseLabel(entry.op["Машина"])}</span> : <span className="cell-empty">—</span>,
    edit: can ? opCell((fields) => ("Машина" in fields ? "Машина" : undefined), machineChoices) : undefined,
  };
  const columns: DataColumn<OperationEntry>[] = [
    { key: "name", title: "Операция", value: (entry) => entry.name || entryCategory(entry) },
    { key: "code", title: "Код", value: (entry) => entry.code, render: (entry) => <span className="tr-code">{entry.code}</span> },
    ...(showArchive ? [{ key: "archive", title: "Архив", filter: true, value: (entry: OperationEntry) => entryArchived(entry) ? "в архиве" : "",
      render: (entry: OperationEntry) => entryArchived(entry)
        ? <StatusChip status="в архиве" tone="neutral" />
        : <span className="cell-empty">—</span> } satisfies DataColumn<OperationEntry>,
      { key: "archive-reason", title: "Причина архива", wrap: true, maxWidth: 220, value: (entry: OperationEntry) => entryArchiveReason(entry) },
      { key: "archive-who", title: "В архив перенёс", value: (entry: OperationEntry) => entryArchiveWho(entry) }] : []),
    { key: "category", title: "Категория", value: (entry) => entryCategory(entry), filter: true },
    ...(own?.names ?? []).map((name): DataColumn<OperationEntry> => ({
      key: `own:${name}`, title: name, value: (entry) => entry.op?.[name] ?? "", wrap: true, maxWidth: 160,
      edit: own?.canEdit ? ownCellEdit<OperationEntry>(name, (entry) => entry.record) : undefined,
      remove: own?.removeOf(name),
    })),
    { key: "steps", title: "Шагов", numeric: true, value: (entry) => entry.template?.steps ?? "" },
    { key: "controls", title: "Контролей", numeric: true, value: (entry) => entry.template ? entry.template.controls ?? 0 : "" },
    { key: "tooling", title: "Оснастки", numeric: true, value: (entry) => entry.template?.tooling ?? "" },
    machineColumn,
    { key: "profession", title: "Профессия", hint: BY_ETKS, wrap: true, maxWidth: 200, value: (entry) => entry.op?.opProfession?.trim() ?? "",
      render: (entry) => entry.op?.opProfession?.trim() || <span className="muted" title={BY_ETKS}>по ЕТКС</span>,
      edit: can ? opCell(tdKey("opProfession")) : undefined },
    { key: "grade", title: "Разряд", hint: BY_ETKS, numeric: true, value: (entry) => entry.op?.opGrade?.trim() ?? "",
      render: (entry) => entry.op?.opGrade?.trim() || <span className="muted" title={BY_ETKS}>по ЕТКС</span>,
      edit: can ? opCell(tdKey("opGrade"), () => GRADE_OPTIONS) : undefined },
    { key: "type", title: "Тип операции", value: (entry) => entry.op?.["Тип операции"]?.trim() ?? "",
      edit: can ? opCell((fields) => ("Тип операции" in fields ? "Тип операции" : undefined),
        () => [{ value: "", label: "не задано" }, ...OP_TYPES.map((type) => ({ value: type.value, label: `${type.value} — ${type.hint}` }))]) : undefined },
    // Циклограмма (лист БД.ОП, владелец 18.10): открыта в таблице, правится в ячейках; «Время, с» считается из неё.
    ...CYCLE_COLUMNS.map((item): DataColumn<OperationEntry> => ({
      key: item.id === "prep" ? "prep" : `cycle:${item.id}`, title: item.title, hint: item.hint, numeric: true,
      value: (entry) => (entry.op ? entry.op[opFieldKey(entry.op, item.label) ?? ""] ?? "" : ""),
      edit: can ? cycleCell(item.label) : undefined,
    })),
    { key: "seconds", title: "Время, с", numeric: true, hint: "Из циклограммы: большее из ручных работ (взять + ручные + снять ПФ) и машины (ход × ходов)",
      value: (entry) => seconds(entry),
      render: (entry) => {
        const cycle = entry.op ? cycleTimes(entry.op) : null;
        const stored = seconds(entry);
        if (cycle && Math.abs(cycle.operation - (Number(String(stored).replace(",", ".")) || 0)) > 0.005) {
          return <b className="danger-text" title={`По циклограмме ${cycleSeconds(cycle.operation)} с — поправьте ячейку циклограммы`}>{stored || "—"}</b>;
        }
        if (entry.op && timeByLength(entry.op)) return <span className="muted" title="В ЭТК — по длине: большее из ручных работ и (длина / прокат + ход × ходов)">по длине</span>;
        return stored ? stored : noNorms(entry) ? <b className="danger-text">нет норм</b> : <span className="cell-empty">—</span>;
      },
      // Есть циклограмма — время только из неё (как формула листа); нет — вводится руками.
      edit: can ? { ...opCell(TIME_KEY), enabled: (entry) => Boolean(entry.record && TIME_KEY(entry.record.fields) && !cycleTimes(entry.record.fields)) } : undefined },
    { key: "template", title: "Шаблон ТК", filter: true, value: (entry) => entry.template ? "есть" : "нет шаблона",
      render: (entry) => entry.template ? <span className="muted">есть</span> : <StatusChip status="нет шаблона" tone="warning" /> },
    { key: "changed", title: "Правка", value: (entry) => entry.template?.changed_at ?? "",
      render: (entry) => entry.template?.changed_at ? <span className="tr-edited">{formatDayMonth(entry.template.changed_at)}</span> : <span className="cell-empty">—</span> },
    // Текст шагов — только для поиска (флюс, жало, машина…), в таблице скрыт.
    { key: "text", title: "Текст шагов", hidden: true, value: (entry) => [entry.template?.first_step, entry.template?.step_text, ...Object.values(entry.op ?? {})].filter(Boolean).join(" ") },
  ];
  const presets = useMemo(() => {
    return [...categoryOrder(entries.map(entryCategory)).map((name) => ({ label: name, test: (entry: OperationEntry) => entryCategory(entry) === name })),
      { label: "Нет норм", test: noNorms }];
  }, [entries]);
  return <DataTable
    rows={entries}
    columns={columns}
    rowKey={(entry) => entry.key}
    storageKey="db:operations"
    label="Операции"
    exportName="Операции"
    presets={presets}
    presetCountsFollowSearch
    // «Время, с» по убыванию: операции без нормы — внизу, как по возрастанию.
    emptiesLast
    // Одна операция выбрана — одно окно «В архив» / «Вернуть из архива» со списком ЭТК, где она используется.
    bulkActions={onArchive ? [
      { label: "В архив", run: (rows) => onArchive(rows[0]), hidden: (rows) => rows.some(entryArchived),
        disabled: (rows) => rows.length !== 1, hint: (rows) => (rows.length !== 1 ? "Выберите одну операцию" : undefined) },
      { label: "Вернуть из архива", run: (rows) => onArchive(rows[0]), hidden: (rows) => rows.some((entry) => !entryArchived(entry)),
        disabled: (rows) => rows.length !== 1, hint: (rows) => (rows.length !== 1 ? "Выберите одну операцию" : undefined) },
    ] : undefined}
    rowClassName={(entry) => (entryArchived(entry) ? "is-archived" : "")}
    onRowClick={onOpen}
    rowTitle={(entry) => `Открыть: ${entry.name || entry.code}`}
    rowLabel={(entry) => entry.code}
    onEdited={own?.onEdited}
    toolbar={toolbar}
    loading={loading}
    emptyText={loadError ? "Список операций не загрузился — нажмите «Повторить»." : "Ничего не найдено."}
  />;
}

/** «Карточка проекта»: в карточку проекта, откуда открывают ЭТК. */
function backToProject(project: string) {
  const url = new URL(window.location.href);
  url.searchParams.set("section", "projects");
  url.searchParams.delete("card");
  url.searchParams.set("project", project);
  window.history.pushState({}, "", url);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

const urlParam = (name: string) => new URLSearchParams(window.location.search).get(name) ?? "";

/** Параметр адреса без новой записи в истории: перезагрузка и ссылка открывают то же окно, «Назад» уводит из раздела, как
    раньше (popstate пересоздаёт страницу — список терял бы прокрутку). */
function setUrlParam(name: string, value: string) {
  const url = new URL(window.location.href);
  if (value) url.searchParams.set(name, value); else url.searchParams.delete(name);
  window.history.replaceState(window.history.state, "", url);
}

/** Строка списка из карточки, которую вернула правка в окне: список не перечитывается после каждой правки. */
export function rowOf(card: ProjectTechcard): TechcardRow {
  const operations = Array.isArray(card.document?.operations) ? (card.document.operations as unknown[]).filter((op) => op && typeof op === "object").length : 0;
  return {
    id: card.id, version: card.version, project: card.project, item_index: card.item_index, product_name: card.product_name,
    deadline: card.deadline, status: card.status, revision: card.revision, has_document: card.document !== null, operations,
    pf_pending: pfPending(card), review_note: card.review_note ?? null, updated_at: card.updated_at, issued_at: card.issued_at, issued_local: card.issued_local,
  };
}

const EDITABLE = "input, textarea, select";
const editable = (target: EventTarget | null) => target instanceof HTMLElement && (target.matches(EDITABLE) || target.isContentEditable);

/** Формы, которые сами сообщают «есть несохранённое» (лист ЭТК: правка операции, размеры зачистки — `onDirtyChange`),
    несут `data-reports-dirty`: их ввод окно не считает своим — после «Отмена» или «Изменений нет» окно не спрашивает. */
const REPORTS_DIRTY = "[data-reports-dirty]";
const reportsDirty = (target: EventTarget | null) => target instanceof Element && Boolean(target.closest(REPORTS_DIRTY));

/** Защита окна от потери набранного:
    - Esc в поле ввода окна окно не закрывает — только снимает фокус с поля; закрывает Esc на самом окне;
    - `dirty()` — что сообщили формы окна сами (источник правды для них); ввод в окне (`input` / `change`) с открытия или
      с последнего сохранения — только в формах, которые не сообщают; открытая строка «Сохранить» (`.tc-bar`) или блок
      с несохранённым — и ×, Esc, «Карточка проекта» сначала спрашивают окном ERP. */
function useWindowGuard(box: RefObject<HTMLElement | null>, dirty: () => boolean = () => false, { barIsDirty = true }: {
  /** Открытая строка «Сохранить» (`.tc-bar`) считается несохранённым; карточка операции сообщает о правке сама — false. */
  barIsDirty?: boolean } = {}) {
  const touched = useRef(false);
  const [pending, setPending] = useState<(() => void) | null>(null);
  const guard = (proceed: () => void) => {
    if (touched.current || dirty() || (barIsDirty && box.current?.querySelector(".tc-bar")) || hasUnsaved()) setPending(() => proceed);
    else proceed();
  };
  const dialog = pending && <PageWindow label="Несохранённые правки" size="confirm" close={() => setPending(null)}><div className="panel">
    <h2>Закрыть без сохранения?</h2>
    <p>В окне есть несохранённый ввод: если закрыть окно сейчас, он пропадёт.</p>
    <div className="form-actions">
      <button type="button" className="secondary danger-text" onClick={() => { const run = pending; setPending(null); touched.current = false; run(); }}>Закрыть без сохранения</button>
      <button type="button" className="primary" onClick={() => setPending(null)}>Вернуться к правке</button>
    </div>
  </div></PageWindow>;
  const fieldProps = {
    onInput: (event: SyntheticEvent) => { if (!reportsDirty(event.target)) touched.current = true; },
    onChange: (event: SyntheticEvent) => { if (!reportsDirty(event.target)) touched.current = true; },
    onKeyDown: (event: ReactKeyboardEvent) => {
      if (event.key !== "Escape" || !editable(event.target)) return;
      event.stopPropagation();
      (event.target as HTMLElement).blur();
    },
  };
  return { guard, dialog, fieldProps, saved: () => { touched.current = false; } };
}

type Opened = { id: string; card: ProjectTechcard | null; error: string };

/** ЭТК изделия окном поверх списка (владелец: записи открываются окнами; аудит 09.12 «одно окно ЭТК по клику на
    строку»): список остаётся на месте и с той же прокруткой, у окна своя прокрутка, адрес помнит `?card=`. */
function TechcardWindow({ row, opened, principal, canGenerate, onChange, close }: {
  row: TechcardRow | undefined; opened: Opened; principal: Principal; canGenerate: boolean;
  onChange: (card: ProjectTechcard) => void; close: () => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  // Лист ЭТК сообщает о несохранённом сам (onDirtyChange); правка операции открыта на его месте — шапка окна и
  // генератор скрыты, × и Esc у правки свои (назад к листу).
  const etkDirty = useRef(false);
  const genDirty = useRef(false);
  const [editing, setEditing] = useState(false);
  const { guard, dialog: ask, fieldProps, saved } = useWindowGuard(box, () => etkDirty.current || genDirty.current);
  const guardedClose = () => guard(close);
  // Сохранение в окне вернуло карточку — набранное записано, флаг ввода сбрасывается.
  const changed = (updated: ProjectTechcard) => { saved(); onChange(updated); };
  const card = opened.card;
  const issued = card?.status === "Выдана";
  // Тело окна — лист ЭТК или генератор (RD9: генератор живёт в теле окна, не под листом). Не собранная ЭТК открывается
  // генератором, собранная (черновик или выданная) — листом. Генератор, раз открытый, остаётся в памяти.
  const [view, setView] = useState<"sheet" | "generator">("sheet");
  const [genOpened, setGenOpened] = useState(false);
  const [seenId, setSeenId] = useState("");
  if (card && card.id !== seenId) {
    setSeenId(card.id);
    // Нечего показать листом (ЭТК ещё не собрана) — сразу генератор; собранный черновик и выданная — листом.
    const toGenerator = canGenerate && card.status !== "Выдана" && !card.document;
    setView(toGenerator ? "generator" : "sheet");
    setGenOpened(toGenerator);
  }
  const openGenerator = () => { setView("generator"); setGenOpened(true); box.current?.closest(".page-window")?.scrollTo?.({ top: 0 }); };
  const pending = usePendingGeneratorDraft({ user: canGenerate ? principal.user.id : undefined, project: card?.project ?? "", index: card?.item_index ?? "", document: card?.document });
  const [notice, setNotice] = useState("");
  const setupUnits = useCardSetupUnits(card?.id ?? "");
  const head = card ?? row;
  const label = head ? `ЭТК ${head.project} · ${head.item_index}` : "ЭТК";
  const genTab = issued ? "Пересборка" : "Генератор";
  // Окно ЭТК и генератор — окно-таблица (провода, разъёмы, операции): по ширине таблицы, до 96 % экрана (PRINCIPLES «Ширина»).
  return <PageWindow label={label} size="table" close={guardedClose}>
    <div ref={box} className="panel tc-window" {...fieldProps}>
      {!editing && (card
        ? <EtkWindowHead card={card} close={guardedClose}>
          <button type="button" className="secondary small" title="Открыть карточку проекта" onClick={() => guard(() => backToProject(card.project))}>Карточка проекта {card.project}</button>
        </EtkWindowHead>
        : <WindowHead close={guardedClose} title={head ? `${head.project} · ${head.item_index}` : "Техкарта"} sub={head?.product_name}>
          {head && <StatusChip status={head.status} />}
          {head && <button type="button" className="secondary small" title="Открыть карточку проекта" onClick={() => guard(() => backToProject(head.project))}>Карточка проекта {head.project}</button>}
        </WindowHead>)}
      {opened.error && <div className="error-banner" role="alert">{opened.error}</div>}
      {!card && !opened.error && <p className="empty">Загрузка…</p>}
      {notice && !editing && <div className="success-banner" role="status">{notice}</div>}
      {/* Лист выданной ЭТК — без второй полосы вкладок: «Пересобрать» стоит в нижней полосе листа; полоса остаётся у черновика и в генераторе (назад к листу). */}
      {card && canGenerate && !editing && (view === "generator" || !issued || pending) && <div className="tc-window-views">
        {(view === "generator" || !issued) && <div className="seg-tabs sub" role="tablist" aria-label="ЭТК или генератор">
          <button type="button" role="tab" aria-selected={view === "sheet"} className={view === "sheet" ? "on" : ""} onClick={() => setView("sheet")}>
            {issued ? `Лист ЭТК · ревизия ${card.revision}` : "Лист ЭТК"}</button>
          <button type="button" role="tab" aria-selected={view === "generator"} className={view === "generator" ? "on" : ""} onClick={openGenerator}>{genTab}</button>
        </div>}
        {issued && pending && view === "sheet" && <span className="tc-window-pending" role="status">
          Черновик пересборки от {formatServerMoment(pending)}, не выпущен · <button type="button" className="link-button" onClick={openGenerator}>Открыть</button></span>}
      </div>}
      {card && <article className="project-etk tc-etk">
        <div className="etk-part" hidden={view !== "sheet" && canGenerate}>
          <EtkSheet card={card} principal={principal} compactHead title={<strong>ЭТК</strong>} setupUnits={setupUnits} onChange={changed} onRebuild={issued && canGenerate ? openGenerator : undefined}
            onDirtyChange={(dirty) => { etkDirty.current = dirty; }}
            onEditingChange={(value) => { setEditing(value); if (value) box.current?.closest(".page-window")?.scrollTo?.({ top: 0 }); }} />
        </div>
        {canGenerate && genOpened && <div className="etk-part" hidden={editing || view !== "generator"}>
          <GeneratorPane key={card.id} card={card} principal={principal} onChange={changed} onDirtyChange={(dirty) => { genDirty.current = dirty; }} onDone={(updated, message) => {
            // Выпущенная ЭТК открывается листом; итог — строкой наверху окна. Черновик остаётся в генераторе.
            if (updated.status === "Выдана") setView("sheet");
            setNotice(message);
            box.current?.closest(".page-window")?.scrollTo({ top: 0 });
          }} />
        </div>}
      </article>}
    </div>
    {ask}
  </PageWindow>;
}

/** Карточка операции окном поверх таблицы (таблица с поиском остаётся под ним, `?op=` помнит код). Несохранённое
    карточка сообщает сама (`dirty`: правка шаблона или параметров) — открытая без правки закрывается без вопроса. */
function OperationWindow({ code, close, dirty, children }: { code: string; close: () => void; dirty: () => boolean; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  const { guard, dialog: ask, fieldProps } = useWindowGuard(box, dirty, { barIsDirty: false });
  const guardedClose = () => guard(close);
  return <PageWindow label={`Операция ${code}`} size="table" close={guardedClose}>
    <div ref={box} className="tc-op-window" data-reports-dirty="" {...fieldProps}>
      {/* Название и код — в листе карточки ниже; шапка окна — что это за окно и × */}
      <WindowHead close={guardedClose} title="Карточка операции" />
      {children}
    </div>
    {ask}
  </PageWindow>;
}

/** NAV-1: «Техкарты проектов» and «Шаблоны техкарт» are separate sections, as in SUPPLYMAP; without `view` both show.
    `embedded`: the templates view as a tab of «База данных» — the tab bar is the heading. */
export function TechcardsPage({ principal, view, embedded = false, onCount }: { principal: Principal; view?: "projects" | "templates"; embedded?: boolean; /** Сколько операций показано в таблице (с архивом или без) — счётчик вкладки «Операции». */ onCount?: (count: number) => void }) {
  const showProjects = view !== "templates";
  const showLibrary = view !== "projects";
  // null — список ещё не пришёл (или не пришёл с ошибкой): пустой текст «Техкарт пока нет» только после ответа.
  const [cards, setCards] = useState<TechcardRow[] | null>(null);
  const [listError, setListError] = useState("");
  const [templates, setTemplates] = useState<OperationCardSummary[]>([]);
  const [selectedTemplateId, setSelectedTemplateId] = useState("");
  // БД.ОП rows (only with the reference-book grant): op-only operations become cards too, and every card shows its row.
  const [opRows, setOpRows] = useState<TechOperationRecord[]>([]);
  // The library and the БД.ОП rows came (or failed): until then the list says «Загрузка…», not «Ничего не найдено».
  const [libraryReady, setLibraryReady] = useState(false);
  const [opsReady, setOpsReady] = useState(false);
  const [selectedOpCode, setSelectedOpCode] = useState("");
  const [templateDetail, setTemplateDetail] = useState<VersionedOperationCard | null>(null);
  // «Шаблоны-листы» помнит адрес (`?sheets=1`): перезагрузка открывает их же.
  const [sheetsOpen, setSheetsShown] = useState(() => view !== "projects" && urlParam("sheets") === "1");
  const setSheetsOpen = (open: boolean) => { setSheetsShown(open); setUrlParam("sheets", open ? "1" : ""); };
  // Не пришёл список шаблонов или строк БД.ОП — таблица не строится из половины данных: ошибка и «Повторить».
  const [libraryError, setLibraryError] = useState("");
  const [opsError, setOpsError] = useState("");
  const opDirty = useRef(false);
  const [newOpOpen, setNewOpOpen] = useState(false);
  // «Показать архив»: списки операций и шаблонов читаются с `include_archived`; без него архивных операций нет нигде в выборе.
  const [showArchive, setShowArchive] = useState(false);
  const archiveRef = useRef(false);
  archiveRef.current = showArchive;
  const [archiveFor, setArchiveFor] = useState<{ code: string; name: string; archived: boolean } | null>(null);
  const readLibrary = () => techcardsApi.templates(archiveRef.current);
  // Код только что созданной операции: её карточка открывается сразу в «Править».
  const [freshCode, setFreshCode] = useState("");
  // ?project= — opened as «Карточка проекта» from the production plan: only that project's cards.
  const [projectFilter, setProjectFilter] = useState(() => urlParam("project"));
  // ?card= — открытая ЭТК (строка списка, вкладки «Генератор» / «ТК КБn» карточки проекта, ссылка): окно поверх списка.
  const [openId, setOpenId] = useState(() => (view === "templates" ? "" : urlParam("card")));
  const [opened, setOpened] = useState<Opened>({ id: "", card: null, error: "" });
  // Ссылка на техкарту, которой нет (удалена, опечатка): так и сказано, чужая карточка не открывается.
  const [missingCard, setMissingCard] = useState(false);
  // Последняя открытая строка подсвечена: после закрытия окна видно, где был.
  const [lastId, setLastId] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  // ID-3: the matrix alone decides — «Техкарты проектов» edit for cards, «Генератор техкарт» (tcgen) for the builder.
  const canEditTemplates = principal.permissions.erptctpl === "edit";
  const canGenerate = Boolean(principal.permissions.tcgen);
  const canEditCards = principal.permissions.techcards === "edit";
  const [removing, setRemoving] = useState<TechcardRow | null>(null);
  const [removeError, setRemoveError] = useState("");
  const [removeBusy, setRemoveBusy] = useState(false);
  const [removePreview, setRemovePreview] = useState<{ holds: string[]; steps: string[]; lost: string[]; drafts: string[] } | null>(null);
  useEffect(() => {
    setRemovePreview(null);
    if (!removing) return;
    let live = true;
    techcardsListApi.deletePreview(removing.id).then(
      (view) => { if (live) setRemovePreview({ holds: view.holds ?? [], steps: view.steps ?? [], lost: view.lost ?? [], drafts: view.drafts ?? [] }); },
      (reason) => { if (live) setRemoveError(failureText(reason, "Не удалось проверить, можно ли удалить карточку ТК")); },
    );
    return () => { live = false; };
  }, [removing]);
  const shownCards = useMemo(() => {
    const project = projectFilter.trim().toLocaleUpperCase("ru-RU");
    const rows = cards ?? [];
    return project ? rows.filter((card) => card.project.toLocaleUpperCase("ru-RU") === project) : rows;
  }, [cards, projectFilter]);
  const anyDeadline = shownCards.some((card) => card.deadline);
  const anyHeld = shownCards.some((card) => statusOf(card) === NOT_BUILT && Boolean(card.delete_holds?.length));
  const cardColumns: DataColumn<TechcardRow>[] = [
    { key: "project", title: "Проект", value: (card) => card.project },
    { key: "kb", title: "КБ", value: (card) => card.item_index },
    { key: "item", title: "Изделие", value: (card) => card.product_name, wrap: true, minWidth: 240, maxWidth: 480 },
    { key: "status", title: "Статус", value: statusOf, render: (card) => <StatusChip status={statusOf(card)} /> },
    { key: "revision", title: "Ревизия", value: (card) => card.revision || "", numeric: true },
    { key: "operations", title: "Операций", value: (card) => card.operations || "", numeric: true },
    // ЭТК со схемой «по ПФ на операцию» — технолог проходит их в «Править ПФ» (владелец 13.10).
    { key: "pf", title: "ПФ", value: (card) => (card.pf_pending ? "не настроены" : card.has_document ? "настроены" : ""),
      render: (card) => (card.pf_pending ? <StatusChip status="не настроены" tone="warning" /> : card.has_document ? <span className="muted">настроены</span> : <span className="cell-empty">—</span>) },
    // «Срок» карточки; на проде у карточек его нет — пустой столбец не показываем (правило: колонки с данными).
    ...(anyDeadline ? [{ key: "deadline", title: "Срок сдачи", value: (card: TechcardRow) => card.deadline ?? "",
      render: (card: TechcardRow) => (card.deadline ? deadlineText(card.deadline) : <span className="cell-empty">—</span>) }] : []),
    // Действие строки — в её последней ячейке, всегда видно; только там, где удаление пройдёт: сервер вместе со списком
    // присылает, что держит каждую не собранную карточку («delete_holds»), и ячейка говорит это словами.
    ...(canEditCards ? [{ key: "__delete", title: "", value: () => "", export: false,
      // Причина забирает свободную ширину таблицы и переносится, только когда её нет; без причин колонка — 150 px, как была.
      ...(anyHeld ? { wrap: true, grow: true, minWidth: 96 } : { width: 150 }),
      render: (card: TechcardRow) => {
        if (statusOf(card) !== NOT_BUILT || !card.delete_holds) return null;
        // Причина — целиком, все держатели: переносится в ячейке (`.tc-hold`), не обрезается.
        if (card.delete_holds.length) {
          const reason = `держит: ${card.delete_holds.join(", ")}`;
          return <span className="muted tc-hold" title={`Удалить нельзя — ${reason}`}>{reason}</span>;
        }
        return <button type="button" className="secondary small tc-row-del" aria-label={`Удалить карточку ТК ${card.project} · ${card.item_index}`}
          onClick={(event) => { event.stopPropagation(); setRemoving(card); setRemoveError(""); }}>Удалить</button>;
      } }] : []),
  ];
  // Одна запись на код операции — один шаблон (миграция 0192).
  const records = templates;
  const opByCode = useMemo(() => {
    const byCode = new Map<string, TechOperationRecord>();
    opRows.forEach((row) => { const code = opCode(row.fields); if (code && !byCode.has(code)) byCode.set(code, row); });
    return byCode;
  }, [opRows]);
  // Operations and templates are one entity keyed by code: 107 templates ⊂ 139 БД.ОП rows (owner 29.09.2026 «лучше на карточки»).
  const operationEntries = useMemo<OperationEntry[]>(() => {
    const entries: OperationEntry[] = records.map((item) => ({ key: item.id, code: item.code, name: item.name, template: item, op: opByCode.get(item.code)?.fields, record: opByCode.get(item.code) }));
    const known = new Set(records.map((item) => item.code));
    opByCode.forEach((record, code) => {
      if (!known.has(code)) entries.push({ key: `op:${code}`, code, name: record.fields.opName || record.fields["Название"] || "", op: record.fields, record });
    });
    return sortOperationEntries(entries);
  }, [records, opByCode]);
  const loadError = [libraryError, opsError].filter(Boolean).join(" · ");
  useEffect(() => { if (onCount && libraryReady && opsReady && !loadError) onCount(operationEntries.length); }, [onCount, libraryReady, opsReady, loadError, operationEntries.length]);
  const selectedOp = selectedOpCode ? opByCode.get(selectedOpCode) : undefined;
  const canEditOps = principal.permissions.erpref === "edit";
  const canCreateOp = canEditTemplates && canEditOps;
  const [opOwn, setOpOwn] = useState<string[]>([]);
  // БД.ОБ — варианты «Машина / Инструмент / Аппликаторы» в ячейках таблицы операций.
  const [equipment, setEquipment] = useState<TechOperationRecord[]>([]);
  useEffect(() => {
    if (!showLibrary || !canEditOps) return;
    void referencesApi.techOperations("ob", "", 5000).then((result) => setEquipment(result.records)).catch(() => setEquipment([]));
  }, [showLibrary, canEditOps]);
  // Щелчок по строке у технолога открывает шаблон сразу в правке (владелец 17.10: «по нажатию — правка техкарты сразу»).
  const [editOnOpen, setEditOnOpen] = useState(false);
  async function loadOps() {
    try {
      const result = await referencesApi.techOperations("op", "", 5000, false, archiveRef.current);
      setOpRows(result.records);
      setOpOwn(result.custom_columns ?? []);
      setOpsError("");
    } catch (reason) {
      setOpsError(failureText(reason, "Не удалось загрузить строки операций (БД.ОП)"));
    }
  }
  const opRemoval = useColumnRemoval("op", canEditOps, (name) => filledIn(opRows, name), async (name) => {
    await loadOps().catch(() => undefined);
    setError(""); setNotice(`Столбец «${name}» удалён`);
  });
  async function opCreated(result: NewOperationResult) {
    setNewOpOpen(false);
    setOpRows((rows) => [...rows.filter((row) => row.id !== result.record.id), result.record]);
    const library = await readLibrary().then((value) => value.items, () => templates);
    setTemplates(library);
    const made = result.templates[0];
    setFreshCode(result.code);
    setNotice(`Операция ${result.code} создана`);
    setUrlParam("op", result.code);
    if (made) { setSelectedOpCode(""); setSelectedTemplateId(made.id); } else setSelectedOpCode(result.code);
  }
  /** «Показать архив» включён/выключен: оба списка читаются заново (с архивом или без него). */
  function toggleArchive(on: boolean) {
    archiveRef.current = on;
    setShowArchive(on);
    void loadLibrary();
    if (canEditOps) void loadOps().catch(() => undefined);
  }
  const canArchive = canEditOps && canEditTemplates;
  /** «В архив» / «Вернуть» сделано: списки заново; архивная операция без «Показать архив» из списка уходит — её окно закрывается. */
  async function archiveDone(result: { code: string; archived: boolean }) {
    const name = archiveFor?.name || result.code;
    setArchiveFor(null);
    setError("");
    setNotice(result.archived ? `Операция ${result.code} — «${name}» — в архиве` : `Операция ${result.code} возвращена из архива`);
    await Promise.all([loadLibrary(), canEditOps ? loadOps().catch(() => undefined) : undefined]);
    if (result.archived && !archiveRef.current) { closeOperation(); return; }
    if (selectedTemplateId) void operationCardApi.card(selectedTemplateId).then(setTemplateDetail).catch(() => undefined);
  }
  const replaceOp = (record: TechOperationRecord) => setOpRows((rows) => rows.map((row) => (row.id === record.id ? record : row)));
  /** Карточка операции — окно поверх таблицы; `?op=<код>` помнит её для перезагрузки и ссылки. */
  function openOperation(entry: OperationEntry, edit: boolean) {
    setNotice("");
    opDirty.current = false;
    setUrlParam("op", entry.code);
    if (entry.template) { setSelectedOpCode(""); setEditOnOpen(edit); setSelectedTemplateId(entry.template.id); } else setSelectedOpCode(entry.code);
  }
  function closeOperation() {
    opDirty.current = false;
    setSelectedOpCode(""); setSelectedTemplateId(""); setFreshCode(""); setEditOnOpen(false); setUrlParam("op", "");
  }
  // ?op=<код> при открытии раздела: карточка открывается, когда пришли шаблоны и строки БД.ОП (только просмотр).
  const [wantedOp, setWantedOp] = useState(() => (showLibrary ? urlParam("op") : ""));
  useEffect(() => {
    if (!wantedOp || !libraryReady || !opsReady || loadError) return;
    const entry = operationEntries.find((item) => item.code === wantedOp);
    setWantedOp("");
    if (entry) openOperation(entry, false); else setUrlParam("op", "");
  }, [wantedOp, libraryReady, opsReady, operationEntries, loadError]);

  /** Список — сводки без ЭТК; саму ЭТК окно читает по id. */
  async function loadCards() {
    setListError("");
    try {
      const result = await techcardsListApi.list();
      setCards([...result.items].sort(techcardOrder));
    } catch (reason) {
      setListError(failureText(reason, "Не удалось загрузить техкарты"));
    }
  }

  async function loadLibrary() {
    try {
      setTemplates((await readLibrary()).items);
      setLibraryError("");
    } catch (reason) {
      setLibraryError(failureText(reason, "Не удалось загрузить шаблоны техкарт"));
    } finally {
      setLibraryReady(true);
    }
  }

  useEffect(() => {
    if (showProjects) void loadCards();
    if (showLibrary) void loadLibrary(); else setLibraryReady(true);
  }, []);
  // Открытая ЭТК: читается целиком по id (её же видит ссылка `?card=`); чужая или удалённая — «не найдена».
  useEffect(() => {
    let live = true;
    setOpened({ id: openId, card: null, error: "" });
    if (!openId) return;
    void techcardsApi.get(openId).then((card) => { if (live) setOpened({ id: openId, card, error: "" }); }, (reason) => {
      if (!live) return;
      if (reason instanceof ApiError && (reason.status === 404 || reason.status === 422)) { closeCard(); setMissingCard(true); return; }
      setOpened({ id: openId, card: null, error: failureText(reason, "Техкарта не открылась") });
    });
    return () => { live = false; };
  }, [openId]);
  function openCard(id: string) {
    setMissingCard(false); setLastId(id); setOpenId(id); setUrlParam("card", id);
  }
  function closeCard() {
    setOpenId(""); setUrlParam("card", "");
  }
  function allProjects() {
    setProjectFilter(""); setUrlParam("project", "");
  }
  useEffect(() => {
    if (!showLibrary || !principal.permissions.erpref) { setOpsReady(true); return; }
    void loadOps().finally(() => setOpsReady(true));
  }, [showLibrary, principal.permissions.erpref]);
  useEffect(() => {
    if (!selectedTemplateId) { setTemplateDetail(null); return; }
    void operationCardApi.card(selectedTemplateId).then(setTemplateDetail).catch(() => setTemplateDetail(null));
  }, [selectedTemplateId]);

  // Правка уходит с версией, на которой карточку открыли: правку поверх чужой сервер отклоняет (409), форма остаётся.
  async function saveTemplate(draft: OperationRecordEdit, op: CardOpEdits) {
    if (!templateDetail) return;
    const { op_records: records, ...saved } = await operationCardApi.save(templateDetail.id, draft, templateDetail.version, op);
    setTemplateDetail(saved);
    (records ?? []).forEach(replaceOp);
    const library = await readLibrary();
    setTemplates(library.items);
  }
  const cardSaved = (code: string) => { setError(""); setNotice(`Карточка ${code} сохранена`); };

  /** Правка в окне: окно получает карточку целиком, строка списка — её сводку (список не перечитывается). */
  function replaceCard(updated: ProjectTechcard) {
    setOpened((current) => (current.id === updated.id ? { ...current, card: updated } : current));
    setCards((current) => current && current.map((card) => (card.id === updated.id ? rowOf(updated) : card)));
  }

  async function removeCard() {
    if (!removing) return;
    setRemoveBusy(true);
    setRemoveError("");
    try {
      await techcardsListApi.remove(removing.id, removing.version);
      setCards((current) => current && current.filter((card) => card.id !== removing.id));
      setNotice(`Карточка ТК ${removing.project} · ${removing.item_index} удалена`);
      setRemoving(null);
    } catch (reason) {
      setRemoveError(failureText(reason, "Не удалось удалить карточку ТК"));
      // Сервер отказал: окно перечитывает, что держит карточку, и убирает кнопку удаления, а не оставляет её под отказом.
      techcardsListApi.deletePreview(removing.id).then((view) => setRemovePreview({ holds: view.holds ?? [], steps: view.steps ?? [], lost: view.lost ?? [], drafts: view.drafts ?? [] }), () => undefined);
    } finally {
      setRemoveBusy(false);
    }
  }

  const openRow = cards?.find((card) => card.id === openId);
  const listEmpty = projectFilter ? `Карточек проекта ${projectFilter} нет.` : cards?.length ? "Ничего не найдено." : "Техкарт пока нет: их заводит «Генератор» в карточке проекта.";

  return <section className={embedded ? "techcards-page embedded" : "page techcards-page"}>
    {showProjects ? <>
    <header className="page-head"><h1>Техкарты проектов</h1>{cards && <span className="page-count">{shownCards.length}</span>}</header>
    {listError && <div className="error-banner tc-retry" role="alert"><span>{listError}</span>
      <button type="button" className="secondary small" onClick={() => void loadCards()}>Повторить</button></div>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {notice && <div className="success-banner">{notice}</div>}
    {missingCard && <div className="warning-inline tc-missing" role="status"><span>Техкарта по ссылке не найдена — её удалили или ссылка неполная. Выберите техкарту в списке.</span>
      <button type="button" className="link-button" onClick={() => setMissingCard(false)}>Скрыть</button></div>}
    {projectFilter && <div className="plan-acts"><span>Проект {projectFilter}</span><button className="secondary small" onClick={allProjects}>Все проекты</button></div>}
    <DataTable
      rows={shownCards}
      columns={cardColumns}
      rowKey={(card) => card.id}
      storageKey="techcards-projects"
      label="Техкарты проектов"
      exportName="Техкарты проектов"
      presets={[
        { label: "Черновик", test: (card) => statusOf(card) === "Черновик" },
        { label: NOT_BUILT, test: (card) => statusOf(card) === NOT_BUILT },
        { label: "Выдана", test: (card) => card.status === "Выдана" },
        // Тот же признак, что в столбце «ПФ» (и у черновика).
        { label: "ПФ не настроены", test: (card) => card.pf_pending },
      ]}
      rowClassName={(card) => (card.id === (openId || lastId) ? "selected" : "")}
      onRowClick={(card) => openCard(card.id)}
      rowTitle={(card) => `Открыть ЭТК: ${card.project} · ${card.item_index}`}
      loading={cards === null && !listError}
      emptyText={cards === null ? (listError ? "Список не загрузился — нажмите «Повторить»." : "Загрузка…") : listEmpty}
    />
    {removing && <PageWindow label="Удалить карточку ТК" size="confirm" close={() => { if (!removeBusy) setRemoving(null); }}><div className="panel">
      <h2>{removePreview && removePreview.holds.length > 0 ? "Карточку ТК" : "Удалить карточку ТК"} {removing.project} · {removing.item_index}{removePreview && removePreview.holds.length > 0 ? " сейчас удалить нельзя" : "?"}</h2>
      {removePreview === null && !removeError && <p className="empty" role="status">Проверяю, что держит карточку…</p>}
      {removePreview && removePreview.holds.length > 0 && <>
        <div className="error-banner" role="alert">{removePreview.holds.join("; ")}</div>
        {removePreview.steps.length > 0 && <p>{removePreview.steps.join(" ")}</p>}
      </>}
      {removePreview && removePreview.holds.length === 0 && <>
        <p>ЭТК по ней не собиралась. Карточка исчезнет из списка. Если КБ остаётся в составе проекта, она появится снова при открытии генератора. Запись об удалении останется в журнале.</p>
        {removePreview.lost.length > 0 && <p>Будут удалены: {removePreview.lost.join(", ")}.</p>}
        {removePreview.drafts.length > 0 && <p>Вместе с карточкой уйдут старые черновики: {removePreview.drafts.join("; ")}.</p>}
      </>}
      {removeError && <div className="error-banner" role="alert">{removeError}</div>}
      <div className="form-actions">
        <button type="button" className="secondary" disabled={removeBusy} onClick={() => setRemoving(null)}>{removePreview && removePreview.holds.length > 0 ? "Закрыть" : "Отмена"}</button>
        {!(removePreview && removePreview.holds.length > 0) && <button type="button" className="primary danger" disabled={removeBusy || removePreview === null} onClick={() => void removeCard()}>Удалить карточку ТК</button>}
      </div>
    </div></PageWindow>}
    {openId && <TechcardWindow key={openId} row={openRow} opened={opened.id === openId ? opened : { id: openId, card: null, error: "" }} principal={principal}
      canGenerate={canGenerate} onChange={replaceCard} close={closeCard} />}
    </> : <>
    {!embedded && <header className="page-head"><h1>Шаблоны техкарт</h1></header>}
    {error && <div className="error-banner" role="alert">{error}</div>}
    {notice && <div className="success-banner">{notice}</div>}
    </>}
    {showLibrary && <>
    {!embedded && <header className="page-head library-head"><h2>Библиотека операций</h2><span className="page-count">{records.length}</span></header>}
    {sheetsOpen ? <TcTemplateSheets canEdit={canEditTemplates} onBack={() => { setSheetsOpen(false); setNotice(""); }} onChanged={() => {
      void readLibrary().then((library) => setTemplates(library.items)).catch(() => undefined);
    }} /> : <>
    {loadError && <div className="error-banner tc-retry" role="alert"><span>{loadError}</span>
      <button type="button" className="secondary small" onClick={() => { if (libraryError) void loadLibrary(); if (opsError) void loadOps(); }}>Повторить</button></div>}
    <OperationsTable entries={loadError ? [] : operationEntries} loading={!libraryReady || !opsReady} loadError={Boolean(loadError)} showArchive={showArchive}
      onArchive={canArchive ? (entry) => setArchiveFor({ code: entry.code, name: entry.name, archived: entryArchived(entry) }) : undefined}
      own={{ names: opOwn, canEdit: canEditOps, onEdited: () => loadOps().catch(() => undefined), removeOf: opRemoval.removeOf }}
      editing={{ canEdit: canEditOps, equipment }}
      toolbar={<>{canCreateOp && <button type="button" className="primary small" onClick={() => setNewOpOpen(true)}>Новая операция</button>}<button type="button" className="secondary small" title="Каталог листов БД.ТК, из которого собирает генератор" onClick={() => { setNotice(""); setError(""); setSheetsOpen(true); }}>Шаблоны-листы</button>
        {canEditOps && <label className="oa-switch"><input type="checkbox" checked={showArchive} onChange={(event) => toggleArchive(event.target.checked)} />Показать архив</label>}
        {canEditOps && opRows.length > 0 && <AddColumnButton tab="op" onAdded={async (name) => { await loadOps().catch(() => undefined); setError(""); setNotice(`Столбец «${name}» добавлен`); }} />}</>} onOpen={(entry) => openOperation(entry, canEditTemplates && !entryArchived(entry))} />
    {selectedOp ? <OperationWindow code={opCode(selectedOp.fields)} close={closeOperation} dirty={() => opDirty.current}><OperationCard code={opCode(selectedOp.fields)} name={selectedOp.fields.opName || selectedOp.fields["Название"] || ""} op={selectedOp}
      canEditTemplate={false} canEditOp={canEditOps} initialEdit={freshCode === selectedOpCode} onBack={closeOperation} onSaveTemplate={async () => undefined} onOpSaved={replaceOp}
      onSaved={cardSaved} equipment={equipment} onDirtyChange={(dirty) => { opDirty.current = dirty; }}
      archive={{ archived: Boolean(selectedOp.archived), reason: selectedOp.archive_reason ?? "", by: selectedOp.archive_by, at: selectedOp.archive_at, canEdit: canArchive,
        onOpen: () => setArchiveFor({ code: opCode(selectedOp.fields), name: selectedOp.fields.opName || selectedOp.fields["Название"] || "", archived: Boolean(selectedOp.archived) }) }}
    /></OperationWindow> : templateDetail && selectedTemplateId ? <OperationWindow code={templateDetail.code} close={closeOperation} dirty={() => opDirty.current}><OperationCard code={templateDetail.code} name={templateDetail.name} template={templateDetail} op={opByCode.get(templateDetail.code)}
      canEditTemplate={canEditTemplates} canEditOp={canEditOps} initialEdit={editOnOpen || freshCode === templateDetail.code} onBack={closeOperation} onSaveTemplate={saveTemplate} onOpSaved={replaceOp}
      onSaved={cardSaved} equipment={equipment} onDirtyChange={(dirty) => { opDirty.current = dirty; }}
      archive={{ archived: Boolean(templateDetail.archived), reason: templateDetail.archive_reason ?? "", by: templateDetail.archive_by, at: templateDetail.archive_at, canEdit: canArchive,
        onOpen: () => setArchiveFor({ code: templateDetail.code, name: templateDetail.name, archived: Boolean(templateDetail.archived) }) }}
    /></OperationWindow> : null}
    {archiveFor && <OperationArchiveDialog {...archiveFor} onClose={() => setArchiveFor(null)} onDone={(result) => void archiveDone(result)} />}
    </>}
    {opRemoval.dialog}
    {newOpOpen && <NewOperationDialog operations={operationEntries.map((entry) => ({ code: entry.code, name: entry.name }))} onClose={() => setNewOpOpen(false)} onCreated={(result) => void opCreated(result)} />}
    </>}
  </section>;
}
