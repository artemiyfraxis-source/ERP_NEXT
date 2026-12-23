/*
 * Пересборка выданной ЭТК без браузера (backend `app.workflows.techcards_rebuild replay`): те же шаги, что делает форма
 * генератора, когда технолог открывает собранную карту и сразу жмёт «Создать», — снимок формы, сверенный с нынешним
 * составом (restoreFromSnapshot), или форма, восстановленная по сборке (stateFromConfig), контроль КСВН и ОТК, версия
 * правил самой карты, «залипание» карт операций и введённых времён, validate. Правил генератора здесь нет — только порядок
 * вызовов TcGenerator (layout-эффект засева, эффекты stickTemplates и droppedTimes, typicalPayload); сверка с самой
 * формой — tcGenRebuild.test.ts.
 *
 * Чего здесь нет намеренно: форма сама расставляет пустую распиновку по числу контактов и подбирает терминал по парам
 * базы разъёмов. Это решения технолога перед экраном, а не «та же карта», — пересборка их не принимает.
 */
import { withoutArchived, keptOfDocument } from "./archivedRefs";
import type { CoaxCardChoice } from "./api";
import { GEN_STATE_KEY, genSnapshot, restoreCoaxFromConfig, restoreFromSnapshot, snapshotFromConfig, snapshotKitMatch, type GenSnapshot } from "./genBuildState";
import { FIT_BUILDS, formConfig, restorable, restoreCheck, restoreDistance, rulesFromConfig, stateFromConfig } from "./genConfigRestore";
import { documentMinutes, parseRoute, routePayload, routeProblem, type RouteOp } from "./routeLogic";
import { pinoutRecord, restorePinout } from "./pinoutCheck";
import { generatorData, refsFromRecords, type BatchBom, type BatchRefs } from "./tcGenBatch";
import { opWithoutCardWarning } from "./tcGenCheck";
import {
  endLettersAB_, ensureSeparateLengths, initState, KIT_NOT_IN_OPERATIONS_KEY_, makeGen, NO_DATA_, opOrderFromConfig, restoreCoaxState, savedComplex, splMethodFromConfig, switchGenTab,
  withCoaxVswrFromConfig, withOtkFromConfig, type Comp, type Endpoint, type Gen, type GenData, type GenState, type OpSpec, type OpTimes,
} from "./tcGenLogic";
import { markMatsFromRecords, seedMarks } from "./tcGenMarks";
import { setCustomColors } from "./wireColors";

type Row = Record<string, unknown>;
const isRow = (value: unknown): value is Row => !!value && typeof value === "object" && !Array.isArray(value);

/** Справочники формы: те же, что у пакетной генерации, и ещё два, которые читает только форма, — БД.МАТ и карточки кабелей. */
export type RebuildRefs = BatchRefs & {
  mat?: Array<Record<string, string>>;
  /** Материалы «В архиве»: форма находит их по имени, но в выбор для нового не даёт. */
  mat_archived?: Array<Record<string, string>>;
  coax_cards?: CoaxCardChoice[];
};
/** Состав сборки — ответ GET /api/techcards/kitsets/{project}/bom/{index}, целиком (артикул КД, единица, ссылка поставщика). */
type FullBom = Omit<BatchBom, "components"> & { components: Array<BatchBom["components"][number] & { kd?: string; unit?: string; link?: string }> };
/** `document` — выданная ЭТК как её отдаёт сервер (операции и `build_config` со снимком формы, если он есть). */
export type RebuildItem = { key: string; bom: FullBom; item_index?: string; document: Row };
export type RebuildInput = { mode: "rebuild"; refs: RebuildRefs; items: RebuildItem[] };
export type RebuildResult = {
  key: string;
  /** form — из снимка формы; recipe — восстановлена по сборке; seed — засев по составу оказался ближе к сборке. */
  from: "form" | "recipe" | "seed";
  /** Сборка, какой её отправила бы форма (с новым снимком формы); null — форма не собирается, причина в `error`. */
  config: Row | null;
  error: string;
  /** Чего форма не вернула из выданной сборки: пересборка это потеряла бы. */
  lost: string[];
  /** Предупреждения экрана — те, что он пишет в ЭТК (`formWarnings`), — и состав КБ, не вошедший в операции: их принимает
   *  только технолог. */
  warnings: string[];
  outside: string[];
  /** Введённые вручную времена, которые форма при этом сняла бы. */
  dropped: string[];
};

