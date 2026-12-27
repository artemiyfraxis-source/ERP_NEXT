import { PageWindow } from "./PageWindow";
import { EditWindow, type ArchiveTarget } from "./RecordArchive";
import { useMemo, useState, type ReactNode } from "react";
import { DataTable, type DataCellEdit, type DataColumn } from "./DataTable";
import { CoaxCardView, cardColumns, cellText, datasheetCell, freq, kindColumns, num, range, spanText } from "./CableStructure";
import {
  CABLE_KIND_LABELS, DIAMETERS, DIA_TITLES, MARK, cableGroups, cableLabel, categoryChoices, formLabel, markChangeSaid, useCableForm, useOpenRow,
  type Diameter,
} from "./cableRecordForm";
import { numberProblems, refuseIn, withPlainMinus } from "./cableNumbers";
import { cableRecordsApi, type DiametersPart, type MarkChange } from "./cableRecordsApi";
import { RecordWindow, type RecordEdit } from "./RecordWindow";
import { ServerSaid } from "./ServerSaid";
import {
  referencesApi,
  type CableDiameters,
  type CableKind,
  type CableRow,
  type CablesResult,
  type CoaxCard,
  type CoaxParam,
} from "./api";
import { CATEGORIES, CATEGORY_CELL, cableCategory, cableFamily, compareFamilyGroups } from "./cableCategory";
import { CABLE_SORT_HINT, compareNames, compareNumbers, ethernetCategoryRank, firstNumber } from "./refSort";
import { coaxGroupOf, coaxOtherNames, compareCoaxGroups } from "./coaxFamilies";
import { coaxArticle, coaxSeries, coaxSupplier, coaxType, seriesRank } from "./CoaxConnectors";
import { cellFailure, fieldCellEdit, ownCellEdit } from "./CustomColumn";
import { MAKERS, STANDARD, makerSuggestions } from "./wireMakers";
import { arrangeCableColumns, knownCableColumn } from "./cableColumnOrder";

/* «Кабели и провода» (owner 04.10.2026: «объединить провода и кабели и коаксиальные … три вкладки»). One row per cable:
   a БД.ПРОВ row with the parameters, a coax cable joined with the D1·D2·D3 the ETK generator uses for its name. The
   list a row is in comes from the server (references/cables.py); the user moves a row from its editor. */

export { CABLE_KIND_LABELS };
const KINDS: CableKind[] = ["coax", "wire", "multi", "lan"];

/** «Перенести в …» of a cable row: the base it is in (its own table, 0165); a pick moves the row to that base. */
export function kindSelect(row: CableRow, value: CableKind, onChange: (kind: CableKind) => void): ReactNode {
  return <label className="cable-kind"><small>Перенести в …</small>
    <select aria-label="Перенести в" value={value} onChange={(event) => onChange(event.target.value as CableKind)}>
      {KINDS.map((item) => <option key={item} value={item}>{CABLE_KIND_LABELS[item]}{item === row.auto_kind && row.manual ? " (по правилу)" : ""}</option>)}
    </select>
    {value !== row.kind && <span className="muted">Заполненные значения строки сохранятся при переносе.</span>}
    <span className="muted">{row.manual ? `перенесён вручную; по правилу — ${CABLE_KIND_LABELS[row.auto_kind].toLowerCase()}` : `по правилу: ${row.reason}`}</span>
  </label>;
}
const TYPE = "Тип провода";
// The columns of a list come in the group order of `cableColumnOrder.ts` (owner 23.10.2026: «своя инфа в своём месте»),
// only the list's own (25.10.2026: nothing hidden — a column is shown or removed).
export const COAX_MATERIALS = ["Материал жилы", "Материал диэлектрика", "Материал экрана", "Материал оболочки"];
// Multicore (owner 15.10.2026: «изоляция слишком обобщённо, тут нет диэлектрика»): core, core insulation, screen if any,
// jacket; the old «Изоляция» text cell is no column of the list since 23.10.2026.
export const MULTI_MATERIALS = ["Материал жилы", "Материал изоляции жилы", "Материал экрана", "Материал оболочки"];
// «Ссылка» — the supplier's page of the cable (owner 19.10.2026, as on «Коаксиальные разъёмы»): «открыть» in the cell;
// «Ссылка на datasheet» — the maker's document, the same way.
const LINK = "Ссылка";
const DATASHEET = "Ссылка на datasheet";
/** A coax parameter column (owner 19.10.2026: «Параметры» out of the card, into the table): the БД.ПРОВ cell when it is
    filled, else the card's value. `field` — the БД.ПРОВ column (base or the owner's own), also the column key. */
