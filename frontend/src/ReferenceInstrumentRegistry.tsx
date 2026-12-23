import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { failureText, referencesApi, type InstrumentCategory, type InstrumentKind, type MatingStatus, type ProductionInstrument, type ReferenceInstrumentsResult } from "./api";
import { AddColumnButton, useColumnRemoval } from "./CustomColumn";
import { compareCells, DataTable, type DataColumn, type DataPreset } from "./DataTable";
import { countLabel, formatNumber, formatRecordedDay } from "./format";
import { RowActionMenu } from "./RowActionMenu";
import { InstrumentLabelPrint } from "./InstrumentLabelPrint";
import { findByNumber, InstrumentWindow, instrumentCategory, instrumentCategoryTitles, previousNumbers } from "./InstrumentWindow";
import { StatusChip } from "./StatusChip";
import type { Tone } from "./statusTone";
import { recordedDay } from "./serverTime";

/* «База данных · Средства измерений» — единственный реестр СИ (ОТК-1, 27.11.2026): вкладка «ОТК → Средства измерения»
   влита сюда. Добавление прибора и общей принадлежности, этикетки, цвет «Поверка до». Один плоский список: вида
   «По приборам» нет (владелец 04.12.2026 — «прибор — странное понятие, тут просто список средств для ОТК»). */
type InstrumentRow = ProductionInstrument & { parentLabel: string };
const tableKey = "reference-instruments-v3";

const isShared = (item: ProductionInstrument) => item.kind === "Принадлежность" && item.parent_id === null;

/* Срок и статус считает сервер по дате цеха («до» включительно): ни часы браузера, ни хранимый текст
   статуса в этом не участвуют. */
const dueWords = { expired: "Просрочена", soon: "До 30 дней" } as const;

function DueDate({ item }: { item: ProductionInstrument }) {
  if (instrumentCategory(item) === "ВО" || !item.verification_due) return <>—</>;
  const warning = item.validity === "expired" || item.validity === "soon" ? dueWords[item.validity] : "";
  return <span title={[formatRecordedDay(item.verification_due), warning].filter(Boolean).join(" · ")} className={`instrument-due ${item.validity === "expired" ? "is-overdue" : warning ? "is-soon" : ""}`}>
    {formatRecordedDay(item.verification_due)}
  </span>;
}

const shownStatus = (item: ProductionInstrument) => item.display_status ?? item.status;
const statusTones: Record<string, Tone> = { "Просрочена": "danger", "До 30 дней": "warning" };
const resourceWords: Partial<Record<MatingStatus, string>> = { exhausted: "Ресурс исчерпан", warning: "Ресурс почти исчерпан" };

