import { useMemo, useRef, useState, type ReactNode } from "react";
import { cellFailure, fieldCellEdit, ownCellEdit } from "./CustomColumn";
import { DataTable, type DataCellEdit, type DataColumn } from "./DataTable";
import {
  api,
  referencesApi,
  type CableKind,
  type CableRow,
  type CablesResult,
  type CoaxCard,
  type HookupPayload,
  type HookupWire,
  type WireGauge,
} from "./api";
import { canonicalColor, colorBackground, parseColors } from "./wireColors";
import { MAKERS, makerSuggestions } from "./wireMakers";
import { arrangeCableColumns, knownCableColumn } from "./cableColumnOrder";
import { CABLE_SORT_HINT, compareNames, compareNumbers } from "./refSort";
import { EditWindow, type ArchiveTarget } from "./RecordArchive";
import { CABLE_KIND_LABELS, COLOR, MARK, STRANDS, cableGroups, cableLabel, formLabel, useCableForm, useOpenRow } from "./cableRecordForm";
import { numberProblems, refuseIn, withPlainMinus } from "./cableNumbers";
import { cableRecordsApi, windowFailure, type HookupPart } from "./cableRecordsApi";
import { RecordWindow, type RecordEdit } from "./RecordWindow";
import { useConfirm } from "./useConfirm";

/* Structured cable reference (owner 10.10.2026: «наведи порядок в базах коаксиалов, монтажных проводов и сечений»):
   «Сечения AWG ↔ мм²» (one row per conductor size), «Монтажные провода» (series + conductor as a size row + insulation,
   outer Ø, voltage, temperature) and the coax card a tester reads at the VNA. Backend: references/cable_structure.py. */

export { CABLE_KIND_LABELS };

/** The columns of one list (owner 20.10.2026: «у каждого своя структура»): the list's own БД.ПРОВ columns and the ones the
    owner added to it — never another list's. A server without the per-list sets (an old answer) gives the shared ones. */
export function kindColumns(data: CablesResult, kind: CableKind): { columns: string[]; own: string[]; removed: string[] } {
  const own = data.custom_columns_by_kind?.[kind] ?? (data.columns_by_kind ? [] : data.custom_columns ?? []);
  const columns = data.columns_by_kind?.[kind] ?? data.columns;
  return { columns: [...new Set([...columns, ...own])], own, removed: data.removed_columns_by_kind?.[kind] ?? [] };
}

/** The cells the card and editor of an EXISTING row show: the list's columns, then those removed from the list
    25.10.2026 (no table column; the row keeps the value and takes edits to it). A new row — the list's columns only. */
export const cardColumns = (columns: string[], removed: string[]): string[] => [...columns, ...removed.filter((name) => !columns.includes(name))];

/** A cell of the cable lists (REF-W24): an empty one is «—», a long text is cut with the whole of it on hover. */
export function cellText(text: string, long = false): ReactNode {
  if (!text.trim()) return <span className="cell-empty">—</span>;
  return long ? <span className="cable-clip" title={text}>{text}</span> : text;
}
/** An address is «открыть», anything else — as a text cell. */
export function datasheetCell(text: string, label: string, long = true): ReactNode {
  const href = text.trim();
  return /^https?:\/\/\S+$/i.test(href)
    ? <a href={href} target="_blank" rel="noreferrer" title={href} aria-label={label} onClick={(event) => event.stopPropagation()}>открыть</a>
    : cellText(text, long);
}

/** A number as the shop reads it: comma decimal, no trailing zeros. */
export const num = (value: number | null | undefined): string =>
  value === null || value === undefined ? "" : String(value).replace(".", ",");
export const freq = (mhz: number | null): string =>
  mhz === null ? "" : mhz >= 1000 ? `${num(Math.round(mhz / 10) / 100)} ГГц` : `${num(mhz)} МГц`;
const signed = (value: number | null) => value === null ? "" : value > 0 ? `+${value}` : String(value).replace("-", "−");
export const range = (low: number | null, high: number | null) =>
  low === null && high === null ? "" : `${low === null ? "…" : signed(low)} … ${high === null ? "…" : signed(high)}`;
const TEMP_NUMBER = /^[+-]?\d+(?:[.,]\d+)?$/;
/** Temperature typed into one cell as the table shows it — «−60 … +200», also «-60...200», «от -60 до +200», «-60 – 200»,
    «… +80» (no lower bound) — into the pair the wire's window has; an empty text clears both. A text that is not a
    range is refused with the way to write it. */
export function parseTempRange(text: string): { min: string; max: string } {
  const plain = text.replace(/−/g, "-").replace(/°\s*[CС]?/gi, "").replace(/^\s*от\s*/i, "").trim();
  if (!plain) return { min: "", max: "" };
  const parts = plain.split(/\s*(?:…|\.{2,}|до|–|—|;|\/)\s*/i);
  let [low, high] = parts.length === 2 ? parts : ["", ""];
  if (parts.length !== 2) {
    const dashed = plain.match(/^([+-]?\d+(?:[.,]\d+)?)\s*-\s*([+-]?\d+(?:[.,]\d+)?)$/) ?? plain.match(/^(\S+)\s+(\S+)$/);
    if (!dashed) throw new Error("Температура — «от … до», например −60 … +200");
    [low, high] = [dashed[1], dashed[2]];
  }
  const bound = (value: string) => {
    const clean = value.trim();
    if (!clean || clean === "…") return "";
    if (!TEMP_NUMBER.test(clean)) throw new Error("Температура — «от … до», например −60 … +200");
    return clean.replace(/^\+/, "");
  };
  const min = bound(low);
  const max = bound(high);
  if (min && max && Number(min.replace(",", ".")) > Number(max.replace(",", "."))) throw new Error("Температура «от» больше «до»");
  return { min, max };
}

export const spanText = (card: CoaxCard): string =>
  card.span_to_ghz === null ? "" : `${freq(card.span_from_mhz)} – ${num(card.span_to_ghz)} ГГц`;

// БД.ПРОВ cells the structure stands for: edited here only through the structure, so both stay the same.
const MIRRORED = ["Сечение, мм2", "AWG", "Наружный диаметр, мм", "Изоляция", "Напряжение, В", "Темп. от, °C", "Темп. до, °C"];
const TYPE = "Тип провода";

function gaugeOption(gauge: WireGauge): string {
  return [gauge.label, gauge.conductor_d_mm !== null ? `жила Ø ${num(gauge.conductor_d_mm)} мм` : ""].filter(Boolean).join(" · ");
}