type CoaxParamColumn = { field: string; title: string; param: CoaxParam };
export const COAX_PARAMS: CoaxParamColumn[] = [
  { field: "Волновое сопротивление, Ом", title: "Волновое сопротивление, Ом", param: "impedance_ohm" },
  { field: "Погонная ёмкость, пФ/м", title: "Погонная ёмкость, пФ/м", param: "capacitance_pf_m" },
  { field: "Радиус изгиба неподвижно, мм", title: "Радиус изгиба неподвижно, мм", param: "bend_static_mm" },
  { field: "Радиус изгиба многократно, мм", title: "Радиус изгиба многократно, мм", param: "bend_dynamic_mm" },
  { field: "Напряжение, В", title: "Напряжение макс., В", param: "voltage_max_v" },
  { field: "Масса, г/м", title: "Масса, г/м", param: "weight_g_m" },
];
// A new row starts in the list it was added from: these are written when the field is left empty (the window says so).
const NEW_TYPE: Record<CableKind, Record<string, string>> = {
  coax: { [TYPE]: "коаксиальный", "Число жил": "1" },
  wire: { [TYPE]: "монтажный", "Число жил": "1" },
  multi: { [TYPE]: "многожильный" },
  lan: { [TYPE]: "витая пара (LAN)" },
};
/** «Частота до, ГГц» of a coax cable (owner 25.10.2026: one frequency field, as at the connectors): its БД.ПРОВ cell,
    else the top of its card's working band — the rated frequency, else the top of the card's range; a cable without
    its own card takes its family card's («как у», owner 01.12.2026: the assembly is never rated above the cable's
    band). The same value bounds the VSWR norm band (backend `coax_vswr.cable_max_ghz`). Never the cut-off. */
export const MAX_GHZ = "Частота до, ГГц";
export function coaxMaxGhz(row: CableRow): { text: string; from?: string } | null {
  const own = (row.record?.fields[MAX_GHZ] ?? "").trim();
  if (own) return { text: own };
  const card = row.card;
  if (!card) return null;
  const whose = row.card_exact ? `по карточке ${card.name}` : `как у ${card.name}`;
  if (card.max_operating_ghz !== null && card.max_operating_ghz !== undefined) return { text: num(card.max_operating_ghz), from: `рабочая частота ${whose}` };
  if (card.span_to_ghz !== null && card.span_to_ghz !== undefined) return { text: num(card.span_to_ghz), from: `верх диапазона частот ${whose}` };
  return null;
}
/** A coax parameter of a row: its БД.ПРОВ cell, else the card's value — `from` says whose (a family card's is «как у»). */
export function coaxParam(row: CableRow, item: CoaxParamColumn): { text: string; from?: string; family?: boolean } | null {
  const own = (row.record?.fields[item.field] ?? "").trim();
  if (own) return { text: own };
  const value = row.card?.params[item.param];
  if (!row.card || value === undefined || value === null) return null;
  const note = row.card.param_notes[item.param];
  return { text: num(value), family: !row.card_exact,
    from: [row.card_exact ? `по карточке ${row.card.name}` : `как у ${row.card.name}`, note].filter(Boolean).join(" · ") };
}
const NUMBER = /^-?\d[\d\s]*([.,]\d+)?$/;
const cableKey = (value: string) => String(value || "").toLowerCase().replace(/[\s-]/g, "");
const diaText = (dia: CableDiameters) => DIAMETERS.map((name) => dia[name] || "—").join(" · ");
// The mark is not written from the table: it renames the cable (its D-row and links follow it) and its cell opens the
// record's window; the category is a choice in its cell.
const NOT_IN_CELL = new Set([MARK]);

