import { GRN_CATEGORIES, type GrnCategory } from "./grn";
import { PrintOutcome, type PrintResult } from "./LabelPrint";
import "./grn.css";
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import "./labelDesigner.css";
import { api, ApiError, failureText, isAborted } from "./api";
import { formatMoment } from "./format";
import { PageWindow } from "./PageWindow";
import {
  clamp, decimal, Icon, mm1, NumField, Ruler, SamplePicker, Seg, Switch, type IconName, type Sample, type SamplesAnswer,
} from "./labelDesignerParts";

/* «Шаблоны этикеток» (owner 23.10.2026: «переработать шаблон печати, желательно сделать конструктор»; renders approved
   04.12.2026, docs/design/label-editor-2026-12-04): every kind of label in one window — the templates on the left with
   the elements of the open one, the label on a millimetre canvas over the server's preview (exactly the printer's dots)
   in the middle, the properties of the element or of the whole template on the right, the save bar at the bottom. */

export type LabelKind = "lot" | "intake" | "instrument";
export type LabelFormat = "58x30" | "58x40" | "100x50";
export const LABEL_FORMATS: LabelFormat[] = ["58x30", "58x40", "100x50"];
export type ElementKind = "field" | "text" | "qr" | "code128" | "line" | "box" | "logo" | "stamp";
export type TemplateElement = {
  id: string; kind: ElementKind; field?: string; text?: string; caption?: string | null; caption_mm?: number; sub?: string; ring?: string;
  x_mm: number; y_mm: number; w_mm: number; h_mm: number;
  font_mm: number; bold: boolean; align: "left" | "center" | "right"; max_lines: number; fit: "shrink" | "ellipsis"; mono: boolean;
  invert?: boolean; hidden?: boolean; quiet_modules?: number;
};
export type LabelTemplate = { elements: TemplateElement[] };
export type TemplateVersion = number | string | null;
export type FormMetadata = { form_id: string; form_revision: string; form_effective_date: string };
export type TemplateScope = { category?: GrnCategory | ""; printer_name?: string };
export type FormatTemplate = {
  form?: FormMetadata | null; template: LabelTemplate; is_default: boolean; version: TemplateVersion;
  updated_at?: string | null; updated_by?: string | null; builtin?: LabelTemplate;
};
export type LabelField = { key: string; label: string };
export type TemplatesAnswer = { kind: LabelKind; fields: LabelField[]; formats: Record<LabelFormat, FormatTemplate>; current_format: LabelFormat };
type GrnTemplates = { categories: { category: string; current_format: LabelFormat; formats: Record<LabelFormat, { is_default: boolean }> }[] };
export type LabelSettings = { printer_name: string; dpi: number; width_mm: number; height_mm: number };

const query = (kind: LabelKind, scope: TemplateScope, extra: Record<string, string> = {}) => {
  const params = new URLSearchParams();
  if (scope.category && kind !== "instrument") params.set("category", scope.category);
  if (scope.printer_name && scope.category && kind !== "instrument") params.set("printer_name", scope.printer_name);
  for (const [key, value] of Object.entries(extra)) params.set(key, value);
  return params.size ? `?${params}` : "";
};
const path = (kind: LabelKind, format?: LabelFormat, scope: TemplateScope = {}, action = "", extra: Record<string, string> = {}) =>
  `/api/stock/labels/templates/${kind}${format ? `/${format}` : ""}${action}${query(kind, scope, extra)}`;
export const templatesApi = {
  load: (kind: LabelKind, scope: TemplateScope = {}) => api<TemplatesAnswer>(path(kind, undefined, scope)),
  save: (kind: LabelKind, format: LabelFormat, template: LabelTemplate, version: TemplateVersion, scope: TemplateScope = {}, form?: FormMetadata | null) =>
    api<FormatTemplate>(path(kind, format, scope), { method: "PUT", body: JSON.stringify({ template, version, ...(form !== undefined ? { form } : {}) }) }),
  reset: (kind: LabelKind, format: LabelFormat, scope: TemplateScope = {}, version?: TemplateVersion) =>
    api<FormatTemplate>(path(kind, format, scope, "", scope.category && version != null ? { version: String(version) } : {}), { method: "DELETE" }),
  preview: (kind: LabelKind, format: LabelFormat, template: LabelTemplate, signal: AbortSignal, scope: TemplateScope = {}, form?: FormMetadata | null, sample = "") =>
    api<Blob>(path(kind, format, scope, "/preview"), { method: "POST", body: JSON.stringify({ template, sample: sample || null, ...(form !== undefined ? { form } : {}) }), safe: true, blob: true, signal }),
  test: (kind: LabelKind, format: LabelFormat, scope: TemplateScope, draft: LabelTemplate | null, sample = "") =>
    api<PrintResult>(path(kind, format, scope, "/test"), { method: "POST", body: JSON.stringify({ copies: 1, ...(draft ? { template: draft } : {}), ...(sample ? { sample } : {}) }) }),
  samples: (kind: LabelKind, scope: TemplateScope = {}) => api<SamplesAnswer>(`/api/stock/labels/templates/${kind}/samples${query(kind, { category: scope.category })}`),
  thumbnail: (kind: LabelKind, format: LabelFormat, scope: TemplateScope = {}) => path(kind, format, scope, "/sample.png"),
  grn: (printer: string) => api<GrnTemplates>(`/api/stock/labels/grn-templates${printer ? `?printer_name=${encodeURIComponent(printer)}` : ""}`),
  settings: () => api<{ settings: LabelSettings }>("/api/stock/labels/settings"),
};

export const PREVIEW_DELAY_MS = 500;
/** px per mm when the canvas can't be measured (tests, a hidden tab). */
export const FALLBACK_SCALE = 8;
const SCREEN = 96 / 25.4; // px per mm at 100 %: the label in its natural size on a 96 dpi monitor
const ZOOMS = [100, 150, 200, 250, 300, 400, 500];
const HISTORY = 100;
// A line of text takes 1.676 × the capitals' height plus whole-dot rounding (backend labels/defaults.py `_height`).
const CAP_TO_PITCH = 1.676;
const SLACK_PER_LINE = 0.25;
/** The box height (mm) that holds `lines` lines of capitals `font_mm` high. */
export function textBoxHeight(font_mm: number, lines: number): number {
  return Math.ceil((lines * (CAP_TO_PITCH * font_mm + SLACK_PER_LINE) + 0.05) * 10 - 1e-6) / 10;
}
function linesHeld(font_mm: number, h_mm: number): number {
  return Math.max(0, Math.floor((h_mm - 0.05 + 1e-6) / (CAP_TO_PITCH * font_mm + SLACK_PER_LINE)));
}
const STALE = "Шаблон изменили — обновите";

export const formatSize = (format: LabelFormat): [number, number] => {
  const [width, height] = format.split("x").map(Number);
  return [width, height];
};
export const formatText = (format: LabelFormat) => format.replace("x", " × ");
export const snap = (value: number, step = 0.5) => Math.round(value / step) * step;

// --- What the templates are -----------------------------------------------------------------------------------------

export type Target = { kind: LabelKind; category: GrnCategory | "" };
const targetKey = (target: Target) => `${target.kind}|${target.category}`;
const KIND_NUMBER: Record<LabelKind, string> = { lot: "ГРН", intake: "ГРН", instrument: "Инв. номер" };
/** The template's title: its category, the ГП label or the СИ label. */
export function targetTitle(target: Target) {
  if (target.kind === "instrument") return "СИ и принадлежности";
  if (target.kind === "intake") return target.category ? `Этикетка ГП (${target.category})` : "Этикетка ГП (старые акты)";
  const category = GRN_CATEGORIES.find(([code]) => code === target.category);
  return category ? `${category[1]} (${category[0]})` : "Без категории (старые ГРН)";
}
const shortTitle = (target: Target) => target.kind === "instrument" ? "СИ" : target.kind === "intake" ? `ГП ${target.category || "старые"}` : target.category || "Без категории";

const KIND_NAMES: Record<ElementKind | "table", string> = {
  field: "Поле данных", text: "Текст", qr: "QR-код", code128: "Штрихкод Code128", line: "Линия", box: "Рамка", logo: "Логотип", stamp: "Печать", table: "Таблица",
};
const ICONS: Record<ElementKind | "table", IconName> = { field: "field", text: "text", qr: "qr", code128: "code128", line: "line", box: "box", logo: "logo", stamp: "stamp", table: "table" };

/** The band grid of an СИ label is many small elements on the server: the designer handles them as one «Таблица». */
const TABLE = "table";
const TABLE_FIELD = /^table_(band|vswr|loss)(_head|_\d+)$/;
export const inTable = (element: TemplateElement) => TABLE_FIELD.test(element.field ?? "") || (element.kind === "line" && element.field === "table_band_head");

/** A text's placeholders: «{grn}» is stored, «{ГРН}» is shown and typed (Russian labels only on the screen). */
export const textShown = (text: string, fields: LabelField[]) =>
  text.replace(/\{([^{}]+)\}/g, (all, key: string) => { const field = fields.find((item) => item.key === key); return field ? `{${field.label}}` : all; });