// --- «Сечения AWG ↔ мм²» ---

// The stranding is a property of each wire (owner 12.10.2026), not of the size: the gauge form no longer shows it, and
// `strands` only rides along so a save does not wipe what the table still holds.
type GaugeDraft = { awg: string; section_mm2: string; conductor_d_mm: string; strands: string };
const gaugeDraft = (gauge: WireGauge | null): GaugeDraft => ({
  awg: gauge?.awg ?? "", section_mm2: num(gauge?.section_mm2), conductor_d_mm: num(gauge?.conductor_d_mm), strands: gauge?.strands ?? "",
});
const GAUGE_TITLES: Record<string, string> = { awg: "AWG", section_mm2: "Сечение, мм²", conductor_d_mm: "Ø жилы, мм" };

export function GaugeTable({ gauges, canEdit, onSaved }: {
  gauges: WireGauge[];
  canEdit: boolean;
  onSaved: (message: string) => Promise<void> | void;
  /** Не используется с 27.12.2026: отказ остаётся в окне записи. */
  onError?: (message: string) => void;
}) {
  const [adding, setAdding] = useState(false);
  const [openId, setOpenId] = useState("");
  const opened = gauges.find((gauge) => gauge.id === openId) ?? null;
  // Owner 25.10.2026: «размер, затем наименование» — the section as a number, no section — last, then AWG.
  const ordered = useMemo(() => [...gauges].sort((a, b) => compareNumbers(a.section_mm2, b.section_mm2) || compareNames(a.awg, b.awg)), [gauges]);
  const columns: DataColumn<WireGauge>[] = [
    { key: "awg", title: "AWG", value: (gauge) => gauge.awg, render: (gauge) => gauge.awg ? <strong>{gauge.awg}</strong> : <span className="cell-empty" title="Только ГОСТ — номера AWG у этого сечения нет">—</span> },
    { key: "section", title: "Сечение, мм²", numeric: true, value: (gauge) => gauge.section_mm2, render: (gauge) => num(gauge.section_mm2) },
    // Ø жилы правится прямо в ячейке тем же сохранением, что форма сечения; AWG и сечение — ключ строки, в форме.
    { key: "dia", title: "Ø жилы, мм", numeric: true, value: (gauge) => gauge.conductor_d_mm ?? "", render: (gauge) => num(gauge.conductor_d_mm) || <span className="muted">—</span>,
      edit: canEdit ? {
        value: (gauge) => num(gauge.conductor_d_mm),
        save: async (gauge, value) => {
          try { await referencesApi.saveGauge(gauge.id, { ...gaugeDraft(gauge), conductor_d_mm: value }); } catch (reason) { throw cellFailure(reason); }
        },
      } : undefined },
    { key: "wires", title: "Монтажных проводов", numeric: true, value: (gauge) => gauge.wires, render: (gauge) => gauge.wires || <span className="muted">—</span> },
  ];
  return <>
    {adding && <GaugeWindow gauge={null} close={() => setAdding(false)} onDone={async (message) => { setAdding(false); await onSaved(message); }} />}
    {opened && <GaugeWindow key={opened.id} gauge={opened} close={() => setOpenId("")} onDone={async (message) => { setOpenId(""); await onSaved(message); }} />}
    <DataTable
      label="Сечения AWG ↔ мм²"
      rows={ordered}
      columns={columns}
      rowKey={(gauge) => gauge.id}
      storageKey="db:gauges"
      // No groups: one block titled by the list, as every list of «База данных» (owner 25.10.2026).
      blocks
      sharedKey="gauges"
      exportName="Сечения AWG - мм2"
      onRowClick={canEdit ? (gauge) => setOpenId(gauge.id) : undefined}
      rowLabel={(gauge) => gauge.label}
      presets={gauges.some((gauge) => gauge.conductor_d_mm === null) ? [{ label: "Без Ø жилы", test: (gauge) => gauge.conductor_d_mm === null }] : undefined}
      onEdited={() => onSaved("")}
      emptyText="Таблица сечений пуста — добавьте сечение."
      frame
      sortHint="сечение, затем AWG"
      primary={canEdit ? <button type="button" className="primary small" disabled={adding} onClick={() => setAdding(true)}>+ Запись</button> : undefined}
    />
  </>;
}

function GaugeWindow({ gauge, close, onDone }: { gauge: WireGauge | null; close: () => void; onDone: (message: string) => Promise<void> }) {
  const [confirm, confirmWindow] = useConfirm();
  const [refusal, setRefusal] = useState("");
  async function save(edits: RecordEdit[], values: Record<string, string>) {
    setRefusal("");
    refuseIn([...((values.section_mm2 ?? "").trim() ? [] : ["section_mm2: заполните — по сечению провод находит жилу"]), ...numberProblems(edits)]);
    const draft: GaugeDraft = { ...gaugeDraft(gauge), ...values };
    let saved: WireGauge;
    try { saved = await referencesApi.saveGauge(gauge?.id ?? null, draft); } catch (reason) { throw windowFailure(reason, "gauge", "Сечение не сохранено"); }
    const name = draft.awg.trim() ? `${saved.awg || draft.awg.trim()} AWG` : `${draft.section_mm2.trim()} мм²`;
    await onDone(gauge ? `Сечение ${name} сохранено` : `Сечение ${name} добавлено`);
  }
  async function remove() {
    if (!gauge || !await confirm({ title: `Удалить сечение ${gauge.label}?`, text: "Строка уйдёт из таблицы сечений; монтажных проводов на ней нет.", action: "Удалить сечение", danger: true })) return;
    try { await referencesApi.deleteGauge(gauge.id); } catch (reason) { setRefusal(windowFailure(reason, "gauge", "Сечение не удалено").message); return; }
    await onDone(`Сечение ${gauge.label} удалено`);
  }
  const values = gaugeDraft(gauge);
  return <>
    <RecordWindow
      label={gauge ? `Сечение ${gauge.label}` : "Новое сечение"} title={gauge ? `Сечение ${gauge.label}` : "Новая запись · Сечения AWG ↔ мм²"}
      crumb={`База данных · Сечения AWG ↔ мм²${gauge && !gauge.awg ? " · только ГОСТ" : ""}`}
      values={{ awg: values.awg, section_mm2: values.section_mm2, conductor_d_mm: values.conductor_d_mm }} isNew={!gauge}
      groups={[{ title: "Жила", fields: ["awg", "section_mm2", "conductor_d_mm"] }]} fieldTitle={(field) => GAUGE_TITLES[field] ?? field}
      required={(field) => field === "section_mm2"} onSave={save} close={close}
      danger={gauge && gauge.wires === 0 ? { label: "Удалить сечение…", run: () => void remove() } : undefined}
      extra={gauge && (refusal || gauge.wires > 0) ? <div className="rw-extra">
        {refusal && <p className="error-banner cr-gone" role="alert">{refusal}</p>}
        {gauge.wires > 0 && <p className="muted cr-gone">Монтажных проводов на этом сечении: {gauge.wires}</p>}
      </div> : undefined} />
    {confirmWindow}
  </>;
}

