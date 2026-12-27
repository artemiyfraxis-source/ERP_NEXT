import { useCallback, useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { urlParam } from "./navigation";
import { cleanCrimpValue } from "./CrimpCell";
import { PageWindow } from "./PageWindow";
import { useUnsavedGuard } from "./EditSection";
import { cellFailure } from "./CustomColumn";
import { DataTable, type DataColumn } from "./DataTable";
import { countLabel } from "./format";
import {
  ApiError, failureText, referencesApi, techcardsApi,
  type ConnectorFamily, type ConnectorSeries, type ConnectorSeriesHousing, type ConnectorSeriesMatch, type ConnectorTerminal,
} from "./api";
import { connectorFace, connectorFaceUnits, connectorPicture, connectorSummary, type ConnectorHousing } from "./connectorArt";
import { connectorModel } from "./connectorModel";
import { connectorTopView } from "./connectorTopView";
import { rfBodySection } from "./rfBodySection";
import "./referenceCards.css";

/* «База данных → Разъёмы» по сериям (владелец, 10.10.2026: «идти по сериям: серия GHR, внутри все доступные разъёмы
   и их модели»). Список серий → серия: все корпуса по каталогу производителя (модель + вид со стороны проводов),
   ответные вилки на плату, совместимые терминалы из «Терминалы» и диапазон провода. «Проверить артикул» открывает
   серию и подсвечивает корпус. */

const comma = (value: number | null | undefined) => (value == null ? "" : String(value).replace(".", ","));
const housingCount = (series: ConnectorSeries) => series.housing_count + (series.bodies?.length ?? 0);

type RfBody = NonNullable<ConnectorSeries["bodies"]>[number];
const bodyGender = (body: RfBody) => body.gender === "male" ? "вилка (штыри)" : body.gender === "female" ? "розетка (гнёзда)" : "";
const bodyDepth = (body: RfBody) => {
  const depth = body.interface.depth;
  if (depth?.min != null && depth.max != null) return `${comma(depth.min)}${depth.min === depth.max ? "" : `…${comma(depth.max)}`} мм`;
  if (depth?.min != null) return `не менее ${comma(depth.min)} мм`;
  if (depth?.max != null) return `не более ${comma(depth.max)} мм`;
  return "";
};
const BODY_COLUMNS: DataColumn<RfBody>[] = [
  { key: "title", title: "Исполнение", value: (body) => body.title, wrap: true, minWidth: 180, maxWidth: 270,
    render: (body) => <b title={body.note}>{body.title}</b> },
  { key: "gender", title: "Вилка / розетка", value: bodyGender },
  { key: "pin", title: "Тип контакта", value: (body) => body.pin_type },
  { key: "shield", title: "Тип экрана", value: (body) => body.shield_type },
  { key: "cables", title: "Кабели", value: (body) => body.cables.join(" / "), wrap: true, maxWidth: 160 },
  { key: "depth", title: "Заглубление", value: bodyDepth, numeric: true,
    render: (body) => <span title={String(body.interface.depth?.src ?? "")}>{bodyDepth(body) || blank}</span> },
  { key: "thread", title: "Резьба", value: (body) => body.interface.thread?.value ?? "",
    render: (body) => body.interface.thread ? <span title={body.interface.thread.src}>{body.interface.thread.value}</span> : blank },
  { key: "hex", title: "Ключ", numeric: true, value: (body) => body.interface.hex?.value ?? "",
    render: (body) => body.interface.hex ? <span title={body.interface.hex.src}>{comma(body.interface.hex.value)} мм</span> : blank },
  { key: "sources", title: "Источник", value: (body) => (body.sources ?? []).map((source) => source.title).join(" · "),
    wrap: true, maxWidth: 220, render: (body) => body.sources?.length ? body.sources.map((source, index) =>
      <span key={source.url}>{index > 0 && " · "}<a href={source.url} target="_blank" rel="noreferrer">{source.title}</a></span>) : blank },
];

function RfSection({ body }: { body: RfBody }) {
  const section = rfBodySection({ ...body, interface: { ...body.interface, ref_plane: body.interface.ref_plane?.value } });
  return section && <div className="conn-housing">
    <b>{body.title}</b>
    <Svg box={{ w: 640, h: section.height, body: section.body }} label={`Разрез: ${body.title}`} />
  </div>;
}

/** Числа контактов коротко: 2–15; 1–16, 20; 8–34, чётные. */
export function countsText(counts: number[]): string {
  if (!counts.length) return "";
  if (counts.length > 2 && counts.every((n, i) => i === 0 || n - counts[i - 1] === 2)) {
    return `${counts[0]}–${counts[counts.length - 1]}, ${counts[0] % 2 ? "нечётные" : "чётные"}`;
  }
  const runs: string[] = [];
  let start = counts[0], prev = counts[0];
  for (const n of [...counts.slice(1), Number.NaN]) {
    if (n === prev + 1) { prev = n; continue; }
    runs.push(start === prev ? String(start) : `${start}–${prev}`);
    start = prev = n;
  }
  return runs.join(", ");
}

export function wireText(wire: ConnectorSeries["wire"]): string {
  if (!wire) return "";
  const parts = [];
  if (wire.awg_thin != null) parts.push(wire.awg_thin === wire.awg_thick ? `AWG ${wire.awg_thin}` : `AWG ${wire.awg_thin}–${wire.awg_thick}`);
  if (wire.mm2_min != null) parts.push(wire.mm2_min === wire.mm2_max ? `${comma(wire.mm2_min)} мм²` : `${comma(wire.mm2_min)}–${comma(wire.mm2_max)} мм²`);
  return parts.join(" · ");
}

function Svg({ box, label }: { box: { w: number; h: number; body: string }; label: string }) {
  return <svg viewBox={`0 0 ${box.w} ${box.h}`} width={box.w} height={box.h} role="img" aria-label={label}
    dangerouslySetInnerHTML={{ __html: box.body }} />;
}

function Face({ housing, width = 250 }: { housing: ConnectorHousing; width?: number }) {
  const round = housing.kind === "round" || housing.kind === "barrel";
  const step = round ? 20 : Math.max(12, Math.min(34, width / connectorFaceUnits(housing)));
  const face = connectorFace(housing, 10, 4, step, null);
  return <Svg box={{ w: face.w + 20, h: face.h + 8, body: face.body }} label="Вид со стороны проводов" />;
}

/** Картинка серии в списке — объёмный корпус у всех серий одного вида (владелец 16.10: «мешанина вида нужна
 *  однообразность»): модель по чертежу серии, а без неё — объёмная картинка серии по её раскладке. */
function Thumb({ housing }: { housing: ConnectorHousing }) {
  const model = connectorModel(housing, 92, 56) || connectorPicture(housing, 92, 56);
  return <Svg box={model} label={`Модель ${housing.title ?? ""}`} />;
}

// From this many contact widths on, a housing card gets a wider column so the face numbers stay readable.
const WIDE_UNITS = 9;

function HousingCard({ item, hit, wide = false }: { item: ConnectorSeriesHousing; hit: boolean; wide?: boolean }) {
  const hs = item.housing;
  // Два вида (владелец 16.10: «зачем мне три вида»): корпус, развёрнутый видом сверху, и торец с нумерацией контактов.
  const top = connectorTopView(hs, wide ? 240 : 170, 120);
  return <div className={hit ? "conn-housing conn-hit" : "conn-housing"} id={`conn-${item.article}`}>
    <div className="conn-housing-head">
      <b>{item.article}</b><span>{item.n} конт.</span>
      {hs.mate && <span title={hs.mate.src}>{hs.mate.contacts === "pin" ? "штыри" : "гнёзда"}</span>}
      {hs.conf !== "high" && <small className="conn-warn" title={hs.note || undefined}>нумерация не сверена</small>}
    </div>
    <div className="conn-housing-views">
      {top && <div className="conn-housing-top"><Svg box={top} label={`Вид сверху ${item.article}`} /></div>}
      <div className="conn-face"><Face housing={hs} width={wide ? 400 : 250} /></div>
    </div>
    {item.headers.length > 0 && <small className="conn-headers">
      {item.headers.map((header) => <span key={header.article} title={header.title}>{header.article}<i> — {header.title.replace("Вилка на плату", "").replace(/^,?\s*/, "")}</i></span>)}
    </small>}
  </div>;
}

const contactGender = (text: string) => (/^(female|гнезд)/i.test(text) ? "Female" : /^(male|штыр)/i.test(text) ? "Male" : "");

const range = (from: string, to: string) => (from && to && from !== to ? `${from}–${to}` : from || to);
const splitRange = (text: string): [string, string] => {
  const parts = text.split(/\s*[–—-]\s*/).map((part) => part.trim()).filter(Boolean);
  return parts.length > 1 ? [parts[0], parts[parts.length - 1]] : [parts[0] ?? "", parts[0] ?? ""];
};
const GENDERS = [{ value: "Female", label: "гнездо", aliases: ["Female", "гнездо"] }, { value: "Male", label: "штырь", aliases: ["Male", "штырь"] }];

/** A row of the terminals table is one section (AWG) of one contact: the values that belong to the whole contact
    (article, series, strip, applicator…) are shown once, on its first row. A crimp text that cannot be split into
    sections without a guess stays ONE row with the stored text (`plain`). Display only — nothing is ever written from it. */
export interface TerminalRow { t: ConnectorTerminal; awg: string; first: boolean; key: string; plain: boolean }

const STRICT_SECTION = /^(\d+(?:–\d+)?) AWG:\s*(\S.*)$/;
/** «26 AWG: 0,62; 28 AWG: 0,70» (or a lone value without a label) → section → value; null when the text is ambiguous:
    label after the value, «AWG 32:», lowercase «awg», a duplicated label, a bare value next to labelled ones. */
export function strictSections(text: string | undefined): Map<string, string> | null {
  const parts: string[] = [];
  let depth = 0;
  let current = "";
  for (const char of text ?? "") {
    if (char === "(") depth += 1;
    if (char === ")") depth = Math.max(0, depth - 1);
    if (depth === 0 && (char === ";" || char === "\n")) { parts.push(current); current = ""; } else current += char;
  }
  parts.push(current);
  const items = parts.map((item) => item.trim()).filter((item) => item && item !== "—");
  const out = new Map<string, string>();
  for (const item of items) {
    const match = STRICT_SECTION.exec(item);
    const key = match ? `${match[1]} AWG` : "";
    // a bare value is accepted only alone and only if it carries no label of its own («AWG 32: 0,38», «26 awg: …»)
    if (out.has(key) || (!match && (items.length > 1 || /awg|:/i.test(item)))) return null;
    out.set(key, (match ? match[2] : item).trim());
  }
  return out;
}

/** The three crimp texts as the record STORES them (what the editor opens on); the displayed ones only as a fallback. */
export const crimpSource = (t: ConnectorTerminal) => ({
  conductor: t.raw?.terCrimpHeight ?? t.crimp_height ?? "",
  insulation: t.raw?.terInsCrimpHeight ?? t.ins_crimp_height ?? "",
  pull: t.raw?.terPullForceMax ? t.pull_force ?? "" : t.raw?.terPullForceMin ?? t.pull_force ?? "",
});

export function terminalRows(terminals: ConnectorTerminal[]): TerminalRow[] {
  return terminals.flatMap((t): TerminalRow[] => {
    const source = crimpSource(t);
    const maps = [strictSections(source.conductor), strictSections(source.insulation), strictSections(source.pull)];
    // «22 AWG: 1,10 (2 провода)» — не высота одного провода 22 AWG: по таким ячейкам строк по сечениям нет.
    if (t.crimp_gap || maps.some((map) => map === null)) return [{ t, awg: "", first: true, key: `${t.article}|`, plain: true }];
    const keys: string[] = [];
    for (const map of maps) for (const key of map!.keys()) if (key && !keys.includes(key)) keys.push(key);
    return (keys.length ? keys : [""]).map((awg, index) => ({ t, awg, first: index === 0, key: `${t.article}|${awg}`, plain: false }));
  });
}
/** The crimp value of one section; a lone value without a section belongs to the only row. */
function crimpOf(row: TerminalRow, part: keyof ReturnType<typeof crimpSource>): string {
  const text = crimpSource(row.t)[part];
  if (row.plain) return text.trim();
  const map = strictSections(text);
  return (map?.get(row.awg) ?? (row.awg ? map?.get("") : undefined) ?? "").trim();
}

/** «Править обжим»: the whole STORED text of each crimp field, exactly as stored; saved back as `{field, old, value}`,
    one field at a time, only those the user changed. Nothing here is built from the displayed (normalised) text. */
const CRIMP_FIELDS = [
  { field: "terCrimpHeight", part: "conductor", title: "Обжим по жиле, мм" },
  { field: "terInsCrimpHeight", part: "insulation", title: "Обжим по изоляции, мм" },
  { field: "terPullForceMin", part: "pull", title: "Отрыв, Н" },
] as const;
function CrimpTextWindow({ t, close, save }: { t: ConnectorTerminal; close: () => void; save: (edits: Array<{ field: string; old: string; value: string }>) => Promise<void> }) {
  const stored: Record<string, string> = { terCrimpHeight: t.raw?.terCrimpHeight ?? "", terInsCrimpHeight: t.raw?.terInsCrimpHeight ?? "", terPullForceMin: t.raw?.terPullForceMin ?? "" };
  const [values, setValues] = useState(stored);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const edits = CRIMP_FIELDS.filter(({ field }) => values[field] !== stored[field]).map(({ field }) => ({ field, old: stored[field], value: values[field] }));
  // REF-W04: Esc and «Отмена» ask before the typed text is dropped; leaving the page asks too.
  const dirty = edits.length > 0 && !busy;
  useUnsavedGuard(dirty, `Обжим ${t.article}`, `crimp:${t.article}`);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!edits.length || busy) return;
    setBusy(true); setError("");
    try { await save(edits); close(); } catch (reason) {
      setError(reason instanceof ApiError && reason.status === 409 ? "Запись уже поменяли — закройте окно и откройте его заново." : failureText(reason, "Запись не сохранена"));
      setBusy(false);
    }
  }
  return <PageWindow label={`Обжим ${t.article}`} size="m" dirty={dirty} close={() => { if (!busy) close(); }}>
    <form className="panel conn-crimp-edit" onSubmit={(event) => void submit(event)}>
      <h2>Обжим · {t.article}</h2>
      <p className="muted">Текст ровно так, как он хранится в записи: по сечениям «26 AWG: 0,62; 28 AWG: 0,70».</p>
      {error && <div className="error-banner" role="alert">{error}</div>}
      {CRIMP_FIELDS.map(({ field, title }) => <label key={field}><small>{title}</small>
        <textarea rows={3} aria-label={title} value={values[field]} spellCheck={false} onChange={(event) => setValues({ ...values, [field]: event.target.value })} /></label>)}
      {t.raw?.terPullForceMax && <p className="muted">Верхняя граница отрыва «{t.raw.terPullForceMax}» хранится отдельно и здесь не меняется.</p>}
      <div className="form-actions"><button type="submit" className="primary" disabled={busy || !edits.length}>{busy ? "Сохраняем…" : "Сохранить"}</button>
        <button type="button" className="secondary" data-window-close="" disabled={busy} onClick={close}>Отмена</button></div>
    </form>
  </PageWindow>;
}

