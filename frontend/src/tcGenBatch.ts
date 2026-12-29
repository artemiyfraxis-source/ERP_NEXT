/*
 * Генератор техкарт без формы — для пакетной генерации по всем проектам (backend `app.workflows.techcards_all`).
 * Делает то же, что TcGenerator при открытии сборки и нажатии «Создать» (SUPPLYMAP «Создать техкарты»): справочники как loadRefs,
 * состав как GET /api/techcards/kitsets/{project}/bom/{index}, засев формы initState, «залипание» шаблонов
 * (stickTemplates, как эффект renderOpsCard) и validate. Выход — тот же config, что форма отдаёт в
 * POST /api/techcards/projects/{id}/build. Отдельной логики здесь нет: правила живут в tcGenLogic.ts.
 */
import {
  cableRecFromFields,
  coaxDiaFromRecords,
  coaxFromFields,
  GEN_RULES_,
  initState,
  KIT_NOT_IN_OPERATIONS_KEY_,
  makeGen,
  NO_PINOUT_,
  opFromFields,
  terFromFields,
  wireDiaFromRecords,
  type CableRec,
  type CalcOp,
  type Comp,
  type GenData,
  type GenState,
  type Tmpl,
} from "./tcGenLogic";
import { lugRecordsOf } from "./tcGenLugs";
import { NO_ARCHIVED, NOTHING_KEPT, withoutArchived, type ArchivedSet, type Kept } from "./archivedRefs";

type Fields = Record<string, string>;

/** Справочники генератора в виде ответов API: шаблоны техкарт, записи БД.ОП / БД.ТЕР / БД.КОАКС / СПР.КАБ · коаксиал и
 *  строки «Ø изоляции по маркам» из базы монтажных проводов (GET /api/references/wire-dia, backend references.wire_dia). */
export type BatchRefs = {
  templates: Array<{ id: string; title: string; category: string }>;
  op: Fields[];
  /** БД.ТЕР; `ter_kind` "lug" — наконечник (tcGenLugs.lugRecordsOf); `archived` — строка в архиве: действующая с тем же ключом берётся раньше неё, как в форме.
   *  Отметки нет ни у одной строки (сервер её не прислал или архивных нет) — `terUnmarked`. */
  ter: Array<{ id: string; fields: Fields; ter_kind?: string; archived?: boolean }>;
  coax: Fields[];
  wire_dia: Fields[];
  kab_coax: Fields[];
  /** БД.ПРОВ как её читает форма: список кабелей записи (`cable_kind`) и поля — монтажный/многожильный/LAN/коаксиал. */
  prov?: Array<{ cable_kind?: string; fields: Fields }>;
  /** «В архив»: шаблоны и БД.ОП пришли целиком, эти — архивные; новой ЭТК их не выбирают (`withoutArchived`). */
  archived?: ArchivedSet;
};

/** Состав сборки — ответ GET /api/techcards/kitsets/{project}/bom/{index}. */
export type BatchBom = {
  project?: string;
  index: string;
  name: string;
  run: string;
  part_qty: string;
  components: Array<{ id: string; type: string; name: string; art: string; title?: string; qty: number | string }>;
  calc_ops: CalcOp[];
};

/** `kept` — операции, которые у ЭТК уже есть (сервер: `archive_keep.kept_of_card`); нет ЭТК — null. */
export type BatchInput = { refs: BatchRefs; items: Array<{ key: string; bom: BatchBom; kept?: Kept | null }> };
/** `hold` — ЭТК собрать черновиком и не выдавать: причина для отчёта (обход 08.12 — пакет выдавал ЭТК без контактов). */
export type BatchResult = { key: string; config: Record<string, unknown> | null; error: string; warnings: string[]; hold?: string };

type Refs = Pick<GenData, "templates" | "ops" | "terRecords" | "coaxRecords" | "wireDia" | "coaxCableDia" | "cableRecords" | "lugRecords" | "terUnmarked"> & { archived: ArchivedSet };