/** Данные формы `D` для собранной карты: как TcGenerator — с артикулом КД, единицей и ссылкой строки состава. */
function formData(refs: ReturnType<typeof rebuildRefs>, item: RebuildItem): GenData {
  const kept = keptOfDocument(item.document as Parameters<typeof keptOfDocument>[0]);
  const D = generatorData(withoutArchived(refs, kept), item.bom as BatchBom);
  return {
    ...D, itemIndex: item.item_index || item.bom.index || "",
    components: item.bom.components.map((row): Comp => ({
      id: row.id, type: row.type || "", name: row.name || "", art: row.art || "", ...(row.title ? { title: row.title } : {}), kd: row.kd || "", qty: row.qty,
      ...(typeof row.unit === "string" ? { unit: row.unit } : {}), ...(row.link ? { link: row.link } : {}),
    })),
  };
}

export const rebuildRefs = (refs: RebuildRefs) => ({
  ...refsFromRecords(refs), coaxCards: refs.coax_cards || [],
  markMats: [...markMatsFromRecords(refs.mat || []), ...markMatsFromRecords(refs.mat_archived || []).map((item) => ({ ...item, archived: true }))],
});

type StampedTimes = OpTimes & { fp?: string };
/** Отпечаток операции, к которой привязано введённое время, — тот же, что у формы (TcGenerator.opFingerprint). */
export function timeFingerprint(spec: OpSpec, endpoints: Endpoint[]): string {
  const ends = [...new Set([spec.epId, ...(spec.epIds || []), ...(spec.crimpEpIds || []), ...(spec.crimpEpIdsB || [])].filter((id): id is string => !!id))]
    .map((id) => { const ep = endpoints.find((item) => item.id === id); return [id, ep?.connId, ep?.termId, ep?.method, ep?.double]; });
  return JSON.stringify([spec.label, ends, spec.units, spec.stripCount, spec.tutCount, spec.wireUnits, spec.potEnds, spec.lugEnds, spec.cutUnits,
    spec.parts?.map((part) => [part.art, part.qty]), spec.machine]);
}

/** Введённые времена живут, пока живёт операция и её карта (эффект droppedTimes формы). null — менять нечего. */
function settledTimes(D: GenData, gen: Gen, S: GenState, trusted: boolean): { times: GenState["times"]; notes: string[] } | null {
  const ops = gen.getActiveOps();
  // Буква конца («Б1» вместо «В1», правила 7) операцию не меняет: отпечаток — по прежним буквам, как у формы (TcGenerator.sameLetters).
  const plain = new Map((endLettersAB_(S) ? makeGen(D, S, { oldLetters: true }).getActiveOps() : ops).map((spec) => [spec.opKey, spec]));
  const present = new Map(ops.map((spec) => [spec.opKey, spec]));
  const borrowed = new Set(ops.map((spec) => spec.tmplFrom).filter(Boolean));
  const times: Record<string, StampedTimes> = {};
  const notes: string[] = [];
  let stamped = false;
  for (const [key, own] of Object.entries(S.times) as Array<[string, StampedTimes]>) {
    const spec = present.get(key);
    if (!spec && borrowed.has(key)) { times[key] = own; continue; }
    const name = `«${spec?.label || key}»`;
    if (!spec) { notes.push(`${name}: операции больше нет — введённое время снято`); continue; }
    if (own.tmpl !== gen.opRow(spec).templateId) { notes.push(`${name}: сменилась карта — введённое время снято`); continue; }
    const { label, was } = plain.get(spec.opKey) ?? spec, print = timeFingerprint({ ...spec, label }, S.endpoints);
    // Та же зачистка, только станку теперь одно число: время остаётся, отпечаток — новый.
    const renamed = !!was && own.fp === timeFingerprint({ ...spec, ...was }, S.endpoints);
    if (own.fp === undefined || renamed) {
      if (trusted || renamed) stamped = true;
      times[key] = trusted || renamed ? { ...own, fp: print } : own;
    } else if (own.fp !== print) notes.push(`${name}: изменились разъём, терминал или число — введённое время снято`);
    else times[key] = own;
  }
  return notes.length || stamped ? { times, notes } : null;
}

