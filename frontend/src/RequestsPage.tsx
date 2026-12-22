import { useEffect, useMemo, useRef, useState } from "react";
import { LoadMore } from "./LoadMore";
import { DataTable, type DataColumn } from "./DataTable";
import {
  UnknownResultError,
  isAborted,
  latestRead,
  requestsApi,
  type CalcImportPreview,
  type Principal,
  type RequestSchema,
} from "./api";
import { canAct } from "./navigation";
import { useFormDraft } from "./formDrafts";
import { RequestGrid } from "./RequestGrid";
import { RequestFormV2 } from "./RequestFormV2";
import { projectLabel, useInternalProjects } from "./internalProjects";
import { projectFromDesignation } from "./projectNumber";
import { usePurposeLabel } from "./purposeLabels";
import { ComboBox } from "./ComboBox";
import type { Tone } from "./statusTone";
import { formatDay as formatDate, formatNumber } from "./format";
import { RequestWindow, quantityText } from "./RequestWindow";
import { pointLabel } from "./requestFormV2Logic";
import {
  REQUEST_PRESETS,
  countPresets,
  isCustomerProject,
  plainNumber,
  pointCode,
  requestPriority,
  requestPriorityGroup,
  requestPrioritySort,
  requestStateText,
  requestStates,
  requestsListApi,
  type RequestListPage,
  type RequestListRow,
  type RequestPreset,
} from "./requestsApi";
import {
  parseExcelTsv,
  TEMPLATE_HEADERS,
  applyCategoryRule,
  applyPaste,
  emptyDraft,
  isBlankRow,
  positionsWord,
  validateRow,
  dateAfter,
  type Draft,
  type GridKey,
} from "./requestGridLogic";
import { shopNow } from "./serverTime";

const TITLES = { all: "Заявки", create: "Оформить заявку", mine: "Мои заявки" };

/** Excel gets the number with a decimal comma («1,5»), as it shows on screen. */
const commaValue = (value: string | null | undefined) => String(value ?? "").replace(".", ",");

const MINE_PAGE_SIZE = 50;
const LIST_PAGE_SIZE = 100;
const COMMERCIAL_PURPOSE = "Коммерческий проект";

/* RQ-03: the confirmation names what purchasing already holds and how much goes again. */
function retransferQuestion(row: RequestListRow): string {
  return [
    `Повторно в закупку: ${row.legacy_id} «${row.name}», заявка на ${quantityText(row.quantity)} ${row.unit}.`,
    `Сейчас в закупке: ${row.procurement_lines || "строк нет"}.`,
    ...(row.retransfer_failed ? [`Внимание: ${row.retransfer_failed}.`] : []),
    `Новой строкой уйдёт: ${row.retransfer_quantity} ${row.unit}. Продолжить?`,
  ].join("\n");
}
const HANDOFF_LIMIT = 100;

/* rcDownloadTemplate: the header row, required ones marked «*», tab-separated, UTF-16LE with BOM so
   Excel reads Cyrillic without the import wizard. */

function templateDataUri(headers: string[]): string {
  const text = "﻿" + headers.join("\t") + "\r\n";
  let binary = "";
  for (let i = 0; i < text.length; i += 1) {
    const code = text.charCodeAt(i);
    binary += String.fromCharCode(code & 0xff, (code >> 8) & 0xff);
  }
  return "data:text/csv;charset=utf-16le;base64," + btoa(binary);
}

async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch { /* fall back to execCommand */ }
  const area = document.createElement("textarea");
  area.value = text;
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.appendChild(area);
  area.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  document.body.removeChild(area);
  return ok;
}

/* RQ-5 `parseZpk_`: the ЗКП range pasted as TSV (header row + data rows) → a grid of cell strings. */
function tsvToGrid(text: string): string[][] {
  return text
    .replace(/\r/g, "")
    .split("\n")
    .filter((line) => line.trim() !== "")
    .map((line) => line.split("\t"));
}

/* A state is text in its tone (it wraps, a chip would not): «В закупке: готова к запросу» on two lines at most. */
const TONE_CLASS: Record<Tone, string> = {
  success: "tone-ok", warning: "tone-warn", danger: "tone-danger", info: "tone-info", neutral: "tone-neutral",
};

/** «В закупке: готова к запросу», «Просрочена на 999 дн.» stay on one line; only «Наименование» wraps. */
const ONE_LINE = { whiteSpace: "nowrap" } as const;

/** The version a screen shows, for «В закупку» (absent in an older answer — no check). */
function versionOf(row: RequestListRow): Record<string, number> | undefined {
  return typeof row.version === "number" ? { [row.id]: row.version } : undefined;
}

/** Hover of a state: why a withdrawn request was withdrawn. */
function stateTitle(row: RequestListRow): string | undefined {
  return row.withdraw_reason ? `Отозвана: ${row.withdraw_reason}` : undefined;
}

/* NAV-1: «Оформить заявку» (view="create": the form only) and «Мои заявки» (view="mine": own rows) are separate
   sections, as in SUPPLYMAP; without view it is «Заявки»: form plus every row.
   RQ-MINE: «mine» is loaded server-side by the caller's own actor id (`/api/requests/mine`, paginated), not a
   client-side name match over the shared `/api/requests` list; each row carries its procurement `stage` and the
   purchase columns (закупщик, поставщик, № заказа, ожид. дата, сумма).
   Manual form = SUPPLYMAP rcOpenForm: «Общее для всех позиций» once on top, one card per position, «+ Добавить
   позицию», copy/remove; the whole batch goes in one POST (one НАЗНАЧЕНИЕ.NNN per purpose). «Вставить из Excel»
   recognizes the pasted range and seeds the same cards (as rcOpenForm with seed).
   RQ-IMPORT-UI: «Из расчёта» = SUPPLYMAP openCalc: the operator pastes the LINK to the calculation Google Sheet,
   the server reads its ЗКП/ЗКЗ (`/api/requests/import/calc`, service account); pasting the ЗКП range
   (`/import/parse`) stays only as a fallback when the server has no Google key.
   NAV-SECTIONS: filing takes `newrequest` (the form here and inside «Заявки»), own rows take `myrequests`, every row
   takes `requests` — so «Оформить заявку» never asks for the whole list. */