export const textStored = (text: string, fields: LabelField[]) =>
  text.replace(/\{([^{}]+)\}/g, (all, name: string) => {
    const field = fields.find((item) => item.label.toLowerCase() === name.trim().toLowerCase()) ?? fields.find((item) => item.key === name);
    return field ? `{${field.key}}` : all;
  });
const substitute = (text: string, values: Record<string, string>) => text.replace(/\{([^{}]+)\}/g, (_all, key: string) => values[key] ?? "");

/** The element's name in the list and on the canvas: the field's Russian name, «Подпись «Количество»», «QR — партия». */
export function elementName(element: TemplateElement, fields: LabelField[], kind: LabelKind) {
  if (element.kind === "field") return fields.find((item) => item.key === element.field)?.label ?? "Поле не выбрано";
  if (element.kind === "text") {
    const shown = textShown(element.text ?? "", fields).trim() || "пусто";
    return /\{/.test(shown) ? `Текст «${shown}»` : `Подпись «${shown}»`;
  }
  if (element.kind === "qr") return `QR — ${kind === "instrument" ? "карточка СИ" : kind === "intake" ? "акт приёмки" : "партия"}`;
  if (element.kind === "code128") return "Code128 — номер";
  if (element.kind === "line") return element.h_mm > element.w_mm ? "Линия вертикальная" : "Линия";
  if (element.kind === "logo") return "Логотип Fraxis";
  if (element.kind === "stamp") return `Печать ${element.text ?? ""}${kind === "instrument" ? " — итог проверки" : ""}`.trim();
  return KIND_NAMES[element.kind];
}

/** A new stamp per label kind: ВК on a lot, ОТК on an intake, ОТК with the verdict («ГОДЕН» / «ДО X ГГц») on an СИ. */
const STAMP_DEFAULTS: Record<LabelKind, Pick<TemplateElement, "text" | "sub" | "ring">> = {
  lot: { text: "ВК", sub: "ГОДЕН", ring: "FRAXIS · ВХОДНОЙ КОНТРОЛЬ" },
  intake: { text: "ОТК", sub: "ГОДЕН", ring: "FRAXIS · ТЕХНИЧЕСКИЙ КОНТРОЛЬ" },
  instrument: { text: "ОТК", sub: "{verdict_stamp}", ring: "FRAXIS · ТЕХНИЧЕСКИЙ КОНТРОЛЬ" },
};

/** A new element of `kind`, placed top-left inside a `width × height` label. */
export function newElement(kind: ElementKind, elements: TemplateElement[], [width, height]: [number, number], field = "", labelKind: LabelKind = "intake"): TemplateElement {
  let n = elements.length + 1;
  while (elements.some((element) => element.id === `el${n}`)) n += 1;
  const wide = Math.max(10, width - 4);
  const size: Record<ElementKind, [number, number]> = {
    field: [wide, 4], text: [wide, 4], qr: [Math.min(14, height - 4), Math.min(14, height - 4)], code128: [Math.min(36, wide), 8],
    line: [wide, 0.5], box: [Math.min(24, wide), Math.min(12, height - 4)], logo: [Math.min(14, wide), 4], stamp: [10.2, 10.2],
  };
  const [w, h] = size[kind];
  return {
    id: `el${n}`, kind, ...(kind === "field" || kind === "qr" || kind === "code128" ? { field } : {}), ...(kind === "text" ? { text: "Текст" } : {}),
    ...(kind === "stamp" ? STAMP_DEFAULTS[labelKind] : {}),
    x_mm: 2, y_mm: 2, w_mm: w, h_mm: h, font_mm: 3, bold: false, align: "left", max_lines: 1, fit: "shrink", mono: false,
  };
}

// --- Drafts ---------------------------------------------------------------------------------------------------------

type Slot = {
  saved: LabelTemplate; draft: LabelTemplate; version: TemplateVersion; isDefault: boolean; savedForm: FormMetadata | null; form: FormMetadata | null;
  updatedAt: string | null; updatedBy: string | null; builtin: LabelTemplate | null;
};
const slotKey = (scope: string, format: LabelFormat) => `${scope}|${format}`;
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
const asSlot = (answer: FormatTemplate, builtin?: LabelTemplate | null): Slot => ({
  saved: answer.template, draft: answer.template, version: answer.version, isDefault: answer.is_default, form: answer.form ?? null,
  savedForm: answer.form ?? null, updatedAt: answer.updated_at ?? null, updatedBy: answer.updated_by ?? null, builtin: answer.builtin ?? builtin ?? null,
});
const slotDirty = (slot?: Slot) => Boolean(slot && (!same(slot.draft, slot.saved) || !same(slot.form, slot.savedForm)));

/** The list's rows: one per element, the band grid as one «Таблица полос». */
type Row = { id: string; kind: ElementKind | "table"; members: TemplateElement[] };
function rowsOf(elements: TemplateElement[]): Row[] {
  const rows: Row[] = [];
  for (const element of elements) {
    if (inTable(element)) {
      const table = rows.find((row) => row.id === TABLE);
      if (table) table.members.push(element); else rows.push({ id: TABLE, kind: "table", members: [element] });
    } else rows.push({ id: element.id, kind: element.kind, members: [element] });
  }
  return rows;
}
const bounds = (members: TemplateElement[]) => {
  const x = Math.min(...members.map((item) => item.x_mm)), y = Math.min(...members.map((item) => item.y_mm));
  return { x, y, w: Math.max(...members.map((item) => item.x_mm + item.w_mm)) - x, h: Math.max(...members.map((item) => item.y_mm + item.h_mm)) - y };
};
const plural = (n: number) => n % 10 === 1 && n % 100 !== 11 ? "элемент" : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? "элемента" : "элементов";

/** The canvas's px per mm: the chosen zoom, or the largest step that fits the measured width. */
function useCanvasBox() {
  const observer = useRef<ResizeObserver | null>(null);
  const node = useRef<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(0);
  const attach = useCallback((element: HTMLDivElement | null) => {
    observer.current?.disconnect();
    observer.current = null;
    node.current = element;
    if (!element) return;
    setWidth(element.clientWidth);
    if (typeof ResizeObserver === "undefined") return;
    observer.current = new ResizeObserver(() => setWidth(element.clientWidth));
    observer.current.observe(element);
  }, []);
  return { node, attach, width };
}

/** The preview PNG as a data: URL — the page's CSP lets images come from 'self' and data: only. */
async function dataUrl(blob: Blob) {
  const bytes = new Uint8Array(await blob.arrayBuffer());
  let text = "";
  for (let i = 0; i < bytes.length; i += 0x8000) text += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return `data:${blob.type || "image/png"};base64,${btoa(text)}`;
}

const INITIAL: Record<LabelKind, Target> = { lot: { kind: "lot", category: "PPM" }, intake: { kind: "intake", category: "FRX" }, instrument: { kind: "instrument", category: "" } };

/** The editor inside «Шаблоны этикеток»: `printerName` — the print-settings printer the category templates belong to. */
export function LabelDesigner({ initialKind = "lot", initialCategory, printerName = "", host = "", readOnly = false, onDirty, settingsVersion = 0 }: {
  initialKind?: LabelKind; initialCategory?: GrnCategory | ""; printerName?: string; host?: string; readOnly?: boolean;
  onDirty?: (dirty: boolean) => void; settingsVersion?: number;
}) {
  const [target, setTarget] = useState<Target>(initialCategory !== undefined && initialKind !== "instrument"
    ? { kind: initialKind, category: initialCategory } : INITIAL[initialKind]);
  const kind = target.kind;
  const scope: TemplateScope = { category: target.category, printer_name: target.category ? printerName : "" };
  const scopeKey = `${targetKey(target)}|${scope.printer_name}`;
  const [answers, setAnswers] = useState<Record<string, { fields: LabelField[]; current: LabelFormat; settings: number }>>({});
  const [formats, setFormats] = useState<Record<string, LabelFormat>>({});
  const [slots, setSlots] = useState<Record<string, Slot>>({});
  const [samples, setSamples] = useState<Record<string, SamplesAnswer>>({});
  const [chosenSample, setChosenSample] = useState<Record<string, string>>({});
  const [own, setOwn] = useState<Record<string, boolean>>({});
  const [loadError, setLoadError] = useState("");
  const [selected, setSelected] = useState("");
  const [busy, setBusy] = useState<"" | "save" | "reset" | "reload" | "test">("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [testResult, setTestResult] = useState<PrintResult | null>(null);
  const [confirmReset, setConfirmReset] = useState(false);
  const [preview, setPreview] = useState<{ url: string; error: string }>({ url: "", error: "" });
  const [zoom, setZoom] = useState<number | null>(null);
  const [grid, setGrid] = useState(true);
  const [snapOn, setSnapOn] = useState(true);
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>({ lot: kind !== "instrument", instrument: kind === "instrument" });
  const history = useRef<Record<string, { past: LabelTemplate[]; future: LabelTemplate[]; mark: string; at: number }>>({});
  const [, bump] = useState(0);
  const drag = useRef<{ ids: string[]; mode: "move" | "resize"; edge: [number, number]; x: number; y: number; start: TemplateElement[] } | null>(null);
  const reorder = useRef<string | null>(null);
  const { attach, width: boxWidth } = useCanvasBox();
  const canvasNode = useRef<HTMLDivElement | null>(null);

  const answer = answers[scopeKey]?.settings === settingsVersion ? answers[scopeKey] : undefined;
  const format = formats[scopeKey] ?? answer?.current ?? "58x30";
  const key = slotKey(scopeKey, format);
  const slot = slots[key];
  const fields = useMemo(() => answer?.fields ?? [], [answer]);
  const elements = useMemo(() => slot?.draft.elements ?? [], [slot]);
  const rows = useMemo(() => rowsOf(elements), [elements]);
  const [width, height] = formatSize(format);
  const sampleAnswer = samples[targetKey(target)] ?? null;
  const sample = useMemo(() => {
    if (!sampleAnswer) return null;
    const all = [...sampleAnswer.samples, sampleAnswer.builtin];
    // The latest printed label by default; without one the built-in sample (a «check» one is chosen on purpose).
    // A user who may not test-print the module's real labels (an СИ — ОТК only) starts on the built-in sample.
    const recent = sampleAnswer.test_print === false ? undefined : sampleAnswer.samples.find((item) => item.group === "recent");
    return all.find((item) => item.id === chosenSample[targetKey(target)]) ?? recent ?? sampleAnswer.builtin;
  }, [sampleAnswer, chosenSample, target]);
  const values = sample?.values ?? {};
  const dirty = slotDirty(slot);
  const anyDirty = Object.values(slots).some(slotDirty);
  useEffect(() => { onDirty?.(anyDirty); }, [anyDirty, onDirty]);
  const selectedRow = rows.find((row) => row.id === selected) ?? null;

  const fitZoom = boxWidth > 0 ? Math.max(ZOOMS[0], [...ZOOMS].reverse().find((step) => width * SCREEN * step / 100 + 24 <= boxWidth - 24) ?? ZOOMS[0]) : 0;
  const shownZoom = zoom ?? Math.min(fitZoom, 400);
  const scale = boxWidth > 0 ? SCREEN * shownZoom / 100 : FALLBACK_SCALE;
  const step = snapOn ? 0.5 : 0.1;

  // The template of the chosen kind and category (and printer, for a category), once per printer-settings version.
  useEffect(() => {
    if (answer) return;
    let cancelled = false;
    setLoadError("");
    templatesApi.load(kind, scope).then((loaded) => {
      if (cancelled) return;
      setAnswers((all) => ({ ...all, [scopeKey]: { fields: loaded.fields ?? [], current: loaded.current_format ?? "58x30", settings: settingsVersion } }));
      setSlots((all) => {
        const next = { ...all };
        for (const item of LABEL_FORMATS) if (loaded.formats?.[item] && !next[slotKey(scopeKey, item)]) next[slotKey(scopeKey, item)] = asSlot(loaded.formats[item]);
        return next;
      });
    }, (reason) => { if (!cancelled) setLoadError(failureText(reason, "Шаблоны этикеток не загрузились")); });
    return () => { cancelled = true; };
  }, [scopeKey, settingsVersion, Boolean(answer)]);

  useEffect(() => {
    const name = targetKey(target);
    if (samples[name]) return;
    let cancelled = false;
    const builtin: Sample = { id: "", number: "Образец ERP", text: "", note: "", group: "builtin", values: {}, stamp: "" };
    const keep = (loaded: Partial<SamplesAnswer> | null) => { if (!cancelled) setSamples((all) => ({ ...all, [name]: { samples: loaded?.samples ?? [], builtin: loaded?.builtin ?? builtin, test_print: loaded?.test_print } })); };
    templatesApi.samples(kind, scope).then(keep, () => keep(null));
    return () => { cancelled = true; };
  }, [targetKey(target)]);

  useEffect(() => {
    let cancelled = false;
    templatesApi.grn(printerName).then((loaded) => {
      if (cancelled) return;
      setOwn(Object.fromEntries((loaded.categories ?? []).map((item) => [item.category, !item.formats?.[item.current_format]?.is_default])));
    }, () => undefined);
    return () => { cancelled = true; };
  }, [printerName, settingsVersion]);

  // The server's picture of the draft on the chosen sample: debounced, the last request wins. Viewers see the saved one.
  const draftText = slot ? JSON.stringify(slot.draft) : "";
  const formText = JSON.stringify(slot?.form ?? null);
  const sampleId = sample?.id ?? "";
  useEffect(() => {
    if (!draftText) return;
    if (readOnly) { setPreview({ url: templatesApi.thumbnail(kind, format, scope), error: "" }); return; }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      templatesApi.preview(kind, format, JSON.parse(draftText) as LabelTemplate, controller.signal, scope, slot?.form, sampleId).then(dataUrl).then((url) => {
        if (!controller.signal.aborted) setPreview({ url, error: "" });
      }, (reason) => {
        if (controller.signal.aborted || isAborted(reason)) return;
        setPreview((old) => ({ ...old, error: failureText(reason, "Предпросмотр не получен") }));
      });
    }, PREVIEW_DELAY_MS);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [scopeKey, format, draftText, readOnly, formText, sampleId]);

  // --- Editing -------------------------------------------------------------------------------------------------------

  /** One change of the draft; `mark` merges a burst (a drag, typing in one field) into one step of «Отменить». */
  function setDraft(change: (list: TemplateElement[]) => TemplateElement[], mark = "") {
    if (!slot || readOnly) return;
    const story = history.current[key] ??= { past: [], future: [], mark: "", at: 0 };
    const now = Date.now();
    if (!mark || mark !== story.mark || now - story.at > 1500) story.past = [...story.past.slice(-HISTORY + 1), slot.draft];
    story.future = [];
    story.mark = mark;
    story.at = now;
    setSlots((all) => {
      const current = all[key];
      return current ? { ...all, [key]: { ...current, draft: { ...current.draft, elements: change(current.draft.elements) } } } : all;
    });
    setNotice("");
    bump((n) => n + 1);
  }
  function travel(back: boolean) {
    const story = history.current[key];
    if (!slot || !story) return;
    const from = back ? story.past : story.future;
    if (!from.length) return;
    const to = from[from.length - 1];
    if (back) { story.past = story.past.slice(0, -1); story.future = [...story.future, slot.draft]; }
    else { story.future = story.future.slice(0, -1); story.past = [...story.past, slot.draft]; }
    story.mark = "";
    setSlots((all) => ({ ...all, [key]: { ...all[key], draft: to } }));
    bump((n) => n + 1);
    // The step took the selected element away: its box and list row are gone, the focus goes back to the label so that
    // the keys (Ctrl+Z, Esc) keep working.
    if (selected && !to.elements.some((element) => selected === TABLE ? inTable(element) : element.id === selected)) {
      setSelected("");
      canvasNode.current?.focus({ preventScroll: true });
    }
  }
  const canUndo = Boolean(history.current[key]?.past.length);
  const canRedo = Boolean(history.current[key]?.future.length);

  const idsOf = (row: Row | null) => new Set(row?.members.map((item) => item.id) ?? []);
  const update = (ids: Set<string>, patch: (element: TemplateElement) => Partial<TemplateElement>, mark = "") =>
    setDraft((list) => list.map((element) => ids.has(element.id) ? { ...element, ...patch(element) } : element), mark);
  const updateOne = (id: string, patch: Partial<TemplateElement>, mark = "") => update(new Set([id]), () => patch, mark);
  function remove(row: Row | null) {
    if (!row) return;
    const ids = idsOf(row);
    setDraft((list) => list.filter((element) => !ids.has(element.id)));
    setSelected("");
    canvasNode.current?.focus({ preventScroll: true });  // the focused box or button is gone with the element
  }
  function duplicate(row: Row | null) {
    if (!row || row.id === TABLE) return;
    const copy = { ...row.members[0], x_mm: clamp(row.members[0].x_mm + 1, 0, width - row.members[0].w_mm), y_mm: clamp(row.members[0].y_mm + 1, 0, height - row.members[0].h_mm) };
    const fresh = newElement(copy.kind, elements, [width, height]);
    setDraft((list) => [...list, { ...copy, id: fresh.id }]);
    setSelected(fresh.id);
  }
  function toFront(row: Row | null) {
    if (!row) return;
    const ids = idsOf(row);
    setDraft((list) => [...list.filter((element) => !ids.has(element.id)), ...list.filter((element) => ids.has(element.id))]);
  }
  function moveRow(from: string, to: string) {
    if (from === to) return;
    const order = rows.map((row) => row.id);
    const next = order.filter((id) => id !== from);
    next.splice(next.indexOf(to) + (order.indexOf(from) < order.indexOf(to) ? 1 : 0), 0, from);
    const byRow = new Map(rows.map((row) => [row.id, row.members]));
    setDraft(() => next.flatMap((id) => byRow.get(id) ?? []));
  }
  function add(elementKind: ElementKind) {
    if (!slot) return;
    // The codes carry the ГРН or the card link by themselves: they take no field.
    const element = newElement(elementKind, elements, [width, height], elementKind === "field" ? fields[0]?.key ?? "" : "", kind);
    setDraft((list) => [...list, element]);
    setSelected(element.id);
  }
  const builtinTable = (slot?.builtin?.elements ?? []).filter(inTable);
  const hasTable = rows.some((row) => row.id === TABLE);
  function addTable() {
    if (!builtinTable.length || hasTable) return;
    setDraft((list) => [...list.filter((element) => !builtinTable.some((item) => item.id === element.id)), ...builtinTable]);
    setSelected(TABLE);
  }

  /** Moved or resized within the label, on the grid when «Привязка» is on. */
  function place(element: TemplateElement, x: number, y: number, w = element.w_mm, h = element.h_mm): Partial<TemplateElement> {
    const sw = clamp(snap(w, step), step, width), sh = clamp(snap(h, step), element.kind === "line" ? 0.1 : step, height);
    return { x_mm: clamp(snap(x, step), 0, width - sw), y_mm: clamp(snap(y, step), 0, height - sh), w_mm: sw, h_mm: sh };
  }
  function shiftRow(row: Row, dx: number, dy: number, start = row.members, mark = "") {
    const box = bounds(start);
    const nx = clamp(snap(box.x + dx, step), 0, width - box.w) - box.x, ny = clamp(snap(box.y + dy, step), 0, height - box.h) - box.y;
    const byId = new Map(start.map((item) => [item.id, item]));
    update(idsOf(row), (element) => {
      const from = byId.get(element.id) ?? element;
      return { x_mm: Math.round((from.x_mm + nx) * 100) / 100, y_mm: Math.round((from.y_mm + ny) * 100) / 100 };
    }, mark);
  }

  function pointerDown(event: ReactPointerEvent<HTMLElement>, row: Row, mode: "move" | "resize", edge: [number, number] = [1, 1]) {
    event.stopPropagation();
    setSelected(row.id);
    canvasNode.current?.focus();
    if (readOnly || event.button > 0) return;
    drag.current = { ids: row.members.map((item) => item.id), mode, edge, x: event.clientX, y: event.clientY, start: row.members };
    event.currentTarget.setPointerCapture?.(event.pointerId);
  }
  function pointerMove(event: ReactPointerEvent<HTMLElement>) {
    const moving = drag.current;
    if (!moving) return;
    const dx = (event.clientX - moving.x) / scale, dy = (event.clientY - moving.y) / scale;
    const row = rows.find((item) => item.members.some((member) => moving.ids.includes(member.id)));
    if (!row) return;
    if (moving.mode === "move" || row.id === TABLE) { shiftRow(row, dx, dy, moving.start, "drag"); return; }
    const start = moving.start[0];
    const [ex, ey] = moving.edge;
    let x = start.x_mm, y = start.y_mm, w = start.w_mm, h = start.h_mm;
    if (ex > 0) w = Math.min(start.w_mm + dx, width - start.x_mm);
    if (ex < 0) { x = clamp(start.x_mm + dx, 0, start.x_mm + start.w_mm - step); w = start.x_mm + start.w_mm - x; }
    if (ey > 0) h = Math.min(start.h_mm + dy, height - start.y_mm);
    if (ey < 0) { y = clamp(start.y_mm + dy, 0, start.y_mm + start.h_mm - step); h = start.y_mm + start.h_mm - y; }
    if (start.kind === "stamp") { const side = Math.min(Math.max(w, h), width - x, height - y); w = side; h = side; }
    updateOne(start.id, place(start, x, y, w, h), "drag");
  }
  const pointerUp = () => {
    drag.current = null;
    const story = history.current[key];
    if (story) story.mark = "";  // the next drag is a step of its own in «Отменить»
  };

  /** The editor's keys wherever the focus is in it (the canvas, the element list, the toolbar), not in a field and not in
   *  a window opened over it. The key's place (`code`), not its letter: Ctrl+Z works in the Russian layout and with
   *  Caps Lock; Ctrl+Shift+Z and Ctrl+Y redo. */
  function keyDown(event: KeyboardEvent<HTMLElement>) {
    if (readOnly) return;
    const target = event.target as HTMLElement;
    if (!event.currentTarget.contains(target) || ["INPUT", "SELECT", "TEXTAREA"].includes(target.tagName) || target.isContentEditable) return;
    if ((event.ctrlKey || event.metaKey) && (event.code === "KeyZ" || event.code === "KeyY")) {
      event.preventDefault();
      travel(event.code === "KeyZ" && !event.shiftKey);
      return;
    }
    if (!selectedRow) return;
    const distance = event.shiftKey ? 1 : step;
    const moves: Record<string, [number, number]> = { ArrowLeft: [-distance, 0], ArrowRight: [distance, 0], ArrowUp: [0, -distance], ArrowDown: [0, distance] };
    if (moves[event.key]) {
      event.preventDefault();
      shiftRow(selectedRow, ...moves[event.key], selectedRow.members, `nudge:${selectedRow.id}`);
    } else if (event.key === "Delete" || event.key === "Backspace") {
      event.preventDefault();
      remove(selectedRow);
    }
  }

  // --- Saving ----------------------------------------------------------------------------------------------------------

  async function reloadFormat() {
    setBusy("reload"); setError(""); setNotice("");
    try {
      const loaded = await templatesApi.load(kind, scope);
      setSlots((all) => ({ ...all, [key]: asSlot(loaded.formats[format]) }));
      history.current[key] = { past: [], future: [], mark: "", at: 0 };
      setSelected("");
    } catch (reason) {
      setError(failureText(reason, "Шаблон не загрузился"));
    } finally { setBusy(""); }
  }
  async function save() {
    if (!slot) return;
    if (slot.form && Object.values(slot.form).some((value) => !value.trim())) { setError("Заполните все реквизиты формы или уберите их"); return; }
    setBusy("save"); setError(""); setNotice("");
    try {
      const saved = await templatesApi.save(kind, format, slot.draft, slot.version, scope, slot.form);
      setSlots((all) => ({ ...all, [key]: asSlot(saved, slot.builtin) }));
      if (target.category && kind === "lot") setOwn((all) => ({ ...all, [target.category]: true }));
      setNotice(["Шаблон сохранён", ...((saved as { warnings?: string[] }).warnings ?? [])].join(". "));
    } catch (reason) {
      setError(reason instanceof ApiError && reason.status === 409 ? STALE : failureText(reason, "Шаблон не сохранился"));
    } finally { setBusy(""); }
  }
  async function reset() {
    setConfirmReset(false);
    if (!slot) return;
    setBusy("reset"); setError(""); setNotice("");
    try {
      const loaded = await templatesApi.reset(kind, format, scope, slot.version);
      setSlots((all) => ({ ...all, [key]: asSlot(loaded, slot.builtin) }));
      if (target.category && kind === "lot") setOwn((all) => ({ ...all, [target.category]: false }));
      setSelected("");
      setNotice("Шаблон сброшен к стандартному");
    } catch (reason) {
      setError(failureText(reason, "Шаблон не сброшен"));
    } finally { setBusy(""); }
  }
  async function testPrint() {
    if (!slot) return;
    setBusy("test"); setError(""); setTestResult(null);
    try { setTestResult(await templatesApi.test(kind, format, scope, dirty ? slot.draft : null, sampleId)); }
    catch (reason) { setError(failureText(reason, "Пробная этикетка не отправлена")); }
    finally { setBusy(""); }
  }
  const undoAll = () => {
    if (!slot) return;
    setSlots((all) => ({ ...all, [key]: { ...slot, draft: slot.saved, form: slot.savedForm } }));
    history.current[key] = { past: [], future: [], mark: "", at: 0 };
    setSelected("");
  };
  const choose = (next: Target) => {
    if (targetKey(next) === targetKey(target)) return;
    setTarget(next); setSelected(""); setError(""); setNotice(""); setTestResult(null); setPreview({ url: "", error: "" });
  };
  const chooseFormat = (next: LabelFormat) => {
    if (next === format) return;
    setFormats((all) => ({ ...all, [scopeKey]: next })); setSelected(""); setError(""); setNotice(""); setTestResult(null); setPreview({ url: "", error: "" });
  };
  const setForm = (field: keyof FormMetadata, value: string) => setSlots((all) => {
    const current = all[key];
    return current ? { ...all, [key]: { ...current, form: { form_id: "", form_revision: "", form_effective_date: "", ...current.form, [field]: value } } } : all;
  });

  // What changed since the save: the footer's line and the list's dots.
  const savedRows = useMemo(() => rowsOf(slot?.saved.elements ?? []), [slot]);
  const changedRows = new Set(rows.filter((row) => {
    const before = savedRows.find((item) => item.id === row.id);
    return !before || !same(before.members, row.members);
  }).map((row) => row.id));
  const removedRows = savedRows.filter((row) => !rows.some((item) => item.id === row.id));
  const rowName = (row: Row) => row.id === TABLE ? "Таблица полос" : elementName(row.members[0], fields, kind);
  const changedNames = [...rows.filter((row) => changedRows.has(row.id)).map(rowName), ...removedRows.map((row) => `${rowName(row)} (удалён)`),
    ...(slot && !same(slot.form, slot.savedForm) ? ["реквизиты формы"] : [])];

  const rowValue = (row: Row) => {
    const element = row.members[0];
    if (row.id === TABLE) return values.table_band_head ? "есть замер" : "пусто на примере";
    if (element.kind === "field") return values[element.field ?? ""] ?? "";
    if (element.kind === "text") return substitute(element.text ?? "", values);
    if (element.kind === "stamp") return sample?.stamp === "печать" ? element.text ?? "" : sample?.stamp ?? "";
    return "";
  };
  const selectionBox = selectedRow ? bounds(selectedRow.members) : null;

  // --- The window's three columns ---------------------------------------------------------------------------------------

  const tree = <nav className="ld-tree" aria-label="Шаблоны">
    <div className="ld-ptitle">ШАБЛОНЫ</div>
    <TreeGroup title="Партия склада (ГРН)" size={answer && kind !== "instrument" ? formatText(format) : ""} open={openGroups.lot ?? true}
      toggle={() => setOpenGroups((all) => ({ ...all, lot: !(all.lot ?? true) }))}
      sub={openGroups.lot ?? true ? <>печатает {printerName || "принтер этикеток"} · <span className="ld-dot" aria-hidden="true" /> свой макет, остальные — стандартный</>
        : `${GRN_CATEGORIES.length} категорий · печатает ${printerName || "принтер этикеток"}`}>
      {GRN_CATEGORIES.map(([code, name]) => <div key={code}>
        <TreeItem on={kind === "lot" && target.category === code} own={own[code]} onClick={() => choose({ kind: "lot", category: code })}>
          {name} <span className="ld-code">({code})</span></TreeItem>
        {(code === "FRX" || code === "R&D") && <TreeItem sub on={kind === "intake" && target.category === code} onClick={() => choose({ kind: "intake", category: code })}>
          {code === "FRX" ? "Этикетка ГП — при проведении акта приёмки с производства" : "Этикетка ГП — акт приёмки НИОКР"}</TreeItem>}
      </div>)}
      <TreeItem on={kind === "lot" && !target.category} onClick={() => choose({ kind: "lot", category: "" })}>
        <span className="ld-muted-name">Без категории (старые ГРН)</span></TreeItem>
      <TreeItem sub on={kind === "intake" && !target.category} onClick={() => choose({ kind: "intake", category: "" })}>
        Этикетка ГП — старые акты (ГП.26.NNNNNNN)</TreeItem>
    </TreeGroup>
    <TreeGroup title="СИ и принадлежности" size="" open={openGroups.instrument ?? false}
      toggle={() => setOpenGroups((all) => ({ ...all, instrument: !(all.instrument ?? false) }))} sub="">
      <TreeItem on={kind === "instrument"} size={kind === "instrument" ? formatText(format) : ""} onClick={() => choose({ kind: "instrument", category: "" })}>
        Переходы, кабели, нагрузки</TreeItem>
      <div className="ld-tree-use"><span className="ld-chip">{printerName || "принтер этикеток"}</span> после «Годен» на ВАЦ</div>
    </TreeGroup>
  </nav>;

  const list = <section className="ld-layers" aria-label="Элементы">
    <div className="ld-ptitle">ЭЛЕМЕНТЫ · {shortTitle(target)} {formatText(format)}<span className="ld-sp" /><span className="ld-count">{elements.length ? rows.length : ""}</span></div>
    {rows.length ? <ol className="ld-list">
      {rows.map((row) => {
        const element = row.members[0];
        const hidden = row.members.every((item) => item.hidden);
        const name = rowName(row);
        return <li key={row.id} className={`ld-ly${row.id === selected ? " on" : ""}${hidden ? " hid" : ""}`}
          draggable={!readOnly} onDragStart={() => { reorder.current = row.id; }} onDragOver={(event) => event.preventDefault()}
          onDrop={() => { if (reorder.current) moveRow(reorder.current, row.id); reorder.current = null; }}>
          <span className="ld-grip" aria-hidden="true">⋮⋮</span>
          <button type="button" className="ld-ly-main" aria-label={name} aria-pressed={row.id === selected} title={name} onClick={() => setSelected(row.id)}>
            <span className="ld-ly-ic" title={KIND_NAMES[row.kind]}><Icon name={ICONS[row.kind]} /></span>
            <span className="ld-ly-nm">{name}</span>
            {changedRows.has(row.id) && <span className="ld-dot" title="Изменён после сохранения" />}
            <span className="ld-ly-vl">{hidden ? "скрыт" : rowValue(row)}</span>
          </button>
          {!readOnly && <button type="button" className="ld-eye" aria-label={hidden ? `Показать «${name}»` : `Скрыть «${name}»`} title={hidden ? "Показать" : "Скрыть, не удаляя"}
            onClick={() => update(idsOf(row), () => ({ hidden: !hidden }))}><Icon name={hidden ? "eyeoff" : "eye"} /></button>}
          {readOnly && element.hidden && <span className="ld-eye"><Icon name="eyeoff" /></span>}
        </li>;
      })}
    </ol> : <p className="ld-empty">Этикетка пустая — добавьте поле.</p>}
    <p className="ld-lyhint">Порядок — перетаскиванием за ⋮⋮; глаз скрывает элемент, не удаляя. Точка — изменён после сохранения.</p>
  </section>;

  const toolbar = !readOnly && <div className="ld-tb" role="toolbar" aria-label="Добавить">
    <span className="ld-cap">Добавить</span>
    {(["field", "text"] as ElementKind[]).map((item) => <button key={item} type="button" className="ld-tbtn" aria-label={item === "field" ? "Поле" : "Текст"} onClick={() => add(item)}>
      <Icon name={ICONS[item]} /><span className="ld-tbtn-t">{item === "field" ? "Поле" : "Текст"}</span></button>)}
    <button type="button" className="ld-tbtn" disabled={!builtinTable.length || hasTable} onClick={addTable}
      aria-label="Таблица" title={!builtinTable.length ? "Таблица полос — только у этикетки СИ" : hasTable ? "Таблица полос уже есть" : "Таблица полос КСВН и потерь"}><Icon name="table" /><span className="ld-tbtn-t">Таблица</span></button>
    {(["qr", "code128", "line", "box", "logo", "stamp"] as ElementKind[]).map((item) => {
      const text = { qr: "QR", code128: "Code128", line: "Линия", box: "Рамка", logo: "Логотип", stamp: "Печать" }[item as string];
      return <button key={item} type="button" className={["code128", "box", "logo", "stamp"].includes(item) ? "ld-tbtn minor" : "ld-tbtn"} aria-label={text} title={text}
        onClick={() => add(item)}><Icon name={ICONS[item]} /><span className="ld-tbtn-t">{text}</span></button>;
    })}
    <span className="ld-sp" />
    <span className="ld-history">
    <button type="button" className="ld-tbtn icon" aria-label="Отменить действие" title="Отменить действие (Ctrl+Z)" disabled={!canUndo} onClick={() => travel(true)}><Icon name="undo" /></button>
    <button type="button" className="ld-tbtn icon" aria-label="Повторить действие" title="Повторить (Ctrl+Y)" disabled={!canRedo} onClick={() => travel(false)}><Icon name="redo" /></button></span>
  </div>;

  const sampleRow = <div className="ld-samplerow">
    <span className="ld-cap-strong">Пример:</span>
    <SamplePicker answer={sampleAnswer} chosen={sample} onChoose={(item) => setChosenSample((all) => ({ ...all, [targetKey(target)]: item.id }))}
      findText="Найти среди примеров по номеру или наименованию…" />
    <span className="ld-sp" />
    <span className="ld-zoom" role="group" aria-label="Масштаб">
      <button type="button" aria-label="Мельче" onClick={() => setZoom(ZOOMS[Math.max(0, ZOOMS.findIndex((item) => item >= shownZoom) - 1)])}>−</button>
      <span>{shownZoom} %</span>
      <button type="button" aria-label="Крупнее" onClick={() => setZoom(ZOOMS[Math.min(ZOOMS.length - 1, ZOOMS.findIndex((item) => item > shownZoom))] ?? ZOOMS[ZOOMS.length - 1])}>+</button>
    </span>
    <button type="button" className={grid ? "ld-tbtn on" : "ld-tbtn"} aria-pressed={grid} onClick={() => setGrid((value) => !value)}><Icon name="grid" />Сетка 1 мм</button>
    <button type="button" className={snapOn ? "ld-tbtn on" : "ld-tbtn"} aria-pressed={snapOn} onClick={() => setSnapOn((value) => !value)}><Icon name="magnet" />Привязка 0,5 мм</button>
  </div>;

  const handles: [number, number][] = [[-1, -1], [0, -1], [1, -1], [-1, 0], [1, 0], [-1, 1], [0, 1], [1, 1]];
  const canvas = <div className="ld-stage" ref={attach}>
    <div className="ld-sc">
      <div className="ld-rg">
        <div className="ld-corner" aria-hidden="true">мм</div>
        <Ruler length={width} scale={scale} mark={selectionBox ? [selectionBox.x, selectionBox.x + selectionBox.w] : null} />
        <Ruler length={height} scale={scale} vertical mark={selectionBox ? [selectionBox.y, selectionBox.y + selectionBox.h] : null} />
        <div className={preview.url ? "ld-canvas" : "ld-canvas no-preview"} tabIndex={0} role="group" aria-label={`Макет этикетки ${formatText(format)} мм`}
          ref={canvasNode} style={{ width: width * scale, height: height * scale }} onPointerDown={() => setSelected("")}>
          {preview.url && <img className="ld-preview" src={preview.url} alt={`Предпросмотр этикетки ${formatText(format)}`} draggable={false} />}
          {grid && <svg className="ld-grid" width={width * scale} height={height * scale} aria-hidden="true">
            {Array.from({ length: width + 1 }, (_, i) => <line key={`x${i}`} className={i % 5 ? "" : "major"} x1={i * scale + 0.5} x2={i * scale + 0.5} y1={0} y2={height * scale} />)}
            {Array.from({ length: height + 1 }, (_, i) => <line key={`y${i}`} className={i % 5 ? "" : "major"} y1={i * scale + 0.5} y2={i * scale + 0.5} x1={0} x2={width * scale} />)}
          </svg>}
          <div className="ld-safe" style={{ left: scale, top: scale, width: (width - 2) * scale, height: (height - 2) * scale }} aria-hidden="true" />
          {rows.filter((row) => !row.members.every((item) => item.hidden)).map((row) => {
            const box = bounds(row.members);
            const name = rowName(row);
            const on = row.id === selected;
            return <div key={row.id} role="button" tabIndex={-1} aria-label={name} aria-pressed={on} title={`${name} · X ${mm1(box.x)} · Y ${mm1(box.y)} мм`}
              className={`ld-el ld-${row.kind}${on ? " on" : ""}`} style={{ left: box.x * scale, top: box.y * scale, width: Math.max(box.w * scale, 4), height: Math.max(box.h * scale, 4) }}
              onClick={(event) => { event.stopPropagation(); setSelected(row.id); }}
              onPointerDown={(event) => pointerDown(event, row, "move")} onPointerMove={pointerMove} onPointerUp={pointerUp} onPointerCancel={pointerUp}>
              {!preview.url && <span className="ld-cap">{name}</span>}
              {on && !readOnly && row.id !== TABLE && handles.map(([hx, hy]) => <span key={`${hx}${hy}`} aria-hidden="true"
                className={`ld-handle${hx === 1 && hy === 1 ? " corner" : ""}`} style={{ left: `calc(${(hx + 1) * 50}% - 4px)`, top: `calc(${(hy + 1) * 50}% - 4px)`, cursor: hx * hy > 0 ? "nwse-resize" : hx * hy < 0 ? "nesw-resize" : hx ? "ew-resize" : "ns-resize" }}
                onPointerDown={(event) => pointerDown(event, row, "resize", [hx, hy])} onPointerMove={pointerMove} onPointerUp={pointerUp} />)}
            </div>;
          })}
        </div>
      </div>
      {preview.url && <div className="ld-natrow">
        <span>В натуральную величину</span>
        <img className="ld-nat" src={preview.url} alt="" style={{ width: width * SCREEN, height: height * SCREEN }} />
        <span className="ld-nathint">на мониторе 96 dpi; так её увидят на коробке</span>
      </div>}
    </div>
  </div>;

  const status = <div className="ld-status">
    {preview.error ? <span className="tone-danger">Предпросмотр: {preview.error}</span>
      : selectedRow && selectionBox ? <span>Выделено: <b>{rowName(selectedRow)}</b> · X {mm1(selectionBox.x)} · Y {mm1(selectionBox.y)} · {mm1(selectionBox.w)} × {mm1(selectionBox.h)} мм</span>
        : <span>{readOnly ? "Правка шаблонов — у тех, кто может менять склад" : "Щёлкните элемент, чтобы выбрать"}</span>}
    <span className="ld-sp" />
    <span className="ld-legend"><i aria-hidden="true" />поле принтера 1 мм</span><span>· предпросмотр = точки принтера</span>
  </div>;

  const right = <aside className="ld-right" aria-label={selectedRow ? "Свойства элемента" : "Свойства шаблона"}>
    {selectedRow ? <ElementProps key={selectedRow.id} row={selectedRow} name={rowName(selectedRow)} fields={fields} values={values} kind={kind} size={[width, height]} readOnly={readOnly}
      onChange={(patch, mark) => update(idsOf(selectedRow), () => patch, mark)} onShift={(dx, dy) => shiftRow(selectedRow, dx, dy, selectedRow.members, `pos:${selectedRow.id}`)}
      onRemove={() => remove(selectedRow)} onDuplicate={() => duplicate(selectedRow)} onFront={() => toFront(selectedRow)} />
      : slot && <TemplateProps target={target} slot={slot} format={format} current={answer?.current ?? format} printer={printerName} host={host} readOnly={readOnly}
        onFormat={chooseFormat} setForm={setForm} clearForm={() => setSlots((all) => ({ ...all, [key]: { ...slot, form: null } }))} askReset={() => setConfirmReset(true)} busy={Boolean(busy)} />}
  </aside>;

  const footer = <footer className="ld-foot">
    {!readOnly && (dirty ? <span className="ld-chg"><span className="ld-dot" aria-hidden="true" /><b>Изменено: {changedNames.length} {plural(changedNames.length)} — {changedNames.join(", ")}</b></span>
      : <span className="ld-chg muted">Изменений нет — сохранять нечего</span>)}
    {readOnly && <span className="ld-chg muted">Только просмотр: правка шаблонов — у тех, кто может менять склад</span>}
    <PrintOutcome result={testResult} error="" />
    <span className="ld-sp" />
    {!readOnly && <>
      <button type="button" className="secondary" disabled={!dirty || Boolean(busy)} onClick={undoAll}>Отменить изменения</button>
      <button type="button" className="secondary ld-pbtn" disabled={Boolean(busy) || !slot || Boolean(preview.error)} onClick={() => void testPrint()}>
        <span><Icon name="printer" />{busy === "test" ? "Отправляю…" : `Пробная печать на ${printerName || "принтер этикеток"}`}</span>
        <small>{dirty ? "напечатает черновик, не сохраняя" : "печатает этот шаблон на примере"}</small>
      </button>
      <button type="button" className="primary" disabled={!dirty || Boolean(busy)} title={dirty ? undefined : "Изменений нет"} onClick={() => void save()}>{busy === "save" ? "Сохраняю…" : "Сохранить"}</button>
    </>}
  </footer>;

  return <section className="label-designer" aria-label="Шаблон этикетки" onKeyDown={keyDown}>
    {error && <div className="error-banner" role="alert">{error}{error === STALE && <button type="button" className="secondary small ld-reload" disabled={Boolean(busy)} onClick={() => void reloadFormat()}>Обновить</button>}</div>}
    {notice && <div className="success-banner" role="status">{notice}</div>}
    <div className="ld-ed">
      <div className="ld-left">{tree}{slot && list}</div>
      <div className="ld-center">
        {toolbar}
        {sampleRow}
        {loadError ? <div className="error-banner" role="alert">{loadError}</div> : !slot ? <div className="empty">Загрузка…</div> : canvas}
        {slot && status}
      </div>
      {right}
    </div>
    {footer}
    {confirmReset && <PageWindow label="Сбросить шаблон" close={() => setConfirmReset(false)} size="confirm">
      <section className="panel ld-confirm">
        <h2>Сбросить к стандартному?</h2>
        <p>Шаблон «{targetTitle(target)}», {formatText(format)} мм станет стандартным. Ваш макет этого размера пропадёт.</p>
        <div className="ld-confirm-actions">
          <button type="button" className="primary" onClick={() => void reset()}>Сбросить</button>
          <button type="button" className="secondary" onClick={() => setConfirmReset(false)}>Отмена</button>
        </div>
      </section>
    </PageWindow>}
  </section>;
}

function TreeGroup({ title, size, open, toggle, sub, children }: { title: string; size: string; open: boolean; toggle: () => void; sub: ReactNode; children: ReactNode }) {
  return <div className={open ? "ld-grp" : "ld-grp closed"}>
    <button type="button" className="ld-grp-h" aria-expanded={open} onClick={toggle}><span className="ld-car" aria-hidden="true">{open ? "▾" : "▸"}</span>{title}<span className="ld-sz">{size}</span></button>
    {sub && <div className="ld-grp-u">{sub}</div>}
    {open && children}
  </div>;
}

function TreeItem({ on, own, sub = false, size, onClick, children }: { on: boolean; own?: boolean; sub?: boolean; size?: string; onClick: () => void; children: ReactNode }) {
  return <button type="button" className={`ld-ti${on ? " on" : ""}${sub ? " sub" : ""}`} aria-current={on ? "true" : undefined} onClick={onClick}>
    <span className="ld-ti-nm">{children}</span>{own && <span className="ld-dot" title="свой макет" aria-label="свой макет" />}{size && <span className="ld-sz">{size}</span>}
  </button>;
}

const USES: Record<LabelKind, string[]> = {
  lot: ["При приёмке на склад — на каждую партию", "Вручную: карточка принтера → перепечатать"],
  intake: ["При проведении акта «Приёмка с производства» — на каждую коробку", "Вручную: «Приёмка с производства» → «Печать»"],
  instrument: ["Сама после «Годен» на рабочем месте ВАЦ", "Вручную: карточка СИ → «Напечатать этикетку»"],
};

function TemplateProps({ target, slot, format, current, printer, host, readOnly, onFormat, setForm, clearForm, askReset, busy }: {
  target: Target; slot: Slot; format: LabelFormat; current: LabelFormat; printer: string; host: string; readOnly: boolean; onFormat: (format: LabelFormat) => void;
  setForm: (field: keyof FormMetadata, value: string) => void; clearForm: () => void; askReset: () => void; busy: boolean;
}) {
  const number = target.kind === "instrument"
    ? <>Номер на этикетке — инвентарный номер (<b>ВО.NNN</b>, <b>ИО.NNN</b>, <b>СИ.NNN</b>). Категория ГРН у СИ не выбирается.</>
    : target.kind === "intake" ? (target.category
      ? <>Номер на этикетке — <b>{target.category}.26.NNNNNN</b>: готовое изделие с приёмки — партия склада категории «{target.category === "R&D" ? "Опытная разработка" : "Собственная продукция"}».</>
      : <>Старые акты без категории ГРН: номер на этикетке — <b>ГП.26.NNNNNNN</b>, как у акта.</>)
      : target.category ? <>Номер на этикетке — ГРН категории: <b>{target.category}.26.NNNNNN</b>; категорию говорит префикс.</>
        : <>Старые партии без категории ГРН: номер — как в партии (OLD, ГП).</>;
  const form = slot.form;
  return <>
    <div className="ld-pp-h"><span className="ld-pp-t">{targetTitle(target)}</span><span className="ld-chip neutral">шаблон</span></div>
    <p className="ld-hint ld-pp-sub">Ничего не выбрано — свойства всего шаблона. Щёлкните элемент на макете или в списке.</p>
    <div className="ld-sec"><div className="ld-st">ГДЕ ПЕЧАТАЕТСЯ</div>
      <ul className="ld-uses">
        <li><b>{printer || "Принтер этикеток"}</b>{host ? ` · ПК ${host}` : ""} — принтер этикеток</li>
        {USES[target.kind].map((line) => <li key={line}>{line}</li>)}
      </ul>
      <div className="ld-numbox">{number}</div>
    </div>
    <div className="ld-sec"><div className="ld-st">ЛИСТ</div>
      <div className="ld-row"><span>Размер, мм</span><Seg label="Размер, мм" full value={format} options={LABEL_FORMATS.map((item) => [item, formatText(item)])} onChange={onFormat} /></div>
      <p className="ld-hint">У каждого размера свой макет; печатается {formatText(current)} — такая лента стоит в {printer || "принтере"}.</p>
      <div className="ld-row"><span>Поле принтера</span><span className="ld-static">1,0 мм <span className="muted">· пунктир на макете</span></span></div>
    </div>
    {target.category && <details className="ld-sec ld-coll">
      <summary><b>Учёт формы</b> <span className="muted">{form?.form_id ? `${form.form_id}, ред. ${form.form_revision}` : "не заполнен"}</span></summary>
      <div className="ld-form">
        <label>Номер утверждённой формы<input disabled={readOnly} maxLength={128} value={form?.form_id ?? ""} onChange={(event) => setForm("form_id", event.target.value)} /></label>
        <label>Редакция формы<input disabled={readOnly} maxLength={64} value={form?.form_revision ?? ""} onChange={(event) => setForm("form_revision", event.target.value)} /></label>
        <label>Дата введения формы<input disabled={readOnly} type="date" value={form?.form_effective_date ?? ""} onChange={(event) => setForm("form_effective_date", event.target.value)} /></label>
        {!readOnly && form && <button type="button" className="secondary small" onClick={clearForm}>Убрать реквизиты формы</button>}
      </div>
    </details>}
    <div className="ld-sec">
      <p className="ld-hint">{slot.isDefault ? "Стандартный шаблон — ещё не меняли" : `Сохранён ${slot.updatedAt ? formatMoment(slot.updatedAt) : ""}${slot.updatedBy ? `, ${slot.updatedBy}` : ""}`}</p>
      {!readOnly && !slot.isDefault && <p className="ld-hint"><button type="button" className="link-button" disabled={busy} onClick={askReset}>Сбросить к стандартному…</button> — спросит подтверждение</p>}
    </div>
  </>;
}

type Fit = "shrink" | "wrap" | "ellipsis";
const fitOf = (element: TemplateElement): Fit => element.max_lines > 1 ? "wrap" : element.fit;

function ElementProps({ row, name, fields, values, kind, size: [width, height], readOnly, onChange, onShift, onRemove, onDuplicate, onFront }: {
  row: Row; name: string; fields: LabelField[]; values: Record<string, string>; kind: LabelKind; size: [number, number]; readOnly: boolean;
  onChange: (patch: Partial<TemplateElement>, mark?: string) => void; onShift: (dx: number, dy: number) => void;
  onRemove: () => void; onDuplicate: () => void; onFront: () => void;
}) {
  const element = row.members[0];
  const box = bounds(row.members);
  const table = row.id === TABLE;
  const hasText = !table && (element.kind === "field" || element.kind === "text");
  const mark = (what: string) => `${what}:${row.id}`;
  // A text wraps only into the lines its box holds: more lines grow the box down (to the label's edge).
  const room = Math.round((height - element.y_mm) * 10) / 10;
  const tall = (font_mm: number, lines: number) => Math.min(textBoxHeight(font_mm, lines), room);
  const grow = (patch: Partial<TemplateElement>, what: string) => {
    const need = tall(patch.font_mm ?? element.font_mm, patch.max_lines ?? element.max_lines);
    onChange(need > element.h_mm ? { ...patch, h_mm: need } : patch, mark(what));
  };
  const held = hasText ? linesHeld(element.font_mm, element.h_mm) : 0;
  const short = hasText && held < element.max_lines;
  const sampleText = element.kind === "field" ? values[element.field ?? ""] : element.kind === "text" ? substitute(element.text ?? "", values) : "";
  const setFit = (fit: Fit) => fit === "wrap" ? grow({ max_lines: Math.max(2, element.max_lines), fit: "shrink" }, "fit") : onChange({ fit, max_lines: 1 }, mark("fit"));
  return <>
    <div className="ld-pp-h">
      <span className="ld-ly-ic"><Icon name={ICONS[row.kind]} /></span><span className="ld-pp-t" title={name}>{name}</span><span className="ld-sp" />
      {!readOnly && <>
        {!table && <button type="button" className="ld-tbtn icon" aria-label="Дублировать" title="Дублировать" onClick={onDuplicate}><Icon name="dup" /></button>}
        <button type="button" className="ld-tbtn icon" aria-label="На передний план" title="На передний план" onClick={onFront}><Icon name="front" /></button>
        <button type="button" className="ld-tbtn icon danger" aria-label="Удалить элемент" title="Удалить (Delete)" onClick={onRemove}><Icon name="trash" /></button>
      </>}
    </div>
    <p className="ld-hint ld-pp-sub">{KIND_NAMES[row.kind]}{element.invert ? " · белым по чёрному" : ""}{element.hidden ? " · скрыт" : ""} · {mm1(box.w)} × {mm1(box.h)} мм</p>
    <fieldset className="ld-fs" disabled={readOnly}>
      {(hasText || element.kind === "qr" || element.kind === "code128" || element.kind === "stamp" || table) && <div className="ld-sec"><div className="ld-st">ДАННЫЕ</div>
        {element.kind === "field" && !table && <div className="ld-row"><span>Поле</span>
          <select aria-label="Поле" value={element.field ?? ""} onChange={(event) => onChange({ field: event.target.value })}>
            {!fields.some((field) => field.key === element.field) && <option value={element.field ?? ""}>— выберите —</option>}
            {fields.map((field) => <option key={field.key} value={field.key}>{field.label}</option>)}
          </select></div>}
        {element.kind === "text" && <>
          <div className="ld-row"><span>Текст</span><input aria-label="Текст" value={textShown(element.text ?? "", fields)} placeholder="Приход {Дата прихода}"
            onChange={(event) => onChange({ text: textStored(event.target.value, fields) }, mark("text"))} /></div>
          <div className="ld-row"><span>Вставить поле</span><select aria-label="Вставить поле в текст" value="" onChange={(event) => { if (event.target.value) onChange({ text: `${element.text ?? ""}{${event.target.value}}` }); }}>
            <option value="">— выберите —</option>{fields.map((field) => <option key={field.key} value={field.key}>{field.label}</option>)}</select></div>
        </>}
        {hasText && <div className="ld-row"><span>На примере</span><b className="ld-sample-value">{sampleText || <span className="muted">пусто — строка не печатается</span>}</b></div>}
        {hasText && <>
          <div className="ld-row"><span>Подпись</span><input aria-label="Подпись" value={element.caption ?? ""} placeholder="без подписи" onChange={(event) => onChange({ caption: event.target.value || null }, mark("caption"))} /></div>
          <div className="ld-row"><span>Колонка подписи</span><NumField label="Колонка подписи, мм" value={element.caption_mm ?? 0} min={0} max={Math.min(40, element.w_mm - 0.5)} onChange={(caption_mm) => onChange({ caption_mm }, mark("caption_mm"))} /></div>
        </>}
        {(element.kind === "qr" || element.kind === "code128") && <div className="ld-row"><span>Несёт</span><span className="ld-static">{kind === "instrument" ? "ссылку на карточку СИ" : "номер ГРН"}</span></div>}
        {element.kind === "qr" && <div className="ld-row"><span>Свободное поле</span><Seg label="Свободное поле QR" value={String(element.quiet_modules ?? 4)} options={[["2", "2 модуля"], ["3", "3"], ["4", "4 (стандарт)"]]}
          onChange={(value) => onChange({ quiet_modules: Number(value) })} /></div>}
        {element.kind === "stamp" && <>
          <div className="ld-row"><span>В центре</span><input aria-label="В центре" value={element.text ?? ""} maxLength={6} onChange={(event) => onChange({ text: event.target.value }, mark("stamp"))} /></div>
          <div className="ld-row"><span>Под надписью</span><input aria-label="Под надписью" value={textShown(element.sub ?? "", fields)} onChange={(event) => onChange({ sub: textStored(event.target.value, fields) }, mark("sub"))} /></div>
          <div className="ld-row"><span>По кругу</span><input aria-label="По кругу" value={element.ring ?? ""} onChange={(event) => onChange({ ring: event.target.value }, mark("ring"))} /></div>
        </>}
        {table && <p className="ld-hint">КСВН и потери по полосам из последнего замера. Без замера таблица не печатается.</p>}
      </div>}
      {hasText && <div className="ld-sec"><div className="ld-st">ТЕКСТ</div>
        <div className="ld-row"><span>Шрифт</span><select aria-label="Шрифт" value={element.mono ? "mono" : "main"} onChange={(event) => onChange({ mono: event.target.value === "mono" })}>
          <option value="main">Основной (принтерный)</option><option value="mono">Моноширинный (номера)</option></select></div>
        <div className="ld-row"><span>Высота букв</span><span className="ld-inline"><NumField label="Высота букв, мм" value={element.font_mm} min={1} max={20} onChange={(font_mm) => grow({ font_mm }, "font")} />
          <span className="muted">≈ {Math.round(element.font_mm / 0.7 / 0.3528)} pt</span></span></div>
        <div className="ld-row"><span>Жирный</span><Switch label="Жирный" on={element.bold} text={element.bold ? "да" : "нет"} onChange={(bold) => onChange({ bold })} /></div>
        <div className="ld-row"><span>Инверсия</span><Switch label="Инверсия" on={Boolean(element.invert)} text="белым по чёрному" onChange={(invert) => onChange({ invert })} /></div>
        <div className="ld-row"><span>Выравнивание</span><Seg label="Выравнивание" full value={element.align} options={[["left", "слева"], ["center", "центр"], ["right", "справа"]]} onChange={(align) => onChange({ align })} /></div>
      </div>}
      <div className="ld-sec"><div className="ld-st">ПОЛОЖЕНИЕ, ММ</div>
        <div className="ld-xywh">
          <label>X<NumField label="X, мм" unit="" value={Math.round(box.x * 100) / 100} min={0} max={width} onChange={(x) => table ? onShift(x - box.x, 0) : onChange({ x_mm: Math.min(x, width - element.w_mm) }, mark("x"))} /></label>
          <label>Y<NumField label="Y, мм" unit="" value={Math.round(box.y * 100) / 100} min={0} max={height} onChange={(y) => table ? onShift(0, y - box.y) : onChange({ y_mm: Math.min(y, height - element.h_mm) }, mark("y"))} /></label>
          <label>Ширина<NumField label="Ширина, мм" unit="" disabled={table} value={Math.round(box.w * 100) / 100} min={0.1} max={width} onChange={(w_mm) => onChange(element.kind === "stamp" ? { w_mm, h_mm: w_mm } : { w_mm }, mark("w"))} /></label>
          <label>Высота<NumField label="Высота, мм" unit="" disabled={table} value={Math.round(box.h * 100) / 100} min={0.1} max={height} onChange={(h_mm) => onChange(element.kind === "stamp" ? { w_mm: h_mm, h_mm } : { h_mm }, mark("h"))} /></label>
        </div>
        <p className="ld-hint">Стрелки двигают на 0,5 мм, Shift+стрелки — на 1 мм.</p>
      </div>
      {hasText && <div className="ld-sec"><div className="ld-st">ЕСЛИ НЕ ПОМЕЩАЕТСЯ</div>
        <Seg label="Если не помещается" full value={fitOf(element)} options={[["shrink", "уменьшать"], ["wrap", "переносить"], ["ellipsis", "многоточие"]]} onChange={setFit} />
        {fitOf(element) === "wrap" && <div className="ld-row"><span>Строк до</span><NumField label="Строк до" unit="" value={element.max_lines} min={2} max={4} onChange={(lines) => grow({ max_lines: Math.round(lines) }, "lines")} /></div>}
        {short && <p className="ld-fitwarn" role="status">
          {held === 0 ? "В эту высоту не помещается ни одна строка" : `В высоту ${decimal(element.h_mm)} мм помещается строк: ${held} из ${element.max_lines}`}
          {tall(element.font_mm, element.max_lines) > element.h_mm && <> · <button type="button" className="link-button" onClick={() => onChange({ h_mm: tall(element.font_mm, element.max_lines) })}>Подогнать высоту</button></>}
          {textBoxHeight(element.font_mm, element.max_lines) > room && <> · до низа этикетки места мало — уменьшите буквы или поднимите блок</>}
        </p>}
      </div>}
    </fieldset>
  </>;
}

// --- The window ---------------------------------------------------------------------------------------------------------

/** «Шаблоны этикеток»: the editor in its own window (opened from the printer card and its links); closing with unsaved
 *  drafts asks first. «Настройки печати» opens the printer settings over it. */
export function LabelTemplatesWindow({ initialKind = "lot", printerName = "", host = "", readOnly = false, close, settingsWindow }: {
  initialKind?: LabelKind; printerName?: string; host?: string; readOnly?: boolean; close: () => void; settingsWindow?: (close: () => void) => ReactNode;
}) {
  const [dirty, setDirty] = useState(false);
  const [confirmClose, setConfirmClose] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settings, setSettings] = useState<LabelSettings | null>(null);
  const [version, setVersion] = useState(0);
  useEffect(() => { templatesApi.settings().then((answer) => setSettings(answer.settings), () => undefined); }, [version]);
  const tryClose = () => dirty ? setConfirmClose(true) : close();
  const printer = printerName || settings?.printer_name || "";
  return <PageWindow label="Шаблоны этикеток" close={tryClose} size="table">
    <section className="panel ld-window">
      <header className="ld-head">
        <div><h2>Шаблоны этикеток</h2>
          <div className="ld-head-sub">все виды этикеток{printer ? ` · печать на ${printer}` : ""}{host ? `, ПК ${host}` : ""}{settings ? `, ${settings.dpi} dpi` : ""}</div></div>
        <span className="ld-sp" />
        {settingsWindow && <button type="button" className="secondary" onClick={() => setSettingsOpen(true)}>Настройки печати</button>}
        <button type="button" className="secondary" onClick={tryClose}>Закрыть</button>
      </header>
      <LabelDesigner initialKind={initialKind} printerName={printer} host={host} readOnly={readOnly} onDirty={setDirty} settingsVersion={version} />
    </section>
    {settingsOpen && settingsWindow?.(() => { setSettingsOpen(false); setVersion((n) => n + 1); })}
    {confirmClose && <PageWindow label="Несохранённый шаблон" close={() => setConfirmClose(false)} size="confirm">
      <section className="panel ld-confirm"><h2>Закрыть без сохранения?</h2><p>В шаблонах этикеток есть несохранённые изменения.</p>
        <div className="ld-confirm-actions"><button type="button" className="primary" onClick={() => setConfirmClose(false)}>Вернуться к шаблонам</button>
          <button type="button" className="secondary" onClick={close}>Закрыть без сохранения</button></div></section>
    </PageWindow>}
  </PageWindow>;
}