const columns: DataColumn<InstrumentRow>[] = ([
  // После перенумерации (04.12.2026) прежний номер — своим столбцом («ВО.012» | «СИ.045»), не второй строкой под новым.
  { key: "inventory_number", title: "Инв. №", value: (item) => item.inventory_number, width: 88 },
  { key: "previous_numbers", title: "Прежний номер", hint: "Прежние инвентарные номера", value: (item) => previousNumbers(item).join(", "), width: 112, export: true },
  { key: "name", title: "Наименование", value: (item) => item.name, grow: true, minWidth: 160,
    render: (item) => <span className="instrument-name" title={`${item.name}${item.kind === "Принадлежность" ? ` · ${formatNumber(item.quantity)} шт` : ""}`} >
      {item.name}
      {item.kind === "Принадлежность" && <small> · {formatNumber(item.quantity)} шт</small>}
    </span> },
  // Владелец 04.12.2026: «прибор — странное понятие, тут просто список средств для ОТК» — колонки «Прибор» нет;
  // принадлежность прибора только выгружается в Excel и ищется поиском.
  { key: "parentFull", title: "Прибор", value: (item) => item.parentLabel, hidden: true, export: true },
  { key: "doc_designation", title: "Обозн.", hint: "Обозначение для документов", value: (item) => item.doc_designation, width: 96, hidden: true, export: true },
  // Категория полностью (владелец 04.12.2026): сокращение — только приставка инвентарного номера.
  { key: "category", title: "Категория", value: (item) => instrumentCategoryTitles[instrumentCategory(item)], filter: true, width: 232 },
  { key: "kind", title: "Вид", value: (item) => item.kind, filter: true, width: 132, hidden: true, export: true },
  { key: "quantity", title: "Кол-во, шт.", value: (item) => Number(item.quantity), numeric: true, width: 80, hidden: true, export: true },
  { key: "serial_number", title: "Зав. №", value: (item) => item.serial_number, width: 88 },
  { key: "verification_due", title: "Поверка до", hint: "У ИО — аттестация до", value: (item) => recordedDay(item.verification_due) || null, render: (item) => <DueDate item={item} />, width: 108 },
  { key: "status", title: "Статус", hint: "Действующее СИ с истёкшим сроком — «Просрочена»; срок считается по дате цеха, «до» включительно",
    value: (item) => shownStatus(item), filter: true, width: 144,
    render: (item) => <StatusChip status={shownStatus(item)} tone={statusTones[shownStatus(item)]} title={item.status}>{shownStatus(item) === "Поверка не подтверждена" ? "Не подтверждена" : shownStatus(item)}</StatusChip> },
  { key: "mating_status", title: "Ресурс", hint: "Ресурс сочленений по худшей стороне: «Ресурс исчерпан» — заменить",
    value: (item) => (item.mating_status ? resourceWords[item.mating_status] ?? "" : ""), filter: true, width: 96,
    render: (item) => item.mating_status === "exhausted" || item.mating_status === "warning"
      ? <StatusChip status={resourceWords[item.mating_status]} tone={item.mating_status === "exhausted" ? "danger" : "warning"} /> : <>—</> },
  { key: "files", title: "Файлы", value: (item) => item.files?.length
    ? `${item.files.length}${item.files.some((file) => file.kind === "Паспорт") ? " · паспорт" : ""}` : "—", width: 96 },
  { key: "manufacturer", title: "Производитель", value: (item) => item.manufacturer, filter: true, hidden: true, export: true },
  { key: "article", title: "Артикул", value: (item) => item.article, filter: true, hidden: true, export: true },
  { key: "notes", title: "Примечание", value: (item) => item.notes, hidden: true, export: true },
  { key: "instrument_type", title: "Тип", value: (item) => item.instrument_type, filter: true, hidden: true, export: true },
] satisfies DataColumn<InstrumentRow>[]).map((column: DataColumn<InstrumentRow>) => ({ ...column,
  render: (item: InstrumentRow) => <span className="instrument-cell" title={String(column.value(item) ?? "")}>
    {column.render ? column.render(item) : column.value(item) || "—"}
  </span>,
}));

// Only offer a status that exists in the registry; unused instruments are not written-off instruments.
// «В работе» — действующие, не просроченные (в том числе «До 30 дней»); просроченные — своим пресетом.
const working = new Set(["Действует", "До 30 дней"]);
const statusPresets: [string, string, (item: ProductionInstrument) => boolean][] = [
  ["В работе", "В работе", (item) => working.has(shownStatus(item))],
  ["Просрочена", "Просрочены", (item) => shownStatus(item) === "Просрочена"],
  ["До 30 дней", "До 30 дней", (item) => shownStatus(item) === "До 30 дней"],
  ["На поверке", "На поверке", (item) => shownStatus(item) === "На поверке"],
  ["Списан", "Списаны", (item) => shownStatus(item) === "Списан"],
  ["Не используется", "Не используется", (item) => shownStatus(item) === "Не используется"],
  ["Поверка не подтверждена", "Поверка не подтверждена", (item) => shownStatus(item) === "Поверка не подтверждена"],
  ["exhausted", "Ресурс исчерпан", (item) => item.mating_status === "exhausted"],
];

type Opened = { record: ProductionInstrument | null; kind: InstrumentKind; parentId: string | null; category?: InstrumentCategory };