export function CableTable({ kind, data, canEdit, onSaved, toolbar, removeColumn, onArchive, chips }: {
  kind: CableKind;
  data: CablesResult;
  canEdit: boolean;
  onSaved: (message: string) => Promise<void> | void;
  /** Не используется с 27.12.2026: отказ остаётся в окне записи. */
  onError?: (message: string) => void;
  toolbar?: ReactNode;
  /** «В архив…» записи кабеля: окно — у страницы; нет обработчика — нет и кнопки. */
  onArchive?: (target: ArchiveTarget) => void;
  /** Чипы-отборы страницы после своих («Архив · N»). */
  chips?: ReactNode;
  /** «Удалить столбец» своего столбца БД.ПРОВ (окно подтверждения — у страницы). */
  removeColumn?: (name: string) => (() => void) | undefined;
}) {
  const [adding, setAdding] = useState(false);
  const cells = (row: CableRow): Record<string, string> => ({ "Марка": row.cable, ...(row.record?.fields ?? {}) });
  // «Многожильные» (owner 15.10.2026): groups by mark (ПВВС, КДВВГ, КДВЭВГ, F/UTP Cat5e…; each mark its own group), cores and section
  // as numbers inside.
  const rows = useMemo(() => {
    const own = data.rows.filter((row) => row.kind === kind);
    // Owner 25.10.2026: «размер, затем наименование» везде; the groups keep their order, the rows inside a group follow it.
    const fieldOf = (row: CableRow, name: string) => row.record?.fields[name] ?? "";
    if (kind === "multi") return own.sort((a, b) => compareFamilyGroups(cells(a), cells(b))
      || compareNumbers(firstNumber(fieldOf(a, "Сечение, мм2")), firstNumber(fieldOf(b, "Сечение, мм2")))
      || compareNumbers(firstNumber(fieldOf(a, "Число жил")), firstNumber(fieldOf(b, "Число жил")))
      || compareNames(a.cable, b.cable));
    if (kind === "lan") {
      const category = (row: CableRow) => ethernetCategoryRank(fieldOf(row, CATEGORY_CELL)) ?? ethernetCategoryRank(row.cable) ?? ethernetCategoryRank(fieldOf(row, "Тип провода"));
      return own.sort((a, b) => compareFamilyGroups(cells(a), cells(b))
        || compareNumbers(category(a), category(b))
        || compareNumbers(firstNumber(fieldOf(a, "Число пар")), firstNumber(fieldOf(b, "Число пар")))
        || compareNames(a.cable, b.cable));
    }
    if (kind === "coax") {
      const groups = compareCoaxGroups(own);
      return own.sort((a, b) => groups(a, b)
        || compareNumbers(firstNumber(fieldOf(a, "Наружный диаметр, мм")), firstNumber(fieldOf(b, "Наружный диаметр, мм")))
        || compareNames(a.cable, b.cable));
    }
    return own;
  }, [data.rows, kind]);
  const coaxGroup = useMemo(() => coaxGroupOf(rows), [rows]);
  const field = (row: CableRow, name: string) => row.record?.fields[name] ?? "";
  // A cell edited right in the table goes the way of the record's editor: one field with its old value (the server
  // refuses it when the record changed meanwhile), D1–D3 with the old three. No edit right — no editable cells.
  const fieldEdit = (name: string): DataCellEdit<CableRow> | undefined => canEdit && !NOT_IN_CELL.has(name) ? {
    enabled: (row) => Boolean(row.record && name in row.record.fields),
    save: async (row, value) => {
      try {
        await referencesApi.editRecord(row.record!.id, [{ field: name, old: field(row, name), value }]);
      } catch (reason) { throw cellFailure(reason); }
    },
  } : undefined;
  const diaEdit = (name: Diameter): DataCellEdit<CableRow> | undefined => canEdit ? {
    value: (row) => row.dia?.[name] ?? "",
    save: async (row, value) => {
      const old = Object.fromEntries(DIAMETERS.map((item) => [item, row.dia?.[item] ?? ""]));
      try {
        await referencesApi.saveCableDiameters({ cable: row.cable, dia_id: row.dia?.id ?? null, old, value: { ...old, [name]: value } });
      } catch (reason) { throw cellFailure(reason); }
    },
  } : undefined;

  // Rows stay one line high like a sheet: long text (insulation, screen, sources) is cut, full text on hover.
  // The list's own columns only (owner 20.10.2026): another list's are neither shown nor offered in «Колонки».
  const { columns: kindCols, own, removed } = kindColumns(data, kind);
  // «Категория» — the editor's choice list in the cell: empty — by the rule (named per row), else one of the categories.
  const categoryEdit: DataCellEdit<CableRow> | undefined = canEdit ? {
    ...(own.includes(CATEGORY_CELL) ? ownCellEdit<CableRow>(CATEGORY_CELL, (row) => row.record) : fieldCellEdit<CableRow>(CATEGORY_CELL, (row) => row.record)),
    options: (row) => [
      { value: "", label: `по правилу: ${cableCategory({ ...cells(row), [CATEGORY_CELL]: "" }).category}` },
      ...CATEGORIES.map((name) => ({ value: name, label: name })),
    ],
  } : undefined;
  const textColumn = (name: string): DataColumn<CableRow> => {
    const values = rows.map((row) => field(row, name)).filter((value) => value && value !== "—");
    const long = values.some((value) => value.length > 28);
    return {
      key: name, title: cableLabel(name), value: (row) => field(row, name),
      // ETHERNET: «Категория» — Cat5e / Cat6…, a cell like any other, not the shop category of the многожильные
      edit: name === CATEGORY_CELL && kind !== "lan" ? categoryEdit : canEdit && own.includes(name) ? ownCellEdit<CableRow>(name, (row) => row.record) : fieldEdit(name),
      remove: own.includes(name) ? removeColumn?.(name) : undefined,
      render: (row) => cellText(field(row, name), long),
      numeric: values.length > 0 && values.every((value) => NUMBER.test(value)),
    };
  };
  // The card's value stands in for an empty БД.ПРОВ cell; the cell edit still writes (and starts from) the БД.ПРОВ value.
  const paramColumn = (item: CoaxParamColumn): DataColumn<CableRow> => {
    const base = textColumn(item.field);
    return {
      ...base, title: item.title, numeric: true,
      value: (row) => coaxParam(row, item)?.text ?? "",
      render: (row) => {
        const shown = coaxParam(row, item);
        if (!shown) return <span className="cell-empty">—</span>;
        return shown.from ? <span title={shown.from}>{shown.text}</span> : shown.text; // one colour whoever gives it (owner 19.10)
      },
      edit: base.edit ? { ...base.edit, value: (row) => field(row, item.field) } : undefined,
    };
  };
  const linkColumn = (name: string): DataColumn<CableRow> => ({
    ...textColumn(name),
    render: (row) => datasheetCell(field(row, name), name === DATASHEET ? `Открыть даташит ${row.cable}` : `Открыть страницу ${row.cable} у поставщика`),
  });
  // «Частота до, ГГц»: the cell, else the card's band top (as the VSWR norm reads it); the cell edit writes the cell.
  const maxGhzColumn = (): DataColumn<CableRow> => {
    const base = textColumn(MAX_GHZ);
    return {
      ...base, title: MAX_GHZ, numeric: true, hint: "Рабочая частота кабеля до, ГГц — по ней и полоса нормы КСВН; пусто — по карточке кабеля",
      value: (row) => coaxMaxGhz(row)?.text ?? "",
      render: (row) => {
        const shown = coaxMaxGhz(row);
        if (!shown) return <span className="cell-empty">—</span>;
        return shown.from ? <span title={shown.from}>{shown.text}</span> : shown.text;
      },
      // a cable row without the cell yet (the fill script has not run) takes it too: a base column of the list
      edit: base.edit ? { ...base.edit, enabled: (row) => Boolean(row.record), value: (row) => field(row, MAX_GHZ) } : undefined,
    };
  };
  // A coax parameter is drawn even when the list has no such БД.ПРОВ column yet: the card gives its value.
  const params: Record<string, DataColumn<CableRow>> = kind === "coax"
    ? { ...Object.fromEntries(COAX_PARAMS.map((item) => [item.field, paramColumn(item)])), [MAX_GHZ]: maxGhzColumn() } : {};
  const fieldNames = [...kindCols.filter((name) => name !== MARK), ...Object.keys(params).filter((name) => !kindCols.includes(name))];
  const allColumns: DataColumn<CableRow>[] = [
    { key: "cable", title: kind === "wire" ? "Марка провода" : "Марка кабеля", value: (row) => row.cable, render: (row) => <strong>{row.cable}</strong> },
    ...(kind === "coax" ? DIAMETERS.map((name): DataColumn<CableRow> => ({
      key: name, title: DIA_TITLES[name], numeric: true, value: (row) => row.dia?.[name] ?? "", edit: diaEdit(name),
      render: (row) => row.dia
        ? row.dia[name] || <span className="cell-empty">—</span>
        : <span className="cell-empty" title={`Нет D1–D3 — генератор возьмёт диаметры из записи разъёма${row.dia_hint ? `; похожий кабель: ${row.dia_hint.cable}` : ""}`}>—</span>,
    })) : []),
    // The datasheet — the maker's document: «открыть», as the supplier's page.
    ...fieldNames.map((name) => name === LINK || name === DATASHEET ? linkColumn(name) : params[name] ?? textColumn(name)),
    // The card's cut-off and VNA span, «Карточка», «Вкладка», «Почему здесь» are no columns since 25.10.2026: the cut-off
    // and the span — the cable's card (measurement settings), the list a row is in — the row window's «Вкладка».
  ];
  // Group order and the list's columns; a column the owner just added (not in the order) is shown.
  const columns = arrangeCableColumns(kind, allColumns, (key) => own.includes(key) && !knownCableColumn(key));
  const current = useOpenRow(rows);
  const opened = current.row;
  const remove = (row: CableRow) => row.record && onArchive ? () => onArchive({ id: row.record!.id, name: row.cable }) : undefined;

  return <>
    {opened && kind === "coax" && <CoaxCableWindow key={opened.id} row={opened} kind={kind} data={data} canEdit={canEdit} onSaved={onSaved}
      onRemove={remove(opened)} gone={current.gone} reread={() => current.reread(() => onSaved(""))} close={current.close} />}
    {opened && kind !== "coax" && canEdit && <CableRecordWindow key={opened.id} row={opened} kind={kind} data={data} onRemove={remove(opened)}
      gone={current.gone} reread={() => current.reread(() => onSaved(""))} close={current.close}
      onDone={async (message) => { current.close(); await onSaved(message); }} />}
    {opened && kind !== "coax" && !canEdit && <EditWindow key={opened.id} label={`Запись ${opened.cable}`} title={opened.cable} close={current.close}>
      {() => <CableCard row={opened} columns={cardColumns(kindCols, removed)} />}
    </EditWindow>}
    {adding && <CableRecordWindow row={null} kind={kind} data={data} reread={async () => { await onSaved(""); }} close={() => setAdding(false)}
      onDone={async (message) => { setAdding(false); await onSaved(message); }} />}
    <DataTable
      key={kind}
      label={CABLE_KIND_LABELS[kind]}
      rows={rows}
      columns={columns}
      rowKey={(row) => row.id}
      rowLabel={(row) => row.cable}
      onEdited={() => onSaved("")}
      // A saved layout keeps its order and hidden set: the columns of 25.10 (nothing hidden) start from new keys —
      // personal and shared — so a layout saved before does not hide one of them (prod had no shared set on 25.10).
      storageKey={`db:cables:${kind}:2510`}
      sharedKey={`prov:${kind}:2510`}
      exportName={CABLE_KIND_LABELS[kind]}
      onRowClick={(row) => current.open(row.id)}
      groupBy={kind === "multi" || kind === "lan" ? (row) => cableFamily(cells(row)).family : kind === "coax" ? coaxGroup : undefined}
      // Each group sorts its own rows (owner 16.10: «у каждой группы своя»); every row of the list at once, no page.
      // A group is its own block with a heading and a table (owner 25.10.2026: «визуал БД один», as «Оболочки»).
      groupSort
      blocks
      pageSize={Infinity}
      presets={kind === "coax" ? [{ label: "Без D1–D3", test: (row) => !row.dia }, { label: "Без карточки", test: (row) => !row.card }]
        : rows.some((row) => !field(row, "Наружный диаметр, мм").trim()) ? [{ label: "Без Ø", test: (row) => !field(row, "Наружный диаметр, мм").trim() }] : undefined}
      emptyText={kind === "coax" ? "Коаксиальных кабелей нет — загрузите зеркало БД.ПРОВ и СПР.КАБ или добавьте запись." : "Записей нет."}
      frame
      sortHint={CABLE_SORT_HINT[kind]}
      columnTools={toolbar}
      chips={chips}
      primary={canEdit ? <button type="button" className="primary small" disabled={adding} onClick={() => setAdding(true)}>+ Запись</button> : undefined}
    />
  </>;
}