/** Правка ячейки терминала в карточке серии — путь «Базы данных»: одна правка записи БД.ТЕР со старым значением, после
    записи карточка перечитывается. Без права на правку колонки только для чтения. Обжим правится целиком текстом
    («Править обжим» на первой строке контакта), не по сечениям. */
function terminalColumns(rows: TerminalRow[], save?: (t: ConnectorTerminal, edits: Array<{ field: string; value: string }>) => Promise<void>,
  editCrimp?: (t: ConnectorTerminal) => void): DataColumn<TerminalRow>[] {
  const raw = (t: ConnectorTerminal, field: string, shown: string) => t.raw?.[field] ?? shown;
  const cell = (fields: (r: TerminalRow, text: string) => Array<{ field: string; value: string }>, value: (r: TerminalRow) => string,
    extra: Partial<NonNullable<DataColumn<TerminalRow>["edit"]>> = {}) => save
    ? { enabled: (r: TerminalRow) => Boolean(r.t.id) && r.first, value, save: (r: TerminalRow, text: string) => save(r.t, fields(r, text.trim())), ...extra }
    : undefined;
  const once = (show: (r: TerminalRow) => ReactNode) => (r: TerminalRow) => r.first ? show(r) : null;
  const crimp = (key: string, title: string, part: keyof ReturnType<typeof crimpSource>): DataColumn<TerminalRow> => ({
    key, title, value: (r) => crimpOf(r, part), ...(rows.some((r) => r.plain) ? { wrap: true, maxWidth: 120 } : { numeric: true }),
    render: (r) => {
      const text = crimpOf(r, part);
      // Рядом названа причина — ячейка целиком, запись на строку (и на телефоне): слова, о которых причина, не обрезаются.
      if (text && r.t.crimp_gap) return <span className="conn-crimp-plain is-whole">{text.split("\n").map((line, place) => <span key={place}>{line.replace(/ ± /g, "\u00a0±\u00a0")}</span>)}</span>;
      if (r.plain) return text ? <span className="conn-crimp-plain" title={text}>{text}</span> : blank;
      const shown = text ? cleanCrimpValue(text) : "";
      return shown ? <span title={text}>{shown}</span> : blank;
    },
  });
  const columns: DataColumn<TerminalRow>[] = [
    { key: "article", title: "Артикул контакта", value: (r) => r.t.article, render: once((r) => <b>{r.t.article}</b>) },
    { key: "kind", title: "Контакт", value: (r) => r.t.kind, render: once((r) => r.t.kind),
      edit: cell((r, text) => [{ field: "terType", value: text }, ...("terGender" in (r.t.raw ?? {}) ? [{ field: "terGender", value: contactGender(text) }] : [])],
        (r) => r.t.raw?.terType ?? "", { options: (r) => {
          const own = r.t.raw?.terType ?? "";
          return own && !GENDERS.some((g) => g.value === own) ? [{ value: own, label: r.t.kind }, ...GENDERS] : GENDERS;
        } }) },
    // Подписи — как у этих полей в «Терминалы» и в окне записи: одно поле — одно имя (REF-W21).
    { key: "product", title: "Наименование", hint: "Серия разъёма, как в «Терминалы»", wrap: true, maxWidth: 90, value: (r) => r.t.product, render: once((r) => r.t.product) },
    { key: "series", title: "Серия", hint: "Серии корпусов, к которым идёт контакт", wrap: true, maxWidth: 90, value: (r) => r.t.series, render: once((r) => r.t.series) },
    { key: "wire", title: "Провод, AWG", value: (r) => range(r.t.awg_from, r.t.awg_to), render: once((r) => range(r.t.awg_from, r.t.awg_to)),
      edit: cell((_r, text) => { const [from, to] = splitRange(text); return [{ field: "awgFrom", value: from }, { field: "awgTo", value: to }]; },
        (r) => range(raw(r.t, "awgFrom", r.t.awg_from), raw(r.t, "awgTo", r.t.awg_to))) },
    { key: "mm2", title: "Сечение, мм²", value: (r) => range(r.t.mm2_from, r.t.mm2_to), render: once((r) => range(r.t.mm2_from, r.t.mm2_to)),
      edit: cell((_r, text) => { const [from, to] = splitRange(text); return [{ field: "mm2From", value: from }, { field: "mm2To", value: to }]; },
        (r) => range(raw(r.t, "mm2From", r.t.mm2_from), raw(r.t, "mm2To", r.t.mm2_to))) },
    { key: "strip", title: "Зачистка, мм", value: (r) => r.t.strip, numeric: true, render: once((r) => r.t.strip), edit: cell((_r, text) => [{ field: "terStrip", value: text }], (r) => raw(r.t, "terStrip", r.t.strip)) },
    { key: "awg", title: "AWG", ...(rows.some((r) => r.plain) ? { wrap: true, maxWidth: rows.some((r) => r.t.crimp_gap) ? 170 : 80 } : {}), value: (r) => r.plain ? r.t.crimp_gap ?? "не разобрано по сечениям" : r.awg.replace(/\s*AWG$/, ""),
      render: (r) => r.plain ? <small className="muted" title={r.t.crimp_gap ? undefined : "Текст обжима нельзя однозначно разделить по сечениям — показан как записан"}>{r.t.crimp_gap ?? "не разобрано по сечениям"}</small>
        : r.awg ? r.awg.replace(/\s*AWG$/, "") : blank },
    crimp("conductor", "Обжим по жиле, мм", "conductor"),
    crimp("insulation", "Обжим по изоляции, мм", "insulation"),
    crimp("pull", "Отрыв, Н", "pull"),
    { key: "applicator", title: "Аппликатор", value: (r) => r.t.applicator, render: once((r) => r.t.applicator), edit: cell((_r, text) => [{ field: "terApplicator", value: text }], (r) => raw(r.t, "terApplicator", r.t.applicator)) },
  ];
  if (editCrimp) columns.splice(1, 0, { key: "crimpEdit", title: "Правка", width: 84, value: () => "", render: once((r) => r.t.id
    ? <button type="button" className="secondary small" aria-label={`Править обжим ${r.t.article}`} onClick={(event) => { event.stopPropagation(); editCrimp(r.t); }}>Править</button> : null) });
  // A column empty in every row is not shown by default («Колонки» brings it back).
  return columns.map((column) => column.key === "crimpEdit" || rows.some((r) => String(column.value(r) ?? "").trim() !== "") ? column : { ...column, hidden: true });
}