export function ReferenceInstrumentRegistry({ onCount }: { onCount?: (count: number, quantity: number) => void }) {
  const [data, setData] = useState<ReferenceInstrumentsResult | null>(() => referencesApi.peekInstruments() ?? null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(() => referencesApi.peekInstruments() === undefined);
  const [opened, setOpened] = useState<Opened | null>(null);
  const [labels, setLabels] = useState<ProductionInstrument[] | null>(null);
  const countCallback = useRef(onCount);
  countCallback.current = onCount;
  const request = useRef(0);
  const [requested] = useState(() => {
    const params = new URLSearchParams(window.location.search);
    return params.get("instrument") || params.get("equipment") || "";
  });
  const [requestedNumber] = useState(() => new URLSearchParams(window.location.search).get("si") ?? "");

  const reload = useCallback(async () => {
    const stamp = ++request.current;
    setError("");
    try {
      const result = await referencesApi.instruments();
      if (stamp !== request.current) return;
      setData(result);
      countCallback.current?.(result.count, Number(result.quantity));
    } catch (reason) {
      if (stamp === request.current) {
        setError(failureText(reason, "Не удалось загрузить средства измерений"));
        throw reason;
      }
    } finally { if (stamp === request.current) setLoading(false); }
  }, []);

  const select = useCallback((item: ProductionInstrument | null) => {
    setOpened(item ? { record: item, kind: item.kind, parentId: item.parent_id } : null);
    const url = new URL(window.location.href);
    if (item) {
      url.searchParams.set("section", "references");
      url.searchParams.set("tab", "ob_measuring");
      url.searchParams.set("equipment", item.id);
    } else url.searchParams.delete("equipment");
    url.searchParams.delete("instrument");
    url.searchParams.delete("si");
    window.history.replaceState(window.history.state, "", url);
  }, []);

  useEffect(() => {
    void reload().catch(() => undefined);
    let active = true;
    if (requested) {
      void referencesApi.instrument(requested).then(({ instrument }) => {
        if (active) select(instrument);
      }).catch((reason) => { if (active) setError(failureText(reason, "СИ не найдено")); });
    }
    return () => { active = false; request.current += 1; };
  }, [reload, requested, select]);

  // QR этикетки и ссылка `?si=<номер>`: живой номер или прежний (этикетки до перенумерации несут «СИ.045»).
  // Нет в загруженном реестре — спрашиваем сервер: он находит запись и по прежнему номеру.
  const numberOpened = useRef(false);
  useEffect(() => {
    if (!data || !requestedNumber || requested || numberOpened.current) return;
    numberOpened.current = true;
    const item = findByNumber(data.instruments, requestedNumber);
    if (item) { select(item); return; }
    const stamp = request.current;
    void referencesApi.instrument(requestedNumber.trim()).then(({ instrument }) => {
      if (stamp === request.current) select(instrument);
    }).catch(() => { if (stamp === request.current) setError(`${requestedNumber} — запись не найдена`); });
  }, [data, requested, requestedNumber, select]);

  const instruments = data?.instruments ?? [];
  const canEditIdentity = Boolean(data?.can_edit_identity);
  const rows = useMemo(() => {
    const byId = new Map(instruments.map((item) => [item.id, item]));
    return instruments.map((item) => {
      const parent = item.parent_id ? byId.get(item.parent_id) : undefined;
      return { ...item, parentLabel: parent ? `${parent.inventory_number} · ${parent.name}` : isShared(item) ? "общая" : "" };
    }).sort((a, b) => compareCells(a.inventory_number, b.inventory_number));
  }, [instruments]);

  const openNew = (kind: InstrumentKind, parentId: string | null = null, category?: InstrumentCategory) =>
    setOpened({ record: null, kind, parentId, category });
  const removal = useColumnRemoval("ob_measuring", Boolean(data?.can_edit_custom),
    (name) => instruments.filter((item) => String(item.custom_fields?.[name] ?? "").trim()).length, reload);
  const ownColumns: DataColumn<InstrumentRow>[] = (data?.custom_columns ?? []).map((name) => ({
    key: `custom:${name}`, title: name, value: (row) => row.custom_fields?.[name] ?? "",
    filter: true, remove: removal.removeOf(name),
  }));
  const presets: DataPreset<InstrumentRow>[] = statusPresets
    .filter(([, , test]) => instruments.some(test))
    .map(([, label, test]) => ({ label, test }));
  // Этикетки печатает тот, кто ведёт реестр (право правки «ОТК»), как и раньше в ОТК.
  const labelActions = canEditIdentity ? {
    bulkActions: [{ label: "Печать выбранных этикеток", run: (items: InstrumentRow[]) => setLabels([...items]) }],
    filteredActions: [{ label: "Печать этикеток", run: (items: InstrumentRow[]) => setLabels([...items]) }],
  } : {};
  // «+ Столбец» — в окне «Колонки» (стандарт списка, RD8); без права правки его там нет.
  const columnTools = data?.can_edit_custom ? <AddColumnButton tab="ob_measuring" onAdded={reload} /> : undefined;
  // «Прежний номер» — только когда в реестре есть перенумерованные средства (иначе столбец пуст у всех).
  const renamed = instruments.some((item) => previousNumbers(item).length > 0);
  const baseColumns = renamed ? columns : columns.filter((column) => column.key !== "previous_numbers");

  // «+ Запись ▾»: средство измерений, испытательное оборудование или общая принадлежность — одна главная кнопка списка.
  const primary = canEditIdentity ? <RowActionMenu label="Новая запись: что добавить" caption="+ Запись ▾" buttonClass="primary small" items={[
    { label: "Средство измерений", run: () => openNew("Средство измерений") },
    { label: "Испытательное оборудование", run: () => openNew("Средство измерений", null, "ИО") },
    { label: "Общая принадлежность", run: () => openNew("Принадлежность") },
  ]} /> : undefined;

  return <div className="instrument-registry">
    {error && <div className="error-banner" role="alert">{error}
      {!data && <button type="button" className="secondary small" onClick={() => { setLoading(true); void reload().catch(() => undefined); }}>Повторить</button>}
    </div>}
    <DataTable label="Средства измерений" storageKey={tableKey} sharedKey="ob_measuring"
        rows={rows} {...labelActions}
        columns={[...baseColumns, ...ownColumns]}
        rowKey={(item) => item.id} rowLabel={(item) => item.inventory_number || item.name}
        onRowClick={select} loading={loading} presets={presets}
        searchLabel="Найти средство измерений" searchPlaceholder="Инв. №, наименование, заводской №…"
        searchText={(item) => [item.instrument_type, item.manufacturer, item.doc_designation, item.warehouse_grn, item.parentLabel, ...previousNumbers(item)]}
        exportName="Средства измерений"
        emptyText={canEditIdentity ? "Средств измерений нет — добавьте первое кнопкой «+ Запись»." : "Средств измерений нет."}
        frame primary={primary} columnTools={columnTools}
        footNote={<>{data ? `${countLabel(data.count, ["запись", "записи", "записей"])} · ${formatNumber(data.quantity)} шт. · ` : ""}
          поверка или аттестация до: <span className="is-overdue">просрочена</span>, <span className="is-soon">осталось до 30 дней</span></>} />
    {removal.dialog}
    {data && !data.can_edit_custom && <p className="muted-text">Столбцы и их значения доступны для просмотра. Для изменения нужно право правки базы данных.</p>}
    {opened && data && <InstrumentWindow key={opened.record?.id ?? `new:${opened.kind}:${opened.category}:${opened.parentId}`} instrument={opened.record}
      kind={opened.kind} category={opened.category} parentId={opened.parentId} instruments={instruments}
      // Правка ОТК — полное окно прибора (паспорт, этикетка, ВЧ-интерфейсы, файлы); остальные читают его из базы.
      source={canEditIdentity ? "production" : "references"} referenceFields
      canEditIdentity={canEditIdentity} canEditCustom={data.can_edit_custom}
      customColumns={data.custom_columns} close={() => select(null)} onChanged={reload}
      onAccessory={(parentId) => openNew("Принадлежность", parentId)} />}
    {labels && <InstrumentLabelPrint instruments={labels} bulk close={() => setLabels(null)} />}
  </div>;
}
