import { Fragment, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  assemblyApi,
  failureText,
  generatorDraftApi,
  harnessApi,
  kitsetsApi,
  referencesApi,
  techcardsApi,
  type AssemblyDraft,
  type GrapherImportResult,
  type KitComponentInput,
  type KitsetBom,
  type ProjectTechcard,
  type SharedContacts,
  type TerminalResolution,
} from "./api";
import { withMark } from "./crimpContact";
import { formatNumber } from "./format";
import {
  CRIMP_BOTH_,
  FOLD_STRIP_MM_,
  SHRINK_LEN_MM_,
  JACKET_SHRINK_LEN_MM_,
  JACKET_STRIP_MM_,
  SHIELD_METHOD_OPTIONS_,
  type ShieldMethod,
  shieldShare_,
  WRAP_SLOTS_,
  addEndpoint,
  applyGrapherGroups,
  autoPickTerminals,
  complexByHand,
  ensureSeparateLengths,
  savedComplex,
  cableRecFromFields,
  grapherHasCorrections,
  grapherLengthText,
  coaxDiaFromRecords,
  coaxFromFields,
  coaxLengthProblem,
  coaxRecordFields,
  emptyState,
  emptyRework,
  reworkTemplateFits,
  type ReworkState,
  initState,
  GEN_RULES_,
  makeGen,
  onCoaxConnChange,
  opFromFields,
  opOrderFromConfig,
  parseDecimal_,
  lengthValue_,
  KIT_NOT_IN_OPERATIONS_KEY_,
  restoreCoaxState,
  vswrModePatch_,
  sideRu_,
  endLetterRu_,
  endLettersAB_,
  withEndNames_,
  convertRules_,
  newMarkRows_,
  switchGenTab,
  withCoaxVswrFromConfig,
  coaxVswrControl_,
  OTK_SAMPLE_EVERY,
  otkControl_,
  withOtkFromConfig,
  type OtkMode,
  coaxVswrCustomer_,
  coaxVswrCustProblem,
  coaxVswrCustStricter,
  componentsVswrMax,
  COAX_VSWR_EVERY,
  type CoaxVswrCustForm,
  type CoaxVswrMode,
  syncCoverRow_,
  syncHsWithBraid_,
  cutterStrip_,
  numberRange_,
  terFromFields,
  twistPitchForZ0_,
  twistZ0_,
  setCableJacketShrink,
  setSplMethod,
  setTailMode,
  setWireCores,
  splMethodFromConfig,
  SPLICE_METHODS,
  tailModeOf,
  SPLICE_REST_,
  TAIL_STRIP_MM_,
  SPLICE_STRIP_MM_,
  updateEndpoint,
  updateWire,
  changeWireComp,
  wireDiaFromRecords,
  WIRE_DIA_MISSING_,
  WIRE_DIA_OLD_,
  REF_TUBE_,
  addHsRow,
  removeHsRow,
  setHsRow,
  COAX_MACHINES,
  COAX_PIN_COLLET,
  COAX_PIN_CRIMP,
  type CableRec,
  compMarkKey,
  type Comp,
  type Endpoint,
  type GenData,
  type GenState,
  type OpSpec,
  type OpTimes,
  type RulesChange,
  type Side, type WireEnd,
  type SpliceMethod,
  type Tab,
  type TailMode,
  type Tmpl,
  SLEEVE_KINDS_,
  type WrapKind,
  type CableJacketShrink,
  type WireEntry,
  sameWireEnd, type EndAttachment, type PhysicalTopology, type TubePlacement,
} from "./tcGenLogic";
import { lugArt, lugRecordsOf, lugCrimpOf, type LugRec } from "./tcGenLugs";
import { RouteEditor } from "./RouteEditor";
import { GenPfScheme, previewSummary, useBuildPreview, type BuildPreview } from "./GenPfScheme";
import { schemeArt } from "./routeCards";
import { deriveRoute, documentMinutes, parseRoute, routePayload, routeProblem, type Route, type RouteOp } from "./routeLogic";
import { ManualAssembly, ManualSummary, type KdOffer } from "./ManualAssembly";
import { AssemblyDrafts } from "./AssemblyDrafts";
import {
  MANUAL_MODE, cardCategory, cardLabel, emptyManual, fillKdCards, isEmptyManual, kdStale, kdSummary, kdVersionOf, manualConfig, manualFromConfig,
  manualProblem, proposeFromKd, selectBlock, type KdCard, type LibraryCard, type ManualState,
} from "./manualLogic";
import { ComplexCables } from "./ComplexCables";
import { KitComponentAdd } from "./KitComponentAdd";
import { CableCoreColors } from "./CableCoreColors";
import { CardSelect, CheckMark, Chip, Field, NumGuard, NumInput, NumNeed, Seg, ShieldSelect, Toggle, type CardOption, type NumFieldError } from "./GenControls";
import { TER_L_MINUS_HINT, TER_L_PLUS_HINT } from "./referenceLabels";
import { lMinusMissing, lMinusSuggestion, terChanges, terEditProblem, terLost, terNewFields, terSaved, terSavedText, withTerRecord } from "./terDbSave";
import { MarkTable, markPlan, markTotal } from "./GenMarkTable";
import { WireMarks } from "./GenWireMarks";
import { wireMarksFromDefaults, type WireMarkDefaults } from "./tcGenWireMarks";
import { DrawingButton, DrawingNoteView, configDrawingProblem } from "./GenDrawing";
import { TwistGroups } from "./GenTwistGroups";
import { PinoutBoard, PinoutChip, PinoutEditor, usePinHousings } from "./PinoutDiagram";
import type { SchemeInfo } from "./PinoutLinks";
import { GenDrawingPreview } from "./GenDrawingPreview";
import { planTwist } from "./twistGroups";
import {
  addBranch, assignPhysicalPin, autoFillPinout, confirmPinout, freeSide, pinFitWarnings, pinoutEnds, pinoutRecord, pinRouted, pinUnits, recolorWire, removeBranch, restorePinout, routingWarnings,
  rememberColor, resetCableCoreColors, setBranchMode, setCableCoreColors, setShieldTo, setCoreColor, setCoreNet, swapPins, syncRoutes, unassignPin, doublePin, undoublePin,
} from "./pinoutCheck";
import { setCustomColors } from "./wireColors";
import { GEN_STATE_KEY, genSnapshot, restoreFromSnapshot, restoreCoaxFromConfig, snapshotFromConfig, snapshotKitMatch, type GenSnapshot } from "./genBuildState";
import { copyMatchText, copySources } from "./genCopySource";
import { formConfig, rulesFromConfig, restorable, restoreCheck, restoreDistance, restoreNote, stateFromConfig } from "./genConfigRestore";
import { readDraft, writeDraft } from "./genDraft";
import { GeneratorDraftNote, useGeneratorDraft } from "./useGeneratorDraft";
import { GenChanges, GenCheckList, GenSteps, GenWindowHead, IssueWarningsWindow, type GenStep } from "./GenCheck";
import { acceptedEntries, acceptedFromDocument, blockingCount, collectChecks, openCount, severalRowsText, terminalWarnings, wiringWarnings, type Accepted, type AcceptedEntry, type AcceptedStamp, type CheckItem, type CheckTarget, type PreviewChange } from "./tcGenCheck";
import { formatServerMoment } from "./serverTime";
import { useOwnTimers } from "./ownTimers";
import { PageWindow } from "./PageWindow";
import { DataTable, type DataColumn } from "./DataTable";
import { etkRouteOf } from "./etkRoute";
import { assignPinJoined, joinSplice, leaveJoin, renameSplice, setTail } from "./tcGenSplices";
import { PinoutTable, TopologyMaterialSelect, TopologyTubes, type MaterialOption, PinEndLetter } from "./PinoutTable";
import { WrapTable } from "./WrapTable";
import { HOUSING_ROLES_, housingRows_, rmConn_, type HousingPart, type HousingRole } from "./tcGenHousing";
import { copyEndpoint_, nextDesignations_, rangeText_, type PotState } from "./tcGenGroups";
import { laceEnds_, laceDefault_, lacePlaces_, laceThread_, laceTut_, laceTutLen_, laceTutRows_, threadRows_, type LaceEnd, type LaceState } from "./tcGenTrunk";
import { CoaxCableCardField, CoaxLength, CoaxMarking, CoaxReseed } from "./GenCoaxSettings";
import { coaxReseedPatch, coaxSerialPatch } from "./tcGenLogic";
import { NO_ARCHIVED, archivedSetOf, keptArchivedCodes, keptOfDocument, withoutArchived, type ArchivedSet } from "./archivedRefs";
import { markingApi } from "./markingApi";
import { applyEnd, firstFreePin, pinConns, pinRows, pinSummary, quickPins, spliceLines } from "./tcGenPinTable";
import { useTerminalPairs } from "./useTerminalPairs";
import { coaxCoverLengths, coaxSerialKb, coaxSerialText, type CoaxLabelProfile, MARK_KIND_DEFAULT, markIsTube, markSpecs, markMatsFromRecords, offeredMarkMats, markRowsByConnectors, markRowsFromHarness, markTargets, mergeMarkRows, seedMarks, type MarkPrinter } from "./tcGenMarks";

/** library — карточки библиотеки операций целиком (код, сторона, нормы) для «Ручной сборки». */
type Refs = Pick<GenData, "templates" | "ops" | "terRecords" | "coaxRecords" | "wireDia" | "coaxCableDia" | "markMats" | "cableRecords" | "lugRecords" | "coaxCards"> & { library: LibraryCard[]; archived: ArchivedSet };

const EMPTY_REFS: Refs = { templates: [], ops: [], terRecords: [], coaxRecords: [], wireDia: null, coaxCableDia: null, markMats: [], cableRecords: [], lugRecords: [], coaxCards: [], library: [], archived: NO_ARCHIVED };
const OTK_OPTIONS = [["all", "Каждое изделие"], ["batch", "1 шт. на партию"], ["sample", "1 из N"], ["none", "Без проверки"]] as const;
const COAX_VSWR_OPTIONS = [["all", "Каждое изделие"], ["sample", "Выборочно"], ["none", "Не проверять"]] as const;
const TABS: Array<[Tab, string]> = [["inter", "Межплатная"], ["complex", "Сложная сборка"], ["coax", "КОАКС"], ["manual", "Ручная сборка"], ["rework", "Доработка давальческого изделия"]];
const WRAP_KINDS: Array<[WrapKind, string]> = [
  ["tape", "Лента поверх — последней операцией"], ["braid", "Оплётка, трубка ПВХ, гофра — до обжима контактов"], ["under", "Лента под оплётку — слоем ниже"],
];
const MEASURE_MODES = [
  ["inner", "Между разъёмами", "+L+"], ["outer", "От краёв разъёмов", "−L−"], ["cut", "Длина реза по КД", "без припуска"],
] as const;
/** Подсказка к нормам терминала в карточке разъёма (шаг — без подсказки). */
const TER_HINT: Partial<Record<"lPlus" | "lMinus" | "step", string>> = { lPlus: TER_L_PLUS_HINT, lMinus: TER_L_MINUS_HINT };
const OP_TIMES = [["tPrep", "Подготовка", "Подготовка, сек"], ["tOp", "На штуку", "Операция, сек/шт"], ["tMachine", "Машинное", "Машинное, сек/шт"]] as const;

/** Состав вне операций (b9, 17.12): контакты и провода, затем прочие строки (трубки, корпуса, материалы) — все до сборки,
 *  каждая принимается на «Проверке» с причиной и остаётся в build_config (`kitNotInOperations`). */
/** Окно «Перевести на новые правила» (1462): что, было, станет. */
const RULES_COLUMNS: DataColumn<RulesChange & { n: number }>[] = [
  { key: "what", title: "Что", value: (row) => row.what, wrap: true },
  { key: "before", title: "Было", value: (row) => row.before || "—", wrap: true },
  { key: "after", title: "Станет", value: (row) => row.after || "—", wrap: true },
];
const RULES_LINE_STYLE = { fontSize: 12.5, color: "var(--muted-foreground)" } as const;
/** «Копировать разъём…» (G3): ссылка справа в шапке разъёма и полоса с числом копий (styles.css вне задачи — стиль здесь). */
const COPY_OPEN_STYLE = { marginLeft: "auto", whiteSpace: "nowrap" } as const;
/** Норма сечения словами ответа сервера: запись справочника; высота вне таблицы контакта — с её пометкой («расчётная: … +10 % …»), той же, что в «Проверке» и в ЭТК; нет ни той ни другой —
 *  «нет нормы» и причина. Усилие отрыва у расчётной высоты взято у других контактов, а пометки о нём в ответе нет — здесь его не пишем. */
function sectionNorm(item: TerminalResolution["by_section"][number]): string {
  if (item.found) return `${item.applicator || "аппл. —"}, h=${withMark(item.crimp_height || "—", item.note)}${item.pull_force ? `, F=${item.pull_force}` : ""}${item.range_only ? " (по вилке)" : ""}`;
  if (item.crimp_height && !item.gap) return `${item.applicator ? `${item.applicator}, ` : ""}h=${withMark(item.crimp_height, item.note || "расчётная: нет в таблице производителя")}`;
  return `нет нормы${item.gap ? `: ${item.gap}` : ""}`;
}

const COPY_STRIP_STYLE = { display: "flex", flexWrap: "wrap", alignItems: "end", gap: "8px 10px", padding: "8px 10px", border: "1px solid var(--border)",
  borderRadius: 8, background: "color-mix(in srgb, var(--primary) 4%, var(--card))" } as const;

const kitOutside = (check: { unusedKit?: string[]; unusedOther?: string[] }) => [...(check.unusedKit || []), ...(check.unusedOther || [])];

function plural(n: number, one: string, few: string, many: string) {
  const d = n % 10, dd = n % 100;
  return d === 1 && dd !== 11 ? one : d >= 2 && d <= 4 && (dd < 12 || dd > 14) ? few : many;
}

function badgeCls(t: string) {
  const lc = (t || "").toLowerCase();
  if (lc.includes("провод") || lc.includes("wire") || lc.includes("кабель")) return "badge-wire";
  if (lc.includes("терминал") || lc.includes("terminal") || lc.includes("контакт")) return "badge-term";
  if (lc.includes("соед") || lc.includes("conn") || lc.includes("разъ") || lc.includes("корпус")) return "badge-conn";
  return "badge-other";
}

/* Справочники генератора (БД.ОП, БД.ТЕР, БД.КОАКС, СПР.КАБ, шаблоны) — одни на все сборки: читаются один раз за
   сессию страницы, переключение КБ и вкладок их не перечитывает. После правки справочника — `loadRefs(true)`. */
let refsCache: Promise<Refs> | null = null;
/** Тесты: каждый тест подменяет справочники своими — кэш сбрасывается после теста (src/test/setup.ts). */
export function resetGeneratorRefs() { refsCache = null; }

const isPlainObject = (value: unknown): value is Record<string, unknown> => !!value && typeof value === "object" && !Array.isArray(value);
/** Поле черновика той же формы, что у пустой формы: список — списком, вложенный объект — объектом (null допустим ниже верхнего
 *  уровня: необязательные части вроде `topology`). Лишние и отсутствующие поля не мешают: недостающее верхнего уровня берётся
 *  из засева, вложенное старые черновики тоже не несут (форма его достраивает) — что из этого ломает расчёт, ловит пробная сборка. */
function sameShape(ref: unknown, value: unknown, depth: number): boolean {
  if (value === undefined) return true;
  if (Array.isArray(ref)) return Array.isArray(value);
  if (!isPlainObject(ref)) return true;
  if (value === null) return depth > 0;
  if (!isPlainObject(value)) return false;
  return depth >= 2 || Object.keys(ref).every((key) => !(key in value) || sameShape(ref[key], value[key], depth + 1));
}

/** Черновик формы годен для открытия (e4, 17.12: старый или битый черновик в браузере ронял весь раздел «Генератор»).
 *  false — неверная форма (не та, что у пустой формы: `initState`, пустая ручная сборка; разъём или провод без ключей) —
 *  черновик отбрасывается. "error" — форма верная, но генератор по нему не посчитал сборку (ошибка генератора — 1462): черновик
 *  не удаляется, а откладывается. Ошибка схемы при топологии — не поломка: её форма показывает сама. */
export function draftUsable(D: GenData, value: { S?: unknown; manual?: unknown; terEdits?: unknown; coaxAdd?: unknown; accepted?: unknown }): boolean | "error" {
  if (!isPlainObject(value) || !isPlainObject(value.S)) return false;
  if (!sameShape(initState(D), value.S, 0) || !sameShape(emptyManual(), value.manual, 0)) return false;
  if (!isPlainObject(value.terEdits) || !isPlainObject(value.coaxAdd) || (value.accepted != null && !isPlainObject(value.accepted))) return false;
  const S = value.S as GenState;
  if (!S.endpoints.every((ep) => isPlainObject(ep) && typeof ep.id === "string" && (ep.side === "A" || ep.side === "B"))) return false;
  if (!S.wires.every((w) => isPlainObject(w) && typeof w.idx === "number")) return false;
  try {
    const gen = makeGen(D, S);
    try {
      if (!gen.topologyProblems_().length) { gen.getActiveOps(); gen.buildConfig(); }
    } catch (reason) {
      if (!S.topology) throw reason;
    }
    pinoutEnds(gen, S);
  } catch {
    return "error";
  }
  return true;
}

/** Тесты: справочники генератора так, как их читает форма. */
export const generatorRefs = (force = false) => loadRefs(force);

function loadRefs(force = false): Promise<Refs> {
  if (!refsCache || force) refsCache = readRefs();
  return refsCache;
}

async function readRefs(): Promise<Refs> {
  const safe = <T,>(promise: Promise<T>, fallback: T) => promise.catch(() => fallback);
  const noRecords = { metadata: null, columns: [], records: [] };
  const [templates, op, ter, coax, wireDia, kabCoax, mat, prov, coaxCards] = await Promise.all([
    // Весь справочник, архив тоже: пересборка старой ЭТК не теряет операцию и её время (отбор для нового — `withoutArchived`).
    safe(techcardsApi.templates(true), { items: [] }),
    safe(referencesApi.techOperations("op", "", 5000, false, true), noRecords),
    // БД.ТЕР целиком — «Терминалы» и «Наконечники» (с 0165 — отдельные базы): контакты ищутся по артикулу среди всех строк
    // листа, как до разделения; наконечник — строка с `ter_kind` "lug" (lugRecordsOf).
    // «В архив» (L15b): записи баз — с архивными, после действующих: что уже называет архивную, находит её как раньше, а при
    // одинаковом артикуле первой находится действующая; в выбор для нового архивные не идут (`archived` у трубок и наконечников).
    safe(referencesApi.techOperations("ter", "", 5000, true, true), noRecords),
    safe(referencesApi.techOperations("coax", "", 5000, false, true), noRecords),
    safe(referencesApi.wireDia(), { columns: [], series: [], records: [] }),
    safe(referencesApi.coaxDia(), noRecords),
    safe(referencesApi.techOperations("mat", "", 5000, true, true), noRecords),
    // БД.ПРОВ: число жил, цвета жил по порядку и экран кабеля — для распиновки и операций с оболочкой. Весь лист —
    // монтажные и базы кабелей (коаксиальные, многожильные, LAN); вид кабеля — `cable_kind` строки.
    safe(referencesApi.techOperations("prov", "", 5000, true, true), noRecords),
    safe(referencesApi.coaxCards(), { cards: [] }),
  ]);
  return {
    templates: (templates?.items || []).map((item): Tmpl => ({ id: item.id, title: item.title, category: item.category })),
    library: (templates?.items || []).map((item): LibraryCard => ({
      id: item.id, code: item.code || "", title: item.title, name: item.name || "", category: item.category,
      norms: item.norms, first_step: item.first_step,
    })),
    ops: (op?.records || []).map((record) => opFromFields(record.fields)),
    terRecords: (ter?.records || []).map((record) => ({ ...terFromFields(record.id, record.fields), ...(record.archived ? { archived: true } : {}) })).filter((record) => record.article),
    coaxRecords: (coax?.records || []).map((record) => coaxFromFields(record.fields)),
    wireDia: wireDiaFromRecords((wireDia?.records || []).map((record) => record.fields)),
    coaxCableDia: coaxDiaFromRecords((kabCoax?.records || []).map((record) => record.fields)),
    markMats: [...markMatsFromRecords((mat?.records || []).filter((record) => !record.archived).map((record) => record.fields)),
      ...markMatsFromRecords((mat?.records || []).filter((record) => record.archived).map((record) => record.fields)).map((item) => ({ ...item, archived: true }))],
    cableRecords: (prov?.records || []).map((record) => cableRecFromFields(record.fields || {}, record.cable_kind)).filter((record): record is CableRec => !!record),
    lugRecords: lugRecordsOf(ter?.records),
    coaxCards: coaxCards?.cards || [],
    archived: archivedSetOf(templates?.items || [], op?.records || []),
  };
}

/** Время, введённое технологом, привязано к операции: на чём она делается и сколько (ключ операции идёт по стороне, а не по
 *  разъёму или трубке — сменился разъём, терминал или число «× N», это уже другая работа). Прочие правки отпечаток не меняют. */
type StampedTimes = OpTimes & { fp?: string };
export function opFingerprint(spec: OpSpec, endpoints: Endpoint[]): string {
  const ends = [...new Set([spec.epId, ...(spec.epIds || []), ...(spec.crimpEpIds || []), ...(spec.crimpEpIdsB || [])].filter((id): id is string => !!id))]
    .map((id) => { const ep = endpoints.find((item) => item.id === id); return [id, ep?.connId, ep?.termId, ep?.method, ep?.double]; });
  return JSON.stringify([spec.label, ends, spec.units, spec.stripCount, spec.tutCount, spec.wireUnits, spec.potEnds, spec.lugEnds, spec.cutUnits,
    spec.parts?.map((part) => [part.art, part.qty]), spec.machine]);
}

/** Правка состава КБ из генератора: добавить строку технолога, убрать её, отдать новый состав наверх. */
export type KitEdit = {
  add: (row: KitComponentInput) => Promise<{ bom: KitsetBom; note: string }>;
  remove: (art: string) => Promise<KitsetBom>;
  apply: (bom: KitsetBom) => void;
};

/**
 * Генератор техкарт — порт формы SUPPLYMAP TcGenInline.html. Собирает тот же config, что уходил в
 * portalTechmapGenerate, и отдаёт его в `onBuild` (→ POST /api/techcards/projects/{id}/build).
 * Данные — `portalTcGenData` → `tcLoadBomFromKit`: состав сборки из набора проекта и строки листа КБn расчёта
 * (`kit`, GET /api/techcards/kitsets/{project}/bom/{index}); нет набора — ошибка вместо формы (`kitError`).
 */