type CatalogRow = ConnectorSeries["catalog"][number];
const CATALOG_COLUMNS: DataColumn<CatalogRow>[] = [
  { key: "article", title: "Артикул", value: (c) => c.article, render: (c) => <b>{c.article}</b> },
  { key: "kind", title: "Тип", value: (c) => c.kind },
  { key: "wire", title: "Кабель", value: (c) => c.wire },
  { key: "maker", title: "Производитель", value: (c) => c.maker },
];

function SeriesView({ series, match, onBack, canEdit, onSaved }: {
  series: ConnectorSeries; match: ConnectorSeriesMatch | null; onBack: () => void; canEdit: boolean; onSaved: () => Promise<void>;
}) {
  const rows = useMemo(() => terminalRows(series.terminals), [series.terminals]);
  const [crimpOf, setCrimpOf] = useState<ConnectorTerminal | null>(null);
  const write = useCallback(async (t: ConnectorTerminal, edits: Array<{ field: string; old: string; value: string }>) => {
    await referencesApi.editRecord(t.id ?? "", edits);
    await onSaved();
  }, [onSaved]);
  const columns = useMemo(() => terminalColumns(rows, canEdit ? async (t, edits) => {
    const raw = t.raw ?? {};
    try {
      await write(t, edits.filter((edit) => edit.value !== (raw[edit.field] ?? "")).map((edit) => ({ field: edit.field, old: raw[edit.field] ?? "", value: edit.value })));
    } catch (reason) { throw cellFailure(reason); }
  } : undefined, canEdit ? setCrimpOf : undefined), [rows, canEdit, write]);
  const hit = match?.series === series.id ? match.article : null;
  const range = countsText(series.counts);
  // Вилка и розетка серии различаются контактами (штыри / гнёзда) — легенда рисунка, только где сторона пары известна.
  const mated = series.variants.some((variant) => variant.housings.some((item) => item.housing.mate));
  useEffect(() => {
    if (hit) document.getElementById(`conn-${hit}`)?.scrollIntoView?.({ block: "center" });
  }, [hit]);
  return <div className="conn-series-view">
    <div className="conn-series-head">
      <button type="button" className="secondary small" onClick={onBack}>← Все серии</button>
      <h2>{series.title}</h2>
      <span className="muted">{[series.category, series.maker, series.pitch ? `шаг ${comma(series.pitch)} мм` : "", range ? `${range} конт.` : "", housingCount(series) ? `${housingCount(series)} корп.` : ""].filter(Boolean).join(" · ")}</span>
      {!series.sources?.length && series.datasheet && <a href={series.datasheet} target="_blank" rel="noreferrer">Чертёж производителя (PDF)</a>}
    </div>
    {series.sources && series.sources.length > 0 && <div className="conn-sources">
      <span className="muted">{series.bodies?.length ? "Документы серии:" : series.sources.length > 1 ? "Документы производителя:" : "Документ производителя:"}</span>
      {series.sources.map((source) => <a key={source.url} href={source.url} target="_blank" rel="noreferrer">{source.title}</a>)}
    </div>}
    <div className="conn-facts">
      {series.bodies?.length
        ? <span className={`order-chip ${seriesState(series).tone}`}>{seriesState(series).text}</span>
        : series.housing_count === 0
        ? <span className="order-chip tone-warn" title="Каталога корпусов серии в ERP нет — показаны только данные из баз «Терминалы» и «Коакс»">корпуса не добавлены</span>
        : <>
          {series.checked
            ? <span className="order-chip tone-ok">{series.checked_on_part ? "нумерация сверена по детали" : "нумерация сверена с чертежом"}</span>
            : <span className="order-chip tone-warn">нумерация не сверена с чертежом</span>}
          {series.range_checked
            ? <span className="order-chip tone-neutral">ряд корпусов по каталогу {series.range_src.replace(", Housing", "")}</span>
            : <span className="order-chip tone-warn" title="Каталога серии в ERP нет — показаны корпуса, которые ERP уже знает">диапазон не сверен</span>}
        </>}
      {series.wire && <span className="order-chip tone-info">провод {wireText(series.wire)}</span>}
      {series.housing_count > 0
        ? <span className="muted">вид со стороны проводов, контакт 1 — красная метка{mated ? ", штырь — металл, гнездо — окно с кольцом" : ""}{series.note ? ` · ${series.note}` : ""}</span>
        : series.note && <span className="muted">{series.note}</span>}
    </div>
    {Boolean(series.bodies?.length) && <section className="conn-variant">
      <h3>Корпуса <span className="muted">{series.bodies!.length}</span></h3>
      <DataTable renderAll label={`Корпуса ${series.title}`} rows={series.bodies!} columns={BODY_COLUMNS} rowKey={(body) => body.id}
        storageKey="db:conn-rf-bodies" exportName={`Корпуса ${series.title}`} hideSearch compactBelow={30} />
      {series.bodies!.map((body) => <RfSection key={body.id} body={body} />)}
    </section>}
    {match?.series === series.id && !match.article && <div className="warning-inline">
      Такого корпуса нет в {series.range_checked ? "каталоге серии" : "известных ERP"} — ниже он нарисован по правилу серии.
      <div className="conn-grid"><HousingCard item={{ article: match.housing.art || "", n: match.housing.n || 0, housing: match.housing, headers: [] }} hit /></div>
    </div>}
    {series.variants.map((variant) => <section key={`${variant.family}-${variant.title}`} className="conn-variant">
      {series.variants.length > 1 && <h3>{variant.title} <span className="muted">{countsText(variant.housings.map((h) => h.n))} конт.</span></h3>}
      {[false, true].map((wide) => {
        const items = variant.housings.filter((item) => (connectorFaceUnits(item.housing) >= WIDE_UNITS) === wide);
        return items.length > 0 && <div key={String(wide)} className={wide ? "conn-grid conn-grid-wide" : "conn-grid"}>
          {items.map((item) => <HousingCard key={item.article} item={item} hit={item.article === hit} wide={wide} />)}</div>;
      })}
    </section>)}
    {series.catalog.length > 0 && <section className="conn-variant">
      <h3>Артикулы <span className="muted">{series.catalog.length} · из вкладки «Коакс»</span></h3>
      <DataTable renderAll label={`Артикулы ${series.title}`} rows={series.catalog} columns={CATALOG_COLUMNS} rowKey={(c) => c.article}
        storageKey="db:conn-catalog" exportName={`Коакс ${series.title}`} hideSearch compactBelow={30} />
    </section>}
    {(series.terminals.length > 0 || series.catalog.length === 0) && <section className="conn-variant">
      <h3>Терминалы <span className="muted">{series.terminals.length ? `${series.terminals.length} · из вкладки «Терминалы»` : ""}</span></h3>
      <DataTable renderAll label={`Терминалы ${series.title}`} rows={rows} columns={columns} rowKey={(r) => r.key} rowClassName={(r) => r.first ? "conn-term-first" : "conn-term-more"}
        storageKey="db:conn-terminals" exportName={`Терминалы ${series.title}`} hideSearch compactBelow={30}
        emptyText="В «Терминалы» нет контактов этой серии." />
      {crimpOf && <CrimpTextWindow key={crimpOf.id} t={crimpOf} close={() => setCrimpOf(null)} save={(edits) => write(crimpOf, edits)} />}
    </section>}
  </div>;
}