type Opened = { S: GenState; from: RebuildResult["from"]; lost: string[]; trusted: boolean; terEdits: GenSnapshot["terEdits"]; coaxAdd: GenSnapshot["coaxAdd"] };

/** Форма, открытая на собранной карте (layout-эффект засева TcGenerator), без черновика и первой правки. */
export function openIssued(D: GenData, config: unknown): Opened {
  const init = initState(D);
  const base: GenState = { ...init, opOrder: opOrderFromConfig(config) };
  const seeded = seedMarks(savedComplex(config) ? switchGenTab(base, "complex") : base, config);
  const snap = snapshotFromConfig(config);
  const back = snap ? restoreFromSnapshot(D.components, init, snap) : null;
  const match = snap ? snapshotKitMatch(D.components, snap) : null;
  const oldSplMethod = splMethodFromConfig(config);
  const pinned = back ? back.S : restorePinout(D, seeded, config);
  const read = back ? back.S : restoreCoaxFromConfig(oldSplMethod ? { ...pinned, spl: { ...pinned.spl, method: oldSplMethod } } : pinned, config);
  const own = rulesFromConfig(withOtkFromConfig(back && snap?.S.coax?.vswrMode ? back.S : withCoaxVswrFromConfig(read, config), config), config);
  const shown = (S: GenState): GenState => ensureSeparateLengths({ ...S, coax: restoreCoaxState(S.coax, S.coax) });
  const rest = { trusted: !match || (match.same === match.total && match.added === 0), terEdits: back?.terEdits ?? {}, coaxAdd: back?.coaxAdd ?? {} };
  if (snap) return { S: shown(own), from: "form", lost: back?.note ? [back.note] : [], ...rest };
  if (!restorable(config)) return { S: shown(own), from: "recipe", lost: restoreCheck(formConfig(D, own), config), ...rest };
  // Подгонка формы по сборке ограничена числом построений, а не временем, как на экране: два прогона дают одно и то же.
  const candidate = stateFromConfig(D, config, { builds: FIT_BUILDS, ms: Number.MAX_SAFE_INTEGER });
  return candidate && restoreDistance(D, candidate.S, config) <= restoreDistance(D, own, config)
    ? { S: shown(candidate.S), from: "recipe", lost: candidate.lost, ...rest }
    : { S: shown(own), from: "seed", lost: restoreCheck(formConfig(D, own), config), ...rest };
}

/** Схема ПФ, правленная вручную в форме (`build_config.route` без «generated»): едет с пересборкой, если подходит к операциям. */
function handRoute(gen: Gen, document: Row, config: Row): { route: Row | null; lost: string[] } {
  if (!isRow(config.route) || config.route.source === "generated") return { route: null, lost: [] };
  const route = parseRoute(config.route);
  const specs = gen.getActiveOps().filter((spec) => gen.opRow(spec).templateId);
  const ops = specs.map((spec, i): RouteOp => ({ position: i + 1, key: spec.opKey, type: spec.type, code: "", label: spec.label || "", minutes: null }));
  const fits = !!route && !!documentMinutes(document, specs.map((spec) => spec.type)) && !routeProblem(route, ops);
  return fits ? { route: routePayload(route), lost: [] } : { route: null, lost: ["схема ПФ, правленная вручную"] };
}