// --- «Монтажные провода» ---

const hookupPayload = (wire: Partial<HookupWire> | null | undefined): HookupPayload => ({
  series: wire?.series ?? "", gauge_id: wire?.gauge_id ?? "", insulation: wire?.insulation ?? "",
  outer_d_mm: num(wire?.outer_d_mm), voltage_v: num(wire?.voltage_v), temp_min_c: num(wire?.temp_min_c), temp_max_c: num(wire?.temp_max_c),
});

// Each colour is its own row (owner 20.10.2026: «имелось ввиду каждый цвет своя строка»): the row's colour, its dot
// and its name.
function WireColor({ name }: { name: string }) {
  const text = name.trim();
  if (!text) return <span className="muted">—</span>;
  const background = colorBackground(text);
  return <span className="wire-color">{background ? <i className="wire-dot" style={{ background }} aria-hidden="true" /> : <i className="wire-dot wire-dot-none" aria-hidden="true" />}{text}</span>;
}
/** A typed colour by the palette («кр» → «красный»), else as typed; a list is refused by the server in words. */
const oneColor = (value: string): string => canonicalColor(value.trim()) ?? value.trim();

const UNPARSED = "Не разобраны";
// The columns come in the group order of `cableColumnOrder.ts` with the list's «Только нужные» (owner 23.10.2026); the
// structure's «Изоляция» is no column (it repeats «Материал оболочки»), its value stays in the structure and the record.
const LINK = "Ссылка";
const DATASHEET = "Ссылка на datasheet";
// The coax parameters (owner 19.10.2026: «эти параметры для монтажных не нужны») are not columns of this list at all.
const COAX_ONLY = new Set(["Погонная ёмкость, пФ/м", "Радиус изгиба неподвижно, мм", "Радиус изгиба многократно, мм"]);
const CORE_MATERIAL = "Материал жилы";
const JACKET_MATERIAL = "Материал оболочки";

const EMPTY = <span className="muted">—</span>;