/** ?calc_url=<ссылка на расчёт>&calc_project=<№> — один раз при открытии, затем убирается из адреса. */
function readCalcPreset(): { url: string; project: string } | null {
  const url = new URL(window.location.href);
  const calc = (url.searchParams.get("calc_url") || "").trim();
  if (!calc) return null;
  const project = (url.searchParams.get("calc_project") || "").trim();
  url.searchParams.delete("calc_url");
  url.searchParams.delete("calc_project");
  window.history.replaceState({}, "", url);
  return { url: calc, project };
}

/** Неотправленная форма «Оформить заявку» (аудит F07): ручная пачка, вставка из Excel, предпросмотр расчёта и оба
 *  ключа идемпотентности — повтор после восстановления с тем же ключом не создаст дубль. */
interface RequestsDraft {
  creationKey: string;
  batchKey: string;
  createMode: "manual" | "excel" | "calc";
  excelText: string;
  calcUrl: string;
  calcText: string;
  calcWarnings: string[];
  calcRows: Draft[];
  calcPreview: CalcImportPreview | null;
  calcPurpose: string;
  calcPoint: string;
  calcDeadline: string;
  calcProject?: string;
}

/** Сколько введено: строки предпросмотра расчёта. */
function draftCount(draft: Pick<RequestsDraft, "calcRows" | "calcPreview">): number {
  return draft.calcPreview ? draft.calcRows.filter((item) => !isBlankRow(item)).length : 0;
}

/** Ответ на запись не дошёл: ключ тот же, повтор безопасен (сервер вернёт уже созданное, дубля не будет). */
const UNKNOWN_CREATE = "Результат неизвестен: ответ ERP не дошёл. Проверьте «Мои заявки» или нажмите кнопку ещё раз — повтор не создаст дубль.";