const dash = <span className="cell-empty">—</span>;
const isoDate = (text: string) => { const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(text.trim()); return m ? `${m[3]}.${m[2]}.${m[1]}` : text.trim(); };
const withUnit = (value: string, unit: string) => value ? `${value} ${unit}` : "";
const asNumber = (text: string) => text ? Number(text.replace(",", ".")) : null;

/** Attenuation at the VNA markers' frequencies from the card's points: «0,55 на 433 МГц · 1,65 на 2,45 ГГц (дБ/м)». */
function lossAtMarkers(card: CoaxCard | null | undefined): string {
  if (!card) return "";
  const parts: string[] = [];
  for (const marker of card.markers) {
    if (marker.peak || marker.freq_mhz === null) continue;
    const point = card.attenuation.filter((item) => item.freq_mhz === marker.freq_mhz).sort((a, b) => Number(a.interpolated) - Number(b.interpolated))[0];
    if (point) parts.push(`${point.interpolated ? "≈ " : ""}${num(Math.round(point.loss_db_m * 100) / 100)} на ${freq(marker.freq_mhz)}`);
  }
  return parts.length ? `${parts.join(" · ")} (дБ/м)` : "";
}

/** The cable's own data in sections (owner 19.10.2026: «нормальная карточка, открывающаяся, с нужными данными»), then the
    VNA markers and the compatible connectors; «Править» swaps in the record's editor. */