export function HookupWireTable({ data, canEdit, onSaved, kindSelect, toolbar, removeColumn, onArchive, chips }: {
  data: CablesResult;
  canEdit: boolean;
  onSaved: (message: string) => Promise<void> | void;
  /** Не используется с 27.12.2026: отказ остаётся в окне записи. */
  onError?: (message: string) => void;
  /** The «Вкладка» control of a row (moving it to another list), from CableTables. */
  kindSelect: (row: CableRow, value: CableKind, onChange: (kind: CableKind) => void) => ReactNode;
  toolbar?: ReactNode;
  /** «Удалить столбец» своего столбца БД.ПРОВ (окно подтверждения — у страницы). */
  removeColumn?: (name: string) => (() => void) | undefined;
  /** «В архив…» строки провода: окно — у страницы; нет обработчика — нет и кнопки. */
  onArchive?: (target: ArchiveTarget) => void;
  /** Чипы-отборы страницы после своих («Архив · N»). */
  chips?: ReactNode;
}) {
  const [adding, setAdding] = useState(false);
  const gauges = useMemo(() => data.gauges ?? [], [data.gauges]);
  const byId = useMemo(() => new Map(gauges.map((gauge) => [gauge.id, gauge])), [gauges]);
  // Grouped by series, sizes in a series by section as a number (the server's order is by text: 10, 16, 2,5, 4).
  const rows = useMemo(() => data.rows.filter((row) => row.kind === "wire").sort((a, b) =>
    (a.hookup ? 0 : 1) - (b.hookup ? 0 : 1)
    || (a.hookup?.series ?? "").localeCompare(b.hookup?.series ?? "", "ru")
    || compareNumbers(byId.get(a.hookup?.gauge_id ?? "")?.section_mm2, byId.get(b.hookup?.gauge_id ?? "")?.section_mm2)
    || compareNames(a.cable, b.cable)
    || compareNames(a.record?.fields[COLOR], b.record?.fields[COLOR])), [data.rows, byId]);
  const makerNames = useMemo(() => makerSuggestions(data.rows.map((item) => item.record?.fields[MAKERS] ?? "")), [data.rows]);
  const seriesColors = (series: string) => [...new Set(rows.filter((item) => item.hookup?.series === series.trim())
    .flatMap((item) => parseColors(item.record?.fields[COLOR] ?? "")))].join(", ");
  // The group header is the series name only (the table appends « · N»): voltage, temperature and jacket are in the
  // rows (owner 25.10.2026: «у группировки есть параметры, а в таблице нет — наоборот надо»).
  const groupLabel = (name: string) => name;
  const gaugeOf = (row: CableRow) => row.hookup ? byId.get(row.hookup.gauge_id) ?? null : null;
  // The structure is the mark's: a new colour of a structured mark takes it (`HookupWindow`).
  const hookupOf = (mark: string) => rows.find((item) => item.hookup && markKey(item.cable) === markKey(mark))?.hookup ?? null;
  const field = (row: CableRow, name: string) => row.record?.fields[name] ?? "";
  const clip = (text: string) => <span className="cable-clip" title={text}>{text}</span>;
  const { columns: kindCols, own, removed } = kindColumns(data, "wire");
  const rowCols = cardColumns(kindCols, removed);
  // Every value of a parsed wire is written from its cell the way the wire's window writes it: the whole structure with
  // the old values (the server refuses it when the wire changed meanwhile). The size is a pick from «Сечения AWG ↔ мм²»,
  // the temperature is typed as «−60 … +200». A wire not parsed yet is set up in its window.
  const writeHookup = async (row: CableRow, change: Partial<HookupPayload>) => {
    const old = hookupPayload(row.hookup);
    try {
      await referencesApi.saveHookup(row.record!.id, { ...old, ...change, old });
    } catch (reason) { throw cellFailure(reason); }
  };
  const parsed = (row: CableRow) => Boolean(row.hookup && row.record);
  const hookupEdit = (key: "series" | "outer_d_mm" | "insulation" | "voltage_v"): DataCellEdit<CableRow> | undefined => canEdit ? {
    enabled: parsed,
    value: (row) => hookupPayload(row.hookup)[key],
    save: (row, value) => writeHookup(row, { [key]: value }),
  } : undefined;
  const sizes = useMemo(() => [...gauges].sort((a, b) => a.section_mm2 - b.section_mm2), [gauges]);
  const gaugeEdit = (by: "awg" | "section"): DataCellEdit<CableRow> | undefined => canEdit ? {
    enabled: parsed,
    value: (row) => row.hookup?.gauge_id ?? "",
    // AWG is typed or pasted as «22» / «22 AWG», the section as «0,35» / «0.35».
    options: () => sizes.map((gauge) => ({
      value: gauge.id, label: gaugeOption(gauge),
      aliases: by === "awg" ? (gauge.awg ? [gauge.awg, `${gauge.awg} AWG`, `AWG ${gauge.awg}`] : [])
        : [num(gauge.section_mm2), String(gauge.section_mm2), `${num(gauge.section_mm2)} мм²`],
    })),
    save: (row, value) => writeHookup(row, { gauge_id: value }),
  } : undefined;
  const tempEdit: DataCellEdit<CableRow> | undefined = canEdit ? {
    enabled: parsed,
    value: (row) => row.hookup ? range(row.hookup.temp_min_c, row.hookup.temp_max_c) : "",
    save: (row, value) => {
      const { min, max } = parseTempRange(value);
      return writeHookup(row, { temp_min_c: min, temp_max_c: max });
    },
  } : undefined;
  const base: DataColumn<CableRow>[] = [
    { key: "cable", title: "Марка провода", value: (row) => row.cable, render: (row) => <>
      <strong>{row.cable}</strong>
      {!row.hookup && <> <span className="tone-warn" title={row.hookup_problem || "Жила не выбрана из таблицы сечений"}>не разобран</span></>}
    </> },
    // The row's one colour (owner 20.10.2026: «каждый цвет своя строка») right after the mark — the rows of a mark
    // differ by it: a dot and a name; typed as text («кр») it goes by the palette, the picker is in the window.
    { key: "color", title: "Цвет", value: (row) => field(row, COLOR), render: (row) => <WireColor name={field(row, COLOR)} />,
      edit: canEdit ? fieldCellEdit<CableRow>(COLOR, (row) => row.record, true, oneColor) : undefined },
    // The series is also the group header (owner 16.10); shown again since 25.10.2026 («Серия» groups a mark's colours).
    {
      key: "series", title: "Серия", value: (row) => row.hookup?.series ?? "", edit: hookupEdit("series"),
      render: (row) => row.hookup ? row.hookup.series : <span className="tone-warn" title={row.hookup_problem || "Жила не выбрана из таблицы сечений"}>не разобран</span>,
    },
    { key: "awg", title: "AWG", numeric: true, value: (row) => gaugeOf(row)?.awg ?? "", edit: gaugeEdit("awg") },
    { key: "section", title: "Сечение, мм²", numeric: true, value: (row) => gaugeOf(row)?.section_mm2 ?? "", render: (row) => num(gaugeOf(row)?.section_mm2) || EMPTY, edit: gaugeEdit("section") },
    // Ø жилы is the size row's (it changes with the size, or in «Сечения AWG ↔ мм²» for every wire of that size).
    { key: "core", title: "Ø жилы, мм", numeric: true, computed: true, hint: "По сечению — правится в «Сечения AWG ↔ мм²»", value: (row) => gaugeOf(row)?.conductor_d_mm ?? "", render: (row) => num(gaugeOf(row)?.conductor_d_mm) || EMPTY },
    { key: "strands", title: "Структура жилы", value: (row) => field(row, STRANDS), render: (row) => field(row, STRANDS) ? clip(field(row, STRANDS)) : EMPTY,
      edit: canEdit ? fieldCellEdit<CableRow>(STRANDS, (row) => row.record) : undefined },
    { key: "outer", title: "Ø наружный, мм", numeric: true, value: (row) => row.hookup?.outer_d_mm ?? "", render: (row) => num(row.hookup?.outer_d_mm) || EMPTY, edit: hookupEdit("outer_d_mm") },
    { key: "voltage", title: "Напряжение, В", numeric: true, value: (row) => row.hookup?.voltage_v ?? "", render: (row) => row.hookup?.voltage_v ?? EMPTY, edit: hookupEdit("voltage_v") },
    { key: "temp", title: "Температура, °C", value: (row) => row.hookup ? range(row.hookup.temp_min_c, row.hookup.temp_max_c) : "", render: (row) => (row.hookup ? range(row.hookup.temp_min_c, row.hookup.temp_max_c) : "") || EMPTY, edit: tempEdit },
    ...kindCols.filter((name) => name !== MARK && name !== CORE_COLORS && name !== COLOR && name !== STRANDS && !MIRRORED.includes(name) && !COAX_ONLY.has(name)).map((name): DataColumn<CableRow> => ({
      key: name, title: cableLabel(name), value: (row) => field(row, name),
      // «открыть» — the supplier's page and the maker's datasheet, as on the coax lists.
      render: (row) => name === LINK ? datasheetCell(field(row, name), `Открыть страницу ${row.cable} у поставщика`)
        : name === DATASHEET ? datasheetCell(field(row, name), `Открыть даташит ${row.cable}`) : cellText(field(row, name), true),
      // «Тип провода» is free text as in the window; the list a wire is in — the «Вкладка» cell.
      edit: !canEdit ? undefined : own.includes(name) ? ownCellEdit<CableRow>(name, (row) => row.record) : fieldCellEdit<CableRow>(name, (row) => row.record),
      remove: own.includes(name) ? removeColumn?.(name) : undefined,
    })),
  ];
  // Group order (core → jacket → outer Ø, owner 23.10.2026) and the list's columns only (25.10.2026: nothing hidden;
  // «Вкладка» / «Почему здесь» are the row window's «Вкладка», not columns); a column the owner just added is shown.
  const columns = arrangeCableColumns("wire", base, (key) => own.includes(key) && !knownCableColumn(key));
  const unparsed = rows.filter((row) => !row.hookup).length;
  const current = useOpenRow(rows);
  const opened = current.row;
  const form = { gauges, kindSelect, seriesColors, makerNames, hookupOf, own };
  return <>
    {adding && <HookupWindow {...form} row={null} columns={kindCols} reread={async () => { await onSaved(""); }} close={() => setAdding(false)}
      onDone={async (message) => { setAdding(false); await onSaved(message); }} />}
    {opened && canEdit && <HookupWindow key={opened.id} {...form} row={opened} columns={rowCols} gone={current.gone}
      reread={() => current.reread(() => onSaved(""))} close={current.close}
      onDone={async (message) => { current.close(); await onSaved(message); }}
      onRemove={opened.record && onArchive ? () => onArchive({ id: opened.record!.id, name: opened.cable }) : undefined} />}
    {opened && !canEdit && <EditWindow key={opened.id} label={`Провод ${opened.cable}`} title={opened.cable} close={current.close}>
      {() => <HookupCard row={opened} gauge={gaugeOf(opened)} columns={rowCols} />}
    </EditWindow>}
    <DataTable
      label="Монтажные провода"
      rows={rows}
      columns={columns}
      rowKey={(row) => row.id}
      rowLabel={(row) => row.cable}
      // New keys with the columns of 25.10 (see CableTables): an older layout or shared set does not hide one of them.
      storageKey="db:cables:wire-structured:2510"
      sharedKey="prov:wire-structured:2510"
      groupBy={(row) => row.hookup?.series ?? UNPARSED}
      groupLabel={groupLabel}
      groupSort
      // A series is its own block (owner 25.10.2026: «визуал БД один», as «Оболочки»).
      blocks
      pageSize={Infinity}
      exportName="Монтажные провода"
      onRowClick={(row) => current.open(row.id)}
      presets={[
        ...(unparsed ? [{ label: "Не разобраны", test: (row: CableRow) => !row.hookup }] : []),
        { label: "Без Ø", test: (row: CableRow) => row.hookup?.outer_d_mm === null || row.hookup?.outer_d_mm === undefined },
        { label: "Без цвета", test: (row: CableRow) => !field(row, COLOR).trim() },
      ].filter((preset) => rows.some(preset.test))}
      onEdited={() => onSaved("")}
      emptyText="Монтажных проводов нет — добавьте провод."
      frame
      sortHint={CABLE_SORT_HINT.wire}
      columnTools={toolbar}
      chips={chips}
      primary={canEdit ? <button type="button" className="primary small" disabled={adding} onClick={() => setAdding(true)}>+ Запись</button> : undefined}
    />
  </>;
}