export function TcGenerator({ card, kit, kitError, busy, onBuild, onDiscard, onConfig, builtId: builtProp, onBuiltChange, userId, onOpenDrawing, kitEdit, buildPreview, canIssue = true, onReload, onDirtyChange }: {
  card: ProjectTechcard;
  kit?: KitsetBom | null;
  kitError?: string;
  busy: boolean;
  /** draftId — «Ручная сборка» открыта из черновика с чертежа: сборка завершает его. generatorOrigin — типовая сборка,
      из которой «Поправить вручную» сделало эту ручную (сервер сверяет с ней правки технолога). mode — «draft»: только
      сохранить черновик ЭТК; «issue»: выпустить (черновик — ревизия 1, выданная — ревизия N+1). Отказ — исключением. */
  /** accepted — принятое как есть на «Проверке» ({key, text, reason}; кто и когда — ставит сервер). */
  onBuild: (config: Record<string, unknown>, draftId?: string, generatorOrigin?: Record<string, unknown>, mode?: "draft" | "issue", accepted?: AcceptedEntry[]) => Promise<boolean | void> | boolean | void;
  onDiscard: () => Promise<void> | void;
  onConfig?: (config: Record<string, unknown>) => void;
  /** Собранный по черновику, но ещё без урока: живёт у владельца вкладок, чтобы переживать переход на «ТК КБn». */
  builtId?: string;
  onBuiltChange?: (draftId: string) => void;
  /** Пользователь: рабочее состояние формы сохраняется черновиком за ним, проектом и КБ (useGeneratorDraft). */
  userId?: string;
  /** «Открыть чертёж» после «Построить чертёж» — вкладка «Чертёж КБn» карточки проекта. */
  onOpenDrawing?: () => void;
  /** Право дописать комплектующее в состав КБ (правка «Проектов»): `apply` отдаёт новый состав владельцу `kit`. */
  kitEdit?: KitEdit;
  /** Схема ПФ как в собранной ЭТК: сервер собирает ЭТК из формы без записи (…/build/preview); нет — карточки генератора. */
  buildPreview?: BuildPreview;
  /** Право выпустить ЭТК («Техкарты проектов» — правка): без него шаг «Выпуск» только сохраняет черновик. */
  canIssue?: boolean;
  /** «Открыть свежую ЭТК» после отказа «ЭТК изменилась»: карта перечитывается, форма остаётся. */
  onReload?: () => Promise<void> | void;
  /** Окну: есть ли ввод, который может пропасть при закрытии. Форма сама пишется черновиком (браузер, сервер), поэтому —
   *  только когда черновик не сохранился (конфликт вкладок или устройств). */
  onDirtyChange?: (dirty: boolean) => void;
}) {
  const [refs, setRefs] = useState<Refs | null>(null);
  const [S, setS] = useState<GenState>(emptyState);
  const [complexTopology, setComplexTopology] = useState<PhysicalTopology | undefined>(undefined);
  const [status, setStatus] = useState<{ text: string; error: boolean }>({ text: "", error: false });
  const [grapher, setGrapher] = useState<{ data: GrapherImportResult; pick: number } | null>(null);
  const [terEdits, setTerEdits] = useState<Record<string, Record<string, string>>>({});
  const [terNorms, setTerNorms] = useState<Record<string, TerminalResolution | null>>({});
  // Итог «Записать в БД» у кнопки разъёма: записано / ошибка (введённое тогда остаётся в полях).
  const [terNotes, setTerNotes] = useState<Record<string, { text: string; error: boolean; busy: boolean }>>({});
  const [coaxAdd, setCoaxAdd] = useState<Record<string, Record<string, string>>>({});
  // Распиновка: раскрытые после проверки панели разъёмов.
  const [pinOpen, setPinOpen] = useState<Record<string, boolean>>({});
  // Шаги «Исходные данные → Проверка → Выпуск» (аудит 09.12, очередь 9): вопросы окнами браузера и «Создать без них»
  // стали строками шага «Проверка»; принятое как есть (с причиной) живёт в черновике формы и уходит в ЭТК
  // (`accepted_warnings`: кто и когда ставит сервер).
  const [step, setStep] = useState<GenStep>("input");
  const [accepted, setAccepted] = useState<Accepted>({});
  const [stamps, setStamps] = useState<Record<string, AcceptedStamp>>({});
  // Кто и когда принял — из записанной ЭТК; после сохранения или выпуска карта приходит новая — подпись с ней.
  useEffect(() => { setStamps(acceptedFromDocument(card.document).stamps); }, [card.document]);
  // «Выпустить…» при непринятых предупреждениях — окно с ними и одной причиной.
  const [issueAsk, setIssueAsk] = useState<CheckItem[] | null>(null);
  // Отказ сервера при сохранении/выпуске — блокирующая строка «Проверки» (конфликт версий — с «Открыть свежую ЭТК»).
  const [failure, setFailure] = useState<{ text: string; conflict: boolean } | null>(null);
  const [fixTarget, setFixTarget] = useState<CheckTarget | null>(null);
  // Неверные числа в полях формы (NumInput): «Создать» не собирает ЭТК, пока они есть.
  const numErrors = useRef(new Map<string, NumFieldError>()).current;
  // Поле, на которое указала проверка «Создать» (пустая длина): красная рамка до первой правки формы.
  const [needField, setNeedField] = useState("");
  const [pinFocus, setPinFocus] = useState("");
  useEffect(() => {
    if (!pinFocus) return;
    const panel = document.getElementById(`pinout-${pinFocus}`) ?? document.getElementById(`pinout-table-${pinFocus}`);
    panel?.scrollIntoView?.({ block: "center" });
    panel?.querySelector("input")?.focus({ preventScroll: true });
    setPinFocus("");
  }, [pinFocus]);

  useEffect(() => { void loadRefs().then(setRefs); }, []);

  // Прокрутка и фокус после отрисовки, подбор формы по сборке. Черновика здесь нет: его пишет `useGeneratorDraft`, и при уходе тоже.
  const timers = useOwnTimers();
  // «Исправить…» на «Проверке»: форма снова на экране — поле, о котором строка, в центре и в фокусе.
  useEffect(() => {
    if (!fixTarget || step !== "input") return;
    const target = fixTarget;
    setFixTarget(null);
    if (target.kind === "pinout") { setPinFocus(target.id); return; }
    const selector = target.kind === "field" ? `.tcgen [aria-label="${CSS.escape(target.label)}"]`
      : target.kind === "card" ? `.tcgen select[aria-label="${CSS.escape(`Карточка: ${target.label}`)}"]`
        : target.kind === "time" ? `.tcgen input[aria-label="${CSS.escape(`Операция, сек/шт: ${target.label}`)}"]`
          : target.kind === "route" ? ".tcgen .route-editor" : ".tcgen .gen-main";
    timers.frame(() => {
      const element = document.querySelector<HTMLElement>(selector);
      element?.scrollIntoView?.({ block: "center" });
      if (element && element.matches("input, select, textarea, button")) element.focus({ preventScroll: true });
    });
  }, [fixTarget, step]);

  // Профили этикеток маркиратора ОБ.102 для «Заводского номера на изделии»: длина этикетки вдоль кабеля — ширина профиля.
  const [labelProfiles, setLabelProfiles] = useState<{ list: CoaxLabelProfile[] | null; error: string }>({ list: null, error: "" });
  const coaxTab = S.tab === "coax";
  useEffect(() => {
    if (!coaxTab) return;
    const controller = new AbortController();
    markingApi.machines(controller.signal).then((catalog) => {
      const list = catalog.machines.filter((machine) => machine.inventory_number === "ОБ.102").flatMap((machine) => machine.profiles)
        .map((profile) => ({ id: profile.id, name: profile.name, lengthMm: profile.geometry.width_mm }));
      setLabelProfiles({ list, error: list.length ? "" : "Нет профилей этикеток ОБ.102 — заведите их в «Маркировка»." });
    }).catch((reason) => {
      if (!controller.signal.aborted) setLabelProfiles({ list: [], error: reason instanceof TypeError ? "Нет связи с ERP — профили этикеток не загрузились."
        : "Профили этикеток не загрузились — откройте вкладку ещё раз или выберите профиль позже." });
    });
    return () => controller.abort();
  }, [coaxTab]);

  // Карточки операций для выбора: русское название (с стороной), код — вторым планом; по категориям, «Прочее» — в конце.
  const cards = useMemo(() => {
    const byId = new Map<string, CardOption>();
    const groups = new Map<string, CardOption[]>();
    for (const card of refs?.library || []) {
      const option = { id: card.id, label: cardLabel(card), code: card.code || "" };
      byId.set(card.id, option);
      const category = cardCategory(card);
      groups.set(category, [...(groups.get(category) || []), option]);
    }
    const sorted = [...groups.entries()].sort(([a], [b]) => (a === "Прочее" ? 1 : b === "Прочее" ? -1 : a.localeCompare(b, "ru")));
    return { byId, groups: sorted };
  }, [refs]);

  const manualIds = useMemo(() => new Set((kit?.components || []).filter((item) => item.manual).map((item) => item.id)), [kit]);
  const kitTitles = useMemo(() => new Map((kit?.components || []).map((item) => [item.id, { title: item.title || "", hint: item.title_hint || "" }])), [kit]);
  const components = useMemo<Comp[]>(() => (kit?.components || []).map((item) => ({
    id: item.id, type: item.type || "", name: item.name || "", art: item.art || "", ...(item.title ? { title: item.title } : {}), kd: item.kd || "", qty: item.qty,
    ...("unit" in item && typeof item.unit === "string" ? { unit: item.unit } : {}),
    ...(item.link ? { link: item.link } : {}),
  })), [kit]);
  // tcLoadBomFromKit: «Кол-во» — тираж сборки, партию генератор берёт отсюда.
  const assemblyInfo = useMemo<Record<string, string>>(() => ({
    "Индекс": kit?.index || "", "Наименование": kit?.name || "", "Кол-во": kit?.run || "",
  }), [kit]);
  const kept = useMemo(() => keptOfDocument(card.document as Parameters<typeof keptOfDocument>[0]), [card.document]);
  const available = useMemo(() => withoutArchived(refs || EMPTY_REFS, kept), [refs, kept]);
  const D: GenData = useMemo(() => ({
    ...available, components, assemblyInfo, projectNo: card.project, itemIndex: card.item_index, partQty: Number(kit?.part_qty) || 1, calcOps: kit?.calc_ops || [],
  }), [available, components, assemblyInfo, kit, card.project, card.item_index]);
  // Свои цвета жил карты (S.colorHex) нужны всем рисовальщикам по названию: схема, чертёж, ЭТК.
  setCustomColors(S.colorHex);
  const gen = useMemo(() => makeGen(D, S), [D, S]);
  // Буква конца в заголовках и подписях формы — по правилам самой карты (правила 7 — «Б», выданная по прежним — «В»);
  // ключи «А1/В1» остаются sideRu_.
  const lettersAB = endLettersAB_(S);
  const endRu = (side: string) => endLetterRu_(side, lettersAB);
  /** Операция с прежними буквами концов в названии — для отпечатка введённого времени: перевод карты на правила 7 меняет в
   *  названии только букву («В1» → «Б1»), работа та же, время остаётся. Сборка с прежними буквами — только когда она нужна. */
  const sameLetters = useMemo(() => {
    let plain: Map<string, OpSpec> | null = null;
    return (spec: OpSpec): OpSpec => {
      if (!lettersAB) return spec;
      plain ??= new Map(makeGen(D, S, { oldLetters: true }).getActiveOps().map((op) => [op.opKey, op]));
      const own = plain.get(spec.opKey);
      return own ? { ...spec, label: own.label, was: own.was } : spec;
    };
  }, [D, S, lettersAB]);
  // Схема и таблица распиновки берут букву отсюда; функция та же, пока правила карты те же (строки таблицы — memo).
  const pinEndLetter = useMemo(() => (side: Side) => endLetterRu_(side, lettersAB), [lettersAB]);
  // Карта по прежним правилам: предложение перевода — только когда перевод что-то меняет (ревью 1495: версия 2 без разницы — без окна).
  // Считается при открытии карты и смене версии правил, не на каждой правке формы: две полные сборки на каждый ввод тормозили форму.
  const genRef = useRef(gen);
  genRef.current = gen;
  const rulesChange = useMemo(() => ((S.tab === "inter" || S.tab === "complex") && !!card.document?.build_config && genRef.current.rulesBehind_()
    ? genRef.current.rulesDiff_().length > 0 : false), [S.tab, S.genRules, card.document, D]);
  const compiled = useMemo(() => {
    const problems = gen.topologyProblems_();
    try {
      if (problems.length) throw new Error(problems.join("\n"));
      return { ops: gen.getActiveOps(), config: gen.buildConfig(), cut: gen.cutLengthInfo(), problems };
    } catch (reason) {
      if (!S.topology) throw reason;
      return { ops: [] as OpSpec[], config: {} as Record<string, unknown>,
        cut: { sharedLength: 0, tone: "none" as const, formula: "", value: "" },
        problems: problems.length ? problems : [reason instanceof Error ? reason.message : "Не удалось рассчитать сборку"] };
    }
  }, [gen, S.topology]);
  const topologyProblems = compiled.problems;
  const topologyInvalid = topologyProblems.length > 0;

  // «Ручная сборка»: свой список операций живёт отдельно от формы кабелей — переключение вкладок его не теряет.
  // Режим запоминается за КБ: карта, собранная вручную, открывается на этой вкладке со своим списком и схемой.
  const [manual, setManual] = useState<ManualState>(emptyManual);
  const savedManual = (card.document?.build_config as { mode?: unknown } | undefined)?.mode === MANUAL_MODE;
  const issuedCard = card.status === "Выдана";
  // Черновик формы (владелец 10.10): переключение вкладок карточки и КБ размонтирует генератор — введённое не теряется.
  const draftValue = useMemo(() => ({ S, manual, terEdits, coaxAdd, complexTopology, accepted }), [S, manual, terEdits, coaxAdd, complexTopology, accepted]);
  const dirtyReport = useRef(onDirtyChange);
  dirtyReport.current = onDirtyChange;
  const draft = useGeneratorDraft({ user: userId, project: card.project, index: card.item_index, document: card.document, value: draftValue,
    validate: (value) => draftUsable(D, value),
    format: { write: writeDraft, read: readDraft },
    apply: (value) => { setS(value.S); setManual(value.manual); setTerEdits(value.terEdits); setCoaxAdd(value.coaxAdd); setComplexTopology(value.complexTopology); setAccepted(value.accepted ?? {}); } });

  useEffect(() => { dirtyReport.current?.(draft.status.kind === "error"); }, [draft.status.kind]);

  // «Черновики с чертежей» по позиции: список читается один раз за карту и после загрузки/сборки; открытый черновик
  // (draftId) уходит в сборку, собранный (builtId) ждёт «Что поправили и почему».
  const [drafts, setDrafts] = useState<{ items: AssemblyDraft[]; error: string }>({ items: [], error: "" });
  const [draftId, setDraftId] = useState("");
  const errorBanner = useRef<HTMLDivElement>(null);
  useEffect(() => { if (status.error && status.text) errorBanner.current?.scrollIntoView?.({ block: "nearest" }); }, [status]);
  const [builtOwn, setBuiltOwn] = useState("");
  const builtId = builtProp ?? builtOwn;
  const setBuiltId = (id: string) => { setBuiltOwn(id); onBuiltChange?.(id); };
  const reloadDrafts = (live: () => boolean = () => true) =>
    assemblyApi.drafts(card.project, card.item_index)
      .then((result) => { if (live()) setDrafts({ items: result?.items ?? [], error: "" }); })
      .catch((reason) => { if (live()) setDrafts({ items: [], error: reason instanceof Error ? reason.message : "Черновики не прочитаны" }); });
  useEffect(() => {
    let alive = true;
    setDraftId(""); setDrafts({ items: [], error: "" });
    void reloadDrafts(() => alive);
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [card.project, card.item_index]);

  // «Предложить из КД»: чертёж жгута позиции (есть ли он и его версия) читается один раз за карту при открытии «Ручной
  // сборки»; предложение — схема из КД (`derived`) с версией, сводка считается по текущей схеме мастера.
  const harnessKey = `${card.project}::${card.item_index}`;
  const [drawing, setDrawing] = useState<{ key: string; version: string | null; error: string } | null>(null);
  const [kdBusy, setKdBusy] = useState(false);
  const [kdProposal, setKdProposal] = useState<{ derived: ManualState | null; version: string; warnings: string[]; taken?: number } | null>(null);
  useEffect(() => { setKdProposal(null); }, [card.id]);

  // init(): каждый монтаж засевает форму из состава набора и строк расчёта (autoFillAllWires, applyCalcTin_).
  // Layout-эффект: вкладки появляются в том же коммите, что и справочники; обычный эффект стартует позже, и клик по
  // вкладке в этом окне затирался бы засевом (под нагрузкой тесты «Ручной сборки» теряли клик).
  // Засев — один раз на карту и набор: обновлённый справочник («Записать в БД», «Добавить в БД.КОАКС») форму не
  // пересевает — иначе введённое после засева (длина по чертежу, концы) пропадало.
  const seededFor = useRef<{ card: string; kit: KitsetBom } | null>(null);
  const timesTrusted = useRef(true);
  /** Карта, для которой форма уже засеяна (layout-эффект ниже): по нему применяется выбор маркировки проекта. */
  const [seededCard, setSeededCard] = useState("");
  /** Форма карты без снимка восстановлена из её сборки (TC-N01): строка на «Исходных данных». Живёт, пока карту не выпустили (`revision` — с какой открыта):
   *  и поверх черновика формы, и у сохранённого черновика ЭТК (`gen_state.lost`); `json` — форма, как открыта. */
  const [restoredFrom, setRestoredFrom] = useState<{ card: string; revision: number; lost: string[]; json: string } | null>(null);
  const reopened = restoredFrom && restoredFrom.card === card.id && restoredFrom.revision === card.revision ? restoredFrom : null;
  /** Карта, форма которой ещё подбирается по выданной сборке (подгонка идёт после первой отрисовки). */
  const [restoring, setRestoring] = useState("");
  const restoreJob = useRef(0);
  // Дописанное технологом комплектующее меняет состав, но форму не пересевает: введённое остаётся, новая строка
  // появляется в выборе компонентов.
  const [kitAdding, setKitAdding] = useState(false);
  const [kitNote, setKitNote] = useState<{ text: string; error: boolean }>({ text: "", error: false });
  useEffect(() => { setKitAdding(false); setKitNote({ text: "", error: false }); }, [card.id]);
  function kitChanged(bom: KitsetBom) {
    seededFor.current = { card: card.id, kit: bom };
    kitEdit?.apply(bom);
  }
  async function addKitComponent(row: KitComponentInput) {
    if (!kitEdit) return;
    const result = await kitEdit.add(row);
    kitChanged(result.bom);
    setKitNote({ text: result.note, error: false });
  }
  async function removeKitComponent(art: string) {
    if (!kitEdit) return;
    try { kitChanged(await kitEdit.remove(art)); setKitNote({ text: "", error: false }); }
    catch (reason) { setKitNote({ text: failureText(reason, "Строка не убрана"), error: true }); }
  }
  useLayoutEffect(() => {
    if (!refs || !kit) return;
    if (seededFor.current && seededFor.current.card === card.id && seededFor.current.kit === kit) return;
    seededFor.current = { card: card.id, kit };
    const restored = manualFromConfig(card.document?.build_config);
    // Метки по КД собранной карты возвращаются в форму (seedMarks ниже): следующая сборка их не теряет.
    // Свой порядок операций собранной карты («Выше/Ниже» в схеме) возвращается в форму вместе с метками.
    // Новая карта «Сложной сборки» — без засева кабелей (владелец 13.10); пересборка — с ним: распиновка прошлой сборки
    // привязана к кабелям засева.
    const init = initState(D);
    // Новая карта — по правилам генератора 17.12 (GEN_RULES_); собранная открывается по своим (снимок без версии — прежние).
    const base = { ...(card.document?.build_config ? init : withEndNames_({ ...complexByHand(init), genRules: GEN_RULES_ })), opOrder: restored ? [] : opOrderFromConfig(card.document?.build_config) };
    // Старая карта «Сложной сборки» открывается на своей вкладке (иначе эвристика состава показывала «Межплатную»).
    const onTab = !restored && savedComplex(card.document?.build_config) ? switchGenTab(base, "complex") : base;
    // Собранная карта без меток по КД открывается без засева меток из состава (10.12) — пересборка та же, что была; принтер меток —
    // по карте её печати (seedMarks).
    const seeded = seedMarks(onTab, card.document?.build_config);
    // Распиновка и её проверка — из прошлой сборки (build_config.pinout), если разъёмы и провода те же.
    // Карта, собранная после 14.10, несёт снимок формы: открывается с ним, сверенным с нынешним составом набора.
    const snap = restored ? null : snapshotFromConfig(card.document?.build_config);
    const back = snap ? restoreFromSnapshot(components, init, snap) : null;
    // Время без отпечатка (снимок до отпечатков) принимается молча, только если состав КБ тот же, что в снимке; иначе разъёмы и «× N» могли
    // перестроиться, и время остаётся с пометкой «проверьте».
    const match = snap ? snapshotKitMatch(components, snap) : null;
    timesTrusted.current = !match || (match.same === match.total && match.added === 0);
    // Карта без снимка: способ сростков — по её операции «Сростки» (без `method` — пайка, как собиралась до 16.10).
    const oldSplMethod = splMethodFromConfig(card.document?.build_config);
    const fromPinout = (S0: GenState) => (oldSplMethod ? { ...S0, spl: { ...S0.spl, method: oldSplMethod } } : S0);
    // Контроль КСВН коакса — из build_config.coax.vswrControl; коакс-карта до настройки остаётся без режима.
    const legacy0 = withOtkFromConfig(back && snap?.S.coax?.vswrMode ? back.S
      : withCoaxVswrFromConfig(restored ? switchGenTab(seeded, "manual") : back ? back.S : restoreCoaxFromConfig(fromPinout(restorePinout(D, seeded, card.document?.build_config)), card.document?.build_config),
        card.document?.build_config), card.document?.build_config);
    // Правила генератора — те, по которым карта собрана (`build_config.genRules`, нет — прежние); сами не меняются (1462).
    const legacy = card.document?.build_config ? rulesFromConfig(legacy0, card.document.build_config) : legacy0;
    // Принятое как есть в записанной ЭТК (`document.accepted_warnings`, кто и когда — от сервера).
    const saved = acceptedFromDocument(card.document);
    const seedOf = (S0: GenState) => ({ S: S0, manual: restored ?? emptyManual(), terEdits: back?.terEdits ?? {}, coaxAdd: back?.coaxAdd ?? {},
      complexTopology: undefined as PhysicalTopology | undefined, accepted: saved.accepted as Accepted });
    const apply = (form: typeof draftValue) => {
      const next = ensureSeparateLengths({ ...form.S, coax: restoreCoaxState(form.S.coax, form.S.coax) });
      setComplexTopology(form.complexTopology);
      setAccepted(form.accepted ?? {}); setStamps(saved.stamps); setStep("input"); setFailure(null); setIssueAsk(null);
      setManual(form.manual); setS(next); setTerEdits(form.terEdits); setCoaxAdd(form.coaxAdd);
      return next;
    };
    // Несохранённый черновик поверх текущей сборки возвращается вместо засева.
    const form = draft.open(seedOf(legacy));
    const opened = apply(form);
    setStatus({ text: back?.note || "", error: false });
    setSeededCard(card.id);
    const job = ++restoreJob.current;
    setRestoring("");
    /** Строка о восстановлении; `shown` — открыта сама восстановленная форма, без него — черновик поверх неё: говорить есть о чём, только если что-то не сошлось. */
    const restoredAs = (lost: string[], shown?: GenState) => setRestoredFrom(shown || lost.length ? { card: card.id, revision: card.revision, lost, json: shown ? JSON.stringify(shown) : "" } : null);
    // Черновик ЭТК, собранный из восстановленной формы: сверить её уже не с чем — что проверить, помнит снимок.
    restoredAs(issuedCard ? [] : snap?.lost ?? []);
    const config = card.document?.build_config, own = form.S === legacy; // own — открыта форма карты, а не черновик с правками
    if (restored || snap || !config) return; // ручная сборка, снимок формы
    if (!restorable(config)) {
      // Коакс без снимка (restoreCoaxFromConfig) — сверяется со своей сборкой одной сборкой формы.
      if (legacy.tab === "coax") restoredAs(restoreCheck(formConfig(D, legacy), config), own ? opened : undefined);
      return;
    }
    // Собранная карта без снимка (выдана до 14.10, TC-N01): форма — из её сборки (кабели, разъёмы, разделка, операции), подогнанная
    // по ней; что не сошлось — строкой на «Исходных данных». Подгонка тяжёлая (сотни сборок конфигурации) — после первой
    // отрисовки, под строкой «Восстанавливаю форму…»; ничего не пишется: только форма в браузере. Под черновиком она подбирается тоже: из неё — что
    // проверить перед выпуском и форма, к которой возвращает «Отбросить».
    setRestoring(card.id);
    timers.soon(() => {
      if (job !== restoreJob.current) return;
      const started = performance.now();
      const candidate = stateFromConfig(D, config);
      // Из двух начальных форм — засева по составу и формы из сборки — открывается та, что ближе к выданной сборке.
      const fromCfg = candidate && restoreDistance(D, candidate.S, config) <= restoreDistance(D, legacy, config) ? candidate : null;
      if (import.meta.env.DEV) console.info(`TC-N01: форма ${card.item_index} подобрана за ${Math.round(performance.now() - started)} мс`);
      setRestoring("");
      if (job !== restoreJob.current) return;
      const from = fromCfg ? fromCfg.S : legacy, lost = fromCfg ? fromCfg.lost : restoreCheck(formConfig(D, legacy), config);
      if (!own && draft.reseed(seedOf(ensureSeparateLengths(from)))) { restoredAs(lost); return; }
      // Черновик, пришедший с сервера за время подгонки, открывается вместо формы (open читает его из браузера).
      const again = fromCfg ? draft.open(seedOf(from), seedOf(legacy)) : form;
      const shown = fromCfg ? apply(again) : opened;
      restoredAs(lost, again.S === from ? shown : undefined);
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refs, card.id, kit]);
  // Без расхождений: после первой правки форма уже не «совпадает» — что изменится в ЭТК, покажет «Проверка».
  const restoreLine = useMemo(() => (reopened ? restoreNote(reopened.lost, JSON.stringify(S) !== reopened.json, issuedCard ? "выданной" : "собранной") : null), [reopened, S, issuedCard]);

  // Повторный заказ (10.12): карта пустая, а то же изделие уже выдано в другом проекте — её настройки берутся кнопкой на
  // «Исходных данных». Читается список карт и сама карта-источник; ничего не пишется, пока технолог не соберёт ЭТК.
  const emptyCard = !card.document?.build_config;
  const [copySource, setCopySource] = useState<{ card: string; from: ProjectTechcard; snap: GenSnapshot } | null>(null);
  const [copyTaken, setCopyTaken] = useState<{ card: string; text: string } | null>(null);
  useEffect(() => {
    setCopySource(null); setCopyTaken(null);
    if (!emptyCard) return;
    let live = true;
    void (async () => {
      try {
        const { items } = await techcardsApi.list();
        for (const item of copySources(card, items || []).slice(0, 3)) {
          // Не открылась одна карта-источник — пробуется следующая.
          const from = await techcardsApi.get(item.id).catch(() => null);
          if (!live) return;
          const config = from?.document?.build_config;
          const snap = !from || manualFromConfig(config) ? null : snapshotFromConfig(config);
          if (from && snap) { setCopySource({ card: card.id, from, snap }); return; }
        }
      } catch { /* подсказка необязательна: без неё форма набирается, как раньше */ }
    })();
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [card.id, emptyCard]);
  const copyMatch = copySource && copySource.card === card.id && emptyCard && refs && kit ? snapshotKitMatch(components, copySource.snap) : null;
  // Одинаковое название при другом составе — другое изделие: меньше половины состава — не предлагаем.
  const copyOffer = copySource && copyMatch && copyMatch.same * 2 >= Math.max(copyMatch.total, 1) ? copySource : null;
  // Форму уже правили или она открыта из черновика: перенос заменит введённое — только с подтверждением.
  // Точка отсчёта — форма до первого действия человека (засев и автоподбор её ещё двигают).
  const copyBase = useRef("");
  const copyNow = copyOffer ? JSON.stringify(S) : "";
  if (copyOffer && !draft.touched()) copyBase.current = copyNow;
  const copyOverEdits = Boolean(copyOffer) && (Boolean(draft.restored) || (draft.touched() && copyNow !== copyBase.current));
  const copyName = copyOffer ? `${copyOffer.from.project} ${copyOffer.from.item_index}, ревизия ${copyOffer.from.revision}` : "";
  function takeCopy() {
    if (!copyOffer) return;
    if (copyOverEdits && !window.confirm(`В форме уже есть ваши правки. Настройки из ${copyName} заменят всё введённое. Заменить?`)) return;
    const config = copyOffer.from.document?.build_config;
    const seed = initState(D), back0 = restoreFromSnapshot(components, seed, copyOffer.snap);
    // Настройки чужой карты в новую — новая сборка: правила 17.12.
    const back = { ...back0, S: convertRules_(back0.S) };
    // Те же шаги, что при открытии собранной карты со снимком формы: контроль КСВН и ОТК — из сборки источника.
    const taken = withOtkFromConfig(copyOffer.snap.S.coax?.vswrMode ? back.S : withCoaxVswrFromConfig(back.S, config), config);
    // «Почему КСВН не проверяется» — решение по той карте: режим берётся, причина — нет.
    const { vswrReason: _reason, ...coax } = taken.coax, form = { ...taken, coax: { ...coax, fakraTwoEnds: seed.coax.fakraTwoEnds } }; // «это жгут» — о составе новой карты
    setManual(emptyManual()); setComplexTopology(undefined); setAccepted({}); setFailure(null);
    setS(ensureSeparateLengths(form)); setTerEdits(back.terEdits); setCoaxAdd(back.coaxAdd); setStep("input");
    setStatus({ text: "", error: false });
    // Строка над формой, а не в подвале: там ей узко, и её затирает следующее сообщение формы.
    setCopyTaken({ card: card.id, text: `Настройки взяты из ${copyName}.${back.note ? ` ${back.note}.` : ""} Проверьте тираж и длины, затем «Проверить ЭТК».` });
  }

  // Правка формы снимает прошлый отказ сервера (он был о прежней форме); отказ «ЭТК изменилась» — только «Открыть свежую ЭТК».
  useEffect(() => { setFailure((current) => (current && !current.conflict ? null : current)); }, [S, manual]);

  // Новая КБ (ещё не собрана) начинает маркировку проводов с последнего выбора проекта (владелец 20.11): как метила последняя КБ
  // («нет», трубка, лента, лазер), ширина ленты, Ø трубки по Ø провода. Форма с маркировкой (черновик, выбор технолога) и
  // собранная карта — как есть; нет связи — без него. Засеянная карта — состоянием: ответ может прийти и до засева, и после.
  const [markDefaults, setMarkDefaults] = useState<{ card: string; value: WireMarkDefaults } | null>(null);
  const isNewCard = !card.document?.build_config;
  useEffect(() => {
    if (!isNewCard || !card.project) return;
    let alive = true;
    generatorDraftApi.markDefaults(card.project)
      .then((value) => { if (alive && value) setMarkDefaults({ card: card.id, value }); })
      .catch(() => { /* выбора проекта нет — форма как есть */ });
    return () => { alive = false; };
  }, [card.id, card.project, isNewCard]);
  useEffect(() => {
    if (!isNewCard || markDefaults?.card !== card.id || seededCard !== card.id || S.wireMarks) return;
    const wireMarks = wireMarksFromDefaults(markDefaults.value);
    if (wireMarks) setS((current) => (current.wireMarks ? current : { ...current, wireMarks }));
  }, [markDefaults, seededCard, S.wireMarks, card.id, isNewCard]);

  // renderOpsCard: шаблон, показанный первым, запоминается (selectedTemplates) и дальше не пересчитывается.
  useEffect(() => {
    if (topologyInvalid) return;
    const next = gen.stickTemplates();
    if (next) setS((current) => ({ ...current, selectedTemplates: next }));
  }, [gen, topologyInvalid]);

  const ops = compiled.ops;
  const config = compiled.config;
  const manualTab = S.tab === "manual";
  const reworkTab = S.tab === "rework";
  const rework = S.rework || emptyRework();
  const setRework = (patch: Partial<ReworkState>) => update((current) => ({ ...current, rework: { ...(current.rework || emptyRework()), ...patch } }));
  const partQty = Number((config as Record<string, unknown>).partQty) || 1;
  const manualCfg = useMemo(() => manualConfig(manual, config), [manual, config]);

  useEffect(() => {
    if (!manualTab || drawing?.key === harnessKey) return;
    let alive = true;
    harnessApi.drawing(card.project, card.item_index)
      .then((found) => { if (alive) setDrawing({ key: harnessKey, version: kdVersionOf(found), error: "" }); })
      .catch((reason) => { if (alive) setDrawing({ key: harnessKey, version: null, error: reason instanceof Error ? reason.message : "КД не прочитана" }); });
    return () => { alive = false; };
  }, [manualTab, harnessKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const harnessNow = drawing?.key === harnessKey ? drawing : null;

  // «Построить чертёж» (владелец 12.10): есть ли у позиции чертёж — читается один раз за карту (кнопка есть на всех
  // вкладках), по нему кнопка «Построить» или «Обновить».
  const [kdDrawing, setKdDrawing] = useState<{ key: string; exists: boolean } | null>(null);
  const [drawBusy, setDrawBusy] = useState(false);
  const [shieldSplit, setShieldSplit] = useState(false);
  const [drawResult, setDrawResult] = useState<{ key: string; text: string; error: boolean; warnings: string[] } | null>(null);
  useEffect(() => {
    if (kdDrawing?.key === harnessKey) return;
    let alive = true;
    harnessApi.drawing(card.project, card.item_index)
      .then((found) => { if (alive) setKdDrawing({ key: harnessKey, exists: !!found?.design }); })
      .catch(() => { if (alive) setKdDrawing({ key: harnessKey, exists: false }); });
    return () => { alive = false; };
  }, [harnessKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const drawingExists = kdDrawing?.key === harnessKey && kdDrawing.exists;
  const drawNote = drawResult?.key === harnessKey ? drawResult : null;

  // Карточка операции из КД — тем же подбором, что у генератора (подсказка шаблона / категория, шаг терминала по БД.ТЕР,
  // нормы из БД.ОП); состояние формы кабелей не участвует, чтобы выбор на типовых вкладках не подмешивался.
  const kdGen = useMemo(() => makeGen(D, emptyState()), [D]);
  const pickKdCard = (spec: OpSpec): KdCard | null => {
    const row = kdGen.opRow(spec);
    if (!row.templateId) return null;
    const code = (refs?.library || []).find((item) => item.id === row.templateId)?.code || row.matched?.opNumber || "";
    return { templateId: row.templateId, code, prepSec: row.times.tPrep, opSec: row.times.tOp };
  };

  async function proposeKd() {
    setKdBusy(true); setKdProposal(null);
    try {
      const version = kdVersionOf(await harnessApi.drawing(card.project, card.item_index));
      setDrawing({ key: harnessKey, version, error: "" });
      if (!version) { setStatus({ text: "В КД нет чертежа жгута.", error: true }); return; }
      const result = await harnessApi.derive(card.project, card.item_index);
      const read = manualFromConfig(result.build_config);
      if (!read) throw new Error("Схема из КД не прочитана");
      const derived = fillKdCards(read, pickKdCard);
      setStatus({ text: "", error: false });
      if (isEmptyManual(manual)) {
        setManual(proposeFromKd(manual, derived, version)); setRouteError("");
        setKdProposal({ derived: null, version, warnings: result.warnings ?? [], taken: derived.ops.length });
      } else {
        setKdProposal({ derived, version, warnings: result.warnings ?? [] });
      }
    } catch (reason) {
      setStatus({ text: reason instanceof Error ? reason.message : "Схема из КД не предложена", error: true });
    } finally {
      setKdBusy(false);
    }
  }

  /** «Построить чертёж» / «Обновить чертёж»: форма → чертёж жгута позиции (generatorToHarness.ts, грузится лениво вместе
   *  с кодом редактора). Чертёж правили после построения (или он не из генератора) — сначала вопрос; прежняя версия
   *  закрывается в истории версий, построенная записывается своей закрытой строкой. `fromConfig` — «Коакс» и «Ручная
   *  сборка»: чертёж по конфигурации сборки (configToHarness.ts). */
  async function buildDrawing(fromConfig?: Record<string, unknown>) {
    const { project, item_index: index } = card;
    setDrawBusy(true); setDrawResult(null);
    try {
      const builder = await import("./generatorToHarness");
      const found = await harnessApi.drawing(project, index);
      const current = found?.design ? found.revision ?? 0 : null;
      if (current !== null && builder.generatedRevision(project, index) !== current &&
          !window.confirm(`Перезаписать ручные правки?\n\nЧертёж ${index} правили после построения или делали не в генераторе. Он будет построен заново по форме; прежняя версия останется в истории версий чертежа.`)) return;
      const { libraryTemplates } = await import("./harness/library/library");
      const built = fromConfig
        ? await (await import("./configToHarness")).buildConfigDrawing(fromConfig, pinHousings, libraryTemplates())
        : await builder.buildGeneratorDrawing(D, S, pinHousings, libraryTemplates());
      if (current !== null) await harnessApi.checkpoint(project, index, current);
      const saved = await harnessApi.save(project, index, built.document as unknown as Record<string, unknown>, current, { checkpoint: true });
      builder.rememberGeneratedRevision(project, index, saved.revision);
      setKdDrawing({ key: harnessKey, exists: true });
      const what = `${built.connectors} ${plural(built.connectors, "разъём", "разъёма", "разъёмов")}, ${built.wires} ${plural(built.wires, "провод", "провода", "проводов")}`;
      setDrawResult({ key: harnessKey, error: false, text: `Чертёж ${index} ${current === null ? "построен" : "обновлён"}: ${what}.`,
        warnings: [...built.warnings, ...(saved.warnings ?? [])] });
    } catch (reason) {
      setDrawResult({ key: harnessKey, error: true, text: failureText(reason, "Чертёж не построен"), warnings: [] });
    } finally {
      setDrawBusy(false);
    }
  }

  const kdOffer: KdOffer = {
    available: !!harnessNow?.version,
    hint: !harnessNow ? "Проверяю КД…" : harnessNow.error ? `КД не прочитана: ${harnessNow.error}` : "В КД нет чертежа жгута",
    busy: kdBusy,
    stale: kdStale(manual, harnessNow?.version),
    onPropose: () => void proposeKd(),
    ...(kdProposal ? {
      proposal: kdProposal.derived
        ? {
          summary: kdSummary(manual, proposeFromKd(manual, kdProposal.derived, kdProposal.version)), warnings: kdProposal.warnings,
          onApply: () => {
            const { derived, version } = kdProposal;
            setManual((current) => proposeFromKd(current, derived!, version)); setRouteError(""); setKdProposal(null); setOrigin(null);
          },
          onCancel: () => setKdProposal(null),
        }
        : { taken: kdProposal.taken, warnings: kdProposal.warnings, onCancel: () => setKdProposal(null) },
    } : {}),
  };
  useEffect(() => { onConfig?.(manualTab ? manualCfg : config); }, [config, manualCfg, manualTab]); // eslint-disable-line react-hooks/exhaustive-deps

  // Схема полуфабрикатов (ARCH-TRACK-1). В сборку идут операции с выбранным шаблоном (validate), номер = место в этом списке.
  // Время блоков — из последней сборки ЭТК этой карты, если её операции те же; правки схемы лежат в routeEdit вместе с
  // набором операций, под который сделаны (сменились операции — правки не подходят и не уходят на сервер).
  const routeSpecs = useMemo(() => ops.filter((spec) => gen.opRow(spec).templateId), [gen, ops]);
  const docMinutes = useMemo(() => documentMinutes(card.document, routeSpecs.map((spec) => spec.type)), [card.document, routeSpecs]);
  // Введённые вручную времена живут, пока живёт операция: убрана из сборки или сменилась её карточка — время снимается, подпись остаётся
  // над списком операций до «Понятно».
  const opLabels = useRef<Record<string, string>>({});
  for (const spec of ops) opLabels.current[spec.opKey] = spec.label;
  const [droppedTimes, setDroppedTimes] = useState<string[]>([]);
  useEffect(() => {
    if (!refs || manualTab || compiled.problems.length) return;
    const present = new Map(ops.map((spec) => [spec.opKey, spec]));
    const borrowed = new Set(ops.map((spec) => spec.tmplFrom).filter(Boolean));
    const dropped: string[] = [];
    const notes: string[] = [];
    const stamp: Record<string, string> = {};
    for (const [key, own] of Object.entries(S.times) as Array<[string, StampedTimes]>) {
      const spec = present.get(key);
      if (!spec && borrowed.has(key)) continue;
      const name = spec?.label || opLabels.current[key] || "операция";
      if (!spec) { dropped.push(key); notes.push(`«${name}»: операции больше нет в сборке — введённое время снято`); continue; }
      if (own.tmpl !== gen.opRow(spec).templateId) { dropped.push(key); notes.push(`«${name}»: сменилась карточка — время взято из БД.ОП, введённое снято`); continue; }
      const same = sameLetters(spec), print = opFingerprint(same, S.endpoints);
      // Время из прежнего снимка без отпечатка: состав тот же — получает отпечаток молча; иначе остаётся с пометкой в строке операции.
      if (own.fp === undefined) { if (timesTrusted.current) stamp[key] = print; }
      // Та же зачистка, только станку теперь одно число: время остаётся, отпечаток — новый.
      else if (same.was && own.fp === opFingerprint({ ...same, ...same.was }, S.endpoints)) stamp[key] = print;
      else if (own.fp !== print) { dropped.push(key); notes.push(`«${name}»: изменились разъём, терминал или число — время взято из БД.ОП, введённое снято`); }
    }
    if (!dropped.length && !Object.keys(stamp).length) return;
    setS((current) => ({ ...current, times: Object.fromEntries(Object.entries(current.times).filter(([key]) => !dropped.includes(key))
      .map(([key, own]) => [key, key in stamp ? { ...own, fp: stamp[key] } as StampedTimes : own])) }));
    if (notes.length) setDroppedTimes((current) => [...new Set([...current, ...notes])]);
  }, [S.times, ops, refs]); // eslint-disable-line react-hooks/exhaustive-deps
  const routeOps = useMemo<RouteOp[]>(() => {
    const codeOf = (title: string) => (title.includes("|") ? title.split("|")[0].trim() : "");
    const norm = (code: string) => code.replace(/\s+/g, "").toLowerCase();
    return routeSpecs.map((spec, index) => {
      const code = codeOf(D.templates.find((tmpl) => tmpl.id === gen.opRow(spec).templateId)?.title || "");
      // Карта не та, что просило правило генератора (её нет в библиотеке или технолог выбрал другую) — пометка у блока.
      const want = (spec.tmplWant || spec.tmplHint || "").trim();
      const differs = !!code && !!want && norm(code) !== norm(want);
      const known = differs && D.templates.some((tmpl) => norm(codeOf(tmpl.title)) === norm(want));
      return {
        position: index + 1, key: spec.opKey, type: spec.type, code,
        label: spec.label || spec.cat || `Операция ${index + 1}`, minutes: docMinutes ? docMinutes.minutes[index] : null,
        ...(docMinutes?.unknown?.[index] ? { unknownTime: true } : {}),
        number: ops.indexOf(spec) + 1, codeNote: differs ? `вместо ${want}${known ? "" : " — нет карты"}` : "",
        ...(spec.side ? { side: spec.side } : {}),
      };
    });
  }, [routeSpecs, gen, D.templates, docMinutes, ops]);
  const routeSig = routeOps.map((op) => op.key).join("|");
  const finalName = String((config as Record<string, unknown>).assemblyName || "");
  const [routeEdit, setRouteEdit] = useState<{ route: Route | null; sig: string } | undefined>();
  const [routeError, setRouteError] = useState("");
  useEffect(() => { setRouteEdit(undefined); setRouteError(""); }, [card.id, card.version]);
  // Схема ручной сборки — для её списка операций, типовым вкладкам она не подходит. Схема, которую построил генератор
  // («Сложная сборка», source «generated»), — не ручная правка: генератор строит её заново.
  const savedRoute = useMemo(() => {
    const raw = (card.document?.build_config as { route?: { source?: unknown } } | undefined)?.route;
    return savedManual || raw?.source === "generated" ? null : parseRoute(raw);
  }, [card.document, savedManual]);
  // Типовая схема ПФ, включая коакс, берётся из результата генератора (build_config.route).
  const generatedRoute = useMemo(() => {
    const route = S.tab === "complex" || S.tab === "coax" ? parseRoute((config as { route?: unknown }).route) : null;
    return route && !routeProblem(route, routeOps, finalName) ? route : null;
  }, [S.tab, config, routeOps, finalName]); // eslint-disable-line react-hooks/exhaustive-deps
  const deriveGenerated = useCallback((list: RouteOp[]) => generatedRoute ?? deriveRoute(list), [generatedRoute]);
  const savedFits = !!savedRoute && !!docMinutes && !routeProblem(savedRoute, routeOps, finalName);
  const routeOverride = routeEdit ? (routeEdit.sig === routeSig ? routeEdit.route : null) : (savedFits ? savedRoute : null);
  const routeStale = routeOps.length > 0 && (routeEdit ? !!routeEdit.route && routeEdit.sig !== routeSig : !!savedRoute && !savedFits);

  // «Выше/Ниже» в схеме: свой порядок операций (S.opOrder, по opKey — шаблоны и времена операций остаются при них).
  const autoKeys = useMemo(() => (!topologyInvalid && S.opOrder.length ? makeGen(D, { ...S, opOrder: [] }).getActiveOps().map((spec) => spec.opKey) : null), [D, S, topologyInvalid]);
  const orderChanged = !!autoKeys && autoKeys.join("|") !== ops.map((spec) => spec.opKey).join("|");
  function reorder(order: number[], route: Route | null) {
    const moved = order.map((position) => routeOps[position - 1].key);
    const inRoute = new Set(moved);
    let next = 0;
    const full = ops.map((spec) => (inRoute.has(spec.opKey) ? moved[next++] : spec.opKey));
    if (gen.lugTooEarly_(full)) { setRouteError("Порядок не изменён: наконечник обжимают после зачистки на его длину."); return; }
    setS((current) => ({ ...current, opOrder: full }));
    setRouteError("");
    setRouteEdit({ route, sig: moved.join("|") });
  }
  function resetOrder() {
    const inRoute = new Set(routeOps.map((op) => op.key));
    setS((current) => ({ ...current, opOrder: [] }));
    setRouteError("");
    setRouteEdit({ route: null, sig: (autoKeys ?? []).filter((key) => inRoute.has(key)).join("|") });
  }
  // «Поправить вручную»: типовая сборка, с которой начата ручная, — уходит со сборкой как generator_origin.
  const [origin, setOrigin] = useState<Record<string, unknown> | null>(null);
  useEffect(() => { setOrigin(null); }, [card.id]);

  // Нормы терминала по сечению проводов разъёма (TcGenerator.gs:762-788) — через справочник ERP.
  const crimpEndpoints = S.tab === "coax" || manualTab ? [] : S.endpoints.filter((ep) => ep.method === "crimp" && ep.termId);
  const normKey = JSON.stringify(crimpEndpoints.map((ep) => {
    const term = gen.getCompById(ep.termId);
    const routed = new Set(gen.routedWireIdxs_(ep));
    // Несколько проводов в контакте: норма — им вместе, поэтому сервер узнаёт, кто с кем, — по проводам, как из самой карты.
    const { wires: together, ...contacts } = gen.sharedContacts_(ep) ?? { wires: null };
    const wires = together ?? gen.activeWires_().filter((w) => routed.has(w.idx)).map((w) => { const c = gen.getCompById(w.compId); return c ? c.art || c.name : ""; }).filter(Boolean);
    return [ep.id, term ? term.art || term.name : "", wires, !!ep.fold && S.tab === "complex", contacts];
  }));
  const gostAwg = D.wireDia?.gostAwg;
  useEffect(() => {
    const items = JSON.parse(normKey) as Array<[string, string, string[], boolean, SharedContacts]>;
    let alive = true;
    void Promise.all(items.map(async ([id, article, wires, folded, contacts]) => {
      if (!article || !wires.length) return [id, null] as const;
      const result = await referencesApi.resolveTerminal({ article, wires, folded, ...contacts, ...(gostAwg ? { gost_awg: gostAwg } : {}) }).catch(() => null);
      return [id, result] as const;
    })).then((pairs) => { if (alive) setTerNorms(Object.fromEntries(pairs)); });
    return () => { alive = false; };
  }, [normKey, gostAwg]);

  // Время операции, введённое технологом, переживает любую другую правку формы и снимается, только когда исчезла сама
  // операция или у неё сменилась карточка (effect «droppedTimes» ниже, с подписью на экране); раньше его молча сбрасывала каждая правка.
  const update = (patch: Partial<GenState> | ((current: GenState) => GenState)) => {
    if (needField) setNeedField("");
    return setS((current) => {
      let next = ensureSeparateLengths(typeof patch === "function" ? patch(current) : { ...current, ...patch });
      if (next.topology) {
        const g = makeGen(D, next);
        const live = new Map(next.wires.map((w) => [w.idx, g.unitCount_(w) + g.shieldCount_(w)]));
        const valid = (end: WireEnd) => end.unit >= 0 && end.unit < (live.get(end.idx) ?? 0);
        const splices = (next.splices || []).map((sp) => ({ ...sp, ends: sp.ends.filter(valid) })).filter((sp) => sp.ends.length);
        const sizes = splices.filter((sp) => sp.ends.length >= 2).map((sp) => sp.ends.length);
        next = { ...next, splices, tails: (next.tails || []).filter(valid),
          ...((next.splices || []).some((sp) => sp.ends.length >= 2) ? { spl: sizes.length ? { ...next.spl, enabled: true, count: String(sizes.length), wires: sizes.join(",") } : { ...next.spl, enabled: false } } : {}),
          topology: { ...next.topology, ends: next.topology.ends?.filter((e) => valid(e.end)),
            tubes: next.topology.tubes?.filter((t) => { const target = t.target; return target.kind === "splice" ? splices.some((sp) => sp.id === target.spliceId) : valid(target.end); })
              .map((t) => t.preloadEnd && !valid(t.preloadEnd) ? { ...t, preloadEnd: undefined } : t) } };
      }
      return next;
    });
  };
  function switchMode(tab: Tab) {
    if (S.tab === "complex") setComplexTopology(S.topology);
    setRouteError("");
    update((current) => {
      const next = { ...current };
      delete next.topology;
      return { ...switchGenTab(next, tab), ...(tab === "complex" && (current.topology || complexTopology) ? { topology: current.topology || complexTopology } : {}),
        ...(tab === "rework" && !current.rework ? { rework: { ...emptyRework(), quantity: String(partQty) } } : {}) };
    });
  }

  // «Маркировка по КД»: материал по умолчанию — бирка из состава (её строка набора и спишется).
  const [markDrawing, setMarkDrawing] = useState<{ busy: boolean; note: string }>({ busy: false, note: "" });
  const kitMarkArt = () => { const first = gen.markComps_()[0]; return (first && (first.art || first.name)) || MARK_KIND_DEFAULT; };
  const marksByConnectors = () => {
    const connectors = gen.markConnectors_();
    const rows = markRowsByConnectors(connectors, kitMarkArt(), gen.markComps_(), D.markMats || []);
    setMarkDrawing({ busy: false, note: rows.length ? "" : `В форме нет разъёмов — выберите разъёмы сторон А и ${endRu("B")}.` });
    if (rows.length) update((current) => ({ ...current, markRows: mergeMarkRows(current.markRows, newMarkRows_(current.markRows, rows, connectors)) }));
  };
  async function marksFromDrawing() {
    setMarkDrawing({ busy: true, note: "" });
    try {
      const found = await harnessApi.drawing(card.project, card.item_index);
      const rows = found?.design ? markRowsFromHarness(found.design, kitMarkArt()) : [];
      const note = !found?.design ? "У позиции нет чертежа жгута." : rows.length ? "" : "В чертеже жгута нет обозначений разъёмов и маркировки проводов.";
      setMarkDrawing({ busy: false, note });
      // Карта с «А/Б»: цель строки — как её назовёт сборка («Разъём Б1»), надпись — как в чертеже.
      // Имя сначала, слияние потом: та же строка второй раз не дописывается.
      if (rows.length) update((current) => {
        const own = endLettersAB_(current) ? newMarkRows_(current.markRows, withEndNames_({ ...current, markRows: rows }).markRows, genRef.current.markConnectors_()) : rows;
        return { ...current, markRows: mergeMarkRows(current.markRows, own) };
      });
    } catch (reason) {
      setMarkDrawing({ busy: false, note: reason instanceof Error ? reason.message : "Чертёж жгута не прочитан" });
    }
  }
  const complex = S.tab === "complex";
  /** Новые поля «Сложной сборки» (G1/G2, правила генератора 17.12): ствол, бандаж, сторона ветвей, детали корпуса. */
  const trunkOnForm = complex && gen.newRules_();
  const { terms: bomTerms, conns: bomConns } = gen.bomLists();
  const wireOptions = gen.wireComps_();
  const active = gen.activeWires_();
  const compLabel = (id: string) => { const c = gen.getCompById(id); return c ? c.art || c.name : "?"; };
  const links = gen.connections_();
  // Провод без контакта и двойной обжим с одним проводом (обход 26.12, PRJ-03) — строками «Проверки»; у разъёма итог распиновки называет провод, который остался без контакта.
  const wiringGaps = gen.wiringGaps_();
  const looseAt = (idxs: Set<number>) => wiringGaps.loose.filter((row) => idxs.has(row.idx)).flatMap((row) => row.nums);
  const pinEnds = pinoutEnds(gen, S).map((end) => {
    const nums = looseAt(new Set(end.wires.filter((w) => w.pins.length).map((w) => w.idx)));
    return nums.length ? { ...end, summary: `${end.summary}, без контакта: № ${nums.join(", ")}` } : end;
  });
  const pinOpenEnds = pinEnds.filter((end) => !end.checked);
  const pinUnitList = pinUnits(gen, S);
  const pinFree = freeSide(gen, S);
  const pinHousings = usePinHousings(pinEnds.map((end) => end.conn));
  const pinCounts = Object.fromEntries(pinEnds.map((end) => [end.id, pinHousings[end.conn]?.n || null]));
  // Название разъёма для подсказки числа контактов (разъём не из базы, e1 17.12): артикул, название, название из справочника.
  const pinNames = Object.fromEntries(S.endpoints.map((ep) => { const c = gen.getCompById(ep.connId); return [ep.id, c ? [c.art, c.name, c.title].filter(Boolean).join(" ") : ""]; }));
  // Схема связей (владелец 14.10): обозначение разъёма и терминал — как на чертеже «Построить чертёж» (XS по порядку
  // А → В, в «Сложной сборке» — наименование по чертежу), свивка — жилами кабелей групп.
  const scheme: SchemeInfo = (() => {
    const ordered = (["A", "B"] as Side[]).flatMap((side) => gen.endpointsOnSide_(side));
    const designations = Object.fromEntries(ordered.map((ep, i) => [ep.id, (complex ? (ep.label || "").trim() : "") || `XS${i + 1}`]));
    const terminals = Object.fromEntries(ordered.map((ep) => [ep.id, ep.method === "solder" ? "пайка" : ep.termId ? compLabel(ep.termId) : ""]));
    const coresOf = (pos: number) => { const w = active[pos]; return w ? Array.from({ length: gen.unitCount_(w) }, (_, k) => `${w.idx}.${k}`) : []; };
    const plan = S.twist.enabled ? planTwist(S.twist.mode, S.twist.mode === "pairs" ? gen.getTwistPairs() : [gen.twistWireIndices_()], coresOf) : { pairs: [], groups: [] };
    return { designations, terminals, twists: [...plan.pairs, ...plan.groups], branches: S.branches || [] };
  })();
  // «Чертёж» в схеме связей: та же сборка, что у «Построить чертёж», по текущей форме, без сохранения.
  const formStamp = useMemo(() => JSON.stringify(S), [S]);
  const housingsStamp = Object.entries(pinHousings).map(([art, hs]) => `${art}:${hs?.n ?? ""}`).sort().join("|");
  const drawingPreview = () => <GenDrawingPreview stamp={`${formStamp}#${housingsStamp}`} project={card.project} index={card.item_index}
    build={async (templates) => (await import("./generatorToHarness")).buildGeneratorDrawing(D, S, pinHousings, templates)} />;
  // «Сложная сборка»: терминал разъёма — по парам базы разъёмов, как только они прочитаны (кроме выбранного вручную).
  const termPairs = useTerminalPairs(complex ? S.endpoints.map((ep) => compLabel(ep.connId)).filter((art) => art !== "?") : []);
  const termPairsKey = complex ? JSON.stringify(termPairs) : "";
  useEffect(() => {
    if (!termPairsKey || termPairsKey === "{}") return;
    setS((current) => { const next = autoPickTerminals(D, current, termPairs); return next; });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [termPairsKey]);
  // Экран кабеля — не отдельный провод резки: на эскизах маршрута его нет.
  // Кабель в оболочке (жил > 1) — одним кабелем с жилами веером, а не N проводами (владелец 15.10).
  const artCables = gen.activeWires_().filter((w) => gen.isJacketedCable_(w) && gen.wireCores_(w) > 1)
    .map((w) => ({ idx: w.idx, mark: compLabel(w.compId), cores: gen.wireCores_(w) }));
  const routeArt = schemeArt(routeSpecs, pinEnds, pinUnitList.filter((u) => !u.shield), pinHousings, pinFree, artCables);
  // Автозаполнение (владелец 12.10): распиновка пустая, а число контактов каждого разъёма известно из базы разъёмов —
  // провода встают по порядку сами (одна сторона — 1…N, две — пин-в-пин). Один раз на набор разъёмов и проводов:
  // очищенную вручную распиновку не перезаполняет; не помещается — не трогает, предупреждение под схемой.
  const pinAutoKey = pinEnds.map((end) => `${end.id}:${end.conn}:${end.wires.map((w) => `${w.idx}x${w.qty}`).join(".")}`).join("|");
  const pinCountsKey = pinEnds.map((end) => pinCounts[end.id] ?? "?").join(",");
  const pinAutoDone = useRef(new Set<string>());
  useEffect(() => {
    // «Сложная сборка» (владелец 13.10): распиновку ставит технолог, автозаполнения нет.
    if (complex || !pinAutoKey || pinAutoDone.current.has(pinAutoKey)) return;
    if (pinEnds.some((end) => end.wires.some((w) => w.text))) { pinAutoDone.current.add(pinAutoKey); return; }
    if (pinEnds.some((end) => !pinCounts[end.id])) return;
    pinAutoDone.current.add(pinAutoKey);
    const plan = autoFillPinout(D, S, pinCounts);
    if (!plan.warnings.length) update(() => plan.state);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pinAutoKey, pinCountsKey]);
  const cut = compiled.cut;
  const lMinusGaps = useMemo(() => lMinusMissing(gen, S), [gen, S]);
  const hasB = gen.endpointsOnSide_("B").length > 0;
  const crimpSides = gen.crimpCutSides_();
  const crimpTinTerm = gen.crimpTinNoApplicator_();
  // Одну сторону автомат обжать может, другую — нет: почему другая остаётся ручной.
  const crimpSideNote = crimpSides.length === 1 ? gen.crimpCutSideNote_(crimpSides[0] === "A" ? "B" : "A") : "";
  // Партии обжима при резке (владелец 16.10): какие терминалы станок обжимает и сколько концов; одна партия — без строки.
  const crimpBatches = gen.crimpCutEnabled_() && ops.filter((o) => o.type === "cutWireCrimp").length > 1 ? gen.crimpCutBatchLines_() : [];
  const note = gen.twistNote();
  const diaMissing = gen.twistDiaMissing_();
  const diaOld = gen.twistDiaOld_();

  function selectComps(list: Comp[], value: string, onChange: (id: string) => void, label: string, empty = "— нет —") {
    const picked = list.find((c) => c.id === value);
    return <select aria-label={label} title={picked ? picked.art || picked.name : undefined} value={value} onChange={(event) => onChange(event.target.value)}>
      <option value="">{empty}</option>
      {list.map((c) => <option key={c.id} value={c.id}>{c.art || c.name}</option>)}
    </select>;
  }

  async function grapherFile(file: File) {
    setStatus({ text: `Читаю чертёж «${file.name}»…`, error: false });
    try {
      const dataUrl = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ""));
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(file);
      });
      const data = await techcardsApi.importGrapher(file.name, dataUrl.split(",", 2)[1] || "",
        wireOptions.map((c) => ({ id: c.id, article: c.art || "", name: c.name || "" })),
        components.map((c) => ({ id: c.id, type: c.type || "", name: c.name || "", article: c.art || "", kd: c.kd || "", qty: c.qty ?? null })));
      if (!data.harnesses.length) { setStatus({ text: "В проекте чертежа нет жгутов.", error: true }); return; }
      const index = data.harnesses.findIndex((h) => h.designation.trim().toLowerCase() === card.item_index.trim().toLowerCase());
      setGrapher({ data, pick: index >= 0 ? index : 0 });
      setStatus({ text: `Чертёж прочитан · жгутов: ${data.harnesses.length}`, error: false });
    } catch (reason) {
      setStatus({ text: reason instanceof Error ? reason.message : "Экспорт TECHMAP-GRAPHER не разобран", error: true });
    }
  }

  function grapherApply() {
    if (!grapher) return;
    const harness = grapher.data.harnesses[grapher.pick];
    // Не найденный в составе материал остаётся пустым кабелем — «не найдено — выбери».
    const groups = harness.groups.map((group) => ({
      compId: group.component_id && components.some((c) => c.id === group.component_id) ? group.component_id : "",
      qty: group.quantity, length: Number(group.length_mm) || 0, cores: group.cores,
      jacket: group.jacket_mm == null ? "" : String(group.jacket_mm),
      cut: group.cut_mm == null ? null : Number(group.cut_mm),
      correctionFrom: Number(group.correction_from_mm) || 0, correctionTo: Number(group.correction_to_mm) || 0,
    }));
    update((current) => applyGrapherGroups(current, groups));
    setStatus({ text: `Кабели из ${harness.designation || "чертежа"} подставлены в «Кабели»${grapherHasCorrections(groups) ? " — по длине реза с поправками чертежа" : ""}`, error: false });
  }

  /** «Записать в БД»: нормы терминала — в БД.ТЕР; записанное сверяется с ответом сервера и остаётся в форме, справочник
      генератора (и его кэш) обновляется этой записью; итог — строкой у кнопки. */
  async function saveTer(ep: Endpoint) {
    const term = gen.getCompById(ep.termId);
    if (!term || !refs) return;
    const article = term.art || term.name;
    const rec = gen.findTerRecord_(article);
    const edits: Record<string, string> = { ...(terEdits[ep.id] || {}) };
    const ownStrip = (ep.stripLen || "").trim();
    // Строк терминала несколько, на разные сечения, — введённая длина в базу не пишется: первой строке она может быть чужой.
    if (ownStrip && gen.terRowsOf_(article).length < 2 && ownStrip !== (rec?.strip || "").trim()) edits.strip = ownStrip;
    const note = (text: string, error: boolean, busy = false) => setTerNotes((current) => ({ ...current, [ep.id]: { text, error, busy } }));
    const problem = terEditProblem(edits);
    if (problem) { note(problem, true); return; }
    const created = !rec?.id, { several } = gen.terLookup_(article);
    if (several.length) { note(`${severalRowsText(article, several)}.`, true); return; }
    if (created && !window.confirm(`Артикула «${article}» нет в БД.ТЕР.\nДобавить новую запись?`)) return;
    note("Записываю в БД.ТЕР…", false, true);
    try {
      const changes = rec?.id ? terChanges(rec, edits) : [];
      const record = rec?.id
        ? (changes.length ? await referencesApi.editRecord(rec.id, changes) : null)
        : await referencesApi.createRecord("ter", terNewFields(article, edits));
      const saved = record ? terSaved(record) : rec;
      const lost = saved ? terLost(edits, saved) : [];
      if (record && saved) {
        const next = { ...refs, terRecords: withTerRecord(refs.terRecords, saved) };
        refsCache = Promise.resolve(next);
        setRefs(next);
      }
      if (lost.length) { note(`БД.ТЕР не сохранила: ${lost.join(", ")} — значение осталось в форме, запишите ещё раз`, true); return; }
      setTerEdits((current) => { const next = { ...current }; delete next[ep.id]; return next; });
      if (edits.strip) update((current) => updateEndpoint(D, current, ep.id, { stripLen: "" }));
      note(terSavedText(article, edits, created), false);
    } catch (reason) {
      note(`Не записано в БД.ТЕР: ${failureText(reason, "ошибка сервера")}`, true);
    }
  }

  async function saveCoaxToDb(side: Side) {
    const s = side === "A" ? S.coax.sideA : S.coax.sideB;
    if (!s || !s.art) return;
    const v = (key: string) => (coaxAdd[side]?.[key] || "").trim();
    const payload = {
      connArticle: s.art, type: v("type"), wire: v("wire") || gen.coaxBomCable_(), mfr: "", program: "",
      // D1–D3 у разъёма нет: диаметры у кабеля (СПР.КАБ), генератор берёт их оттуда.
      l1: v("l1"), l2: v("l2"), l3: v("l3"), lPlus: v("lPlus"), lMinus: v("lMinus"),
      pinType: side === "A" ? S.coax.pinA : S.coax.pinB, shieldType: gen.coaxShieldOf_(side),
    };
    try {
      await referencesApi.createRecord("coax", coaxRecordFields(payload));
      const fresh = await loadRefs(true);
      setRefs(fresh);
      setS((current) => onCoaxConnChange({ ...D, ...fresh }, current, side));
      setStatus({ text: `«${s.art}» добавлен в БД.КОАКС`, error: false });
    } catch (reason) {
      window.alert("Ошибка сохранения: " + (reason instanceof Error ? reason.message : String(reason)));
    }
  }

  /** Ручная сборка: схема и операции в её блоках — всегда ручная схема (`build_config.route`), производство идёт по ней. */
  function manualPayload(): Record<string, unknown> | null {
    const problem = manualProblem(manual, finalName);
    if (problem) { setStatus({ text: problem, error: true }); return null; }
    setRouteError("");
    return manualCfg;
  }

  /** Конфигурация сборки из проверенной формы: распиновка, снимок формы, ручная схема. */
  function typicalConfig(cfg: Record<string, unknown>): Record<string, unknown> {
    const pinout = reworkTab ? null : pinoutRecord(gen, S);
    // Снимок формы: пересборка открывает карту с прошлыми настройками (genBuildState.ts); движок ЭТК его не читает.
    // Принятое как есть — не здесь: оно уходит отдельно и хранится в ЭТК (`accepted_warnings`, кто и когда — сервер).
    const snapshot = genSnapshot(components, S, terEdits, coaxAdd, issuedCard ? [] : reopened?.lost);
    const withPinout = { ...(pinout ? { ...cfg, pinout } : cfg), [GEN_STATE_KEY]: snapshot };
    if (reworkTab) return withPinout;
    return routeOverride ? { ...withPinout, route: routePayload(routeOverride) } : withPinout;
  }

  /** Поле формы по имени (`name`): его подпись может меняться с правилами карты (буква стороны), имя — нет. */
  const fieldInput = (key?: string) => (key ? document.querySelector<HTMLInputElement>(`.tcgen input[name="${CSS.escape(key)}"]`) : null);
  /** Ошибка проверки: текст в полосе сверху, поле, о котором речь, — в фокусе и с красной рамкой. */
  function showProblem(text: string, field?: string, input?: HTMLInputElement | null) {
    setStatus({ text, error: true });
    setNeedField(field || "");
    setStep("input");
    const target = input ?? (field ? document.querySelector<HTMLInputElement>(`.tcgen input[aria-label="${CSS.escape(field)}"]`) : null);
    if (target) timers.frame(() => { target.scrollIntoView?.({ block: "center" }); target.focus({ preventScroll: true }); });
    else if (field) setFixTarget({ kind: "field", label: field });
  }

  /** Первое неверное число в полях формы — сборка стоит, пока его не исправят. */
  function numberProblem(): boolean {
    const bad = [...numErrors.values()].find((item) => item.input?.isConnected !== false);
    if (!bad) return false;
    showProblem(`Поле «${gen.fieldText_(bad.label)}»: ${bad.error}.`, bad.label, bad.input);
    return true;
  }

  /** skipped — позиции состава вне операций, принятые на «Проверке» (бывшее «Создать без них»): остаются в build_config
   *  ревизии (`kitNotInOperations`) — по истории карты видно, что и кем собрано без них. */
  function typicalPayload(skipped: string[] = []): Record<string, unknown> | null {
    const { cfg, error, field, fieldKey } = gen.validate();
    if (error) { showProblem(error, field, fieldInput(fieldKey)); return null; }
    // Ручная схема уходит как build_config.route; без неё сервер выводит схему сам.
    const problem = !reworkTab && routeOverride ? routeProblem(routeOverride, routeOps, finalName) : null;
    if (routeOverride && problem) { setRouteError(`Схема полуфабрикатов: ${problem}`); return null; }
    setRouteError("");
    return typicalConfig(skipped.length ? { ...cfg, [KIT_NOT_IN_OPERATIONS_KEY_]: skipped } : cfg);
  }

  // Схема ПФ (владелец 22.10: «как на 713К») и «Проверка»: то, что запишет сборка, без вопросов и записи — тот же
  // конфиг (с составом вне операций) и то же принятое как есть, что уйдут при сохранении: у выданной ЭТК сервер
  // сравнивает с ним. Форма ещё не собирается (нет шаблона, длины) или ручная схема не подходит — запроса нет. Ручная
  // сборка проверяется на шаге «Проверка» (её предупреждения сервера).
  // Принятое уходит в предпросмотр ровно так, как при выпуске (`acceptedEntries` по строкам «Проверки» и предупреждениям
  // сервера): строки считаются ниже из ответа предпросмотра, поэтому список прошлой отрисовки сверяется после неё и,
  // если стал другим, запрос повторяется (второй ответ даёт те же строки — дальше не идёт).
  const sentAcceptedRef = useRef("[]");
  const [sentAcceptedKey, setSentAcceptedKey] = useState("[]");
  useEffect(() => { if (sentAcceptedRef.current !== sentAcceptedKey) setSentAcceptedKey(sentAcceptedRef.current); });
  const previewBody = useMemo(() => {
    if (!buildPreview) return null;
    const sentAccepted = JSON.parse(sentAcceptedKey) as AcceptedEntry[];
    if (manualTab) return step === "check" && !manualProblem(manual, finalName) ? { config: manualCfg, accepted: sentAccepted } : null;
    const check = gen.validate();
    const { cfg, error } = check;
    if (error || (!reworkTab && routeOverride && routeProblem(routeOverride, routeOps, finalName))) return null;
    const skipped = kitOutside(check);
    return { config: typicalConfig(skipped.length ? { ...cfg, [KIT_NOT_IN_OPERATIONS_KEY_]: skipped } : cfg), accepted: sentAccepted };
  }, [buildPreview, manualTab, step, manual, manualCfg, sentAcceptedKey, gen, routeOverride, routeOps, finalName, components, terEdits, coaxAdd, reopened]); // eslint-disable-line react-hooks/exhaustive-deps
  const previewLoad = useCallback((body: Record<string, unknown>) =>
    buildPreview!(body.config as Record<string, unknown>, body.accepted as AcceptedEntry[]), [buildPreview]);
  const pf = useBuildPreview(previewBody, buildPreview ? previewLoad : undefined);
  const pfScheme = !manualTab && (pf.card || pf.loading || pf.error)
    ? { node: <GenPfScheme preview={pf} />, summary: pf.card ? previewSummary(pf.card) : null } : null;

  /** «Поправить вручную»: текущая типовая сборка уходит на сервер как есть и возвращается блоками с операциями. */
  async function editByHand() {
    if (numberProblem()) return;
    const { cfg, error, field, fieldKey } = gen.validate();
    if (error) { showProblem(error, field, fieldInput(fieldKey)); return; }
    // Русское название операции — как её назвал генератор (в конфиге его нет); порядок тот же, что у операций с шаблоном.
    // Правила 7: каждая операция несёт `endLetters` — «Ручная сборка» пишет по ней букву стороны («сторона Б»).
    const letters = cfg.endLetters ? { endLetters: cfg.endLetters } : {};
    const ops = (cfg.ops as Array<Record<string, unknown>>).map((op, index) => ({ ...op, ...(routeSpecs[index]?.label ? { label: routeSpecs[index].label } : {}), ...letters }));
    setStatus({ text: "Открываю в ручной сборке…", error: false });
    try {
      const typical = routeOverride ? { ...cfg, route: routePayload(routeOverride) } : cfg;
      const restored = manualFromConfig(await assemblyApi.fromGenerator({ ...typical, ops }));
      if (!restored) throw new Error("Сборку не удалось открыть в ручной сборке");
      setManual(restored); setDraftId(""); setBuiltId(""); setRouteError(""); setOrigin(typical);
      switchMode("manual");
      setStatus({ text: "", error: false });
    } catch (reason) {
      setStatus({ text: reason instanceof Error ? reason.message : "Сборку не удалось открыть в ручной сборке", error: true });
    }
  }

  function openDraft(draft: AssemblyDraft) {
    const restored = manualFromConfig(draft.draft_config);
    if (!restored) { setStatus({ text: "Черновик не открыт: в нём нет ручной сборки.", error: true }); return; }
    setManual(restored); setDraftId(draft.id); setBuiltId(""); setRouteError(""); setOrigin(null);
    switchMode("manual");
    setStatus({ text: "", error: false });
  }

  /** «Сохранить черновик ЭТК» (mode draft) и «Выпустить ЭТК» / «Выпустить ревизию N» (mode issue) шага «Проверка».
   *  Перед записью — те же проверки формы, что у шага: неверное число или пустая длина возвращают к полю. Отказ сервера
   *  (в том числе «ЭТК изменилась после того, как вы открыли форму» — второй технолог) — блокирующая строка «Проверки»;
   *  форма и черновик формы остаются. */
  async function release(mode: "draft" | "issue", acceptedNow: Accepted = accepted) {
    let skipped: string[] = [];
    if (!manualTab) {
      if (numberProblem()) return;
      const check = gen.validate();
      if (check.error) { showProblem(check.error, check.field, fieldInput(check.fieldKey)); return; }
      skipped = kitOutside(check);
    }
    // Принятое как есть: каждая принятая строка и ключи предупреждений сервера, которые она закрывает.
    const sentAccepted = acceptedEntries(acceptedNow, checks, serverWarnings);
    const payload = manualTab ? manualPayload() : typicalPayload(skipped);
    if (!payload) return;
    // Not `fromDraft`: Babel (legacy bundle) fails on a local that shadows PurchasingUpdCard.tsx `fromDraft` in one chunk.
    const sourceDraft = manualTab ? draftId : "";
    setFailure(null);
    setStatus({ text: mode === "draft" ? "Сохраняю черновик ЭТК…" : issuedCard ? `Выпускаю ревизию ${card.revision + 1}…` : "Выпускаю ЭТК…", error: false });
    try {
      const sent = manualTab ? origin : null;
      const built = await onBuild(payload, sourceDraft || undefined, sent ?? undefined, mode, sentAccepted);
      setStatus({ text: "", error: false });
      if (built !== false) draft.clear();
      if (sourceDraft && built !== false) { setDraftId(""); setBuiltId(sourceDraft); void reloadDrafts(); }
      if (built !== false && mode === "issue") setStep("input");
    } catch (reason) {
      const text = reason instanceof Error ? reason.message : "ЭТК не собрана";
      setStatus({ text: "", error: false });
      if (text.startsWith("Схема полуфабрикатов")) setRouteError(text);
      setFailure({ text, conflict: /изменилась после того, как вы открыли/.test(text) });
      setStep("check");
    }
  }

  /** «Выпустить ЭТК» / «Выпустить ревизию N»: ЭТК не выходит с предупреждением, которое не исправили и не приняли —
   *  такие открываются одним окном с одной обязательной причиной (координатор, 10.12). */
  function issueClick() {
    const open = checks.filter((item) => item.level === "warn" && !accepted[item.id]);
    if (open.length) { setIssueAsk(open); return; }
    void release("issue");
  }

  function issueWithReason(open: CheckItem[], reason: string) {
    const next = { ...accepted, ...Object.fromEntries(open.map((item) => [item.id, reason])) };
    setAccepted(next);
    setIssueAsk(null);
    void release("issue", next);
  }

  /** «Проверить ЭТК»: шаг «Проверка» с первой строки. */
  function toCheck() {
    if (status.error) setStatus({ text: "", error: false });
    if (needField) setNeedField("");
    setStep("check");
    timers.frame(() => document.querySelector(".tcgen .gen-steps")?.scrollIntoView?.({ block: "start" }));
  }

  const [discardAsk, setDiscardAsk] = useState(false);
  const [rulesAsk, setRulesAsk] = useState(false);
  /** «Копировать разъём…» (d3): какой разъём копируется и сколько копий. */
  const [copyAsk, setCopyAsk] = useState<{ id: string; n: string } | null>(null);
  async function deleteGenerated() {
    setDiscardAsk(false);
    if (!card.document) { setStatus({ text: "Техкарта ещё не собиралась.", error: true }); return; }
    if (card.status === "Выдана") { setStatus({ text: "Выданную ЭТК удалить нельзя — выпустите новую ревизию.", error: true }); return; }
    await onDiscard();
  }

  /** «Исправить…» строки «Проверки»: к полю формы, разъёму, карточке или норме операции; убрать строку состава. */
  async function fix(item: CheckItem) {
    const target = item.target;
    if (!target) return;
    if (target.kind === "kitRemove") {
      if (!kitEdit) return;
      try { kitChanged(await kitEdit.remove(target.art)); }
      catch (reason) { setFailure({ text: failureText(reason, "Строка состава не убрана"), conflict: false }); }
      return;
    }
    if (target.kind === "reload") { setFailure(null); await onReload?.(); return; }
    if (target.kind === "terminal") {
      // Норма обжима правится в «Базе данных» → «Терминалы»: новая вкладка с поиском по артикулу, генератор остаётся.
      window.open(`${window.location.pathname}?section=references&tab=ter&q=${encodeURIComponent(target.art)}`, "_blank", "noopener");
      return;
    }
    if (target.kind === "manualTab") { switchMode("manual"); setStep("input"); return; }
    if (target.kind === "pinout") setPinOpen((current) => ({ ...current, [target.id]: true }));
    setStep("input");
    setFixTarget(target);
  }

  function twistPitchInput(value: string) {
    const g = gen.twistGeom_();
    const p = parseDecimal_(value);
    const z = g && p > 0 ? twistZ0_(g.d, g.D, p, g.eps) : 0;
    update((current) => ({ ...current, twist: { ...current.twist, pitch: value, z0: g && p > 0 ? (z > 0 ? String(Math.round(z)) : "") : current.twist.z0 } }));
  }
  function twistZ0Input(value: string) {
    const g = gen.twistGeom_();
    const z0 = parseDecimal_(value);
    const res = g && z0 > 0 ? twistPitchForZ0_(g.d, g.D, z0, g.eps) : null;
    update((current) => ({ ...current, twist: { ...current.twist, z0: value, pitch: res ? String(res.p).replace(".", ",") : current.twist.pitch } }));
  }

  /** «Копировать разъём…» (d3, G3): число копий — независимые разъёмы с тем же разъёмом и настройками в конце стороны;
   *  обозначения — следующие свободные, провода и контакты — в распиновке. */
  function copyStrip(ep: Endpoint, name: string) {
    const n = Math.floor(parseDecimal_(copyAsk?.n ?? "")) || 0;
    const ok = n >= 1 && n <= 200;
    const first = S.endpoints.filter((e) => e.side === ep.side).length + 1;
    // Новые разъёмы — именами («Б3…Б5» по правилам 7); ключи («В3») остаются в данных и в aria-label.
    const keys = ok ? rangeText_(Array.from({ length: n }, (_x, i) => `${endRu(ep.side)}${first + i}`)) : "";
    const names = ok ? nextDesignations_(ep.label || "", S.endpoints.filter((e) => e.side === ep.side).map((e) => e.label || ""), n).filter(Boolean) : [];
    const go = () => { if (!ok) return; update((current) => copyEndpoint_(current, ep.id, n)); setCopyAsk(null); };
    return <div className="ep-copy" style={COPY_STRIP_STYLE} role="group" aria-label={`Копировать разъём ${name}`}>
      <Field label="Количество копий" className="short"><span className="gunit" data-unit="шт"><input type="text" inputMode="numeric" autoComplete="off"
        aria-label={`Количество копий разъёма ${name}`} aria-invalid={!ok || undefined} value={copyAsk?.n ?? ""}
        onChange={(event) => setCopyAsk({ id: ep.id, n: event.target.value })} onKeyDown={(event) => { if (event.key === "Enter") go(); }} /></span></Field>
      <span className="opt-note" style={{ flex: "1 1 180px" }}>{ok ? `станут ${keys}${names.length ? ` (${rangeText_(names)})` : ""} — как ${gen.endName_(ep)}, провода и контакты задаются в распиновке` : "от 1 до 200 копий"}</span>
      <button type="button" className="primary small" disabled={!ok} onClick={go}>Копировать разъём</button>
      <button type="button" className="secondary small" onClick={() => setCopyAsk(null)}>Отмена</button>
    </div>;
  }

  /** Разъём стороны: шапка «А1 · артикул · обжим», поля плотной сеткой, нормы терминала, подбор по сечению, параметры
      чипами, распиновка — свёрнута. */
  function endpointCard(ep: Endpoint) {
    const ord = gen.endpointOrdinal_(ep);
    // Ключ разъёма («В1») — в aria-label полей (по ним форма находит поле); на экране — имя («Б1» по правилам 7).
    const name = sideRu_(ep.side) + ord;
    const shown = gen.endName_(ep);
    const crimp = ep.method === "crimp";
    const routedList = pinRouted(gen, S, ep);
    const conn = gen.getCompById(ep.connId);
    const term = gen.getCompById(ep.termId);
    const ter = term ? gen.findTerRecord_(term.art) : null;
    const set = (patch: Partial<Endpoint>) => update((current) => updateEndpoint(D, current, ep.id, patch));
    // ТУТ на чашки (b6, 17.12): выбор технолога или подбор по Ø провода; несколько подходят или ни одна — вопрос.
    const tutPick = crimp ? { comp: null, note: "", options: [] as Comp[] } : gen.solderTutPick_(ep);
    const terValues = { lPlus: ter?.lPlus || "", lMinus: ter?.lMinus || "", step: ter?.step || "", applicator: ter?.applicator || "", ...(terEdits[ep.id] || {}) };
    const edits = terEdits[ep.id];
    // Длина зачистки у разъёма (stripLen) — своя для этого разъёма; в БД.ТЕР она попадает только кнопкой «Записать в БД».
    const stripOwn = (ep.stripLen || "").trim();
    // Строк терминала в базе несколько, на разные сечения, — у проводов конца длины могут быть разные: показаны обе. Чья строка, по сечению не определить (null) —
    // `stripOpen`: почему, когда длина нужна сборке.
    const stripRows = term ? gen.terRowsOf_(term.art).length : 0, stripFound = stripRows ? gen.terStrips_(ep) : [], stripDbs = stripFound ?? [], stripDb = stripDbs.length === 1 ? stripDbs[0] : "", stripOpen = stripFound ? "" : gen.openStrip_(ep);
    // Поле видно и проверяется у всякого конца, чью длину берёт сборка, — и когда терминал сняли, а набранная длина осталась. Берёт станок — в поле одно
    // число, каким он её возьмёт, а диапазон базы — рядом.
    const stripTaker = crimp ? gen.stripTaker_(ep) : "", stripRange = stripDb.replace(/\s*[-–—]\s*/, "–");
    const stripCut = stripTaker === "machine" ? stripDbs.map((text) => cutterStrip_(text)).join(" / ") : stripDbs.join(" / ");
    const stripDirty = !!stripOwn && stripRows < 2 && stripOwn !== stripDb;
    const terDirty = stripDirty || (!!edits && (ter ? terChanges(ter, edits).length > 0 : Object.values(edits).some((value) => !!value?.trim())));
    const stripNeeded = crimp && !stripOwn && !stripDbs.length && (!ep.otp || !!stripOpen);
    const stripWhy = stripOwn ? undefined : stripOpen ? `Длина зачистки не взята: ${stripOpen}.` : !stripFound ? "В БД.ТЕР несколько строк этого терминала: какая из них для провода, по сечению не определить." : stripDbs.length > 1 ? "В БД.ТЕР несколько строк этого терминала: у провода каждого сечения — длина своей строки."
      : stripCut !== stripDb ? `В БД.ТЕР — ${stripRange} мм. Станок ставит одно число: большее.` : undefined;
    const stripField = <Field label="Зачистка" className="mid" title={stripWhy}
      hint={stripOwn ? undefined : stripDbs.length > 1 ? "по сечению" : stripDb ? (stripCut === stripDb ? "из БД" : `из БД ${stripRange}`) : stripNeeded ? <span className="tone-danger">{!term ? "не задана" : stripFound ? "нет в БД" : "не взята"}</span> : undefined}>
      <NumInput unit="мм" aria-label={`Зачистка ${name}`} value={ep.stripLen || ""} placeholder={stripCut || "—"} aria-invalid={stripNeeded || undefined} onChange={(event) => set({ stripLen: event.target.value })} /></Field>;
    // Своя разделка оболочки у обжимного конца (осталась от пайки или восстановлена из карты) действует на резку — и видна. Обычно её нет: разделка — у кабеля.
    const jacketField = crimp && ep.jacket !== undefined && gen.activeWires_().some((w) => gen.isJacketedCable_(w) && routedList.includes(w.idx))
      && <Field label="Разделка оболочки" className="mid"><NumInput unit="мм" aria-label={`Разделка оболочки ${name}`} value={ep.jacket} placeholder={JACKET_STRIP_MM_} onChange={(event) => set({ jacket: event.target.value })} /></Field>;
    const terNote = terNotes[ep.id];
    // «От краёв разъёмов»: без L− конец не вычитается из длины по чертежу — подсказка из той же серии БД.ТЕР, если есть.
    const lMinusEmpty = crimp && !!term && S.measureMode === "outer" && !terValues.lMinus.trim();
    const lMinusHint = lMinusEmpty ? lMinusSuggestion(D.terRecords || [], ter) : null;
    const setTer = (key: string, value: string) => {
      setTerEdits((current) => ({ ...current, [ep.id]: { ...(current[ep.id] || {}), [key]: value } }));
      setTerNotes((current) => { if (!current[ep.id] || current[ep.id].busy) return current; const next = { ...current }; delete next[ep.id]; return next; });
    };
    const norm = terNorms[ep.id];
    // «Применить» подставляет аппликатор подбора в поле БД.ТЕР, когда подбор однозначен и отличается от записанного.
    const picks = norm ? norm.by_section.filter((item) => item.found && item.applicator) : [];
    const pickApplicator = picks.length && picks.every((item) => item.applicator === picks[0].applicator) ? picks[0].applicator : "";
    const pinEnd = pinEnds.find((end) => end.id === ep.id);
    // Терминалов на разъём — по жилам, что сюда приходят (часть жил кабеля может идти на другой разъём или не участвовать).
    const routedSet = new Set(routedList);
    // Экран, заведённый на контакт, — ещё один терминал.
    const coresHere = gen.activeWires_().filter((w) => routedSet.has(w.idx)).reduce((s, w) => s + gen.endUnits_(ep, w) + gen.shieldPinsAt_(ep, w).length, 0);
    // Двойной обжим в отдельных контактах: два провода — один терминал.
    const termCount = ep.double ? Math.ceil(coresHere / gen.epPer_(ep)) : Math.max(0, coresHere - gen.epDoublePins_(ep).length);
    // Коаксиал и оплётки на контакты (G4, правила 3): разделка оболочка / оплётка / диэлектрик и контакты оплёток.
    const rules3 = gen.groupRules_() && !crimp;
    const coaxHere = rules3 && gen.activeWires_().some((w) => routedSet.has(w.idx) && gen.isCoaxWire_(w));
    const braidsHere = rules3 ? gen.activeWires_().filter((w) => routedSet.has(w.idx)).reduce((sum, w) => sum + gen.shieldCount_(w), 0) : 0;
    const bundle = braidsHere > 0 ? gen.shieldBundle_(ep) : null;
    // Карта пайки: выбранная у конца; по правилам 3 — и узнанная по артикулу или серии (D-Sub HD DS1035-78M — SDR_DB).
    const sdrCard = gen.groupRules_() ? gen.solderCard_(ep) : ep.sdrTmpl;
    // Концы кабелей в оболочке у этого разъёма: сколько жил здесь, куда остальные, экран и незадействованные жилы.
    const cableLines = gen.cableEnds_(ep.side).filter((x) => x.eps.includes(ep)).map((x) => {
      const total = gen.unitCount_(x.w);
      const others = x.eps.filter((o) => o !== ep).map((o) => `${gen.endName_(o)}: ${gen.endUnits_(o, x.w)}`);
      const first = x.eps[0] === ep;
      // Подряд идущие жилы — диапазоном: «1.11–1.19», а не девять номеров.
      const idleUnits = first ? pinUnitList.filter((u) => u.idx === x.w.idx && x.unused.includes(u.unit)) : [];
      const idle: string[] = [];
      idleUnits.forEach((u, i) => {
        const prev = idleUnits[i - 1];
        if (prev && prev.unit === u.unit - 1) idle[idle.length - 1] = `${idle[idle.length - 1].split("–")[0]}–${u.num}`;
        else idle.push(u.num);
      });
      // Экран на контакте — у своего разъёма «на контакт N»; не заведён никуда — «скрутить и изолировать» у первого разъёма.
      const shieldHere = x.shieldPins.filter((p) => p.ep === ep).map((p) => p.pin);
      const shieldIdle = first && x.screened && !bundle ? Math.max(0, x.shields - x.shieldPins.length) : 0;
      return { key: x.w.idx, name: compLabel(x.w.compId), here: gen.endUnits_(ep, x.w), total, others, shieldHere, shieldIdle, idle };
    });
    return <div className="ep-card" key={ep.id}>
      <div className="ep-head">
        <b className="ep-badge">{shown}</b>
        <span className="ep-title">{conn ? conn.art || conn.name : "разъём не выбран"}</span>
        <span className="ep-kind">{crimp ? "обжим" : "пайка"}{ep.methodAuto ? " · авто" : ""}</span>
        {pinEnd && !pinEnd.checked && <PinoutChip ends={[pinEnd]} />}
        {complex && <button type="button" className="btn-link ep-copy-open" style={COPY_OPEN_STYLE} aria-expanded={copyAsk?.id === ep.id}
          onClick={() => setCopyAsk(copyAsk?.id === ep.id ? null : { id: ep.id, n: "1" })}>Копировать разъём…</button>}
        <button type="button" className="btn-remove" style={complex ? { marginLeft: 0 } : undefined} title="Удалить разъём" aria-label={`Удалить разъём ${name}`}
          onClick={() => update((current) => ({ ...current, endpoints: current.endpoints.filter((e) => e.id !== ep.id) }))}>×</button>
      </div>
      {complex && copyAsk?.id === ep.id && copyStrip(ep, name)}
      <div className="ep-grid">
        <Field label="Разъём / корпус" className="lead">{selectComps(bomConns, ep.connId, (id) => set({ connId: id }), `Разъём ${name}`)}</Field>
        <div className="gfield"><span className="gfield-label">Монтаж</span>
          <Seg label={`Монтаж ${name}`} value={crimp ? "crimp" : "solder"} options={[["crimp", "Обжим"], ["solder", "Пайка"]]} onChange={(method) => set({ method })} /></div>
        {crimp && <Field label="Терминал"
          hint={term ? <span className={ter ? undefined : "tone-danger"}>{termCount} шт{ter ? "" : " · нет в БД.ТЕР"}</span> : undefined}>
          {selectComps(bomTerms, ep.termId, (id) => set({ termId: id }), `Терминал ${name}`)}</Field>}
        {complex && <Field label="Наименование по чертежу" className="lead"><input value={ep.label} placeholder="напр. GIMBAL, NODE, PWR…" onChange={(event) => set({ label: event.target.value })} /></Field>}
        {/* «Межплатная» (b3, 17.12): обозначение разъёма по чертежу — в названиях операций и метках «По разъёмам» вместо «А1». */}
        {S.tab === "inter" && <Field label="Обозначение по чертежу"><input aria-label={`Обозначение по чертежу ${name}`} autoComplete="off" spellCheck={false} value={ep.label} placeholder="X1, XS1…" onChange={(event) => set({ label: event.target.value })} /></Field>}
      </div>
      {crimp && term && <div className="ep-ter" aria-label={`Нормы терминала ${name}`}>
        {([["lPlus", "L+", "мм"], ["lMinus", "L−", "мм"], ["step", "Шаг", "мм"]] as const).map(([key, label, unit]) =>
          <Field key={key} label={label} title={TER_HINT[key]}><NumInput unit={unit} aria-label={`${label} ${name}`} value={terValues[key]} placeholder="—" onChange={(event) => setTer(key, event.target.value)} /></Field>)}
        {stripField}{jacketField}
        <Field label="Аппликатор" className="wide"><input value={terValues.applicator} placeholder="—" onChange={(event) => setTer("applicator", event.target.value)} /></Field>
        {terDirty && <button type="button" className="secondary small" disabled={terNote?.busy} onClick={() => void saveTer(ep)}>Записать в БД</button>}
        {terNote && <small className={terNote.error ? "tone-danger" : "tone-ok"} role={terNote.error ? "alert" : "status"}>{terNote.text}</small>}
      </div>}
      {!term && (stripTaker || jacketField) && <div className="ep-ter">{stripTaker && stripField}{jacketField}</div>}
      {lMinusEmpty && <div className="ep-norm">
        <span className="tone-warn">L− не задан — длина реза этот конец не вычитает</span>
        {lMinusHint && <>
          <span>Подсказка: {lMinusHint.value} мм — как у {lMinusHint.from.slice(0, 2).join(", ")}{lMinusHint.from.length > 2 ? ` и ещё ${lMinusHint.from.length - 2}` : ""} той же серии (не записано)</span>
          <button type="button" className="btn-link" onClick={() => setTer("lMinus", lMinusHint.value)}>Подставить</button>
        </>}
      </div>}
      {crimp && norm && (norm.by_section.length > 0 || norm.gap) && <div className="ep-norm">
        <span>Подбор по сечению: {norm.by_section.length === 0 ? `сечение? → нет нормы: ${norm.gap}` : norm.by_section.map((item) => `${item.section || "сечение?"} → ${sectionNorm(item)}`).join("; ")}</span>
        {pickApplicator && pickApplicator !== terValues.applicator && <button type="button" className="btn-link" title={`Аппликатор ${pickApplicator} — в поле «Аппликатор»`} onClick={() => setTer("applicator", pickApplicator)}>Применить</button>}
      </div>}
      {crimp ? <div className="chip-row ep-opts">
        <Chip checked={ep.otp} onChange={(on) => set({ otp: on })}>Без зачистки (OTP)<small>провод зачищен заранее</small></Chip>
        {complex ? <>
          <Chip checked={ep.double} onChange={(on) => set({ double: on })}>Групповой обжим<small>норма терминалов — по группам</small></Chip>
          {ep.double && <label className="ep-per">по<NumInput integer min={2} aria-label={`Проводов в терминал ${name}`} value={gen.epPer_(ep)}
            onChange={(event) => set({ perTerm: Math.max(2, parseInt(event.target.value, 10) || 2) })} />провода в терминал</label>}
          <Chip checked={!!ep.fold} onChange={(on) => set({ fold: on })}>Складывание жилы<small>зачистка {FOLD_STRIP_MM_} мм, сложить вдвое</small></Chip>
        </> : <Chip checked={ep.double} onChange={(on) => set({ double: on })}>Двойной обжим<small>2 провода в терминал</small></Chip>}
      </div> : <>
        {/* 2РМ / 2РМТ (G2): карточку ставит генератор — строка о ней ниже, у деталей корпуса. */}
        {!ep.sdrTmpl && trunkOnForm && gen.rm2Card_(ep) ? null : <div className={sdrCard ? "ep-sdr" : "ep-sdr tone-warn"}>{sdrCard
          ? <>Паяльный разъём · карточка <span className="code">{sdrCard}</span></>
          : "Тип не распознан — карточку пайки выберите в операциях"}</div>}
        <div className="ep-ter">
          {gen.activeWires_().some((w) => gen.isJacketedCable_(w) && gen.routedWireIdxs_(ep).includes(w.idx)) &&
            <Field label="Разделка оболочки" className="mid"><NumInput unit="мм" aria-label={`Разделка оболочки ${name}`} value={ep.jacket ?? ""} placeholder={coaxHere ? "—" : JACKET_STRIP_MM_} onChange={(event) => set({ jacket: event.target.value })} /></Field>}
          {coaxHere && <Field label="Оплётка" className="mid"><NumInput unit="мм" aria-label={`Оплётка ${name}`} value={ep.shieldStrip ?? ""} placeholder="—" onChange={(event) => set({ shieldStrip: event.target.value })} /></Field>}
          {coaxHere ? <Field label="Диэлектрик" className="mid"><NumInput unit="мм" aria-label={`Диэлектрик ${name}`} value={gen.solderStripText_(ep)} placeholder="—" onChange={(event) => set({ solderStrip: event.target.value })} /></Field>
            : <Field label="Зачистка" className="mid"><NumInput unit="мм" range={gen.usbCores_(ep)} aria-label={`Зачистка ${name}`} value={gen.solderStripText_(ep)} placeholder="5" onChange={(event) => set({ solderStrip: event.target.value })} /></Field>}
          <Field label="Припуск на пайку" className="mid"><NumInput unit="мм" aria-label={`Припуск на пайку ${name}`} value={ep.solderAllow ?? ""} placeholder="0" onChange={(event) => set({ solderAllow: event.target.value })} /></Field>
          {!ep.tutOff && <Field label="Длина ТУТ" className="mid"><NumInput unit="мм" aria-label={`Длина ТУТ ${name}`} value={ep.tutLen} placeholder="20" onChange={(event) => set({ tutLen: event.target.value })} /></Field>}
          {/* Обёртка: поля ряда узкие (.ep-ter > .gfield), названию трубки нужна ширина. */}
          {!ep.tutOff && tutPick.options.length > 1 && <div style={{ flex: "0 1 300px", minWidth: 220 }}><Field label="ТУТ на чашки">
            <select aria-label={`ТУТ на чашки ${name}`} value={ep.tutMat && gen.getCompById(ep.tutMat) ? ep.tutMat : ""} onChange={(event) => set({ tutMat: event.target.value || undefined })}>
              <option value="">{tutPick.comp ? `по Ø провода — ${tutPick.comp.art || tutPick.comp.name}` : "по Ø провода"}</option>
              {tutPick.options.map((c) => <option key={c.id} value={c.id}>{c.art || c.name}</option>)}
            </select></Field></div>}
          <Chip checked={!ep.tutOff} onChange={(on) => set({ tutOff: !on })}>ТУТ на каждый провод</Chip>
          {!ep.tutOff && tutPick.note && <div className="warning-inline" style={{ flexBasis: "100%" }}>ТУТ на чашки: {tutPick.note}. Выберите трубку.</div>}
          <Chip checked={gen.housingOn_(ep)} onChange={(on) => set({ housingOn: on })}>Сборка корпуса после пайки<small>детали корпуса — на кабель до пайки</small></Chip>
          {gen.housingRules_() && housingBlock(ep, name, set)}
        </div>
      </>}
      {braidsHere > 0 && <div className="ep-ter" aria-label={`Оплётки экранов ${name}`}>
        {/* Обёртки: поля ряда узкие (.ep-ter > .gfield), списку контактов и способу нужна ширина. */}
        <div style={{ flex: "1 1 340px", minWidth: 260 }}><Field label="Оплётки на контакты" hint={bundle ? `${braidsHere} шт · ${shieldShare_(braidsHere, bundle.contacts.length)} на контакт` : "пусто — скрутить и изолировать"}>
          <input aria-label={`Оплётки на контакты ${name}`} autoComplete="off" spellCheck={false} value={ep.shieldContacts ?? ""} placeholder="1, 20, 21…" onChange={(event) => set({ shieldContacts: event.target.value })} /></Field></div>
        {bundle && <div style={{ flex: "1 1 380px", minWidth: 300 }}><Field label="Способ" hint={bundle.method ? undefined : <span className="tone-danger">не задан — ЭТК не выпускается</span>}>
          <select aria-label={`Способ присоединения оплёток ${name}`} aria-invalid={!bundle.method || undefined} value={ep.shieldMethod ?? ""} onChange={(event) => set({ shieldMethod: event.target.value as ShieldMethod })}>
            {SHIELD_METHOD_OPTIONS_.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select></Field></div>}
      </div>}
      {conn && <div className="ep-ter" aria-label={`Термоусадка поверх разъёма ${name}`}>
        <Chip checked={!!ep.shrinkOn} onChange={(on) => set({ shrinkOn: on })}>Термоусадка поверх разъёма<small>на корпус и выход проводов</small></Chip>
        {ep.shrinkOn && <>
          <Field label="Термоусадка" className="lead">{selectComps(gen.shrinkCandidates_(), ep.shrinkMat || gen.defaultShrinkComp_()?.id || "", (id) => set({ shrinkMat: id }), `Термоусадка поверх разъёма ${name}`, "— нет ТУТ/ТТК в листе —")}</Field>
          <Field label="Длина" className="mid"><NumInput unit="мм" aria-label={`Длина термоусадки поверх разъёма ${name}`} value={ep.shrinkLen ?? ""} placeholder={SHRINK_LEN_MM_} onChange={(event) => set({ shrinkLen: event.target.value })} /></Field>
        </>}
      </div>}
      {/* Размер ветви на схеме жгута по КД (владелец 18.10): только чертёж, длины резки и операции не меняет. */}
      {complex && conn && <div className="ep-ter" aria-label={`Ветвь по КД ${name}`}>
        <Field label="Ветвь по КД" className="mid" hint={ep.kdBranch?.trim() ? undefined : "по длинам проводов"}>
          <NumInput unit="мм" aria-label={`Ветвь по КД ${name}, мм`} value={ep.kdBranch ?? ""} placeholder="по длинам"
            onChange={(event) => set({ kdBranch: event.target.value })} /></Field>
      </div>}
      {cableLines.map((line) => <div className="ep-cable" key={line.key} aria-label={`Кабель ${line.name} на ${name}`}>
        <span>Кабель <b>{line.name}</b>: жил здесь <b>{line.here}</b> из {line.total}{line.others.length > 0 && ` · остальные — ${line.others.join(", ")}`}</span>
        {line.shieldHere.length > 0 && <span>экран — на контакт <b>{line.shieldHere.join(", ")}</b></span>}
        {bundle && <span>оплётки — на контакты <b>{bundle.contacts.join(", ")}</b></span>}
        {line.shieldIdle > 0 && <span>экран{line.shieldIdle > 1 ? ` ×${line.shieldIdle}` : ""} — скрутить и изолировать</span>}
        {line.idle.length > 0 && <span className="tone-warn">не задействованы {line.idle.join(", ")} — обрезать и изолировать</span>}
      </div>)}
      {!complex && pinEnd && <PinoutEditor end={pinEnd} open={!!pinOpen[ep.id]} onOpen={(open) => setPinOpen((current) => ({ ...current, [ep.id]: open }))}
        onConfirm={() => { setS((current) => confirmPinout(D, current, ep.id)); setPinOpen((current) => ({ ...current, [ep.id]: false })); }}
        onPins={(wireIdx, value) => {
          const pins = { ...(ep.pins || {}) };
          if (value) pins[wireIdx] = value; else delete pins[wireIdx];
          update((current) => syncRoutes(D, updateEndpoint(D, current, ep.id, { pins })));
        }} />}
    </div>;
  }

  function coaxSideBlock(side: Side) {
    const s = side === "A" ? S.coax.sideA : S.coax.sideB;
    const info = gen.coaxInfo(side);
    const pinKey = side === "A" ? "pinA" : "pinB";
    const coverKey = side === "A" ? "coverA" : "coverB";
    const add = coaxAdd[side] || {};
    const addValue = (key: string, fallback = "") => add[key] ?? fallback;
    const setAdd = (key: string, value: string) => setCoaxAdd((current) => ({ ...current, [side]: { ...(current[side] || {}), [key]: value } }));
    const pin = S.coax[pinKey] === "внутри корпуса" || S.coax[pinKey] === COAX_PIN_COLLET || S.coax[pinKey] === COAX_PIN_CRIMP ? S.coax[pinKey] : "пайка";
    return <div className="ep-card">
      <div className="ep-head"><span className="ep-title">{s ? s.art : side === "A" ? "в составе нет разъёма" : "—"}</span><span className="ep-kind">из состава</span></div>
      <div className="ep-grid coax">
        <div className="gfield"><span className="gfield-label">Тип пина</span>
          <Seg label={`Тип пина ${endRu(side)}`} value={pin} options={[["пайка", "Пайка"], ["внутри корпуса", "Пайка внутри корпуса"], [COAX_PIN_CRIMP, "Обжим"], [COAX_PIN_COLLET, "Цанга, без пайки"]]}
            onChange={(value) => update((current) => syncCoverRow_({ ...current, coax: { ...current.coax, [pinKey]: value } }, side))} /></div>
        {S.coax[pinKey] === "внутри корпуса" && <div className="gfield"><span className="gfield-label">Крышка (угловой разъём)</span>
          <Seg label={`Крышка ${endRu(side)}`} value={S.coax[coverKey]} options={[["", "Без крышки"], ["обжим", "Обжим"], ["винт", "Винт"]]}
            onChange={(value) => update((current) => ({ ...current, coax: { ...current.coax, [coverKey]: value } }))} /></div>}
      </div>
      <div className={info.missing ? "coax-info tone-danger" : "coax-info"}>{info.text}</div>
      {s?.parts && <div className="coax-info">Состав конца: {s.parts.map((part) => `${part.art}${part.qty > 1 ? ` ×${part.qty}` : ""}`).join(" · ")}</div>}
      {info.missing && <div className="coax-add">
        <span className="gfield-label">Нет в БД.КОАКС — введите размеры и добавьте</span>
        <div className="opt-grid">
          <Field label="Тип / серия" className="span2"><input value={addValue("type")} placeholder="напр. SMA-male R/A" onChange={(event) => setAdd("type", event.target.value)} /></Field>
          <Field label="Провод" className="span2"><input value={addValue("wire", gen.coaxBomCable_())} onChange={(event) => setAdd("wire", event.target.value)} /></Field>
          {/* D1–D3 — у кабеля (СПР.КАБ), у разъёма только длины разделки. */}
          {(["l1", "l2", "l3", "lPlus", "lMinus"] as const).map((key) => <Field key={key} label={{ l1: "L1", l2: "L2", l3: "L3", lPlus: "L+", lMinus: "L−" }[key]}>
            <NumInput unit="мм" aria-label={`${key} ${side}`} placeholder="—" value={addValue(key)} onChange={(event) => setAdd(key, event.target.value)} /></Field>)}
        </div>
        <button className="secondary small" disabled={busy} onClick={() => void saveCoaxToDb(side)}>Добавить в БД.КОАКС</button>
      </div>}
    </div>;
  }

  /** Операция генератора строкой таблицы: название (код карточки — серым), карточка, времена. Та же строка стоит в
      общем списке и в открытом блоке схемы. */
  function opItem(spec: OpSpec, number: number) {
    const row = gen.opRow(spec);
    const code = cards.byId.get(row.templateId)?.code || "";
    const groups = reworkTab ? cards.groups.map(([label, items]): [string, CardOption[]] => [label, items.filter((item) => reworkTemplateFits(spec.type, item.code))]).filter(([, items]) => items.length) : cards.groups;
    const setTime = (key: "tPrep" | "tOp" | "tMachine", value: string) => setS((current) => ({ ...current, times: { ...current.times, [spec.opKey]: { ...row.times, [key]: value, fp: opFingerprint(sameLetters(spec), current.endpoints) } as StampedTimes } }));
    const own = S.times[spec.opKey] as StampedTimes | undefined;
    const unverified = !!own && own.fp === undefined && own.tmpl === row.templateId;
    const confirmTime = () => setS((current) => ({ ...current, times: { ...current.times, [spec.opKey]: { ...current.times[spec.opKey], fp: opFingerprint(sameLetters(spec), current.endpoints) } as StampedTimes } }));
    return <div className={row.templateId ? "op-row" : "op-row is-off"} key={spec.opKey}>
      <span className="op-num">{number}</span>
      <div className="op-name"><span className="op-title">{spec.label}</span>{code && <small className="op-code">{code}</small>}</div>
      <div className="op-card">
        <CardSelect label={`Карточка: ${spec.label}`} value={row.templateId} groups={groups} byId={cards.byId} warn={!row.templateId}
          onChange={(id) => update((current) => ({ ...current, selectedTemplates: { ...current.selectedTemplates, [spec.opKey]: id }, manualTemplates: current.manualTemplates.includes(spec.opKey) ? current.manualTemplates : [...current.manualTemplates, spec.opKey] }))} />
        {row.noNorm ? <small className="op-nodb tone-warn" title="Норма карты — на короткий отрезок; для трубки на ствол время ставит технолог">норма не задана — поставьте</small>
          : row.matched ? <CheckMark title={`Нормы из БД.ОП: ${row.matched.opName}${row.matched.opNumber ? ` · ${row.matched.opNumber}` : ""}`} />
          : <small className="op-nodb">{row.templateId ? "нет в БД.ОП — время вручную" : reworkTab ? "выберите карточку" : "без карточки не войдёт в ТК"}</small>}
        {unverified && <small className="op-nodb tone-warn op-time-old">время введено раньше — проверьте <button type="button" className="link-button" onClick={confirmTime}>Верно</button></small>}
      </div>
      {OP_TIMES.map(([key, , aria]) => <NumInput key={key} unit="сек" min={0} placeholder={row.noNorm && key === "tOp" ? "—" : "0"} aria-label={`${aria}: ${spec.label}`}
        value={row.times[key]} onChange={(event) => setTime(key, event.target.value)} />)}
    </div>;
  }

  const rulesRows = rulesAsk ? gen.rulesDiff_().map((row, i) => ({ ...row, n: i + 1 })) : [];
  const rulesWindow = rulesAsk && <PageWindow label="Перевести карту на новые правила генератора" size="table" close={() => setRulesAsk(false)}><div className="panel">
      <GenWindowHead title={`Перевести ${card.project} · ${card.item_index} на новые правила генератора?`} close={() => setRulesAsk(false)} />
      <p>{rulesRows.length ? `Изменится ${rulesRows.length} ${plural(rulesRows.length, "пункт", "пункта", "пунктов")} — всё, что в собранной карте будет иначе. До сохранения перевод можно вернуть.`
        : "Сборка по новым правилам не отличается от нынешней."}</p>
      {rulesRows.length > 0 && <DataTable label="Что изменится" rows={rulesRows} rowKey={(row) => String(row.n)} renderAll columns={RULES_COLUMNS} />}
      {rulesRows.length > 0 && Object.keys(accepted).length > 0 && <p className="opt-note">Принятые замечания с названием конца нужно принять заново.</p>}
      {/* Подвал окна липкий: «Перевести» видна при длинном списке (на 1366 — 28 строк). */}
      <div className="form-actions" style={{ position: "sticky", bottom: 0, zIndex: 2, background: "var(--card)", padding: "10px 0", borderTop: "1px solid var(--border)" }}>
        <button type="button" className="secondary" onClick={() => setRulesAsk(false)}>Отмена</button>
        <button type="button" className="primary" onClick={() => { update(convertRules_); setRulesAsk(false); }}>Перевести</button>
      </div>
    </div></PageWindow>;
  const discardWindow = discardAsk && <PageWindow label="Удалить черновик ЭТК" width={560} close={() => setDiscardAsk(false)}><div className="panel">
      <GenWindowHead title={`Удалить черновик ЭТК ${card.project} · ${card.item_index}?`} close={() => setDiscardAsk(false)} />
      {/* Проекта нет (сервер: «Карточка набора … не найдена») — собрать ЭТК заново не из чего: диалог не обещает пересборку. */}
      <p>{/^Карточка набора «.+» не найдена/.test(kitError ?? "")
        ? <>Собранный черновик от {formatServerMoment(card.updated_at)} пропадёт. Проекта больше нет: после удаления собрать ЭТК заново будет нельзя.</>
        : <>Собранный черновик от {formatServerMoment(card.updated_at)} пропадёт; форма генератора останется, ЭТК можно собрать заново.</>}</p>
      <div className="form-actions">
        <button type="button" className="secondary" onClick={() => setDiscardAsk(false)}>Отмена</button>
        <button type="button" className="primary danger" onClick={() => void deleteGenerated()}>Удалить черновик</button>
      </div>
    </div></PageWindow>;
  if (kitError) {
    // «Карточка набора «614К.1» не найдена» (сервер, gone) — проект удалён: состав КБ не прочитать (обход 08.12, TC-23).
    const gone = /^Карточка набора «(.+)» не найдена/.exec(kitError);
    const text = gone ? `Проекта «${gone[1]}» больше нет — состав ${card.item_index} не прочитать, собрать или пересобрать ЭТК нельзя.` : kitError;
    return <div className="tcgen">
      <div className="error-banner" role="alert">{text}</div>
      {card.document && card.status !== "Выдана" && <div className="gen-foot">
        <button className="secondary danger" disabled={busy} onClick={() => setDiscardAsk(true)}>Удалить черновик ЭТК</button>
      </div>}
      {discardWindow}
    </div>;
  }
  if (!refs || !kit) return <div className="tcgen"><div className="empty">Читаю состав {card.item_index}…</div></div>;
  if (restoring === card.id) return <div className="tcgen"><div className="empty" role="status">Восстанавливаю форму из {issuedCard ? "выданной" : "собранной"} ЭТК…</div></div>;

  const wrapOpts = gen.wrapCandidates().list;
  const capTubes = gen.capTubes();
  const tailMode = tailModeOf(S);
  const tailCount = gen.tailEnds_().length;
  const lugTypeList = gen.lugTypes_();
  const lugType = gen.tailLugType_();
  const lugPlan = gen.tailLugPlan_();
  const splMethod = gen.splMethod_();
  const sleeveComps = gen.spliceSleeveComps_();
  const spliceSlots = gen.spliceSlots_();
  // Порядок надевания по слоям — как его строит генератор: лента под оплётку и оплётка идут до обжима, лента поверх — последней операцией.
  const wrapName = (slot: { mat: string }) => { const c = gen.getCompById(slot.mat); return c ? c.art || c.name : ""; };
  const wrapUsed = S.wrap.enabled ? S.wrap.slots.slice(0, complex ? 4 : 1).filter((slot) => slot.mat && wrapName(slot)) : [];
  const hasBraid = wrapUsed.some((slot) => slot.kind === "braid");
  // Рукав «на ствол» и нитяной бандаж (G1) — «Сложная сборка» по правилам генератора 17.12.
  const trunkOn = trunkOnForm;
  const wrapPlan = [
    ...wrapUsed.filter((slot) => slot.kind === "under" && hasBraid).map((slot) => `${wrapName(slot)} — лента первым слоем, до оплётки`),
    ...wrapUsed.filter((slot) => slot.kind === "braid").map((slot) => {
      const kind = gen.sleeveKind_(gen.getCompById(slot.mat));
      const shrinkLayer = trunkOn && gen.shrinkLayers_().some((layer) => layer.comp.id === slot.mat);
      if (shrinkLayer && slot.where === "trunk") return `${wrapName(slot)} — термоусадка на ствол одним отрезком: надеть и усадить в изделии до монтажа второго конца`;
      if (shrinkLayer) return `${wrapName(slot)} — термоусадка на ветвь: надеть и усадить в ПФ ветви, после монтажа её разъёма`;
      if (trunkOn && slot.where === "trunk") return `${wrapName(slot)} — на ствол одним отрезком, в изделии после ветвей, до разъёмов второй стороны`;
      return `${wrapName(slot)} — ${kind === "braid" ? "оплётка, до обжима контактов и термоусадки" : `${SLEEVE_KINDS_[kind].noun.toLowerCase()}, до монтажа второго конца; не усаживается`}`;
    }),
    ...wrapUsed.filter((slot) => slot.kind === "tape" || (slot.kind === "under" && !hasBraid)).map((slot) => `${wrapName(slot)} — лента последней операцией, после монтажа`),
  ];
  const spliceRows = complex ? gen.spliceRows_(true) : [];
  const spliceEndKey = (end: WireEnd) => `${end.idx}:${end.unit}:${end.side}`;
  const parseSpliceEnd = (value: string): WireEnd | null => { const [idx, unit, side] = value.split(":"); return side === "A" || side === "B" ? { idx: Number(idx), unit: Number(unit), side } : null; };
  const spliceUnitOf = (end: WireEnd) => pinUnitList.find((u) => u.idx === end.idx && u.unit === end.unit);
  /** «№ 1.2 CCCU-4G · красный — конец А»: номер провода как на схеме соединений («кабель.жила»). */
  const spliceEndText = (end: WireEnd) => { const u = spliceUnitOf(end); return `${u ? `№ ${u.num} ${u.name || "провод"}${u.colorName ? ` · ${u.colorName}` : ""}` : "провод"} — конец ${endRu(end.side)}`; };
  const freeSpliceEnds = complex ? pinUnitList.filter((u) => !u.shield).flatMap((u) => (["A", "B"] as const).map((side) => ({ idx: u.idx, unit: u.unit, side })))
    .filter((end) => !(S.splices || []).some((sp) => sp.ends.some((e) => e.idx === end.idx && e.unit === end.unit && e.side === end.side))) : [];
  // «Распиновка и сростки» (владелец 25.10): таблица жил — оба конца в одной строке.
  const ptConns = complex ? pinConns(pinEnds, S, pinCounts, pinNames) : [];
  const ptRows = complex ? pinRows(ptConns, pinUnitList, S, pinEnds).map((row) => {
    const lugs = (["A", "B"] as const).filter((side) => gen.physicalAt_({ idx: row.idx, unit: row.unit, side }).kind === "lug");
    return { ...row, length: Number(S.wires.find((w) => w.idx === row.idx)?.length) || 0,
      cells: { ...row.cells, ...Object.fromEntries(lugs.map((side) => [side, { ...row.cells[side], value: "lug", text: "Наконечник" }])) },
      problems: row.problems.filter((text) => !(lugs.length && text === "Провод никуда не идёт") && !lugs.some((side) => text === row.endProblems?.[side])) };
  }) : [];
  const ptSplices = complex ? spliceLines(S, pinUnitList, ptConns) : [];
  // Topology is opt-in: opening a legacy draft does not migrate its physical assignments.
  const withTopology = (current: GenState): GenState => current.topology ? current : { ...current, topology: { version: 1 } };
  const changeTopology = (patch: Partial<PhysicalTopology>) => update((current) => ({ ...current, topology: { ...current.topology, version: 1, ...patch } }));
  const setAttachment = (end: WireEnd, at: EndAttachment) => update((current) => {
    const cleared = leaveJoin(D, withTopology(current), end);
    return { ...cleared, topology: { ...cleared.topology, version: 1, ends: [...(cleared.topology?.ends || []).filter((e) => !sameWireEnd(e.end, end)), { end, at }] } };
  });
  const lugMaterials: MaterialOption[] = [
    ...components.filter((c) => /наконеч|ншв|нки|нви|нкв|ншп/i.test(`${c.type} ${c.art} ${c.name}`) || (D.lugRecords || []).some((r) => lugArt(r) === c.art))
      .map((c) => ({ label: `${c.art || c.name} · из состава`, material: { compId: c.id } })),
    ...(D.lugRecords || []).filter((r) => !r.archived).map((r) => ({ label: `${lugArt(r)} · ${r.type} · БД`, material: { art: lugArt(r), name: r.type } })),
  ];
  const tubeMaterials: MaterialOption[] = [
    ...gen.shrinkCandidates_().map((c) => ({ label: `${c.art || c.name} · из состава`, material: { compId: c.id } })),
    ...(D.markMats || []).filter((m) => !m.archived && /^(тут|ттк)$/i.test(m.group)).map((m) => ({ label: `${m.name} · БД`, material: { art: m.art || m.name, name: m.name } })),
  ];
  const tubeTargets: Parameters<typeof TopologyTubes>[0]["targets"] = complex ? [
    ...pinUnitList.filter((u) => !u.shield).flatMap((u) => (["A", "B"] as const).flatMap((side) => {
      const end = { idx: u.idx, unit: u.unit, side };
      const ends = (["A", "B"] as const).map((s) => ({ ...end, side: s }));
      const at = gen.physicalAt_(end);
      const branch = { label: `Ветвь · ${spliceEndText(end)}`, target: { kind: "branch" as const, end }, ends };
      return at.kind === "pin" && S.endpoints.find((ep) => ep.id === at.epId)?.method === "solder"
        ? [branch, { label: `Чашка · ${spliceEndText(end)}`, target: { kind: "cup" as const, end }, ends }] : [branch];
    })),
    ...ptSplices.map((sp) => ({ label: `Сросток ${sp.label}`, target: { kind: "splice" as const, spliceId: sp.id }, ends: sp.ends.map((e) => e.end) })),
  ] : [];
  const hsComps = S.hs.rows.map((row) => ({ row, comp: gen.hsComp_(row.compId), skip: gen.hsRowSkip_(row) }));
  const hsOptions = gen.hsTubeOptions_();
  const marks = gen.markComps_();
  const wireMarkList = gen.wireMarkList_();
  // Прозрачная трубка поверх метки, что подобрал генератор: «ТУТ(HF) 4/2 прозрачная, 25 мм».
  const wireMarkCoverCut = ops.find((op) => op.opKey === "cutWireMarkCover");
  // Ø трубки, что уйдёт на печать (по выбранной трубке состава или БД.МАТ) — в подписи «по Ø провода».
  const wireMarkPrint = ops.find((op) => op.opKey === "cutWireMark")?.markMedia;
  const wireMarkPrintedTube = wireMarkPrint?.kind === "tube" ? wireMarkPrint.sizeMm : undefined;
  const wireMarkCover = wireMarkCoverCut ? `${wireMarkCoverCut.tutName || wireMarkCoverCut.tutArt}, ${String(wireMarkCoverCut.tutParts?.[0]?.len || "").replace(".", ",")} мм` : "";
  const kdMarks = S.markRows.filter((row) => row.text.trim() || row.target.trim());
  const markPlanNow = markPlan(ops, S.mark ? S.markRows : []);
  const typical = S.tab !== "coax" && !manualTab && !reworkTab;
  const epsA = gen.endpointsOnSide_("A"), epsB = gen.endpointsOnSide_("B");
  const sidesFull = !epsA.length || !epsB.length;
  // «Жил» видно всегда: кабель без записи в БД.ПРОВ и без «4x0,5» в названии иначе нельзя сделать многожильным.
  const anyCores = S.wires.length > 0;
  /** Ветви с оплёткой «Сложной сборки»: позиционное обозначение разъёма и его собственный отрезок (пусто — поровну). */
  const braidCuts = complex ? S.endpoints.filter(gen.braidEp_).map((ep) => ({ name: ep.label || gen.endName_(ep), own: (ep.braidLen || "").trim().replace(",", ".") })) : [];
  const braidBranches = complex && S.wrap.enabled ? S.endpoints.filter((ep) => gen.braidEp_(ep) || (ep.side === gen.branchSide_() && !!ep.connId && (ep.braidLen ?? "").trim() === "0")).map((ep) => ({ id: ep.id, key: sideRu_(ep.side) + gen.endpointOrdinal_(ep), name: ep.label || gen.endName_(ep), own: ep.braidLen ?? "", placeholder: gen.braidLenDefault_() })) : [];
  const braidSummary = (() => {
    const first = S.wrap.slots.find((slot) => slot.kind === "braid" && slot.mat && !(trunkOn && slot.where === "trunk"));
    if (!braidCuts.length || !first) return "";
    const cuts = braidCuts.map((c) => ({ ...c, len: parseDecimal_(c.own || gen.braidLenDefault_(first.len)) }));
    const total = cuts.reduce((sum, c) => sum + c.len, 0);
    return `Отрезки по ветвям: ${cuts.map((c) => `${c.name} ${c.len || "—"}`).join(" · ")} мм${total ? `, всего ${total} мм` : ""}.`;
  })();
  const wireCols = `wire-row${S.advancedLength ? " adv" : ""}${anyCores ? " cores" : ""}`;
  const warning = typical ? gen.complexWarning() : "";
  const opsCount = manualTab ? manual.ops.length : ops.length;
  const summary = `${opsCount} ${plural(opsCount, "операция", "операции", "операций")} · партия ${partQty} шт`;

  // ── «Проверка»: всё, что генератор не решил сам или что выглядит неверно (genCheck.ts), одним списком ──
  const previewCard = pf.card as (ProjectTechcard & { changes?: PreviewChange[] | null }) | null;
  const formCheck = manualTab ? null : gen.validate();
  // Правила генератора (1462): выданная карта сама их не меняет. Карта по прежним правилам — тихая строка с «Перевести на
  // новые…»: окно с полным списком изменений; перевод до сохранения — обратимый («Вернуть прежние»).
  const savedConfig = card.document?.build_config as { genRules?: unknown; endLetters?: unknown } | undefined;
  const savedRules = Number(savedConfig?.genRules) || 0;
  // Без INS_TUT_long сборка пишет метку 3 и новой карте: после сохранения в карте то же, что соберёт форма, — переводить и
  // возвращать нечего.
  const asSaved = !!formCheck && !formCheck.error && (Number(formCheck.cfg.genRules) || 0) === savedRules && formCheck.cfg.endLetters === savedConfig?.endLetters;
  const rulesTab = !manualTab && (S.tab === "inter" || S.tab === "complex") && !!card.document?.build_config;
  const oldRules = rulesTab && rulesChange;
  const switchedUnsaved = rulesTab && !gen.rulesBehind_() && savedRules < GEN_RULES_ && !asSaved;
  const rulesLine = oldRules ? <div className="gen-rules-line" role="note" style={RULES_LINE_STYLE}>Карта собрана по прежним правилам генератора · <button type="button" className="link-button" onClick={() => setRulesAsk(true)}>Перевести на новые…</button></div>
    : switchedUnsaved ? <div className="gen-rules-line" role="note" style={RULES_LINE_STYLE}>Карта переведена на новые правила генератора — не сохранено · <button type="button" className="link-button"
      onClick={() => update((current) => withEndNames_(rulesFromConfig(current, card.document?.build_config)))}>Вернуть прежние</button></div> : null;
  const previewOps = (previewCard?.document?.operations as Array<Record<string, unknown>> | undefined) ?? [];
  // Предупреждения сервера в собранной из формы ЭТК: без принятия выпуск сервер не пропустит.
  const previewShown = !!previewCard && (manualTab ? step === "check" : !formCheck?.error);
  const serverWarnings = previewShown ? ((previewCard?.document?.warnings as unknown[] | undefined) ?? []).map(String) : [];
  const checks: CheckItem[] = collectChecks({
    conflict: failure?.conflict ? failure.text : undefined,
    serverError: failure && !failure.conflict ? failure.text : !manualTab && pf.error ? pf.error : undefined,
    topology: topologyProblems,
    numbers: [...numErrors.values()].filter((item) => item.input?.isConnected !== false).map((item) => ({ label: item.label, error: item.error, text: gen.fieldText_(item.label) })),
    formError: formCheck?.error ? { text: formCheck.error, field: formCheck.field } : null,
    routeProblem: !manualTab && !reworkTab && routeOverride ? routeProblem(routeOverride, routeOps, finalName) || undefined : undefined,
    manualProblem: manualTab ? manualProblem(manual, finalName) || undefined : undefined,
    pinout: reworkTab ? [] : pinOpenEnds.map((end) => ({ id: end.id, key: end.name ?? end.key, conn: end.conn })),
    wiring: manualTab ? [] : wiringWarnings(wiringGaps, pinEnds.find((end) => end.wires.some((w) => wiringGaps.loose.some((row) => row.idx === w.idx)))?.id ?? pinEnds[0]?.id),
    terminals: manualTab ? [] : terminalWarnings(gen.similarTerminals_()),
    unusedKit: formCheck?.error || !formCheck ? [] : kitOutside(formCheck),
    canRemoveKit: !!kitEdit,
    warnings: formCheck && !formCheck.error ? formCheck.warnings : [],
    savedManualTab: savedManual && !manualTab ? TABS.find(([key]) => key === S.tab)?.[1] : undefined,
    opsWithoutCard: manualTab ? [] : ops.map((spec, index) => ({ label: spec.label, number: index + 1, off: !gen.opRow(spec).templateId })).filter((op) => op.off),
    preview: previewCard && previewShown ? {
      warnings: serverWarnings, operations: previewOps, hasRoute: manualTab || !!etkRouteOf(previewCard.document),
    } : null,
    // Номера операций сервера — по операциям с карточкой (они и уходят в сборку).
    opLabels: routeSpecs.map((spec) => spec.label),
  });
  // Что уйдёт принятым при выпуске — то же уходит в предпросмотр (эффект выше сверит и повторит запрос).
  sentAcceptedRef.current = JSON.stringify(acceptedEntries(accepted, checks, serverWarnings));
  const blocking = blockingCount(checks);
  const left = openCount(checks, accepted);
  const changes = issuedCard && previewCard && Array.isArray(previewCard.changes) ? previewCard.changes : null;
  const noChange = changes !== null && changes.length === 0;
  const previewBusy = (!manualTab || step === "check") && !!buildPreview && pf.loading;
  const issueLabel = issuedCard ? `Выпустить ревизию ${card.revision + 1}` : "Выпустить ЭТК";
  // Без права выпуска: у черновика есть «Сохранить черновик ЭТК»; у выданной ЭТК кнопок записи нет — форма
  // сохраняется сама (черновик формы), ревизию выпускает другой.
  // Оплётки на контакты без способа (G4): способ решает заказчик — черновик сохраняется, выпуск закрыт и принятием не открывается.
  const braidOpen = manualTab ? [] : gen.shieldMethodOpen_().map((ep) => (ep.label || "").trim() || gen.endName_(ep));
  const why = busy ? "" : blocking ? `Выпуск закрыт: исправьте ${blocking} ${plural(blocking, "блокирующую строку", "блокирующие строки", "блокирующих строк")}`
    : braidOpen.length && canIssue ? `Выпуск закрыт: не задан способ присоединения оплёток к контактам (${braidOpen.join(", ")})`
    : !canIssue ? (issuedCard ? "Ревизию выпускает сотрудник с правом выпуска ЭТК" : "Выпускает технолог с правом «Техкарты проектов» — сохраните черновик")
      : previewBusy ? "Собираю ЭТК для проверки…" : noChange ? "Изменений нет — новая ревизия не нужна" : "";
  const checkSub = blocking ? `блокирует ${blocking} · осталось ${left}` : left ? `осталось ${left} из ${checks.length}` : checks.length ? `все ${checks.length} проверены` : "замечаний нет";
  const issueSub = issuedCard ? `действует ревизия ${card.revision}${card.issued_at ? ` · выдана ${formatServerMoment(card.issued_local || card.issued_at)}` : ""}`
    : card.document ? `черновик от ${formatServerMoment(card.updated_at)}, не выпущен` : "ЭТК ещё не собрана";

  const sideSection = (side: Side) => {
    const list = side === "A" ? epsA : epsB;
    const addButton = complex && <button type="button" className="btn-link" aria-label={`Добавить разъём на сторону ${endRu(side)}`} onClick={() => update((current) => addEndpoint(current, side))}>+ Разъём</button>;
    if (!list.length) return <section key={side} className="gsec full ep-side is-empty" aria-label={`Сторона ${endRu(side)}`}>
      <div className="gsec-head"><h3>Сторона {endRu(side)}</h3><span className="gsec-meta">{side === "B" && !complex ? "разъёма нет — свободные концы" : "разъёма нет"}</span>{addButton}</div>
    </section>;
    return <section key={side} className={sidesFull ? "gsec full ep-side" : "gsec ep-side"} aria-label={`Сторона ${endRu(side)}`}>
      <div className="gsec-head"><h3>Сторона {endRu(side)}</h3><span className="gsec-meta">{list.length} {plural(list.length, "разъём", "разъёма", "разъёмов")}</span>{addButton}</div>
      {list.map(endpointCard)}
    </section>;
  };

  const twistToggle = <Toggle key="twist" checked={S.twist.enabled} title="Свивка" hint="пары, группы из трёх и больше или все провода вместе" onChange={(on) => update((current) => {
    const auto = makeGen(D, current).autoDetectTwistPairs();
    const pairs = on && !current.twist.pairs.length ? (auto.length ? auto.map(([a, b]) => ({ a: String(a), b: String(b) })) : [{ a: "", b: "" }]) : current.twist.pairs;
    return { ...current, twist: { ...current.twist, enabled: on, pairs } };
  })}>
    <Seg label="Как свивать" value={S.twist.mode} options={[["pairs", "Пары и группы"], ["all", "Все вместе"]]}
      onChange={(mode) => update((current) => ({ ...current, twist: { ...current.twist, mode } }))} />
    {S.twist.mode === "pairs" ? <TwistGroups rows={S.twist.pairs} wires={active.map((w, pos) => ({ pos, label: compLabel(w.compId) }))} problems={gen.twistProblems_()}
      onChange={(pairs) => update((current) => ({ ...current, twist: { ...current.twist, pairs } }))}
      onAuto={() => update((current) => {
        const auto = makeGen(D, current).autoDetectTwistPairs();
        return { ...current, twist: { ...current.twist, pairs: auto.length ? auto.map(([a, b]) => ({ a: String(a), b: String(b) })) : [{ a: "", b: "" }] } };
      })} /> : <div className="chip-row">{active.map((w, pos) => <Chip key={w.idx} checked={gen.twistWireIndices_().includes(pos)} onChange={() => update((current) => {
      const now = makeGen(D, current).twistWireIndices_();
      return { ...current, twist: { ...current.twist, wires: now.includes(pos) ? now.filter((i) => i !== pos) : [...now, pos] } };
    })}>{compLabel(w.compId)}</Chip>)}</div>}
    <div className="opt-grid">
      <Field label="Шаг свивки"><NumInput unit="мм" aria-label="Шаг свивки" value={S.twist.pitch} placeholder="—" onChange={(event) => twistPitchInput(event.target.value)} /></Field>
      <Field label="Z₀"><NumInput unit="Ом" aria-label="Z0" value={S.twist.z0} placeholder="по шагу" onChange={(event) => twistZ0Input(event.target.value)} /></Field>
      <Field label="Ø провода"><NumInput unit="мм" aria-label="Ø провода" className={gen.twistDiaValue().trim() ? undefined : "is-warn"} value={gen.twistDiaValue()} placeholder="из базы монтажных"
        onChange={(event) => update((current) => ({ ...current, twist: { ...current.twist, dia: event.target.value, diaManual: !!event.target.value.trim() } }))} /></Field>
    </div>
    {diaMissing.length > 0 && <small className="opt-note tone-danger">⚠ {WIRE_DIA_MISSING_}: {diaMissing.map((name) => `«${name}»`).join(", ")}</small>}
    {diaOld.length > 0 && <small className="opt-note tone-warn">⚠ {WIRE_DIA_OLD_}: {diaOld.map((name) => `«${name}»`).join(", ")}</small>}
    {note.text && <small className={note.explicit ? "opt-note" : "opt-note tone-danger"}>{note.text}{note.warn && <><br /><span className="tone-danger">⚠ {note.warn}</span></>}</small>}
  </Toggle>;

  const sleeveWarning = typical ? gen.sleeveWarning_() : "";

  /** Провод не найден в БД.ПРОВ, но есть строка, чья марка только добавляет слова («ParLan … Cat5e» и «… Cat5e PVC …»): как в ЭТК —
   *  «похожая строка», значения из неё не берутся; технолог сам решает, брать ли её марку в название (14.12.2026). */
  function cableSimilarRow(w: WireEntry, n: number) {
    const comp = w.compId ? gen.getCompById(w.compId) : null;
    if (!comp) return null;
    const markKey = compMarkKey(comp.art);
    const taken = comp.art ? S.compMarks?.[markKey] : undefined;
    if (taken) return <div className="cable-regroup" role="status" key="similar">
      <span>{`В карте «${comp.art || taken}» уйдёт под маркой из БД: «${taken}»`}</span>
      <button type="button" className="secondary small" aria-label={`Кабель ${n + 1}: вернуть название из состава`}
        onClick={() => update((current) => { const { [markKey]: _drop, ...rest } = current.compMarks || {}; return { ...current, compMarks: rest }; })}>Вернуть как в составе</button>
    </div>;
    if (gen.cableRecOf_(comp)) return null;
    const similar = gen.cableSimilarOf_(comp);
    if (!similar.length) return null;
    const label = comp.art || comp.name;
    return <div className="cable-regroup" role="status" key="similar">
      <span>{`«${label}» не найден в БД; похожая строка: ${similar.map((mark) => `«${mark}»`).join(", ")}`}</span>
      {comp.art && similar.map((mark) => <button key={mark} type="button" className="secondary small" aria-label={`Кабель ${n + 1}: взять марку «${mark}» в название`}
        onClick={() => update((current) => ({ ...current, compMarks: { ...current.compMarks, [markKey]: mark } }))}>
        {similar.length > 1 ? `Взять «${mark}»` : "Взять марку из БД"}</button>)}
    </div>;
  }
  /** «Термоусадка на срез оболочки» строки «Кабели» (владелец 15.10: «это настройка провода, а не разъёма»): стороны, где
   *  кабель заведён в разъём, трубка из состава и длина (пусто — 25 мм). */
  function cableJacketShrinkRow(w: WireEntry, n: number) {
    if (!gen.isJacketedCable_(w)) return null;
    const sides = (["A", "B"] as Side[]).filter((side) => gen.cableEnds_(side).some((x) => x.w.idx === w.idx));
    if (!sides.length) return null;
    const js = gen.cableJacketShrink_(w);
    const on = sides.some((side) => !!js?.[side]);
    const set = (patch: Partial<CableJacketShrink>) => update((current) => setCableJacketShrink(D, current, w.idx, patch));
    return <div className="cable-js" role="group" aria-label={`Термоусадка на срез оболочки, кабель ${n + 1}`}>
      <span className="cable-js-cap">Термоусадка на срез оболочки</span>
      {sides.map((side) => <Chip key={side} checked={!!js?.[side]} onChange={(value) => set({ [side]: value })}>{endRu(side)}</Chip>)}
      {on && <>
        <Field label="Трубка" className="cable-js-tube">{selectComps(gen.shrinkCandidates_(), js?.mat || gen.defaultJacketShrinkComp_()?.id || "", (id) => set({ mat: id }),
          `Трубка на срез оболочки, кабель ${n + 1}`, "— нет ТУТ/ТТК в составе —")}</Field>
        <Field label="Длина" className="cable-js-len"><NumInput unit="мм" aria-label={`Длина трубки на срез оболочки, кабель ${n + 1}`} value={js?.len ?? ""}
          placeholder={JACKET_SHRINK_LEN_MM_} onChange={(event) => set({ len: event.target.value })} /></Field>
      </>}
    </div>;
  }

  // Обработка — по смыслу: концы провода, жгут целиком, автомат при резке. Пустая группа не показывается.
  /** Артикул разъёма конца (заливка выбирает концы по разъёму). */
  const artOfConn = (e: Endpoint) => { const c = gen.getCompById(e.connId); return c ? c.art || c.name || "" : ""; };
  // Правила 3: компаунд, засеянный «Герметизацией», — у «Заливки компаундом», герметизация им не включена.
  const sealOn = S.seal.enabled && (!gen.groupRules_() || !gen.compoundComps().some((c) => c.id === S.seal.mat));
  const ends = [
    // «Зачистка свободных концов» работает только без стороны В (как «Лужение»): при разъёмах В хвосты — в «Свободных концах».
    !hasB && <Toggle key="free" checked={S.freeStrip.enabled} title="Зачистка свободных концов" hint={`без стороны ${endRu("B")}, без лужения`}
      onChange={(on) => update((current) => ({ ...current, freeStrip: { ...current.freeStrip, enabled: on } }))}>
      <Field label="Длина зачистки" className="short"><NumInput unit="мм" aria-label="Длина зачистки свободных концов" value={S.freeStrip.len} placeholder="по КД" onChange={(event) => update((current) => ({ ...current, freeStrip: { ...current.freeStrip, len: event.target.value } }))} /></Field>
    </Toggle>,
    !hasB && <Toggle key="tin" checked={S.tin.enabled} title="Лужение свободных концов" onChange={(on) => update((current) => ({ ...current, tin: { ...current.tin, enabled: on } }))}>
      <div className="gfield"><span className="gfield-label">Какие концы лудить<small>по умолчанию все</small></span>
        <div className="chip-row">{active.map((w, pos) => <Chip key={w.idx} checked={gen.tinWireIndices_().includes(pos)} onChange={() => update((current) => {
          const now = makeGen(D, current).tinWireIndices_();
          return { ...current, tin: { ...current.tin, wires: now.includes(pos) ? now.filter((i) => i !== pos) : [...now, pos] } };
        })}>{compLabel(w.compId)}</Chip>)}</div></div>
      <Field label="Зачистка под лужение" className="short"><NumInput unit="мм" aria-label="Зачистка под лужение" value={S.tin.stripLen} placeholder="—" onChange={(event) => update((current) => ({ ...current, tin: { ...current.tin, stripLen: event.target.value } }))} /></Field>
    </Toggle>,
    complex && <Toggle key="cap" checked={tailMode !== "none"} title="Свободные концы" hint="хвосты и жилы, не заведённые в разъём своей стороны"
      onChange={(on) => update((current) => setTailMode(current, on ? "cap" : "none"))}>
      <Seg<TailMode> label="Обработка свободных концов" value={tailMode} options={[["cap", "Заделка трубкой"], ["tin", "Зачистка и лужение хвостов"], ["lug", "Наконечник"]]}
        onChange={(mode) => update((current) => setTailMode(current, mode))} />
      {tailMode === "cap" ? <div className="opt-grid">
        <Field label="Трубка из состава" className="span2">{selectComps(capTubes, S.cap.tut, (id) => update((current) => ({ ...current, cap: { ...current.cap, tut: id } })), "Трубка заделки")}</Field>
        <Field label="Отрезок на конец"><NumInput unit="мм" aria-label="Отрезок трубки на свободный конец" value={S.cap.len} placeholder="из нормы" onChange={(event) => update((current) => ({ ...current, cap: { ...current.cap, len: event.target.value } }))} /></Field>
      </div> : tailMode === "lug" ? <div className="opt-grid">
        <Field label="Тип наконечника">{lugTypeList.length
          ? <select aria-label="Тип наконечника" value={lugType} onChange={(event) => update((current) => ({ ...current,
              tailLug: { ...current.tailLug, enabled: true, type: event.target.value } }))}>
              {lugTypeList.map((type) => <option key={type} value={type}>{type}</option>)}</select>
          : <span className="opt-note tone-danger">В БД нет наконечников</span>}</Field>
        <Field label="Зачистка, если нет в БД"><NumInput unit="мм" aria-label="Зачистка хвоста" value={S.tailTin?.strip ?? TAIL_STRIP_MM_} placeholder={TAIL_STRIP_MM_}
          onChange={(event) => update((current) => ({ ...current, tailTin: { enabled: !!current.tailTin?.enabled, strip: event.target.value } }))} /></Field>
        {tailCount > 0 ? <span className="opt-note">Хвостов на схеме: {tailCount}</span>
          : <span className="opt-note tone-warn">Хвостов на схеме нет — отметьте свободные концы на схеме соединений</span>}
        {lugPlan.length > 0 && <div className="gtable-wrap span-all"><table className="gtable lug-plan" aria-label="Наконечники свободных концов">
          <thead><tr><th>Провод</th><th className="num">Конц.</th><th>Наконечник</th><th className="num">Зачистка</th><th className="num">L+ / L−</th></tr></thead>
          <tbody>{lugPlan.map((row) => {
            const wire = row.comp ? row.comp.art || row.comp.name : "—";
            const own = S.tailLug?.arts?.[String(row.idx)] || "";
            const label = (lug: LugRec) => (lugArt(lug).toLowerCase().startsWith(lug.type.toLowerCase()) ? lugArt(lug) : `${lugArt(lug)} (${lug.type})`);
            return <tr key={row.idx}>
              <td>{wire}<small className={row.section ? undefined : "tone-danger"}>{row.section || "сечение не определено"}</small></td>
              <td className="num">{row.ends.length}</td>
              <td><select aria-label={`Наконечник — ${wire}`} value={own} onChange={(event) => update((current) => {
                const arts = { ...(current.tailLug?.arts || {}) };
                if (event.target.value) arts[String(row.idx)] = event.target.value; else delete arts[String(row.idx)];
                return { ...current, tailLug: { type: current.tailLug?.type ?? "", enabled: true, arts } };
              })}>
                <option value="">{row.auto && row.lug ? `по сечению: ${label(row.lug)}` : "по сечению"}</option>
                {own && !row.lug && <option value={own}>{own}</option>}
                {row.options.length > 0 && <optgroup label={`Под ${row.section || "сечение"}`}>
                  {row.options.map((lug) => <option key={lug.id || lugArt(lug)} value={lugArt(lug)}>{label(lug)}</option>)}</optgroup>}
                {row.others.length > 0 && <optgroup label="Другие наконечники">
                  {row.others.map((lug) => <option key={lug.id || lugArt(lug)} value={lugArt(lug)}>{label(lug)}</option>)}</optgroup>}
              </select>
                {!row.lug && <div className="tone-danger lug-problem">{row.problem}</div>}</td>
              <td className="num">{row.lug ? (row.open ? <span className="tone-danger" title={`Длина зачистки не взята: ${row.open}.`}>не взята</span> : row.stripFromDb ? <>{row.byHand ? row.stripBase.replace(/\s*[-–—]\s*/, "–") : row.strip} мм{row.byHand || row.strip === row.stripBase ? null
                : <small title={`В БД — ${row.stripBase} мм. Полуавтомат ставит одно число: большее.`}>из БД {row.stripBase.replace(/\s*[-–—]\s*/, "–")}</small>}</> : <span className="tone-warn" title="В БД нет длины зачистки — из поля «Зачистка, если нет в БД»">{row.strip} мм<small>нет в БД</small></span>) : "—"}</td>
              <td className="num">{row.lug ? `${row.lug.lPlus || "—"} / ${row.lug.lMinus || "—"}` : "—"}</td>
            </tr>;
          })}</tbody></table></div>}
      </div> : <div className="opt-grid">
        <Field label="Зачистка хвоста" hint="2–3 мм"><NumInput unit="мм" aria-label="Зачистка хвоста" value={S.tailTin?.strip ?? TAIL_STRIP_MM_} placeholder={TAIL_STRIP_MM_}
          onChange={(event) => update((current) => ({ ...current, tailTin: { enabled: true, strip: event.target.value } }))} /></Field>
        {tailCount > 0 ? <span className="opt-note">Хвостов на схеме: {tailCount}</span>
          : <span className="opt-note tone-warn">Хвостов на схеме нет — отметьте свободные концы на схеме соединений</span>}
      </div>}
    </Toggle>,
    complex && gen.groupRules_() && potToggle(),
    complex && <Toggle key="seal" checked={sealOn} title="Герметизация" hint="клей-герметик на пайку и хвостовики разъёмов"
      onChange={(on) => update((current) => ({ ...current, seal: { ...current.seal, enabled: on } }))}>
      <div className="opt-grid">
        <Field label="Герметик из состава" className="span2">{selectComps(gen.sealComps(), S.seal.mat, (id) => update((current) => ({ ...current, seal: { ...current.seal, mat: id } })), "Герметик")}</Field>
        <Field label="Мест на изделие"><input value={S.seal.places} placeholder="по КД" onChange={(event) => update((current) => ({ ...current, seal: { ...current.seal, places: event.target.value } }))} /></Field>
      </div>
    </Toggle>,
  ].filter(Boolean);
  /** «Заливка компаундом» (G3, правила 3): компаунд из состава, концы — по разъёмам (сам — паяные одноконтактные), мест. */
  function potToggle() {
    const pot = gen.pot_();
    const setPot = (patch: Partial<PotState>) => update((current) => {
      const now = makeGen(D, current);
      const base: PotState = current.pot ?? { on: !!now.pot_(), mat: "", conns: null };
      const conns = base.conns ?? [...new Set(now.potEndList_().map((e) => artOfConn(e)))];
      return { ...current, pot: { ...base, conns, ...patch } };
    });
    const compounds = gen.compoundComps();
    const own = S.pot?.mat ? compounds.find((c) => (c.art || c.name) === S.pot!.mat) : compounds[0];
    const chosen = new Set(gen.potEndList_().map((e) => e.id));
    const byConn = new Map<string, Endpoint[]>();
    (["A", "B"] as const).forEach((side) => gen.endpointsOnSide_(side).filter((e) => e.connId).forEach((e) => {
      const art = artOfConn(e);
      byConn.set(art, [...(byConn.get(art) || []), e]);
    }));
    const places = chosen.size;
    return <Toggle key="pot" checked={!!pot} title="Заливка компаундом" hint="места пайки концов заливаются после приёмки пайки" onChange={(on) => setPot({ on })}>
      <div className="opt-grid">
        <Field label="Компаунд из состава" className="span2">{selectComps(compounds, own?.id || "", (id) => {
          const c = compounds.find((x) => x.id === id);
          setPot({ mat: c ? c.art || c.name || "" : "" });
        }, "Компаунд", "— нет компаунда в составе —")}</Field>
        <div className="gfield span-all"><span className="gfield-label">Какие концы залить<small>по разъёму</small></span>
          <div className="chip-row">{[...byConn.entries()].map(([art, eps]) => {
            const on = eps.some((e) => chosen.has(e.id));
            const names = rangeText_(eps.map((e) => (e.label || "").trim() || gen.endName_(e)));
            return <Chip key={art} checked={on} onChange={(value) => setPot({ conns: value
              ? [...new Set([...[...chosen].map((id) => artOfConn(S.endpoints.find((e) => e.id === id)!)), art])]
              : [...new Set([...chosen].map((id) => artOfConn(S.endpoints.find((e) => e.id === id)!)))].filter((x) => x !== art) })}>
              {art}<small>{eps.length > 1 ? `${eps.length} — ${names}` : names}</small></Chip>;
          })}</div></div>
        <p className="opt-note span-all">Мест на изделие: {places}{own ? ` · компаунд — строкой состава целиком (${String(own.qty ?? "").replace(".", ",")} ${own.unit || ""} на изделие)` : ""}</p>
      </div>
    </Toggle>;
  }
  /** Разъём 2РМ / 2РМТ и детали корпуса из состава у паяльного разъёма (G2, правила 17.12): чем паяется и собирается,
   *  какие строки состава взяты (свои или пара по составу — с пометкой), выбор детали и её роли. */
  function housingBlock(ep: Endpoint, name: string, set: (patch: Partial<Endpoint>) => void) {
    const conn = gen.getCompById(ep.connId), rm = rmConn_(conn), on = gen.housingOn_(ep);
    const parts = gen.housingPartsAt_(ep), list = gen.comps();
    const art = (c: { art?: string; name?: string }) => c.art || c.name || "";
    const taken = new Set(parts.map((p) => p.art));
    // Строка-разъём (стоит у какого-нибудь конца или в списке разъёмов состава) деталью корпуса не предлагается.
    const connIds = gen.connRowIds_(), rows = housingRows_(list, connIds);
    const choices = list.filter((c) => !taken.has(art(c)) && !connIds.has(c.id) && (rows.includes(c) || /^др/i.test(c.type || "") || /трубк/i.test(`${c.name} ${c.art}`)));
    const setParts = (next: HousingPart[]) => set({ housingParts: next });
    const own = (): HousingPart[] => parts.map((p) => ({ art: p.art, role: p.role }));
    return <div style={{ flexBasis: "100%", display: "grid", gap: 6 }} role="group" aria-label={`Детали корпуса ${name}`}>
      {rm && gen.rm2Card_(ep) && <small className="opt-note">Разъём 2РМ / 2РМТ: пайка — «Пайка разъёма 2РМ / 2РМТ», патрубок — «Монтаж патрубка 2РМ / 2РМТ»{rm.byBase ? "" : " · распознан по артикулу — проверьте"}</small>}
      {on && <div className="hp-grid">
        {parts.length > 0 && <><span className="hp-head">Деталь из состава</span><span className="hp-head">Что это</span><span className="hp-head">Откуда</span><span /></>}
        {parts.map((p, i) => <Fragment key={p.art}>
          <span className="hp-art">{p.art}{p.comp ? "" : " — нет в составе"}</span>
          <select aria-label={`Деталь корпуса ${name}: ${p.art}, что это`} value={p.role} onChange={(event) => setParts(own().map((x, j) => (j === i ? { ...x, role: event.target.value as HousingRole } : x)))}>
            {HOUSING_ROLES_.map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select>
          <small className="hp-src" title={p.why}>{p.auto ? `сам: ${p.why}` : "выбрано"}</small>
          <button type="button" className="btn-remove" title="Убрать деталь" aria-label={`Убрать деталь ${p.art} у ${name}`} onClick={() => setParts(own().filter((_, j) => j !== i))}>×</button>
        </Fragment>)}
        {choices.length > 0 && <select className="hp-add" aria-label={`Добавить деталь корпуса ${name}`} value="" onChange={(event) => {
          const c = list.find((x) => x.id === event.target.value);
          if (c) setParts([...own(), { art: art(c), role: rows.includes(c) ? "housing" : "seal" }]);
        }}>
          <option value="">+ деталь корпуса из состава</option>
          {choices.map((c) => <option key={c.id} value={c.id}>{art(c)}</option>)}
        </select>}
      </div>}
    </div>;
  }
  /** «Нитяной бандаж» (G1): где, мест, от торца, нить и ТУТ поверх — строками состава по артикулу. */
  function laceBody() {
    const lace: LaceState = S.lace || laceDefault_();
    const set = (patch: Partial<LaceState>) => update((current) => ({ ...current, lace: { ...(current.lace || laceDefault_()), ...patch } }));
    const list = gen.comps();
    const thread = laceThread_(list, lace), tut = laceTut_(list, lace);
    const art = (c: { art?: string; name?: string }) => c.art || c.name || "";
    const threads = threadRows_(list), tuts = laceTutRows_(list);
    const places = lacePlaces_(lace);
    const tutLen = tut.comp ? laceTutLen_({ ...lace, tutLen: "" }, tut.comp, places, gen.laceCoverUsed_()) : "";
    const qty = (c: { qty: number | string; unit?: string }) => `${String(c.qty ?? "").replace(".", ",")}${c.unit ? ` ${c.unit}` : ""}`;
    return <div className="opt-grid lace-grid">
      <Field label="Где" className="lace-where"><select aria-label="Где бандаж" value={lace.end} onChange={(event) => set({ end: event.target.value as LaceEnd })}>
        {laceEnds_(endRu("B")).map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></Field>
      {/* Числа — полями генератора (NumInput): «5О» с буквой подсвечивается под полем и не даёт собрать карту. */}
      <Field label="Мест"><NumInput integer min={1} unit="шт" aria-label="Мест бандажа" value={lace.places} placeholder={places ? String(places) : "по КД"} onChange={(event) => set({ places: event.target.value })} /></Field>
      <Field label="От торца"><NumInput unit="мм" min={0} aria-label="Бандаж от торца трубки" value={lace.dist} placeholder="по КД" onChange={(event) => set({ dist: event.target.value })} /></Field>
      <Field label="Нить из состава"><select aria-label="Нить бандажа" value={thread.gone ? lace.thread : thread.comp ? art(thread.comp) : ""} onChange={(event) => set({ thread: event.target.value })}>
        {!thread.comp && !thread.gone && <option value="">— нет ниток в составе —</option>}
        {thread.gone && <option value={lace.thread}>{lace.thread} — нет в составе</option>}
        {threads.map((c) => <option key={c.id} value={art(c)}>{`${art(c)} · ${qty(c)}`}</option>)}</select></Field>
      <Field label="ТУТ поверх"><select aria-label="ТУТ поверх бандажа" value={lace.tut} onChange={(event) => set({ tut: event.target.value, tutLen: "" })}>
        <option value="">— без трубки —</option>
        {tut.gone && <option value={lace.tut}>{lace.tut} — нет в составе</option>}
        {tuts.map((c) => <option key={c.id} value={art(c)}>{art(c)}</option>)}</select></Field>
      <Field label="Длина ТУТ"><NumInput unit="мм" min={1} aria-label="Длина ТУТ поверх бандажа" disabled={!tut.comp} value={tut.comp ? lace.tutLen : ""} placeholder={tut.comp ? tutLen || "по КД" : "—"} onChange={(event) => set({ tutLen: event.target.value })} /></Field>
    </div>;
  }
  const sideConns = (side: "A" | "B") => gen.endpointsOnSide_(side).filter((ep) => !!ep.connId);
  // Та же сторона, что берёт генератор (разъёмы с корпусом или с двумя и больше контактами), — подпись не спорит со сборкой.
  const autoSide = gen.autoBranchSide_();
  const harness = [
    trunkOnForm && sideConns("A").length > 0 && sideConns("B").length > 0 && <div key="branchSide" className="opt-grid">
      <Field label="Ветви — на стороне" className="span2"><select aria-label="Ветви — на стороне" value={S.branchSide || ""}
        onChange={(event) => update((current) => { const next = { ...current }; if (event.target.value) next.branchSide = event.target.value as "A" | "B"; else delete next.branchSide; return next; })}>
        <option value="">{`Сам: ${endRu(autoSide)}${autoSide === "B" ? " (у стороны А один разъём)" : ""}`}</option>
        <option value="A">А</option><option value="B">{endRu("B")}</option>
      </select></Field>
    </div>,
    twistToggle,
    complex && <Toggle key="spl" checked={S.spl.enabled} title="Сростки" hint="соединение проводов в стволе"
      onChange={(on) => update((current) => ({ ...current, spl: { ...current.spl, enabled: on } }))}>
      {/* Способ и гильзы — в таблице «Распиновка и сростки» (владелец 25.10); здесь они, пока таблицы нет. */}
      {!ptRows.length && <>
      <Seg<SpliceMethod> label="Способ сростка" value={splMethod} options={SPLICE_METHODS}
        onChange={(method) => update((current) => setSplMethod(current, method))} />
      {splMethod === "sleeve" && (sleeveComps.length ? spliceSlots.length > 0 && <div className="opt-grid">
        {spliceSlots.map((slot) => <Field key={slot.key} label={slot.key === SPLICE_REST_ ? `Гильза — ${slot.label}` : `Гильза ${slot.label}`}
          hint={slot.key === SPLICE_REST_ ? `${slot.count} шт` : `${slot.wires} пр.`}>
          {selectComps(sleeveComps, S.spl.sleeves?.[slot.key] ?? gen.spliceSleeveOf_(slot.key)?.id ?? "",
            (id) => update((current) => ({ ...current, spl: { ...current.spl, sleeves: { ...(current.spl.sleeves || {}), [slot.key]: id } } })),
            `Гильза ${slot.label}`, "— не выбрана —")}</Field>)}
      </div> : <span className="opt-note tone-warn">В составе нет гильз (НШВ) — добавьте их в состав</span>)}
      </>}
      {splMethod === "band" && <div className="opt-grid">
        <Field label="Материал обжима из состава" hint="необязательно" className="span2">{selectComps(sleeveComps, S.spl.band || "",
          (id) => update((current) => ({ ...current, spl: { ...current.spl, band: id } })), "Материал ленточного обжима")}</Field>
      </div>}
      <details className="spl-list" open={!ptRows.length}><summary>Состав сростков списком</summary>
      <p className="opt-note">Сросток — узел, где концы нескольких проводов соединяются в один (С1, С2…). Выберите, какие концы входят в каждый; контакты разъёма у этих концов снимаются.</p>
      <div className="spl-edit" role="list" aria-label="Сростки">
        {spliceRows.map((row) => <div className="spl-edit-row" role="listitem" key={row.id}>
          <b>{row.label}</b><span className="spl-size">{row.size} {plural(row.size, "конец", "конца", "концов")}</span>
          <span className="spl-ends">{row.wires.map((w) => <span className="spl-end" key={`${w.end.idx}.${w.end.unit}${w.end.side}`}>
            {spliceEndText(w.end)}{w.from ? <small title="Другой конец этого провода">{`→ ${w.from}`}</small> : null}
            <button type="button" className="btn-remove" title={`Убрать из ${row.label}`} aria-label={`Убрать ${spliceEndText(w.end)} из ${row.label}`}
              onClick={() => update((current) => leaveJoin(D, current, w.end))}>×</button></span>)}
            <select className="hs-add" aria-label={`Добавить конец в ${row.label}`} value="" onChange={(event) => { const end = parseSpliceEnd(event.target.value); if (end) update((current) => joinSplice(D, current, end, row.id)); }}>
            <option value="">+ Добавить конец</option>
            {freeSpliceEnds.map((end) => <option key={spliceEndKey(end)} value={spliceEndKey(end)}>{spliceEndText(end)}</option>)}
          </select>
          </span>
        </div>)}
        <select className="hs-add" aria-label="Новый сросток" value="" disabled={!freeSpliceEnds.length}
          onChange={(event) => { const end = parseSpliceEnd(event.target.value); if (end) update((current) => joinSplice(D, current, end, "new")); }}>
          <option value="">{freeSpliceEnds.length ? "+ Новый сросток — первый конец" : "Нет проводов для сростка — добавьте кабели"}</option>
          {freeSpliceEnds.map((end) => <option key={spliceEndKey(end)} value={spliceEndKey(end)}>{spliceEndText(end)}</option>)}
        </select>
      </div>
      </details>
      {!spliceRows.length && <details className="spl-count" open={S.spl.count !== "1" || S.spl.wires !== "3"}>
        <summary>Задать числом, без привязки к проводам</summary>
        <div className="opt-grid">
          <Field label="Сростков на изделие"><NumInput integer min={1} aria-label="Сростков на изделие" value={S.spl.count} onChange={(event) => update((current) => ({ ...current, spl: { ...current.spl, count: event.target.value } }))} /></Field>
          <Field label="Проводов в каждом сростке" hint="разные — через запятую: 4, 2, 2" className="span2"><input value={S.spl.wires} placeholder="3 или 4, 2, 2" onChange={(event) => update((current) => ({ ...current, spl: { ...current.spl, wires: event.target.value } }))} /></Field>
        </div>
      </details>}
      <div className="opt-grid">
        <Field label="Трубка сростка, длина"><NumInput unit="мм" aria-label="Трубка сростка, длина" value={S.spl.tut} placeholder="40" onChange={(event) => update((current) => ({ ...current, spl: { ...current.spl, tut: event.target.value } }))} /></Field>
        <Field label="Зачистка под сросток"><NumInput unit="мм" aria-label="Зачистка под сросток" value={S.spl.strip} placeholder={SPLICE_STRIP_MM_} onChange={(event) => update((current) => ({ ...current, spl: { ...current.spl, strip: event.target.value } }))} /></Field>
        <Field label="Трубка сростка из состава" className="span2">{selectComps(capTubes, S.spl.tutMat, (id) => update((current) => ({ ...current, spl: { ...current.spl, tutMat: id } })), "Трубка сростка")}</Field>
      </div>
      {splMethod === "sleeve" && <div className="chip-row"><Chip checked={S.spl.fold} onChange={(on) => update((current) => ({ ...current, spl: { ...current.spl, fold: on } }))}>Складывание жилы перед гильзой</Chip></div>}
    </Toggle>,
    <Toggle key="hs" checked={S.hs.enabled} title="Термоусадка на жгут" hint="концы оплётки — ТТК/ТУТ из состава"
      onChange={(on) => update((current) => ({ ...current, hs: { ...current.hs, enabled: on, manual: true } }))}>
      {hsComps.length > 0 && <div className="hs-rows" role="group" aria-label="Трубки на жгут">
        <div className="hs-row hs-head" aria-hidden="true"><span>Трубка</span><span>Отрезок</span><span>Шт.</span><span /></div>
        {hsComps.map(({ row, comp, skip }, i) => {
          const name = comp ? comp.art || comp.name : row.compId;
          return <div className={skip ? "hs-row is-off" : "hs-row"} key={row.compId}>
            <span className="hs-name" title={name}>{name}{row.compId.startsWith(REF_TUBE_) && <small>из БД.МАТ, нет в составе</small>}</span>
            {skip ? <span className="hs-off">{skip}<button type="button" className="btn-link" onClick={() => update((current) => setHsRow(current, i, {}))}>Поставить и на жгут</button></span> : <>
              <NumInput unit="мм" aria-label={`${name}: отрезок`} value={row.len} placeholder="по КД" onChange={(event) => update((current) => setHsRow(current, i, { len: event.target.value }))} />
              <NumInput integer aria-label={`${name}: отрезков на изделие`} className="num" value={row.cnt} onChange={(event) => update((current) => setHsRow(current, i, { cnt: event.target.value }))} />
            </>}
            <button type="button" className="btn-remove" title="Убрать трубку с жгута" aria-label={`Убрать ${name} с жгута`} onClick={() => update((current) => removeHsRow(current, i))}>×</button>
          </div>;
        })}
      </div>}
      {hsOptions.kit.length + hsOptions.ref.length > 0 ? <select className="hs-add" aria-label="Добавить трубку на жгут" value=""
        onChange={(event) => update((current) => addHsRow(current, event.target.value))}>
        <option value="">+ Добавить трубку</option>
        {hsOptions.kit.length > 0 && <optgroup label="Из состава">{hsOptions.kit.map((c) => <option key={c.id} value={c.id}>{c.art || c.name}</option>)}</optgroup>}
        {hsOptions.ref.length > 0 && <optgroup label="Из БД.МАТ">{hsOptions.ref.map((m) => <option key={m.name} value={REF_TUBE_ + m.name}>{m.name}</option>)}</optgroup>}
      </select> : hsComps.length === 0 && <span className="opt-note">В составе проекта нет термоусадки (ТТК/ТУТ) — добавьте её в состав, и здесь появятся отрезки.</span>}
    </Toggle>,
    <Toggle key="wrap" checked={S.wrap.enabled} title="Лента / оплётка на жгут" hint="что надеть на жгут и в каком порядке"
      onChange={(on) => update((current) => syncHsWithBraid_(D, { ...current, wrap: { ...current.wrap, enabled: on } }))}>
      <WrapTable slots={S.wrap.slots} visible={Math.max(1, ...S.wrap.slots.map((_, i) => (i === 0 || (complex && !!S.wrap.slots[i - 1].mat) ? i + 1 : 0)).slice(0, complex ? 4 : 1))}
        materials={wrapOpts.map((c) => ({ id: c.id, label: c.art || c.name }))} plan={wrapPlan}
        branches={braidBranches} allOwn={braidCuts.length > 0 && braidCuts.every((c) => c.own)}
        summary={braidSummary}
        onMat={(i, id) => update((current) => {
          const g = makeGen(D, current);
          const c = g.getCompById(id);
          const slots = current.wrap.slots.map((s, j) => (j === i ? { mat: id, kind: c ? g.guessWrapKind_(c) : s.kind, len: g.prefillWrapLen_(c) } : s));
          return syncHsWithBraid_(D, { ...current, wrap: { ...current.wrap, slots } });
        })}
        onKind={(i, kind) => update((current) => syncHsWithBraid_(D, { ...current, wrap: { ...current.wrap, slots: current.wrap.slots.map((s, j) => (j === i ? { ...s, kind } : s)) } }))}
        onLen={(i, len) => update((current) => ({ ...current, wrap: { ...current.wrap, slots: current.wrap.slots.map((s, j) => (j === i ? { ...s, len } : s)) } }))}
        onFix={(i, patch) => update((current) => ({ ...current, wrap: { ...current.wrap, slots: current.wrap.slots.map((s, j) => {
          if (j !== i) return s;
          const next = { ...s, ...patch };
          if (!next.fix) { delete next.fix; delete next.points; delete next.step; delete next.segs; }
          return next;
        }) } }))}
        onBranchLen={(epId, braidLen) => update((current) => updateEndpoint(D, current, epId, { braidLen }))}
        onWhere={trunkOn ? (i, where) => update((current) => ({ ...current, wrap: { ...current.wrap, slots: current.wrap.slots.map((s, j) => {
          if (j !== i) return s;
          const { where: _old, ...rest } = s;
          return where ? { ...rest, where } : rest;
        }) } })) : undefined} />
      <p className="opt-note">{complex && braidCuts.length ? `Оплётка режется отрезками на ветви разъёмов стороны ${endRu(gen.branchSide_())}, лента идёт по всему стволу.` : "Материал надевается на весь жгут; длина — на одно изделие."}</p>
    </Toggle>,
    trunkOn && <Toggle key="lace" checked={!!S.lace?.on} title="Нитяной бандаж" hint="места, нить из состава, ТУТ поверх"
      onChange={(on) => update((current) => ({ ...current, lace: { ...(current.lace || laceDefault_()), on } }))}>
      {laceBody()}
    </Toggle>,
  ].filter(Boolean);
  const machine = [
    active.some(gen.isJacketedCable_) && <Toggle key="rotor" checked={S.rotor} title="Роторный станок" hint="многожильный кабель разделывается при резке — оболочка и жилы"
      onChange={(on) => update({ rotor: on })} />,
    crimpSides.length > 0 && <Toggle key="crimp" checked={gen.crimpCutEnabled_()} title={gen.crimpCutTin_() ? "Обжим и лужение на автомате при резке" : "Обжим на автомате при резке"}
      hint={`${gen.batchWires_()} ${plural(gen.batchWires_(), "провод", "провода", "проводов")} в партии${S.crimpCutManual ? "" : `, по умолчанию — при > ${gen.crimpCutMinWires_()}`}`}
      onChange={(on) => update({ crimpCut: on, crimpCutManual: true })}>
      {crimpSides.length > 1
        ? <div className="gfield"><span className="gfield-label">Сторона обжима</span>
          <Seg label="Сторона обжима при резке" value={gen.crimpCutSideSelected_()}
            options={[...crimpSides.map((side) => [side, `Сторона ${endRu(side)}`] as const), [CRIMP_BOTH_, "Обе стороны"] as const]}
            onChange={(side) => update({ crimpCutSide: side })} /></div>
        : <span className="opt-note">Обжим на стороне {endRu(crimpSides[0])}{crimpSideNote && `; ${crimpSideNote}`}</span>}
      {crimpBatches.length > 0 && <div className="opt-note">Партии обжима при резке:
        {crimpBatches.map((line) => <div key={line}>{line}</div>)}</div>}
    </Toggle>,
    !crimpSides.length && crimpTinTerm && <p key="crimp-off" className="opt-note">Резка с обжимом и лужением недоступна: у {crimpTinTerm} в БД.ТЕР нет аппликатора автомата (A…).</p>,
  ].filter(Boolean);

  const typicalSections = <>
    <section className="gsec gen-cables" aria-label="Кабели">
      <div className="gsec-head"><h3>Кабели</h3>
        <label className="btn-link">из чертежа<input aria-label="Экспорт TECHMAP-GRAPHER" type="file" hidden accept=".json,.zip,.techmap-project.zip" disabled={busy} onChange={(event) => { const file = event.target.files?.[0]; event.target.value = ""; if (file) void grapherFile(file); }} /></label>
      </div>
      <Seg label="Как задана длина" value={S.measureMode} options={MEASURE_MODES} onChange={(measureMode) => update({ measureMode })} />
      {!complex && !S.advancedLength && <div className="cut-row">
        <Field label="Длина по чертежу" className="short"><NumInput unit="мм" aria-label="Длина по чертежу" length placeholder="—" value={S.sharedLengthText}
          onChange={(event) => update({ sharedLengthText: event.target.value, drawingLength: lengthValue_(event.target.value) })} /></Field>
        {cut.tone !== "none" && <div className={cut.tone === "warn" ? "cut-result warn" : "cut-result"}>
          <span>Длина реза <b>{cut.value}</b></span><small>{cut.formula}</small></div>}
      </div>}
      {lMinusGaps.length > 0 && <div className="warning-inline">Нет L− в БД.ТЕР: {lMinusGaps.join(", ")} — длина реза эти концы не вычитает. Впишите L− в разъёме и «Записать в БД».</div>}
      {complex
        ? <ComplexCables wires={S.wires} anyCores={anyCores} coresOf={(w) => gen.wireCores_(w)} update={update} hint={cableSimilarRow}
          select={(w, n) => selectComps(wireOptions, w.compId, (id) => update((current) => changeWireComp(D, current, w.idx, id)), `Кабель ${n + 1}`, "— выберите —")} />
        : <>
      <div className="wire-list">
        {S.wires.length > 0 && <div className={`${wireCols} head`} aria-hidden="true"><span>Кабель</span>{S.advancedLength && <span>Длина по чертежу</span>}<span>Кол-во</span>{anyCores && <><span>Жил</span><span>{S.wires.some((w) => gen.wireCores_(w) > 1) ? "Разделка" : ""}</span></>}<span /></div>}
        {!S.wires.length && <div className="gempty">Нет кабелей — добавьте кабель из состава</div>}
        {S.wires.map((w, n) => {
          const cores = gen.wireCores_(w);
          return <div className={wireCols} key={w.idx}>
            {selectComps(wireOptions, w.compId, (id) => update((current) => changeWireComp(D, current, w.idx, id)), `Кабель ${n + 1}`, "— выберите —")}
            {S.advancedLength && <NumInput unit="мм" aria-label={`Длина кабеля ${n + 1}`} length value={w.length || ""} onChange={(event) => update((current) => updateWire(current, w.idx, { length: lengthValue_(event.target.value) }))} />}
            <NumInput integer min={1} aria-label={`Кол-во кабеля ${n + 1}`} value={w.qty || 1} onChange={(event) => update((current) => updateWire(current, w.idx, { qty: parseDecimal_(event.target.value) || 1 }))} />
            {anyCores && <>
              <NumInput integer min={1} aria-label={`Жил в кабеле ${n + 1}`} value={cores} onChange={(event) => update((current) => setWireCores(current, w.idx, parseDecimal_(event.target.value) || 1, cores))} />
              {cores > 1 ? <NumInput unit="мм" aria-label={`Разделка кабеля ${n + 1}`} min={1} value={w.jacket || JACKET_STRIP_MM_} onChange={(event) => update((current) => updateWire(current, w.idx, { jacket: event.target.value.trim() }))} /> : <span />}
            </>}
            <button type="button" className="btn-remove" title="Удалить кабель" aria-label={`Удалить кабель ${n + 1}`} onClick={() => update((current) => ({ ...current, wires: current.wires.filter((x) => x.idx !== w.idx) }))}>×</button>
            {cores > 1 && <CableCoreColors label={`кабель ${n + 1}`} colors={gen.coreColors_(w).slice(0, cores)} refColors={gen.refCoreColors_(w)}
              customs={S.colorHex} onCustom={(name, hex) => update((current) => rememberColor(current, name, hex))}
              onSet={(patch) => update((current) => setCableCoreColors(D, current, w.idx, patch))}
              onReset={() => update((current) => resetCableCoreColors(current, w.idx))} />}
            {cableJacketShrinkRow(w, n)}
            {cableSimilarRow(w, n)}
            {/* Кабель в оболочке (UL2575…), набранный N проводами по 1 жиле — так сохранены карты до 14.10. Сами не меняем:
                предлагаем одним щелчком сделать его кабелем на N жил (цвета и контакты жил сохраняются). */}
            {(() => {
              const pieces = Math.round(Number(w.qty) || 1);
              if (cores > 1 || pieces < 2 || !gen.isJacketedCable_(w)) return null;
              return <div className="cable-regroup">
                <span>{`${compLabel(w.compId)} — кабель в оболочке, а здесь ${pieces} отдельных ${plural(pieces, "провод", "провода", "проводов")} по 1 жиле.`}</span>
                <button type="button" className="secondary small" onClick={() => update((current) => setWireCores(current, w.idx, pieces, 1))}>
                  {`Это один кабель на ${pieces} ${plural(pieces, "жилу", "жилы", "жил")}`}</button>
              </div>;
            })()}
          </div>;
        })}
      </div>
</>
      }
      <button type="button" className="btn-add" onClick={() => update((current) => ({ ...current, wires: [...current.wires, { idx: current.nextWireIdx, compId: "", length: 0, qty: 1 }], nextWireIdx: current.nextWireIdx + 1 }))}>+ Добавить кабель</button>
    </section>
    {grapher && (() => {
      const h = grapher.data.harnesses[grapher.pick];
      const our = gen.getLengthAdjustment_();
      const byCut = grapherHasCorrections(h.groups.map((g) => ({ correctionFrom: Number(g.correction_from_mm), correctionTo: Number(g.correction_to_mm) })));
      return <section className="gsec full grapher-box" aria-label="Чертёж">
        <div className="gsec-head"><h3>Чертёж {grapher.data.project.designation || grapher.data.project.name}</h3>
          {grapher.data.harnesses.length > 1 ? <select aria-label="Жгут чертежа" value={grapher.pick} onChange={(event) => setGrapher({ ...grapher, pick: Number(event.target.value) })}>
            {grapher.data.harnesses.map((x, i) => <option key={i} value={i}>{x.designation} × {x.quantity}</option>)}</select>
            : <span className="gsec-meta">жгут {h.designation} × {h.quantity}</span>}
          <button className="primary small" onClick={grapherApply}>Подставить в «Кабели»</button>
          <button className="btn-link" onClick={() => setGrapher(null)}>скрыть</button></div>
        <div className="gtable-wrap"><table className="gtable"><thead><tr><th>Материал в чертеже</th><th>Позиция набора</th><th className="num">Шт</th><th>Длина</th><th>Концы</th></tr></thead><tbody>
          {h.groups.map((g, i) => <tr key={i}><td>{g.material || "—"}{g.cores > 1 ? ` · ${g.cores} жил${g.jacket_mm != null ? ", разделка " + g.jacket_mm : ""}` : ""}</td>
            <td>{g.component_id && gen.getCompById(g.component_id) ? compLabel(g.component_id) : <span className="tone-danger">не найдено — выбери</span>}</td>
            <td className="num">{g.quantity}</td>
            <td>{g.length_mm == null ? <span className="tone-danger">нет длины</span> : grapherLengthText(g)}{g.mixed_corrections ? " (поправки разные)" : ""}</td>
            <td className="muted">{g.ends.join("; ")}{g.quantity > g.ends.length ? " …" : ""}</td></tr>)}
        </tbody></table></div>
        <small className="muted">{byCut ? "Режем по длине реза чертежа (с поправками концов) — припуск L+/L− из БД.ТЕР не добавляется."
          : <>Припуск у нас: {our.parts.length ? `${our.parts.join(", ")} = ${our.total} мм` : "концы ещё не выбраны"} — длина реза считается по нему.</>} Разъёмы: {h.connectors.map((c) => `${c.designation} ${c.part_number}${c.terminals.length ? ` (терм. ${c.terminals.join(", ")})` : ""}`).join("; ") || "нет"}{h.pairs ? `. Свитых пар в чертеже: ${h.pairs} — включи свивку ниже.` : "."}</small>
        {[...h.warnings, ...(h.sheet_warnings ?? [])].map((item) => <div className="warning-inline" key={item}>{item}</div>)}
      </section>;
    })()}
    {sideSection("A")}
    {sideSection("B")}
    {complex && ptRows.length > 0 && <section className="gsec full ep-pintable" aria-label="Распиновка и сростки">
      <div className="gsec-head"><h3>Распиновка и сростки</h3><PinoutChip ends={pinEnds} /></div>
      <PinoutTable summary={pinSummary(ptRows, S)} rows={ptRows} conns={ptConns} units={pinUnitList} splices={ptSplices}
        connectorActions={(id) => {
          const end = pinEnds.find((e) => e.id === id)!;
          return end.checked ? <small className="tone-ok" style={{ fontSize: 12 }} title={end.summary}>Проверена</small>
            : <button type="button" className="btn-link" style={{ minHeight: 40 }} title={end.summary} aria-label={`Подтвердить распиновку ${end.key}`} onClick={() => setS((current) => confirmPinout(D, current, id))}>Подтвердить</button>;
        }}
        onJumper={(row) => {
          const at = (["A", "B"] as const).map((side) => gen.physicalAt_({ idx: row.idx, unit: row.unit, side })).find((a) => a.kind === "pin");
          if (!at || at.kind !== "pin") { setStatus({ text: "Для перемычки сначала выберите первый контакт разъёма в таблице.", error: true }); return; }
          const conn = ptConns.find((c) => c.id === at.epId);
          const pin = conn && firstFreePin(conn, pinUnitList);
          if (!pin) { setStatus({ text: "В разъёме нет свободного контакта для перемычки.", error: true }); return; }
          update((current) => assignPhysicalPin(D, current, { ...at.end, side: at.end.side === "A" ? "B" : "A" }, at.epId, pin));
        }}
        endDetails={(row, side) => {
          const end = { idx: row.idx, unit: row.unit, side };
          const own = S.topology?.ends?.find((e) => sameWireEnd(e.end, end))?.at;
          if (own?.kind !== "lug") return null;
          const label = `Наконечник № ${row.num}, конец ${endRu(side)}`;
          // Зачистка — из строки наконечника на сечение этого провода; какая из них его, сечение не говорит, — `open`: почему.
          const lugOf = (material: typeof own.material) => {
            const art = "art" in material ? material.art : components.find((c) => c.id === material.compId)?.art || "";
            const rec = (D.lugRecords || []).find((r) => lugArt(r) === art), w = gen.activeWires_().find((x) => x.idx === row.idx);
            return { art, rec, ...(rec && w ? gen.lugStrip_(D.lugRecords || [], rec, w) : { row: rec ?? null, open: "" }) };
          };
          // Полуавтомату — одно число; ручная карта — человеку: диапазон, как его пишет справочник.
          const lugByHand = gen.endStripByHand_(end), lugLen = (lugByHand && numberRange_(own.strip.replace(/\s*\([^()]*\)\s*$/, ""))) || cutterStrip_(own.strip);
          const lugOpen = own.strip ? "" : lugOf(own.material).open;
          return <div className="form-grid" style={{ padding: "8px 0" }} role="group" aria-label={label}>
            <b className="wide">{label}</b>
            <TopologyMaterialSelect label={`Материал: ${label}`} value={own.material} options={lugMaterials} onChange={(material) => {
              const { art, rec, row: stripRow, open } = lugOf(material);
              // Длину не взять — поле пустое: число прежнего наконечника этому не достаётся, его вводят.
              setAttachment(end, { ...own, material, crimp: lugCrimpOf(rec?.type || art) || own.crimp, strip: open ? "" : (stripRow?.strip || "").trim() || own.strip, lPlus: rec?.lPlus ?? own.lPlus, lMinus: rec?.lMinus ?? own.lMinus });
            }} />
            {lugOpen && <small className="wide tone-danger" style={{ whiteSpace: "normal" }}>Длина зачистки не взята: {lugOpen}.</small>}
            <label className="gfield"><span>Обжим</span><select style={{ minHeight: 40 }} aria-label={`Обжим: ${label}`} value={own.crimp} onChange={(e) => setAttachment(end, { ...own, crimp: e.target.value as typeof own.crimp })}>
              <option value="ferrule">Обжим втулочного наконечника</option><option value="lug">Обжим наконечника</option><option value="tube">Обжим трубчатого наконечника</option>
            </select></label>
            <label className="gfield"><span>Зачистка, мм</span><NumInput style={{ minHeight: 40 }} range={lugByHand} aria-label={`Зачистка: ${label}`} value={lugLen} aria-invalid={!lugLen || undefined} onChange={(e) => setAttachment(end, { ...own, strip: e.target.value })} /></label>
            {([["lPlus", "L+"], ["lMinus", "L−"]] as const).map(([key, name]) => <label className="gfield" key={key}><span>{name}, мм</span><input style={{ minHeight: 40 }} inputMode="decimal" aria-label={`${name}: ${label}`} value={own[key] ?? ""} onChange={(e) => setAttachment(end, { ...own, [key]: e.target.value })} /></label>)}
          </div>;
        }}
        spliceIds={ptSplices.map((line) => ({ id: line.id, label: line.label }))}
        methodControl={<Seg<SpliceMethod> label="Способ сростка" value={splMethod} options={SPLICE_METHODS} onChange={(method) => update((current) => setSplMethod(current, method))} />}
        sleeve={splMethod === "sleeve" && sleeveComps.length ? { options: sleeveComps.map((c) => ({ id: c.id, label: c.art || c.name })),
          valueOf: (id) => S.spl.sleeves?.[id] ?? gen.spliceSleeveOf_(id)?.id ?? "",
          onChange: (id, compId) => update((current) => ({ ...current, spl: { ...current.spl, sleeves: { ...(current.spl.sleeves || {}), [id]: compId } } })) } : null}
        onEnd={(row, side, value) => update((current) => {
          if (value === "lug") {
            const end = { idx: row.idx, unit: row.unit, side };
            const cleared = leaveJoin(D, withTopology(current), end);
            return { ...cleared, topology: { ...cleared.topology, version: 1, ends: [...(cleared.topology?.ends || []), { end, at: { kind: "lug", material: { art: "", name: "" }, crimp: "lug", strip: "" } }] } };
          }
          const epId = value.startsWith("pin:") ? value.split(":")[1] : "";
          if (epId && current.endpoints.find((ep) => ep.id === epId)?.side !== side) current = withTopology(current);
          const g = makeGen(D, current);
          const ends = pinoutEnds(g, current);
          return applyEnd(D, current, pinConns(ends, current, pinCounts, pinNames), pinUnits(g, current), row, side, value);
        })}
        onPinCount={(epId, value) => update((current) => updateEndpoint(D, current, epId, { pinCount: value.trim() || undefined }))}
        onQuickPins={(epId, text, doubles) => {
          const result = quickPins(D, S, ptConns, ptRows, epId, text, { doubles });
          if (!result.error) update(() => result.state);
          return result;
        }}
        onLength={(idx, mm) => update((current) => updateWire(current, idx, { length: mm }))}
        onLabel={(epId, label) => update((current) => updateEndpoint(D, current, epId, { label }))}
        onSplit={(end) => update((current) => leaveJoin(D, current, end))}
        onRenameSplice={(id, name) => update((current) => renameSplice(current, id, name))}
        onRemoveSplice={(id) => update((current) => (current.splices || []).find((sp) => sp.id === id)?.ends.reduce((acc, end) => leaveJoin(D, acc, end), current) ?? current)} />
    </section>}
    {complex && <TopologyTubes tubes={S.topology?.tubes || []} materials={tubeMaterials} targets={tubeTargets} endLabel={spliceEndText}
      onChange={(tubes) => changeTopology({ tubes })} onAdd={() => {
        const tubes = S.topology?.tubes || [];
        const target = tubeTargets[0];
        if (!target) return;
        let number = tubes.length + 1;
        while (tubes.some((t) => t.id === `tube${number}`)) number++;
        const tube: TubePlacement = { id: `tube${number}`, material: tubeMaterials[0]?.material ?? { art: "", name: "" }, lengthMm: 0, count: 1, target: target.target, phase: "preload", preloadEnd: target.ends[0] };
        changeTopology({ tubes: [...tubes, tube] });
      }} />}
    {(pinEnds.length > 0 || links.list.length > 0 || links.warnings.length > 0) && <section className="gsec full ep-links" aria-label="Соединения по распиновке">
      <div className="gsec-head"><h3>Соединения по распиновке</h3><PinoutChip ends={pinEnds} />
        <button type="button" className="secondary small" disabled={topologyInvalid || drawBusy || (!links.list.length && !(S.splices || []).length)}
          title={links.list.length ? "Чертёж жгута позиции по разъёмам, проводам и распиновке формы" : "Сначала задайте контакты проводов на разъёмах"}
          onClick={() => void buildDrawing()}>{drawBusy ? "Строю чертёж…" : drawingExists ? "Обновить чертёж" : "Построить чертёж"}</button></div>
      {drawNote && <div className={drawNote.error ? "error-banner gen-drawing-note" : "gen-drawing-note"} role={drawNote.error ? "alert" : "status"}>
        <span>{drawNote.text}</span>
        {!drawNote.error && onOpenDrawing && <button type="button" className="link-button" onClick={onOpenDrawing}>Открыть чертёж {card.item_index}</button>}
        {drawNote.warnings.length > 0 && <details><summary>Замечания: {drawNote.warnings.length}</summary>
          <ul>{drawNote.warnings.map((item) => <li key={item}>{item}</li>)}</ul></details>}
      </div>}
      <PinoutBoard ends={pinEnds} links={links.list} units={pinUnitList} housings={pinHousings} free={pinFree}
        wireOptions={wireOptions.map((c) => ({ id: c.id, label: c.art || c.name }))} warnings={[...pinFitWarnings(pinEnds, complex ? Object.fromEntries(ptConns.map((c) => [c.id, c.countFrom === "own" || c.countFrom === "base" ? c.count : null])) : pinCounts), ...routingWarnings(D, S)]}
        branches={S.branches || []} complex={complex} joins={{ splices: S.splices, tails: S.tails }} scheme={scheme} drawing={drawingPreview}
        onJoin={(end, value) => update((current) => (value === "" ? leaveJoin(D, current, end) : value === "tail" ? setTail(D, current, end) : joinSplice(D, current, end, value)))}
        onBranch={(from, toEpId, toPin, mode) => update((current) => addBranch(D, current, from, toEpId, toPin, mode))}
        onBranchMode={(extra, mode) => update((current) => setBranchMode(D, current, extra, mode))}
        onRemoveBranch={(extra) => update((current) => removeBranch(D, current, extra))}
        onCoreColor={(idx, unit, color) => update((current) => setCoreColor(D, current, idx, unit, color))}
        customColors={S.colorHex} onCustomColor={(name, hex) => update((current) => rememberColor(current, name, hex))}
        onCoreNet={(idx, unit, net) => update((current) => setCoreNet(D, current, idx, unit, net))}
        onShieldTo={(idx, to) => update((current) => setShieldTo(current, idx, to))}
        onAssign={(epId, idx, unit, pin) => update((current) => assignPinJoined(D, current, epId, idx, unit, pin))}
        onUnassign={(epId, idx, unit) => update((current) => unassignPin(D, current, epId, idx, unit))}
        onSwap={(epId, a, b) => update((current) => swapPins(D, current, epId, a, b))}
        onDouble={(epId, idx, unit, pin) => update((current) => doublePin(D, current, epId, idx, unit, pin))}
        onUndouble={(epId, pin, keep) => update((current) => undoublePin(D, current, epId, pin, keep))}
        onRecolor={(idx, compId) => update((current) => recolorWire(current, idx, compId))}
        onAutoFill={() => { const plan = autoFillPinout(D, S, pinCounts, true); update(() => plan.state); return plan; }} />
      {links.warnings.map((item) => <div className="warning-inline" key={item}>{item}</div>)}
    </section>}
    <section className="gsec full gen-proc" aria-label="Обработка">
      <div className="gsec-head"><h3>Обработка</h3></div>
      <div className={ends.length || machine.length ? "proc-groups" : "proc-groups solo"}>
        {([["Концы", "ends", ends], ["Жгут", "harness", harness], ["Автомат при резке", "machine", machine]] as const).filter(([, , items]) => items.length > 0).map(([title, key, items]) =>
          <div className={`proc-group pg-${key}`} key={key}><h4>{title}</h4>{items}</div>)}
      </div>
      {/* «Маркировка» (10.12): два блока рядом под одним заголовком — метки на ветви, разъёмы и изделие; метки на концах проводов. */}
      <div className="gen-marking" role="group" aria-label="Маркировка">
        <h4>Маркировка</h4>
        <MarkTable enabled={S.mark} onEnabled={(on) => update({ mark: on })} title="Маркировка ветвей и изделия"
          hint={kdMarks.length ? `${kdMarks.length} ${plural(kdMarks.length, "метка", "метки", "меток")} · ${markTotal(S.markRows)} шт. на изделие` : marks.length ? `бирки из состава: ${marks.map((m) => `${m.art || m.name} × ${m.qty}`).join("; ")}` : "метки на ветви, разъёмы и изделие: надпись, где, чем печатать"}
          rows={S.markRows} onChange={(markRows) => update({ markRows })} kitMarks={marks} comps={D.components} productDesignation={card.item_index} mats={offeredMarkMats(D.markMats || [], S.markRows)}
          targets={markTargets(gen.markConnectors_(), active.map((w) => compLabel(w.compId)))}
          onByConnectors={marksByConnectors} onFromDrawing={() => void marksFromDrawing()} drawingBusy={markDrawing.busy} note={markDrawing.note} tp80eMm={gen.kdMarkTubeMm_}
          {...(complex ? { printer: gen.markPrinter_(), onPrinter: (markPrint: MarkPrinter) => update({ markPrint }) } : {})} plan={markPlanNow} />
        {complex && <WireMarks cfg={S.wireMarks} onChange={(wireMarks) => update({ wireMarks })} rows={wireMarkList.rows} skipped={wireMarkList.skipped}
          note={wireMarkList.rows.length ? [gen.wireMarkCrimpNote_(wireMarkList.rows), gen.wireMarkTubeNote_(wireMarkList.rows)].filter(Boolean).join(" · ") : ""} tubes={gen.wireMarkTubeChoices_(wireMarkList.rows)} autoTube={gen.wireMarkTube_(wireMarkList.rows)}
          wireDia={gen.wireMarkDia_(wireMarkList.rows)} cover={wireMarkCover} printedTubeMm={wireMarkPrintedTube} />}
      </div>
    </section>
    {complex && <section className="gsec full gen-note" aria-label="Примечание технолога">
      <label className="gfield"><span className="gfield-label">Примечание технолога<small>отступления от чертежа, чего нет в составе — остаётся в черновике и в собранной карте</small></span>
        <textarea rows={2} value={S.note ?? ""} placeholder="напр. провод 89 не вошёл — нет в составе" onChange={(event) => update({ note: event.target.value })} /></label>
    </section>}
  </>;

  // Норма заказчика (КД) коакса: справочная норма по комплектующим — из схемы ПФ (то, что соберёт «Создать»), а пока
  // схемы нет — из собранной ЭТК.
  const custForm: CoaxVswrCustForm = S.coax.vswrCust ?? { max: "", from: "", to: "", basis: "" };
  const custProblem = coaxVswrCustProblem(custForm);
  const componentsMax = componentsVswrMax(pf.card?.document) ?? componentsVswrMax(card.document);
  const custStricter = coaxVswrCustStricter(coaxVswrCustomer_(custForm), componentsMax);
  const setCust = (patch: Partial<CoaxVswrCustForm>) => update((current) => ({
    ...current, coax: { ...current.coax, vswrCust: { ...(current.coax.vswrCust ?? { max: "", from: "", to: "", basis: "" }), ...patch } },
  }));

  // Экран: пока у А и В он одинаковый — один выбор; «разные для А и В» раскрывает второй (локально, в черновик не пишется).
  const shieldMerged = !S.coax.sideB || (!shieldSplit && gen.coaxShieldOf_("B") === gen.coaxShieldOf_("A"));
  const fakraEnds = [S.coax.sideA, S.coax.sideB].some((end) => !!end?.kind);
  const setCoax = (patch: Partial<GenState["coax"]>) => {
    if (status.error && status.text === coaxLengthProblem(S.coax, endRu("B"))) setStatus({ text: "", error: false });
    if (status.error && patch.connColor && (patch.connColor.method === "none" || patch.connColor.color.trim())
      && (status.text === "В составе несколько цветов маркера-краски — выберите цвет." || status.text === "Укажите цвет маркировки разъёмов."))
      setStatus({ text: "", error: false });
    update((current) => ({ ...current, coax: { ...current.coax, ...patch },
      ...("len" in patch || "finishedLength" in patch ? { coaxLenFrom: undefined } : {}) }));
  };
  const sheet = <section className={manualTab || reworkTab ? "gsec full" : "gsec gen-sheet"} aria-label="Данные из листа">
    <div className="gsec-head"><h3>Данные из листа</h3>
      <span className="gsec-meta">{Object.entries(assemblyInfo).filter(([, value]) => value !== "").map(([key, value]) => <span className="kv" key={key}>{key} <b>{value}</b></span>)}</span>
      {kitEdit && !kitAdding && <button type="button" className="btn-link" onClick={() => { setKitAdding(true); setKitNote({ text: "", error: false }); }}>+ Комплектующее</button>}</div>
    <div className="gtable-wrap is-full"><table className="gtable"><thead><tr><th>Тип</th><th>Название</th><th>Артикул</th><th className="num">Кол-во</th></tr></thead><tbody>
      {components.map((c) => <tr key={c.id}><td><span className={`gbadge ${badgeCls(c.type)}`}>{c.type}</span></td><td title={kitTitles.get(c.id)?.hint || undefined}>{kitTitles.get(c.id)?.title || c.name}{manualIds.has(c.id) && <small>добавил технолог</small>}</td><td className="muted">{c.art}{c.kd && <small>по КД: {c.kd}</small>}</td>
        <td className="num nowrap">{formatNumber(c.qty)}{kitEdit && manualIds.has(c.id) && <button type="button" className="btn-remove" title="Убрать из комплектации" aria-label={`Убрать ${c.art} из комплектации`} onClick={() => void removeKitComponent(c.art)}>×</button>}</td></tr>)}
      {!components.length && <tr><td colSpan={4} className="gtable-empty">СПЯ не найдена</td></tr>}
    </tbody></table></div>
    {kitAdding && <KitComponentAdd types={components.map((c) => c.type)} onAdd={addKitComponent} onClose={() => setKitAdding(false)} />}
    {kitNote.text && <div className={kitNote.error ? "error-banner" : "warning-inline"} role={kitNote.error ? "alert" : "status"}>{kitNote.text}</div>}
    {S.tab === "coax" && <CoaxReseed key={card.id} coax={S.coax} onChange={setCoax} propose={() => coaxReseedPatch(D, S)} endB={endRu("B")} />}
  </section>;

  const coaxSections = <>
    <section className="gsec full" aria-label="Коакс-кабель">
      <div className="gsec-head"><h3>Коакс-кабель</h3>
        <DrawingButton busy={drawBusy} exists={drawingExists} problem={configDrawingProblem(config)} onBuild={() => void buildDrawing(config)} /></div>
      <DrawingNoteView note={drawNote} index={card.item_index} onOpen={onOpenDrawing} />
      <div className="opt-grid">
        {/* Новая карта FAKRA / HFM: поле видно всегда; стёрто — числа в форме нет (coaxCables_ возьмёт своё), а не «1». */}
        {(S.coax.fakraTwoEnds || (S.coax.cables && S.coax.cables > 1)) && <Field label="Кабелей" className="short"><NumInput integer min={1} aria-label="Кабелей в сборке" value={S.coax.fakraTwoEnds ? gen.coaxCables_() : S.coax.cables}
          disabled={!!S.coax.fakraTwoEnds && gen.hfmChannels_() > 0} title={S.coax.fakraTwoEnds && gen.hfmChannels_() > 0 ? "число каналов из БД.КОАКС" : undefined}
          onChange={(event) => update((current) => ({ ...current, coax: { ...current.coax, cables: parseInt(event.target.value, 10) || (current.coax.fakraTwoEnds ? undefined : 1) } }))} /></Field>}
        <CoaxLength coax={S.coax} onChange={setCoax} endB={endRu("B")} />
        <CoaxCableCardField cards={D.coaxCards || []} cable={gen.coaxBomCableComp_()} chosen={S.coax.cableCard}
          onChange={(cableCard) => setCoax({ cableCard })} />
        {shieldMerged
          ? <div className="gfield span2 shield-field"><span className="gfield-label"><span>Экран (обе стороны)</span>
              <button type="button" className="glink" onClick={() => setShieldSplit(true)}>разные для А и {endRu("B")}</button></span>
            <ShieldSelect label="Экран, обе стороны" value={gen.coaxShieldOf_("A")}
              onChange={(shield) => update((current) => ({ ...current, coax: { ...current.coax, shield, ...(current.coax.shieldB ? { shieldB: shield } : {}) } }))} /></div>
          : <>
            <div className="gfield span2 shield-field"><span className="gfield-label">{S.coax.sideB ? "Экран, сторона А" : "Экран"}</span>
              <ShieldSelect label={S.coax.sideB ? "Экран, сторона А" : "Экран"} value={gen.coaxShieldOf_("A")}
                onChange={(shield) => update((current) => ({ ...current, coax: { ...current.coax, shield } }))} /></div>
            {S.coax.sideB && <div className="gfield span2 shield-field"><span className="gfield-label"><span>Экран, сторона {endRu("B")}</span>
              {gen.coaxShieldOf_("B") === gen.coaxShieldOf_("A") && <button type="button" className="glink" onClick={() => setShieldSplit(false)}>как у А</button>}</span>
              <ShieldSelect label={`Экран, сторона ${endRu("B")}`} value={gen.coaxShieldOf_("B")}
                onChange={(shieldB) => update((current) => ({ ...current, coax: { ...current.coax, shieldB } }))} /></div>}
          </>}
        {fakraEnds ? <div className="span-all"><Toggle checked={!!S.coax.fakraCutStrip} title="Резка с разделкой" onChange={(fakraCutStrip) => setCoax({ fakraCutStrip })} /></div>
        : !gen.coaxFakra_() && <div className="gfield span-all"><span className="gfield-label">Разделка</span>
          <Seg label="Разделка" value={S.coax.stripMode} options={[["machine", "Резка с разделкой на станке"], ["separate", `Резка, затем разделка А и ${endRu("B")}`]]}
            onChange={(stripMode) => update((current) => ({ ...current, coax: { ...current.coax, stripMode } }))} /></div>}
        {(fakraEnds ? S.coax.fakraCutStrip : !gen.coaxFakra_() && S.coax.stripMode !== "separate") && <div className="gfield span-all"><span className="gfield-label">Станок</span>
          <Seg label="Станок" value={gen.coaxMachine_()} options={(["small", "big"] as const).map((key) => [key, COAX_MACHINES[key].label, COAX_MACHINES[key].hint] as const)}
            onChange={(machine) => update((current) => ({ ...current, coax: { ...current.coax, machine } }))} /></div>}
      </div>
      {S.coax.markMaterial === "tape" && !S.coax.serialMark ? (S.coax.markProtect && <div className="opt-note">
        Защитная ТУТ: концевые метки — {coaxCoverLengths(S.coax.labelProfile?.lengthMm).A} мм, центральная — {coaxCoverLengths(S.coax.labelProfile?.lengthMm).middle} мм.
      </div>) : <Toggle checked={S.coax.tutEnabled} title="ТУТ на концах" onChange={(on) => update((current) => ({ ...current, coax: { ...current.coax, tutEnabled: on } }))}>
        <Field label="Длина ТУТ" className="short"><NumInput unit="мм" aria-label="Длина ТУТ" value={S.coax.tutLen} placeholder="—" onChange={(event) => update((current) => ({ ...current, coax: { ...current.coax, tutLen: event.target.value } }))} /></Field>
      </Toggle>}
    </section>
    <div className="coax-sides full">
    <section className="gsec ep-side" aria-label="Сторона А"><div className="gsec-head"><h3>Сторона А</h3></div>{coaxSideBlock("A")}</section>
    <section className="gsec ep-side" aria-label={`Сторона ${endRu("B")}`}><div className="gsec-head"><h3>Сторона {endRu("B")}</h3>{!S.coax.sideB && <span className="gsec-meta">разъёма нет — голый конец</span>}</div>
      {S.coax.sideB ? coaxSideBlock("B")
        : <Toggle checked={S.coax.stripB} title={`Зачистка стороны ${endRu("B")}`} hint="голый конец кабеля" onChange={(on) => update((current) => ({ ...current, coax: { ...current.coax, stripB: on } }))} />}
    </section>
    </div>
    <CoaxMarking coax={S.coax} onChange={setCoax} endB={endRu("B")} components={components}
      labels={!!gen.coaxFakra_() || !!S.coax.serialMark || S.coax.markMaterial === "tape"}
      serial={{ kb: coaxSerialKb(card.project, card.item_index), fakra: !!gen.coaxFakra_(), template: coaxSerialText(card.project, card.item_index, S.coax.serialProduct), profiles: labelProfiles.list, profilesError: labelProfiles.error,
        onSerial: (on, serialProduct) => setCoax(coaxSerialPatch(D, serialProduct === undefined ? S.coax : { ...S.coax, serialProduct }, on)) }} />
    {S.coax.sideB && <section className="gsec full" aria-label="Контроль КСВН"><div className="gsec-head"><h3>Контроль КСВН</h3></div>
      <div className="opt-grid">
        {S.coax.sideB && <div className="gfield span-all"><span className="gfield-label">Режим
          {S.coax.vswrMode === "sample" && <small>первое изделие партии и далее каждое {coaxVswrControl_(S.coax)?.every}-е</small>}</span>
          <div className="gvswr">
            <Seg<CoaxVswrMode> label="Контроль КСВН" value={S.coax.vswrPassport ? "all" : S.coax.vswrMode || "all"}
              options={S.coax.vswrPassport ? COAX_VSWR_OPTIONS.filter(([key]) => key === "all") : COAX_VSWR_OPTIONS}
              onChange={(vswrMode) => update((current) => ({ ...current, coax: { ...current.coax, ...vswrModePatch_(current.coax, vswrMode) } }))} />
            {S.coax.vswrMode === "sample" && <label className="gvswr-every">1 из
              <NumInput unit="шт" integer aria-label="Выборка: одно изделие из" min={2}
                value={S.coax.vswrEvery ?? String(COAX_VSWR_EVERY)}
                onChange={(event) => update((current) => ({ ...current, coax: { ...current.coax, vswrEvery: event.target.value } }))} /></label>}
            {coaxVswrControl_(S.coax)?.reason && <small className="gvswr-ref">причина: {S.coax.vswrReason}</small>}
          </div></div>}
        <div className="span-all"><Toggle checked={!!S.coax.vswrPassport} title="Паспорт по ВАЦ на каждое изделие"
          hint="замер каждого изделия, паспорт по заводскому номеру"
          onChange={(vswrPassport) => update((current) => ({ ...current, coax: { ...current.coax, vswrPassport, ...(vswrPassport ? vswrModePatch_(current.coax, "all") : {}) } }))} /></div>
        {S.coax.sideB && S.coax.vswrMode !== "none" && <div className="gfield span-all gvswr-cust-field" role="group" aria-label="Норма заказчика (КД)">
          <span className="gfield-label">Норма заказчика (КД)<small>пусто — норма по комплектующим</small></span>
          <div className="gvswr gvswr-cust">
            <label className="gvswr-every">КСВН ≤
              <NumInput className="gvswr-num" aria-label="Норма заказчика: КСВН не более" placeholder="1,5"
                value={custForm.max} onChange={(event) => setCust({ max: event.target.value })} /></label>
            <label className="gvswr-every">в полосе
              <NumInput unit="МГц" aria-label="Норма заказчика: полоса от, МГц" placeholder="от"
                value={custForm.from} onChange={(event) => setCust({ from: event.target.value })} /></label>
            <label className="gvswr-every">…
              <NumInput unit="МГц" aria-label="Норма заказчика: полоса до, МГц" placeholder="до"
                value={custForm.to} onChange={(event) => setCust({ to: event.target.value })} /></label>
            <label className="gvswr-every">затухание ≤
              <NumInput unit="дБ" aria-label="Норма заказчика: затухание не более, дБ" placeholder="—"
                value={custForm.loss ?? ""} onChange={(event) => setCust({ loss: event.target.value })} /></label>
            <label className="gvswr-every gvswr-basis">Основание
              <input aria-label="Норма заказчика: основание" placeholder="ТУ …, п. … / КД … / заказ …"
                value={custForm.basis} onChange={(event) => setCust({ basis: event.target.value })} /></label>
          </div>
          <small className="gvswr-ref">{componentsMax !== null ? `по комплектующим ≤ ${formatNumber(componentsMax, { digits: 2 })}` : "по комплектующим — рассчитается при сборке ЭТК"}</small>
          {custProblem && <div className="warning-inline" role="alert">{custProblem}</div>}
          {!custProblem && custStricter && <div className="warning-inline">Норма заказчика строже возможностей разъёмов (по паспорту до {formatNumber(componentsMax, { digits: 2 })}) — ожидайте брак</div>}
        </div>}
      </div>
    </section>}
  </>;

  const reworkSection = <section className="gsec full" aria-label="Доработка давальческого изделия">
    <div className="gsec-head"><h3>Доработка давальческого изделия</h3></div>
    <div className="opt-grid">
      <Field label="Входное изделие, м" className="span-all"><select name="rework-input" autoComplete="off" value={rework.compId} onChange={(event) => setRework({ compId: event.target.value })}>
        <option value="">Выберите из состава</option>
        {components.map((c) => <option key={c.id} value={c.id}>{c.art || c.name}{c.art && c.name && c.art !== c.name ? ` — ${c.name}` : ""}</option>)}
      </select></Field>
      <Field label="Длина реза"><NumInput unit="мм" aria-label="Длина реза" length name="rework-length" value={rework.length} onChange={(event) => setRework({ length: event.target.value })} /></Field>
      <Field label="Готовых изделий"><NumInput unit="шт" integer aria-label="Готовых изделий" name="rework-quantity" value={rework.quantity} onChange={(event) => setRework({ quantity: event.target.value })} /></Field>
      <Field label="Обработка концов" className="span2"><select name="rework-treatment" autoComplete="off" value={rework.treatment} onChange={(event) => setRework({ treatment: event.target.value as ReworkState["treatment"] })}>
        <option value="none">Без обработки</option><option value="strip">Зачистка</option><option value="tin">Зачистка и лужение</option>
      </select></Field>
      {rework.treatment !== "none" && <>
        <div className="gfield span-all"><span className="gfield-label">Обрабатываемые концы</span>
          <Seg label="Обрабатываемые концы" value={rework.ends} options={[["A", "Один конец · А"], ["B", `Один конец · ${endRu("B")}`], ["AB", "Оба конца"]]} onChange={(ends) => setRework({ ends })} /></div>
        <Field label="Длина зачистки"><NumInput unit="мм" aria-label="Длина зачистки" name="rework-strip" value={rework.stripLen} onChange={(event) => setRework({ stripLen: event.target.value })} /></Field>
      </>}
    </div>
    {Number(rework.length.replace(",", ".")) > 0 && Number(rework.quantity.replace(",", ".")) > 0 &&
      <p className="gsec-meta">Расход входного изделия: {formatNumber(Number(rework.length.replace(",", ".")) * Number(rework.quantity.replace(",", ".")) / 1000, { digits: 4 })} м</p>}
    <MarkTable enabled={rework.mark} onEnabled={(mark) => setRework({ mark })} hint="" rows={rework.markRows} onChange={(markRows) => setRework({ markRows })}
      targets={["Изделие"]} kitMarks={gen.markComps_()} comps={components} mats={offeredMarkMats(D.markMats || [], rework.markRows)} />
    {rework.mark && <div className="opt-grid">{rework.markRows.map((row, index) => {
      const material = markSpecs([{ ...row, target: "Изделие" }], components)[0]?.name || row.material;
      // The shared table recognizes tube names; an opaque kit article needs its own length control.
      return !markIsTube(row.material) && markIsTube(material) ? <Field key={index} label={`Длина трубки ${index + 1}`}>
        <NumInput unit="мм" aria-label={`Длина трубки ${index + 1}`} name={`rework-mark-length-${index}`} value={row.len || ""}
          onChange={(event) => setRework({ markRows: rework.markRows.map((mark, i) => i === index ? { ...mark, len: event.target.value } : mark) })} />
      </Field> : null;
    })}</div>}
  </section>;

  // Операции этой ЭТК, ушедшие в архив: остаются в ней со своим временем (`withoutArchived`), в новые ЭТК не попадают.
  const archivedKept = keptArchivedCodes(refs.archived, kept, (code) => {
    const found = refs.library.find((item) => item.code.trim().toLowerCase() === code);
    return found ? `${found.name || found.code} (${found.code})` : code;
  });
  return <PinEndLetter.Provider value={pinEndLetter}><NumGuard.Provider value={numErrors}><NumNeed.Provider value={needField}><div className="tcgen" data-reports-dirty="" {...draft.bind}>
    {archivedKept.length > 0 && <div className="warning-inline" role="status">Операция в архиве: {archivedKept.join(", ")} — осталась в этой ЭТК со своим временем, в новые ЭТК не попадает.</div>}
    {kept.undecided && refs.archived.codes.length > 0 && <div className="warning-inline" role="status">В ЭТК есть операция без кода и шаблона — с архивом она не сопоставляется; архивные операции ей не открываются, проверьте её.</div>}
    <div className="seg-tabs gen-modes" role="tablist" aria-label="Вид сборки">{TABS.map(([tab, label]) =>
      <button key={tab} type="button" role="tab" aria-selected={S.tab === tab} className={S.tab === tab ? "on" : ""}
        onClick={() => switchMode(tab)}>{label}</button>)}</div>

    <GenSteps step={step} onStep={(next) => (next === "check" ? toCheck() : setStep("input"))} input={summary}
      check={checkSub} checkTone={blocking ? "block" : left ? "warn" : "ok"} issue={issueSub} issueDone={issuedCard} />
    {step === "input" && status.text && status.error && <div className="error-banner gen-error" role="alert" ref={errorBanner}>{status.text}</div>}
    {step === "input" && restoreLine && <div className={restoreLine.warn ? "warning-inline gen-restored" : "gen-restored"} role="status">{restoreLine.text}
      {restoreLine.items.length > 0 && <details className="gen-restored-list"><summary>Что проверить</summary>
        <ul>{restoreLine.items.map((item) => <li key={item}>{item}</li>)}</ul></details>}</div>}
    {step === "input" && copyTaken?.card === card.id && emptyCard && <div className="gen-restored" role="status">{copyTaken.text}</div>}
    {step === "input" && copyOffer && copyTaken?.card !== card.id && <div className="gen-copy-offer" role="region" aria-label="Настройки из другого проекта">
      <span>Это изделие уже выпускалось: <b>{copyOffer.from.project} {copyOffer.from.item_index}</b>, ревизия {copyOffer.from.revision} — {copyMatch ? copyMatchText(copyMatch) : ""}.
        {copyOverEdits ? " В форме уже есть ваши правки — перенос заменит их." : " Настройки заполнят форму заново;"} {copyOverEdits ? "Тираж" : "тираж"} останется из этого проекта.</span>
      <button type="button" className="secondary small" onClick={takeCopy}>Взять настройки из {copyOffer.from.project} {copyOffer.from.item_index}</button>
    </div>}
    {step === "input" && rulesLine}
    {step === "input" && topologyInvalid && <div className="error-banner" role="alert">{topologyProblems.map((text) => <div key={text}>{(S.topology?.tubes || []).reduce((message, tube, i) => message.replace(`Трубка ${tube.id}`, `Трубка ${i + 1}`), text)}</div>)}</div>}

    <div className="gen-layout">
      <div className="gen-main"><div className={S.tab === "coax" ? "gen-grid gen-coax" : "gen-grid"}>
        {step === "check" && <>
          {rulesLine}
          <GenCheckList items={checks} accepted={accepted} stamps={stamps} loading={previewBusy} onFix={(item) => void fix(item)}
            onAccept={(id, reason) => setAccepted((current) => ({ ...current, [id]: reason }))}
            onReturn={(id) => setAccepted((current) => { const next = { ...current }; delete next[id]; return next; })} />
          {issuedCard && <GenChanges revision={card.revision + 1} changes={changes} />}
        </>}
        {/* Форма остаётся в памяти на «Проверке» (скрыта): раскрытые блоки и выбор на месте, «Исправить…» ведёт к полю. */}
        <div className="gen-input-part" hidden={step !== "input"}>
        {sheet}
        {typical && typicalSections}
        {S.tab === "coax" && coaxSections}
        {reworkTab && reworkSection}
        {manualTab && <AssemblyDrafts project={card.project} itemIndex={card.item_index} items={drafts.items} error={drafts.error}
          openId={draftId} builtId={builtId} onOpen={openDraft} onUploaded={() => void reloadDrafts()}
          onChanged={(changed) => setDrafts((current) => ({ ...current, items: current.items.map((item) => (item.id === changed.id ? changed : item)) }))} />}
        {manualTab && <ManualAssembly state={manual} onChange={(next) => { setRouteError(""); setManual(next); }} library={available.library} opRecs={D.ops} components={components}
          partQty={partQty} finalName={finalName} error={routeError} kd={kdOffer} />}
        {manualTab && <section className="gsec full" aria-label="Чертёж жгута">
          <div className="gsec-head"><h3>Чертёж жгута</h3>
            <DrawingButton busy={drawBusy} exists={drawingExists} problem={configDrawingProblem(manualCfg)} onBuild={() => void buildDrawing(manualCfg)} /></div>
          <DrawingNoteView note={drawNote} index={card.item_index} onOpen={onOpenDrawing} />
        </section>}
        <section className="gsec full" aria-label="Контроль ОТК"><div className="gsec-head"><h3>Контроль ОТК</h3></div>
          <div className="opt-grid">
            <div className="gfield span-all"><span className="gfield-label">Проверка партии
              {S.otkMode === "sample" && <small>первое изделие партии и далее каждое {otkControl_(S)?.every}-е</small>}</span>
              <div className="gvswr">
                <Seg<OtkMode> label="Контроль ОТК" value={S.otkMode || "all"} options={OTK_OPTIONS}
                  onChange={(otkMode) => update((current) => ({ ...current, otkMode }))} />
                {S.otkMode === "sample" && <label className="gvswr-every">1 из
                  <NumInput unit="шт" integer aria-label="Выборка ОТК: одно изделие из" min={2}
                    value={S.otkEvery ?? String(OTK_SAMPLE_EVERY)}
                    onChange={(event) => update((current) => ({ ...current, otkEvery: event.target.value }))} /></label>}
              </div></div>
          </div>
        </section>
        </div>
      </div></div>

      {/* Итог (владелец 04.10): операции, схема и одна кнопка — справа и всегда на виду; на планшете — внизу. */}
      <aside className="gen-side" aria-label="Итог">
        <div className="gen-side-body">
          <div className="gen-side-head"><h3>Итог</h3><span className="gsec-meta">{summary}</span></div>
          {warning && <div className="warning-inline">{warning}</div>}
          {sleeveWarning && <div className="warning-inline">{sleeveWarning}</div>}
          {manualTab
            ? <ManualSummary state={manual} partQty={partQty} finalName={finalName} onSelect={(key) => setManual((current) => selectBlock(current, key))} />
            : <>
              <div className="op-list" role="group" aria-label="Операции">
                {ops.length > 0 && <div className="op-row head" aria-hidden="true"><span>№</span><span>Операция</span><span>Карточка</span>{OP_TIMES.map(([key, label]) => <span key={key}>{label}</span>)}</div>}
                {!ops.length && <div className="gempty">{S.tab === "coax" ? "Выберите разъём — появятся операции" : "Добавьте кабель — появятся операции"}</div>}
                {droppedTimes.length > 0 && <div className="warning-inline op-times-dropped" role="status">
                  <span>{droppedTimes.join(" · ")}</span>
                  <button type="button" className="link-button" onClick={() => setDroppedTimes([])}>Понятно</button>
                </div>}
                {ops.map((spec, i) => opItem(spec, i + 1))}
              </div>
              {reworkTab ? <GenPfScheme preview={pf} /> : <RouteEditor key="typical" ops={routeOps} endB={endRu("B")} finalName={finalName} quantity={docMinutes?.quantity ?? 1} value={routeOverride}
                onChange={(route) => { setRouteError(""); setRouteEdit({ route, sig: routeSig }); }} error={routeError}
                notice={routeStale ? "Операции изменились — схема собрана заново, ручные правки не применены." : ""}
                skipped={ops.filter((spec) => !routeSpecs.includes(spec)).map((spec) => ops.indexOf(spec) + 1)}
                renderOp={(position) => { const spec = routeSpecs[position - 1]; return spec ? opItem(spec, ops.indexOf(spec) + 1) : null; }}
                onMove={reorder} orderChanged={orderChanged} onResetOrder={resetOrder} art={routeArt}
                preview={pfScheme} {...(S.tab === "complex" || generatedRoute ? { blockView: true, derive: deriveGenerated } : {})} />}
            </>}
        </div>
        <GeneratorDraftNote draft={draft} label={issuedCard ? "Черновик пересборки" : "Черновик формы"} />
        {step === "input" ? <div className="gen-foot">
          {status.text && !status.error ? <div className="gen-status">{status.text}</div>
            : <span className="gen-foot-sum">{summary}</span>}
          {card.document && !issuedCard && <button className="secondary danger" disabled={busy} onClick={() => setDiscardAsk(true)}>Удалить черновик ЭТК</button>}
          {!manualTab && <button className="secondary" disabled={busy || !ops.length} onClick={() => void editByHand()}>Поправить вручную</button>}
          <button className="primary" disabled={busy} onClick={toCheck}>Проверить ЭТК</button>
        </div> : <div className="gen-foot is-check">
          <button type="button" className="secondary gen-foot-back" disabled={busy} onClick={() => setStep("input")}>← Исходные данные</button>
          {status.text && !status.error ? <div className="gen-status">{status.text}</div> : why && <span className="gen-foot-why" role="status">{why}</span>}
          {!issuedCard && <button type="button" className={canIssue ? "secondary" : "primary"} disabled={busy || blocking > 0}
            onClick={() => void release("draft")}>Сохранить черновик ЭТК</button>}
          {canIssue && <button type="button" className="primary" disabled={busy || blocking > 0 || braidOpen.length > 0 || previewBusy || noChange}
            onClick={issueClick}>{busy ? "Выпускаю…" : issueLabel}</button>}
        </div>}
      </aside>
    </div>
    {discardWindow}
    {rulesWindow}
    {issueAsk && <IssueWarningsWindow items={issueAsk} label={issueLabel} close={() => setIssueAsk(null)}
      onIssue={(reason) => issueWithReason(issueAsk, reason)} />}
  </div></NumNeed.Provider></NumGuard.Provider></PinEndLetter.Provider>;
}