export function RequestsPage({ principal, view }: { principal: Principal; view?: "create" | "mine" }) {
  const draft = useFormDraft<RequestsDraft>("requests:create");
  const restored = view === "mine" ? undefined : draft.initial;
  const creationKey = useRef(restored?.creationKey ?? crypto.randomUUID());
  const batchKey = useRef(restored?.batchKey ?? crypto.randomUUID());
  // A newer search or reload cancels the list read it replaces: a stale answer never overwrites a fresh one.
  const listRead = useRef(latestRead()).current;
  const [schema, setSchema] = useState<RequestSchema | null>(null);
  const [rows, setRows] = useState<RequestListRow[]>([]);
  // RQ-09: «Заявки» come a page at a time; the chips and the total are counted by the server over every request.
  const [listPreset, setListPreset] = useState<RequestPreset | "">("new");
  const openingPreset = useRef(true);
  const [listPage, setListPage] = useState<Pick<RequestListPage, "total" | "all" | "counts"> | null>(null);
  const [listLoading, setListLoading] = useState(false);
  const [error, setError] = useState("");
  const [loadError, setLoadError] = useState("");
  const [notice, setNotice] = useState(() => {
    const count = restored ? draftCount(restored) : 0;
    return count ? `Восстановлена неотправленная заявка: ${positionsWord(count)}` : "";
  });
  const [busy, setBusy] = useState(false);
  const [serverQuery, setServerQuery] = useState("");
  const canEdit = principal.permissions.newrequest === "edit";
  // «В закупку» — всем (владелец, 23.10): свои заявки — из «Моих заявок», любые — с «Заявками» на правку; «Повторно в
  // закупку» — закупщику. Сервер проверяет то же: не закупщик передаёт строку без закупщика («Неразобранные»).
  const canRetransfer = canAct(principal, "procurement");
  const canHandoff = view === "mine" || canRetransfer || canAct(principal, "requests");

  const [createMode, setCreateMode] = useState<"manual" | "excel" | "calc">(restored?.createMode ?? "manual");
  const purposeText = usePurposeLabel();
  useInternalProjects(); // «ВП-001 · Название» in the «Цель» / «Проект» column
  const [formSeed, setFormSeed] = useState<{ id: number; text: string } | null>(null);

  const [mineRows, setMineRows] = useState<RequestListRow[]>([]);
  // RQ-10: the request whose window is open (a row click or Enter).
  const [openRow, setOpenRow] = useState<RequestListRow | null>(null);
  const [mineTotal, setMineTotal] = useState(0);
  const [mineLoading, setMineLoading] = useState(false);

  const [excelText, setExcelText] = useState(restored?.excelText ?? "");
  const [excelError, setExcelError] = useState("");
  const [templateNote, setTemplateNote] = useState("");

  const [calcUrl, setCalcUrl] = useState(restored?.calcUrl ?? "");
  const [calcLoading, setCalcLoading] = useState(false);
  const [calcText, setCalcText] = useState(restored?.calcText ?? "");
  const [calcWarnings, setCalcWarnings] = useState<string[]>(restored?.calcWarnings ?? []);
  const [calcRows, setCalcRows] = useState<Draft[]>(restored?.calcRows ?? []);
  const [calcShowErrors, setCalcShowErrors] = useState(false);
  const [calcPreview, setCalcPreview] = useState<CalcImportPreview | null>(restored?.calcPreview ?? null);
  const [calcPurpose, setCalcPurpose] = useState(restored?.calcPurpose ?? "");
  const [calcPoint, setCalcPoint] = useState(restored?.calcPoint ?? "");
  const [calcDeadline, setCalcDeadline] = useState(restored?.calcDeadline ?? dateAfter(7));
  const [calcError, setCalcError] = useState("");
  const [calcProject, setCalcProject] = useState(restored?.calcProject ?? "");

  // The form is kept in the shell's memory while it holds anything; once empty (sent, or never filled) the draft goes.
  useEffect(() => {
    if (view === "mine" || !canEdit) return;
    const blank = !draftCount({ calcRows, calcPreview }) && !excelText.trim() && !calcText.trim();
    draft.save(blank ? null : {
      creationKey: creationKey.current, batchKey: batchKey.current, createMode, excelText,
      calcUrl, calcText, calcWarnings, calcRows, calcPreview, calcPurpose, calcPoint, calcDeadline, calcProject,
    });
  }, [view, canEdit, draft, createMode, excelText, calcUrl, calcText, calcWarnings, calcRows, calcPreview, calcPurpose, calcPoint, calcDeadline, calcProject]);
  // «Оформить заявку из расчёта» в карточке проекта: ссылка и № проекта приходят в адресе (?calc_url=&calc_project=).
  const calcPreset = useRef<ReturnType<typeof readCalcPreset> | undefined>(undefined);
  if (calcPreset.current === undefined) calcPreset.current = readCalcPreset();

  /** Resolves silently when a newer reload replaced this one. */
  async function reload(query = serverQuery, preset = listPreset) {
    let loaded;
    if (view !== "create") setListLoading(true);
    try {
      loaded = await Promise.all([
        requestsApi.schema(),
        view === "create" ? Promise.resolve(null)
          : requestsListApi.page({ q: query, preset, limit: LIST_PAGE_SIZE, offset: 0 }, listRead()),
      ]);
    } catch (reason) {
      if (isAborted(reason)) return; // the newer read owns the loading flag
      setListLoading(false);
      throw reason;
    }
    const [nextSchema, result] = loaded;
    setLoadError("");
    setSchema(nextSchema);
    // L21 (copy of production: 0 of 408 waiting): the list opens on «Ждут переноса» only when there is something to
    // hand over, else on «В закупке», else on «Все» — never «Ничего не найдено» over hundreds of requests.
    if (result && openingPreset.current && !query) {
      openingPreset.current = false;
      const counts = result.counts;
      if (preset === "new" && !result.requests.length && counts) {
        const next: RequestPreset | "" = counts.in_work > 0 ? "in_work" : "";
        setListPreset(next);
        return reload(query, next);
      }
    }
    if (result) showListPage(result, 0);
    const point = nextSchema.delivery_points[0] || "";
    setCalcPurpose((current) => current || nextSchema.purposes.find((item) => item === "Обеспечение производства") || nextSchema.purposes[0] || "");
    setCalcPoint((current) => current || point);
  }

  function showListPage(result: Partial<RequestListPage> & Pick<RequestListPage, "requests">, offset: number) {
    const shown = offset === 0 ? result.requests : [...rows, ...result.requests];
    setRows(shown);
    // An answer without the totals (an older API during a release, a cached answer): count the rows at hand.
    setListPage({
      total: result.total ?? shown.length,
      all: result.all ?? result.total ?? shown.length,
      counts: result.counts ?? countPresets(shown),
    });
    setListLoading(false);
  }

  async function loadMoreRequests() {
    setListLoading(true);
    try {
      const offset = rows.length;
      showListPage(await requestsListApi.page({ q: serverQuery, preset: listPreset, limit: LIST_PAGE_SIZE, offset }, listRead()), offset);
      setLoadError("");
    } catch (reason) {
      if (isAborted(reason)) return;
      setLoadError(reason instanceof Error ? reason.message : "Ошибка загрузки");
      setListLoading(false);
    }
  }

  function choosePreset(preset: RequestPreset | "") {
    setListPreset(preset);
    setError("");
    reload(serverQuery, preset).catch(loadFailed);
  }

  async function loadMine(offset: number, query = serverQuery) {
    setMineLoading(true);
    try {
      const result = await requestsApi.mine(MINE_PAGE_SIZE, offset, query, listRead());
      setMineRows((current) => (offset === 0 ? result.requests : [...current, ...result.requests]));
      setMineTotal(result.total);
      setLoadError("");
      setMineLoading(false);
    } catch (reason) {
      if (isAborted(reason)) return; // the newer read owns the loading flag
      setLoadError(reason instanceof Error ? reason.message : "Ошибка загрузки");
      setMineLoading(false);
    }
  }

  const loadFailed = (reason: unknown) => setLoadError(reason instanceof Error ? reason.message : "Ошибка загрузки");

  useEffect(() => {
    const preset = calcPreset.current;
    if (view !== "create" || !preset) return;
    setCreateMode("calc");
    setCalcUrl(preset.url);
    loadCalc(preset.url);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (view === "mine") {
      void loadMine(0);
      // RQ-10: the request window's lists (units, warehouses); without them it still offers the request's own values.
      requestsApi.schema().then(setSchema).catch(() => undefined);
      return;
    }
    reload().catch(loadFailed);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view]);

  function searchServer(query: string) {
    setServerQuery(query);
    setError("");
    if (view === "mine") void loadMine(0, query);
    else reload(query).catch(loadFailed);
  }

  /** ``versions`` — the versions the screen shows (row, window): a request changed since is refused with 409. */
  async function handoff(ids: string[], retransfer = false, target?: RequestListRow, versions?: Record<string, number>) {
    if (retransfer && target && !window.confirm(retransferQuestion(target))) return;
    if (ids.length > HANDOFF_LIMIT) {
      setError(`За один раз можно перенести не больше ${HANDOFF_LIMIT} заявок`);
      throw new Error("limit");
    }
    setBusy(true);
    setError("");
    try {
      if (retransfer && target) await requestsListApi.retransfer(target.id, Boolean(target.retransfer_failed));
      else if (versions) await requestsListApi.handoff(ids, versions);
      else await requestsApi.handoff(ids, retransfer);
      setNotice(
        retransfer
          ? `Повторно в закупку ушло ${target?.retransfer_quantity ?? ""} ${target?.unit ?? ""}: в закупке новая строка`.replace(/\s+:/, ":")
          : ids.length === 1
            ? "Заявка передана в закупку: строка в блоке «В работе» на странице «Закупка»"
            : `Передано в закупку: ${ids.length} — строки в блоке «В работе» на странице «Закупка»`,
      );
      if (view === "mine") await loadMine(0);
      else await reload();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Не удалось передать заявку");
      throw reason;
    } finally {
      setBusy(false);
    }
  }

  function switchMode(mode: "manual" | "excel" | "calc") {
    setCreateMode(mode);
    setError("");
    setNotice("");
  }

  /* ── «Вставить из Excel»: template → paste → recognize → the same position cards → one batch. ── */
  async function copyHeaders() {
    const ok = await copyText(TEMPLATE_HEADERS.join("\t"));
    setTemplateNote(
      ok
        ? "Заголовки скопированы (обязательные — со звёздочкой) — вставьте их в Excel в строку 1 и заполните строки под ними."
        : "Не удалось скопировать автоматически — выделите заголовки вручную.",
    );
  }

  function downloadTemplate() {
    const link = document.createElement("a");
    link.href = templateDataUri(TEMPLATE_HEADERS);
    link.download = "Шаблон заявки.csv";
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    setTemplateNote("Шаблон скачан — откройте его в Excel, заполните строки под шапкой, скопируйте диапазон и вставьте ниже.");
  }

  function recognizeExcel() {
    setExcelError("");
    const parsed = parseExcelTsv(excelText);
    if ("error" in parsed) {
      setExcelError(parsed.error);
      return;
    }
    if (!parsed.rows.length) {
      setExcelError("Строк с данными не найдено.");
      return;
    }
    setFormSeed({ id: Date.now(), text: excelText });
    setExcelText("");
    setCreateMode("manual");
    setNotice(`Из Excel распознано позиций: ${parsed.rows.length}. Колонки: ${parsed.recognized.join(", ")}. Проверьте таблицу и оформите.`);
  }

  /* ── «Из расчёта» (RQ-5): recognize the pasted ЗКП range, fill the required-per-batch fields,
     bulk-set Ед.изм/Документ качества/План. дата per row, create the selected positions. ── */
  /* rcCalcLoad → rcCalcRender: every row starts «Общепром», so its Документ качества pre-fills «Нет»
     (rcCalcApplyCatRule); Ед.изм comes pre-filled by type and stays editable. */
  function showCalcPreview(loaded: CalcImportPreview) {
    const preview = calcPreset.current?.project ? { ...loaded, project: calcPreset.current.project } : loaded;
    setCalcWarnings(preview.warnings ?? []);
    if (!preview.items.length) {
      setCalcError("Позиций не найдено");
      setCalcPreview(null);
      return;
    }
    setCalcPreview(preview);
    setCalcShowErrors(false);
    setCalcRows(preview.items.map((item) => ({
      ...emptyDraft(),
      name: item.name,
      item_type: item.item_type ?? "",
      quantity: item.quantity ?? "",
      unit: item.unit ?? "",
      link: item.link ?? "",
      price: item.price ?? "",
      price_with_vat: item.price_with_vat ?? "",
      category: "Общепром",
      quality_document: "Нет",
      planned_date: "",
    })));
  }

  function loadCalc(fromUrl?: string) {
    setCalcError("");
    if (!calcPreview) setCalcWarnings([]);
    const url = (fromUrl ?? calcUrl).trim();
    if (!url) {
      setCalcError("Вставьте ссылку на расчёт");
      return;
    }
    setCalcLoading(true);
    requestsApi
      .importFromLink(url)
      .then(showCalcPreview)
      .catch((reason) => setCalcError(reason instanceof Error ? reason.message : "Не удалось прочитать расчёт"))
      .finally(() => setCalcLoading(false));
  }

  function recognizeCalc() {
    setCalcError("");
    if (!calcPreview) setCalcWarnings([]);
    const grid = tsvToGrid(calcText);
    if (grid.length < 2) {
      setCalcError("Нужны строка заголовков и хотя бы одна строка данных.");
      return;
    }
    requestsListApi
      .importParse(grid, calcProject.trim())
      .then(showCalcPreview)
      .catch((reason) => setCalcError(reason instanceof Error ? reason.message : "Не удалось распознать"));
  }

  /* rcCalcApplyCatRule: ОП → «Да» and locked; ИП → «Да» if empty; Общепром → «Нет» if empty. */
  function setCalcField(index: number, key: GridKey, value: string) {
    setCalcRows((current) => current.map((item, i) => {
      if (i !== index) return item;
      const next = { ...item, [key]: value };
      return key === "category" ? applyCategoryRule(next) : next;
    }));
  }

  function bulkApplyCategory(category: string) {
    setCalcRows((current) => current.map((item) => applyCategoryRule({ ...item, category })));
  }

  function bulkApplyQuality(value: string) {
    setCalcRows((current) => current.map((item) => (item.category === "ОП" ? item : { ...item, quality_document: value })));
  }

  function bulkApplyPlanned(value: string) {
    setCalcRows((current) => current.map((item) => ({ ...item, planned_date: value })));
  }

  const calcSeed = (): Draft => ({
    ...emptyDraft(), unit: "", purpose: calcPurpose, delivery_point: calcPoint, procurement_deadline: calcDeadline,
    category: "Общепром", quality_document: "Нет", planned_date: "",
  });
  const CALC_COLUMNS: GridKey[] = ["name", "item_type", "quantity", "unit", "category", "quality_document", "planned_date", "price", "price_with_vat"];

  function pasteIntoCalc(index: number, key: GridKey, text: string) {
    const result = applyPaste(calcRows, index, key, text, calcSeed(), CALC_COLUMNS);
    if ("error" in result) {
      setCalcError(result.error);
      return;
    }
    setCalcRows(result.positions);
    setCalcShowErrors(true);
  }

  // RQ-07: a customer project's calculation buys for «Коммерческий проект», as the manual form does.
  const calcCommercial = isCustomerProject(calcPreview?.project);
  const calcBatchPurpose = calcCommercial ? COMMERCIAL_PURPOSE : calcPurpose;
  // RQ-05/RQ-06: «1 200,50» is a number here; an empty план. дата is marked in its cell, not left to the server.
  const calcErrors = useMemo(
    () => calcRows.map((item) => {
      if (isBlankRow(item)) return {};
      const errors = validateRow(
        {
          ...item, quantity: plainNumber(item.quantity), price: plainNumber(item.price),
          price_with_vat: plainNumber(item.price_with_vat), purpose: calcBatchPurpose, delivery_point: calcPoint,
          procurement_deadline: calcDeadline,
        },
        schema?.categories ?? [],
      );
      return item.planned_date ? errors : { ...errors, planned_date: "Укажите план. дату" };
    }),
    [calcRows, calcBatchPurpose, calcPoint, calcDeadline, schema],
  );
  const calcSendRows = calcRows.filter((item) => !isBlankRow(item));

  async function submitCalc() {
    if (!calcPreview) {
      setCalcError("Сначала загрузите расчёт");
      return;
    }
    if (!calcDeadline) {
      setCalcError("Укажите срок закупки — без него заявки не создаются.");
      return;
    }
    if (!calcPoint) {
      setCalcError("Выберите склад — без него заявки не создаются.");
      return;
    }
    if (!calcBatchPurpose) {
      setCalcError("Выберите назначение — без него заявки не создаются.");
      return;
    }
    setCalcShowErrors(true);
    if (!calcSendRows.length) {
      setCalcError("Нет позиций для заявок.");
      return;
    }
    const bad = calcErrors.filter((rowErrors) => Object.keys(rowErrors).length).length;
    if (bad) {
      setCalcError(`${positionsWord(bad)} с ошибкой — исправьте отмеченные ячейки`);
      return;
    }
    setBusy(true);
    setCalcError("");
    setNotice("");
    try {
      const items = calcSendRows.map((item) => ({
        item_type: item.item_type,
        name: item.name,
        quantity: plainNumber(item.quantity),
        unit: item.unit,
        category: item.category || "Общепром",
        quality_document: item.quality_document,
        planned_date: item.planned_date || null,
        link: item.link || null,
        price: plainNumber(item.price) || null,
        price_with_vat: plainNumber(item.price_with_vat) || null,
      }));
      const result = await requestsApi.importCreate(
        {
          project: calcPreview.project,
          purpose: calcBatchPurpose,
          delivery_point: calcPoint,
          procurement_deadline: calcDeadline,
          items,
        },
        batchKey.current,
      );
      batchKey.current = crypto.randomUUID();
      const warningText = result.warnings.length ? ` Предупреждение: ${result.warnings.join("; ")}` : "";
      setNotice(`Создано заявок из расчёта: ${result.requests.length}. Закупщик увидит их после «В закупку» — в «Мои заявки».${warningText}`);
      setCalcText("");
      setCalcUrl("");
      setCalcWarnings([]);
      setCalcPreview(null);
      setCalcRows([]);
      setCreateMode("manual");
      await reload();
    } catch (reason) {
      setCalcError(reason instanceof UnknownResultError ? UNKNOWN_CREATE
        : reason instanceof Error ? reason.message : "Не удалось создать заявки");
    } finally {
      setBusy(false);
    }
  }

  /* ── Tables (shared DataTable): «Мои заявки» with the purchase columns, «Заявки» with every request column.
     RQ-14 (21.12.2026): one value per cell — Назначение, Тип, Ед. are columns of their own; numbers in Russian.
     The default set fits 1536 px; everything else is under «Колонки» and in the request window (RQ-10). ── */
  const mine = view === "mine";
  const today = shopNow();
  const handoffButton = (row: RequestListRow) => (
    <button type="button" className="secondary small" disabled={busy}
      onClick={(event) => { event.stopPropagation(); void handoff([row.id], false, undefined, versionOf(row)).catch(() => undefined); }}>В закупку</button>
  );
  const baseColumns: DataColumn<RequestListRow>[] = [
    { key: "legacy_id", title: "№", hint: "Номер заявки", value: (row) => row.legacy_id, render: (row) => <strong>{row.legacy_id}</strong> },
    // L21 (copy of production): one vocabulary — «Не передана в закупку» / «В закупке: не начата» / «Ждёт счёта» …,
    // never the server's «Новый» for two things (`requestStates`). A long state wraps inside its chip (1–2 lines).
    {
      // One line (coordinator on the copy of production: wrapped states made every row 48 px); the name gives the width.
      key: "stage", title: "Статус", value: (row) => requestStateText(row), filter: true,
      render: (row) => (
        <span className="procurement-stages">
          {requestStates(row).map((state, index) => (
            <span key={`${state.word}-${index}`} className={TONE_CLASS[state.tone]} style={ONE_LINE} title={stateTitle(row)}>{state.label}</span>
          ))}
        </span>
      ),
    },
    { key: "designation", title: "Номер назначения", value: (row) => row.designation, filter: true, hidden: true },
    // The request's date is in its ID (SM-20261221-41): the column is under «Колонки» to leave room for «Приоритет».
    { key: "created_at", title: "Дата запроса", value: (row) => formatDate(row.created_at), hidden: true },
    // L21: under «Колонки» in both lists so «Наименование» keeps ~320 px at 1536 (the window shows who filed it).
    { key: "initiator", title: "Инициатор", value: (row) => row.initiator, filter: true, hidden: true },
    // The name takes the free width and is the only column that wraps.
    { key: "name", title: "Наименование", value: (row) => row.name, wrap: true, grow: true, minWidth: 300 },
    { key: "item_type", title: "Тип", value: (row) => row.item_type, filter: true, hidden: true },
    { key: "design_article", title: "Артикул КД", value: (row) => row.design_article ?? "", hidden: true },
    { key: "purpose", title: "Назначение", value: (row) => row.purpose, hidden: true },
    // No «Цель» (owner, 16.10: «Убери „Цель закупки“») — the project, or the one the
    // designation starts with; the purpose stays in the hidden «Назначение», its number in «Номер назначения».
    { key: "project_reference", title: "Проект", value: (row) => projectLabel(row.project_reference || projectFromDesignation(row.designation)), filter: true },
    {
      key: "quantity", title: "Кол-во", value: (row) => Number(row.quantity), render: (row) => quantityText(row.quantity),
      exportValue: (row) => commaValue(row.quantity), numeric: true,
    },
    { key: "unit", title: "Ед.", value: (row) => row.unit, filter: true, width: 36 },
    // «Склад» visible by its short code (ЦАР / ЖУК); the address is in the tooltip, the window and «Склад (адрес)».
    {
      key: "delivery_point", title: "Склад", value: (row) => pointCode(row.delivery_point), filter: true,
      render: (row) => <span title={row.delivery_point}>{pointCode(row.delivery_point)}</span>,
    },
    { key: "delivery_address", title: "Склад (адрес)", value: (row) => pointLabel(row.delivery_point ?? ""), hidden: true },
    { key: "category", title: "Категория", value: (row) => row.category, filter: true, hidden: true },
    { key: "quality_document", title: "Док. качества", value: (row) => row.quality_document ?? "", hidden: true },
    // RQ-08 / L21: «Приоритет» now says how late («Просрочена на 29 дн.»), so the date itself is under «Колонки» and in the
    // window — the width goes to «Статус» and «Приоритет» on one line next to a 300 px name (copy of production, 22.12).
    { key: "procurement_deadline", title: "Срок закупки", value: (row) => formatDate(row.procurement_deadline), hidden: true },
    { key: "planned_date", title: "План. дата", value: (row) => formatDate(row.planned_date), hidden: true },
    // L21: an old request is always «Очень срочно» — overdue says how late; a closed one has no priority.
    {
      key: "priority", title: "Приоритет", filter: true,
      // filter by kind («Просрочена», «Срочно» …), sort by days late then urgency; the cell and Excel say the days
      value: (row) => requestPriorityGroup(row, today), sortValue: (row) => requestPrioritySort(row, today),
      exportValue: (row) => requestPriority(row, today).label,
      render: (row) => {
        const priority = requestPriority(row, today);
        return <span className={priority.tone ? TONE_CLASS[priority.tone] : undefined} style={ONE_LINE}>{priority.label}</span>;
      },
    },
    { key: "link", title: "Ссылка", value: (row) => row.link ?? "", render: (row) => (row.link ? <a href={row.link} target="_blank" rel="noreferrer" onClick={(event) => event.stopPropagation()}>ссылка</a> : ""), hidden: true },
    { key: "price_with_vat", title: "Цена с НДС", value: (row) => row.price_with_vat ?? "", render: (row) => formatNumber(row.price_with_vat, { digits: 2, minDigits: 2 }), exportValue: (row) => commaValue(row.price_with_vat), numeric: true, hidden: true },
    { key: "line_sum", title: "Сумма заявки", value: (row) => row.line_sum ?? "", render: (row) => formatNumber(row.line_sum, { digits: 2, minDigits: 2 }), exportValue: (row) => commaValue(row.line_sum), numeric: true, hidden: true },
    { key: "comment", title: "Комментарий", value: (row) => row.comment ?? "", wrap: true, hidden: true },
  ];
  const mineColumns: DataColumn<RequestListRow>[] = [
    ...baseColumns,
    // In the window; the list keeps the name readable at 1536 px.
    { key: "buyer", title: "Закупщик", value: (row) => row.buyer ?? "", hidden: true },
    { key: "supplier", title: "Поставщик", value: (row) => row.supplier ?? "", wrap: true, hidden: true },
    { key: "order_number", title: "№ заказа", value: (row) => row.order_number ?? "", hidden: true },
    { key: "expected_arrival", title: "Ожид. поставка", hint: "Ожидаемая дата поступления", value: (row) => formatDate(row.expected_arrival), wrap: true, width: 84, maxWidth: 96 },
    { key: "procurement_sum", title: "Сумма", value: (row) => row.procurement_sum ?? "", render: (row) => formatNumber(row.procurement_sum, { digits: 2, minDigits: 2 }), exportValue: (row) => commaValue(row.procurement_sum), numeric: true, hidden: true },
    // RQ-13: «В закупку» always visible in the row of a new request, not only under the mouse.
    { key: "actions", title: "", value: () => "", export: false, render: (row) => (row.status === "Новый" ? handoffButton(row) : null) },
  ];
  const allColumns: DataColumn<RequestListRow>[] = [
    ...baseColumns,
    {
      key: "actions",
      title: "",
      value: () => "",
      export: false,
      render: (row) => (
        <>
          {row.status === "Новый" && canHandoff && handoffButton(row)}
          {/* RQ-03: only where something is left to buy — the server says how much. */}
          {row.status === "В работе" && canRetransfer && row.retransfer_quantity && <button type="button" className="secondary small" disabled={busy} title={`В закупке: ${row.procurement_lines || "строк нет"}`} onClick={(event) => { event.stopPropagation(); void handoff([row.id], true, row).catch(() => undefined); }}>Повторно в закупку</button>}
        </>
      ),
    },
  ];

  /* RQ-10: the window may fix or withdraw a request of one's own, or any with «Заявки» on edit (the server checks). */
  const canChange = (row: RequestListRow) => mine || canAct(principal, "requests")
    || (Boolean(row.initiator_id) && row.initiator_id === principal.user.id);
  function requestChanged(changed: RequestListRow, message: string) {
    setNotice(message);
    setError("");
    // a withdrawn request moves to its place at the end — read the page again; an edit stays where it is
    if (mine && changed.status === "Новый") setMineRows((current) => current.map((item) => (item.id === changed.id ? { ...item, ...changed } : item)));
    else if (mine) void loadMine(0);
    else reload().catch(loadFailed); // the chips count it under another preset now
  }
  // RQ-13: what is still to be done with the new requests on screen.
  const waiting = (mine ? mineRows : []).filter((row) => row.status === "Новый").length;

  /* One search box: typing filters the rows on screen, «Найти»/Enter searches every request on the server. */
  const serverSearch = {
    onSearch: (query: string) => searchServer(query),
    searchLabel: view === "mine" ? "Искать во всех моих заявках" : "Искать среди всех заявок",
    searchPlaceholder: view === "mine" ? "Поиск по моим заявкам — «Найти» ищет во всех" : "Поиск по заявкам — «Найти» ищет во всех",
  };

  /** Переход в «Оформить заявку» без перезагрузки: приложение слушает popstate. */
  function openCreate() {
    const url = new URL(window.location.href);
    url.searchParams.set("section", "newrequest");
    window.history.pushState({}, "", url);
    window.dispatchEvent(new PopStateEvent("popstate"));
  }
  // RQ-09/RQ-11: the real number of requests, a dash while it is unknown (never a count of a failed load).
  const shownCount = loadError ? "—" : view === "mine" ? mineTotal : listPage ? listPage.all : "—";
  const listChips = view === undefined ? (
    <>
      <button type="button" className={`calendar-chip${listPreset ? "" : " active"}`} aria-pressed={!listPreset} onClick={() => choosePreset("")}>
        Все · {listPage && !loadError ? listPage.all : "—"}
      </button>
      {REQUEST_PRESETS.map((item) => (
        <button type="button" key={item.key} className={`calendar-chip${listPreset === item.key ? " active" : ""}`} aria-pressed={listPreset === item.key}
          title={`Строки со статусом: ${item.covers}`}
          onClick={() => choosePreset(listPreset === item.key ? "" : item.key)}>
          {item.label} · {listPage && !loadError ? listPage.counts[item.key] ?? 0 : "—"}
        </button>
      ))}
    </>
  ) : null;

  return (
    <section className="page">
      <header className="page-head">
        <h1>{TITLES[view ?? "all"]}</h1>
        {view !== "create" && <span className="page-count">{shownCount}</span>}
      </header>
      {loadError && <div className="error-banner" role="alert">{loadError} <button type="button" className="secondary small" onClick={() => searchServer(serverQuery)}>Повторить</button></div>}
      {error && <div className="error-banner" role="alert">{error}</div>}
      {notice && <div className="success-banner">{notice}</div>}
      {/* «Заявки» и «Мои заявки» — только список; новая заявка оформляется в своём разделе «Оформить заявку». */}
      <div className={view === "create" ? "single-layout" : "list-layout"}>
        {view !== "create" ? null : canEdit ? (
          <div className="panel request-form">
            <div className="panel-heading"><h2>Новая заявка</h2><span>* — обязательное поле; пустые поля сервер заполнит по умолчанию</span></div>
            <div className="seg-tabs mode-tabs" aria-label="Способ ввода">
              <button type="button" className={createMode === "manual" ? "on" : undefined} aria-pressed={createMode === "manual"} onClick={() => switchMode("manual")}>Вручную</button>
              <button type="button" className={createMode === "excel" ? "on" : undefined} aria-pressed={createMode === "excel"} onClick={() => switchMode("excel")}>Вставить из Excel</button>
              <button type="button" className={createMode === "calc" ? "on" : undefined} aria-pressed={createMode === "calc"} onClick={() => switchMode("calc")}>Из расчёта</button>
            </div>

            {createMode === "manual" && (
              <RequestFormV2
                schema={schema}
                seed={formSeed}
                onError={setError}
                onNotice={setNotice}
                onCreated={async (ids) => {
                  // RQ-13: a new request still has to be handed over — say where.
                  setNotice(ids.length === 1
                    ? `Создана заявка ${ids[0]}. Закупщик увидит её после «В закупку» — в «Мои заявки».`
                    : `Создано заявок: ${ids.length} (${ids.join(", ")}). Закупщик увидит их после «В закупку» — в «Мои заявки».`);
                  try {
                    await reload();
                  } catch (reason) {
                    setError(reason instanceof Error ? `Заявки созданы, но список не обновился: ${reason.message}` : "Заявки созданы, но список не обновился");
                  }
                }}
              />
            )}

            {createMode === "excel" && (
              <div className="import-panel">
                <p className="page-sub">
                  Заполните строки по шаблону ниже, скопируйте диапазон вместе со строкой заголовков и вставьте в поле — «Распознать».
                </p>
                <div className="rc-tpl-box">
                  <p className="page-sub">
                    Шаблон колонок заявки: со звёздочкой (*) — обязательные, остальные — по желанию.
                  </p>
                  <p className="chips">{TEMPLATE_HEADERS.join(" · ")}</p>
                  <div className="form-actions">
                    <button type="button" className="secondary small" onClick={() => void copyHeaders()}>Скопировать заголовки</button>
                    <button type="button" className="secondary small" onClick={downloadTemplate}>Скачать шаблон (.csv)</button>
                  </div>
                  {templateNote && <p className="page-sub">{templateNote}</p>}
                </div>
                <textarea
                  className="rc-tsv"
                  rows={4}
                  placeholder="Вставьте сюда диапазон из Excel (со строкой заголовков)…"
                  value={excelText}
                  onChange={(e) => setExcelText(e.target.value)}
                />
                <div className="form-actions">
                  <button type="button" className="secondary" onClick={recognizeExcel}>Распознать</button>
                </div>
                {excelError && <div className="error-banner" role="alert">{excelError}</div>}
              </div>
            )}

            {createMode === "calc" && (
              <div className="import-panel">
                <p className="page-sub">Вставьте ссылку на Google-таблицу расчёта — позиции листа ЗКП станут заявками.</p>
                <div className="form-grid">
                  <label className="wide">Ссылка на расчёт<input type="text" placeholder="https://docs.google.com/spreadsheets/d/…" value={calcUrl} onChange={(e) => { calcPreset.current = null; setCalcUrl(e.target.value); }} /></label>
                  <label>Назначение (на всю пачку) *
                    {calcCommercial
                      ? <select value={COMMERCIAL_PURPOSE} disabled title="Проект заказчика — назначение «Коммерческий проект»"><option>{COMMERCIAL_PURPOSE}</option></select>
                      : <select value={calcPurpose} onChange={(e) => setCalcPurpose(e.target.value)}>{schema?.purposes.map((item) => <option key={item} value={item}>{purposeText(item)}</option>)}</select>}
                  </label>
                  <label>Срок закупки (на всю пачку) *<input type="date" value={calcDeadline} onChange={(e) => setCalcDeadline(e.target.value)} /></label>
                  <label className="wide">Склад (куда доставить, на всю пачку) *<select value={calcPoint} onChange={(e) => setCalcPoint(e.target.value)}><option value="">Выберите склад</option>{schema?.delivery_points.map((item) => <option key={item} value={item}>{pointLabel(item)}</option>)}</select></label>
                </div>
                <div className="form-actions">
                  <button type="button" className="secondary" disabled={calcLoading} onClick={() => loadCalc()}>{calcLoading ? "Читаю…" : "Загрузить"}</button>
                </div>
                <details>
                  <summary>Сервер не читает Google? Вставить диапазон листа ЗКП вручную</summary>
                  <div className="form-grid">
                    <label>Проект
                      <ComboBox
                        aria-label="Проект"
                        options={(schema?.projects ?? []).map((number) => ({ value: number, label: number }))}
                        value={calcProject}
                        placeholder="№ проекта заказчика, например 591К.3"
                        onChange={setCalcProject}
                        onClear={() => setCalcProject("")}
                      />
                    </label>
                  </div>
                  <textarea
                    className="rc-tsv"
                    rows={4}
                    aria-label="Диапазон листа ЗКП"
                    placeholder="Вставьте сюда диапазон листа ЗКП (со строкой заголовков)…"
                    value={calcText}
                    onChange={(e) => setCalcText(e.target.value)}
                  />
                  <div className="form-actions">
                    <button type="button" className="secondary" onClick={recognizeCalc}>Распознать</button>
                  </div>
                </details>
                {calcError && <div className="error-banner" role="alert">{calcError}</div>}
                {/* Вне предпросмотра: в расчёте из одного расходника маркиратора позиций нет, а что не взято — видно. */}
                {calcWarnings.map((warning) => <p key={warning} className="page-sub" role="status">Предупреждение: {warning}</p>)}
                {calcPreview && (
                  <>
                    <p className="page-sub">Проект: <b>{calcPreview.project || "—"}</b> · Позиций: <b>{calcPreview.items.length}</b></p>
                    <div className="rg-bulk">
                      <label>Категория — всем<select defaultValue="" onChange={(e) => e.target.value && bulkApplyCategory(e.target.value)}><option value="">— всем —</option><option>Общепром</option><option>ИП</option><option>ОП</option></select></label>
                      <label>Документ по качеству — всем<select defaultValue="" onChange={(e) => e.target.value && bulkApplyQuality(e.target.value)}><option value="">— всем —</option><option>Да</option><option>Нет</option></select></label>
                      <label>План. дата — всем<input type="date" onChange={(e) => e.target.value && bulkApplyPlanned(e.target.value)} /></label>
                    </div>
                    <RequestGrid
                      positions={calcRows}
                      columns={CALC_COLUMNS}
                      schema={schema}
                      errors={calcShowErrors ? calcErrors : null}
                      sendCount={calcSendRows.length}
                      busy={busy}
                      onField={setCalcField}
                      onPaste={pasteIntoCalc}
                      onAdd={() => setCalcRows((current) => [...current, calcSeed()])}
                      onRemove={(index) => setCalcRows((current) => current.filter((_, i) => i !== index))}
                      onDuplicate={(index) => setCalcRows((current) => [...current.slice(0, index + 1), { ...current[index] }, ...current.slice(index + 1)])}
                      onSubmit={() => void submitCalc()}
                      removeLabel="Убрать"
                      limit={500}
                    />
                  </>
                )}
              </div>
            )}
          </div>
        ) : <div className="panel readonly-panel"><h2>Только просмотр</h2><p>У вас нет права создавать заявки.</p></div>}
        {view !== "create" && <div className="panel table-panel procurement-flat">
          <div className="panel-heading"><h2>{view === "mine" ? "Мои позиции" : "Все заявки"}</h2><span>{loadError ? "Список не загружен" : view === "mine" ? `Всего ${mineTotal}` : ""}</span></div>
          {view === "mine" && !mineLoading && !loadError && mineTotal === 0 && !serverQuery ? (
            <div className="procurement-empty">
              <span>Ваших заявок пока нет.</span>
              {canEdit && <button type="button" className="primary small" onClick={openCreate}>Оформить первую заявку</button>}
            </div>
          ) : view === "mine" ? (
            <>
            {waiting > 0 ? <div className="warning-inline" role="status">
              {waiting === 1 ? "1 заявка не передана в закупку" : `Не переданы в закупку: ${waiting}`} — закупщик увидит их после «В закупку». Щелчок по строке — исправить или отозвать.
            </div> : mineRows.length > 0 && <p className="page-sub">Щелчок по строке открывает заявку.</p>}
            <DataTable
              rows={mineRows}
              columns={mineColumns}
              rowKey={(row) => row.id}
              onRowClick={setOpenRow}
              rowTitle={(row) => (row.status === "Новый" ? "Открыть заявку — исправить или отозвать" : "Открыть заявку")}
              // «-v2» (21.12.2026): a layout saved before kept «Склад» hidden and the old columns shown — it starts anew.
              storageKey="requests-mine-v2"
              label="Мои заявки"
              exportName="Мои заявки"
              {...serverSearch}
              emptyText={mineLoading ? "Загружаю…" : loadError ? "Список не загружен — нажмите «Повторить»." : "Ваших заявок пока нет."}
            />
            </>
          ) : (
            <DataTable
              rows={rows}
              columns={allColumns}
              rowKey={(row) => row.id}
              onRowClick={setOpenRow}
              rowTitle={() => "Открыть заявку"}
              storageKey="requests-all-v2"
              label="Заявки"
              exportName="Заявки"
              {...serverSearch}
              chips={listChips}
              loading={listLoading && !rows.length}
              emptyText={loadError ? "Список не загружен — нажмите «Повторить»."
                : listPreset === "new" && !serverQuery ? "Новых заявок нет — всё передано в закупку." : "Ничего не найдено."}
              countText={(shown) => `Показано ${shown} из ${listPage?.total ?? rows.length}`}
              bulkActions={canHandoff ? [{
                label: "Перенести в закупку",
                disabled: (selected) => selected.length > HANDOFF_LIMIT || selected.some((row) => row.status !== "Новый"),
                run: (selected) => handoff(selected.map((row) => row.id)),
              }] : []}
            />
          )}
          {view === "mine" && mineRows.length < mineTotal && (
            <LoadMore busy={mineLoading} token={mineRows.length} onMore={() => void loadMine(mineRows.length)} />
          )}
          {view === undefined && listPreset && listPage && !rows.length && !listLoading && !loadError && listPage.all > 0 && (
            <div className="procurement-empty">
              <button type="button" className="secondary small" onClick={() => choosePreset("")}>Показать все {listPage.all}</button>
            </div>
          )}
          {view === undefined && listPage && rows.length < listPage.total && (
            <LoadMore busy={listLoading} token={rows.length} onMore={() => void loadMoreRequests()} />
          )}
        </div>}
      </div>
      {openRow && <RequestWindow key={openRow.id} row={openRow} schema={schema} canChange={canChange(openRow)} close={() => setOpenRow(null)} onChanged={requestChanged}
        onHandoff={mine || canHandoff ? (row) => handoff([row.id], false, undefined, versionOf(row)) : undefined} />}
    </section>
  );
}