function HookupCard({ row, gauge, columns }: { row: CableRow; gauge: WireGauge | null; columns: string[] }) {
  const cells = row.record ? columns.filter((name) => row.record?.fields[name] && name !== MARK) : [];
  return <div className="reference-fields cable-card">
    <span><small>Жила</small>{gauge ? gaugeOption(gauge) : row.hookup_problem || "не выбрана"}</span>
    {cells.map((name) => <span key={name}><small>{cableLabel(name)}</small>{datasheetCell(row.record?.fields[name] ?? "", `Открыть: ${cableLabel(name)} ${row.cable}`, false)}</span>)}
  </div>;
}

// A монтажный wire row has ONE colour («Цвет», `cableRecordForm.COLOR`); «Цвета» is the multicore list, no column of this list.
const CORE_COLORS = "Цвета";
/** The ETK generator's cable key (backend `cable_key`): no case, spaces, hyphens. */
const markKey = (mark: string) => mark.toLowerCase().replace(/[\s-]/g, "");
// Short labels of the form; the cell keeps its column name.
const wireLabel = (name: string): string => name === STRANDS ? "Структура жилы: проволок × Ø, мм" : formLabel(name);
const STRUCTURE = ["series", "gauge_id", "outer_d_mm", "voltage_v", "temp_min_c", "temp_max_c"] as const;
const NEW_WIRE_TYPE = "монтажный";
const UNREAD_GAUGE = "сечение не прочитано";

/** A structure is on the server for the mark and no active row shows it: every wire of the mark is in the archive. An
    unread list proves nothing — false. */
async function onlyArchived(mark: string): Promise<boolean> {
  const list = await api<CablesResult>("/api/references/cables?include_archived=true").catch(() => null);
  const rows: Array<CableRow & { archived?: boolean }> = (list?.rows ?? []).filter((item) => item.kind === "wire" && markKey(item.cable) === markKey(mark));
  return rows.some((item) => item.hookup) && rows.every((item) => item.archived);
}

/** The record of a монтажный wire in the window of the terminals (REF-W14): its cells, its structure (series, size, Ø, voltage,
    temperature) and the move go in one request; a refusal stays in the window with the input (REF-W01). */