function CoaxCableWindow({ row, kind, data, canEdit, onSaved, onRemove, gone, reread, close }: {
  row: CableRow; kind: CableKind; data: CablesResult; canEdit: boolean;
  /** «В архив…»: окно — у страницы; нет обработчика — нет и кнопки. */
  onRemove?: () => void;
  gone: boolean;
  reread: () => Promise<void>;
  onSaved: (message: string) => Promise<void> | void; close: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [renamed, setRenamed] = useState<MarkChange | null>(null);
  const f = (name: string) => (row.record?.fields[name] ?? "").trim();
  const card = row.card;
  const param = (field: string) => { const item = COAX_PARAMS.find((entry) => entry.field === field)!; return coaxParam(row, item)?.text ?? ""; };
  const layer = (...parts: string[]) => parts.filter(Boolean).join(" · ");
  const temp = f("Темп. от, °C") || f("Темп. до, °C")
    ? range(asNumber(f("Темп. от, °C")), asNumber(f("Темп. до, °C")))
    : range(card?.params.temp_min_c ?? null, card?.params.temp_max_c ?? null);
  const price = f("Цена поставщика, ₽/м");
  const link = f(LINK);
  const sections: Array<{ title: string; items: Array<[string, ReactNode]> }> = [
    { title: "Конструкция", items: [
      ["Жила (D1)", layer(f("Материал жилы"), f("Жила: проволок × диаметр, мм"), withUnit(row.dia?.D1 ?? "", "мм"))],
      ["Диэлектрик (D2)", layer(f("Материал диэлектрика"), withUnit(row.dia?.D2 ?? "", "мм"))],
      ["Экран (D3)", layer(f("Материал экрана"), withUnit(row.dia?.D3 ?? "", "мм"))],
      ["Оболочка (наружный)", layer(f("Материал оболочки"), withUnit(f("Наружный диаметр, мм"), "мм"))],
    ] },
    { title: "Электрические", items: [
      ["Волновое сопротивление", withUnit(param("Волновое сопротивление, Ом"), "Ом")],
      ["Погонная ёмкость", withUnit(param("Погонная ёмкость, пФ/м"), "пФ/м")],
      ["Частота до", coaxMaxGhz(row) ? `${coaxMaxGhz(row)!.text} ГГц` : ""],
      // measurement settings of the card (owner 25.10.2026: only here, not in the table)
      ["Диапазон VNA", card ? spanText(card) : ""],
      ["Частота среза", card?.fc_ghz != null ? `≈ ${num(card.fc_ghz)} ГГц` : ""],
      ["Напряжение", withUnit(param("Напряжение, В"), "В")],
      ["Затухание", lossAtMarkers(card)],
    ] },
    { title: "Механика и условия", items: [
      ["Радиус изгиба неподвижно", withUnit(param("Радиус изгиба неподвижно, мм"), "мм")],
      ["Радиус изгиба многократно", withUnit(param("Радиус изгиба многократно, мм"), "мм")],
      ["Масса", withUnit(param("Масса, г/м"), "г/м")],
      ["Температура", temp ? `${temp} °C` : ""],
    ] },
  ];
  const head: Array<[string, ReactNode]> = [
    ["Тип / семейство", card?.family || f(TYPE)],
    ["Поставщик", f("Поставщик")],
    ["Артикул поставщика", f("Артикул поставщика")],
    ["Ссылка", /^https?:\/\//i.test(link)
      ? <a href={link} target="_blank" rel="noreferrer" title={link} aria-label={`Открыть страницу ${row.cable} у поставщика`}>открыть</a> : link],
    ["Цена", price ? `${price} ₽/м${f("Дата цены") ? ` от ${isoDate(f("Дата цены"))}` : ""}` : ""],
    ["Стандарт", f(STANDARD)],
    ["Производители", f(MAKERS)],
    ["Даташит", /^https?:\/\//i.test(f(DATASHEET))
      ? <a href={f(DATASHEET)} target="_blank" rel="noreferrer" title={f(DATASHEET)} aria-label={`Открыть даташит ${row.cable}`}>открыть</a> : f(DATASHEET)],
    // no table column since 25.10.2026 — the card keeps it (provenance)
    ["Источник данных", f("Источник данных")],
  ];
  const grid = (items: Array<[string, ReactNode]>, label?: string) => <dl className="cable-sheet-grid" aria-label={label}>
    {items.map(([label, value]) => <div key={label} className={label === "Затухание" ? "wide" : undefined}><dt>{label}</dt><dd>{value || dash}</dd></div>)}
  </dl>;
  // The record's window takes the card's place: «Отмена», × and Esc there come back to the card (and ask when something was typed).
  if (editing) return <CableRecordWindow row={row} kind={kind} data={data} onRemove={onRemove} gone={gone} reread={reread} close={() => setEditing(false)}
    onDone={async (message, change) => { setRenamed(change ?? null); setEditing(false); await onSaved(message); }} />;
  return <PageWindow label={`Карточка кабеля ${row.cable}`} size="m" dismissable close={close}><div className="panel rw cable-sheet">
    <header className="rw-head">
      <div className="rw-title"><h2>{row.cable}</h2><p className="rw-crumb">База данных · {CABLE_KIND_LABELS[kind]}</p></div>
      <button type="button" className="rw-x" aria-label="Закрыть карточку" title="Закрыть (Esc)" onClick={close}>×</button>
    </header>
    <div className="rw-body">
      {renamed && <ServerSaid {...markChangeSaid(renamed)} />}
      {grid(head, "Основное")}
      <CoaxNames row={row} />
      {sections.map((section) => <section key={section.title} className="cable-sheet-sec" aria-label={section.title}>
        <h3>{section.title}</h3>{grid(section.items)}
      </section>)}
      {card
        ? <CoaxCardView compact card={card} exact={Boolean(row.card_exact)} aside={<CompatibleConnectors row={row} />} />
        : <div className="coax-card"><CompatibleConnectors row={row} /></div>}
    </div>
    {canEdit && <footer className="rw-foot">
      {onRemove && <button type="button" className="link-button danger-link rw-danger" onClick={onRemove}>В архив…</button>}
      <button type="button" className="primary cr-card-edit" onClick={() => { setRenamed(null); setEditing(true); }}>Править</button>
    </footer>}
  </div></PageWindow>;
}

/** Other names of the very cable, above its card; nothing when they would only repeat the row. */
function CoaxNames({ row }: { row: CableRow }) {
  const names = coaxOtherNames(row);
  if (!names.length) return null;
  return <div className="reference-fields cable-card">
    <span><small>Другие названия</small>{names.join(" · ")}</span>
  </div>;
}

type ConnectorGroup = { series: string; type: string; mount: string; supplier: string; count: number; articles: string[]; prices: number[]; texts: string[] };
const priceOf = (text: string) => {
  const value = Number(text.replace(/\s/g, "").replace(",", "."));
  return text.trim() && Number.isFinite(value) ? value : null;
};
const priceText = (group: ConnectorGroup) => {
  if (group.prices.length) {
    const low = Math.min(...group.prices);
    const high = Math.max(...group.prices);
    return low === high ? num(low) : `${num(low)}–${num(high)}`;
  }
  return group.texts[0] ?? "";
};

/** «Совместимые разъёмы» (owner 19.10.2026: «они сами должны подтягиваться — из базы коаксиальных разъёмов»): the
    БД.КОАКС rows made for this cable, sent with the row, folded by series → type → mount → supplier with a count. */
export function CompatibleConnectors({ row }: { row: CableRow }) {
  const groups = useMemo(() => {
    const found = new Map<string, ConnectorGroup>();
    for (const item of row.connectors ?? []) {
      const fields = item.fields;
      const group: Omit<ConnectorGroup, "count" | "articles" | "prices" | "texts"> = {
        series: coaxSeries(fields), type: coaxType(fields) || "—", mount: (fields["Монтаж"] ?? "").trim(), supplier: coaxSupplier(fields),
      };
      const key = [group.series, group.type, group.mount, group.supplier].join("\u0001");
      const entry = found.get(key) ?? { ...group, count: 0, articles: [], prices: [], texts: [] };
      entry.count += 1;
      const article = coaxArticle(fields);
      if (article) entry.articles.push(article);
      const price = (fields["Цена, ₽"] ?? "").trim();
      const value = priceOf(price);
      if (value !== null) entry.prices.push(value);
      else if (price) entry.texts.push(price);
      found.set(key, entry);
    }
    return [...found.values()].sort((a, b) => seriesRank(a.series) - seriesRank(b.series) || a.series.localeCompare(b.series, "ru")
      // as on «Коаксиальные разъёмы»: the usual polarity before RP-, then the type
      || Number(/^RP[-\s]?/i.test(a.type)) - Number(/^RP[-\s]?/i.test(b.type))
      || a.type.localeCompare(b.type, "ru") || a.mount.localeCompare(b.mount, "ru") || a.supplier.localeCompare(b.supplier, "ru"));
  }, [row.connectors]);
  const total = row.connectors?.length ?? 0;
  return <table className="coax-mini coax-connectors" aria-label="Совместимые разъёмы">
    <caption>Совместимые разъёмы{total > 0 && <small>из БД.КОАКС{row.connectors_family ? ` · как у ${row.connectors_family}` : ""} · {total}</small>}</caption>
    {groups.length > 0 && <thead><tr><th>Серия</th><th>Тип</th><th>Монтаж</th><th>Поставщик</th><th className="num">Цена, ₽</th><th className="num" title="Разъёмов этого типа в БД.КОАКС">Шт.</th></tr></thead>}
    <tbody>{groups.length === 0
      ? <tr><td colSpan={6} className="muted">Разъёмов в БД.КОАКС нет</td></tr>
      : groups.map((group, index) => <tr key={`${group.series}|${group.type}|${group.mount}|${group.supplier}`}>
        <td>{index === 0 || groups[index - 1].series !== group.series ? <strong>{group.series}</strong> : ""}</td>
        <td className="wrap" title={group.articles.length ? group.articles.join(", ") : undefined}>{group.type}</td>
        <td>{group.mount || <span className="muted">—</span>}</td>
        <td>{group.supplier || <span className="muted">—</span>}</td>
        <td className="num">{priceText(group) || <span className="muted">—</span>}</td>
        <td className="num">{group.count}</td>
      </tr>)}</tbody>
  </table>;
}

/** Read-only card: every БД.ПРОВ cell of the row and its D1·D2·D3. */
function CableCard({ row, columns }: { row: CableRow; columns: string[] }) {
  const cells = row.record ? columns.filter((name) => row.record?.fields[name]) : [];
  return <div className="reference-fields cable-card">
    {row.dia && DIAMETERS.map((name) => <span key={name}><small>{DIA_TITLES[name]}</small>{row.dia?.[name] || "—"}</span>)}
    {cells.map((name) => <span key={name}><small>{cableLabel(name)}</small>{datasheetCell(row.record?.fields[name] ?? "", `Открыть: ${cableLabel(name)} ${row.cable}`, false)}</span>)}
    <span><small>Почему здесь</small>{row.reason}</span>
  </div>;
}

/** The record of a coax, multi-core or Ethernet cable in the window of the terminals (REF-W14): cells, D1–D3 and the move go
    in one request; a refusal stays in the window with the input (REF-W01). */
function CableRecordWindow({ row, kind, data, onRemove, gone = false, reread, close, onDone }: {
  row: CableRow | null;
  kind: CableKind;
  data: CablesResult;
  onRemove?: () => void;
  gone?: boolean;
  /** Read the list again after a colleague's change; the window merges the fresh row. */
  reread: () => Promise<void>;
  close: () => void;
  onDone: (message: string, change?: MarkChange) => Promise<void>;
}) {
  const { columns, own, removed } = kindColumns(data, row?.kind ?? kind);
  const isCoax = row ? row.kind === "coax" || Boolean(row.dia) : kind === "coax";
  const diaOnly = Boolean(row && !row.record);
  const cells = row?.record?.fields ?? {};
  // A new row — the list's columns; an existing one also what it still holds of the columns removed from the list.
  const names = diaOnly ? [] : [...new Set([MARK, ...columns, ...removed.filter((name) => name in cells)])].filter((name) => name !== MAKERS);
  const dia = row?.dia ?? null;
  // `dia_id` is no field of the form: it changes when the D row was made or replaced meanwhile, and the window reads again.
  const values: Record<string, string> = {
    ...Object.fromEntries(names.map((name) => [name, cells[name] ?? ""])),
    ...(isCoax ? { D1: dia?.D1 ?? "", D2: dia?.D2 ?? "", D3: dia?.D3 ?? "", dia_id: dia?.id ?? "" } : {}),
  };
  const makerNames = useMemo(() => makerSuggestions(data.rows.map((item) => item.record?.fields[MAKERS] ?? "")), [data.rows]);
  const hasMakers = !diaOnly && (columns.includes(MAKERS) || MAKERS in cells);
  const form = useCableForm({ row, kind, extras: hasMakers ? [MAKERS] : [], gone, makerNames, kindSelect, reread });
  const hint = row?.dia_hint ?? null;
  const [asHint, setAsHint] = useState(false);
  const defaults = Object.entries(NEW_TYPE[kind]).filter(([name]) => names.includes(name));

  async function save(entered: RecordEdit[], asTyped: Record<string, string>) {
    const [edits, typed] = withPlainMinus(entered, asTyped);
    refuseIn(numberProblems(edits));
    const name = row?.cable ?? (typed[MARK] ?? "").trim();
    if (!await form.agreed(name)) return;
    const touchedDia = asHint || edits.some((edit) => DIAMETERS.includes(edit.field as Diameter));
    const was = (field: string) => edits.find((edit) => edit.field === field)?.old ?? typed[field] ?? "";
    // A new cable named like a row of the D table edits that row, as the server keys it: an empty field keeps its value.
    const there = row ? null : data.rows.find((item) => item.dia && cableKey(item.dia.cable) === cableKey(name))?.dia ?? null;
    const of = (value: (field: Diameter) => string) => Object.fromEntries(DIAMETERS.map((field) => [field, value(field)]));
    const diameters: DiametersPart | undefined = !isCoax || !touchedDia ? undefined : row
      ? { dia_id: typed.dia_id || null, old: of(was), value: of((field) => (typed[field] ?? "").trim() || (asHint && hint ? hint[field] : "")) }
      : { dia_id: there?.id ?? null, old: of((field) => there?.[field] ?? ""), value: of((field) => (typed[field] ?? "").trim() || (there?.[field] ?? "")) };
    if (!row) {
      const fields = Object.fromEntries([...names, ...(hasMakers ? [MAKERS] : [])].map((field) =>
        [field, (field === MAKERS ? form.valueOf(MAKERS) : typed[field] ?? "").trim() || (NEW_TYPE[kind][field] ?? "")]));
      await form.send(() => cableRecordsApi.create(kind, fields, { diameters }), false);
      return onDone(`«${name}» добавлен`);
    }
    if (!row.record) {
      if (diameters) await form.send(() => referencesApi.saveCableDiameters({ cable: row.cable, ...diameters }), false);
      return onDone(`«${row.cable}» сохранён`);
    }
    const own_ = [...edits.filter((edit) => !DIAMETERS.includes(edit.field as Diameter)), ...form.edits];
    const answer = await form.send(() => cableRecordsApi.save(row.record!.id, own_, { diameters, moveTo: form.moves ? form.moveTo : undefined }), false);
    const mark = own_.find((edit) => edit.field === MARK)?.value.trim() || row.cable;
    return onDone(form.moves ? `«${mark}» перенесён во вкладку «${CABLE_KIND_LABELS[form.moveTo]}», заполненные значения сохранены` : `«${mark}» сохранён`,
      answer.mark_change);
  }

  return <>
    <RecordWindow
      label={row ? `Запись ${row.cable}` : "Новая запись кабеля"}
      title={row ? row.cable : `Новая запись · ${CABLE_KIND_LABELS[kind]}`}
      crumb={`База данных · ${CABLE_KIND_LABELS[kind]}${diaOnly ? row?.dia ? " · кабеля нет в базе проводов, есть только его диаметры" : " · кабеля нет в базе проводов, есть только его карточка" : ""}`}
      values={values} isNew={!row}
      groups={cableGroups([...names, ...(isCoax ? DIAMETERS : [])], (name) => own.includes(name) && !knownCableColumn(name))}
      fieldTitle={formLabel}
      options={categoryChoices(kind, cells)}
      required={(name) => name === MARK}
      note={row || !defaults.length ? undefined : `если пусто: ${defaults.map(([name, value]) => `«${name}» — «${value}»`).join(", ")}`}
      pending={form.pending + (asHint ? 1 : 0)} pendingLabel={form.pendingLabel} disabled={form.blocked}
      danger={onRemove ? { label: "В архив…", run: onRemove } : undefined}
      onSave={save} onStale={reread} close={close}
      extra={form.extra(hint && !dia && <label className="cr-toggle"><input type="checkbox" checked={asHint} onChange={(event) => setAsHint(event.target.checked)} />
        Пустые D1–D3 — как у {hint.cable}: {diaText(hint)}</label>)}
    />
    {form.confirmWindow}
  </>;
}