/** loadRefs (TcGenerator.tsx) над уже прочитанными записями. */
export function refsFromRecords(refs: BatchRefs): Refs {
  return {
    templates: refs.templates.map((item): Tmpl => ({ id: item.id, title: item.title, category: item.category })),
    ops: refs.op.map(opFromFields),
    terRecords: refs.ter.map((record) => ({ ...terFromFields(record.id, record.fields), ...(record.archived ? { archived: true } : {}) })).filter((record) => record.article),
    ...(refs.ter.some((record) => record.archived !== undefined) ? {} : { terUnmarked: true as const }),
    coaxRecords: refs.coax.map(coaxFromFields),
    wireDia: wireDiaFromRecords(refs.wire_dia),
    coaxCableDia: coaxDiaFromRecords(refs.kab_coax),
    cableRecords: (refs.prov || []).map((record) => cableRecFromFields(record.fields || {}, record.cable_kind)).filter((record): record is CableRec => !!record),
    lugRecords: lugRecordsOf(refs.ter),
    archived: refs.archived ?? NO_ARCHIVED,
  };
}

/** Данные формы `D` так, как их собирает TcGenerator из справочников и состава сборки. */
export function generatorData(refs: Refs, bom: BatchBom): GenData {
  const components = bom.components.map((item): Comp => ({
    id: item.id, type: item.type || "", name: item.name || "", art: item.art || "", ...(item.title ? { title: item.title } : {}), qty: item.qty,
  }));
  return {
    ...refs,
    components,
    projectNo: bom.project || "",
    assemblyInfo: { "Индекс": bom.index || "", "Наименование": bom.name || "", "Кол-во": bom.run || "" },
    partQty: Number(bom.part_qty) || 1,
    calcOps: bom.calc_ops || [],
  };
}

/** Нет распиновки (разъём с проводами без номеров гнёзд): сервер не выдаст карту с этим предупреждением — пакетная
 *  генерация держит её в черновике. Пустая строка — держать нечего. */
export function pinoutHold(warnings: string[]): string {
  const found = warnings.filter((text) => text.startsWith(NO_PINOUT_));
  const connectors = found.map((text) => text.slice(`${NO_PINOUT_} — разъём `.length).split(": ")[0]);
  return found.length ? `${NO_PINOUT_} у разъёма ${connectors.join(", ")} — откройте в генераторе и задайте гнёзда` : "";
}

/** Форма, открытая на сборке и ни разу не тронутая: засев, залипание шаблонов, «Создать техкарты». Неверное число — ошибка,
 *  сборки нет; позиции состава вне операций — сборка черновиком с `hold` (не выдавать), список — в build_config, как у
 *  «Создать без них» формы. */
export function autoConfig(D: GenData): { config: Record<string, unknown> | null; error: string; warnings: string[]; hold?: string } {
  // Пакетная сборка — новые карты: правила генератора 17.12, как у новой формы (GEN_RULES_).
  let S: GenState = { ...initState(D), genRules: GEN_RULES_ };
  for (let pass = 0; pass < 10; pass++) {
    const next = makeGen(D, S).stickTemplates();
    if (!next) break;
    S = { ...S, selectedTemplates: next };
  }
  const check = makeGen(D, S).validate();
  const { cfg, error, warnings } = check;
  if (error) return { config: null, error, warnings: [] };
  // Состав вне операций — как у формы (1462): контакты и провода, затем прочие строки (трубки, корпуса, материалы).
  const unusedKit = [...(check.unusedKit || []), ...(check.unusedOther || [])];
  const withoutPinout = pinoutHold(warnings);
  if (!unusedKit.length) return { config: cfg, error: "", warnings, ...(withoutPinout ? { hold: withoutPinout } : {}) };
  return { config: { ...cfg, [KIT_NOT_IN_OPERATIONS_KEY_]: unusedKit }, error: "", warnings,
    hold: [`Состав КБ не вошёл в операции: ${unusedKit.join("; ")}`, withoutPinout].filter(Boolean).join(". ") };
}

export function runBatch(input: BatchInput): { items: BatchResult[] } {
  const refs = refsFromRecords(input.refs);
  return {
    items: input.items.map(({ key, bom, kept }) => {
      try {
        // Новая ЭТК архивных операций не выбирает; у ЭТК, где операция уже есть, она остаётся (с её временем).
        const result = autoConfig(generatorData(withoutArchived(refs, kept ?? NOTHING_KEPT), bom));
        const warning = kept?.undecided && refs.archived.codes.length
          ? ["В ЭТК есть операция без кода и шаблона — с архивом она не сопоставляется, проверьте её"] : [];
        return { key, ...result, warnings: [...result.warnings, ...warning] };
      } catch (reason) {
        return { key, config: null, error: `генератор не справился: ${reason instanceof Error ? reason.message : String(reason)}`, warnings: [] };
      }
    }),
  };
}