/** Состояние серии одной строкой: чего в ней не хватает, иначе — по чьему каталогу ряд корпусов. */
export function seriesState(series: ConnectorSeries): { text: string; tone: string } {
  if (series.bodies?.length) return { text: series.standard?.[0]?.doc ? `по ${series.standard[0].doc}` : "корпуса добавлены", tone: "tone-neutral" };
  if (series.housing_count === 0) return { text: "корпуса не добавлены", tone: "tone-warn" };
  if (!series.checked) return { text: "нумерация не сверена", tone: "conn-warn" };
  if (!series.range_checked) return { text: "диапазон не сверен", tone: "tone-warn" };
  return { text: `по каталогу ${series.maker}`, tone: "muted" };
}

const blank = <span className="cell-empty">—</span>;
// «База данных → Разъёмы» таблицей в блоках по типу (владелец 25.10.2026: «визуал БД один»): строка — серия, щелчок
// открывает её корпуса, вилки и терминалы. Картинка серии — маленькая модель у названия (однообразно у всех, 16.10).
const SERIES_COLUMNS: DataColumn<ConnectorSeries>[] = [
  { key: "title", title: "Серия", value: (item) => item.title,
    render: (item) => <span className="conn-row-title"><span className="conn-row-pic" aria-hidden="true">{item.sample && <Thumb housing={item.sample.housing} />}</span><strong>{item.title}</strong></span> },
  { key: "maker", title: "Производитель", value: (item) => item.maker },
  { key: "pitch", title: "Шаг, мм", numeric: true, value: (item) => item.pitch ?? "", render: (item) => item.pitch == null ? blank : comma(item.pitch) },
  // Без переноса: в узком окне длинный ряд режется «…», целиком — подсказкой (колонка с переносом резала его краем).
  { key: "counts", title: "Контактов", value: (item) => countsText(item.counts),
    render: (item) => item.counts.length ? <span title={countsText(item.counts)}>{countsText(item.counts)}</span> : blank },
  { key: "housings", title: "Корпусов", numeric: true, value: (item) => housingCount(item) || "", render: (item) => housingCount(item) || blank },
  { key: "terminals", title: "Терминалов", numeric: true, value: (item) => item.terminals.length || "", render: (item) => item.terminals.length || blank },
  { key: "catalog", title: "Артикулов", numeric: true, hidden: true, value: (item) => item.catalog.length || "", render: (item) => item.catalog.length || blank },
  { key: "wire", title: "Провод", value: (item) => item.wire ? wireText(item.wire) : "", render: (item) => item.wire ? wireText(item.wire) : blank },
  { key: "state", title: "Состояние", value: (item) => seriesState(item).text,
    render: (item) => { const state = seriesState(item); return <span className={state.tone}>{state.text}</span>; } },
];
// Быстрые отборы — чего не хватает серии (как «Без Ø» у кабелей); чип без строк не показывается.
const SERIES_PRESETS = [
  { label: "Корпуса не добавлены", test: (item: ConnectorSeries) => housingCount(item) === 0 },
  { label: "Нумерация не сверена", test: (item: ConnectorSeries) => item.housing_count > 0 && !item.checked },
  { label: "Диапазон не сверен", test: (item: ConnectorSeries) => item.housing_count > 0 && item.checked && !item.range_checked },
];
// Серия, производитель, артикулы корпусов, терминалов и каталога — по правилам поиска баз (searchText.ts): «ghr 04»,
// «GHR-04V-S» и «ghr04vs» находят одну серию.
const seriesSearch = (item: ConnectorSeries) => [
  ...item.variants.flatMap((variant) => variant.housings.map((h) => h.article)),
  ...item.terminals.map((t) => t.article),
  ...item.catalog.map((c) => c.article),
  ...(item.contacts ?? []).map((c) => c.article),
];