function HookupWindow({ row, columns, own, gauges, onRemove, gone = false, reread, close, onDone, kindSelect, seriesColors, makerNames, hookupOf }: {
  row: CableRow | null;
  columns: string[];
  own: string[];
  gauges: WireGauge[];
  /** «В архив…»: окно — у страницы; нет обработчика — нет и кнопки. */
  onRemove?: () => void;
  gone?: boolean;
  reread: () => Promise<void>;
  close: () => void;
  onDone: (message: string) => Promise<void>;
  kindSelect: (row: CableRow, value: CableKind, onChange: (kind: CableKind) => void) => ReactNode;
  seriesColors: (series: string) => string;
  makerNames: string[];
  /** The structure of a mark already in the list (another colour of it), null — none. */
  hookupOf: (mark: string) => HookupWire | null;
}) {
  const cells = row?.record?.fields ?? {};
  // The mirrored cells are written by the structure; a coax parameter is shown only when the row holds one.
  const names = [...new Set([MARK, ...columns])].filter((name) => !MIRRORED.includes(name) && name !== CORE_COLORS && name !== COLOR && name !== MAKERS
    && (!COAX_ONLY.has(name) || Boolean((cells[name] ?? "").trim())) && (!row || columns.includes(name) || name in cells));
  const extras = [COLOR, MAKERS].filter((name) => columns.includes(name) || name in cells);
  const unparsed = Boolean(row?.record && !row.hookup);
  const shown = hookupPayload(row?.hookup ?? row?.hookup_suggestion);
  // The window shows and compares «Сечение» by its words (a colleague's change reads «20 AWG…» → «22 AWG…», not two ids);
  // the id goes to the server. Every label seen is kept: a size edited meanwhile still leads to its row, and a size the
  // list no longer brings keeps the words it had — never the id on the screen.
  const gaugeIds = useRef(new Map<string, string>());
  const gaugeLabels = useRef(new Map<string, string>());
  const unread = useRef(0);
  const keepGauge = (id: string, label: string) => { gaugeIds.current.set(label, id); gaugeLabels.current.set(id, label); return label; };
  gauges.forEach((gauge) => keepGauge(gauge.id, gaugeOption(gauge)));
  const gaugeId = (text: string) => gaugeIds.current.get(text) ?? text;
  const gaugeName = (id: string) => !id ? "" : gaugeLabels.current.get(id)
    ?? keepGauge(id, unread.current++ ? `${UNREAD_GAUGE} (${unread.current})` : UNREAD_GAUGE);
  // `insulation` is no field of the form (owner 15.10.2026), but the structure is saved whole: it follows the row.
  const values: Record<string, string> = { ...Object.fromEntries(names.map((name) => [name, cells[name] ?? ""])), ...shown, gauge_id: gaugeName(shown.gauge_id) };
  const [structure, setStructure] = useState(false);
  const form = useCableForm({ row, kind: "wire", extras, gone, seriesColors: seriesColors(shown.series), makerNames, kindSelect, reread });
  const sorted = useMemo(() => [...gauges].sort((a, b) => a.section_mm2 - b.section_mm2), [gauges]);

  function payload(typed: Record<string, string>, value: (name: keyof HookupPayload) => string, edits: RecordEdit[]): HookupPayload {
    const all = { insulation: typed.insulation ?? "", ...Object.fromEntries(STRUCTURE.map((name) => [name, value(name)])) } as HookupPayload;
    const empty = [["series", "заполните"], ["gauge_id", "выберите сечение из списка"]].filter(([name]) => !all[name as "series" | "gauge_id"].trim());
    refuseIn([...empty.map(([name, words]) => `${name}: ${words}`), ...numberProblems(edits)]);
    return all;
  }

  /** «Провод уже поменяли» about a mark the window could not see: say what is there. */
  async function markRefusal(mark: string): Promise<Error> {
    if (await onlyArchived(mark)) return new Error(`${MARK}: строение этой марки уже записано, все её провода в архиве — верните один из архива`);
    await reread(); // the list was behind: the new mark, or this wire, got another structure meanwhile
    return new Error(`${MARK}: строение «${mark}»${row ? " или этого провода" : ""} поменял коллега — список перечитан, проверьте и сохраните ещё раз`);
  }

  async function save(entered: RecordEdit[], asTyped: Record<string, string>) {
    const [edits, typed] = withPlainMinus(entered, asTyped);
    const of = (name: string) => name === "gauge_id" ? gaugeId((typed.gauge_id ?? "").trim()) : (typed[name] ?? "").trim();
    const isStructure = (name: string) => (STRUCTURE as readonly string[]).includes(name);
    if (!row) {
      const mark = of(MARK);
      // Another colour of a structured mark: the structure is the mark's — an empty field keeps its value, nothing changed is not sent.
      const known = hookupOf(mark);
      const shared = known ? hookupPayload(known) : null;
      const wire = payload({ insulation: shared?.insulation ?? "" }, (name) => of(name) || (shared?.[name] ?? ""), edits);
      const hookup: HookupPart | undefined = shared && STRUCTURE.every((name) => wire[name] === shared[name]) ? undefined : { ...wire, old: shared };
      const fields = Object.fromEntries([...names, ...extras].map((name) =>
        [name, (extras.includes(name) ? form.valueOf(name) : typed[name] ?? "").trim() || (name === TYPE ? NEW_WIRE_TYPE : "")]));
      try {
        await form.send(() => cableRecordsApi.create("wire", fields, { hookup }), true);
      } catch (reason) {
        throw /^Провод уже поменяли/.test((reason as Error).message) ? await markRefusal(mark) : reason;
      }
      return onDone(`«${mark}» добавлен`);
    }
    if (!row.record) return onDone("");
    const own_ = [...edits.filter((edit) => !isStructure(edit.field)), ...form.edits];
    const mark = of(MARK) || row.cable;
    const renamed = markKey(mark) !== markKey(row.cable);
    const known = renamed ? hookupOf(mark) : null;
    const taken = () => new Error(`${MARK}: «${mark}» уже есть в списке со своим строением${known ? ` (${gaugeName(known.gauge_id)})` : ""}. Ничего не записано: откройте её или добавьте ей этот цвет новой записью`);
    let hookup: HookupPart | undefined;
    if (structure || edits.some((edit) => isStructure(edit.field))) {
      // The server compares the structure with the one of the new mark: it could only answer «Провод уже поменяли», time after time.
      if (known) throw taken();
      const before = { ...typed, ...Object.fromEntries(edits.map((edit) => [edit.field, edit.old])) };
      const was: Record<string, string> = { ...before, gauge_id: gaugeId(before.gauge_id ?? "") };
      hookup = { ...payload(typed, of, edits), old: row.hookup ? { insulation: was.insulation ?? "", ...Object.fromEntries(STRUCTURE.map((name) => [name, was[name] ?? ""])) } as HookupPayload : null };
    } else refuseIn(numberProblems(edits));
    if (!await form.agreed(row.cable)) return;
    try {
      await form.send(() => cableRecordsApi.save(row.record!.id, own_, { hookup, moveTo: form.moves ? form.moveTo : undefined }), true);
    } catch (reason) {
      // The base keeps one structure per mark: the only row of its mark cannot take a mark that has one.
      const collided = renamed && /изменён конкурентно/i.test((reason as Error).message);
      if (collided && known) throw taken();
      if (!collided && !(renamed && hookup && /^Провод уже поменяли/.test((reason as Error).message))) throw reason;
      throw await markRefusal(mark);
    }
    return onDone(form.moves ? `«${mark}» перенесён во вкладку «${CABLE_KIND_LABELS[form.moveTo]}», заполненные значения сохранены` : `«${mark}» сохранён`);
  }

  return <>
    <RecordWindow
      label={row ? `Провод ${row.cable}` : "Новый монтажный провод"}
      title={row ? [row.cable, (cells[COLOR] ?? "").trim()].filter(Boolean).join(" · ") : "Новая запись · Монтажные провода"}
      crumb={`База данных · Монтажные провода${unparsed ? ` · не разобран: ${row?.hookup_problem || "жила не выбрана"}` : ""}`}
      values={values} isNew={!row}
      groups={cableGroups([...names, ...STRUCTURE], (name) => own.includes(name) && !knownCableColumn(name))}
      fieldTitle={wireLabel}
      options={(name) => name === "gauge_id" ? [{ value: "", label: "— выберите сечение —" }, ...sorted.map((gauge) => ({ value: gaugeOption(gauge), label: gaugeOption(gauge) }))] : undefined}
      required={(name) => name === MARK || name === "series" || name === "gauge_id"}
      note={row ? undefined : `если пусто: «${TYPE}» — «${NEW_WIRE_TYPE}»; Ø, напряжение и температура — от марки, если её строение уже записано`}
      pending={form.pending + (structure ? 1 : 0)} pendingLabel={structure && !form.pending ? "Записать строение" : form.pendingLabel} disabled={form.blocked}
      danger={onRemove ? { label: "В архив…", run: onRemove } : undefined}
      onSave={save} onStale={reread} close={close}
      // «Цвет» is the first thing a person sets — the base keeps one row per colour.
      inGroup={{ "Основное": form.pair }}
      extra={form.extra(unparsed && <label className="cr-toggle"><input type="checkbox" checked={structure} onChange={(event) => setStructure(event.target.checked)} />
        Серия, сечение, Ø, напряжение и температура взяты из строки базы — проверено, записать как строение провода</label>, false)}
    />
    {form.confirmWindow}
  </>;
}