/** Длины зачистки, которые в выданной карте есть, а форма больше не знает: в базе две строки этого артикула, и ни одна не взята («⚠ НЕТ ДАННЫХ»). */
function lostStrips(stored: Row, config: Row): string[] {
  const list = (value: unknown) => (Array.isArray(value) ? value.filter(isRow) : []), before = new Map(list(stored.ops).map((op) => [op.opKey, op]));
  return list(config.ops).flatMap((op) => {
    const old = before.get(op.opKey), was = isRow(old?.strip) ? old.strip : {}, now = isRow(op.strip) ? op.strip : {};
    // У «Зачистки жил» длина — только в названии: «(3,5 мм)».
    const named = String(op.label ?? "").includes(NO_DATA_) ? /(\d+(?:[.,]\d+)?) мм\)/.exec(String(old?.label ?? ""))?.[1] : undefined;
    const sizes = Object.keys(now).filter((key) => now[key] === NO_DATA_ && was[key] && was[key] !== NO_DATA_).map((key) => String(was[key]));
    return [...new Set(sizes.length ? sizes : named ? [named] : [])].map((size) => `«${String(old?.label || op.label || op.opKey)}»: длина зачистки ${size.replace(".", ",")} мм — теперь ${NO_DATA_}, в БД.ТЕР несколько строк этого терминала`);
  });
}

/** Одна карта: что отправила бы форма, открытая на ней и ни разу не тронутая. */
export function replayCard(refs: ReturnType<typeof rebuildRefs>, item: RebuildItem): RebuildResult {
  const stored = isRow(item.document.build_config) ? item.document.build_config : {};
  const D = formData(refs, item);
  const opened = openIssued(D, stored);
  let S = opened.S;
  setCustomColors(S.colorHex);
  const dropped: string[] = [];
  for (let pass = 0; pass < 10; pass++) {
    const gen = makeGen(D, S);
    if (gen.topologyProblems_().length) break;
    const templates = gen.stickTemplates(), times = settledTimes(D, gen, S, opened.trusted);
    if (!templates && !times) break;
    if (times) dropped.push(...times.notes);
    S = { ...S, ...(templates ? { selectedTemplates: templates } : {}), ...(times ? { times: times.times } : {}) };
  }
  const gen = makeGen(D, S);
  const check = gen.validate();
  const outside = [...(check.unusedKit || []), ...(check.unusedOther || [])];
  const head = { key: item.key, from: opened.from, dropped: [...new Set(dropped)] };
  if (check.error) return { ...head, config: null, error: check.error, lost: opened.lost, warnings: [], outside };
  const pinout = S.tab === "rework" ? null : pinoutRecord(gen, S);
  const { route, lost } = S.tab === "rework" ? { route: null, lost: [] } : handRoute(gen, item.document, stored);
  const config: Row = {
    ...check.cfg, ...(outside.length ? { [KIT_NOT_IN_OPERATIONS_KEY_]: outside } : {}), ...(pinout ? { pinout } : {}),
    [GEN_STATE_KEY]: genSnapshot(D.components, S, opened.terEdits, opened.coaxAdd), ...(route ? { route } : {}),
  };
  const bare = gen.getActiveOps().filter((spec) => !gen.opRow(spec).templateId).map((spec) => opWithoutCardWarning(spec.label || ""));
  return { ...head, config, error: "", lost: [...opened.lost, ...lost, ...lostStrips(stored, config)], warnings: [...check.warnings, ...bare], outside };
}

export function runRebuild(input: RebuildInput): { items: RebuildResult[] } {
  const refs = rebuildRefs(input.refs);
  return {
    items: input.items.map((item) => {
      try {
        return replayCard(refs, item);
      } catch (reason) {
        return { key: item.key, from: "form", config: null, error: `генератор не справился: ${reason instanceof Error ? reason.message : String(reason)}`,
          lost: [], warnings: [], outside: [], dropped: [] };
      }
    }),
  };
}