export function ConnectorGallery({ canEdit = false }: { canEdit?: boolean }) {
  const [series, setSeries] = useState<ConnectorSeries[] | null>(() => techcardsApi.peekConnectorSeries()?.series ?? null);
  const [error, setError] = useState("");
  const [openId, setOpenIdState] = useState<string | null>(() => urlParam("series") || null);
  // The opened series stays in the address (`?series=`, replaceState like `?equipment=`): reload reopens it, Back leaves the tab.
  const setOpenId = useCallback((id: string | null) => {
    setOpenIdState(id);
    try {
      const url = new URL(window.location.href);
      if (id) url.searchParams.set("series", id); else url.searchParams.delete("series");
      window.history.replaceState(window.history.state, "", url);
    } catch { /* address is not writable */ }
  }, []);
  const [match, setMatch] = useState<ConnectorSeriesMatch | null>(null);
  const [unknown, setUnknown] = useState<{ article: string; housing: ConnectorFamily["housing"] | null } | null>(null);

  const reload = useCallback(() => techcardsApi.connectorSeries().then((result) => setSeries(result.series))
    .catch((reason) => { setSeries((current) => current ?? []); setError(failureText(reason, "База разъёмов не загрузилась")); }), []);
  useEffect(() => { void reload(); }, [reload]);

  async function check(query: string) {
    const value = query.trim();
    setUnknown(null);
    if (!value) { setMatch(null); return; }
    try {
      const found = (await techcardsApi.connectorSeries(value)).match;
      setMatch(found);
      if (found?.series) setOpenId(found.series);
      else setUnknown({ article: value, housing: found?.housing ?? null });
    } catch (reason) { setError(failureText(reason, "Артикул не проверен")); }
  }

  if (series === null) return <div className="empty">Загрузка…</div>;
  const open = series.find((item) => item.id === openId) ?? null;
  // A housing listed in two series (Mini-Fit Plus contacts go into Mini-Fit Jr. housings) is counted once.
  const housings = new Set(series.flatMap((item) => item.variants.flatMap((variant) => variant.housings.map((h) => h.article)))).size
    + series.reduce((total, item) => total + (item.bodies?.length ?? 0), 0);
  return <div className="conn-base">
    {error && <div className="error-banner" role="alert">{error}</div>}
    {unknown && (unknown.housing
      ? <div className="warning-inline">«{unknown.article}» — {connectorSummary(unknown.housing)}: серия без списка корпусов, рисунок по правилу семейства.
        <div className="conn-grid"><HousingCard item={{ article: unknown.article, n: unknown.housing.n || 0, housing: unknown.housing, headers: [] }} hit /></div></div>
      : <div className="warning-inline">«{unknown.article}» — серия не распознана: на схеме будет только название.</div>)}
    {open && <SeriesView series={open} match={match} canEdit={canEdit} onSaved={reload} onBack={() => { setOpenId(null); setMatch(null); }} />}
    {/* The list stays mounted under an opened series: its search and scroll are there on «← Все серии». */}
    <div hidden={Boolean(open)}>
      <DataTable
        label="Разъёмы"
        rows={series}
        columns={SERIES_COLUMNS}
        rowKey={(item) => item.id}
        rowLabel={(item) => item.title}
        // Блок — тип разъёмов в порядке сервера (провод — плата, провод — провод…), внутри — производитель, шаг.
        groupBy={(item) => item.category}
        blocks
        storageKey="db:connectors:2510"
        exportName="Разъёмы"
        presets={SERIES_PRESETS.filter((preset) => series.some(preset.test))}
        searchText={seriesSearch}
        searchLabel="Серия или артикул корпуса"
        // Короткая: на 1366 рядом с кнопкой и отборами длинная подсказка обрывалась на «артикул к» (REF-W23).
        searchPlaceholder="Серия или артикул"
        onSearch={(query) => void check(query)}
        searchButton="Проверить артикул"
        onRowClick={(item) => { setOpenId(item.id); setMatch(null); setUnknown(null); }}
        rowTitle={(item) => `Открыть серию ${item.title}`}
        emptyText="Серий не найдено — «Проверить артикул» покажет, как ERP нарисует корпус."
        emptyHint="«Проверить артикул» покажет, как ERP нарисует корпус."
        frame
        sortHint="тип, затем производитель и шаг"
        footNote={`${countLabel(series.length, ["серия", "серии", "серий"])} · ${countLabel(housings, ["корпус", "корпуса", "корпусов"])}`}
      />
    </div>
  </div>;
}