// --- «Коаксиальные кабели»: the card ---

const KIND_LABELS: Record<string, string> = { nominal: "ном.", typical: "тип.", max: "макс." };
const CONFIDENCE_TONE: Record<string, string> = { высокая: "tone-ok", средняя: "tone-ok", низкая: "tone-warn" };

/** Russian decimal comma inside free text from the data file («7×0.102» → «7×0,102»). */
const ruDecimals = (text: string): string => text.replace(/(\d)\.(\d)/g, "$1,$2");
const LOSS_UNITS: Record<string, string> = { "dB/m": "дБ/м", "dB/100m": "дБ/100 м", "dB/100ft": "дБ/100 фут", "dB/ft": "дБ/фут", "dB/km": "дБ/км" };
type CoaxPoint = CoaxCard["attenuation"][number];
/** How a dB/m figure was obtained, in one word; the full wording stays in the tooltip and the footnote. */
const lossMethod = (point: CoaxPoint): string => point.interpolated
  ? (/^экстрапол/i.test(point.basis) ? "экстраполяция" : "интерполяция")
  : point.derived ? "пересчёт" : "таблица";
const lossMethodText = (point: CoaxPoint): string => {
  const between = point.basis.match(/между\s+([\d.,]+)\s+и\s+([\d.,]+)\s+МГц/i);
  if (point.interpolated) return between ? `${lossMethod(point)} ${num(Number(between[1]))}–${num(Number(between[2]))} МГц` : lossMethod(point);
  return point.basis && point.basis.length <= 24 ? ruDecimals(point.basis) : lossMethod(point);
};
const sourceName = (source: string): string => {
  try { return new URL(source).hostname.replace(/^www\./, ""); } catch { return source; }
};

/** The card of a coax cable holds only what the VNA check needs (owner 19.10.2026: «внутри карточки оставляем только
    параметры для векторника, ну и совместимые разъёмы»): header, markers, the source's attenuation, notes, sources.
    Construction and parameters are table columns; `aside` — the row's compatible connectors, next to the markers. */
const DOC_KINDS: Record<string, string> = { passport: "паспорт", datasheet: "спецификация поставщика", page: "страница изготовителя" };

export function CoaxCardView({ card, exact, aside, compact = false }: { card: CoaxCard; exact: boolean; aside?: ReactNode; compact?: boolean }) {
  // dB/m at a marker: a published point first (typical / nominal, then max), else the interpolated one.
  const lossAt = (mhz: number | null) => {
    const points = card.attenuation.filter((point) => point.freq_mhz === mhz);
    const rank = (point: CoaxPoint) => (point.interpolated ? 10 : 0) + (point.kind === "max" ? 1 : 0);
    return [...points].sort((a, b) => rank(a) - rank(b))[0] ?? null;
  };
  const onMarkers = new Set(card.markers.map((marker) => marker.freq_mhz));
  const datasheet = card.attenuation.some((point) => point.unit !== "dB/m" || point.kind === "max" || point.interpolated || !onMarkers.has(point.freq_mhz));
  const temp = range(card.params.temp_min_c ?? null, card.params.temp_max_c ?? null);
  const lossTemp = card.attenuation.find((point) => point.temp_c !== null)?.temp_c ?? null;
  const hasReference = card.markers.some((marker) => marker.vswr_ref !== null);
  const hasEstimate = card.markers.some((marker) => lossAt(marker.freq_mhz)?.interpolated);
  // The datasheet table drops a column nobody fills: the cable's own unit, the kind, the temperature.
  const showSource = card.attenuation.some((point) => point.unit !== "dB/m");
  const showKind = card.attenuation.some((point) => point.kind !== "nominal");
  const showTemp = card.attenuation.some((point) => point.temp_c !== null);
  const footnotes = [...new Set(card.attenuation.filter((point) => point.interpolated && /^экстрапол/i.test(point.basis)).map((point) => ruDecimals(point.basis)))];
  const flag = card.verified
    ? `проверено по datasheet${card.confidence ? ` · достоверность ${card.confidence}` : ""}`
    : card.confidence || "не проверено";
  // A maker's card (owner 01.12.2026): the maker and the article first, the type card it falls back to.
  const rated = card.max_operating_ghz === null ? ""
    : card.min_operating_mhz !== null && card.min_operating_mhz !== undefined
      ? `${num(card.min_operating_mhz / 1000)}–${num(card.max_operating_ghz)} ГГц` : `до ${num(card.max_operating_ghz)} ГГц`;
  const returnLoss = card.params.return_loss_db;
  const facts: Array<[string, string, string | undefined]> = [
    ["Изготовитель", card.maker ? `${card.maker}, арт. ${card.article}` : "", undefined],
    ["Тип", card.maker && card.base_type && card.base_type !== card.name ? card.base_type : "", "карточка типа — запасной вариант, когда изготовитель не выбран"],
    ["Диапазон VNA", spanText(card), undefined],
    ["Рабочая частота", rated, card.max_operating_note || undefined],
    ["Возвратные потери, дБ", returnLoss !== undefined && returnLoss !== null ? `≥ ${num(returnLoss)}` : "", undefined],
    ["Частота среза TE11", card.fc_ghz !== null ? `≈ ${num(card.fc_ghz)} ГГц` : "", card.fc_note ? ruDecimals(card.fc_note) : undefined],
    ["Температура", temp ? `${temp} °C` : "", undefined],
  ];
  return <section className="coax-card" aria-label={`Карточка кабеля ${card.name}`}>
    <header className="coax-card-head">
      <div className="coax-title">
        {compact
          ? !exact && <h3><small>Карточка семейства {card.name}</small></h3> // the window above already names the cable and its family
          : <h3>{card.name}{!exact && <small> — карточка семейства</small>}</h3>}
        {!compact && card.family && <span className="coax-desc">{ruDecimals(card.family)}</span>}
        <span className={`coax-flag ${card.verified ? CONFIDENCE_TONE[card.confidence] ?? "tone-ok" : "tone-warn"}`}>{flag}</span>
      </div>
      {!compact && <dl className="coax-facts">{facts.filter(([, value]) => value).map(([label, value, note]) => <div key={label} title={note}>
        <dt>{label}</dt><dd>{value}</dd>
      </div>)}</dl>}
    </header>
    {compact && card.maker && <p className="coax-note">{/* the record window shows the row; the maker's card adds who makes it */}
      Изготовитель: <b>{card.maker}</b>, арт. <b>{card.article}</b>{rated ? ` · рабочая частота ${rated}` : ""}
      {returnLoss !== undefined && returnLoss !== null ? ` · обратные потери ≥ ${num(returnLoss)} дБ` : ""}
      {card.base_type && card.base_type !== card.name ? ` · тип ${card.base_type}` : ""}</p>}
    {card.span_note && <p className="coax-note">Диапазон: {ruDecimals(card.span_note)}</p>}
    <div className="coax-grid">
      <div className="coax-col">
        <table className="coax-mini" aria-label="Маркеры VNA">
          <caption>Маркеры VNA <small>КСВН — норма приёмки (предложено)</small></caption>
          <thead><tr><th>Частота</th><th className="num">КСВН ≤</th>{hasReference && <th className="num" title="КСВН, который гарантирует паспорт эталонной сборки — по нему решается спорный брак">Паспорт ≤</th>}<th className="num">дБ/м{lossTemp !== null ? ` при ${num(lossTemp)} °C` : ""}</th></tr></thead>
          <tbody>{card.markers.length === 0
            ? <tr><td colSpan={hasReference ? 4 : 3} className="muted">Маркеров нет</td></tr>
            : card.markers.map((marker, index) => {
              const loss = lossAt(marker.freq_mhz);
              return <tr key={index} className={marker.peak ? "coax-peak" : undefined}>
                <td className={marker.peak ? "wrap" : undefined}>{marker.peak ? "Peak — максимум по диапазону" : freq(marker.freq_mhz)}</td>
                <td className="num" title={marker.note ? ruDecimals(marker.note) : undefined}>{marker.vswr_max !== null ? num(marker.vswr_max) : <span className="muted">—</span>}</td>
                {hasReference && <td className="num">{marker.vswr_ref !== null ? num(marker.vswr_ref) : <span className="muted">—</span>}</td>}
                <td className={`num${loss?.interpolated ? " coax-est" : ""}`} title={loss ? [ruDecimals(loss.basis), loss.derived ? `пересчитано из ${num(loss.value)} ${LOSS_UNITS[loss.unit] ?? loss.unit}` : ""].filter(Boolean).join("; ") || undefined : undefined}>
                  {loss ? <>{loss.interpolated ? "≈ " : ""}{num(Math.round(loss.loss_db_m * 100) / 100)}</> : <span className="muted">—</span>}
                </td>
              </tr>;
            })}</tbody>
        </table>
        {hasEstimate && <p className="coax-legend">≈ — в источнике нет точки на этой частоте: значение посчитано между соседними точками таблицы или по аппроксимации.</p>}
      </div>
      {aside && <div className="coax-col">{aside}</div>}
    </div>
    {datasheet && <div className="coax-wide"><table className="coax-mini coax-datasheet" aria-label="Затухание по источнику">
      <caption>Затухание по источнику</caption>
      <thead><tr>
        <th>Частота</th><th className="num">дБ/м</th>{showSource && <th className="num">В источнике</th>}{showKind && <th>Тип</th>}{showTemp && <th className="num">t, °C</th>}<th>Как получено</th><th>Источник</th>
      </tr></thead>
      <tbody>{card.attenuation.map((point, index) => <tr key={index}>
        <td>{freq(point.freq_mhz)}</td>
        <td className={`num${point.interpolated ? " coax-est" : ""}`}>{num(Math.round(point.loss_db_m * 1000) / 1000)}</td>
        {showSource && <td className="num">{point.unit !== "dB/m" ? <>{num(point.value)} <span className="muted">{LOSS_UNITS[point.unit] ?? point.unit}</span></> : <span className="muted">—</span>}</td>}
        {showKind && <td>{KIND_LABELS[point.kind] ?? point.kind}</td>}
        {showTemp && <td className="num">{num(point.temp_c) || "—"}</td>}
        <td className="wrap" title={point.basis ? ruDecimals(point.basis) : undefined}>{lossMethodText(point)}</td>
        <td>{point.source ? <a href={point.source} target="_blank" rel="noreferrer" title={point.source}>{sourceName(point.source)}</a> : <span className="muted">—</span>}</td>
      </tr>)}</tbody>
    </table>
    {footnotes.map((text) => <p key={text} className="coax-legend">Экстраполяция: {text}.</p>)}
    </div>}
    {card.notes && <p className="coax-note">{ruDecimals(card.notes)}</p>}
    {(card.sources.length > 0 || card.changes.length > 0 || (card.documents?.length ?? 0) > 0) && <div className="coax-sources">
      {(card.documents?.length ?? 0) > 0 && <span>Документы: {card.documents!.map((doc, index) => <a key={index} href={doc.url} target="_blank" rel="noreferrer" title={doc.url}>{DOC_KINDS[doc.kind] ?? doc.title}</a>)}</span>}
      {card.sources.length > 0 && <span>Источники: {card.sources.map((source, index) => <a key={index} href={source} target="_blank" rel="noreferrer" title={source}>{index + 1}</a>)}</span>}
      {card.changes.length > 0 && <details><summary>Исправлено при проверке: {card.changes.length}</summary><ul>{card.changes.map((change, index) => <li key={index}>{ruDecimals(change)}</li>)}</ul></details>}
    </div>}
  </section>;
}
